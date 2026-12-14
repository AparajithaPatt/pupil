# Pupil backend for Render (or any container host).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    FASTEMBED_CACHE_PATH=/opt/models \
    APP_ENV=production \
    TRANSCRIBE_RECORDINGS=false \
    GRAPH_USE_LLM=false \
    EMBED_THREADS=1 \
    MALLOC_ARENA_MAX=2

WORKDIR /app
COPY requirements-hosted.txt .
RUN pip install -r requirements-hosted.txt

# Bake the embedding model into the image so a cold start doesn't download it.
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5', cache_dir='/opt/models')"

COPY app ./app

# Downloaded course files go here; on a free host this disk is wiped on every restart, which is
# fine: everything needed to teach is in Postgres, and citations fall back to the Canvas link.
RUN mkdir -p /app/data && useradd --create-home pupil && chown -R pupil /app/data /opt/models
USER pupil

EXPOSE 8000
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]
