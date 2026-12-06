"""Đối chiếu đầu ra M4: với M1 (manifest), giữa Zarr và GeoParquet (DuckDB), và vẽ bản đồ kiểm tra.

  python check_outputs.py [--out data] [--png data/check.png]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import duckdb
import numpy as np
import xarray as xr

import config
import writer


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=config.DATA_DIR)
    ap.add_argument("--png", type=Path, default=None)
    ap.add_argument("--source", default="oco2")
    a = ap.parse_args()
    p = config.Params()
    fails = 0

    log = json.loads((a.out / "processed" / "processing_log.json").read_text("utf-8"))
    manifest = json.loads(config.M1_MANIFEST.read_text("utf-8"))
    ds = xr.open_zarr(writer.grid_store(a.out, p), consolidated=False)
    nobs = ds["n_obs"].sum(["lat", "lon"]).compute()

    # 1) Zarr vs manifest M1 (QC của M4 chặt hơn một chút: thêm khoảng vật lý, unc > 0)
    print("[1] Σ n_obs (Zarr) so với n_aoi_good (M1)")
    for key, r in sorted(log.items(), key=lambda kv: kv[1]["day"]):
        if r["status"] != "OK":
            continue
        m1 = manifest[key]["n_aoi_good"]
        z = int(nobs.sel(time=r["day"]))
        ok = z <= m1
        fails += not ok
        if z != m1 or not ok:
            print(f"   {r['day']}: zarr={z} m1={m1} {'(khác: QC M4 chặt hơn)' if ok else 'LỖI zarr > m1'}")
    print(f"   {sum(1 for r in log.values() if r['status']=='OK')} ngày đã kiểm tra")

    # 2) Zarr vs GeoParquet bằng DuckDB
    print("[2] n_obs (Zarr) so với số dòng GeoParquet theo ngày (DuckDB)")
    glob = (a.out / "processed" / "soundings" / f"source={a.source}" / "**" / "*.parquet").as_posix()
    rows = duckdb.sql(
        f"select cast(time at time zone 'UTC' as date) d, count(*) n "
        f"from read_parquet('{glob}') group by 1 order by 1").fetchall()
    pq_counts = {str(d): n for d, n in rows}
    for r in log.values():
        if r["status"] != "OK":
            continue
        z, q = int(nobs.sel(time=r["day"])), pq_counts.get(r["day"], 0)
        if z != q:
            fails += 1
            print(f"   LỖI {r['day']}: zarr={z} parquet={q}")
    print(f"   tổng parquet={sum(pq_counts.values())}, tổng zarr={int(nobs.sum())}")

    # 3) bản đồ kiểm tra
    if a.png:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        m = writer.grid_store(a.out, p).with_name(f"xco2_monthly_{p.res_label}deg.zarr")
        mon = xr.open_zarr(m, consolidated=False).compute() if m.exists() else None
        fig, ax = plt.subplots(1, 2, figsize=(11, 5))
        src = mon.isel(time=0) if mon is not None else ds.sum("time")
        im = ax[0].pcolormesh(src.lon, src.lat, src["xco2_mean"], shading="auto")
        plt.colorbar(im, ax=ax[0], label="XCO2 (ppm)"); ax[0].set_title("xco2_mean (tháng đầu)")
        im = ax[1].pcolormesh(src.lon, src.lat, src["n_obs"], shading="auto")
        plt.colorbar(im, ax=ax[1], label="n_obs"); ax[1].set_title("n_obs")
        fig.savefig(a.png, dpi=110, bbox_inches="tight")
        print(f"[3] đã vẽ {a.png}")

    print("KẾT QUẢ:", "ĐẠT" if fails == 0 else f"{fails} lỗi")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
