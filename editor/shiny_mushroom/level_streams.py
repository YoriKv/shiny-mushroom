"""What a level's object streams and sprite list hold that a cartridge cannot
run, and the level with it taken out.

The loader walks a stream record by record, and the stride it takes over
each is the record's own: three bytes, four for the screen exit, five for
Lunar Magic's expanded exit, four to eight for its direct-tile objects
(:func:`shiny_mushroom.objects.record_size`). A cartridge that does not know
a record dispatches it as something else -- the stock game reads a ``27`` as
a three-byte tileset object and every record after it from the wrong byte,
and jumps to ``$000000`` for an extended object ``02``-``0F`` -- and either
way the machine is gone a few records later, usually in the middle of the
stack. A record placed past the screens the tile buffer holds for its layer
is written past the buffer's end, into low RAM. A sprite numbered past the
scroll sprites' tables is dispatched through the bytes behind them.

So a stream is checked against the cartridge that is to run it,
:class:`Cartridge`, and the levels that read it, :class:`Reader`: every
record that cartridge would misread, or that would write out of bounds for
one of its readers, is a :class:`Refusal`. :func:`safe_region` is **the one
function that turns a region into what a cartridge can run** -- the
build, every patch that writes a level's streams into a cartridge image
(:mod:`shiny_mushroom.rom_patches`), Import and Add a File all go through
it -- and its output passes the check with nothing refused.

Qt-free, like every model module.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from shiny_mushroom.header import HEADER_SIZE, LAYER2_IMAGE_MODES
from shiny_mushroom.hexnum import hexbytes, hexnum
from shiny_mushroom.level_geometry import (
    HORIZONTAL_LAYER2_SCREENS,
    HORIZONTAL_ROWS,
    SCREEN_COLUMNS,
    VERTICAL_COLUMNS,
    VERTICAL_LAYER2_SCREENS,
    VERTICAL_RIGHT_HALF,
    VERTICAL_ROWS,
    VERTICAL_SCREENS,
    VERTICAL_STRIDE,
    Geometry,
)
from shiny_mushroom.metadata import HEIGHT, LENGTH, OBJECTS, WIDTH
from shiny_mushroom.mwl import LAYER1, LAYER2, SPRITES, Container
from shiny_mushroom.objects import (
    EXPANDED_EXIT,
    EXTENDED_OBJECT,
    JUMP_ROWS,
    SCREEN_JUMP,
    SIZED_OBJECTS,
    SWAPPED_JUMP,
    TERMINATOR,
    LevelObject,
    any_jump,
    exit_destination,
    jump_rows,
    parse_objects,
    rewritten,
    screen_jump,
    stock_exit_bytes,
)
from shiny_mushroom.sprites import FIRST_SCROLL, sprite_records
from smw_tools import custom_tiles
from smw_tools import level_dimensions as dimensions
from smw_tools.features import (
    CUSTOM_SPRITES,
    CUSTOM_TILES,
    LEVEL_DIMENSIONS,
    LUNAR_MAGIC_LEVELS,
)

#: The level modes whose Layer 1 is vertical, and those whose Layer 2 is:
#: bits 0 and 1 of the stock cartridge's ``VerticalTable``.
VERTICAL_LAYER1_MODES = frozenset({0x03, 0x04, 0x07, 0x08, 0x0A, 0x0D})
VERTICAL_LAYER2_MODES = frozenset({0x05, 0x06, 0x07, 0x08})

#: The numbers a level header's screen count field holds: screens less one.
SCREEN_COUNT_MASK = 0x1F

#: The most screens a record's five bits can name, and the entries the
#: loader's per-screen pointer tables hold for both layers together.
MAX_SCREENS = 0x20

#: The tile buffer each layer's blocks are written into, in bytes a plane,
#: and a row of blocks in it.
BUFFER = dimensions.BUFFER_BYTES
ROW_BYTES = SCREEN_COLUMNS

#: What the stock crossing primitive steps the write pointers by at a
#: sixteenth column, whatever the layout: a stock-height screen.
STOCK_CROSSING = dimensions.STOCK_HEIGHT

#: The highest secondary entrance a screen exit can name on this cartridge:
#: the arrival table holds rows to ``$1FF``.
LAST_ENTRANCE = 0x1FF

#: The Lunar Magic objects past the stock three bytes, which only a
#: cartridge with the custom tiles reads at their own length.
LENGTHENED = frozenset(
    {
        custom_tiles.DIRECT_PAGE0,
        custom_tiles.DIRECT_PAGE1,
        custom_tiles.DIRECT_LOW_PAGES,
        custom_tiles.DIRECT_HIGH_PAGES,
        custom_tiles.USER_DEFINED,
    }
)

#: The extended objects no cartridge has a routine for: the stock table's
#: null entries past the two the features fill.
UNDISPATCHED = range(0x04, 0x10)

#: The scroll sprites the cartridge's two dispatch tables hold, from
#: :data:`~shiny_mushroom.sprites.FIRST_SCROLL`: fifteen, to ``$F5``. A
#: number past them indexes the tables' neighbours as pointers; a hack that
#: uses one has patched in a scroll sprite of its own.
LAST_SCROLL = FIRST_SCROLL + 0x0E

#: The Refusal layer a sprite record is reported under.
SPRITE_LIST = 0

#: How far a standard object reaches along an axis its settings byte does
#: not size -- one whose nibble picks a variant or one the measurement
#: could not finish -- across and down: the most the object-size sweep
#: measured any such axis reach (docs/smw/object-sizes.md), past the one
#: object that runs on along the level, the forest tree top.
VARIANT_REACH = (4, 3)
RUNS_ON = {("Grassland", 0x33): (0x100, 6)}

#: How far each extended object reaches, across and down, measured alone in
#: a level as the standard objects were: the ones past a block across and
#: two down, by settings byte. Every other one -- the aliases of the door
#: among them -- reaches :data:`EXTENDED_DEFAULT`.
EXTENDED_REACH = {
    0x42: (2, 1),
    0x43: (2, 1),
    0x49: (6, 13),
    0x4A: (4, 4),
    0x4D: (2, 2),
    0x4E: (2, 2),
    0x4F: (2, 2),
    0x50: (2, 2),
    0x56: (2, 1),
    0x5F: (43, 17),
    0x61: (3, 3),
    0x62: (3, 3),
    0x63: (3, 3),
    0x64: (2, 2),
    0x65: (2, 2),
    0x66: (4, 4),
    0x67: (4, 4),
    0x70: (2, 1),
    0x71: (4, 6),
    0x72: (4, 6),
    0x73: (4, 6),
    0x74: (4, 6),
    0x7F: (2, 2),
    0x80: (10, 14),
    0x82: (9, 5),
    0x83: (6, 4),
    0x84: (9, 14),
    0x85: (160, 10),
    0x86: (2, 2),
    0x8A: (2, 2),
    0x8B: (2, 2),
    0x8C: (2, 2),
    0x8D: (2, 2),
    0x8F: (2, 2),
    0x90: (2, 3),
    0x93: (2, 2),
    0x94: (2, 2),
    0x95: (1, 3),
    0x96: (1, 3),
}
EXTENDED_DEFAULT = (1, 2)

#: How far each object whose settings byte holds a length in its own units
#: reaches, by object table and number: its far corner across and down at
#: a length of one unit -- the largest over the variants measured -- and
#: the most a unit adds to each, from the object-size sweep
#: (docs/smw/object-sizes.md, ``editor/tools/measure_object_sizes.py``).
#: A slope grows towards its origin's left, so its far column moves by
#: nothing a step.
LENGTH_REACH = {
    ("Grassland", 0x12): (4, 3, 0, 1),
    ("Grassland", 0x39): (3, 3, 0, 1),
    ("Grassland", 0x3A): (5, 4, 1, 1),
    ("Grassland", 0x3B): (3, 4, 1, 1),
    ("Grassland", 0x3C): (4, 4, 3, 0),
    ("Castle", 0x12): (4, 3, 0, 1),
    ("Castle", 0x35): (4, 4, 2, 2),
    ("Castle", 0x3D): (2, 3, 0, 1),
    ("Rope", 0x12): (4, 3, 0, 1),
    ("Rope", 0x37): (2, 3, 0, 1),
    ("Rope", 0x3A): (4, 2, 0, 1),
    ("Rope", 0x3B): (2, 4, 1, 2),
    ("Underground", 0x12): (4, 3, 0, 1),
    ("Underground", 0x37): (28, 17, 16, 0),
    ("Underground", 0x39): (4, 3, 0, 1),
    ("Underground", 0x3C): (2, 5, 1, 2),
    ("GhostHouse", 0x12): (4, 3, 0, 1),
    ("GhostHouse", 0x34): (7, 4, 4, 0),
}

#: The least a length object is taken to reach, over the measurement:
#: the sweep tries three of a variant nibble's sixteen values, so a far
#: corner at one unit of eight across and five down -- the widest slope
#: variant's width, the steepest slope's height -- and two blocks a unit
#: each way, a slope's step, whichever way it grows.
LENGTH_FLOOR = (8, 5, 2, 2)

#: The most passes an eight-bit counter makes: what a size field of zero
#: means to the routines that test after decrementing (the measured
#: ``runaway`` nibbles).
RUNAWAY_REACH = 0x100


@dataclass(frozen=True)
class Cartridge:
    """What a cartridge reads of a level past the stock game: the three
    features that give records a routine, and whether its sprite list is
    strided by the project's own sprites."""

    custom_tiles: bool = False
    lunar_magic_levels: bool = False
    level_dimensions: bool = False
    #: Whether the cartridge reads custom sprites, whose records' extra
    #: bytes are the project's to say -- so a sprite list is walked only
    #: on a cartridge without them, at the stock stride.
    custom_sprites: bool = False

    @classmethod
    def of(cls, features: Iterable[str]) -> Cartridge:
        held = set(features)
        return cls(
            custom_tiles=CUSTOM_TILES.id in held,
            lunar_magic_levels=LUNAR_MAGIC_LEVELS.id in held,
            level_dimensions=LEVEL_DIMENSIONS.id in held,
            custom_sprites=CUSTOM_SPRITES.id in held,
        )


@dataclass(frozen=True)
class Reader:
    """One level reading a stream: what decides how its records land --
    the level mode, the dimensions byte, the tileset whose objects they
    are -- taken from the level's Layer 1 header."""

    mode: int = 0
    dimension: int = 0
    tileset: int = 0

    @classmethod
    def of(cls, header: bytes, dimension: int = 0) -> Reader:
        mode = header[1] & 0x1F if len(header) > 1 else 0
        tileset = header[4] & 0x0F if len(header) > 4 else 0
        return cls(mode, dimension, tileset)


@dataclass(frozen=True)
class Refusal:
    """One record a cartridge cannot run, and why."""

    layer: int
    offset: int
    screen: int
    record: bytes
    reason: str

    def __str__(self) -> str:
        where = f"Layer {self.layer}" if self.layer else "Sprite"
        return (
            f"{where} record {hexbytes(self.record)} on screen "
            f"{hexnum(self.screen, 2)}: {self.reason}"
        )


def vertical(level_mode: int, layer: int) -> bool:
    """Whether a level of ``level_mode`` lays ``layer`` out vertically."""
    modes = VERTICAL_LAYER1_MODES if layer == 1 else VERTICAL_LAYER2_MODES
    return level_mode in modes


def layer2_objects(level_mode: int) -> bool:
    """Whether a level of ``level_mode`` reads its Layer 2 as objects."""
    return level_mode not in LAYER2_IMAGE_MODES


def rows_of(cart: Cartridge, dimension: int, level_mode: int) -> int:
    """A horizontal layer's height in rows on this cartridge."""
    if not cart.level_dimensions:
        return HORIZONTAL_ROWS
    return dimensions.rows(dimensions.effective(dimension, level_mode))


def screens_held(
    cart: Cartridge, dimension: int, level_mode: int, layer: int = 1
) -> int:
    """How many screens the tile buffer holds for ``layer`` of a level of
    ``level_mode`` and dimensions byte ``dimension``: the stock layout's
    fourteen or twenty-eight vertical ones, and a horizontal level's as many
    as its height fits -- sixteen a layer where Layer 2 is objects."""
    objects = layer2_objects(level_mode)
    if vertical(level_mode, layer):
        return VERTICAL_SCREENS if not objects else VERTICAL_LAYER2_SCREENS
    value = (
        dimensions.effective(dimension, level_mode)
        if cart.level_dimensions
        else dimensions.DEFAULT
    )
    if layer == 2:
        return dimensions.layer2_screens(value)
    return dimensions.screens(value, objects)


def shape_of(cart: Cartridge, dimension: int, level_mode: int, layer: int) -> Geometry:
    """The geometry a layer's records are placed in -- the whole buffer's
    worth of screens, so a record past the budget is still placed where
    the loader would put it."""
    if vertical(level_mode, layer):
        return Geometry(VERTICAL_COLUMNS, MAX_SCREENS * VERTICAL_ROWS, True)
    rows = rows_of(cart, dimension, level_mode)
    return Geometry(MAX_SCREENS * SCREEN_COLUMNS, rows, False)


def layer_base(cart: Cartridge, dimension: int, level_mode: int, layer: int) -> int:
    """Where ``layer``'s first screen starts in the tile buffer: the start for
    Layer 1, and for a Layer 2 drawn out of objects sixteen horizontal
    screens of the level's height in, or fourteen vertical ones -- the
    stock layout, which the level dimensions keep whatever the height."""
    if layer == 1:
        return 0
    if vertical(level_mode, layer):
        return VERTICAL_LAYER2_SCREENS * VERTICAL_STRIDE
    return HORIZONTAL_LAYER2_SCREENS * rows_of(cart, dimension, level_mode) * ROW_BYTES


def table_screens(level_mode: int, layer: int) -> int:
    """How many screens ``layer``'s records may be placed on before the
    loader's per-screen pointer tables run out: thirty-two for Layer 1,
    and for Layer 2 -- whose entries are the second part of the same
    tables -- what is left past the screens it starts at."""
    if layer == 1:
        return MAX_SCREENS
    if vertical(level_mode, layer):
        return MAX_SCREENS - VERTICAL_LAYER2_SCREENS
    return MAX_SCREENS - HORIZONTAL_LAYER2_SCREENS


def refusal(obj: LevelObject, cart: Cartridge) -> str | None:
    """Why ``cart`` cannot run ``obj``'s record, or ``None``."""
    if obj.number == EXTENDED_OBJECT:
        settings = obj.settings
        if settings == EXPANDED_EXIT:
            destination = exit_destination(obj)
            if destination > LAST_ENTRANCE:
                return (
                    f"a screen exit to secondary entrance {hexnum(destination, 4)}, "
                    f"past the {hexnum(LAST_ENTRANCE, 3)} this cartridge numbers"
                )
            if not cart.lunar_magic_levels:
                needs = LUNAR_MAGIC_LEVELS.name
                return f"Lunar Magic's five-byte screen exit needs {needs}"
        elif settings == SWAPPED_JUMP and not cart.level_dimensions:
            return f"Lunar Magic's swapped screen jump needs {LEVEL_DIMENSIONS.name}"
        elif settings in UNDISPATCHED:
            number = hexnum(settings, 2)
            return f"extended object {number}, which no cartridge has a routine for"
        return None
    if obj.number in LENGTHENED and not cart.custom_tiles:
        return f"Lunar Magic's object {hexnum(obj.number, 2)} needs {CUSTOM_TILES.name}"
    return None


def translation(obj: LevelObject, cart: Cartridge) -> bytes | None:
    """The stock four-byte exit a cartridge without the Lunar Magic tables
    runs in place of an expanded exit whose destination four bytes can
    name -- the same exit, lossless -- or ``None``."""
    if (
        cart.lunar_magic_levels
        or obj.number != EXTENDED_OBJECT
        or obj.settings != EXPANDED_EXIT
    ):
        return None
    return stock_exit_bytes(obj.data)


def reach(obj: LevelObject, tileset: int) -> tuple[int, int]:
    """How far ``obj`` reaches from its origin, across and down, in blocks:
    at least as far as the cartridge writes it.

    The record's own extents where the format states them (objects
    ``01``-``0E`` and the direct-tile objects); an extended object's
    measured shape (:data:`EXTENDED_REACH`); and otherwise the measured
    role of each nibble in the level's tileset
    (:meth:`~shiny_mushroom.metadata.ObjectMetadata.size_of`): a width or
    height is its nibble plus one, or :data:`RUNAWAY_REACH` where a
    settings byte of zero sends the routine round its counter -- the one
    value the sweep saw run away; object ``21``'s whole byte is its width;
    a length in the object's own units reaches what :data:`LENGTH_REACH`
    measured, and :data:`LENGTH_FLOOR` at least, along both axes, since
    which axis a step grows depends on the variant; and an axis nothing
    sizes reaches :data:`VARIANT_REACH`, or :data:`RUNS_ON`'s."""
    if obj.direct or obj.number in SIZED_OBJECTS:
        return obj.width, obj.height
    if obj.number == EXTENDED_OBJECT:
        return EXTENDED_REACH.get(obj.settings, EXTENDED_DEFAULT)
    size = OBJECTS.size_of(tileset, obj.number)
    group = OBJECTS.tileset_groups.get(tileset & 0x0F, "")
    settings = obj.settings
    across, down = RUNS_ON.get((group, obj.number), VARIANT_REACH)
    if size.whole is not None:
        whole = RUNAWAY_REACH if not settings and size.runaway else settings + 1
        return whole, down
    units = 0
    lengths = False
    for name, role, value in (
        ("low", size.low, settings & 0x0F),
        ("high", size.high, settings >> 4),
    ):
        runaway = not settings and name in size.runaway
        if role == WIDTH:
            across = RUNAWAY_REACH if runaway else value + 1
        elif role == HEIGHT:
            down = RUNAWAY_REACH if runaway else value + 1
        elif role == LENGTH:
            lengths = True
            units += RUNAWAY_REACH if runaway else max(value - 1, 0)
    if lengths:
        measured = LENGTH_REACH.get((group, obj.number), LENGTH_FLOOR)
        far_across, far_down, step_across, step_down = (
            max(one, floor) for one, floor in zip(measured, LENGTH_FLOOR, strict=True)
        )
        across = max(across, far_across + step_across * units)
        down = max(down, far_down + step_down * units)
    return across, down


def _last_byte(obj: LevelObject, row: int, shape: Geometry, tileset: int) -> int:
    """Where in its layer the last block ``obj`` writes lands, in the tile
    buffer's bytes -- its far corner (:func:`reach`) from ``row``, the row
    the cartridge places it on, at the stride the loader steps by. A row
    past a horizontal screen's height is the next screen's top, as the
    loader's arithmetic has it. In a vertical layer each sixteen columns
    crossed step the pointers on by the stock primitive's ``$1B0`` and each
    sixteen rows by ``$100``, the right half -- where the custom tiles' walk
    steps a half screen, ``$100``, and a whole one, ``$200``, as Lunar
    Magic's cartridge does -- so an object lands where the cartridge writes
    it, not where it looks."""
    width, height = reach(obj, tileset)
    column = obj.column + width - 1
    if shape.vertical:
        screen, within = divmod(obj.row, VERTICAL_ROWS)
        half = (
            VERTICAL_RIGHT_HALF
            if obj.column % VERTICAL_COLUMNS >= SCREEN_COLUMNS
            else 0
        )
        crossings = (obj.column % SCREEN_COLUMNS + width - 1) // SCREEN_COLUMNS
        down = within + height - 1
        if obj.direct:
            step, row_step = VERTICAL_RIGHT_HALF, VERTICAL_STRIDE
        else:
            step, row_step = STOCK_CROSSING, VERTICAL_RIGHT_HALF
        screens_down, down = divmod(down, VERTICAL_ROWS)
        return (
            screen * VERTICAL_STRIDE
            + half
            + screens_down * row_step
            + down * ROW_BYTES
            + crossings * step
            + column % SCREEN_COLUMNS
        )
    screen, within = divmod(column, SCREEN_COLUMNS)
    return (screen * shape.rows + row + height - 1) * ROW_BYTES + within


def placements(
    stream: bytes, shape: Geometry, cart: Cartridge
) -> list[tuple[LevelObject, int, int]]:
    """Each record of ``stream`` as ``(record, screen, row)``: the screen
    the loader's cursor puts it on and the row ``cart`` places it at.

    The rows differ from :func:`~shiny_mushroom.objects.parse_objects`' only
    in a horizontal layer on a cartridge without the level dimensions,
    which reads no vertical jump: the stock screen jump's second nibble is
    read by nothing there."""
    out = []
    jumped = 0
    for obj in parse_objects(stream, shape):
        row = obj.row
        if obj.movable and not shape.vertical and not cart.level_dimensions:
            row -= jumped
        out.append((obj, obj.screen, row))
        if (
            not shape.vertical
            and obj.number == EXTENDED_OBJECT
            and obj.settings in (SCREEN_JUMP, SWAPPED_JUMP)
        ):
            jumped = jump_rows(obj)
    return out


def _reasons(
    stream: bytes, cart: Cartridge, reader: Reader, layer: int
) -> tuple[Geometry, dict[int, tuple[LevelObject, str]]]:
    """Every record of ``stream`` ``cart`` cannot run for ``reader``, by
    offset, with why -- and the geometry the stream was read in."""
    shape = shape_of(cart, reader.dimension, reader.mode, layer)
    base = layer_base(cart, reader.dimension, reader.mode, layer)
    screens = table_screens(reader.mode, layer)
    found: dict[int, tuple[LevelObject, str]] = {}
    for obj, screen, row in placements(stream, shape, cart):
        reason = refusal(obj, cart)
        if reason is None and obj.movable:
            if screen >= screens:
                reason = (
                    f"it is on screen {hexnum(screen, 2)}, past the "
                    f"{screens} the loader's screen tables hold for its layer"
                )
            elif base + _last_byte(obj, row, shape, reader.tileset) >= BUFFER:
                reason = "it writes past the end of the tile buffer"
        if reason is not None:
            found[obj.offset] = (obj, reason)
    return shape, found


def refusals(
    stream: bytes, cart: Cartridge, reader: Reader, layer: int = 1
) -> list[Refusal]:
    """Every record of ``stream`` that ``cart`` cannot run when ``reader``
    reads it as its ``layer``: a record the cartridge has no routine for or
    reads at the wrong length, and one placed past the screens the loader's
    tables point at or writing past the end of the tile buffer. A record
    writing over the next layer's screens, or a row of the next screen, is
    the level's own business -- Lunar Magic's cartridge writes it there too
    -- and is kept. :func:`safe_stream`'s output has none."""
    _shape, found = _reasons(stream, cart, reader, layer)
    return [
        Refusal(layer, obj.offset, obj.screen, bytes(obj.data), reason)
        for obj, reason in found.values()
    ]


def terminated(stream: bytes, shape: Geometry) -> bool:
    """Whether ``stream`` ends in the terminator the loader stops at, after
    whole records."""
    found = parse_objects(stream, shape)
    end = found[-1].offset + len(found[-1].data) if found else 0
    return end < len(stream) and stream[end] == TERMINATOR


def _jump_writer(cart: Cartridge, shape: Geometry):  # noqa: ANN202
    """The jumps ``cart`` runs, for :func:`~shiny_mushroom.objects.rewritten`:
    any on a cartridge with the level dimensions, and the stock jump
    elsewhere -- whose second nibble no one reads there, so it carries the
    vertical jump only where the nibble can hold it."""
    if cart.level_dimensions or shape.vertical:
        return any_jump

    def stock(screen: int, rows_down: int) -> bytes | None:
        if screen >= MAX_SCREENS:
            return None
        return screen_jump(screen, rows_down if rows_down < 0x10 * JUMP_ROWS else 0)

    return stock


def _one_pass(
    stream: bytes, cart: Cartridge, reader: Reader, layer: int
) -> tuple[bytes, list[Refusal]]:
    """``stream`` with what :func:`refusals` names taken out -- an expanded
    exit the cartridge has no routine for written as the stock exit where
    four bytes name it -- every other record kept where it was, and a
    terminator where the stream had none."""
    shape, found = _reasons(stream, cart, reader, layer)
    out: list[Refusal] = []
    translated: dict[int, bytes] = {}
    for offset, (obj, reason) in found.items():
        stock = translation(obj, cart)
        if stock is not None:
            translated[offset] = stock
        else:
            out.append(Refusal(layer, offset, obj.screen, bytes(obj.data), reason))
    kept, unplaced = rewritten(
        stream,
        shape,
        lambda obj: obj.offset in found,
        lambda obj: translated.get(obj.offset),
        _jump_writer(cart, shape),
        rows_read=cart.level_dimensions,
    )
    out += [
        Refusal(
            layer,
            obj.offset,
            obj.screen,
            bytes(obj.data),
            "its screen cannot be reached once the records before it are left out",
        )
        for obj in unplaced
    ]
    if not terminated(kept, shape):
        records = parse_objects(kept, shape)
        end = records[-1].offset + len(records[-1].data) if records else 0
        kept = kept[:end] + bytes((TERMINATOR,))
        screen = records[-1].screen if records else 0
        out.append(Refusal(layer, end, screen, b"", "the stream had no end"))
    return kept, out


def safe_stream(
    stream: bytes, cart: Cartridge, readers: Sequence[Reader], layer: int = 1
) -> tuple[bytes, list[Refusal]]:
    """``stream`` -- an object stream, no header -- as ``cart`` can run it
    for every one of ``readers``, and what was taken out.

    Each pass (:func:`_one_pass`) keeps every record it does not take out
    on the screen and row it had, so its output can only be refused for
    what it was refused for already; the passes run, reader by reader,
    until none refuses anything. Every pass that refuses something takes
    out at least one of the input's records and writes back no record any
    reader refuses -- a jump the cartridge runs, a stock exit -- so the
    loop ends within as many rounds as the stream has records; the bound
    is kept anyway, and past it the stream is the terminator alone."""
    readers = list(dict.fromkeys(readers)) or [Reader()]
    shape = shape_of(cart, readers[0].dimension, readers[0].mode, layer)
    bound = len(parse_objects(stream, shape)) + 2
    held = bytes(stream)
    taken: list[Refusal] = []
    for _ in range(bound):
        settled = True
        for reader in readers:
            kept, found = _one_pass(held, cart, reader, layer)
            if kept != held:
                settled = False
                taken += [one for one in found if one not in taken]
                held = kept
        if settled:
            return held, taken
    taken.append(Refusal(layer, 0, 0, held, "the stream could not be made safe"))
    return bytes((TERMINATOR,)), taken


def sprite_refusals(stream: bytes, cart: Cartridge) -> list[Refusal]:
    """Every record of the sprite list ``stream`` -- its header byte first --
    that ``cart`` cannot run: a scroll sprite past :data:`LAST_SCROLL`. Empty
    on a cartridge with custom sprites, whose stride the project's sprites
    decide."""
    if cart.custom_sprites:
        return []
    out = []
    for offset, _base in sprite_records(stream, {}, cart.level_dimensions):
        record = bytes(stream[offset : offset + 3])
        first, second, number = record
        if number > LAST_SCROLL:
            screen = (second & 0x0F) | ((first << 3) & 0x10)
            reason = (
                f"scroll sprite {hexnum(number, 2)}, past the "
                f"{hexnum(LAST_SCROLL, 2)} the cartridge's tables end at"
            )
            out.append(Refusal(SPRITE_LIST, offset, screen, record, reason))
    return out


def safe_sprites(stream: bytes, cart: Cartridge) -> tuple[bytes, list[Refusal]]:
    """``stream`` with every record :func:`sprite_refusals` names taken out:
    a sprite record places itself, so nothing else moves. Under Lunar
    Magic's list format a record whose own first byte is ``$FF`` is written
    behind the escape ``$FF``, which goes with it -- left behind, it would
    read the next record's first byte as a command."""
    found = sprite_refusals(stream, cart)
    held = bytearray(stream)
    for one in reversed(found):
        start = one.offset
        if one.record[0] == TERMINATOR and start > 0 and held[start - 1] == TERMINATOR:
            start -= 1
        del held[start : one.offset + len(one.record)]
    return bytes(held), found


@dataclass(frozen=True)
class SafeRegion:
    """One region of a level as a cartridge can run it, and what was taken
    out of it."""

    payload: bytes
    refused: tuple[Refusal, ...] = ()
    #: The header's screen count where it named more than the buffer holds
    #: and was brought down to that, as ``(was, now)``.
    screens: tuple[int, int] | None = None

    @property
    def problems(self) -> tuple[str, ...]:
        said = [str(one) for one in self.refused]
        if self.screens is not None:
            was, now = self.screens
            said.insert(
                0, f"its header names {was} screens, past the {now} the buffer holds"
            )
        return tuple(said)


def safe_region(
    region: int, payload: bytes, cart: Cartridge, readers: Sequence[Reader]
) -> SafeRegion:
    """**The one function** that turns a level's region into what ``cart``
    can run for every one of ``readers``: ``region`` is
    :data:`~shiny_mushroom.mwl.LAYER1` or :data:`~shiny_mushroom.mwl.LAYER2`
    -- five header bytes and an object stream -- or
    :data:`~shiny_mushroom.mwl.SPRITES`, a sprite list.

    A Layer 1 header naming more screens than the buffer holds for a reader
    is brought down to the fewest any holds; its stream goes through
    :func:`safe_stream`, a Layer 2 stream likewise for the readers whose
    mode reads Layer 2 as objects, and a sprite list through
    :func:`safe_sprites`. The output passes :func:`refusals` and
    :func:`sprite_refusals` with nothing refused."""
    if region == SPRITES:
        kept, found = safe_sprites(payload, cart)
        return SafeRegion(kept, tuple(found))
    readers = list(readers) or [Reader.of(payload[:HEADER_SIZE])]
    header = bytearray(payload[:HEADER_SIZE])
    stream = payload[HEADER_SIZE:]
    layer = 2 if region == LAYER2 else 1
    if layer == 2:
        readers = [one for one in readers if layer2_objects(one.mode)]
        if not readers:
            return SafeRegion(bytes(payload))
    screens = None
    if layer == 1 and len(header) == HEADER_SIZE:
        held = min(screens_held(cart, one.dimension, one.mode, 1) for one in readers)
        named = (header[0] & SCREEN_COUNT_MASK) + 1
        if named > held:
            screens = (named, held)
            header[0] = (header[0] & ~SCREEN_COUNT_MASK & 0xFF) | (held - 1)
    kept, found = safe_stream(stream, cart, readers, layer)
    return SafeRegion(bytes(header) + kept, tuple(found), screens)


def level_readers(
    header: bytes, dimensions_bytes: Iterable[int] = (0,)
) -> list[Reader]:
    """The readers of a level whose Layer 1 header is ``header``, one per
    dimensions byte a level reading it has."""
    return [Reader.of(header, one) for one in dict.fromkeys(dimensions_bytes)] or [
        Reader.of(header)
    ]


@dataclass(frozen=True)
class SafeLevel:
    """A level's Layer 1 payload -- header and stream -- and its Layer 2
    stream, as a cartridge can run them, and what was taken out of each."""

    layer1: bytes
    layer2: bytes | None
    refused: tuple[Refusal, ...]
    screens: tuple[int, int] | None = None

    @property
    def problems(self) -> tuple[str, ...]:
        return SafeRegion(b"", self.refused, self.screens).problems


def safe_level(
    layer1: bytes, layer2: bytes | None, cart: Cartridge, dimension: int = 0
) -> SafeLevel:
    """``layer1`` -- five header bytes and the Layer 1 stream -- and
    ``layer2`` -- the same for Layer 2, ``None`` where the level's Layer 2
    is a background -- made safe for ``cart`` at dimensions byte
    ``dimension`` (:func:`safe_region`), both read by the level ``layer1``'s
    header describes."""
    readers = [Reader.of(layer1[:HEADER_SIZE], dimension)]
    one = safe_region(LAYER1, layer1, cart, readers)
    refused = list(one.refused)
    out2 = layer2
    if layer2 is not None:
        two = safe_region(LAYER2, layer2, cart, readers)
        out2 = two.payload
        refused += two.refused
    return SafeLevel(one.payload, out2, tuple(refused), one.screens)


def safe_container(
    container: Container,
    cart: Cartridge,
    dimensions_bytes: Iterable[int] = (0,),
) -> tuple[Container, tuple[str, ...]]:
    """``container`` as ``cart`` can run it read as one level -- its Layer 1
    region, its Layer 2 where that is a stream, its sprite list
    (:func:`safe_region`) -- by every level reading it, one per
    ``dimensions_bytes``; and what was taken out. What Import and Add a File
    keep of a file."""
    layer1 = container.payload(LAYER1)
    readers = level_readers(layer1[:HEADER_SIZE], dimensions_bytes)
    problems: list[str] = []
    out = container
    regions = [LAYER1, SPRITES]
    if not container.layer2_is_background:
        regions.insert(1, LAYER2)
    for region in regions:
        safe = safe_region(region, container.payload(region), cart, readers)
        if safe.payload != container.payload(region):
            out = out.replacing(region, safe.payload)
        problems += [one for one in safe.problems if one not in problems]
    return out, tuple(problems)


def lengthened(container: Container) -> bool:
    """Whether ``container``'s streams hold any of Lunar Magic's lengthened
    objects -- what a cartridge without the custom tiles cannot read."""
    shape = Geometry(MAX_SCREENS * SCREEN_COLUMNS, HORIZONTAL_ROWS, False)
    regions = [container.payload(LAYER1)]
    if not container.layer2_is_background:
        regions.append(container.payload(LAYER2))
    return any(
        obj.number in LENGTHENED
        for region in regions
        for obj in parse_objects(region[HEADER_SIZE:], shape)
    )
