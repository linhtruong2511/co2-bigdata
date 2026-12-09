"""M4.2 Reader: tải một tệp RAW từ S3 về **thư mục tạm riêng của lần gọi**, đọc, rồi xóa.

Thư mục tạm có tên duy nhất mỗi lần gọi (``mkdtemp``) nên hai task (hay hai lần chạy) không bao giờ
ghi đè lên nhau; luôn dọn trong ``finally`` kể cả khi lỗi. Checksum được so ngay khi tải
(``download_file``) nên tệp hỏng/cụt không bao giờ tới bước đọc.

Lat/lon luôn trả về **float32** (như trong tệp Lite): ``grid_day`` tính chỉ số ô theo độ chính xác
đầu vào, và golden test khớp với số liệu cũ nhờ đó.
"""

from __future__ import annotations

import hashlib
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
    """Đọc một tệp Lite cục bộ (OCO-2, OCO-3, ACOS GOSAT) và cắt AOI sớm. Trả ``(DataFrame, tổng số sounding của tệp)``.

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


def _gosat2_sounding_id_to_uint64(raw: np.ndarray) -> np.ndarray:
    """``b"YYYYMMDD_AAA_NNNN"`` → ``uint64`` (``20210120_082_0000`` → ``202101200820000``).

    Giá trị không phải số thuần sau khi bỏ ``_`` được băm ổn định xuống 63 bit (không bao giờ vỡ
    kiểu ``uint64``, để DuckDB quét chung được với ``sounding_id`` của OCO-2).
    """
    out = np.empty(len(raw), dtype=np.uint64)
    for i, v in enumerate(raw):
        text = (
            v.decode("ascii", "ignore") if isinstance(v, (bytes, bytearray, np.bytes_)) else str(v)
        )
        digits = text.strip().strip('"').replace("_", "")
        if digits.isascii() and digits.isdigit() and int(digits) < 2**63:
            out[i] = np.uint64(int(digits))
        else:
            h = hashlib.blake2b(text.encode("utf-8", "replace"), digest_size=8).digest()
            out[i] = np.uint64(int.from_bytes(h, "big") & (2**63 - 1))
    return out


def _gosat2_times(raw: np.ndarray) -> pd.DatetimeIndex:
    """``observationTime`` (bytes ISO-8601, có thể bọc ``"``; ``"-"`` = không hợp lệ) → UTC, NaT nếu lỗi."""
    if len(raw) == 0:
        return pd.DatetimeIndex([], tz="UTC")
    texts = [
        (v.decode("ascii", "ignore") if isinstance(v, (bytes, bytearray, np.bytes_)) else str(v))
        .strip()
        .strip('"')
        for v in raw
    ]
    return pd.DatetimeIndex(pd.to_datetime(texts, format="ISO8601", utc=True, errors="coerce"))


def read_gosat2(
    path: str | Path,
    aoi: tuple[float, float, float, float] = domain.AOI,
    var_map: dict[str, str] = domain.GOSAT2_VARS,
) -> tuple[pd.DataFrame, int]:
    """Đọc một tệp GOSAT-2 L2 SWFP cục bộ và cắt AOI sớm. Trả ``(DataFrame, tổng số sounding)``.

    Cùng cột với ``read_lite``: ``time`` (UTC; ``NaT`` nếu giờ không hợp lệ, QC sẽ loại), ``lat``,
    ``lon`` (float32), ``xco2``, ``xco2_uncertainty``, ``xco2_quality_flag`` và ``sounding_id``
    (``uint64``) nếu tệp có.
    """
    import h5py

    with h5py.File(path, "r") as f:
        lat = f[var_map["latitude"]][:].astype(np.float32, copy=False)
        lon = f[var_map["longitude"]][:].astype(np.float32, copy=False)
        n_total = int(lat.size)
        idx = np.flatnonzero(aoi_mask(lat, lon, aoi))

        def take(name: str) -> np.ndarray:
            ds = f[name]
            if idx.size == 0:
                return np.empty(0, dtype=ds.dtype)
            if idx.size > 0.2 * n_total:
                return ds[:][idx]
            return ds[idx]

        data = {
            "time": _gosat2_times(take(var_map["time"])),
            "lat": lat[idx],
            "lon": lon[idx],
        }
        for c in QC_COLUMNS:
            data[c] = take(var_map[c])
        if domain.GOSAT2_SOUNDING_ID_VAR in f:
            data["sounding_id"] = _gosat2_sounding_id_to_uint64(take(domain.GOSAT2_SOUNDING_ID_VAR))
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
    # Tra bảng nguồn trước khi tải để không tốn băng thông cho nguồn không hỗ trợ. Hàm đọc được tra
    # tại đây (không dựng dict lúc import) để test thay thế được `read_lite`/`read_gosat2`.
    kind = domain.sounding_spec(task.source).reader
    readers = {"lite": read_lite, "gosat2": read_gosat2}
    if kind not in readers:
        raise ValueError(f"nguồn không hỗ trợ: {task.source!r} (chưa có reader {kind!r})")
    reader = readers[kind]
    workdir = Path(tempfile.mkdtemp(prefix="co2_read_", dir=tmp_root))
    try:
        t0 = time.perf_counter()
        local = workdir / task.file_name
        download_file(task.object_key, local, expected_checksum=task.checksum, fs=fs)
        t1 = time.perf_counter()
        df, n_total = reader(local, aoi)
        t2 = time.perf_counter()
        return RawRead(df, n_total, round(t1 - t0, 4), round(t2 - t1, 4))
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
