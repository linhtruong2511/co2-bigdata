"""M4.2 Reader: tải một tệp RAW từ S3 về **thư mục tạm riêng của lần gọi**, đọc, rồi xóa.

Thư mục tạm có tên duy nhất mỗi lần gọi (``mkdtemp``) nên hai task (hay hai lần chạy) không bao giờ
ghi đè lên nhau; luôn dọn trong ``finally`` kể cả khi lỗi. Checksum được so ngay khi tải
(``download_file``) nên tệp hỏng/cụt không bao giờ tới bước đọc.

Lat/lon luôn trả về **float32** (như trong tệp Lite): ``grid_day`` tính chỉ số ô theo độ chính xác
đầu vào, và golden test khớp với số liệu cũ nhờ đó.
"""

from __future__ import annotations

import shutil
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from co2 import domain
from co2.processing.discover import RawTask
from co2.processing.subset import aoi_mask
from co2.storage.raw_io import download_file

QC_COLUMNS = ("xco2", "xco2_uncertainty", "xco2_quality_flag")


@dataclass
class RawRead:
    """Kết quả đọc một tệp: sounding trong AOI (chưa QC), tổng số sounding của tệp, thời gian."""

    df: pd.DataFrame
    n_total: int
    download_s: float
    read_s: float


def read_lite(
    path: str | Path,
    aoi: tuple[float, float, float, float] = domain.AOI,
    var_map: dict[str, str] = domain.LITE_VARS,
) -> tuple[pd.DataFrame, int]:
    """Đọc một tệp Lite cục bộ và cắt AOI sớm. Trả ``(DataFrame, tổng số sounding của tệp)``.

    Chỉ đọc lat/lon trước, rồi đọc các biến còn lại tại các chỉ số trong AOI. Cột: ``time`` (UTC),
    ``lat``, ``lon`` (float32), ``xco2``, ``xco2_uncertainty``, ``xco2_quality_flag`` và
    ``sounding_id`` nếu tệp có.
    """
    import h5py

    with h5py.File(path, "r") as f:
        lat = f[var_map["latitude"]][:].astype(np.float32, copy=False)
        lon = f[var_map["longitude"]][:].astype(np.float32, copy=False)
        n_total = int(lat.size)
        idx = np.flatnonzero(aoi_mask(lat, lon, aoi))

        def take(name: str) -> np.ndarray:
            ds = f[var_map[name]]
            if idx.size == 0:
                return np.empty(0, dtype=ds.dtype)
            if idx.size > 0.2 * n_total:  # chọn nhiều: đọc cả mảng rồi cắt nhanh hơn
                return ds[:][idx]
            return ds[idx]  # chỉ số tăng dần nên h5py chấp nhận

        data = {
            "time": pd.to_datetime(take("time"), unit="s", utc=True),
            "lat": lat[idx],
            "lon": lon[idx],
        }
        for c in QC_COLUMNS:
            data[c] = take(c)
        if "sounding_id" in f:
            sid = f["sounding_id"]
            data["sounding_id"] = sid[:][idx] if idx.size else np.empty(0, sid.dtype)
    return pd.DataFrame(data), n_total


def read_raw(
    task: RawTask,
    aoi: tuple[float, float, float, float] = domain.AOI,
    *,
    tmp_root: str | Path | None = None,
    fs=None,
) -> RawRead:
    """Tải ``task`` từ S3 (so checksum), đọc + cắt AOI, xóa tệp tạm.

    Lỗi: ``FileNotFoundError`` (object không còn), ``ChecksumMismatch`` (S3 khác danh mục),
    lỗi HDF5/thiếu biến (``KeyError``, ``OSError``) — người gọi (``pipeline``) ghi nhận ERROR.
    """
    workdir = Path(tempfile.mkdtemp(prefix="co2_read_", dir=tmp_root))
    try:
        t0 = time.perf_counter()
        local = workdir / task.file_name
        download_file(task.object_key, local, expected_checksum=task.checksum, fs=fs)
        t1 = time.perf_counter()
        df, n_total = read_lite(local, aoi)
        t2 = time.perf_counter()
        return RawRead(df, n_total, round(t1 - t0, 4), round(t2 - t1, 4))
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
