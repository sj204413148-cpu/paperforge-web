FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY pyproject.toml README.md LICENSE alembic.ini ./
COPY src ./src
COPY migrations ./migrations
COPY web ./web
COPY data/templates ./data/templates

RUN pip install --upgrade pip && pip install . \
    && useradd -m -u 10001 paperforge \
    && mkdir -p /app/data/uploads /app/data/exports /app/data/templates \
    && chown -R paperforge:paperforge /app

USER paperforge

EXPOSE 8848

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8848/api/v1/health || exit 1

CMD ["sh", "-c", "alembic upgrade head && uvicorn paperforge.api:app --host 0.0.0.0 --port 8848 --workers 2 --proxy-headers --forwarded-allow-ips='*'"]
