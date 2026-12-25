#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

PID_FILE="$SCRIPT_DIR/.harness.pid"

source "$SCRIPT_DIR/env.sh"
SHUTDOWN_URL="http://127.0.0.1:$(env_port WEB_PORT 3000)/api/harness/shutdown"

request_shutdown() {
  if command -v curl >/dev/null 2>&1; then
    curl -fsS --max-time 40 -X POST "$SHUTDOWN_URL" >/dev/null 2>&1
  else
    "$SCRIPT_DIR/.venv/bin/python" -c "import urllib.request; urllib.request.urlopen(urllib.request.Request('${SHUTDOWN_URL}', method='POST'), timeout=40)" >/dev/null 2>&1
  fi
}

wait_for_exit() {
  for _ in $(seq 1 "$1"); do
    kill -0 "$HARNESS_PID" 2>/dev/null || return 0
    sleep 0.15
  done
  return 1
}

if [[ -f "$PID_FILE" ]]; then
  HARNESS_PID="$(cat "$PID_FILE" 2>/dev/null || true)"
  if [[ -n "$HARNESS_PID" ]] && kill -0 "$HARNESS_PID" 2>/dev/null; then
    echo "Stopping host WMP Harness (PID ${HARNESS_PID})..."
    if ! request_shutdown || ! wait_for_exit 70; then
      kill -TERM "$HARNESS_PID" 2>/dev/null || true
      wait_for_exit 100 || kill -KILL "$HARNESS_PID" 2>/dev/null || true
    fi
  fi
  rm -f "$PID_FILE"
fi

if ! command -v docker >/dev/null 2>&1; then
  echo "Stopped the harness. Docker isn't installed, so there is no llama-server to stop."
  exit 0
fi

echo "Stopping llama-server (llama.cpp CUDA) container..."
if ! docker compose down; then
  echo "Error: llama-server could not be stopped and may still use VRAM and RAM." >&2
  exit 1
fi

echo "Stopped. All VRAM and RAM have been freed."
