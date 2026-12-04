"""Nạp deploy/.env (nếu có) để test tích hợp dùng đúng thông tin của stack Compose.

Biến đã có sẵn trong môi trường không bị ghi đè.
"""

from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / "deploy" / ".env", override=False)
