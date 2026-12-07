#!/usr/bin/env bash
# Launch ClaimAudit in 100% Local Private Mode using local Ollama (zero cloud APIs).
# Usage: ./scripts/start-local-private.sh [model] [port]
set -euo pipefail

MODEL="${1:-qwen2.5:7b}"
PORT="${2:-8000}"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

echo "==> ClaimAudit Local Private Mode (100% on-device via Ollama)"

if ! command -v ollama >/dev/null 2>&1; then
  echo "Error: ollama not found. Install from https://ollama.com/download or use docker-compose.offline.yml." >&2
  exit 1
fi

if ! curl -sf http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
  echo "Starting local Ollama server..."
  ollama serve >/dev/null 2>&1 &
  sleep 2
fi

if ! ollama list | awk '{print $1}' | grep -qx "$MODEL"; then
  echo "Pulling local model '$MODEL' (one-time download; works fully offline afterward)..."
  ollama pull "$MODEL"
fi

PY="${REPO_ROOT}/.venv/bin/python"
[[ -x "$PY" ]] || PY="python3"

export MOCK_LLM=false
export LLM_BASE_URL="http://127.0.0.1:11434/v1"
export LLM_API_KEY="ollama"
export LLM_MODEL="$MODEL"
export LLM_FALLBACK_API_KEY=""
export OFFLINE_PRIVACY_MODE=true
export DISABLE_URL_FETCH=true
export FEEDBACK_EMIT_STDOUT=false
export FEEDBACK_WEBHOOK_URL=""
export DAILY_LIVE_LIMIT_PER_VISITOR=0
export DAILY_GLOBAL_LIVE_LIMIT=0
export MAX_FILE_MB=50
export MAX_PAGES=50
export MAX_CONCURRENT_VERIFICATIONS=2

echo "Serving ClaimAudit locally at http://127.0.0.1:${PORT} (model: ${MODEL}, outbound URL fetch: DISABLED)"
exec "$PY" -m uvicorn backend.app.main:app --host 127.0.0.1 --port "$PORT"
