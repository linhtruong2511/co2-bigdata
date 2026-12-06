"""Một lần: đẩy dữ liệu OCO-2 cũ (legacy/m1-thu-nhận/data/raw/oco2/11.3r) lên S3 và đăng ký raw_files."""
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / "deploy" / ".env", override=False)

from co2.ingestion import ingest_local_file  # noqa: E402

SRC = ROOT / "legacy" / "m1-thu-nhận" / "data" / "raw" / "oco2" / "11.3r"

files = sorted(SRC.rglob("*.nc4"))
print(f"{len(files)} tệp trong {SRC}")

counts = {"REGISTERED": 0, "REJECTED": 0, "ERROR": 0}
errors = []
t0 = time.time()
for i, p in enumerate(files, 1):
    try:
        r = ingest_local_file(p, version="11.3r")
    except Exception as e:  # một tệp lỗi không được chặn các tệp khác
        counts["ERROR"] += 1
        errors.append((p.name, f"{type(e).__name__}: {e}"))
        print(f"[{i}/{len(files)}] LỖI  {p.name}: {e}")
        continue
    counts[r.status] += 1
    note = "mới" if r.created else "đã có"
    extra = f" ({r.reject_reason})" if r.reject_reason else ""
    print(f"[{i}/{len(files)}] {r.status:10s} {note:5s} upload={r.uploaded!s:5s} {p.name}{extra}")

print(f"\nXong sau {time.time() - t0:.0f}s: {counts}")
sys.exit(1 if errors or counts["REJECTED"] else 0)