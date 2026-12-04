"""Custom level dimensions: a horizontal level's height, past the stock
twenty-seven rows.

Under the ``level-dimensions`` feature (``Config/LevelDimensions.asm``) the
cartridge keeps one ``$200``-byte table, a byte per level -- the editor's asm
region :data:`REGION_ID` -- and reads a horizontal level's height out of it
at every load: which of Lunar Magic's thirty-two heights the level is, and
whether the camera may show its bottom row. A level taller than the
thirty-two rows the level tilemap holds is drawn as a window of rows and
columns around the camera; one that is not runs the stock buffering with
its column loop and transfers sized to the height.

This module carries the table's shape and default, the byte's bits, the
heights and what follows from one -- rows, the camera's floor, how many
screens fit the tile buffer -- and where a Lunar Magic container keeps the
same byte, so the editor can read a container, write the table and size a
level without a build. The layout the config fixes is restated here and
held against the config's own literals by a test.

**The heights are Lunar Magic's own table.** Its expanded level format
numbers thirty-two heights, :data:`HEIGHTS`, and a level it saved in one
of them is the same level here: the same rows, the same screen jumps, the
same byte in the container's level-information slot.
"""

from __future__ import annotations

from pathlib import Path

from .asm_defines import block
from .bases import RomBase
from .levels import LEVEL_COUNT
from .lunar_magic_container import (
    INFO_BYTES,  # noqa: F401 -- the slot's format, for what imports it here
    INFO_FORMAT,  # noqa: F401
    info_bytes,
    info_with_bytes,
)

#: The feature under which the table exists, by id -- the same string
#: :data:`smw_tools.features.LEVEL_DIMENSIONS` declares.
FEATURE = "level-dimensions"

#: The asar define the config guards.
DEFINE = "Define_SMW_LevelDimensions"

#: The editor's asm region holding the table, the role the feature
#: declares it under, the fragment it is emitted from and its label.
REGION_ID = "levels.level_dimensions"
ROLE = "level_dimensions"
FRAGMENT = Path("levels/properties/level-dimensions.asm")
LABEL = "Mode"
NAMESPACE = "SMW_LevelDimensions"

#: The first thing behind the table -- the height table -- which is where
#: the block stops being rows: the label the memory map cuts the block at.
STUBS_LABEL = f"{NAMESPACE}_Heights"

#: How many levels the table holds a byte for.
LEVELS = LEVEL_COUNT
TABLE_BYTES = LEVELS

#: What Lunar Magic writes for a level it has not touched, and what every
#: row of the shipped fragment holds: the stock height, the bottom row
#: hidden.
DEFAULT = 0x00

#: The byte's bits: ``MMMMM`` which height, ``B`` the camera may show the
#: bottom row, ``T`` the tool's record that the level uses Layer 2, which
#: the cartridge carries and never reads.
MODE_MASK = 0x1F
BOTTOM_ROW = 0x40
USES_LAYER2 = 0x80

#: The thirty-two heights in pixels -- also each screen's bytes in the
#: Map16 tables -- as Lunar Magic's expanded level format numbers them:
#: ``$00`` the stock twenty-seven rows, ``$1C`` the whole tile buffer as one
#: column, ``$1D``-``$1F`` shorter than the screen.
HEIGHTS: tuple[int, ...] = (
    0x01B0, 0x01C0, 0x01D0, 0x0200, 0x0220, 0x0250, 0x0260, 0x0280,
    0x02A0, 0x02C0, 0x02F0, 0x0310, 0x0340, 0x0380, 0x03B0, 0x0400,
    0x0440, 0x04A0, 0x0510, 0x0590, 0x0630, 0x0700, 0x0800, 0x0950,
    0x0B30, 0x0E00, 0x12A0, 0x1C00, 0x3800, 0x0100, 0x00F0, 0x00E0,
)  # fmt: skip
MODES = len(HEIGHTS)

#: The geometry the cartridge works everything out from.
ROW = 0x10
STOCK_HEIGHT = 0x01B0
STOCK_ROWS = STOCK_HEIGHT // ROW
TILEMAP_HEIGHT = 0x0200
SCREEN_HEIGHT = 0x00E0
BUFFER_BYTES = 0x3800
SCREEN_COLUMNS = 0x10
MAX_SCREENS = 0x20
LAYER2_SCREEN = 0x10

#: The level modes a height applies to -- the horizontal modes whose layout
#: tables are the standard horizontal ones -- and, of those, the ones that
#: draw Layer 2 out of objects. A mode outside the first keeps the stock
#: layout whatever the byte says: a vertical one, a boss room, the two that
#: pair a horizontal Layer 1 with a vertical Layer 2.
ACCEPTED_MODES = frozenset((0x00, 0x01, 0x02, 0x0C, 0x0E, 0x0F, 0x11, 0x1E, 0x1F))
LAYER2_OBJECT_MODES = frozenset((0x01, 0x02, 0x0F, 0x1F))

#: The block's whole size, from ``Config/PackedRuns.asm`` where the placement
#: asserts it. The table is declared at the level bank's packed head
#: (:data:`smw_tools.levels.PACKED_HEAD`), as though the feature led the
#: bank; ``applied()`` moves it.
BLOCK_BYTES = block("LevelDimensions")
STUB_BYTES = BLOCK_BYTES - TABLE_BYTES


def mode(value: int) -> int:
    """Which height a byte names."""
    return value & MODE_MASK


def height(value: int) -> int:
    """The height in pixels a byte names."""
    return HEIGHTS[mode(value)]


def rows(value: int) -> int:
    """The rows a byte names."""
    return height(value) // ROW


def is_tall(value: int) -> bool:
    """Whether a byte names a level past the tilemap's thirty-two rows --
    one the cartridge draws as a window rather than whole."""
    return height(value) > TILEMAP_HEIGHT


def shows_bottom_row(value: int) -> bool:
    return bool(value & BOTTOM_ROW)


def max_camera_y(value: int) -> int:
    """How far down the camera goes: the height less the screen, less a row
    unless the byte shows the bottom row -- ``$C0`` for the stock level."""
    floor = height(value) - SCREEN_HEIGHT
    return floor if shows_bottom_row(value) else floor - ROW


def screens(value: int, layer2_objects: bool = False) -> int:
    """How many screens Layer 1 has room for at this height: as many as the
    tile buffer holds, up to thirty-two -- or sixteen where Layer 2 is drawn
    out of objects, since its screens start at the sixteenth."""
    fits = min(MAX_SCREENS, BUFFER_BYTES // height(value))
    return min(fits, LAYER2_SCREEN) if layer2_objects else fits


def layer2_screens(value: int) -> int:
    """How many screens a Layer 2 drawn out of objects has room for behind
    Layer 1's sixteen at this height; none once sixteen screens fill the
    buffer."""
    return max(
        0,
        min(
            LAYER2_SCREEN,
            (BUFFER_BYTES - LAYER2_SCREEN * height(value)) // height(value),
        ),
    )


#: The rows from which a horizontal level's screen exits are on a grid
#: rather than one a screen across (``SMW_LevelDimensions_ExitScreen``).
GRID_ROWS = 0x35

#: The tallest heights' grids, from the most rows down: the rows a height
#: needs, then the screens across and the bands down its exits make.
GRIDS = ((0x1C1, 1, 0x20), (0x12B, 2, 0x10), (0xE1, 3, 0x0A))

#: The exits a level has, which the grid's bands share out.
EXITS = 0x20


def exit_screen(value: int, x: int, y: int) -> int:
    """The screen exit a horizontal level of dimensions byte ``value`` takes
    for a player at pixel ``(x, y)``: the X screen under :data:`GRID_ROWS`
    rows or above the top, and on a taller level the band ``y`` falls in
    times the screens across, plus the X screen -- as many screens across as
    the tile buffer holds at the height, the rows split into as many bands
    as fit the thirty-two exits. Lunar Magic's rule, which the cartridge's
    stub reproduces."""
    rows_ = rows(value)
    if rows_ < GRID_ROWS or y & 0x8000:
        return (x >> 8) & 0xFF
    across = (BUFFER_BYTES // ROW) // rows_
    bands = EXITS // across
    for need, wide, deep in GRIDS:
        if rows_ >= need:
            across, bands = wide, deep
            break
    band = min((y >> 4) // (rows_ // bands), bands - 1)
    return (band * across + (x >> 8)) & 0xFF


def applies(level_mode: int) -> bool:
    """Whether a level of this header mode takes a height of its own."""
    return level_mode in ACCEPTED_MODES


def effective(value: int, level_mode: int) -> int:
    """The byte the cartridge acts on for a level of ``level_mode``: the
    byte, or the default where the mode keeps the stock layout."""
    return value if applies(level_mode) else DEFAULT


def with_mode(value: int, new_mode: int) -> int:
    if not 0 <= new_mode < MODES:
        raise ValueError(f"a height is 0-{MODES - 1}, not {new_mode}")
    return (value & ~MODE_MASK) | new_mode


# -- the byte in a container -------------------------------------------------------

#: Where a container of format 3 keeps the byte in its level-information
#: slot (:data:`smw_tools.lunar_magic_container.INFO_SLOT`): Lunar Magic's
#: horizontal level mode, between the entrance's high Y bits and the scroll
#: byte the ``lunar-magic-levels`` feature reads
#: (:mod:`smw_tools.lunar_magic_levels`).
INFO_OFFSET = 0x10


def slot_mode(format: int, info: bytes) -> int | None:
    """The byte a container's level-information slot carries, given the
    file's format byte and the slot whole -- what
    :func:`smw_tools.lunar_magic_container.slot` finds. ``None`` for a
    format before 3, or a slot that is not the tool's sixty-four bytes."""
    found = info_bytes(format, info, (INFO_OFFSET,))
    return None if found is None else found[0]


def with_container_mode(info: bytes, value: int) -> bytes:
    """``info`` -- a container's sixty-four-byte level-information slot --
    with the byte written where a format-3 file keeps it."""
    return info_with_bytes(info, (INFO_OFFSET,), bytes((value & 0xFF,)))


def is_enabled(base: RomBase) -> bool:
    """Whether ``base`` carries the table -- see :data:`FEATURE`."""
    return FEATURE in base.features
