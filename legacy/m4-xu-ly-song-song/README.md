# M4 – Thử nghiệm xử lý song song XCO2

Prototype module M4 (mục 3.4 của `../../docs/Thiet_ke_chi_tiet_nen_tang_giam_sat_CO2.md`): đọc dữ liệu RAW do M1 tải về, **QC → cắt AOI → gộp lưới ngày**, ghi **Zarr** (lưới) và **GeoParquet** (sounding đã lọc), chạy song song bằng Dask (M4.1–M4.5, M4.8). Có thêm **M4.6** (đưa ERA5 về lưới XCO2) và **M4.7** (ghép sounding với trạm và dữ liệu phụ trợ thành bảng đặc trưng). Chạy độc lập, chưa cần Airflow, PostgreSQL hay MinIO.

## Cài đặt và chạy

```
cd m4-xu-ly-song-song
..\..\.venv\Scripts\python -m pip install -r requirements.txt

# Chạy song song 4 worker (dashboard Dask: http://127.0.0.1:8787)
..\..\.venv\Scripts\python try_m4.py --source oco2 --start 2026-07-01 --end 2026-09-03 --workers 4 --monthly

# Chạy tuần tự, không Dask (gỡ lỗi)
..\..\.venv\Scripts\python try_m4.py --source oco2 --start 2026-09-01 --end 2026-09-03 --workers 0

# Đối chiếu đầu ra, vẽ bản đồ kiểm tra
..\..\.venv\Scripts\python check_outputs.py --png data\check.png

# Kiểm thử và đo khả năng mở rộng
..\..\.venv\Scripts\python -m pytest tests -q
..\..\.venv\Scripts\python bench_scaling.py --mode stress --workers 1 2 4 8 --reps 2
```

### M4.6 và M4.7 (đã thử trên tháng 01/2026)

```
# điều kiện: M1 đã có ERA5 (REGISTERED), OCO-2 và dữ liệu trạm đã chuẩn hóa (data/obs)
..\..\.venv\Scripts\python try_m4.py --source oco2 --start 2026-01-01 --end 2026-01-31 --workers 4       # sounding -> lưới + parquet
..\..\.venv\Scripts\python try_m4.py --stage aux --start 2026-01-01 --end 2026-01-31 --workers 0         # M4.6
..\..\.venv\Scripts\python try_m4.py --stage collocate --start 2026-01-01 --end 2026-01-31 --radius-km 100 --window-hours 3   # M4.7
```

Tùy chọn của `try_m4.py`: `--aoi W S E N` (mặc định 100 5 118 25), `--res` (mặc định 0,1°), `--out`, `--force` (xử lý lại cả tệp đã xử lý), `--no-parquet`, `--monthly`, `--stage {xco2,aux,collocate}`, `--radius-km`, `--window-hours`.

## Đầu vào / đầu ra

- Vào: `../m1-thu-nhận/data/raw/<nguồn>/<phiên bản>/YYYY/MM/DD/*.nc4`, chỉ lấy tệp có `status = REGISTERED` trong `../m1-thu-nhận/data/manifest.json` (M4 không sửa file của M1).
- Ra (dưới `data/processed/`, theo Phụ lục B):
  - `grid/xco2_daily_0p1deg.zarr`: dims `(time, lat, lon)`, biến `xco2_mean`, `xco2_std`, `n_obs`, `xco2_unc_mean`. Trục thời gian cố định 2014-09-01…2030-12-31, chunk `time=1`; chỉ ngày đã xử lý mới có chunk, ngày chưa có đọc ra `n_obs=0`/NaN.
  - `grid/xco2_monthly_0p1deg.zarr` (khi dùng `--monthly`): trung bình có trọng số `n_obs`, độ lệch chuẩn gộp, `n_days`, `n_days_with_data`.
  - `soundings/source=oco2/year=YYYY/month=MM/part-YYYYMMDD.parquet`: sounding đã QC trong AOI (GeoParquet, EPSG:4326; metadata truy vết nằm ở khóa `co2_m4`).
  - `processing_log.json`: trạng thái từng tệp, số liệu, băm tham số.

## M4.6 – Aux Regridder

ERA5 theo giờ (lưới 0,25°, một tệp/ngày UTC từ M1) → lưới XCO2 theo ngày (cùng AOI, cùng độ phân giải 0,1°). Nội suy tuyến tính đôi (tách theo hai trục, ma trận trọng số `aux_regrid.interp_matrix`); không ngoại suy vì lưới đích nằm trong phạm vi ERA5. Đầu ra `processed/grid/aux_daily_0p1deg.zarr`, cùng trục thời gian và chunk với lưới XCO2, 11 biến:

| Biến | Ý nghĩa |
|---|---|
| `u10_mean`, `v10_mean`, `t2m_mean`, `blh_mean`, `sp_mean` | trung bình 24 giờ UTC (gió m/s, nhiệt độ K, độ cao lớp biên m, áp suất Pa) |
| `u10_op`, `v10_op`, `t2m_op`, `blh_op`, `sp_op` | giá trị tại **giờ vệ tinh bay qua** (`OVERPASS_HOUR_UTC` = 06, ~13:00 giờ địa phương; OCO-2 qua Việt Nam khoảng 13:30) |
| `tp_sum` | tổng lượng mưa ngày (m) |

Chạy lại cùng tham số thì bỏ qua (băm gồm tham số lưới, giờ bay qua, `AUX_VERSION`). Khác với bản đồ XCO2, biến phụ trợ liên tục nên **không có ô trống**.

## M4.7 – Collocator

Ghép mỗi sounding đã QC (từ `processed/soundings`) với:
- **Biến phụ trợ** trên ô lưới của sounding, ngày UTC của sounding (cột `u10_mean`…`tp_sum`, `cell_iy`, `cell_ix`).
- **Trạm gần nhất** trong bán kính `R` km (haversine) từ `stations.parquet` của M1.4 (chỉ trạm có tọa độ và có dữ liệu trong khoảng chạy): `station_id`, `station_dist_km`; `nearest_station_km` luôn có để chọn `R`.
- **Chỉ tiêu trạm** (CO, NO, NO2, NOx, O3, SO2, PM1, PM2.5, PM10, TSP; `STATION_FEATURE_PARAMS`): trung bình các giờ trong cửa sổ ±`T` giờ quanh giờ tròn gần nhất của sounding, chỉ lấy bản ghi `qc_flag = 0`, bỏ giờ thiếu (cột `st_<chỉ tiêu>`; `st_n_hours` = số giờ có dữ liệu trong cửa sổ). Đơn vị theo M1.4 (CO mg/m³, còn lại µg/m³) — còn là giả định chờ nhà cung cấp xác nhận.

Đầu ra `processed/training/collocated_v1_oco2/year=YYYY/month=MM/part-YYYYMMDD.parquet`, **một tệp mỗi ngày có sounding**, giữ mọi sounding (cột trạm để trống khi không có trạm trong `R`); `has_station = True` khi có trạm trong `R` và có dữ liệu hợp lệ trong cửa sổ. Luôn tính lại và ghi đè nên chạy lại cho kết quả y hệt; tham số lưu trong metadata Parquet (khóa `co2_m4_colloc`). Dữ liệu trạm chỉ là đặc trưng phụ trợ, không dùng làm nhãn XCO2 (mục 3.5 của thiết kế).

**Bán kính mặc định 100 km, không phải 50 km:** quỹ đạo OCO-2 hẹp (~10 km, lặp 16 ngày) nên với 5 trạm Quảng Ninh có dữ liệu tháng 01/2026, bán kính 25 hoặc 50 km cho **0** sounding và 100 km cho 298.

## Thiết kế chính

| Quyết định | Lý do |
|---|---|
| Một tệp = một task Dask (đọc → cắt AOI → QC → gộp → ghi parquet) | Tệp Lite là mảng 1 chiều, không có lợi khi chia chunk mảng |
| Cắt AOI trước khi đọc các biến khác | Chỉ đọc lat/lon của cả tệp; các biến còn lại chỉ đọc phần trong AOI. QC và cắt AOI giao hoán nên kết quả không đổi |
| Ghi Zarr theo vùng (`region`) của đúng ngày, do driver ghi | Chạy lại chỉ ghi đè đúng ngày đó; không tranh chấp ghi |
| Idempotent theo (tệp, băm tham số) | Cùng tham số thì bỏ qua; đổi AOI/độ phân giải/ngưỡng QC thì xử lý lại |
| Lỗi một tệp không chặn tệp khác | Hàm xử lý bắt ngoại lệ, ghi `ERROR` vào nhật ký |

QC mặc định: `xco2_quality_flag == 0`, `xco2` và `xco2_uncertainty` hữu hạn, `300 ≤ xco2 ≤ 550` ppm, `xco2_uncertainty > 0`. Độ lệch chuẩn trong ô là độ lệch chuẩn tổng thể (ddof=0). Điểm nằm đúng biên đông/bắc của AOI được tính vào ô cuối.

## Kết quả thử nghiệm (31 tệp OCO-2 V11.3r: 28 ngày 07/2026 + 3 ngày 09/2026)

**Đúng đắn**
- Chạy 31 tệp, 0 lỗi; 4467 sounding sau QC trong AOI.
- `Σ n_obs` của Zarr bằng `n_aoi_good` của manifest M1 ở cả 31 ngày (ví dụ 2026-09-01: 828; ngày 09-03: 0 sounding, ra lưới rỗng, không lỗi).
- Số dòng GeoParquet đếm bằng DuckDB bằng `n_obs` của Zarr (4467 = 4467); tổng tháng 3620 (07) + 847 (09) khớp.
- Chạy lại cùng tham số: bỏ qua cả 31 tệp. `--force`: kết quả giống hệt, không sinh tệp parquet trùng (có trong `tests/`).
- 7 kiểm thử `pytest` đạt (QC, gộp lưới và biên ô, ngày rỗng, gộp tháng, cách ly tệp hỏng, idempotent, đổi tham số).
- Bản đồ `data/check.png`: dữ liệu nằm theo các dải quỹ đạo OCO-2, không có điểm ngoài AOI.

**M4.6 và M4.7 trên tháng 01/2026** (ERA5 31 ngày, OCO-2 31 ngày, 5 trạm Quảng Ninh có dữ liệu trong tháng: CLN, CPH, DTR, HHA, UOBI)
- Sounding tháng 1: 26 092 sau QC trong AOI (mùa khô nên nhiều hơn hẳn tháng 7: 3 620), 25 ngày có sounding, ~2 giây (4 worker).
- M4.6: 31/31 ngày, ~6 giây tuần tự. Đối chiếu độc lập: nội suy tính tay bốn nút lân cận tại 4 ô khớp Zarr (sai số tương đối ≤ 1e-7); giá trị nằm trong khoảng của ERA5 gốc.
- M4.7 (R = 100 km, ±3 h): 298/26 092 sounding có trạm trong bán kính, cả 298 có dữ liệu trạm; **tất cả thuộc một ngày (27/01) và một trạm (`QN_TNMT_KHIHHA`)**, cách trạm 72–100 km. Mọi sounding có đủ biến phụ trợ. Kiểm tra độc lập 60 sounding ngẫu nhiên bằng vòng lặp thuần (haversine, trung bình cửa sổ từ dữ liệu trạm chuẩn hóa, tra ô lưới phụ trợ): 0 sai khác.
- Kiểm tra chéo ERA5 và dữ liệu trạm: nhiệt độ ERA5 (`t2m`) nội suy tại tọa độ 5 trạm so với nhiệt độ trạm (`qc_flag = 0`, đã ở UTC): tương quan 0,84–0,96, độ lệch trong khoảng ±1 °C; độ lệch giờ cho tương quan cao nhất là 0 hoặc −1 giờ, ủng hộ giả định `getTime` là giờ UTC+7. Trạm `QN_TNMT_KHIHHA` kém nhất (r = 0,84, RMSE 2,2 °C).
- **Hạn chế quan trọng:** bảng ghép của tháng 1 chỉ có 298 dòng có đặc trưng trạm, từ một lần bay qua và cách trạm gần 100 km, nên chưa đủ và chưa đủ gần để huấn luyện mô hình dựa vào dữ liệu trạm. Cột ERA5 thì đầy đủ cho cả 26 092 sounding.

**Khả năng mở rộng** (median, 31 tệp, máy 16 luồng; thời gian của `pipeline.run`, không gồm ~3 s khởi động cluster)

| Chế độ | Tuần tự | 1 worker | 2 | 4 | 8 |
|---|---|---|---|---|---|
| `vn` – AOI Việt Nam, lưới 0,1° (3 lần lặp) | 1,76 s | 1,30 s | 1,67 s | 1,79 s | 2,47 s |
| `stress` – toàn cầu, lưới 0,5°, ghi parquet (2 lần lặp) | 16,3 s | 13,95 s | 7,01 s (×1,99) | 4,50 s (×3,1) | 5,02 s (×2,78) |

- Chế độ `vn`: toàn bộ 31 tệp xử lý trong ~1,3 s nên chi phí điều phối lấn át, thêm worker không có lợi. Điều này đúng với dữ liệu hiện tại (mỗi tệp chỉ còn vài trăm sounding trong AOI), không phải lỗi.
- Chế độ `stress` (mỗi tệp ~150 nghìn sounding): tăng tốc gần tuyến tính đến 4 worker, bão hòa ở 8 worker. Nguyên nhân chưa được kiểm chứng; nghi ngờ là driver ghi Zarr tuần tự, ghi đĩa chung và băng thông đọc tệp, chưa đo riêng từng yếu tố. Dữ liệu đã nằm trong cache đĩa của hệ điều hành nên đọc lạnh có thể chậm hơn.
- Chỉ có 2–3 lần lặp mỗi cấu hình; coi là chỉ báo xu hướng, chưa phải số liệu nghiệm thu.

## Chưa làm

- M4.6 chỉ có ERA5 (chưa NDVI, kiểm kê phát thải, độ cao địa hình); M4.6/M4.7 mới thử trên tháng 01/2026 (ERA5 các tháng khác chưa tải xong); M4.7 chạy tuần tự, không dùng Dask.
- Ghi hypertable `obs.xco2_soundings` (chưa có PostgreSQL); lưu trên object storage S3 (hiện là thư mục cục bộ; đường dẫn đã theo Phụ lục B nên chuyển sang `s3://` qua fsspec là bước tiếp theo).
- Bọc `pipeline.run()` thành `dag_process_xco2` của Airflow; ACOS/GOSAT-2 (cần thêm `var_map`, và ACOS cần store Zarr riêng vì store hiện gắn với một nguồn).
- Tổng hợp tuần; `--monthly` hiện ghi lại toàn bộ store tháng mỗi lần chạy.
- Đo mở rộng với tập dữ liệu lớn hơn (nhiều tháng) và đo tách từng thành phần chi phí.

## Cấu trúc mã

```
config.py        tham số (AOI, lưới, QC), đường dẫn tới dữ liệu M1, nạp config của M1 theo đường dẫn
cluster.py       M4.1  LocalCluster (mỗi worker 1 tiến trình, 1 luồng)
io_lite.py       M4.2  đọc tệp Lite, cắt AOI sớm
qc.py            M4.3  lọc chất lượng
subset.py        M4.4  mặt nạ AOI
gridding.py      M4.5  gộp lưới ngày; gộp tháng từ lưới ngày; cell_index dùng chung
aux_regrid.py    M4.6  ERA5 0,25° theo giờ -> lưới ngày (trung bình, giờ bay qua, tổng mưa)
collocation.py   M4.7  ghép sounding + ERA5 + trạm gần nhất -> bảng đặc trưng
writer.py        M4.8  Zarr (khởi tạo chung cho lưới XCO2 và phụ trợ, ghi theo ngày, tháng), GeoParquet
pipeline.py      khám phá tệp, process_file(), run(), run_aux(), run_collocate(), nhật ký xử lý
try_m4.py / bench_scaling.py / check_outputs.py   CLI, đo mở rộng, đối chiếu
tests/           pytest với dữ liệu tổng hợp
```

Lưu ý Windows: Dask dùng spawn nên mã tạo cluster phải nằm trong `if __name__ == "__main__"`. Khi đóng cluster có thể in các traceback `CommClosedError`/`StreamClosedError` vô hại.
