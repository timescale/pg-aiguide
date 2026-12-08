import math
import re
from collections.abc import Callable, Iterable

from ingest.constants import MAX_CHUNK_TOKENS, MIN_CHUNK_TOKENS
from ingest.encoder import ENC
from ingest.models import Chunk
from ingest.utils.fences import ColumnZeroToggle, FenceTracker


def heading_prefixes(
    header_path: list[str], clean: Callable[[str], str] | None = None
) -> tuple[str, str]:
    """Build the heading text that `with_headings` puts in front of a chunk.

    Returns the breadcrumb (every heading but the deepest, one per line, then
    a blank line) and the section's own heading line with its blank line. A
    heading's level is its position in the path, which is how the server
    reads `header_path` back (`headingsOf` and `breadcrumbOf` in
    `src/util/docPages.ts`).
    """
    lines = [
        f"{'#' * min(level, 6)} {clean(text) if clean else text}"
        for level, text in enumerate(header_path, start=1)
        if text.strip()
    ]
    if not lines:
        return "", ""
    breadcrumb = "\n".join(lines[:-1]) + "\n\n" if len(lines) > 1 else ""
    return breadcrumb, lines[-1] + "\n\n"


def create_chunks(
    idx: int,
    header: str,
    header_path: list[str],
    content: str,
    *,
    breadcrumb: str = "",
    heading: str = "",
) -> list[Chunk]:
    """Cut one section into chunks that fit the embedding model.

    Args:
        breadcrumb: Text put in front of every chunk of the section.
        heading: Text put in front of the first chunk only, after `breadcrumb`.
    """
    chunks = []
    tokens = ENC.encode(content)
    # Every chunk has the room the first one needs, so the cuts stay simple.
    prefix_tokens = len(ENC.encode(breadcrumb + heading))
    max_tokens = max(MAX_CHUNK_TOKENS - prefix_tokens, MIN_CHUNK_TOKENS)
    number_of_chunks = math.ceil(len(tokens) / max_tokens)

    for sub_idx in range(number_of_chunks):
        chunk_tokens = tokens[sub_idx * max_tokens : (sub_idx + 1) * max_tokens]

        # discard chunks that are too tiny to be useful
        if len(chunk_tokens) < MIN_CHUNK_TOKENS:
            continue

        prefix = breadcrumb + (heading if sub_idx == 0 else "")
        chunk_content = prefix + ENC.decode(chunk_tokens)
        chunks.append(
            Chunk(
                idx=idx,
                header=header,
                header_path=header_path,
                content=chunk_content,
                token_count=len(chunk_tokens)
                + (len(ENC.encode(prefix)) if prefix else 0),
                subindex=sub_idx,
            )
        )

    return chunks


_HEADER_PATTERN = re.compile(r"^(#{1,6}) (.+)$")
_MARKDOWN_LINK_PATTERN = re.compile(r"^\[.+\]\(.+\)$")


def chunk_markdown_lines(
    lines: Iterable[str],
    initial_header: str,
    initial_header_path: list[str],
    *,
    refentry: bool = False,
    header_transform: Callable[[str], str] | None = None,
    with_headings: bool = False,
    heading_clean: Callable[[str], str] | None = None,
    fences: type[FenceTracker] = ColumnZeroToggle,
    heading_levels: bool = False,
) -> list[Chunk]:
    """Split an iterable of markdown lines into chunks based on headers.

    Args:
        lines: Iterable of lines (e.g. str.split("\\n"), a file object, etc.)
        initial_header: Header label to use before the first header is encountered.
        initial_header_path: Header path to use before the first header is encountered.
        refentry: If True, only the first header starts a chunk; subsequent headers
            are treated as content (postgres refentry pages).
        header_transform: Optional function to clean up header text before storing
            it in header/header_path metadata.
        with_headings: If True, each chunk's content starts with its parent
            headings, and the first chunk of a section also has the section's
            own heading. Keyword search then finds a section by its title.
        heading_clean: Optional function applied to a heading before it goes
            into content with `with_headings`. Metadata keeps the heading as is.
        fences: How to find code blocks, whose lines are never headings. The
            repo docs pass `FenceTracker`, which the MDX converter uses too.
        heading_levels: If True, a heading's parents are the headings before
            it with a lower level, so H3 headings with no H2 between them are
            siblings. The path stays compact, one entry per parent, and the
            initial path counts as levels 1, 2, …. If False, a heading of
            level N keeps the first N-1 entries of the path, whatever their
            level (the Postgres and PostGIS docs).
    """
    chunks: list[Chunk] = []
    current_chunk_lines: list[str] = []
    current_header = initial_header
    header_path = list(initial_header_path)
    # The level of each entry of header_path, with heading_levels.
    levels = list(range(1, len(header_path) + 1))
    idx = 0
    code = fences()

    def flush() -> None:
        nonlocal idx
        content = "\n".join(current_chunk_lines).strip()
        non_empty_lines = [line for line in content.splitlines() if line.strip()]
        if content and not all(
            _MARKDOWN_LINK_PATTERN.match(line) for line in non_empty_lines
        ):
            breadcrumb, heading = (
                heading_prefixes(header_path, heading_clean)
                if with_headings
                else ("", "")
            )
            chunks.extend(
                create_chunks(
                    idx=idx,
                    header=current_header,
                    header_path=header_path.copy(),
                    content=content,
                    breadcrumb=breadcrumb,
                    heading=heading,
                )
            )
            idx += 1

    for line in lines:
        stripped = line.rstrip("\n")
        is_text = code.feed(stripped) == "text"
        match = _HEADER_PATTERN.match(stripped)

        if not is_text or match is None or (refentry and current_chunk_lines):
            current_chunk_lines.append(stripped)
            continue

        # It's a header — flush current chunk and start a new one
        flush()
        current_chunk_lines = []

        depth = len(match.group(1))
        header = match.group(2).strip()
        if header_transform:
            header = header_transform(header)

        if heading_levels:
            while levels and levels[-1] >= depth:
                levels.pop()
                header_path.pop()
            header_path = [*header_path, header]
            levels.append(depth)
        else:
            header_path = header_path[: depth - 1] + [header]
        current_header = header

    flush()
    return chunks
