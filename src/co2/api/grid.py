"""Endpoint lưới ngày/tháng (U-3): đọc đầu ra M4 (``processed/grid/xco2_{daily,monthly}_*.zarr``).

- ``GET /grid/times?kind=``              các ngày/tháng có dữ liệu;
- ``GET /grid/{kind}/point?lat&lon``     chuỗi thời gian tại một ô;
- ``GET /grid/{kind}/{time}?vars=``      một lát cắt, **chỉ các ô có quan trắc** (dạng cột).

Mọi endpoint nhận ``source=oco2|gosat2|acos|oco3`` (mặc định ``oco2``): mỗi nguồn sounding có store Zarr riêng.

Lưới sau M4 rất thưa (quỹ đạo, mây; tháng 9/2026 chỉ ~3% ô có dữ liệu), nên lát cắt trả danh sách ô
có ``n_obs > 0`` thay vì mảng đầy 200×180 phần tử ``null``. Ô trống = không có quan trắc, **không**
được nội suy (bản đồ liên tục là việc của M5).

Quy ước hình học: ``lat``/``lon`` trong Zarr là **tâm ô**, ``lat`` tăng từ nam lên bắc. Phản hồi trả
``lat_min``/``lon_min`` là **cạnh nam/tây của ô (0, 0)**; ô ``(i, j)`` phủ
``[lat_min + i·res, lat_min + (i+1)·res) × [lon_min + j·res, lon_min + (j+1)·res)``.

Endpoint là ``def`` (không ``async``): xarray/zarr/s3fs là thư viện đồng bộ nên FastAPI chạy chúng
trong threadpool thay vì chặn event loop.
"""

from __future__ import annotations

import logging
import math
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Annotated, Literal

import numpy as np
import xarray as xr
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from co2 import domain
from co2.api.deps import get_grid
from co2.storage import paths, zarr_io
from co2.storage.config import ConfigError
from co2.storage.s3 import get_filesystem

log = logging.getLogger(__name__)

Kind = Literal["daily", "monthly"]
# Phải khớp `domain.SOUNDING_SOURCES` (Literal cần giá trị tĩnh để OpenAPI liệt kê enum; test kiểm khớp)
Source = Literal["oco2", "gosat2", "acos", "oco3"]
KINDS: tuple[str, ...] = ("daily", "monthly")
# Biến dùng để biết thời điểm nào có chunk (mọi thời điểm có dữ liệu đều có chunk của n_obs).
COUNT_VAR = "n_obs"
# Một truy vấn chuỗi tại ô đọc mỗi thời điểm một chunk; chặn để không quét cả kho.
MAX_POINT_STEPS = 366


class GridError(RuntimeError):
    """Không đọc được kho lưới (object storage không truy cập được, thiếu cấu hình...).
    Thông báo không chứa khóa/chi tiết kết nối (API trả 503)."""


@dataclass(frozen=True)
class GridInfo:
    """Hình học và nguồn gốc của một store."""

    lat_min: float  # cạnh nam của ô (0, 0)
    lon_min: float  # cạnh tây của ô (0, 0)
    res: float
    n_lat: int
    n_lon: int
    source: str | None
    product_version: str | None
    variables: tuple[str, ...]

    @property
    def lat_max(self) -> float:
        return self.lat_min + self.n_lat * self.res

    @property
    def lon_max(self) -> float:
        return self.lon_min + self.n_lon * self.res

    def cell_of(self, lat: float, lon: float) -> tuple[int, int] | None:
        """Ô chứa ``(lat, lon)``; biên bắc/đông thuộc ô cuối (như ``gridding.cell_index``).
        Ngoài lưới → ``None``."""
        if not (self.lat_min <= lat <= self.lat_max and self.lon_min <= lon <= self.lon_max):
            return None
        i = min(math.floor((lat - self.lat_min) / self.res + 1e-9), self.n_lat - 1)
        j = min(math.floor((lon - self.lon_min) / self.res + 1e-9), self.n_lon - 1)
        return i, j

    def center_of(self, i: int, j: int) -> tuple[float, float]:
        return (
            round(self.lat_min + (i + 0.5) * self.res, 6),
            round(self.lon_min + (j + 0.5) * self.res, 6),
        )


@dataclass
class _Opened:
    ds: xr.Dataset
    info: GridInfo


class GridStore:
    """Điểm đọc lưới của API: giữ Dataset đã mở (một lần mỗi loại) + danh sách thời điểm có cache.

    Không kết nối gì khi khởi tạo (S3 tắt không làm API không khởi động được). ``root=None`` → đọc S3
    (cấu hình từ môi trường); ``root`` → đọc thư mục cục bộ cùng bố cục ``processed/grid/...`` (cho
    test). Metadata store cố định sau khi tạo nên giữ Dataset đã mở là an toàn; chunk mới do M4 ghi
    sau đó vẫn đọc được. Danh sách thời điểm làm mới sau ``ttl_s`` giây.
    """

    def __init__(
        self,
        root: str | Path | None = None,
        *,
        res_deg: float = domain.GRID_RES_DEG,
        ttl_s: float = 60.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._root = None if root is None else Path(root).resolve().as_posix().rstrip("/")
        self._res_deg = res_deg
        self._ttl = ttl_s
        self._clock = clock
        self._lock = threading.Lock()
        # khóa (nguồn, loại): mỗi nguồn vệ tinh có store Zarr riêng
        self._opened: dict[tuple[str, str], _Opened] = {}
        self._times: dict[tuple[str, str], tuple[float, tuple[date, ...]]] = {}

    @classmethod
    def from_env(cls) -> GridStore:
        return cls()

    def close(self) -> None:
        with self._lock:
            for o in self._opened.values():
                o.ds.close()
            self._opened.clear()
            self._times.clear()

    # -- vị trí
    def _path(self, kind: str, source: str = domain.OCO2_SOURCE) -> str:
        if kind == "daily":
            return paths.grid_xco2_zarr(self._res_deg, source=source)
        if kind == "monthly":
            return paths.grid_xco2_monthly_zarr(self._res_deg, source=source)
        raise ValueError(f"kind phải là daily hoặc monthly, nhận {kind!r}")

    def _location(self, kind: str, source: str = domain.OCO2_SOURCE) -> str:
        path = self._path(kind, source)
        return path if self._root is None else f"{self._root}/{path}"

    def _fs(self):
        if self._root is None:
            return get_filesystem()
        import fsspec

        return fsspec.filesystem("file")

    @contextmanager
    def _io(self) -> Iterator[None]:
        """Lỗi đọc object storage → :class:`GridError` (không lộ chi tiết kết nối)."""
        try:
            yield
        except GridError:
            raise
        except ConfigError as exc:
            raise GridError(f"Thiếu cấu hình object storage: {exc}") from exc
        except Exception as exc:  # s3fs/botocore/zarr ném nhiều loại lỗi khác nhau
            log.warning("grid: không đọc được object storage", exc_info=True)
            raise GridError("Không đọc được kho lưới (object storage không truy cập được)") from exc

    def exists(self, kind: str, source: str = domain.OCO2_SOURCE) -> bool:
        with self._io():
            fs = self._fs()
            fs.invalidate_cache()  # tránh đọc danh sách thư mục cũ do s3fs cache
            loc = self._location(kind, source)
            return any(fs.exists(f"{loc}/{marker}") for marker in ("zarr.json", ".zgroup"))

    # -- mở store
    def _open(self, kind: str, source: str = domain.OCO2_SOURCE) -> _Opened | None:
        """Dataset đã mở; ``None`` nếu store chưa tồn tại (M4 chưa chạy)."""
        key = (source, kind)
        with self._lock:
            cached = self._opened.get(key)
        if cached is not None:
            return cached
        if not self.exists(kind, source):
            return None
        with self._io():
            loc = self._location(kind, source)
            if self._root is None:
                ds = zarr_io.open_grid(self._path(kind, source))
            else:
                ds = xr.open_zarr(loc, consolidated=False)
            time_chunks = ds[COUNT_VAR].chunks[0] if COUNT_VAR in ds else (1,)
            opened = _Opened(ds, _info_of(ds))
        if any(c != 1 for c in time_chunks):
            # `times()` đổi tên tệp chunk thành thời điểm theo chỉ số chunk = chỉ số thời điểm: chỉ đúng khi
            # mỗi chunk thời gian là một mốc (M4 đang ghi như vậy). Sai thì báo lỗi to thay vì trả ngày sai.
            ds.close()
            raise GridError(
                f"Lưới {source}/{kind} có chunk thời gian > 1 (M4 phải ghi mỗi mốc một chunk); không đọc được danh sách mốc"
            )
        with self._lock:
            return self._opened.setdefault(key, opened)

    def info(self, kind: str, source: str = domain.OCO2_SOURCE) -> GridInfo | None:
        o = self._open(kind, source)
        return None if o is None else o.info

    # -- thời điểm có dữ liệu
    def times(self, kind: str, source: str = domain.OCO2_SOURCE) -> tuple[date, ...]:
        """Các ngày (``daily``) hoặc ngày đầu tháng (``monthly``) có dữ liệu, tăng dần.

        Zarr **bỏ chunk rỗng**: thời điểm không có sounding nào không có chunk. Nên chỉ cần liệt kê
        các **tệp** chunk của ``n_obs`` (một lần liệt kê, không đọc dữ liệu) rồi đổi chỉ số sang
        ngày. Phải liệt kê tệp, không phải thư mục: trên đĩa cục bộ thư mục rỗng còn sót lại khi
        chunk bị xóa (S3 không có thư mục). Phụ thuộc bố cục chunk của Zarr 3 (``<biến>/c/<t>/...``).
        Đã xử lý nhưng không có dữ liệu thì không phân biệt được với chưa xử lý (xem
        ``processing_runs``).
        """
        key = (source, kind)
        now = self._clock()
        with self._lock:
            hit = self._times.get(key)
            if hit is not None and now - hit[0] < self._ttl:
                return hit[1]
        opened = self._open(kind, source)
        if opened is None:
            return ()
        with self._io():
            fs = self._fs()
            fs.invalidate_cache()
            files = fs.find(f"{self._location(kind, source)}/{COUNT_VAR}/c")
            stamps = opened.ds.indexes["time"]
            marker = f"/{COUNT_VAR}/c/"
            idx = set()
            for f in files:
                tail = f.replace("\\", "/").rsplit(marker, 1)
                if len(tail) == 2 and (head := tail[1].split("/")[0]).isdigit():
                    idx.add(int(head))
            result = tuple(stamps[i].date() for i in sorted(idx) if i < len(stamps))
        with self._lock:
            self._times[key] = (now, result)
        return result

    # -- đọc dữ liệu
    def read_slice(
        self, kind: str, day: date, names: list[str], source: str = domain.OCO2_SOURCE
    ) -> dict[str, np.ndarray]:
        """``{biến: mảng (lat, lon)}`` của một thời điểm (đã kiểm có trong :meth:`times`)."""
        opened = self._open(kind, source)
        if opened is None:
            raise GridError("Chưa có lưới (store chưa được tạo)")
        with self._io():
            i = int(opened.ds.indexes["time"].get_loc(np.datetime64(day)))
            return {n: np.asarray(opened.ds[n].isel(time=i).values) for n in names}

    def read_series(
        self,
        kind: str,
        days: list[date],
        i: int,
        j: int,
        names: list[str],
        source: str = domain.OCO2_SOURCE,
    ) -> dict[str, np.ndarray]:
        """``{biến: mảng (thời điểm,)}`` tại ô ``(i, j)`` cho các ``days`` (thứ tự như ``days``)."""
        opened = self._open(kind, source)
        if opened is None:
            raise GridError("Chưa có lưới (store chưa được tạo)")
        with self._io():
            index = opened.ds.indexes["time"]
            ti = [int(index.get_loc(np.datetime64(d))) for d in days]
            sub = opened.ds[names].isel(time=ti, lat=i, lon=j).load()
            return {n: np.asarray(sub[n].values) for n in names}


def _info_of(ds: xr.Dataset) -> GridInfo:
    lat = np.asarray(ds["lat"].values, dtype="float64")
    lon = np.asarray(ds["lon"].values, dtype="float64")
    if len(lat) < 2 or len(lon) < 2:
        raise ValueError("lưới cần ít nhất 2 hàng và 2 cột")
    res = round(float(lat[1] - lat[0]), 9)
    return GridInfo(
        lat_min=round(float(lat[0]) - res / 2, 6),
        lon_min=round(float(lon[0]) - res / 2, 6),
        res=res,
        n_lat=len(lat),
        n_lon=len(lon),
        source=ds.attrs.get("source"),
        product_version=ds.attrs.get("product_version"),
        variables=tuple(ds.data_vars),
    )


# ---------------------------------------------------------------- chuyển mảng sang JSON
def _column(values: np.ndarray) -> list[float | int | None]:
    """Mảng 1 chiều → danh sách JSON: số thực làm tròn 4 chữ số (tránh ``426.57000732421875`` của
    float32), NaN → ``null``; số nguyên giữ nguyên."""
    if values.dtype.kind == "f":
        rounded = np.round(values.astype("float64"), 4)
        return [None if math.isnan(v) else v for v in rounded.tolist()]
    return values.tolist()


def parse_time(kind: str, text: str) -> date:
    """Daily: ``YYYY-MM-DD``. Monthly: ``YYYY-MM`` hoặc ``YYYY-MM-01`` (trục tháng là ngày đầu tháng)."""
    try:
        if kind == "monthly" and len(text) == 7:
            return date.fromisoformat(text + "-01")
        d = date.fromisoformat(text)
    except ValueError:
        want = "YYYY-MM hoặc YYYY-MM-01" if kind == "monthly" else "YYYY-MM-DD"
        raise HTTPException(422, f"Thời điểm không hợp lệ (cần {want}): {text!r}") from None
    if kind == "monthly" and d.day != 1:
        raise HTTPException(422, "Lưới tháng dùng ngày đầu tháng (YYYY-MM hoặc YYYY-MM-01)")
    return d


# ---------------------------------------------------------------- mô hình phản hồi
class GridTimes(BaseModel):
    kind: Kind
    times: list[date]
    first: date | None
    last: date | None


class GridSlice(BaseModel):
    kind: Kind
    time: date
    source: str | None
    product_version: str | None
    resolution_deg: float
    lat_min: float
    lon_min: float
    res: float
    n_lat: int
    n_lon: int
    vars: list[str]
    n_cells: int
    # Cột song song, cùng độ dài n_cells: i (hàng từ nam), j (cột từ tây), rồi từng biến.
    cells: dict[str, list[float | int | None]]


class GridPoint(BaseModel):
    kind: Kind
    lat: float  # tâm ô
    lon: float
    i: int
    j: int
    vars: list[str]
    n_scanned: int  # số thời điểm có dữ liệu trong khoảng đã đọc
    n_points: int  # số thời điểm mà ô này có quan trắc
    time: list[date]
    series: dict[str, list[float | int | None]]


# ---------------------------------------------------------------- router
router = APIRouter(prefix="/grid", tags=["grid"])

GridDep = Annotated[GridStore, Depends(get_grid)]


def _require_info(grid: GridStore, kind: str, source: str = domain.OCO2_SOURCE) -> GridInfo:
    info = grid.info(kind, source)
    if info is None:
        raise HTTPException(404, f"Chưa có lưới {source}/{kind} (M4 chưa tạo store)")
    return info


def _parse_vars(raw: str | None, info: GridInfo, default: list[str]) -> list[str]:
    if raw is None or not raw.strip():
        return [v for v in default if v in info.variables]
    names = list(dict.fromkeys(p.strip() for p in raw.split(",") if p.strip()))
    unknown = [n for n in names if n not in info.variables]
    if unknown:
        raise HTTPException(
            422, f"Biến không có trong lưới: {unknown}; hợp lệ: {list(info.variables)}"
        )
    return names


@router.get("/times", response_model=GridTimes, summary="Các thời điểm có dữ liệu lưới")
def grid_times(kind: Kind, grid: GridDep, source: Source = "oco2") -> GridTimes:
    times = list(grid.times(kind, source))
    return GridTimes(
        kind=kind, times=times, first=times[0] if times else None, last=times[-1] if times else None
    )


# `/{kind}/point` phải khai báo TRƯỚC `/{kind}/{time}`, nếu không "point" bị hiểu là `time`.
@router.get(
    "/{kind}/point",
    response_model=GridPoint,
    summary="Chuỗi thời gian tại ô chứa (lat, lon); chỉ gồm các thời điểm ô có quan trắc",
)
def grid_point(
    kind: Kind,
    grid: GridDep,
    lat: Annotated[float, Query(ge=-90, le=90)],
    lon: Annotated[float, Query(ge=-180, le=180)],
    start: date | None = None,
    end: date | None = None,
    vars: str | None = None,
    source: Source = "oco2",
) -> GridPoint:
    info = _require_info(grid, kind, source)
    cell = info.cell_of(lat, lon)
    if cell is None:
        raise HTTPException(
            422,
            f"({lat}, {lon}) nằm ngoài lưới "
            f"[{info.lat_min}, {info.lat_max}] × [{info.lon_min}, {info.lon_max}]",
        )
    i, j = cell
    if start and end and end < start:
        raise HTTPException(422, "end trước start")
    days = [
        d for d in grid.times(kind, source) if (not start or d >= start) and (not end or d <= end)
    ]
    if len(days) > MAX_POINT_STEPS:
        raise HTTPException(
            422,
            f"Khoảng quá dài: {len(days)} thời điểm có dữ liệu (tối đa {MAX_POINT_STEPS}); "
            "thu hẹp start/end",
        )
    names = _parse_vars(vars, info, [v for v in info.variables])
    read = list(dict.fromkeys([*names, COUNT_VAR]))
    data = (
        grid.read_series(kind, days, i, j, read, source)
        if days
        else {n: np.array([]) for n in read}
    )
    seen = data[COUNT_VAR] > 0
    clat, clon = info.center_of(i, j)
    return GridPoint(
        kind=kind,
        lat=clat,
        lon=clon,
        i=i,
        j=j,
        vars=names,
        n_scanned=len(days),
        n_points=int(seen.sum()),
        time=[d for d, s in zip(days, seen, strict=True) if s],
        series={n: _column(data[n][seen]) for n in names},
    )


@router.get(
    "/{kind}/{time}",
    response_model=GridSlice,
    summary="Lát cắt lưới tại một ngày/tháng (chỉ các ô có quan trắc)",
)
def grid_slice(
    kind: Kind, time: str, grid: GridDep, vars: str | None = None, source: Source = "oco2"
) -> GridSlice:
    day = parse_time(kind, time)
    info = _require_info(grid, kind, source)
    names = _parse_vars(vars, info, [v for v in info.variables])
    if day not in set(grid.times(kind, source)):
        raise HTTPException(404, f"Lưới {source}/{kind} không có dữ liệu ở {day}")
    read = list(dict.fromkeys([*names, COUNT_VAR]))
    arrays = grid.read_slice(kind, day, read, source)
    ii, jj = np.nonzero(arrays[COUNT_VAR] > 0)
    cells: dict[str, list[float | int | None]] = {"i": ii.tolist(), "j": jj.tolist()}
    for n in names:
        cells[n] = _column(arrays[n][ii, jj])
    return GridSlice(
        kind=kind,
        time=day,
        source=info.source,
        product_version=info.product_version,
        resolution_deg=info.res,
        lat_min=info.lat_min,
        lon_min=info.lon_min,
        res=info.res,
        n_lat=info.n_lat,
        n_lon=info.n_lon,
        vars=names,
        n_cells=len(ii),
        cells=cells,
    )
