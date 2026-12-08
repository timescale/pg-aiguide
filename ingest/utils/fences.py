"""Find fenced code blocks in markdown, one line at a time.

The MDX converter, the heading annotator and the chunker all need to know
which lines are code. They share this tracker, so they always agree.

- A fence opens with three or more backticks or tildes, at any indent. An
  indented fence is common in list items and in MDX components.
- A fence closes with a line of only the opener's character, at least as many
  as the opener has, at any indent. A "```" line therefore does not close a
  "~~~" or a "````" block, which can hold one.
- A backtick fence's info string has no backtick, so "```foo```" at the
  start of a line is inline code, not a fence (CommonMark).
- A fence left open runs to the end of the text.

The Postgres and PostGIS ingest keeps `ColumnZeroToggle`, the older rule.
Their markdown comes from HTML, and PostGIS puts a fence right after a list
marker ("13. ```"), which neither rule reads as a fence. The column-zero
toggle then stays in step, because the fences of that block are indented;
`FenceTracker` opens a block at the indented closing fence and keeps the
rest of the page as code.
"""

import re

_FENCE_OPEN = re.compile(r"^([ \t]*)(`{3,}|~{3,})")


class FenceTracker:
    """Feed the lines of a text in order; `feed` says what each one is."""

    def __init__(self) -> None:
        self.indent = ""
        self.marker = ""

    @property
    def in_code(self) -> bool:
        return bool(self.marker)

    def closes(self, line: str) -> bool:
        stripped = line.strip()
        return (
            bool(self.marker)
            and stripped.startswith(self.marker)
            and not stripped.strip(self.marker[0])
        )

    def feed(self, line: str) -> str:
        """Classify one line: "open", "close", "code" or "text".

        The fence lines themselves are "open" and "close"; the lines between
        them are "code".
        """
        if self.marker:
            if self.closes(line):
                self.indent, self.marker = "", ""
                return "close"
            return "code"
        opened = _FENCE_OPEN.match(line)
        # A backtick fence's info string has no backtick (CommonMark), so
        # "```foo```" at the start of a line is inline code.
        if opened and not (opened.group(2)[0] == "`" and "`" in line[opened.end() :]):
            self.indent, self.marker = opened.group(1), opened.group(2)
            return "open"
        return "text"


class ColumnZeroToggle(FenceTracker):
    """Any line that starts with ``` at column 0 opens or closes code."""

    def feed(self, line: str) -> str:
        if line.startswith("```"):
            self.marker = "" if self.marker else "```"
            return "open" if self.marker else "close"
        return "code" if self.marker else "text"
