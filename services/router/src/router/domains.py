"""Domain registry for the router cascade.

Used by the /context endpoint behind Continue's "@EDI Router". The chat
endpoint picks its agent in assistant.py.
"""

import re
from dataclasses import dataclass, field

from router.agents import AGENTS


@dataclass(frozen=True)
class DomainConfig:
    id: str
    display_name: str
    # Regexes distinctive enough that a single match is a strong signal
    # on its own (e.g. an EDIFACT segment token like "BGM+380").
    strong_patterns: list[re.Pattern] = field(default_factory=list)
    # Plain keywords that are suggestive but not conclusive alone —
    # trigger Stage 1 (embedding similarity) rather than an immediate
    # activation.
    weak_keywords: list[str] = field(default_factory=list)
    vector_collection: str = ""
    stage1_similarity_threshold: float = 0.55
    stage2_confidence_threshold: float = 0.65

    def __post_init__(self) -> None:
        # Word-boundary compiled forms of weak_keywords, built once so
        # cascade._stage0 never does a naive substring `in` check (which
        # would false-match "edi" inside "edit"/"immediately", "ubl"
        # inside "public"/"republic", etc.)
        object.__setattr__(
            self,
            "_weak_keyword_patterns",
            [
                (kw, re.compile(r"\b" + re.escape(kw) + r"\b", re.IGNORECASE))
                for kw in self.weak_keywords
            ],
        )


# Fields come from the agent folders (agents/<id>/agent.yaml).
DOMAINS: dict[str, DomainConfig] = {
    agent.id: DomainConfig(
        id=agent.id,
        display_name=agent.name,
        strong_patterns=agent.patterns,
        weak_keywords=agent.keywords,
        vector_collection=agent.knowledge,
        stage1_similarity_threshold=0.55,
        stage2_confidence_threshold=0.5,
    )
    for agent in AGENTS.values()
    if agent.knowledge
}


def all_domains() -> list[DomainConfig]:
    return list(DOMAINS.values())
