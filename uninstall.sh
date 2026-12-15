#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO_DIR"

APP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
DESKTOP_FILE="$APP_DIR/wmp-harness.desktop"

echo "Stopping WMP Harness and llama-server..."
if [[ -x "$REPO_DIR/stop.sh" ]]; then
  "$REPO_DIR/stop.sh"
else
  if [[ -f "$REPO_DIR/.harness.pid" ]]; then
    HARNESS_PID="$(cat "$REPO_DIR/.harness.pid" 2>/dev/null || true)"
    if [[ -n "$HARNESS_PID" ]] && kill -0 "$HARNESS_PID" 2>/dev/null; then
      kill -TERM "$HARNESS_PID" 2>/dev/null || true
    fi
    rm -f "$REPO_DIR/.harness.pid"
  fi
  if command -v docker >/dev/null 2>&1; then
    docker compose down || true
  fi
fi

if [[ -f "$DESKTOP_FILE" ]]; then
  rm -f "$DESKTOP_FILE"
  echo "Removed desktop launcher: ${DESKTOP_FILE}"
  if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$APP_DIR" >/dev/null 2>&1 || true
  fi
else
  echo "Desktop launcher not present (${DESKTOP_FILE})."
fi

echo ""
echo "Uninstall complete."
echo "No systemd services, autostart entries, or global Python packages were installed."
echo "Deleting this directory (${REPO_DIR}) will leave zero residue on your system."
