"""The custom tiles: Map16 pages past the stock two, and the objects that place them.

The stock game defines 512 Map16 tiles, pages ``$00`` and ``$01``, resolved
per tileset at level load. Lunar Magic adds pages ``$02``-``$7F`` as one flat
table -- a tile there is the same block in every level -- with a two-byte
*acts-like* word per tile naming the tile it borrows interaction from, and
four standard objects that put such tiles into a level: ``22`` and ``23``
place one page-0 or page-1 tile over a rectangle, ``27`` and ``29`` a tile or
a rectangle of consecutive tiles off any page. The ``custom-tiles`` feature
(``Config/CustomTiles.asm``, ``Config/CustomTilesBank.asm``) gives this
cartridge the same, by Lunar Magic's own tile numbers.

**One store.** Every page a project owns is in one Lunar Magic ``.map16``
container, :data:`CONTAINER`, at the offsets the format fixes: definitions of
pages ``$00``-``$7F`` from ``$B0``, background pages ``$80``-``$FF`` from
``$400B0``, acts-like words of every foreground page from ``$800B0``. Which
pages the cartridge *holds* is derived from it (:func:`held_pages`), and the
one fragment the build reads, :data:`HELD_PAGES_FRAGMENT`, is generated from
that (:func:`held_pages_fragment`). Pages ``$00``-``$01`` keep their
definitions in the stock ``.bin`` tables; the container's copies of them are
derived, and only their acts-like words are the container's own.

**Where the pages go.** The cartridge reads a page through the page
directory -- :data:`DIRECTORY_ROWS` rows of :data:`DIRECTORY_ROW_BYTES` at a
declared address in the reserved run, the ``custom_tiles_pages`` role -- and
the pages themselves pack into the custom tiles' banks, which sit above the
music banks and declare no address: :func:`pack` is the packing's own
arithmetic and :func:`banks_needed` how far it reaches; where the run starts
and the cartridge that holds it are :mod:`smw_tools.growable_banks`, which
answers for all the growable runs at once.

This module is the shared vocabulary: the container's layout, the held
pages, the fragment's grammar, the packing, the acts-like chain, and the
grammar of the object records -- which the editor's parser and the
cartridge's routines have to agree on byte for byte.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from . import map16, rle
from .asm_defines import define
from .packing import lay_out


class CustomTilesError(ValueError):
    """A page, a fragment or a packing the cartridge cannot hold."""


# -- the pages ---------------------------------------------------------------

#: The first page past the stock two, and the pages every cartridge with the
#: feature holds from it: ``$02``-``$05``, whatever the container says.
FIRST_PAGE = define("Define_SMW_CustomTiles_FirstPage")
PAGES = define("Define_SMW_CustomTiles_Pages")
ALWAYS_HELD: tuple[int, ...] = tuple(range(FIRST_PAGE, FIRST_PAGE + PAGES))

#: The first background page: foreground tiles are ``$0000``-``$7FFF``.
BACKGROUND_PAGE = define("Define_SMW_CustomTiles_BackgroundPage")
FOREGROUND_PAGES = BACKGROUND_PAGE

#: The first background page the cartridge may hold: ``$80``-``$81`` are the
#: stock background table, which every cartridge has, and the pages from
#: here to ``$FF`` are held or not as the foreground's are.
FIRST_BACKGROUND_PAGE = define("Define_SMW_CustomTiles_FirstBackgroundPage")
LAST_PAGE = 0xFF

#: What a background tile on a page not held draws: background tile
#: ``$025``, the stock load's fill.
ABSENT_BACKGROUND_TILE = define("Define_SMW_CustomTiles_AbsentBackgroundTile")

#: The bank bit a Layer 2 pointer sets to name a paged background: the
#: data's own bank with its top bit set, where ``$FF`` is the stock
#: background and a bank below this a stream of objects.
PAGED_BACKGROUND_BANK = define("Define_SMW_CustomTiles_PagedBackgroundBank")

#: The first custom tile: tiles from here to ``$7FFF`` are the custom
#: pages', each held or not.
FIRST_TILE = FIRST_PAGE * map16.PAGE

#: Bytes per acts-like entry: one 16-bit tile number.
ACTS_LIKE_ENTRY = 2

#: What one page comes to on the cartridge: its definitions, and its
#: acts-like words.
PAGE_DEFINITION_BYTES = define("Define_SMW_CustomTiles_PageDefinitionBytes")
PAGE_ACTS_LIKE_BYTES = define("Define_SMW_CustomTiles_PageActsLikeBytes")


#: What a fresh custom tile acts like: Lunar Magic's own default for one,
#: the cement block -- and what a chain that has not landed after
#: :data:`ACTS_LIKE_DEPTH` lookups acts like.
ACTS_LIKE_DEFAULT = define("Define_SMW_CustomTiles_ActsLikeDefault")

#: How many acts-like lookups the cartridge makes before giving up: a custom
#: tile may act like another custom tile, and a cycle would otherwise never
#: end. Eight covers every chain in the five Lunar Magic hacks measured, the
#: longest of which is five.
ACTS_LIKE_DEPTH = define("Define_SMW_CustomTiles_ActsLikeDepth")

#: What a tile on a page the cartridge does not hold draws and acts like: the
#: stock empty tile.
ABSENT_TILE = define("Define_SMW_CustomTiles_AbsentTile")

#: The page directory at the head of the block in the reserved run: a row a
#: page, ``$00``-``$FF`` -- the definitions' long address, a zero byte, the
#: acts-like words' long address, a zero byte -- and zeroes for a page not
#: held.
DIRECTORY_ROWS = define("Define_SMW_CustomTiles_DirectoryRows")
DIRECTORY_ROW_BYTES = define("Define_SMW_CustomTiles_DirectoryRowBytes")
DIRECTORY_BYTES = DIRECTORY_ROWS * DIRECTORY_ROW_BYTES

#: Where the container is, relative to the game folder, and the fragment
#: naming the pages held.
CONTAINER = "GFX/Map16/CustomTiles.map16"
HELD_PAGES_FRAGMENT = "GFX/Map16/held-pages.asm"

#: The one table the feature declares: the page directory.
ROLES = ("custom_tiles_pages",)
LABELS = ("Pages",)
NAMESPACE = "SMW_CustomTiles"

#: The custom tiles' banks: the defines that name the first and the count.
BANK_DEFINE = "Define_SMW_CustomTilesBank"
COUNT_DEFINE = "Define_SMW_CustomTilesBankCount"

#: Where a bank's run starts past its RATS tag, and its last byte -- which is
#: never packed into, as the graphics banks' is not.
BANK_RUN = 0x8008
BANK_END = 0xFFFF

def _check_page(page: int, low: int = 0, high: int = FOREGROUND_PAGES) -> None:
    if not low <= page < high:
        raise CustomTilesError(
            f"no page {page:#04x} here: pages run ${low:02X}-${high - 1:02X}"
        )


def page_definitions(container: bytes, page: int) -> bytes:
    """``page``'s 256 definitions, eight bytes a tile -- a foreground page,
    or a background page ``$80``-``$FF``."""
    _check_page(page, high=LAST_PAGE + 1)
    at = map16.definitions_offset(page)
    return container[at : at + PAGE_DEFINITION_BYTES]


def page_acts_like(container: bytes, page: int) -> bytes:
    """Foreground ``page``'s 256 acts-like words, two bytes a tile."""
    _check_page(page)
    at = map16.acts_like_offset(page)
    return container[at : at + PAGE_ACTS_LIKE_BYTES]


def acts_like_word(container: bytes, tile: int) -> int:
    """The acts-like word foreground ``tile`` holds, unchained."""
    _check_page(tile >> 8)
    at = map16.acts_like_offset(0) + tile * ACTS_LIKE_ENTRY
    return int.from_bytes(container[at : at + 2], "little")


def _default_acts(page: int) -> bytes:
    """What a page's acts-like words are when nobody has set them: the
    identity on pages ``$00``-``$01``, the cement block above."""
    if page < FIRST_PAGE:
        first = page * map16.PAGE
        return b"".join((first + n).to_bytes(2, "little") for n in range(map16.PAGE))
    return ACTS_LIKE_DEFAULT.to_bytes(2, "little") * map16.PAGE


def is_default_page(container: bytes, page: int) -> bool:
    """Whether ``page`` is what Lunar Magic leaves it: every tile its empty
    tile and every acts-like word its default. Pages ``$00``-``$01`` are
    asked about their acts-like words only -- their definitions are the
    stock tables' -- and a background page about its definitions only, since
    it has no acts-like words."""
    if page >= BACKGROUND_PAGE:
        return page_definitions(container, page) == map16.EMPTY_TILE * map16.PAGE
    if page_acts_like(container, page) != _default_acts(page):
        return False
    if page < FIRST_PAGE:
        return True
    return page_definitions(container, page) == map16.EMPTY_TILE * map16.PAGE


def holdable(page: int) -> bool:
    """Whether the cartridge can hold ``page``: any foreground page, and a
    background page past the stock table's two."""
    return 0 <= page < FOREGROUND_PAGES or FIRST_BACKGROUND_PAGE <= page <= LAST_PAGE


def held_pages(container: bytes) -> tuple[int, ...]:
    """The pages the cartridge holds for ``container``, ascending: pages
    ``$02``-``$05`` always, every other page it can hold that is not
    :func:`is_default_page` -- foreground pages and background pages
    ``$82``-``$FF`` alike -- and page ``$00`` or ``$01`` where its acts-like
    words are not the identity."""
    return tuple(
        page
        for page in range(LAST_PAGE + 1)
        if holdable(page)
        and (page in ALWAYS_HELD or not is_default_page(container, page))
    )


def background_pages(pages: Iterable[int]) -> tuple[int, ...]:
    """The background pages among ``pages``."""
    return tuple(page for page in pages if page >= BACKGROUND_PAGE)


def foreground_pages(pages: Iterable[int]) -> tuple[int, ...]:
    """The foreground pages among ``pages``."""
    return tuple(page for page in pages if page < BACKGROUND_PAGE)


# -- the paged background ----------------------------------------------------

#: A paged background's shape: Lunar Magic's, two halves of sixteen columns
#: by thirty-two rows -- five deeper than the stock background's
#: twenty-seven, the whole height of the stock tilemap -- in the stock
#: tilemap's order, the left half's rows, then the right half's.
BACKGROUND_COLUMNS = 16
BACKGROUND_ROWS = 32
BACKGROUND_HALVES = 2
BACKGROUND_TILES = BACKGROUND_COLUMNS * BACKGROUND_ROWS * BACKGROUND_HALVES


def paged_background(tiles: Sequence[int]) -> bytes:
    """The cartridge's form of a background drawn from any background page:
    two planes of :data:`BACKGROUND_TILES` bytes, each in the stock
    background's LC_RLE1 and ending in its ``$FF $FF`` -- every tile's low
    byte, then every tile's page less ``$80`` -- which
    ``SMW_CustomTiles_Layer2`` decodes into the two tilemap buffers.
    ``tiles`` are numbered ``page << 8 | low``, pages ``$80``-``$FF``."""
    if len(tiles) != BACKGROUND_TILES:
        raise CustomTilesError(
            f"a background is {BACKGROUND_TILES} tiles, not {len(tiles)}"
        )
    for tile in tiles:
        if not BACKGROUND_PAGE <= tile >> 8 <= LAST_PAGE:
            raise CustomTilesError(f"tile {tile:#06x} is on no background page")
    low = bytes(tile & 0xFF for tile in tiles)
    high = bytes((tile >> 8) - BACKGROUND_PAGE for tile in tiles)
    blob = rle.compress(low, rle.Variant.RLE1, smallest=True)
    blob += rle.compress(high, rle.Variant.RLE1, smallest=True)
    return blob


def read_paged_background(blob: bytes) -> tuple[int, ...]:
    """The tiles a paged background holds, as :func:`paged_background` took
    them -- or :class:`CustomTilesError` for a blob that is not one."""
    try:
        low, used = rle.decompress(blob, rle.Variant.RLE1)
        high, _ = rle.decompress(blob[used:], rle.Variant.RLE1)
    except rle.CorruptStream as error:
        raise CustomTilesError(f"not a paged background: {error}") from error
    if len(low) < BACKGROUND_TILES or len(high) < BACKGROUND_TILES:
        raise CustomTilesError("a paged background's plane is short")
    return tuple(
        (BACKGROUND_PAGE + high[n]) << 8 | low[n] for n in range(BACKGROUND_TILES)
    )


# -- the fragment ------------------------------------------------------------

_PAGE_LINE = re.compile(r"^\s*%SMW_CustomTilesPage\(\s*([0-9A-Fa-f]{2})\s*\)")

_FRAGMENT_HEAD = """\
; The Map16 pages the cartridge holds under the custom tiles: one
; %SMW_CustomTilesPage(xx) a page, ascending, xx the page in two hex digits.
; A foreground page $02-$7F holds its 256 definitions and 256 acts-like
; words, both out of GFX/Map16/CustomTiles.map16 at the offsets Lunar
; Magic's format fixes; page $00 or $01 holds only its acts-like words, its
; definitions being the stock tables; a background page $82-$FF holds its
; 256 definitions, pages $80-$81 being the stock background table. Pages
; $02-$05 are always held. Read
; three times under !Define_SMW_CustomTiles: once by Config/CustomTiles.asm
; to declare the pages, twice by Config/CustomTilesBank.asm to emit them.
;
; The editor regenerates this file from the project's container: a page is
; held when any of its tiles or acts-like words is not the empty default.
"""


def check_pages(pages: Iterable[int]) -> tuple[int, ...]:
    """``pages`` as the fragment may name them, or :class:`CustomTilesError`:
    foreground pages and background pages ``$82``-``$FF``, each once, the
    always-held four among them."""
    out = tuple(pages)
    for page in out:
        if not holdable(page):
            raise CustomTilesError(
                f"no page {page:#04x} is held: pages run $00-$7F and "
                f"${FIRST_BACKGROUND_PAGE:02X}-${LAST_PAGE:02X}, $80-$81 being "
                "the stock background table"
            )
    if list(out) != sorted(set(out)):
        raise CustomTilesError("the held pages are named out of order or twice")
    missing = [page for page in ALWAYS_HELD if page not in out]
    if missing:
        raise CustomTilesError(
            "every cartridge with the custom tiles holds pages "
            f"${ALWAYS_HELD[0]:02X}-${ALWAYS_HELD[-1]:02X}"
        )
    return out


def held_pages_fragment(pages: Iterable[int]) -> str:
    """The text of :data:`HELD_PAGES_FRAGMENT` naming ``pages``."""
    lines = [f"%SMW_CustomTilesPage({page:02X})" for page in check_pages(pages)]
    return _FRAGMENT_HEAD + "\n".join(lines) + "\n"


def parse_held_pages(text: str) -> tuple[int, ...]:
    """The pages a fragment's text names, in its order -- refused as the
    assembler refuses them."""
    pages = []
    for line in text.splitlines():
        found = _PAGE_LINE.match(line)
        if found:
            pages.append(int(found.group(1), 16))
    return check_pages(pages)


# -- the packing -------------------------------------------------------------

#: The two kinds of block a page packs as.
DEFINITIONS = "definitions"
ACTS_LIKE = "acts-like"


@dataclass(frozen=True)
class Block:
    """One page's definitions or acts-like words, where the packing put it."""

    page: int
    kind: str
    #: Which custom tiles bank, from the first, and its 24-bit address.
    bank: int
    address: int
    size: int

    @property
    def label(self) -> str:
        """The label the assembler gives the block."""
        name = "Page" if self.kind == DEFINITIONS else "ActsLike"
        return f"{NAMESPACE}_{name}{self.page:02X}"


@dataclass(frozen=True)
class _Run:
    start: int
    end: int


def _blocks(pages: Sequence[int]) -> list[tuple[int, str, int]]:
    """The blocks of ``pages`` in the order the placement emits them: every
    definitions block from page ``$02`` up, the background pages' after the
    foreground's, then every foreground page's acts-like block."""
    out = [
        (page, DEFINITIONS, PAGE_DEFINITION_BYTES)
        for page in pages
        if page >= FIRST_PAGE
    ]
    out += [
        (page, ACTS_LIKE, PAGE_ACTS_LIKE_BYTES)
        for page in pages
        if page < BACKGROUND_PAGE
    ]
    return out


def _runs(first: int, banks: int) -> list[_Run]:
    return [
        _Run(((first + n) << 16) | BANK_RUN, ((first + n) << 16) | BANK_END)
        for n in range(banks)
    ]


def banks_needed(pages: Iterable[int]) -> int:
    """How many custom tiles banks ``pages`` pack into -- the count the
    config works out for itself when no build names one."""
    blocks = _blocks(check_pages(pages))
    banks = 1
    cursor = BANK_RUN
    for _page, _kind, size in blocks:
        if cursor + size > BANK_END:
            banks += 1
            cursor = BANK_RUN
        cursor += size
    return banks


def pack(
    pages: Iterable[int], first: int, banks: int | None = None
) -> tuple[Block, ...]:
    """Where every block of ``pages`` lands in the custom tiles banks from
    bank ``first``, as ``%SMW_CustomTilesFit`` lays them: in the placement's
    order, each moved to the next bank's head where what is left of one
    would not hold it, no bank's last byte packed into. ``banks`` is the
    count reserved, by default :func:`banks_needed`; too few is refused."""
    held = check_pages(pages)
    needed = banks_needed(held)
    if banks is None:
        banks = needed
    if banks < needed:
        raise CustomTilesError(
            f"{len(held)} held pages need {needed} custom tiles banks, not {banks}"
        )
    runs = _runs(first, banks)
    layout = lay_out(_blocks(held), lambda block: block[2], runs)
    return tuple(
        Block(page, kind, slot.run, slot.address, size)
        for slot in layout.placed
        for page, kind, size in (slot.item,)
    )


def directory(blocks: Iterable[Block]) -> bytes:
    """The page directory the cartridge assembles for ``blocks``."""
    rows = bytearray(DIRECTORY_BYTES)
    for block in blocks:
        at = block.page * DIRECTORY_ROW_BYTES + (0 if block.kind == DEFINITIONS else 4)
        rows[at : at + 3] = block.address.to_bytes(3, "little")
    return bytes(rows)


@dataclass(frozen=True)
class DirectoryRow:
    """One page's row of the directory: where its definitions and its
    acts-like words are, ``None`` where the cartridge holds none."""

    page: int
    definitions: int | None
    acts_like: int | None

    @property
    def held(self) -> bool:
        return self.definitions is not None or self.acts_like is not None


def read_directory(data: bytes) -> tuple[DirectoryRow, ...]:
    """The rows of a directory read off a cartridge, :data:`DIRECTORY_BYTES`
    from its label."""
    if len(data) < DIRECTORY_BYTES:
        raise CustomTilesError(
            f"a page directory is {DIRECTORY_BYTES:#x} bytes, not {len(data):#x}"
        )
    rows = []
    for page in range(DIRECTORY_ROWS):
        at = page * DIRECTORY_ROW_BYTES
        defs = int.from_bytes(data[at : at + 3], "little")
        acts = int.from_bytes(data[at + 4 : at + 7], "little")
        rows.append(DirectoryRow(page, defs or None, acts or None))
    return tuple(rows)


# -- the banks ---------------------------------------------------------------


def bank_count_define(banks: int) -> tuple[str, str]:
    """The ``--define`` pair that reserves ``banks`` custom tiles banks -- more
    than the pages need, which a build may ask for; the config refuses fewer."""
    if banks < 1:
        raise CustomTilesError("the custom tiles need at least one bank")
    return (COUNT_DEFINE, str(banks))


# -- the acts-like chain -----------------------------------------------------


def resolve_acts_like(
    words: Mapping[int, Sequence[int]] | bytes, tile: int, pages: Iterable[int] = ()
) -> int:
    """The tile below ``$200`` foreground ``tile`` acts like, chained as the
    cartridge chains it: looked up once -- a tile of pages ``$00``-``$01``
    too, where its page is held -- and again while the word found is
    ``$200`` or above. A tile of a page not held acts like itself below
    ``$200`` and like :data:`ABSENT_TILE` above it; a chain that has not
    landed after :data:`ACTS_LIKE_DEPTH` lookups acts like
    :data:`ACTS_LIKE_DEFAULT`.

    ``words`` is a container, read for ``pages`` -- by default
    :func:`held_pages` of it, whose background pages have no words -- or
    page -> 256 words."""
    if isinstance(words, bytes | bytearray):
        container = bytes(words)
        held = tuple(pages) or held_pages(container)
        table: Mapping[int, Sequence[int]] = {
            page: [
                int.from_bytes(raw[n : n + 2], "little")
                for raw in (page_acts_like(container, page),)
                for n in range(0, PAGE_ACTS_LIKE_BYTES, 2)
            ]
            for page in foreground_pages(held)
        }
    else:
        table = words
    for _ in range(ACTS_LIKE_DEPTH):
        found = table.get(tile >> 8)
        if found is None:
            return tile if tile < FIRST_TILE else ABSENT_TILE
        tile = found[tile & 0xFF]
        if tile < FIRST_TILE:
            return tile
    return ACTS_LIKE_DEFAULT


# -- what the build refuses --------------------------------------------------

#: The characters a tile may name only in a compact level: in every other
#: layout VRAM there holds the Layer 1 and Layer 2 tilemaps, so such a tile
#: draws tilemap words as graphics (``docs/smw/compact-levels.md``).
SHARED_CHARACTERS = range(0x200, 0x300)


def absent_tiles(tiles: Iterable[int], pages: Iterable[int]) -> tuple[int, ...]:
    """The tiles of ``tiles`` on a page past ``$01`` that ``pages`` does not
    hold, ascending: a level placing one is refused, since the cartridge
    draws it as :data:`ABSENT_TILE` where Lunar Magic's draws whatever is in
    low RAM."""
    held = set(pages)
    return tuple(sorted({t for t in tiles if t >= FIRST_TILE and (t >> 8) not in held}))


def characters(definition: bytes) -> tuple[int, int, int, int]:
    """The four characters a tile's eight bytes name, ten bits each."""
    return tuple(  # type: ignore[return-value]
        int.from_bytes(definition[n : n + 2], "little") & 0x3FF for n in range(0, 8, 2)
    )


def needs_compact(container: bytes, tiles: Iterable[int]) -> tuple[int, ...]:
    """The tiles of ``tiles`` on a held page whose definition names a
    character in :data:`SHARED_CHARACTERS`, ascending: a level placing one
    must be compact, and the build refuses one that is not."""
    held = set(held_pages(container))
    out = set()
    for tile in tiles:
        page = tile >> 8
        if tile < FIRST_TILE or page not in held or page >= FOREGROUND_PAGES:
            continue
        at = map16.definitions_offset(page) + (tile & 0xFF) * map16.DEF_SIZE
        if any(c in SHARED_CHARACTERS for c in characters(container[at : at + 8])):
            out.add(tile)
    return tuple(sorted(out))


def is_conditional(number: int, settings: int, byte3: int) -> bool:
    """Whether a direct-tile record carries Lunar Magic's conditional flag,
    which this cartridge reads past and does not act on -- so the build
    refuses a level carrying one rather than placing tiles the level meant
    only sometimes."""
    if number not in (DIRECT_LOW_PAGES, DIRECT_HIGH_PAGES):
        return False
    return form_of(byte3).code == CONDITIONAL_FORM and bool(settings & CONDITIONAL_BIT)


# -- the container the tree ships ---------------------------------------------


def shipped_container(tables: dict[str, bytes]) -> bytes:
    """The container the tree ships: the stock tables on pages 0 and 1, the
    custom pages empty, and every acts-like word Lunar Magic's default.

    :func:`map16.pack` parks PAL rev 1's castle table on page 2, where Lunar
    Magic's own export of the vanilla cartridge keeps it; here page 2 is the
    first custom page, so it is cleared to the empty tile, as every other
    custom page already is."""
    packed = bytearray(map16.pack(tables))
    start = map16.definitions_offset(FIRST_PAGE)
    packed[start : start + PAGE_DEFINITION_BYTES] = map16.EMPTY_TILE * map16.PAGE
    return bytes(packed)


def shipped_fragment() -> str:
    """The fragment the tree ships: the always-held pages."""
    return held_pages_fragment(ALWAYS_HELD)


def fragment_path(game_dir: Path) -> Path:
    """Where the fragment is under a game folder."""
    return game_dir / HELD_PAGES_FRAGMENT


# -- the objects -------------------------------------------------------------

#: The four direct-tile objects, and the one Lunar Magic reserves for
#: user-defined objects. Every one is three bytes plus what its form adds.
DIRECT_PAGE0 = 0x22
DIRECT_PAGE1 = 0x23
DIRECT_LOW_PAGES = 0x27
DIRECT_HIGH_PAGES = 0x29
USER_DEFINED = 0x2D

#: Objects ``22``/``23``: byte 3 is the tile's low byte, the page is the
#: object's own low bit, and the settings byte is ``HHHHWWWW``.
DIRECT_TILE_SIZE = 4

#: Object ``2D``: two bytes the cartridge reads past and draws nothing from.
USER_DEFINED_SIZE = 5

#: The high page bit object ``29`` adds to byte 3's six page bits.
HIGH_PAGE_BIT = 0x40

#: Byte 3's page bits, under the two form bits.
PAGE_MASK = 0x3F

#: The multi-screen form's settings byte: seven bits of width, less one,
#: under the bit that adds the conditional byte.
WIDE_WIDTH_MASK = 0x7F


@dataclass(frozen=True)
class Form:
    """One shape of object ``27``/``29``, by byte 3's top two bits."""

    #: The value of those bits.
    code: int
    #: The record's whole length in bytes, with the standard three.
    size: int
    #: Whether the settings byte is the object's size (``HHHHWWWW``) rather
    #: than the selection's (``hhhhwwww``).
    sized: bool
    #: Whether a fifth byte carries the selection's size (``hhhhwwww``).
    selection_byte: bool
    #: Whether the settings byte is a seven-bit width and a sixth byte the
    #: height -- the multi-screen form.
    wide: bool


#: Byte 3's top two bits, ``ff``, as the wiki spells them:
#:
#: - ``00`` a single tile over ``HHHHWWWW`` blocks;
#: - ``01`` an ``hhhhwwww`` rectangle of consecutive tiles, placed as it is;
#: - ``10`` an ``hhhhwwww`` rectangle tiled over ``HHHHWWWW`` blocks;
#: - ``11`` the same over ``0WWWWWWW`` by ``HHHHHHHH`` blocks, the width in
#:   the settings byte and the height in a sixth; with the settings byte's
#:   high bit set an eighth byte names a conditional flag, which this
#:   cartridge reads past and ignores.
FORMS: tuple[Form, ...] = (
    Form(code=0, size=5, sized=True, selection_byte=False, wide=False),
    Form(code=1, size=5, sized=False, selection_byte=False, wide=False),
    Form(code=2, size=6, sized=True, selection_byte=True, wide=False),
    Form(code=3, size=7, sized=True, selection_byte=True, wide=True),
)

def selection_tile(base: int, column: int, row: int) -> int:
    """The tile a selection whose top-left is ``base`` holds ``column``
    across and ``row`` down: sixteen tiles a row of the page, the row's
    first tile carrying into the page, the column adding to its low byte
    alone -- so a row that passes ``$xFF`` wraps to ``$x00`` of its own
    page, as Lunar Magic's cartridge and this one draw it."""
    first = base + row * 0x10
    return (first & 0xFF00) | ((first + column) & 0xFF)


#: The form whose settings byte's high bit adds the conditional byte.
CONDITIONAL_FORM = 3
CONDITIONAL_BIT = 0x80
CONDITIONAL_SIZE = 8

#: The widest a multi-screen object may be: seven bits of the settings
#: byte, holding blocks less one.
WIDE_MAX_WIDTH = 0x80

#: The highest height byte a multi-screen object draws by, and the rows it
#: draws. The byte holds rows less one, but Lunar Magic's cartridge and this
#: one alike count it down through a signed byte after each row and stop
#: when it goes negative: ``$00``-``$80`` draw one row more than they say --
#: ``$80`` is 129 rows -- and ``$81``-``$FF`` draw one (:func:`wide_rows`).
WIDE_TALLEST_BYTE = 0x80
WIDE_MAX_HEIGHT = WIDE_TALLEST_BYTE + 1


def wide_rows(height_byte: int) -> int:
    """How many rows a multi-screen object whose sixth byte is
    ``height_byte`` draws -- see :data:`WIDE_TALLEST_BYTE`."""
    return height_byte + 1 if height_byte <= WIDE_TALLEST_BYTE else 1


def form_of(byte3: int) -> Form:
    """The form byte 3 names."""
    return FORMS[byte3 >> 6]


def record_size(number: int, settings: int, byte3: int | None) -> int:
    """How long a standard object's record is, given its number, its
    settings byte and -- for the direct-tile objects -- its fourth byte.

    Three for every stock object; the direct-tile objects and the reserved
    one are what Lunar Magic lengthened."""
    if number in (DIRECT_PAGE0, DIRECT_PAGE1):
        return DIRECT_TILE_SIZE
    if number == USER_DEFINED:
        return USER_DEFINED_SIZE
    if number in (DIRECT_LOW_PAGES, DIRECT_HIGH_PAGES):
        if byte3 is None:
            return 5
        form = form_of(byte3)
        if form.code == CONDITIONAL_FORM and settings & CONDITIONAL_BIT:
            return CONDITIONAL_SIZE
        return form.size
    return 3


def is_direct(number: int) -> bool:
    """Whether ``number`` is one of the four direct-tile objects."""
    return number in (DIRECT_PAGE0, DIRECT_PAGE1, DIRECT_LOW_PAGES, DIRECT_HIGH_PAGES)
