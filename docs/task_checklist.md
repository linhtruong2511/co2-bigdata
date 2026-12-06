# Checklist công việc

> Tạo lại 2026-12-06. Quyết định nằm ở [session.md](session.md); phạm vi ở [scope-mvp.md](scope-mvp.md); kiến trúc và hiện trạng repo ở [architecture.md](architecture.md); cách cài/chạy ở [../README.md](../README.md).

## Đã xong (Bước 0–4)

Hạ tầng Docker Compose (Postgres/PostGIS + SeaweedFS, 5 bucket), package `co2.storage` (S3, Zarr/GeoParquet/COG, Alembic: `raw_files`, `products`, `processing_runs`), **M1** thu nhận OCO-2 (`co2.ingestion`, CLI + `run_ingest()`), **M4** xử lý (`co2.processing`: QC → AOI → lưới ngày, lưới tháng, Dask, `run()`), golden test khớp prototype, đo scaling, di chuyển 121 tệp cũ lên S3 (nay 124 tệp `REGISTERED`). Prototype cũ ở `legacy/`.

## Mốc MVP: bản đồ tháng XCO2 + độ bất định trên GeoNode, sinh tự động

Thứ tự đã chốt: **A → B → C** (D chạy nền song song, E nên xử lý trước hoặc cùng A).

> **Đang xem xét lại (2026-12-06):** phải tích hợp M1 + M3 + M4 vào một nền tảng quản lý có sẵn, và dữ liệu trạm trở thành việc chính. Xem **F** và **G** bên dưới. Thứ tự A → B → C giữ nguyên cho đến khi chốt các câu hỏi ở F.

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

### G. M1 bổ sung: ingest + process dữ liệu trạm (mới, 2026-12-06)
**Đổi so với phạm vi cũ:** `scope-mvp.md` mục 4 coi trạm là "nhập một lần, chỉ để ablation, hoãn DAG trạm và bảng Postgres". Nay nền tảng kia nội suy từ trạm nên trạm là dữ liệu chính thức của pipeline.

Cần chốt trước:
- [ ] **Nguồn dữ liệu trạm:** vẫn chỉ là tập CSV có sẵn (`stations/`, 11 tệp) hay có nguồn cập nhật định kỳ (API/tệp từ nền tảng kia)? Quyết định nhập một lần hay DAG định kỳ (`dag_ingest_station`, Asset `raw_station`, watermark, từng bị hoãn)
- [ ] **Chỉ tiêu:** tập hiện có là CO, NO, NO2, NOx, O3, SO2, PM, **không đo CO2**. Xác nhận nền tảng kia nội suy chỉ tiêu nào và có dữ liệu CO2 trạm không
- [ ] **Nơi lưu:** GeoParquet (như đã định, DuckDB đọc) hay bảng Postgres `stations`/`measurements` (thiết kế gốc, từng hoãn). Bảng Postgres dễ phục vụ API hơn; đổi lại thêm migration và mất tính tái tạo từ raw
- [ ] Khoảng thời gian, số trạm, độ phủ so với OCO-2 (việc cũ, nay thành điều kiện để chốt các mục trên)

Việc (sau khi chốt):
- [ ] Port từ `legacy/`: `connectors/station_local.py`, `normalizers/station.py` vào `src/co2/ingestion/` (chuẩn hóa mã trạm, tên chỉ tiêu, đơn vị, UTC, khử trùng, `qc_flag` 0/1/2); idempotent theo `(station_id, parameter, time)`
- [ ] Đăng ký RAW trạm vào `raw_files` (`source='station'`, `raw/stations/<batch_id>/...`); CLI/lệnh nhập (và `run_ingest`-tương đương cho DAG nếu định kỳ)
- [ ] Xử lý trạm (`src/co2/processing/`): kiểm định, tổng hợp theo thời gian, ghi `processed/stations/`; ghi `processing_runs` cho trạm nếu cùng cơ chế
- [ ] Nếu định kỳ: `dag_ingest_station`, `dag_process_station`, Asset `raw_station`
- [ ] Endpoint M6 cho trạm: `/stations`, `/stations/{id}/measurements` (trước đây hoãn)
- [ ] Ghép sounding ↔ trạm (`collocation`, M4.7, port từ `legacy/`) nếu còn cần cho ablation
- [ ] Xem lại ràng buộc "champion không phụ thuộc đặc trưng trạm": chỉ còn đúng nếu trạm không có dữ liệu cho ngày mới khi suy luận; nếu có ingest định kỳ thì ràng buộc này có thể nới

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
