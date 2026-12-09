# AGENTS.MD — Hướng dẫn dành cho AI Coding Agent

Tài liệu này cung cấp ngữ cảnh nhanh, quy ước kiến trúc, ranh giới module và lệnh kiểm thử cho repo **CO2 Spatiotemporal Platform** (`d:\Research\BigData\AirFlow`).

---

## 1. Bắt buộc đọc trước khi code

1. Đọc [docs/architecture.md](docs/architecture.md) để nắm kiến trúc, luồng dữ liệu, quy ước đường dẫn S3 và bảng Postgres.
2. Kiểm tra phạm vi ở [docs/scope-mvp.md](docs/scope-mvp.md) và tiến độ ở [docs/task_checklist.md](docs/task_checklist.md). Các mục đánh dấu **`[HOÃN]`** không tự ý triển khai nếu người dùng chưa yêu cầu.
3. Giữ nguyên quy tắc trong [CLAUDE.md](CLAUDE.md): chỉ sửa file khi được yêu cầu; ghi các quyết định kiến trúc/luồng quan trọng vào [docs/session.md](docs/session.md).

---

## 2. Cấu trúc thư mục & ranh giới module

Repo dùng **Python 3.12** (`src/` layout, package `co2`) + **React 19 / Vite** (`web/`) + **Docker Compose** (`deploy/`).

```
src/co2/
  domain.py          # Hằng số miền bài toán dùng chung (AOI 100–118°E, 5–25°N, lưới 0.1° 200x180)
  run_params.py      # Kiểm tham số run thuần túy (dùng chung cho orchestration và api.pipelines)
  orchestration.py   # Keo cho Airflow DAG (gọi ingestion + processing; không import airflow)
  storage/           # Điểm truy cập DUY NHẤT tới Postgres (SQLAlchemy/Alembic) & S3 (Zarr/GeoParquet/COG)
  ingestion/         # M1: thu nhận OCO-2 (earthaccess), GOSAT-2 validator, import cục bộ (local.py)
  processing/        # M4: QC -> AOI -> lưới ngày & tháng (Zarr + GeoParquet) trên Dask
  stations/          # Nhập 1 lần dữ liệu trạm mặt đất từ stations/ (CSV -> RAW S3 + Parquet + Postgres stations)
  analysis/          # Phân hệ Xử lý dữ liệu CO2 (U4.2, đang phát triển; dùng volume cục bộ ANALYSIS_DIR)
  backup/            # Sao lưu/khôi phục thủ công Postgres (pg_dump -Fc) và gương S3 (CLI + API)
  api/               # M6: FastAPI dưới /api/v1 (asyncpg cho Postgres, DuckDB cho Parquet, xarray cho Zarr, httpx cho Airflow)
dags/                # DAG Airflow mỏng (dag_ingest_oco2, dag_process_xco2, co2_assets)
migrations/          # Alembic migrations (alembic.ini ở gốc)
web/                 # Giao diện React 19 + TypeScript + Vite + deck.gl + MapLibre + ECharts + Zustand
deploy/              # Docker Compose (Postgres+PostGIS, SeaweedFS, Airflow 3.3.2, Dask, api, web)
stations/            # 11 file CSV trạm gốc (1 danh mục + 10 trạm đo)
data/                # Dữ liệu ranh giới GIS cục bộ (bị .gitignore, ~295 MB)
legacy/              # Prototype cũ (chỉ để tham chiếu & golden test; legacy/.../data/ bị .gitignore)
tests/               # Unit tests & integration tests (cần Postgres + SeaweedFS)
```

### Quy tắc phụ thuộc bắt buộc (kiểm tự động bởi `tests/test_package_layout.py`)
- **`co2.api`** chỉ được import `co2.storage`, `co2.domain`, `co2.run_params`, `co2.backup`, `co2.analysis`. **Không module nào khác** được import `co2.api`.
- **`co2.api.app`** không được kéo các thư viện nặng (`h5py`, `earthaccess`, `distributed`).
- **`co2.stations`**, **`co2.backup`**, **`co2.analysis`** chỉ được import `co2.storage`/`co2.domain`, không import chéo `ingestion`, `processing`, `orchestration`, `api`.
- **DAG mỏng:** Logic nghiệp vụ đặt trong `src/co2/`, file trong `dags/` chỉ gọi hàm từ `co2.orchestration`.
- **Đồng bộ AOI:** `web/src/config/domain.ts` phải khớp `co2.domain.AOI`.

---

## 3. Quy ước kỹ thuật quan trọng

- **Xác thực API (`/api/v1`):** Mọi router trừ `/health` và `/auth/login` bắt buộc có `auth.current_user` (JWT HS256, `API_JWT_SECRET` >= 32 ký tự). Khi thêm router mới vào `src/co2/api/app.py`, đặt vào nhóm `protected` — `tests/api/test_auth.py` duyệt toàn bộ OpenAPI schema để kiểm tra.
- **Bất đồng bộ trong API:** Endpoint chạm Postgres/Airflow dùng `async def` (`asyncpg`, `httpx.AsyncClient`); endpoint chạm DuckDB/Zarr/S3 dùng `def` thường để chạy trong threadpool của FastAPI.
- **Database Schema:** `src/co2/storage/models.py` là nguồn sự thật. Mọi thay đổi schema thực hiện qua Alembic (`alembic revision --autogenerate` và luôn đọc lại file migration sinh ra).
- **Backup (`co2.backup`):** `pg_dump`/`pg_restore` phải cùng major version với Postgres 15, nên luôn chạy `python -m co2.backup ...` **bên trong container `api`** (image cài sẵn `postgresql-client-15`), không chạy bằng `pg_dump` của host. Backup không bao gồm `deploy/.env` (nhớ lưu riêng `AIRFLOW_FERNET_KEY`), bucket `tmp`, và volume `analysis_data`.
- **Feature flags FE:** Bật/tắt các phân hệ giao diện tại `web/src/features.ts` (`stations`, `processing`, `publish`, `settings`).

---

## 4. Lệnh kiểm thử & vận hành thường dùng

### Python (Windows PowerShell)
```powershell
# Chạy unit test không cần Docker
.venv\Scripts\python -m pytest tests -m "not integration" -q

# Chạy toàn bộ test (cần Docker Postgres + SeaweedFS đang chạy)
.venv\Scripts\python -m pytest tests -v

# Lint & format
.venv\Scripts\python -m ruff check .
.venv\Scripts\python -m ruff format --check src tests
```
*(Nếu console Windows báo `UnicodeEncodeError` khi in tiếng Việt, đặt `$env:PYTHONIOENCODING = "utf-8"`.)*

### Frontend (`web/`)
```powershell
cd web
npx tsc --noEmit -p tsconfig.app.json
npm run lint
npm run build
```

### Docker Compose & CLI
```powershell
# Khởi động stack (Postgres, SeaweedFS, Airflow, Dask, api, web)
docker compose -f deploy/docker-compose.yml up -d

# Chạy migration DB
.venv\Scripts\alembic upgrade head

# Tạo user đăng nhập đầu tiên
docker compose -f deploy/docker-compose.yml exec -it api python -m co2.api create-user --username admin

# Sao lưu / khôi phục (chạy trong container api)
docker compose -f deploy/docker-compose.yml exec api python -m co2.backup all create
docker compose -f deploy/docker-compose.yml exec api python -m co2.backup db verify
docker compose -f deploy/docker-compose.yml exec api python -m co2.backup files verify
```

---

## 5. Bảo mật & tệp không bao giờ commit
- Không commit `.env`, `deploy/.env`, `backups/`, `/data/`, `legacy/.../data/`, `.tmp_*`.
- Mật khẩu Postgres không truyền qua argv/log; khóa S3 và `API_JWT_SECRET` không ghi vào log.
