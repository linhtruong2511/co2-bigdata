"""Đọc tệp danh mục trạm (CSV) thành bảng chuẩn để nạp vào bảng Postgres ``stations``.

Hàm thuần. Lưu ý về nguồn: cột ``stationId`` bị Excel làm hỏng (``2.85E+28``) nên **bỏ**, khóa là
``stationCode``; cột kinh độ viết sai chính tả là ``longtitude`` (cũng nhận ``longitude``).
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from co2 import domain

CATALOG_COLUMNS = [
    "station_code",
    "name",
    "province",
    "station_type",
    "address",
    "latitude",
    "longitude",
    "coord_status",
    "active",
    "status_raw",
]
# status = 0: đang hoạt động; 4: ngừng (khớp ngày dữ liệu cuối của các tệp số đo).
ACTIVE_STATUS = "0"


def _text(s: pd.Series) -> pd.Series:
    """Chuỗi đã strip; rỗng → None."""
    out = s.astype(str).str.strip()
    return out.where(out != "", None)


def parse_catalog(
    path: str | Path, aoi: tuple[float, float, float, float] = domain.AOI
) -> pd.DataFrame:
    """Danh mục trạm, một dòng mỗi ``station_code`` (trùng thì giữ dòng cuối).

    ``coord_status``: ``ok`` (trong AOI), ``missing`` (thiếu vĩ/kinh độ hoặc không phải số),
    ``out_of_bounds`` (ngoài AOI). Tọa độ không ``ok`` được đặt NaN. Tên trống lấy mã trạm;
    dòng không có mã bị bỏ.
    """
    p = Path(path)
    c = pd.read_csv(p, encoding="utf-8-sig", dtype=str, keep_default_na=False)
    c.columns = [str(x).strip() for x in c.columns]
    for need in ("stationCode", "stationName"):
        if need not in c.columns:
            raise ValueError(f"{p.name}: thiếu cột bắt buộc {need}")
    lon_col = "longitude" if "longitude" in c.columns else "longtitude"
    for need in ("latitude", lon_col):
        if need not in c.columns:
            raise ValueError(f"{p.name}: thiếu cột tọa độ {need}")

    west, south, east, north = aoi
    lat = pd.to_numeric(c["latitude"].str.strip(), errors="coerce")
    lon = pd.to_numeric(c[lon_col].str.strip(), errors="coerce")
    missing = lat.isna() | lon.isna()
    inside = lat.between(south, north) & lon.between(west, east)
    status = (
        pd.Series("ok", index=c.index).where(inside, "out_of_bounds").where(~missing, "missing")
    )

    code = _text(c["stationCode"])
    name = _text(c["stationName"])
    name = name.where(name.notna(), code)
    status_raw = _text(c["status"]) if "status" in c.columns else pd.Series(None, index=c.index)
    out = pd.DataFrame(
        {
            "station_code": code,
            "name": name,
            "province": name.str.split(":", n=1).str[0].str.strip().where(name.str.contains(":")),
            "station_type": name.str.extract(r"\((KK|LCS)\)\s*$")[0],
            "address": _text(c["address"]) if "address" in c.columns else None,
            "latitude": lat.where(status == "ok"),
            "longitude": lon.where(status == "ok"),
            "coord_status": status,
            "active": status_raw == ACTIVE_STATUS,
            "status_raw": status_raw,
        }
    )
    out = out[out["station_code"].notna()]
    out = out.drop_duplicates("station_code", keep="last").reset_index(drop=True)
    return out[CATALOG_COLUMNS]
