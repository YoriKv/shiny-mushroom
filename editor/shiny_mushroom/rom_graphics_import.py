"""Bringing a Lunar Magic hack's graphics into a project.

A hack keeps its graphics in its ROM: the stock files where the game keeps
them, and its ExGFX through Lunar Magic's own pointer tables.
:mod:`smw_tools.lunar_magic_rom` reads them out and says which levels and
slots name each; this module turns that reading into a **plan** a person
can read before anything is written, and the plan into one
:meth:`~shiny_mushroom.project.Project.import_graphics` call.

The rules, which are the plan's and nowhere else:

- **Numbers are kept.** The hack's ``$1A3`` is the project's ``GFX1A3``, so
  a level imported from the same hack (Import .mwl) names the right file
  with no translation. ``$FFF`` is never a file here and is skipped. A number
  the project already adds is skipped silently where the bytes and the
  format are the ones that would land, and is otherwise a **conflict** the
  person settles for all at once: replace, or keep the project's.
- **Each file lands uncompressed** in the raw graphics folder, named for the
  person browsing it: the number and what it is, ``GFX1A3 sprite tiles.bin``.
  What it is comes from the slots that name it, in the editor's one
  vocabulary (:data:`KINDS`).
- **Its format comes from the slots that name it.** A graphics slot's file is
  ``$1000`` bytes of 4bpp, and is kept as 3bpp (``$C00``) wherever its fourth
  plane is clear -- Lunar Magic holds every 3bpp file at 4bpp, and the
  collapse is :func:`smw_tools.lunar_magic_rom.expand_3bpp`'s exact inverse --
  **but never a file BG2 or BG3 names**, which the cartridge loads as 4bpp
  alone (:data:`smw_tools.level_graphics.SLOT_FORMATS`): collapsed, the level
  naming it would no longer be laid out compactly.
  An AN2 file is animated tiles at 4bpp, or the 3bpp animated shape where it
  is ``$3000`` bytes with the fourth plane clear; an LG file is Layer 3
  tiles; an LT3 file a Layer 3 tilemap. A file slots of more than one shape
  name is skipped with its size and the reason, unless its length fits
  exactly one format. **A file no level names** lands as the one format its
  length fits, and where it fits several it is :class:`Unnamed`: offered
  with the kinds it could be, and brought in only as the one the person
  chooses (``chosen``).
- **Stock files the hack changed** are a separate choice, off by default,
  since one replaces the project's own file for every level: each lands as
  the raw edit of ``GFXnn.bin`` a pixel save makes, at its stock shape --
  or, one the hack draws with colours 8-15, at 4bpp as the hack holds it,
  which the managed graphics upload whole (:func:`stock_landing`). Only a
  file with no 4bpp form is refused for that.
- **The room is priced before the write**, every file at what it compiles
  to, at the fewest graphics banks that hold it all.

Qt-free; the dialog is :mod:`shiny_mushroom.ui.rom_import_dialog`, which shows
this plan beside the Map16 half's (:mod:`shiny_mushroom.rom_map16_import`).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from dataclasses import replace as _replaced
from pathlib import Path
from typing import TYPE_CHECKING

from shiny_mushroom import level_graphics
from shiny_mushroom.project_files import ProjectError, scanning_once
from smw_tools import graphics as codec
from smw_tools import graphics_memory, level_animations, lunar_magic_rom, packed
from smw_tools import lunar_magic_exanimation as exanimation
from smw_tools.level_graphics import COMPACT_SLOTS
from smw_tools.level_graphics import SLOTS as SLOTS_OF_ROW
from smw_tools.lunar_magic_exanimation import Engine
from smw_tools.lunar_magic_map16 import Map16
from smw_tools.lunar_magic_rom import FileUse, GraphicsFile, Layout, LunarMagicRomError

if TYPE_CHECKING:
    from shiny_mushroom.project import Project
    from shiny_mushroom.project_graphics import GraphicsImported, GraphicsPacking

#: The largest image read: an 8 MB cartridge and a copier header, with room
#: to spare. Anything larger is not a cartridge, and is not read into memory.
LARGEST_IMAGE = 0x1000000

#: What a file is, by the slots that name it: the editor's one vocabulary
#: (:data:`shiny_mushroom.level_graphics.KINDS`), which an imported file's
#: name carries too.
KINDS = level_graphics.KINDS

#: The four shapes of slot that load a file, by what a file there must be.
_SLOT, _AN2, _LG, _LT3 = "slot", "AN2", "LG", "LT3"

#: A slot of each kind a file may be brought in as, standing in for the
#: levels no slot of which names it (:func:`landing` reads a file by the
#: slots that name it).
_STAND_IN: dict[str, str] = {
    level_graphics.KIND_LAYER: "FG1",
    level_graphics.KIND_SPRITE: "SP1",
    level_graphics.KIND_ANIMATED: "AN2",
    level_graphics.KIND_LAYER3: "LG1",
    level_graphics.KIND_TILEMAP: "LT3",
}


def _category(slot: str) -> str:
    if slot.startswith(("FG", "BG", "SP")):
        return _SLOT
    if slot.startswith("LG"):
        return _LG
    return slot


class ImportRefused(ValueError):
    """A ROM the import cannot read, with the reason in words."""


@dataclass(frozen=True)
class HackRom:
    """What a hack's ROM holds, as the readers found it: its graphics, and
    its Map16 where that could be read -- one read of the file for both
    halves of Import from ROM."""

    #: The ROM's file name, for what the plan says.
    source: str
    layout: Layout
    #: Every file that decoded, by number.
    files: Mapping[int, GraphicsFile]
    #: The levels and slots that name each, by number.
    uses: Mapping[int, FileUse]
    #: The hack's Map16 (:mod:`shiny_mushroom.rom_map16_import`), or
    #: ``None`` with why it could not be read.
    map16: Map16 | None = None
    map16_refused: str = ""
    #: The hack's level ExAnimation engine
    #: (:mod:`smw_tools.lunar_magic_exanimation`), ``None`` where Lunar
    #: Magic never installed it or with why it could not be read.
    animations: Engine | None = None
    animations_refused: str = ""
    #: Its four alternate ExAnimation files, by the number they land as
    #: (:data:`smw_tools.level_animations.ALTERNATE_FILES`): raw blocks.
    alternates: Mapping[int, bytes] = field(default_factory=dict)


def read_hack(path: Path) -> HackRom:
    """The graphics of the Lunar Magic ROM at ``path``, or
    :class:`ImportRefused` saying why it cannot be read: not a file, too
    large to be a cartridge, not a Lunar Magic ROM, LZ3 graphics, or a table
    that reaches past the image. The bytes are untrusted, and a malformed
    image is refused rather than half-read."""
    try:
        size = path.stat().st_size
    except OSError as error:
        raise ImportRefused(f"{path.name} could not be read: {error}") from error
    if size > LARGEST_IMAGE:
        raise ImportRefused(f"{path.name} is {size:,} bytes, larger than a cartridge")
    try:
        image = path.read_bytes()
    except OSError as error:
        raise ImportRefused(f"{path.name} could not be read: {error}") from error
    return read_image(image, path.name)


def read_image(image: bytes, source: str = "the ROM") -> HackRom:
    """:func:`read_hack` over bytes in hand."""
    try:
        layout = lunar_magic_rom.detect(image)
        files = {
            one.number: one for one in lunar_magic_rom.graphics_files(image, layout)
        }
        rows = lunar_magic_rom.bypass_rows(image, layout)
        uses = lunar_magic_rom.use_index(rows, files)
    except LunarMagicRomError as error:
        raise ImportRefused(
            f"{source} is not a ROM this import reads: {error}"
        ) from error
    except (ValueError, IndexError, KeyError, OverflowError) as error:
        raise ImportRefused(
            f"{source} is not a ROM this import reads: its tables do not hold "
            f"together ({error})"
        ) from error
    from shiny_mushroom.rom_map16_import import read_map16

    found, refused = read_map16(image, layout)
    engine, unread, alternates = read_animations(image, layout)
    return HackRom(
        source, layout, files, uses, found, refused, engine, unread, alternates
    )


def read_animations(
    image: bytes, layout: Layout
) -> tuple[Engine | None, str, dict[int, bytes]]:
    """The hack's level ExAnimation engine, why it could not be read, and
    its alternate files by the number each lands as. The overworld's engine
    is not read: nothing here animates the overworld."""
    try:
        engine = exanimation.read(image, layout).level
    except (exanimation.ExAnimationError, ValueError, IndexError) as error:
        return None, str(error), {}
    if engine is None:
        return None, "", {}
    alternates = {}
    for number, pointer in zip(
        level_animations.ALTERNATE_FILES, engine.alternate_pointers, strict=True
    ):
        if pointer is None:
            continue
        try:
            alternates[number] = exanimation.alternate_file(image, layout, pointer)
        except (exanimation.ExAnimationError, ValueError, IndexError):
            continue
    return engine, "", alternates


# -- what each file becomes -------------------------------------------------------


@dataclass(frozen=True)
class Incoming:
    """One of the hack's files, as it would land."""

    number: int
    #: What its name says it is (:data:`KINDS`).
    kind: str
    code: int
    #: The bytes that land: the hack's, or their 3bpp collapse.
    raw: bytes
    #: What the hack holds, in bytes.
    source_size: int
    name: str
    #: What it compiles to.
    encoded: int
    #: Whether the project already adds a different file under the number.
    conflict: bool = False
    #: Anything the person should know about the choice, in a phrase.
    note: str = ""
    #: The hack's slots that name it, Lunar Magic's abbreviations in row
    #: order -- what a person who knows the tool reads beside the kind.
    slots: tuple[str, ...] = ()

    @property
    def collapsed(self) -> bool:
        return len(self.raw) != self.source_size

    @property
    def shape(self) -> packed.AddedShape:
        return packed.shape_for_code(self.code)


@dataclass(frozen=True)
class Skipped:
    """One of the hack's files that does not land, and why."""

    number: int
    size: int
    kind: str
    reason: str
    slots: tuple[str, ...] = ()


@dataclass(frozen=True)
class Unnamed:
    """One of the hack's files no level names whose length fits more than
    one format: the person says what it is, or it stays out. A file a hack
    loads some other way -- its overworld, a patch's own upload -- is one of
    these, so it is offered rather than refused."""

    number: int
    size: int
    #: The kinds it may be brought in as (:data:`KINDS`), each one whose
    #: slots would load it as it is.
    kinds: tuple[str, ...]


@dataclass(frozen=True)
class StockChange:
    """A stock file the hack changed: what it would land as -- ``None`` where
    it cannot -- and why not."""

    number: int
    raw: bytes | None
    encoded: int = 0
    reason: str = ""

    @property
    def wide(self) -> bool:
        """Whether it lands at 4bpp rather than the shape the game ships."""
        return self.raw is not None and len(self.raw) != codec.decompressed_size(
            self.number
        )


def _kind(use: FileUse | None) -> str:
    return level_graphics.kind_of_slots(use.slots if use is not None else ())


def unnamed_kinds(number: int, data: bytes) -> tuple[str, ...]:
    """The kinds an unnamed file ``number`` could be brought in as: each
    whose slots would load it as it is (:func:`landing` under a stand-in
    slot of the kind) -- empty for a file whose length settles its format,
    which lands as that format without being asked."""
    if _only_format(len(data)) is not None or not graphics_memory.formats_fitting(
        len(data)
    ):
        return ()
    return tuple(
        kind
        for kind, slot in _STAND_IN.items()
        if not isinstance(landing(number, data, _standing_in(number, slot)), str)
    )


def _standing_in(number: int, slot: str) -> FileUse:
    return FileUse(number, ((0, slot),))


def _slots_of(use: FileUse | None) -> tuple[str, ...]:
    """The slots ``use`` names, in the row's own order."""
    if use is None:
        return ()
    return tuple(slot for slot in SLOTS_OF_ROW if slot in use.slots)


def _only_format(size: int) -> int | None:
    """The one format a length fits, where it fits one."""
    fitting = graphics_memory.formats_fitting(size)
    return fitting[0] if len(fitting) == 1 else None


def _as_slot_file(
    data: bytes, use: FileUse | None = None
) -> tuple[int, bytes, str] | str:
    if len(data) != codec.SLOT_BYTES:
        return (
            f"a graphics slot loads ${codec.SLOT_BYTES:X} bytes and the file "
            f"is ${len(data):X}"
        )
    if use is not None and any(slot in use.slots for slot in COMPACT_SLOTS):
        return graphics_memory.FORMAT_4BPP, data, "named by BG2 or BG3; kept 4bpp"
    collapsed = lunar_magic_rom.collapse_3bpp(data)
    if collapsed is not None:
        return graphics_memory.FORMAT_3BPP, collapsed, ""
    return graphics_memory.FORMAT_4BPP, data, ""


def landing(
    number: int, data: bytes, use: FileUse | None
) -> tuple[int, bytes, str] | str:
    """What a hack's file ``number`` becomes: ``(format code, raw, note)``,
    or the reason it is skipped. See the module's rules."""
    if number == graphics_memory.SENTINEL:
        return f"${graphics_memory.SENTINEL:03X} is never a file here"
    if not graphics_memory.addable(number):
        return f"${number:03X} cannot be a file a project adds"
    size = len(data)
    categories = {_category(slot) for slot in use.slots} if use else set()
    if not categories:
        only = _only_format(size)
        if only is None:
            return "no level names it, and its length fits " + (
                "no format"
                if not graphics_memory.formats_fitting(size)
                else "more than one format"
            )
        return only, data, "no level names it; its length fits one format"
    if len(categories) > 1:
        if _SLOT in categories and size == codec.SLOT_BYTES:
            found = _as_slot_file(data, use)
            assert not isinstance(found, str)
            code, raw, _ = found
            others = ", ".join(sorted(categories - {_SLOT}))
            return code, raw, f"named by {others} too; kept as a slot's tiles"
        only = _only_format(size)
        if only is None:
            return "named by slots of more than one shape: " + ", ".join(
                sorted(categories)
            )
        return only, data, "named by slots of more than one shape"
    (category,) = categories
    if category == _SLOT:
        return _as_slot_file(data, use)
    if category == _AN2:
        animated = graphics_memory.largest_size(graphics_memory.FORMAT_ANIMATED_4BPP)
        if size == animated:
            collapsed = lunar_magic_rom.collapse_3bpp(data)
            if collapsed is not None:
                return graphics_memory.FORMAT_ANIMATED, collapsed, ""
        if graphics_memory.fits(graphics_memory.FORMAT_ANIMATED_4BPP, size):
            return graphics_memory.FORMAT_ANIMATED_4BPP, data, ""
        return (
            f"animated tiles are a multiple of $20 up to ${animated:X}, not ${size:X}"
        )
    if category == _LG:
        if graphics_memory.fits(graphics_memory.FORMAT_LAYER3_TILES, size):
            return graphics_memory.FORMAT_LAYER3_TILES, data, ""
        return f"a Layer 3 graphics slot holds up to $800 bytes, not ${size:X}"
    if graphics_memory.fits(graphics_memory.FORMAT_LAYER3_TILEMAP, size):
        return graphics_memory.FORMAT_LAYER3_TILEMAP, data, ""
    return f"a Layer 3 tilemap is $800, $1000 or $2000 bytes, not ${size:X}"


def _frames_landing(raw: bytes) -> int | str:
    """The format an alternate ExAnimation file lands as, or why it cannot."""
    code = graphics_memory.FORMAT_ANIMATION_FRAMES
    if graphics_memory.fits(code, len(raw)):
        return code
    return (
        f"animation frames are {graphics_memory.file_format(code).spelled} "
        f"bytes, not ${len(raw):X}"
    )


def file_name(number: int, kind: str) -> str:
    """What an imported file is called: its number and its kind,
    ``GFX1A3 sprite tiles.bin`` (:func:`shiny_mushroom.level_graphics.
    file_kind_word`)."""
    return f"{codec.name_for(number)} {level_graphics.file_kind_word(kind)}.bin"


#: The stock files the uploader moves into colours 9-15 -- whole, by
#: tileset, or four tiles of them (:func:`smw_tools.graphics.masked_tiles`)
#: -- and ``GFX31``, which stands in for ``GFX01`` after the special world.
#: Lunar Magic holds these as the uploader leaves them in VRAM, the mask
#: applied, so their fourth plane is set where the mask set it.
MASKED_STOCK = frozenset({0x01, 0x08, 0x17, 0x1E, 0x31})


def unmasked(data: bytes) -> bytes:
    """``data``'s 4bpp tiles with the uploader's mask taken off: a tile
    every pixel of which is colour 0 or has bit 3 set over a colour 1-7 --
    exactly what the mask makes of a 3bpp tile -- loses bit 3; any other
    tile is left as it is. The mask's exact inverse, since it never makes a
    colour 8."""
    tiles = codec.decode_tiles(codec.TileFormat.PLANAR_4BPP, data)
    out = []
    for tile in tiles:
        if any(pixel & 8 for pixel in tile) and all(
            pixel == 0 or (pixel & 8 and pixel & 7) for pixel in tile
        ):
            tile = bytes(pixel & 7 for pixel in tile)
        out.append(tile)
    return codec.encode_tiles(codec.TileFormat.PLANAR_4BPP, out)


def stock_landing(number: int, data: bytes, managed: bool = True) -> bytes | str:
    """What the hack's copy of stock file ``number`` lands as -- or the
    reason it cannot.

    The stock length where it holds the file that way. A 3bpp file Lunar
    Magic holds at 4bpp is collapsed back to 3bpp wherever its fourth plane
    is clear once the uploader's mask is taken off one Lunar Magic holds
    masked (:func:`unmasked`) -- the 3bpp file and the mask then load the
    picture the hack shows. One the hack draws with colours 8-15 lands as it
    is, at 4bpp, where the project has the managed graphics (``managed``) and
    the file has a 4bpp form (:func:`smw_tools.graphics_memory.
    stock_wide_format`): the cartridge copies a 4bpp stock file whole, so the
    mask Lunar Magic baked into it is the mask it shows, exactly as in the
    hack. Without the managed graphics such a file is refused, saying they
    are what it needs."""
    wanted = codec.decompressed_size(number)
    if len(data) == wanted:
        return data
    wide = codec.wide_size(number)
    if wide is not None and len(data) == wide:
        collapsed = lunar_magic_rom.collapse_3bpp(data)
        if collapsed is None and number in MASKED_STOCK:
            collapsed = lunar_magic_rom.collapse_3bpp(unmasked(data))
        if collapsed is not None:
            return collapsed
        name = codec.file_name(number)
        if graphics_memory.stock_wide_format(number) is None:
            return f"the hack draws it with the fourth plane, and {name} is 3bpp"
        if not managed:
            return (
                f"the hack draws it with the fourth plane, which {name} takes "
                f"only at 4bpp: turn on Growable graphics to bring it in"
            )
        return data
    return (
        f"the hack's is ${len(data):X} bytes and {codec.file_name(number)} is "
        f"${wanted:X}"
    )


def _tied(
    changes: dict[int, StockChange],
    hack: HackRom,
    baseline: Mapping[int, bytes],
    project: Project,
    encodings: Encodings,
) -> None:
    """Keep :data:`~smw_tools.graphics_memory.STOCK_PAIR` one depth: where
    one of the two lands at 4bpp and the other at 3bpp or not at all, the
    other lands as the hack holds it, at 4bpp too -- Lunar Magic holds both
    that way -- or, where the hack's cannot be read so, the 4bpp one is
    refused with the reason."""
    first, second = graphics_memory.STOCK_PAIR

    def wide(number: int) -> bool:
        change = changes.get(number)
        return (
            change is not None
            and change.raw is not None
            and len(change.raw) != codec.decompressed_size(number)
        )

    for one, other in ((first, second), (second, first)):
        if not wide(one) or wide(other):
            continue
        found = hack.files.get(other)
        if found is not None and len(found.data) == codec.wide_size(other):
            changes[other] = StockChange(
                other, found.data, encodings.size(project, other, found.data)
            )
        else:
            changes[one] = StockChange(
                one,
                None,
                reason=(
                    f"it lands at 4bpp only with {codec.file_name(other)}, which "
                    f"the hack does not hold at 4bpp"
                ),
            )


# -- the plan --------------------------------------------------------------------


@dataclass
class Encodings:
    """What each file compiles to, kept across plans of one hack so a
    choice changed in the dialog does not compress everything again."""

    held: dict[tuple[int, bytes], int] = field(default_factory=dict)
    #: The project's set as shipped, decompressed (:func:`_baseline`): read
    #: once for the dialog's life rather than all 52 again per choice.
    baseline: tuple[dict[int, bytes], str] | None = None

    def size(self, project: Project, number: int, raw: bytes) -> int:
        key = (number, raw)
        if key not in self.held:
            self.held[key] = project.graphics_encoded_size(number, raw)
        return self.held[key]


@dataclass(frozen=True)
class Plan:
    """What an import of :attr:`hack` would do to the project -- read, not
    written (:func:`apply` writes it)."""

    hack: HackRom
    #: Every file that would land, conflicts included.
    incoming: tuple[Incoming, ...]
    #: Numbers the project already holds exactly as they would land.
    identical: tuple[int, ...]
    skipped: tuple[Skipped, ...]
    #: Every stock file the hack changed from the project's set.
    stock: tuple[StockChange, ...]
    #: Whether a conflict replaces the project's file, and whether the
    #: stock files are taken.
    replace: bool
    with_stock: bool
    #: The project's graphics bank count, and the count the import needs --
    #: ``None`` where no count holds it.
    banks_now: int
    banks: int | None
    packing: GraphicsPacking
    #: Why the stock files cannot be weighed at all, where they cannot.
    stock_unread: str = ""
    #: The files no level names that the person may bring in as a kind of
    #: their choosing (:class:`Unnamed`), and the kind each was given --
    #: one left out of :attr:`chosen` stays out.
    unnamed: tuple[Unnamed, ...] = ()
    chosen: Mapping[int, str] = field(default_factory=dict)

    @property
    def conflicts(self) -> tuple[Incoming, ...]:
        return tuple(one for one in self.incoming if one.conflict)

    @property
    def landing(self) -> tuple[Incoming, ...]:
        """The added files the import writes."""
        return tuple(one for one in self.incoming if self.replace or not one.conflict)

    @property
    def stock_landing(self) -> tuple[StockChange, ...]:
        if not self.with_stock:
            return ()
        return tuple(one for one in self.stock if one.raw is not None)

    @property
    def fits(self) -> bool:
        return self.banks is not None

    @property
    def needed(self) -> int:
        """Every byte the packing would hold, all files counted."""
        return self.packing.total

    @property
    def room(self) -> int:
        return self.packing.room

    @property
    def landing_bytes(self) -> int:
        """What the files the import writes compile to."""
        return sum(one.encoded for one in self.landing) + sum(
            one.encoded for one in self.stock_landing
        )

    def by_kind(self) -> Counter[str]:
        return Counter(one.kind for one in self.landing)

    def by_shape(self) -> Counter[str]:
        return Counter(one.shape.label for one in self.landing)

    @property
    def nothing_to_do(self) -> bool:
        return not self.landing and not self.stock_landing


def _baseline(project: Project) -> tuple[dict[int, bytes], str]:
    """The project's set as shipped, decompressed, by number -- or why it
    cannot be read."""
    out = {}
    for number in codec.FILE_NUMBERS:
        resource = project.resource_for(project.graphics_key(number))
        try:
            out[number] = packed.read_raw(resource, project.base, project.assets_base)
        except (packed.PackedError, OSError) as error:
            return {}, str(error)
    return out, ""


def plan(
    project: Project,
    hack: HackRom,
    *,
    replace: bool = False,
    with_stock: bool = False,
    chosen: Mapping[int, str] | None = None,
    encodings: Encodings | None = None,
) -> Plan:
    """What importing ``hack``'s graphics into ``project`` would do, priced.

    ``replace`` settles every conflict at once: the hack's file over the
    project's, or the project's kept. ``with_stock`` takes the stock files
    the hack changed. ``chosen`` is the kind each :class:`Unnamed` file is
    brought in as; one it leaves out stays out. Nothing is written. One scan
    of the overlay for the whole plan
    (:func:`~shiny_mushroom.project_files.scanning_once`)."""
    with scanning_once():
        return _plan(
            project,
            hack,
            replace,
            with_stock,
            dict(chosen or {}),
            encodings or Encodings(),
        )


def _plan(
    project: Project,
    hack: HackRom,
    replace: bool,
    with_stock: bool,
    chosen: dict[int, str],
    encodings: Encodings,
) -> Plan:
    held_codes = project.added_graphics_formats()
    held_names = project.added_graphics_slots()
    folder = project.graphics_folder()
    in_folder = (
        {found.name.lower() for found in folder.iterdir()} if folder.is_dir() else set()
    )
    incoming: list[Incoming] = []
    identical: list[int] = []
    skipped: list[Skipped] = []
    unnamed: list[Unnamed] = []
    names: set[str] = set()
    for number, found in sorted(hack.files.items()):
        if number in codec.FILE_NUMBERS:
            continue
        use = hack.uses.get(number)
        kind = _kind(use)
        slots = _slots_of(use)
        brought = False
        if use is None or not use.slots:
            kinds = unnamed_kinds(number, found.data)
            if kinds:
                unnamed.append(Unnamed(number, found.size, kinds))
                if chosen.get(number) not in kinds:
                    continue
                kind = chosen[number]
                use = _standing_in(number, _STAND_IN[kind])
                brought = True
        decided = landing(number, found.data, use)
        if isinstance(decided, str):
            skipped.append(Skipped(number, found.size, kind, decided, slots))
            continue
        code, raw, note = decided
        if brought:
            note = f"no level names it; brought in as {kind.lower()}"
        conflict = False
        if number in held_codes:
            if held_codes[number] == code and project.graphics(number) == raw:
                identical.append(number)
                continue
            conflict = True
            name = held_names[number]
        else:
            name = _free_name(file_name(number, kind), in_folder | names)
        names.add(name.lower())
        incoming.append(
            Incoming(
                number=number,
                kind=kind,
                code=code,
                raw=raw,
                source_size=found.size,
                name=name,
                encoded=encodings.size(project, number, raw),
                conflict=conflict,
                note=note,
                slots=slots,
            )
        )
    for number, raw in sorted(hack.alternates.items()):
        decided = _frames_landing(raw)
        if isinstance(decided, str):
            skipped.append(
                Skipped(number, len(raw), level_graphics.KIND_FRAMES, decided, ())
            )
            continue
        if number in held_codes:
            if held_codes[number] == decided and project.graphics(number) == raw:
                identical.append(number)
                continue
            conflict, name = True, held_names[number]
        else:
            conflict = False
            name = _free_name(
                file_name(number, level_graphics.KIND_FRAMES), in_folder | names
            )
        names.add(name.lower())
        incoming.append(
            Incoming(
                number=number,
                kind=level_graphics.KIND_FRAMES,
                code=decided,
                raw=raw,
                source_size=len(raw),
                name=name,
                encoded=encodings.size(project, number, raw),
                conflict=conflict,
                note="an alternate file the hack's animations read",
            )
        )
    stock, unread = _stock_changes(project, hack, encodings)
    drafted = Plan(
        hack=hack,
        incoming=tuple(incoming),
        identical=tuple(identical),
        skipped=tuple(skipped),
        stock=stock,
        replace=replace,
        with_stock=with_stock,
        banks_now=project.graphics_banks,
        banks=None,
        packing=project.graphics_packing(),
        stock_unread=unread,
        unnamed=tuple(unnamed),
        # What was brought in as chosen: a kind the file could be, and a file
        # that then landed -- not one `landing` skipped or the project holds.
        chosen={
            n: k
            for n, k in chosen.items()
            if any(u.number == n and k in u.kinds for u in unnamed)
            and any(one.number == n for one in incoming)
        },
    )
    overriding = {one.number: one.encoded for one in drafted.landing}
    overriding |= {one.number: one.encoded for one in drafted.stock_landing}
    banks, packing = project.graphics_banks_for(overriding)
    return _replaced(drafted, banks=banks, packing=packing)


def _free_name(name: str, taken: Iterable[str]) -> str:
    """``name``, or ``name`` numbered where a file of the folder has it."""
    held = {one.lower() for one in taken}
    if name.lower() not in held:
        return name
    stem = name.removesuffix(".bin")
    count = 2
    while f"{stem} {count}.bin".lower() in held:
        count += 1
    return f"{stem} {count}.bin"


def _stock_changes(
    project: Project, hack: HackRom, encodings: Encodings
) -> tuple[tuple[StockChange, ...], str]:
    if encodings.baseline is None:
        encodings.baseline = _baseline(project)
    baseline, problem = encodings.baseline
    if problem:
        return (), f"the project's own graphics could not be read ({problem})"
    changed = lunar_magic_rom.changed_stock_files(hack.files.values(), baseline)
    managed = project.graphics_managed
    out: dict[int, StockChange] = {}
    for number in changed:
        found = hack.files.get(number)
        if found is None:
            out[number] = StockChange(number, None, reason="the hack has no such file")
            continue
        raw = stock_landing(number, found.data, managed)
        if isinstance(raw, str):
            out[number] = StockChange(number, None, reason=raw)
            continue
        if raw == baseline[number] or project.graphics(number) == raw:
            # The masked form of the shipped file, or what the project holds
            # already: nothing the hack changed is left to bring in.
            continue
        out[number] = StockChange(number, raw, encodings.size(project, number, raw))
    _tied(out, hack, baseline, project, encodings)
    return tuple(out[number] for number in sorted(out)), ""


def apply(project: Project, planned: Plan) -> GraphicsImported:
    """Write ``planned``: one :meth:`~shiny_mushroom.project.Project.
    import_graphics` call, which lands every file or none. A plan that
    does not fit is refused before anything is written."""
    if not planned.fits:
        raise ProjectError(
            f"the graphics banks cannot hold the import: {planned.needed:,} bytes "
            f"against {planned.room:,} at the most banks the cartridge can have"
        )
    if planned.nothing_to_do:
        raise ProjectError("the import has nothing to write")
    added = {one.number: (one.name, one.raw, one.code) for one in planned.landing}
    stock = {one.number: one.raw for one in planned.stock_landing if one.raw}
    encoded = {one.number: one.encoded for one in planned.landing}
    encoded |= {one.number: one.encoded for one in planned.stock_landing}
    return project.import_graphics(added, stock, encoded)


def summary(planned: Plan) -> list[str]:
    """The plan in lines a person reads before saying yes."""
    lines = []
    layout = planned.hack.layout
    lines.append(
        f"{planned.hack.source}: Lunar Magic {layout.version or '(no version)'}, "
        f"{layout.mapping.value}, {len(planned.hack.files)} graphics files."
    )
    landing = planned.landing
    shapes = planned.by_shape()
    kinds = planned.by_kind()
    if landing:
        lines.append(
            f"{len(landing)} ExGFX files land: "
            + ", ".join(
                f"{count} {level_graphics.file_kind_word(kind)}"
                for kind, count in sorted(kinds.items())
            )
            + ". By format: "
            + "; ".join(f"{shape} {count}" for shape, count in sorted(shapes.items()))
            + "."
        )
    else:
        lines.append("No ExGFX file lands.")
    if planned.identical:
        lines.append(
            f"{len(planned.identical)} the project already holds exactly; left alone."
        )
    if planned.conflicts:
        verb = "replaced by the hack's" if planned.replace else "kept as the project's"
        lines.append(f"{len(planned.conflicts)} the project holds differently, {verb}.")
    if planned.skipped:
        lines.append(f"{len(planned.skipped)} skipped; the list below says why.")
    if planned.unnamed:
        taken = sum(1 for one in planned.unnamed if one.number in planned.chosen)
        lines.append(
            f"{len(planned.unnamed)} no level names could be more than one kind "
            f"of file; {taken} brought in as the Unnamed list says."
        )
    if planned.stock_unread:
        lines.append(f"Stock files not weighed: {planned.stock_unread}.")
    elif planned.stock:
        able = [one for one in planned.stock if one.raw is not None]
        refused = len(planned.stock) - len(able)
        said = f"The hack changed {len(planned.stock)} stock files"
        said += f" ({refused} cannot replace the project's)." if refused else "."
        wide = sum(1 for one in able if one.wide)
        if wide:
            said += (
                f" {wide} of them the hack draws with colours 8-15, and they "
                f"land at 4bpp."
            )
        if planned.with_stock:
            said += f" {len(able)} replace the project's own, for every level."
        lines.append(said)
    if planned.fits:
        banks = planned.banks
        grown = (
            f", taking the graphics banks from {planned.banks_now} to {banks}"
            if banks != planned.banks_now
            else ""
        )
        lines.append(
            f"Room: {planned.landing_bytes:,} bytes compiled; the graphics then "
            f"hold {planned.needed:,} of {planned.room:,} bytes{grown}."
        )
    else:
        lines.append(
            f"Room: {planned.landing_bytes:,} bytes compiled, and the graphics "
            f"would need {planned.needed:,} -- more than the most graphics banks "
            f"the cartridge can have hold ({planned.room:,}). Import fewer: keep "
            f"the stock files out, or keep the project's on a conflict."
        )
    return lines
