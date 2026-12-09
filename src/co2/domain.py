"""Hằng số miền bài toán dùng chung cho các module (AOI, lưới, trục thời gian, biến Lite).

Khác với ``co2.storage.config`` (cấu hình kết nối, đọc từ biến môi trường): đây là các giá trị
cố định của bài toán. ``co2.ingestion`` và ``co2.processing`` cùng import từ đây, **không
import lẫn nhau** (các module giao tiếp qua dữ liệu, xem architecture.md mục 7).

Hàm thuần, không I/O. **Bảng nguồn dữ liệu** (``SourceSpec``, cuối tệp) là nguồn sự thật duy nhất
cho "nguồn X là gì": sản phẩm, phiên bản, cách đọc tên tệp, cách tải, cách đọc. Thêm nguồn mới =
thêm một ``SourceSpec`` (cộng một connector nếu cách tải mới) thay vì thêm nhánh ``if source == ...``.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

# AOI Việt Nam + vùng đệm: (west, south, east, north), độ, EPSG:4326.
AOI: tuple[float, float, float, float] = (100.0, 5.0, 118.0, 25.0)

# Độ phân giải lưới mặc định (độ). Với AOI trên cho lưới (n_lat, n_lon) = (200, 180).
GRID_RES_DEG: float = 0.1

# Trục thời gian cố định của Zarr lưới ngày. Chunk chỉ tồn tại ở ngày đã ghi nên
# trục dài không tốn dung lượng.
TIME_START: date = date(2014, 9, 1)
TIME_END: date = date(2030, 12, 31)

# Sản phẩm OCO-2 Lite mặc định (khóa `source, product, version` của raw_files).
OCO2_SOURCE = "oco2"
OCO2_SHORT_NAME = "OCO2_L2_Lite_FP"
OCO2_VERSION = "11.3r"
OCO2_CONCEPT_ID = "C4203038017-GES_DISC"

# Sản phẩm GOSAT-2 FTS-2 SWIR Level 2 Full-Physics
GOSAT2_SOURCE = "gosat2"
GOSAT2_PRODUCT = "GOSAT2_FTS_L2_SWFP"
GOSAT2_VARS: dict[str, str] = {
    "xco2": "RetrievalResult/xco2",
    "xco2_uncertainty": "RetrievalResult/xco2_uncert",
    "xco2_quality_flag": "RetrievalResult/xco2_quality_flag",
    "latitude": "SoundingGeometry/latitude",
    "longitude": "SoundingGeometry/longitude",
    "time": "SoundingAttribute/observationTime",
}
GOSAT2_SOUNDING_ID_VAR = "SoundingAttribute/soundingUniqueID"

# 6 biến bắt buộc của sản phẩm Lite: tên chuẩn -> tên trong tệp.
LITE_VARS: dict[str, str] = {
    "xco2": "xco2",
    "xco2_uncertainty": "xco2_uncertainty",
    "xco2_quality_flag": "xco2_quality_flag",
    "latitude": "latitude",
    "longitude": "longitude",
    "time": "time",
}

# ACOS GOSAT và OCO-3 dùng chung định dạng Lite với OCO-2 (6 biến ở LITE_VARS).
OCO3_SOURCE = "oco3"
OCO3_SHORT_NAME = "OCO3_L2_Lite_FP"
OCO3_VERSION = "11r"
OCO3_CONCEPT_ID = "C2910086168-GES_DISC"

ACOS_SOURCE = "acos"
ACOS_SHORT_NAME = "ACOS_L2_Lite_FP"
ACOS_VERSION = "11.0"
ACOS_CONCEPT_ID = "C4106152863-GES_DISC"

# ERA5 single-levels theo giờ (Copernicus CDS): dữ liệu phụ trợ dạng lưới, mỗi ngày một tệp.
ERA5_SOURCE = "era5"
ERA5_PRODUCT = "single-levels"
ERA5_VERSION = "1"  # phiên bản *định dạng tệp ngày của nền tảng*; bản thân ERA5 không có phiên bản
ERA5_DATASET = "reanalysis-era5-single-levels"
# Tên biến theo CDS -> tên ngắn trong tệp NetCDF
ERA5_VARIABLES: dict[str, str] = {
    "10m_u_component_of_wind": "u10",
    "10m_v_component_of_wind": "v10",
    "2m_temperature": "t2m",
    "boundary_layer_height": "blh",
    "surface_pressure": "sp",
    "total_precipitation": "tp",  # tích lũy (m) trong mỗi giờ, không phải tốc độ
}
ERA5_SHORT_VARS: tuple[str, ...] = tuple(ERA5_VARIABLES.values())
# Khoảng hợp lý (chỉ cảnh báo, không loại tệp)
ERA5_RANGES: dict[str, tuple[float, float]] = {
    "t2m": (230.0, 330.0),
    "u10": (-80.0, 80.0),
    "v10": (-80.0, 80.0),
    "blh": (0.0, 6000.0),
    "sp": (40000.0, 110000.0),
    "tp": (-1e-6, 1.0),
}
# ERA5/ERA5T chỉ có sau ~5 ngày: tìm kiếm cắt khoảng ngày theo mốc này
ERA5_LATENCY_DAYS = 6


@dataclass(frozen=True)
class SourceSpec:
    """Mô tả một nguồn dữ liệu. Bất biến, không I/O (xem docstring module).

    - ``kind``: ``"sounding"`` (XCO2 theo điểm quan trắc → lưới XCO2) hoặc ``"aux"`` (dữ liệu
      phụ trợ dạng lưới, như ERA5; không có sounding, không có lưới XCO2).
    - ``version``: phiên bản mặc định của sản phẩm, là một phần khóa ``raw_files``.
    - ``day_re``: bắt ngày UTC từ tên tệp bằng nhóm ``y`` (2 hoặc 4 chữ số), ``m``, ``d``.
    - ``version_re``/``version_fmt``: nếu có thì suy phiên bản từ tên tệp, nếu không thì dùng ``version``.
    - ``transport``: ``"earthdata"`` (GES DISC), ``"sftp"`` (NIES) hoặc ``"cds"`` (Copernicus).
    - ``reader``: hàm đọc sounding của M4 (``"lite"``/``"gosat2"``); ``validator``: hàm kiểm tra của M1.
    - ``pool``: pool Airflow giữ chỗ cho nguồn (mỗi máy chủ nguồn một hạn mức riêng).
    - ``umm_size_unit``/``umm_size_tolerance``: ``Size`` trong UMM của NASA là số "MB" nhưng **đơn vị
      khác nhau theo bộ sản phẩm** (đối chiếu với tệp tải về thật, 2026-12-10): OCO-2 và OCO-3 là
      MiB (2**20 byte, khớp từng byte); ACOS là MB thập phân (10**6 byte, chỉ ~6 chữ số nên cho phép
      lệch vài byte). Tải cụt lệch hàng nghìn byte nên vẫn bị phát hiện.
    """

    source: str
    label: str
    agency: str
    kind: str
    product: str
    version: str
    transport: str
    suffix: str
    validator: str
    day_re: re.Pattern
    name_hint: str
    pool: str
    reader: str | None = None
    concept_id: str | None = None
    short_name: str | None = None
    version_re: re.Pattern | None = None
    version_fmt: Callable[[re.Match], str] | None = None
    umm_size_unit: int = 2**20
    umm_size_tolerance: int = 0

    @property
    def is_sounding(self) -> bool:
        return self.kind == "sounding"


# oco2_LtCO2_260101_B11300Ar_260529211516s.nc4 → ngày 2026-01-01 (ngày UTC của dữ liệu)
_OCO2_BUILD = re.compile(r"^oco2_LtCO2_\d{6}_B(?P<major>\d{2})(?P<minor>\d)\d+[A-Za-z]*_")
_GOSAT2_NAME = re.compile(
    r"^GOSAT2TFTS2(?P<y>\d{4})(?P<m>\d{2})(?P<d>\d{2})_02SWFPV(?P<ver>\d{4})\d+\.h5$"
)
_YMD2 = r"(?P<y>\d{2})(?P<m>\d{2})(?P<d>\d{2})"

_SPECS: tuple[SourceSpec, ...] = (
    SourceSpec(
        source=OCO2_SOURCE,
        label="OCO-2",
        agency="NASA",
        kind="sounding",
        product=OCO2_SHORT_NAME,
        version=OCO2_VERSION,
        transport="earthdata",
        suffix=".nc4",
        validator="lite",
        reader="lite",
        concept_id=OCO2_CONCEPT_ID,
        short_name=OCO2_SHORT_NAME,
        day_re=re.compile(rf"^oco2_LtCO2_{_YMD2}_"),
        name_hint="OCO-2 Lite (oco2_LtCO2_YYMMDD_...)",
        # Hai phiên bản OCO-2 (11.2r, 11.3r) cùng tồn tại nên suy từ mã build trong tên tệp
        version_re=_OCO2_BUILD,
        version_fmt=lambda m: f"{int(m['major'])}.{int(m['minor'])}r",
        pool="nasa_earthdata",
    ),
    SourceSpec(
        source=GOSAT2_SOURCE,
        label="GOSAT-2",
        agency="JAXA/NIES",
        kind="sounding",
        product=GOSAT2_PRODUCT,
        # Phiên bản để *thu nhận* (thư mục trên máy chủ NIES, kiểm 2026-12-10): 0230 là bản mới nhất
        # và phủ 2019–2026 (0221 chỉ từ 2024, 0220 dừng ở 2024). Tệp nạp cục bộ (0220) suy phiên bản
        # từ tên tệp nên không bị ảnh hưởng; M4 chọn bản mới nhất khi một ngày có nhiều phiên bản.
        version="0230",
        transport="sftp",
        suffix=".h5",
        validator="gosat2",
        reader="gosat2",
        day_re=_GOSAT2_NAME,
        name_hint="GOSAT-2 (GOSAT2TFTS2YYYYMMDD_02SWFPV...h5)",
        version_re=_GOSAT2_NAME,
        version_fmt=lambda m: m["ver"],
        pool="nies_gosat2",
    ),
    SourceSpec(
        source=ACOS_SOURCE,
        label="ACOS GOSAT",
        agency="NASA",
        kind="sounding",
        product=ACOS_SHORT_NAME,
        version=ACOS_VERSION,
        transport="earthdata",
        suffix=".nc4",
        validator="lite",
        reader="lite",
        concept_id=ACOS_CONCEPT_ID,
        short_name=ACOS_SHORT_NAME,
        day_re=re.compile(rf"^acos_LtCO2_{_YMD2}_"),
        name_hint="ACOS GOSAT Lite (acos_LtCO2_YYMMDD_...)",
        pool="nasa_earthdata",
        umm_size_unit=10**6,
        umm_size_tolerance=16,
    ),
    SourceSpec(
        source=OCO3_SOURCE,
        label="OCO-3",
        agency="NASA",
        kind="sounding",
        product=OCO3_SHORT_NAME,
        version=OCO3_VERSION,
        transport="earthdata",
        suffix=".nc4",
        validator="lite",
        reader="lite",
        concept_id=OCO3_CONCEPT_ID,
        short_name=OCO3_SHORT_NAME,
        day_re=re.compile(rf"^oco3_LtCO2_{_YMD2}_"),
        name_hint="OCO-3 Lite (oco3_LtCO2_YYMMDD_...)",
        pool="nasa_earthdata",
    ),
    SourceSpec(
        source=ERA5_SOURCE,
        label="ERA5",
        agency="ECMWF/Copernicus",
        kind="aux",
        product=ERA5_PRODUCT,
        version=ERA5_VERSION,
        transport="cds",
        suffix=".nc",
        validator="era5",
        day_re=re.compile(r"^era5_sl_(?P<y>\d{4})(?P<m>\d{2})(?P<d>\d{2})\.nc$"),
        name_hint="ERA5 (era5_sl_YYYYMMDD.nc)",
        pool="cds_era5",
    ),
)

#: Bảng nguồn: ``source`` → ``SourceSpec``.
SOURCES: dict[str, SourceSpec] = {s.source: s for s in _SPECS}
#: Nguồn có sounding XCO2 (đi qua M4 ra lưới XCO2), theo thứ tự ổn định.
SOUNDING_SOURCES: tuple[str, ...] = tuple(s.source for s in _SPECS if s.is_sounding)
#: Nguồn phụ trợ dạng lưới (ERA5).
AUX_SOURCES: tuple[str, ...] = tuple(s.source for s in _SPECS if not s.is_sounding)


def source_spec(source: str) -> SourceSpec:
    """``SourceSpec`` của ``source``; nguồn lạ → ``ValueError("nguồn không hỗ trợ")``."""
    try:
        return SOURCES[source]
    except KeyError:
        raise ValueError(f"nguồn không hỗ trợ: {source!r}") from None


def sounding_spec(source: str) -> SourceSpec:
    """Như :func:`source_spec` nhưng chỉ nhận nguồn sounding (ERA5 không có lưới XCO2)."""
    spec = source_spec(source)
    if not spec.is_sounding:
        raise ValueError(f"nguồn không hỗ trợ: {source!r} (không phải nguồn sounding XCO2)")
    return spec


def source_day_from_name(source: str, file_name: str) -> date:
    """Ngày UTC ghi trong tên tệp của ``source``. Tên sai mẫu hoặc ngày vô nghĩa → ``ValueError``.

    Là nguồn duy nhất của "ngày của tệp" cho cả M1 (đường dẫn RAW) và M4 (chọn tệp theo ngày).
    """
    spec = source_spec(source)
    m = spec.day_re.match(file_name)
    if not m:
        raise ValueError(f"không phải tên tệp {spec.name_hint}: {file_name!r}")
    y = int(m["y"])
    try:
        return date(2000 + y if len(m["y"]) == 2 else y, int(m["m"]), int(m["d"]))
    except ValueError:
        raise ValueError(f"ngày không hợp lệ trong tên tệp {spec.label}: {file_name!r}") from None


def source_version_from_name(source: str, file_name: str) -> str:
    """Phiên bản sản phẩm suy từ tên tệp; nguồn không mã hóa phiên bản trong tên thì dùng mặc định."""
    spec = source_spec(source)
    if spec.version_re is None or spec.version_fmt is None:
        return spec.version
    m = spec.version_re.match(file_name)
    if not m:
        raise ValueError(f"không suy được version từ tên tệp {spec.label}: {file_name!r}")
    return spec.version_fmt(m)


def oco2_day_from_name(file_name: str) -> date:
    """Ngày UTC ghi trong tên tệp OCO-2 Lite. Tên không đúng mẫu → ``ValueError``."""
    return source_day_from_name(OCO2_SOURCE, file_name)


def oco2_version_from_name(file_name: str) -> str:
    """Suy phiên bản sản phẩm từ mã build trong tên tệp OCO-2 Lite (vd ``B11210Ar`` → ``11.2r``)."""
    return source_version_from_name(OCO2_SOURCE, file_name)


def gosat2_day_from_name(file_name: str) -> date:
    """Ngày UTC ghi trong tên tệp GOSAT-2 (``GOSAT2TFTS2YYYYMMDD_02SWFPV...h5``)."""
    return source_day_from_name(GOSAT2_SOURCE, file_name)


def gosat2_version_from_name(file_name: str) -> str:
    """Phiên bản sản phẩm trong tên tệp GOSAT-2 (vd ``V0220`` → ``0220``)."""
    return source_version_from_name(GOSAT2_SOURCE, file_name)


def detect_sounding_source(file_name: str) -> str:
    """Nhận diện nguồn sounding (``oco2``/``gosat2``/``acos``/``oco3``) từ tên tệp.

    Khớp theo mẫu tên trước. Tên lạ thì suy theo đuôi tệp cho hai nguồn có từ đầu (``.nc4`` →
    OCO-2, ``.h5`` → GOSAT-2); ``.nc4`` lạ vẫn cho ``oco2`` rồi bị ``sounding_day_from_name`` từ chối.
    """
    for src in SOUNDING_SOURCES:
        if SOURCES[src].day_re.match(file_name):
            return src
    lower = file_name.lower()
    if lower.endswith(SOURCES[OCO2_SOURCE].suffix):
        return OCO2_SOURCE
    if lower.endswith(SOURCES[GOSAT2_SOURCE].suffix):
        return GOSAT2_SOURCE
    raise ValueError(f"không nhận diện được nguồn dữ liệu từ tên tệp: {file_name!r}")


def sounding_day_from_name(source: str, file_name: str) -> date:
    """Ngày UTC từ tên tệp theo ``source`` (chỉ nguồn sounding)."""
    sounding_spec(source)
    return source_day_from_name(source, file_name)


def sounding_version_from_name(source: str, file_name: str) -> str:
    """Phiên bản từ tên tệp theo ``source`` (chỉ nguồn sounding)."""
    sounding_spec(source)
    return source_version_from_name(source, file_name)


def default_product_for(source: str) -> str:
    """Tên sản phẩm mặc định trong ``raw_files`` theo ``source`` (mọi nguồn, kể cả ERA5)."""
    return source_spec(source).product


def grid_shape(
    aoi: tuple[float, float, float, float] = AOI, res_deg: float = GRID_RES_DEG
) -> tuple[int, int]:
    """Kích thước lưới ``(n_lat, n_lon)``. AOI phải chia hết cho độ phân giải."""
    if res_deg <= 0:
        raise ValueError(f"độ phân giải phải > 0, nhận được {res_deg!r}")
    west, south, east, north = aoi
    if not (west < east and south < north):
        raise ValueError(f"AOI không hợp lệ (west<east, south<north): {aoi!r}")
    n_lat, n_lon = (north - south) / res_deg, (east - west) / res_deg
    if abs(n_lat - round(n_lat)) > 1e-6 or abs(n_lon - round(n_lon)) > 1e-6:
        raise ValueError(f"AOI {aoi!r} không chia hết cho độ phân giải {res_deg!r}")
    return round(n_lat), round(n_lon)
