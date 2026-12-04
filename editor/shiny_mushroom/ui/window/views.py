"""Where a level opens: where it was last looked at, or framed whole.

The window's half of :mod:`shiny_mushroom.ui.level_views`. A level arriving on
the canvas is opened at its remembered view, clamped to the picture it now
has, or -- never looked at -- zoomed out to show the whole of it. A jump that
names a place keeps the say over the centre: the trail's Back and Forward, a
search result, a followed screen exit all centre the view after this has set
it, and a level opened by one of them for the first time keeps the zoom in
hand rather than being framed, so the place it names stays legible.

A view is noted when the level is left -- another level asked for, the canvas
handed to another mode, the cartridge closed or switched, the window closed --
the same moments the trail notes its own place.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPoint

from shiny_mushroom.ui.level_views import (
    View,
    clamped,
    framing,
    load_view,
    owner_of,
    save_view,
)
from shiny_mushroom.ui.window.loading import LEVEL_ZOOM

__all__ = ["LevelViews"]


class LevelViews:
    """:class:`~shiny_mushroom.ui.main_window.MainWindow`'s remembered-view
    half."""

    def _view_owner(self) -> str | None:
        """Whose views these are: the open project's, or the cartridge's when
        one is open without a project."""
        path: Path | None = (
            self._project.root if self._project is not None else self._path
        )
        return None if path is None else owner_of(path)

    def _jump_waiting_for(self, level: int) -> bool:
        """Whether the load of ``level`` was asked for by something that names
        a place in it, and will centre the view there once it lands."""
        going, pending, arriving = self._going_to, self._pending, self._arriving_at
        return (
            (going is not None and going.level == level)
            or (pending is not None and pending.level == level)
            or (arriving is not None and arriving[0] == level)
        )

    def _open_view(self, level: int) -> None:
        """Put the view of the level just arrived where it belongs.

        Its remembered view, clamped to its picture. Without one: framed whole
        (:func:`~shiny_mushroom.ui.level_views.framing`) -- unless a jump is
        waiting to centre it, or the view is not on screen and so has no size
        to fit anything to, where the zoom in hand is kept below
        :data:`~shiny_mushroom.ui.window.loading.LEVEL_ZOOM`.
        """
        owner = self._view_owner()
        self._viewing = None if owner is None else (owner, level)
        image = self.canvas.image
        width, height = image.width(), image.height()
        stored = None if owner is None else load_view(owner, level)
        if stored is not None:
            view = clamped(stored, width, height)
        elif self._jump_waiting_for(level) or not self.view.isVisible():
            self.view.set_zoom(min(self.canvas.zoom, LEVEL_ZOOM))
            return
        else:
            viewport = self.view.viewport()
            spawn = self._snapshot.spawn if self._snapshot is not None else None
            view = framing(
                width,
                height,
                (viewport.width(), viewport.height()),
                LEVEL_ZOOM,
                (width // 2, height // 2) if spawn is None else (spawn.x, spawn.y),
                viewport.devicePixelRatioF(),
            )
        self.view.set_zoom(view.zoom)
        self.view.center_on(QPoint(view.x, view.y))

    def _remember_view(self) -> None:
        """Keep the view of the level on the canvas, under the owner it was
        opened for -- which a project switch has already replaced by the time
        the outgoing level is put down."""
        if (
            self._viewing is None
            or self._snapshot is None
            or not self._level_has_the_canvas
        ):
            return
        owner, level = self._viewing
        if self._snapshot.level != level:
            return
        middle = self.view.looking_at
        save_view(owner, level, View(self.canvas.zoom, middle.x(), middle.y()))

    def _restore_level_zoom(self) -> None:
        """Put the level's own zoom back as the canvas returns to it from a
        mode that zoomed it as well; the caller restores the middle."""
        if self._viewing is None:
            return
        stored = load_view(*self._viewing)
        if stored is not None:
            self.view.set_zoom(clamped(stored, 1, 1).zoom)
