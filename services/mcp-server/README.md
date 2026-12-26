# MCP server

Exposes the EDI/e-invoicing toolset as seven typed, allowlisted MCP tools over
stdio. Two clients launch it: the assistant service
(`services/router`), which keeps it running, and the web app's API
(`services/web-api`), which starts it per call. No generic
shell/code-execution tool exists — see `docs/threat-model.md` E1.

## Setup

```sh
uv sync
uv run mcp-fetch-schemas   # downloads the OASIS UBL 2.1 and GİB UBL-TR rules into schemas/
```

The EN 16931, CII and Factur-X rules are bundled inside the `factur-x`
dependency. `schemas/` isn't committed; the files belong to OASIS and GİB.

Its clients start it, there's no separate process to launch. To run it standalone:

```sh
uv run edi-mcp-server
```

## Tests

```sh
uv run pytest   # needs the schemas from Setup; no router or Ollama required
```

## Formats

`edifact`, `x12`, `ubl`, `ubl-tr`, `cii` (raw XML) and `zugferd` (PDF, base64).
Every tool takes all six. `parse_edi`, `validate_with_citation` and
`convert_invoice` detect the format if it isn't given. To add one, write a module and
register it in `formats.py`.

## Tools

- **`parse_edi(content, format)`** — the document broken down by segment
  (EDIFACT, X12) or element (the XML formats), with readable descriptions.
- **`validate_with_citation(content, format)`** — a deterministic verdict from
  the official schemas and business rules, or structural and arithmetic checks
  for EDIFACT and X12 (table in `docs/architecture.md`, "Validation"). It never
  comes from the model (docs/threat-model.md T2). When the router is running,
  each of the first five errors is looked up in its format's spec and cited if
  there is a good match. The invoice itself is not sent to the router.
- **`convert_invoice(content, to_format, from_format)`** — any format to any
  other. `readers.py` reads the source into the canonical fields, the builders
  write the target. Returns the draft, the validator's verdict on it, and
  `not_carried_over`: everything the source states and the result doesn't, worked
  out by the program. Amounts are kept as stated, never corrected, so a
  discount that can't be carried over shows up as a failed total. Never writes
  to the user's files (docs/threat-model.md T3).
- **`generate_synthetic_invoice(format, num_lines, seed)`** — Faker-sourced
  fictional invoice, never derived from real data. `format="zugferd"`
  returns a base64-encoded PDF/A-3 with a schema-valid CII XML embedded
  (plus the raw `cii_xml` for convenience — the PDF's visual layer is a
  blank placeholder, not a rendered invoice); `format="cii"` returns just
  the XML.
- **`describe_mapping_source_fields(content, format)`** — analyzes
  a sample and returns addressable
  source fields for the Mapping tab's field pickers: header-scope fields
  (everything outside line-item groups) and a line-item *template* (fields
  from the first detected line-item group only — a mapping applies the
  same relative address to every line group a document actually has).
  Every field, regardless of source format, is addressed the same way:
  `{parent_tag, tag, occurrence}` — see `ir.py` for how EDIFACT's
  segment/element/component shape and XML's real nesting both convert into
  one shared tree before anything gets addressed.
- **`apply_mapping_profile(content, field_mappings, from_format, to_format)`**
  — `convert_invoice`'s user-driven sibling:
  instead of the built-in meaning of each field, applies field mappings a
  user built themselves (the web UI's Mapping tab, via
  `describe_mapping_source_fields`). `from_format`/`to_format` can each be
  any format, independently. Each field_mappings
  entry is `{target_field, source}`, where `source` is either `{kind:
  "field", ref: {parent_tag, tag, occurrence}}` (resolved from the input
  document's own tree) or `{kind: "constant", value}` (a fixed value, for
  data the source format doesn't carry). `target_field` covers ~30 header
  fields (dates, references, payment terms/means, full addresses, tax IDs,
  tax totals) and ~10 line fields (`line.<subfield>`, e.g. `line.item_name`)
  — see `mapping.py`'s `HEADER_TARGET_FIELDS` / `LINE_SUBFIELDS` for the
  full list; not every field has a home in every target format (X12 has none for
  a contract reference, for instance) — what got dropped
  is reported in the response's `notes`, never silently discarded. Line
  targets are applied once per detected line-item group in the *actual*
  input document, so one mapping definition produces however many output
  lines that document actually has — a mapping built from a 2-line sample
  works unchanged on a 1-line or 30-line document.
- **`build_document(header, lines, to_format)`** —
  `apply_mapping_profile`'s sibling for when there's no source document to
  map from at all: builds a target document directly from field values the
  caller supplies. `header` is `{target_field: value}` and `lines` is a list
  of `{subfield: value}` dicts — the same canonical field vocabulary as
  `apply_mapping_profile`'s `target_field`, just supplied directly instead
  of resolved from a source tree. Shares `mapping.py`'s `build_target` (the
  format-agnostic target-construction step) with `apply_mapping_profile`,
  so required-field checks, per-target-format field support, and line
  defaulting behave identically between "map from a document" and "type it
  in by hand". Same response shape as `apply_mapping_profile` (`format`,
  `notes`, `validation`, `content`, plus `encoding`/`cii_xml` for
  `to_format="zugferd"`).

## Docker sandbox

```sh
scripts/sandbox-mcp.sh --build   # from the repository root; again after changes here
```

`scripts/sandbox-mcp.sh` then serves the same tools from a container with no
network, a read-only filesystem, no capabilities and bounded resources. Set
`MCP_SANDBOX=docker` for the web API, or start everything with `scripts/dev-up.sh --sandbox`. There are no citations in this mode, since the
router can't be reached.

## Known limitations

- Invoices only: no orders, despatch advice, credit-note documents or CONTRL/997
  acknowledgements. EDIFACT and X12 are checked against the parts of the standard
  an invoice uses, not against a trading partner's own guideline.
- Conversion covers the fields ordinary invoices use. Discounts, charges, prepayments,
  bank details and free texts are reported as not carried over.
- UBL-TR documents are unsigned drafts. They validate with an `unsigned` warning;
  the issuer's financial seal and submission to GİB are out of scope.
- A generated ZUGFeRD PDF has a blank page. The embedded XML is the content.
- A timed-out parse can't be killed in-process, only abandoned. The Docker
  sandbox bounds what it can use.
