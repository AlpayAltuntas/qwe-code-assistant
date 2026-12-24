"""The only way untrusted XML gets parsed (docs/threat-model.md D1).

No DTDs at all: invoices have no use for one, and refusing them rules out
entity expansion and external entities for every later consumer of the same
text (XSD validation, Saxon), not only for this parse.
"""

import defusedxml.ElementTree as safe_ET


def parse_xml(text: str):
    try:
        return safe_ET.fromstring(text, forbid_dtd=True)
    except Exception as exc:  # expat, encoding and defusedxml errors share no base class
        raise ValueError(f"XML is not well-formed: {exc or type(exc).__name__}") from exc
