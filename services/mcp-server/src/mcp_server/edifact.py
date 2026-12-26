"""Hand-rolled EDIFACT tokenizer, structural validator, and writer.

Scope: the segments that actually appear in D01B INVOIC (matches the
Phase 3 RAG corpus). No permissively-licensed EDIFACT parser was worth
depending on for this subset, so this is custom — same call the
architecture doc already made for the TS/Python split.

Deterministic only: this module never asks the LLM anything. Validation
verdicts here are the ground truth handed to validate_with_citation.
"""

from dataclasses import dataclass, field
from decimal import Decimal

from mcp_server.findings import Finding, has_errors
from mcp_server.ir import Node
from mcp_server.totals import resolve_totals, to_decimal

DEFAULT_COMPONENT_SEP = ":"
DEFAULT_ELEMENT_SEP = "+"
DEFAULT_RELEASE_CHAR = "?"
DEFAULT_SEGMENT_TERMINATOR = "'"

# Curated subset of D01B segment tags relevant to INVOIC — not exhaustive.
# For the authoritative full text, see the Phase 3 RAG corpus
# (services/router) via validate_with_citation's citations.
SEGMENT_DESCRIPTIONS: dict[str, str] = {
    "UNB": "Interchange header",
    "UNH": "Message header",
    "BGM": "Beginning of message",
    "DTM": "Date/time/period",
    "PAI": "Payment instructions",
    "ALI": "Additional information",
    "IMD": "Item description",
    "FTX": "Free text",
    "LOC": "Place/location identification",
    "GIS": "General indicator",
    "DGS": "Dangerous goods",
    "GIR": "Related identification numbers",
    "RFF": "Reference",
    "NAD": "Name and address",
    "FII": "Financial institution information",
    "SG": "Segment group",
    "CTA": "Contact information",
    "COM": "Communication contact",
    "TAX": "Duty/tax/fee details",
    "MOA": "Monetary amount",
    "PAT": "Payment terms basis",
    "PCD": "Percentage details",
    "TDT": "Details of transport",
    "TOD": "Terms of delivery or transport",
    "LIN": "Line item",
    "PIA": "Additional product id",
    "QTY": "Quantity",
    "ALC": "Allowance or charge",
    "CUX": "Currencies",
    "PRI": "Price details",
    "UNS": "Section control",
    "CNT": "Control total",
    "UNT": "Message trailer",
    "UNZ": "Interchange trailer",
}


@dataclass
class Segment:
    tag: str
    elements: list[list[str]]
    raw: str


LINE_GROUP_START_TAG = "LIN"
DETAIL_SECTION_END_TAG = "UNS"  # Section Control: marks detail -> summary transition


def group_segments(
    segments: list[Segment], start_tag: str = LINE_GROUP_START_TAG, end_tag: str = DETAIL_SECTION_END_TAG
) -> tuple[list[Segment], list[list[Segment]]]:
    """Splits a message's segments into header-scope segments and a list of
    line-item groups, using LIN as the group boundary (D01B INVOIC: each
    line item's segment group starts with LIN).

    Header scope is everything *not* inside a line group — both the
    preamble (UNH, BGM, DTM, NAD...) and the trailer (invoice-level MOA
    totals, UNS, CNT, UNT...), since both commonly carry header-level
    invoice fields. This split is what lets a mapping profile generalize:
    a field addressed within "header scope" or "relative to a line group"
    stays correct regardless of how many line items a given document has,
    unlike addressing by absolute segment index.

    The last line group's end is capped at the UNS segment (Section
    Control), which is the standard D01B marker for "detail section ends,
    summary section begins" — without it, trailing header-level segments
    (the invoice total MOA, UNS itself, UNT) would be misattributed to the
    last line item, since a flat tokenizer has no other signal that the
    detail section ended. Messages missing UNS entirely (some legacy
    generators omit it) fall back to end-of-message, which does risk that
    misattribution — a known limitation of not modeling full segment-group
    nesting (SG26 etc.) the way the real spec defines it.

    X12 has the same flat shape, so x12.py reuses this with IT1 and TDS.
    """
    uns_indices = [i for i, s in enumerate(segments) if s.tag == end_tag]
    detail_end = uns_indices[0] if uns_indices else len(segments)

    line_start_indices = [
        i for i, s in enumerate(segments) if s.tag == start_tag and i < detail_end
    ]

    line_groups: list[list[Segment]] = []
    in_line_scope = [False] * len(segments)
    for pos, start in enumerate(line_start_indices):
        end = line_start_indices[pos + 1] if pos + 1 < len(line_start_indices) else detail_end
        line_groups.append(segments[start:end])
        for i in range(start, end):
            in_line_scope[i] = True

    header_segments = [s for i, s in enumerate(segments) if not in_line_scope[i]]
    return header_segments, line_groups


@dataclass
class ParseResult:
    segments: list[Segment] = field(default_factory=list)
    separators: dict[str, str] = field(default_factory=dict)


LINE_GROUP_IR_TAG = "__line__"


def _segment_to_node(seg: Segment) -> Node:
    node = Node(tag=seg.tag)
    for ei, element in enumerate(seg.elements):
        for ci, value in enumerate(element):
            node.children.append(Node(tag=f"e{ei}.c{ci}", value=value))
    return node


def to_ir(result: ParseResult) -> Node:
    """Converts a tokenized EDIFACT message into the unified IR (see
    ir.py): header segments become the tree root's direct children;
    each detected line-item group's segments (see group_segments —
    EDIFACT's line grouping is really a *sibling range* between LIN
    markers, not real nesting) get wrapped into a synthetic __line__
    container node, so ir.build_scope's generic "is this a descendant of
    a line-tagged node" containment check works the same way it does for
    genuinely nested XML source formats — no EDIFACT-specific grouping
    logic needed downstream of this adapter."""
    return segments_to_ir(*group_segments(result.segments))


def segments_to_ir(header_segments: list[Segment], line_groups: list[list[Segment]]) -> Node:
    root = Node(tag="__root__")
    for seg in header_segments:
        root.children.append(_segment_to_node(seg))
    for group in line_groups:
        group_node = Node(tag=LINE_GROUP_IR_TAG)
        for seg in group:
            group_node.children.append(_segment_to_node(seg))
        root.children.append(group_node)
    return root


def _split_respecting_release(s: str, sep: str, release: str, *, unescape: bool = False) -> list[str]:
    """Splits on unescaped `sep`. Only the innermost split (components) may
    pass unescape=True: dropping release characters any earlier would make
    an escaped "?+" or "?:" look like a real separator to the next split."""
    parts: list[str] = []
    current: list[str] = []
    i = 0
    while i < len(s):
        ch = s[i]
        if ch == release and i + 1 < len(s):
            current.append(s[i + 1] if unescape else s[i : i + 2])
            i += 2
            continue
        if ch == sep:
            parts.append("".join(current))
            current = []
            i += 1
            continue
        current.append(ch)
        i += 1
    parts.append("".join(current))
    return parts


def _escape(value: str, separators: dict[str, str]) -> str:
    release = separators["release"]
    special = {separators["segment_terminator"], separators["element_sep"], separators["component_sep"], release}
    out = []
    for ch in value:
        if ch in special:
            out.append(release)
        out.append(ch)
    return "".join(out)


def tokenize(text: str) -> ParseResult:
    separators = {
        "component_sep": DEFAULT_COMPONENT_SEP,
        "element_sep": DEFAULT_ELEMENT_SEP,
        "release": DEFAULT_RELEASE_CHAR,
        "segment_terminator": DEFAULT_SEGMENT_TERMINATOR,
    }

    body = text
    if text.lstrip().startswith("UNA"):
        stripped = text.lstrip()
        marker = stripped[3:9]
        if len(marker) == 6:
            separators["component_sep"] = marker[0]
            separators["element_sep"] = marker[1]
            separators["release"] = marker[3]
            separators["segment_terminator"] = marker[5]
        after_una = stripped[9:]
        body = after_una.lstrip(separators["segment_terminator"]) if after_una.startswith(
            separators["segment_terminator"]
        ) else after_una

    body = body.replace("\r\n", "").replace("\n", "").replace("\r", "")

    raw_segments = _split_respecting_release(body, separators["segment_terminator"], separators["release"])

    segments: list[Segment] = []
    for raw in raw_segments:
        raw = raw.strip()
        if not raw:
            continue
        parts = _split_respecting_release(raw, separators["element_sep"], separators["release"])
        tag = parts[0]
        elements = [
            _split_respecting_release(p, separators["component_sep"], separators["release"], unescape=True)
            for p in parts[1:]
        ]
        segments.append(Segment(tag=tag, elements=elements, raw=raw))

    return ParseResult(segments=segments, separators=separators)


def validate(text: str) -> list[Finding]:
    return validate_structure(tokenize(text))


def validate_structure(result: ParseResult) -> list[Finding]:
    findings: list[Finding] = []
    segments = result.segments

    for i, seg in enumerate(segments):
        if not (2 <= len(seg.tag) <= 3 and seg.tag.isalpha() and seg.tag.isupper()):
            findings.append(
                Finding("error", "bad-tag", f"segment {i}: {seg.tag!r} is not a valid segment tag")
            )
        elif seg.tag not in SEGMENT_DESCRIPTIONS and seg.tag not in ("UNA",):
            findings.append(
                Finding(
                    "info",
                    "unknown-tag",
                    f"segment {i}: tag {seg.tag!r} isn't in the curated description set "
                    "(not necessarily invalid — see citations for the authoritative spec)",
                )
            )

    unh_indices = [i for i, s in enumerate(segments) if s.tag == "UNH"]
    unt_indices = [i for i, s in enumerate(segments) if s.tag == "UNT"]

    if not unh_indices:
        findings.append(Finding("error", "missing-unh", "no UNH (message header) segment found"))
    if not unt_indices:
        findings.append(Finding("error", "missing-unt", "no UNT (message trailer) segment found"))

    for unh_i, unt_i in zip(unh_indices, unt_indices):
        unh, unt = segments[unh_i], segments[unt_i]
        unh_ref = unh.elements[0][0] if unh.elements else None
        unt_ref = unt.elements[1][0] if len(unt.elements) > 1 else None
        if unh_ref != unt_ref:
            findings.append(
                Finding(
                    "error",
                    "control-ref-mismatch",
                    f"UNH message reference {unh_ref!r} does not match UNT reference {unt_ref!r}",
                )
            )
        expected_count = unt_i - unh_i + 1
        declared_count = unt.elements[0][0] if unt.elements else None
        if declared_count is not None and str(declared_count) != str(expected_count):
            findings.append(
                Finding(
                    "error",
                    "segment-count-mismatch",
                    f"UNT declares {declared_count} segments but {expected_count} were found "
                    f"between UNH and UNT",
                )
            )

    if unh_indices:
        unh = segments[unh_indices[0]]
        msg_type = unh.elements[1][0] if len(unh.elements) > 1 and unh.elements[1] else None
        if msg_type and msg_type != "INVOIC":
            findings.append(
                Finding(
                    "warning",
                    "unexpected-message-type",
                    f"message type is {msg_type!r}, this toolset targets INVOIC",
                )
            )

    bgm_present = any(s.tag == "BGM" for s in segments)
    if unh_indices and not bgm_present:
        findings.append(Finding("error", "missing-bgm", "no BGM (beginning of message) segment found"))

    if not has_errors(findings):
        findings += _check_amounts(segments)
    if not findings:
        findings.append(Finding("info", "ok", "structure and totals checked (EDIFACT INVOIC)"))

    return findings


def _component(segment: Segment, element: int, component: int) -> str:
    try:
        return segment.elements[element][component]
    except IndexError:
        return ""


def _amount(segments: list[Segment], *qualifiers: str) -> Decimal | None:
    """The first MOA amount with one of these qualifiers, in order of preference."""
    for qualifier in qualifiers:
        for s in segments:
            if s.tag == "MOA" and _component(s, 0, 0) == qualifier:
                return to_decimal(_component(s, 0, 1))
    return None


def _check_amounts(segments: list[Segment]) -> list[Finding]:
    """Arithmetic on the stated amounts. Only compares amounts the message
    actually states, and leaves out messages with allowances or charges
    (ALC), whose effect on the totals depends on the trading agreement."""
    if any(s.tag == "ALC" for s in segments):
        return []
    findings: list[Finding] = []
    header, lines = group_segments(segments)

    line_amounts = []
    for number, group in enumerate(lines, start=1):
        amount = _amount(group, "203")
        line_amounts.append(amount)
        qty = next((s for s in group if s.tag == "QTY" and _component(s, 0, 0) == "47"), None)
        pri = next((s for s in group if s.tag == "PRI"), None)
        if amount is None or qty is None or pri is None:
            continue
        quantity, price = to_decimal(_component(qty, 0, 1)), to_decimal(_component(pri, 0, 1))
        per = to_decimal(_component(pri, 0, 4)) or Decimal(1)  # price basis, e.g. "per 100"
        if quantity is None or price is None:
            findings.append(Finding("error", "bad-line-amount", f"line {number}: quantity or price is not a number"))
        elif abs(quantity * price / per - amount) > Decimal("0.01"):
            findings.append(
                Finding(
                    "error",
                    "line-amount-mismatch",
                    f"line {number}: {quantity} x {price} is {quantity * price / per:.2f}, but MOA+203 states {amount}",
                )
            )

    if not lines or any(a is None for a in line_amounts):
        return findings
    net = sum(line_amounts, Decimal(0))
    tolerance = Decimal("0.01") * len(lines)
    stated_net, tax = _amount(header, "79"), _amount(header, "176", "124")
    total = _amount(header, "77", "9", "128")
    if stated_net is not None and abs(stated_net - net) > tolerance:
        findings.append(
            Finding("error", "net-total-mismatch", f"line amounts come to {net:.2f}, but MOA+79 states {stated_net}")
        )
    expected = net + (tax or 0)
    if total is not None and abs(total - expected) > tolerance:
        findings.append(
            Finding(
                "error",
                "total-mismatch",
                f"line amounts plus tax come to {expected:.2f}, but the invoice total states {total}",
            )
        )
    return findings


def write_segments(rows: list[tuple[str, list[list[str]]]], separators: dict[str, str] | None = None) -> str:
    """Inverse of tokenize: serialize (tag, elements) rows to EDIFACT text."""
    sep = separators or {
        "component_sep": DEFAULT_COMPONENT_SEP,
        "element_sep": DEFAULT_ELEMENT_SEP,
        "release": DEFAULT_RELEASE_CHAR,
        "segment_terminator": DEFAULT_SEGMENT_TERMINATOR,
    }
    lines = []
    for tag, elements in rows:
        element_strs = [
            sep["component_sep"].join(_escape(c, sep) for c in element) for element in elements
        ]
        lines.append(sep["element_sep"].join([tag, *element_strs]) + sep["segment_terminator"])
    return "\n".join(lines)


# Canonical fields (see mapping.py) this builder has a place for. The others are
# reported as "not representable" rather than guessed at.
_PARTY_FIELDS = ("name", "street", "city", "postal_zone", "country_code", "tax_id", "email")
SUPPORTED_HEADER_FIELDS = {
    "invoice_id",
    "issue_date",
    "due_date",
    "invoice_type_code",
    "currency",
    "order_reference",
    "contract_reference",
    *(f"{party}_{f}" for party in ("supplier", "customer") for f in _PARTY_FIELDS),
    "tax_exclusive_amount",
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
    "price_amount",
    "line_extension_amount",
    "tax_category_id",
    "tax_percent",
}


def _iso_to_ccyymmdd(value: str) -> str:
    if len(value) == 10 and value[4] == "-" and value[7] == "-":
        return value[0:4] + value[5:7] + value[8:10]
    return value


def _party_rows(header: dict, party: str, qualifier: str) -> list[tuple[str, list[list[str]]]]:
    name, street, city, postal, country, tax_id, email = (header.get(f"{party}_{f}") or "" for f in _PARTY_FIELDS)
    address = [[qualifier], ["", "", "9"], [""], [name], [street], [city], [""], [postal], [country]]
    while address[-1] == [""]:
        address.pop()
    rows = [("NAD", address)]
    if tax_id:
        rows.append(("RFF", [["VA", tax_id]]))
    if email:
        rows += [("CTA", [["IC"]]), ("COM", [[email, "EM"]])]
    return rows


def build_edifact_invoic(header: dict, lines: list[dict]) -> tuple[str, list[str]]:
    """Builds a D01B INVOIC message from canonical header/line dicts.
    Returns (text, notes)."""
    totals = resolve_totals(header, lines)
    rows: list[tuple[str, list[list[str]]]] = [
        ("UNH", [["1"], ["INVOIC", "D", "01B", "UN"]]),
        ("BGM", [[header.get("invoice_type_code") or "380"], [header["invoice_id"]]]),
        ("DTM", [["137", _iso_to_ccyymmdd(header["issue_date"]), "102"]]),
    ]
    for qualifier, name in (("ON", "order_reference"), ("CT", "contract_reference")):
        if header.get(name):
            rows.append(("RFF", [[qualifier, header[name]]]))
    rows += _party_rows(header, "supplier", "SU") + _party_rows(header, "customer", "BY")
    rows.append(("CUX", [["2", header.get("currency") or "EUR", "4"]]))
    if header.get("due_date"):
        rows += [("PAT", [["1"]]), ("DTM", [["13", _iso_to_ccyymmdd(header["due_date"]), "102"]])]
    for i, line in enumerate(totals.lines, start=1):
        rows += [
            ("LIN", [[str(i)], [""], [line["item_name"], "EN"]]),
            *(
                ("PIA", [["1"], [line[name], kind]])
                for name, kind in (("sellers_item_id", "SA"), ("buyers_item_id", "IN"))
                if line.get(name)
            ),
            ("IMD", [["F"], [""], ["", "", "", line.get("item_description") or line["item_name"]]]),
            ("QTY", [["47", str(line["quantity"]), *([line["unit_code"]] if line.get("unit_code") else [])]]),
            ("MOA", [["203", str(line["line_extension_amount"])]]),
            ("PRI", [["AAA", str(line["price_amount"])]]),
            _tax_row(line["tax_percent"], line["tax_category_id"]),
        ]
    rows += [
        ("UNS", [["S"]]),
        ("MOA", [["79", totals.net]]),
        ("MOA", [["77", totals.payable]]),
        ("MOA", [["176", totals.tax]]),
    ]
    for group in totals.tax_groups:
        rows += [
            _tax_row(group.percent, group.category),
            ("MOA", [["125", group.taxable]]),
            ("MOA", [["124", group.tax]]),
        ]
    rows.append(("UNT", [[str(len(rows) + 1)], ["1"]]))
    return write_segments(rows), totals.notes


def _tax_row(percent: str, category: str) -> tuple[str, list[list[str]]]:
    return ("TAX", [["7"], ["VAT"], [""], [""], ["", "", "", percent], [category]])
