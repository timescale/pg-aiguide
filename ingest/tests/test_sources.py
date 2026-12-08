from pathlib import Path, PurePosixPath

import pytest
from ingest.markdown_repo.importer import MarkdownRepoImporter
from ingest.markdown_repo.mdx import ConversionError, MdxOptions, convert
from ingest.markdown_repo.source import read_pages
from ingest.markdown_repo.sources import (
    SOURCES,
    TIGER,
    blume_variables,
    tiger_data_components,
    tiger_variables,
)
from ingest.utils.chunking import chunk_markdown_lines


def test_blume_variables_are_read_from_the_config(tmp_path: Path):
    config = tmp_path / "docs" / "live" / "blume.config.ts"
    config.parent.mkdir(parents=True)
    config.write_text(
        """const config = defineConfig({
  title: "Docs",
  // Values that many pages use. A page writes {{install-base}}.
  variables: {
    "install-base": "https://example.com/install",
    'other': 'x',
  },
  footer: { copyright: "c" },
});
"""
    )
    assert blume_variables(tmp_path) == {
        "{{install-base}}": "https://example.com/install",
        "{{other}}": "x",
    }


def test_a_config_without_variables_has_none(tmp_path: Path):
    config = tmp_path / "docs" / "live" / "blume.config.ts"
    config.parent.mkdir(parents=True)
    config.write_text("export default defineConfig({ title: 'Docs' });\n")
    assert blume_variables(tmp_path) == {}


def test_tiger_pages_use_the_constants_and_components_of_the_site(tmp_path: Path):
    constants = tmp_path / "src" / "constants.ts"
    constants.parent.mkdir()
    constants.write_text(
        "export const PG = 'PostgreSQL';\nexport const CLOUD = `Tiger Cloud`;\n"
    )
    page = tmp_path / "src" / "content" / "docs" / "a.mdx"
    text = """import * as C from "@constants";

<SinceRelease version="2.20.0" product="tsdb" />
<SinceRelease mode="deprecated" />
<CommunityBadge />

<Prerequisites context="procedure">
- A {C.CLOUD} service.
</Prerequisites>

<NumberedList>
<NumberedItem title={`Connect to ${C.PG}`}>
Use `{C.PG}` as written.
</NumberedItem>
</NumberedList>

<RelatedContentCard title="Hypertables" description="How they work" href="/learn/hypertables" />

<TestPlan>
1. run SQL: SELECT 1
</TestPlan>
"""
    options = MdxOptions(
        variables=tiger_variables(tmp_path),
        components=TIGER.components,
        link_base="https://www.tigerdata.com/docs",
    )
    assert convert(text, page, tmp_path, options).markdown == (
        "Since TimescaleDB 2.20.0.\nDeprecated.\nCommunity.\n\n"
        "**Prerequisites**\n\n- A Tiger Cloud service.\n\n"
        "**Step 1: Connect to PostgreSQL**\n\nUse `{C.PG}` as written.\n\n"
        "- [Hypertables](https://www.tigerdata.com/docs/learn/hypertables): How they work"
    )


def test_the_tiger_glossary_is_read_from_its_data_file(tmp_path: Path):
    data = tmp_path / "src" / "lib" / "glossary-data.ts"
    data.parent.mkdir(parents=True)
    data.write_text(
        """export const glossaryTerms: GlossaryTerm[] = [
  { term: "ACID", definition: "a set of \\"properties\\".", category: "PostgreSQL" },
  { term: "Chunk", definition: "a partition of a hypertable.", category: "TimescaleDB" },
];
"""
    )
    handler = tiger_data_components(tmp_path)["GlossaryContent"]
    assert handler({}, "") == (
        '## ACID\n\nPostgreSQL: a set of "properties".\n\n'
        "## Chunk\n\nTimescaleDB: a partition of a hypertable."
    )


def test_tiger_urls_are_lowercase():
    document = convert("Text.", Path("/r/a.mdx"), Path("/r"), MdxOptions())
    assert TIGER.url_of(
        PurePosixPath("deploy/tiger-cloud-AWS/Setup.mdx"), document
    ) == ("https://www.tigerdata.com/docs/deploy/tiger-cloud-aws/setup")


def test_each_source_has_its_own_tables():
    tables = [s.pages_table for s in SOURCES.values()]
    tables += [s.chunks_table for s in SOURCES.values()]
    assert len(tables) == len(set(tables))


GLOSSARY_DATA = """export interface GlossaryTerm {
  term: string;
  definition: string;
  category: string;
}

export const glossaryTerms: GlossaryTerm[] = [
  { term: "ACL (Access Control List)", definition: "a table that tells a computer operating system which access rights each user has to a particular system object.", category: "Security" },
  { term: "ACID", definition: "a set of properties (atomicity, consistency, isolation, durability) that guarantee database transactions are processed reliably.", category: "PostgreSQL" },
  { term: "Query planner/optimizer", definition: "the part of the database that picks the cheapest way to run a query, from the statistics it keeps about each table.", category: "PostgreSQL" },
];
"""


def tiger_checkout(root: Path, glossary_data: str = GLOSSARY_DATA) -> Path:
    """A checkout of the Tiger docs with the glossary page and its data file."""
    for name, text in {
        "src/constants.ts": 'export const PG = "PostgreSQL";\n',
        "src/lib/glossary-data.ts": glossary_data,
        "src/content/docs/learn/glossary.mdx": (
            '---\ntitle: "Glossary"\n---\n\n'
            'import { GlossaryContent } from "@components/Glossary";\n\n'
            "This glossary defines technical terms, concepts, and terminology used in "
            "Tiger Data documentation and the database industry.\n\n"
            "<GlossaryContent client:load />\n"
        ),
    }.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    return root


def test_the_glossary_page_has_every_term_in_order(tmp_path: Path):
    [page] = read_pages(TIGER, tiger_checkout(tmp_path))
    assert page.url == "https://www.tigerdata.com/docs/learn/glossary"
    lines = page.markdown.split("\n")
    assert lines[0].startswith("This glossary defines technical terms,")
    terms = [line.lstrip("#").strip() for line in lines if line.startswith("#")]
    assert terms == [
        "ACL (Access Control List) (#acl-access-control-list)",
        "ACID (#acid)",
        "Query planner/optimizer (#query-planneroptimizer)",
    ]
    assert "Security: a table that tells" in page.markdown


def test_glossary_terms_are_sections_next_to_each_other(tmp_path: Path):
    importer = MarkdownRepoImporter(TIGER, tiger_checkout(tmp_path))
    importer.pages = list(read_pages(TIGER, tmp_path))
    [page] = importer.get_pages()
    chunks = chunk_markdown_lines(
        page.lines,
        initial_header=page.initial_header,
        initial_header_path=page.initial_header_path,
        with_headings=page.with_headings,
        heading_clean=page.heading_clean,
        fences=page.fences,
    )
    assert [c.header_path for c in chunks] == [
        ["Glossary"],
        ["Glossary", "ACL (Access Control List) (#acl-access-control-list)"],
        ["Glossary", "ACID (#acid)"],
        ["Glossary", "Query planner/optimizer (#query-planneroptimizer)"],
    ]
    # The breadcrumb of a term is the page, not the term before it.
    assert chunks[2].content.startswith("# Glossary\n\n## ACID\n\nPostgreSQL: ")
    assert [importer.chunk_url(page.page, c) for c in chunks[1:]] == [
        "https://www.tigerdata.com/docs/learn/glossary#acl-access-control-list",
        "https://www.tigerdata.com/docs/learn/glossary#acid",
        "https://www.tigerdata.com/docs/learn/glossary#query-planneroptimizer",
    ]


def test_a_glossary_entry_can_end_with_a_comma(tmp_path: Path):
    tiger_checkout(
        tmp_path,
        """export const glossaryTerms: GlossaryTerm[] = [
  {
    term: "ACID",
    definition: "a set of properties.",
    category: "PostgreSQL",
  },
];
""",
    )
    handler = tiger_data_components(tmp_path)["GlossaryContent"]
    assert handler({}, "") == "## ACID\n\nPostgreSQL: a set of properties."


def glossary(entries: str) -> str:
    return f"export const glossaryTerms: GlossaryTerm[] = [\n{entries}\n];\n"


def test_glossary_entries_are_read_in_any_field_order_and_quoting(tmp_path: Path):
    tiger_checkout(
        tmp_path,
        glossary(
            """  { term: "ACID", definition: "a set of properties.", category: "PostgreSQL" },
  { category: "Storage", definition: "a column store.", term: "Hypercore" },
  { term: 'The "B" tree', definition: 'a tree.', category: 'PostgreSQL' },
  { "term": "Chunk", "definition": "a part.", "category": "TimescaleDB" },
  {
    // A comment before the term.
    term: `Delta`, /* and one after */ definition: "a change.", category: "x",
  },
  { term: "Don't", definition: "say \\"never\\".", category: "x" },"""
        ),
    )
    handler = tiger_data_components(tmp_path)["GlossaryContent"]
    assert handler({}, "") == (
        "## ACID\n\nPostgreSQL: a set of properties.\n\n"
        "## Hypercore\n\nStorage: a column store.\n\n"
        '## The "B" tree\n\nPostgreSQL: a tree.\n\n'
        "## Chunk\n\nTimescaleDB: a part.\n\n"
        "## Delta\n\nx: a change.\n\n"
        '## Don\'t\n\nx: say "never".'
    )


@pytest.mark.parametrize(
    ("data", "error"),
    [
        ("export const glossaryTerms: GlossaryTerm[] = [];\n", "has no entries"),
        ("export const other = [];\n", "no glossaryTerms array"),
        (
            glossary(
                '  { term: "A", definition: "a.", category: "x" },\n  { term: "B", definition: "b." },'
            ),
            r"entry 2 \(B\) has no category",
        ),
        (
            glossary('  { term: "A", definition: DEFINITION, category: "x" },'),
            r"entry 1 \(A\): definition is not a string",
        ),
        (
            glossary('  { term: `A ${x}`, definition: "a.", category: "x" },'),
            "entry 1: term is not a string",
        ),
        (glossary("  ...moreTerms,"), "entry 1 is not an object"),
        (glossary('  { term: "A", definition: "a.", category: "x" '), "ends early"),
    ],
)
def test_a_glossary_entry_that_is_not_read_stops_the_run(
    tmp_path: Path, data: str, error: str
):
    tiger_checkout(tmp_path, data)
    with pytest.raises(ValueError, match=rf"glossary-data\.ts: .*{error}"):
        list(read_pages(TIGER, tmp_path))


def test_hero_get_started_cards_become_links(tmp_path: Path):
    # The shape of the cards on src/content/docs/index.mdx.
    tiger_checkout(tmp_path)
    (tmp_path / "src/content/docs/index.mdx").write_text(
        """---
title: Home
---

import HeroGetStartedCard from "@components/HeroGetStartedCard.astro";

<div class="splash-hero-cards">
  <HeroGetStartedCard
    variant="cloud"
    title="Run on Tiger Cloud"
    description="Our fully managed service on AWS and Azure."
    ctaText="Start with Cloud"
    href="/get-started/quickstart/quickstart-5-minutes"
  />
  <HeroGetStartedCard
    variant="enterprise"
    title="Run TimescaleDB Enterprise"
    description="Deploy on infrastructure you control."
    ctaText="Start with Enterprise"
    href="https://enterprise.tigerdata.com/docs"
  />
</div>
"""
    )
    home = next(p for p in read_pages(TIGER, tmp_path) if p.title == "Home")
    assert home.markdown.split("\n")[1:3] == [
        "  - [Run on Tiger Cloud]"
        "(https://www.tigerdata.com/docs/get-started/quickstart/quickstart-5-minutes)"
        ": Our fully managed service on AWS and Azure.",
        "  - [Run TimescaleDB Enterprise](https://enterprise.tigerdata.com/docs)"
        ": Deploy on infrastructure you control.",
    ]


def test_a_related_content_card_without_a_link_or_description(tmp_path: Path):
    tiger_checkout(tmp_path)
    page = tmp_path / "src/content/docs/a.mdx"
    page.write_text('<RelatedContentCard title="Hypertables" />\n')
    options = TIGER.mdx_options(tmp_path)
    assert convert(page.read_text(), page, tmp_path, options).markdown == (
        "- Hypertables"
    )


START_CODING = """import * as C from "@constants";
import Show from "@components/Show.astro";

Node.js talks to {C.PG} through `pg`.

<Show when={props.cloud}>

If your connection string has `sslmode=require`, write `sslmode=verify-full`.

</Show>

## Connect

Run `connect.js`.
"""


def test_show_renders_its_children_only_when_the_page_passes_the_prop(
    tmp_path: Path,
):
    # The shape of the _start-coding-*.mdx partials of Tiger-Data-Docs#808.
    tiger_checkout(tmp_path)
    (tmp_path / "src/partials").mkdir()
    (tmp_path / "src/partials/_start-coding-node.mdx").write_text(START_CODING)
    quickstart = tmp_path / "src/content/docs/get-started"
    quickstart.mkdir(parents=True)
    head = 'import StartCodingNode from "@partials/_start-coding-node.mdx";\n\n'
    (quickstart / "connect-your-app.mdx").write_text(
        f"---\ntitle: Self-hosted\n---\n{head}<StartCodingNode />\n"
    )
    (quickstart / "connect-your-app-cloud.mdx").write_text(
        f"---\ntitle: Cloud\n---\n{head}<StartCodingNode cloud />\n"
    )
    pages = {p.title: p.markdown for p in read_pages(TIGER, tmp_path)}
    sslmode = (
        "If your connection string has `sslmode=require`, write `sslmode=verify-full`."
    )
    assert pages["Cloud"] == (
        f"Node.js talks to PostgreSQL through `pg`.\n\n{sslmode}\n\n"
        "## Connect (#connect)\n\nRun `connect.js`."
    )
    assert pages["Self-hosted"] == (
        "Node.js talks to PostgreSQL through `pg`.\n\n"
        "## Connect (#connect)\n\nRun `connect.js`."
    )


def show_markdown(root: Path, tag: str) -> str:
    tiger_checkout(root)
    page = root / "src/content/docs/a.mdx"
    page.write_text(f"Before.\n\n{tag}\n\nShown.\n\n</Show>\n\nAfter.")
    return convert(page.read_text(), page, root, TIGER.mdx_options(root)).markdown


@pytest.mark.parametrize(
    ("tag", "shown"),
    [
        ("<Show when>", True),
        ("<Show>", False),
        ("<Show when={true}>", True),
        ("<Show when={false}>", False),
        ("<Show when={null}>", False),
        ("<Show when={undefined}>", False),
        ("<Show when={0}>", False),
        ("<Show when={1}>", True),
        ('<Show when={""}>', False),
        ('<Show when={"no"}>', True),
        ('<Show when="yes">', True),
        ('<Show when="">', False),
    ],
)
def test_show_follows_javascript_truthiness(tmp_path: Path, tag: str, shown: bool):
    expected = "Before.\n\nShown.\n\nAfter." if shown else "Before.\n\nAfter."
    assert show_markdown(tmp_path, tag) == expected


@pytest.mark.parametrize(
    "tag",
    [
        "<Show when={isCloud}>",
        "<Show when={!true}>",
        "<Show when={C.PG}>",
        "<Show when={`x`}>",
        '<Show when="0">',
    ],
)
def test_show_with_a_condition_it_cannot_decide_stops_the_run(tmp_path: Path, tag: str):
    with pytest.raises(ConversionError, match="<Show when=.*cannot tell"):
        show_markdown(tmp_path, tag)


def test_a_number_prop_passed_to_show_stops_the_run(tmp_path: Path):
    # A number reaches the handler as text, and "0" and 0 differ in JavaScript.
    tiger_checkout(tmp_path)
    (tmp_path / "src/partials").mkdir()
    (tmp_path / "src/partials/_p.mdx").write_text("<Show when={props.n}>X</Show>")
    (tmp_path / "src/content/docs/a.mdx").write_text(
        'import P from "@partials/_p.mdx";\n\n<P n={0} />\n'
    )
    with pytest.raises(ConversionError, match="<Show when=.*cannot tell"):
        list(read_pages(TIGER, tmp_path))
