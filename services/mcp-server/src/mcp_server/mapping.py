"""Converting invoices: automatically (convert), or with a field mapping that
the user built (run_mapping). Both go through the canonical header and line
fields and share build_target.

Never writes to the user's files: returns text for review, per
docs/threat-model.md T3.
"""

import re
from dataclasses import dataclass, field

from mcp_server import ir, ubl
from mcp_server.formats import FORMATS
from mcp_server.readers import NotConvertible, read
from mcp_server.totals import money, to_decimal


@dataclass
class Conversion:
    output: str
    not_carried_over: list[str]  # what the source has and the output doesn't
    notes: list[str]


def _drop_implied(header: dict, lines: list[dict], target_format: str) -> tuple[dict, list[dict]]:
    """Leaves out what the target can't state but also implies, so that only
    real losses are reported."""
    target = FORMATS[target_format]
    implied = {"tax_exclusive_amount", "tax_inclusive_amount"}  # follow from the lines and the tax
    if header.get("invoice_type_code") == "380":  # an ordinary invoice
        implied.add("invoice_type_code")
    header = {k: v for k, v in header.items() if k in target.header_fields or k not in implied}
    if "tax_category_id" not in target.line_fields:

        def usual(line: dict) -> str:
            return "Z" if to_decimal(line.get("tax_percent")) == 0 else "S"

        lines = [
            {k: v for k, v in line.items() if k != "tax_category_id" or v != usual(line)} for line in lines
        ]
    return header, lines


def convert(content: str, source_format: str, target_format: str) -> Conversion:
    """Raises NotConvertible if there is nothing sensible to return."""
    invoice = read(content, source_format)
    header, lines = _drop_implied(invoice.header, invoice.lines, target_format)
    target = FORMATS[target_format]
    lost = sorted(set(header) - target.header_fields)
    lost += [f"line {f}" for f in sorted({f for line in lines for f in line} - target.line_fields - {"id"})]
    header = {k: v for k, v in header.items() if k in target.header_fields}
    lines = [{k: v for k, v in line.items() if k in target.line_fields | {"id"}} for line in lines]
    output, notes = build_target(header, lines, target_format)
    if output is None:
        raise NotConvertible("; ".join(notes))
    return Conversion(output, [f.replace("_", " ") for f in lost] + invoice.left_over, invoice.notes + notes)


# --- User-driven field mapping (Phase 6 mapping tool) -----------------------
#
# Unlike convert above, which knows what each format's fields mean, this lets a user specify their own source->target correspondences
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
