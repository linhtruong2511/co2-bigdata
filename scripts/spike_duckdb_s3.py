"""U1.6 – Spike: DuckDB (httpfs) đọc sounding GeoParquet trực tiếp từ SeaweedFS.

Chỉ ĐỌC, không ghi gì lên S3/Postgres. In ra:
  - các tệp part-* trong processed/soundings/ (để thấy cả tệp cũ như part-0.parquet);
  - với mỗi tệp được chọn: cột thật + kiểu DuckDB, kiểu cột `geometry`, có `sounding_id` không,
    số dòng, 3 dòng mẫu, metadata GeoParquet ("geo");
  - thử đọc có/không extension `spatial`.

Chạy:  python scripts/spike_duckdb_s3.py [--file processed/soundings/.../part-XXXX.parquet]
Cần stack Docker (SeaweedFS) đang chạy; cấu hình S3 lấy từ deploy/.env (như các script khác).
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / "deploy" / ".env", override=False)

import duckdb  # noqa: E402

from co2.storage.config import S3Settings, Settings  # noqa: E402
from co2.storage.s3 import get_filesystem  # noqa: E402

PREFIX = "processed/soundings"


def connect(s3: S3Settings) -> duckdb.DuckDBPyConnection:
    """DuckDB + httpfs trỏ vào SeaweedFS (URL kiểu path, không TLS nếu endpoint là http)."""
    u = urlparse(s3.endpoint_url)
    con = duckdb.connect()
    con.execute("INSTALL httpfs")
    con.execute("LOAD httpfs")
    # CREATE SECRET không nhận tham số ràng buộc cho DDL → dựng chuỗi; giá trị không được in ra.
    con.execute(
        f"""CREATE SECRET seaweed (
            TYPE s3, KEY_ID '{s3.access_key}', SECRET '{s3.secret_key}',
            REGION '{s3.region}', ENDPOINT '{u.netloc}', URL_STYLE 'path',
            USE_SSL {'true' if u.scheme == 'https' else 'false'}
        )"""
    )
    return con


def pick_files(all_files: list[str], explicit: str | None) -> list[str]:
    if explicit:
        return [explicit]
    picked: list[str] = []
    legacy = [f for f in all_files if not Path(f).name.startswith("part-2")]  # part-0, v.v.
    new = sorted(f for f in all_files if f not in legacy)
    if new:
        picked.append(new[-1])  # tệp ngày mới nhất do writer.py hiện tại ghi
    picked.extend(legacy[:1])  # một tệp "lạ" (part-0.parquet) nếu có
    return picked


def inspect(con: duckdb.DuckDBPyConnection, key: str) -> None:
    url = f"s3://{key}"
    print(f"\n{'=' * 78}\n{url}\n{'=' * 78}")

    t0 = time.perf_counter()
    cols = con.execute(f"DESCRIBE SELECT * FROM read_parquet('{url}')").fetchall()
    print(f"[DESCRIBE] {time.perf_counter() - t0:.2f}s")
    for name, typ, *_ in cols:
        print(f"  {name:<20} {typ}")
    names = {c[0] for c in cols}
    geom_type = next((c[1] for c in cols if c[0] == "geometry"), None)
    print(f"\n  -> có cột geometry : {'geometry' in names} (kiểu DuckDB: {geom_type})")
    print(f"  -> có sounding_id  : {'sounding_id' in names}")
    print(f"  -> có latitude/longitude: {'latitude' in names or 'lat' in names}/"
          f"{'longitude' in names or 'lon' in names}")

    t0 = time.perf_counter()
    n = con.execute(f"SELECT count(*) FROM read_parquet('{url}')").fetchone()[0]
    print(f"\n[COUNT] {n} dòng ({time.perf_counter() - t0:.2f}s)")

    print("\n[parquet_schema] kiểu vật lý/logic (cột geometry):")
    for row in con.execute(
        f"SELECT name, type, logical_type, converted_type FROM parquet_schema('{url}') "
        "WHERE name = 'geometry'"
    ).fetchall():
        print(f"  {row}")

    print("\n[parquet_kv_metadata] khóa metadata:")
    for k, v in con.execute(f"SELECT key, value FROM parquet_kv_metadata('{url}')").fetchall():
        key_s = k.decode() if isinstance(k, bytes) else k
        val_s = (v.decode() if isinstance(v, bytes) else v)[:600]
        print(f"  {key_s}: {val_s}")

    other = [c[0] for c in cols if c[0] != "geometry"]
    sel = ", ".join(other)
    print("\n[3 dòng mẫu, bỏ geometry]")
    for row in con.execute(f"SELECT {sel} FROM read_parquet('{url}') LIMIT 3").fetchall():
        print(f"  {row}")

    if geom_type is not None:
        print("\n[geometry không có spatial] 1 giá trị:")
        try:
            v = con.execute(f"SELECT geometry FROM read_parquet('{url}') LIMIT 1").fetchone()[0]
            print(f"  python type={type(v).__name__}, repr={repr(v)[:80]}")
        except Exception as e:  # noqa: BLE001 - spike: muốn thấy mọi lỗi
            print(f"  LỖI: {type(e).__name__}: {e}")


def try_spatial(con: duckdb.DuckDBPyConnection, key: str) -> None:
    print(f"\n{'-' * 78}\n[spatial] thử INSTALL/LOAD spatial và đọc geometry\n{'-' * 78}")
    url = f"s3://{key}"
    try:
        t0 = time.perf_counter()
        con.execute("INSTALL spatial")
        con.execute("LOAD spatial")
        print(f"  cài + nạp spatial: {time.perf_counter() - t0:.2f}s")
    except Exception as e:  # noqa: BLE001
        print(f"  KHÔNG nạp được spatial: {type(e).__name__}: {e}")
        return
    cols = con.execute(f"DESCRIBE SELECT * FROM read_parquet('{url}')").fetchall()
    print(f"  kiểu cột geometry sau khi có spatial: {next((c[1] for c in cols if c[0] == 'geometry'), None)}")
    try:
        rows = con.execute(
            f"SELECT ST_X(geometry), ST_Y(geometry) FROM read_parquet('{url}') LIMIT 3"
        ).fetchall()
        print(f"  ST_X/ST_Y thử 3 dòng: {rows}")
    except Exception as e:  # noqa: BLE001
        print(f"  ST_X/ST_Y LỖI: {type(e).__name__}: {e}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--file", help="khóa S3 (bucket/key) của một tệp cụ thể")
    ap.add_argument("--no-spatial", action="store_true", help="bỏ bước thử extension spatial")
    args = ap.parse_args()

    s3 = Settings.from_env().s3
    print(f"duckdb {duckdb.__version__}, endpoint {s3.endpoint_url}")

    fs = get_filesystem()
    fs.invalidate_cache()
    files = sorted(p for p in fs.find(PREFIX) if p.endswith(".parquet"))
    print(f"\n{len(files)} tệp parquet dưới {PREFIX}/")
    by_dir: dict[str, list[str]] = {}
    for f in files:
        by_dir.setdefault(str(Path(f).parent).replace("\\", "/"), []).append(Path(f).name)
    for d, names in by_dir.items():
        odd = [n for n in names if not n.startswith("part-2")]
        print(f"  {d}: {len(names)} tệp" + (f"  (tên lạ: {odd})" if odd else ""))
    if not files:
        print("Không có tệp nào, dừng.")
        return 1

    con = connect(s3)
    chosen = pick_files(files, args.file)
    for key in chosen:
        inspect(con, key)
    if not args.no_spatial:
        try_spatial(con, chosen[0])
    return 0


if __name__ == "__main__":
    sys.exit(main())
