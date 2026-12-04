"""The shape of a level in blocks, and where each block's tilemap entry lives.

Arithmetic every model module imports and no picture: which screen a block is
on, which Map16 tilemap offset holds it, how many screens a level of some
height has room for, and where Layer 2's half of the shared buffer starts.
:mod:`shiny_mushroom.level` draws with these; :mod:`shiny_mushroom.objects`,
:mod:`shiny_mushroom.sprites` and :mod:`shiny_mushroom.edit` place records with
them, and none of those wants a renderer to do it.

Nothing here parses the cartridge and nothing here needs a snapshot to have
been taken: :func:`level_shape` answers from plain values readable straight
off the cartridge, and :func:`geometry` is that for a level that *has* been
loaded.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from shiny_mushroom.level_snapshot import LevelSnapshot

# -- the console's units ----------------------------------------------------

#: The PPU's tile, in pixels. Four of them make a Map16 tile, which fills a
#: block.
TILE = 8
BLOCK = 16

#: One 8x8 tile at 4bpp: eight rows of two bitplanes, then eight more.
BYTES_PER_TILE = 32

#: Colours per background palette row, and rows before the sprite half.
COLORS_PER_ROW = 16

# -- the Map16 tilemap's geometry -------------------------------------------
#
# One entry per 16x16 block, addressed screen by screen. Both layouts store a
# screen as consecutive rows of 16 columns; what differs is how many rows a
# screen has and whether a second half-screen sits beside it.

SCREEN_COLUMNS = 16

#: A horizontal screen is 16 columns of 27 rows -- on the stock cartridge.
#: Under the ``level-dimensions`` feature a level picks its rows
#: (:mod:`smw_tools.level_dimensions`), and a :class:`Geometry` carries them;
#: these two are the stock figures every level not given a height keeps.
HORIZONTAL_ROWS = 27
HORIZONTAL_STRIDE = 0x1B0

#: The most rows a horizontal level can have: the whole tile buffer as one
#: column of blocks, which is the tallest of the feature's heights.
MAX_ROWS = 0x3800 // 16

#: A vertical screen is 32 columns of 16 rows, stored as two 16-column halves
#: one after the other -- which is the ``+$100`` the object loader adds for
#: "right half".
VERTICAL_COLUMNS = 32
VERTICAL_ROWS = 16
VERTICAL_STRIDE = 0x200
VERTICAL_RIGHT_HALF = 0x100

#: Entries in the Map16 tilemap: ``$7EC800``-``$7F0000`` of Map16 numbers, one
#: buffer for the whole level whatever its shape.
TILEMAP_ENTRIES = 0x3800

#: Screens Layer 1 gets **when Layer 2 is a level** -- when the level's Layer 2
#: is drawn by the same object routines into the same buffer. The cartridge's
#: per-screen pointer tables give Layer 1 the first sixteen horizontal screens
#: (or fourteen vertical ones) and Layer 2 the rest.
HORIZONTAL_LAYER2_SCREENS = 16
VERTICAL_LAYER2_SCREENS = 14

#: Screens Layer 1 gets when Layer 2 is a **background**, which is most levels.
#: The two halves of each pointer table are contiguous -- Layer 2's first
#: horizontal screen is ``$1B0*$10``, exactly where Layer 1's sixteenth ends --
#: so a level with no Layer 2 tilemap to collide with simply keeps going, and
#: the only bound left is the buffer. Real levels use it: level ``$001`` is
#: twenty screens long, and cutting it at sixteen both hides its last four
#: screens and shows them again as though they were behind its first four.
HORIZONTAL_SCREENS = TILEMAP_ENTRIES // HORIZONTAL_STRIDE
VERTICAL_SCREENS = TILEMAP_ENTRIES // VERTICAL_STRIDE

#: A Layer 2 background is two 16-column screens side by side, 27 rows tall --
#: exactly the width of the PPU's 64x64 tilemap, which is why it never needs a
#: scroll-time update. It repeats across and down whatever size the level is,
#: every thirty-two rows down as the hardware wraps the map
#: (:data:`BACKGROUND_PERIOD`). A *paged* background (``custom-tiles``) is
#: thirty-two rows, the tilemap's whole height; the stock one's five rows
#: past its twenty-seven are the blank tile on a cartridge that fills them
#: (:func:`smw_tools.features.fills_background_rows`) and tilemap the game
#: never writes on one that does not.
BACKGROUND_COLUMNS = 32
BACKGROUND_ROWS = 27
PAGED_BACKGROUND_ROWS = 32
BACKGROUND_PERIOD = PAGED_BACKGROUND_ROWS


def layer2_start(rows: int, vertical: bool) -> int:
    """Where Layer 2's half of the Map16 buffer starts, for a level of
    ``rows`` in the given layout: fourteen vertical screens, or sixteen
    horizontal ones of the level's own height.

    Layer 2's screens start at the sixteenth whatever the height -- the
    stock layout's ``$1B00`` is that at twenty-seven rows -- so a level given
    a height by the ``level-dimensions`` feature puts its Layer 2 objects
    sixteen of *its* strides in, and reading them at the stock offset finds
    the wrong screen. Only meaningful for a level whose Layer 2 is a *level*
    rather than a background, which has a buffer of its own.
    """
    if vertical:
        return VERTICAL_LAYER2_SCREENS * VERTICAL_STRIDE
    return HORIZONTAL_LAYER2_SCREENS * rows * SCREEN_COLUMNS


@dataclass(frozen=True)
class Geometry:
    """The shape of a level in blocks, and where each block's entry lives.

    Separated from the drawing because it is the part that is easy to get
    subtly wrong and cheap to test: an off-by-one screen stride still produces
    a picture, just one assembled out of the wrong parts of the level.
    """

    columns: int
    rows: int
    vertical: bool

    @property
    def screen(self) -> tuple[int, int]:
        """One screen's ``(columns, rows)`` in blocks.

        Not square, and not the same shape in the two layouts: a horizontal
        screen is the level's full 27-row height and 16 columns of it, a
        vertical one the full 32-column width and 16 rows of it. Both are 256
        tilemap entries, which is the ``$100`` the object loader adds for the
        far half.
        """
        if self.vertical:
            return VERTICAL_COLUMNS, VERTICAL_ROWS
        return SCREEN_COLUMNS, self.rows

    @property
    def stride(self) -> int:
        """Tilemap entries per screen: a horizontal screen's rows times its
        sixteen columns -- ``$1B0`` at the stock height -- and a vertical
        screen's fixed ``$200``."""
        if self.vertical:
            return VERTICAL_STRIDE
        return self.rows * SCREEN_COLUMNS

    @property
    def layer2_start(self) -> int:
        """Where a Layer 2 *level*'s tilemap starts in the buffer it shares
        with Layer 1 -- :func:`layer2_start` for this shape."""
        return layer2_start(self.rows, self.vertical)

    @property
    def screens(self) -> int:
        """How many screens long this level is.

        Counted from the level's own extent rather than from the sixteen (or
        fourteen) the tilemap buffer is divided into: what a screen number
        addresses here is a screen the level *has*, which is what the header's
        screen count says and what the canvas draws a cell for.
        """
        columns, rows = self.screen
        length, cell = (self.rows, rows) if self.vertical else (self.columns, columns)
        return max(1, -(-length // cell))

    def screen_of(self, column: int, row: int) -> int:
        """Which screen the block at ``(column, row)`` sits on.

        Screens advance along the level's long axis and only that one: across
        in a horizontal level, down in a vertical one. The other axis is one
        screen wide by definition, which is why only one coordinate is read.

        This is the same number an object record carries and a screen exit is
        indexed by, so a position read off the status bar can be matched
        against the object list without arithmetic.
        """
        if self.vertical:
            return row // VERTICAL_ROWS
        return column // SCREEN_COLUMNS

    def index(self, column: int, row: int) -> int:
        """The Map16 tilemap offset holding the block at ``(column, row)``."""
        if self.vertical:
            screen, within = divmod(row, VERTICAL_ROWS)
            half, column = divmod(column, SCREEN_COLUMNS)
            return (
                screen * VERTICAL_STRIDE
                + half * VERTICAL_RIGHT_HALF
                + within * SCREEN_COLUMNS
                + column
            )
        screen, column = divmod(column, SCREEN_COLUMNS)
        return screen * self.stride + row * SCREEN_COLUMNS + column

    def block_at(self, index: int) -> tuple[int, int] | None:
        """The block a Map16 tilemap offset holds, or ``None`` for one outside
        this level.

        The inverse of :meth:`index`, and needed because the loader reports what
        it wrote in tilemap offsets while everything above works in blocks. A
        level does not fill its buffer -- the tilemap is a fixed 16 or 14 screens
        whatever the header says -- so an offset past the end is a real answer,
        not an error.
        """
        if index < 0:
            return None
        if self.vertical:
            screen, within = divmod(index, VERTICAL_STRIDE)
            half, within = divmod(within, VERTICAL_RIGHT_HALF)
            row, column = divmod(within, SCREEN_COLUMNS)
            column += half * SCREEN_COLUMNS
            row += screen * VERTICAL_ROWS
        else:
            screen, within = divmod(index, self.stride)
            row, column = divmod(within, SCREEN_COLUMNS)
            column += screen * SCREEN_COLUMNS
        if column >= self.columns or row >= self.rows:
            return None
        return column, row


#: A stand-in for a real level's geometry, for asking a record what it *says*
#: rather than what it can be changed to.
#:
#: A readout never writes, so which axis a screen counts along cannot change a
#: word of it -- and demanding the real shape for it would push the level's
#: geometry into every status line and test that only wants to read a record.
#: The widest a horizontal level gets, so nothing a caller reads is bounded
#: tighter than the format allows.
ANY_SHAPE = Geometry(columns=SCREEN_COLUMNS * 32, rows=MAX_ROWS, vertical=False)


def horizontal_screens(rows: int, layer2_background: bool) -> int:
    """How many screens a horizontal level of ``rows`` has room for: as
    many as the tile buffer holds at that stride, thirty-two at most -- or
    sixteen where Layer 2 is drawn out of objects, since its screens start
    at the sixteenth whatever the height. The stock height fits thirty-three
    strides in the buffer, which is why the stock limit is that rather than
    thirty-two."""
    fits = TILEMAP_ENTRIES // (rows * SCREEN_COLUMNS)
    return fits if layer2_background else min(fits, HORIZONTAL_LAYER2_SCREENS)


def level_shape(
    screen_count: int,
    vertical: bool,
    layer2_background: bool,
    rows: int = HORIZONTAL_ROWS,
) -> Geometry:
    """How big a level of this description is, in blocks.

    The screen count is clamped rather than trusted, and what it is clamped to
    depends on what the level's Layer 2 is. A Layer 2 *level* shares the tilemap
    with Layer 1 and takes everything above screen ``$10`` (``$0E`` down), so
    Layer 1 stops there. A Layer 2 *background* lives in its own buffer and
    leaves the whole tilemap to Layer 1, which then only runs out at the end of
    it -- and levels do run past sixteen screens.

    ``rows`` is a horizontal level's height in blocks -- the stock
    twenty-seven, or the height the ``level-dimensions`` feature gives it
    (:mod:`smw_tools.level_dimensions`) -- and the buffer is the budget: a
    taller level has room for fewer screens. A vertical level ignores it.

    Plain values rather than a snapshot, because a level can be described
    without one having been loaded: all of them are readable straight off the
    cartridge, which is what lets every level in a ROM be measured at once.
    :func:`geometry` is this for a level that *has* been loaded.
    """
    if vertical:
        limit = VERTICAL_SCREENS if layer2_background else VERTICAL_LAYER2_SCREENS
        screens = min(max(screen_count, 1), limit)
        return Geometry(VERTICAL_COLUMNS, screens * VERTICAL_ROWS, True)
    rows = max(1, rows)
    limit = max(1, horizontal_screens(rows, layer2_background))
    screens = min(max(screen_count, 1), limit)
    return Geometry(screens * SCREEN_COLUMNS, rows, False)


def geometry(snapshot: LevelSnapshot) -> Geometry:
    """How big ``snapshot``'s Layer 1 is, in blocks.

    The loaded level's answer, and the one to prefer wherever there is a
    snapshot: ``vertical`` comes from the flags byte the game's own header
    parser wrote, rather than from the table that parser indexed, and the
    rows from the height the cartridge worked out for the level, which
    already knows whether the level's mode takes one.
    """
    return level_shape(
        snapshot.screen_count,
        snapshot.vertical,
        snapshot.layer2_background,
        rows=snapshot.rows,
    )


def layer2_shape(snapshot: LevelSnapshot) -> Geometry:
    """How big ``snapshot``'s Layer 2 is, in blocks: the level's own shape
    for a Layer 2 *level*, which shares it with Layer 1, and the one
    background repeat for a background -- 32x32, the tilemap's, where the
    pattern fills it or the cartridge draws a stock one's last five rows
    blank, and the stock pattern's 32x27 where those rows are VRAM nobody
    writes (:attr:`~shiny_mushroom.level_snapshot.LevelSnapshot.background_shown_rows`)
    -- which repeats over the level however big that is. Indexed through
    :func:`layer2_index`, so its every block is read once.
    """
    if snapshot.layer2_background:
        return Geometry(BACKGROUND_COLUMNS, snapshot.background_shown_rows, False)
    return geometry(snapshot)


def layer2_index(
    snapshot: LevelSnapshot, shape: Geometry, column: int, row: int
) -> int | None:
    """Which Layer 2 tilemap entry sits behind the block at ``(column, row)``,
    or ``None`` for a row of the tilemap a stock background has not got.

    The two kinds of Layer 2 are addressed differently and neither is the
    caller's problem. A **background** is a 32-column pattern that repeats
    across the level and every thirty-two rows down it, stored as two
    16-column halves of its own rows (:func:`background_entry`). A Layer 2
    **level** is the level's own shape, drawn by the same object routines
    into the same buffer as Layer 1, so it is indexed exactly as Layer 1 is.
    :meth:`~shiny_mushroom.level_snapshot.LevelSnapshot.layer2_tile` answers
    ``None`` with what the cartridge draws there.
    """
    if not snapshot.layer2_background:
        return shape.index(column, row)
    return background_entry(column, row, snapshot.background_rows)


def layer2_block_at(shape: Geometry, index: int) -> tuple[int, int] | None:
    """The block a Layer 2 **level**'s tilemap offset names, or ``None`` for
    one outside the level.

    :meth:`Geometry.block_at` shifted by :attr:`Geometry.layer2_start`, which
    is the whole of what makes Layer 2's half of the Map16 buffer readable in
    the level's own coordinates -- the loader reports what a Layer 2 object
    drew in offsets into the one buffer, and those land above that start rather
    than below it. Meaningless for a level whose Layer 2 is a background, which
    has a buffer of its own; :func:`background_at` is that one's inverse.
    """
    return shape.block_at(index - shape.layer2_start)


def background_rows_of(entries: int) -> int:
    """How many rows each half of a background of ``entries`` tilemap
    entries has: :data:`PAGED_BACKGROUND_ROWS` for a paged background's
    whole buffers, :data:`BACKGROUND_ROWS` for anything shorter."""
    paged = BACKGROUND_COLUMNS * PAGED_BACKGROUND_ROWS
    return PAGED_BACKGROUND_ROWS if entries >= paged else BACKGROUND_ROWS


def background_index(column: int, row: int, rows: int = BACKGROUND_ROWS) -> int:
    """Which background pattern entry is at ``(column, row)`` of the pattern.

    The pattern's own addressing: a 32-column repeat of ``rows`` rows -- the
    stock twenty-seven, or a paged background's thirty-two -- stored as two
    16-column halves ``rows * 16`` entries apart. A block of the level is
    :func:`background_entry`'s, since the level repeats the tilemap's
    thirty-two rows and not the pattern's.
    """
    half, within = divmod(column % BACKGROUND_COLUMNS, SCREEN_COLUMNS)
    return half * rows * SCREEN_COLUMNS + (row % rows) * SCREEN_COLUMNS + within


def background_entry(column: int, row: int, rows: int = BACKGROUND_ROWS) -> int | None:
    """The pattern entry the background draws at level block ``(column,
    row)``: the tilemap's row, every :data:`BACKGROUND_PERIOD` rows down, in
    a pattern of ``rows`` -- ``None`` past them, the five rows a stock
    background has not got, which the cartridge draws itself or leaves."""
    row %= BACKGROUND_PERIOD
    if row >= rows:
        return None
    return background_index(column, row, rows)


def background_at(index: int, rows: int = BACKGROUND_ROWS) -> tuple[int, int]:
    """Which pattern cell ``index`` names, as ``(column, row)`` of the
    32-column repeat of ``rows`` rows -- :func:`background_index`'s inverse,
    for whatever needs the entry's geometry back: a copy's relative shape, a
    repeat's first block.
    """
    half, within = divmod(index, rows * SCREEN_COLUMNS)
    row, column = divmod(within, SCREEN_COLUMNS)
    return half * SCREEN_COLUMNS + column, row


def background_blocks(
    shape: Geometry, index: int, rows: int = BACKGROUND_ROWS
) -> list[tuple[int, int]]:
    """Every block one Layer 2 *background* entry is drawn at.

    A background is a single 32-column pattern of ``rows`` rows repeated
    across the whole level and every :data:`BACKGROUND_PERIOD` rows down it,
    so one changed entry is one block per repeat rather than one block --
    which is the difference between repainting a level correctly and leaving
    the old tile everywhere but the first screen. The same fan-out puts the
    selection's ants on every repeat of a selected entry, for the same
    reason: every one of those blocks is what an edit to it will repaint.
    """
    column, row = background_at(index, rows)
    return [
        (c, r)
        for r in range(row, shape.rows, BACKGROUND_PERIOD)
        for c in range(column % BACKGROUND_COLUMNS, shape.columns, BACKGROUND_COLUMNS)
    ]


#: How far above the player's feet :data:`PLAYER_Y` sits, in pixels.
#:
#: **It is not his top-left corner and it is not where he stands**, which is the
#: trap: it is a fixed point 32 pixels above the soles of his shoes, and the
#: game keeps it there whatever his powerup is and whether or not he is
#: crouching -- a big Mario and a small one standing on the same floor hold the
#: same value. ``!RAM_SMW_Player_YPosLo`` in the memory map says so, and a load
#: of level ``$004`` measures it: ``$0096`` reads ``352`` the instant the loader
#: finishes and still reads ``352`` two seconds later, with the floor he is
#: standing on at ``384``.
#:
#: So it is a coordinate that has to be converted at both edges. Anything about
#: where the player *stands* -- a block someone clicked, a floor -- is 32 pixels
#: below one of these, and the entrance tables
#: :func:`~shiny_mushroom.rom_patches.entrance_patch` writes
#: hold this value rather than that one, because the loader copies them straight
#: into ``$0096``.
#:
#: Riding Yoshi moves the point another 16 pixels up, which does not arise here:
#: nothing the editor reads or writes happens with a Yoshi under him.
PLAYER_FEET_OFFSET = 32


@dataclass(frozen=True)
class PlayerPosition:
    """Where the player is, in level pixels and in the game's own terms.

    The pair ``$7E0094``/``$7E0096`` holds, which is **not** the floor he stands
    on: ``y`` is :data:`PLAYER_FEET_OFFSET` above his feet. This class exists
    because that distinction is invisible in a ``tuple[int, int]`` and wrong in
    a way nothing catches -- a floor passed where a position was meant draws the
    marker two blocks into the air, and written to the cartridge it starts a
    test run two blocks inside the ground.

    So the two spellings are named. :meth:`standing_on` is the only way in from
    a floor, :attr:`feet` the only way back out, and everything in between --
    the snapshot's spawn, the R key's override,
    :func:`~shiny_mushroom.rom_patches.entrance_patch`,
    :func:`~shiny_mushroom.sprite_plane.player_plane` --
    passes one of these around and cannot mean the other by accident.
    """

    x: int
    y: int

    @classmethod
    def standing_on(cls, x: int, floor: int) -> PlayerPosition:
        """Where a player whose feet are at ``floor`` is positioned."""
        return cls(x, floor - PLAYER_FEET_OFFSET)

    @property
    def feet(self) -> int:
        """The floor line he stands on."""
        return self.y + PLAYER_FEET_OFFSET
