import json

import pytest
from fastapi.testclient import TestClient

from router import config, server
from router.retrieval import CitedChunk

CHUNK = CitedChunk(doc_id="spec.html", sha256="abc", section="BGM", score=0.9, text="spec text")


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(server, "retrieve", lambda domain, message, k=5, doc_ids=None: [CHUNK])
    token = config.TOKEN_PATH.read_text()
    return TestClient(server.app, headers={"Authorization": f"Bearer {token}"})


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong"}, {"Authorization": "Basic x"}])
def test_retrieve_requires_the_token(headers):
    body = {"message": "x", "domain": "edi"}
    assert TestClient(server.app).post("/retrieve", json=body, headers=headers).status_code == 401


def test_token_file_is_private():
    assert config.TOKEN_PATH.stat().st_mode & 0o777 == 0o600


def test_retrieve_returns_delimited_citations(client):
    [chunk] = client.post("/retrieve", json={"message": "BGM", "domain": "edi"}).json()
    assert chunk["delimited_block"].startswith("<<UNTRUSTED_SPEC_REFERENCE doc_id=spec.html sha256=abc")
    assert chunk["delimited_block"].endswith("<</UNTRUSTED_SPEC_REFERENCE>>")


def test_logs_never_contain_message_text(client):
    message = "invoice from Muster GmbH"
    client.post("/retrieve", json={"message": message, "domain": "edi"})
    line = (config.LOGS_DIR / "router.jsonl").read_text().splitlines()[-1]
    assert json.loads(line)["message"]["length"] == len(message)
    assert "Muster" not in line
