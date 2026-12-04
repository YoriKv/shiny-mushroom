"""The level's animations and the project's global ones: Level > Animations
and Project > Global Animations, and the document's half of them.

A level's table is part of its document (:attr:`shiny_mushroom.edit.Level.animation`,
its container's region 6), so Level > Animations is edited the way the
graphics row is: the dialog's OK is one undo step of the window's history,
saved with the level and rolled back by Ctrl+Z. The global table and the
settings bytes are the project file's, written on OK as Secondary Entrances
writes its tables. Either offers the ``level-animations`` feature where the
project has it off, and the cartridge grows to hold the animations' banks
when a save needs it (:meth:`~shiny_mushroom.project.Project.grown_for`).
While they play on the canvas, both feed the picture straight away.
"""

from __future__ import annotations

from shiny_mushroom import level_animations
from shiny_mushroom.hexnum import hexnum
from shiny_mushroom.level_graphics import decode as decode_row
from shiny_mushroom.mwl import EXANIMATION, Container, MwlError
from shiny_mushroom.project import ProjectError
from shiny_mushroom.ui.animations_dialog import AnimationsDialog, Sources
from smw_tools import graphics as codec
from smw_tools import level_animations as tools
from smw_tools.level_animations import Animation, LevelAnimationsError

__all__ = ["Animations", "ANIMATIONS_LABEL"]

#: The undo step a Level > Animations OK makes.
ANIMATIONS_LABEL = "Edit Animations"

#: What each dialog says it is, and points at the other and at the Level
#: Graphics dialog's animated-tiles file, which "AN2" used to stand for too.
LEVEL_INTRO = (
    "This level's own animations: up to 32 slots, each writing tiles or colours "
    "on a trigger, run after the global animations every frame. Not the "
    "animated-tiles file of Level > Graphics, which is the file the game's own "
    "coins and ? blocks animate out of; the animations every level shares are "
    "Project > Global Animations."
)
GLOBAL_INTRO = (
    "The animations every level runs, before its own (Level > Animations), and "
    "this level's settings bits. A BG2 or BG3 slot here runs only in a compact "
    "level."
)


class Animations:
    """:class:`~shiny_mushroom.ui.main_window.MainWindow`'s animations half."""

    def _level_animation_region(self, level: int) -> bytes:
        """``level``'s own animations for the document: its Layer 1
        container's region 6 as the project holds it, or empty without a
        project or a container that has one."""
        if self._project is None:
            return b""
        where = self._project.level_file(level)
        if where is None:
            return b""
        try:
            container = Container.read(self._project.source(where.layer1).read_bytes())
        except (MwlError, OSError):
            return b""
        if len(container.regions) <= EXANIMATION:
            return b""
        return bytes(container.regions[EXANIMATION])

    def _document_animation(self) -> Animation | None:
        """The document's own table, or ``None`` -- for none, and for a
        region Lunar Magic wrote and nothing converted."""
        if self._doc is None or not self._doc.animation:
            return None
        try:
            return tools.read_region(self._doc.animation).animation
        except LevelAnimationsError:
            return None

    def _animation_sources(self, beside: Animation | None) -> Sources:
        project = self._project
        format_of = level_animations.formats_of(project)
        numbers = [*codec.FILE_NUMBERS, *project.added_graphics_formats()]
        names = {
            number: f"GFX{number:02X}" if number in codec.FILE_NUMBERS
            else f"GFX{number:03X}"
            for number in numbers
            if format_of(number) is not None
        }  # fmt: skip
        held: dict[int, bytes | None] = {}

        def file_bytes(number: int) -> bytes | None:
            # Read as a frame names it, and kept: a sheet and the checks ask
            # again on every edit.
            if number not in held:
                held[number] = level_animations.frame_files(project, [number]).get(
                    number
                )
            return held[number]

        snapshot = self._snapshot
        cgram = snapshot.cgram if snapshot is not None else bytes(0x200)
        compact = bool(snapshot is not None and snapshot.compact)
        return Sources(names, file_bytes, cgram, compact, beside)

    def edit_level_animations(self) -> None:
        """Edit the open level's own animations."""
        if self._doc is None or self._snapshot is None or self._project is None:
            return
        level = self._snapshot.level
        try:
            held = (
                tools.read_region(self._doc.animation) if self._doc.animation else None
            )
        except LevelAnimationsError as error:
            self._alert(
                f"Level {hexnum(level, 3)}'s animations cannot be read: {error}"
            )
            return
        table = held.animation if held is not None else None
        unconverted = held is not None and not held.converted
        sources = self._animation_sources(
            level_animations.project_animations(self._project).global_table
        )
        converted_row: list[bytes] = []

        def convert() -> Animation | None:
            graphics = self._doc.graphics
            row = decode_row(graphics) if graphics else None
            out = tools.from_lunar_magic(
                held.lunar_magic.table,
                tools.Sources(
                    an2=None if row is None else row.an2,
                    fallback=None if row is None else row.lg4,
                ),
            )
            if row is not None and row.an2 is not None:
                converted_row.append(level_animations._without_an2(graphics))
            return out.animation

        if unconverted and held.lunar_magic.table is not None:
            sources = Sources(
                sources.files, sources.file_bytes, sources.cgram, sources.compact,
                sources.beside, unconverted=True, convert=convert,
            )  # fmt: skip
        dialog = AnimationsDialog(
            f"Level {hexnum(level, 3)} Animations",
            table or Animation(),
            sources,
            self,
            other=LEVEL_INTRO,
        )
        accepted = dialog.exec()
        result = dialog.table
        dialog.deleteLater()
        if not accepted:
            return
        if unconverted and not converted_row and result == Animation():
            return
        region = tools.region(result)
        if table is None and result.is_empty and not unconverted:
            return
        if region == self._doc.animation:
            return
        if not result.is_empty and not self._want_feature(level_animations.FEATURE):
            self._status_message(
                f"Level {hexnum(level, 3)}'s animations were left as they were: "
                "the Level animations feature is off.",
                8000,
            )
            return
        if self._doc is None:
            return
        doc = self._doc.with_animation(region)
        if converted_row:
            doc = doc.with_graphics(converted_row[-1])
        if self._commit(doc, label=ANIMATIONS_LABEL):
            self._status_message(
                f"Level {hexnum(level, 3)} has {len(result.slots)} animations "
                "(saved with the level)",
                5000,
            )
            self.animations.project_changed()

    def edit_global_animations(self) -> None:
        """Edit the project's global animations and the open level's settings
        bits, written to the project file on OK."""
        project = self._project
        if project is None:
            return
        try:
            held = level_animations.project_animations(project)
        except ProjectError as error:
            self._alert(str(error))
            return
        level = self._snapshot.level if self._snapshot is not None else 0
        dialog = AnimationsDialog(
            "Global Animations",
            held.global_table or Animation(),
            self._animation_sources(self._document_animation()),
            self,
            level=level,
            setting=held.settings[level],
            other=GLOBAL_INTRO,
        )
        accepted = dialog.exec()
        table, setting = dialog.table, dialog.setting
        dialog.deleteLater()
        if not accepted:
            return
        value = tools.ProjectAnimations(
            held.settings, None if table.is_empty else table
        ).with_setting(level, setting)
        if value == held:
            return
        if not value.is_empty and not self._want_feature(level_animations.FEATURE):
            self._status_message(
                "The global animations were left as they were: the Level "
                "animations feature is off.",
                8000,
            )
            return
        project = self._project
        try:
            level_animations.save_project_animations(project, value)
        except (OSError, ProjectError) as error:
            self._alert(f"The global animations were not saved: {error}")
            return
        self._grow_for_animations()
        self._status_message("The global animations are saved", 5000)
        self.animations.project_changed()

    def _grow_for_animations(self) -> None:
        """Grow the cartridge where the animations' banks now need it."""
        project = self._project
        if project is None or level_animations.FEATURE not in project.features:
            return
        try:
            grown = project.grown_for()
        except ProjectError as error:
            self._alert(f"The animations do not fit the cartridge: {error}")
            return
        if grown is not project:
            self._adopt_project(grown)
            self._status_message(
                f"The cartridge is now {grown.rom_size.label}, to hold the animations",
                8000,
            )

    def _animation_tables_moved(self) -> None:
        """The document's table moved -- an edit, an undo -- so the playing
        animation follows it."""
        self.animations.use_level_table(
            self._snapshot.level if self._snapshot is not None else 0,
            self._document_animation(),
        )
