# Image API (M6): FastAPI + DuckDB. Dựng từ python:3.12-slim, KHÔNG dựng từ image Airflow
# (bản FastAPI của Airflow bị ghim khác bản dev; xem docs/session.md, 2026-12-06).
# Compose tự build (deploy/docker-compose.yml); build tay từ gốc repo:
#   docker build -f deploy/api/Dockerfile -t co2-api:local .
FROM python:3.12-slim-bookworm

# Client PostgreSQL cho `python -m co2.backup` (pg_dump/pg_restore), cũng là cách nút "Tạo backup" trên giao
# diện làm việc. Phải CÙNG major với server (postgis/postgis:15): dump từ client mới hơn có thể không khôi
# phục được vào server cũ hơn. Debian 12 (bookworm) có sẵn bản 15 nên ghim base `-bookworm`; bản Debian
# mới hơn của `python:3.12-slim` chỉ có client mới hơn. Đổi major của Postgres thì đổi cả hai chỗ.
RUN apt-get update \
    && apt-get install -y --no-install-recommends postgresql-client-15 \
    && rm -rf /var/lib/apt/lists/*

# Chạy bằng người dùng thường; HOME cố định để extension DuckDB cài lúc build nằm đúng chỗ lúc chạy.
RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin co2
# Thư mục làm việc của phân hệ Xử lý dữ liệu (file tải lên, kết quả tác vụ, mô hình). Tạo sẵn và chown
# để volume tên `analysis_data` gắn vào đây thừa hưởng quyền của người dùng `co2` ở lần đầu.
RUN mkdir -p /var/lib/co2/analysis && chown co2:co2 /var/lib/co2/analysis
USER co2
ENV HOME=/home/co2 \
    PATH=/home/co2/.local/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    ANALYSIS_DIR=/var/lib/co2/analysis \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app

# `docs/architecture.md` là readme của package (pyproject.toml tham chiếu).
COPY --chown=co2:co2 pyproject.toml ./
COPY --chown=co2:co2 docs/architecture.md ./docs/architecture.md
COPY --chown=co2:co2 src ./src
# Alembic: để khởi tạo hệ thống trắng bằng `docker compose run --rm api alembic upgrade head`
# mà host không cần cài Python (env.py đọc kết nối từ biến môi trường POSTGRES_*).
COPY --chown=co2:co2 alembic.ini ./alembic.ini
COPY --chown=co2:co2 migrations ./migrations

RUN pip install ".[api]" && pip check

# API không tải extension lúc phục vụ (tắt autoinstall): cài `spatial` + `httpfs` ngay lúc build.
RUN python -c "from co2.api.lake import install_extensions; install_extensions()"

EXPOSE 8000
CMD ["python", "-m", "co2.api", "--host", "0.0.0.0", "--port", "8000"]
