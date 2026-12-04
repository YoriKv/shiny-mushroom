"""Rewriting somebody else's asm for this build.

A community patch, an UberASM file and a PIXI sprite are all written against
the stock cartridge's addresses and for a tool that owns the assembly. Here the
framework owns it, and the game's code moves when a feature is inserted ahead of
it -- so an imported file is rewritten once, on the way in: its long ROM
addresses become the labels the build places, its mapper and ``autoclean``
directives go, and what could not be converted is said in the notes the caller
shows. Text in, text out: nothing here knows what a project is.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from shiny_mushroom.hexnum import hexnum
from smw_tools.symbols import SymbolTable, symbol_containing

#: Directives that claim freespace. A patch using one needs room the stock
#: 512 KB cartridge does not have -- its gaps hold the shipped garbage bytes,
#: reinserted for byte-exactness -- so the build refuses the combination
#: rather than letting asar grow the image and fail the length check.
_FREESPACE = re.compile(r"\b(freecode|freedata|freespace)\b", re.IGNORECASE)


def uses_freespace(source: str) -> bool:
    """Whether ``source`` claims freespace -- room only an expanded cart has."""
    lines = (line.partition(";")[0] for line in source.split("\n"))
    return any(_FREESPACE.search(line) for line in lines)


@dataclass(frozen=True)
class Imported:
    """A community patch, rewritten for this build, and what the rewrite did."""

    source: str
    notes: tuple[str, ...]


#: A whole-line mapper directive. The framework has already set the memory
#: mapping by the time the hook runs, and a patch re-declaring one mid-assembly
#: would remap everything after itself.
_MAPPER = re.compile(
    r"^\s*(lorom|hirom|exlorom|exhirom|sa1rom|fullsa1rom|norom|fastrom|slowrom)\s*$",
    re.IGNORECASE,
)

#: ``autoclean`` un-claims the freespace a previous application left in the
#: ROM being patched. Every build here assembles from pristine sources, so
#: there is never a previous application to clean.
_AUTOCLEAN = re.compile(r"^(\s*)autoclean\s+", re.IGNORECASE)

#: A line the assembler evaluates while it is reading, rather than emitting:
#: a conditional, an assertion, a loop bound. A label is not static there --
#: asar refuses one with ``Elabel_in_conditional`` -- so an address on such a
#: line stays the number it was. The idiom this exists for is the SA-1 test
#: every second community patch opens with, ``if read1($00FFD5) == $23``:
#: rewritten to a label it does not assemble at all.
_STATIC_ONLY = re.compile(
    r"^\s*(?:(?:if|elseif|while|assert)\b|![A-Za-z0-9_]+\s*#=)", re.IGNORECASE
)

#: A 24-bit address literal in operand position -- six hex digits, not an
#: immediate (``#$``) and not part of a longer literal.
_LONG_ADDRESS = re.compile(r"(?<![#$\w])\$([0-9A-Fa-f]{6})\b")

#: A token spelled like one of the disassembly's own labels, for telling a
#: symbolic patch's typo from its intent.
_LABEL_TOKEN = re.compile(r"\b(?:SMW|GLOBAL)_\w+\b")


def convert_import(source: str, symbols: SymbolTable | None) -> Imported:
    """Rewrite a community patch in this disassembly's own terms.

    Two dialects arrive here and both leave assemblable. A patch written
    against raw vanilla addresses -- ``org $05D796``, ``JSL $05E000`` -- has
    each 24-bit ROM literal rewritten as the label at or below it plus an
    offset, so it keeps meaning the same thing in a build where that label
    moves. A patch already written against labels passes through, its
    ``SMW_``/``GLOBAL_`` tokens checked against the symbol file so a typo is
    a note at import rather than an assembler error a build later.

    Mapper directives are dropped -- the framework has set the mapping, and a
    ``lorom`` mid-assembly would remap everything after itself -- and
    ``autoclean`` is dropped because every build assembles from pristine
    sources. An address on a line the assembler evaluates as it reads --
    ``if``, ``elseif``, ``while``, ``assert`` -- is left alone whatever it
    points at, because a label is not static there and asar refuses one.

    Each leaves a note, as does everything left alone: a RAM literal
    (RAM does not move under a patch), an address below any label of its
    bank, and a ``freecode``/``freedata`` claim, which needs a ROM size above
    stock. With no ``symbols`` in hand nothing is rewritten, and the one note
    says so.
    """
    if symbols is None:
        return Imported(
            source=source,
            notes=("Not converted to labels -- build the project first.",),
        )
    notes: list[str] = []
    counts = {"converted": 0, "ram": 0, "static": 0}

    def symbolize(match: re.Match[str], line_number: int) -> str:
        address = int(match.group(1), 16)
        if (address >> 16) in (0x7E, 0x7F):
            counts["ram"] += 1
            return match.group(0)
        found = symbol_containing(symbols, address)
        if found is None or (found.addr >> 16) != (address >> 16):
            notes.append(
                f"line {line_number}: no label covers {hexnum(address, 6)}; left as is"
            )
            return match.group(0)
        counts["converted"] += 1
        offset = address - found.addr
        return found.name if not offset else f"{found.name}+{hexnum(offset, 0)}"

    out: list[str] = []
    for number, raw in enumerate(source.split("\n"), start=1):
        code, marker, comment = raw.partition(";")
        if _MAPPER.match(code):
            notes.append(
                f"line {number}: dropped {code.strip()} -- the build's "
                f"mapping is already set"
            )
            continue
        cleaned, took = _AUTOCLEAN.subn(r"\1", code)
        if took:
            notes.append(
                f"line {number}: dropped autoclean -- every build starts pristine"
            )
        if _STATIC_ONLY.match(cleaned):
            counts["static"] += len(_LONG_ADDRESS.findall(cleaned))
            converted = cleaned
        else:
            converted = _LONG_ADDRESS.sub(
                lambda match, at=number: symbolize(match, at), cleaned
            )
        unknown = [
            token
            for token in _LABEL_TOKEN.findall(converted)
            if token not in symbols.by_name
        ]
        for token in unknown:
            notes.append(f"line {number}: {token} is not in this build's symbols")
        out.append(converted + marker + comment)
    text = "\n".join(out)
    if counts["converted"]:
        notes.insert(0, f"{counts['converted']} address(es) rewritten as labels.")
    if counts["ram"]:
        notes.append(
            f"{counts['ram']} RAM address(es) left as is -- RAM does not "
            f"move under a patch."
        )
    if counts["static"]:
        notes.append(
            f"{counts['static']} address(es) left as is on a conditional -- "
            f"the assembler wants a number there, not a label."
        )
    if uses_freespace(text):
        notes.append("Claims freespace, so it needs a ROM Size above stock.")
    return Imported(source=text, notes=tuple(notes))
