import subprocess
import sys
import time

import pytest

from router import config, ingest, knowledge, parsing, retrieval, search, store
from router.agents import Agent
from router.parsing import NO_DESCRIPTION
from router.store import Passage


def add(section, text, vector, doc="edifact.html"):
    """Adds a passage to a document."""
    passages, vectors = store.load("edi_specs")
    old = [(p, v) for p, v in zip(passages, vectors) if p.document == doc]
    rows = [*old, (Passage(doc, "3", section, text), vector)]
    store.replace_document("edi_specs", doc, [p for p, _ in rows], [v for _, v in rows])


@pytest.fixture(autouse=True)
def corpus(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "INDEX_PATH", tmp_path / "index.sqlite3")
    monkeypatch.setattr(search, "_indexes", {})
    monkeypatch.setattr(retrieval, "embed_one", lambda text: [1.0, 0.0])
    add("Tax", "best match", [1.0, 0.0], doc="cii.xsd")
    add("TaxTotal", "other format", [0.6, 0.8], doc="ubl.xsd")


def test_returns_the_closest_chunk_first():
    assert [c.section for c in retrieval.retrieve("edi", "tax")] == ["Tax", "TaxTotal"]


def test_can_be_limited_to_documents():
    [chunk] = retrieval.retrieve("edi", "tax", doc_ids=["ubl.xsd"])
    assert (chunk.doc_id, chunk.section) == ("ubl.xsd", "TaxTotal")


def sections(query, k=5):
    return [c.section for c in retrieval.retrieve("edi", query, k=k)]


def test_a_section_the_query_names_comes_first():
    add("NAD", "Name and address", [-1.0, 0.1])
    add("cbc:DueDate#1", "When to pay", [-1.0, 0.2])
    assert sections("Was bedeutet NAD?")[0] == "NAD"
    assert sections("DueDate in UBL")[0] == "cbc:DueDate#1"
    assert sections("nad")[0] == "NAD"  # through the shared word


def test_words_are_split_into_their_parts():
    assert sorted(search._words("cbc:DueDate SG2 XMLSchema")) == sorted(
        ["cbc", "duedate", "due", "date", "sg2", "sg", "2", "xmlschema", "xml", "schema"]
    )


def test_a_very_long_word_is_not_slow():
    start = time.monotonic()
    for word in ("A" * 300_000, "a" * 300_000):
        assert not search._is_name(word + "_")
        search._words(word)
    assert time.monotonic() - start < 2


def test_shared_words_count():
    add("CUX", "Reference currency of the invoice", [0.0, 1.0])
    assert sections("which currency", k=1) == ["CUX"]


def test_ordinary_words_are_not_taken_for_names():
    add("Name", "Unrelated", [-1.0, 0.0])
    assert sections("Tax und Name")[0] == "Tax"


def test_passages_without_a_description_come_last():
    add("DueDate", f"DueDate {NO_DESCRIPTION} DueDateType.", [1.0, 0.0])
    add("cbc:DueDate", "The date on which the invoice is due", [0.0, 1.0])
    assert sections("DueDate")[:2] == ["cbc:DueDate", "DueDate"]
    assert sections("something else")[-1] == "DueDate"


def test_repetitions_leave_room_for_others():
    for i in range(6):
        add("NAD", f"Name and address {i}", [1.0, 0.0])
    add("LIN", "Line item", [0.0, 1.0])
    add("LIN", "Line item", [0.0, 1.0])  # the same passage again
    found = sections("NAD and LIN", k=3)
    assert found.count("NAD") == 2 and found.count("LIN") == 1


def test_the_score_is_the_similarity():
    [chunk] = retrieval.retrieve("edi", "tax", doc_ids=["ubl.xsd"])
    assert chunk.score == pytest.approx(0.6)


def test_an_empty_collection_finds_nothing():
    for doc in ("cii.xsd", "ubl.xsd"):
        store.replace_document("edi_specs", doc, [], [])
    assert sections("tax") == []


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


def test_searching_does_not_create_an_index():
    config.INDEX_PATH.unlink()
    assert sections("tax") == []
    assert not config.INDEX_PATH.exists()  # dev-up.sh builds it if there is none


def test_a_change_by_another_process_is_noticed():
    assert sections("tax", k=1) == ["Tax"]
    script = "import sys, pathlib; from router import config, store; config.INDEX_PATH = pathlib.Path(sys.argv[1]);"
    script += "store.replace_document('edi_specs', 'cii.xsd', [store.Passage('cii.xsd', '4', 'New', 'tax')], [[1, 0]])"
    subprocess.run([sys.executable, "-c", script, str(config.INDEX_PATH)], check=True)
    assert sections("tax", k=1) == ["New"]


def test_a_failed_change_leaves_the_document_alone():
    with pytest.raises(ValueError):
        store.replace_document("edi_specs", "cii.xsd", [Passage("cii.xsd", "4", "New", "tax")], [])
    assert store.documents("edi_specs") == {"cii.xsd": "3", "ubl.xsd": "3"}


def test_indexing_replaces_the_documents_and_drops_removed_ones(tmp_path, monkeypatch):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / "ubl.xsd").write_text("x")
    monkeypatch.setattr(ingest, "_corpus_dir", lambda: corpus)
    monkeypatch.setattr(ingest, "_load_manifest", lambda: {"ubl.xsd": {"sha256": "9"}})
    monkeypatch.setattr(ingest, "log_ingest_event", lambda event: None)
    monkeypatch.setattr(parsing, "parse_document", lambda path: [("DueDate", "When to pay")])

    def unreachable(texts):
        raise ConnectionError

    monkeypatch.setattr(ingest, "embed", unreachable)
    with pytest.raises(ConnectionError):
        ingest.cmd_index(None)
    assert set(store.documents("edi_specs")) == {"cii.xsd", "ubl.xsd"}  # as before

    monkeypatch.setattr(ingest, "embed", lambda texts: [[1.0, 0.0]] * len(texts))
    ingest.cmd_index(None)
    assert store.documents("edi_specs") == {"ubl.xsd": "9"}
    assert sections("tax") == ["DueDate"]
