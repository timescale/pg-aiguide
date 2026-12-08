from pathlib import Path, PurePosixPath

import pytest
from ingest.markdown_repo.importer import MarkdownRepoImporter
from ingest.markdown_repo.mdx import ConversionError
from ingest.markdown_repo.source import RepoDocsSource, read_pages
from ingest.utils.chunking import chunk_markdown_lines


def test_pages_are_read_in_path_order_without_partials_drafts_or_excludes(
    source: RepoDocsSource, checkout: Path
):
    pages = list(read_pages(source, checkout))
    assert [(str(p.relative), p.url, p.title) for p in pages] == [
        ("(01-start)/01-install.mdx", "https://example.com/docs/install", "Install"),
        ("(01-start)/index.mdx", "https://example.com/docs", "Introduction"),
        (
            "02-guides/01-upgrade.mdx",
            "https://example.com/docs/guides/upgrade",
            "Upgrade",
        ),
    ]


def test_a_page_is_converted_with_its_partials(source: RepoDocsSource, checkout: Path):
    install = next(iter(read_pages(source, checkout)))
    assert (
        install.markdown
        == """Install on a Linux host.

Run the installer. See [Upgrade](https://example.com/docs/guides/upgrade#steps).

## Requirements (#requirements)

- A Linux host for Example DB.
- Docker.

## Steps (#steps)

**Step 1: Download**

Fetch the script:

```bash
curl -fsSL https://example.com/install/install.sh | sh
export FOO=<Value>
```

**Step 2: Run**

Use `<HOST>` and `Example DB` as written.

**Warning:** Do not run it twice.

## Steps (#steps-1)

**Debian**

Use `apt`.

**RHEL**

Use `dnf`."""
    )


def test_an_include_is_inlined(source: RepoDocsSource, checkout: Path):
    upgrade = list(read_pages(source, checkout))[2]
    assert upgrade.markdown == "Upgrade in place.\n\nBack up first."


def test_an_import_cannot_leave_the_checkout(source: RepoDocsSource, tmp_path: Path):
    (tmp_path / "secret.mdx").write_text("Outside.")
    root = tmp_path / "repo"
    (root / "site" / "content").mkdir(parents=True)
    (root / "site" / "content" / "a.mdx").write_text(
        "Before.\n\n<include>../../../secret.mdx</include>\n\nAfter."
    )
    with pytest.raises(
        ConversionError, match=r"a\.mdx: partial .* outside the checkout"
    ):
        list(read_pages(source, root))


def test_chunks_carry_their_headings_and_anchors(
    source: RepoDocsSource, checkout: Path
):
    importer = MarkdownRepoImporter(source, checkout)
    importer.pages = list(read_pages(source, checkout))
    install = next(iter(importer.get_pages()))
    chunks = chunk_markdown_lines(
        install.lines,
        initial_header=install.initial_header,
        initial_header_path=install.initial_header_path,
        with_headings=install.with_headings,
        heading_clean=install.heading_clean,
        fences=install.fences,
        heading_levels=install.heading_levels,
    )

    assert [c.header_path for c in chunks] == [
        ["Install"],
        ["Install", "Requirements (#requirements)"],
        ["Install", "Steps (#steps)"],
        ["Install", "Steps (#steps-1)"],
    ]
    assert chunks[0].content.startswith("# Install\n\nInstall on a Linux host.")
    assert chunks[1].content == (
        "# Install\n\n## Requirements\n\n- A Linux host for Example DB.\n- Docker."
    )
    assert [importer.chunk_url(install.page, c) for c in chunks] == [
        "https://example.com/docs/install",
        "https://example.com/docs/install#requirements",
        "https://example.com/docs/install#steps",
        "https://example.com/docs/install#steps-1",
    ]
    assert install.page.filename == str(PurePosixPath("(01-start)/01-install.mdx"))


def chunk_page(importer: MarkdownRepoImporter, index: int = 0):
    page = list(importer.get_pages())[index]
    return chunk_markdown_lines(
        page.lines,
        initial_header=page.initial_header,
        initial_header_path=page.initial_header_path,
        with_headings=page.with_headings,
        heading_clean=page.heading_clean,
        fences=page.fences,
        heading_levels=page.heading_levels,
    )


def test_repo_chunks_read_fences_the_way_the_converter_does(
    source: RepoDocsSource, tmp_path: Path
):
    content = tmp_path / "site" / "content"
    content.mkdir(parents=True)
    (content / "_api.mdx").write_text(
        "```bash\n"
        "# Extract service_id from the JSON response\n"
        'curl -X GET "${API_BASE_URL}/projects"\n'
        " ```\n"
    )
    (content / "api.mdx").write_text(
        "---\ntitle: API\n---\n\n"
        "## Call it\n\n<include>./_api.mdx</include>\n\nThat lists the services.\n\n"
        "````md\nA page can show code:\n\n```bash\n# Not a heading either\n```\n````\n\n"
        "## Security best practices\n\nKeep the keys secret, and rotate them often.\n"
    )
    importer = MarkdownRepoImporter(source, tmp_path)
    importer.pages = list(read_pages(source, tmp_path))
    chunks = chunk_page(importer)
    assert [c.header_path for c in chunks] == [
        ["API", "Call it (#call-it)"],
        ["API", "Security best practices (#security-best-practices)"],
    ]
    assert "# Extract service_id from the JSON response" in chunks[0].content
    assert "# Not a heading either" in chunks[0].content
    assert chunks[1].content.startswith("# API\n\n## Security best practices\n\n")


def test_a_draft_with_invalid_frontmatter_stops_the_run(
    source: RepoDocsSource, tmp_path: Path
):
    content = tmp_path / "site" / "content"
    content.mkdir(parents=True)
    (content / "a.mdx").write_text("---\ntitle: Fine\n---\n\nPublished.")
    (content / "b.mdx").write_text(
        "---\ntitle: Draft: not ready\ndraft: true\n---\n\nSecret plans."
    )
    with pytest.raises(ConversionError, match=r"b\.mdx: invalid frontmatter"):
        list(read_pages(source, tmp_path))


def test_a_missing_partial_stops_the_run(source: RepoDocsSource, tmp_path: Path):
    content = tmp_path / "site" / "content"
    content.mkdir(parents=True)
    (content / "a.mdx").write_text(
        'import Steps from "@partials/_steps.mdx";\n\nIntro.\n\n<Steps />\n'
    )
    with pytest.raises(
        ConversionError, match=r"a\.mdx: partial @partials/_steps\.mdx not found"
    ):
        list(read_pages(source, tmp_path))


def test_a_missing_partial_stops_the_importer_before_any_query(
    source: RepoDocsSource, tmp_path: Path
):
    content = tmp_path / "site" / "content"
    content.mkdir(parents=True)
    (content / "a.mdx").write_text("Intro.\n\n<include>./_gone.mdx</include>\n")
    calls: list[str] = []

    class Conn:
        def execute(self, sql: str, _params=None):
            calls.append(sql)

    with pytest.raises(ConversionError, match=r"_gone\.mdx not found"):
        MarkdownRepoImporter(source, tmp_path).run(Conn())  # type: ignore[arg-type]
    assert calls == []


def test_a_draft_after_a_byte_order_mark_is_skipped(
    source: RepoDocsSource, tmp_path: Path
):
    content = tmp_path / "site" / "content"
    content.mkdir(parents=True)
    (content / "a.mdx").write_text("---\ntitle: Fine\n---\n\nPublished.")
    (content / "b.mdx").write_text(
        "\ufeff---\ntitle: Secret\ndraft: true\n---\n\nSecret plans."
    )
    assert [p.title for p in read_pages(source, tmp_path)] == ["Fine"]


def test_a_draft_without_a_closing_frontmatter_line_stops_the_run(
    source: RepoDocsSource, tmp_path: Path
):
    content = tmp_path / "site" / "content"
    content.mkdir(parents=True)
    (content / "b.mdx").write_text("---\ntitle: Secret\ndraft: true\n\nSecret plans.")
    with pytest.raises(ConversionError, match=r"b\.mdx: .*no closing ---"):
        list(read_pages(source, tmp_path))


def test_a_draft_is_skipped_before_its_partials_are_read(
    source: RepoDocsSource, tmp_path: Path
):
    content = tmp_path / "site" / "content"
    content.mkdir(parents=True)
    (content / "a.mdx").write_text("---\ntitle: Fine\n---\n\nPublished.")
    (content / "b.mdx").write_text(
        "---\ntitle: Later\ndraft: true\n---\n\n<include>./_not_yet.mdx</include>\n"
    )
    assert [p.title for p in read_pages(source, tmp_path)] == ["Fine"]
    # The same page, once published, needs the partial.
    (content / "b.mdx").write_text(
        "---\ntitle: Later\n---\n\n<include>./_not_yet.mdx</include>\n"
    )
    with pytest.raises(ConversionError, match=r"_not_yet\.mdx not found"):
        list(read_pages(source, tmp_path))


def test_repo_headings_that_skip_a_level_are_siblings(
    source: RepoDocsSource, tmp_path: Path
):
    # The shape of the Enterprise changelog pages: H3 sections under the title.
    content = tmp_path / "site" / "content"
    content.mkdir(parents=True)
    body = "A change that is described in enough words to be kept as a chunk."
    (content / "2026.11.11-beta.mdx").write_text(
        "---\ntitle: 2026.11.11-beta\n---\n\n"
        + "".join(f"### {h}\n\n{body}\n\n" for h in ["New", "Changed", "Fixed"])
    )
    importer = MarkdownRepoImporter(source, tmp_path)
    importer.pages = list(read_pages(source, tmp_path))
    chunks = chunk_page(importer)
    assert [c.header_path for c in chunks] == [
        ["2026.11.11-beta", "New (#new)"],
        ["2026.11.11-beta", "Changed (#changed)"],
        ["2026.11.11-beta", "Fixed (#fixed)"],
    ]
    # The breadcrumb of a section is the page, not the section before it.
    assert chunks[2].content.startswith("# 2026.11.11-beta\n\n## Fixed\n\n")


def test_a_body_h1_links_to_its_anchor_and_the_intro_to_the_page(
    source: RepoDocsSource, tmp_path: Path
):
    # The shape of Tiger's build/cost-optimization/index.mdx.
    content = tmp_path / "site" / "content"
    content.mkdir(parents=True)
    body = "Text that is long enough to be kept as a chunk of its own."
    (content / "costs.mdx").write_text(
        f"---\ntitle: Cost optimization\n---\n\n{body}\n\n"
        f"# Lower your bill\n\n{body}\n\n## Storage\n\n{body}\n"
    )
    importer = MarkdownRepoImporter(source, tmp_path)
    importer.pages = list(read_pages(source, tmp_path))
    [page] = importer.get_pages()
    chunks = chunk_page(importer)
    assert [c.header_path for c in chunks] == [
        ["Cost optimization"],
        ["Lower your bill (#lower-your-bill)"],
        ["Lower your bill (#lower-your-bill)", "Storage (#storage)"],
    ]
    assert [importer.chunk_url(page.page, c) for c in chunks] == [
        "https://example.com/docs/costs",
        "https://example.com/docs/costs#lower-your-bill",
        "https://example.com/docs/costs#storage",
    ]


def test_a_page_title_that_looks_like_an_anchor_is_not_one(
    source: RepoDocsSource, tmp_path: Path
):
    content = tmp_path / "site" / "content"
    content.mkdir(parents=True)
    body = "Text that is long enough to be kept as a chunk of its own."
    (content / "c.mdx").write_text(f"---\ntitle: C (#1)\n---\n\n{body}\n")
    importer = MarkdownRepoImporter(source, tmp_path)
    importer.pages = list(read_pages(source, tmp_path))
    [page] = importer.get_pages()
    [chunk] = chunk_page(importer)
    assert importer.chunk_url(page.page, chunk) == "https://example.com/docs/c"


def test_a_page_passes_props_to_its_partials(source: RepoDocsSource, tmp_path: Path):
    content = tmp_path / "site" / "content"
    partials = tmp_path / "site" / "partials"
    content.mkdir(parents=True)
    partials.mkdir(parents=True)
    (partials / "_ip.mdx").write_text(
        "Allow your IPs instead of a "
        '<a href={props.vpcHref ?? "/security/vpc"}>VPC</a>.'
        "{props.fluid && <> Not on {{product}} Fluid.</>}\n"
    )
    for name, tag in (("a", "<Ip />"), ("b", '<Ip vpcHref="/security/link" fluid />')):
        (content / f"{name}.mdx").write_text(
            f'---\ntitle: {name}\n---\nimport Ip from "@partials/_ip.mdx";\n\n{tag}\n'
        )
    assert [p.markdown for p in read_pages(source, tmp_path)] == [
        'Allow your IPs instead of a <a href="/security/vpc">VPC</a>.',
        'Allow your IPs instead of a <a href="/security/link">VPC</a>. '
        "Not on Example DB Fluid.",
    ]


def test_an_expression_a_partial_cannot_read_stops_the_run(
    source: RepoDocsSource, tmp_path: Path
):
    content = tmp_path / "site" / "content"
    partials = tmp_path / "site" / "partials"
    content.mkdir(parents=True)
    partials.mkdir(parents=True)
    (partials / "_list.mdx").write_text("{props.items.map((i) => <li>{i}</li>)}\n")
    (content / "a.mdx").write_text(
        'import List from "@partials/_list.mdx";\n\n<List />\n'
    )
    with pytest.raises(
        ConversionError, match=r"a\.mdx: in partial .*_list\.mdx: cannot read"
    ):
        list(read_pages(source, tmp_path))
