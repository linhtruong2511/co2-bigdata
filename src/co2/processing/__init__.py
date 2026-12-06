"""M4 – Xử lý song song: QC, cắt AOI, gộp lưới, ghi Zarr/GeoParquet.

Cần extra ``processing`` (``pip install -e ".[processing]"``). Thư viện nặng (h5py,
dask.distributed) phải import **bên trong hàm**, để ``import co2.processing`` chạy được khi
chưa cài extra. Không import ``co2.ingestion``; chỉ dùng ``co2.storage`` và ``co2.domain``.

Phần tính toán thuần (không I/O): ``params`` (tham số + băm), ``qc``, ``subset``, ``gridding``.
"""

from co2.processing.gridding import aggregate, coords, empty_grid, grid_day
from co2.processing.params import Params
from co2.processing.qc import apply_qc, qc_mask
from co2.processing.subset import aoi_mask

__all__ = [
    "Params",
    "aggregate",
    "aoi_mask",
    "apply_qc",
    "coords",
    "empty_grid",
    "grid_day",
    "qc_mask",
]
