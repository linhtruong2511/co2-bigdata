# Phân hệ Xử lý dữ liệu CO2 (Admin → "Xử lý dữ liệu CO2")

Đưa quy trình xử lý trong báo cáo tổng kết đề tài TNMT.ĐL.2025.09.01 vào WebGIS. Mã chuyển từ các
script nghiên cứu `missing_data_benchmark.py`, `main_v2.py`, `bai_bao2_bo_sung.py`, `dl_xco2_baocao.py`,
`xco2_thuc_nghiem_mo_rong.py`. Tham số được giữ nguyên để kết quả khớp với báo cáo.

## Quy trình (5 tab trên giao diện `/co2/admin/processing`)

| Bước | Tác vụ (API) | Nội dung |
|---|---|---|
| 1 | — | Nạp dữ liệu: trạm theo giờ, toạ độ trạm, CO2 đo bằng máy cầm tay, XCO2 (GOSAT/GOSAT-2/OCO-2), ranh giới vùng |
| 2 | `imputation_benchmark` | Đánh giá 11 phương pháp khôi phục dữ liệu thiếu (7 kịch bản MCAR/Block), bảng MAE/RMSE/NMAE |
| 2 | `imputation_run` | Điền khoảng thiếu thật; mô hình BRITS/SAITS được lưu và dùng lại (pretrained) |
| 3 | `co_model_train`, `co_to_co2` | Mô hình CO→CO2 (log-tuyến tính), QC CO trạm, CO2 theo trạm × kỳ |
| 4 | `xco2_model_train`, `xco2_to_co2` | RF / LR / MLP / ResMLP / FT-Transformer; áp dụng cho vùng nghiên cứu hoặc khu vực bất kỳ |
| 5 | `co2_map` | Nội suy IDW/Kriging, lớp XCO2 hiệu chỉnh mức nền, kiểm định LOSO, xuất GeoTIFF + PNG |

Các tác vụ chạy nền trong tiến trình riêng (`python -m processing.runner <id>`), theo dõi tiến độ trên giao diện.

## Thư mục dữ liệu (trong `co2_data/` trên máy host)

```
co2_data/processing/
  inputs/stations/        CSV TEDP: stationCode, getTime, CO, NO2, O3, SO2 (µg/m³)
  inputs/station_meta/    stationCode, latitude, longtitude
  inputs/ground_mobile/   STT, lon, lat, CO, co2, T, RH, WS, Thời gian, Ngày tháng
  inputs/xco2/            source, time, latitude, longitude, xco2, quality_flag
  inputs/regions/         .shp/.shx/.dbf/.prj hoặc .geojson
  models/                 mô hình đã huấn luyện (meta.json + file mô hình)
  jobs/<mã tác vụ>/       job.json, log.txt, kết quả (CSV, GeoJSON, GeoTIFF, PNG)
```

Ngoài file, dữ liệu trạm còn lấy được trực tiếp từ CSDL (`co2_station_measurements`) và XCO2 lấy từ Parquet Lake.

## Đối chiếu với báo cáo (dữ liệu CodeNew, đã kiểm tra)

- XCO2→CO2, Random Forest, R² kiểm định: 0,241 / −0,381 / −0,202 / 0,084, khớp Bảng 4.
- 463 điểm ảnh XCO2 của 4 quý, 289 điểm (62,4%) nằm ngoài khoảng huấn luyện, khớp mục 3 của tóm tắt học sâu.
- Bản đồ LOSO (72 lượt trạm–quý), RMSE: chỉ trạm 65,5; thêm XCO2 thô 65,3; thêm XCO2 đã hiệu chỉnh mức nền 60,5 ppm, khớp Bảng B2.

## Cài đặt

Image `co2-service` cài thêm scikit-learn, xgboost, pykrige, pyshp, matplotlib, cùng PyTorch CPU và PyPOTS
(build-arg `INSTALL_DL=true`, mặc định). Build lại bằng `docker compose up -d --build co2-service nginx`.
