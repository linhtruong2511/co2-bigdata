#!/bin/sh
# Chạy mỗi lần `docker compose up` (service airflow-init). Idempotent:
# 1) tạo CSDL `airflow` trong cùng Postgres nếu chưa có (volume cũ không chạy lại initdb.d)
# 2) airflow db migrate
set -eu

python - <<'PY'
import os

import psycopg2

conn = psycopg2.connect(
    host=os.environ["POSTGRES_HOST"],
    port=os.environ["POSTGRES_PORT"],
    user=os.environ["POSTGRES_USER"],
    password=os.environ["POSTGRES_PASSWORD"],
    dbname="postgres",
)
conn.autocommit = True
with conn.cursor() as cur:
    cur.execute("SELECT 1 FROM pg_database WHERE datname = 'airflow'")
    if cur.fetchone():
        print("CSDL 'airflow' đã tồn tại")
    else:
        cur.execute("CREATE DATABASE airflow")
        print("đã tạo CSDL 'airflow'")
conn.close()
PY

airflow db migrate

# Pool giới hạn đồng thời (ghi đè nếu đã có, nên chạy lại an toàn). DAG tham chiếu theo tên.
airflow pools set nasa_earthdata 1 "Kết nối tới NASA Earthdata (nguồn chậm, tránh bị giới hạn)"
airflow pools set nies_gosat2 1 "Kết nối SFTP tới NIES GOSAT-2 (1 phiên một lúc)"
airflow pools set cds_era5 1 "Yêu cầu Copernicus CDS (hàng đợi chậm, 1 lượt một lúc)"
airflow pools set dask_jobs 1 "Tác vụ gửi việc sang Dask (chưa có khóa chống ghi đồng thời)"
