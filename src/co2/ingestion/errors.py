"""Lỗi của M1 thu nhận. Phân loại để lớp gọi (CLI, DAG) quyết định retry hay dừng.

- ``AuthenticationError``: sai/thiếu thông tin xác thực hoặc chưa cấp quyền → **dừng cả lượt,
  không retry** (kiến trúc M1, mục "Lỗi").
- ``TransientDownloadError``: lỗi mạng/máy chủ tạm thời → retry giãn cách tăng dần.
- ``DownloadError``: lỗi vĩnh viễn của một tệp (vd 404) → ghi nhận, chạy tiếp tệp khác.
"""

from __future__ import annotations


class IngestionError(Exception):
    """Gốc của mọi lỗi thu nhận."""


class AuthenticationError(IngestionError):
    """Xác thực Earthdata thất bại (hoặc bị từ chối giữa chừng): không retry."""


class TransientDownloadError(IngestionError):
    """Lỗi tạm thời khi tải (mạng, timeout, HTTP 5xx/429): đáng retry."""


class DownloadError(IngestionError):
    """Lỗi vĩnh viễn khi tải một tệp: retry vô ích."""


class NoWatermarkError(IngestionError):
    """Thu nhận tăng dần nhưng danh mục chưa có tệp nào để làm mốc, và không có ``start``."""
