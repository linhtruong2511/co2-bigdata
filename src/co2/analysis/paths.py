"""
Thư mục làm việc của phân hệ Xử lý dữ liệu. Gốc lấy từ biến môi trường `ANALYSIS_DIR`
(mặc định `data/analysis`, trong Docker là volume gắn vào container API), đọc **mỗi lần gọi** để test
đổi được bằng `monkeypatch.setenv`.

<ANALYSIS_DIR>/
├── inputs/
│   ├── stations/        CSV quan trắc trạm theo giờ (định dạng TEDP: stationCode, getTime, CO, NO2, O3, SO2, ...)
│   ├── station_meta/    CSV toạ độ trạm (stationCode, latitude, longtitude|longitude)
│   ├── ground_mobile/   CSV đo CO2 bằng máy cầm tay (lon, lat, CO, co2, T, RH, WS, Thời gian, Ngày tháng)
│   ├── xco2/            CSV XCO2 vệ tinh (source, time, latitude, longitude, xco2, ...)
│   └── regions/         Ranh giới vùng nghiên cứu (.geojson hoặc bộ .shp/.shx/.dbf/.prj)
├── models/              Mô hình đã huấn luyện (pretrained), mỗi mô hình 1 thư mục + meta.json
└── jobs/                Mỗi tác vụ 1 thư mục: job.json, log.txt, các file kết quả
"""

import os
from pathlib import Path

INPUT_KINDS = {
    "stations": "Quan trắc trạm theo giờ (CO, NO2, O3, SO2…)",
    "station_meta": "Toạ độ trạm",
    "ground_mobile": "CO2 đo bằng máy cầm tay",
    "xco2": "XCO2 vệ tinh (GOSAT, GOSAT-2, OCO-2)",
    "regions": "Ranh giới vùng nghiên cứu",
}


def analysis_dir() -> str:
    return os.path.abspath(os.getenv("ANALYSIS_DIR") or os.path.join("data", "analysis"))


def input_root() -> str:
    return os.path.join(analysis_dir(), "inputs")


def model_dir() -> str:
    return os.path.join(analysis_dir(), "models")


def job_dir() -> str:
    return os.path.join(analysis_dir(), "jobs")


def input_dir(kind: str) -> str:
    if kind not in INPUT_KINDS:
        raise ValueError(f"Loại dữ liệu không hợp lệ: {kind}")
    p = os.path.join(input_root(), kind)
    os.makedirs(p, exist_ok=True)
    return p


def ensure_dirs() -> None:
    for k in INPUT_KINDS:
        os.makedirs(os.path.join(input_root(), k), exist_ok=True)
    os.makedirs(model_dir(), exist_ok=True)
    os.makedirs(job_dir(), exist_ok=True)


def safe_name(name: str) -> str:
    """Chỉ giữ tên file (không cho phép ../ hay đường dẫn tuyệt đối)."""
    base = Path(str(name).replace("\\", "/")).name
    if base in ("", ".", ".."):
        raise ValueError("Tên file không hợp lệ")
    return base
