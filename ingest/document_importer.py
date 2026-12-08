import json
import re
from abc import ABC, abstractmethod
from collections.abc import Iterable
from functools import cached_property

import openai
import psycopg
from ingest.constants import EMBEDDING_DIMENSIONS, EMBEDDING_MODEL_ID
from ingest.models import Chunk, Page, PageSource
from ingest.utils.chunking import chunk_markdown_lines
from ingest.utils.locking import acquire_ingest_lock
from ingest.utils.openai_client import make_openai_client
from psycopg.sql import SQL, Identifier

# One embeddings request takes at most 300,000 tokens and 2,048 inputs. A
# token is at least one byte, so the byte limit keeps a request under both.
EMBED_BATCH_BYTES = 200_000
EMBED_BATCH_INPUTS = 256

Embedding = list[float] | str | None


def embedding_batches(contents: list[str]) -> Iterable[list[str]]:
    """Split texts into the groups that one embeddings request can take."""
    batch: list[str] = []
    size = 0
    for content in contents:
        length = len(content.encode())
        if batch and (
            size + length > EMBED_BATCH_BYTES or len(batch) >= EMBED_BATCH_INPUTS
        ):
            yield batch
            batch, size = [], 0
        batch.append(content)
        size += length
    if batch:
        yield batch


class DocumentImporter(ABC):
    def __init__(self, version: str | int, pages_table: str, chunks_table: str):
        self.version = version
        self.pages_table = pages_table
        self.chunks_table = chunks_table

    @abstractmethod
    def get_pages(self) -> Iterable[PageSource]:
        """Yield PageSource objects, one per page to be imported."""
        ...

    # ------------------------------------------------------------------ #
    # Embedding                                                            #
    # ------------------------------------------------------------------ #

    @cached_property
    def _openai(self) -> openai.OpenAI:
        return make_openai_client()

    def embed(self, content: str) -> list[float] | None:
        client = self._openai
        try:
            return (
                client.embeddings.create(
                    model=EMBEDDING_MODEL_ID,
                    input=content,
                    dimensions=EMBEDDING_DIMENSIONS,
                )
                .data[0]
                .embedding
            )
        except Exception as e:
            print(f"  Warning: Failed to generate embedding: {e}")
            return None

    def embed_many(self, contents: list[str]) -> list[Embedding]:
        """Embed the chunks of a page, in as few requests as their size allows.

        A request that fails is tried again one text at a time, so one text
        the API refuses costs only its own embedding.
        """
        embeddings: list[Embedding] = []
        for batch in embedding_batches(contents):
            if len(batch) == 1:
                # Its retry would be the same request.
                embeddings.append(self.embed(batch[0]))
                continue
            # Outside the try, as in `embed`: a missing API key stops the run.
            client = self._openai
            try:
                response = client.embeddings.create(
                    model=EMBEDDING_MODEL_ID,
                    input=batch,
                    dimensions=EMBEDDING_DIMENSIONS,
                )
                by_index = {item.index: item.embedding for item in response.data}
                if len(response.data) != len(batch) or set(by_index) != set(
                    range(len(batch))
                ):
                    raise ValueError(
                        f"expected {len(batch)} embeddings, got {len(response.data)}"
                    )
                # Complete before it is added: a failure retries the whole batch.
                created = [by_index[i] for i in range(len(batch))]
                embeddings.extend(created)
            except Exception as e:
                print(f"  Warning: Failed to embed {len(batch)} chunks at once: {e}")
                embeddings.extend(self.embed(content) for content in batch)
        return embeddings

    # ------------------------------------------------------------------ #
    # Database helpers                                                     #
    # ------------------------------------------------------------------ #

    def insert_page(self, conn: psycopg.Connection, page: Page) -> None:
        print(f"inserting page {page.filename} {page.url}")
        result = conn.execute(
            f"""
            INSERT INTO docs.{self.pages_table}_tmp
            (version, url, domain, filename, content_length, chunks_count)
            VALUES (%s, %s, %s, %s, %s, %s)
            RETURNING id
            """,
            [page.version, page.url, page.domain, page.filename, 0, 0],
        )
        row = result.fetchone()
        assert row is not None
        page.id = row[0]

    def insert_chunk(
        self,
        conn: psycopg.Connection,
        page: Page,
        chunk: Chunk,
        embedding: Embedding,
    ) -> None:
        print(f"header: {chunk.header}")
        url = self.chunk_url(page, chunk)
        conn.execute(
            f"""
            INSERT INTO docs.{self.chunks_table}_tmp
            (page_id, chunk_index, sub_chunk_index, content, metadata, embedding)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            [
                page.id,
                chunk.idx,
                chunk.subindex,
                chunk.content,
                json.dumps(
                    {
                        "header": chunk.header,
                        "header_path": chunk.header_path,
                        "source_url": url,
                        "token_count": chunk.token_count,
                    }
                ),
                embedding,
            ],
        )

    def chunk_url(self, page: Page, chunk: Chunk) -> str:
        """Link to the section a chunk is in: the page, plus a heading anchor."""
        url = page.url
        if len(chunk.header_path) > 1:
            match = re.search(r"\((#\S+)\)", chunk.header_path[-1])
            if match:
                url += match.group(1).lower()
        return url

    def update_page_stats(self, conn: psycopg.Connection, page: Page) -> None:
        conn.execute(
            f"""
            UPDATE docs.{self.pages_table}_tmp p
            SET
                content_length = COALESCE(chunks_stats.total_length, 0),
                chunks_count = COALESCE(chunks_stats.chunks_count, 0)
            FROM (
                SELECT
                    page_id,
                    SUM(char_length(content)) AS total_length,
                    COUNT(*) AS chunks_count
                FROM docs.{self.chunks_table}_tmp
                WHERE page_id = %s
                GROUP BY page_id
            ) AS chunks_stats
            WHERE p.id = chunks_stats.page_id AND p.id = %s
            """,
            [page.id, page.id],
        )

    # ------------------------------------------------------------------ #
    # Table lifecycle                                                      #
    # ------------------------------------------------------------------ #

    def init_database(self, conn: psycopg.Connection) -> None:
        """Set up _tmp tables, copying across any rows for other versions."""
        # Hold the lock for the whole job. The _tmp tables have fixed names and
        # get a copy of every other version, so an overlapping job for another
        # version would discard the work of this one.
        acquire_ingest_lock(conn, self.pages_table)

        print("Initializing database tables...")

        # Capture existing index definitions so we can recreate them after swap.
        self._index_defs_to_create = [
            row[0]
            for row in conn.execute(
                """
                SELECT indexdef
                FROM pg_indexes
                WHERE schemaname = 'docs'
                AND tablename = %s
                ORDER BY indexname
                """,
                [self.chunks_table],
            ).fetchall()
        ]

        # The replayed definition of the primary key index is a plain CREATE
        # UNIQUE INDEX, so finalize_database adds the constraint back on it.
        # A table that an earlier swap left without a primary key still has
        # the unique index under the default name.
        pkey = conn.execute(
            "SELECT conname FROM pg_constraint "
            "WHERE conrelid = to_regclass(%s) AND contype = 'p'",
            [f"docs.{self.chunks_table}"],
        ).fetchone()
        self._chunks_pkey_name = pkey[0] if pkey else f"{self.chunks_table}_pkey"

        conn.execute(f"DROP TABLE IF EXISTS docs.{self.chunks_table}_tmp CASCADE")
        conn.execute(f"DROP TABLE IF EXISTS docs.{self.pages_table}_tmp CASCADE")

        conn.execute(
            f"CREATE TABLE docs.{self.pages_table}_tmp "
            f"(LIKE docs.{self.pages_table} INCLUDING ALL EXCLUDING CONSTRAINTS)"
        )
        conn.execute(
            f"INSERT INTO docs.{self.pages_table}_tmp "
            f"SELECT * FROM docs.{self.pages_table} WHERE version != %s",
            [self.version],
        )

        # Exclude indexes from chunks tmp — BM25 and similar indexes can error
        # during INSERT; we recreate them after the swap.
        conn.execute(
            f"CREATE TABLE docs.{self.chunks_table}_tmp "
            f"(LIKE docs.{self.chunks_table} INCLUDING ALL EXCLUDING CONSTRAINTS EXCLUDING INDEXES)"
        )
        conn.execute(
            f"INSERT INTO docs.{self.chunks_table}_tmp "
            f"SELECT c.* FROM docs.{self.chunks_table} c "
            f"INNER JOIN docs.{self.pages_table} p ON c.page_id = p.id "
            f"WHERE p.version != %s",
            [self.version],
        )

        conn.execute(
            f"ALTER TABLE docs.{self.chunks_table}_tmp "
            f"ADD FOREIGN KEY (page_id) REFERENCES docs.{self.pages_table}_tmp(id) ON DELETE CASCADE"
        )
        conn.commit()

        conn.execute(
            f"SELECT setval(pg_get_serial_sequence('docs.{self.chunks_table}_tmp', 'id'), "
            f"(SELECT MAX(id) FROM docs.{self.chunks_table}_tmp))"
        )
        conn.execute(
            f"SELECT setval(pg_get_serial_sequence('docs.{self.pages_table}_tmp', 'id'), "
            f"(SELECT MAX(id) FROM docs.{self.pages_table}_tmp))"
        )
        conn.commit()

    def finalize_database(self, conn: psycopg.Connection) -> None:
        """Swap _tmp tables into place and clean up _tmp_ from index/FK names."""
        print("Finalizing database...")

        with conn.cursor() as cur:
            cur.execute(f"DROP TABLE IF EXISTS docs.{self.chunks_table} CASCADE")
            cur.execute(f"DROP TABLE IF EXISTS docs.{self.pages_table} CASCADE")
            cur.execute(
                f"ALTER TABLE docs.{self.chunks_table}_tmp RENAME TO {self.chunks_table}"
            )
            cur.execute(
                f"ALTER TABLE docs.{self.pages_table}_tmp RENAME TO {self.pages_table}"
            )

            for index_def in self._index_defs_to_create:
                cur.execute(index_def)

            for table in [self.pages_table, self.chunks_table]:
                cur.execute(
                    """
                    SELECT indexname FROM pg_indexes
                    WHERE schemaname = 'docs' AND tablename = %s AND indexname LIKE %s
                    """,
                    [table, "%_tmp_%"],
                )
                for row in cur.fetchall():
                    old_name = row[0]
                    cur.execute(
                        SQL("ALTER INDEX docs.{old} RENAME TO {new}").format(
                            old=Identifier(old_name),
                            new=Identifier(old_name.replace("_tmp_", "_")),
                        )
                    )

            cur.execute(
                """
                SELECT conname FROM pg_constraint
                WHERE conrelid = to_regclass(%s) AND contype = 'f' AND conname LIKE %s
                """,
                [f"docs.{self.chunks_table}", "%_tmp_%"],
            )
            for row in cur.fetchall():
                old_name = row[0]
                cur.execute(
                    SQL(
                        "ALTER TABLE docs.{table} RENAME CONSTRAINT {old} TO {new}"
                    ).format(
                        table=Identifier(self.chunks_table),
                        old=Identifier(old_name),
                        new=Identifier(old_name.replace("_tmp_", "_")),
                    )
                )

            self._restore_chunks_primary_key(cur)

        conn.commit()
        print("Database finalized successfully.")

    def _restore_chunks_primary_key(self, cur: psycopg.Cursor) -> None:
        """Make the recreated unique index on the chunks table its primary key."""
        cur.execute(
            "SELECT 1 FROM pg_constraint "
            "WHERE conrelid = to_regclass(%s) AND contype = 'p'",
            [f"docs.{self.chunks_table}"],
        )
        if cur.fetchone() is not None:
            return
        cur.execute(
            """
            SELECT 1 FROM pg_index i
            JOIN pg_class c ON c.oid = i.indexrelid
            WHERE i.indrelid = to_regclass(%s) AND c.relname = %s AND i.indisunique
            """,
            [f"docs.{self.chunks_table}", self._chunks_pkey_name],
        )
        if cur.fetchone() is None:
            return
        cur.execute(
            SQL(
                "ALTER TABLE docs.{table} ADD CONSTRAINT {name} "
                "PRIMARY KEY USING INDEX {name}"
            ).format(
                table=Identifier(self.chunks_table),
                name=Identifier(self._chunks_pkey_name),
            )
        )

    # ------------------------------------------------------------------ #
    # Main loop                                                            #
    # ------------------------------------------------------------------ #

    def run(self, conn: psycopg.Connection) -> None:
        self.init_database(conn)

        page_count = 0
        for source in self.get_pages():
            chunks = chunk_markdown_lines(
                source.lines,
                initial_header=source.initial_header,
                initial_header_path=source.initial_header_path,
                refentry=source.refentry,
                header_transform=source.header_transform,
                with_headings=source.with_headings,
                heading_clean=source.heading_clean,
                fences=source.fences,
                heading_levels=source.heading_levels,
            )
            self.insert_page(conn, source.page)
            embeddings = self.embed_many([chunk.content for chunk in chunks])
            for chunk, embedding in zip(chunks, embeddings, strict=True):
                self.insert_chunk(conn, source.page, chunk, embedding)
            conn.commit()
            self.update_page_stats(conn, source.page)
            conn.commit()
            page_count += 1

        self.finalize_database(conn)
        print(f"Processed {page_count} pages.")
