"""Lunar Magic's ExAnimation, read out of a hack's ROM or a level container,
and the cartridge's frame-by-frame behaviour as a pure model.

Lunar Magic 1.60 and later replace the game's per-frame tile animation with
its own engine, installed lazily the first time a level is given an
animation. This module reads what that engine reads, found the way its code
finds it, and nothing else:

- **The level engine's init** is the `JSL` Lunar Magic writes at
  `SMW_BeginLoadingLevelData_LM160Hijack_InitializeLevelExAnimations`
  (`$0583AD`); a stock `SEP` there is a ROM without the engine. The init's
  own instructions carry every other address as an operand: the 512-byte
  settings table (``PTLG----`` per level), the four alternate-file pointers,
  the global table's address as two immediates, and the 512 three-byte
  level pointers (a pointer whose upper word is zero is no table).
- **The overworld engine's init** is the `JSL` at
  `SMW_OverworldTileAnimations_ShiftWaterTiles` (`$048086`), the same code
  shape over seven submap tables and an overworld global table of its own.

A table is ``SS EE CCcc IIii MMmm`` then one byte per bit set in ``MMmm``,
then ``SS`` sixteen-bit indices -- relative to the first index, zero for a
slot not in use -- and each slot ``AA TT FF DDdd`` and its frame words.
:class:`Table`, :class:`Slot`, :data:`TYPES` and :class:`Trigger` decode
every field; :func:`step` and :func:`frame_writes` are what the engine does
with them, read from its code in five hacks (3.40-3.63) and checked against
their VRAM and CGRAM in the emulator.

Every read is bounded: a table is read inside the ROM-mapped part of its
bank, a slot inside its table, an alternate file inside its RATS block, and
anything the engine would misread -- a type that dispatches past the type
table, a trigger past the trigger table, more slots than the engine keeps
counters for -- is refused with :class:`ExAnimationError`.
"""

from __future__ import annotations

import enum
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace

from .lunar_magic_rom import Layout

# -- where the engine keeps things -------------------------------------------

#: `SMW_BeginLoadingLevelData_LM160Hijack_InitializeLevelExAnimations`:
#: `JSL init` with the engine, `SEP #$30` without.
LEVEL_HOOK = 0x0583AD
#: `SMW_OverworldTileAnimations_ShiftWaterTiles`: `JSL init` with the
#: overworld engine.
OVERWORLD_HOOK = 0x048086

_JSL, _LDA_LONG_X, _LDA_IMM = 0x22, 0xBF, 0xA9

#: Offsets into the level init of the instructions whose operands locate the
#: tables, with the opcode each must be.
_LEVEL_CODE = {
    "settings": (0x45, _LDA_LONG_X),
    "global_high": (0x5A, _LDA_IMM),
    "global_low": (0x64, _LDA_IMM),
    "alternate": (0xB4, _LDA_LONG_X),
    "pointers": (0xE9, _LDA_LONG_X),
}
_OVERWORLD_CODE = {
    "settings": (0x49, _LDA_LONG_X),
    "global_high": (0x56, _LDA_IMM),
    "global_low": (0x60, _LDA_IMM),
    "alternate": (0xB0, _LDA_LONG_X),
    "pointers": (0xE0, _LDA_LONG_X),
}

LEVELS = 0x200
#: The overworld engine indexes its pointers by the player's submap.
SUBMAPS = 7
#: Alternate files a table may name with ``EE``.
ALTERNATE_FILES = 4
#: Slots a table may hold: the engine keeps 32 frame counters per table, at
#: `$7FC080` for the level's and `$7FC0A0` for the global one.
MAX_SLOTS = 32
#: Manual triggers and their frame bytes at `$7FC070`.
MANUAL_TRIGGERS = 16

_HEADER = 8
_SLOT_HEADER = 5
_RATS = b"STAR"


class ExAnimationError(ValueError):
    """Data this module refuses, with the reason."""


# -- the settings byte -------------------------------------------------------


class Setting(enum.IntFlag):
    """A level's byte in the settings table (``PTLG----``), also the first
    byte of a container's ExAnimation region."""

    #: The stock flashing colour `$64` is not written.
    NO_STOCK_PALETTE = 0x80
    #: `SMW_LevelTileAnimations_Main` is not called.
    NO_STOCK_TILES = 0x40
    #: The level's table is not run.
    NO_LEVEL = 0x20
    #: The global table is not run.
    NO_GLOBAL = 0x10


# -- types -------------------------------------------------------------------


class Kind(enum.Enum):
    """What a slot type writes."""

    #: Nothing: type `$00`, an empty slot.
    NONE = "none"
    #: Tiles into VRAM, by DMA, from WRAM or an alternate file.
    TILES = "tiles"
    #: Colours into CGRAM only.
    COLOURS = "colours"
    #: Colours into both palette mirrors, then CGRAM from the copy.
    MIRRORED_COLOURS = "mirrored colours"
    #: The background colour mirrors, which the game turns into the fixed
    #: colour every frame. No DMA.
    BACKGROUND = "background colour"
    #: A run of colours turned one place in both mirrors, then CGRAM.
    ROTATION = "rotation"


@dataclass(frozen=True)
class Type:
    """One value of a slot's ``AA``."""

    number: int
    kind: Kind
    #: Bytes per row for :attr:`Kind.TILES`.
    row_bytes: int = 0
    #: Rows for :attr:`Kind.TILES`; the second lands `$100` words below the
    #: first, one row of a 4bpp graphics slot.
    rows: int = 1
    #: Holds its frame while the goal's timer (`$1493`) runs.
    held_at_goal: bool = False
    #: Rotation: +1 moves each colour up one (the last to the first), -1 down.
    direction: int = 0
    #: Rotation: a trigger that is on turns the other way rather than
    #: stopping the turn.
    reverses: bool = False

    @property
    def upload_bytes(self) -> int:
        return self.row_bytes * self.rows


def _tile_types() -> dict[int, Type]:
    sizes = (0x20, 0x40, 0x60, 0x80, 0xA0, 0xC0, 0xE0, 0x100,
             0x180, 0x200, 0x280, 0x300, 0x380, 0x400, 0x10)  # fmt: skip
    out = {n + 1: Type(n + 1, Kind.TILES, size) for n, size in enumerate(sizes)}
    for number, size in ((0x10, 0x20), (0x11, 0x40), (0x12, 0x80)):
        out[number] = Type(number, Kind.TILES, size, rows=2)
    return out


#: Every type the engine's dispatch table at `init+$B4A` reaches with code of
#: its own: `$01`-`$0E` 1-8, 12, 16, 20, 24, 28 and 32 4bpp tiles in a row,
#: `$0F` sixteen bytes (one 2bpp tile), `$10`-`$12` one, two and four 4bpp
#: tiles over two rows; `$13`-`$1B` the colour kinds.
TYPES: Mapping[int, Type] = {
    0x00: Type(0x00, Kind.NONE),
    **_tile_types(),
    0x13: Type(0x13, Kind.COLOURS),
    0x14: Type(0x14, Kind.MIRRORED_COLOURS),
    0x15: Type(0x15, Kind.MIRRORED_COLOURS, held_at_goal=True),
    0x16: Type(0x16, Kind.BACKGROUND),
    0x17: Type(0x17, Kind.BACKGROUND, held_at_goal=True),
    0x18: Type(0x18, Kind.ROTATION, direction=1),
    0x19: Type(0x19, Kind.ROTATION, direction=1, reverses=True),
    0x1A: Type(0x1A, Kind.ROTATION, direction=-1),
    0x1B: Type(0x1B, Kind.ROTATION, direction=-1, reverses=True),
}


# -- triggers ----------------------------------------------------------------


class TriggerKind(enum.Enum):
    """How a slot's ``TT`` decides what the slot does on its frame."""

    #: `$00`: every frame of the list, in turn.
    ALWAYS = "always"
    #: The second half of the frame list while a condition holds, the first
    #: otherwise; the slot's counter runs either way.
    CONDITION = "condition"
    #: Plays the list once, from the first frame the condition holds, and
    #: stays on the last frame; nothing is uploaded while it does not hold.
    CONDITION_ONCE = "condition, once"
    #: `$0F`: the counter of the table's slot ``n & ~7``, stepped, and the
    #: second half of the list.
    SHARED_COUNTER = "shared counter"
    #: `$09`-`$0E`: no code of their own; behave as a condition always on.
    UNASSIGNED = "unassigned"
    #: `$10`-`$1F`: the frame a byte at `$7FC070+n` names, uploaded when
    #: it changes.
    MANUAL = "manual"
    #: `$20`-`$2F`: a condition on bit ``n`` of `$7FC0FC`.
    CUSTOM = "custom"
    #: `$30`-`$4F`: plays once while bit ``n`` of `$7FC0F8` is set, then
    #: clears it.
    ONE_SHOT = "one-shot"


#: The conditions behind triggers `$01`-`$08`, as game RAM.
CONDITIONS = {
    0x01: "blue P-switch timer `$14AD` running",
    0x02: "silver P-switch timer `$14AE` running",
    0x03: "ON/OFF switch off (`$14AF` non-zero)",
    0x04: "star timer `$1490` running",
    0x05: "time under 100 (`$0F31` zero)",
    0x06: "time under 100 (`$0F31` zero)",
    0x07: "five dragon coins (`$1420` >= 5)",
    0x08: "five dragon coins (`$1420` >= 5)",
}

_LAST_TRIGGER = 0x4F


@dataclass(frozen=True)
class Trigger:
    """One value of a slot's ``TT``."""

    number: int

    def __post_init__(self) -> None:
        if not 0 <= self.number <= _LAST_TRIGGER:
            raise ExAnimationError(
                f"trigger ${self.number:02X} is past the engine's trigger table"
            )

    @property
    def kind(self) -> TriggerKind:
        n = self.number
        if n == 0:
            return TriggerKind.ALWAYS
        if n in (0x06, 0x08):
            return TriggerKind.CONDITION_ONCE
        if n <= 0x08:
            return TriggerKind.CONDITION
        if n <= 0x0E:
            return TriggerKind.UNASSIGNED
        if n == 0x0F:
            return TriggerKind.SHARED_COUNTER
        if n <= 0x1F:
            return TriggerKind.MANUAL
        if n <= 0x2F:
            return TriggerKind.CUSTOM
        return TriggerKind.ONE_SHOT

    @property
    def index(self) -> int:
        """The manual byte, custom bit or one-shot bit it reads."""
        return {
            TriggerKind.MANUAL: self.number - 0x10,
            TriggerKind.CUSTOM: self.number - 0x20,
            TriggerKind.ONE_SHOT: self.number - 0x30,
        }.get(self.kind, 0)

    @property
    def frame_sets(self) -> int:
        """How many runs of frame words the slot carries: two for a trigger
        that picks between them."""
        two = (
            TriggerKind.CONDITION,
            TriggerKind.CUSTOM,
            TriggerKind.SHARED_COUNTER,
            TriggerKind.UNASSIGNED,
        )
        return 2 if self.kind in two else 1

    @property
    def needs_hack_code(self) -> bool:
        """Whether only code outside the stock game sets its state."""
        return self.kind in (
            TriggerKind.MANUAL,
            TriggerKind.CUSTOM,
            TriggerKind.ONE_SHOT,
        )


# -- slots and tables --------------------------------------------------------


@dataclass(frozen=True)
class Slot:
    """One animation slot, every field decoded and its bytes kept."""

    #: The slot's number in its table, 0-31: it runs on frames whose
    #: counter `$14` is congruent to it modulo 8.
    number: int
    #: Where its bytes start, as an offset from the table's first byte.
    offset: int
    type: Type
    trigger: Trigger
    #: ``FF``: the frame count less one.
    last_frame: int
    #: ``DDdd`` as stored.
    destination: int
    #: Every frame word, both runs for a two-run trigger.
    frames: tuple[int, ...]
    raw: bytes

    @property
    def frame_count(self) -> int:
        return self.last_frame + 1

    @property
    def alternate(self) -> bool:
        """Frames come from the table's alternate file, as offsets into it,
        rather than from WRAM bank `$7E`. Never for a single colour."""
        if self.type.kind is Kind.TILES:
            return bool(self.destination & 0x8000)
        if self.type.kind in (Kind.COLOURS, Kind.MIRRORED_COLOURS):
            return self.colours > 1 and bool(self.destination & 0x8000)
        return False

    @property
    def vram_address(self) -> int:
        """The VRAM word address the first row lands at."""
        return self.destination & 0x7FFF

    @property
    def colour(self) -> int:
        """The first CGRAM colour a colour kind writes."""
        return self.destination & 0xFF

    @property
    def colours(self) -> int:
        """How many colours a colour kind writes; one means each frame word
        is the colour itself."""
        return (self.destination >> 8 & 0x7F) + 1

    def frame(self, index: int, second: bool = False) -> int:
        """Frame ``index``'s word, from the second run when ``second``."""
        return self.frames[index + (self.frame_count if second else 0)]


@dataclass(frozen=True)
class Table:
    """One table: a level's, a submap's or a global one."""

    #: ``SS``: one more than the highest slot in use.
    count: int
    #: ``EE``: the alternate file, 0-3, a slot with :attr:`Slot.alternate`
    #: reads. Lunar Magic writes `$FF` for none; the engine then computes a
    #: pointer past the four, harmless while no slot reads it.
    alternate_file: int
    #: ``CCcc``: custom triggers the load leaves as they were.
    custom_kept: int
    #: ``IIii``: the other custom triggers' state after the load.
    custom_initial: int
    #: ``MMmm``: manual triggers the load sets.
    manual_mask: int
    #: (manual trigger, frame byte) for each bit of :attr:`manual_mask`.
    manual_initial: tuple[tuple[int, int], ...]
    #: The ``SS`` index words, zero for a slot not in use.
    indices: tuple[int, ...]
    slots: tuple[Slot, ...]
    raw: bytes
    #: Where the table is in the ROM, or ``None`` read from a container.
    address: int | None = None

    def slot(self, number: int) -> Slot | None:
        return next((s for s in self.slots if s.number == number), None)


_READS = (Kind.TILES, Kind.COLOURS, Kind.MIRRORED_COLOURS)


def _slot_length(type_: Type, trigger: Trigger, last_frame: int) -> int:
    if type_.kind in (Kind.ROTATION, Kind.NONE):
        return _SLOT_HEADER
    return _SLOT_HEADER + 2 * (last_frame + 1) * trigger.frame_sets


def parse_table(data: bytes, address: int | None = None) -> Table:
    """The table whose bytes start ``data``; ``data`` may run past its end.

    :class:`ExAnimationError` for a table the engine would misread."""
    if len(data) < _HEADER:
        raise ExAnimationError("a table is at least eight bytes")
    count, alternate = data[0], data[1]
    if count > MAX_SLOTS:
        raise ExAnimationError(
            f"{count} slots: the engine keeps counters for {MAX_SLOTS}"
        )
    word = lambda at: data[at] | data[at + 1] << 8  # noqa: E731
    kept, initial, mask = word(2), word(4), word(6)
    at = _HEADER
    manual = []
    for n in range(MANUAL_TRIGGERS):
        if mask >> n & 1:
            if at >= len(data):
                raise ExAnimationError("the manual trigger bytes run past the data")
            manual.append((n, data[at]))
            at += 1
    base = at
    if base + 2 * count > len(data):
        raise ExAnimationError("the slot indices run past the data")
    indices = tuple(word(base + 2 * n) for n in range(count))
    end = base + 2 * count
    slots = []
    for number, index in enumerate(indices):
        if not index:
            continue
        start = base + index
        if start + _SLOT_HEADER > len(data):
            raise ExAnimationError(
                f"slot {number}'s index ${index:04X} is past the data"
            )
        number_type = data[start]
        if number_type not in TYPES:
            raise ExAnimationError(
                f"slot {number}'s type ${number_type:02X} has no code"
            )
        type_, trigger, last = (
            TYPES[number_type],
            Trigger(data[start + 1]),
            data[start + 2],
        )
        length = _slot_length(type_, trigger, last)
        if start + length > len(data):
            raise ExAnimationError(f"slot {number}'s frames run past the data")
        alternate_flag = data[start + 4] & 0x80 and (
            type_.kind is Kind.TILES or data[start + 4] & 0x7F
        )
        if alternate_flag and alternate >= ALTERNATE_FILES and type_.kind in _READS:
            raise ExAnimationError(
                f"slot {number} reads alternate file {alternate}, "
                "past the four pointers"
            )
        raw = bytes(data[start : start + length])
        frames = tuple(raw[k] | raw[k + 1] << 8 for k in range(_SLOT_HEADER, length, 2))
        slots.append(
            Slot(number, start, type_, trigger, last, raw[3] | raw[4] << 8, frames, raw)
        )
        end = max(end, start + length)
    return Table(
        count, alternate, kept, initial, mask, tuple(manual), indices, tuple(slots),
        bytes(data[:end]), address,
    )  # fmt: skip


# -- reading a ROM -----------------------------------------------------------


@dataclass(frozen=True)
class Engine:
    """One installed engine -- the level one or the overworld one -- and
    every table it reads."""

    #: The init routine the hook calls.
    init: int
    settings_address: int
    #: The settings bytes, one per level or submap.
    settings: bytes
    #: The four alternate files' pointers, ``None`` for none.
    alternate_pointers: tuple[int | None, ...]
    global_table: Table | None
    #: Level (or submap) number -> its table, for those that have one.
    tables: Mapping[int, Table] = field(default_factory=dict)
    pointers_address: int = 0


@dataclass(frozen=True)
class ExAnimation:
    """A ROM's ExAnimation: the level engine and, when installed, the
    overworld's."""

    level: Engine | None
    overworld: Engine | None


def _offset(layout: Layout, address: int) -> int:
    offset = layout.offset(address)
    if offset is None:
        raise ExAnimationError(f"${address:06X} reaches no ROM")
    return offset


def _bytes(image: bytes, layout: Layout, address: int, length: int) -> bytes:
    """``length`` bytes from ``address``, refused when they leave the
    ROM-mapped part of the bank -- the engine reads ``[ptr],y`` with
    nothing that would carry it into the next bank's ROM."""
    if length and (address & 0xFFFF) + length > 0x10000:
        raise ExAnimationError(f"${address:06X}+${length:X} leaves its bank")
    first = _offset(layout, address)
    if length and _offset(layout, address + length - 1) != first + length - 1:
        raise ExAnimationError(f"${address:06X}+${length:X} is not contiguous ROM")
    if first + length > len(image):
        raise ExAnimationError(f"${address:06X}+${length:X} is past the image")
    return bytes(image[first : first + length])


def _available(image: bytes, layout: Layout, address: int, cap: int) -> bytes:
    """Up to ``cap`` contiguous ROM bytes from ``address``, within its bank."""
    first = _offset(layout, address)
    room = 0x10000 - (address & 0xFFFF)
    if layout.offset(address | 0xFFFF) is None:
        room = 0x8000 - (address & 0x7FFF)
    return bytes(image[first : first + min(cap, room)])


def _word(image: bytes, layout: Layout, address: int) -> int:
    return int.from_bytes(_bytes(image, layout, address, 2), "little")


def _long(image: bytes, layout: Layout, address: int) -> int:
    return int.from_bytes(_bytes(image, layout, address, 3), "little")


def rats_size(image: bytes, layout: Layout, address: int) -> int | None:
    """The size of the RATS block whose data starts at ``address``, or
    ``None`` where no valid tag sits in the eight bytes before it."""
    offset = layout.offset(address)
    if offset is None or offset < 8:
        return None
    tag = image[offset - 8 : offset]
    if tag[:4] != _RATS:
        return None
    size, check = int.from_bytes(tag[4:6], "little"), int.from_bytes(tag[6:8], "little")
    return size + 1 if size ^ check == 0xFFFF else None


def _table_at(image: bytes, layout: Layout, address: int) -> Table:
    cap = rats_size(image, layout, address) or 0x10000
    return parse_table(_available(image, layout, address, cap), address)


def _engine(
    image: bytes, layout: Layout, hook: int, code: dict, entries: int
) -> Engine | None:
    if _bytes(image, layout, hook, 1)[0] != _JSL:
        return None
    init = _long(image, layout, hook + 1)
    for what, (at, opcode) in code.items():
        if _bytes(image, layout, init + at, 1)[0] != opcode:
            raise ExAnimationError(
                f"the init at ${init:06X} has no {what} read at +${at:02X}"
            )
    operand = lambda what: init + code[what][0] + 1  # noqa: E731
    settings_address = _long(image, layout, operand("settings"))
    settings = _bytes(image, layout, settings_address, entries)
    alternate_at = _long(image, layout, operand("alternate"))
    alternates = []
    for n in range(ALTERNATE_FILES):
        pointer = _long(image, layout, alternate_at + 3 * n)
        alternates.append(None if pointer in (0, 0xFFFFFF) else pointer)
    high = _word(image, layout, operand("global_high"))
    global_table = None
    if high:
        global_address = (high >> 8) << 16 | _word(image, layout, operand("global_low"))
        global_table = _table_at(image, layout, global_address)
    pointers = _long(image, layout, operand("pointers"))
    raw = _bytes(image, layout, pointers, 3 * entries)
    tables = {}
    for n in range(entries):
        pointer = int.from_bytes(raw[3 * n : 3 * n + 3], "little")
        if pointer >> 8:
            tables[n] = _table_at(image, layout, pointer)
    return Engine(
        init,
        settings_address,
        settings,
        tuple(alternates),
        global_table,
        tables,
        pointers,
    )


def read(image: bytes, layout: Layout) -> ExAnimation:
    """Both engines' tables in ``image``; an engine Lunar Magic has not
    installed is ``None``."""
    return ExAnimation(
        _engine(image, layout, LEVEL_HOOK, _LEVEL_CODE, LEVELS),
        _engine(image, layout, OVERWORLD_HOOK, _OVERWORLD_CODE, SUBMAPS),
    )


def alternate_file(image: bytes, layout: Layout, pointer: int) -> bytes:
    """An alternate file's bytes: raw, uncompressed, the whole RATS block it
    starts, or the rest of its bank's ROM without one."""
    return _available(
        image, layout, pointer, rats_size(image, layout, pointer) or 0x10000
    )


# -- reading a container -----------------------------------------------------

#: The container region (``lunar_magic_container.slot``) that carries a
#: level's ExAnimation.
CONTAINER_REGION = 6


@dataclass(frozen=True)
class ContainerAnimation:
    """A ``.mwl``'s ExAnimation region: an eight-byte head, then the
    level's table byte for byte."""

    setting: Setting
    #: The table's address in the ROM it was exported from, ``None`` for a
    #: level with none.
    exported_from: int | None
    table: Table | None
    head: bytes


def read_container(region: bytes) -> ContainerAnimation:
    """The ExAnimation region ``region`` -- the head and payload together."""
    if len(region) < _HEADER:
        raise ExAnimationError("an ExAnimation region is at least its eight-byte head")
    head = bytes(region[:_HEADER])
    pointer = int.from_bytes(head[4:7], "little")
    table = parse_table(region[_HEADER:]) if len(region) > _HEADER else None
    if table is not None and len(table.raw) != len(region) - _HEADER:
        raise ExAnimationError(
            f"the region holds {len(region) - _HEADER} bytes, "
            f"the table {len(table.raw)}"
        )
    return ContainerAnimation(
        Setting(head[0] & 0xF0), pointer if pointer >> 8 else None, table, head
    )


# -- the frame model ---------------------------------------------------------


@dataclass(frozen=True)
class Triggers:
    """The game state the engine reads on a frame. ``one_shot`` is the bits
    the game *sets* this frame; the engine keeps and clears its own."""

    blue_p_switch: bool = False
    silver_p_switch: bool = False
    #: `$14AF` non-zero: the switch is off.
    on_off: bool = False
    star: bool = False
    #: `$0F31`, the timer's hundreds digit, is zero.
    time_under_100: bool = False
    dragon_coins: int = 0
    #: `$1493`, the goal's timer, is running.
    goal: bool = False
    manual: tuple[int, ...] = (0,) * MANUAL_TRIGGERS
    custom: int = 0
    one_shot: int = 0

    def condition(self, number: int) -> bool:
        """Condition trigger ``number``'s state."""
        return {
            0x01: self.blue_p_switch,
            0x02: self.silver_p_switch,
            0x03: self.on_off,
            0x04: self.star,
            0x05: self.time_under_100,
            0x06: self.time_under_100,
            0x07: self.dragon_coins >= 5,
            0x08: self.dragon_coins >= 5,
        }[number]


class Space(enum.Enum):
    """Where a write's bytes come from."""

    #: WRAM bank `$7E`: the address is the frame word.
    WRAM = "WRAM"
    #: The table's alternate file: the address is an offset into it.
    ALTERNATE = "alternate file"
    #: The colours are the values themselves.
    VALUES = "values"
    #: The palette mirror's copy (`$0905`), after the slot changed it.
    MIRROR = "palette mirror"


@dataclass(frozen=True)
class VramWrite:
    table: str
    slot: int
    #: VRAM word address.
    address: int
    length: int
    space: Space
    source: int
    alternate_file: int = 0


@dataclass(frozen=True)
class CgramWrite:
    table: str
    slot: int
    colour: int
    count: int
    space: Space
    #: A WRAM address, an alternate-file offset, or unused for the mirror.
    source: int = 0
    values: tuple[int, ...] = ()
    alternate_file: int = 0


@dataclass(frozen=True)
class MirrorWrite:
    """Colours written into both palette mirrors (`$0703`, `$0905`)."""

    table: str
    slot: int
    colour: int
    count: int
    space: Space
    source: int = 0
    values: tuple[int, ...] = ()
    alternate_file: int = 0


@dataclass(frozen=True)
class Rotation:
    """Colours ``colour``..``colour+count-1`` of both mirrors turned one
    place: +1 moves each up and the last to the first."""

    table: str
    slot: int
    colour: int
    count: int
    direction: int


@dataclass(frozen=True)
class BackgroundWrite:
    """The background colour mirrors (`$0701`, `$0903`) set."""

    table: str
    slot: int
    value: int


@dataclass(frozen=True)
class StockTiles:
    """`SMW_LevelTileAnimations_Main` ran: the game's own three uploads."""


@dataclass(frozen=True)
class StockFlash:
    """The game's flashing colour `$64` written, frame counter ``counter``."""

    counter: int


#: No switch, timer or trigger set.
NO_TRIGGERS = Triggers()

Write = (
    VramWrite
    | CgramWrite
    | MirrorWrite
    | Rotation
    | BackgroundWrite
    | StockTiles
    | StockFlash
)


@dataclass(frozen=True)
class State:
    """The engine's own RAM between frames."""

    #: 32 level counters then 32 global ones (`$7FC080`, `$7FC0A0`).
    counters: tuple[int, ...] = (0xFF,) * (2 * MAX_SLOTS)
    #: `$7FC003`: the frame counter the engine last ran on.
    last: int | None = None
    #: `$7FC0F8`-`$7FC0FB`.
    one_shot: int = 0


def start(
    level: Table | None, global_table: Table | None, triggers: Triggers = NO_TRIGGERS
) -> tuple[State, Triggers]:
    """The engine's state after the level's init, and ``triggers`` with the
    manual frames and custom bits the two tables set: the global table's
    header, then the level's."""
    manual, custom = list(triggers.manual), triggers.custom
    for table in (global_table, level):
        if table is None:
            continue
        custom = custom & table.custom_kept | table.custom_initial
        for n, value in table.manual_initial:
            manual[n] = value
    return State(), replace(triggers, manual=tuple(manual), custom=custom & 0xFFFF)


def _sources(slot: Slot, word: int, table: Table) -> tuple[Space, int, int]:
    if slot.alternate:
        return Space.ALTERNATE, word, table.alternate_file
    return Space.WRAM, word, 0


@dataclass(frozen=True)
class Decision:
    """What one slot does on its run, whatever its frames are: the frame
    of its list it shows -- ``second`` for its second run -- or, for a
    rotation, a turn in ``direction``. :func:`decide` makes one."""

    #: The frame shown, or ``None`` for a rotation's turn.
    index: int | None = None
    second: bool = False
    #: A rotation's turn: +1 up, -1 down.
    direction: int = 0


def decide(
    type_: Type,
    trigger: Trigger,
    last: int,
    number: int,
    base: int,
    counters: list[int],
    one_shot: int,
    triggers: Triggers,
) -> tuple[Decision | None, int]:
    """One slot on its run -- the engine's trigger handler and the counter
    step of its type handler together -- and the one-shot bits after it.
    ``counters`` is the 64 frame counters, stepped in place; ``base`` is the
    table's first (0 for the level's, :data:`MAX_SLOTS` for the global
    one). ``None`` is a run that shows nothing."""
    kind = type_.kind
    if kind is Kind.NONE:
        return None, one_shot
    if type_.held_at_goal and triggers.goal:
        return None, one_shot
    at = base + number

    on = False
    tk = trigger.kind
    if tk in (TriggerKind.CONDITION, TriggerKind.CUSTOM, TriggerKind.UNASSIGNED):
        if tk is TriggerKind.CONDITION:
            on = triggers.condition(trigger.number)
        elif tk is TriggerKind.CUSTOM:
            on = bool(triggers.custom >> trigger.index & 1)
        else:
            on = True
    elif tk is TriggerKind.CONDITION_ONCE:
        if not triggers.condition(trigger.number):
            return None, one_shot
        if counters[at] >= last and counters[at] != 0xFF:
            return None, one_shot
    elif tk is TriggerKind.MANUAL:
        wanted = triggers.manual[trigger.index]
        if wanted == counters[at]:
            return None, one_shot
        counters[at] = (wanted - 1) & 0xFF
    elif tk is TriggerKind.ONE_SHOT:
        bit = 1 << trigger.index
        if not one_shot & bit:
            return None, one_shot
        if counters[at] >= last and counters[at] != 0xFF:
            counters[at] = 0xFF
            return None, one_shot & ~bit
    elif tk is TriggerKind.SHARED_COUNTER:
        at = base + (number & ~7)
        on = True

    if kind is Kind.ROTATION:
        # A gated rotation stops while its trigger is off; a reversing one
        # turns the other way while it is on.
        if tk is not TriggerKind.ALWAYS and not type_.reverses and not on:
            return None, one_shot
        value = (counters[at] + 1) & 0xFF
        if value < last:
            counters[at] = value
            return None, one_shot
        counters[at] = 0xFF
        direction = type_.direction * (-1 if type_.reverses and on else 1)
        return Decision(direction=direction), one_shot

    value = counters[at]
    value = 0 if value >= last else value + 1
    counters[at] = value
    return Decision(index=value, second=on), one_shot


def _run_slot(
    name: str, base: int, table: Table, slot: Slot, counters: list[int],
    one_shot: int, triggers: Triggers,
) -> tuple[list[Write], int]:  # fmt: skip
    """One slot on its frame: :func:`decide`, and the writes its type makes
    of the decision. Returns its writes and the one-shot bits after it."""
    decision, one_shot = decide(
        slot.type, slot.trigger, slot.last_frame, slot.number, base, counters,
        one_shot, triggers,
    )  # fmt: skip
    if decision is None:
        return [], one_shot
    kind = slot.type.kind
    if decision.index is None:
        return [
            Rotation(name, slot.number, slot.colour, slot.colours, decision.direction),
            CgramWrite(name, slot.number, slot.colour, slot.colours, Space.MIRROR),
        ], one_shot
    word = slot.frame(decision.index, decision.second)
    if kind is Kind.TILES:
        space, source, file = _sources(slot, word, table)
        out: list[Write] = []
        for row in range(slot.type.rows):
            out.append(
                VramWrite(
                    name, slot.number, (slot.vram_address + 0x100 * row) & 0x7FFF,
                    slot.type.row_bytes, space,
                    source + row * slot.type.row_bytes, file,
                )
            )  # fmt: skip
        return out, one_shot
    if kind is Kind.BACKGROUND:
        return [BackgroundWrite(name, slot.number, word)], one_shot
    if slot.colours == 1:
        space, source, values = Space.VALUES, 0, (word,)
        file = 0
    else:
        (space, source, file), values = _sources(slot, word, table), ()
    if kind is Kind.COLOURS:
        return [
            CgramWrite(
                name,
                slot.number,
                slot.colour,
                slot.colours,
                space,
                source,
                values,
                file,
            )
        ], one_shot
    return [
        MirrorWrite(
            name, slot.number, slot.colour, slot.colours, space, source, values, file
        ),
        CgramWrite(name, slot.number, slot.colour, slot.colours, Space.MIRROR),
    ], one_shot


def step(
    state: State,
    level: Table | None,
    global_table: Table | None,
    setting: Setting | int,
    counter: int,
    triggers: Triggers = NO_TRIGGERS,
) -> tuple[State, tuple[Write, ...]]:
    """One call of the engine's frame routine with the effective frame
    counter `$14` at ``counter``, and what the next VBlank uploads: the
    game's tiles, then the global table's slots, the level's, and the
    flashing colour -- the order `UploadLevelAnimations`' replacement runs
    them in, a later write over an earlier one."""
    setting = Setting(setting & 0xF0)
    counter &= 0xFF
    if state.last == counter:
        # The counter has not moved (the game is frozen): the queue and the
        # game's three uploads are cleared, and only the VBlank's colour runs.
        flash = () if setting & Setting.NO_STOCK_PALETTE else (StockFlash(counter),)
        return state, flash
    one_shot = state.one_shot | triggers.one_shot
    out: list[Write] = []
    if not setting & Setting.NO_STOCK_TILES:
        out.append(StockTiles())
    counters = list(state.counters)
    for name, table, base, skip in (
        ("global", global_table, MAX_SLOTS, Setting.NO_GLOBAL),
        ("level", level, 0, Setting.NO_LEVEL),
    ):
        if table is None or setting & skip:
            continue
        for number in range(counter & 7, table.count, 8):
            slot = table.slot(number)
            if slot is None:
                continue
            writes, one_shot = _run_slot(
                name, base, table, slot, counters, one_shot, triggers
            )
            out += writes
    if not setting & Setting.NO_STOCK_PALETTE:
        out.append(StockFlash(counter))
    return State(tuple(counters), counter, one_shot), tuple(out)


def frame_writes(
    level: Table | None,
    global_table: Table | None,
    setting: Setting | int,
    frame: int,
    triggers: Triggers = NO_TRIGGERS,
) -> tuple[Write, ...]:
    """What the engine uploads on ``frame``, with ``triggers`` held from the
    load on.

    ``frame`` counts effective frames from the load's
    `SMW_InitializeLevelTileAnimations` loop: 0-7 are its eight passes, one
    per slot group, and 8 on are the level's frames, each one more of `$14`.
    A slot ``n`` therefore runs on frames congruent to ``n`` modulo 8, and
    on frame ``f`` an always-running slot shows frame
    ``((f - n % 8) // 8) % (FF + 1)`` of its list. Replayed from the load,
    so the stateful triggers -- manual, one-shot, the once conditions -- come
    out exactly too.
    """
    if frame < 0:
        raise ValueError("frames count from the load's first pass")
    state, held = start(level, global_table, triggers)
    writes: tuple[Write, ...] = ()
    for f in range(frame + 1):
        state, writes = step(state, level, global_table, setting, f, held)
        held = replace(held, one_shot=0)
    return writes


def bytes_per_frame(writes: Iterable[Write]) -> int:
    """DMA bytes a frame's writes cost, the game's own uploads excluded."""
    total = 0
    for w in writes:
        if isinstance(w, VramWrite):
            total += w.length
        elif isinstance(w, CgramWrite):
            total += 2 * w.count
    return total


def worst_frame_bytes(tables: Sequence[Table | None]) -> int:
    """The most DMA bytes any one frame's group of slots can queue across
    ``tables``, whatever the triggers: per slot its upload, rows included."""
    worst = 0
    for group in range(8):
        total = 0
        for table in tables:
            if table is None:
                continue
            for slot in table.slots:
                if slot.number & 7 != group:
                    continue
                kind = slot.type.kind
                if kind is Kind.TILES:
                    total += slot.type.upload_bytes
                elif kind in (Kind.COLOURS, Kind.MIRRORED_COLOURS, Kind.ROTATION):
                    total += 2 * slot.colours
        worst = max(worst, total)
    return worst
