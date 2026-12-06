# Checklist công việc

> Cập nhật: 2026-12-06. Trạng thái: **Bước 0–3 xong**, tiếp theo là Bước 4 (viết lại M1/M4 thành package `co2`, prototype chỉ để tham chiếu).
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
- [x] Quy ước đường dẫn object (xem `architecture.md` mục 6) – `src/co2/storage/paths.py` (hàm thuần, 39 test khớp từng dòng mục 6). `version` luôn chuẩn hóa dạng `v11.3r` bằng `paths.normalize_version`; **cột `version` trong `raw_files` cũng lưu dạng này** (M1 phải gọi hàm này khi đăng ký)
- [x] Đọc/ghi Zarr, GeoParquet, COG (làm từng phần, mỗi định dạng một module `*_io.py`)
  - [x] 3.3a Zarr – `src/co2/storage/zarr_io.py` (`create_grid_store`, `write_grid_day`, `open_grid`, `store_exists`); tạo trước trục thời gian, ghi từng ngày theo `region`, chạy lại chỉ ghi đè đúng ngày; 17 test tích hợp. Hạn chế: trục thời gian cố định lúc tạo, chưa có hàm mở rộng; chưa đo ghi song song bằng Dask (làm ở Bước 4)
  - [x] 3.3b GeoParquet – `parquet_io.py` (`write_geoparquet`, `read_geoparquet`, `read_geoparquet_dir`); ghi cả tệp qua bộ nhớ rồi `put` (ghi đè nguyên tử, idempotent), bắt buộc có CRS; 8 test tích hợp
  - [x] 3.3c COG – `cog_io.py` (`write_cog`, `read_cog`); nhận/trả DataArray `(lat, lon)` cùng quy ước lưới Zarr, ô 512×512, DEFLATE, overview; 15 test tích hợp (kiểm tra là COG thật). Lưu ý máy Windows có PostgreSQL: `PROJ_LIB`/`GDAL_DATA` hệ thống làm rasterio lỗi, `cog_io` tự dùng dữ liệu đi kèm rasterio (xem session.md)
- [x] Alembic: bảng `raw_files`, `products` (đã **bỏ `xco2_soundings`**, sounding chỉ lưu GeoParquet) – model SQLAlchemy ở `src/co2/storage/models.py` (nguồn sự thật), `alembic.ini` + `migrations/` ở gốc repo, migration **sinh bằng autogenerate** (thêm tay `CREATE EXTENSION postgis`). Đổi schema: sửa `models.py` → `alembic revision --autogenerate -m "..."` → đọc lại tệp sinh ra → `alembic upgrade head`; `alembic check` báo model có lệch CSDL không. Test trong `tests/storage/test_migrations.py` chạy trên CSDL tạm (gồm test model khớp migration). Khác thiết kế gốc: `products` thêm `created_at` + khóa duy nhất `(product_type, time, model_name, model_version)`. **Người dùng tự sinh lại migration** sau khi bỏ bảng sounding (cần làm trước khi test migration qua)
- [x] Test idempotent ở tầng ứng dụng – `src/co2/storage/catalog.py` (`register_raw_file`: trùng khóa thì **giữ bản cũ**; `upsert_product`: trùng khóa thì **cập nhật** `object_key/resolution_deg/bbox/stats`, **giữ** `publish_status/geonode_id/created_at`); 15 test tích hợp trong `tests/storage/test_catalog.py` (gồm 8 luồng đồng thời cùng khóa). Migration `0001` đã sinh lại không còn `xco2_soundings`, đã áp dụng lên CSDL dev. **Bước 3 xong (125 test qua)**

### Bước 4 – Viết lại M1/M4 thành package `co2` (sau khi bước 3 ổn)

`m1-thu-nhận/` và `m4-xu-ly-song-song/` chỉ là **tham chiếu**, không sửa tại chỗ, không "chuyển" mà **viết lại** vào `src/co2/ingestion/` và `src/co2/processing/`. Phần tính toán thuần (QC, cắt AOI, gộp lưới) chép sang được; phần I/O viết lại trên `storage`. Đầu ra cũ của prototype (`m4.../data/processed`) dùng làm **chuẩn so sánh** (4.9). Phạm vi: **chỉ OCO-2** (ERA5, trạm, ghép để sau, xem cuối tệp).

Quyết định đã chốt (2026-12-06, chi tiết ở session.md):
- [x] Phiên bản OCO-2 là **11.3r** (đã sửa `architecture.md` và tài liệu thiết kế); dữ liệu cũ trên đĩa chỉ có 11.3r (121 tệp, ~7 GB)
- [x] Sounding Parquet **gộp theo tháng** (`paths.soundings_parquet`, `part-0`); **chỉ driver ghi**, worker trả DataFrame về driver (tránh nhiều worker đọc-sửa-ghi cùng một tệp tháng)
- [x] Dấu vết xử lý (`params_hash`) lưu ở **bảng mới `processing_runs`** (tạm vượt phạm vi `scope-mvp`: thiết kế gốc chỉ có `raw_files` và `products`)
- [x] M4 **tải RAW về thư mục tạm trên worker** rồi mới đọc; xử lý trực tiếp trên S3 để sau
- [x] Di chuyển dữ liệu cũ lên S3 **trước** khi viết phần thu nhận mới

Các mục (làm theo thứ tự):
- [x] **4.1 Khung package:** `src/co2/ingestion/`, `src/co2/processing/`, `tests/ingestion/`, `tests/processing/`; đưa AOI, tham số lưới, trục thời gian về **một chỗ dùng chung** (prototype lặp ở hai `config.py`, M4 còn import cấu hình M1); khai báo dependencies (extra `ingestion`, `processing`). Xong khi: `import co2.ingestion, co2.processing` chạy được. **Đã làm (2026-12-06):** cấu hình chung ở `src/co2/domain.py` (AOI, `GRID_RES_DEG`, `TIME_START/END`, `LITE_VARS`, mặc định OCO-2, `grid_shape`); `Params` (QC, `hash`) để ở `processing/` khi port 4.6; tệp test đặt tên không trùng nhau (tests/ chưa có `__init__.py`); `tests/test_domain.py`, `tests/test_package_layout.py` (import, hai module không import nhau, không import sớm thư viện nặng)
- [x] **4.2 Bổ sung `storage`** (xong 2026-12-06: `catalog.list_raw_files`, `raw_io.py`, `runs.py`, migration `457e14f6ac7d`; 175 test qua):
  - hàm liệt kê `raw_files` theo `source/product/version/khoảng ngày/status`
  - hàm upload/download tệp thô lên S3, so checksum
  - **bảng `processing_runs`** (model trong `models.py` → autogenerate → đọc lại tệp sinh ra → test migration). Cột dự kiến: `id`, `raw_file_id` (FK), `stage` (`grid`…), `params_hash`, `status` (OK/ERROR), `error`, số liệu (`n_total/n_aoi/n_qc/n_cells`), `elapsed_s`, `processed_at`. **Đã chốt: lưu lịch sử** (chỉ thêm dòng, mỗi lần xử lý một dòng, không ghi đè; không có khóa duy nhất theo `(raw_file_id, stage)`; thêm chỉ mục `(raw_file_id, stage, processed_at)`). "Trạng thái hiện tại" của một tệp = dòng mới nhất; "cần xử lý lại không" = chưa có dòng `OK` nào cùng `params_hash` (ERROR thì chạy lại). Đổi lại: bảng lớn dần theo số lần chạy lại
  - **Bỏ trạng thái `PROCESSED` khỏi `raw_files`** (đã chốt): sửa `RAW_FILE_STATUSES` trong `models.py` còn `REGISTERED`/`REJECTED` → autogenerate migration (CHECK `ck_raw_files_status` đổi) → đọc lại tệp sinh ra → test migration. Trạng thái xử lý chỉ nằm ở `processing_runs`
  - hàm ghi (upsert, `ON CONFLICT`) và hàm "tệp này cần xử lý lại không" (so `params_hash`)
- [x] **4.3 M1 – validator Lite + registrar:** validator (6 biến bắt buộc, checksum); `ingest_local_file`: validate → upload `raw/oco2/v11.3r/...` → `register_raw_file` (REJECTED ghi lý do, không chặn tệp khác). Port test từ prototype **Đã làm (2026-12-06):** `ingestion/validator.py` (`validate_lite`), `ingestion/registrar.py` (`ingest_local_file`), thêm `catalog.get_raw_file`/`replace_rejected_raw_file`; 215 test qua; thử validator trên cả 121 tệp thật: đều hợp lệ. Prototype không có test cho tệp Lite (chỉ ERA5/trạm) nên không có gì để port, test viết mới
- [x] **4.4 Di chuyển dữ liệu cũ:** script một lần đẩy `m1-thu-nhận/data/raw/oco2/11.3r` (121 tệp) lên S3 và đăng ký `raw_files`, **dùng lại đúng hàm ở 4.3** để dữ liệu cũ và mới đăng ký giống hệt nhau. Xong khi: đủ 121 dòng, checksum S3 khớp, chạy lại không sinh dòng trùng **Đã làm (2026-12-06, người dùng tự chạy):** `scripts/migrate_legacy_oco2.py` + `scripts/verify_legacy_oco2.py`; kiểm tra lại: 121 dòng REGISTERED `v11.3r` (21 dòng `footprint` NULL), 0 tệp lệch checksum/kích thước giữa S3 và DB
- [x] **4.5 M1 – thu nhận mới:** connector Earthdata (giao diện `search/download/validate`), downloader (retry 3 lần giãn cách tăng dần, resume), thu nhận tăng dần theo watermark (`max(time_end)` trong `raw_files`) + backfill, CLI `python -m co2.ingestion ...` thay `try_m1.py`. Sai xác thực thì dừng, không retry. **Đã làm (2026-12-06):** `ingestion/{base,errors,downloader,pipeline,__main__}.py` + `connectors/earthdata.py`; `run_ingest()` là điểm vào cho DAG, CLI chỉ là vỏ. Chốt theo khuyến nghị: resume ở **mức tệp** (earthaccess đã ghi tệp tạm rồi đổi tên); retry = 1 lần đầu + 3 lần thử lại (1s, 4s, 16s); incremental = `[max(time_end) − 7 ngày, hôm nay]`, bỏ tệp đã có trong `raw_files` trước khi tải (nên chồng lấp không tốn tải, bắt được tệp NASA đăng muộn); danh mục rỗng mà không có `--start` → lỗi (mã 3); REJECTED bị bỏ qua trừ khi `--retry-rejected`; watermark lấy bằng `max` trong Python (chưa thêm hàm vào `storage`). Mã thoát CLI: 0 ổn, 1 có tệp REJECTED/lỗi, 2 xác thực, 3 thiếu watermark. Kiểm chứng thật: dry-run với NASA, backfill 09-11→09-13 (3 tệp, 124 dòng REGISTERED, kích thước S3 khớp), chạy lại → 0 tải, token sai → thoát mã 2 sau 7s không retry. **Phát hiện khi thử thật:** `earthaccess.login` chấp nhận token sai, lỗi chỉ lộ ở `search_data` dưới dạng `RuntimeError('{"errors":["Token does not exist"]}')` → đã phân loại thành lỗi xác thực. `try_m1.py` **giữ lại** (còn nhánh trạm/ERA5), dọn ở 4.10. 113 test ingestion qua. Đã kiểm UMM thật của GES DISC: **không có checksum**, `Size` tính **MiB** và `round(Size·2²⁰)` khớp từng byte với 3 tệp đã tải → dùng làm kiểm tra tải cụt (sai kích thước = lỗi tạm, tải lại); `temporal` cộng thêm 1 ngày ở ngày cuối (backfill 11→13 trả đủ 3/3 ngày)
- [x] **4.6 M4 – tính toán thuần:** port `qc`, `subset`, `gridding` sang `processing/` (không I/O), port test, thêm ca biên. Xong khi: kết quả khớp số liệu cũ **Đã làm (2026-12-06):** `processing/{params,qc,subset,gridding}.py` (hàm thuần, `Params` + `hash` cùng công thức prototype nên `fd304b3a647e` khớp băm trong log cũ); 33 test (`test_core.py`: port + ca biên như NaN/inf, biên khoảng QC, điểm ngoài AOI không bị dồn vào ô biên, ô biên thuộc ô trên, thứ tự dòng, đối chiếu `groupby` của pandas, `aggregate` với ngày/ô rỗng; `test_golden_pure.py`). **Khớp tuyệt đối** (`array_equal`, không dung sai) với Zarr cũ trên 62/62 ngày prototype đã xử lý. **Phát hiện:** lần đầu lệch 1 sounding ngày 2026-01-20 (float32(18.4)=18.39999962 sát biên ô): prototype tính chỉ số ô bằng float32 → ô 134, ép float64 → ô 133; giữ độ chính xác đầu vào (không ép float64) cho khớp số liệu cũ, đã ghi trong docstring `grid_day`. Khác prototype có chủ đích: `grid_day` bỏ qua điểm NaN/ngoài AOI thay vì dồn vào ô biên (kết quả y hệt khi đầu vào đã cắt AOI). Prototype chỉ xử lý 62 ngày OCO-2 (tháng 1 và 7–9/2026), không phải cả 121 tệp
- [x] **4.7 M4 – Reader/Writer:** `discover` truy vấn `raw_files` (thay quét thư mục + manifest); Reader tải RAW về **thư mục tạm riêng mỗi task** (tên duy nhất), so checksum, xóa trong `finally`; ghi Zarr qua `zarr_io` (chunk 256×256), Parquet theo tháng qua `parquet_io` (chạy lại một ngày: đọc tệp tháng, thay hàng của ngày, ghi lại) **Đã làm (2026-12-06):** `processing/{discover,reader,writer}.py`. `discover` lọc theo **ngày trong tên tệp** (đưa `oco2_day_from_name` về `domain.py`, `ingestion` import lại), bỏ REJECTED, mỗi ngày một tệp (tên lớn nhất khi NASA phát hành lại, kèm cảnh báo). `read_raw`: `mkdtemp` riêng mỗi lần gọi, `download_file` so checksum, `read_lite` (h5py, lat/lon luôn float32), `rmtree` trong `finally`. `writer`: `init_grid_store` (qua `zarr_io.create_grid_store`, chunk 256×256), `write_grid_day`, `write_soundings_day` đọc-sửa-ghi tệp **tháng** `part-0`; thêm `Layout(prefix)` để test/benchmark ghi vào `processed/_test_xxx/` thay vì dữ liệu thật. **Quyết định:** sounding thêm cột `file_day` (ngày của *tệp*, dạng chuỗi ISO) để thay đúng phần của một ngày và đặt đúng tháng, vì tệp ngày D có thể chứa sounding 23:59:59 ngày D-1 (lọc theo `time` sẽ để sót/nhân đôi khi chạy lại); thêm cột `params_hash`, `source`, `version` cho truy vết; ngày rỗng xóa phần của ngày đó, tháng hết dòng thì xóa tệp. 33 test mới (66 test processing qua, trên Postgres tạm + S3 thật)
- [ ] **4.8 M4 – điều phối + Dask:** `run()` không phụ thuộc Airflow (để `dag_process_xco2` chỉ gọi hàm này), một tệp một task, cách ly lỗi, driver là nơi **duy nhất** ghi Zarr/Parquet/`processing_runs`; cluster Dask. Xong khi: chạy lại cùng tham số thì bỏ qua đúng, đổi tham số thì xử lý lại
- [ ] **4.9 Kiểm chứng:** golden test (cùng khoảng ngày, so `n_obs`/`xco2_mean` với đầu ra prototype); idempotent ở tầng ứng dụng; chạy lại `bench_scaling` (1/2/4/8 worker), tách thời gian tải và thời gian tính
- [ ] **4.10 Dọn dẹp:** xóa hoặc chuyển prototype vào `legacy/`; cập nhật `architecture.md` mục 7, `session.md`; thêm `README.md`

Quy ước chống ghi đè đồng thời (rút từ phiên 2026-12-06): đọc thì không xung đột; xung đột chỉ xảy ra khi **ghi**, và chủ yếu giữa hai *lần chạy* chứ không giữa các worker. Vì vậy: driver là nơi ghi duy nhất; thư mục tạm mỗi task khác nhau; DAG xử lý đặt `max_active_runs=1`; Zarr tạo bằng `mode="w-"` (đã có ở `zarr_io`).

### Tài liệu
- [x] `architecture.md` mục 7: viết lại theo hiện trạng thư mục AirFlow và layout đích
- [x] Sửa link/chữ hoa thường tới `Thiet_ke_...md`
- [ ] `scope-mvp.md` mục 7: đánh dấu xong việc "chốt cấu trúc mã nguồn" khi tên package được xác nhận
- [ ] Xử lý `Thiet_ke_...md` đang có thay đổi chưa commit và `.docx` đã xóa (xuất lại bản Word nếu cần nộp)
- [ ] Thêm `README.md` ở gốc repo cho người mới

## Việc để sau M3
- [ ] Port từ prototype các phần chưa làm ở Bước 4: ERA5 (connector + `aux_regrid`), lệnh nhập trạm một lần, `collocation` (M4.7); xử lý RAW trực tiếp trên S3 không tải tạm
- [ ] M5 baseline: IDW/Kriging → độ bất định → COG (mốc MVP T9–T10)
- [ ] Bọc DAG Airflow: `dag_ingest_oco2`, `dag_process_xco2`, `dag_extract_co2`, `dag_publish_geonode`
- [ ] ERA5 + XGBoost/RF, MLflow, `dag_train_model`
- [ ] M6 API tối thiểu, M7 publish GeoNode
- [ ] Thông tin dữ liệu trạm (khoảng thời gian, số trạm, độ phủ so với OCO-2) để quyết định nhập hay bỏ
