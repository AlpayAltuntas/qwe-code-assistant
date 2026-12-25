"""UBL-TR (TR1.2), the Turkish e-Fatura / e-Arşiv profile of UBL 2.1.

Validated against the Turkish Revenue Administration's (GİB) own, stricter
XSD and its Schematron rules, plus our own check that the totals add up. Documents built here are unsigned drafts:
signing needs the issuer's financial seal, so an unsigned invoice gets a
warning rather than an error.
"""

import uuid
from decimal import Decimal
from functools import lru_cache

import xmlschema
from lxml import etree
from lxml.builder import ElementMaker

from mcp_server.config import UBL_TR_INVOICE_XSD
from mcp_server.findings import Finding, has_errors
from mcp_server.rules import check_ubl_tr
from mcp_server.safe_xml import parse_xml
from mcp_server.totals import resolve_totals, to_decimal
from mcp_server.ubl import NSMAP, SUPPORTED_HEADER_FIELDS as UBL_HEADER_FIELDS
from mcp_server.ubl import SUPPORTED_LINE_FIELDS, schema_findings

_CAC = f"{{{NSMAP['cac']}}}"
_CBC = f"{{{NSMAP['cbc']}}}"
_EXT_NS = "urn:oasis:names:specification:ubl:schema:xsd:CommonExtensionComponents-2"
_DS = "{http://www.w3.org/2000/09/xmldsig#}"

SUPPORTED_HEADER_FIELDS = UBL_HEADER_FIELDS - {"buyer_reference", "tax_category_id"}
SUPPORTED_LINE_FIELDS = SUPPORTED_LINE_FIELDS - {"tax_category_id"}

VAT_NAME, VAT_CODE = "KDV", "0015"
INVOICE_TYPES = {"380": "SATIS", "381": "IADE"}
ORDINARY_TYPES = {"SATIS", "IADE"}


def is_ubl_tr(root) -> bool:
    return (root.findtext(f"{_CBC}CustomizationID") or "").strip().startswith("TR")


@lru_cache(maxsize=1)
def _schema() -> xmlschema.XMLSchema:
    return xmlschema.XMLSchema(str(UBL_TR_INVOICE_XSD))


def _amounts(root, path: str) -> list[Decimal]:
    return [to_decimal(e.text) or Decimal(0) for e in root.findall(path)]


def _check_totals(root) -> list[Finding]:
    """GİB's rules check that totals are present and well-formed, not that they
    add up, so this does.

    A mismatch is an error on an ordinary sale or return with only KDV. Other
    invoices (withholding, export-registered, incentives, further taxes) can
    legitimately deviate, so there it is a warning."""
    legal = f"{_CAC}LegalMonetaryTotal/{_CBC}"
    line = f"{_CAC}InvoiceLine/"
    monetary = root.findall(f"{legal}*") + root.findall(f"{_CAC}TaxTotal/{_CBC}TaxAmount")
    monetary += root.findall(f"{line}{_CBC}LineExtensionAmount")
    if len({e.get("currencyID") for e in monetary}) > 1:
        return []  # not comparable

    def total(name: str) -> Decimal:
        return sum(_amounts(root, legal + name), Decimal(0))

    line_amounts = _amounts(root, f"{line}{_CBC}LineExtensionAmount")
    net = sum(line_amounts, Decimal(0))
    line_discounts = Decimal(0)
    for entry in root.findall(f"{line}{_CAC}AllowanceCharge"):
        amount = sum(_amounts(entry, f"{_CBC}Amount"), Decimal(0))
        is_charge = (entry.findtext(f"{_CBC}ChargeIndicator") or "").strip() in ("true", "1")
        line_discounts += -amount if is_charge else amount

    goods, exclusive, inclusive = (total(f"{n}Amount") for n in ("LineExtension", "TaxExclusive", "TaxInclusive"))
    payable = total("PayableAmount")
    tax = sum(_amounts(root, f"{_CAC}TaxTotal/{_CBC}TaxAmount"), Decimal(0))
    withheld = sum(_amounts(root, f"{_CAC}WithholdingTaxTotal/{_CBC}TaxAmount"), Decimal(0))
    adjusted = goods - total("AllowanceTotalAmount") + total("ChargeTotalAmount")
    # (code, stated amount, acceptable amounts, what it should be)
    checks = [
        # Issuers state the goods total before or after line discounts.
        ("line-total-mismatch", "LineExtensionAmount", goods, (net, net + line_discounts), "the sum of the lines"),
        ("net-total-mismatch", "TaxExclusiveAmount", exclusive, (adjusted, goods), "the goods total less discounts"),
        ("tax-total-mismatch", "TaxInclusiveAmount", inclusive, (exclusive + tax,), "the net amount plus tax"),
        ("payable-mismatch", "PayableAmount", payable, (inclusive - withheld,), "the total including tax"),
    ]

    tax_codes = {
        (e.text or "").strip()
        for e in root.findall(f"{_CAC}TaxTotal/{_CAC}TaxSubtotal/{_CAC}TaxCategory/{_CAC}TaxScheme/{_CBC}TaxTypeCode")
    }
    ordinary = (
        (root.findtext(f"{_CBC}InvoiceTypeCode") or "").strip() in ORDINARY_TYPES
        and tax_codes <= {VAT_CODE}
        and root.find(f"{_CAC}WithholdingTaxTotal") is None
    )
    rounding = Decimal("0.01") * max(len(line_amounts), 1)
    findings = []
    for code, name, stated, accepted, meaning in checks:
        tolerance = rounding + (abs(total("PayableRoundingAmount")) if name == "PayableAmount" else 0)
        if all(abs(stated - amount) > tolerance for amount in accepted):
            message = f"{name} states {stated:.2f}, but {meaning} is {accepted[0]:.2f}"
            if ordinary:
                findings.append(Finding("error", code, message))
            else:
                findings.append(Finding("warning", code, f"{message}; check that this invoice type allows it"))
    return findings


def validate(xml_text: str) -> list[Finding]:
    try:
        root = parse_xml(xml_text)
    except ValueError as exc:
        return [Finding("error", "not-well-formed", str(exc))]
    if not UBL_TR_INVOICE_XSD.exists():
        return [Finding("error", "rules-not-installed", "UBL-TR schema is missing: run `uv run mcp-fetch-schemas`")]

    findings = schema_findings(_schema(), root)
    if findings:
        return findings
    findings = check_ubl_tr(xml_text, (root.findtext(f"{_CBC}ProfileID") or "").strip())
    findings += _check_totals(root)
    if not has_errors(findings):
        findings.append(Finding("info", "ok", "schema, GİB rules and totals passed (UBL-TR 1.2)"))
    if root.find(f".//{_DS}SignatureValue") is None:
        findings.append(Finding("warning", "unsigned", "no digital signature: a draft until sealed by the issuer"))
    return findings


def _party_id(cbc, cac, tax_id: str):
    number = tax_id.removeprefix("TR").strip()
    return cac.PartyIdentification(cbc.ID(number, schemeID="TCKN" if len(number) == 11 else "VKN"))


def build(header: dict, lines: list[dict]) -> tuple[str, list[str]]:
    totals = resolve_totals(header, lines)
    notes = list(totals.notes)
    nsmap = {**NSMAP, "ext": _EXT_NS, "xsi": "http://www.w3.org/2001/XMLSchema-instance"}
    E = ElementMaker(namespace=NSMAP[None], nsmap=nsmap)
    CAC = ElementMaker(namespace=NSMAP["cac"], nsmap=nsmap)
    CBC = ElementMaker(namespace=NSMAP["cbc"], nsmap=nsmap)
    EXT = ElementMaker(namespace=_EXT_NS, nsmap=nsmap)
    currency = header.get("currency") or "TRY"
    amount = {"currencyID": currency}
    get = header.get

    def optional(value, build_element):
        return [build_element(value)] if value else []

    def address(party: str):
        city, country = get(f"{party}_city"), get(f"{party}_country_code") or "TR"
        country_name = "Türkiye" if country == "TR" else country
        return CAC.PostalAddress(
            *optional(get(f"{party}_street"), CBC.StreetName),
            *optional(city, CBC.CitySubdivisionName),
            *optional(city, CBC.CityName),
            *optional(get(f"{party}_postal_zone"), CBC.PostalZone),
            CAC.Country(CBC.IdentificationCode(country), CBC.Name(country_name)),
        )

    def party(name: str):
        tax_id = get(f"{name}_tax_id") or ""
        first, _, family = get(f"{name}_name").rpartition(" ")
        is_person = len(tax_id.removeprefix("TR").strip()) == 11
        return CAC.Party(
            *([_party_id(CBC, CAC, tax_id)] if tax_id else []),
            CAC.PartyName(CBC.Name(get(f"{name}_name"))),
            address(name),
            *optional(get(f"{name}_email"), lambda e: CAC.Contact(CBC.ElectronicMail(e))),
            *([CAC.Person(CBC.FirstName(first or family), CBC.FamilyName(family))] if is_person else []),
        )

    def subtotal(group):
        return CAC.TaxSubtotal(
            CBC.TaxableAmount(group.taxable, **amount),
            CBC.TaxAmount(group.tax, **amount),
            CBC.Percent(group.percent),
            # Zero-rated VAT also needs a legal exemption reason. There is no field
            # for one, so it's left out and GİB's TaxExemptionReasonCheck reports it.
            CAC.TaxCategory(CAC.TaxScheme(CBC.Name(VAT_NAME), CBC.TaxTypeCode(VAT_CODE))),
        )

    if any(get(f"{p}_city") for p in ("supplier", "customer")):
        notes.append("UBL-TR requires a district (CitySubdivisionName): the city was used, adjust if needed")

    invoice_type = get("invoice_type_code") or "380"
    signer = (get("supplier_tax_id") or "").removeprefix("TR").strip()
    # Stable for the same issuer and number, so rebuilding a draft doesn't create a "new" invoice.
    document_uuid = uuid.uuid5(uuid.NAMESPACE_URL, f"ubl-tr:{signer}:{get('invoice_id')}")

    line_elements = []
    for number, line in enumerate(totals.lines, start=1):
        [line_group] = resolve_totals({}, [line]).tax_groups
        line_elements.append(
            CAC.InvoiceLine(
                CBC.ID(str(number)),
                CBC.InvoicedQuantity(str(line["quantity"]), unitCode=line["unit_code"]),
                CBC.LineExtensionAmount(str(line["line_extension_amount"]), **amount),
                CAC.TaxTotal(CBC.TaxAmount(line_group.tax, **amount), subtotal(line_group)),
                CAC.Item(
                    *optional(line.get("item_description"), CBC.Description),
                    CBC.Name(line["item_name"]),
                    *optional(line.get("buyers_item_id"), lambda v: CAC.BuyersItemIdentification(CBC.ID(v))),
                    *optional(line.get("sellers_item_id"), lambda v: CAC.SellersItemIdentification(CBC.ID(v))),
                ),
                CAC.Price(CBC.PriceAmount(str(line["price_amount"]), **amount)),
            )
        )

    reference_date = CBC.IssueDate(get("issue_date"))
    payment_means = []
    if get("due_date") or get("payment_means_code") or get("payment_id"):
        payment_means = [
            CAC.PaymentMeans(
                CBC.PaymentMeansCode(get("payment_means_code") or "1"),
                *optional(get("due_date"), CBC.PaymentDueDate),
                *optional(get("payment_id"), CBC.InstructionNote),
            )
        ]

    invoice = E.Invoice(
        # Where the signature goes. The schema wants some element in here.
        EXT.UBLExtensions(EXT.UBLExtension(EXT.ExtensionContent(E.UnsignedDraft()))),
        CBC.UBLVersionID("2.1"),
        CBC.CustomizationID("TR1.2"),
        CBC.ProfileID("TEMELFATURA"),
        CBC.ID(get("invoice_id")),
        CBC.CopyIndicator("false"),
        CBC.UUID(str(document_uuid)),
        CBC.IssueDate(get("issue_date")),
        CBC.InvoiceTypeCode(INVOICE_TYPES.get(invoice_type, invoice_type)),
        CBC.DocumentCurrencyCode(currency),
        CBC.LineCountNumeric(str(len(lines))),
        *optional(get("order_reference"), lambda v: CAC.OrderReference(CBC.ID(v), reference_date)),
        *optional(
            get("contract_reference"),
            lambda v: CAC.ContractDocumentReference(CBC.ID(v), CBC.IssueDate(get("issue_date"))),
        ),
        *(
            [
                CAC.Signature(
                    CBC.ID(signer, schemeID="VKN_TCKN"),
                    CAC.SignatoryParty(_party_id(CBC, CAC, signer), address("supplier")),
                    CAC.DigitalSignatureAttachment(
                        CAC.ExternalReference(CBC.URI(f"#Signature_{get('invoice_id')}"))
                    ),
                )
            ]
            if signer
            else []
        ),
        CAC.AccountingSupplierParty(party("supplier")),
        CAC.AccountingCustomerParty(party("customer")),
        *payment_means,
        *optional(get("payment_terms_note"), lambda v: CAC.PaymentTerms(CBC.Note(v))),
        CAC.TaxTotal(CBC.TaxAmount(totals.tax, **amount), *map(subtotal, totals.tax_groups)),
        CAC.LegalMonetaryTotal(
            CBC.LineExtensionAmount(totals.net, **amount),
            CBC.TaxExclusiveAmount(totals.tax_exclusive, **amount),
            CBC.TaxInclusiveAmount(totals.tax_inclusive, **amount),
            CBC.PayableAmount(totals.payable, **amount),
        ),
        *line_elements,
    )
    xml = etree.tostring(invoice, pretty_print=True, xml_declaration=True, encoding="UTF-8").decode()
    return xml, notes
