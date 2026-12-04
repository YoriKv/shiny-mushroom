"""The canvas's viewport: where you are looking at the image from.

The canvas is exactly as big as its image and knows nothing about being
scrolled; everything about *navigating* it - the scrollbars, the pan and wheel
zoom - lives here, in the scroll area that holds it. That split is the
same one the canvas already makes for the document: it paints, and something
else decides what a gesture means.

The gray around the image belongs to this widget for the same reason, but it is
**not** a dead margin: a gesture made on it is a gesture at the level, and is
handed to the canvas in the canvas's own coordinates rather than dropped. What
the surround says is "not the picture", which is a real answer - it is where a
click means nothing in particular, and where a drag begun outside the level
still begins.

Two gestures, chosen so that neither collides with editing the picture:

- **Middle-drag, or hold space and drag,** to pan -- the shared gesture of
  :class:`~shiny_mushroom.ui.panning.PanningArea`, which is where the
  button, the key, the drag and the hand on the pointer are written. What
  this view adds is the cursor the picture offers where the hand is not over
  it: an object's edge under the pointer, set by the window (:meth:`CanvasView
  .set_hover_cursor`).
- **Ctrl and the wheel** to zoom, anchored on the cursor: the image pixel under
  the pointer stays under the pointer, so zooming in on something does not also
  require finding it again afterwards. A bare wheel keeps its usual meaning and
  scrolls, which is what leaves the modifier free to mean zoom - and what the
  same key does in every browser and editor.

**Every zoom is anchored on something**, which is why they all come through here
rather than going to the canvas: the pointer when there is one, and otherwise the
middle of the viewport, so the menu, the keyboard and the zoom box leave you
looking at what you were already looking at. A zoom left to the scrollbars
anchors on the top-left corner instead, and walks the view off towards the corner
of the level a step at a time.

The one thing an anchor gives way to is an axis that comes to fit: a picture
smaller than the viewport is centered by the scroll area, and there is nothing to
scroll and nothing worth holding - all of it is visible either way.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QCursor, QMouseEvent, QWheelEvent
from PySide6.QtWidgets import QApplication, QWidget

from shiny_mushroom.ui.canvas import CANVAS_BACKGROUND, Canvas, zoom_level_after
from shiny_mushroom.ui.panning import PanningArea
from shiny_mushroom.ui.zooming import WheelSteps


class CanvasView(PanningArea):
    """A scroll area around a :class:`~shiny_mushroom.ui.canvas.Canvas`, with
    middle-drag and space-drag panning and Ctrl+wheel zoom."""

    def __init__(self, canvas: Canvas, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.canvas = canvas
        self.setWidget(canvas)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)

        # The canvas is exactly as big as its image, so what surrounds it is this
        # viewport. Painting it the canvas's own backing gray makes the two meet
        # seamlessly when the image is smaller than the window, instead of the
        # image sitting on a window-colored slab.
        viewport = self.viewport()
        viewport.setAutoFillBackground(True)
        palette = viewport.palette()
        palette.setColor(viewport.backgroundRole(), CANVAS_BACKGROUND)
        viewport.setPalette(palette)

        self._wheel = WheelSteps()
        # What the pointer says the picture is offering where it is standing --
        # an object's edge under it, and nothing otherwise. Set from outside;
        # arbitrated by the pan, because panning is the other thing that claims
        # the cursor and only this widget knows about both.
        self._hover: Qt.CursorShape | None = None

    # -- going somewhere ----------------------------------------------------

    def _middle(self) -> QPoint:
        """The middle of the viewport, in viewport coordinates."""
        viewport = self.viewport()
        return QPoint(viewport.width() // 2, viewport.height() // 2)

    def _settle(self) -> None:
        """Lay the scroll area out now rather than next time round the event
        loop.

        A picture that changes size can bring a scrollbar in or take one away,
        and until that has happened the viewport is still the one that is about
        to stop existing -- so its middle is half a scrollbar off where it is
        going to be. Asked for of this widget alone, and it is a layout rather
        than an event loop: nothing else runs.
        """
        QApplication.sendEvent(self, QEvent(QEvent.Type.LayoutRequest))

    def _pixel_under(self, at: QPoint) -> tuple[float, float]:
        """The image pixel beneath viewport point ``at``, as a fraction.

        Fractional on purpose: it is the thing an anchored zoom has to hold
        still, and rounding it to whole pixels first would let the anchor creep
        by up to a pixel per step. Measured by the zoom the picture is actually
        drawn at (:attr:`Canvas.logical_zoom`), which on a scaled screen is the
        step it was asked for made whole in physical pixels.
        """
        origin = self.canvas.pos()
        zoom = self.canvas.logical_zoom
        return ((at.x() - origin.x()) / zoom, (at.y() - origin.y()) / zoom)

    def _put(self, pixel: tuple[float, float], at: QPoint) -> None:
        """Scroll so that image ``pixel`` lies under viewport point ``at``.

        Expressed as a *move of the canvas's corner* rather than as an absolute
        scroll value, because the two are only the same while the picture
        overflows the viewport. Below that the scroll area centers the canvas
        instead, and a scroll value of zero no longer means the corner is at the
        viewport's -- which is what made an anchored zoom jump by half the
        surrounding gray the moment an axis came to fit.

        Clamped by the scrollbars themselves, so a point near an edge comes as
        close as the picture allows instead of scrolling past it, and a picture
        small enough to fit ignores the request entirely: it is already all
        visible, and where it sits is the scroll area's business.
        """
        zoom = self.canvas.logical_zoom
        for bar, want, offset, corner in (
            (self.horizontalScrollBar(), pixel[0], at.x(), lambda: self.canvas.x()),
            (self.verticalScrollBar(), pixel[1], at.y(), lambda: self.canvas.y()),
        ):
            # Where the corner would have to be, against where it is. Scrolling
            # moves the content the other way, hence the subtraction. Read one
            # axis at a time: setting either bar can add or remove the other,
            # which moves the corner again.
            bar.setValue(bar.value() + corner() - round(offset - want * zoom))

    def center_on(self, pos: QPoint) -> None:
        """Scroll so that image pixel ``pos`` is in the middle of the viewport.

        In the canvas's **image** coordinates, not its device ones, because
        everything that has somewhere to go names a block or a pixel of the
        level -- and the zoom between the two is this widget's business rather
        than the caller's.

        Settled first, because this is called with a picture that has just
        arrived: a level of a different size to the last one is a viewport of a
        different size too.
        """
        self._settle()
        self._put((pos.x(), pos.y()), self._middle())

    @property
    def looking_at(self) -> QPoint:
        """The image pixel in the middle of the viewport.

        The inverse of :meth:`center_on`, and what anything remembering *where
        you were* records: in image coordinates, so a place noted at 5x still
        means the same part of the level when it is returned to at a quarter.

        Measured from where the canvas actually sits, so a picture the scroll
        area has centered answers with the pixel that is genuinely in the middle
        rather than with the one the scrollbars imply.
        """
        x, y = self._pixel_under(self._middle())
        return QPoint(round(x), round(y))

    def pointer_pixel(self) -> QPoint | None:
        """The image pixel under the mouse pointer, for a key that acts
        where the pointer is; ``None`` off the picture.

        Asked of the pointer now rather than of the last move reported,
        which goes stale when the view scrolls under a pointer standing
        still. Off the viewport is off the picture too, even where the
        part of the canvas scrolled out of sight lies under it.
        """
        viewport = self.viewport()
        at = viewport.mapFromGlobal(QCursor.pos())
        if not viewport.rect().contains(at):
            return None
        return self.canvas.image_pos(self.canvas.mapFrom(viewport, at))

    # -- the cursor ---------------------------------------------------------

    def set_hover_cursor(self, shape: Qt.CursorShape | None) -> None:
        """What the pointer looks like over the picture, where panning leaves it
        free.

        The window sets this for the gestures the *picture* offers -- a held
        object's edge under the pointer, which is how an edge drag is found at
        all, since an edge looks no different from the middle of an object.
        ``None`` gives it back.

        Panning still wins: space is held to move the paper rather than to work
        on it, and it has to say so wherever the pointer happens to be.
        """
        if shape == self._hover:
            return
        self._hover = shape
        self._apply_cursor()

    def _picture_cursor(self) -> Qt.CursorShape | None:
        return self._hover

    # -- input --------------------------------------------------------------

    # Events over the surround arrive here instead, through viewportEvent.
    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt override
        if self._navigate(event):
            return
        # The gray is part of the same surface as the picture, not a dead margin
        # around it: a press there is the canvas's to interpret, and it says
        # there is nothing under the pointer. Handed over in the canvas's own
        # coordinates, which for the surround are outside its widget - negative
        # above and to the left of the image, past its size below and right.
        self.canvas.press_at(self._on_canvas(event), event.button(), event.modifiers())
        super(PanningArea, self).mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt override
        # A gesture begun on the surround is grabbed by the *viewport*, so the
        # rest of it arrives here rather than at the canvas -- which is why the
        # press is not the only part that has to be handed over. A gesture begun
        # on the picture is grabbed by the canvas and never reaches this, so
        # there is no double reporting.
        if not self._navigate(event):
            self.canvas.move_to(self._on_canvas(event))
            super(PanningArea, self).mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt override
        if not self._navigate(event):
            self.canvas.release_at(self._on_canvas(event), event.button())
            super(PanningArea, self).mouseReleaseEvent(event)

    def _on_canvas(self, event: QMouseEvent) -> QPointF:
        """An event on the surround, in the canvas's own coordinates -- which out
        there are outside its widget: negative above and to the left of the
        image, past its size below and right. Fractional, as the canvas's own
        events are, for the reason :meth:`Canvas.image_pos` gives."""
        return self.canvas.mapFrom(self.viewport(), event.position())

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802 - Qt override
        if not self._navigate(event):
            super().wheelEvent(event)

    def _navigate(self, event: QEvent) -> bool:
        """The pan, and the wheel zoom on top of it."""
        if event.type() == QEvent.Type.Wheel:
            return self._wheel_zoom(event)
        return super()._navigate(event)

    def _wheel_zoom(self, event: QWheelEvent) -> bool:
        # Without the modifier the wheel is left to the scroll area, so the
        # accumulator is not touched either: a bare scroll must not bank motion
        # towards a later zoom.
        if not event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            return False
        delta = event.angleDelta().y()
        if delta == 0:
            # A purely horizontal wheel is a scroll, and stays one.
            return False
        steps = self._wheel.take(delta)
        if steps:
            self._zoom_by(
                steps, self.viewport().mapFromGlobal(event.globalPosition().toPoint())
            )
        return True

    def zoom_in(self) -> None:
        """Zoom in a step, about the middle of the viewport."""
        self._zoom_by(+1)

    def zoom_out(self) -> None:
        """Zoom out a step, about the middle of the viewport."""
        self._zoom_by(-1)

    def set_zoom(self, zoom: float) -> None:
        """Zoom to ``zoom``, keeping the middle of the viewport where it is.

        What every zoom that did not come from the pointer goes through -- the
        menu, the keyboard, the zoom box. A zoom asked for without saying where
        still has an answer to "so where does this leave me looking": at what
        you were already looking at. Left to the scrollbars it would be the
        top-left corner that stayed put instead, which walks the view off
        towards the corner of the level a step at a time.
        """
        self._zoom_to(zoom)

    def _zoom_by(self, steps: int, anchor: QPoint | None = None) -> None:
        """Step ``steps`` along the zoom ladder, about ``anchor``."""
        self._zoom_to(zoom_level_after(self.canvas.zoom, steps), anchor)

    def _zoom_to(self, zoom: float, anchor: QPoint | None = None) -> None:
        """Zoom, keeping the image pixel under ``anchor`` under ``anchor``.

        ``anchor`` is a point in the viewport -- the pointer, for a wheel zoom.
        ``None`` means the middle, and is not the same as passing the middle:
        a zoom can bring a scrollbar in or take one away, which moves the middle,
        and what a middle-anchored zoom has to hold is the middle it *ends* with.

        Held still by scrolling rather than by any offset of the canvas's own:
        the canvas is placed by this scroll area, so the only thing that can
        move it is where the scrollbars are. When an axis comes to fit, nothing
        can -- the scroll area centers it -- so the anchor gives way on that
        axis, which is the right answer: all of it is visible either way.

        The pixel is read *before* the canvas resizes and put back afterwards,
        rather than the scroll values being scaled by the ratio of the two
        zooms, because that ratio is only the whole story while both axes
        overflow. Across the point where one starts or stops fitting it is not.
        """
        at = self._middle() if anchor is None else anchor
        pixel = self._pixel_under(at)
        before = self.canvas.zoom
        self.canvas.set_zoom(zoom)
        if self.canvas.zoom == before:
            return
        self._settle()
        self._put(pixel, self._middle() if anchor is None else anchor)
