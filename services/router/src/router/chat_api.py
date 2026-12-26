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

api = APIRouter(prefix="/v1")


class ChatMessage(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: str | list[dict[str, Any]] | None = None


class ChatRequest(BaseModel):
    model: str = AUTO
    messages: list[ChatMessage] = Field(min_length=1)
    stream: bool = False


def _file(part: dict) -> File:
    """An OpenAI "file" part: {"file": {"filename", "file_data"}}, where the data
    is a base64 data URL, or plain text."""
    file = part.get("file") or {}
    name, data = str(file.get("filename") or "file"), str(file.get("file_data") or "")
    if data.startswith("data:") and ";base64," in data[:200]:
        return File(name, data.split(";base64,", 1)[1], base64=True)
    return File(name, data)


def _message(message: ChatMessage) -> Message:
    if message.content is None or isinstance(message.content, str):
        return Message(message.role, message.content or "")
    texts, files = [], []
    for part in message.content:
        if part.get("type") == "text":
            texts.append(str(part.get("text", "")))
        elif part.get("type") == "file":
            files.append(_file(part))
        else:
            texts.append(f"[attachment of type {part.get('type')!r}, which can't be read here]")
    return Message(message.role, "\n".join(texts), files)


def _text(event: Event) -> str:
    if event.agent and event.agent != DEFAULT_AGENT:
        return f"{MARK} {AGENTS[event.agent].name}\n\n"
    return event.text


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
        async for event in answer(messages, wanted):
            agent = event.agent or agent
            if event.tool:
                tools.append(event.tool)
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
    messages = [_message(m) for m in request.messages]
    if sum(len(m.text) + sum(len(f.content) for f in m.files) for m in messages) > MAX_CONVERSATION_CHARS:
        raise HTTPException(status_code=413, detail="the conversation is too large")

    events = _logged(request, messages, wanted)
    head = {"id": f"chatcmpl-{uuid.uuid4().hex}", "created": int(time.time()), "model": request.model}

    if not request.stream:
        try:
            text = "".join([_text(event) async for event in events])
        except ModelError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        message = {"role": "assistant", "content": text}
        return {
            **head,
            "object": "chat.completion",
            "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
        }

    def chunk(text: str = "", finish: str | None = None, details: dict | None = None) -> str:
        delta = {"content": text} if text else {}
        body = {
            **head,
            "object": "chat.completion.chunk",
            "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
        }
        if details:
            body["assistant"] = details
        return f"data: {json.dumps(body, ensure_ascii=False)}\n\n"

    async def stream() -> AsyncIterator[str]:
        try:
            async for event in events:
                yield chunk(_text(event), details=_details(event))
        except ModelError as exc:
            yield chunk(f"\n\n{MARK} {exc}", details={"error": str(exc)})
        yield chunk(finish="stop")
        yield "data: [DONE]\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})
