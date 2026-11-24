#!/usr/bin/env bash
# Stop the bridge started by restart.sh (its whole process group, including mcp-remote).
cd "$(dirname "$0")"
[ -f bridge.pid ] || exit 0
pid=$(cat bridge.pid)
if kill -0 "$pid" 2>/dev/null; then
  kill -- -"$pid" 2>/dev/null || kill "$pid" 2>/dev/null
  for _ in $(seq 1 20); do kill -0 "$pid" 2>/dev/null || break; sleep 0.25; done
fi
rm -f bridge.pid
