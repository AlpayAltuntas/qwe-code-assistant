"""Any-to-any mapping: build a profile from a 2-line sample, then apply it to
documents with other line counts, for every source/target format pair."""

import pytest

from mcp_server import server

FORMATS = ["edifact", "ubl", "cii", "zugferd"]

# Fields every format can carry. Values are distinct so that each one can be
# located in a document by value alone.
HEADER = {
    "invoice_id": "INV-77",
    "issue_date": "2026-03-04",
    "supplier_name": "Smith + Sons: Ltd",
    "customer_name": "O'Hara?",
    "payable_amount": "987.65",
}


def make_lines(count):
    return [
        {
            "item_name": f"Item {i}",
            "item_description": f"Description {i}",
            "quantity": str(20 + i),
            "price_amount": f"{i}.25",
            "line_extension_amount": f"{300 + i}.50",
        }
        for i in range(1, count + 1)
    ]


def build(fmt, count):
    result = server.build_document(dict(HEADER), make_lines(count), fmt)
    assert [f["code"] for f in result["validation"]] == ["ok"]
    return result["content"]


def spellings(value):
    return {value, value.replace("-", "")} if value == HEADER["issue_date"] else {value}


def find_ref(fields, value):
    field = next(f for f in fields if f["value"] in spellings(value))
    return {key: field[key] for key in ("parent_tag", "tag", "occurrence")}


def make_profile(fmt):
    sample = server.describe_mapping_source_fields(build(fmt, 2), fmt)
    mappings = [(name, find_ref(sample["header"], value)) for name, value in HEADER.items()]
    mappings += [
        (f"line.{name}", find_ref(sample["line_template"], value))
        for name, value in make_lines(1)[0].items()
    ]
    return [{"target_field": name, "source": {"kind": "field", "ref": ref}} for name, ref in mappings]


@pytest.mark.parametrize("target", FORMATS)
@pytest.mark.parametrize("source", FORMATS)
def test_profile_generalizes_across_line_counts(source, target):
    profile = make_profile(source)
    for count in (1, 2, 7):
        result = server.apply_mapping_profile(build(source, count), profile, source, target)
        assert [f["code"] for f in result["validation"]] == ["ok"]
        # Identical to building the target directly from the original values.
        expected = server.describe_mapping_source_fields(build(target, count), target)
        assert server.describe_mapping_source_fields(result["content"], target) == expected
        assert expected["line_count"] == count
        parsed = str(server.parse_edi(result["content"], target))
        for line in make_lines(count):
            assert line["item_description"] in parsed


def test_constants_apply_to_header_and_every_line():
    profile = make_profile("edifact") + [
        {"target_field": "currency", "source": {"kind": "constant", "value": "USD"}},
        {"target_field": "line.unit_code", "source": {"kind": "constant", "value": "KGM"}},
    ]
    xml = server.apply_mapping_profile(build("edifact", 3), profile, "edifact", "ubl")["content"]
    assert ">USD</cbc:DocumentCurrencyCode>" in xml
    assert xml.count('unitCode="KGM"') == 3


def test_problems_are_noted_not_silently_dropped():
    profile = make_profile("ubl") + [
        {"target_field": "nonsense", "source": {"kind": "constant", "value": "x"}},
        {"target_field": "supplier_city", "source": {"kind": "constant", "value": "Hamburg"}},
        {
            "target_field": "currency",
            "source": {"kind": "field", "ref": {"parent_tag": "No", "tag": "Such", "occurrence": 1}},
        },
    ]
    notes = "\n".join(server.apply_mapping_profile(build("ubl", 1), profile, "ubl", "edifact")["notes"])
    assert "nonsense: unknown target field" in notes
    assert "currency: source not found" in notes
    assert "dropped: supplier_city" in notes


@pytest.mark.parametrize("fmt", FORMATS)
def test_build_document_reports_missing_required_fields(fmt):
    result = server.build_document({"invoice_id": "1"}, [], fmt)
    assert "error" in result
    for name in ("issue_date", "supplier_name", "customer_name", "at least one line item"):
        assert name in result["notes"][0]


@pytest.mark.parametrize("fmt", ["cii", "zugferd"])
def test_build_document_reports_values_the_schema_rejects(fmt):
    result = server.build_document(dict(HEADER), [{"item_name": "X", "quantity": "abc"}], fmt)
    assert "not a valid value" in result["error"]
