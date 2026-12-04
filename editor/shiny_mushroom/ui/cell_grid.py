"""A grid of same-sized cells painted from one image, with a selection ringed.

The Map16 editor's VRAM picker -- the 1024 8x8 tiles of a level's VRAM under
the attributes in hand -- is a rectangle painted from a pre-rendered image,
magnified whole rather than a widget per cell, with the panels' two-tone
ring on the selection -- one cell, or the rectangle of them a right drag
grabbed -- and a see-through hatch over the cells a caller says are spoken
for -- a level's animated tiles, which the VRAM holds but no file gives.
Painted for :mod:`shiny_mushroom.ui.palette_grid`'s reason: an item view's
column count follows its width, and sixteen a row is the sheet's shape
rather than the window's.

The widget owns no model. It is handed the image and the marks and hands
back the index that was clicked.
"""

from __future__ import annotations

from collections.abc import Collection

from PySide6.QtCore import QPoint, QPointF, QRect, Qt, Signal
from PySide6.QtGui import QImage, QKeyEvent, QMouseEvent, QPainter, QPaintEvent
from PySide6.QtWidgets import QWidget

from shiny_mushroom.tile_clipboard import GridStamp
from shiny_mushroom.ui.gestures import RightGrab, grab_stamp
from shiny_mushroom.ui.marks import PLACING_COLOR
from shiny_mushroom.ui.ring import draw_ring
from shiny_mushroom.ui.zoomed_grid import ZoomedGrid


class CellGrid(ZoomedGrid):
    """``columns`` cells of ``cell`` source pixels a row, magnified ``zoom``
    times, painted from the image :meth:`set_image` was last handed."""

    #: The selection moved by hand: the new index.
    picked = Signal(int)

    #: A right press was released without travelling: the index under it.
    #: The owner treats it exactly as a left click's pick.
    right_picked = Signal(int)

    #: A right drag grabbed a rectangle of the grid: ``(dx, dy, index)``
    #: entries relative to its top-left cell, and its width and height in
    #: cells -- the same contract :class:`~shiny_mushroom.ui.lists.TileGrid`
    #: keeps, so a palette built on either grid grabs stamps the same way,
    #: the one-cell degrade to :attr:`right_picked` included.
    region_grabbed = Signal(list, int, int)

    def __init__(self, columns: int, cell: int, parent: QWidget | None = None) -> None:
        super().__init__(columns, cell, parent=parent)
        self._image = QImage()
        self._spoken_for: frozenset[int] = frozenset()
        self._selected = -1
        #: The selection's size in cells: one by one for a picked cell, the
        #: region's for a grabbed one. :attr:`_selected` is its top-left.
        self._extent = (1, 1)
        #: The right button's press and travel. The box it draws is whole
        #: cells, exactly as the selection ring is: a grab is of cells, so
        #: nothing between two of them is worth showing.
        self._grab = RightGrab()
        #: Where the right press landed, as Qt reported it: the pick a press
        #: that never travels makes is aimed from here, fractions and all.
        self._grab_at = QPointF()
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    # -- what is shown --------------------------------------------------------

    def set_image(
        self, image: QImage, count: int, *, spoken_for: Collection[int] = ()
    ) -> None:
        """Show ``image`` -- ``count`` cells of it, laid out as this grid is --
        ruling ``spoken_for`` ones with the *not yours to change* hatch, the
        picture still readable under it."""
        self._image = image
        self._count = count
        self._spoken_for = frozenset(spoken_for)
        if self._selected >= 0 and self._selection_last() >= count:
            self._selected, self._extent = -1, (1, 1)
        self._resized()

    @property
    def spoken_for(self) -> frozenset[int]:
        return self._spoken_for

    # -- the selection --------------------------------------------------------

    @property
    def selected(self) -> int:
        """The selected cell -- the top-left one of a selected region -- or
        -1."""
        return self._selected

    @property
    def extent(self) -> tuple[int, int]:
        """The selection's width and height in cells; ``(1, 1)`` for one."""
        return self._extent

    def select(self, index: int) -> None:
        """Move the selection to one cell without announcing it -- what a
        caller pushing state does; :attr:`picked` is for a hand on the
        grid."""
        self.select_region(index, 1, 1)

    def select_region(self, index: int, width: int, height: int) -> None:
        """Select the ``width`` x ``height`` cells whose top-left is
        ``index``, without announcing it."""
        if 0 <= index < self._count:
            self._selected, self._extent = index, (max(1, width), max(1, height))
        else:
            self._selected, self._extent = -1, (1, 1)
        self.update()

    def _selection_last(self) -> int:
        """The bottom-right cell of the selection."""
        width, height = self._extent
        return self._selected + (height - 1) * self._columns + width - 1

    def _selection_rect(self, physical: bool = False) -> QRect | None:
        """The selection's cells in widget pixels -- or, ``physical``, in
        the physical ones its ring is drawn on."""
        if not 0 <= self._selected < self._count:
            return None
        measure = self.device_rect_of if physical else self.rect_of
        return measure(self._selected).united(measure(self._selection_last()))

    def _pick(self, index: int) -> None:
        if index == self._selected:
            return
        self.select(index)
        self.picked.emit(self._selected)

    # -- input ----------------------------------------------------------------

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt override
        if event.button() == Qt.MouseButton.LeftButton:
            index = self.index_at(event.position())
            if index >= 0:
                self._pick(index)
        elif event.button() == Qt.MouseButton.RightButton:
            # Tracked rather than answered: what the press turned into -- a
            # pick or a region grab -- is only visible at the release.
            self._grab.begin(event.position().toPoint())
            self._grab_at = event.position()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt override
        if self._grab.press is None:
            super().mouseMoveEvent(event)
            return
        was_dragging = self._grab.dragging
        if self._grab.move(event.position().toPoint()):
            if not was_dragging:
                # The band replaces what was held, as a box on the canvas
                # does: the ring comes off the old pick the moment the drag
                # is one. Quietly -- what is in hand is the release's to say.
                self.select(-1)
            self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt override
        if self._grab.press is None or event.button() != Qt.MouseButton.RightButton:
            super().mouseReleaseEvent(event)
            return
        ended = self._grab.end()
        assert ended is not None
        press, box = ended
        self.update()
        if box is None:
            index = self.index_at(self._grab_at)
            if index >= 0:
                self.right_picked.emit(index)
            return
        self._grab_region(box)

    def _cell_at(self, point: QPoint | QPointF) -> tuple[int, int]:
        """The column and row under ``point``, clamped into the grid, so a
        drag that ran off it reaches the edge rather than past it."""
        column, row = self.cell_at(point)
        return (
            max(0, min(column, self._columns - 1)),
            max(0, min(row, self.rows - 1)),
        )

    def _snapped_cells(self, box: QRect) -> QRect:
        """``box`` (widget pixels) as the whole cells its corners are in, in
        columns and rows, each corner clamped into the grid: a drag that ran
        off it reaches the edge rather than past it."""
        ax, ay = self._cell_at(box.topLeft())
        bx, by = self._cell_at(box.bottomRight())
        return QRect(QPoint(ax, ay), QPoint(bx, by))

    def _cells_rect(self, cells: QRect, physical: bool = False) -> QRect:
        """The columns and rows ``cells`` names, where they are drawn."""
        measure = self.device_rect_of if physical else self.rect_of
        return measure(cells.top() * self._columns + cells.left()).united(
            measure(cells.bottom() * self._columns + cells.right())
        )

    def grab_rect(self) -> QRect | None:
        """The whole cells the right drag in flight covers, in widget
        pixels, or ``None``."""
        box = self._grab.box()
        return None if box is None else self._cells_rect(self._snapped_cells(box))

    def _grab_region(self, box: QRect) -> None:
        """Every cell ``box`` (widget pixels) covers, as relative entries --
        :func:`~shiny_mushroom.ui.gestures.grab_stamp`'s spelling of the
        editor-wide rule, so the offsets and the stamp's size are measured
        over the cells the grid actually has, the short drag degrades to a
        pick, and a box off the grid grabs nothing. The corners are mapped to
        cells by :meth:`_cell_at`, the hit-test every other gesture here
        takes, so the stamp is measured in columns and rows."""
        cells = self._snapped_cells(box)

        def index_at(column: int, row: int) -> int | None:
            if not (0 <= column < self._columns and 0 <= row < self.rows):
                return None
            index = row * self._columns + column
            return index if index < self._count else None

        def pick(point: QPoint) -> None:
            index = point.y() * self._columns + point.x()
            if index < self._count:
                self.right_picked.emit(index)

        def arm(stamp: GridStamp) -> None:
            entries = [(dx, dy, index) for dx, dy, index in stamp.entries]
            # The region stays ringed: what is in hand is these cells, and
            # the grid shows all of them rather than the one last clicked.
            self.select_region(entries[0][2], stamp.width, stamp.height)
            self.region_grabbed.emit(entries, stamp.width, stamp.height)

        grab_stamp(cells, 1, index_at, pick, arm)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 - Qt override
        by = self.arrow_step(event.key())
        if by is None or self._selected < 0:
            super().keyPressEvent(event)
            return
        moved = self._selected + by
        if 0 <= moved < self._count:
            self._pick(moved)

    # -- painting -------------------------------------------------------------

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802 - Qt override
        painter = QPainter(self)
        if not self._image.isNull():
            self.draw_picture(painter, self._image)
        if self._spoken_for:
            # One region, one pass: the diagonals run on across a run of
            # cells rather than restarting at each, and the mark stays one
            # device pixel wide at every zoom.
            self.hatch_cells(painter, self._spoken_for)
        # The rings sit on the cells' edges, which on a scaled screen are
        # whole physical pixels between logical ones: drawn in those.
        with self.physical_painting(painter):
            held = self._selection_rect(physical=True)
            if held is not None:
                draw_ring(painter, held)
            box = self._grab.box()
            if box is not None:
                band = self._cells_rect(self._snapped_cells(box), physical=True)
                draw_ring(painter, band, PLACING_COLOR)


__all__ = ["CellGrid"]
