"""The geometry every painted grid in the editor shares.

Several widgets draw a rectangle of equal cells from one pre-rendered image
-- the graphics window's tile sheet (:mod:`~shiny_mushroom.ui.tile_sheet`),
the Map16 editor's VRAM picker (:mod:`~shiny_mushroom.ui.cell_grid`) and
every palette (:mod:`~shiny_mushroom.ui.palette_grid`) -- and each of them
needs the same two halves:

**The zoom.** A picture magnified by a whole multiple of its own pixels is as
large as its own pixels, so it sizes itself rather than being sized by the
scroll area around it, and every change of zoom has to say so. That is
:class:`ZoomedPicture`: hold the zoom, refuse one below 1, take the size the
hint now asks for, repaint.

**Whole in physical pixels.** The zoom the picker offers is what the reader
asks for; what the picture is drawn at is that zoom made whole on the screen's
own pixels (:class:`~shiny_mushroom.ui.device_pixels.Magnification`) -- "2x"
on a 150% screen is three physical pixels a source pixel, where two logical
ones would be drawn as uneven columns. :class:`ZoomedPicture` holds that
:attr:`~ZoomedPicture.magnification`, re-fits when the screen's ratio changes,
draws the picture through it (:meth:`~ZoomedPicture.draw_picture`) and maps a
point back through its exact inverse (:meth:`~ZoomedPicture.source_pixel`).

**The rows and columns.** Which cell a point is over, where a cell is drawn,
which cell an arrow key moves to, the region a set of cells makes, and how
large the whole grid comes out -- one arithmetic over a column count, a cell
side and how many cells there are, and in physical pixels for what is drawn on
the cells' edges. That is :class:`ZoomedGrid`.

A subclass keeps what is actually its own: what it paints, and what a click
on it means. The widget owns no model in either case
([`architecture`](../../../docs/editor/architecture.md)).
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from typing import ClassVar

from PySide6.QtCore import QPoint, QPointF, QRect, QSize, Qt
from PySide6.QtGui import QImage, QPainter, QRegion
from PySide6.QtWidgets import QSizePolicy, QWidget

from shiny_mushroom.ui.device_pixels import (
    Magnification,
    ScreenRatio,
    draw_magnified,
    logical_rect,
    physical_pixels,
)
from shiny_mushroom.ui.hatching import HATCH_STEP, hatch


class ZoomedPicture(ScreenRatio, QWidget):
    """A picture drawn at a whole multiple of its own pixels, sized by itself.

    A subclass answers :meth:`sizeHint` with how large it is at the zoom it is
    at; everything else -- the minimum, the resize on a change, the refusal of
    a zoom below 1 -- follows from that.

    The zoom lands on whole **physical** pixels (:attr:`magnification`), and
    a subclass draws and hit-tests through it: :meth:`draw_picture`,
    :meth:`physical`, :meth:`source_pixel`. A widget whose "zoom" is not a
    picture's pixels at all -- a swatch grid sized in widget pixels, a column
    of captioned sheets laid out in them -- says :attr:`pixel_exact` is
    false, and its magnification is the zoom itself in logical pixels, as it
    always was.
    """

    #: Whether the zoom is made whole in physical pixels. A subclass whose
    #: cells are widget furniture rather than a picture's pixels turns it off.
    pixel_exact: ClassVar[bool] = True

    def __init__(self, zoom: int = 1, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._zoom = zoom
        self._magnification = self._land(zoom)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    @property
    def zoom(self) -> int:
        """The rung the picker shows -- what the reader asked for."""
        return self._zoom

    @property
    def magnification(self) -> Magnification:
        """What :attr:`zoom` lands on, on this screen."""
        return self._magnification

    @property
    def logical_zoom(self) -> float:
        """Logical pixels per source pixel, as the picture is drawn -- what a
        scroll anchor measures by. :attr:`zoom` itself on an unscaled screen."""
        return self._magnification.logical

    def set_zoom(self, zoom: int) -> None:
        """Magnify by ``zoom``, a whole multiple of the picture's own pixels."""
        if zoom < 1:
            raise ValueError(f"a zoom is a positive whole number, not {zoom}")
        self._zoom = zoom
        self._refit()

    def _land(self, zoom: int) -> Magnification:
        if self.pixel_exact:
            return Magnification.of(zoom, self.device_ratio)
        return Magnification(zoom, 1, 1.0)

    def _refit(self) -> None:
        self._magnification = self._land(self._zoom)
        self._resized()

    # -- drawing and hit-testing through the magnification --------------------

    def source_pixel(self, logical: float) -> int:
        """The source pixel drawn under logical position ``logical`` along
        one axis -- **the** hit-test, the exact inverse of
        :meth:`draw_picture`. Negative left of or above the picture."""
        return self._magnification.pixel(logical)

    def physical(self, pixels: int) -> int:
        """Where source pixel ``pixels`` begins, in physical pixels -- where
        a line on that edge is drawn under :meth:`physical_painting`."""
        return self._magnification.edge(pixels)

    def logical_span(self, pixels: int) -> int:
        """How many logical pixels ``pixels`` source pixels are drawn in."""
        return self._magnification.extent(pixels)

    def draw_picture(
        self, painter: QPainter, image: QImage, origin: QPoint | None = None
    ) -> None:
        """Draw ``image`` with every pixel on exactly the magnification's
        physical pixels, its corner at ``origin`` (logical pixels, each a
        whole physical pixel on any screen this is exact on)."""
        physical = None
        if origin is not None:
            ratio = self._magnification.ratio
            physical = QPoint(round(origin.x() * ratio), round(origin.y() * ratio))
        draw_magnified(painter, self._magnification, image, origin=physical)

    @contextmanager
    def physical_painting(self, painter: QPainter) -> Iterator[None]:
        """Draw in physical pixels for the block: a whole coordinate is a
        whole physical pixel, and a pen one wide is one physical pixel wide --
        what a line on the picture's edges needs to land on them."""
        with physical_pixels(painter, self._magnification.ratio):
            yield

    def _resized(self) -> None:
        """Take the size the hint now asks for.

        Inside a scroll area that does not resize its widget, the widget's own
        size is what scrolls -- and such an area sizes a child once, at
        ``setWidget``, so a picture that only announced a new hint would stay
        the size it was handed empty.
        """
        self.updateGeometry()
        self.resize(self.sizeHint())
        self.update()

    def minimumSizeHint(self) -> QSize:  # noqa: N802 - Qt override
        return self.sizeHint()


class ZoomedGrid(ZoomedPicture):
    """``columns`` cells of ``cell`` source pixels a row, magnified ``zoom``.

    ``gutter`` is room left at the left of every row -- a palette's row
    numbers -- and is in widget pixels, the zoom being the picture's rather
    than the furniture's. How many cells there are is :attr:`count`, which a
    subclass sets as it takes an image.
    """

    def __init__(
        self,
        columns: int = 1,
        cell: int = 1,
        *,
        zoom: int = 1,
        gutter: int = 0,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(zoom, parent)
        self._columns = max(1, columns)
        self._cell = cell
        self._gutter = gutter
        self._count = 0

    @property
    def columns(self) -> int:
        return self._columns

    @property
    def count(self) -> int:
        """How many cells are on offer."""
        return self._count

    @property
    def rows(self) -> int:
        """How many rows those cells make, the last one part-full."""
        return -(-self._count // self._columns)

    @property
    def cell(self) -> int:
        """A cell's side in source pixels."""
        return self._cell

    @property
    def scale(self) -> int:
        """A cell's side in widget pixels, where the grid is not
        :attr:`~ZoomedPicture.pixel_exact` -- a swatch, sized in them. A
        picture's cells are a whole number of *physical* pixels instead, and
        are measured by :meth:`device_rect_of`."""
        return self._cell * self._zoom

    def cell_at(self, point: QPoint | QPointF) -> tuple[int, int]:
        """The column and row ``point`` (widget pixels) is over, unbounded --
        negative left of or above the grid. Through :meth:`source_pixel`, the
        exact inverse of the draw, so a point on a scaled screen names the
        cell drawn under it rather than the one beside it."""
        column = self.source_pixel(point.x() - self._gutter) // self._cell
        row = self.source_pixel(point.y()) // self._cell
        return column, row

    def index_at(self, point: QPoint | QPointF) -> int:
        """Which cell ``point`` (widget pixels) is over, or ``-1``."""
        column, row = self.cell_at(point)
        if column < 0 or row < 0 or column >= self._columns:
            return -1
        index = row * self._columns + column
        return index if index < self._count else -1

    def device_rect_of(self, index: int) -> QRect:
        """Where cell ``index`` is drawn, in **physical** pixels -- what a
        ring or an outline on its edges is drawn on, under
        :meth:`~ZoomedPicture.physical_painting`."""
        row, column = divmod(index, self._columns)
        left = self.physical(column * self._cell)
        top = self.physical(row * self._cell)
        gutter = round(self._gutter * self._magnification.ratio)
        return QRect(
            gutter + left,
            top,
            self.physical((column + 1) * self._cell) - left,
            self.physical((row + 1) * self._cell) - top,
        )

    def rect_of(self, index: int) -> QRect:
        """The widget pixels cell ``index`` is drawn over -- every logical
        pixel it reaches into, which is the cell itself on an unscaled
        screen."""
        return logical_rect(self._magnification, self.device_rect_of(index))

    def device_region_of(self, indices: Iterable[int]) -> QRegion:
        """The cells ``indices`` name, as one region in physical pixels --
        what a mark over a set of cells is drawn through in a single pass, so
        its hatch runs on across a run of them rather than restarting at each.
        An index off the grid names no cell and adds nothing."""
        region = QRegion()
        for index in indices:
            if 0 <= index < self._count:
                region = region.united(self.device_rect_of(index))
        return region

    def region_of(self, indices: Iterable[int]) -> QRegion:
        """The same cells in widget pixels -- what a repaint asks about."""
        region = QRegion()
        for index in indices:
            if 0 <= index < self._count:
                region = region.united(self.rect_of(index))
        return region

    def hatch_cells(self, painter: QPainter, indices: Iterable[int]) -> None:
        """Rule the cells ``indices`` name with the *not yours to change*
        hatch, in one pass and on their physical edges: the diagonals run on
        across a run of cells, stay one physical pixel wide, and keep the
        spacing they have on an unscaled screen."""
        region = self.device_region_of(indices)
        if region.isEmpty():
            return
        step = max(2, round(HATCH_STEP * self._magnification.ratio))
        with self.physical_painting(painter):
            hatch(painter, region, step)

    def arrow_step(self, key: int) -> int | None:
        """How far an arrow ``key`` moves along the cells -- one sideways, a
        row up or down -- or ``None`` for any other key."""
        return {
            Qt.Key.Key_Left: -1,
            Qt.Key.Key_Right: 1,
            Qt.Key.Key_Up: -self._columns,
            Qt.Key.Key_Down: self._columns,
        }.get(key)

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt override
        return QSize(
            self._gutter + self.logical_span(self._columns * self._cell),
            self.logical_span(self.rows * self._cell),
        )


__all__ = ["ZoomedGrid", "ZoomedPicture"]
