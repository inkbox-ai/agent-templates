#!/usr/bin/env bash
# (Re)start the bridge in the background. Logs: bridge.log, pid: bridge.pid.
set -euo pipefail
cd "$(dirname "$0")"
[ -f .env ] || { echo "No .env yet; run: uv run setup" >&2; exit 1; }
./stop.sh
setsid nohup uv run --frozen serve > bridge.log 2>&1 < /dev/null &
echo $! > bridge.pid
echo "bridge started (pid $(cat bridge.pid)); logs: $(pwd)/bridge.log"
