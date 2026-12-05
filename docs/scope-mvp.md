# Phạm vi triển khai rút gọn (MVP)

> Cập nhật: 2026-12-04. Tài liệu này ghi lại các quyết định cắt gọn so với [Thiet_ke_chi_tiet_nen_tang_giam_sat_CO2.md](Thiet_ke_chi_tiet_nen_tang_giam_sat_CO2.md) (v1.0). Bản tóm tắt kiến trúc ở [architecture.md](architecture.md) đã được cập nhật theo phạm vi này.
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
| M2 Airflow | 4 DAG: `dag_ingest_oco2`, `dag_process_xco2`, `dag_extract_co2`, `dag_publish_geonode`; thêm `dag_train_model` ở giai đoạn AI |
| M3 Lưu trữ | PostgreSQL + PostGIS; S3 với 3 bucket `raw`, `processed`, `products` (+ `models` cho MLflow); package `storage`. Bảng: `raw_files`, `products` (sounding chỉ lưu GeoParquet, không có bảng `xco2_soundings`) |
| M4 Dask | QC → cắt AOI → gộp lưới → Zarr; 1 scheduler + N worker trong Docker Compose (giữ để đo scaling) |
| M5 | IDW, Kriging (baseline); XGBoost hoặc Random Forest; ERA5 làm đặc trưng; độ bất định (phương sai Kriging, quantile regression); MLflow; đánh giá theo khối không gian–thời gian |
| M6 | Tối thiểu: `/products`, `/products/{id}`, `/products/{id}/point`, `/products/timeseries`, `/tiles/...` (TiTiler), `/admin/pipelines` |
| M7 | Đầy đủ trình tự publish; chính sách "bản đồ tháng + ngày gần nhất" |

### Hoãn / cắt

| Hạng mục | Thay bằng | Đánh đổi | Khi nào làm lại |
| --- | --- | --- | --- |
| M8 CO2 App (React) | Xem trên GeoNode; tùy chọn 1 trang HTML tĩnh MapLibre + tile TiTiler có slider ngày | Mất giao diện chuyên biệt, so sánh hai thời điểm, biểu đồ điểm | Sau MVP, nếu còn thời gian hoặc thầy yêu cầu |
| TimescaleDB | Postgres thường; chỉ mục (time) và GiST | Không nén, không continuous aggregate tự động; không ảnh hưởng ở quy mô này | Khi dữ liệu tăng nhiều bậc |
| Dữ liệu trạm: DAG hằng giờ, connector API, bảng `stations`/`measurements`, endpoint `/stations` | Nhập một lần (mục 4) | Không hiện trạm trên API và bản đồ | Nếu có nguồn kết nối thực |
| GOSAT, GOSAT-2 | Chỉ OCO-2 | Ít nguồn; kiến trúc connector plugin giữ nguyên để thêm sau | Sau khi luồng OCO-2 ổn định |
| U-Net, ConvLSTM, GPU worker | RF/XGBoost | Không có deep learning; chỉ cần champion thắng baseline | Nếu RF/XGBoost đã tối ưu mà không vượt baseline và còn thời gian |
| JWT/OAuth2, Redis, rate limit | API key cho `/admin`; endpoint đọc mở trong mạng nội bộ | Kém an toàn nếu công khai ra internet | Trước khi công khai |
| Prometheus, Grafana, Loki | Airflow UI, Dask dashboard, log container | Không giám sát tập trung; số liệu đo lấy từ Airflow, Dask | Giai đoạn vận hành dài hạn |
| `dag_maintenance`, `dag_process_station`, `dag_ingest_gosat`, `dag_ingest_station` | Dọn tmp bằng lifecycle bucket; ERA5 gộp vào `dag_ingest_oco2` hoặc script riêng (chốt ở giai đoạn AI) | Ít DAG, ít chỗ hỏng | Khi thêm nguồn tương ứng |
| Sao lưu tự động | `pg_dump` bằng cron + một lần diễn tập khôi phục | Đủ cho tiêu chí khôi phục CSDL | — |
| Celery/Kubernetes executor | LocalExecutor | — | Khi cần mở rộng |

## 4. Dữ liệu trạm: phương án B (nhập một lần, không có kết nối)

**Bối cảnh:** hiện chỉ có dữ liệu trạm thu thập sẵn, chưa có nguồn kết nối.

**Quyết định:**

- Bỏ `dag_ingest_station` chạy hằng giờ, Asset `raw_station`, watermark, khóa API.
- Nhập một lần bằng script/CLI (ví dụ `import_stations`):
  1. Tệp gốc → `raw/stations/<batch_id>/<tên tệp gốc>` (bất biến), đăng ký vào `raw_files` với `source = 'station'`.
  2. Chuẩn hóa mã trạm, tên chỉ tiêu, đơn vị, thời gian về UTC, khử trùng, gắn `qc_flag` (0/1/2).
  3. Ghi GeoParquet: `processed/stations/stations.parquet` và `processed/stations/measurements/part-0.parquet`.
- **Idempotent:** khóa duy nhất `(station_id, parameter, time)`; nhập lại không sinh bản ghi trùng.
- Không tạo bảng `stations`, `measurements` trong Postgres; DuckDB đọc trực tiếp GeoParquet.
- Dùng ở M4.7 (Collocator) để ghép sounding với trạm gần nhất (bán kính R km, ±T giờ).

**Ràng buộc quan trọng:** dữ liệu trạm dừng ở một mốc thời gian nên **pipeline suy luận hằng ngày không có đặc trưng trạm cho ngày mới**. Vì vậy:

- Champion **không được phụ thuộc** vào đặc trưng trạm.
- Dữ liệu trạm chỉ dùng cho **thí nghiệm phân tích** (ablation) trên giai đoạn có dữ liệu: thêm đặc trưng trạm có làm RMSE giảm không. Kết quả đưa vào báo cáo.
- Dữ liệu trạm (CO, NO, NO2, NOx, O3, SO2, PM) không đo CO2, **không** dùng làm nhãn kiểm định XCO2.

**Hiện trạng:** dữ liệu trạm đã có trong thư mục `stations/` (11 tệp CSV); prototype M1 đã có bước chuẩn hóa và prototype M4.7 đã thử ghép.

**Cần kiểm tra trước khi làm (chưa có thông tin):**

1. Khoảng thời gian của dữ liệu trạm; có trùng giai đoạn OCO-2 đang xử lý không?
2. Số trạm và vị trí; có gần quỹ đạo OCO-2 qua Việt Nam không? (OCO-2 lặp 16 ngày, dải quét hẹp, số cặp sounding–trạm có thể rất ít.)
3. ~~Định dạng tệp~~ – đã biết: CSV.

Nếu kết quả kiểm tra cho thấy số cặp ghép quá ít, bỏ hẳn dữ liệu trạm và ghi vào hướng phát triển.

## 5. Chỉ tiêu nghiệm thu sau khi rút gọn

| Chỉ tiêu | Trạng thái |
| --- | --- |
| Độ trễ ≤ 24 h; DAG thành công ≥ 95%; idempotent | Giữ nguyên |
| Scaling 1/2/4/8 worker | Giữ nguyên |
| Champion RMSE < baseline nội suy | Giữ nguyên |
| API: truy vấn danh mục p95 ≤ 500 ms | Giữ nguyên |
| API: chuỗi thời gian 1 trạm, 1 năm ≤ 2 s | **Đổi** thành chuỗi thời gian XCO2 tại một điểm, 1 năm ≤ 2 s (bỏ endpoint trạm) |
| Cô lập lỗi giữa hai stack | Giữ nguyên |
| Khôi phục CSDL từ bản sao lưu | Giữ nguyên (bằng `pg_dump`) |

## 6. Lộ trình rút gọn (khoảng 21 tuần, ước lượng thô)

| Giai đoạn | Tuần | Nội dung | Tiêu chí hoàn thành |
| --- | --- | --- | --- |
| Chuẩn bị + Lưu trữ, thu nhận, điều phối | T1–T5 | Docker Compose khung, schema, bucket, `storage`; connector OCO-2; `dag_ingest_oco2`; backfill | Backfill 1 năm OCO-2; DAG hằng ngày ổn định 1 tuần |
| Xử lý song song | T6–T8 | M4: QC, AOI, gridding, Zarr; `dag_process_xco2`; đo scaling | Lưới 1 năm; có số liệu scaling |
| **MVP** | **T9–T10** | IDW/Kriging → COG → `products`; API tối thiểu; publish bản đồ tháng sang GeoNode | Bản đồ tháng trên GeoNode, sinh tự động từ dữ liệu NASA |
| AI + MLOps | T11–T15 | ERA5; M5: đặc trưng, XGBoost/RF, độ bất định, đánh giá; MLflow; `dag_train_model`; (tùy chọn) nhập dữ liệu trạm + thí nghiệm ablation | Champion vượt baseline theo RMSE |
| Hoàn thiện API + trang demo (tùy chọn) | T16–T17 | Endpoint còn lại, API key cho admin, trang MapLibre | API đạt chỉ tiêu hiệu năng |
| Đo kiểm, báo cáo | T18–T21 | Thu số liệu theo mục 5, kiểm thử cô lập lỗi, diễn tập khôi phục, viết báo cáo | Số liệu định lượng cho các chỉ tiêu |

Ước lượng ban đầu, cần điều chỉnh sau MVP khi đã đo được thời gian xử lý thực tế.

## 7. Việc còn mở

- [ ] Xác nhận với thầy hướng dẫn: CO2 App, nhiều nguồn vệ tinh, deep learning có bắt buộc không. Nếu có, đảo lại mục tương ứng ở mục 3.
- [ ] Cung cấp thông tin dữ liệu trạm (mục 4) để chốt có nhập hay bỏ.
- [ ] Quyết định có làm trang demo MapLibre không (sau MVP).
- [ ] Chốt cấu trúc mã nguồn: layout đích đặt trong thư mục AirFlow, src layout package `co2` (xem mục 7 của `architecture.md`); còn chờ xác nhận tên package.
