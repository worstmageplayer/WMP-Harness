#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

mkdir -p models data/workspace

echo "Starting llama-server (llama.cpp CUDA) container..."
docker compose up -d llama-server

echo "Launching local host Harness UI..."
"$SCRIPT_DIR/launch.sh" "$@"

WEB_PORT="${WEB_PORT:-$(grep -E '^[[:space:]]*WEB_PORT=' .env 2>/dev/null | tail -n 1 | cut -d= -f2- | tr -d '[:space:]"'\''' || true)}"
LLAMA_PORT="${LLAMA_PORT:-$(grep -E '^[[:space:]]*LLAMA_PORT=' .env 2>/dev/null | tail -n 1 | cut -d= -f2- | tr -d '[:space:]"'\''' || true)}"

echo ""
echo "============================================================"
echo "  WMP Harness UI   : http://127.0.0.1:${WEB_PORT:-3000}"
echo "  OpenAI API       : http://127.0.0.1:${LLAMA_PORT:-8080}/v1"
echo "============================================================"
echo ""
echo "Tip: You can manage llama-server, view live logs, tune settings,"
echo "and monitor system RAM/VRAM directly from the Web UI."
echo ""
