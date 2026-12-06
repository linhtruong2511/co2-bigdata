"""Đo khả năng mở rộng của M4 theo số worker Dask (thay `legacy/m4-xu-ly-song-song/bench_scaling.py`).

Khác prototype: RAW nằm trên S3 nên mỗi task phải **tải** rồi mới **tính**; báo cáo tách riêng
thời gian tải (S3 → đĩa), đọc HDF5, tính (QC + gộp lưới) và ghi (driver, tuần tự). Mỗi lần đo ghi
vào tiền tố tạm `processed/_bench_xxx/` và dùng `record_runs=False`, nên không đụng dữ liệu thật
hay `processing_runs`; chỉ **đọc** danh mục `raw_files` và các object RAW.

Hai chế độ:
  vn      AOI Việt Nam, lưới 0,1°, chỉ ghi lưới (mỗi tệp chỉ còn vài trăm sounding)
  stress  AOI toàn cầu, lưới 0,5°, ghi cả Parquet (mỗi tệp ~100 nghìn sounding: tải tính toán nặng)

  python scripts/bench_m4_scaling.py --mode vn --workers 1 2 4 8 --reps 3
"""

from __future__ import annotations

import argparse
import csv
import shutil
import statistics
import sys
import tempfile
import time
import uuid
from datetime import date
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / "deploy" / ".env", override=False)

from co2.processing import Params
from co2.processing.cluster import close_client, make_client
from co2.processing.discover import discover
from co2.processing.pipeline import RunSummary, run
from co2.processing.writer import Layout
from co2.storage import get_filesystem

MODES = {
    "vn": (Params(), False),
    "stress": (Params(aoi=(-180.0, -90.0, 180.0, 90.0), res_deg=0.5), True),
}


def one_run(mode: str, start: date, end: date, client, tmp_root: Path) -> RunSummary:
    params, soundings = MODES[mode]
    layout = Layout(prefix=f"processed/_bench_{uuid.uuid4().hex[:10]}")
    try:
        s = run(
            start, end, params, client=client, force=True, write_soundings=soundings,
            record_runs=False, layout=layout, tmp_root=tmp_root,
        )  # fmt: skip
    finally:
        fs = get_filesystem()
        fs.invalidate_cache()
        if fs.exists(layout.prefix):
            fs.rm(layout.prefix, recursive=True)
    assert not s.errors, s.errors[:1]
    return s


def med(rows: list[RunSummary], attr: str) -> float:
    return statistics.median(getattr(r, attr) for r in rows)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=MODES, default="vn")
    ap.add_argument("--workers", type=int, nargs="+", default=[1, 2, 4, 8])
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--start", type=date.fromisoformat, default=date(2026, 7, 1))
    ap.add_argument("--end", type=date.fromisoformat, default=date(2026, 9, 3))
    ap.add_argument("--out", type=Path, default=ROOT / "docs" / "bench_m4_scaling")
    a = ap.parse_args()

    n_files = len(discover(a.start, a.end))
    print(f"[bench] chế độ {a.mode}: {n_files} tệp ({a.start} → {a.end}), {a.reps} lần/cấu hình")
    tmp_root = Path(tempfile.mkdtemp(prefix="co2_bench_"))
    results: list[dict] = []

    def record(label, workers, runs: list[RunSummary], startup: float) -> None:
        results.append(
            {
                "workers": workers,
                "median_wall_s": round(med(runs, "wall_s"), 2),
                "min_wall_s": round(min(r.wall_s for r in runs), 2),
                "download_s": round(med(runs, "download_s"), 1),
                "read_s": round(med(runs, "read_s"), 1),
                "compute_s": round(med(runs, "compute_s"), 1),
                "write_s": round(med(runs, "write_s"), 1),
                "startup_s": round(startup, 1),
            }
        )
        r = results[-1]
        print(
            f"{label}: wall median={r['median_wall_s']}s min={r['min_wall_s']}s | cộng dồn: "
            f"tải={r['download_s']}s đọc={r['read_s']}s tính={r['compute_s']}s "
            f"ghi(driver)={r['write_s']}s | khởi động={r['startup_s']}s",
            flush=True,
        )

    try:
        record(
            "tuần tự",
            0,
            [one_run(a.mode, a.start, a.end, None, tmp_root) for _ in range(a.reps)],
            0.0,
        )
        for n in a.workers:
            t0 = time.perf_counter()
            client = make_client(n, dashboard=None)
            startup = time.perf_counter() - t0
            try:
                one_run(
                    a.mode, a.start, a.end, client, tmp_root
                )  # khởi động: nạp module trên worker
                runs = [one_run(a.mode, a.start, a.end, client, tmp_root) for _ in range(a.reps)]
            finally:
                close_client(client)
            record(f"{n} worker", n, runs, startup)
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)

    base = next(r["median_wall_s"] for r in results if r["workers"] == 1)
    for r in results:
        w = r["workers"]
        r["speedup_vs_1w"] = round(base / r["median_wall_s"], 2) if w else ""
        r["efficiency"] = round(base / r["median_wall_s"] / w, 2) if w else ""

    a.out.mkdir(parents=True, exist_ok=True)
    csv_path = a.out / f"bench_{a.mode}.csv"
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(results[0]))
        w.writeheader()
        w.writerows(results)

    print(
        "\n| worker | wall median (s) | speedup vs 1 worker | hiệu suất | tải (s) | đọc (s) | tính (s) "
        "| ghi driver (s) | khởi động (s) |\n|---|---|---|---|---|---|---|---|---|"
    )
    for r in results:
        label = "tuần tự" if r["workers"] == 0 else r["workers"]
        print(
            f"| {label} | {r['median_wall_s']} | {r['speedup_vs_1w']} | {r['efficiency']} "
            f"| {r['download_s']} | {r['read_s']} | {r['compute_s']} | {r['write_s']} | {r['startup_s']} |"
        )
    print(f"\nđã ghi {csv_path} (chế độ {a.mode}, {n_files} tệp)")


if __name__ == "__main__":  # bắt buộc trên Windows (spawn)
    main()
