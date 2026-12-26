"""Business-rule validation: do the totals add up, are the mandatory terms
there, are the codes real. Runs the officially published rule sets, on-device,
with Saxon:

- EN 16931 for UBL (CEN's rules, bundled with the `factur-x` package)
- Factur-X/ZUGFeRD for CII, per profile (same package)
- UBL-TR (published by the Turkish Revenue Administration as Schematron
  source — downloaded by `mcp-fetch-schemas`, compiled by schematron.py)

Callers must have parsed the XML with a hardened parser that rejects DTDs
first (see safe_xml.py): Saxon gets the original text.
"""

import re
import threading
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import facturx
from lxml import etree
from saxonche import PySaxonProcessor

from mcp_server.config import UBL_TR_SCHEMATRON
from mcp_server.findings import Finding
from mcp_server.schematron import compile_schematron

_BUNDLED = Path(facturx.__file__).parent / "xsd_and_schematron"
_SVRL = "{http://purl.oclc.org/dsdl/svrl}"
_RULE_CODE = re.compile(r"^\s*\[([^\]]+)\]\s*-?\s*")
_XML_DECLARATION = re.compile(r"^\s*<\?xml[^>]*\?>")
_FACTURX_LEVELS = {"minimum", "basicwl", "basic", "en16931", "extended"}

# SaxonC objects belong to the thread that created them, and the process crashes
# on exit if the main thread uses Saxon after another one did. So Saxon only ever
# runs on these threads, whoever asks. Each keeps its own compiled rules.
_SAXON = ThreadPoolExecutor(max_workers=4, thread_name_prefix="saxon")
_local = threading.local()


def _executable(key: str, file: Path | None, source: Callable[[], str] | None):
    if not hasattr(_local, "processor"):
        _local.processor = PySaxonProcessor(license=False)
        _local.executables = {}
    if key not in _local.executables:
        compiler = _local.processor.new_xslt30_processor()
        _local.executables[key] = (
            compiler.compile_stylesheet(stylesheet_file=str(file))
            if file
            else compiler.compile_stylesheet(stylesheet_text=source())
        )
    return _local.executables[key]


def _report(
    xml_text: str, key: str, *, file: Path | None = None, source: Callable[[], str] | None = None
) -> etree._Element:
    """Runs the rule set `key`, compiled from a file or from the text `source` returns."""

    def transform() -> str:
        executable = _executable(key, file, source)
        node = _local.processor.parse_xml(xml_text=_XML_DECLARATION.sub("", xml_text))
        return executable.transform_to_string(xdm_node=node)

    return etree.fromstring(_SAXON.submit(transform).result().encode("utf-8"))


def _merge(findings: list[Finding]) -> list[Finding]:
    """One finding per rule, however many invoice lines break it."""
    counts = Counter((f.level, f.code, f.message) for f in findings)
    return [
        Finding(level, code, message if n == 1 else f"{message} ({n} places)")
        for (level, code, message), n in counts.items()
    ]


def _svrl_findings(report: etree._Element) -> list[Finding]:
    findings = []
    for failed in report.iter(f"{_SVRL}failed-assert"):
        text = " ".join("".join(failed.itertext()).split())
        match = _RULE_CODE.match(text)
        findings.append(
            Finding(
                "warning" if failed.get("flag") in ("warning", "information") else "error",
                match.group(1) if match else failed.get("id") or "business-rule",
                _RULE_CODE.sub("", text),
            )
        )
    return _merge(findings)


def check_en16931_ubl(xml_text: str) -> list[Finding]:
    return _svrl_findings(_report(xml_text, "ubl", file=_BUNDLED / "ubl-2.1" / "EN16931-UBL-validation.xslt"))


def check_facturx(xml_text: str, level: str) -> list[Finding]:
    if level not in _FACTURX_LEVELS:
        return [Finding("warning", "rules-not-checked", f"no business rules available for profile {level!r}")]
    [sheet] = (_BUNDLED / f"facturx-{level}").glob("*.xsl*")  # .xsl or .xslt, depending on the profile
    return _svrl_findings(_report(xml_text, f"cii-{level}", file=sheet))


def check_ubl_tr(xml_text: str, profile_id: str) -> list[Finding]:
    if not UBL_TR_SCHEMATRON.exists():
        return [
            Finding("error", "rules-not-installed", "UBL-TR rules are missing: run `uv run mcp-fetch-schemas`")
        ]
    # e-Arşiv invoices use a different list of allowed profiles.
    kind = "earchive" if profile_id == "EARSIVFATURA" else "efatura"
    report = _report(
        xml_text,
        f"ubl-tr-{kind}",
        source=lambda: compile_schematron(UBL_TR_SCHEMATRON, {"type": f"'{kind}'"}),
    )
    return _merge([Finding("error", f.get("code"), f.get("message")) for f in report.iter("finding")])
