"""Per-level Layer 3: how it scrolls, where it starts, which screen it is on.

The stock game gives a level no say in any of it -- the image its tileset
loads brings its behaviour with it, and two levels sharing a tileset share
that. Under the ``extended-level-header`` feature
(``Config/Layer3Settings.asm``, placed by ``Config/ExtendedLevelHeader.asm``)
the cartridge holds four ``$200``-byte tables in the level bank, one fragment
per byte under ``levels/properties/`` (the editor's asm regions
:data:`REGION_IDS`), and places Layer 3 by them at the load and once a frame
after it. They are four of the header's seven tables; the other three are
the level's own music and time limit
(:mod:`smw_tools.extended_header`).

This module carries the tables' shape and defaults, the bits each byte
spells, and where a Lunar Magic container keeps the same settings, so the
editor can read a container, write the tables and say what a setting does
without a build. The layout the config fixes is restated here and held
against the config's own literals by a test.

**The scroll settings are Layer 2's.** A setting is one of the thirty-two
:data:`~smw_tools.lunar_magic_levels.SCROLL_SETTINGS`, given the same
meanings on this axis as on that layer -- one vocabulary for both, and one
table of ratios and speeds behind them.

**A tide level is left alone.** The rising and falling tides are Layer 3
with interaction underneath, driven by their own frame code and their own
state; the cartridge reads these tables for every other level and ignores
them for those, whatever they say.

**What a container carries is Lunar Magic's, in Lunar Magic's own
encoding.** Lunar Magic keeps its Layer 3 settings in the high bytes of the
sixteen bypass words a level container's ExGFX slot holds
(:data:`smw_tools.level_graphics.BYPASS_WORDS`), and :func:`from_bypass`
reads them and translates them into this cartridge's settings: its scroll
values number Layer 3's behaviours in an order of their own
(:data:`LUNAR_MAGIC_SCROLL`, read off its scroll routines), and its X
offset is one of four steps (:data:`LUNAR_MAGIC_OFFSET_X`).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from . import level_graphics
from .asm_defines import block
from .extended_header import DEFINE, FEATURE, is_enabled
from .levels import LEVEL_COUNT
from .lunar_magic_levels import SCROLL_SETTINGS, ScrollSetting

__all__ = ["DEFINE", "FEATURE", "is_enabled"]

#: The four bytes, in the order the block emits them.
SIZE = 4
HORIZONTAL, VERTICAL, OFFSET_X, OFFSET_Y = range(SIZE)

#: The editor's asm regions holding the tables, in byte order.
REGION_IDS: tuple[str, ...] = (
    "levels.layer3_horizontal",
    "levels.layer3_vertical",
    "levels.layer3_offset_x",
    "levels.layer3_offset_y",
)

#: The roles the feature declares each table under, in the same order, and
#: the fragment each is emitted from.
ROLES: tuple[str, ...] = (
    "layer3_horizontal",
    "layer3_vertical",
    "layer3_offset_x",
    "layer3_offset_y",
)
FRAGMENTS: tuple[Path, ...] = (
    Path("levels/properties/layer3-horizontal.asm"),
    Path("levels/properties/layer3-vertical.asm"),
    Path("levels/properties/layer3-offset-x.asm"),
    Path("levels/properties/layer3-offset-y.asm"),
)

#: The four labels the fragments carry, without the namespace the placement
#: wraps them in, and the first stub behind the tables -- where the block
#: stops being rows and starts being code.
LABELS: tuple[str, ...] = ("Horizontal", "Vertical", "OffsetX", "OffsetY")
NAMESPACE = "SMW_Layer3Settings"
STUBS_LABEL = f"{NAMESPACE}_Init"

#: How many levels each table holds a byte for, and what the tables come to.
LEVELS = LEVEL_COUNT
TABLE_BYTES = LEVELS
TABLES_BYTES = SIZE * TABLE_BYTES

#: What the whole extended level header's block comes to, its seven tables
#: and their stubs, from ``Config/PackedRuns.asm`` where the placement asserts
#: it. One size on every cartridge. The tables are declared at the level
#: bank's packed head (:data:`smw_tools.levels.PACKED_HEAD`), as though the
#: feature led the bank; ``applied()`` moves them.
BLOCK_BYTES = block("ExtendedLevelHeader")

#: What every shipped row holds: a level that says nothing, and so a level
#: the cartridge places exactly as the stock one does.
DEFAULT = bytes(SIZE)

#: The horizontal byte's bits: ``E`` the level places Layer 3 itself, ``C``
#: Layer 3 drawn through the colour maths, ``hhhhh`` the scroll setting.
ENABLED = 0x80
COLOR_MATH = 0x40

#: The vertical byte's: ``S`` Layer 3 on the subscreen, ``vvvvv`` its scroll
#: setting.
SUBSCREEN = 0x80

#: The five bits either scroll setting is kept in.
SETTING_MASK = 0x1F

#: What the two offsets count in, and how far they reach: a signed byte of
#: 16-pixel steps either way.
OFFSET_UNIT = 16
OFFSET_MIN = -0x80
OFFSET_MAX = 0x7F


@dataclass(frozen=True)
class Settings:
    """One level's four bytes, as the fields they spell."""

    enabled: bool = False
    color_math: bool = False
    subscreen: bool = False
    horizontal: int = 0x00
    vertical: int = 0x00
    offset_x: int = 0
    offset_y: int = 0

    @classmethod
    def read(cls, row: bytes) -> Settings:
        """The settings a level's four table bytes spell."""
        row = bytes(row).ljust(SIZE, b"\x00")
        return cls(
            enabled=bool(row[HORIZONTAL] & ENABLED),
            color_math=bool(row[HORIZONTAL] & COLOR_MATH),
            subscreen=bool(row[VERTICAL] & SUBSCREEN),
            horizontal=row[HORIZONTAL] & SETTING_MASK,
            vertical=row[VERTICAL] & SETTING_MASK,
            offset_x=signed(row[OFFSET_X]),
            offset_y=signed(row[OFFSET_Y]),
        )

    @property
    def row(self) -> bytes:
        """The four table bytes these settings are written as."""
        return bytes(
            (
                (ENABLED if self.enabled else 0)
                | (COLOR_MATH if self.color_math else 0)
                | (self.horizontal & SETTING_MASK),
                (SUBSCREEN if self.subscreen else 0) | (self.vertical & SETTING_MASK),
                self.offset_x & 0xFF,
                self.offset_y & 0xFF,
            )
        )

    def setting(self, axis: int) -> ScrollSetting:
        """The scroll setting on one axis, as :data:`HORIZONTAL` or
        :data:`VERTICAL` names it."""
        return SCROLL_SETTINGS[self.horizontal if axis == HORIZONTAL else self.vertical]

    def placed(self, axis: int, layer1: int) -> int:
        """Where Layer 3 sits on one axis for Layer 1 at ``layer1``, for a
        setting that does not drift.

        The cartridge's arithmetic: a setting that follows the camera places
        the layer at the camera scaled plus the offset, and one that does not
        places it at the offset outright. A self-scrolling setting has no
        answer here -- it sits at Layer 1 plus the offset plus however far it
        has drifted.
        """
        offset = (self.offset_x if axis == HORIZONTAL else self.offset_y) * OFFSET_UNIT
        found = self.setting(axis)
        if found.self_scrolling or not found.scrolls:
            return offset
        return found.scaled(layer1) + offset


def signed(value: int) -> int:
    """An offset byte as the tables hold it, read as the signed count it is."""
    return value - 0x100 if value & 0x80 else value


def rows(tables: bytes) -> tuple[Settings, ...]:
    """Every level's settings, from the four tables laid end to end."""
    return tuple(
        Settings.read(
            bytes(tables[table * TABLE_BYTES + level] for table in range(SIZE))
        )
        for level in range(LEVELS)
    )


# -- what a container carries ----------------------------------------------------

#: Which bypass word each field's bits sit in, and what they are worth there.
#: Lunar Magic spreads its Layer 3 settings across the *high* bytes of the
#: sixteen words a container's ExGFX slot holds, whose low bytes are the
#: graphics files themselves -- so a container that names no file still
#: carries these.
#:
#: Each field is in the **top nibble** of its word's high byte; the low
#: nibble is the file number's own high bits, which is why a word naming no
#: file (``$FFFF``) reads as ones everywhere and why nothing here is read
#: until the enable bit says to.
#:
#: The enable bit is ``LG4``'s ``B``, "advanced bypass settings"; the colour
#: maths and the subscreen are ``SP1``'s ``C`` and ``S``; the horizontal
#: setting is ``SP2``'s ``H`` over ``LG2``'s four bits and the vertical
#: ``SP2``'s ``V`` over ``LG1``'s; the X offset is ``SP1``'s two bits, and
#: the Y offset the eleven spread over ``SP2``, ``SP3``, ``LG3`` and ``LG4``
#: -- of which this cartridge keeps the eight a signed byte of tiles holds.
BYPASS_ENABLED = ("LG4", 0x10)
BYPASS_COLOR_MATH = ("SP1", 0x40)
BYPASS_SUBSCREEN = ("SP1", 0x80)
BYPASS_HORIZONTAL_HIGH = ("SP2", 0x80)
BYPASS_VERTICAL_HIGH = ("SP2", 0x40)
BYPASS_HORIZONTAL = ("LG2", 0xF0)
BYPASS_VERTICAL = ("LG1", 0xF0)
BYPASS_OFFSET_X = ("SP1", 0x30)

#: The Y offset's eleven bits, each field with the place it takes: the
#: format spells them ``YYyyyyYYYYy``, high to low, across four words.
BYPASS_OFFSET_Y: tuple[tuple[str, int, int], ...] = (
    ("SP2", 0x30, 9),
    ("SP3", 0xF0, 5),
    ("LG3", 0xF0, 1),
    ("LG4", 0x80, 0),
)


#: Lunar Magic's Layer 3 scroll value -> this cartridge's setting with the
#: same behaviour, read off the jump tables Lunar Magic's scroll stub indexes
#: (``docs/smw/layer3-settings.md``, *What a container carries*). Its
#: auto-scrolling values (``$06``-``$11``) follow Layer 1 and drift from it
#: at their speed, which is what this cartridge's self-scrolling settings
#: do, so each imports as the self-scrolling setting of the same speed and
#: direction. ``$12``-``$17`` and ``$1B``-``$1F`` are its table's default, a
#: constant scroll.
LUNAR_MAGIC_SCROLL: dict[int, int] = {
    0x00: 0x00, 0x01: 0x01, 0x02: 0x02, 0x03: 0x04, 0x04: 0x03, 0x05: 0x08,
    0x06: 0x10, 0x07: 0x11, 0x08: 0x12, 0x09: 0x13,
    0x0A: 0x16, 0x0B: 0x17, 0x0C: 0x18, 0x0D: 0x19, 0x0E: 0x1A, 0x0F: 0x1B,
    0x10: 0x14, 0x11: 0x15,
    **dict.fromkeys((*range(0x12, 0x18), *range(0x1B, 0x20)), 0x01),
    0x18: 0x05, 0x19: 0x06, 0x1A: 0x07,
}  # fmt: skip

#: Lunar Magic's two-bit X offset, in 16-pixel tiles: ``$00``, ``$40``,
#: ``$80`` and ``$100`` pixels.
LUNAR_MAGIC_OFFSET_X = (0, 4, 8, 16)


def _high(words: bytes, slot: str) -> int:
    """The high byte of one bypass word."""
    at = level_graphics.BYPASS_WORDS.index(slot) * 2 + 1
    return words[at] if at < len(words) else 0x00


def _field(words: bytes, field: tuple[str, int]) -> int:
    slot, mask = field
    value = _high(words, slot) & mask
    while mask and not mask & 1:
        mask >>= 1
        value >>= 1
    return value


def from_bypass(words: bytes) -> Settings:
    """The settings a container's bypass words carry, as this cartridge's.

    Read for an imported container, whose Layer 3 settings are otherwise
    lost. The scroll values go through :data:`LUNAR_MAGIC_SCROLL` and the X
    offset through :data:`LUNAR_MAGIC_OFFSET_X`; the Y offset is already
    16-pixel steps, and is clamped to the signed byte the tables hold.
    """
    if len(words) != level_graphics.BYPASS_BYTES:
        return Settings()
    if not _field(words, BYPASS_ENABLED):
        # The settings sit in the *top nibble* of each high byte, whose low
        # nibble is the file number's own high bits -- so a slot naming no
        # file reads as all ones, and every field but the enable bit is
        # meaningless until that one is set. Which is also what a level with
        # the advanced bypass off means.
        return Settings()
    offset_y = 0
    for slot, mask, shift in BYPASS_OFFSET_Y:
        offset_y |= _field(words, (slot, mask)) << shift
    return Settings(
        enabled=bool(_field(words, BYPASS_ENABLED)),
        color_math=bool(_field(words, BYPASS_COLOR_MATH)),
        subscreen=bool(_field(words, BYPASS_SUBSCREEN)),
        horizontal=LUNAR_MAGIC_SCROLL[
            _field(words, BYPASS_HORIZONTAL)
            | _field(words, BYPASS_HORIZONTAL_HIGH) << 4
        ],
        vertical=LUNAR_MAGIC_SCROLL[
            _field(words, BYPASS_VERTICAL) | _field(words, BYPASS_VERTICAL_HIGH) << 4
        ],
        offset_x=LUNAR_MAGIC_OFFSET_X[_field(words, BYPASS_OFFSET_X)],
        offset_y=_clamp(_signed_eleven(offset_y)),
    )


def _signed_eleven(value: int) -> int:
    """Lunar Magic's Y offset is eleven bits, signed."""
    value &= 0x7FF
    return value - 0x800 if value & 0x400 else value


def _clamp(value: int) -> int:
    """As far as a signed byte of tiles reaches, which is what the tables
    hold: an offset past it is kept at the end of the range rather than
    wrapping into its own opposite."""
    return max(OFFSET_MIN, min(OFFSET_MAX, value))
