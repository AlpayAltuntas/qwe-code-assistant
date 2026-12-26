"""Runs an agent's MCP server and keeps it running, so that its schemas are
loaded once and not per call."""

import asyncio
import json
import os
import shutil
from typing import Any

from mcp import Client, StdioServerParameters

from router.agents import Agent
from router.config import REPO_ROOT

START_TIMEOUT_SECONDS = 60
CALL_TIMEOUT_SECONDS = 60


class ToolServerError(RuntimeError):
    pass


def _command(agent: Agent) -> StdioServerParameters:
    command = agent.tool_server
    if os.environ.get("MCP_SANDBOX") == "docker" and agent.sandboxed_tool_server:
        command = agent.sandboxed_tool_server
    program = command[0] if shutil.which(command[0]) else str(REPO_ROOT / command[0])
    return StdioServerParameters(command=program, args=command[1:], cwd=REPO_ROOT)


class ToolServer:
    """The MCP client has to be opened and closed by the same task, so one
    background task owns it and works through a queue."""

    def __init__(self, server: Any) -> None:  # whatever mcp.Client accepts
        self._server = server
        self._queue: asyncio.Queue = asyncio.Queue()
        self._task: asyncio.Task | None = None

    async def _run(self) -> None:
        async with Client(self._server, read_timeout_seconds=CALL_TIMEOUT_SECONDS) as client:
            while True:
                work, answer = await self._queue.get()
                try:
                    result = await work(client)
                except Exception as exc:  # noqa: BLE001 - belongs to the caller
                    if not answer.done():
                        answer.set_exception(exc)
                else:
                    if not answer.done():
                        answer.set_result(result)

    async def _do(self, work) -> Any:
        if self._task is None or self._task.done():
            self._queue = asyncio.Queue()
            self._task = asyncio.create_task(self._run())
        answer = asyncio.get_running_loop().create_future()
        await self._queue.put((work, answer))
        await asyncio.wait(
            {answer, self._task},
            timeout=START_TIMEOUT_SECONDS + CALL_TIMEOUT_SECONDS,
            return_when=asyncio.FIRST_COMPLETED,
        )
        if answer.done():
            try:
                return answer.result()
            except Exception as exc:
                raise ToolServerError(f"tool call failed: {exc}") from exc
        answer.cancel()
        if self._task.done():
            raise ToolServerError("the tool server stopped or could not be started")
        raise ToolServerError("the tool server did not answer in time")

    async def schemas(self) -> dict[str, dict]:
        result = await self._do(lambda client: client.list_tools())
        return {tool.name: tool.input_schema for tool in result.tools}

    async def call(self, name: str, arguments: dict) -> dict:
        result = await self._do(lambda client: client.call_tool(name, arguments))
        text = "".join(block.text for block in result.content if block.type == "text")
        if result.is_error:
            return {"error": text}
        try:
            value = json.loads(text)
        except ValueError:
            value = text
        return value if isinstance(value, dict) else {"result": value}

    async def close(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)


_servers: dict[str, ToolServer] = {}


def server_for(agent: Agent) -> ToolServer:
    if agent.id not in _servers:
        _servers[agent.id] = ToolServer(_command(agent))
    return _servers[agent.id]


async def close_all() -> None:
    await asyncio.gather(*(server.close() for server in _servers.values()))
    _servers.clear()
