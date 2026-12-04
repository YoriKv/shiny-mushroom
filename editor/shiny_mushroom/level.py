"""Drawing a loaded level, with no Qt in it.

The input is a :class:`~shiny_mushroom.level_snapshot.LevelSnapshot` and the output is a
plain RGB :class:`~shiny_mushroom.raster.Raster`; making that into a ``QImage``
is :mod:`shiny_mushroom.ui.render`'s job. Keeping the two apart is what lets
this be tested by handing it bytes and reading pixels back, with no display, no
application and no emulator behind it.

**Nothing here parses the cartridge.** Every decision a renderer would normally
have to reimplement -- which of the six Map16 definition tables a tile comes
from, which graphics file landed in which VRAM slot, what the tileset did to the
palette -- was already made by the game's own loader before the snapshot was
taken. What is left is mechanical: look a Map16 number up in the definitions the
loader resolved, read its four 8x8 tiles out of the VRAM it filled, and colour
them from the CGRAM it wrote.

The one decision the loader did not make is the pipe tiles', because the game
does not make it at load time either: it re-points them per column as it
buffers the level into VRAM, so a pipe's colour is a function of where it
stands and no single capture of the pointer table is an answer for the level.
:func:`pipe_table` is that choice, made again here out of the four tables the
snapshot carries.

Three layers are drawn here. :func:`render_level` is Layer 1 alone and is the
whole of what an editor needs most of the time; :func:`render_layers` puts the
background behind it and Layer 3 behind or in front of it. Layer 2 is the same
Map16 pipeline over different inputs -- a Layer 2 *level* sits further up this
same tilemap buffer, a *background* has its own two-screen buffer and its own
definition table in the cartridge -- and Layer 3 is not Map16 at all: it is a
2bpp PPU tilemap with a renderer of its own, :mod:`shiny_mushroom.layer3_render`,
which this composites in. Where a block *is* -- its screen, its tilemap offset,
the level's shape -- is :mod:`shiny_mushroom.level_geometry`'s arithmetic.

What none of it draws:

- **No sprites.** They are not in the tilemap at all; they are an object stream
  and per-sprite display code.
- **No colour maths.** A handful of level modes composite their layers with
  something other than a plain add, and are drawn here as though they did not.
- **The initial state.** Tiles the game rewrites during play -- a hit ``?``
  block becoming a used one -- are changes to a level being played, not to the
  level.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import TYPE_CHECKING

from shiny_mushroom.addresses import MAP16_DEF_SIZE, PIPE_TABLES, PIPE_TILES
from shiny_mushroom.layer3_render import (
    LAYER3_ROWS,
    LAYER3_STATUS_BAR_ROWS,
    layer3_column,
    layer3_origin,
    paint_layer3,
    render_layer3,
)
from shiny_mushroom.level_geometry import (
    BLOCK,
    BYTES_PER_TILE,
    COLORS_PER_ROW,
    SCREEN_COLUMNS,
    TILE,
    Geometry,
    background_blocks,
    geometry,
    layer2_block_at,
    layer2_index,
)
from shiny_mushroom.level_snapshot import BACKGROUND_TAIL
from shiny_mushroom.palettes import snes_color
from shiny_mushroom.raster import Raster, flip_tile, palette
from shiny_mushroom.tilemap_word import (
    CHAR_MASK,
    PALETTE_MASK,
    PALETTE_SHIFT,
    X_FLIP_MASK,
    Y_FLIP_MASK,
)
from smw_tools.custom_tiles import BACKGROUND_PAGE
from smw_tools.graphics import TileFormat, decode_tiles

if TYPE_CHECKING:
    # Annotations only, and deliberately: this module turns a snapshot into
    # pixels and never makes one. `shiny_mushroom.overworld_snapshot` reaches
    # `shiny_mushroom.overworld`, which reaches this module, so naming the
    # overworld's type at runtime would be the circle.
    from shiny_mushroom.level_snapshot import LevelSnapshot
    from shiny_mushroom.overworld_snapshot import OverworldSnapshot


def pipe_table(column: int) -> int:
    """Which of the four pipe tables a Layer 1 block at ``column`` is drawn from.

    The cartridge's own arithmetic -- ``LSR #3 : AND #$0006`` over the number
    of the column being buffered -- which is one table per screen, cycling
    every four screens: the level's own "variable" colour, green, yellow,
    purple. So the same pipe object is a different colour in the fifth screen
    of a level than in the fourth, and that is the game rather than the
    editor.
    """
    return (column // SCREEN_COLUMNS) % PIPE_TABLES


def pipe_tables(snapshot: LevelSnapshot) -> tuple[bytes, ...]:
    """The four pipe tables to draw ``snapshot``'s Layer 1 with, if any.

    Empty for a vertical level, where the cartridge never swaps them: the code
    that does is on the horizontal arm of
    ``SMW_CalculateRowOrColumnOfTilemapToUpdate`` and the vertical arm jumps
    past it, so a vertical level's pipes are whatever
    ``InitializeMap16Pointers`` left -- which is what the capture holds.
    """
    return () if snapshot.vertical else snapshot.pipe_definitions


#: Map16 number -> the Map16 tile it is a picture of once something reveals it,
#: for the Map16 tiles the cartridge draws nothing at all for until then.
#:
#: Both halves of every pair are read out of one table, ``Tiles`` in
#: ``SMW_StandardObjXX_Generic1RepeatedTileObject``, which is the low byte of
#: the tile objects ``$01``-``$0E`` place -- page ``$00`` for objects ``$01``
#: to ``$07`` and page ``$01`` for the rest. So each invisible block is paired
#: with the Map16 tile another object in the same table places to hold the same
#: thing: the invisible coin block with the coin question block, the invisible
#: jumping note block with the jumping note block, and the coins a P-switch
#: turns on with plain coins.
#:
#: **Not every invisible block has one.** Extended objects ``$11``, ``$12``,
#: ``$16`` and ``$19``-``$1C`` place blocks that are equally blank -- ``$022``,
#: ``$024``, ``$029`` and ``$06F``-``$072`` -- and what they turn into has to
#: be read out of the block interaction code rather than guessed from a name,
#: which is the same bargain :data:`shiny_mushroom.sprites.REVEALS` makes.
GHOST_TILES = {
    0x021: 0x124,  # invisible coin block -> coin question block (object $0A)
    0x023: 0x113,  # invisible note block -> jumping note block  (object $08)
    0x02A: 0x02B,  # invisible P-switch coin -> coin            (object $05)
}


#: What :class:`Blocks` caches a drawn Map16 tile under. A Map16 number on its
#: own for every Map16 tile whose picture the number settles, and the number beside the
#: pipe table its column chose for the eight it does not -- see
#: :func:`pipe_table`.
type _Key = int | tuple[int, int]


#: What :meth:`Blocks.cover` answers: a block that hides nothing of what is
#: behind it, one that hides all of it, and one that does neither.
BLANK, SOLID, PARTLY = 0, 1, 2


def _stipple(row: int) -> tuple[int, ...]:
    """Which pixels of a block's row ``row`` a ghost leaves out.

    Every other one, on a checkerboard measured in the *picture's* coordinates
    rather than the block's -- which costs nothing to arrange, because a block
    stands at a multiple of sixteen and sixteen is even, so the two parities are
    the same. That is what keeps two ghosted blocks side by side one pattern
    instead of two.
    """
    return tuple(x for x in range(BLOCK) if (x + row) & 1)


class Blocks:
    """The two caches a level is drawn out of, for one snapshot.

    A level is tens of thousands of blocks drawn from at most 512 distinct
    Map16 tiles, and each of those from at most a few hundred distinct 8x8
    tiles, so decoding per occurrence would do the same work thousands of times
    over. With the caches the per-pixel work happens once per *distinct* tile
    and the rest is concatenation.

    Only ``definition``, ``vram``, ``cgram`` and ``back_area_color`` are read
    of the snapshot -- which is why an
    :class:`~shiny_mushroom.overworld_snapshot.OverworldSnapshot` draws through the
    same cache, with ``layer2`` necessarily ``False``: the overworld's Layer 2
    is not Map16 and has no definition table to point this at.

    ``ghosts`` draws the Map16 tiles in :data:`GHOST_TILES` -- which the
    cartridge draws nothing for -- as the Map16 tile each becomes, at half
    strength. Pass it exactly where ``pipes`` is passed and for the same reason:
    both are decisions about a **level's Layer 1**, and a Map16 sheet or a Layer 2
    definition table is a different set of numbers meaning different things.
    :func:`layer1_blocks` is that pairing, made once.
    """

    def __init__(
        self,
        snapshot: LevelSnapshot | OverworldSnapshot,
        layer2: bool = False,
        pipes: Sequence[bytes] = (),
        ghosts: bool = False,
    ) -> None:
        self._snapshot = snapshot
        # Which set of definitions a Map16 number means. A Layer 2 background is
        # the one case where they are not the ones the loader resolved, because
        # it has a table of its own -- see LevelSnapshot.layer2_definition.
        self._definition = snapshot.layer2_definition if layer2 else snapshot.definition
        # The rows a stock background has not got, on a cartridge that leaves
        # them as VRAM nobody writes: drawn as nothing, whatever the zero
        # definition's tile would show.
        self._nothing = (
            BACKGROUND_TAIL
            if layer2 and not getattr(snapshot, "background_tail_filled", False)
            else None
        )
        # The pipe tiles' four, for a caller that has a column to choose with:
        # `pipe_tables`, and empty everywhere the choice is not this drawing's
        # to make -- the overworld, a Map16 sheet, a vertical level.
        self._pipes = pipes
        # Empty for the same reason, so that one lookup answers "is this Map16
        # tile ghosted here" wherever a number is turned into pixels.
        self._ghosts = GHOST_TILES if ghosts else {}
        self._colors = palette(snapshot.cgram)
        self._backdrop = snes_color(snapshot.back_area_color)
        self._tiles: dict[int, tuple[bytes, ...]] = {}
        self._blocks: dict[_Key, tuple[bytes, ...]] = {}
        self._tile_holes: dict[int, tuple[bytes, ...]] = {}
        self._holes: dict[_Key, tuple[tuple[tuple[int, int], ...], ...]] = {}
        # What a Map16 tile covers -- see :meth:`cover`. Kept beside the pixels
        # because it is asked once per *occurrence* where those are asked once
        # per distinct Map16 tile: a level is five sixths sky, and answering "is
        # there anything here at all" by walking sixteen rows of runs every
        # time was a third of what compositing cost.
        self._cover: dict[_Key, int] = {}

    def tile_rows(self, word: int) -> tuple[bytes, ...]:
        rows = self._tiles.get(word)
        if rows is None:
            rows = self._tiles[word] = _tile_rows(
                word, self._snapshot.vram, self._colors, self._backdrop
            )
        return rows

    def tile_holes(self, word: int) -> tuple[bytes, ...]:
        rows = self._tile_holes.get(word)
        if rows is None:
            rows = self._tile_holes[word] = _tile_holes(word, self._snapshot.vram)
        return rows

    def _key(self, number: int, column: int | None) -> _Key:
        """What this Map16 tile is cached under: its number, or its number and
        the pipe table its column chose -- the one Map16 tile whose picture is
        not a function of the number alone. See :func:`pipe_table`.
        """
        if column is None or not self._pipes or number not in PIPE_TILES:
            return number
        return number, pipe_table(column)

    def _quarters(self, key: _Key, of):  # noqa: ANN001, ANN202
        """One Map16 tile's four tiles, in the order they are drawn.

        Upper-left, lower-**left**, upper-right, lower-right -- the order the
        definition is stored in, which is not the order it is drawn in, and the
        single most productive way to get a level's picture subtly wrong.

        A ghosted Map16 tile reads the definition of the one it *becomes*, and
        is still cached under its own number: what is drawn changes, what the
        tilemap holds does not.
        """
        if isinstance(key, tuple):
            number, table = key
            start = (number - PIPE_TILES.start) * MAP16_DEF_SIZE
            definition = self._pipes[table][start : start + MAP16_DEF_SIZE]
        else:
            definition = self._definition(self._ghosts.get(key, key))
        return (
            of(definition[n] | (definition[n + 1] << 8))
            for n in range(0, len(definition), 2)
        )

    def words(self, number: int, column: int | None = None) -> tuple[int, ...]:
        """One Map16 tile's four tilemap words in storage order -- upper-left,
        lower-left, upper-right, lower-right -- as the level draws them: the
        pipe table the column chose for a pipe tile, and never the ghost,
        since what a Map16 tile *is* does not change with how it is shown.

        For a reader that wants the tiles a Map16 tile stands on rather than
        its pixels: the level tiles tab, which follows each word back through
        VRAM to the file it came out of (:mod:`shiny_mushroom.level_tiles`).
        """
        key = self._key(number, column)
        if isinstance(key, tuple):
            return tuple(self._quarters(key, lambda word: word))
        definition = self._definition(number)
        return tuple(
            definition[n] | (definition[n + 1] << 8)
            for n in range(0, len(definition), 2)
        )

    def rows(self, number: int, column: int | None = None) -> tuple[bytes, ...]:
        """One Map16 tile as sixteen rows of RGB, cached by Map16 number.

        ``column`` is where in the level the block stands, and is only ever
        read of a pipe tile -- pass it wherever Layer 1 is being drawn.
        """
        key = self._key(number, column)
        rows = self._blocks.get(key)
        if rows is None:
            upper_left, lower_left, upper_right, lower_right = self._quarters(
                key, self.tile_rows
            )
            drawn = [upper_left[y] + upper_right[y] for y in range(TILE)] + [
                lower_left[y] + lower_right[y] for y in range(TILE)
            ]
            if key in self._ghosts:
                drawn = [self._half(line, y) for y, line in enumerate(drawn)]
            rows = self._blocks[key] = tuple(drawn)
        return rows

    def _half(self, line: bytes, row: int) -> bytes:
        """One row of a ghosted Map16 tile: every other pixel of it replaced by the
        backdrop, which is what :meth:`rows` fills transparency with.

        Left out rather than blended, exactly as a hidden sprite's pixels are:
        a blend of the picture would compound wherever the picture is drawn
        twice, and a written pixel cannot. Zoomed out the checkerboard averages
        to the half strength it stands for; at 1:1 it reads as a ghost.
        """
        pixels = bytearray(line)
        for x in _stipple(row):
            pixels[x * 3 : x * 3 + 3] = self._backdrop
        return bytes(pixels)

    def holes(
        self, number: int, column: int | None = None
    ) -> tuple[tuple[tuple[int, int], ...], ...]:
        """Where a Map16 tile lets what is behind it through: per pixel row, the
        ``(start, stop)`` runs of transparent pixels.

        Sixteen empty tuples for a solid Map16 tile -- which is the cheap answer the
        compositing loop tests for first -- and one full-width run per row for a
        Map16 tile that draws nothing at all.

        A ghosted Map16 tile lets through everywhere its half strength leaves out, so
        what is behind it shows between its pixels rather than the backdrop
        :meth:`rows` had to put there -- the same answer for the same reason as
        for the pixels its own tiles never drew.
        """
        key = self._key(number, column)
        holes = self._holes.get(key)
        if holes is None:
            upper_left, lower_left, upper_right, lower_right = self._quarters(
                key, self.tile_holes
            )
            flags = [upper_left[y] + upper_right[y] for y in range(TILE)] + [
                lower_left[y] + lower_right[y] for y in range(TILE)
            ]
            if key in self._ghosts:
                flags = [self._gaps(line, y) for y, line in enumerate(flags)]
            holes = self._holes[key] = tuple(_runs(line) for line in flags)
        return holes

    @staticmethod
    def _gaps(flags: bytes, row: int) -> bytes:
        """One row of a ghosted Map16 tile's transparency mask: what its tiles never
        drew, plus what :meth:`_half` leaves out."""
        mask = bytearray(flags)
        for x in _stipple(row):
            mask[x] = 1
        return bytes(mask)

    def cover(self, number: int, column: int | None = None) -> int:
        """How much of what is behind a Map16 tile it hides: :data:`BLANK`,
        :data:`SOLID`, or :data:`PARTLY` for everything in between.

        The question every compositing loop asks first, and cached per Map16 tile
        because the two cheap answers are what make the loop cheap: a blank
        block is skipped entirely and what is behind it shows, and a solid one
        is sixteen slice assignments with nothing to reason about. Measured on
        level ``$105``, that is 7,172 blocks of 8,640 skipped and 1,225 copied
        whole, leaving 243 to be drawn around their holes.
        """
        if number == self._nothing:
            return BLANK
        key = self._key(number, column)
        answer = self._cover.get(key)
        if answer is None:
            holes = self.holes(number, column)
            if not any(holes):
                answer = SOLID
            elif all(run == ((0, BLOCK),) for run in holes):
                answer = BLANK
            else:
                answer = PARTLY
            self._cover[key] = answer
        return answer

    def blank(self, number: int, column: int | None = None) -> bool:
        """Whether a block is transparent everywhere, so there is nothing to
        draw of it over what is already there."""
        return self.cover(number, column) == BLANK


def layer1_blocks(snapshot: LevelSnapshot) -> Blocks:
    """The cache a level's **Layer 1** is drawn out of: the pipe tables its
    columns choose from and the ghosts drawn in -- the two decisions that are
    Layer 1's alone, made together so no drawing of it can take one without
    the other."""
    return Blocks(snapshot, pipes=pipe_tables(snapshot), ghosts=True)


def over_holes(
    rows: list[bytearray],
    drawn: Sequence[bytes],
    holes: Sequence[Sequence[tuple[int, int]]],
) -> None:
    """Lay ``drawn`` over ``rows`` everywhere the block is opaque.

    ``holes`` is :meth:`Blocks.holes`' answer for the block being drawn, so a
    row with no runs is copied whole -- the cheap case -- and every other row
    is copied around its transparent runs, leaving what is already there
    showing through. The world map composites the same way over its own
    Layer 2, which is why the loop lives here rather than in either picture.
    """
    for y, runs in enumerate(holes):
        if not runs:
            rows[y][:] = drawn[y]
            continue
        cursor = 0
        for first, last in runs:
            rows[y][cursor * 3 : first * 3] = drawn[y][cursor * 3 : first * 3]
            cursor = last
        rows[y][cursor * 3 :] = drawn[y][cursor * 3 :]


def render_level(snapshot: LevelSnapshot) -> Raster:
    """Draw ``snapshot``'s Layer 1 whole, at one device pixel per SNES pixel.

    Built a row of blocks at a time out of :class:`Blocks`, joined by
    :meth:`Raster.from_grid`.
    """
    shape = geometry(snapshot)
    blocks = layer1_blocks(snapshot)
    cells = [
        blocks.rows(snapshot.tile(shape.index(column, row)), column)
        for row in range(shape.rows)
        for column in range(shape.columns)
    ]
    return Raster.from_grid(cells, shape.columns, BLOCK)


def background_page(snapshot: LevelSnapshot) -> int:
    """Which Map16 page a *stock* background reads from, 0 or 1.

    A property of where the stream sits in ROM, not of anything in it: the
    loader fills the whole high-byte buffer with one value before it
    decompresses, so any entry answers for all of them. Zero for a snapshot
    with no background, which offers page zero's tiles and is not wrong.
    """
    return snapshot.layer2_high[0] & 1 if snapshot.layer2_high else 0


def background_tiles(snapshot: LevelSnapshot) -> range:
    """The Map16 numbers a stock background edit can place: its own Map16
    page's 256.

    The Map16 page and not all 512, because the stored stream carries low bytes
    alone -- an entry from the other Map16 page could be shown but never saved, and
    an offer that cannot be kept is not an offer. A paged background, whose
    every tile names its page, is offered :func:`background_offer_pages`.
    """
    first = background_page(snapshot) * 0x100
    return range(first, first + 0x100)


def background_offer_pages(snapshot: LevelSnapshot, paged: bool) -> tuple[int, ...]:
    """The background pages, ``$80``-``$FF``, a background edit can paint
    from: for a ``paged`` background the stock table's two and every
    background page the cartridge holds (:attr:`LevelSnapshot.custom_pages`
    past ``$81``), and for a stock one its own page alone."""
    if not paged:
        return (BACKGROUND_PAGE + background_page(snapshot),)
    held = sorted(page for page in snapshot.custom_pages if page >= BACKGROUND_PAGE + 2)
    return (BACKGROUND_PAGE, BACKGROUND_PAGE + 1, *held)


def background_page_tiles(page: int) -> range:
    """Background page ``page``'s 256 tiles, numbered as the tilemap holds
    them -- the page less ``$80`` in the high byte."""
    first = (page - BACKGROUND_PAGE) * 0x100
    return range(first, first + 0x100)


def background_thumbnails(
    snapshot: LevelSnapshot, page: int | None = None
) -> list[Raster]:
    """Each tile of background ``page`` -- the stock background's own page
    by default, :func:`background_tiles` -- as one block of RGB.

    What the palette's library is built from. Colour 0 comes back as the back
    area colour, exactly as the layer is composited over it, so a thumbnail is
    the tile as this level would show it.
    """
    blocks = Blocks(snapshot, layer2=True)
    tiles = background_tiles(snapshot) if page is None else background_page_tiles(page)
    return [Raster(BLOCK, BLOCK, b"".join(blocks.rows(number))) for number in tiles]


def render_layers(
    snapshot: LevelSnapshot,
    layer2: bool = True,
    layer3: bool = False,
    layer1: bool = True,
) -> Raster:
    """The level with the layers behind and in front of it, composited.

    With only Layer 1 on this is :func:`render_level` -- byte for byte, and
    there is a test holding it to that -- because Layer 1's transparent pixels
    show the back area colour either way. Each layer switched on replaces some
    of that backdrop with something; Layer 1 switched off leaves the layers
    behind it in plain sight, which is what the toggle is *for* -- seeing the
    background under the level standing in front of it.

    **The console's arrangement is not the drawing order**, and it is worth
    knowing why the obvious drawing is nonetheless right. For an ordinary level
    mode Layer 1 is on the main screen, Layer 2 is alone on the *subscreen*, and
    Layer 2 only reaches the picture through colour math adding the subscreen to
    the backdrop. That collapses to "Layer 2 behind Layer 1" because the
    subscreen's own backdrop is black, so the addition is a no-op wherever Layer
    2 is transparent and the PPU substitutes the fixed colour there -- which is
    the back area colour this fills with.

    Where it does *not* collapse is the handful of modes whose colour math is
    not a plain add: the dark-BG modes halve Layer 2, and one mode subtracts.
    Those are drawn here at full strength, so their backgrounds come out
    brighter than the console shows them. Stated rather than corrected, because
    an editor is a picture of the level's contents and not of the PPU.

    **Layer 3 goes behind Layer 2, not merely behind Layer 1.** BG3 with its
    priority bit clear is the bottom-most layer the console draws, so a level
    that has both -- a Layer 2 object level under a tileset's own Layer 3
    image, which is what Donut Plains 2 is -- shows its Layer 2 platform *over*
    the cave behind it. Drawn the other way round the platform came back buried
    under the background, tinted by it, and looked like a rendering fault
    rather than like a platform.
    """
    if layer1 and not layer2 and not layer3:
        # Nothing behind Layer 1, so nothing to keep its transparency for.
        # Short-circuited rather than allowed to fall through: with nothing
        # under them the level's transparent pixels are the backdrop, which
        # makes the whole picture one pass of joined rows -- against filling it
        # with the backdrop first and then laying every block that is not sky
        # around its own holes. Measured on level $105, 11 ms against 19.
        return render_level(snapshot)

    shape = geometry(snapshot)
    width, height = shape.columns * BLOCK, shape.rows * BLOCK
    stride = width * 3
    picture = bytearray(snes_color(snapshot.back_area_color) * (width * height))

    # Layer 3 goes behind everything or in front of everything, and the header
    # says which: the priority bit is what a tide's water surface needs to be
    # seen through, and a castle's windows need the opposite.
    if layer3 and not snapshot.layer3_in_front:
        paint_layer3(snapshot, picture, width, height)

    if layer2:
        _paint_layer2(snapshot, shape, picture, stride)

    if layer1:
        _paint_layer1(snapshot, shape, picture, stride)

    if layer3 and snapshot.layer3_in_front:
        paint_layer3(snapshot, picture, width, height)
    return Raster(width, height, bytes(picture))


def _paint_layer1(
    snapshot: LevelSnapshot, shape: Geometry, picture: bytearray, stride: int
) -> None:
    """Lay Layer 1 over whatever is in ``picture``, keeping its transparency.

    Block by block through :func:`_lay_blocks`, and the column goes with each
    one because Layer 1 is where a pipe's colour is decided by where it stands
    -- see :func:`pipe_table`.
    """
    _lay_blocks(
        layer1_blocks(snapshot),
        picture,
        stride,
        (
            (column, row, snapshot.tile(shape.index(column, row)), column)
            for row in range(shape.rows)
            for column in range(shape.columns)
        ),
    )


def _paint_layer2(
    snapshot: LevelSnapshot, shape: Geometry, picture: bytearray, stride: int
) -> None:
    """Lay Layer 2 over whatever is in ``picture``, keeping its transparency.

    The same loop as Layer 1's, over the other tilemap and the other set of
    definitions -- and with no column, because none of the decisions a column
    settles are Layer 2's to make.
    """
    blocks = Blocks(snapshot, layer2=True)
    _lay_blocks(
        blocks,
        picture,
        stride,
        (
            (
                column,
                row,
                snapshot.layer2_tile(layer2_index(snapshot, shape, column, row)),
                None,
            )
            for row in range(shape.rows)
            for column in range(shape.columns)
        ),
    )


def _lay_blocks(
    blocks: Blocks,
    picture: bytearray,
    stride: int,
    cells: Iterable[tuple[int, int, int, int | None]],
    /,
) -> None:
    """Lay each of ``cells`` -- ``(column, row, Map16 number, pipe column)`` --
    over what is already in ``picture``, keeping its transparency.

    **What a block covers decides how it is drawn**, and the two cheap answers
    are most of a level: a blank block is not drawn at all, so what is behind it
    shows through without a pixel being written, and a solid one is sixteen
    slice assignments. Only a block that is partly see-through is copied around
    its holes, which on level ``$105`` is 243 of 8,640.

    That is why this is one loop rather than a row of blocks joined into a line
    and copied around the row's gaps: the join built every pixel of every row
    including the five sixths of them that are sky, and working out where the
    holes in a whole row were cost more than drawing what was not sky.
    """
    for column, row, number, at in cells:
        cover = blocks.cover(number, at)
        if cover == BLANK:
            continue
        drawn = blocks.rows(number, at)
        left = row * BLOCK * stride + column * BLOCK * 3
        if cover == SOLID:
            for y in range(BLOCK):
                base = left + y * stride
                picture[base : base + BLOCK * 3] = drawn[y]
            continue
        holes = blocks.holes(number, at)
        for y in range(BLOCK):
            base = left + y * stride
            line = drawn[y]
            gaps = holes[y]
            if not gaps:
                picture[base : base + BLOCK * 3] = line
                continue
            cursor = 0
            for first, last in gaps:
                if first > cursor:
                    picture[base + cursor * 3 : base + first * 3] = line[
                        cursor * 3 : first * 3
                    ]
                cursor = last
            if cursor < BLOCK:
                picture[base + cursor * 3 : base + BLOCK * 3] = line[cursor * 3 :]


class _Composite:
    """Draws one block the way :func:`render_layers` draws the whole level.

    Only :func:`block_runs` needs this. The whole-picture painters above work a
    picture row at a time because that is what makes a level cheap to draw; a
    single block is the opposite shape, and expressing it through them would
    mean rebuilding the level to move a coin. Sixteen pixels wide is small
    enough that the plain loop is the fast version.
    """

    def __init__(
        self, snapshot: LevelSnapshot, layer2: bool, layer3: bool, layer1: bool = True
    ) -> None:
        self._snapshot = snapshot
        self._shape = geometry(snapshot)
        self._layer1 = layer1_blocks(snapshot) if layer1 else None
        self._layer2 = Blocks(snapshot, layer2=True) if layer2 else None
        self._backdrop = snes_color(snapshot.back_area_color)
        self._raster = self._masks = None
        self._origin = self._column = 0
        if layer3 and snapshot.layer3_setting:
            self._raster, self._masks = render_layer3(snapshot)
            self._origin = layer3_origin(snapshot)
            self._column = layer3_column(snapshot)

    def rows(self, column: int, row: int) -> tuple[bytes, ...]:
        """One block of the composited picture, as sixteen rows of RGB."""
        rows = [bytearray(self._backdrop * BLOCK) for _ in range(BLOCK)]
        if not self._snapshot.layer3_in_front:
            self._blend(rows, column, row)

        if self._layer2 is not None:
            index = layer2_index(self._snapshot, self._shape, column, row)
            number = self._snapshot.layer2_tile(index)
            if not self._layer2.blank(number):
                over_holes(rows, self._layer2.rows(number), self._layer2.holes(number))

        if self._layer1 is not None:
            number = self._snapshot.tile(self._shape.index(column, row))
            over_holes(
                rows,
                self._layer1.rows(number, column),
                self._layer1.holes(number, column),
            )

        if self._snapshot.layer3_in_front:
            self._blend(rows, column, row)
        return tuple(bytes(line) for line in rows)

    def _blend(self, rows: list[bytearray], column: int, row: int) -> None:
        """Put this block's window of the Layer 3 pattern over ``rows``."""
        if self._masks is None:
            return
        assert self._raster is not None
        top, left = row * BLOCK, column * BLOCK
        for y in range(BLOCK):
            source = self._origin + top + y
            if not LAYER3_STATUS_BAR_ROWS <= source < LAYER3_ROWS:
                continue
            mask = self._masks[source]
            line = self._raster.pixels[
                source * self._raster.stride : (source + 1) * self._raster.stride
            ]
            for x in range(BLOCK):
                at = (self._column + left + x) % self._raster.width
                if not mask[at]:
                    rows[y][x * 3 : x * 3 + 3] = line[at * 3 : at * 3 + 3]


#: How much of a tilemap to compare at a time when diffing two snapshots. Whole
#: chunks are compared as slices, at C speed, and only a chunk that differs is
#: walked byte by byte -- which is the right shape for this because an edit
#: leaves 99% of a level identical.
DIFF_CHUNK = 4096


def changed_blocks(
    before: LevelSnapshot,
    after: LevelSnapshot,
    shape: Geometry,
    layer3: bool = False,
) -> list[tuple[int, int]] | None:
    """Which blocks of the picture two snapshots disagree about.

    What makes an edit affordable to *draw*. A level's picture is a few
    megabytes and rendering one is 11 to 37 ms, but an edit changes almost none
    of it: measured on level ``$105``, moving one object changes **4** of 8,640
    blocks, and moving the largest object in the level -- one that drew 576
    blocks -- also changes 4, because it redraws itself identically everywhere
    except at the two edges. Repainting those over the picture already on the
    canvas is ~0.4 ms against ~37.

    ``None`` means "redraw everything", and it is returned for anything the
    *whole* picture is drawn from: the backdrop colour, the Map16 or background
    definitions, the graphics or palettes, Layer 3's placement, the level's
    shape. Each of those changes blocks whose tilemap entries did not move, so
    a diff of the tilemap alone would miss them. A header edit lands here, which
    is correct: it can change any of them.

    **The diff is of the tilemaps, not of what the editor believes it edited.**
    Diffing the objects' footprints instead would be both slower and wrong:
    slower because the union of an object's old and new footprint is hundreds of
    blocks where the tilemap difference is four, and wrong because a block the
    edit *vacated* is only discovered by noticing that its old entry changed.
    Deletions, insertions and the screen jumps an encoder invents are all
    covered by the same comparison, with nothing to remember.
    """
    if (
        before.back_area_color != after.back_area_color
        or before.map16_defs != after.map16_defs
        or before.layer2_defs != after.layer2_defs
        or before.custom_pages != after.custom_pages
        or before.custom_defs != after.custom_defs
        or before.layer2_background != after.layer2_background
        or before.background_rows != after.background_rows
        or before.layer3_setting != after.layer3_setting
        or (before.layer3_x, before.layer3_y) != (after.layer3_x, after.layer3_y)
        or (before.camera_x, before.camera_y) != (after.camera_x, after.camera_y)
        or before.vram != after.vram
        or before.cgram != after.cgram
        or geometry(before) != shape
        or geometry(after) != shape
    ):
        return None
    if layer3 and before.layer3_in_front != after.layer3_in_front:
        return None

    blocks: set[tuple[int, int]] = set()
    # A Layer 2 *level* is drawn by the same object routines into the same
    # buffer, above Layer 1's screens -- so an offset up there is a block of
    # this picture too, at the same place, and dropping it because `block_at`
    # says it is off the end would silently miss every Layer 2 edit. Where
    # "above" starts is the level's own stride, not the stock one: see
    # `Geometry.layer2_start`.
    layer2_start = shape.layer2_start
    layer2_level = not after.layer2_background
    for old, new in (
        (before.map16_low, after.map16_low),
        (before.map16_high, after.map16_high),
    ):
        for offset in changed_offsets(old, new):
            at = shape.block_at(offset)
            if at is None and layer2_level and offset >= layer2_start:
                at = layer2_block_at(shape, offset)
            if at is not None:
                blocks.add(at)

    if after.layer2_background:
        for old, new in (
            (before.layer2_low, after.layer2_low),
            (before.layer2_high, after.layer2_high),
        ):
            for offset in changed_offsets(old, new):
                blocks.update(background_blocks(shape, offset, after.background_rows))

    return sorted(blocks)


def changed_offsets(before: bytes, after: bytes) -> list[int]:
    """Byte offsets at which two buffers differ, ascending.

    Chunked, because the common answer is "nowhere": comparing
    :data:`DIFF_CHUNK` bytes at a time skips a whole chunk per slice compare
    and only walks the bytes of a chunk that disagrees. A buffer the other
    runs past differs at every offset past the shorter one's end.
    """
    if before == after:
        return []
    found: list[int] = []
    for base in range(0, max(len(before), len(after)), DIFF_CHUNK):
        old, new = before[base : base + DIFF_CHUNK], after[base : base + DIFF_CHUNK]
        if old == new:
            continue
        found.extend(
            base + n
            for n in range(max(len(old), len(new)))
            if old[n : n + 1] != new[n : n + 1]
        )
    return found


def block_runs(
    snapshot: LevelSnapshot,
    positions: Iterable[tuple[int, int]],
    layer2: bool = False,
    layer3: bool = False,
    layer1: bool = True,
) -> tuple[tuple[int, bytes], ...]:
    """Just these blocks, as ``(offset, pixels)`` runs into a whole level's
    picture -- one run per pixel row of each block, sixteen per block.

    What a redraw is for when almost nothing has changed. A single-object move
    reaches four blocks of the thousands a level holds, and drawing the rest
    again to move those is the difference between ~37 ms and ~0.4.

    The offsets are absolute, so a caller writes them into a picture of this
    level's size and nothing else.

    The layer flags have to match what the picture being repainted was drawn
    with, and that is the whole reason they are here: over a composited
    picture, a run of Layer 1 pixels would paint this block's transparency as
    flat backdrop and punch a hole in the background behind it -- and over a
    picture drawn without Layer 1, a run *with* it would paint the level back
    in one block at a time.
    """
    shape = geometry(snapshot)
    stride = shape.columns * BLOCK * 3
    draw = (
        _Composite(snapshot, layer2, layer3, layer1).rows
        if layer2 or layer3 or not layer1
        else _plain_block(snapshot, shape)
    )
    runs = []
    for column, row in positions:
        rows = draw(column, row)
        start = row * BLOCK * stride + column * BLOCK * 3
        runs.extend((start + y * stride, rows[y]) for y in range(BLOCK))
    return tuple(runs)


def _plain_block(snapshot: LevelSnapshot, shape: Geometry):  # noqa: ANN202
    """Layer 1's blocks alone, which is what an uncomposited picture holds."""
    blocks = layer1_blocks(snapshot)

    def rows(column: int, row: int) -> tuple[bytes, ...]:
        return blocks.rows(snapshot.tile(shape.index(column, row)), column)

    return rows


#: ``bytes.translate`` table turning a row of colour indices into a row of
#: transparency flags: 1 where colour 0 came out, 0 everywhere else.
HOLE_FLAGS = bytes.maketrans(bytes(range(256)), bytes((1, *[0] * 255)))


def _tile_indices(word: int, vram: bytes) -> bytes:
    """One tilemap entry's tile as its 64 colour indices, row by row, with
    the word's flips applied.

    :func:`smw_tools.graphics.decode_tiles` is the planar codec -- the same
    one the graphics files are read with -- and
    :func:`~shiny_mushroom.raster.flip_tile` the flips, so nothing here
    spells a bitplane. A tile past a short VRAM is read as blank: only
    reachable from a truncated VRAM, which means a synthetic snapshot, since a
    real one is always the console's full 64 KB.
    """
    base = (word & CHAR_MASK) * BYTES_PER_TILE
    planes = vram[base : base + BYTES_PER_TILE]
    if len(planes) < BYTES_PER_TILE:
        planes = planes.ljust(BYTES_PER_TILE, b"\x00")
    (tile,) = decode_tiles(TileFormat.PLANAR_4BPP, planes)
    return flip_tile(tile, bool(word & X_FLIP_MASK), bool(word & Y_FLIP_MASK))


def _tile_holes(word: int, vram: bytes) -> tuple[bytes, ...]:
    """Which pixels of one tilemap entry are transparent: eight rows of eight
    flags, 1 where colour 0 came out.

    Kept apart from :func:`_tile_rows` rather than returned beside it so the
    layer-1-only path stays exactly what it was. Only a layer with something
    behind it needs this, and it needs no palette to compute -- transparency is
    a property of the indices, not of the colours they pick.
    """
    tile = _tile_indices(word, vram).translate(HOLE_FLAGS)
    return tuple(tile[y * TILE : (y + 1) * TILE] for y in range(TILE))


def _runs(flags: bytes) -> tuple[tuple[int, int], ...]:
    """``flags`` as ``(start, stop)`` runs of set entries.

    What turns a per-pixel mask into slice assignments: a block of sky is one
    run of sixteen rather than sixteen decisions, and a fully opaque block is no
    runs at all, which is the answer the caller wants most often.
    """
    runs: list[tuple[int, int]] = []
    start: int | None = None
    for x, flag in enumerate(flags):
        if flag and start is None:
            start = x
        elif not flag and start is not None:
            runs.append((start, x))
            start = None
    if start is not None:
        runs.append((start, len(flags)))
    return tuple(runs)


def _tile_rows(
    word: int, vram: bytes, colors: Sequence[bytes], backdrop: bytes
) -> tuple[bytes, ...]:
    """One SNES tilemap entry decoded into eight rows of RGB.

    The entry is ``YXPCCCTT TTTTTTTT``: a 10-bit char, a 3-bit palette
    row, a priority bit that only orders it against sprites, and the two flips.

    Colour 0 of every row is transparent, and what shows through is the PPU's
    fixed colour rather than CGRAM colour 0 -- which the game forces to black
    and never displays.
    """
    row_base = ((word & PALETTE_MASK) >> PALETTE_SHIFT) * COLORS_PER_ROW
    shades = (backdrop, *colors[row_base + 1 : row_base + COLORS_PER_ROW])
    # Coloured whole and cut into rows, rather than row by row: one `map` over
    # sixty-four indices is cheaper than eight generators over eight.
    pixels = b"".join(map(shades.__getitem__, _tile_indices(word, vram)))
    return tuple(pixels[y * TILE * 3 : (y + 1) * TILE * 3] for y in range(TILE))
