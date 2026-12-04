"""What a level's direct-tile records ask of the custom tiles that the
cartridge will not draw as the level means it.

The records stay in the level: the cartridge runs every one of them. What is
said here is what they place that is wrong once they run -- the checks
:mod:`smw_tools.custom_tiles` names, over the tiles a level's records place:

- **a tile on a page the project does not hold**
  (:func:`~smw_tools.custom_tiles.absent_tiles`), which the cartridge draws
  and acts on as tile ``$025``, empty and passable, where Lunar Magic's
  draws whatever follows the page;
- **a tile drawing characters** ``$200``-``$2FF`` **in a level that is not
  compact** (:func:`~smw_tools.custom_tiles.needs_compact`), where that VRAM
  holds the level's own tilemaps, so the tile draws them as graphics;
- **Lunar Magic's conditional flag** on a record
  (:func:`~smw_tools.custom_tiles.is_conditional`), which this cartridge
  reads past: the tiles are placed whatever the flag;
- **a background tile on a background page the project does not hold**,
  in a level file whose own background is drawn from pages past the stock
  table's two (:func:`background_problems`), which the cartridge draws as
  background tile ``$025`` -- said only where a level's Layer 2 entry names
  that background (``ShinyLevel_BG_<file>``); one pointed at a stock
  background draws that.

The build says them with its problems, and the Source Files rows against
the container that holds the level, the convention every other row the
build reads but will not do as written follows. Qt-free.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from shiny_mushroom import custom_tiles as custom_tiles_model
from shiny_mushroom.header import HEADER_SIZE, field_value
from shiny_mushroom.hexnum import hexnum
from shiny_mushroom.level_graphics import format_lookup, is_compact
from shiny_mushroom.level_pointers import ADDED_BACKGROUND_PREFIX
from shiny_mushroom.level_streams import Cartridge, shape_of
from shiny_mushroom.mwl import LAYER1, LAYER2, Container, MwlError
from shiny_mushroom.objects import (
    LevelObject,
    direct_form_of,
    direct_tile_of,
    parse_objects,
    whole_direct,
)
from smw_tools import custom_tiles
from smw_tools.features import CUSTOM_TILES

if TYPE_CHECKING:
    from shiny_mushroom.project import Project

#: How many tiles a sentence names before it counts the rest.
TILES_SAID = 4


def placed_tiles(obj: LevelObject) -> frozenset[int]:
    """The Map16 tiles a direct-tile record places: its one tile, or every
    tile of the selection it places or repeats -- sixteen a row of the page,
    each row wrapping in its page as the cartridge walks it
    (:func:`smw_tools.custom_tiles.selection_tile`). Empty for any other
    record."""
    if not obj.direct:
        return frozenset()
    base = direct_tile_of(obj)
    form = direct_form_of(obj)
    if form is None or (form.sized and not form.selection_byte):
        return frozenset((base,))
    whole = whole_direct(obj)
    byte = whole.data[5] if form.selection_byte else whole.settings
    width, height = (byte & 0x0F) + 1, (byte >> 4) + 1
    return frozenset(
        custom_tiles.selection_tile(base, column, row)
        for row in range(height)
        for column in range(width)
    )


def conditional_records(objects: Iterable[LevelObject]) -> list[LevelObject]:
    """The direct-tile records carrying Lunar Magic's conditional flag."""
    out = []
    for obj in objects:
        if obj.number not in (
            custom_tiles.DIRECT_LOW_PAGES,
            custom_tiles.DIRECT_HIGH_PAGES,
        ):
            continue
        whole = whole_direct(obj)
        if custom_tiles.is_conditional(obj.number, whole.settings, whole.data[3]):
            out.append(obj)
    return out


def _tiles_said(tiles: Sequence[int]) -> str:
    named = ", ".join(hexnum(tile, 3) for tile in tiles[:TILES_SAID])
    more = len(tiles) - TILES_SAID
    return named + (f" and {more} more" if more > 0 else "")


def tile_problems(
    objects: Iterable[LevelObject],
    container: bytes,
    pages: Iterable[int],
    compact: bool,
) -> list[str]:
    """What ``objects`` -- a level's records, both layers -- place that the
    cartridge holding ``pages`` of ``container`` draws otherwise, in
    sentences: tiles of pages not held, tiles needing the compact layout in
    a level that is not compact, and records with the conditional flag."""
    held = list(objects)
    tiles = sorted({tile for obj in held for tile in placed_tiles(obj)})
    said: list[str] = []
    absent = custom_tiles.absent_tiles(tiles, pages)
    if absent:
        named = sorted({tile >> 8 for tile in absent})
        said.append(
            f"it places tiles of {'page' if len(named) == 1 else 'pages'} "
            + ", ".join(hexnum(page) for page in named)
            + f", which the custom tiles do not hold ({_tiles_said(absent)}): "
            f"they draw and act as tile {hexnum(custom_tiles.ABSENT_TILE, 3)}"
        )
    if not compact:
        shared = custom_tiles.needs_compact(container, tiles)
        if shared:
            said.append(
                f"it places tiles drawing characters $200-$2FF "
                f"({_tiles_said(shared)}), which a level that is not compact "
                f"draws as its own tilemap: name a 4bpp BG2 or BG3 file in its "
                f"graphics to make it compact"
            )
    flagged = conditional_records(held)
    if flagged:
        said.append(
            f"{len(flagged)} direct-tile record{'s' if len(flagged) != 1 else ''} "
            f"carr{'y' if len(flagged) != 1 else 'ies'} Lunar Magic's conditional "
            f"flag, which this cartridge does not act on: the tiles are placed "
            f"always"
        )
    return said


def background_problems(held: Container, pages: Iterable[int]) -> list[str]:
    """What ``held``'s own background draws from a background page the
    cartridge holding ``pages`` does not hold, in a sentence -- nothing for
    a container whose Layer 2 is no background, or one drawn from the stock
    table's two pages alone, which every cartridge has."""
    tiles = held.layer2_tiles() if held.layer2_is_background else None
    if not tiles:
        return []
    kept = set(pages)
    absent = sorted(
        {
            tile
            for tile in tiles
            if tile >> 8 >= custom_tiles.FIRST_BACKGROUND_PAGE and tile >> 8 not in kept
        }
    )
    if not absent:
        return []
    named = sorted({tile >> 8 for tile in absent})
    return [
        f"its background draws from {'page' if len(named) == 1 else 'pages'} "
        + ", ".join(hexnum(page) for page in named)
        + f", which the custom tiles do not hold ({_tiles_said(absent)}): "
        f"they draw as background tile "
        f"{hexnum(custom_tiles.ABSENT_BACKGROUND_TILE, 3)}"
    ]


def container_problems(
    held: Container,
    container: bytes,
    pages: Iterable[int],
    compact: bool,
    cart: Cartridge,
    *,
    own_background: bool = False,
) -> list[str]:
    """:func:`tile_problems` over a level container's Layer 1 stream and an
    object Layer 2 stream, read as ``cart`` reads them -- and, where
    ``own_background`` says a level's Layer 2 entry names the container's
    own paged background (``ShinyLevel_BG_<file>``),
    :func:`background_problems`: a level pointed at a stock background
    draws that, and the file's own is never drawn."""
    payload = held.payload(LAYER1)
    header = payload[:HEADER_SIZE]
    mode = field_value(header, "level_mode") if len(header) == HEADER_SIZE else 0
    objects = parse_objects(payload[HEADER_SIZE:], shape_of(cart, 0, mode, 1))
    if not held.layer2_is_background:
        try:
            layer2 = held.payload(LAYER2)
        except MwlError:
            layer2 = b""
        if len(layer2) > HEADER_SIZE:
            objects += parse_objects(layer2[HEADER_SIZE:], shape_of(cart, 0, mode, 2))
    pages = tuple(pages)
    said = tile_problems(objects, container, pages, compact)
    if own_background:
        said += background_problems(held, pages)
    return said


def level_tile_problems(project: Project) -> dict[Path, tuple[str, ...]]:
    """What each level container the next build assembles places that the
    cartridge draws otherwise (:func:`tile_problems`), by the container's
    path in the base tree -- nothing on a cartridge without the custom tiles,
    where the direct-tile records are left out of the level altogether
    (:func:`shiny_mushroom.build.level_stream_problems`)."""
    from shiny_mushroom.build import features_wanted

    wanted = features_wanted(project)
    if CUSTOM_TILES.id not in wanted:
        return {}
    cart = Cartridge.of(wanted)
    container = project.custom_tiles()
    pages = custom_tiles_model.held_pages(container)
    format_of = format_lookup(project)
    try:
        rows = project.level_graphics()
    except (OSError, ValueError):
        rows = {}
    try:
        layer2 = project.layer2_table().entries
    except (OSError, ValueError):
        layer2 = ()
    out: dict[Path, tuple[str, ...]] = {}
    for level, where in sorted(project.level_map().items()):
        path = where.layer1
        own = (
            level < len(layer2)
            and layer2[level].label == ADDED_BACKGROUND_PREFIX + path.stem
        )
        try:
            held = Container.read(project.source(path).read_bytes())
        except (MwlError, OSError):
            continue
        header = held.payload(LAYER1)[:HEADER_SIZE]
        compact = len(header) == HEADER_SIZE and is_compact(
            header, rows.get(level, b""), format_of
        )
        said = container_problems(
            held, container, pages, compact, cart, own_background=own
        )
        if said:
            # Levels sharing a container share its records; a level that
            # reads them compact and another that does not both count.
            out[path] = tuple(dict.fromkeys((*out.get(path, ()), *said)))
    return out


__all__ = [
    "TILES_SAID",
    "background_problems",
    "conditional_records",
    "container_problems",
    "level_tile_problems",
    "placed_tiles",
    "tile_problems",
]
