# =============================================================================
# Stage 1: Build Vite + React + TypeScript + Tailwind static frontend bundle
# =============================================================================
FROM node:20-alpine AS frontend-builder

WORKDIR /app/frontend

COPY frontend/package.json frontend/package-lock.json* ./
RUN npm ci --no-audit --no-fund

COPY frontend/ ./
RUN npm run build


# =============================================================================
# Stage 2: Single-service FastAPI + PyMuPDF runtime serving API + static SPA
# =============================================================================
FROM python:3.12-slim AS runtime

# Default to zero-credit mock demo mode out of the box.
# Override with -e MOCK_LLM=false -e LLM_API_KEY=... for live LLM verification.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PORT=8000 \
    MOCK_LLM=true

WORKDIR /app

# Install Tesseract OCR (English + Simplified Chinese) for scanned PDF & camera photo fallback
RUN apt-get update && \
    apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng tesseract-ocr-chi-sim && \
    rm -rf /var/lib/apt/lists/*

# Install Python backend dependencies
COPY backend/requirements.txt ./backend/requirements.txt
RUN pip install --upgrade pip && \
    pip install -r ./backend/requirements.txt

# Copy backend source, reproducible benchmark artifacts & compiled frontend static assets
COPY backend/ ./backend/
COPY eval/datasets/benchmark_results.json eval/datasets/manifest.json ./eval/datasets/
COPY --from=frontend-builder /app/frontend/dist ./frontend/dist

# Pre-generate the 3 deterministic synthetic sample PDFs into the image
RUN python -m backend.app.samples

# Run as a non-root user for production container hygiene
RUN useradd --create-home --shell /bin/bash appuser && \
    chown -R appuser:appuser /app
USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", \"8000\")}/api/health')" || exit 1

# Single-command startup honoring Render / Railway / Fly.io $PORT
CMD ["sh", "-c", "uvicorn backend.app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
