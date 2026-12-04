"""Every way a source line names a file, read once for every reader.

Three spellings are in the tree and a reader that knows only one is blind to
the rest: ``incbin "GFX/x.lz2"`` and ``incsrc "x.asm"`` quoted, a bare ``incsrc
../RAM_Map_SMW.asm`` in the ROM maps, and the quoted form the framework's
``%LoadExtraRAMFile`` expands to. A label may precede the directive, and a
line that only mentions one in a comment does not name it. The include-casing
check, the RAM map's include order and a vendored tree's walk all read the
same lines, so they read them here.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass

#: The three spellings, one pattern. A bare path stops at whitespace or at a
#: ``;``, so a comment on the same line is not part of the name.
_INCLUDE = re.compile(
    r"^\s*(?:[\w?.]+:\s*)?(?P<directive>incbin|incsrc)\s+"
    r'(?:"(?P<quoted>[^"]+)"|(?P<plain>[^\s;]+))'
    r'|^\s*%LoadExtraRAMFile\(\s*"(?P<macro>[^"]+)"\s*\)',
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Include:
    """One file a source line names, and where it says so."""

    #: 1-based line number within the text it was found in.
    line: int
    #: The path exactly as written, which is the whole point on a
    #: case-insensitive filesystem.
    path: str
    #: ``incsrc`` or ``incbin``, lowercased -- what the line does with the
    #: file. ``%LoadExtraRAMFile`` expands to an ``incsrc`` and is one.
    directive: str = "incsrc"


def include_in(raw: str, line: int = 0) -> Include | None:
    """The file one source line names, or ``None`` for a line that names none.

    The one reader of all three spellings, for a caller walking lines itself
    -- a reader that tracks the conditionals around them, say. Everything else
    goes through :func:`iter_includes`.
    """
    found = _INCLUDE.match(raw)
    if found is None:
        return None
    named = found.group("quoted") or found.group("plain") or found.group("macro")
    directive = (found.group("directive") or "incsrc").lower()
    return Include(line=line, path=named, directive=directive)


def iter_includes(text: str) -> Iterator[Include]:
    """Every file ``text`` names, in source order.

    One reader for all three spellings. Two that each knew a different subset is
    what left the ROM maps' bare ``incsrc`` invisible to the include-casing
    check -- and those are the lines that name the memory map.
    """
    for number, raw in enumerate(text.split("\n"), start=1):
        if (found := include_in(raw, number)) is not None:
            yield found
