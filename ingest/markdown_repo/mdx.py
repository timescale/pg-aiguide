"""Convert a Markdown or MDX page into plain markdown for chunking.

Docs repos write MDX: markdown with ESM imports, JSX components, shared
partials and build-time variables. A site build resolves all of that. This
module does the same job without the site's toolchain, so one ingest pipeline
serves every docs repo whatever framework renders it.

The conversion keeps the text a reader sees and drops the rest:

- frontmatter is parsed and removed
- `import` / `export` statements and comments are removed
- partials are inlined (`<include>path</include>`, or an imported `.mdx` used
  as `<Name />`). The attributes of `<Name x="a" flag />` are the partial's
  props: `{props.x}`, `{props.x ?? "a"}`, `{props.x ? <>A</> : <>B</>}`,
  `{props.x && <Comp />}` and `!props.x` are evaluated, in text and in
  attribute values
- components become markdown through a handler per component name; a
  component without a handler keeps its children and loses its tags
- variables are replaced (`{C.PG}`, `{{install-base}}`, …), also in the
  attributes of a component
- an HTML heading (`<h2 id="x">`) becomes a markdown heading
- `:::note` directives become a bold label

Fenced code blocks and inline code are set aside first and put back last, so
nothing above changes code.

A page that would silently lose content raises `ConversionError`: its
frontmatter is not valid YAML, or a Markdown partial it uses is missing,
outside the repo, includes itself or nests too deep. So does a `{props…}`
expression outside the small set above, props inside any other expression,
and a prop passed as an expression whose value is needed but not known
(`x={compute()}`): props are never published as JavaScript.
"""

import json
import re
import textwrap
from collections.abc import Callable, Container, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

import yaml
from ingest.utils.fences import FenceTracker

# Attribute values are strings, or True for a bare attribute.
Attrs = dict[str, str | bool]
ComponentHandler = Callable[[Attrs, str], str]

_MAX_INCLUDE_DEPTH = 8

# Private-use characters, which no docs page contains, delimit placeholders.
_MASK_OPEN = ""
_MASK_CLOSE = ""
_STEP_MARK = ""
# An escaped `\$` in a template string, which is text, not interpolation.
_DOLLAR_MARK = ""

_FRONTMATTER_OPEN = re.compile(r"\A---[ \t\r]*(?:\n|\Z)")
_FRONTMATTER_CLOSE = re.compile(r"^---[ \t\r]*(?:\n|\Z)", re.MULTILINE)
_BYTE_ORDER_MARK = "\ufeff"
_ATTR_TEMPLATE = re.compile(r"=\s*\{\s*`((?:[^`\\]|\\.)*)`\s*\}")
_INLINE_CODE = re.compile(r"(`+)(?!`)(.+?)(?<!`)\1(?!`)")
_MASK = re.compile(rf"{_MASK_OPEN}(\d+){_MASK_CLOSE}")
_MASK_ON_OWN_LINE = re.compile(
    rf"^([ \t]*){_MASK_OPEN}(\d+){_MASK_CLOSE}[ \t]*$", re.MULTILINE
)

_MDX_COMMENT = re.compile(r"\{\s*/\*.*?\*/\s*\}", re.DOTALL)
_HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)

# `import X from "y"`, `import { a } from "y"` or `import "y"`. Prose that
# happens to start a line with the word "import" has no quoted module.
_IMPORT_ONE_LINE = re.compile(r"""^import\s+(?:.+?\s+from\s+)?["'][^"']+["'];?\s*$""")
_IMPORT_START = re.compile(r"^import\s+[\w{*]")
_IMPORT_END = re.compile(r"""from\s+["'][^"']+["'];?\s*$""")
_DEFAULT_IMPORT = re.compile(
    r"""^import\s+([A-Za-z_$][\w$]*)\s+from\s+["']([^"']+)["']"""
)
_EXPORT_START = re.compile(r"^export\s+(?:default|const|let|var|function|async)\b")

_INCLUDE = re.compile(r"<include>\s*([^<\s]+)\s*</include>")
_DIRECTIVE_OPEN = re.compile(
    r"^([ \t]*):::+\s*([A-Za-z]+)(?:\[([^\]]*)\]|[ \t]+(\S.*?))?[ \t]*$"
)
_DIRECTIVE_CLOSE = re.compile(r"^[ \t]*:::+[ \t]*$")

# A component name starts with an uppercase letter and has a lowercase one.
# All-caps names such as <HOST> are placeholders in prose, not components.
_TAG_START = re.compile(r"<(/?)([A-Z][A-Za-z0-9]*(?:\.[A-Za-z0-9]+)*)(?=[\s/>])")
_ATTR_NAME = re.compile(r"[A-Za-z_:][\w:.-]*")
_ATTR_EQUALS = re.compile(r"\s*=\s*")

_HEADING = re.compile(r"^(#{1,6}) (.+?)\s*$")
_HTML_HEADING = re.compile(
    r"^[ \t]*<h([1-6])(?:\s[^>]*)?>(.*?)</h\1>[ \t]*$", re.MULTILINE | re.DOTALL
)
_MARKDOWN_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_ROOT_LINK = re.compile(r"(\]\()(/(?!/)[^)\s]*)")
_BLANK_RUN = re.compile(r"\n{3,}")


@dataclass(frozen=True)
class MdxOptions:
    """How one docs repo writes its pages.

    Attributes:
        variables: Literal text to replace, such as "{C.PG}" or
            "{{install-base}}", and its replacement.
        variables_in_code: Replace variables inside code as well. True when
            the site's own preprocessor does so.
        components: Handlers by component name. They extend, and can replace,
            `DEFAULT_COMPONENTS`.
        import_aliases: Import prefixes that name a directory of the repo,
            such as {"@partials/": "src/partials/"}.
        link_base: Prepended to links that start with "/", which a site
            resolves against its own base.
    """

    variables: Mapping[str, str] = field(default_factory=dict)
    variables_in_code: bool = False
    components: Mapping[str, ComponentHandler] = field(default_factory=dict)
    import_aliases: Mapping[str, str] = field(default_factory=dict)
    link_base: str = ""


@dataclass
class Document:
    """A converted page: its frontmatter and its markdown lines."""

    frontmatter: dict
    markdown: str

    @property
    def title(self) -> str:
        return str(self.frontmatter.get("title") or "").strip()

    @property
    def description(self) -> str:
        return str(self.frontmatter.get("description") or "").strip()


# --------------------------------------------------------------------------- #
# Frontmatter                                                                   #
# --------------------------------------------------------------------------- #


class ConversionError(ValueError):
    """A page cannot be converted without losing what a reader sees."""


def split_frontmatter(text: str, path: Path | None = None) -> tuple[dict, str]:
    """Return the parsed YAML frontmatter and the text after it.

    A leading byte order mark is dropped. Frontmatter that is not closed, or
    is not a YAML mapping, raises `ConversionError`. Parsing around it would
    lose settings such as `draft: true`.

    Args:
        text: The file's content.
        path: The file, which an error names.
    """
    text = text.removeprefix(_BYTE_ORDER_MARK)
    opened = _FRONTMATTER_OPEN.match(text)
    if not opened:
        return {}, text
    name = path or "page"
    closed = _FRONTMATTER_CLOSE.search(text, opened.end())
    if not closed:
        raise ConversionError(f"{name}: frontmatter has no closing --- line")
    try:
        data = yaml.safe_load(text[opened.end() : closed.start()])
    except yaml.YAMLError as e:
        raise ConversionError(f"{name}: invalid frontmatter: {e}") from e
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise ConversionError(f"{name}: frontmatter is not a mapping of keys")
    return data, text[closed.end() :]


# --------------------------------------------------------------------------- #
# Code masking                                                                  #
# --------------------------------------------------------------------------- #


_COMMENT_OPEN = re.compile(r"\{\s*/\*|<!--")
_COMMENT_CLOSE = {"{": re.compile(r"\*/\s*\}"), "<": re.compile(r"-->")}


def _comment_after(line: str, comment: str) -> str:
    """The comment that is still open after `line`: "{" (MDX), "<" (HTML) or ""."""
    pos = 0
    while True:
        if comment:
            closed = _COMMENT_CLOSE[comment].search(line, pos)
            if closed is None:
                return comment
            comment, pos = "", closed.end()
        opened = _COMMENT_OPEN.search(line, pos)
        if opened is None:
            return ""
        comment, pos = opened.group(0)[0], opened.end()


class _CodeMask:
    """Swaps code for placeholders, so text rules never see code."""

    def __init__(self) -> None:
        # Each item is the held text, and whether it is code.
        self._stored: list[tuple[str, bool]] = []

    def _hold(self, text: str, is_code: bool = True) -> str:
        self._stored.append((text, is_code))
        return f"{_MASK_OPEN}{len(self._stored) - 1}{_MASK_CLOSE}"

    def _hold_template(self, match: re.Match[str]) -> str:
        # title={`a \`b\` ${c}`} is text with backticks in it, not code. It
        # is held so its backticks do not pair up with others on the line.
        text = match.group(1).replace("\\$", _DOLLAR_MARK)
        text = re.sub(r"\\(.)", r"\1", text)
        return f"={{{self._hold(text, is_code=False)}}}"

    def mask(self, text: str) -> str:
        out: list[str] = []
        block: list[str] = []
        fences = FenceTracker()
        indent = ""

        def strip_indent(line: str) -> str:
            return line[len(indent) :] if line.startswith(indent) else line.lstrip()

        # The closing delimiter of the comment a line ends in, or "".
        comment = ""
        for line in text.split("\n"):
            # Inside a comment a fence opens nothing: the comment, fence and
            # all, is removed later.
            kind = "text" if comment else fences.feed(line)
            if kind == "open":
                indent = fences.indent
                block = [strip_indent(line)]
            elif kind == "code":
                block.append(strip_indent(line))
            elif kind == "close":
                # The bare fence, so the block closes at the indent it opened
                # at, whatever the indent of the closing line.
                block.append(line.strip())
                out.append(indent + self._hold("\n".join(block)))
            else:
                line = _ATTR_TEMPLATE.sub(self._hold_template, line)
                line = _INLINE_CODE.sub(lambda m: self._hold(m.group(0)), line)
                # After inline code is held, so a marker in it is text.
                comment = _comment_after(line, comment)
                out.append(line)
        if fences.in_code:
            # An unclosed fence runs to the end of the text. It gets its
            # closing line, so a partial that ends inside a fence does not
            # turn the rest of the page into code once it is inlined.
            while len(block) > 1 and not block[-1].strip():
                block.pop()
            block.append(fences.marker)
            out.append(indent + self._hold("\n".join(block)))
        return "\n".join(out)

    def starts_with_block(self, text: str) -> bool:
        """True when `text` starts with a held code block on its own line."""
        first = text.split("\n", 1)[0]
        held = _MASK.fullmatch(first.strip())
        return bool(held) and "\n" in self._stored[int(held.group(1))][0]

    def ends_with_block(self, text: str) -> bool:
        """True when `text` ends with a held code block on its own line."""
        last = text.rsplit("\n", 1)[-1]
        held = _MASK.fullmatch(last.strip())
        return bool(held) and "\n" in self._stored[int(held.group(1))][0]

    def held_text(self, text: str) -> Iterator[str]:
        """The held text, not code, that placeholders in `text` stand for."""
        for match in _MASK.finditer(text):
            held, is_code = self._stored[int(match.group(1))]
            if not is_code:
                yield held

    def unmask(
        self,
        text: str,
        code_transform: Callable[[str], str],
        text_transform: Callable[[str], str],
    ) -> str:
        """Put held text back. A block takes the indent its placeholder has."""

        def restore(index: str) -> str:
            held, is_code = self._stored[int(index)]
            return code_transform(held) if is_code else text_transform(held)

        text = _MASK_ON_OWN_LINE.sub(
            lambda m: textwrap.indent(restore(m.group(2)), m.group(1)), text
        )
        return _MASK.sub(lambda m: restore(m.group(1)), text)


# --------------------------------------------------------------------------- #
# Imports, exports and partials                                                 #
# --------------------------------------------------------------------------- #


def _scan_code(line: str, depth: int, state: str) -> tuple[int, str, str]:
    """Read one line of JavaScript, from the state the line before left.

    Args:
        depth: Open brackets before the line.
        state: "`" inside a template string, "/*" inside a block comment, or "".

    Returns the depth and state after the line, and its code without the
    comments. Brackets in strings and comments do not count. A ' or " that
    does not close on its line is text, such as the apostrophe in JSX text.
    """
    code: list[str] = []
    i = 0
    while i < len(line):
        if state == "/*":
            end = line.find("*/", i)
            if end < 0:
                break
            state, i = "", end + 2
            code.append(" ")
            continue
        char = line[i]
        if state == "`":
            code.append(line[i : i + 2] if char == "\\" else char)
            if char == "`":
                state = ""
            i += 2 if char == "\\" else 1
            continue
        if line.startswith("//", i):
            break
        if line.startswith("/*", i):
            state, i = "/*", i + 2
            continue
        if char == "`":
            state = "`"
        elif char in "\"'":
            close = _STRING_END[char].match(line, i + 1)
            if close:
                code.append(line[i : close.end()])
                i = close.end()
                continue
        elif char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        code.append(char)
        i += 1
    return depth, state, "".join(code)


_STRING_END = {q: re.compile(rf"(?:[^{q}\\]|\\.)*{q}") for q in "\"'"}

# A statement goes on to the next line when its code ends with one of these,
# or when the next line starts with an operator. A ":::" directive, a list
# item or a table row after an export is text.
_CONTINUED = ("=", "=>", ",", "+", "-", "?", ":", "&&", "||", "(", "[", "{")
_CONTINUES = re.compile(r"^[ \t]*(?:\?|:(?!:)|\.[A-Za-z_$]|&&|\|\|)")


def _export_end(lines: list[str], start: int) -> int:
    """The index of the last line of the export that starts at `start`."""
    depth, state = 0, ""
    # The last code of the statement, so a line of comment does not decide
    # whether it goes on.
    tail = ""
    for i in range(start, len(lines)):
        line = lines[i]
        if not line.strip() and depth <= 0 and not state:
            return i
        depth, state, code = _scan_code(line, depth, state)
        tail = code.strip() or tail
        if depth > 0 or state:
            # Inside brackets, a string or a comment.
            continue
        if tail.endswith(";"):
            return i
        following = lines[i + 1] if i + 1 < len(lines) else ""
        if not tail.endswith(_CONTINUED) and not _CONTINUES.match(following):
            return i
    # The brackets never balance: end at the next blank line.
    return next(
        (i for i in range(start, len(lines)) if not lines[i].strip()), len(lines) - 1
    )


def _import_end(lines: list[str], start: int) -> int | None:
    """The last line of a named import spread over lines, if it has one.

    The import ends with its `from "module"`. A blank line first means the
    lines are prose that starts with "import {".
    """
    for i in range(start + 1, len(lines)):
        if _IMPORT_END.search(lines[i]):
            return i
        if not lines[i].strip():
            return None
    return None


def _strip_esm(text: str) -> tuple[str, dict[str, str]]:
    """Remove import and export statements.

    Returns the text and the default imports found, as {name: module}.
    """
    imports: dict[str, str] = {}
    out: list[str] = []
    lines = text.split("\n")
    i = 0
    while i < len(lines):
        line = lines[i]
        if _IMPORT_ONE_LINE.match(line):
            default = _DEFAULT_IMPORT.match(line)
            if default:
                imports[default.group(1)] = default.group(2)
            i += 1
            continue
        if _IMPORT_START.match(line) and "{" in line and "}" not in line:
            end = _import_end(lines, i)
            if end is not None:
                i = end + 1
                continue
        elif _EXPORT_START.match(line):
            i = _export_end(lines, i) + 1
            continue
        out.append(line)
        i += 1
    return "\n".join(out), imports


def _resolve_module(
    module: str, page: Path, root: Path, options: MdxOptions
) -> Path | None:
    """Return the Markdown file an import or include names.

    Returns None for a module that is not Markdown, such as a component.
    Raises `ConversionError` for a Markdown module that is not a file inside
    the repo: the page would lose its content.
    """
    if not module.endswith((".md", ".mdx")):
        return None
    target = None
    for prefix, directory in options.import_aliases.items():
        if module.startswith(prefix):
            target = root / directory / module[len(prefix) :]
            break
    if target is None:
        target = root / module[1:] if module.startswith("/") else page.parent / module
    target = target.resolve()
    if not target.is_relative_to(root.resolve()):
        raise ConversionError(f"partial {module} is outside the checkout")
    if not target.is_file():
        raise ConversionError(f"partial {module} not found at {target}")
    return target


# --------------------------------------------------------------------------- #
# Partial props                                                                 #
# --------------------------------------------------------------------------- #

# The value of a prop: a string, a boolean, a number, or None when the page
# does not pass it (JavaScript's undefined).
PropValue = str | bool | int | float | None


@dataclass(frozen=True)
class _Markup:
    """A JSX element or fragment in an expression, as its source text."""

    source: str


@dataclass(frozen=True)
class _Opaque:
    """A prop passed as an expression this does not evaluate, such as {img}.

    It can be forwarded to another tag. Its value is only known when it is a
    configured variable such as {C.PG}; otherwise rendering or testing it
    raises.
    """

    source: str
    known: str | None


Value = PropValue | _Markup | _Opaque


class _Unreadable(Exception):
    """An expression outside the small set `_PropsExpression` reads."""


# An expression that starts with `props`, `!props` or `(props`.
_PROPS_START = re.compile(r"\{(?=[\s(!]*props\b)")
_MENTIONS_PROPS = re.compile(r"\bprops\b")
_TEMPLATE_PROPS = re.compile(r"\$\{[^}]*\bprops\b")
_TAG_OR_BRACE = re.compile(r"[{<]")
_ANY_TAG = re.compile(r"<([A-Za-z][\w.:-]*)(?=[\s/>])")
_JS_ATOM = re.compile(
    r"""props\.(?P<prop>[A-Za-z_$][\w$]*)
    |"(?P<double>(?:[^"\\\n]|\\.)*)"
    |'(?P<single>(?:[^'\\\n]|\\.)*)'
    |(?P<number>-?\d+(?:\.\d+)?)\b
    |(?P<word>true|false|null|undefined)\b""",
    re.VERBOSE,
)
_JS_WORDS: dict[str, PropValue] = {
    "true": True,
    "false": False,
    "null": None,
    "undefined": None,
}
_JS_ESCAPE = re.compile(
    r"\\(u\{[0-9A-Fa-f]+\}|u[0-9A-Fa-f]{4}|x[0-9A-Fa-f]{2}|.)", re.DOTALL
)
_JS_ESCAPES = {
    **{c: c for c in "\\'\"`/"},
    "n": "\n",
    "t": "\t",
    "r": "\r",
    "b": "\b",
    "f": "\f",
    "v": "\v",
    "0": "\0",
}
# A string literal, without reading its escapes.
_JS_STRING = re.compile(r"""\"(?:[^"\\\n]|\\.)*\"|'(?:[^'\\\n]|\\.)*'""")
_JSX_OPEN = re.compile(r"<([A-Za-z][\w.:-]*)?")
_JSX_CLOSE = re.compile(r"</\s*([A-Za-z][\w.:-]*)?\s*>")


def _js_string(body: str) -> str:
    """Decode the escapes of a JavaScript string literal's body."""

    def one(match: re.Match[str]) -> str:
        escape = match.group(1)
        if escape[0] in "ux" and len(escape) > 1:
            code = int(escape.strip("ux{}"), 16)
            if code <= 0x10FFFF:
                return chr(code)
        elif escape in _JS_ESCAPES:
            return _JS_ESCAPES[escape]
        raise _Unreadable(f"cannot read the string escape \\{escape}")

    decoded = _JS_ESCAPE.sub(one, body)
    try:
        # A pair of \u escapes can be one character's UTF-16 surrogates.
        return decoded.encode("utf-16", "surrogatepass").decode("utf-16")
    except UnicodeError as e:
        raise _Unreadable("a \\u escape is half of a character") from e


def _atom_value(atom: re.Match[str], props: Mapping[str, Value]) -> Value:
    """The value of a `_JS_ATOM` match."""
    if atom.group("prop"):
        return props.get(atom.group("prop"))
    if atom.group("number"):
        number = atom.group("number")
        return float(number) if "." in number else int(number)
    if atom.group("word"):
        return _JS_WORDS[atom.group("word")]
    string = atom.group("double")
    return _js_string(atom.group("single") if string is None else string)


def _js_literal(source: str) -> tuple[bool, Value]:
    """Whether `source` is one string, number or keyword literal, and its value."""
    atom = _JS_ATOM.fullmatch(source)
    if atom is None or atom.group("prop"):
        return False, None
    return True, _atom_value(atom, {})


def _truthy(value: Value) -> bool:
    """JavaScript truthiness."""
    if isinstance(value, _Markup):
        return True
    if isinstance(value, _Opaque):
        if value.known is None:
            raise _Unreadable(f"the value of {value.source} is not known")
        return value.known != ""
    return value not in (None, False, 0, "")


def _number(value: int | float) -> str:
    return str(int(value)) if float(value).is_integer() else str(value)


def _matching_brace(text: str, pos: int) -> int | None:
    """The index after the `}` that closes the `{` at `text[pos]`, if any.

    Braces in JavaScript strings do not count.
    """
    depth = 0
    string = ""
    escaped = False
    for i in range(pos, len(text)):
        char = text[i]
        if string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == string:
                string = ""
        elif char in "\"'`":
            string = char
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return i + 1
    return None


def _brace_end(text: str, pos: int) -> int:
    """The index after the `}` that closes the expression at `text[pos]`.

    A props expression is read with `_PropsExpression`, so the JSX text of
    its branches may hold apostrophes.
    """
    if _PROPS_START.match(text, pos):
        # Read only to find its end. Its value is read once it is kept.
        expression = _PropsExpression(text, pos + 1, {})
        expression.read()
        return expression.pos
    end = _matching_brace(text, pos)
    if end is None:
        raise _Unreadable("a { is not closed")
    return end


def _jsx_end(text: str, pos: int) -> int:
    """The index after the JSX element or fragment that starts at `text[pos]`.

    Its text is not read as JavaScript, so an apostrophe in it is text.
    """
    opened = _JSX_OPEN.match(text, pos)
    if opened is None:
        raise _Unreadable("a < does not start an element")
    name = opened.group(1) or ""
    if name:
        tag = _read_attrs(text, pos, opened.end(), name, closing=False)
        if tag is None:
            raise _Unreadable(f"cannot read the tag <{name}>")
        if tag.kind == "self":
            return tag.end
        i = tag.end
    elif text.startswith(">", opened.end()):
        i = opened.end() + 1
    else:
        raise _Unreadable("a < does not start an element")
    while i < len(text):
        if text.startswith("</", i):
            closed = _JSX_CLOSE.match(text, i)
            if closed is None or (closed.group(1) or "") != name:
                raise _Unreadable(f"<{name}> is not closed by its own tag")
            return closed.end()
        char = text[i]
        if char == "<":
            i = _jsx_end(text, i)
        elif char == "{":
            i = _brace_end(text, i)
        else:
            i += 1
    raise _Unreadable(f"<{name}> is not closed")


class _PropsExpression:
    """Reads the few expression forms docs pages write with props.

    The grammar is `props.name`, string, number and `true`/`false`/`null`/
    `undefined` literals, JSX elements and fragments, `!`, `&&`, `??`,
    `a ? b : c` and parentheses. Anything else, such as `props.a.b`, `||`,
    arithmetic or a function call, raises `_Unreadable`. This is not a
    JavaScript evaluator: a page that needs more fails loudly.
    """

    def __init__(self, text: str, pos: int, props: Mapping[str, Value]):
        self.text = text
        self.pos = pos
        self.props = props
        # Above 0 inside an operand whose value is not used, such as the
        # right of a false `&&`: it is read, but its values are not tested.
        self.unused = 0

    def read(self) -> Value:
        """The value of the expression; `pos` ends after its closing `}`."""
        value = self._conditional()
        self._expect("}")
        return value

    def _peek(self, token: str) -> bool:
        while self.pos < len(self.text) and self.text[self.pos].isspace():
            self.pos += 1
        return self.text.startswith(token, self.pos)

    def _take(self, token: str) -> bool:
        if self._peek(token):
            self.pos += len(token)
            return True
        return False

    def _expect(self, token: str) -> None:
        if not self._take(token):
            found = self.text[self.pos : self.pos + 20].split("\n")[0]
            raise _Unreadable(f"expected {token!r} at {found!r}")

    def _test(self, value: Value) -> bool:
        return False if self.unused else _truthy(value)

    def _operand(self, read: Callable[[], Value], used: bool) -> Value:
        if used:
            return read()
        self.unused += 1
        try:
            return read()
        finally:
            self.unused -= 1

    def _conditional(self) -> Value:
        test = self._nullish()
        if not self._take("?"):
            return test
        chosen = self._test(test)
        yes = self._operand(self._conditional, chosen)
        self._expect(":")
        no = self._operand(self._conditional, not chosen)
        return yes if chosen else no

    def _nullish(self) -> Value:
        value = self._and()
        while self._take("??"):
            if isinstance(value, _Opaque) and value.known is None and not self.unused:
                raise _Unreadable(f"the value of {value.source} is not known")
            used = value is None and not self.unused
            other = self._operand(self._and, used)
            if used:
                value = other
        return value

    def _and(self) -> Value:
        value = self._not()
        while self._take("&&"):
            used = self._test(value)
            other = self._operand(self._not, used)
            if used:
                value = other
        return value

    def _not(self) -> Value:
        if self._peek("!") and not self._peek("!="):
            self.pos += 1
            return not self._test(self._not())
        return self._primary()

    def _primary(self) -> Value:
        if self._take("("):
            value = self._conditional()
            self._expect(")")
            return value
        start = self.pos
        if self.text.startswith("<", start):
            self.pos = _jsx_end(self.text, start)
            return _Markup(self.text[start : self.pos])
        atom = _JS_ATOM.match(self.text, start)
        if atom is None:
            found = self.text[start : start + 20].split("\n")[0]
            raise _Unreadable(f"cannot read {found!r}")
        self.pos = atom.end()
        return _atom_value(atom, self.props)


def _as_text(value: Value) -> str:
    """What an expression in text renders: a fragment renders its children."""
    if isinstance(value, _Markup):
        source = value.source
        return source[2 : source.rfind("</")] if source.startswith("<>") else source
    if isinstance(value, _Opaque):
        if value.known is None:
            raise _Unreadable(f"the value of {value.source} is not known")
        # The variable is replaced with the rest of the text.
        return value.source
    if value is None or isinstance(value, bool):
        return ""
    if isinstance(value, (int, float)):
        return _number(value)
    return value


def _as_attribute(name: str, value: Value, kind: str) -> str:
    """An attribute holding an expression's value, or "" to leave it out.

    Args:
        kind: "partial" for the tag of a partial, which keeps an explicit
            false and a number for the props it passes on; "dropped" for a
            component whose attributes are not rendered; "html" for an HTML
            element; "component" for one whose handler reads them.
    """
    if isinstance(value, _Markup):
        raise _Unreadable(f"markup as the value of {name}")
    if isinstance(value, _Opaque):
        # An unknown value may only go where it is passed on or dropped.
        if value.known is None and kind not in ("partial", "dropped"):
            raise _Unreadable(f"the value of {value.source} is not known")
        return (
            f'{name}="{value.source}"' if kind == "html" else f"{name}={value.source}"
        )
    if value is None or (value is False and kind != "partial"):
        return ""
    if isinstance(value, bool):
        return name if value else f"{name}={{false}}"
    if isinstance(value, (int, float)):
        if kind in ("html", "component"):
            # Rendered as text.
            return f'{name}="{_number(value)}"'
        return f"{name}={{{_number(value)}}}"
    quote = '"' if '"' not in value else "'"
    if quote not in value:
        return f"{name}={quote}{value}{quote}"
    if kind == "partial":
        return f"{name}={{{json.dumps(value, ensure_ascii=False)}}}"
    raise _Unreadable(f"the value of {name} holds both quote characters")


def _expression_in_text(
    text: str, start: int, props: Mapping[str, Value]
) -> tuple[str, int]:
    """Evaluate the expression at `text[start]` if it reads props.

    Returns the text and the index to go on from. Any other expression is
    left as it is, unless it uses props: then the props are part of
    JavaScript this does not read, and it raises.
    """
    if _PROPS_START.match(text, start):
        expression = _PropsExpression(text, start + 1, props)
        value = expression.read()
        rendered = _as_text(value)
        text = text[:start] + rendered + text[expression.pos :]
        # A kept branch can hold more expressions. A prop's value is text.
        return text, start if isinstance(value, _Markup) else start + len(rendered)
    end = _matching_brace(text, start)
    if end is None:
        # Unclosed, or a string that does not close, such as the
        # apostrophe in JSX text: look as far as the paragraph goes.
        paragraph_end = text.find("\n\n", start)
        region = text[start : None if paragraph_end < 0 else paragraph_end]
    else:
        region = text[start:end]
        if _JS_STRING.fullmatch(region[1:-1].strip()):
            # A string, such as {"props are text"}.
            return text, end
    if _MENTIONS_PROPS.search(region):
        raise _Unreadable("props inside an expression this does not read")
    return text, start + 1 if end is None else end


def _braces_use_props(text: str, start: int) -> bool:
    """Whether an expression in the tag that starts at `start` uses props."""
    i = start
    while i < len(text) and text[i] != ">":
        if text[i] != "{":
            i += 1
            continue
        end = _matching_brace(text, i)
        if end is None:
            paragraph_end = text.find("\n\n", i)
            end = len(text) if paragraph_end < 0 else paragraph_end
        if _MENTIONS_PROPS.search(text, i, end):
            return True
        i = end
    return False


def _expressions_in_tag(
    text: str,
    start: int,
    props: Mapping[str, Value],
    partials: Container[str],
    handlers: Mapping[str, ComponentHandler],
) -> tuple[str, int]:
    """Evaluate the props expressions in the attributes of the tag at `start`.

    Returns the text and the index after the tag.
    """
    opened = _ANY_TAG.match(text, start)
    if opened is None:
        return text, start + 1
    tag = _read_attrs(text, start, opened.end(), opened.group(1), closing=False)
    if tag is None:
        if _braces_use_props(text, start):
            raise _Unreadable(f"cannot read the attributes of <{opened.group(1)}>")
        return text, start + 1
    if tag.name in partials:
        kind = "partial"
    elif tag.name[0].islower():
        kind = "html"
    elif handlers.get(tag.name) is _nothing:
        kind = "dropped"
    elif tag.name not in handlers:
        # A component without a handler keeps its children and drops its
        # attributes, so a prop it is passed, such as the condition of
        # <Show when={props.cloud}>, would be ignored without a word.
        kind = "unhandled"
    else:
        kind = "component"
    end = tag.end
    for name, name_start, value_start, value_end in reversed(tag.spans):
        raw = text[value_start:value_end]
        if not raw.startswith("{") or not _MENTIONS_PROPS.search(raw):
            continue
        if _JS_STRING.fullmatch(raw[1:-1].strip()):
            # A string, such as {"see props.x"}.
            continue
        if not _PROPS_START.match(text, value_start):
            raise _Unreadable(f"props inside the value of {name}")
        if kind == "unhandled":
            raise _Unreadable(f"props passed to <{tag.name}>, which has no handler")
        value = _PropsExpression(text, value_start + 1, props).read()
        attribute = _as_attribute(name, value, kind)
        cut = name_start
        if not attribute:
            # Leave the attribute out, with the space before it.
            while text[cut - 1].isspace():
                cut -= 1
        text = text[:cut] + attribute + text[value_end:]
        end += len(attribute) - (value_end - cut)
    return text, end


def _apply_props(
    text: str,
    props: Mapping[str, Value],
    where: str,
    mask: "_CodeMask",
    partials: Container[str] = (),
    handlers: Mapping[str, ComponentHandler] | None = None,
) -> str:
    """Replace each `{props…}` expression in masked `text` with its value.

    An expression in text becomes the text it renders, and the chosen branch
    of a conditional stays MDX for the steps after this one. An expression
    as an attribute value in a tag (`href={props.x ?? "/a"}`) becomes a
    plain attribute. Props inside any other expression, or an expression
    this cannot read, raise `ConversionError`.

    Args:
        where: Names the page, and the partial, in an error.
        mask: Holds the template attributes of `text`, which are checked.
        partials: The tag names of the Markdown partials `text` imports.
        handlers: The component handlers, which tell a component whose
            attributes are rendered from one whose attributes are dropped.
    """
    for held in mask.held_text(text):
        if _TEMPLATE_PROPS.search(held):
            raise ConversionError(
                f"{where}: cannot read the expression {held[:120]!r}: "
                "props in a template string"
            )
    pos = 0
    while (found := _TAG_OR_BRACE.search(text, pos)) is not None:
        start = found.start()
        try:
            if found.group(0) == "{":
                text, pos = _expression_in_text(text, start, props)
            else:
                text, pos = _expressions_in_tag(
                    text, start, props, partials, handlers or {}
                )
        except _Unreadable as e:
            line_end = text.find("\n", start)
            line = text[start : None if line_end < 0 else line_end]
            raise ConversionError(
                f"{where}: cannot read the expression {line[:120]!r}: {e}"
            ) from e
    return text


def _prop_value(raw: str | None, variables: Mapping[str, str]) -> Value:
    """The prop an attribute of a partial's tag passes.

    Args:
        raw: The attribute's value as written: `"a"`, `{3}`, `{C.PG}`, or
            None for a bare attribute (true).
        variables: The configured variables, whose value is known.
    """
    if raw is None:
        return True
    if raw[0] in "\"'":
        return raw[1:-1]
    inner = raw[1:-1].strip()
    if _MASK.fullmatch(inner):
        # A template string, held as text.
        return inner
    is_literal, value = _js_literal(inner)
    if is_literal:
        return value
    source = f"{{{inner}}}"
    return _Opaque(source, variables.get(source))


def _inline_partials(
    text: str,
    page: Path,
    root: Path,
    options: MdxOptions,
    mask: _CodeMask,
    parents: tuple[Path, ...] = (),
    props: Mapping[str, Value] | None = None,
) -> str:
    """Strip ESM from masked `text` and inline every partial it uses.

    A partial's code goes into the same mask as the page's. A Markdown
    partial that is missing, outside the repo, includes itself or nests too
    deep raises `ConversionError`. The attributes of a partial's tag are its
    props, which its `{props…}` expressions read (see `_apply_props`).

    Args:
        page: The file `text` comes from.
        parents: The files that include `page`, the page being converted first.
        props: The props `page` gets. A page itself gets none.
    """
    # A reader never sees a comment, so a partial named in one is not read.
    text = _HTML_COMMENT.sub("", _MDX_COMMENT.sub("", text))
    text, imports = _strip_esm(text)
    chain = (*parents, page.resolve())
    where = f"{chain[0]}: in partial {page}" if parents else str(chain[0])
    # Before partials are looked for, so only the partials of the branch a
    # conditional keeps are read, with the props the page passes them.
    partials = {n for n, m in imports.items() if m.endswith((".md", ".mdx"))}
    handlers = {**DEFAULT_COMPONENTS, **options.components}
    text = _apply_props(text, props or {}, where, mask, partials, handlers)

    def load(module: str, partial_props: Mapping[str, Value]) -> str | None:
        try:
            target = _resolve_module(module, page, root, options)
        except ConversionError as e:
            via = f" (imported by {page})" if parents else ""
            raise ConversionError(f"{chain[0]}: {e}{via}") from e
        if target is None:
            return None
        where = " -> ".join(str(p) for p in (*chain, target))
        if target in chain:
            raise ConversionError(f"{chain[0]}: partials include each other: {where}")
        if len(chain) > _MAX_INCLUDE_DEPTH:
            raise ConversionError(
                f"{chain[0]}: partials nest more than {_MAX_INCLUDE_DEPTH} "
                f"deep: {where}"
            )
        _, body = split_frontmatter(target.read_text(encoding="utf-8"), target)
        body = mask.mask(body)
        return _inline_partials(
            body, target, root, options, mask, chain, partial_props
        ).strip("\n")

    def indented(source: str, start: int, end: int, content: str) -> str:
        # Keep the partial at the indent of the tag it replaces.
        line_start = source.rfind("\n", 0, start) + 1
        line_end = source.find("\n", end)
        lead = source[line_start:start]
        rest = source[end : None if line_end < 0 else line_end]
        indent = lead if not lead.strip() else " " * len(lead)
        if not lead.strip():
            content = textwrap.indent(content, lead).lstrip(" \t")
        elif mask.starts_with_block(content):
            # After a list marker ("1. <Q />"), a fence would not open a
            # block. It goes on the next line, at the indent of the item's
            # content.
            content = "\n" + textwrap.indent(content, indent)
        if rest.strip() and mask.ends_with_block(content):
            # Text after the tag would land on the closing fence line.
            content += "\n" + indent
        return content

    def include(match: re.Match[str]) -> str:
        content = load(match.group(1), {})
        if content is None:
            return ""
        return indented(match.string, match.start(), match.end(), content)

    text = _INCLUDE.sub(include, text)

    for name, module in imports.items():
        tags: list[_Tag] = []
        for match in re.finditer(rf"<{re.escape(name)}(?=[\s/>])", text):
            tag = _read_attrs(text, match.start(), match.end(), name, closing=False)
            if tag is None and module.endswith((".md", ".mdx")):
                # Dropping it would lose the partial's content.
                found = text[match.start() : match.start() + 80].split("\n")[0]
                raise ConversionError(f"{where}: cannot read the tag {found!r}")
            if tag and tag.kind == "self" and (not tags or tag.start >= tags[-1].end):
                tags.append(tag)
        # Only a partial the page uses has to resolve. Each use is inlined
        # with the props its own tag passes.
        pieces: list[str] = []
        cursor = 0
        for tag in tags:
            try:
                partial_props = {
                    attr: _prop_value(
                        text[value_start:value_end]
                        if value_end > value_start
                        else None,
                        options.variables,
                    )
                    for attr, _, value_start, value_end in tag.spans
                }
            except _Unreadable as e:
                found = text[tag.start : tag.end][:120]
                raise ConversionError(
                    f"{where}: cannot read the tag {found!r}: {e}"
                ) from e
            content = load(module, partial_props)
            if content is None:
                # Not Markdown, such as a component.
                break
            pieces += [
                text[cursor : tag.start],
                indented(text, tag.start, tag.end, content),
            ]
            cursor = tag.end
        else:
            text = "".join(pieces) + text[cursor:]
    return text


# --------------------------------------------------------------------------- #
# Components                                                                    #
# --------------------------------------------------------------------------- #


@dataclass
class _Tag:
    start: int
    end: int
    name: str
    kind: str  # "open", "close" or "self"
    attrs: Attrs
    # Each attribute in order: its name, where its name starts, and where its
    # value as written starts and ends (the same index for a bare attribute).
    spans: list[tuple[str, int, int, int]] = field(default_factory=list)


def _read_tag(text: str, match: re.Match[str]) -> _Tag | None:
    """Parse the tag that starts at `match`, or None when it is not a tag."""
    closing, name = match.group(1) == "/", match.group(2)
    if not any(c.islower() for c in name):
        return None
    return _read_attrs(text, match.start(), match.end(), name, closing)


def _read_attrs(
    text: str, start: int, pos: int, name: str, closing: bool
) -> _Tag | None:
    """Parse the attributes of the tag `name` that starts at `start`.

    `pos` is the index after its name. Returns None when it is not a tag.
    """
    attrs: Attrs = {}
    spans: list[tuple[str, int, int, int]] = []
    while pos < len(text):
        char = text[pos]
        if char.isspace():
            pos += 1
            continue
        if char == ">":
            kind = "close" if closing else "open"
            return _Tag(start, pos + 1, name, kind, attrs, spans)
        if text.startswith("/>", pos):
            return _Tag(start, pos + 2, name, "self", attrs, spans)
        attr = _ATTR_NAME.match(text, pos)
        if attr is None or closing:
            return None
        pos = attr.end()
        # JSX allows spaces around the "=".
        equals = _ATTR_EQUALS.match(text, pos)
        if equals:
            value, end = _read_attr_value(text, equals.end())
            if value is None:
                return None
            attrs[attr.group(0)] = value
            spans.append((attr.group(0), attr.start(), equals.end(), end))
            pos = end
        else:
            attrs[attr.group(0)] = True
            spans.append((attr.group(0), attr.start(), pos, pos))
    return None


def _read_attr_value(text: str, pos: int) -> tuple[str | None, int]:
    if pos >= len(text):
        return None, pos
    quote = text[pos]
    if quote in "\"'":
        end = text.find(quote, pos + 1)
        return (None, pos) if end < 0 else (text[pos + 1 : end], end + 1)
    if quote != "{":
        return None, pos
    try:
        end = _brace_end(text, pos)
    except _Unreadable:
        return None, pos
    inner = text[pos + 1 : end - 1].strip()
    if _MASK.fullmatch(inner):
        return inner, end
    if re.fullmatch(r"`[^`$]*`", inner):
        return inner[1:-1], end
    if _JS_STRING.fullmatch(inner):
        try:
            return _js_string(inner[1:-1]), end
        except _Unreadable:
            # As written, as before strings were decoded.
            return inner[1:-1], end
    # An expression keeps its braces, so a variable in it, such as {C.PG},
    # is replaced with the rest of the text.
    return f"{{{inner}}}", end


def _dedent(text: str) -> str:
    return textwrap.dedent(text).strip("\n")


def _label(text: str, inner: str) -> str:
    """A bold label on its own line, then the content."""
    inner = _dedent(inner)
    if not text:
        return inner
    if not inner:
        return f"**{text}**"
    return f"**{text}**\n\n{inner}"


def _titled(*keys: str) -> ComponentHandler:
    def handler(attrs: Attrs, inner: str) -> str:
        title = next((attrs[k] for k in keys if isinstance(attrs.get(k), str)), "")
        return _label(str(title), inner)

    return handler


def _children(_attrs: Attrs, inner: str) -> str:
    return _dedent(inner)


def _nothing(_attrs: Attrs, _inner: str) -> str:
    return ""


def _steps(_attrs: Attrs, inner: str) -> str:
    count = 0

    def number(_match: re.Match[str]) -> str:
        nonlocal count
        count += 1
        return f"Step {count}"

    return re.sub(_STEP_MARK, number, _dedent(inner))


def _step(attrs: Attrs, inner: str) -> str:
    title = attrs.get("title") or attrs.get("label")
    heading = f"{_STEP_MARK}: {title}" if isinstance(title, str) else _STEP_MARK
    return _label(heading, inner)


def _callout(attrs: Attrs, inner: str) -> str:
    kind = attrs.get("variant") or attrs.get("type") or "note"
    title = attrs.get("title")
    return _admonition(str(kind), title if isinstance(title, str) else "", inner)


def _admonition(kind: str, title: str, inner: str) -> str:
    label = kind.strip().capitalize() or "Note"
    inner = _dedent(inner)
    if title:
        return f"**{label}: {title}**\n\n{inner}"
    if "\n\n" in inner or inner.startswith(("-", "*", "|", _MASK_OPEN)):
        return f"**{label}**\n\n{inner}"
    return f"**{label}:** {inner}"


def _card(attrs: Attrs, inner: str) -> str:
    title = attrs.get("title")
    href = attrs.get("href")
    body = " ".join(_dedent(inner).split())
    if isinstance(title, str) and isinstance(href, str):
        head = f"[{title}]({href})"
    else:
        head = str(title) if isinstance(title, str) else ""
    if head and body:
        return f"- {head}: {body}"
    return f"- {head or body}" if head or body else ""


DEFAULT_COMPONENTS: dict[str, ComponentHandler] = {
    # Procedures
    "Steps": _steps,
    "Step": _step,
    "NumberedList": _steps,
    "NumberedItem": _step,
    # Tabs and disclosures
    "Tabs": _children,
    "Tab": _titled("title", "label"),
    "TabItem": _titled("label", "title"),
    "Accordion": _titled("title", "label"),
    "AccordionItem": _titled("title", "label"),
    "Expandable": _titled("title", "label"),
    "Panel": _titled("title", "label"),
    # Callouts and cards
    "Callout": _callout,
    "Aside": _callout,
    "CardGroup": _children,
    "Card": _card,
    "LinkCard": _card,
    # Images and decoration carry no text
    "Screenshot": _nothing,
    "Image": _nothing,
    "ThemeImage": _nothing,
    "Icon": _nothing,
}


def _render_components(text: str, handlers: Mapping[str, ComponentHandler]) -> str:
    """Replace every component with markdown, innermost first."""
    tags: list[_Tag] = []
    pos = 0
    while True:
        match = _TAG_START.search(text, pos)
        if match is None:
            break
        tag = _read_tag(text, match)
        if tag is None:
            pos = match.end()
            continue
        tags.append(tag)
        pos = tag.end

    # Pair each closing tag with the nearest open tag of the same name. Tags
    # left unpaired are text, such as a <Password> placeholder in prose.
    pairs: dict[int, int] = {}
    open_stack: list[int] = []
    for i, tag in enumerate(tags):
        if tag.kind == "open":
            open_stack.append(i)
        elif tag.kind == "close":
            for depth in range(len(open_stack) - 1, -1, -1):
                if tags[open_stack[depth]].name == tag.name:
                    pairs[open_stack[depth]] = i
                    del open_stack[depth:]
                    break

    def render(lo: int, hi: int, start: int, end: int) -> str:
        """Render text[start:end], which holds tags[lo:hi]."""
        out: list[str] = []
        cursor = start
        i = lo
        while i < hi:
            tag = tags[i]
            if tag.kind == "self":
                out.append(text[cursor : tag.start])
                out.append(_apply(handlers, tag, ""))
                cursor = tag.end
                i += 1
            elif tag.kind == "open" and i in pairs:
                close = pairs[i]
                out.append(text[cursor : tag.start])
                inner = render(i + 1, close, tag.end, tags[close].start)
                out.append(_apply(handlers, tag, inner))
                cursor = tags[close].end
                i = close + 1
            else:
                i += 1
        out.append(text[cursor:end])
        return "".join(out)

    return render(0, len(tags), 0, len(text)).replace(_STEP_MARK, "Step")


def _apply(handlers: Mapping[str, ComponentHandler], tag: _Tag, inner: str) -> str:
    handler = handlers.get(tag.name)
    if handler is None:
        return _dedent(inner)
    rendered = handler(tag.attrs, inner)
    # A block component stands apart from the text around it.
    return f"\n\n{rendered}\n\n" if "\n" in inner or "\n" in rendered else rendered


# --------------------------------------------------------------------------- #
# Text rules                                                                    #
# --------------------------------------------------------------------------- #


def _render_directives(text: str) -> str:
    """Turn `:::note` blocks into a bold label and their content."""
    out: list[str] = []
    open_blocks: list[tuple[str, str, int]] = []
    for line in text.split("\n"):
        opened = _DIRECTIVE_OPEN.match(line)
        if opened:
            title = opened.group(3) or opened.group(4) or ""
            open_blocks.append((opened.group(2), title, len(out)))
            continue
        if _DIRECTIVE_CLOSE.match(line) and open_blocks:
            kind, title, start = open_blocks.pop()
            inner = "\n".join(out[start:])
            del out[start:]
            out.extend(["", *_admonition(kind, title, inner).split("\n"), ""])
            continue
        out.append(line)
    return "\n".join(out)


def _variable_replacer(variables: Mapping[str, str]) -> Callable[[str], str]:
    if not variables:
        return lambda text: text
    # Longest first, so "{C.PG_CONNECTOR}" is not read as "{C.PG" plus text.
    keys = sorted(variables, key=len, reverse=True)
    pattern = re.compile("|".join(re.escape(k) for k in keys))
    return lambda text: pattern.sub(lambda m: variables[m.group(0)], text)


def github_slug(heading: str) -> str:
    """The anchor a site gives a heading (the github-slugger algorithm)."""
    text = _MARKDOWN_LINK.sub(r"\1", heading).lower()
    text = re.sub(r"[^\w\- ]", "", text, flags=re.UNICODE)
    return text.replace(" ", "-")


def clean_heading(heading: str) -> str:
    """Heading text without link syntax or the anchor `annotate_headings` adds."""
    text = _MARKDOWN_LINK.sub(r"\1", heading)
    return re.sub(r"\s*\(#[^)]*\)\s*$", "", text).strip()


def annotate_headings(markdown: str) -> str:
    """Append ` (#anchor)` to each heading, which the importer reads back.

    Repeated headings get the `-1`, `-2` suffixes a site gives them.
    """
    seen: dict[str, int] = {}
    out: list[str] = []
    fences = FenceTracker()
    for line in markdown.split("\n"):
        if fences.feed(line) == "text":
            match = _HEADING.match(line)
            if match:
                text = clean_heading(match.group(2))
                slug = github_slug(text)
                count = seen.get(slug, 0)
                seen[slug] = count + 1
                anchor = f"{slug}-{count}" if count else slug
                line = f"{match.group(1)} {text} (#{anchor})" if anchor else line
        out.append(line)
    return "\n".join(out)


# --------------------------------------------------------------------------- #
# Entry points                                                                  #
# --------------------------------------------------------------------------- #


def convert(text: str, page: Path, root: Path, options: MdxOptions) -> Document:
    """Convert the source of one page.

    Args:
        text: The file's content.
        page: The file's path, which relative imports resolve against.
        root: The repo checkout, which no import may leave.
        options: How this repo writes its pages.
    """
    frontmatter, body = split_frontmatter(text, page)
    replace_variables = _variable_replacer(options.variables)

    mask = _CodeMask()
    body = mask.mask(body)
    body = _inline_partials(body, page, root, options, mask)
    body = _render_directives(body)
    body = _render_components(body, {**DEFAULT_COMPONENTS, **options.components})
    # After the components, so a variable in an attribute is replaced too.
    body = replace_variables(body)
    body = _HTML_HEADING.sub(
        lambda m: f"{'#' * int(m.group(1))} {' '.join(m.group(2).split())}", body
    )
    if options.link_base:
        body = _ROOT_LINK.sub(rf"\g<1>{options.link_base}\g<2>", body)

    def template_text(held: str) -> str:
        # A template string held from an attribute that is rendered. Once
        # its variables are replaced, any `${…}` left is JavaScript.
        text = replace_variables(held)
        if "${" in text:
            raise ConversionError(
                f"{page}: cannot publish the template string {held[:120]!r}: "
                "it interpolates a value that is not known"
            )
        return text.replace(_DOLLAR_MARK, "$")

    body = mask.unmask(
        body,
        replace_variables if options.variables_in_code else lambda code: code,
        template_text,
    )

    body = "\n".join(line.rstrip() for line in body.split("\n"))
    body = _BLANK_RUN.sub("\n\n", body).strip("\n")
    return Document(frontmatter=frontmatter, markdown=annotate_headings(body))


def convert_file(page: Path, root: Path, options: MdxOptions) -> Document:
    return convert(page.read_text(encoding="utf-8"), page, root, options)


def route_of(
    relative: PurePosixPath,
    *,
    strip_order_prefix: bool = False,
    drop_route_groups: bool = False,
) -> str:
    """The site route of a content file, without a leading slash.

    Args:
        relative: The file's path under the content directory.
        strip_order_prefix: Drop a leading "01-" that only orders the sidebar.
        drop_route_groups: Drop "(group)" directories, which only group pages.
    """
    parts = list(relative.with_suffix("").parts)
    if parts and parts[-1] == "index":
        parts.pop()
    if drop_route_groups:
        parts = [p for p in parts if not (p.startswith("(") and p.endswith(")"))]
    if strip_order_prefix:
        parts = [re.sub(r"^\d+-", "", p) for p in parts]
    return "/".join(parts)
