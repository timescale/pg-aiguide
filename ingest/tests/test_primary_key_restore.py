"""DocumentImporter puts the chunks primary key back after the table swap.

tests/test_table_swap.py checks the same against a real Postgres, when one is
configured. This test runs everywhere, with a fake cursor.
"""

from collections.abc import Iterable
from typing import Any

import pytest
from ingest.document_importer import DocumentImporter
from ingest.models import PageSource
from psycopg.sql import Composable


class NoPagesImporter(DocumentImporter):
    def get_pages(self) -> Iterable[PageSource]:
        return []


class FakeCursor:
    """Answers the primary key lookups, and records every statement."""

    def __init__(self, has_primary_key: bool, has_unique_index: bool):
        self.has_primary_key = has_primary_key
        self.has_unique_index = has_unique_index
        self.statements: list[str] = []
        self._row: tuple[Any, ...] | None = None

    def execute(self, query: str | Composable, _params: Any = None) -> None:
        sql = query if isinstance(query, str) else query.as_string(None)
        self.statements.append(" ".join(sql.split()))
        self._row = None
        if "contype = 'p'" in sql and self.has_primary_key:
            self._row = (1,)
        if "FROM pg_index" in sql and self.has_unique_index:
            self._row = (1,)

    def fetchone(self) -> tuple[Any, ...] | None:
        return self._row


def restore(cursor: FakeCursor, pkey_name: str = "ex_chunks_pkey") -> list[str]:
    importer = NoPagesImporter("1", "ex_pages", "ex_chunks")
    importer._chunks_pkey_name = pkey_name
    importer._restore_chunks_primary_key(cursor)  # type: ignore[arg-type]
    return [s for s in cursor.statements if s.startswith("ALTER")]


def test_adds_the_primary_key_on_the_recreated_index():
    cursor = FakeCursor(has_primary_key=False, has_unique_index=True)
    assert restore(cursor) == [
        'ALTER TABLE docs."ex_chunks" ADD CONSTRAINT "ex_chunks_pkey" '
        'PRIMARY KEY USING INDEX "ex_chunks_pkey"'
    ]


def test_keeps_the_original_constraint_name():
    cursor = FakeCursor(has_primary_key=False, has_unique_index=True)
    assert restore(cursor, "chunk_id_key") == [
        'ALTER TABLE docs."ex_chunks" ADD CONSTRAINT "chunk_id_key" '
        'PRIMARY KEY USING INDEX "chunk_id_key"'
    ]


@pytest.mark.parametrize(
    ("has_primary_key", "has_unique_index"),
    [(True, True), (False, False)],
    ids=["already has a primary key", "no unique index to use"],
)
def test_changes_nothing_otherwise(has_primary_key: bool, has_unique_index: bool):
    cursor = FakeCursor(has_primary_key, has_unique_index)
    assert restore(cursor) == []
