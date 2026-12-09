# Thiết kế: Chức năng import dữ liệu cục bộ OCO-2 & GOSAT-2 theo luồng chuẩn

**Ngày:** 2026-12-09  
**Trạng thái:** Đã duyệt hướng thiết kế (Phương án 1) — chờ rà soát spec trước khi lập kế hoạch triển khai.

---

## 1. Bối cảnh & Mục tiêu

Trên máy host hiện có sẵn kho dữ liệu vệ tinh tại `d:/data/carbon/Co2Data/` (hoặc thư mục tương tự do người dùng chọn):
- `OCO2/`: 1.073 tệp `.nc4` (973 tên duy nhất, 100 tệp lặp do giải nén nhiều gói), giai đoạn 2023–2025, phiên bản **v11.2r** (`B11210Ar`, `B11211Ar`).
- `GOSAT2/`: 900 tệp `.h5` (899 tên duy nhất, 1 tệp lặp ở thư mục gốc), giai đoạn 2021–2025, phiên bản **v0220** (`02SWFPV0220...`) và **v0221** (`02SWFPV0221...`), kèm các tệp phụ trợ (`.py`, `.csv`, `.txt`, `.geojson`).

Mục tiêu là xây dựng chức năng **CLI cho phép người dùng chọn thư mục bất kỳ trên máy host** để import dữ liệu **OCO-2 và GOSAT-2**, tuân thủ 100% luồng dữ liệu hiện tại của nền tảng:

```text
Thư mục host (--src <dir>)
  │
  ▼  M1: python -m co2.ingestion local ...
S3 `raw` (bất biến) + Postgres `raw_files` (REGISTERED / REJECTED)
  │
  ▼  M4: --process hoặc python -m co2.processing / dag_process_xco2
GeoParquet `processed/soundings/source=<oco2|gosat2>/...`
+ Zarr lưới ngày/tháng tách riêng theo `source`
+ Postgres `processing_runs`
  │
  ▼  M6 API & Web
Explorer / Admin Kho dữ liệu / Grid API
```

---

## 2. Phạm vi & Không nằm trong phạm vi

**Trong phạm vi:**
1. Mở rộng `co2.domain`, `co2.storage.paths` hỗ trợ GOSAT-2 và OCO-2 đa phiên bản (`v11.2r`, `v11.3r`, ...).
2. Mở rộng `co2.ingestion` (validator, registrar, bộ quét cục bộ và subcommand `local` trên CLI) cho phép chọn thư mục trên host, chọn nguồn, lọc ngày, giới hạn số tệp, `--dry-run`, khử trùng trên đĩa, và tùy chọn `--process` chạy tiếp M4.
3. Mở rộng `co2.processing` (`discover`, `reader`, `writer`, `pipeline`, `monthly`, CLI) để xử lý cả OCO-2 đa phiên bản và GOSAT-2, tách Zarr theo `source`.
4. Cập nhật `co2.orchestration` + `dags/dag_process_xco2.py` xử lý được cả `oco2` và `gosat2`.
5. Cập nhật nhẹ `co2.api.repo` (trạng thái xử lý cho `gosat2` trên trang quản trị) và `co2.api.grid` (chọn `source` trên `GridStore` / `/grid/*`, mặc định `oco2`).

**Ngoài phạm vi:**
- Không import dữ liệu `Stations/` hoặc ảnh raster `.tif` trong `Backup/` ở đợt này.
- Không bổ sung connector tải GOSAT-2 trực tuyến từ JAXA (vẫn chỉ hỗ trợ nhập từ tệp cục bộ).
- Không thay đổi giao diện React `web/` (Explorer và Phân vùng Parquet đã hỗ trợ đa nguồn; chỉ cập nhật nếu cần ở giai đoạn sau).

---

## 3. Thiết kế chi tiết

### 3.1. Miền dữ liệu & Quy ước đường dẫn (`co2.domain`, `co2.storage.paths`)

#### `src/co2/domain.py`
- Giữ nguyên các hằng số OCO-2 (`OCO2_SOURCE = "oco2"`, `OCO2_SHORT_NAME = "OCO2_L2_Lite_FP"`, `OCO2_VERSION = "11.3r"`).
- Bổ sung hằng số GOSAT-2:
  - `GOSAT2_SOURCE = "gosat2"`
  - `GOSAT2_PRODUCT = "GOSAT2_FTS_L2_SWFP"`
  - `GOSAT2_VARS`: ánh xạ 6 biến chuẩn sang đường dẫn dataset trong HDF5:
    - `"latitude"`: `"SoundingGeometry/latitude"`
    - `"longitude"`: `"SoundingGeometry/longitude"`
    - `"time"`: `"SoundingAttribute/observationTime"`
    - `"xco2"`: `"RetrievalResult/xco2"`
    - `"xco2_uncertainty"`: `"RetrievalResult/xco2_uncert"`
    - `"xco2_quality_flag"`: `"RetrievalResult/xco2_quality_flag"`
    - `"sounding_id"`: `"SoundingAttribute/soundingUniqueID"`
- Hàm nhận diện tên tệp & phiên bản:
  - `oco2_day_from_name(file_name)` (giữ nguyên): parse `oco2_LtCO2_YYMMDD_...`.
  - `oco2_version_from_name(file_name) -> str`: dựa theo mã build `B(\d{2})(\d)\d+` trong `oco2_LtCO2_YYMMDD_B11210Ar_...` → ví dụ `B11210Ar` / `B11211Ar` → `"11.2r"`, `B11300Ar` → `"11.3r"`. Nếu không khớp mã build chuẩn thì ném `ValueError` (CLI cho phép truyền `--version` để ghi đè khi cần).
  - `gosat2_day_from_name(file_name) -> date`: parse `^GOSAT2TFTS2(\d{4})(\d{2})(\d{2})_`.
  - `gosat2_version_from_name(file_name) -> str`: parse `_02SWFPV(\d{4})` → `"v0220"` / `"v0221"` (chuẩn hóa qua `paths.normalize_version`).
  - `sounding_day_from_name(source, file_name) -> date`: hàm điều phối theo `source` (`"oco2"` hoặc `"gosat2"`).

#### `src/co2/storage/paths.py`
- Thêm `raw_gosat2(version: str, day: date, file_name: str) -> str`:
  - Trả về `raw/gosat2/<version>/YYYY/MM/DD/<file_name>`.
- Cập nhật `grid_xco2_zarr(resolution_deg: float = 0.1, source: str = "oco2")` và `grid_xco2_monthly_zarr(resolution_deg: float = 0.1, source: str = "oco2")`:
  - Khi `source == "oco2"`: giữ nguyên `processed/grid/xco2_daily_<res>.zarr` và `processed/grid/xco2_monthly_<res>.zarr` (tương thích ngược 100% với kho hiện tại và các test cũ).
  - Khi `source != "oco2"`: `processed/grid/<source>/xco2_daily_<res>.zarr` và `processed/grid/<source>/xco2_monthly_<res>.zarr`.

---

### 3.2. Nhập dữ liệu cục bộ M1 (`co2.ingestion`)

#### `src/co2/ingestion/validator.py`
- Giữ nguyên `validate_lite(...)` cho OCO-2.
- Bổ sung `validate_gosat2(path, *, day=None, expected_checksum=None, aoi=AOI, var_map=GOSAT2_VARS) -> Validation`:
  - Kiểm tra tệp không rỗng, tính SHA-256 (so với `expected_checksum` nếu có).
  - Mở bằng `h5py.File(..., "r")`, kiểm tra đủ 6 dataset bắt buộc (`latitude`, `longitude`, `time`, `xco2`, `xco2_uncertainty`, `xco2_quality_flag`) đều là `h5py.Dataset` 1 chiều, cùng độ dài `n_total > 0`.
  - Kiểm tra `observationTime` (mảng byte/chuỗi ISO-8601 UTC dạng `YYYY-MM-DDTHH:MM:SS.ffffffZ`, giá trị điền là `"-"` hoặc không chứa chữ số): parse tất cả giá trị hợp lệ; nếu không có mốc thời gian hợp lệ nào → `REJECTED`.
  - Đối chiếu `[time_start, time_end]` giao với `[day 00:00Z, day+1 00:00Z)` (nếu có `day`).
  - Lọc điểm hợp lệ nằm trong `aoi` (bỏ `latitude`/`longitude` là `-999.` hoặc NaN) để tính `n_aoi` và `footprint` (`Polygon` EPSG:4326, hoặc `None` nếu `n_aoi == 0`).

#### `src/co2/ingestion/registrar.py`
- Mở rộng `ingest_local_file(path, *, source=None, product=None, version=None, ...)`:
  - Nếu `source` không truyền vào: tự nhận diện từ tên tệp (`oco2_LtCO2_...` → `"oco2"`, `GOSAT2TFTS2...` → `"gosat2"`).
  - Tự suy `product` và `version` theo `source` nếu không truyền (cho phép ghi đè tường minh).
  - Chọn validator (`validate_lite` / `validate_gosat2`) và hàm tạo `object_key` (`paths.raw_oco2` / `paths.raw_gosat2`) tương ứng.
  - Giữ nguyên ngữ nghĩa idempotent & bất biến RAW của `raw_files`:
    - Hợp lệ + đã `REGISTERED` cùng checksum → giữ nguyên (`uploaded=False`, `created=False`).
    - Hợp lệ + đã `REGISTERED` khác checksum → ném `FileExistsError`.
    - Hợp lệ + chưa có hoặc đang `REJECTED` → upload S3 rồi đăng ký/nâng lên `REGISTERED`.
    - Hỏng → ghi `REJECTED` + `reject_reason`, không upload S3.

#### `src/co2/ingestion/local.py` & CLI `python -m co2.ingestion`
- Tạo module `co2.ingestion.local` với `scan_local_files()` và `ingest_local_dir()`:
  - **Quét thư mục host (`src_dir`) đệ quy**:
    - Tìm `*.nc4` (khi `source` là `oco2` hoặc `all`) và `*.h5` (khi `source` là `gosat2` hoặc `all`).
    - Bỏ qua các tệp không khớp quy tắc tên của `oco2`/`gosat2` (vd `.processed_done`, script phụ trợ, tệp nháp) và ghi nhận vào danh sách `ignored`.
    - Suy `(source, product, version, day)` từ tên tệp.
    - Lọc theo `--start` và `--end` (dựa trên `day` trong tên tệp) nếu có.
  - **Khử trùng trên đĩa theo khóa `(source, product, version, file_name)`**:
    - Khi gặp nhiều đường dẫn trỏ tới cùng một tên tệp (vd 100 tệp lặp OCO-2 và 1 tệp lặp GOSAT-2 trong `d:/data/carbon`):
      - So `size_bytes`; nếu khác kích thước (hoặc khác SHA-256 khi kích thước bằng nhau) → ghi nhận vào `failed` (xung đột tệp nguồn trên đĩa) và bỏ qua tệp đó; nếu giống hệt → giữ bản đầu tiên, tính vào `duplicates_skipped` (không hash/upload lại).
  - **Đối chiếu nhanh `raw_files` trước khi nạp**:
    - Lấy map `(source, product, version, file_name) -> status` hiện có từ Postgres.
    - Bỏ qua tệp đã `REGISTERED` (và `REJECTED` trừ khi `--retry-rejected`).
  - **Giới hạn & Dry-run**:
    - `--limit N`: chỉ xử lý tối đa `N` tệp mới (áp dụng sau bước lọc đã có để `--limit 5` luôn thử đúng 5 tệp mới).
    - `--dry-run`: trả về danh sách tệp sẽ nạp + thống kê (`found`, `duplicates_skipped`, `already_registered`, `pending`) mà không chạm S3 hay ghi DB.
  - **Nối luồng M4 tùy chọn (`--process`)**:
    - Nếu người dùng truyền `--process`: sau khi nạp RAW xong (trừ khi `--dry-run`), với mỗi `source` có tệp hợp lệ đã được quét (đã `REGISTERED` từ trước hoặc mới `REGISTERED`), lấy khoảng `(min_day, max_day)` và gọi `co2.processing.pipeline.run(min_day, max_day, source=src, ...)`; nếu `summary.ok_days` không rỗng, gọi tiếp `co2.processing.monthly.run_monthly(min_day, max_day, source=src)` cho các tháng có ngày vừa xử lý xong. Vì M4 là idempotent qua `processing_runs`, tệp nào đã xử lý ở lần trước sẽ tự động bỏ qua.
    - Hỗ trợ `--workers N` (`0` = tuần tự, `>0` = Dask `make_client(workers)`) hoặc `--dask-address <tcp://...>` để dùng cụm Dask Docker có sẵn.
- **Giao diện CLI (`src/co2/ingestion/__main__.py`)**:
  - Giữ nguyên cách gọi cũ `python -m co2.ingestion [--start ...] [--end ...]` cho lệnh thu nhận NASA Earthdata (tương thích ngược 100%).
  - Thêm subcommand `local` (nhận diện khi đối số đầu tiên là `local`, không làm hỏng các cờ cũ):
    ```text
    python -m co2.ingestion local --src "D:\data\carbon\Co2Data" [tùy chọn]
      --source {all,oco2,gosat2}   (mặc định: all)
      --start YYYY-MM-DD
      --end YYYY-MM-DD
      --limit N                    (số tệp mới tối đa mỗi lượt)
      --version VERSION            (ghi đè version suy từ tên tệp, chỉ dùng khi --source != all)
      --dry-run
      --retry-rejected
      --process                    (chạy tiếp M4 + monthly sau khi nạp RAW)
      --workers N                  (mặc định 0 khi --process; >0 dùng Dask local)
      --dask-address URL           (nối tới Dask scheduler có sẵn, vd tcp://127.0.0.1:8786)
      --env-file PATH
      -v / --verbose
    ```

---

### 3.3. Xử lý song song M4 (`co2.processing`)

#### `src/co2/processing/discover.py`
- Mở rộng `RawTask` thêm trường `source: str = domain.OCO2_SOURCE` và `version: str = domain.OCO2_VERSION`.
- Tham số `version: str | None = None` trong `discover(...)`:
  - Nếu `version is None`: không lọc cứng theo một phiên bản, lấy mọi bản `REGISTERED` của `(source, product)`.
  - Nhóm theo `day = domain.sounding_day_from_name(source, r.file_name)`: mỗi ngày chọn đúng 1 tệp theo thứ tự ưu tiên `(version, file_name)` cao nhất (`v11.3r` thắng `v11.2r` nếu cùng ngày có cả hai), ghi cảnh báo nếu có nhiều ứng viên. (Trên dữ liệu thực tế `d:/data/carbon/Co2Data/GOSAT2`, sau khử trùng tên tệp thì mỗi ngày có tối đa 1 tệp.)

#### `src/co2/processing/reader.py`
- Tách hàm `read_gosat2(path, aoi=AOI, var_map=GOSAT2_VARS) -> tuple[pd.DataFrame, int]`:
  - Đọc `SoundingGeometry/latitude`, `SoundingGeometry/longitude` dưới dạng `float32` (xử lý giá trị điền `-999.0` thông qua `aoi_mask` vì `-999` nằm ngoài AOI Việt Nam).
  - Cắt chỉ số `idx` trong AOI trước khi đọc các dataset còn lại.
  - Đọc `xco2`, `xco2_uncertainty`, `xco2_quality_flag` (`int8`, trong GOSAT-2 `0 = Good`, `1 = Fair`, `2 = Poor`, `3 = NG`, khớp `require_flag0=True` của `qc.py`).
  - Đọc `SoundingAttribute/observationTime` → parse UTC bằng `pd.to_datetime(..., format="ISO8601", utc=True, errors="coerce")`; những dòng `NaT` sẽ bị loại ở `qc.py` hoặc lọc trước khi trả ra (nếu `qc_mask` kiểm tra thêm `time.notna()` thì càng an toàn cho cả hai nguồn).
  - Chuyển `SoundingAttribute/soundingUniqueID` (`b"YYYYMMDD_AAA_NNNN"`) thành `uint64` (`int(s.replace("_", ""))` → `YYYYMMDDAAANNNN`), đảm bảo cùng kiểu `UBIGINT` với OCO-2 khi DuckDB quét cả `source=oco2` và `source=gosat2`! (Nếu phần chuỗi không khớp mẫu số thuần, fallback băm 63-bit ổn định để không bao giờ vỡ kiểu `uint64`).
- `read_raw(task, ...)`: gọi `read_lite()` nếu `task.source == "oco2"`, `read_gosat2()` nếu `task.source == "gosat2"`.

#### `src/co2/processing/qc.py`
- Bổ sung kiểm tra `df["time"].notna()` trong `qc_mask` (an toàn cho giá trị thời gian không hợp lệ ở GOSAT-2 hoặc tệp khuyết).

#### `src/co2/processing/writer.py`, `pipeline.py`, `monthly.py`, `__main__.py`
- `Layout` nhận thêm/truyền `source` vào `grid_zarr(res_deg, source)` và `grid_monthly_zarr(res_deg, source)`.
- `pipeline.run(..., source=OCO2_SOURCE, product=OCO2_SHORT_NAME, version=None)`:
  - Mặc định `product` tự suy theo `source` (`OCO2_SHORT_NAME` cho `oco2`, `GOSAT2_PRODUCT` cho `gosat2`) nếu không truyền.
  - `init_grid_store` và `write_grid_day` dùng `layout.grid_zarr(params.res_deg, source=source)`.
  - `write_soundings_day` ghi vào `processed/soundings/source=<source>/year=YYYY/month=MM/part-YYYYMMDD.parquet` với cột `version` thực tế của từng `RawTask` (thay vì ghi cứng `domain.OCO2_VERSION` cho cả tệp `v11.2r`!).
- `monthly.run_monthly(..., source=OCO2_SOURCE, version=None)`: đọc Zarr ngày của `source` tương ứng và ghi Zarr tháng của `source` tương ứng.
- CLI `python -m co2.processing` và `python -m co2.processing.monthly` thêm `--source {oco2,gosat2,all}` (mặc định `oco2` để giữ tương thích ngược với các lệnh/script hiện có; truyền `--source all` để xử lý cả hai nguồn).

---

### 3.4. Điều phối Airflow (`co2.orchestration`, `dags/dag_process_xco2.py`)

- `orchestration.process_step(..., source: str = "all")`:
  - Mặc định khi DAG `dag_process_xco2` chạy (hoặc chạy với `source="all"`): chạy lần lượt cho `("oco2", "gosat2")` (chỉ xử lý nguồn nào có tệp `REGISTERED` chưa xử lý), trả về `ok_days_by_source: dict[str, list[str]]` (vẫn giữ `ok_days` tổng hợp để tương thích ngược với caller/test cũ).
- `orchestration.monthly_step(...)`:
  - Hỗ trợ gộp lưới tháng theo từng nguồn có ngày mới trong `ok_days_by_source` (nếu caller cũ chỉ truyền `ok_days: list[str]`, mặc định chạy cho `oco2` để giữ tương thích ngược).
- `dags/dag_process_xco2.py`: cập nhật nhẹ truyền `ok_days_by_source` từ `process_daily` sang `aggregate_monthly` (hoặc giữ contract XCom tương thích).

---

### 3.5. API & Kho dữ liệu (`co2.api.repo`, `co2.api.grid`)

- **`src/co2/api/repo.py`**:
  - `applicable` trong `_files_select()` và `overview()`: đổi từ `RawFile.source == domain.OCO2_SOURCE` thành `RawFile.source.in_((domain.OCO2_SOURCE, domain.GOSAT2_SOURCE))` để tệp GOSAT-2 cũng hiển thị đúng `OK / ERROR / STALE / PENDING` trên `/admin/overview` và `/admin/satellite`.
- **`src/co2/api/grid.py`**:
  - `GridStore` cache `_opened` và `_times` theo khóa `(source, kind)`.
  - Các endpoint `/grid/times`, `/grid/{kind}/{time}`, `/grid/{kind}/point` thêm tham số tùy chọn `source: Literal["oco2", "gosat2"] = Query("oco2")`.
- **`src/co2/api/lake.py` & Explorer**:
  - Đã đọc tự động mọi `source=*` dưới `processed/soundings/` (`OCO2`, `GOSAT2`). Nhờ `sounding_id` của GOSAT-2 cùng kiểu `uint64` và đủ các cột `time, xco2, xco2_uncertainty, xco2_quality_flag, sounding_id, geometry, source, version, file_day, params_hash`, DuckDB gộp được ngay cả hai vệ tinh.

---

## 4. Xử lý lỗi & Các trường hợp biên

1. **Tệp lặp trên đĩa** (100 tệp OCO-2 và 1 tệp GOSAT-2 trong `d:/data/carbon`):
   - Cùng tên & cùng nội dung → bỏ qua bản lặp, không hash/upload 2 lần.
   - Cùng tên & khác nội dung → ghi nhận lỗi xung đột, không ghi đè bừa.
2. **Tệp hỏng / thiếu biến / sai ngày / sai cấu trúc HDF5**:
   - Đánh dấu `REJECTED` kèm `reject_reason` trong `raw_files`, không upload lên S3, không chặn các tệp khác trong lô.
3. **Tệp đã có trong `raw_files`**:
   - Đã `REGISTERED` + cùng checksum → bỏ qua nhanh.
   - Đã `REGISTERED` + khác checksum → báo lỗi `FileExistsError` (bảo vệ tính bất biến RAW).
   - Đã `REJECTED` → bỏ qua trừ khi có `--retry-rejected`.
4. **Dữ liệu rỗng sau cắt AOI hoặc QC**:
   - Vẫn `REGISTERED` trong `raw_files` (`footprint = NULL`), M4 ghi `OK` vào `processing_runs` với `n_aoi = 0` / `n_qc = 0`, không tạo file Parquet rỗng.
5. **Đổi tham số xử lý / lỗi giữa chừng**:
   - Dừng giữa chừng khi đang import 1.872 tệp: các tệp đã upload & `REGISTERED` được giữ nguyên; chạy lại đúng lệnh cũ tự bỏ qua phần đã xong (idempotent).

---

## 5. Kế hoạch kiểm thử

- **Unit test (không cần Docker):**
  - `tests/test_domain.py`: parse ngày & version OCO-2 (`B11210Ar` → `v11.2r`, `B11300Ar` → `v11.3r`) và GOSAT-2 (`v0220`, `v0221`), từ chối tên sai.
  - `tests/ingestion/test_validator_gosat2.py`: tạo tệp HDF5 GOSAT-2 giả lập (hợp lệ, thiếu biến, mảng không đồng nhất, sai ngày, `observationTime` toàn `"-"`).
  - `tests/ingestion/test_local.py`: quét thư mục đệ quy, khử trùng cùng tên/khác nội dung, `--limit`, `--start/--end`, `--dry-run`, bỏ qua tệp đã `REGISTERED`, CLI `python -m co2.ingestion local`.
  - `tests/processing/test_gosat2_and_versions.py`: `discover` chọn đa version (`11.2r` + `11.3r`, ưu tiên mới nhất khi trùng ngày), `read_gosat2` chuyển `soundingUniqueID` → `uint64`, `qc` loại `NaT`, `Layout` tách Zarr theo `source`, `write_soundings_day` ghi đúng `version` của task.
  - `tests/api/test_grid.py` & `tests/api/test_lake.py`: `GridStore` đọc tách `oco2`/`gosat2`, DuckDB đọc gộp Parquet `source=oco2` + `source=gosat2` không lệch schema `sounding_id`.
- **Kiểm tra tích hợp thực tế (khi stack Docker chạy):**
  - Chạy thử `python -m co2.ingestion local --src d:/data/carbon/Co2Data --limit 5 --process --workers 0` cho cả `oco2` và `gosat2`, kiểm tra bản ghi `raw_files`, `processing_runs`, object trên SeaweedFS và API `/grid`, `/metadata`.
