#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

NO_OPEN=0
for arg in "$@"; do
  case "$arg" in
    --no-open)
      NO_OPEN=1
      ;;
  esac
done

mkdir -p models data/workspace

if command -v flock >/dev/null 2>&1; then
  exec 9>"$SCRIPT_DIR/.harness.lock"
  flock 9
else
  exec 9>/dev/null
fi

source "$SCRIPT_DIR/env.sh"
WEB_PORT="$(env_port WEB_PORT 3000)"

VENV_DIR="$SCRIPT_DIR/.venv"
REQ_FILE="$SCRIPT_DIR/harness/requirements.txt"
REQ_HASH_FILE="$VENV_DIR/.requirements.sha256"
PID_FILE="$SCRIPT_DIR/.harness.pid"
LOG_FILE="$SCRIPT_DIR/.harness.log"
URL="http://127.0.0.1:${WEB_PORT}"
STATUS_URL="${URL}/api/compare"

compute_sha256() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" | awk '{print $1}'
  else
    python3 -c 'import hashlib, sys; print(hashlib.sha256(open(sys.argv[1], "rb").read()).hexdigest())' "$1"
  fi
}

is_alive() {
  if command -v curl >/dev/null 2>&1; then
    curl -fsS --max-time 1 "$STATUS_URL" >/dev/null 2>&1
  else
    "$VENV_DIR/bin/python" -c "import urllib.request; urllib.request.urlopen('${STATUS_URL}', timeout=1)" >/dev/null 2>&1
  fi
}

if [[ ! -x "$VENV_DIR/bin/python" ]]; then
  echo "Creating local Python virtual environment in .venv/..."
  python3 -m venv "$VENV_DIR"
fi

CURRENT_HASH="$(compute_sha256 "$REQ_FILE")"
INSTALLED_HASH=""
if [[ -f "$REQ_HASH_FILE" ]]; then
  INSTALLED_HASH="$(cat "$REQ_HASH_FILE" 2>/dev/null || true)"
fi

if [[ ! -x "$VENV_DIR/bin/uvicorn" ]] || [[ "$CURRENT_HASH" != "$INSTALLED_HASH" ]]; then
  echo "Installing harness dependencies into .venv/..."
  "$VENV_DIR/bin/pip" install --quiet --disable-pip-version-check -r "$REQ_FILE"
  printf '%s\n' "$CURRENT_HASH" > "$REQ_HASH_FILE"
fi

if ! is_alive; then
  if [[ -f "$PID_FILE" ]]; then
    OLD_PID="$(cat "$PID_FILE" 2>/dev/null || true)"
    if [[ -n "$OLD_PID" ]] && ! kill -0 "$OLD_PID" 2>/dev/null; then
      rm -f "$PID_FILE"
    fi
  fi

  echo "Starting WMP Harness UI on ${URL}..."
  (
    cd "$SCRIPT_DIR/harness"
    touch "$LOG_FILE" && chmod 600 "$LOG_FILE"
    nohup "$VENV_DIR/bin/uvicorn" app.main:app --host 127.0.0.1 --port "$WEB_PORT" --timeout-graceful-shutdown 3 > "$LOG_FILE" 2>&1 < /dev/null 9>&- &
    echo $! > "$PID_FILE"
  )

  SERVER_PID="$(cat "$PID_FILE")"
  READY=0
  for _ in $(seq 1 80); do
    if is_alive; then
      READY=1
      break
    fi
    if ! kill -0 "$SERVER_PID" 2>/dev/null; then
      echo "Error: WMP Harness exited unexpectedly. Recent logs:" >&2
      tail -n 40 "$LOG_FILE" >&2 || true
      rm -f "$PID_FILE"
      exit 1
    fi
    sleep 0.25
  done

  if [[ "$READY" -ne 1 ]]; then
    echo "Error: WMP Harness did not become ready within 20 seconds. Recent logs:" >&2
    tail -n 40 "$LOG_FILE" >&2 || true
    exit 1
  fi
fi

if [[ "$NO_OPEN" -eq 0 ]] && command -v xdg-open >/dev/null 2>&1; then
  nohup xdg-open "$URL" >/dev/null 2>&1 < /dev/null 9>&- &
fi

echo "WMP Harness UI is running at ${URL}"
