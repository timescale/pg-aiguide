"""Ingest the pages of a docs repo into its pages and chunks tables."""

import hashlib
import re
from collections.abc import Iterable
from pathlib import Path

import psycopg
from ingest.document_importer import DocumentImporter, Embedding
from ingest.markdown_repo.mdx import clean_heading
from ingest.markdown_repo.source import RepoDocsSource, RepoPage, read_pages
from ingest.models import Chunk, Page, PageSource
from ingest.utils.fences import FenceTracker
from ingest.utils.locking import acquire_ingest_lock

# A run that would drop more than this share of the stored pages stops, so a
# bad checkout or a moved content directory cannot empty the docs.
MAX_PAGE_LOSS = 0.5

# The anchor `annotate_headings` appends to a heading.
_ANCHOR = re.compile(r"\s\((#[^)\s]+)\)$")


def _content_key(content: str) -> str:
    return hashlib.sha256(content.encode()).hexdigest()


class MarkdownRepoImporter(DocumentImporter):
    """Imports one `RepoDocsSource` from a checkout of its repo.

    A chunk whose text did not change since the last ingest keeps its stored
    embedding, so a run after a small docs change embeds only what changed.
    """

    def __init__(
        self,
        source: RepoDocsSource,
        checkout: Path,
        *,
        reuse_embeddings: bool = True,
        allow_page_loss: bool = False,
    ):
        super().__init__(source.version, source.pages_table, source.chunks_table)
        self.source = source
        self.checkout = checkout
        self.reuse_embeddings = reuse_embeddings
        self.allow_page_loss = allow_page_loss
        self.pages: list[RepoPage] = []
        self.embeddings_reused = 0
        self.embeddings_created = 0
        self._stored_embeddings: dict[str, str] = {}

    def get_pages(self) -> Iterable[PageSource]:
        for page in self.pages:
            yield PageSource(
                page=Page(
                    id=0,
                    version=self.source.version,
                    url=page.url,
                    domain=self.source.domain,
                    filename=str(page.relative),
                    title=page.title,
                ),
                lines=page.markdown.split("\n"),
                initial_header=page.title,
                initial_header_path=[page.title],
                with_headings=True,
                heading_clean=clean_heading,
                fences=FenceTracker,
                heading_levels=True,
            )

    def chunk_url(self, page: Page, chunk: Chunk) -> str:
        """Link to the section a chunk is in: the page, plus a heading anchor.

        A heading of the page body ends with the anchor `annotate_headings`
        gave it, also an H1, whose path has one entry. The chunks before the
        first heading have the page title as their path, which has none.
        """
        if chunk.header_path and chunk.header_path != [page.title]:
            anchor = _ANCHOR.search(chunk.header_path[-1])
            if anchor:
                return page.url + anchor.group(1).lower()
        return page.url

    def embed_many(self, contents: list[str]) -> list[Embedding]:
        """Reuse the stored embedding of each unchanged text; embed the rest."""
        embeddings: list[Embedding] = [
            self._stored_embeddings.get(_content_key(content)) for content in contents
        ]
        missing = [i for i, embedding in enumerate(embeddings) if embedding is None]
        if missing:
            created = super().embed_many([contents[i] for i in missing])
            for i, embedding in zip(missing, created, strict=True):
                embeddings[i] = embedding
        self.embeddings_reused += len(contents) - len(missing)
        self.embeddings_created += len(missing)
        return embeddings

    def _check_page_loss(self, conn: psycopg.Connection) -> None:
        row = conn.execute(
            f"SELECT count(*) FROM docs.{self.pages_table} WHERE version = %s",
            [self.version],
        ).fetchone()
        stored = row[0] if row else 0
        if stored and len(self.pages) < stored * (1 - MAX_PAGE_LOSS):
            raise RuntimeError(
                f"{self.source.name}: the checkout has {len(self.pages)} pages, and "
                f"{stored} are stored. Refusing to drop more than "
                f"{MAX_PAGE_LOSS:.0%} of them. Pass --allow-page-loss if the docs "
                "really shrank."
            )

    def _load_stored_embeddings(self, conn: psycopg.Connection) -> None:
        # The vector comes back as text and goes back in as text, unchanged.
        rows = conn.execute(
            f"""
            SELECT c.content, c.embedding::text
            FROM docs.{self.chunks_table} c
            JOIN docs.{self.pages_table} p ON c.page_id = p.id
            WHERE p.version = %s AND c.embedding IS NOT NULL
            """,
            [self.version],
        )
        self._stored_embeddings = {
            _content_key(content): embedding for content, embedding in rows
        }
        print(f"Loaded {len(self._stored_embeddings)} stored embeddings to reuse.")

    def init_database(self, conn: psycopg.Connection) -> None:
        # Read the stored docs under the ingest lock, so a run that waited for
        # another one checks and reuses what that run wrote. The lock is a
        # session lock, and nothing releases it before the connection closes,
        # so it holds through the swap. `super().init_database` takes it again,
        # which Postgres counts but does not wait on.
        acquire_ingest_lock(conn, self.pages_table)
        if not self.allow_page_loss:
            self._check_page_loss(conn)
        if self.reuse_embeddings:
            self._load_stored_embeddings(conn)
        conn.commit()
        super().init_database(conn)

    def run(self, conn: psycopg.Connection) -> None:
        # Convert every page before the first write, so a page that fails to
        # convert stops the run with the stored docs untouched. Conversion
        # needs no lock.
        self.pages = list(read_pages(self.source, self.checkout))
        if not self.pages:
            raise RuntimeError(
                f"{self.source.name}: no pages under "
                f"{self.checkout / self.source.content_dir}"
            )
        print(f"Read {len(self.pages)} pages from {self.checkout}.")

        super().run(conn)
        print(
            f"Embeddings: {self.embeddings_created} created, "
            f"{self.embeddings_reused} reused."
        )
