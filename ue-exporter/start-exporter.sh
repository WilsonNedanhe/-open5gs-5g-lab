#!/usr/bin/env bash
set -u

APP_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PYTHON_BIN="${PYTHON_BIN:-/usr/bin/python3}"
PORT="${UE_EXPORTER_PORT:-9100}"
PID_FILE="$APP_DIR/exporter.pid"
LOG_FILE="$APP_DIR/exporter.log"

if [[ -f "$PID_FILE" ]]; then
    pid="$(cat "$PID_FILE" 2>/dev/null || true)"
    if [[ "$pid" =~ ^[0-9]+$ ]] &&
       kill -0 "$pid" 2>/dev/null &&
       ps -p "$pid" -o args= 2>/dev/null | grep -Fq "$APP_DIR/exporter.py"; then
        exit 0
    fi
    rm -f "$PID_FILE"
fi

if command -v ss >/dev/null 2>&1 &&
   ss -ltn 2>/dev/null | grep -Eq "127\.0\.0\.1:${PORT}[[:space:]]|\[::1\]:${PORT}[[:space:]]"; then
    exit 0
fi

nohup "$PYTHON_BIN" "$APP_DIR/exporter.py" >> "$LOG_FILE" 2>&1 &
pid=$!
echo "$pid" > "$PID_FILE"

sleep 0.2
if ! kill -0 "$pid" 2>/dev/null; then
    rm -f "$PID_FILE"
    exit 1
fi
