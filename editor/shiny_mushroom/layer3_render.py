"""Drawing a level's Layer 3, with no Qt in it.

Not Map16 and not the level's shape: Layer 3 is a PPU tilemap the loader
uploads whole, 64x64 8x8 tiles that repeat over the level. In BG mode 1 --
which is what every level runs in -- it is **2bpp**, so none of the block
pipeline in :mod:`shiny_mushroom.level` applies to it; this is its own decoder,
placed against the level by the scroll the loader left and the camera the
capture was taken at.

:func:`render_layer3` is the pattern as the console holds it, status bar and
all; :func:`paint_layer3` lays the level's part of it into a picture. Both
read a :class:`~shiny_mushroom.level_snapshot.LevelSnapshot` and neither
parses the cartridge.
"""

from __future__ import annotations

from collections.abc import Sequence
from functools import lru_cache
from typing import TYPE_CHECKING

from shiny_mushroom.level_geometry import TILE
from shiny_mushroom.palettes import snes_color
from shiny_mushroom.raster import Raster, flip_tile, palette
from shiny_mushroom.tilemap_word import (
    CHAR_MASK,
    PALETTE_MASK,
    PALETTE_SHIFT,
    X_FLIP_MASK,
    Y_FLIP_MASK,
)
from smw_tools.graphics import TileFormat, decode_tiles

if TYPE_CHECKING:
    from shiny_mushroom.level_snapshot import LevelSnapshot

#: Byte offsets into the captured VRAM. The registers hold word addresses:
#: BG3's tilemap base is ``$14`` in units of ``$400`` words and its graphics
#: base is ``$04`` in units of ``$1000`` words.
LAYER3_TILEMAP = 0x14 * 0x400 * 2
LAYER3_GRAPHICS = 0x04 * 0x1000 * 2

#: One 8x8 tile at 2bpp: eight rows of two interleaved bitplanes.
BYTES_PER_2BPP_TILE = TileFormat.PLANAR_2BPP.tile_bytes

#: Colours per 2bpp palette row. Eight rows of four, over CGRAM 0-31.
COLORS_PER_2BPP_ROW = 4

#: The tilemap is four 32x32 pages -- top-left, top-right, bottom-left,
#: bottom-right -- each ``$400`` words after the last.
LAYER3_PAGE = 32
LAYER3_PAGE_ENTRIES = LAYER3_PAGE * LAYER3_PAGE
LAYER3_TILES = 2 * LAYER3_PAGE

#: Pixel rows in the whole tilemap, which is what BG3's scroll indexes.
LAYER3_ROWS = LAYER3_TILES * TILE

#: The rows of the tilemap the status bar occupies, and the only ones an editor
#: has to leave out.
#:
#: The tilemap holds two things at once: the status bar and the level's own
#: Layer 3 -- a tide, a fog, a castle's windows. The console keeps them apart in
#: time rather than in space: the status bar is drawn with BG3 scrolled to zero,
#: and IRQ #1 -- armed at scanline ``$24`` -- rewrites the scroll from
#: ``$7E0022``/``$7E0024`` for the rest of the frame. So the status bar is
#: exactly the top of the tilemap, and everything from row 38 down belongs to
#: whichever level asked for it. Measured across every level that has a Layer 3:
#: the status bar's own image is rows 10-37 and nothing else is above 38.
#:
#: The level's half is **not** the bottom page. A tide's water starts at row
#: 256, but a tileset image sits wherever the loader's scroll puts it -- level
#: ``$009`` fills rows 192-415 and ``$01F`` rows 160-191, both of which straddle
#: or miss that boundary entirely.
LAYER3_STATUS_BAR_ROWS = 38

#: ``bytes.translate`` table turning a row of colour indices into a row of
#: transparency flags: 1 where colour 0 came out, 0 everywhere else.
HOLE_FLAGS = bytes.maketrans(bytes(range(256)), bytes((1, *[0] * 255)))


def render_layer3(snapshot: LevelSnapshot) -> tuple[Raster, tuple[bytes, ...]]:
    """Layer 3 as the console holds it: the whole 64x64 tilemap, 512x512 pixels,
    with a per-row transparency mask beside it.

    Not a picture of the level -- a picture of the *pattern* that repeats over
    it, which is what Layer 3 is. Whatever the level asked for is in there
    (a tide, a fog, the castle smashers) and so is the status bar, because the
    loader builds that into the same tilemap. Trimming it is the caller's
    decision and :func:`paint_layer3` makes it.

    Returned with the mask rather than pre-composited because Layer 3 is mostly
    transparent, and a caller that drew the transparent pixels as backdrop
    would paint a 512x512 box of sky over the level.

    **Kept, keyed on the three memories it is a function of.** A quarter of a
    megapixel decoded whole, and an *edit* asks for it: patching the four blocks
    a move changed goes through :class:`~shiny_mushroom.level._Composite`, which
    needs the pattern to put back over them -- so a level with a Layer 3 was
    decoding all of it and throwing it away on every arrow-key repeat, ~6 ms of
    the edit's own budget. Nothing else about the snapshot reaches it, which is
    what lets the key be these three: the tilemap and the graphics are in VRAM,
    the colours in CGRAM, and the backdrop is what a transparent pixel would
    show.
    """
    return _layer3_raster(snapshot.vram, snapshot.cgram, snapshot.back_area_color)


@lru_cache(maxsize=4)
def _layer3_raster(
    vram: bytes, cgram: bytes, back_area_color: int
) -> tuple[Raster, tuple[bytes, ...]]:
    """:func:`render_layer3`'s body, over what it actually reads."""
    colors = palette(cgram)
    backdrop = snes_color(back_area_color)
    width = LAYER3_TILES * TILE
    lines: list[bytes] = []
    masks: list[bytes] = []
    cache: dict[int, tuple[tuple[bytes, ...], tuple[bytes, ...]]] = {}
    for row in range(LAYER3_TILES):
        decoded = []
        for column in range(LAYER3_TILES):
            word = _layer3_entry(vram, column, row)
            tile = cache.get(word)
            if tile is None:
                tile = cache[word] = (
                    _tile_rows_2bpp(word, vram, colors, backdrop),
                    _tile_holes_2bpp(word, vram),
                )
            decoded.append(tile)
        for y in range(TILE):
            lines.append(b"".join(pixels[y] for pixels, _ in decoded))
            masks.append(b"".join(flags[y] for _, flags in decoded))
    return Raster(width, width, b"".join(lines)), tuple(masks)


def _layer3_entry(vram: bytes, column: int, row: int) -> int:
    """One tilemap word, from whichever of the four 32x32 pages holds it.

    The pages are laid out top-left, top-right, bottom-left, bottom-right, so
    the page is picked by the *high* bit of each coordinate and the position
    within it by the low five -- not by treating the tilemap as 64 entries per
    row, which reads the top-right page as the right half of the top-left one.
    """
    page = (column // LAYER3_PAGE) + (row // LAYER3_PAGE) * 2
    within = (row % LAYER3_PAGE) * LAYER3_PAGE + (column % LAYER3_PAGE)
    at = LAYER3_TILEMAP + (page * LAYER3_PAGE_ENTRIES + within) * 2
    if at + 1 >= len(vram):
        return 0
    return vram[at] | (vram[at + 1] << 8)


def _2bpp_indices(word: int, vram: bytes) -> bytes:
    """One Layer 3 tile as its 64 colour indices, from BG3's own graphics base,
    with the word's flips applied -- :func:`smw_tools.graphics.decode_tiles`
    over the sixteen bytes and :func:`~shiny_mushroom.raster.flip_tile`
    over the result. A tile past a short VRAM is read as blank."""
    base = LAYER3_GRAPHICS + (word & CHAR_MASK) * BYTES_PER_2BPP_TILE
    planes = vram[base : base + BYTES_PER_2BPP_TILE]
    if len(planes) < BYTES_PER_2BPP_TILE:
        planes = planes.ljust(BYTES_PER_2BPP_TILE, b"\x00")
    (tile,) = decode_tiles(TileFormat.PLANAR_2BPP, planes)
    return flip_tile(tile, bool(word & X_FLIP_MASK), bool(word & Y_FLIP_MASK))


def _tile_rows_2bpp(
    word: int, vram: bytes, colors: Sequence[bytes], backdrop: bytes
) -> tuple[bytes, ...]:
    """One 2bpp tilemap entry as eight rows of RGB.

    The entry is the same ``YXPCCCTT TTTTTTTT`` word a 4bpp one is, but two
    bitplanes make **four** colours and the palette field therefore selects a
    row of four rather than of sixteen -- so Layer 3 lives in CGRAM ``$00``-``$1F``
    and reading it with the 4bpp stride colours it out of the sprite palettes.
    """
    row_base = ((word & PALETTE_MASK) >> PALETTE_SHIFT) * COLORS_PER_2BPP_ROW
    shades = (backdrop, *colors[row_base + 1 : row_base + COLORS_PER_2BPP_ROW])
    # Coloured whole and cut into rows, rather than row by row: one `map` over
    # sixty-four indices is cheaper than eight generators over eight.
    pixels = b"".join(map(shades.__getitem__, _2bpp_indices(word, vram)))
    return tuple(pixels[y * TILE * 3 : (y + 1) * TILE * 3] for y in range(TILE))


def _tile_holes_2bpp(word: int, vram: bytes) -> tuple[bytes, ...]:
    """Which pixels of a 2bpp entry are transparent, 1 where colour 0 came out."""
    tile = _2bpp_indices(word, vram).translate(HOLE_FLAGS)
    return tuple(tile[y * TILE : (y + 1) * TILE] for y in range(TILE))


def layer3_origin(snapshot: LevelSnapshot) -> int:
    """Which row of the Layer 3 tilemap belongs at the level's row 0.

    BG3's scroll is a **screen** offset, so it says nothing on its own about
    where the pattern falls on the level: the console shows tilemap row
    ``layer3_y + line`` on screen line ``line``, and that line is level row
    ``camera_y + line``. Subtracting the camera the capture was taken at is what
    turns the one into the other, and it is the whole of the arithmetic.

    Negative is ordinary and means the pattern starts above the level -- level
    ``$002`` is loaded with the camera at ``$C0`` and its tide scrolled to
    ``$40``, so its water surface belongs 128 rows *below* where the scroll
    alone would put it, at level row 384 rather than 256.

    **It is the alignment at the moment of the load and nothing more.** Only a
    Layer 3 that follows the camera -- ``!RAM_SMW_Mirror_Layer3YPosLo`` kept
    equal to ``!RAM_SMW_Mirror_CurrentLayer1YPosLo``, which is what an
    auto-scrolling background does -- is fixed against the level at all; a tide
    and a tileset image are fixed against the *screen*, so they slide over the
    level as the camera moves and no single row is the right one to draw them
    at. This is the row the player sees them at when the level opens.
    """
    return (snapshot.layer3_y % LAYER3_ROWS) - snapshot.camera_y


def layer3_column(snapshot: LevelSnapshot) -> int:
    """Which column of the Layer 3 tilemap belongs at the level's column 0.

    The across-axis counterpart of :func:`layer3_origin`, and the same
    arithmetic: the console shows tilemap column ``layer3_x + line`` at screen
    column ``line``, which is level column ``camera_x + line``. Reading the
    scroll on its own would slide the pattern by wherever the camera happened
    to be when the capture was taken.

    Not wrapped, because the pattern *does* repeat across -- the painters take
    it modulo the tilemap's width -- and negative is as ordinary here as it is
    for a row.
    """
    return snapshot.layer3_x - snapshot.camera_x


def paint_layer3(
    snapshot: LevelSnapshot, picture: bytearray, width: int, height: int
) -> None:
    """Draw the level's Layer 3 into ``picture``, keeping its transparency.

    Nothing happens for a level that asked for no Layer 3. The tilemap still
    holds the status bar in that case, and drawing that over a level would be a
    picture of the console rather than of the level.

    The pattern is placed by :func:`layer3_origin` and :func:`layer3_column`,
    and repeats **across** but
    not down: BG3 scrolls horizontally with the camera in every level that has
    one, so the repeat is what the console shows, while vertically the scroll
    either holds still or tracks the camera exactly -- so the tilemap's 512 rows
    are all there is, and repeating them down the level would invent water no
    console ever drew.
    """
    if not snapshot.layer3_setting:
        return
    raster, masks = render_layer3(snapshot)
    origin = layer3_origin(snapshot)
    column = layer3_column(snapshot)
    stride = width * 3
    solid = (1 << (stride * 8)) - 1
    rows: dict[int, tuple[int, int] | None] = {}
    for y in range(height):
        source = origin + y
        if not LAYER3_STATUS_BAR_ROWS <= source < LAYER3_ROWS:
            continue
        ready = rows.get(source, ())
        if ready == ():
            ready = rows[source] = _layer3_row(
                raster, masks[source], source, width, column, solid
            )
        if ready is None:
            continue
        keep, drawn = ready
        at = y * stride
        # Blended as one big integer rather than run by run. Layer 3's water is
        # a *dither* of opaque and transparent pixels -- which is how the
        # console makes it look translucent -- so a row of it is hundreds of
        # runs a few pixels wide, and copying them one at a time costs a second
        # per level. Two bitwise operations on a 12 KB integer is the same
        # answer at C speed.
        current = int.from_bytes(picture[at : at + stride], "big")
        picture[at : at + stride] = ((current & keep) | drawn).to_bytes(stride, "big")


def _layer3_row(
    raster: Raster, mask: bytes, source: int, width: int, offset: int, solid: int
) -> tuple[int, int] | None:
    """One row of Layer 3, tiled to ``width`` and ready to blend.

    Returns ``(keep, drawn)``: a mask of the pixels already in the picture that
    survive, and the Layer 3 pixels that replace the rest. ``None`` when the row
    is transparent all the way across, which is most of a tide.
    """
    if not any(1 - flag for flag in mask):
        return None
    turn = (offset % raster.width) * 3
    line = raster.pixels[source * raster.stride : (source + 1) * raster.stride]
    line = line[turn:] + line[:turn]
    # `mask` is 1 where the pixel is transparent, so the bytes are $FF where
    # Layer 3 has something to draw.
    stencil = b"".join(b"\x00\x00\x00" if flag else b"\xff\xff\xff" for flag in mask)
    stencil = stencil[turn:] + stencil[:turn]

    repeats = -(-width // raster.width)
    opaque = int.from_bytes((stencil * repeats)[: width * 3], "big")
    drawn = int.from_bytes((line * repeats)[: width * 3], "big") & opaque
    return solid ^ opaque, drawn
