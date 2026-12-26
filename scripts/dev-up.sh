#!/usr/bin/env bash
# Starts everything the assistant needs and stops it again on Ctrl-C:
# Ollama, the EDI router, the web API and the web app.
#
#   scripts/dev-up.sh             the built web app (with its strict CSP)
#   scripts/dev-up.sh --dev       the web app with hot reload
#   scripts/dev-up.sh --no-web    only what the VS Code assistant needs
#   scripts/dev-up.sh --sandbox   run the web API's EDI tools in Docker
#
# Services that are already running are left alone, and aren't stopped on exit.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
LOGS="$ROOT/.logs"
WEB=1 MODE=preview
for arg in "$@"; do
  case "$arg" in
    --dev) MODE=dev ;;
    --no-web) WEB=0 ;;
    --sandbox) export MCP_SANDBOX=docker ;;
    *) sed -n '2,11s/^# \{0,1\}//p' "$0"; exit 2 ;;
  esac
done

PIDS=()
stop() {
  trap - EXIT INT TERM
  [ ${#PIDS[@]} -eq 0 ] || { echo; echo "Stopping…"; kill "${PIDS[@]}" 2>/dev/null || true; wait 2>/dev/null || true; }
}
trap stop EXIT
trap 'exit 130' INT TERM

fail() { echo "error: $*" >&2; exit 1; }
responds() { curl -fsS -m 2 -o /dev/null "$1" 2>/dev/null; }

# start <name> <health url> <directory> <command...>
start() {
  local name=$1 url=$2 dir=$3
  shift 3
  if responds "$url"; then echo "  $name: already running"; return; fi
  (cd "$dir" && exec "$@") >"$LOGS/$name.log" 2>&1 &
  local pid=$!
  PIDS+=("$pid")
  for _ in $(seq 1 60); do
    if responds "$url"; then echo "  $name: ready"; return; fi
    kill -0 "$pid" 2>/dev/null || { tail -n 15 "$LOGS/$name.log" >&2; fail "$name stopped, see $LOGS/$name.log"; }
    sleep 0.5
  done
  fail "$name did not respond at $url, see $LOGS/$name.log"
}

for tool in ollama uv; do
  command -v "$tool" >/dev/null || fail "$tool is missing, run scripts/setup.sh first"
done
if [ "$WEB" = 1 ]; then
  [ -d "$ROOT/services/web-api/node_modules" ] && [ -d "$ROOT/apps/web/node_modules" ] || fail "run scripts/setup.sh first"
  [ -f "$ROOT/services/web-api/.env" ] || fail "services/web-api/.env is missing, see services/web-api/README.md (or use --no-web)"
fi
if [ "${MCP_SANDBOX:-}" = docker ]; then
  docker image inspect qwe-edi-mcp:local >/dev/null 2>&1 || "$ROOT/scripts/sandbox-mcp.sh" --build
fi

mkdir -p "$LOGS"
echo "Starting (logs in $LOGS)"
start ollama http://127.0.0.1:11434/ "$ROOT" ollama serve
if [ ! -f "$ROOT/services/router/data/index.sqlite3" ]; then
  echo "  building the EDI spec index (first run only)"
  (cd "$ROOT/services/router" &&
    if [ ! -f data/manifest.json ]; then uv run router-ingest fetch && uv run router-ingest promote --all; fi &&
    uv run router-ingest index) >"$LOGS/ingest.log" 2>&1 || fail "indexing failed, see $LOGS/ingest.log"
fi
start router http://127.0.0.1:8787/health "$ROOT/services/router" .venv/bin/router-serve

if [ "$WEB" = 1 ]; then
  start web-api http://127.0.0.1:8788/health "$ROOT/services/web-api" node --import tsx src/server.ts
  if [ "$MODE" = preview ]; then
    (cd "$ROOT/apps/web" && npm run -s build) >"$LOGS/web-build.log" 2>&1 || fail "web build failed, see $LOGS/web-build.log"
    start web http://127.0.0.1:5173/ "$ROOT/apps/web" node_modules/.bin/vite preview
  else
    start web http://127.0.0.1:5173/ "$ROOT/apps/web" node_modules/.bin/vite
  fi
  echo "Web app: http://127.0.0.1:5173"
fi
echo "Ready. Press Ctrl-C to stop."
if [ ${#PIDS[@]} -gt 0 ]; then
  while true; do
    for pid in "${PIDS[@]}"; do kill -0 "$pid" 2>/dev/null || fail "a service stopped unexpectedly, see $LOGS"; done
    sleep 2
  done
fi
