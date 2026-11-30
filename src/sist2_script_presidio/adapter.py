"""Typed boundary around the pinned, currently untyped sist2-python API."""

from __future__ import annotations

import importlib
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Protocol, cast


class Document(Protocol):
    """Document fields returned by sist2-python's keyset iterator."""

    id: int
    version: int
    json_data: dict[str, Any]


class Descriptor(Protocol):
    """Fields consumed from the adapter's index descriptor."""

    id: str


class Sist2IndexAdapter:
    """Typed wrapper for the public adapter methods verified in sist2-python 2.1."""

    def __init__(self, path: Path) -> None:
        module = importlib.import_module("sist2")
        index_type = module.Sist2Index
        self._index = index_type(str(path))
        self.conn = cast(sqlite3.Connection, self._index.conn)
        columns = {
            row[1] for row in self.conn.execute("PRAGMA table_info(tag)").fetchall()
        }
        if not {"id", "tag"}.issubset(columns):
            self.conn.close()
            raise RuntimeError("sist2 tag table schema is unsupported")

    @property
    def descriptor(self) -> Descriptor:
        return cast(Descriptor, self._index.descriptor)

    def document_count(self) -> int:
        return cast(int, self._index.document_count())

    def document_iter(self) -> Iterator[Document]:
        return cast(Iterator[Document], self._index.document_iter())

    def get(self, key: str, default: str | None = None) -> str | None:
        return cast(str | None, self._index.get(key, default))

    def set(self, key: str, value: str) -> None:
        self._index.set(key, value)

    def update_document(self, doc: Document) -> None:
        self._index.update_document(doc)

    def document_tags(self, document_id: int) -> list[str]:
        """Read the tag table to preserve tags omitted from JSON after scans."""
        rows = self.conn.execute(
            "SELECT tag FROM tag WHERE id = ? ORDER BY tag", (document_id,)
        ).fetchall()
        if any(not isinstance(row[0], str) for row in rows):
            raise RuntimeError("sist2 tag table contains a malformed tag")
        return [row[0] for row in rows]

    def document_tags_bulk(self, document_ids: list[int]) -> dict[int, list[str]]:
        """Read the tag table for multiple documents in a single query."""
        if not document_ids:
            return {}
        placeholders = ",".join("?" for _ in document_ids)
        rows = self.conn.execute(
            f"SELECT id, tag FROM tag WHERE id IN ({placeholders}) ORDER BY id, tag",
            document_ids,
        ).fetchall()
        result: dict[int, list[str]] = {doc_id: [] for doc_id in document_ids}
        for doc_id, tag in rows:
            if not isinstance(tag, str) or not isinstance(doc_id, int):
                raise RuntimeError("sist2 tag table contains malformed data")
            result[doc_id].append(tag)
        return result

    def sync_tag_table(self) -> None:
        self._index.sync_tag_table()

    def commit(self) -> None:
        self._index.commit()


def print_sist2_progress(done: int, count: int) -> None:
    """Emit the machine-readable progress record used by sist2-admin."""
    module = importlib.import_module("sist2")
    progress = module.print_progress
    progress(done, count)
