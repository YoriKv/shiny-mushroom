"""Symbol-file parsing.

asar can emit labels in WLA or no$sns format. WLA is the one to prefer: it is
line-oriented, unambiguous, and gives bank:addr directly. A symbol file is
authoritative in a way that grepping the source is not -- it reflects what the
assembler actually resolved, including everything that moved because a version
conditional shifted bytes around.
"""

from __future__ import annotations

import os
import re
from bisect import bisect_right
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from .rom_image import RATS_TAG_SIZE, format_bank_addr  # noqa: F401

WLA_LINE = re.compile(r"^([0-9A-Fa-f]{2}):([0-9A-Fa-f]{4})\s+(\S+)")

#: A source file the assembler read from outside the tree: asar records
#: paths as it saw them from the game folder, so anything two levels up is
#: neither the game's nor the framework's -- a vendored tree's. Its labels
#: are what a consumer means by "the pack's own code".
_FOREIGN = "../../"


def _default_root() -> Path:
    """The default base's source tree, resolved late so a redirected base wins."""
    from .codegraph import resolve_base  # noqa: PLC0415 -- avoids an import cycle

    return resolve_base().src_root


@dataclass(frozen=True)
class Symbol:
    #: 24-bit SNES address.
    addr: int
    name: str
    #: Whether a vendored tree's own file emitted it, rather than the tree
    #: under ``src/`` -- read off the file's ``[addr-to-line mapping]``, so a
    #: consumer can ask where the pack's code landed without a declaration
    #: saying so beside the base.
    pack: bool = False


@dataclass
class SymbolTable:
    by_name: dict[str, Symbol] = field(default_factory=dict)
    #: Sorted ascending by address. Multiple names can share one address.
    by_addr: list[Symbol] = field(default_factory=list)


@dataclass(frozen=True)
class MappedLine:
    """One entry of a WLA ``[addr-to-line mapping]``: a statement that emitted
    bytes, and where its first byte landed.

    What asar writes, measured on a build: one entry per *statement* that
    emits -- each ``:``-separated statement of a line has its own, a ``db``
    of any length one, an ``incbin`` or a ``fill`` one, a ``freecode`` one
    for its RATS tag -- and none for a line that emits nothing (``org``,
    ``skip``, a label, a comment). The entries are in **emission order**, not
    address order, and the lines are 1-based. A macro body's entries name the
    file and line that define the macro, not the call, and lag one line behind
    the source; an ``incsrc``'d file's entries name that file. The mapping
    holds no lengths: a statement's reach is the distance to the next entry
    only where the source shows nothing between the two moved the program
    counter.
    """

    #: 24-bit SNES address of the statement's first byte.
    addr: int
    #: The source file, as the assembler recorded it, with forward slashes.
    file: str
    #: asar's line number (written in hex in the file).
    line: int


def _mapping(text: str) -> tuple[dict[str, str], list[tuple[int, str, int]]]:
    """``[source files]`` by file id, and the ``[addr-to-line mapping]``
    entries as ``(addr, file id, line)`` in the order the file holds them."""
    files: dict[str, str] = {}
    entries: list[tuple[int, str, int]] = []
    mode = ""
    for raw in text.split("\n"):
        line = raw.strip()
        if line.startswith("["):
            mode = line.lower()
            continue
        if mode == "[source files]":
            parts = line.split(None, 2)
            if len(parts) == 3:
                files[parts[0].lower()] = parts[2].replace("\\", "/")
        elif mode == "[addr-to-line mapping]":
            parts = line.split()
            if len(parts) == 2 and ":" in parts[0] and ":" in parts[1]:
                bank, off = parts[0].split(":")
                file_id, number = parts[1].split(":")
                try:
                    addr = (int(bank, 16) << 16) | int(off, 16)
                    entries.append((addr, file_id.lower(), int(number, 16)))
                except ValueError:
                    continue
    return files, entries


def mapped_lines(text: str) -> list[MappedLine]:
    """Every entry of a WLA symbol file's ``[addr-to-line mapping]``, in
    emission order."""
    files, entries = _mapping(text)
    return [MappedLine(addr, files[file_id], line) for addr, file_id, line in entries]


def parse_wla_symbols(text: str) -> list[Symbol]:
    """Every label in a WLA symbol file, flagged when a foreign file emitted it.

    The ``[labels]`` section carries no file; the ``[addr-to-line mapping]``
    does, through ``[source files]``, so the two are read first and a label's
    address looked up -- a label an ``incsrc``'d vendored tree placed maps to
    a path outside the source tree.
    """
    files, entries = _mapping(text)
    foreign_addrs = {
        addr
        for addr, file_id, _line in entries
        if files.get(file_id, "").startswith(_FOREIGN)
    }
    out: list[Symbol] = []
    in_labels = False
    for raw in text.split("\n"):
        line = raw.strip()
        if line.startswith("["):
            in_labels = line.lower() == "[labels]"
            continue
        if not in_labels or not line or line.startswith(";"):
            continue
        m = WLA_LINE.match(line)
        if not m:
            continue
        addr = (int(m.group(1), 16) << 16) | int(m.group(2), 16)
        out.append(Symbol(addr=addr, name=m.group(3), pack=addr in foreign_addrs))
    return out


def load_symbols(sym_path: Path | str) -> SymbolTable:
    p = Path(sym_path)
    if not p.exists():
        raise FileNotFoundError(
            f"symbol file not found at {p} -- run `smw build --symbols` first"
        )
    syms = parse_wla_symbols(p.read_text(encoding="latin-1"))
    table = SymbolTable()
    for s in syms:
        table.by_name.setdefault(s.name, s)
    table.by_addr = sorted(syms, key=lambda s: s.addr)
    return table


def stale_sources(
    sym_path: Path | str,
    relatives: Iterable[str] | None = None,
    root: Path | None = None,
) -> list[str]:
    """Source files edited since ``sym_path`` was written, relative to ``src/``.

    A symbol file is a snapshot of one assemble, and everything read out of it is
    only true of the tree that produced it. Nothing about a stale one *looks*
    stale: it parses, resolves every name, and answers -- with addresses from
    before the edit, and no indication that is what they are. That is the failure
    this exists to make impossible, and it is worth a walk of the tree to catch.

    ``relatives`` restricts the comparison to named files, which is what a caller
    that knows exactly which files its answer depends on should pass. The default
    is every ``.asm`` in the tree, for callers whose answers could move with any
    of them.

    ``root`` is the source tree the paths are relative to, defaulting to the
    default base's. A base that assembles a different tree has to name it, or
    the walk reports on files its symbol file was never built from.

    A missing symbol file is not stale -- it is absent, which is a different
    problem with a different fix, and left to the caller to notice.
    """
    sym = Path(sym_path)
    try:
        cut = sym.stat().st_mtime
    except OSError:
        return []

    src = root if root is not None else _default_root()
    if relatives is None:
        return sorted(_written_after(src, cut))

    out: list[str] = []
    for rel in relatives:
        try:
            if (src / rel).stat().st_mtime > cut:
                out.append(rel)
        except OSError:
            # A file the symbol file names but that is no longer there. The build
            # is what should report that, in the language of the assembler.
            continue
    return sorted(out)


def _written_after(src: Path, cut: float) -> Iterator[str]:
    """Every ``.asm`` under ``src`` with a modification time after ``cut``,
    as paths relative to ``src`` with forward slashes.

    One listing per directory and one stat per file, off the listing's own
    entries: the checkout is usually across the WSL boundary, where every
    call is a round trip, and :meth:`~pathlib.Path.rglob` lists each
    directory twice before a file has been asked anything.
    """
    prefix = os.path.join(str(src), "")
    pending = [str(src)]
    while pending:
        try:
            entries = os.scandir(pending.pop())
        except OSError:
            continue
        with entries:
            for entry in entries:
                if entry.is_dir(follow_symlinks=False):
                    pending.append(entry.path)
                elif os.path.normcase(entry.name).endswith(".asm"):
                    try:
                        recent = entry.stat().st_mtime > cut
                    except OSError:
                        continue
                    if recent:
                        yield entry.path[len(prefix) :].replace("\\", "/")


def containing[T](ordered: Sequence[T], addr: int, key: Callable[[T], int]) -> T | None:
    """The last entry of ``ordered`` at or below ``addr``, or ``None``.

    ``ordered`` must be sorted ascending by ``key``. What an address *belongs
    to*, which is the question an external reference into the middle of a table
    or a routine asks.
    """
    idx = bisect_right(ordered, addr, key=key)
    return ordered[idx - 1] if idx else None


def symbol_containing(table: SymbolTable, addr: int) -> Symbol | None:
    """The symbol at or immediately below ``addr`` -- what an address belongs to."""
    return containing(table.by_addr, addr, lambda s: s.addr)


#: What a build calls a run of ROM it deliberately left empty.
#:
#: Relocating a table moves it out of the placement ``RomMap/`` made for it and
#: leaves that run behind, and **nothing else in the image says so**: the map
#: goes on naming the macro that used to fill it, and a run with nothing in it
#: has no symbol of its own to be found by. So the build labels it -- see
#: ``Config/OverworldTableRelocation.asm`` -- and this is the spelling the two
#: sides agree on, checked by ``smw/tests/test_overworld_table_relocation.py``.
#:
#: A label rather than a declaration beside the feature because *which* runs a
#: build emptied is a property of that build: a cartridge assembled without the
#: relocation emits none of these, and one that gains a second relocation
#: answers with its runs too, for nothing.
VACATED_PREFIX = "SMW_Vacated"


#: The label pairs that bracket a run of ROM a build has **reserved**: set
#: aside behind a RATS tag so asar's freespace search steps over it, including
#: the unused part, which is the room being reserved.
#:
#: Reserved is neither free nor full, and reporting it as either is wrong in a
#: way that costs someone a build: as free, because a patch told to take it
#: would find asar had refused; as full, because the whole point of the tag is
#: that the tables inside may grow into it.
#:
#: A list rather than a rule, because a RATS tag is a shape in the image and
#: not a spelling in a symbol file -- ``%RATSTagStart`` takes whatever pair of
#: labels its caller hands it. One line per reservation, checked the same
#: way, each the pair its Config file's %RATSTagStart names -- and one
#: reservation may be several features' room: the three growable features
#: share the run ``Config/ReservedBank.asm`` brackets, and the custom level
#: palettes and the managed level banks the bank ``Config/LevelBank.asm``
#: does; the custom sprites take the sprite bank (``Config/SpriteBank.asm``).
#: The five growable runs -- the managed graphics, the music, the custom
#: tiles, the level animations and the level streams -- take several banks
#: each, one tag a bank, read as one run by the labels at the first bank's
#: head and the last bank's end.
RESERVATIONS: tuple[tuple[str, str], ...] = (
    ("SMW_ReservedBankStart", "SMW_ReservedBankEnd"),
    ("SMW_LevelBankStart", "SMW_LevelBankEnd"),
    ("SMW_SpriteBankStart", "SMW_SpriteBankEnd"),
    ("SMW_GraphicsBankStart", "SMW_GraphicsBankEnd"),
    ("SMW_MusicBankStart", "SMW_MusicBankEnd"),
    ("SMW_CustomTilesBankStart", "SMW_CustomTilesBankEnd"),
    ("SMW_LevelAnimationsBankStart", "SMW_LevelAnimationsBankEnd"),
    ("SMW_LevelStreamsBankStart", "SMW_LevelStreamsBankEnd"),
)


def reservations(table: SymbolTable) -> tuple[tuple[str, int, int], ...]:
    """Every run this build reserved, as ``(name, start, end)`` in ROM order.

    ``start`` is the tag's own first byte, :data:`RATS_TAG_SIZE` below the
    label, because what is unavailable is the tag and what it protects together.

    A pair only one half of which resolved is left out: the cartridge does not
    have that reservation, which is the ordinary answer for a build with the
    feature that makes it switched off.
    """
    found = []
    for start, end in RESERVATIONS:
        low, high = table.by_name.get(start), table.by_name.get(end)
        if low is not None and high is not None and high.addr > low.addr:
            found.append((start, low.addr - RATS_TAG_SIZE, high.addr))
    return tuple(sorted(found, key=lambda one: one[1]))


def vacated(table: SymbolTable) -> tuple[Symbol, ...]:
    """Every run this build labelled as one it left empty, in ROM order.

    The extent is not here: a label says where a run begins and the ROM map
    says how long the placement it emptied was, so joining the two is the
    caller's -- :func:`shiny_mushroom.memory_map.memory_map` is the one that
    does it.
    """
    return tuple(
        symbol for symbol in table.by_addr if symbol.name.startswith(VACATED_PREFIX)
    )
