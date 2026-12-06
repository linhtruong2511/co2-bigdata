"""Cấu hình nguồn dữ liệu và AOI cho M1."""
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
# Nạp .env ở thư mục dự án cha (không in giá trị ra log)
load_dotenv(ROOT.parents[1] / ".env")
load_dotenv(ROOT / ".env")

DATA_DIR = ROOT / "data"

# AOI Việt Nam và vùng đệm: (west, south, east, north)
AOI = (100.0, 5.0, 118.0, 25.0)

# Biến bắt buộc của sản phẩm Lite (OCO-2, OCO-3, ACOS)
LITE_VARS = {
    "xco2": "xco2",
    "xco2_uncertainty": "xco2_uncertainty",
    "xco2_quality_flag": "xco2_quality_flag",
    "latitude": "latitude",
    "longitude": "longitude",
    "time": "time",
}

# --- Dữ liệu trạm quan trắc mặt đất -----------------------------------------
# Giả lập nguồn ở xa bằng một thư mục cục bộ chứa CSV thô (mỗi tệp một trạm, dạng rộng,
# theo giờ). Đổi sang API thật chỉ cần thay connector, không đổi phần còn lại.
STATION_SOURCE_DIR = Path(os.getenv("STATION_SOURCE_DIR") or ROOT.parents[1] / "stations")

STATION_REQUIRED_COLS = ("stationCode", "getTime")
STATION_META_COLS = ("stationId", "stationCode", "stationName", "getTime")
STATION_TIME_FORMAT = "%Y-%m-%dT%H:%M:%S"   # getTime không có múi giờ; quan sát cho thấy là giờ
                                            # địa phương (UTC+7); M1.4 sẽ quy đổi về UTC

# Cột chỉ tiêu trong CSV thô -> tên chuẩn. Validator dùng để nhận diện cột đo; M1.4 sẽ dùng
# lại khi chuẩn hóa. Cột không có trong bảng này (ví dụ "Wind Spd (sai)") được báo là cột lạ.
STATION_PARAMS = {
    "CO": "co", "NO": "no", "NO2": "no2", "NOx": "nox", "O3": "o3", "SO2": "so2",
    "PM-1": "pm1", "PM-2-5": "pm2_5", "PM-10": "pm10", "TSP": "tsp",
    "Tốc độ gió": "wind_speed", "Hướng gió": "wind_dir", "Compass": "compass",
    "Nhiệt độ": "temperature", "Độ ẩm": "humidity", "RH": "humidity",
    "Áp suất khí quyển": "pressure", "Lượng mưa": "rainfall", "Rain density": "rain_density",
    "Radiation": "radiation",
}

STATION_MISSING_TOKENS = frozenset({"", "nan", "null", "none", "na", "n/a"})  # so sánh chữ thường

# --- M1.4 Station Normalizer --------------------------------------------------
OBS_DIR = DATA_DIR / "obs"                  # thay cho obs.stations / obs.measurements khi chưa có PostgreSQL
NORMALIZER_VERSION = "1"
STATION_TZ = "Asia/Ho_Chi_Minh"             # múi giờ của getTime (suy ra từ chu kỳ bức xạ; cần nhà cung cấp xác nhận)
STATION_CATALOG_GLOB = "Du_lieu_Tram*.csv"  # danh mục trạm (tọa độ, trạng thái) nằm cạnh CSV đo
STATION_ACTIVE_STATUS = "0"                 # status = 0: đang hoạt động; 4: ngừng (suy ra từ ngày dữ liệu cuối)
STATION_VN_BOUNDS = (8.0, 24.0, 102.0, 110.0)  # lat_min, lat_max, lon_min, lon_max (đất liền) để kiểm tra tọa độ

# CSV thô không ghi đơn vị; giả định đơn vị chuẩn dưới đây dựa trên mức giá trị điển hình của dữ liệu
# (khí NO/NO2/NOx/O3/SO2 và bụi: µg/m3; CO: mg/m3). Cần nhà cung cấp xác nhận.
# Quy tắc: ngoài khoảng "abs" -> qc_flag 2 (loại); trong abs nhưng ngoài khoảng "ok" -> qc_flag 1 (nghi ngờ).
# canonical: (đơn vị, (ok_min, ok_max), (abs_min, abs_max))
STATION_QC = {
    "co": ("mg/m3", (0, 30), (0, 1000)),
    "no": ("ug/m3", (0, 1000), (0, 10000)),
    "no2": ("ug/m3", (0, 500), (0, 10000)),
    "nox": ("ug/m3", (0, 1500), (0, 10000)),
    "o3": ("ug/m3", (0, 500), (0, 10000)),
    "so2": ("ug/m3", (0, 500), (0, 10000)),
    "pm1": ("ug/m3", (0, 500), (0, 10000)),
    "pm2_5": ("ug/m3", (0, 500), (0, 10000)),
    "pm10": ("ug/m3", (0, 1000), (0, 10000)),
    "tsp": ("ug/m3", (0, 2000), (0, 20000)),
    "wind_speed": ("m/s", (0, 40), (0, 80)),
    "wind_dir": ("deg", (0, 360), (0, 360)),
    "compass": ("deg", (0, 360), (0, 360)),
    "temperature": ("degC", (-5, 45), (-20, 60)),
    "humidity": ("%", (1, 100), (0, 100)),
    "pressure": ("hPa", (850, 1090), (300, 1100)),
    "rainfall": ("mm", (0, 100), (0, 500)),
    "rain_density": ("unknown", (0, 1000), (0, 1000)),
    "radiation": ("W/m2", (0, 1400), (0, 2000)),
}
# Khi áp suất bị loại (qc_flag 2) thì cả nhóm cảm biến khí tượng cùng giờ bị coi là nghi ngờ:
# quan sát thấy các cảm biến này cùng về ~0 một lúc (thiết bị tắt/khởi động lại).
STATION_MET_GROUP = ("temperature", "humidity", "wind_speed", "wind_dir", "compass",
                     "rainfall", "rain_density", "radiation")
# Ghi đè khi biết một trạm báo sai đơn vị: (mã trạm, chỉ tiêu) -> hệ số nhân về đơn vị chuẩn.
# Ví dụ: ("MAKH_KHIXQU", "pm10"): 1000.0  nếu trạm báo mg/m3. Để trống cho đến khi được xác nhận.
STATION_UNIT_OVERRIDES: dict = {}

# --- ERA5 (Copernicus CDS) -----------------------------------------------------
ERA5_LATENCY_DAYS = 6          # ERA5/ERA5T chỉ có sau ~5 ngày; search cắt khoảng ngày theo mốc này
# Tên biến theo CDS -> tên ngắn trong tệp NetCDF
ERA5_VARIABLES = {
    "10m_u_component_of_wind": "u10",
    "10m_v_component_of_wind": "v10",
    "2m_temperature": "t2m",
    "boundary_layer_height": "blh",
    "surface_pressure": "sp",
    "total_precipitation": "tp",   # tích lũy (m) trong mỗi giờ, không phải tốc độ
}
# Khoảng hợp lý (chỉ cảnh báo, không loại tệp)
ERA5_RANGES = {"t2m": (230.0, 330.0), "u10": (-80.0, 80.0), "v10": (-80.0, 80.0),
               "blh": (0.0, 6000.0), "sp": (40000.0, 110000.0), "tp": (-1e-6, 1.0)}

SOURCES = {
    "era5": {
        "kind": "cds",
        "dataset": "reanalysis-era5-single-levels",
        "version": "single-levels",
        "variables": list(ERA5_VARIABLES),
        "short_vars": list(ERA5_VARIABLES.values()),
        "area": [AOI[3], AOI[0], AOI[1], AOI[2]],   # CDS: [Bắc, Tây, Nam, Đông]
        "var_map": None,
    },
    "station": {
        "kind": "station_local",
        "version": "1.0",           # phiên bản định dạng CSV của nhà cung cấp
        "source_dir": STATION_SOURCE_DIR,
        "var_map": None,
    },
    "oco2": {
        "kind": "earthdata",
        "short_name": "OCO2_L2_Lite_FP",
        "version": "11.3r",
        "concept_id": "C4203038017-GES_DISC",
        "var_map": LITE_VARS,
    },
    "oco2_v112": {
        "kind": "earthdata",
        "short_name": "OCO2_L2_Lite_FP",
        "version": "11.2r",
        "concept_id": "C2912085112-GES_DISC",
        "var_map": LITE_VARS,
    },
    "acos": {
        "kind": "earthdata",
        "short_name": "ACOS_L2_Lite_FP",
        "version": "11.0",
        "concept_id": "C4106152863-GES_DISC",
        "var_map": LITE_VARS,
    },
    "oco3": {
        "kind": "earthdata",
        "short_name": "OCO3_L2_Lite_FP",
        "version": "11r",
        "concept_id": "C2910086168-GES_DISC",
        "var_map": LITE_VARS,
    },
    "gosat2": {
        "kind": "sftp",
        "host": "prdct.gosat-2.nies.go.jp",
        "root": "/pub/releaseData/standardProduct/FTS-2_L2/SWFP",
        "version": None,  # liệt kê thư mục để chọn; chốt sau lần chạy đầu
        "var_map": None,  # chốt sau khi xem cấu trúc HDF5 (chạy --inspect)
    },
}
