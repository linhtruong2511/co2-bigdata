"""Luật kiểm tham số khi kích hoạt run của hai DAG (`dag_ingest_sources`, `dag_process_xco2`).

Là **một nguồn sự thật** cho hai nơi dùng chúng:

- ``co2.orchestration`` (chạy trong task Airflow; đổi ``ParamError`` thành ``FatalError`` để fail ngay,
  không retry);
- ``co2.api.pipelines`` (``POST /admin/pipelines/{dag_id}/runs``; đổi thành HTTP 422 *trước khi* gọi
  Airflow, để người dùng biết ngay thay vì thấy run đỏ sau vài giây).

Vì thế module này chỉ chứa hàm **thuần**, chỉ import thư viện chuẩn và ``co2.domain``: không được
kéo ``co2.ingestion``/``co2.processing`` (h5py, earthaccess, dask) vào tiến trình API
(``tests/test_package_layout.py`` kiểm).
"""

from __future__ import annotations

from datetime import UTC, date, datetime

from co2 import domain

#: Giới hạn trên của ``lookback_days`` (tăng dần lùi bao nhiêu ngày so với watermark). Backfill dài dùng ``start``.
MAX_LOOKBACK_DAYS = 366

#: Giá trị ``source`` của ``dag_process_xco2`` để xử lý mọi nguồn có RAW.
PROCESS_ALL = "all"


class ParamError(ValueError):
    """Tham số run không hợp lệ (chạy lại vô ích cho tới khi sửa tham số)."""


def parse_day(value: str | date | None, name: str) -> date | None:
    """``None``/chuỗi rỗng → ``None``; ``YYYY-MM-DD`` → ``date``; sai định dạng → ``ParamError``."""
    if value is None or value == "":
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except ValueError as e:
        raise ParamError(f"tham số {name}={value!r} không phải ngày YYYY-MM-DD") from e


def check_ingest_source(value: object) -> str:
    """Nguồn thu nhận: một khóa của ``domain.SOURCES`` (mặc định ``oco2`` nếu để trống)."""
    if value is None or value == "":
        return domain.OCO2_SOURCE
    if not isinstance(value, str) or value not in domain.SOURCES:
        raise ParamError(f"tham số source={value!r} phải thuộc {sorted(domain.SOURCES)}")
    return value


def check_process_source(value: object) -> str:
    """Nguồn xử lý: ``all`` (mọi nguồn sounding và ERA5), một nguồn sounding hoặc ``era5``.

    Để trống = ``all``.
    """
    if value is None or value == "":
        return PROCESS_ALL
    if not isinstance(value, str) or (value != PROCESS_ALL and value not in domain.SOURCES):
        raise ParamError(
            f"tham số source={value!r} phải là {PROCESS_ALL!r} hoặc thuộc {sorted(domain.SOURCES)}"
        )
    return value


def check_lookback_days(value: object) -> int:
    """Số nguyên trong ``[0, MAX_LOOKBACK_DAYS]``. ``True``/``False`` không phải số ngày hợp lệ."""
    if isinstance(value, bool) or not isinstance(value, int | str):
        raise ParamError(f"tham số lookback_days={value!r} phải là số nguyên")
    try:
        n = int(value)
    except ValueError as e:
        raise ParamError(f"tham số lookback_days={value!r} phải là số nguyên") from e
    if not 0 <= n <= MAX_LOOKBACK_DAYS:
        raise ParamError(
            f"lookback_days={n} ngoài khoảng 0..{MAX_LOOKBACK_DAYS} "
            "(backfill dài hơn thì dùng start)"
        )
    return n


def check_ingest_window(
    start: str | date | None, end: str | date | None
) -> tuple[date | None, date | None]:
    """Ngày bắt đầu/kết thúc của thu nhận (đều tùy chọn); có cả hai thì ``start <= end``."""
    s, e = parse_day(start, "start"), parse_day(end, "end")
    if s is not None and e is not None and s > e:
        raise ParamError(f"start {s} sau end {e}")
    return s, e


def resolve_process_window(
    start: str | date | None,
    end: str | date | None,
    *,
    force: bool = False,
    today: date | None = None,
) -> tuple[date, date]:
    """Khoảng ngày thật của ``process_step``: không có ``start`` thì từ ``domain.TIME_START``, không có
    ``end`` thì hôm nay (UTC). ``force`` **bắt buộc có ``start``** để không vô ý xử lý lại cả kho."""
    s, e = parse_day(start, "start"), parse_day(end, "end")
    if force and s is None:
        raise ParamError("force=true phải kèm start (và nên kèm end) để không xử lý lại cả kho")
    s = s or domain.TIME_START
    e = e or today or datetime.now(UTC).date()
    if s > e:
        raise ParamError(f"start {s} sau end {e}")
    return s, e
