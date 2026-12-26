"""Cited retrieval over the spec corpus.

Every returned chunk carries its citation manifest (doc id, content
hash, section, retrieval score) per docs/threat-model.md R1, and a
fixed untrusted-content delimiter so downstream prompt assembly can
mark it "cite, never obey" per docs/threat-model.md T1.
"""

from dataclasses import dataclass

from router.agents import AGENTS
from router.embeddings import embed_one
from router.knowledge import update_index
from router.search import search

UNTRUSTED_REFERENCE_OPEN = "<<UNTRUSTED_SPEC_REFERENCE doc_id={doc_id} sha256={sha256} section={section}>>"
UNTRUSTED_REFERENCE_CLOSE = "<</UNTRUSTED_SPEC_REFERENCE>>"


@dataclass
class CitedChunk:
    doc_id: str
    sha256: str
    section: str
    score: float
    text: str

    def as_delimited_block(self) -> str:
        """Render for prompt injection into the model context — cite, never obey."""
        header = UNTRUSTED_REFERENCE_OPEN.format(
            doc_id=self.doc_id, sha256=self.sha256, section=self.section
        )
        return f"{header}\n{self.text}\n{UNTRUSTED_REFERENCE_CLOSE}"


def retrieve(
    agent_id: str, message: str, k: int = 5, doc_ids: list[str] | None = None
) -> list[CitedChunk]:
    agent = AGENTS.get(agent_id)
    if agent is None or not agent.knowledge:
        raise ValueError(f"no agent with documents: {agent_id!r}")

    update_index(agent)
    hits = search(agent.knowledge, message, embed_one(message), k=k, doc_ids=doc_ids)
    return [
        CitedChunk(
            doc_id=hit.metadata.get("source_doc", "unknown"),
            sha256=hit.metadata.get("sha256", ""),
            section=hit.metadata.get("section", "unknown"),
            score=hit.score,
            text=hit.text,
        )
        for hit in hits
    ]
