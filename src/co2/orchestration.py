"""Các bước của DAG Airflow, viết thành hàm thường để **test không cần Airflow**.

Tệp DAG (``dags/``) chỉ gọi các hàm ở đây và đổi lỗi thành ngữ nghĩa Airflow:

- ``FatalError``  → ``AirflowFailException`` (fail ngay, **không retry**);
- lỗi khác        → để Airflow retry theo ``retries`` / ``retry_delay`` của task.

Mỗi hàm trả ``dict`` chỉ gồm kiểu JSON (chuỗi, số, danh sách) vì kết quả đi qua XCom.

Module này là lớp keo nằm *trên* ``co2.ingestion`` và ``co2.processing`` (hai module đó không
import nhau và không import module này), nên được phép import cả hai.
"""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime

from co2 import domain

log = logging.getLogger(__name__)


class FatalError(Exception):
    """Lỗi cấu hình/xác thực: chạy lại vô ích, DAG phải fail ngay không retry."""


class IngestIncomplete(Exception):
    """Có tệp tải/đăng ký lỗi. Tệp đã đăng ký được giữ, nên retry chỉ tải phần còn thiếu."""


def parse_day(value: str | date | None, name: str) -> date | None:
    """``None``/chuỗi rỗng → ``None``; ``YYYY-MM-DD`` → ``date``; sai định dạng → ``FatalError``."""
    if value is None or value == "":
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except ValueError as e:
        raise FatalError(f"tham số {name}={value!r} không phải ngày YYYY-MM-DD") from e


# ---------------------------------------------------------------- M1
def ingest_step(
    *,
    start: str | date | None = None,
    end: str | date | None = None,
    lookback_days: int | None = None,
    retry_rejected: bool = False,
    **run_kwargs,
) -> dict:
    """Một lượt thu nhận OCO-2 (``run_ingest``), có phân loại kết quả cho DAG.

    - Không có ``start``: tăng dần từ watermark; có ``start``: backfill.
    - Không có tệp mới (NASA đăng trễ): **thành công** với ``registered = 0``.
    - Tệp ``REJECTED`` (hỏng thật ở nguồn): ghi cảnh báo, **không** làm fail (lần sau bị bỏ qua).
    - Tệp **lỗi** (mạng, ghi S3...): ``IngestIncomplete`` để Airflow retry; tệp đã đăng ký không
      bị tải lại nên retry rẻ.
    - Sai xác thực hoặc thiếu watermark mà không có ``start``: ``FatalError``.

    ``run_kwargs`` chuyển thẳng cho ``run_ingest`` (test truyền ``connector``, ``engine``...).
    """
    from co2.ingestion import NoWatermarkError, run_ingest
    from co2.ingestion.pipeline import DEFAULT_LOOKBACK_DAYS

    try:
        summary = run_ingest(
            start=parse_day(start, "start"),
            end=parse_day(end, "end"),
            lookback_days=DEFAULT_LOOKBACK_DAYS if lookback_days is None else int(lookback_days),
            retry_rejected=bool(retry_rejected),
            **run_kwargs,
        )
    except NoWatermarkError as e:
        raise FatalError(str(e)) from e
    except ValueError as e:  # start sau end
        raise FatalError(str(e)) from e
    # Lỗi tìm kiếm (hết retry nội bộ) là IngestionError khác: để nó nổi lên, Airflow sẽ retry.

    log.info("\n%s", summary.format())
    if summary.auth_error:
        raise FatalError(f"lỗi xác thực NASA Earthdata: {summary.auth_error}")
    if summary.rejected:
        log.warning("%d tệp bị REJECTED (hỏng ở nguồn, sẽ bị bỏ qua)", len(summary.rejected))
    if summary.failed:
        raise IngestIncomplete(
            f"{len(summary.failed)}/{summary.found} tệp lỗi: "
            + "; ".join(f"{n}: {why}" for n, why in summary.failed[:3])
        )
    return {
        "mode": summary.mode,
        "start": summary.start.isoformat(),
        "end": summary.end.isoformat(),
        "found": summary.found,
        "skipped": summary.skipped,
        "registered": summary.registered,
        "rejected": [[n, why] for n, why in summary.rejected],
    }


# ---------------------------------------------------------------- M4
def process_step(
    *,
    start: str | date | None = None,
    end: str | date | None = None,
    force: bool = False,
    dask_address: str | None = None,
    client=None,
    today: date | None = None,
    **run_kwargs,
) -> dict:
    """Xử lý (QC → AOI → lưới ngày + sounding) các tệp RAW **chưa xử lý** với tham số hiện tại.

    Không có ``start``/``end``: quét toàn bộ danh mục (``TIME_START`` → hôm nay) và chỉ xử lý tệp
    chưa có dòng ``OK`` trong ``processing_runs`` — nên cũng tự thử lại tệp lỗi của lần trước và
    không phụ thuộc DAG nào đã đẩy sự kiện. ``force`` xử lý lại cả tệp đã xong, nên **bắt buộc có
    ``start``** để không vô ý làm lại cả kho.

    ``dask_address`` (``tcp://host:8786``): nối vào Dask service; ``client`` truyền sẵn (test); cả
    hai trống thì chạy tuần tự trong tiến trình. Lỗi của từng tệp **không** ném ra: nằm trong
    ``errors`` để DAG quyết định (xem ``dags/dag_process_xco2.py``).
    """
    from co2.processing.pipeline import run

    s, e = parse_day(start, "start"), parse_day(end, "end")
    if force and s is None:
        raise FatalError("force=true phải kèm start (và nên kèm end) để không xử lý lại cả kho")
    s = s or domain.TIME_START
    e = e or today or datetime.now(UTC).date()
    if s > e:
        raise FatalError(f"start {s} sau end {e}")

    own_client = None
    if client is None and dask_address:
        from dask.distributed import Client

        client = own_client = Client(dask_address, timeout="30s")
        log.info("Dask: %s, %d worker", dask_address, len(client.scheduler_info()["workers"]))
    try:
        summary = run(s, e, client=client, force=bool(force), **run_kwargs)
    finally:
        if own_client is not None:
            own_client.close()  # chỉ đóng kết nối; cluster là dịch vụ riêng

    log.info("\n%s", summary.format())
    return {
        "start": s.isoformat(),
        "end": e.isoformat(),
        "params_hash": summary.params_hash,
        "n_files": summary.n_files,
        "skipped": summary.skipped,
        "ok": summary.ok,
        "ok_days": sorted(d.isoformat() for d in summary.ok_days),
        "errors": [[n, why] for n, why in summary.errors],
    }


def monthly_step(ok_days: list[str], **run_kwargs) -> dict:
    """Gộp lại lưới tháng của **các tháng có ngày vừa xử lý xong** (lưới tháng không tự cập nhật).

    Rỗng (không có ngày mới) → không làm gì. ``run_kwargs`` chuyển cho ``run_monthly``.
    """
    from co2.processing.monthly import run_monthly

    months = sorted({(d.year, d.month) for d in (date.fromisoformat(x) for x in ok_days)})
    written = []
    for year, month in months:
        first = date(year, month, 1)
        summary = run_monthly(first, first, **run_kwargs)
        log.info("\n%s", summary.format())
        written += [m.label for m in summary.months if m.written]
    return {"months": [f"{y:04d}-{m:02d}" for y, m in months], "written": written}


__all__ = [
    "FatalError",
    "IngestIncomplete",
    "ingest_step",
    "monthly_step",
    "parse_day",
    "process_step",
]
