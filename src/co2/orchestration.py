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
from datetime import date

from co2 import domain, run_params

log = logging.getLogger(__name__)


class FatalError(Exception):
    """Lỗi cấu hình/xác thực: chạy lại vô ích, DAG phải fail ngay không retry."""


class IngestIncomplete(Exception):
    """Có tệp tải/đăng ký lỗi. Tệp đã đăng ký được giữ, nên retry chỉ tải phần còn thiếu."""


def parse_day(value: str | date | None, name: str) -> date | None:
    """``None``/chuỗi rỗng → ``None``; ``YYYY-MM-DD`` → ``date``; sai định dạng → ``FatalError``."""
    try:
        return run_params.parse_day(value, name)
    except run_params.ParamError as e:
        raise FatalError(str(e)) from e


# ---------------------------------------------------------------- M1
def ingest_step(
    *,
    start: str | date | None = None,
    end: str | date | None = None,
    lookback_days: int | None = None,
    retry_rejected: bool = False,
    source: str | None = None,
    **run_kwargs,
) -> dict:
    """Một lượt thu nhận của ``source`` (``run_ingest``; mặc định OCO-2), có phân loại kết quả cho DAG.

    - Không có ``start``: tăng dần từ watermark **của nguồn đó**; có ``start``: backfill.
    - Không có tệp mới (NASA đăng trễ): **thành công** với ``registered = 0``.
    - Tệp ``REJECTED`` (hỏng thật ở nguồn): ghi cảnh báo, **không** làm fail (lần sau bị bỏ qua).
    - Tệp **lỗi** (mạng, ghi S3...): ``IngestIncomplete`` để Airflow retry; tệp đã đăng ký không
      bị tải lại nên retry rẻ.
    - Sai xác thực hoặc thiếu watermark mà không có ``start``: ``FatalError``.
    - ``source`` sai (không thuộc ``domain.SOURCES``): ``FatalError``.

    ``run_kwargs`` chuyển thẳng cho ``run_ingest`` (test truyền ``connector``, ``engine``...).
    """
    from co2.ingestion import NoWatermarkError, run_ingest
    from co2.ingestion.pipeline import DEFAULT_LOOKBACK_DAYS

    try:
        src = run_params.check_ingest_source(source)
        s, e = run_params.check_ingest_window(start, end)
        lookback = (
            DEFAULT_LOOKBACK_DAYS
            if lookback_days is None
            else run_params.check_lookback_days(lookback_days)
        )
        summary = run_ingest(
            source=src,
            start=s,
            end=e,
            lookback_days=lookback,
            retry_rejected=bool(retry_rejected),
            **run_kwargs,
        )
    except NoWatermarkError as e:
        raise FatalError(str(e)) from e
    except ValueError as e:  # ParamError (là ValueError) và start sau end từ run_ingest
        raise FatalError(str(e)) from e
    # Lỗi tìm kiếm (hết retry nội bộ) là IngestionError khác: để nó nổi lên, Airflow sẽ retry.

    log.info("\n%s", summary.format())
    if summary.auth_error:
        raise FatalError(f"lỗi xác thực nguồn {src}: {summary.auth_error}")
    if summary.rejected:
        log.warning("%d tệp bị REJECTED (hỏng ở nguồn, sẽ bị bỏ qua)", len(summary.rejected))
    if summary.failed:
        raise IngestIncomplete(
            f"{len(summary.failed)}/{summary.found} tệp lỗi: "
            + "; ".join(f"{n}: {why}" for n, why in summary.failed[:3])
        )
    return {
        "source": src,
        "mode": summary.mode,
        "start": summary.start.isoformat(),
        "end": summary.end.isoformat(),
        "found": summary.found,
        "skipped": summary.skipped,
        "registered": summary.registered,
        "rejected": [[n, why] for n, why in summary.rejected],
    }


# ---------------------------------------------------------------- M4
#: Tham số hạ tầng của ``process_step`` mà ``run_aux`` nhận (``product``/``write_soundings`` chỉ có ở ``run``).
_AUX_KWARGS = frozenset({"version", "layout", "tmp_root", "engine", "fs", "record_runs"})


def process_step(
    *,
    start: str | date | None = None,
    end: str | date | None = None,
    force: bool = False,
    dask_address: str | None = None,
    client=None,
    today: date | None = None,
    source: str | None = None,
    **run_kwargs,
) -> dict:
    """Xử lý (QC → AOI → lưới ngày + sounding) các tệp RAW **chưa xử lý** với tham số hiện tại.

    ``source``: một nguồn sounding (``domain.SOUNDING_SOURCES``) xử lý riêng nguồn đó → lưới XCO2;
    ``"era5"`` → lưới phụ trợ (M4.6, ``co2.processing.auxiliary``); ``"all"`` hoặc để trống (mà không truyền
    ``version``) xử lý lần lượt mọi nguồn sounding rồi ERA5 (nguồn chưa có RAW thì không có gì để
    làm). Truyền ``version`` (test) mà không chọn ``source`` thì giữ hành vi cũ: chỉ OCO-2. Kết quả
    có thêm ``ok_days_by_source``.

    Không có ``start``/``end``: quét toàn bộ danh mục (``TIME_START`` → hôm nay) và chỉ xử lý tệp
    chưa có dòng ``OK`` trong ``processing_runs`` — nên cũng tự thử lại tệp lỗi của lần trước và
    không phụ thuộc DAG nào đã đẩy sự kiện. ``force`` xử lý lại cả tệp đã xong, nên **bắt buộc có
    ``start``** để không vô ý làm lại cả kho.

    ``dask_address`` (``tcp://host:8786``): nối vào Dask service; ``client`` truyền sẵn (test); cả
    hai trống thì chạy tuần tự trong tiến trình. Lỗi của từng tệp **không** ném ra: nằm trong
    ``errors`` để DAG quyết định (xem ``dags/dag_process_xco2.py``); tệp RAW đã mất khỏi S3 nằm ở
    ``missing`` (cảnh báo, không phải lỗi).
    """
    from co2.processing.auxiliary import run_aux
    from co2.processing.pipeline import run

    if source is not None:
        try:
            run_params.check_process_source(source)
        except run_params.ParamError as exc:
            raise FatalError(str(exc)) from exc
    if source == "all" or (source is None and "version" not in run_kwargs):
        sources: tuple[str, ...] = (*domain.SOUNDING_SOURCES, *domain.AUX_SOURCES)
    else:
        sources = (source or domain.OCO2_SOURCE,)

    try:
        s, e = run_params.resolve_process_window(start, end, force=bool(force), today=today)
    except run_params.ParamError as exc:
        raise FatalError(str(exc)) from exc

    own_client = None
    if client is None and dask_address:
        from dask.distributed import Client

        client = own_client = Client(dask_address, timeout="30s")
        log.info("Dask: %s, %d worker", dask_address, len(client.scheduler_info()["workers"]))
    summaries = {}
    try:
        for src in sources:
            kw = {"version": None, **run_kwargs}  # nhiều nguồn: mọi phiên bản của từng nguồn
            if domain.SOURCES[src].is_sounding:
                summaries[src] = run(s, e, client=client, force=bool(force), source=src, **kw)
            else:  # ERA5 → lưới phụ trợ; chỉ nhận các tham số hạ tầng của run_aux
                aux_kw = {k: v for k, v in kw.items() if k in _AUX_KWARGS}
                summaries[src] = run_aux(s, e, client=client, force=bool(force), **aux_kw)
    finally:
        if own_client is not None:
            own_client.close()  # chỉ đóng kết nối; cluster là dịch vụ riêng

    for src, summary in summaries.items():
        log.info("[%s]\n%s", src, summary.format())
    ok_by_source = {src: sorted(d.isoformat() for d in sm.ok_days) for src, sm in summaries.items()}
    first_summary = next(iter(summaries.values()))
    return {
        "start": s.isoformat(),
        "end": e.isoformat(),
        "params_hash": first_summary.params_hash,  # cùng `Params` nên mọi nguồn cùng băm
        "n_files": sum(sm.n_files for sm in summaries.values()),
        "skipped": sum(sm.skipped for sm in summaries.values()),
        "ok": sum(sm.ok for sm in summaries.values()),
        "ok_days": sorted({d for days in ok_by_source.values() for d in days}),
        "ok_days_by_source": ok_by_source,
        "errors": [[n, why] for sm in summaries.values() for n, why in sm.errors],
        # RAW có trong danh mục nhưng đã mất khỏi S3: chỉ cảnh báo, không tính là lỗi
        "missing": [n for sm in summaries.values() for n in sm.missing],
    }


def _is_sounding(source: str) -> bool:
    """ERA5 chỉ có lưới ngày phụ trợ: không có lưới tháng XCO2 để gộp."""
    return source in domain.SOURCES and domain.SOURCES[source].is_sounding


def monthly_step(ok_days: list[str] | dict[str, list[str]], **run_kwargs) -> dict:
    """Gộp lại lưới tháng của **các tháng có ngày vừa xử lý xong** (lưới tháng không tự cập nhật).

    ``ok_days`` là danh sách ngày (một nguồn, mặc định OCO-2 hoặc ``source=`` trong ``run_kwargs``)
    hoặc ``{nguồn: [ngày]}`` (từ ``process_step``). Với nhiều nguồn, nhãn tháng có tiền tố
    ``"<nguồn>:"``. Rỗng (không có ngày mới) → không làm gì. ``run_kwargs`` chuyển cho
    ``run_monthly``.
    """
    from co2.processing.monthly import run_monthly

    if isinstance(ok_days, dict):
        by_source = {src: days for src, days in ok_days.items() if _is_sounding(src)}
        prefix = len(by_source) > 1
    else:
        by_source = {run_kwargs.pop("source", domain.OCO2_SOURCE): ok_days}
        prefix = False

    all_months: list[str] = []
    written: list[str] = []
    for src, days in by_source.items():
        if not days:
            continue
        months = sorted({(d.year, d.month) for d in (date.fromisoformat(x) for x in days)})
        for year, month in months:
            first = date(year, month, 1)
            summary = run_monthly(first, first, source=src, **run_kwargs)
            log.info("[%s]\n%s", src, summary.format())
            tag = f"{src}:" if prefix else ""
            written += [f"{tag}{m.label}" for m in summary.months if m.written]
        all_months += [
            f"{src}:{y:04d}-{m:02d}" if prefix else f"{y:04d}-{m:02d}" for y, m in months
        ]
    return {"months": all_months, "written": written}


__all__ = [
    "FatalError",
    "IngestIncomplete",
    "ingest_step",
    "monthly_step",
    "parse_day",
    "process_step",
]
