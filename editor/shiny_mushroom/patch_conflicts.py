"""Which enabled patches wrote the same cartridge bytes, as the last build says.

Two patches that write the same bytes -- typically both hijacking one routine
-- assemble without a word, and the later one wins. The build's own WLA symbol
file already records every write: its ``[addr-to-line mapping]`` names the
source file of each statement that emitted bytes
(:func:`smw_tools.symbols.mapped_lines`), and every patch is its own file in
the merged tree, so a write is attributed to a patch with no extra build.

A patch writing over the game is the point of a patch and is not a conflict;
only a byte two or more *different* patch files wrote is. Freespace needs no
special case: asar never hands two claims the same run.

**How far a write reaches is measured against the patch's source**, because
the mapping holds only where each statement began. The source is the
project's own ``<id>.asm``, which the build copies into the tree byte for
byte, so the mapping's 1-based line numbers index it -- see
:func:`_reaches` for the rule, which under-measures rather than over.

**A report describes one build.** :func:`last_build` answers for the symbol
file on disk and the patches its build recorded applying, and is current
while those are exactly what the project applies now -- a patch switched on,
off, reordered or edited since is a report of another cartridge.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from collections.abc import Mapping
from dataclasses import dataclass

from shiny_mushroom import patches
from shiny_mushroom.build_output import _symbols, symbol_file
from shiny_mushroom.hexnum import hexnum
from shiny_mushroom.project import Project
from smw_tools.symbols import MappedLine, SymbolTable, mapped_lines

#: A patch's own file in the merged tree, as the symbol file names it.
_PATCH_FILE = re.compile(
    rf"(?:^|/)Custom/{re.escape(patches.TREE_FOLDER)}/([^/]+)"
    rf"{re.escape(patches.SOURCE_SUFFIX)}$"
)

#: A statement that moves the program counter without emitting where it
#: stands, or that brings in code whose lines are not this file's: anything
#: like it between two statements means the second need not follow the first.
#: A word, case-insensitive, or a macro call -- ``%`` before a name, which a
#: binary literal (``%0101``) never is.
_MOVES = re.compile(
    r"\b(?:org|base|skip|freecode|freedata|freespace|pushpc|pullpc|pad|align"
    r"|incsrc|incbin|struct|endstruct|spcblock|endspcblock|arch|macro|endmacro)"
    r"\b|%[A-Za-z_]",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class PatchConflict:
    """One run of bytes written by the same two or more patches."""

    #: The patches that wrote it, by id, in apply order: the last one's bytes
    #: are what the cartridge holds.
    patches: tuple[str, ...]
    #: 24-bit SNES address of the run's first byte.
    start: int
    length: int
    #: Where that is, as the nearest label at or below it plus an offset --
    #: an address only where its bank has no label below it.
    place: str


@dataclass(frozen=True)
class ConflictReport:
    """What one build's symbol file says about its patches."""

    #: The patches the build recorded applying, by id, in apply order --
    #: empty for a record an earlier editor wrote, which did not say.
    applied: tuple[str, ...]
    conflicts: tuple[PatchConflict, ...]
    #: Whether the project applies exactly what this build did: the same
    #: patches, in the same order, each source unchanged.
    current: bool

    def involving(self, patch_id: str) -> tuple[PatchConflict, ...]:
        """The conflicts ``patch_id`` is one of the writers of."""
        return tuple(c for c in self.conflicts if patch_id in c.patches)

    @property
    def in_conflict(self) -> frozenset[str]:
        """Every patch with at least one conflict."""
        return frozenset(i for c in self.conflicts for i in c.patches)


def find_conflicts(
    symbol_text: str, symbols: SymbolTable, sources: Mapping[str, str]
) -> tuple[PatchConflict, ...]:
    """The conflicts between the patches a WLA symbol file's build applied.

    ``sources`` is each patch's source *as assembled*, by id, which is what
    measures how far a statement reached; a patch without one has every
    statement counted as one byte.
    """
    applied: list[str] = []
    writers: dict[int, list[str]] = {}
    mapped = mapped_lines(symbol_text)
    shapes: dict[str, _Source | None] = {}
    for index, here in enumerate(mapped):
        found = _PATCH_FILE.search(here.file)
        if found is None:
            continue
        patch_id = found.group(1)
        if patch_id not in applied:
            applied.append(patch_id)
            held = sources.get(patch_id)
            shapes[patch_id] = None if held is None else _Source(held)
        after = mapped[index + 1] if index + 1 < len(mapped) else None
        length = _reaches(here, after, shapes[patch_id])
        for addr in range(here.addr, here.addr + length):
            held = writers.setdefault(addr, [])
            if patch_id not in held:
                held.append(patch_id)

    rank = {patch_id: index for index, patch_id in enumerate(applied)}
    runs: list[tuple[tuple[str, ...], int, int]] = []
    for addr in sorted(a for a, held in writers.items() if len(held) > 1):
        who = tuple(sorted(writers[addr], key=rank.__getitem__))
        if runs and runs[-1][0] == who and runs[-1][1] + runs[-1][2] == addr:
            runs[-1] = (who, runs[-1][1], runs[-1][2] + 1)
        else:
            runs.append((who, addr, 1))

    named = [s for s in symbols.by_addr if not s.name.startswith(":")]
    keys = [s.addr for s in named]

    def place(addr: int) -> str:
        index = bisect_right(keys, addr)
        if not index or named[index - 1].addr >> 16 != addr >> 16:
            return hexnum(addr, 6)
        label = named[index - 1]
        offset = addr - label.addr
        return label.name if not offset else f"{label.name}+{hexnum(offset, 0)}"

    return tuple(
        PatchConflict(who, start, length, place(start)) for who, start, length in runs
    )


def last_build(project: Project) -> ConflictReport | None:
    """The conflicts ``project``'s last build left, or ``None`` before a first
    build -- no symbol file is no report, not an empty one.

    A statement is measured against a patch's source only where that source
    is the one the build recorded assembling; one edited since counts each
    statement as one byte, and makes the report not current anyway.
    """
    path = symbol_file(project)
    if not path.is_file():
        return None
    record = _recorded(project)
    built = set(record or ())
    sources = {
        patch.id: patch.source
        for patch in patches.user_patches(project)
        if (patch.id, patches.source_digest(patch)) in built
    }
    return ConflictReport(
        applied=tuple(patch_id for patch_id, _digest in record or ()),
        conflicts=find_conflicts(path.read_text("latin-1"), _symbols(project), sources),
        current=record == patches.applied(patches.enabled_patches(project)),
    )


def _recorded(project: Project) -> patches.Applied | None:
    """The patches ``project``'s build state says it applied, or ``None`` for
    a record without them: an earlier editor's, which a build replaces."""
    held = project.build_state.get("patches")
    if not isinstance(held, list) or not all(
        isinstance(pair, list)
        and len(pair) == 2
        and all(isinstance(part, str) for part in pair)
        for pair in held
    ):
        return None
    return tuple((patch_id, digest) for patch_id, digest in held)


class _Source:
    """A patch's source, read for what moves the program counter."""

    def __init__(self, text: str) -> None:
        self.lines = text.split("\n")
        #: The 1-based lines strictly inside a macro definition, whose
        #: mapping entries lag one line behind.
        self.macro_body: set[int] = set()
        inside = False
        for number, line in enumerate(self.lines, start=1):
            words = _code(line).split()
            head = words[0].lower() if words else ""
            if head == "endmacro":
                inside = False
            elif inside:
                self.macro_body.add(number)
            elif head == "macro":
                inside = True

    def true_line(self, reported: int) -> int:
        """The source line an entry's statement is on."""
        return reported + 1 if reported + 1 in self.macro_body else reported

    def moves(self, number: int, skip_first: bool = False) -> bool:
        """Whether line ``number`` holds anything that moves the program
        counter -- past its first segment only, with ``skip_first``: what a
        line opens with (``org $xxxx : db $80``, a label) comes before any
        statement the line emits."""
        if not 0 < number <= len(self.lines):
            return True
        segments = _segments(self.lines[number - 1])
        if skip_first:
            segments = segments[1:]
        return any(_MOVES.search(segment) for segment in segments)


def _code(line: str) -> str:
    """``line`` without its comment or the contents of its strings."""
    out: list[str] = []
    quote = ""
    for char in line:
        if quote:
            if char == quote:
                quote = ""
                out.append(char)
            continue
        if char == ";":
            break
        if char in "\"'":
            quote = char
        out.append(char)
    return "".join(out)


def _segments(line: str) -> list[str]:
    """The ``:``-separated statements of ``line``, comment and strings gone."""
    return [segment for segment in _code(line).split(":") if segment.strip()]


def _reaches(here: MappedLine, after: MappedLine | None, source: _Source | None) -> int:
    """How many bytes the statement at ``here`` wrote.

    The distance to ``after``, the next entry the build emitted, when that is
    the same file's, higher in the same bank, and the source shows nothing
    between the two that moves the program counter: on the rest of ``here``'s
    line, on any line between, or anywhere on ``after``'s own line -- which is
    where ``org $xxxx : db $80`` puts its ``org``. Comments, blanks and labels
    between are nothing. Two entries on one line of a macro body are the
    macro invoked twice, and nothing says where. Whatever is uncertain is one
    byte: a missed overlap is better than a false one.
    """
    if (
        source is None
        or after is None
        or after.file != here.file
        or after.addr <= here.addr
        or after.addr >> 16 != here.addr >> 16
    ):
        return 1
    first, last = source.true_line(here.line), source.true_line(after.line)
    if last < first or (last == first and first in source.macro_body):
        return 1
    if source.moves(first, skip_first=True):
        return 1
    if last > first and (
        any(source.moves(n) for n in range(first + 1, last)) or source.moves(last)
    ):
        return 1
    return after.addr - here.addr
