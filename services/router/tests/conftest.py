"""Points the token and logs at a temp dir before anything imports them, so
tests never touch this machine's real router state."""

import tempfile
from pathlib import Path

from router import config

_tmp = Path(tempfile.mkdtemp(prefix="router-tests-"))
config.TOKEN_PATH = _tmp / ".router-token"
config.LOGS_DIR = _tmp / "logs"
