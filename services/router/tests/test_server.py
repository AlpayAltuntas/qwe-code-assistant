import json

import pytest
from fastapi.testclient import TestClient

from router import config, server
from router.retrieval import CitedChunk

CHUNK = CitedChunk(doc_id="spec.html", sha256="abc", section="BGM", score=0.9, text="spec text")


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(server, "retrieve", lambda domain, message, k=5: [CHUNK])
    token = config.TOKEN_PATH.read_text()
    return TestClient(server.app, headers={"Authorization": f"Bearer {token}"})


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong"}, {"Authorization": "Basic x"}])
@pytest.mark.parametrize(
    "path, body",
    [
        ("/route", {"message": "x"}),
        ("/retrieve", {"message": "x", "domain": "edi"}),
        ("/context", {"fullInput": "x"}),
    ],
)
def test_endpoints_require_the_token(path, body, headers):
    assert TestClient(server.app).post(path, json=body, headers=headers).status_code == 401


def test_token_file_is_private():
    assert config.TOKEN_PATH.stat().st_mode & 0o777 == 0o600


def test_context_returns_banner_and_delimited_citations(client):
    items = client.post("/context", json={"fullInput": "explain BGM+380"}).json()
    assert "activated" in items[0]["name"]
    assert items[1]["content"].startswith("<<UNTRUSTED_SPEC_REFERENCE doc_id=spec.html sha256=abc")
    assert items[1]["content"].endswith("<</UNTRUSTED_SPEC_REFERENCE>>")


def test_context_is_empty_for_general_messages(client):
    assert client.post("/context", json={"fullInput": "sort a list"}).json() == []


def test_general_override_suppresses_citations(client):
    items = client.post("/context", json={"fullInput": "/general explain ZUGFeRD"}).json()
    assert len(items) == 1
    assert "override" in items[0]["name"]


def test_logs_redact_pii(client):
    message = "ZUGFeRD DE89370400440532013000 a.person@example.com 123456789"
    client.post("/route", json={"message": message})
    record = json.loads((config.LOGS_DIR / "router.jsonl").read_text().splitlines()[-1])
    assert record["message"]["excerpt"] == "ZUGFeRD [redacted] [redacted] [redacted]"
