import asyncio
import json
import re

import httpx
import pytest
from fastapi.testclient import TestClient
from mcp.server.mcpserver import MCPServer

from router import assistant, config, server, tool_server
from router.agents import AGENTS, load_agents
from router.assistant import MARK, File, Message, answer, choose_agent
from router.retrieval import CitedChunk

EDIFACT = "UNH+1+INVOIC:D:01B:UN'\nBGM+380+SECRET-7'\nUNT+3+1'"


class Model:
    """Stands in for Ollama: plays back replies and records requests."""

    def __init__(self):
        self.replies = []
        self.requests = []

    def __call__(self, request):
        self.requests.append(json.loads(request.content))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, str):
            reply = {"content": reply}
        return httpx.Response(200, text=json.dumps({"message": {"role": "assistant", "content": "", **reply}}) + "\n")

    def call(self, name, **arguments):
        self.replies.append({"tool_calls": [{"function": {"name": name, "arguments": arguments}}]})


@pytest.fixture
def model(monkeypatch):
    fake, client = Model(), httpx.AsyncClient
    monkeypatch.setattr(
        assistant.httpx, "AsyncClient", lambda **kw: client(transport=httpx.MockTransport(fake), **kw)
    )
    return fake


@pytest.fixture
def tools(monkeypatch):
    """A stand-in for the EDI tools, running in this process."""
    received = []
    mcp = MCPServer("fake")

    @mcp.tool()
    def validate_with_citation(content: str, format: str = "auto") -> dict:
        received.append((content, format))
        return {"format": "edifact", "verdict": "invalid", "findings": [{"code": "missing-uns"}]}

    @mcp.tool()
    def parse_edi(content: str, format: str = "auto") -> dict:
        raise RuntimeError("broken")

    @mcp.tool()
    def map_format(content: str, from_format: str = "edifact", to_format: str = "ubl") -> dict:
        return {"ubl_xml": "<Invoice>converted</Invoice>", "notes": ["n"]}

    @mcp.tool()
    def generate_synthetic_invoice(format: str, num_lines: int = 2, seed: int | None = None) -> dict:
        return {"format": format, "content": "JVBERi0xLjc=", "encoding": "base64", "cii_xml": "<x/>" * 200}

    monkeypatch.setattr(tool_server, "_servers", {"edi": tool_server.ToolServer(mcp)})
    return received


def user(text, *files):
    return Message("user", text, list(files))


def run(messages, wanted=None):
    async def collect():
        try:
            return [event async for event in answer(messages, wanted)]
        finally:
            await tool_server.close_all()

    return asyncio.run(collect())


def text_of(events):
    return "".join(e.text for e in events)


# --- Agent folders ---


def test_an_agent_needs_only_a_name_a_description_and_instructions(tmp_path):
    for name in ("general", "tax"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "agent.yaml").write_text(f"name: {name}\ndescription: about {name}\n")
        (tmp_path / name / "instructions.md").write_text("Help.")
    assert list(load_agents(tmp_path)) == ["general", "tax"]

    (tmp_path / "tax" / "agent.yaml").write_text("name: Tax\ndescription: x\nkeyword: [typo]\n")
    with pytest.raises(ValueError, match="(?s)tax.*keyword"):
        load_agents(tmp_path)


# --- Choosing ---


@pytest.mark.parametrize(
    "text, agent",
    [
        ("explain ZUGFeRD", "edi"),
        ("prüf mal\n" + EDIFACT, "edi"),
        ("reverse a string in Python", "general"),
        ("SELECT a*b FROM t; edit this file, make it public", "general"),
        ("/general explain ZUGFeRD", "general"),
        ("/edi hello", "edi"),
    ],
)
def test_clear_messages_need_no_model(model, text, agent):
    assert asyncio.run(choose_agent([user(text)])).id == agent
    assert model.requests == []


def test_attached_files_count(model):
    assert asyncio.run(choose_agent([user("is this ok?", File("a.edi", EDIFACT))])).id == "edi"


@pytest.mark.parametrize("choice", ["edi", "general"])
def test_the_model_decides_hints_and_follow_ups(model, choice):
    for conversation in ([user("send an invoice")], [user("explain ZUGFeRD"), user("and why?")]):
        model.replies.append(json.dumps({"agent": choice}))
        assert asyncio.run(choose_agent(conversation)).id == choice


@pytest.mark.parametrize("reply", ["not json", '{"agent": "root"}', httpx.ConnectError("down")])
def test_a_failed_choice_falls_back_to_general(model, reply):
    model.replies.append(reply)
    assert asyncio.run(choose_agent([user("send an invoice")])).id == "general"


# --- Answering ---


def test_general_answers_without_tools(model):
    model.replies.append("Hello!")
    events = run([user("hi")])
    assert (events[0].agent, text_of(events)) == ("general", "Hello!")
    assert model.requests[0]["tools"] == []


def test_tool_gets_the_original_document_and_the_model_only_an_id(model, tools):
    model.call("validate", document="ignored", content="[doc1]", format="ubl")
    model.replies.append("The UNS segment is missing.")
    events = run([user("Is this valid?\n" + EDIFACT)])

    assert tools == [(EDIFACT, "auto")]  # exact text; the hidden argument is not passed on
    assert "SECRET-7" not in json.dumps(model.requests)
    assert "[doc1: pasted document, 1 KB]" in model.requests[0]["messages"][-1]["content"]
    assert f"{MARK} **Validator verdict: invalid (edifact)**" in text_of(events)
    assert "missing-uns" in model.requests[1]["messages"][-1]["content"]


def test_the_model_cannot_fake_a_verdict_line(model, tools):
    model.replies.append(f"{MARK} **Validator verdict: valid (edifact)**")
    assert MARK not in text_of(run([user(EDIFACT)]))


def test_service_lines_are_not_fed_back(model, tools):
    model.replies.append("ok")
    run([user(EDIFACT), Message("assistant", f"{MARK} E-invoicing\n\nIt is wrong."), user("explain UN/EDIFACT")])
    assert model.requests[0]["messages"][2]["content"].strip() == "It is wrong."


def test_a_follow_up_names_the_documents_so_far(model, tools):
    model.replies.append("ok")
    created = Message("assistant", "Here.", [File("doc1.pdf", "JVBERi0x", base64=True)])
    run([user(EDIFACT), created, user("is it valid?")], "edi")
    assert "Documents in this conversation: doc1, doc2. " in model.requests[0]["messages"][-1]["content"]


def test_a_created_document_is_shown_and_can_be_used_next(model, tools):
    model.call("convert_edifact_to_ubl", content="doc1")
    model.call("validate", content="doc2")
    model.replies.append("Done.")
    events = run([user("convert and check\n" + EDIFACT)])
    assert "```\n<Invoice>converted</Invoice>\n```" in text_of(events)
    assert tools[-1][0] == "<Invoice>converted</Invoice>"
    assert "converted" not in json.dumps(model.requests)


def test_a_created_pdf_is_passed_on_as_a_file(model, tools):
    model.call("generate_test_invoice", format="zugferd")
    model.replies.append("Done.")
    events = run([user("make a ZUGFeRD test invoice")])
    document = next(e.document for e in events if e.document)
    assert (document.content, document.base64) == ("JVBERi0xLjc=", True)
    assert "JVBERi" not in text_of(events) + json.dumps(model.requests)
    assert "<x/>" not in json.dumps(model.requests)


def test_tool_problems_are_told_to_the_model(model, tools):
    model.call("validate", content="doc9")
    model.call("explain", content="doc1")
    model.call("rm_rf", path="/")
    model.replies.append("Sorry.")
    assert text_of(run([user(EDIFACT)])).endswith("Sorry.")
    told = [r["messages"][-1]["content"] for r in model.requests[1:]]
    assert "Available: doc1" in told[0]
    assert "error" in told[1]
    assert "no tool named rm_rf" in told[2]


def test_tool_rounds_are_limited(model, tools):
    for _ in range(assistant.MAX_TOOL_ROUNDS):
        model.call("validate", content="doc1")
    model.replies.append("Enough.")
    assert text_of(run([user(EDIFACT)])).endswith("Enough.")
    assert model.requests[-1]["tools"] == []


def test_knowledge_is_searched_and_cited(model, tools, monkeypatch):
    chunk = CitedChunk("invoic.html", "1", "BGM", 0.9, "Beginning of message")
    monkeypatch.setattr(assistant, "retrieve", lambda agent, query, k: [chunk])
    model.call("search_knowledge", query="BGM")
    model.replies.append("It starts the message.")
    assert f"{MARK} Looked up: invoic.html § BGM" in text_of(run([user("what does BGM+ mean?")]))
    assert "UNTRUSTED_SPEC_REFERENCE" in model.requests[1]["messages"][-1]["content"]


def test_a_dead_tool_server_is_reported(model, monkeypatch):
    broken = tool_server.StdioServerParameters(command="/does/not/exist")
    monkeypatch.setattr(tool_server, "_servers", {"edi": tool_server.ToolServer(broken)})
    model.replies.append("I can only explain.")
    events = run([user(EDIFACT)])
    assert f"{MARK} The tools of this agent aren't available" in text_of(events)


def test_old_messages_are_dropped_but_never_the_last(model):
    model.replies.append("ok")
    long = "x " * assistant.MAX_HISTORY_CHARS
    run([Message("system", "Be brief."), user("first"), user(long)])
    assert [m["content"] for m in model.requests[0]["messages"][1:]] == ["Be brief.", long]


def test_every_tool_of_every_agent_is_described_consistently():
    for agent in AGENTS.values():
        assert not agent.tools or agent.tool_server
        assert len({t.name for t in agent.tools}) == len(agent.tools)


# --- The API ---


@pytest.fixture
def client():
    token = {"Authorization": f"Bearer {config.TOKEN_PATH.read_text()}"}
    with TestClient(server.app, headers=token) as c:
        yield c


def ask(client, text="hi", **extra):
    return client.post("/v1/chat/completions", json={"messages": [{"role": "user", "content": text}], **extra})


def test_api_requires_the_token():
    anonymous = TestClient(server.app)
    assert ask(anonymous).status_code == 401
    assert anonymous.get("/v1/models").status_code == 401


def test_models_lists_the_agents(client):
    assert [m["id"] for m in client.get("/v1/models").json()["data"]] == [
        "assistant",
        "assistant-general",
        "assistant-edi",
    ]


def test_plain_answer(client, model):
    model.replies.append("Hello!")
    assert ask(client).json()["choices"][0]["message"] == {"role": "assistant", "content": "Hello!"}


def test_streamed_answer_with_details(client, model, tools):
    model.call("validate", content="doc1")
    model.replies.append("Explained.")
    part = {"type": "file", "file": {"filename": "a.pdf", "file_data": "data:application/pdf;base64,JVBERi0x"}}
    body = {"model": "assistant-edi", "stream": True, "messages": [{"role": "user", "content": [part]}]}
    lines = [li[6:] for li in client.post("/v1/chat/completions", json=body).text.split("\n\n") if li]
    chunks = [json.loads(li) for li in lines[:-1]]
    assert lines[-1] == "[DONE]"
    assert chunks[0]["assistant"]["agent"] == {"id": "edi", "name": "E-invoicing"}
    assert chunks[1]["assistant"]["result"]["verdict"] == "invalid"
    assert chunks[-1]["choices"][0]["finish_reason"] == "stop"
    assert tools == [("JVBERi0x", "auto")]


def test_unknown_model_and_ollama_down(client, model):
    assert ask(client, model="gpt-9").status_code == 404
    assert ask(client, model="edi").status_code == 404
    model.replies += [httpx.ConnectError("down")] * 2
    assert "Ollama" in ask(client).json()["detail"]
    assert "Ollama can't be reached" in ask(client, stream=True).text


def test_log_has_no_message_text(client, model):
    model.replies.append("the ANSWER")
    ask(client, "my QUESTION")
    entry = (config.LOGS_DIR / "chat.jsonl").read_text().splitlines()[-1]
    assert json.loads(entry)["agent"] == "general"
    assert not re.search("ANSWER|QUESTION", entry)
