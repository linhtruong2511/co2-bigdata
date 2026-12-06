"""Đo khả năng mở rộng của M4 theo số worker Dask (tiêu chí "Khả năng mở rộng", bảng 26).

Hai chế độ:
  vn      AOI Việt Nam, lưới 0,1°           (tải thực tế: mỗi tệp chỉ còn vài trăm sounding)
  stress  AOI toàn cầu, lưới 0,5°, ghi parquet (mỗi tệp ~150 nghìn sounding: tải nặng hơn)

  python bench_scaling.py --mode stress --workers 1 2 4 8 --reps 3
"""
from __future__ import annotations

import argparse
import csv
import shutil
import statistics
import sys
import time
from datetime import date
from pathlib import Path

import config
import pipeline

MODES = {
    "vn": config.Params(),
    "stress": config.Params(aoi=(-180.0, -90.0, 180.0, 90.0), res_deg=0.5),
}


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=MODES, default="vn")
    ap.add_argument("--workers", type=int, nargs="+", default=[1, 2, 4, 8])
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--start", type=date.fromisoformat, default=date(2026, 7, 1))
    ap.add_argument("--end", type=date.fromisoformat, default=date(2026, 9, 3))
    ap.add_argument("--source", default="oco2")
    a = ap.parse_args()

    p = MODES[a.mode]
    tmp = config.DATA_DIR / "bench_tmp"
    out_dir = config.DATA_DIR / "bench"
    out_dir.mkdir(parents=True, exist_ok=True)
    from cluster import make_client

    def one_run(client) -> float:
        shutil.rmtree(tmp, ignore_errors=True)
        s = pipeline.run(a.source, a.start, a.end, p, tmp, client, force=True,
                         write_parquet=(a.mode == "stress"), verbose=False)
        assert s["errors"] == 0, s["error_details"][:1]
        return s["wall_s"]

    rows = []
    # mốc tuần tự (không Dask)
    seq = [one_run(None) for _ in range(a.reps)]
    rows.append({"workers": 0, "median_s": statistics.median(seq), "min_s": min(seq), "startup_s": 0.0})
    print(f"tuần tự: median={rows[0]['median_s']:.2f}s  runs={seq}")

    for n in a.workers:
        t0 = time.perf_counter()
        client = make_client(n, dashboard=None)
        startup = time.perf_counter() - t0
        try:
            one_run(client)  # chạy khởi động (nạp module trên worker), không tính
            times = [one_run(client) for _ in range(a.reps)]
        finally:
            client.close()
        rows.append({"workers": n, "median_s": statistics.median(times), "min_s": min(times),
                     "startup_s": round(startup, 2)})
        print(f"{n} worker: median={rows[-1]['median_s']:.2f}s  runs={times}  startup={startup:.1f}s")

    base = next(r["median_s"] for r in rows if r["workers"] == (a.workers[0] if a.workers[0] == 1 else 0))
    for r in rows:
        r["speedup_vs_1w"] = round(base / r["median_s"], 2) if r["workers"] > 0 else ""
        r["efficiency"] = round(base / r["median_s"] / r["workers"], 2) if r["workers"] > 0 else ""
    shutil.rmtree(tmp, ignore_errors=True)

    csv_path = out_dir / f"bench_{a.mode}.csv"
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(f"\n| worker | median (s) | min (s) | speedup so với 1 worker | hiệu suất | khởi động cluster (s) |\n|---|---|---|---|---|---|")
    for r in rows:
        label = "tuần tự" if r["workers"] == 0 else r["workers"]
        print(f"| {label} | {r['median_s']:.2f} | {r['min_s']:.2f} | {r['speedup_vs_1w']} | {r['efficiency']} | {r['startup_s']} |")
    print(f"\nđã ghi {csv_path}  (chế độ {a.mode}, {len(pipeline.discover(a.source, a.start, a.end)[0])} tệp)")


if __name__ == "__main__":
    main()
