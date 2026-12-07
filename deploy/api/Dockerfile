# Image API (M6): FastAPI + DuckDB. Dựng từ python:3.12-slim, KHÔNG dựng từ image Airflow
# (bản FastAPI của Airflow bị ghim khác bản dev; xem docs/session.md, 2026-12-06).
# Compose tự build (deploy/docker-compose.yml); build tay từ gốc repo:
#   docker build -f deploy/api/Dockerfile -t co2-api:local .
FROM python:3.12-slim

# Chạy bằng người dùng thường; HOME cố định để extension DuckDB cài lúc build nằm đúng chỗ lúc chạy.
RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin co2
USER co2
ENV HOME=/home/co2 \
    PATH=/home/co2/.local/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app

# `docs/architecture.md` là readme của package (pyproject.toml tham chiếu).
COPY --chown=co2:co2 pyproject.toml ./
COPY --chown=co2:co2 docs/architecture.md ./docs/architecture.md
COPY --chown=co2:co2 src ./src

RUN pip install ".[api]" && pip check

# API không tải extension lúc phục vụ (tắt autoinstall): cài `spatial` + `httpfs` ngay lúc build.
RUN python -c "from co2.api.lake import install_extensions; install_extensions()"

EXPOSE 8000
CMD ["python", "-m", "co2.api", "--host", "0.0.0.0", "--port", "8000"]
