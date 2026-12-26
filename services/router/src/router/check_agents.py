"""`router-agents`: lists the agents, or tells which one answers a message."""

import asyncio
import sys

from router.agents import AGENTS
from router.assistant import Message, choose_agent


def main() -> None:
    if len(sys.argv) > 1:
        agent = asyncio.run(choose_agent([Message("user", " ".join(sys.argv[1:]))]))
        print(f"{agent.id} ({agent.name})")
        return
    for agent in AGENTS.values():
        print(f"{agent.id}: {agent.name}")
        print(f"  {agent.description}")
        print(f"  tools: {', '.join(t.name for t in agent.tools) or 'none'}")
        documents = ", ".join(p.name for p in agent.knowledge_files) or agent.knowledge or "none"
        print(f"  knowledge: {documents}")
