# syntax=docker/dockerfile:1
FROM python:3.13-slim-bookworm AS dependencies
WORKDIR /build
RUN apt-get update && apt-get install -y --no-install-recommends build-essential libjpeg62-turbo-dev zlib1g-dev libfreetype6-dev libwebp-dev libtiff-dev libopenjp2-7-dev liblcms2-dev && rm -rf /var/lib/apt/lists/*
COPY backend/requirements.txt .
RUN python -m venv /opt/venv && \
    /opt/venv/bin/pip install --no-cache-dir -r requirements.txt && \
    /opt/venv/bin/pip check

FROM python:3.13-slim-bookworm
ENV PATH="/opt/venv/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    ENVIRONMENT=production LOAN_STORAGE_DIR=/app/storage HOME=/tmp XDG_CACHE_HOME=/tmp/cache \
    OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 \
    PORT=8080 WEB_CONCURRENCY=1 KEEP_ALIVE_TIMEOUT=75
RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates libgomp1 tesseract-ocr tesseract-ocr-eng libjpeg62-turbo libfreetype6 libwebp7 libwebpmux3 libwebpdemux2 libtiff6 libopenjp2-7 liblcms2-2 && \
    rm -rf /var/lib/apt/lists/* && \
    groupadd --gid 10001 loan && useradd --uid 10001 --gid 10001 --no-create-home --home-dir /tmp loan && \
    install -d -m 0770 -o 10001 -g 10001 /app/storage
COPY --from=dependencies /opt/venv /opt/venv
WORKDIR /app/backend
COPY database/migrations/repayment_receipts.sql /app/database/migrations/
COPY backend/ ./
USER 10001:10001
RUN python -c "from pathlib import Path; import joblib; [joblib.load(Path('app/ml/artifacts') / ('loan_' + name + '.joblib')) for name in ('model', 'encoders', 'scaler')]"
EXPOSE 8080
HEALTHCHECK --interval=20s --timeout=6s --start-period=60s --retries=3 \
    CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:'+os.environ['PORT']+'/readyz',timeout=4).close()"
# FastAPI startup runs the locked schema migrations. To run separately before rollout:
# docker compose run --rm api python scripts/migrate.py
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port \"$PORT\" --workers \"$WEB_CONCURRENCY\" --root-path /api --proxy-headers --no-access-log --timeout-keep-alive \"$KEEP_ALIVE_TIMEOUT\""]
