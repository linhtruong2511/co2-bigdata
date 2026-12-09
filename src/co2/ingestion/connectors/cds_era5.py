"""Connector ERA5 single-levels theo giờ từ Copernicus CDS (dữ liệu phụ trợ, M1.1).

CDS không có API liệt kê tệp, nên:

- ``search(start, end)``: mỗi ngày một ``RemoteFile`` ``era5_sl_YYYYMMDD.nc`` (không gọi mạng); cắt
  ngày mới nhất theo độ trễ của ERA5 (``domain.ERA5_LATENCY_DAYS``).
- ``prefetch(files, out_dir)``: gom các ngày theo **tháng**, mỗi tháng một yêu cầu CDS (CDS xếp hàng
  chậm nên ít yêu cầu lớn tốt hơn nhiều yêu cầu nhỏ), rồi tách theo ngày UTC (chỉ cắt trục thời
  gian, không đổi giá trị) thành các tệp ngày dưới ``out_dir/_era5_stage``. Tháng nào lỗi thì để
  ``download`` tự tải từng ngày.
- ``download(file, out_dir)``: trả tệp ngày đã chuẩn bị (hoặc yêu cầu riêng ngày đó nếu chưa có).

Mỗi tệp ngày chứa đủ 6 biến (``domain.ERA5_SHORT_VARS``) × 24 giờ, vùng AOI.

Xác thực: ``CDSAPI_KEY`` (+ ``CDSAPI_URL``, mặc định URL CDS hiện hành) trong môi trường, hoặc
``~/.cdsapirc``. Sai khóa / chưa chấp nhận license của dataset → ``AuthenticationError`` (không
retry). ``cdsapi``/``xarray`` chỉ được import **trong hàm**; test truyền ``client`` giả.

Phân loại lỗi:

| Tình huống                                                       | Lỗi ném ra               |
| ---------------------------------------------------------------- | ------------------------ |
| thiếu khóa, HTTP 401/403, chưa chấp nhận license                  | ``AuthenticationError``  |
| lỗi mạng, timeout, HTTP 429/5xx                                  | ``TransientDownloadError`` |
| yêu cầu không hợp lệ, CDS không trả dữ liệu cho ngày đó, lỗi khác | ``DownloadError``        |
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import zipfile
from collections import defaultdict
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path

from co2 import domain
from co2.ingestion.base import RemoteFile, SourceConnector
from co2.ingestion.downloader import with_retry
from co2.ingestion.errors import AuthenticationError, DownloadError, TransientDownloadError
from co2.ingestion.validator import Validation, validate_era5

log = logging.getLogger(__name__)

DEFAULT_URL = "https://cds.climate.copernicus.eu/api"
STAGE_DIR = "_era5_stage"
# Giây chờ trước lần thử lại thứ 1, 2, 3 của yêu cầu CDS theo tháng (CDS xếp hàng nên chờ lâu hơn tải thường)
PREFETCH_DELAYS: tuple[float, ...] = (30.0, 120.0, 480.0)

_AUTH_TEXT = re.compile(
    r"\b(401|403)\b|unauthori[sz]ed|forbidden|authentication|invalid[_ ]token|licen[cs]e",
    re.IGNORECASE,
)
_TRANSIENT_TEXT = re.compile(
    r"\b(429|500|502|503|504)\b|timed? ?out|temporar|connection|too many requests|"
    r"service unavailable|bad gateway",
    re.IGNORECASE,
)


def file_name_for(day: date) -> str:
    return f"era5_sl_{day:%Y%m%d}.nc"


class CdsEra5Connector(SourceConnector):
    """ERA5 single-levels theo giờ, vùng AOI, theo ngày UTC."""

    def __init__(
        self,
        *,
        aoi: tuple[float, float, float, float] = domain.AOI,
        client=None,
        today: Callable[[], date] = date.today,
        prefetch_delays: tuple[float, ...] = PREFETCH_DELAYS,
        sleep: Callable[[float], None] | None = None,
    ):
        self.aoi = aoi
        self._client = client
        self._today = today
        self._delays = prefetch_delays
        self._sleep = sleep
        self._staged: dict[str, Path] = {}

    # -- khách hàng CDS (tách riêng để giả lập trong kiểm thử) ------------------------

    def _cds(self):
        if self._client is None:
            key = os.getenv("CDSAPI_KEY")
            if not key and not (Path.home() / ".cdsapirc").exists():
                raise AuthenticationError(
                    "thiếu CDSAPI_KEY trong môi trường (hoặc ~/.cdsapirc); lấy token ở trang hồ sơ CDS"
                )
            import cdsapi

            kw = {"url": os.getenv("CDSAPI_URL") or DEFAULT_URL, "key": key} if key else {}
            self._client = cdsapi.Client(quiet=True, **kw)
        return self._client

    # -- giao diện -------------------------------------------------------------------

    def search(self, start: date, end: date) -> list[RemoteFile]:
        latest = self._today() - timedelta(days=domain.ERA5_LATENCY_DAYS)
        if end > latest:
            log.warning(
                "ERA5 trễ ~%d ngày: cắt khoảng tìm kiếm đến %s", domain.ERA5_LATENCY_DAYS, latest
            )
            end = latest
        out, d = [], start
        while d <= end:
            out.append(RemoteFile(name=file_name_for(d), day=d, ref=None))
            d += timedelta(days=1)
        return out

    def prefetch(self, files: list[RemoteFile], out_dir: Path) -> None:
        by_month: dict[tuple[int, int], list[date]] = defaultdict(list)
        for f in files:
            if f.name not in self._staged:
                by_month[(f.day.year, f.day.month)].append(f.day)
        if not by_month:
            return
        client = self._cds()  # AuthenticationError ở đây dừng cả lượt (pipeline xử lý)
        stage = out_dir / STAGE_DIR
        stage.mkdir(parents=True, exist_ok=True)
        for (year, month), days in sorted(by_month.items()):
            days = sorted(days)
            log.info("CDS: yêu cầu %04d-%02d (%d ngày)", year, month, len(days))
            try:
                kw = {"sleep": self._sleep} if self._sleep else {}
                with_retry(
                    lambda days=days: self._fetch_days(client, days, stage),
                    delays=self._delays,
                    describe=f"CDS {year}-{month:02d}",
                    **kw,
                )
            except AuthenticationError:
                raise
            except Exception as e:  # noqa: BLE001 - tháng hỏng: để download tải từng ngày
                log.error("CDS %04d-%02d lỗi: %s: %s", year, month, type(e).__name__, e)

    def download(self, file: RemoteFile, out_dir: Path) -> Path:
        out_dir.mkdir(parents=True, exist_ok=True)
        dest = out_dir / file.name
        staged = self._staged.pop(file.name, None)
        if staged is None or not staged.exists():
            stage = out_dir / STAGE_DIR
            stage.mkdir(parents=True, exist_ok=True)
            self._fetch_days(self._cds(), [file.day], stage)
            staged = self._staged.pop(file.name, None)
            if staged is None or not staged.exists():
                raise DownloadError(f"{file.name}: CDS không trả dữ liệu cho ngày {file.day}")
        staged.replace(dest)
        return dest

    def validate(self, path: Path, file: RemoteFile | None = None) -> Validation:
        return validate_era5(
            path,
            day=file.day if file else None,
            expected_checksum=file.checksum if file else None,
            aoi=self.aoi,
        )

    # -- yêu cầu CDS -----------------------------------------------------------------

    def _request(self, days: list[date]) -> dict:
        west, south, east, north = self.aoi
        d0 = days[0]
        return {
            "product_type": ["reanalysis"],
            "variable": list(domain.ERA5_VARIABLES),
            "year": [f"{d0.year}"],
            "month": [f"{d0.month:02d}"],
            "day": [f"{d.day:02d}" for d in days],
            "time": [f"{h:02d}:00" for h in range(24)],
            "data_format": "netcdf",
            "download_format": "unarchived",
            "area": [north, west, south, east],  # CDS: [Bắc, Tây, Nam, Đông]
        }

    def _fetch_days(self, client, days: list[date], stage: Path) -> None:
        """Một yêu cầu CDS cho ``days`` (cùng tháng) rồi tách thành tệp ngày trong ``stage``."""
        raw = stage / f"_request_{days[0]:%Y%m}_{days[0]:%d}_{len(days)}.nc"
        try:
            try:
                client.retrieve(domain.ERA5_DATASET, self._request(days), str(raw))
            except Exception as e:
                raise _classify(e, f"CDS {days[0]:%Y-%m}") from e
            self._split(raw, days, stage)
        finally:
            raw.unlink(missing_ok=True)
            shutil.rmtree(stage / (raw.stem + "_unz"), ignore_errors=True)

    @staticmethod
    def _open_all(path: Path, workdir: Path):
        """Kết quả CDS: một tệp NetCDF hoặc zip chứa nhiều tệp (instant/accum) → một Dataset."""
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
        if "expver" in ds.dims:  # lẫn ERA5 và ERA5T: mỗi thời điểm chỉ một bản có giá trị
            ds = ds.max("expver", skipna=True, keep_attrs=True)
        return ds.load()

    def _split(self, raw: Path, days: list[date], stage: Path) -> None:
        import numpy as np

        try:
            ds = self._open_all(raw, stage)
        except Exception as e:  # tệp CDS hỏng/cụt: coi như lỗi tạm để thử lại
            raise TransientDownloadError(
                f"CDS trả tệp không đọc được: {type(e).__name__}: {e}"
            ) from e
        with ds:
            tname = "valid_time" if "valid_time" in ds.coords else "time"
            dates = ds[tname].dt.floor("D").values
            for d in days:
                idx = np.flatnonzero(dates == np.datetime64(d))
                if idx.size == 0:
                    log.warning("CDS không trả dữ liệu cho %s", d)
                    continue
                part = ds.isel({tname: idx})
                for v in part.variables.values():
                    for k in ("chunksizes", "original_shape", "source"):
                        v.encoding.pop(k, None)
                dest = stage / file_name_for(d)
                tmp_out = dest.with_suffix(".nc.part")
                part.to_netcdf(tmp_out, engine="h5netcdf")
                tmp_out.replace(dest)  # không để tệp dở dang mang tên thật
                self._staged[dest.name] = dest


def _classify(e: BaseException, what: str):
    """Đổi lỗi của cdsapi/requests thành lỗi của M1 (xem bảng ở đầu tệp)."""
    import requests

    status = getattr(getattr(e, "response", None), "status_code", None)
    text = str(e)
    if status in (401, 403) or (status is None and _AUTH_TEXT.search(text)):
        return AuthenticationError(
            f"{what}: CDS từ chối ({type(e).__name__}): {text}. Kiểm tra CDSAPI_KEY và đã chấp nhận "
            "license của dataset 'ERA5 hourly data on single levels' (tab Download trên trang CDS)"
        )
    if status == 429 or (status is not None and status >= 500):
        return TransientDownloadError(f"{what}: HTTP {status}")
    if status is not None:  # HTTP 4xx khác (vd 404): yêu cầu sai, thử lại vô ích
        return DownloadError(f"{what}: HTTP {status}: {text}")
    if isinstance(e, (requests.RequestException, OSError, TimeoutError)):
        return TransientDownloadError(f"{what}: {type(e).__name__}: {text}")
    if status is None and _TRANSIENT_TEXT.search(text):
        return TransientDownloadError(f"{what}: {type(e).__name__}: {text}")
    return DownloadError(f"{what}: {type(e).__name__}: {text}")
