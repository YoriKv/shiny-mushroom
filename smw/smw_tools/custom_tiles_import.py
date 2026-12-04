"""A Lunar Magic hack's Map16, as this cartridge's own.

:mod:`smw_tools.lunar_magic_map16` reads what a hack's ROM holds; this turns
that into the two stores a project keeps Map16 in, so an import is one call
and two writes:

- **The container** (:data:`smw_tools.custom_tiles.CONTAINER`): pages
  ``$02``-``$7F`` -- definitions and acts-like words, by Lunar Magic's own
  numbers -- the acts-like words of pages ``$00``-``$01``, and background
  pages ``$80``-``$FF``. Its copies of pages ``$00``-``$01``, the fifteen
  tileset views and the pipe tables are derived from the tables below, as
  :func:`smw_tools.custom_tiles.shipped_container` derives them, so Lunar
  Magic still opens the file.
- **The stock tables** (``GFX/Map16/*.bin``): the hack's pages
  ``$00``-``$01``, which Lunar Magic edits in place in the shared and
  tileset tables, written back tile by tile through
  :func:`smw_tools.map16.table_offset`, and background pages ``$80``-``$81``
  into ``Backgrounds.bin``.

Which pages the cartridge then holds is :func:`smw_tools.custom_tiles.held_pages`
of the container, and the fragment the build reads is generated from that.

Background pages ``$82`` up land in the container's background half, and the
cartridge holds every one of them that is not empty, as it holds a
foreground page.

**What is not carried, and says so** (:attr:`Conversion.notes`): a per-tileset
page 2 whose fifteen copies differ (one that agrees is flattened), the
pipe-colour tables, and whatever Lunar Magic's reader itself could not read.
A block's *code* (a GPS or block-tool routine) is never Map16 data, and an
acts-like word is carried without it.

Pure: bytes in, bytes out, nothing read from disk.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace

from . import custom_tiles, map16
from .lunar_magic_map16 import Map16, Page

#: The tileset page 2's tileset count: one copy per FG/BG tileset.
_TILESETS = len(map16.TILESET_TABLES)

#: The background pages the stock table holds, and where the container's
#: background half starts.
_STOCK_BACKGROUND_PAGES = (0x80, 0x81)
_LAST_STOCK_BG = _STOCK_BACKGROUND_PAGES[-1]
#: Every page a container numbers, foreground and background.
_PAGES = 0x100
_EMPTY_PAGE = map16.EMPTY_TILE * map16.PAGE
PAGE_BYTES = custom_tiles.PAGE_DEFINITION_BYTES
BACKGROUND_HALF = (
    map16.definitions_offset(0) + custom_tiles.FOREGROUND_PAGES * PAGE_BYTES
)


@dataclass(frozen=True)
class Conversion:
    """A hack's Map16 in this cartridge's two stores."""

    #: The project's whole ``.map16`` container.
    container: bytes
    #: Every stock table by name (``map16.TABLES``' keys), the hack's edits in.
    tables: dict[str, bytes]
    #: The tables whose bytes differ from the ones handed in.
    changed_tables: frozenset[str]
    #: The pages the cartridge holds for :attr:`container`.
    pages: tuple[int, ...]
    #: What was not carried, or was carried only in part, and why.
    notes: tuple[str, ...]


def _page_definitions(page: Page) -> bytes:
    """A page's 256 definitions: the tiles the ROM stores, then Lunar
    Magic's empty tile for the rest."""
    stored = page.definitions[:PAGE_BYTES]
    missing = PAGE_BYTES - len(stored)
    return stored + map16.EMPTY_TILE * (missing // map16.DEF_SIZE)


def _words(words: tuple[int, ...]) -> bytes:
    return b"".join((word & 0xFFFF).to_bytes(2, "little") for word in words)


def _low_pages(hack: Map16, tables: dict[str, bytes], notes: list[str]) -> None:
    """Write the hack's pages ``$00``-``$01`` into ``tables``, every tileset's
    view through :func:`map16.table_offset`. Two tilesets that share a table
    agree by construction; a ROM where they do not keeps the first and says
    so."""
    written: dict[tuple[str, int], bytes] = {}
    out = {name: bytearray(blob) for name, blob in tables.items()}
    disagree = 0
    for page in hack.tileset_pages:
        if page.number > 1 or page.tileset is None:
            continue
        for index in range(page.stored):
            tile = page.number << 8 | index
            raw = page.definitions[
                index * map16.DEF_SIZE : (index + 1) * map16.DEF_SIZE
            ]
            name, offset = map16.table_offset(tile, page.tileset)
            # The pipe colour a horizontal level swaps in is not a page: the
            # reader returns GreenPipes there, which is the table itself.
            key = (name, offset)
            if key in written:
                disagree += written[key] != raw
                continue
            written[key] = raw
            out[name][offset : offset + map16.DEF_SIZE] = raw
    if disagree:
        notes.append(
            f"{disagree} stock-page tile copies disagree between tilesets that "
            "share a table; the first tileset's are kept"
        )
    tables.update({name: bytes(blob) for name, blob in out.items()})


def _tileset_page_2(hack: Map16, notes: list[str]) -> Page | None:
    """The per-tileset page 2 as one flat page where all fifteen copies agree,
    else ``None`` and a note."""
    copies = [
        page for page in hack.tileset_pages if page.number == custom_tiles.FIRST_PAGE
    ]
    if not copies:
        return None
    if len(copies) == _TILESETS and len({page.definitions for page in copies}) == 1:
        notes.append("page $02 is per tileset and every copy agrees: flattened")
        return copies[0]
    notes.append(
        "page $02 is per tileset and the copies differ: not carried -- this "
        "cartridge holds page $02 once for every tileset"
    )
    return None


def _bounded(hack: Map16, notes: list[str]) -> Map16:
    """``hack`` with only the pages the container has a place for: flat
    foreground pages ``$02``-``$7F``, acts-like words of ``$00``-``$7F`` in
    a whole table of 256, background pages ``$80``-``$FF``. Anything else --
    a :class:`Map16` built by hand, or a reader that numbers more -- is left
    out and said, so nothing is written past its page's place."""
    foreground = tuple(
        page
        for page in hack.foreground
        if custom_tiles.FIRST_PAGE <= page.number < custom_tiles.FOREGROUND_PAGES
    )
    background = tuple(
        page
        for page in hack.background
        if custom_tiles.BACKGROUND_PAGE <= page.number < _PAGES
    )
    acts = {
        page: words
        for page, words in hack.acts_like.items()
        if 0 <= page < custom_tiles.FOREGROUND_PAGES and len(words) == map16.PAGE
    }
    dropped = sorted(
        {page.number for page in hack.foreground if page not in foreground}
        | {page.number for page in hack.background if page not in background}
        | {page for page in hack.acts_like if page not in acts}
    )
    if dropped:
        notes.append(
            f"{len(dropped)} pages have no place in a Map16 container and are "
            f"not carried: " + ", ".join(f"${page:02X}" for page in dropped)
        )
    return replace(hack, foreground=foreground, background=background, acts_like=acts)


def from_lunar_magic(hack: Map16, tables: Mapping[str, bytes]) -> Conversion:
    """``hack``'s Map16 over the stock ``tables``.

    The disassembly's own tables, not a project's: Lunar Magic stores every
    tile of pages ``$00``-``$01``, so the hack's tables come out whole, and
    what differs from the stock ones is what the hack changed, for an
    importer to weigh against a project's own edits.

    Every page ``$02``-``$7F`` and every background page is the hack's: one
    it stores comes in, one it does not is Lunar Magic's empty tile and
    default word, as a fresh container has it. Tiles past a page's stored
    end are the empty tile (Lunar Magic's cartridge draws whatever follows
    the block there). The acts-like words of every page the hack has a table
    for come in whole, pages ``$00``-``$01`` included."""
    notes = list(hack.notes)
    hack = _bounded(hack, notes)
    new_tables = dict(tables)
    _low_pages(hack, new_tables, notes)
    for page in hack.background:
        if page.number in _STOCK_BACKGROUND_PAGES:
            at = (page.number - _STOCK_BACKGROUND_PAGES[0]) * PAGE_BYTES
            blob = bytearray(new_tables["Backgrounds"])
            data = _page_definitions(page)
            blob[at : at + len(data)] = data
            new_tables["Backgrounds"] = bytes(blob)

    # Every page past the stock ones starts as Lunar Magic leaves it.
    out = bytearray(custom_tiles.shipped_container(new_tables))
    flat = {page.number: page for page in hack.foreground}
    if hack.tileset_page_2:
        page_2 = _tileset_page_2(hack, notes)
        if page_2 is not None:
            flat[custom_tiles.FIRST_PAGE] = page_2
    for number, page in flat.items():
        at = map16.definitions_offset(number)
        out[at : at + PAGE_BYTES] = _page_definitions(page)
    for number, words in hack.acts_like.items():
        at = map16.acts_like_offset(number)
        out[at : at + custom_tiles.PAGE_ACTS_LIKE_BYTES] = _words(words)

    kept = [page for page in hack.background if page.number > _LAST_STOCK_BG]
    for page in kept:
        at = (
            BACKGROUND_HALF + (page.number - custom_tiles.BACKGROUND_PAGE) * PAGE_BYTES
        )
        out[at : at + PAGE_BYTES] = _page_definitions(page)
    notes.append(
        "the pipe-colour tables (VariableColorPipes, YellowPipes, PurplePipes) "
        "are not read from the hack and stay the project's"
    )
    result = bytes(out)
    changed = frozenset(
        name for name in new_tables if new_tables[name] != tables.get(name)
    )
    return Conversion(
        container=result,
        tables=new_tables,
        changed_tables=changed,
        pages=custom_tiles.held_pages(result),
        notes=tuple(notes),
    )
