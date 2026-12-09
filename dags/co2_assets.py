"""Asset Airflow dùng chung cho các DAG của nền tảng CO2 (airflow: nối DAG bằng dữ liệu).

Asset chỉ là *nhãn* của sự kiện "dữ liệu mới đã sẵn sàng"; dữ liệu thật nằm ở S3/Postgres
(xem docs/architecture.md mục 3 và 6). Một sự kiện chỉ được phát khi task có `outlets=[...]`
chạy **thành công** (task bị skip thì không phát).
"""

from airflow.sdk import Asset

# Tệp RAW sounding vệ tinh mới (OCO-2, GOSAT-2, ACOS, OCO-3) đã đăng ký vào `raw_files` (bucket `raw`).
# Tên/URI giữ nguyên từ thời chỉ có OCO-2 để không làm mất lịch sử Asset đã có.
RAW_XCO2 = Asset(name="raw_xco2", uri="s3://raw/oco2/")
# Tệp RAW phụ trợ ERA5 mới đã đăng ký (bucket `raw`, tiền tố `era5/`).
RAW_AUX = Asset(name="raw_aux", uri="s3://raw/era5/")
# Lưới ngày/tháng mới đã ghi vào `processed/grid/` (bucket `processed`).
PROCESSED_GRID = Asset(name="processed_grid", uri="s3://processed/grid/")
