"""Reading a cartridge image.

Byte arithmetic over a ROM and nothing else: every function here takes an image
and an :class:`~shiny_mushroom.addresses.Addresses` and hands back what the
image says -- where a level's streams start and end, which rows a table holds,
where there is room. The writes that would make it say something else are
:mod:`shiny_mushroom.rom_patches`'. Nothing here runs the game, holds a core or
reads a savestate.

Offsets are into the **headerless** image (:func:`headerless`).

**A table is believed only when the role says where it is and the image is
running the code that reads it**; :func:`_hooked` is what asks the second half,
and every relocated-table feature here goes through it.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from shiny_mushroom.addresses import (
    CAMERA_LOWEST_Y,
    CAMERA_SETTLED_Y,
    ENTRANCE_SCREEN,
    ENTRANCE_X_INDEX,
    ENTRANCE_Y_INDEX,
    INITIAL_Y_POSITIONS,
    L2_OFFSET_SHIFT,
    L2_SCROLL_SETTINGS,
    LAYER2_PAGED_BACKGROUND,
    LEVEL_MODE_COUNT,
    LEVEL_SLOTS,
    MAP16_DEF_SIZE,
    MAP16_TILE_COUNT,
    MAX_OBJECT_RECORDS,
    SPRITE_BANK_LENGTH,
    SPRITE_BANK_OPCODE,
    SPRITE_BANK_STORE,
    Addresses,
    layer2_bank_is_background,
    layer2_bank_is_paged,
    read_long,
    read_word,
)
from shiny_mushroom.header import HEADER_SIZE
from shiny_mushroom.hexnum import hexnum
from shiny_mushroom.level_geometry import PlayerPosition
from shiny_mushroom.level_tables import (
    ARRIVALS,
    EXTENDED_HEADER,
    LAYER3,
    LEVEL_DIMENSIONS,
    LUNAR_MAGIC,
    SECONDARY_HEADER,
    LevelTableGroup,
)
from shiny_mushroom.level_tables import bytes_of as level_table_bytes
from shiny_mushroom.level_tables import tables as level_tables
from shiny_mushroom.objects import record_size
from shiny_mushroom.secondary_entrances import COUNT as SECONDARY_ENTRANCE_COUNT
from shiny_mushroom.sprites import stream_end
from smw_tools import custom_tiles, graphics, graphics_memory, level_graphics
from smw_tools.arrivals import TABLE_BYTES as ARRIVAL_TABLE_BYTES
from smw_tools.arrivals import Arrival
from smw_tools.features import LEVEL_DIMENSIONS as LIST_FEATURE
from smw_tools.rom_image import COPIER_HEADER_SIZE, has_copier_header

if TYPE_CHECKING:
    pass


def _long(address: int) -> tuple[int, int, int]:
    """A 24-bit address as the three bytes a ``JSL``/``JML`` operand needs."""
    return (address & 0xFF, (address >> 8) & 0xFF, (address >> 16) & 0xFF)


#: The opcode every one of the framework's hooks is: ``JSL``, which is what a
#: same-size hook has to be to stand in for the stock code it replaces.
HOOK_OPCODE = 0x22


def _hooked(
    rom: bytes, site: int, *, target: int | None = None, where: Addresses
) -> bool:
    """Whether ``rom`` actually has the hook at ``site`` -- the ``JSL``
    opcode, and where given, the stub address it calls.

    **The rule every feature that moves a table keeps**: a table is believed
    only when the role says where it is *and* the image is running the code
    that reads it. The role comes from the project's build -- its symbol
    file for where, its build record for which features
    (:attr:`shiny_mushroom.project.Project.features`) -- so a switch moved
    since the last build already declares nothing. What is left is the image
    disagreeing with that record: a cartridge rebuilt elsewhere or put back
    by hand, and a build whose symbol file has gone, where the declared
    literals answer for a layout nobody assembled. The stock code is then
    the truth, and patching a table the game does not read would write over
    whatever the level bank holds instead.

    ``False`` for a site outside the image, so an address that does not
    reach this cartridge is the same answer as a cartridge without the hook.
    """
    try:
        at = where.offset(site)
    except ValueError:
        return False
    hook = bytes((HOOK_OPCODE,) if target is None else (HOOK_OPCODE, *_long(target)))
    return rom[at : at + len(hook)] == hook


#: The shortest run of ``$FF`` :func:`free_space` will hand out, whatever the
#: caller asked for. A short run of ``$FF`` turns up inside ordinary data all the
#: time; a long one is the build's freespace fill, and telling them apart is the
#: only thing this number does.
FREE_RUN_MINIMUM = 64


def headerless(image: bytes) -> bytes:
    """A cartridge image with any copier header taken off the front.

    Every offset in this module is into the **headerless** image, which is what
    the emulator's ``SNES_PRG_ROM`` holds -- Mesen strips the header as it loads.
    A ``.smc`` dump read straight off disk still has it, and 512 bytes of skew
    turns a patch into an edit of whatever happens to be there.
    """
    return image[COPIER_HEADER_SIZE:] if has_copier_header(image) else image


def headered(image: bytes) -> bytes:
    """``image`` with a copier header on the front, adding one if it has none.

    The inverse of :func:`headerless`, for the one direction that is not the
    editor's own: something outside it wants the older spelling of the same
    cartridge. An image that already has one is handed back as it is, because
    that is what was asked for.

    **The 512 bytes added are zero.** What detects a header is the length --
    :func:`~smw_tools.rom_image.has_copier_header` and every emulator ask that
    and only that -- and the fields the block once held describe a floppy
    copier's idea of the dump, which no cartridge is.
    """
    return image if has_copier_header(image) else bytes(COPIER_HEADER_SIZE) + image


def layer1_start(rom: bytes, level: int, *, where: Addresses) -> int:
    """Where ``level``'s Layer 1 data starts, as an offset into the image.

    Resolved the way the game resolves it -- through the cartridge's own pointer
    table -- rather than from a cached copy in RAM, so a patched table is
    followed like any other edit. The running pointer at ``$7E0065`` is no use
    for this: the loader advances it as it reads, so by the time a load is over
    it points past the data.

    The handful of levels the cart resolves dynamically rather than through the
    table -- Chocolate Island 2 picks a sublevel from the player's progress --
    resolve here to the entry the table holds, which is not necessarily the one
    a given load used.
    """
    entry = where.offset(where.layer1_pointers + level * 3)
    return where.offset(read_long(rom, entry))


def layer2_is_background(rom: bytes, level: int, *, where: Addresses) -> bool:
    """Whether ``level``'s Layer 2 is a background rather than an object stream.

    One byte of the cartridge decides it -- the bank of the Layer 2 pointer,
    ``$FF`` for a background -- and it has to be read here rather than out of
    the loaded machine, because ``LoadSublevel`` replaces that bank with the
    background data's own as soon as it has tested it. After a load there is
    nothing in RAM still saying which kind the level had.
    """
    entry = where.offset(where.layer2_pointers + level * 3)
    return layer2_bank_is_background(rom[entry + 2])


def layer2_is_paged(rom: bytes, level: int, *, where: Addresses) -> bool:
    """Whether ``level``'s Layer 2 is a paged background -- an added level
    file's own, its tiles' pages in a second plane (:data:`LAYER2_PAGED_BACKGROUND`)."""
    entry = where.offset(where.layer2_pointers + level * 3)
    return len(rom) >= entry + 3 and layer2_bank_is_paged(rom[entry + 2])


def layer2_level_start(rom: bytes, level: int, *, where: Addresses) -> int | None:
    """Where ``level``'s Layer 2 *level data* starts, as an offset into the
    image -- or ``None`` when its Layer 2 is a background instead.

    The five header bytes first, exactly as :func:`layer1_start` answers for
    Layer 1: the pointer addresses them and the loader steps over them with an
    ``ADC #$05`` before it reads a record. The address is what every level
    sharing this Layer 2 resolves to, which is what makes it the stream's
    identity -- eight level numbers reach the one that level ``$0C4``'s
    container holds.
    """
    entry = where.offset(where.layer2_pointers + level * 3)
    if len(rom) < entry + 3 or layer2_bank_is_background(rom[entry + 2]):
        return None
    return where.offset(read_long(rom, entry))


#: The one FG/BG tileset whose Layer 2 *level* is drawn a palette row higher
#: than its Map16 definitions say -- see
#: :meth:`LevelSnapshot.layer2_definition`. Tileset ``$03`` is Underground 1,
#: and the cave levels built on it are where the rule shows.
LAYER2_PALETTE_TILESET = 0x03

#: What that costs a tilemap word's high byte: bit 12, the top bit of the
#: three palette bits, so the palette row goes up by four.
LAYER2_PALETTE_BIT = 0x10


#: The bank a Layer 2 background pointer's 16 bits are read in. The pointer
#: table's bank byte is spent saying "background" (``$FF``), so the real bank
#: is hardcoded in the loader -- ``LDA #SMW_Backgrounds_Layer2>>16`` -- and has
#: to be hardcoded here to match it.
LAYER2_BG_BANK = 0x0C


def layer2_background_start(rom: bytes, level: int, *, where: Addresses) -> int | None:
    """Where ``level``'s Layer 2 background stream starts, as an offset into
    the image -- or ``None`` when its Layer 2 is an object stream.

    The address every level sharing the background resolves to the same way,
    which is what makes it the background's identity: the stream has no name
    of its own in the cartridge, only a position.
    """
    entry = where.offset(where.layer2_pointers + level * 3)
    if len(rom) < entry + 3 or not layer2_bank_is_background(rom[entry + 2]):
        return None
    bank = rom[entry + 2]
    if layer2_bank_is_paged(bank):
        # A paged background's low plane leads it, in the stock form.
        return where.offset(
            ((bank & ~LAYER2_PAGED_BACKGROUND) << 16) | read_word(rom, entry)
        )
    return where.offset((LAYER2_BG_BANK << 16) | read_word(rom, entry))


def levels_sharing_layer2(rom: bytes, level: int, *, where: Addresses) -> int:
    """How many *other* levels point at the same Layer 2 data as ``level``.

    What a background edit's save message needs: the stream is shared, and
    "this also changes N levels" is a fact of the pointer table alone.
    """
    entry = where.offset(where.layer2_pointers + level * 3)
    mine = rom[entry : entry + 3]
    count = 0
    for other in range(LEVEL_SLOTS):
        if other == level:
            continue
        at = where.offset(where.layer2_pointers + other * 3)
        if rom[at : at + 3] == mine:
            count += 1
    return count


def sprite_data_bank(rom: bytes, *, where: Addresses) -> int | None:
    """Which bank this cartridge keeps sprite data in, or ``None`` if it cannot
    be told.

    Read from the instruction that supplies it rather than assumed to be
    ``$07``, because that instruction is exactly what a hack patches to move
    sprite data somewhere bigger -- see :data:`SPRITE_BANK_INSTRUCTION`. The
    pointer table itself is only two bytes an entry and cannot say.

    **The instruction is checked before its operand is believed**, and that is
    the whole reason this returns an option rather than a number. A patch that
    merely retunes the bank leaves ``LDA #imm / STA $D0`` in place and the new
    bank is simply there to read. A patch that *hijacks* the site -- which is
    what Lunar Magic does when it relocates sprite data wholesale -- writes a
    ``JSL`` over it, and the byte after that opcode is half a target address
    rather than a bank. Reading it anyway would resolve every sprite pointer in
    the cartridge into nonsense and report it with a straight face.

    ``None`` therefore means "this cannot be answered from the bytes", which for
    a hijacked cart is the truth: where the data went is decided by code that
    only running it will reveal. A level that has actually been loaded is not
    subject to any of this -- see :data:`SPRITE_LIST_POINTER`.
    """
    at = where.offset(where.sprite_bank_instruction)
    instruction = rom[at : at + SPRITE_BANK_LENGTH]
    if len(instruction) < SPRITE_BANK_LENGTH:
        return None
    opcode, bank, *store = instruction
    if opcode != SPRITE_BANK_OPCODE or tuple(store) != SPRITE_BANK_STORE:
        return None
    return bank


def sprite_start(rom: bytes, level: int, *, where: Addresses) -> int:
    """Where ``level``'s sprite stream starts, as an offset into the image.

    The table's counterpart to :func:`layer1_start`, and the way to reach a
    sprite stream for a level **nothing has loaded** -- which is what indexing
    the whole cartridge needs. A level that is on screen has a better source in
    :data:`SPRITE_LIST_POINTER`, because the game resolved that one itself.

    The stored word is an address with its bank left out, exactly as
    ``SMW_SpecifySublevelToLoad_CODE_05D8B7`` reads it, and the bank comes from
    :func:`sprite_data_bank` -- so a cartridge whose sprite data has been moved
    out of bank ``$07`` resolves to where it actually is.

    Raises ``ValueError`` when the bank cannot be determined, rather than
    falling back to ``$07`` and pointing every level at whatever now lives
    there.
    """
    bank = sprite_list_bank(rom, level, where=where)
    if bank is None:
        raise ValueError(
            "this cartridge's sprite data bank cannot be read: the "
            f"instruction at {hexnum(where.sprite_bank_instruction, 6)} that "
            "supplies it is not the game's own"
        )
    entry = where.offset(where.sprite_pointers + level * 2)
    return where.offset((bank << 16) | read_word(rom, entry))


#: The role the managed level banks declare their per-level table under
#: (:data:`smw_tools.features.MANAGED_LEVEL_MEMORY`); the ``JSL`` they hook
#: over the bank instruction is :data:`HOOK_OPCODE`, like every other.
SPRITE_BANK_TABLE_ROLE = "level_sprite_banks"


def sprite_list_bank(rom: bytes, level: int, *, where: Addresses) -> int | None:
    """Which bank ``level``'s sprite list is in, or ``None`` if it cannot be
    told.

    :func:`sprite_data_bank`'s one bank for every level, unless the
    cartridge keeps a bank *per* level: the managed level banks
    (``Config/ManagedLevelMemory.asm``) hook the bank instruction with a
    ``JSL`` to a stub that reads one byte a level off a table at the top
    of bank ``$07``, and a base with that feature declares the table under
    :data:`SPRITE_BANK_TABLE_ROLE`. Both halves have to be there before the
    table is believed -- the role, and the hook actually in the image
    (:func:`_hooked`) -- and the stock instruction is the truth otherwise.
    """
    table = where.roles.get(SPRITE_BANK_TABLE_ROLE)
    if table is not None and _hooked(rom, where.sprite_bank_instruction, where=where):
        entry = where.offset(table) + level
        if entry < len(rom):
            return rom[entry]
    return sprite_data_bank(rom, where=where)


#: The per-level graphics (``Config/LevelGraphics.asm``,
#: :data:`smw_tools.features.LEVEL_GRAPHICS`): the role the rows are
#: declared under -- one row of sixteen words per level number, at the head
#: of the second graphics bank -- and how the hook
#: that reads them is found. The two
#: tileset lists ``ROUTINE_SMW_UploadGraphicsFiles`` reads a level's files
#: out of are roles of their own, 26 rows of four file numbers each; the
#: two hook sites are the nine-byte loops that copy a tileset's row out of
#: each list, and both sit a fixed distance past the FG/BG list, since the
#: code between is the same code on every target. Under the feature the
#: sprite loop is a ``JSL`` to the sprite stub, which is the first byte
#: past the rows (:data:`smw_tools.level_graphics.ROWS_BYTES`), and five
#: NOPs -- the hook :func:`level_graphics_rows` looks for, the way
#: :func:`managed_graphics` looks for the decompressor's.
LEVEL_GRAPHICS_ROWS_ROLE = level_graphics.ROLE
SPRITE_GFX_LIST_ROLE = "sprite_gfx_list"
FGBG_GFX_LIST_ROLE = "fgbg_gfx_list"
GFX_LIST_ROWS = 26
GFX_LIST_ROW_BYTES = 4
#: The sprite loop's site and the FG/BG loop's, past the FG/BG list:
#: ``$00A9E7`` and ``$00AA28`` past ``$00A92B`` on ``U``.
LEVEL_GRAPHICS_SPRITE_HOOK = 0xBC
LEVEL_GRAPHICS_LAYER_HOOK = 0xFD

#: Where each of a level's eight graphics slots lands in VRAM, in the row's
#: own order -- FG1, FG2, BG1, FG3, then SP1-SP4.
#:
#: ``DATA_00A9D6`` and ``DATA_00A9D2`` (``SMW/Banks/Bank00.asm``) hold the high
#: byte of each destination's VRAM *word* address -- ``$18,$10,$08,$00`` and
#: ``$78,$70,$68,$60`` -- read with the loop index counting down from 3, which
#: is what puts a list's entry 0 in the first slot. Doubled here, because this
#: module indexes VRAM by byte.
SLOT_VRAM = (0x0000, 0x1000, 0x2000, 0x3000, 0xC000, 0xD000, 0xE000, 0xF000)


def vram_with_graphics(vram: bytes, swaps: Iterable[tuple[int, bytes, bytes]]) -> bytes:
    """``vram`` with slots swapped from one file to another: ``swaps`` is
    ``(slot, held, wanted)``, each file in its VRAM form
    (:func:`smw_tools.graphics.vram_bytes`).

    **Written tile by tile, and only where the capture still holds the file
    being replaced.** A slot's run of VRAM is not the file alone by the time a
    capture is taken: the animated tiles are uploaded over a window of FG1 and
    FG2 every frame, and the player over the front of SP1 -- about half of FG1
    on a stock cartridge. A byte that no longer agrees with the outgoing file
    belongs to whatever wrote it last, and swapping the file is no reason to
    take that away, so it is left exactly as captured. Which needs no table of
    where those windows are, and stays right on a cartridge that moved them.
    """
    out = bytearray(vram)
    tile = graphics.TileFormat.PLANAR_4BPP.tile_bytes
    for slot, held, wanted in swaps:
        at = SLOT_VRAM[slot]
        for start in range(0, graphics.SLOT_BYTES, tile):
            here = at + start
            if out[here : here + tile] == held[start : start + tile]:
                out[here : here + tile] = wanted[start : start + tile]
    return bytes(out)


#: Where the four Layer 3 graphics slots are in VRAM, as byte offsets --
#: words ``$4000``, ``$4400``, ``$4800`` and ``$4C00``, ``$800`` bytes of 2bpp
#: tiles each -- and where the Layer 3 tilemap starts, word ``$5000``.
LAYER3_SLOT_VRAM = (0x8000, 0x8800, 0x9000, 0x9800)
LAYER3_SLOT_BYTES = 0x800
LAYER3_TILEMAP_VRAM = 0xA000
#: The tilemap entry the cartridge fills Layer 3's upload buffer with before
#: a tilemap file is decompressed into it, ``$38FC``: tile ``$FC``, palette
#: row 6, priority (`!Define_SMW_LevelGraphics_Layer3BlankEntry`).
LAYER3_BLANK_ENTRY = bytes((0xFC, 0x38))


def vram_with_layer3(
    vram: bytes,
    tiles: Iterable[tuple[int, bytes, bytes]],
    tilemap: tuple[bytes, int, bool] | None = None,
) -> bytes:
    """``vram`` with Layer 3's slots swapped: ``tiles`` is ``(slot, held,
    wanted)`` for LG1-LG4 by index, each a raw 2bpp file, which is exactly
    what the uploader puts there; ``tilemap`` is ``(raw, size, whole)`` for a
    tilemap file uploaded as LT3's word says
    (:func:`smw_tools.level_graphics.tilemap_layout`).

    **The tiles are written as the eight slots are**: tile by tile, only where
    the capture still holds the outgoing file, so a tile something else wrote
    stays written. Both files are read as the cartridge uploads them, the
    slot's ``$800`` bytes from a buffer it clears first, so a file shorter
    than the slot is followed by blank tiles.

    **The tilemap is written outright**, since nothing but the loader writes
    that far into it: ``size`` bytes of the map from its first row where
    ``whole``, otherwise everything of them past the status bar's
    :data:`~smw_tools.level_graphics.TILEMAP_STATUS_BAR_BYTES` from row 5 --
    the status bar's own rows left as captured. The cartridge fills the
    upload's buffer with the blank entry (:data:`LAYER3_BLANK_ENTRY`) before
    decompressing into it, so a file shorter than ``size`` is followed by
    blank entries.
    """
    out = bytearray(vram)
    tile = graphics.TileFormat.PLANAR_2BPP.tile_bytes
    for slot, held, wanted in tiles:
        at = LAYER3_SLOT_VRAM[slot]
        held = held[:LAYER3_SLOT_BYTES].ljust(LAYER3_SLOT_BYTES, b"\x00")
        wanted = wanted[:LAYER3_SLOT_BYTES].ljust(LAYER3_SLOT_BYTES, b"\x00")
        for start in range(0, LAYER3_SLOT_BYTES, tile):
            here = at + start
            if out[here : here + tile] == held[start : start + tile]:
                out[here : here + tile] = wanted[start : start + tile]
    if tilemap is not None:
        raw, size, whole = tilemap
        skip = 0 if whole else level_graphics.TILEMAP_STATUS_BAR_BYTES
        padded = raw[:size] + LAYER3_BLANK_ENTRY * ((size - len(raw[:size])) // 2)
        data = padded[skip:size]
        at = LAYER3_TILEMAP_VRAM + skip
        out[at : at + len(data)] = data
        del out[len(vram) :]
    return bytes(out)


#: Where BG2's and BG3's tiles are in a compact level's VRAM, as byte
#: offsets -- words ``$2000`` and ``$2800``
#: (:data:`smw_tools.level_graphics.COMPACT_SLOT_VRAM`), which a level laid
#: out the stock way keeps Layer 1's tilemap in.
COMPACT_SLOT_VRAM = tuple(
    level_graphics.COMPACT_SLOT_VRAM[slot] * 2 for slot in level_graphics.COMPACT_SLOTS
)


def vram_with_compact(vram: bytes, tiles: tuple[bytes, bytes] | None) -> bytes:
    """``vram`` with BG2's and BG3's runs written outright: ``tiles`` is the
    two slots' bytes in their VRAM form, or ``None`` for a level that is not
    compact, whose runs are cleared.

    **Outright, not tile by tile**, unlike the eight: nothing but the load
    writes BG2 and BG3, so what a slot holds is its file and nothing else.
    And cleared rather than guessed at for a level that stops being compact:
    there the run is Layer 1's tilemap, which only the cartridge streams, and
    a tile drawn out of it would be a picture of tilemap words -- so the
    level's renderer, which draws from tile graphics and never from a VRAM
    tilemap, draws those tiles as nothing until a load.
    """
    out = bytearray(vram)
    for at, held in zip(COMPACT_SLOT_VRAM, tiles or (b"", b""), strict=True):
        data = held[: graphics.SLOT_BYTES].ljust(graphics.SLOT_BYTES, b"\x00")
        out[at : at + graphics.SLOT_BYTES] = data
    del out[len(vram) :]
    return bytes(out)


def gfx_list_rows(
    rom: bytes, *, where: Addresses
) -> tuple[tuple[bytes, ...], tuple[bytes, ...]] | None:
    """The two tileset lists as the image holds them -- ``SpriteGFXList``'s
    26 rows, then ``FGAndBGGFXList``'s -- each row the four file numbers a
    tileset loads in slot order; ``None`` on a base that declares neither.
    Read off the cartridge rather than the disassembly, since the image is
    the thing a preview patches."""
    sprites = where.roles.get(SPRITE_GFX_LIST_ROLE)
    layers = where.roles.get(FGBG_GFX_LIST_ROLE)
    if sprites is None or layers is None:
        return None
    size = GFX_LIST_ROWS * GFX_LIST_ROW_BYTES

    def rows(address: int) -> tuple[bytes, ...]:
        at = where.offset(address)
        if at + size > len(rom):
            raise ValueError(f"the image ends inside the list at {hexnum(address, 6)}")
        return tuple(
            bytes(rom[at + row * GFX_LIST_ROW_BYTES :][:GFX_LIST_ROW_BYTES])
            for row in range(GFX_LIST_ROWS)
        )

    return rows(sprites), rows(layers)


def tileset_gfx_rows(
    rom: bytes, sprite_tileset: int, fg_bg_tileset: int, *, where: Addresses
) -> tuple[bytes, bytes]:
    """The four files ``sprite_tileset``'s row of ``SpriteGFXList`` names and
    the four ``fg_bg_tileset``'s row of ``FGAndBGGFXList`` does -- what a
    level with those header fields loads on a stock cartridge, and what
    :func:`smw_tools.level_graphics.effective` lays a row over. A tileset
    past the lists' 26 rows is refused: the header's nibbles can name one
    the game reads garbage for, and a caller wants to know."""
    lists = gfx_list_rows(rom, where=where)
    if lists is None:
        raise ValueError("this base declares no tileset graphics lists")
    sprites, layers = lists
    if not (0 <= sprite_tileset < GFX_LIST_ROWS and 0 <= fg_bg_tileset < GFX_LIST_ROWS):
        raise ValueError(
            f"tileset {sprite_tileset:#x}/{fg_bg_tileset:#x} is past the lists' "
            f"{GFX_LIST_ROWS} rows"
        )
    return sprites[sprite_tileset], layers[fg_bg_tileset]


def level_graphics_hook_sites(where: Addresses) -> tuple[int, int] | None:
    """Where the two tileset loops are, as CPU addresses -- the sprite list's
    then the FG/BG list's -- or the JSLs the feature puts over them;
    ``None`` on a base that declares no FG/BG list."""
    layers = where.roles.get(FGBG_GFX_LIST_ROLE)
    if layers is None:
        return None
    return layers + LEVEL_GRAPHICS_SPRITE_HOOK, layers + LEVEL_GRAPHICS_LAYER_HOOK


def level_graphics_rows(rom: bytes, *, where: Addresses) -> int | None:
    """Where the per-level graphics rows begin, as an offset into the image,
    when the image is one the game reads them from -- or ``None``.

    Both halves have to be there before the rows are believed, the rule
    :func:`_hooked` states: the role, which a base with the feature
    declares, **and** the hook in the image -- the ``JSL`` to the sprite
    stub, the first byte past the rows, at the sprite loop's site. The
    stock loops load the tilesets' files otherwise.
    """
    rows = where.roles.get(LEVEL_GRAPHICS_ROWS_ROLE)
    sites = level_graphics_hook_sites(where)
    if rows is None or sites is None:
        return None
    stub = rows + level_graphics.ROWS_BYTES
    if not _hooked(rom, sites[0], target=stub, where=where):
        return None
    try:
        head = where.offset(rows)
    except ValueError:
        return None
    if head + level_graphics.ROWS_BYTES > len(rom):
        return None
    return head


def level_graphics_row(rom: bytes, level: int, *, where: Addresses) -> bytes:
    """``level``'s graphics row as the image holds it, sixteen words -- empty
    where the image has no rows, and empty for a row that is all ``$FFFF``,
    since that is a level with no row of its own. The baseline a preview
    patch is measured against, and the fallback source for a session with
    no project to ask (:func:`_level_graphics_at`)."""
    head = level_graphics_rows(rom, where=where)
    if head is None:
        return b""
    at = _level_graphics_at(head, level)
    row = bytes(rom[at : at + level_graphics.ROW_BYTES])
    return b"" if row == INHERIT_ROW else row


def _level_graphics_at(head: int, level: int) -> int:
    """Where ``level``'s row is, as an offset into an image whose rows begin
    at ``head``."""
    level_graphics_check_level(level)
    return head + level * level_graphics.ROW_BYTES


#: A row that keeps every slot's file the tileset's: no row at all.
INHERIT_ROW = level_graphics.INHERIT_ROW


def level_graphics_check_level(level: int) -> None:
    if not 0 <= level < level_graphics.LEVELS:
        raise ValueError(f"level {level:#05x} has no graphics row")


def vertical_level(rom: bytes, level_mode: int, *, where: Addresses) -> bool:
    """Whether a level in this level mode runs down rather than across.

    The level's header does not say. Header byte 1 holds a **level mode**, and
    the mode is an index into ``VerticalTable`` in the cartridge -- so the answer
    is a byte of the ROM, and a hack that retunes a mode changes it. See
    :data:`VERTICAL_TABLE`.
    """
    entry = where.offset(where.vertical_table) + (level_mode % LEVEL_MODE_COUNT)
    return bool(rom[entry] & 0x01)


#: Bytes per object record, and the exceptions: extended object ``$00``, the
#: screen exit, reads a fourth byte, Lunar Magic's expanded exit ``$02`` a
#: fifth, and its direct-tile objects and its reserved one read up to
#: :data:`smw_tools.custom_tiles.CONDITIONAL_SIZE`
#: (:func:`shiny_mushroom.objects.record_size`). Walking three at a time
#: desynchronises on the first level that has an exit in it, which is most of
#: them, and on the first custom tile placed -- which is why one walk answers
#: for both :func:`object_stream` and :mod:`shiny_mushroom.emu.footprints`.
OBJECT_RECORD_SIZE = 3
OBJECT_TERMINATOR = 0xFF


def record_offsets(stream: bytes) -> list[int]:
    """Where each record starts, and where the terminator is.

    The same walk the loop makes, which is why the screen exit's fourth byte
    matters: getting the stride wrong shifts every boundary after it.

    The last entry is the terminator rather than a record. It is kept because it
    closes the final record's window -- there has to be a boundary after the
    last object as well as before it.
    """
    offsets: list[int] = []
    at = 0
    while at + OBJECT_RECORD_SIZE <= len(stream):
        first, second, settings = stream[at : at + OBJECT_RECORD_SIZE]
        if first == OBJECT_TERMINATOR:
            break
        offsets.append(at)
        number = ((first & 0x60) >> 1) | (second >> 4)
        # The stride :func:`shiny_mushroom.objects.parse_objects` takes, which
        # this has to match or the two disagree about where every record
        # after it begins.
        fourth = stream[at + 3] if at + 3 < len(stream) else None
        size = record_size(number, settings, fourth)
        at += size
    offsets.append(at)
    return offsets


def object_stream(rom: bytes, start: int) -> bytes:
    """Copy an object stream out of the cartridge, first record to terminator.

    Walked rather than sliced at a fixed length because only the walk finds the
    end, and only a walk that knows about the screen exit's fourth byte stays
    aligned while doing it -- three at a time desynchronises on the first level
    that has an exit in it, and every record after that reads as garbage.

    It is :func:`record_offsets`' walk, which
    :mod:`shiny_mushroom.emu.footprints` buckets writes by as well, so a
    stream copied here and the footprints attributed there cannot disagree
    about where a record begins.
    The window it is given is :data:`MAX_OBJECT_RECORDS` of the longest record
    wide, which bounds a stream whose terminator is missing rather than
    limiting the format.
    """
    window = rom[start : start + MAX_OBJECT_RECORDS * custom_tiles.CONDITIONAL_SIZE]
    return window[: record_offsets(window)[-1] + 1]


def layer2_level_stream(
    rom: bytes, level: int, *, where: Addresses
) -> tuple[bytes, bytes] | None:
    """``level``'s Layer 2 as ``(its five header bytes, its object stream)``,
    or ``None`` when its Layer 2 is a background instead.

    A stub image too short to hold either answers ``None`` as well: a byte-map
    view is not a cartridge, and reading a stream out of one would produce
    records rather than say so.
    """
    start = layer2_level_start(rom, level, where=where)
    if start is None or len(rom) < start + HEADER_SIZE + 1:
        return None
    return rom[start : start + HEADER_SIZE], object_stream(rom, start + HEADER_SIZE)


def sprite_stream(
    rom: bytes,
    start: int,
    counts: Mapping[int, int] = {},
    *,
    list_format: bool = False,
) -> bytes:
    """Copy a sprite stream out of the cartridge, header byte to terminator.

    ``start`` is the stream's first byte -- from :func:`sprite_start` for a level
    read off the cartridge, or from the pointer the game resolved for one that
    has been loaded. The walk is :func:`~shiny_mushroom.sprites.stream_end`'s
    either way, the parser's own: where a stream *ends* is a fact about the
    format, not about which of the two pointers led to it.

    ``counts`` is the custom sprites' extra-byte stride, from
    :func:`extra_byte_counts` -- the walk has to step over a custom record's
    extra bytes exactly as the loader does, or a byte of somebody's data
    reads as a terminator, or worse, as the next record's first byte.
    ``list_format`` is :func:`sprite_lists`' answer for the cartridge: under
    Lunar Magic's list format an ``$FF`` is a command and ``$FF $FE`` the end.
    """
    return rom[start : stream_end(rom, start, counts, list_format)]


def sprite_lists(where: Addresses) -> bool:
    """Whether this cartridge's loader reads the sprite header's bit 5 as
    Lunar Magic's list format: the level dimensions feature."""
    return LIST_FEATURE.id in where.base.features


def extra_byte_counts(rom: bytes, *, where: Addresses) -> dict[int, int]:
    """The custom sprites' extra-byte counts, off the cartridge's own table.

    The built cartridge is the authority on its own stride -- the count
    table sits at a declared address in the sprite bank
    (``custom_sprite_extra_byte_count``) -- so every walker over this image's
    streams reads the same figures the loader does. Empty on a build without
    the feature, which is also the answer that leaves every walk exactly as
    it was.
    """
    address = where.roles.get("custom_sprite_extra_byte_count")
    if address is None:
        return {}
    offset = where.offset(address)
    table = rom[offset : offset + 0x100]
    if len(table) < 0x100:
        return {}
    return {number: table[number] for number in range(0x100) if table[number]}


def background_definitions(rom: bytes, *, where: Addresses) -> bytes:
    """The Map16 definitions every Layer 2 background is drawn from.

    A fixed table rather than a resolved one, and the only definitions in the
    editor that are not the loader's own work -- see
    :attr:`Addresses.map16_bg_defs` for why the loader's copy of them is gone
    by capture time.
    """
    start = where.offset(where.map16_bg_defs)
    return rom[start : start + MAP16_TILE_COUNT * MAP16_DEF_SIZE]


# -- the per-level byte tables --------------------------------------------------
#
# One shape, five groups (:mod:`shiny_mushroom.level_tables`): a byte per
# level in each of a group's tables, read and patched in place. The generic
# readers take the group; the names below are the ones the windows and the
# index import, each one group's reading.


def secondary_header_tables(where: Addresses) -> tuple[int, ...]:
    """The four secondary-header tables' addresses, in table order -- the
    order :mod:`shiny_mushroom.secondary_header` keeps its four bytes in.
    Every cartridge has them, so never ``None``."""
    found = level_tables(SECONDARY_HEADER, where)
    assert found is not None
    return found


def _group_bytes(group: LevelTableGroup):  # noqa: ANN202
    def bytes_of(rom: bytes, level: int, *, where: Addresses) -> bytes:
        return level_table_bytes(rom, level, group, where=where)

    bytes_of.__doc__ = (
        f"``level``'s {group.settings} as the image holds them -- "
        f":func:`shiny_mushroom.level_tables.bytes_of` for one group."
    )
    return bytes_of


secondary_header_bytes = _group_bytes(SECONDARY_HEADER)
lunar_magic_bytes = _group_bytes(LUNAR_MAGIC)
level_arrivals_bytes = _group_bytes(ARRIVALS)
layer3_bytes = _group_bytes(LAYER3)
extended_header_bytes = _group_bytes(EXTENDED_HEADER)
level_dimensions_bytes = _group_bytes(LEVEL_DIMENSIONS)


def secondary_entrance_tables(where: Addresses) -> tuple[int, int, int, int]:
    """The four secondary-entrance tables' addresses, in table order -- the
    order :mod:`shiny_mushroom.secondary_entrances` keeps its four bytes
    in."""
    return (
        where.secondary_entrance_destination,
        where.secondary_entrance_camera_y,
        where.secondary_entrance_x_and_screen,
        where.secondary_entrance_action,
    )


def secondary_entrance_rows(
    rom: bytes, *, where: Addresses
) -> tuple[tuple[int, ...], ...]:
    """The four secondary-entrance tables, whole, read off the image.

    The fallback source for a session with no project to ask, as
    :func:`secondary_header_bytes` is for a level's own arrival -- and read
    whole rather than a row at a time because an entrance belongs to no
    level: what asks for these is a picker over every entrance in use and a
    lookup of where one lands, neither of which knows a number in advance.
    """
    return tuple(
        tuple(rom[where.offset(table) :][:SECONDARY_ENTRANCE_COUNT])
        for table in secondary_entrance_tables(where)
    )


def arrival_table(rom: bytes, *, where: Addresses) -> bytes | None:
    """The arrival table, whole, read off the image -- every secondary
    entrance and every level's main and midway row, where the cartridge
    places the player by it (the ``lunar-magic-levels`` feature) -- or
    ``None`` on a cartridge with no such table."""
    table = where.roles.get(ARRIVALS.roles[0])
    if table is None:
        return None
    at = where.offset(table)
    held = bytes(rom[at : at + ARRIVAL_TABLE_BYTES])
    return held if len(held) == ARRIVAL_TABLE_BYTES else None


def free_space(
    rom: bytes,
    size: int,
    *,
    bank: int | None = None,
    taken: Iterable[range] = (),
    where: Addresses,
) -> int | None:
    """Somewhere in the image to park ``size`` bytes, or ``None`` if nowhere.

    Free space in this cartridge is a run of ``$FF``: the build fills its unused
    regions with them (see ``smw/src/SMW/Misc/``), and no level stream can
    contain one, because ``$FF`` in a record's first byte is the terminator that
    ends the walk. So a long run of them is either free or is data no reader
    could distinguish from free -- which is why the run has to be at least
    :data:`FREE_RUN_MINIMUM` long even when far less is being asked for. A short
    run of ``$FF`` is quite ordinary inside real data; a long one is not.

    **Never across a bank boundary.** The loader reads a stream through a 16-bit
    pointer and a separate bank register, so a stream that ran off the end of its
    bank would carry on reading at the *start* of the same one. Each of the
    image's ``$8000``-byte slices is therefore searched on its own.

    ``bank`` restricts the search to one of those slices, which is what sprite
    data needs: its pointer table holds no bank at all and the loader supplies
    one (:func:`sprite_data_bank`), so a sprite stream has nowhere else to go.
    ``taken`` excludes ranges already handed out, so two relocations in one patch
    cannot be given the same address.
    """
    bank_size = where.bank_size
    # Only banks the base can spell a pointer into: an image can outrun its
    # map's addresses (SA-1's stop at 2 MB), and a run past that bound is one
    # no pointer table entry could ever name.
    reachable = min(len(rom), where.addressable)
    banks = (bank,) if bank is not None else range(reachable // bank_size)
    claimed = list(taken)
    wanted = max(size, FREE_RUN_MINIMUM)
    for slice_index in banks:
        start = slice_index * bank_size
        run = None
        for offset in range(start, min(start + bank_size, len(rom))):
            if rom[offset] != 0xFF or any(offset in used for used in claimed):
                run = None
                continue
            if run is None:
                run = offset
            if offset - run + 1 >= wanted:
                return run
    return None


#: The graphics files the pointer tables hold, `GFX00`-`GFX31`, which is also
#: how long each table is.
TABLED_GRAPHICS = range(0x32)

#: The two graphics files the pointer tables leave out, by the role each one's
#: address is declared under -- reached by literal from
#: `DecompressGFX32And33` once at boot, so an edit to either has no table entry
#: to repoint and is previewed in place or not at all. Under the managed
#: layout the pointer table has a row for each, which is where they are
#: *read* from -- `GFX33` follows `GFX32` in the packing and moves when it
#: grows -- but the boot-time load still reaches them by literal, so neither
#: is ever relocated.
UNTABLED_GRAPHICS = {0x32: "graphics_file_32", 0x33: "graphics_file_33"}

#: The three parallel pointer tables `GFX00`-`GFX31` resolve through, by role,
#: in the order a 24-bit address is spelled: low, high, bank.
GRAPHICS_POINTER_TABLES = (
    "graphics_pointers_low",
    "graphics_pointers_high",
    "graphics_pointers_bank",
)

#: The managed graphics head (``Config/ManagedGraphicsMemory.asm``,
#: :data:`smw_tools.features.MANAGED_GRAPHICS_MEMORY`): the role its files
#: table is declared under -- a four-byte row per twelve-bit file number,
#: the long pointer then the format byte, ``$1000`` rows -- and how the hook
#: that reads it is found. The stock decompressor's three table reads are fifteen
#: bytes that follow its four-byte prologue (``PHB : PHY : PHK : PLB``),
#: which follows the bank table; under the feature they are a ``JSL`` to
#: the pointer stub, the first byte past the files table
#: (:data:`smw_tools.graphics_memory.STUBS_OFFSET`). The site is derived
#: from the bank table's role rather than declared, the way the level-bank
#: hook is found from the bank instruction (:func:`sprite_list_bank`): the
#: distance is the same on every target, since the code between is the
#: same code.
GRAPHICS_FILES_ROLE = graphics_memory.FILES_ROLE
GRAPHICS_HOOK_PROLOGUE = 4
GRAPHICS_ROW_BYTES = graphics_memory.FILE_ROW_BYTES

#: The added files' file numbers.
ADDED_GRAPHICS = range(graphics_memory.FIRST_ADDED, graphics_memory.LAST_ADDED + 1)


def graphics_hook_site(where: Addresses) -> int | None:
    """Where the decompressor reads a file's pointer, as a CPU address: the
    three stock table reads, or the ``JSL`` that replaces them. ``None`` on a
    base that declares no pointer tables."""
    bank_table = where.roles.get(GRAPHICS_POINTER_TABLES[-1])
    if bank_table is None:
        return None
    return bank_table + len(TABLED_GRAPHICS) + GRAPHICS_HOOK_PROLOGUE


@dataclass(frozen=True)
class ManagedGraphics:
    """The managed head as the image holds it: where the files table
    begins, as an offset into the image. Only ever made by
    :func:`managed_graphics`, which is what checks the hook is in."""

    files: int

    def row_offset(self, number: int) -> int:
        """Where file ``number``'s three-byte pointer is."""
        return self.files + GRAPHICS_ROW_BYTES * number

    def format_offset(self, number: int) -> int:
        """Where file ``number``'s format byte is, behind its pointer."""
        return self.row_offset(number) + 3

    def row(self, rom: bytes, number: int) -> int:
        """File ``number``'s 24-bit address; ``0`` is "no such file"."""
        at = self.row_offset(number)
        return rom[at] | (rom[at + 1] << 8) | (rom[at + 2] << 16)

    def format(self, rom: bytes, number: int) -> int:
        return rom[self.format_offset(number)]

    def reaches(self, offset: int, length: int) -> bool:
        """Whether a patch of ``length`` bytes at ``offset`` lands on the
        files table -- from its first byte to its last, which is where the
        stubs begin."""
        end = self.files + graphics_memory.FILES_BYTES
        return offset < end and offset + length > self.files


def managed_graphics(rom: bytes, *, where: Addresses) -> ManagedGraphics | None:
    """The managed head, when the image is one the game reads it from.

    Both halves have to be there before the tables are believed, the rule
    :func:`_hooked` states: the roles, which a base with the feature
    declares, **and** the hook in the image -- the ``JSL`` to the pointer
    stub at the site the stock reads occupy. The stock tables are the truth
    otherwise.
    """
    files = where.roles.get(GRAPHICS_FILES_ROLE)
    site = graphics_hook_site(where)
    if files is None or site is None:
        return None
    stub = files + graphics_memory.FILES_BYTES
    if not _hooked(rom, site, target=stub, where=where):
        return None
    try:
        head = ManagedGraphics(where.offset(files))
    except ValueError:
        return None
    if head.files + graphics_memory.FILES_BYTES > len(rom):
        return None
    return head


def graphics_pointer(rom: bytes, number: int, *, where: Addresses) -> int | None:
    """Where the image keeps graphics file ``number``'s compressed stream, as
    an offset into it -- or ``None`` when the image cannot say.

    Read off the cartridge's **own** pointer tables rather than the symbol file
    or the assets, because the image is the thing being patched: a build that
    already re-placed the file has the table saying so, and a stock cartridge
    has it saying where the file shipped. `GFX32` and `GFX33` are not in the
    stock tables and come from the base's declaration instead.

    Under the managed layout (:func:`managed_graphics`) every number up to
    ``$FFE`` is a row of the files table, `GFX32` and `GFX33` included, and
    a row of ``$000000`` is a file the cartridge does not hold -- an added
    number the last build had not seen, or one never added.

    ``None`` is an image too short to hold the tables, a base that declares
    none, or an entry that spells an address the base's map cannot reach --
    all of them "not a cartridge this can follow", and none of them a reason
    to raise.
    """
    try:
        head = managed_graphics(rom, where=where)
        if head is not None:
            if not 0 <= number < graphics_memory.SENTINEL:
                return None
            address = head.row(rom, number)
            return None if address == 0 else where.offset(address)
        role = UNTABLED_GRAPHICS.get(number)
        if role is not None:
            found = where.roles.get(role)
            return None if found is None else where.offset(found)
        entries = []
        for table in GRAPHICS_POINTER_TABLES:
            found = where.roles.get(table)
            if found is None:
                return None
            at = where.offset(found + number)
            if at >= len(rom):
                return None
            entries.append(rom[at])
        low, high, bank = entries
        return where.offset(low | (high << 8) | (bank << 16))
    except ValueError:
        return None


@dataclass(frozen=True)
class GraphicsPlacement:
    """What :func:`graphics_patch` decided for one file.

    ``patches`` is the edit, empty when there is nothing to do; ``reason``
    is why the edit could not be carried, in words that follow the file's
    name -- "has outgrown the run of ROM the cartridge gives it" -- and
    ``None`` when it was, or when nothing needed doing. Never both.
    """

    patches: dict[int, bytes]
    reason: str | None = None

    @classmethod
    def refused(cls, reason: str) -> GraphicsPlacement:
        return cls({}, reason)


#: The reason a grown file with nowhere to go is refused with.
OUTGROWN = "has outgrown the run of ROM the cartridge gives it"


def _graphics_name(number: int) -> str:
    return f"GFX{number:02X}"


def entrance_position(
    rom: bytes,
    screen: int,
    x_index: int,
    y_index: int,
    vertical: bool = False,
    *,
    where: Addresses,
) -> PlayerPosition:
    """Where an entrance's three numbers put the player, in level pixels.

    The read :func:`entrance_patch` is the write of: a screen, an index into
    the eight X positions and an index into the sixteen Y ones is the whole of
    what an entrance says about where it lands, whether it is a level's own
    entrance -- the low bits of its three secondary-header bytes -- or a row
    of the secondary entrances, where the same three numbers are spread across
    bytes 2 and 3.

    The awkward byte is the same one, from the other side: the screen is the
    **coarse half of one axis**, and which axis is the level's business rather
    than the entrance's. In a horizontal level it is the X high byte and the
    Y comes whole out of the position tables; in a vertical one it is the Y
    high byte and the X comes whole out of them. The table entry the screen
    overwrites is read by nothing either way, which is why each of the two
    high-byte tables is half zeroes and half ones and neither is wrong.
    """
    across = x_index & ENTRANCE_X_INDEX
    down = y_index & ENTRANCE_Y_INDEX
    x = rom[where.offset(where.entrance_x_low + across)]
    y = rom[where.offset(where.entrance_y_low + down)]
    coarse = (screen & ENTRANCE_SCREEN) << 8
    if vertical:
        x |= rom[where.offset(where.entrance_x_high + across)] << 8
        y |= coarse
    else:
        x |= coarse
        y |= rom[where.offset(where.entrance_y_high + down)] << 8
    return PlayerPosition(x, y)


def arrival_position(
    rom: bytes, arrival: Arrival, vertical: bool = False, *, where: Addresses
) -> PlayerPosition:
    """Where an arrival puts the player, in level pixels: a row of the
    arrival table, or a stock entrance read as one
    (:mod:`smw_tools.arrivals`).

    An arrival placed at one of the stock game's shared positions is
    :func:`entrance_position`'s. One placed at a tile is the tile, sixteen
    pixels a column and a row, with the screen along the level's own axis in
    place of the high bits there: across in a horizontal level, where the
    row keeps its own, and down in a vertical one, where the column does.
    """
    if not arrival.tile:
        return entrance_position(
            rom, arrival.screen, arrival.column, arrival.row, vertical, where=where
        )
    coarse = (arrival.screen & ENTRANCE_SCREEN) << 8
    if vertical:
        return PlayerPosition(arrival.column << 4, coarse | (arrival.row & 0x0F) << 4)
    return PlayerPosition(coarse | (arrival.column & 0x0F) << 4, arrival.row << 4)


def main_arrival_row(rom: bytes, level: int, *, where: Addresses) -> int | None:
    """Where ``level``'s main row of the arrival table starts in the image,
    as a file offset, or ``None`` on a cartridge that has no such table and
    places the player by the secondary header's own bits."""
    table = where.roles.get(ARRIVALS.roles[0])
    if table is None:
        return None
    return where.offset(table) + ARRIVALS.spans(level)[0][0]


def camera_start(start: PlayerPosition) -> int:
    """The byte to put in :data:`LAYER1_INITIAL_Y` to frame a start at ``start``.

    :data:`CAMERA_SETTLED_Y` above the player, which is the line the game's own
    scroll code walks the camera towards, clamped to the range that code works
    in -- ``$00`` to :data:`CAMERA_LOWEST_Y`.

    Horizontal levels only, which is all :func:`camera_patch` uses it for. In a
    vertical level the byte is merely the low half of a camera whose high byte
    is the entrance screen, and clamping it in isolation would mean something
    else entirely.
    """
    return max(0, min(CAMERA_LOWEST_Y, start.y - CAMERA_SETTLED_Y))


def layer2_scroll_shift(rom: bytes, level: int, *, where: Addresses) -> int | None:
    """How far ``CODE_00A796`` shifts Layer 1's initial Y for this level, or
    None where Layer 2 does not scroll vertically and there is no offset at all.

    The setting is indexed by the high nybble of the same ``$05F000`` byte whose
    low nybble picks the entrance Y -- see :data:`L2_VERT_SCROLL_SETTINGS`.

    **A setting above the table's largest is that largest, not "no offset".**
    ``CODE_00A796`` branches on a decrementing counter rather than on the value,
    and its second ``DEY : BEQ`` falls through for every ``Y >= 3``, so 3 and
    everything above it take the same three shifts:

    .. code-block:: asm

        CODE_00A7A7:
            LDA.b !RAM_SMW_Mirror_CurrentLayer1YPosLo
            LSR
            DEY
            BEQ.b CODE_00A7AF       ; only setting 2 leaves here
            LSR
            LSR                     ; 3 and up all land on three shifts

    The stock cart cannot reach it -- ``L2VertScrollSettings`` holds only
    ``$00``-``$03`` -- but Lunar Magic hijacks the table's upper half, so a hack
    can. Reading such a value as "no vertical scroll" would skip the Layer 2
    compensation in :func:`camera_patch` and ship a background off by the whole
    camera move, silently, which is the one outcome that patch exists to
    prevent.
    """
    index = rom[where.offset(where.secondary_header_y + level)] >> 4
    setting = rom[where.offset(where.l2_vert_scroll_settings) + index]
    return L2_OFFSET_SHIFT.get(min(setting, max(L2_OFFSET_SHIFT)))


def level_request_bytes(level: int) -> tuple[int, int]:
    """The ``$7E0109`` and ``$7E1F11`` values that request ``level``.

    ``SpecifySublevelToLoad`` reads ``$0109`` as the level to load, but through
    two tests that between them leave a fifth of the cartridge unnameable: a
    ``$00`` there means "no override, read the overworld tile", and anything
    from ``$25`` up is stored ``$24`` higher than the level it asks for, which
    puts the low bytes ``$DC`` through ``$FF`` past a byte.

    So the value depends on whether the branch that enforces the test is still
    the game's. For every other level this returns the adjusted value the stock
    routine expects; for the low bytes it cannot express it returns the level's
    own, which is what the routine reads **once
    :meth:`CartSession.direct_level_numbers` has turned that branch into a
    ``BRA``**. The two belong together, and neither is useful alone -- writing
    an unadjusted ``$C5`` to an unpatched cartridge would load level ``$0A1``
    without complaining.
    """
    if not 0 <= level <= 0x1FF:
        raise ValueError(f"level {hexnum(level, 3)} is outside $000-$1FF")
    low, high = level & 0xFF, (level >> 8) & 1
    if needs_direct_request(level):
        return low, high
    return (low if low < 0x25 else low + 0x24), high


def needs_direct_request(level: int) -> bool:
    """Whether asking for ``level`` means patching a branch first.

    True for the low bytes the stock routine's two tests cannot produce --
    ``$00``, and ``$DC`` through ``$FF``. That is ``$000``, ``$100``, and
    everything from ``$0DC`` to ``$0FF`` and ``$1DC`` to ``$1FF``: real levels
    holding real data, unreachable only because of how the request is spelled.
    """
    low = level & 0xFF
    return low == 0x00 or low > 0xDB


#: What each of the two branches is in the game's own code -- ``BNE`` for the
#: override test, ``BCC`` for the adjustment -- and what replaces it. Checked
#: before anything is written: a cartridge whose branch is not the game's is
#: one this cannot reason about, and patching it blind would run a hack's own
#: code with a condition removed.
BRANCH_NOT_EQUAL = 0xD0
BRANCH_CARRY_CLEAR = 0x90
BRANCH_ALWAYS = 0x80

#: Every level the emulated loader can be asked for, in order.
#:
#: All of them: the levels the request cannot spell are reached by patching the
#: branch that says so -- :func:`needs_direct_request` -- for the length of the
#: load. A cartridge whose branch is not the game's refuses those levels when
#: one is asked for, which is a fact about that image rather than about the set.
REQUESTABLE_LEVELS = tuple(range(0x200))


def sublevel_setup_tables(where: Addresses) -> tuple[tuple[int, int], ...]:
    """Every region ``SMW_SpecifySublevelToLoad`` reads, as (offset, length).

    **That routine runs at the top of game mode ``$11``, not inside the
    loader**, so :meth:`SmwLevelLoader._rebuild` -- which calls the loader over
    a warm state -- never runs it. Ten of the forty-four addresses it
    establishes are read afterwards and written by nothing the rebuild calls:
    both layer pointers and the sprite list pointer, which
    :meth:`~SmwLevelLoader._prime_loader` and :meth:`~SmwLevelLoader._run_loader`
    put back by hand from the patched image; and the player's start, the
    camera's, and the Layer 3 setting, which come from the tables below.

    Those six are correct on a rebuild for one reason only: it starts from a
    warm state of the *same level*, and the tables are indexed by the level
    number, so the warm state's values are this level's. That holds exactly
    while no patch moves the tables -- which is what
    :func:`patches_reach_sublevel_setup` is asked, and why an entrance edit has
    to take the full game-mode path.
    """
    return (
        # The four secondary-header tables, one byte per level. Bits of these
        # index everything below.
        (where.offset(where.secondary_header_y), LEVEL_SLOTS),
        (where.offset(where.secondary_header_x), LEVEL_SLOTS),
        (where.offset(where.secondary_header_fg_position), LEVEL_SLOTS),
        (where.offset(where.secondary_header_entrance), LEVEL_SLOTS),
        # Where the player starts: sixteen Y positions and eight X, each a low
        # and a high byte.
        (where.offset(where.entrance_y_low), ENTRANCE_Y_INDEX + 1),
        (where.offset(where.entrance_y_high), ENTRANCE_Y_INDEX + 1),
        (where.offset(where.entrance_x_low), ENTRANCE_X_INDEX + 1),
        (where.offset(where.entrance_x_high), ENTRANCE_X_INDEX + 1),
        # Where the camera starts, both layers of it.
        (where.offset(where.layer1_initial_y), INITIAL_Y_POSITIONS),
        (where.offset(where.layer2_initial_y), INITIAL_Y_POSITIONS),
        (where.offset(where.l2_vert_scroll_settings), L2_SCROLL_SETTINGS),
    )


#: How many (translevel, flags) pairs ``InitializeSaveData`` applies to a new
#: file's tile settings.
INITIAL_LEVEL_FLAG_PAIRS = 8


def initial_level_flags(rom: bytes, *, where: Addresses) -> tuple[tuple[int, int], ...]:
    """The (translevel, flags) pairs a new save file's tile settings start
    from -- the walkability the map opens with before anything is beaten.

    Read off the image rather than held as constants so a base that edits the
    table keeps its own opening. (Lunar Magic abandons this table for one of
    its own; a cart it has touched starts a test run from vanilla's opening
    instead.) Empty for an image too short to hold the table -- a stub, not a
    cartridge.
    """
    start = where.offset(where.initial_level_flags)
    end = start + INITIAL_LEVEL_FLAG_PAIRS * 2
    if len(rom) < end:
        return ()
    return tuple((rom[offset], rom[offset + 1]) for offset in range(start, end, 2))
