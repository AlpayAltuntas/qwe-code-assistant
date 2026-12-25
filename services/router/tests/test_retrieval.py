import chromadb
import pytest

from router import retrieval, vectorstore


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
