"""The sprite header: the byte a level's sprite list opens with.

``SBNMMMMM``: the two buoyancy flags, Lunar Magic's list-format bit and the
sprite memory setting. Not a record and not read by anything that places a
sprite, which is why it was carried and never edited; modelled here the way
the secondary header is -- a frozen one-byte record and a field per part --
so the header window can offer it beside the level's other whole-level
decisions.

The list-format bit is offered only where the cartridge reads it: the
``level-dimensions`` feature, on a base whose sprite loader is the game's
own. Elsewhere the stock game reads the bit as part of a six-bit memory
setting, so a header carrying it is left as found but not offered.

No Qt, no emulator: a record in, a record out.
"""

from __future__ import annotations

from dataclasses import dataclass

from shiny_mushroom.fields import ByteRecord, Field, bit_field, flag
from shiny_mushroom.sprites import BUOYANCY, BUOYANCY_LAYER2, MEMORY_MASK, NEW_LIST

__all__ = ["SIZE", "SpriteHeader", "fields"]

#: One byte.
SIZE = 1


@dataclass(frozen=True)
class SpriteHeader(ByteRecord):
    """One level's sprite header byte."""

    size = SIZE
    data: bytes = bytes(SIZE)

    @property
    def value(self) -> int:
        """The byte, as :attr:`~shiny_mushroom.edit.Level.sprite_header`
        carries it."""
        return self.data[0]

    @property
    def memory(self) -> int:
        return self.value & MEMORY_MASK

    @property
    def deep(self) -> bool:
        """Whether the list reaches the rows past a record's own five bits."""
        return bool(self.value & NEW_LIST)


def fields(list_format: bool = False) -> tuple[Field, ...]:
    """The rows the header window shows for the byte: the memory setting,
    the two buoyancy flags and, where the cartridge reads it, the list
    format."""
    rows = (
        # The game's table has rows for ``$00``-``$12``; the box goes to
        # the five bits' end, since a hack may have grown the table.
        bit_field(
            "memory",
            "Sprite memory",
            0,
            0,
            MEMORY_MASK.bit_length(),
            "Which row of the sprite memory table the level's sprites "
            "take their slots from: $00-$12 in the stock game, $10 and $12 "
            "the boss rooms' own.",
        ),
        flag(
            "buoyancy",
            "Sprite buoyancy",
            0,
            BUOYANCY,
            "Sprites float and sink in water and lava. Needed for some to "
            "behave; costs time with many on screen.",
        ),
        flag(
            "buoyancy-layer2",
            "Buoyancy without Layer 2",
            0,
            BUOYANCY_LAYER2,
            "Buoyancy that ignores Layer 2, which is cheaper.",
        ),
    )
    if list_format:
        rows += (
            flag(
                "list-format",
                "Lunar Magic sprite list",
                0,
                NEW_LIST,
                "Write the sprite list in Lunar Magic's format, whose "
                "commands reach the rows past the thirty-two a record names "
                "on its own and spawn sprites inside a window around the "
                "camera. Needed to place sprites below row 31 in a tall "
                "level; the stock format is what every stock level has.",
            ),
        )
    return rows
