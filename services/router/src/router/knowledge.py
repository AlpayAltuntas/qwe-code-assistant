"""An agent's own documents: the files in agents/<id>/knowledge/.

They are indexed when they are first searched, and again when they change.
"""

import hashlib
import re
import threading

from router.agents import Agent
from router.embeddings import embed
from router.parsing import chunk_text
from router.vectorstore import get_collection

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
        collection = get_collection(agent.knowledge)
        indexed = {(m["source_doc"], m["sha256"]) for m in collection.get(include=["metadatas"])["metadatas"]}
        current = {}
        for path in agent.knowledge_files:
            if path.exists():
                current[(path.name, hashlib.sha256(path.read_bytes()).hexdigest())] = path
        for name, sha256 in indexed - current.keys():
            collection.delete(where={"$and": [{"source_doc": name}, {"sha256": sha256}]})
        for name, sha256 in current.keys() - indexed:
            sections = _sections(current[(name, sha256)].read_text(encoding="utf-8", errors="replace"))
            texts = [text for _, text in sections]
            vectors = [v for i in range(0, len(texts), BATCH) for v in embed(texts[i : i + BATCH])]
            if texts:  # in one go, so that a file is either indexed completely or not at all
                collection.add(
                    ids=[f"{name}:{sha256[:16]}:{i}" for i in range(len(texts))],
                    embeddings=vectors,
                    documents=texts,
                    metadatas=[{"source_doc": name, "sha256": sha256, "section": heading} for heading, _ in sections],
                )
