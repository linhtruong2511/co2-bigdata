"""Các connector nguồn dữ liệu (M1.1), chọn qua ``make_connector`` theo ``SourceSpec.transport``:

- ``earthdata``: ``EarthdataConnector`` (OCO-2, OCO-3, ACOS GOSAT);
- ``sftp``: ``Gosat2SftpConnector`` (GOSAT-2, NIES);
- ``cds``: ``CdsEra5Connector`` (ERA5, Copernicus).

Thư viện của từng connector (``earthaccess``, ``paramiko``, ``cdsapi``) chỉ được import trong hàm,
nên import module này không cần cài extra.
"""

from co2 import domain
from co2.ingestion.base import SourceConnector
from co2.ingestion.connectors.cds_era5 import CdsEra5Connector
from co2.ingestion.connectors.earthdata import EarthdataConnector
from co2.ingestion.connectors.gosat2_sftp import Gosat2SftpConnector


def _same_version(a: str, b: str) -> bool:
    return a.lower().removeprefix("v") == b.lower().removeprefix("v")


def make_connector(source: str, *, version: str | None = None, **kwargs) -> SourceConnector:
    """Connector mặc định của ``source`` (chọn theo ``SourceSpec.transport``); ``kwargs`` chuyển cho lớp.

    ``version``: chỉ nguồn chọn phiên bản bằng thư mục (GOSAT-2) mới đổi được; với Earthdata phiên
    bản gắn cố định với ``concept_id`` nên truyền phiên bản khác mặc định là lỗi (tránh đăng ký
    nhầm nhãn phiên bản cho dữ liệu của collection khác).
    """
    spec = domain.source_spec(source)
    if spec.transport == "earthdata":
        if version is not None and not _same_version(version, spec.version):
            raise ValueError(
                f"{source}: phiên bản gắn với concept_id ({spec.version}), không đổi sang {version!r} "
                "bằng tham số (truyền concept_id khác nếu cần collection khác)"
            )
        return EarthdataConnector(source=source, **kwargs)
    if spec.transport == "sftp":
        return Gosat2SftpConnector(version=version, **kwargs)
    if spec.transport == "cds":
        if version is not None and not _same_version(version, spec.version):
            raise ValueError(f"{source}: không có phiên bản để chọn (chỉ {spec.version!r})")
        return CdsEra5Connector(**kwargs)
    raise ValueError(f"chưa có connector cho nguồn {source!r} (transport={spec.transport!r})")


__all__ = ["CdsEra5Connector", "EarthdataConnector", "Gosat2SftpConnector", "make_connector"]
