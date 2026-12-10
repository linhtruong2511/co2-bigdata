# Image API (M6): FastAPI + DuckDB. Dựng từ python:3.12-slim, KHÔNG dựng từ image Airflow
# (bản FastAPI của Airflow bị ghim khác bản dev; xem docs/session.md, 2026-12-06).
# Compose tự build (docker-compose.yml); build tay từ gốc repo:
#   docker build -f deploy/api/Dockerfile -t co2-api:local .
FROM python:3.12-slim-bookworm

# Client PostgreSQL cho `python -m co2.backup` (pg_dump/pg_restore), cũng là cách nút "Tạo backup" trên giao
# diện làm việc. Phải CÙNG major với server (postgis/postgis:15): dump từ client mới hơn có thể không khôi
# phục được vào server cũ hơn. Debian 12 (bookworm) có sẵn bản 15 nên ghim base `-bookworm`; bản Debian
# mới hơn của `python:3.12-slim` chỉ có client mới hơn. Đổi major của Postgres thì đổi cả hai chỗ.
# libgomp1: LightGBM/XGBoost (phân hệ Xử lý dữ liệu) cần runtime OpenMP; libexpat1: rasterio >= 1.5 không còn
# đóng gói kèm. Image slim không có sẵn cả hai (thiếu thì API chết ngay lúc import: `libexpat.so.1: cannot open`).
RUN apt-get update \
    && apt-get install -y --no-install-recommends postgresql-client-15 libgomp1 libexpat1 \
    && rm -rf /var/lib/apt/lists/*

# Chạy bằng người dùng thường; HOME cố định để extension DuckDB cài lúc build nằm đúng chỗ lúc chạy.
RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin co2
# Thư mục làm việc của phân hệ Xử lý dữ liệu (file tải lên, kết quả tác vụ, mô hình). Tạo sẵn và chown
# để volume tên `analysis_data` gắn vào đây thừa hưởng quyền của người dùng `co2` ở lần đầu.
RUN mkdir -p /var/lib/co2/analysis && chown co2:co2 /var/lib/co2/analysis
USER co2
# Không đặt PIP_NO_CACHE_DIR: cache pip nằm trong cache mount của BuildKit (xem bên dưới), không vào layer image.
ENV HOME=/home/co2 \
    PATH=/home/co2/.local/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    ANALYSIS_DIR=/var/lib/co2/analysis \
    PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app

# BƯỚC 1 – thư viện (nặng, ít đổi): chỉ phụ thuộc `pyproject.toml`, đứng TRƯỚC `COPY src` để sửa code
# không làm mất cache layer này (torch ~200 MB, tải ở máy này chỉ ~1 MB/s). Danh sách phụ thuộc đọc thẳng
# từ pyproject bằng `pyproject_deps.py` nên không khai báo phiên bản hai nơi.
#
# Phân hệ Xử lý dữ liệu CO2 (co2.analysis) chạy trong tiến trình con của API nên image cần cả `api` lẫn
# `analysis` (scikit-learn, xgboost, lightgbm, pykrige, matplotlib...). Học sâu (BRITS/SAITS, ResMLP,
# FT-Transformer) cần thêm PyTorch + PyPOTS: bật mặc định (image đầy đủ đo được ~4,2 GB), tắt để image
# nhẹ hơn nhiều bằng
#   docker compose build --build-arg INSTALL_DL=false api
# (thiếu thì giao diện tự tắt các phương pháp học sâu). Cài torch bản CPU trước để pip khỏi kéo bản CUDA.
#
# `--mount=type=cache`: wheel đã tải được giữ lại giữa các lần build (cả khi layer bị hủy vì đổi
# pyproject.toml), nên không phải tải lại; thư mục này nằm ngoài image. Cần BuildKit (mặc định từ Docker 23).
ARG INSTALL_DL=true
COPY --chown=co2:co2 pyproject.toml deploy/api/pyproject_deps.py ./
RUN --mount=type=cache,target=/home/co2/.cache/pip,uid=10001,gid=10001 \
    EXTRAS="api analysis" \
    && if [ "$INSTALL_DL" = "true" ]; then \
        EXTRAS="$EXTRAS analysis-dl" \
        && pip install torch --index-url https://download.pytorch.org/whl/cpu; \
    fi \
    && python pyproject_deps.py $EXTRAS > /tmp/requirements.txt \
    && pip install -r /tmp/requirements.txt

# BƯỚC 2 – mã nguồn (đổi thường xuyên): chỉ cài package `co2`, thư viện đã có từ bước 1.
# `docs/architecture.md` là readme của package (pyproject.toml tham chiếu).
COPY --chown=co2:co2 docs/architecture.md ./docs/architecture.md
COPY --chown=co2:co2 src ./src
# Alembic: để khởi tạo hệ thống trắng bằng `docker compose run --rm api alembic upgrade head`
# mà host không cần cài Python (env.py đọc kết nối từ biến môi trường POSTGRES_*).
COPY --chown=co2:co2 alembic.ini ./alembic.ini
COPY --chown=co2:co2 migrations ./migrations

# `--no-deps`: phụ thuộc đã cài ở bước 1; `pip check` bắt trường hợp lệch.
RUN pip install --no-deps . && pip check

# API không tải extension lúc phục vụ (tắt autoinstall): cài `spatial` + `httpfs` ngay lúc build.
RUN python -c "from co2.api.lake import install_extensions; install_extensions()"

EXPOSE 8000
CMD ["python", "-m", "co2.api", "--host", "0.0.0.0", "--port", "8000"]
