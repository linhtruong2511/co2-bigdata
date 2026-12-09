"""M1.2 Downloader: tải một tệp có retry giãn cách tăng dần và kiểm tra kích thước/checksum.

"Resume" ở **mức tệp**: tệp dở dang không bao giờ mang tên thật (connector ghi tệp tạm rồi đổi
tên), nên lần thử lại tải lại cả tệp. Tệp OCO-2 Lite khoảng 60 MB nên không đáng tự cài Range.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from pathlib import Path

from co2.ingestion.base import RemoteFile, SourceConnector
from co2.ingestion.errors import TransientDownloadError
from co2.storage.raw_io import file_sha256

log = logging.getLogger(__name__)

# Giây chờ trước lần thử lại thứ 1, 2, 3 (giãn cách tăng dần)
DEFAULT_DELAYS: tuple[float, ...] = (1.0, 4.0, 16.0)


def with_retry[T](
    fn: Callable[[], T],
    *,
    delays: tuple[float, ...] = DEFAULT_DELAYS,
    sleep: Callable[[float], None] = time.sleep,
    describe: str = "",
) -> T:
    """Gọi ``fn``; gặp ``TransientDownloadError`` thì chờ ``delays[i]`` giây rồi thử lại.

    Tổng số lần gọi tối đa = ``1 + len(delays)`` (mặc định 1 lần đầu + 3 lần retry). Lỗi khác
    (``AuthenticationError``, ``DownloadError``…) ném ngay, không retry. Hết lượt thì ném lại
    lỗi tạm thời cuối cùng.
    """
    for attempt in range(len(delays) + 1):
        try:
            return fn()
        except TransientDownloadError as e:
            if attempt == len(delays):
                raise
            wait = delays[attempt]
            log.warning(
                "%s lỗi tạm thời (lần %d/%d): %s; thử lại sau %gs",
                describe or "tải",
                attempt + 1,
                len(delays) + 1,
                e,
                wait,
            )
            sleep(wait)
    raise AssertionError("không tới được")  # pragma: no cover


def download_with_retry(
    connector: SourceConnector,
    file: RemoteFile,
    out_dir: Path,
    *,
    delays: tuple[float, ...] = DEFAULT_DELAYS,
    sleep: Callable[[float], None] = time.sleep,
) -> Path:
    """Tải ``file`` bằng ``connector`` với retry; kiểm tra kích thước (và checksum nếu nguồn có).

    Tải xong mà sai kích thước/checksum coi là lỗi tạm thời (tệp bị cắt giữa chừng) → xóa tệp,
    tải lại. Checksum chỉ đối chiếu khi ``file.checksum`` có (SHA-256).
    """

    def attempt() -> Path:
        path = connector.download(file, out_dir)
        try:
            _check(path, file)
        except TransientDownloadError:
            path.unlink(missing_ok=True)
            raise
        return path

    return with_retry(attempt, delays=delays, sleep=sleep, describe=f"tải {file.name}")


def _check(path: Path, file: RemoteFile) -> None:
    size = path.stat().st_size
    if file.size_bytes is not None and abs(size - file.size_bytes) > file.size_tolerance:
        raise TransientDownloadError(
            f"{file.name}: nhận {size} byte, nguồn công bố {file.size_bytes} byte"
        )
    if file.checksum is not None:
        digest = file_sha256(path)
        if digest != file.checksum:
            raise TransientDownloadError(
                f"{file.name}: checksum {digest[:12]}… khác nguồn công bố {file.checksum[:12]}…"
            )
