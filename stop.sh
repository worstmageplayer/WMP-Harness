#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

PID_FILE="$SCRIPT_DIR/.harness.pid"

if [[ -f "$PID_FILE" ]]; then
  HARNESS_PID="$(cat "$PID_FILE" 2>/dev/null || true)"
  if [[ -n "$HARNESS_PID" ]] && kill -0 "$HARNESS_PID" 2>/dev/null; then
    echo "Stopping host WMP Harness (PID ${HARNESS_PID})..."
    kill -TERM "$HARNESS_PID" 2>/dev/null || true
    for _ in $(seq 1 20); do
      if ! kill -0 "$HARNESS_PID" 2>/dev/null; then
        break
      fi
      sleep 0.15
    done
    if kill -0 "$HARNESS_PID" 2>/dev/null; then
      kill -KILL "$HARNESS_PID" 2>/dev/null || true
    fi
  fi
  rm -f "$PID_FILE"
fi

echo "Stopping llama-server (llama.cpp CUDA) container..."
if command -v docker >/dev/null 2>&1; then
  docker compose down || true
fi

echo "Stopped. All VRAM and RAM have been freed."
