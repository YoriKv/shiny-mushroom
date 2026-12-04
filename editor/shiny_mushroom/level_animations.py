"""A project's level animations: where each table is kept, what Import .mwl
makes of Lunar Magic's, and what the build compiles.

The stored form and the cartridge's are :mod:`smw_tools.level_animations`'s;
this module is the project's side of them, Qt-free:

- **A level's own table** is its Layer 1 container's region 6
  (:func:`container_animation`), in this project's form. A ``.mwl`` straight
  out of Lunar Magic holds Lunar Magic's table there instead -- frame words
  that are work-RAM addresses -- which reads as *unconverted*: the build
  animates nothing from it and says so. Import .mwl converts it
  (:func:`convert_container`): every frame resolved to the file it reads,
  the AN2 file the level's bypass row names among them, and that row's AN2
  word taken out, since on this cartridge AN2 replaces the game's own
  animated tiles and in Lunar Magic it only feeds the frames.
- **The global table and every level's settings byte** are one project
  file, :data:`smw_tools.level_animations.PROJECT_FILE`
  (:func:`project_animations`, :func:`save_project_animations`).
- **The build** compiles both (:func:`compile_project`) into the index and
  the bank blobs the feature's fragment names, with every problem in the
  build's convention: a level, then what the cartridge does instead.

A preview reads a level's table with :func:`level_animation`, the global
table and the settings with :func:`project_animations`, a frame's bytes with
:func:`frame_files`, and steps the model with
:func:`smw_tools.level_animations.frame_writes`.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

from shiny_mushroom.mwl import EXANIMATION, Container, MwlError
from shiny_mushroom.project_files import ProjectError
from smw_tools import graphics as codec
from smw_tools import graphics_memory
from smw_tools import level_animations as tools
from smw_tools.level_animations import (
    Animation,
    Compiled,
    LevelAnimationsError,
    ProjectAnimations,
    RegionContents,
)
from smw_tools.level_graphics import decode as decode_row
from smw_tools.level_graphics import encode as encode_row
from smw_tools.level_graphics import makes_compact

if TYPE_CHECKING:
    from shiny_mushroom.project import Project

FEATURE = tools.FEATURE

#: The formats whose frames read the file widened from 3bpp to 4bpp.
_WIDENED = (graphics_memory.FORMAT_3BPP, graphics_memory.FORMAT_ANIMATED)


# -- the project file --------------------------------------------------------


def project_animations(project: Project) -> ProjectAnimations:
    """The project's global table and settings, or none of either."""
    path = project.source(project.base / tools.PROJECT_FILE)
    if not path.is_file():
        return tools.NO_ANIMATIONS
    try:
        return ProjectAnimations.read(path.read_bytes())
    except (OSError, LevelAnimationsError) as error:
        raise ProjectError(f"{tools.PROJECT_FILE} cannot be read: {error}") from error


def save_project_animations(project: Project, value: ProjectAnimations) -> Path:
    """Write the project file -- or take it out of the overlay where it
    holds nothing -- and say which path moved."""
    path = project.overlaid(project.base / tools.PROJECT_FILE)
    if value.is_empty:
        path.unlink(missing_ok=True)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(value.write())
    project.mark_modified()
    return path


# -- a level's table -----------------------------------------------------------


def container_animation(container: Container) -> RegionContents:
    """What ``container``'s region 6 holds."""
    if len(container.regions) <= EXANIMATION:
        return RegionContents()
    return tools.read_region(container.regions[EXANIMATION])


def with_animation(container: Container, animation: Animation | None) -> Container:
    """``container`` holding ``animation`` as its level's own table."""
    if len(container.regions) <= EXANIMATION:
        raise MwlError("this container has no region for animations")
    regions = list(container.regions)
    regions[EXANIMATION] = tools.region(animation)
    return Container(container.prefix, tuple(regions))


def level_animation(project: Project, level: int) -> RegionContents:
    """``level``'s own table as the build reads it: its Layer 1
    container's."""
    where = project.level_file(level)
    if where is None:
        return RegionContents()
    try:
        container = Container.read(project.source(where.layer1).read_bytes())
    except (MwlError, OSError):
        return RegionContents()
    return container_animation(container)


@dataclass(frozen=True)
class ConvertedLevel:
    """A container as Import .mwl brings it in."""

    container: Container
    #: The settings byte Lunar Magic kept in the region, for the level the
    #: file is imported as; ``None`` where the file carried none.
    setting: int | None = None
    #: What did not convert as Lunar Magic's cartridge runs it.
    notes: tuple[str, ...] = ()
    #: The graphics files its frames read.
    files: frozenset[int] = frozenset()
    #: Whether a trigger only a hack's own code sets is used.
    needs_hack_code: bool = False

    @property
    def animated(self) -> bool:
        held = container_animation(self.container).animation
        return held is not None or bool(self.setting)


def convert_container(container: Container) -> ConvertedLevel:
    """``container`` as Import .mwl brings it in: a table Lunar Magic wrote
    converted into this project's form, every frame resolved against the
    level's own bypass row -- AN2 the file frames at ``$AD00`` read, LG4 the
    one a level with no AN2 leaves at the buffer's head -- and the row's
    AN2 word taken out, which on this cartridge would replace the game's own
    animated tiles. A container already in this project's form, or one whose
    region holds nothing of Lunar Magic's, comes in with its row as it is:
    its AN2 word is the level's own animated-tiles file."""
    try:
        held = container_animation(container)
    except LevelAnimationsError as error:
        return ConvertedLevel(
            container, notes=(f"its animations cannot be read: {error}",)
        )
    if len(container.regions) > EXANIMATION and tools.is_ours(
        container.regions[EXANIMATION]
    ):
        table = held.animation
        return ConvertedLevel(
            container,
            files=_files_of(table),
            needs_hack_code=bool(table and tools.needs_hack_code(table)),
        )
    if held.lunar_magic is None:
        # Nothing of Lunar Magic's to convert -- a shipped container, or one
        # this editor wrote before it kept animations -- so the row's AN2
        # word is the level's own animated-tiles file, and stays.
        out = container
        if len(out.regions) > EXANIMATION:
            out = with_animation(out, None)
        return ConvertedLevel(out)
    row = decode_row(container.graphics_row)
    out = container
    if row.an2 is not None:
        out = out.with_graphics_row(_without_an2(container.graphics_row))
    setting = int(held.lunar_magic.setting)
    table = None
    notes: tuple[str, ...] = ()
    if held.lunar_magic.table is not None:
        converted = tools.from_lunar_magic(
            held.lunar_magic.table, tools.Sources(an2=row.an2, fallback=row.lg4)
        )
        table, notes = converted.animation, converted.notes
    out = with_animation(out, table)
    return ConvertedLevel(
        out,
        setting,
        notes,
        _files_of(table),
        bool(table and tools.needs_hack_code(table)),
    )


def _without_an2(row: bytes) -> bytes:
    return encode_row(replace(decode_row(row), an2=None))


def _files_of(table: Animation | None) -> frozenset[int]:
    if table is None:
        return frozenset()
    return frozenset(
        frame.file
        for one in table.slots
        if one.reads_files
        for frame in one.frames
        if not frame.is_empty
    )


def missing_files(project: Project, files: Iterable[int]) -> tuple[int, ...]:
    """The files of ``files`` the project has not got."""
    return tuple(n for n in sorted(files) if project.graphics_format(n) is None)


# -- the build -----------------------------------------------------------------


def formats_of(project: Project) -> Callable[[int], int | None]:
    """:meth:`~shiny_mushroom.project.Project.graphics_format`, read once:
    the added files' formats and the stock files' in hand, so a question per
    slot of every level costs a lookup rather than a folder scan."""
    added = project.added_graphics_formats()
    stock = project.stock_graphics_formats()

    def format_of(number: int) -> int | None:
        if number in codec.FILE_NUMBERS:
            return stock.get(number, graphics_memory.stock_default_format(number))
        return added.get(number)

    return format_of


def frame_files(project: Project, numbers: Iterable[int]) -> dict[int, bytes]:
    """Each of ``numbers`` the project has, as frames read it: its bytes,
    a 3bpp file widened to 4bpp."""
    from shiny_mushroom.project_files import scanning_once

    out = {}
    # One reading of the graphics folders for every file, not one each.
    with scanning_once():
        format_of = formats_of(project)
        for number in sorted(set(numbers)):
            fmt = format_of(number)
            if fmt is None:
                continue
            try:
                raw = project.graphics(number)
            except (ProjectError, OSError):
                continue
            out[number] = tools.frame_source_bytes(raw, fmt in _WIDENED)
    return out


@dataclass(frozen=True)
class ProjectCompiled:
    compiled: Compiled
    #: Every problem, ``level 105: ...`` or ``the global table: ...``.
    problems: tuple[str, ...]


def _level_tables(project: Project) -> tuple[dict[int, Animation], list[str], dict]:
    tables: dict[int, Animation] = {}
    problems: list[str] = []
    containers: dict[Path, Container | None] = {}
    for level, where in sorted(project.level_map().items()):
        path = project.source(where.layer1)
        if path not in containers:
            try:
                containers[path] = Container.read(path.read_bytes())
            except (MwlError, OSError):
                containers[path] = None
        held = containers[path]
        if held is None:
            continue
        try:
            contents = container_animation(held)
        except LevelAnimationsError as error:
            problems.append(
                f"level {level:03X}: its animations cannot be read: {error}"
            )
            continue
        if not contents.converted:
            if contents.lunar_magic.table is not None:
                problems.append(
                    f"level {level:03X}: its file holds Lunar Magic's animations, "
                    "not converted: import the file again with Import .mwl to "
                    "bring them in"
                )
            continue
        if contents.animation is not None:
            tables[level] = contents.animation
    return tables, problems, containers


def compact_levels(project: Project, levels: Iterable[int]) -> frozenset[int]:
    """Which of ``levels`` the next build lays out compactly."""
    from shiny_mushroom.level_graphics import modes_from_containers

    rows = project.level_graphics()
    wanted = [level for level in levels if level in rows]
    if not wanted:
        return frozenset()
    files = {
        level: project.source(project.level_file(level).layer1) for level in wanted
    }
    modes = modes_from_containers(files)
    format_of = formats_of(project)
    return frozenset(
        level
        for level in wanted
        if makes_compact(
            decode_row(rows[level]),
            level_mode=modes.get(level, 0),
            format_of=format_of,
        )
    )


def compile_project(
    project: Project,
    compact: bool | None = None,
    held: ProjectAnimations | None = None,
) -> ProjectCompiled:
    """The cartridge form of the project's animations and every problem:
    each level's table checked (:func:`smw_tools.level_animations.check`)
    against the files the project has and whether it is compact, the global
    table too, the VBlank warning per level, then all of it compiled.
    ``compact`` is whether the cartridge lays levels out compactly at all
    (the per-level graphics); by default, whether the next build has it.
    ``held`` stands in for the project file -- what an import would write
    there, priced before it is written."""
    if held is None:
        held = project_animations(project)
    tables, problems, _ = _level_tables(project)
    if compact is None:
        from shiny_mushroom.build import features_wanted

        compact = "level-graphics" in features_wanted(project)
    compacts = compact_levels(project, tables) if compact else frozenset()
    referenced: set[int] = set()
    for table in (*tables.values(), held.global_table):
        referenced |= _files_of(table)
    files = frame_files(project, referenced)
    sizes = {number: len(data) for number, data in files.items()}
    checked: dict[int, Animation] = {}
    for level, table in tables.items():
        result = tools.check(table, sizes, level in compacts)
        checked[level] = result.animation
        problems += [f"level {level:03X}: {one}" for one in result.problems]
    global_table = None
    if held.global_table is not None:
        # The global table runs in every level: its BG2 and BG3 slots are
        # kept, and the engine runs them only while a compact level is up
        # -- or not at all on a cartridge that lays none out.
        result = tools.check(held.global_table, sizes, compact)
        global_table = result.animation
        problems += [f"the global table: {one}" for one in result.problems]
    for level, table in checked.items():
        said = tools.vblank_problem(
            table, global_table, held.settings[level], level in compacts
        )
        if said:
            problems.append(f"level {level:03X}: {said}")
    if global_table is not None:
        said = tools.vblank_problem(None, global_table, 0, False)
        if said:
            problems.append(f"the global table: {said}")
    try:
        compiled = tools.compile_animations(checked, global_table, held.settings, files)
    except LevelAnimationsError as error:
        raise ProjectError(f"the level animations cannot be packed: {error}") from error
    return ProjectCompiled(compiled, tuple(problems))


def banks_needed(project: Project) -> int:
    """How many banks the next build's level animations take."""
    return compile_project(project).compiled.bank_count


def derive(project: Project, game: Path) -> tuple[str, ...]:
    """Write the fragment, the index and the blobs into the merged tree's
    game folder ``game``, and say every problem."""
    result = compile_project(project)
    compiled = result.compiled
    folder = game / tools.FRAGMENT.parent
    folder.mkdir(parents=True, exist_ok=True)
    for stale in folder.glob("bank-*.bin"):
        stale.unlink()
    for path, data in (
        (game / tools.INDEX, compiled.index),
        *(
            (game / tools.BANK_BLOB.format(n), blob)
            for n, blob in enumerate(compiled.banks)
        ),
    ):
        path.unlink(missing_ok=True)
        path.write_bytes(data)
    fragment = game / tools.FRAGMENT
    fragment.unlink(missing_ok=True)
    fragment.write_text(compiled.fragment(), encoding="utf-8", newline="\n")
    return result.problems


def needed_features(converted: ConvertedLevel) -> tuple[str, ...]:
    """What a converted file asks of the cartridge."""
    return (FEATURE,) if converted.animated else ()


def settings_with(
    value: ProjectAnimations, settings: Mapping[int, int]
) -> ProjectAnimations:
    for level, setting in settings.items():
        value = value.with_setting(level, setting)
    return value
