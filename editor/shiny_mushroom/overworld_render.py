"""The world map's document bytes as :class:`~shiny_mushroom.raster.Raster`
pixels, and the repaint runs an edit costs to redraw.

The same machinery a level is drawn with, over the overworld's inputs. Layer
1 is Map16 through the overworld's own definition table, which is exactly
what :class:`~shiny_mushroom.level.Blocks` does given a snapshot whose
``definition`` answers from that table. Layer 2 is the part a level renderer
cannot do: a raw 8x8 tilemap, four tiles behind each cell, composed under
Layer 1 through its transparent pixels.

**The composition is an approximation, stated:** on hardware Layer 2 is on
the subscreen and reaches the picture through colour *addition* wherever the
main screen shows backdrop. Adding onto a black backdrop is the identity, so
everywhere the backdrop is black this picture is exact; over a non-black
backdrop the real console would show layer-2-plus-backdrop where this shows
layer 2 alone. For an editor's picture that is the right trade against
emulating per-pixel screen math.

The one module of the overworld model that imports :mod:`shiny_mushroom.level`;
the ui side turns these rasters into images
(:mod:`shiny_mushroom.ui.overworld_picture`).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache
from typing import TYPE_CHECKING

from shiny_mushroom.level import Blocks, changed_offsets, over_holes
from shiny_mushroom.level_geometry import BLOCK, TILE
from shiny_mushroom.overworld_geometry import (
    COLUMNS,
    PAGE_ROWS,
    ROWS,
    SHEET_6X6_SIZE,
    TILE_COUNT,
    block_side,
    cell_at,
    cell_index,
    layer2_word,
    sheet_block_count,
    sheet_blocks,
    sheet_grid,
    sheet_offset,
    sheet_tile,
)
from shiny_mushroom.palettes import snes_color
from shiny_mushroom.raster import Raster

if TYPE_CHECKING:
    from shiny_mushroom.overworld import WorldMap
    from shiny_mushroom.overworld_snapshot import OverworldSnapshot


def world_blocks(snapshot: OverworldSnapshot) -> Blocks:
    """The tile/block cache the map is drawn out of.

    :class:`~shiny_mushroom.level.Blocks` only reads ``definition``, ``vram``,
    ``cgram`` and ``back_area_color``, all of which an overworld snapshot
    answers -- so the level's whole decoding pipeline is reused unchanged.
    Build one per snapshot and hand it to every call that draws, or let each
    call build its own and merely repeat some decoding.
    """
    return Blocks(snapshot)


@dataclass(frozen=True)
class WorldPainters:
    """The two block caches one world picture is drawn from.

    The picture stacks two pages, and the game colours them independently:
    the main map is only ever shown under its own palette, while the shared
    submap area is drawn by each submap in turn under that submap's. So the
    pages get a cache each -- ``main`` for the top page, ``submap`` for the
    bottom -- and framing a submap recolours the bottom page alone, which is
    both what the console shows and half the pixels to redraw.

    The two are the same object while the main map is framed, so drawing one
    palette costs exactly what drawing one palette used to.
    """

    main: Blocks
    submap: Blocks

    def page(self, row: int) -> Blocks:
        """Whichever cache draws cell row ``row``."""
        return self.submap if row >= PAGE_ROWS else self.main


def _painters(
    painter: Blocks | WorldPainters | None, snapshot: OverworldSnapshot
) -> WorldPainters:
    """``painter`` as a pair, whichever of the two it was given as.

    A bare :class:`~shiny_mushroom.level.Blocks` -- what a caller with one
    palette in mind hands over, tests included -- draws both pages, which is
    the behaviour there was before the pages were split.
    """
    if isinstance(painter, WorldPainters):
        return painter
    blocks = painter if painter is not None else Blocks(snapshot)
    return WorldPainters(blocks, blocks)


def _cell_rows(
    snapshot: OverworldSnapshot,
    blocks: Blocks,
    tiles: bytes,
    layer2: bytes,
    index: int,
    show_layer1: bool = True,
    show_layer2: bool = True,
) -> tuple[bytes, ...]:
    """One cell of the composited picture, as sixteen rows of RGB.

    The two ``show_`` flags are the editor's layer toggles: a hidden Layer 2
    leaves the backdrop in Layer 1's transparent pixels, exactly what the
    console shows with the layer disabled, and a hidden Layer 1 is the
    background alone.
    """
    if show_layer1:
        drawn = blocks.rows(tiles[index])
        holes = blocks.holes(tiles[index])
        if not show_layer2 or not any(holes):
            return drawn
    elif not show_layer2:
        row = snes_color(snapshot.back_area_color) * BLOCK
        return (row,) * BLOCK

    x, y = cell_at(index)
    submap_area = y >= PAGE_ROWS
    tx, ty = x * 2, (y % PAGE_ROWS) * 2
    quarters = [
        blocks.tile_rows(layer2_word(layer2, tx + dx, ty + dy, submap_area))
        for dy in range(2)
        for dx in range(2)
    ]
    rows = [bytearray(quarters[0][r] + quarters[1][r]) for r in range(TILE)] + [
        bytearray(quarters[2][r] + quarters[3][r]) for r in range(TILE)
    ]
    if show_layer1:
        over_holes(rows, drawn, holes)
    return tuple(bytes(line) for line in rows)


def render_world(
    snapshot: OverworldSnapshot,
    tiles: bytes,
    layer2: bytes | None = None,
    painter: Blocks | WorldPainters | None = None,
    show_layer1: bool = True,
    show_layer2: bool = True,
) -> Raster:
    """The whole map, 512 x 1024: the main map atop the shared submap area.

    ``tiles`` -- and ``layer2``, when the document carries one -- are the
    document's rather than the snapshot's, because the picture follows the
    edit and the snapshot is what was captured. ``layer2=None`` falls back to
    the capture's, which is what a phase-one document shows. The ``show_``
    flags hide a layer -- see :func:`_cell_rows`.

    ``painter`` may be a :class:`WorldPainters` pair, which draws each page
    under its own palette; one :class:`~shiny_mushroom.level.Blocks` draws
    both pages under the one it holds.
    """
    painters = _painters(painter, snapshot)
    behind = layer2 if layer2 is not None else snapshot.layer2
    lines: list[bytes] = []
    for y in range(ROWS):
        blocks = painters.page(y)
        drawn = [
            _cell_rows(
                snapshot,
                blocks,
                tiles,
                behind,
                cell_index(x, y),
                show_layer1,
                show_layer2,
            )
            for x in range(COLUMNS)
        ]
        lines.extend(b"".join(cell[r] for cell in drawn) for r in range(BLOCK))
    return Raster(COLUMNS * BLOCK, ROWS * BLOCK, b"".join(lines))


@lru_cache(maxsize=1)
def submap_page_cells() -> tuple[int, ...]:
    """Every cell of the shared submap page, in render order.

    What a palette pick repaints: the main map's page is drawn under palette
    0 whatever is framed, so a pick cannot move a pixel above this band and
    :func:`world_runs` over it lands exactly what a whole
    :func:`render_world` would have.
    """
    return tuple(
        cell_index(x, y) for y in range(PAGE_ROWS, ROWS) for x in range(COLUMNS)
    )


def world_runs(
    snapshot: OverworldSnapshot,
    tiles: bytes,
    cells: Iterable[int],
    layer2: bytes | None = None,
    painter: Blocks | WorldPainters | None = None,
    show_layer1: bool = True,
    show_layer2: bool = True,
) -> tuple[tuple[int, bytes], ...]:
    """Just these cells, as ``(offset, pixels)`` runs into the whole map's
    picture -- sixteen runs per cell, the shape
    :meth:`~shiny_mushroom.ui.picture.Picture.repaint` takes.

    What an edit costs to draw: a placement changes a handful of cells, and
    repainting those beats re-rendering half a megabyte of picture. The
    ``show_`` flags -- and the painter, which decides each cell's palette by
    the page it sits on -- must match the render the repaint lands on.
    """
    painters = _painters(painter, snapshot)
    behind = layer2 if layer2 is not None else snapshot.layer2
    stride = COLUMNS * BLOCK * 3
    runs = []
    for index in cells:
        x, y = cell_at(index)
        rows = _cell_rows(
            snapshot, painters.page(y), tiles, behind, index, show_layer1, show_layer2
        )
        start = y * BLOCK * stride + x * BLOCK * 3
        runs.extend((start + r * stride, rows[r]) for r in range(BLOCK))
    return tuple(runs)


def changed_cells(before: bytes, after: bytes) -> list[int]:
    """Which cells two tilemaps disagree about -- what to hand
    :func:`world_runs` after an edit. One Map16 number a cell, so the tilemap's
    byte offsets are its cells."""
    return changed_offsets(before, after)


def changed_layer2(before: bytes, after: bytes) -> list[int]:
    """Which Layer 2 entries two buffers disagree about, as entry indices --
    :func:`changed_cells`' diff, over the two bytes an entry holds."""
    return sorted({offset // 2 for offset in changed_offsets(before, after)})


def changed_sheet_bytes(before: bytes, after: bytes) -> list[int]:
    """Which sheet offsets two stamp sheet parts disagree about. Byte-shaped like
    :func:`changed_cells`; call it for the sheets and the properties and
    union the answers."""
    return changed_cells(before, after)


def tile_thumbnails(
    snapshot: OverworldSnapshot, painter: Blocks | None = None
) -> list[Raster]:
    """Every defined overworld tile as its own 16x16 raster, in tile order --
    what the palette dock shows. Transparency renders as the backdrop, which
    is what the tile would show placed over nothing."""
    blocks = painter if painter is not None else Blocks(snapshot)
    return [
        Raster(BLOCK, BLOCK, b"".join(blocks.rows(number)))
        for number in range(TILE_COUNT)
    ]


def layer2_thumbnails(
    snapshot: OverworldSnapshot,
    words: Iterable[int],
    painter: Blocks | None = None,
) -> list[Raster]:
    """Each 16-bit Layer 2 entry as its own 8x8 raster, in the given order --
    what the palette dock's Layer 2 tab shows.

    An entry, not a bare tile number: the palette row, the flips and the
    priority bit are all in the word, so the caller composes the attributes
    it is offering and the thumbnail is exactly what a placement would draw.
    """
    blocks = painter if painter is not None else Blocks(snapshot)
    return [Raster(TILE, TILE, b"".join(blocks.tile_rows(word))) for word in words]


# -- the stamp sheets as pictures ---------------------------------------------


def sheet_block_raster(document: WorldMap, sheet: int, painter: Blocks) -> Raster:
    """One sheet block as a raster, from its start offset ``sheet`` -- drawn
    from the document's sheet and properties bytes, so an edited sheet block
    previews as it would show."""
    side = block_side(sheet)
    tiles = [
        painter.tile_rows(document.sheet_word(sheet + within))
        for within in range(side * side)
    ]
    pixels = bytearray()
    for row in range(side):
        for py in range(TILE):
            for column in range(side):
                pixels += tiles[row * side + column][py]
    return Raster(side * TILE, side * TILE, bytes(pixels))


def sheet_block_thumbnails(
    document: WorldMap,
    snapshot: OverworldSnapshot,
    *,
    small: bool,
    painter: Blocks | None = None,
) -> list[Raster]:
    """Every sheet block of one stamp sheet as its own raster, in order --
    what the palette dock's stamp tabs show: the 2x2 sheet's 256 blocks, or
    the 6x6 sheet's 64."""
    blocks = painter if painter is not None else Blocks(snapshot)
    base = SHEET_6X6_SIZE if small else 0
    stride = 4 if small else 36
    return [
        sheet_block_raster(document, base + block * stride, blocks)
        for block in range(sheet_block_count(small=small))
    ]


def render_sheet(
    document: WorldMap,
    snapshot: OverworldSnapshot,
    *,
    small: bool,
    painter: Blocks | None = None,
) -> Raster:
    """One whole stamp sheet as a picture, drawn from the document's own
    bytes -- what the sheet editor puts on the canvas.

    No layers and no backdrop: a sheet entry is a bare tilemap word, and a
    transparent char draws exactly the transparent colour the block would
    show stamped over nothing, which is the honest picture of the byte.
    """
    blocks = painter if painter is not None else Blocks(snapshot)
    across, down, side = sheet_blocks(small=small)
    columns, rows = across * side, down * side
    lines: list[bytes] = []
    for ty in range(rows):
        by, row = divmod(ty, side)
        drawn = [
            blocks.tile_rows(
                document.sheet_word(
                    sheet_offset(by * across + tx // side, row, tx % side, small=small)
                )
            )
            for tx in range(columns)
        ]
        lines.extend(b"".join(tile[r] for tile in drawn) for r in range(TILE))
    return Raster(columns * TILE, rows * TILE, b"".join(lines))


def sheet_runs(
    document: WorldMap,
    snapshot: OverworldSnapshot,
    offsets: Iterable[int],
    *,
    small: bool,
    painter: Blocks | None = None,
) -> tuple[tuple[int, bytes], ...]:
    """Just these offsets, as ``(offset, pixels)`` runs into that sheet's
    whole picture -- eight runs a tile, what :func:`render_sheet` costs to
    keep up to date after an edit.

    Offsets belonging to the *other* sheet are skipped rather than refused:
    an edit spanning both is one document change, and each picture repaints
    the half that is its own.
    """
    blocks = painter if painter is not None else Blocks(snapshot)
    columns, _rows = sheet_grid(small=small)
    stride = columns * TILE * 3
    runs = []
    for offset in offsets:
        if (offset >= SHEET_6X6_SIZE) is not small:
            continue
        tx, ty = sheet_tile(offset)
        tile = blocks.tile_rows(document.sheet_word(offset))
        start = ty * TILE * stride + tx * TILE * 3
        runs.extend((start + r * stride, tile[r]) for r in range(TILE))
    return tuple(runs)
