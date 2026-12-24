import pytest

from mcp_server.edifact import group_segments, tokenize, validate_structure, write_segments
from mcp_server.synth import generate


@pytest.fixture
def invoice():
    return generate("edifact", seed=1, num_lines=2)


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
    summary = [s.tag for s in header]
    assert summary[summary.index("UNS") :][:2] == ["UNS", "MOA"]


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


@pytest.mark.parametrize(
    "tag, code",
    [("MOA+203", "line-amount-mismatch"), ("MOA+79", "net-total-mismatch"), ("MOA+77", "total-mismatch")],
)
def test_wrong_amounts_are_detected(invoice, tag, code):
    assert f"{tag}:" in invoice
    assert code in codes(invoice.replace(f"{tag}:", f"{tag}:9", 1))


def test_price_basis_quantity_is_honoured():
    lines = "LIN+1'QTY+47:200'MOA+203:10.00'PRI+AAA:5:::100'UNS+S'MOA+77:10.00'"
    assert codes(f"UNH+1+INVOIC:D:01B:UN'BGM+380+1'{lines}UNT+9+1'") == set()


def test_allowances_suspend_total_checks(invoice):
    with_allowance = invoice.replace("UNS+S'", "ALC+A'UNS+S'").replace("MOA+77:", "MOA+77:9")
    assert "total-mismatch" not in codes(with_allowance)
