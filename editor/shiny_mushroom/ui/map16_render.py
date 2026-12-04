"""The Map16 editor's pictures: the sheet of 512 blocks, one block, and the
level's VRAM under a palette row.

Kept apart from the mode (:mod:`shiny_mushroom.ui.map16_mode`) because a
raster is not a window: what these need is a snapshot's VRAM and CGRAM and a
way of reading a definition, so they can be built -- and read back pixel by
pixel -- with no editor around them.

**The definitions come from the tables being edited, not from the capture.**
:class:`~shiny_mushroom.level.Blocks` reads a snapshot; :class:`Viewed` is a
snapshot whose definitions are somebody else's, which is what lets an edit in
hand be drawn before it is saved.

**A sheet is redrawn a block at a time where one block moved.** Rendering all
512 is ~17 ms, which is a keystroke's worth of lag on a spin box that steps;
:func:`blit_block` paints the one block that changed into the sheet already
on screen.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from PySide6.QtGui import QImage, QPainter

from shiny_mushroom.level import Blocks
from shiny_mushroom.level_geometry import BLOCK, TILE
from shiny_mushroom.level_graphics import ANIMATED_TILES, SLOT_WORDS
from shiny_mushroom.level_snapshot import LevelSnapshot
from shiny_mushroom.map16 import TILE_COUNT
from shiny_mushroom.raster import Raster
from shiny_mushroom.ui.render import raster_to_image

#: The sheet's shape: sixteen blocks a row, as Lunar Magic pages them.
SHEET_COLUMNS = 16
#: The picker's: sixteen 8x8 tiles a row, 1024 of them in a level's VRAM.
PICKER_COLUMNS = 16
VRAM_TILES = 0x400

#: Words of VRAM one 4bpp char takes: the picker's char ``n`` starts at word
#: ``n * CHAR_WORDS``, which is how a slot's tile numbers become chars.
CHAR_WORDS = TILE * 2

#: The picker's chars a level's animated tiles own -- the four layer slots'
#: :data:`~shiny_mushroom.level_graphics.ANIMATED_TILES` as char numbers.
#: What the capture holds there is one frame of ``GFX33``'s animation, and
#: no tileset's file can put anything else there; the picker hatches them
#: so a reader knows a char drawn from one will animate rather than stay.
ANIMATED_CHARS: frozenset[int] = frozenset(
    SLOT_WORDS[slot] // CHAR_WORDS + tile
    for slot, tiles in enumerate(ANIMATED_TILES)
    for tile in tiles
    if SLOT_WORDS[slot] // CHAR_WORDS + tile < VRAM_TILES
)


def tilemap_chars(compact: bool) -> frozenset[int]:
    """The picker's chars that are a tilemap rather than tiles: VRAM words
    ``$2000``-``$3FFF``, the two layer tilemaps, in a level laid out the
    stock way, and only ``$3000``-``$3FFF`` in a compact one, whose
    ``$2000``-``$2FFF`` are BG2's and BG3's tiles
    (``docs/smw/compact-levels.md``). The picker hatches them as it does the
    animated tiles: a char drawn from one is a picture of tilemap words."""
    first = (0x3000 if compact else 0x2000) // CHAR_WORDS
    return frozenset(range(first, VRAM_TILES))


class Viewed:
    """A snapshot whose definitions are the held tables' -- what
    :class:`~shiny_mushroom.level.Blocks` reads: ``definition``, ``vram``,
    ``cgram`` and ``back_area_color`` -- and whether that VRAM is laid out
    compactly, for the picker (:func:`tilemap_chars`)."""

    def __init__(
        self, snapshot: LevelSnapshot, definition: Callable[[int], bytes]
    ) -> None:
        self.vram = snapshot.vram
        self.compact = snapshot.compact
        self.cgram = snapshot.cgram
        self.back_area_color = snapshot.back_area_color
        self.definition = definition
        self.layer2_definition = definition


def grid_raster(
    columns: int, side: int, count: int, rows_of: Callable[[int], Sequence[bytes]]
) -> Raster:
    """``count`` cells of ``side`` pixels, ``columns`` to a row, as one
    raster -- each cell's scanlines answered by ``rows_of(index)`` and joined
    by :meth:`Raster.from_grid`."""
    cells = [rows_of(index) for index in range(count // columns * columns)]
    return Raster.from_grid(cells, columns, side)


def sheet_image(viewed: Viewed, tiles: int = TILE_COUNT) -> QImage:
    """The whole tileset: ``tiles`` blocks -- :data:`TILE_COUNT` for the
    tables, the custom tiles' four pages for their sheet --
    :data:`SHEET_COLUMNS` to a row, drawn from block 0 up."""
    return raster_to_image(
        grid_raster(SHEET_COLUMNS, BLOCK, tiles, Blocks(viewed).rows)
    )


def blit_block(sheet: QImage, viewed: Viewed, tile: int) -> None:
    """Redraw ``tile`` where it sits in ``sheet``, leaving the other 511
    blocks alone -- what an edit to one definition costs."""
    rows = Blocks(viewed).rows(tile)
    block = raster_to_image(Raster(BLOCK, BLOCK, b"".join(rows)))
    painter = QPainter(sheet)
    painter.drawImage(
        tile % SHEET_COLUMNS * BLOCK, tile // SHEET_COLUMNS * BLOCK, block
    )
    painter.end()


def picker_image(viewed: Viewed, attributes: int) -> QImage:
    """The level's whole VRAM as 8x8 tiles under one set of attributes --
    :data:`VRAM_TILES` of them, :data:`PICKER_COLUMNS` to a row.

    ``attributes`` is a Layer 2 word with char zero: the palette row and
    the flips the hand is arming, so each char shows as a click would lay
    it -- the world map's Layer 2 tab's rule.
    """
    blocks = Blocks(viewed)
    return raster_to_image(
        grid_raster(
            PICKER_COLUMNS,
            TILE,
            VRAM_TILES,
            lambda char: blocks.tile_rows(char | attributes),
        )
    )


__all__ = [
    "ANIMATED_CHARS",
    "CHAR_WORDS",
    "PICKER_COLUMNS",
    "SHEET_COLUMNS",
    "VRAM_TILES",
    "Viewed",
    "blit_block",
    "grid_raster",
    "picker_image",
    "sheet_image",
    "tilemap_chars",
]
