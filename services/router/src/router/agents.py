"""Agents: one folder each under agents/, read once at startup.

    agents/<id>/agent.yaml        what it is for, when to use it, its tools
    agents/<id>/instructions.md   the system prompt
    agents/<id>/knowledge/        documents it can search (optional)

Folders starting with "_" are skipped. agents/README.md is the guide.
Only `name` and `description` are required. These files decide which commands
run, so they are trusted like code: never load one from an untrusted source.
"""

import re
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field

from router.config import AGENTS_DIR

DEFAULT_AGENT = "general"


class Tool(BaseModel):
    """One tool of the agent's MCP server, as offered to the model."""

    model_config = ConfigDict(extra="forbid")

    tool: str  # its name on the MCP server
    name: str
    description: str
    document: str | None = None  # argument that takes a document; the model passes an id
    returns: str | None = None  # result field that is a new document
    headline: str | None = None  # shown to the user as is, filled from the result
    hide: list[str] = []  # arguments the model isn't offered


class Agent(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^[a-z][a-z0-9-]*$")
    name: str
    description: str
    instructions: str = Field(min_length=1)
    patterns: list[re.Pattern] = []
    keywords: list[str] = []
    knowledge: str = ""  # vector collection; adds the search_knowledge tool
    knowledge_files: list[Path] = []  # what is in it, if it comes from the agent's folder
    documents: list[re.Pattern] = []
    tool_server: list[str] = []
    sandboxed_tool_server: list[str] = []
    tools: list[Tool] = []

    def is_certain(self, message: str) -> bool:
        return any(p.search(message) for p in self.patterns)

    def is_possible(self, message: str) -> bool:
        return any(re.search(rf"\b{re.escape(k)}\b", message, re.IGNORECASE) for k in self.keywords)


def load_agents(directory: Path = AGENTS_DIR) -> dict[str, Agent]:
    agents = {}
    for path in sorted(directory.glob("[!_]*/agent.yaml")):
        try:
            settings = yaml.safe_load(path.read_text(encoding="utf-8"))
            instructions = (path.parent / "instructions.md").read_text(encoding="utf-8").strip()
            files = sorted(p for p in (path.parent / "knowledge").glob("*") if p.suffix in (".md", ".txt"))
            if files:
                settings = {"knowledge": f"agent-{path.parent.name}", "knowledge_files": files, **settings}
            agents[path.parent.name] = Agent(id=path.parent.name, instructions=instructions, **settings)
        except (OSError, TypeError, ValueError, yaml.YAMLError) as exc:
            raise ValueError(f"cannot load agent {path.parent.name!r}: {exc}") from exc
    if DEFAULT_AGENT not in agents:
        raise ValueError(f"{directory} needs an agent named {DEFAULT_AGENT!r}")
    return agents


AGENTS = load_agents()
