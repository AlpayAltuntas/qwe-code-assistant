"""Downloads the public schemas and rules that aren't bundled with a
dependency: the OASIS UBL 2.1 XSD chain, and the Turkish Revenue
Administration's (GİB) UBL-TR schema and Schematron rules.

Run: uv run mcp-fetch-schemas
"""

import io
import zipfile
from pathlib import Path, PurePosixPath

import httpx

from mcp_server.config import SCHEMAS_DIR, UBL_TR_DIR

OASIS = "https://docs.oasis-open.org/ubl/os-UBL-2.1/xsd"
OASIS_FILES = [
    "maindoc/UBL-Invoice-2.1.xsd",
    "common/UBL-CommonAggregateComponents-2.1.xsd",
    "common/UBL-CommonBasicComponents-2.1.xsd",
    "common/UBL-CommonExtensionComponents-2.1.xsd",
    "common/UBL-QualifiedDataTypes-2.1.xsd",
    "common/UBL-UnqualifiedDataTypes-2.1.xsd",
    "common/CCTS_CCT_SchemaModule-2.1.xsd",
    "common/UBL-ExtensionContentDataType-2.1.xsd",
    "common/UBL-CommonSignatureComponents-2.1.xsd",
    "common/UBL-SignatureAggregateComponents-2.1.xsd",
    "common/UBL-SignatureBasicComponents-2.1.xsd",
    "common/UBL-xmldsig-core-schema-2.1.xsd",
    "common/UBL-XAdESv132-2.1.xsd",
    "common/UBL-XAdESv141-2.1.xsd",
]

GIB = "https://ebelge.gib.gov.tr/dosyalar/kilavuzlar"
# (archive, folder inside it, folder under schemas/ubl-tr)
GIB_ARCHIVES = [
    ("UBL-TR1.2.1_Paketi.zip", "UBLTR_1.2.1_Paketi/xsdrt", "xsd"),
    ("e-FaturaPaketi.zip", "e-FaturaPaketi/schematron", "schematron"),
]

_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; edi-schema-fetch/1.0)"}


def _get(url: str) -> bytes:
    response = httpx.get(url, headers=_HEADERS, timeout=90.0, follow_redirects=True)
    response.raise_for_status()
    return response.content


def _write(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    print(f"fetched {path.relative_to(SCHEMAS_DIR)} ({len(content)} bytes)")


def extract(archive: bytes, folder: str, dest: Path) -> None:
    """Only .xsd/.xml files directly under `folder`, or one level below it.
    Paths are rebuilt from checked parts, never taken from the archive."""
    with zipfile.ZipFile(io.BytesIO(archive)) as zf:
        for name in zf.namelist():
            path = PurePosixPath(name)
            if not name.startswith(folder + "/") or path.suffix not in (".xsd", ".xml"):
                continue
            parts = path.relative_to(folder).parts
            if len(parts) > 2 or ".." in parts:
                continue
            _write(dest.joinpath(*parts), zf.read(name))


def main() -> None:
    for name in OASIS_FILES:
        _write(SCHEMAS_DIR / name, _get(f"{OASIS}/{name}"))
    for archive, folder, target in GIB_ARCHIVES:
        extract(_get(f"{GIB}/{archive}"), folder, UBL_TR_DIR / target)


if __name__ == "__main__":
    main()
