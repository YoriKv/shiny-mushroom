"""Assembling a project: the disassembly with its overlay laid over the top.

:mod:`shiny_mushroom.project` stores an edit as a file in a sparse ``overlay/``.
This is what turns that into a ROM, and the whole of it is one awkward fact:

**asar resolves ``incbin`` and ``incsrc`` from the working directory, not from
the include search path.** The build already reaches the extracted graphics and
music through ``--include``, because nothing in the source tree refers to them by
a path that exists -- but a level *does*. ``levels/105.mwl`` is found beside the
bank that includes it, and a copy of it on the include path is never looked at,
because the one in the tree was found first.

So an overlay cannot shadow the disassembly in place. The tree has to be
**merged** -- the checkout's files, then the project's over them -- and asar run
against that. Files are hard-linked where the filesystem allows it and copied
where it does not; the tree is kept between builds and reconciled rather than
rebuilt, and what has to be copied is copied several files at a time, because
mirroring is bound by per-file latency rather than by bandwidth.

The merged tree lives inside the project, not in the checkout. ``smw/src`` is the
reference the repository's byte-exactness gate is run over, and an editor that
wrote so much as a build intermediate into it would be the thing that broke the
gate.

**The measure of this module is that it changes nothing it is not asked to.** A
project with an empty overlay assembles to the pinned hashes for the release --
the same ones ``uv run smw check`` verifies -- because it runs the same passes,
over the same assembler, against the same files. There is one build path, not
the project's and the repository's.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from shiny_mushroom import patches as asm_patches
from shiny_mushroom.asm_import import uses_freespace
from shiny_mushroom.build_output import BuildError, _symbols, rom_path, symbol_file
from shiny_mushroom.header import HEADER_SIZE
from shiny_mushroom.hexnum import hexnum
from shiny_mushroom.layer2_table import Layer2TableError
from shiny_mushroom.level_graphics import modes_from_containers, unloadable
from shiny_mushroom.level_pointers import ADDED_BACKGROUND_PREFIX, LevelPointersError
from shiny_mushroom.level_streams import Cartridge, Reader, safe_region
from shiny_mushroom.mwl import LAYER1, LAYER2, SPRITES, Container, MwlError
from shiny_mushroom.project import (
    ASSETS_NAME,
    BUILD_STATE,
    OUTPUT_DIR,
    RAW_NAME,
    Project,
    ProjectError,
    cache_root,
    forget_readings,
)
from shiny_mushroom.project_files import _write_atomic
from shiny_mushroom.project_levels import LevelBanksFull
from smw_tools import (
    asm_regions,
    features,
    graphics_memory,
    levels,
    music_patch,
    rom_tables,
)
from smw_tools import music as music_tools
from smw_tools.asm_room import Run, run_for
from smw_tools.bases import DEFAULT_BASE, VANILLA, RomBase
from smw_tools.bases import base as rom_base
from smw_tools.build import build_rom, stock_build
from smw_tools.level_graphics import FRAGMENT as LEVEL_GRAPHICS_FRAGMENT
from smw_tools.level_graphics import derived_fragment, rows_from_containers
from smw_tools.levels import undecorated
from smw_tools.paths import GLOBAL_DIR, asar_binary
from smw_tools.rom_image import read_rom
from smw_tools.rom_sizes import ROM_SIZES, STOCK
from smw_tools.symbols import SymbolTable, load_symbols, stale_sources

#: Where a project's merged tree goes, inside the project folder. The output
#: directory and the state file below it are the *project's* names -- its folder,
#: and it reads the record itself to know what its cartridge is (see
#: :attr:`~shiny_mushroom.project.Project.build_state`) -- and are re-exported
#: here because this is the module that writes them.
TREE_DIR = "build-tree"

#: How many files the merge walks and copies at once.
#:
#: Mirroring is bound by per-file latency and not by bandwidth -- ten megabytes
#: across the WSL boundary is a thousand round trips of a couple of milliseconds
#: each, and the disk is idle for nearly all of it. Four in flight is where the
#: measured curve has flattened (fourteen seconds to a little over one); the
#: threads are asleep in ``read`` and ``write``, so the GIL is not what bounds
#: this.
WORKERS = 4


@dataclass(frozen=True)
class Merged:
    """The tree an assembly runs over, and what went into it."""

    #: The merged tree, holding the game folder, its ``Global`` sibling and the
    #: assets.
    tree: Path

    #: The merged assets root inside it, which is what asar's include path is
    #: pointed at.
    assets: Path

    #: A digest of every file the build would read. Two merges that produce the
    #: same one would produce the same ROM, which is what lets the build be
    #: skipped -- see :func:`build`.
    fingerprint: str

    #: What the merged tree assembles that the cartridge will not do as
    #: written: each level graphics slot naming a file the project has not
    #: got, or one the slot cannot take
    #: (:func:`shiny_mushroom.level_graphics.unloadable`).
    problems: tuple[str, ...] = ()

    #: The patches compiled into the tree, as the build records them.
    patches: asm_patches.Applied = ()


@dataclass(frozen=True)
class Build:
    """What an assembly produced."""

    rom: Path
    warnings: tuple[str, ...] = ()

    #: The merge's :attr:`Merged.problems`: the build went through, and the
    #: cartridge loads those slots as the tileset's.
    problems: tuple[str, ...] = ()

    #: Whether asar was actually run. ``False`` means the ROM that was already
    #: there is the one this would have produced -- see :func:`build`.
    rebuilt: bool = True

    #: The project the build assembled: the one it was handed, or that
    #: project at the larger cartridge its growable banks needed -- the one a
    #: caller holds from here on, since :class:`Project` is frozen.
    project: Project | None = None


def build(
    project: Project,
    on_progress: Callable[[str], None] | None = None,
    force: bool = False,
) -> Build:
    """Assemble ``project`` into a ROM, and say where it landed.

    The tree is merged first, then asar is run over it exactly as
    ``uv run smw build`` runs it over the checkout -- same passes, same
    defines, same assembler. A project with an empty overlay therefore assembles
    to the same bytes the checkout does, which is the property worth having: the
    editor's build path is the project's build path, not a second one that might
    disagree with it.

    **Skipped when nothing has changed.** The merge already has to fingerprint
    both trees to know what to copy, so asking whether asar has anything to do is
    free once it has run -- and the answer is usually no. That is what makes
    opening a project a fraction of a second rather than a few: the ROM from
    last time is the ROM this would produce. ``force`` runs it anyway, for a
    build whose inputs are unchanged but whose output is suspect.

    **The cartridge grows here, for every build.** The growable banks follow
    what the project holds -- a level saved past the level bank needs a level
    streams' bank -- so the project is grown to the cartridge they need
    (:meth:`~shiny_mushroom.project.Project.grown_for`) before anything is
    assembled, and :attr:`Build.project` is the project that was built.

    **One retry, for the level streams' banks.** Their count is priced
    behind the project's code at the length the last build measured, so code
    that has grown since can push a stream past the banks asked for, which
    the assembler refuses under :data:`smw_tools.levels.STREAM_BANKS_SHORT`.
    That one refusal is retried once with one bank more, the cartridge grown
    for it; the build that goes through records the count it used and the
    symbol file that prices the next one right.
    """
    # Absolute, both of them. asar is run with the merged tree as its working
    # directory, so a relative output path would be created relative to *that* --
    # and the include arguments that reach the extracted assets are worked out as
    # a path from the same directory, which only comes out right when it is a
    # real one.
    _patches_fit(project)
    _features_resolve(project)
    _layer2_entries_defined(project)
    project = _grown(project)
    # The held-pages fragment is the container's to say: derived again here,
    # before the cartridge is sized from it, in case the container was
    # written by something other than the editor -- Lunar Magic opens it too.
    try:
        project.sync_custom_tiles_fragment()
    except (ProjectError, OSError, ValueError) as error:
        raise BuildError(f"the custom tiles cannot be read: {error}") from error
    # So are the added files' fragment and their paged backgrounds: what an
    # added file's Layer 2 inserts follows the file and the features. And
    # the packing is priced here, so streams the level banks cannot hold
    # are refused by name rather than by asar's position.
    if project.level_memory_managed:
        packing = project.level_packing()
        if not packing.fits:
            raise BuildError(str(LevelBanksFull(packing)))
    if project.added_level_files():
        try:
            project.sync_level_fragments()
        except (ProjectError, OSError, ValueError) as error:
            raise BuildError(
                f"the added level files cannot be read: {error}"
            ) from error
    _reservations_fit(project)
    merged = merge(project, on_progress=on_progress)
    tree = merged.tree.resolve()
    rom = rom_path(project)
    # The symbol file is a build product like the ROM: a project built before
    # symbols were emitted has a current fingerprint and no symbols, and the
    # fix is the same as for a missing ROM -- assemble again.
    if (
        not force
        and _current(project, merged.fingerprint)
        and rom.is_file()
        and symbol_file(project).is_file()
    ):
        if on_progress:
            on_progress("The ROM is already up to date.")
        return Build(rom=rom, rebuilt=False, problems=merged.problems, project=project)
    stream_banks = level_stream_banks_wanted(project)
    try:
        result = _assemble(project, tree, merged.assets, rom, on_progress, stream_banks)
    except BuildError as error:
        if not _ran_out_of_banks(error):
            raise
        stream_banks = (stream_banks or 0) + 1
        if on_progress:
            on_progress(
                f"The levels need {stream_banks} level streams' banks; building "
                f"again with them."
            )
        try:
            project = project.grown_for(stream_banks=stream_banks)
        except ProjectError as grown_error:
            raise BuildError(str(grown_error), error.log_path) from grown_error
        result = _assemble(project, tree, merged.assets, rom, on_progress, stream_banks)
    _apply_music_runtime(project, result.output_path, on_progress)
    # Before the state is recorded: a build whose tables cannot be resolved
    # must not be remembered as current, or the next attempt would skip the
    # assembly and this check with it.
    _verify_roles(project)
    _record(project, merged.fingerprint, stream_banks, merged.patches)
    return Build(
        rom=result.output_path,
        warnings=tuple(result.warnings),
        problems=merged.problems,
        project=project,
    )


def _grown(project: Project) -> Project:
    """``project`` at the cartridge every growable run it reserves needs --
    itself where it is that large already -- or :class:`BuildError` naming
    the run no cartridge of its base holds."""
    try:
        return project.grown_for()
    except ProjectError as error:
        raise BuildError(str(error)) from error


def clean_cartridge(
    project: Project, on_progress: Callable[[str], None] | None = None
) -> bytes:
    """The cartridge ``project`` is a hack of, unheadered: the stock build of
    its release, byte-exact against the release's No-Intro hash.

    Always the ``vanilla`` build, whatever the project's base, because that
    is the cartridge a player owns. A derived base names its targets after
    the release they are built from -- ``sa1/U`` is SA-1 Pack over ``U`` --
    so the project's target is that release on ``vanilla`` as well.

    Kept in the cache beside the projects (:func:`cache_root`): it is the same
    for every project of a release, and rebuilt by
    :func:`~smw_tools.build.stock_build` when what is there was built
    otherwise. A build that does not match the hash raises
    :class:`BuildError` rather than writing a patch nobody's cartridge takes.
    """
    target = VANILLA.target(project.target_id)
    out = cache_root() / "stock"
    built = stock_build(
        VANILLA, target.id, symbols=False, output_dir=out, on_progress=on_progress
    ) or build_rom(target.id, base=VANILLA, output_dir=out, on_progress=on_progress)
    image = read_rom(built.output_path)
    wrong = target.expectation.mismatches(image)
    if wrong:
        raise BuildError(
            f"the stock {target.label} build is not the clean cartridge: "
            f"{'; '.join(wrong)}"
        )
    return image.data


def _assemble(
    project: Project,
    tree: Path,
    assets: Path,
    rom: Path,
    on_progress: Callable[[str], None] | None,
    stream_banks: int | None,
):  # noqa: ANN202 - smw_tools.build.BuildResult
    """One run of asar over the merged ``tree``, with ``stream_banks`` level
    streams' banks asked for."""
    try:
        return build_rom(
            project.target_id,
            base=rom_base(project.base_id),
            output_dir=rom.parent,
            symbols="wla",
            on_progress=on_progress,
            game_dir=tree / project.base.name,
            assets_dir=assets.resolve(),
            rom_size=project.rom_size,
            defines=_defines(project, stream_banks),
        )
    except Exception as error:  # noqa: BLE001 - asar reports everything as one
        # The log travels with it where the assembler left one: the message is
        # the first few error lines, and the file is the rest of what it said.
        raise BuildError(str(error), getattr(error, "log_path", None)) from error


def _ran_out_of_banks(error: BuildError) -> bool:
    """Whether ``error`` is the assembler refusing streams past the level
    streams' banks it was given -- its own token, in the message or in the
    log behind it, and nothing else."""
    if levels.ran_out_of_banks(str(error)):
        return True
    if error.log_path is None:
        return False
    try:
        said = Path(error.log_path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return levels.ran_out_of_banks(said)


def features_wanted(project: Project) -> tuple[str, ...]:
    """Which features the **next build** of ``project`` would produce: its
    base's, the ones it has switched on itself, and what every enabled patch
    claims to add.

    What the cartridge on disk *has* is :attr:`Project.features` -- this
    build's record of it. The two part company only while a build is owed,
    which :func:`needs_build` is true from the moment of: a toggled patch
    rewrites the generated hook and so the tree, and a switched feature is
    part of :func:`_current`'s question in its own right, since a define
    reaches the assembler rather than the tree.
    """
    return tuple(
        dict.fromkeys(
            rom_base(project.base_id).features
            + project.feature_state
            + asm_patches.provided_features(asm_patches.enabled_patches(project))
        )
    )


def defines_wanted(project: Project) -> tuple[tuple[str, str], ...]:
    """The asar defines ``project``'s build switches its features on with.

    Only the ones it asked for itself: a feature the base is built with is
    already in the source it assembles, and one a patch provides is written
    into the cartridge afterwards. Neither has a switch to throw, so throwing
    one would be a define nothing reads.

    Plus the defines that are a project's counts rather than a feature's:
    how many graphics banks the managed graphics reserve
    (:func:`smw_tools.graphics_memory.bank_count_define`), handed over
    whenever the next build has the feature -- however it arrives -- since
    the count is the project's and the build reads it wherever the switch is;
    the music banks the soundtrack needs; and the level streams' banks the
    managed level banks overflow into (:func:`level_stream_banks_wanted`).
    """
    return _defines(project, level_stream_banks_wanted(project))


def _defines(project: Project, stream_banks: int | None) -> tuple[tuple[str, str], ...]:
    """:func:`defines_wanted` with ``stream_banks`` level streams' banks."""
    base = rom_base(project.base_id)
    chosen = [
        feature_id
        for feature_id in project.feature_state
        if feature_id not in base.features
    ]
    try:
        defines = features.build_defines(chosen, base)
        banks = graphics_banks_wanted(project)
        if banks is not None:
            defines += (graphics_memory.bank_count_define(banks),)
        music_banks = music_banks_wanted(project)
        if music_banks is not None:
            defines += (music_tools.bank_count_define(music_banks),)
        if stream_banks is not None:
            defines += (levels.stream_bank_count_define(stream_banks),)
        return defines
    except (
        features.FeatureError,
        graphics_memory.GraphicsMemoryError,
        music_tools.MusicError,
    ) as error:
        raise BuildError(str(error)) from error


def graphics_banks_wanted(project: Project) -> int | None:
    """How many graphics banks the **next build** reserves, or ``None`` for
    a build without the managed graphics: what :func:`_current` compares and
    :func:`_record` writes, since the count reaches the assembler as a
    define and moves bytes without moving a file."""
    if graphics_memory.FEATURE not in features_wanted(project):
        return None
    return project.graphics_banks


def level_stream_banks_wanted(project: Project) -> int | None:
    """How many level streams' banks the **next build** reserves, or
    ``None`` for one that reserves the config's own none -- the level banks
    stock, or every stream fitting short of them. The smallest count the
    project's streams fit (:meth:`~shiny_mushroom.project.Project.level_stream_banks`),
    so a save that grows the levels past the level bank grows the
    reservation with it, as the music count above does."""
    if features.MANAGED_LEVEL_MEMORY.id not in features_wanted(project):
        return None
    try:
        banks = project.level_stream_banks()
    except (ProjectError, OSError, ValueError) as error:
        raise BuildError(f"the level banks cannot be priced: {error}") from error
    return banks or None


def music_banks_wanted(project: Project) -> int | None:
    """How many music banks the **next build** reserves, or ``None`` for a
    build that reserves the config's own default -- no feature, or a project
    that imported nothing. Priced from the blobs the fragment reads,
    so an import that grows the soundtrack grows the reservation with it,
    exactly as the graphics count above reaches the assembler."""
    if features.CUSTOM_MUSIC.id not in features_wanted(project):
        return None
    total = project.imported_music_bytes()
    if not total:
        return None
    return music_tools.banks_needed(total)


def asm_room(
    project: Project,
    region_id: str,
    symbols: SymbolTable | None = None,
    base: RomBase | None = None,
) -> int:
    """How many bytes ``region_id``'s fragment may occupy in ``project``.

    Read from the project's own build's symbol file -- the record of where
    *this* build placed the fragment and what it placed after it -- rather than
    from any literal. The file is written by every build (and its absence makes
    :func:`build` assemble again), so a project that is open has one; a caller
    without it has skipped the build, which is a defect worth hearing about.

    One number for the fragment rather than one per table: the tables inside it
    move each other, so only the total is a fact. Where the base pools several
    fragments into one run, what is left of it after the *others* is this
    fragment's -- and the others are counted at **this project's** rows, not the
    disassembly's, because a project that grew one of them has that much less to
    give this one.

    One fragment at a time, so the others are counted at what is *saved*. A
    window editing two members of one run at once needs
    :func:`asm_shared_rooms` instead, which prices them together; and for a
    save ask :func:`asm_runs`, since only the run knows whether the set of
    fragments being written fits.

    ``symbols`` is that build's symbol file where the caller already holds it.
    A report pricing every region -- the memory map, the source files list --
    reads ninety thousand lines once that way rather than once a row.

    ``base`` is the cartridge to read the fragment's run for, and is the
    project's own unless the caller is pricing another: a feature switch asks
    what the cartridge it is *going to* gives a fragment, read off the build
    it has, which is where the pooled runs are bounded either way.
    """
    return asm_shared_rooms(project, (region_id,), symbols, base)[0].room


@dataclass(frozen=True)
class SharedRoom:
    """One run of ROM, and the regions of it something is editing together.

    What a window holding several members of one run prices against. The two
    string tables are the case: a base that pools them gives them one run, so
    neither has a size of its own to be measured against and an edit to one is
    room the other no longer has. Priced apart, both bars read green over a
    document that will not fit -- and, worse, one reads red over a document
    that would, because the bytes the other just gave back are not in it.
    """

    #: The regions priced against the run together, in the order asked for.
    regions: tuple[str, ...]

    #: The bytes the run has for all of them: its size, less what it reserves
    #: and less every member that is *not* here, counted at the project's
    #: saved rows.
    room: int

    def spare(self, used: Mapping[str, int]) -> int:
        """What the run has left with :attr:`regions` at ``used`` bytes --
        negative by how much they overflow it. ``used`` is bytes per region
        id, as a document holds them now rather than as it was last saved."""
        return self.room - sum(used.get(region, 0) for region in self.regions)


def asm_shared_rooms(
    project: Project,
    region_ids: Iterable[str],
    symbols: SymbolTable | None = None,
    base: RomBase | None = None,
) -> tuple[SharedRoom, ...]:
    """``region_ids`` grouped by the run they share, and what each run holds.

    One :class:`SharedRoom` per run, in the order the regions were asked for;
    a region the base pools with none of the others gets one of its own, which
    is the whole of what :func:`asm_room` answers. Every member of a run that
    is *not* among ``region_ids`` is counted at this project's saved rows, for
    the reason :func:`asm_room` gives -- the caller holds the rest, unsaved,
    and prices them itself through :meth:`SharedRoom.spare`.

    ``symbols`` and ``base`` are :func:`asm_room`'s.
    """
    if base is None:
        base = project.cartridge_base
    if symbols is None:
        symbols = _symbols(project)
    wanted = tuple(region_ids)
    out: list[SharedRoom] = []
    grouped: set[str] = set()
    for region_id in wanted:
        if region_id in grouped:
            continue
        region = asm_regions.region_for(region_id, base)
        run = run_for(region, symbols, base)
        mine = tuple(one for one in wanted if one in run.members)
        grouped.update(mine)
        others = {
            member: asm_regions.region_for(member, base).fits(
                project.asm_rows(member), None
            )
            for member in run.members
            if member not in mine
        }
        out.append(SharedRoom(regions=mine, room=run.spare(others)))
    return tuple(out)


def save_region_models(project: Project, models: Mapping[str, object]) -> None:
    """Write ``models`` -- a region model per region id -- into ``project``.

    Only a region that differs from the stock one, or that the project has
    already edited, is laid out: a region still the disassembly's owes no
    fragment and no run. Raises what the layout and the save raise --
    :class:`~smw_tools.asm_codec.AsmRegionFull` for a run the models no
    longer fit, :class:`~shiny_mushroom.project.HandEditedRegion` for a
    fragment somebody edited by hand, and the build's, the project's and
    the codec's own errors.
    """
    changed = {
        region_id: model
        for region_id, model in models.items()
        if model != project.asm_region_stock(region_id)
        or project.asm_region_edited(region_id)
    }
    runs = asm_runs(project, changed) if changed else {}
    project.save_asm_regions(dict(models), runs)


def asm_runs(project: Project, only: Iterable[str] | None = None) -> dict[str, Run]:
    """The run each of ``project``'s regions has to fit in, and who shares it.

    What a save is priced against. One number per *fragment* is not enough
    where a base pools several of them into one run: each may fit on its own
    and not together, and only the run knows that.

    Read from the project's own build's symbol file, like everything else here.
    ``only`` narrows the answer to those region ids -- a save of one surface
    asks about the regions it writes, and is not refused for a label some
    other fragment's run would need.
    """
    base = project.cartridge_base
    symbols = _symbols(project)
    wanted = None if only is None else set(only)
    return {
        region.id: run_for(region, symbols, base)
        for region in asm_regions.regions(base).values()
        if wanted is None or region.id in wanted
    }


def world_map_room(
    project: Project,
    models: Mapping[str, object],
    runs: Mapping[str, Run],
    region_id: str,
) -> int:
    """What ``region_id``'s run of ROM has to spare with ``models``' rows in
    place -- negative by how much it would overflow.

    What the world map mode asks before it adds a row: ``models`` is the
    would-be document's tables by region id
    (:func:`shiny_mushroom.project_overworld.world_region_models`), ``runs`` the
    project's build's runs (:func:`asm_runs`), and the answer is the run's
    :meth:`~smw_tools.Run.spare` over every member -- a member
    the document does not carry counted at the project's own rows, which is
    what :meth:`Project.save_world_map` will count it at.
    """
    base = project.cartridge_base
    run = runs[region_id]
    used: dict[str, int] = {}
    for member in run.members:
        model = models.get(member)
        if model is None:
            model = project.asm_rows(member)
        used[member] = asm_regions.region_for(member, base).fits(model, None)
    return run.spare(used)


def _verify_roles(project: Project) -> None:
    """Refuse a build whose tables cannot be resolved. Not one that moved them.

    **A table that moved is read where it moved to.** Every read of one goes
    through this build's own symbol file -- :func:`role_addresses` hands the
    answers to :meth:`~shiny_mushroom.addresses.Addresses.for_base`, and both the
    window and the emulator worker are built that way -- so the assembler's
    arithmetic is what the editor reads, not a literal written down beside it.
    That is the point of compiling from source: a table that grows pushes the
    ones after it, and their addresses follow. Refusing that would be refusing
    the feature.

    A declared address in :mod:`smw_tools.rom_tables` is the answer for a
    cartridge with **no build behind it** -- one opened by hand, or a project
    before its first assembly. It is not a claim about every build, and a
    project whose tables have drifted from it is not thereby wrong.

    What is still a defect is a role this build has no label for at all.
    Nothing can resolve it, the declaration is the only answer left, and a
    declaration for a table that is not there resolves, reads plausible bytes,
    and renders wrong three subsystems away. :func:`~smw_tools.rom_tables.resolved`
    is what says so, by name.
    """
    try:
        base = features.applied(
            rom_base(project.base_id), features_wanted(project), project.rom_size_id
        )
        rom_tables.resolved(base.tables, _symbols(project))
    except (rom_tables.RomTableError, features.FeatureError) as error:
        raise BuildError(str(error)) from error


def needs_build(project: Project) -> bool:
    """Whether :func:`build` would do any real work.

    **It answers by doing the merge**, which is everything a build does short
    of running asar: the tree is reconciled against the checkout, the overlay
    laid over it, the raw resources compiled and the patch hook written. There
    is no cheaper honest answer -- the question *is* whether the fingerprint of
    that tree matches what the last build recorded -- and the work is not
    wasted, since a build that follows starts from the tree this left behind.

    Under a second against the far longer assemble it saves, which is what
    makes it worth asking before offering to build.
    """
    if not rom_path(project).is_file() or not symbol_file(project).is_file():
        return True
    return not _current(project, merge(project).fingerprint)


def stale_disassembly(project: Project) -> list[str]:
    """The disassembly files edited since ``project``'s cartridge was built,
    as paths relative to the source root it assembles.

    **A symbol file describes one assemble and nothing else.** Every address,
    every measured table count and every pool bound the editor reads comes out
    of it, and one written before the sources moved does not look wrong: it
    parses, resolves the names it does hold, and answers with the placements
    the tree had then. A label the disassembly has since renamed is simply
    absent, and whatever asked for it fails naming a label nobody here has
    typed -- see :func:`asm_runs`, which prices a save against exactly those.

    Modification times against the symbol file's, which is the reading
    :func:`smw_tools.symbols.stale_sources` already makes for the
    disassembly's own tools. The root is the project's own, not the module's
    idea of where the checkout is, for the same reason :func:`merge` takes it
    from the project: a project pointed at a fixture tree is asked about that
    tree.

    Empty for a project with no symbol file at all -- that is missing rather
    than stale, which :func:`needs_build` is the question for.
    """
    return stale_sources(symbol_file(project), root=project.base.parent)


def _state_file(project: Project) -> Path:
    return project.root / OUTPUT_DIR / BUILD_STATE


def _current(project: Project, fingerprint: str) -> bool:
    """Whether the ROM on disk was built from exactly these inputs.

    The base is part of the question and not only the target: two bases can name
    a target the same thing, and a ROM built from one is not the ROM the other
    would produce.

    So is the cartridge size, and it is the one input that is not a file: the
    fingerprint is a digest of the tree, and resizing does not touch the tree.
    Without it, switching size would leave the ROM from before and report itself
    up to date.

    So are the features, for that same reason: a switched one reaches the
    assembler as a define, which moves bytes without moving a file. A feature
    a *patch* provides is in the tree and would be caught anyway, but the
    question is asked of the whole set rather than of the part that is not --
    one list is the honest description of what the cartridge would be.
    """
    state = project.build_state
    return bool(
        state
        and state.get("base", DEFAULT_BASE) == project.base_id
        and state.get("version") == project.target_id
        and state.get("rom_size", STOCK) == project.rom_size_id
        and _recorded_features(state) == features_wanted(project)
        and state.get("graphics_banks") == graphics_banks_wanted(project)
        and state.get("music_banks") == music_banks_wanted(project)
        and state.get("level_stream_banks") == level_stream_banks_wanted(project)
        and state.get("fingerprint") == fingerprint
    )


def _recorded_features(state: dict) -> tuple[str, ...]:
    """What a build state says its cartridge has, tolerantly -- the same
    reading :attr:`shiny_mushroom.project.Project.features` makes of it."""
    held = state.get("features")
    if not isinstance(held, list):
        return ()
    return tuple(dict.fromkeys(str(entry) for entry in held))


def _record(
    project: Project,
    fingerprint: str,
    stream_banks: int | None = None,
    patches: asm_patches.Applied = (),
) -> None:
    # The features go in beside the base: they are as much what the cartridge
    # *is* as the base is, and the only record of it -- a built ROM does not
    # say what was patched into it, and a switched one is a define that left
    # no file behind at all. Which is why `_current` asks about them.
    state = {
        "base": project.base_id,
        "version": project.target_id,
        "rom_size": project.rom_size_id,
        "features": list(features_wanted(project)),
        "graphics_banks": graphics_banks_wanted(project),
        "music_banks": music_banks_wanted(project),
        # The count the build used, which a retry may have raised past the
        # one priced (:func:`build`).
        "level_stream_banks": stream_banks,
        # The patches assembled in, with a digest of each source: what the
        # conflict report checks it still describes
        # (:func:`shiny_mushroom.patch_conflicts.last_build`).
        "patches": [list(pair) for pair in patches],
        "fingerprint": fingerprint,
    }
    # Atomic, like every other file the project writes: a truncated state
    # file reads as empty, and an empty one makes the cartridge read through
    # the base's stock declarations rather than the features it was built with.
    _write_atomic(_state_file(project), json.dumps(state, indent=2) + "\n")
    # The atomic writer steps the write count, but this is not a write into
    # the project folder proper -- said explicitly, since this is the file
    # `Project.build_state` reads.
    forget_readings()


def merge(
    project: Project,
    on_progress: Callable[[str], None] | None = None,
) -> Merged:
    """Materialise the tree to assemble, and say what went into it.

    Both halves of the source go in, because the framework's entry point is
    reached from the game folder as ``../Global/AssembleFile.asm`` and resolves
    its own siblings from there -- a merged ``SMW`` beside the checkout's
    ``Global`` would be two trees pretending to be one.

    **The assets go in too**, and the same way. They live outside the source tree
    and are reached through asar's include path rather than by ``incbin``\\ ing a
    path that exists, so they could in principle have been left where they are --
    but then a project could overlay a level and not a graphics file, which is an
    arbitrary line for the editor to draw. Merged, the include path points at the
    project's own set and anything it has replaced is simply what the build reads.

    **Kept between builds and reconciled, not rebuilt.** Mirroring eleven
    megabytes is nearly free when the two ends share a filesystem and can be
    hard-linked, and costs a real copy when they cannot -- which is the ordinary
    case here, since a project lives in the user's data directory and the
    checkout is wherever it was cloned. On WSL that is routinely ext4 against a
    mounted Windows drive, and no link can span the two.

    So the tree is reconciled against the checkout every time: a file is copied
    only when it is missing or has changed, and anything in the tree that is no
    longer in the source or the overlay is deleted. Deleting is the half that
    earns it -- without it, taking a level back out of the overlay would leave
    the edited container in the tree and every later build would assemble it.
    """
    tree = project.root / TREE_DIR
    if on_progress:
        on_progress("Merging the project over the disassembly...")
    stamps: dict[str, dict[Path, tuple[int, int]]] = {}
    # Taken from the project rather than from the module's own idea of where the
    # disassembly is, so a project pointed at a fixture tree merges that one --
    # which is what lets this be tested without mirroring eleven megabytes.
    for source in (project.base, project.base.parent / GLOBAL_DIR.name):
        stamps[source.name] = _reconcile(source, tree / source.name)
    stamps[ASSETS_NAME] = _reconcile(project.assets_base, tree / ASSETS_NAME)
    # The overlay last and over everything, because that is what "laid over"
    # means -- and its own contents are part of the fingerprint, so a save is a
    # reason to rebuild even though the disassembly has not moved.
    if project.graphics_managed:
        # A stock file's format is its raw length, which a tile editor can
        # change behind the editor's back: the formats fragment is derived
        # again here, before the overlay is laid over the tree.
        try:
            project.sync_graphics_fragments()
        except ProjectError as error:
            raise BuildError(str(error)) from error
    overlaid = _apply(project, tree)
    _compile_raw(project, tree)
    problems = (
        _derive_level_graphics(project, tree)
        + _derive_safe_levels(project, tree)
        + _level_tile_problems(project)
        + _derive_level_animations(project, tree)
    )
    _derive_code(project, tree)
    # After the reconcile put the stock hook and switch back: the patches are
    # compiled into the tree the way the raw resources are, and toggling one
    # is a reason to rebuild even though no tree file moved -- which is why
    # what was written comes back as part of the fingerprint.
    applied = _apply_patches(project, tree)
    return Merged(
        tree=tree,
        assets=tree / ASSETS_NAME,
        fingerprint=_fingerprint(stamps, overlaid, applied),
        problems=problems,
        patches=applied,
    )


def _compile_raw(project: Project, tree: Path) -> None:
    """Compress the overlay's raw resources over the merged tree's baselines.

    The one part of the overlay that is compiled rather than copied. Graphics,
    the Layer 2 background tilemaps and the overworld's Layer 2 tables all reach
    the build compressed, and the form worth *keeping* is the decompressed one
    -- so the project holds raw bytes and this turns them back into what the
    `incbin` reads. :mod:`smw_tools.packed` is the registry of which files those
    are and which codec each uses; see
    :data:`~shiny_mushroom.project.RAW_NAME`.

    **It runs after the reconciliation and after the overlay**, which is what
    makes it idempotent: the reconcile has just put the baseline back, so every
    build compresses from the same starting point rather than from the last
    build's output.

    Byte-exactness survives this. `Packed.encode` hands back the baseline
    untouched whenever the raw form still decodes to it, so a project that has
    edited nothing -- and one that has edited something back to where it started
    -- writes the cartridge's own bytes and assembles to the pinned hashes.

    A graphics file the project adds has no baseline in the tree -- the
    reconcile has just taken last build's stream out, since no source holds
    it -- so it is encoded from scratch to `assets/GFX/<set>/GFXnn.lz2`,
    where the added-files fragment inserts it
    (:func:`smw_tools.graphics_memory.asset_relative`).
    """
    known = project.packed_resources()
    managed = project.graphics_managed
    for relative in project.raw_edits():
        resource = known[relative]
        raw = (project.overlay / RAW_NAME / relative).read_bytes()
        if resource.is_wide(raw) and not managed:
            raise BuildError(
                f"{relative.name} is 4bpp, and without Growable graphics the "
                f"cartridge loads the game's own files as 3bpp: turn the feature "
                f"on under Project > Features, or convert the file back to 3bpp"
            )
        destination = tree / resource.root / resource.relative
        baseline = destination.read_bytes() if destination.is_file() else None
        compiled = resource.encode(raw, baseline)
        destination.parent.mkdir(parents=True, exist_ok=True)
        # The reconcile may have left a hard link to the checkout's own file
        # here, and writing through it would write into the checkout.
        destination.unlink(missing_ok=True)
        destination.write_bytes(compiled)


def _derive_level_graphics(project: Project, tree: Path) -> tuple[str, ...]:
    """Write the per-level graphics fragment the containers imply into the
    merged tree, over whatever the checkout or the overlay put there.

    The rows live in the level containers -- each ``.mwl``'s ExGFX words
    (:attr:`~shiny_mushroom.mwl.Container.graphics_row`) -- and the fragment
    ``Config/LevelGraphics.asm`` reads them through is derived from them
    here, on every build, the way :func:`_compile_raw` compiles the raws:
    after the reconcile and the overlay, so the containers read are the ones
    the build assembles. Nothing has to be kept in step, and a stale copy in
    an overlay never reaches the assembler. The containers are already in
    the fingerprint, so a row saved is a reason to rebuild.

    With no level naming a file the fragment is the checkout's own -- a
    comment and no line -- put back where the overlay had laid one over it.
    The levels are resolved through the project rather than the tree, since
    the tree's banks do not define the containers a project adds.

    What comes back is every slot a row names that the cartridge will not
    load as written -- a file the project has not got, or one of a shape the
    slot cannot take (:func:`shiny_mushroom.level_graphics.unloadable`) --
    which the cartridge loads as the tileset's -- and a BG2 or BG3 file in a
    level mode that is never laid out compactly, which it does not load.
    """
    game = tree / project.base.name
    files = {
        level: game / where.layer1.relative_to(project.base)
        for level, where in project.level_map().items()
    }
    rows = rows_from_containers(files)
    modes = modes_from_containers({level: files[level] for level in rows})
    problems = tuple(str(one) for one in unloadable(project, rows, modes))
    text = derived_fragment(rows)
    destination = game / LEVEL_GRAPHICS_FRAGMENT
    shipped = project.base / LEVEL_GRAPHICS_FRAGMENT
    # Unlinked first either way: the reconcile may have left a hard link to
    # the checkout's own file here, and writing through it would write into
    # the checkout -- and a stale copy the overlay laid over it must go.
    destination.unlink(missing_ok=True)
    if text is None:
        if shipped.is_file():
            _link_or_copy(str(shipped), str(destination))
        return problems
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(text, encoding="utf-8", newline="\n")
    return problems


def _derive_level_animations(project: Project, tree: Path) -> tuple[str, ...]:
    """Write the level animations' fragment, index and bank blobs the
    containers and the project file imply into the merged tree, where the
    next build has the feature, and say every problem: a table not
    converted, a slot or frame left out, a level past the VBlank budget
    (:func:`shiny_mushroom.level_animations.compile_project`). The
    shipped fragment and index stand where it is off."""
    from shiny_mushroom import level_animations

    if level_animations.FEATURE not in features_wanted(project):
        return ()
    try:
        return level_animations.derive(project, tree / project.base.name)
    except (ProjectError, OSError, ValueError) as error:
        raise BuildError(f"the level animations cannot be compiled: {error}") from error


def level_stream_problems(
    project: Project,
) -> dict[Path, tuple[Container, tuple[str, ...]]]:
    """What each level container the next build assembles holds that the
    cartridge :func:`features_wanted` describes cannot run, by the
    container's path in the base tree, with the container as it is built.

    Each region is checked against **its own readers**: a container's
    Layer 1 region against the levels whose Layer 1 pointer names it, its
    sprite list against those whose sprite pointer does, and its Layer 2
    region against those whose Layer 2 pointer does -- each reader with its
    own mode, tileset and dimensions byte, so a region several levels share
    is made safe for every one of them
    (:func:`shiny_mushroom.level_streams.safe_region`). A label the project
    deleted inserts the empty level, so its stream is read by nobody. A
    container the cartridge runs whole is not listed."""
    cart = Cartridge.of(features_wanted(project))
    sized = cart.level_dimensions and project.has_level_dimensions
    deleted = set(project.deleted_level_labels())
    readers: dict[tuple[Path, int], list[Reader]] = {}
    payloads: dict[Path, Container | None] = {}

    def container(path: Path) -> Container | None:
        if path not in payloads:
            try:
                payloads[path] = Container.read(project.source(path).read_bytes())
            except (MwlError, OSError):
                payloads[path] = None
        return payloads[path]

    for level, where in project.level_map().items():
        held = container(where.layer1)
        if held is None:
            continue
        try:
            layer1_label, sprite_label = project.level_labels(level)
        except (LevelPointersError, ProjectError, OSError, ValueError):
            layer1_label = sprite_label = ""
        dimension = project.level_dimensions(level)[0] if sized else 0
        reader = Reader.of(held.payload(LAYER1)[:HEADER_SIZE], dimension)
        if layer1_label not in deleted:
            readers.setdefault((where.layer1, LAYER1), []).append(reader)
        if sprite_label not in deleted:
            readers.setdefault((where.sprites, SPRITES), []).append(reader)
        try:
            layer2 = project.layer2_file(level)
        except (Layer2TableError, ProjectError, OSError, ValueError):
            continue
        try:
            label = undecorated(project.layer2_table().entry(level).label)
        except (Layer2TableError, ProjectError, OSError, ValueError):
            label = ""
        if layer2 is not None and label not in deleted:
            readers.setdefault((layer2, LAYER2), []).append(reader)
    out: dict[Path, tuple[Container, tuple[str, ...]]] = {}
    for (path, region), reading in sorted(readers.items()):
        held = container(path)
        if held is None or (region == LAYER2 and held.layer2_is_background):
            continue
        built, said = out.get(path, (held, ()))
        safe = safe_region(region, built.payload(region), cart, reading)
        if safe.payload != built.payload(region):
            built = built.replacing(region, safe.payload)
        said += tuple(one for one in safe.problems if one not in said)
        if built != held:
            out[path] = (built, said)
    return out


def _derive_safe_levels(project: Project, tree: Path) -> tuple[str, ...]:
    """Write every level container the next build's cartridge cannot run
    whole into the merged tree with what it cannot run taken out
    (:func:`level_stream_problems`), and say what was taken -- the level
    loads without those records rather than taking the machine down
    partway through its load. The overlay's own copy is left as it is, so
    switching on the feature a record needs brings it back."""
    said = []
    game = tree / project.base.name
    for path, (safe, problems) in level_stream_problems(project).items():
        destination = game / path.relative_to(project.base)
        # The reconcile may have left a hard link to the overlay's own file.
        destination.unlink(missing_ok=True)
        destination.write_bytes(safe.write())
        said += [f"{path.stem}: {one}" for one in problems]
    return tuple(said)


def _level_tile_problems(project: Project) -> tuple[str, ...]:
    """What the levels' direct-tile records place that the cartridge draws
    otherwise (:func:`shiny_mushroom.placed_tiles.level_tile_problems`): the
    records are built as they are, and these are said with the build."""
    from shiny_mushroom.placed_tiles import level_tile_problems

    try:
        found = level_tile_problems(project)
    except (ProjectError, OSError, ValueError):
        return ()
    return tuple(f"{path.stem}: {one}" for path, said in found.items() for one in said)


def _derive_code(project: Project, tree: Path) -> None:
    """Write the fragments the project's own asm is read through into the
    merged tree, over whatever the checkout or the overlay put there.

    The same shape as :func:`_derive_level_graphics` and for the same
    reason: what a project wrote is in its folders, and the fragments that
    name it are derived from them on every build rather than kept in step.
    A file appearing in one of those folders is a file the next build
    assembles, and a stale fragment in an overlay never reaches the
    assembler.

    A folder with nothing in it derives the empty fragment, which is what
    the checkout ships -- so a project with no code of its own assembles
    exactly the cartridge the disassembly does.

    The files themselves are copied by :func:`_apply` like any other overlay
    entry; only the fragments naming them are written here.
    """
    from shiny_mushroom import project_code, project_sprites
    from smw_tools import level_code

    game = tree / project.base.name
    derived = {
        project_code.LEVEL_ROWS: None,
        project_code.LEVEL_DATA: None,
        project_code.GAMEMODE_ROWS: None,
        project_code.GAMEMODE_DATA: None,
        project_code.GLOBAL_ROWS: None,
        project_code.GLOBAL_DATA: None,
        project_code.LIBRARY_ROWS: None,
        project_code.MACROS_ROWS: None,
        project_sprites.SPRITE_ROWS: None,
        project_sprites.SPRITE_PROPERTIES: None,
        project_sprites.SPRITE_DATA: None,
        project_sprites.SPRITE_LIBRARY: None,
        project_sprites.PIXI_ROUTINES: None,
    }
    # What a project's own asm cannot be is a build failure with a sentence
    # in it, not a traceback: the file is in the person's hands and the
    # reason is about the file, so it reaches them the way an assembler
    # error does.
    try:
        rows, data = project_code.level_fragments(project)
        derived[project_code.LEVEL_ROWS] = rows
        derived[project_code.LEVEL_DATA] = data
        rows, data = project_code.gamemode_fragments(project)
        derived[project_code.GAMEMODE_ROWS] = rows
        derived[project_code.GAMEMODE_DATA] = data
        rows, data = project_code.global_fragments(project)
        derived[project_code.GLOBAL_ROWS] = rows
        derived[project_code.GLOBAL_DATA] = data
        derived[project_code.LIBRARY_ROWS] = project_code.library_fragment(project)
        derived[project_code.MACROS_ROWS] = project_code.macros_fragment(project)
        rows, properties, data = project_sprites.sprite_fragments(project)
        derived[project_sprites.SPRITE_ROWS] = rows
        derived[project_sprites.SPRITE_PROPERTIES] = properties
        derived[project_sprites.SPRITE_DATA] = data
        derived[project_sprites.SPRITE_LIBRARY] = project_sprites.library_fragment(
            project
        )
        derived[project_sprites.PIXI_ROUTINES] = project_sprites.routines_fragment(
            project
        )
    except (project_code.CodeError, level_code.LevelCodeError) as why:
        raise BuildError(str(why)) from None

    for relative, text in derived.items():
        destination = game / relative
        shipped = project.base / relative
        # Unlinked first: the reconcile may have left a hard link to the
        # checkout's own file here, and writing through it would write into
        # the checkout -- and a stale copy the overlay laid over it must go.
        destination.unlink(missing_ok=True)
        destination.parent.mkdir(parents=True, exist_ok=True)
        # The shipped file's prose is kept in front of what is derived, so a
        # reader who opens the merged tree finds the fragment explaining
        # itself rather than a bare list of macro calls.
        prose = shipped.read_text(encoding="utf-8") if shipped.is_file() else ""
        destination.write_text(prose + text, encoding="utf-8", newline="\n")


def _fingerprint(
    stamps: dict[str, dict[Path, tuple[int, int]]],
    overlaid: dict[Path, tuple[int, int]],
    patches: asm_patches.Applied = (),
) -> str:
    """A stable digest of everything the build reads.

    Size and modification time rather than contents, which is the same trade the
    reconciliation makes and for the same reason: hashing eleven megabytes to
    decide whether to spend half a minute assembling it is most of the cost of
    assembling it. ``patches`` is the one content-hashed part: the sources are
    small, and their being applied at all is metadata no file's stamp carries.
    """
    digest = hashlib.sha256()
    for name, found in sorted(stamps.items()):
        for relative, (size, mtime) in sorted(found.items()):
            digest.update(f"{name}/{relative.as_posix()}:{size}:{mtime}\n".encode())
    for relative, (size, mtime) in sorted(overlaid.items()):
        digest.update(f"overlay/{relative.as_posix()}:{size}:{mtime}\n".encode())
    # One line however many patches, and an empty one for none, so a project
    # with no patches keeps the fingerprint it has always had.
    held = hashlib.sha256()
    for patch_id, source in patches:
        held.update(f"{patch_id}\n{source}\n".encode())
    digest.update(f"patches:{held.hexdigest() if patches else ''}\n".encode())
    return digest.hexdigest()


def _reconcile(source: Path, destination: Path) -> dict[Path, tuple[int, int]]:
    """Bring ``destination`` into line with ``source``, moving as little as
    possible, and report what the source held.

    Compared on size and modification time rather than on contents: reading
    eleven megabytes to decide whether to write it costs most of what writing it
    would, and the checkout is a git working tree whose files change by being
    rewritten rather than in place. The stamps are handed back because the build
    wants exactly the same measurement to decide whether it has anything to do.

    Copying runs :data:`WORKERS` files at a time. Each one is a round trip that
    the thread spends asleep, so they overlap almost perfectly and the first
    merge of a project -- the only one that copies everything -- is the
    difference between a quarter of a minute and a second or two.
    """
    destination.mkdir(parents=True, exist_ok=True)
    have = _stamps(destination)
    want = _stamps(source)
    stale = [
        relative for relative, stamp in want.items() if have.get(relative) != stamp
    ]
    # Directories first and in one pass: mkdir is itself a round trip, and the
    # copies would otherwise repeat it once per file in the same folder.
    for parent in {(destination / relative).parent for relative in stale}:
        parent.mkdir(parents=True, exist_ok=True)

    def copy(relative: Path) -> None:
        target = destination / relative
        target.unlink(missing_ok=True)
        _link_or_copy(str(source / relative), str(target))

    _spread(copy, stale)
    for relative in have.keys() - want.keys():
        gone = destination / relative
        gone.unlink(missing_ok=True)
        # And the directory it was the last thing in, up as far as it empties.
        for parent in gone.parents:
            if parent == destination:
                break
            with suppress(OSError):
                parent.rmdir()
    return want


def _stamps(root: Path) -> dict[Path, tuple[int, int]]:
    """Every file under ``root``, as its relative path and ``(size, mtime)``.

    Walked with :func:`os.scandir` rather than :meth:`Path.rglob`, which is not
    a style preference: scandir carries each entry's kind and stat from the
    directory read it already did, and asking eleven megabytes' worth of paths
    for their own ``stat()`` afterwards is three times the wall clock on a
    filesystem mounted across the WSL boundary -- which is where this project's
    checkout usually is.

    A directory at a time is still a round trip, so the tree is read a level at
    a time with :data:`WORKERS` of them in flight. This is the measurement
    :func:`needs_build` makes, so it is paid on every launch whether or not
    anything is assembled afterwards.
    """
    found: dict[Path, tuple[int, int]] = {}
    if not root.is_dir():
        return found

    def scan(directory: Path) -> tuple[list[Path], list[tuple[Path, tuple[int, int]]]]:
        directories: list[Path] = []
        files: list[tuple[Path, tuple[int, int]]] = []
        with os.scandir(directory) as entries:
            for entry in entries:
                if entry.is_dir(follow_symlinks=False):
                    directories.append(Path(entry.path))
                    continue
                stat = entry.stat()
                path = Path(entry.path).relative_to(root)
                files.append((path, (stat.st_size, stat.st_mtime_ns)))
        return directories, files

    pending = [root]
    while pending:
        level, pending = pending, []
        for directories, files in _spread(scan, level):
            pending += directories
            found.update(files)
    return found


def _spread(work: Callable, over: Iterable) -> list:
    """Run ``work`` over ``over``, :data:`WORKERS` at a time, in order.

    A pool per call rather than one shared between them: these are filesystem
    round trips and the threads are idle between merges, so keeping four alive
    for the life of the editor would buy nothing. The results come back in the
    order they went in, which is what lets a caller that cares about ordering --
    the fingerprint, say -- stay indifferent to how many ran at once.
    """
    items = list(over)
    if len(items) < 2:
        return [work(item) for item in items]
    with ThreadPoolExecutor(min(WORKERS, len(items))) as pool:
        return list(pool.map(work, items))


def _link_or_copy(source: str, destination: str) -> None:
    try:
        os.link(source, destination)
    except OSError:
        shutil.copy2(source, destination)


def _apply_patches(project: Project, tree: Path) -> asm_patches.Applied:
    """Compile the enabled patches into the merged tree, and say which.

    Three writes, all inside the tree and none of them when no patch is on:
    each enabled patch's source under ``Custom/Patches/User/``, the generated
    hook over ``Custom/Asar_Patches_<GameID>.asm``, and the
    ``!Define_Global_ApplyAsarPatches`` switch flipped in the target's ROM
    map. The reconcile undoes all three on the next merge -- the hook and the
    map by restoring the checkout's copies, the patch files by deleting what
    the source does not hold -- which is what keeps a project that turned its
    patches off assembling byte-exact again.

    Returns what was applied (:func:`shiny_mushroom.patches.applied`): the
    build records it, and the fingerprint digests it -- enabling, reordering
    or editing a patch must be a reason to rebuild, and none of those moves a
    file the stamps cover.
    """
    enabled = asm_patches.enabled_patches(project)
    if not enabled:
        return ()
    base = rom_base(project.base_id)
    game = tree / project.base.name
    user_dir = game / "Custom" / asm_patches.TREE_FOLDER
    user_dir.mkdir(parents=True, exist_ok=True)
    for patch in enabled:
        source = user_dir / f"{patch.id}{asm_patches.SOURCE_SUFFIX}"
        # Unlinked first, everywhere below: the reconcile may have left a hard
        # link to the checkout's own file here, and writing through it would
        # write into the checkout.
        source.unlink(missing_ok=True)
        source.write_text(patch.source, "utf-8")
    hook = game / "Custom" / f"Asar_Patches_{base.game_id}.asm"
    hook.unlink(missing_ok=True)
    hook.write_text(asm_patches.hook_text(base.game_id, enabled), "utf-8")
    rom_map = game / "RomMap" / f"ROM_Map_{project.target.romid}.asm"
    off = "!Define_Global_ApplyAsarPatches = !FALSE"
    text = rom_map.read_text("utf-8")
    if off not in text:
        raise BuildError(
            f"{rom_map.name} does not hold the ApplyAsarPatches switch this "
            f"build knows how to flip"
        )
    rom_map.unlink()
    rom_map.write_text(
        text.replace(off, "!Define_Global_ApplyAsarPatches = !TRUE", 1), "utf-8"
    )
    return asm_patches.applied(enabled)


def _patches_fit(project: Project) -> None:
    """Refuse a freespace-claiming patch on a cartridge with no freespace.

    The stock 512 KB image's gaps hold the shipped garbage bytes, reinserted
    for byte-exactness, so they are not free -- asar would grow the image to
    satisfy ``freecode`` and the length check would fail the build with a
    message about size. This is the same refusal, worded at the cause.
    """
    if project.rom_size_id != STOCK:
        return
    needy = [
        patch.name
        for patch in asm_patches.enabled_patches(project)
        if uses_freespace(patch.source)
    ]
    if needy:
        raise BuildError(
            f"{', '.join(needy)} claim(s) freespace; the stock cartridge has "
            f"none -- choose a larger size under ROM Size"
        )


def _features_resolve(project: Project) -> None:
    """Refuse a build whose feature set cannot describe a cartridge, before
    the assembler is run over it.

    The set is what :func:`features_wanted` collects, and the half of it a
    patch claims arrives unchecked: a ``.json`` sibling is a hand-editable
    file, and :func:`shiny_mushroom.patches.add_patch` reads its ids
    leniently. An id nothing declares, or a pair no cartridge can carry,
    would otherwise fail :func:`_verify_roles` after the assembly it took
    half a minute to run -- the same refusal, made where nothing has been
    spent yet, and naming the patch that made the claim.
    """
    for patch in asm_patches.enabled_patches(project):
        for feature_id in patch.provides:
            if feature_id not in features.FEATURES:
                raise BuildError(
                    f"the patch {patch.name} claims the feature {feature_id!r}, "
                    f"which this build does not declare"
                )
    try:
        features.applied(
            rom_base(project.base_id), features_wanted(project), project.rom_size_id
        )
    except features.FeatureError as error:
        raise BuildError(str(error)) from error


def _layer2_entries_defined(project: Project) -> None:
    """Refuse a build whose Layer 2 table names an added file's Layer 2 the
    build does not insert
    (:meth:`~shiny_mushroom.project.Project.undefined_layer2_entries`),
    before the assembler is run over it -- asar would say only "undefined
    label", and not which level or why."""
    try:
        undefined = project.undefined_layer2_entries()
    except (ProjectError, OSError, Layer2TableError) as error:
        raise BuildError(
            f"the Layer 2 pointer table cannot be read: {error}"
        ) from error
    if not undefined:
        return
    by_label: dict[str, list[int]] = {}
    for level, label in undefined.items():
        by_label.setdefault(label, []).append(level)
    custom_tiles_on = features.CUSTOM_TILES.id in features_wanted(project)
    said = []
    for label, numbers in sorted(by_label.items()):
        listed = ", ".join(hexnum(level, 3) for level in numbers)
        why = (
            "a paged background is drawn by the custom tiles, which this build "
            "leaves out"
            if label.startswith(ADDED_BACKGROUND_PREFIX) and not custom_tiles_on
            else "the file holds no such Layer 2 now"
        )
        said.append(
            f"{listed} {'point' if len(numbers) > 1 else 'points'} at {label}: {why}"
        )
    raise BuildError(
        "a level's Layer 2 names what the build does not insert -- "
        + "; ".join(said)
        + ". Point each at another Layer 2 first"
    )


def _reservations_fit(project: Project) -> None:
    """Refuse a build whose growable banks -- the graphics, the music, the
    custom tiles, the animations and the level streams -- do not all exist in
    the project's cartridge, before the assembler is run over it.

    :func:`build` grows the cartridge first, so this is the backstop for a
    caller that did not: the same sentence the editor would have given,
    where the assembler would refuse one bank's reservation half a minute
    later.
    """
    try:
        wanted = project.cartridge_needed()
    except ProjectError as error:
        raise BuildError(str(error)) from error
    if ROM_SIZES[wanted].size > project.rom_size.size:
        raise BuildError(
            f"the graphics, music, custom tiles, animation and level streams' banks "
            f"this project reserves need a {ROM_SIZES[wanted].label} cartridge, and "
            f"it builds a "
            f"{project.rom_size.label} one. Choose {ROM_SIZES[wanted].label} or "
            f"larger under Project > ROM Size."
        )


def _apply(project: Project, tree: Path) -> dict[Path, tuple[int, int]]:
    """Write the project's changed files over the merged tree, and report them.

    The overlay mirrors the tree's own shape -- ``SMW/...`` and ``assets/...`` --
    so this is a copy at the same relative path rather than a routing decision.
    Which is the point of the overlay being laid out that way; see
    :attr:`~shiny_mushroom.project.Project.roots`.

    A hard link would be wrong here even where it worked: the overlay's files
    are the project's, and linking them into a tree that gets deleted and rebuilt
    is one ``rmtree`` away from taking the project's own data with it.

    **The raw resources are the exception**, and the only one: they shadow no
    file the build reads, so copying them at their own relative path would put a
    ``gfx/`` nothing assembles into the tree. They are still counted here --
    they belong in the fingerprint, since editing one is a reason to rebuild --
    and :func:`_compile_raw` is what actually puts them in. A tile editor's
    ``.pal`` beside one is neither copied nor counted: :attr:`Project.changed`
    leaves it out (:func:`~shiny_mushroom.project_graphics.is_sidecar`), so rewriting
    the palette is not a reason to rebuild.
    """
    applied: dict[Path, tuple[int, int]] = {}
    for relative in project.changed:
        source = project.overlay / relative
        if relative.parts[0] == RAW_NAME:
            stat = source.stat()
            applied[relative] = (stat.st_size, stat.st_mtime_ns)
            continue
        destination = tree / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        # Removed first: the mirror left a hard link here, and writing through it
        # would write into the checkout's own file.
        destination.unlink(missing_ok=True)
        shutil.copy2(source, destination)
        stat = source.stat()
        applied[relative] = (stat.st_size, stat.st_mtime_ns)
    return applied


def _apply_music_runtime(
    project: Project,
    rom: Path,
    on_progress: Callable[[str], None] | None = None,
) -> None:
    """Assemble the sound driver's runtime into a freshly built cartridge.

    **A pass of the build, not a tool let loose on the ROM.** What a project
    imported is two halves from one run of AddmusicK: the songs and samples,
    which the disassembly ``incbin``s where its own ROM map says, and the
    runtime that plays them, which is an asm patch that tool generates. Only
    the first can be assembled with the cartridge -- the second has to be
    written over it, because it hijacks the game -- so it is rewritten to read
    the data by the symbols this build just emitted and assembled here by the
    same asar every other pass uses.

    Nothing happens for a project with no imported music, or one built without
    the feature: there is no runtime to write because there is nothing to play.

    The checksum is deliberately left alone. The build's last pass wrote the
    cartridge's own literal value, two of which are wrong on the shipped
    releases, and a patch over the top has no more right to correct it than
    that pass had.
    """
    if features.CUSTOM_MUSIC.id not in features_wanted(project):
        return
    blobs = project.overlaid(project.assets_base / music_tools.BLOB_DIR)
    patch = blobs / music_tools.PATCH_DIR
    if not (patch / music_tools.PATCH_ENTRY).is_file():
        return
    if on_progress:
        on_progress("assembling the sound driver")
    work = rom.parent / ".music-runtime"
    shutil.rmtree(work, ignore_errors=True)
    try:
        music_patch.apply_patch(
            patch, rom, load_symbols(symbol_file(project)), asar_binary(), work
        )
    except music_tools.MusicError as error:
        raise BuildError(str(error)) from error
    finally:
        shutil.rmtree(work, ignore_errors=True)
