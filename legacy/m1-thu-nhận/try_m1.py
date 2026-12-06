"""Chay thu M1: search -> download -> validate (-> normalize cho tram), ghi manifest JSON.

Vi du:
  python try_m1.py --source oco2 --start 2026-09-01 --end 2026-09-03
  python try_m1.py --source station --start 2025-01-01 --end 2026-03-31 --normalize
  python try_m1.py --source station --start 2025-01-01 --end 2026-03-31 --normalize-only
  python try_m1.py --inspect path/to/file.h5
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path

from config import DATA_DIR, OBS_DIR, SOURCES
from validators import inspect_h5, sha256, validate_era5, validate_lite, validate_station_csv


def make_connector(name: str):
    cfg = SOURCES[name]
    if cfg["kind"] == "earthdata":
        from connectors.earthdata_lite import EarthdataLiteConnector
        return EarthdataLiteConnector(name, cfg)
    if cfg["kind"] == "station_local":
        from connectors.station_local import StationLocalConnector
        return StationLocalConnector(name, cfg)
    if cfg["kind"] == "cds":
        from connectors.cds_era5 import CdsEra5Connector
        return CdsEra5Connector(name, cfg)
    from connectors.gosat2_sftp import Gosat2SftpConnector
    return Gosat2SftpConnector(name, cfg)


def load_manifest(path: Path) -> dict:
    return json.loads(path.read_text("utf-8")) if path.exists() else {}


def save_manifest(path: Path, manifest: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), "utf-8")
    print(f"manifest: {path}")


def register_catalog(conn, out_dir: Path, manifest: dict) -> Path | None:
    """Lay danh muc tram vao RAW va ghi manifest (checksum). Tra ve duong dan ban raw."""
    cat = conn.fetch_catalog(out_dir)
    if cat is not None:
        manifest[f"{conn.name}/catalog/{cat.name}"] = {
            "status": "REGISTERED", "source": conn.name, "file_name": cat.name,
            "size_bytes": cat.stat().st_size, "checksum": sha256(cat),
            "ingested_at": datetime.now(timezone.utc).isoformat()}
        print(f"[catalog] {cat.name}")
    return cat


def normalize_station(a, manifest: dict, catalog: Path | None) -> None:
    """M1.4: chuan hoa du lieu tram da o vung RAW -> data/obs/."""
    from normalizers import station as ns
    version = SOURCES[a.source]["version"]
    ns.run(manifest, a.source, version, a.start, a.end, a.out, OBS_DIR, force=a.renormalize)
    catalog = catalog or ns.latest_catalog(a.out, a.source)
    if catalog is None:
        print("[stations] khong co danh muc tram trong RAW -> bo qua obs/stations.parquet")
        return
    st = ns.write_stations(catalog, OBS_DIR)
    bad = st[st["coord_status"] != "ok"]
    print(f"[stations] {len(st)} tram ({int(st['active'].sum())} dang hoat dong) -> {OBS_DIR / 'stations.parquet'}")
    for _, r in bad.iterrows():
        print(f"   canh bao toa do {r['coord_status']}: {r['station_id']}")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", choices=SOURCES.keys())
    ap.add_argument("--start", type=date.fromisoformat)
    ap.add_argument("--end", type=date.fromisoformat)
    ap.add_argument("--out", type=Path, default=DATA_DIR / "raw")
    ap.add_argument("--inspect", type=Path, help="in cau truc bien cua mot tep HDF5/NetCDF4")
    ap.add_argument("--dry-run", action="store_true", help="chi tim kiem, khong tai")
    ap.add_argument("--normalize", action="store_true",
                    help="(tram) sau khi kiem tra, chuan hoa vao data/obs (M1.4)")
    ap.add_argument("--normalize-only", action="store_true",
                    help="(tram) chi chuan hoa tu du lieu RAW da co, khong search/tai")
    ap.add_argument("--renormalize", action="store_true",
                    help="(tram) chuan hoa lai ca tep da chuan hoa voi tham so hien tai")
    a = ap.parse_args()

    if a.inspect:
        inspect_h5(a.inspect)
        return
    if not (a.source and a.start and a.end):
        ap.error("can --source, --start, --end")
    a.normalize = a.normalize or a.renormalize
    kind = SOURCES[a.source]["kind"]
    is_station = kind == "station_local"
    if (a.normalize or a.normalize_only or a.renormalize) and not is_station:
        ap.error("--normalize chi ap dung cho --source station")

    manifest_path = DATA_DIR / "manifest.json"
    if a.normalize_only:
        manifest = load_manifest(manifest_path)
        catalog = register_catalog(make_connector(a.source), a.out, manifest)
        normalize_station(a, manifest, catalog)
        save_manifest(manifest_path, manifest)
        return

    conn = make_connector(a.source)
    print(f"[search] {a.source} {a.start} -> {a.end}")
    files = conn.search(a.start, a.end)
    print(f"  tim thay {len(files)} tep")
    for f in files[:10]:
        print(f"   - {f.day} {f.name}")
    if len(files) > 10:
        print(f"   ... va {len(files) - 10} tep nua")
    if a.dry_run or not files:
        return

    print("[download]")
    paths = conn.download(files, a.out)

    print("[validate]")
    manifest = load_manifest(manifest_path)
    version = SOURCES[a.source]["version"]
    var_map = SOURCES[a.source].get("var_map")
    verbose = len(paths) <= 20          # nhieu tep (du lieu tram): chi in tep bi tu choi
    counts = {"REGISTERED": 0, "REJECTED": 0}
    for p in paths:
        if is_station:
            r = validate_station_csv(p)
        elif kind == "cds":
            r = validate_era5(p, SOURCES[a.source])
        elif var_map is None:
            print(f"  {p.name}: chua co var_map (GOSAT-2) - dung --inspect de xem bien")
            continue
        else:
            r = validate_lite(p, var_map)
        r.update(source=a.source, version=version, file_name=p.name,
                 size_bytes=p.stat().st_size, checksum=sha256(p),
                 ingested_at=datetime.now(timezone.utc).isoformat())
        key = f"{a.source}/{version}/{p.name}"  # khoa duy nhat => idempotent
        old = manifest.get(key, {})
        if "normalized" in old and old.get("checksum") == r["checksum"]:
            r["normalized"] = old["normalized"]  # tep khong doi: giu dau "da chuan hoa"
        manifest[key] = r
        counts[r["status"]] += 1
        if r["status"] == "REJECTED":
            print(f"  {p.name}: REJECTED | {r['reject_reason']}")
        elif verbose:
            if is_station:
                info = f"rows={r['n_rows']} chi tieu={len(r['params'])}"
            elif kind == "cds":
                info = f"gio={r['n_times']} luoi={r['n_lat']}x{r['n_lon']} canh bao={len(r['warnings'])}"
            else:
                info = f"AOI={r['n_aoi']} tot={r['n_aoi_good']}"
            print(f"  {p.name}: REGISTERED | {info}")
        if kind == "cds" and r["status"] == "REGISTERED" and r["warnings"] and not verbose:
            print(f"  {p.name}: canh bao: {'; '.join(r['warnings'])}")
    print(f"  tong: {counts['REGISTERED']} REGISTERED, {counts['REJECTED']} REJECTED")

    if is_station and a.normalize:
        catalog = register_catalog(conn, a.out, manifest)
        normalize_station(a, manifest, catalog)
    save_manifest(manifest_path, manifest)


if __name__ == "__main__":
    main()
