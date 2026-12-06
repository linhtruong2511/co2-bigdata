"""Connector ERA5 single-levels theo giờ từ Copernicus CDS (M1.1 cho dữ liệu phụ trợ).

  search(start, end)  mỗi ngày một RemoteFile (CDS không có API liệt kê); cắt ngày mới nhất theo
                      độ trễ của ERA5 (ERA5_LATENCY_DAYS). Không gọi mạng.
  download(files)     gom các ngày còn thiếu theo tháng, mỗi tháng một request CDS, rồi tách theo
                      ngày UTC (chỉ cắt trục thời gian, không đổi giá trị) và ghi
                      raw/era5/single-levels/YYYY/MM/DD/era5_sl_YYYYMMDD.nc (đủ các biến, 24 giờ).

Xác thực: CDSAPI_KEY (+ CDSAPI_URL, mặc định URL CDS hiện hành) trong .env, hoặc ~/.cdsapirc.
Sai khóa / chưa chấp nhận license dataset (401, 403): dừng ngay, không thử lại.
"""
from __future__ import annotations

import os
import shutil
import time
import zipfile
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

import numpy as np

from base import RemoteFile, SourceConnector
from config import ERA5_LATENCY_DAYS

DEFAULT_URL = "https://cds.climate.copernicus.eu/api"
AUTH_MARKERS = ("401", "403", "unauthorized", "forbidden", "authentication", "licence", "license")
MAX_ATTEMPTS = 3


def is_auth_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    status = getattr(getattr(exc, "response", None), "status_code", None)
    return status in (401, 403) or any(m in msg for m in AUTH_MARKERS)


class CdsEra5Connector(SourceConnector):
    def __init__(self, name: str, cfg: dict):
        super().__init__(name, cfg)
        self.sleep = time.sleep      # có thể thay trong kiểm thử

    # ---- khách hàng CDS (tách riêng để giả lập trong kiểm thử) ----
    def _client(self):
        try:
            import cdsapi
        except ImportError:
            raise SystemExit("Thieu goi cdsapi: pip install cdsapi")
        key = os.getenv("CDSAPI_KEY")
        if not key and not (Path.home() / ".cdsapirc").exists():
            raise SystemExit("Thieu CDSAPI_KEY trong .env (hoac ~/.cdsapirc). Lay token o trang ho so CDS.")
        kw = {"url": os.getenv("CDSAPI_URL") or DEFAULT_URL, "key": key} if key else {}
        return cdsapi.Client(quiet=True, **kw)

    # ---- tìm kiếm ----
    def search(self, start: date, end: date) -> list[RemoteFile]:
        latest = date.today() - timedelta(days=ERA5_LATENCY_DAYS)
        if end > latest:
            print(f"  canh bao: ERA5 tre ~{ERA5_LATENCY_DAYS} ngay, cat khoang tim kiem den {latest}")
            end = latest
        out, d = [], start
        while d <= end:
            out.append(RemoteFile(name=f"era5_sl_{d:%Y%m%d}.nc", day=d, ref=None))
            d += timedelta(days=1)
        return out

    # ---- tải ----
    def _request(self, days: list[date]) -> dict:
        d0 = days[0]
        return {
            "product_type": ["reanalysis"],
            "variable": self.cfg["variables"],
            "year": [f"{d0.year}"],
            "month": [f"{d0.month:02d}"],
            "day": [f"{d.day:02d}" for d in days],
            "time": [f"{h:02d}:00" for h in range(24)],
            "data_format": "netcdf",
            "download_format": "unarchived",
            "area": self.cfg["area"],
        }

    def _retrieve(self, client, request: dict, target: Path) -> None:
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                client.retrieve(self.cfg["dataset"], request, str(target))
                return
            except Exception as e:
                if is_auth_error(e):
                    raise SystemExit(
                        f"CDS tu choi ({type(e).__name__}): {e}\n"
                        "Kiem tra CDSAPI_KEY va da chap nhan licence cua dataset "
                        "'ERA5 hourly data on single levels' (tab Download tren trang CDS).")
                if attempt == MAX_ATTEMPTS:
                    raise
                wait = 30 * 2 ** (attempt - 1)
                print(f"  loi tam thoi ({type(e).__name__}), thu lai sau {wait}s ({attempt}/{MAX_ATTEMPTS})")
                self.sleep(wait)

    @staticmethod
    def _open_all(path: Path, workdir: Path):
        """Mở kết quả CDS: một tệp NetCDF hoặc zip chứa nhiều tệp (instant/accum) -> một Dataset."""
        import xarray as xr
        if zipfile.is_zipfile(path):
            ex = workdir / (path.stem + "_unz")
            ex.mkdir(exist_ok=True)
            with zipfile.ZipFile(path) as z:
                z.extractall(ex)
            files = sorted(ex.glob("*.nc"))
        else:
            files = [path]
        dss = [xr.open_dataset(f, engine="h5netcdf") for f in files]
        ds = dss[0] if len(dss) == 1 else xr.merge(dss, compat="override")
        if "expver" in ds.dims:     # lẫn ERA5 và ERA5T: mỗi thời điểm chỉ một bản có giá trị
            ds = ds.max("expver", skipna=True, keep_attrs=True)
        return ds.load()

    def _split_month(self, tmp: Path, days: list[date], out_dir: Path, by_day: dict) -> list[Path]:
        ds = self._open_all(tmp, tmp.parent)
        tname = "valid_time" if "valid_time" in ds.coords else "time"
        dates = ds[tname].dt.floor("D").values
        written = []
        for d in days:
            idx = np.flatnonzero(dates == np.datetime64(d))
            if idx.size == 0:
                print(f"  CDS khong tra du lieu cho {d}")
                continue
            part = ds.isel({tname: idx})
            for v in part.variables.values():
                for k in ("chunksizes", "original_shape", "source"):
                    v.encoding.pop(k, None)
            f = by_day[d]
            dest = self.target_dir(out_dir, f) / f.name
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp_out = dest.with_suffix(".nc.part")
            part.to_netcdf(tmp_out, engine="h5netcdf")
            os.replace(tmp_out, dest)           # tránh tệp dở dang
            written.append(dest)
        ds.close()
        return written

    def download(self, files: list[RemoteFile], out_dir: Path) -> list[Path]:
        paths: dict[str, Path] = {}
        missing = defaultdict(list)
        for f in files:
            dest = self.target_dir(out_dir, f) / f.name
            if dest.exists() and dest.stat().st_size > 0:
                paths[f.name] = dest
            else:
                missing[(f.day.year, f.day.month)].append(f)
        if missing:
            client = self._client()
            tmpdir = out_dir / "_tmp"
            tmpdir.mkdir(parents=True, exist_ok=True)
        for (y, m), fs in sorted(missing.items()):
            days = sorted(f.day for f in fs)
            print(f"  CDS: yeu cau {y}-{m:02d} ({len(days)} ngay) ...")
            tmp = tmpdir / f"era5_sl_{y}{m:02d}.nc"
            try:
                self._retrieve(client, self._request(days), tmp)
                for p in self._split_month(tmp, days, out_dir, {f.day: f for f in fs}):
                    paths[p.name] = p
            except SystemExit:
                raise
            except Exception as e:
                print(f"  LOI {y}-{m:02d}: {type(e).__name__}: {e}")
                continue
            finally:
                tmp.unlink(missing_ok=True)
                shutil.rmtree(tmp.parent / (tmp.stem + "_unz"), ignore_errors=True)
        return [paths[f.name] for f in files if f.name in paths]
