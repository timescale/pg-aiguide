"""Read string constants from a TypeScript module.

Docs sites keep product names in one module and pages write `{C.NAME}`. This
reads `export const NAME = '...'` lines, including template strings that use
earlier constants, and `export const NAME = OTHER` for an earlier constant. It reads nothing else: a constant with any other value is
skipped.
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
