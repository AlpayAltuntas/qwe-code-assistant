"""Reads an invoice of any supported format into the canonical header and line
fields (see mapping.py), the opposite of the builders.

A reader keeps track of what it used. Everything else that carries a value ends
up in `left_over`, so a conversion can say what it lost instead of hiding it.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from decimal import Decimal

from mcp_server import edifact, x12
from mcp_server.edifact import Segment
from mcp_server.safe_xml import parse_xml
from mcp_server.totals import plain, to_decimal
from mcp_server.ubl_tr import INVOICE_TYPES, VAT_CODE, is_ubl_tr


class NotConvertible(ValueError):
    """The document can't be read as one invoice."""


@dataclass
class Invoice:
    header: dict = field(default_factory=dict)
    lines: list[dict] = field(default_factory=list)
    left_over: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


# Units that EN 16931's code list (UN/ECE Rec 20) spells differently.
_UNITS = {"PCE": "H87", "PC": "H87"}


def _unit(code: str) -> str:
    return _UNITS.get(code, code)


def _iso_date(value: str) -> str:
    if len(value) == 6 and value.isdigit():
        value = f"20{value}"
    if len(value) >= 8 and value[:8].isdigit():
        return f"{value[0:4]}-{value[4:6]}-{value[6:8]}"
    return value


def _price_per_unit(price: str, basis: str) -> str:
    """Prices can be stated per 100 or per 1000 pieces."""
    amount, per = to_decimal(price), to_decimal(basis)
    if amount is None or not per or per == 1:
        return price
    return plain((amount / per).quantize(Decimal("0.000001")))


def _given(values: dict) -> dict:
    return {name: value for name, value in values.items() if value}


# --- XML formats ---


def _local(element) -> str:
    return element.tag.rpartition("}")[2]


class _Xml:
    def __init__(self, text: str) -> None:
        self.root = parse_xml(text)
        self._used: set[int] = set()
        self._values: set[str] = set()

    def all(self, start, path: str) -> list:
        found = [start]
        for name in path.split("/"):
            found = [child for element in found for child in element if _local(child) == name]
        return found

    def take(self, start, *paths: str, where: Callable | None = None) -> str:
        """The first of these paths that has a value."""
        for path in paths:
            for element in self.all(start, path) if start is not None else []:
                value = (element.text or "").strip()
                if value and (where is None or where(element)):
                    self._used.add(id(element))
                    self._values.add(value)
                    return value
        return ""

    def left_over(self, ignored: set[str]) -> list[str]:
        """Unused values as "Parent/Element", once each. `ignored` names elements
        whose content is technical or worked out again. A repeated value, like a
        name given twice, isn't lost."""
        found: dict[str, None] = {}

        def walk(element, parent: str) -> None:
            name = _local(element)
            if name in ignored or f"{parent}/{name}" in ignored:
                return
            for child in element:
                walk(child, name)
            value = (element.text or "").strip()
            repeated = len(value) > 3 and value in self._values
            if value and len(element) == 0 and id(element) not in self._used and not repeated:
                found[f"{parent}/{name}"] = None

        for child in self.root:
            walk(child, _local(self.root))
        return list(found)


_UBL_IGNORED = {
    "UBLExtensions", "UBLVersionID", "CustomizationID", "ProfileID", "UUID", "CopyIndicator", "Signature",
    "LineCountNumeric", "TaxScheme", "Country/Name", "TaxTotal/TaxAmount",
    "LegalMonetaryTotal/LineExtensionAmount", "TaxSubtotal/TaxableAmount", "TaxSubtotal/TaxAmount",
    "TaxSubtotal/Percent", "TaxSubtotal/CalculationSequenceNumeric", "TaxCategory/ID", "TaxCategory/Percent",
    "OrderReference/IssueDate", "ContractDocumentReference/IssueDate",
}  # fmt: skip


def _read_ubl(text: str) -> Invoice:
    xml = _Xml(text)
    root, take = xml.root, xml.take
    if _local(root) != "Invoice":
        raise NotConvertible(f"this is a {_local(root)}, only invoices can be converted")
    turkish = is_ubl_tr(root)
    notes: list[str] = []

    type_code = take(root, "InvoiceTypeCode")
    if turkish:
        codes = {name: code for code, name in INVOICE_TYPES.items()}
        if type_code not in codes:
            notes.append(f"invoice type {type_code[:20]} exists only in Turkey: converted as an ordinary invoice (380)")
        type_code = codes.get(type_code, "380")

    def party(role: str, path: str) -> dict:
        parties = xml.all(root, f"{path}/Party")
        element = parties[0] if parties else None
        name = take(element, "PartyName/Name", "PartyLegalEntity/RegistrationName")
        if not name:
            name = " ".join(filter(None, (take(element, "Person/FirstName"), take(element, "Person/FamilyName"))))
        tax_id = take(element, "PartyTaxScheme/CompanyID")
        if turkish:  # EN 16931 wants the country in front
            number = take(element, "PartyIdentification/ID", where=lambda e: e.get("schemeID") in ("VKN", "TCKN"))
            tax_id = f"TR{number}" if number else tax_id
        return {
            f"{role}_name": name,
            f"{role}_street": take(element, "PostalAddress/StreetName"),
            f"{role}_city": take(element, "PostalAddress/CityName"),
            f"{role}_postal_zone": take(element, "PostalAddress/PostalZone"),
            f"{role}_country_code": take(element, "PostalAddress/Country/IdentificationCode"),
            f"{role}_tax_id": tax_id,
            f"{role}_email": take(element, "Contact/ElectronicMail"),
        }

    currency = take(root, "DocumentCurrencyCode")
    header = {
        "invoice_id": take(root, "ID"),
        "issue_date": take(root, "IssueDate"),
        "due_date": take(root, "DueDate", "PaymentMeans/PaymentDueDate"),
        "invoice_type_code": type_code,
        "currency": currency,
        "buyer_reference": take(root, "BuyerReference"),
        "order_reference": take(root, "OrderReference/ID"),
        "contract_reference": take(root, "ContractDocumentReference/ID"),
        "payment_means_code": take(root, "PaymentMeans/PaymentMeansCode"),
        "payment_id": take(root, "PaymentMeans/PaymentID", "PaymentMeans/InstructionNote"),
        "payment_terms_note": take(root, "PaymentTerms/Note"),
        **party("supplier", "AccountingSupplierParty"),
        **party("customer", "AccountingCustomerParty"),
        "tax_exclusive_amount": take(root, "LegalMonetaryTotal/TaxExclusiveAmount"),
        "tax_inclusive_amount": take(root, "LegalMonetaryTotal/TaxInclusiveAmount"),
        # There can be a second one in the seller's accounting currency.
        "tax_total_amount": take(root, "TaxTotal/TaxAmount", where=lambda e: e.get("currencyID") in (currency, None)),
        "payable_amount": take(root, "LegalMonetaryTotal/PayableAmount"),
    }

    def tax(line) -> tuple[str, str]:
        if not turkish:
            path = "Item/ClassifiedTaxCategory"
            return take(line, f"{path}/ID"), take(line, f"{path}/Percent")
        for subtotal in xml.all(line, "TaxTotal/TaxSubtotal"):
            if take(subtotal, "TaxCategory/TaxScheme/TaxTypeCode") == VAT_CODE:
                return "", take(subtotal, "Percent")
        return "", ""

    lines = []
    for element in xml.all(root, "InvoiceLine"):
        category, percent = tax(element)
        quantity = xml.all(element, "InvoicedQuantity")
        price, basis = take(element, "Price/PriceAmount"), take(element, "Price/BaseQuantity")
        lines.append(
            _given(
                {
                    "id": take(element, "ID"),
                    "item_name": take(element, "Item/Name"),
                    "item_description": take(element, "Item/Description"),
                    "buyers_item_id": take(element, "Item/BuyersItemIdentification/ID"),
                    "sellers_item_id": take(element, "Item/SellersItemIdentification/ID"),
                    "quantity": take(element, "InvoicedQuantity"),
                    "unit_code": quantity[0].get("unitCode") if quantity else "",
                    "line_extension_amount": take(element, "LineExtensionAmount"),
                    "price_amount": _price_per_unit(price, basis),
                    "tax_category_id": category,
                    "tax_percent": percent,
                }
            )
        )
    left_over = xml.left_over(_UBL_IGNORED)
    if turkish:
        foreign = {  # other taxes than VAT, which would otherwise look like recomputed amounts
            code.text.strip()[:4]
            for code in root.iter()
            if _local(code) == "TaxTypeCode" and code.text and code.text.strip() != VAT_CODE
        }
        left_over += [f"tax {code}" for code in sorted(foreign)]
    return Invoice(_given(header), lines, left_over, notes)


_CII_IGNORED = {
    "ExchangedDocumentContext", "LineTotalAmount",
    "ApplicableTradeTax/TypeCode", "ApplicableTradeTax/CalculatedAmount", "ApplicableTradeTax/BasisAmount",
    "ApplicableTradeTax/CategoryCode", "ApplicableTradeTax/RateApplicablePercent",
    "ApplicableTradeTax/DueDateTypeCode",
}  # fmt: skip


def _read_cii(text: str) -> Invoice:
    xml = _Xml(text)
    root, take = xml.root, xml.take

    def first(path: str):
        found = xml.all(root, path)
        return found[0] if found else None

    document = first("ExchangedDocument")
    trade = "SupplyChainTradeTransaction"
    agreement = first(f"{trade}/ApplicableHeaderTradeAgreement")
    settlement = first(f"{trade}/ApplicableHeaderTradeSettlement")
    totals = "SpecifiedTradeSettlementHeaderMonetarySummation"

    def party(role: str, name: str) -> dict:
        country = take(agreement, f"{name}/PostalTradeAddress/CountryID")
        return {
            f"{role}_name": take(agreement, f"{name}/Name"),
            f"{role}_street": take(agreement, f"{name}/PostalTradeAddress/LineOne"),
            f"{role}_city": take(agreement, f"{name}/PostalTradeAddress/CityName"),
            f"{role}_postal_zone": take(agreement, f"{name}/PostalTradeAddress/PostcodeCode"),
            f"{role}_country_code": "" if country == "XX" else country,  # what our builder writes for "unknown"
            f"{role}_tax_id": take(
                agreement, f"{name}/SpecifiedTaxRegistration/ID", where=lambda e: e.get("schemeID") == "VA"
            ),
            f"{role}_email": take(agreement, f"{name}/DefinedTradeContact/EmailURIUniversalCommunication/URIID"),
        }

    currency = take(settlement, "InvoiceCurrencyCode")
    terms = "SpecifiedTradePaymentTerms"
    header = {
        "invoice_id": take(document, "ID"),
        "issue_date": _iso_date(take(document, "IssueDateTime/DateTimeString")),
        "due_date": _iso_date(take(settlement, f"{terms}/DueDateDateTime/DateTimeString")),
        "invoice_type_code": take(document, "TypeCode"),
        "currency": currency,
        "buyer_reference": take(agreement, "BuyerReference"),
        "order_reference": take(agreement, "BuyerOrderReferencedDocument/IssuerAssignedID"),
        "contract_reference": take(agreement, "ContractReferencedDocument/IssuerAssignedID"),
        "payment_means_code": take(settlement, "SpecifiedTradeSettlementPaymentMeans/TypeCode"),
        "payment_id": take(settlement, "PaymentReference"),
        "payment_terms_note": take(settlement, f"{terms}/Description"),
        **party("supplier", "SellerTradeParty"),
        **party("customer", "BuyerTradeParty"),
        "tax_exclusive_amount": take(settlement, f"{totals}/TaxBasisTotalAmount"),
        "tax_inclusive_amount": take(settlement, f"{totals}/GrandTotalAmount"),
        "tax_total_amount": take(
            settlement, f"{totals}/TaxTotalAmount", where=lambda e: e.get("currencyID") in (currency, None)
        ),
        "payable_amount": take(settlement, f"{totals}/DuePayableAmount"),
    }
    lines = []
    for element in xml.all(root, f"{trade}/IncludedSupplyChainTradeLineItem"):
        price = "SpecifiedLineTradeAgreement/NetPriceProductTradePrice"
        tax = "SpecifiedLineTradeSettlement/ApplicableTradeTax"
        quantity = xml.all(element, "SpecifiedLineTradeDelivery/BilledQuantity")
        lines.append(
            _given(
                {
                    "id": take(element, "AssociatedDocumentLineDocument/LineID"),
                    "item_name": take(element, "SpecifiedTradeProduct/Name"),
                    "item_description": take(element, "SpecifiedTradeProduct/Description"),
                    "buyers_item_id": take(element, "SpecifiedTradeProduct/BuyerAssignedID"),
                    "sellers_item_id": take(element, "SpecifiedTradeProduct/SellerAssignedID"),
                    "quantity": take(element, "SpecifiedLineTradeDelivery/BilledQuantity"),
                    "unit_code": quantity[0].get("unitCode") if quantity else "",
                    "line_extension_amount": take(
                        element,
                        "SpecifiedLineTradeSettlement/SpecifiedTradeSettlementLineMonetarySummation/LineTotalAmount",
                    ),
                    "price_amount": _price_per_unit(
                        take(element, f"{price}/ChargeAmount"), take(element, f"{price}/BasisQuantity")
                    ),
                    "tax_category_id": take(element, f"{tax}/CategoryCode"),
                    "tax_percent": take(element, f"{tax}/RateApplicablePercent"),
                }
            )
        )
    return Invoice(_given(header), lines, xml.left_over(_CII_IGNORED))


# --- Segment formats ---


def _part(segment: Segment, element: int, component: int = 0) -> str:
    try:
        return segment.elements[element][component].strip()
    except IndexError:
        return ""


def _one_message(segments: list[Segment], tag: str) -> None:
    count = sum(s.tag == tag for s in segments)
    if count > 1:
        raise NotConvertible(f"this contains {count} invoices, convert them one at a time")


def _describe(segments: Iterable[Segment], descriptions: dict[str, str]) -> list[str]:
    """Unused segments, by tag and qualifier, once each. Only known tags and
    plausible qualifiers are repeated: this text is shown as our own words."""
    found = {}
    for s in segments:
        code = _part(s, 0)
        qualifier = code if len(code) <= 3 and code.isalnum() else "?"
        if not s.raw:  # part of a segment that was used otherwise
            found[s.tag] = None
            continue
        name = f"{s.tag}+{qualifier}" if s.tag in ("MOA", "DTM", "NAD", "RFF", "N1", "REF", "QTY") else s.tag
        found[f"{name} ({descriptions[s.tag]})" if s.tag in descriptions else "unknown segments"] = None
    return list(found)


_EDIFACT_TECHNICAL = {"UNA", "UNB", "UNH", "UNS", "UNT", "UNZ", "CNT"}
_EDIFACT_DERIVED = {"79", "124", "125"}  # net total and tax breakdown, worked out again from the lines


def _read_edifact(text: str) -> Invoice:
    segments = edifact.tokenize(text).segments
    _one_message(segments, "UNH")
    head, groups = edifact.group_segments(segments)
    header: dict = {}
    unused: list[Segment] = []
    notes: list[str] = []
    amounts: dict[str, str] = {}
    role = ""  # of the party that RFF and COM segments belong to

    for s in head:
        qualifier, value = _part(s, 0), _part(s, 0, 1)
        if s.tag == "NAD":
            role = {"SU": "supplier", "SE": "supplier", "BY": "customer"}.get(qualifier, "")
            if not role or f"{role}_name" in header:
                role = ""
                unused.append(s)
                continue
            # The name is in C080, or in the first line of the older, unstructured C058.
            name = " ".join(filter(None, (part.strip() for part in s.elements[3]))) if len(s.elements) > 3 else ""
            name = name or _part(s, 2)
            if not name and _part(s, 1):
                name = f"Party {_part(s, 1)}"
                notes.append(f"the {role} is only given as number {_part(s, 1)}, without a name")
            street = " ".join(filter(None, s.elements[4])) if len(s.elements) > 4 else ""
            header |= {
                f"{role}_name": name,
                f"{role}_street": street,
                f"{role}_city": _part(s, 5),
                f"{role}_postal_zone": _part(s, 7),
                f"{role}_country_code": _part(s, 8),
            }
        elif s.tag == "RFF" and role and qualifier == "VA":
            header[f"{role}_tax_id"] = value
        elif s.tag == "COM" and role and value == "EM":
            header[f"{role}_email"] = qualifier
        elif s.tag == "CTA" and role:
            if _part(s, 1) or _part(s, 1, 1):  # names a person
                unused.append(s)
        else:
            role = ""
            if s.tag == "BGM":
                header |= {"invoice_type_code": qualifier, "invoice_id": _part(s, 1)}
            elif s.tag == "DTM" and qualifier in ("137", "13"):
                header["issue_date" if qualifier == "137" else "due_date"] = _iso_date(value)
            elif s.tag == "CUX":
                header["currency"] = value
            elif s.tag == "RFF" and qualifier in ("ON", "CT"):
                header["order_reference" if qualifier == "ON" else "contract_reference"] = value
            elif s.tag == "MOA" and qualifier in {"77", "9", "128", "176"} | _EDIFACT_DERIVED:
                amounts.setdefault(qualifier, value)
            elif s.tag == "PAT" and not any(any(e) for e in s.elements[1:]):
                pass  # only introduces the due date
            elif s.tag != "TAX" and s.tag not in _EDIFACT_TECHNICAL:
                unused.append(s)
    header["payable_amount"] = amounts.get("77") or amounts.get("9") or amounts.get("128")
    header["tax_total_amount"] = amounts.get("176")

    lines = []
    for number, group in enumerate(groups, start=1):
        line: dict = {}
        for s in group:
            qualifier, value = _part(s, 0), _part(s, 0, 1)
            if s.tag == "LIN":
                line["id"] = qualifier or str(number)
                item = _part(s, 2)
                if item and not item.isdigit():
                    line["item_name"] = item
                elif item:
                    unused.append(Segment("item number (LIN)", [], ""))
            elif s.tag == "IMD" and len(s.elements) > 2:
                texts = s.elements[2][3:] if any(s.elements[2][3:]) else s.elements[2]
                description = " ".join(filter(None, texts))
                if "item_name" not in line:
                    line["item_name"] = description
                elif description != line["item_name"]:
                    line["item_description"] = f"{line.get('item_description', '')} {description}".strip()
            elif s.tag == "PIA" and any(len(e) > 1 and e[1] in ("SA", "IN") for e in s.elements[1:]):
                for element in s.elements[1:]:
                    kind = {"SA": "sellers_item_id", "IN": "buyers_item_id"}.get(element[1] if len(element) > 1 else "")
                    if kind:
                        line[kind] = element[0]
            elif s.tag == "QTY" and qualifier == "47":
                line |= {"quantity": value, "unit_code": _unit(_part(s, 0, 2))}
            elif s.tag == "MOA" and qualifier == "203":
                line["line_extension_amount"] = value
            elif s.tag == "PRI" and "price_amount" not in line:
                line["price_amount"] = _price_per_unit(value, _part(s, 0, 4))
            elif s.tag == "TAX":
                line |= {"tax_percent": _part(s, 4, 3), "tax_category_id": _part(s, 5)}
            elif not (s.tag == "MOA" and qualifier in _EDIFACT_DERIVED):
                unused.append(s)
        lines.append(_given(line))
    return Invoice(_given(header), lines, _describe(unused, edifact.SEGMENT_DESCRIPTIONS), notes)


_X12_TECHNICAL = {"ISA", "GS", "ST", "SE", "GE", "IEA", "CTT"}


def _read_x12(text: str) -> Invoice:
    segments = x12.tokenize(text).segments
    _one_message(segments, "ST")
    head, groups = x12.group_lines(segments)
    present = {_part(s, 0) for s in head if s.tag == "N1"}
    customer = "BY" if "BY" in present else "BT"  # the buyer, or whoever is billed
    header: dict = {}
    unused: list[Segment] = []
    taxes: list[Decimal] = []
    role = ""

    for s in head:
        qualifier = _part(s, 0)
        if s.tag == "N1":
            role = {"SE": "supplier", "SU": "supplier", "VN": "supplier", customer: "customer"}.get(qualifier, "")
            if not role or f"{role}_name" in header:
                role = "other"  # its address belongs to it, not to the party before
                unused.append(s)
            else:
                header[f"{role}_name"] = _part(s, 1)
        elif role == "other" and s.tag in ("N2", "N3", "N4", "REF", "PER"):
            continue  # reported with its N1
        elif role and s.tag == "N3":
            header[f"{role}_street"] = " ".join(filter(None, (_part(s, 0), _part(s, 1))))
        elif role and s.tag == "N4":
            header |= {
                f"{role}_city": qualifier,
                f"{role}_postal_zone": _part(s, 2),
                f"{role}_country_code": _part(s, 3),
            }
            if _part(s, 1):
                unused.append(Segment("state or province (N4)", [], ""))
        elif role and s.tag == "REF" and qualifier == "VX":
            header[f"{role}_tax_id"] = _part(s, 1)
        elif role and s.tag == "PER" and "EM" in (_part(s, 2), _part(s, 4)):
            header[f"{role}_email"] = _part(s, 3) if _part(s, 2) == "EM" else _part(s, 5)
        elif s.tag == "BIG":
            header |= {
                "issue_date": _iso_date(qualifier),
                "invoice_id": _part(s, 1),
                "order_reference": _part(s, 3),
                "invoice_type_code": "381" if _part(s, 6) in ("CN", "CR") else "380",
            }
        elif s.tag == "CUR":
            header["currency"] = _part(s, 1)
        elif s.tag == "ITD":
            header |= {"due_date": _iso_date(_part(s, 5)), "payment_terms_note": _part(s, 11)}
            if _part(s, 2) or _part(s, 3):
                unused.append(Segment("payment discount (ITD)", [], ""))
        elif s.tag == "TDS":
            total = to_decimal(qualifier)  # two implied decimals
            header["payable_amount"] = "" if total is None else f"{total / 100:.2f}"
        elif s.tag == "TXI":
            taxes.append(to_decimal(_part(s, 1)) or Decimal(0))
        elif s.tag not in _X12_TECHNICAL:
            unused.append(s)
    if taxes:
        header["tax_total_amount"] = f"{sum(taxes):.2f}"

    lines = []
    for group in groups:
        item = group[0]
        ids = {_part(item, i): _part(item, i + 1) for i in range(5, len(item.elements) - 1, 2)}
        line = {
            "id": _part(item, 0),
            "quantity": _part(item, 1),
            "unit_code": _unit(_part(item, 2)),
            "price_amount": _part(item, 3),
            "sellers_item_id": ids.pop("VP", "") or ids.pop("VN", ""),
            "buyers_item_id": ids.pop("BP", "") or ids.pop("IN", ""),
        }
        if any(ids.values()):
            unused.append(Segment("item number (IT1)", [], ""))
        for s in group[1:]:
            if s.tag == "PID" and _part(s, 4):
                target = "item_description" if line.get("item_name") else "item_name"
                line[target] = f"{line.get(target, '')} {_part(s, 4)}".strip()
            elif s.tag == "TXI" and _part(s, 2):
                line["tax_percent"] = _part(s, 2)
            elif s.tag == "PAM" and _part(s, 3) == "1":
                line["line_extension_amount"] = _part(s, 4)
            else:
                unused.append(s)
        lines.append(_given(line))
    return Invoice(_given(header), lines, _describe(unused, x12.SEGMENT_DESCRIPTIONS))


READERS: dict[str, Callable[[str], Invoice]] = {
    "edifact": _read_edifact,
    "x12": _read_x12,
    "ubl": _read_ubl,
    "ubl-tr": _read_ubl,
    "cii": _read_cii,
}


def read(text: str, text_format: str) -> Invoice:
    invoice = READERS[text_format](text)
    if not invoice.header.get("currency"):
        currency = "USD" if text_format == "x12" else "EUR"
        invoice.header["currency"] = currency
        invoice.notes.append(f"no currency is stated: {currency} was assumed, check it")
    return invoice
