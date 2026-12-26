"""Official rule sets, the Schematron compiler, and totals derivation."""

import re
import subprocess
import sys

import pytest

from mcp_server import rules, ubl_tr
from mcp_server.formats import FORMATS
from mcp_server.safe_xml import parse_xml
from mcp_server.schematron import compile_schematron
from mcp_server.synth import generate
from mcp_server.totals import resolve_totals
from mcp_server.ubl import NSMAP


def errors(fmt, text):
    return {f.code for f in FORMATS[fmt].validate(text) if f.level == "error"}


def edit(text, pattern, replacement):
    changed, count = re.subn(pattern, replacement, text, count=1)
    assert count == 1
    return changed


@pytest.mark.parametrize(
    "pattern, replacement, code",
    [
        (r"<cbc:CustomizationID>TR1.2", "<cbc:CustomizationID>TR9", "CustomizationIDCheck"),
        (r"<cbc:ID>SYN", "<cbc:ID>X", "InvoiceIDCheck"),
        (r"<cbc:IssueDate>\d{4}", "<cbc:IssueDate>2999", "TimeCheck"),
        (r">SATIS<", ">NOPE<", "InvoiceTypeCodeCheck"),
        (r'currencyID="TRY"', 'currencyID="ZZZ"', "GeneralCurrencyIDCheck"),
        (r'unitCode="EA"', 'unitCode="NOPE"', "GeneralUnitCodeCheck"),
        (r"(<cbc:TaxTypeCode>)0015", r"\g<1>9999", "TaxTypeCheck"),
    ],
)
def test_ubl_tr_rules_are_enforced(pattern, replacement, code):
    text = generate("ubl-tr", seed=1)
    assert errors("ubl-tr", text) == set()
    assert code in errors("ubl-tr", edit(text, pattern, replacement))


def test_ubl_tr_earchive_profile_is_recognised():
    text = generate("ubl-tr", seed=1).replace("TEMELFATURA", "EARSIVFATURA")
    assert "ProfileIDCheck" not in errors("ubl-tr", text)


def test_turkish_document_submitted_as_ubl_gets_turkish_rules():
    codes = [f.code for f in FORMATS["ubl"].validate(generate("ubl-tr", seed=1))]
    assert sorted(codes) == ["ok", "unsigned"]


def test_zero_rated_ubl_tr_needs_an_exemption_reason():
    header = {
        "invoice_id": "ABC2026000000001",
        "issue_date": "2026-01-02",
        **{f"supplier_{k}": v for k, v in {"name": "A", "city": "Ankara", "tax_id": "1234567890"}.items()},
        **{f"customer_{k}": v for k, v in {"name": "Ada Can", "city": "Ankara", "tax_id": "12345678901"}.items()},
    }
    line = {"item_name": "X", "quantity": "1", "unit_code": "EA", "price_amount": "1", "line_extension_amount": "1"}
    text, _ = FORMATS["ubl-tr"].build(header, [line])
    assert errors("ubl-tr", text) == {"TaxExemptionReasonCheck"}


def test_repeated_rule_failures_are_merged():
    text = generate("ubl", seed=1, num_lines=3).replace("<cbc:Percent>19</cbc:Percent>", "<cbc:Percent>0</cbc:Percent>")
    findings = [f for f in FORMATS["ubl"].validate(text) if f.code == "BR-S-05"]
    assert len(findings) == 1
    assert "(3 places)" in findings[0].message


def test_schematron_rules_outside_a_pattern_are_compiled(tmp_path):
    path = tmp_path / "rules.xml"
    path.write_text(
        '<schema xmlns="http://purl.oclc.org/dsdl/schematron">'
        '<rule context="loose"><assert test="b">text</assert></rule></schema>'
    )
    assert 'match="loose"' in compile_schematron(path)


def test_unsupported_schematron_is_refused(tmp_path):
    path = tmp_path / "rules.xml"
    path.write_text(
        '<schema xmlns="http://purl.oclc.org/dsdl/schematron"><pattern><rule context="a">'
        '<report test="b">text</report></rule></pattern></schema>'
    )
    with pytest.raises(ValueError, match="unsupported"):
        compile_schematron(path)


def line(amount, **extra):
    return {"line_extension_amount": amount, **extra}


def test_totals_are_grouped_by_tax_rate():
    totals = resolve_totals({}, [line("100", tax_percent="19"), line("10", tax_percent="7.0"), line("5", tax_percent="19")])
    assert [(g.percent, g.taxable, g.tax) for g in totals.tax_groups] == [("19", "105.00", "19.95"), ("7", "10.00", "0.70")]
    assert (totals.net, totals.tax, totals.tax_inclusive, totals.payable) == ("115.00", "20.65", "135.65", "135.65")


def test_supplied_totals_are_kept_even_when_wrong():
    totals = resolve_totals({"payable_amount": "1"}, [line("100", tax_percent="19")])
    assert (totals.payable, totals.tax_inclusive) == ("1", "119.00")


def test_tax_rate_is_derived_from_the_tax_total():
    totals = resolve_totals({"tax_total_amount": "19"}, [line("100")])
    assert totals.lines[0]["tax_percent"] == "19"
    assert "derived" in totals.notes[0]


def test_missing_tax_rate_is_noted():
    totals = resolve_totals({}, [line("100")])
    assert totals.lines[0]["tax_category_id"] == "Z"
    assert "zero-rated" in totals.notes[0]


def test_every_facturx_profile_has_a_loadable_rule_set():
    text = generate("cii", seed=1)
    for level in rules._FACTURX_LEVELS:
        rules.check_facturx(text, level)  # raises if its file is missing or doesn't compile


def test_facturx_code_lists_are_applied():
    broken = edit(generate("cii", seed=1), r"<ram:CountryID>[A-Z]{2}", "<ram:CountryID>QQ")
    assert [f for f in rules.check_facturx(broken, "en16931") if f.level == "error"]


LEGAL = "LineExtension", "TaxExclusive", "TaxInclusive", "Payable"


def turkish_invoice(
    legal, line="100.00", tax="20.00", invoice_type="SATIS", tax_code="0015", extra="", line_extra="", currency="TRY"
):
    """Just the parts the totals check reads."""
    amounts = "".join(f'<cbc:{n}Amount currencyID="TRY">{v}</cbc:{n}Amount>' for n, v in zip(LEGAL, legal))
    return parse_xml(f"""<Invoice xmlns="{NSMAP[None]}" xmlns:cac="{NSMAP["cac"]}" xmlns:cbc="{NSMAP["cbc"]}">
      <cbc:InvoiceTypeCode>{invoice_type}</cbc:InvoiceTypeCode>
      <cac:TaxTotal><cbc:TaxAmount currencyID="{currency}">{tax}</cbc:TaxAmount><cac:TaxSubtotal><cac:TaxCategory>
        <cac:TaxScheme><cbc:TaxTypeCode>{tax_code}</cbc:TaxTypeCode></cac:TaxScheme>
      </cac:TaxCategory></cac:TaxSubtotal></cac:TaxTotal>{extra}
      <cac:LegalMonetaryTotal>{amounts}{line_extra and '<cbc:AllowanceTotalAmount currencyID="TRY">10</cbc:AllowanceTotalAmount>'}
      </cac:LegalMonetaryTotal>
      <cac:InvoiceLine><cbc:LineExtensionAmount currencyID="TRY">{line}</cbc:LineExtensionAmount>{line_extra}</cac:InvoiceLine>
    </Invoice>""")


WITHHELD = "<cac:WithholdingTaxTotal><cbc:TaxAmount>10.00</cbc:TaxAmount></cac:WithholdingTaxTotal>"
DISCOUNT = "<cac:AllowanceCharge><cbc:ChargeIndicator>false</cbc:ChargeIndicator><cbc:Amount>10</cbc:Amount></cac:AllowanceCharge>"


@pytest.mark.parametrize(
    "invoice",
    [
        dict(legal=(100, 100, 120, 120)),
        dict(legal=("100.00", "100.00", "120.01", "120.01")),  # rounding
        dict(legal=(110, 100, 120, 120), line_extra=DISCOUNT),  # goods total before the line discount
        dict(legal=(100, 100, 120, 120), line_extra=DISCOUNT),  # and after it
        dict(legal=(100, 100, 120, 110), invoice_type="TEVKIFAT", extra=WITHHELD),
        dict(legal=(100, 100, 999, 999), currency="EUR"),  # not comparable
    ],
)
def test_ubl_tr_totals_that_add_up(invoice):
    assert ubl_tr._check_totals(turkish_invoice(**invoice)) == []


@pytest.mark.parametrize(
    "legal, code",
    [
        ((90, 90, 110, 110), "line-total-mismatch"),
        ((100, 80, 100, 100), "net-total-mismatch"),
        ((100, 100, 130, 130), "tax-total-mismatch"),
        ((100, 100, 120, 920), "payable-mismatch"),
    ],
)
def test_ubl_tr_totals_that_do_not_add_up(legal, code):
    assert [(f.level, f.code) for f in ubl_tr._check_totals(turkish_invoice(legal))] == [("error", code)]


@pytest.mark.parametrize("special", [{"invoice_type": "IHRACKAYITLI"}, {"tax_code": "0071"}, {"extra": WITHHELD}])
def test_ubl_tr_totals_are_only_a_warning_on_special_invoices(special):
    findings = ubl_tr._check_totals(turkish_invoice((100, 100, 120, 100), **special))
    assert [(f.level, f.code) for f in findings] == [("warning", "payable-mismatch")]


def test_the_process_exits_cleanly_after_using_the_rules_from_two_places():
    script = """
from mcp_server import server
from mcp_server.formats import FORMATS
content = server.generate_synthetic_invoice("cii", seed=1)["content"]
assert server.validate_with_citation(content, "cii")["verdict"] == "valid"
FORMATS["cii"].validate(content)  # from the main thread, after a worker
"""
    done = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr[:500]
