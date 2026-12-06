# Thiết kế: nhập dữ liệu trạm (mục G) – nhập một lần, hai bước, lưu lai

> Đã được người dùng duyệt 2026-12-06 (xem quyết định trong [../../session.md](../../session.md)). Kế hoạch cài đặt: [../plans/2026-12-06-station-data-import.md](../plans/2026-12-06-station-data-import.md).

## Mục đích

Nền tảng quản lý có sẵn (`legacy/co2_app` + `legacy/co2_frontend`) nội suy CO2 từ dữ liệu trạm và sẽ lấy dữ liệu qua API của pipeline mới. G đưa dữ liệu trạm vào pipeline như dữ liệu chính thức: RAW bất biến, chuẩn hóa lại được, truy vết được.

## Dữ liệu đầu vào (đã kiểm 2026-12-06)

- Đúng **10 CSV số đo** trong `stations/`, tất cả ở Quảng Ninh, ~71 nghìn dòng theo giờ, 2025-01-01 → 2026-03-31; cố định, không có nguồn cập nhật.
- **1 CSV danh mục** (`Du_lieu_Tram_Full_fixed (1).csv`): 121 trạm, 31 tỉnh, 120 trạm có tọa độ; cột `stationId` bị Excel làm hỏng (`2.85E+28`) nên khóa là `stationCode`; cột kinh độ viết sai là `longtitude`.
- Chỉ tiêu: CO, NO, NO2, NOx, O3, SO2, PM-1/2.5/10, TSP, khí tượng. Không có CO2. Nội suy của legacy chỉ dùng CO, NO2, O3, SO2 (CO2 trạm suy ra từ CO).
- **CO trộn đơn vị trong cùng tệp:** 01/2025 ≈ 850–3500 (µg/m³), từ 03/2025 ≈ 1–2 (mg/m³, suy luận từ độ lớn).
- **Múi giờ:** `getTime` là giờ địa phương UTC+7 (kiểm bằng chu kỳ bức xạ: đỉnh 12–13h). `co2_app` cũ coi là UTC nên lệch 7 giờ.
- Đơn vị và múi giờ **chưa được nhà cung cấp xác nhận** → quy tắc nằm trong `StationParams` để đổi rồi chạy lại từ RAW.

## Mục tiêu / không mục tiêu

Mục tiêu: nhập 11 tệp một lần, idempotent; chuẩn hóa lại được khi đổi quy tắc; danh mục trạm sửa được ở Postgres, số đo đọc được bằng DuckDB.

Không làm trong G: DAG/Asset trạm, ghép sounding↔trạm, endpoint `/stations` (chờ khung API), khôi phục dữ liệu thiếu / CO→CO2 / nội suy (thuộc nền tảng kia, U4.2), các QC riêng của CO→CO2 (cảm biến treo, tháng lệch, phân vị 99,5).

## Các phương án đã cân nhắc

- A. Một lệnh làm hết: ít code nhưng đổi quy tắc phải nhập lại. Bỏ.
- **B. Tách `ingest` (RAW + `raw_files`) và `process` (chuẩn hóa → Parquet, `processing_runs` + `params_hash`): chọn.** Đổi quy tắc thì `process --force` từ RAW; cùng khuôn M1/M4 nên bọc DAG sau này dễ.
- Nơi lưu: GeoParquet thuần / Postgres thuần / **lai (chọn)**: danh mục ở Postgres (giao diện sửa/tạo trạm), số đo ở Parquet (tái tạo được từ RAW).

## Thiết kế

Gói mới `src/co2/stations/` (không import `co2.ingestion|processing|orchestration|api`).

**ingest:** mỗi CSV → `raw/stations/<batch>/<tên đã làm sạch>` (bất biến, `upload_file`) rồi đăng ký `raw_files` (`source='station'`, `product='measurements'|'catalog'`, `version=<batch chuẩn hóa>`, không đặt `time_start/end` để không cam kết múi giờ ở bước này). Tệp được nhận dạng bằng dòng tiêu đề, không bằng tên.

**process:** theo `raw_files` của batch chưa có dòng `OK` cùng `params_hash` (stage `station`):
- Danh mục → bảng `stations` (upsert theo `station_code`; `coord_status` = `ok|missing|out_of_bounds` theo `domain.AOI`; tọa độ không hợp lệ thành NULL).
- Số đo → dạng dài `time(UTC) | station_id | parameter | value_raw | value | unit | qc_flag` ghi `processed/stations/measurements/station_id=<mã>/part-0.parquet` (mỗi trạm một tệp, ghi đè nguyên tệp nên idempotent). CO: đơn vị chuẩn µg/m³; ngày địa phương nào có trung vị CO trong (0, 20) thì nhân 1000 (port từ `co2_app.qc_station_co`). `qc_flag` 0/1/2 theo khoảng hợp lệ/tuyệt đối (port từ normalizer M1 cũ).
- Cập nhật `stations.has_measurements`; trạm có số đo mà không có trong danh mục được báo, vẫn ghi Parquet.

**Ngữ nghĩa:** chạy lại cùng tham số → bỏ qua; đổi `StationParams` → băm đổi → xử lý lại; lỗi một tệp thành dòng `ERROR`, các tệp khác vẫn chạy.

## Rủi ro đã biết

- `process --force` trên tệp danh mục ghi đè các cột lấy từ CSV của `stations` (kể cả chỉnh sửa tay sau này trên giao diện); chấp nhận ở G, xem lại khi làm U4.1.
- Hai tệp RAW cùng `station_id` sẽ ghi đè cùng một Parquet; chỉ phát hiện trong cùng một lượt chạy.
- Migration Alembic của G và của U2a.2 (bảng `users`) cùng đường: phải giữ một head.
