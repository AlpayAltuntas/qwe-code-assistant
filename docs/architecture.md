# Architecture

A local, private coding assistant with two tiers, plus an optional standalone UI over Tier 2:

- **Tier 1 — Generalist**: everyday pair-programmer for any language, powered directly by a local model (Qwen3-Coder-30B-A3B via Ollama). No retrieval, no domain logic — must work standalone.
- **Tier 2 — EDI/e-invoicing specialist**: RAG-grounded (not model-memory-grounded) domain layer, invoked via `@EDI Router` in Continue chat, backed by an observable, overridable classifier. Cleanly separable from Tier 1 so a second domain can be added later without touching the core. (Originally designed for fully silent auto-activation on every message — see the note under "Router design" for why that's not currently achievable and what was built instead.)
- **Web UI**: a standalone local web app. It opens with the assistant's chat; its e-invoicing pages work directly on Tier 2: generate test data, inspect and validate, map between formats, create documents, and review the history.

Everything runs on-device. No code, invoice data, PII, tax IDs, or proprietary mappings leave the machine. The web UI's database stores only metadata and audit records — never raw invoice content — preserving that guarantee.

## Component diagram

```
 VS Code + Continue                          Browser (React SPA)
   │        │        │                               │ token, CORS, Host check
   │ chat   │ @EDI   │ MCP tools (stdio)             ▼
   │ edit   │ Router │                       Fastify API :8788 ───► PostgreSQL
   │ index  │        │                               │              metadata and
   │        │        │        one process per call   │              saved mappings
   │        │        ▼        (optionally in Docker) ▼              only
   │        │      Python MCP server: parse, validate, map, build, generate
   │        │                 │ citations
   │        ▼                 ▼
   │      Python router :8787 (cascade classifier + retrieval, token)
   │        │            │
   ▼        ▼            ▼
 Ollama :11434         Chroma (embedded, spec corpus only)
 chat + embedding models
```

Everything listens on 127.0.0.1 only.

## Components

- **Ollama** — serves Qwen3-Coder-30B-A3B and a small embedding model, exposes the OpenAI-compatible `/v1` API on loopback only. Single source of inference for both tiers.
- **Continue.dev (VS Code)** — editor surface for Tier 1 (chat, inline edit, autocomplete, `@codebase` index via the local embedding model, slash commands) and host for Tier 2's UI (context provider + `/edi-*` commands).
- **"@EDI Router" context provider** — Continue's built-in `http` context provider (declared in `apps/vscode-config/config.yaml`, no custom code), invoked by typing `@EDI Router` in a chat message. Calls the Python router's `/context` endpoint; injects an activation banner + cited spec chunks as context items when the router decides the message is in-domain, an empty result when not.
- **Python Router Service** — hybrid cascade classifier, fully separate from tool execution. Decides *whether* the specialist layer engages; never executes anything itself.
- **Vector store (Chroma, local/embedded)** — holds only the curated spec corpus (EDIFACT D.01B INVOIC, UBL 2.1, CII). Never holds real invoice payloads.
- **MCP server (`services/mcp-server`)** — seven typed, allowlisted tools over stdio; no generic exec tool exists. One module per format, registered in `formats.py`; adding a format means a module and one entry there. Launched by Continue (`mcpServers:` in config.yaml) and by the web API.
- **Web API (`services/web-api`)** — a second client of the same MCP server, with no EDI logic of its own (docs/threat-model.md E3). The only component with database access. Owns request validation, the per-machine token, Host and CORS checks, rate and size limits, and the audit record of each call. Passes chats through to the assistant service without storing or logging them, so the browser never holds that service's token.
- **Web UI (`apps/web`)** — talks only to the web API. Built with a strict Content Security Policy.
- **PostgreSQL** — local-only, two tables with deliberately different access grants for the same DB role (`qwe_web_api`): `tool_invocations` (audit trail — tool name, format, verdict, short summary; `INSERT`+`SELECT` only, no `UPDATE`/`DELETE`, verified at the database level — see R3) and `mapping_profiles` (user-authored, editable config — full CRUD, since restricting it wouldn't protect anything and would just break renaming/deleting a saved mapping). Neither table stores raw invoice payload content — `mapping_profiles` stores tag+occurrence coordinates into a sample's parsed structure (or literal constant values the user typed), never the sample document's own field values. Runs on an existing local Postgres.app instance rather than a fresh Docker container, see the Postgres note below.

## Data flow

**Tier 1 (generalist):** editor → Continue → Ollama `/v1/chat/completions` → response streamed back. No Python service involved.

**Tier 2 (specialist):** user types `@EDI Router` + their message → Continue's http context provider POSTs `{fullInput, ...}` to the router's `/context` endpoint → Python router runs the cheap cascade → if activated: retrieve cited spec chunks from Chroma + optionally invoke an MCP tool (deterministic parse/validate/map) → results returned as context items (banner + citations) → Ollama narrates using that grounded material → response shown with citations and a router-decision banner. If the router decides the message isn't in-domain, it returns an empty list and nothing is injected.

**Web UI:** browser → Fastify API → spawns `services/mcp-server` as a stdio subprocess (same MCP tool contract Continue uses) → for `validate_with_citation`, that Python process itself calls the router's `/retrieve` over HTTP, same as it does for Continue → results returned up through Fastify, which writes a metadata/audit record (tool, format, verdict, summary — never raw payload content) to Postgres via Drizzle → response + citations rendered in the SPA. The web UI is a second client of the same Tier 2 backend, not a parallel implementation of it — all EDI logic still lives in the Python router/MCP server/format modules.

**Phase 6 build note — Postgres.** The original design called for Postgres in its own Docker container. Mid-build, an already-running native Postgres.app instance was found on this machine (the same stray process flagged during Phase 1 verification). Rather than standing up a second, isolated Postgres, Phase 6 reuses it: a dedicated low-privilege role (`qwe_web_api`) and database (`qwe_web_ui`) were created inside it, with `INSERT`+`SELECT`-only grants on the audit table (no superuser access, no `UPDATE`/`DELETE`) — verified by a live test that a `DELETE` from that role is actually rejected by Postgres, not just discouraged by convention. This trades the stronger process-level isolation Docker would have given the database for simplicity — worth revisiting if Phase 6 grows to store anything more sensitive than tool-invocation metadata.

## Agents

The assistant service (`services/router`) answers each message with one agent. An agent is a folder:

```
agents/<id>/agent.yaml        name, description, when to use it, tools, documents
agents/<id>/instructions.md   its system prompt
```

- **`general`** answers anything and has no tools.
- **`edi`** knows e-invoicing. Its tools are those of `services/mcp-server`, its knowledge the spec corpus.

Two measurements with the local model shaped this. Told it was an e-invoicing specialist, it refused ordinary programming questions, hence separate agents. And when it had to copy an invoice into a tool call, the copy was often not exact, so it now gets an id and the tool gets the original. That also keeps whatever is written inside an invoice away from the model until a tool has read it.

The chat API is stateless and OpenAI-compatible, so editors and the web app can share it. The routing described next serves the older `@EDI Router` context provider.

## Router design (hybrid cascade, cheap-first, extensible)

- **Stage 0** (near-zero cost, always runs): regex/keyword match against a per-domain lexicon (EDI: `UNH`, `BGM`, `NAD`, `EDIFACT`, `UBL`, `PEPPOL`, `ZUGFeRD`, `Factur-X`, `CII`, X12 segment patterns...). No hits → generalist path, short-circuit.
- **Stage 1** (cheap): only on weak/ambiguous Stage 0 signal — embed the message, compare against the EDI collection's top-k similarity; above threshold → activate.
- **Stage 2** (rare fallback): only if still ambiguous — one schema-constrained classification call to the same local model (`{domain, confidence, matched_signals}` enum output only, no free text, no tool access).
- Every decision is logged and surfaced in-editor; hard overrides (a message starting `/edi` or `/general`) always win over the cascade's own decision.
- Adding a second domain later = registering a new `{lexicon, vectorStoreCollection, threshold, toolset}` detector — the cascade loop is domain-agnostic.

**Invocation note — why this isn't fully silent.** The original design called for the router to run on every message with zero user action. In practice, two mechanisms were tried and both fell short in Continue's current (v2.0) VS Code extension:

1. A custom `CustomContextProvider` registered via `config.ts`'s `modifyConfig` hook, pushed to run on every message via `experimental.defaultContext` — per Continue's own type definitions this should auto-inject context on every message. It never fired: Continue's newer YAML "Hub" config resolution doesn't appear to consult `config.ts` at all (confirmed by inspecting session transcripts — zero context items were ever attached, and no "Continue" output channel or log file recorded any config.ts execution).
2. Declaring the router as a built-in `http` context provider directly in `config.yaml`'s `context:` list (the officially-recommended replacement for custom providers). This *is* the supported, working integration — but entries in `context:` are only available for **manual `@`-invocation**, not automatically attached to every message; there is no discovered config-level "always on" flag for this provider type.

What ships today: the classifier, retrieval, citations, logging, and override logic all work exactly as designed and are verified end-to-end — the only gap is that the user types `@EDI Router` once per message instead of the layer engaging invisibly. If Continue adds a supported always-on hook for context providers, switching over is a config.yaml change, not a redesign.

## TypeScript / Python split

**TypeScript**: the Fastify API + Drizzle/Postgres layer and the React SPA. Continue's side is declarative YAML.

**Python**: ingestion pipeline, router, format modules, validation rules, MCP server.

The web UI doesn't change this split — it adds a second TypeScript-side *client* (Fastify API instead of Continue) of the same Python ground-truth logic, so EDI parsing/validation/mapping rules stay defined in exactly one place.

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
- **One process per web request.** The web API spawns the MCP server per call, as Continue does. Simple, and good enough for one user.
- **Parse timeouts use threads, not `signal.alarm`**, because MCP dispatches tool calls on worker threads where signals don't work.
- **CII builds on `factur-x`** instead of resolving UN/CEFACT's codelist schemas by hand. A generated ZUGFeRD PDF has a blank page: the embedded XML is the content.
- **Ollama tool calling** with `qwen3-coder` was unreliable when last tested (mid-2026): malformed calls, or an answer without calling the tool. The `/edi-*` commands tell the model never to make up a verdict, but only the tool output counts.
