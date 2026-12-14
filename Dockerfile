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
    TOKENIZERS_PARALLELISM=false

# git: repositories are cloned with GitPython
RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt ./
RUN pip install -r requirements.txt

COPY app/ ./app/
COPY --from=frontend /frontend/dist ./frontend/dist

# Clones, the vector index and repo profiles are created at runtime, relative to /app.
RUN useradd --create-home appuser \
    && mkdir -p repositories chroma_db repo_profiles \
    && chown -R appuser:appuser /app
USER appuser

# Bake the ONNX embedding model into the image (cached in appuser's home) so the first
# request is not a download.
RUN python -c "from chromadb.utils.embedding_functions import ONNXMiniLM_L6_V2; ONNXMiniLM_L6_V2()(['warm'])"

EXPOSE 8000
# Render (and most hosts) provide $PORT; default to 8000 locally.
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
