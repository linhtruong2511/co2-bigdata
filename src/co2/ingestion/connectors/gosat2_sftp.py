"""Connector GOSAT-2 (NIES) qua SFTP: TANSO-FTS-2 SWIR Level 2 Full-Physics (``.h5``).

Máy chủ ``prdct.gosat-2.nies.go.jp`` (cần tài khoản GOSAT-2 của người dùng). Cấu trúc thư mục đã
kiểm trên máy chủ thật (2026-12-10)::

    /pub/releaseData/standardProduct/FTS-2_L2/SWFP/<version>/<năm>/GOSAT2TFTS2YYYYMMDD_02SWFPV<ver><…>.h5

``<version>`` là mã phiên bản (``0220``, ``0221``, ``0230``) và khớp mã trong tên tệp; mỗi ngày một
tệp (~2,6 MB). Ngày lấy từ tên tệp bằng ``domain.source_day_from_name`` (không dùng regex lỏng).

``paramiko`` chỉ được import **trong hàm** (extra ``ingestion``); test truyền ``session_factory``
giả (một ``contextmanager`` trả đối tượng có ``listdir_attr/stat/get``).

Phân loại lỗi (để pipeline biết retry hay dừng):

| Tình huống                                               | Lỗi ném ra               |
| -------------------------------------------------------- | ------------------------ |
| thiếu ``GOSAT2_USER``/``GOSAT2_PASSWORD``, sai mật khẩu   | ``AuthenticationError``  |
| lỗi mạng, timeout, SSH bị ngắt, tải cụt                  | ``TransientDownloadError`` |
| thiếu tệp trên máy chủ, lỗi quyền đọc                    | ``DownloadError``        |
"""

from __future__ import annotations

import contextlib
import logging
import os
from collections.abc import Callable, Iterator
from datetime import date
from pathlib import Path

from co2 import domain
from co2.ingestion.base import RemoteFile, SourceConnector
from co2.ingestion.errors import AuthenticationError, DownloadError, TransientDownloadError
from co2.ingestion.validator import Validation, validate_gosat2

log = logging.getLogger(__name__)

DEFAULT_HOST = "prdct.gosat-2.nies.go.jp"
DEFAULT_ROOT = "/pub/releaseData/standardProduct/FTS-2_L2/SWFP"
DEFAULT_PORT = 22
DEFAULT_TIMEOUT_S = 30.0


class Gosat2SftpConnector(SourceConnector):
    """GOSAT-2 SWFP của một ``version`` (mặc định ``domain.SOURCES['gosat2'].version``)."""

    def __init__(
        self,
        *,
        version: str | None = None,
        host: str = DEFAULT_HOST,
        root: str = DEFAULT_ROOT,
        port: int = DEFAULT_PORT,
        timeout: float = DEFAULT_TIMEOUT_S,
        aoi: tuple[float, float, float, float] = domain.AOI,
        session_factory: Callable[[], contextlib.AbstractContextManager] | None = None,
    ):
        self.version = (version or domain.SOURCES[domain.GOSAT2_SOURCE].version).removeprefix("v")
        self.host, self.root, self.port, self.timeout, self.aoi = (
            host,
            root.rstrip("/"),
            port,
            timeout,
            aoi,
        )
        self._session_factory = session_factory or self._paramiko_session

    # -- kết nối ---------------------------------------------------------------------

    @contextlib.contextmanager
    def _paramiko_session(self) -> Iterator:
        """Mở một phiên SFTP thật. Lỗi được đổi sang lỗi của M1 (xem bảng ở đầu tệp)."""
        user, password = os.getenv("GOSAT2_USER"), os.getenv("GOSAT2_PASSWORD")
        if not (user and password):
            raise AuthenticationError("thiếu GOSAT2_USER/GOSAT2_PASSWORD trong môi trường")
        import socket

        import paramiko

        transport = None
        try:
            sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
            transport = paramiko.Transport(sock)
            transport.banner_timeout = self.timeout
            transport.connect(username=user, password=password)
            sftp = paramiko.SFTPClient.from_transport(transport)
            sftp.get_channel().settimeout(self.timeout)
        except paramiko.AuthenticationException as e:
            if transport is not None:
                transport.close()
            raise AuthenticationError(f"đăng nhập SFTP {self.host} thất bại: {e}") from e
        except (paramiko.SSHException, OSError, EOFError) as e:
            if transport is not None:
                transport.close()
            raise TransientDownloadError(
                f"không kết nối được SFTP {self.host}: {type(e).__name__}: {e}"
            ) from e
        try:
            yield sftp
        finally:
            sftp.close()
            transport.close()

    @contextlib.contextmanager
    def _session(self) -> Iterator:
        """Phiên SFTP; lỗi mạng/SSH giữa chừng thành ``TransientDownloadError``."""
        with self._session_factory() as sftp:
            try:
                yield sftp
            except (AuthenticationError, DownloadError, TransientDownloadError):
                raise
            except FileNotFoundError:
                raise  # để nơi gọi quyết định (thiếu thư mục năm không phải lỗi)
            except PermissionError as e:
                raise DownloadError(f"không có quyền đọc trên {self.host}: {e}") from e
            except (OSError, EOFError) as e:
                raise TransientDownloadError(
                    f"lỗi SFTP {self.host}: {type(e).__name__}: {e}"
                ) from e
            except Exception as e:
                if type(e).__module__.startswith("paramiko"):
                    raise TransientDownloadError(
                        f"lỗi SSH {self.host}: {type(e).__name__}: {e}"
                    ) from e
                raise

    def list_versions(self) -> list[str]:
        """Các phiên bản có trên máy chủ (để chọn ``version``)."""
        with self._session() as sftp:
            return sorted(sftp.listdir(self.root))

    # -- giao diện -------------------------------------------------------------------

    def search(self, start: date, end: date) -> list[RemoteFile]:
        found: dict[str, RemoteFile] = {}
        with self._session() as sftp:
            for year in range(start.year, end.year + 1):
                directory = f"{self.root}/{self.version}/{year}"
                try:
                    entries = sftp.listdir_attr(directory)
                except FileNotFoundError:
                    log.info("không có thư mục %s (chưa có dữ liệu năm %d)", directory, year)
                    continue
                for entry in entries:
                    f = self._to_remote_file(
                        entry.filename, entry.st_size, f"{directory}/{entry.filename}"
                    )
                    if f is not None and start <= f.day <= end:
                        found[f.name] = f
        return sorted(found.values(), key=lambda f: (f.day, f.name))

    def download(self, file: RemoteFile, out_dir: Path) -> Path:
        out_dir.mkdir(parents=True, exist_ok=True)
        dest = out_dir / file.name
        part = dest.with_name(dest.name + ".part")
        try:
            with self._session() as sftp:
                try:
                    sftp.get(str(file.ref), str(part))
                except FileNotFoundError as e:
                    raise DownloadError(f"{file.name}: không còn trên máy chủ ({file.ref})") from e
            if file.size_bytes is not None and part.stat().st_size != file.size_bytes:
                raise TransientDownloadError(
                    f"{file.name}: nhận {part.stat().st_size} byte, máy chủ có {file.size_bytes} byte"
                )
            part.replace(dest)  # không bao giờ để tệp dở dang mang tên thật
        except BaseException:
            part.unlink(missing_ok=True)
            raise
        return dest

    def validate(self, path: Path, file: RemoteFile | None = None) -> Validation:
        return validate_gosat2(
            path,
            day=file.day if file else None,
            expected_checksum=file.checksum if file else None,
            aoi=self.aoi,
        )

    # -- thư mục → RemoteFile --------------------------------------------------------

    def _to_remote_file(self, name: str, size: int | None, ref: str) -> RemoteFile | None:
        if not name.endswith(domain.SOURCES[domain.GOSAT2_SOURCE].suffix):
            return None
        try:
            day = domain.source_day_from_name(domain.GOSAT2_SOURCE, name)
            name_version = domain.source_version_from_name(domain.GOSAT2_SOURCE, name)
        except ValueError as e:
            log.warning("%s: bỏ qua", e)
            return None
        if (
            name_version != self.version
        ):  # thư mục phiên bản này chứa tệp phiên bản khác: tránh trùng khóa
            log.warning(
                "%s: phiên bản %s khác thư mục %s, bỏ qua", name, name_version, self.version
            )
            return None
        return RemoteFile(name=name, day=day, ref=ref, size_bytes=size)
