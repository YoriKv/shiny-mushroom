"""The SNES tilemap word, ``vhopppcc cccccccc``, spelled once.

Every 8x8 cell the PPU draws from a background layer is one 16-bit entry --
ten bits of char, three of palette row, priority, X flip, Y flip -- and the
editor holds thousands of them: the four words of a Map16 definition, the
overworld's Layer 2 entries and event stamps, the custom tiles' pages, the
cells a level's area is read back as. All of them are this word, so the
masks, the record that reads one as values and the composition that writes
one from values live here, and nothing else in the editor names a bit of it
by number.

Qt-free, like every module a document lives in.
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = [
    "CHAR_MASK",
    "PALETTE_MASK",
    "PALETTE_SHIFT",
    "PRIORITY_MASK",
    "X_FLIP_MASK",
    "Y_FLIP_MASK",
    "Layer2Word",
    "word_of",
]

#: The word's fields. Nothing the ROM ships names a char past ``$1FF``, but
#: the field reaches ``$3FF``.
CHAR_MASK = 0x03FF
PALETTE_SHIFT = 10
PALETTE_MASK = 0x7 << PALETTE_SHIFT
PRIORITY_MASK = 0x2000
X_FLIP_MASK = 0x4000
Y_FLIP_MASK = 0x8000


def word_of(
    char: int, palette_row: int, x_flip: bool, y_flip: bool, priority: bool
) -> int:
    """The 16-bit entry these attribute choices spell."""
    return (
        (char & CHAR_MASK)
        | ((palette_row & 0x07) << PALETTE_SHIFT)
        | (PRIORITY_MASK if priority else 0)
        | (X_FLIP_MASK if x_flip else 0)
        | (Y_FLIP_MASK if y_flip else 0)
    )


@dataclass(frozen=True)
class Layer2Word:
    """One full 16-bit tilemap entry in hand -- ``YXPCCCTT TTTTTTTT``,
    attributes included -- read back as its fields."""

    word: int

    @property
    def char(self) -> int:
        return self.word & CHAR_MASK

    @property
    def palette_row(self) -> int:
        return (self.word & PALETTE_MASK) >> PALETTE_SHIFT

    @property
    def priority(self) -> bool:
        return bool(self.word & PRIORITY_MASK)

    @property
    def x_flip(self) -> bool:
        return bool(self.word & X_FLIP_MASK)

    @property
    def y_flip(self) -> bool:
        return bool(self.word & Y_FLIP_MASK)
