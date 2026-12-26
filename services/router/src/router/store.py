"""The search index: passages of reference documents with their embeddings, in
one SQLite file.

Holds only reference documents, never real invoice payloads. See
docs/threat-model.md I1.
"""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

import numpy as np

from router import config


@dataclass
class Passage:
    document: str
    sha256: str  # of the document
    section: str
    text: str


@contextmanager
def _database() -> Iterator[sqlite3.Connection]:
    """One transaction."""
    config.INDEX_PATH.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(config.INDEX_PATH, timeout=30)
    try:
        with connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS passages (collection TEXT, document TEXT, sha256 TEXT,"
                " section TEXT, text TEXT, vector BLOB)"
            )
            connection.execute("CREATE INDEX IF NOT EXISTS by_document ON passages (collection, document, sha256)")
            yield connection
    finally:
        connection.close()


def replace_document(collection: str, document: str, passages: list[Passage], vectors: list[list[float]]) -> None:
    """Puts these passages in the place of what is stored for the document. Without
    any, the document is removed."""
    rows = [
        (collection, document, p.sha256, p.section, p.text, np.asarray(v, dtype="<f4").tobytes())
        for p, v in zip(passages, vectors, strict=True)
    ]
    with _database() as database:
        database.execute("DELETE FROM passages WHERE collection = ? AND document = ?", (collection, document))
        database.executemany("INSERT INTO passages VALUES (?, ?, ?, ?, ?, ?)", rows)


def documents(collection: str) -> dict[str, str]:
    """The stored documents and their checksums."""
    if not config.INDEX_PATH.exists():
        return {}
    with _database() as database:
        return dict(
            database.execute("SELECT DISTINCT document, sha256 FROM passages WHERE collection = ?", (collection,))
        )


def load(collection: str) -> tuple[list[Passage], np.ndarray]:
    """The passages, and their embeddings as the rows of a matrix."""
    rows = []
    if config.INDEX_PATH.exists():
        with _database() as database:
            rows = database.execute(
                "SELECT document, sha256, section, text, vector FROM passages WHERE collection = ? ORDER BY rowid",
                (collection,),
            ).fetchall()
    vectors = [np.frombuffer(row[4], dtype="<f4") for row in rows]
    return [Passage(*row[:4]) for row in rows], np.stack(vectors) if rows else np.empty((0, 0), dtype="<f4")


def state() -> tuple[int, int] | None:
    """Changes whenever something is stored, also by another process."""
    try:
        stat = config.INDEX_PATH.stat()
    except FileNotFoundError:
        return None
    return stat.st_mtime_ns, stat.st_size
