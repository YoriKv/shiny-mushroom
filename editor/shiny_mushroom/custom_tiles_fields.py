"""What the custom tiles sheet's selections offer the properties panel.

The Map16 tables' two records (:mod:`shiny_mushroom.map16_fields`) over the
container instead of the table files: a :class:`CustomCellsEntry` is one or
many 8x8 cells of a custom page, each an SNES tilemap word edited with the
same field set the tables' cells get -- :func:`~shiny_mushroom.map16_fields.cell_fields`
reads and writes a record through ``uniform`` and ``with_bits`` and nothing
else, so it takes this one as readily -- and a :class:`CustomTilesEntry` is
one or many 16x16 tiles, which is where the container has something the
tables do not: an **acts-like** word for every foreground tile, edited here.

Both records hold the container's bytes rather than a document object: a
field write answers a new record over new bytes, and the sheet commits the
answer onto its history.

The sheet shows the stock two pages above a custom one. A stock tile's
**definition** is the Map16 tables' and is read out here, never written --
the tables sheet is where it changes -- and a stock **cell** is a
:class:`StockCellsEntry`, saying everything a custom one does, char to
priority, through :func:`~shiny_mushroom.map16_fields.shown_cell_fields`.
A stock tile's **acts-like word** is the container's, the identity until
somebody sets it, and is edited here like a custom tile's: Lunar Magic looks
pages 0 and 1 up too.

Qt-free, like every module a document lives in.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace

from shiny_mushroom import custom_tiles
from shiny_mushroom.fields import (
    EditableWordCells,
    Field,
    Number,
    Readout,
    WordCells,
    readout,
    uniform,
    uniform_text,
)
from shiny_mushroom.map16_fields import shown_cell_fields


@dataclass(frozen=True)
class CustomCellsEntry(EditableWordCells):
    """One or many 8x8 cells under edit, keyed by ``(tile, quadrant)``."""

    container: bytes
    keys: frozenset[tuple[int, int]] = frozenset()

    def _word(self, key: tuple[int, int]) -> int:
        return custom_tiles.word_of(self.container, *key)

    def _with_words(self, changes: dict[tuple[int, int], int]) -> CustomCellsEntry:
        return replace(self, container=custom_tiles.with_words(self.container, changes))


@dataclass(frozen=True)
class CustomTilesEntry:
    """One or many Map16 tiles under edit, keyed by tile number: custom tiles
    and stock ones alike, since every foreground tile has an acts-like word
    in the container. A stock tile's definition is the Map16 tables',
    answered by ``stock_of`` and never written here."""

    container: bytes
    keys: frozenset[int] = frozenset()
    stock_of: Callable[[int], bytes] | None = None

    def acts_like(self) -> int:
        """The acts-like word every key holds, or :data:`MIXED`."""
        return uniform(
            custom_tiles.acts_like_of(self.container, tile) for tile in self.keys
        )

    def resolved(self) -> str:
        """Where every key's acts-like chain ends, and why, chained as the
        cartridge chains it -- or ``mixed``."""
        return uniform_text(
            custom_tiles.acts_like_chain(self.container, tile).said()
            for tile in self.keys
        )

    def with_acts_like(self, value: int) -> CustomTilesEntry:
        """This entry with every key acting like ``value``."""
        changes = dict.fromkeys(self.keys, value)
        return replace(
            self, container=custom_tiles.with_acts_likes(self.container, changes)
        )

    def _definition(self, tile: int) -> bytes:
        if custom_tiles.is_stock(tile) or custom_tiles.is_stock_background(tile):
            return b"" if self.stock_of is None else self.stock_of(tile)
        return custom_tiles.definition_of(self.container, tile)

    def definition(self) -> str:
        """The held bytes as hex, or ``mixed`` where the tiles differ."""
        return uniform_text(self._definition(tile).hex().upper() for tile in self.keys)

    @property
    def stock(self) -> bool:
        """Whether every key is a stock tile -- a foreground one, or one of
        the stock background table's."""
        return all(
            custom_tiles.is_stock(tile) or custom_tiles.is_stock_background(tile)
            for tile in self.keys
        )

    @property
    def background(self) -> bool:
        """Whether every key is a background tile, which has no acts-like
        word: the background is drawn and never collided with."""
        return all(tile >= custom_tiles.FIRST_BACKGROUND_TILE for tile in self.keys)


@dataclass(frozen=True)
class StockCellsEntry(WordCells):
    """One or many stock cells on the custom sheet, keyed by
    ``(tile, quadrant)``: their words read out, never written.

    :meth:`uniform` is the half of a cells record the field set reads
    through, so the cells of the stock pages say what a custom cell says --
    char, palette row, flips, priority -- with no ``with_bits`` to write
    them back.
    """

    definition_of: Callable[[int], bytes]
    keys: frozenset[tuple[int, int]] = frozenset()

    def _word(self, key: tuple[int, int]) -> int:
        tile, quadrant = key
        raw = self.definition_of(tile)
        return int.from_bytes(raw[quadrant * 2 : quadrant * 2 + 2], "little")


#: The Map16 tables' file the stock background table is.
BACKGROUNDS_FILE = "Backgrounds"


@dataclass(frozen=True)
class BackgroundTableCells(EditableWordCells):
    """One or many 8x8 cells of the stock background table, pages
    ``$80``-``$81``, keyed by ``(tile, quadrant)`` with the tile its place in
    the table, ``$000``-``$1FF``: written into the Map16 tables' document,
    whose ``Backgrounds`` file the table is."""

    files: Mapping[str, bytes]
    keys: frozenset[tuple[int, int]] = frozenset()

    def _word(self, key: tuple[int, int]) -> int:
        tile, quadrant = key
        at = tile * 8 + quadrant * 2
        return int.from_bytes(self.files[BACKGROUNDS_FILE][at : at + 2], "little")

    def _with_words(self, changes: dict[tuple[int, int], int]) -> BackgroundTableCells:
        return replace(self, files=backgrounds_with_words(self.files, changes))


def backgrounds_with_words(
    files: Mapping[str, bytes], changes: Mapping[tuple[int, int], int]
) -> Mapping[str, bytes]:
    """The Map16 tables' ``files`` with the stock background table's
    ``(tile, quadrant) -> word`` written in -- the same mapping back where
    nothing would change."""
    data = bytearray(files[BACKGROUNDS_FILE])
    for (tile, quadrant), word in changes.items():
        at = tile * 8 + quadrant * 2
        data[at : at + 2] = (word & 0xFFFF).to_bytes(2, "little")
    if bytes(data) == files[BACKGROUNDS_FILE]:
        return files
    return {**files, BACKGROUNDS_FILE: bytes(data)}


#: Where a stock tile is edited, for the hints the read-only rows carry.
STOCK_HINT = (
    "A stock tile, defined by the Map16 tables: pick a tileset row in the "
    "Sheet box to edit it there. Here it can be selected, copied and "
    "picked up onto a custom page."
)


def stock_cell_fields(entry: StockCellsEntry, hint: str = STOCK_HINT) -> list[Field]:
    """What a stock cell offers on the custom sheet: everything a custom
    cell says -- char, palette row, flips, priority and the raw word --
    read out and edited nowhere here, ``hint`` saying where it is."""
    return [
        # The raw word is the set's one readout, and carries where a stock
        # cell is edited; the rest keep the hints saying what they are.
        replace(found, hint=hint) if isinstance(found.kind, Readout) else found
        for found in shown_cell_fields(entry)
    ]


ACTS_HINT = (
    "The Map16 tile this one borrows its interaction from: a stock tile on "
    "page 0 or 1, or a custom tile, which the game follows on to its own. "
    "Every collision sees the tile the chain ends on."
)

STOCK_ACTS_HINT = (
    "A stock tile acts like itself until this says otherwise -- Lunar Magic "
    "looks pages 0 and 1 up too. Set it to another tile and every level's "
    "copy of this tile acts like that one; the cartridge then looks every "
    "stock tile up, which costs a little on every collision."
)


#: Why a background tile offers no acts-like word.
BACKGROUND_HINT = (
    "The eight held bytes: four tilemap words in storage order -- upper "
    "left, lower left, upper right, lower right. Switch to Cells (8x8) to "
    "edit them. A background tile has no acts-like word: a background is "
    "drawn and never collided with."
)

#: Where a stock background tile is edited, from the custom sheet.
STOCK_BACKGROUND_HINT = (
    "A tile of the stock background table, pages $80-$81: pick $80-$81 in "
    "the Page box to edit it. Here it can be selected, copied and picked up "
    "onto a background page."
)


def background_tile_fields(entry: CustomTilesEntry) -> list[Field]:
    """What one or many background tiles offer on the custom sheet: their
    definition whole, and no acts-like word."""
    return [
        readout(
            "Definition",
            lambda e: e.definition(),
            hint=STOCK_BACKGROUND_HINT if entry.stock else BACKGROUND_HINT,
        )
    ]


def custom_tile_fields(entry: CustomTilesEntry) -> list[Field]:
    """What one or many Map16 tiles offer on the custom sheet: the acts-like
    word, the chain it resolves to, and the definition whole -- its four
    words are edited at the cells grain on a custom page, and on a tileset's
    sheet for a stock one."""
    return [
        Field(
            key="acts-like",
            label="Acts like",
            kind=Number(0, custom_tiles.ACTS_LIKE_MAX, hexadecimal=True, digits=3),
            read=lambda e: e.acts_like(),
            write=lambda e, value: e.with_acts_like(value),
            hint=STOCK_ACTS_HINT if entry.stock else ACTS_HINT,
        ),
        readout(
            "Resolved",
            lambda e: e.resolved(),
            hint="Every tile the chain of acts-like words visits, and the stock "
            "tile it ends on. A chain that cycles or runs past eight lookups "
            "acts as the cement block $130; a tile of a page the cartridge "
            "does not hold acts as $025.",
        ),
        readout(
            "Definition",
            lambda e: e.definition(),
            hint=STOCK_HINT
            if entry.stock
            else "The eight held bytes: four tilemap words in storage order "
            "-- upper left, lower left, upper right, lower right. Switch "
            "to Cells (8x8) to edit them.",
        ),
    ]


__all__ = [
    "ACTS_HINT",
    "BACKGROUNDS_FILE",
    "BACKGROUND_HINT",
    "STOCK_BACKGROUND_HINT",
    "BackgroundTableCells",
    "background_tile_fields",
    "backgrounds_with_words",
    "STOCK_ACTS_HINT",
    "STOCK_HINT",
    "CustomCellsEntry",
    "CustomTilesEntry",
    "StockCellsEntry",
    "custom_tile_fields",
    "stock_cell_fields",
]
