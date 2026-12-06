# Image dùng chung cho Airflow (api-server, scheduler, dag-processor, triggerer) và cho
# dask-scheduler/dask-worker: cùng Python, cùng dask/distributed, cùng `co2`.
# Compose tự build (xem deploy/docker-compose.yml); build tay từ gốc repo:
#   docker build -f deploy/airflow/Dockerfile -t co2-airflow:local .
ARG AIRFLOW_VERSION=3.3.2
FROM apache/airflow:${AIRFLOW_VERSION}-python3.12

ARG AIRFLOW_VERSION=3.3.2
ARG PYTHON_VERSION=3.12
ARG CONSTRAINT_URL=https://raw.githubusercontent.com/apache/airflow/constraints-${AIRFLOW_VERSION}/constraints-${PYTHON_VERSION}.txt

USER airflow
WORKDIR /opt/co2
COPY --chown=airflow:0 pyproject.toml ./
COPY --chown=airflow:0 docs/architecture.md ./docs/architecture.md
COPY --chown=airflow:0 src ./src

# Ràng buộc của Airflow ghim các thư viện nó dùng; thư viện chỉ co2 cần (dask, zarr...) tự giải.
# `dask[diagnostics]` thêm bokeh cho dashboard (cổng 8787) của dask-scheduler.
RUN pip install --no-cache-dir --constraint "${CONSTRAINT_URL}" \
        ".[ingestion,processing]" "dask[diagnostics]" \
    && pip check

# Thư mục tạm của worker Dask (RAW tải về, spill); compose gắn volume vào đây.
RUN mkdir -p /opt/airflow/dask-tmp
