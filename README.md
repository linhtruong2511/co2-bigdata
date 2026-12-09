# Nền tảng giám sát CO2 (XCO2) cho Việt Nam

Nền tảng xử lý dữ liệu lớn để thu nhận XCO2 vệ tinh OCO-2, xử lý song song thành lưới 0,1° (ngày/tháng), sau đó nội suy/ML để sinh bản đồ XCO2 và độ bất định, publish sang GeoNode.

Đọc trước: [docs/architecture.md](docs/architecture.md) (kiến trúc, quy ước), [docs/huong_dan_van_hanh_pipeline.md](docs/huong_dan_van_hanh_pipeline.md) (chạy pipeline ingest + process trên Airflow, kiểm tra dữ liệu trong các bucket), [docs/scope-mvp.md](docs/scope-mvp.md) (phạm vi thực hiện), [docs/task_checklist.md](docs/task_checklist.md) (tiến độ), [docs/session.md](docs/session.md) (nhật ký quyết định).

## Hiện trạng

| Làm xong | Chưa làm |
| --- | --- |
| M3 lưu trữ (Postgres/PostGIS, S3, package `co2.storage`, Alembic) · M1 thu nhận OCO-2 (`co2.ingestion`) · M4 xử lý (`co2.processing`: QC → cắt AOI → lưới ngày/tháng, Dask) · Airflow + Dask service + 2 DAG (`dag_ingest_oco2`, `dag_process_xco2`) · **M6 API** tối thiểu (`co2.api`: `/health` + 5 endpoint sounding) · **giao diện `web/`** (Explorer trên dữ liệu thật; Trạm/Xử lý/Publish/Cấu hình đang ẩn) | M5 (nội suy/ML, COG) · M7 publish GeoNode · ERA5 |

## Cấu trúc thư mục

```
src/co2/        package cài được: storage/ ingestion/ processing/ api/ (+ domain.py: AOI, lưới, hằng số chung; orchestration.py: các bước của DAG)
tests/          test theo từng package; test `integration` cần Postgres + S3 thật
migrations/     Alembic (alembic.ini ở gốc)
scripts/        script chạy một lần / đo đạc (migrate_legacy_oco2, verify_legacy_oco2, bench_m4_scaling)
deploy/         Docker Compose: Postgres+PostGIS, SeaweedFS (S3), tạo bucket, Airflow, Dask, api, web (Dockerfile ở deploy/api, deploy/web)
web/            giao diện React/Vite (từ legacy/co2_frontend); toolchain npm riêng
dags/           DAG Airflow: dag_ingest_oco2, dag_process_xco2 (+ co2_assets.py: Asset dùng chung)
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

Chạy bằng Airflow (hai DAG ở trạng thái paused; bỏ pause trong UI): xem [docs/huong_dan_van_hanh_pipeline.md](docs/huong_dan_van_hanh_pipeline.md).

```
docker compose -f deploy/docker-compose.yml exec airflow-scheduler airflow dags trigger dag_process_xco2 --conf '{"start":"2026-09-01","end":"2026-09-13"}'
```

### API và giao diện

Cần stack Docker đang chạy (Postgres + SeaweedFS) và đã có dữ liệu đã xử lý trong `processed/soundings/`.

```
# Một lần: cài extra api và extension DuckDB (spatial, httpfs; API không tải extension lúc chạy)
.venv\Scripts\python -m pip install -e ".[api]"
.venv\Scripts\python -c "from co2.api.lake import install_extensions; install_extensions()"

# Dev: API ở 127.0.0.1:8000 (docs: /api/v1/docs), giao diện ở http://127.0.0.1:5173 (Vite proxy /api -> API)
.venv\Scripts\python -m co2.api --reload
cd web && npm install && npm run dev
```

Bằng Docker (tự build hai image `co2-api`, `co2-web`; lần đầu vài phút):

```
docker compose -f deploy/docker-compose.yml up -d --build api web
# Giao diện http://127.0.0.1:8081 (nginx, proxy /api/ -> api)   API trực tiếp http://127.0.0.1:8000
# Đổi cổng nếu trùng: API_PORT, WEB_PORT trong deploy/.env
```

**Đăng nhập (U2a):** mọi endpoint trừ `/health` và `/auth/login` cần token; ai đăng nhập được là toàn quyền (một vai trò). Cần: (1) `alembic upgrade head` (bảng `users`); (2) đặt `API_JWT_SECRET` (>= 32 ký tự, không có mặc định, thiếu thì API không khởi động; Docker: trong `deploy/.env`, xem `deploy/.env.example`); (3) tạo người dùng đầu tiên (hỏi mật khẩu ẩn):

```
.venv\Scripts\python -m co2.api create-user --username admin                          # dev
docker compose -f deploy/docker-compose.yml exec -it api python -m co2.api create-user --username admin   # Docker
```

Mật khẩu từ 10 ký tự; token sống 60 phút (`API_TOKEN_TTL_MINUTES`), không có refresh; đăng nhập sai 5 lần/15 phút (theo tên + IP) thì bị chặn 429. Tài liệu OpenAPI `/api/v1/docs` vẫn mở (không có dữ liệu). Cờ bật/tắt màn hình: `web/src/features.ts`. Kiểm tra giao diện: `cd web && npx tsc --noEmit -p tsconfig.app.json && npm run lint && npm run build`.

Tiếng Việt ra console Windows có thể lỗi `UnicodeEncodeError`: đặt `PYTHONIOENCODING=utf-8`.

### Sao lưu và khôi phục (`co2.backup`)

Hai loại backup **độc lập**, chỉ chạy thủ công (CLI hoặc nút ở `/admin/backups`), lưu ra thư mục trên máy host:

- **CSDL**: snapshot `pg_dump` của `co2`, `airflow`, `mlflow`; giữ `BACKUP_KEEP` bản gần nhất (mặc định 7).
- **Tệp**: gương tăng dần của bucket `raw`, `processed`, `products`, `models` (lần đầu chép hết, sau chỉ chép phần mới/đổi).

Đặt thư mục lưu trong `deploy/.env` (xem `deploy/.env.example`): `BACKUP_HOST_DIR` (mặc định `<repo>/backups`; nên trỏ sang **ổ khác** với volume Docker). Container chạy uid 10001 nên thư mục phải ghi được. Sau khi đổi `deploy/api/Dockerfile` (cần `postgresql-client-15`) phải build lại: `docker compose -f deploy/docker-compose.yml up -d --build api`.

```
# Chạy trong container api (pg_dump phải cùng major với Postgres 15 nên không dùng pg_dump của máy host)
docker compose -f deploy/docker-compose.yml exec api python -m co2.backup all create      # DB trước, file sau
docker compose -f deploy/docker-compose.yml exec api python -m co2.backup db create
docker compose -f deploy/docker-compose.yml exec api python -m co2.backup files create [--bucket raw] [--prune]
docker compose -f deploy/docker-compose.yml exec api python -m co2.backup db list
docker compose -f deploy/docker-compose.yml exec api python -m co2.backup files list

# Kiểm tra: db verify khôi phục thử vào CSDL tạm rồi xóa nó (diễn tập khôi phục); files verify --deep băm MD5 từng tệp (chậm)
docker compose -f deploy/docker-compose.yml exec api python -m co2.backup db verify [<snapshot>]
docker compose -f deploy/docker-compose.yml exec api python -m co2.backup files verify [--deep]

# Khôi phục (luôn cần --yes). Nên dừng api/airflow trước khi --replace
docker compose -f deploy/docker-compose.yml exec api python -m co2.backup db restore --snapshot <id> --database co2 --target co2_restored --yes
docker compose -f deploy/docker-compose.yml exec api python -m co2.backup db restore --snapshot <id> --database co2 --target co2 --replace --yes
docker compose -f deploy/docker-compose.yml exec api python -m co2.backup files restore [--bucket raw] [--overwrite] --yes
```

Lưu ý: (1) backup **không** chứa `deploy/.env`, hãy lưu riêng, đặc biệt `AIRFLOW_FERNET_KEY` (mất khóa thì connection/variable mã hóa trong `airflow.dump` không đọc được); (2) gương tệp chỉ phản ánh trạng thái **mới nhất** của bucket, `files restore` mặc định chỉ chép lại object đang thiếu; (3) nên chạy khi không có DAG đang chạy; (4) mã thoát: 0 xong, 1 có lỗi (kể cả xong nhưng một phần, hoặc `verify` không đạt), 2 sai cấu hình/tham số, 3 đang có lần chạy khác. Chi tiết thiết kế: [docs/architecture.md](docs/architecture.md) mục 5.

## Kiểm thử

```
.venv\Scripts\python -m pytest tests -v                  # tất cả (cần Docker đang chạy)
.venv\Scripts\python -m pytest tests -m "not integration"  # bỏ test cần Postgres/S3
.venv\Scripts\python -m ruff check .
```

`tests/processing/test_golden_*.py` so kết quả với đầu ra prototype trong `legacy/m4-xu-ly-song-song/data/` và tự bỏ qua nếu thư mục đó không còn.

## Quy ước chính

- Logic nằm trong package `co2`; DAG chỉ gọi hàm trong `co2.orchestration` (→ `run_ingest()`, `processing.run()`), nên test không cần Airflow. Sửa code `co2` phải build lại image (`docker compose build airflow-init`).
- RAW bất biến; chạy lại cùng tham số không sinh bản ghi trùng.
- Chỉ giao tiếp object storage qua S3 API; đường dẫn theo `co2.storage.paths`.
- Driver là nơi duy nhất ghi Zarr/Parquet/`processing_runs`; worker Dask chỉ tính.
