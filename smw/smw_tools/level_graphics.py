"""Per-level graphics: the rows a level names its files in.

Under the ``level-graphics`` feature (``Config/LevelGraphics.asm``) a level
may name the graphics file each of its slots loads over what its header's
two tilesets would load out of the stock lists. A row is sixteen
little-endian words in :data:`SLOTS` order -- FG1, FG2, BG1, FG3, BG2, BG3,
SP1, SP2, SP3, SP4, AN2, LG1, LG2, LG3, LG4, LT3 -- each a twelve-bit file
number or :data:`INHERIT` where the slot keeps the tileset's file. The
cartridge holds one row per level number at the head of the second
graphics bank (:data:`ROWS_OFFSET`, :func:`rows_address`), and the
uploader's two hooks lay the loading level's row over the four files each
list gave; AN2 is the file the animated tiles come out of. LG1-LG4 are the
four Layer 3 graphics slots (stock ``GFX28``-``GFX2B``, :data:`LAYER3_SLOTS`)
and LT3 a Layer 3 tilemap: a file and its layout in one word
(:data:`TILEMAP_SIZES`, :data:`TILEMAP_WHOLE`). **BG2 and BG3 make a level
compact** (:func:`makes_compact`): two more 4bpp slots at tiles
``$200``-``$2FF``, where the stock Layer 1 tilemap is, so a level that names
either has both layer tilemaps at ``$3000``-``$3FFF``, each 64x32
(:data:`COMPACT_MAPS`). Each kind of word names files of its own shape
only (:data:`SLOT_FORMATS`); a word naming any other, or a number no file
was added under, loads the tileset's file, as ``$FFFF`` does.

This module carries the row's shape, where a level's container keeps it,
the fragment a build derives from the containers and the arithmetic the
loader applies, so the editor can write the table and say what a level
will load without a build. The layout the config fixes -- the rows'
offset, the block's size -- is read from the config's own declarations and
held against a build by a test.

**The row lives in the level's container.** A Lunar Magic ``.mwl`` keeps
the level's own files in its eighth region, "ExGFX and bypasses"
(:data:`BYPASS_WORDS`), and that is where the editor saves a row: the
container the level's Layer 1 stream comes out of, so a level sharing a
container shares the row, as it shares everything else in the file. The
fragment the build reads the rows through is derived from the containers
at build time (:func:`fragment_from_containers`); the checkout's copy
names no level, and the containers it ships hold no row, so the two agree.
A slot is read only where Lunar Magic's enable bit for it is set in the
AN2 word (:data:`GATE_OF_SLOT`), as Lunar Magic loads it, and the editor
sets that bit when it writes a file into the slot (:func:`bypass_with_row`).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from . import graphics, graphics_memory
from .asm_defines import define
from .bases import RomBase
from .levels import LEVEL_COUNT
from .lunar_magic_container import BYPASS_SLOT
from .lunar_magic_container import slot as read_slot

#: The feature under which the rows exist, by id -- the same string
#: :data:`smw_tools.features.LEVEL_GRAPHICS` declares, spelled here so this
#: module's imports stay its own.
FEATURE = graphics_memory.LEVEL_GRAPHICS_FEATURE

#: The asar define the config guards.
DEFINE = "Define_SMW_LevelGraphics"

#: The slots, in row order: the four layer slots the FG/BG list fills, the
#: two background slots Lunar Magic names beside them, the four sprite
#: graphics slots the sprite list fills, the animated tiles -- not a VRAM
#: slot at all, but a file expanded into WRAM once per level that asks for
#: one -- the four Layer 3 graphics slots and the Layer 3 tilemap file. A
#: container keeps every one of them in the word Lunar Magic calls by the
#: same name.
SLOTS: tuple[str, ...] = (
    "FG1", "FG2", "BG1", "FG3", "BG2", "BG3",
    "SP1", "SP2", "SP3", "SP4", "AN2",
    "LG1", "LG2", "LG3", "LG4", "LT3",
)  # fmt: skip
LAYER_SLOTS = 4
SPRITE_GRAPHICS_SLOTS = 4

#: The eight slots the uploader puts in VRAM, in the order the two tileset
#: lists answer for them -- what a row is laid over (:func:`effective`).
UPLOADED_SLOTS: tuple[str, ...] = (
    "FG1", "FG2", "BG1", "FG3", "SP1", "SP2", "SP3", "SP4",
)  # fmt: skip
UPLOAD_SLOTS = len(UPLOADED_SLOTS)

#: The four Layer 3 graphics slots: ``$800`` bytes of 2bpp tiles each, at
#: VRAM words ``$4000``, ``$4400``, ``$4800`` and ``$4C00``, squared at the
#: start of every load that clears Layer 3 -- a level's own files under game
#: mode ``$12``, the stock four everywhere else.
LAYER3_SLOTS: tuple[str, ...] = ("LG1", "LG2", "LG3", "LG4")
LAYER3_SLOT_BYTES = 0x800

#: Lunar Magic's two further background slots, 128 4bpp tiles each: BG2 at
#: VRAM word ``$2000`` (tiles ``$200``-``$27F``), BG3 at ``$2800``
#: (``$280``-``$2FF``). Naming either makes the level compact.
COMPACT_SLOTS: tuple[str, ...] = ("BG2", "BG3")
COMPACT_SLOT_VRAM: dict[str, int] = {"BG2": 0x2000, "BG3": 0x2800}

#: A compact level's tilemaps: Layer 1's and Layer 2's VRAM word addresses,
#: each two 32x32 screens side by side -- sixty-four tiles wide, thirty-two
#: tall, BG1SC ``$31`` and BG2SC ``$39``. A tilemap holds a window of sixteen
#: block rows and thirty-two block columns around its layer's camera: block
#: row ``R`` is at tile rows ``2 * (R % 16)`` and the next, block column ``C``
#: at tile columns ``2 * (C % 32)`` and the next, the second sixteen in the
#: right-hand screen.
COMPACT_MAPS: tuple[int, int] = (0x3000, 0x3800)
COMPACT_MAP_WORDS = 0x800
COMPACT_BG1SC = 0x31
COMPACT_BG2SC = 0x39

#: The layer kinds a compact level draws.
KIND_NONE, KIND_HORIZONTAL, KIND_VERTICAL, KIND_BACKGROUND = 0, 1, 2, 3

#: The level modes a level may be compact in, with the kinds of its two
#: layers -- Layer 1's, Layer 2's -- as ``Config/LevelGraphics.asm``'s
#: ``SMW_LevelGraphics_CompactModes`` has them. A mode left out is never
#: compact: the four unusable modes that pair the two layouts, the boss
#: rooms, and the modes past ``$11`` the game cannot load.
COMPACT_MODES: dict[int, tuple[int, int]] = {
    0x00: (KIND_HORIZONTAL, KIND_BACKGROUND),
    0x01: (KIND_HORIZONTAL, KIND_HORIZONTAL),
    0x02: (KIND_HORIZONTAL, KIND_HORIZONTAL),
    0x07: (KIND_VERTICAL, KIND_VERTICAL),
    0x08: (KIND_VERTICAL, KIND_VERTICAL),
    0x0A: (KIND_VERTICAL, KIND_BACKGROUND),
    0x0C: (KIND_HORIZONTAL, KIND_BACKGROUND),
    0x0D: (KIND_VERTICAL, KIND_BACKGROUND),
    0x0E: (KIND_HORIZONTAL, KIND_BACKGROUND),
    0x0F: (KIND_HORIZONTAL, KIND_HORIZONTAL),
    0x11: (KIND_HORIZONTAL, KIND_BACKGROUND),
    0x1E: (KIND_HORIZONTAL, KIND_BACKGROUND),
    0x1F: (KIND_HORIZONTAL, KIND_HORIZONTAL),
}

#: Where the cartridge keeps the decision, by base: a word nonzero while a
#: compact level is up -- its two kinds, Layer 1's in the low nibble -- and
#: the same word complemented two bytes on (``!RAM_SMW_LevelGraphics_Compact``).
#: On ``sa1`` it is BW-RAM, which Mesen reports as the cartridge's save RAM.
COMPACT_RAM: dict[str, int] = {"vanilla": 0x7F9D00, "sa1": 0x419000}

#: The formats (:mod:`smw_tools.graphics_memory`'s codes) each slot loads.
#: A word naming a file of another format is read by the cartridge as the
#: tileset's file. The game's own ``GFX28``-``GFX2B`` are format 0 and are
#: loaded in any Layer 3 graphics slot too. BG2 and BG3 load 4bpp alone:
#: every file a Lunar Magic hack names there is one, and the cartridge
#: uploads the slot's $1000 bytes as they decompress.
SLOT_FORMATS: dict[str, frozenset[int]] = {
    **dict.fromkeys(UPLOADED_SLOTS, frozenset({0, 1})),
    **dict.fromkeys(COMPACT_SLOTS, frozenset({1})),
    "AN2": frozenset({2, 4}),
    **dict.fromkeys(LAYER3_SLOTS, frozenset({5})),
    "LT3": frozenset({6}),
}

#: LT3's word: the file in the low twelve bits (:data:`TILEMAP_FILE_MASK`),
#: and over it ``0Wss``. ``ss`` is the tilemap's size in bytes
#: (:data:`TILEMAP_SIZES`: the whole 64x64 map, its top half, its top-left
#: screen). ``W`` (:data:`TILEMAP_WHOLE`) set uploads it from the map's first
#: row, over the status bar's; clear skips the file's first
#: :data:`TILEMAP_STATUS_BAR_BYTES` -- the status bar's five rows -- and
#: uploads the rest from row 5. Bit 15 is clear in every word but
#: :data:`INHERIT`. For ``W`` clear and set these are Lunar Magic's own
#: ``DDFF`` with ``DD`` 0 and 1, the two destinations its levels use.
TILEMAP_FILE_MASK = 0x0FFF
TILEMAP_SIZE_SHIFT = 12
TILEMAP_SIZES: tuple[int, ...] = (0x2000, 0x1000, 0x800)
TILEMAP_WHOLE = 0x4000
TILEMAP_STATUS_BAR_BYTES = 0x140


def tilemap_word(file: int, *, size: int = 0x2000, whole: bool = False) -> int:
    """LT3's word for ``file``, a tilemap of ``size`` bytes uploaded from the
    map's first row when ``whole``, below the status bar's rows otherwise.
    ``file`` is a file number, ``$000``-:data:`LAST_FILE`, so it cannot
    reach the layout's bits."""
    if not 0 <= file <= LAST_FILE:
        raise LevelGraphicsError(
            f"a Layer 3 tilemap names file $000-${LAST_FILE:03X}, not ${file:X}"
        )
    if size not in TILEMAP_SIZES:
        sizes = ", ".join(f"${one:X}" for one in TILEMAP_SIZES)
        raise LevelGraphicsError(f"a Layer 3 tilemap is {sizes} bytes, not ${size:X}")
    return (
        file
        | TILEMAP_SIZES.index(size) << TILEMAP_SIZE_SHIFT
        | (TILEMAP_WHOLE if whole else 0)
    )


def tilemap_layout(word: int) -> tuple[int, int, bool]:
    """LT3's word as its file, its size in bytes and whether it starts at
    the map's first row."""
    size = (word >> TILEMAP_SIZE_SHIFT) & 3
    if word & 0x8000 or size >= len(TILEMAP_SIZES):
        raise LevelGraphicsError(f"${word:04X} is not a Layer 3 tilemap word")
    return word & TILEMAP_FILE_MASK, TILEMAP_SIZES[size], bool(word & TILEMAP_WHOLE)


#: The file each Layer 3 graphics slot holds on the stock cartridge, which
#: every Lunar Magic container names in LG1-LG4 for a level that changed
#: nothing: read as :data:`INHERIT`, since it is exactly what the game
#: loads there, so an untouched container holds no row.
STOCK_LAYER3: dict[str, int] = {"LG1": 0x28, "LG2": 0x29, "LG3": 0x2A, "LG4": 0x2B}

#: What a row is, and what the cartridge keeps it in: sixteen little-endian
#: words, one per slot. :data:`INHERIT` is never a file: in a slot it keeps
#: the tileset's file, and in the animated tiles the game's own ``GFX33``.
#: The figures are the config's (:mod:`smw_tools.asm_defines`).
WORD_BYTES = 2
ROW_BYTES = define("Define_SMW_LevelGraphicsRowBytes")
LEVELS = LEVEL_COUNT
INHERIT = 0xFFFF
ROWS_BYTES = define("Define_SMW_LevelGraphicsRowsBytes")

#: The highest file number a slot may name -- the managed graphics' last.
LAST_FILE = graphics_memory.LAST_ADDED

#: A row that keeps every slot the tileset's -- what no row at all means, and
#: what a container with nothing to say reads as.
INHERIT_ROW = INHERIT.to_bytes(WORD_BYTES, "little") * len(SLOTS)


def is_inherit(row: bytes) -> bool:
    """Whether ``row`` names no file at all.

    The two spellings of a level with no row of its own -- no bytes, or
    :data:`INHERIT` in every slot -- are one answer: every slot keeps its
    tileset's file. This is the bytes' form of
    :attr:`LevelGraphics.is_empty`, which asks it of a decoded record.
    """
    return not row or bytes(row) == INHERIT_ROW


#: The rows' offset in the second graphics bank: past its RATS tag
#: (:data:`smw_tools.graphics_memory.LEVEL_GRAPHICS_OFFSET`), exactly as
#: ``Config/GraphicsBank.asm`` states it.
ROWS_OFFSET = graphics_memory.LEVEL_GRAPHICS_OFFSET

#: The block's whole size: the rows, then the stubs. From
#: ``Config/LevelGraphics.asm``, which declares it and whose placement
#: asserts it (:mod:`smw_tools.asm_defines`), so this module reads the
#: figure the build checks rather than composing a second one.
BLOCK_BYTES = graphics_memory.LEVEL_GRAPHICS_BYTES

#: What the block holds beyond the rows: the read stubs with their shared
#: tail, the upload, sentinel, animated tiles' and boot stubs. A difference
#: rather than a figure, since the block is the declaration and the rows are
#: fixed.
STUB_BYTES = BLOCK_BYTES - ROWS_BYTES

#: The role the rows are declared under, and the fragment the build derives
#: from the containers, relative to the game folder.
ROLE = "level_graphics_rows"
FRAGMENT = Path("graphics/levels/level-graphics.asm")

#: Lunar Magic's record of a level's files: a container's eighth region, sixteen
#: little-endian words with no region header of their own, in this order. The
#: low twelve bits of a word are the file number and the high nibble the
#: tool's bypass flags; :data:`BYPASS_NONE` is a slot with no file named.
#: Every one of the sixteen is a slot of the row.
BYPASS_WORDS: tuple[str, ...] = (
    "AN2", "LT3", "BG3", "BG2", "FG3", "BG1", "FG2", "FG1",
    "SP4", "SP3", "SP2", "SP1", "LG4", "LG3", "LG2", "LG1",
)  # fmt: skip
BYPASS_BYTES = 2 * len(BYPASS_WORDS)
BYPASS_NONE = 0xFFFF
BYPASS_FILE_MASK = 0x0FFF
BYPASS_FLAGS_MASK = 0xF000

#: The file number Lunar Magic writes for a slot holding no file -- AN2, LT3,
#: BG2, BG3 and SP1 on every shipped container, beside :data:`BYPASS_NONE`
#: in the rest. Never a file a level may name: reading it is the tileset's,
#: and writing it is refused. A word whose file part is ``$FFF`` reads as
#: the tileset's too: to Lunar Magic that is a real file, but here ``$FFF``
#: is never one (:data:`smw_tools.graphics_memory.SENTINEL`), so a container
#: naming it loses that one file on import and keeps the word on a rewrite.
BYPASS_NO_FILE = 0x7F
BYPASS_NO_FILE_WIDE = graphics_memory.SENTINEL

#: Lunar Magic's three enable bits, in the AN2 word's flag nibble, and the
#: slots each puts in effect: ``G`` the ten FG/BG/BG2/BG3/SP slots and
#: AN2, ``3`` the four Layer 3 graphics slots, ``T`` the Layer 3 tilemap.
#: They are independent -- a level may load its Layer 3 files with ``G``
#: clear -- and a slot whose bit is clear loads the tileset's file whatever
#: its word names. Measured against five hacks; the format reference is
#: ``docs/smw/lunar-magic-level-data-format.md``, *The enable bits*.
GATE_WORD = "AN2"
GATE_BYPASS = 0x8000
GATE_LAYER3 = 0x4000
GATE_TILEMAP = 0x2000
GATE_MASK = GATE_BYPASS | GATE_LAYER3 | GATE_TILEMAP
GATE_OF_SLOT: dict[str, int] = {
    **dict.fromkeys(
        (
            "FG1", "FG2", "BG1", "FG3", "BG2", "BG3",
            "SP1", "SP2", "SP3", "SP4", "AN2",
        ),
        GATE_BYPASS,
    ),
    **dict.fromkeys(("LG1", "LG2", "LG3", "LG4"), GATE_LAYER3),
    "LT3": GATE_TILEMAP,
}  # fmt: skip

#: Which word of the sixteen each slot of a row is.
_ROW_WORDS = tuple(BYPASS_WORDS.index(slot) for slot in SLOTS)
_GATE_AT = BYPASS_WORDS.index(GATE_WORD)


def gates(an2: int) -> int:
    """The enable bits the AN2 word ``an2`` sets (:data:`GATE_MASK`'s).

    :data:`BYPASS_NONE` sets none: it is the word a container holds where
    no tool ever wrote the slot -- ones everywhere because nothing is
    there -- and never a word Lunar Magic writes for AN2, which spells a
    slot with no file ``$x07F``."""
    return 0 if an2 == BYPASS_NONE else an2 & GATE_MASK


_WORD = r"\s*\$([0-9A-Fa-f]{1,4})\s*"
_LINE = re.compile(
    r"^\s*%SMW_LevelGraphics\(\s*\$([0-9A-Fa-f]{1,3})\s*,"
    + (_WORD + ",") * (len(SLOTS) - 1)
    + _WORD
    + r"\)\s*(?:;.*)?$"
)


class LevelGraphicsError(ValueError):
    """A row or a fragment the feature cannot express."""


@dataclass(frozen=True)
class LevelGraphics:
    """One level's row: the file each slot loads, or ``None`` to keep the
    file the level's tileset would load there -- and, for :attr:`an2`, to
    keep the game's own animated tiles. Sixteen slots in :data:`SLOTS`
    order -- :attr:`lt3` the tilemap's whole word (:func:`tilemap_word`); the
    :data:`COMPACT_SLOTS` make the level compact (:func:`makes_compact`)."""

    fg1: int | None = None
    fg2: int | None = None
    bg1: int | None = None
    fg3: int | None = None
    bg2: int | None = None
    bg3: int | None = None
    sp1: int | None = None
    sp2: int | None = None
    sp3: int | None = None
    sp4: int | None = None
    an2: int | None = None
    lg1: int | None = None
    lg2: int | None = None
    lg3: int | None = None
    lg4: int | None = None
    lt3: int | None = None

    @classmethod
    def from_files(cls, files: Iterable[int | None]) -> LevelGraphics:
        """A row out of sixteen files in slot order."""
        held = tuple(files)
        if len(held) != len(SLOTS):
            raise LevelGraphicsError(
                f"a level's row is {len(SLOTS)} files, not {len(held)}"
            )
        return cls(*held)

    @property
    def files(self) -> tuple[int | None, ...]:
        """The sixteen, in slot order."""
        return tuple(self.file(slot) for slot in SLOTS)

    def file(self, slot: str) -> int | None:
        """One slot's file, by its name in :data:`SLOTS`."""
        if slot not in SLOTS:
            raise LevelGraphicsError(f"no slot {slot!r}; a row has {SLOTS}")
        return getattr(self, slot.lower())

    @property
    def slot_files(self) -> tuple[int | None, ...]:
        """The eight the uploader puts in VRAM, in :data:`UPLOADED_SLOTS`
        order."""
        return tuple(self.file(slot) for slot in UPLOADED_SLOTS)

    @property
    def is_empty(self) -> bool:
        """Whether every slot keeps its tileset's file."""
        return all(one is None for one in self.files)

    def __post_init__(self) -> None:
        for slot, one in zip(SLOTS, self.files, strict=True):
            if one is None:
                continue
            if slot == "LT3":
                if not 0 <= one < 0x8000:
                    raise LevelGraphicsError(f"${one:04X} is no Layer 3 tilemap word")
                one = tilemap_layout(one)[0]
            if not 0 <= one <= LAST_FILE:
                raise LevelGraphicsError(
                    f"{slot} names file {one:#05x}; a file is $000-"
                    f"${LAST_FILE:03X}, and None keeps the tileset's"
                )


def encode(record: LevelGraphics) -> bytes:
    """The row's :data:`ROW_BYTES`: sixteen little-endian words in slot
    order, :data:`INHERIT` for a slot that keeps the tileset's file."""
    return b"".join(
        (INHERIT if one is None else one).to_bytes(WORD_BYTES, "little")
        for one in record.files
    )


def decode(row: bytes) -> LevelGraphics:
    """A row read back off a cartridge or a document."""
    if len(row) != ROW_BYTES:
        raise LevelGraphicsError(f"a row is {ROW_BYTES} bytes, not {len(row)}")
    words = (
        int.from_bytes(row[at : at + WORD_BYTES], "little")
        for at in range(0, ROW_BYTES, WORD_BYTES)
    )
    return LevelGraphics.from_files(None if one == INHERIT else one for one in words)


def check_level(level: int) -> None:
    """Raise unless the table has a row for ``level``."""
    if not 0 <= level < LEVELS:
        raise LevelGraphicsError(f"level {level:#05x} is past ${LEVELS - 1:03X}")


def line(level: int, record: LevelGraphics) -> str:
    """One fragment line, without its newline: the level, then the sixteen
    words in slot order -- the layer four, the two backgrounds, the sprite
    four, the animated tiles, the Layer 3 four and the Layer 3 tilemap, each
    group apart."""
    check_level(level)
    words = [INHERIT if one is None else one for one in record.files]
    groups = (
        words[0:4], words[4:6], words[6:10], words[10:11], words[11:15], words[15:16]
    )  # fmt: skip
    spelled = ", ".join(",".join(f"${one:04X}" for one in group) for group in groups)
    return f"%SMW_LevelGraphics(${level:03X}, {spelled})"


def fragment(rows: Mapping[int, LevelGraphics]) -> str:
    """The fragment's whole text for ``rows``: one line per level named,
    levels ascending, each line newline-terminated; nothing for none."""
    return "".join(f"{line(level, rows[level])}\n" for level in sorted(rows))


def parse(text: str) -> dict[int, LevelGraphics]:
    """The rows a fragment names, by level, refusing a line that is not
    the grammar, a level past the table, one named twice, or a word that
    is neither a file nor :data:`INHERIT`."""
    out: dict[int, LevelGraphics] = {}
    for number, raw in enumerate(text.splitlines(), start=1):
        if not raw.strip() or raw.lstrip().startswith(";"):
            continue
        match = _LINE.match(raw)
        if match is None:
            raise LevelGraphicsError(
                f"{FRAGMENT.as_posix()}:{number}: not a %SMW_LevelGraphics line: "
                f"{raw.strip()!r}"
            )
        level = int(match.group(1), 16)
        check_level(level)
        if level in out:
            raise LevelGraphicsError(
                f"{FRAGMENT.as_posix()}:{number}: level ${level:03X} is named twice"
            )
        words = [int(one, 16) for one in match.groups()[1:]]
        out[level] = LevelGraphics.from_files(
            None if one == INHERIT else one for one in words
        )
    return out


# -- the row in a container ------------------------------------------------------


def bypass_file(word: int, slot: str | None = None) -> int | None:
    """The file one of the sixteen words names, or ``None`` for the tileset's:
    :data:`BYPASS_NONE`, the tool's no-file number, a file part of ``$FFF``
    and -- in ``slot`` LG1-LG4 -- the stock Layer 3 file for that slot
    (:data:`STOCK_LAYER3`) all read as the tileset's. Every other file part
    -- a stock file, or a Lunar Magic ExGFX number up to ``$FFE`` -- is the
    file. The flags nibble is ignored on the way in -- but for LT3, where it
    is Lunar Magic's ``DDFF``, the tilemap's destination and size: there the
    answer is the row's whole word (:func:`tilemap_word`), and a layout this
    cartridge has no place for -- ``DD`` 2 or 3, ``FF`` 3, which no measured
    hack uses -- reads as no tilemap."""
    file = word & BYPASS_FILE_MASK
    if word == BYPASS_NONE or file in (BYPASS_NO_FILE, BYPASS_NO_FILE_WIDE):
        return None
    if slot is not None and STOCK_LAYER3.get(slot) == file:
        return None
    if slot == "LT3":
        size = (word >> TILEMAP_SIZE_SHIFT) & 3
        if word & 0x8000 or size >= len(TILEMAP_SIZES):
            return None
        return word
    return file


#: The sixteen words a container holds for a level that names no file, in
#: :data:`BYPASS_WORDS` order -- what every shipped container and every
#: blank one holds: the tool's no-file number in AN2, LT3, BG3, BG2 and SP1,
#: :data:`BYPASS_NONE` in the other graphics slots, and the stock Layer 3
#: files in LG4-LG1. What a slot is written back as when it is cleared and
#: its word carries no flags.
FRESH_WORDS: tuple[int, ...] = (
    0x007F, 0x007F, 0x007F, 0x007F, 0xFFFF, 0xFFFF, 0xFFFF, 0xFFFF,
    0xFFFF, 0xFFFF, 0xFFFF, 0x007F, 0x002B, 0x002A, 0x0029, 0x0028,
)  # fmt: skip
FRESH_REGION = b"".join(word.to_bytes(2, "little") for word in FRESH_WORDS)


def _nibble(word: int) -> int:
    """The flag nibble ``word`` carries: its high four bits -- none for
    :data:`BYPASS_NONE`, which is a word no tool wrote rather than one with
    every flag set."""
    return 0 if word == BYPASS_NONE else word & BYPASS_FLAGS_MASK


def bypass_word(file: int | None, held: int, slot: str | None = None) -> int:
    """The word to write for ``file`` over ``held``, the word the container
    holds there now in ``slot``. A word that already reads as ``file`` is
    kept exactly -- the tool's flags, and its no-file spelling, survive a
    rewrite -- so a container rewritten with the row it holds is
    byte-identical.

    Otherwise **the high nibble ``held`` carries is kept, always**: it is
    Lunar Magic's enable bits and Layer 3 settings, never part of the file
    (:func:`_nibble`; :data:`BYPASS_NONE` carries none). A file goes in
    under it. The tileset's goes in under it as the slot's no-file spelling:
    the tool's no-file number, or in a Layer 3 graphics slot the stock file
    that slot holds (:data:`STOCK_LAYER3`) -- and, under no flags at all,
    the word a fresh container holds there (:data:`FRESH_WORDS`), which is
    :data:`BYPASS_NONE` only in the slots Lunar Magic leaves so. ``slot``
    left out is a slot with no flags of its own to spell."""
    part = None if file is None else file & (TILEMAP_FILE_MASK if slot == "LT3" else ~0)
    if part == BYPASS_NO_FILE:
        raise LevelGraphicsError(
            f"{graphics.name_for(BYPASS_NO_FILE)} is the number Lunar Magic "
            "keeps for a slot with no file, and a level cannot name it"
        )
    named = bypass_file(held, slot)
    if named == file:
        return held
    flags = _nibble(held)
    if file is not None and slot == "LT3":
        return file  # the tilemap's word carries its layout, Lunar Magic's DDFF
    if file is not None:
        return flags | file
    if slot in STOCK_LAYER3:
        return flags | STOCK_LAYER3[slot]
    if not flags and slot in BYPASS_WORDS:
        return FRESH_WORDS[BYPASS_WORDS.index(slot)]
    return flags | BYPASS_NO_FILE


def _words(data: bytes) -> list[int]:
    if len(data) != BYPASS_BYTES:
        raise LevelGraphicsError(
            f"a container's ExGFX region is {BYPASS_BYTES} bytes, not {len(data)}"
        )
    return [
        int.from_bytes(data[at : at + 2], "little") for at in range(0, len(data), 2)
    ]


def _in_effect(word: int, slot: str, gate: int) -> int | None:
    """The file ``word`` puts in ``slot`` under the enable bits ``gate``:
    :func:`bypass_file`, and the tileset's where the slot's bit is clear."""
    return bypass_file(word, slot) if gate & GATE_OF_SLOT[slot] else None


def row_from_bypass(data: bytes) -> bytes:
    """A row's :data:`ROW_BYTES` out of the ExGFX region's
    :data:`BYPASS_BYTES`, in slot order -- :data:`INHERIT` where the word
    names nothing a row can hold, and in every slot whose enable bit
    (:data:`GATE_OF_SLOT`) the AN2 word leaves clear, since Lunar Magic loads
    the tileset's file there whatever the word says."""
    words = _words(data)
    gate = gates(words[_GATE_AT])
    return encode(
        LevelGraphics.from_files(
            _in_effect(words[index], slot, gate)
            for slot, index in zip(SLOTS, _ROW_WORDS, strict=True)
        )
    )


def bypass_with_row(data: bytes, row: bytes) -> bytes:
    """The ExGFX region's :data:`BYPASS_BYTES` with ``row`` written into its
    sixteen words (:func:`bypass_word`), so that :func:`row_from_bypass`
    reads ``row`` back.

    **The enable bits follow the row.** A slot that names a file has its
    bit set in the AN2 word. Setting one puts every slot it gates in effect,
    so a word under it that names a file the row does not -- a file Lunar
    Magic was ignoring -- is rewritten as naming none. A bit is cleared only
    where this rewrite takes the last file out from under it; one that was
    set over slots naming nothing stays, as Lunar Magic's own setting. A
    word that already reads as ``row`` says is kept exactly, so a container
    rewritten with the row it holds is byte-identical.

    **A Layer 3 slot naming its own stock file names nothing.** ``GFX28`` in
    LG1 -- or the next three in LG2-LG4 (:data:`STOCK_LAYER3`) -- is what the
    slot holds without a row, so it is written as the tileset's and sets no
    bit, and :func:`row_from_bypass` reads it back as ``None``, which loads
    the same file. An AN2 word whose file part is ``$FFF`` -- no file here --
    is rewritten as the tool's no-file number under its flags before the
    bits go in, since ``$FFF`` under all three bits would be
    :data:`BYPASS_NONE`, the word that sets none."""
    words = _words(data)
    files = tuple(
        None if file is not None and STOCK_LAYER3.get(slot) == file else file
        for slot, file in zip(SLOTS, decode(row).files, strict=True)
    )
    gate = gates(words[_GATE_AT])
    named = 0
    for slot, file in zip(SLOTS, files, strict=True):
        if file is not None:
            named |= GATE_OF_SLOT[slot]
    wanted = gate | named
    out = list(words)
    emptied = 0
    for slot, file, index in zip(SLOTS, files, _ROW_WORDS, strict=True):
        held = words[index]
        if _in_effect(held, slot, wanted) == file:
            continue
        out[index] = bypass_word(file, held, slot)
        emptied |= GATE_OF_SLOT[slot] & ~named
    wanted &= ~emptied
    if wanted != gate:
        an2 = out[_GATE_AT]
        if an2 == BYPASS_NONE:
            an2 = BYPASS_NO_FILE
        elif an2 & BYPASS_FILE_MASK == BYPASS_NO_FILE_WIDE:
            an2 = an2 & BYPASS_FLAGS_MASK | BYPASS_NO_FILE
        out[_GATE_AT] = an2 & ~GATE_MASK | wanted
    return b"".join(word.to_bytes(2, "little") for word in out)


def container_row(container: Path) -> bytes:
    """The row a ``.mwl`` holds -- its eighth region, the ExGFX words
    (:data:`smw_tools.lunar_magic_container.BYPASS_SLOT`), read through the
    container's table -- and all :data:`INHERIT` for a container with no such
    region or one that is not the sixteen words."""
    data = read_slot(container.read_bytes(), BYPASS_SLOT)
    if data is None or len(data) != BYPASS_BYTES:
        return INHERIT_ROW
    return row_from_bypass(data)


def rows_from_containers(files: Mapping[int, Path]) -> dict[int, LevelGraphics]:
    """The rows the containers hold, by level: ``files`` is each level's
    Layer 1 container, and a level whose row keeps every slot is left out.
    Each file is read once however many levels share it."""
    held: dict[Path, bytes] = {}
    out: dict[int, LevelGraphics] = {}
    for level, path in sorted(files.items()):
        check_level(level)
        if path not in held:
            held[path] = container_row(path)
        record = decode(held[path])
        if not record.is_empty:
            out[level] = record
    return out


_DERIVED = (
    "; Derived by the build from the level containers -- the row each\n"
    "; level's .mwl keeps in its ExGFX slot. Not kept anywhere: it is written\n"
    "; into the merged tree on every build, and editing it changes nothing.\n"
)


def fragment_from_containers(
    game_dir: Path, romid: str, files: Mapping[int, Path] | None = None
) -> str | None:
    """The fragment's whole text for the rows the containers under
    ``game_dir`` hold, or ``None`` when no level has one -- which is the
    checkout, whose shipped copy names no level.

    Every level number is resolved to its Layer 1 container through
    :mod:`.levels`, for ``romid``'s release; ``files`` is that resolution
    given rather than read, for a caller whose pointer tables or containers
    are not all in the tree -- the editor's build, which places the levels a
    project adds.
    """
    if files is None:
        from .levels import containers_for

        files = {
            level: where.layer1
            for level, where in containers_for(game_dir, romid).items()
        }
    return derived_fragment(rows_from_containers(files))


def derived_fragment(rows: Mapping[int, LevelGraphics]) -> str | None:
    """The derived fragment's whole text for ``rows`` already read off the
    containers (:func:`rows_from_containers`), or ``None`` for none."""
    if not rows:
        return None
    return _DERIVED + fragment(rows)


def effective(
    record: LevelGraphics | None, *, fgbg_row: bytes, sprite_row: bytes
) -> tuple[int, ...]:
    """The eight files a level loads, in :data:`UPLOADED_SLOTS` order: the
    tileset's rows --
    ``fgbg_row`` the four bytes of ``FGAndBGGFXList`` its FG/BG tileset
    indexes, ``sprite_row`` the four of ``SpriteGFXList`` its sprite
    tileset indexes -- with ``record``'s named slots laid over them, which
    is exactly what the two stubs do. ``None`` is a level with no row.

    **The two rows are named rather than ordered.** They are both four bytes
    of the same type, so a call that swapped them would answer eight files
    that look like an answer and are not; a keyword is what makes the swap a
    ``TypeError`` instead."""
    if len(fgbg_row) != LAYER_SLOTS or len(sprite_row) != SPRITE_GRAPHICS_SLOTS:
        raise LevelGraphicsError("a tileset's row is four bytes for each list")
    stock = (*fgbg_row, *sprite_row)
    if record is None:
        return stock
    return tuple(
        one if own is None else own
        for own, one in zip(record.slot_files, stock, strict=True)
    )


def is_enabled(base: RomBase) -> bool:
    """Whether ``base`` carries the rows -- see :data:`FEATURE`."""
    return FEATURE in base.features


def rows_address(base: RomBase) -> int:
    """Where the rows are on ``base``: the head of the second graphics bank,
    four past the base's reservation bank."""
    bank = graphics_memory.graphics_bank(base) + graphics_memory.LEVEL_GRAPHICS_BANK
    return (bank << 16) | ROWS_OFFSET


def makes_compact(
    record: LevelGraphics | None,
    *,
    level_mode: int,
    format_of: Callable[[int], int | None],
) -> bool:
    """Whether a level of ``level_mode`` whose row is ``record`` is compact:
    its mode is one a compact level may be in (:data:`COMPACT_MODES`) and
    BG2 or BG3 names a file that ``format_of`` -- the files table's format,
    ``None`` for a number no file is under -- says is 4bpp. Exactly the
    cartridge's decision, made at the level's load."""
    if record is None or level_mode & 0x1F not in COMPACT_MODES:
        return False
    return any(
        (file := record.file(slot)) is not None
        and format_of(file) in SLOT_FORMATS[slot]
        for slot in COMPACT_SLOTS
    )
