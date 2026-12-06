# Nhập dữ liệu trạm (mục G) – Kế hoạch cài đặt

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Nhập 10 CSV số đo + 1 CSV danh mục trạm vào pipeline: RAW bất biến + `raw_files`, danh mục ở Postgres (`stations`), số đo chuẩn hóa ở Parquet, chuẩn hóa lại được từ RAW.

**Architecture:** Gói mới `co2.stations` gồm hàm thuần (`params`, `normalize`, `catalog_file`) và hai bước I/O (`ingest`, `process`) theo khuôn M1/M4: `ingest` tải RAW lên rồi đăng ký, `process` đọc RAW → Parquet + Postgres và ghi `processing_runs` (stage `station`, `params_hash`). Lưu trữ đi qua `co2.storage`.

**Tech Stack:** Python 3.12, pandas, pyarrow, SQLAlchemy 2 + GeoAlchemy2, Alembic, s3fs (qua `co2.storage`), pytest.

**Spec:** [../specs/2026-12-06-station-data-design.md](../specs/2026-12-06-station-data-design.md)

## Global Constraints

- Python `>=3.12,<3.13`; ruff `line-length = 100`; không thêm phụ thuộc mới vào `pyproject.toml`.
- Docstring, chú thích, thông báo lỗi bằng **tiếng Việt** như phần còn lại của repo.
- `co2.stations` **không import** `co2.ingestion`, `co2.processing`, `co2.orchestration`, `co2.api`; import nhẹ (không kéo `earthaccess`, `h5py`, `distributed`).
- Chỉ giao tiếp S3/Postgres qua `co2.storage`; mọi đường dẫn qua `co2.storage.paths`.
- RAW không ghi đè (`upload_file` không `overwrite`); khóa `raw_files` = `(source, product, version, file_name)`.
- Khóa số đo: `(station_id, parameter, time)`; khóa trạm: `station_code` (không dùng `stationId` của danh mục, đã bị Excel làm hỏng).
- Mã thoát CLI: 0 ổn; 1 có tệp lỗi; 2 sai tham số.
- Test cần Postgres/S3 gắn `@pytest.mark.integration` và dọn mọi object/CSDL tạm (xem `tests/conftest.py`).
- Windows: đặt `PYTHONIOENCODING=utf-8` khi in tiếng Việt; commit kết thúc bằng dòng `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`.
- Không sửa `src/co2/api/` và `pyproject.toml` (phiên U-1 đang làm). Migration phải giữ **một head** (`alembic heads`); nếu U2a.2 đã thêm head khác, đặt `down_revision` vào head hiện có trước khi commit.

## Review Focus

1. Hai tệp RAW cùng `station_id` trong một lượt `process` → tệp sau `ERROR`, không ghi đè Parquet của tệp trước (Task 5).
2. CSV chỉ có dòng tiêu đề hoặc toàn ô trống → `OK`, `n_total=0`, không ghi Parquet, `has_measurements` vẫn False (Task 5).
3. Tệp không giải mã được UTF-8 → dòng `ERROR` kèm lý do, các tệp còn lại vẫn xử lý, mã thoát 1 (Task 5).
4. Tên tệp có dấu cách/ngoặc (`Du_lieu_Tram_Full_fixed (1).csv`) và hai tệp làm sạch ra cùng tên → tên hợp lệ / lỗi rõ cho tệp thứ hai (Task 4).
5. Cùng tên tệp, nội dung đổi → `ingest` báo lỗi tệp đó (RAW bất biến), không ném ngoại lệ ra ngoài, tệp khác vẫn nhập (Task 4).

---

### Task 1: Tham số và chuẩn hóa số đo (hàm thuần)

**Files:**
- Create: `src/co2/stations/__init__.py` (chỉ docstring), `src/co2/stations/params.py`, `src/co2/stations/normalize.py`
- Test: `tests/stations/test_params.py`, `tests/stations/test_normalize.py`, `tests/stations/conftest.py`

**Interfaces:**
- Produces (`params.py`):
  - `PARAMETER_COLUMNS: dict[str, str]` – cột CSV → tên chuẩn, **copy nguyên** từ `STATION_PARAMS` của `legacy/m1-thu-nhận/config.py` (`"Độ ẩm"` và `"RH"` cùng → `humidity`; **không** có `"Wind Spd (sai)"`).
  - `QC_RANGES: dict[str, tuple[str, tuple[float, float], tuple[float, float]]]` – `(đơn vị, (ok_min, ok_max), (abs_min, abs_max))`, copy từ `STATION_QC` của legacy **trừ `co`** = `("ug/m3", (0, 15000), (0, 30000))`.
  - `MET_GROUP: tuple[str, ...]` – copy `STATION_MET_GROUP`.
  - `MISSING_TOKENS: frozenset[str]` – copy `STATION_MISSING_TOKENS`.
  - `@dataclass(frozen=True) StationParams(tz: str = "Asia/Ho_Chi_Minh", co_unit_threshold: float = 20.0, co_unit_factor: float = 1000.0, rules_version: str = "1")` với `to_dict() -> dict` (gồm cả bốn bảng hằng ở trên) và `hash() -> str` (12 ký tự hex SHA-1 của JSON `sort_keys=True`, như `processing.params.Params.hash`).
  - `STAGE = "station"`.
- Produces (`normalize.py`):
  - `MEASUREMENT_COLUMNS = ["time", "station_id", "parameter", "value_raw", "value", "unit", "qc_flag"]`
  - `@dataclass(frozen=True) NormalizeStats(n_rows: int, n_flag1: int, n_flag2: int, n_dup_dropped: int, n_non_numeric: int, n_bad_time: int, n_unit_fixed: int, ignored_columns: tuple[str, ...])`
  - `normalize_measurements(path: str | Path, params: StationParams = StationParams()) -> tuple[pd.DataFrame, NormalizeStats]` – `time` là `datetime64[ns, UTC]`, `qc_flag` là `int8`, sắp theo `(time, parameter)`.

- [ ] **Step 1: Viết `tests/stations/conftest.py`** với fixture `write_measurement_csv(tmp_path)` trả hàm `make(name, rows: list[dict], station="QN_TEST_KHIXQU") -> Path`: ghi CSV `utf-8-sig` có cột `stationId, stationCode, stationName, getTime` + các khóa của `rows` (mỗi `row` là `{"getTime": "2025-01-01T01:00:00", "CO": "3500", ...}`; ô thiếu để trống). Thêm `write_catalog_csv` tương tự cho Task 2 (cột `stationId,stationName,stationCode,createdAt,address,latitude,longtitude,status`).
- [ ] **Step 2: Viết test `test_params.py`:** `test_hash_stable` (hai `StationParams()` cùng băm, dài 12 hex), `test_hash_changes_with_tz_and_threshold` (đổi `tz="UTC"` hoặc `co_unit_threshold=10` → băm khác), `test_hash_covers_tables` (băm đổi khi `rules_version="2"`).
- [ ] **Step 3: Viết test `test_normalize.py`** (mỗi test là một CSV nhỏ qua fixture):
  - `test_timezone_local_to_utc`: `getTime=2025-01-01T01:00:00` → `time == pd.Timestamp("2024-12-31 18:00", tz="UTC")`.
  - `test_wide_to_long_maps_columns`: cột `CO, NO2, Tốc độ gió, Độ ẩm` → tập `parameter == {"co","no2","wind_speed","humidity"}`; cột `RH` cũng → `humidity`.
  - `test_missing_tokens_produce_no_row`: ô `""` và `"NaN"` không sinh dòng; ô `"abc"` tăng `n_non_numeric`.
  - `test_duplicates_keep_last`: hai dòng cùng `getTime`, NO2 = 1 rồi 2 → một dòng `value == 2`, `n_dup_dropped == 1`.
  - `test_unknown_column_ignored`: cột `Wind Spd (sai)` → không có dòng nào của nó, có trong `stats.ignored_columns`.
  - `test_co_unit_fixed_per_local_day`: ngày A có CO `[3500, 3600, 3400]` (giữ nguyên, `value == value_raw`), ngày B có CO `[1.1, 1.2, 1.0]` → `value == [1100, 1200, 1000]`, `value_raw == [1.1, 1.2, 1.0]`, `unit == "ug/m3"`, `n_unit_fixed == 3`.
  - `test_co_unit_day_is_local_date`: `getTime` 2025-02-28T23:00 CO=3500 và 2025-03-01T00:00, 01:00 CO=1.1, 1.2 → chỉ hai dòng tháng 3 bị nhân 1000 (nếu nhóm theo ngày UTC thì ba dòng cùng ngày, trung vị 1.2, và dòng 3500 bị nhân nhầm).
  - `test_qc_flags`: CO 20000 → flag 1; CO 40000 → flag 2; CO −9999 → flag 2; NO2 600 → flag 1; NO2 10001 → flag 2; NO2 100 → flag 0 (mỗi giá trị ở một giờ riêng, ngày riêng để không dính quy tắc đơn vị CO).
  - `test_pressure_fault_marks_met_group`: giờ có `Áp suất khí quyển=0` (flag 2) → `Nhiệt độ` cùng giờ có `qc_flag >= 1`; giờ khác không bị ảnh hưởng.
  - `test_bad_time_rows_dropped`: `getTime="không phải ngày"` → bị bỏ, `n_bad_time == 1`.
  - `test_multiple_stations_in_file_raises` và `test_missing_required_column_raises` (thiếu `stationCode` hoặc `getTime`) → `ValueError`.
  - `test_empty_file_returns_empty_frame`: chỉ có tiêu đề → DataFrame rỗng đúng `MEASUREMENT_COLUMNS`, `n_rows == 0`.
- [ ] **Step 4: Chạy để thấy FAIL:** `python -m pytest tests/stations -v` → lỗi import `co2.stations`.
- [ ] **Step 5: Cài `params.py` và `normalize.py`.** Đọc CSV với `dtype=str, keep_default_na=False, encoding="utf-8-sig"`; `station_id` = giá trị duy nhất của `stationCode` (strip). Thứ tự: parse giờ → bỏ dòng sai giờ → wide→long (cột trùng chỉ tiêu: cột đầu thắng) → khử trùng `(time, parameter)` giữ dòng cuối → sửa đơn vị CO theo ngày **địa phương** (trung vị CO của ngày trong `(0, co_unit_threshold)` thì nhân `co_unit_factor`) → `unit` lấy từ `QC_RANGES` → gán `qc_flag` (1 nếu ngoài `ok`, 2 nếu ngoài `abs`, rồi quy tắc `MET_GROUP`; port ý từ `apply_qc` ở `legacy/m1-thu-nhận/normalizers/station.py`, **không** dùng bảng QC của CO ở legacy). Giá trị không hữu hạn tính là không phải số.
- [ ] **Step 6: Chạy lại:** `python -m pytest tests/stations -v` → PASS; `ruff check src/co2/stations tests/stations`.
- [ ] **Step 7: Commit** `feat(stations): tham số và chuẩn hóa số đo trạm (hàm thuần)`.

---

### Task 2: Đọc tệp danh mục trạm (hàm thuần)

**Files:**
- Create: `src/co2/stations/catalog_file.py`
- Test: `tests/stations/test_catalog_file.py`

**Interfaces:**
- Consumes: `co2.domain.AOI`; fixture `write_catalog_csv` (Task 1).
- Produces: `CATALOG_COLUMNS = ["station_code", "name", "province", "station_type", "address", "latitude", "longitude", "coord_status", "active", "status_raw"]` và `parse_catalog(path: str | Path, aoi: tuple[float, float, float, float] = domain.AOI) -> pd.DataFrame` (một dòng mỗi `station_code`; `latitude/longitude` là `float64` có NaN; `active` là `bool`).

- [ ] **Step 1: Viết test:**
  - `test_columns_and_typo_column`: cột kinh độ tên `longtitude` được nhận; có `longitude` cũng được; kết quả có đúng `CATALOG_COLUMNS`.
  - `test_province_and_type`: tên `"Quảng Ninh: UBND TP Uông Bí (KK)"` → `province == "Quảng Ninh"`, `station_type == "KK"`; tên không có `:` → `province` là `None`.
  - `test_active_from_status`: `status "0"` → `active True`; `"4"` → `False`; `status_raw` giữ nguyên chuỗi.
  - `test_coord_status`: tọa độ đủ trong AOI → `ok`; thiếu kinh độ → `missing` và cả `latitude/longitude` thành NaN; `latitude=40` → `out_of_bounds` và thành NaN.
  - `test_duplicate_code_keeps_last`, `test_stationid_column_ignored` (kết quả không có `stationId`).
  - `test_missing_required_columns_raises`: thiếu `stationCode` hoặc `stationName` → `ValueError`.
- [ ] **Step 2: Chạy để thấy FAIL**, rồi **Step 3: cài `parse_catalog`** (đọc `dtype=str`, `utf-8-sig`; strip mọi chuỗi; chuỗi rỗng → `None`).
- [ ] **Step 4: Chạy PASS** (`python -m pytest tests/stations/test_catalog_file.py -v`) và `ruff check`.
- [ ] **Step 5: Commit** `feat(stations): đọc tệp danh mục trạm`.

---

### Task 3: Lưu trữ – đường dẫn, Parquet thường, bảng `stations`

**Files:**
- Modify: `src/co2/storage/paths.py`, `src/co2/storage/parquet_io.py`, `src/co2/storage/models.py`, `src/co2/storage/__init__.py`, `tests/storage/test_paths.py`, `tests/storage/test_parquet_io.py`, `tests/storage/test_migrations.py`
- Create: `src/co2/storage/station_catalog.py`, `migrations/versions/<rev>_bang_stations.py` (sinh bằng Alembic), `tests/storage/test_station_catalog.py`

**Interfaces:**
- Produces:
  - `paths.station_measurements_of(station_id: str) -> str` = `"processed/stations/measurements/station_id=<id>/part-0.parquet"` (qua `_segment`; id sai → `ValueError`). Không đổi `station_measurements_parquet` có sẵn.
  - `parquet_io.write_parquet(df: pd.DataFrame, path: str, *, compression: str = "zstd") -> int` (ghi đè nguyên tệp, trả số byte; đường dẫn phải đuôi `.parquet`) và `parquet_io.read_parquet(path: str, *, columns: list[str] | None = None) -> pd.DataFrame` (thiếu tệp → `FileNotFoundError`).
  - `models.Station` (bảng `stations`): `station_code Text PK`; `name Text NOT NULL`; `province, station_type, address, status_raw: Text NULL`; `latitude, longitude: Double NULL`; `geom: Geometry("POINT", 4326) NULL`; `coord_status: Text NOT NULL` với CHECK `IN ('ok','missing','out_of_bounds')`; `active: Boolean NOT NULL`; `has_measurements: Boolean NOT NULL server_default false`; `updated_at: DateTime(timezone=True) server_default now()`. Hằng `STATION_COORD_STATUSES = ("ok", "missing", "out_of_bounds")`.
  - `station_catalog.upsert_stations(df: pd.DataFrame, *, engine: Engine | None = None) -> int` – `df` có `CATALOG_COLUMNS`; chèn mới hoặc cập nhật mọi cột lấy từ CSV + `geom` + `updated_at`, **giữ** `has_measurements`; NaN → NULL; trả số dòng nhận vào.
  - `station_catalog.mark_has_measurements(codes: Iterable[str], *, engine: Engine | None = None) -> set[str]` – đặt `has_measurements = true` cho các mã có trong bảng, trả về tập mã **không** có trong bảng.
  - Cả hai xuất ở `co2.storage`.

- [ ] **Step 1: Viết test.**
  - `test_paths.py::test_station_measurements_of` (đúng chuỗi cho `QN_TNMT_KHICLN`) và `test_station_measurements_of_rejects_bad_id` (`"../x"`, `"a b"`, `""`).
  - `test_parquet_io.py` (integration, tiền tố `processed/_test_<uuid>/`, dọn sau test): ghi rồi đọc lại bằng nhau (kể cả dtype `datetime64[ns, UTC]` và `int8`); ghi lần hai cùng đường dẫn với dữ liệu khác → đọc ra dữ liệu mới; thiếu tệp → `FileNotFoundError`; đuôi sai → `ValueError`.
  - `test_station_catalog.py` (integration, fixture `migrated`): `test_upsert_inserts_and_sets_geom` (trạm `ok` có `geom` POINT đúng `ST_X/ST_Y`; trạm `missing` có `geom IS NULL`); `test_upsert_idempotent_and_updates` (gọi hai lần cùng dữ liệu → số dòng không đổi; đổi `name` rồi gọi lại → cập nhật); `test_upsert_keeps_has_measurements` (đặt true, upsert lại → vẫn true); `test_mark_has_measurements_returns_unknown` (hai mã có, một mã lạ → trả `{mã lạ}`); `test_coord_status_check_constraint` (giá trị lạ → lỗi CSDL).
  - `test_migrations.py`: thêm `stations` vào tập bảng mà `test_upgrade_creates_tables` / `test_downgrade_removes_tables` kiểm; `test_single_head` vẫn qua.
- [ ] **Step 2: Chạy FAIL:** `python -m pytest tests/storage/test_paths.py tests/storage/test_parquet_io.py tests/storage/test_station_catalog.py tests/storage/test_migrations.py -v` (stack Compose đang chạy).
- [ ] **Step 3: Cài `paths.station_measurements_of`, `write_parquet/read_parquet`, `Station`, `station_catalog.py`** (dùng `insert(...).on_conflict_do_update` như `catalog.upsert_product`; `geom` dựng bằng `geoalchemy2.shape.from_shape(Point(lon, lat), srid=4326)`).
- [ ] **Step 4: Sinh migration:** `alembic heads` (ghi lại head hiện tại) → `alembic revision --autogenerate -m "bang stations"` → **đọc lại tệp sinh ra** (kiểm có `Geometry`, CHECK, không kéo theo thay đổi bảng khác; sửa tay nếu autogenerate thêm gì ngoài `stations`, kể cả chỉ mục `idx_stations_geom` do GeoAlchemy2 tự tạo) → `alembic upgrade head` trên CSDL dev → `alembic heads` còn **một** head.
- [ ] **Step 5: Chạy PASS** các test ở Step 2 + `ruff check src/co2/storage tests/storage`.
- [ ] **Step 6: Commit** `feat(storage): bảng stations, Parquet thường và đường dẫn số đo theo trạm`.

---

### Task 4: Bước `ingest` (RAW + `raw_files`)

**Files:**
- Create: `src/co2/stations/ingest.py`
- Test: `tests/stations/test_ingest.py`; mở rộng `tests/stations/conftest.py` với fixture `station_batch` (sinh `batch = f"vtest{uuid4().hex[:8]}"`, `yield batch`, rồi xóa `raw/stations/<batch>` trên S3 và các dòng `raw_files` `source='station'` của batch đó)

**Interfaces:**
- Consumes: `paths.raw_station`, `paths.normalize_version`, `storage.upload_file`, `storage.file_sha256`, `storage.register_raw_file`, `storage.get_raw_file`.
- Produces:
  - `SOURCE = "station"`; `PRODUCT_MEASUREMENTS = "measurements"`; `PRODUCT_CATALOG = "catalog"`.
  - `sanitize_file_name(name: str) -> str` – thay mọi ký tự ngoài `[A-Za-z0-9._-]` bằng `_`, gộp `_` liên tiếp, bỏ `_` đầu/cuối tên gốc (`"Du_lieu_Tram_Full_fixed (1).csv"` → `"Du_lieu_Tram_Full_fixed_1.csv"`); kết quả rỗng → `ValueError`.
  - `classify_csv(path: str | Path) -> str | None` – đọc **chỉ dòng tiêu đề** (`utf-8-sig`): có `stationCode` và `getTime` → `"measurements"`; có `stationCode` và `stationName` và cột vĩ độ (`latitude`) → `"catalog"`; còn lại hoặc không đọc được → `None`.
  - `@dataclass(frozen=True) IngestFileResult(source_name: str, file_name: str, kind: str | None, raw_file_id: int | None, created: bool, uploaded: bool, error: str | None)`.
  - `@dataclass(frozen=True) IngestSummary(batch: str, results: tuple[IngestFileResult, ...], skipped: tuple[str, ...])` với thuộc tính `n_new`, `n_errors`, `exit_code` (0 nếu không có lỗi, 1 nếu có) và `format() -> str`.
  - `ingest_stations(src_dir: str | Path, *, batch: str = "v1", engine=None, fs=None) -> IngestSummary` – duyệt `*.csv` trong `src_dir` (không đệ quy, theo thứ tự tên); tệp `classify_csv` ra `None` vào `skipped`; mỗi tệp: tính SHA-256, kiểm tra không đụng tên với tệp khác trong cùng lượt, `upload_file` rồi `register_raw_file(source, product=kind, version=batch, file_name=<tên sạch>, object_key, size_bytes, checksum)`. Lỗi từng tệp (`FileExistsError`, `ValueError`, `OSError`) thành `error`, không ném ra.

- [ ] **Step 1: Viết test** (integration; thư mục nguồn tạm có 2 CSV số đo, 1 danh mục tên `Du_lieu_Tram_Full_fixed (1).csv`, 1 CSV lạ không có `stationCode`):
  - `test_sanitize_file_name` (ví dụ trên + `"a  b.csv" → "a_b.csv"`, `"!!!" → ValueError`) và `test_classify_csv` (không cần S3).
  - `test_ingest_registers_and_uploads`: 3 kết quả không lỗi, `skipped == ("<tên CSV lạ>",)`; `raw_files` có 2 dòng `product='measurements'` + 1 dòng `product='catalog'`, `source='station'`, `version == normalize_version(batch)`, `file_name` của danh mục là `Du_lieu_Tram_Full_fixed_1.csv`, `object_key == f"raw/stations/{batch}/Du_lieu_Tram_Full_fixed_1.csv"`, `time_start IS NULL`; object có trên S3 và checksum lưu kèm bằng `file_sha256` của tệp nguồn.
  - `test_ingest_is_idempotent`: chạy lần hai → `n_new == 0`, mọi `uploaded False`, số dòng `raw_files` không đổi.
  - `test_changed_content_same_name_reports_error` *(Review Focus 5)*: sửa nội dung một CSV số đo rồi chạy lại → kết quả của tệp đó có `error` chứa tên tệp, `exit_code == 1`, các tệp còn lại không lỗi, không có ngoại lệ.
  - `test_sanitized_name_collision_reports_error` *(Review Focus 4)*: hai tệp `a b.csv` và `a_b.csv` → tệp đến sau có `error`, tệp đến trước được nhập.
- [ ] **Step 2: Chạy FAIL** (`python -m pytest tests/stations/test_ingest.py -v`), **Step 3: cài `ingest.py`**, **Step 4: chạy PASS** + `ruff check`.
- [ ] **Step 5: Commit** `feat(stations): bước ingest – RAW và đăng ký raw_files`.

---

### Task 5: Bước `process` (Parquet + `stations` + `processing_runs`)

**Files:**
- Create: `src/co2/stations/process.py`
- Test: `tests/stations/test_process.py`; mở rộng fixture `station_batch` (Task 4) để xóa thêm tiền tố `processed/_test_<batch>` và các dòng `processing_runs` liên quan; bảng `stations` của test dùng CSDL tạm (`migrated`) nên không cần dọn.

**Interfaces:**
- Consumes: Task 1 (`StationParams`, `normalize_measurements`, `STAGE`), Task 2 (`parse_catalog`), Task 3 (`paths.station_measurements_of`, `write_parquet`, `upsert_stations`, `mark_has_measurements`), `storage.download_file`, `storage.list_raw_files`, `storage.filter_needing_processing`, `storage.record_processing_run`; Task 4 (`SOURCE`, `PRODUCT_*`).
- Produces:
  - `@dataclass(frozen=True) ProcessFileResult(raw_file_id: int, file_name: str, kind: str, status: str, station_id: str | None, n_rows: int, error: str | None)` với `status` ∈ `OK | ERROR | SKIPPED`.
  - `@dataclass(frozen=True) ProcessSummary(batch: str, results: tuple[ProcessFileResult, ...], stations_upserted: int, unknown_stations: tuple[str, ...])` với `n_ok`, `n_skipped`, `n_errors`, `exit_code` (1 nếu `n_errors > 0`) và `format()`.
  - `process_stations(*, batch: str = "v1", params: StationParams = StationParams(), force: bool = False, prefix: str = paths.PROCESSED, engine=None, fs=None) -> ProcessSummary` – `prefix` thay tiền tố `processed` của đường dẫn Parquet (để test cô lập, như `processing.writer.Layout`).

- [ ] **Step 1: Viết test** (integration; dựng bằng `ingest_stations` rồi `process_stations(batch=station_batch, prefix=..., engine=migrated)`; danh mục mẫu có 3 trạm, hai trong số đó có tệp số đo, và một tệp số đo thứ ba thuộc trạm không có trong danh mục):
  - `test_process_writes_parquet_and_catalog`: Parquet nằm ở `prefix + paths.station_measurements_of(code)[len("processed"):]`, đọc ra đúng `MEASUREMENT_COLUMNS`, số dòng bằng `stats.n_rows` của `normalize_measurements` trên cùng tệp; bảng `stations` có đủ 3 dòng; `has_measurements` đúng cho hai trạm; trạm thứ ba nằm trong `unknown_stations`; `processing_runs` có một dòng `stage='station'`, `status='OK'`, `params_hash == params.hash()` cho mỗi tệp, `n_total` = số dòng, `n_qc` = số dòng `qc_flag == 0`.
  - `test_rerun_skips_everything`: lần hai → mọi kết quả `SKIPPED`, không có dòng `processing_runs` mới. `test_force_reprocesses`: `force=True` → `OK` và có dòng mới.
  - `test_changed_params_reprocess`: `StationParams(tz="UTC")` → xử lý lại; cột `time` của Parquet đổi đúng 7 giờ so với lần trước.
  - `test_empty_csv_ok_without_parquet` *(Review Focus 2)*: CSV chỉ có tiêu đề → `OK`, `n_rows == 0`, không có object Parquet, `has_measurements` False.
  - `test_undecodable_file_isolated` *(Review Focus 3)*: một tệp RAW chứa byte `0xff 0xfe 0x00` không phải UTF-8 hợp lệ → kết quả `ERROR` kèm `error`, dòng `processing_runs` `ERROR`, tệp còn lại `OK`, `exit_code == 1`; chạy lại sau khi không đổi gì vẫn thử lại tệp lỗi (không `SKIPPED`).
  - `test_duplicate_station_in_run_errors` *(Review Focus 1)*: hai tệp RAW cùng `stationCode` → tệp có `raw_file_id` lớn hơn `ERROR` với lý do nêu mã trạm và tên tệp kia; Parquet vẫn là của tệp đầu.
- [ ] **Step 2: Chạy FAIL**, **Step 3: cài `process.py`:** lấy `raw_files` của `(source, batch)` bằng `list_raw_files`, chỉ `status == 'REGISTERED'`; xử lý các tệp `catalog` trước (theo `id`), rồi các tệp `measurements` (theo `id`). Mỗi tệp: tải về thư mục tạm riêng bằng `download_file(..., expected_checksum=record.checksum)` (xóa trong `finally`), `try/except Exception` → dòng `ERROR`; thành công → `record_processing_run(status="OK", n_total, n_qc, elapsed_s)`. Danh mục: `parse_catalog` → `upsert_stations`, `n_total` = số trạm. Số đo: nếu có dòng thì `write_parquet(df, ...)`, theo dõi `station_id → file_name` trong lượt để phát hiện trùng; sau cùng `mark_has_measurements` cho các trạm đã ghi và gom tập trả về vào `unknown_stations`. `filter_needing_processing(ids, stage=STAGE, params_hash=params.hash(), force=force)` quyết định tệp nào chạy, phần còn lại là `SKIPPED`.
- [ ] **Step 4: Chạy PASS** (`python -m pytest tests/stations -v`) + `ruff check`.
- [ ] **Step 5: Commit** `feat(stations): bước process – Parquet số đo, bảng stations, processing_runs`.

---

### Task 6: CLI, kiểm tra bố cục gói, tài liệu và chạy trên dữ liệu thật

**Files:**
- Create: `src/co2/stations/__main__.py`, `tests/stations/test_cli.py`
- Modify: `tests/test_package_layout.py`, `docs/architecture.md`, `docs/scope-mvp.md`, `docs/task_checklist.md`, `docs/session.md`

**Interfaces:**
- Consumes: `ingest_stations`, `process_stations`, `IngestSummary`, `ProcessSummary` (Task 4, 5).
- Produces: `build_parser() -> argparse.ArgumentParser` và `main(argv: list[str] | None = None) -> int`; lệnh `python -m co2.stations ingest --src DIR [--batch v1]` và `python -m co2.stations process [--batch v1] [--force]`, cùng `-v`, `--env-file` (mặc định nạp `.env`, `deploy/.env`, sao chép cách `co2.ingestion.__main__._load_env`, **không import** từ đó).

- [ ] **Step 1: Viết test.** `test_cli.py` (không cần Postgres/S3, `monkeypatch` hai hàm `ingest_stations`/`process_stations` trả summary giả): `test_ingest_parses_args` (`--src` bắt buộc, `--batch` mặc định `v1`), `test_process_force_flag`, `test_exit_code_propagates` (summary có lỗi → `main` trả 1), `test_missing_src_dir_returns_2` (thư mục không tồn tại, không gọi `ingest_stations`), `test_no_subcommand_exits_2`. `test_package_layout.py`: thêm `("co2.stations", ["co2.ingestion", "co2.processing", "co2.orchestration", "co2.api"])` vào danh sách không phụ thuộc nhau, thêm `co2.stations` vào danh sách import nhẹ (`earthaccess`, `h5py`, `distributed`) và vào `test_import_ingestion_and_processing`.
- [ ] **Step 2: Chạy FAIL**, **Step 3: cài `__main__.py`** (`sys.stdout.reconfigure(encoding="utf-8")`, in `summary.format()`, trả `summary.exit_code`), **Step 4: chạy PASS:** `python -m pytest tests -m "not integration" -q` rồi `python -m pytest tests/stations tests/storage -q` (đủ stack) và `ruff check .`.
- [ ] **Step 5: Chạy trên dữ liệu thật (stack dev đang chạy, `alembic upgrade head` đã chạy):**
  ```powershell
  $env:PYTHONIOENCODING = "utf-8"
  python -m co2.stations ingest --src stations --batch v1
  python -m co2.stations process --batch v1
  python -m co2.stations process --batch v1
  ```
  Kỳ vọng: ingest nhập **11** tệp, 0 lỗi; `process` lần một **11 OK**, `stations` có **121** dòng với `has_measurements = true` đúng **10** dòng, 10 tệp Parquet dưới `processed/stations/measurements/`, `unknown_stations` rỗng; `process` lần hai **11 SKIPPED**. Kiểm bằng DuckDB hoặc pandas trên `QN_TNMT_KHICLN`: `min(time)` = `2024-12-31 18:00:00+00:00`; trung vị `co` tháng 2025-01 và tháng 2025-06 **cùng bậc độ lớn** (cỡ 10³ µg/m³) sau khi sửa đơn vị. Ghi số dòng thực tế vào `session.md`.
- [ ] **Step 6: Cập nhật tài liệu:** `architecture.md` (mục "Dữ liệu trạm": bỏ cảnh báo "đang xem xét lại", ghi mô hình lai + hai bước + `station_id` partition; bảng `stations` ở mục M3; mục 6 thêm đường dẫn `station_id=<mã>/part-0.parquet`; mục 7 thêm `co2.stations`; M1.4 thành **Xong**), `scope-mvp.md` mục 4 (bỏ cảnh báo, ghi: vẫn nhập một lần nhưng là dữ liệu chính thức, bảng Postgres `stations` nay có), `task_checklist.md` mục G (đánh dấu các việc đã làm, ghi rõ phần hoãn: DAG trạm, ghép sounding↔trạm, endpoint `/stations`, nới ràng buộc champion), `session.md` (một dòng nhật ký: G xong, số liệu thực tế, đơn vị/múi giờ vẫn chờ xác nhận).
- [ ] **Step 7: Commit** `feat(stations): CLI python -m co2.stations và tài liệu mục G`.
