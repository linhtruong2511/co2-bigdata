"""M1 – Thu nhận: tìm, tải, kiểm tra, ghi RAW lên S3 và đăng ký ``raw_files``.

Cần extra ``ingestion`` (``pip install -e ".[ingestion]"``). Thư viện nặng (earthaccess, h5py)
phải import **bên trong hàm**, để ``import co2.ingestion`` chạy được khi chưa cài extra.
Không import ``co2.processing``; chỉ dùng ``co2.storage`` và ``co2.domain``.

Điểm vào: ``run_ingest()`` (DAG gọi hàm này) và CLI ``python -m co2.ingestion``.
"""

from co2.domain import oco2_day_from_name
from co2.ingestion.base import RemoteFile, SourceConnector
from co2.ingestion.errors import (
    AuthenticationError,
    DownloadError,
    IngestionError,
    NoWatermarkError,
    TransientDownloadError,
)
from co2.ingestion.pipeline import IngestSummary, resolve_window, run_ingest
from co2.ingestion.registrar import IngestResult, ingest_local_file
from co2.ingestion.validator import LiteInfo, Validation, validate_gosat2, validate_lite

__all__ = [
    "AuthenticationError",
    "DownloadError",
    "IngestResult",
    "IngestSummary",
    "IngestionError",
    "LiteInfo",
    "NoWatermarkError",
    "RemoteFile",
    "SourceConnector",
    "TransientDownloadError",
    "Validation",
    "ingest_local_file",
    "oco2_day_from_name",
    "resolve_window",
    "run_ingest",
    "validate_gosat2",
    "validate_lite",
]
