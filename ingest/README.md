# Ingest

## Setup

### Prerequisites

- [`uv`](https://docs.astral.sh/uv/)
- Docbook Toolsets for building PostgreSQL docs
  (see [this page](https://www.postgresql.org/docs/current/docguide-toolsets.html)
  for installing for specific platforms)

### Install Dependencies

```bash
uv sync
```

## Linting and formatting

Python code is formatted and linted with [`ruff`](https://docs.astral.sh/ruff/),
configured in `pyproject.toml`. The repo-root `./check` script runs both (and
auto-fixes what it can), so normally you just run:

```bash
./check
```

To run them directly:

```bash
uv run ruff format .            # format
uv run ruff format --check .    # verify formatting, as CI does
uv run ruff check .             # lint
uv run ruff check --fix .       # lint and apply safe fixes
```

CI enforces `ruff format --check`, `ruff check`, and `uv lock --check` in the
`Lint Python` job. `ruff` lives in the `dev` dependency group, so the ingest
workflows install with `uv sync --no-dev`.

After changing dependencies, commit the regenerated `uv.lock`, or `uv lock
--check` will fail in CI.

There is no type checker configured for this code.

## Tests

Unit tests live in `tests/` and run with [`pytest`](https://docs.pytest.org/).
They need no database and no API key. `./check` runs them, and so does the
`Lint Python` job.

```bash
uv run pytest
```

## Docs repos (`markdown_repo/`)

`markdown_repo/` ingests docs straight from a repo of Markdown or MDX files,
with no site build and no crawl. One pipeline serves every such repo:

| Module | What it does |
| --- | --- |
| `mdx.py` | Converts one page to plain markdown: removes frontmatter, imports and comments, inlines partials, replaces variables, and turns components into markdown. Code blocks are never changed. |
| `source.py` | `RepoDocsSource` describes a repo: its content directory, its site URL, how files map to routes, its variables and its components. `read_pages` reads every page of a checkout. |
| `importer.py` | `MarkdownRepoImporter` chunks the pages and writes them through `DocumentImporter`. |

To add a repo, describe it with a `RepoDocsSource` in `markdown_repo/sources.py`,
add it to `REPO_SOURCES` in `.github/scripts/plan_ingest.py`, and give the
server its tables and its source name (`src/util/docSources.ts`). A component that has no
handler keeps its children and loses its tags, so a new repo converts
reasonably before it has any handler of its own.

Each chunk starts with its parent headings, and the first chunk of a section
also has the section's own heading, so keyword search finds a section by its
title. The server strips these again when it rebuilds a page
(`src/util/docPages.ts`).

Two guards protect the stored docs:

- Every page converts before the first write. A page that fails stops the run
  with the stored docs untouched.
- A run stops when the checkout has less than half of the stored pages.
  `--allow-page-loss` turns this off.

A chunk whose text did not change keeps its stored embedding, so a run after a
small docs change calls the embedding API only for the chunks that changed.
Turn this off (`--no-reuse-embeddings`) after a change of the embedding model.

## Running the ingest in CI

The `Ingest Docs` workflow ingests every source, and runs weekly on a schedule.
To start it by hand, use the Actions tab or the CLI:

```bash
# Everything, dev and prod. Same as the weekly run.
gh workflow run ingest-docs.yaml

# One source, every version of it.
gh workflow run ingest-docs.yaml -f source=postgres

# Specific versions.
gh workflow run ingest-docs.yaml -f source=postgres -f versions=17,18
gh workflow run ingest-docs.yaml -f source=postgis -f versions=3.6

# One environment only.
gh workflow run ingest-docs.yaml -f source=tiger -f environment=dev

# The docs of one release of a docs repo.
gh workflow run ingest-docs.yaml -f source=tsdbe -f ref=refs/tags/v2026.12.0-beta
```

Ingests of one source overwrite each other's `_tmp` tables, so the workflow runs
them one at a time (`max-parallel: 1`). There is one `concurrency` group per
`source` input, and the ingest takes a database lock per source, so two runs
that share a source wait for each other. The dev and prod jobs run at the same
time, because they write different databases. `fail-fast: false` means one bad
version does not stop the rest.

### Docs repos

A docs repo source (`tiger`, `tsdbe`) is ingested from a checkout of its repo,
at the commit or tag in the `ref` input. The repo starts the workflow itself.

`tiger` follows the default branch of `timescale/Tiger-Data-Docs`, which is
what the docs site shows: the repo starts a run for each merge that changes
the docs, and the weekly run ingests the default branch as well.

`tsdbe` is ingested for each release: `timescale/enterprise` starts a run with
the release tag. Its default branch has the docs of unreleased features, and
this server is public, so a `tsdbe` run takes only a release tag
(`refs/tags/vX.Y.Z` with an optional suffix such as `-beta`; not a branch, a
commit or a `-alpha.N` test build), and neither the weekly run nor
`source=all` includes `tsdbe`.

`.github/scripts/plan_ingest.py` lists each docs repo: its repository, the
paths to check out, the secret that can read it, and, for a repo that is
ingested per release, the pattern of its release tags.

| Secret | Repo | Needs |
| --- | --- | --- |
| `TSDBE_DOCS_READ_TOKEN` | this one | Read access to the contents of `timescale/enterprise`, which is private. |
| `PG_AIGUIDE_DISPATCH_TOKEN` | `timescale/enterprise` and `timescale/Tiger-Data-Docs` | Write access to the actions of this repo, to start the workflow. |

`timescale/Tiger-Data-Docs` is public, so its checkout needs no secret.

This repo is public, so the logs of a run are public too. An ingest logs the
path, the URL and the headings of each page.

The version lists live in `.github/scripts/plan_ingest.py`. Keep them in step
with the `source` enum in `src/apis/searchDocs.ts`.

## Running the ingest locally

### PostgreSQL Documentation

```text
$ uv run python postgres_docs.py --help
usage: postgres_docs.py [-h] version

Ingest Postgres documentation into the database.

positional arguments:
  version     Postgres version to ingest

options:
  -h, --help  show this help message and exit
```

### Docs repos

```text
$ uv run python repo_docs.py --help
usage: repo_docs.py [-h] --checkout CHECKOUT [--dry-run DIR]
                    [--no-reuse-embeddings] [--allow-page-loss]
                    {tiger,tsdbe}

Ingest the docs of a Markdown or MDX repo into the database.

positional arguments:
  {tiger,tsdbe}         Docs repo to ingest

options:
  -h, --help            show this help message and exit
  --checkout CHECKOUT   Path of a checkout of the repo
  --dry-run DIR         Write the converted markdown to DIR. No database, no
                        embeddings.
  --no-reuse-embeddings
                        Embed every chunk again. Use after a change of the
                        embedding model.
  --allow-page-loss     Ingest even when the checkout has less than half of
                        the stored pages
```

Check a change of the converter or of a source with a dry run, which needs
only a checkout:

```bash
uv run python repo_docs.py tsdbe --checkout ~/src/enterprise --dry-run build/tsdbe
```

The sources are in `markdown_repo/sources.py`.

The Tiger Data docs (`tiger`) come from `timescale/Tiger-Data-Docs`. Two kinds
of page have content that is not in their MDX file:

- The REST API reference is generated from an OpenAPI file. This ingest does
  not have it.
- A page that renders a data file through a component. The glossary is read
  from its data file (`tiger_data_components`). The cards of the Integrate
  overview are not: each card links to a page that is ingested.

### Tiger Documentation crawl

`tiger_docs.py` crawls the docs website and writes the same tables as
`repo_docs.py tiger`. No workflow runs it. A crawl replaces everything the
repo ingest stored, and the next repo ingest replaces the crawl.

```text
uv run python tiger_docs.py --help
usage: tiger_docs.py [-h] [--domain DOMAIN] [-o OUTPUT_DIR] [-m MAX_PAGES] [--strip-images] [--no-strip-images] [--chunk] [--no-chunk] [--chunking {header,semantic}] [--storage-type {file,database}] [--database-uri DATABASE_URI]
                         [--skip-indexes] [--delay DELAY] [--concurrent CONCURRENT] [--log-level {DEBUG,INFO,WARNING,ERROR}] [--user-agent USER_AGENT]

Scrape websites using sitemaps and convert to chunked markdown for RAG applications

options:
  -h, --help            show this help message and exit
  --domain, -d DOMAIN   Domain to scrape (e.g., docs.tigerdata.com)
  -o, --output-dir OUTPUT_DIR
                        Output directory for scraped files (default: scraped_docs)
  -m, --max-pages MAX_PAGES
                        Maximum number of pages to scrape (default: unlimited)
  --strip-images        Strip data: images from content (default: True)
  --no-strip-images     Keep data: images in content
  --chunk               Enable content chunking (default: True)
  --no-chunk            Disable content chunking
  --chunking {header,semantic}
                        Chunking method: header (default) or semantic (requires OPENAI_API_KEY)
  --storage-type {file,database}
                        Storage type: database (default) or file
  --database-uri DATABASE_URI
                        PostgreSQL connection URI (default: uses DB_URL from environment)
  --skip-indexes        Skip creating database indexes after import (for development/testing)
  --delay DELAY         Download delay in seconds (default: 1.0)
  --concurrent CONCURRENT
                        Maximum concurrent requests (default: 4)
  --log-level {DEBUG,INFO,WARNING,ERROR}
                        Logging level (default: INFO)
  --user-agent USER_AGENT
                        User agent string

Examples:
  tiger_docs.py docs.tigerdata.com
  tiger_docs.py docs.tigerdata.com -o tiger_docs -m 50
  tiger_docs.py docs.tigerdata.com -o semantic_docs -m 5 --chunking semantic
  tiger_docs.py docs.tigerdata.com --no-chunk --no-strip-images -m 100
  tiger_docs.py docs.tigerdata.com --storage-type database --database-uri postgresql://user:pass@host:5432/dbname
  tiger_docs.py docs.tigerdata.com --storage-type database --chunking semantic -m 10
```
