"""Points the token, logs and agents at a temp dir before anything imports them, so
tests never touch this machine's real router state."""

import shutil
import tempfile
from pathlib import Path

from router import config

_tmp = Path(tempfile.mkdtemp(prefix="router-tests-"))
config.TOKEN_PATH = _tmp / ".router-token"
config.LOGS_DIR = _tmp / "logs"

# Without this machine's private agents.
_agents = _tmp / "agents"
shutil.copytree(config.AGENTS_DIR, _agents, ignore=shutil.ignore_patterns("local-*"))
config.AGENTS_DIR = _agents
