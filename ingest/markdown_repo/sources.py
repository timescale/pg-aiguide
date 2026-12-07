"""The docs repos that `repo_docs.py` can ingest.

The checkout of each repo (its repository, the paths to check out and the
token to read it with) is set in `.github/scripts/plan_ingest.py`.
"""

import re
from collections.abc import Mapping
from pathlib import Path

from ingest.markdown_repo.source import RepoDocsSource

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

SOURCES: dict[str, RepoDocsSource] = {source.name: source for source in [TSDBE]}
