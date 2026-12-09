"""Connector NASA Earthdata (GES DISC) cho sản phẩm Lite (OCO-2, OCO-3, ACOS GOSAT), dựa trên ``earthaccess``.

``earthaccess`` chỉ được import **trong hàm** (extra ``ingestion``); test truyền ``client`` giả.
Phân loại lỗi (để pipeline biết retry hay dừng):

| Tình huống                                              | Lỗi ném ra               |
| ------------------------------------------------------- | ------------------------ |
| thiếu biến môi trường / đăng nhập thất bại              | ``AuthenticationError``  |
| HTTP 401/403, token sai/hết hạn (CMR), chưa chấp nhận EULA | ``AuthenticationError`` |
| lỗi mạng, timeout, HTTP 5xx/429, dịch vụ Earthdata bảo trì | ``TransientDownloadError`` |
| HTTP 4xx khác (vd 404), granule không có liên kết dữ liệu | ``DownloadError``        |
"""

from __future__ import annotations

import logging
import os
import re
from datetime import date, timedelta
from pathlib import Path

from co2 import domain
from co2.ingestion.base import RemoteFile, SourceConnector
from co2.ingestion.errors import AuthenticationError, DownloadError, TransientDownloadError
from co2.ingestion.validator import Validation, validate_lite

log = logging.getLogger(__name__)

_DATA_SUFFIXES = (".nc4", ".nc", ".h5")
_STATUS = re.compile(r"Status code:\s*(\d{3})")
# CMR trả 401 với thân {"errors":["Token does not exist"]} và earthaccess ném RuntimeError(thân đó)
_AUTH_TEXT = re.compile(
    r"token (does not exist|has expired|is invalid)|invalid[_ ]token|unauthori[sz]ed|forbidden",
    re.IGNORECASE,
)


class EarthdataConnector(SourceConnector):
    """Sản phẩm Lite trên GES DISC của một nguồn (``oco2`` mặc định, ``oco3``, ``acos``).

    ``concept_id`` (lấy từ ``SourceSpec``, ghi đè được) gắn với đúng một phiên bản sản phẩm. Tên
    tệp tìm thấy phải khớp mẫu tên của nguồn (``oco3_LtCO2_...``…); tệp khác bị bỏ qua có cảnh báo.
    """

    def __init__(
        self,
        *,
        source: str = domain.OCO2_SOURCE,
        concept_id: str | None = None,
        aoi: tuple[float, float, float, float] = domain.AOI,
        client=None,
    ):
        spec = domain.source_spec(source)
        if spec.transport != "earthdata":
            raise ValueError(
                f"nguồn {source!r} không tải qua Earthdata (transport={spec.transport!r})"
            )
        self.source = source
        self.spec = spec
        self.concept_id = concept_id or spec.concept_id
        self.aoi = aoi
        self._client = client
        self._logged_in = False

    # -- earthaccess -----------------------------------------------------------------

    def _ea(self):
        if self._client is None:
            import earthaccess

            self._client = earthaccess
        return self._client

    def login(self) -> None:
        """Đăng nhập bằng biến môi trường. Sai thông tin → ``AuthenticationError`` (không thử lại)."""
        if self._logged_in:
            return
        has_pw = os.getenv("EARTHDATA_USERNAME") and os.getenv("EARTHDATA_PASSWORD")
        if not has_pw and not os.getenv("EARTHDATA_TOKEN"):
            raise AuthenticationError(
                "thiếu EARTHDATA_USERNAME/EARTHDATA_PASSWORD (hoặc EARTHDATA_TOKEN) trong môi trường"
            )
        ea = self._ea()
        try:
            auth = ea.login(strategy="environment")
        except Exception as e:
            if _is_network_error(e):
                raise TransientDownloadError(f"không đăng nhập được do lỗi mạng: {e}") from e
            raise AuthenticationError(f"đăng nhập Earthdata thất bại: {e}") from e
        if not getattr(auth, "authenticated", False):
            raise AuthenticationError(
                "đăng nhập Earthdata thất bại - kiểm tra thông tin trong .env"
            )
        self._logged_in = True

    # -- giao diện -------------------------------------------------------------------

    def search(self, start: date, end: date) -> list[RemoteFile]:
        self.login()
        # `temporal` kết thúc ở 00:00 của ngày cuối → cộng 1 ngày để không bỏ sót ngày `end`;
        # lọc lại theo ngày trong tên tệp bên dưới.
        try:
            granules = self._ea().search_data(
                concept_id=self.concept_id,
                temporal=(start.isoformat(), (end + timedelta(days=1)).isoformat()),
                bounding_box=self.aoi,
            )
        except Exception as e:
            raise _classify(e, "tìm kiếm") from e

        found: dict[str, RemoteFile] = {}
        for g in granules:
            f = self._to_remote_file(g)
            if f is None or not (start <= f.day <= end):
                continue
            found[f.name] = f
        return sorted(found.values(), key=lambda f: (f.day, f.name))

    def download(self, file: RemoteFile, out_dir: Path) -> Path:
        self.login()
        out_dir.mkdir(parents=True, exist_ok=True)
        try:
            got = self._ea().download([file.ref], str(out_dir))
        except Exception as e:
            raise _classify(e, f"tải {file.name}") from e
        if not got:
            # earthaccess bắt AttributeError (chưa đăng nhập) và trả danh sách rỗng
            raise TransientDownloadError(f"{file.name}: earthaccess không trả tệp nào")
        path = Path(got[0])
        if not path.exists() or path.stat().st_size == 0:
            raise TransientDownloadError(f"{file.name}: tệp tải về rỗng hoặc không tồn tại")
        return path

    def validate(self, path: Path, file: RemoteFile | None = None) -> Validation:
        return validate_lite(
            path,
            day=file.day if file else None,
            expected_checksum=file.checksum if file else None,
            aoi=self.aoi,
        )

    # -- granule → RemoteFile --------------------------------------------------------

    def _to_remote_file(self, granule) -> RemoteFile | None:
        links = [x for x in granule.data_links() if x.split("?")[0].endswith(_DATA_SUFFIXES)]
        if not links:
            log.warning("granule không có liên kết dữ liệu .nc4/.nc/.h5: bỏ qua")
            return None
        name = links[0].split("?")[0].rsplit("/", 1)[-1]
        try:
            day = domain.source_day_from_name(self.source, name)  # cùng quy tắc với registrar
        except ValueError as e:
            log.warning("%s: bỏ qua", e)
            return None
        size, checksum = _umm_file_info(granule, name, unit_bytes=self.spec.umm_size_unit)
        return RemoteFile(
            name=name,
            day=day,
            ref=granule,
            size_bytes=size,
            checksum=checksum,
            size_tolerance=self.spec.umm_size_tolerance,
        )


def _umm_file_info(granule, name: str, unit_bytes: int = 2**20) -> tuple[int | None, str | None]:
    """Kích thước (byte) và SHA-256 mà NASA công bố trong UMM, nếu có.

    Quan sát với OCO-2 Lite trên GES DISC (đối chiếu 3 tệp, khớp từng byte): UMM **không có
    checksum**, ``Name`` là ``"Not provided"``, ``Size`` là **MiB** (``SizeUnit`` ghi "MB"):
    ``round(Size * 2**20)`` đúng bằng số byte của tệp. Vì vậy dùng kích thước để phát hiện tải
    cụt; checksum chỉ nhận khi có và là SHA-256 (danh mục lưu SHA-256).

    ``unit_bytes`` là số byte của một "MB" trong ``Size`` **theo bộ sản phẩm**: OCO-2/OCO-3 dùng MiB
    (``2**20``), ACOS dùng MB thập phân (``10**6``): xem ``SourceSpec.umm_size_unit``.
    """
    try:
        infos = granule["umm"]["DataGranule"]["ArchiveAndDistributionInformation"]
    except (KeyError, TypeError):
        return None, None
    chosen = [i for i in infos if i.get("Name") == name]
    if not chosen and len(infos) == 1:  # tên "Not provided": chỉ có một tệp trong granule
        chosen = infos
    if not chosen:
        return None, None
    info = chosen[0]
    size = info.get("SizeInBytes")
    if size is None and info.get("Size") is not None and info.get("SizeUnit") in ("MB", "MiB"):
        size = round(float(info["Size"]) * unit_bytes)
    checksum = None
    ck = info.get("Checksum") or {}
    algo = str(ck.get("Algorithm", "")).upper().replace("-", "")
    if algo == "SHA256" and ck.get("Value"):
        checksum = str(ck["Value"]).lower()
    return (int(size) if size is not None else None), checksum


def _is_network_error(e: BaseException) -> bool:
    import requests

    return isinstance(e, (requests.RequestException, OSError))


def _classify(e: BaseException, what: str):
    """Đổi lỗi của earthaccess/requests thành lỗi của M1 (xem bảng ở đầu tệp)."""
    from earthaccess import exceptions as ex

    if isinstance(e, ex.EulaNotAccepted):
        return AuthenticationError(
            f"{what}: chưa chấp nhận EULA - cấp quyền ứng dụng 'NASA GESDISC DATA ARCHIVE' "
            "trong tài khoản Earthdata"
        )
    if isinstance(e, (ex.LoginAttemptFailure, ex.LoginStrategyUnavailable)):
        return AuthenticationError(f"{what}: {e}")
    if isinstance(e, ex.ServiceOutage):
        return TransientDownloadError(f"{what}: Earthdata đang bảo trì: {e}")
    if isinstance(e, ex.DownloadFailure):
        m = _STATUS.search(str(e))
        code = int(m.group(1)) if m else None
        if code in (401, 403):
            return AuthenticationError(f"{what}: HTTP {code} - {e}")
        if code is None or code == 429 or code >= 500:
            return TransientDownloadError(f"{what}: {e}")
        return DownloadError(f"{what}: {e}")
    import requests

    if isinstance(e, requests.HTTPError) and e.response is not None:
        code = e.response.status_code
        if code in (401, 403):
            return AuthenticationError(f"{what}: HTTP {code}")
        if code == 429 or code >= 500:
            return TransientDownloadError(f"{what}: HTTP {code}")
        return DownloadError(f"{what}: HTTP {code}")
    if _is_network_error(e):
        return TransientDownloadError(f"{what}: {type(e).__name__}: {e}")
    if _AUTH_TEXT.search(str(e)):
        return AuthenticationError(f"{what}: {e}")
    return DownloadError(f"{what}: {type(e).__name__}: {e}")
