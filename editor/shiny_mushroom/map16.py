"""The Map16 tables as a document: read overlay-first, edited in memory, saved
as the ``.bin`` files the bank includes, and previewed as a byte patch.

**A Map16 tile is eight bytes and nothing else.** Four SNES tilemap words in
the order upper-left, lower-left, upper-right, lower-right, each
``vhopppcc cccccccc`` -- Y flip, X flip, priority, palette, ten bits of tile
number -- copied to the PPU tilemap verbatim
([map16.md](../../docs/smw/map16.md)). The word's layout is
:mod:`shiny_mushroom.tilemap_word`'s; here a tile is its bytes.

**A table is its own file, and the file is the editable form.**
``smw/src/SMW/GFX/Map16/<name>.bin`` are plain ``incbin``\\ s in
``Banks/Bank0D.asm``, so a copy in the overlay *is* the edit -- no codec, no
feature, no pointer to rewrite. Which file holds a tile under a tileset is
:func:`smw_tools.map16.table_offset`; this module adds only what an editor
needs on top of it: the files loaded overlay-first, a held copy to edit, the
difference against the disassembly's own (what a save leaves in the overlay),
and the patch that shows the held tables over a cartridge image.

**The game reads the definitions off the cartridge every time it builds a
column.** ``SMW_InitializeMap16Pointers`` copies nothing but 512 16-bit
pointers into ``$7E0FBE``; the column builders read the eight bytes through
``[pointer]`` with bank ``$0D`` in the pointer's bank byte
(``LDY.b #SMW_Map16Data_Main>>16``, ``Banks/Bank05.asm``). So a patch over the
image is the whole preview: a level loaded after it shows the edit, and so does
any column scrolled in after it, with nothing to reload.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from smw_tools.map16 import DEF_SIZE, TILESET_RUNS, TILESET_TABLES, table_offset

if TYPE_CHECKING:
    from shiny_mushroom.addresses import Addresses
    from smw_tools.symbols import SymbolTable


class Map16Error(ValueError):
    """A table the wrong size, a field out of range, or a file not loaded."""


#: Where the tables live, relative to the disassembly's game folder.
DIRECTORY = Path("GFX/Map16")

#: How many Map16 tiles a tileset resolves; each is ``DEF_SIZE`` bytes.
TILE_COUNT = 0x200
TILESET_COUNT = len(TILESET_TABLES)


@dataclass(frozen=True)
class Run:
    """One placed run of table files: the label the run's first byte carries,
    where the stock build puts it, and the files it includes back to back."""

    label: str
    address: int
    files: tuple[str, ...]


#: The five runs ``Banks/Bank0D.asm`` places, in bank order. The addresses are
#: the ROM maps' own (``%DATATABLE_RT0n_SMW_Map16Data($0Dxxxx)`` in every
#: ``RomMap/ROM_Map_SMW_*.asm``), and every built symbol file agrees with them
#: -- ``test_map16_model.py`` pins that. Each run's files follow one another with
#: nothing between, so a file's address is the run's plus the sizes before it.
#:
#: ``Castle`` stands for whichever castle file the target includes: the PAL
#: rev 1 build reads ``Castle_PALRev1.bin`` at the same address, see
#: :func:`castle_file`.
RUNS: tuple[Run, ...] = (
    Run(
        "SMW_Map16Data_Global",
        0x0D8000,
        (
            "Global",
            "GreenPipes",
            "Global2",
            "SlopedPipeTiles",
            "VariableColorPipes",
            "YellowPipes",
            "PurplePipes",
            "Grassland",
            "Backgrounds",
        ),
    ),
    Run("SMW_Map16Data_Castle", 0x0DBC00, ("Castle", "Castle_Rest")),
    Run("SMW_Map16Data_Rope", 0x0DC800, ("Rope",)),
    Run("SMW_Map16Data_Underground", 0x0DD400, ("Underground",)),
    Run("SMW_Map16Data_GhostHouse", 0x0DE300, ("GhostHouse",)),
)

#: The two files that can stand at the castle run's first slot.
CASTLE_FILES = ("Castle", "Castle_PALRev1")

#: Every table file, by name, in bank order -- the PAL rev 1 castle beside the
#: file it replaces.
FILES: tuple[str, ...] = tuple(
    included
    for run in RUNS
    for name in run.files
    for included in (CASTLE_FILES if name == "Castle" else (name,))
)

#: The framework's ``ROMID`` for PAL rev 1 -- the one target whose
#: ``ver_is_pal_rev1`` conditional includes the other castle file.
_PAL_REV1_ROMID = "SMW_E2"


def castle_file(romid: str) -> str:
    """Which castle file a target's build includes at ``$0DBC00``, from the
    framework's own name for the target (:attr:`BuildTarget.romid`)."""
    return "Castle_PALRev1" if romid == _PAL_REV1_ROMID else "Castle"


def file_of(tile: int, tileset: int, castle: str = "Castle") -> tuple[str, int]:
    """Which file defines ``tile`` under ``tileset``, and the byte offset of
    its eight bytes there -- :func:`smw_tools.map16.table_offset` with the
    target's castle file substituted. The module-level spelling, for a reader
    holding file bytes rather than a whole :class:`Map16Tables`."""
    try:
        name, at = table_offset(tile, tileset)
    except ValueError as error:
        raise Map16Error(str(error)) from error
    return (castle if name == "Castle" else name), at


def is_shared(tile: int) -> bool:
    """Whether every tileset draws ``tile`` from the same bytes.

    The bitmask split and nothing else: ``$073``-``$0FF``, ``$107``-``$110``
    and ``$153``-``$16D`` are each tileset's own, everything else is one
    table for all fifteen. Tilesets 0 and 7 repoint eight shared numbers at
    ``SlopedPipeTiles`` at level load; those still answer shared here, because
    the override is the tileset's, not the table's -- :meth:`Map16Tables.file_of`
    is where it shows.
    """
    if not 0 <= tile < TILE_COUNT:
        raise Map16Error(f"Map16 tile {tile:#05x} is outside $000-$1FF")
    return not any(start <= tile < stop for start, stop in TILESET_RUNS)


# -- the tables ---------------------------------------------------------------


class Map16Tables:
    """Every table file, held for editing.

    Two copies of each file are kept apart on purpose. **Held** is what the
    editor changes -- read in as the overlay's copy where the project has one,
    the disassembly's otherwise, which is the build's own rule. **Stock** is
    always the disassembly's own, and the difference against it is what a
    save leaves in the overlay: a file edited back to stock is deleted from
    the overlay rather than kept as a copy, so the overlay stays the diff.
    What a save has to *write* is decided against the overlay's files at the
    moment of saving (:meth:`~shiny_mushroom.project.Project.save_map16`),
    not remembered here.

    Which castle file is held under the name ``Castle`` is the target's
    business (:func:`castle_file`); the other one is loaded too, so a project
    that changes target keeps both.
    """

    def __init__(
        self,
        held: Mapping[str, bytes],
        stock: Mapping[str, bytes],
        *,
        castle: str = "Castle",
    ) -> None:
        if castle not in CASTLE_FILES:
            raise Map16Error(f"{castle!r} is not a castle table")
        missing = [name for name in FILES if name not in held or name not in stock]
        if missing:
            raise Map16Error(f"table(s) not loaded: {', '.join(missing)}")
        for name in FILES:
            if len(held[name]) != len(stock[name]):
                raise Map16Error(
                    f"{name}.bin is {len(held[name]):#x} bytes, "
                    f"not {len(stock[name]):#x}"
                )
        self.castle = castle
        self._stock = {name: bytes(stock[name]) for name in FILES}
        self._held = {name: bytearray(held[name]) for name in FILES}

    @classmethod
    def load(
        cls, base: Path, overlay: Path | None = None, *, castle: str = "Castle"
    ) -> Map16Tables:
        """Read every table out of ``base`` (the disassembly's game folder),
        taking ``overlay``'s copy of a file over it wherever one exists --
        the same rule the build applies when it lays the overlay over the tree.
        """
        stock: dict[str, bytes] = {}
        held: dict[str, bytes] = {}
        for name in FILES:
            relative = DIRECTORY / f"{name}.bin"
            stock[name] = (base / relative).read_bytes()
            shadow = None if overlay is None else overlay / relative
            held[name] = (
                shadow.read_bytes()
                if shadow is not None and shadow.is_file()
                else stock[name]
            )
        return cls(held, stock, castle=castle)

    # -- by tile ------------------------------------------------------------

    def file_of(self, tile: int, tileset: int) -> tuple[str, int]:
        """Which held file defines ``tile`` under ``tileset``, and the byte
        offset of its eight bytes there -- :func:`file_of` under this
        target's castle file."""
        return file_of(tile, tileset, self.castle)

    def raw(self, tile: int, tileset: int) -> bytes:
        """``tile``'s eight held bytes under ``tileset``."""
        name, at = self.file_of(tile, tileset)
        return bytes(self._held[name][at : at + DEF_SIZE])

    # -- by file ------------------------------------------------------------

    def file(self, name: str) -> bytes:
        """The held bytes of one table."""
        return bytes(self._held[name])

    def set_file(self, name: str, data: bytes) -> None:
        """Replace one table whole -- how the pipe Map16 tiles, which no
        Map16 number reaches, are edited."""
        if name not in self._held:
            raise Map16Error(f"no Map16 table called {name!r}")
        if len(data) != len(self._stock[name]):
            raise Map16Error(
                f"{name}.bin is {len(self._stock[name]):#x} bytes, not {len(data):#x}"
            )
        self._held[name][:] = data

    @property
    def edited(self) -> tuple[str, ...]:
        """Every table that differs from the disassembly's -- what a save
        leaves in the overlay."""
        return tuple(name for name in FILES if self._held[name] != self._stock[name])

    def mark_saved(self) -> None:
        """A save leaves the held tables as they are: nothing here measures
        from the last save, so there is nothing to record."""

    # -- over a cartridge ------------------------------------------------------

    def addresses(self, symbols: SymbolTable | None = None) -> dict[str, int]:
        """Where each included file starts in the cartridge, as a CPU address.

        Each run's first byte carries a label, and a symbol file -- the
        assembler's record of the very image being patched -- says where that
        build put it; without one the stock placement is read, which every
        shipped target and every base's build agree on today. The files inside
        a run follow one another, so the rest is the stock sizes added up.
        The castle file that is not this target's has no address at all.
        """
        out: dict[str, int] = {}
        for run in RUNS:
            found = None if symbols is None else symbols.by_name.get(run.label)
            at = run.address if found is None else found.addr
            for name in run.files:
                held = self.castle if name == "Castle" else name
                out[held] = at
                at += len(self._stock[held])
        return out

    def patches(
        self,
        rom: bytes,
        where: Addresses,
        symbols: SymbolTable | None = None,
    ) -> dict[int, bytes]:
        """The held tables over ``rom``, as ``{image offset: bytes}`` -- one
        entry per included file whose bytes the image does not already hold.

        Every file is the size the disassembly ships, so each patch is
        in-place and moves nothing. Measured against the image rather than
        against stock, so a file put back to stock after a build that carried
        an edit is patched back too. An image too short to hold a file gets no
        patch for it: that is not a cartridge these addresses mean anything
        in, and the honest answer is nothing rather than a write off its end.
        """
        out: dict[int, bytes] = {}
        for name, address in self.addresses(symbols).items():
            held = bytes(self._held[name])
            at = where.offset(address)
            if len(rom) < at + len(held):
                continue
            if rom[at : at + len(held)] != held:
                out[at] = held
        return out
