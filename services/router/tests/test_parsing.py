import pytest

from router.parsing import chunk_text, parse_document


def test_chunk_text_packs_paragraphs_with_overlap():
    chunks = chunk_text("\n\n".join(c * 60 for c in "abcd"), max_chars=130, overlap=10)
    assert len(chunks) > 1
    assert all(previous[-10:] in following for previous, following in zip(chunks, chunks[1:]))
    assert chunk_text("  ") == []


def test_xsd_documentation(tmp_path):
    path = tmp_path / "s.xsd"
    path.write_text(
        '<xsd:schema xmlns:xsd="http://www.w3.org/2001/XMLSchema">'
        '<xsd:element name="A" type="T"><xsd:annotation><xsd:documentation>The  A field'
        "</xsd:documentation></xsd:annotation></xsd:element>"
        '<xsd:element name="B" type="T"/></xsd:schema>'
    )
    assert parse_document(path) == [("A", "The A field"), ("B", "B is declared with XSD type T.")]


def test_edifact_html_splits_by_segment(tmp_path):
    path = tmp_path / "m.html"
    path.write_text(
        "<h3>Message description</h3><div><p>Intro</p><p>UNH M(1) : Header</p><p>BGM M(1) : Start</p></div>"
    )
    assert [section for section, _ in parse_document(path)] == ["overview", "UNH", "BGM"]


def test_unknown_extension_is_rejected(tmp_path):
    with pytest.raises(ValueError):
        parse_document(tmp_path / "x.pdf")
