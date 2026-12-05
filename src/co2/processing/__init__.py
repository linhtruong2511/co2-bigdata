"""M4 – Xử lý song song: QC, cắt AOI, gộp lưới, ghi Zarr/GeoParquet.

Cần extra ``processing`` (``pip install -e ".[processing]"``). Thư viện nặng (h5py,
dask.distributed) phải import **bên trong hàm**, để ``import co2.processing`` chạy được khi
chưa cài extra. Không import ``co2.ingestion``; chỉ dùng ``co2.storage`` và ``co2.domain``.
"""
