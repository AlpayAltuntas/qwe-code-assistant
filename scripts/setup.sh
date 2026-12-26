#!/usr/bin/env bash
set -euo pipefail

echo "==> Checking Homebrew"
command -v brew >/dev/null || { echo "Homebrew is required: https://brew.sh"; exit 1; }

echo "==> Ensuring Ollama is installed"
brew list ollama >/dev/null 2>&1 || brew install ollama

echo "==> Ensuring VS Code is installed"
# Check if VS Code is installed, and install it if not
command -v code >/dev/null || brew install visual-studio-code
brew list --cask visual-studio-code >/dev/null 2>&1 || brew install --cask visual-studio-code

echo "==> Starting Ollama"
brew services start ollama >/dev/null

echo "==> Waiting for Ollama to respond on 127.0.0.1:11434"
for _ in $(seq 1 30); do
  curl -s 127.0.0.1:11434 >/dev/null 2>&1 && break
  sleep 1
done

echo "==> Pulling qwen3-coder:30b (this is a large download)"
ollama pull qwen3-coder:30b

echo "==> Pulling nomic-embed-text (for the RAG grounding layer)"
ollama pull nomic-embed-text

echo "==> Installing Continue.dev VS Code extension"
code --install-extension continue.continue

echo "==> Checking uv and Node.js"
command -v uv >/dev/null || brew install uv
command -v npm >/dev/null || brew install node

PROJECT_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ROUTER_DIR="$PROJECT_ROOT/services/router"
MCP_DIR="$PROJECT_ROOT/services/mcp-server"

echo "==> Syncing router service dependencies"
(cd "$ROUTER_DIR" && uv sync)

echo "==> Generating router auth token (if not already present)"
ROUTER_TOKEN=$(cd "$ROUTER_DIR" && uv run python -c "from router.auth import ensure_token; print(ensure_token())")

echo "==> Syncing MCP server dependencies"
(cd "$MCP_DIR" && uv sync)

echo "==> Fetching the validation schemas and rules (if not already present)"
[ -f "$MCP_DIR/schemas/ubl-tr/schematron/UBL-TR_Main_Schematron.xml" ] || (cd "$MCP_DIR" && uv run mcp-fetch-schemas)

echo "==> Installing web app dependencies"
(cd "$PROJECT_ROOT/services/web-api" && npm ci --no-audit --no-fund)
(cd "$PROJECT_ROOT/apps/web" && npm ci --no-audit --no-fund)

echo "==> Installing Continue.dev config"
CONTINUE_CONFIG="$HOME/.continue/config.yaml"
mkdir -p "$HOME/.continue"
NEW_CONFIG="$(sed "s/__ROUTER_TOKEN__/$ROUTER_TOKEN/" "$PROJECT_ROOT/apps/vscode-config/config.yaml")"
if [ -f "$CONTINUE_CONFIG" ] && [ "$(cat "$CONTINUE_CONFIG")" != "$NEW_CONFIG" ]; then
  BACKUP="$CONTINUE_CONFIG.$(date +%Y%m%d%H%M%S).bak"
  cp -p "$CONTINUE_CONFIG" "$BACKUP"
  echo "    previous config saved as $BACKUP"
fi
printf '%s\n' "$NEW_CONFIG" > "$CONTINUE_CONFIG"
chmod 600 "$CONTINUE_CONFIG" # contains the token

echo "==> Done."
echo "Next:"
echo "  1. For the web app, set up its database once: services/web-api/README.md"
echo "  2. Start everything: scripts/dev-up.sh"
