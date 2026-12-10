# Kiến trúc nền tảng giám sát CO2

> Bản tóm tắt kiến trúc để đọc đầu mỗi phiên làm việc. Nguồn đầy đủ: [Thiet_ke_chi_tiet_nen_tang_giam_sat_CO2.md](Thiet_ke_chi_tiet_nen_tang_giam_sat_CO2.md) (v1.0, 01/12/2026).
>
> **Phạm vi thực hiện là bản rút gọn, xem [scope-mvp.md](scope-mvp.md).** Khi tài liệu thiết kế chi tiết và `scope-mvp.md` khác nhau, lấy `scope-mvp.md`. Các mục đánh dấu **[HOÃN]** trong tài liệu này là thành phần có trong thiết kế nhưng **chưa làm**, không tự ý triển khai.
>
> **Tiến độ (2026-12-08):** thêm **trạm quan trắc (U4.1: `/stations*`, `/admin/stations`, màn Trạm đã bật)** và **xuất sounding CSV/GeoJSON (U2.6: `/admin/export`)**; mốc demo 1–3 đã nghiệm thu trên stack thật (kho hiện 238 tệp OCO-2 xử lý xong, lưới ngày 168 ngày, lưới tháng 8 tháng). **Tiến độ trước đó (2026-12-07):** xong M3, M1, M4 (CLI) và hai DAG `dag_ingest_sources` (tên cũ `dag_ingest_oco2`), `dag_process_xco2` (Airflow + Dask service). M6 có `/health`, 5 endpoint sounding cho Explorer, **3 endpoint lưới ngày/tháng (U-3, code xong 2026-12-07, chưa nghiệm thu trên dữ liệu thật)** và **đăng nhập riêng một vai trò + JWT (U2a, xong 2026-12-07)**; giao diện `web/` (Explorer, trang login, quản lý người dùng) chạy trên API này, có image Docker `api` và `web`. Mốc demo 1 chưa chụp ảnh nghiệm thu. Chưa có: M5, M7. Thứ tự đến MVP: M5 baseline IDW → COG → publish GeoNode. Hướng dẫn vận hành pipeline: [huong_dan_van_hanh_pipeline.md](huong_dan_van_hanh_pipeline.md). Kế hoạch chi tiết: [task_checklist.md](task_checklist.md); lý do các quyết định: [session.md](session.md).

## 1. Mục tiêu

Nền tảng xử lý dữ liệu lớn **độc lập** để giám sát thường xuyên nồng độ CO2 (XCO2, ppm) trên lãnh thổ Việt Nam (AOI mặc định = Việt Nam + vùng đệm):

- Thu nhận XCO2 vệ tinh **OCO-2, GOSAT-2 (NIES), ACOS GOSAT, OCO-3** và dữ liệu phụ trợ **ERA5** (2026-12-10: có đủ chuỗi connector → RAW → M4 → Zarr); dữ liệu trạm chỉ là tập có sẵn, nhập một lần (xem mục "Dữ liệu trạm").
- Xử lý song song → lưới đều → nội suy / ML (deep learning **[HOÃN]**) để sinh **bản đồ XCO2 liên tục + bản đồ độ bất định**.
- Phục vụ qua API tối thiểu và publish sang **GeoNode** (chỉ ở tầng trình diễn). CO2 App **[HOÃN]**.

**Ngoài phạm vi:** sửa mã GeoNode; mô hình phát thải / vận chuyển khí quyển; thời gian thực theo phút.

### Phạm vi triển khai hiện tại (tóm tắt `scope-mvp.md`)

| Làm | Hoãn / cắt |
| --- | --- |
| M1 (OCO-2, GOSAT-2, ACOS, OCO-3, ERA5), M2 (4 DAG + `dag_train_model`), M3 (Postgres + PostGIS, S3), M4 (Dask), M5 (IDW/Kriging, XGBoost/RF, độ bất định, MLflow), M6 tối thiểu, M7 | M8 CO2 App, TimescaleDB, deep learning + GPU, JWT/Redis/rate limit, Prometheus/Grafana/Loki, DAG trạm hằng giờ, `dag_maintenance` |

Kết quả cuối cần đạt: bản đồ XCO2 + độ bất định tự động từ dữ liệu NASA, hiển thị trên GeoNode, và số liệu định lượng (champion thắng baseline, scaling, idempotent, độ trễ, cô lập lỗi, khôi phục CSDL).

## 2. Nguyên tắc thiết kế (phải giữ khi viết code)

1. **Tách trách nhiệm** – nền tảng và GeoNode là hai hệ thống độc lập; điểm tích hợp duy nhất là M7 → REST API GeoNode.
2. **Điều phối tập trung, tính toán phân tán** – Airflow chỉ lập lịch; việc nặng chạy trên Dask.
3. **DAG mỏng** – logic nghiệp vụ nằm trong package, tệp DAG chỉ gọi hàm (để test không cần Airflow).
4. **Dữ liệu gốc bất biến** – RAW không ghi đè, có thể xử lý lại.
5. **Idempotent** – chạy lại cùng tham số không sinh bản ghi trùng (khóa `source, product, version, file_name`).
6. **Truy vết** – mọi sản phẩm ghi nguồn, phiên bản dữ liệu, tham số, `model_name`/`model_version`.
7. **Chuẩn mở** – chỉ giao tiếp object storage qua **S3 API** (không dùng tính năng riêng MinIO), REST, OGC, COG.
8. **Mở rộng ngang** – thêm worker, không đổi kiến trúc.

## 3. Các module

| Mã | Module | Vai trò | Công nghệ | Trạng thái |
| --- | --- | --- | --- | --- |
| M1 | Thu nhận | Tìm, tải, kiểm tra, ghi dữ liệu thô vào RAW, đăng ký `raw_files` | Python, earthaccess | **Xong** (chỉ OCO-2; CLI) |
| M2 | Điều phối | Lập lịch, phụ thuộc (Asset), retry, cảnh báo | Airflow 3.3.2 (`apache/airflow:3.3.2-python3.12`) | Làm – **đã cài (Compose), 2 DAG (ingest, process) xong**; cảnh báo lỗi hoãn |
| M3 | Lưu trữ | Object storage + CSDL, lớp truy cập chung | PostgreSQL/PostGIS, S3 = SeaweedFS (TimescaleDB **[HOÃN]**) | **Xong** |
| M4 | Xử lý song song | QC, cắt AOI, gộp lưới (ngày, tháng) | Dask, h5py, Xarray/Zarr, DuckDB | **Xong** (CLI); ERA5 và ghép trạm chưa port |
| M5 | Chiết xuất CO2 | Huấn luyện, suy luận, sinh bản đồ + độ bất định | sklearn, XGBoost, MLflow (PyTorch **[HOÃN]**) | Làm – **baseline IDW tháng xong** (`src/co2/ml/`, 2026-12-10); chưa có Kriging, ML, MLflow, DAG |
| M6 | API | Dữ liệu, tile, quản trị – cửa ngõ duy nhất ra ngoài | FastAPI, TiTiler | Làm (đường găng, xem task_checklist: mục U đã xong và chuyển sang task_checklist_archive, phần còn lại ở U-4) – **đã có khung, `/health`, 5 endpoint sounding** |
| M7 | GeoNode Publisher | Publish sản phẩm được chọn sang GeoNode | GeoNode REST API v2 | Làm – chưa bắt đầu |
| M8 | CO2 App | Web (`web/`): Explorer sounding, admin, sau này lưới và pipeline | React 19, Vite, MapLibre, deck.gl, ECharts | **Đang làm** (lấy từ `legacy/co2_frontend`; Explorer chạy trên API mới, xem mục M8) |
| X | Xuyên suốt | Giám sát, bảo mật, sao lưu, CI/CD | Docker, `pg_dump` (Prometheus/Grafana **[HOÃN]**) | Rút gọn; **sao lưu đã có** (`co2.backup`, mục 5) |

### M1 – Thu nhận
- Thành phần: M1.1 Source Connector (plugin cùng giao diện `search()/download()/validate()`), M1.2 Downloader (retry, kiểm kích thước, resume ở mức tệp), M1.3 Validator (biến bắt buộc: `xco2, xco2_uncertainty, xco2_quality_flag, latitude, longitude, time`; checksum SHA-256 tính khi thu nhận, nguồn NASA không cung cấp checksum nên so kích thước), M1.4 Station Normalizer (chuẩn hóa mã/đơn vị, UTC, khử trùng – dùng cho lệnh nhập trạm một lần; **xong**, `co2.stations`), M1.5 Raw Writer & Registrar (tải lên S3 rồi mới đăng ký).
- Thu nhận **tăng dần**: mặc định tìm từ `max(time_end) − 7 ngày` của `raw_files`, bỏ tệp đã có trước khi tải; cùng đường đó dùng cho backfill (`--start/--end`). Điểm vào cho DAG: `run_ingest(source=...)`. **Bảng nguồn `domain.SOURCES` (`SourceSpec`) là nguồn sự thật** (tên tệp → ngày/phiên bản, đường dẫn RAW, validator, reader, pool): `oco2`/`acos`/`oco3` qua `EarthdataConnector` (Earthdata, cùng tài khoản), `gosat2` qua `Gosat2SftpConnector` (NIES SFTP, `GOSAT2_USER/PASSWORD`; phiên bản ingest mặc định `0230`), `era5` qua `CdsEra5Connector` (Copernicus CDS, `CDSAPI_KEY`; mỗi ngày một tệp `era5_sl_YYYYMMDD.nc`, gom yêu cầu theo tháng bằng hook `prefetch`; trễ ~6 ngày; version `v1`). Watermark tăng dần tính riêng theo `(source, product, version)`. Thêm nguồn mới = thêm một `SourceSpec` + connector (nếu transport mới).
- Phiên bản sản phẩm (OCO-2 Lite **v11.3r**, luôn chuẩn hóa dạng `v…` qua `paths.normalize_version`) là một phần của khóa và đường dẫn.
- Lỗi: mạng/5xx → retry 3 lần giãn cách tăng dần (1s/4s/16s); tệp hỏng → `REJECTED` + lý do (không tải lên RAW), không chặn tệp khác; sai xác thực → dừng cả lượt, không retry.
- Thêm nguồn mới = thêm một connector, không sửa module sau.

### Dữ liệu trạm (nhập một lần, lưu lai, hai bước)
Nguồn: **đúng 10 tệp CSV số đo + 1 tệp danh mục** trong `stations/` (tập cố định, đến 31/03/2026, **không có nguồn kết nối**) → nhập một lần, không DAG/Asset/watermark. Hai bước độc lập, chạy bằng CLI `python -m co2.stations`:
- **`ingest --src stations`:** CSV → `raw/stations/<batch>/<tên đã làm sạch>` (bất biến) + đăng ký `raw_files` (`source='station'`, `product='measurements'|'catalog'`, phân loại theo tiêu đề cột). Đổi nội dung cùng tên tệp là lỗi, không ghi đè.
- **`process`:** RAW → Parquet số đo `processed/stations/measurements/station_id=<mã>/part-0.parquet` (dạng dọc `time, station_id, parameter, value_raw, value, unit, qc_flag`; ghi đè nguyên tệp nên idempotent) + bảng Postgres `stations` (danh mục) + `processing_runs` (`stage='station'`, `params_hash` của `StationParams`). Đổi quy tắc/tham số → băm đổi → chạy lại từ RAW; `--force` khi đổi code. Lỗi một tệp không chặn tệp khác. **Mỗi trạm có đúng một tệp RAW sở hữu** (metadata Parquet `co2_raw_file_id`): tệp RAW khác cùng mã trạm bị `ERROR` thay vì ghi đè (xóa thư mục `station_id=<mã>` để chuyển quyền). **Danh mục có băm riêng và không chịu `--force`** (nạp lại sẽ ghi đè chỉnh sửa tay trên UI); đổi `parse_catalog` thì tăng `CATALOG_RULES_VERSION`. Cảnh báo (dòng sai giờ, cột lạ) hiện ở kết quả; mọi dòng sai giờ → `ERROR`.
- **Quy tắc chuẩn hóa** (`co2.stations.params.StationParams`): giờ địa phương `Asia/Ho_Chi_Minh` → UTC; **đơn vị CO tự nhận theo từng ngày địa phương** (trung vị trong (0, 20) coi là mg/m³, nhân 1000 thành µg/m³, vì CO trộn đơn vị trong cùng tệp); `qc_flag` 0/1/2 theo khoảng hợp lệ/tuyệt đối (+ luật lỗi áp suất cho nhóm khí tượng; CO sau quy đổi < 200 µg/m³ → 1, bắt các ngày có trung vị sát ngưỡng đơn vị); khử trùng `(time, parameter)` giữ dòng cuối; cột lạ (ví dụ "Wind Spd (sai)") bị bỏ và được báo. `has_measurements` của `stations` được đặt theo thư mục Parquet đang có.
- **Chưa được nhà cung cấp xác nhận:** đơn vị và múi giờ (suy từ dữ liệu: bức xạ cho thấy `getTime` là UTC+7). Nếu sai: đổi `StationParams` rồi `process` lại.
- **Số liệu thực (2026-12-07):** 817 673 dòng số đo, 10 trạm, 2024-12-31 18:00Z → 2026-03-31 16:00Z; `stations` 121 dòng (120 có tọa độ hợp lệ, 1 `coord_status='missing'`), 10 dòng `has_measurements`. CO của `QN_TNMT_KHICLN` sau chuẩn hóa: trung vị 3 482 (01/2025), 1 061 (06/2025) µg/m³ – cùng bậc độ lớn.
- **Việc hoãn:** DAG trạm, ghép sounding ↔ trạm (M4.7). (Endpoint `/stations` đã có từ U4.1.) **Champion không được phụ thuộc đặc trưng trạm** chừng nào dữ liệu còn dừng ở 31/03/2026. Không dùng làm nhãn kiểm định XCO2. Chi tiết: `scope-mvp.md` mục 4.

### M2 – Điều phối (Airflow)
DAG nối nhau bằng **Asset** (`raw_xco2` cho nguồn vệ tinh, `raw_aux` cho ERA5, `processed_grid`, `product_xco2`):

| DAG | Kích hoạt | Các bước | Đầu ra | Trạng thái |
| --- | --- | --- | --- | --- |
| dag_ingest_sources (trước đây `dag_ingest_oco2`) | Hằng ngày (mặc định `source=oco2`); nguồn khác chạy tay với tham số `source` | một trong ba task `ingest_nasa` (pool `nasa_earthdata`: oco2/acos/oco3), `ingest_gosat2` (pool `nies_gosat2`), `ingest_era5` (pool `cds_era5`), task không khớp `source` thì skip → `announce_new_raw` / `announce_new_aux` | raw_xco2 (nguồn vệ tinh) hoặc raw_aux (ERA5), chỉ khi có tệp mới | **Xong** |
| dag_process_xco2 | Asset raw_xco2 hoặc raw_aux (tham số `source`: `all` mặc định, một nguồn, hoặc `era5`) | `process_daily` (`processing.run()` trên Dask) → `aggregate_monthly` (`run_monthly()` cho tháng bị ảnh hưởng) → `announce_new_grid`; song song `check_errors` | processed_grid (chỉ khi có lưới mới) | **Xong** |
| dag_extract_co2 | Asset processed_grid | build_features → inference → postprocess → register | product_xco2 | Làm |
| dag_publish_geonode | Asset product_xco2 | select → upload → wait → metadata → permissions | tài nguyên GeoNode | Làm |
| dag_train_model | Thủ công / hằng tháng | build_dataset → train → evaluate → register → promote | model mới | Làm (giai đoạn AI) |
| ~~dag_ingest_gosat~~ | — | đã gộp vào `dag_ingest_sources` (tham số `source=gosat2|acos`) | raw_xco2 | **Xong (gộp)** |
| dag_ingest_station | Hằng giờ | fetch → normalize → upsert | raw_station | **[HOÃN]** (thay bằng lệnh nhập một lần) |
| ~~dag_ingest_aux~~ | — | đã gộp vào `dag_ingest_sources` (`source=era5`, phát `raw_aux`) | raw_aux | **Xong (gộp)** |
| dag_process_station | Hằng ngày | kiểm định, tổng hợp, ghép sounding | processed_station | **[HOÃN]** |
| dag_maintenance | Hằng tuần | dọn tmp, nén, kiểm tra toàn vẹn | báo cáo | **[HOÃN]** (dùng lifecycle bucket) |

- `retries=3`, backoff tăng dần; dùng **pool** giới hạn kết nối NASA và job gửi Dask; callback lỗi → email/Telegram **[HOÃN]**, tạm dựa vào log và Airflow UI. Lỗi xác thực NASA → fail ngay, không retry.
- **Dask là dịch vụ trong Compose** (`dask-scheduler` + `dask-worker`); task Airflow kết nối bằng `Client(address)` (địa chỉ qua biến môi trường). Image Airflow và image worker phải cùng Python và cùng phiên bản dask/distributed.
- **`dag_process_xco2` đặt `max_active_runs=1`:** chưa có khóa chống hai `run()` ghi đồng thời (Zarr/Parquet/`processing_runs`); lưới tháng không tự cập nhật nên DAG phải gọi `run_monthly()` cho các tháng bị ảnh hưởng.
- Khi không có tệp mới (NASA đăng trễ), run phải kết thúc thành công; Asset **chỉ phát khi có dữ liệu mới** (task `announce_*` bị skip thì không phát).
- **Phân loại lỗi** (logic ở `co2.orchestration`, tệp DAG đổi sang ngữ nghĩa Airflow): `FatalError` (xác thực NASA, thiếu watermark, sai tham số, `force` không kèm `start`) → `AirflowFailException`, không retry; tệp thu nhận lỗi tạm thời → `IngestIncomplete` → retry (chỉ tải phần thiếu); tệp `REJECTED` chỉ cảnh báo; lỗi từng tệp ở M4 **không** làm `process_daily` fail mà do `check_errors` làm run failed, phần xử lý được vẫn gộp tháng và phát Asset.
- `dag_process_xco2` mặc định xử lý **mọi tệp RAW chưa xử lý** (theo `processing_runs`), không theo cửa sổ ngày của sự kiện: tự thử lại tệp lỗi cũ, không phụ thuộc DAG nào phát sự kiện. Pool `nasa_earthdata` và `dask_jobs` (1 slot, tạo trong `deploy/airflow/init.sh`). Cả hai DAG tạo ra ở trạng thái paused.
- LocalExecutor. Metadata DB riêng (`airflow`, tạo khi cài Airflow).

### M3 – Lưu trữ
**Ba vùng dữ liệu:**

| Vùng | Nội dung | Định dạng | Nơi lưu |
| --- | --- | --- | --- |
| RAW | Tệp gốc vệ tinh, tệp trạm gốc | NetCDF4/HDF5/CSV | bucket `raw` |
| PROCESSED | Sounding đã lọc, lưới đều, phụ trợ cùng lưới, bảng ghép, trạm đã chuẩn hóa | Zarr, GeoParquet | bucket `processed` (không có bảng Postgres cho sounding) |
| PRODUCTS | Bản đồ XCO2 + độ bất định, danh mục | COG | bucket `products`; `products` |

**Bucket:** `raw` (không ghi đè), `processed` (tái tạo từ raw), `products` (sao lưu), `models` (artifact MLflow), `tmp` (xóa sau 7 ngày bằng lifecycle).

**PostgreSQL** một máy chủ, ba CSDL: `co2` (nghiệp vụ, schema `public`), `airflow`, `mlflow`.

| Bảng | Ý chính | Trạng thái |
| --- | --- | --- |
| `raw_files` | `id, source, product, version, file_name, object_key, time_start/end, footprint(Polygon 4326, có thể NULL), size_bytes, checksum (SHA-256), status(REGISTERED/REJECTED), reject_reason, ingested_at`. Khóa duy nhất `(source, product, version, file_name)`; `footprint` là hình bao các sounding **trong AOI** (tệp Lite là toàn cầu), NULL nếu tệp không có sounding nào trong AOI | Xong |
| `processing_runs` | **Thêm ngoài thiết kế gốc.** Lịch sử xử lý, chỉ thêm dòng: `id, raw_file_id (FK), stage (grid…), params_hash, status(OK/ERROR), error, n_total/n_aoi/n_qc/n_cells, elapsed_s, processed_at`. Dùng để quyết định tệp nào cần xử lý lại (chưa có dòng `OK` cùng `params_hash`). Trạng thái xử lý **không** nằm ở `raw_files.status`. Băm chỉ phủ tham số, không phủ thay đổi code (dùng `--force`) | Xong |
| `xco2_soundings` | Thiết kế gốc: `time, geom, xco2, xco2_uncertainty, quality_flag, source, version`. Sounding đã lọc chỉ lưu ở GeoParquet `processed/soundings/`; truy vấn bằng DuckDB/geopandas | **[HOÃN]** – bỏ khỏi MVP |
| `products` | `product_type(xco2_daily/monthly/unc_daily…), time, resolution_deg, model_name/version, object_key, bbox, stats(jsonb), geonode_id, publish_status(NOT_SELECTED/PENDING/PUBLISHED/FAILED), created_at`. Khóa duy nhất `(product_type, time, model_name, model_version)`; `model_name/version` NOT NULL | Bảng xong; chưa có dữ liệu |
| `stations` | **Danh mục trạm** (mô hình lai, FE sửa được sau này): PK `station_code`, `name, province, station_type, address, latitude, longitude, geom(Point 4326), coord_status(ok/missing/out_of_bounds), active, status_raw, has_measurements, updated_at`. Nạp bằng `co2.stations process` (upsert, giữ `has_measurements`) | Xong |
| `users` | **Thêm ngoài thiết kế gốc (U2a).** Tài khoản đăng nhập: `id, username` (luôn chữ thường, CHECK + UNIQUE nên duy nhất không phân biệt hoa thường), `password_hash` (argon2id), `is_active, created_at, last_login_at`. **Không có cột vai trò** (đăng nhập được là toàn quyền). Migration `b7c41e9a3d58` | Xong |
| `measurements` | Thiết kế gốc: `station_id`, `parameter`, `value`, `unit`, `qc_flag`… | **[HOÃN]** – số đo trạm nằm ở Parquet (không cần bảng) |

TimescaleDB (hypertable, nén, continuous aggregate) **[HOÃN]**: dữ liệu nhỏ, Postgres thường là đủ.

**Package `storage`** là điểm truy cập duy nhất tới object storage + CSDL (kết nối, quy ước đường dẫn, đọc/ghi Zarr/GeoParquet/COG). Schema do model SQLAlchemy (`models.py`) quy định, đổi bằng Alembic autogenerate (đọc lại tệp sinh ra).

**Ngữ nghĩa idempotent:** `raw_files` trùng khóa → giữ bản cũ (RAW bất biến; chỉ dòng `REJECTED` được thay khi tải lại bản đúng); `products` trùng khóa → cập nhật cột do pipeline sinh nhưng **giữ** `publish_status/geonode_id`. Chống trùng nhờ ràng buộc duy nhất của CSDL, nên an toàn khi nhiều tiến trình ghi đồng thời. Tệp RAW lưu kèm SHA-256 trong user metadata của object S3; `upload_file` không ghi đè tệp khác nội dung.

### M4 – Xử lý song song
- M4.1 Dask cluster, M4.2 Reader (**tải RAW về thư mục tạm riêng mỗi task trên worker**, so checksum, đọc bằng h5py, xóa tạm trong `finally`; chưa đọc trực tiếp trên S3), M4.3 QC Filter (giữ `xco2_quality_flag = 0`, loại ngoài khoảng 300–550 ppm, giữ độ bất định), M4.4 Spatial Subsetter (AOI), M4.5 Gridder (**ngày** và **tháng**: `xco2_mean`, `xco2_std`, `n_obs`, `xco2_unc_mean`; chưa có lưới tuần), M4.6 Aux Regridder (**ERA5 xong**: `co2.processing.auxiliary`, nội suy song tuyến 0,25°→0,1°, biến `<v>_mean`, `<v>_op` (giờ qua 06 UTC), `tp_sum` ghi `processed/grid/aux_daily_0p1deg.zarr`, idempotent theo `processing_runs` công đoạn `aux` + `AuxParams().hash()`; NDVI/kiểm kê chưa có), M4.7 Collocator (sounding ↔ trạm gần nhất bán kính R km, ±T giờ; chỉ khi có dữ liệu trạm; **chưa port**), M4.8 Writer. M4.7 còn ở `legacy/`.
- Điểm vào cho DAG: `processing.run(start, end, params, client=None|Client)`; `client=None` chạy tuần tự, có `Client` thì song song. `discover` lấy tệp từ `raw_files` theo **ngày trong tên tệp** (mỗi ngày một tệp), `run()` bỏ tệp đã xử lý với cùng `params_hash` (trừ khi `force`).
- Lưới mặc định **0,1°** (cấu hình được; AOI 100–118°E, 5–25°N → 200×180 ô). Zarr chunk: time = 1 ngày, lat/lon = 256×256. Gridder tính chỉ số ô theo độ chính xác float32 của lat/lon đầu vào (khớp số liệu prototype).
- Vector hóa (Xarray/Dask), tránh vòng lặp Python trên sounding. Dask = tính toán mảng; DuckDB = truy vấn phân tích GeoParquet (không thay Dask).
- **Worker chỉ tính, không ghi; driver là nơi duy nhất ghi** Zarr, Parquet, `processing_runs`. Lỗi một tệp (kể cả worker chết) thành dòng `ERROR`, lượt chạy tiếp tục, lần sau tự thử lại đúng tệp đó. **Ngoại lệ:** tệp RAW có trong `raw_files` nhưng đã mất khỏi S3 (`storage.RawObjectMissing`) **không phải lỗi**: chỉ cảnh báo (`RunSummary.missing`, log task `check_errors`), **không ghi `processing_runs`** và không làm run failed; mỗi lần chạy sau lại cảnh báo cho đến khi tải lại RAW hoặc dọn dòng `raw_files`.
- Ghi Zarr theo `region` của ngày (trục thời gian tạo trước, 2014-09 → 2030-12, chưa có hàm mở rộng) → chạy lại chỉ ghi đè đúng ngày. Sounding đã lọc ghi **mỗi ngày một tệp** Parquet, kèm cột `file_day`, `params_hash`, `source`, `version`; ngày rỗng thì xóa tệp cũ của ngày đó. Zarr `attrs` chỉ ghi lưới và nguồn lúc tạo; tham số xử lý theo ngày nằm ở `processing_runs.params_hash`.
- **Lưới tháng** `xco2_monthly_0p1deg.zarr` (`time` = ngày đầu tháng, một chunk mỗi tháng; thêm biến `n_days`) được **tổng hợp từ lưới ngày**, không đọc lại RAW: `python -m co2.processing.monthly --start --end` / `monthly.run_monthly()`. Chạy tách khỏi `pipeline.run()` và không ghi `processing_runs`, nên không tự cập nhật khi lưới ngày đổi (cần gọi lại). Zarr bỏ qua chunk rỗng, nên "ngày đã xử lý nhưng không có dữ liệu" chỉ phân biệt được qua `processing_runs`.
- Dask giữ để đo scaling (1/2/4/8 worker). **Kết quả đo (AOI Việt Nam, 31 tệp):** pipeline bị giới hạn bởi tải RAW từ S3 chứ không phải tính toán (tính 0,1 s so với tải ~23 s); 1→2 worker 1,35×, 4 và 8 worker không cải thiện do tranh băng thông một nút SeaweedFS. Số liệu: [bench_m4_scaling/bench_vn.csv](bench_m4_scaling/bench_vn.csv).
- Lưới sau M4 **vẫn thưa** (quỹ đạo, mây) – đây là bài toán của M5.

### M5 – Chiết xuất CO2
- M5.1 Feature Builder, M5.2 Model Zoo (IDW, Kriging → RF/XGBoost/LightGBM; cùng giao diện `fit()/predict()`; U-Net, ConvLSTM **[HOÃN]**), M5.3 Trainer (chia theo khối không gian–thời gian, tránh rò rỉ), M5.4 Evaluator (RMSE, MAE, R², bias; so baseline; TCCON nếu có), M5.5 Model Registry (MLflow, nhãn champion), M5.6 Inference Engine (Dask CPU; GPU worker **[HOÃN]**), M5.7 Post-processor (COG EPSG:4326, ô 512×512, overview, DEFLATE), M5.8 Product Registrar.
- **Bắt đầu từ baseline nội suy**; ML chỉ có giá trị khi vượt baseline trên cùng tập kiểm tra. Bước đầu của MVP **đã làm (2026-12-10)**: `python -m co2.ml idw` – IDW trên lưới tháng → COG (`storage.cog_io`) → `products` (`xco2_monthly`, `xco2_unc_monthly`, `model_name=idw`, `model_version=v1`; chưa chốt `<model>` trong tên COG có kèm phiên bản hay không). Độ bất định = phân tán láng giềng + sai số đo + số hạng theo khoảng cách (hiệu chỉnh bằng kiểm định chéo khối); đánh giá `co2.ml.evaluate`; tháng < 100 ô quan trắc bị bỏ qua. Mốc: RMSE 1,03 ppm (kiểm định chéo khối 2°, OCO-2).
- Champion mới phải thắng champion cũ theo RMSE trên tập kiểm tra cố định.
- **Độ bất định là bắt buộc** (phương sai Kriging, quantile regression, ensemble).
- Đặc trưng dùng cho champion: tọa độ, ngày trong năm, XCO2 lân cận, ERA5, độ cao địa hình. Đặc trưng trạm **không** nằm trong champion (xem mục "Dữ liệu trạm").

### M6 – API (`/api/v1`) – tối thiểu
- Thành phần: Routers (products, tiles, admin), Auth (**đăng nhập riêng + JWT HS256, một vai trò – xong, đảo quyết định hoãn JWT**; OAuth2/API key **[HOÃN]**), Service layer, Data access (SQLAlchemy async + asyncpg), Tile service (TiTiler đọc COG), Cache Redis **[HOÃN]**, Admin (gọi Airflow REST, publish thủ công qua M7).
- **Đã có (U-3):** `GET /grid/times?kind=daily|monthly`, `GET /grid/{kind}/{time}` (lát cắt thưa dạng cột), `GET /grid/{kind}/point` (chuỗi tại một ô); đọc Zarr bằng `GridStore` (Dataset mở một lần, danh sách thời điểm cache 60 s).
- **Đã có (U2.1–U2.4):** `GET /admin/overview`, `/admin/raw-files` (lọc trạng thái/nguồn/ngày/trạng thái xử lý OK·ERROR·STALE·PENDING, phân trang), `/admin/processing-runs` (`co2/api/repo.py`, `co2/api/admin_data.py`; trạng thái xử lý so với `params_hash` hiện hành).
- **Đã có (U2.5):** `GET /admin/partitions` – cây nguồn → năm → tháng → tệp với số sounding đọc từ footer Parquet, có cache theo ETag (`co2/api/partitions.py`).
- **Đã có (U2.13):** `GET /admin/services` – trạng thái Postgres, S3, Airflow, Dask (Dask qua dashboard HTTP `/json/counts.json`; `co2/api/services.py`).
- **Đã có (sao lưu):** `GET/POST /admin/backups/db`, `GET /admin/backups/db/{id}`, `GET/POST /admin/backups/files`, `GET /admin/backups/files/{run_id}` – hai loại backup độc lập; POST chỉ **khởi chạy** lệnh CLI `python -m co2.backup <loại> create` trong tiến trình con (202; 409 nếu loại đó đang chạy), tiến độ đọc từ `status/<loại>.json`. **Không có** endpoint khôi phục hay tải dump (`co2/api/backups.py`, xem mục 5).
- **Đã có (U2.9–U2.12):** `GET /admin/pipelines` (hai DAG của nền tảng + run gần nhất), `GET .../{dag_id}/runs[/{run_id}]` (lịch sử, chi tiết kèm task), `POST .../{dag_id}/runs` (kích hoạt, 202; tham số kiểm bằng `co2.run_params`, cùng luật với DAG), `PATCH .../{dag_id}` (pause/unpause); qua Airflow REST, chỉ hai DAG trong whitelist (`co2/api/pipelines.py`).
- **Đã có (M5, 2026-12-10, nhánh `m5-baseline`):** `GET /products`, `/products/{id}`, `/products/{id}/map` (lưới nội suy + độ bất định dạng cột, đọc COG; `co2/api/products.py`) và chế độ "Bản đồ nội suy" trong Explorer. Chưa có `/products/{id}/point`, `/products/timeseries` và tile TiTiler.
- Endpoint còn lại: `GET /products`, `/products/{id}`, `/products/{id}/point`, `/products/timeseries`, `/tiles/{product_id}/{z}/{x}/{y}.png`; admin: `GET /admin/pipelines`, `POST /admin/products/{id}/publish`.
- **Đã có (ranh giới hành chính, 2026-12-09):** `GET /boundaries/provinces` (34 tỉnh/thành 2025, GeoJSON, `co2/api/boundaries.py`, dữ liệu `co2/api/resources/provinces.geojson` sinh bằng `scripts/build_boundaries.py` từ `data/rg`) và tham số `province=<mã>` (vd `225` = Quảng Ninh) cho `/stats`, `/timeseries`, `/histogram`, `/points`, `/admin/export`: lọc **chính xác theo đa giác** bằng `ST_Contains(<đa giác>, geometry)` (kèm bbox của tỉnh để loại sớm); phải để đa giác ở đối số đầu, đảo thành `ST_Within` chậm gấp ~25 lần.
- **Đã có (U4.1):** `GET /stations`, `/stations/{code}`, `/stations/{code}/measurements`, `/stations/{code}/export`; `POST /admin/stations`, `PATCH /admin/stations/{code}` (`co2/api/stations.py`). Danh mục từ Postgres `stations`, số đo từ Parquet qua DuckDB; chỉ lấy `qc_flag <= max_qc` (mặc định 1), ngày địa phương UTC+7. Không có endpoint nhập số đo (nhập một lần bằng CLI).
- **Đã có (U2.6):** `GET /admin/export?format=csv|geojson` + bộ lọc của Explorer, truyền theo luồng, trần `API_EXPORT_MAX_ROWS` (`co2/api/export.py`).
- Endpoint **[HOÃN]**: `/xco2/soundings` (đã có `/points`, `/admin/export`).
- Quy tắc: version trong đường dẫn; giới hạn bbox/thời gian/số bản ghi + phân trang; OpenAPI tại `/docs`; **không** trả raster lớn qua JSON (dùng tile hoặc presigned URL COG).

### M7 – GeoNode Publisher
Trình tự: chọn sản phẩm theo chính sách → upload COG (`POST /api/v2/uploads/upload`) → chờ import (`GET /api/v2/executionrequest/{id}`) → cập nhật metadata (`PATCH /api/v2/datasets/{pk}`) → đặt quyền (`/api/v2/resources/{pk}/permissions`) → lưu `geonode_id`, `publish_status = PUBLISHED`.
- **Không publish toàn bộ bản đồ ngày**; mặc định chỉ bản đồ **tháng** + **ngày gần nhất** (cấu hình được).
- Dùng tài khoản dịch vụ riêng, quyền tối thiểu. Đường dẫn API lấy theo GeoNode 4.x – cần kiểm tra lại với phiên bản thực tế. Người dùng **đã có sẵn một project chạy trên nền GeoNode** (2026-12-06): cần xác nhận phiên bản, địa chỉ, và đó là GeoNode gốc hay bản tùy biến.
- GeoNode lỗi → sản phẩm giữ `PENDING`, pipeline không bị ảnh hưởng; upload/import lỗi → `FAILED` (xóa tài nguyên dở dang) + cảnh báo.

### M8 – CO2 App (giao diện `web/`) – **đang làm, đổi so với `scope-mvp.md` cũ**
Từ 2026-12-06 giao diện là ưu tiên số 1 (mục U, đã xong: xem [task_checklist_archive.md](task_checklist_archive.md); phần còn lại ở mục U-4 của [task_checklist.md](task_checklist.md)): `web/` chép từ `legacy/co2_frontend` (React 19, Vite, deck.gl, MapLibre, ECharts, Zustand), gọi API M6 ở `/api/v1`. **Đã có:** Explorer (bản đồ sounding, bộ lọc, KPI, chuỗi thời gian, histogram, nút xuất CSV/GeoJSON) trên dữ liệu S3 thật; bộ lọc mặc định lấy từ `default_selection` và AOI. **Màn Trạm (U4.1, xong):** danh sách + bản đồ trạm, chi tiết trạm (chỉ tiêu, KPI, biểu đồ, xuất CSV), quản trị danh mục (thêm/sửa trạm trong AOI; không nạp số đo qua UI). **Ẩn bằng cờ** `web/src/features.ts` (mã giữ nguyên, việc làm lại ở U-4): Xử lý/nội suy, Publish, Cấu hình. **Đăng nhập (U2a, xong):** trang `/login`, mọi route khác cần token (`RequireAuth`), token ở `sessionStorage` gắn vào mọi request axios, 401 tự về `/login`; `/users` quản lý người dùng; không còn đọc `/user/me` của GeoNode. **Lớp lưới ngày/tháng (U-3, code xong):** bộ chọn Sounding | Lưới ngày | Lưới tháng; ô vuông 0,1° vẽ bằng deck.gl `PolygonLayer`, chỉ tô ô có quan trắc (ô trống không nội suy); chọn thời điểm và biến (XCO₂ trung bình, độ lệch chuẩn, `n_obs`, bất định, `n_days`), tooltip ô, bấm ô để xem chuỗi thời gian. Ở chế độ lưới, `FilterPanel`/`TimelineSlider`/`AnalyticsPanel` (tính trên sounding) bị ẩn. **Màn Pipeline (U2.18–U2.19, xong):** `/pipelines` – hai DAG, lịch sử run, task, kích hoạt có kiểm tham số và cảnh báo, tạm dừng/bật. **Màn Sao lưu (xong):** `/backups` – hai tab "CSDL" và "Tệp (S3)", mỗi tab có nút tạo backup, tiến độ (poll 5 giây khi đang chạy), lịch sử và chi tiết; kiểm tra/khôi phục chỉ bằng CLI (giao diện hiện lệnh tương ứng). **Màn Tổng quan và Kho dữ liệu (U2.15–U2.16, xong):** `/overview` (số liệu kho + trạng thái dịch vụ), `/satellite` (tệp RAW + trạng thái xử lý, lịch sử `processing_runs`). Tab **Phân vùng Parquet** (U2.5/U2.17) hiện cây phân vùng sounding. **Bộ lọc hành chính (2026-12-09):** khu vực nghiên cứu mặc định là **Quảng Ninh** (`STUDY_PROVINCE` ở `web/src/config/domain.ts`), có ô chọn tỉnh/thành, viền tỉnh vẽ trên bản đồ và tự căn khung nhìn; danh sách nguồn vệ tinh lấy từ `metadata.satellites` (GOSAT-2 hiện khi đã có dữ liệu); lưới ngày/tháng có bộ chọn nguồn (`source=oco2|gosat2`). **Giao diện thống nhất (2026-12-09):** bỏ khung `/admin` riêng; mọi màn (Explorer, Trạm, Tổng quan, Kho dữ liệu, Pipeline, Xử lý, QL Trạm `/station-manager`, Sao lưu, Người dùng) nằm trong một `AppShell` (Header + Sidebar chung), màn dạng trang bọc bởi `ScrollPage`; `/admin/*` cũ tự chuyển về đường dẫn mới. Chạy dev: Vite proxy `/api` → `python -m co2.api`; Docker: nginx phục vụ `web/dist` và proxy `/api/` → `api:8000` (cùng origin, không cần CORS).

_Thiết kế gốc (để tham chiếu):_
Thiết kế gốc: React + MapLibre GL JS + ECharts, web tĩnh qua reverse proxy; bản đồ theo thời gian, lớp độ bất định, sounding, trạm, truy vấn điểm, so sánh 2 thời điểm, tải dữ liệu, link GeoNode, trạng thái pipeline. Hiện thay bằng xem trên GeoNode; tùy chọn sau MVP: 1 trang HTML tĩnh MapLibre + tile TiTiler có slider ngày.

## 4. Luồng dữ liệu một chu kỳ hằng ngày

```
Airflow (lịch) → dag_ingest_sources → RAW (bucket raw + raw_files)   [Asset raw_xco2 | raw_aux]
  → dag_process_xco2 (Dask: QC → AOI → gridding) → Zarr/GeoParquet   [Asset processed_grid]
  → dag_extract_co2 (features → inference → COG) → products          [Asset product_xco2]
  → M6 phục vụ tile/API
  → dag_publish_geonode (theo chính sách) → GeoNode
```

## 5. Triển khai

- Hai stack Docker **độc lập**, chỉ nối qua REST API GeoNode. GeoNode không bị chỉnh sửa mã bởi nền tảng này.
- Dịch vụ stack nền tảng (rút gọn): postgres (PostGIS), object-storage (**SeaweedFS** đã chọn; chỉ dùng S3 API nên đổi được), airflow-* (api-server, scheduler, dag-processor, triggerer), dask-scheduler + dask-worker, mlflow (backend Postgres, artifact bucket `models`), api (FastAPI + TiTiler). Reverse-proxy HTTPS khi công khai. **[HOÃN]**: gpu-worker, co2-app, prometheus, grafana.
- **Hiện có trong `docker-compose.yml` (gốc repo, cạnh `.env` duy nhất):** `postgres`, `seaweedfs`, `s3-init` (tạo 5 bucket + lifecycle `tmp`), `airflow-init` (tạo CSDL `airflow`, `db migrate`), `airflow-apiserver`/`scheduler`/`dag-processor`/`triggerer` (LocalExecutor), `dask-scheduler` + `dask-worker`. Airflow và Dask dùng **chung một image** `co2-airflow` (`deploy/airflow/Dockerfile`: Airflow 3.3.2 + `co2` + bokeh) nên cùng phiên bản Python/dask; sửa code `co2` thì phải build lại image và khởi động lại worker. Chỉ `airflow-init` có khối `build:`. Địa chỉ Dask cho task: biến `DASK_SCHEDULER_ADDRESS`. Dev: Airflow không đăng nhập (`SIMPLE_AUTH_MANAGER_ALL_ADMINS`). Dịch vụ `api` (image `co2-api`, `deploy/api/Dockerfile`: `python:3.12-slim-bookworm` + `postgresql-client-15` cho `co2.backup`, `.[api]`, bind-mount `${BACKUP_HOST_DIR:-../backups}:/backups`, extension DuckDB cài lúc build, chạy người dùng thường, cổng `127.0.0.1:${API_PORT:-8000}`, healthcheck `/api/v1/health`) và `web` (image `co2-web`, `deploy/web/`: build Node rồi nginx, cổng `127.0.0.1:${WEB_PORT:-8081}`; `deploy/web/Dockerfile.dockerignore` thay `.dockerignore` gốc vốn loại `web/`) nằm cùng Compose, mỗi cái tự `build:` (khác tag với Airflow nên không đụng). `api` **không** dùng chung image Airflow (bản FastAPI lệch). Dịch vụ còn lại (mlflow) thêm khi làm từng module. Cổng chỉ bind `127.0.0.1`; Postgres dev dùng cổng 5433.
- Môi trường tham khảo: dev 8 vCPU / 32 GB / SSD 500 GB (Docker Compose); Python 3.12.
- Bảo mật: secrets qua env / Docker secrets, không commit; DB, object storage, Dask chỉ mở mạng nội bộ.
- **Sao lưu (`co2.backup`, thủ công, không lịch tự động):** hai loại **độc lập** (lệnh, khóa, trạng thái, lịch sử riêng; chạy song song được), lưu ở thư mục host `BACKUP_DIR` (bind-mount `/backups`). Chạy trong container `api`: `docker compose exec api python -m co2.backup <db|files|all> <create|list|verify|restore>`; nút ở `/admin/backups` chạy đúng lệnh `create` đó trong tiến trình con.
  - **Backup DB** (`db/<id>/`): snapshot `pg_dump -Fc` của `co2`, `airflow`, `mlflow` (bỏ qua CSDL chưa tồn tại) + `manifest.json` (SHA-256, khoảng số dòng các bảng chính); giữ `BACKUP_KEEP` snapshot gần nhất (mặc định 7, 0 = không cắt tỉa), chỉ cắt sau khi backup mới thành công. `verify` = SHA-256 + **diễn tập khôi phục** vào CSDL tạm (đáp ứng chỉ tiêu nghiệm thu mục 9); `restore` vào CSDL mới, hoặc `--replace`, cần `--yes`.
  - **Backup file** (`files/`): **gương tăng dần** của bucket `raw processed products models` (bỏ `tmp`): `mirror/<bucket>/<key>` + chỉ mục `index/<bucket>.jsonl` (key, size, ETag), chỉ chép object mới/đổi, mặc định **không xóa** khỏi gương file đã biến mất ở nguồn (`--prune` mới xóa). Chỉ phản ánh trạng thái **mới nhất** của bucket (RAW bất biến, processed tái tạo được). `verify [--deep]` so gương với chỉ mục và bucket thật; `restore` mặc định chỉ chép lại object đang thiếu (`--overwrite` ghi đè object khác kích thước).
  - **Thứ tự khi cần khớp nhau (`all`):** DB trước, file sau, vì pipeline luôn tải lên S3 rồi mới đăng ký DB nên mọi dòng DB đều có object trong gương. Zarr đang bị ghi có thể lẫn chunk cũ/mới: nên chạy khi không có DAG đang chạy.
  - **Ràng buộc:** `pg_dump` phải **cùng major với server** (15) nên image `api` ghim bookworm + `postgresql-client-15`; mật khẩu chỉ qua `PGPASSWORD`. Backup **không** chứa `.env`: phải lưu riêng `AIRFLOW_FERNET_KEY` (mất khóa thì connection mã hóa trong `airflow.dump` không đọc được). Restart container `api` giết backup đang chạy (snapshot `.partial` bị bỏ và dọn lần sau; backup file chạy tiếp phần còn thiếu). Chưa chống được hỏng ổ: tự chép `BACKUP_DIR` ra ổ khác. **Không bao gồm** volume `analysis_data` của phân hệ Xử lý dữ liệu (file tải lên, mô hình; không nằm trong S3 hay Postgres, phải sao lưu riêng) và bucket `tmp`. Docker Desktop/Windows gắn thư mục host qua 9p, đọc thư mục tốn ~13 ms/thư mục nên gương được duyệt **song song** (`s3mirror.scan_files`): đo thực tế với `processed` (923 tệp, 1 497 thư mục) một lần chạy không có gì mới mất ~6 giây (tuần tự là ~55 giây).
- Theo dõi: Airflow UI, Dask dashboard, log container.

## 6. Quy ước đường dẫn object storage

```
raw/oco2/v11.3r/YYYY/MM/DD/<tên tệp gốc>.nc4
raw/era5/YYYY/MM/DD/era5_sl_YYYYMMDD.nc   # một tệp ngày chứa đủ 6 biến × 24 giờ (không có phiên bản trong đường dẫn)
raw/gosat2/<version>/YYYY/MM/DD/<tên tệp gốc>.h5
raw/acos/v11.0/YYYY/MM/DD/<tên tệp gốc>.nc4
raw/oco3/v11r/YYYY/MM/DD/<tên tệp gốc>.nc4
raw/stations/<batch_id>/<tên tệp gốc>
processed/grid/xco2_daily_0p1deg.zarr
processed/grid/xco2_monthly_0p1deg.zarr
processed/grid/aux_daily_0p1deg.zarr
processed/soundings/source=oco2/year=YYYY/month=MM/part-YYYYMMDD.parquet
processed/stations/measurements/station_id=<mã>/part-0.parquet
processed/training/collocated_v1/part-0.parquet
products/xco2/daily/YYYY/MM/xco2_YYYYMMDD_m<model>.tif
products/xco2/daily/YYYY/MM/xco2unc_YYYYMMDD_m<model>.tif
products/xco2/monthly/YYYY/xco2_YYYYMM_m<model>.tif
models/<mlflow experiment>/<run id>/artifacts/...
```
Lưới Zarr của mỗi nguồn vệ tinh: `processed/grid/<source>/xco2_{daily,monthly}_0p1deg.zarr` (OCO-2 giữ đường dẫn cũ không có `<source>`).

## 7. Cấu trúc mã nguồn

**Theo thiết kế (Phụ lục A):** monorepo `co2-platform/` gồm các package độc lập `storage/ ingestion/ processing/ ml/ publisher/ api/ dags/ web/ deploy/ tests/ docs/`.

**Hiện trạng repo** (`d:\Research\BigData\AirFlow`, là repo duy nhất của dự án; cập nhật 2026-12-06, sau Bước 4). Thư mục này **không phải bản cài đặt Airflow**. Package cài được `co2` (src layout, Python 3.12) đã có:

- `src/co2/domain.py` – hằng số miền bài toán dùng chung (AOI, lưới 0,1°, trục thời gian, biến Lite, mặc định OCO-2).
- `src/co2/storage/` – điểm truy cập duy nhất tới S3 + Postgres: `config`, `db`, `s3`, `paths` (quy ước mục 6), `zarr_io`, `parquet_io`, `cog_io`, `raw_io`, `models` (SQLAlchemy, nguồn sự thật của schema), `catalog` (`raw_files`, `products`), `runs` (`processing_runs`).
- `src/co2/ingestion/` – M1 chỉ OCO-2: `connectors/earthdata`, `downloader` (retry, kiểm kích thước), `validator`, `registrar`, `pipeline.run_ingest()`; CLI `python -m co2.ingestion`.
- `src/co2/run_params.py` – luật kiểm tham số run (ngày, `force` kèm `start`, `lookback_days`) dùng chung cho `orchestration` và `co2.api.pipelines`; hàm thuần, không kéo pipeline nặng.
- `src/co2/orchestration.py` – lớp keo cho DAG (`ingest_step`, `process_step`, `monthly_step`, `FatalError`, `IngestIncomplete`): import cả `ingestion` lẫn `processing` (hai module đó không import nó), không phụ thuộc Airflow.
- `src/co2/processing/` – M4: hàm thuần `qc`/`subset`/`gridding`/`params`, `discover`, `reader`, `writer`, `pipeline.run()` (Dask, driver là nơi duy nhất ghi), `monthly.run_monthly()`, `cluster`; CLI `python -m co2.processing[.monthly]`.
- `tests/`, `migrations/` (Alembic), `scripts/` (di chuyển dữ liệu cũ, benchmark), `deploy/` (Docker Compose: Postgres/PostGIS + SeaweedFS), `dags/` (`dag_ingest_sources.py`, `dag_process_xco2.py`, `co2_assets.py` chứa Asset dùng chung), `stations/` (CSV trạm gốc, xem mục "Dữ liệu trạm"), `docs/`.
- `legacy/` – prototype cũ `m1-thu-nhận/`, `m4-xu-ly-song-song/` (kèm `data/` ~7 GB bị `.gitignore`), **chỉ để tham chiếu**; còn chứa phần chưa port: `collocation` (phần trạm đã port sang `co2.stations`). Dữ liệu trong đó là chuẩn so sánh của golden test. Xem [../legacy/README.md](../legacy/README.md).
- `src/co2/stations/` – dữ liệu trạm (xem mục "Dữ liệu trạm"): `params` (`StationParams`, băm), `normalize` (hàm thuần), `catalog_file`, `ingest`, `process`; CLI `python -m co2.stations <ingest|process>`. Dùng `co2.storage` (`station_catalog`, `parquet_io`); **không import** `ingestion/processing/orchestration/api` (có test).
- `src/co2/api/` – M6 (**mới bắt đầu**, 2026-12-06): `app.create_app()` (route dưới `/api/v1`), `config.ApiSettings` (biến `API_*`), `db` (Postgres bất đồng bộ qua asyncpg; pipeline vẫn psycopg), `health` (`GET /api/v1/health`), `lake` (DuckDB + extension `spatial`/`httpfs` đọc sounding GeoParquet trên S3; `Lake` giữ kết nối dùng chung + danh mục phân vùng cache 60 s), `analytics` (`/metadata`, `/stats`, `/timeseries`, `/histogram`, `/points`; hình dạng JSON như `legacy/co2_app`, tên vệ tinh trả chữ hoa), `stations` (**U4.1**: danh mục + số đo trạm, tạo/sửa trạm), `export` (**U2.6**: xuất sounding CSV/GeoJSON), `deps`, `airflow` (client Airflow REST bằng httpx, token tự xin lại; U2.8 xong, chưa có endpoint dùng nó), `grid` (**U-3**: `GridStore` + `/grid/*`, đọc Zarr `processed/grid/*` bằng xarray, `GridStore(root=...)` đọc thư mục cục bộ để test), **đăng nhập (U2a)**: `security` (argon2id + JWT HS256, hàm thuần), `users` (truy cập bảng `users`), `auth` (`POST /auth/login`, `GET /auth/me`, `POST /auth/change-password`, dependency `current_user`), `user_admin` (`GET/POST /users`, `PATCH /users/{id}`), `ratelimit` (đăng nhập sai, trong bộ nhớ); `app.create_app` áp `current_user` lên **mọi router trừ `/health` và `/auth/login`** (test duyệt `openapi()` kiểm cả hai chiều); chạy `python -m co2.api` (tạo người dùng đầu tiên: `python -m co2.api create-user --username <tên>`); cần extra `api`; extension DuckDB phải cài sẵn bằng `lake.install_extensions()` (API không tải lúc chạy). Quy ước: `co2.api` được import `co2.storage`/`co2.domain`, **không module nào khác import `co2.api`** (có test). Chưa có endpoint admin (chỉ mới có client Airflow REST); giao diện nằm ở `web/` (ngoài `src/`, toolchain npm riêng; cờ tính năng ở `web/src/features.ts`, AOI ở `web/src/config/domain.ts` phải khớp `co2.domain.AOI`).
- `src/co2/analysis/` – **phân hệ Xử lý dữ liệu CO2** (U4.2, đang làm từ 2026-12-09; port từ `legacy/co2_app/processing`, giữ hợp đồng API cho giao diện `web/.../admin/processing`): `paths` (`ANALYSIS_DIR`), `jobs`/`runner` (tác vụ nền là **tiến trình con cục bộ**, không Airflow), `model_registry`, `regions` (shapely/geopandas), `datasources` (CSV tải lên + kho trạm Parquet + sounding OCO-2; timeout kết nối 3 s), `catalog` (siêu dữ liệu nhẹ). File tải lên/kết quả/mô hình ở **volume cục bộ, không phải S3**. Router `co2.api.processing` (`/admin/processing/*`). **Đã chạy được 3 loại tác vụ** (2026-12-10): `imputation_benchmark`/`imputation_run` (`imputation`: Mean, FFill, Rolling, Interp, KNN, MissForest, XGBoost, BRITS, SAITS, Meta-Ensemble) và `co2_map` (`mapping`: IDW/Kriging, GeoTIFF + PNG, kiểm định LOSO; hàm dùng chung ở `util`); thư viện nặng chỉ import trong từng tác vụ (`runner._dispatch`). 4 loại còn lại (`co_*`, `xco2_*`) trả 501, bị chặn vì thiếu dữ liệu CO2 máy cầm tay. Image `api` cài `.[api,analysis,analysis-dl]` (torch CPU; `--build-arg INSTALL_DL=false` để bỏ học sâu). Khác `co2.processing` (M4). Chi tiết: `session.md` 2026-12-09 và 2026-12-10.
- `src/co2/backup/` – sao lưu (mục 5): dùng chung `config` (`BACKUP_*`), `layout`, `lock` (khóa O_EXCL + heartbeat, nhận biết khóa treo), `status`, `jobs` (chạy một lần + `spawn` tiến trình con cho API), `errors`; backup DB `pg` + `db`; backup file `s3mirror` + `files`; CLI `python -m co2.backup`. Chỉ import `co2.storage` (không `ingestion/processing/orchestration/api`, có test); `co2.api.backups` là chỗ duy nhất gọi nó.
- **Chưa có:** M5, M7; ghép sounding↔trạm trong package `co2`; `ml/`, `publisher/`; endpoint dữ liệu của M6.

Hướng dẫn cài đặt và chạy: [../README.md](../README.md). Kế hoạch: [task_checklist.md](task_checklist.md).

> Chú ý khi triển khai: giữ nguyên tắc "DAG mỏng" – logic ingestion/processing đặt trong package có thể import độc lập, không đặt trong tệp DAG. Các module giao tiếp qua dữ liệu (S3, Postgres, Asset), không gọi hàm lẫn nhau.

## 8. Lộ trình rút gọn (khoảng 21 tuần, MVP tuần 10)

| Giai đoạn | Tuần | Nội dung | Tiêu chí hoàn thành |
| --- | --- | --- | --- |
| Chuẩn bị + Lưu trữ, thu nhận, điều phối | T1–T5 | Compose khung, schema, bucket, `storage`; connector OCO-2; `dag_ingest_sources`; backfill | Backfill 1 năm OCO-2; DAG hằng ngày ổn định 1 tuần |
| Xử lý song song | T6–T8 | M4: QC, AOI, gridding, Zarr; `dag_process_xco2`; đo scaling | Lưới 1 năm; có số liệu scaling |
| **MVP** | **T9–T10** | IDW/Kriging → COG → `products`; API tối thiểu; publish bản đồ tháng | Bản đồ tháng trên GeoNode, sinh tự động |
| AI + MLOps | T11–T15 | ERA5; M5 XGBoost/RF, độ bất định, đánh giá; MLflow; `dag_train_model`; (tùy chọn) nhập trạm + ablation | Champion vượt baseline theo RMSE |
| Hoàn thiện API + trang demo (tùy chọn) | T16–T17 | Endpoint còn lại, API key admin, trang MapLibre | API đạt chỉ tiêu hiệu năng |
| Đo kiểm, báo cáo | T18–T21 | Thu số liệu, kiểm thử cô lập lỗi, diễn tập khôi phục, báo cáo | Số liệu định lượng cho các chỉ tiêu |

**Tiến độ so với lộ trình (2026-12-06):** phần mã của T1–T8 xong, gồm hai DAG; còn thiếu backfill 1 năm và lưới 1 năm (hiện 124 tệp, mới xử lý 62 ngày); đã có số liệu scaling. Thứ tự MVP đã chốt: Airflow → M5 (IDW → COG) → publish GeoNode; API tối thiểu (M6) chưa xếp vào chuỗi này. Ước lượng tuần chưa được điều chỉnh theo thời gian thực tế.

Lộ trình gốc 26 tuần (MVP tuần 11) ở mục 7 của tài liệu thiết kế chi tiết.

## 9. Chỉ tiêu nghiệm thu (đề xuất)

Độ trễ thu nhận ≤ 24 h (**cần định nghĩa lại**: NASA đăng dữ liệu trễ ~2 tháng, nên đo từ lúc NASA đăng); ≥ 95% DAG run thành công/tháng; idempotent (chạy lại 2 lần không trùng; đã kiểm ở tầng ứng dụng); scaling đo với 1/2/4/8 worker (**đã đo, không tuyến tính vì I/O-bound**, báo cáo phải nêu nguyên nhân); API p95 danh mục ≤ 500 ms, chuỗi thời gian XCO2 tại một điểm 1 năm ≤ 2 s (thay cho chuỗi trạm); champion RMSE < baseline nội suy; cô lập lỗi giữa hai stack; khôi phục được DB từ `pg_dump`.

## 10. Rủi ro chính

DL không vượt ML → vẫn dùng mô hình tốt nhất (DL đã hoãn); GeoNode đổi API → gom vào package `publisher` có test riêng; MinIO ngừng phát triển → chỉ dùng S3 API (đã chọn SeaweedFS); tải RAW từ NASA chậm (~0,2 MB/s, backfill 1 năm ≈ 24 giờ) và dữ liệu mới trễ ~2 tháng → ảnh hưởng lịch backfill và chỉ tiêu độ trễ; scaling M4 bị chặn bởi I/O một nút S3 → báo cáo nêu rõ hoặc đo thêm với dữ liệu cục bộ; dữ liệu trạm ít cặp ghép hoặc lệch thời gian → bỏ khỏi phạm vi, ghi vào hướng phát triển; ước lượng tuần chưa có số đo thực → điều chỉnh sau MVP.
