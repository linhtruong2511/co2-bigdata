"""Đọc kho dữ liệu từ Postgres cho trang quản trị (U2.1–U2.4): `raw_files` + `processing_runs`.

Chỉ đọc, bất đồng bộ (asyncpg), dùng model của `co2.storage.models` (nguồn sự thật của schema).

**Trạng thái xử lý của một tệp RAW** (chỉ tính cho tệp OCO-2 và GOSAT-2 `REGISTERED`, công đoạn `grid`), so với
`params_hash` **hiện hành** (băm của `Params()` mặc định, đúng cái `processing.run()` dùng):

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
from co2.processing.params import Params
from co2.storage.models import RAW_FILE_STATUSES, ProcessingRun, RawFile

#: Công đoạn của M4 (khớp `co2.processing.pipeline.STAGE`; có test giữ hai nơi đồng nhất).
GRID_STAGE = "grid"
PROCESSING_STATES = ("OK", "ERROR", "STALE", "PENDING")


def current_grid_hash() -> str:
    """`params_hash` mà `processing.run()` đang dùng (tham số mặc định)."""
    return Params().hash()


def _bounds(start: date | None, end: date | None) -> list[Any]:
    """Giao khoảng `[time_start, time_end]` của tệp với ngày UTC `start..end` (gồm cả hai đầu); như `catalog.list_raw_files`."""
    conds = []
    if start is not None:
        conds.append(RawFile.time_end >= datetime.combine(start, time.min, UTC))
    if end is not None:
        conds.append(RawFile.time_start < datetime.combine(end + timedelta(days=1), time.min, UTC))
    return conds


def _files_select(params_hash: str):
    """`SELECT` tệp RAW + trạng thái xử lý (`processing`) + lỗi gần nhất (`processing_error`); mỗi tệp đúng một dòng."""
    pr = ProcessingRun
    agg = (
        select(
            pr.raw_file_id.label("raw_file_id"),
            func.bool_or(and_(pr.params_hash == params_hash, pr.status == "OK")).label("ok"),
            func.bool_or(and_(pr.params_hash == params_hash, pr.status == "ERROR")).label("err"),
        )
        .where(pr.stage == GRID_STAGE)
        .group_by(pr.raw_file_id)
        .subquery()
    )
    # Tệp vệ tinh (OCO-2 + GOSAT-2) mới có trạng thái xử lý; nguồn khác (trạm) thì NULL.
    applicable = and_(
        RawFile.source.in_((domain.OCO2_SOURCE, domain.GOSAT2_SOURCE)),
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
            pr.stage == GRID_STAGE,
            pr.params_hash == params_hash,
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
    sub = _files_select(h).subquery("f")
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

    sub = _files_select(h).subquery("f")
    counts = dict(
        (
            await session.execute(
                select(sub.c.processing, func.count())
                .where(sub.c.processing.is_not(None))
                .group_by(sub.c.processing)
            )
        ).all()
    )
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
            "by_state": {k: int(counts.get(k, 0)) for k in PROCESSING_STATES},
        },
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
    băm hiện hành *và* công đoạn `grid`)."""
    h = current_grid_hash()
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
                ((pr.stage == GRID_STAGE) & (pr.params_hash == h)).label("is_current"),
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
    "GRID_STAGE",
    "PROCESSING_STATES",
    "Page",
    "current_grid_hash",
    "overview",
    "processing_runs",
    "raw_files",
]
