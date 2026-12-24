"""EDIFACT INVOIC (D01B) -> UBL 2.1 Invoice field mapping.

Deliberately partial: covers the segments/qualifiers that carry the core
invoice header and line-item data (BGM, DTM/137, NAD BY|SU, MOA totals
and line amounts, LIN/IMD/QTY/PRI groups). A full implementation-guideline
mapping (PEPPOL BIS, EU CEN) is hundreds of field correspondences — this
is the common subset, not the complete spec. Anything not recognized is
reported back as an "unmapped" note rather than silently dropped.

Never writes to the user's files — returns text for review, per
docs/threat-model.md T3 (all repo writes go through the editor's own
diff/apply UI, not this service).
"""

import re
from dataclasses import dataclass, field

from mcp_server import ir, ubl
from mcp_server.edifact import ParseResult
from mcp_server.formats import FORMATS
from mcp_server.totals import money, to_decimal

NAD_QUALIFIER_TO_ROLE = {"SU": "supplier", "BY": "buyer", "SE": "seller"}
MOA_TOTAL_QUALIFIERS = {"77", "128", "9"}  # invoice/payable total (best-effort, see module docstring)
MOA_LINE_QUALIFIER = "203"  # line item amount
MOA_TAX_QUALIFIER = "176"  # message total tax
MOA_DERIVED_QUALIFIERS = {"79", "124", "125"}  # net total and tax breakdown: recomputed from the lines
DTM_ISSUE_DATE_QUALIFIER = "137"
QTY_INVOICED_QUALIFIER = "47"


@dataclass
class MappingResult:
    xml: str | None
    unmapped_segments: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _dtm_to_iso(value: str, format_code: str) -> str:
    if format_code == "102" and len(value) == 8:  # CCYYMMDD
        return f"{value[0:4]}-{value[4:6]}-{value[6:8]}"
    return value


def map_edifact_invoic_to_ubl(result: ParseResult) -> MappingResult:
    segments = result.segments
    unmapped: list[str] = []
    notes: list[str] = []

    invoice_id = ""
    invoice_type_code = "380"
    issue_date = ""
    currency = "EUR"
    supplier_name = ""
    customer_name = ""
    payable_amount = ""
    tax_total_amount = ""
    lines: list[dict] = []

    current_line: dict | None = None

    def flush_line():
        nonlocal current_line
        if current_line is not None:
            current_line.setdefault("quantity", "0")
            current_line.setdefault("unit_code", "EA")
            current_line.setdefault("line_extension_amount", "0.00")
            current_line.setdefault("item_name", f"Line {current_line['id']}")
            if "price_amount" not in current_line:
                try:
                    qty = float(current_line["quantity"]) or 1.0
                    current_line["price_amount"] = f"{float(current_line['line_extension_amount']) / qty:.2f}"
                    notes.append(f"line {current_line['id']}: price derived from amount/quantity (no PRI segment)")
                except (ValueError, ZeroDivisionError):
                    current_line["price_amount"] = current_line["line_extension_amount"]
            lines.append(current_line)
            current_line = None

    for seg in segments:
        tag, els = seg.tag, seg.elements

        if tag == "BGM":
            if els:
                invoice_type_code = els[0][0] if els[0] else invoice_type_code
            if len(els) > 1:
                invoice_id = els[1][0]

        elif tag == "DTM" and els and els[0]:
            qualifier = els[0][0]
            if qualifier == DTM_ISSUE_DATE_QUALIFIER and len(els[0]) > 1:
                value = els[0][1]
                fmt = els[0][2] if len(els[0]) > 2 else ""
                issue_date = _dtm_to_iso(value, fmt)

        elif tag == "NAD" and els and els[0]:
            qualifier = els[0][0]
            role = NAD_QUALIFIER_TO_ROLE.get(qualifier)
            name = None
            if len(els) > 3 and els[3]:
                name = " ".join(c for c in els[3] if c)
            if not name and len(els) > 1 and els[1]:
                name = f"Party {els[1][0]}"
            if role == "supplier" and name:
                supplier_name = name
            elif role == "buyer" and name:
                customer_name = name
            elif not role:
                unmapped.append(seg.raw)

        elif tag == "MOA" and els and els[0]:
            qualifier = els[0][0]
            amount = els[0][1] if len(els[0]) > 1 else None
            if amount is None:
                unmapped.append(seg.raw)
            elif qualifier in MOA_TOTAL_QUALIFIERS:
                payable_amount = amount
            elif qualifier == MOA_LINE_QUALIFIER and current_line is not None:
                current_line["line_extension_amount"] = amount
            elif qualifier == MOA_TAX_QUALIFIER:
                tax_total_amount = amount
            elif qualifier in MOA_DERIVED_QUALIFIERS:
                pass
            else:
                unmapped.append(seg.raw)

        elif tag == "LIN":
            flush_line()
            line_id = els[0][0] if els and els[0] else str(len(lines) + 1)
            current_line = {"id": line_id}
            if len(els) > 2 and els[2]:
                current_line["item_name"] = els[2][0]

        elif tag == "IMD" and current_line is not None and len(els) > 2 and els[2]:
            text = " ".join(c for c in els[2] if c)
            if text:
                current_line["item_name"] = text

        elif tag == "QTY" and current_line is not None and els and els[0]:
            qualifier = els[0][0]
            if qualifier == QTY_INVOICED_QUALIFIER and len(els[0]) > 1:
                current_line["quantity"] = els[0][1]

        elif tag == "PRI" and current_line is not None and els and els[0] and len(els[0]) > 1:
            current_line["price_amount"] = els[0][1]

        elif tag == "UNS":
            flush_line()  # detail section ends here: what follows is about the whole invoice

        elif tag == "TAX" and len(els) > 4 and len(els[4]) > 3:
            if current_line is not None:
                current_line["tax_percent"] = els[4][3]
                if len(els) > 5 and els[5][0]:
                    current_line["tax_category_id"] = els[5][0]

        elif tag in ("UNH", "UNT", "UNB", "UNZ", "CUX"):
            if tag == "CUX" and els and els[0] and len(els[0]) > 1:
                currency = els[0][1]
        else:
            unmapped.append(seg.raw)

    flush_line()

    if not invoice_id or not issue_date or not supplier_name or not customer_name or not lines:
        missing = [
            name
            for name, val in [
                ("invoice id (BGM)", invoice_id),
                ("issue date (DTM+137)", issue_date),
                ("supplier name (NAD+SU)", supplier_name),
                ("customer name (NAD+BY)", customer_name),
                ("at least one line (LIN)", lines),
            ]
            if not val
        ]
        notes.append(f"could not build a complete UBL Invoice — missing: {', '.join(missing)}")
        return MappingResult(xml=None, unmapped_segments=unmapped, notes=notes)

    header = {
        "invoice_id": invoice_id,
        "issue_date": issue_date,
        "currency": currency,
        "invoice_type_code": invoice_type_code,
        "supplier_name": supplier_name,
        "customer_name": customer_name,
        "payable_amount": payable_amount,
        "tax_total_amount": tax_total_amount,
    }
    xml, build_notes = ubl.build(header, lines)
    return MappingResult(xml=xml, unmapped_segments=unmapped, notes=notes + build_notes)


# --- User-driven field mapping (Phase 6 mapping tool) -----------------------
#
# Unlike map_edifact_invoic_to_ubl above (a fixed, hardcoded correspondence
# table), this lets a user specify their own source->target correspondences
# for any format in formats.py, in either direction, via the web UI, saved as
# a reusable "mapping profile".
#
# Source references are addressed by {parent_tag, tag, occurrence} in the
# unified tree every format converts into (see ir.py), not by raw document
# position. Header
# fields are resolved against the message's header-scope content; line
# fields are resolved against *every* detected line group using the same
# relative address, producing one output line per group. That's what makes
# a saved profile generalize: apply it to an invoice with 3 line items or
# 30, and each gets mapped the same way — a profile isn't tied to the exact
# shape of the sample it was built from, only to the *pattern* (which field
# holds what, and in what position relative to each repeating line unit).
#
# A source can also be a constant (`{"kind": "constant", "value": ...}`)
# instead of a field reference — common in real mapping tools for values
# the source format doesn't carry at all (e.g. always setting a country
# code). Applied to a line target, the same constant is used for every
# generated line.
#
# The canonical field vocabulary below is shared across all target formats.
# Not every field has a home in every format; build_target reports what it had
# to drop rather than silently discarding it.

HEADER_TARGET_FIELDS = ubl.SUPPORTED_HEADER_FIELDS  # UBL has a place for every canonical field
LINE_SUBFIELDS = ubl.SUPPORTED_LINE_FIELDS
DATE_FIELDS = {"issue_date", "due_date"}
_CCYYMMDD = re.compile(r"^\d{8}$")


def _build_scope_for_source(content: str, source_format: str) -> ir.Scope:
    source = FORMATS.get(source_format)
    if source is None:
        raise ValueError(f"unsupported source format: {source_format!r}")
    return ir.build_scope(source.to_ir(content), source.line_tag)


def _add_segment_descriptions(fields: list[dict], descriptions: dict[str, str]) -> list[dict]:
    """Segment formats' synthetic "e<i>.c<j>" tags are precise but meaningless
    to a human building a mapping — someone has to know that BGM's
    second element is the invoice number, not the first. Prefixing the
    segment's curated description (the same one parse_edi/validate show)
    at least narrows "which segment is this" even though the exact
    element/component still isn't semantically named — a real EDIFACT
    schema of per-element meanings is out of scope for this pass."""
    for f in fields:
        description = descriptions.get(f["parent_tag"])
        segment_label = f"{f['parent_tag']} ({description})" if description else f["parent_tag"]
        value = f["value"] or "(empty)"
        f["label"] = f"{segment_label} / {f['tag']}#{f['occurrence']} = {value}"
    return fields


def describe_source_fields(content: str, source_format: str) -> dict:
    """Powers the mapping UI's field pickers: header-scope fields (from
    the whole message, minus line groups) and a line-item *template*
    (fields from the first detected line group only — one representative
    example, since every line group gets mapped the same relative way).
    `source_format` is a key of FORMATS. Every field — regardless of
    source format — is addressed uniformly as {parent_tag, tag,
    occurrence}; see ir.py for how EDIFACT's segment/element/component
    shape and XML's real nesting both convert into the same tree."""
    scope = _build_scope_for_source(content, source_format)
    header = ir.flatten_fields(scope.header_leaves, scope.parent_map)
    line_template = (
        ir.flatten_fields(scope.line_group_leaves[0], scope.parent_map) if scope.line_group_leaves else []
    )
    descriptions = FORMATS[source_format].segment_descriptions
    if descriptions:
        header = _add_segment_descriptions(header, descriptions)
        line_template = _add_segment_descriptions(line_template, descriptions)
    return {
        "header": header,
        "line_template": line_template,
        "line_count": len(scope.line_group_leaves),
    }


def _resolve_source_value(resolve_fn, source: dict) -> str | None:
    if source.get("kind") == "constant":
        return source.get("value")
    ref = source.get("ref")
    if not isinstance(ref, dict):
        return None
    return resolve_fn(ref)


def _resolve_values(content: str, source_format: str, field_mappings: list[dict]) -> tuple[dict, list[dict], list[str]]:
    """Format-agnostic resolution: extracts canonical header/line field
    values from any supported source format using the field_mappings'
    addresses. Returns (header_dict, line_dicts, notes)."""
    notes: list[str] = []
    header_entries: list[dict] = []
    line_entries: list[dict] = []
    for m in field_mappings:
        target = m.get("target_field", "")
        if target in HEADER_TARGET_FIELDS:
            header_entries.append(m)
        elif target.startswith("line."):
            subfield = target[len("line.") :]
            if subfield in LINE_SUBFIELDS:
                line_entries.append(m)
            else:
                notes.append(f"{target}: unknown line subfield, skipped")
        else:
            notes.append(f"{target}: unknown target field, skipped")

    try:
        scope = _build_scope_for_source(content, source_format)
    except ValueError as exc:
        notes.append(str(exc))
        return {}, [], notes

    header: dict[str, str] = {}
    for m in header_entries:
        target = m["target_field"]
        value = _resolve_source_value(
            lambda ref: ir.extract_by_ref(scope.header_leaves, scope.parent_map, ref), m.get("source", {})
        )
        if value is None:
            notes.append(f"{target}: source not found in this document, skipped")
            continue
        if target in DATE_FIELDS and _CCYYMMDD.match(value):
            value = f"{value[0:4]}-{value[4:6]}-{value[6:8]}"
        header[target] = value

    line_count = len(scope.line_group_leaves)
    if line_count == 0 and line_entries:
        notes.append("no line-item groups found in this document — 0 lines produced")

    lines: list[dict] = []
    for idx in range(line_count):
        group_leaves = scope.line_group_leaves[idx]
        line: dict[str, str] = {"id": str(idx + 1)}
        for m in line_entries:
            subfield = m["target_field"][len("line.") :]
            value = _resolve_source_value(
                lambda ref: ir.extract_by_ref(group_leaves, scope.parent_map, ref), m.get("source", {})
            )
            if value is None:
                if idx == 0:
                    notes.append(f"line.{subfield}: not found within a line group on this document")
                continue
            line[subfield] = value
        lines.append(line)

    return header, lines, notes


def _with_defaults(line: dict, number: int, notes: list[str]) -> dict:
    line = {"id": str(number), "quantity": "1", "unit_code": "EA", "item_name": f"Line {number}", **line}
    quantity = to_decimal(line["quantity"])
    price, amount = line.get("price_amount"), line.get("line_extension_amount")
    if not amount and price and quantity is not None and to_decimal(price) is not None:
        line["line_extension_amount"] = money(quantity * to_decimal(price))
        notes.append(f"line {number}: amount derived from quantity x price")
    elif not price and amount and quantity and to_decimal(amount) is not None:
        line["price_amount"] = money(to_decimal(amount) / quantity)
        notes.append(f"line {number}: price derived from amount / quantity")
    line["line_extension_amount"] = line.get("line_extension_amount") or "0.00"
    line["price_amount"] = line.get("price_amount") or "0.00"
    return line


def build_target(header: dict, lines: list[dict], target_format: str) -> tuple[str | None, list[str]]:
    """Format-agnostic target construction from resolved canonical
    header/line dicts. Returns (output_text, notes)."""
    target = FORMATS.get(target_format)
    if target is None:
        return None, [f"unsupported target format: {target_format!r}"]

    required = ["invoice_id", "issue_date", "supplier_name", "customer_name"]
    missing = [f for f in required if not header.get(f)]
    if not lines:
        missing.append("at least one line item")
    if missing:
        return None, [f"could not build output — missing: {', '.join(missing)}"]

    notes: list[str] = []
    dropped = sorted(set(header) - target.header_fields)
    if dropped:
        notes.append(f"not representable for target format {target_format!r}, dropped: {', '.join(dropped)}")
    dropped_line = sorted({name for line in lines for name in line} - target.line_fields - {"id"})
    if dropped_line:
        notes.append(
            f"line fields not representable for target format {target_format!r}, dropped: {', '.join(dropped_line)}"
        )

    completed = [_with_defaults(line, number, notes) for number, line in enumerate(lines, start=1)]
    text, build_notes = target.build(header, completed)
    return text, notes + build_notes


@dataclass
class MappingRunResult:
    output: str | None
    notes: list[str] = field(default_factory=list)


def run_mapping(content: str, source_format: str, field_mappings: list[dict], target_format: str) -> MappingRunResult:
    """The any-format-to-any-format entry point behind apply_mapping_profile:
    resolve canonical field values from `content` (in `source_format`)
    using `field_mappings`, then render them as `target_format`."""
    header, lines, resolve_notes = _resolve_values(content, source_format, field_mappings)
    output, build_notes = build_target(header, lines, target_format)
    return MappingRunResult(output=output, notes=resolve_notes + build_notes)
