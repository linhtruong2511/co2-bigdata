# M1 – Thử nghiệm thu nhận dữ liệu

Script thử nghiệm module M1 (Thu nhận) của nền tảng giám sát CO2: **tìm → tải → kiểm tra** dữ liệu XCO2 vệ tinh, dữ liệu phụ trợ ERA5 và dữ liệu trạm mặt đất (cho trạm có thêm bước chuẩn hóa M1.4), chạy độc lập, chưa cần Airflow. Xem thiết kế tại mục 3.1 của `../../docs/Thiet_ke_chi_tiet_nen_tang_giam_sat_CO2.md`.

## Nguồn dữ liệu

| Khóa `--source` | Sản phẩm | Phiên bản | Truy cập |
|---|---|---|---|
| `oco2` | OCO2_L2_Lite_FP (NASA GES DISC) | 11.3r (hiện hành) | Earthdata |
| `oco2_v112` | OCO2_L2_Lite_FP | 11.2r (dừng ở 01/04/2026) | Earthdata |
| `acos` | ACOS_L2_Lite_FP (GOSAT) | 11.0 | Earthdata |
| `oco3` | OCO3_L2_Lite_FP | 11r | Earthdata |
| `gosat2` | GOSAT-2 TANSO-FTS-2 SWIR L2 Full-Physics (NIES) | chọn trong `config.py` | SFTP, cần tài khoản GOSAT-2 |
| `era5` | ERA5 single-levels theo giờ (u10, v10, t2m, blh, sp, tp), vùng AOI | single-levels | CDS, cần token và chấp nhận license |
| `station` | CSV trạm quan trắc mặt đất (giả lập nguồn ở xa bằng thư mục cục bộ) | 1.0 | Thư mục `STATION_SOURCE_DIR` (mặc định `../../stations`) |

Trạng thái:
- `oco2`, `acos`: đã chạy thử thật. `oco3`: tìm kiếm được. `gosat2`: mới viết mã, chưa chạy với tài khoản thật.
- `station`: đã tải, kiểm tra và chuẩn hóa toàn bộ dữ liệu hiện có (10 trạm, 2025-01 đến 2026-03).
- `era5`: đã tải thật tháng 01/2026 (31 tệp, tất cả `REGISTERED`); tháng 02 và 03/2026 chưa tải (hàng đợi CDS). Định dạng thật của CDS: trục `valid_time`, `latitude` giảm dần, tọa độ phụ `expver`/`number`, 6 biến. Nhiệt độ ERA5 khớp nhiệt độ các trạm Quảng Ninh (tương quan 0,84–0,96, xem README của M4).

## Cài đặt

```
cd m1-thu-nhận
..\..\.venv\Scripts\python -m pip install -r requirements.txt
```

Tạo file `.env` (ở thư mục này hoặc thư mục cha), mẫu ở `.env.example`:

```
EARTHDATA_USERNAME=...
EARTHDATA_PASSWORD=...
GOSAT2_USER=...        # chỉ cần cho gosat2
GOSAT2_PASSWORD=...
CDSAPI_URL=https://cds.climate.copernicus.eu/api   # chỉ cần cho era5 (không đặt thì dùng URL này)
CDSAPI_KEY=...         # token ở trang hồ sơ CDS
STATION_SOURCE_DIR=    # tùy chọn: thư mục CSV trạm (mặc định ../../stations)
```

Với NASA, tài khoản Earthdata phải đã phê duyệt ứng dụng **NASA GESDISC DATA ARCHIVE** (Applications → Approved Applications), nếu không tải sẽ báo lỗi 401. Không commit `.env` (đã có trong `.gitignore`).

## Cách dùng

```
# Tìm kiếm, không tải
..\..\.venv\Scripts\python try_m1.py --source oco2 --start 2026-09-01 --end 2026-09-03 --dry-run

# Tìm, tải, kiểm tra
..\..\.venv\Scripts\python try_m1.py --source oco2 --start 2026-09-01 --end 2026-09-03

# Xem cấu trúc biến của một tệp (dùng để chốt var_map cho GOSAT-2)
..\..\.venv\Scripts\python try_m1.py --inspect data\raw\oco2\11.3r\2026\09\01\<tên tệp>.nc4
```

Tùy chọn: `--out <thư mục>` (mặc định `data/raw`).

## ERA5 (dữ liệu phụ trợ, Copernicus CDS)

Chuẩn bị (một lần):
1. `..\..\.venv\Scripts\python -m pip install cdsapi`
2. Trong `.env` đặt `CDSAPI_KEY=<token ở trang hồ sơ CDS>` (và `CDSAPI_URL=https://cds.climate.copernicus.eu/api`, không đặt thì dùng URL này). Hoặc dùng `~/.cdsapirc`.
3. Đăng nhập CDS, vào dataset *ERA5 hourly data on single levels* → tab Download → chấp nhận **licence**. Thiếu bước này mọi request trả 403.

```
# tìm kiếm, không tải (không gọi CDS)
..\..\.venv\Scripts\python try_m1.py --source era5 --start 2026-01-01 --end 2026-03-31 --dry-run
# thử nhanh 2 ngày để kiểm tra khóa, licence và định dạng
..\..\.venv\Scripts\python try_m1.py --source era5 --start 2026-01-01 --end 2026-01-02
# tải đầy đủ (mỗi tháng một request CDS)
..\..\.venv\Scripts\python try_m1.py --source era5 --start 2026-01-01 --end 2026-03-31
```

Khoảng thời gian dự kiến là 01/2026–03/2026 (90 ngày, 3 request); hiện có tháng 01. Dữ liệu trạm kéo dài từ 2025-01 và OCO-2 hiện có ở 07/2026, 09/2026; muốn ERA5 cho các giai đoạn đó thì chạy lại với `--start`/`--end` tương ứng (ngày đã có được bỏ qua).

- **search:** mỗi ngày một tệp (CDS không có API liệt kê, không gọi mạng); ngày mới nhất bị cắt theo độ trễ ERA5 (`ERA5_LATENCY_DAYS` = 6).
- **download:** gom ngày còn thiếu theo tháng, mỗi tháng một request CDS (vùng `area` lấy từ AOI), rồi tách theo ngày UTC thành `data/raw/era5/single-levels/YYYY/MM/DD/era5_sl_YYYYMMDD.nc` (đủ 6 biến, 24 giờ, lưới 0,25°). Chỉ cắt trục thời gian, giá trị không đổi. Ngày đã có thì không yêu cầu lại; chạy dở có thể chạy lại. Xử lý kết quả dạng zip (instant + accum), trục `valid_time`, chiều `expver`.
- **Lỗi:** sai khóa hoặc chưa chấp nhận licence (401/403) → dừng ngay, không thử lại. Lỗi mạng → thử lại 3 lần, giãn cách tăng dần; tháng vẫn lỗi thì bỏ qua và báo.
- **validate:** từ chối khi không mở được, thiếu biến, không đủ 24 mốc của đúng ngày, lưới không phủ AOI, hoặc biến toàn NaN. Giá trị ngoài khoảng hợp lý (`ERA5_RANGES`) chỉ ghi cảnh báo vào manifest, cùng min/max từng biến.
- Khác Phụ lục B của tài liệu thiết kế: một tệp/ngày chứa cả 6 biến và có thư mục phiên bản `single-levels` (thay vì mỗi biến một tệp).
- `tp` là lượng mưa tích lũy (m) trong mỗi giờ, không phải tốc độ; `t2m` đơn vị K, `sp` đơn vị Pa, `blh` đơn vị m.
- Hàng đợi CDS có thể chậm (vài phút đến hàng giờ mỗi request).

## Dữ liệu trạm (nguồn giả lập)

Chưa có kết nối thật tới nơi cung cấp dữ liệu trạm, nên connector `station` coi một thư mục cục bộ (`STATION_SOURCE_DIR`, mặc định `../../stations`, chứa CSV thô nhận từ nơi nghiên cứu) là "nguồn ở xa" và chạy đúng luồng tìm → tải → kiểm tra như vệ tinh:

```
..\..\.venv\Scripts\python try_m1.py --source station --start 2025-01-01 --end 2026-03-31 --dry-run
..\..\.venv\Scripts\python try_m1.py --source station --start 2025-01-01 --end 2026-03-31
```

- **search:** quét thư mục nguồn, trả về danh sách (trạm, ngày) có dữ liệu trong khoảng thời gian. AOI không áp dụng vì CSV không có tọa độ trạm.
- **download:** tách dữ liệu từng (trạm, ngày) thành một tệp `data/raw/station/1.0/YYYY/MM/DD/<mã trạm>_YYYYMMDD.csv`. Giữ nguyên chuỗi gốc của từng ô, tên cột tiếng Việt, đơn vị, múi giờ; chỉ tách theo ngày. Ghi tạm `.part` rồi đổi tên; tệp đã có thì bỏ qua.
- **validate:** từ chối (`REJECTED`) khi không đọc được, thiếu `stationCode`/`getTime`, tệp rỗng, `getTime` sai định dạng, `stationCode` hoặc ngày không khớp tên tệp, hoặc không nhận diện được cột chỉ tiêu nào (`STATION_PARAMS` trong `config.py`). Giá trị không phải số, trùng giờ, cột lạ chỉ được ghi vào manifest (`n_non_numeric`, `n_dup_time`, `unknown_columns`); việc gắn `qc_flag` thuộc M1.4/M4. Chuỗi `NaN`, `null`, `N/A` được coi là giá trị thiếu.

Lưu ý về dữ liệu đã nhận (10 trạm tại Quảng Ninh, 2025-01 đến 2026-03, 71 085 dòng, 3 171 tệp raw):
- `getTime` không có múi giờ; chu kỳ bức xạ có đỉnh lúc 12–13 giờ nên đây là **giờ địa phương (UTC+7)**, chưa phải UTC. Quy đổi về UTC thuộc M1.4. Vì vậy "ngày" của tệp raw là ngày địa phương.
- Mỗi ngày chỉ có tối đa 23 mốc giờ (không có mốc 00:00).
- CSV đo **không có tọa độ trạm** và không ghi đơn vị. Tọa độ lấy từ tệp danh mục trạm (xem M1.4); đơn vị là giả định (xem M1.4).
- Cột `Wind Spd (sai)` ở trạm `QN_NCTR_KHIXQU` được báo là cột lạ; các cột `Độ ẩm` và `RH` cùng chỉ độ ẩm.
- Dữ liệu trạm chưa có CO2 trực tiếp (xem mục 3.5 của tài liệu thiết kế: dùng làm đặc trưng phụ trợ).
- Chưa làm: watermark thu nhận tăng dần.

## M1.4 – Station Normalizer

Chuẩn hóa dữ liệu trạm từ vùng RAW thành bản ghi chuẩn theo bảng 11 của tài liệu thiết kế. Chạy sau bước kiểm tra, hoặc riêng lẻ từ dữ liệu RAW đã có:

```
# tìm → tải → kiểm tra → chuẩn hóa
..\..\.venv\Scripts\python try_m1.py --source station --start 2025-01-01 --end 2026-03-31 --normalize
# chỉ chuẩn hóa từ RAW đã có (không search/tải)
..\..\.venv\Scripts\python try_m1.py --source station --start 2025-01-01 --end 2026-03-31 --normalize-only
# chuẩn hóa lại cả tệp đã chuẩn hóa (--renormalize tự bật --normalize)
..\..\.venv\Scripts\python try_m1.py --source station --start 2025-01-01 --end 2026-03-31 --normalize-only --renormalize
..\..\.venv\Scripts\python -m pytest tests -q
```

**Đầu ra** (thay cho PostgreSQL ở giai đoạn này), dưới `data/obs/`:
- `measurements/<mã trạm>/<YYYY-MM>.parquet` – dạng dài: `time` (UTC), `station_id`, `parameter`, `value`, `unit`, `qc_flag` (0 hợp lệ, 1 nghi ngờ, 2 loại). Tháng tính theo UTC nên dữ liệu 01 giờ sáng ngày 01/02 (giờ địa phương) nằm ở tệp tháng 01. Khi truy vấn bằng DuckDB nên đọc bằng `read_parquet('data/obs/measurements/*/*.parquet')`.
- `stations.parquet` – 121 trạm từ danh mục: `station_id`, tên, tỉnh, loại (`KK` khí xung quanh / `LCS` cảm biến chi phí thấp), địa chỉ, `latitude`, `longitude`, `geom_wkt`, `coord_status`, `active`, `status_raw`.
- Danh mục trạm (`Du_lieu_Tram*.csv`) được lấy vào `data/raw/station/catalog/<tên>__<sha8>.csv`; RAW không ghi đè, tệp thay đổi được lưu thành bản mới.
- `manifest.json`: mỗi tệp trạm có khối `normalized` (phiên bản quy tắc, số bản ghi, số `flag1`/`flag2`...).

**Quy tắc chuẩn hóa**
- **Mã trạm:** `station_id` = `stationCode`. Cột `stationId` không dùng: trong danh mục nó đã bị Excel làm tròn (`2.85053E+28`) và nhiều trạm trùng nhau.
- **Tên chỉ tiêu:** theo `STATION_PARAMS` (ví dụ `Áp suất khí quyển` → `pressure`, `PM-2-5` → `pm2_5`). `Độ ẩm` và `RH` cùng thành `humidity` (giữ cột đầu nếu cùng có). Cột lạ (`Wind Spd (sai)`) không đưa vào.
- **Thời gian:** `getTime` coi là giờ `Asia/Ho_Chi_Minh` rồi đổi sang UTC.
- **Giá trị thiếu** (ô trống, `NaN`, `null`, `N/A`) và không phải số: không sinh bản ghi. Trùng (`time`, `parameter`) giữ bản cuối.
- **Đơn vị:** CSV không ghi đơn vị. Giả định trong `STATION_QC` (`config.py`): khí và bụi µg/m³, CO mg/m³, gió m/s, nhiệt độ °C, độ ẩm %, áp suất hPa, mưa mm, bức xạ W/m². Trạm nào báo sai đơn vị thì khai hệ số nhân trong `STATION_UNIT_OVERRIDES`, ví dụ `("MAKH_KHIXQU", "pm10"): 1000.0`.
- **qc_flag:** ngoài khoảng vật lý tuyệt đối → 2; ngoài khoảng thông thường → 1 (khoảng ở `STATION_QC`, là giá trị khởi đầu, chỉnh được). Khi áp suất bị loại (cảm biến tắt/khởi động lại, các cảm biến khí tượng cùng về ≈ 0) thì các chỉ tiêu khí tượng cùng giờ được đặt tối thiểu là 1.
- **Idempotent:** ghi theo khóa (`time`, `parameter`); chạy lại cho kết quả y hệt. Tệp được chuẩn hóa lại khi quy tắc (múi giờ, `STATION_QC`, `STATION_PARAMS`, hệ số đơn vị) thay đổi, nhờ `norm_version` lưu trong manifest. Lưu ý: bản ghi do quy tắc cũ tạo ra mà quy tắc mới không còn sinh ra sẽ không tự bị xóa.

**Kết quả trên dữ liệu hiện có** (10 trạm Quảng Ninh, 2025-01 đến 2026-03): 3 171 tệp raw → 817 673 bản ghi, bằng đúng số ô có giá trị trong CSV (không thất thoát, không trùng), 126 tệp Parquet; 14 567 giá trị bị gắn `qc_flag` ≠ 0 (CO nhảy từ ~1 lên hàng nghìn – lẫn đơn vị; áp suất 0–12 hPa; tốc độ gió 96–119 m/s; `Compass` > 360).

**Cần xác nhận với nhà cung cấp**
- `getTime` có đúng là giờ Việt Nam không.
- Đơn vị từng chỉ tiêu và từng trạm. Nghi ngờ: PM-1/PM-2.5/PM-10/TSP của `MAKH_KHIXQU` và `QN_NCTR_KHIXQU` nhỏ hơn các trạm khác ~1000 lần (có thể là mg/m³); PM của `QN_NCTR_KHIXQU` gần như không đổi (nghi cảm biến kẹt).
- Ý nghĩa `status` trong danh mục: hiện coi `0` là đang hoạt động, `4` là ngừng (suy ra từ ngày dữ liệu cuối của 10 trạm có dữ liệu).
- Trạm `LEDU_KHIDNA` thiếu kinh độ nên không có `geom`.
- Ý nghĩa cột `Compass` và `Rain density` (đơn vị `unknown`).

## Kết quả

- Tệp tải về: `data/raw/<nguồn>/<phiên bản>/YYYY/MM/DD/<tên tệp>` (quy ước Phụ lục B của tài liệu thiết kế).
- `data/manifest.json`: mỗi tệp một bản ghi (trạng thái `REGISTERED`/`REJECTED`, lý do từ chối, số sounding tổng/trong AOI/chất lượng tốt (vệ tinh), số dòng, chỉ tiêu, khoảng thời gian (trạm), số mốc giờ, kích thước lưới, min/max từng biến và cảnh báo (ERA5), kích thước, SHA-256, thời điểm thu nhận). Khóa là `nguồn/phiên bản/tên tệp` nên chạy lại không sinh bản ghi trùng. Manifest đóng vai trò thay `catalog.raw_files` ở giai đoạn này.
- Chạy lại cùng lệnh sẽ bỏ qua tệp đã có.

## Cấu trúc mã

```
config.py                  nguồn, phiên bản, concept ID, bản đồ biến, AOI (100–118E, 5–25N), nạp .env
base.py                    SourceConnector: search(), download(); quy ước đường dẫn
connectors/earthdata_lite.py   OCO-2, OCO-3, ACOS (dùng earthaccess)
connectors/gosat2_sftp.py      GOSAT-2 qua SFTP (paramiko)
connectors/cds_era5.py         ERA5 từ Copernicus CDS (request theo tháng, tách theo ngày)
connectors/station_local.py    dữ liệu trạm từ thư mục cục bộ (giả lập nguồn ở xa), lấy danh mục trạm
normalizers/station.py         M1.4: chuẩn hóa CSV trạm -> data/obs (obs.measurements, obs.stations)
tests/                         pytest cho M1.4 và ERA5 (giả lập CDS, không cần mạng)
validators.py              mở tệp, kiểm tra biến bắt buộc, đếm sounding trong AOI, kiểm tra CSV trạm và NetCDF ERA5, SHA-256
try_m1.py                  CLI
```

Thêm một nguồn Lite khác của NASA chỉ cần thêm một mục vào `SOURCES` trong `config.py`.

## Lưu ý

- Vùng Việt Nam có rất ít sounding hợp lệ mỗi ngày (quỹ đạo, mây); ACOS/GOSAT còn thưa hơn OCO-2. Nhiều ngày cho 0 sounding trong AOI.
- Tệp hỏng hoặc thiếu biến bắt buộc được đánh dấu `REJECTED` kèm lý do, không dừng các tệp khác.
- Sai thông tin đăng nhập: chương trình dừng ngay, không thử lại.
- Chưa làm: thử lại có giãn cách khi mất mạng cho Earthdata (ERA5 đã có), tải song song, watermark thu nhận tăng dần, GOSAT-2 (cần chốt version và tên biến HDF5).
- Chưa có: M4.6 (đưa ERA5 về lưới XCO2) thuộc module M4, chưa làm.
