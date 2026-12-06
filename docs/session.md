# Nhật ký quyết định

> Chỉ giữ quyết định và phát hiện **còn ảnh hưởng định hướng dự án**. Chi tiết cài đặt nằm ở code, `git log` và [task_checklist.md](task_checklist.md); quyết định đã được thay thế thì đã bỏ. Dọn lại ngày 2026-12-06.

## Phạm vi và định hướng

- **Phạm vi rút gọn (2026-12-04):** dự án 1 người, dữ liệu nhỏ (AOI Việt Nam, vài chục GB/năm) → giữ M1–M5, M6 tối thiểu, M7 là đầu ra chính; hoãn M8, TimescaleDB, Grafana/Redis, GPU/DL, GOSAT. Chi tiết và đánh đổi: [scope-mvp.md](scope-mvp.md).
- **Dữ liệu trạm = phương án B:** chỉ có tập CSV sẵn, không có nguồn kết nối → nhập một lần vào GeoParquet, chỉ dùng cho thí nghiệm ablation; champion **không** phụ thuộc đặc trưng trạm (ngày mới không có dữ liệu trạm). Có thể bỏ hẳn nếu số cặp ghép quá ít.
- **Dự án là pipeline theo module/vùng dữ liệu**, không phải ứng dụng web: các module giao tiếp qua dữ liệu (S3, Postgres, Asset Airflow), không gọi hàm lẫn nhau; DAG mỏng chỉ gọi hàm trong package.
- **Nền tảng kỹ thuật:** package `co2` (src layout, tránh va chạm tên top-level), **Python 3.12**, **SeaweedFS** làm S3 (tránh MinIO; chỉ dùng S3 API nên đổi được), Postgres một máy chủ nhiều CSDL (`co2` đã có; `airflow`, `mlflow` tạo khi cài dịch vụ tương ứng).
- **Prototype chỉ để tham chiếu:** M1/M4 cũ được *viết lại* thành `src/co2/{ingestion,processing}`, không chuyển. Prototype nằm ở `legacy/` (không xóa) vì ERA5, nhập trạm, `aux_regrid`, `collocation` chưa port; dữ liệu trong đó (~7 GB) là chuẩn so sánh của golden test.
- **Thứ tự đến MVP (2026-12-06, người dùng chốt):** (1) Airflow DAG cho M1/M4 → (2) M5 baseline IDW → bản đồ liên tục → COG → `products` → (3) publish sang GeoNode. GeoNode xếp cuối vì người dùng **đã có sẵn một project chạy trên nền GeoNode** (cần xác nhận phiên bản/endpoint API khi làm M7). Lý do đặt Airflow trước: M1/M4 đã ổn định, và hiện toàn bộ chạy tay qua CLI nên chưa có gì để trình diễn; Airflow UI + Asset + Dask dashboard cho thấy hệ thống tự chạy.

- **Quyết định cho Airflow (2026-12-06):** (1) **Dask dạng dịch vụ** trong Compose thay vì `LocalCluster` trong task: có dashboard cố định để trình diễn và đo scaling bằng `--scale`; đổi lại thêm hai loại container, và image worker phải trùng Python/dask/distributed với image Airflow. Trên một máy cả hai cách dùng chung CPU và M4 bị chặn bởi I/O S3, nên đây là chọn cho trình diễn/đúng thiết kế, không phải cho hiệu năng. (2) **Image `apache/airflow:3.3.2-python3.12`** + cài `co2` (3.4.0 mới ra 2026-11-06, 3.4.1rc1 đang chờ; chọn bản vá chín hơn, chưa so tính năng). (3) **Cảnh báo lỗi qua email để sau**, chưa làm ở giai đoạn này (đổi lại: lỗi DAG chỉ thấy trên log/UI).

- **Tích hợp vào nền tảng quản lý có sẵn (2026-12-06, người dùng cung cấp):** cần tích hợp **M1 + M3 + M4** vào một nền tảng hiện có (đang lưu tệp raw, nội suy từ dữ liệu trạm, **chưa** có nội suy từ XCO2 vệ tinh). Nền tảng đó lấy dữ liệu **qua API do ta cung cấp**; FE viết trong nền tảng đó để kích hoạt/theo dõi pipeline, xem dữ liệu đã thu nhận/xử lý, cấu hình tham số. Hệ quả: (1) **M6 API thành đường găng**, không còn "tối thiểu, sau MVP"; FE gọi M6, M6 gọi Airflow REST, trình duyệt không gọi thẳng Airflow; (2) **dữ liệu trạm thành dữ liệu chính thức**, phải thêm ingest + process trạm vào M1/M4, đảo quyết định "phương án B: nhập một lần, hoãn DAG và bảng trạm"; (3) M5 (nội suy XCO2) vẫn cần, nhưng phía nào làm và M7/GeoNode còn cần không **chưa chốt**. Nhiều điểm chưa biết (công nghệ nền tảng kia, hợp đồng dữ liệu, nguồn và chỉ tiêu của dữ liệu trạm, trùng lưu trữ raw) nên ghi thành câu hỏi ở mục F/G của checklist, chưa sửa thiết kế. Tập trạm hiện có không đo CO2 (CO, NO, NO2, NOx, O3, SO2, PM): cần xác nhận nền tảng kia nội suy chỉ tiêu nào.

## Lưu trữ (M3)

- **Sounding chỉ lưu GeoParquet, không có bảng Postgres `xco2_soundings`** (bản sao tái tạo được; mọi nơi dùng đều xử lý hàng loạt). Đổi lại: endpoint soundings sau này phải đọc qua DuckDB hoặc thêm bảng bằng migration mới.
- **Mỗi ngày một tệp Parquet** (`part-YYYYMMDD`), đảo quyết định "gộp theo tháng": ghi tháng kiểu đọc-sửa-ghi là điểm nghẽn tuần tự (85% thời gian ở chế độ stress). Cột `file_day` (ngày của *tệp*) dùng để lọc, vì tệp ngày D có thể chứa sounding 23:59:59 ngày D-1.
- **Bảng `processing_runs` (ngoài thiết kế gốc):** lưu **lịch sử** (chỉ thêm dòng) tệp RAW nào đã xử lý với `params_hash` nào; "cần xử lý lại" = chưa có dòng `OK` cùng băm. Trạng thái xử lý **không** nằm ở `raw_files.status` (chỉ `REGISTERED`/`REJECTED`). Hạn chế: băm chỉ phủ tham số, không phủ thay đổi code → dùng `--force`; bảng lớn dần theo số lần chạy lại.
- **Ngữ nghĩa idempotent:** `raw_files` trùng khóa `(source, product, version, file_name)` → giữ bản cũ (RAW bất biến; dòng `REJECTED` được thay bằng bản đúng khi tải lại). `products` trùng khóa → cập nhật cột do pipeline sinh, **giữ** `publish_status/geonode_id` (M7 phải tự đặt lại `PENDING` nếu muốn publish lại bản vừa sinh lại).
- **Checksum SHA-256 lưu kèm object S3** (user metadata), không dùng ETag; `upload_file` không ghi đè tệp khác nội dung.
- **`version` luôn dạng `v11.3r`** (đường dẫn và cột DB, qua `paths.normalize_version`). OCO-2 dùng bản **11.3r** (thiết kế gốc ghi 11.2r).
- **Zarr:** trục thời gian tạo trước (2014-09 → 2030-12), ghi từng ngày theo `region` nên chạy lại chỉ ghi đè đúng ngày; **chưa có hàm mở rộng trục** (cần trước khi vượt 2030). Zarr bỏ qua chunk rỗng → "đã xử lý nhưng không có dữ liệu" chỉ phân biệt được qua `processing_runs`.
- **Alembic:** model SQLAlchemy là nguồn sự thật, migration sinh bằng autogenerate nhưng **phải đọc lại**: autogenerate không sinh extension PostGIS và không phát hiện đổi `CHECK`; `env.py` chỉ quản lý bảng thật sự có trong `public` (loại bảng PostGIS).
- Kết nối S3 qua `s3fs`/`fsspec`; cấu hình chỉ đọc biến môi trường (không tự nạp `.env`); Postgres dùng cổng **5433** trên máy dev vì Postgres cài sẵn trên Windows chiếm 5432.

## Thu nhận (M1) và xử lý (M4)

- **Thu nhận:** mọi lượt chạy (cả backfill) đi một đường "search → bỏ tệp đã có trong `raw_files` → tải phần thiếu". Mặc định bắt đầu từ `max(time_end) − 7 ngày` (chồng lấp không tốn tải, bắt được tệp NASA đăng muộn); danh mục rỗng mà không có `--start` thì lỗi, không tự tải từ 2014. Retry 1 + 3 lần (1s/4s/16s) chỉ cho lỗi tạm thời; sai xác thực → dừng cả lượt, không retry. Tệp hỏng → `REJECTED` + lý do, không chặn tệp khác. "Resume" ở mức tệp (không cài HTTP Range).
- **Footprint của tệp** = hình chữ nhật bao các sounding *trong AOI* (tệp Lite là toàn cầu nên bao cả tệp vô nghĩa); tệp không có sounding nào trong AOI (21/121) vẫn `REGISTERED`, `footprint` NULL.
- **M4 tải RAW về thư mục tạm riêng mỗi task** rồi đọc bằng h5py (không đọc trực tiếp trên S3): tốn băng thông ~61 MB/tệp nhưng so được checksum và dễ gỡ lỗi.
- **Driver là nơi duy nhất ghi** Zarr/Parquet/`processing_runs`; worker (`process_raw_file`) chỉ tính, không ghi và không ném lỗi. Mọi lỗi của một tệp thành dòng `ERROR`, lượt chạy tiếp tục, lần sau tự thử lại. Chưa có khóa chống hai `run()` đồng thời → DAG phải đặt `max_active_runs=1`.
- **`discover` chọn tệp theo ngày trong tên tệp**, không theo giao khoảng thời gian (tránh một tệp bị xử lý vào hai ngày); mỗi ngày một tệp (lấy tên lớn nhất khi NASA phát hành lại).
- **Gridding tính chỉ số ô theo độ chính xác của đầu vào (float32)** để khớp tuyệt đối số liệu prototype (ép float64 làm 1 sounding sát biên ô rơi sang ô khác). Reader luôn trả lat/lon float32.
- **Lưới tháng** `xco2_monthly` tổng hợp từ **lưới ngày** (không đọc lại RAW), chạy tách (`monthly.run_monthly()`), không ghi `processing_runs` → **không tự cập nhật** khi lưới ngày đổi; DAG xử lý phải gọi lại cho các tháng bị ảnh hưởng.

## Phát hiện ảnh hưởng kế hoạch / báo cáo

- **Scaling M4 bị giới hạn bởi I/O, không phải tính toán** (AOI Việt Nam, 31 tệp): tính 0,1 s, tải RAW ~23 s; 1→2 worker chỉ 1,35×, 4 và 8 worker không cải thiện vì tranh băng thông một SeaweedFS Docker. Chỉ tiêu "scaling 1/2/4/8 worker" sẽ không tuyến tính; báo cáo phải nêu nguyên nhân (I/O-bound, một nút S3) hoặc đo thêm với dữ liệu cục bộ. Số liệu: [bench_m4_scaling/bench_vn.csv](bench_m4_scaling/bench_vn.csv). Chế độ stress (AOI toàn cầu) chưa đo lại sau khi đổi cách ghi Parquet.
- **NASA:** tải ~0,2 MB/s (~4 phút/tệp) → backfill 1 năm ≈ 24 giờ; dữ liệu mới nhất chỉ tới 2026-09-30 (độ trễ ~2 tháng) nên chỉ tiêu "độ trễ thu nhận ≤ 24 h" cần định nghĩa lại (đo từ lúc NASA đăng) khi báo cáo. UMM của GES DISC không có checksum; `Size` (MiB) khớp từng byte nên dùng phát hiện tải cụt.
- **`earthaccess.login` chấp nhận cả token sai**; lỗi chỉ lộ ở `search_data` (đã phân loại thành lỗi xác thực).
- **Dữ liệu hiện có:** 124 tệp OCO-2 `REGISTERED`; prototype chỉ xử lý 62 ngày (tháng 1 và 7–9/2026) nên bản đồ tháng hiện còn thưa → cần backfill.

## Lưu ý môi trường Windows

- Trình cài PostgreSQL/PostGIS đặt `PROJ_LIB`/`GDAL_DATA` hệ thống trỏ bản PROJ cũ → rasterio lỗi `CRSError`; `cog_io` tự dùng dữ liệu đi kèm wheel rasterio (chỉ đổi biến của tiến trình).
- Alembic đọc `alembic.ini` theo cp1252 → tệp phải thuần ASCII. In tiếng Việt ra console có thể lỗi `UnicodeEncodeError` → đặt `PYTHONIOENCODING=utf-8`.
- Healthcheck trong container dùng `127.0.0.1`, không dùng `localhost` (IPv6). Dữ liệu nằm trong named volume Docker (thường ổ C), `docker compose down -v` xóa dữ liệu.

## Nhật ký

- **2026-12-04:** đọc thiết kế, tạo `architecture.md` và `scope-mvp.md`; chốt dữ liệu trạm phương án B, tên package `co2`, SeaweedFS; chọn dựng hạ tầng M3 trước M5.
- **2026-12-05 → 12-06:** hoàn tất Bước 0–4 (hạ tầng Compose, package `storage`, viết lại M1/M4, kiểm chứng golden/idempotent/scaling, chuyển prototype vào `legacy/`).
- **2026-12-06:** dọn lại toàn bộ tài liệu (tệp này, `task_checklist.md`, `architecture.md`, `scope-mvp.md`); chốt thứ tự MVP: Airflow → M5 → GeoNode.
- **2026-12-06:** làm A.1 (spike cài Airflow): `deploy/airflow/Dockerfile` (base `apache/airflow:3.3.2-python3.12`, cài `co2[ingestion,processing]` với constraints Airflow) + `.dockerignore` ở gốc repo (loại `legacy/` ~7 GB, `.venv`, `.git`). `pip check` sạch; toàn bộ test (388) qua trong image. Hệ quả: constraints Airflow hạ vài thư viện so với venv dev (SQLAlchemy 2.1.9→2.0.52, pandas 3.1.2→3.0.5, numpy 2.5.5→2.5.3, pyarrow 26→25, fsspec/s3fs 2026.9→2026.7) mà test vẫn qua; dask/distributed không bị ghim nên phải tự ghim khi làm Compose.
- **2026-12-06:** làm A.2 (Compose Airflow + Dask): **một image `co2-airflow` dùng chung** cho Airflow và Dask (thay vì hai image ghim phiên bản): đảm bảo cùng dask/distributed, đổi lại image worker nặng và sửa `co2` phải build lại. Chỉ `airflow-init` có `build:` (nhiều service cùng build một tag song song bị lỗi "already exists"). Image Airflow coi mọi lệnh là lệnh con của `airflow`, nên lệnh Dask bọc bằng `bash -c`. Trong Compose, `POSTGRES_PORT`/`S3_ENDPOINT_URL` bị ghi đè sang cổng nội bộ (5432/8333) vì `.env` đặt cổng host (5433). Airflow dev không đăng nhập (`SIMPLE_AUTH_MANAGER_ALL_ADMINS`, cổng bind 127.0.0.1); khi cần gọi REST từ M6 thì phải đổi sang tài khoản + JWT. Thư mục tạm RAW của worker là volume `dask_tmp` dùng chung các replica (tên thư mục `mkdtemp` duy nhất nên không đụng nhau).

