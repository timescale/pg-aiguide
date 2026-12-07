"""Describe a docs repo, and read its pages from a checkout."""

import fnmatch
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from urllib.parse import urlparse

from ingest.markdown_repo.mdx import (
    ComponentHandler,
    Document,
    MdxOptions,
    convert,
    route_of,
    split_frontmatter,
)


@dataclass(frozen=True)
class RepoDocsSource:
    """One repo of Markdown or MDX docs, and where its pages are stored.

    Attributes:
        name: The name used on the command line and in the ingest workflow.
        pages_table: The pages table in the `docs` schema.
        chunks_table: The chunks table in the `docs` schema.
        content_dir: The directory of the pages, from the repo root.
        base_url: The URL the content directory is served at.
        version: The value of the pages' `version` column.
        exclude: Glob patterns, from the content directory, of files to skip.
        strip_order_prefix: Routes drop a leading "01-" from each segment.
        drop_route_groups: Routes drop "(group)" directories.
        lowercase_routes: Routes are lowercase, whatever the case of the files.
        variables: Builds the variables to replace from the checkout.
        variables_in_code: Replace variables inside code as well.
        components: Component handlers, in addition to the default ones.
        components_from: Builds handlers that need files of the checkout, such
            as a component that renders a data file.
        import_aliases: Import prefixes that name a directory of the repo.
    """

    name: str
    pages_table: str
    chunks_table: str
    content_dir: str
    base_url: str
    version: str = "latest"
    exclude: tuple[str, ...] = ()
    strip_order_prefix: bool = False
    drop_route_groups: bool = False
    lowercase_routes: bool = False
    variables: Callable[[Path], Mapping[str, str]] | None = None
    variables_in_code: bool = False
    components: Mapping[str, ComponentHandler] = field(default_factory=dict)
    components_from: Callable[[Path], Mapping[str, ComponentHandler]] | None = None
    import_aliases: Mapping[str, str] = field(default_factory=dict)

    @property
    def domain(self) -> str:
        return urlparse(self.base_url).netloc

    def url_of(self, relative: PurePosixPath, document: Document) -> str:
        """The URL of a page. A `slug` in the frontmatter replaces the route."""
        slug = document.frontmatter.get("slug")
        route = (
            slug.strip("/")
            if isinstance(slug, str)
            else route_of(
                relative,
                strip_order_prefix=self.strip_order_prefix,
                drop_route_groups=self.drop_route_groups,
            )
        )
        if self.lowercase_routes:
            route = route.lower()
        base = self.base_url.rstrip("/")
        return f"{base}/{route}" if route else base

    def mdx_options(self, checkout: Path) -> MdxOptions:
        return MdxOptions(
            variables=self.variables(checkout) if self.variables else {},
            variables_in_code=self.variables_in_code,
            components={
                **self.components,
                **(self.components_from(checkout) if self.components_from else {}),
            },
            import_aliases=self.import_aliases,
            link_base=self.base_url.rstrip("/"),
        )


@dataclass
class RepoPage:
    """A page of a docs repo, converted to markdown."""

    relative: PurePosixPath
    url: str
    title: str
    markdown: str


def _is_page(relative: PurePosixPath, source: RepoDocsSource) -> bool:
    if relative.suffix not in (".md", ".mdx"):
        return False
    # A leading underscore marks a partial, which other pages include.
    if any(part.startswith("_") for part in relative.parts):
        return False
    return not any(fnmatch.fnmatch(str(relative), p) for p in source.exclude)


def read_pages(source: RepoDocsSource, checkout: Path) -> Iterator[RepoPage]:
    """Yield every page of the repo, in path order.

    Args:
        source: The repo's description.
        checkout: A checkout of the repo, which can be a sparse one.
    """
    content = checkout / source.content_dir
    if not content.is_dir():
        raise FileNotFoundError(f"{content} is not a directory")
    options = source.mdx_options(checkout)

    for path in sorted(content.rglob("*")):
        relative = PurePosixPath(path.relative_to(content).as_posix())
        if not path.is_file() or not _is_page(relative, source):
            continue
        # A draft is skipped before it is converted: it can use a partial
        # that is not written yet.
        text = path.read_text(encoding="utf-8")
        frontmatter, _ = split_frontmatter(text, path)
        if frontmatter.get("draft") is True:
            continue
        document = convert(text, path, checkout, options)

        title = document.title or relative.stem
        markdown = document.markdown
        if document.description:
            markdown = f"{document.description}\n\n{markdown}"
        if not markdown.strip():
            continue
        yield RepoPage(
            relative=relative,
            url=source.url_of(relative, document),
            title=title,
            markdown=markdown,
        )
