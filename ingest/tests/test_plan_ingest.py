"""Tests for .github/scripts/plan_ingest.py, which plans the ingest workflow."""

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

SCRIPT = Path(__file__).resolve().parents[2] / ".github" / "scripts" / "plan_ingest.py"


def _load_plan_ingest():
    spec = importlib.util.spec_from_file_location("plan_ingest", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


plan_ingest = _load_plan_ingest()
TAG = "refs/tags/v2026.12.0-beta"


def labels(entries: list[dict]) -> list[str]:
    return [e["label"] for e in entries]


def test_all_leaves_out_tsdbe():
    entries = plan_ingest.plan("all", "")
    assert "tsdbe" not in [e["source"] for e in entries]
    assert labels(entries) == [
        "tiger",
        *(f"postgis {v}" for v in plan_ingest.POSTGIS_VERSIONS),
        *(f"postgres {v}" for v in plan_ingest.POSTGRES_VERSIONS),
    ]


def test_postgres_19_is_in_the_weekly_and_manual_plans():
    assert "postgres 19" in labels(plan_ingest.plan("all", ""))
    [entry] = plan_ingest.plan("postgres", "19")
    assert entry["command"] == "postgres_docs.py 19"


def test_tsdbe_without_a_ref_fails():
    with pytest.raises(ValueError, match="needs a ref: the release tag"):
        plan_ingest.plan("tsdbe", "")


def test_tsdbe_with_a_release_tag_checks_out_the_enterprise_docs():
    [entry] = plan_ingest.plan("tsdbe", "", TAG)
    assert entry["source"] == "tsdbe"
    assert entry["repository"] == "timescale/enterprise"
    assert entry["token_secret"] == "TSDBE_DOCS_READ_TOKEN"
    assert entry["sparse_checkout"].split("\n") == [
        "docs/live/content",
        "docs/live/blume.config.ts",
    ]
    assert entry["command"] == "repo_docs.py tsdbe --checkout ../source-docs"
    assert entry["ref"] == TAG


def test_a_ref_with_all_fails():
    with pytest.raises(ValueError, match="ref cannot be combined"):
        plan_ingest.plan("all", "", TAG)


@pytest.mark.parametrize("source", ["postgres", "postgis"])
def test_a_ref_with_a_source_that_is_not_a_docs_repo_fails(source: str):
    with pytest.raises(ValueError, match="does not take a ref"):
        plan_ingest.plan(source, "", TAG)


def test_versions_are_checked_and_kept_in_order():
    assert labels(plan_ingest.plan("postgres", "18, 16")) == [
        "postgres 16",
        "postgres 18",
    ]
    with pytest.raises(ValueError, match="unknown postgres version"):
        plan_ingest.plan("postgres", "9")
    with pytest.raises(ValueError, match="does not take versions"):
        plan_ingest.plan("tsdbe", "1", TAG)


def test_the_command_line_prints_the_matrix_or_an_error():
    ok = subprocess.run(
        [sys.executable, SCRIPT, "--source", "tsdbe", "--ref", TAG],
        capture_output=True,
        text=True,
    )
    assert ok.returncode == 0
    assert [e["source"] for e in json.loads(ok.stdout)] == ["tsdbe"]

    bad = subprocess.run(
        [sys.executable, SCRIPT, "--source", "tsdbe"], capture_output=True, text=True
    )
    assert bad.returncode == 1
    assert bad.stderr.startswith("Error: source 'tsdbe' needs a ref")


@pytest.mark.parametrize(
    "ref",
    [
        "main",
        "refs/heads/main",
        "refs/heads/v2026.12.0-beta",
        "v2026.12.x",
        "refs/tags/hub/v1.6.0",
        "refs/tags/v2026.12.0-alpha.3",
        "refs/tags/v2026.12.0-alpha",
        "refs/tags/v2026.12.0-beta;rm",
        "refs/tags/v2026.12.0-beta\nmain",
        "5ab959023b1c3e0f5d6e7a8b9c0d1e2f3a4b5c6d",
        "5ab9590",
    ],
)
def test_tsdbe_takes_only_a_release_tag(ref: str):
    with pytest.raises(ValueError, match="release tags only"):
        plan_ingest.plan("tsdbe", "", ref)


@pytest.mark.parametrize(
    "ref",
    [
        "refs/tags/v2026.12.0-beta",
        "refs/tags/v2026.11.16-beta",
        "refs/tags/v2027.1.0",
        "v2026.12.0-beta",
    ],
)
def test_tsdbe_checks_out_the_release_tag(ref: str):
    [entry] = plan_ingest.plan("tsdbe", "", ref)
    # A bare tag gets refs/tags/, so a branch of the same name is never read.
    assert entry["ref"] == "refs/tags/" + ref.removeprefix("refs/tags/")


def test_the_workflow_checks_out_the_planned_ref():
    workflow = yaml.safe_load(
        (SCRIPT.parents[1] / "workflows" / "ingest-docs.yaml").read_text()
    )
    steps = workflow["jobs"]["ingest-dev"]["steps"]
    [checkout] = [s for s in steps if s.get("if") == "matrix.repository"]
    # inputs.ref would skip the check in plan_ingest.py.
    assert checkout["with"]["ref"] == "${{ matrix.ref }}"
    assert workflow["jobs"]["ingest-prod"]["steps"] == steps


@pytest.mark.parametrize(
    ("args", "ref"),
    [
        (("tiger", ""), ""),
        (("tiger", "", "main"), "main"),
        (("tiger", "", "5ab9590"), "5ab9590"),
        (("all", ""), ""),
    ],
)
def test_tiger_is_a_docs_repo_at_any_ref(args: tuple[str, ...], ref: str):
    [entry] = [e for e in plan_ingest.plan(*args) if e["source"] == "tiger"]
    assert entry["repository"] == "timescale/Tiger-Data-Docs"
    assert entry["command"] == "repo_docs.py tiger --checkout ../source-docs"
    assert entry["token_secret"] == ""
    # "" checks out the default branch, which is the published docs.
    assert entry["ref"] == ref
