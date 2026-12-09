"""M1.1 Source Connector: giao diện chung của mọi nguồn (plugin).

Thêm nguồn mới (GOSAT…) = thêm một lớp con, không sửa pipeline.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from co2.ingestion.validator import Validation


@dataclass(frozen=True)
class RemoteFile:
    """Một tệp ở nguồn xa.

    ``ref`` là đối tượng gốc của nguồn (granule…), chỉ connector hiểu. ``size_bytes`` và
    ``checksum`` (SHA-256 hex) chỉ có khi nguồn công bố; pipeline dùng để kiểm tra tải lỗi.
    ``size_tolerance`` là số byte được phép lệch khi so ``size_bytes`` (nguồn công bố kích thước
    làm tròn, vd ACOS); 0 = phải khớp từng byte.
    """

    name: str
    day: date
    ref: object = None
    size_bytes: int | None = None
    checksum: str | None = None
    size_tolerance: int = 0


class SourceConnector(ABC):
    """Giao diện ``search() / download() / validate()`` (kiến trúc M1.1)."""

    @abstractmethod
    def search(self, start: date, end: date) -> list[RemoteFile]:
        """Tệp có ngày trong ``[start, end]`` (gồm hai đầu), sắp theo ngày rồi tên."""

    def prefetch(self, files: list[RemoteFile], out_dir: Path) -> None:
        """Gọi một lần **trước** vòng tải, với các tệp sắp tải (mặc định không làm gì).

        Cho nguồn tải hiệu quả hơn theo lô (ERA5: một yêu cầu CDS cho cả tháng rồi tách theo ngày).
        Tệp chuẩn bị sẵn nằm dưới ``out_dir``; ``download`` sau đó chỉ việc trả tệp đó. Lỗi ở đây
        không làm hỏng lượt: ``AuthenticationError`` dừng cả lượt, lỗi khác được ghi log và
        ``download`` tự tải từng tệp.
        """

    @abstractmethod
    def download(self, file: RemoteFile, out_dir: Path) -> Path:
        """Tải **một** tệp vào ``out_dir``, trả đường dẫn. Lỗi: xem ``co2.ingestion.errors``.

        Không tự retry (việc của ``downloader``); không để lại tệp dở dang dưới tên thật.
        """

    @abstractmethod
    def validate(self, path: Path, file: RemoteFile | None = None) -> Validation:
        """Kiểm tra một tệp đã tải (không ghi gì vào RAW/danh mục)."""
