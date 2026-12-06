"""U1.7 – Spike: lấy lat/lon từ cột `geometry` (WKB Point) của sounding trên S3. Chỉ ĐỌC.

So sánh:
  (a) DuckDB + extension `spatial`: ST_X / ST_Y ngay trong SQL (lọc bbox + gộp trong DuckDB).
  (b) pyarrow đọc S3 + giải mã WKB trong Python:
        b1 = numpy (Point WKB cố định 21 byte: 1 byte thứ tự + 4 byte kiểu + 8 byte x + 8 byte y)
        b2 = shapely.from_wkb + get_x/get_y
Đo trên hai phạm vi thật (tháng 1, toàn bộ) và trên dữ liệu NHÂN BẢN trong bộ nhớ (để ngoại suy
sang vài tháng/vài năm vì dữ liệu hiện có rất nhỏ). Có kiểm tra ba cách ra cùng tọa độ.

Chạy:  python scripts/spike_geometry_latlon.py [--repeat 5]
"""

from __future__ import annotations

import argparse
import statistics
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / "deploy" / ".env", override=False)
sys.path.insert(0, str(ROOT / "scripts"))

import duckdb  # noqa: E402
import numpy as np  # noqa: E402
import pyarrow as pa  # noqa: E402
import pyarrow.parquet as pq  # noqa: E402
import shapely  # noqa: E402
from spike_duckdb_s3 import connect  # noqa: E402

from co2.storage.config import Settings  # noqa: E402
from co2.storage.s3 import get_filesystem  # noqa: E402

BASE = "processed/soundings/source=oco2/year=2026"
# Hộp lọc điển hình của Explorer: miền bắc Việt Nam, và khoảng XCO2.
BBOX = (104.0, 20.0, 108.0, 23.0)  # lon_min, lat_min, lon_max, lat_max
XMIN, XMAX = 400.0, 430.0


def timed(fn, repeat: int) -> tuple[float, float, object]:
    """Trả (min, median) giây của `repeat` lần chạy và kết quả lần cuối."""
    ts, out = [], None
    for _ in range(repeat):
        t0 = time.perf_counter()
        out = fn()
        ts.append(time.perf_counter() - t0)
    return min(ts), statistics.median(ts), out


def decode_point_wkb_numpy(col: pa.ChunkedArray) -> tuple[np.ndarray, np.ndarray]:
    """Giải mã nhanh Point WKB little-endian (21 byte/điểm) bằng numpy; sai giả định → lỗi."""
    arr = col.combine_chunks()
    off = np.frombuffer(arr.buffers()[1], dtype=np.int32 if arr.type == pa.binary() else np.int64)
    off = off[arr.offset : arr.offset + len(arr) + 1]
    if len(arr) and not np.all(np.diff(off) == 21):
        raise ValueError("có geometry không phải Point 2D 21 byte")
    raw = np.frombuffer(arr.buffers()[2], dtype=np.uint8)[off[0] : off[0] + 21 * len(arr)]
    rec = raw.reshape(-1, 21)
    if len(arr) and not np.all(rec[:, 0] == 1):
        raise ValueError("WKB không phải little-endian")
    xy = np.ascontiguousarray(rec[:, 5:21]).view("<f8").reshape(-1, 2)
    return xy[:, 0], xy[:, 1]


def decode_point_wkb_shapely(col: pa.ChunkedArray) -> tuple[np.ndarray, np.ndarray]:
    g = shapely.from_wkb(col.combine_chunks().to_numpy(zero_copy_only=False))
    return shapely.get_x(g), shapely.get_y(g)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repeat", type=int, default=5)
    args = ap.parse_args()
    rep = args.repeat

    s3 = Settings.from_env().s3
    con = connect(s3)
    con.execute("SET TimeZone='UTC'")
    con.execute("INSTALL spatial")
    con.execute("LOAD spatial")
    fs = get_filesystem()
    fs.invalidate_cache()

    scopes = {
        "tháng 1": f"{BASE}/month=01/part-*.parquet",
        "toàn bộ": f"{BASE}/month=*/part-*.parquet",
    }
    lon0, lat0, lon1, lat1 = BBOX

    print(f"duckdb {duckdb.__version__}, pyarrow {pa.__version__}, shapely {shapely.__version__}")
    print(f"bbox lọc = {BBOX}, xco2 trong [{XMIN}, {XMAX}], lặp {rep} lần (min / median giây)\n")

    for name, pattern in scopes.items():
        files = sorted(p for p in fs.glob(pattern) if p.endswith(".parquet"))
        url = f"s3://{BASE}/{pattern.split(BASE + '/')[1]}"
        n = con.execute(f"SELECT count(*) FROM read_parquet('{url}')").fetchone()[0]
        print(f"=== {name}: {len(files)} tệp, {n} dòng ===")

        # ---- (a) DuckDB spatial -------------------------------------------------------------
        sql_stats = f"""
            SELECT count(*), avg(xco2), stddev(xco2), min(xco2), max(xco2), median(xco2)
            FROM read_parquet('{url}')
            WHERE ST_X(geometry) BETWEEN {lon0} AND {lon1}
              AND ST_Y(geometry) BETWEEN {lat0} AND {lat1}
              AND xco2 BETWEEN {XMIN} AND {XMAX}"""
        sql_points = f"""
            SELECT time, ST_Y(geometry) AS latitude, ST_X(geometry) AS longitude, xco2,
                   xco2_uncertainty, sounding_id
            FROM read_parquet('{url}')
            WHERE ST_X(geometry) BETWEEN {lon0} AND {lon1}
              AND ST_Y(geometry) BETWEEN {lat0} AND {lat1}
              AND xco2 BETWEEN {XMIN} AND {XMAX}"""
        sql_novalue = f"SELECT count(*), avg(xco2) FROM read_parquet('{url}') WHERE xco2 BETWEEN {XMIN} AND {XMAX}"

        a_base = timed(lambda: con.execute(sql_novalue).fetchall()[0], rep)
        a_stats = timed(lambda: con.execute(sql_stats).fetchall()[0], rep)
        a_pts = timed(lambda: con.sql(sql_points).to_arrow_table(), rep)
        print(f"  (đối chứng) lọc chỉ theo xco2, không đụng geometry : {a_base[0]:.3f} / {a_base[1]:.3f}")
        print(f"  (a) DuckDB spatial: stats có lọc bbox                 : {a_stats[0]:.3f} / {a_stats[1]:.3f}  -> {a_stats[2][0]} dòng")
        print(f"  (a) DuckDB spatial: points có lọc bbox (arrow)        : {a_pts[0]:.3f} / {a_pts[1]:.3f}  -> {a_pts[2].num_rows} dòng")

        # ---- (b) pyarrow + WKB --------------------------------------------------------------
        cols = ["time", "xco2", "xco2_uncertainty", "sounding_id", "geometry"]

        def read_arrow() -> pa.Table:
            return pq.read_table(files, columns=cols, filesystem=fs, partitioning=None)

        b_read = timed(read_arrow, rep)
        tbl = b_read[2]
        b1 = timed(lambda: decode_point_wkb_numpy(tbl["geometry"]), rep)
        b2 = timed(lambda: decode_point_wkb_shapely(tbl["geometry"]), rep)

        def b_stats() -> tuple:
            lon, lat = decode_point_wkb_numpy(tbl["geometry"])
            x = tbl["xco2"].to_numpy()
            m = (lon >= lon0) & (lon <= lon1) & (lat >= lat0) & (lat <= lat1) & (x >= XMIN) & (x <= XMAX)
            v = x[m].astype("float64")  # float32 cộng dồn sẽ lệch ~1e-5 so với DuckDB (double)
            return (int(m.sum()), float(v.mean()), float(v.std(ddof=1)), float(v.min()), float(v.max()), float(np.median(v)))

        b_total = timed(b_stats, rep)
        print(f"  (b) pyarrow đọc S3 (chỉ cột cần, kể cả geometry)       : {b_read[0]:.3f} / {b_read[1]:.3f}")
        print(f"      giải mã WKB numpy (b1)                            : {b1[0]:.4f} / {b1[1]:.4f}")
        print(f"      giải mã WKB shapely (b2)                          : {b2[0]:.4f} / {b2[1]:.4f}")
        print(f"      stats có lọc bbox sau khi đã đọc (b1, chưa tính đọc): {b_total[0]:.4f} / {b_total[1]:.4f}  -> {b_total[2][0]} dòng")

        # ---- Đối chiếu kết quả --------------------------------------------------------------
        da = con.execute(
            f"SELECT sounding_id, ST_X(geometry), ST_Y(geometry) FROM read_parquet('{url}') ORDER BY sounding_id"
        ).fetchnumpy()
        lon1_, lat1_ = b1[2]
        lon2_, lat2_ = b2[2]
        order = np.argsort(tbl["sounding_id"].to_numpy(), kind="stable")
        same_b = np.array_equal(lon1_, lon2_) and np.array_equal(lat1_, lat2_)
        diff = max(
            float(np.max(np.abs(da["st_x(geometry)"] - lon1_[order]))),
            float(np.max(np.abs(da["st_y(geometry)"] - lat1_[order]))),
        )
        stats_ok = (
            a_stats[2][0] == b_total[2][0]
            and abs(a_stats[2][1] - b_total[2][1]) < 1e-9
            and abs(a_stats[2][5] - b_total[2][5]) < 1e-9
        )
        print(f"  đối chiếu: b1==b2 {same_b}; |a-b1| lớn nhất {diff:.3g} độ; stats a==b {stats_ok}\n")

    # ---- Ngoại suy: nhân bản dữ liệu trong bộ nhớ ---------------------------------------------
    print("=== Ngoại suy (CPU, dữ liệu đã nằm trong bộ nhớ, không tính mạng S3) ===")
    base = pq.read_table(
        sorted(p for p in fs.glob(f"{BASE}/month=*/part-*.parquet") if p.endswith(".parquet")),
        columns=["xco2", "geometry"], partitioning=None,
        filesystem=fs,
    )
    for factor in (10, 100):
        big = pa.concat_tables([base] * factor)
        n = big.num_rows
        con.register("big_arrow", big)
        sql = f"""SELECT count(*), avg(xco2) FROM big_arrow
                  WHERE ST_X(geometry) BETWEEN {lon0} AND {lon1} AND ST_Y(geometry) BETWEEN {lat0} AND {lat1}"""
        ta = timed(lambda: con.execute(sql).fetchall()[0], rep)

        def b_only() -> int:
            lon, lat = decode_point_wkb_numpy(big["geometry"])
            return int(((lon >= lon0) & (lon <= lon1) & (lat >= lat0) & (lat <= lat1)).sum())

        tb = timed(b_only, rep)
        print(f"  {n:>10} dòng: (a) DuckDB {ta[0]:.3f}/{ta[1]:.3f} s   (b1) numpy {tb[0]:.3f}/{tb[1]:.3f} s")
        con.unregister("big_arrow")
    return 0


if __name__ == "__main__":
    sys.exit(main())
