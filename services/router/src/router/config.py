"""Central configuration for the router service.

All values are local-machine defaults; nothing here points off-box.
"""

from pathlib import Path

SERVICE_ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = SERVICE_ROOT.parents[1]
AGENTS_DIR = REPO_ROOT / "agents"
DATA_DIR = SERVICE_ROOT / "data"
STAGING_DIR = DATA_DIR / "staging"
CORPUS_DIR = DATA_DIR / "corpus"
INDEX_PATH = DATA_DIR / "index.sqlite3"
LOGS_DIR = DATA_DIR / "logs"
MANIFEST_PATH = DATA_DIR / "manifest.json"
TOKEN_PATH = SERVICE_ROOT / ".router-token"

OLLAMA_BASE_URL = "http://127.0.0.1:11434"
CHAT_MODEL = "qwen3-coder:30b"
EMBED_MODEL = "nomic-embed-text"
# The same for every call: Ollama reloads the model when it changes.
CONTEXT_TOKENS = 16_384

# Loopback only — see docs/threat-model.md S1/I2.
HOST = "127.0.0.1"
PORT = 8787

# A log file that reaches this size is rotated; the newest few are kept.
LOG_MAX_BYTES = 5_000_000
LOG_KEEP_FILES = 5
