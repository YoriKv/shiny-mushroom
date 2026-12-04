"""The world map's geometry: what the game's own addressing and tile tables
say about a position, with no document in hand.

**One index space covers both pages.** Indices ``$000-$3FF`` are the main map
and ``$400-$7FF`` are the *shared submap area*: all seven submaps live side by
side in one 512x512-pixel region, and which one the player "is on" only decides
where the camera looks. The editor therefore draws one picture, 32 cells wide
and 64 tall, main map on top -- a submap view is a viewport onto the bottom
half, never a different tilemap.

The game stores each page as four 16x16-cell quadrants (top-left, top-right,
bottom-left, bottom-right), which is why a cell's index is not ``y * 32 + x``:
:func:`cell_index` and :func:`cell_at` are the game's own bit-packing, and
everything position-shaped goes through them. Layer 2 is addressed the same
way in words (:func:`layer2_index`), and the event stamp sheets by sheet
block (:func:`sheet_at`).

**Translevels are derived, not stored.** At load the game scans the pristine
tilemap in index order, handing out a counter -- starting at 1 -- to every cell
holding a level tile (Map16 ``$56-$80``). Placing or removing a level tile
therefore renumbers every level after it, which is why
:func:`scan_translevels` is recomputed from the document rather than read once
from the cartridge: what the properties panel shows must be what the game will
do with the map as edited, not as shipped.

The document these facts describe is :class:`~shiny_mushroom.overworld.WorldMap`;
this module knows nothing of it, and every sibling of the overworld model
imports from here.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from functools import lru_cache

from shiny_mushroom.hexnum import hexspot
from shiny_mushroom.level_geometry import BLOCK

#: How many cells the Layer 1 tilemap holds: two 32x32 pages.
TILEMAP_SIZE = 0x800

#: The Layer 2 tilemap whole, as the document carries it: both maps' worth of
#: interleaved 8x8 entries -- even byte the tile number, odd the ``YXPCCCTT``
#: attributes -- in the arrangement :func:`layer2_word` documents.
LAYER2_SIZE = 0x4000

#: How many 8x8 entries that is -- the index space :func:`layer2_index`
#: speaks, and the length of each of the two compressed streams the buffer
#: de-interleaves into.
LAYER2_ENTRY_COUNT = 0x2000

#: The event stamp sheets, concatenated as the game addresses them: ``$900``
#: of 6x6 sheet blocks (36 bytes each, row-major), then ``$400`` of 2x2
#: sheet blocks (4 bytes each). One properties byte pairs with every sheet byte, at the
#: same offset.
SHEETS_SIZE = 0xD00
SHEET_6X6_SIZE = 0x900


def block_side(offset: int) -> int:
    """How many 8x8 tiles a side the sheet block starting at ``offset`` is:
    six below the ``$900`` boundary, two at or past it -- the one fact the
    game reads off a sheet offset's side of that boundary."""
    return 2 if offset >= SHEET_6X6_SIZE else 6


#: The map in cells: 32 across, and two 32-row pages stacked.
COLUMNS = 32
ROWS = 64
PAGE_ROWS = 32

#: The Map16 numbers the translevel scan counts as "a level lives here".
#: ``$80`` is the last enterable one; ``$81`` up are decorations again.
FIRST_LEVEL_TILE = 0x56
LAST_LEVEL_TILE = 0x80

#: How many Map16 tiles the overworld defines -- the length of its definition
#: table, ``$00-$C0``. The tilemap byte could name up to ``$FF``; past this,
#: there is no definition to draw.
TILE_COUNT = 0xC1

#: Translevels above this belong to the submap area, and a level number is
#: derived differently there -- see :func:`level_number`.
LAST_MAIN_MAP_TRANSLEVEL = 0x24

#: The seven maps, in the game's own submap order.
SUBMAP_NAMES = (
    "Main map",
    "Yoshi's Island",
    "Vanilla Dome",
    "Forest of Illusion",
    "Valley of Bowser",
    "Special World",
    "Star World",
)


# -- what the walker does with a Layer 1 tile ---------------------------------
#
# The game classifies tiles by number, in ``SMW_SharedOverworldPathTables``
# and the overworld processes of Bank04. Restated here as editor metadata --
# the overlays and the properties panel read it, nothing edits it:
#
# - ``$01-$51`` are **path tiles**. Per tile, ``DATA_049FEB`` holds the
#   walking pose (horizontal, vertical, the two swimming poses, climbing)
#   and ``DATA_049EA7`` how far the player moves crossing it -- the step
#   pair below, which is what draws a diagonal path as a diagonal.
# - ``$56-$80`` are the **level tiles** the translevel scan counts, with
#   three special numbers: ``$5B`` warps as a pipe, ``$5F`` as a star, and
#   ``$6A-$6D`` and ``$80`` stand the player swimming.
# - ``$81`` is the destroyed castle (enterable with L+R outside Japan) and
#   ``$82`` the unused second pipe; ``$83`` up block the walker entirely.
# - Stepping onto a tile in :data:`MAP_EXIT_TILES` walks the player off to
#   another map -- ``DATA_049426``, Lunar Magic's "exit level tiles".


class TileFunction(Enum):
    """What the walking engine does with a Layer 1 tile the player is on.
    Values are the words the properties panel shows."""

    NONE = "decoration"
    PATH = "path"
    WATER_PATH = "water path"
    CLIMB = "climbing path"
    LEVEL = "level"
    WATER_LEVEL = "water level"
    STAR_WARP = "star warp"
    PIPE_WARP = "pipe warp"
    DESTROYED_CASTLE = "destroyed castle"


#: The walking pose per path tile ``$01-$51`` -- ``DATA_049FEB``: ``$00``
#: vertical, ``$04`` horizontal, ``$08``/``$0C`` the swimming pair, ``$14``
#: climbing.
_PATH_POSES = bytes(
    [
        0x04, 0x04, 0x04, 0x04, 0x04, 0x04, 0x04, 0x00, 0x00, 0x00, 0x00, 0x00,
        0x00, 0x00, 0x00, 0x00, 0x04, 0x00, 0x00, 0x04, 0x04, 0x04, 0x04, 0x00,
        0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x04, 0x00, 0x00, 0x00, 0x04, 0x00,
        0x00, 0x04, 0x04, 0x08, 0x08, 0x08, 0x0C, 0x0C, 0x08, 0x08, 0x08, 0x08,
        0x08, 0x0C, 0x0C, 0x08, 0x08, 0x08, 0x08, 0x0C, 0x08, 0x08, 0x08, 0x0C,
        0x08, 0x0C, 0x14, 0x14, 0x14, 0x04, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
        0x00, 0x00, 0x00, 0x00, 0x00, 0x04, 0x04, 0x08, 0x00,
    ]
)  # fmt: skip

#: How far the player moves crossing path tile ``$01 + index``, as signed
#: map pixels ``(dx, dy)`` walking right along a horizontal path or down a
#: vertical one -- ``DATA_049EA7``. The pair is the tile's path drawn as a
#: vector: ``(16, -8)`` is a diagonal climbing right.
PATH_STEPS: tuple[tuple[int, int], ...] = (
    (16, -8), (16, 0), (16, -4), (16, 0), (16, -4), (16, 0),
    (8, -4), (12, -12), (-4, 4), (4, -4), (-8, 16), (0, 16),
    (-4, 8), (-4, 8), (-4, 16), (0, 16), (-8, 4), (-4, 16),
    (0, 16), (16, 8), (16, 4), (16, 4), (8, 4), (12, 12),
    (4, 4), (4, 4), (8, 16), (-4, -8), (-4, -8), (4, 16),
    (-8, -4), (4, 16), (-12, -12), (12, -12), (16, 0), (0, 16),
    (0, 16), (16, 0), (16, 0), (-4, 8), (-4, 8), (0, 16),
    (16, -4), (16, -4), (-4, 4), (4, -4), (-8, 16), (0, 16),
    (-4, 16), (16, 4), (16, 0), (4, 16), (4, 4), (-4, -8),
    (4, 4), (16, 8), (12, -12), (0, 16), (-4, 16), (16, 0),
    (4, 16), (16, -8), (0, 16), (0, 16), (-4, 16), (16, 0),
    (0, 16), (0, 16), (0, 16), (0, 16), (0, 16), (0, 16),
    (4, -4), (4, 4), (4, 4), (0, 16), (0, 16), (16, 0),
    (16, 0), (-4, 16), (-4, 4),
)  # fmt: skip

#: The path tiles that walk the player off to another map -- ``DATA_049426``.
#: A fact *beside* the function: an exit tile is still a path (or climbing)
#: tile, and :func:`tile_function` answers that.
MAP_EXIT_TILES = frozenset({0x25, 0x40, 0x42, 0x43, 0x44, 0x45, 0x46, 0x47, 0x48, 0x4D})

#: The two pipe-warp numbers: the level tile ``$5B``, and the unused ``$82``.
PIPE_TILES = frozenset({0x5B, 0x82})

#: The pipe warp no map places -- the second of :data:`PIPE_TILES`, past the
#: level tiles, so the translevel scan never counts it.
UNUSED_PIPE_TILE = 0x82

#: The star-warp level tile.
STAR_TILE = 0x5F

#: The level tiles the player stands swimming on: ``$6A-$6D`` and ``$80``.
WATER_LEVEL_TILES = frozenset({0x6A, 0x6B, 0x6C, 0x6D, 0x80})

#: The destroyed castle, enterable with L+R held outside the Japanese release.
DESTROYED_CASTLE_TILE = 0x81


def tile_function(tile: int) -> TileFunction:
    """What the walker does with Map16 number ``tile``."""
    if tile == STAR_TILE:
        return TileFunction.STAR_WARP
    if tile in PIPE_TILES:
        return TileFunction.PIPE_WARP
    if tile in WATER_LEVEL_TILES:
        return TileFunction.WATER_LEVEL
    if tile == DESTROYED_CASTLE_TILE:
        return TileFunction.DESTROYED_CASTLE
    if is_level_tile(tile):
        return TileFunction.LEVEL
    if 0 < tile <= len(_PATH_POSES):
        pose = _PATH_POSES[tile - 1]
        if pose == 0x14:
            return TileFunction.CLIMB
        if pose in (0x08, 0x0C):
            return TileFunction.WATER_PATH
        return TileFunction.PATH
    return TileFunction.NONE


def path_step(tile: int) -> tuple[int, int] | None:
    """The path a tile carries, as its step vector -- ``None`` off the path
    range."""
    if 0 < tile <= len(PATH_STEPS):
        return PATH_STEPS[tile - 1]
    return None


def is_level_tile(tile: int) -> bool:
    """Whether the translevel scan counts this Map16 number as a level."""
    return FIRST_LEVEL_TILE <= tile <= LAST_LEVEL_TILE


# -- the per-translevel tables' encodings -------------------------------------
#
# Two ROM tables are indexed by the derived translevel and read by the panel,
# the checks, the marks and a test run's fabricated save: the walk directions
# and the level events. How their bytes are spelled is the game's, restated
# once here.

#: How the game spells a two-bit walk direction, in its own encoding order.
WALK_DIRECTIONS = ("up", "down", "left", "right")

#: Where each exit's walk code sits in the ``nn112233`` byte. The last two
#: fields are unused in the shipped game, and nothing shows or writes them.
WALK_REGULAR_SHIFT = 6
WALK_SECRET_SHIFT = 4

#: Which way each walk code points, as a cell step, in the same order.
WALK_VECTORS = ((0, -1), (0, 1), (-1, 0), (1, 0))

#: The "no event" entry in the level-events table.
NO_EVENT = 0xFF


@lru_cache(maxsize=8)
def scan_translevels(tiles: bytes) -> bytes:
    """The translevel of every cell, ``0`` where no level is.

    The game's own load-time scan: walk the tilemap in index order and hand a
    counter, starting at 1, to every level tile. Cached because every edit asks
    again and the answer only changes when the tilemap does.
    """
    found = bytearray(TILEMAP_SIZE)
    number = 1
    for index, tile in enumerate(tiles):
        if is_level_tile(tile):
            found[index] = number & 0xFF
            number += 1
    return bytes(found)


def level_number(translevel: int, submap_area: bool, levels: bytes = b"") -> int | None:
    """The level a translevel loads, or ``None`` for "no level here".

    Main-map translevels are the level number outright. A submap translevel
    drops the main map's count and gains the submap bit -- which the game keys
    off where the *player* stands, so a main-map numbered translevel walked to
    from the submap area would resolve differently; the committed map never
    does that, and this answers for cells in their own area.

    ``levels`` is the remap table where the cartridge carries one
    (:attr:`~shiny_mushroom.overworld.WorldMap.translevel_levels`, the
    ``translevel-remap`` feature): the row is the answer, whole, and can spell
    what the arithmetic cannot -- ``$000``, and the ``$0DC``-``$0FF`` bands --
    because the game reads it instead of computing. Empty reads as the stock
    computation.
    """
    if translevel == 0:
        return None
    if levels:
        at = translevel * 2
        if at + 2 > len(levels):
            return None
        return int.from_bytes(levels[at : at + 2], "little")
    if translevel > LAST_MAIN_MAP_TRANSLEVEL:
        translevel -= LAST_MAIN_MAP_TRANSLEVEL
    return translevel + (0x100 if submap_area else 0)


# -- the submaps' cameras -----------------------------------------------------

#: Where each submap's camera starts, as the game's own signed 16-bit scroll
#: pair (X, Y) in pixels -- read from ``SMW_GameMode0C_LoadOverworld``'s
#: tables. The main map's pair is zero there and overridden elsewhere; a
#: negative coordinate points into the border above or left of the map.
#: Nothing edits it; :func:`submap_region` and :func:`submap_screen` frame
#: the editor's view with it.
SUBMAP_CAMERAS: tuple[tuple[int, int], ...] = (
    (0x0000, 0x0000),  # Main map
    (-0x0011, -0x0028),  # Yoshi's Island
    (-0x0011, 0x0080),  # Vanilla Dome
    (-0x0011, 0x0128),  # Forest of Illusion
    (0x00F0, -0x0028),  # Valley of Bowser
    (0x00F0, 0x0080),  # Special World
    (0x00F0, 0x0128),  # Star World
)

#: The console screen a submap camera frames, in pixels.
_SCREEN = (256, 224)

#: What the submap border leaves open, as a rect in screen pixels. On a
#: submap the game draws a Layer 3 border over the screen
#: (``smw/src/SMW/images/overworld/border.bin``, a stripe image): opaque
#: filler over the top five tile rows, the bottom two, and two columns down
#: each side, with the thin golden frame line drawn on the open rect's
#: outermost tiles. The submap cameras sit 168 pixels apart vertically --
#: exactly this window's height -- so the windows tile the shared page.
SUBMAP_BORDER_WINDOW = (16, 40, 224, 168)


def submap_region(submap: int) -> tuple[int, int, int, int]:
    """The stacked picture's pixel rect that *is* one map, as
    ``(left, top, width, height)``.

    The main map is its whole page -- its camera follows the player over all
    of it. A submap is the one fixed screen its camera frames, from
    :data:`SUBMAP_CAMERAS`, clamped to the shared page and moved down a page
    because the submap area is the picture's bottom half; a camera hanging
    past the page's edge shows border there, not map.
    """
    if submap == 0:
        return (0, 0, COLUMNS * BLOCK, PAGE_ROWS * BLOCK)
    x, y = SUBMAP_CAMERAS[submap]
    left, top = max(0, x), max(0, y)
    right = min(COLUMNS * BLOCK, x + _SCREEN[0])
    bottom = min(PAGE_ROWS * BLOCK, y + _SCREEN[1])
    return (left, PAGE_ROWS * BLOCK + top, right - left, bottom - top)


def submap_screen(submap: int) -> tuple[int, int, int, int]:
    """The console screen a submap's fixed camera frames, on the stacked
    picture, as ``(left, top, width, height)`` -- **unclamped**, unlike
    :func:`submap_region`: the parts hanging past the page's edges are where
    the console shows border, which is exactly what a framing hint is for."""
    x, y = SUBMAP_CAMERAS[submap]
    return (x, PAGE_ROWS * BLOCK + y, *_SCREEN)


def submap_window(submap: int) -> tuple[int, int, int, int]:
    """The map a submap actually shows: :func:`submap_screen` trimmed to
    what the Layer 3 border leaves open (:data:`SUBMAP_BORDER_WINDOW`), on
    the stacked picture. The rest of the screen is the border's."""
    x, y = SUBMAP_CAMERAS[submap]
    left, top, width, height = SUBMAP_BORDER_WINDOW
    return (x + left, PAGE_ROWS * BLOCK + y + top, width, height)


def submap_at(x: int, y: int) -> int:
    """Which submap shows the shared-page pixel ``(x, y)``.

    The nearest camera by viewport center, because the seven viewports
    overlap -- containment alone would answer two submaps for a pixel in the
    overlap, and the nearer camera is the one a player would call that spot's
    map.
    """
    best, nearest = 1, None
    for submap in range(1, len(SUBMAP_CAMERAS)):
        camera_x, camera_y = SUBMAP_CAMERAS[submap]
        distance = abs(x - camera_x - 128) + abs(y - camera_y - 112)
        if nearest is None or distance < nearest:
            best, nearest = submap, distance
    return best


# -- the Layer 1 cells --------------------------------------------------------


def cell_index(x: int, y: int) -> int:
    """The tilemap index of the cell at ``(x, y)``.

    ``x`` is ``0-31`` and ``y`` ``0-63``, counted in cells from the top-left of
    the main map; rows 32 and below are the submap area. The packing is the
    game's: low nibbles interleaved, then bit 8 for the right half, bit 9 for
    the bottom half of a page, bit 10 for the page.
    """
    if not (0 <= x < COLUMNS and 0 <= y < ROWS):
        raise ValueError(f"no cell at {hexspot(x, y)}")
    ym = y % PAGE_ROWS
    return (
        (x & 0x0F)
        | ((x & 0x10) << 4)
        | ((ym & 0x0F) << 4)
        | (0x200 if ym & 0x10 else 0)
        | (0x400 if y >= PAGE_ROWS else 0)
    )


def cell_at(index: int) -> tuple[int, int]:
    """Where a tilemap index lands, as the ``(x, y)`` :func:`cell_index` takes."""
    if not 0 <= index < TILEMAP_SIZE:
        raise ValueError(f"no cell with index {index:#x}")
    x = (index & 0x0F) | ((index & 0x100) >> 4)
    y = ((index >> 4) & 0x0F) | ((index & 0x200) >> 5)
    if index & 0x400:
        y += PAGE_ROWS
    return x, y


def clamped_cell(x: int, y: int) -> tuple[int, int]:
    """``(x, y)`` held inside the tilemap's cells -- what a dragged or nudged
    record that has to name a cell that exists is clamped to."""
    return max(0, min(COLUMNS - 1, x)), max(0, min(ROWS - 1, y))


def cell_place(x: int, y: int) -> str:
    """A cell named the way a person reads the map: its coordinates, on the
    map whose camera would show them."""
    return f"{hexspot(x, y)} on {SUBMAP_NAMES[spawn_for_cell(x, y).submap]}"


# -- the Layer 2 words --------------------------------------------------------

#: A map's Layer 2 side in words, one per 8x8 cell: 64 across, 64 down.
LAYER2_SIDE = 64


def layer2_index(tx: int, ty: int, submap_area: bool) -> int:
    """The Layer 2 entry index of the word at ``(tx, ty)`` of one map.

    The buffer is stored exactly as the console's 64x64 tilemap is addressed:
    four 32x32 pages -- top-left, top-right, bottom-left, bottom-right -- and
    the shared submap area's whole arrangement again after the main map's.
    The index doubles as the offset into each of the two compressed streams,
    which is why edits and saves both speak it.
    """
    if not (0 <= tx < LAYER2_SIDE and 0 <= ty < LAYER2_SIDE):
        raise ValueError(f"no Layer 2 word at {hexspot(tx, ty)}")
    page = (ty // 32) * 2 + (tx // 32)
    return (
        (LAYER2_ENTRY_COUNT // 2 if submap_area else 0)
        + page * 0x400
        + (ty % 32) * 32
        + (tx % 32)
    )


def layer2_at(index: int) -> tuple[int, int, bool]:
    """Where a Layer 2 entry index lands: the ``(tx, ty, submap_area)``
    :func:`layer2_index` takes."""
    if not 0 <= index < LAYER2_ENTRY_COUNT:
        raise ValueError(f"no Layer 2 entry with index {index:#x}")
    submap_area = index >= LAYER2_ENTRY_COUNT // 2
    within = index & 0xFFF
    page, offset = divmod(within, 0x400)
    row, column = divmod(offset, 32)
    return (page % 2) * 32 + column, (page // 2) * 32 + row, submap_area


def stacked_tile(index: int) -> tuple[int, int]:
    """Where a Layer 2 entry index sits on the **stacked picture**: ``(tx,
    ty)`` in 8x8 tiles, the submap area's rows running on below the main
    map's, so ``ty`` reaches ``2 * LAYER2_SIDE``. The space every gesture
    over the picture counts in -- :func:`layer2_at` is the same spot as the
    two tilemaps address it."""
    tx, ty, submap_area = layer2_at(index)
    return tx, ty + (LAYER2_SIDE if submap_area else 0)


def layer2_cell(index: int) -> int:
    """The 16x16 cell whose picture the 8x8 tile at ``index`` sits under --
    what a Layer 2 edit hands :func:`~shiny_mushroom.overworld_render.world_runs`
    to repaint."""
    tx, ty, submap_area = layer2_at(index)
    return cell_index(tx // 2, ty // 2 + (PAGE_ROWS if submap_area else 0))


def layer2_word(layer2: bytes, tx: int, ty: int, submap_area: bool) -> int:
    """The SNES tilemap entry behind 8x8 tile ``(tx, ty)`` of one map.

    :func:`layer2_index` is the addressing; this reads the interleaved buffer
    through it. A short buffer answers zero, so a synthetic snapshot needs no
    Layer 2.
    """
    offset = layer2_index(tx, ty, submap_area) * 2
    if offset + 1 >= len(layer2):
        return 0
    return layer2[offset] | (layer2[offset + 1] << 8)


# -- the stamp sheets ---------------------------------------------------------
#
# A sheet is a flat run of entries the game only ever reads a sheet block at a
# time,
# so drawing one whole means choosing a wrap. Each sheet gets the wrap that
# makes it square -- the 6x6 sheet's 64 blocks as 8 x 8, the 2x2 sheet's 256
# as 16 x 16 -- and every function below counts from that sheet's own corner:
# the two are separate pictures, never one stacked buffer, because a byte
# belongs to exactly one of them and the block sides do not divide each other.


def sheet_at(offset: int) -> tuple[int, int, int, bool]:
    """Where a sheet offset lands: ``(block, row, column, small)`` -- a 6x6
    sheet block below ``$900``, a 2x2 one above it."""
    if not 0 <= offset < SHEETS_SIZE:
        raise ValueError(f"no stamp sheet byte at {offset:#x}")
    if offset < SHEET_6X6_SIZE:
        block, within = divmod(offset, 36)
        row, column = divmod(within, 6)
        return block, row, column, False
    block, within = divmod(offset - SHEET_6X6_SIZE, 4)
    row, column = divmod(within, 2)
    return block, row, column, True


def sheet_offset(block: int, row: int, column: int, *, small: bool) -> int:
    """The inverse of :func:`sheet_at`."""
    side = 2 if small else 6
    if not (0 <= row < side and 0 <= column < side):
        raise ValueError(f"no ({row}, {column}) in a {side}x{side} block")
    base = SHEET_6X6_SIZE if small else 0
    if not 0 <= block < sheet_block_count(small=small):
        raise ValueError(f"no block {block} in the {side}x{side} sheet")
    return base + block * side * side + row * side + column


#: How many sheet blocks each sheet's picture lays across before wrapping.
SHEET_ACROSS_6X6 = 8
SHEET_ACROSS_2X2 = 16


def sheet_block_count(*, small: bool) -> int:
    """How many sheet blocks one sheet holds -- its own size over one
    block's.

    The one place the two sheets' block arithmetic is spelled: everything
    that counts, draws, offsets into or lists them asks here.
    """
    if small:
        return (SHEETS_SIZE - SHEET_6X6_SIZE) // 4
    return SHEET_6X6_SIZE // 36


def sheet_blocks(*, small: bool) -> tuple[int, int, int]:
    """One sheet's picture in sheet blocks: ``(across, down, side in 8x8
    tiles)``."""
    count = sheet_block_count(small=small)
    if small:
        return SHEET_ACROSS_2X2, count // SHEET_ACROSS_2X2, 2
    return SHEET_ACROSS_6X6, count // SHEET_ACROSS_6X6, 6


def sheet_grid(*, small: bool) -> tuple[int, int]:
    """One sheet's picture in 8x8 tiles: ``(columns, rows)``."""
    across, down, side = sheet_blocks(small=small)
    return across * side, down * side


def sheet_tile(offset: int) -> tuple[int, int]:
    """Where a sheet offset draws, as an 8x8 tile ``(column, row)`` of the
    picture of **its own** sheet."""
    block, row, column, small = sheet_at(offset)
    across, _down, side = sheet_blocks(small=small)
    return (block % across) * side + column, (block // across) * side + row


def sheet_spot(tx: int, ty: int, *, small: bool) -> int | None:
    """The sheet offset drawn at tile ``(tx, ty)``, or ``None`` off the
    picture -- the addressing a paste and a float count in."""
    across, down, side = sheet_blocks(small=small)
    if not (0 <= tx < across * side and 0 <= ty < down * side):
        return None
    bx, column = divmod(tx, side)
    by, row = divmod(ty, side)
    return sheet_offset(by * across + bx, row, column, small=small)


# -- where the player stands --------------------------------------------------


@dataclass(frozen=True)
class WorldSpawn:
    """Where a test run puts the player, in the game's own terms: a submap,
    and a map-pixel position on the page that submap views."""

    submap: int
    x: int
    y: int


#: A new game's spawn, from the cartridge's ``InitialOWPlayerPos``: standing
#: before Yoshi's House on the Yoshi's Island submap.
DEFAULT_SPAWN = WorldSpawn(1, 0x68, 0x78)


def spawn_for_cell(x: int, y: int) -> WorldSpawn:
    """The spawn standing on the cell at ``(x, y)``: the node's center pixel,
    with the submap decided by which half of the picture the cell is on."""
    pixel_x = x * BLOCK + BLOCK // 2
    pixel_y = (y % PAGE_ROWS) * BLOCK + BLOCK // 2
    submap = 0 if y < PAGE_ROWS else submap_at(pixel_x, pixel_y)
    return WorldSpawn(submap, pixel_x, pixel_y)


def spawn_cell(spawn: WorldSpawn) -> tuple[int, int]:
    """The picture cell a spawn stands on -- :func:`spawn_for_cell` read
    backwards, with every submap landing on the shared lower page."""
    return spawn.x // 16, spawn.y // 16 + (PAGE_ROWS if spawn.submap else 0)


def trigger_submap(held: int, x: int, y: int) -> int:
    """Which submap a warp or path-exit trigger moved to the cell at
    ``(x, y)`` is stored on.

    The page, not the viewport: a move within the submap half keeps the
    entry's own submap ``held`` -- the viewports overlap, so deriving one
    could silently rename the map the shipped table chose -- and only a move
    onto the half whose byte cannot be right picks a new one: the main page
    forces the main map, and a main-map entry moved onto the submap half
    starts from the nearest camera.
    """
    if held and y >= PAGE_ROWS:
        return held
    return spawn_for_cell(x, y).submap
