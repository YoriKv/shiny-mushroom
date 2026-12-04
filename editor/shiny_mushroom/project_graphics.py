"""The graphics files a project's build inserts, and the banks that hold
them.

One of :class:`~shiny_mushroom.project.Project`'s subjects, in a module of
its own: the compressed resources in their editable raw form, the graphics
files that are the same thing under a friendlier name, and the managed
graphics banks a project adds files into. Its error, its packing record, its
``project.json`` key and its two generated fragments are here beside the
methods that use them, and :mod:`smw_tools.graphics_memory` is the partner
module the packing arithmetic lives in.

**A mixin rather than a view**, so every caller still asks the project --
``project.save_graphics(...)`` -- and nothing here is reached any other way.
What these methods read is the project's own folder, its overlay and its
metadata: they are a project's methods that happen to be written down
somewhere else, which is what makes the seam a module rather than an API.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from shiny_mushroom.project_files import (
    RAW_NAME,
    ProjectError,
    _capture,
    _now,
    _remembered,
    _restore,
    _scanned,
    _write_atomic,
    scanning_once,
)
from smw_tools import graphics, graphics_memory, packed
from smw_tools.graphics import TileFormat
from smw_tools.graphics_memory import (
    GraphicsMemoryError,
    GraphicsMemoryFull,
    Placement,
    player_files_share_a_bank,
)
from smw_tools.graphics_memory import Run as GraphicsRun
from smw_tools.packed import Packed
from smw_tools.rom_image import snes_to_pc
from smw_tools.rom_sizes import ROM_SIZES

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from shiny_mushroom.project import Project


#: A tile editor's palette beside a raw graphics file -- ``GFX00.pal`` next to
#: ``GFX00.bin`` -- as one saving into the project's own graphics folder
#: leaves it. Never a build input: see :func:`is_sidecar`.
SIDECAR_SUFFIX = ".pal"

#: Where ``project.json`` records each added graphics file: which slot it
#: packs into, what its raw file is called and which format code it is,
#: ``{"0x34": {"name": "cave-tiles.bin", "format": 1}}`` -- the two things
#: about an added file its bytes cannot say. An entry in the older form,
#: ``{"0x34": "cave-tiles.bin"}``, is the format its length implies
#: (:func:`smw_tools.packed.implied_shape`). See
#: :meth:`Project.added_graphics_slots`.
ADDED_GRAPHICS_KEY = "added_graphics"

#: What an added graphics file's raw form is called when nobody has named it:
#: the slot's own name, which is what a project written before there were
#: names holds throughout.
ADDED_GRAPHICS_SUFFIX = ".bin"


class GraphicsBanksFull(ProjectError):
    """The graphics files no longer fit the managed graphics banks.

    :class:`LevelBanksFull`'s counterpart for the compressed graphics
    (:func:`smw_tools.graphics_memory.pack`): the stock four banks and the
    graphics banks behind them are one packing, a file that reaches the end
    of one run moves whole into the next, and what will not fit is the file
    the packer found no run for and everything after it. Raised only once a
    bank more would not hold it either: one that would is added to the
    project instead (:meth:`Project.save_graphics`).
    """

    def __init__(self, packing: GraphicsPacking, beyond: str = "") -> None:
        self.packing = packing
        #: How many bytes have to come back out before everything fits.
        self.over = packing.over
        banks = f"{packing.banks} graphics bank{'s' if packing.banks != 1 else ''}"
        if beyond:
            # Another bank would hold it, and the cartridge cannot take one.
            super().__init__(
                f"the graphics banks are full at {banks}, and one more cannot "
                f"be reserved: {beyond[:1].lower()}{beyond[1:]}"
            )
            return
        if packing.unplaced is None:
            super().__init__(
                "the graphics banks cannot hold this: GFX32 and GFX33 would "
                "no longer end in one bank, which the boot-time load needs. "
                "Take bytes out of GFX32 or GFX33."
            )
            return
        size = packing.sizes[packing.unplaced]
        super().__init__(
            f"the graphics banks are full: GFX{packing.unplaced:02X} "
            f"({size:,} bytes) fits no run of the stock banks and {banks}, "
            f"and {self.over:,} bytes have nowhere to go. Take that much out "
            f"of the graphics files, or delete an added one."
        )


@dataclass(frozen=True)
class GraphicsPacking:
    """Where the managed graphics banks put every file a project's build
    inserts -- :func:`smw_tools.graphics_memory.pack` over the project's own
    sizes, for :attr:`banks` graphics banks (:meth:`Project.graphics_packing`).

    The whole of what a save has to know: :attr:`fits`, and how much has to
    come out when it does not.
    """

    banks: int
    #: The runs the packer filled, in order: the stock four banks, then each
    #: graphics bank.
    runs: tuple[GraphicsRun, ...]
    #: Compressed size by file number, stock and added, as the build will
    #: write each.
    sizes: Mapping[int, int]
    #: Where each file landed; empty when a file found no run.
    placed: Mapping[int, Placement]
    #: How many bytes found no run: the first file left out and everything
    #: after it. Zero is the build that assembles.
    over: int = 0
    #: The first file that found no run, or ``None`` when every one did.
    unplaced: int | None = None

    @classmethod
    def make(
        cls, banks: int, runs: tuple[GraphicsRun, ...], sizes: Mapping[int, int]
    ) -> GraphicsPacking:
        try:
            placed = graphics_memory.pack(sizes, runs)
        except GraphicsMemoryFull as full:
            return cls(banks, runs, sizes, {}, over=full.over, unplaced=full.number)
        return cls(banks, runs, sizes, placed)

    @property
    def split_player(self) -> bool:
        """Whether the packing parts GFX32 from GFX33 across a bank, which the
        assembler refuses: the boot-time load reads the pair as one."""
        return bool(self.placed) and not player_files_share_a_bank(self.placed)

    @property
    def fits(self) -> bool:
        return self.unplaced is None and not self.split_player

    @property
    def used(self) -> tuple[int, ...]:
        """How many bytes of each run the packing used, by run index: from
        the run's start to the end of the last file placed in it, so a run
        the packing moved past is counted to where it left."""
        out = []
        for index, run in enumerate(self.runs):
            inside = [one for one in self.placed.values() if one.run == index]
            if not inside:
                out.append(0)
                continue
            end = max(snes_to_pc(one.end) for one in inside)
            out.append(end - snes_to_pc(run.start))
        return tuple(out)

    @property
    def spare(self) -> tuple[int, ...]:
        """What each run has left past :attr:`used`."""
        return tuple(
            run.size - used for run, used in zip(self.runs, self.used, strict=True)
        )

    @property
    def total(self) -> int:
        """Every file's bytes, end to end."""
        return sum(self.sizes.values())

    @property
    def room(self) -> int:
        """Every run's bytes, end to end."""
        return sum(run.size for run in self.runs)

    def address_of(self, number: int) -> int | None:
        """Where file ``number`` landed, or ``None``."""
        found = self.placed.get(number)
        return None if found is None else found.address


@dataclass(frozen=True)
class GraphicsImported:
    """What :meth:`Project.import_graphics` did: every raw file written, and
    the project after it -- a new one where the import took graphics banks,
    as :class:`GraphicsSaved` hands one back."""

    #: The raw files written, added and stock.
    written: tuple[Path, ...]
    project: Project
    banks: int
    raised_from: int | None = None

    @property
    def grew(self) -> bool:
        return self.raised_from is not None

    @property
    def note(self) -> str:
        """What the import did beyond writing the files; empty when it took
        no bank."""
        if not self.grew:
            return ""
        return (
            f"The imported graphics did not fit the graphics banks, so the "
            f"project now has {self.banks} of them on a "
            f"{self.project.rom_size.label} cartridge."
        )


@dataclass(frozen=True)
class GraphicsSaved:
    """What saving a graphics file did.

    The project comes back because it may not be the one that went in: a
    save the graphics banks could not hold but one bank more could raises
    the project's bank count, and the cartridge with it where the new bank
    is past the old one's end -- and :class:`Project` is frozen, so the
    caller takes the one handed out or carries on building the old cartridge.
    """

    number: int
    #: The raw file written.
    path: Path
    #: The project after the save.
    project: Project
    #: The graphics bank count after the save.
    banks: int
    #: The count before it, where the save raised it; ``None`` otherwise.
    raised_from: int | None = None

    @property
    def grew(self) -> bool:
        return self.raised_from is not None

    @property
    def note(self) -> str:
        """What the save did beyond writing the file, for a status line;
        empty for the ordinary save."""
        if not self.grew:
            return ""
        return (
            f"GFX{self.number:02X} did not fit the graphics banks, so the "
            f"project now has {self.banks} of them on a "
            f"{self.project.rom_size.label} cartridge."
        )


_GENERATED_GRAPHICS = (
    "; Generated by Shiny Mushroom -- do not edit: this file is rewritten\n"
    "; whenever a graphics file is added or deleted, and hand edits do not\n"
    "; survive. The disassembly's stock copy says what the fragment is.\n"
)


def added_graphics_fragment(added: Iterable[int]) -> str:
    """The added files' fragment: one ``%SMW_AddedGraphics(GFXnn)`` per file
    number, ascending -- what the managed graphics banks pack after the
    game's own (:func:`smw_tools.graphics_memory.added_rows`)."""
    return _GENERATED_GRAPHICS + "".join(graphics_memory.added_rows(added))


def graphics_formats_fragment(added: Mapping[int, int]) -> str:
    """The formats fragment for format codes by number -- the added files'
    and the stock files held at 4bpp: one ``%SMW_GraphicsFormat(GFXnn,
    <code>)`` per file not at its default, ascending; a 3bpp slot file and a
    stock file in its shipped shape are left out, as the grammar reads it
    (:func:`smw_tools.graphics_memory.format_rows`)."""
    return _GENERATED_GRAPHICS + "".join(graphics_memory.format_rows(added))


#: Compiled size of a raw file, against ``(path, size, mtime_ns)``.
#:
#: Pricing a region means asking what each of its edited files compresses to,
#: and every save asks again -- so without this the graphics region re-encodes
#: up to 52 files per save. Keyed on the stat rather than the contents, which is
#: the trade :func:`shiny_mushroom.build.merge` already makes: hashing the file
#: to decide whether to compress it costs a good share of compressing it.
_compiled: dict[tuple[str, int, int], int] = {}


def _compiled_size(
    resource, held: Path, baseline: Path | None, stat: os.stat_result | None = None
) -> int:
    """How many bytes ``held`` will occupy in the ROM, remembered. ``None``
    for the baseline is a file nothing ships -- an added graphics file --
    which is encoded from scratch. ``stat`` is ``held``'s, where the caller
    has just taken it."""
    if stat is None:
        stat = held.stat()
    key = (str(held), stat.st_size, stat.st_mtime_ns)
    size = _compiled.get(key)
    if size is None:
        shipped = None if baseline is None else baseline.read_bytes()
        size = len(resource.encode(held.read_bytes(), shipped))
        if len(_compiled) > 512:  # a project has nothing like this many
            _compiled.clear()
        _compiled[key] = size
    return size


def _shape_of(size: int, code: int | None) -> packed.AddedShape | None:
    """The shape an added raw file of ``size`` bytes is under the format
    ``code`` its record gives it -- ``None`` where it cannot be that, or
    where the record gives a code no added file is. A record with no code
    (the older form) is the shape the length implies."""
    if code is None:
        return packed.implied_shape(size)
    try:
        shape = packed.shape_for_code(code)
    except packed.PackedError:
        return None
    return shape if shape.fits(size) else None


@dataclass(frozen=True)
class AddedFile:
    """One added graphics file, as the folder and the record read together
    have it."""

    #: What its raw file is called.
    name: str
    #: What it decompresses to.
    size: int
    shape: packed.AddedShape

    @property
    def code(self) -> int:
        return self.shape.code


def _remember_compiled(held: Path, size: int) -> None:
    """Note that the raw file just written at ``held`` compiles to ``size``
    bytes, as :func:`_compiled_size` would find it -- for a caller that has
    priced the bytes already and would otherwise pay for the encoding
    twice."""
    stat = held.stat()
    _compiled[(str(held), stat.st_size, stat.st_mtime_ns)] = size


def _added_shape(
    raw: bytes, fmt: TileFormat | None, code: int | None
) -> packed.AddedShape:
    """The shape a new added file of ``raw`` is: format ``code``'s, its
    length checked against it -- and with no code, the shape ``fmt`` and the
    length imply together (:func:`smw_tools.packed.implied_shape`). A
    :class:`ProjectError` for a length or layout the shape cannot have."""
    if code is not None:
        try:
            shape = packed.shape_for_code(code)
        except packed.PackedError as error:
            raise ProjectError(str(error)) from error
        if not shape.fits(len(raw)) or (fmt is not None and shape.format is not fmt):
            raise ProjectError(
                f"a graphics file of format {code} ({shape.name}) is "
                f"{shape.file_format.spelled} bytes; got {len(raw):#x} bytes"
                + (f" of {fmt.name}" if fmt is not None else "")
            )
        return shape
    shape = packed.implied_shape(len(raw))
    if shape is None or shape.format is not fmt:
        shapes = ", ".join(
            f"{one.size:#x} bytes ({one.name})"
            for one in packed.ADDED_SHAPES
            if packed.implied_shape(one.size) is one
        )
        raise ProjectError(
            f"a graphics file a project adds without a format code is {shapes}; "
            f"got {len(raw):#x} bytes" + (f" of {fmt.name}" if fmt is not None else "")
        )
    return shape


def _stock_name(stem: str) -> bool:
    """Whether a raw file's name is one of the set's own files' -- ``GFX00``
    through ``GFX33``. They share the folder with the files a project adds,
    and their names are the set's rather than anybody's to take."""
    return any(stem == f"GFX{number:02X}" for number in graphics.FILE_NUMBERS)


def _slot_spelled(stem: str) -> int | None:
    """The slot a raw file's name spells -- ``GFX34`` is ``$34`` -- or
    ``None`` for a name that spells none. The spelling is exact: a folded-case
    name on a folding filesystem is not a registry key, and a number no file
    may be added under is not a slot."""
    try:
        number = int(stem[3:], 16)
    except ValueError:
        return None
    if stem != f"GFX{number:02X}" or not graphics_memory.addable(number):
        return None
    return number


def _partner(number: int) -> int | None:
    """The stock file whose depth ``number``'s is tied to, if any
    (:data:`smw_tools.graphics_memory.STOCK_PAIR`)."""
    first, second = graphics_memory.STOCK_PAIR
    return {first: second, second: first}.get(number)


def added_graphics_name(number: int) -> str:
    """What an added file's raw form is called when nobody has named it:
    ``GFX34.bin``, the slot's own name."""
    return f"GFX{number:02X}{ADDED_GRAPHICS_SUFFIX}"


def check_graphics_name(name: str, taken: Iterable[str] = ()) -> str:
    """``name`` as a raw file's name, or a :class:`ProjectError` saying why it
    is not one.

    A file name and nothing else: no folder in it, no reaching upwards, and
    not one of ``taken`` -- the names the set's raw folder already holds,
    which is what makes a rename a rename rather than a save over somebody
    else's file. The suffix is the raw form's own and is added where it is
    missing, so somebody typing ``cave-tiles`` gets the file they meant.
    """
    said = name.strip()
    if said.lower().endswith(ADDED_GRAPHICS_SUFFIX):
        said = said[: -len(ADDED_GRAPHICS_SUFFIX)]
    if not said:
        raise ProjectError("a graphics file needs a name")
    if said != Path(said).name or said in {".", ".."}:
        raise ProjectError(f"{name.strip()} is a path, not a file name")
    if any(character in said for character in '\\/:*?"<>|'):
        raise ProjectError(
            f'{said} cannot be a file name: a name holds no \\ / : * ? " < > or |'
        )
    if _stock_name(said):
        raise ProjectError(
            f"{said} is one of the set's own files; a name the game already "
            f"uses is not one a project's file may take"
        )
    wanted = said + ADDED_GRAPHICS_SUFFIX
    if any(wanted.lower() == held.lower() for held in taken):
        raise ProjectError(f"{wanted} is already in the project's graphics folder")
    return wanted


def is_sidecar(relative: Path) -> bool:
    """Whether an overlay entry, by its :attr:`Project.changed` spelling, is a
    tile editor's palette beside a raw graphics file rather than a build
    input: anything under :data:`RAW_NAME` with :data:`SIDECAR_SUFFIX`."""
    return relative.parts[:1] == (RAW_NAME,) and relative.suffix == SIDECAR_SUFFIX


class GraphicsFiles:
    """A project's graphics files: the raw overlay, the managed banks, and
    the files it adds.

    Mixed into :class:`~shiny_mushroom.project.Project`, whose fields and
    overlay primitives every method here reads -- ``self`` is that project
    and nothing else is ever constructed.
    """

    # -- compressed resources, in their editable form ------------------------

    def raw_path(self, relative: Path) -> Path:
        """Where this project keeps the raw form of one compressed resource.

        ``relative`` is the key `smw_tools.packed` uses -- the destination path
        with a ``.bin`` suffix, under the name of the tree it belongs to. Under
        :data:`RAW_NAME` rather than beside the baseline, because it is not the
        same *kind* of thing: the baseline is compressed and is what the build
        reads, and this is the form nobody assembles directly.
        """
        self.resource_for(relative)  # rejects anything not packed
        return self.overlay / RAW_NAME / relative

    def raw(self, relative: Path) -> bytes:
        """A compressed resource in its editable form, ready to edit.

        The overlay's copy if this project has one, and the shipped file
        decompressed otherwise -- the same "overlay if there is one, base
        otherwise" rule :meth:`source` states for everything else, with a decode
        on the base side because the base is not stored in an editable form.
        """
        resource = self.resource_for(relative)
        held = self.overlay / RAW_NAME / relative
        if held.is_file():
            raw = held.read_bytes()
            resource.check(raw)
            return raw
        if resource.added:
            raise ProjectError(
                f"{relative} is an added graphics file the overlay no longer "
                f"holds; nothing ships in its place"
            )
        return packed.read_raw(resource, self.base, self.assets_base)

    @_remembered
    def _base_resources(self) -> dict[Path, Packed]:
        """Every compressed resource the **base** ships, by raw key.

        Split out of :meth:`packed_resources` because it is the expensive
        half and the still half: building it scans the backgrounds folder,
        and the base tree is extracted before any project can be opened and
        read-only afterwards, so nothing a project does can change it.
        """
        return packed.resources(self.base)

    @_scanned
    def packed_resources(self) -> dict[Path, Packed]:
        """Every compressed resource this project's build reads, by raw key:
        the registry's, and the graphics files this project adds
        (:func:`smw_tools.packed.resources`).

        Answered once per gather (:func:`_scanned`), since everything that
        resolves a raw key comes through here and the added half is a reading
        of the overlay. The base's own half is remembered for longer --
        :meth:`_base_resources`.
        """
        return self._base_resources() | {
            resource.raw_relative: resource for resource in self._added_packed()
        }

    def resource_for(self, relative: Path) -> Packed:
        """The resource a raw key belongs to, the added files included.

        The same lookup :func:`smw_tools.packed.resource_for` makes, through
        :meth:`packed_resources` so it is made over a registry already read:
        building one scans the backgrounds folder, and this is asked a key at
        a time -- twice per patch gather, and once per file a graphics window
        lists.
        """
        try:
            return self.packed_resources()[Path(relative)]
        except KeyError:
            raise packed.PackedError(
                f"{relative} is not a compressed resource"
            ) from None

    def _added_packed(self) -> list[Packed]:
        found = self._added_scan()
        return packed.added_graphics(
            self.graphics_set,
            {number: held.size for number, held in found.items()},
            names={number: held.name for number, held in found.items()},
        )

    def _priced(self, resource: Packed) -> tuple[int | None, int]:
        """What the disassembly ships for ``resource`` and what this
        project's build will write for it: ``(shipped, compiled)``.

        ``shipped`` is ``None`` where the assets hold no baseline -- a file
        the build does not read either, and every file a project adds -- and
        ``compiled`` is then the overlay's own encoding, or nothing at all.
        Otherwise the file is priced the way the build will write it: an
        edited one through the encoder, an untouched one at the size of the
        bytes it keeps, so this is the number asar is going to see.

        **One `stat` per file for both answers**, which is why this is the
        shape :meth:`region_usage` and :meth:`graphics_sizes` share: on a
        checkout under a mounted Windows drive a `stat` is most of what
        pricing costs, and asking a second question would be a second walk.

        **Only an edited file is encoded.** Compiled sizes are remembered
        against a raw file's size and modification time
        (:func:`_compiled_size`), so re-pricing re-encodes only what has
        moved -- the same trade, for the same reason, that
        :func:`shiny_mushroom.build.merge` makes when it fingerprints a tree.
        """
        baseline = resource.baseline_path(self.base, self.assets_base)
        shipped: int | None = None
        if not resource.added:  # an added file ships nothing: no `stat` to ask
            try:
                shipped = baseline.stat().st_size
            except OSError:
                shipped = None
        held = self.overlay / RAW_NAME / resource.raw_relative
        try:
            stat = held.stat()
        except OSError:
            return shipped, shipped or 0
        return shipped, _compiled_size(
            resource, held, baseline if shipped is not None else None, stat
        )

    def region_usage(self, region: str) -> tuple[int, int]:
        """How many bytes ``region``'s files would compile to, and how many they
        may occupy: ``(used, budget)``.

        Every file in the region is priced the way the build will write it
        (:meth:`_priced`), so this is the number asar is going to see.

        **What that leaves is one `stat` per file in the region**, and that is
        what a save costs: measured on WSL with the checkout on a mounted
        Windows drive, 430 ms for the 52-file graphics region, 195 ms for the
        17 backgrounds, 88 ms for the overworld pair -- almost none of it the
        encoder. The obvious next step is to remember the baseline sizes for the
        session, which would be sound because the assets are extracted before
        any project can be opened and are read-only afterwards. It is not done
        here because it is state with nothing to invalidate it against, and a
        save costing a third of a second is not yet worth that.
        """
        used = budget = 0
        for resource in packed.in_region(region, self.base):
            shipped, compiled = self._priced(resource)
            if shipped is None:
                # No baseline means the file is not in the build either, so it
                # is left out of both sides.
                continue
            budget += shipped
            used += compiled
        # The run may also grow into the fitted padding the ROM map places
        # behind it -- the four banks of graphics end in one -- which is
        # read off the map for this project's own target, not stat'ed.
        budget += packed.fitted_tail(region, self.base, self.target)
        return used, budget

    def save_raw(self, relative: Path, raw: bytes) -> Path:
        """Write a resource's raw form into the overlay, and say where.

        Nothing is *kept* compressed here -- the overlay holds the raw form and
        the build compresses it, so a file edited back to what it was
        contributes the cartridge's own bytes rather than this encoder's.

        **But the compressed size is checked before the write.** Every region is
        packed to the byte against whatever `RomMap/` places next, plus the
        fitted padding where the map closes the run with one
        (:meth:`region_usage`), so an edit that compresses larger
        than the room its group has does not fail here -- it fails several
        seconds later inside asar, with a message about an address rather than
        about the thing that was edited. Refusing it now, with the number of
        bytes, is the difference between a bad edit and a broken project.

        The edit is priced against its *region*, not against itself: files in
        one region are concatenated, so one growing is paid for by another
        shrinking and a file may grow freely while the group still fits.

        One resource of :meth:`_save_raws`, plus the metadata stamp -- which
        is this call's rather than that one's, because a lone save is a save
        and a save of several parts stamps once.
        """
        (destination,) = self._save_raws([(relative, raw)])
        self.mark_modified()
        return destination

    def _save_raws(self, pairs: list[tuple[Path, bytes]]) -> list[Path]:
        """Write compressed resources as one decision -- every one, or none.

        :meth:`_save_resources` by raw key, **for everything but the managed
        graphics**. A graphics save may need a bank the project does not
        have, and taking one raises the cartridge size
        (:meth:`set_graphics_banks`) -- which is a new :class:`Project` this
        way in has no way of handing back, a save by key answering with
        paths. Taking it anyway would leave the caller holding a project
        whose ``rom_size_id`` disagrees with ``project.json`` until it is
        reopened, so a managed graphics file is refused here instead;
        :meth:`save_graphics` is the way one is written, and it hands the
        grown project back.
        """
        resources = [
            (self.resource_for(relative), relative, raw) for relative, raw in pairs
        ]
        managed = self.graphics_region if self.graphics_managed else None
        for resource, relative, _raw in resources:
            if managed is not None and resource.region == managed:
                raise ProjectError(
                    f"{relative} is one of the managed graphics, which are "
                    f"saved through save_graphics: a bank the save needs is "
                    f"the caller's to take"
                )
        written, needed = self._save_resources(resources)
        # Excluded above, so the only way a bank could be wanted is gone.
        assert needed is None
        return written

    def _save_resources(
        self, resources: list[tuple[Packed, Path, bytes]]
    ) -> tuple[list[Path], int | None]:
        """Write compressed resources as one decision -- every one, or none
        -- and say how many graphics banks the save needs where that is more
        than the project has.

        A per-file rollback is not enough when two of them share a region: the
        first could land and the second then overflow, leaving half an edit
        saved. So every file is recorded before the first write, every touched
        region is priced once after the last, and any overflow restores **all**
        of it before the :class:`~smw_tools.packed.RegionFull` leaves -- a
        refused save is not a save, whatever it spanned.

        The graphics region is priced two ways. On a stock cartridge it is the
        run's budget (:meth:`region_usage`); where the graphics are managed
        it is the packer (:meth:`graphics_packing`), and a packing the
        project's banks cannot hold but one bank more can is not refused:
        the count comes back for the caller to take, the way a feature switch
        raises the cartridge size rather than telling someone to
        (:meth:`_graphics_banks_needed`).

        The one write path, :meth:`save_raw`'s single file included. Metadata
        is the caller's, so a save of several parts stamps once.
        """
        for resource, _relative, raw in resources:
            resource.check(raw)

        written = [self.overlay / RAW_NAME / relative for _r, relative, _b in resources]
        held = _capture(written)
        for (_resource, _relative, raw), destination in zip(
            resources, written, strict=True
        ):
            destination.parent.mkdir(parents=True, exist_ok=True)
            _write_atomic(destination, raw)

        managed = self.graphics_region if self.graphics_managed else None
        needed: int | None = None
        try:
            if any(resource.wide_size for resource, _r, _b in resources):
                self._check_stock_depths()
            for region in sorted({resource.region for resource, _r, _b in resources}):
                if region == managed:
                    needed = self._graphics_banks_needed()
                    continue
                used, budget = self.region_usage(region)
                if used > budget:
                    raise packed.RegionFull(region, used, budget)
        except (packed.RegionFull, ProjectError):
            # Put back exactly what was there, all of it: a refused save is
            # not a save.
            _restore(held)
            raise
        return written, needed

    def revert_raw(self, relative: Path) -> Path | None:
        """Take a resource back out of the overlay. Deleting the file is the
        revert, exactly as it is for a level."""
        held = self.overlay / RAW_NAME / relative
        if not held.is_file():
            return None
        held.unlink()
        self.mark_modified()
        return held

    @_scanned
    def raw_edits(self) -> list[Path]:
        """Every compressed resource this project has changed, by its key.

        A directory walk rather than a comparison, for the reason
        :attr:`changed` gives: the overlay *is* the diff. Anything under
        :data:`RAW_NAME` the registry does not recognise is skipped rather than
        raising -- a stray file is not a reason a project cannot be built.

        The walk is a `stat` per file under the raw overlay, and one patch
        gather asks for it more than once, so it is answered once per gather
        (:func:`_scanned`) -- and never longer, since the folder is one a tile
        editor writes into behind this process's back.
        """
        root = self.overlay / RAW_NAME
        if not root.is_dir():
            return []
        known = self.packed_resources()
        # A walk by directory entry rather than a `rglob` and an `is_file`
        # per path: the entry already says what it is, so a folder of three
        # hundred imported files costs the directory reads and not three
        # hundred more `stat`s -- 4 ms apiece on a mounted Windows drive.
        found: list[Path] = []
        for folder, _dirs, names in os.walk(root):
            here = Path(folder).relative_to(root)
            found.extend(
                relative for name in names if (relative := here / name) in known
            )
        return sorted(found)

    # -- graphics, which are the same thing with a friendlier name -----------

    @property
    def graphics_set(self) -> str:
        """The asset set this project's build reads its graphics from."""
        return graphics.set_for(self.target_id)

    @property
    def graphics_region(self) -> str:
        """The compressed-resource region its 52 files make up
        (:func:`smw_tools.packed.graphics_region`), which is what
        :meth:`region_usage` prices and what a :class:`RegionFull` names."""
        return packed.graphics_region(self.graphics_set)

    def graphics_key(self, number: int, version: str | None = None) -> Path:
        """The :meth:`raw` key for graphics file ``number``, stock or added.

        ``version`` defaults to the project's own target, whose asset set is
        what its build actually reads.

        An added file is keyed by the name the project keeps it under rather
        than by its slot (:meth:`added_graphics_slots`): the stream still
        reaches the build as ``GFXnn.lz2``, and this is where the raw form is
        filed.
        """
        directory = graphics.set_for(version or self.target_id)
        # The record is this project's target's, so another version's set is
        # asked for by the slot's own name -- a stock file's key, and the only
        # thing an added number could mean over a set the project does not read.
        name = (
            self.added_graphics_slots().get(number)
            if number not in graphics.FILE_NUMBERS and directory == self.graphics_set
            else None
        )
        try:
            return packed.graphics_raw_key(directory, number, name)
        except GraphicsMemoryError as error:
            raise ProjectError(str(error)) from error

    def graphics(self, number: int, version: str | None = None) -> bytes:
        return self.raw(self.graphics_key(number, version))

    def save_graphics(
        self, number: int, raw: bytes, version: str | None = None
    ) -> GraphicsSaved:
        """Write a graphics file's raw form, stock or added, priced the way
        the next build will place it -- and hand back the project, which is
        a new one where the save took a graphics bank
        (:class:`GraphicsSaved`)."""
        return self.save_graphics_files({number: raw}, version)

    def save_graphics_files(
        self, raws: Mapping[int, bytes], version: str | None = None
    ) -> GraphicsSaved:
        """:meth:`save_graphics` for several files as one decision -- every
        one or none, priced once -- which is how a stock file and the file
        its depth is tied to (:data:`smw_tools.graphics_memory.STOCK_PAIR`)
        change depth together. The result names the first of them. A stock
        file's format is its raw length, so a save that changes one rewrites
        the formats fragment (:meth:`sync_graphics_fragments`)."""
        plans = []
        for number, raw in sorted(raws.items()):
            key = self.graphics_key(number, version)
            if (
                number not in graphics.FILE_NUMBERS
                and number not in self.added_graphics()
            ):
                raise ProjectError(
                    f"GFX{number:02X} is not a file this project adds; add it first"
                )
            plans.append((self.resource_for(key), key, raw))
        before = _capture([self._fragment_path(graphics_memory.FORMATS_FRAGMENT)])
        written, needed = self._save_resources(plans)
        if any(number in graphics.FILE_NUMBERS for number in raws):
            try:
                self.sync_graphics_fragments()
            except ProjectError:
                _restore(before)
                raise
        return self._graphics_saved(min(raws), written[0], needed)

    def revert_graphics(self, number: int, version: str | None = None) -> Path | None:
        """Put a stock file back to the shipped stream: the overlay's raw
        form comes out. An added file has no shipped stream to come back to
        and is refused: taking it out is :meth:`delete_graphics`. A file of
        :data:`~smw_tools.graphics_memory.STOCK_PAIR` goes back to 3bpp with
        its partner, so the partner is brought back to 3bpp too where it is
        4bpp -- refused, with nothing changed, where it uses colours 8-15."""
        if number in self.added_graphics():
            raise ProjectError(
                f"GFX{number:02X} was added by this project; there is nothing "
                f"to revert it to -- delete it instead"
            )
        partner = _partner(number)
        narrowed: bytes | None = None
        if partner is not None and partner in self.stock_graphics_formats():
            try:
                narrowed = graphics.narrow(partner, self.graphics(partner, version))
            except graphics.GraphicsError as error:
                raise ProjectError(
                    f"{graphics.name_for(number)} goes back to 3bpp with "
                    f"{graphics.name_for(partner)}, which cannot: {error}"
                ) from error
        key = self.graphics_key(number, version)
        before = _capture([self.overlay / RAW_NAME / key])
        reverted = self.revert_raw(key)
        if narrowed is not None and partner is not None:
            other = self.graphics_key(partner, version)
            try:
                self._save_resources([(self.resource_for(other), other, narrowed)])
            except (packed.PackedError, ProjectError):
                _restore(before)
                raise
        self.sync_graphics_fragments()
        return reverted

    def set_graphics_depth(self, number: int, wide: bool) -> GraphicsSaved:
        """Convert graphics file ``number`` to 4bpp (``wide``) or back to
        3bpp, keeping its pixels, and say what happened.

        One of the game's own files goes through :func:`smw_tools.graphics.
        widen` and :func:`~smw_tools.graphics.narrow` -- the uploader's mask
        baked in on the way up and taken off on the way down -- and takes its
        :data:`~smw_tools.graphics_memory.STOCK_PAIR` partner with it; it
        needs the managed graphics to go up. A slot file the project added
        changes between the 3bpp and 4bpp slot shapes, its record following.
        Going down is refused where colours 8-15 are drawn, with the tile
        that uses them; going up where the file has no 4bpp form."""
        if number not in graphics.FILE_NUMBERS:
            return self._set_added_depth(number, wide)
        if wide and not self.graphics_managed:
            raise ProjectError(
                f"{graphics.name_for(number)} at 4bpp is uploaded by the managed "
                f"graphics banks; turn on Growable graphics under Project > "
                f"Features first"
            )
        if graphics_memory.stock_wide_format(number) is None:
            raise ProjectError(
                f"{graphics.name_for(number)} has only the shape the game ships it in"
            )
        numbers = [number] + ([p] if (p := _partner(number)) is not None else [])
        held = self.stock_graphics_formats()
        raws = {}
        for one in numbers:
            if (one in held) == wide:
                continue
            raw = self.graphics(one)
            try:
                convert = graphics.widen if wide else graphics.narrow
                raws[one] = convert(one, raw)
            except graphics.GraphicsError as error:
                raise ProjectError(str(error)) from error
        if not raws:
            raise ProjectError(
                f"{graphics.name_for(number)} is already {'4bpp' if wide else '3bpp'}"
            )
        return self.save_graphics_files(raws)

    def _set_added_depth(self, number: int, wide: bool) -> GraphicsSaved:
        shapes = self.added_graphics_shapes()
        if number not in shapes:
            raise ProjectError(f"GFX{number:02X} is not a file this project adds")
        shape = shapes[number]
        want = graphics_memory.FORMAT_4BPP if wide else graphics_memory.FORMAT_3BPP
        if shape.code not in graphics_memory.SLOT_FORMATS:
            raise ProjectError(
                f"GFX{number:02X} is {shape.name}; only a slot's 128 tiles change "
                f"between 3bpp and 4bpp"
            )
        if shape.code == want:
            raise ProjectError(
                f"GFX{number:02X} is already {'4bpp' if wide else '3bpp'}"
            )
        tiles = graphics.decode_tiles(shape.format, self.graphics(number))
        target = packed.shape_for_code(want).format
        if not wide:
            for index, tile in enumerate(tiles):
                if any(pixel & 8 for pixel in tile):
                    raise ProjectError(
                        f"GFX{number:02X} uses colours 8-15 in tile {index:#04x}, "
                        f"which 3bpp cannot hold"
                    )
        raw = graphics.encode_tiles(target, tiles)
        entries = self._added_entries()
        name = entries[number][0]
        (resource,) = packed.added_graphics(
            self.graphics_set, {number: len(raw)}, names={number: name}
        )
        before = _capture(
            [
                self._record_file(),
                self.graphics_folder() / name,
                self._fragment_path(graphics_memory.FORMATS_FRAGMENT),
            ]
        )
        self._write_added_graphics_record({**entries, number: (name, want)})
        try:
            (path,), needed = self._save_resources(
                [(resource, resource.raw_relative, raw)]
            )
            self.sync_graphics_fragments()
        except (packed.PackedError, ProjectError):
            _restore(before)
            raise
        return self._graphics_saved(number, path, needed)

    def _fragment_path(self, relative: Path) -> Path:
        """Where the overlay keeps a fragment the editor regenerates."""
        return self.overlaid(self.base / relative)

    @_scanned
    def stock_graphics_formats(self) -> dict[int, int]:
        """The format code of every one of the game's own files the project
        holds in another shape than the game ships, by number: ``1`` for a
        slot file at 4bpp, ``4`` for ``GFX33`` at 4bpp.

        **Read off the raw file's length**, which is the only record: a
        stock file's role fixes what it is, so its two lengths are two
        formats and nothing else -- ``$C00`` and ``$1000`` for a slot file
        (:func:`smw_tools.graphics_memory.stock_format_for_size`) -- where an
        added file's ``$1000`` could be three, and needs ``project.json`` to
        say which. So converting a file is saving it at the other length,
        reverting it is deleting it, and a tile editor saving a 4bpp file
        over it converts it; nothing is written twice to disagree."""
        out: dict[int, int] = {}
        edits = set(self.raw_edits())
        for number in graphics.FILE_NUMBERS:
            key = self.graphics_key(number)
            if key not in edits:
                continue
            try:
                size = (self.overlay / RAW_NAME / key).stat().st_size
            except OSError:
                continue
            code = graphics_memory.stock_format_for_size(number, size)
            if code is not None and code != graphics_memory.stock_default_format(
                number
            ):
                out[number] = code
        return out

    def graphics_format(self, number: int) -> int | None:
        """The files table's format code for graphics file ``number`` as this
        project builds it -- a stock file's by its raw length, an added
        file's by the record -- or ``None`` for a number with no file."""
        if number in graphics.FILE_NUMBERS:
            return self.stock_graphics_formats().get(
                number, graphics_memory.stock_default_format(number)
            )
        return self.added_graphics_formats().get(number)

    def _check_stock_depths(self) -> None:
        """Refuse the overlay as it stands where a stock file is at a depth
        the next build cannot load: 4bpp without the managed graphics, or one
        of :data:`~smw_tools.graphics_memory.STOCK_PAIR` without the other."""
        wide = self.stock_graphics_formats()
        if wide and not self.graphics_managed:
            names = ", ".join(graphics.name_for(n) for n in sorted(wide))
            raise ProjectError(
                f"{names} at 4bpp {'is' if len(wide) == 1 else 'are'} uploaded by "
                f"the managed graphics banks; turn on Growable graphics under "
                f"Project > Features, or keep the file 3bpp"
            )
        try:
            graphics_memory.check_stock_formats(wide)
        except GraphicsMemoryError as error:
            raise ProjectError(str(error)) from error

    # -- the managed graphics banks, and the files a project adds --------------

    @property
    def graphics_managed(self) -> bool:
        """Whether this project's **next build** packs its graphics files --
        the ``managed-graphics-memory`` feature, switched on here or built
        into the base -- for the reason :attr:`level_memory_managed` gives:
        a save is priced against the build that will assemble it, and the
        fragments are written for that build."""
        return graphics_memory.is_managed(self.next_base)

    @property
    def graphics_banks(self) -> int:
        """How many graphics banks this project's build reserves, a
        ``project.json`` setting like the cartridge size: one unless a save
        needed more (:meth:`save_graphics`), and never lowered by anything
        but :meth:`set_graphics_banks`. Read with the feature off too, since
        the count is the project's and the switch is what reads it. Never
        fewer than the features need: the per-level graphics take the second
        bank's head (:func:`smw_tools.graphics_memory.minimum_bank_count`)."""
        held = self.metadata.get("graphics_banks")
        least = graphics_memory.minimum_bank_count(self.next_base)
        if isinstance(held, bool) or not isinstance(held, int) or held < 1:
            return least
        return max(held, least)

    def set_graphics_banks(self, banks: int) -> Project:
        """Record a graphics bank count, raise the cartridge to the size the
        last bank exists in, and hand back the project that builds it.

        The size is :meth:`~shiny_mushroom.project.Project.cartridge_needed`'s,
        which counts the music and custom tiles banks above the graphics as
        well: a count that would put any of them past the highest bank it
        may reach is refused before anything is written. Lowering the count
        is refused while the packing needs it (:class:`GraphicsBanksFull`);
        the cartridge is never shrunk back, for the reason a feature switch
        does not. With the feature off the count is checked as though it
        were on and recorded, and nothing else: the switch is what reads
        it, and its migration is what sizes the cartridge for it.
        """
        if banks < 1:
            raise ProjectError("the managed graphics need at least one bank")
        features = self.feature_state
        if graphics_memory.FEATURE not in features:
            features = (*features, graphics_memory.FEATURE)
        wanted = self.cartridge_needed(features=features, graphics_banks=banks)
        if self.graphics_managed and banks < self.graphics_banks:
            packing = self.graphics_packing(banks)
            if not packing.fits:
                raise GraphicsBanksFull(packing)
        self._write_metadata({"graphics_banks": banks, "modified": _now()})
        if (
            self.graphics_managed
            and ROM_SIZES[self.rom_size_id].size < ROM_SIZES[wanted].size
        ):
            return self.set_rom_size(wanted)
        return self

    def added_graphics_slots(self) -> dict[int, str]:
        """Which slot each of this project's added graphics files packs into,
        and what its raw file is called: ``{0x34: "cave-tiles.bin"}``, in slot
        order.

        **The raw file is still the add**, and deleting it is still the
        delete: this is a directory read of the set's raw folder, every
        ``.bin`` in it whose length its format may have. What is *recorded*
        is the two things a file's bytes cannot say -- which slot it packs
        into, and which format it is (:data:`ADDED_GRAPHICS_KEY` in
        ``project.json``) -- and the slot is the editor's alone: the
        cartridge only ever sees ``GFXnn``, since the asm builds both the
        stream's ``incbin`` path and the pointer table's label out of the
        slot, and the format reaches it through the formats fragment derived
        from the record.

        A file the record does not name keeps the slot its own name spells
        and the format its length implies (:func:`smw_tools.packed.
        implied_shape`), which is what a file nobody has renamed is called
        and what a project written before there were names holds throughout.
        A file whose name spells nothing and that nothing names is a stray
        the build does not read, and a Source Files row says so -- as is one
        whose slot the record has already given away, and one whose length
        is not one its recorded format may have.
        """
        return {number: held.name for number, held in self._added_scan().items()}

    @_scanned
    def _added_scan(self) -> dict[int, AddedFile]:
        """One reading of the set's raw folder against the record: the name,
        the length and the shape of every added file, by slot. The one scan
        every ``added_graphics_*`` view is over, so a caller that wants two
        pays for one, and answered once per gather (:func:`_scanned`) so one
        patch set pays for one."""
        folder = self.graphics_folder()
        if not folder.is_dir():
            return {}
        # A stock file's raw form may be an added file's length, so what
        # keeps the set's own copies out of this is their names.
        # One directory read, each entry's size off the entry itself -- which
        # on Windows the read already carries, so no file is opened or
        # `stat`ed one at a time.
        sized: dict[str, int] = {}
        with os.scandir(folder) as entries:
            for entry in sorted(entries, key=lambda one: one.name):
                stem, suffix = os.path.splitext(entry.name)
                # Spelled as `glob` matches it: case-blind where the
                # filesystem is.
                if (suffix.lower() if os.name == "nt" else suffix) != ".bin":
                    continue
                if _stock_name(stem):
                    continue
                try:
                    if entry.is_file():
                        sized[entry.name] = entry.stat().st_size
                except OSError:
                    continue
        record = self.added_graphics_record()
        found: dict[int, AddedFile] = {}
        for number, (name, code) in record.items():
            if name not in sized or number in found:
                continue
            shape = _shape_of(sized[name], code)
            if shape is not None:
                found[number] = AddedFile(name, sized[name], shape)
        recorded = {name for name, _code in record.values()}
        for name, size in sized.items():
            number = _slot_spelled(Path(name).stem)
            if number is None or number in found or name in recorded:
                continue
            shape = packed.implied_shape(size)
            if shape is not None:
                found[number] = AddedFile(name, size, shape)
        return dict(sorted(found.items()))

    @_remembered
    def added_graphics_record(self) -> dict[int, tuple[str, int | None]]:
        """The recorded name and format code of each added graphics file, by
        slot, straight from ``project.json`` and believed no further: a name
        it holds whose file is gone says nothing, and
        :meth:`added_graphics_slots` is the reading every caller wants. An
        entry in the older form, a name alone, has no code. Every write that
        moves a file rewrites this from that reading, so a stale entry lives
        until the next one."""
        held = self.metadata.get(ADDED_GRAPHICS_KEY)
        if not isinstance(held, dict):
            return {}
        found: dict[int, tuple[str, int | None]] = {}
        for key, entry in held.items():
            try:
                number = int(str(key), 16)
            except ValueError:
                continue
            if not graphics_memory.addable(number):
                continue
            code: int | None = None
            name = entry
            if isinstance(entry, dict):
                name = entry.get("name")
                held_code = entry.get("format")
                if isinstance(held_code, int) and not isinstance(held_code, bool):
                    code = held_code
                else:
                    continue
            if isinstance(name, str) and name:
                found[number] = (name, code)
        return dict(sorted(found.items()))

    def _write_added_graphics_record(
        self, entries: Mapping[int, tuple[str, int]]
    ) -> None:
        """Record each added file's slot, name and format code. Written from
        a whole reading rather than edited entry by entry, so a record that
        had drifted from the folder is right again after any write that
        moves a file."""
        self._write_metadata(
            {
                ADDED_GRAPHICS_KEY: {
                    f"0x{number:02X}": {"name": name, "format": code}
                    for number, (name, code) in sorted(entries.items())
                },
                "modified": _now(),
            }
        )

    def _added_entries(self) -> dict[int, tuple[str, int]]:
        """The record as the folder reads it now: what
        :meth:`_write_added_graphics_record` writes back."""
        return {
            number: (held.name, held.code)
            for number, held in self._added_scan().items()
        }

    def _record_file(self) -> Path:
        from shiny_mushroom.project import PROJECT_FILE

        return self.root / PROJECT_FILE

    def graphics_folder(self) -> Path:
        """The folder the overlay keeps this project's own raw copies of the
        set's graphics files in -- stock, added and a tile editor's sidecars
        alike, since the set is one folder."""
        return (
            self.overlay
            / RAW_NAME
            / packed.graphics_raw_key(
                self.graphics_set, graphics_memory.FIRST_ADDED
            ).parent
        )

    def added_graphics(self) -> dict[int, TileFormat | None]:
        """The graphics files this project adds, layout by slot, in slot
        order, ``GFX34``-``GFXFFE`` -- ``None`` for a Layer 3 tilemap, which
        is not tiles.

        The layout is the recorded shape's (:meth:`added_graphics_shapes`).
        Several shapes share one layout, so a caller that needs to know which
        file it has asks that instead."""
        return {
            number: held.shape.format for number, held in self._added_scan().items()
        }

    def added_graphics_shapes(self) -> dict[int, packed.AddedShape]:
        """The shape of each added file, by slot: its format code, its
        layout and the lengths it may have."""
        return {number: held.shape for number, held in self._added_scan().items()}

    def added_graphics_formats(self) -> dict[int, int]:
        """The format code of each added file, by slot -- what the formats
        fragment declares and the files table's row carries."""
        return {number: held.code for number, held in self._added_scan().items()}

    def added_graphics_sizes(self) -> dict[int, int]:
        """What each added file decompresses to, by slot."""
        return {number: held.size for number, held in self._added_scan().items()}

    def add_graphics(
        self,
        number: int | None,
        raw: bytes,
        fmt: TileFormat | None = None,
        *,
        code: int | None = None,
    ) -> GraphicsSaved:
        """Bring a new graphics file into the project, and say what happened.

        ``number`` is the file's, ``GFX34``-``GFXFFE``, or ``None`` for the
        lowest free one; ``raw`` is its decompressed form. ``code`` is its
        format (:data:`smw_tools.graphics_memory.FORMATS`), and the length
        has to be one that format may have; without one, the file is the
        shape of ``fmt`` its length implies -- ``$C00`` and ``$1000`` a
        slot's 3bpp and 4bpp, ``$2400`` the animated tiles' 3bpp. The file
        alone changes nothing in a build: its stream enters the ROM through
        the managed graphics banks' added-files fragment
        (:meth:`sync_graphics_fragments`), packed after the game's own, and
        its format through the formats fragment. So the add needs the
        ``managed-graphics-memory`` feature, and is refused up front on a
        project without it -- a stock build has no row to name the file and
        no run to put it in.

        Priced before it lands, as every graphics save is: a file the banks
        cannot hold is :class:`GraphicsBanksFull` and nothing is written --
        the record put back with the file; one that needs a bank more takes
        it (:class:`GraphicsSaved`).
        """
        if not self.graphics_managed:
            raise ProjectError(
                "a new graphics file is packed into the managed graphics banks; "
                "turn on Growable graphics under Project > Features first"
            )
        added = self.added_graphics()
        if number is None:
            free = (
                one
                for one in range(
                    graphics_memory.FIRST_ADDED, graphics_memory.LAST_ADDED + 1
                )
                if one not in added and graphics_memory.addable(one)
            )
            number = next(free, None)
            if number is None:
                raise ProjectError(
                    f"every file number GFX{graphics_memory.FIRST_ADDED:02X}-"
                    f"GFX{graphics_memory.LAST_ADDED:02X} is taken"
                )
        else:
            try:
                graphics_memory.check_added_number(number)
            except GraphicsMemoryError as error:
                raise ProjectError(str(error)) from error
            if number in added:
                raise ProjectError(
                    f"GFX{number:02X} is already a file this project adds; "
                    f"save over it, or delete it first"
                )
        shape = _added_shape(raw, fmt, code)
        name = added_graphics_name(number)
        if any(
            held.lower() == name.lower()
            for held in self.added_graphics_slots().values()
        ):
            raise ProjectError(
                f"{name} is already a graphics file this project holds; rename "
                f"it, or add the new file under another number"
            )
        (resource,) = packed.added_graphics(
            self.graphics_set, {number: len(raw)}, names={number: name}
        )
        key = resource.raw_relative
        # The record names the file before it lands, so the packing the save
        # prices finds it under its own format rather than the one its length
        # might imply -- and goes back with it if the save is refused.
        before = _capture([self._record_file()])
        self._write_added_graphics_record(
            {**self._added_entries(), number: (name, shape.code)}
        )
        try:
            (path,), needed = self._save_resources([(resource, key, raw)])
        except (packed.PackedError, ProjectError):
            _restore(before)
            raise
        self.sync_graphics_fragments()
        return self._graphics_saved(number, path, needed)

    def import_graphics(
        self,
        added: Mapping[int, tuple[str, bytes, int]],
        stock: Mapping[int, bytes] | None = None,
        encoded: Mapping[int, int] | None = None,
    ) -> GraphicsImported:
        """Bring many graphics files in at once, as one decision: every one
        lands, or none does.

        ``added`` is ``number -> (file name, raw, format code)`` for files
        this project adds -- a number it already adds is written over, its
        record following, under the name given -- and ``stock`` is
        ``number -> raw`` for the set's own files, each written as the raw
        edit a pixel save makes. ``encoded`` is what each compiles to where
        the caller has already priced it (:meth:`graphics_encoded_size`), so
        nothing is compressed twice.

        Every file is checked before the first write -- its number, its
        name (:func:`check_graphics_name`, against every other file in the
        folder), its length against its format -- and every path the import
        touches is captured, ``project.json`` and the two fragments with
        them. The packing is priced once, after the last write, at the
        fewest graphics banks that hold it (:meth:`graphics_banks_for`):
        one the project's count cannot hold takes as many more as it needs,
        the cartridge growing with them; one no count can hold is
        :class:`GraphicsBanksFull`, and everything goes back as it was.

        One scan of the overlay for the whole of it (:func:`scanning_once`):
        a reading per file would be a folder walk per file.
        """
        with scanning_once():
            return self._import_graphics(added, dict(stock or {}), encoded)

    def _import_graphics(
        self,
        added: Mapping[int, tuple[str, bytes, int]],
        stock: dict[int, bytes],
        encoded: Mapping[int, int] | None,
    ) -> GraphicsImported:
        if not self.graphics_managed:
            raise ProjectError(
                "imported graphics files are packed into the managed graphics "
                "banks; turn on Growable graphics under Project > Features first"
            )
        folder = self.graphics_folder()
        current = self._added_scan()
        mine = {current[n].name for n in added if n in current}
        others = {found.name for found in folder.glob("*")} - mine
        plans: list[tuple[Path, bytes]] = []
        entries = self._added_entries()
        replaced: list[Path] = []
        taken: set[str] = set()
        for number, (name, raw, code) in sorted(added.items()):
            try:
                graphics_memory.check_added_number(number)
            except GraphicsMemoryError as error:
                raise ProjectError(str(error)) from error
            shape = _added_shape(raw, None, code)
            wanted = check_graphics_name(name, others | taken)
            taken.add(wanted)
            if number in current and current[number].name != wanted:
                replaced.append(folder / current[number].name)
            entries[number] = (wanted, shape.code)
            plans.append((folder / wanted, raw))
        for number, raw in sorted(stock.items()):
            if number not in graphics.FILE_NUMBERS:
                raise ProjectError(f"GFX{number:02X} is not one of the set's files")
            key = self.graphics_key(number)
            self.resource_for(key).check(raw)
            plans.append((self.overlay / RAW_NAME / key, raw))
        fragments = [
            self.overlaid(self.base / relative)
            for relative in (
                graphics_memory.ADDED_FRAGMENT,
                graphics_memory.FORMATS_FRAGMENT,
            )
        ]
        sidecars = [path.with_suffix(SIDECAR_SUFFIX) for path in replaced]
        held = _capture(
            [
                self._record_file(),
                *fragments,
                *replaced,
                *sidecars,
                *(path for path, _raw in plans),
            ]
        )
        sizes = dict(encoded or {})
        try:
            for path in replaced:
                path.unlink()
            for path in sidecars:
                path.unlink(missing_ok=True)
            self._write_added_graphics_record(entries)
            for path, raw in plans:
                path.parent.mkdir(parents=True, exist_ok=True)
                _write_atomic(path, raw)
            for number in added:
                if number in sizes:
                    _remember_compiled(folder / entries[number][0], sizes[number])
            for number in stock:
                if number in sizes:
                    _remember_compiled(
                        self.overlay / RAW_NAME / self.graphics_key(number),
                        sizes[number],
                    )
            if stock:
                self._check_stock_depths()
            self.sync_graphics_fragments()
            banks, packing = self.graphics_banks_for()
            if banks is None:
                raise GraphicsBanksFull(packing, self._growth_refused(packing))
            before = self.graphics_banks
            project = self if banks == before else self.set_graphics_banks(banks)
        except BaseException:
            # Anything at all: a refused import is not an import, and the
            # files it replaced are the person's own.
            _restore(held)
            raise
        if banks == before:
            self.mark_modified()
            return GraphicsImported(tuple(p for p, _r in plans), project, banks)
        return GraphicsImported(
            tuple(p for p, _r in plans), project, banks, raised_from=before
        )

    def graphics_encoded_size(self, number: int, raw: bytes) -> int:
        """What ``raw`` would compile to as file ``number`` of this project's
        set: re-encoded against the shipped stream for one of the set's own
        files, keeping its bytes where they still fit, and from scratch for
        any other number -- the number the packing would be priced at."""
        if number in graphics.FILE_NUMBERS:
            resource = self.resource_for(self.graphics_key(number))
            baseline = resource.baseline_path(self.base, self.assets_base)
            try:
                shipped: bytes | None = baseline.read_bytes()
            except OSError:
                shipped = None
            return len(resource.encode(raw, shipped))
        (resource,) = packed.added_graphics(self.graphics_set, {number: len(raw)})
        return len(resource.encode(raw, None))

    def rename_graphics(self, number: int, name: str) -> Path:
        """Give the added graphics file in slot ``number`` the file name
        ``name``, and say where it now is.

        Its bytes do not move and neither does its slot, so nothing the
        cartridge reads changes: the stream still reaches the build as
        ``GFXnn.lz2``, the fragments still name the slot, and the packing is
        the packing it was. What changes is what the project keeps the file
        under -- the file itself, a tile editor's sidecar beside it, and the
        record that says which slot the name packs into
        (:meth:`added_graphics_slots`).

        The name is checked as a file name (:func:`check_graphics_name`): a
        name and not a path, and not one the set's raw folder already holds.
        """
        if not self.graphics_managed:
            raise ProjectError(
                "an added graphics file is packed into the managed graphics "
                "banks; turn on Growable graphics under Project > Features first"
            )
        entries = self._added_entries()
        if number not in entries:
            raise ProjectError(f"GFX{number:02X} is not a file this project adds")
        folder = self.graphics_folder()
        held = folder / entries[number][0]
        wanted = folder / check_graphics_name(
            name, [found.name for found in folder.glob("*") if found != held]
        )
        if wanted == held:
            return held
        _write_atomic(wanted, held.read_bytes())
        held.unlink()
        sidecar = held.with_suffix(SIDECAR_SUFFIX)
        if sidecar.is_file():
            _write_atomic(wanted.with_suffix(SIDECAR_SUFFIX), sidecar.read_bytes())
            sidecar.unlink()
        self._write_added_graphics_record(
            {**entries, number: (wanted.name, entries[number][1])}
        )
        return wanted

    def reposition_graphics(self, number: int, to: int) -> GraphicsSaved:
        """Pack the added graphics file in slot ``number`` into slot ``to``
        instead, and say what happened.

        Neither its bytes nor its name change, and neither does its format;
        what changes is the slot the record gives it, which is the slot the
        fragments name and the label the pointer table's row carries. A file
        nobody has named is called after the slot it sits in
        (:func:`added_graphics_name`), so that one is renamed with the move
        -- an unnamed file goes on looking unnamed rather than spelling a
        slot it left.

        Priced like the add it re-does, and refused the same way: the packing
        is in slot order, so a file that moves moves every file after it, and
        a packing the banks cannot hold puts the record back before
        :class:`GraphicsBanksFull` leaves. One that needs a bank more takes
        it, exactly as a save does.

        **Nothing else is rewritten.** A level's graphics row names a file by
        slot (:mod:`shiny_mushroom.level_graphics`), and a level that named
        the old one now names a file the cartridge has not got: which levels
        those are is :meth:`level_graphics`' to answer and the caller's to
        say, since a reposition that quietly rewrote level containers would be
        editing levels nobody asked it to open.
        """
        if not self.graphics_managed:
            raise ProjectError(
                "an added graphics file is packed into the managed graphics "
                "banks; turn on Growable graphics under Project > Features first"
            )
        entries = self._added_entries()
        if number not in entries:
            raise ProjectError(f"GFX{number:02X} is not a file this project adds")
        if to == number:
            raise ProjectError(f"GFX{number:02X} is already in that slot")
        try:
            graphics_memory.check_added_number(to)
        except GraphicsMemoryError as error:
            raise ProjectError(str(error)) from error
        if to in entries:
            raise ProjectError(
                f"GFX{to:02X} is already a file this project adds; delete it first"
            )
        folder = self.graphics_folder()
        name, code = entries[number]
        held = folder / name
        # A file nobody named is named after its slot, and follows it.
        wanted = (
            folder / added_graphics_name(to)
            if held.name == added_graphics_name(number)
            else held
        )
        sidecar = held.with_suffix(SIDECAR_SUFFIX)
        moved = wanted.with_suffix(SIDECAR_SUFFIX)
        # Captured before the first write, as every save that can be refused
        # is: what goes back is the paths exactly as they were, the record
        # among them.
        before = _capture([held, wanted, sidecar, moved, self._record_file()])
        if wanted != held:
            _write_atomic(wanted, held.read_bytes())
            held.unlink()
            if before[sidecar] is not None:
                _write_atomic(moved, before[sidecar])
                sidecar.unlink()
        moved_entries = {n: entry for n, entry in entries.items() if n != number}
        moved_entries[to] = (wanted.name, code)
        self._write_added_graphics_record(moved_entries)
        self.sync_graphics_fragments()
        try:
            needed = self._graphics_banks_needed()
        except GraphicsBanksFull:
            _restore(before)
            self.sync_graphics_fragments()
            raise
        return self._graphics_saved(to, wanted, needed)

    def delete_graphics(self, number: int) -> Path:
        """Take an added graphics file out of the project -- the raw file and
        a tile editor's sidecar beside it -- and say which file moved. The
        fragments follow (:meth:`sync_graphics_fragments`)."""
        if not self.graphics_managed:
            raise ProjectError(
                "an added graphics file is packed into the managed graphics "
                "banks; turn on Growable graphics under Project > Features first"
            )
        entries = self._added_entries()
        if number not in entries:
            raise ProjectError(f"GFX{number:02X} is not a file this project adds")
        held = self.graphics_folder() / entries[number][0]
        held.unlink()
        held.with_suffix(SIDECAR_SUFFIX).unlink(missing_ok=True)
        self._write_added_graphics_record(
            {n: entry for n, entry in entries.items() if n != number}
        )
        self.sync_graphics_fragments()
        return held

    def sync_graphics_fragments(self) -> list[Path]:
        """Bring the added-graphics fragments in step with the project, and
        say which files moved.

        The two fragments the managed graphics banks read
        (``Config/ManagedGraphicsMemory.asm``): the added files, one line
        each, and the format of each that is not a 3bpp slot's. Both are
        derived from the record read against the folder
        (:meth:`added_graphics_formats`), so every flow that adds or deletes
        a file calls this, and a fragment that would say what the
        disassembly's stock copy says -- no files, no declared formats -- has
        no overlay copy.

        No metadata stamp of its own: the callers are already saves.
        """
        codes = self.added_graphics_formats()
        stock = self.stock_graphics_formats()
        wanted: dict[Path, str | None] = {
            graphics_memory.ADDED_FRAGMENT: None,
            graphics_memory.FORMATS_FRAGMENT: None,
        }
        if codes:
            wanted[graphics_memory.ADDED_FRAGMENT] = added_graphics_fragment(codes)
        declared = {**codes, **stock}
        if any(code != graphics_memory.FORMAT_3BPP for code in declared.values()):
            try:
                wanted[graphics_memory.FORMATS_FRAGMENT] = graphics_formats_fragment(
                    declared
                )
            except GraphicsMemoryError as error:
                raise ProjectError(str(error)) from error
        return self._sync_fragments(wanted)

    def graphics_sizes(
        self, overriding: Mapping[int, int] | None = None
    ) -> dict[int, int]:
        """What the build will write for every graphics file, by number:
        the shipped stream's size for an unedited stock file, the
        re-encoding's for an edited one, the encoding's for an added one --
        and ``overriding``'s where a save is pricing what it is about to
        write. A stock file the assets do not hold counts nothing, as
        :meth:`region_usage` leaves it out."""
        sizes = dict(self._priced_graphics())
        if overriding:
            sizes.update(overriding)
        return sizes

    @_scanned
    def _priced_graphics(self) -> dict[int, int]:
        """:meth:`graphics_sizes` before any override: a `stat` or two per
        file, so answered once per gather -- a listing that prices the files
        and then the runs they pack into asks twice."""
        sizes: dict[int, int] = {}
        known = self.packed_resources()
        for number in graphics.FILE_NUMBERS:
            sizes[number] = self._priced(known[self.graphics_key(number)])[1]
        for resource in self._added_packed():
            number = int(resource.relative.stem[3:], 16)
            sizes[number] = self._priced(resource)[1]
        return sizes

    def graphics_packing(
        self, banks: int | None = None, overriding: Mapping[int, int] | None = None
    ) -> GraphicsPacking:
        """Where the managed graphics banks put every file this project's
        build inserts, with ``banks`` graphics banks -- the project's count
        unless a save is asking about one more -- over :meth:`graphics_sizes`
        with ``overriding`` applied."""
        if banks is None:
            banks = self.graphics_banks
        try:
            runs = graphics_memory.runs_for(self.next_base, banks)
        except GraphicsMemoryError as error:
            raise ProjectError(str(error)) from error
        return GraphicsPacking.make(banks, runs, self.graphics_sizes(overriding))

    def graphics_banks_for(
        self, overriding: Mapping[int, int] | None = None
    ) -> tuple[int | None, GraphicsPacking]:
        """The fewest graphics banks, from the project's own count up, that
        hold every file this project's build inserts -- :meth:`graphics_sizes`
        with ``overriding`` applied -- and the packing at that count; ``None``
        and the packing at the last count tried where none does, because the
        banks would run past where they may or GFX32 and GFX33 would part.
        What an import that may need several banks at once is priced by."""
        with scanning_once():
            sizes = self.graphics_sizes(overriding)
        banks = self.graphics_banks
        packing: GraphicsPacking | None = None
        while True:
            try:
                runs = graphics_memory.runs_for(self.next_base, banks)
                self.cartridge_needed(graphics_banks=banks)
            except (GraphicsMemoryError, ProjectError):
                break
            packing = GraphicsPacking.make(banks, runs, sizes)
            if packing.fits:
                return banks, packing
            if packing.split_player:
                break
            banks += 1
        if packing is None:
            packing = self.graphics_packing(overriding=overriding)
        return None, packing

    def _growth_refused(self, packing: GraphicsPacking) -> str:
        """Why one graphics bank more than ``packing`` has cannot be
        reserved, where that is the cartridge's doing rather than the
        packing's -- a run of banks above would pass where it may reach --
        or ``""``."""
        try:
            self.cartridge_needed(graphics_banks=packing.banks + 1)
        except ProjectError as error:
            return str(error)
        return ""

    def _graphics_banks_needed(self) -> int | None:
        """How many graphics banks the overlay as it stands needs, where
        that is more than the project has: ``None`` when the packing fits,
        one more when that holds it, :class:`GraphicsBanksFull` otherwise.

        One more and never further: a save writes one file, and no file is
        larger than a bank, so a packing one bank more cannot hold is not
        this save's to fix.
        """
        banks = self.graphics_banks
        packing = self.graphics_packing(banks)
        if packing.fits:
            return None
        if packing.split_player:
            raise GraphicsBanksFull(packing)
        try:
            more = self.graphics_packing(banks + 1)
        except ProjectError:
            raise GraphicsBanksFull(packing) from None
        if not more.fits:
            raise GraphicsBanksFull(packing)
        return banks + 1

    def _graphics_saved(
        self, number: int, path: Path, needed: int | None
    ) -> GraphicsSaved:
        """The result of a graphics save, the bank taken where the save
        needed one -- which stamps the metadata itself."""
        before = self.graphics_banks
        if needed is not None and needed != before:
            grown = self.set_graphics_banks(needed)
            return GraphicsSaved(number, path, grown, needed, raised_from=before)
        self.mark_modified()
        return GraphicsSaved(number, path, self, before)
