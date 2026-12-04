"""A picture as RGB bytes, and the colours a capture is drawn with.

The two things every renderer in the editor hands back or reads -- the level's
(:mod:`shiny_mushroom.level`), Layer 3's (:mod:`shiny_mushroom.layer3_render`),
the sprites' (:mod:`shiny_mushroom.sprite_plane`), the overworld's -- and none
of them owns: a :class:`Raster` is what a decoder returns and
``ui/render.py`` turns into a ``QImage``, and :func:`palette` is CGRAM read as
the 256 colours a tile's indices pick from.

Qt-free, like every module a picture is decoded in.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache

from shiny_mushroom.palettes import snes_color
from smw_tools.graphics import TILE_SIDE


@dataclass(frozen=True)
class Raster:
    """A picture as 8-bit RGB, three bytes per pixel, rows top to bottom."""

    width: int
    height: int
    pixels: bytes

    @property
    def stride(self) -> int:
        """Bytes per row. Every consumer of ``pixels`` needs this to read it."""
        return self.width * 3

    @classmethod
    def from_grid(
        cls, cells: Sequence[Sequence[bytes]], columns: int, side: int
    ) -> Raster:
        """``cells`` -- each ``side`` scanlines of RGB, ``side`` pixels wide,
        in reading order -- joined ``columns`` to a row into one picture.

        How a picture of equal cells is assembled wherever one is: a level's
        blocks, a Map16 sheet's, the custom tiles' pages. Each row of cells is
        joined scanline by scanline, which is what makes the join cheap -- a
        row of blocks is sixteen ``bytes.join`` calls, not one per pixel.
        """
        lines: list[bytes] = []
        for start in range(0, len(cells), columns):
            row = cells[start : start + columns]
            lines.extend(b"".join(cell[y] for cell in row) for y in range(side))
        return cls(columns * side, len(cells) // columns * side, b"".join(lines))


def flip_tile(pixels: bytes, x_flip: bool, y_flip: bool) -> bytes:
    """``pixels`` -- 64 indices, row by row -- with the flips applied. Each
    flip is its own inverse, so this both puts a word's flips on and takes
    them off."""
    if not (x_flip or y_flip):
        return pixels
    rows = [pixels[y * TILE_SIDE : (y + 1) * TILE_SIDE] for y in range(TILE_SIDE)]
    if x_flip:
        rows = [row[::-1] for row in rows]
    if y_flip:
        rows.reverse()
    return b"".join(rows)


@lru_cache(maxsize=16)
def palette(cgram: bytes) -> tuple[bytes, ...]:
    """CGRAM read as 256 colours, each three RGB bytes.

    Padded to the full 256 so that indexing it is total. A real snapshot always
    carries the console's whole 512-byte CGRAM; a short one is a synthetic
    snapshot, and rendering it black beats raising out of the middle of a draw.

    **Kept, keyed on the memory itself.** A level's colours are read again for
    every :class:`~shiny_mushroom.level.Blocks`, every sprite plane and every
    preview drawn out of the same snapshot -- a dozen times over a single edit,
    each one 256 colours converted from the same 512 bytes. The cache is small
    because the answer is a function of the CGRAM and nothing else, and a
    handful of distinct ones are live at a time: the level's, a recoloured copy
    of it, and the player capture's. A tuple rather than a list, because a
    shared answer must not be something a caller can write into.
    """
    colors = tuple(
        snes_color(cgram[n * 2] | (cgram[n * 2 + 1] << 8))
        for n in range(len(cgram) // 2)
    )
    return colors + (b"\x00\x00\x00",) * max(0, 256 - len(colors))
