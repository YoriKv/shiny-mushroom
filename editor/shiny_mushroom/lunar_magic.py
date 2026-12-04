"""A level's own Lunar Magic settings: the record, and the Layer 2 scroll
fields it carries.

Under the ``lunar-magic-levels`` feature the cartridge keeps three
``$200``-byte tables of what Lunar Magic adds to a *level*
(:mod:`smw_tools.lunar_magic_levels`), as the asm regions
``levels.lunar_magic_scroll``, ``levels.lunar_magic_background`` and
``levels.lunar_magic_spawn`` -- the same shape as the stock secondary
header's four, and modelled the same way: a frozen three-byte record and a
field per bit-run. What Lunar Magic adds to an *entrance* -- the tile
position, the relative camera, the facing and the slippery and water flags
-- is not here: it is the arrival's, :mod:`shiny_mushroom.arrival`.

The horizontal setting is not here either: with the separate flag set it is
the header's own scroll nibble, whole, which
:mod:`shiny_mushroom.secondary_header` already edits as the stock pair. That
field's choices say so.

No Qt, no emulator: a record in, a record out.
"""

from __future__ import annotations

from dataclasses import dataclass

from shiny_mushroom.fields import ByteRecord, Choice, Choices, Field, bit_field, flag
from smw_tools.lunar_magic_levels import (
    AUTO_SCREENS,
    BACKGROUND,
    BACKGROUND_RELATIVE,
    BACKGROUND_ROWS_MASK,
    DEFAULT,
    HORIZONTAL_HIGH,
    REGION_IDS,
    ROLES,
    SCROLL,
    SCROLL_SETTINGS,
    SEPARATE_SCROLL,
    SIZE,
    SMART_SPAWN,
    SPAWN,
    SPAWN_WINDOW_MASK,
    VERTICAL_SCROLL_MASK,
)

__all__ = [
    "BACKGROUND",
    "DEFAULT",
    "REGION_IDS",
    "ROLES",
    "SCROLL",
    "SIZE",
    "SPAWN",
    "LunarMagicSettings",
    "fields",
]

#: The thirty-two vertical settings, named as Lunar Magic names them.
VERTICAL_SCROLLS = Choices(
    tuple(Choice(one.value, one.name) for one in SCROLL_SETTINGS)
)

#: The four vertical windows a level's sprites spawn within, under Lunar
#: Magic's sprite list format: how far above the camera's top and below it a
#: sprite's row may be, as Lunar Magic 3.63's own table has them.
SPAWN_WINDOWS = Choices(
    (
        Choice(0, "$C0 above to $1B0 below"),
        Choice(1, "$30 above to $120 below"),
        Choice(2, "$80 above to $160 below"),
        Choice(3, "Whole level"),
    )
)


@dataclass(frozen=True)
class LunarMagicSettings(ByteRecord):
    """One level's three bytes, in table order: the scroll byte, the
    background byte, the sprite spawn byte."""

    size = SIZE
    data: bytes = DEFAULT

    @property
    def is_default(self) -> bool:
        """Whether this is a level Lunar Magic has not touched."""
        return self.data == DEFAULT


def fields() -> tuple[Field, ...]:
    """The rows the load path shows for the settings: the background, the
    scroll byte's three parts, then the sprite spawn settings."""
    return (
        flag(
            "background-from-layer1",
            "Layer 2 from Layer 1",
            BACKGROUND,
            BACKGROUND_RELATIVE,
            "Where an entrance places the camera from the player: put Layer 2 "
            "a signed number of rows from the camera rather than so that its "
            "bottom meets the level's. The rows below are "
            "then the offset: $00-$0F rows down, $11-$1F counting back "
            "from $20, and $10 the background at the level's top.",
        ),
        bit_field(
            "background-rows",
            "Background rows",
            BACKGROUND,
            0,
            BACKGROUND_ROWS_MASK.bit_length(),
            "The background's height in rows less one ($1A for the stock "
            "27), or its offset from Layer 1 when Layer 2 is placed from it.",
        ),
        flag(
            "separate-scroll",
            "Separate Layer 2 scroll",
            SCROLL,
            SEPARATE_SCROLL,
            "Scroll Layer 2 by two settings of this level's own rather than "
            "the header's pair: the header's Layer 2 scroll value is then the "
            "horizontal setting, whole, and the row below the vertical one.",
        ),
        bit_field(
            "vertical-scroll",
            "Layer 2 vertical scroll",
            SCROLL,
            0,
            VERTICAL_SCROLL_MASK.bit_length(),
            "How Layer 2 follows the camera vertically, when the scroll "
            "is separate: a ratio to Layer 1, or a speed of its own.",
            choices=VERTICAL_SCROLLS,
        ),
        flag(
            "horizontal-high",
            "Horizontal scroll by itself",
            SCROLL,
            HORIZONTAL_HIGH,
            "With the scroll separate: add $10 to the horizontal setting, "
            "which makes it one of those that scroll Layer 2 by themselves.",
        ),
        flag(
            "auto-screens",
            "Auto-set screens (Lunar Magic)",
            SCROLL,
            AUTO_SCREENS,
            "Lunar Magic's own record that it sets the level's screen count "
            "on save. The game never reads it; kept so a container round-trips.",
        ),
        bit_field(
            "spawn-window",
            "Sprite spawn range",
            SPAWN,
            0,
            SPAWN_WINDOW_MASK.bit_length(),
            "How far above and below the screen the level's sprites spawn, "
            "where its sprite list is in Lunar Magic's list format.",
            choices=SPAWN_WINDOWS,
        ),
        flag(
            "smart-spawn",
            "Smart spawn (Lunar Magic)",
            SPAWN,
            SMART_SPAWN,
            "Lunar Magic's smart sprite spawning. The game does not read it "
            "here; kept so a container round-trips.",
        ),
    )
