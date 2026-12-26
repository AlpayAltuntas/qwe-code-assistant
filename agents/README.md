# Agents

Every folder here is one agent, an expert for one field. The assistant picks one for each message, in the web app and in VS Code alike.

| Agent | For |
|---|---|
| `general` | anything no other agent covers |
| `edi` | e-invoicing: EDIFACT, X12, UBL, UBL-TR, CII, ZUGFeRD/Factur-X |

## Adding one

```sh
cp -R agents/_template agents/tax     # the folder name becomes the agent's id
```

1. Edit `agent.yaml` (what it is for, when to use it) and `instructions.md` (how it should behave).
2. Put its documents, `.md` or `.txt`, into `knowledge/`, or delete that folder.
3. Check it, then restart `scripts/dev-up.sh`:

   ```sh
   cd services/router
   uv run router-agents                              # does it load?
   uv run router-agents "how much VAT on books?"     # which agent answers this?
   ```

That is all. It appears in the web app's agent list, and in VS Code the model `Assistant` uses it. To always use it in VS Code, copy one of the `Assistant (... only)` entries in `apps/vscode-config/config.yaml`, change the model to `assistant-<id>`, and run `scripts/setup.sh`.

**This repository is public.** Name the folder `agents/local-<something>` to keep an agent out of git.

## Writing one that works

- Few, unmistakable `patterns`. A pattern overrides everything, so a common word there takes messages away from the other agents. Use `keywords` for those.
- Short instructions, one rule per line. This is a local model: it follows ten clear lines better than a page.
- Try questions that should *not* reach the agent as well.
- Documents are split at headings, so give them descriptive ones. Changes are picked up at the next search.

## Tools

An agent can use the tools of an [MCP](https://modelcontextprotocol.io) server. It runs on this computer with your rights, so only use one you trust. A small one in Python:

```python
from mcp.server.mcpserver import MCPServer

server = MCPServer(name="kitchen")

@server.tool()
def convert_cups(cups: float, grams_per_cup: float) -> dict:
    """Convert cups to grams."""
    return {"grams": cups * grams_per_cup}

server.run(transport="stdio")
```

And in `agent.yaml`:

```yaml
tool_server: [uv, run, --with, mcp, agents/cooking/server.py]   # run from the repository root
tools:
  - tool: convert_cups            # its name on the server
    name: convert_cups            # the name the model sees
    description: Convert cups to grams.
```

Settings of a tool, all optional:

| Setting | Effect |
|---|---|
| `hide` | arguments the model isn't offered |
| `document` | the argument that takes a document. The model passes an id and the tool gets the original text, so the model can't alter it. What counts as a document is described under `documents` |
| `returns` | the field of the result that is a new document, shown to the user and usable by the other tools |
| `headline` | a line shown as it is, filled from the result. Use it for facts the model must not change |

In the web app, a result with `verdict` and `findings` shows as a verdict, and `error` as a warning.

[`edi/agent.yaml`](edi/agent.yaml) uses all of them.
