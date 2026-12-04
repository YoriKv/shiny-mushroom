"""A level's entrances under the ``lunar-magic-levels`` feature: its main
entrance and its midway entrance, as two rows of the cartridge's arrival
table.

With the feature on the cartridge places the player by one six-byte row at
every load (:mod:`smw_tools.arrivals`) and the secondary header's entrance
bits decide nothing, so a level's entrances are edited here instead: the
record is the level's main row and its midway row, back to back, and the
fields are the same set for each -- a screen, a position, an entrance action,
where the camera starts, and Lunar Magic's flags. The level's *own* Lunar
Magic settings are :mod:`shiny_mushroom.lunar_magic`'s.

No Qt, no emulator: a record in, a record out.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from shiny_mushroom.fields import (
    ByteRecord,
    Field,
    Number,
    bit_field,
    flag,
)
from shiny_mushroom.secondary_header import (
    BG_POSITIONS,
    ENTRANCE_ACTIONS,
    FG_POSITIONS,
)
from smw_tools import arrivals

__all__ = [
    "MAIN",
    "MIDWAY",
    "ROW",
    "SIZE",
    "LevelArrivals",
    "main_fields",
    "midway_fields",
    "row_fields",
]

#: One row, and where each of a level's two starts in the record.
ROW = arrivals.ROW_BYTES
MAIN, MIDWAY = 0, ROW
SIZE = 2 * ROW

#: Where each flag sits in its byte of a row -- the layout
#: :mod:`smw_tools.arrivals` reads: the fourth byte's slippery and tile bits,
#: the sixth's relative, face-left and water.
SLIPPERY, TILE = 0x80, 0x40
RELATIVE, FACE_LEFT, WATER = 0x80, 0x40, 0x20

#: Where a level's two rows are in the arrival table, as row numbers to add
#: the level to -- the order the record holds them in.
BASES = (arrivals.MAIN_ROW, arrivals.MIDWAY_ROW)


@dataclass(frozen=True)
class LevelArrivals(ByteRecord):
    """One level's main row and midway row of the arrival table."""

    size = SIZE
    data: bytes

    @property
    def main(self) -> bytes:
        return self.data[MAIN : MAIN + ROW]

    @property
    def midway(self) -> bytes:
        return self.data[MIDWAY : MIDWAY + ROW]


def _number(
    key: str,
    label: str,
    maximum: int,
    read: Callable[[Any], int],
    write: Callable[[Any, int], Any],
    hint: str,
    *,
    minimum: int = 0,
    hexadecimal: bool = True,
    digits: int = 2,
) -> Field:
    return Field(
        key=key,
        label=label,
        kind=Number(minimum, maximum, hexadecimal=hexadecimal, digits=digits),
        read=read,
        write=lambda record, value: write(record, min(max(value, minimum), maximum)),
        hint=hint,
    )


def row_fields(at: int, key: str, whose: str) -> tuple[Field, ...]:
    """The fields of the row starting at byte ``at`` of the record, their
    keys under ``key`` and their hints speaking of ``whose`` entrance."""

    def column(record: Any) -> int:
        return record.bits(at + 3, 4, 0x03) << 3 | record.bits(at + 2, 5, 0x07)

    def with_column(record: Any, value: int) -> Any:
        return record.with_bits(at + 3, 4, 0x03, value >> 3).with_bits(
            at + 2, 5, 0x07, value
        )

    def row(record: Any) -> int:
        return record.bits(at + 4, 0, 0x3F) << 4 | record.bits(at + 1, 0, 0x0F)

    def with_row(record: Any, value: int) -> Any:
        return record.with_bits(at + 4, 0, 0x3F, value >> 4).with_bits(
            at + 1, 0, 0x0F, value
        )

    def offset(record: Any) -> int:
        raw = record.bits(at + 4, 6, 0x01) << 4 | record.bits(at + 1, 4, 0x0F)
        return raw - 0x20 if raw & 0x10 else raw

    def with_offset(record: Any, value: int) -> Any:
        raw = value & 0x1F
        return record.with_bits(at + 4, 6, 0x01, raw >> 4).with_bits(
            at + 1, 4, 0x0F, raw
        )

    return (
        bit_field(
            f"{key}-screen",
            "Screen",
            at + 2,
            0,
            5,
            f"The screen {whose} entrance lands on.",
        ),
        flag(
            f"{key}-tile",
            "Place at a tile",
            at + 3,
            TILE,
            "Put the entrance at a tile column and row rather than at one of "
            "the game's shared positions.",
        ),
        _number(
            f"{key}-column",
            "Column",
            arrivals.COLUMN_MASK,
            column,
            with_column,
            "One of eight shared positions ($00-$07), or with Place at a tile "
            "the tile column within the screen and the one after it.",
        ),
        _number(
            f"{key}-row",
            "Row",
            arrivals.ROW_MASK,
            row,
            with_row,
            "One of sixteen shared heights ($00-$0F), or with Place at a tile "
            "the tile row.",
            digits=3,
        ),
        bit_field(
            f"{key}-action",
            "Entrance action",
            at + 3,
            0,
            3,
            "How the player enters -- walking, sliding, shot from a pipe.",
            choices=ENTRANCE_ACTIONS,
        ),
        flag(
            f"{key}-face-left",
            "Face left",
            at + 5,
            FACE_LEFT,
            "The player starts facing left, and is shot leftwards out of a "
            "pipe entrance.",
        ),
        flag(
            f"{key}-slippery",
            "Slippery",
            at + 3,
            SLIPPERY,
            "The level is slippery when entered here, whatever the entrance action.",
        ),
        flag(
            f"{key}-water",
            "Water",
            at + 5,
            WATER,
            "The level is under water when entered here, whatever the entrance action.",
        ),
        bit_field(
            f"{key}-fg-initial",
            "FG initial Y",
            at + 1,
            4,
            2,
            "The camera's starting height. Not starting at $C0 unlocks "
            "vertical scrolling by itself. Not used with Camera from the "
            "player, whose offset is kept in the same bits.",
            choices=FG_POSITIONS,
        ),
        bit_field(
            f"{key}-bg-initial",
            "BG initial Y",
            at + 1,
            6,
            2,
            "Layer 2's starting height. Not used with Camera from the "
            "player, whose offset is kept in the same bits.",
            choices=BG_POSITIONS,
        ),
        flag(
            f"{key}-relative",
            "Camera from the player",
            at + 5,
            RELATIVE,
            "Start the camera at the player's row plus the offset below "
            "rather than at FG initial Y, and place Layer 2 by the level's "
            "background settings.",
        ),
        _number(
            f"{key}-offset",
            "Camera offset (rows)",
            15,
            offset,
            with_offset,
            "With Camera from the player: how many rows below the player the "
            "camera's top starts; negative is above.",
            minimum=-16,
            hexadecimal=False,
        ),
    )


def main_fields() -> tuple[Field, ...]:
    """The rows the header dialog shows for a level's main entrance."""
    return row_fields(MAIN, "main", "the main")


def midway_fields() -> tuple[Field, ...]:
    """The rows for a level's midway entrance: its screen, which is all the
    game reads of the row until the switch gives the level a midway entrance
    of its own; then whether that entrance is another level's, and which;
    then the same set the main entrance has."""
    own = flag(
        "midway-separate",
        "Midway entrance of its own",
        MIDWAY + 5,
        arrivals.ROW_SEPARATE,
        "Enter at the position below once the midway point has been passed, "
        "rather than at the main entrance's position on the midway screen.",
    )
    elsewhere = flag(
        "midway-redirect",
        "Another level's midway",
        MIDWAY + 5,
        arrivals.ROW_REDIRECT,
        "With a midway entrance of its own: load the level below in this "
        "one's place, and enter it by its own midway entrance. The rows "
        "under it then say nothing.",
    )

    def level(record: Any) -> int:
        return record.bits(MIDWAY + 3, 3, 0x01) << 8 | record.bits(MIDWAY, 0, 0xFF)

    def with_level(record: Any, value: int) -> Any:
        return record.with_bits(MIDWAY + 3, 3, 0x01, value >> 8).with_bits(
            MIDWAY, 0, 0xFF, value
        )

    where = _number(
        "midway-level",
        "Level",
        arrivals.LEVEL_MASK,
        level,
        with_level,
        "The level entered in this one's place, with Another level's midway.",
        digits=3,
    )
    screen, *rest = row_fields(MIDWAY, "midway", "the midway")
    return (screen, own, elsewhere, where, *rest)
