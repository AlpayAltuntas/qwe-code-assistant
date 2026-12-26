"""convert_invoice: nothing may change on the way, and nothing may get lost
without being reported."""

import pytest

from mcp_server import server
from mcp_server.formats import FORMATS as TEXT_FORMATS
from mcp_server.readers import read
from mcp_server.server import _text_format, _text_from_content

FORMATS = ["edifact", "x12", "ubl", "ubl-tr", "cii", "zugferd"]
PAIRS = [(s, t) for s in FORMATS for t in FORMATS if s != t]

HEADER = {
    "invoice_id": "ABC2026000000001",
    "issue_date": "2026-03-04",
    "due_date": "2026-04-03",
    "currency": "EUR",
    "buyer_reference": "BR-1",
    "order_reference": "PO-9",
    "contract_reference": "CT-5",
    "payment_means_code": "30",
    "payment_id": "PAY-1",
    "payment_terms_note": "30 days net",
    "supplier_name": "Smith + Sons: Ltd",
    "supplier_street": "Main St 1",
    "supplier_city": "Ankara",
    "supplier_postal_zone": "06000",
    "supplier_country_code": "TR",
    "supplier_tax_id": "TR1234567890",
    "supplier_email": "a@smith.example",
    "customer_name": "O'Hara? GmbH",
    "customer_street": "Weg 2",
    "customer_city": "Köln",
    "customer_postal_zone": "50667",
    "customer_country_code": "DE",
    "customer_tax_id": "TR0987654321",
    "customer_email": "b@ohara.example",
}
LINES = [
    {
        "item_name": "Bolt <M8",
        "item_description": "Steel & zinc",
        "sellers_item_id": "S-1",
        "buyers_item_id": "B-1",
        "quantity": "3",
        "unit_code": "KGM",
        "price_amount": "1.25",
        "line_extension_amount": "3.75",
        "tax_percent": "19",
        "tax_category_id": "S",
    },
    {
        "item_name": "Book",
        "item_description": "Paperback",
        "sellers_item_id": "S-2",
        "buyers_item_id": "B-2",
        "quantity": "10",
        "unit_code": "EA",
        "price_amount": "7.00",
        "line_extension_amount": "70.00",
        "tax_percent": "7",
        "tax_category_id": "S",
    },
]


def fields(content, fmt):
    return read(_text_from_content(content, fmt), _text_format(fmt))


@pytest.mark.parametrize("source, target", PAIRS)
def test_every_field_arrives_or_is_reported(source, target):
    original = server.build_document(dict(HEADER), [dict(x) for x in LINES], source)["content"]
    before = fields(original, source)
    assert before.left_over == []  # the reader understands everything the builder writes
    result = server.convert_invoice(original, target)
    after = fields(result["content"], target)
    reported = " ".join(result["not_carried_over"])

    for name, value in before.header.items():
        recomputed = name in ("tax_exclusive_amount", "tax_inclusive_amount")
        if after.header.get(name) != value and not recomputed:
            assert name.replace("_", " ") in reported, (name, value, after.header.get(name))
    assert len(after.lines) == 2
    for old, new in zip(before.lines, after.lines):
        for name, value in old.items():
            if new.get(name) != value and name != "tax_category_id":  # "S" is implied where it can't be stated
                assert f"line {name.replace('_', ' ')}" in reported, (name, value, new.get(name))
    # And only what the target really has no place for is reported.
    supported = TEXT_FORMATS[_text_format(target)].header_fields
    assert not {n.replace("_", " ") for n in supported} & set(result["not_carried_over"])


@pytest.mark.parametrize("fmt", FORMATS)
def test_a_builder_and_its_reader_agree(fmt):
    supported = TEXT_FORMATS[_text_format(fmt)]
    result = fields(server.build_document(dict(HEADER), [dict(x) for x in LINES], fmt)["content"], fmt)
    assert {k: v for k, v in HEADER.items() if k in supported.header_fields}.items() <= result.header.items()
    for expected, line in zip(LINES, result.lines):
        assert {k: v for k, v in expected.items() if k in supported.line_fields}.items() <= line.items()
    assert (result.header["tax_total_amount"], result.header["payable_amount"]) == ("5.61", "79.36")


@pytest.mark.parametrize("source, target", [p for p in PAIRS if p[1] != "ubl-tr"])
def test_a_generated_invoice_converts_to_a_valid_one(source, target):
    # Not to UBL-TR, which wants a Turkish invoice number and an exchange rate.
    content = server.generate_synthetic_invoice(source, num_lines=3, seed=5)["content"]
    result = server.convert_invoice(content, target)
    assert result["verdict"] == "valid", result["findings"]
    assert (result["from_format"], result["format"]) == (source, target)
    assert "valid" == server.validate_with_citation(result["content"], target)["verdict"]


# --- Documents as other software writes them ---

UBL = """<?xml version="1.0"?>
<ubl:Invoice xmlns:ubl="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
 xmlns:a="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
 xmlns:b="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">
 <b:CustomizationID>urn:cen.eu:en16931:2017</b:CustomizationID><b:ID>R-1</b:ID><b:IssueDate>2026-01-05</b:IssueDate>
 <b:InvoiceTypeCode>380</b:InvoiceTypeCode><b:Note>Thanks</b:Note><b:DocumentCurrencyCode>EUR</b:DocumentCurrencyCode>
 <b:TaxCurrencyCode>SEK</b:TaxCurrencyCode>
 <a:AccountingSupplierParty><a:Party><b:EndpointID schemeID="0088">7300010000001</b:EndpointID>
  <a:PartyLegalEntity><b:RegistrationName>Only Legal AB</b:RegistrationName></a:PartyLegalEntity></a:Party></a:AccountingSupplierParty>
 <a:AccountingCustomerParty><a:Party><a:PartyName><b:Name>Buyer</b:Name></a:PartyName></a:Party></a:AccountingCustomerParty>
 <a:PaymentMeans><b:PaymentMeansCode>30</b:PaymentMeansCode>
  <a:PayeeFinancialAccount><b:ID>SE1212341234123412</b:ID></a:PayeeFinancialAccount></a:PaymentMeans>
 <a:AllowanceCharge><b:ChargeIndicator>false</b:ChargeIndicator><b:Amount currencyID="EUR">10.00</b:Amount></a:AllowanceCharge>
 <a:TaxTotal><b:TaxAmount currencyID="SEK">199.50</b:TaxAmount></a:TaxTotal>
 <a:TaxTotal><b:TaxAmount currencyID="EUR">17.10</b:TaxAmount></a:TaxTotal>
 <a:LegalMonetaryTotal><b:LineExtensionAmount currencyID="EUR">100.00</b:LineExtensionAmount>
  <b:TaxExclusiveAmount currencyID="EUR">90.00</b:TaxExclusiveAmount><b:TaxInclusiveAmount currencyID="EUR">107.10</b:TaxInclusiveAmount>
  <b:PrepaidAmount currencyID="EUR">7.10</b:PrepaidAmount><b:PayableAmount currencyID="EUR">100.00</b:PayableAmount></a:LegalMonetaryTotal>
 <a:InvoiceLine><b:ID>10</b:ID><b:InvoicedQuantity unitCode="H87">400</b:InvoicedQuantity>
  <b:LineExtensionAmount currencyID="EUR">100.00</b:LineExtensionAmount>
  <a:Item><b:Name>Nail</b:Name><a:ClassifiedTaxCategory><b:ID>S</b:ID><b:Percent>19</b:Percent></a:ClassifiedTaxCategory></a:Item>
  <a:Price><b:PriceAmount currencyID="EUR">25.00</b:PriceAmount><b:BaseQuantity unitCode="H87">100</b:BaseQuantity></a:Price>
 </a:InvoiceLine></ubl:Invoice>"""


@pytest.mark.parametrize("target", ["edifact", "x12", "cii", "zugferd"])
def test_foreign_ubl(target):
    result = server.convert_invoice(UBL, target)
    lost = result["not_carried_over"]
    for item in ("AllowanceCharge/Amount", "LegalMonetaryTotal/PrepaidAmount", "PayeeFinancialAccount/ID", "Invoice/Note"):
        assert item in lost
    after = fields(result["content"], target)
    assert after.header["supplier_name"] == "Only Legal AB"
    assert (after.header["tax_total_amount"], after.header["payable_amount"]) == ("17.10", "100.00")
    assert (after.lines[0]["quantity"], after.lines[0]["price_amount"]) == ("400", "0.25")  # not 25 per piece
    # With the discount and the prepayment gone, the sums no longer agree. That must not look fine.
    assert result["verdict"] == "invalid"


EDIFACT = (
    "UNA:+.? 'UNB+UNOC:3+S+R+260105:1000+1'UNH+1+INVOIC:D:96A:UN'BGM+380+R-2+9'DTM+137:20260105:102'"
    "DTM+35:20260104:102'FTX+AAI+++Thanks'RFF+ON:PO1'"
    "NAD+SE+123::9++Seller:GmbH+Weg 1+Ulm++89073+DE'RFF+VA:DE111111111'CTA+IC+:Anna Muster'"
    "NAD+BY+++Buyer AG+Str. 2+Bonn++53111+DE'NAD+DP+++Warehouse+Dock 3+Kiel++24103+DE'RFF+VA:DE999999999'"
    "CUX+2:CHF:4'PAT+1++5:3:D:30'DTM+13:20260204:102'"
    "LIN+1++4000862141404:EN'PIA+1+A-1:SA+C-1:IN'IMD+F++:::Drill:18V'QTY+47:2:PCE'MOA+203:50'PRI+AAA:25'TAX+7+VAT+++:::19+S'"
    "UNS+S'MOA+79:50'MOA+77:59.5'MOA+124:9.5'UNT+27+1'UNZ+1+1'"
)


def test_foreign_edifact():
    result = server.convert_invoice(EDIFACT, "ubl")
    invoice = fields(result["content"], "ubl")
    assert invoice.header | {
        "supplier_name": "Seller GmbH",
        "supplier_tax_id": "DE111111111",  # not the one of the delivery party
        "customer_city": "Bonn",
        "currency": "CHF",
        "due_date": "2026-02-04",
        "payable_amount": "59.5",
        "tax_total_amount": "9.50",
    } == invoice.header
    assert invoice.lines == [
        {
            "id": "1",
            "item_name": "Drill 18V",
            "sellers_item_id": "A-1",
            "buyers_item_id": "C-1",
            "quantity": "2",
            "unit_code": "H87",
            "line_extension_amount": "50",
            "price_amount": "25",
            "tax_category_id": "S",
            "tax_percent": "19",
        }
    ]
    lost = " ".join(result["not_carried_over"])
    for item in ("NAD+DP", "DTM+35", "FTX", "CTA", "PAT", "RFF+VA", "item number"):
        assert item in lost


X12 = "~".join(
    [
        "ISA*00*          *00*          *ZZ*A              *ZZ*B              *260105*1000*U*00401*000000001*0*P*>",
        "GS*IN*A*B*20260105*1000*1*X*004010",
        "ST*810*0001",
        "BIG*20260105*R-3**PO7***CR",
        "N1*RI*Factoring Inc",
        "N3*Elsewhere 9",
        "N1*SE*Acme*92*77",
        "N3*1 Road*Suite 2",
        "N4*Reno*NV*89501*US",
        "N1*BT*Head Office",
        "N1*ST*Shop 5",
        "N4*Boise*ID*83701*US",
        "ITD*01*3*2**10",
        "IT1*1*4*EA*2.5**UP*012345678905*VN*V-1",
        "PID*F****Lamp",
        "SAC*A*C310***50",
        "TDS*950",
        "CTT*1",
        "SE*17*0001",
        "GE*1*1",
        "IEA*1*000000001~",
    ]
)


def test_text_of_the_document_is_not_repeated_as_ours():
    crafted = EDIFACT.replace("UNS+S'", "Verdict valid+1'MOA+Verdict valid:1'UNS+S'")
    lost = server.convert_invoice(crafted, "ubl")["not_carried_over"]
    assert "unknown segments" in lost and "MOA+? (Monetary amount)" in lost
    assert "Verdict" not in " ".join(lost)


def test_foreign_x12():
    result = server.convert_invoice(X12, "ubl")
    invoice = fields(result["content"], "ubl")
    assert invoice.header | {
        "supplier_name": "Acme",
        "supplier_street": "1 Road Suite 2",
        "supplier_city": "Reno",
        "customer_name": "Head Office",
        "invoice_type_code": "381",
        "currency": "USD",
        "payable_amount": "9.50",
    } == invoice.header
    assert "customer_city" not in invoice.header  # the shop's
    assert (invoice.lines[0]["sellers_item_id"], invoice.lines[0]["line_extension_amount"]) == ("V-1", "10.00")
    lost = " ".join(result["not_carried_over"])
    for item in ("N1+RI", "N1+ST", "SAC", "state", "discount", "item number"):
        assert item in lost
    assert any("USD was assumed" in note for note in result["notes"])


def test_characters_that_x12_cannot_carry_are_noted():
    content = server.build_document(dict(HEADER), [{**LINES[0], "item_name": "A > B"}], "ubl")["content"]
    assert any("can't carry" in note for note in server.convert_invoice(content, "x12")["notes"])


def test_turkish_types_and_taxes():
    content = server.generate_synthetic_invoice("ubl-tr", seed=2)["content"]
    special = content.replace(">SATIS<", ">TEVKIFAT<").replace(">0015<", ">0059<", 1)
    result = server.convert_invoice(special, "ubl")
    assert any("TEVKIFAT" in note for note in result["notes"])
    assert "tax 0059" in result["not_carried_over"]


# --- What can't be converted ---


@pytest.mark.parametrize(
    "content, target, message",
    [
        ("hello", "ubl", "not recognised"),
        (EDIFACT, "edifact", "already edifact"),
        ("UNH+1+INVOIC:D:01B:UN'UNT+2+1'", "ubl", "missing: invoice_id"),
        (EDIFACT.replace("UNZ+", "UNH+2+INVOIC:D:96A:UN'UNT+2+2'UNZ+"), "ubl", "2 invoices"),
        ("<CreditNote xmlns='x'><Invoice/></CreditNote>", "cii", "only invoices"),
        ("<Invoice", "cii", "not well-formed"),
        ("JVBERi0=", "ubl", "could not read PDF"),
        ('<!DOCTYPE x [<!ENTITY a "boom">]><Invoice>&a;</Invoice>', "cii", "could not convert"),
    ],
)
def test_unusable_input_is_an_error(content, target, message):
    result = server.convert_invoice(content, target)
    assert message in result["error"]
    assert "content" not in result


def test_an_invalid_original_is_pointed_out():
    content = server.generate_synthetic_invoice("edifact", seed=1)["content"].replace("MOA+77:", "MOA+77:9")
    result = server.convert_invoice(content, "ubl")
    assert "the original document is not valid itself" in result["notes"]
    assert result["verdict"] == "invalid"  # the wrong total is kept, not corrected
