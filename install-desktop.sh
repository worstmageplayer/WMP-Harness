#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
DESKTOP_FILE="$APP_DIR/wmp-harness.desktop"
ICON_PATH="$REPO_DIR/harness/app/static/icon.svg"
LAUNCH_PATH="$REPO_DIR/launch.sh"

chmod +x "$LAUNCH_PATH" "$REPO_DIR/start.sh" "$REPO_DIR/stop.sh" "$REPO_DIR/uninstall.sh" 2>/dev/null || true
mkdir -p "$APP_DIR"

if [[ "$LAUNCH_PATH" == *" "* ]]; then
  EXEC_LINE="\"${LAUNCH_PATH}\""
else
  EXEC_LINE="${LAUNCH_PATH}"
fi

cat > "$DESKTOP_FILE" <<EOF
[Desktop Entry]
Version=1.0
Type=Application
Name=WMP Harness
Comment=Local LLM Agent Harness, Proposal Sandbox & Linux System Monitor
Exec=${EXEC_LINE}
Path=${REPO_DIR}
Icon=${ICON_PATH}
Terminal=false
Categories=Utility;Development;
StartupNotify=true
EOF

chmod 644 "$DESKTOP_FILE"

if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "$APP_DIR" >/dev/null 2>&1 || true
fi

echo "Installed desktop launcher: ${DESKTOP_FILE}"
echo "You can now launch 'WMP Harness' directly from your desktop application launcher."
echo "Zero-residue guarantee: no systemd daemon or global Python packages were installed."
