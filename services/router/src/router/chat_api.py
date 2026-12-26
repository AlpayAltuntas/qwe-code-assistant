"""The assistant as an OpenAI-compatible chat API, which editors and the web
app can both talk to.

Models: "assistant" picks an agent per message, "assistant-<id>" always uses
that agent. Streamed chunks carry an extra "assistant" object with the agent,
tool results and documents, for clients that show more than text.
"""

import json
import time
import uuid
from collections.abc import AsyncIterator
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from router.agents import AGENTS, DEFAULT_AGENT
from router.assistant import MARK, Event, File, Message, ModelError, answer
from router.logging_utils import log_chat

AUTO = "assistant"
MAX_CONVERSATION_CHARS = 5_000_000
# Editors ask for things like a chat title this way. That is no job for a specialist.
SHORT_ANSWER_TOKENS = 64

api = APIRouter(prefix="/v1")


class ChatMessage(BaseModel):
    role: Literal["system", "developer", "user", "assistant", "tool"]
    content: str | list[dict[str, Any]] | None = None
    tool_calls: list[dict[str, Any]] | None = None
    tool_call_id: str | None = None


class ChatRequest(BaseModel):
    model: str = AUTO
    messages: list[ChatMessage] = Field(min_length=1)
    stream: bool = False
    tools: list[dict[str, Any]] | None = None
    max_tokens: int | None = None


def _file(part: dict) -> File:
    """An OpenAI "file" part: {"file": {"filename", "file_data"}}, where the data
    is a base64 data URL, or plain text."""
    file = part.get("file") or {}
    name, data = str(file.get("filename") or "file"), str(file.get("file_data") or "")
    if data.startswith("data:") and ";base64," in data[:200]:
        return File(name, data.split(";base64,", 1)[1], base64=True)
    return File(name, data)


def _messages(messages: list[ChatMessage]) -> list[Message]:
    names: dict[str, str] = {}  # of the called tools, by call id
    converted = []
    for message in messages:
        new = _message(message)
        for call in message.tool_calls or []:
            function = call.get("function") or {}
            names[str(call.get("id"))] = name = str(function.get("name"))
            try:
                arguments = json.loads(function.get("arguments") or "{}")
            except ValueError:
                arguments = {}
            new.calls.append({"name": name, "arguments": arguments if isinstance(arguments, dict) else {}})
        if message.role == "tool":
            new.tool_name = names.get(str(message.tool_call_id), "tool")
        converted.append(new)
    return converted


def _message(message: ChatMessage) -> Message:
    role = "system" if message.role == "developer" else message.role
    if message.content is None or isinstance(message.content, str):
        return Message(role, message.content or "")
    texts, files = [], []
    for part in message.content:
        if part.get("type") == "text":
            texts.append(str(part.get("text", "")))
        elif part.get("type") == "file":
            files.append(_file(part))
        else:
            texts.append(f"[attachment of type {part.get('type')!r}, which can't be read here]")
    return Message(role, "\n".join(texts), files)


def _text(event: Event) -> str:
    if event.agent and event.agent != DEFAULT_AGENT:
        return f"{MARK} {AGENTS[event.agent].name}\n\n"
    return event.text


def _tool_calls(event: Event) -> list[dict]:
    return [
        {
            "index": index,
            "id": f"call_{uuid.uuid4().hex[:12]}",
            "type": "function",
            "function": {"name": call["name"], "arguments": json.dumps(call["arguments"], ensure_ascii=False)},
        }
        for index, call in enumerate(event.calls or [])
    ]


def _details(event: Event) -> dict | None:
    details: dict[str, Any] = {}
    if event.agent:
        details["agent"] = {"id": event.agent, "name": AGENTS[event.agent].name}
    if event.tool:
        details |= {"tool": event.tool, "result": event.result}
    if event.document:
        d = event.document
        details["document"] = {"id": d.id, "name": d.name, "content": d.content, "base64": d.base64}
    return details or None


async def _logged(request: ChatRequest, messages: list[Message], wanted: str | None) -> AsyncIterator[Event]:
    """What happened, never what was said (docs/threat-model.md I3)."""
    started, agent, tools, outcome = time.monotonic(), None, [], "cancelled"
    try:
        client_tools = [t for t in request.tools or [] if (t.get("function") or {}).get("name")]
        async for event in answer(messages, wanted, client_tools):
            agent = event.agent or agent
            if event.tool:
                tools.append(event.tool)
            tools += [call["name"] for call in event.calls or []]
            yield event
        outcome = "ok"
    except ModelError:
        outcome = "model error"
        raise
    finally:
        log_chat(
            {
                "model": request.model,
                "messages": len(messages),
                "agent": agent,
                "tools": tools,
                "outcome": outcome,
                "seconds": round(time.monotonic() - started, 1),
            }
        )


@api.get("/models")
def models() -> dict:
    entries = [{"id": AUTO, "name": "Automatic", "description": "Picks the right agent for each message."}]
    entries += [
        {"id": f"{AUTO}-{a.id}", "name": a.name, "description": a.description}
        for a in sorted(AGENTS.values(), key=lambda a: (a.id != DEFAULT_AGENT, a.name))
    ]
    return {"object": "list", "data": [{"object": "model", "owned_by": "local", **e} for e in entries]}


@api.post("/chat/completions", response_model=None)
async def chat_completions(request: ChatRequest) -> StreamingResponse | dict:
    wanted = None
    if request.model != AUTO:
        wanted = request.model.removeprefix(f"{AUTO}-")
        if wanted not in AGENTS or not request.model.startswith(f"{AUTO}-"):
            raise HTTPException(status_code=404, detail=f"no such model: {request.model!r}")
    elif request.max_tokens is not None and request.max_tokens <= SHORT_ANSWER_TOKENS:
        wanted = DEFAULT_AGENT
    messages = _messages(request.messages)
    if sum(len(m.text) + sum(len(f.content) for f in m.files) for m in messages) > MAX_CONVERSATION_CHARS:
        raise HTTPException(status_code=413, detail="the conversation is too large")

    events = _logged(request, messages, wanted)
    head = {"id": f"chatcmpl-{uuid.uuid4().hex}", "created": int(time.time()), "model": request.model}

    if not request.stream:
        try:
            collected = [event async for event in events]
        except ModelError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        message: dict[str, Any] = {"role": "assistant", "content": "".join(map(_text, collected))}
        calls = [call for event in collected for call in _tool_calls(event)]
        if calls:
            message["tool_calls"] = calls
        return {
            **head,
            "object": "chat.completion",
            "choices": [{"index": 0, "message": message, "finish_reason": "tool_calls" if calls else "stop"}],
        }

    def chunk(
        text: str = "", finish: str | None = None, details: dict | None = None, calls: list[dict] | None = None
    ) -> str:
        delta: dict[str, Any] = {"content": text} if text else {}
        if calls:
            delta["tool_calls"] = calls
        body = {
            **head,
            "object": "chat.completion.chunk",
            "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
        }
        if details:
            body["assistant"] = details
        return f"data: {json.dumps(body, ensure_ascii=False)}\n\n"

    async def stream() -> AsyncIterator[str]:
        finish = "stop"
        try:
            async for event in events:
                if event.calls:
                    finish = "tool_calls"
                yield chunk(_text(event), details=_details(event), calls=_tool_calls(event))
        except ModelError as exc:
            yield chunk(f"\n\n{MARK} {exc}", details={"error": str(exc)})
        yield chunk(finish=finish)
        yield "data: [DONE]\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})
