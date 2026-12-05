"""M1 – Thu nhận: tìm, tải, kiểm tra, ghi RAW lên S3 và đăng ký ``raw_files``.

Cần extra ``ingestion`` (``pip install -e ".[ingestion]"``). Thư viện nặng (earthaccess, h5py)
phải import **bên trong hàm**, để ``import co2.ingestion`` chạy được khi chưa cài extra.
Không import ``co2.processing``; chỉ dùng ``co2.storage`` và ``co2.domain``.
"""

from co2.ingestion.registrar import IngestResult, ingest_local_file, oco2_day_from_name
from co2.ingestion.validator import LiteInfo, Validation, validate_lite

__all__ = [
    "IngestResult",
    "LiteInfo",
    "Validation",
    "ingest_local_file",
    "oco2_day_from_name",
    "validate_lite",
]
