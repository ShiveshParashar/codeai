# CodeMind AI: one image that serves the API and the built React UI.
#   docker build -t codemind-ai .
#   docker run -p 8000:8000 -e GROQ_API_KEY=... codemind-ai

# ---- 1. build the frontend ----------------------------------------------------------
FROM node:20-slim AS frontend
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# ---- 2. the app ---------------------------------------------------------------------
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    HF_HOME=/opt/hf-cache \
    TOKENIZERS_PARALLELISM=false

# git: repositories are cloned with GitPython
RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# CPU-only PyTorch comes from the extra index line at the top of requirements.txt
COPY requirements.txt ./
RUN pip install -r requirements.txt

# Bake the embedding model into the image so the first request is not a 90 MB download.
RUN python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('all-MiniLM-L6-v2')"

COPY app/ ./app/
COPY --from=frontend /frontend/dist ./frontend/dist

# Clones, the vector index and repo profiles are created at runtime, relative to /app.
RUN useradd --create-home appuser \
    && mkdir -p repositories chroma_db repo_profiles \
    && chown -R appuser:appuser /app /opt/hf-cache
USER appuser

EXPOSE 8000
# Render (and most hosts) provide $PORT; default to 8000 locally.
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
