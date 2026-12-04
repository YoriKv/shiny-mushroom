"""A Lunar Magic hack's Map16, read out of its ROM.

A Map16 tile is eight bytes, four SNES tilemap words in the order upper
left, lower left, upper right, lower right (:mod:`smw_tools.map16`). A hack
Lunar Magic has saved keeps them in three places, each found the way the
cartridge's own code finds it:

- **Pages `$00`-`$01`**, per tileset, in bank `$0D` as the stock game keeps
  them: `SMW_InitializeMap16Pointers` interleaves a shared table and one of
  five tileset tables by its bitmask, and tilesets 0 and 7 take the sloped
  pipe tiles. Lunar Magic leaves that routine and its tables' addresses
  alone and edits the tables in place, so they are read through the routine's
  own operands. Tiles `$133`-`$13A` come back as the routine leaves them,
  `SMW_Map16Data_GreenPipes`; the colour a horizontal level's scroll
  swaps in per screen is not a page.
- **Pages `$02`-`$7F`**, flat -- one tile for every tileset -- in eight page
  groups of sixteen, each found by the `ADC #`/`LDY #` pair Lunar Magic's
  tile-address routine at `$06F540` holds for it: a tile's definition is at
  ``bank:(tile*8 + add + carry)`` within the bank, the carry being the shift
  out of the routine's bit tests. A group whose bank is `$00` was never
  stored. Page 2 can instead come per tileset, from a table of `$800` bytes a
  tileset, when the routine's `CMP` at `$06F545` is set.
- **Pages `$80`-`$FF`**, the backgrounds, in groups of sixteen pages through
  the 24-bit pointers at `$0EFD50`; a level's Layer 2 kind byte names the
  group (its top four bits, `bbBB`) and its tilemap's high bytes the page in
  it, so group ``g`` is pages ``$80 + 16g`` on. The table has sixteen rows,
  as the kind byte's four bits can name, but only groups 0-7 have page
  numbers -- `$80`-`$FF`, what Lunar Magic's ``.map16`` container and its
  editor number -- so only those are read, and a pointer in rows 8-15 is a
  note. A background tile is numbered here as page and index,
  `$8000`-`$FFFF`.

The acts-like words -- the tile each one borrows its interaction from -- are
two tables of two bytes a tile, pages `$00`-`$3F` and `$40`-`$7F`, through
the `LDA.l table,x` operands at `$06F624` and `$06F63A`; pages 0 and 1 are
looked up in them too.

**A group is as long as its RATS block.** Lunar Magic stores each group
from its first page to its last defined tile, in one RATS-tagged block, and
points the group so the first page lands just past the tag; tiles past the
block's end are not stored and come back undefined. A group without a tag
in front of it is not read, and :attr:`Map16.notes` says so -- the one
exception the vanilla backgrounds at `$0D9100`, which a fresh install points
group `$80` at untagged.

Nothing here is compressed. Everything is bounded by the image and by the
blocks' own lengths.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

from . import map16
from .lunar_magic_rom import Layout, LunarMagicRomError, detect
from .rom_image import COPIER_HEADER_SIZE


class LunarMagicMap16Error(LunarMagicRomError):
    """An image whose Map16 this module refuses, with the reason."""


TILES_PER_PAGE = map16.PAGE
DEF_SIZE = map16.DEF_SIZE
PAGE_BYTES = TILES_PER_PAGE * DEF_SIZE

#: Foreground pages run `$00`-`$7F`, background pages `$80`-`$FF`; sixteen
#: pages make a group.
FOREGROUND_PAGES = 0x80
FIRST_BACKGROUND_PAGE = 0x80
PAGES_PER_GROUP = 0x10
#: The FG/BG tilesets a level header can name.
TILESETS = 15

#: The background group a fresh install leaves untagged: the stock
#: `SMW_Map16Data_Backgrounds`, pages `$80` and `$81`.
VANILLA_BACKGROUNDS = 0x0D9100

# -- the locators ------------------------------------------------------------

_RATS = b"STAR"
_RATS_SIZE = 8

#: Lunar Magic's tile-address routine, entered with the tile number doubled.
_TILE_ROUTINE = 0x06F540
_TILE_ROUTINE_HEAD = bytes.fromhex("c90004")  # CMP #$0400: below page 2
_CMP_IMM, _ADC_IMM, _LDY_IMM, _LDA_IMM = 0xC9, 0x69, 0xA0, 0xA9
_LDA_LONG_X, _LDA_ABS_X = 0xBF, 0xBD

#: Each foreground group's `ADC #add` and `LDY #bank<<8` operands, and the
#: carry the routine's shifts leave going into the `ADC`.
_GROUPS = (
    (0x06F553, 0x06F557, 0),
    (0x06F55C, 0x06F560, 0),
    (0x06F567, 0x06F56B, 1),
    (0x06F570, 0x06F574, 1),
    (0x06F594, 0x06F598, 0),
    (0x06F59D, 0x06F5A1, 0),
    (0x06F5A8, 0x06F5AC, 1),
    (0x06F5B1, 0x06F5B5, 1),
)

#: The tileset page: `CMP #$xx00` on the doubled tile (`$06` takes page 2,
#: `$00` takes nothing), then `ADC #add`/`LDY #bank<<8` for the table.
_TILESET_PAGE_CMP = 0x06F546
_TILESET_PAGE_ADC = 0x06F586
_TILESET_PAGE_BANK = 0x06F58A
_TILESET_PAGE_LIMIT = 0x06
_TILESET_PAGE = 0x02
#: Bytes per tileset in the tileset page's table, and where tileset 0's
#: tiles start in it.
_TILESET_STRIDE = 0x800
_TILESET_HEAD = 0x1000

#: The bank pages 0 and 1 are read from in a level: the `LDA #$0D00` the
#: routine stores into the pointer's bank byte.
_LOW_PAGES_BANK = 0x06F5C9

#: The acts-like tables, pages `$00`-`$3F` and `$40`-`$7F`.
_ACTS_LOW = 0x06F624
_ACTS_HIGH = 0x06F63A
_ACTS_ENTRY = 2

#: The background group pointers, read `LDA $FD50,x` in bank `$0E`: a
#: table of sixteen rows, the eight with page numbers read.
_BG_READ = 0x0EFD28
_BG_BANK = 0x0E
_BG_ROWS = 16
_BG_GROUPS = (0x100 - FIRST_BACKGROUND_PAGE) // PAGES_PER_GROUP

#: `SMW_InitializeMap16Pointers`' operands: the tileset table pointer
#: (`LDA.l TilesetMap16Ptrs,x`), the shared table (`LDA.w #`), the bitmask
#: (`LDA.w #` and its bank's `LDA.b #`) and the sloped pipe block.
_INIT_TILESET_PTRS = 0x05821C
_INIT_SHARED = 0x058222
_INIT_BITMASK = 0x058227
_INIT_BITMASK_BANK = 0x058203
_INIT_SLOPED = 0x058296
_BITMASK_BYTES = 0x40
_SLOPED_TILESETS = (0, 7)


# -- the result --------------------------------------------------------------


@dataclass(frozen=True)
class Tile:
    """One Map16 tile."""

    number: int
    #: The four tilemap words: upper left, lower left, upper right, lower
    #: right.
    words: tuple[int, int, int, int]
    #: The 16-bit tile it acts like, as stored -- one lookup, unchained --
    #: or ``None`` for a background tile, which has none.
    acts_like: int | None


@dataclass(frozen=True)
class Page:
    """One page of 256 Map16 tiles, or as many of them as the ROM stores."""

    #: `$00`-`$7F` foreground, `$80`-`$FF` background.
    number: int
    #: The tileset this copy is for, ``None`` for a page every tileset shares.
    tileset: int | None
    #: The SNES address the page's first tile would be at.
    address: int
    #: Eight bytes a tile for the tiles stored, from the page's first.
    definitions: bytes
    #: The acts-like word of each of the page's 256 tiles; ``None`` for a
    #: background page, or one whose table the ROM does not hold.
    acts_like: tuple[int, ...] | None

    @property
    def background(self) -> bool:
        return self.number >= FIRST_BACKGROUND_PAGE

    @property
    def stored(self) -> int:
        """How many of the page's tiles the ROM holds, from its first."""
        return len(self.definitions) // DEF_SIZE

    def words(self, index: int) -> tuple[int, int, int, int] | None:
        """Tile ``index``'s four words, ``None`` past the tiles stored."""
        if not 0 <= index < TILES_PER_PAGE:
            raise ValueError(f"no tile {index:#x} on a page")
        if index >= self.stored:
            return None
        raw = self.definitions[index * DEF_SIZE : (index + 1) * DEF_SIZE]
        w = tuple(int.from_bytes(raw[k : k + 2], "little") for k in range(0, 8, 2))
        return w[0], w[1], w[2], w[3]

    def tiles(self) -> Iterator[Tile]:
        """The tiles stored, in order."""
        for index in range(self.stored):
            words = self.words(index)
            assert words is not None
            acts = None if self.acts_like is None else self.acts_like[index]
            yield Tile(self.number << 8 | index, words, acts)


@dataclass(frozen=True)
class Map16:
    """Every Map16 page a hack's ROM holds."""

    #: Pages `$00` and `$01` once per tileset, then the tileset page 2's
    #: copies where the ROM has them.
    tileset_pages: tuple[Page, ...]
    #: The flat foreground pages `$02`-`$7F` stored, in page order.
    foreground: tuple[Page, ...]
    #: The background pages `$80`-`$FF` stored, in page order.
    background: tuple[Page, ...]
    #: Whether page 2 is per tileset, through the tileset page table.
    tileset_page_2: bool
    #: Foreground page -> its 256 acts-like words, for every page whose
    #: table reaches ROM, whether or not the page's definitions are stored.
    acts_like: dict[int, tuple[int, ...]] = field(default_factory=dict)
    #: What was not read, and why.
    notes: tuple[str, ...] = ()

    def page(self, number: int, tileset: int | None = None) -> Page | None:
        """Page ``number`` as a level of ``tileset`` draws it, or ``None``
        where the ROM stores no such page. A per-tileset page needs the
        tileset; a flat one ignores it."""
        per_tileset = number < _TILESET_PAGE or (
            number == _TILESET_PAGE and self.tileset_page_2
        )
        if per_tileset:
            if tileset is None:
                raise ValueError(f"page {number:#04x} is per tileset: name one")
            pool = self.tileset_pages
        else:
            pool = (
                self.background if number >= FIRST_BACKGROUND_PAGE else self.foreground
            )
        for page in pool:
            if page.number == number and (not per_tileset or page.tileset == tileset):
                return page
        return None

    def words(
        self, tile: int, tileset: int | None = None
    ) -> tuple[int, int, int, int] | None:
        """The four words of foreground tile ``tile`` (`$0000`-`$7FFF`) or of
        background page/tile ``tile`` (`$8000`-`$FFFF`), ``None`` where the
        ROM stores none."""
        page = self.page(tile >> 8, tileset)
        return None if page is None else page.words(tile & 0xFF)


# -- reading -----------------------------------------------------------------


class _Rom:
    """An image read through its layout, every read bounded by both."""

    def __init__(self, image: bytes, layout: Layout) -> None:
        self.image, self.layout = image, layout

    def read(self, address: int, length: int) -> bytes:
        """``length`` bytes from ``address``, stepping a byte at a time as a
        24-bit pointer would; :class:`LunarMagicMap16Error` where one reaches
        no ROM."""
        out = bytearray()
        for k in range(length):
            offset = self.layout.offset((address + k) & 0xFFFFFF)
            if offset is None or offset >= len(self.image):
                raise LunarMagicMap16Error(f"${address + k:06X} reaches no ROM")
            out.append(self.image[offset])
        return bytes(out)

    def byte(self, address: int) -> int:
        return self.read(address, 1)[0]

    def word(self, address: int) -> int:
        return int.from_bytes(self.read(address, 2), "little")

    def long(self, address: int) -> int:
        return int.from_bytes(self.read(address, 3), "little")

    def expect(self, address: int, opcode: int, what: str) -> None:
        if self.byte(address) != opcode:
            raise LunarMagicMap16Error(
                f"no {what} at ${address:06X} (found ${self.byte(address):02X})"
            )

    def rats(self, address: int) -> int | None:
        """The length of the RATS block whose data starts at ``address``,
        or ``None`` where no valid tag stands in front of it."""
        offset = self.layout.offset(address)
        start = COPIER_HEADER_SIZE if self.layout.header else 0
        if offset is None or offset - _RATS_SIZE < start:
            return None
        tag = self.image[offset - _RATS_SIZE : offset]
        if tag[:4] != _RATS:
            return None
        size = int.from_bytes(tag[4:6], "little")
        if size ^ int.from_bytes(tag[6:8], "little") != 0xFFFF:
            return None
        return size + 1

    def block(self, address: int, length: int) -> bytes:
        """``length`` bytes from the image offset of ``address`` on, as a RATS
        block runs: contiguous in the image, whatever the banks."""
        offset = self.layout.offset(address)
        assert offset is not None
        data = self.image[offset : offset + length]
        if len(data) != length:
            raise LunarMagicMap16Error(
                f"the block at ${address:06X} runs past the image"
            )
        return bytes(data)


def _acts_tables(rom: _Rom) -> tuple[int, int]:
    rom.expect(_ACTS_LOW - 1, _LDA_LONG_X, "acts-like read for pages $00-$3F")
    rom.expect(_ACTS_HIGH - 1, _LDA_LONG_X, "acts-like read for pages $40-$7F")
    return rom.long(_ACTS_LOW), rom.long(_ACTS_HIGH)


def _acts_like(rom: _Rom, tables: tuple[int, int], page: int) -> tuple[int, ...] | None:
    """Page ``page``'s 256 acts-like words, ``None`` where the table does
    not reach ROM: the `LDA.l table,x` adds the doubled tile, sixteen bits
    of it, to the 24-bit operand."""
    base = tables[page >= 0x40]
    first = (base + ((page << 8) * _ACTS_ENTRY & 0xFFFF)) & 0xFFFFFF
    try:
        raw = rom.read(first, TILES_PER_PAGE * _ACTS_ENTRY)
    except LunarMagicMap16Error:
        return None
    return tuple(
        int.from_bytes(raw[k : k + 2], "little") for k in range(0, len(raw), 2)
    )


def _low_pages(rom: _Rom, acts: tuple[int, int]) -> list[Page]:
    """Pages 0 and 1 once per tileset, interleaved as
    `SMW_InitializeMap16Pointers` interleaves them."""
    rom.expect(_INIT_TILESET_PTRS - 1, _LDA_LONG_X, "tileset Map16 pointer read")
    rom.expect(_INIT_SHARED - 1, _LDA_IMM, "shared Map16 table literal")
    rom.expect(_INIT_BITMASK - 1, _LDA_IMM, "Map16 bitmask literal")
    rom.expect(_INIT_SLOPED - 1, _LDA_IMM, "sloped pipe literal")
    rom.expect(_LOW_PAGES_BANK - 2, _LDA_IMM, "pages 0-1 bank literal")
    bank = rom.byte(_LOW_PAGES_BANK) << 16
    pointers = rom.long(_INIT_TILESET_PTRS)
    shared_base = rom.word(_INIT_SHARED)
    mask = rom.read(
        rom.byte(_INIT_BITMASK_BANK) << 16 | rom.word(_INIT_BITMASK), _BITMASK_BYTES
    )
    sloped = rom.word(_INIT_SLOPED)
    low_acts = [_acts_like(rom, acts, p) for p in (0, 1)]
    pages = []
    for tileset in range(TILESETS):
        specific, shared = rom.word(pointers + 2 * tileset), shared_base
        where = []
        for tile in range(2 * TILES_PER_PAGE):
            if mask[tile >> 3] << (tile & 7) & 0x80:
                where.append(shared)
                shared = (shared + DEF_SIZE) & 0xFFFF
            else:
                where.append(specific)
                specific = (specific + DEF_SIZE) & 0xFFFF
        if tileset in _SLOPED_TILESETS:
            for k, tile in enumerate((*range(0x1C4, 0x1C8), *range(0x1EC, 0x1F0))):
                where[tile] = sloped + k * DEF_SIZE
        defs = b"".join(rom.read(bank | a, DEF_SIZE) for a in where)
        for p in (0, 1):
            pages.append(
                Page(p, tileset, bank | where[p * TILES_PER_PAGE],
                     defs[p * PAGE_BYTES : (p + 1) * PAGE_BYTES], low_acts[p])
            )  # fmt: skip
    return pages


def _tile_address(add: int, bank: int, carry: int, tile: int) -> int:
    """Where the tile-address routine puts foreground ``tile`` of a group
    whose operands are ``add`` and ``bank``: sixteen bits, wrapping in the
    bank."""
    return bank << 16 | ((tile * DEF_SIZE & 0xFFFF) + add + carry) & 0xFFFF


@dataclass(frozen=True)
class _Block:
    """A RATS block's data, and where it starts in the image."""

    offset: int
    data: bytes

    @classmethod
    def at(cls, rom: _Rom, address: int) -> _Block | None:
        """The block whose data starts at ``address``, ``None`` untagged."""
        length = rom.rats(address)
        offset = rom.layout.offset(address)
        if length is None or offset is None:
            return None
        return cls(offset, rom.block(address, length))

    def page(
        self,
        rom: _Rom,
        number: int,
        address_of: Callable[[int], int],
        acts_like: tuple[int, ...] | None,
        tileset: int | None = None,
    ) -> Page | None:
        """Page ``number`` as far as its tiles lie in the block, each tile
        where ``address_of`` puts it; ``None`` for a page with none there."""
        defs = bytearray()
        for index in range(TILES_PER_PAGE):
            offset = rom.layout.offset(address_of(number << 8 | index))
            at = -1 if offset is None else offset - self.offset
            if at < 0 or at + DEF_SIZE > len(self.data):
                break
            defs += self.data[at : at + DEF_SIZE]
        if not defs:
            return None
        return Page(number, tileset, address_of(number << 8), bytes(defs), acts_like)


def _group(
    rom: _Rom,
    pages: range,
    address_of: Callable[[int], int],
    acts_like: Callable[[int], tuple[int, ...] | None],
    label: str,
) -> tuple[list[Page], list[str]]:
    """The pages of ``pages`` the RATS block in front of the first one's
    tile 0 holds, stopping at the first the block does not reach."""
    start = address_of(pages[0] << 8)
    block = _Block.at(rom, start)
    if block is None:
        return [], [f"{label}: no RATS tag in front of ${start:06X}; not read"]
    found = []
    for number in pages:
        page = block.page(rom, number, address_of, acts_like(number))
        if page is None:
            break
        found.append(page)
    return found, []


def _tileset_page(rom: _Rom, acts: tuple[int, int]) -> tuple[list[Page], list[str]]:
    """Page 2 once per tileset, out of the table the tileset page reads:
    `$800` bytes a tileset from its head plus `$1000`, one RATS block."""
    rom.expect(_TILESET_PAGE_ADC - 1, _ADC_IMM, "tileset page ADC")
    rom.expect(_TILESET_PAGE_BANK - 2, _LDY_IMM, "tileset page bank")
    add, bank = rom.word(_TILESET_PAGE_ADC), rom.byte(_TILESET_PAGE_BANK)

    def address_of(tileset: int) -> Callable[[int], int]:
        def at(tile: int) -> int:
            low = tileset * _TILESET_STRIDE + _TILESET_HEAD + (tile & 0xFF) * DEF_SIZE
            return bank << 16 | (low + add) & 0xFFFF

        return at

    start = address_of(0)(_TILESET_PAGE << 8)
    block = _Block.at(rom, start)
    if block is None:
        return [], [f"the tileset page: no RATS tag in front of ${start:06X}; not read"]
    acts_like = _acts_like(rom, acts, _TILESET_PAGE)
    found = []
    for tileset in range(TILESETS):
        page = block.page(rom, _TILESET_PAGE, address_of(tileset), acts_like, tileset)
        if page is not None:
            found.append(page)
    return found, []


def read(image: bytes, layout: Layout | None = None) -> Map16:
    """Every Map16 page ``image`` holds.

    :class:`LunarMagicMap16Error` -- a :class:`LunarMagicRomError` -- for an
    image that is not a Lunar Magic ROM, or whose tile-address routine,
    acts-like reads or background group read are not where and what Lunar
    Magic writes them.
    """
    layout = layout or detect(image)
    rom = _Rom(image, layout)
    if rom.read(_TILE_ROUTINE, 3) != _TILE_ROUTINE_HEAD:
        raise LunarMagicMap16Error(
            f"no Lunar Magic tile-address routine at ${_TILE_ROUTINE:06X}"
        )
    acts = _acts_tables(rom)
    tileset_pages = _low_pages(rom, acts)
    notes: list[str] = []

    rom.expect(_TILESET_PAGE_CMP - 1, _CMP_IMM, "tileset page compare")
    limit = rom.byte(_TILESET_PAGE_CMP + 1)
    if limit not in (0, _TILESET_PAGE_LIMIT):
        raise LunarMagicMap16Error(
            f"tileset page limit ${limit:02X}00 is neither $0000 nor $0600"
        )
    tileset_page_2 = limit == _TILESET_PAGE_LIMIT
    if tileset_page_2:
        got, why = _tileset_page(rom, acts)
        tileset_pages += got
        notes += why

    def fg_acts(page: int) -> tuple[int, ...] | None:
        return _acts_like(rom, acts, page)

    foreground: list[Page] = []
    for group, (add_at, bank_at, carry) in enumerate(_GROUPS):
        rom.expect(add_at - 1, _ADC_IMM, f"page group {group:X}'s ADC")
        rom.expect(bank_at - 2, _LDY_IMM, f"page group {group:X}'s bank")
        add, bank = rom.word(add_at), rom.byte(bank_at)
        if bank == 0:
            continue
        pages = range(
            max(group * PAGES_PER_GROUP, _TILESET_PAGE), (group + 1) * PAGES_PER_GROUP
        )

        def fg_at(tile: int, a: int = add, b: int = bank, c: int = carry) -> int:
            return _tile_address(a, b, c, tile)

        got, why = _group(
            rom, pages, fg_at, fg_acts, f"pages ${pages[0]:02X}-${pages[-1]:02X}"
        )
        # With the tileset page on, the flat table's page 2 is never read.
        foreground += [p for p in got if not (tileset_page_2 and p.number == 2)]
        notes += why

    rom.expect(_BG_READ - 1, _LDA_ABS_X, "background group read")
    table = _BG_BANK << 16 | rom.word(_BG_READ)
    background: list[Page] = []
    for group in range(_BG_ROWS):
        pointer = rom.long(table + 3 * group)
        if pointer == 0:
            continue
        if group >= _BG_GROUPS:
            notes.append(
                f"background group {group} points at ${pointer:06X}: its pages "
                f"would be past $FF, which no Map16 container numbers; not read"
            )
            continue
        first = FIRST_BACKGROUND_PAGE + group * PAGES_PER_GROUP
        pages = range(first, first + PAGES_PER_GROUP)

        def bg_at(tile: int, p: int = pointer) -> int:
            return (p + ((tile & 0xFFF) * DEF_SIZE & 0xFFFF)) & 0xFFFFFF

        if pointer == VANILLA_BACKGROUNDS and rom.rats(pointer) is None:
            for number in pages[:2]:
                raw = rom.read(bg_at(number << 8), PAGE_BYTES)
                background.append(Page(number, None, bg_at(number << 8), raw, None))
            continue
        got, why = _group(
            rom, pages, bg_at, lambda _: None,
            f"background pages ${first:02X}-${pages[-1]:02X}",
        )  # fmt: skip
        background += got
        notes += why

    table_of = {
        p: w for p in range(FOREGROUND_PAGES) if (w := _acts_like(rom, acts, p))
    }
    return Map16(
        tuple(tileset_pages), tuple(foreground), tuple(background),
        tileset_page_2, table_of, tuple(notes),
    )  # fmt: skip


def resolve_acts_like(pages: Map16, tile: int, depth: int = 64) -> int | None:
    """The tile below `$200` foreground ``tile`` finally acts like, chained
    as Lunar Magic's collision hook chains it: look the tile up -- pages 0
    and 1 included -- and again while the answer is `$200` or above.
    ``None`` where a lookup needs a table the ROM does not hold, or past
    ``depth`` lookups: the cartridge itself never returns from a cycle."""
    for _ in range(depth):
        words = pages.acts_like.get(tile >> 8)
        if words is None:
            return None
        tile = words[tile & 0xFF]
        if tile < 0x200:
            return tile
    return None
