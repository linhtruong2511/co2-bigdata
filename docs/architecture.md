# Kiến trúc nền tảng giám sát CO2

> Bản tóm tắt kiến trúc để đọc đầu mỗi phiên làm việc. Nguồn đầy đủ: [Thiet_ke_chi_tiet_nen_tang_giam_sat_CO2.md](Thiet_ke_chi_tiet_nen_tang_giam_sat_CO2.md) (v1.0, 01/12/2026).
>
> **Phạm vi thực hiện là bản rút gọn, xem [scope-mvp.md](scope-mvp.md).** Khi tài liệu thiết kế chi tiết và `scope-mvp.md` khác nhau, lấy `scope-mvp.md`. Các mục đánh dấu **[HOÃN]** trong tài liệu này là thành phần có trong thiết kế nhưng **chưa làm**, không tự ý triển khai.

## 1. Mục tiêu

Nền tảng xử lý dữ liệu lớn **độc lập** để giám sát thường xuyên nồng độ CO2 (XCO2, ppm) trên lãnh thổ Việt Nam (AOI mặc định = Việt Nam + vùng đệm):

- Thu nhận XCO2 vệ tinh **OCO-2** (GOSAT, GOSAT-2 **[HOÃN]**), dữ liệu phụ trợ ERA5; dữ liệu trạm chỉ là tập có sẵn, nhập một lần (xem mục "Dữ liệu trạm").
- Xử lý song song → lưới đều → nội suy / ML (deep learning **[HOÃN]**) để sinh **bản đồ XCO2 liên tục + bản đồ độ bất định**.
- Phục vụ qua API tối thiểu và publish sang **GeoNode** (chỉ ở tầng trình diễn). CO2 App **[HOÃN]**.

**Ngoài phạm vi:** sửa mã GeoNode; mô hình phát thải / vận chuyển khí quyển; thời gian thực theo phút.

### Phạm vi triển khai hiện tại (tóm tắt `scope-mvp.md`)

| Làm | Hoãn / cắt |
| --- | --- |
| M1 (chỉ OCO-2), M2 (4 DAG + `dag_train_model`), M3 (Postgres + PostGIS, S3), M4 (Dask), M5 (IDW/Kriging, XGBoost/RF, độ bất định, MLflow), M6 tối thiểu, M7 | M8 CO2 App, TimescaleDB, GOSAT/GOSAT-2, deep learning + GPU, JWT/Redis/rate limit, Prometheus/Grafana/Loki, DAG trạm hằng giờ, `dag_maintenance` |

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
| M1 | Thu nhận | Tìm, tải, kiểm tra, ghi dữ liệu thô vào RAW, đăng ký `raw_files` | Python, earthaccess, requests | Làm (chỉ OCO-2) |
| M2 | Điều phối | Lập lịch, phụ thuộc (Asset), retry, cảnh báo | Airflow 3.x | Làm |
| M3 | Lưu trữ | Object storage + CSDL, lớp truy cập chung | PostgreSQL/PostGIS, S3 (TimescaleDB **[HOÃN]**) | Làm |
| M4 | Xử lý song song | QC, cắt AOI, gộp lưới, ghép dữ liệu | Dask, Xarray, DuckDB | Làm |
| M5 | Chiết xuất CO2 | Huấn luyện, suy luận, sinh bản đồ + độ bất định | sklearn, XGBoost, MLflow (PyTorch **[HOÃN]**) | Làm |
| M6 | API | Dữ liệu, tile, quản trị – cửa ngõ duy nhất ra ngoài | FastAPI, TiTiler | Làm (tối thiểu) |
| M7 | GeoNode Publisher | Publish sản phẩm được chọn sang GeoNode | GeoNode REST API v2 | Làm |
| M8 | CO2 App | Web: time slider, chuỗi thời gian tại điểm, so sánh | React, MapLibre GL JS, ECharts | **[HOÃN]** |
| X | Xuyên suốt | Giám sát, bảo mật, sao lưu, CI/CD | Docker, `pg_dump` (Prometheus/Grafana **[HOÃN]**) | Rút gọn |

### M1 – Thu nhận
- Thành phần: M1.1 Source Connector (plugin cùng giao diện `search()/download()/validate()`), M1.2 Downloader (pool, resume, retry), M1.3 Validator (biến bắt buộc: `xco2, xco2_uncertainty, xco2_quality_flag, latitude, longitude, time`; checksum), M1.4 Station Normalizer (chuẩn hóa mã/đơn vị, UTC, khử trùng – dùng cho lệnh nhập trạm một lần), M1.5 Raw Writer & Registrar.
- Thu nhận **tăng dần** theo watermark; hỗ trợ backfill. Chỉ connector OCO-2; connector GOSAT/GOSAT-2 **[HOÃN]** nhưng giao diện plugin vẫn giữ để thêm sau.
- Phiên bản sản phẩm (vd OCO-2 Lite V11.3r) là một phần của khóa và đường dẫn.
- Lỗi: mạng → retry 3 lần giãn cách tăng dần; tệp hỏng → `REJECTED` + lý do, không chặn tệp khác; sai xác thực → dừng DAG, không retry.
- Thêm nguồn mới = thêm một connector, không sửa module sau.

### Dữ liệu trạm (phương án B – nhập một lần)
Chỉ có tập trạm thu thập sẵn, **không có nguồn kết nối**.
- Không có DAG hằng giờ, Asset `raw_station`, watermark hay bảng Postgres `stations`/`measurements`.
- Lệnh nhập một lần (script/CLI): tệp gốc → `raw/stations/<batch_id>/...` (đăng ký `raw_files`, `source='station'`) → chuẩn hóa (mã trạm, đơn vị, UTC, khử trùng, `qc_flag` 0/1/2) → GeoParquet `processed/stations/`. Idempotent theo `(station_id, parameter, time)`.
- DuckDB đọc trực tiếp GeoParquet; M4.7 dùng để ghép sounding ↔ trạm.
- **Champion không được phụ thuộc đặc trưng trạm** (không có dữ liệu cho ngày mới khi suy luận). Chỉ dùng cho thí nghiệm ablation trên giai đoạn có dữ liệu. Không dùng làm nhãn kiểm định XCO2.
- Tệp gốc là CSV, nằm ở `stations/`; chưa biết khoảng thời gian và số trạm; có thể bỏ hẳn nếu số cặp ghép quá ít. Chi tiết: `scope-mvp.md` mục 4.

### M2 – Điều phối (Airflow)
DAG nối nhau bằng **Asset** (`raw_xco2`, `processed_grid`, `product_xco2`; `raw_aux` nếu tách ERA5):

| DAG | Kích hoạt | Các bước | Đầu ra | Trạng thái |
| --- | --- | --- | --- | --- |
| dag_ingest_oco2 | Hằng ngày | search → download → validate → register (+ ERA5, chốt ở giai đoạn AI) | raw_xco2 | Làm |
| dag_process_xco2 | Asset raw_xco2 | qc_filter → subset → grid → write | processed_grid | Làm |
| dag_extract_co2 | Asset processed_grid | build_features → inference → postprocess → register | product_xco2 | Làm |
| dag_publish_geonode | Asset product_xco2 | select → upload → wait → metadata → permissions | tài nguyên GeoNode | Làm |
| dag_train_model | Thủ công / hằng tháng | build_dataset → train → evaluate → register → promote | model mới | Làm (giai đoạn AI) |
| dag_ingest_gosat | Hằng ngày | ACOS GOSAT, GOSAT-2 | raw_xco2 | **[HOÃN]** |
| dag_ingest_station | Hằng giờ | fetch → normalize → upsert | raw_station | **[HOÃN]** (thay bằng lệnh nhập một lần) |
| dag_ingest_aux | Hằng ngày | ERA5 + phụ trợ | raw_aux | Gộp vào `dag_ingest_oco2` hoặc script riêng |
| dag_process_station | Hằng ngày | kiểm định, tổng hợp, ghép sounding | processed_station | **[HOÃN]** |
| dag_maintenance | Hằng tuần | dọn tmp, nén, kiểm tra toàn vẹn | báo cáo | **[HOÃN]** (dùng lifecycle bucket) |

- `retries=3`, backoff tăng dần; dùng **pool** giới hạn kết nối NASA và job gửi Dask; callback lỗi → email/Telegram.
- LocalExecutor. Metadata DB riêng (`airflow`).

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
| `raw_files` | `id, source, product, version, file_name, object_key, time_start/end, footprint(Polygon 4326), size_bytes, checksum, status(REGISTERED/REJECTED), reject_reason, ingested_at` | Làm |
| `processing_runs` | **Thêm ngoài thiết kế gốc (quyết định 2026-12-06).** Lịch sử xử lý, chỉ thêm dòng: `id, raw_file_id (FK), stage (grid…), params_hash, status(OK/ERROR), error, n_total/n_aoi/n_qc/n_cells, elapsed_s, processed_at`. Dùng để quyết định tệp nào cần xử lý lại (chưa có dòng `OK` cùng `params_hash`). Trạng thái xử lý **không** nằm ở `raw_files.status` | Làm (Bước 4.2) |
| `xco2_soundings` | Thiết kế gốc: `time, geom, xco2, xco2_uncertainty, quality_flag, source, version`. Sounding đã lọc chỉ lưu ở GeoParquet `processed/soundings/`; truy vấn bằng DuckDB/geopandas | **[HOÃN]** – bỏ khỏi MVP (xem session.md 2026-12-05) |
| `products` | `product_type(xco2_daily/monthly/unc_daily…), time, resolution_deg, model_name/version, object_key, bbox, stats(jsonb), geonode_id, publish_status(NOT_SELECTED/PENDING/PUBLISHED/FAILED)` | Làm |
| `stations`, `measurements` | Thiết kế gốc: `station_id`, `parameter`, `value`, `unit`, `qc_flag`… | **[HOÃN]** – dữ liệu trạm nằm ở GeoParquet |

TimescaleDB (hypertable, nén, continuous aggregate) **[HOÃN]**: dữ liệu nhỏ, Postgres thường là đủ.

**Package `storage`** là điểm truy cập duy nhất tới object storage + CSDL (kết nối, quy ước đường dẫn, đọc/ghi Zarr/GeoParquet/COG).

### M4 – Xử lý song song
- M4.1 Dask cluster, M4.2 Reader (Xarray h5netcdf + fsspec, lazy), M4.3 QC Filter (giữ `xco2_quality_flag = 0`, loại ngoài khoảng vật lý, giữ độ bất định làm trọng số), M4.4 Spatial Subsetter (AOI), M4.5 Gridder (ngày: mean, std, n_obs; tuần/tháng), M4.6 Aux Regridder (ERA5; NDVI, kiểm kê nếu cần), M4.7 Collocator (sounding ↔ trạm gần nhất bán kính R km, ±T giờ; chỉ khi có dữ liệu trạm), M4.8 Writer.
- Lưới mặc định **0,1°** (cấu hình được). Zarr chunk: time = 1 ngày, lat/lon ≈ 256×256.
- Vector hóa (Xarray/Dask), tránh vòng lặp Python trên sounding. Dask = tính toán mảng; DuckDB = truy vấn phân tích GeoParquet (không thay Dask).
- Ghi Zarr theo `region` của ngày → chạy lại chỉ ghi đè đúng ngày. Ghi `attrs` truy vết.
- **Lưới tháng** `xco2_monthly_0p1deg.zarr` (`time` = ngày đầu tháng, một chunk mỗi tháng; thêm biến `n_days`) được **tổng hợp từ lưới ngày**, không đọc lại RAW: `python -m co2.processing.monthly --start --end` / `monthly.run_monthly()`. Chạy tách khỏi `pipeline.run()` và không ghi `processing_runs`, nên không tự cập nhật khi lưới ngày đổi (cần gọi lại). Zarr bỏ qua chunk rỗng, nên "ngày đã xử lý nhưng không có dữ liệu" chỉ phân biệt được qua `processing_runs`.
- Dask giữ để đo scaling (1/2/4/8 worker), dù dữ liệu có thể vừa một máy.
- Lưới sau M4 **vẫn thưa** (quỹ đạo, mây) – đây là bài toán của M5.

### M5 – Chiết xuất CO2
- M5.1 Feature Builder, M5.2 Model Zoo (IDW, Kriging → RF/XGBoost/LightGBM; cùng giao diện `fit()/predict()`; U-Net, ConvLSTM **[HOÃN]**), M5.3 Trainer (chia theo khối không gian–thời gian, tránh rò rỉ), M5.4 Evaluator (RMSE, MAE, R², bias; so baseline; TCCON nếu có), M5.5 Model Registry (MLflow, nhãn champion), M5.6 Inference Engine (Dask CPU; GPU worker **[HOÃN]**), M5.7 Post-processor (COG EPSG:4326, ô 512×512, overview, DEFLATE), M5.8 Product Registrar.
- **Bắt đầu từ baseline nội suy**; ML chỉ có giá trị khi vượt baseline trên cùng tập kiểm tra.
- Champion mới phải thắng champion cũ theo RMSE trên tập kiểm tra cố định.
- **Độ bất định là bắt buộc** (phương sai Kriging, quantile regression, ensemble).
- Đặc trưng dùng cho champion: tọa độ, ngày trong năm, XCO2 lân cận, ERA5, độ cao địa hình. Đặc trưng trạm **không** nằm trong champion (xem mục "Dữ liệu trạm").

### M6 – API (`/api/v1`) – tối thiểu
- Thành phần: Routers (products, tiles, admin), Auth (API key cho `/admin`; JWT/OAuth2 **[HOÃN]**), Service layer, Data access (SQLAlchemy async + asyncpg), Tile service (TiTiler đọc COG), Cache Redis **[HOÃN]**, Admin (gọi Airflow REST, publish thủ công qua M7).
- Endpoint làm: `GET /products`, `/products/{id}`, `/products/{id}/point`, `/products/timeseries`, `/tiles/{product_id}/{z}/{x}/{y}.png`; admin: `GET /admin/pipelines`, `POST /admin/products/{id}/publish`.
- Endpoint **[HOÃN]**: `/stations`, `/stations/{id}/measurements`; `/xco2/soundings` (làm nếu còn thời gian).
- Quy tắc: version trong đường dẫn; giới hạn bbox/thời gian/số bản ghi + phân trang; OpenAPI tại `/docs`; **không** trả raster lớn qua JSON (dùng tile hoặc presigned URL COG).

### M7 – GeoNode Publisher
Trình tự: chọn sản phẩm theo chính sách → upload COG (`POST /api/v2/uploads/upload`) → chờ import (`GET /api/v2/executionrequest/{id}`) → cập nhật metadata (`PATCH /api/v2/datasets/{pk}`) → đặt quyền (`/api/v2/resources/{pk}/permissions`) → lưu `geonode_id`, `publish_status = PUBLISHED`.
- **Không publish toàn bộ bản đồ ngày**; mặc định chỉ bản đồ **tháng** + **ngày gần nhất** (cấu hình được).
- Dùng tài khoản dịch vụ riêng, quyền tối thiểu. Đường dẫn API lấy theo GeoNode 4.x – cần kiểm tra lại với phiên bản thực tế.
- GeoNode lỗi → sản phẩm giữ `PENDING`, pipeline không bị ảnh hưởng; upload/import lỗi → `FAILED` (xóa tài nguyên dở dang) + cảnh báo.

### M8 – CO2 App **[HOÃN]**
Thiết kế gốc: React + MapLibre GL JS + ECharts, web tĩnh qua reverse proxy; bản đồ theo thời gian, lớp độ bất định, sounding, trạm, truy vấn điểm, so sánh 2 thời điểm, tải dữ liệu, link GeoNode, trạng thái pipeline. Hiện thay bằng xem trên GeoNode; tùy chọn sau MVP: 1 trang HTML tĩnh MapLibre + tile TiTiler có slider ngày.

## 4. Luồng dữ liệu một chu kỳ hằng ngày

```
Airflow (lịch) → dag_ingest_oco2 → RAW (bucket raw + raw_files)      [Asset raw_xco2]
  → dag_process_xco2 (Dask: QC → AOI → gridding) → Zarr/GeoParquet   [Asset processed_grid]
  → dag_extract_co2 (features → inference → COG) → products          [Asset product_xco2]
  → M6 phục vụ tile/API
  → dag_publish_geonode (theo chính sách) → GeoNode
```

## 5. Triển khai

- Hai stack Docker **độc lập**, chỉ nối qua REST API GeoNode. GeoNode dùng bản Docker chính thức, không chỉnh sửa.
- Dịch vụ stack nền tảng (rút gọn): postgres (PostGIS), object-storage (S3-compatible: MinIO cộng đồng / SeaweedFS / Garage / Ceph RGW), airflow-* (api-server, scheduler, dag-processor, triggerer), dask-scheduler + dask-worker, mlflow (backend Postgres, artifact bucket `models`), api (FastAPI + TiTiler). Reverse-proxy HTTPS khi công khai. **[HOÃN]**: gpu-worker, co2-app, prometheus, grafana.
- Môi trường tham khảo: dev 8 vCPU / 32 GB / SSD 500 GB (Docker Compose).
- Bảo mật: secrets qua env / Docker secrets, không commit; DB, object storage, Dask chỉ mở mạng nội bộ.
- Sao lưu: `pg_dump` bằng cron + một lần diễn tập khôi phục; sao lưu bucket `products`, `models`.
- Theo dõi: Airflow UI, Dask dashboard, log container.

## 6. Quy ước đường dẫn object storage

```
raw/oco2/v11.3r/YYYY/MM/DD/<tên tệp gốc>.nc4
raw/era5/YYYY/MM/DD/era5_<biến>.nc
raw/stations/<batch_id>/<tên tệp gốc>
processed/grid/xco2_daily_0p1deg.zarr
processed/grid/xco2_monthly_0p1deg.zarr
processed/grid/aux_daily_0p1deg.zarr
processed/soundings/source=oco2/year=YYYY/month=MM/part-YYYYMMDD.parquet
processed/stations/stations.parquet
processed/stations/measurements/part-0.parquet
processed/training/collocated_v1/part-0.parquet
products/xco2/daily/YYYY/MM/xco2_YYYYMMDD_m<model>.tif
products/xco2/daily/YYYY/MM/xco2unc_YYYYMMDD_m<model>.tif
products/xco2/monthly/YYYY/xco2_YYYYMM_m<model>.tif
models/<mlflow experiment>/<run id>/artifacts/...
```
(`raw/gosat2/...` trong thiết kế gốc **[HOÃN]**.)

## 7. Cấu trúc mã nguồn

**Theo thiết kế (Phụ lục A):** monorepo `co2-platform/` gồm các package độc lập `storage/ ingestion/ processing/ ml/ publisher/ api/ dags/ web/ deploy/ tests/ docs/`.

**Hiện trạng repo** (`d:\Research\BigData\AirFlow`, là repo duy nhất của dự án; cập nhật 2026-12-06, sau Bước 4). Thư mục này **không phải bản cài đặt Airflow**. Package cài được `co2` (src layout, Python 3.12) đã có:

- `src/co2/domain.py` – hằng số miền bài toán dùng chung (AOI, lưới 0,1°, trục thời gian, biến Lite, mặc định OCO-2).
- `src/co2/storage/` – điểm truy cập duy nhất tới S3 + Postgres: `config`, `db`, `s3`, `paths` (quy ước mục 6), `zarr_io`, `parquet_io`, `cog_io`, `raw_io`, `models` (SQLAlchemy, nguồn sự thật của schema), `catalog` (`raw_files`, `products`), `runs` (`processing_runs`).
- `src/co2/ingestion/` – M1 chỉ OCO-2: `connectors/earthdata`, `downloader` (retry, kiểm kích thước), `validator`, `registrar`, `pipeline.run_ingest()`; CLI `python -m co2.ingestion`.
- `src/co2/processing/` – M4: hàm thuần `qc`/`subset`/`gridding`/`params`, `discover`, `reader`, `writer`, `pipeline.run()` (Dask, driver là nơi duy nhất ghi), `monthly.run_monthly()`, `cluster`; CLI `python -m co2.processing[.monthly]`.
- `tests/`, `migrations/` (Alembic), `scripts/` (di chuyển dữ liệu cũ, benchmark), `deploy/` (Docker Compose: Postgres/PostGIS + SeaweedFS), `dags/` (rỗng), `stations/` (CSV trạm gốc, xem mục "Dữ liệu trạm"), `docs/`.
- `legacy/` – prototype cũ `m1-thu-nhận/`, `m4-xu-ly-song-song/` (kèm `data/` ~7 GB bị `.gitignore`), **chỉ để tham chiếu**; còn chứa phần chưa port: ERA5, nhập/chuẩn hóa trạm, `aux_regrid`, `collocation`. Dữ liệu trong đó là chuẩn so sánh của golden test. Xem [../legacy/README.md](../legacy/README.md).
- **Chưa có:** Airflow và DAG, M5, M6, M7; ERA5/trạm/ghép trong package `co2`; `ml/`, `publisher/`, `api/`.

Hướng dẫn cài đặt và chạy: [../README.md](../README.md). Kế hoạch: [task_checklist.md](task_checklist.md).

> Chú ý khi triển khai: giữ nguyên tắc "DAG mỏng" – logic ingestion/processing đặt trong package có thể import độc lập, không đặt trong tệp DAG. Các module giao tiếp qua dữ liệu (S3, Postgres, Asset), không gọi hàm lẫn nhau.

## 8. Lộ trình rút gọn (khoảng 21 tuần, MVP tuần 10)

| Giai đoạn | Tuần | Nội dung | Tiêu chí hoàn thành |
| --- | --- | --- | --- |
| Chuẩn bị + Lưu trữ, thu nhận, điều phối | T1–T5 | Compose khung, schema, bucket, `storage`; connector OCO-2; `dag_ingest_oco2`; backfill | Backfill 1 năm OCO-2; DAG hằng ngày ổn định 1 tuần |
| Xử lý song song | T6–T8 | M4: QC, AOI, gridding, Zarr; `dag_process_xco2`; đo scaling | Lưới 1 năm; có số liệu scaling |
| **MVP** | **T9–T10** | IDW/Kriging → COG → `products`; API tối thiểu; publish bản đồ tháng | Bản đồ tháng trên GeoNode, sinh tự động |
| AI + MLOps | T11–T15 | ERA5; M5 XGBoost/RF, độ bất định, đánh giá; MLflow; `dag_train_model`; (tùy chọn) nhập trạm + ablation | Champion vượt baseline theo RMSE |
| Hoàn thiện API + trang demo (tùy chọn) | T16–T17 | Endpoint còn lại, API key admin, trang MapLibre | API đạt chỉ tiêu hiệu năng |
| Đo kiểm, báo cáo | T18–T21 | Thu số liệu, kiểm thử cô lập lỗi, diễn tập khôi phục, báo cáo | Số liệu định lượng cho các chỉ tiêu |

Lộ trình gốc 26 tuần (MVP tuần 11) ở mục 7 của tài liệu thiết kế chi tiết.

## 9. Chỉ tiêu nghiệm thu (đề xuất)

Độ trễ thu nhận ≤ 24 h; ≥ 95% DAG run thành công/tháng; idempotent (chạy lại 2 lần không trùng); scaling đo với 1/2/4/8 worker; API p95 danh mục ≤ 500 ms, chuỗi thời gian XCO2 tại một điểm 1 năm ≤ 2 s (thay cho chuỗi trạm); champion RMSE < baseline nội suy; cô lập lỗi giữa hai stack; khôi phục được DB từ `pg_dump`.

## 10. Rủi ro chính

DL không vượt ML → vẫn dùng mô hình tốt nhất (DL đã hoãn); GeoNode đổi API → gom vào package `publisher` có test riêng; MinIO ngừng phát triển → chỉ dùng S3 API; dữ liệu trạm ít cặp ghép hoặc lệch thời gian → bỏ khỏi phạm vi, ghi vào hướng phát triển; ước lượng tuần chưa có số đo thực → điều chỉnh sau MVP.
