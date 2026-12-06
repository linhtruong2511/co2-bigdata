"""Dữ liệu trạm mặt đất (mục G): nhập một lần, hai bước ``ingest`` rồi ``process``.

- ``params`` / ``normalize`` / ``catalog_file``: hàm thuần (không I/O).
- ``ingest``: CSV gốc → RAW bất biến + ``raw_files``.
- ``process``: RAW → Parquet số đo + bảng Postgres ``stations`` + ``processing_runs``.

Gói này không import ``co2.ingestion``, ``co2.processing``, ``co2.orchestration``, ``co2.api``
(các module giao tiếp qua dữ liệu, không gọi hàm lẫn nhau).
"""
