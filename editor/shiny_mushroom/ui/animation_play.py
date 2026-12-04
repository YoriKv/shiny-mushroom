"""The level's animations played on the canvas: a timer at 60 frames a
second stepping :class:`~shiny_mushroom.animation_preview.Preview` over the
window's capture, and only the blocks a frame's uploads touched drawn again.

What the window lends it is narrow: the capture, the project, the layer
toggles, and its :class:`~shiny_mushroom.ui.picture.Picture` and canvas. The
window draws from :attr:`LevelAnimations.snapshot` while it plays -- the
capture with its memories animated -- so a redraw for any other reason draws
the same frame.

**What a frame costs.** A frame whose uploads change nothing is the engine's
run alone; one that moves tiles or colours repaints the blocks drawing them
(:class:`~shiny_mushroom.animation_preview.BlockUses`) and composes the
picture again; a moved backdrop, or Layer 3's tiles or colours while Layer 3
is shown, draws the level whole. :attr:`LevelAnimations.cost` is the running
mean, in milliseconds.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import replace
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, QTimer, Signal

from shiny_mushroom import animation_preview as model
from shiny_mushroom import level_animations
from shiny_mushroom import stock_animations as stock
from shiny_mushroom.level import block_runs
from shiny_mushroom.palettes import BLOB as PALETTE_BLOB
from smw_tools import level_animations as tools
from smw_tools.level_animations import Animation, Triggers

if TYPE_CHECKING:
    from shiny_mushroom.level_snapshot import LevelSnapshot
    from shiny_mushroom.project import Project
    from shiny_mushroom.ui.picture import Picture

#: The fields of a capture the blocks' tiles are looked up through: while
#: none of them moves, which block draws which tile has not either.
_LAYOUT = (
    "map16_low", "map16_high", "map16_defs", "layer2_low", "layer2_high",
    "layer2_defs", "custom_defs", "custom_pages", "pipe_definitions",
    "layer2_background", "screen_mode", "height", "header",
)  # fmt: skip


def tables_for(
    project: Project | None, level: int, own: Animation | None = None
) -> model.Tables:
    """What a preview of ``level`` animates in ``project``: the level's
    table (``own`` where an editor holds one not yet saved), the global
    table, the settings byte, every file a frame names and the flashing
    colours; only the game's own animations without the feature."""
    if project is None:
        return model.Tables(feature=False)
    feature = level_animations.FEATURE in project.features
    held = level_animations.project_animations(project)
    if own is None:
        own = level_animation_or_none(project, level)
    numbers = {
        frame.file
        for table in (own, held.global_table)
        if table is not None
        for one in table.slots
        if one.reads_files
        for frame in one.frames
        if not frame.is_empty
    }
    blob = project.source(project.base / PALETTE_BLOB)
    try:
        flashing = stock.flashing_of(blob.read_bytes() if blob.is_file() else None)
    except OSError:
        flashing = stock.FLASHING
    return model.Tables(
        own,
        held.global_table,
        held.settings[level & 0x1FF],
        level_animations.frame_files(project, numbers),
        flashing,
        feature,
    )


def level_animation_or_none(project: Project, level: int) -> Animation | None:
    try:
        return level_animations.level_animation(project, level).animation
    except tools.LevelAnimationsError:
        return None


class LevelAnimations(QObject):
    """The canvas's animation: playing or not, over one capture."""

    #: After each frame drawn: the frame counter and the frames played.
    stepped = Signal(int, int)
    #: The tables or their problems moved.
    tables_changed = Signal()

    def __init__(
        self,
        capture: Callable[[], LevelSnapshot | None],
        project: Callable[[], Project | None],
        layers: Callable[[], dict[str, bool]],
        picture: Picture,
        shown: Callable[[], bool],
        compose: Callable[[], None],
        redraw: Callable[[], None],
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._capture, self._project, self._layers = capture, project, layers
        self._picture, self._shown = picture, shown
        self._compose, self._redraw = compose, redraw
        self._timer = QTimer(self)
        self._timer.setInterval(1000 // model.FRAME_RATE)
        self._timer.timeout.connect(self.tick)
        self.preview: model.Preview | None = None
        self._uses: model.BlockUses | None = None
        self._uses_of: tuple | None = None
        self._own: Animation | None = None
        self._own_level: int | None = None
        self._triggers: Triggers | None = None
        self._spent = 0.0
        self._drawn = 0
        self._stale = False

    # -- the switch ------------------------------------------------------------

    @property
    def playing(self) -> bool:
        return self._timer.isActive()

    def set_playing(self, on: bool) -> None:
        if on == self.playing:
            return
        if on:
            if self.preview is None:
                self._start()
            self._timer.start()
            return
        self._timer.stop()
        # The level as captured again, not the frame it stopped on.
        self.preview = None
        self._redraw()

    @property
    def snapshot(self) -> LevelSnapshot | None:
        """What the picture is drawn from: the capture animated while this
        plays, the capture otherwise."""
        if self.preview is not None:
            return self.preview.snapshot
        return self._capture()

    @property
    def cost(self) -> float:
        """The mean milliseconds a frame has cost."""
        return 1000 * self._spent / self._drawn if self._drawn else 0.0

    # -- what it animates ------------------------------------------------------

    def capture_changed(self) -> None:
        """The window's capture moved: start again from it, the triggers
        kept, and draw the whole level on the next frame."""
        if self.preview is None:
            return
        self._start()
        self._stale = True

    def use_level_table(self, level: int, table: Animation | None) -> None:
        """Animate ``table`` as ``level``'s own, unsaved, from the next
        run; ``None`` goes back to the project's."""
        self._own, self._own_level = table, level
        if self.preview is not None:
            self.preview.use_tables(self._tables())
            self.tables_changed.emit()

    def project_changed(self) -> None:
        """The project's tables or files may have moved."""
        if self.preview is not None:
            self.preview.use_tables(self._tables())
            self.tables_changed.emit()

    def set_triggers(self, triggers: Triggers) -> None:
        self._triggers = triggers
        if self.preview is not None:
            self.preview.triggers = replace(triggers, one_shot=0)

    def fire(self, bit: int) -> None:
        if self.preview is not None:
            self.preview.pending_one_shot |= 1 << bit

    def restart(self) -> None:
        if self.preview is not None:
            self._start()
            self._stale = True

    def _level(self) -> int | None:
        capture = self._capture()
        return None if capture is None else capture.level

    def _tables(self) -> model.Tables:
        level = self._level() or 0
        own = self._own if self._own_level == level else None
        return tables_for(self._project(), level, own)

    def _start(self) -> None:
        capture = self._capture()
        if capture is None:
            self.preview = None
            return
        self.preview = model.Preview(capture, self._tables())
        if self._triggers is not None:
            self.preview.triggers = replace(
                self._triggers,
                manual=self.preview.triggers.manual,
                custom=self.preview.triggers.custom,
            )
        self.tables_changed.emit()

    # -- a frame ---------------------------------------------------------------

    def _block_uses(self, capture: LevelSnapshot) -> model.BlockUses:
        key = tuple(getattr(capture, name) for name in _LAYOUT)
        layers = self._layers()
        key += (layers["layer1"], layers["layer2"])
        if self._uses is None or self._uses_of != key:
            self._uses = model.BlockUses(
                capture, layer1=layers["layer1"], layer2=layers["layer2"]
            )
            self._uses_of = key
        return self._uses

    def tick(self) -> None:
        """One frame of the game: stepped, and what it touched drawn."""
        preview, capture = self.preview, self._capture()
        if preview is None or capture is None:
            return
        if not self._shown():
            # Another mode has the canvas; the level waits where it is.
            return
        began = time.perf_counter()
        touched = preview.advance()
        layers = self._layers()
        whole = self._stale or touched.backdrop
        if layers["layer3"] and capture.layer3_setting:
            whole = (
                whole
                or touched.layer3
                or any(n < model.LAYER3_COLOURS for n in touched.colours)
            )
        if whole:
            self._stale = False
            self._redraw()
        else:
            blocks = self._block_uses(capture).blocks(touched)
            if blocks:
                self._picture.repaint(
                    block_runs(preview.snapshot, sorted(blocks), **layers)
                )
            if blocks or touched.sprites:
                self._compose()
        self._spent += time.perf_counter() - began
        self._drawn += 1
        self.stepped.emit(preview.counter, preview.frames)

    def triggers_used(self) -> frozenset[int]:
        if self.preview is None:
            return frozenset()
        tables = self.preview.tables
        return tools.triggers_used((tables.level, tables.global_table))
