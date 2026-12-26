"""The supported text formats, and what each one can do. Adding a format
means adding a module and one entry here.

ZUGFeRD isn't listed: it's CII XML inside a PDF, and server.py unwraps or
wraps the PDF around the "cii" entry.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass

from mcp_server import edifact, ubl, ubl_tr, x12, xmlmap, zugferd
from mcp_server.findings import Finding
from mcp_server.ir import Node
from mcp_server.safe_xml import parse_xml


@dataclass(frozen=True)
class Format:
    validate: Callable[[str], list[Finding]]
    build: Callable[[dict, list[dict]], tuple[str, list[str]]]
    to_ir: Callable[[str], Node]
    line_tag: str  # the IR node that wraps one invoice line
    header_fields: frozenset[str]
    line_fields: frozenset[str]
    # The router's spec documents to cite from. Empty: none available.
    spec_docs: tuple[str, ...] = ()
    # Segment formats only: (segments, tag -> description)
    tokenize: Callable | None = None
    segment_descriptions: dict[str, str] | None = None


def _validate_ubl(text: str) -> list[Finding]:
    """A UBL-TR document is UBL too, but EN 16931 rules don't apply to it."""
    try:
        turkish = ubl_tr.is_ubl_tr(parse_xml(text))
    except ValueError:
        turkish = False
    return ubl_tr.validate(text) if turkish else ubl.validate(text)


def _xml_to_ir(text: str) -> Node:
    return xmlmap.to_ir(parse_xml(text))


_UBL_SPEC = (
    "ubl_2.1_invoice.xsd",
    "ubl_2.1_common_aggregate_components.xsd",
    "ubl_2.1_common_basic_components.xsd",
)

FORMATS: dict[str, Format] = {
    "edifact": Format(
        validate=edifact.validate,
        build=edifact.build_edifact_invoic,
        to_ir=lambda text: edifact.to_ir(edifact.tokenize(text)),
        line_tag=edifact.LINE_GROUP_IR_TAG,
        header_fields=frozenset(edifact.SUPPORTED_HEADER_FIELDS),
        line_fields=frozenset(edifact.SUPPORTED_LINE_FIELDS),
        spec_docs=("edifact_d01b_invoic.html",),
        tokenize=edifact.tokenize,
        segment_descriptions=edifact.SEGMENT_DESCRIPTIONS,
    ),
    "x12": Format(
        validate=x12.validate,
        build=x12.build,
        to_ir=lambda text: x12.to_ir(x12.tokenize(text)),
        line_tag=edifact.LINE_GROUP_IR_TAG,
        header_fields=frozenset(x12.SUPPORTED_HEADER_FIELDS),
        line_fields=frozenset(x12.SUPPORTED_LINE_FIELDS),
        tokenize=x12.tokenize,
        segment_descriptions=x12.SEGMENT_DESCRIPTIONS,
    ),
    "ubl": Format(
        validate=_validate_ubl,
        build=ubl.build,
        to_ir=_xml_to_ir,
        line_tag="InvoiceLine",
        header_fields=frozenset(ubl.SUPPORTED_HEADER_FIELDS),
        line_fields=frozenset(ubl.SUPPORTED_LINE_FIELDS),
        spec_docs=_UBL_SPEC,
    ),
    "ubl-tr": Format(
        validate=ubl_tr.validate,
        build=ubl_tr.build,
        to_ir=_xml_to_ir,
        line_tag="InvoiceLine",
        header_fields=frozenset(ubl_tr.SUPPORTED_HEADER_FIELDS),
        line_fields=frozenset(ubl_tr.SUPPORTED_LINE_FIELDS),
        spec_docs=_UBL_SPEC,
    ),
    "cii": Format(
        validate=zugferd.validate_cii,
        build=zugferd.build,
        to_ir=_xml_to_ir,
        line_tag="IncludedSupplyChainTradeLineItem",
        # Every canonical field has a business term in EN 16931.
        header_fields=frozenset(ubl.SUPPORTED_HEADER_FIELDS),
        line_fields=frozenset(ubl.SUPPORTED_LINE_FIELDS),
        spec_docs=("cii_100pd22b_reusable_aggregate_business_information_entity.xsd",),
    ),
}


def detect_format(content: str) -> str | None:
    """The format of a document, from how it starts. A base64 PDF is zugferd."""
    start = content.lstrip("\ufeff \t\r\n")[:20_000]
    if start.startswith("JVBERi"):  # "%PDF-"
        return "zugferd"
    if start.startswith(("UNA", "UNB+", "UNH+")):
        return "edifact"
    if start.startswith("ISA"):
        return "x12"
    if "CrossIndustryInvoice" in start:
        return "cii"
    if start.startswith("<") and "Invoice" in start:
        return "ubl-tr" if re.search(r"CustomizationID[^>]*>\s*TR", start) else "ubl"
    return None
