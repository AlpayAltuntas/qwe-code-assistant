"""UBL 2.1 Invoice: real XSD schema validation (via `xmlschema`) plus a
document builder used by convert_invoice, apply_mapping_profile and
generate_synthetic_invoice.

Validation here is the deterministic ground truth — see
docs/threat-model.md T2: "Validation truth never comes from the LLM."

Element ordering below was verified against the actual compiled schema
(xmlschema's `.content.iter_elements()` on each complex type), not
guessed — UBL's XSD uses strict `xsd:sequence` ordering, so a field in
the wrong position fails validation with a confusing "wrong element"
error rather than a useful one. Only elements with a value are emitted;
everything here is optional except the handful of UBL-mandated fields
InvoiceFields itself requires.

Validation is the XSD plus the official EN 16931 business rules (rules.py).
The builder covers the header/line fields most invoices need, not the
complete UBL Invoice schema, which runs to hundreds of optional elements.
Tax scheme is hardcoded to "VAT" (the near-universal EU convention).
"""

from functools import lru_cache

import xmlschema
from lxml import etree
from lxml.builder import ElementMaker

from mcp_server.config import UBL_INVOICE_XSD
from mcp_server.findings import Finding, has_errors
from mcp_server.rules import check_en16931_ubl
from mcp_server.safe_xml import parse_xml
from mcp_server.totals import resolve_totals

NSMAP = {
    None: "urn:oasis:names:specification:ubl:schema:xsd:Invoice-2",
    "cac": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2",
    "cbc": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2",
}

TAX_SCHEME_ID = "VAT"


EN16931_ID = "urn:cen.eu:en16931:2017"

_PARTY_FIELDS = ("name", "street", "city", "postal_zone", "country_code", "tax_id", "email")
SUPPORTED_HEADER_FIELDS = {
    "invoice_id",
    "issue_date",
    "due_date",
    "invoice_type_code",
    "currency",
    "buyer_reference",
    "order_reference",
    "contract_reference",
    "payment_means_code",
    "payment_id",
    "payment_terms_note",
    *(f"supplier_{f}" for f in _PARTY_FIELDS),
    *(f"customer_{f}" for f in _PARTY_FIELDS),
    "tax_exclusive_amount",
    "tax_inclusive_amount",
    "tax_total_amount",
    "tax_category_id",
    "tax_percent",
    "payable_amount",
}
SUPPORTED_LINE_FIELDS = {
    "item_name",
    "item_description",
    "buyers_item_id",
    "sellers_item_id",
    "quantity",
    "unit_code",
    "line_extension_amount",
    "price_amount",
    "tax_category_id",
    "tax_percent",
}


@lru_cache(maxsize=1)
def _schema() -> xmlschema.XMLSchema:
    return xmlschema.XMLSchema(str(UBL_INVOICE_XSD))


def schema_findings(schema: xmlschema.XMLSchema, root) -> list[Finding]:
    return [Finding("error", "schema-violation", e.reason or str(e)) for e in schema.iter_errors(root)]


def validate(xml_text: str) -> list[Finding]:
    try:
        root = parse_xml(xml_text)
    except ValueError as exc:
        return [Finding("error", "not-well-formed", str(exc))]

    findings = schema_findings(_schema(), root)
    if findings:
        return findings  # the business rules assume a schema-valid document
    findings = check_en16931_ubl(xml_text)
    if not has_errors(findings):
        findings.append(Finding("info", "ok", "schema and EN 16931 business rules passed (UBL 2.1 Invoice)"))
    return findings


def _party(CAC, CBC, *, name, street, city, postal_zone, country_code, tax_id, email):
    """Builds a cac:Party in the schema's required child order:
    PartyName -> PostalAddress -> PartyTaxScheme -> PartyLegalEntity -> Contact."""
    children = [CAC.PartyName(CBC.Name(name))]

    address_children = [
        *([CBC.StreetName(street)] if street else []),
        *([CBC.CityName(city)] if city else []),
        *([CBC.PostalZone(postal_zone)] if postal_zone else []),
        *([CAC.Country(CBC.IdentificationCode(country_code))] if country_code else []),
    ]
    if address_children:
        children.append(CAC.PostalAddress(*address_children))

    if tax_id:
        children.append(CAC.PartyTaxScheme(CBC.CompanyID(tax_id), CAC.TaxScheme(CBC.ID(TAX_SCHEME_ID))))

    children.append(CAC.PartyLegalEntity(CBC.RegistrationName(name)))

    if email:
        children.append(CAC.Contact(CBC.ElectronicMail(email)))

    return CAC.Party(*children)


def build(header: dict, lines: list[dict]) -> tuple[str, list[str]]:
    """Builds an EN 16931 UBL Invoice from canonical header/line dicts.
    Returns (xml, notes)."""
    totals = resolve_totals(header, lines)
    get = header.get
    E = ElementMaker(namespace=NSMAP[None], nsmap=NSMAP)
    CAC = ElementMaker(namespace=NSMAP["cac"])
    CBC = ElementMaker(namespace=NSMAP["cbc"])
    currency = get("currency") or "EUR"
    amount = {"currencyID": currency}

    def optional(value, build_element):
        return [build_element(value)] if value else []

    def tax_category(tag, category, percent):
        # "O" (outside the scope of VAT) is the one category that has no rate.
        rate = [] if category == "O" else [CBC.Percent(percent)]
        return tag(CBC.ID(category), *rate, CAC.TaxScheme(CBC.ID(TAX_SCHEME_ID)))

    def party(role):
        return _party(CAC, CBC, **{f: get(f"{role}_{f}") for f in _PARTY_FIELDS})

    line_elements = [
        CAC.InvoiceLine(
            CBC.ID(str(line.get("id", number))),
            CBC.InvoicedQuantity(str(line["quantity"]), unitCode=line["unit_code"]),
            CBC.LineExtensionAmount(str(line["line_extension_amount"]), **amount),
            CAC.Item(
                *optional(line.get("item_description"), CBC.Description),
                CBC.Name(line["item_name"]),
                *optional(line.get("buyers_item_id"), lambda v: CAC.BuyersItemIdentification(CBC.ID(v))),
                *optional(line.get("sellers_item_id"), lambda v: CAC.SellersItemIdentification(CBC.ID(v))),
                tax_category(CAC.ClassifiedTaxCategory, line["tax_category_id"], line["tax_percent"]),
            ),
            CAC.Price(CBC.PriceAmount(str(line["price_amount"]), **amount)),
        )
        for number, line in enumerate(totals.lines, start=1)
    ]
    payment_means = []
    if get("payment_means_code") or get("payment_id"):
        payment_means = [
            CAC.PaymentMeans(
                CBC.PaymentMeansCode(get("payment_means_code") or "1"),
                *optional(get("payment_id"), CBC.PaymentID),
            )
        ]

    invoice = E.Invoice(
        CBC.CustomizationID(EN16931_ID),
        CBC.ID(get("invoice_id")),
        CBC.IssueDate(get("issue_date")),
        *optional(get("due_date"), CBC.DueDate),
        CBC.InvoiceTypeCode(get("invoice_type_code") or "380"),
        CBC.DocumentCurrencyCode(currency),
        *optional(get("buyer_reference"), CBC.BuyerReference),
        *optional(get("order_reference"), lambda v: CAC.OrderReference(CBC.ID(v))),
        *optional(get("contract_reference"), lambda v: CAC.ContractDocumentReference(CBC.ID(v))),
        CAC.AccountingSupplierParty(party("supplier")),
        CAC.AccountingCustomerParty(party("customer")),
        *payment_means,
        *optional(get("payment_terms_note"), lambda v: CAC.PaymentTerms(CBC.Note(v))),
        CAC.TaxTotal(
            CBC.TaxAmount(totals.tax, **amount),
            *(
                CAC.TaxSubtotal(
                    CBC.TaxableAmount(group.taxable, **amount),
                    CBC.TaxAmount(group.tax, **amount),
                    tax_category(CAC.TaxCategory, group.category, group.percent),
                )
                for group in totals.tax_groups
            ),
        ),
        CAC.LegalMonetaryTotal(
            CBC.LineExtensionAmount(totals.net, **amount),
            CBC.TaxExclusiveAmount(totals.tax_exclusive, **amount),
            CBC.TaxInclusiveAmount(totals.tax_inclusive, **amount),
            CBC.PayableAmount(totals.payable, **amount),
        ),
        *line_elements,
    )
    xml = etree.tostring(invoice, pretty_print=True, xml_declaration=True, encoding="UTF-8").decode()
    return xml, totals.notes
