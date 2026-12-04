"""A stretch of memory painted to scale: runs as rectangles along one bar.

What the memory map's bank bars and the Audio window's ARAM bars share, so the
two read as one picture: the flat ground every run that is nobody's is already
painted in, the rounding that leaves no seams and drops no run, the hit test
off the address rather than off the pixels, and the hover that names the run
under the cursor. A subclass says which runs it has, what colour one is and
what one line describes it.

Colours are derived from the palette at paint time rather than held, so a
theme switch needs nothing but the repaint Qt already sends.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from PySide6.QtCore import QRect, QSize, Signal
from PySide6.QtGui import QColor, QMouseEvent, QPainter, QPaintEvent, QPalette
from PySide6.QtWidgets import QSizePolicy, QWidget

from shiny_mushroom.ui.theme import blended

#: How tall one bar is, in device-independent pixels. Tall enough that the
#: wash and the solid inside one run read as two tones rather than as a
#: hairline, short enough that sixteen of them are a page.
BAR_HEIGHT = 26

#: The narrowest a run may be painted. The runs a hairline at any honest scale
#: would lose -- five runs of padding in bank $00, the engine's own variables
#: in ARAM -- are the point of the picture, so they get a mark wide enough to
#: have a colour.
MINIMUM_WIDTH = 3

#: How far the flat ground sits from the surface it is drawn on. Enough to be
#: a shape rather than a background, little enough that the coloured runs over
#: it are the only things with a hue.
GROUND_GREY = 0.22

#: The hues, and the one rule behind them: what you can put bytes in is green,
#: what already holds your bytes is coloured, and what is not yours is grey.
#: Chosen to hold up against both the light and the dark surface, since a bar
#: is painted on the window rather than over the game's own artwork.
BLUE = QColor(0x3D, 0x7F, 0xC8)
ORANGE = QColor(0xC2, 0x7B, 0x2E)
PURPLE = QColor(0x8E, 0x5B, 0xC4)
GREEN = QColor(0x46, 0x9E, 0x5E)


def ground(palette: QPalette) -> QColor:
    """The flat tone of everything that is not the reader's.

    Derived rather than written down: it is the *surface* seen from a little
    way off, and a literal grey that reads right against the light window is a
    smear against the dark one.
    """
    return blended(
        palette.color(QPalette.ColorRole.WindowText),
        palette.color(QPalette.ColorRole.Base),
        GROUND_GREY,
    )


class ScaleBar(QWidget):
    """Runs of one address range, painted to scale, with the run under the
    cursor pickable.

    A subclass answers :meth:`_extent`, :meth:`_spans`, :meth:`_describe` and
    :meth:`_paint_run`, and may draw over the runs in :meth:`_paint_over`.
    """

    #: A run was hovered, or ``None`` when the cursor left the bar.
    hovered = Signal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumHeight(BAR_HEIGHT)

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt override
        return QSize(480, BAR_HEIGHT)

    # -- what a subclass says --------------------------------------------------

    def _extent(self) -> int:
        """How many bytes the whole bar stands for."""
        raise NotImplementedError

    def _spans(self) -> Iterable[tuple[Any, int, int]]:
        """Every run as ``(run, start, end)``, offsets from the bar's left
        edge, in order."""
        raise NotImplementedError

    def _describe(self, run: Any) -> str:
        """One line about ``run``, for its tooltip."""
        raise NotImplementedError

    def _paint_run(
        self, painter: QPainter, run: Any, box: QRect, palette: QPalette
    ) -> None:
        """Paint ``run`` into ``box``, over the ground."""
        raise NotImplementedError

    def _paint_over(self, painter: QPainter, palette: QPalette) -> None:
        """Draw what sits over every run and under the bar's own outline."""

    # -- the bar -----------------------------------------------------------------

    def segment_at(self, x: int) -> Any:
        """Which run a point along the bar is in, or ``None``.

        Off the *address* rather than off the painted rectangles, so a run too
        narrow to have been drawn at its true width is still picked where it
        really is -- the picture rounds, and this must not.
        """
        extent = self._extent()
        at = min(int(x * extent / max(self.width(), 1)), extent - 1)
        for run, start, end in self._spans():
            if start <= at < end:
                return run
        return None

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802 - Qt override
        painter = QPainter(self)
        palette = self.palette()
        area = self.rect()
        # The flat tone first, so every run that is nobody's is already
        # painted and only the others have to be placed.
        painter.fillRect(area, ground(palette))
        for run, box in self._boxes(area):
            self._paint_run(painter, run, box, palette)
        self._paint_over(painter, palette)
        painter.setPen(ground(palette).darker(140))
        painter.drawRect(area.adjusted(0, 0, -1, -1))

    def _boxes(self, area: QRect) -> list[tuple[Any, QRect]]:
        """Every run and the rectangle it gets, in order.

        Both edges are rounded from the run's own offsets, so neighbouring
        runs share an edge exactly and the bar has no seams -- and a run that
        rounds to nothing is widened to :data:`MINIMUM_WIDTH` rather than
        dropped. Widening overlaps the next run by a pixel, which costs
        nothing: the flat tone is painted underneath everything anyway, and a
        run that needed the widening was too small to have an inside.
        """
        extent = self._extent()
        made = []
        for run, start, end in self._spans():
            left = round(start * area.width() / extent)
            right = round(end * area.width() / extent)
            width = max(right - left, MINIMUM_WIDTH)
            made.append((run, QRect(left, area.top(), width, area.height())))
        return made

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt override
        found = self.segment_at(event.position().toPoint().x())
        self.setToolTip(self._describe(found) if found is not None else "")
        self.hovered.emit(found)

    def leaveEvent(self, event) -> None:  # noqa: N802, ANN001 - Qt override
        self.hovered.emit(None)
        super().leaveEvent(event)


__all__ = [
    "BAR_HEIGHT",
    "BLUE",
    "GREEN",
    "GROUND_GREY",
    "MINIMUM_WIDTH",
    "ORANGE",
    "PURPLE",
    "ScaleBar",
    "ground",
]
