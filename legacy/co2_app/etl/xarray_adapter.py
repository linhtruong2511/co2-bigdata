"""
ETL Module: Extract satellite CO2 data (OCO-2, GOSAT-2) using xarray and convert to Parquet.
"""
import os
import glob
import time
from typing import List, Dict, Any, Optional
import xarray as xr
import pandas as pd

RAW_DATA_DIR = os.getenv("RAW_DATA_DIR", "/data/raw")
PARQUET_DATA_DIR = os.getenv("PARQUET_DATA_DIR", "/data/parquet")


def list_raw_files(satellite: str = "OCO2", max_files: int = 20) -> List[Dict[str, Any]]:
    """Scan mounted raw data directory for satellite files."""
    base_dir = os.path.join(RAW_DATA_DIR, satellite)
    if not os.path.exists(base_dir):
        return []

    pattern = os.path.join(base_dir, "**", "*.nc4" if satellite == "OCO2" else "*.h5")
    all_files = glob.glob(pattern, recursive=True)

    result = []
    for f in all_files[:max_files]:
        stat = os.stat(f)
        result.append({
            "filename": os.path.basename(f),
            "filepath": f,
            "size_mb": round(stat.st_size / (1024 * 1024), 2),
            "modified": time.ctime(stat.st_mtime)
        })
    return result


def extract_oco2_to_parquet(
    nc4_path: str,
    output_parquet: Optional[str] = None,
    filter_good_quality: bool = False
) -> Dict[str, Any]:
    """
    Extract sounding points from OCO-2 .nc4 file using xarray and save as Parquet.
    """
    if not os.path.exists(nc4_path):
        raise FileNotFoundError(f"File not found: {nc4_path}")

    start_time = time.time()

    # Default output path
    if not output_parquet:
        os.makedirs(PARQUET_DATA_DIR, exist_ok=True)
        basename = os.path.splitext(os.path.basename(nc4_path))[0]
        output_parquet = os.path.join(PARQUET_DATA_DIR, f"{basename}.parquet")

    # Read using xarray
    with xr.open_dataset(nc4_path) as ds:
        # Check required variables
        target_vars = ["latitude", "longitude", "time", "xco2", "xco2_quality_flag"]
        missing = [v for v in target_vars if v not in ds]
        if missing:
            raise ValueError(f"Missing variables in {nc4_path}: {missing}")

        sub_ds = ds[target_vars]
        df = sub_ds.to_dataframe().reset_index()

    # Filter quality if requested
    if filter_good_quality:
        df = df[df["xco2_quality_flag"] == 0]

    # Convert data types for optimal Parquet compression
    if "sounding_id" in df.columns:
        df["sounding_id"] = df["sounding_id"].astype("int64")
    df["xco2_quality_flag"] = df["xco2_quality_flag"].fillna(1).astype("int8")
    df["latitude"] = df["latitude"].astype("float32")
    df["longitude"] = df["longitude"].astype("float32")
    df["xco2"] = df["xco2"].astype("float32")

    # Add source tag
    df["source"] = "OCO2"

    # Save to Parquet
    os.makedirs(os.path.dirname(output_parquet), exist_ok=True)
    df.to_parquet(output_parquet, engine="pyarrow", compression="snappy", index=False)

    elapsed_ms = round((time.time() - start_time) * 1000, 2)
    parquet_size_mb = round(os.path.getsize(output_parquet) / (1024 * 1024), 2)

    return {
        "status": "success",
        "input_nc4": nc4_path,
        "output_parquet": output_parquet,
        "total_records": len(df),
        "parquet_size_mb": parquet_size_mb,
        "extraction_time_ms": elapsed_ms,
        "columns": list(df.columns)
    }
