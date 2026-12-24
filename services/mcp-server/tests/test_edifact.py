import pytest

from mcp_server.edifact import group_segments, tokenize, validate_structure, write_segments
from mcp_server.synth import generate_synthetic_edifact_invoic


@pytest.fixture
def invoice():
    return generate_synthetic_edifact_invoic(seed=1, num_lines=2)


def codes(text):
    return {f.code for f in validate_structure(tokenize(text)) if f.level == "error"}


@pytest.mark.parametrize("value", ["A+B", "A:B", "A'B", "A?B", "ends?", "?+:'", "plain"])
def test_special_characters_round_trip(value):
    rows = [("NAD", [["SU"], ["x", value, "y"], [value]])]
    segments = tokenize(write_segments(rows)).segments
    assert [(s.tag, s.elements) for s in segments] == rows


def test_una_overrides_separators():
    result = tokenize("UNA|*.! ~BGM*380*A!*B|C~")
    assert [(s.tag, s.elements) for s in result.segments] == [("BGM", [["380"], ["A*B", "C"]])]


def test_line_groups_stop_at_summary_section(invoice):
    header, groups = group_segments(tokenize(invoice).segments)
    assert [g[0].tag for g in groups] == ["LIN", "LIN"]
    assert [s.tag for s in header[-3:]] == ["UNS", "MOA", "UNT"]


def test_valid_invoice_has_no_errors(invoice):
    assert codes(invoice) == set()


@pytest.mark.parametrize(
    "old, new, code",
    [
        ("UNH+1+", "UNH+2+", "control-ref-mismatch"),
        ("UNT+", "UNT+9", "segment-count-mismatch"),
        ("BGM+", "FTX+", "missing-bgm"),
        ("UNH+", "FTX+", "missing-unh"),
        ("UNT+", "FTX+", "missing-unt"),
        ("BGM+", "bgm+", "bad-tag"),
    ],
)
def test_structural_errors_are_detected(invoice, old, new, code):
    assert old in invoice
    assert code in codes(invoice.replace(old, new, 1))
