# Containerized FastAPI backend.
# Python version matches our chosen runtime.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/backend \
    HOME=/home/app \
    XDG_CACHE_HOME=/home/app/.cache \
    HF_HOME=/home/app/.cache/huggingface \
    SENTENCE_TRANSFORMERS_HOME=/home/app/.cache/sentence-transformers \
    TORCH_HOME=/home/app/.cache/torch \
    TOKENIZERS_PARALLELISM=false \
    OMP_NUM_THREADS=2

WORKDIR /app

# Create a non-root service account that owns its cache directory.
RUN groupadd --gid 10001 app \
    && useradd \
        --uid 10001 \
        --gid 10001 \
        --create-home \
        --shell /usr/sbin/nologin \
        app \
    && mkdir -p /home/app/.cache \
    && chown -R app:app /home/app

# Runtime dependencies only. pytest and ruff live in requirements-dev.txt and
# are installed by CI, never by the image that serves traffic.
COPY requirements.txt ./requirements.txt

RUN python -m pip install --no-cache-dir \
    -r requirements.txt \
    && python -m pip check

# Copy only application and migration files.
COPY backend/app ./backend/app
COPY backend/alembic ./backend/alembic
COPY alembic.ini ./alembic.ini

# No application secrets are included in this image.
USER app

EXPOSE 8000

# Liveness only: checks the FastAPI process.
# Database readiness is checked separately (GET /health/db).
HEALTHCHECK --interval=30s \
    --timeout=5s \
    --start-period=60s \
    --retries=3 \
    CMD python -c "from urllib.request import urlopen; urlopen('http://127.0.0.1:8000/health', timeout=3).read()" || exit 1

# One worker is intentional: LangGraph checkpoints and rate-limit counters are
# per process. Set LANGGRAPH_CHECKPOINT_URL before scaling to several workers.
CMD ["python", "-m", "uvicorn", "app.main:app", \
     "--app-dir", "/app/backend", \
     "--host", "0.0.0.0", \
     "--port", "8000", \
     "--workers", "1"]
