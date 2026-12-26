"""ANSI X12 810 (Invoice, version 004010): tokenizer, structural and
arithmetic checks, writer. Same scope and approach as edifact.py: the
segments ordinary invoices use, not the full implementation guide (which is
proprietary, so it can't be bundled or cited).
"""

from decimal import Decimal

from mcp_server.edifact import ParseResult, Segment, group_segments, segments_to_ir
from mcp_server.findings import Finding, has_errors
from mcp_server.ir import Node
from mcp_server.totals import resolve_totals, to_decimal

ISA_LENGTH = 106  # fixed width, which is how the delimiters are discovered

SEGMENT_DESCRIPTIONS = {
    "ISA": "Interchange control header",
    "GS": "Functional group header",
    "ST": "Transaction set header",
    "BIG": "Beginning segment for invoice",
    "NTE": "Note/special instruction",
    "CUR": "Currency",
    "REF": "Reference identification",
    "PER": "Administrative communications contact",
    "N1": "Name",
    "N2": "Additional name information",
    "N3": "Address information",
    "N4": "Geographic location",
    "ITD": "Terms of sale",
    "DTM": "Date/time reference",
    "FOB": "F.O.B. related instructions",
    "IT1": "Baseline item data (invoice)",
    "CTP": "Pricing information",
    "PAM": "Period amount",
    "PID": "Product/item description",
    "PO4": "Item physical details",
    "TDS": "Total monetary value summary",
    "TXI": "Tax information",
    "CAD": "Carrier detail",
    "AMT": "Monetary amount",
    "SAC": "Service, promotion, allowance, or charge",
    "ISS": "Invoice shipment summary",
    "CTT": "Transaction totals",
    "SE": "Transaction set trailer",
    "GE": "Functional group trailer",
    "IEA": "Interchange control trailer",
}

SUPPORTED_HEADER_FIELDS = {
    "invoice_id",
    "issue_date",
    "due_date",
    "currency",
    "order_reference",
    "payment_terms_note",
    "tax_total_amount",
    "tax_percent",
    "payable_amount",
    *(
        f"{party}_{part}"
        for party in ("supplier", "customer")
        for part in ("name", "street", "city", "postal_zone", "country_code", "tax_id", "email")
    ),
}
SUPPORTED_LINE_FIELDS = {
    "item_name",
    "item_description",
    "buyers_item_id",
    "sellers_item_id",
    "quantity",
    "unit_code",
    "price_amount",
    "line_extension_amount",
    "tax_percent",
}


def tokenize(text: str) -> ParseResult:
    body = text.strip()
    element_sep, component_sep, terminator = "*", ">", "~"
    if body.startswith("ISA") and len(body) >= ISA_LENGTH:
        element_sep, component_sep, terminator = body[3], body[104], body[105]
    segments = []
    for raw in body.split(terminator):
        raw = raw.strip()
        if not raw:
            continue
        tag, *elements = raw.split(element_sep)
        # ISA16 *is* the component separator, so it must not be split by it.
        parts = [[e] if tag == "ISA" else e.split(component_sep) for e in elements]
        segments.append(Segment(tag=tag, elements=parts, raw=raw))
    return ParseResult(
        segments=segments,
        separators={"element_sep": element_sep, "component_sep": component_sep, "segment_terminator": terminator},
    )


def _get(segment: Segment, position: int) -> str:
    """Element by its 1-based X12 position, e.g. BIG02 -> _get(big, 2)."""
    return segment.elements[position - 1][0].strip() if len(segment.elements) >= position else ""


def _cents(value: str) -> Decimal | None:
    """TDS amounts carry two implied decimals."""
    number = to_decimal(value)
    return None if number is None else number / 100


def group_lines(segments: list[Segment]) -> tuple[list[Segment], list[list[Segment]]]:
    return group_segments(segments, start_tag="IT1", end_tag="TDS")


def to_ir(result: ParseResult) -> Node:
    header, lines = group_lines(result.segments)
    root = segments_to_ir(header, lines)
    for segment in root.children:
        if segment.tag == "TDS":  # expose real amounts, not implied-decimal digits
            for leaf in segment.children:
                amount = _cents(leaf.value or "")
                leaf.value = leaf.value if amount is None else f"{amount:.2f}"
    return root


def _check_envelope(segments: list[Segment], start: str, end: str, start_ref: int, count_of: str | None):
    opening = [i for i, s in enumerate(segments) if s.tag == start]
    closing = [i for i, s in enumerate(segments) if s.tag == end]
    if len(opening) != len(closing):
        yield Finding("error", "unbalanced-envelope", f"{len(opening)} {start} but {len(closing)} {end} segments")
        return
    for first, last in zip(opening, closing):
        head, tail = segments[first], segments[last]
        if _get(head, start_ref) != _get(tail, 2):
            yield Finding(
                "error",
                "control-ref-mismatch",
                f"{start} control number {_get(head, start_ref)!r} does not match {end} {_get(tail, 2)!r}",
            )
        actual = (
            last - first + 1 if count_of is None else sum(s.tag == count_of for s in segments[first:last])
        )
        if _get(tail, 1) != str(actual):
            what = "segments" if count_of is None else f"{count_of} segments"
            yield Finding(
                "error", "segment-count-mismatch", f"{end} declares {_get(tail, 1)} {what} but {actual} were found"
            )


def _check_amounts(segments: list[Segment]):
    header, lines = group_lines(segments)
    ctt = next((s for s in header if s.tag == "CTT"), None)
    if ctt and _get(ctt, 1) != str(len(lines)):
        yield Finding(
            "error", "line-count-mismatch", f"CTT declares {_get(ctt, 1)} line items but {len(lines)} were found"
        )

    net = Decimal(0)
    for group in lines:
        item = group[0]
        quantity, price = to_decimal(_get(item, 2)), to_decimal(_get(item, 4))
        if quantity is None or price is None:
            yield Finding("error", "bad-line-amount", f"line {_get(item, 1)}: quantity or price is not a number")
            return
        amount = quantity * price
        stated = next((to_decimal(_get(s, 5)) for s in group if s.tag == "PAM" and _get(s, 4) == "1"), None)
        if stated is not None and abs(stated - amount) > Decimal("0.01"):
            yield Finding(
                "error",
                "line-amount-mismatch",
                f"line {_get(item, 1)}: {quantity} x {price} is {amount:.2f}, but PAM states {stated}",
            )
        net += amount if stated is None else stated

    tds = next(s for s in header if s.tag == "TDS")
    total = _cents(_get(tds, 1))
    if total is None:
        yield Finding("error", "bad-total", f"TDS total {_get(tds, 1)!r} is not a number")
    elif not any(s.tag == "SAC" for s in segments):  # charges would need their own accounting
        tax = sum((to_decimal(_get(s, 2)) or Decimal(0) for s in header if s.tag == "TXI"), Decimal(0))
        if abs(net + tax - total) > Decimal("0.01") * max(len(lines), 1):
            yield Finding(
                "error",
                "total-mismatch",
                f"line amounts plus tax come to {net + tax:.2f}, but TDS states {total:.2f}",
            )


def validate(text: str) -> list[Finding]:
    segments = tokenize(text).segments
    present = {s.tag for s in segments}
    findings = [
        Finding("error", f"missing-{tag.lower()}", f"no {tag} ({SEGMENT_DESCRIPTIONS[tag]}) segment found")
        for tag in ("ST", "BIG", "IT1", "TDS", "SE")
        if tag not in present
    ]
    for segment in segments:
        if segment.tag == "ST" and _get(segment, 1) != "810":
            findings.append(
                Finding("error", "unexpected-message-type", f"transaction set is {_get(segment, 1)!r}, not 810")
            )
        elif segment.tag == "BIG" and not (_get(segment, 1) and _get(segment, 2)):
            findings.append(Finding("error", "incomplete-big", "BIG needs an invoice date and an invoice number"))
    findings += _check_envelope(segments, "ISA", "IEA", 13, "GS")
    findings += _check_envelope(segments, "GS", "GE", 6, "ST")
    findings += _check_envelope(segments, "ST", "SE", 2, None)
    if not has_errors(findings):
        findings += _check_amounts(segments)
    return findings or [Finding("info", "ok", "structure and totals checked (X12 810)")]


def _compact_date(value: str) -> str:
    return value.replace("-", "")


def build(header: dict, lines: list[dict]) -> tuple[str, list[str]]:
    totals = resolve_totals(header, lines)
    notes = list(totals.notes)
    replaced = False

    def clean(value) -> str:
        """X12 has no escape character, so delimiters can't appear in data."""
        nonlocal replaced
        text = str(value or "")
        safe = " ".join(text.translate(str.maketrans("*>~", "   ")).split())
        replaced = replaced or safe != text
        return safe

    def row(tag: str, *elements) -> str:
        return "*".join([tag, *map(clean, elements)]).rstrip("*")

    issued = _compact_date(header["issue_date"])
    body = [
        row("ST", "810", "0001"),
        row("BIG", issued, header["invoice_id"], "", header.get("order_reference")),
        row("CUR", "SE", header.get("currency") or "EUR"),
    ]
    for party, role in (("supplier", "SE"), ("customer", "BY")):
        street, city, postal, country, tax_id, email = (
            header.get(f"{party}_{part}")
            for part in ("street", "city", "postal_zone", "country_code", "tax_id", "email")
        )
        body.append(row("N1", role, header[f"{party}_name"]))
        if street:
            body.append(row("N3", street))
        if city or postal or country:
            body.append(row("N4", city, "", postal, country))
        if tax_id:
            body.append(row("REF", "VX", tax_id))
        if email:
            body.append(row("PER", "IC", "", "EM", email))
    if header.get("due_date") or header.get("payment_terms_note"):
        due = _compact_date(header.get("due_date") or "")
        body.append(row("ITD", "01", "3", "", "", "", due, "", "", "", "", "", header.get("payment_terms_note")))

    for number, line in enumerate(totals.lines, start=1):
        ids = []
        for qualifier, name in (("VP", "sellers_item_id"), ("BP", "buyers_item_id")):
            if line.get(name):
                ids += [qualifier, line[name]]
        body.append(row("IT1", number, line["quantity"], line["unit_code"], line["price_amount"], "", *ids))
        body.append(row("TXI", "VA", "", line["tax_percent"]))
        body.append(row("PAM", "", "", "", "1", line["line_extension_amount"]))
        body.append(row("PID", "F", "08", "", "", line["item_name"]))
        if line.get("item_description"):
            body.append(row("PID", "F", "", "", "", line["item_description"]))

    payable = to_decimal(totals.payable)
    body.append(row("TDS", totals.payable if payable is None else int((payable * 100).to_integral_value())))
    body += [row("TXI", "VA", group.tax, group.percent) for group in totals.tax_groups]
    body.append(row("CTT", len(lines)))
    body.append(row("SE", len(body) + 1, "0001"))
    if replaced:
        notes.append("X12 can't carry the characters * > ~ in data (or repeated spaces): replaced with a space")

    parties = f"ZZ*{'SENDER':<15}*ZZ*{'RECEIVER':<15}"
    envelope = f"ISA*00*{'':10}*00*{'':10}*{parties}*{issued[2:]:<6.6}*0000*U*00401*000000001*0*T*>"
    group = f"GS*IN*SENDER*RECEIVER*{issued}*0000*1*X*004010"
    segments = [envelope, group, *body, "GE*1*1", "IEA*1*000000001"]
    return "~\n".join(segments) + "~", notes
