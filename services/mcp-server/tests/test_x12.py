import pytest

from mcp_server import x12
from mcp_server.synth import generate


@pytest.fixture
def invoice():
    return generate("x12", seed=1, num_lines=2)


def codes(text):
    return {f.code for f in x12.validate(text) if f.level == "error"}


def test_generated_invoice_is_valid(invoice):
    assert codes(invoice) == set()


def test_delimiters_come_from_the_isa_segment(invoice):
    # ISA is fixed width, so swapping single characters keeps it well-formed.
    swapped = invoice.replace("*", "|").replace("~", "^").replace(">", ":")
    assert codes(swapped) == set()
    assert x12.tokenize(swapped).separators["element_sep"] == "|"


@pytest.mark.parametrize(
    "old, new, code",
    [
        ("BIG*", "NTE*", "missing-big"),
        ("ST*810*", "ST*850*", "unexpected-message-type"),
        ("\nSE*", "\nSE*9", "segment-count-mismatch"),
        ("SE*26*0001", "SE*26*0002", "control-ref-mismatch"),
        ("IEA*1*000000001~", "", "unbalanced-envelope"),
        ("CTT*2", "CTT*3", "line-count-mismatch"),
        ("PAM****1*", "PAM****1*9", "line-amount-mismatch"),
        ("TDS*", "TDS*9", "total-mismatch"),
        ("TDS*", "TDS*x", "bad-total"),
        ("IT1*1*", "IT1*1*x", "bad-line-amount"),
    ],
)
def test_errors_are_detected(invoice, old, new, code):
    assert old in invoice
    assert code in codes(invoice.replace(old, new, 1))


def test_delimiters_in_data_are_replaced_and_noted():
    header = {"invoice_id": "1", "issue_date": "2026-01-02", "supplier_name": "A*B~C", "customer_name": "D"}
    line = {"item_name": "X", "quantity": "1", "unit_code": "EA", "price_amount": "1", "line_extension_amount": "1"}
    text, notes = x12.build(header, [line])
    assert "N1*SE*A B C~" in text
    assert any("replaced" in n for n in notes)
