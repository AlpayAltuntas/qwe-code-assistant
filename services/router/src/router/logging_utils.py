"""Append-only JSONL logging for router decisions and ingestion events.

Scoped as sufficient for single-user audit/debug purposes, not a defense
against a privileged local attacker — see docs/threat-model.md R2.
"""

import hashlib
import json
import re
import threading
import time
from pathlib import Path
from typing import Any

from router.config import LOG_EXCERPT_MAX_CHARS, LOG_KEEP_FILES, LOG_MAX_BYTES, LOGS_DIR

_PII_PATTERNS = [
    re.compile(r"[A-Z]{2}\d{2}[A-Z0-9]{10,30}"),  # IBAN-like
    re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),  # email
    re.compile(r"\b\d{9,15}\b"),  # long numeric IDs (tax/account numbers)
]


def redact(text: str) -> str:
    """Best-effort redaction of common PII shapes before logging an excerpt.

    Defense in depth per docs/threat-model.md I3 — this is not a
    guarantee, just a reduction in what a log leak would expose.
    """
    redacted = text
    for pattern in _PII_PATTERNS:
        redacted = pattern.sub("[redacted]", redacted)
    return redacted


def message_fingerprint(message: str) -> dict[str, Any]:
    """A safe-to-log stand-in for a raw message: hash + short redacted excerpt."""
    digest = hashlib.sha256(message.encode("utf-8")).hexdigest()
    excerpt = redact(message[:LOG_EXCERPT_MAX_CHARS])
    return {
        "sha256": digest,
        "length": len(message),
        "excerpt": excerpt,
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


def log_router_decision(record: dict[str, Any]) -> None:
    append_jsonl("router.jsonl", record)


def log_ingest_event(record: dict[str, Any]) -> None:
    append_jsonl("ingest.jsonl", record)
