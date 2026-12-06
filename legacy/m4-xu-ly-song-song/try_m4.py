"""Chạy thử M4: RAW (M1) -> QC -> AOI -> lưới ngày (Zarr) + sounding (GeoParquet).

Ví dụ:
  python try_m4.py --source oco2 --start 2026-07-01 --end 2026-09-03 --workers 4
  python try_m4.py --source oco2 --start 2026-07-01 --end 2026-07-03 --workers 0   # tuần tự, gỡ lỗi
  python try_m4.py --stage aux --start 2026-01-01 --end 2026-01-31 --workers 0     # M4.6
  python try_m4.py --stage collocate --start 2026-01-01 --end 2026-01-31           # M4.7
"""
from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

import config
import pipeline


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", choices=["xco2", "aux", "collocate"], default="xco2",
                    help="xco2: M4.2-M4.8 (mặc định); aux: M4.6 ERA5 -> lưới; collocate: M4.7 ghép")
    ap.add_argument("--radius-km", type=float, default=config.CollocParams().radius_km)
    ap.add_argument("--window-hours", type=int, default=config.CollocParams().window_hours)
    ap.add_argument("--source", default="oco2")
    ap.add_argument("--start", type=date.fromisoformat, required=True)
    ap.add_argument("--end", type=date.fromisoformat, required=True)
    ap.add_argument("--workers", type=int, default=4, help="0 = chạy tuần tự, không dùng Dask")
    ap.add_argument("--out", type=Path, default=config.DATA_DIR)
    ap.add_argument("--aoi", type=float, nargs=4, metavar=("W", "S", "E", "N"),
                    default=config.Params().aoi)
    ap.add_argument("--res", type=float, default=config.Params().res_deg)
    ap.add_argument("--force", action="store_true", help="xử lý lại cả tệp đã xử lý")
    ap.add_argument("--no-parquet", action="store_true")
    ap.add_argument("--monthly", action="store_true", help="sau khi xử lý, tổng hợp lưới tháng")
    a = ap.parse_args()

    p = config.Params(aoi=tuple(a.aoi), res_deg=a.res)
    if a.stage == "collocate":
        pipeline.run_collocate(a.source, a.start, a.end, p,
                               config.CollocParams(a.radius_km, a.window_hours), a.out)
        return
    client = None
    if a.workers > 0:
        from cluster import make_client
        client = make_client(a.workers)
        print(f"[dask] {a.workers} worker; dashboard: {client.dashboard_link}")
    try:
        if a.stage == "aux":
            pipeline.run_aux(a.start, a.end, p, None, a.out, client, a.force)
            return
        pipeline.run(a.source, a.start, a.end, p, a.out, client, a.force, not a.no_parquet)
        if a.monthly:
            import writer
            print("[monthly]", writer.write_monthly(a.out, p))
    finally:
        if client is not None:
            client.close()


if __name__ == "__main__":  # bắt buộc trên Windows (spawn)
    main()
