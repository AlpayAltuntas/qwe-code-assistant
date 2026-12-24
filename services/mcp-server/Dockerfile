# Runs the MCP server with no network, no writable disk and no privileges —
# see scripts/sandbox-mcp.sh for the flags. Build after `uv run mcp-fetch-schemas`:
# the schemas are copied in, because the container can't download anything.
FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONDONTWRITEBYTECODE=1
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
COPY schemas ./schemas
RUN uv sync --frozen --no-dev
USER 65534:65534
ENTRYPOINT ["/app/.venv/bin/edi-mcp-server"]
