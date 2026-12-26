"""EDI/e-invoicing MCP server: seven typed, allowlisted tools.

No generic shell/code-execution tool exists here at all, per
docs/threat-model.md E1. Every tool is a fixed Python function with a
typed signature — the model can request one of exactly these
operations, nothing else.
"""

import base64
from typing import Literal

from mcp.server.mcpserver import MCPServer

from mcp_server.citations import fetch_citations
from mcp_server.findings import Finding, has_errors
from mcp_server.formats import FORMATS, detect_format
from mcp_server.limits import ParseTimeout, check_size, run_with_timeout
from mcp_server.mapping import build_target, convert, describe_source_fields, run_mapping
from mcp_server.safe_xml import parse_xml
from mcp_server.synth import generate
from mcp_server.zugferd import UnreadablePdfError, assemble_pdf, extract_cii_from_pdf

EdiFormat = Literal["edifact", "x12", "ubl", "ubl-tr", "cii", "zugferd"]
AnyFormat = Literal["auto", "edifact", "x12", "ubl", "ubl-tr", "cii", "zugferd"]

UNKNOWN_FORMAT = {"error": "not recognised as EDIFACT, X12, UBL, UBL-TR, CII or a ZUGFeRD PDF"}


def _text_format(format: EdiFormat) -> str:
    """ZUGFeRD is CII XML inside a PDF; everything but the PDF is the same."""
    return "cii" if format == "zugferd" else format


def _walk_xml_tree(el, path: str = "") -> list[dict]:
    tag = el.tag.split("}")[-1] if "}" in el.tag else el.tag
    current = f"{path}/{tag}"
    items = []
    text = (el.text or "").strip()
    if text:
        items.append({"path": current, "text": text})
    for child in el:
        items.extend(_walk_xml_tree(child, current))
    return items


def _text_from_content(content: str, format: EdiFormat) -> str:
    """The document's text: `content` itself, or for zugferd the CII XML
    embedded in the base64-encoded PDF."""
    if format != "zugferd":
        return content.lstrip("\ufeff \t\r\n")  # often there after pasting; XML parsers reject it
    try:
        pdf_bytes = base64.b64decode(content)
    except ValueError as exc:
        raise UnreadablePdfError(f"content is not valid base64: {exc}") from exc
    _filename, xml_text = extract_cii_from_pdf(pdf_bytes)
    return xml_text


def _as_dicts(findings: list[Finding]) -> list[dict]:
    return [{"level": f.level, "code": f.code, "message": f.message} for f in findings]


def _as_content(text: str, format: EdiFormat) -> dict:
    if format != "zugferd":
        return {"content": text}
    pdf = base64.b64encode(assemble_pdf(text)).decode("ascii")
    return {"content": pdf, "encoding": "base64", "cii_xml": text}


def _document_response(text: str, notes: list[str], format: EdiFormat) -> dict:
    """What apply_mapping_profile and build_document return for a built document."""
    try:
        findings = run_with_timeout(lambda: FORMATS[_text_format(format)].validate(text))
    except ParseTimeout as exc:
        return {"error": str(exc)}
    return {"format": format, "notes": notes, "validation": _as_dicts(findings), **_as_content(text, format)}


server = MCPServer(
    name="edi-invoicing",
    instructions=(
        "Tools for EDI/e-invoicing work: parsing, spec-cited validation, "
        "mapping between formats, and synthetic test-invoice generation, for "
        "EDIFACT INVOIC, X12 810, UBL, UBL-TR, CII and ZUGFeRD/Factur-X. "
        "Validation verdicts are deterministic (schemas, official business "
        "rules, arithmetic), never inferred — use validate_with_citation rather than "
        "eyeballing a message when the user asks if something is valid."
    ),
)


@server.tool()
def parse_edi(content: str, format: AnyFormat = "auto") -> dict:
    """Parse an invoice and explain it segment-by-segment (EDIFACT INVOIC,
    X12 810) or element-by-element (UBL, UBL-TR, CII). For format='zugferd',
    `content` must be a base64-encoded PDF (the embedded CII XML is
    extracted automatically)."""
    check_size(content)
    if format == "auto":
        format = detect_format(content)
        if format is None:
            return UNKNOWN_FORMAT

    def _parse() -> dict:
        spec = FORMATS[_text_format(format)]
        text = _text_from_content(content, format)
        if spec.tokenize is None:
            return {"format": format, "elements": _walk_xml_tree(parse_xml(text))}
        return {
            "format": format,
            "segments": [
                {
                    "tag": s.tag,
                    "description": spec.segment_descriptions.get(s.tag, "(not in curated set)"),
                    "elements": s.elements,
                }
                for s in spec.tokenize(text).segments
            ],
        }

    try:
        return run_with_timeout(_parse)
    except ParseTimeout as exc:
        return {"error": str(exc)}
    except Exception as exc:  # noqa: BLE001 - reported, not raised, to the model
        return {"error": f"could not parse as {format}: {exc}"}


@server.tool()
def validate_with_citation(content: str, format: AnyFormat = "auto") -> dict:
    """Validate an invoice. The verdict is always deterministic, never
    inferred by the model: XSD schema plus the official business rules for
    UBL and CII/ZUGFeRD (EN 16931) and UBL-TR (GİB), structure plus
    arithmetic for EDIFACT and X12. Errors come with spec references
    when the router service is available and has a good match. For format='zugferd',
    `content` must be a base64-encoded PDF."""
    check_size(content)
    if format == "auto":
        format = detect_format(content)
        if format is None:
            return UNKNOWN_FORMAT

    def _validate() -> list[Finding]:
        try:
            text = _text_from_content(content, format)
        except UnreadablePdfError as exc:
            return [Finding("error", "unreadable-pdf", str(exc))]
        return FORMATS[_text_format(format)].validate(text)

    try:
        findings = run_with_timeout(_validate)
    except ParseTimeout as exc:
        return {"error": str(exc)}

    return {
        "format": format,
        "verdict": "invalid" if has_errors(findings) else "valid",
        "findings": _as_dicts(findings),
        "citations": fetch_citations(findings, FORMATS[_text_format(format)].spec_docs),
    }


@server.tool()
def convert_invoice(content: str, to_format: EdiFormat, from_format: AnyFormat = "auto") -> dict:
    """Convert an invoice from any supported format to any other. The result is
    a draft: `verdict` and `findings` are the validator's on the result,
    `not_carried_over` lists what the source contains and the result doesn't.
    Works for the fields ordinary invoices use. For 'zugferd', content is a
    base64-encoded PDF, on both sides."""
    check_size(content)
    if from_format == "auto":
        from_format = detect_format(content)
        if from_format is None:
            return UNKNOWN_FORMAT
    source, target = _text_format(from_format), _text_format(to_format)
    if from_format == to_format:
        return {"error": f"this is already {to_format}"}

    def _convert():
        text = _text_from_content(content, from_format)
        source_is_valid = not has_errors(FORMATS[source].validate(text))
        result = convert(text, source, target)
        return source_is_valid, result, FORMATS[target].validate(result.output)

    try:
        source_is_valid, result, findings = run_with_timeout(_convert)
    except ParseTimeout as exc:
        return {"error": str(exc)}
    except Exception as exc:  # noqa: BLE001 - reported, not raised, to the caller
        return {"error": f"could not convert: {exc}"}

    notes = result.notes if source_is_valid else ["the original document is not valid itself", *result.notes]
    return {
        "from_format": from_format,
        "format": to_format,
        "verdict": "invalid" if has_errors(findings) else "valid",
        "findings": _as_dicts(findings),
        "not_carried_over": result.not_carried_over,
        "notes": notes,
        **_as_content(result.output, to_format),
    }


@server.tool()
def describe_mapping_source_fields(content: str, format: EdiFormat) -> dict:
    """Analyzes a sample document in any supported format and returns the addressable source fields for
    building a mapping profile in the web UI's Mapping tab: header-scope
    fields (everything outside line-item groups) and a line-item
    *template* (fields from the first detected line-item group only,
    since a profile maps every line group the same relative way). Every
    field, regardless of source format, is addressed the same way —
    {parent_tag, tag, occurrence} — not raw document position, so
    mappings built from these addresses generalize across documents
    where line counts (or other counts) differ; see ir.py for how
    EDIFACT's segment/element/component shape and XML's real nesting
    both convert into one addressable tree. For format='zugferd',
    `content` must be a base64-encoded PDF."""
    check_size(content)

    def _describe() -> dict:
        return describe_source_fields(_text_from_content(content, format), _text_format(format))

    try:
        return run_with_timeout(_describe)
    except ParseTimeout as exc:
        return {"error": str(exc)}
    except Exception as exc:  # noqa: BLE001
        return {"error": f"could not parse content: {exc}"}


@server.tool()
def apply_mapping_profile(
    content: str,
    field_mappings: list[dict],
    from_format: EdiFormat = "edifact",
    to_format: EdiFormat = "ubl",
) -> dict:
    """Apply a user-specified field mapping (built via describe_mapping_
    source_fields + the web UI's Mapping tab, not the automatic
    convert_invoice) to a document in any supported format,
    producing output in any other. Each entry in field_mappings
    is {"target_field": str, "source": {...}}. `source` is either
    {"kind": "field", "ref": {"parent_tag": str, "tag": str, "occurrence":
    int}} — the same address shape regardless of source format: for
    EDIFACT and X12, parent_tag is the segment tag and tag is a synthesized
    "e<element_index>.c<component_index>" position label; for the XML formats,
    parent_tag/tag are the containing/leaf XML element names (see ir.py) —
    or {"kind": "constant", "value": str} (a fixed value, e.g. for a
    field the source format doesn't carry). target_field is either a header field name
    (invoice_id, issue_date, due_date, invoice_type_code, currency,
    buyer_reference, order_reference, contract_reference,
    payment_means_code, payment_id, payment_terms_note,
    supplier_*/customer_* name+address+tax_id+email, tax_exclusive_amount,
    tax_inclusive_amount, tax_total_amount, tax_category_id, tax_percent,
    payable_amount) or a line field of the form "line.<subfield>"
    (item_name, item_description, buyers_item_id, sellers_item_id,
    quantity, unit_code, line_extension_amount, price_amount,
    tax_category_id, tax_percent) — applied once per detected line-item
    group in the actual input, so one definition produces however many
    output lines the document actually has. Not every field has a home in
    every target format (e.g. this EDIFACT builder has no address
    fields) — fields dropped for that reason are reported in `notes`, not
    silently discarded. For from_format='zugferd', `content` must be a
    base64-encoded PDF; for to_format='zugferd', the response's `content`
    is a base64-encoded PDF (with `cii_xml` also included, same
    convention as generate_synthetic_invoice)."""
    check_size(content)

    def _apply():
        source = _text_from_content(content, from_format)
        return run_mapping(source, _text_format(from_format), field_mappings, _text_format(to_format))

    try:
        result = run_with_timeout(_apply)
    except ParseTimeout as exc:
        return {"error": str(exc)}
    except Exception as exc:  # noqa: BLE001 - reported, not raised, to the caller
        return {"error": f"could not apply mapping: {exc}"}

    if result.output is None:
        return {"error": "mapping incomplete", "notes": result.notes}

    return _document_response(result.output, result.notes, to_format)


@server.tool()
def build_document(
    header: dict,
    lines: list[dict],
    to_format: EdiFormat,
) -> dict:
    """Build a document directly from field values — no source document
    or field mapping required. Use this when the user wants to create an
    invoice in any supported format by entering the data themselves
    rather than mapping it from an existing document (that's
    apply_mapping_profile's job). `header` is a dict of header field
    values keyed by the same target_field names apply_mapping_profile
    documents (invoice_id, issue_date, supplier_name, ...); `lines` is a
    list of dicts, one per line item, each keyed by the line subfield
    names (item_name, quantity, price_amount, ...) without the "line."
    prefix. Not every field has a home in every target format — fields
    with nowhere to go are reported in the response's `notes`, not
    silently dropped. For to_format='zugferd', the response's `content`
    is a base64-encoded PDF (with `cii_xml` also included, same
    convention as generate_synthetic_invoice)."""

    def _build():
        return build_target(header, lines, _text_format(to_format))

    try:
        output, notes = run_with_timeout(_build)
    except ParseTimeout as exc:
        return {"error": str(exc)}
    except Exception as exc:  # noqa: BLE001 - reported, not raised, to the caller
        return {"error": f"could not build document: {exc}"}

    if output is None:
        return {"error": "could not build document", "notes": notes}

    return _document_response(output, notes, to_format)


@server.tool()
def generate_synthetic_invoice(
    format: EdiFormat,
    num_lines: int = 2,
    seed: int | None = None,
) -> dict:
    """Generate a synthetic (Faker-sourced, entirely fictional) test
    invoice, for use in a test suite. Never derived from real customer data.
    Pass `seed` for a reproducible fixture. For format='zugferd' the
    response's `content` is a base64-encoded PDF (encoding='base64'); a
    `cii_xml` field is also included since the PDF's visual layer is a blank
    placeholder — the XML is the authoritative content."""
    num_lines = max(1, min(num_lines, 20))
    text = generate(_text_format(format), seed=seed, num_lines=num_lines)
    return {"format": format, **_as_content(text, format)}
