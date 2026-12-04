"""A Lunar Magic hack's graphics files and Super GFX bypass rows, read out of
its ROM.

Everything is found the way the game's code and Lunar Magic's loader at
`$0FF900` find it:

- files `$00`-`$31` through the game's three pointer tables
  (`SMW_GraphicsDecompressionRoutines_GraphicsPtrLo`, `…Hi`, `…Bank`);
- `GFX33` through the literals `LDY.w #addr` and `LDA.b #bank` at
  `…LM000Hijack_MoveGFX32And33_1` and `_2`, and `GFX32` through the
  `LDA.w #addr` at `…_3`, in the bank `GFX33`'s stream ends in;
- files `$80`-`$FF` through the 24-bit pointers at `$0FF600`, and
  `$100`-`$FFF` through those at ``read3($0FF937)``, a pointer of zero or
  `$FFFFFF` meaning no file;
- the bypass rows, 32 bytes a level, at ``read3($0FF7FF)``.

Lunar Magic holds every 3bpp graphics file at 4bpp, the top plane clear, so
a stock `$C00` file reads back as `$1000` and `GFX33` as `$3000`;
:func:`expand_3bpp` is that conversion.
[`docs/smw/lunar-magic-level-data-format.md`](../../docs/smw/lunar-magic-level-data-format.md#reading-the-files-out-of-a-rom)
is the format reference. Nothing here needs the game's assets: the
comparison with the original files takes them as an argument.
"""

from __future__ import annotations

import enum
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from . import compression
from .rom_image import COPIER_HEADER_SIZE, has_copier_header


class LunarMagicRomError(ValueError):
    """An image this module refuses, with the reason."""


class RomMapping(enum.Enum):
    """How SNES addresses reach the image."""

    #: LoROM, slow or fast: the upper half of banks `$00`-`$7D` and
    #: `$80`-`$FF`, the two mirroring each other.
    LOROM = "LoROM"
    #: SA-1 with the Super MMC at its reset banks: `$00`-`$3F` and
    #: `$80`-`$BF` LoROM-style over the four megabytes in order, `$C0`-`$FF`
    #: the same four megabytes HiROM-style.
    SA1 = "SA-1"


class Compression(enum.Enum):
    """Lunar Magic's graphics compression setting, the byte at `$0FFFEB`."""

    LZ2 = "LZ2"
    #: The same LZ2 streams, decoded by Lunar Magic's faster routine.
    LZ2_FAST = "LZ2, fast decoder"
    LZ3 = "LZ3"


_COMPRESSION_SETTING = {
    0x00: Compression.LZ2,
    0x01: Compression.LZ2_FAST,
    0x02: Compression.LZ3,
    0xFF: Compression.LZ2,
}

_MAP_MODES = {0x20: RomMapping.LOROM, 0x30: RomMapping.LOROM, 0x23: RomMapping.SA1}
_MAP_MODE_OFFSET = 0x7FD5
_SA1_LIMIT = 0x400000

_STAMP = 0x0FF0A0
_STAMP_TEXT = b"Lunar Magic"
_COMPRESSION_BYTE = 0x0FFFEB
_PTR_LO, _PTR_HI, _PTR_BANK = 0x00B992, 0x00B9C4, 0x00B9F6
_GFX33_ADDR, _GFX33_BANK, _GFX32_ADDR = 0x00B88A, 0x00B88F, 0x00B8D7
_FILES_80 = 0x0FF600
#: The `LDA.l table,x` instructions whose operands locate the `$100`-`$FFF`
#: pointers and the bypass rows.
_FILES_100_READ = 0x0FF936
_ROWS_READ = 0x0FF7FE
_LDA_LONG_X, _LDY_IMM, _LDA_IMM = 0xBF, 0xA0, 0xA9

#: The file number a bypass slot holds when it takes no file; the loader at
#: `$0FF900` returns without loading anything for it.
NO_FILE = 0x07F
#: SP4's whole word in a row whose bypass was never switched on, the one
#: slot that is not `$007F` then.
FRESH_SP4 = 0xFFFF

LEVELS = 0x200
_ROW_BYTES = 32
_STOCK_FILES = 0x32
_MAX_SOURCE = 0x12000  # longer than any stream that decodes within the cap

#: The bypass slots in the order :attr:`BypassRow.files` gives them.
SLOTS = (
    "FG1", "FG2", "BG1", "FG3", "BG2", "BG3",
    "SP1", "SP2", "SP3", "SP4", "AN2", "LT3",
)  # fmt: skip
#: The Layer 3 graphics slots, in the order of :attr:`BypassRow.layer3_files`.
LAYER3_SLOTS = ("LG1", "LG2", "LG3", "LG4")
#: A row's sixteen words in ROM order.
ROW_ORDER = (
    "AN2", "LT3", "BG3", "BG2", "FG3", "BG1", "FG2", "FG1",
    "SP4", "SP3", "SP2", "SP1", "LG4", "LG3", "LG2", "LG1",
)  # fmt: skip

#: AN2's flag nibble, `G3T?`: the Super GFX bypass, the Layer 3 bypass, the
#: Layer 3 tilemap bypass.
FLAG_BYPASS = 0x8
FLAG_LAYER3 = 0x4
FLAG_TILEMAP = 0x2

#: The flag that puts each slot in effect.
_GATE = {
    **dict.fromkeys(SLOTS[:-1], FLAG_BYPASS),
    "LT3": FLAG_TILEMAP,
    **dict.fromkeys(LAYER3_SLOTS, FLAG_LAYER3),
}

#: The word each slot gives a file it loads.
KIND_OF_SLOT = {
    **dict.fromkeys(("FG1", "FG2", "FG3"), "foreground"),
    **dict.fromkeys(("BG1", "BG2", "BG3"), "background"),
    **dict.fromkeys(("SP1", "SP2", "SP3", "SP4"), "sprites"),
    "AN2": "animated",
    **dict.fromkeys(("LT3", *LAYER3_SLOTS), "layer 3"),
}
#: A file more than one kind of slot loads, and one no slot loads.
MIXED, UNUSED = "tiles", "unused"


# -- detection ---------------------------------------------------------------


@dataclass(frozen=True)
class Layout:
    """What an image is: whether it carries a copier header, how it maps,
    the Lunar Magic version it was saved by and how its graphics are
    compressed."""

    header: bool
    mapping: RomMapping
    version: str
    compression: Compression
    #: The cartridge's size, header excluded.
    size: int

    def offset(self, address: int) -> int | None:
        """The image offset of SNES ``address``, copier header included, or
        ``None`` where it reaches no ROM."""
        bank, low = address >> 16 & 0xFF, address & 0xFFFF
        if self.mapping is RomMapping.SA1 and bank >= 0xC0:
            pc = (bank - 0xC0) << 16 | low
        elif low < 0x8000 or bank in (0x7E, 0x7F):
            return None
        elif self.mapping is RomMapping.SA1:
            if 0x40 <= bank < 0x80:
                return None
            pc = (bank - 0x40 if bank >= 0x80 else bank) << 15 | low & 0x7FFF
        else:
            pc = (bank & 0x7F) << 15 | low & 0x7FFF
        if pc >= self.size:
            return None
        return pc + (COPIER_HEADER_SIZE if self.header else 0)


def detect(image: bytes) -> Layout:
    """The layout of ``image``; :class:`LunarMagicRomError` with the reason
    for one that is not a Lunar Magic ROM this module reads."""
    header = has_copier_header(image)
    size = len(image) - (COPIER_HEADER_SIZE if header else 0)
    if size < 0x80000 or size % 0x8000:
        raise LunarMagicRomError(f"{size:#x} bytes is not a cartridge image")
    mode = image[(COPIER_HEADER_SIZE if header else 0) + _MAP_MODE_OFFSET]
    if mode not in _MAP_MODES:
        raise LunarMagicRomError(f"map mode {mode:#04x} is neither LoROM nor SA-1")
    mapping = _MAP_MODES[mode]
    if mapping is RomMapping.SA1 and size > _SA1_LIMIT:
        raise LunarMagicRomError(
            "an SA-1 image over 4 MB maps through Super MMC banks this reader "
            "does not model"
        )
    layout = Layout(header, mapping, "", Compression.LZ2, size)
    stamp = _read(image, layout, _STAMP, 0x40).split(b"\x00")[0]
    if not stamp.startswith(_STAMP_TEXT):
        raise LunarMagicRomError("no Lunar Magic version stamp at $0FF0A0")
    words = stamp[len(_STAMP_TEXT) :].decode("latin-1").split()
    version = words[1] if len(words) > 1 and words[0] == "Version" else ""
    for at, what in ((_FILES_100_READ, "ExGFX $100-$FFF"), (_ROWS_READ, "bypass")):
        if _read(image, layout, at, 1)[0] != _LDA_LONG_X:
            raise LunarMagicRomError(f"no read of the {what} table at ${at:06X}")
    setting = _read(image, layout, _COMPRESSION_BYTE, 1)[0]
    if setting not in _COMPRESSION_SETTING:
        raise LunarMagicRomError(f"unknown compression setting {setting:#04x}")
    return Layout(header, mapping, version, _COMPRESSION_SETTING[setting], size)


def _read(image: bytes, layout: Layout, address: int, length: int) -> bytes:
    offset = layout.offset(address)
    if offset is None:
        raise LunarMagicRomError(f"${address:06X} reaches no ROM")
    return bytes(image[offset : offset + length])


def _read3(image: bytes, layout: Layout, address: int) -> int:
    return int.from_bytes(_read(image, layout, address, 3), "little")


def _next(address: int) -> int:
    """The address after ``address`` the way `ReadByte` steps: off the end
    of a bank to `$8000` of the next."""
    address += 1
    return address + 0x8000 if address & 0xFFFF == 0 else address


def _source(image: bytes, layout: Layout, address: int) -> bytes:
    """The bytes the decompressor reads from ``address`` on."""
    out = bytearray()
    while len(out) < _MAX_SOURCE and (offset := layout.offset(address)) is not None:
        run = 0x10000 - (address & 0xFFFF)
        out += image[offset : offset + run]
        address = _next(address | 0xFFFF) & 0xFFFFFF
    return bytes(out)


def _after(address: int, consumed: int) -> int:
    """Where `ReadByte` leaves the pointer after ``consumed`` bytes."""
    for _ in range(consumed):
        address = _next(address)
    return address


# -- the files ---------------------------------------------------------------


@dataclass(frozen=True)
class GraphicsFile:
    """One graphics file as the ROM holds it."""

    number: int
    #: The SNES address its stream starts at.
    address: int
    #: Where that is in the image, copier header included.
    offset: int
    #: The stream's length through its terminator.
    compressed_size: int
    compression: Compression
    data: bytes

    @property
    def size(self) -> int:
        return len(self.data)


def _pointers(image: bytes, layout: Layout) -> dict[int, int]:
    """File number -> SNES address, for every numbered pointer the loader
    reads."""
    lo, hi, bank = (
        _read(image, layout, t, _STOCK_FILES) for t in (_PTR_LO, _PTR_HI, _PTR_BANK)
    )
    found = {n: bank[n] << 16 | hi[n] << 8 | lo[n] for n in range(_STOCK_FILES)}
    low = _read(image, layout, _FILES_80, 3 * 0x80)
    high = _read(image, layout, _read3(image, layout, _FILES_100_READ + 1), 3 * 0xF00)
    for first, raw in ((0x80, low), (0x100, high)):
        for k in range(0, len(raw) - 2, 3):
            found[first + k // 3] = int.from_bytes(raw[k : k + 3], "little")
    return {n: a for n, a in found.items() if a not in (0, 0xFFFFFF)}


def _decode(
    image: bytes, layout: Layout, number: int, address: int
) -> GraphicsFile | None:
    offset = layout.offset(address)
    if offset is None:
        return None
    try:
        data, used = compression.decompress(
            _source(image, layout, address), compression.Family.LZ2
        )
    except compression.CorruptStream:
        return None
    return GraphicsFile(number, address, offset, used, layout.compression, data)


def _player_and_animated(image: bytes, layout: Layout) -> list[GraphicsFile]:
    """`GFX32` and `GFX33`, through the literals the boot loads them by."""
    code = _read(image, layout, _GFX33_ADDR, 3) + _read(image, layout, _GFX33_BANK, 2)
    literal = _read(image, layout, _GFX32_ADDR, 3)
    if (code[0], code[3], literal[0]) != (_LDY_IMM, _LDA_IMM, _LDA_IMM):
        return []
    gfx33 = _decode(image, layout, 0x33, code[4] << 16 | code[2] << 8 | code[1])
    if gfx33 is None:
        return []
    bank = _after(gfx33.address, gfx33.compressed_size) & 0xFF0000
    gfx32 = _decode(image, layout, 0x32, bank | literal[2] << 8 | literal[1])
    return [gfx33] if gfx32 is None else [gfx32, gfx33]


def graphics_files(
    image: bytes, layout: Layout | None = None
) -> tuple[GraphicsFile, ...]:
    """Every graphics file in ``image`` whose pointer reaches a stream that
    decodes, in number order.

    An image whose files are LZ3 is refused: there is no LZ3 decoder here,
    for want of a ROM to check one against.
    """
    layout = layout or detect(image)
    if layout.compression is Compression.LZ3:
        raise LunarMagicRomError(
            "the graphics are LZ3 ($0FFFEB = $02), which this reader does not decode"
        )
    files = [
        f
        for n, a in _pointers(image, layout).items()
        if (f := _decode(image, layout, n, a)) is not None
    ]
    files += _player_and_animated(image, layout)
    return tuple(sorted(files, key=lambda f: f.number))


def expand_3bpp(data: bytes) -> bytes:
    """``data``'s 3bpp tiles at 4bpp, the top plane clear: each tile's two
    low planes as they are, then each row's third-plane byte followed by a
    zero. It is the game's expansion of `GFX33` after
    `DecompressGFX32And33`, and how Lunar Magic holds every 3bpp file."""
    out = bytearray()
    for t in range(0, len(data) - len(data) % 24, 24):
        out += data[t : t + 16]
        for b in data[t + 16 : t + 24]:
            out += bytes((b, 0))
    return bytes(out)


def collapse_3bpp(data: bytes) -> bytes | None:
    """``data``'s 4bpp tiles at 3bpp -- :func:`expand_3bpp`'s inverse -- or
    ``None`` where they cannot be: a length that is not whole 4bpp tiles, or
    a tile whose fourth plane is set anywhere, which 3bpp has no bit for.
    Each tile's two low planes, then the third plane's byte of each row."""
    if not data or len(data) % 32:
        return None
    out = bytearray()
    for t in range(0, len(data), 32):
        high = data[t + 16 : t + 32]
        if any(high[1::2]):
            return None
        out += data[t : t + 16]
        out += high[0::2]
    return bytes(out)


def changed_stock_files(
    files: Iterable[GraphicsFile], baseline: Mapping[int, bytes]
) -> tuple[int, ...]:
    """The numbers in ``baseline`` whose file ``files`` holds differently,
    or not at all.

    ``baseline`` maps a stock number to the original game's decompressed
    file. A 3bpp original held at 4bpp is compared through
    :func:`expand_3bpp`, so Lunar Magic's layout alone is not a change.
    """
    held = {f.number: f.data for f in files}
    return tuple(
        n
        for n, original in sorted(baseline.items())
        if held.get(n) not in (original, expand_3bpp(original))
    )


# -- the bypass rows ---------------------------------------------------------


@dataclass(frozen=True)
class BypassRow:
    """One level's Super GFX bypass row."""

    level: int
    #: The sixteen words as stored, in :data:`ROW_ORDER`.
    words: tuple[int, ...]

    def word(self, slot: str) -> int:
        return self.words[ROW_ORDER.index(slot)]

    @property
    def flags(self) -> tuple[int, ...]:
        """Each word's high nibble, in :data:`ROW_ORDER`, untouched."""
        return tuple(w >> 12 for w in self.words)

    @property
    def bypass(self) -> bool:
        """`G`: the level loads the files its row names."""
        return bool(self.flags[0] & FLAG_BYPASS)

    def _file(self, slot: str) -> int | None:
        word = self.word(slot)
        if word & 0xFFF == NO_FILE or (slot == "SP4" and word == FRESH_SP4):
            return None
        return word & 0xFFF

    @property
    def files(self) -> tuple[int | None, ...]:
        """The file each of :data:`SLOTS` names, ``None`` for none."""
        return tuple(self._file(s) for s in SLOTS)

    @property
    def layer3_files(self) -> tuple[int | None, ...]:
        """The file each of :data:`LAYER3_SLOTS` names, ``None`` for none."""
        return tuple(self._file(s) for s in LAYER3_SLOTS)

    def in_effect(self) -> dict[str, int]:
        """Slot -> file for the slots that name one and whose flag in AN2's
        nibble is on: `G` for the eleven graphics slots, `T` for LT3, `3`
        for the LG slots."""
        nibble = self.flags[0]
        named = zip(
            (*SLOTS, *LAYER3_SLOTS), (*self.files, *self.layer3_files), strict=True
        )
        return {s: f for s, f in named if f is not None and nibble & _GATE[s]}


def bypass_rows(image: bytes, layout: Layout | None = None) -> tuple[BypassRow, ...]:
    """The bypass row of each of the `$200` levels, in level order."""
    layout = layout or detect(image)
    table = _read3(image, layout, _ROWS_READ + 1)
    raw = _read(image, layout, table, LEVELS * _ROW_BYTES)
    if len(raw) != LEVELS * _ROW_BYTES:
        raise LunarMagicRomError(f"the bypass rows at ${table:06X} run past the image")
    return tuple(
        BypassRow(
            level,
            tuple(
                int.from_bytes(raw[k : k + 2], "little")
                for k in range(level * _ROW_BYTES, (level + 1) * _ROW_BYTES, 2)
            ),
        )
        for level in range(LEVELS)
    )


# -- what names a file -------------------------------------------------------


@dataclass(frozen=True)
class FileUse:
    """The ``(level, slot)`` pairs that name one file, in level order."""

    number: int
    uses: tuple[tuple[int, str], ...]

    @property
    def slots(self) -> frozenset[str]:
        return frozenset(s for _, s in self.uses)

    @property
    def levels(self) -> tuple[int, ...]:
        return tuple(sorted({level for level, _ in self.uses}))

    @property
    def kind(self) -> str:
        """The :data:`KIND_OF_SLOT` word of the slots that load the file,
        :data:`MIXED` for more than one, :data:`UNUSED` for none."""
        kinds = {KIND_OF_SLOT[s] for s in self.slots}
        if len(kinds) > 1:
            return MIXED
        return kinds.pop() if kinds else UNUSED


def use_index(rows: Iterable[BypassRow], numbers: Iterable[int]) -> dict[int, FileUse]:
    """For each of ``numbers``, the levels and slots in effect that name it.

    Only the bypass rows are read: a file that only the overworld, the title
    screen or a patch loads comes back :data:`UNUSED`.
    """
    uses: dict[int, list[tuple[int, str]]] = {n: [] for n in numbers}
    for row in rows:
        for slot, number in row.in_effect().items():
            if number in uses:
                uses[number].append((row.level, slot))
    return {n: FileUse(n, tuple(u)) for n, u in uses.items()}


# -- shapes ------------------------------------------------------------------


@dataclass(frozen=True)
class Shape:
    """What a file holds, as far as its decompressed size and the slots that
    load it say; ``ambiguous`` when they do not settle it, and ``settle``
    then says what would."""

    name: str
    bpp: int | None = None
    #: Tiles, or tilemap entries for a tilemap.
    count: int | None = None
    ambiguous: bool = False
    settle: str = ""


#: The stock files' shapes as Lunar Magic holds them.
_STOCK = {
    **{n: Shape("128 tiles", 4, 128) for n in (*range(0x27), 0x2C, 0x2D, 0x2E)},
    0x27: Shape("Mode 7 tiles, packed", 3, 128),
    **{n: Shape("Layer 3 tiles", 2, 128) for n in range(0x28, 0x2C)},
    0x2F: Shape("Layer 3 tiles", 2, 64),
    0x30: Shape("64 tiles", 4, 64),
    0x31: Shape("64 tiles", 4, 64),
    0x32: Shape("player", 4, 744),
    0x33: Shape("animated tiles", 4, 384),
}
_STOCK_SIZE = {0x27: 0xC00, 0x2F: 0x400, 0x32: 0x5D00, 0x33: 0x3000}
_STOCK_SIZE |= {n: 0x800 for n in (0x28, 0x29, 0x2A, 0x2B, 0x30, 0x31)}

_UNSETTLED = {
    0x800: "4bpp 64 tiles, 2bpp 128 tiles or a 32x32 Layer 3 tilemap",
    0xC00: "3bpp 128 tiles, 4bpp 96 tiles or 2bpp 192 tiles",
    0x1000: "4bpp 128 tiles, 2bpp 256 tiles or a 64x32 Layer 3 tilemap",
    0x2000: "a 64x64 Layer 3 tilemap or 4bpp 256 tiles",
    0x3000: "GFX33's size: 4bpp 384 tiles, or 2bpp 768",
    0x5D00: "GFX32's size: 4bpp 744 tiles, or 3bpp 992",
}


def shape_of(number: int, size: int, slots: Iterable[str] = ()) -> Shape:
    """The shape of file ``number``, ``size`` bytes decompressed, loaded by
    ``slots``.

    A stock file of its stock size is its stock shape. Otherwise the slot
    decides the bit depth: a graphics or AN2 slot loads 4bpp tiles, the
    depth Lunar Magic holds every graphics file at; an LG slot 2bpp Layer 3
    tiles; LT3 a Layer 3 tilemap, two bytes an entry. A file no slot loads,
    or that slots of more than one of those three load, is ambiguous.
    """
    if number in _STOCK and size == _STOCK_SIZE.get(number, 0x1000):
        return _STOCK[number]
    used = set(slots)
    loads = {
        "tilemap": "LT3" in used,
        "layer 3": bool(used & set(LAYER3_SLOTS)),
        "graphics": bool(used - {"LT3", *LAYER3_SLOTS}),
    }
    if sum(loads.values()) > 1:
        return Shape(f"{size:#x} bytes", ambiguous=True, settle=(
            "loaded by more than one kind of slot; the level that shows it"
        ))  # fmt: skip
    if loads["graphics"] and size % 32 == 0:
        return Shape(f"{size // 32} tiles", 4, size // 32)
    if loads["layer 3"] and size % 16 == 0:
        return Shape("Layer 3 tiles", 2, size // 16)
    if loads["tilemap"] and size % 2 == 0:
        return Shape("Layer 3 tilemap", None, size // 2)
    what = _UNSETTLED.get(size, "no shape fits the size")
    return Shape(f"{size:#x} bytes", ambiguous=True, settle=(
        f"{what}; a slot, a patch or the code that loads it"
    ))  # fmt: skip
