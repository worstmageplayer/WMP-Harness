#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO_DIR"

APP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
DESKTOP_FILE="$APP_DIR/wmp-harness.desktop"

echo "Stopping WMP Harness and llama-server..."
bash "$REPO_DIR/stop.sh" || STOP_FAILED=1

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
if [[ -n "${STOP_FAILED:-}" ]]; then
  echo "Error: the desktop launcher is gone, but llama-server could not be stopped." >&2
  exit 1
fi
echo "Uninstall complete."
echo "No systemd services, autostart entries, or global Python packages were installed."
echo "Deleting this directory (${REPO_DIR}) will leave zero residue on your system."
