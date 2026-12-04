"""Lunar Magic level compatibility: a level's own Lunar Magic settings, the
Layer 2 scroll settings they carry, and the cartridge's arrival table.

Under the ``lunar-magic-levels`` feature (``Config/LunarMagicLevels.asm``)
the cartridge places the player by one row of an **arrival table** at every
load -- :mod:`smw_tools.arrivals` has the row, and the three packings Lunar
Magic spreads the same fields across -- and holds three ``$200``-byte tables
of what is the level's own rather than an arrival's: the scroll byte, the
background byte and the sprite spawn byte, one fragment each under
``levels/properties/``, the editor's asm regions :data:`REGION_IDS`. A level
whose scroll byte has :data:`SEPARATE_SCROLL` set takes the header's nibble
whole as its horizontal setting and the byte's low five bits as its vertical
one, and either setting is one of the thirty-two :data:`SCROLL_SETTINGS`
rather than the stock game's four.

This module carries the tables' shape and defaults, where a level container
keeps the bytes, the settings' names and the scaling the cartridge applies,
so the editor can read a container, write the tables and say what a setting
does without a build. The layout the config fixes is restated here and held
against the config's own literals by a test.

**The bytes live in the cartridge's tables, and a container carries Lunar
Magic's packing of them.** A ``.mwl`` of format 3 keeps four bytes in its
level-information slot beside the stock four -- Lunar Magic's own, which mix
the level's settings with its main entrance's bits. :func:`slot_settings`
reads the level's three out of them and :func:`slot_main` the main entrance;
the tables are what the build assembles.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from . import arrivals
from .arrivals import Arrival
from .asm_defines import block
from .bases import RomBase
from .levels import LEVEL_COUNT
from .lunar_magic_container import (
    INFO_BYTES,  # noqa: F401 -- the slot's format, for what imports it here
    INFO_FORMAT,  # noqa: F401
    INFO_SLOT,
    info_bytes,
    info_with_bytes,
    slot,
)

#: The feature under which the tables exist, by id -- the same string
#: :data:`smw_tools.features.LUNAR_MAGIC_LEVELS` declares, spelled here so
#: this module's imports stay its own.
FEATURE = "lunar-magic-levels"

#: The asar define the config guards.
DEFINE = "Define_SMW_LunarMagicLevels"

#: A level's three bytes, in the order the config places their tables: the
#: scroll byte, the background byte, the sprite spawn byte.
SIZE = 3
SCROLL, BACKGROUND, SPAWN = range(SIZE)

#: The editor's asm regions holding the per-level tables, in byte order --
#: one fragment per table under ``levels/properties/`` -- and the arrival
#: table's, behind them.
REGION_IDS: tuple[str, ...] = (
    "levels.lunar_magic_scroll",
    "levels.lunar_magic_background",
    "levels.lunar_magic_spawn",
)
ARRIVALS_REGION_ID = "levels.arrivals"

#: The roles the feature declares each table under, in the same order, and
#: the fragment each is emitted from.
ROLES: tuple[str, ...] = (
    "lunar_magic_scroll",
    "lunar_magic_background",
    "lunar_magic_spawn",
)
ARRIVALS_ROLE = "arrivals"
FRAGMENTS: tuple[Path, ...] = (
    Path("levels/properties/lunar-magic-scroll.asm"),
    Path("levels/properties/lunar-magic-background.asm"),
    Path("levels/properties/lunar-magic-spawn.asm"),
)
ARRIVALS_FRAGMENT = Path("levels/properties/arrivals.asm")

#: The labels the fragments carry, without the ``SMW_LunarMagicLevels``
#: namespace the placement wraps them in.
LABELS: tuple[str, ...] = ("Scroll", "Background", "Spawn")
ARRIVALS_LABEL = "Arrivals"
NAMESPACE = "SMW_LunarMagicLevels"

#: The first stub behind the tables, which is where the block stops being
#: rows and starts being code -- the label the memory map cuts the block
#: at. The config's placement lays it directly after the arrival table.
STUBS_LABEL = f"{NAMESPACE}_SecondaryArrival"

#: How many levels each per-level table holds a byte for, the tables' size,
#: and the whole of the block's rows: the three tables and the arrival
#: table behind them.
LEVELS = LEVEL_COUNT
TABLE_BYTES = LEVELS
TABLES_BYTES = SIZE * TABLE_BYTES + arrivals.TABLE_BYTES

#: What a level Lunar Magic has not touched holds -- and what every row of
#: the shipped fragments does: the scroll byte's auto-set-screens flag
#: alone, the stock background's twenty-seven rows less one, and no spawn
#: settings.
DEFAULT = bytes((0x20, 0x1A, 0x00))

#: The scroll byte's bits: ``S``, the level scrolls Layer 2 by the two
#: settings of its own; ``H``, the horizontal one's fifth bit, over the
#: header's nibble; ``C``, the tool's auto-set-screens flag, which the game
#: never reads; and the five bits of the vertical setting.
SEPARATE_SCROLL = 0x80
HORIZONTAL_HIGH = 0x40
AUTO_SCREENS = 0x20
VERTICAL_SCROLL_MASK = 0x1F

#: The background byte's bits: ``O`` Layer 2 placed from Layer 1 rather than
#: from its own height, and ``ooooo`` the background's rows less one -- or,
#: with ``O`` set, its offset from the camera in rows: ``$00``-``$0F`` that
#: many down, ``$11``-``$1F`` counting back from ``$20``, and ``$10`` the
#: layer at the level's top outright, the wiki's "absolute 0" -- measured so
#: against Lunar Magic 3.63. Read where an arrival places the camera from
#: the player.
BACKGROUND_RELATIVE = 0x80
BACKGROUND_ROWS_MASK = 0x1F
BACKGROUND_TOP = 0x10

#: The spawn byte's bits: ``TT``, which vertical spawn window the level's
#: sprites keep to under Lunar Magic's list format, and ``t``, the
#: smart-spawn flag the cartridge does not read.
SPAWN_WINDOW_MASK = 0x03
SMART_SPAWN = 0x04
SPAWN_MASK = SPAWN_WINDOW_MASK | SMART_SPAWN

#: The block's whole size, the tables and the stubs, from
#: ``Config/PackedRuns.asm`` where the placement asserts it. One size on every
#: cartridge. The tables are declared at the level bank's packed head
#: (:data:`smw_tools.levels.PACKED_HEAD`), as though the feature led the bank;
#: ``applied()`` moves them.
BLOCK_BYTES = block("LunarMagicLevels")
STUB_BYTES = BLOCK_BYTES - TABLES_BYTES

# -- the settings ----------------------------------------------------------------


@dataclass(frozen=True)
class ScrollSetting:
    """One of the thirty-two Layer 2 scroll settings, as the cartridge
    applies it.

    ``shift`` is how many places Layer 1's position is shifted right to
    place Layer 2 -- zero for constant -- for a setting that scales; ``fast``
    is the one ratio that is not a shift, six fifths; ``speed`` is a
    self-scrolling setting's speed in 256ths of a pixel a frame, signed,
    rightwards or downwards positive. A setting with none of the three
    leaves the layer where the load put it.
    """

    value: int
    name: str
    shift: int | None = None
    fast: bool = False
    speed: int | None = None

    @property
    def scrolls(self) -> bool:
        """Whether the layer moves at all under this setting."""
        return self.shift is not None or self.fast or self.speed is not None

    @property
    def self_scrolling(self) -> bool:
        """Whether the layer moves on its own rather than with the camera."""
        return self.speed is not None

    def scaled(self, position: int) -> int:
        """Layer 2's position for Layer 1 at ``position``, for a setting
        that scales -- the shift, or the position plus a fifth of it; the
        position itself for one that does not."""
        if self.shift is not None:
            return position >> self.shift
        if self.fast:
            return position + position // 5
        return position


#: The six self-scrolling speeds, in 256ths of a pixel a frame: the slowest
#: is the fog and goldfish's, ``$100`` the tides', the fastest the fast
#: background scroll sprite's.
SELF_SCROLL_SPEEDS: tuple[int, ...] = (0x40, 0x80, 0x100, 0x200, 0x300, 0x400)
FIRST_SELF_SCROLL = 0x10


def _settings() -> tuple[ScrollSetting, ...]:
    scaled = (
        ScrollSetting(0x00, "None"),
        ScrollSetting(0x01, "Constant (1:1)", shift=0),
        ScrollSetting(0x02, "Medium (1:2)", shift=1),
        ScrollSetting(0x03, "Slow (1:32)", shift=5),
        ScrollSetting(0x04, "Medium 2 (1:4)", shift=2),
        ScrollSetting(0x05, "Medium 3 (1:8)", shift=3),
        ScrollSetting(0x06, "Medium 4 (1:16)", shift=4),
        ScrollSetting(0x07, "Slow 2 (1:64)", shift=6),
        ScrollSetting(0x08, "Fast (6:5)", fast=True),
    )
    unused = tuple(
        ScrollSetting(value, f"None (${value:02X})")
        for value in range(0x09, FIRST_SELF_SCROLL)
    )
    ahead = tuple(
        ScrollSetting(
            FIRST_SELF_SCROLL + index,
            f"Auto-scroll forward, {speed / 256:g} px/frame",
            speed=speed,
        )
        for index, speed in enumerate(SELF_SCROLL_SPEEDS)
    )
    back = tuple(
        ScrollSetting(
            FIRST_SELF_SCROLL + len(SELF_SCROLL_SPEEDS) + index,
            f"Auto-scroll back, {speed / 256:g} px/frame",
            speed=-speed,
        )
        for index, speed in enumerate(SELF_SCROLL_SPEEDS)
    )
    idle = tuple(
        ScrollSetting(value, f"Auto-scroll, no speed (${value:02X})", speed=0)
        for value in range(FIRST_SELF_SCROLL + 2 * len(SELF_SCROLL_SPEEDS), 0x20)
    )
    return (*scaled, *unused, *ahead, *back, *idle)


#: The thirty-two settings, indexed by value. The first four are the stock
#: game's four -- the pair tables in ``SMW_SpecifySublevelToLoad`` hold
#: those values -- and the rest are Lunar Magic's.
SCROLL_SETTINGS: tuple[ScrollSetting, ...] = _settings()

#: How many settings there are, which is what a five-bit field holds.
SETTINGS = len(SCROLL_SETTINGS)


def setting(value: int) -> ScrollSetting:
    """The setting numbered ``value``, refusing one past the five bits."""
    if not 0 <= value < SETTINGS:
        raise ValueError(f"a scroll setting is 0-{SETTINGS - 1}, not {value}")
    return SCROLL_SETTINGS[value]


def scroll_settings(scroll: int, header1: int) -> tuple[int, int]:
    """The horizontal and vertical setting a level runs with: from its
    scroll byte and its first secondary-header byte, both as the tables
    hold them. With :data:`SEPARATE_SCROLL` set the header's high nibble is
    the horizontal setting, under :data:`HORIZONTAL_HIGH` as its fifth bit,
    and the byte's low five bits the vertical;
    clear, that nibble picks a pair out of the cartridge's two pair tables,
    which is the stock game's reading and :func:`paired_settings`'s."""
    nibble = (header1 >> 4) & 0x0F
    if scroll & SEPARATE_SCROLL:
        high = 0x10 if scroll & HORIZONTAL_HIGH else 0x00
        return high | nibble, scroll & VERTICAL_SCROLL_MASK
    return paired_settings(nibble)


#: The pair tables as the feature's build holds them: the stock eight pairs,
#: then the four Lunar Magic added -- each a variable horizontal with a
#: vertical medium 2, medium 3, medium 4 and slow 2 -- and four that do not
#: scroll. Horizontal first, indexed by the header's nibble.
PAIRS: tuple[tuple[int, int], ...] = (
    (2, 3), (2, 1), (1, 1), (0, 0), (1, 0), (2, 2), (1, 2), (0, 1),
    (2, 4), (2, 5), (2, 6), (2, 7), (0, 0), (0, 0), (0, 0), (0, 0),
)  # fmt: skip


def paired_settings(nibble: int) -> tuple[int, int]:
    """The horizontal and vertical setting the header's scroll nibble picks
    out of the pair tables, on a cartridge with the feature."""
    return PAIRS[nibble & 0x0F]


# -- the bytes in a container ----------------------------------------------------

#: Lunar Magic's own four bytes, as a container holds them and as its ROM
#: tables do: ``IWPXXtTT``, ``SHCvvvvv``, ``OFYYYYYY`` and ``RL-ooooo`` --
#: the level's three and the main entrance's flags and high position bits,
#: mixed.
CONTAINER_BYTES = 4

#: Where a container of format 3 keeps those four in its level-information
#: slot (:data:`smw_tools.lunar_magic_container.INFO_SLOT`): the first after
#: the level number and the stock four, then -- past the midway bytes and
#: one the tool keeps for itself -- the third and fourth, the tool's
#: horizontal level mode, and the second. In byte order, as offsets into
#: the slot.
INFO_OFFSETS: tuple[int, ...] = (0x06, 0x11, 0x0E, 0x0F)

#: Where the slot keeps the stock secondary header's four bytes.
HEADER_INFO_OFFSETS: tuple[int, ...] = (0x02, 0x03, 0x04, 0x05)


def settings_of(held: Sequence[int]) -> bytes:
    """A level's three bytes out of Lunar Magic's four: the scroll byte
    whole, ``O`` and the background's rows, and the spawn bits."""
    entrance, scroll, entrance_y, background = _four(held)
    return bytes(
        (
            scroll,
            (entrance_y & BACKGROUND_RELATIVE) | (background & BACKGROUND_ROWS_MASK),
            entrance & SPAWN_MASK,
        )
    )


def onto_container_bytes(held: Sequence[int], settings: Sequence[int]) -> bytes:
    """Lunar Magic's four bytes with a level's three written over their own
    bits, and the main entrance's left as they were."""
    entrance, _scroll, entrance_y, background = _four(held)
    scroll, level_background, spawn = check(settings)
    return bytes(
        (
            (entrance & ~SPAWN_MASK & 0xFF) | (spawn & SPAWN_MASK),
            scroll,
            (entrance_y & ~BACKGROUND_RELATIVE & 0xFF)
            | (level_background & BACKGROUND_RELATIVE),
            (background & ~BACKGROUND_ROWS_MASK & 0xFF)
            | (level_background & BACKGROUND_ROWS_MASK),
        )
    )


def slot_bytes(format: int, info: bytes) -> bytes | None:
    """Lunar Magic's four bytes as a container's level-information slot
    carries them, given the file's format byte and the slot whole, or
    ``None`` for a container that carries none: a format before 3, a slot
    that is not the tool's sixty-four bytes, or four bytes all zero -- which
    no format-3 file writes, an untouched level's being ``00 20 00 1A``."""
    found = info_bytes(format, info, INFO_OFFSETS)
    return None if found == bytes(CONTAINER_BYTES) else found


def container_settings(container: Path | bytes) -> bytes | None:
    """The three bytes a ``.mwl`` carries for its level, or ``None`` for a
    file that is not a container or carries none (:func:`slot_bytes`)."""
    data = container.read_bytes() if isinstance(container, Path) else bytes(container)
    info = slot(data, INFO_SLOT)
    return None if info is None else slot_settings(data[3], info)


def slot_settings(format: int, info: bytes) -> bytes | None:
    """The three bytes a container's level-information slot carries for its
    level -- what :func:`container_settings` reads once it has found the
    slot, for a caller that already holds the pieces. ``None`` on the same
    terms."""
    found = slot_bytes(format, info)
    return None if found is None else settings_of(found)


def with_container_settings(info: bytes, settings: Sequence[int]) -> bytes:
    """``info`` -- a container's sixty-four-byte level-information slot --
    with a level's three bytes written into Lunar Magic's four where a
    format-3 file keeps them; the main entrance's bits there, and every
    other byte, as they were."""
    held = check(settings)
    current = bytes(info[at] for at in INFO_OFFSETS) if len(info) == INFO_BYTES else b""
    if len(current) != CONTAINER_BYTES:
        return info_with_bytes(info, INFO_OFFSETS, bytes(CONTAINER_BYTES))
    return info_with_bytes(info, INFO_OFFSETS, onto_container_bytes(current, held))


def slot_main(format: int, info: bytes) -> Arrival | None:
    """The main entrance a container's level-information slot spells: the
    stock secondary header's four bytes with Lunar Magic's four over them,
    or ``None`` on :func:`slot_bytes`' terms -- a format-2 file's header
    bytes are the stock entrance, which the cartridge's own rows already
    hold for the level it was saved from."""
    found = slot_bytes(format, info)
    if found is None:
        return None
    return arrivals.from_main(bytes(info[at] for at in HEADER_INFO_OFFSETS), found)


def with_container_main(info: bytes, arrival: Arrival) -> bytes:
    """``info`` with ``arrival`` written as the level's main entrance: over
    the entrance bits of the stock four and of Lunar Magic's four, the
    level's own bits in both as they were."""
    if len(info) != INFO_BYTES:
        raise ValueError(
            f"a level-information slot is {INFO_BYTES} bytes, not {len(info)}"
        )
    header, held = arrivals.onto_main(
        arrival,
        bytes(info[at] for at in HEADER_INFO_OFFSETS),
        bytes(info[at] for at in INFO_OFFSETS),
    )
    return info_with_bytes(
        info_with_bytes(info, HEADER_INFO_OFFSETS, header), INFO_OFFSETS, held
    )


def _four(held: Sequence[int]) -> tuple[int, int, int, int]:
    values = tuple(held)
    if len(values) != CONTAINER_BYTES:
        raise ValueError(
            f"Lunar Magic's bytes are {CONTAINER_BYTES}, not {len(values)}"
        )
    return values  # type: ignore[return-value]


def check(settings: Sequence[int]) -> bytes:
    """``settings`` as the tables hold them, refusing the wrong length."""
    held = bytes(settings)
    if len(held) != SIZE:
        raise ValueError(f"the settings are {SIZE} bytes, not {len(held)}")
    return held


def is_enabled(base: RomBase) -> bool:
    """Whether ``base`` carries the tables -- see :data:`FEATURE`."""
    return FEATURE in base.features
