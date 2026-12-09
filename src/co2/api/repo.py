"""Đọc kho dữ liệu từ Postgres cho trang quản trị (U2.1–U2.4): `raw_files` + `processing_runs`.

Chỉ đọc, bất đồng bộ (asyncpg), dùng model của `co2.storage.models` (nguồn sự thật của schema).

**Trạng thái xử lý của một tệp RAW** (chỉ tính cho tệp `REGISTERED` của nguồn sounding (OCO-2, GOSAT-2, ACOS, OCO-3;
công đoạn `grid`) và ERA5 (công đoạn `aux`)), so với `params_hash` **hiện hành** (băm của `Params()` / `AuxParams()`
mặc định, đúng cái `processing.run()` / `run_aux()` dùng):

- ``OK``      có dòng `OK` cùng băm → không cần xử lý lại;
- ``ERROR``   chưa có `OK`, và có dòng `ERROR` cùng băm → lần sau tự thử lại;
- ``STALE``   chỉ có dòng ở băm khác (tham số đã đổi) → sẽ bị xử lý lại;
- ``PENDING`` chưa từng xử lý.

Tệp khác (REJECTED, nguồn không phải vệ tinh) không có trạng thái xử lý (``None``). `OK` thắng `ERROR`: một lần
`force` lỗi sau lần xử lý thành công không làm tệp thành "cần xử lý lại" (khớp `runs.filter_needing_processing`).
Băm không phủ thay đổi code (xem `co2.storage.runs`).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from sqlalchemy import and_, case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from co2 import domain
from co2.processing.params import AuxParams, Params
from co2.storage.models import RAW_FILE_STATUSES, ProcessingRun, RawFile

#: Công đoạn của M4 (khớp `co2.processing.pipeline.STAGE`; có test giữ hai nơi đồng nhất).
GRID_STAGE = "grid"
#: Công đoạn M4.6 (ERA5 → lưới phụ trợ; khớp `co2.processing.auxiliary.STAGE`).
AUX_STAGE = "aux"
PROCESSING_STATES = ("OK", "ERROR", "STALE", "PENDING")


def current_grid_hash() -> str:
    """`params_hash` mà `processing.run()` đang dùng (tham số mặc định)."""
    return Params().hash()


def current_aux_hash() -> str:
    """`params_hash` mà `processing.auxiliary.run_aux()` đang dùng (tham số mặc định)."""
    return AuxParams().hash()


def _bounds(start: date | None, end: date | None) -> list[Any]:
    """Giao khoảng `[time_start, time_end]` của tệp với ngày UTC `start..end` (gồm cả hai đầu); như `catalog.list_raw_files`."""
    conds = []
    if start is not None:
        conds.append(RawFile.time_end >= datetime.combine(start, time.min, UTC))
    if end is not None:
        conds.append(RawFile.time_start < datetime.combine(end + timedelta(days=1), time.min, UTC))
    return conds


def _files_select(params_hash: str, aux_hash: str | None = None):
    """`SELECT` tệp RAW + trạng thái xử lý (`processing`) + lỗi gần nhất (`processing_error`); mỗi tệp đúng một dòng."""
    pr = ProcessingRun
    aux_hash = aux_hash or current_aux_hash()
    is_aux = RawFile.source.in_(domain.AUX_SOURCES)
    # Công đoạn và băm hiện hành phụ thuộc nguồn: sounding → (grid, Params), ERA5 → (aux, AuxParams).
    # Dòng của công đoạn khác không được tính (dù trùng băm).
    own_stage = case((is_aux, AUX_STAGE), else_=GRID_STAGE)
    own_hash = case((is_aux, aux_hash), else_=params_hash)
    current = and_(pr.stage == own_stage, pr.params_hash == own_hash)
    agg = (
        select(
            pr.raw_file_id.label("raw_file_id"),
            func.bool_or(and_(current, pr.status == "OK")).label("ok"),
            func.bool_or(and_(current, pr.status == "ERROR")).label("err"),
        )
        .select_from(pr.__table__.join(RawFile.__table__, RawFile.id == pr.raw_file_id))
        .where(pr.stage == own_stage)
        .group_by(pr.raw_file_id)
        .subquery()
    )
    # Tệp sounding vệ tinh (OCO-2, GOSAT-2, ACOS, OCO-3) và ERA5 mới có trạng thái xử lý; nguồn khác thì NULL.
    applicable = and_(
        RawFile.source.in_((*domain.SOUNDING_SOURCES, *domain.AUX_SOURCES)),
        RawFile.status == "REGISTERED",
    )
    state = case(
        (~applicable, None),
        (agg.c.ok.is_(True), "OK"),
        (agg.c.err.is_(True), "ERROR"),
        (agg.c.raw_file_id.is_not(None), "STALE"),
        else_="PENDING",
    )
    last_error = (
        select(pr.error)
        .where(
            pr.raw_file_id == RawFile.id,
            pr.stage == own_stage,
            pr.params_hash == own_hash,
            pr.status == "ERROR",
        )
        .order_by(pr.processed_at.desc(), pr.id.desc())
        .limit(1)
        .scalar_subquery()
    )
    return select(
        RawFile.id,
        RawFile.source,
        RawFile.product,
        RawFile.version,
        RawFile.file_name,
        RawFile.object_key,
        RawFile.time_start,
        RawFile.time_end,
        RawFile.size_bytes,
        RawFile.status,
        RawFile.reject_reason,
        RawFile.ingested_at,
        (RawFile.footprint.is_not(None)).label("has_footprint"),
        state.label("processing"),
        case((state == "ERROR", last_error), else_=None).label("processing_error"),
    ).select_from(RawFile.__table__.outerjoin(agg, agg.c.raw_file_id == RawFile.id))


@dataclass(frozen=True)
class Page:
    rows: list[dict[str, Any]]
    total: int


async def raw_files(
    session: AsyncSession,
    *,
    status: str | None = None,
    source: str | None = None,
    start: date | None = None,
    end: date | None = None,
    processing: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> Page:
    """Tệp RAW, mới nhất trước (`time_start` giảm dần, rồi `id`), kèm trạng thái xử lý. Tệp thiếu `time_start`
    (REJECTED chưa đọc được) xếp cuối. `start`/`end` loại tệp thiếu thời gian (như `catalog.list_raw_files`)."""
    h = current_grid_hash()
    sub = _files_select(h, current_aux_hash()).subquery("f")
    conds: list[Any] = []
    if status is not None:
        conds.append(sub.c.status == status)
    if source is not None:
        conds.append(sub.c.source == source)
    if processing is not None:
        conds.append(sub.c.processing == processing)
    if start is not None:
        conds.append(sub.c.time_end >= datetime.combine(start, time.min, UTC))
    if end is not None:
        conds.append(sub.c.time_start < datetime.combine(end + timedelta(days=1), time.min, UTC))
    total = (
        await session.execute(select(func.count()).select_from(sub).where(*conds))
    ).scalar_one()
    rows = (
        await session.execute(
            select(sub)
            .where(*conds)
            .order_by(sub.c.time_start.desc().nulls_last(), sub.c.id.desc())
            .limit(limit)
            .offset(offset)
        )
    ).mappings()
    return Page([dict(r) for r in rows], total)


async def overview(session: AsyncSession) -> dict[str, Any]:
    """Số liệu tổng quan của kho (U2.1)."""
    h = current_grid_hash()
    by = (
        await session.execute(
            select(
                RawFile.source,
                RawFile.status,
                func.count().label("n"),
                func.coalesce(func.sum(RawFile.size_bytes), 0).label("size"),
                func.min(RawFile.time_start).label("t0"),
                func.max(RawFile.time_end).label("t1"),
            ).group_by(RawFile.source, RawFile.status)
        )
    ).all()
    by_status = dict.fromkeys(RAW_FILE_STATUSES, 0)
    by_source: dict[str, int] = {}
    for r in by:
        by_status[r.status] += r.n
        by_source[r.source] = by_source.get(r.source, 0) + r.n
    t0s = [r.t0 for r in by if r.t0 is not None]
    t1s = [r.t1 for r in by if r.t1 is not None]

    aux_h = current_aux_hash()
    sub = _files_select(h, aux_h).subquery("f")

    async def state_counts(sources) -> dict[str, int]:
        got = dict(
            (
                await session.execute(
                    select(sub.c.processing, func.count())
                    .where(sub.c.processing.is_not(None), sub.c.source.in_(sources))
                    .group_by(sub.c.processing)
                )
            ).all()
        )
        return {k: int(got.get(k, 0)) for k in PROCESSING_STATES}

    counts = await state_counts(domain.SOUNDING_SOURCES)
    aux_counts = await state_counts(domain.AUX_SOURCES)
    return {
        "raw": {
            "total": sum(by_status.values()),
            "by_status": by_status,
            "by_source": dict(sorted(by_source.items())),
            "total_size_bytes": int(sum(r.size for r in by)),
            "time_start": min(t0s) if t0s else None,
            "time_end": max(t1s) if t1s else None,
        },
        "processing": {
            "stage": GRID_STAGE,
            "params_hash": h,
            # mỗi ngày một tệp mỗi nguồn (`processing.discover`), nên số tệp OK ≈ số ngày đã xử lý
            "by_state": counts,
        },
        # ERA5 (M4.6): công đoạn và băm riêng, không lẫn vào số liệu lưới XCO2 ở trên
        "processing_aux": {"stage": AUX_STAGE, "params_hash": aux_h, "by_state": aux_counts},
    }


async def processing_runs(
    session: AsyncSession,
    *,
    status: str | None = None,
    stage: str | None = None,
    raw_file_id: int | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], int, str]:
    """Lịch sử xử lý, mới nhất trước. Trả `(dòng, tổng, params_hash hiện hành)`; mỗi dòng có `is_current` (cùng
    băm hiện hành *và* đúng công đoạn của nó: `grid` với `Params()`, `aux` với `AuxParams()`)."""
    h = current_grid_hash()
    aux_h = current_aux_hash()
    pr = ProcessingRun
    conds: list[Any] = []
    if status is not None:
        conds.append(pr.status == status)
    if stage is not None:
        conds.append(pr.stage == stage)
    if raw_file_id is not None:
        conds.append(pr.raw_file_id == raw_file_id)
    total = (await session.execute(select(func.count()).select_from(pr).where(*conds))).scalar_one()
    rows = (
        await session.execute(
            select(
                pr.id,
                pr.raw_file_id,
                RawFile.file_name,
                pr.stage,
                pr.params_hash,
                (
                    ((pr.stage == GRID_STAGE) & (pr.params_hash == h))
                    | ((pr.stage == AUX_STAGE) & (pr.params_hash == aux_h))
                ).label("is_current"),
                pr.status,
                pr.error,
                pr.n_total,
                pr.n_aoi,
                pr.n_qc,
                pr.n_cells,
                pr.elapsed_s,
                pr.processed_at,
            )
            .join(RawFile, RawFile.id == pr.raw_file_id)
            .where(*conds)
            .order_by(pr.processed_at.desc(), pr.id.desc())
            .limit(limit)
            .offset(offset)
        )
    ).mappings()
    return [dict(r) for r in rows], total, h


__all__ = [
    "AUX_STAGE",
    "GRID_STAGE",
    "PROCESSING_STATES",
    "Page",
    "current_aux_hash",
    "current_grid_hash",
    "overview",
    "processing_runs",
    "raw_files",
]
