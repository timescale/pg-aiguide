#!/usr/bin/env python3
"""Build the job matrix for the ingest workflow.

Prints a JSON list of matrix entries. Each entry runs one ingest command for
one source, and one version when the source has versions. An entry of a docs
repo also says what the workflow checks out for it.

Keep the version lists here in step with the `source` enum in
`src/apis/searchDocs.ts`.
"""

import argparse
import json
import sys

# Slowest source last, so a mistake in a fast source shows up early.
POSTGIS_VERSIONS = ["3.3", "3.4", "3.5", "3.6"]
POSTGRES_VERSIONS = ["14", "15", "16", "17", "18"]

SOURCE_ORDER = ["tiger", "tsdbe", "postgis", "postgres"]
VERSIONS_BY_SOURCE = {
    "tiger": [],
    "tsdbe": [],
    "postgis": POSTGIS_VERSIONS,
    "postgres": POSTGRES_VERSIONS,
}


# Sources that `ingest/repo_docs.py` reads from a checkout of a docs repo.
# `paths` is the sparse checkout: the content, and each file the source's
# variables come from. `token_secret` names the secret that can read a private
# repo. `needs_ref` marks a repo whose default branch must not be ingested: a
# run names the commit or tag, and "all" leaves the source out. Keep this in
# step with `ingest/markdown_repo/sources.py`.
REPO_SOURCES = {
    "tsdbe": {
        "repository": "timescale/enterprise",
        "paths": ["docs/live/content", "docs/live/blume.config.ts"],
        "token_secret": "TSDBE_DOCS_READ_TOKEN",
        # The default branch has the docs of unreleased features, and this
        # server is public. The enterprise repo starts a run for each release.
        "needs_ref": True,
    },
}

# Where the workflow checks a docs repo out, from the repo root.
REPO_CHECKOUT_DIR = "source-docs"


def build_entry(source: str, version: str) -> dict:
    """Build one matrix entry for a source and version."""
    if source in REPO_SOURCES:
        repo = REPO_SOURCES[source]
        return {
            "source": source,
            "label": source,
            # The command runs in ingest/.
            "command": f"repo_docs.py {source} --checkout ../{REPO_CHECKOUT_DIR}",
            "repository": repo["repository"],
            "sparse_checkout": "\n".join(repo["paths"]),
            "token_secret": repo.get("token_secret", ""),
        }
    if source == "tiger":
        return {"source": source, "label": "tiger", "command": "tiger_docs.py"}
    if source == "postgis":
        return {
            "source": source,
            "label": f"postgis {version}",
            "command": f"postgis_docs.py --version {version}",
        }
    return {
        "source": source,
        "label": f"postgres {version}",
        "command": f"postgres_docs.py {version}",
    }


def resolve_versions(source: str, requested: list[str]) -> list[str]:
    """Return the versions to ingest for one source, and reject unknown ones."""
    supported = VERSIONS_BY_SOURCE[source]
    if not supported:
        # The source has no versions. Asking for one is a mistake worth reporting.
        if requested:
            raise ValueError(f"source '{source}' does not take versions: {requested}")
        return [""]
    if not requested:
        return supported
    unknown = [v for v in requested if v not in supported]
    if unknown:
        raise ValueError(
            f"unknown {source} version(s): {', '.join(unknown)}. "
            f"Supported: {', '.join(supported)}"
        )
    # Keep the declared order, so runs are predictable.
    return [v for v in supported if v in requested]


def needs_ref(source: str) -> bool:
    """True when a run of the source must name the commit or tag to ingest."""
    return bool(REPO_SOURCES.get(source, {}).get("needs_ref"))


def plan(source: str, versions: str, ref: str = "") -> list[dict]:
    """Build the full matrix for the requested source, versions and ref."""
    requested = [v.strip() for v in versions.split(",") if v.strip()]

    if source == "all":
        if requested:
            raise ValueError("versions cannot be combined with source 'all'")
        if ref:
            raise ValueError("ref cannot be combined with source 'all'")
        sources = [s for s in SOURCE_ORDER if not needs_ref(s)]
    elif source in VERSIONS_BY_SOURCE:
        if ref and source not in REPO_SOURCES:
            raise ValueError(f"source '{source}' does not take a ref")
        if needs_ref(source) and not ref:
            raise ValueError(
                f"source '{source}' needs a ref: the commit or tag to ingest"
            )
        sources = [source]
    else:
        raise ValueError(f"unknown source: {source}")

    return [
        build_entry(s, version)
        for s in sources
        for version in resolve_versions(s, requested)
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", default="all")
    parser.add_argument("--versions", default="")
    parser.add_argument("--ref", default="")
    args = parser.parse_args()

    try:
        entries = plan(args.source, args.versions, args.ref.strip())
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1

    print(json.dumps(entries))
    return 0


if __name__ == "__main__":
    sys.exit(main())
