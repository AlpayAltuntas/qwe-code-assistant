"""Append-only JSONL logging for router decisions and ingestion events.

Scoped as sufficient for single-user audit/debug purposes, not a defense
against a privileged local attacker — see docs/threat-model.md R2.
"""

import hashlib
import json
import threading
import time
from pathlib import Path
from typing import Any

from router.config import LOG_KEEP_FILES, LOG_MAX_BYTES, LOGS_DIR


def message_fingerprint(message: str) -> dict[str, Any]:
    """What the log keeps of a message: enough to correlate entries, none of
    its text. A message can be, or contain, someone's invoice."""
    return {
        "sha256": hashlib.sha256(message.encode("utf-8")).hexdigest(),
        "length": len(message),
    }


_write_lock = threading.Lock()  # requests are served from a thread pool


def _rotate(path: Path) -> None:
    """router.jsonl -> router.jsonl.1 -> ... -> router.jsonl.5, then dropped."""
    if not path.exists() or path.stat().st_size < LOG_MAX_BYTES:
        return
    for number in range(LOG_KEEP_FILES - 1, 0, -1):
        older = path.with_name(f"{path.name}.{number}")
        if older.exists():
            older.replace(path.with_name(f"{path.name}.{number + 1}"))
    path.replace(path.with_name(f"{path.name}.1"))


def append_jsonl(filename: str, record: dict[str, Any]) -> None:
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    path: Path = LOGS_DIR / filename
    record = {"ts": time.time(), **record}
    line = json.dumps(record, ensure_ascii=False) + "\n"
    with _write_lock:
        _rotate(path)
        with path.open("a", encoding="utf-8") as f:
            f.write(line)


def log_chat(record: dict[str, Any]) -> None:
    append_jsonl("chat.jsonl", record)


def log_router_decision(record: dict[str, Any]) -> None:
    append_jsonl("router.jsonl", record)


def log_ingest_event(record: dict[str, Any]) -> None:
    append_jsonl("ingest.jsonl", record)
