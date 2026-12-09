"""CLI M5: sinh bản đồ tháng XCO2 + độ bất định bằng IDW.

Ví dụ::

    python -m co2.ml idw --start 2026-01-01 --end 2026-03-31          # sinh COG + ghi products (kèm CV)
    python -m co2.ml idw --start 2026-01-01 --end 2026-03-31 --dry-run  # chỉ tính, không ghi
    python -m co2.ml evaluate --start 2026-01-01 --end 2026-03-31      # kiểm định chéo theo khối

Mã thoát: 0 ổn; 1 có tháng không có dữ liệu (để lịch tự động biết mà cảnh báo).
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import date
from pathlib import Path

from co2 import domain
from co2.ml import product
from co2.ml.idw import IDWParams


def _load_env(files: list[Path]) -> None:
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    for f in files:
        if f.exists():
            load_dotenv(f, override=False)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="python -m co2.ml", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--start", type=date.fromisoformat, required=True)
        p.add_argument("--end", type=date.fromisoformat, required=True)
        p.add_argument("--source", default="oco2", help="nguồn của lưới tháng (mặc định oco2)")
        p.add_argument("--res", type=float, default=domain.GRID_RES_DEG)
        p.add_argument("--power", type=float, default=IDWParams.power)
        p.add_argument("--k", type=int, default=IDWParams.k, help="số láng giềng")
        p.add_argument("--max-km", type=float, default=IDWParams.max_distance_km)
        p.add_argument(
            "--dist-unc",
            type=float,
            default=IDWParams.distance_unc_ppm_per_km,
            help="độ bất định cộng thêm (ppm) trên mỗi km tới ô quan trắc gần nhất",
        )
        p.add_argument("--block-deg", type=float, default=2.0, help="cỡ khối kiểm định chéo")
        p.add_argument("--env-file", type=Path, action="append")
        p.add_argument("-v", "--verbose", action="store_true")

    p_idw = sub.add_parser("idw", help="sinh COG (giá trị + độ bất định) và ghi products")
    common(p_idw)
    p_idw.add_argument(
        "--min-cells",
        type=int,
        default=product.MIN_OBSERVED_CELLS,
        help="số ô quan trắc tối thiểu của tháng để sinh bản đồ",
    )
    p_idw.add_argument("--dry-run", action="store_true", help="tính nhưng không ghi COG/products")
    p_idw.add_argument(
        "--no-eval", action="store_true", help="bỏ kiểm định chéo (stats sẽ không có cv_block)"
    )

    p_ev = sub.add_parser("evaluate", help="kiểm định chéo theo khối không gian, in JSON")
    common(p_ev)
    return ap


def _params(a: argparse.Namespace) -> IDWParams:
    return IDWParams(
        power=a.power, k=a.k, max_distance_km=a.max_km, distance_unc_ppm_per_km=a.dist_unc
    )


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    a = build_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if a.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    _load_env(a.env_file or [Path(".env")])

    params = _params(a)
    if a.cmd == "evaluate":
        return _evaluate(a, params)

    results = product.run(
        a.start,
        a.end,
        source=a.source,
        res_deg=a.res,
        params=params,
        cv=not a.no_eval,
        block_deg=a.block_deg,
        dry_run=a.dry_run,
        min_cells=a.min_cells,
    )
    missing = 0
    for r in results:
        if r.status == "no_data":
            missing += 1
            print(f"{r.label}: không có dữ liệu trong lưới tháng, bỏ qua")
            continue
        if r.status == "too_sparse":
            missing += 1
            print(f"{r.label}: chỉ {r.n_observed_cells} ô quan trắc (< {a.min_cells}), bỏ qua")
            continue
        line = (
            f"{r.label}: {r.status}, {r.n_observed_cells} ô quan trắc → "
            f"{r.n_predicted_cells} ô dự đoán, {r.object_key}"
        )
        if r.cv is not None:
            line += f" | CV RMSE={r.cv.rmse:.3f} ppm (mốc trung bình {r.cv.rmse_mean_baseline:.3f})"
        print(line)
    return 1 if missing else 0


def _evaluate(a: argparse.Namespace, params: IDWParams) -> int:
    from co2.ml.evaluate import cross_validate_months
    from co2.storage import paths, zarr_io

    grid_path = paths.grid_xco2_monthly_zarr(a.res, a.source)
    ds = zarr_io.open_grid(grid_path)
    months, labels = [], []
    try:
        for y, m in product.months_between(a.start, a.end):
            t = f"{y:04d}-{m:02d}-01"
            if t not in ds.indexes["time"].strftime("%Y-%m-%d"):
                continue
            sel = ds[["xco2_mean", "xco2_unc_mean", "n_obs"]].sel(time=t).load()
            lat, lon, val, unc = product.observed_cells(sel)
            if len(val) >= 2:
                months.append((lat, lon, val, unc))
                labels.append(f"{y:04d}-{m:02d}")
    finally:
        ds.close()
    if not months:
        print("không có tháng nào đủ dữ liệu để đánh giá", file=sys.stderr)
        return 1
    pooled, per_month = cross_validate_months(months, params=params, block_deg=a.block_deg)
    print(
        json.dumps(
            {
                "source": a.source,
                "params": params.as_dict(),
                "block_deg": a.block_deg,
                "pooled": pooled.as_dict(),
                "months": {m: r.as_dict() for m, r in zip(labels, per_month, strict=True)},
            },
            indent=2,
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
