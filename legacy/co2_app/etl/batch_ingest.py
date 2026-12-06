"""
Batch Ingestion Pipeline for Satellite CO2 Data (OCO-2, GOSAT-2).
Converts raw NetCDF-4/HDF5 granules into a partitioned Apache Parquet Data Lake.
Supports both CLI execution and Web/API background task execution.
"""
import os
import re
import glob
import time
import threading
import argparse
from typing import List, Dict, Any, Optional, Callable
import xarray as xr
import pandas as pd
import numpy as np

RAW_DATA_DIR = os.getenv("RAW_DATA_DIR", "/data/raw")
PARQUET_DATA_DIR = os.getenv("PARQUET_DATA_DIR", "/data/parquet")

# Global state for background ingestion tasks
_lock = threading.Lock()
INGEST_STATE: Dict[str, Any] = {
    "status": "idle",          # "idle" | "running" | "completed" | "failed"
    "satellite": "OCO2",
    "total_files": 0,
    "processed_files": 0,
    "skipped_files": 0,
    "total_records": 0,
    "current_file": "",
    "start_time": 0.0,
    "elapsed_seconds": 0.0,
    "errors": [],
    "last_result": None
}


def get_ingest_state() -> Dict[str, Any]:
    """Retrieve a copy of current ingestion progress."""
    with _lock:
        state = dict(INGEST_STATE)
        if state["status"] == "running":
            state["elapsed_seconds"] = round(time.time() - state["start_time"], 1)
        return state


def update_ingest_state(**kwargs):
    """Thread-safe update of ingestion progress."""
    with _lock:
        INGEST_STATE.update(kwargs)


def parse_granule_partition(filepath: str, satellite: str = "OCO2") -> tuple[str, str]:
    """
    Parse year and month for Hive Partitioning: year=YYYY/month=MM/
    """
    basename = os.path.basename(filepath)
    if satellite == "OCO2":
        # Format: oco2_LtCO2_YYMMDD_...
        match = re.search(r"oco2_LtCO2_(\d{2})(\d{2})(\d{2})_", basename)
        if match:
            yy, mm, _ = match.groups()
            year = str(2000 + int(yy))
            return year, mm
    elif satellite == "GOSAT2":
        # Format: GOSAT2TFTS2YYYYMMDD_...
        match = re.search(r"(\d{4})(\d{2})(\d{2})_", basename)
        if match:
            yyyy, mm, _ = match.groups()
            return yyyy, mm

    return "unknown", "unknown"


def get_partition_parquet_path(filepath: str, satellite: str) -> str:
    """
    Generate target partitioned Parquet file path:
    /data/parquet/satellite={satellite}/year={year}/month={month}/{basename}.parquet
    """
    year, month = parse_granule_partition(filepath, satellite)
    basename = os.path.splitext(os.path.basename(filepath))[0]
    return os.path.join(
        PARQUET_DATA_DIR,
        f"satellite={satellite}",
        f"year={year}",
        f"month={month}",
        f"{basename}.parquet"
    )


def find_raw_files(satellite: str = "OCO2") -> List[str]:
    """Scan raw directory for granules."""
    base_dir = os.path.join(RAW_DATA_DIR, satellite)
    if not os.path.exists(base_dir):
        return []

    ext = "*.nc4" if satellite == "OCO2" else "*.h5"
    pattern = os.path.join(base_dir, "**", ext)
    files = glob.glob(pattern, recursive=True)
    files.sort()
    return files


def ingest_oco2_file(nc4_path: str, output_parquet: str) -> int:
    """Ingest a single OCO-2 .nc4 granule into Parquet using xarray."""
    with xr.open_dataset(nc4_path) as ds:
        target_vars = ["latitude", "longitude", "time", "xco2", "xco2_quality_flag"]
        sub_ds = ds[target_vars]
        df = sub_ds.to_dataframe().reset_index()

    if "sounding_id" in df.columns:
        df["sounding_id"] = df["sounding_id"].astype("int64")
    df["xco2_quality_flag"] = df["xco2_quality_flag"].fillna(1).astype("int8")
    df["latitude"] = df["latitude"].astype("float32")
    df["longitude"] = df["longitude"].astype("float32")
    df["xco2"] = df["xco2"].astype("float32")
    df["source"] = "OCO2"

    year, month = parse_granule_partition(nc4_path, "OCO2")
    df["year"] = int(year) if year != "unknown" else 0
    df["month"] = int(month) if month != "unknown" else 0

    os.makedirs(os.path.dirname(output_parquet), exist_ok=True)
    df.to_parquet(output_parquet, engine="pyarrow", compression="snappy", index=False)
    return len(df)


def ingest_gosat2_file(h5_path: str, output_parquet: str) -> int:
    """Ingest a single GOSAT-2 .h5 granule into Parquet using xarray/h5netcdf."""
    ds_geom = xr.open_dataset(h5_path, group="SoundingGeometry")
    ds_attr = xr.open_dataset(h5_path, group="SoundingAttribute")
    ds_ret = xr.open_dataset(h5_path, group="RetrievalResult")

    lats = ds_geom["latitude"].values.astype("float32")
    lons = ds_geom["longitude"].values.astype("float32")
    xco2 = ds_ret["xco2"].values.astype("float32")
    qf = ds_ret["xco2_quality_flag"].values.astype("int8") if "xco2_quality_flag" in ds_ret else np.zeros(len(lats), dtype="int8")

    # Time parsing
    if "observationTime" in ds_attr:
        raw_times = ds_attr["observationTime"].values
        times = pd.to_datetime([t.decode("utf-8") if isinstance(t, bytes) else str(t) for t in raw_times])
    else:
        times = pd.date_range("2021-01-01", periods=len(lats), freq="s")

    df = pd.DataFrame({
        "sounding_id": np.arange(len(lats), dtype="int64"),
        "latitude": lats,
        "longitude": lons,
        "time": times,
        "xco2": xco2,
        "xco2_quality_flag": qf,
        "source": "GOSAT2"
    })

    year, month = parse_granule_partition(h5_path, "GOSAT2")
    df["year"] = int(year) if year != "unknown" else 0
    df["month"] = int(month) if month != "unknown" else 0

    os.makedirs(os.path.dirname(output_parquet), exist_ok=True)
    df.to_parquet(output_parquet, engine="pyarrow", compression="snappy", index=False)
    return len(df)


def run_batch_ingestion(
    satellite: str = "OCO2",
    max_files: Optional[int] = None,
    force: bool = False,
    progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    specific_files: Optional[List[str]] = None
) -> Dict[str, Any]:
    """
    Main batch processing routine.
    Can be called directly from CLI or asynchronously by FastAPI BackgroundTasks.
    """
    if specific_files and len(specific_files) > 0:
        resolved_files = []
        for sf in specific_files:
            if os.path.exists(sf):
                resolved_files.append(sf)
            else:
                candidate = os.path.join(RAW_DATA_DIR, sf)
                if os.path.exists(candidate):
                    resolved_files.append(candidate)
        raw_files = resolved_files
    else:
        raw_files = find_raw_files(satellite)
        if max_files and max_files > 0:
            raw_files = raw_files[:max_files]

    total_files = len(raw_files)
    processed_count = 0
    skipped_count = 0
    total_records = 0
    errors = []
    start_time = time.time()

    update_ingest_state(
        status="running",
        satellite=satellite,
        total_files=total_files,
        processed_files=0,
        skipped_files=0,
        total_records=0,
        current_file="",
        start_time=start_time,
        errors=[]
    )

    print(f"\n=======================================================")
    print(f"🚀 Bắt đầu Ingestion: Vệ tinh {satellite}")
    print(f"📁 Tổng số file tìm thấy: {total_files}")
    print(f"=======================================================\n")

    for idx, fpath in enumerate(raw_files, start=1):
        target_parquet = get_partition_parquet_path(fpath, satellite)
        filename = os.path.basename(fpath)

        update_ingest_state(
            current_file=filename,
            processed_files=processed_count,
            skipped_files=skipped_count,
            total_records=total_records
        )

        # Skip if already exists and not forcing
        if os.path.exists(target_parquet) and os.path.getsize(target_parquet) > 0 and not force:
            skipped_count += 1
            continue

        try:
            t0 = time.time()
            if satellite == "OCO2":
                recs = ingest_oco2_file(fpath, target_parquet)
            elif satellite == "GOSAT2":
                recs = ingest_gosat2_file(fpath, target_parquet)
            else:
                raise ValueError(f"Satellite không hỗ trợ: {satellite}")

            elapsed = round((time.time() - t0) * 1000, 1)
            size_mb = round(os.path.getsize(target_parquet) / (1024 * 1024), 2)
            processed_count += 1
            total_records += recs

            if idx % 1 == 0 or idx == total_files:
                print(f"[{idx}/{total_files}] Ingested {filename} -> {recs:,} records ({size_mb} MB) trong {elapsed}ms")

        except Exception as e:
            err_msg = f"Lỗi xử lý {filename}: {str(e)}"
            errors.append(err_msg)
            print(f"❌ {err_msg}")

        if progress_callback:
            progress_callback(get_ingest_state())

    total_time = round(time.time() - start_time, 2)
    final_status = "completed" if len(errors) == 0 else "completed_with_errors"

    result = {
        "status": final_status,
        "satellite": satellite,
        "total_files": total_files,
        "processed_files": processed_count,
        "skipped_files": skipped_count,
        "total_records": total_records,
        "elapsed_seconds": total_time,
        "errors": errors
    }

    update_ingest_state(
        status=final_status,
        processed_files=processed_count,
        skipped_files=skipped_count,
        total_records=total_records,
        current_file="",
        elapsed_seconds=total_time,
        errors=errors,
        last_result=result
    )

    print(f"\n=======================================================")
    print(f"✅ Hoàn tất Ingestion!")
    print(f"   Đã xử lý: {processed_count} files | Bỏ qua (đã có): {skipped_count} files")
    print(f"   Tổng soundings: {total_records:,} records")
    print(f"   Thời gian: {total_time} giây")
    if errors:
        print(f"   Số lỗi: {len(errors)}")
    print(f"=======================================================\n")

    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="CO2 Satellite Batch Ingestion CLI")
    parser.add_argument("--satellite", choices=["OCO2", "GOSAT2"], default="OCO2", help="Vệ tinh cần ingest (mặc định: OCO2)")
    parser.add_argument("--limit", type=int, default=None, help="Giới hạn số file xử lý (mặc định: tất cả)")
    parser.add_argument("--force", action="store_true", help="Ghi đè file Parquet nếu đã tồn tại")

    args = parser.parse_args()
    run_batch_ingestion(
        satellite=args.satellite,
        max_files=args.limit,
        force=args.force
    )
