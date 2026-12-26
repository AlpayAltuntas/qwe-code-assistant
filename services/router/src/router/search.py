"""Finds the best passages for a query in a collection.

Embeddings alone are bad at names: a search for "NAD" doesn't find the section
NAD. So three things count together: closeness in meaning, shared words (BM25),
and sections that the query names. The whole collection is kept in memory, a few
thousand passages at most.
"""

import re
import threading
from collections import Counter, defaultdict
from dataclasses import dataclass

import numpy as np

from router import store
from router.parsing import NO_DESCRIPTION
from router.store import Passage

_K1, _B = 1.2, 0.75  # BM25's usual constants
_RANK_OFFSET = 60  # the usual constant for combining rankings
_PER_SECTION = 2  # so that one much repeated section doesn't take all places

_WORD = re.compile(r"\w+")
# Where a new part of a word starts: Due|Date, XML|Schema, SG|2
_BORDER = re.compile(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])|(?<=[A-Za-z])(?=\d)|(?<=\d)(?=[A-Za-z])")
_CODE = re.compile(r"[A-Z][A-Z0-9]{2,}")
_INNER_CAPITAL = re.compile(r"[a-z][A-Z]")


@dataclass
class Hit:
    passage: Passage
    score: float  # cosine similarity


def _words(text: str) -> list[str]:
    """DueDate counts as duedate, due and date."""
    return [w.lower() for word in _WORD.findall(text) for w in {word, *_BORDER.split(word)}]


def _is_name(word: str) -> bool:
    """NAD, SG2, DueDate: words that can only be meant as a name."""
    return bool(_CODE.fullmatch(word) or _INNER_CAPITAL.search(word))


def _name(section: str) -> str:
    """cbc:DueDate#1 -> DueDate"""
    return section.split("#")[0].rpartition(":")[2]


def _ranks(scores: np.ndarray) -> np.ndarray:
    ranks = np.empty(len(scores))
    ranks[np.argsort(-scores, kind="stable")] = np.arange(len(scores))
    return ranks


class _Index:
    def __init__(self, collection: str) -> None:
        self.passages, vectors = store.load(collection)
        self.vectors = vectors / np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-9)
        self.empty = np.array([NO_DESCRIPTION in p.text for p in self.passages])
        self.sections = defaultdict(list)
        self.postings = defaultdict(list)
        lengths = np.zeros(len(self.passages))
        for i, passage in enumerate(self.passages):
            self.sections[_name(passage.section)].append(i)
            document = passage.document.rpartition(".")[0].replace("_", " ")
            words = Counter(_words(f"{passage.section} {document} {passage.text}"))
            lengths[i] = words.total()
            for word, count in words.items():
                self.postings[word].append((i, count))
        self.length_factor = _K1 * (1 - _B + _B * lengths / max(lengths.mean(), 1)) if self.passages else lengths

    def _shared_words(self, query: str) -> np.ndarray:
        scores = np.zeros(len(self.passages))
        for word in set(_words(query)):
            if found := self.postings.get(word):
                rows, counts = np.array(found).T
                rarity = np.log(1 + (len(self.passages) - len(rows) + 0.5) / (len(rows) + 0.5))
                scores[rows] += rarity * counts * (_K1 + 1) / (counts + self.length_factor[rows])
        return scores

    def search(self, query: str, vector: list[float], k: int, doc_ids: list[str] | None) -> list[Hit]:
        wanted = np.array(vector, dtype=np.float32)
        closeness = self.vectors @ (wanted / max(np.linalg.norm(wanted), 1e-9))
        shared = self._shared_words(query)
        scores = 1 / (_RANK_OFFSET + _ranks(closeness)) + (shared > 0) / (_RANK_OFFSET + _ranks(shared))
        for word in set(_WORD.findall(query)):
            if word in self.sections and _is_name(word):
                scores[self.sections[word]] += 1
        scores -= 0.5 * self.empty

        best, more, seen = [], [], Counter()
        for i in np.argsort(-scores, kind="stable"):
            passage = self.passages[i]
            if doc_ids and passage.document not in doc_ids:
                continue
            section = (passage.document, _name(passage.section))
            if seen[(*section, passage.text)]:
                continue  # the same passage again
            seen[(*section, passage.text)] += 1
            seen[section] += 1
            (best if seen[section] <= _PER_SECTION else more).append(i)
            if len(best) == k:
                break
        return [Hit(self.passages[i], float(closeness[i])) for i in (best + more)[:k]]


_indexes: dict[str, tuple[object, _Index]] = {}  # with the state of the store they were read in
_lock = threading.Lock()


def search(
    collection: str, query: str, vector: list[float], k: int = 5, doc_ids: list[str] | None = None
) -> list[Hit]:
    """`doc_ids` limits the search to those source documents."""
    with _lock:
        state = store.state()
        read_in, index = _indexes.get(collection, (None, None))
        if index is None or read_in != state:
            index = _Index(collection)
            _indexes[collection] = (state, index)
    return index.search(query, vector, k, doc_ids) if index.passages else []
