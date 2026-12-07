"""The docs repos that `repo_docs.py` can ingest.

The checkout of each repo (its repository, the paths to check out and the
token to read it with) is set in `.github/scripts/plan_ingest.py`.
"""

import re
import textwrap
from collections.abc import Mapping
from pathlib import Path

from ingest.markdown_repo.mdx import Attrs
from ingest.markdown_repo.source import RepoDocsSource
from ingest.markdown_repo.ts_constants import read_string_constants

_BLUME_CONFIG = "docs/live/blume.config.ts"
_BLUME_VARIABLES = re.compile(r"^\s*variables:\s*\{(.*?)\}", re.DOTALL | re.MULTILINE)
_BLUME_VARIABLE = re.compile(r"""["']([\w-]+)["']\s*:\s*["']([^"']*)["']""")


def blume_variables(checkout: Path) -> Mapping[str, str]:
    """Read the `variables` of the blume config. A page writes `{{name}}`."""
    block = _BLUME_VARIABLES.search((checkout / _BLUME_CONFIG).read_text("utf-8"))
    if block is None:
        return {}
    return {
        f"{{{{{name}}}}}": value
        for name, value in _BLUME_VARIABLE.findall(block.group(1))
    }


# TimescaleDB Enterprise: the customer docs of timescale/enterprise, a blume
# site. Folders that start with "v" hold the docs of older releases, and the
# kitchen sink is a test page for the site's components.
TSDBE = RepoDocsSource(
    name="tsdbe",
    pages_table="tsdbe_pages",
    chunks_table="tsdbe_chunks",
    content_dir="docs/live/content",
    base_url="https://enterprise.tigerdata.com/docs",
    exclude=("v[0-9]*/*", "99-kitchen-sink.mdx"),
    strip_order_prefix=True,
    drop_route_groups=True,
    variables=blume_variables,
    variables_in_code=True,
)

_TIGER_CONSTANTS = "src/constants.ts"
_RELEASE_MODES = {
    "early_access": "Early access",
    "tech_preview": "Tech preview",
    "sunset": "Sunsetted",
    "deprecated": "Deprecated",
}
_RELEASE_PRODUCTS = {
    "tsdb": "TimescaleDB",
    "toolkit": "TimescaleDB Toolkit",
    "pg_textsearch": "pg_textsearch",
}


def tiger_variables(checkout: Path) -> Mapping[str, str]:
    """Read the product names of `src/constants.ts`. A page writes `{C.NAME}`.

    `${C.NAME}` is how a template string in a component attribute writes it.
    """
    constants = read_string_constants(checkout / _TIGER_CONSTANTS)
    variables = {f"{{C.{name}}}": value for name, value in constants.items()}
    variables.update({f"${{C.{name}}}": value for name, value in constants.items()})
    return variables


def _since_release(attrs: Attrs, _inner: str) -> str:
    label = _RELEASE_MODES.get(str(attrs.get("mode")), "Since")
    version = attrs.get("version")
    if not isinstance(version, str):
        return f"{label}."
    product = _RELEASE_PRODUCTS.get(str(attrs.get("product")), "")
    return f"{label} {product} {version}.".replace("  ", " ")


def _prerequisites(_attrs: Attrs, inner: str) -> str:
    return f"**Prerequisites**\n\n{textwrap.dedent(inner).strip()}"


def _related_card(attrs: Attrs, _inner: str) -> str:
    link = f"[{attrs.get('title')}]({attrs.get('href')})"
    description = attrs.get("description")
    return f"- {link}: {description}" if isinstance(description, str) else f"- {link}"


# Tiger Data docs: timescale/Tiger-Data-Docs, an Astro Starlight site. The
# REST API reference is generated from an OpenAPI file, so it is not here.
TIGER = RepoDocsSource(
    name="tiger",
    pages_table="timescale_pages",
    chunks_table="timescale_chunks",
    content_dir="src/content/docs",
    base_url="https://www.tigerdata.com/docs",
    # A test page for the site's components.
    exclude=("kitchen-sink.mdx",),
    variables=tiger_variables,
    import_aliases={"@partials/": "src/partials/"},
    components={
        "SinceRelease": _since_release,
        "Prerequisites": _prerequisites,
        "RelatedContentCard": _related_card,
        # The script of the docs testing tool, which a reader never sees.
        "TestPlan": lambda _attrs, _inner: "",
    },
)

SOURCES: dict[str, RepoDocsSource] = {source.name: source for source in [TIGER, TSDBE]}
