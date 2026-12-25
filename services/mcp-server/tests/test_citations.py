import json

import httpx
import pytest

from mcp_server import citations
from mcp_server.findings import Finding
from mcp_server.formats import FORMATS

CHUNK = {"doc_id": "spec.xsd", "section": "Tax", "sha256": "1", "score": 0.8, "text": "not passed on"}


@pytest.fixture
def router(monkeypatch, tmp_path):
    """A stand-in router: records requests, answers with `reply`."""
    token = tmp_path / "token"
    token.write_text("secret")
    monkeypatch.setattr(citations, "ROUTER_TOKEN_PATH", token)

    class Router:
        requests: list[dict] = []
        reply = httpx.Response(200, json=[CHUNK])

        def handle(self, request):
            self.requests = [*self.requests, json.loads(request.content)]
            return self.reply

    fake = Router()
    client = httpx.Client
    monkeypatch.setattr(
        citations.httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(fake.handle), **kw)
    )
    return fake


def error(code="BR-01", message="tax is missing"):
    return Finding("error", code, message)


def test_each_error_is_looked_up_in_its_own_spec(router):
    result = citations.fetch_citations(
        [error(), Finding("warning", "w", "x"), Finding("info", "ok", "y"), error("not-well-formed")], ("a.xsd",)
    )
    assert router.requests == [{"message": "tax is missing", "domain": "edi", "k": 1, "doc_ids": ["a.xsd"]}]
    assert result == [{"finding": "BR-01", "doc_id": "spec.xsd", "section": "Tax", "sha256": "1", "score": 0.8}]


def test_number_of_lookups_is_capped(router):
    citations.fetch_citations([error()] * 50, ("a.xsd",))
    assert len(router.requests) == citations.MAX_CITED_FINDINGS


def test_weak_matches_are_left_out(router):
    router.reply = httpx.Response(200, json=[{**CHUNK, "score": 0.5}])
    assert citations.fetch_citations([error()], ("a.xsd",)) == []


def test_router_failure_leaves_no_citation(router):
    router.reply = httpx.Response(500)
    assert citations.fetch_citations([error()] * 3, ("a.xsd",)) == []
    assert len(router.requests) == 1  # no point in asking again


def test_x12_has_no_spec_to_cite(router):
    assert citations.fetch_citations([error()], FORMATS["x12"].spec_docs) == []
    assert router.requests == []
