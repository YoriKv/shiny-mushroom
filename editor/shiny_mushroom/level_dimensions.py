"""A level's dimensions: the byte the ``level-dimensions`` feature keeps
per level, and the fields it spells.

Under the feature the cartridge keeps one ``$200``-byte table in the level
bank (:mod:`smw_tools.level_dimensions`), the asm region
``levels.level_dimensions`` -- the same shape as the stock secondary
header's four, modelled the same way: a frozen one-byte record and a field
per part of it. Which of Lunar Magic's thirty-two heights a horizontal level
is, whether the camera may show its bottom row, and the tool's own record
that the level uses Layer 2, carried and read by nothing.

The byte is also the level's *shape*: the rows the canvas draws and the
records are placed in. That side is :func:`shiny_mushroom.level_geometry.level_shape`,
which takes the rows this byte names.

No Qt, no emulator: a record in, a record out.
"""

from __future__ import annotations

from dataclasses import dataclass

from shiny_mushroom.fields import ByteRecord, Choice, Choices, Field, bit_field, flag
from smw_tools.level_dimensions import (
    ACCEPTED_MODES,
    BOTTOM_ROW,
    DEFAULT,
    HEIGHTS,
    LAYER2_OBJECT_MODES,
    MODE_MASK,
    REGION_ID,
    ROLE,
    ROW,
    STOCK_ROWS,
    USES_LAYER2,
    applies,
    effective,
    layer2_screens,
    max_camera_y,
    rows,
    screens,
)

__all__ = [
    "ACCEPTED_MODES",
    "DEFAULT",
    "DEFAULT_BYTES",
    "LAYER2_OBJECT_MODES",
    "REGION_ID",
    "REGION_IDS",
    "ROLE",
    "ROLES",
    "SIZE",
    "Dimensions",
    "applies",
    "effective",
    "effective_rows",
    "fields",
    "rows",
    "screens",
]

#: One byte, and the region and role it is kept under -- as tuples too,
#: since the per-level tables are threaded through the project as sets.
SIZE = 1
DEFAULT_BYTES = bytes([DEFAULT])
REGION_IDS: tuple[str, ...] = (REGION_ID,)
ROLES: tuple[str, ...] = (ROLE,)


def effective_rows(value: int, level_mode: int) -> int:
    """The rows a level of ``level_mode`` with this byte is laid out in:
    the byte's, or the stock twenty-seven where the mode keeps the stock
    layout -- the cartridge's own rule."""
    return rows(effective(value, level_mode))


def _height_name(mode: int) -> str:
    """How the height box names a height: the rows, the screens the tile
    buffer has room for at that height, and the stock one said so."""
    height = HEIGHTS[mode]
    count = height // ROW
    across = screens(mode)
    with_layer2 = layer2_screens(mode)
    where = f"{across} screen" + ("" if across == 1 else "s")
    if with_layer2 < 16:
        where += (
            f", {with_layer2} with Layer 2 objects"
            if with_layer2
            else ", none with Layer 2 objects"
        )
    note = " -- the stock height" if count == STOCK_ROWS else ""
    return f"{count} rows ({where}){note}"


#: The thirty-two heights, named by their rows and the screens they leave.
HEIGHT_CHOICES = Choices(
    tuple(Choice(mode, _height_name(mode)) for mode in range(len(HEIGHTS)))
)


@dataclass(frozen=True)
class Dimensions(ByteRecord):
    """One level's byte: ``TB0MMMMM``."""

    size = SIZE
    data: bytes = DEFAULT_BYTES

    @property
    def value(self) -> int:
        return self.data[0]

    @property
    def is_default(self) -> bool:
        """Whether this is a level at the stock layout, its bottom row hidden."""
        return self.value == DEFAULT

    @property
    def mode(self) -> int:
        return self.value & MODE_MASK

    @property
    def rows(self) -> int:
        """The rows the byte names, whatever the level's mode makes of it."""
        return rows(self.value)

    @property
    def shows_bottom_row(self) -> bool:
        return bool(self.value & BOTTOM_ROW)

    @property
    def max_camera_y(self) -> int:
        return max_camera_y(self.value)


def fields() -> tuple[Field, ...]:
    """The rows the header window shows for the byte: the height first,
    then the bottom row, then the tool's own flag."""
    return (
        bit_field(
            "height",
            "Height",
            0,
            0,
            MODE_MASK.bit_length(),
            "How many rows tall this horizontal level is, out of Lunar "
            "Magic's thirty-two heights. The tile buffer is the budget: more "
            "rows leave room for fewer screens, and the screen count above is "
            "held to what fits. A level taller than thirty-two rows scrolls "
            "both ways; objects reach the rows past thirty-two through "
            "vertical screen jumps, and sprites stay in the first thirty-two. "
            "A vertical level and a boss room keep the stock layout.",
            choices=HEIGHT_CHOICES,
        ),
        flag(
            "bottom-row",
            "Show the bottom row",
            0,
            BOTTOM_ROW,
            "Let the camera scroll down to the level's last row. The stock "
            "game stops a row short, so the bottom row of every horizontal "
            "level is never seen.",
        ),
        flag(
            "uses-layer2",
            "Uses Layer 2 (Lunar Magic)",
            0,
            USES_LAYER2,
            "Lunar Magic's own record that the level uses Layer 2. The game "
            "never reads it; kept so a container round-trips.",
        ),
    )
