"""The docs repos that `repo_docs.py` can ingest.

The checkout of each repo (its repository, the paths to check out and the
token to read it with) is set in `.github/scripts/plan_ingest.py`.
"""

import re
import textwrap
from collections.abc import Mapping
from pathlib import Path

from ingest.markdown_repo.mdx import (
    DEFAULT_COMPONENTS,
    Attrs,
    ComponentHandler,
    ConversionError,
)
from ingest.markdown_repo.source import RepoDocsSource
from ingest.markdown_repo.ts_constants import read_object_array, read_string_constants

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
_TIGER_GLOSSARY = "src/lib/glossary-data.ts"
_GLOSSARY_FIELDS = ("term", "definition", "category")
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


def tiger_data_components(checkout: Path) -> Mapping[str, ComponentHandler]:
    """Handlers for the components that render a data file of the repo.

    Each glossary term is an H2, so it is a section of its own next to the
    other terms, as on the site, where each term card has its own anchor.
    Raises ValueError when an entry of the data file is not read: one that is
    not an object, or has no string term, definition or category. A change of
    the file's format then stops the run instead of dropping terms.
    """
    path = checkout / _TIGER_GLOSSARY
    entries = read_object_array(path, "glossaryTerms")
    if not entries:
        raise ValueError(f"{path}: the glossaryTerms array has no entries")
    sections = []
    for number, entry in enumerate(entries, start=1):
        label = f"entry {number}"
        if isinstance(entry.get("term"), str):
            label += f" ({entry['term']})"
        for name in _GLOSSARY_FIELDS:
            if name not in entry:
                raise ValueError(f"{path}: glossary {label} has no {name}")
            if entry[name] is None:
                raise ValueError(f"{path}: glossary {label}: {name} is not a string")
        sections.append(
            f"## {entry['term']}\n\n{entry['category']}: {entry['definition']}"
        )
    glossary = "\n\n".join(sections)
    return {"GlossaryContent": lambda _attrs, _inner: glossary}


def _since_release(attrs: Attrs, _inner: str) -> str:
    label = _RELEASE_MODES.get(str(attrs.get("mode")), "Since")
    version = attrs.get("version")
    if not isinstance(version, str):
        return f"{label}."
    product = _RELEASE_PRODUCTS.get(str(attrs.get("product")), "")
    return f"{label} {product} {version}.".replace("  ", " ")


def _prerequisites(_attrs: Attrs, inner: str) -> str:
    return f"**Prerequisites**\n\n{textwrap.dedent(inner).strip()}"


def _described_card(attrs: Attrs, inner: str) -> str:
    """A card whose text is its `description` attribute: a titled link."""
    description = attrs.get("description")
    if not inner.strip() and isinstance(description, str):
        inner = description
    return DEFAULT_COMPONENTS["Card"](attrs, inner)


_JS_FALSY_LITERALS = {"false", "null", "undefined"}
_NUMBER = re.compile(r"-?\d+(?:\.\d+)?")


def _shown(when: str | bool) -> bool:
    """`Boolean(when)`, for the forms the converter passes a `when` in.

    True is a bare attribute or a prop that was passed, a missing attribute
    is undefined, and a braced literal keeps its braces ("{false}", "{0}").
    A braced string arrives decoded, so a number written as text ("0") could
    be the number 0, which is false, and cannot be told apart: it raises,
    like any expression, variable or template.
    """
    if isinstance(when, bool):
        return when
    braced = re.fullmatch(r"\{\s*(.*?)\s*\}", when, re.DOTALL)
    if braced:
        literal = braced.group(1)
        if literal in _JS_FALSY_LITERALS:
            return False
        if literal == "true":
            return True
        if _NUMBER.fullmatch(literal):
            return float(literal) != 0
    elif not _NUMBER.fullmatch(when.strip()) and "\ue000" not in when:
        return when != ""
    raise ConversionError(
        f"<Show when={when}>: cannot tell whether it shows its content"
    )


def _show(attrs: Attrs, inner: str) -> str:
    """The site's Show: its children when `when` is truthy, else nothing."""
    return (
        textwrap.dedent(inner).strip("\n") if _shown(attrs.get("when", False)) else ""
    )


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
    # The site serves /tiger-cloud-aws for the folder tiger-cloud-AWS.
    lowercase_routes=True,
    variables=tiger_variables,
    import_aliases={"@partials/": "src/partials/"},
    components={
        "SinceRelease": _since_release,
        "Prerequisites": _prerequisites,
        "RelatedContentCard": _described_card,
        # The three deployment choices on the landing page.
        "HeroGetStartedCard": _described_card,
        "CommunityBadge": lambda _attrs, _inner: "Community.",
        # Content for one product, which a partial shows when a prop is set.
        "Show": _show,
        # The script of the docs testing tool, which a reader never sees.
        "TestPlan": lambda _attrs, _inner: "",
    },
    components_from=tiger_data_components,
)

SOURCES: dict[str, RepoDocsSource] = {source.name: source for source in [TIGER, TSDBE]}
