"""Synthetic test-invoice generation — Faker-sourced fictional data only,
never seeded from real values. `seed` makes the random choices repeatable;
dates stay relative to today so generated invoices are never in the future.

One fictional invoice, rendered by the same builders the mapping tools use.
"""

import datetime
from decimal import Decimal

from faker import Faker

from mcp_server.formats import FORMATS
from mcp_server.totals import money


def synthetic_invoice(text_format: str, seed: int | None, num_lines: int) -> tuple[dict, list[dict]]:
    fake = Faker()
    if seed is not None:
        fake.seed_instance(seed)
    turkish = text_format == "ubl-tr"
    issued = datetime.date.today() - datetime.timedelta(days=fake.random_int(0, 60))
    number = fake.random_int(10000, 99999)

    def tax_id() -> str:
        digits = "".join(str(fake.random_int(1, 9)) for _ in range(10 if turkish else 9))
        return digits if turkish else f"DE{digits}"

    country, currency, vat = ("TR", "TRY", "20") if turkish else ("DE", "EUR", "19")
    header = {
        "invoice_id": f"SYN{issued.year}{number:09d}" if turkish else str(number),
        "issue_date": issued.isoformat(),
        "due_date": (issued + datetime.timedelta(days=30)).isoformat(),
        "currency": currency,
        "order_reference": f"PO-{fake.random_int(1000, 9999)}",
        "tax_percent": vat,
    }
    for party in ("supplier", "customer"):
        header |= {
            f"{party}_name": fake.company(),
            f"{party}_street": fake.street_address(),
            f"{party}_city": fake.city(),
            f"{party}_postal_zone": f"{fake.random_int(10000, 99999)}",
            f"{party}_country_code": country,
            f"{party}_tax_id": tax_id(),
            f"{party}_email": f"billing@{fake.domain_word()}.example",
        }

    lines = []
    for _ in range(num_lines):
        quantity = fake.random_int(1, 50)
        price = Decimal(fake.random_int(100, 50000)) / 100
        lines.append(
            {
                "item_name": fake.catch_phrase(),
                "sellers_item_id": f"ART-{fake.random_int(100, 999)}",
                "quantity": str(quantity),
                "unit_code": "EA",
                "price_amount": money(price),
                "line_extension_amount": money(quantity * price),
            }
        )

    supported = FORMATS[text_format]
    return (
        {k: v for k, v in header.items() if k in supported.header_fields},
        [{k: v for k, v in line.items() if k in supported.line_fields | {"unit_code"}} for line in lines],
    )


def generate(text_format: str, seed: int | None = None, num_lines: int = 2) -> str:
    text, _notes = FORMATS[text_format].build(*synthetic_invoice(text_format, seed, num_lines))
    return text
