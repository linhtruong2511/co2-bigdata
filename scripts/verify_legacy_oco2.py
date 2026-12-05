from pathlib import Path
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / "deploy" / ".env", override=False)

from co2.storage import get_filesystem, list_raw_files, paths  # noqa: E402

fs = get_filesystem()
rows = list_raw_files(source="oco2", version="11.3r")
fs.invalidate_cache()
bad = 0
for r in rows:
    bucket, key = paths.split_bucket(r.object_key)
    head = fs.call_s3("head_object", Bucket=bucket, Key=key)
    s3_sum = (head.get("Metadata") or {}).get("sha256")
    if s3_sum != r.checksum or head["ContentLength"] != r.size_bytes:
        bad += 1
        print("LỆCH", r.file_name)
print(f"{len(rows)} dòng, {bad} lệch")