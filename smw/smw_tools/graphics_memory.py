"""The managed graphics banks: the packer's arithmetic, restated for pricing.

Under the ``managed-graphics-memory`` feature (``Config/ManagedGraphicsMemory.asm``)
the 52 compressed graphics files stop being one placement and become a
**sequence**, packed into runs: the stock four banks ``$08``-``$0B`` whole, and
then the *graphics banks* -- ``Config/GraphicsBank.asm``, as many whole
expansion banks as the build asks for -- each from its head to its last byte.
A file that would run past the end of the run being filled is placed at the
start of the next, the packing never goes back, and the files a project adds
are packed after the game's own. Every label follows its file, and the loader
reads a ``$1000``-row files table -- a long pointer and a format byte per
twelve-bit file number -- at the head of the first graphics bank.

This module carries the packer's rules so a save can be priced where a build
would refuse it, without a build -- :func:`pack` over :func:`runs_for` is
exactly ``%SMW_ManagedGraphicsFit`` -- and the layout the config fixes, which
a test holds against the config's own literals and, build-gated, against a
real assemble: the files table's offset, the stubs' size, the per-level
graphics' block behind them when that feature is on, the runs.

**Nothing here declares where a file is.** They are read where the assembler
put them, through the files table and the build's own symbol file; what is
declared is the head, and the arithmetic that says where the rest will land.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from . import graphics
from .asm_defines import define
from .bases import RomBase
from .packing import lay_out
from .rom_image import BANK_RUN, pc_to_snes, snes_to_pc

#: The feature under which the graphics are packed, by id -- the same string
#: :data:`smw_tools.features.MANAGED_GRAPHICS_MEMORY` declares, spelled here
#: so this module's imports stay its own.
FEATURE = "managed-graphics-memory"

#: The asar defines the config guards: the switch, the first graphics bank
#: and how many banks the run takes.
DEFINE = "Define_SMW_ManagedGraphicsMemory"
BANK_DEFINE = "Define_SMW_GraphicsBank"
COUNT_DEFINE = "Define_SMW_GraphicsBankCount"

#: How many banks past a base's reservation bank the first graphics bank is
#: -- the :attr:`~smw_tools.features.Feature.bank_offset` the feature
#: declares, restated so this module can name the bank without importing it;
#: a test holds the two equal. One past the sprite bank, which is one past
#: the level bank: ``$13`` on a plain build, ``$14`` on ``sa1``.
BANK_OFFSET = 3

#: How many graphics banks a build takes when nobody has said.
DEFAULT_BANK_COUNT = 1

#: The bank above which the run may not reach: the work RAM mirror ends at
#: ``$3F``, and the loader's stubs run from the first bank.
LAST_USABLE_BANK = 0x3F

#: The file numbers, twelve bits. The game's own are ``$00``-``$33``; a
#: project may add ``$034``-``$FFE``. ``$FFF`` is the "no file" the upload
#: cache holds under the per-level graphics and never a file. How many the
#: game ships is :data:`smw_tools.graphics.FILE_NUMBERS`' own count, so the
#: two cannot come to disagree about where the added numbers start.
STOCK_FILES = len(graphics.FILE_NUMBERS)
FIRST_ADDED = STOCK_FILES
LAST_ADDED = 0xFFE
#: The one number in that range no level can name: Lunar Magic writes ``$7F``
#: into a container's ExGFX slot for "no file" (:mod:`smw_tools.level_graphics`
#: reads it as the tileset's), so a file numbered ``$7F`` could be added and
#: never loaded. Refused up front instead.
UNNAMEABLE = 0x7F
SENTINEL = 0xFFF
FILE_ROWS = define("Define_SMW_ManagedGraphicsFileRows")
FILE_ROW_BYTES = define("Define_SMW_ManagedGraphicsFileRowBytes")

#: The order the stock placement inserts its files, which is the order the
#: packing lays them: the two boot-time files first, then the numbered run.
STOCK_ORDER: tuple[int, ...] = (0x32, 0x33, *range(0x32))

#: The codes the format table speaks. ``0`` and ``1`` are a slot's worth of
#: tiles -- 128 of them, 3bpp the stock upload path and 4bpp the straight
#: copy the feature adds -- and are what a VRAM slot can load. ``2`` and
#: ``3`` are the shapes of the game's two boot-time files, which no slot
#: loads: the animated tiles' 384 tiles of 3bpp and the player's 744 of
#: 4bpp. ``4`` is animated tiles at 4bpp, of any length up to ``$3000``;
#: ``5`` a Layer 3 graphics slot's 2bpp tiles, up to ``$800``; ``6`` a Layer
#: 3 tilemap, two bytes an entry, ``$800``, ``$1000`` or ``$2000`` bytes --
#: the three shapes a Lunar Magic hack's files have that a length cannot
#: tell from the first four. ``7`` is animation frames: raw bytes no slot
#: loads, any multiple of ``$20`` up to ``$8000``, which only the level
#: animations' frames read (``docs/smw/level-animations.md``) -- a Lunar
#: Magic hack's alternate ExAnimation files.
FORMAT_3BPP = 0
FORMAT_4BPP = 1
FORMAT_ANIMATED = 2
FORMAT_PLAYER = 3
FORMAT_ANIMATED_4BPP = 4
FORMAT_LAYER3_TILES = 5
FORMAT_LAYER3_TILEMAP = 6
FORMAT_ANIMATION_FRAMES = 7

#: How far the two variable-length formats reach: the animated tiles' own
#: 384 tiles at 4bpp, and one Layer 3 graphics slot of VRAM.
ANIMATED_4BPP_LARGEST = 0x3000
LAYER3_TILES_LARGEST = 0x800
ANIMATION_FRAMES_LARGEST = 0x8000
#: A Layer 3 tilemap's three lengths: 32x32, 64x32 and 64x64 entries.
LAYER3_TILEMAP_SIZES: tuple[int, ...] = (0x800, 0x1000, 0x2000)


@dataclass(frozen=True)
class FileFormat:
    """One code of the format byte, and the lengths a file of it may
    decompress to: one of :attr:`sizes` where those are listed, otherwise
    any multiple of :attr:`step` up to :attr:`largest`."""

    code: int
    #: What it is, in the words a message uses.
    name: str
    sizes: tuple[int, ...] = ()
    step: int = 0
    largest: int = 0

    def fits(self, size: int) -> bool:
        """Whether a file of ``size`` decompressed bytes is this format's."""
        if self.sizes:
            return size in self.sizes
        return 0 < size <= self.largest and size % self.step == 0

    @property
    def most(self) -> int:
        """The longest file of this format: a new file's length."""
        return max(self.sizes) if self.sizes else self.largest

    @property
    def spelled(self) -> str:
        """The lengths, for a message: ``$C00``, or ``a multiple of $20 up
        to $3000``."""
        if self.sizes:
            listed = [f"${one:X}" for one in self.sizes]
            if len(listed) == 1:
                return listed[0]
            return f"{', '.join(listed[:-1])} or {listed[-1]}"
        return f"a multiple of ${self.step:X} up to ${self.largest:X}"


#: Every code, with its lengths. The fixed sizes are taken from
#: :mod:`smw_tools.graphics` rather than restated.
FORMATS: dict[int, FileFormat] = {
    FORMAT_3BPP: FileFormat(FORMAT_3BPP, "3bpp, 128 tiles", (graphics.DEFAULT_SIZE,)),
    FORMAT_4BPP: FileFormat(FORMAT_4BPP, "4bpp, 128 tiles", (graphics.SLOT_BYTES,)),
    FORMAT_ANIMATED: FileFormat(
        FORMAT_ANIMATED,
        "animated tiles, 3bpp",
        (graphics.decompressed_size(graphics.ANIMATED_TILES_FILE),),
    ),
    FORMAT_PLAYER: FileFormat(
        FORMAT_PLAYER,
        "the player's tiles",
        (graphics.decompressed_size(graphics.PLAYER_FILE),),
    ),
    FORMAT_ANIMATED_4BPP: FileFormat(
        FORMAT_ANIMATED_4BPP,
        "animated tiles, 4bpp",
        step=graphics.TileFormat.PLANAR_4BPP.tile_bytes,
        largest=ANIMATED_4BPP_LARGEST,
    ),
    FORMAT_LAYER3_TILES: FileFormat(
        FORMAT_LAYER3_TILES,
        "Layer 3 tiles, 2bpp",
        step=graphics.TileFormat.PLANAR_2BPP.tile_bytes,
        largest=LAYER3_TILES_LARGEST,
    ),
    FORMAT_LAYER3_TILEMAP: FileFormat(
        FORMAT_LAYER3_TILEMAP, "Layer 3 tilemap", LAYER3_TILEMAP_SIZES
    ),
    FORMAT_ANIMATION_FRAMES: FileFormat(
        FORMAT_ANIMATION_FRAMES,
        "animation frames",
        step=graphics.TileFormat.PLANAR_4BPP.tile_bytes,
        largest=ANIMATION_FRAMES_LARGEST,
    ),
}

#: The two codes a VRAM graphics slot -- FG1-FG3, BG1-BG3, SP1-SP4 -- loads.
SLOT_FORMATS: tuple[int, ...] = (FORMAT_3BPP, FORMAT_4BPP)

#: The formats a project's own file may declare, which is what the formats
#: fragment carries: every code but two. A 3bpp slot file is every row's
#: default and is left out of the fragment rather than declared, and the
#: player's shape is the game's own file's and nothing a project adds --
#: ``Config/ManagedGraphicsMemory.asm``'s macro refuses the same two.
DECLARED_FORMATS: tuple[int, ...] = (
    FORMAT_4BPP,
    FORMAT_ANIMATED,
    FORMAT_ANIMATED_4BPP,
    FORMAT_LAYER3_TILES,
    FORMAT_LAYER3_TILEMAP,
    FORMAT_ANIMATION_FRAMES,
)

#: The formats a file a project adds may be: the declared ones and the
#: default.
ADDED_FORMATS: tuple[int, ...] = (FORMAT_3BPP, *DECLARED_FORMATS)

#: The game's own files that have one shape whatever a project does
#: (``SMW_ManagedGraphicsStockRow`` in the config, which refuses a format
#: for any of them): ``GFX27``'s packed Mode 7 characters, the 2bpp Layer 3
#: files, ``GFX30`` -- half a slot whose other half the upload reads out of
#: whatever the buffer last held, which the 3bpp expansion and the 4bpp copy
#: read differently -- and the player's ``GFX32``.
FIXED_STOCK = frozenset({0x27, 0x28, 0x29, 0x2A, 0x2B, 0x2F, 0x30, 0x32})

#: ``GFX31`` is decompressed over ``GFX01``'s first 64 tiles after the
#: special world, on whichever path ``GFX01`` takes, so the two are always
#: one depth; the config refuses a declaration that parts them.
STOCK_PAIR: tuple[int, int] = (0x01, 0x31)


def stock_default_format(number: int) -> int:
    """The format byte stock file ``number``'s row carries when nothing is
    declared for it: the boot-time files' own shapes, and the 3bpp slot code
    for every other, whose slot path decides what it is."""
    graphics.check_number(number)
    if number == graphics.PLAYER_FILE:
        return FORMAT_PLAYER
    if number == graphics.ANIMATED_TILES_FILE:
        return FORMAT_ANIMATED
    return FORMAT_3BPP


def stock_wide_format(number: int) -> int | None:
    """The one format a project with the managed graphics may declare for
    stock file ``number`` -- 4bpp for a 3bpp slot file and ``GFX31``, the
    animated tiles at 4bpp for ``GFX33`` -- or ``None`` for a file of
    :data:`FIXED_STOCK`. Every path that reads such a file takes it at
    4bpp: the slot upload copies it whole, and the routines that read
    ``GFX00``, ``GFX0B``, ``GFX0F``, ``GFX14`` and ``GFX21`` as 3bpp data
    are handed it folded back
    ([managed-graphics-memory.md](../../docs/smw/managed-graphics-memory.md))."""
    graphics.check_number(number)
    if number in FIXED_STOCK:
        return None
    if number == graphics.ANIMATED_TILES_FILE:
        return FORMAT_ANIMATED_4BPP
    return FORMAT_4BPP


def stock_size(number: int, code: int) -> int:
    """What stock file ``number`` decompresses to in format ``code``: its
    shipped length in its default, a third more in its wide format, and a
    :class:`GraphicsMemoryError` for a code it cannot be."""
    if code == stock_default_format(number):
        return graphics.decompressed_size(number)
    wide = graphics.wide_size(number)
    if code != stock_wide_format(number) or wide is None:
        raise GraphicsMemoryError(
            f"{graphics.file_name(number)} cannot be format {code}: "
            + _stock_formats_spelled(number)
        )
    return wide


def stock_format_for_size(number: int, size: int) -> int | None:
    """The format a raw stock file ``number`` of ``size`` bytes is, read off
    its length -- which a stock file's role makes unambiguous, as an added
    file's is not -- or ``None`` for a length it cannot have."""
    if size == graphics.decompressed_size(number):
        return stock_default_format(number)
    wide = stock_wide_format(number)
    if wide is not None and size == graphics.wide_size(number):
        return wide
    return None


def _stock_formats_spelled(number: int) -> str:
    wide = stock_wide_format(number)
    if wide is None:
        return "it has only the shape the game ships it in"
    return (
        f"it is format {stock_default_format(number)} as shipped, or "
        f"{wide} ({FORMATS[wide].name}) under the managed graphics"
    )


def check_stock_formats(by_number: Mapping[int, int]) -> None:
    """Refuse declared stock formats the config would refuse: a format a
    file cannot be, and :data:`STOCK_PAIR` parted."""
    for number, code in by_number.items():
        if number in graphics.FILE_NUMBERS and code != stock_default_format(number):
            stock_size(number, code)
    first, second = STOCK_PAIR
    wide = [
        n
        for n in STOCK_PAIR
        if by_number.get(n, stock_default_format(n)) != stock_default_format(n)
    ]
    if len(wide) == 1:
        raise GraphicsMemoryError(
            f"{graphics.name_for(first)} and {graphics.name_for(second)} are one "
            f"depth: {graphics.name_for(second)} replaces "
            f"{graphics.name_for(first)}'s first 64 tiles after the special world, "
            f"so both are 4bpp or neither is"
        )

#: The head of the first graphics bank, as offsets from the bank's base,
#: exactly as ``Config/ManagedGraphicsMemory.asm`` and ``Config/GraphicsBank.asm``
#: state them -- a test holds the files to these. The run starts past the
#: RATS tag; the files table is ``$1000`` rows of four bytes -- the file's
#: long pointer, then its format byte -- then the stubs, then the streams.
#: When the per-level graphics are on, the **second** bank's head is fixed
#: too: their rows and stubs (:data:`LEVEL_GRAPHICS_BYTES`) from past its
#: RATS tag, then that bank's streams -- the rows are ``$4000`` bytes beside
#: the files table's ``$4000``, more than one bank holds.
#:
#: The sizes are read from the files that emit them and assert them
#: (:mod:`smw_tools.asm_defines`), rather than restated here: where the
#: streams start follows from them, so a second copy is a head this side
#: would place a file at and the assembler would not.
FILES_OFFSET = BANK_RUN
FILES_BYTES = FILE_ROWS * FILE_ROW_BYTES
STUBS_OFFSET = FILES_OFFSET + FILES_BYTES
STUB_BYTES = define("Define_SMW_ManagedGraphicsStubBytes")
HEAD_BYTES = FILES_BYTES + STUB_BYTES
STREAMS_OFFSET = BANK_RUN + HEAD_BYTES
#: The per-level graphics' block at the second bank's head: their rows and
#: their stubs (``Config/LevelGraphics.asm``), the feature that puts it
#: there, and how many banks a cartridge with it needs at least.
LEVEL_GRAPHICS_FEATURE = "level-graphics"
LEVEL_GRAPHICS_BANK = 1
LEVEL_GRAPHICS_OFFSET = BANK_RUN
LEVEL_GRAPHICS_BYTES = define("Define_SMW_LevelGraphicsBlockBytes")
LEVEL_GRAPHICS_MIN_BANKS = LEVEL_GRAPHICS_BANK + 1
BANK_END = 0xFFFF

#: The role the files table is declared under
#: (:data:`smw_tools.features.MANAGED_GRAPHICS_MEMORY`).
FILES_ROLE = "graphics_files"

#: The two fragments the editor regenerates, relative to the game folder,
#: and the grammar of their lines.
ADDED_FRAGMENT = Path("graphics/added/added-graphics.asm")
FORMATS_FRAGMENT = Path("graphics/added/formats.asm")
_ADDED_LINE = re.compile(r"^\s*%SMW_AddedGraphics\(\s*GFX([0-9A-F]{2,3})\s*\)")
_FORMAT_LINE = re.compile(
    r"^\s*%SMW_GraphicsFormat\(\s*GFX([0-9A-F]{2,3})\s*,\s*(\d+)\s*\)"
)


class GraphicsMemoryError(ValueError):
    """A packing the graphics banks cannot make."""


class GraphicsMemoryFull(GraphicsMemoryError):
    """A file found no run: what the build would refuse at."""

    def __init__(self, number: int, size: int, over: int) -> None:
        self.number = number
        self.size = size
        #: How many bytes found no run, this file and everything after it.
        self.over = over
        super().__init__(
            f"{graphics.name_for(number)} ({size:,} bytes) fits no run of the "
            f"graphics "
            f"banks; {over:,} bytes have nowhere to go"
        )


@dataclass(frozen=True)
class Run:
    """One run of ROM the managed graphics pack files into.

    The first run spans four banks, and a file may straddle a bank boundary
    inside it as the shipped files do -- the decompressor follows the bank
    -- so its addresses are LoROM's, ``$08FFFF`` followed by ``$098000``, and
    its size is counted in the image's bytes rather than as a difference of
    addresses. :func:`advance` is the cursor's step.
    """

    #: Its 24-bit SNES address, and one past its last byte.
    start: int
    end: int

    @property
    def size(self) -> int:
        """How many bytes of the image the run holds."""
        return snes_to_pc(self.end - 1) + 1 - snes_to_pc(self.start)

    @property
    def bank(self) -> int:
        return self.start >> 16

    def holds(self, address: int) -> bool:
        """Whether ``address`` falls inside this run."""
        return self.start <= address < self.end


#: The first run: the stock four banks whole. Literal, exactly as
#: ``Config/ManagedGraphicsMemory.asm`` states it; a test holds the two
#: against each other and against every ROM map.
RUN0 = Run(0x088000, 0x0C0000)


@dataclass(frozen=True)
class Placement:
    """One file, where the packer put it."""

    #: Which run, by index into the runs the packer was given.
    run: int
    #: Its 24-bit SNES address, where its label lands.
    address: int
    size: int

    @property
    def end(self) -> int:
        """One past its last byte, LoROM's way -- see :func:`advance`."""
        return advance(self.address, self.size)


def is_managed(base: RomBase) -> bool:
    """Whether ``base``'s graphics are packed -- see :func:`pack`."""
    return FEATURE in base.features


def graphics_bank(base: RomBase) -> int:
    """The first graphics bank on ``base``: three past its reservation bank,
    ``$13`` on a plain build and ``$14`` on ``sa1``."""
    return base.reservation_bank + BANK_OFFSET


def bank_count_define(banks: int) -> tuple[str, str]:
    """The ``--define`` pair that asks the assembler for ``banks`` graphics
    banks, in the shape :func:`smw_tools.build.build_rom` takes. The default
    count needs none, and the config refuses fewer than one."""
    if banks < 1:
        raise GraphicsMemoryError("the managed graphics need at least one bank")
    return (COUNT_DEFINE, str(banks))


def minimum_bank_count(base: RomBase) -> int:
    """The fewest graphics banks ``base`` builds with, and the count the
    config defaults to: one, or two where the per-level graphics' rows take
    the second bank's head."""
    if LEVEL_GRAPHICS_FEATURE in base.features:
        return LEVEL_GRAPHICS_MIN_BANKS
    return DEFAULT_BANK_COUNT


def last_bank(base: RomBase, banks: int | None = None) -> int:
    """The highest bank ``banks`` graphics banks reach on ``base`` -- by
    default :func:`minimum_bank_count`'s."""
    if banks is None:
        banks = minimum_bank_count(base)
    if banks < 1:
        raise GraphicsMemoryError("the managed graphics need at least one bank")
    found = graphics_bank(base) + banks - 1
    if found > LAST_USABLE_BANK:
        raise GraphicsMemoryError(
            f"{banks} graphics banks from ${graphics_bank(base):02X} reach "
            f"${found:02X}, past bank ${LAST_USABLE_BANK:02X} where the work "
            f"RAM mirror ends"
        )
    return found


def streams_offset(base: RomBase, index: int) -> int:
    """Where the packed streams start in graphics bank ``index`` on ``base``:
    behind the managed head in the first, behind the per-level graphics'
    block in the second when ``base`` carries that feature, and past the
    RATS tag everywhere else."""
    if index == 0:
        return STREAMS_OFFSET
    if index == LEVEL_GRAPHICS_BANK and LEVEL_GRAPHICS_FEATURE in base.features:
        return LEVEL_GRAPHICS_OFFSET + LEVEL_GRAPHICS_BYTES
    return BANK_RUN


def runs_for(base: RomBase, banks: int | None = None) -> tuple[Run, ...]:
    """The runs ``base``'s packer fills, in order: the stock four banks, then
    each of ``banks`` graphics banks -- by default :func:`minimum_bank_count`
    -- each from behind its head (:func:`streams_offset`). Fewer banks than
    the minimum is refused, as the config refuses it.

    A graphics bank's run ends *at* the bank's last byte rather than past it:
    ``%SMW_ManagedGraphicsFit`` measures against ``$xxFFFF`` and the fill
    stops there, so that one byte is never packed into and the run is a byte
    shorter than the bank behind the tag.
    """
    if banks is None:
        banks = minimum_bank_count(base)
    if banks < minimum_bank_count(base):
        raise GraphicsMemoryError(
            f"{base.id} with these features needs at least "
            f"{minimum_bank_count(base)} graphics banks, not {banks}"
        )
    first = graphics_bank(base)
    last_bank(base, banks)
    runs = [RUN0]
    for index in range(banks):
        bank = (first + index) << 16
        runs.append(Run(bank | streams_offset(base, index), bank | BANK_END))
    return tuple(runs)


def order(added: Iterable[int] = ()) -> tuple[int, ...]:
    """The order the packing lays the files: the stock ones as the placement
    inserts them, then the added numbers ascending."""
    extra = sorted(set(added))
    for number in extra:
        check_added_number(number)
    return (*STOCK_ORDER, *extra)


def check_added_number(number: int) -> None:
    if not FIRST_ADDED <= number <= LAST_ADDED:
        raise GraphicsMemoryError(
            f"{graphics.name_for(number)} cannot be an added file: the game's "
            f"own are {graphics.name_for(0)}-{graphics.name_for(STOCK_FILES - 1)}, "
            f"an added one is {graphics.name_for(FIRST_ADDED)}-"
            f"{graphics.name_for(LAST_ADDED)}, and ${SENTINEL:03X} is "
            f"never a file"
        )
    if number == UNNAMEABLE:
        raise GraphicsMemoryError(
            f"{graphics.name_for(UNNAMEABLE)} cannot be an added file: a level "
            f"container "
            f"spells 'no file' as ${UNNAMEABLE:02X} in its ExGFX slot, so no "
            f"level could ever name it"
        )


def addable(number: int) -> bool:
    """Whether ``number`` may be an added file (:func:`check_added_number`)."""
    try:
        check_added_number(number)
    except GraphicsMemoryError:
        return False
    return True


def advance(address: int, size: int) -> int:
    """``address`` plus ``size`` bytes of image, LoROM's way: a step off the
    end of a bank lands at the next bank's ``$8000``, which is where the
    assembler's cursor goes with the bank-crossing check off."""
    return pc_to_snes(snes_to_pc(address) + size)


def pack(sizes: Mapping[int, int], runs: tuple[Run, ...]) -> dict[int, Placement]:
    """Lay the files of ``sizes`` into ``runs`` the way the managed banks do.

    ``sizes`` is compressed size by file number, and must hold every stock
    number; any number past them is an added file. The packer's own
    arithmetic (``%SMW_ManagedGraphicsFit``): stock files in the placement's
    order and then added numbers ascending, back to back from the first
    run's start; a file that would run past the end of the run being filled
    moves the packing to the next run; the packing never goes back. A file
    left over when the runs are spent is :class:`GraphicsMemoryFull`, which
    is what the build refuses at.

    The fit is the assembler's own test, ``pc()+size > end`` over the SNES
    address, which is exact for every file shorter than a bank -- and the
    step after a file is :func:`advance`, so a file that ends at a bank's
    edge inside the first run is followed at the next bank's start, as the
    assembler follows it.

    ``runs`` is the cartridge's -- :func:`runs_for`. The result is by file
    number, each where its label lands.
    """
    missing = [n for n in STOCK_ORDER if n not in sizes]
    if missing:
        raise GraphicsMemoryError(
            "no size for the stock files "
            + ", ".join(graphics.name_for(n) for n in missing)
        )
    laid = lay_out(
        order(n for n in sizes if n >= STOCK_FILES),
        lambda number: sizes[number],
        runs,
        step=advance,
    )
    if laid.leftover:
        number, size = laid.leftover[0]
        raise GraphicsMemoryFull(
            number, size, sum(each for _number, each in laid.leftover)
        )
    return {
        slot.item: Placement(run=slot.run, address=slot.address, size=slot.size)
        for slot in laid.placed
    }


def free_address(placed: Mapping[int, Placement], runs: tuple[Run, ...]) -> int:
    """Where the packed data ends -- ``SMW_ManagedGraphics_Free`` -- for a
    packing :func:`pack` made: one past the last file, or the first run's
    start with nothing packed."""
    if not placed:
        return runs[0].start
    last = max(placed.values(), key=lambda one: (one.run, one.address))
    return last.end


def spare(placed: Mapping[int, Placement], runs: tuple[Run, ...]) -> int:
    """How many bytes the packing has left: the rest of the run it ended in
    and every run after it. What one more byte of any file may take before
    the next run boundary moves a file along; a file that crosses one wastes
    the tail of the run it left, so this is an upper bound."""
    if not placed:
        return sum(run.size for run in runs)
    last = max(placed.values(), key=lambda one: (one.run, one.address))
    left = snes_to_pc(runs[last.run].end - 1) + 1 - snes_to_pc(last.end)
    return left + sum(run.size for run in runs[last.run + 1 :])


def player_files_share_a_bank(placed: Mapping[int, Placement]) -> bool:
    """Whether GFX33 ends in the bank GFX32 starts in, which the build
    asserts: the boot-time decompression of the pair reads GFX32 with the
    bank GFX33's stream ended in, so a packing that parts them is refused
    by the assembler and should be refused before it."""
    return (placed[0x33].end - 1) >> 16 == placed[0x32].address >> 16


def asset_relative(directory: str, number: int) -> Path:
    """An added file's stream within an assets root, ``GFX/SMW_U/GFX34.lz2``
    or ``GFX/SMW_U/GFX1A3.lz2``:
    the same path rule the stock files follow (:func:`graphics.baseline_relative`),
    for the numbers that function refuses because no set ships them. The
    suffix names the family of the set, as for the stock files."""
    check_added_number(number)
    family = graphics.family_for_set(directory)
    name = graphics.name_for(number)
    return Path("GFX") / directory / f"{name}.{family.name.lower()}"


def file_format(fmt: int) -> FileFormat:
    """Format code ``fmt``'s :class:`FileFormat`, or a
    :class:`GraphicsMemoryError` for a code the table does not speak."""
    try:
        return FORMATS[fmt]
    except KeyError:
        known = ", ".join(f"{one.code} ({one.name})" for one in FORMATS.values())
        raise GraphicsMemoryError(
            f"no graphics format {fmt}; there are {known}"
        ) from None


def fits(fmt: int, size: int) -> bool:
    """Whether a file of format ``fmt`` may decompress to ``size`` bytes --
    the length of its raw form."""
    return file_format(fmt).fits(size)


def check_size(fmt: int, size: int) -> None:
    """Refuse a raw form of ``size`` bytes for a file of format ``fmt``."""
    found = file_format(fmt)
    if not found.fits(size):
        raise GraphicsMemoryError(
            f"a file of format {fmt} ({found.name}) is {found.spelled} bytes, "
            f"not ${size:X}"
        )


def largest_size(fmt: int) -> int:
    """The longest a file of format ``fmt`` decompresses to: what a new
    file of it is made at."""
    return file_format(fmt).most


def formats_fitting(size: int) -> tuple[int, ...]:
    """Every format an added file of ``size`` bytes could be, in code
    order: a length alone settles a file's format only where this is one.
    Never animation frames, which only the level animations' import names."""
    return tuple(
        code
        for code in ADDED_FORMATS
        if code != FORMAT_ANIMATION_FRAMES and FORMATS[code].fits(size)
    )


def _spelled(digits: str) -> int:
    """The number a fragment's ``GFX`` name spells, refusing a spelling the
    files table never asks for -- ``GFX034`` for ``GFX34`` -- since the
    assembler would refuse the line too."""
    number = int(digits, 16)
    if graphics.name_for(number) != f"GFX{digits}":
        raise GraphicsMemoryError(
            f"GFX{digits} is not how file ${number:03X} is spelled: "
            f"{graphics.name_for(number)}"
        )
    return number


def _named(digits: str) -> int:
    """:func:`_spelled`, for a line only an added file may have."""
    number = _spelled(digits)
    check_added_number(number)
    return number


def _check_declared(number: int, fmt: int) -> None:
    """Refuse a formats-fragment line the config would refuse: for one of
    the game's own files anything but its wide format, for an added file a
    number it cannot be or a code it may not declare."""
    if number in graphics.FILE_NUMBERS:
        wide = stock_wide_format(number)
        if fmt != wide:
            raise GraphicsMemoryError(
                f"{graphics.name_for(number)} declares format {fmt}: "
                + _stock_formats_spelled(number)
            )
        return
    check_added_number(number)
    if fmt not in DECLARED_FORMATS:
        declared = ", ".join(str(one) for one in DECLARED_FORMATS)
        raise GraphicsMemoryError(
            f"{graphics.name_for(number)} declares format {fmt}: the "
            f"formats fragment declares {declared}, and a file it leaves "
            f"out is 3bpp"
        )


def added_numbers(text: str) -> list[int]:
    """The file numbers ``text`` -- an added-graphics fragment -- lists, in
    its order. Refuses a number that cannot be added, or one spelled other
    than :func:`smw_tools.graphics.name_for` spells it."""
    return [
        _named(match.group(1))
        for line in text.splitlines()
        if (match := _ADDED_LINE.match(line))
    ]


def formats(text: str) -> dict[int, int]:
    """File number -> format for every line of ``text``, a formats fragment.
    A number left out is its default -- 3bpp for an added file, the shape
    the game ships for a stock one -- and a line the config would refuse is
    refused (:func:`_check_declared`): a stock file declares only its wide
    format (:func:`stock_wide_format`)."""
    found: dict[int, int] = {}
    for line in text.splitlines():
        match = _FORMAT_LINE.match(line)
        if match is None:
            continue
        number, fmt = _spelled(match.group(1)), int(match.group(2))
        _check_declared(number, fmt)
        if number in found:
            raise GraphicsMemoryError(
                f"{graphics.name_for(number)} declares a format twice"
            )
        found[number] = fmt
    return found


def added_rows(numbers: Iterable[int]) -> list[str]:
    """The added-graphics fragment's lines for ``numbers``, ascending, one
    ``%SMW_AddedGraphics(GFXnnn)`` each -- what the editor writes."""
    return [
        f"%SMW_AddedGraphics({graphics.name_for(n)})\n" for n in sorted(set(numbers))
    ]


def format_rows(by_number: Mapping[int, int]) -> list[str]:
    """The formats fragment's lines: one ``%SMW_GraphicsFormat(GFXnnn, code)``
    per file whose format code is not its default -- the ordinary 3bpp
    slot's for an added file, the shipped shape for a stock one --
    ascending; a file at its default is left out, which is what the grammar
    reads. A code a file may not be is refused, and so is
    :data:`STOCK_PAIR` parted (:func:`check_stock_formats`)."""
    for number, fmt in by_number.items():
        if number in graphics.FILE_NUMBERS:
            continue
        if fmt not in ADDED_FORMATS:
            raise GraphicsMemoryError(
                f"{graphics.name_for(number)} cannot be format {fmt}: an added "
                f"file is one of {', '.join(map(str, ADDED_FORMATS))}"
            )
    check_stock_formats(by_number)
    return [
        f"%SMW_GraphicsFormat({graphics.name_for(n)}, {fmt})\n"
        for n, fmt in sorted(by_number.items())
        if fmt != _default_format(n)
    ]


def _default_format(number: int) -> int:
    if number in graphics.FILE_NUMBERS:
        return stock_default_format(number)
    return FORMAT_3BPP


def check_streams(game_dir: Path, assets_dir: Path, directory: str) -> None:
    """Refuse a stream whose length its declared format does not allow: every
    added file, and every stock file the formats fragment declares.

    **The cartridge trusts the build for this.** The decompressor stops only
    at a stream's own end, and each format's buffer is exactly its longest
    file: a longer tilemap runs on from the tilemap buffer in bank ``$7F``,
    longer Layer 3 tiles out of the decompression buffer, longer animated
    tiles past ``AnimatedTiles`` -- and a stock file declared 4bpp but still
    3bpp, or the other way about, is uploaded through the wrong path. So
    every build of the managed graphics decompresses each stream the
    added-graphics fragment under ``game_dir`` lists and each stock stream
    the formats fragment names, from ``assets_dir``'s ``directory`` set, and
    checks it against its format -- an added file the fragment leaves out
    being 3bpp. A stock file the fragment leaves out is the stream the set
    ships or one the editor compiled at that file's own length, and is not
    decompressed again.
    """
    added = game_dir / ADDED_FRAGMENT
    declared = game_dir / FORMATS_FRAGMENT
    by_number = (
        formats(declared.read_text(encoding="utf-8")) if declared.exists() else {}
    )
    numbers = (
        added_numbers(added.read_text(encoding="utf-8")) if added.exists() else []
    )
    from . import compression

    family = graphics.family_for_set(directory)
    stock = sorted(n for n in by_number if n in graphics.FILE_NUMBERS)
    for number in (*stock, *numbers):
        if number in graphics.FILE_NUMBERS:
            relative = graphics.baseline_relative(directory, number)
            allowed = [stock_size(number, by_number[number])]
        else:
            relative = asset_relative(directory, number)
            allowed = []
        stream = assets_dir / relative
        if not stream.exists():
            continue  # The assembler names a missing stream itself.
        raw, _consumed = compression.decompress(stream.read_bytes(), family)
        name = graphics.name_for(number)
        if allowed:
            if len(raw) not in allowed:
                raise GraphicsMemoryError(
                    f"{name} decompresses to ${len(raw):X} bytes: it is declared "
                    f"format {by_number[number]} "
                    f"({FORMATS[by_number[number]].name}), ${allowed[0]:X} bytes"
                )
            continue
        try:
            check_size(by_number.get(number, FORMAT_3BPP), len(raw))
        except GraphicsMemoryError as error:
            raise GraphicsMemoryError(
                f"{name} decompresses to ${len(raw):X} bytes: {error}"
            ) from None
