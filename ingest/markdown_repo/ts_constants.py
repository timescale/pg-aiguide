"""Read string constants from a TypeScript module.

Docs sites keep product names in one module and pages write `{C.NAME}`. This
reads `export const NAME = '...'` lines, including template strings that use
earlier constants, and `export const NAME = OTHER` for an earlier constant. It reads nothing else: a constant with any other value is
skipped.

`read_object_array` reads an array of object literals with string values,
such as the glossary data of the Tiger docs.
"""

import re
from pathlib import Path

_CONSTANT = re.compile(
    r"""^export\s+const\s+([A-Za-z_$][\w$]*)\s*(?::\s*string\s*)?=\s*
        (?:'((?:[^'\\\n]|\\.)*)'|"((?:[^"\\\n]|\\.)*)"|`((?:[^`\\]|\\.)*)`
           |([A-Za-z_$][\w$]*))\s*(?:;|$)""",
    re.MULTILINE | re.VERBOSE,
)
_INTERPOLATION = re.compile(r"\$\{\s*([A-Za-z_$][\w$]*)\s*\}")
_ESCAPE = re.compile(r"\\(.)")


def read_string_constants(module: Path) -> dict[str, str]:
    """Return the string constants a module exports, in the order it has them."""
    constants: dict[str, str] = {}
    for match in _CONSTANT.finditer(module.read_text(encoding="utf-8")):
        name, single, double, template, alias = match.groups()
        if alias is not None:
            # Another name for an earlier constant.
            if alias in constants:
                constants[name] = constants[alias]
            continue
        if template is not None:
            value = _INTERPOLATION.sub(
                lambda m: constants.get(m.group(1), m.group(0)), template
            )
        else:
            value = single if single is not None else double
        constants[name] = _ESCAPE.sub(r"\1", value)
    return constants


# The tokens of a TypeScript array of object literals. Comments are space.
_TOKEN = re.compile(
    r"""(?P<space>\s+|//[^\n]*|/\*.*?\*/)
       |(?P<string>"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'|`(?:[^`\\]|\\.)*`)
       |(?P<name>[A-Za-z_$][\w$]*)
       |(?P<punct>\.\.\.|[{}\[\]:,])
       |(?P<other>.)""",
    re.VERBOSE | re.DOTALL,
)


def _string_value(token: str) -> str | None:
    """The value of a string literal, or None for a template with `${}`."""
    if token[0] == "`" and "${" in token:
        return None
    return _ESCAPE.sub(r"\1", token[1:-1])


def read_object_array(module: Path, name: str) -> list[dict[str, str | None]]:
    """Return the objects of the array that `module` assigns to `name`.

    Each object maps its keys, in any order and quoting, to the value of a
    string literal, or to None for any other value. Raises ValueError when
    `name` has no array, or the array holds anything but object literals.
    """
    text = module.read_text(encoding="utf-8")
    start = re.search(rf"\b{re.escape(name)}\b[^=;]*=\s*\[", text)
    if start is None:
        raise ValueError(f"{module}: no {name} array")
    tokens = [
        (m.lastgroup, m.group(0))
        for m in _TOKEN.finditer(text, start.end())
        if m.lastgroup != "space"
    ]
    objects: list[dict[str, str | None]] = []
    i = 0

    def take() -> tuple[str | None, str]:
        nonlocal i
        if i >= len(tokens):
            raise ValueError(f"{module}: the {name} array ends early")
        i += 1
        return tokens[i - 1]

    while True:
        kind, token = take()
        if token == "]":
            return objects
        if token == ",":
            continue
        if token != "{":
            raise ValueError(
                f"{module}: entry {len(objects) + 1} is not an object: {token}"
            )
        entry: dict[str, str | None] = {}
        while True:
            kind, token = take()
            if token == "}":
                break
            if token == ",":
                continue
            if kind == "string":
                key = _string_value(token)
            elif kind == "name":
                key = token
            else:
                raise ValueError(
                    f"{module}: entry {len(objects) + 1} has a key we cannot read: "
                    f"{token}"
                )
            if take()[1] != ":":
                raise ValueError(
                    f"{module}: entry {len(objects) + 1}: {key} has no value"
                )
            # The value runs to the next "," or "}" of the entry. It is read
            # only when it is one string literal.
            value: list[tuple[str | None, str]] = []
            depth = 0
            while depth or not (i < len(tokens) and tokens[i][1] in (",", "}")):
                kind, token = take()
                depth += (token in "([{") - (token in ")]}")
                value.append((kind, token))
            entry[str(key)] = (
                _string_value(value[0][1])
                if len(value) == 1 and value[0][0] == "string"
                else None
            )
        objects.append(entry)
