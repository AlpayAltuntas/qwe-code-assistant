"""The MCP tools' behaviour on good and bad input."""

import asyncio
import base64
import io

import pytest
from pypdf import PdfWriter

from mcp_server import server
from mcp_server.limits import MAX_INPUT_BYTES, InputTooLarge, ParseTimeout, run_with_timeout
from mcp_server.zugferd import extract_cii_from_pdf

FORMATS = ["edifact", "x12", "ubl", "ubl-tr", "cii", "zugferd"]


def blank_pdf() -> str:
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    buf = io.BytesIO()
    writer.write(buf)
    return base64.b64encode(buf.getvalue()).decode()


UNREADABLE_PDFS = {
    "corrupt": base64.b64encode(b"not a pdf").decode(),
    "not-base64": "@@@a",
    "no-embedded-xml": blank_pdf(),
}


def test_tool_allowlist():
    # docs/threat-model.md E1: adding a tool should be a deliberate act.
    tools = asyncio.run(server.server.list_tools())
    assert {t.name for t in tools} == {
        "parse_edi",
        "validate_with_citation",
        "map_format",
        "describe_mapping_source_fields",
        "apply_mapping_profile",
        "build_document",
        "generate_synthetic_invoice",
    }


@pytest.mark.parametrize("fmt", FORMATS)
def test_generated_invoice_parses_and_validates(fmt):
    content = server.generate_synthetic_invoice(fmt, num_lines=3, seed=7)["content"]
    parsed = server.parse_edi(content, fmt)
    assert parsed.get("segments") or parsed.get("elements")
    assert server.validate_with_citation(content, fmt)["verdict"] == "valid"
    assert server.describe_mapping_source_fields(content, fmt)["line_count"] == 3


@pytest.mark.parametrize("fmt", ["ubl", "ubl-tr", "cii"])
def test_schema_violation_is_invalid(fmt):
    content = server.generate_synthetic_invoice(fmt, seed=1)["content"]
    broken = content.replace("PayableAmount", "BogusAmount")
    assert broken != content
    result = server.validate_with_citation(broken, fmt)
    assert result["verdict"] == "invalid"
    assert result["findings"][0]["code"] == "schema-violation"


@pytest.mark.parametrize("fmt", ["ubl", "ubl-tr", "cii"])
def test_malformed_xml_is_reported(fmt):
    assert server.validate_with_citation("<x", fmt)["findings"][0]["code"] == "not-well-formed"
    assert "error" in server.parse_edi("<x", fmt)
    assert "error" in server.describe_mapping_source_fields("<x", fmt)
    assert "error" in server.apply_mapping_profile("<x", [], fmt, "edifact")


@pytest.mark.parametrize("fmt", ["ubl", "ubl-tr", "cii"])
def test_xml_entities_are_not_expanded(fmt):
    bomb = '<!DOCTYPE x [<!ENTITY a "boom">]><x>&a;</x>'
    assert server.validate_with_citation(bomb, fmt)["verdict"] == "invalid"
    assert "error" in server.parse_edi(bomb, fmt)
    assert "error" in server.describe_mapping_source_fields(bomb, fmt)


@pytest.mark.parametrize("content", UNREADABLE_PDFS.values(), ids=UNREADABLE_PDFS.keys())
def test_unreadable_pdf_is_reported_not_raised(content):
    result = server.validate_with_citation(content, "zugferd")
    assert result["verdict"] == "invalid"
    assert [f["code"] for f in result["findings"]] == ["unreadable-pdf"]
    assert "error" in server.parse_edi(content, "zugferd")
    assert "error" in server.describe_mapping_source_fields(content, "zugferd")
    assert "error" in server.apply_mapping_profile(content, [], "zugferd", "ubl")


def test_pdf_without_invoice_has_a_clear_message():
    result = server.validate_with_citation(UNREADABLE_PDFS["no-embedded-xml"], "zugferd")
    assert "no embedded" in result["findings"][0]["message"]


def test_zugferd_pdf_embeds_the_returned_xml():
    result = server.generate_synthetic_invoice("zugferd", seed=3)
    _, xml = extract_cii_from_pdf(base64.b64decode(result["content"]))
    assert xml == result["cii_xml"]


def test_map_format_produces_valid_ubl():
    content = server.generate_synthetic_invoice("edifact", num_lines=3, seed=1)["content"]
    result = server.map_format(content)
    # EDIFACT carries no postal addresses here, which EN 16931 insists on.
    errors = {f["code"] for f in result["validation"] if f["level"] == "error"}
    assert errors and errors <= {"BR-08", "BR-10", "BR-CO-25", "BR-CO-26", "BR-S-02"}
    assert server.describe_mapping_source_fields(result["ubl_xml"], "ubl")["line_count"] == 3


def test_wrong_total_is_invalid_in_every_format():
    wrong = {
        "edifact": ("MOA+77:", "MOA+77:9", "total-mismatch"),
        "x12": ("TDS*", "TDS*9", "total-mismatch"),
        "ubl": ('<cbc:PayableAmount currencyID="EUR">', '<cbc:PayableAmount currencyID="EUR">9', "BR-CO-16"),
        "ubl-tr": ('<cbc:PayableAmount currencyID="TRY">', '<cbc:PayableAmount currencyID="TRY">9', "payable-mismatch"),
        "cii": ("<ram:DuePayableAmount>", "<ram:DuePayableAmount>9", "BR-CO-16"),
    }
    for fmt, (old, new, code) in wrong.items():
        content = server.generate_synthetic_invoice(fmt, seed=1)["content"]
        assert old in content
        result = server.validate_with_citation(content.replace(old, new), fmt)
        assert result["verdict"] == "invalid"
        assert code in [f["code"] for f in result["findings"]]


def test_map_format_reports_missing_fields():
    result = server.map_format("UNH+1+INVOIC:D:01B:UN'UNT+2+1'")
    assert result["error"] == "mapping incomplete"
    assert "invoice id" in result["notes"][-1]


def test_oversized_input_is_rejected():
    with pytest.raises(InputTooLarge):
        server.parse_edi("x" * (MAX_INPUT_BYTES + 1), "edifact")


def test_slow_parse_times_out():
    import threading

    release = threading.Event()
    try:
        with pytest.raises(ParseTimeout):
            run_with_timeout(release.wait, seconds=0.05)
    finally:
        release.set()


@pytest.mark.parametrize("fmt", ["edifact", "x12", "ubl", "ubl-tr", "cii", "zugferd"])
def test_format_is_detected(fmt):
    content = server.generate_synthetic_invoice(fmt, seed=1)["content"]
    assert server.validate_with_citation(content)["format"] == fmt
    assert server.parse_edi("\n" + content)["format"] == fmt


def test_undetectable_format_is_an_error():
    assert "not recognised" in server.validate_with_citation("hello")["error"]
    assert "not recognised" in server.parse_edi("<html/>")["error"]
