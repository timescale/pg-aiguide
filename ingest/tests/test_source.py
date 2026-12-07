from pathlib import Path, PurePosixPath

from ingest.markdown_repo.importer import MarkdownRepoImporter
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
    [page] = read_pages(source, root)
    assert page.markdown == "Before.\n\nAfter."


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
