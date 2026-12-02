# TÀI LIỆU THIẾT KẾ CHI TIẾT

## Nền tảng xử lý dữ liệu lớn phục vụ giám sát thường xuyên nồng độ CO2

*Thiết kế các module, đầu vào, đầu ra, giao tiếp và lộ trình triển khai*

| **Thông tin** | **Nội dung** |
| --- | --- |
| **Người thực hiện** | [Họ và tên học viên] |
| **Người hướng dẫn** | [Học hàm, học vị, họ tên thầy hướng dẫn] |
| **Ngày** | 01/12/2026 |
| **Phiên bản** | 1.0 |
| **Tài liệu liên quan** | Đề xuất điều chỉnh kiến trúc nền tảng giám sát CO2, phiên bản 1.0 |

---

# 1. Giới thiệu

## 1.1. Mục đích tài liệu

Tài liệu này cụ thể hóa kiến trúc đã đề xuất (nền tảng xử lý dữ liệu lớn độc lập, GeoNode ở tầng trình diễn) thành thiết kế chi tiết cho từng module: vai trò, các thành phần bên trong, đầu vào, đầu ra, giao tiếp giữa các module, cách xử lý lỗi, mô hình dữ liệu, thiết kế triển khai và lộ trình thực hiện. Tài liệu là căn cứ để triển khai, kiểm thử và đánh giá hệ thống.

## 1.2. Phạm vi

- **Trong phạm vi:** thu nhận dữ liệu XCO2 vệ tinh (OCO-2, GOSAT, GOSAT-2), dữ liệu trạm quan trắc mặt đất và dữ liệu phụ trợ; lưu trữ; xử lý song song; chiết xuất bản đồ nồng độ CO2 bằng nội suy, học máy, học sâu; API; ứng dụng CO2 App; publish kết quả sang GeoNode.
- **Ngoài phạm vi:** chỉnh sửa mã nguồn GeoNode; xây dựng mô hình phát thải hay mô phỏng vận chuyển khí quyển; vận hành thời gian thực theo phút.

## 1.3. Thuật ngữ và viết tắt

**Bảng 1. Thuật ngữ và viết tắt**

| **Thuật ngữ** | **Giải thích** |
| --- | --- |
| **XCO2** | Nồng độ CO2 trung bình cột khô (column-averaged dry-air mole fraction), đơn vị ppm |
| **Sounding** | Một phép đo đơn lẻ của vệ tinh tại một vị trí, thời điểm |
| **AOI** | Vùng quan tâm (Area of Interest), mặc định là lãnh thổ Việt Nam và vùng đệm |
| **QC** | Kiểm soát chất lượng (Quality Control), ví dụ lọc theo cờ chất lượng của sản phẩm |
| **DAG** | Đồ thị có hướng không chu trình, đơn vị định nghĩa một quy trình trong Airflow |
| **Asset (Airflow)** | Đối tượng dữ liệu mà Airflow theo dõi để kích hoạt DAG khi dữ liệu thay đổi |
| **Zarr** | Định dạng lưu mảng đa chiều phân khối (chunk), phù hợp đọc, ghi song song trên object storage |
| **GeoParquet** | Định dạng bảng dạng cột có cột hình học, nén tốt, truy vấn nhanh |
| **COG** | Cloud Optimized GeoTIFF: GeoTIFF tổ chức theo ô và có ảnh tổng quan, đọc từng vùng qua HTTP |
| **Champion model** | Phiên bản mô hình đang được dùng để sinh sản phẩm chính thức |
| **MVP** | Phiên bản tối thiểu chạy được từ đầu đến cuối, dùng để trình diễn và kiểm chứng sớm |

# 2. Tổng quan kiến trúc

## 2.1. Sơ đồ kiến trúc

![Kiến trúc tổng thể đã được thống nhất ở tài liệu đề xuất](images/v3.png)

*Hình 1. Kiến trúc tổng thể đã được thống nhất ở tài liệu đề xuất*

## 2.2. Nguyên tắc thiết kế

- **Tách biệt trách nhiệm:** mỗi module đảm nhận một việc; nền tảng xử lý và GeoNode là hai hệ thống độc lập.
- **Điều phối tập trung, tính toán phân tán:** Airflow chỉ quyết định khi nào chạy và theo thứ tự nào; tính toán nặng chạy trên cụm Dask.
- **Dữ liệu gốc bất biến:** dữ liệu thô được lưu nguyên trạng để có thể xử lý lại khi thay đổi thuật toán.
- **Idempotent:** chạy lại một bước với cùng tham số cho cùng kết quả, không sinh bản ghi trùng.
- **Truy vết được:** mọi sản phẩm ghi lại nguồn, phiên bản dữ liệu, tham số xử lý và phiên bản mô hình.
- **Giao tiếp qua chuẩn mở:** S3 API, REST API, OGC, COG; tránh phụ thuộc vào một sản phẩm cụ thể.
- **Mở rộng theo chiều ngang:** tăng năng lực bằng cách thêm worker, không phải thay kiến trúc.

## 2.3. Danh mục module

**Bảng 2. Danh mục module của nền tảng**

| **Mã** | **Module** | **Vai trò chính** | **Công nghệ chính** |
| --- | --- | --- | --- |
| **M1** | Thu nhận | Kết nối nguồn, tải, kiểm tra, ghi dữ liệu thô | Python, earthaccess, requests |
| **M2** | Điều phối | Lập lịch, phụ thuộc, chạy lại, cảnh báo | Apache Airflow 3.x |
| **M3** | Lưu trữ | Lưu dữ liệu thô, trung gian, sản phẩm, mô hình | PostgreSQL, PostGIS, TimescaleDB, object storage S3 |
| **M4** | Xử lý song song | Lọc QC, cắt vùng, gộp lưới, ghép dữ liệu | Dask, Xarray, DuckDB |
| **M5** | Chiết xuất CO2 | Huấn luyện, suy luận, sinh bản đồ XCO2 | scikit-learn, XGBoost, PyTorch, MLflow |
| **M6** | Dịch vụ API | Cung cấp dữ liệu, tile bản đồ, quản trị | FastAPI, TiTiler |
| **M7** | GeoNode Publisher | Publish sản phẩm sang GeoNode | Python, GeoNode REST API v2 |
| **M8** | CO2 App | Giao diện chuyên biệt cho giám sát CO2 | React, MapLibre GL JS, ECharts |
| **X** | Thành phần xuyên suốt | Giám sát, bảo mật, sao lưu, CI/CD | Prometheus, Grafana, Docker |

## 2.4. Phân vùng dữ liệu

Dữ liệu đi qua ba vùng theo mức độ xử lý. Cách phân vùng này giúp tách bạch dữ liệu gốc, dữ liệu trung gian và sản phẩm, đồng thời cho phép xử lý lại từ bất kỳ vùng nào.

**Bảng 3. Ba vùng dữ liệu**

| **Vùng** | **Nội dung** | **Định dạng** | **Nơi lưu** | **Lưu giữ** |
| --- | --- | --- | --- | --- |
| **RAW** | Tệp gốc từ vệ tinh, dữ liệu trạm chưa kiểm định | NetCDF4, HDF5, CSV; bảng | Bucket raw; obs.measurements | Lâu dài |
| **PROCESSED** | Sounding đã lọc QC, lưới đều, dữ liệu phụ trợ cùng lưới, bảng ghép | Zarr, GeoParquet; hypertable | Bucket processed; obs.xco2_soundings | Lâu dài, tái tạo được |
| **PRODUCTS** | Bản đồ XCO2 liên tục, bản đồ độ bất định, danh mục sản phẩm | COG; bảng | Bucket products; catalog.products | Lâu dài |

## 2.5. Luồng dữ liệu tổng quát

![Luồng dữ liệu qua các module và các vùng dữ liệu](images/flow.png)

*Hình 2. Luồng dữ liệu qua các module và các vùng dữ liệu*

# 3. Thiết kế chi tiết các module

Mỗi module được mô tả theo cùng cấu trúc: vai trò, đầu vào và đầu ra, các thành phần bên trong, quy tắc thiết kế, giao tiếp với module khác và xử lý lỗi. Mã thành phần (ví dụ M1.2) được dùng thống nhất trong mã nguồn và tài liệu kiểm thử.

## 3.1. M1. Module thu nhận

**Vai trò**

Tự động tìm, tải và kiểm tra dữ liệu mới từ các nguồn, ghi dữ liệu gốc vào vùng RAW và đăng ký vào danh mục. Module không biến đổi nội dung dữ liệu vệ tinh.

**Đầu vào và đầu ra**

| **Đầu vào** | **Đầu ra** |
| --- | --- |
| • Tham số chạy do M2 truyền vào: nguồn, khoảng thời gian, AOI<br>• Thông tin xác thực: tài khoản NASA Earthdata, khóa API trạm (lưu trong Airflow Connections)<br>• Dữ liệu nguồn: OCO-2 L2 Lite (OCO2_L2_Lite_FP, phiên bản hiện hành V11.2r), ACOS GOSAT L2 Lite, GOSAT-2 L2 (NIES), dữ liệu trạm CSV/API, dữ liệu phụ trợ (ERA5…) | • Tệp gốc trong bucket raw theo quy ước đường dẫn (Phụ lục B)<br>• Bản ghi catalog.raw_files với trạng thái REGISTERED hoặc REJECTED<br>• Dữ liệu trạm đã chuẩn hóa trong obs.measurements<br>• Sự kiện Asset raw_xco2, raw_station để kích hoạt bước tiếp theo |

**Các thành phần**

**Bảng 4. Thành phần của M1**

| **Mã** | **Thành phần** | **Chức năng** | **Vào → Ra** |
| --- | --- | --- | --- |
| **M1.1** | Source Connector | Tìm danh sách tệp hoặc bản ghi mới tại nguồn (tìm kiếm CMR của NASA cho OCO-2, ACOS GOSAT; cổng NIES cho GOSAT-2; API hoặc thư mục CSV cho trạm). Mỗi nguồn là một plugin cùng giao diện search(), download(), validate() | Khoảng thời gian, AOI → danh sách tệp cần tải |
| **M1.2** | Downloader | Tải song song có giới hạn (pool), tiếp tục khi đứt kết nối, thử lại có giãn cách | Danh sách tệp → tệp tạm trong bucket tmp |
| **M1.3** | Validator | Mở thử tệp; kiểm tra biến bắt buộc (xco2, xco2_uncertainty, xco2_quality_flag, latitude, longitude, time); kiểm tra kích thước, checksum; với CSV kiểm tra schema và đơn vị | Tệp tạm → tệp hợp lệ hoặc lý do từ chối |
| **M1.4** | Station Normalizer | Chuẩn hóa mã trạm, tên chỉ tiêu, đơn vị, quy đổi thời gian về UTC, loại bản ghi trùng | Bản ghi trạm thô → bản ghi chuẩn |
| **M1.5** | Raw Writer & Registrar | Ghi tệp vào bucket raw, ghi catalog.raw_files, phát sự kiện Asset | Tệp hợp lệ → tệp RAW và metadata |

**Quy tắc thiết kế**

- **Idempotent:** khóa duy nhất (source, product, version, file_name); tệp đã đăng ký thì bỏ qua.
- **Thu nhận tăng dần:** mỗi nguồn lưu mốc thời gian lớn nhất đã thu nhận (watermark); lần chạy sau chỉ tìm dữ liệu mới hơn mốc này. Có thể chạy backfill cho khoảng thời gian bất kỳ.
- **Ghi phiên bản sản phẩm:** nhà cung cấp tái xử lý dữ liệu theo phiên bản (ví dụ OCO-2 Lite V11.2r), vì vậy phiên bản là một phần của khóa và đường dẫn.
- **Thêm nguồn mới chỉ cần thêm một connector:** không sửa các module phía sau, nhờ định dạng đầu ra thống nhất ở M4.
- **Ưu tiên một nguồn chạy trọn luồng trước:** OCO-2 được triển khai đầu tiên; GOSAT, GOSAT-2 bổ sung khi luồng OCO-2 đã ổn định.

**Xử lý lỗi**

**Bảng 5. Xử lý lỗi của M1**

| **Tình huống** | **Cách xử lý** |
| --- | --- |
| Nguồn không phản hồi, mạng lỗi | Thử lại 3 lần, giãn cách tăng dần; vẫn lỗi thì đánh dấu task thất bại và cảnh báo |
| Tệp hỏng hoặc thiếu biến bắt buộc | Đánh dấu REJECTED, ghi lý do; không chặn các tệp khác trong cùng lần chạy |
| Sai thông tin xác thực | Dừng DAG ngay và cảnh báo (không thử lại để tránh khóa tài khoản) |
| Dữ liệu trạm sai đơn vị hoặc ngoài khoảng hợp lệ | Vẫn lưu nhưng gắn qc_flag tương ứng để M4 quyết định sử dụng |

## 3.2. M2. Module điều phối

**Vai trò**

Lập lịch và điều phối toàn bộ pipeline: quyết định khi nào chạy, chạy theo thứ tự nào, chạy lại khi lỗi và cảnh báo. Airflow **không** thực hiện tính toán nặng; các task chỉ gọi hàm trong các package nghiệp vụ và gửi việc nặng lên cụm Dask.

**Đầu vào và đầu ra**

| **Đầu vào** | **Đầu ra** |
| --- | --- |
| • Định nghĩa DAG (mã Python trong thư mục dags/)<br>• Lịch chạy, sự kiện Asset từ các module<br>• Lệnh kích hoạt thủ công qua giao diện, REST API của Airflow hoặc từ M6 | • Các lần chạy DAG và trạng thái từng task<br>• Log, chỉ số thời gian chạy<br>• Cảnh báo khi lỗi hoặc chạy quá thời gian<br>• Sự kiện Asset kích hoạt DAG phía sau |

**Các thành phần**

**Bảng 6. Thành phần của M2**

| **Mã** | **Thành phần** | **Chức năng** |
| --- | --- | --- |
| **M2.1** | Scheduler | Xếp lịch và đưa task vào hàng chờ thực thi |
| **M2.2** | DAG processor | Đọc, phân tích các tệp DAG |
| **M2.3** | API server | Giao diện web và REST API để theo dõi, kích hoạt, chạy lại |
| **M2.4** | Triggerer | Chờ sự kiện bất đồng bộ (ví dụ chờ tệp xuất hiện) mà không chiếm worker |
| **M2.5** | Executor | LocalExecutor ở giai đoạn đầu; chuyển CeleryExecutor hoặc KubernetesExecutor khi cần mở rộng |
| **M2.6** | Metadata DB | CSDL riêng của Airflow trên cùng máy chủ PostgreSQL, tách khỏi CSDL nghiệp vụ |

**Danh sách DAG**

**Bảng 7. Các DAG của hệ thống**

| **DAG** | **Kích hoạt** | **Các bước chính** | **Đầu ra** |
| --- | --- | --- | --- |
| **dag_ingest_oco2** | Hằng ngày | search → download → validate → register | Asset raw_xco2 |
| **dag_ingest_gosat** | Hằng ngày | Như trên, cho ACOS GOSAT và GOSAT-2 | Asset raw_xco2 |
| **dag_ingest_station** | Hằng giờ | fetch → normalize → upsert | Asset raw_station |
| **dag_ingest_aux** | Hằng ngày | Tải ERA5 và dữ liệu phụ trợ khác | Asset raw_aux |
| **dag_process_xco2** | Asset raw_xco2 | qc_filter → subset → grid → write | Asset processed_grid |
| **dag_process_station** | Hằng ngày | Kiểm định, tổng hợp giờ, ngày; ghép với sounding | Asset processed_station |
| **dag_extract_co2** | Asset processed_grid | build_features → inference → postprocess → register | Asset product_xco2 |
| **dag_publish_geonode** | Asset product_xco2 | select → upload → wait → metadata → permissions | Tài nguyên trên GeoNode |
| **dag_train_model** | Thủ công, hằng tháng | build_dataset → train → evaluate → register → promote | Phiên bản mô hình mới |
| **dag_maintenance** | Hằng tuần | Dọn tmp, nén dữ liệu cũ, kiểm tra toàn vẹn | Báo cáo vận hành |

**Quy tắc thiết kế**

- **DAG mỏng:** mỗi task chỉ gọi một hàm trong package ingestion, processing, ml hoặc publisher; logic nghiệp vụ không nằm trong tệp DAG, nhờ đó có thể kiểm thử độc lập với Airflow.
- **Lập lịch theo dữ liệu:** các DAG được nối với nhau bằng Asset, DAG phía sau tự chạy khi dữ liệu phía trước sẵn sàng.
- **Chạy lại an toàn:** retries=3 với giãn cách tăng dần; mọi task idempotent nên có thể chạy lại hoặc backfill.
- **Giới hạn tài nguyên:** dùng pool để giới hạn số kết nối đồng thời tới máy chủ NASA và số job gửi lên Dask.
- **Cảnh báo:** callback khi lỗi gửi thông báo qua email hoặc Telegram, kèm đường dẫn tới log.

## 3.3. M3. Module lưu trữ

**Vai trò**

Lưu trữ toàn bộ dữ liệu của nền tảng theo ba vùng, cung cấp một lớp truy cập dữ liệu dùng chung cho các module khác.

**Đầu vào và đầu ra**

| **Đầu vào** | **Đầu ra** |
| --- | --- |
| • Tệp gốc và dữ liệu trạm từ M1<br>• Dữ liệu trung gian từ M4<br>• Sản phẩm và mô hình từ M5<br>• Trạng thái publish từ M7 | • Dữ liệu cho M4 xử lý, M5 huấn luyện và suy luận<br>• Dữ liệu cho M6 phục vụ truy vấn, tile<br>• Sản phẩm cho M7 publish |

### 3.3.1. Object storage

> **Quyết định thiết kế về object storage.** Sơ đồ kiến trúc dùng MinIO. Tuy nhiên MinIO đã ngừng phát hành Docker image và bản dựng sẵn cho bản Community từ tháng 10/2025, và chuyển kho mã nguồn sang chế độ bảo trì (maintenance mode) từ tháng 12/2025. Vì vậy hệ thống chỉ giao tiếp với object storage qua **S3 API** (thư viện fsspec, s3fs, boto3), không dùng tính năng riêng của MinIO. Có thể dùng MinIO (image do cộng đồng dựng) hoặc chọn một giải pháp tương thích S3 còn được phát triển tích cực như SeaweedFS, Garage hay Ceph RGW mà không phải sửa mã nguồn.

**Bảng 8. Các bucket**

| **Bucket** | **Nội dung** | **Định dạng** | **Chính sách** |
| --- | --- | --- | --- |
| **raw** | Tệp gốc vệ tinh, dữ liệu phụ trợ gốc | NetCDF4, HDF5, GRIB/NetCDF | Lưu lâu dài, không ghi đè |
| **processed** | Lưới đều, sounding đã lọc, phụ trợ cùng lưới, bảng ghép | Zarr, GeoParquet | Lưu lâu dài, tái tạo được từ raw |
| **products** | Bản đồ XCO2, bản đồ độ bất định | COG | Lưu lâu dài, sao lưu |
| **models** | Artifact của MLflow (mô hình, biểu đồ đánh giá) | Theo MLflow | Lưu lâu dài, sao lưu |
| **tmp** | Tệp đang tải, tệp tạm | Bất kỳ | Tự xóa sau 7 ngày |

**Bảng 9. Lý do chọn định dạng**

| **Định dạng** | **Dùng cho** | **Lý do** |
| --- | --- | --- |
| **NetCDF4/HDF5** | Dữ liệu gốc | Giữ nguyên định dạng của nhà cung cấp để có thể xử lý lại |
| **Zarr** | Lưới đều nhiều chiều (thời gian, vĩ độ, kinh độ) | Phân khối, Dask đọc và ghi song song trực tiếp trên object storage; ghi nối thêm theo trục thời gian |
| **GeoParquet** | Sounding dạng điểm, bảng ghép, bảng đặc trưng | Dạng cột, nén tốt, DuckDB và Dask đọc trực tiếp |
| **COG** | Sản phẩm bản đồ | Đọc từng vùng qua HTTP nên tạo tile nhanh; GeoNode và GeoServer tiếp nhận được |

### 3.3.2. CSDL PostgreSQL + PostGIS + TimescaleDB

Một máy chủ PostgreSQL chứa ba CSDL tách biệt: `co2` (nghiệp vụ), `airflow` (metadata của Airflow) và `mlflow` (theo dõi thí nghiệm). CSDL nghiệp vụ được chia thành các schema `catalog` (danh mục tệp và sản phẩm) và `obs` (dữ liệu quan trắc).

**Bảng 10. Bảng catalog.raw_files**

| **Cột** | **Kiểu** | **Mô tả** |
| --- | --- | --- |
| **id** | bigserial, khóa chính | Định danh |
| **source, product, version** | text | Ví dụ: oco2, OCO2_L2_Lite_FP, 11.2r |
| **file_name, object_key** | text | Tên tệp gốc, đường dẫn trong bucket raw |
| **time_start, time_end** | timestamptz | Phạm vi thời gian của tệp |
| **footprint** | geometry(Polygon, 4326) | Phạm vi không gian (nếu xác định được) |
| **size_bytes, checksum** | bigint, text | Kiểm tra toàn vẹn |
| **status, reject_reason** | text | REGISTERED, REJECTED, PROCESSED; lý do từ chối |
| **ingested_at** | timestamptz | Thời điểm thu nhận |

**Bảng 11. Bảng obs.stations và obs.measurements**

| **Bảng.Cột** | **Kiểu** | **Mô tả** |
| --- | --- | --- |
| **stations.station_id** | text, khóa chính | Mã trạm |
| **stations.name, provider** | text | Tên trạm, đơn vị quản lý |
| **stations.geom** | geometry(Point, 4326) | Vị trí; chỉ mục GiST |
| **stations.active** | boolean | Trạng thái hoạt động |
| **measurements.time** | timestamptz | Thời điểm đo (UTC); cột phân vùng của hypertable |
| **measurements.station_id** | text, khóa ngoại | Mã trạm |
| **measurements.parameter** | text | co, no, no2, nox, o3, so2, pm1, pm2_5, pm10… |
| **measurements.value, unit** | double, text | Giá trị và đơn vị đã chuẩn hóa |
| **measurements.qc_flag** | smallint | 0: hợp lệ; 1: nghi ngờ; 2: loại |

**Bảng 12. Bảng obs.xco2_soundings và catalog.products**

| **Bảng.Cột** | **Kiểu** | **Mô tả** |
| --- | --- | --- |
| **xco2_soundings.time** | timestamptz | Thời điểm đo; hypertable |
| **xco2_soundings.geom** | geometry(Point, 4326) | Vị trí sounding trong AOI |
| **xco2_soundings.xco2, xco2_uncertainty** | real | Giá trị XCO2 (ppm) và độ bất định |
| **xco2_soundings.quality_flag, source, version** | smallint, text | Cờ chất lượng, nguồn, phiên bản |
| **products.id** | bigserial, khóa chính | Định danh sản phẩm |
| **products.product_type** | text | xco2_daily, xco2_monthly, xco2_unc_daily… |
| **products.time, resolution_deg** | date, real | Thời điểm đại diện, độ phân giải lưới |
| **products.model_name, model_version** | text | Mô hình đã dùng để sinh sản phẩm |
| **products.object_key, bbox** | text, geometry | Đường dẫn COG, phạm vi |
| **products.stats** | jsonb | min, max, mean, tỷ lệ ô có dữ liệu gốc |
| **products.geonode_id, publish_status** | integer, text | Định danh trên GeoNode; NOT_SELECTED, PENDING, PUBLISHED, FAILED |

**Chính sách TimescaleDB**

- obs.measurements và obs.xco2_soundings là hypertable, mỗi chunk 7 ngày; nén tự động dữ liệu cũ hơn 30 ngày.
- Continuous aggregate `obs.measurements_hourly`, `obs.measurements_daily` tính sẵn trung bình theo giờ, ngày cho API và CO2 App.
- Chỉ mục: GiST trên cột hình học; (station_id, parameter, time) cho truy vấn chuỗi thời gian.

### 3.3.3. Lớp truy cập dữ liệu dùng chung

Package `storage` là điểm truy cập duy nhất tới object storage và CSDL cho mọi module: cấu hình kết nối, quy ước đường dẫn, hàm đọc, ghi Zarr, GeoParquet, COG và các truy vấn danh mục. Khi thay đổi hạ tầng lưu trữ chỉ cần sửa ở một nơi.

## 3.4. M4. Module xử lý song song

**Vai trò**

Biến dữ liệu thô thành dữ liệu sạch, đồng nhất về không gian và thời gian, sẵn sàng cho mô hình: lọc chất lượng, cắt theo vùng, gộp về lưới đều, đưa dữ liệu phụ trợ về cùng lưới và ghép các nguồn với nhau.

**Đầu vào và đầu ra**

| **Đầu vào** | **Đầu ra** |
| --- | --- |
| • Tệp RAW (qua catalog.raw_files) và dữ liệu trạm<br>• Tham số: AOI, độ phân giải lưới (mặc định 0,1°, cấu hình được), khoảng thời gian, ngưỡng QC<br>• Dữ liệu phụ trợ thô (ERA5…) | • Zarr lưới đều theo ngày: xco2_mean, xco2_std, n_obs, xco2_unc_mean<br>• GeoParquet sounding đã lọc, phân vùng theo nguồn, năm, tháng<br>• Bản ghi obs.xco2_soundings trong AOI<br>• Lưới phụ trợ cùng lưới XCO2<br>• Bảng ghép sounding với dữ liệu trạm và phụ trợ (đầu vào cho M5) |

**Các thành phần**

**Bảng 13. Thành phần của M4**

| **Mã** | **Thành phần** | **Chức năng** |
| --- | --- | --- |
| **M4.1** | Dask cluster | Scheduler và các worker; dashboard theo dõi tác vụ, bộ nhớ |
| **M4.2** | Reader | Đọc lười (lazy) nhiều tệp NetCDF/HDF5 bằng Xarray (engine h5netcdf) qua fsspec, đọc song song trên các worker |
| **M4.3** | QC Filter | Giữ sounding có xco2_quality_flag = 0; loại giá trị ngoài khoảng vật lý hợp lý; giữ lại độ bất định để dùng làm trọng số |
| **M4.4** | Spatial Subsetter | Cắt dữ liệu theo AOI |
| **M4.5** | Gridder | Gộp sounding vào ô lưới theo ngày: trung bình, độ lệch chuẩn, số quan trắc; tổng hợp tuần, tháng |
| **M4.6** | Aux Regridder | Nội suy ERA5 (gió u, v; nhiệt độ; độ cao lớp biên), NDVI, kiểm kê phát thải về cùng lưới và mốc thời gian |
| **M4.7** | Collocator | Ghép sounding với trạm gần nhất (trong bán kính R km, cửa sổ thời gian ±T giờ) và với dữ liệu phụ trợ, tạo bảng đặc trưng |
| **M4.8** | Writer | Ghi Zarr (nối thêm theo trục thời gian), GeoParquet phân vùng, hypertable; cập nhật trạng thái catalog.raw_files |

**Quy tắc thiết kế**

- **Phân khối (chunk) Zarr:** time = 1 ngày; lat, lon theo khối khoảng 256 × 256 ô (điều chỉnh theo độ phân giải) để cân bằng giữa số tệp và kích thước khối.
- **Tính toán vector hóa:** dùng phép toán trên mảng của Xarray, Dask; tránh vòng lặp Python trên từng sounding.
- **Phân vai rõ ràng:** Dask cho tính toán mảng và xử lý song song; DuckDB cho truy vấn phân tích trên GeoParquet (thống kê, tạo tập huấn luyện), không thay thế Dask.
- **Truy vết:** mỗi tập dữ liệu ghi thuộc tính (attrs) nguồn, phiên bản, tham số QC, độ phân giải, thời điểm xử lý.
- **Lưới sau bước này vẫn thưa:** nhiều ô không có quan trắc do quỹ đạo và mây; đây chính là bài toán mà M5 giải quyết.

**Xử lý lỗi**

**Bảng 14. Xử lý lỗi của M4**

| **Tình huống** | **Cách xử lý** |
| --- | --- |
| Worker hết bộ nhớ | Giảm kích thước chunk hoặc số tệp mỗi lô; Dask tự khởi động lại worker; task được Airflow chạy lại |
| Một tệp đọc lỗi trong lô | Ghi nhận tệp lỗi, xử lý các tệp còn lại, đánh dấu tệp lỗi để kiểm tra |
| Ghi Zarr bị gián đoạn | Ghi theo vùng (region) của ngày tương ứng nên chạy lại chỉ ghi đè đúng ngày đó |

## 3.5. M5. Module chiết xuất CO2

**Vai trò**

Lấp đầy các khoảng trống của dữ liệu vệ tinh để sinh **bản đồ XCO2 liên tục** kèm **bản đồ độ bất định**, bằng các phương pháp nội suy, học máy và học sâu. Module gồm hai luồng: huấn luyện (chạy khi cần cập nhật mô hình) và suy luận (chạy định kỳ để sinh sản phẩm).

**Đầu vào và đầu ra**

| **Đầu vào** | **Đầu ra** |
| --- | --- |
| • Lưới XCO2 thưa (Zarr) và sounding đã lọc<br>• Dữ liệu phụ trợ cùng lưới, bảng ghép<br>• Mô hình champion từ MLflow (luồng suy luận)<br>• Cấu hình thí nghiệm (luồng huấn luyện) | • Bản đồ XCO2 liên tục dạng COG (ngày, tháng)<br>• Bản đồ độ bất định dạng COG<br>• Bản ghi catalog.products và sự kiện Asset product_xco2<br>• Chỉ số đánh giá, artifact mô hình trong MLflow |

**Các thành phần**

**Bảng 15. Thành phần của M5**

| **Mã** | **Thành phần** | **Chức năng** |
| --- | --- | --- |
| **M5.1** | Feature Builder | Tạo đặc trưng: tọa độ, ngày trong năm, XCO2 lân cận, ERA5 (gió, nhiệt độ, độ cao lớp biên), NDVI, kiểm kê phát thải, độ cao địa hình, chỉ tiêu trạm gần nhất |
| **M5.2** | Model Zoo | Các mô hình cùng giao diện fit() và predict(): nội suy (IDW, Kriging); học máy (Random Forest, XGBoost hoặc LightGBM); học sâu (U-Net lấp đầy ảnh, ConvLSTM không gian–thời gian) |
| **M5.3** | Trainer | Chia dữ liệu theo khối không gian và thời gian để tránh rò rỉ thông tin; tối ưu siêu tham số |
| **M5.4** | Evaluator | Tính RMSE, MAE, R², độ lệch; so sánh với baseline nội suy; đánh giá trên sounding được giữ lại; đối chiếu với trạm TCCON trong khu vực nếu có dữ liệu |
| **M5.5** | Model Registry | MLflow lưu tham số, chỉ số, artifact; gắn nhãn phiên bản champion |
| **M5.6** | Inference Engine | Tải mô hình champion, suy luận theo khối trên Dask (CPU) hoặc worker GPU |
| **M5.7** | Post-processor | Cắt theo ranh giới, gán nodata, ghi COG (EPSG:4326, ô 512 × 512, ảnh tổng quan, nén DEFLATE), gắn metadata |
| **M5.8** | Product Registrar | Ghi catalog.products, phát sự kiện Asset product_xco2 |

**Quy tắc thiết kế**

- **Bắt đầu từ baseline:** nội suy (IDW, Kriging) là mốc so sánh; mô hình học máy, học sâu chỉ có giá trị khi vượt baseline trên cùng tập kiểm tra.
- **Thăng hạng có điều kiện:** mô hình mới chỉ trở thành champion khi vượt champion hiện tại theo RMSE trên cùng tập kiểm tra cố định.
- **Truy vết sản phẩm:** mỗi bản đồ ghi model_name, model_version và phiên bản dữ liệu đầu vào.
- **Độ bất định là bắt buộc:** mỗi bản đồ XCO2 đi kèm bản đồ độ bất định (ví dụ từ phương sai Kriging, quantile regression hoặc ensemble).
- **Vai trò dữ liệu trạm:** các trạm mặt đất đo CO, NO, NO2, NOx, O3, SO2, bụi mịn, không đo CO2 trực tiếp, nên được dùng làm đặc trưng phụ trợ (chỉ thị nguồn phát thải đốt nhiên liệu), không dùng làm nhãn kiểm định XCO2.

## 3.6. M6. Module dịch vụ API

**Vai trò**

Là cửa ngõ duy nhất để bên ngoài truy cập dữ liệu của nền tảng: cung cấp dữ liệu cho hệ thống bên ngoài và CO2 App, sinh tile bản đồ từ COG, và cung cấp chức năng quản trị (kích hoạt pipeline, publish thủ công).

**Đầu vào và đầu ra**

| **Đầu vào** | **Đầu ra** |
| --- | --- |
| • Yêu cầu HTTP từ CO2 App, hệ thống bên ngoài, quản trị viên<br>• Dữ liệu từ CSDL và object storage<br>• Trạng thái pipeline từ REST API của Airflow | • JSON, GeoJSON, CSV<br>• Tile bản đồ PNG từ COG<br>• Liên kết tải COG có thời hạn (presigned URL)<br>• Lệnh kích hoạt DAG gửi tới Airflow |

**Các thành phần**

**Bảng 16. Thành phần của M6**

| **Mã** | **Thành phần** | **Chức năng** |
| --- | --- | --- |
| **M6.1** | Routers /api/v1 | Định nghĩa endpoint theo nhóm: stations, xco2, products, tiles, admin |
| **M6.2** | Auth | API key cho hệ thống bên ngoài; JWT (OAuth2) cho người dùng CO2 App và quản trị |
| **M6.3** | Service layer | Logic nghiệp vụ: kiểm tra tham số, giới hạn phạm vi truy vấn, định dạng kết quả |
| **M6.4** | Data access | Truy vấn bất đồng bộ (SQLAlchemy async, asyncpg); đọc object storage qua package storage |
| **M6.5** | Tile service | TiTiler gắn vào ứng dụng FastAPI, đọc trực tiếp COG trong bucket products để sinh tile |
| **M6.6** | Cache | Redis (tùy chọn) cho truy vấn danh mục, tile được dùng nhiều |
| **M6.7** | Admin | Gọi REST API của Airflow để kích hoạt DAG, xem trạng thái; publish thủ công qua M7 |

**Danh sách endpoint chính**

**Bảng 17. Endpoint của API phiên bản 1**

| **Phương thức, đường dẫn** | **Mô tả** | **Kết quả** |
| --- | --- | --- |
| GET /api/v1/stations | Danh sách trạm, lọc theo bbox, nhà cung cấp | GeoJSON |
| GET /api/v1/stations/{id}/measurements | Chuỗi thời gian theo chỉ tiêu, khoảng thời gian, mức tổng hợp (giờ, ngày) | JSON, CSV |
| GET /api/v1/xco2/soundings | Sounding đã lọc theo bbox, thời gian, nguồn | GeoJSON, GeoParquet |
| GET /api/v1/products | Danh mục sản phẩm theo loại, thời gian | JSON |
| GET /api/v1/products/{id} | Metadata sản phẩm, liên kết tải COG, liên kết GeoNode | JSON |
| GET /api/v1/products/{id}/point | Giá trị XCO2 và độ bất định tại một điểm | JSON |
| GET /api/v1/products/timeseries | Chuỗi thời gian XCO2 tại một điểm từ các sản phẩm | JSON, CSV |
| GET /api/v1/tiles/{product_id}/{z}/{x}/{y}.png | Tile bản đồ với thang màu cấu hình | PNG |
| GET /api/v1/admin/pipelines | Trạng thái các DAG gần nhất (quản trị) | JSON |
| POST /api/v1/admin/products/{id}/publish | Publish thủ công một sản phẩm sang GeoNode (quản trị) | JSON |

**Quy tắc thiết kế**

- Đánh phiên bản trong đường dẫn (/api/v1) để thay đổi không phá vỡ ứng dụng đang dùng.
- Giới hạn kích thước truy vấn (bbox, khoảng thời gian, số bản ghi) và phân trang; giới hạn tần suất theo API key.
- Tài liệu OpenAPI tự sinh tại /docs là hợp đồng giao tiếp với CO2 App và hệ thống bên ngoài.
- Không truyền raster lớn qua JSON: bản đồ phục vụ bằng tile hoặc liên kết tải COG.

## 3.7. M7. Module GeoNode Publisher

**Vai trò**

Đưa các sản phẩm được chọn sang GeoNode để công bố, lập danh mục và chia sẻ. Đây là **điểm tích hợp duy nhất** giữa hai hệ thống, giao tiếp hoàn toàn qua REST API của GeoNode. Mã của Publisher nằm trong package publisher, được gọi tự động bởi dag_publish_geonode và gọi thủ công qua endpoint quản trị của M6.

**Đầu vào và đầu ra**

| **Đầu vào** | **Đầu ra** |
| --- | --- |
| • Sự kiện Asset product_xco2 và bản ghi catalog.products<br>• Tệp COG trong bucket products<br>• Tài khoản dịch vụ trên GeoNode (token), cấu hình chính sách publish | • Tài nguyên dataset raster trên GeoNode, có metadata và quyền truy cập<br>• geonode_id và publish_status cập nhật trong catalog.products<br>• Log publish |

**Các bước publish**

**Bảng 18. Trình tự publish một sản phẩm**

| **Bước** | **Thao tác** | **API GeoNode (tham khảo)** |
| --- | --- | --- |
| **1** | Chọn sản phẩm cần publish theo chính sách | Không gọi GeoNode |
| **2** | Tải COG lên GeoNode | POST /api/v2/uploads/upload (base_file) |
| **3** | Theo dõi tiến trình import đến khi hoàn tất | GET /api/v2/executionrequest/{id} |
| **4** | Cập nhật metadata: tiêu đề, tóm tắt, từ khóa, phạm vi thời gian, danh mục | PATCH /api/v2/datasets/{pk} hoặc PUT /api/v2/datasets/{pk}/metadata (ISO 19115) |
| **5** | Thiết lập quyền xem, tải theo người dùng, nhóm | /api/v2/resources/{pk}/permissions |
| **6** | Lưu geonode_id, cập nhật publish_status = PUBLISHED | Không gọi GeoNode |

> Đường dẫn API ở bảng trên lấy theo tài liệu REST API v2 của GeoNode 4.x. Cần kiểm tra lại với phiên bản GeoNode thực tế triển khai (GeoNode 5 đã gộp importer vào lõi) trước khi cài đặt.

**Chính sách publish**

- **Không publish toàn bộ bản đồ ngày.** Mỗi lần upload tạo một tài nguyên trên GeoNode; publish hằng ngày sẽ làm danh mục phình to. Mặc định chỉ publish bản đồ trung bình tháng và bản đồ ngày gần nhất (cấu hình được). Chuỗi ngày đầy đủ được phục vụ qua CO2 App và API.
- **Đặt tên thống nhất:** ví dụ “XCO2 trung bình tháng 11/2026 – mô hình v1.2”; danh mục ISO “climatologyMeteorologyAtmosphere”; từ khóa XCO2, CO2, OCO-2, Việt Nam.
- **Tài khoản dịch vụ riêng:** Publisher dùng một tài khoản GeoNode chỉ có quyền tạo, sửa tài nguyên của chính nó.

**Xử lý lỗi**

**Bảng 19. Xử lý lỗi của M7**

| **Tình huống** | **Cách xử lý** |
| --- | --- |
| Upload thất bại | Thử lại có giãn cách; vẫn lỗi thì publish_status = FAILED và cảnh báo |
| Import lỗi giữa chừng | Xóa tài nguyên dở dang (DELETE /api/v2/resources/{pk}/delete), đánh dấu FAILED |
| GeoNode tạm ngừng hoạt động | Sản phẩm giữ trạng thái PENDING và được publish khi GeoNode hoạt động lại. Pipeline xử lý không bị ảnh hưởng: đây là lợi ích trực tiếp của việc tách hai hệ thống |

## 3.8. M8. CO2 App

**Vai trò**

Ứng dụng web chuyên biệt cho nghiệp vụ giám sát CO2, bổ sung cho GeoNode ở những chức năng mà một GeoCMS không hướng tới: thanh trượt thời gian trên chuỗi bản đồ ngày, biểu đồ chuỗi thời gian tại điểm, so sánh nhiều thời điểm.

**Đầu vào và đầu ra**

| **Đầu vào** | **Đầu ra** |
| --- | --- |
| • Dữ liệu và tile từ API M6<br>• Thông tin đăng nhập người dùng | • Giao diện bản đồ, biểu đồ cho người dùng<br>• Tệp dữ liệu tải về (COG, CSV) |

**Bảng 20. Chức năng của CO2 App**

| **Chức năng** | **Mô tả** | **Endpoint sử dụng** |
| --- | --- | --- |
| **Bản đồ XCO2 theo thời gian** | Thanh trượt ngày, tháng; chú giải; điều chỉnh độ trong suốt | /products, /tiles |
| **Lớp độ bất định** | Bật, tắt lớp độ bất định tương ứng | /tiles |
| **Lớp sounding gốc** | Điểm đo vệ tinh, lọc theo nguồn và chất lượng | /xco2/soundings |
| **Trạm quan trắc** | Bản đồ trạm, cửa sổ thông tin, biểu đồ chuỗi thời gian theo chỉ tiêu | /stations, /stations/{id}/measurements |
| **Truy vấn điểm** | Nhấp vào bản đồ để xem chuỗi thời gian XCO2 tại điểm | /products/timeseries |
| **So sánh thời điểm** | Chia đôi màn hình để so sánh hai thời điểm | /tiles |
| **Tải dữ liệu** | Tải COG, CSV theo lựa chọn | /products/{id} |
| **Liên kết GeoNode** | Mở tài nguyên tương ứng trên GeoNode để xem metadata, chia sẻ | /products/{id} |
| **Trạng thái hệ thống** | Xem trạng thái pipeline (quản trị viên) | /admin/pipelines |

Công nghệ đề xuất: React, MapLibre GL JS cho bản đồ, ECharts cho biểu đồ; build thành web tĩnh phục vụ qua reverse proxy.

## 3.9. Thành phần xuyên suốt

**Bảng 21. Giám sát, bảo mật, sao lưu, chất lượng**

| **Hạng mục** | **Thiết kế** |
| --- | --- |
| **Giám sát** | Prometheus thu thập chỉ số máy chủ, PostgreSQL, Dask, FastAPI, Airflow; Grafana hiển thị và cảnh báo (CPU, RAM, dung lượng, DAG lỗi, độ trễ API) |
| **Log** | Mọi container ghi log ra stdout; có thể bổ sung Loki để tìm kiếm log tập trung |
| **Bảo mật** | HTTPS tại reverse proxy; mật khẩu, token lưu trong biến môi trường hoặc Docker secrets, không đưa vào mã nguồn; CSDL, object storage, Dask chỉ mở trong mạng nội bộ; tài khoản dịch vụ quyền tối thiểu |
| **Sao lưu** | CSDL sao lưu hằng ngày (pg_dump hoặc pgBackRest); sao lưu bucket products, models; bucket raw có thể tải lại từ nguồn nhưng tốn thời gian nên cũng nên sao lưu |
| **Chất lượng mã** | Kiểm thử đơn vị cho QC, gộp lưới, đặc trưng; kiểm thử tích hợp cho DAG; CI tự động build image và chạy kiểm thử |

# 4. Luồng xử lý một chu kỳ hằng ngày

Bảng dưới mô tả đường đi của dữ liệu trong một chu kỳ, từ khi nhà cung cấp phát hành dữ liệu mới đến khi kết quả xuất hiện trên CO2 App và GeoNode.

**Bảng 22. Chu kỳ xử lý hằng ngày**

| **Bước** | **Module** | **Đầu vào** | **Xử lý** | **Đầu ra** |
| --- | --- | --- | --- | --- |
| **1** | M2 → M1 | Lịch hằng ngày | dag_ingest_oco2 tìm và tải tệp mới | Tệp RAW, catalog.raw_files |
| **2** | M1 | Tệp tạm | Kiểm tra, đăng ký | Asset raw_xco2 |
| **3** | M2 → M4 | Asset raw_xco2 | dag_process_xco2: lọc QC, cắt AOI, gộp lưới | Zarr ngày mới, sounding trong AOI |
| **4** | M2 → M5 | Asset processed_grid | dag_extract_co2: đặc trưng, suy luận, hậu xử lý | COG XCO2 và độ bất định |
| **5** | M5 | COG | Đăng ký sản phẩm | catalog.products, Asset product_xco2 |
| **6** | M6 | catalog.products, COG | Phục vụ danh mục, tile | CO2 App và hệ thống ngoài có dữ liệu mới |
| **7** | M2 → M7 | Asset product_xco2 | dag_publish_geonode theo chính sách | Tài nguyên mới trên GeoNode (nếu được chọn) |

# 5. Thiết kế triển khai

## 5.1. Sơ đồ triển khai

![Hai stack triển khai độc lập, chỉ kết nối qua REST API của GeoNode](images/deploy.png)

*Hình 3. Hai stack triển khai độc lập, chỉ kết nối qua REST API của GeoNode*

## 5.2. Danh sách dịch vụ

**Bảng 23. Dịch vụ của stack nền tảng**

| **Dịch vụ** | **Công nghệ** | **Ghi chú** |
| --- | --- | --- |
| **reverse-proxy** | Nginx hoặc Traefik | HTTPS, định tuyến tới API, CO2 App, giao diện Airflow |
| **postgres** | PostgreSQL + PostGIS + TimescaleDB | Ba CSDL: co2, airflow, mlflow |
| **object-storage** | Dịch vụ tương thích S3 | Các bucket raw, processed, products, models, tmp |
| **airflow-*** | Airflow 3.x: api-server, scheduler, dag-processor, triggerer | LocalExecutor ở giai đoạn đầu |
| **dask-scheduler, dask-worker** | Dask distributed | Tăng số dask-worker khi cần |
| **gpu-worker** | Dask worker có GPU, PyTorch | Tùy chọn, cho huấn luyện và suy luận học sâu |
| **mlflow** | MLflow tracking server | Backend: PostgreSQL; artifact: bucket models |
| **api** | FastAPI + TiTiler | Uvicorn, nhiều worker |
| **co2-app** | Web tĩnh (React) | Phục vụ qua reverse proxy |
| **prometheus, grafana** | Giám sát | Kèm các exporter |

Stack GeoNode dùng bản triển khai Docker chính thức, không chỉnh sửa, có lịch nâng cấp riêng.

## 5.3. Môi trường và cấu hình phần cứng

> Cấu hình dưới đây là ước lượng ban đầu, cần hiệu chỉnh sau giai đoạn 2 khi đã đo được dung lượng và thời gian xử lý thực tế.

**Bảng 24. Cấu hình gợi ý**

| **Môi trường** | **Cấu hình** | **Ghi chú** |
| --- | --- | --- |
| **Phát triển** | 1 máy: 8 vCPU, 32 GB RAM, SSD 500 GB | Docker Compose; dữ liệu mẫu vài tháng |
| **Vận hành: máy xử lý** | 16 vCPU, 64 GB RAM, 2 TB lưu trữ | Toàn bộ stack nền tảng |
| **Vận hành: máy GPU** | GPU ≥ 16 GB VRAM | Chỉ cần khi huấn luyện học sâu; có thể dùng tạm máy phòng thí nghiệm hoặc dịch vụ đám mây |
| **Vận hành: GeoNode** | 4 vCPU, 16 GB RAM | Máy riêng hoặc dùng chung máy xử lý ở giai đoạn đầu |

## 5.4. Chiến lược mở rộng

**Bảng 25. Khi nào mở rộng và mở rộng thế nào**

| **Dấu hiệu** | **Hành động** |
| --- | --- |
| Xử lý lịch sử nhiều năm chậm, hàng đợi Dask dài | Thêm dask-worker trên cùng máy hoặc máy mới |
| Huấn luyện học sâu chậm | Bổ sung gpu-worker |
| Dung lượng object storage gần đầy | Mở rộng ổ đĩa hoặc thêm node lưu trữ (giải pháp S3 phân tán) |
| API chậm khi nhiều người dùng | Tăng số worker của API, bật cache Redis, thêm bản sao đọc PostgreSQL |
| Số lượng DAG, task lớn | Chuyển Airflow sang CeleryExecutor hoặc KubernetesExecutor |
| Cần độ sẵn sàng cao | Chuyển từ Docker Compose sang Kubernetes |

# 6. Yêu cầu phi chức năng và tiêu chí nghiệm thu

> Các chỉ tiêu dưới đây là mục tiêu đề xuất, dùng làm căn cứ nghiệm thu và được điều chỉnh sau khi có số liệu đo thực tế.

**Bảng 26. Chỉ tiêu chất lượng đề xuất**

| **Tiêu chí** | **Chỉ tiêu** | **Cách kiểm tra** |
| --- | --- | --- |
| **Độ trễ dữ liệu** | Dữ liệu mới được thu nhận trong ≤ 24 giờ kể từ khi nhà cung cấp phát hành | So sánh thời điểm phát hành và ingested_at |
| **Độ tin cậy pipeline** | ≥ 95% lần chạy DAG thành công mỗi tháng (sau chạy lại tự động) | Thống kê từ Airflow |
| **Idempotent** | Chạy lại bất kỳ DAG nào không sinh dữ liệu trùng | Kiểm thử chạy lại hai lần cùng tham số |
| **Khả năng mở rộng** | Thời gian xử lý giảm rõ rệt khi tăng số worker | Đo với 1, 2, 4, 8 worker trên cùng bộ dữ liệu |
| **Hiệu năng API** | Truy vấn danh mục p95 ≤ 500 ms; chuỗi thời gian 1 trạm, 1 năm ≤ 2 s | Kiểm thử tải (ví dụ Locust, k6) |
| **Chất lượng mô hình** | Mô hình champion có RMSE thấp hơn baseline nội suy trên tập kiểm tra | Báo cáo từ MLflow |
| **Cô lập lỗi** | GeoNode ngừng không làm dừng pipeline; pipeline lỗi không ảnh hưởng GeoNode | Kiểm thử bằng cách tắt từng stack |
| **Sao lưu, khôi phục** | Khôi phục được CSDL từ bản sao lưu gần nhất | Diễn tập khôi phục |

# 7. Lộ trình triển khai

Lộ trình dưới đây giả định một người thực hiện toàn thời gian, tổng khoảng 26 tuần, và cần điều chỉnh theo thực tế. Nguyên tắc chính: **làm một nguồn dữ liệu chạy trọn luồng trước, mở rộng sau**, và có **bản MVP chạy từ đầu đến cuối vào tuần 11** để trình diễn và kiểm chứng kiến trúc sớm.

![Lộ trình triển khai theo tuần](images/gantt.png)

*Hình 4. Lộ trình triển khai theo tuần*

**Bảng 27. Chi tiết các giai đoạn**

| **Giai đoạn** | **Nội dung chính** | **Sản phẩm** | **Tiêu chí hoàn thành** |
| --- | --- | --- | --- |
| **GĐ0. Chuẩn bị**<br>**(T1–T2)** | Tạo kho mã nguồn theo cấu trúc Phụ lục A; Docker Compose khung; tài khoản NASA Earthdata; chốt AOI, độ phân giải lưới, danh sách trạm | Môi trường phát triển | Toàn bộ dịch vụ lõi khởi động được bằng một lệnh |
| **GĐ1. Lưu trữ, thu nhận, điều phối**<br>**(T3–T6)** | M3: schema CSDL, bucket, package storage; M1: connector OCO-2 và trạm; M2: dag_ingest_oco2, dag_ingest_station | Pipeline thu nhận tự động | Backfill được 1 năm dữ liệu OCO-2; DAG hằng ngày chạy ổn định 1 tuần liên tục |
| **GĐ2. Xử lý song song**<br>**(T7–T9)** | M4: QC, cắt AOI, gộp lưới, Zarr; dag_process_xco2; đo thời gian xử lý theo số worker | Lưới XCO2 ngày, tháng | Sinh lưới cho 1 năm dữ liệu; có số liệu đo khả năng mở rộng |
| **GĐ3. Lát cắt dọc MVP**<br>**(T10–T11)** | Nội suy IDW hoặc Kriging → COG → catalog.products; API tối thiểu; publish bản đồ tháng sang GeoNode | Bản MVP chạy trọn luồng | Bản đồ XCO2 tháng hiển thị trên GeoNode, sinh tự động từ dữ liệu NASA. Trình diễn cho thầy |
| **GĐ4. Mô hình AI và MLOps**<br>**(T12–T17)** | dag_ingest_aux; M5: đặc trưng, học máy, học sâu; MLflow; đánh giá theo khối không gian–thời gian; bổ sung GOSAT, GOSAT-2 | Mô hình champion, bản đồ ngày kèm độ bất định | Champion vượt baseline nội suy theo RMSE |
| **GĐ5. API hoàn chỉnh và CO2 App**<br>**(T15–T20)** | Toàn bộ endpoint, xác thực, tile; CO2 App với các chức năng ở mục 3.8 | API v1, CO2 App | Đủ chức năng; đạt chỉ tiêu hiệu năng API |
| **GĐ6. Tích hợp GeoNode và vận hành**<br>**(T21–T22)** | Hoàn thiện Publisher (metadata, quyền, chính sách); Prometheus, Grafana; sao lưu | Hệ thống vận hành được | Kiểm thử cô lập lỗi đạt; diễn tập khôi phục đạt |
| **GĐ7. Đo kiểm, hoàn thiện**<br>**(T23–T26)** | Thực hiện kế hoạch đo kiểm của tài liệu đề xuất; so sánh với phương án cũ; viết báo cáo | Báo cáo đánh giá | Có số liệu định lượng cho các tiêu chí ở mục 6 |

## 7.1. Rủi ro của lộ trình

**Bảng 28. Rủi ro và biện pháp**

| **Rủi ro** | **Biện pháp** |
| --- | --- |
| Đăng ký, truy cập dữ liệu GOSAT-2 mất thời gian | Bắt đầu với OCO-2 (truy cập mở qua NASA Earthdata); bổ sung GOSAT-2 ở GĐ4 |
| Mô hình học sâu không vượt được học máy | Sản phẩm vẫn sinh được từ mô hình tốt nhất hiện có; học sâu là phần mở rộng, không chặn tiến độ |
| Thiếu GPU | Dùng mô hình nhẹ, huấn luyện trên dịch vụ đám mây hoặc máy phòng thí nghiệm theo đợt |
| Mất thời gian làm quen Airflow, Dask | MVP ở tuần 11 buộc phải làm quen sớm; dùng ví dụ, tài liệu chính thức |
| Thay đổi API của GeoNode giữa các phiên bản | Toàn bộ tích hợp nằm trong một package publisher, có kiểm thử riêng |
| Object storage (MinIO) không còn được phát triển tích cực | Chỉ dùng S3 API; có thể thay giải pháp khác mà không sửa mã |

# Phụ lục A. Cấu trúc mã nguồn

Mã nguồn tổ chức thành một kho (monorepo), mỗi module là một package Python độc lập, có thể kiểm thử mà không cần Airflow.

```text
co2-platform/
├── storage/          # M3: kết nối CSDL, object storage, quy ước đường dẫn
├── ingestion/        # M1: connectors/, validators/, normalizers/
├── processing/       # M4: qc.py, subset.py, gridding.py, collocation.py
├── ml/               # M5: features/, models/, training/, inference/
├── publisher/        # M7: geonode_client.py, policy.py
├── api/              # M6: routers/, services/, schemas/, main.py
├── dags/             # M2: các DAG mỏng, chỉ gọi hàm trong package
├── web/              # M8: CO2 App (React)
├── deploy/           # docker-compose.yml, cấu hình, giám sát
├── tests/            # kiểm thử đơn vị, tích hợp
└── docs/             # tài liệu thiết kế, hướng dẫn vận hành
```

# Phụ lục B. Quy ước đường dẫn trên object storage

```text
raw/oco2/v11.2r/2026/11/30/<tên tệp gốc>.nc4
raw/gosat2/<phiên bản>/2026/11/30/<tên tệp gốc>.h5
raw/era5/2026/11/30/era5_<biến>.nc
processed/grid/xco2_daily_0p1deg.zarr
processed/grid/aux_daily_0p1deg.zarr
processed/soundings/source=oco2/year=2026/month=11/part-0.parquet
processed/training/collocated_v1/part-0.parquet
products/xco2/daily/2026/11/xco2_20261130_m1.2.tif
products/xco2/daily/2026/11/xco2unc_20261130_m1.2.tif
products/xco2/monthly/2026/xco2_202611_m1.2.tif
models/<mlflow experiment>/<run id>/artifacts/...
```

# Phụ lục C. Tài liệu tham khảo

[1] NASA GES DISC. OCO-2 Level 2 bias-corrected XCO2 and other select fields from the full-physics retrieval aggregated as daily files, Retrospective processing V11.2r (OCO2_L2_Lite_FP). https://disc.gsfc.nasa.gov

[2] OCO-2/OCO-3 Data User's Guide và OCO-2 L2 Data Quality Statement v11.2. https://docserver.gesdisc.eosdis.nasa.gov/public/project/OCO/

[3] Apache Airflow Documentation (3.x). https://airflow.apache.org/docs/

[4] Dask Documentation. https://docs.dask.org

[5] Xarray Documentation. https://docs.xarray.dev

[6] TimescaleDB Documentation. https://docs.timescale.com

[7] MLflow Documentation. https://mlflow.org/docs/latest/

[8] TiTiler Documentation. https://developmentseed.org/titiler/

[9] GeoNode Documentation – API usage examples. https://docs.geonode.org

[10] MinIO GitHub repository (thông báo maintenance mode). https://github.com/minio/minio
