# Nền tảng giám sát CO2 (XCO2) cho Việt Nam

Nền tảng xử lý dữ liệu lớn để thu nhận XCO2 vệ tinh OCO-2, xử lý song song thành lưới 0,1° (ngày/tháng), sau đó nội suy/ML để sinh bản đồ XCO2 và độ bất định, publish sang GeoNode.

Đọc trước: [docs/architecture.md](docs/architecture.md) (kiến trúc, quy ước), [docs/scope-mvp.md](docs/scope-mvp.md) (phạm vi thực hiện), [docs/task_checklist.md](docs/task_checklist.md) (tiến độ), [docs/session.md](docs/session.md) (nhật ký quyết định).

## Hiện trạng

| Làm xong | Chưa làm |
| --- | --- |
| M3 lưu trữ (Postgres/PostGIS, S3, package `co2.storage`, Alembic) · M1 thu nhận OCO-2 (`co2.ingestion`) · M4 xử lý (`co2.processing`: QC → cắt AOI → lưới ngày/tháng, Dask) | Airflow và DAG · M5 (nội suy/ML, COG) · M6 API · M7 publish GeoNode · ERA5 · dữ liệu trạm |

## Cấu trúc thư mục

```
src/co2/        package cài được: storage/ ingestion/ processing/ (+ domain.py: AOI, lưới, hằng số chung)
tests/          test theo từng package; test `integration` cần Postgres + S3 thật
migrations/     Alembic (alembic.ini ở gốc)
scripts/        script chạy một lần / đo đạc (migrate_legacy_oco2, verify_legacy_oco2, bench_m4_scaling)
deploy/         Docker Compose: Postgres+PostGIS, SeaweedFS (S3), tạo bucket, Airflow, Dask
dags/           DAG Airflow (chưa có)
stations/       CSV trạm gốc (nhập một lần, chưa dùng)
legacy/         prototype M1/M4 cũ, chỉ để tham chiếu (xem legacy/README.md)
docs/           tài liệu
```

## Cài đặt

Yêu cầu Python **3.12** và Docker.

```
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -e ".[ingestion,processing,dev]"

cd deploy
copy .env.example .env        # rồi điền mật khẩu / khóa S3
docker compose up -d          # Postgres, SeaweedFS, 5 bucket (đặt POSTGRES_PORT/S3_PORT trong .env nếu trùng cổng)
                              # + Airflow và Dask (lần đầu build image co2-airflow ~8 phút; cần AIRFLOW_FERNET_KEY/AIRFLOW_JWT_SECRET trong .env, xem .env.example)
                              # Airflow UI http://127.0.0.1:8080, Dask dashboard http://127.0.0.1:8787
                              # docker compose up -d --scale dask-worker=4   để thêm worker
cd ..
.venv\Scripts\alembic upgrade head
```

Thu nhận từ NASA cần tài khoản Earthdata: đặt `EARTHDATA_USERNAME` + `EARTHDATA_PASSWORD` (hoặc `EARTHDATA_TOKEN`) trong môi trường. Không commit `.env`.

## Chạy

```
# M1: thu nhận tăng dần theo watermark (hoặc --start/--end để backfill); --dry-run chỉ tìm kiếm
.venv\Scripts\python -m co2.ingestion --dry-run
.venv\Scripts\python -m co2.ingestion --start 2026-09-01 --end 2026-09-03

# M4: QC → AOI → lưới ngày; --workers 0 là chạy tuần tự không Dask; --force xử lý lại
.venv\Scripts\python -m co2.processing --start 2026-09-01 --end 2026-09-03 --workers 4

# Lưới tháng (tổng hợp từ lưới ngày; không tự cập nhật khi lưới ngày đổi)
.venv\Scripts\python -m co2.processing.monthly --start 2026-09-01 --end 2026-09-30
```

Tiếng Việt ra console Windows có thể lỗi `UnicodeEncodeError`: đặt `PYTHONIOENCODING=utf-8`.

## Kiểm thử

```
.venv\Scripts\python -m pytest tests -v                  # tất cả (cần Docker đang chạy)
.venv\Scripts\python -m pytest tests -m "not integration"  # bỏ test cần Postgres/S3
.venv\Scripts\python -m ruff check .
```

`tests/processing/test_golden_*.py` so kết quả với đầu ra prototype trong `legacy/m4-xu-ly-song-song/data/` và tự bỏ qua nếu thư mục đó không còn.

## Quy ước chính

- Logic nằm trong package `co2`; DAG (sau này) chỉ gọi hàm như `run_ingest()`, `processing.run()`.
- RAW bất biến; chạy lại cùng tham số không sinh bản ghi trùng.
- Chỉ giao tiếp object storage qua S3 API; đường dẫn theo `co2.storage.paths`.
- Driver là nơi duy nhất ghi Zarr/Parquet/`processing_runs`; worker Dask chỉ tính.
