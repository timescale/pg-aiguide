import pytest
from ingest.constants import MAX_CHUNK_TOKENS
from ingest.encoder import ENC
from ingest.utils.chunking import chunk_markdown_lines, heading_prefixes
from ingest.utils.fences import FenceTracker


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


SECTION_BODY = "Text that is long enough to be kept as a chunk of its own."


def test_a_hash_line_in_a_fence_is_code_and_the_next_heading_starts_a_section():
    chunks = chunk_markdown_lines(
        [
            "## Run",
            SECTION_BODY,
            "```bash",
            "# a comment, not a heading",
            "echo hi",
            "```",
            "## After",
            SECTION_BODY,
        ],
        initial_header="Page",
        initial_header_path=["Page"],
    )
    assert [c.header_path for c in chunks] == [["Page", "Run"], ["Page", "After"]]
    assert "# a comment, not a heading" in chunks[0].content


def test_fences_without_a_language_and_with_one_pair_up_in_order():
    chunks = chunk_markdown_lines(
        [
            "```",
            "# one",
            "```",
            SECTION_BODY,
            "```sql",
            "# two",
            "```",
            "# Next",
            SECTION_BODY,
        ],
        initial_header="Page",
        initial_header_path=["Page"],
    )
    assert [c.header_path for c in chunks] == [["Page"], ["Next"]]


def test_a_refentry_page_has_one_section():
    chunks = chunk_markdown_lines(
        ["# CREATE TABLE", SECTION_BODY, "## Description", SECTION_BODY],
        initial_header="Page",
        initial_header_path=["Page"],
        refentry=True,
    )
    assert [c.header_path for c in chunks] == [["CREATE TABLE"]]
    assert "## Description" in chunks[0].content


def headers(lines: list[str], **kwargs) -> list[list[str]]:
    chunks = chunk_markdown_lines(
        lines, initial_header="Page", initial_header_path=["Page"], **kwargs
    )
    return [c.header_path for c in chunks]


# The shape of src/partials/_devops-rest-api-get-started.mdx:54-58 in the
# Tiger docs: a fence at column 0 that closes one space in.
MIXED_INDENT_FENCE = [
    "## Call the API",
    SECTION_BODY,
    "```bash",
    'curl -X GET "${API_BASE_URL}/projects"',
    " ```",
    SECTION_BODY,
    "## Security best practices",
    SECTION_BODY,
]


def test_repo_fences_close_at_any_indent():
    assert headers(MIXED_INDENT_FENCE, fences=FenceTracker) == [
        ["Page", "Call the API"],
        ["Page", "Security best practices"],
    ]


@pytest.mark.parametrize("fence", ["~~~", "````"])
def test_repo_fences_know_tildes_and_longer_fences(fence: str):
    lines = [
        "## Example",
        SECTION_BODY,
        f"{fence}md",
        "```",
        "# Extract service_id from the JSON response",
        "```",
        fence,
        "## Next",
        SECTION_BODY,
    ]
    assert headers(lines, fences=FenceTracker) == [
        ["Page", "Example"],
        ["Page", "Next"],
    ]


def test_legacy_fences_keep_the_column_zero_toggle():
    # PostGIS markdown (postgis_installation.html) has a fence after a list
    # marker, then indented fences. The legacy rule keeps the headings.
    lines = [
        "## Load",
        "13. ```",
        "    psql -c 'SELECT 1'",
        "    ```",
        "14. Run the script.",
        "",
        "    ```",
        "    sh ma_load.sh",
        "    ```",
        "### Next",
        SECTION_BODY,
    ]
    assert headers(lines) == [["Page", "Load"], ["Page", "Load", "Next"]]


SKIPPED_LEVELS = [
    "### New",
    SECTION_BODY,
    "### Changed",
    SECTION_BODY,
    "#### Detail",
    SECTION_BODY,
    "## Upgrade notes",
    SECTION_BODY,
    "#### Deep",
    SECTION_BODY,
    "### Next to deep",
    SECTION_BODY,
]


def test_repo_headings_nest_by_their_level_not_their_count():
    # Under the H1 page title, H3 headings are siblings, though no H2 is
    # between them. The path stays compact: a heading's level in the stored
    # path is its position, which is how the server reads it.
    assert headers(SKIPPED_LEVELS, heading_levels=True) == [
        ["Page", "New"],
        ["Page", "Changed"],
        ["Page", "Changed", "Detail"],
        ["Page", "Upgrade notes"],
        ["Page", "Upgrade notes", "Deep"],
        ["Page", "Upgrade notes", "Next to deep"],
    ]


def test_an_h1_in_a_repo_page_replaces_the_title():
    assert headers(
        ["# Other", SECTION_BODY, "### Sub", SECTION_BODY], heading_levels=True
    ) == [
        ["Other"],
        ["Other", "Sub"],
    ]


def test_legacy_headings_keep_the_position_rule():
    assert headers(SKIPPED_LEVELS) == [
        ["Page", "New"],
        ["Page", "New", "Changed"],
        ["Page", "New", "Changed", "Detail"],
        ["Page", "Upgrade notes"],
        ["Page", "Upgrade notes", "Deep"],
        ["Page", "Upgrade notes", "Next to deep"],
    ]
