from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from ingest.utils.fences import ColumnZeroToggle, FenceTracker


@dataclass
class Page:
    id: int
    version: int | str
    url: str
    domain: str
    filename: str
    title: str = ""


@dataclass
class Chunk:
    idx: int
    header: str
    header_path: list[str]
    content: str
    token_count: int = 0
    subindex: int = 0


@dataclass
class PageSource:
    page: Page
    lines: Iterable[str]
    initial_header: str = ""
    initial_header_path: list[str] = field(default_factory=list)
    refentry: bool = False
    header_transform: Callable[[str], str] | None = None
    with_headings: bool = False
    heading_clean: Callable[[str], str] | None = None
    fences: type[FenceTracker] = ColumnZeroToggle
    heading_levels: bool = False
