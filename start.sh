#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

mkdir -p models data/workspace

echo "Launching local host Harness UI..."
"$SCRIPT_DIR/launch.sh" "$@"

echo "Starting llama-server (llama.cpp CUDA) container..."
(cd harness && ../.venv/bin/python -c "from app.docker_control import ensure_api_key; ensure_api_key()")
docker compose up -d llama-server

env_value() {
  grep -E "^[[:space:]]*$1=" .env 2>/dev/null | tail -n 1 | cut -d= -f2- | tr -d '[:space:]"'\''' || true
}

WEB_PORT="${WEB_PORT:-$(env_value WEB_PORT)}"
LLAMA_PORT="${LLAMA_PORT:-$(env_value LLAMA_PORT)}"

echo ""
echo "============================================================"
echo "  WMP Harness UI   : http://127.0.0.1:${WEB_PORT:-3000}"
echo "  OpenAI API       : http://127.0.0.1:${LLAMA_PORT:-8080}/v1"
echo "  API key          : Model tab > API > Copy key"
echo "============================================================"
echo ""
echo "Tip: You can manage llama-server, view live logs, tune settings,"
echo "and monitor system RAM/VRAM directly from the Web UI."
echo ""
