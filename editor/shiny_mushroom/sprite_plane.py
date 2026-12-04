"""Drawing a level's sprites, with no Qt in it.

:mod:`shiny_mushroom.sprites` reads and writes the sprite stream and says where
each record is; this turns the *captures* of what each one draws -- the
:class:`~shiny_mushroom.sprite_art.SpriteTile` lists a probe brought back --
into pixels over the level's picture. The two are split where the cartridge
splits them: a sprite's position is three bytes of arithmetic, and its
appearance is code the cartridge only expresses by running.

The output is a :class:`SpritePlane`, every opaque run the level's sprites
paint, decoded once and laid over a picture as slice assignments; the player
marker is the same decode for one figure at an arbitrary pixel.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from shiny_mushroom import glyphs
from shiny_mushroom.level_geometry import (
    BLOCK,
    BYTES_PER_TILE,
    COLORS_PER_ROW,
    TILE,
    PlayerPosition,
)
from shiny_mushroom.raster import Raster, flip_tile, palette
from shiny_mushroom.sprite_art import SpriteTile
from shiny_mushroom.sprites import GLYPHS, Bounds, Sprite, _extent, artwork
from smw_tools.graphics import TileFormat, decode_tiles

#: OBJ tiles start at VRAM word ``$6000``, set once at reset -- so byte
#: ``$C000``, and an OBJ's tile number indexes 32 bytes at a time from there.
#: The four sprite graphics slots SP1-SP4 are consecutive from it, which is
#: why one base plus the tile number covers all of them.
OBJ_VRAM_BASE = 0xC000

#: A 16x16 OBJ is four tiles: ``n`` and ``n+1`` side by side, ``n+16`` and
#: ``n+17`` beneath them -- the next row of a 16-wide grid, not the next two
#: numbers.
LARGE_QUADRANTS = ((0, 0, 0), (TILE, 0, 1), (0, TILE, 16), (TILE, TILE, 17))


@dataclass(frozen=True)
class SpritePlane:
    """Every pixel a level's sprites paint, decoded once and kept.

    A **run** is one horizontal stretch of opaque pixels, as the byte offset it
    starts at in a raster of this size and the colours to write there. Laying
    the sprites over a picture is then a few thousand slice assignments rather
    than a 4bpp decode of every tile: measured on level ``$105``, 14 ms of
    compositing becomes well under one.

    That is what makes a repaint affordable. Every repaint lays the whole plane
    down again -- a block that moved can sit under a sprite, so repainting around
    them would leave holes -- but a sprite's artwork is a *capture* of one frame
    of its drawing code and does not move between repaints, so decoding it again
    each time would cost more than the level itself.

    The size is carried so a plane cannot be laid over a picture it was not
    measured for: the offsets are absolute, and a level that changed shape
    underneath them would paint its sprites into the wrong rows.

    :attr:`markers` is a **second pass, laid down after the first**, and holds
    what the *editor* draws rather than what the game does: the glyphs, and the
    hidden sprites revealed at half strength. Both are annotations. A spawner's
    glyph is not in the level's picture at any point, and a hidden mushroom is
    the picture of something the game is deliberately not showing -- so letting
    a Koopa recorded after either one bury it hides the very thing the mark
    exists to point at. They go on top, and among themselves they keep record
    order.

    Both passes are **pure writes**, which is what keeps laying a plane down a
    few thousand slice assignments and makes it idempotent: the same plane over
    the same picture twice leaves what it left once. Half strength is therefore
    a **stipple**, decided at decode time rather than blended at paint time:
    every other pixel of it is simply left out, and what is underneath shows
    between them. Zoomed out that averages to the 50% it stands for; at 1:1 it
    reads as a ghost.
    """

    width: int
    height: int

    #: What the cartridge draws, in record order.
    runs: tuple[tuple[int, bytes], ...]

    #: What the editor draws over it: glyphs and hidden sprites.
    markers: tuple[tuple[int, bytes], ...] = ()


def plane(
    width: int,
    height: int,
    sprites: list[Sprite],
    art: Mapping[int, tuple[SpriteTile, ...]],
    vram: bytes,
    cgram: bytes,
) -> SpritePlane:
    """Decode what every sprite in ``sprites`` paints, in drawing order.

    Transparent pixels are *left out* rather than filled: a sprite stands in
    front of the level, so colour 0 has to show the tiles behind it. That is the
    one way this differs from drawing a background tile, and doing it the
    background way would box every sprite in its own rectangle of backdrop.

    Three things can be drawn for a record, in this order of preference:

    - **its own artwork**, wherever the probe captured any. In record order,
      with the rest of the level's sprites, because that is the game's picture
      and its depth is the game's business;
    - **its revealed form**, stippled, where the game draws nothing until
      something reveals it -- see :func:`artwork`;
    - **a glyph**, where there is nothing honest to draw at all -- see
      :mod:`shiny_mushroom.glyphs`.

    The last two are the editor's marks rather than the level's picture, so they
    go into :attr:`SpritePlane.markers` and are laid over all of it. Both point
    at something that would otherwise be invisible, and a mark another sprite is
    allowed to bury does not do that job.
    """
    runs: list[tuple[int, bytes]] = []
    markers: list[tuple[int, bytes]] = []
    colors = palette(cgram)
    for sprite in sprites:
        column, row = sprite.block
        origin_x = column * BLOCK
        origin_y = row * BLOCK
        tiles, hidden = artwork(sprite.art_key, art)
        if not tiles:
            glyphs.draw(
                markers,
                width,
                height,
                origin_x,
                origin_y,
                GLYPHS[sprite.kind],
                f"{sprite.number:02X}",
            )
            continue
        into = markers if hidden else runs
        for tile in _back_to_front(tiles):
            _tile_runs(
                into,
                width,
                height,
                tile,
                origin_x + tile.x,
                origin_y + tile.y,
                vram,
                colors,
                stipple=hidden,
            )
    return SpritePlane(width, height, tuple(runs), tuple(markers))


def player_plane(
    width: int,
    height: int,
    tiles: Iterable[SpriteTile],
    at: PlayerPosition,
    vram: bytes,
    cgram: bytes,
) -> SpritePlane:
    """What the player paints, positioned at ``at``.

    The same decode as :func:`plane`, for one figure at an arbitrary pixel
    rather than for a list of sprites at their records' positions -- which is
    what a start marker is.

    A :class:`~shiny_mushroom.level_geometry.PlayerPosition` and not a floor: the tiles
    are laid down at the offsets they were captured at, measured against that
    same position, which is what the game's drawing routine did with them. So
    the figure lands where the game would put it without this having to know how
    tall he is -- and a big or crouching Mario would come out right unchanged.

    **Its VRAM and CGRAM are the capture's, not the level's.** The player's
    tiles are DMA'd per frame and a level's VRAM is read before that happens, so
    passing a snapshot's memories here draws whatever else is at those tile
    numbers -- see :class:`~shiny_mushroom.sprite_art.PlayerArt`.
    """
    tiles = tuple(tiles)
    if not tiles:
        return SpritePlane(width, height, ())
    colors = palette(cgram)
    runs: list[tuple[int, bytes]] = []
    for tile in _back_to_front(tiles):
        _tile_runs(
            runs, width, height, tile, at.x + tile.x, at.y + tile.y, vram, colors
        )
    return SpritePlane(width, height, tuple(runs))


def player_bounds(tiles: Iterable[SpriteTile], at: PlayerPosition) -> Bounds:
    """The box :func:`player_plane` would paint into, for the same arguments."""
    return _extent(tuple(tiles)).at(at.x, at.y)


def paint(raster: Raster, sprite_plane: SpritePlane) -> Raster:
    """``raster`` with a plane's pixels laid over it, in the order it holds
    them -- so a sprite recorded later covers one recorded earlier."""
    pixels = bytearray(raster.pixels)
    paint_into(pixels, raster.width, raster.height, sprite_plane)
    return Raster(raster.width, raster.height, bytes(pixels))


def paint_into(
    pixels: bytearray, width: int, height: int, sprite_plane: SpritePlane
) -> None:
    """The same, into a buffer that is already there.

    For anything drawing repeatedly: a picture of a whole level is megabytes,
    and :func:`paint` copies it twice -- once to work on and once to hand back.
    A repaint that only rewrites the blocks an edit moved would spend all of its
    time in those copies rather than in the drawing.

    The game's picture first, then the editor's marks over it -- see
    :class:`SpritePlane`. Every run of both is a slice assignment, hidden
    sprites included, so laying the same plane down twice leaves the picture
    laying it down once did. `ui.picture.Picture` depends on that: it re-lays
    the whole plane on every repaint, over a buffer where only the blocks an
    edit moved have been redrawn.
    """
    if (sprite_plane.width, sprite_plane.height) != (width, height):
        raise ValueError(
            f"a {sprite_plane.width}x{sprite_plane.height} sprite plane cannot be "
            f"laid over a {width}x{height} picture"
        )
    for offset, run in (*sprite_plane.runs, *sprite_plane.markers):
        pixels[offset : offset + len(run)] = run


def drawn(
    raster: Raster,
    sprites: list[Sprite],
    art: Mapping[int, tuple[SpriteTile, ...]],
    vram: bytes,
    cgram: bytes,
) -> Raster:
    """``raster`` with each sprite's captured artwork composited onto it.

    Decode and lay down in one call, for a picture drawn once. Anything drawing
    the same sprites repeatedly should keep the :func:`plane` and :func:`paint`
    it instead.
    """
    return paint(raster, plane(raster.width, raster.height, sprites, art, vram, cgram))


def _back_to_front(
    tiles: tuple[SpriteTile, ...],
) -> tuple[SpriteTile, ...]:
    """One sprite's captured tiles in the order they have to be painted.

    A capture holds them in ascending OAM index, which is the order the
    game's own drawing code wrote them -- and on the SNES **a lower OAM index
    draws in front**. Painting is the other way round, last write wins, so a
    sprite laid down in capture order is assembled inside out: whatever it
    considers hindmost ends up on top.

    That is not a subtle wrongness. Big Boo's face is the first three OBJs
    its routine writes and its body the seventeen after them, so painting
    forwards loses the face entirely; a Wiggler's head is OBJ 1 and its
    segments 2-5, so it is buried by its own tail.

    Only within one sprite. Which of two *different* sprites is in front is
    decided by the level's record order -- see :func:`plane` -- because a
    capture drives each one through the same slot and so cannot compare them.
    """
    return tuple(reversed(tiles))


def _tile_runs(
    runs: list[tuple[int, bytes]],
    width: int,
    height: int,
    tile: SpriteTile,
    left: int,
    top: int,
    vram: bytes,
    colors: Sequence[bytes],
    stipple: bool = False,
) -> None:
    quadrants = LARGE_QUADRANTS if tile.large else ((0, 0, 0),)
    row_base = tile.palette * COLORS_PER_ROW
    for dx, dy, step in quadrants:
        # A flip mirrors the arrangement of the four quadrants as well as the
        # pixels inside each one; doing only the second leaves a 16x16 sprite
        # facing the right way but assembled inside out.
        x = (TILE - dx) if (tile.large and tile.x_flip) else dx
        y = (TILE - dy) if (tile.large and tile.y_flip) else dy
        _quadrant_runs(
            runs,
            width,
            height,
            (tile.tile + step) & 0x1FF,
            left + x,
            top + y,
            vram,
            colors,
            row_base,
            tile.x_flip,
            tile.y_flip,
            stipple,
        )


def _quadrant_runs(
    runs: list[tuple[int, bytes]],
    width: int,
    height: int,
    number: int,
    left: int,
    top: int,
    vram: bytes,
    colors: Sequence[bytes],
    row_base: int,
    x_flip: bool,
    y_flip: bool,
    stipple: bool = False,
) -> None:
    """One 8x8 tile's opaque pixels, as runs. A row that is opaque throughout is
    one run; a gap of colour 0 ends the run and starts another.

    The tile is read through :func:`smw_tools.graphics.decode_tiles` -- the
    planar codec the graphics files are read with -- and flipped whole by
    :func:`~shiny_mushroom.raster.flip_tile`, so nothing here spells a
    bitplane.

    ``stipple`` drops every other pixel, on a checkerboard measured in the
    picture's own coordinates so that the pattern stays aligned across the tiles
    of one sprite instead of restarting four times inside a 16x16. It is how a
    hidden sprite is drawn at half strength -- see :class:`SpritePlane`.
    """
    base = OBJ_VRAM_BASE + number * BYTES_PER_TILE
    planes = vram[base : base + BYTES_PER_TILE]
    if len(planes) < BYTES_PER_TILE:
        return
    (tile,) = decode_tiles(TileFormat.PLANAR_4BPP, planes)
    tile = flip_tile(tile, x_flip, y_flip)
    stride = width * 3
    for row in range(TILE):
        y = top + row
        if not 0 <= y < height:
            continue
        run: list[bytes] = []
        start = 0
        for column, index in enumerate(tile[row * TILE : (row + 1) * TILE]):
            x = left + column
            # Transparent lets the level show through, off the edge is not in
            # the picture at all, and a stippled pixel is deliberately one of
            # the gaps. Each ends the run being gathered.
            if not index or not 0 <= x < width or (stipple and (x + y) & 1):
                if run:
                    runs.append((start, b"".join(run)))
                    run = []
                continue
            if not run:
                start = y * stride + x * 3
            run.append(colors[row_base + index])
        if run:
            runs.append((start, b"".join(run)))
