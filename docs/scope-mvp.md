# Phạm vi triển khai rút gọn (MVP)

> Cập nhật: 2026-12-06 (phạm vi chốt từ 2026-12-04, chưa đổi). Tài liệu này ghi lại các quyết định cắt gọn so với [Thiet_ke_chi_tiet_nen_tang_giam_sat_CO2.md](Thiet_ke_chi_tiet_nen_tang_giam_sat_CO2.md) (v1.0). Bản tóm tắt kiến trúc, tiến độ và lộ trình ở [architecture.md](architecture.md).
> Tài liệu thiết kế chi tiết **không bị sửa**; khi hai tài liệu khác nhau, phạm vi thực hiện lấy theo tài liệu này.

## 1. Lý do cắt gọn

- **Dữ liệu nhỏ so với hạ tầng:** AOI chỉ là Việt Nam. Một ngày OCO-2 trong AOI chỉ vài nghìn sounding; lưới 0,1° khoảng 100×150 ô; một năm dữ liệu thô vài chục GB.
- **Nhân lực:** một người, 26 tuần cho 8 module, 10 DAG, 2 giao diện, hơn 10 dịch vụ.
- **Hai tầng trình diễn trùng nhau:** GeoNode (M7) và CO2 App (M8) cùng phục vụ việc xem bản đồ; M8 là phần tốn công nhất nhưng ít giá trị khoa học nhất.

## 2. Kết quả cuối cùng cần đạt (không thay đổi)

1. Bản đồ XCO2 liên tục kèm bản đồ độ bất định cho Việt Nam, sinh tự động từ dữ liệu NASA.
2. Sản phẩm hiển thị được trên GeoNode.
3. Có số liệu định lượng: champion thắng baseline nội suy theo RMSE; scaling với 1/2/4/8 worker; idempotent; độ trễ thu nhận; cô lập lỗi giữa hai stack; khôi phục CSDL.

Mọi mục cắt dưới đây đã được kiểm tra là không làm mất kết quả nào ở trên.

## 3. Giữ, hoãn, cắt

### Giữ (lõi)

| Thành phần | Mức giữ |
| --- | --- |
| M1 Thu nhận | Chỉ connector OCO-2; idempotent, watermark, backfill |
| M2 Airflow | 4 DAG: `dag_ingest_sources` (nhiều nguồn, tham số `source`), `dag_process_xco2`, `dag_extract_co2`, `dag_publish_geonode`; thêm `dag_train_model` ở giai đoạn AI |
| M3 Lưu trữ | PostgreSQL + PostGIS; S3 (SeaweedFS) với 5 bucket `raw`, `processed`, `products`, `models` (MLflow), `tmp` (lifecycle 7 ngày); package `storage`. Bảng: `raw_files`, `products`, và `processing_runs` (thêm ngoài thiết kế gốc, theo dõi tệp RAW đã xử lý); sounding chỉ lưu GeoParquet, không có bảng `xco2_soundings` |
| M4 Dask | QC → cắt AOI → gộp lưới → Zarr; 1 scheduler + N worker trong Docker Compose (giữ để đo scaling) |
| M5 | IDW, Kriging (baseline); XGBoost hoặc Random Forest; ERA5 làm đặc trưng; độ bất định (phương sai Kriging, quantile regression); MLflow; đánh giá theo khối không gian–thời gian |
| M6 | Tối thiểu: `/products`, `/products/{id}`, `/products/{id}/point`, `/products/timeseries`, `/tiles/...` (TiTiler), `/admin/pipelines` |
| M7 | Đầy đủ trình tự publish; chính sách "bản đồ tháng + ngày gần nhất" |

### Hoãn / cắt

| Hạng mục | Thay bằng | Đánh đổi | Khi nào làm lại |
| --- | --- | --- | --- |
| ~~M8 CO2 App (React)~~ **không còn hoãn (2026-12-07)** | Người dùng chốt giao diện là ưu tiên số 1: `web/` (từ `legacy/co2_frontend`) chạy trên API M6 mới; Trạm/Xử lý/Publish/Cấu hình ẩn bằng cờ, làm sau (U-4). Chi tiết: `task_checklist.md` mục U | Tốn công hơn trang tĩnh; đổi lại có Explorer, admin, pipeline | — |
| TimescaleDB | Postgres thường; chỉ mục (time) và GiST | Không nén, không continuous aggregate tự động; không ảnh hưởng ở quy mô này | Khi dữ liệu tăng nhiều bậc |
| Dữ liệu trạm: DAG hằng giờ, connector API, bảng `measurements`, endpoint `/stations` | Nhập một lần, bảng `stations` + Parquet (mục 4) | Không hiện trạm trên API và bản đồ | Nếu có nguồn kết nối thực |
| ~~GOSAT, GOSAT-2~~ **không còn hoãn (2026-12-10)** | Đã thêm GOSAT-2 (NIES SFTP), ACOS GOSAT, OCO-3 và ERA5 vào cùng chuỗi connector → RAW → M4 → Zarr (một DAG ingest, tham số `source`) | Nhiều nguồn dùng chung lịch/pause/retry; đổi lại ít DAG | — |
| U-Net, ConvLSTM, GPU worker | RF/XGBoost | Không có deep learning; chỉ cần champion thắng baseline | Nếu RF/XGBoost đã tối ưu mà không vượt baseline và còn thời gian |
| Redis, rate limit toàn cục, OAuth2 | **Đảo một phần (2026-12-06):** làm đăng nhập riêng một vai trò + JWT (mục U2a; mọi endpoint trừ `/health` và `/auth/login` cần token, chưa làm xong); giới hạn đăng nhập sai trong bộ nhớ | Không có Redis nên bộ đếm mất khi khởi động lại | Redis/rate limit: trước khi công khai |
| Prometheus, Grafana, Loki | Airflow UI, Dask dashboard, log container | Không giám sát tập trung; số liệu đo lấy từ Airflow, Dask | Giai đoạn vận hành dài hạn |
| `dag_maintenance`, `dag_process_station`, `dag_ingest_gosat`, `dag_ingest_station` | Dọn tmp bằng lifecycle bucket; ERA5 đã gộp vào `dag_ingest_sources` (`source=era5`) | Ít DAG, ít chỗ hỏng | Khi thêm nguồn tương ứng |
| Sao lưu tự động | `pg_dump` bằng cron + một lần diễn tập khôi phục | Đủ cho tiêu chí khôi phục CSDL | — |
| Celery/Kubernetes executor | LocalExecutor | — | Khi cần mở rộng |

## 4. Dữ liệu trạm: nhập một lần, lưu lai (đã làm, 2026-12-07)

**Bối cảnh:** chỉ có tập trạm thu thập sẵn (10 CSV số đo + 1 danh mục, đến 31/03/2026), không có nguồn kết nối. Nền tảng quản lý có sẵn nội suy từ dữ liệu trạm và lấy dữ liệu qua API của ta, nên trạm là dữ liệu chính thức chứ không chỉ để thí nghiệm.

**Quyết định (người dùng chốt):**

- Nguồn: **chỉ 10 tệp trong `stations/`** → nhập một lần bằng CLI `python -m co2.stations`; **không** DAG hằng giờ, Asset `raw_station`, watermark.
- **Lưu lai:** danh mục trạm ở Postgres (bảng `stations`, sửa được từ UI sau này); số đo ở Parquet `processed/stations/measurements/station_id=<mã>/part-0.parquet` (DuckDB đọc trực tiếp). Không tạo bảng `measurements`.
- **Hai bước:** `ingest` (RAW bất biến + `raw_files`) và `process` (chuẩn hóa, Parquet, `stations`, `processing_runs` có `params_hash`), để đổi quy tắc thì chạy lại từ RAW.
- Nội suy từ trạm là việc của nền tảng (`legacy/co2_app/processing`), không thuộc mục này.

**Kết quả:** 817 673 dòng số đo của 10 trạm (2024-12-31 18:00Z → 2026-03-31 16:00Z); `stations` 121 dòng. Chi tiết quy tắc chuẩn hóa: `architecture.md`, mục "Dữ liệu trạm".

**Chưa xác nhận (chờ nhà cung cấp):** đơn vị (CO trộn mg/m³ và µg/m³ trong cùng tệp, hiện tự nhận theo ngày) và múi giờ (hiện coi `getTime` là UTC+7). Dữ liệu trạm (CO, NO, NO2, NOx, O3, SO2, PM, khí tượng) không đo CO2, **không** dùng làm nhãn kiểm định XCO2.

**Còn hoãn:** ghép sounding ↔ trạm (M4.7) và thí nghiệm ablation; DAG trạm; endpoint `/stations`. Ràng buộc "champion không phụ thuộc đặc trưng trạm" vẫn đúng vì dữ liệu dừng ở 31/03/2026 và không có đặc trưng trạm cho ngày mới khi suy luận.

## 5. Chỉ tiêu nghiệm thu sau khi rút gọn

| Chỉ tiêu | Trạng thái |
| --- | --- |
| DAG thành công ≥ 95%; idempotent | Giữ nguyên |
| Độ trễ ≤ 24 h | Cần định nghĩa lại: NASA đăng dữ liệu trễ ~2 tháng, nên đo từ lúc NASA đăng |
| Scaling 1/2/4/8 worker | Giữ nguyên, nhưng đã đo: không tuyến tính vì I/O-bound (xem `architecture.md` mục M4); báo cáo nêu nguyên nhân |
| Champion RMSE < baseline nội suy | Giữ nguyên |
| API: truy vấn danh mục p95 ≤ 500 ms | Giữ nguyên |
| API: chuỗi thời gian 1 trạm, 1 năm ≤ 2 s | **Đổi** thành chuỗi thời gian XCO2 tại một điểm, 1 năm ≤ 2 s (bỏ endpoint trạm) |
| Cô lập lỗi giữa hai stack | Giữ nguyên |
| Khôi phục CSDL từ bản sao lưu | Giữ nguyên (bằng `pg_dump`) |

## 6. Lộ trình

Khoảng 21 tuần, MVP ở tuần 10, ước lượng thô chưa điều chỉnh theo thời gian thực tế. Bảng lộ trình và tiến độ nằm ở [architecture.md](architecture.md) mục 8 (giữ một nơi để không lệch nhau).

## 7. Việc còn mở

- [ ] Xác nhận với thầy hướng dẫn: CO2 App, nhiều nguồn vệ tinh, deep learning có bắt buộc không. Nếu có, đảo lại mục tương ứng ở mục 3.
- [x] Dữ liệu trạm (mục 4): đã chốt nhập một lần từ 10 CSV (2026-12-06), đã nhập (2026-12-07).
- [ ] Quyết định có làm trang demo MapLibre không (sau MVP).
- [x] Chốt cấu trúc mã nguồn: package `co2`, src layout, đặt trong thư mục AirFlow (đã xác nhận, xem mục 7 của `architecture.md`).
