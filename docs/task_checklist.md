# Checklist công việc

> Tạo lại 2026-12-06. Quyết định nằm ở [session.md](session.md); phạm vi ở [scope-mvp.md](scope-mvp.md); kiến trúc và hiện trạng repo ở [architecture.md](architecture.md); cách cài/chạy ở [../README.md](../README.md).

## Đã xong (Bước 0–4)

Hạ tầng Docker Compose (Postgres/PostGIS + SeaweedFS, 5 bucket), package `co2.storage` (S3, Zarr/GeoParquet/COG, Alembic: `raw_files`, `products`, `processing_runs`), **M1** thu nhận OCO-2 (`co2.ingestion`, CLI + `run_ingest()`), **M4** xử lý (`co2.processing`: QC → AOI → lưới ngày, lưới tháng, Dask, `run()`), golden test khớp prototype, đo scaling, di chuyển 121 tệp cũ lên S3 (nay 124 tệp `REGISTERED`). Prototype cũ ở `legacy/`.

## Mốc MVP: bản đồ tháng XCO2 + độ bất định trên GeoNode, sinh tự động

Thứ tự đã chốt: **A → B → C** (D chạy nền song song, E nên xử lý trước hoặc cùng A).

### A. Airflow: bọc M1 và M4 thành DAG
Mục tiêu: pipeline tự chạy và nhìn thấy được (đồ thị DAG, lịch sử run, Asset, retry, Dask dashboard).

Đã chốt (2026-12-06):
- **Dask dạng dịch vụ** trong Compose (`dask-scheduler` + `dask-worker`), không dùng `LocalCluster` trong task. Lý do: dashboard cố định để trình diễn, đúng thiết kế, đo scaling bằng `--scale dask-worker=N`. Đổi lại: image worker phải có cùng `co2` và **cùng phiên bản Python/dask/distributed** với image Airflow (hiện 3.12, dask/distributed 2026.11.0), mỗi worker cần volume tạm riêng cho RAW tải về, sửa code thì phải build lại/khởi động lại worker
- **Airflow `apache/airflow:3.3.2-python3.12`**, image riêng build từ đó + cài `co2` (cùng Python 3.12 với dự án). Chọn 3.3.2 thay vì 3.4.0 (mới nhất, phát hành 2026-11-06, 3.4.1rc1 đã có từ 2026-12-05): 3.3.2 là bản vá thứ ba của nhánh 3.3, ổn định hơn; chọn theo độ chín của bản phát hành, chưa so sánh tính năng. Nâng lên 3.4.x sau khi 3.4.1 ra
- **Cảnh báo lỗi (email/Telegram): làm sau** (xem mục "Hoàn thiện"); giai đoạn này chỉ dựa vào log và Airflow UI

Việc:
- [ ] **Spike cài đặt (làm trước):** build image Airflow 3.3.2 + `co2[ingestion,processing]` và kiểm tra `pip check`; nguy cơ xung đột giữa tệp constraints của Airflow và phụ thuộc của `co2` (dask, zarr>=3, geopandas, pyarrow, numpy). Phiên bản dask/distributed phải trùng giữa image Airflow (driver `Client`) và image worker; dùng chung một Dockerfile hoặc ghim cùng phiên bản
- [ ] Compose: CSDL `airflow` (trong cùng Postgres), `airflow-apiserver`, `scheduler`, `dag-processor`, `triggerer`, LocalExecutor; `dask-scheduler` + `dask-worker` (mở cổng dashboard 8787); secrets (Earthdata, khóa S3, Postgres) qua env; mount `dags/`; địa chỉ scheduler Dask qua biến môi trường (task dùng `Client(address)`)
- [ ] `dags/dag_ingest_oco2.py`: gọi `run_ingest()`, `retries=3` + backoff, **pool** giới hạn kết nối NASA, lỗi xác thực → fail không retry, phát Asset `raw_xco2`
- [ ] `dags/dag_process_xco2.py`: kích hoạt bởi Asset `raw_xco2`, gọi `processing.run()` rồi `monthly.run_monthly()` cho các tháng bị ảnh hưởng, **`max_active_runs=1`** (chưa có khóa chống hai `run()` đồng thời), phát Asset `processed_grid`
- [ ] Kiểm tra: chạy tay một DAG run thành công; chạy lại không nhân đôi dữ liệu; làm hỏng một tệp thì run vẫn hoàn tất và tệp lỗi được thử lại lần sau; ghi lại ảnh chụp UI để trình diễn
- [ ] Khi không có tệp mới (NASA trễ ~2 tháng): run phải kết thúc thành công, không báo lỗi

### B. M5 baseline: nội suy → độ bất định → COG → `products`
- [ ] Chốt tên mô hình trong COG (`m<model>`: có kèm phiên bản không) và `model_name/model_version` ở `products`
- [ ] `src/co2/ml/`: IDW làm baseline trước (Kriging sau); đầu vào lưới tháng (rồi lưới ngày); đầu ra bản đồ liên tục + bản đồ độ bất định
- [ ] Ghi COG (`storage.cog_io.write_cog`) + `catalog.upsert_product` (`xco2_monthly`, `unc_monthly`); CLI `python -m co2.ml ...`
- [ ] Đánh giá baseline theo khối không gian–thời gian (RMSE/MAE/bias) để có mốc cho champion sau này
- [ ] `dags/dag_extract_co2.py` (Asset `processed_grid` → `product_xco2`)

### C. M7 publish sang GeoNode
Người dùng đã có project chạy trên nền GeoNode.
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

## Sau MVP

### AI + MLOps (T11–T15)
- [ ] ERA5: connector + đưa về lưới 0,1° (regrid; tham chiếu `legacy/m1-thu-nhận/connectors/cds_era5.py`, `legacy/m4-xu-ly-song-song/aux_regrid.py`); quyết định gộp vào `dag_ingest_oco2` hay script riêng
- [ ] XGBoost/RF + độ bất định (quantile/ensemble), chia theo khối không gian–thời gian; champion phải thắng baseline nội suy theo RMSE trên tập kiểm tra cố định
- [ ] MLflow (CSDL `mlflow`, artifact bucket `models`), `dag_train_model`
- [ ] (Tùy chọn) dữ liệu trạm: kiểm tra khoảng thời gian, số trạm, độ phủ so với OCO-2 → nhập một lần + `collocation` + ablation, hoặc bỏ và ghi vào hướng phát triển

### Hoàn thiện
- [ ] **Cảnh báo lỗi DAG qua email** (hoãn từ bước A): `on_failure_callback`/SMTP cho các DAG; chọn máy chủ SMTP (hoặc Telegram thay thế), đặt thông tin xác thực qua env. Cần thiết để đạt chỉ tiêu vận hành, không chặn MVP
- [ ] M6 API tối thiểu (`/products`, `/point`, `/timeseries`, tile qua TiTiler, `/admin/*` với API key); p95 ≤ 500 ms (danh mục), ≤ 2 s (chuỗi thời gian 1 năm tại một điểm)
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
