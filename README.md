# qwe-code-assistant

A local, private, offline AI assistant for anything, with specialist agents that take over in their field. The first one is for e-invoicing. The same assistant answers in VS Code and in the web app. Everything runs on-device via [Ollama](https://ollama.com); no code, invoice data, or PII leaves the machine.

See [`docs/architecture.md`](docs/architecture.md) for the component design and [`docs/threat-model.md`](docs/threat-model.md) for the STRIDE / OWASP-LLM-Top-10 analysis.

## Status

Every message goes to one agent, picked automatically and named in the answer:

- **General**: programming and everything else.
- **E-invoicing**: checks, explains, converts and creates invoices with real tools, and looks things up in the specs. Verdicts always come from the validator, never from the model.

An agent is a folder with instructions, documents and tools. [Adding one](agents/README.md) takes no code unless it needs tools of its own. VS Code also has inline edit, autocomplete, `@codebase` and slash commands through Continue.dev. The web app has pages for the e-invoicing tools as well.

| Format | Validated against |
|---|---|
| EDIFACT INVOIC D.01B | structure, control counts, amounts |
| X12 810 | structure, control numbers and counts, amounts |
| UBL 2.1 | OASIS schema + official EN 16931 rules |
| UBL-TR 1.2 (e-Fatura / e-Arşiv) | GİB schema + GİB Schematron rules, totals |
| CII | schema + Factur-X / EN 16931 rules |
| ZUGFeRD / Factur-X | the same, on the XML embedded in the PDF |

Known limits: converting covers the fields ordinary invoices use, and lists whatever it could not carry over. The assistant is a local model: its explanations can be wrong, the validator's verdict above them is not its own.

## Prerequisites

- macOS, Apple Silicon, 32GB+ unified memory
- [Homebrew](https://brew.sh)
- Ollama and VS Code (installed via the setup script below)

## Setup

```sh
./scripts/setup.sh
```

This installs what is missing (Ollama, VS Code, uv, Node.js, the Continue.dev extension), pulls the models, builds the spec index, downloads the validation rules, and writes `~/.continue/config.yaml` (an existing, different one is backed up next to it first). Re-run it after pulling changes to `apps/vscode-config/config.yaml`.

The web app also needs a local Postgres database, set up once by hand: [`services/web-api/README.md`](services/web-api/README.md).

## Running

```sh
scripts/dev-up.sh             # everything; web app at http://127.0.0.1:5173
scripts/dev-up.sh --no-web    # only what the VS Code assistant needs
scripts/dev-up.sh --dev       # web app with hot reload
scripts/dev-up.sh --sandbox   # web app's EDI tools in a locked-down container
```

Ctrl-C stops whatever the script started.

## Slash commands

Type `/` in Continue chat, with the context named here attached.

| Command | Does |
|---|---|
| `/review` | reviews the current changes (`@diff`) |
| `/tests` | writes tests for the selected code |
| `/fix` | finds the root cause of an error (`@terminal`, `@problems`) |
| `/repo-overview` | explains how the repository fits together (`@codebase`) |
| `/plan-change` | plans a change across files (`@codebase`) |
| `/edi-validate`, `/edi-map`, `/edi-testdata` | check, convert or create an invoice |

## Tests

```sh
(cd services/mcp-server && uv run pytest)
(cd services/router && uv run pytest)
(cd services/web-api && npm run typecheck && npm test)
(cd apps/web && npm run lint && npm run build)
```

None of them need Ollama, Postgres or a running service. CI runs the same on every pull request.

## Verifying it works

```sh
curl 127.0.0.1:11434/v1/models
```

should list `qwen3-coder:30b`. Then start `scripts/dev-up.sh`, open any project in VS Code, open the Continue panel, choose the model **Assistant**, and:

1. Ask it to explain a file.
2. Request a small inline edit/refactor.
3. Ask "create a UBL test invoice and check it". The answer starts with `▸ E-invoicing`.

All three should stream responses from the local model with no network activity — confirm via Activity Monitor's Network tab or `nettop` while chatting.

## Roadmap

1. **Generalist assistant**: chat, edit and autocomplete for any language.
2. **Hardening**: `@codebase` index, slash commands, `dev-up.sh`.
3. **Spec grounding**: cited lookups over the EDIFACT, UBL and CII specs.
4. **EDI tools** (`services/mcp-server`): MCP server, optional Docker sandbox.
5. **More formats**: CII, ZUGFeRD/Factur-X, X12 810, UBL-TR, with the official business rules.
6. **Web app** (`apps/web`, `services/web-api`): chat with the assistant, and for e-invoicing generate, inspect, map, create, history.
7. **Assistant with agents** (`agents`, `services/router`): the same in VS Code and the web app.

## License

Apache-2.0 — see [`LICENSE`](LICENSE).
