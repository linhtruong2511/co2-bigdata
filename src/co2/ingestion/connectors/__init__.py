"""Các connector nguồn dữ liệu (M1.1). Hiện chỉ có Earthdata (OCO-2)."""

from co2.ingestion.connectors.earthdata import EarthdataConnector

__all__ = ["EarthdataConnector"]
