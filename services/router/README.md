# Assistant service

The assistant behind the web app's chat and VS Code, and the cited search over the
specs. A loopback-only FastAPI service with a token; design in
`docs/architecture.md`, security in `docs/threat-model.md`.

## The assistant

An OpenAI-compatible chat API over the local model. Every message is answered by
one agent; each agent is a folder under [`agents/`](../../agents) with its own
instructions, tools and documents.

- `GET /v1/models` lists `assistant`, which picks the agent per message, and
  `assistant-<id>`, which always uses that one.
- `POST /v1/chat/completions` answers, streamed or not. Streamed chunks have an
  extra `assistant` object with the agent, tool results and documents. A PDF goes
  in as a `file` content part.

How it picks an agent, and what it does to make the local model use tools reliably, is
in [`docs/architecture.md`](../../docs/architecture.md#agents). `tools` in a request are
the client's own; calls to them are returned for the client to carry out.

Documents never pass through the model. An invoice in a message becomes an id such as
`[doc1: ...]`, and the tool gets the original text. Lines starting with `▸` (verdicts,
sources) come from the service; the model can't write that character.

Nothing of a conversation is stored. `data/logs/chat.jsonl` records only the agent, the
tools used, and how long it took.

## Setup

```sh
uv sync
uv run router-ingest fetch          # download public EDIFACT/UBL spec sources into staging/
uv run router-ingest promote --all  # explicit trusted-corpus promotion (checksums + logs each doc)
uv run router-ingest index          # chunk, embed (via Ollama), and upsert into the local Chroma store
uv run router-serve                 # starts the API on 127.0.0.1:8787
```

`router-serve` writes a per-machine auth token to `.router-token` (0600
permissions) on first run. Every request except `/health` must
carry `Authorization: Bearer <token>` — see threat-model.md S2.

## Tests

```sh
uv run pytest   # no Ollama or indexed corpus required
```

## Corpus (EDIFACT INVOIC + UBL Invoice + CII/ZUGFeRD, 5,011 chunks)

- `edifact_d01b_invoic.html` — UN/EDIFACT D01B INVOIC segment clarifications
- `ubl_2.1_invoice.xsd` + the UBL 2.1 CommonAggregateComponents/CommonBasicComponents
  schemas — OASIS UBL 2.1 Invoice document type and its component library
- `cii_100pd22b_reusable_aggregate_business_information_entity.xsd` (Phase 5)
  — the CII (Cross Industry Invoice) schema used by ZUGFeRD/Factur-X, with
  real per-element documentation. Only available inside the `factur-x`
  PyPI package's sdist (no stable public URL for the annotated version —
  `cmd_fetch` downloads the sdist tarball and extracts just this one file;
  see `_fetch_cii_schema` in `ingest.py`).

Adding a new spec format means: add a `(filename, url)` entry to `SOURCES`
in `ingest.py` (or a special-cased fetch step, if it's not a plain direct
URL — see `_fetch_cii_schema`), add a `parse_*` function in `parsing.py` if
the document shape is genuinely new (`parse_xsd_documentation` already
covers any XSD with per-element `xsd:documentation`, CCTS-structured or
plain — that's how the CII schema needed zero new parsing code), and
set `knowledge` in the agent's `agent.yaml`. Everything indexed so far is in the
`edi_specs` collection.

## Other endpoints

- `GET /health`
- `POST /retrieve {message, domain, k, doc_ids?}` → cited chunks, optionally from
  given documents only, each wrapped in an
  `<<UNTRUSTED_SPEC_REFERENCE>>` delimiter for downstream prompt assembly
  The search combines meaning, shared words and section names (`search.py`), so
  `NAD` finds the section NAD.

Searches are logged to `data/logs/*.jsonl` (append-only,
only a hash and the length of a message, never its text — see threat-model.md I3/R1/R2) and rotated at
5 MB, keeping the last five files.

## Related: EDI tool functions

The EDI *tool* calls (`parse_edi`, `validate_with_citation`, `map_format`,
`generate_synthetic_invoice`) and the mapping tools live in `services/mcp-server` and
call this service's `/retrieve` endpoint internally for citations — see
that service's README.
