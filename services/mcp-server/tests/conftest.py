import pytest

from mcp_server import server
from mcp_server.config import UBL_INVOICE_XSD, UBL_TR_INVOICE_XSD, UBL_TR_SCHEMATRON


def pytest_configure(config):
    # Schemas are gitignored; skipping would hide most of the suite.
    if not all(p.exists() for p in (UBL_INVOICE_XSD, UBL_TR_INVOICE_XSD, UBL_TR_SCHEMATRON)):
        pytest.exit("schemas missing: run `uv run mcp-fetch-schemas` first", returncode=2)


@pytest.fixture(autouse=True)
def no_router(monkeypatch):
    """Keep tests off the network, whether or not a router is running."""
    monkeypatch.setattr(server, "fetch_citations", lambda *args, **kwargs: [])
