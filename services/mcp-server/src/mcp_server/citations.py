"""Spec references for validation errors, from the router's /retrieve
endpoint. This service has no copy of the spec corpus and never makes a
reference up (docs/threat-model.md E3).

Each error is looked up by its own message, in its own format's spec. The
invoice itself is never sent. If the router isn't running, or nothing matches
well, there is simply no citation: the verdict doesn't depend on them.
"""

import httpx

from mcp_server.config import ROUTER_BASE_URL, ROUTER_TOKEN_PATH
from mcp_server.findings import Finding

MAX_CITED_FINDINGS = 5
MIN_SCORE = 0.65  # below this, matches are mostly unrelated

# About the file or this installation, not about anything in a spec.
_NOT_IN_SPEC = {"not-well-formed", "unreadable-pdf", "rules-not-installed"}


def _token() -> str | None:
    if not ROUTER_TOKEN_PATH.exists():
        return None
    return ROUTER_TOKEN_PATH.read_text().strip()


def fetch_citations(findings: list[Finding], spec_docs: tuple[str, ...]) -> list[dict]:
    """At most one citation per error, for the first few errors."""
    errors = [f for f in findings if f.level == "error" and f.code not in _NOT_IN_SPEC]
    token = _token()
    if not errors or not spec_docs or not token:
        return []

    citations = []
    try:
        with httpx.Client(headers={"Authorization": f"Bearer {token}"}, timeout=10.0) as client:
            for finding in errors[:MAX_CITED_FINDINGS]:
                response = client.post(
                    f"{ROUTER_BASE_URL}/retrieve",
                    json={"message": finding.message, "domain": "edi", "k": 1, "doc_ids": list(spec_docs)},
                )
                response.raise_for_status()
                citations += [
                    {
                        "finding": finding.code,
                        "doc_id": chunk["doc_id"],
                        "section": chunk["section"],
                        "sha256": chunk["sha256"],
                        "score": chunk["score"],
                    }
                    for chunk in response.json()
                    if chunk["score"] >= MIN_SCORE
                ]
    except httpx.HTTPError:
        pass  # keep what we have
    return citations
