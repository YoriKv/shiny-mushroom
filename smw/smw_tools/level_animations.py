"""Level animations: the project's stored form, Lunar Magic's tables
converted into it, the frame model over it, and the compiler that packs it
for the ``level-animations`` feature (``Config/LevelAnimations.asm``).

**The stored form is self-describing.** A slot is Lunar Magic's -- a type, a
trigger, a frame count and a destination, :data:`TYPES` and
:class:`~smw_tools.lunar_magic_exanimation.Trigger` read the fields -- but
every frame is a :class:`Frame`: a graphics file and an offset in it, or a
value. Nothing depends on a RAM buffer's address or on the level's AN2 word,
so a frame means the same bytes whatever the load did. An offset is into
the file's tiles as they upload: a 3bpp file widened to 4bpp first, every
other file as it is held.

**Where it lives.** A level's own table is its container's region 6
(:data:`CONTAINER_REGION`), the region Lunar Magic keeps its table in, as an
eight-byte head marked :data:`MARKER` and the table's bytes (:func:`region`,
:func:`read_region`); a region Lunar Magic wrote reads as
:class:`RegionContents` with ``lunar_magic`` set, which the editor's Import
.mwl converts (:func:`from_lunar_magic`). The global table and every
level's settings byte are one project file, :data:`PROJECT_FILE`
(:class:`ProjectAnimations`).

**The cartridge form** (:func:`compile_animations`) is an index -- three
bytes a level, the global row, a settings byte a level -- in the reserved
run, and blobs of whole banks: every table compiled, every frame's bytes
packed once, nothing across a bank's end. Every bank a table or frame names
is counted from the run's first bank, which the engine adds, so a blob is
the same wherever the run starts. Everything the compiler emits is bounded:
a tile destination inside a graphics slot, a colour run inside CGRAM, a
frame's bytes inside its file -- and what is not is a problem naming the
level and the slot, the slot or frame left out.

Standard library only.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from . import lunar_magic_exanimation as ex
from .lunar_magic_exanimation import (
    MANUAL_TRIGGERS,
    MAX_SLOTS,
    NO_TRIGGERS,
    TYPES,
    BackgroundWrite,
    Kind,
    Rotation,
    Setting,
    StockFlash,
    StockTiles,
    Trigger,
    TriggerKind,
    Triggers,
    Type,
)
from .lunar_magic_rom import expand_3bpp

__all__ = [
    "MAX_SLOTS",
    "NO_TRIGGERS",
    "TYPES",
    "BackgroundWrite",
    "Kind",
    "Rotation",
    "Setting",
    "StockFlash",
    "StockTiles",
    "Trigger",
    "TriggerKind",
    "Triggers",
    "Type",
]

FEATURE = "level-animations"

#: Levels a project has, and so rows the index and the settings hold.
LEVELS = 0x200

#: The container region a level's own table is kept in.
CONTAINER_REGION = ex.CONTAINER_REGION
#: The region's head: a byte Lunar Magic keeps the settings in (zero here:
#: the settings are the project file's), the marker and version, four zero
#: bytes.
REGION_HEAD = 8
MARKER = b"SMA"
VERSION = 1

#: The file number of a frame that is a value, not bytes: one colour, or the
#: background colour.
VALUE = 0xFFFF
#: The file number of a frame that uploads nothing: an empty frame some
#: tools leave, or one whose bytes no file holds.
NO_FRAME = 0xFFFE

#: The game's own animated tiles, the file Lunar Magic's frames between
#: ``$7D00`` and ``$ACFF`` read.
GFX33 = 0x33
#: The four files Lunar Magic's alternate-file slots read: its ExGFX
#: ``60``-``63``, raw blocks.
ALTERNATE_FILES = (0x60, 0x61, 0x62, 0x63)

#: Where the project keeps its global table and every level's settings
#: byte, relative to the game folder.
PROJECT_FILE = Path("animations/global.bin")
PROJECT_MAGIC = b"SMLA"
#: What the build derives, relative to the game folder.
FRAGMENT = Path("animations/level-animations.asm")
INDEX = Path("animations/index.bin")
BANK_BLOB = "animations/bank-{:02X}.bin"

#: The index's layout, as ``Config/LevelAnimations.asm`` reads it.
ROW_BYTES = 3
GLOBAL_ROW = LEVELS * ROW_BYTES
SETTINGS_ROW = GLOBAL_ROW + ROW_BYTES
INDEX_BYTES = SETTINGS_ROW + LEVELS

#: A blob's room: a bank's $8008 to its $FFFE, the last byte never packed.
BANK_START = 0x8008
BANK_CAPACITY = 0xFFFF - BANK_START
#: Runs of one file's bytes are merged up to this length, so overlapping
#: and neighbouring frames share their bytes.
RUN_CAP = 0x2000

#: The bytes a frame's animations may upload beside everything else in a
#: frame's VBlank before the picture is affected, measured on this cartridge
#: on both bases (``docs/smw/level-animations.md``, *The VBlank budget*):
#: with 2,048 the VBlank routine lets the screen out of forced blank on the
#: last line of VBlank, and each further 160 bytes or so blanks one more
#: line at the top of the picture on that frame.
VBLANK_BUDGET = 0x0800
#: What a compact level streams in a frame at most: its two layers' rows
#: and columns (``docs/smw/compact-levels.md``).
COMPACT_STREAM_BYTES = 768

#: Triggers the engine runs as Lunar Magic's code reads them and no hack
#: uses: unassigned ``$09``-``$0E`` and the shared counter ``$0F``. Refused.
REFUSED_TRIGGERS = frozenset(range(0x09, 0x10))

#: Where a tile slot may write, as VRAM word ranges: the four layer slots,
#: the four Layer 3 slots, the four sprite slots; and BG2 and BG3, which
#: exist only in a compact level (elsewhere that VRAM is Layer 1's tilemap).
VRAM_SLOTS: tuple[tuple[int, int, str], ...] = (
    (0x0000, 0x2000, "FG1-FG3, BG1"),
    (0x4000, 0x5000, "LG1-LG4"),
    (0x6000, 0x8000, "SP1-SP4"),
)
COMPACT_VRAM = (0x2000, 0x3000, "BG2, BG3")
#: The compiled type's top bit: tiles into BG2 or BG3, which the engine
#: writes only while a compact level is up.
COMPACT_ONLY = 0x80


def writes_compact_vram(slot: Slot) -> bool:
    """Whether any row of a tile slot lands in BG2 or BG3. The compiled
    type's top bit gates the whole slot, so a two-row slot whose second row
    reaches BG2 runs only in a compact level, its first row with it."""
    if slot.type.kind is not Kind.TILES:
        return False
    words = slot.type.row_bytes // 2
    for row in range(slot.type.rows):
        first = (slot.vram_address + 0x100 * row) & 0x7FFF
        if first < COMPACT_VRAM[1] and first + words > COMPACT_VRAM[0]:
            return True
    return False


class LevelAnimationsError(ValueError):
    """A stored table this module refuses, with the reason."""


# -- the stored form ---------------------------------------------------------


@dataclass(frozen=True)
class Frame:
    """One frame: ``offset`` bytes into graphics file ``file``, or -- for
    :data:`VALUE` -- the colour itself, or :data:`NO_FRAME`."""

    file: int
    offset: int

    @classmethod
    def value(cls, value: int) -> Frame:
        return cls(VALUE, value & 0xFFFF)

    @property
    def is_value(self) -> bool:
        return self.file == VALUE

    @property
    def is_empty(self) -> bool:
        return self.file == NO_FRAME


EMPTY_FRAME = Frame(NO_FRAME, 0)


def _frame_kind(type_: Type, destination: int) -> str:
    """``bytes`` for frames read out of a file, ``value`` for frames that
    are their value, ``none`` for none."""
    kind = type_.kind
    if kind is Kind.TILES:
        return "bytes"
    if kind in (Kind.COLOURS, Kind.MIRRORED_COLOURS):
        return "value" if (destination >> 8 & 0x7F) == 0 else "bytes"
    if kind is Kind.BACKGROUND:
        return "value"
    return "none"


def frame_count(type_: Type, trigger: Trigger, last_frame: int) -> int:
    """How many frames a slot of this shape carries."""
    if type_.kind in (Kind.ROTATION, Kind.NONE):
        return 0
    return (last_frame + 1) * trigger.frame_sets


@dataclass(frozen=True)
class Slot:
    """One slot: Lunar Magic's fields, and frames that name their bytes."""

    number: int
    type: Type
    trigger: Trigger
    last_frame: int
    #: Tiles: the VRAM word address the first row lands at. Colours: the
    #: first colour in the low byte, the count less one in bits 8-14.
    destination: int
    frames: tuple[Frame, ...] = ()

    def __post_init__(self) -> None:
        if not 0 <= self.number < MAX_SLOTS:
            raise LevelAnimationsError(f"slot {self.number} is past slot 31")
        if not 0 <= self.last_frame <= 0xFF:
            raise LevelAnimationsError("a slot's frame count is 1-256")
        wanted = frame_count(self.type, self.trigger, self.last_frame)
        if len(self.frames) != wanted:
            raise LevelAnimationsError(
                f"slot {self.number} has {len(self.frames)} frames, its shape "
                f"{wanted}"
            )

    @property
    def frame_count(self) -> int:
        return self.last_frame + 1

    @property
    def reads_files(self) -> bool:
        """Whether its frames are bytes of a file."""
        return _frame_kind(self.type, self.destination) == "bytes"

    @property
    def vram_address(self) -> int:
        return self.destination & 0x7FFF

    @property
    def colour(self) -> int:
        return self.destination & 0xFF

    @property
    def colours(self) -> int:
        return (self.destination >> 8 & 0x7F) + 1

    @property
    def upload_bytes(self) -> int:
        """What one run of it uploads at most."""
        kind = self.type.kind
        if kind is Kind.TILES:
            return self.type.upload_bytes
        if kind in (Kind.COLOURS, Kind.MIRRORED_COLOURS, Kind.ROTATION):
            return 2 * self.colours
        return 0

    @property
    def frame_bytes(self) -> int:
        """How many bytes of its file one frame reads."""
        return self.upload_bytes if self.reads_files else 0

    def frame(self, index: int, second: bool = False) -> Frame:
        return self.frames[index + (self.frame_count if second else 0)]


@dataclass(frozen=True)
class Animation:
    """One table: a level's own, or the global one."""

    slots: tuple[Slot, ...] = ()
    #: Custom triggers the load leaves as they were; the rest take
    #: :attr:`custom_initial`.
    custom_kept: int = 0xFFFF
    custom_initial: int = 0
    #: (manual trigger, frame byte) the load sets.
    manual_initial: tuple[tuple[int, int], ...] = ()

    def __post_init__(self) -> None:
        numbers = [one.number for one in self.slots]
        if len(set(numbers)) != len(numbers):
            raise LevelAnimationsError("two slots share a number")
        if numbers != sorted(numbers):
            object.__setattr__(
                self, "slots", tuple(sorted(self.slots, key=lambda s: s.number))
            )
        for n, value in self.manual_initial:
            if not (0 <= n < MANUAL_TRIGGERS and 0 <= value <= 0xFF):
                raise LevelAnimationsError("a manual trigger is 0-15, its frame a byte")

    @property
    def count(self) -> int:
        """One more than the highest slot in use."""
        return max((one.number for one in self.slots), default=-1) + 1

    def slot(self, number: int) -> Slot | None:
        return next((one for one in self.slots if one.number == number), None)

    @property
    def is_empty(self) -> bool:
        return not self.slots and not self.manual_initial and (
            self.custom_kept == 0xFFFF and not self.custom_initial
        )


def encode(animation: Animation) -> bytes:
    """A table's stored bytes: ``custom_kept``, ``custom_initial``, the
    manual pairs, then each slot -- ``number type trigger last dest``, its
    frames four bytes each, file then offset."""
    out = bytearray()
    out += animation.custom_kept.to_bytes(2, "little")
    out += animation.custom_initial.to_bytes(2, "little")
    out.append(len(animation.manual_initial))
    for n, value in animation.manual_initial:
        out += bytes((n, value))
    out.append(len(animation.slots))
    for one in animation.slots:
        out += bytes((one.number, one.type.number, one.trigger.number, one.last_frame))
        out += (one.destination & 0xFFFF).to_bytes(2, "little")
        for frame in one.frames:
            out += frame.file.to_bytes(2, "little") + frame.offset.to_bytes(2, "little")
    return bytes(out)


def decode(data: bytes) -> Animation:
    """:func:`encode`'s bytes back, refused where they are not its shape."""
    at = 0

    def take(n: int) -> bytes:
        nonlocal at
        if at + n > len(data):
            raise LevelAnimationsError("a stored table runs past its bytes")
        out = data[at : at + n]
        at += n
        return out

    kept = int.from_bytes(take(2), "little")
    initial = int.from_bytes(take(2), "little")
    manual = tuple((n, v) for n, v in (take(2) for _ in range(take(1)[0])))
    slots = []
    for _ in range(take(1)[0]):
        number, type_number, trigger, last = take(4)
        destination = int.from_bytes(take(2), "little")
        if type_number not in TYPES or type_number == 0:
            raise LevelAnimationsError(f"slot {number}'s type ${type_number:02X}")
        try:
            trig = Trigger(trigger)
        except ex.ExAnimationError as error:
            raise LevelAnimationsError(str(error)) from error
        type_ = TYPES[type_number]
        frames = []
        for _ in range(frame_count(type_, trig, last)):
            raw = take(4)
            frames.append(
                Frame(
                    int.from_bytes(raw[:2], "little"), int.from_bytes(raw[2:], "little")
                )
            )
        slots.append(Slot(number, type_, trig, last, destination, tuple(frames)))
    if at != len(data):
        raise LevelAnimationsError("a stored table has bytes past its last slot")
    return Animation(tuple(slots), kept, initial, manual)


def region(animation: Animation | None) -> bytes:
    """A container's region 6 holding ``animation``: the head and its
    bytes; the head alone, :data:`MARKER` and all, for none."""
    head = bytes((0,)) + MARKER + bytes((VERSION,)) + bytes(REGION_HEAD - 5)
    if animation is None or animation.is_empty:
        return head
    return head + encode(animation)


@dataclass(frozen=True)
class RegionContents:
    """What a container's region 6 holds: this project's form, a table as
    Lunar Magic writes it, or nothing."""

    animation: Animation | None = None
    #: The region as Lunar Magic wrote it, not yet converted.
    lunar_magic: ex.ContainerAnimation | None = None

    @property
    def converted(self) -> bool:
        return self.lunar_magic is None


def is_ours(data: bytes) -> bool:
    """Whether a region carries this project's marker."""
    return len(data) >= REGION_HEAD and data[1:4] == MARKER


def read_region(data: bytes) -> RegionContents:
    """A region 6: this project's form, Lunar Magic's, or empty (a region
    of its head alone, or none at all). :class:`LevelAnimationsError` for
    bytes neither form reads."""
    if len(data) < REGION_HEAD:
        return RegionContents()
    if is_ours(data):
        if data[4] != VERSION:
            raise LevelAnimationsError(f"stored animations of version {data[4]}")
        body = data[REGION_HEAD:]
        return RegionContents(decode(body) if body else None)
    try:
        held = ex.read_container(data)
    except ex.ExAnimationError as error:
        raise LevelAnimationsError(str(error)) from error
    if held.table is None and not held.setting:
        return RegionContents()
    return RegionContents(lunar_magic=held)


@dataclass(frozen=True)
class ProjectAnimations:
    """The project file: every level's settings byte (``PTLG----``) and the
    global table."""

    settings: bytes = bytes(LEVELS)
    global_table: Animation | None = None

    def __post_init__(self) -> None:
        if len(self.settings) != LEVELS:
            raise LevelAnimationsError("the settings are a byte for each level")
        object.__setattr__(
            self, "settings", bytes(one & 0xF0 for one in self.settings)
        )

    def setting(self, level: int) -> Setting:
        return Setting(self.settings[level & 0x1FF])

    def with_setting(self, level: int, value: int) -> ProjectAnimations:
        out = bytearray(self.settings)
        out[level & 0x1FF] = value & 0xF0
        return replace(self, settings=bytes(out))

    @property
    def is_empty(self) -> bool:
        return not any(self.settings) and (
            self.global_table is None or self.global_table.is_empty
        )

    def write(self) -> bytes:
        body = b"" if self.global_table is None else encode(self.global_table)
        return PROJECT_MAGIC + bytes((VERSION,)) + self.settings + body

    @classmethod
    def read(cls, data: bytes) -> ProjectAnimations:
        if data[:4] != PROJECT_MAGIC or len(data) < 5 + LEVELS:
            raise LevelAnimationsError(f"{PROJECT_FILE} is not this project's form")
        if data[4] != VERSION:
            raise LevelAnimationsError(f"{PROJECT_FILE} is of version {data[4]}")
        body = data[5 + LEVELS :]
        return cls(data[5 : 5 + LEVELS], decode(body) if body else None)


NO_ANIMATIONS = ProjectAnimations()


# -- converting Lunar Magic's tables -------------------------------------------


@dataclass(frozen=True)
class Sources:
    """What a Lunar Magic table's frame words mean for one level: the
    level's AN2 file (its bypass row's, ``None`` for none), the file the
    load leaves at the decompression buffer's head where there is none
    (``fallback``, ``$800`` bytes: the level's LG4 file), and the four
    alternate files' numbers."""

    an2: int | None = None
    fallback: int | None = None
    alternate: tuple[int, ...] = ALTERNATE_FILES


_GFX33_START, _BUFFER_START = 0x7D00, 0xAD00
_FALLBACK_BYTES = 0x800


@dataclass(frozen=True)
class Converted:
    animation: Animation
    #: What did not convert as Lunar Magic's cartridge runs it, in words.
    notes: tuple[str, ...] = ()


def _resolve(
    word: int, length: int, slot: ex.Slot, table: ex.Table, sources: Sources
) -> tuple[Frame, str | None]:
    if slot.alternate:
        return Frame(sources.alternate[table.alternate_file], word), None
    if word == 0:
        return EMPTY_FRAME, "-- empty frames -- which upload nothing here"
    if _GFX33_START <= word and word + length <= _BUFFER_START:
        return Frame(GFX33, word - _GFX33_START), None
    if word >= _BUFFER_START:
        offset = word - _BUFFER_START
        if sources.an2 is not None:
            return Frame(sources.an2, offset), None
        if sources.fallback is not None and offset + length <= _FALLBACK_BYTES:
            return Frame(sources.fallback, offset), None
        return EMPTY_FRAME, (
            "in the decompression buffer with no AN2 file in effect, which no "
            "file answers for: they upload nothing"
        )
    return EMPTY_FRAME, "in work RAM no file is loaded at: they upload nothing"


def from_lunar_magic(table: ex.Table, sources: Sources | None = None) -> Converted:
    """Lunar Magic's ``table`` in this project's form, every frame word
    resolved through ``sources``: ``$7D00``-``$ACFF`` into ``GFX33``,
    ``$AD00`` on into the AN2 file, an alternate slot's offsets into its
    alternate file. A frame no file answers for uploads nothing, and is a
    note."""
    sources = sources or Sources()
    notes: list[str] = []
    slots = []
    for one in table.slots:
        if one.type.kind is Kind.NONE:
            continue
        tiles = one.type.kind is Kind.TILES
        length = one.type.upload_bytes if tiles else 2 * one.colours
        frames = []
        said: dict[str, list[int]] = {}
        for word in one.frames:
            if _frame_kind(one.type, one.destination) == "value":
                frames.append(Frame.value(word))
                continue
            frame, note = _resolve(word, length, one, table, sources)
            frames.append(frame)
            if note:
                said.setdefault(note, []).append(word)
        for note, words in said.items():
            span = (
                f"${words[0]:04X}"
                if len(set(words)) == 1
                else f"${min(words):04X}-${max(words):04X}"
            )
            many = "frame" if len(words) == 1 else f"{len(words)} frames"
            notes.append(f"slot {one.number}: {many} at {span} {note}")
        # The top bit is Lunar Magic's alternate-file flag, which the frame
        # now carries itself.
        destination = one.destination & 0x7FFF
        slots.append(
            Slot(
                one.number, one.type, one.trigger, one.last_frame, destination,
                tuple(frames),
            )  # fmt: skip
        )
    return Converted(
        Animation(
            tuple(slots), table.custom_kept, table.custom_initial,
            table.manual_initial,
        ),  # fmt: skip
        tuple(notes),
    )


# -- the frame model ---------------------------------------------------------


@dataclass(frozen=True)
class TileWrite:
    """``length`` bytes of ``file`` from ``offset`` into VRAM from word
    ``address``."""

    table: str
    slot: int
    address: int
    length: int
    file: int
    offset: int


@dataclass(frozen=True)
class ColourWrite:
    """``count`` colours into CGRAM from ``colour``: out of ``file`` at
    ``offset``, the ``values`` themselves, or -- ``from_mirror`` -- the
    palette mirror's copy."""

    table: str
    slot: int
    colour: int
    count: int
    file: int | None = None
    offset: int = 0
    values: tuple[int, ...] = ()
    from_mirror: bool = False


@dataclass(frozen=True)
class MirrorWrite:
    """``count`` colours into both palette mirrors from ``colour``."""

    table: str
    slot: int
    colour: int
    count: int
    file: int | None = None
    offset: int = 0
    values: tuple[int, ...] = ()


Write = (
    TileWrite
    | ColourWrite
    | MirrorWrite
    | Rotation
    | BackgroundWrite
    | StockTiles
    | StockFlash
)

State = ex.State
start = ex.start


def _writes(name: str, slot: Slot, decision: ex.Decision) -> list[Write]:
    if decision.index is None:
        return [
            Rotation(name, slot.number, slot.colour, slot.colours, decision.direction),
            ColourWrite(name, slot.number, slot.colour, slot.colours, from_mirror=True),
        ]
    frame = slot.frame(decision.index, decision.second)
    kind = slot.type.kind
    if kind is Kind.BACKGROUND:
        return [BackgroundWrite(name, slot.number, frame.offset)]
    if frame.is_empty:
        return []
    if kind is Kind.TILES:
        return [
            TileWrite(
                name, slot.number, (slot.vram_address + 0x100 * row) & 0x7FFF,
                slot.type.row_bytes, frame.file,
                frame.offset + row * slot.type.row_bytes,
            )
            for row in range(slot.type.rows)
        ]  # fmt: skip
    if frame.is_value:
        source = {"values": (frame.offset,)}
    else:
        source = {"file": frame.file, "offset": frame.offset}
    if kind is Kind.COLOURS:
        return [ColourWrite(name, slot.number, slot.colour, slot.colours, **source)]
    return [
        MirrorWrite(name, slot.number, slot.colour, slot.colours, **source),
        ColourWrite(name, slot.number, slot.colour, slot.colours, from_mirror=True),
    ]


def step(
    state: State,
    level: Animation | None,
    global_table: Animation | None,
    setting: Setting | int,
    counter: int,
    triggers: Triggers = NO_TRIGGERS,
    compact: bool = True,
) -> tuple[State, tuple[Write, ...]]:
    """One run of the frame routine at frame counter ``counter`` and what the
    next VBlank uploads, in its order -- the game's tiles, the global
    table's slots, the level's, the flashing colour. The same engine as
    :func:`smw_tools.lunar_magic_exanimation.step`, over frames that name
    their files; a slot writing BG2 or BG3 does nothing in a level that is
    not ``compact``."""
    setting = Setting(setting & 0xF0)
    counter &= 0xFF
    if state.last == counter:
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
            if slot is None or (not compact and writes_compact_vram(slot)):
                continue
            decision, one_shot = ex.decide(
                slot.type, slot.trigger, slot.last_frame, slot.number, base,
                counters, one_shot, triggers,
            )  # fmt: skip
            if decision is not None:
                out += _writes(name, slot, decision)
    if not setting & Setting.NO_STOCK_PALETTE:
        out.append(StockFlash(counter))
    return State(tuple(counters), counter, one_shot), tuple(out)


def frame_writes(
    level: Animation | None,
    global_table: Animation | None,
    setting: Setting | int,
    frame: int,
    triggers: Triggers = NO_TRIGGERS,
    compact: bool = True,
) -> tuple[Write, ...]:
    """What the cartridge uploads on ``frame``, counted from the load's
    first pass (0-7 its eight passes), with ``triggers`` held from the load
    on: replayed from the load, so the stateful triggers come out exactly.
    What a preview draws frame by frame."""
    if frame < 0:
        raise ValueError("frames count from the load's first pass")
    state, held = start(level, global_table, triggers)  # type: ignore[arg-type]
    writes: tuple[Write, ...] = ()
    for f in range(frame + 1):
        state, writes = step(state, level, global_table, setting, f, held, compact)
        held = replace(held, one_shot=0)
    return writes


def worst_frame_bytes(tables: Sequence[Animation | None]) -> tuple[int, int]:
    """The most bytes any one frame's group of slots uploads across
    ``tables``, whatever the triggers, and that group (0-7)."""
    worst, group_of = 0, 0
    for group in range(8):
        total = sum(
            one.upload_bytes
            for table in tables
            if table is not None
            for one in table.slots
            if one.number & 7 == group
        )
        if total > worst:
            worst, group_of = total, group
    return worst, group_of


# -- checking and compiling ------------------------------------------------------


def frame_source_bytes(raw: bytes, widened: bool) -> bytes:
    """A file's bytes as frames read them: ``raw`` widened from 3bpp to
    4bpp where ``widened`` (a 3bpp file), as the game's own expansion of
    ``GFX33`` does it (:func:`smw_tools.lunar_magic_rom.expand_3bpp`);
    otherwise as held."""
    return expand_3bpp(raw) if widened else raw


def _vram_ok(slot: Slot, compact: bool) -> str | None:
    """Why the slot's tiles land outside every graphics slot, or ``None``."""
    ranges = list(VRAM_SLOTS) + ([COMPACT_VRAM] if compact else [])
    words = slot.type.row_bytes // 2
    for row in range(slot.type.rows):
        first = slot.vram_address + 0x100 * row
        if not any(lo <= first and first + words <= hi for lo, hi, _ in ranges):
            if not compact and COMPACT_VRAM[0] <= first < COMPACT_VRAM[1]:
                return (
                    f"writes BG2/BG3 tiles at VRAM ${first:04X}, which only a "
                    "compact level has -- here that is Layer 1's tilemap"
                )
            return f"writes VRAM ${first:04X}, which is no graphics slot"
    return None


@dataclass(frozen=True)
class Checked:
    """A table as the cartridge runs it: what could not be run left out,
    and why."""

    animation: Animation
    problems: tuple[str, ...] = ()


def check(
    animation: Animation, files: Mapping[int, int], compact: bool
) -> Checked:
    """``animation`` as the compiler emits it, given ``files`` -- every
    graphics file the project has, by number, and the bytes its frames may
    read -- and whether the level is ``compact``. A slot whose trigger is
    refused, whose tiles land outside every graphics slot or whose colours
    run past CGRAM is left out; a frame naming a file the project lacks or
    reading past its end uploads nothing. Each is a problem in words."""
    problems: list[str] = []
    kept = []
    for one in animation.slots:
        where = f"slot {one.number}"
        if one.trigger.number in REFUSED_TRIGGERS:
            problems.append(
                f"{where}: trigger ${one.trigger.number:02X} has no meaning here, "
                "and the slot is left out"
            )
            continue
        if one.type.kind is Kind.TILES:
            why = _vram_ok(one, compact)
            if why:
                problems.append(f"{where} {why}, and is left out")
                continue
        elif one.type.kind in (Kind.COLOURS, Kind.MIRRORED_COLOURS, Kind.ROTATION):
            if one.colour + one.colours > 0x100:
                problems.append(
                    f"{where}'s colours run past colour $FF, and it is left out"
                )
                continue
        if one.reads_files:
            frames = []
            said: set[str] = set()
            for frame in one.frames:
                if frame.is_empty:
                    frames.append(frame)
                    continue
                size = files.get(frame.file)
                why = None
                if size is None:
                    why = f"names GFX{frame.file:03X}, which the project has not got"
                elif frame.offset + one.frame_bytes > size:
                    why = (
                        f"reads GFX{frame.file:03X} at ${frame.offset:X}, past its "
                        f"${size:X} bytes"
                    )
                if why:
                    frames.append(EMPTY_FRAME)
                    if why not in said:
                        said.add(why)
                        problems.append(f"{where} {why}: those frames upload nothing")
                else:
                    frames.append(frame)
            one = replace(one, frames=tuple(frames))
        kept.append(one)
    return Checked(replace(animation, slots=tuple(kept)), tuple(problems))


def vblank_problem(
    level: Animation | None, global_table: Animation | None, setting: int, compact: bool
) -> str | None:
    """The VBlank warning for one level, or ``None``: its worst frame --
    the level's and the global table's slots of one group, plus a compact
    level's streaming -- past :data:`VBLANK_BUDGET`."""
    tables = []
    if level is not None and not setting & Setting.NO_LEVEL:
        tables.append(level)
    if global_table is not None and not setting & Setting.NO_GLOBAL:
        tables.append(global_table)
    worst, group = worst_frame_bytes(tables)
    total = worst + (COMPACT_STREAM_BYTES if compact else 0)
    if total <= VBLANK_BUDGET:
        return None
    streaming = (
        f" and {COMPACT_STREAM_BYTES} of a compact level's streaming" if compact else ""
    )
    return (
        f"uploads {worst} bytes of animation on frames of group {group}"
        f"{streaming}, {total} in all, past the {VBLANK_BUDGET} a frame's VBlank "
        "carries: the top of the picture is blanked on those frames"
    )


@dataclass(frozen=True)
class Compiled:
    """The cartridge's form: the index and one blob a bank."""

    index: bytes
    banks: tuple[bytes, ...]

    @property
    def bank_count(self) -> int:
        return max(1, len(self.banks))

    def fragment(self) -> str:
        """The text of :data:`FRAGMENT`."""
        lines = [
            "; Derived by the build from the level containers and",
            f"; {PROJECT_FILE.as_posix()}. Not kept anywhere: it is written into",
            "; the merged tree on every build, and editing it changes nothing.",
        ]
        lines += [f"%SMW_LevelAnimationsBank({n:02X})" for n in range(len(self.banks))]
        return "\n".join(lines) + "\n"


def _table_bytes(
    animation: Animation, place: Callable[[Frame, int], tuple[int, int]], at: int
) -> bytes:
    """``animation`` compiled at address ``at`` in its bank; ``place`` gives
    each frame's (address, bank index)."""
    count = animation.count
    head = bytearray((2 * count,))
    head += animation.custom_kept.to_bytes(2, "little")
    head += animation.custom_initial.to_bytes(2, "little")
    head.append(len(animation.manual_initial))
    for n, value in animation.manual_initial:
        head += bytes((n, value))
    list_at = at + len(head)
    body_at = list_at + 2 * count
    pointers = [0] * count
    body = bytearray()
    for one in animation.slots:
        pointers[one.number] = body_at + len(body)
        destination = one.destination & 0x7FFF
        if one.type.kind is Kind.TILES and one.type.rows == 2:
            destination |= 0x8000
        type_byte = one.type.number | (COMPACT_ONLY if writes_compact_vram(one) else 0)
        body += bytes((type_byte, one.trigger.number, one.last_frame))
        body += destination.to_bytes(2, "little")
        kind = _frame_kind(one.type, one.destination)
        for frame in one.frames:
            if kind == "value":
                body += frame.offset.to_bytes(2, "little")
            elif frame.is_empty:
                body += bytes(3)
            else:
                address, bank = place(frame, one.frame_bytes)
                body += address.to_bytes(2, "little") + bytes((bank,))
    listed = b"".join(p.to_bytes(2, "little") for p in pointers)
    return bytes(head) + listed + bytes(body)


class AnimationBanksFull(LevelAnimationsError):
    """More than any one bank holds: a table or a run of frames."""


def compile_animations(
    levels: Mapping[int, Animation],
    global_table: Animation | None,
    settings: bytes,
    files: Mapping[int, bytes],
) -> Compiled:
    """The index and the bank blobs for ``levels`` -- each level's table as
    :func:`check` leaves it -- the global table and the settings, every frame
    read out of ``files`` (each file's bytes as frames read them,
    :func:`frame_source_bytes`). Each file's frames are merged into runs of
    the bytes they touch, the runs and the tables packed first-fit into
    banks, nothing across a bank's end."""
    if len(settings) != LEVELS:
        raise LevelAnimationsError("the settings are a byte for each level")
    tables: dict[object, Animation] = {
        level: one for level, one in sorted(levels.items()) if not one.is_empty
    }
    if global_table is not None and not global_table.is_empty:
        tables["global"] = global_table
    # The intervals every frame reads, per file.
    wanted: dict[int, set[tuple[int, int]]] = {}
    for table in tables.values():
        for one in table.slots:
            if not one.reads_files:
                continue
            for frame in one.frames:
                if not frame.is_empty:
                    span = (frame.offset, one.frame_bytes)
                    wanted.setdefault(frame.file, set()).add(span)
    runs: list[tuple[int, int, int]] = []  # file, start, end
    for file, spans in wanted.items():
        current: list[int] | None = None
        for start_, length in sorted(spans):
            end = start_ + length
            joins = current and start_ <= current[1]
            if joins and max(end, current[1]) - current[0] <= RUN_CAP:
                current[1] = max(current[1], end)
                continue
            if current:
                runs.append((file, current[0], current[1]))
            current = [start_, end]
        if current:
            runs.append((file, current[0], current[1]))
    banks: list[bytearray] = []

    def fit(size: int) -> tuple[int, int]:
        if size > BANK_CAPACITY:
            raise AnimationBanksFull(f"{size} bytes are more than one bank holds")
        for n, bank in enumerate(banks):
            if len(bank) + size <= BANK_CAPACITY:
                return n, BANK_START + len(bank)
        banks.append(bytearray())
        return len(banks) - 1, BANK_START

    placed: dict[tuple[int, int, int], tuple[int, int]] = {}
    for file, s, e in sorted(runs, key=lambda r: r[1] - r[2]):
        data = files[file][s:e]
        n, address = fit(len(data))
        banks[n] += data
        placed[(file, s, e)] = (n, address)
    by_file: dict[int, list[tuple[int, int, int, int]]] = {}
    for (file, s, e), (n, address) in placed.items():
        by_file.setdefault(file, []).append((s, e, n, address))

    def place(frame: Frame, length: int) -> tuple[int, int]:
        for s, e, n, address in by_file[frame.file]:
            if s <= frame.offset and frame.offset + length <= e:
                return address + frame.offset - s, n
        raise LevelAnimationsError(
            f"GFX{frame.file:03X} ${frame.offset:X} was not packed"
        )

    index = bytearray(INDEX_BYTES)
    for key, table in tables.items():
        size = len(_table_bytes(table, lambda f, n: (0, 0), BANK_START))
        n, address = fit(size)
        banks[n] += _table_bytes(table, place, address)
        row = GLOBAL_ROW if key == "global" else ROW_BYTES * int(key)  # type: ignore[call-overload]
        index[row : row + 3] = address.to_bytes(2, "little") + bytes((n,))
    index[SETTINGS_ROW:] = bytes(one & 0xF0 for one in settings)
    return Compiled(bytes(index), tuple(bytes(bank) for bank in banks))


def banks_needed(compiled: Compiled | None) -> int:
    """The banks the run reserves: one at least."""
    return 1 if compiled is None else compiled.bank_count


def needs_hack_code(animation: Animation) -> bool:
    """Whether any slot's trigger is set only by code outside the game."""
    return any(one.trigger.needs_hack_code for one in animation.slots)


def triggers_used(tables: Iterable[Animation | None]) -> frozenset[int]:
    return frozenset(
        one.trigger.number
        for table in tables
        if table is not None
        for one in table.slots
    )
