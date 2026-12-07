from ingest.constants import MAX_CHUNK_TOKENS
from ingest.encoder import ENC
from ingest.utils.chunking import chunk_markdown_lines, heading_prefixes


def test_content_has_no_headings_by_default():
    chunks = chunk_markdown_lines(
        [
            "Intro text that is long enough to keep as a chunk of its own.",
            "## A",
            "x " * 20,
        ],
        initial_header="Page",
        initial_header_path=["Page"],
    )
    assert [c.header_path for c in chunks] == [["Page"], ["Page", "A"]]
    assert not chunks[1].content.startswith("#")


def test_heading_prefixes_use_the_position_in_the_path_as_the_level():
    assert heading_prefixes(["Page", "Deep one"]) == ("# Page\n\n", "## Deep one\n\n")
    assert heading_prefixes(["Page"]) == ("", "# Page\n\n")
    assert heading_prefixes([]) == ("", "")


def test_a_long_section_repeats_the_breadcrumb_but_not_its_own_heading():
    body = "word " * (MAX_CHUNK_TOKENS + 500)
    chunks = chunk_markdown_lines(
        ["## Section", body],
        initial_header="Page",
        initial_header_path=["Page"],
        with_headings=True,
    )
    assert [c.subindex for c in chunks] == [0, 1]
    assert chunks[0].content.startswith("# Page\n\n## Section\n\nword")
    # The cut is on a token boundary, and the token of a word has its space.
    assert chunks[1].content.startswith("# Page\n\n word")
    assert "## Section" not in chunks[1].content
    assert all(len(ENC.encode(c.content)) <= MAX_CHUNK_TOKENS for c in chunks)
    assert all(c.token_count == len(ENC.encode(c.content)) for c in chunks)
