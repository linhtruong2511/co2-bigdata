"""
Chuẩn hóa tên cột các file CSV đo đạc của trạm về đúng cấu trúc mà
POST /admin/stations/measurements/import-csv yêu cầu.

Usage:
    python -m etl.normalize_station_csv <thư_mục_nguồn> [<thư_mục_đích>]
Mặc định thư mục đích là <thư_mục_nguồn>/normalized. File gốc không bị sửa.
"""
import os
import sys
import glob
import pandas as pd

COLUMN_MAP = {
    "stationCode": "station_code",
    "getTime": "time",
    "CO": "co",
    "NO": "no",
    "NO2": "no2",
    "NOx": "nox",
    "O3": "o3",
    "SO2": "so2",
    "PM-1": "pm1",
    "PM-2-5": "pm2_5",
    "PM-10": "pm10",
    "TSP": "tsp",
    "Nhiệt độ": "temperature",
    "RH": "humidity",
    "Độ ẩm": "humidity",
    "Áp suất khí quyển": "pressure",
    "Tốc độ gió": "wind_speed",
    "Wind Spd (sai)": "wind_speed",
    "Hướng gió": "wind_direction",
    "Radiation": "radiation",
    "Lượng mưa": "rainfall",
    "Rain density": "rainfall",
}

# Thứ tự cột chuẩn (khớp measurements_template.csv)
TARGET_COLUMNS = [
    "station_code", "time", "co", "no", "no2", "nox", "o3", "so2",
    "pm1", "pm2_5", "pm10", "tsp", "temperature", "humidity", "pressure",
    "wind_speed", "wind_direction", "radiation", "rainfall",
]

# Cột bị bỏ có chủ đích (không có trong schema)
DROPPED = {"stationId", "stationName", "Compass"}


def normalize_file(src: str, dst: str) -> dict:
    df = pd.read_csv(src, encoding="utf-8-sig", dtype={"stationId": str})
    df.columns = df.columns.str.strip()

    unknown = [c for c in df.columns if c not in COLUMN_MAP and c not in DROPPED]
    if unknown:
        raise ValueError(f"{os.path.basename(src)}: cột chưa có quy tắc map: {unknown}")

    renamed = {c: COLUMN_MAP[c] for c in df.columns if c in COLUMN_MAP}
    targets = list(renamed.values())
    if len(targets) != len(set(targets)):
        raise ValueError(f"{os.path.basename(src)}: nhiều cột nguồn cùng map vào một cột đích: {renamed}")

    out = df[list(renamed)].rename(columns=renamed)
    out["station_code"] = out["station_code"].astype(str).str.strip()
    out = out.reindex(columns=[c for c in TARGET_COLUMNS if c in out.columns])
    out.to_csv(dst, index=False, encoding="utf-8")
    return {
        "rows": len(out),
        "station_codes": sorted(out["station_code"].unique()),
        "columns": list(out.columns),
    }


def main():
    src_dir = sys.argv[1]
    dst_dir = sys.argv[2] if len(sys.argv) > 2 else os.path.join(src_dir, "normalized")
    os.makedirs(dst_dir, exist_ok=True)
    for src in sorted(glob.glob(os.path.join(src_dir, "*_KHI*.csv"))):
        name = os.path.basename(src)
        info = normalize_file(src, os.path.join(dst_dir, name))
        print(f"{name}: {info['rows']} dòng, trạm={info['station_codes']}")
        print(f"   -> {', '.join(info['columns'])}")


if __name__ == "__main__":
    main()
