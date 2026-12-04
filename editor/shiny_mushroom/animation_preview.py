"""A level's animations in motion over its capture, with no emulator running.

The capture (:class:`~shiny_mushroom.level_snapshot.LevelSnapshot`) is the
machine one frame after the load: VRAM, CGRAM, the palette mirror, the
work RAM the game's own animations upload from, and the level animations'
engine RAM -- its 64 frame counters, the counter it last ran on, its
one-shot bits, the manual frames and custom bits the load set. A
:class:`Preview` carries on from there, frame by frame, exactly as the
cartridge does: :func:`smw_tools.level_animations.step` decides each run
(the 8-frame slot schedule, every trigger), and :meth:`Preview.advance`
applies what the VBlank would upload -- the game's three tile uploads
(:mod:`shiny_mushroom.stock_animations`), the global table's slots, the
level's, the flashing colour -- in that order, over copies of the
capture's memories.

The tables are the project's, as the build would compile them
(:func:`smw_tools.level_animations.check`): a frame naming a file the
project lacks uploads nothing, a BG2 or BG3 slot of a level that is not
compact is left out, and each is a :attr:`Preview.problems` sentence.

Each frame says what it touched (:class:`Touched`), so a picture redraws
only the blocks whose tiles or colours moved; :class:`BlockUses` answers
which blocks those are.

Qt-free.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace

from shiny_mushroom import stock_animations as stock
from shiny_mushroom.addresses import (
    ANIMATION_ENGINE_BYTES,
    PALETTE_MIRROR_BYTES,
    PIPE_TILES,
)
from shiny_mushroom.level import GHOST_TILES, Blocks, layer1_blocks, pipe_table
from shiny_mushroom.level_geometry import geometry, layer2_index
from shiny_mushroom.level_snapshot import LevelSnapshot
from shiny_mushroom.tilemap_word import CHAR_MASK, PALETTE_MASK, PALETTE_SHIFT
from smw_tools import level_animations as tools
from smw_tools.level_animations import (
    MAX_SLOTS,
    NO_TRIGGERS,
    Animation,
    BackgroundWrite,
    ColourWrite,
    MirrorWrite,
    Rotation,
    Setting,
    State,
    StockFlash,
    StockTiles,
    TileWrite,
)

#: Frames a second the game runs at, and so the preview.
FRAME_RATE = 60

#: Where in the engine's RAM (:data:`~shiny_mushroom.addresses.ANIMATION_ENGINE_RAM`)
#: the counter last run on, the manual frames, the 64 counters, the one-shot
#: bits and the custom bits are.
_LAST, _MANUAL, _COUNTERS, _ONE_SHOT, _CUSTOM = 0x03, 0x70, 0x80, 0xF8, 0xFC


#: VRAM words: below this, the layers' 4bpp tiles a Map16 tile can name;
#: from it to :data:`SPRITE_VRAM`, Layer 3's tiles and tilemap; from there
#: the sprites'.
LAYER3_VRAM = 0x4000
SPRITE_VRAM = 0x6000
#: CGRAM: the sprites' rows start here, Layer 3's palettes end here.
SPRITE_COLOURS = 0x80
LAYER3_COLOURS = 0x20


def engine_state(ram: bytes) -> tuple[State, tuple[int, ...], int]:
    """The engine's :class:`~smw_tools.level_animations.State`, manual
    frames and custom bits out of its RAM; a fresh engine for none."""
    if len(ram) < ANIMATION_ENGINE_BYTES:
        return State(), NO_TRIGGERS.manual, 0
    return (
        State(
            tuple(ram[_COUNTERS : _COUNTERS + 2 * MAX_SLOTS]),
            ram[_LAST],
            int.from_bytes(ram[_ONE_SHOT : _ONE_SHOT + 4], "little"),
        ),
        tuple(ram[_MANUAL : _MANUAL + 16]),
        int.from_bytes(ram[_CUSTOM : _CUSTOM + 2], "little"),
    )


@dataclass(frozen=True)
class Touched:
    """What one frame's uploads changed."""

    #: 4bpp tiles (chars ``$000``-``$3FF``) whose bytes moved.
    chars: frozenset[int] = frozenset()
    #: CGRAM colours that moved.
    colours: frozenset[int] = frozenset()
    #: Layer 3's VRAM moved.
    layer3: bool = False
    #: The sprites' VRAM moved.
    sprites: bool = False
    #: The background colour moved.
    backdrop: bool = False

    @property
    def anything(self) -> bool:
        return bool(
            self.chars or self.colours or self.layer3 or self.sprites or self.backdrop
        )


@dataclass(frozen=True)
class Tables:
    """What a preview animates: the level's own table and the global one as
    the build compiles them, the level's settings byte, and the bytes every
    frame reads."""

    level: Animation | None = None
    global_table: Animation | None = None
    setting: int = 0
    #: Each graphics file a frame names, as frames read it.
    files: Mapping[int, bytes] = field(default_factory=dict)
    #: The flashing colour's eight steps.
    flashing: tuple[int, ...] = stock.FLASHING
    #: Whether the cartridge carries the level animations at all; without
    #: them only the game's own animations run.
    feature: bool = True


@dataclass(frozen=True)
class Checked:
    level: Animation | None
    global_table: Animation | None
    problems: tuple[str, ...]


def checked(tables: Tables, compact: bool) -> Checked:
    """``tables`` as the cartridge runs them in a level that is or is not
    ``compact``, and every problem in the build's words."""
    sizes = {number: len(data) for number, data in tables.files.items()}
    problems: list[str] = []
    level = global_table = None
    if tables.level is not None:
        result = tools.check(tables.level, sizes, compact)
        level = result.animation
        problems += list(result.problems)
    if tables.global_table is not None:
        result = tools.check(tables.global_table, sizes, compact)
        global_table = result.animation
        problems += [f"the global table: {one}" for one in result.problems]
    return Checked(level, global_table, tuple(problems))


#: The engine's queue in its RAM: eight entries of seven bytes, the level's
#: four then the global table's, which the VBlank uploads global first.
QUEUE = 0xC0
QUEUE_ENTRY_BYTES = 7
QUEUE_ORDER = (4, 5, 6, 7, 0, 1, 2, 3)


@dataclass(frozen=True)
class QueuedUpload:
    """One entry of the engine's queue: ``length`` bytes a row of ``data``
    into VRAM from word ``destination`` (bit 15: a second row ``$100``
    words on), or -- ``colours`` -- ``length`` bytes into CGRAM from colour
    ``destination & $FF``, out of ``data`` or, with none, the palette
    mirror's copy."""

    colours: bool
    destination: int
    length: int
    data: bytes = b""


def encode_queue(uploads: Iterable[QueuedUpload]) -> bytes:
    """The queue as a capture carries it: per entry a kind byte, the
    destination and the length, the data's length and the data."""
    out = bytearray()
    for one in uploads:
        out.append(1 if one.colours else 0)
        out += one.destination.to_bytes(2, "little")
        out += one.length.to_bytes(2, "little")
        out += len(one.data).to_bytes(2, "little") + one.data
    return bytes(out)


def decode_queue(data: bytes) -> tuple[QueuedUpload, ...]:
    """:func:`encode_queue`'s bytes back; whatever does not read, nothing."""
    out, at = [], 0
    while at + 7 <= len(data):
        kind = data[at]
        destination = int.from_bytes(data[at + 1 : at + 3], "little")
        length = int.from_bytes(data[at + 3 : at + 5], "little")
        size = int.from_bytes(data[at + 5 : at + 7], "little")
        body = data[at + 7 : at + 7 + size]
        if len(body) != size:
            break
        out.append(QueuedUpload(bool(kind), destination, length, body))
        at += 7 + size
    return tuple(out)


#: What a run leaves for the next VBlank: the writes the upload makes.
_UPLOADED = (StockTiles, TileWrite, ColourWrite, StockFlash, BackgroundWrite)


class Preview:
    """One level's animations stepping over its capture.

    **A frame is the cartridge's frame**: the VBlank uploads what the last
    run queued -- the game's three tile uploads, the global table's slots,
    the level's, then colour ``$64`` from the frame counter as it then
    stands -- and the game loop runs the engine on the frame counter,
    writing the palette mirrors and the background colour mirror as it
    goes. So what the memories show after :meth:`advance` is the run before
    the one it made, as on the console. The capture stops between the two
    -- the engine has run on the counter before ``$14`` and its queue is
    waiting -- so the first frame uploads that queue
    (:attr:`~shiny_mushroom.level_snapshot.LevelSnapshot.animation_queue`)
    and the game's three uploads of that counter; an upload made again is the
    same bytes, so a capture taken after the VBlank comes out the same.
    """

    def __init__(self, snapshot: LevelSnapshot, tables: Tables) -> None:
        self._snapshot = snapshot
        self.vram = bytearray(snapshot.vram)
        self.cgram = bytearray(snapshot.cgram)
        mirror = snapshot.palette_mirror
        self.mirror = bytearray(
            mirror if len(mirror) == PALETTE_MIRROR_BYTES else snapshot.cgram
        )
        self.back_colour = snapshot.back_area_color
        self._buffers = snapshot.animated_buffers
        state, manual, custom = engine_state(snapshot.animation_ram)
        self.state = state
        #: The frame counter ``$14``: what the next run runs on -- the one
        #: after the engine's last, whether or not the capture's game loop
        #: had yet stepped ``$14`` past it.
        self.counter = snapshot.frame_counter & 0xFF
        if state.last is not None and snapshot.animation_ram:
            self.counter = (state.last + 1) & 0xFF
        #: Frames stepped since the capture.
        self.frames = 0
        self.triggers = replace(NO_TRIGGERS, manual=manual, custom=custom)
        #: One-shot bits the game sets on the next run only.
        self.pending_one_shot = 0
        self._tables = tables
        self._checked = checked(tables, snapshot.compact) if tables.feature else None
        # What the capture's VBlank has still to upload.
        before = (self.counter - 1) & 0xFF
        self._queued = decode_queue(snapshot.animation_queue)
        self._stock: list[tuple[int, int, bytes]] = self._stock_uploads(before)
        self._pending: tuple[tools.Write, ...] = ()
        if not self._setting & Setting.NO_STOCK_PALETTE:
            self._pending += (StockFlash(before),)

    @property
    def _setting(self) -> int:
        return self._tables.setting if self._checked is not None else 0

    @property
    def problems(self) -> tuple[str, ...]:
        return () if self._checked is None else self._checked.problems

    @property
    def tables(self) -> Tables:
        return self._tables

    def use_tables(self, tables: Tables) -> None:
        """Animate ``tables`` from the next run on, the engine's state kept:
        an edit to a table shows on its slot's next run."""
        self._tables = tables
        self._checked = (
            checked(tables, self._snapshot.compact) if tables.feature else None
        )

    @property
    def snapshot(self) -> LevelSnapshot:
        """The capture as it now stands: its memories animated."""
        return replace(
            self._snapshot,
            vram=bytes(self.vram),
            cgram=bytes(self.cgram),
            back_area_color=self.back_colour,
        )

    def _run(self) -> tuple[State, tuple[tools.Write, ...]]:
        triggers = replace(
            self.triggers, one_shot=self.triggers.one_shot | self.pending_one_shot
        )
        if self._checked is None:
            setting = Setting.NO_LEVEL | Setting.NO_GLOBAL
            level = global_table = None
        else:
            setting = self._tables.setting
            level, global_table = self._checked.level, self._checked.global_table
        return tools.step(
            self.state, level, global_table, setting, self.counter, triggers,
            self._snapshot.compact,
        )  # fmt: skip

    def advance(self) -> Touched:
        """One frame: the VBlank's uploads of the last run, then the engine's
        run on the frame counter, which steps on."""
        vram_before = bytes(self.vram)
        cgram_before = bytes(self.cgram)
        back_before = self.back_colour
        spans = self._upload()
        state, writes = self._run()
        self.state = state
        for write in writes:
            if isinstance(write, MirrorWrite):
                data = self._colour_bytes(
                    write.file, write.offset, write.values, write.count
                )
                if data is not None:
                    at = 2 * write.colour
                    self.mirror[at : at + len(data)] = data
            elif isinstance(write, Rotation):
                self._rotate(write)
        self._pending = tuple(w for w in writes if isinstance(w, _UPLOADED))
        # The game's own pick is made in the game loop, by the switches as
        # they then stand; the VBlank uploads it.
        if any(isinstance(w, StockTiles) for w in writes):
            self._stock = self._stock_uploads(self.counter)
        self.counter = (self.counter + 1) & 0xFF
        self.frames += 1
        self.pending_one_shot = 0
        return self._touched(vram_before, cgram_before, back_before, spans)

    def _upload(self) -> list[tuple[int, int]]:
        spans: list[tuple[int, int]] = []
        for one in self._queued:
            spans += self._queued_upload(one)
        self._queued = ()
        # The game's three uploads come first, every VBlank: with the tile
        # animation off they are its last pick again.
        for at, length, data in self._stock:
            self.vram[at : at + length] = data
            spans.append((at, at + length))
        for write in self._pending:
            if isinstance(write, StockFlash):
                # The VBlank reads the frame counter as it stands: the run
                # it uploads was on the one before.
                at = 2 * stock.FLASH_COLOUR
                value = stock.flash_colour(self.counter, self._tables.flashing)
                self.cgram[at : at + 2] = value.to_bytes(2, "little")
            elif isinstance(write, TileWrite):
                spans += self._tiles(write)
            elif isinstance(write, ColourWrite):
                self._colours(write)
            elif isinstance(write, BackgroundWrite):
                self.back_colour = write.value & 0x7FFF
        return spans

    def _queued_upload(self, one: QueuedUpload) -> list[tuple[int, int]]:
        if one.colours:
            at = 2 * (one.destination & 0xFF)
            data = one.data or bytes(self.mirror[at : at + one.length])
            data = data[: min(one.length, len(self.cgram) - at)]
            self.cgram[at : at + len(data)] = data
            return []
        spans = []
        rows = 2 if one.destination & 0x8000 else 1
        for row in range(rows):
            word = ((one.destination & 0x7FFF) + 0x100 * row) & 0x7FFF
            data = one.data[row * one.length : (row + 1) * one.length]
            at = 2 * word
            data = data[: len(self.vram) - at]
            self.vram[at : at + len(data)] = data
            spans.append((at, at + len(data)))
        return spans

    def _stock_uploads(self, counter: int) -> list[tuple[int, int, bytes]]:
        """The game's three uploads picked on ``counter``: VRAM byte, length
        and bytes."""
        if not self._buffers:
            return []
        t = self.triggers
        out = []
        for upload in stock.tile_uploads(
            counter, self._snapshot.fg_bg_tileset,
            t.blue_p_switch, t.silver_p_switch, t.on_off,
        ):  # fmt: skip
            start = upload.address - stock.BUFFERS_START
            data = self._buffers[start : start + upload.length]
            if len(data) == upload.length:
                out.append((2 * upload.vram, upload.length, data))
        return out

    def _tiles(self, write: TileWrite) -> list[tuple[int, int]]:
        data = self._tables.files.get(write.file, b"")[
            write.offset : write.offset + write.length
        ]
        if len(data) != write.length:
            return []
        at = 2 * (write.address & 0x7FFF)
        data = data[: len(self.vram) - at]
        self.vram[at : at + len(data)] = data
        return [(at, at + len(data))]

    def _colour_bytes(
        self, file: int | None, offset: int, values: tuple[int, ...], count: int
    ) -> bytes | None:
        if values:
            return b"".join((v & 0x7FFF).to_bytes(2, "little") for v in values)
        if file is None:
            return None
        data = self._tables.files.get(file, b"")[offset : offset + 2 * count]
        return data if len(data) == 2 * count else None

    def _colours(self, write: ColourWrite) -> None:
        at = 2 * write.colour
        if write.from_mirror:
            data = bytes(self.mirror[at : at + 2 * write.count])
        else:
            data = self._colour_bytes(
                write.file, write.offset, write.values, write.count
            )
            if data is None:
                return
        data = data[: len(self.cgram) - at]
        self.cgram[at : at + len(data)] = data

    def _rotate(self, write: Rotation) -> None:
        at, n = 2 * write.colour, write.count
        colours = [self.mirror[at + 2 * i : at + 2 * i + 2] for i in range(n)]
        if write.direction > 0:
            colours = colours[-1:] + colours[:-1]
        else:
            colours = colours[1:] + colours[:1]
        self.mirror[at : at + 2 * n] = b"".join(colours)

    def _touched(
        self,
        vram_before: bytes,
        cgram_before: bytes,
        back_before: int,
        spans: list[tuple[int, int]],
    ) -> Touched:
        chars: set[int] = set()
        layer3 = sprites = False
        for start, end in spans:
            if vram_before[start:end] == self.vram[start:end]:
                continue
            for tile in range(start // 32, (end + 31) // 32):
                lo, hi = tile * 32, tile * 32 + 32
                if vram_before[lo:hi] == self.vram[lo:hi]:
                    continue
                word = lo // 2
                if word < LAYER3_VRAM:
                    chars.add(tile)
                elif word < SPRITE_VRAM:
                    layer3 = True
                else:
                    sprites = True
        colours: frozenset[int] = frozenset()
        if cgram_before != self.cgram:
            colours = frozenset(
                n
                for n in range(256)
                if cgram_before[2 * n : 2 * n + 2] != self.cgram[2 * n : 2 * n + 2]
            )
        if any(n >= SPRITE_COLOURS for n in colours):
            sprites = True
        return Touched(
            frozenset(chars), colours, layer3, sprites, back_before != self.back_colour
        )


class BlockUses:
    """Which blocks of a level's picture draw each 4bpp tile and each
    palette row, on Layer 1 and Layer 2 -- what a frame's :class:`Touched`
    turns into blocks to redraw."""

    def __init__(
        self, snapshot: LevelSnapshot, layer1: bool = True, layer2: bool = True
    ) -> None:
        shape = geometry(snapshot)
        self._chars: dict[int, set[tuple[int, int]]] = {}
        self._rows: dict[int, set[tuple[int, int]]] = {}
        cells: dict[tuple, list[tuple[int, int]]] = {}
        if layer1:
            for row in range(shape.rows):
                for column in range(shape.columns):
                    number = snapshot.tile(shape.index(column, row))
                    key = (
                        1,
                        number,
                        pipe_table(column) if number in PIPE_TILES else None,
                    )
                    cells.setdefault(key, []).append((column, row))
        if layer2:
            for row in range(shape.rows):
                for column in range(shape.columns):
                    number = snapshot.layer2_tile(
                        layer2_index(snapshot, shape, column, row)
                    )
                    cells.setdefault((2, number, None), []).append((column, row))
        one = layer1_blocks(snapshot) if layer1 else None
        two = Blocks(snapshot, layer2=True) if layer2 else None
        for (layer, number, _table), positions in cells.items():
            if layer == 1:
                assert one is not None
                column = positions[0][0]
                words = list(one.words(number, column))
                if number in GHOST_TILES:
                    words += one.words(GHOST_TILES[number], column)
            else:
                assert two is not None
                words = list(two.words(number))
            for word in words:
                self._chars.setdefault(word & CHAR_MASK, set()).update(positions)
                self._rows.setdefault(
                    (word & PALETTE_MASK) >> PALETTE_SHIFT, set()
                ).update(positions)

    def blocks(self, touched: Touched) -> set[tuple[int, int]]:
        """The blocks ``touched`` changes the look of."""
        out: set[tuple[int, int]] = set()
        for char in touched.chars:
            out |= self._chars.get(char, set())
        for colour in touched.colours:
            if colour < SPRITE_COLOURS and colour & 0xF:
                out |= self._rows.get(colour >> 4, set())
        return out


def triggers_in(tables: Iterable[Animation | None]) -> frozenset[int]:
    """Every trigger the tables' slots use."""
    return tools.triggers_used(tables)
