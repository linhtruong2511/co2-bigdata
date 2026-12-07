# Checklist công việc

> Tạo lại 2026-12-06. Quyết định nằm ở [session.md](session.md); phạm vi ở [scope-mvp.md](scope-mvp.md); kiến trúc và hiện trạng repo ở [architecture.md](architecture.md); cách cài/chạy ở [../README.md](../README.md).

## Đã xong (Bước 0–4)

Hạ tầng Docker Compose (Postgres/PostGIS + SeaweedFS, 5 bucket), package `co2.storage` (S3, Zarr/GeoParquet/COG, Alembic: `raw_files`, `products`, `processing_runs`), **M1** thu nhận OCO-2 (`co2.ingestion`, CLI + `run_ingest()`), **M4** xử lý (`co2.processing`: QC → AOI → lưới ngày, lưới tháng, Dask, `run()`), golden test khớp prototype, đo scaling, di chuyển 121 tệp cũ lên S3 (nay 124 tệp `REGISTERED`). Prototype cũ ở `legacy/`.

## ƯU TIÊN SỐ 1 – U. Giao diện (đặt 2026-12-06)

**Mục tiêu:** dùng `co2_frontend` làm giao diện, chạy trên **dữ liệu thật của pipeline mới** (S3 + Postgres + Airflow) thông qua một API M6 mới. M6 từ "tối thiểu" nâng lên đường găng (xem F). Không phụ thuộc B (M5) hay C (GeoNode): lưới và sounding đã có sẵn từ M4 (124 tệp RAW, 62 ngày đã xử lý).

> **Hai mã nguồn trong `legacy/` hiện chưa được git theo dõi** (`?? legacy/co2_app/`, `?? legacy/co2_frontend/`). Commit chúng trước khi di chuyển/sửa.

### U-0. Phân tích: legacy khác pipeline mới ở đâu

Đây là kết quả đọc `main.py`, `routes/`, `co2Api.ts`, `processingApi.ts`, `types/co2.ts`, `store/`, `App.tsx` và `writer.py`. **Chưa** chạy thử API hay FE (chưa `npm install`), và các cột Parquet bên dưới suy ra từ `writer.py`, **chưa kiểm trên tệp thật**.

| Thành phần | `co2_app` / `co2_frontend` (legacy) | Pipeline mới | Hệ quả |
| --- | --- | --- | --- |
| Nguồn sounding | Parquet trên đĩa `/data/parquet/satellite=OCO2/year=Y/month=M/*.parquet`, `glob` + DuckDB | S3 `processed/soundings/source=oco2/year=YYYY/month=MM/part-YYYYMMDD.parquet` (GeoParquet) | Đổi tên phân vùng (`satellite`→`source`, `OCO2`→`oco2`), DuckDB phải đọc qua S3 (httpfs) |
| Cột | `latitude`, `longitude`, `sounding_id`, `satellite`, `xco2_quality_flag` | `geometry` (lat/lon bị bỏ khỏi cột), `sounding_id` chỉ khi tệp có, `source`, `version`, `file_day`, `params_hash`; **chỉ còn `quality_flag = 0`** | Lọc theo lat/lon phải qua geometry; bộ lọc `quality_flag` vô nghĩa |
| Bộ lọc Nadir/Glint/Target | Có trên FE (`observation_modes`) | Pipeline không giữ chế độ quan sát | Bỏ khỏi FE, hoặc port vào M4 Reader |
| Điều khiển ingest | Thread nền trong API (`/ingest/start`, `/ingest/status`) | Airflow DAG | Admin phải gọi **Airflow REST**, không để trình duyệt gọi thẳng |
| Thống kê kho | Đếm tệp trên đĩa | `raw_files`, `processing_runs` (Postgres) | Viết lại endpoint |
| Metrics máy chủ | `psutil` của chính container API | Dask dashboard, Airflow health | Số liệu trong container vô nghĩa; thay bằng trạng thái dịch vụ |
| Trạm | Postgres `co2_ground_stations`, `co2_station_measurements` (bảng rộng) + Alembic riêng | Có bảng `stations` + Parquet số đo (mục G, xong) | Dùng `stations`; số đo qua DuckDB/API, không có bảng rộng |
| Nội suy (tab Processing) | Job subprocess cục bộ (imputation, CO↔CO2, XCO2), tải CSV lên | Không có tương đương | Ngoài giai đoạn 1 |
| Publish | Tạo GeoTIFF IDW **tại chỗ** từ điểm rồi upload GeoNode bằng cookie người dùng | M5 → COG → `products` → M7 (tài khoản dịch vụ) | `PublishModal` (1056 dòng) trùng vai M5/M7; để sau |
| Xác thực | Cookie `sessionid` → GeoNode `/api/v2/userinfo/` | Chưa có | Cần quyết (U-0.4); chạy dev cần chế độ bỏ qua |
| Lưới ngày/tháng | FE **không có** | Zarr, là đầu ra chính của M4 | Cần endpoint + lớp bản đồ mới (U-3) |
| Giám sát DAG | Không có | Airflow | Màn hình mới (U-2) |

**Khối lượng FE:** ~13 000 dòng TSX (React 19, Vite, deck.gl, MapLibre, ECharts, Zustand), 26 + 17 hàm gọi API. Phần lớn lệ thuộc vào hình dạng JSON của 5 endpoint dữ liệu (`metadata`, `stats`, `timeseries`, `histogram`, `points`), nên **giữ nguyên hình dạng JSON của các endpoint đó** thì FE gần như không phải sửa.

**Chia FE thành 3 nhóm:**
- **Giữ và nối dữ liệu mới (U-1, U-2):** Explorer (bản đồ, `FilterPanel`, `TimelineSlider`, `AnalyticsPanel`), Admin Overview, `SatelliteDataManager` (+ `ParquetTreeCatalog`, `RawFilesModal`, `SatelliteIngestConsole`).
- **Làm mới:** màn Pipeline (Airflow), lớp lưới ngày/tháng (U-3).
- **Ẩn bằng feature flag đến khi chốt F/G/B/C (U-4):** Stations, StationDetail, GroundStationManager, Admin Processing, `PublishModal`/`ExportMapPreview`, SettingsView.

### U-0.x. Cần chốt trước khi code (kèm đề xuất)
Đã chốt (2026-12-06, người dùng):
- [x] **`co2_app` + `co2_frontend` chính là "nền tảng quản lý có sẵn" ở mục F** → các câu hỏi F về công nghệ (FastAPI + React/Vite) đã có đáp án
- [x] **M6 viết mới, tổ chức trong `src/` (`src/co2/api/`)**, không nhấc nguyên `co2_app`; chỉ port logic cần (cách dựng bộ lọc, hình dạng JSON). Đổi lại: tốn công viết lại backend. Hướng chung: tập trung phát triển phần mềm (API + giao diện) trước
- [x] **Tiền tố API `/api/v1`**; đổi `baseURL` ở hai tệp `services/*.ts`, giữ nguyên hình dạng JSON của 5 endpoint dữ liệu
- [x] **Xác thực: hệ quản trị người dùng riêng, không liên quan GeoNode.** Bỏ SSO cookie GeoNode (`/user/me`, `require_admin_user`, `/geonode/raster-layers`). Việc publish qua GeoNode (C) xử lý sau. Hệ quả: thêm mục **U-2a**; đảo mục "JWT/Redis/rate limit hoãn" ở `scope-mvp.md` (chỉ phần người dùng + JWT, **chưa** Redis/rate limit)

Còn mở:
- [x] **Vị trí mã (người dùng chốt):** backend là module `src/co2/api/` (theo thiết kế gốc), FE ở `web/` ngoài `src/` (toolchain npm riêng). Đã cân nhắc và bỏ `src/app/{backend,frontend}`: cần tên package riêng, sửa `packages.find`, loại frontend khỏi Docker/Ruff, hoặc tách hai distribution. Việc cần làm khi bắt đầu U-1: thêm extra `api` (FastAPI, JWT, băm mật khẩu...) vào `pyproject.toml`; thêm `web/` vào `.dockerignore`; image API riêng `deploy/api/Dockerfile`; quy ước `co2.api` được import `co2.storage` nhưng **không module nào khác import `co2.api`**
- [x] **Người xem Explorer:** không có người xem ngoài: toàn bộ UI chỉ cho admin, một vai trò, mọi endpoint cần đăng nhập (người dùng chốt)
- [x] **Phạm vi giai đoạn 1:** ẩn Trạm/Processing/Publish/Settings bằng cờ FE nhưng **giữ mã và ghi thành việc ở U-4** (người dùng chốt)
- [ ] **Commit** hai thư mục `legacy/co2_app`, `legacy/co2_frontend` (đang untracked)

### Giả định đã chốt để phân rã (2026-12-06, người dùng)
- **Toàn bộ giao diện chỉ dành cho admin, người ngoài không có quyền.** Chỉ **một vai trò**: đăng nhập được là toàn quyền. Mọi endpoint `/api/v1/*` đều cần token, trừ `/auth/login` và `/health`. Không có `viewer`, không có cờ "đọc mở"
- **Bất đồng bộ (async) ở nơi nó có tác dụng:** endpoint chạm **Postgres** và **Airflow** là `async def` (SQLAlchemy async + **asyncpg** như thiết kế gốc; `httpx.AsyncClient`); endpoint chạm **DuckDB/Zarr/S3** là `def` thường (FastAPI chạy trong threadpool, không chặn event loop, vì các thư viện này là đồng bộ). Pipeline và Alembic vẫn dùng psycopg đồng bộ. Driver async được kiểm bằng spike U1.4b (rủi ro trên Windows, xem ở đó)
- **Ẩn không phải bỏ:** Trạm, Processing (nội suy), Publish, Settings được giữ nguyên mã trong `web/`, chỉ tắt bằng cờ, và mỗi mục là một việc riêng ở **U-4** để làm ở giai đoạn sau
- **Cách làm:** mỗi việc dưới đây = một commit nhỏ, kèm test; test API không cần Docker (dùng Parquet/Zarr nhỏ trong thư mục tạm), test `integration` chỉ khi cần Postgres/S3

### U-1. Lát cắt dọc đầu tiên: Explorer chạy trên dữ liệu thật (mốc demo 1)

**1a. Khung backend `src/co2/api/`**
> **1a xong 2026-12-06** (U1.1–U1.5): `python -m co2.api` chạy trên Windows, `/api/v1/health` trả Postgres + S3 `ok` trên stack thật, 442 test qua. Ghi chú sau mỗi việc là điều lệch so với kế hoạch ban đầu.

- [x] **U1.1** Thêm extra `api` vào `pyproject.toml` (`fastapi`, `uvicorn[standard]`, `duckdb`, `asyncpg`, `sqlalchemy[asyncio]`; dev: `httpx`; test async dùng plugin của `anyio` đi kèm FastAPI, không thêm `pytest-asyncio`). `pip install -e ".[api,dev]"` + import + `pip check` sạch. *Lệch:* "image Airflow vẫn không có FastAPI" **không đạt được**: Airflow 3 tự có FastAPI/uvicorn/asyncpg (chỉ `duckdb` là của ta). Điều cần giữ: Dockerfile Airflow không cài extra `api`. Thêm vào `pyproject.toml` cấu hình ruff `extend-immutable-calls` cho `Depends`/`Query`/... (tránh B008 báo nhầm ở mọi route)
- [x] **U1.2** Khung `co2/api/{__init__,app,__main__}.py`: `create_app()`, `python -m co2.api` chạy uvicorn (`--host/--port/--reload/--env-file`, mặc định `127.0.0.1:8000`), OpenAPI ở `/api/v1/docs`, `/api/v1/redoc`, `/api/v1/openapi.json`; không có route nào ngoài `/api/v1` (đã tắt `/docs/oauth2-redirect` mặc định)
- [x] **U1.3** `GET /api/v1/health` (`async def`; phiên bản, Postgres, S3; lỗi một phần trả 200 kèm trạng thái từng phần, mỗi phép kiểm có timeout `API_HEALTH_TIMEOUT_S`; thân phản hồi chỉ nêu tên loại lỗi, không lộ chi tiết kết nối; công khai). Kiểm S3 chạy trong threadpool. *Test:* `tests/api/test_api_health.py`
- [x] **U1.4** `co2/api/config.py` (`ApiSettings.from_env`): `API_CORS_ORIGINS` (cấm `*`), `API_MAX_LIMIT` (mặc định 100 000), `API_AUTH_ENABLED` (mặc định **bật**; chưa có tác dụng đến U2a.7), `API_HEALTH_TIMEOUT_S`. *Test:* `tests/api/test_api_config.py`
- [x] **U1.4b** Spike + khung DB async `co2/api/db.py` (`make_async_engine`, `make_sessionmaker`, `get_session`, `check_postgres`; engine tạo trong `lifespan`, chưa kết nối nên Postgres tắt không làm API không khởi động). **Kết quả spike trên Windows:** `psycopg` async lỗi trên `ProactorEventLoop`; `asyncpg` chạy được → chọn asyncpg (ghi ở `session.md`)
- [x] **U1.4c** Hạ tầng test async: `tests/api/conftest.py` (`make_client` chạy cả `lifespan` vì `ASGITransport` không chạy; `offline_client` với Postgres chết, không cần Docker; `client` dùng stack thật); test `integration` cho `/health` và `get_session`
- [x] **U1.5** Mở rộng `tests/test_package_layout.py`: `co2.ingestion/processing/orchestration/storage/domain` **không** kéo `co2.api`; `co2.api` và `co2.api.app` không kéo `h5py/earthaccess/distributed`

**1b. Đọc sounding từ S3 (spike trước, code sau)**
- [x] **U1.6** Spike `scripts/spike_duckdb_s3.py`: DuckDB httpfs đọc một `part-*.parquet` trên SeaweedFS (URL kiểu path, endpoint từ `S3Settings`); in **danh sách cột thật** và kiểu `geometry`, có `sounding_id` hay không. Ghi kết quả vào `session.md`. *Kết quả (2026-12-06):* có `sounding_id` (UBIGINT); không có `latitude`/`longitude`; `geometry` là WKB Point, `ST_X/ST_Y` cần extension `spatial`; DuckDB trả `time` theo múi giờ của phiên → `SET TimeZone='UTC'`; không còn `part-0.parquet` cũ
- [x] **U1.7** Spike lấy lat/lon từ geometry: (a) DuckDB `spatial` (`ST_X/ST_Y`), (b) pyarrow + decode WKB. Đo thời gian trên một tháng và trên toàn bộ dữ liệu; chọn cách và ghi lý do. *Kết quả (2026-12-06), `scripts/spike_geometry_latlon.py`:* **chọn (a)**: `stats` lọc bbox 0,016–0,019 s (sát mức không đụng geometry), tương đương (b) về tốc độ nhưng có sẵn SQL cho `stats/timeseries/histogram`. Lưu ý cho U1.15: ép `xco2::DOUBLE` trước khi lấy trung vị/trung bình (cột FLOAT lệch ~1e-5 ở số dòng chẵn); pyarrow đọc danh sách tệp phải truyền `partitioning=None`
- [x] **U1.8** *(chỉ nếu U1.7 cho thấy cần)* thêm cột `latitude`/`longitude` vào Parquet ở `writer.py`. Đánh đổi: đổi M4 và phải xử lý lại (`--force`) mới có cột ở dữ liệu cũ; được: truy vấn nhanh, đơn giản, không cần extension `spatial`. **Không làm** (U1.7 chọn (a)); xét lại nếu dữ liệu lên hàng chục triệu dòng, vì DuckDB không cắt row group theo bbox của `geometry`
- [x] **U1.9** `co2/api/lake.py`: `open_connection()` cấu hình DuckDB (S3 từ `S3Settings`, hoặc đường dẫn cục bộ để test); extension cài sẵn, không tải lúc chạy. *Test:* truy vấn Parquet cục bộ. *Làm (2026-12-07):* `open_connection(s3=None)` (+ `install_extensions()` để cài lúc build image, `LakeError`); tắt `autoinstall/autoload` nên thiếu extension thì báo lỗi kèm cách cài; `TimeZone='UTC'`; secret S3 kiểu path, TLS theo scheme, endpoint phải có `http(s)://`. `tests/api/test_lake.py` (13 test thường + 1 integration đọc SeaweedFS thật)
- [x] **U1.10** `lake.sources(source, year, month|quarter|all)` trả danh sách mẫu đường dẫn dựa trên `paths.soundings_month_dir` (không `glob` đĩa). *Làm (2026-12-07):* thêm `lake.parse_month` (`9`/`"09"`/`Q1..Q4`/`all`/`None`) và `paths.soundings_root()`. *Lệch:* `sources()` chỉ **dựng** mẫu, không biết tháng nào có dữ liệu, mà DuckDB **báo lỗi** nếu một mẫu trong danh sách không khớp tệp nào (đã kiểm trên S3 thật) → thêm `Lake.catalog()` (liệt kê `glob()` của DuckDB, cache 60 s) và `Lake.resolve()` chỉ trả tháng tồn tại; endpoint dùng `resolve`. Test: tháng, quý, cả năm, tiền tố cục bộ, sai đầu vào
- [x] **U1.11** `lake.build_filters(bbox, min_xco2, max_xco2)` → `(where, params)`; kiểm tra bbox (vĩ độ ±90, kinh độ ±180, min < max, hữu hạn) và min < max của XCO2 → `FilterError`. Port ý từ `build_duckdb_filters` của legacy, **bỏ `quality_flag`**. *Làm:* giá trị luôn đi qua tham số `?`; bbox phủ trọn trục thì bỏ điều kiện (đỡ `ST_X/ST_Y` trên mọi dòng); lat/lon lấy từ `ST_Y/ST_X(geometry)`. Thêm `parse_bbox`
- [x] **U1.12** Fixture test `tests/api/conftest.py`: 600 sounding (seed cố định) trong 6 tệp ngày theo bố cục thật (OCO2 tháng 1 và 9, GOSAT2 tháng 9), `lake` + `lake_client` (Postgres "tắt", không cần Docker); kho truyền qua `create_app(lake=...)` thay vì dependency override (đóng kho theo vòng đời app). Có cố ý một sounding 23:59:59 ngày 31/8 nằm trong tệp 2026-09-01 để kiểm "tháng theo ngày của tệp"

**1c. Endpoint (hình dạng JSON như legacy; mỗi cái có test đối chiếu với tính trực tiếp bằng pandas)**
> **1b + 1c xong 2026-12-07** (U1.10–U1.19): 167 test `tests/api` qua (gồm cả integration S3 thật), `ruff` sạch; đã chạy API thật trên SeaweedFS (27 144 dòng khớp spike U1.7). Hạng mục tiếp theo: 1d (đã xong, xem dưới) rồi 1e.
- [x] **U1.13** Tham số lọc dùng chung `analytics.Filters`/`get_filters` (`satellites` hoặc `satellite`: lặp tham số hoặc phân tách bằng dấu phẩy, không phân biệt hoa thường, `OCO2`→`source=oco2`; `year`; `month` gồm `Q1..Q4`/`all`; `bbox` hoặc `min/max_lat/lon`; `min/max_xco2`); sai → 422. *Quyết định:* góc nào thiếu thì mở hết trục đó (legacy bỏ qua cả cặp nếu thiếu một đầu); dùng cả `bbox` lẫn góc → 422; `quality_flag` còn gửi từ FE cũ thì bị bỏ qua
- [x] **U1.14** `GET /api/v1/metadata`: `satellites` (chữ hoa), `available_years`, `timeline`, `default_selection` = tháng **mới nhất** có dữ liệu (hòa thì nguồn đứng sau theo chữ cái). Nguồn: `Lake.catalog()` (glob, cache 60 s). *Lệch:* kho rỗng → `default_selection: null` (legacy trả cứng OCO2/2023/02; FE đã dùng `defaultSel?.`)
- [x] **U1.15** `GET /api/v1/stats` (count, mean, stddev, min, max, median; ép `xco2::DOUBLE`); không có dữ liệu → số 0 như legacy; 1 sounding → stddev 0
- [x] **U1.16** `GET /api/v1/timeseries` (trung bình theo tháng, kèm `count`). Tháng tính theo **`file_day`** (ngày của tệp = phân vùng), không theo `time`; sắp xếp năm, tháng, vệ tinh
- [x] **U1.17** `GET /api/v1/histogram` (`min_ppm`, `max_ppm`, `bin_step`; `min_ppm >= max_ppm` → 400; `bin_step <= 0` hoặc quá 2 000 bin → 422). Chỉ số bin tính bằng số nguyên trong SQL (legacy cộng dồn số thực rồi làm tròn 2 chữ số). Dải không chia hết cho bước thì bin cuối vượt `max_ppm` như legacy
- [x] **U1.18** `GET /api/v1/points` (`count`, `columns`, `data`, thêm `total`, `sampled`). Vượt `limit` → lấy **mỗi `ceil(total/limit)` điểm** theo thứ tự (time, sounding_id) (phủ đều thời gian; legacy chỉ phủ vài ngày đầu tháng); `limit` mặc định 25 000, tối đa `API_MAX_LIMIT` (vượt → 422); `offset` tính trên chuỗi đã lấy mẫu. Đánh đổi: hai truy vấn (đếm rồi chọn) và `row_number()` khi có lấy mẫu
- [x] **U1.19** Script đo `scripts/bench_api.py` (HTTP vào API đang chạy; `--repeat/--warmup/--concurrency/--csv`). *Kết quả (2026-12-07, 27 144 dòng = 62 ngày, một tiến trình, tuần tự; p50/p95 ms):* `metadata` 2/5; `stats` 16–30/19–34; `timeseries` 29–31/34–36; `histogram` 28/31; `points` tháng 9 (1 052 điểm) 31/44, bbox (12 KB) 61/86, 25 000 điểm (975 KB, thực tế 27 144 → lấy mẫu) 90/193; **mọi p95 < 500 ms**. Song song 4 luồng: `points` 25 000 lên 286/326 (tranh CPU, DuckDB tự chạy đa luồng). Giới hạn: dữ liệu mới ~27 k dòng, S3 chạy cục bộ trong Docker, một lần đo

**1d. Đưa FE vào `web/`**
> **1d xong 2026-12-07** (U1.20–U1.28): `tsc` và `build` qua, `oxlint` 0 lỗi. Chưa kiểm bằng trình duyệt thật (xem U1.24); việc đó thuộc nghiệm thu U1.32.
- [x] **U1.20** *(cần bạn yêu cầu)* commit `legacy/co2_app` và `legacy/co2_frontend` (đang chưa theo dõi) trước khi chép *Đã tự thỏa:* hai thư mục đã được theo dõi từ commit `7d3c594` (130 tệp); không cần commit thêm.
- [x] **U1.21** Chép `legacy/co2_frontend` → `web/` (không chép `node_modules`), `npm install`, chạy `npx tsc --noEmit`, `npm run lint`, `npm run build`; **ghi lại lỗi có sẵn** trước khi sửa gì *Làm (2026-12-07):* `cp -r legacy/co2_frontend web` (legacy không có `node_modules`), `npm install`. **Baseline lỗi có sẵn (trước khi sửa):** `tsc --noEmit` sạch; `npm run build` qua; `oxlint` 0 lỗi, chỉ cảnh báo (chủ yếu `set-state-in-effect`, `exhaustive-deps`, `preserve-manual-memoization` ở `SatelliteDataManager`, `RawFilesModal`, `GroundStationManager`, `processing/*`, `PublishModal`); `npm audit` có cảnh báo chưa xử lý; bundle có chunk >500 kB (echarts, maplibre, deckgl). `npm install` báo `npm audit fix`.
- [x] **U1.22** `.gitignore`: `web/node_modules`, `web/dist`; `.dockerignore`: thêm `web/` *Làm:* `web/` đã có `.gitignore` riêng (`node_modules`, `dist`); thêm hai dòng vào `.gitignore` gốc cho rõ, `web/` vào `.dockerignore`.
- [x] **U1.23** `baseURL` thành `/api/v1` qua hằng số `API_BASE` (env `VITE_API_BASE`) ở hai tệp `services/*.ts`; `vite.config.ts`: `base` `/`, proxy `/api` → `http://127.0.0.1:8000`, bỏ `hmr.clientPort: 80` (đặc thù Nginx của legacy) *Làm:* `src/services/apiBase.ts` xuất `API_BASE` (env `VITE_API_BASE`, mặc định `/api/v1`) dùng ở `co2Api.ts`, `processingApi.ts` và các liên kết xuất/docs (`AdminLayout`, `GroundStationManager`, `StationCsvImportModal`); `vite.config.ts`: `base: '/'`, proxy `/api` → `VITE_API_PROXY_TARGET` hoặc `http://127.0.0.1:8000`, bỏ `hmr`. *Lệch so với kế hoạch:* `BrowserRouter basename` cũng phải đổi từ `/co2` sang `import.meta.env.BASE_URL` (kế hoạch bỏ sót).
- [x] **U1.24** Chạy `npm run dev` + `python -m co2.api`, mở Explorer, liệt kê mọi request lỗi (404/500) vào một danh sách ngắn *Làm:* API thật (SeaweedFS + Postgres đang chạy) + Vite dev; kiểm qua proxy `:5173/api/v1/*`: `health`, `metadata`, `stats`, `timeseries`, `points` đều 200. **Giới hạn: chưa mở trình duyệt thật** (không có công cụ), nên danh sách lỗi suy từ mã nguồn (mọi lệnh gọi lúc nạp Explorer) và proxy. **Request lỗi còn lại:** `GET /user/me` → 404 (`App.tsx` gọi lúc khởi động; FE bắt lỗi, `currentUser=null`; xử lý ở U2a.12) và `GET /geonode/raster-layers` → 404 (đã hết sau U1.28). Hệ quả cần biết: `AdminLayout` chặn trang `/admin` bằng `is_superuser` lấy từ `/user/me` nên **trang admin hiện ra 403 cho đến U2a**; Explorer không bị ảnh hưởng.
- [x] **U1.25** `initialFilters` lấy từ `metadata.default_selection` và AOI (`domain.AOI`), bỏ cứng 2023-02 và bbox Hải Phòng *Làm:* thêm `src/config/domain.ts` (`AOI` khớp `co2.domain.AOI`, tâm/zoom bản đồ); `initialFilters`, nút Đặt lại, preset 'Vùng nghiên cứu' và tâm bản đồ lấy từ AOI; `fetchMetadata` ghi đè năm/tháng bằng `default_selection` (kho rỗng thì giữ năm hiện tại + `all`). Bỏ cứng 2023-02 và bbox Quảng Ninh/Hải Phòng.
- [x] **U1.26** `FilterPanel`: bỏ `observation_modes`, `quality_flag`, lựa chọn GOSAT2 *Làm:* gỡ khối quality flag, khối chế độ quét, hằng `OBSERVATION_MODES`, và nút GOSAT-2; `quality_flag`/`observation_modes` thành tùy chọn trong `ICo2FilterState` (không còn được gửi) với `// TODO(U4.5)`; bỏ chip `QF=0` ở `AnalyticsPanel`. (Mã tab Processing/`PublishModal` vẫn dùng các trường này ở chỗ riêng.)
- [x] **U1.27** `web/src/features.ts` (cờ `stations`, `processing`, `publish`, `settings` = false), **mỗi cờ có comment `// TODO(U4.x)` trỏ tới việc ở U-4**; `Sidebar`, `AdminLayout`, `App.tsx` đọc cờ để ẩn menu và route. Không xóa mã của các màn hình này *Làm:* `web/src/features.ts` (`FEATURES`), `Sidebar`, `AdminLayout` (lọc tab), `App.tsx` (route có điều kiện) đọc cờ; mã các màn hình giữ nguyên.
- [x] **U1.28** Cờ `publish` tắt thì không gọi `fetchRasterLayers` và ẩn nút Publish (hết request 404 tới `/geonode/raster-layers`) *Làm:* cờ `publish` tắt thì `FilterPanel` không gọi `fetchRasterLayers` và ẩn khối lớp raster, `Header` ẩn nút Xuất bản, `ExplorerView` không dựng `PublishModal`. `tsc`, `build` qua, `oxlint` 0 lỗi.

**1e. Chạy bằng Docker và nghiệm thu**
> **1e xong 2026-12-07 trừ ảnh chụp ở U1.32** (U1.29–U1.31 xong, kiểm trên Docker thật).
- [x] **U1.29** `deploy/api/Dockerfile` (python:3.12-slim, `.[api]`, cài sẵn extension DuckDB) + dịch vụ `api` trong Compose (env nội bộ như các dịch vụ khác, bind `127.0.0.1:8000`, healthcheck `/api/v1/health`) *Làm (2026-12-07):* `deploy/api/Dockerfile` (`python:3.12-slim`, người dùng `co2` uid 10001, `.[api]`, `pip check` sạch, `install_extensions()` lúc build) + dịch vụ `api` trong Compose (`image: co2-api:local`, tự `build:`, bind `127.0.0.1:${API_PORT:-8000}`, healthcheck bằng `python urllib` vì slim không có curl; phụ thuộc `postgres` healthy và `s3-init` xong). Build ~2 phút; kiểm: container `healthy`, `/health` báo Postgres + S3 `ok`.
- [x] **U1.30** Dịch vụ `web`: Dockerfile nhiều giai đoạn (node build → nginx), nginx phục vụ `web/dist` và proxy `/api/` → `api:8000` (một origin, khỏi CORS) *Làm:* `deploy/web/Dockerfile` (node:22-alpine `npm ci && npm run build` → nginx:1.27-alpine) + `nginx.conf` (proxy `/api/` → `api:8000`, `/assets/` cache dài, SPA fallback `try_files … /index.html`); dịch vụ `web` bind `127.0.0.1:${WEB_PORT:-8081}`. *Lệch/phát hiện:* `.dockerignore` gốc loại `web/` (đúng cho image api/airflow) nhưng làm hỏng build web → thêm `deploy/web/Dockerfile.dockerignore` (BuildKit ưu tiên tệp này; chỉ nhận `web/` và `nginx.conf`). Kiểm: `:8081/` và `/admin/overview` 200 (SPA), `:8081/api/v1/{health,metadata,stats}` 200 qua nginx.
- [x] **U1.31** README: cách chạy API/FE ở dev và bằng Docker. Cập nhật `architecture.md` (M6, M8, mục 7, tiến độ) và `scope-mvp.md` (M8 không còn hoãn, có người dùng + JWT) *Làm:* README (mục "API và giao diện", cấu trúc thư mục, hiện trạng); `architecture.md` (bảng M8, mục M8, Compose, mục 7, tiến độ); `scope-mvp.md` (M8 không còn hoãn; dòng JWT đảo một phần).
- [ ] **U1.32** **Nghiệm thu mốc demo 1:** Explorer hiện sounding tháng 9/2026, KPI/biểu đồ khớp số tính từ geopandas; chụp ảnh *Đã làm phần số liệu (2026-12-07):* qua Docker (`:8081`), `/stats` tháng 9/2026 = 1 052 sounding, mean 426,57 / std 1,13 / min 420,49 / max 430,36 / median 426,75 **khớp từng số** với tính trực tiếp bằng geopandas từ S3; `/points` trả đủ 1 052 điểm (`sampled=false`); `/timeseries` có tháng 1 (26 092) và 9 (1 052). **Còn thiếu:** mở Explorer bằng trình duyệt thật để xem bản đồ/biểu đồ hiện đúng và chụp ảnh (cần bạn làm hoặc công cụ trình duyệt).

### U-2a. Đăng nhập (một vai trò: đăng nhập được là toàn quyền; làm trước các endpoint `/admin` của U-2) – **xong 2026-12-07**
- [x] **U2a.1** Thêm `pyjwt`, `argon2-cffi` vào extra `api` *Làm (2026-12-07):* `pyjwt`, `argon2-cffi` trong extra `api` (image Airflow không cài extra này).
- [x] **U2a.2** Model `User` trong `co2.storage.models` (`id`, `username` duy nhất không phân biệt hoa thường, `password_hash`, `is_active`, `created_at`, `last_login_at`; **không có cột vai trò**) + Alembic autogenerate (**đọc lại tệp sinh ra**) + `alembic upgrade head`. Đánh đổi: sau này cần phân quyền thì thêm cột bằng migration *Làm (2026-12-07):* `models.User` + migration `b7c41e9a3d58`. *Lệch:* username lưu **chữ thường** (CHECK `username = lower(username)` + UNIQUE) thay vì chỉ mục hàm `lower()`: đơn giản, autogenerate không nhiễu; đổi lại mất kiểu hoa/thường người dùng gõ. Migration **viết tay theo kiểu autogenerate** vì môi trường làm việc không có PostGIS; đã kiểm trên Postgres 16 thường: `upgrade`, `downgrade`, và `compare_metadata` không lệch so với model. **Bạn chạy `alembic upgrade head`, rồi `alembic revision --autogenerate` để chắc không sinh gì thêm.**
- [x] **U2a.3** `co2/api/users.py` (async, dùng model ở trên): `get_by_username`, `create`, `list`, `set_password`, `set_active`, `touch_login`. *Test:* integration *Làm (2026-12-07):* `co2/api/users.py` (+ `InvalidUsername`, `UserExists`, `LastActiveUser`). `set_active` khóa mọi dòng liên quan `FOR UPDATE` trong một câu lệnh theo thứ tự id (test hai request đồng thời: đúng một cái thành công). Test integration dùng **schema tạm** chỉ có bảng `users` (fixture `auth_engine`), không đụng bảng thật.
- [x] **U2a.4** `co2/api/security.py`: băm/kiểm mật khẩu (argon2), tạo/giải JWT HS256 (`sub`, `exp`); khóa từ `API_JWT_SECRET` (bắt buộc, **không có mặc định**), thời hạn token từ `API_TOKEN_TTL_MINUTES`. *Test:* hết hạn, sai chữ ký, thuật toán `none` bị từ chối *Làm (2026-12-07):* `co2/api/security.py`: argon2id; JWT chỉ HS256, bắt buộc `exp`+`sub`; test `alg=none`, HS512, sai chữ ký, hết hạn, thiếu claim. Khóa từ `API_JWT_SECRET` (>= 32 ký tự, `create_app` từ chối khởi động nếu thiếu), `API_TOKEN_TTL_MINUTES` (mặc định 60).
- [x] **U2a.5** CLI `python -m co2.api create-user --username` (hỏi mật khẩu ẩn, không nhận qua tham số dòng lệnh; đây là cách tạo người dùng đầu tiên). *Test:* tạo trùng → lỗi rõ *Làm (2026-12-07):* `python -m co2.api create-user --username` (nhập mật khẩu hai lần bằng `getpass`; **không có** `--password`, test kiểm). Chạy thật trên Postgres: tạo được, tạo trùng báo lỗi rõ.
- [x] **U2a.6** `POST /api/v1/auth/login`: trả `access_token`, `expires_in`; sai tên hoặc mật khẩu cùng một thông báo và vẫn băm mật khẩu giả khi tên không tồn tại (tránh lộ tài khoản qua thời gian phản hồi); tài khoản khóa → 403 *Làm (2026-12-07):* `POST /auth/login`; sai tên/sai mật khẩu cùng một thông báo, băm giả khi không có tên; tài khoản khóa → 403 **chỉ khi đúng mật khẩu** (sai mật khẩu vẫn 401, khỏi lộ trạng thái khóa). Băm chạy trong threadpool (argon2 tốn CPU).
- [x] **U2a.7** Dependency `current_user` áp cho **toàn bộ router `/api/v1`** trừ `/auth/login` và `/health`; `GET /api/v1/auth/me`. *Test:* duyệt `app.openapi()["paths"]` (**không** duyệt `app.routes`: FastAPI mới gói router include thành `_IncludedRouter` không có `.path`), mọi route (trừ hai route trên) trả 401 khi không token. Các endpoint U-1 được bọc ở bước này; trước đó chỉ chạy local *Làm (2026-12-07):* `auth.current_user` áp lên mọi router trừ `/health` và `/auth/login`. Test duyệt `app.openapi()` (cả `security` lẫn phản hồi thật): đúng hai route công khai không trả 401, router thêm sau mà quên bọc sẽ làm test đỏ. Mỗi request tra lại người dùng trong DB nên khóa tài khoản có hiệu lực ngay. `API_AUTH_ENABLED=false` coi mọi request là người dùng `dev` (cảnh báo lúc khởi động). DB tắt → 503 (không phải 500).
- [x] **U2a.8** Giới hạn đăng nhập sai (5 lần/15 phút theo tên + IP) → 429. Đánh đổi: đếm trong bộ nhớ nên mất khi khởi động lại và không chia sẻ giữa nhiều tiến trình; đủ cho một tiến trình *Làm (2026-12-07):* `co2/api/ratelimit.py`: 5 lần sai/15 phút theo `(tên, IP)` (cấu hình `API_LOGIN_MAX_FAILURES`/`API_LOGIN_WINDOW_MINUTES`), 429 + `Retry-After`, đăng nhập đúng xóa bộ đếm, tên không tồn tại cũng bị đếm. **Hạn chế đã biết:** sau nginx, IP là của proxy nên thực chất đếm theo tên → kẻ tấn công có thể khóa đăng nhập của một tên trong 15 phút; mất khi khởi động lại; kiểm-rồi-ghi không nguyên tử (vài request song song có thể vượt ngưỡng một chút).
- [x] **U2a.9** Quản lý người dùng: `GET/POST /api/v1/users`, `PATCH /api/v1/users/{id}` (khóa/mở, đặt lại mật khẩu). Vì ai đăng nhập cũng toàn quyền, ràng buộc duy nhất: không khóa chính mình và không khóa người dùng hoạt động cuối cùng *Làm (2026-12-07):* `GET/POST /users`, `PATCH /users/{id}` (`co2/api/user_admin.py`). Không khóa chính mình (400), không khóa người dùng hoạt động cuối cùng (409; đổi trạng thái chạy **trước** đổi mật khẩu nên bị từ chối thì chưa đổi gì). Phản hồi không bao giờ chứa băm.
- [x] **U2a.10** `POST /api/v1/auth/change-password` (đổi mật khẩu của chính mình, cần mật khẩu cũ) *Làm (2026-12-07):* `POST /auth/change-password` (204). Mật khẩu hiện tại sai trả **400, không phải 401**, vì FE tự đăng xuất khi gặp 401. Token cũ của chính người đó vẫn dùng được đến khi hết hạn (không có thu hồi).
- [x] **U2a.11** FE: `authStore` + lưu token (`sessionStorage`: mất khi đóng tab, ít rủi ro hơn `localStorage` nhưng vẫn dính XSS; cookie httpOnly an toàn hơn nhưng cần chống CSRF, chưa làm) + interceptor axios gắn `Authorization` + 401 thì về `/login` *Làm (2026-12-07):* `services/http.ts` (token ở `sessionStorage`, interceptor gắn Bearer, 401 → xóa token + báo store; bỏ qua 401 của `/auth/login`), `services/authApi.ts`, `store/useAuthStore.ts`; gắn vào cả `co2Api` lẫn `processingApi`, bỏ `withCredentials`.
- [x] **U2a.12** FE: trang `/login`; `Header` hiện người dùng và nút đăng xuất; thay `fetchCurrentUser` (đang gọi `/user/me` của GeoNode) bằng `/auth/me` *Làm (2026-12-07):* `views/LoginView.tsx`; `Header` hiện tên + đổi mật khẩu + đăng xuất; `/user/me` của GeoNode, `currentUser`, `fetchCurrentUser`, `ICurrentUserResponse` đã gỡ; bỏ chặn 403 `is_superuser` ở `AdminLayout`.
- [x] **U2a.13** FE: chặn **mọi** route (trừ `/login`) khi chưa đăng nhập; hết hạn thì về `/login` *Làm (2026-12-07):* `components/auth/RequireAuth.tsx` bọc mọi route trừ `/login`, đăng nhập xong quay lại trang đang mở; `fetchMetadata` chỉ chạy sau khi đăng nhập.
- [x] **U2a.14** FE: màn quản lý người dùng (danh sách, tạo, khóa/mở, đặt lại mật khẩu) và đổi mật khẩu của mình *Làm (2026-12-07):* `views/admin/UsersManager.tsx` (`/admin/users`: danh sách, tạo, khóa/mở, đặt lại mật khẩu) và `ChangePasswordModal`.
- [x] **U2a.15** `deploy/.env.example` thêm `API_JWT_SECRET` (+ cách sinh); kiểm tay: đăng nhập đúng/sai, token hết hạn, khóa tài khoản *Làm (2026-12-07):* `deploy/.env.example` + Compose (`API_JWT_SECRET: ${API_JWT_SECRET:-}`: để trống thay vì `:?` để thiếu khóa chỉ làm `api` không khởi động chứ không làm hỏng mọi lệnh compose); README. Kiểm tay bằng trình duyệt thật (Playwright, API + Vite + Postgres 16): chuyển hướng /login, sai mật khẩu, đăng nhập, tải lại giữ phiên, tạo/khóa người dùng, không khóa được mình, đổi mật khẩu sai (không bị đăng xuất), token hỏng → về /login và xóa token, đăng xuất.

### U-2. Admin: kho dữ liệu và điều khiển pipeline (mốc demo 2)

**2a. Đọc kho dữ liệu** (hàm truy vấn đặt trong `co2.storage`, endpoint chỉ gọi)
- [ ] **U2.1** `co2/api/repo.py` (async, dùng model của `co2.storage.models`): `overview()` = số `raw_files` theo trạng thái, tổng dung lượng, khoảng thời gian, số ngày xử lý `OK`, số tệp đang `ERROR`. *Test:* integration
- [ ] **U2.2** `GET /api/v1/admin/overview` (`async def`) dùng hàm trên
- [ ] **U2.3** `repo.raw_files()` + `GET /api/v1/admin/raw-files`: lọc trạng thái/ngày, phân trang, kèm trạng thái xử lý (`OK`/`ERROR`/chưa xử lý, theo `params_hash` hiện hành)
- [ ] **U2.4** `repo.processing_runs()` + `GET /api/v1/admin/processing-runs`: lọc trạng thái, phân trang, hiện `error`
- [ ] **U2.5** `GET /api/v1/admin/partitions` (`def`, đọc S3): cây năm → tháng → tệp (số tệp, dung lượng, số sounding đọc từ **footer Parquet**, không quét dữ liệu)
- [ ] **U2.6** *(tùy chọn)* `GET /api/v1/admin/export` (CSV/GeoJSON, giới hạn số dòng)

**2b. Airflow REST**
- [x] **U2.7** Spike xác thực: gọi Airflow `/api/v2` bằng `httpx` (lấy token với SimpleAuthManager đang bật, rồi `GET /api/v2/dags`); **ghi lại đường dẫn token thật** vào `session.md`, không đoán *Làm (2026-12-07, môi trường cloud không có Docker):* chạy **Airflow 3.3.2 thật** (cùng phiên bản image Compose) trong venv Python 3.12 với SQLite + `SIMPLE_AUTH_MANAGER_ALL_ADMINS=true`, thêm `dag-processor` với một DAG giả tên `dag_process_xco2`. **Token:** `POST /auth/token` thân JSON `{"username","password"}` → **201** `{"access_token"}` (không có thân thì 500); ở `ALL_ADMINS` bỏ qua cả tên lẫn mật khẩu. `GET /api/v2/dags` cũng chạy không token (coi là admin ẩn danh), token rác → 403. Kết quả chi tiết ở `session.md`. **Giới hạn:** chưa thử trên chính stack Compose và chưa thử DAG thật (cần Dask, S3).
- [x] **U2.8** `co2/api/airflow.py` (`httpx.AsyncClient`): URL và tài khoản dịch vụ từ env; `list_dags`, `list_runs`, `get_run`, `trigger_run(conf)`, `list_task_instances`, `set_paused`; Airflow không phản hồi → 503, có timeout. *Test:* `httpx.MockTransport` *Làm (2026-12-07):* `co2/api/airflow.py` (`AirflowClient`): `list_dags`, `get_dag`, `set_paused`, `list_runs`, `get_run`, `trigger_run`, `list_task_instances`. Xin token một lần rồi giữ, 401/403 thì xin lại đúng một lần. Lỗi: `AirflowUnavailable` (không kết nối, hết giờ, 5xx, tài khoản dịch vụ bị từ chối → 503, thông báo không lộ địa chỉ/tài khoản), `AirflowNotFound`, `AirflowRejected` (400/409/422 kèm lý do). Cấu hình `API_AIRFLOW_URL/USERNAME/PASSWORD/TIMEOUT_S` (chưa đặt URL thì 503, API vẫn khởi động); Compose và `.env.example` đã thêm. `create_app(airflow=...)`, `deps.get_airflow`. Test `tests/api/test_airflow.py` (MockTransport, 19 test) và đã chạy tay với Airflow 3.3.2 thật (danh sách DAG, bỏ pause, tạo run `conf`, xem run, task, 404, 400, Airflow tắt). **Chưa kiểm:** gọi từ container `api` tới `airflow-apiserver` trong Compose.
- [x] **U2.9** `GET /api/v1/admin/pipelines`: hai DAG, trạng thái pause, lịch, run gần nhất *Làm (2026-12-07):* `co2/api/pipelines.py` (`PIPELINE_DAGS` = whitelist hai DAG; `RunOut`, `PipelineOut`, `run_out()` dùng lại ở U2.10). Mỗi DAG: `get_dag` + `list_runs(limit=1)`, gọi song song. DAG Airflow chưa nạp → vẫn có mặt với `found=false`; một DAG lỗi Airflow → 503 cho cả danh sách. Trường dùng tên của ta (`run_id`, `schedule`, `triggered_by`). Test `tests/api/test_pipelines.py` (8 test, MockTransport) + đã chạy với **Airflow 3.3.2 thật** (stub hai DAG): khớp tên trường, Airflow tắt → 503. **Chưa kiểm:** DAG thật và Compose.
- [x] **U2.10** `GET /api/v1/admin/pipelines/{dag_id}/runs` và `.../runs/{run_id}` (kèm task) *Làm (2026-12-07):* `?limit=1..100&offset=` (mới nhất trước, trả `{runs, total}`); chi tiết run = `RunOut` + `tasks[]` (`task_id, state, map_index, try_number, max_tries, start/end_date, duration_s`). DAG ngoài whitelist → 404 mà không gọi Airflow; run không có → 404 (handler `AirflowNotFound` ở `app.py`). Chạy thật trên Airflow 3.3.2: id run có `+`/`:` đi qua đúng.
- [x] **U2.11** `POST /api/v1/admin/pipelines/{dag_id}/runs`: chỉ DAG trong danh sách cho phép, kiểm tham số (`start`/`end` là ngày, `force` phải kèm `start`, `lookback_days` trong khoảng) dùng lại luật của `co2.orchestration` (**phương án A đã chốt 2026-12-07:** tách hàm kiểm tham số thuần ra module nhẹ cho cả `orchestration` và `api` import, vì `orchestration` kéo `ingestion`/`processing` còn `test_package_layout` cấm `co2.api` kéo `h5py/earthaccess/distributed`); trả 202 (Airflow tự trả 200; ta chọn 202 vì run mới chỉ được xếp hàng, đã kiểm ở U2.7). *Test:* tham số sai → 422 *Làm (2026-12-07):* luật nằm ở **`src/co2/run_params.py`** (`parse_day`, `check_lookback_days` 0..366, `check_ingest_window`, `resolve_process_window`); `orchestration` bọc `ParamError` thành `FatalError` nên hành vi DAG không đổi (trừ **mới: `lookback_days` > 366 hoặc không phải số nguyên là lỗi**). `RunRequest` kiểu chặt, `extra=forbid`; mỗi DAG chỉ nhận tham số của nó (`RUN_PARAMS`), tham số không gửi thì **không** vào `conf` (DAG dùng mặc định của `Param`). Sai → 422 trước khi gọi Airflow; Airflow từ chối (`AirflowRejected`) → lý do của nó, 400 đổi thành 422. 31 test API + `tests/test_run_params.py`; layout test mới: `co2.api.app` không kéo `ingestion/processing/orchestration`.
- [x] **U2.12** `PATCH /api/v1/admin/pipelines/{dag_id}` bật/tắt pause (DAG tạo ra ở trạng thái paused) *Làm (2026-12-07):* thân `{"is_paused": bool}` (chặt), trả `PipelineOut` đọc lại từ Airflow; DAG chưa nạp → 404.
- [ ] **U2.13** `GET /api/v1/admin/services`: Postgres, S3, Airflow, Dask scheduler (thay `psutil`); kiểm cách hỏi Dask scheduler trước khi viết

**2c. Frontend**
- [ ] **U2.14** `adminApi.ts` + kiểu dữ liệu mới; bỏ các hàm legacy tương ứng khỏi `co2Api.ts`
- [ ] **U2.15** Admin Overview nối `/overview` + `/services` (`SystemKpiCards`, `ServiceTopology`; bỏ `HardwareTelemetry`)
- [ ] **U2.16** `SatelliteDataManager` + `RawFilesModal` nối `/raw-files`, `/processing-runs`
- [ ] **U2.17** `ParquetTreeCatalog` nối `/partitions`
- [ ] **U2.18** Màn Pipeline: danh sách DAG, bảng run (poll 5 giây), chi tiết task
- [ ] **U2.19** Form kích hoạt run (`start`/`end`/`force`/`lookback_days`/`retry_rejected`), cảnh báo `force` phải kèm `start` và đổi tham số QC/AOI/độ phân giải sẽ xử lý lại (đổi `params_hash`)
- [ ] **U2.20** **Nghiệm thu mốc demo 2:** kích hoạt `dag_process_xco2` từ UI, thấy chạy xong và số liệu kho cập nhật; chụp ảnh

### U-3. Lớp lưới ngày/tháng (đầu ra chính của M4) – **làm trước U-2 theo yêu cầu 2026-12-07; code xong, còn nghiệm thu trên dữ liệu thật**
> **Làm (2026-12-07):** backend `src/co2/api/grid.py` (+ `deps.get_grid`, `create_app(grid_store=...)`), 33 test `tests/api/test_grid.py` (không cần Docker); FE `web/src/components/grid/*`, `store/useGridStore.ts`, `services/gridApi.ts`, `utils/gridColor.ts`, `types/grid.ts`. `tsc`, `build` qua, `oxlint` không thêm cảnh báo. Đã chạy thật bằng Playwright trên Zarr giả lập 200×180 (API + Vite): hover, bấm ô, chuỗi thời gian, đổi biến, chuyển ngày/tháng; số trên tooltip khớp từng số với Zarr. **Chưa thử trên S3 + dữ liệu thật** (môi trường làm việc không có Docker/S3).
- [ ] **U3.1** Spike: `zarr_io.open_grid` đọc một lát cắt thời gian của lưới tháng/ngày từ S3; đo thời gian và kích thước (200×180 ô) *Làm một nửa:* spike **cục bộ** (Zarr 3.4.2) xác nhận: ngày không có dữ liệu thì **không có chunk**; chunk ghi đè thành rỗng bị xóa (nhưng **thư mục rỗng còn sót trên đĩa cục bộ**, S3 không có thư mục); mở store + đọc một ngày ~0,03 s cục bộ. **Còn lại:** đo mở store/đọc lát cắt/`find` trên SeaweedFS thật (số `ls` quyết định TTL cache 60 s có đủ không)
- [x] **U3.2** `GET /api/v1/grid/times?kind=daily|monthly` *Làm:* liệt kê **tệp** chunk của `n_obs` (`fs.find`) rồi đổi chỉ số sang ngày; không đọc dữ liệu. Phải liệt kê tệp chứ không phải thư mục (xem U3.1). Cache 60 s. Store chưa tồn tại → danh sách rỗng. Phụ thuộc bố cục chunk Zarr 3 (`<biến>/c/<t>/…`); "đã xử lý nhưng không có dữ liệu" vẫn chỉ phân biệt được qua `processing_runs`
- [x] **U3.3** `GET /api/v1/grid/{kind}/{time}?vars=` *Làm (lệch kế hoạch, có chủ ý):* **dạng cột thưa**, chỉ các ô `n_obs > 0`: `{lat_min, lon_min, res, n_lat, n_lon, vars, n_cells, cells:{i, j, <biến>…}}`, thay cho mảng đầy `null`. Đo thử: 500 ô có dữ liệu = 7 KB so với 211 KB mỗi biến (dense, gzip 2 KB); tháng 9/2026 thật chỉ ~3% ô có dữ liệu. `lat_min/lon_min` là **cạnh** ô (0, 0), không phải tâm (`lat/lon` trong Zarr là tâm ô). Thêm `source`, `product_version` để truy vết. `time`: ngày `YYYY-MM-DD`; tháng `YYYY-MM` hoặc `YYYY-MM-01`. Không có dữ liệu → 404; biến lạ hoặc `n_days` ở lưới ngày → 422. Số thực làm tròn 4 chữ số (tránh `426.57000732421875` của float32). Chưa bật gzip trong app (nginx/uvicorn lo; phản hồi thưa đã nhỏ)
- [x] **U3.4** `GET /api/v1/grid/{kind}/point?lat&lon&start&end&vars=` *Làm:* chuỗi tại ô chứa `(lat, lon)` (biên bắc/đông thuộc ô cuối như `gridding.cell_index`; ngoài lưới → 422). Chỉ đọc các chunk **có thật** (từ `times`) và chỉ trả các thời điểm ô **có quan trắc**, kèm `n_scanned`/`n_points`. Tối đa 366 thời điểm có dữ liệu mỗi lần (vượt → 422). Chunk theo từng ngày nên một ô qua N ngày là N lần GET; chấp nhận ở quy mô này, không đổi bố cục chunk. Route `point` phải khai báo **trước** `{time}` (có test)
- [x] **U3.5** Test với Zarr nhỏ trong thư mục tạm *Làm:* `GridStore(root=...)` (đọc thư mục cục bộ cùng bố cục, như `Lake(root=...)`); `tests/api/test_grid.py` (33 test): đối chiếu giá trị đã ghi, hình học (cạnh so với tâm), danh sách thời điểm (ngày ghi đè thành rỗng biến mất), ô biên, giới hạn, 503 không lộ chi tiết kết nối, mở store một lần, TTL. Test 401 của router đã tự phủ route mới (`test_auth` duyệt `openapi()`)
- [x] **U3.6** FE: `gridApi.ts` + kiểu dữ liệu (`services/gridApi.ts`, `types/grid.ts`)
- [x] **U3.7** FE: lớp lưới deck.gl *Lệch kế hoạch:* **`PolygonLayer` (ô vuông) thay vì bitmap**: vị trí đúng trên Web Mercator (ảnh tuyến tính theo vĩ độ có nguy cơ lệch tới ~1 ô ở 25°N; chưa kiểm hành vi của `BitmapLayer`), có sẵn hover/bấm ô. Đổi lại: lưới dense lớn sẽ nặng hơn bitmap (không phải vấn đề với dữ liệu thưa). Thang màu theo biến ở `utils/gridColor.ts` (XCO₂ dùng thang cố định 395–435 như sounding; biến khác dùng thang tuần tự theo dữ liệu; `n_obs` thang log). Chú giải là `GridLegend` riêng (không dùng lại `ColorLegend` vì nó cố định theo XCO₂)
- [x] **U3.8** FE: bộ chọn chế độ Sounding | Lưới ngày | Lưới tháng (`GridModeSwitch`) và chọn thời điểm/biến (`GridPanel`, mặc định mốc mới nhất). Store riêng `useGridStore` (không làm phình `useCo2Store`), bỏ kết quả của request cũ khi bấm nhanh. *Quyết định:* ở chế độ lưới **ẩn** `FilterPanel`, `TimelineSlider` và `AnalyticsPanel` (KPI/histogram/timeseries tính trên sounding nên sẽ không khớp bản đồ lưới); tính lại theo lưới là việc thêm, chưa làm
- [x] **U3.9** FE: tooltip ô (`GridTooltip`: trung bình, độ lệch chuẩn, `n_obs`, bất định, `n_days` ở lưới tháng) + bấm ô thì vẽ chuỗi thời gian bằng ECharts (`GridCellPanel`; trục Y XCO₂ tự tính khoảng vì ECharts `scale` cho trục 200–700 khi chỉ có một điểm)
- [x] **U3.10** FE: ô trống không tô màu; chú thích "Ô trống = vệ tinh không đo được (quỹ đạo, mây), chưa được nội suy" ở `GridLegend`; thông báo hướng dẫn chạy `dag_process_xco2` khi chưa có lưới
- [ ] **U3.11** **Nghiệm thu mốc demo 3:** xem lưới tháng 9/2026 trên **dữ liệu thật**, so giá trị một ô với Zarr; chụp ảnh. *Đã làm một phần:* trên Zarr giả lập, ô tâm 19,25°N 109,25°E: tooltip 424,20 ppm / std 0,68 / n_obs 6 / bất định 0,45 / 3 ngày **khớp từng số** với Zarr. Còn lại: chạy với S3 thật (Docker), kiểm vị trí ô đúng trên nền bản đồ (môi trường làm việc không tải được nền Carto, nên chưa kiểm bằng mắt), chụp ảnh

### U-4. Đã có UI nhưng **ẩn** ở giai đoạn 1 – làm ở giai đoạn sau (không bỏ)
Mã FE của các mục này **vẫn nằm trong `web/`**, chỉ tắt bằng cờ ở `web/src/features.ts` (mỗi cờ có comment `// TODO(U4.x)`). `legacy/co2_app` và `legacy/co2_frontend` giữ lại làm tham chiếu đến khi xong U-4. Mỗi mục dưới đây phụ thuộc một quyết định chưa chốt nên chưa chia nhỏ; chia khi đến lượt.

- [ ] **U4.1 Trạm** (cờ `stations`). FE: `StationsView`, `StationDetailView`, `GroundStationManager`, `StationModal`, `StationCsvImportModal`. Endpoint legacy cần làm lại ở `/api/v1`: danh sách/chi tiết/số đo/xuất của trạm, tạo/sửa trạm, nhập CSV số đo, tải mẫu CSV, xuất. Phụ thuộc **G**: nguồn dữ liệu, chỉ tiêu (tập hiện có không đo CO2), lưu GeoParquet hay bảng Postgres
- [ ] **U4.2 Xử lý/nội suy** (cờ `processing`). FE: `ProcessingView` + các tab `DataInputs`, `Imputation`, `Co`, `Xco`, `ModelsJobs`, `Map`, `RegionPicker`, `StationPicker`, `JobPanel`. Legacy có 17 endpoint `/admin/processing/*` chạy job subprocess cục bộ. Phụ thuộc **F** (ai làm nội suy) và **B** (M5); job nên chạy qua Airflow (`dag_train_model`/`dag_extract_co2`) thay vì subprocess
- [ ] **U4.3 Publish** (cờ `publish`). FE: `PublishModal`, `ExportMapPreview`, danh sách lớp raster nền. Legacy tạo GeoTIFF IDW tại chỗ rồi upload GeoNode bằng cookie người dùng; sẽ thay bằng luồng M5 → `products` → M7 với tài khoản dịch vụ. Phụ thuộc **B** và **C**
- [ ] **U4.4 Cấu hình tham số** (cờ `settings`). FE: `SettingsView`, `AdminSettingsView`. Phụ thuộc quyết định **F**: lưu tham số ở đâu (DB hay DAG `params`) và cảnh báo xử lý lại khi đổi `params_hash`
- [ ] **U4.5 Bộ lọc đã gỡ:** `observation_modes` (cần M4 giữ chế độ quan sát), `quality_flag` (cần bỏ QC cứng flag 0 ở M4), chọn GOSAT2 (cần connector GOSAT-2, đang hoãn)
- [ ] **U4.6** *(nếu bỏ U2.6)* xuất dữ liệu sounding/trạm (CSV/GeoJSON)

### Thứ tự và phụ thuộc
U-0.x (đã chốt, chỉ còn **U1.20**: commit `legacy/` khi bạn yêu cầu) → U-1 → U-2a → **U-3 (làm trước U-2 theo yêu cầu 2026-12-07)** → U-2 → (U-4 theo F/G/B/C). Các endpoint U-1 đã được bọc xác thực (U2a.7, xong). Điểm bắt đầu: **U1.1**. **D (backfill) nên chạy nền ngay** để UI có nhiều tháng dữ liệu hơn (hiện chỉ 62 ngày: tháng 1 và 7–9/2026). Phần còn lại của **A** (xác nhận chuỗi Asset tự động) làm xen kẽ, không chặn UI.

## Mốc MVP: bản đồ tháng XCO2 + độ bất định trên GeoNode, sinh tự động

Thứ tự đã chốt: **A → B → C** (D chạy nền song song, E nên xử lý trước hoặc cùng A). **Từ 2026-12-06, U đứng trước B và C**; A còn lại (xác nhận chuỗi tự động) làm xen kẽ.

> **Đang xem xét lại (2026-12-06):** phải tích hợp M1 + M3 + M4 vào một nền tảng quản lý có sẵn, và dữ liệu trạm trở thành việc chính. Xem **F** và **G** bên dưới. Nền tảng đó rất có thể là `legacy/co2_app` + `legacy/co2_frontend` (chờ xác nhận, xem U-0.x); các việc về API và FE của F đã được chuyển thành **U**.

### A. Airflow: bọc M1 và M4 thành DAG
Mục tiêu: pipeline tự chạy và nhìn thấy được (đồ thị DAG, lịch sử run, Asset, retry, Dask dashboard).

Đã chốt (2026-12-06):
- **Dask dạng dịch vụ** trong Compose (`dask-scheduler` + `dask-worker`), không dùng `LocalCluster` trong task. Lý do: dashboard cố định để trình diễn, đúng thiết kế, đo scaling bằng `--scale dask-worker=N`. Đổi lại: image worker phải có cùng `co2` và **cùng phiên bản Python/dask/distributed** với image Airflow (hiện 3.12, dask/distributed 2026.11.0), mỗi worker cần volume tạm riêng cho RAW tải về, sửa code thì phải build lại/khởi động lại worker
- **Airflow `apache/airflow:3.3.2-python3.12`**, image riêng build từ đó + cài `co2` (cùng Python 3.12 với dự án). Chọn 3.3.2 thay vì 3.4.0 (mới nhất, phát hành 2026-11-06, 3.4.1rc1 đã có từ 2026-12-05): 3.3.2 là bản vá thứ ba của nhánh 3.3, ổn định hơn; chọn theo độ chín của bản phát hành, chưa so sánh tính năng. Nâng lên 3.4.x sau khi 3.4.1 ra
- **Cảnh báo lỗi (email/Telegram): làm sau** (xem mục "Hoàn thiện"); giai đoạn này chỉ dựa vào log và Airflow UI

Việc:
- [x] **Spike cài đặt (xong 2026-12-06):** `deploy/airflow/Dockerfile` build được image Airflow 3.3.2 + `co2[ingestion,processing]` (dùng constraints Airflow), `pip check` sạch, 199 test không-integration và 189 test integration đều qua trong image. Không có xung đột. **Còn lại:** constraints Airflow **không ghim** dask/distributed/zarr/geopandas (hiện giải ra dask 2026.11.0, zarr 3.4.2) → khi làm Compose phải ghim dask/distributed (hoặc dùng cùng một image cho Airflow và worker) để build lại không bị lệch phiên bản giữa driver và worker
- [x] **Compose (xong 2026-12-06):** `airflow-init` (tạo CSDL `airflow` + `db migrate`), `airflow-apiserver`, `scheduler`, `dag-processor`, `triggerer` (LocalExecutor), `dask-scheduler` + `dask-worker` (dashboard 8787), mount `dags/`, `DASK_SCHEDULER_ADDRESS`; một image `co2-airflow` dùng chung (giải quyết lệch phiên bản dask). Đã kiểm: 4 dịch vụ Airflow healthy, UI/API 3.3.2 trả 200, `Client(DASK_SCHEDULER_ADDRESS)` từ scheduler thấy 2 worker (`--scale`), worker import được `co2`, đọc được Postgres, `TMPDIR` trỏ volume. Earthdata chỉ nạp cho `airflow-scheduler` từ `../.env`. **Còn thiếu:** chưa chạy thử `processing.run()` qua Dask service thật; Airflow chưa có đăng nhập (dev); gộp `.env` (mục E)
- [x] **A.3 `dags/dag_ingest_oco2.py` (xong 2026-12-06):** `@daily`, gọi `orchestration.ingest_step()` → `run_ingest()`; `retries=3` + backoff mũ; pool `nasa_earthdata` (1 slot, tạo trong `init.sh`); lỗi xác thực/thiếu watermark/sai tham số → `AirflowFailException` (không retry); tệp lỗi → retry (chỉ tải phần thiếu); tệp `REJECTED` chỉ cảnh báo; Asset `raw_xco2` chỉ phát khi có tệp **mới** (task `announce_new_raw` bị skip nếu không). Tham số khi chạy tay: `start/end/lookback_days/retry_rejected`
- [x] **A.4 `dags/dag_process_xco2.py` (xong 2026-12-06):** lịch = Asset `raw_xco2`, `max_active_runs=1`, pool `dask_jobs`; `process_daily` (Dask service, mặc định xử lý mọi tệp RAW **chưa xử lý** nên tự thử lại tệp lỗi) → `aggregate_monthly` (chỉ các tháng có ngày vừa xử lý) → `announce_new_grid` (phát `processed_grid`, skip nếu không có lưới mới); song song `check_errors` làm run failed nếu có tệp lỗi. Tham số: `start/end/force` (`force` bắt buộc kèm `start`). Logic ở `src/co2/orchestration.py` (test không cần Airflow: `tests/test_orchestration.py`)
- [x] Đã kiểm trên stack thật: DAG nạp không lỗi; `dag_process_xco2` chạy tay trên Dask service (6 tệp 1–13/9, gộp tháng 2026-09); chạy lại cùng tham số → bỏ qua 6 tệp, `announce_new_grid` skipped; `force` không kèm `start` → fail ngay lần thử 1, không retry
- [ ] **Còn lại của A:** (1) xác nhận trên stack thật: chuỗi tự động `dag_ingest_oco2` → Asset → `dag_process_xco2` (run theo lịch đầu tiên ở chế độ tăng dần phải tải 22 tệp NASA ≈ 80 phút, ~3,8 phút/tệp), run ingest "không có tệp mới" kết thúc thành công, cách ly một tệp hỏng qua Airflow (đã có test ở mức package); (2) ảnh chụp UI để trình diễn; (3) kết quả đo thời gian một run đầy đủ

### B. M5 baseline: nội suy → độ bất định → COG → `products`
Nền tảng có sẵn **chưa** nội suy từ XCO2 vệ tinh (chỉ nội suy từ dữ liệu trạm), nên phần này vẫn cần. Còn phải chốt (mục F) việc nội suy XCO2 nằm ở phía nào và đầu ra có cần là COG hay chỉ là dữ liệu qua API.
- [ ] Chốt tên mô hình trong COG (`m<model>`: có kèm phiên bản không) và `model_name/model_version` ở `products`
- [ ] `src/co2/ml/`: IDW làm baseline trước (Kriging sau); đầu vào lưới tháng (rồi lưới ngày); đầu ra bản đồ liên tục + bản đồ độ bất định
- [ ] Ghi COG (`storage.cog_io.write_cog`) + `catalog.upsert_product` (`xco2_monthly`, `unc_monthly`); CLI `python -m co2.ml ...`
- [ ] Đánh giá baseline theo khối không gian–thời gian (RMSE/MAE/bias) để có mốc cho champion sau này
- [ ] `dags/dag_extract_co2.py` (Asset `processed_grid` → `product_xco2`)

### C. M7 publish sang GeoNode
Người dùng đã có project chạy trên nền GeoNode. **Cần xác nhận (mục F)** project/nền tảng quản lý có sẵn có chính là hệ thống này không; nếu bản đồ do nền tảng đó tạo và hiển thị thì C có thể giảm hoặc bỏ.
- [ ] Xác nhận phiên bản GeoNode, địa chỉ, tài khoản dịch vụ quyền tối thiểu; thử tay upload một COG (UI và `POST /api/v2/uploads/upload`) để kiểm tra đường dẫn API trong `architecture.md` mục M7
- [ ] `src/co2/publisher/`: chính sách chọn (bản đồ tháng + ngày gần nhất) → upload → chờ import → metadata → quyền → ghi `geonode_id`, `publish_status`; GeoNode lỗi thì giữ `PENDING`, upload lỗi thì `FAILED` và xóa tài nguyên dở dang
- [ ] `dags/dag_publish_geonode.py` (Asset `product_xco2`)
- [ ] Kiểm tra đầu-cuối: một chu kỳ từ RAW đến bản đồ tháng trên GeoNode, không can thiệp tay

### D. Dữ liệu (chạy nền, bắt đầu sớm)
- [ ] Backfill OCO-2 ~1 năm (`python -m co2.ingestion --start ... --end ...`; ước tính ~24 giờ vì NASA ~0,2 MB/s), rồi `python -m co2.processing ...` và `monthly` cho cùng khoảng ngày; mục tiêu: lưới 1 năm
- [ ] Chạy `monthly.run_monthly()` trên S3 thật cho tháng 1/2026 và thêm test trong `tests/processing/`
- [ ] **Xóa `part-0.parquet` cũ** trong `processed/soundings/.../month=01/` rồi chạy lại `--force` cho tháng 1 (nếu không, đọc cả thư mục tháng bị trùng dòng)

### E. Nợ kỹ thuật nhỏ
- [ ] Ghim tag `SEAWEEDFS_TAG` và `amazon/aws-cli` trong Compose (đang `latest`)
- [ ] Gộp hai tệp `.env` (gốc và `deploy/`) thành một nguồn, hoặc ghi rõ biến nào ở đâu (Airflow sẽ thêm nhiều biến)
- [ ] Hàm mở rộng trục thời gian Zarr (hiện cố định đến 2030-12-31; chưa cấp bách)

### F. Tích hợp vào nền tảng quản lý có sẵn (mới, 2026-12-06)
Bối cảnh (người dùng cung cấp): nền tảng đang lưu tệp raw, nội suy dựa trên dữ liệu trạm, **chưa** có nội suy từ XCO2 vệ tinh. Cần tích hợp **M1 + M3 + M4** vào đó. Nền tảng đó **lấy dữ liệu qua API do ta cung cấp**. Giao diện (FE) viết trong nền tảng đó để: (1) kích hoạt và theo dõi pipeline, (2) xem dữ liệu đã thu nhận/xử lý, (3) cấu hình tham số.

Cần tìm hiểu/chốt (chưa biết, không tự quyết):
- [ ] Công nghệ của nền tảng đó (backend, frontend, cách triển khai, cùng mạng Docker với stack này không) và cách xác thực khi gọi API của ta
- [ ] **Hợp đồng dữ liệu:** nền tảng cần gì từ API (lưới ngày/tháng, sounding theo bbox/thời gian, danh mục `raw_files`, trạng thái xử lý, dữ liệu trạm)? định dạng, đơn vị, độ phân giải thời gian
- [ ] **Ai làm nội suy XCO2 → CO2:** ta (M5, mục B) hay nền tảng đó (ta chỉ cấp lưới)? Đầu ra bản đồ nằm ở đâu (COG trong `products`, GeoNode, hay do nền tảng tự dựng)
- [ ] **Trùng lưu trữ:** nền tảng đang lưu raw ở đâu (S3 nào, cấu trúc nào) so với M3 của ta; dùng chung hay tách, tránh hai nguồn sự thật
- [ ] Quan hệ với Airflow: đề xuất FE → API của ta (M6) → Airflow REST (`/api/v2`), không để trình duyệt gọi thẳng Airflow; DAG khai báo `params` (`start`, `end`, `force`)

Việc:
- [ ] Thiết kế **hợp đồng API** (OpenAPI) trước khi code: dữ liệu, danh mục/trạng thái, admin (kích hoạt/xem run), tham số. M6 từ "tối thiểu, sau MVP" nâng lên **thuộc đường găng** vì nền tảng kia gọi vào đây
- [ ] M6: endpoint đọc dữ liệu/danh mục/trạng thái (SQLAlchemy async + asyncpg), giới hạn bbox/thời gian/số bản ghi + phân trang, không trả raster lớn qua JSON
- [ ] M6 admin: kích hoạt DAG và xem run qua Airflow REST (tài khoản dịch vụ, JWT), API key cho `/admin`
- [ ] **Cấu hình tham số:** quyết định lưu ở đâu (DB hay DAG `params`) và kiểm tra hợp lệ; lưu ý đổi tham số QC/AOI/độ phân giải đổi `params_hash` nên các tệp bị xử lý lại (cần cảnh báo trên FE)
- [ ] FE trong nền tảng đó: màn hình kích hoạt/theo dõi pipeline, màn hình dữ liệu đã thu nhận/xử lý, màn hình cấu hình tham số

### G. M1 bổ sung: ingest + process dữ liệu trạm (mới, 2026-12-06; **phần chính xong 2026-12-07**)
**Đổi so với phạm vi cũ:** `scope-mvp.md` mục 4 coi trạm là "nhập một lần, chỉ để ablation". Nay nền tảng kia nội suy từ trạm nên trạm là dữ liệu chính thức. **Đã chốt (người dùng):** nguồn chỉ 10 CSV trong `stations/` (cố định đến 31/03/2026) → nhập một lần; lưu lai (danh mục ở Postgres, số đo ở Parquet); tách hai bước `ingest`/`process`. Thiết kế: `docs/superpowers/specs/2026-12-06-station-data-design.md`; kế hoạch: `docs/superpowers/plans/2026-12-06-station-data-import.md`.

Đã chốt:
- [x] **Nguồn:** chỉ tập CSV có sẵn → nhập một lần, không DAG
- [x] **Nơi lưu:** lai (bảng `stations` + Parquet số đo)
- [x] **Chỉ tiêu:** nhập đủ mọi cột; nội suy của nền tảng chỉ dùng CO, NO2, O3, SO2 (CO2 trạm không có trong repo). Việc nội suy thuộc nền tảng, không thuộc G
- [x] Khoảng thời gian, số trạm: 10 trạm số đo, 2024-12-31 18:00Z → 2026-03-31 16:00Z, 817 673 dòng (độ phủ so với OCO-2 sẽ biết khi làm ghép)

Việc đã làm (`src/co2/stations/`, CLI `python -m co2.stations`):
- [x] Chuẩn hóa (`normalize`, `params`): UTC (giờ địa phương UTC+7), đơn vị CO tự nhận theo ngày, `qc_flag` 0/1/2, khử trùng, báo cột lạ; cấu hình và băm bằng `StationParams`
- [x] `ingest`: RAW bất biến + `raw_files` (`source='station'`), idempotent, đổi nội dung cùng tên là lỗi
- [x] `process`: Parquet theo trạm + bảng `stations` (migration `d2f5bd2df266`) + `processing_runs` (`stage='station'`); chạy lại bỏ qua, `--force` xử lý lại
- [x] Chạy thật: 11 tệp, 121 trạm trong danh mục (10 có số đo), lần hai 11 SKIPPED

Còn lại / hoãn:
- [ ] **Nhà cung cấp xác nhận đơn vị và múi giờ** (hiện suy từ dữ liệu); nếu khác thì đổi `StationParams` rồi `process --force`
- [ ] Endpoint `/stations`, `/stations/{id}/measurements` (chờ khung API, thuộc U4.1)
- [ ] Ghép sounding ↔ trạm (`collocation`, M4.7, port từ `legacy/`) nếu còn cần cho ablation
- [ ] DAG trạm (`dag_ingest_station`, `dag_process_station`, Asset `raw_station`): chỉ làm nếu về sau có nguồn cập nhật định kỳ
- [ ] Nới ràng buộc "champion không phụ thuộc đặc trưng trạm": chỉ khi có dữ liệu trạm cho ngày mới

## Sau MVP

### AI + MLOps (T11–T15)
- [ ] ERA5: connector + đưa về lưới 0,1° (regrid; tham chiếu `legacy/m1-thu-nhận/connectors/cds_era5.py`, `legacy/m4-xu-ly-song-song/aux_regrid.py`); quyết định gộp vào `dag_ingest_oco2` hay script riêng
- [ ] XGBoost/RF + độ bất định (quantile/ensemble), chia theo khối không gian–thời gian; champion phải thắng baseline nội suy theo RMSE trên tập kiểm tra cố định
- [ ] MLflow (CSDL `mlflow`, artifact bucket `models`), `dag_train_model`
- [ ] Thí nghiệm ablation đặc trưng trạm (phụ thuộc mục G)

### Hoàn thiện
- [ ] **Cảnh báo lỗi DAG qua email** (hoãn từ bước A): `on_failure_callback`/SMTP cho các DAG; chọn máy chủ SMTP (hoặc Telegram thay thế), đặt thông tin xác thực qua env. Cần thiết để đạt chỉ tiêu vận hành, không chặn MVP
- [ ] M6 phần còn lại sau mục F (`/point`, `/timeseries`, tile qua TiTiler); p95 ≤ 500 ms (danh mục), ≤ 2 s (chuỗi thời gian 1 năm tại một điểm)
- [ ] (Tùy chọn) trang HTML MapLibre + TiTiler có slider ngày
- [ ] Xử lý RAW trực tiếp trên S3 (không tải tạm) nếu muốn bớt I/O
- [ ] Đo lại benchmark scaling ở chế độ stress sau khi đổi cách ghi Parquet; cân nhắc chuyển việc ghi sounding sang worker
- [ ] Khóa chống hai `run()` đồng thời ở tầng ứng dụng (ngoài `max_active_runs=1`)
- [ ] Rủi ro đã biết: nếu NASA phát hành lại cùng ngày với tên tệp mới thì `raw_files` có hai tệp một ngày (`discover` đã chọn một tệp/ngày, nhưng tệp cũ vẫn nằm trong danh mục)

### Nghiệm thu và báo cáo (T18–T21)
- [ ] Thu số liệu: độ trễ thu nhận (định nghĩa lại vì NASA trễ ~2 tháng), tỷ lệ DAG thành công ≥ 95%/tháng, idempotent, scaling (nêu rõ giới hạn I/O), champion vs baseline, hiệu năng API
- [ ] Kiểm thử cô lập lỗi giữa hai stack (nền tảng ↔ GeoNode)
- [ ] `pg_dump` bằng cron + một lần diễn tập khôi phục; sao lưu bucket `products`, `models`

## Tài liệu
- [ ] Thêm mô tả bảng `processing_runs` vào `thiet_ke_chi_tiet_nen_tang_giam_sat_CO2.md` (hiện chỉ có trong `architecture.md`); xuất lại bản Word nếu cần nộp (tệp `.docx` đã bị xóa)
- [ ] Xác nhận với thầy hướng dẫn: CO2 App, nhiều nguồn vệ tinh, deep learning có bắt buộc không (xem `scope-mvp.md` mục 7)
- [ ] Khi port xong ERA5/trạm/ghép (hoặc quyết định bỏ): xóa `legacy/`, hai test `tests/processing/test_golden_*.py` và hai script `scripts/*_legacy_oco2.py`
