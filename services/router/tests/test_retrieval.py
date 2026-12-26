import chromadb
import pytest

from router import knowledge, retrieval, vectorstore
from router.agents import Agent


@pytest.fixture(autouse=True)
def corpus(monkeypatch):
    monkeypatch.setattr(vectorstore, "_client", chromadb.EphemeralClient())
    monkeypatch.setattr(retrieval, "embed_one", lambda text: [1.0, 0.0])
    vectorstore.upsert_chunks(
        "edi_specs",
        ids=["a", "b"],
        embeddings=[[1.0, 0.0], [0.6, 0.8]],
        documents=["best match", "other format"],
        metadatas=[
            {"source_doc": "cii.xsd", "section": "Tax", "sha256": "1"},
            {"source_doc": "ubl.xsd", "section": "TaxTotal", "sha256": "2"},
        ],
    )


def test_returns_the_closest_chunk_first():
    assert [c.section for c in retrieval.retrieve("edi", "tax")] == ["Tax", "TaxTotal"]


def test_can_be_limited_to_documents():
    [chunk] = retrieval.retrieve("edi", "tax", doc_ids=["ubl.xsd"])
    assert (chunk.doc_id, chunk.section) == ("ubl.xsd", "TaxTotal")


def test_files_of_an_agent_are_indexed_when_they_change(tmp_path, monkeypatch):
    embedded = []

    def embed(texts):
        embedded.extend(texts)
        return [[1.0, 0.0]] * len(texts)

    monkeypatch.setattr(knowledge, "embed", embed)
    bread, soup = tmp_path / "bread.md", tmp_path / "soup.txt"
    bread.write_text("Intro.\n# Flatbread\nBake for 8 minutes.\n## Storage\nIn a bag.")
    soup.write_text("Lentils.")
    agent = Agent(
        id="cooking", name="C", description="d", instructions="i", knowledge="agent-c", knowledge_files=[bread, soup]
    )
    monkeypatch.setitem(retrieval.AGENTS, "cooking", agent)

    found = {(c.doc_id, c.section): c.text for c in retrieval.retrieve("cooking", "bread", k=9)}
    assert found[("bread.md", "Flatbread")] == "Flatbread\nBake for 8 minutes."
    assert set(found) == {("bread.md", s) for s in ("start", "Flatbread", "Storage")} | {("soup.txt", "start")}

    embedded.clear()
    retrieval.retrieve("cooking", "bread")
    assert embedded == []  # unchanged

    bread.write_text("# Flatbread\nBake for 9 minutes.")
    soup.unlink()
    assert [c.text for c in retrieval.retrieve("cooking", "bread", k=9)] == ["Flatbread\nBake for 9 minutes."]
