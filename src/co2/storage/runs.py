"""Lịch sử xử lý tệp RAW (`processing_runs`): ghi một lần xử lý, hỏi "tệp này cần xử lý lại không".

Bảng chỉ thêm dòng (không ghi đè). Một tệp **không cần** xử lý lại ở một `stage` khi đã có
dòng `OK` cùng `params_hash`; chưa xử lý, chỉ có dòng `ERROR`, hoặc đã đổi tham số thì cần.
`params_hash` không phủ thay đổi code: đổi code mà muốn xử lý lại thì dùng ``force=True``.
"""

from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import Engine, select
from sqlalchemy.dialects.postgresql import insert

from co2.storage.db import get_engine
from co2.storage.models import PROCESSING_STATUSES, ProcessingRun


def record_processing_run(
    *,
    raw_file_id: int,
    stage: str,
    params_hash: str,
    status: str,
    error: str | None = None,
    n_total: int | None = None,
    n_aoi: int | None = None,
    n_qc: int | None = None,
    n_cells: int | None = None,
    elapsed_s: float | None = None,
    engine: Engine | None = None,
) -> int:
    """Thêm một dòng lịch sử (luôn là dòng mới) và trả về `id`.

    `status` là ``OK`` hoặc ``ERROR``; ``ERROR`` bắt buộc có `error`. `raw_file_id` phải tồn tại
    trong `raw_files` (khóa ngoại).
    """
    if status not in PROCESSING_STATUSES:
        raise ValueError(f"status phải thuộc {PROCESSING_STATUSES}, nhận được {status!r}")
    if status == "ERROR" and not error:
        raise ValueError("status ERROR bắt buộc có error")
    stmt = (
        insert(ProcessingRun)
        .values(
            raw_file_id=raw_file_id,
            stage=stage,
            params_hash=params_hash,
            status=status,
            error=error,
            n_total=n_total,
            n_aoi=n_aoi,
            n_qc=n_qc,
            n_cells=n_cells,
            elapsed_s=elapsed_s,
        )
        .returning(ProcessingRun.id)
    )
    with (engine or get_engine()).begin() as conn:
        return conn.execute(stmt).scalar_one()


def filter_needing_processing(
    raw_file_ids: Iterable[int],
    *,
    stage: str,
    params_hash: str,
    force: bool = False,
    engine: Engine | None = None,
) -> list[int]:
    """Trong `raw_file_ids`, những tệp cần xử lý (giữ thứ tự đầu vào, bỏ trùng).

    Một truy vấn cho cả danh sách (không phải N truy vấn). ``force=True`` → trả về tất cả.
    """
    ids = list(dict.fromkeys(raw_file_ids))
    if force or not ids:
        return ids
    stmt = select(ProcessingRun.raw_file_id).where(
        ProcessingRun.raw_file_id.in_(ids),
        ProcessingRun.stage == stage,
        ProcessingRun.params_hash == params_hash,
        ProcessingRun.status == "OK",
    )
    with (engine or get_engine()).connect() as conn:
        done = set(conn.execute(stmt).scalars())
    return [i for i in ids if i not in done]


def needs_processing(
    raw_file_id: int,
    *,
    stage: str,
    params_hash: str,
    force: bool = False,
    engine: Engine | None = None,
) -> bool:
    """Tệp này có cần xử lý (lại) ở `stage` với `params_hash` không."""
    return bool(
        filter_needing_processing(
            [raw_file_id], stage=stage, params_hash=params_hash, force=force, engine=engine
        )
    )
