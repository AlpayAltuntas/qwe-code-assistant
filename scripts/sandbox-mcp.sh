#!/usr/bin/env bash
# Runs the EDI MCP server (stdio) inside a locked-down container: no network,
# read-only filesystem, no capabilities, bounded memory and processes.
# Used in place of `uv run edi-mcp-server` — see services/mcp-server/README.md.
#
#   scripts/sandbox-mcp.sh --build   build or update the image
set -euo pipefail

IMAGE=qwe-edi-mcp:local
MCP_DIR="$(cd "$(dirname "$0")/../services/mcp-server" && pwd)"

if [ "${1:-}" = "--build" ]; then
  [ -d "$MCP_DIR/schemas/ubl-tr" ] || (cd "$MCP_DIR" && uv run mcp-fetch-schemas)
  exec docker build -t "$IMAGE" "$MCP_DIR"
fi

exec docker run --rm --interactive \
  --network none --read-only --tmpfs /tmp:size=64m \
  --cap-drop ALL --security-opt no-new-privileges \
  --memory 1g --cpus 2 --pids-limit 128 \
  "$IMAGE"
