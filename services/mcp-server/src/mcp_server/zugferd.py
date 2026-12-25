"""ZUGFeRD / Factur-X: CII (Cross Industry Invoice) XML validation and
PDF/A-3 assembly, built on the `factur-x` library (BSD-licensed) rather
than hand-resolving UN/CEFACT's full codelist schema tree ourselves —
that tree is dozens of files deep; `factur-x` already bundles a working,
tested schema set as package data.

Same deterministic-verdict principle as ubl.py/edifact.py: validation
here is real XSD validation, never inferred by the model.
"""

import datetime
import io

from facturx import generate_cii_xml, generate_from_binary, get_xml_from_pdf
from facturx.facturx import get_level, xml_check_xsd
from lxml import etree
from pypdf import PdfWriter

from mcp_server.findings import Finding, has_errors
from mcp_server.rules import check_facturx
from mcp_server.safe_xml import parse_xml
from mcp_server.totals import money, resolve_totals, to_decimal

# Hardened parser: no DTD loading, no entity resolution, no network —
# same XXE/entity-expansion protections as defusedxml, but returns an
# lxml Element (which factur-x's xml_check_xsd requires) instead of an
# ElementTree one. Used for every untrusted-XML parse in this module so
# validation runs against the safely-parsed tree, not a second raw parse.
_SAFE_PARSER = etree.XMLParser(
    resolve_entities=False, no_network=True, dtd_validation=False, load_dtd=False
)


def _safe_parse(xml_text: str) -> etree._Element:
    return etree.fromstring(xml_text.encode("utf-8"), parser=_SAFE_PARSER)


def validate_cii(xml_text: str) -> list[Finding]:
    try:
        parse_xml(xml_text)  # rejects DTDs, which matters for the rules check below
        root = _safe_parse(xml_text)
    except (ValueError, etree.XMLSyntaxError) as exc:
        return [Finding("error", "not-well-formed", str(exc))]

    try:
        xml_check_xsd(root, flavor="factur-x", level="autodetect")
    except Exception as exc:  # noqa: BLE001 - factur-x raises on invalid
        return [Finding("error", "schema-violation", str(exc))]

    level = get_level(root, "factur-x")
    findings = check_facturx(xml_text, level)
    if not has_errors(findings):
        findings.append(
            Finding("info", "ok", f"schema and business rules passed (Factur-X/ZUGFeRD CII, {level} profile)")
        )
    return findings


class UnreadablePdfError(ValueError):
    """The input isn't a PDF we can get a Factur-X/ZUGFeRD XML out of."""


def extract_cii_from_pdf(pdf_bytes: bytes) -> tuple[str, str]:
    """Returns (attachment_filename, xml_text) for a ZUGFeRD/Factur-X PDF.

    Raises UnreadablePdfError for a corrupt PDF or one without an embedded
    invoice. Doesn't schema-check the XML: that's validate_cii's job, so an
    invalid embedded invoice is reported as a schema violation rather than
    as an unreadable PDF."""
    try:
        filename, xml_bytes = get_xml_from_pdf(pdf_bytes, check_xsd=False)
    except Exception as exc:  # noqa: BLE001 - pypdf/factur-x raise many types
        raise UnreadablePdfError(f"could not read PDF: {exc}") from exc
    if not xml_bytes:  # factur-x returns (False, False) when there's no attachment
        raise UnreadablePdfError("PDF has no embedded Factur-X/ZUGFeRD XML")
    return filename, xml_bytes.decode("utf-8")


def build_cii_xml(data_dict: dict, level: str = "en16931") -> str:
    xml_bytes = generate_cii_xml(data_dict, level=level, check_xsd=True, check_schematron=False)
    return xml_bytes.decode("utf-8")


def _parse_date(value: str) -> datetime.date | None:
    for fmt in ("%Y-%m-%d", "%Y%m%d"):
        try:
            return datetime.datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    return None


# Canonical fields (see mapping.py) that have a business term in EN 16931 CII.
_OPTIONAL_TERMS = {
    "buyer_reference": "BT-10",
    "contract_reference": "BT-12",
    "order_reference": "BT-13",
    "payment_terms_note": "BT-20",
    "payment_means_code": "BT-81",
    "payment_id": "BT-83",
}
# canonical field, without its supplier_/customer_ prefix -> factur-x party key
_OPTIONAL_PARTY_KEYS = {
    "tax_id": "vat_identifier",
    "street": "addr_l1",
    "city": "city",
    "postal_zone": "postcode",
}
_OPTIONAL_LINE_TERMS = {
    "item_description": "BT-154",
    "sellers_item_id": "BT-155",
    "buyers_item_id": "BT-156",
}


def _number(value) -> str:
    """Two decimals if it's a number; otherwise untouched, for the schema to reject."""
    number = to_decimal(value)
    return str(value) if number is None else money(number)


def _party(header: dict, role: str) -> dict:
    party = {
        "name": header[f"{role}_name"],
        "country_code": header.get(f"{role}_country_code") or "XX",
        **{key: header[f"{role}_{f}"] for f, key in _OPTIONAL_PARTY_KEYS.items() if header.get(f"{role}_{f}")},
    }
    if header.get(f"{role}_email"):
        party["contacts"] = [{"email": header[f"{role}_email"]}]
    return party


def build(header: dict, lines: list[dict]) -> tuple[str, list[str]]:
    """Builds EN 16931 CII XML from canonical header/line dicts.
    Returns (xml, notes)."""
    totals = resolve_totals(header, lines)
    currency = header.get("currency") or "EUR"
    issue_date = _parse_date(header["issue_date"])
    if issue_date is None:
        raise ValueError(f"issue_date {header['issue_date']!r} is not a date (expected YYYY-MM-DD)")

    data: dict = {
        "BT-24": None,
        "BT-1": header["invoice_id"],
        "BT-2": issue_date,
        "BT-3": header.get("invoice_type_code") or "380",
        "BT-5": currency,
        "BT-72": issue_date,
        "BG-4": _party(header, "supplier"),
        "BG-7": _party(header, "customer"),
        "BT-106": totals.net,
        "BT-109": _number(totals.tax_exclusive),
        "BT-110": _number(totals.tax),
        "BT-112": _number(totals.tax_inclusive),
        "BT-115": _number(totals.payable),
        "BG-23": [
            {"BT-116": g.taxable, "BT-117": g.tax, "BT-118": g.category, "BT-119": g.percent}
            for g in totals.tax_groups
        ],
        "BG-25": [
            {
                "BT-126": str(line.get("id", number)),
                "BT-153": line["item_name"],
                "BT-146": str(line["price_amount"]),
                "BT-129": str(line["quantity"]),
                "BT-130": line["unit_code"],
                "BT-131": _number(line["line_extension_amount"]),
                "BT-151": line["tax_category_id"],
                "BT-152": line["tax_percent"],
                **{term: line[f] for f, term in _OPTIONAL_LINE_TERMS.items() if line.get(f)},
            }
            for number, line in enumerate(totals.lines, start=1)
        ],
        **{term: header[f] for f, term in _OPTIONAL_TERMS.items() if header.get(f)},
    }
    if header.get("due_date"):
        due_date = _parse_date(header["due_date"])
        if due_date is None:
            raise ValueError(f"due_date {header['due_date']!r} is not a date (expected YYYY-MM-DD)")
        data["BT-9"] = due_date
    return build_cii_xml(data), totals.notes


def assemble_pdf(cii_xml_text: str) -> bytes:
    """Embeds CII XML into a minimal single-page PDF as a proper
    Factur-X/ZUGFeRD PDF/A-3 (correct AFRelationship + XMP metadata via
    the factur-x library). The visual layer is a blank placeholder page —
    this tool produces machine-readable synthetic test fixtures, not a
    rendered invoice document; the XML is the authoritative content."""
    writer = PdfWriter()
    writer.add_blank_page(width=595, height=842)  # A4
    buf = io.BytesIO()
    writer.write(buf)
    carrier_pdf = buf.getvalue()

    return generate_from_binary(
        carrier_pdf,
        cii_xml_text.encode("utf-8"),
        flavor="factur-x",
        level="en16931",
        check_xsd=True,
    )
