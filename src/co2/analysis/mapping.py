"""
Bước 5: Nội suy không gian bản đồ CO2 mặt đất (IDW / Kriging) theo kỳ.

Lớp đầu vào (chọn tuỳ ý):
  - CO2 tại trạm  : kết quả tác vụ "CO → CO2"   (CO2_tram_theo_ky.csv)
  - CO2 từ XCO2   : kết quả tác vụ "XCO2 → CO2" (CO2_tu_XCO2.csv)
  - CO2 đo bằng máy cầm tay (điểm thực địa) theo kỳ đo
Cách đưa lớp XCO2 vào (xco2_mode – đồng bộ thực nghiệm E3/B2 của báo cáo):
  raw       – giá trị CO2 từ XCO2 như hiện có
  anom      – hiệu chỉnh mức nền: v − mean(lớp XCO2) + mean(CO2 trạm cùng kỳ)   (công thức 6)
  anom_far  – như anom nhưng chỉ dùng ô XCO2 cách trạm > 20 km (vùng thưa trạm)
Kiểm định giữ riêng từng trạm (LOSO) cho biết lớp XCO2 có giúp giảm sai số tại trạm hay không.
"""

import json
import os
from typing import Any

import numpy as np
import pandas as pd

from .datasources import load_ground_mobile
from .jobs import job_path, read_job
from .regions import Region, load_region
from .util import haversine_km, period_label


def _read_job_csv(job_id: str, name: str) -> pd.DataFrame:
    p = os.path.join(job_path(job_id), name)
    if not os.path.exists(p):
        raise FileNotFoundError(f"Tác vụ {job_id} không có file {name}")
    return pd.read_csv(p, encoding="utf-8-sig")


def _job_period(job_id: str) -> str | None:
    """Kiểu kỳ (month/quarter/year/all) mà tác vụ nguồn đã dùng, đọc từ `job.json` của nó."""
    return ((read_job(job_id) or {}).get("result") or {}).get("period")


def idw_grid(lons, lats, vals, wts, xs, ys, power=2.0) -> np.ndarray:
    out = np.empty((len(ys), len(xs)))
    for i, yy in enumerate(ys):
        d = np.sqrt((xs[:, None] - lons[None, :]) ** 2 + (yy - lats[None, :]) ** 2)
        d[d == 0] = 1e-10
        w = wts[None, :] / d**power
        out[i] = (w * vals[None, :]).sum(1) / w.sum(1)
    return out


def idw_point(lon, lat, lons, lats, vals, wts, power=2.0) -> float:
    lons, lats = np.asarray(lons, dtype=float), np.asarray(lats, dtype=float)
    vals, wts = np.asarray(vals, dtype=float), np.asarray(wts, dtype=float)
    d = np.sqrt((lons - lon) ** 2 + (lats - lat) ** 2)
    d[d == 0] = 1e-10
    w = wts / d**power
    return float((w * vals).sum() / w.sum())


def kriging_grid(
    lons, lats, vals, xs, ys_desc, model="exponential"
) -> tuple[np.ndarray, np.ndarray]:
    from pykrige.ok import OrdinaryKriging

    ok = OrdinaryKriging(
        lons,
        lats,
        vals,
        variogram_model=model,
        verbose=False,
        enable_plotting=False,
        coordinates_type="geographic",
    )
    z, ss = ok.execute("grid", xs, ys_desc[::-1])
    return np.array(z)[::-1, :], np.sqrt(np.maximum(np.array(ss), 0))[::-1, :]


def export_geotiff(path: str, grid: np.ndarray, x0: float, y1: float, res: float) -> None:
    import rasterio
    from rasterio.transform import from_origin

    from co2.storage.cog_io import use_bundled_geo_data

    use_bundled_geo_data()  # Windows: PROJ_LIB của PostgreSQL/PostGIS làm rasterio không ghi được CRS

    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        height=grid.shape[0],
        width=grid.shape[1],
        count=1,
        dtype="float32",
        crs="EPSG:4326",
        transform=from_origin(x0, y1, res, res),
        nodata=np.nan,
        compress="lzw",
        predictor=3,
        tiled=True,
    ) as dst:
        dst.write(grid.astype("float32"), 1)


def export_png(
    path: str,
    grid: np.ndarray,
    extent,
    region: Region | None,
    title: str,
    pts: pd.DataFrame | None = None,
    label: str = "CO2 (ppm)",
    cmap: str = "YlOrRd",
) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(8, 8))
    if np.isfinite(grid).any():
        vmin, vmax = np.nanpercentile(grid, [2, 98])
    else:
        vmin, vmax = 0, 1
    im = ax.imshow(grid, extent=extent, cmap=cmap, vmin=vmin, vmax=vmax, origin="upper")
    if region is not None:
        for ext, holes in region.polygons:
            ax.plot(ext[:, 0], ext[:, 1], color="black", lw=0.6)
            for h in holes:
                ax.plot(h[:, 0], h[:, 1], color="black", lw=0.4)
    if pts is not None and len(pts):
        mk = {"tram": ("^", "#1f2937"), "xco2": ("s", "#2563eb"), "thuc_dia": ("o", "#059669")}
        for src, g in pts.groupby("src"):
            m, c = mk.get(src, ("o", "k"))
            ax.scatter(
                g["lon"],
                g["lat"],
                s=10 if src == "xco2" else 18,
                marker=m,
                facecolor="none",
                edgecolor=c,
                lw=0.7,
                label={"tram": "Trạm", "xco2": "Ô XCO2", "thuc_dia": "Đo thực địa"}[src],
            )
        ax.legend(loc="lower right", fontsize=8, frameon=True)
    ax.set_xlim(extent[0], extent[1])
    ax.set_ylim(extent[2], extent[3])
    ax.set_title(title, fontsize=10)
    ax.set_xlabel("Kinh độ")
    ax.set_ylabel("Vĩ độ")
    cb = plt.colorbar(im, ax=ax, fraction=0.04)
    cb.set_label(label)
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def _xco2_layer(st: pd.DataFrame, xq: pd.DataFrame, how: str, weight: float):
    if len(xq) == 0 or how == "none":
        return np.array([]), np.array([]), np.array([]), np.array([])
    lon, lat = xq["lon"].values.astype(float), xq["lat"].values.astype(float)
    v = xq["co2_from_xco2"].values.astype(float)
    w = np.full(len(v), float(weight))
    if how.startswith("anom") and len(st):
        v = v - v.mean() + st["val"].mean()
    if how == "anom_far" and len(st):
        dmin = np.array(
            [
                haversine_km(la, lo, st["lat"].values, st["lon"].values).min()
                for la, lo in zip(lat, lon)
            ]
        )
        keep = dmin > 20
        lon, lat, v, w = lon[keep], lat[keep], v[keep], w[keep]
    return lon, lat, v, w


def run_map(ctx, params: dict[str, Any]) -> dict[str, Any]:
    region = load_region(params.get("region"))
    st_job, x_job = params.get("station_job"), params.get("xco2_job")
    use_ground = bool(params.get("include_ground", False))
    if not (st_job or x_job or use_ground):
        raise ValueError("Cần ít nhất một lớp đầu vào (trạm, XCO2 hoặc đo thực địa)")
    st = pd.DataFrame(
        {
            "ky": pd.Series(dtype=str),
            "lon": pd.Series(dtype=float),
            "lat": pd.Series(dtype=float),
            "val": pd.Series(dtype=float),
            "id": pd.Series(dtype=str),
        }
    )
    xl = pd.DataFrame(
        {
            "ky": pd.Series(dtype=str),
            "lon": pd.Series(dtype=float),
            "lat": pd.Series(dtype=float),
            "co2_from_xco2": pd.Series(dtype=float),
        }
    )
    period = None
    if st_job:
        s = _read_job_csv(st_job, "CO2_tram_theo_ky.csv")
        st = pd.DataFrame(
            {
                "ky": s["ky"].astype(str),
                "lon": s["lon"],
                "lat": s["lat"],
                "val": s["CO2_tb"],
                "id": s["stationCode"],
            }
        )
        period = _job_period(st_job)
    if x_job:
        xl = _read_job_csv(x_job, "CO2_tu_XCO2.csv")
        xl["ky"] = xl["ky"].astype(str)
        p2 = _job_period(x_job)
        if period and p2 and p2 != period:
            raise ValueError(
                f"Hai lớp dùng kỳ khác nhau ({period} và {p2}) – hãy chạy lại với cùng kiểu kỳ"
            )
        period = period or p2
    period = period or params.get("period", "quarter")
    gr = pd.DataFrame(
        {
            "ky": pd.Series(dtype=str),
            "lon": pd.Series(dtype=float),
            "lat": pd.Series(dtype=float),
            "val": pd.Series(dtype=float),
        }
    )
    if use_ground:
        gm = load_ground_mobile()
        gm = gm.dropna(subset=["lon", "lat"])
        gr = pd.DataFrame(
            {
                "ky": period_label(gm["datetime"], period),
                "lon": gm["lon"],
                "lat": gm["lat"],
                "val": gm["co2"],
            }
        )
    if region is not None:
        st = st[region.contains(st["lon"].values, st["lat"].values)]
        xl = xl[region.contains(xl["lon"].values, xl["lat"].values)]
        gr = gr[region.contains(gr["lon"].values, gr["lat"].values)]
    periods = sorted(set(st["ky"]) | set(xl["ky"]) | set(gr["ky"]))
    if params.get("periods"):
        periods = [p for p in periods if p in params["periods"]]
    if not periods:
        raise ValueError("Không có dữ liệu nào trong vùng/kỳ đã chọn")
    res = float(params.get("grid_deg", 0.01))
    allpts = pd.concat([st[["lon", "lat"]], xl[["lon", "lat"]], gr[["lon", "lat"]]])
    if region is not None:
        x0, y0, x1, y1 = region.bbox
    else:
        x0, y0, x1, y1 = (
            allpts["lon"].min() - 0.05,
            allpts["lat"].min() - 0.05,
            allpts["lon"].max() + 0.05,
            allpts["lat"].max() + 0.05,
        )
    W, H = int(np.ceil((x1 - x0) / res)), int(np.ceil((y1 - y0) / res))
    if W * H > 6_000_000:
        raise ValueError(f"Lưới {W}×{H} quá lớn – tăng kích thước ô (grid_deg)")
    xs = x0 + res * (np.arange(W) + 0.5)
    ys = y1 - res * (np.arange(H) + 0.5)
    XX, YY = np.meshgrid(xs, ys)
    inside = (
        region.contains(XX.ravel(), YY.ravel()).reshape(H, W)
        if region is not None
        else np.ones((H, W), bool)
    )
    methods = (
        ["idw", "kriging"]
        if params.get("method", "idw") == "both"
        else [params.get("method", "idw")]
    )
    how = params.get("xco2_mode", "anom") if x_job else "none"
    weight = float(params.get("xco2_weight", 1.0))
    power = float(params.get("idw_power", 2.0))
    stats, loso_rows = [], []
    for k, q in enumerate(periods):
        ctx.progress(5 + 85 * k / len(periods), f"Nội suy kỳ {q}")
        sq = st[st["ky"] == q]
        xq = xl[xl["ky"] == q]
        gq = gr[gr["ky"] == q]
        base = pd.concat([sq[["lon", "lat", "val"]], gq[["lon", "lat", "val"]]], ignore_index=True)
        lx, ly, lv, lw = _xco2_layer(base if len(base) else sq, xq, how, weight)
        lons = np.r_[base["lon"].values.astype(float), lx]
        lats = np.r_[base["lat"].values.astype(float), ly]
        vals = np.r_[base["val"].values.astype(float), lv]
        wts = np.r_[np.ones(len(base)), lw]
        ok = np.isfinite(lons) & np.isfinite(lats) & np.isfinite(vals)
        lons, lats, vals, wts = lons[ok], lats[ok], vals[ok], wts[ok]
        label = (
            f"Trạm({len(sq)})"
            + (f" + XCO2({len(lx)}, {how})" if len(lx) else "")
            + (f" + thực địa({len(gq)})" if len(gq) else "")
        )
        ctx.log(f"{q}: {len(vals)} điểm – {label}")
        if len(vals) < 3:
            ctx.log(f"{q}: < 3 điểm → bỏ qua")
            continue
        pts = pd.concat(
            [
                pd.DataFrame({"lon": sq["lon"], "lat": sq["lat"], "src": "tram"}),
                pd.DataFrame({"lon": lx, "lat": ly, "src": "xco2"}),
                pd.DataFrame({"lon": gq["lon"], "lat": gq["lat"], "src": "thuc_dia"}),
            ]
        )
        for mth in methods:
            sd = None
            if mth == "idw":
                grid = idw_grid(lons, lats, vals, wts, xs, ys, power)
            else:
                if len(vals) < 4 or np.nanstd(vals) < 1e-6:
                    ctx.log(f"{q}: không đủ điểm/biến thiên cho Kriging → bỏ qua")
                    continue
                if len(vals) > 2000:
                    ctx.log(f"{q}: {len(vals)} điểm – Kriging chậm, nên gộp lưới XCO2 lớn hơn")
                try:
                    grid, sd = kriging_grid(lons, lats, vals, xs, ys)
                except Exception as e:  # noqa: BLE001 – pykrige ném nhiều loại lỗi số học; bỏ qua kỳ đó và ghi log
                    ctx.log(f"{q}: Kriging lỗi ({e}) → bỏ qua")
                    continue
            grid = np.where(inside, grid, np.nan)
            tag = f"CO2_{q}_{mth}"
            export_geotiff(ctx.out(tag + ".tif"), grid, x0, y1, res)
            ctx.add_file(
                tag + ".tif", f"Bản đồ CO2 {q} ({mth.upper()}) – GeoTIFF EPSG:4326", "raster"
            )
            export_png(
                ctx.out(tag + ".png"),
                grid,
                [x0, x0 + W * res, y1 - H * res, y1],
                region,
                f"CO2 mặt đất – {q} ({mth.upper()})\n{label}",
                pts,
            )
            ctx.add_file(tag + ".png", f"Bản đồ CO2 {q} ({mth.upper()}) – ảnh xem nhanh", "image")
            if sd is not None:
                sd = np.where(inside, sd, np.nan)
                export_geotiff(ctx.out(tag + "_SD.tif"), sd, x0, y1, res)
                ctx.add_file(tag + "_SD.tif", f"Độ lệch chuẩn Kriging {q}", "raster")
            v = grid[np.isfinite(grid)]
            stats.append(
                {
                    "Kỳ": q,
                    "Phương pháp": mth,
                    "Số điểm": len(vals),
                    "Thành phần": label,
                    "CO2 TB": round(float(v.mean()), 1),
                    "CO2 min": round(float(v.min()), 1),
                    "CO2 max": round(float(v.max()), 1),
                    "Độ lệch chuẩn": round(float(v.std()), 1),
                    "file": tag + ".tif",
                    "png": tag + ".png",
                }
            )
        if params.get("loso", True) and len(sq) >= 3:
            sqr = sq.reset_index(drop=True)
            for i, r in sqr.iterrows():
                o = sqr.drop(i)
                ob = pd.concat(
                    [o[["lon", "lat", "val"]], gq[["lon", "lat", "val"]]], ignore_index=True
                )
                rec = {
                    "Kỳ": q,
                    "Trạm": r["id"],
                    "CO2 trạm": round(float(r["val"]), 2),
                    "Khoảng cách tới trạm gần nhất (km)": round(
                        float(
                            haversine_km(r["lat"], r["lon"], o["lat"].values, o["lon"].values).min()
                        ),
                        1,
                    ),
                }
                rec["Chỉ trạm"] = idw_point(
                    r["lon"],
                    r["lat"],
                    ob["lon"].values,
                    ob["lat"].values,
                    ob["val"].values,
                    np.ones(len(ob)),
                    power,
                )
                if len(xq):
                    for hw in ("raw", "anom", "anom_far"):
                        a, b_, c, w = _xco2_layer(ob, xq, hw, weight)
                        rec[f"Trạm + XCO2 ({hw})"] = idw_point(
                            r["lon"],
                            r["lat"],
                            np.r_[ob["lon"].values, a],
                            np.r_[ob["lat"].values, b_],
                            np.r_[ob["val"].values, c],
                            np.r_[np.ones(len(ob)), w],
                            power,
                        )
                loso_rows.append(rec)
    if not stats:
        raise RuntimeError(
            "Không tạo được bản đồ nào: mỗi kỳ cần ít nhất 3 điểm dữ liệu trong vùng (xem nhật ký)"
        )
    S = pd.DataFrame(stats)
    S.to_csv(ctx.out("thong_ke_ban_do.csv"), index=False, encoding="utf-8-sig")
    ctx.add_file("thong_ke_ban_do.csv", "Thống kê giá trị bản đồ theo kỳ")
    loso = None
    if loso_rows:
        L = pd.DataFrame(loso_rows)
        L.to_csv(ctx.out("kiem_dinh_LOSO_chi_tiet.csv"), index=False, encoding="utf-8-sig")
        ctx.add_file("kiem_dinh_LOSO_chi_tiet.csv", "Kiểm định giữ riêng từng trạm – chi tiết")
        cols = [c for c in L.columns if c == "Chỉ trạm" or c.startswith("Trạm + XCO2")]
        far = L["Khoảng cách tới trạm gần nhất (km)"] > 20
        rows = []
        for c in cols:
            e = L[c] - L["CO2 trạm"]
            ef = e[far]
            rows.append(
                {
                    "Cấu hình": c,
                    "RMSE tất cả (ppm)": round(float(np.sqrt(np.mean(e**2))), 1),
                    "MAE tất cả (ppm)": round(float(np.mean(np.abs(e))), 1),
                    "RMSE vùng thưa trạm >20 km": round(float(np.sqrt(np.mean(ef**2))), 1)
                    if len(ef)
                    else None,
                    "Số lượt trạm-kỳ": len(e),
                }
            )
        base_rmse = rows[0]["RMSE tất cả (ppm)"]
        for r in rows:
            r["Thay đổi so với chỉ trạm (%)"] = (
                round((r["RMSE tất cả (ppm)"] / base_rmse - 1) * 100, 1) if base_rmse else None
            )
        loso = rows
        pd.DataFrame(rows).to_csv(ctx.out("kiem_dinh_LOSO.csv"), index=False, encoding="utf-8-sig")
        ctx.add_file("kiem_dinh_LOSO.csv", "Kiểm định giữ riêng từng trạm (LOSO) – tổng hợp")
    if region is not None:
        with open(ctx.out("vung.geojson"), "w", encoding="utf-8") as f:
            json.dump(region.to_geojson(), f)
        ctx.add_file("vung.geojson", "Ranh giới vùng")
    return {
        "maps": json.loads(S.to_json(orient="records")),
        "loso": loso,
        "grid_deg": res,
        "bbox": [x0, y0, x1, y1],
        "xco2_mode": how,
        "periods": periods,
    }
