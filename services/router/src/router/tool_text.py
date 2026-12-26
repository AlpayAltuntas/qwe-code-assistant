"""Finds tool calls that the model wrote as text.

Qwen3-Coder sometimes leaves out the opening <tool_call> tag. Ollama then passes
the call on as part of the answer:

    <function=validate>
    <parameter=content>
    doc1
    </parameter>
    </function>
    </tool_call>
"""

import json
import re

START = "<function="
CALL = re.compile(r"<function=([\w-]+)>(.*?)</function>(?:\s*</tool_call>)?", re.DOTALL)
PARAMETER = re.compile(r"<parameter=([\w-]+)>\n?(.*?)\n?</parameter>", re.DOTALL)


def _arguments(body: str, schema: dict) -> dict:
    properties = schema.get("properties", {})
    arguments = {}
    for name, value in PARAMETER.findall(body):
        if properties.get(name, {}).get("type") != "string":
            try:
                value = json.loads(value)
            except ValueError:
                pass
        arguments[name] = value
    return arguments


class TextCalls:
    """Takes the answer piece by piece. feed() returns what can be shown already
    and holds back what may be a call; finish() returns the rest and the calls."""

    def __init__(self, tools: list[dict]) -> None:
        self._schemas = {t["function"]["name"]: t["function"].get("parameters") or {} for t in tools}
        self._held = ""

    def feed(self, text: str) -> str:
        if not self._schemas:
            return text
        self._held += text
        cut = self._held.find(START)
        if cut < 0:  # the end may be the beginning of START
            cut = next(
                (len(self._held) - n for n in range(len(START) - 1, 0, -1) if self._held.endswith(START[:n])),
                len(self._held),
            )
        shown, self._held = self._held[:cut], self._held[cut:]
        return shown

    def finish(self) -> tuple[str, list[dict]]:
        calls = []

        def take(match: re.Match) -> str:
            if match[1] not in self._schemas:
                return match[0]  # just text, such as an example
            arguments = _arguments(match[2], self._schemas[match[1]])
            calls.append({"function": {"name": match[1], "arguments": arguments}})
            return ""

        rest, self._held = CALL.sub(take, self._held), ""
        return rest.rstrip() if calls else rest, calls
