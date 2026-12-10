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
import re
import sys

# Slowest source last, so a mistake in a fast source shows up early.
POSTGIS_VERSIONS = ["3.3", "3.4", "3.5", "3.6"]
POSTGRES_VERSIONS = ["14", "15", "16", "17", "18", "19"]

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
# repo. `release_tag` marks a repo whose default branch must not be ingested:
# a run names a release tag that matches the pattern, and "all" leaves the
# source out. Keep this in step with `ingest/markdown_repo/sources.py`.
REPO_SOURCES = {
    "tiger": {
        "repository": "timescale/Tiger-Data-Docs",
        "paths": [
            "src/content/docs",
            "src/partials",
            "src/constants.ts",
            "src/lib/glossary-data.ts",
        ],
    },
    "tsdbe": {
        "repository": "timescale/enterprise",
        "paths": ["docs/live/content", "docs/live/blume.config.ts"],
        "token_secret": "TSDBE_DOCS_READ_TOKEN",
        # The default branch has the docs of unreleased features, and this
        # server is public. The enterprise repo starts a run for each release
        # (.github/workflows/docs-ingest.yml) with ref "refs/tags/<tag>". A
        # release tag is v<year>.<month>.<patch> with a suffix such as -beta.
        # A test build, vX.Y.Z-alpha.N, is not a release.
        "release_tag": r"v\d+\.\d+\.\d+(?:-(?!alpha)[0-9A-Za-z]+)?",
    },
}

# Where the workflow checks a docs repo out, from the repo root.
REPO_CHECKOUT_DIR = "source-docs"


def build_entry(source: str, version: str, ref: str = "") -> dict:
    """Build one matrix entry for a source and version.

    The entry of a docs repo has the ref to check out; "" is the default branch.
    """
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
            "ref": ref,
        }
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


def release_tag(source: str) -> str:
    """The pattern of the release tags a run of the source must name, or ""."""
    return REPO_SOURCES.get(source, {}).get("release_tag", "")


def resolve_ref(source: str, ref: str) -> str:
    """Return the ref to check out for a source, and reject a ref it cannot take.

    A source with release tags takes only one of those, as "refs/tags/<tag>"
    or "<tag>", and gets "refs/tags/<tag>": a bare name could also be a branch.
    """
    if ref and source not in REPO_SOURCES:
        raise ValueError(f"source '{source}' does not take a ref")
    pattern = release_tag(source)
    if not pattern:
        return ref
    if not ref:
        raise ValueError(f"source '{source}' needs a ref: the release tag to ingest")
    tag = ref.removeprefix("refs/tags/")
    if not re.fullmatch(pattern, tag):
        raise ValueError(
            f"source '{source}' ingests release tags only, such as "
            f"refs/tags/v2026.12.0-beta, not '{ref}'"
        )
    return f"refs/tags/{tag}"


def plan(source: str, versions: str, ref: str = "") -> list[dict]:
    """Build the full matrix for the requested source, versions and ref."""
    requested = [v.strip() for v in versions.split(",") if v.strip()]

    if source == "all":
        if requested:
            raise ValueError("versions cannot be combined with source 'all'")
        if ref:
            raise ValueError("ref cannot be combined with source 'all'")
        sources = [s for s in SOURCE_ORDER if not release_tag(s)]
    elif source in VERSIONS_BY_SOURCE:
        ref = resolve_ref(source, ref)
        sources = [source]
    else:
        raise ValueError(f"unknown source: {source}")

    return [
        build_entry(s, version, ref)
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
