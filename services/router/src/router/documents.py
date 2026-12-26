"""Keeps documents out of the model's hands.

A document in the conversation is replaced by an id like [doc1: ...]. The model
passes the id to a tool, and the tool gets the original text: a model that
copies an invoice into a tool call may change it on the way.
"""

import re
from dataclasses import dataclass


@dataclass
class Document:
    id: str
    name: str
    content: str
    base64: bool = False

    @property
    def placeholder(self) -> str:
        return f"[{self.id}: {self.name}, {max(1, len(self.content) // 1024)} KB]"


class Documents:
    """The documents of one conversation, numbered in order of appearance."""

    def __init__(self) -> None:
        self._documents: dict[str, Document] = {}

    def add(self, content: str, name: str, base64: bool = False) -> Document:
        for known in self._documents.values():
            if known.content == content:
                return known
        document = Document(f"doc{len(self._documents) + 1}", name, content, base64)
        self._documents[document.id] = document
        return document

    def get(self, document_id: object) -> Document | None:
        # Models sometimes pass "[doc1]" or "doc1: name".
        match = re.search(r"doc\d+", str(document_id))
        return self._documents.get(match[0]) if match else None

    def ids(self) -> list[str]:
        return list(self._documents)

    def replace_in(self, text: str, patterns: list[re.Pattern]) -> str:
        for pattern in patterns:
            text = pattern.sub(lambda m: self.add(m[0], "pasted document").placeholder, text)
        return text
