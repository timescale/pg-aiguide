import pytest
from ingest.utils.fences import ColumnZeroToggle, FenceTracker


def kinds(tracker: FenceTracker, text: str) -> list[str]:
    return [tracker.feed(line) for line in text.split("\n")]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # A closing fence can have another indent than the opening one.
        ("```bash\nx\n ```\n# t", ["open", "code", "close", "text"]),
        ("  ```\nx\n```\n# t", ["open", "code", "close", "text"]),
        # Tildes, and a longer fence, can hold a shorter one.
        ("~~~\n```\n# c\n~~~\n# t", ["open", "code", "code", "close", "text"]),
        ("````md\n```\n# c\n```\n````", ["open", "code", "code", "code", "close"]),
        # A close needs the opener's character, and only that.
        ("```\n```js\n~~~\n```", ["open", "code", "code", "close"]),
        # A longer closing fence closes.
        ("```\nx\n`````", ["open", "code", "close"]),
        # A backtick in the info string makes the line inline code, not a
        # fence. Tildes can have one.
        ("```foo```\n# t", ["text", "text"]),
        ("```js `x`\n# c\n```", ["text", "text", "open"]),
        ("~~~ `x`\n# c\n~~~", ["open", "code", "close"]),
    ],
)
def test_fence_tracker(text: str, expected: list[str]):
    assert kinds(FenceTracker(), text) == expected


def test_an_unclosed_fence_stays_open():
    tracker = FenceTracker()
    kinds(tracker, "```\n# x")
    assert tracker.in_code


def test_the_column_zero_toggle_keeps_the_older_rule():
    text = "```\n```sql\n  ```\n~~~\n# t"
    assert kinds(ColumnZeroToggle(), text) == ["open", "close", "text", "text", "text"]
