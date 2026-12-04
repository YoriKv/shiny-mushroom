"""The animations part of Import from ROM: a Lunar Magic hack's global
ExAnimation table and every level's settings byte, into the project file
(:data:`smw_tools.level_animations.PROJECT_FILE`).

The rules, the plan's and nowhere else:

- **The global table** comes in converted (:func:`smw_tools.level_animations.
  from_lunar_magic`): its alternate-file slots read the hack's alternate
  files, which the graphics half lands as ``GFX060``-``GFX063``, and a frame
  in work RAM reads ``GFX33``; the global table has no AN2 of its own, so a
  frame past ``$AD00`` uploads nothing and is said. A project already holding
  a different global table is a **conflict**.
- **The settings bytes** come in for all 512 levels: ``PTLG----``, the
  stock flashing colour, the stock tile animations, the level table and the
  global table, each off where its bit is set. A level the project already
  set otherwise is a conflict.
- Conflicts are settled at once, as the graphics half's are: replace with
  the hack's, or keep the project's.
- **The levels' own tables are not here**: they are in the hack's ``.mwl``
  exports, which Import .mwl converts as it brings each level in. The
  overworld's engine is not read.

The write is :func:`apply`, which switches the feature on and grows the
cartridge as every import does; :func:`summary` is the plan in lines.
Qt-free.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from shiny_mushroom import level_animations
from shiny_mushroom.project_files import ProjectError, _capture, _restore
from smw_tools import level_animations as tools
from smw_tools.level_animations import Animation, ProjectAnimations

if TYPE_CHECKING:
    from shiny_mushroom.project import Project
    from shiny_mushroom.rom_graphics_import import HackRom


@dataclass(frozen=True)
class AnimationsPlan:
    """What the animations part would write."""

    #: What lands: the project file as it would be.
    result: ProjectAnimations
    #: The hack's own, converted.
    global_table: Animation | None
    settings: bytes
    #: What the project already held.
    current: ProjectAnimations
    replace: bool
    #: Levels whose settings byte the project already set otherwise.
    conflicting_levels: tuple[int, ...] = ()
    #: Whether the project holds a different global table.
    global_conflict: bool = False
    notes: tuple[str, ...] = ()
    #: Features the write switches on.
    features: tuple[str, ...] = ()
    #: The graphics files the global table reads.
    files: frozenset[int] = frozenset()
    #: The banks the animations compile to with this written, and -- where
    #: no cartridge holds them beside the rest -- why, in words.
    banks: int = 1
    refused: str = ""

    @property
    def fits(self) -> bool:
        return not self.refused

    @property
    def conflicts(self) -> int:
        return len(self.conflicting_levels) + int(self.global_conflict)

    @property
    def nothing_to_do(self) -> bool:
        return self.result == self.current and not self.features


def plan(
    project: Project,
    hack: HackRom,
    replace: bool = False,
    graphics_banks: int | None = None,
) -> AnimationsPlan | None:
    """The animations part for ``hack``, or ``None`` for a hack whose ROM
    has no ExAnimation engine. Priced up front: the banks the animations
    would compile to, and the cartridge every growable run then needs
    (:meth:`~shiny_mushroom.project.Project.cartridge_needed`, over
    ``graphics_banks`` where the graphics half changes that count) -- a
    cartridge past the largest is :attr:`AnimationsPlan.refused`."""
    engine = hack.animations
    if engine is None:
        return None
    current = level_animations.project_animations(project)
    notes: list[str] = []
    global_table = None
    if engine.global_table is not None:
        converted = tools.from_lunar_magic(engine.global_table)
        global_table = converted.animation
        notes += [f"the global table, {one}" for one in converted.notes]
    settings = bytes(one & 0xF0 for one in engine.settings)
    out = bytearray(current.settings)
    conflicting = []
    for level, theirs in enumerate(settings):
        ours = current.settings[level]
        if ours == theirs:
            continue
        if ours and not replace:
            conflicting.append(level)
            continue
        if ours:
            conflicting.append(level)
        out[level] = theirs
    held = current.global_table
    global_conflict = (
        held is not None and global_table is not None and held != global_table
    )
    landing_global = (
        held if (global_conflict and not replace) else (global_table or held)
    )
    result = ProjectAnimations(bytes(out), landing_global)
    wanted = (
        ()
        if level_animations.FEATURE in project.feature_state
        else ((level_animations.FEATURE,) if not result.is_empty else ())
    )
    if any(
        one.trigger.needs_hack_code
        for one in (global_table.slots if global_table else ())
    ):
        notes.append("the global table waits on triggers only the hack's own code sets")
    files = frozenset(
        frame.file
        for one in (global_table.slots if global_table else ())
        if one.reads_files
        for frame in one.frames
        if not frame.is_empty
    )
    banks, refused = _priced(project, result, wanted, graphics_banks)
    return AnimationsPlan(
        banks=banks,
        refused=refused,
        result=result,
        global_table=global_table,
        settings=settings,
        current=current,
        replace=replace,
        conflicting_levels=tuple(conflicting),
        global_conflict=global_conflict,
        notes=tuple(notes),
        features=wanted,
        files=files,
    )


def _priced(
    project: Project,
    result: ProjectAnimations,
    features: tuple[str, ...],
    graphics_banks: int | None,
) -> tuple[int, str]:
    """The banks ``result`` compiles to beside every level's table, and why
    no cartridge would hold them, or ``""``."""
    try:
        banks = level_animations.compile_project(
            project, held=result
        ).compiled.bank_count
    except ProjectError as error:
        return 1, str(error)
    try:
        project.cartridge_needed(
            features=(*project.feature_state, *features),
            graphics_banks=graphics_banks,
            animation_banks=banks,
        )
    except ProjectError as error:
        return banks, str(error)
    return banks, ""


def apply(project: Project, planned: AnimationsPlan) -> Project:
    """Write ``planned`` and hand back the project that builds it: the
    feature switched on, the project file written, the cartridge grown to
    hold the animations' banks. Every path is captured first and put back
    on any failure."""
    from shiny_mushroom import features as switches
    from shiny_mushroom.project import PROJECT_FILE

    path = project.overlaid(project.base / tools.PROJECT_FILE)
    held = _capture([path, project.root / PROJECT_FILE])
    if not planned.fits:
        raise ProjectError(f"the animations cannot be held: {planned.refused}")
    try:
        for feature_id in planned.features:
            project = switches.enable(project, feature_id).project
        level_animations.save_project_animations(project, planned.result)
        project = project.grown_for()
    except BaseException:
        _restore(held)
        raise
    return project


def summary(planned: AnimationsPlan) -> list[str]:
    """The plan in lines a person reads before saying yes."""
    lines = []
    table = planned.global_table
    if table is None:
        lines.append("No global animations.")
    else:
        lines.append(f"A global table of {len(table.slots)} animations.")
    changed = sum(
        1
        for level in range(tools.LEVELS)
        if planned.result.settings[level] != planned.current.settings[level]
    )
    set_levels = sum(1 for one in planned.settings if one)
    if set_levels:
        lines.append(
            f"Animation settings on {set_levels} levels; {changed} change here."
        )
    if planned.conflicts:
        verb = "replaced" if planned.replace else "kept as the project has them"
        parts = []
        if planned.conflicting_levels:
            parts.append(f"{len(planned.conflicting_levels)} levels' settings")
        if planned.global_conflict:
            parts.append("the global table")
        lines.append(f"{' and '.join(parts).capitalize()} differ: {verb}.")
    if planned.features:
        lines.append("Level animations are switched on.")
    lines += [note[:1].upper() + note[1:] + "." for note in planned.notes]
    return lines
