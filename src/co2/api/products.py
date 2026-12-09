"""Sản phẩm bản đồ của M5 (``products``): danh mục + nội dung COG dạng cột cho giao diện.

- ``GET /products``                danh mục (lọc loại, mô hình, khoảng ngày; phân trang);
- ``GET /products/{id}``           một sản phẩm;
- ``GET /products/{id}/map``       lưới nội suy của sản phẩm XCO2 (kèm độ bất định nếu có sản phẩm
  đi cặp cùng thời điểm, mô hình, phiên bản), **mọi ô có giá trị** dạng cột như ``/grid/{kind}/{time}``.

Khác ``/grid/*`` (lưới thưa của M4, chỉ ô có quan trắc), đây là bản đồ **liên tục** sau nội suy; ô
ngoài bán kính nội suy là NaN nên không có trong phản hồi. Phản hồi ``/map`` dùng cùng quy ước hình
học với ``GridSlice`` (``lat_min``/``lon_min`` là cạnh nam/tây của ô (0, 0), ``i`` từ nam, ``j`` từ
tây) để giao diện dùng chung lớp vẽ.

COG nhỏ (AOI 200×180) nên đọc cả tệp mỗi lần; phục vụ tile cho tệp lớn sẽ qua TiTiler (chưa làm).
"""

from __future__ import annotations

import logging
import math
from datetime import date
from typing import Annotated, Any

import numpy as np
from fastapi import APIRouter, HTTPException, Query
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel
from sqlalchemy import func, select

from co2.api.auth import SessionDep
from co2.storage import cog_io
from co2.storage.models import Product

log = logging.getLogger(__name__)

router = APIRouter(prefix="/products", tags=["products"])

# Loại sản phẩm giá trị → loại độ bất định đi cặp
UNC_OF: dict[str, str] = {"xco2_monthly": "xco2_unc_monthly", "xco2_daily": "xco2_unc_daily"}


class ProductItem(BaseModel):
    id: int
    product_type: str
    time: date
    resolution_deg: float | None
    model_name: str
    model_version: str
    object_key: str
    source: str | None  # từ stats.source (nguồn của lưới đầu vào)
    stats: dict[str, Any] | None
    publish_status: str


class ProductPage(BaseModel):
    total: int
    items: list[ProductItem]


class ProductMap(BaseModel):
    product: ProductItem
    unc_product_id: int | None
    lat_min: float
    lon_min: float
    res: float
    n_lat: int
    n_lon: int
    vars: list[str]
    n_cells: int
    # Cột song song cùng độ dài n_cells: i, j, rồi xco2 (và xco2_unc nếu có)
    cells: dict[str, list[float | int | None]]


def _item(p: Product) -> ProductItem:
    stats = p.stats if isinstance(p.stats, dict) else None
    return ProductItem(
        id=p.id,
        product_type=p.product_type,
        time=p.time,
        resolution_deg=p.resolution_deg,
        model_name=p.model_name,
        model_version=p.model_version,
        object_key=p.object_key,
        source=(stats or {}).get("source"),
        stats=stats,
        publish_status=p.publish_status,
    )


@router.get("", response_model=ProductPage, summary="Danh mục sản phẩm bản đồ")
async def list_products(
    session: SessionDep,
    product_type: str | None = None,
    model_name: str | None = None,
    source: str | None = None,
    start: date | None = None,
    end: date | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ProductPage:
    if start and end and end < start:
        raise HTTPException(422, "end trước start")
    conds = []
    if product_type:
        conds.append(Product.product_type == product_type)
    if model_name:
        conds.append(Product.model_name == model_name)
    if source:
        conds.append(Product.stats["source"].astext == source)
    if start:
        conds.append(Product.time >= start)
    if end:
        conds.append(Product.time <= end)
    total = (
        await session.execute(select(func.count()).select_from(Product).where(*conds))
    ).scalar_one()
    rows = (
        await session.execute(
            select(Product)
            .where(*conds)
            .order_by(Product.time, Product.id)  # tăng dần: giao diện cần danh sách mốc theo thứ tự
            .limit(limit)
            .offset(offset)
        )
    ).scalars()
    return ProductPage(total=total, items=[_item(p) for p in rows])


async def _get(session, product_id: int) -> Product:
    p = await session.get(Product, product_id)
    if p is None:
        raise HTTPException(404, f"Không có sản phẩm {product_id}")
    return p


@router.get("/{product_id}", response_model=ProductItem, summary="Một sản phẩm")
async def get_product(product_id: int, session: SessionDep) -> ProductItem:
    return _item(await _get(session, product_id))


async def _read(object_key: str):
    """Đọc COG; không có → 404, kho không truy cập được → 503 (không lộ chi tiết kết nối)."""
    try:
        return await run_in_threadpool(cog_io.read_cog, object_key)
    except FileNotFoundError:
        raise HTTPException(404, f"Chưa có COG trong kho: {object_key}") from None
    except Exception:
        log.warning("products: không đọc được COG %s", object_key, exc_info=True)
        raise HTTPException(
            503, "Không đọc được kho sản phẩm (object storage không truy cập được)"
        ) from None


def _column(values: np.ndarray) -> list[float | None]:
    rounded = np.round(values.astype("float64"), 4)
    return [None if math.isnan(v) else v for v in rounded.tolist()]


@router.get("/{product_id}/map", response_model=ProductMap, summary="Lưới nội suy (và độ bất định)")
async def product_map(product_id: int, session: SessionDep) -> ProductMap:
    p = await _get(session, product_id)
    unc_type = UNC_OF.get(p.product_type)
    if unc_type is None:
        raise HTTPException(
            422, f"Chỉ xem được bản đồ giá trị ({', '.join(UNC_OF)}), không phải {p.product_type!r}"
        )

    sibling = (
        await session.execute(
            select(Product).where(
                Product.product_type == unc_type,
                Product.time == p.time,
                Product.model_name == p.model_name,
                Product.model_version == p.model_version,
            )
        )
    ).scalar_one_or_none()

    mean = await _read(p.object_key)
    unc = await _read(sibling.object_key) if sibling is not None else None
    if unc is not None and unc.shape != mean.shape:
        raise HTTPException(500, "Bản đồ giá trị và độ bất định khác kích thước")

    lat, lon = mean["lat"].values, mean["lon"].values
    if len(lat) < 2 or len(lon) < 2:
        raise HTTPException(500, "COG quá nhỏ để dựng lưới")
    res = round(float(lat[1] - lat[0]), 9)
    ii, jj = np.nonzero(np.isfinite(mean.values))
    cells: dict[str, list[float | int | None]] = {
        "i": ii.tolist(),
        "j": jj.tolist(),
        "xco2": _column(mean.values[ii, jj]),
    }
    names = ["xco2"]
    if unc is not None:
        cells["xco2_unc"] = _column(unc.values[ii, jj])
        names.append("xco2_unc")
    return ProductMap(
        product=_item(p),
        unc_product_id=sibling.id if sibling is not None else None,
        lat_min=round(float(lat[0]) - res / 2, 6),
        lon_min=round(float(lon[0]) - res / 2, 6),
        res=res,
        n_lat=len(lat),
        n_lon=len(lon),
        vars=names,
        n_cells=len(ii),
        cells=cells,
    )
