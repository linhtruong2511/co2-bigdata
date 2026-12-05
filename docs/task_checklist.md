# Checklist công việc

> Cập nhật: 2026-12-06. Trạng thái: **Bước 0–3 xong**, tiếp theo là Bước 4 (chuyển prototype M1/M4 sang `storage`).
> Nhật ký quyết định nằm ở [session.md](session.md); phạm vi ở [scope-mvp.md](scope-mvp.md); hiện trạng repo ở [architecture.md](architecture.md) mục 7.

## Giai đoạn hiện tại: Prototype M3 (lưu trữ) + chốt cấu trúc thư mục, làm song song

Quyết định: dựng hạ tầng trước (Postgres/PostGIS + S3 + package `storage`), đồng thời hoàn thiện cấu trúc thư mục theo layout mới, đặt ngay trong `d:\Research\BigData\AirFlow` (repo duy nhất). Prototype `m1-thu-nhận/` và `m4-xu-ly-song-song/` **giữ nguyên chỗ cũ** đến khi `storage` ổn định, chỉ dời từng module một sau đó.

### Cần người dùng chốt trước khi bắt đầu
- [x] Tên package: `co2` (src layout `src/co2/...`) – đề xuất, chờ xác nhận -> Người dùng: Xác nhận sử dụng co2
- [x] Object storage: MinIO (dễ nhất cho dev, nhưng cộng đồng ngừng phát triển) hay Garage/SeaweedFS (chỉ dùng S3 API nên đổi sau không khó) -> Người dùng: Tránh sử dụng MinIO. **Còn phải chọn cụ thể Garage hay SeaweedFS ở Bước 2.** -> Người dùng: Đã chốt sử dụng SeaweedFS

### Bước 0 – Chuẩn bị
- [x] Tạo `.gitignore` (trước khi commit bất kỳ gì): `m1-thu-nhận/data/` (~7 GB), `m4-xu-ly-song-song/data/`, `__pycache__/`, `.venv/`, `.env`. `stations/` **không** ignore (15 MB, đã nằm trong git)
- [x] **Gỡ `.env` khỏi git** (đang bị theo dõi, chứa mật khẩu Earthdata/GOSAT-2 và khóa CDS) – đã `git rm --cached`, tệp vẫn còn trên đĩa; repo không có remote nên chưa lộ ra ngoài (vẫn còn trong commit `e4b466f` cục bộ)
- [x] Kiểm tra Python 3.14 có bản dựng sẵn cho geopandas, rasterio, xarray, zarr, dask; nếu không, chọn phiên bản Python thấp hơn cho `pyproject.toml` -> người dùng: trong máy có sẵn py 3.12, hãy sử dụng nó. **Chốt Python 3.12** (`requires-python = ">=3.12,<3.13"`); đã kiểm tra `pip --only-binary` trên 3.12: geopandas, rasterio, xarray, zarr, dask/distributed, duckdb, pyarrow, scikit-learn, xgboost đều có wheel. `.venv` hiện tại là 3.14 → tạo lại bằng `py -3.12 -m venv .venv` ở Bước 1

### Bước 1 – Khung layout (tối giản, chỉ tạo thư mục khi có code)
- [x] `pyproject.toml` (src layout, package `co2`) – Python 3.12, `dependencies` để trống, extra `dev` (pytest, ruff); đã kiểm tra `pip install -e .` trên venv 3.12 tạm
- [x] `src/co2/`, `deploy/`, `tests/`, `dags/` (rỗng, giữ bằng `.gitkeep`)
- [x] Tạo lại `.venv` bằng Python 3.12 và `pip install -e ".[dev]"` (người dùng đã làm; đã kiểm tra: Python 3.12.10, `co2` 0.1.0, pytest, ruff)

### Bước 2 – Hạ tầng Docker Compose
- [x] Postgres + PostGIS (chọn image postgis/postgis:15-3.5-alpine), tạo CSDL `co2` (`airflow`, `mlflow` tạo khi cài từng dịch vụ) – `deploy/docker-compose.yml`
- [x] Object storage S3 (SeaweedFS) + tạo bucket `raw`, `processed`, `products`, `models`, `tmp` (lifecycle `tmp` 7 ngày) – service `s3-init` + `deploy/init-buckets.sh`
- [x] Secrets qua env, không commit – `deploy/.env.example` (commit), `deploy/.env` (bị ignore)
- [x] Kiểm tra khởi động bằng tay (người dùng xác nhận đạt, 2026-12-05): `cd deploy; cp .env.example .env` (điền giá trị), `docker compose up -d`; Postgres có PostGIS, 5 bucket tồn tại, lifecycle `tmp` được SeaweedFS chấp nhận. Đã sửa lỗi healthcheck (`localhost` → `127.0.0.1`)

### Bước 3 – Package `storage`
- [x] Kết nối Postgres + S3 (chỉ dùng S3 API) – `src/co2/storage/{config,db,s3}.py`; 14 test qua (9 cấu hình + 5 tích hợp với Postgres/S3 thật). Chạy: `.venv/Scripts/python.exe -m pytest tests -v` (`-m "not integration"` để bỏ test cần Docker). Cổng Postgres đổi sang 5433 vì trùng Postgres cài sẵn trên Windows
- [x] Quy ước đường dẫn object (xem `architecture.md` mục 6) – `src/co2/storage/paths.py` (hàm thuần, 39 test khớp từng dòng mục 6). `version` luôn chuẩn hóa dạng `v11.2r` bằng `paths.normalize_version`; **cột `version` trong `raw_files` cũng lưu dạng này** (M1 phải gọi hàm này khi đăng ký)
- [x] Đọc/ghi Zarr, GeoParquet, COG (làm từng phần, mỗi định dạng một module `*_io.py`)
  - [x] 3.3a Zarr – `src/co2/storage/zarr_io.py` (`create_grid_store`, `write_grid_day`, `open_grid`, `store_exists`); tạo trước trục thời gian, ghi từng ngày theo `region`, chạy lại chỉ ghi đè đúng ngày; 17 test tích hợp. Hạn chế: trục thời gian cố định lúc tạo, chưa có hàm mở rộng; chưa đo ghi song song bằng Dask (làm ở Bước 4)
  - [x] 3.3b GeoParquet – `parquet_io.py` (`write_geoparquet`, `read_geoparquet`, `read_geoparquet_dir`); ghi cả tệp qua bộ nhớ rồi `put` (ghi đè nguyên tử, idempotent), bắt buộc có CRS; 8 test tích hợp
  - [x] 3.3c COG – `cog_io.py` (`write_cog`, `read_cog`); nhận/trả DataArray `(lat, lon)` cùng quy ước lưới Zarr, ô 512×512, DEFLATE, overview; 15 test tích hợp (kiểm tra là COG thật). Lưu ý máy Windows có PostgreSQL: `PROJ_LIB`/`GDAL_DATA` hệ thống làm rasterio lỗi, `cog_io` tự dùng dữ liệu đi kèm rasterio (xem session.md)
- [x] Alembic: bảng `raw_files`, `products` (đã **bỏ `xco2_soundings`**, sounding chỉ lưu GeoParquet) – model SQLAlchemy ở `src/co2/storage/models.py` (nguồn sự thật), `alembic.ini` + `migrations/` ở gốc repo, migration **sinh bằng autogenerate** (thêm tay `CREATE EXTENSION postgis`). Đổi schema: sửa `models.py` → `alembic revision --autogenerate -m "..."` → đọc lại tệp sinh ra → `alembic upgrade head`; `alembic check` báo model có lệch CSDL không. Test trong `tests/storage/test_migrations.py` chạy trên CSDL tạm (gồm test model khớp migration). Khác thiết kế gốc: `products` thêm `created_at` + khóa duy nhất `(product_type, time, model_name, model_version)`. **Người dùng tự sinh lại migration** sau khi bỏ bảng sounding (cần làm trước khi test migration qua)
- [x] Test idempotent ở tầng ứng dụng – `src/co2/storage/catalog.py` (`register_raw_file`: trùng khóa thì **giữ bản cũ**; `upsert_product`: trùng khóa thì **cập nhật** `object_key/resolution_deg/bbox/stats`, **giữ** `publish_status/geonode_id/created_at`); 15 test tích hợp trong `tests/storage/test_catalog.py` (gồm 8 luồng đồng thời cùng khóa). Migration `0001` đã sinh lại không còn `xco2_soundings`, đã áp dụng lên CSDL dev. **Bước 3 xong (125 test qua)**

### Bước 4 – Chuyển prototype sang `storage` (sau khi bước 3 ổn)
- [ ] M1: ghi RAW vào S3 + `raw_files`, thay manifest JSON; đổi tên thư mục bỏ dấu (`m1-thu-nhan`)
- [ ] M4: đọc RAW từ S3, ghi Zarr/GeoParquet vào `processed`
- [ ] Test lại sau mỗi module

### Tài liệu
- [x] `architecture.md` mục 7: viết lại theo hiện trạng thư mục AirFlow và layout đích
- [x] Sửa link/chữ hoa thường tới `Thiet_ke_...md`
- [ ] `scope-mvp.md` mục 7: đánh dấu xong việc "chốt cấu trúc mã nguồn" khi tên package được xác nhận
- [ ] Xử lý `Thiet_ke_...md` đang có thay đổi chưa commit và `.docx` đã xóa (xuất lại bản Word nếu cần nộp)
- [ ] Thêm `README.md` ở gốc repo cho người mới

## Việc để sau M3
- [ ] M5 baseline: IDW/Kriging → độ bất định → COG (mốc MVP T9–T10)
- [ ] Bọc DAG Airflow: `dag_ingest_oco2`, `dag_process_xco2`, `dag_extract_co2`, `dag_publish_geonode`
- [ ] ERA5 + XGBoost/RF, MLflow, `dag_train_model`
- [ ] M6 API tối thiểu, M7 publish GeoNode
- [ ] Thông tin dữ liệu trạm (khoảng thời gian, số trạm, độ phủ so với OCO-2) để quyết định nhập hay bỏ
