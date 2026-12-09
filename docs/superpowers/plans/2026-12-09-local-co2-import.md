# Import dữ liệu cục bộ OCO-2 & GOSAT-2 — Kế hoạch triển khai

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Xây dựng chức năng CLI cho phép người dùng chọn thư mục bất kỳ trên máy host để import dữ liệu **OCO-2 (`.nc4`, v11.2r/v11.3r)** và **GOSAT-2 (`.h5`, v0220/v0221)** vào đúng luồng hiện tại: S3 `raw` + Postgres `raw_files` (M1) → QC/AOI/GeoParquet + Zarr tách theo nguồn + `processing_runs` (M4) → Airflow (`dag_process_xco2`) & API (`repo`, `grid`).

**Architecture:** Mở rộng `co2.domain` và `co2.storage.paths` để hỗ trợ nhận diện phiên bản OCO-2/GOSAT-2 và tách đường dẫn Zarr theo `source` (giữ nguyên đường dẫn Zarr OCO-2 cũ). Mở rộng `co2.ingestion` thêm validator/registrar GOSAT-2 và subcommand `local` quét đệ quy thư mục host (khử trùng tên tệp, đối chiếu `raw_files`, tùy chọn `--limit`/`--start`/`--end`/`--dry-run`/`--process`). Mở rộng `co2.processing` (`discover`, `reader`, `qc`, `writer`, `pipeline`, `monthly`), `co2.orchestration` + `dag_process_xco2`, và `co2.api` (`repo`, `grid`) để xử lý đa phiên bản OCO-2 và GOSAT-2 xuyên suốt.

**Tech Stack:** Python 3.12, h5py, numpy, pandas, geopandas, shapely, xarray, zarr, SQLAlchemy 2, fsspec/s3fs, FastAPI, DuckDB, pytest, ruff.

## Global Constraints

- Không phá vỡ ranh giới package do [tests/test_package_layout.py](file:///d:/Research/BigData/AirFlow/tests/test_package_layout.py) kiểm tra:
  - `co2.domain` không được import `co2.ingestion`, `co2.processing`, `co2.storage`, `co2.api`.
  - `co2.ingestion` không được import `co2.processing`, `co2.orchestration`, `co2.api` ở top-level; hàm `--process` trong `co2.ingestion.__main__` phải import `co2.processing` **bên trong nhánh thực thi CLI**, không đặt ở `co2.ingestion` hay `co2.ingestion.local` ở mức module.
  - Thư viện nặng (`h5py`, `earthaccess`, `distributed`) phải import **bên trong hàm**, không import ở đầu module.
- RAW bất biến trên S3; kiểm tra/upload rồi mới đăng ký `raw_files`; chạy lại cùng tham số phải idempotent.
- Driver M4 là nơi duy nhất ghi Zarr, Parquet và `processing_runs`; worker Dask chỉ tính.
- Khi `source == "oco2"`, đường dẫn Zarr giữ nguyên `processed/grid/xco2_{daily,monthly}_<res>.zarr`; nguồn khác dùng `processed/grid/<source>/xco2_{daily,monthly}_<res>.zarr`.
- Tiếng Việt trên console Windows: CLI giữ `sys.stdout.reconfigure(encoding="utf-8")`.
- Kiểm thử bằng `.venv\Scripts\python -m pytest` và `.venv\Scripts\python -m ruff check .`.

---

## File Structure

| Tệp | Vai trò |
| --- | --- |
| `src/co2/domain.py` | Thêm hằng số GOSAT-2 (`GOSAT2_SOURCE`, `GOSAT2_PRODUCT`, `GOSAT2_VARS`), hàm parse ngày/version cho OCO-2 & GOSAT-2 (`oco2_version_from_name`, `gosat2_day_from_name`, `gosat2_version_from_name`, `sounding_day_from_name`, `detect_sounding_source`, `default_product_for`) |
| `src/co2/storage/paths.py` | Thêm `raw_gosat2(version, day, file_name)`; thêm tham số `source: str = "oco2"` vào `grid_xco2_zarr` và `grid_xco2_monthly_zarr` |
| `src/co2/ingestion/validator.py` | Thêm `validate_gosat2(...)` kiểm tra HDF5 GOSAT-2, thời gian ISO-8601 UTC, đối chiếu ngày và footprint AOI |
| `src/co2/ingestion/registrar.py` | Mở rộng `ingest_local_file(...)` tự nhận diện `source`/`product`/`version` hoặc nhận tường minh cho cả `oco2` và `gosat2` |
| `src/co2/ingestion/local.py` | **Mới**: `scan_local_files()`, `ingest_local_dir()`, `LocalIngestSummary` (quét đệ quy, khử trùng trên đĩa, lọc ngày/limit, đối chiếu `raw_files`, `--dry-run`) |
| `src/co2/ingestion/__main__.py` | Thêm subcommand `local` (`--src`, `--source`, `--start`, `--end`, `--limit`, `--version`, `--dry-run`, `--retry-rejected`, `--process`, `--workers`, `--dask-address`) giữ nguyên CLI cũ |
| `src/co2/processing/discover.py` | Thêm `source` và `version` vào `RawTask`; mặc định `version=None` (lấy mọi version `REGISTERED` của nguồn, chọn bản `(version, file_name)` cao nhất mỗi ngày) |
| `src/co2/processing/reader.py` | Thêm `read_gosat2()` (chuyển `soundingUniqueID` thành `uint64`), `read_raw()` rẽ nhánh theo `task.source` |
| `src/co2/processing/qc.py` | Bổ sung `df["time"].notna()` trong `qc_mask()` |
| `src/co2/processing/writer.py` | `Layout.grid_zarr` / `grid_monthly_zarr` nhận `source`; `init_grid_store` / `init_monthly_store` / `write_grid_day` / `write_grid_month` truyền `source` |
| `src/co2/processing/pipeline.py` | `run()` nhận `product=None`, `version=None`, truyền `task.version` cho `write_soundings_day` và `source` cho `init_grid_store`/`write_grid_day` |
| `src/co2/processing/monthly.py` | `run_monthly()` truyền `source` cho `grid_zarr` và `init_monthly_store`/`write_grid_month`; CLI thêm `--source {oco2,gosat2,all}` |
| `src/co2/processing/__main__.py` | CLI thêm `--source {oco2,gosat2,all}` (mặc định `oco2`) |
| `src/co2/orchestration.py` | `process_step()` & `monthly_step()` hỗ trợ chạy đa nguồn (`oco2`, `gosat2`) và giữ tương thích ngược với caller cũ |
| `dags/dag_process_xco2.py` | Truyền `ok_days_by_source` (nếu có) sang `aggregate_monthly`, cập nhật mô tả |
| `src/co2/api/repo.py` | `applicable` cho phép cả `oco2` và `gosat2` hiển thị trạng thái xử lý ở Admin |
| `src/co2/api/grid.py` | `GridStore` cache theo `(source, kind)`; endpoint `/grid/*` thêm query `source: Literal["oco2", "gosat2"] = "oco2"` |

---

### Task 1: Mở rộng `co2.domain` và `co2.storage.paths` cho GOSAT-2 & đa phiên bản

**Files:**
- Modify: `src/co2/domain.py:26-60`
- Modify: `src/co2/storage/paths.py:64-90`
- Test: `tests/test_domain.py`, `tests/storage/test_paths.py`

**Interfaces:**
- Produces in `co2.domain`:
  - `GOSAT2_SOURCE = "gosat2"`, `GOSAT2_PRODUCT = "GOSAT2_FTS_L2_SWFP"`
  - `GOSAT2_VARS: dict[str, str]`
  - `oco2_version_from_name(file_name: str) -> str`
  - `gosat2_day_from_name(file_name: str) -> date`
  - `gosat2_version_from_name(file_name: str) -> str`
  - `detect_sounding_source(file_name: str) -> str`
  - `sounding_day_from_name(source: str, file_name: str) -> date`
  - `sounding_version_from_name(source: str, file_name: str) -> str`
  - `default_product_for(source: str) -> str`
- Produces in `co2.storage.paths`:
  - `raw_gosat2(version: str, day: date, file_name: str) -> str`
  - `grid_xco2_zarr(resolution_deg: float = 0.1, source: str = "oco2") -> str`
  - `grid_xco2_monthly_zarr(resolution_deg: float = 0.1, source: str = "oco2") -> str`

- [ ] **Step 1: Write failing tests for `co2.domain` and `co2.storage.paths`**

Append to `tests/test_domain.py`:
```python
def test_oco2_version_from_name():
    assert domain.oco2_version_from_name("oco2_LtCO2_230201_B11210Ar_240918225510s.nc4") == "11.2r"
    assert domain.oco2_version_from_name("oco2_LtCO2_250201_B11211Ar_250327230321s.nc4") == "11.2r"
    assert domain.oco2_version_from_name("oco2_LtCO2_260101_B11300Ar_260529211516s.nc4") == "11.3r"
    with pytest.raises(ValueError):
        domain.oco2_version_from_name("foo.nc4")


def test_gosat2_day_and_version_from_name():
    n1 = "GOSAT2TFTS220210120_02SWFPV0220000018.h5"
    n2 = "GOSAT2TFTS220250113_02SWFPV0221020022.h5"
    assert domain.gosat2_day_from_name(n1) == date(2021, 1, 20)
    assert domain.gosat2_version_from_name(n1) == "0220"
    assert domain.gosat2_day_from_name(n2) == date(2025, 1, 13)
    assert domain.gosat2_version_from_name(n2) == "0221"
    for bad in ("GOSAT2TFTS220211301_02SWFPV0220.h5", "other.h5"):
        with pytest.raises(ValueError):
            domain.gosat2_day_from_name(bad)


def test_detect_sounding_source_and_dispatch():
    oco = "oco2_LtCO2_230201_B11210Ar_240918225510s.nc4"
    gos = "GOSAT2TFTS220210120_02SWFPV0220000018.h5"
    assert domain.detect_sounding_source(oco) == "oco2"
    assert domain.detect_sounding_source(gos) == "gosat2"
    assert domain.sounding_day_from_name("gosat2", gos) == date(2021, 1, 20)
    assert domain.sounding_version_from_name("oco2", oco) == "11.2r"
    assert domain.default_product_for("oco2") == domain.OCO2_SHORT_NAME
    assert domain.default_product_for("gosat2") == domain.GOSAT2_PRODUCT
```

Append to `tests/storage/test_paths.py`:
```python
def test_raw_gosat2_and_grid_by_source():
    d = date(2021, 1, 20)
    assert (
        paths.raw_gosat2("0220", d, "GOSAT2TFTS220210120_02SWFPV0220000018.h5")
        == "raw/gosat2/v0220/2021/01/20/GOSAT2TFTS220210120_02SWFPV0220000018.h5"
    )
    assert paths.grid_xco2_zarr(0.1) == "processed/grid/xco2_daily_0p1deg.zarr"
    assert paths.grid_xco2_zarr(0.1, source="oco2") == "processed/grid/xco2_daily_0p1deg.zarr"
    assert paths.grid_xco2_zarr(0.1, source="gosat2") == "processed/grid/gosat2/xco2_daily_0p1deg.zarr"
    assert paths.grid_xco2_monthly_zarr(0.1, source="gosat2") == "processed/grid/gosat2/xco2_monthly_0p1deg.zarr"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv\Scripts\python -m pytest tests/test_domain.py tests/storage/test_paths.py -v`
Expected: FAIL (`AttributeError: module 'co2.domain' has no attribute 'oco2_version_from_name'`)

- [ ] **Step 3: Implement `domain.py` and `paths.py`**

Edit `src/co2/domain.py`:
```python
# Sản phẩm GOSAT-2 FTS-2 SWIR Level 2 Full-Physics
GOSAT2_SOURCE = "gosat2"
GOSAT2_PRODUCT = "GOSAT2_FTS_L2_SWFP"
GOSAT2_VARS: dict[str, str] = {
    "xco2": "RetrievalResult/xco2",
    "xco2_uncertainty": "RetrievalResult/xco2_uncert",
    "xco2_quality_flag": "RetrievalResult/xco2_quality_flag",
    "latitude": "SoundingGeometry/latitude",
    "longitude": "SoundingGeometry/longitude",
    "time": "SoundingAttribute/observationTime",
}
GOSAT2_SOUNDING_ID_VAR = "SoundingAttribute/soundingUniqueID"

_OCO2_NAME = re.compile(r"^oco2_LtCO2_(\d{2})(\d{2})(\d{2})_")
_OCO2_BUILD = re.compile(r"^oco2_LtCO2_\d{6}_B(\d{2})(\d)\d+[A-Za-z]*_")
_GOSAT2_NAME = re.compile(r"^GOSAT2TFTS2(\d{4})(\d{2})(\d{2})_02SWFPV(\d{4})\d+\.h5$")


def oco2_version_from_name(file_name: str) -> str:
    """Suy phiên bản sản phẩm từ mã build trong tên tệp OCO-2 Lite (vd ``B11210Ar`` → ``11.2r``)."""
    m = _OCO2_BUILD.match(file_name)
    if not m:
        raise ValueError(f"không suy được version từ tên tệp OCO-2: {file_name!r}")
    major, minor = m.groups()
    return f"{int(major)}.{int(minor)}r"


def gosat2_day_from_name(file_name: str) -> date:
    """Ngày UTC ghi trong tên tệp GOSAT-2 (``GOSAT2TFTS2YYYYMMDD_02SWFPV...h5``)."""
    m = _GOSAT2_NAME.match(file_name)
    if not m:
        raise ValueError(
            f"không phải tên tệp GOSAT-2 (GOSAT2TFTS2YYYYMMDD_02SWFPV...h5): {file_name!r}"
        )
    yyyy, mm, dd, _ = (int(g) for g in m.groups())
    try:
        return date(yyyy, mm, dd)
    except ValueError:
        raise ValueError(f"ngày không hợp lệ trong tên tệp GOSAT-2: {file_name!r}") from None


def gosat2_version_from_name(file_name: str) -> str:
    """Phiên bản sản phẩm trong tên tệp GOSAT-2 (vd ``V0220`` → ``0220``)."""
    m = _GOSAT2_NAME.match(file_name)
    if not m:
        raise ValueError(f"không suy được version từ tên tệp GOSAT-2: {file_name!r}")
    return m.group(4)


def detect_sounding_source(file_name: str) -> str:
    """Nhận diện nguồn vệ tinh (``oco2`` hoặc ``gosat2``) từ tên tệp."""
    if _OCO2_NAME.match(file_name):
        return OCO2_SOURCE
    if _GOSAT2_NAME.match(file_name):
        return GOSAT2_SOURCE
    raise ValueError(f"không nhận diện được nguồn dữ liệu từ tên tệp: {file_name!r}")


def sounding_day_from_name(source: str, file_name: str) -> date:
    if source == OCO2_SOURCE:
        return oco2_day_from_name(file_name)
    if source == GOSAT2_SOURCE:
        return gosat2_day_from_name(file_name)
    raise ValueError(f"nguồn không hỗ trợ: {source!r}")


def sounding_version_from_name(source: str, file_name: str) -> str:
    if source == OCO2_SOURCE:
        return oco2_version_from_name(file_name)
    if source == GOSAT2_SOURCE:
        return gosat2_version_from_name(file_name)
    raise ValueError(f"nguồn không hỗ trợ: {source!r}")


def default_product_for(source: str) -> str:
    if source == OCO2_SOURCE:
        return OCO2_SHORT_NAME
    if source == GOSAT2_SOURCE:
        return GOSAT2_PRODUCT
    raise ValueError(f"nguồn không hỗ trợ: {source!r}")
```

Edit `src/co2/storage/paths.py`:
```python
def raw_gosat2(version: str, day: date, file_name: str) -> str:
    """raw/gosat2/<version>/YYYY/MM/DD/<tên tệp gốc>"""
    return f"{RAW}/gosat2/{normalize_version(version)}/{_ymd(day)}/{_segment(file_name, 'file_name')}"


def grid_xco2_zarr(resolution_deg: float = 0.1, source: str = "oco2") -> str:
    """processed/grid/xco2_daily_<res>.zarr (oco2) hoặc processed/grid/<source>/xco2_daily_<res>.zarr."""
    tag = res_tag(resolution_deg)
    if source == "oco2":
        return f"{PROCESSED}/grid/xco2_daily_{tag}.zarr"
    return f"{PROCESSED}/grid/{_segment(source, 'source')}/xco2_daily_{tag}.zarr"


def grid_xco2_monthly_zarr(resolution_deg: float = 0.1, source: str = "oco2") -> str:
    """processed/grid/xco2_monthly_<res>.zarr (oco2) hoặc processed/grid/<source>/xco2_monthly_<res>.zarr."""
    tag = res_tag(resolution_deg)
    if source == "oco2":
        return f"{PROCESSED}/grid/xco2_monthly_{tag}.zarr"
    return f"{PROCESSED}/grid/{_segment(source, 'source')}/xco2_monthly_{tag}.zarr"
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv\Scripts\python -m pytest tests/test_domain.py tests/storage/test_paths.py tests/test_package_layout.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/co2/domain.py src/co2/storage/paths.py tests/test_domain.py tests/storage/test_paths.py
git commit -m "feat(domain,paths): ho tro nhan dien version OCO-2/GOSAT-2 va tach Zarr theo nguon"
```

---

### Task 2: Validator GOSAT-2 (`validate_gosat2`) và mở rộng `ingest_local_file` cho OCO-2 + GOSAT-2

**Files:**
- Modify: `src/co2/ingestion/validator.py:66-156`
- Modify: `src/co2/ingestion/registrar.py:53-126`
- Modify: `src/co2/ingestion/__init__.py`
- Create: `tests/ingestion/test_gosat2_validator.py`
- Modify: `tests/ingestion/test_ingest_local_file.py`

**Interfaces:**
- Consumes: `domain.GOSAT2_VARS`, `domain.detect_sounding_source`, `domain.sounding_day_from_name`, `domain.sounding_version_from_name`, `domain.default_product_for`, `paths.raw_oco2`, `paths.raw_gosat2`
- Produces:
  - `validate_gosat2(path, *, day=None, expected_checksum=None, aoi=AOI, var_map=GOSAT2_VARS) -> Validation`
  - `ingest_local_file(path, *, source=None, product=None, version=None, expected_checksum=None, engine=None, fs=None) -> IngestResult`

- [ ] **Step 1: Write failing tests for GOSAT-2 validator & registrar**

Create `tests/ingestion/test_gosat2_validator.py`:
```python
"""Test validator GOSAT-2 HDF5 trên tệp giả lập nhỏ; không cần Postgres/S3."""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np
import pytest

from co2.domain import GOSAT2_VARS
from co2.ingestion.validator import validate_gosat2
from co2.storage.raw_io import file_sha256

DAY = date(2021, 1, 20)


def make_gosat2_file(
    path: Path,
    *,
    day: date = DAY,
    lat=(10.0, 12.0, -50.0),
    lon=(105.0, 108.0, 170.0),
    times: list[bytes] | None = None,
    drop: str | None = None,
) -> Path:
    import h5py

    n = len(lat)
    if times is None:
        times = [
            f"{day:%Y-%m-%d}T00:0{i}:00.123456Z".encode("ascii") for i in range(n)
        ]
    datasets = {
        "SoundingGeometry/latitude": np.asarray(lat, dtype="f4"),
        "SoundingGeometry/longitude": np.asarray(lon, dtype="f4"),
        "SoundingAttribute/observationTime": np.asarray(times, dtype="|S27"),
        "SoundingAttribute/soundingUniqueID": np.asarray(
            [f"{day:%Y%m%d}_082_{i:04d}".encode("ascii") for i in range(n)], dtype="|S17"
        ),
        "RetrievalResult/xco2": np.linspace(412.0, 415.0, n, dtype="f4"),
        "RetrievalResult/xco2_uncert": np.full(n, 0.6, dtype="f4"),
        "RetrievalResult/xco2_quality_flag": np.zeros(n, dtype="i1"),
    }
    with h5py.File(path, "w") as f:
        for k, arr in datasets.items():
            if k == drop:
                continue
            f[k] = arr
    return path


def test_valid_gosat2_file(tmp_path):
    p = make_gosat2_file(tmp_path / "GOSAT2TFTS220210120_02SWFPV0220000018.h5")
    v = validate_gosat2(p, day=DAY)
    assert v.ok and v.reject_reason is None
    assert v.checksum == file_sha256(p)
    assert v.info.n_total == 3 and v.info.n_aoi == 2
    assert v.info.footprint.bounds == (105.0, 10.0, 108.0, 12.0)
    assert v.info.time_start == datetime(2021, 1, 20, 0, 0, 0, 123456, tzinfo=UTC)


@pytest.mark.parametrize("missing", list(GOSAT2_VARS.values()))
def test_gosat2_missing_var_rejected(tmp_path, missing):
    p = make_gosat2_file(tmp_path / "m.h5", drop=missing)
    v = validate_gosat2(p, day=DAY)
    assert not v.ok and "thiếu biến" in v.reject_reason


def test_gosat2_invalid_times_rejected(tmp_path):
    p = make_gosat2_file(tmp_path / "bad_t.h5", times=[b'"-"', b'"-"', b'"-"'])
    v = validate_gosat2(p, day=DAY)
    assert not v.ok and "mốc thời gian" in v.reject_reason


def test_gosat2_wrong_day_rejected(tmp_path):
    p = make_gosat2_file(tmp_path / "wrong_day.h5", day=date(2021, 1, 20))
    v = validate_gosat2(p, day=date(2021, 1, 21))
    assert not v.ok and "không thuộc ngày" in v.reject_reason
```

Add test in `tests/ingestion/test_ingest_local_file.py` (integration test using `migrated` + S3) for GOSAT-2 auto-detection and OCO-2 v11.2r auto-detection:
```python
def test_ingest_auto_detects_oco2_v112_and_gosat2(migrated, tmp_path, make_lite_file):
    from tests.ingestion.test_gosat2_validator import make_gosat2_file

    oco = make_lite_file(
        tmp_path / "oco2_LtCO2_230201_B11210Ar_240918225510s.nc4",
        day=date(2023, 2, 1),
    )
    r_oco = ingest_local_file(oco, engine=migrated)
    assert r_oco.status == "REGISTERED" and r_oco.created
    assert r_oco.object_key == "raw/oco2/v11.2r/2023/02/01/oco2_LtCO2_230201_B11210Ar_240918225510s.nc4"

    gos = make_gosat2_file(
        tmp_path / "GOSAT2TFTS220210120_02SWFPV0220000018.h5",
        day=date(2021, 1, 20),
    )
    r_gos = ingest_local_file(gos, engine=migrated)
    assert r_gos.status == "REGISTERED" and r_gos.created
    assert r_gos.object_key == "raw/gosat2/v0220/2021/01/20/GOSAT2TFTS220210120_02SWFPV0220000018.h5"
```

- [ ] **Step 2: Run unit tests to verify they fail**

Run: `.venv\Scripts\python -m pytest tests/ingestion/test_gosat2_validator.py -v`
Expected: FAIL (`ImportError: cannot import name 'validate_gosat2'`)

- [ ] **Step 3: Implement `validate_gosat2` in `validator.py` and multi-source `ingest_local_file` in `registrar.py`**

In `src/co2/ingestion/validator.py`:
- Refactor common file size/checksum/inspect wrapper `_validate_with(path, expected_checksum, inspector)` and `_aoi_footprint(lat, lon, aoi)` so `validate_lite` and `validate_gosat2` share logic cleanly without duplication!
- Implement `_inspect_gosat2(path, day, aoi, var_map)`:
  - Open `h5py.File(path, "r")`, check `var_map.values()` exist as `h5py.Dataset`, check 1D same shape, `n_total > 0`.
  - Decode `observationTime` array (`bytes` -> `ascii`, strip quotes/whitespace), parse with `pd.to_datetime(..., format="ISO8601", utc=True, errors="coerce")` (or `datetime.fromisoformat` vectorized via pandas); keep valid timestamps (`notna()`). If none valid → `_RejectError("không có mốc thời gian hợp lệ")`.
  - Compute `time_start = min`, `time_end = max` (as Python UTC `datetime`), check day overlap if `day is not None`.
  - Read `latitude`, `longitude` (`float64`), mask finite values inside `aoi` (`west <= lon <= east` and `south <= lat <= north`), compute `n_aoi` and `footprint` via `_aoi_footprint`.
  - Return `LiteInfo(n_total, n_aoi, time_start, time_end, footprint)`.

In `src/co2/ingestion/registrar.py`:
```python
def ingest_local_file(
    path: str | Path,
    *,
    source: str | None = None,
    product: str | None = None,
    version: str | None = None,
    expected_checksum: str | None = None,
    engine=None,
    fs=None,
) -> IngestResult:
    p = Path(path)
    src = source or domain.detect_sounding_source(p.name)
    day = domain.sounding_day_from_name(src, p.name)
    ver = version or domain.sounding_version_from_name(src, p.name)
    prod = product or domain.default_product_for(src)

    if src == domain.OCO2_SOURCE:
        key = paths.raw_oco2(ver, day, p.name)
        v = validate_lite(p, day=day, expected_checksum=expected_checksum)
    elif src == domain.GOSAT2_SOURCE:
        key = paths.raw_gosat2(ver, day, p.name)
        v = validate_gosat2(p, day=day, expected_checksum=expected_checksum)
    else:
        raise ValueError(f"nguồn không hỗ trợ: {src!r}")

    ident = {
        "source": src,
        "product": prod,
        "version": ver,
        "file_name": p.name,
    }
    ...
```
Export `validate_gosat2` in `src/co2/ingestion/__init__.py`.

- [ ] **Step 4: Run tests**

Run: `.venv\Scripts\python -m pytest tests/ingestion/test_gosat2_validator.py tests/ingestion/test_lite_validator.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/co2/ingestion/validator.py src/co2/ingestion/registrar.py src/co2/ingestion/__init__.py tests/ingestion/test_gosat2_validator.py tests/ingestion/test_ingest_local_file.py
git commit -m "feat(ingestion): them validator GOSAT-2 va ho tro da nguon/version trong registrar"
```

---

### Task 3: Local Batch Importer (`co2.ingestion.local`) & CLI `python -m co2.ingestion local`

**Files:**
- Create: `src/co2/ingestion/local.py`
- Modify: `src/co2/ingestion/__main__.py`
- Create: `tests/ingestion/test_local.py`
- Modify: `tests/ingestion/test_cli.py`

**Interfaces:**
- Consumes: `domain.{OCO2_SOURCE, GOSAT2_SOURCE, detect_sounding_source, sounding_day_from_name, sounding_version_from_name, default_product_for}`, `co2.storage.catalog.list_raw_files`, `co2.storage.raw_io.file_sha256`, `co2.ingestion.registrar.ingest_local_file`
- Produces:
  - `LocalCandidate(path: Path, source: str, product: str, version: str, day: date)`
  - `LocalIngestSummary` (with `day_range_by_source() -> dict[str, tuple[date, date]]`, `exit_code`, `format()`)
  - `scan_local_files(src_dir, *, source="all", start=None, end=None, version=None) -> ScanResult`
  - `ingest_local_dir(src_dir, *, source="all", start=None, end=None, limit=None, version=None, dry_run=False, retry_rejected=False, engine=None, fs=None) -> LocalIngestSummary`
  - CLI subcommand `python -m co2.ingestion local --src <dir> ...`

- [ ] **Step 1: Write failing tests for local scanner, batch ingestor, and CLI**

Create `tests/ingestion/test_local.py`:
```python
"""Test quét và nhập thư mục cục bộ (không cần Postgres/S3 nhờ mock danh mục/ingest_local_file)."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from co2.ingestion import local as local_mod
from co2.ingestion.registrar import IngestResult


def test_scan_local_files_detects_dedups_and_ignores_misc(tmp_path):
    d1 = tmp_path / "part1"
    d2 = tmp_path / "part2"
    d1.mkdir()
    d2.mkdir()
    # OCO2 hợp lệ + bản trùng y hệt
    f_oco = d1 / "oco2_LtCO2_230201_B11210Ar_240918225510s.nc4"
    f_oco.write_bytes(b"abc123")
    f_oco_dup = d2 / "oco2_LtCO2_230201_B11210Ar_240918225510s.nc4"
    f_oco_dup.write_bytes(b"abc123")
    # GOSAT2 hợp lệ
    f_gos = tmp_path / "GOSAT2TFTS220210120_02SWFPV0220000018.h5"
    f_gos.write_bytes(b"gosat-data")
    # Tệp rác / phụ trợ
    (d1 / ".processed_done").write_text("1")
    (tmp_path / "check_h5.py").write_text("pass")
    (tmp_path / "weird.nc4").write_bytes(b"x")

    res = local_mod.scan_local_files(tmp_path, source="all")
    assert len(res.candidates) == 2
    assert {c.source for c in res.candidates} == {"oco2", "gosat2"}
    assert res.duplicates_skipped == 1
    assert res.conflicts == []
    assert "weird.nc4" in res.ignored


def test_scan_local_files_flags_conflicting_duplicate(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    (tmp_path / "a" / "oco2_LtCO2_230201_B11210Ar_240918225510s.nc4").write_bytes(b"111")
    (tmp_path / "b" / "oco2_LtCO2_230201_B11210Ar_240918225510s.nc4").write_bytes(b"2222")

    res = local_mod.scan_local_files(tmp_path, source="oco2")
    assert res.candidates == []
    assert len(res.conflicts) == 1


def test_scan_local_files_filters_by_source_and_date(tmp_path):
    (tmp_path / "oco2_LtCO2_230201_B11210Ar_240918225510s.nc4").write_bytes(b"a")
    (tmp_path / "oco2_LtCO2_240101_B11210Ar_240918225510s.nc4").write_bytes(b"b")
    (tmp_path / "GOSAT2TFTS220210120_02SWFPV0220000018.h5").write_bytes(b"c")

    res = local_mod.scan_local_files(
        tmp_path, source="oco2", start=date(2023, 1, 1), end=date(2023, 12, 31)
    )
    assert len(res.candidates) == 1
    assert res.candidates[0].day == date(2023, 2, 1)


def test_ingest_local_dir_skips_registered_and_applies_limit(tmp_path, monkeypatch):
    f1 = tmp_path / "oco2_LtCO2_230201_B11210Ar_240918225510s.nc4"
    f2 = tmp_path / "oco2_LtCO2_230202_B11210Ar_240918225510s.nc4"
    f3 = tmp_path / "oco2_LtCO2_230203_B11210Ar_240918225510s.nc4"
    for f in (f1, f2, f3):
        f.write_bytes(b"x")

    monkeypatch.setattr(
        local_mod,
        "list_raw_files",
        lambda **kw: [
            SimpleNamespace(
                source="oco2",
                product="OCO2_L2_Lite_FP",
                version="v11.2r",
                file_name=f1.name,
                status="REGISTERED",
            )
        ],
    )
    called = []

    def fake_ingest(path, **kw):
        called.append(path.name)
        return IngestResult("REGISTERED", 1, True, True, "raw/x", "abc")

    monkeypatch.setattr(local_mod, "ingest_local_file", fake_ingest)
    summary = local_mod.ingest_local_dir(tmp_path, source="oco2", limit=1)
    assert summary.skipped_existing == 1
    assert summary.registered == 1
    assert called == [f2.name]
    assert summary.day_range_by_source() == {"oco2": (date(2023, 2, 1), date(2023, 2, 3))}
```

Add tests in `tests/ingestion/test_cli.py`:
```python
def test_local_subcommand_parses_and_runs(tmp_path, monkeypatch):
    src = tmp_path / "carbon"
    src.mkdir()
    captured = {}

    def fake_local_dir(src_dir, **kw):
        captured["src"] = src_dir
        captured["kw"] = kw
        from co2.ingestion.local import LocalIngestSummary

        return LocalIngestSummary(src_dir=src_dir, dry_run=kw["dry_run"])

    monkeypatch.setattr(cli, "_load_env", lambda files: None)
    import co2.ingestion.local as local_mod

    monkeypatch.setattr(local_mod, "ingest_local_dir", fake_local_dir)
    rc = cli.main(["local", "--src", str(src), "--source", "gosat2", "--limit", "5", "--dry-run"])
    assert rc == 0
    assert captured["src"] == src
    assert captured["kw"]["source"] == "gosat2"
    assert captured["kw"]["limit"] == 5
    assert captured["kw"]["dry_run"] is True
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv\Scripts\python -m pytest tests/ingestion/test_local.py tests/ingestion/test_cli.py -v`
Expected: FAIL (`ImportError: cannot import name 'local'`)

- [ ] **Step 3: Implement `src/co2/ingestion/local.py` and update `src/co2/ingestion/__main__.py`**

In `src/co2/ingestion/local.py`:
- Implement `LocalCandidate`, `ScanResult`, `LocalIngestSummary`, `scan_local_files()`, `ingest_local_dir()`.
- In `scan_local_files()`:
  - Check `src.is_dir()`, validate `source in ("all", "oco2", "gosat2")`, disallow `version` when `source == "all"`.
  - Walk `*.nc4` / `*.h5` via `src.rglob(...)` sorted by path.
  - Detect source with `domain.detect_sounding_source(p.name)`; non-matching filenames go into `ignored`.
  - Parse `day` & `version` (`paths.normalize_version(version or domain.sounding_version_from_name(src_name, p.name))`), filter by `start`/`end`.
  - Deduplicate by `(src_name, prod, ver, p.name)`: if already seen, compare `stat().st_size` (and `file_sha256` if sizes match); identical → `duplicates_skipped += 1`, different → record in `conflicts` and drop from `candidates` (removing the ambiguous key).
- In `ingest_local_dir()`:
  - Query `list_raw_files(engine=engine)` once into `known[(source, product, version, file_name)] = status`.
  - Partition `scan.candidates` into `skipped_existing` vs `todo` (`REGISTERED` skipped; `REJECTED` skipped unless `retry_rejected`).
  - Apply `limit` on `todo`.
  - If `dry_run`, populate `pending` and return summary.
  - Otherwise iterate `todo`, call `ingest_local_file(...)`, count `registered`/`unchanged`/`rejected`/`failed` (never let one file crash the batch!).
  - Compute `day_range_by_source()` from all valid candidates (so `--process` covers the scanned range even if some files were already `REGISTERED` earlier).

In `src/co2/ingestion/__main__.py`:
- Dispatch `if argv_list[:1] == ["local"]` (or inspect `sys.argv[1:]`) to `_main_local(argv_list[1:])`, leaving default Earthdata parser untouched so all existing CLI tests pass unchanged!
- In `_main_local()`: support `--src` (required `Path`), `--source` (`all|oco2|gosat2`, default `all`), `--start`, `--end`, `--limit`, `--version`, `--dry-run`, `--retry-rejected`, `--process`, `--workers` (int, default 0), `--dask-address`, `--env-file`, `-v`.
- When `a.process and not a.dry_run` and `summary.day_range_by_source()` is non-empty: lazily import `co2.processing.pipeline`, `co2.processing.monthly`, and (if `dask_address` or `workers > 0`) `dask.distributed.Client` / `co2.processing.cluster`, run M4 + `run_monthly` for each `(src_name, (d_min, d_max))`!

- [ ] **Step 4: Run tests**

Run: `.venv\Scripts\python -m pytest tests/ingestion/test_local.py tests/ingestion/test_cli.py tests/test_package_layout.py -v`
Expected: PASS (note: `test_package_layout.py` ensures `import co2.ingestion` does NOT import `co2.processing`!)

- [ ] **Step 5: Commit**

```bash
git add src/co2/ingestion/local.py src/co2/ingestion/__main__.py tests/ingestion/test_local.py tests/ingestion/test_cli.py
git commit -m "feat(ingestion): them bo nhap cuc bo theo thu muc host va CLI subcommand local"
```

---

### Task 4: Mở rộng M4 `discover`, `reader`, `qc` cho đa phiên bản OCO-2 và GOSAT-2

**Files:**
- Modify: `src/co2/processing/discover.py`
- Modify: `src/co2/processing/reader.py`
- Modify: `src/co2/processing/qc.py`
- Test: `tests/processing/test_reader.py`, `tests/processing/test_discover.py`, `tests/processing/test_core.py`

**Interfaces:**
- Consumes: `domain.{OCO2_SOURCE, GOSAT2_SOURCE, GOSAT2_VARS, GOSAT2_SOUNDING_ID_VAR, sounding_day_from_name, default_product_for}`
- Produces:
  - `RawTask(..., source: str = domain.OCO2_SOURCE, version: str = domain.OCO2_VERSION)`
  - `discover(start, end, *, source=domain.OCO2_SOURCE, product=None, version=None, engine=None) -> list[RawTask]`
  - `read_gosat2(path, aoi=domain.AOI, var_map=domain.GOSAT2_VARS) -> tuple[pd.DataFrame, int]`
  - `_gosat2_sounding_id_to_uint64(raw: np.ndarray) -> np.ndarray`

- [ ] **Step 1: Write failing tests for `read_gosat2`, `qc` with `NaT`, and multi-version `discover`**

Add to `tests/processing/test_reader.py`:
```python
def test_read_gosat2_cuts_aoi_parses_time_and_converts_sounding_id(tmp_path):
    from tests.ingestion.test_gosat2_validator import make_gosat2_file
    from co2.processing.reader import read_gosat2

    p = make_gosat2_file(
        tmp_path / "GOSAT2TFTS220210120_02SWFPV0220000018.h5",
        day=date(2021, 1, 20),
        lat=(10.0, 12.0, -50.0),
        lon=(105.0, 108.0, 170.0),
        times=[
            b"2021-01-20T00:00:00.123456Z",
            b'"-"',
            b"2021-01-20T00:02:00.000000Z",
        ],
    )
    df, n_total = read_gosat2(p)
    assert n_total == 3 and len(df) == 2
    assert df["lat"].dtype == np.float32 and df["lon"].dtype == np.float32
    assert df["sounding_id"].dtype == np.uint64
    assert df["sounding_id"].tolist() == [202101200820000, 202101200820001]
    assert df["time"].notna().tolist() == [True, False]
```

Add to `tests/processing/test_core.py`:
```python
def test_qc_drops_nat_time():
    df = pd.DataFrame(
        {
            "time": pd.to_datetime(["2021-01-20T00:00:00Z", None], utc=True),
            "xco2": np.array([412.0, 412.0], dtype="f4"),
            "xco2_uncertainty": np.array([0.5, 0.5], dtype="f4"),
            "xco2_quality_flag": np.array([0, 0], dtype="i1"),
        }
    )
    out = apply_qc(df, Params())
    assert len(out) == 1
```

Add to `tests/processing/test_discover.py`:
```python
def test_discover_all_versions_picks_latest_version_for_same_day(migrated, reg):
    d = date(2026, 1, 1)
    reg(d, stamp="240918000000", version="11.2r")
    reg(d, stamp="260529000000", version="11.3r")
    tasks = discover(d, d, version=None, engine=migrated)
    assert len(tasks) == 1
    assert tasks[0].version == "v11.3r"
```

- [ ] **Step 2: Run unit tests to verify they fail**

Run: `.venv\Scripts\python -m pytest tests/processing/test_reader.py tests/processing/test_core.py -v`
Expected: FAIL (`ImportError: cannot import name 'read_gosat2'`)

- [ ] **Step 3: Implement updates to `discover.py`, `reader.py`, `qc.py`**

In `src/co2/processing/discover.py`:
- Add `source: str = domain.OCO2_SOURCE` and `version: str = domain.OCO2_VERSION` at the end of `RawTask` (preserving positional compatibility for `RawTask(r.id, r.file_name, r.object_key, r.checksum, r.size_bytes, day)`!).
- Default `product: str | None = None`, `version: str | None = None`. Resolve `prod = product or domain.default_product_for(source)`.
- Pass `version=version` to `list_raw_files(...)` (which already skips filtering when `version is None`!).
- Parse day with `domain.sounding_day_from_name(source, r.file_name)`.
- Sort candidates per day by `(r.version, r.file_name)` and pick `cands[-1]`.

In `src/co2/processing/reader.py`:
- Implement `_gosat2_sounding_id_to_uint64(raw: np.ndarray) -> np.ndarray`: parse `b"YYYYMMDD_AAA_NNNN"` by stripping `_` and converting digits to `np.uint64` (fallback to `zlib.crc32` / 63-bit blake2b int if non-digit).
- Implement `read_gosat2(path, aoi=domain.AOI, var_map=domain.GOSAT2_VARS)`:
  - Read `lat`, `lon` as `float32`, find `idx = np.flatnonzero(aoi_mask(lat, lon, aoi))`.
  - Read `observationTime` slice, decode ASCII, `pd.to_datetime(..., format="ISO8601", utc=True, errors="coerce")`.
  - Read `xco2`, `xco2_uncertainty`, `xco2_quality_flag`, and `SoundingAttribute/soundingUniqueID` converted via `_gosat2_sounding_id_to_uint64`.
- Update `read_raw()` to dispatch `read_lite` (`oco2`) vs `read_gosat2` (`gosat2`).

In `src/co2/processing/qc.py`:
- Add `ok &= df["time"].notna().to_numpy()` in `qc_mask()`.

- [ ] **Step 4: Run tests**

Run: `.venv\Scripts\python -m pytest tests/processing/test_reader.py tests/processing/test_core.py tests/processing/test_golden_pure.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/co2/processing/discover.py src/co2/processing/reader.py src/co2/processing/qc.py tests/processing/test_reader.py tests/processing/test_core.py tests/processing/test_discover.py
git commit -m "feat(processing): ho tro discover da phien ban va reader/QC cho GOSAT-2"
```

---

### Task 5: Tách Zarr theo nguồn & đa nguồn trong `writer`, `pipeline`, `monthly` và M4 CLI

**Files:**
- Modify: `src/co2/processing/writer.py`
- Modify: `src/co2/processing/pipeline.py`
- Modify: `src/co2/processing/monthly.py`
- Modify: `src/co2/processing/__main__.py`
- Test: `tests/processing/test_writer.py`, `tests/processing/test_m4_pipeline.py`, `tests/processing/test_m4_cli.py`

**Interfaces:**
- Consumes: `paths.grid_xco2_zarr(res, source)`, `paths.grid_xco2_monthly_zarr(res, source)`
- Produces:
  - `Layout.grid_zarr(res_deg, source="oco2")`, `Layout.grid_monthly_zarr(res_deg, source="oco2")`
  - `pipeline.run(..., product=None, version=None)` (using `task.version` when writing soundings)
  - `monthly.run_monthly(..., source="oco2", version=None)`
  - `python -m co2.processing --source {oco2,gosat2,all}` and `python -m co2.processing.monthly --source {oco2,gosat2,all}`

- [ ] **Step 1: Write failing tests for source-separated Zarr and `Layout`**

Add to `tests/processing/test_writer.py`:
```python
def test_layout_separates_zarr_by_source():
    lay = Layout("processed")
    assert lay.grid_zarr(0.1) == "processed/grid/xco2_daily_0p1deg.zarr"
    assert lay.grid_zarr(0.1, source="oco2") == "processed/grid/xco2_daily_0p1deg.zarr"
    assert lay.grid_zarr(0.1, source="gosat2") == "processed/grid/gosat2/xco2_daily_0p1deg.zarr"
    assert lay.grid_monthly_zarr(0.1, source="gosat2") == "processed/grid/gosat2/xco2_monthly_0p1deg.zarr"
```

Add to `tests/processing/test_m4_cli.py`:
```python
def test_m4_cli_supports_source_all(monkeypatch):
    from co2.processing import __main__ as m4_cli
    from co2.processing.pipeline import RunSummary

    seen = []
    monkeypatch.setattr(m4_cli, "_load_env", lambda files: None)
    import co2.processing.pipeline as pl

    def fake_run(start, end, params, **kw):
        seen.append(kw.get("source"))
        return RunSummary(start, end, "h")

    monkeypatch.setattr(pl, "run", fake_run)
    rc = m4_cli.main(["--start", "2023-02-01", "--end", "2023-02-02", "--workers", "0", "--source", "all"])
    assert rc == 0
    assert seen == ["oco2", "gosat2"]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv\Scripts\python -m pytest tests/processing/test_writer.py tests/processing/test_m4_cli.py -v`
Expected: FAIL (`TypeError: Layout.grid_zarr() got an unexpected keyword argument 'source'`)

- [ ] **Step 3: Implement `writer.py`, `pipeline.py`, `monthly.py`, `__main__.py`**

- `writer.py`:
  - `Layout.grid_zarr(self, resolution_deg: float, source: str = domain.OCO2_SOURCE)` → `self._rebase(paths.grid_xco2_zarr(resolution_deg, source=source))`
  - `Layout.grid_monthly_zarr(self, resolution_deg: float, source: str = domain.OCO2_SOURCE)` → `self._rebase(paths.grid_xco2_monthly_zarr(resolution_deg, source=source))`
  - `init_grid_store`, `write_grid_day`, `init_monthly_store`, `write_grid_month`: pass `source` to `layout.grid_zarr` / `layout.grid_monthly_zarr`. If `version is None`, store `product_version: "multi"` (or `version or "multi"`) in Zarr `attrs`.
- `pipeline.py`:
  - `run(..., source=domain.OCO2_SOURCE, product: str | None = None, version: str | None = None, ...)`: pass `product=product`, `version=version` to `discover()`.
  - `_handle(...)`: pass `task.version` (not a single hardcoded `version`) to `write_soundings_day()`, and `source=source` to `write_grid_day()`.
- `monthly.py`:
  - `run_monthly(..., source=domain.OCO2_SOURCE, version: str | None = None, ...)`: use `layout.grid_zarr(params.res_deg, source=source)` and pass `source=source, version=version` to `init_monthly_store` and `write_grid_month`.
  - CLI `--source` (`oco2` | `gosat2` | `all`, default `oco2`).
- `processing/__main__.py`:
  - CLI `--source` (`oco2` | `gosat2` | `all`, default `oco2`).

- [ ] **Step 4: Run tests**

Run: `.venv\Scripts\python -m pytest tests/processing -m "not integration" -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/co2/processing/writer.py src/co2/processing/pipeline.py src/co2/processing/monthly.py src/co2/processing/__main__.py tests/processing/test_writer.py tests/processing/test_m4_cli.py
git commit -m "feat(processing): tach luoi Zarr theo nguon va them --source cho M4 CLI"
```

---

### Task 6: Orchestration (`co2.orchestration` + `dag_process_xco2`) và API (`repo`, `grid`)

**Files:**
- Modify: `src/co2/orchestration.py`
- Modify: `dags/dag_process_xco2.py`
- Modify: `src/co2/api/repo.py`
- Modify: `src/co2/api/grid.py`
- Modify: `tests/test_orchestration.py`, `tests/api/test_grid.py`

**Interfaces:**
- `orchestration.process_step(..., source: str | None = None, **run_kwargs) -> dict` (keeps `ok_days`, adds `ok_days_by_source`)
- `orchestration.monthly_step(ok_days: list[str] | dict[str, list[str]], **run_kwargs) -> dict`
- `GridStore`: `_opened`/`_times` keyed by `(source, kind)`; `/grid/times`, `/grid/{kind}/{time}`, `/grid/{kind}/point` accept `source: Literal["oco2", "gosat2"] = "oco2"`

- [ ] **Step 1: Write failing tests for `orchestration` multi-source and `GridStore` `gosat2`**

Add to `tests/test_orchestration.py`:
```python
def test_process_step_all_sources_and_monthly_by_source(monkeypatch):
    from co2.processing import monthly as m_mod
    from co2.processing import pipeline as p_mod
    from co2.processing.pipeline import RunSummary

    ran = []

    def fake_run(start, end, **kw):
        src = kw["source"]
        ran.append((src, kw.get("version")))
        s = RunSummary(start, end, "h", n_files=1, ok=1)
        if src == "gosat2":
            s.ok_days = [date(2021, 1, 20)]
        return s

    m_ran = []

    def fake_monthly(start, end, **kw):
        m_ran.append((kw.get("source"), start))
        from co2.processing.monthly import MonthResult, MonthlySummary

        ms = MonthlySummary(start, end)
        ms.months.append(MonthResult(start.year, start.month, True, 1, 31, 10, 2))
        return ms

    monkeypatch.setattr(p_mod, "run", fake_run)
    monkeypatch.setattr(m_mod, "run_monthly", fake_monthly)

    out = orch.process_step(start="2021-01-01", end="2021-01-31")
    assert ran == [("oco2", None), ("gosat2", None)]
    assert out["ok_days_by_source"] == {"oco2": [], "gosat2": ["2021-01-20"]}

    mout = orch.monthly_step(out["ok_days_by_source"])
    assert m_ran == [("gosat2", date(2021, 1, 1))]
    assert mout["written"] == ["gosat2:2021-01"]
```

Add to `tests/api/test_grid.py`:
```python
async def test_grid_store_reads_gosat2_separately(make_client, dead_engine, tmp_path):
    from co2.processing.params import Params
    from co2.processing.writer import Layout, init_grid_store, write_grid_day

    p = Params(res_deg=1.0)
    lay = Layout((tmp_path / "processed").as_posix())
    init_grid_store(p, source="gosat2", version="v0220", layout=lay)
    grids = {
        "xco2_mean": np.full((20, 18), np.nan, dtype="f4"),
        "xco2_std": np.full((20, 18), np.nan, dtype="f4"),
        "n_obs": np.zeros((20, 18), dtype="i4"),
        "xco2_unc_mean": np.full((20, 18), np.nan, dtype="f4"),
    }
    grids["xco2_mean"][0, 0] = 415.25
    grids["n_obs"][0, 0] = 3
    write_grid_day(p, date(2021, 1, 20), grids, source="gosat2", layout=lay)

    store = GridStore(root=tmp_path, res_deg=1.0)
    async with make_client(engine=dead_engine, grid_store=store) as c:
        t_oco = (await c.get(f"{URL}/times", params={"kind": "daily", "source": "oco2"})).json()
        t_gos = (await c.get(f"{URL}/times", params={"kind": "daily", "source": "gosat2"})).json()
        assert t_oco["times"] == []
        assert t_gos["times"] == ["2021-01-20"]
        sl = (await c.get(f"{URL}/daily/2021-01-20", params={"source": "gosat2"})).json()
        assert sl["cells"]["xco2_mean"] == [415.25]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv\Scripts\python -m pytest tests/test_orchestration.py -k "all_sources" tests/api/test_grid.py -k "gosat2" -v`
Expected: FAIL

- [ ] **Step 3: Implement `orchestration.py`, `dags/dag_process_xco2.py`, `api/repo.py`, `api/grid.py`**

- `src/co2/orchestration.py`:
  - `process_step(..., source: str | None = None, **run_kwargs)`:
    - Determine `sources`: if `source == "all"` or (`source is None` and `"version"` not in `run_kwargs`), iterate `(domain.OCO2_SOURCE, domain.GOSAT2_SOURCE)`; else single `(source or domain.OCO2_SOURCE,)`.
    - Aggregate `n_files`, `skipped`, `ok`, `errors`, sorted `ok_days`, and `ok_days_by_source` (using `version=run_kwargs.get("version")` when single-source/test, `None` when multi-source).
  - `monthly_step(ok_days: list[str] | dict[str, list[str]], **run_kwargs)`:
    - If `isinstance(ok_days, dict)`: run `run_monthly` for each `(src, days)` with non-empty `days`, prefix labels as `f"{src}:{m.label}"` when multi-source.
    - If `isinstance(ok_days, list)`: keep exact existing behavior (`source=run_kwargs.pop("source", domain.OCO2_SOURCE)`).
- `dags/dag_process_xco2.py`:
  - `aggregate_monthly(summary: dict)` passes `summary.get("ok_days_by_source", summary["ok_days"])` to `orchestration.monthly_step(...)`.
- `src/co2/api/repo.py`:
  - Replace `RawFile.source == domain.OCO2_SOURCE` with `RawFile.source.in_((domain.OCO2_SOURCE, domain.GOSAT2_SOURCE))` in `_files_select` and `overview`.
- `src/co2/api/grid.py`:
  - Key `_opened` and `_times` by `tuple[str, str]` = `(source, kind)` (default `source="oco2"` in every `GridStore` method so existing unit tests calling `store.times("daily")` keep working unchanged).
  - Add `Source = Literal["oco2", "gosat2"]` query param `source: Source = Query("oco2")` to `grid_times`, `grid_slice`, `grid_point`.

- [ ] **Step 4: Run full unit test suite + ruff check**

Run:
```bash
.venv\Scripts\python -m pytest tests -m "not integration" -v
.venv\Scripts\python -m ruff check src tests dags
```
Expected: All non-integration tests PASS, ruff clean.

- [ ] **Step 5: Commit & update `docs/session.md`**

Update `docs/session.md` with the architectural summary of local host import for OCO-2 & GOSAT-2, then commit:
```bash
git add src/co2/orchestration.py dags/dag_process_xco2.py src/co2/api/repo.py src/co2/api/grid.py tests/test_orchestration.py tests/api/test_grid.py docs/session.md
git commit -m "feat(orchestration,api): ho tro xu ly da nguon OCO-2/GOSAT-2 va luoi Zarr theo nguon"
```

---

### Task 7: Kiểm chứng tích hợp trên dữ liệu thật `d:/data/carbon/Co2Data` (khi Docker đang chạy)

- [ ] **Step 1: Dry-run trên toàn bộ `d:/data/carbon/Co2Data`**

Run:
```bash
.venv\Scripts\python -m co2.ingestion local --src "D:\data\carbon\Co2Data" --dry-run
```
Expected: Tìm thấy 973 tệp OCO-2 duy nhất (100 trùng tên bị bỏ qua) và 899 tệp GOSAT-2 duy nhất (1 trùng tên bị bỏ qua), không ghi DB/S3.

- [ ] **Step 2: Thử nạp mẫu 3 tệp mỗi nguồn kèm `--process --workers 0`**

Run:
```bash
.venv\Scripts\python -m co2.ingestion local --src "D:\data\carbon\Co2Data" --source oco2 --limit 3 --process --workers 0
.venv\Scripts\python -m co2.ingestion local --src "D:\data\carbon\Co2Data" --source gosat2 --limit 3 --process --workers 0
```
Expected: Exit code 0; `raw_files` có bản ghi `REGISTERED` cho `v11.2r` và `v0220`/`v0221`; `processing_runs` có `OK`; S3 có GeoParquet `source=oco2` + `source=gosat2` và Zarr lưới ngày/tháng tương ứng; gọi lại `--dry-run` báo 3 tệp đó đã có (`skipped_existing`).
