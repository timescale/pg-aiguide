from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from ingest import document_importer
from ingest.constants import EMBEDDING_DIMENSIONS, EMBEDDING_MODEL_ID
from ingest.document_importer import (
    EMBED_BATCH_BYTES,
    EMBED_BATCH_INPUTS,
    DocumentImporter,
    embedding_batches,
)
from ingest.markdown_repo.importer import MarkdownRepoImporter, _content_key
from ingest.markdown_repo.source import RepoDocsSource
from ingest.models import Page, PageSource


class FakeResult:
    def __init__(self, rows: list[tuple[Any, ...]]):
        self.rows = rows

    def fetchone(self) -> tuple[Any, ...] | None:
        return self.rows[0] if self.rows else None

    def __iter__(self) -> Iterator[tuple[Any, ...]]:
        return iter(self.rows)


class FakeConn:
    """Answers the importer's queries, and records each call in order."""

    def __init__(self, stored_pages: int = 0, stored_chunks=()):
        self.stored_pages = stored_pages
        self.stored_chunks = list(stored_chunks)
        self.calls: list[str] = []

    def execute(self, sql: str, _params=None) -> FakeResult:
        if "pg_try_advisory_lock" in sql:
            self.calls.append("lock")
            return FakeResult([(True,)])
        if "count(*)" in sql:
            self.calls.append("count pages")
            return FakeResult([(self.stored_pages,)])
        if "embedding::text" in sql:
            self.calls.append("load embeddings")
            return FakeResult(self.stored_chunks)
        self.calls.append(sql.split()[0])
        return FakeResult([])

    def commit(self) -> None:
        self.calls.append("commit")


@pytest.fixture
def staged(monkeypatch: pytest.MonkeyPatch) -> list[FakeConn]:
    """Replace the shared run, which writes the tables, with a recorder."""
    runs: list[FakeConn] = []

    def init_database(_self, conn: FakeConn) -> None:
        conn.calls.append("stage")

    def run(self, conn: FakeConn) -> None:
        self.init_database(conn)
        conn.calls.append("insert and swap")
        runs.append(conn)

    monkeypatch.setattr(DocumentImporter, "init_database", init_database)
    monkeypatch.setattr(DocumentImporter, "run", run)
    return runs


def test_a_run_reads_the_stored_docs_under_the_ingest_lock(
    source: RepoDocsSource, checkout: Path, staged: list[FakeConn]
):
    conn = FakeConn(stored_pages=3, stored_chunks=[("text", "[1,2]")])
    importer = MarkdownRepoImporter(source, checkout)
    importer.run(conn)  # type: ignore[arg-type]
    assert len(importer.pages) == 3
    assert staged == [conn]
    assert conn.calls == [
        "lock",
        "count pages",
        "load embeddings",
        "commit",
        "stage",
        "insert and swap",
    ]
    assert importer._stored_embeddings == {_content_key("text"): "[1,2]"}


@pytest.mark.parametrize(("stored", "ok"), [(0, True), (6, True), (7, False)])
def test_a_run_stops_when_it_would_drop_more_than_half_of_the_pages(
    source: RepoDocsSource,
    checkout: Path,
    staged: list[FakeConn],
    stored: int,
    ok: bool,
):
    # The fixture checkout has 3 pages. 3 of 6 is a loss of half, which is
    # allowed; 3 of 7 is more.
    conn = FakeConn(stored_pages=stored)
    importer = MarkdownRepoImporter(source, checkout)
    if ok:
        importer.run(conn)  # type: ignore[arg-type]
        assert staged == [conn]
    else:
        with pytest.raises(RuntimeError, match="3 pages, and 7 are stored"):
            importer.run(conn)  # type: ignore[arg-type]
        assert staged == []


def test_allow_page_loss_skips_the_check(
    source: RepoDocsSource, checkout: Path, staged: list[FakeConn]
):
    conn = FakeConn(stored_pages=100)
    MarkdownRepoImporter(source, checkout, allow_page_loss=True).run(conn)  # type: ignore[arg-type]
    assert "count pages" not in conn.calls
    assert staged == [conn]


def test_no_reuse_skips_loading_the_stored_embeddings(
    source: RepoDocsSource, checkout: Path, staged: list[FakeConn]
):
    conn = FakeConn(stored_chunks=[("text", "[1,2]")])
    importer = MarkdownRepoImporter(source, checkout, reuse_embeddings=False)
    importer.run(conn)  # type: ignore[arg-type]
    assert "load embeddings" not in conn.calls
    assert importer._stored_embeddings == {}
    assert staged == [conn]


def test_a_checkout_without_pages_stops_before_any_query(
    source: RepoDocsSource, tmp_path: Path, staged: list[FakeConn]
):
    (tmp_path / "site" / "content").mkdir(parents=True)
    (tmp_path / "site" / "content" / "_partial.mdx").write_text("Not a page.")
    conn = FakeConn()
    with pytest.raises(RuntimeError, match="no pages under"):
        MarkdownRepoImporter(source, tmp_path).run(conn)  # type: ignore[arg-type]
    assert conn.calls == []
    assert staged == []


def test_embed_many_reuses_stored_embeddings_and_embeds_the_rest_at_once(
    source: RepoDocsSource, checkout: Path, monkeypatch: pytest.MonkeyPatch
):
    requests: list[list[str]] = []

    def embed_with_api(_self, contents: list[str]) -> list[list[float]]:
        requests.append(contents)
        return [[float(len(content))] for content in contents]

    monkeypatch.setattr(DocumentImporter, "embed_many", embed_with_api)
    importer = MarkdownRepoImporter(source, checkout)
    importer._load_stored_embeddings(
        FakeConn(stored_chunks=[("same", "[1,2]")])  # type: ignore[arg-type]
    )

    embeddings = importer.embed_many(["new", "same", "changed", "same"])
    assert embeddings == [[3.0], "[1,2]", [7.0], "[1,2]"]
    assert requests == [["new", "changed"]]
    assert (importer.embeddings_reused, importer.embeddings_created) == (2, 2)


def test_embed_many_of_stored_chunks_only_sends_no_request(
    source: RepoDocsSource, checkout: Path, monkeypatch: pytest.MonkeyPatch
):
    def embed_with_api(_self, contents: list[str]):
        raise AssertionError(f"sent a request for {contents}")

    monkeypatch.setattr(DocumentImporter, "embed_many", embed_with_api)
    importer = MarkdownRepoImporter(source, checkout)
    importer._load_stored_embeddings(
        FakeConn(stored_chunks=[("same", "[1,2]")])  # type: ignore[arg-type]
    )

    assert importer.embed_many(["same", "same"]) == ["[1,2]", "[1,2]"]
    assert (importer.embeddings_reused, importer.embeddings_created) == (2, 0)


class FakeEmbeddings:
    """Stands in for the embeddings API: records each request it gets."""

    def __init__(self, refuse: str | None = None, mangle=None):
        self.refuse = refuse
        # Changes the answer to a request of several texts.
        self.mangle = mangle
        self.requests: list[str | list[str]] = []

    def create(self, *, model: str, input: str | list[str], dimensions: int):
        assert (model, dimensions) == (EMBEDDING_MODEL_ID, EMBEDDING_DIMENSIONS)
        self.requests.append(input)
        texts = [input] if isinstance(input, str) else input
        if self.refuse in texts:
            raise ValueError("refused")
        # The API may answer in any order: `index` says which input it is.
        data = [
            SimpleNamespace(index=i, embedding=[float(len(text))])
            for i, text in enumerate(texts)
        ]
        if self.mangle and isinstance(input, list):
            data = self.mangle(data)
        return SimpleNamespace(data=list(reversed(data)))


class OnePageImporter(DocumentImporter):
    def get_pages(self):
        return []


def importer_with(api: FakeEmbeddings) -> DocumentImporter:
    importer = OnePageImporter("latest", "example_pages", "example_chunks")
    importer._openai = SimpleNamespace(embeddings=api)  # type: ignore[assignment]
    return importer


def test_embed_many_sends_the_chunks_of_a_page_in_one_request():
    api = FakeEmbeddings()
    assert importer_with(api).embed_many(["a", "bbb", "cc"]) == [[1.0], [3.0], [2.0]]
    assert api.requests == [["a", "bbb", "cc"]]


def test_embed_many_of_no_chunks_sends_no_request():
    api = FakeEmbeddings()
    assert importer_with(api).embed_many([]) == []
    assert api.requests == []


def test_a_refused_request_is_tried_again_one_text_at_a_time():
    api = FakeEmbeddings(refuse="bad")
    assert importer_with(api).embed_many(["a", "bad", "cc"]) == [[1.0], None, [2.0]]
    assert api.requests == [["a", "bad", "cc"], "a", "bad", "cc"]


@pytest.mark.parametrize(
    "mangle",
    [
        pytest.param(lambda data: data[:-1], id="a text missing"),
        pytest.param(lambda data: data + data[:1], id="a text twice"),
        pytest.param(
            lambda data: [SimpleNamespace(index=9, embedding=[9.0])] + data[1:],
            id="an unknown index",
        ),
    ],
)
def test_a_wrong_answer_is_tried_again_one_text_at_a_time(mangle):
    api = FakeEmbeddings(mangle=mangle)
    embeddings = importer_with(api).embed_many(["a", "bbb", "cc"])
    assert embeddings == [[1.0], [3.0], [2.0]]
    assert api.requests == [["a", "bbb", "cc"], "a", "bbb", "cc"]


def test_embed_many_joins_several_requests_in_input_order(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(document_importer, "EMBED_BATCH_INPUTS", 2)
    api = FakeEmbeddings(refuse="bad")
    embeddings = importer_with(api).embed_many(["a", "bb", "bad", "cccc", "ddddd"])
    assert embeddings == [[1.0], [2.0], None, [4.0], [5.0]]
    # The refused middle batch is tried one text at a time; the last batch of
    # one text is sent once.
    assert api.requests == [["a", "bb"], ["bad", "cccc"], "bad", "cccc", "ddddd"]


def test_a_refused_text_alone_is_not_sent_again():
    api = FakeEmbeddings(refuse="bad")
    assert importer_with(api).embed_many(["bad"]) == [None]
    assert api.requests == ["bad"]


@pytest.mark.parametrize("contents", [["a"], ["a", "bb"]])
def test_a_missing_api_key_stops_embed_many(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], contents
):
    def no_key():
        raise ValueError("OPENAI_API_KEY or OPENROUTER_API_KEY must be set")

    monkeypatch.setattr(document_importer, "make_openai_client", no_key)
    importer = OnePageImporter("latest", "example_pages", "example_chunks")
    with pytest.raises(ValueError, match="must be set"):
        importer.embed_many(contents)
    assert "Warning" not in capsys.readouterr().out


def test_embed_many_of_no_chunks_builds_no_client(monkeypatch: pytest.MonkeyPatch):
    def no_client():
        raise AssertionError("built a client")

    monkeypatch.setattr(document_importer, "make_openai_client", no_client)
    importer = OnePageImporter("latest", "example_pages", "example_chunks")
    assert importer.embed_many([]) == []


class TwoPageImporter(DocumentImporter):
    """Runs the real page loop, and records each chunk row instead of writing it."""

    def __init__(self):
        super().__init__("latest", "example_pages", "example_chunks")
        self.rows: list[tuple[str, str, Any]] = []

    def get_pages(self):
        # Bodies of different lengths, so each chunk gets a different vector.
        for name, lines in [
            ("one", ["# A", "a " * 20, "## B", "b " * 30, "## C", "c " * 40]),
            ("two", ["# D", "d " * 50]),
        ]:
            page = Page(id=0, version="latest", url=name, domain="d", filename=name)
            yield PageSource(page=page, lines=lines, with_headings=True)

    def init_database(self, _conn):
        pass

    def finalize_database(self, _conn):
        pass

    def insert_page(self, _conn, _page):
        pass

    def update_page_stats(self, _conn, _page):
        pass

    def insert_chunk(self, _conn, page, chunk, embedding):
        self.rows.append((page.filename, chunk.content, embedding))


def test_run_embeds_each_page_in_one_request_and_stores_each_vector_with_its_chunk(
    monkeypatch: pytest.MonkeyPatch,
):
    api = FakeEmbeddings()
    clients: list[SimpleNamespace] = []

    def make_client() -> SimpleNamespace:
        clients.append(SimpleNamespace(embeddings=api))
        return clients[-1]

    monkeypatch.setattr(document_importer, "make_openai_client", make_client)
    importer = TwoPageImporter()
    importer.run(FakeConn())  # type: ignore[arg-type]

    contents = [content for _, content, _ in importer.rows]
    assert len(contents) == 4
    assert len({len(content) for content in contents}) == 4  # vectors all differ
    assert importer.rows == [
        (page, content, [float(len(content))]) for page, content, _ in importer.rows
    ]
    assert [page for page, _, _ in importer.rows] == ["one"] * 3 + ["two"]
    assert api.requests == [contents[:3], contents[3]]
    assert len(clients) == 1


def test_embedding_batches_stay_under_the_limits_of_one_request():
    big = "x" * (EMBED_BATCH_BYTES // 2 + 1)
    assert list(embedding_batches([big, big, "small"])) == [[big], [big, "small"]]
    many = ["x"] * (EMBED_BATCH_INPUTS + 1)
    assert [len(batch) for batch in embedding_batches(many)] == [EMBED_BATCH_INPUTS, 1]
    # A text counts by its bytes, which no token count exceeds.
    wide = "é" * (EMBED_BATCH_BYTES // 2)
    assert list(embedding_batches([wide, "x"])) == [[wide], ["x"]]
