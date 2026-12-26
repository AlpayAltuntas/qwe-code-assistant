"""An agent's own documents: the files in agents/<id>/knowledge/.

They are indexed when they are first searched, and again when they change.
"""

import hashlib
import re
import threading

from router import store
from router.agents import Agent
from router.embeddings import embed
from router.parsing import chunk_text
from router.store import Passage

BATCH = 32
_lock = threading.Lock()


def _sections(text: str) -> list[tuple[str, str]]:
    """Splits at Markdown headings, and long sections further."""
    chunks, heading = [], "start"
    for part in re.split(r"^(#{1,6} .+)$", text, flags=re.MULTILINE):
        if re.match(r"#{1,6} ", part):
            heading = part.lstrip("# ").strip()
        elif part.strip():
            chunks += [(heading, f"{heading}\n{chunk}") for chunk in chunk_text(part)]
    return chunks


def update_index(agent: Agent) -> None:
    """Brings the index in line with the files."""
    if not agent.knowledge_files:
        return
    with _lock:
        indexed = store.documents(agent.knowledge)
        current = {p.name: (p, hashlib.sha256(p.read_bytes()).hexdigest()) for p in agent.knowledge_files if p.exists()}
        for name in indexed.keys() - current.keys():
            store.replace_document(agent.knowledge, name, [], [])
        for name, (path, sha256) in current.items():
            if indexed.get(name) == sha256:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            passages = [Passage(name, sha256, heading, chunk) for heading, chunk in _sections(text)]
            vectors = [v for i in range(0, len(passages), BATCH) for v in embed([p.text for p in passages[i : i + BATCH]])]
            store.replace_document(agent.knowledge, name, passages, vectors)
