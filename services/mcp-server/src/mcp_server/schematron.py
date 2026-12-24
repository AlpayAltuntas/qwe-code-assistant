"""Compiles ISO Schematron into XSLT 2.0, for rule sets that are only
published as Schematron source (UBL-TR — see rules.py).

Covers what those rules use: sch:include, abstract rules pulled in with
sch:extends, sch:let and sch:assert. Anything else raises rather than being
skipped, because a silently ignored rule would turn into a false "valid".
Each failed assertion becomes one <finding code= message=> element, where
`code` is the id of the abstract rule the assertion came from.
"""

import copy
from pathlib import Path

from lxml import etree

SCH = "{http://purl.oclc.org/dsdl/schematron}"
XSL_NS = "http://www.w3.org/1999/XSL/Transform"
XS_NS = "http://www.w3.org/2001/XMLSchema"
XSL = f"{{{XSL_NS}}}"
_IGNORED = {f"{SCH}p", f"{SCH}title"}
_TOP_LEVEL = {f"{SCH}{name}" for name in ("ns", "let", "pattern", "rule")} | _IGNORED
_PARSER = etree.XMLParser(resolve_entities=False, no_network=True, remove_comments=True, remove_pis=True)


def _load(path: Path) -> etree._Element:
    return etree.parse(str(path), _PARSER).getroot()


def _resolve_includes(schema: etree._Element, directory: Path) -> None:
    for include in schema.findall(f"{SCH}include"):
        filename, _, target_id = include.get("href").partition("#")
        included = _load(directory / Path(filename).name)
        target = included if not target_id else next(e for e in included.iter() if e.get("id") == target_id)
        include.getparent().replace(include, copy.deepcopy(target))


def _emit_message(assertion, target) -> None:
    def text(value):
        if value:
            etree.SubElement(target, f"{XSL}text").text = value

    text(assertion.text)
    for child in assertion:
        if child.tag == f"{SCH}value-of":
            etree.SubElement(target, f"{XSL}value-of", select=child.get("select"))
        elif child.tag == f"{SCH}name":
            etree.SubElement(target, f"{XSL}value-of", select="name()")
        else:
            text("".join(child.itertext()))
        text(child.tail)


def _emit_rule(rule, abstract, code, body) -> None:
    for child in rule:
        if child.tag == f"{SCH}extends":
            name = child.get("rule")
            _emit_rule(abstract[name], abstract, name, body)
        elif child.tag == f"{SCH}let":
            etree.SubElement(body, f"{XSL}variable", name=child.get("name"), select=child.get("value"))
        elif child.tag == f"{SCH}assert":
            test = etree.SubElement(body, f"{XSL}if", test=f"not({child.get('test')})")
            finding = etree.SubElement(test, "finding", code=code)
            _emit_message(child, etree.SubElement(finding, f"{XSL}attribute", name="message"))
        elif child.tag not in _IGNORED:
            raise ValueError(f"unsupported Schematron element in rule: {child.tag}")


def compile_schematron(path: Path, overrides: dict[str, str] | None = None) -> str:
    """`overrides` replaces the value expression of schema-level variables."""
    overrides = overrides or {}
    schema = _load(path)
    _resolve_includes(schema, path.parent)

    namespaces = {ns.get("prefix"): ns.get("uri") for ns in schema.iter(f"{SCH}ns")}
    sheet = etree.Element(f"{XSL}stylesheet", version="2.0", nsmap={"xsl": XSL_NS, "xs": XS_NS, **namespaces})
    root_template = etree.SubElement(sheet, f"{XSL}template", match="/")
    findings = etree.SubElement(root_template, "findings")

    abstract = {r.get("id"): r for r in schema.iter(f"{SCH}rule") if r.get("abstract") == "true"}
    for let in schema.iter(f"{SCH}let"):
        if let.getparent().tag != f"{SCH}rule":
            name = let.get("name")
            etree.SubElement(sheet, f"{XSL}variable", name=name, select=overrides.get(name, let.get("value")))

    # The published UBL-TR file has rules directly under <schema>, outside any
    # pattern. That isn't valid Schematron, but they are meant to apply, so
    # they're treated as one more pattern.
    unknown = {child.tag for child in schema} - _TOP_LEVEL
    if unknown:
        raise ValueError(f"unsupported Schematron elements: {sorted(unknown)}")
    for number, pattern in enumerate([schema, *schema.iter(f"{SCH}pattern")]):
        rules = [r for r in pattern.findall(f"{SCH}rule") if r.get("abstract") != "true"]
        if not rules:
            continue
        mode = f"p{number}"
        etree.SubElement(findings, f"{XSL}apply-templates", select="/", mode=mode)
        for position, rule in enumerate(rules):
            # Within a pattern, a node is checked by the first matching rule only.
            template = etree.SubElement(
                sheet,
                f"{XSL}template",
                match=rule.get("context"),
                mode=mode,
                priority=str(len(rules) - position + 1),
            )
            _emit_rule(rule, abstract, rule.get("id") or rule.get("context"), template)
            etree.SubElement(template, f"{XSL}apply-templates", select="@*|node()", mode=mode)
        walk = etree.SubElement(sheet, f"{XSL}template", match="@*|node()|/", mode=mode, priority="0")
        etree.SubElement(walk, f"{XSL}apply-templates", select="@*|node()", mode=mode)

    return etree.tostring(sheet, encoding="unicode")
