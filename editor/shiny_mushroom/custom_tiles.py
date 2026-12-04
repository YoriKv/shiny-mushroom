"""The custom tiles as a document: one Lunar Magic ``.map16`` container, read
overlay-first, edited in memory, saved as the file the config ``incbin``\\ s,
and previewed as byte patches.

**The container is the editable form, and the whole of it is the file.**
``smw/src/SMW/GFX/Map16/CustomTiles.map16`` is what ``Config/CustomTiles.asm``
slices every held page and its acts-like words out of, so a copy in the
overlay *is* the edit -- exactly as a Map16 table's ``.bin`` is
(:mod:`shiny_mushroom.map16`) -- and Lunar Magic's own Map16 editor can open
the same bytes. What the cartridge holds of it, and where in the file that
sits, is :mod:`smw_tools.custom_tiles`; this module adds only what an editor
needs on top: a Map16 tile's eight bytes and its acts-like word read and
written by Map16 number, the acts-like chain spelt out, and the patches that
show a held container over a cartridge image.

**A tile is its Map16 number, ``$0000``-``$7FFF``.** A *custom* tile is one
of pages ``$02``-``$7F`` and has a definition here; every foreground tile,
the stock two pages' included, has an acts-like word here, which for a stock
tile is the identity until somebody sets it. **Which pages the cartridge
holds is the container's to say** (:func:`held_pages`): a page is held once
any tile of it or any word is not the empty default, so editing a tile of a
fresh page is what adds the page.

Qt-free, like every module a document lives in.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

from smw_tools import custom_tiles as held
from smw_tools import map16 as map16_tools
from smw_tools.map16 import DEF_SIZE, EMPTY_TILE, PAGE

if TYPE_CHECKING:
    from shiny_mushroom.addresses import Addresses
    from smw_tools.symbols import SymbolTable

#: Where the container lives, relative to the disassembly's game folder.
CONTAINER = Path(held.CONTAINER)

#: The first custom tile and the end of the foreground: tiles ``$200`` up to
#: ``$7FFF`` are the custom pages', ``$8000`` up the backgrounds'.
FIRST_TILE = held.FIRST_TILE
FIRST_PAGE = held.FIRST_PAGE
FOREGROUND_PAGES = held.FOREGROUND_PAGES
END_TILE = FOREGROUND_PAGES * PAGE

#: The custom pages, ``$02``-``$7F``, in order.
CUSTOM_PAGES = range(FIRST_PAGE, FOREGROUND_PAGES)

#: The background pages: ``$80``-``$81`` the stock background table's, which
#: the Map16 tables hold (``Backgrounds.bin``), and ``$82``-``$FF`` this
#: container's. A background tile here is numbered ``page << 8 | tile``.
BACKGROUND_PAGE = held.BACKGROUND_PAGE
STOCK_BACKGROUND_PAGES = range(BACKGROUND_PAGE, held.FIRST_BACKGROUND_PAGE)
BACKGROUND_PAGES = range(held.FIRST_BACKGROUND_PAGE, held.LAST_PAGE + 1)
FIRST_BACKGROUND_TILE = BACKGROUND_PAGE * PAGE
FIRST_HELD_BACKGROUND_TILE = held.FIRST_BACKGROUND_PAGE * PAGE
END_BACKGROUND_TILE = (held.LAST_PAGE + 1) * PAGE

#: The page directory's label, for a build's symbol file.
DIRECTORY_LABEL = f"{held.NAMESPACE}_{held.LABELS[0]}"

#: What a tile may act like: any foreground tile, which the cartridge chains
#: through where its page is held.
ACTS_LIKE_MAX = END_TILE - 1

#: What a fresh custom tile acts like -- Lunar Magic's default, the cement
#: block -- and what a deleted one goes back to.
ACTS_LIKE_DEFAULT = held.ACTS_LIKE_DEFAULT

#: What a tile of a page the cartridge does not hold draws and acts like.
ABSENT_TILE = held.ABSENT_TILE

#: How many lookups the cartridge makes before acting as the cement block.
ACTS_LIKE_DEPTH = held.ACTS_LIKE_DEPTH

_EMPTY_PAGE = EMPTY_TILE * PAGE
_ACTS_BASE = map16_tools.acts_like_offset(0)


class CustomTilesError(ValueError):
    """A container the wrong size, or a tile no page of it holds."""


def check(container: bytes) -> None:
    """Refuse anything that is not a whole Lunar Magic container."""
    if container[:4] != b"LM16":
        raise CustomTilesError("not a Lunar Magic .map16 container")
    end = map16_tools.acts_like_offset(FOREGROUND_PAGES)
    if len(container) < end:
        raise CustomTilesError(
            f"the container is {len(container):#x} bytes, too short to hold "
            "every foreground page's acts-like words"
        )


def is_custom(tile: int) -> bool:
    """Whether ``tile`` is on a custom page, ``$02``-``$7F`` -- a tile this
    container defines, held by the cartridge or not yet."""
    return FIRST_TILE <= tile < END_TILE


def is_stock(tile: int) -> bool:
    """Whether ``tile`` is on one of the stock two pages -- a tile the Map16
    tables define."""
    return 0 <= tile < FIRST_TILE


def is_stock_background(tile: int) -> bool:
    """Whether ``tile`` is on the stock background table's pages,
    ``$80``-``$81`` -- a background tile the Map16 tables define."""
    return FIRST_BACKGROUND_TILE <= tile < FIRST_HELD_BACKGROUND_TILE


def is_custom_background(tile: int) -> bool:
    """Whether ``tile`` is on a background page ``$82``-``$FF`` -- a
    background tile this container defines."""
    return FIRST_HELD_BACKGROUND_TILE <= tile < END_BACKGROUND_TILE


def is_definable(tile: int) -> bool:
    """Whether this container defines ``tile``: a custom tile or a custom
    background tile."""
    return is_custom(tile) or is_custom_background(tile)


def is_foreground(tile: int) -> bool:
    """Whether ``tile`` is a foreground tile, ``$0000``-``$7FFF`` -- one with
    an acts-like word."""
    return 0 <= tile < END_TILE


def _at(tile: int) -> int:
    if not is_definable(tile):
        raise CustomTilesError(
            f"tile {tile:#06x} is not on a custom page "
            f"({FIRST_TILE:#05x}-{END_TILE - 1:#06x}) or a background page "
            f"({FIRST_HELD_BACKGROUND_TILE:#06x}-{END_BACKGROUND_TILE - 1:#06x})"
        )
    return map16_tools.definitions_offset(tile >> 8) + (tile & 0xFF) * DEF_SIZE


def _acts_at(tile: int) -> int:
    if not is_foreground(tile):
        raise CustomTilesError(
            f"tile {tile:#06x} is not a foreground tile (0x0000-{END_TILE - 1:#06x})"
        )
    return _ACTS_BASE + tile * held.ACTS_LIKE_ENTRY


def definition_of(container: bytes, tile: int) -> bytes:
    """``tile``'s eight bytes: four tilemap words, upper left, lower left,
    upper right, lower right."""
    at = _at(tile)
    return container[at : at + DEF_SIZE]


def word_of(container: bytes, tile: int, quadrant: int) -> int:
    """One of ``tile``'s four words, by storage-order ``quadrant``."""
    at = _at(tile) + quadrant * 2
    return int.from_bytes(container[at : at + 2], "little")


def with_words(container: bytes, words: Mapping[tuple[int, int], int]) -> bytes:
    """The container with ``(tile, quadrant) -> word`` written in."""
    out = bytearray(container)
    for (tile, quadrant), word in words.items():
        at = _at(tile) + quadrant * 2
        out[at : at + 2] = (word & 0xFFFF).to_bytes(2, "little")
    return bytes(out)


def acts_like_of(container: bytes, tile: int) -> int:
    """The tile ``tile`` acts like, as its word says -- not chained. A stock
    tile's word is the identity until somebody sets it."""
    at = _acts_at(tile)
    return int.from_bytes(container[at : at + 2], "little")


def with_acts_like(container: bytes, tile: int, acts: int) -> bytes:
    """The container with ``tile``'s acts-like word replaced."""
    return with_acts_likes(container, {tile: acts})


def with_acts_likes(container: bytes, acts: Mapping[int, int]) -> bytes:
    """The container with ``tile -> acts-like word`` written in: one copy
    however many tiles a selection holds, as :func:`with_words` is."""
    out = bytearray(container)
    for tile, word in acts.items():
        at = _acts_at(tile)
        out[at : at + 2] = (word & 0xFFFF).to_bytes(2, "little")
    return bytes(out)


@lru_cache(maxsize=8)
def held_pages(container: bytes) -> tuple[int, ...]:
    """The pages the cartridge holds for ``container``
    (:func:`smw_tools.custom_tiles.held_pages`) -- asked of the same bytes
    many times over a selection, so remembered for the last few."""
    return held.held_pages(container)


def resolved_acts_like(container: bytes, tile: int) -> int:
    """The tile below ``$200`` ``tile`` finally acts like, chained as the
    cartridge chains it (:func:`smw_tools.custom_tiles.resolve_acts_like`)."""
    return held.resolve_acts_like(container, tile, held_pages(container))


#: Why a chain ended where it did (:attr:`Chain.why`).
LANDED = "landed"
NOT_HELD = "not held"
CYCLE = "cycle"
TOO_LONG = "too long"


@dataclass(frozen=True)
class Chain:
    """An acts-like chain as the cartridge walks it: every word looked up,
    the tile it ends on, and why it ends there."""

    #: The tiles the chain visits, the starting one first.
    steps: tuple[int, ...]
    #: The tile below ``$200`` every collision sees.
    end: int
    why: str

    def said(self) -> str:
        """The chain in words, for the properties panel."""
        path = " -> ".join(f"${tile:03X}" for tile in (*self.steps, self.end))
        if self.why == CYCLE:
            return (
                f"{path}: the chain cycles, so the cartridge stops after "
                f"{ACTS_LIKE_DEPTH} lookups and acts as cement"
            )
        if self.why == TOO_LONG:
            return (
                f"{path}: longer than {ACTS_LIKE_DEPTH} lookups, so the "
                "cartridge acts as cement"
            )
        if self.why == NOT_HELD:
            return (
                f"{path}: a page the cartridge does not hold acts as ${ABSENT_TILE:03X}"
            )
        return path


def acts_like_chain(container: bytes, tile: int) -> Chain:
    """``tile``'s acts-like chain over the pages the cartridge holds for
    ``container`` -- :func:`resolved_acts_like`'s walk with its steps kept,
    so the panel can say where it ends and why. The end is always what
    :func:`resolved_acts_like` answers."""
    pages = set(held_pages(container))
    steps = [tile]
    for _ in range(ACTS_LIKE_DEPTH):
        if tile >> 8 not in pages:
            if tile < FIRST_TILE:
                return Chain(tuple(steps[:-1]), tile, LANDED)
            return Chain(tuple(steps), ABSENT_TILE, NOT_HELD)
        tile = acts_like_of(container, tile)
        if tile < FIRST_TILE:
            return Chain(tuple(steps), tile, LANDED)
        steps.append(tile)
    looped = len(set(steps)) < len(steps)
    return Chain(tuple(steps), ACTS_LIKE_DEFAULT, CYCLE if looped else TOO_LONG)


def page_tiles_defined(container: bytes, page: int) -> int:
    """How many of custom ``page``'s tiles are not Lunar Magic's empty tile
    acting like the cement block -- what a page list says of each page."""
    defs = held.page_definitions(container, page)
    acts = held.page_acts_like(container, page)
    default = ACTS_LIKE_DEFAULT.to_bytes(2, "little")
    return sum(
        1
        for n in range(PAGE)
        if defs[n * DEF_SIZE : (n + 1) * DEF_SIZE] != EMPTY_TILE
        or acts[n * 2 : n * 2 + 2] != default
    )


def background_tiles_defined(container: bytes, page: int) -> int:
    """How many of background ``page``'s tiles are not Lunar Magic's empty
    tile -- what a page list says of a background page, which has no
    acts-like words."""
    defs = held.page_definitions(container, page)
    return sum(
        1 for n in range(PAGE) if defs[n * DEF_SIZE : (n + 1) * DEF_SIZE] != EMPTY_TILE
    )


@lru_cache(maxsize=4)
def background_page_list(
    container: bytes, used: tuple[int, ...] = (), shown: int | None = None
) -> tuple[tuple[int, str], ...]:
    """The background pages a person walks, as ``(page, label)`` rows: the
    stock table's ``$80``-``$81`` first, as one row, then every background
    page the container holds with how many tiles it defines, every page
    ``used`` names -- the level's background's, marked so -- ``shown``, and
    last the next free one, offered as a page to add. :func:`page_list`'s
    counterpart for the background half."""
    stock = STOCK_BACKGROUND_PAGES
    rows = [
        (
            stock.start,
            f"${stock.start:02X}-${stock.stop - 1:02X}  stock background table"
            + (", in this level" if any(page in stock for page in used) else ""),
        )
    ]
    holding = {page for page in held_pages(container) if page in BACKGROUND_PAGES}
    named = holding | {page for page in used if page in BACKGROUND_PAGES}
    if shown is not None and shown in BACKGROUND_PAGES:
        named.add(shown)
    for page in sorted(named):
        count = background_tiles_defined(container, page)
        label = f"${page:02X}  {count} tile{'s' if count != 1 else ''}"
        if page in used:
            label += ", in this level"
        if page not in holding:
            label += ", not held" if page in used else ", empty"
        rows.append((page, label))
    free = next((page for page in BACKGROUND_PAGES if page not in named), None)
    if free is not None:
        rows.append((free, f"Add page ${free:02X}"))
    return tuple(rows)


def next_free_page(container: bytes) -> int | None:
    """The lowest custom page the container does not hold yet -- where a
    new page goes -- or ``None`` with every one held."""
    taken = set(held_pages(container))
    return next((page for page in CUSTOM_PAGES if page not in taken), None)


@lru_cache(maxsize=4)
def page_list(
    container: bytes, used: tuple[int, ...] = (), shown: int | None = None
) -> tuple[tuple[int, str], ...]:
    """The custom pages a person walks, as ``(page, label)`` rows ascending:
    every page the container holds, saying how many tiles it defines; every
    page ``used`` names -- a level's, marked so -- held or not; ``shown``,
    the page on screen, even before anything is on it; and last the next
    free page, offered as a page to add. Remembered for the last few
    readings, since a list box asks after every edit."""
    held = {page for page in held_pages(container) if page in CUSTOM_PAGES}
    named = set(held) | {page for page in used if page in CUSTOM_PAGES}
    if shown is not None and shown in CUSTOM_PAGES:
        named.add(shown)
    rows = []
    for page in sorted(named):
        count = page_tiles_defined(container, page)
        label = f"${page:02X}  {count} tile{'s' if count != 1 else ''}"
        if page in used:
            label += ", in this level"
        if page not in held:
            label += ", not held" if page in used else ", empty"
        rows.append((page, label))
    free = next((page for page in CUSTOM_PAGES if page not in named), None)
    if free is not None:
        rows.append((free, f"Add page ${free:02X}"))
    return tuple(rows)


def changed_tiles(before: bytes, after: bytes) -> frozenset[int]:
    """Which tiles differ between two containers -- a foreground tile by
    definition or by acts-like word, a background tile by definition -- for
    a picture that repaints only those. Pages
    are compared whole first, so an edit of one tile costs one page's walk."""
    changed: set[int] = set()
    for page in BACKGROUND_PAGES:
        if held.page_definitions(before, page) == held.page_definitions(after, page):
            continue
        for low in range(PAGE):
            tile = page << 8 | low
            if definition_of(before, tile) != definition_of(after, tile):
                changed.add(tile)
    for page in range(FOREGROUND_PAGES):
        defs = page >= FIRST_PAGE and held.page_definitions(
            before, page
        ) != held.page_definitions(after, page)
        acts = held.page_acts_like(before, page) != held.page_acts_like(after, page)
        if not defs and not acts:
            continue
        for low in range(PAGE):
            tile = page << 8 | low
            if (defs and definition_of(before, tile) != definition_of(after, tile)) or (
                acts and acts_like_of(before, tile) != acts_like_of(after, tile)
            ):
                changed.add(tile)
    return frozenset(changed)


def used_pages(high: bytes) -> tuple[int, ...]:
    """The custom pages a level tilemap names, ascending, out of its high
    bytes -- a block's page is its high byte."""
    return tuple(
        sorted(page for page in set(high) if FIRST_PAGE <= page < FOREGROUND_PAGES)
    )


def used_background_pages(high: bytes) -> tuple[int, ...]:
    """The background pages a background's high bytes name, ascending --
    each the page less ``$80``."""
    return tuple(sorted(BACKGROUND_PAGE + low for low in set(high)))


def addresses(where: Addresses, symbols: SymbolTable | None = None) -> int | None:
    """Where the page directory sits on ``where``'s cartridge -- out of its
    build's symbol file where there is one, the declaration otherwise -- or
    ``None`` on a cartridge without the feature."""
    if symbols is not None:
        found = symbols.by_name.get(DIRECTORY_LABEL)
        if found is not None:
            return found.addr
    return where.custom_tiles_pages


def page_addresses(
    rom: bytes, where: Addresses, symbols: SymbolTable | None = None
) -> dict[int, tuple[int | None, int | None]]:
    """Where each page ``rom`` holds keeps its definitions and its
    acts-like words, read off the cartridge's own page directory -- ``None``
    for the half a row leaves empty (pages ``$00``-``$01`` hold words only,
    a background page definitions only) -- and empty on a cartridge without
    the feature, or one too short to hold the directory."""
    at = addresses(where, symbols)
    if at is None:
        return {}
    offset = where.offset(at)
    data = rom[offset : offset + held.DIRECTORY_BYTES]
    if len(data) < held.DIRECTORY_BYTES:
        return {}
    rows = held.read_directory(data)
    return {row.page: (row.definitions, row.acts_like) for row in rows if row.held}


def patches(
    container: bytes,
    rom: bytes,
    where: Addresses,
    symbols: SymbolTable | None = None,
) -> dict[int, bytes]:
    """The held container over ``rom``: each page the image's directory
    holds, its definitions and its acts-like words, in place and same-size
    wherever the directory says they are and the image does not already hold
    them. A page the container holds and the image does not has nowhere to
    go until a rebuild (:func:`unpreviewed`). Empty on a cartridge without
    the feature, and a table the image is too short to hold gets no patch:
    that is not a cartridge these addresses mean anything in, and the honest
    answer is nothing rather than a write off its end -- the rule
    :meth:`~shiny_mushroom.map16.Map16Tables.patches` keeps."""
    out: dict[int, bytes] = {}
    for page, (defs_at, acts_at) in page_addresses(rom, where, symbols).items():
        found = []
        if defs_at is not None and page >= FIRST_PAGE:
            found.append((defs_at, held.page_definitions(container, page)))
        if acts_at is not None:
            found.append((acts_at, held.page_acts_like(container, page)))
        for address, data in found:
            offset = where.offset(address)
            if len(rom) < offset + len(data):
                continue
            if rom[offset : offset + len(data)] != data:
                out[offset] = data
    return out


def unpreviewed(
    container: bytes,
    rom: bytes,
    where: Addresses,
    symbols: SymbolTable | None = None,
) -> tuple[int, ...]:
    """The pages ``container`` holds that ``rom``'s directory does not --
    edits no patch can show, since the image has no room for them until the
    next build lays the pages out. Empty on a cartridge without the
    feature, where nothing is previewed at all."""
    rows = page_addresses(rom, where, symbols)
    if not rows:
        return ()
    return tuple(page for page in held_pages(container) if page not in rows)


def is_empty_page(container: bytes, page: int) -> bool:
    """Whether custom ``page``'s definitions are all the empty tile."""
    return held.page_definitions(container, page) == _EMPTY_PAGE


__all__ = [
    "ABSENT_TILE",
    "BACKGROUND_PAGE",
    "BACKGROUND_PAGES",
    "END_BACKGROUND_TILE",
    "FIRST_BACKGROUND_TILE",
    "FIRST_HELD_BACKGROUND_TILE",
    "STOCK_BACKGROUND_PAGES",
    "background_page_list",
    "background_tiles_defined",
    "is_custom_background",
    "is_definable",
    "is_stock_background",
    "used_background_pages",
    "ACTS_LIKE_DEFAULT",
    "ACTS_LIKE_DEPTH",
    "ACTS_LIKE_MAX",
    "CONTAINER",
    "CUSTOM_PAGES",
    "CYCLE",
    "DIRECTORY_LABEL",
    "END_TILE",
    "FIRST_PAGE",
    "FIRST_TILE",
    "FOREGROUND_PAGES",
    "LANDED",
    "NOT_HELD",
    "TOO_LONG",
    "Chain",
    "CustomTilesError",
    "acts_like_chain",
    "acts_like_of",
    "addresses",
    "changed_tiles",
    "check",
    "definition_of",
    "held_pages",
    "is_custom",
    "is_empty_page",
    "is_foreground",
    "is_stock",
    "next_free_page",
    "page_addresses",
    "page_list",
    "page_tiles_defined",
    "patches",
    "resolved_acts_like",
    "unpreviewed",
    "used_pages",
    "with_acts_like",
    "with_acts_likes",
    "with_words",
    "word_of",
]
