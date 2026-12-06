"""Asset Airflow dùng chung cho các DAG của nền tảng CO2 (airflow: nối DAG bằng dữ liệu).

Asset chỉ là *nhãn* của sự kiện "dữ liệu mới đã sẵn sàng"; dữ liệu thật nằm ở S3/Postgres
(xem docs/architecture.md mục 3 và 6). Một sự kiện chỉ được phát khi task có `outlets=[...]`
chạy **thành công** (task bị skip thì không phát).
"""

from airflow.sdk import Asset

# Tệp RAW OCO-2 mới đã đăng ký vào `raw_files` (bucket `raw`).
RAW_XCO2 = Asset(name="raw_xco2", uri="s3://raw/oco2/")
# Lưới ngày/tháng mới đã ghi vào `processed/grid/` (bucket `processed`).
PROCESSED_GRID = Asset(name="processed_grid", uri="s3://processed/grid/")
