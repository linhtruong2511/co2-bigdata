"""M4 discover: chọn tệp RAW cần xử lý bằng cách truy vấn danh mục ``raw_files``.

Thay cho việc quét thư mục + manifest của prototype. Ngày của tệp lấy từ **tên tệp**
(``domain.source_day_from_name``), không từ ``time_start``: có tệp ngày D bắt đầu lúc 23:59:59 ngày
D-1, lọc theo thời gian sẽ xếp nhầm ngày.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import Engine

from co2 import domain
from co2.storage.catalog import list_raw_files

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class RawTask:
    """Một tệp RAW cần xử lý (nhỏ, chỉ gồm kiểu cơ bản nên gửi sang worker Dask được)."""

    raw_file_id: int
    file_name: str
    object_key: str
    checksum: str | None
    size_bytes: int | None
    day: date
    source: str = domain.OCO2_SOURCE
    version: str = domain.OCO2_VERSION


def discover(
    start: date,
    end: date,
    *,
    source: str = domain.OCO2_SOURCE,
    product: str | None = None,
    version: str | None = None,
    engine: Engine | None = None,
) -> list[RawTask]:
    """Tệp ``REGISTERED`` có ngày (theo tên tệp) trong ``[start, end]``, sắp theo ngày.

    ``product=None`` → sản phẩm mặc định của ``source``; ``version=None`` → không lọc phiên bản
    (mọi phiên bản). Mỗi ngày **một** tệp: nếu có nhiều ứng viên (phát hành lại dưới tên khác,
    hoặc nhiều phiên bản), chọn theo ``(version, file_name)`` lớn nhất (phiên bản mới nhất, rồi
    mốc xử lý mới nhất) và ghi cảnh báo, để một ngày không bị tính hai lần.
    Tệp REJECTED không bao giờ được chọn. Tên tệp sai mẫu bị bỏ qua (cảnh báo).
    """
    if start > end:
        raise ValueError(f"start {start} sau end {end}")
    prod = product or domain.default_product_for(source)  # ValueError nếu nguồn lạ
    # Nới 1 ngày hai đầu: lọc của catalog theo *giao khoảng thời gian*, còn ngày chuẩn là theo tên
    rows = list_raw_files(
        source=source,
        product=prod,
        version=version,
        status="REGISTERED",
        start=start - timedelta(days=1),
        end=end + timedelta(days=1),
        engine=engine,
    )
    by_day: dict[date, list] = {}
    for r in rows:
        try:
            day = domain.source_day_from_name(source, r.file_name)
        except ValueError as e:
            log.warning("bỏ qua %s", e)
            continue
        if start <= day <= end:
            by_day.setdefault(day, []).append(r)

    tasks = []
    for day in sorted(by_day):
        cands = sorted(by_day[day], key=lambda r: (r.version, r.file_name))
        if len(cands) > 1:
            log.warning(
                "%s có %d tệp (%s); chọn %s",
                day,
                len(cands),
                ", ".join(r.file_name for r in cands),
                cands[-1].file_name,
            )
        r = cands[-1]
        tasks.append(
            RawTask(
                r.id,
                r.file_name,
                r.object_key,
                r.checksum,
                r.size_bytes,
                day,
                source=source,
                version=r.version,
            )
        )
    return tasks
