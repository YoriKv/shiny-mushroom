"""Per-level graphics: the row a level names its files in, as the editor
keeps it.

A stock level loads the files its two header tilesets name -- sixteen fixed
sets of four per list, every one of them a stock file. Under the
``level-graphics`` feature (``Config/LevelGraphics.asm``,
[../../docs/smw/level-graphics.md](../../docs/smw/level-graphics.md)) a
level may carry a **row of its own**: sixteen words, which file each of
FG1, FG2, BG1, FG3, BG2, BG3, SP1-SP4 loads, which file its animated tiles
come out of, which file each of the four Layer 3 graphics slots LG1-LG4
loads and which Layer 3 tilemap file LT3 names, ``$FFFF`` where the slot
keeps the tileset's -- for the animated tiles, the game's own ``GFX33``, and
for LG1-LG4 the stock ``GFX28``-``GFX2B``. The editor edits all sixteen
(:data:`EDITED_SLOTS`), each from the catalogue of files its shape allows
(:func:`slot_choices`). The row's shape, its fragment grammar and the
arithmetic the stubs apply are :mod:`smw_tools.level_graphics`'s; this
module is what the editor adds:

- **The document's form.** :attr:`shiny_mushroom.edit.Level.graphics` holds
  the row as bytes -- empty for a level with none -- and :func:`check` is
  what that has to look like. A row of all ``$FFFF`` and no row are the same
  level, and :func:`is_inherit` says so, so a save writes the tileset's for
  either.
- **The storage.** The level's own container: the row is the ExGFX words of
  the ``.mwl`` its Layer 1 comes out of
  (:attr:`shiny_mushroom.mwl.Container.graphics_row`), written in the same
  rewrite as the streams, so a level sharing a container shares the row.
  The fragment the build reads the rows through is derived from the
  containers by the project build
  (:func:`smw_tools.level_graphics.fragment_from_containers`), and nothing
  else holds a copy.
- **What the dialog offers.** :func:`slot_choices` is the file catalogue
  each slot may name -- the set's files and the ones the project added, of
  the shapes that slot takes -- and
  :func:`list_rows` / :func:`tileset_rows` the tileset lists read off the
  cartridge, which is what the header's defaults are greyed in from.

Qt-free, like everything outside :mod:`shiny_mushroom.ui`.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from shiny_mushroom.cart_image import COMPACT_SLOT_VRAM as COMPACT_VRAM
from shiny_mushroom.cart_image import SLOT_VRAM, gfx_list_rows, tileset_gfx_rows
from shiny_mushroom.header import HEADER_SIZE, field_value
from shiny_mushroom.project_files import scanning_once
from smw_tools import graphics as codec
from smw_tools import graphics_memory, packed
from smw_tools.graphics import SLOT_BYTES, TileFormat
from smw_tools.level_graphics import (
    BYPASS_NO_FILE,
    COMPACT_MAPS,
    COMPACT_MODES,
    COMPACT_SLOTS,
    LAYER_SLOTS,
    ROW_BYTES,
    SLOT_FORMATS,
    STOCK_LAYER3,
    TILEMAP_SIZES,
    UPLOAD_SLOTS,
    UPLOADED_SLOTS,
    LevelGraphics,
    LevelGraphicsError,
    decode,
    encode,
    makes_compact,
    rows_from_containers,
    tilemap_layout,
    tilemap_word,
)

# Re-exported rather than defined here: the inherit rule and the level bound
# are the row's own, settled in `smw_tools.level_graphics` where the fragment
# grammar reads them, and the editor asks the same two questions of a record.
from smw_tools.level_graphics import INHERIT_ROW as INHERIT_ROW
from smw_tools.level_graphics import LEVELS as LEVELS
from smw_tools.level_graphics import SLOTS as SLOTS_OF_ROW
from smw_tools.level_graphics import check_level as check_level
from smw_tools.level_graphics import is_inherit as is_inherit

if TYPE_CHECKING:
    from shiny_mushroom.addresses import Addresses
    from shiny_mushroom.project import Project
    from shiny_mushroom.raster import Raster


#: The slots the editor offers, in the order its dialog lists them: the
#: eight VRAM slots in upload order, the animated tiles, then the two
#: background slots Lunar Magic adds, the four Layer 3 graphics slots and
#: the Layer 3 tilemap. Index ``n`` of this is index ``n`` of a slot list
#: everywhere in the editor -- below
#: :data:`~smw_tools.level_graphics.LAYER_SLOTS` a layer slot, below
#: :data:`~smw_tools.level_graphics.UPLOAD_SLOTS` a VRAM slot.
EDITED_SLOTS: tuple[str, ...] = (
    *UPLOADED_SLOTS, "AN2", "BG2", "BG3", "LG1", "LG2", "LG3", "LG4", "LT3",
)  # fmt: skip

# -- what each slot is called ------------------------------------------------
#
# **One vocabulary**, and this is where it is kept: the Level Graphics dialog's
# rows and headings, the Graphics Files window, the import's Kind column, the
# words an imported file is named with on disk and the build's problems all
# read these. Lunar Magic's abbreviation -- FG1, SP3, LT3 -- goes beside the
# words wherever a slot is named, for the people who know the tool, and is
# never the only thing said.

#: What kind of file each slot loads, in the words a person reads. Layer 1
#: and 2 draw from one pool of tiles, so the six slots the FG/BG tileset and
#: Lunar Magic's two background slots fill are one kind whichever layer a
#: tile ends up on; a sprite graphics slot is OBJ tiles; the animated tiles,
#: the four Layer 3 graphics slots and the Layer 3 tilemap are a kind each.
KIND_LAYER = "Layer 1 and 2 tiles"
KIND_SPRITE = "Sprite tiles"
KIND_ANIMATED = "Animated tiles"
KIND_LAYER3 = "Layer 3 tiles"
KIND_TILEMAP = "Layer 3 tilemap"
#: Raw bytes only the level animations' frames read: a Lunar Magic hack's
#: alternate ExAnimation files, which no slot loads.
KIND_FRAMES = "Animation frames"
#: A file slots of more than one kind name, and one no slot names.
KIND_MIXED = "Mixed tiles"
KIND_UNUSED = "Unused"

#: The kinds a file can be named for, in the order a list offers them.
KINDS: tuple[str, ...] = (
    KIND_LAYER,
    KIND_SPRITE,
    KIND_ANIMATED,
    KIND_LAYER3,
    KIND_TILEMAP,
    KIND_FRAMES,
    KIND_MIXED,
    KIND_UNUSED,
)

#: The slots of each kind, in the order of the tile numbers they hold.
_TILE_SLOTS: dict[str, tuple[str, ...]] = {
    KIND_LAYER: ("FG1", "FG2", "BG1", "FG3", "BG2", "BG3"),
    KIND_SPRITE: ("SP1", "SP2", "SP3", "SP4"),
    KIND_ANIMATED: ("AN2",),
    KIND_LAYER3: ("LG1", "LG2", "LG3", "LG4"),
    KIND_TILEMAP: ("LT3",),
}
SLOT_KIND: dict[str, str] = {
    slot: kind for kind, slots in _TILE_SLOTS.items() for slot in slots
}

#: How the dialog groups the sixteen: under each heading the slots in the
#: order of the tile numbers they hold. Layer 3's tiles and its tilemap are
#: one heading, since one picture is made of the two.
LAYER3_HEADING = "Layer 3"
SLOT_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (KIND_LAYER, _TILE_SLOTS[KIND_LAYER]),
    (KIND_SPRITE, _TILE_SLOTS[KIND_SPRITE]),
    (KIND_ANIMATED, _TILE_SLOTS[KIND_ANIMATED]),
    (LAYER3_HEADING, (*_TILE_SLOTS[KIND_LAYER3], *_TILE_SLOTS[KIND_TILEMAP])),
)

#: How many tiles one graphics slot holds: 128, a slot's ``$1000`` bytes at
#: 4bpp or a Layer 3 graphics slot's ``$800`` at 2bpp.
TILES_PER_SLOT = 0x80


def tile_range(slot: str) -> tuple[int, int] | None:
    """The tile numbers ``slot`` holds, first and last -- ``FG1`` is Layer 1
    and 2 tiles ``$000``-``$07F``, ``BG2`` ``$200``-``$27F``, ``SP3`` sprite
    tiles ``$100``-``$17F``, ``LG2`` Layer 3 tiles ``$080``-``$0FF`` -- or
    ``None`` for the animated tiles and the tilemap, which are not a slot's
    tiles. A tile number is what a tilemap word's char field or an OBJ's tile
    field says, so this is how a person finds which slot drew a tile."""
    slots = _TILE_SLOTS[SLOT_KIND[slot]]
    if SLOT_KIND[slot] in (KIND_ANIMATED, KIND_TILEMAP):
        return None
    first = slots.index(slot) * TILES_PER_SLOT
    return first, first + TILES_PER_SLOT - 1


def slot_label(slot: str) -> str:
    """What ``slot`` is called under its heading (:data:`SLOT_GROUPS`):
    ``Tiles $200-$27F``, ``Animated tiles``, ``Tilemap``."""
    held = tile_range(slot)
    if held is not None:
        return f"Tiles ${held[0]:03X}-${held[1]:03X}"
    return "Tilemap" if slot == "LT3" else SLOT_KIND[slot]


def slot_title(slot: str) -> str:
    """What ``slot`` is called on its own, where no heading says the kind:
    ``Layer 1 and 2 tiles $200-$27F``, ``Sprite tiles $000-$07F``,
    ``Animated tiles``, ``Layer 3 tilemap``."""
    held = tile_range(slot)
    kind = SLOT_KIND[slot]
    return kind if held is None else f"{kind} ${held[0]:03X}-${held[1]:03X}"


def slot_spoken(slot: str) -> str:
    """:func:`slot_title` with Lunar Magic's abbreviation beside it --
    ``Layer 1 and 2 tiles $200-$27F (BG2)`` -- which is how a message names
    a slot."""
    return f"{slot_title(slot)} ({slot})"


def kind_of_slots(slots: Iterable[str]) -> str:
    """The kind of a file ``slots`` name: theirs where they agree,
    :data:`KIND_MIXED` where they do not, :data:`KIND_UNUSED` for none."""
    kinds = {SLOT_KIND[slot] for slot in slots}
    if not kinds:
        return KIND_UNUSED
    return kinds.pop() if len(kinds) == 1 else KIND_MIXED


def file_kind_word(kind: str) -> str:
    """A kind as an imported file's name carries it: the same words, lower
    case -- ``GFX211 layer 1 and 2 tiles.bin``."""
    return kind.lower()


#: Which catalogue each slot names a file from (:func:`slot_choices`): a
#: VRAM graphics slot's 128 tiles, BG2's and BG3's 128 4bpp tiles -- of the
#: game's own, only those the project holds at 4bpp -- the animated tiles,
#: Layer 3's 2bpp tiles, or a Layer 3 tilemap.
SLOT_FILES, BACKGROUND_FILES, ANIMATED_FILES, LAYER3_FILES, TILEMAP_FILES = (
    "slot",
    "background",
    "animated",
    "layer3",
    "tilemap",
)
CATALOGUE_OF_SLOT: dict[str, str] = {
    **dict.fromkeys(UPLOADED_SLOTS, SLOT_FILES),
    **dict.fromkeys(COMPACT_SLOTS, BACKGROUND_FILES),
    "AN2": ANIMATED_FILES,
    **dict.fromkeys(("LG1", "LG2", "LG3", "LG4"), LAYER3_FILES),
    "LT3": TILEMAP_FILES,
}

#: The format codes each catalogue offers of a project's own files
#: (:data:`smw_tools.graphics_memory.FORMATS`).
#: The cartridge's own rule (:data:`smw_tools.level_graphics.SLOT_FORMATS`),
#: read per catalogue.
CATALOGUE_FORMATS: dict[str, tuple[int, ...]] = {
    catalogue: tuple(
        sorted(
            SLOT_FORMATS[
                next(s for s, held in CATALOGUE_OF_SLOT.items() if held == catalogue)
            ]
        )
    )
    for catalogue in (
        SLOT_FILES,
        BACKGROUND_FILES,
        ANIMATED_FILES,
        LAYER3_FILES,
        TILEMAP_FILES,
    )
}


def file_of(word: int | None, slot: str) -> int | None:
    """The file a row's word names in ``slot``: the word itself, but for
    LT3, whose word carries the tilemap's layout over the file
    (:func:`smw_tools.level_graphics.tilemap_layout`)."""
    if word is None or slot != "LT3":
        return word
    return tilemap_layout(word)[0]


def tilemap_word_for(
    file: int | None, size: int, held: int | None, *, whole: bool | None = None
) -> int | None:
    """LT3's word for ``file``, a tilemap of ``size`` bytes: ``held`` -- the
    word the row holds now -- where that already names the file at a size
    the file has, so its layout survives; otherwise the file at its own
    size, uploaded whole or below the status bar as ``whole`` says, or as
    ``held`` was (below it, where nothing was). **Never a size the file is
    shorter than**: the cartridge uploads that many bytes whatever follows
    the file, so a word naming a ``$1000`` file at ``$2000`` draws the lower
    half of the map out of the next file in the bank."""
    if file is None:
        return None
    if size not in TILEMAP_SIZES:
        size = TILEMAP_SIZES[0]
    if held is not None and file_of(held, "LT3") == file:
        _file, claimed, was_whole = tilemap_layout(held)
        if whole is None or whole == was_whole:
            if claimed <= size:
                return held
        return tilemap_word(
            file, size=min(claimed, size), whole=was_whole if whole is None else whole
        )
    keep = whole if whole is not None else held is not None and tilemap_layout(held)[2]
    return tilemap_word(file, size=size, whole=keep)


def tilemap_sizes_for(length: int | None) -> tuple[int, ...]:
    """The layouts a tilemap file of ``length`` bytes may be uploaded at:
    every size it holds, largest first -- all three where the length is not
    known."""
    if length is None:
        return TILEMAP_SIZES
    return tuple(size for size in TILEMAP_SIZES if size <= length)


def slot_file(record: bytes, slot: str) -> int | None:
    """The file ``record`` names in ``slot``, or ``None`` for the tileset's;
    an empty record is a level with no row."""
    if not record:
        return None
    return decode(bytes(record)).file(slot)


def with_files(record: bytes, files: Mapping[str, int | None]) -> bytes:
    """``record`` -- empty for no row -- with ``files`` written over its
    slots, every slot ``files`` does not name kept as it was."""
    held = decode(bytes(record)) if record else LevelGraphics()
    named = {slot.lower(): held.file(slot) for slot in SLOTS_OF_ROW}
    named.update({slot.lower(): file for slot, file in files.items()})
    return encode(LevelGraphics(**named))


def check(record: bytes) -> bytes:
    """``record`` if it is the size a row is and names nothing a container
    cannot hold, or raise. ``GFX7F`` is the one number refused: it is what
    Lunar Magic writes for a slot with no file
    (:data:`smw_tools.level_graphics.BYPASS_NO_FILE`), so a row naming it
    would read back as the tileset's."""
    record = bytes(record)
    if len(record) != ROW_BYTES:
        raise LevelGraphicsError(
            f"a level's graphics row is {ROW_BYTES} bytes, not {len(record)}"
        )
    if BYPASS_NO_FILE in decode(record).files:
        raise LevelGraphicsError(
            f"GFX{BYPASS_NO_FILE:02X} is the number Lunar Magic keeps for a slot "
            "with no file, and a level cannot name it"
        )
    return record


#: The five Layer 3 slots, in row order.
LAYER3_ROW_SLOTS: tuple[str, ...] = ("LG1", "LG2", "LG3", "LG4", "LT3")


def layer3_words(record: bytes) -> tuple[int | None, ...]:
    """What ``record`` names in the five Layer 3 slots -- LG1-LG4's files,
    ``None`` for the stock file the slot holds, and LT3's whole word,
    ``None`` for the tileset's Layer 3 image. What a capture was loaded
    under, kept so the canvas can swap a Layer 3 slot as it does the eight
    (:func:`shiny_mushroom.cart_image.vram_with_layer3`)."""
    return tuple(slot_file(record, slot) for slot in LAYER3_ROW_SLOTS)


def animated_file(record: bytes) -> int | None:
    """Which file ``record`` names for its animated tiles, or ``None`` for
    the game's own ``GFX33`` -- which an empty record and :data:`INHERIT`
    both mean.

    The row's AN2 word, asked for on its own because it is the one slot
    the canvas cannot swap: the animated tiles reach VRAM three four-tile
    blocks at a time out of a WRAM buffer no capture holds, so a level whose
    animated file has moved is one the emulator has to be asked about again
    (:meth:`shiny_mushroom.ui.main_window.MainWindow._sync_graphics`).
    """
    return slot_file(record, "AN2")


# -- reading the rows out of the containers ----------------------------------


def rows_for(files: Mapping[int, Path]) -> dict[int, bytes]:
    """The row each level carries, by level number, for the levels whose row
    names a file -- ``files`` being each level's Layer 1 container.

    **The editor's one reading of the containers**: whole-project and
    one-level alike (:meth:`shiny_mushroom.project.Project.level_graphics`
    and :meth:`~shiny_mushroom.project.Project.level_graphics_record` are
    both this), so the inherit rule and the sharing -- one container, one
    row, however many level numbers point at it -- are decided in one
    place. What the build's derived fragment names, read the same way
    (:func:`smw_tools.level_graphics.rows_from_containers`).

    Reading every container costs about 600 ms on the DrvFs a Windows
    checkout is under, so the whole-project call is remembered per project
    write rather than taken once per level redraw -- by
    :meth:`shiny_mushroom.project.Project.level_graphics`, not here.
    """
    return {level: encode(held) for level, held in rows_from_containers(files).items()}


def record(files: Mapping[str, int | None] | LevelGraphics) -> bytes:
    """A row's bytes out of a :class:`~smw_tools.level_graphics.LevelGraphics`
    -- or a mapping of slot name to file, ``None`` keeping the tileset's."""
    if isinstance(files, LevelGraphics):
        held = files
    else:
        held = LevelGraphics(**{slot.lower(): file for slot, file in files.items()})
    return encode(held)


# -- what the cartridge says -------------------------------------------------


def list_rows(
    rom: bytes, where: Addresses
) -> tuple[tuple[bytes, ...], tuple[bytes, ...]] | None:
    """The two tileset lists as the image holds them -- ``SpriteGFXList``'s
    26 rows, then ``FGAndBGGFXList``'s -- or ``None`` on a base that
    declares neither (:func:`shiny_mushroom.cart_image.gfx_list_rows`)."""
    return gfx_list_rows(rom, where=where)


def tileset_rows(
    rom: bytes, where: Addresses, sprite_tileset: int, fg_bg_tileset: int
) -> tuple[bytes, bytes]:
    """The four files ``sprite_tileset`` loads and the four ``fg_bg_tileset``
    does, as the header's two fields would have the stock game load them:
    what :meth:`~shiny_mushroom.edit.Level.effective_graphics` lays the row
    over (:func:`shiny_mushroom.cart_image.tileset_gfx_rows`)."""
    return tileset_gfx_rows(rom, sprite_tileset, fg_bg_tileset, where=where)


# -- what the slots hold -----------------------------------------------------

#: The palette row a slot's tiles are drawn under in a preview: the
#: header-selected foreground palette for the four layer slots, the first
#: sprite palette for the four sprite ones -- the guess
#: :func:`shiny_mushroom.graphics.default_row` makes, made per *slot* rather
#: than per file, so that an added file in a sprite graphics slot is drawn
#: in sprite colours. A tile's palette is its tilemap entry's, never the
#: file's, so there is no right answer here; there is only a useful one.
LAYER_ROW = 2
SPRITE_ROW = 8

#: Each slot's VRAM address as the console and ``Memory/VRAM.asm`` write it,
#: in *words* -- :data:`shiny_mushroom.cart_image.SLOT_VRAM` counts the bytes
#: this module reads a capture by.
SLOT_WORDS: tuple[int, ...] = tuple(at // 2 for at in SLOT_VRAM)

#: What the console keeps in the VRAM the eight slots leave between them, as
#: ``(word address, what is there)``. The slots are words ``$0000``-``$1FFF``
#: and ``$6000``-``$7FFF``; the tilemaps and the 2bpp Layer 3 tiles fill the
#: gap, which is why a panel that shows the slots alone steps from ``$1800``
#: to ``$6000``. Named rather than drawn: none of it is a slot's 128 4bpp
#: tiles, and a tilemap is not a picture at all. The map is the
#: ``!Define_SMW_Layer*VRAMLocation`` values in ``SMW/Misc_Defines_SMW.asm``,
#: turned into word addresses by ``SMW/Memory/WRAM_Extended.asm``
#: (``docs/smw/graphics-loading.md``).
OTHER_VRAM: tuple[tuple[int, str], ...] = (
    (0x2000, "Layer 1 tilemap, 64×64"),
    (0x3000, "Layer 2 tilemap, 64×64"),
    (0x4000, "Layer 3 tiles, 2bpp (GFX28-GFX2B)"),
    (0x5000, "Layer 3 tilemap, 64×64"),
    (0x5800, "Mode 7 bosses' Layer 1 tilemap"),
)

#: The same for a compact level (:func:`is_compact`): BG2 and BG3 hold words
#: ``$2000``-``$2FFF`` and are bands of their own, and the two layer
#: tilemaps share ``$3000``-``$3FFF``, each a window two screens across
#: (:data:`smw_tools.level_graphics.COMPACT_MAPS`,
#: ``docs/smw/compact-levels.md``).
COMPACT_OTHER_VRAM: tuple[tuple[int, str], ...] = (
    (COMPACT_MAPS[0], "Layer 1 tilemap, 64×32"),
    (COMPACT_MAPS[1], "Layer 2 tilemap, 64×32"),
    *OTHER_VRAM[2:],
)


def vram_bands(compact: bool = False) -> tuple[tuple[str, int], ...]:
    """The slots a window onto a level's VRAM shows, in VRAM order, each with
    its byte offset: the eight upload slots, and in a compact level BG2 and
    BG3 between FG3 and SP1, where their tiles are."""
    bands = list(zip(UPLOADED_SLOTS, SLOT_VRAM, strict=True))
    if compact:
        bands[LAYER_SLOTS:LAYER_SLOTS] = zip(COMPACT_SLOTS, COMPACT_VRAM, strict=True)
    return tuple(bands)


def other_vram(compact: bool = False) -> tuple[tuple[int, str], ...]:
    """:data:`OTHER_VRAM` or :data:`COMPACT_OTHER_VRAM`."""
    return COMPACT_OTHER_VRAM if compact else OTHER_VRAM


#: Where the game DMAs a block of animated tiles, as VRAM *word* addresses:
#: ``DATA_05B93B`` (``SMW/Banks/Bank05.asm``), three destinations per animation
#: slot over the eight ``ROUTINE_SMW_LevelTileAnimations`` selects with
#: ``EffFrame & $07``. The table's entries are offsets from
#: ``!VRAM_SMW_Layer1GFXVRAMLocation``, which is word ``$0000``, so they are
#: read here as they are written there; ``$0000`` is the entry
#: ``ROUTINE_SMW_UploadLevelAnimations`` skips, and the last two rows are the
#: game's own unused ones.
ANIMATION_VRAM: tuple[tuple[int, int, int], ...] = (
    (0x0600, 0x0640, 0x0680),
    (0x0740, 0x0EA0, 0x0800),
    (0x0500, 0x0540, 0x0580),
    (0x05C0, 0x0780, 0x07C0),
    (0x0DA0, 0x06C0, 0x0700),
    (0x04C0, 0x0440, 0x0480),
    (0x0400, 0x0000, 0x0000),
    (0x0000, 0x0000, 0x0000),
)

#: How much one of those DMAs writes: ``$80`` bytes, which is four 4bpp tiles.
ANIMATION_BLOCK = 0x80

#: The one destination ``ROUTINE_SMW_UploadLevelAnimations`` does not write
#: whole: it tests the third of a row's three destinations against ``$0800``
#: and sends that one as two ``$40``-byte halves, the second to ``$0900``, so
#: its four tiles are two here and two a page further on. Only frame 1's third
#: entry is ``$0800``, which is why the value alone names it.
ANIMATION_SPLIT: dict[int, tuple[int, int]] = {0x0800: (0x0800, 0x0900)}


def _animated_tiles() -> tuple[frozenset[int], ...]:
    """:data:`ANIMATED_TILES`, worked out once from the table above."""
    tile = TileFormat.PLANAR_4BPP.tile_bytes
    found: list[set[int]] = [set() for _ in SLOT_VRAM]
    for row in ANIMATION_VRAM:
        for where in row:
            if not where:
                continue  # the entry the uploader skips
            halves = ANIMATION_SPLIT.get(where)
            size = ANIMATION_BLOCK if halves is None else ANIMATION_BLOCK // 2
            for at in halves or (where,):
                start = at * 2  # the table counts words, a slot's run bytes
                slot = next(
                    (
                        index
                        for index, base in enumerate(SLOT_VRAM)
                        if base <= start < base + SLOT_BYTES
                    ),
                    None,
                )
                if slot is None:  # a hack's destination outside the eight
                    continue
                first = (start - SLOT_VRAM[slot]) // tile
                found[slot].update(range(first, first + size // tile))
    return tuple(frozenset(one) for one in found)


#: Which of a slot's 128 tiles the animated tiles own, by slot -- what no file
#: a slot names can put on screen.
#:
#: ``ROUTINE_SMW_LevelTileAnimations`` runs every frame and DMAs three blocks
#: out of ``GFX33`` over the layer slots, so within eight frames of any capture
#: these tiles hold the animation rather than the slot's file: **all 64 tiles
#: of FG1's lower half**, ``$40``-``$7F``, and twelve of FG2. Pointing a slot at
#: another file cannot move them, and neither can repainting that file --
#: :func:`shiny_mushroom.cart_image.vram_with_graphics` leaves them because the
#: capture no longer agrees with the file being replaced, and a real cartridge
#: overwrites them again on the next frame either way. A window onto VRAM says
#: so rather than letting a reader think the edit failed.
#:
#: The player's own window of SP1 is not here: ``MarioGFXDMA`` writes tiles
#: ``$00``-``$09`` and ``$7F`` of it, which is the same rule and a different
#: table (``docs/smw/graphics-loading.md``).
ANIMATED_TILES: tuple[frozenset[int], ...] = _animated_tiles()


def slot_sheets(
    vram: bytes, cgram: bytes, row: int | None = None, *, compact: bool = False
) -> tuple[Raster, ...]:
    """What VRAM holds for each slot of :func:`vram_bands` -- the eight, and
    BG2 and BG3 after FG3 where ``compact`` -- its 128 tiles as a
    sixteen-column sheet, under ``row`` of ``cgram`` -- or, ``None``, under
    :data:`LAYER_ROW` for the layer slots and :data:`SPRITE_ROW` for the
    sprite ones.

    **Read out of the capture, not out of the files.** This is the VRAM the
    canvas draws the level from, so it is what the level *has*: the
    uploader's 3bpp expansion and its colour mask already applied, the
    animated tiles and the player where the game put them, and a slot the
    editor has pointed somewhere else already swapped
    (:func:`shiny_mushroom.cart_image.vram_with_graphics`). A capture shorter
    than a slot -- a synthetic one -- is read as zeroes past its end.
    """
    from shiny_mushroom.graphics import raster, scene_rows

    rows = scene_rows(cgram, TileFormat.PLANAR_4BPP)
    sheets = []
    for slot, at in vram_bands(compact):
        held = vram[at : at + SLOT_BYTES].ljust(SLOT_BYTES, b"\x00")
        tiles = codec.decode_tiles(TileFormat.PLANAR_4BPP, held)
        under = row if row is not None else _band_row(slot)
        sheets.append(raster(tiles, rows[under].colours))
    return tuple(sheets)


def _band_row(slot: str) -> int:
    return SPRITE_ROW if SLOT_KIND[slot] == KIND_SPRITE else LAYER_ROW


def default_row(slot: int) -> int:
    """Which CGRAM row a slot is drawn under when nobody has picked one.
    The animated tiles are Layer 1 and 2 tiles like the layer slots' files, and
    are drawn under the same row."""
    return SPRITE_ROW if LAYER_SLOTS <= slot < UPLOAD_SLOTS else LAYER_ROW


# -- what a slot may name ----------------------------------------------------


def choices(project: Project | None) -> list[tuple[int, str, str]]:
    """Every file a VRAM graphics slot may name, as ``(number, name,
    purpose)``: the set's own in number order, then every file the project
    added of a slot's shape. What the dialog lists for FG1-FG3, BG1 and
    SP1-SP4 (BG2 and BG3 take the project's 4bpp files alone, the game's
    own among them where the project holds one at 4bpp,
    :data:`BACKGROUND_FILES`); a stock file's purpose is the catalogue's phrase
    (:data:`shiny_mushroom.graphics.PURPOSES`), an added file's says so.
    ``None`` -- no project -- is the stock files alone.

    **The ten files no slot can take are left out**
    (:func:`smw_tools.graphics.fits_a_slot`): the 2bpp Layer 3 files and
    `GFX27` are uploaded another way entirely, the player and the animated
    tiles decompress past what the slot path reads through, and the two
    credits files are half a slot. No tileset a level can select names one of
    them, so nothing a level already loads goes missing.

    Nothing here is priced -- :func:`shiny_mushroom.graphics.files` encodes
    every edited file to say what it costs, and a list of names does not
    need that.
    """
    return slot_choices(project, SLOT_FILES)


def animated_choices(project: Project | None) -> list[tuple[int, str, str]]:
    """Every file the animated tiles slot may name -- :func:`slot_choices`
    for AN2.

    A different catalogue, because it is a different question. The animated
    tiles are not a VRAM slot: the file is decompressed and expanded into
    WRAM on the way into a level. So the only files here are the ones the
    project added of an animated shape, 3bpp or 4bpp -- and none of them is
    offered to the eight, which would decompress them past what a slot's
    path reads through.

    **`GFX33` is not among them.** Naming it and naming nothing are the same
    file, and the row already spells that as :data:`INHERIT`; offering the
    number as well would let a level ask, in the one spelling a cartridge
    without the managed graphics cannot assemble, for exactly what it gets
    for free."""
    return slot_choices(project, ANIMATED_FILES)


def slot_choices(project: Project | None, catalogue: str) -> list[tuple[int, str, str]]:
    """Every file a slot of ``catalogue`` (:data:`CATALOGUE_OF_SLOT`) may
    name, as ``(number, name, purpose)``: the stock files of the shape it
    takes, then the project's own of the format codes
    :data:`CATALOGUE_FORMATS` gives it.

    A VRAM graphics slot takes the stock files a slot can load; a Layer 3
    graphics slot the stock 2bpp files; the animated tiles and the Layer 3
    tilemap take none of the game's, whose own are what naming nothing
    loads. ``GFX7F`` is a number a container cannot name (:func:`check`
    says why), so a file added under it is not offered whatever its shape.
    """
    from shiny_mushroom.graphics import PURPOSES

    if catalogue == SLOT_FILES:
        stock = [n for n in codec.FILE_NUMBERS if codec.fits_a_slot(n)]
    elif catalogue == BACKGROUND_FILES and project is not None:
        # The game's own slot files the project holds at 4bpp, which BG2 and
        # BG3 take as they take an added 4bpp file.
        wide = project.stock_graphics_formats()
        stock = [
            n
            for n in codec.FILE_NUMBERS
            if codec.fits_a_slot(n) and wide.get(n) == graphics_memory.FORMAT_4BPP
        ]
    elif catalogue == LAYER3_FILES:
        # The four the Layer 3 slots hold on the stock cartridge, and no other
        # 2bpp file: the cartridge loads GFX28-GFX2B or a project's own
        # Layer 3 tiles there, and reads anything else -- GFX2F's credits
        # letters among them -- as the slot's stock file.
        stock = sorted(STOCK_LAYER3.values())
    else:
        stock = []
    out = [(n, codec.file_name(n), PURPOSES[n][1]) for n in stock]
    if project is None:
        return out
    codes = CATALOGUE_FORMATS[catalogue]
    with scanning_once():
        names = project.added_graphics_slots()
        shapes = project.added_graphics_shapes()
        sizes = project.added_graphics_sizes()
    for number, shape in shapes.items():
        if number == BYPASS_NO_FILE or shape.code not in codes:
            continue
        out.append(
            (
                number,
                codec.name_for(number),
                added_purpose(number, names.get(number, ""), shape, sizes.get(number)),
            )
        )
    return out


#: What an added file the project has not named is described as.
ADDED_FILE = "added file"


def added_purpose(
    number: int, file_name: str, shape: packed.AddedShape, size: int | None
) -> str:
    """How a list of files describes added file ``number``: the project's own
    name for it -- its raw file's, ``GFX211 background.bin`` read as
    ``background`` since the number is said beside it, or whatever it was
    renamed to -- and what tells it apart from files of its catalogue: its
    format, where a slot takes two (``4bpp``, ``animated, 3bpp``); its tile
    count, for Layer 3 tiles; for a tilemap, how much of the 64x64 map it
    covers. A file nobody named is :data:`ADDED_FILE`."""
    stem = added_name(number, file_name)
    if stem.lower() in _SAID_BY_THE_LIST:
        stem = "-"  # the import's own word for the kind: the list says it
    words = stem or ADDED_FILE
    if shape.code == graphics_memory.FORMAT_LAYER3_TILEMAP:
        detail = TILEMAP_COVERS.get(size or 0, shape.label)
    elif shape.code == graphics_memory.FORMAT_LAYER3_TILES and size:
        detail = f"{size // TileFormat.PLANAR_2BPP.tile_bytes} tiles"
    else:
        detail = shape.label
    return detail if words == "-" else f"{words}, {detail}"


def added_name(number: int, file_name: str) -> str:
    """The project's own name for added file ``number``, out of its raw
    file's -- ``background`` for ``GFX211 background.bin``, since the number
    is said beside it wherever a file is listed -- or empty where the name
    is the number alone."""
    own = codec.name_for(number)
    stem = Path(file_name).stem
    if stem.upper() == own.upper():
        return ""
    if stem.upper().startswith(own.upper()) and stem[len(own)] in " -_.":
        return stem[len(own) :].strip(" -_.")
    return stem


#: The words an imported file's name may carry that the entry's own detail
#: already says -- an animated or Layer 3 file's kind, as this import and an
#: older one wrote it -- and which would otherwise be said twice.
_SAID_BY_THE_LIST = frozenset(
    {file_kind_word(KIND_ANIMATED), file_kind_word(KIND_LAYER3)}
    | {file_kind_word(KIND_TILEMAP), "animated"}
)


#: How much of Layer 3's 64x64 tilemap a tilemap file of each length covers
#: (:data:`smw_tools.level_graphics.TILEMAP_SIZES`).
TILEMAP_COVERS: dict[int, str] = {
    0x2000: "the whole map, 64x64",
    0x1000: "the top half, 64x32",
    0x800: "the top-left screen, 32x32",
}


#: The level modes the game prepares as a Mode 7 boss scene -- ``$09``,
#: ``$0B`` and ``$10``, the three ``SMW_BeginLoadingLevelData_Loop`` loads
#: no objects for. Their uploader sets the FG/BG tileset to ``$FE``/``$FF``
#: and takes the Mode 7 path before the layer hook, and their sprite rows
#: (``$12``, ``$13``, ``$18``) are past the sixteen a row may overlay, so a
#: level in one of them loads what it always did whatever its row says.
MODE7_BOSS_MODES = frozenset({0x09, 0x0B, 0x10})


def takes_a_row(header: bytes) -> bool:
    """Whether a level with this header would ever have its row read: false
    for the Mode 7 boss modes (:data:`MODE7_BOSS_MODES`), where the dialog
    says so rather than offering files the game will not load."""
    return field_value(header, "level_mode") not in MODE7_BOSS_MODES


# -- a compact level ----------------------------------------------------------
#
# A level whose BG2 or BG3 names a 4bpp file, in a level mode that allows it,
# is laid out compactly: tiles $200-$2FF are BG2's and BG3's, and the two layer
# tilemaps move up to share $3000-$3FFF (docs/smw/compact-levels.md). The
# cartridge decides at the load (`smw_tools.level_graphics.makes_compact`); a
# capture carries the decision it made (`LevelSnapshot.compact`), and these
# make it again for a row that has not been loaded.

FormatOf = Callable[[int], "int | None"]


def format_lookup(project: Project | None) -> FormatOf:
    """The files table's format code for each file number, as the project
    builds it: an added file's recorded code, a stock file's by its raw
    length -- :data:`~smw_tools.graphics_memory.FORMAT_4BPP` for one the
    project holds at 4bpp, which is the one thing a compact level asks of a
    format, and the shape the game ships otherwise -- and ``None`` for a
    number with no file. What :func:`is_compact` reads a row through."""
    formats = {} if project is None else project.added_graphics_formats()
    stock = {} if project is None else project.stock_graphics_formats()

    def format_of(number: int) -> int | None:
        if number in formats:
            return formats[number]
        if number in codec.FILE_NUMBERS:
            return stock.get(number, graphics_memory.stock_default_format(number))
        return None

    return format_of


def is_compact(header: bytes, record: bytes, format_of: FormatOf) -> bool:
    """Whether a level with ``header`` and the row ``record`` -- empty for
    none -- is compact: the cartridge's own decision
    (:func:`smw_tools.level_graphics.makes_compact`), over the header's level
    mode."""
    return makes_compact(
        decode(bytes(record)) if record else None,
        level_mode=field_value(header, "level_mode"),
        format_of=format_of,
    )


def compact_sources(record: bytes, format_of: FormatOf) -> tuple[str, str]:
    """Which slot's tiles BG2 and BG3 hold in a compact level: each its own
    file where it names a 4bpp one, and otherwise **the slot before it,
    copied in** -- FG3's tiles into BG2, BG2's into BG3 -- as
    ``SMW_LevelGraphics_CompactSlots`` and Lunar Magic's loader both leave
    an empty one."""
    held = decode(bytes(record)) if record else None

    def own(slot: str) -> bool:
        file = None if held is None else held.file(slot)
        return file is not None and format_of(file) in SLOT_FORMATS[slot]

    bg2 = "BG2" if own("BG2") else "FG3"
    return bg2, "BG3" if own("BG3") else bg2


def compact_files(
    record: bytes, files: Sequence[int | None], format_of: FormatOf
) -> tuple[int | None, int | None]:
    """The files BG2 and BG3 hold in a compact level whose eight upload
    slots load ``files`` (:func:`compact_sources`): a file the row names, or
    FG3's where the tiles are a copy of FG3's."""
    held = decode(bytes(record)) if record else None
    named = {"FG3": files[UPLOADED_SLOTS.index("FG3")] if files else None}
    for slot in COMPACT_SLOTS:
        named[slot] = None if held is None else held.file(slot)
    bg2, bg3 = compact_sources(record, format_of)
    first = named[bg2]
    return first, first if bg3 == bg2 else named[bg3]


def modes_from_containers(files: Mapping[int, Path]) -> dict[int, int]:
    """Each level's level mode, by number, out of the Layer 1 container
    ``files`` gives it -- its header's level mode field -- for the levels whose
    container could be read."""
    from shiny_mushroom.mwl import MwlError, read_level

    out = {}
    for level, path in files.items():
        try:
            layer1, _sprites = read_level(path.read_bytes())
        except (MwlError, OSError):
            continue
        if len(layer1) >= HEADER_SIZE:
            out[level] = field_value(layer1[:HEADER_SIZE], "level_mode")
    return out


# -- what a row names that the project cannot load ---------------------------


@dataclass(frozen=True)
class UnloadableSlot:
    """A slot of a level's row naming a file the cartridge will not load
    there: one the project has no file under, or one of a shape the slot
    cannot take. The cartridge loads such a slot as though it named nothing
    -- the tileset's file -- so the level is drawn, wrongly."""

    level: int
    slot: str
    file: int
    #: Why, in a phrase.
    why: str

    @property
    def missing(self) -> bool:
        return self.why == MISSING

    def __str__(self) -> str:
        return (
            f"level {self.level:03X} {slot_spoken(self.slot)} names "
            f"{codec.name_for(self.file)}, "
            f"{self.why}"
        )


MISSING = "which the project has no file under"
NOT_TAKEN = "which is not a file that slot takes"


def unloadable(
    project: Project | None,
    rows: Mapping[int, LevelGraphics | bytes],
    modes: Mapping[int, int] | None = None,
) -> list[UnloadableSlot]:
    """Every slot of ``rows`` -- a row by level -- naming a file the project
    has not got, or one the slot cannot take (:func:`slot_choices`), in level
    then slot order -- and an LT3 word claiming more of the map than its file
    holds, which would upload whatever follows the file for the rest; and,
    where ``modes`` gives a level's level mode, a BG2 or BG3 file in a mode
    that is never compact (:data:`~smw_tools.level_graphics.COMPACT_MODES`),
    which the cartridge loads as though the slot named nothing. What
    the build reports, the Source Files window lists against the level's
    container and the Level Graphics dialog marks, and what Import .mwl names
    for a level whose ExGFX are not in the project yet. One scan of the
    overlay for the lot."""
    with scanning_once():
        offered = {
            catalogue: {
                number for number, _name, _purpose in slot_choices(project, catalogue)
            }
            for catalogue in CATALOGUE_FORMATS
        }
        sizes = {} if project is None else project.added_graphics_sizes()
    held = set(codec.FILE_NUMBERS) | set(sizes)
    out = []
    for level, row in sorted(rows.items()):
        record = row if isinstance(row, LevelGraphics) else decode(bytes(row))
        for slot in EDITED_SLOTS:
            word = record.file(slot)
            file = file_of(word, slot)
            if file is None:
                continue
            if file not in offered[CATALOGUE_OF_SLOT[slot]]:
                why = MISSING if file not in held else NOT_TAKEN
                out.append(UnloadableSlot(level, slot, file, why))
            elif (
                slot in COMPACT_SLOTS
                and modes is not None
                and level in modes
                and modes[level] & 0x1F not in COMPACT_MODES
            ):
                out.append(
                    UnloadableSlot(
                        level,
                        slot,
                        file,
                        f"which level mode {modes[level]:02X} does not load: "
                        "a level of that mode is never laid out compactly",
                    )
                )
            elif slot == "LT3" and word is not None:
                claimed = tilemap_layout(word)[1]
                if claimed > sizes.get(file, claimed):
                    out.append(
                        UnloadableSlot(
                            level,
                            slot,
                            file,
                            f"whose ${sizes[file]:X} bytes are fewer than the "
                            f"${claimed:X} the row uploads",
                        )
                    )
    return out
