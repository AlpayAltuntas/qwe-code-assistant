# Architecture

A local, private coding assistant with two tiers, plus an optional standalone UI over Tier 2:

- **Tier 1 — Generalist**: everyday pair-programmer for any language, powered directly by a local model (Qwen3-Coder-30B-A3B via Ollama). No retrieval, no domain logic — must work standalone.
- **Tier 2 — EDI/e-invoicing specialist**: RAG-grounded (not model-memory-grounded) domain layer, the first specialist agent of the assistant. More fields are added as further agents, without touching the core.
- **Web UI**: a standalone local web app. It opens with the assistant's chat; its e-invoicing pages work directly on Tier 2: generate test data, inspect and validate, map between formats, create documents, and review the history.

Everything runs on-device. No code, invoice data, PII, tax IDs, or proprietary mappings leave the machine. The web UI's database stores only metadata and audit records — never raw invoice content — preserving that guarantee.

## Component diagram

```
 VS Code + Continue                 Browser (React SPA)
   │            │                     │ token, CORS, Host check
   │ edit,      │ chat                ▼
   │ auto-      │                   Fastify API :8788 ───► PostgreSQL
   │ complete,  │                     │ chat   │          (metadata and saved
   │ index      ▼                     │        │           mappings only)
   │      Assistant service :8787 ◄───┘        │ e-invoicing pages:
   │      agents, spec search, token           │ one process per call
   │        │         │         │              ▼
   │        │         │         └──► Python MCP server: parse, validate,
   │        │         ▼              map, build, generate (optionally in Docker)
   │        │      search index (file,
   ▼        ▼      spec corpus only)
 Ollama :11434
 chat + embedding models
```

Everything listens on 127.0.0.1 only.

## Components

- **Ollama** — serves Qwen3-Coder-30B-A3B and a small embedding model, exposes the OpenAI-compatible `/v1` API on loopback only. Single source of inference for both tiers.
- **Continue.dev (VS Code)** — editor surface for Tier 1 (chat through the assistant service; inline edit, autocomplete and the `@codebase` index directly through Ollama; slash commands).
- **Assistant service (`services/router`)** — picks an agent per message and answers with its instructions, tools and documents. Tools run in the agent's MCP server, never in this process.
- **Search index (`data/index.sqlite3`)** — one local file, searched in memory. Holds only the curated spec corpus (EDIFACT D.01B INVOIC, UBL 2.1, CII). Never holds real invoice payloads.
- **MCP server (`services/mcp-server`)** — seven typed, allowlisted tools over stdio; no generic exec tool exists. One module per format, registered in `formats.py`; adding a format means a module and one entry there. Launched by the assistant service and by the web API.
- **Web API (`services/web-api`)** — a second client of the same MCP server, with no EDI logic of its own (docs/threat-model.md E3). The only component with database access. Owns request validation, the per-machine token, Host and CORS checks, rate and size limits, and the audit record of each call. Passes chats through to the assistant service without storing or logging them, so the browser never holds that service's token.
- **Web UI (`apps/web`)** — talks only to the web API. Built with a strict Content Security Policy.
- **PostgreSQL** — local-only, two tables with deliberately different access grants for the same DB role (`qwe_web_api`): `tool_invocations` (audit trail — tool name, format, verdict, short summary; `INSERT`+`SELECT` only, no `UPDATE`/`DELETE`, verified at the database level — see R3) and `mapping_profiles` (user-authored, editable config — full CRUD, since restricting it wouldn't protect anything and would just break renaming/deleting a saved mapping). Neither table stores raw invoice payload content — `mapping_profiles` stores tag+occurrence coordinates into a sample's parsed structure (or literal constant values the user typed), never the sample document's own field values. Runs on an existing local Postgres.app instance rather than a fresh Docker container, see the Postgres note below.

## Data flow

**Chat:** VS Code or the web app → assistant service `/v1/chat/completions` → picks the agent → Ollama, with the agent's tools → tool calls go to its MCP server, results back to the model → answer streamed. Inline edit and autocomplete: Continue → Ollama directly.

**E-invoicing pages:** browser → Fastify API → spawns `services/mcp-server` as a stdio subprocess (the same tools the agent uses) → for `validate_with_citation`, that Python process itself calls the router's `/retrieve` over HTTP → results returned up through Fastify, which writes a metadata/audit record (tool, format, verdict, summary — never raw payload content) to Postgres via Drizzle → response + citations rendered in the SPA. The web UI is a second client of the same Tier 2 backend, not a parallel implementation of it — all EDI logic still lives in the Python router/MCP server/format modules.

**Phase 6 build note — Postgres.** The original design called for Postgres in its own Docker container. Mid-build, an already-running native Postgres.app instance was found on this machine (the same stray process flagged during Phase 1 verification). Rather than standing up a second, isolated Postgres, Phase 6 reuses it: a dedicated low-privilege role (`qwe_web_api`) and database (`qwe_web_ui`) were created inside it, with `INSERT`+`SELECT`-only grants on the audit table (no superuser access, no `UPDATE`/`DELETE`) — verified by a live test that a `DELETE` from that role is actually rejected by Postgres, not just discouraged by convention. This trades the stronger process-level isolation Docker would have given the database for simplicity — worth revisiting if Phase 6 grows to store anything more sensitive than tool-invocation metadata.

## Agents

The assistant service (`services/router`) answers each message with one agent. An agent is a folder:

```
agents/<id>/agent.yaml        name, description, when to use it, tools, documents
agents/<id>/instructions.md   its system prompt
agents/<id>/knowledge/        documents it can search, indexed when they change
```

[`agents/README.md`](../agents/README.md) explains how to add one.

- **`general`** answers anything and has no tools.
- **`edi`** knows e-invoicing. Its tools are those of `services/mcp-server`, its knowledge the spec corpus.

Two measurements with the local model shaped this. Told it was an e-invoicing specialist, it refused ordinary programming questions, hence separate agents. And when it had to copy an invoice into a tool call, the copy was often not exact, so it now gets an id and the tool gets the original. That also keeps whatever is written inside an invoice away from the model until a tool has read it.

The chat API is stateless and OpenAI-compatible, so VS Code and the web app use the same assistant.

## How a message finds its agent

1. The model name decides if the user picked an agent, then a message starting with `/<agent id>`.
2. Otherwise a pattern of an agent in the user's words, or a document it knows, decides at once. No model call.
3. A mere hint lets the model choose from the list of agents, in one short call with a fixed set of answers: a keyword, attached code that mentions a standard, or an earlier message that belonged to a specialist.
4. Everything else goes to `general`.

## Working with the local model

Measured with `qwen3-coder:30b`; each of these fixed failures that were seen repeatedly:

- Tools that need a document are only offered once there is one. Otherwise the model called them first and then gave up.
- Agents with tools answer at temperature 0. With randomness, calls were skipped or only announced.
- The model sometimes writes a tool call as text, without its opening tag. `tool_text.py` recognises and runs it.
- A created document is saved by passing its id to the editor's file tool, and the service fills in the text. An id that doesn't exist yet is refused, so it never ends up in a file.
- Every call uses the same context length. Ollama reloads the model, for about ten seconds, when it changes.

## Editor tools

In Agent mode, Continue sends its own tools (read, edit, run) along. The service offers them to the model next to the agent's own and hands calls back to Continue, which asks the user and carries them out. An invoice read that way becomes a document, so "is `orders/a.edi` valid?" works without attaching it.

## TypeScript / Python split

**TypeScript**: the Fastify API + Drizzle/Postgres layer and the React SPA. Continue's side is declarative YAML.

**Python**: ingestion pipeline, assistant service, format modules, validation rules, MCP server.

The web UI doesn't change this split — it adds a second TypeScript-side *client* (next to the assistant service) of the same Python ground-truth logic, so EDI parsing/validation/mapping rules stay defined in exactly one place.

See `threat-model.md` for the STRIDE analysis and OWASP LLM Top 10 mapping that inform these design choices.

## Validation

A verdict comes from the format's official rules where there are any, never from the model:

| Format | Rules |
|---|---|
| UBL | OASIS UBL 2.1 XSD, then the EN 16931 Schematron |
| UBL-TR | GİB's XSD, then GİB's Schematron, then an own totals check (GİB has none): an error on ordinary KDV sales and returns, a warning on withholding, export and other special invoices |
| CII, ZUGFeRD | CII XSD, then the Factur-X Schematron of the declared profile |
| EDIFACT, X12 | own structural checks: envelopes, control numbers and counts, mandatory segments, arithmetic |

EN 16931 and Factur-X rules ship precompiled (XSLT 2) in the `factur-x` package. GİB publishes only Schematron source, so `schematron.py` compiles it, failing on any construct it doesn't know rather than skipping a rule. All of them run in SaxonC.

X12 has no spec citations because the X12 standard is licensed and can't be downloaded into the corpus. The GİB guides aren't in the corpus either; UBL-TR citations point to the UBL 2.1 schemas it is based on.

## Docker sandbox (optional)

`scripts/sandbox-mcp.sh` runs the MCP server in a container without network, with a read-only filesystem, no capabilities, and memory, CPU and process limits. The web API uses it with `MCP_SANDBOX=docker` (or `scripts/dev-up.sh --sandbox`). It is off by default: it needs Docker, adds roughly a second per call, and, having no network, can't reach the router for citations. Verdicts are the same either way. Without it the in-process limits still apply (input size, parse timeouts, no DTDs or entities).

## Decisions worth remembering

- **Any-to-any mapping.** Every source format is converted to one tree (`ir.py`) and every field is addressed as `{parent_tag, tag, occurrence}`. Line-item mappings are a template applied once per line group, so a profile built from a 2-line sample works on 30 lines. Fields a target can't hold are reported in `notes`, never dropped silently.
- **One process per web request.** The web API spawns the MCP server per call. Simple, and good enough for one user.
- **Parse timeouts use threads, not `signal.alarm`**, because MCP dispatches tool calls on worker threads where signals don't work.
- **CII builds on `factur-x`** instead of resolving UN/CEFACT's codelist schemas by hand. A generated ZUGFeRD PDF has a blank page: the embedded XML is the content.
- **Ollama tool calling** with `qwen3-coder` was unreliable when last tested (mid-2026): malformed calls, or an answer without calling the tool. The `/edi-*` commands tell the model never to make up a verdict, but only the tool output counts.
