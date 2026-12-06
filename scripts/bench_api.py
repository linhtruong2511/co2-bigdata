"""U1.19 – Đo độ trễ các endpoint dữ liệu của API trên dữ liệu thật (chỉ ĐỌC).

Gọi HTTP vào một API đang chạy (mặc định http://127.0.0.1:8000/api/v1), mỗi tình huống chạy
`--warmup` lần khởi động (bỏ) rồi `--repeat` lần đo, in p50/p95/max (mili-giây) và kích thước
phản hồi. Lần gọi đầu của một tiến trình API chậm hơn hẳn (nạp extension, mở kết nối S3, quét
danh mục) nên được in riêng ở cột `cold` (lần gọi đầu tiên của tình huống đầu tiên trong lượt đo
là "lạnh" thật nếu API vừa khởi động).

Chỉ tiêu tham khảo (architecture.md mục 9): p95 danh mục <= 500 ms. Ở đây `stats`/`timeseries`/
`points` là truy vấn phân tích trên Parquet, không phải danh mục, nên dùng mốc 500 ms để so.

Chạy:
    python -m co2.api                      # terminal 1
    python scripts/bench_api.py            # terminal 2
    python scripts/bench_api.py --repeat 50 --concurrency 4 --csv bench_api.csv
"""

from __future__ import annotations

import argparse
import csv
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import httpx

# (tên, đường dẫn, tham số). Hộp lọc điển hình của Explorer: miền bắc Việt Nam.
BBOX = "104,20,108,23"
CASES: list[tuple[str, str, dict]] = [
    ("metadata", "metadata", {}),
    ("stats: tất cả", "stats", {}),
    ("stats: tháng 9", "stats", {"satellites": "OCO2", "year": 2026, "month": "09"}),
    ("stats: bbox + XCO2", "stats", {"bbox": BBOX, "min_xco2": 400, "max_xco2": 430}),
    ("timeseries: tất cả", "timeseries", {}),
    ("timeseries: bbox", "timeseries", {"bbox": BBOX}),
    ("histogram: tất cả", "histogram", {}),
    ("points: tháng 9 (đủ)", "points", {"year": 2026, "month": "09"}),
    ("points: tất cả limit 25000", "points", {"limit": 25000}),
    ("points: tất cả limit 5000 (lấy mẫu)", "points", {"limit": 5000}),
    ("points: bbox", "points", {"bbox": BBOX}),
]


def pct(values: list[float], q: float) -> float:
    """Phân vị q (0..1) bằng nội suy tuyến tính, đủ cho vài chục mẫu."""
    s = sorted(values)
    if len(s) == 1:
        return s[0]
    pos = q * (len(s) - 1)
    lo = int(pos)
    hi = min(lo + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)


def one_call(client: httpx.Client, path: str, params: dict) -> tuple[float, int, int]:
    t0 = time.perf_counter()
    r = client.get(path, params=params)
    dt = (time.perf_counter() - t0) * 1000
    return dt, r.status_code, len(r.content)


def run_case(
    client: httpx.Client, path: str, params: dict, warmup: int, repeat: int, concurrency: int
) -> dict:
    cold, status, size = one_call(client, path, params)
    if status != 200:
        return {"status": status, "cold": cold}
    for _ in range(warmup):
        one_call(client, path, params)
    if concurrency <= 1:
        results = [one_call(client, path, params) for _ in range(repeat)]
    else:
        with ThreadPoolExecutor(concurrency) as pool:
            results = list(pool.map(lambda _: one_call(client, path, params), range(repeat)))
    bad = [r for r in results if r[1] != 200]
    times = [r[0] for r in results if r[1] == 200]
    return {
        "status": 200 if not bad else bad[0][1],
        "cold": cold,
        "p50": statistics.median(times) if times else float("nan"),
        "p95": pct(times, 0.95) if times else float("nan"),
        "max": max(times) if times else float("nan"),
        "kb": size / 1024,
        "n": len(times),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base-url", default="http://127.0.0.1:8000/api/v1")
    ap.add_argument("--repeat", type=int, default=30, help="số lần đo mỗi tình huống")
    ap.add_argument("--warmup", type=int, default=3)
    ap.add_argument("--concurrency", type=int, default=1, help=">1: gọi song song bằng N luồng")
    ap.add_argument("--csv", help="ghi kết quả ra tệp CSV")
    ap.add_argument("--budget-ms", type=float, default=500.0, help="mốc p95 để đánh dấu")
    a = ap.parse_args()

    rows = []
    with httpx.Client(base_url=a.base_url, timeout=60) as client:
        try:
            health = client.get("health").json()
        except httpx.HTTPError as exc:
            print(f"Không gọi được API ở {a.base_url}: {exc}", file=sys.stderr)
            return 2
        print(f"API {a.base_url}  version={health.get('version')}  status={health.get('status')}")
        meta = client.get("metadata").json()
        print(f"Kho: {meta['timeline']}")
        print(f"repeat={a.repeat} warmup={a.warmup} concurrency={a.concurrency}\n")
        head = f"{'tình huống':<38}{'cold':>8}{'p50':>8}{'p95':>8}{'max':>8}{'KB':>9}  ghi chú"
        print(head)
        print("-" * len(head))
        for name, path, params in CASES:
            res = run_case(client, path, params, a.warmup, a.repeat, a.concurrency)
            if res["status"] != 200:
                print(f"{name:<38}{res['cold']:>8.0f}  HTTP {res['status']}")
                rows.append({"case": name, **res})
                continue
            note = "vượt mốc" if res["p95"] > a.budget_ms else ""
            print(
                f"{name:<38}{res['cold']:>8.0f}{res['p50']:>8.1f}{res['p95']:>8.1f}"
                f"{res['max']:>8.1f}{res['kb']:>9.1f}  {note}"
            )
            rows.append({"case": name, **res})
    print("\nĐơn vị: mili-giây (cold = lần gọi đầu của tình huống; KB = kích thước phản hồi).")

    if a.csv:
        with open(a.csv, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(
                fh, fieldnames=["case", "status", "cold", "p50", "p95", "max", "kb", "n"]
            )
            w.writeheader()
            w.writerows(rows)
        print(f"Đã ghi {a.csv}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
