FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

WORKDIR /app

# Install curl and system libraries for geospatial processing
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    libexpat1 \
    libgomp1 \
    && rm -rf /var/lib/apt/lists/*

# Install Python requirements
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Hoc sau (PyTorch CPU + PyPOTS) cho phan he Xu ly du lieu.
# Tat bang: docker compose build --build-arg INSTALL_DL=false co2-service  (khi do BRITS/SAITS/ResMLP/FT bi an)
ARG INSTALL_DL=true
COPY requirements-dl.txt .
RUN if [ "$INSTALL_DL" = "true" ]; then \
        pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu && \
        pip install --no-cache-dir -r requirements-dl.txt ; \
    fi

# Copy application source
COPY . .

EXPOSE 8001

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD curl -f http://localhost:8001/api/co2/health || exit 1

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8001", "--reload"]
