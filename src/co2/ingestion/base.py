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
    """

    name: str
    day: date
    ref: object = None
    size_bytes: int | None = None
    checksum: str | None = None


class SourceConnector(ABC):
    """Giao diện ``search() / download() / validate()`` (kiến trúc M1.1)."""

    @abstractmethod
    def search(self, start: date, end: date) -> list[RemoteFile]:
        """Tệp có ngày trong ``[start, end]`` (gồm hai đầu), sắp theo ngày rồi tên."""

    @abstractmethod
    def download(self, file: RemoteFile, out_dir: Path) -> Path:
        """Tải **một** tệp vào ``out_dir``, trả đường dẫn. Lỗi: xem ``co2.ingestion.errors``.

        Không tự retry (việc của ``downloader``); không để lại tệp dở dang dưới tên thật.
        """

    @abstractmethod
    def validate(self, path: Path, file: RemoteFile | None = None) -> Validation:
        """Kiểm tra một tệp đã tải (không ghi gì vào RAW/danh mục)."""
