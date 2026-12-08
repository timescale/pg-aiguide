import argparse
from pathlib import Path

import psycopg
from ingest.markdown_repo.importer import MarkdownRepoImporter
from ingest.markdown_repo.source import read_pages
from ingest.markdown_repo.sources import SOURCES
from ingest.utils.db import build_database_uri


def write_markdown(source_name: str, checkout: Path, output: Path) -> None:
    """Write each converted page to a file, to review what an ingest stores."""
    count = 0
    for page in read_pages(SOURCES[source_name], checkout):
        target = output / page.relative.with_suffix(".md")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            f"<!-- {page.url} -->\n# {page.title}\n\n{page.markdown}\n", "utf-8"
        )
        count += 1
    print(f"Wrote {count} pages to {output}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Ingest the docs of a Markdown or MDX repo into the database."
    )
    parser.add_argument("source", choices=sorted(SOURCES), help="Docs repo to ingest")
    parser.add_argument(
        "--checkout",
        type=Path,
        required=True,
        help="Path of a checkout of the repo",
    )
    parser.add_argument(
        "--dry-run",
        type=Path,
        metavar="DIR",
        help="Write the converted markdown to DIR. No database, no embeddings.",
    )
    parser.add_argument(
        "--no-reuse-embeddings",
        action="store_true",
        help="Embed every chunk again. Use after a change of the embedding model.",
    )
    parser.add_argument(
        "--allow-page-loss",
        action="store_true",
        help="Ingest even when the checkout has less than half of the stored pages",
    )
    args = parser.parse_args()

    if args.dry_run:
        write_markdown(args.source, args.checkout, args.dry_run)
        raise SystemExit(0)

    db_uri = build_database_uri()
    if not db_uri:
        raise SystemExit(
            "Set DB_URL, or PGHOST, PGPORT, PGDATABASE, PGUSER, PGPASSWORD"
        )

    importer = MarkdownRepoImporter(
        SOURCES[args.source],
        args.checkout,
        reuse_embeddings=not args.no_reuse_embeddings,
        allow_page_loss=args.allow_page_loss,
    )
    with psycopg.connect(db_uri) as conn:
        importer.run(conn)
