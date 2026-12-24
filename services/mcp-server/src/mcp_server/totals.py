"""Resolves an invoice's tax rates and totals from whatever was supplied.

Supplied amounts always win, even when they don't add up: reporting that is
the validators' job (see rules.py), not something to paper over here. Only
missing amounts are derived.
"""

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation


def to_decimal(value) -> Decimal | None:
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def money(value: Decimal) -> str:
    return str(value.quantize(Decimal("0.01"), ROUND_HALF_UP))


def plain(value: Decimal) -> str:
    """No exponent, no trailing zeros: 19.00 -> "19"."""
    return f"{value.normalize():f}"


@dataclass
class TaxGroup:
    category: str
    percent: str
    taxable: str
    tax: str


@dataclass
class Totals:
    net: str
    tax_exclusive: str
    tax: str
    tax_inclusive: str
    payable: str
    tax_groups: list[TaxGroup]
    lines: list[dict]  # input lines, each with tax_category_id and tax_percent resolved
    notes: list[str] = field(default_factory=list)


def _default_percent(header: dict, net: Decimal, notes: list[str]) -> str:
    if header.get("tax_percent"):
        return str(header["tax_percent"])
    tax = to_decimal(header.get("tax_total_amount"))
    base = to_decimal(header.get("tax_exclusive_amount")) or net
    if tax and base:
        percent = plain((tax / base * 100).quantize(Decimal("0.01"), ROUND_HALF_UP))
        notes.append(f"tax percent derived from the tax total: {percent}%")
        return percent
    return "0"


def resolve_totals(header: dict, lines: list[dict]) -> Totals:
    notes: list[str] = []
    net = sum((to_decimal(line.get("line_extension_amount")) or Decimal(0) for line in lines), Decimal(0))

    if any(not line.get("tax_percent") for line in lines):
        default_percent = _default_percent(header, net, notes)
        if default_percent == "0" and not header.get("tax_percent"):
            notes.append("no tax rate given, treated as zero-rated")
    else:
        default_percent = "0"

    resolved: list[dict] = []
    taxable: dict[tuple[str, str], Decimal] = {}
    for line in lines:
        percent = str(line.get("tax_percent") or default_percent)
        rate = to_decimal(percent)
        if rate is not None:
            percent = plain(rate)
        category = line.get("tax_category_id") or header.get("tax_category_id") or ("Z" if rate == 0 else "S")
        resolved.append({**line, "tax_percent": percent, "tax_category_id": category})
        key = (category, percent)
        amount = to_decimal(line.get("line_extension_amount")) or Decimal(0)
        taxable[key] = taxable.get(key, Decimal(0)) + amount

    if len(taxable) == 1:  # a supplied document-level amount can only belong to the one group
        key = next(iter(taxable))
        taxable[key] = to_decimal(header.get("tax_exclusive_amount")) or taxable[key]

    groups: list[TaxGroup] = []
    tax_sum = Decimal(0)
    for (category, percent), base in taxable.items():
        tax = Decimal(money(base * (to_decimal(percent) or Decimal(0)) / 100))
        if len(taxable) == 1:
            supplied = to_decimal(header.get("tax_total_amount"))
            tax = tax if supplied is None else supplied
        tax_sum += tax
        groups.append(TaxGroup(category, percent, money(base), money(tax)))

    def supplied_or(name: str, derived: Decimal) -> str:
        return str(header.get(name) or money(derived))

    tax_exclusive = supplied_or("tax_exclusive_amount", net)
    tax = supplied_or("tax_total_amount", tax_sum)
    gross = (to_decimal(tax_exclusive) or Decimal(0)) + (to_decimal(tax) or Decimal(0))
    tax_inclusive = supplied_or("tax_inclusive_amount", gross)
    payable = supplied_or("payable_amount", to_decimal(tax_inclusive) or Decimal(0))
    return Totals(money(net), tax_exclusive, tax, tax_inclusive, payable, groups, resolved, notes)
