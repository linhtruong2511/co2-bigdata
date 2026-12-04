#!/bin/sh
# Tạo bucket và lifecycle cho object storage qua S3 API (không dùng tính năng riêng của SeaweedFS).
# Idempotent: chạy lại nhiều lần không lỗi.
set -eu

BUCKETS="raw processed products models tmp"
S3="aws --endpoint-url ${S3_ENDPOINT}"

for b in $BUCKETS; do
  if $S3 s3api head-bucket --bucket "$b" >/dev/null 2>&1; then
    echo "bucket '$b' đã tồn tại"
  else
    $S3 s3api create-bucket --bucket "$b"
    echo "đã tạo bucket '$b'"
  fi
done

# tmp: xóa object sau 7 ngày.
$S3 s3api put-bucket-lifecycle-configuration --bucket tmp \
  --lifecycle-configuration '{
    "Rules": [
      {
        "ID": "expire-tmp-7d",
        "Status": "Enabled",
        "Filter": {"Prefix": ""},
        "Expiration": {"Days": 7}
      }
    ]
  }'
echo "đã đặt lifecycle tmp = 7 ngày"

$S3 s3api list-buckets --query 'Buckets[].Name' --output text
