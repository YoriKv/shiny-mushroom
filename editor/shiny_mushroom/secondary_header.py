"""The secondary header: the four per-level bytes read before the level.

A second per-level header exists and is not next to the level data at all --
four parallel ``$200``-byte tables in bank ``$05``, one byte per level each,
read in game mode ``$11`` before the primary header is parsed
(``docs/smw/level-format.md``). Between them they place the player and the
camera and pick the Layer 3 background: the load path's last step before the
streams, which is why the editor models them here rather than in
:mod:`shiny_mushroom.header` -- the five primary bytes travel with the level's
container, these four travel with the *cartridge*, as the asm regions
``levels.secondary_header_1`` through ``_4``.

:class:`SecondaryHeader` is the record -- the four bytes for one level, table
order -- and :func:`fields` the descriptors the panel renders, exactly as
:mod:`shiny_mushroom.objects` declares its records' fields. What each bit
means is stated once, in the field table, off the disassembly's own reading
(``Banks/Bank05.asm``); the entrance X and Y are *indices* into fixed position
tables shared by every level, not coordinates, and the fields say so.

No Qt, no emulator: a record in, a record out.
"""

from __future__ import annotations

from dataclasses import dataclass

from shiny_mushroom.fields import (
    ByteRecord,
    Choice,
    Choices,
    Field,
    Flags,
    bit_field,
    flag,
)
from smw_tools.levels import LEVEL_COUNT

#: The four bytes, in table order.
SIZE = 4

#: The asm regions holding the tables, in the same order -- one fragment per
#: table, ``levels/properties/1.asm`` through ``4.asm``.
REGION_IDS = (
    "levels.secondary_header_1",
    "levels.secondary_header_2",
    "levels.secondary_header_3",
    "levels.secondary_header_4",
)

#: The rom_tables role behind each region, in the same order -- what a
#: preview patch and a capture address the tables by.
ROLES = (
    "secondary_header_scroll_and_entrance_y",
    "secondary_header_layer3_and_entrance_x",
    "secondary_header_initial_camera_y",
    "secondary_header_intro_and_entrance_screen",
)

#: How many levels each table holds a byte for.
LEVELS = LEVEL_COUNT

#: Byte 4's flag bit: the level skips the No Yoshi intro room.
NO_ENTRANCE_ROOM = 0x80

#: Byte 4's two layout bits, as the entrance-placement code reads them. Bit 5
#: is Layer 1 vertical and bit 6 Layer 2 vertical -- and neither decides how
#: the level *renders*: game mode ``$12`` overwrites the layout flags from the
#: level mode, so these steer only where the entrance lands.
LAYER1_VERTICAL = 0x20
LAYER2_VERTICAL = 0x40
VERTICAL_MASK = LAYER1_VERTICAL | LAYER2_VERTICAL


@dataclass(frozen=True)
class SecondaryHeader(ByteRecord):
    """One level's four secondary-header bytes, in table order."""

    size = SIZE
    data: bytes = bytes(SIZE)


#: The eight entrance actions, as ``SMW_InitializeLevelRAM`` dispatches the
#: three bits: 1 and 2 are the horizontal pipe exits with the facing the
#: game's table gives them, 3 and 4 the vertical ones with the pipe speeds
#: ``PipeYSpeed`` moves them at, 5 additionally sets the slippery flag and
#: 7 the water flag before acting as 4.
ENTRANCE_ACTIONS = Choices(
    (
        Choice(0, "None"),
        Choice(1, "Exit horizontal pipe, left"),
        Choice(2, "Exit horizontal pipe, right"),
        Choice(3, "Exit vertical pipe, up"),
        Choice(4, "Exit vertical pipe, down"),
        Choice(5, "None, slippery level"),
        Choice(6, "Shot out of a pipe"),
        Choice(7, "Exit vertical pipe, down; water level"),
    )
)

#: Byte 2's top two bits, named as the level loader stores them to the
#: Layer 3 settings byte.
_LAYER3_SETTINGS = Choices(
    (
        Choice(0, "None"),
        Choice(1, "Tide, low and high"),
        Choice(2, "Tide, low only"),
        Choice(3, "Tileset-specific image"),
    )
)

#: The eight scroll pairs the nibble picks out of ``L2HorzScrollSettings``
#: and ``L2VertScrollSettings``, horizontal first, as the stock game reads
#: it. The nibble has sixteen values and the upper eight scroll not at all
#: on a cartridge without the ``lunar-magic-levels`` feature -- its hijack
#: slots, ``$00`` in both tables -- so they stay selectable as bare numbers.
_STOCK_LAYER2_SCROLLS = Choices(
    (
        Choice(0, "H variable, V slow"),
        Choice(1, "H variable, V constant"),
        Choice(2, "H constant, V constant"),
        Choice(3, "H none, V none"),
        Choice(4, "H constant, V none"),
        Choice(5, "H variable, V variable"),
        Choice(6, "H constant, V variable"),
        Choice(7, "H none, V constant"),
    )
)

#: The sixteen values of the nibble on a cartridge with the feature, named
#: both ways it is read there. As a pair: the stock eight, then the four
#: pairs Lunar Magic added to the tables' upper half and four that do not
#: scroll. As the feature reads it for a level whose Lunar Magic settings
#: separate the scroll: the horizontal setting whole, one of the first
#: sixteen of :data:`smw_tools.lunar_magic_levels.SCROLL_SETTINGS`.
_LUNAR_MAGIC_LAYER2_SCROLLS = Choices(
    (
        Choice(0, "H variable, V slow", "separate: H none"),
        Choice(1, "H variable, V constant", "separate: H constant"),
        Choice(2, "H constant, V constant", "separate: H medium (1:2)"),
        Choice(3, "H none, V none", "separate: H slow (1:32)"),
        Choice(4, "H constant, V none", "separate: H medium 2 (1:4)"),
        Choice(5, "H variable, V variable", "separate: H medium 3 (1:8)"),
        Choice(6, "H constant, V variable", "separate: H medium 4 (1:16)"),
        Choice(7, "H none, V constant", "separate: H slow 2 (1:64)"),
        Choice(8, "H variable, V medium 2 (LM)", "separate: H fast (6:5)"),
        Choice(9, "H variable, V medium 3 (LM)", "separate: H none"),
        Choice(10, "H variable, V medium 4 (LM)", "separate: H none"),
        Choice(11, "H variable, V slow 2 (LM)", "separate: H none"),
        Choice(12, "H none, V none (LM)", "separate: H none"),
        Choice(13, "H none, V none (LM)", "separate: H none"),
        Choice(14, "H none, V none (LM)", "separate: H none"),
        Choice(15, "H none, V none (LM)", "separate: H none"),
    )
)

#: The four camera starting heights of ``Layer1InitialYPositions``. Only
#: $C0 leaves vertical scrolling locked, which is why the third entry is
#: the common one and the fourth a duplicate of the first.
FG_POSITIONS = Choices(
    (
        Choice(0, "$00 (top)"),
        Choice(1, "$60 (middle)"),
        Choice(2, "$C0 (bottom)"),
        Choice(3, "$00 (top, duplicate)"),
    )
)

#: The four Layer 2 starting heights of ``Layer2InitialYPositions``.
BG_POSITIONS = Choices(
    (
        Choice(0, "$60"),
        Choice(1, "$90"),
        Choice(2, "$C0"),
        Choice(3, "$00"),
    )
)


#: The rows that say where the main entrance and the midway entrance are:
#: what a cartridge with the ``lunar-magic-levels`` feature no longer reads
#: off this record, having an arrival table to place the player by
#: (:mod:`shiny_mushroom.arrival`).
ENTRANCE_KEYS = frozenset(
    (
        "entrance-screen",
        "entrance-x",
        "entrance-y",
        "entrance-action",
        "midway-screen",
        "fg-initial",
        "bg-initial",
    )
)


def fields(lunar_magic: bool = False) -> tuple[Field, ...]:
    """The secondary header's rows as a cartridge reads them: all of
    :func:`every_field` on a stock one, and without :data:`ENTRANCE_KEYS` on
    one with the ``lunar-magic-levels`` feature, where those bits are still
    in the bytes and decide nothing."""
    found = every_field(lunar_magic)
    if not lunar_magic:
        return found
    return tuple(one for one in found if one.key not in ENTRANCE_KEYS)


def every_field(lunar_magic: bool = False) -> tuple[Field, ...]:
    """The secondary header's rows, in the order the panel shows them:
    what shapes the entrance first, then where it lands, then the layers.

    Every bit of all four bytes is covered, the midway-entrance screen
    included: it is read only on the way into a level entered from the
    overworld, but a byte written back has to carry it either way.

    ``lunar_magic`` is whether the cartridge has the ``lunar-magic-levels``
    feature, whose tables give the scroll nibble's upper eight values a
    meaning and whose settings can read the nibble as a horizontal setting
    alone: the Layer 2 scroll field's choices say so only then.
    """
    return (
        flag(
            "no-entrance-room",
            "Skip intro room",
            3,
            NO_ENTRANCE_ROOM,
            "Skip the No Yoshi intro room this level would enter through.",
        ),
        Field(
            key="vertical-entrance",
            label="Vertical entrance",
            kind=Flags(((LAYER1_VERTICAL, "Layer 1"), (LAYER2_VERTICAL, "Layer 2"))),
            read=lambda record: record.bits(3, 0, VERTICAL_MASK),
            write=lambda record, value: record.with_bits(3, 0, VERTICAL_MASK, value),
            hint="Place the entrance as if the named layers were vertical.",
        ),
        bit_field(
            "entrance-screen",
            "Entrance screen",
            3,
            0,
            5,
            "The screen the main entrance lands on.",
        ),
        bit_field(
            "entrance-x",
            "Entrance X",
            1,
            0,
            3,
            "The main entrance's column: one of eight shared positions, "
            "roughly one per screen.",
        ),
        bit_field(
            "entrance-y",
            "Entrance Y",
            0,
            0,
            4,
            "The main entrance's height: one of sixteen shared positions.",
        ),
        bit_field(
            "entrance-action",
            "Entrance action",
            1,
            3,
            3,
            "How the player enters -- walking, sliding, shot from a pipe.",
            choices=ENTRANCE_ACTIONS,
        ),
        bit_field(
            "midway-screen",
            "Midway screen",
            2,
            4,
            4,
            "The screen the level is entered on once its midway point has "
            "been passed. Zero, and the midway point records nothing.",
        ),
        bit_field(
            "layer2-scroll",
            "Layer 2 scroll",
            0,
            4,
            4,
            (
                "The level's Layer 2 scroll pair -- or, with the Lunar Magic "
                "settings' separate scroll set, its horizontal setting alone."
                if lunar_magic
                else "The level's Layer 2 scroll pair."
            ),
            choices=_LUNAR_MAGIC_LAYER2_SCROLLS
            if lunar_magic
            else _STOCK_LAYER2_SCROLLS,
        ),
        bit_field(
            "layer3",
            "Layer 3",
            1,
            6,
            2,
            "The tide or tileset-specific Layer 3 background setting.",
            choices=_LAYER3_SETTINGS,
        ),
        bit_field(
            "fg-initial",
            "FG initial Y",
            2,
            2,
            2,
            "The camera's starting height. Not starting at $C0 unlocks "
            "vertical scrolling by itself.",
            choices=FG_POSITIONS,
        ),
        bit_field(
            "bg-initial",
            "BG initial Y",
            2,
            0,
            2,
            "Layer 2's starting height. Its offset from Layer 1 is fixed at "
            "load, so moving one without the other skews the background.",
            choices=BG_POSITIONS,
        ),
    )
