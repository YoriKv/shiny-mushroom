"""A picture's pixels on the screen's own: the zoom made whole in physical
pixels, and the one mapping every draw and every hit-test goes through.

On a screen scaled to 125% or 150% a logical pixel is 1.25 or 1.5 physical
ones, so a picture drawn at a whole *logical* zoom is not drawn at a whole
*physical* one: at 1x on a 150% screen every game pixel is 1.5 physical
pixels, which a nearest-neighbour blit can only land as 2, 1, 2, 1 -- columns
of uneven width, the one distortion pixel art cannot carry -- and a 1-pixel
line lands 1 or 2 physical pixels wide by where it falls.

So the zoom a reader picks is a *request*, and :class:`Magnification` is what
it lands on: the nearest whole number of physical pixels per game pixel (a
reduction, the nearest whole fraction of one), rounded half up as the blit
rounds its own edges. On a 150% screen "1x" is two physical pixels a game
pixel, "2x" three, "3x" five; on an unscaled screen every whole zoom is
itself. The picture is drawn through a transform that puts each game pixel on
exactly that many physical pixels (:func:`draw_magnified`), and everything
that lands on its edges -- the grid, an outline, a ring -- is drawn in
physical pixels too (:func:`physical_pixels`), so it lands *on* those edges
rather than up to a physical pixel beside them.

**Every hit-test is the inverse of that draw**, and goes through
:meth:`Magnification.pixel`: the physical pixel under a logical position
first, then the game pixel drawn over it. A widget that divides a position
by its zoom instead answers with the pixel beside the one under the pointer
wherever the rounding moved an edge.

The arithmetic is plain numbers -- :class:`Magnification` and :func:`edge`
import nothing -- so it is tested over a sweep of ratios with no screen. The
two helpers at the bottom are the Qt half: the painter, set up for each.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from math import ceil, floor

from PySide6.QtCore import QEvent, QPoint, QRect
from PySide6.QtGui import QImage, QPainter

#: What a logical position that is an exact physical one may be off by in
#: floating point -- ``4/3 * 1.5`` must be physical pixel 2, not 1.999...
_SLACK = 1e-6


def edge(value: float) -> int:
    """A scaled edge as a whole pixel, rounded half **up** -- the rule Qt's
    nearest-neighbour blit places a scaled image's pixel edges by, where
    Python's ``round`` would send every other tie the other way."""
    return floor(value + 0.5)


@dataclass(frozen=True)
class Magnification:
    """A zoom as it lands on one screen: ``across`` physical pixels for every
    ``per`` game pixels -- ``n`` to 1 magnifying, 1 to ``k`` reducing -- on a
    screen of ``ratio`` physical pixels per logical one.

    Held as two whole numbers rather than a float so that where an edge lands
    is integer arithmetic, and a reduction to a third is exactly a third.
    """

    across: int
    per: int
    ratio: float

    @classmethod
    def of(cls, zoom: float, ratio: float = 1.0) -> Magnification:
        """``zoom`` -- the multiplier the reader picked -- made whole in
        physical pixels on a screen of ``ratio``.

        A magnification goes to the nearest whole number of physical pixels a
        game pixel, a reduction to the nearest whole fraction of one, half up
        either way. A whole ``ratio`` with a whole or halving zoom comes back
        as itself.
        """
        if zoom <= 0 or ratio <= 0:
            raise ValueError(f"a zoom and a ratio are positive, not {zoom}, {ratio}")
        units = zoom * ratio
        if units >= 1 - _SLACK:
            return cls(max(1, edge(units)), 1, ratio)
        return cls(1, max(1, edge(1 / units)), ratio)

    # -- the scale ------------------------------------------------------------

    @property
    def physical(self) -> float:
        """Physical pixels per game pixel."""
        return self.across / self.per

    @property
    def logical(self) -> float:
        """Logical pixels per game pixel -- what a game pixel *looks* in the
        widget's own coordinates, and what a scroll anchor measures by."""
        return self.across / self.per / self.ratio

    @property
    def reducing(self) -> bool:
        """Whether game pixels share physical ones -- some of them dropped."""
        return self.per > 1

    def whole(self, cell: int) -> bool:
        """Whether a run of ``cell`` game pixels is a whole number of physical
        pixels, which is what a lattice of such cells needs to be even."""
        return cell * self.across % self.per == 0

    # -- the draw ---------------------------------------------------------------

    def edge(self, pixels: int) -> int:
        """The physical pixel where game pixel ``pixels`` begins: the left (or
        top) edge of the column it is drawn over. Half up, as the blit rounds."""
        return (2 * pixels * self.across + self.per) // (2 * self.per)

    def extent(self, pixels: int) -> int:
        """How many logical pixels ``pixels`` game pixels need to be drawn in:
        every logical pixel the last physical one reaches into, so a scaled
        screen does not lose a physical column off the side."""
        return max(0, ceil(self.edge(pixels) / self.ratio - 1e-9))

    def to_logical(self, physical: float) -> float:
        """A physical position in the widget's logical coordinates."""
        return physical / self.ratio

    def logical_floor(self, physical: int) -> int:
        """The logical pixel physical pixel ``physical`` falls in."""
        return floor(physical / self.ratio + _SLACK)

    def logical_ceil(self, physical: int) -> int:
        """The first logical pixel that starts at or after physical position
        ``physical`` -- the far side of a covering rectangle."""
        return ceil(physical / self.ratio - _SLACK)

    # -- the hit-test -----------------------------------------------------------

    def column(self, logical: float) -> int:
        """The physical pixel under logical position ``logical``."""
        return floor(logical * self.ratio + _SLACK)

    def pixel(self, logical: float) -> int:
        """The game pixel drawn under logical position ``logical`` -- the
        inverse of the draw, not of the scale.

        Floored, so a position just left of or above the picture stays off it
        (negative) rather than snapping onto its first column. Under a
        reduction several game pixels share a physical one, and this answers
        with the first of them.
        """
        return self.column(logical) * self.per // self.across

    def pixel_of_physical(self, physical: int) -> int:
        """The game pixel drawn over physical pixel ``physical``."""
        return physical * self.per // self.across


def physical_rect(magnification: Magnification, rect: QRect) -> QRect:
    """``rect`` (game pixels) as the physical pixels its draw covers, every
    edge rounded on its own, so abutting rectangles keep abutting."""
    left, top = magnification.edge(rect.left()), magnification.edge(rect.top())
    return QRect(
        left,
        top,
        magnification.edge(rect.left() + rect.width()) - left,
        magnification.edge(rect.top() + rect.height()) - top,
    )


def logical_rect(magnification: Magnification, physical: QRect) -> QRect:
    """The logical pixels a ``physical`` rectangle reaches into -- what a
    repaint and a culling test ask about. On an unscaled screen it is the
    same rectangle."""
    left = magnification.logical_floor(physical.left())
    top = magnification.logical_floor(physical.top())
    right = magnification.logical_ceil(physical.left() + physical.width())
    bottom = magnification.logical_ceil(physical.top() + physical.height())
    return QRect(left, top, right - left, bottom - top)


def physical_area(magnification: Magnification, logical: QRect) -> QRect:
    """A logical rectangle -- an exposed one -- as the physical pixels it
    covers."""
    ratio = magnification.ratio
    return QRect(
        QPoint(floor(logical.left() * ratio), floor(logical.top() * ratio)),
        QPoint(
            ceil((logical.right() + 1) * ratio) - 1,
            ceil((logical.bottom() + 1) * ratio) - 1,
        ),
    )


@contextmanager
def physical_pixels(painter: QPainter, ratio: float) -> Iterator[None]:
    """Draw in physical pixels for the block: the screen's scale undone, so a
    whole coordinate is a whole physical pixel and a pen one wide is one
    physical pixel wide. Saved and restored round the block."""
    painter.save()
    if ratio != 1:
        painter.scale(1 / ratio, 1 / ratio)
    try:
        yield
    finally:
        painter.restore()


def draw_magnified(
    painter: QPainter,
    magnification: Magnification,
    image: QImage,
    source: QRect | None = None,
    origin: QPoint | None = None,
) -> None:
    """Draw ``image`` -- or its ``source`` rectangle, in place -- with every
    game pixel on exactly :attr:`Magnification.physical` physical pixels.

    A transform rather than a target rectangle: a rectangle is placed in
    logical pixels, and on a scaled screen the one a whole physical zoom asks
    for is not a whole number of them. ``origin`` is where the picture's own
    corner sits, in *physical* pixels. Nearest-neighbour, stated rather than
    assumed: a smoothed upscale of pixel art is wrong in a way that is easy to
    introduce and hard to see in a screenshot.
    """
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
    if magnification.ratio != 1:
        painter.scale(1 / magnification.ratio, 1 / magnification.ratio)
    if origin is not None:
        painter.translate(origin)
    if magnification.across != magnification.per:
        scale = magnification.physical
        painter.scale(scale, scale)
    if source is None:
        painter.drawImage(0, 0, image)
    else:
        painter.drawImage(source.topLeft(), image, source)
    painter.restore()


class ScreenRatio:
    """The screen's ratio, as a widget drawn in physical pixels has to know it.

    Mixed in **before** the Qt base (``class Canvas(ScreenRatio, QWidget)``).
    The ratio is read when the widget is shown and again whenever Qt says it
    changed -- a window dragged onto a monitor at another scale -- and the
    widget re-fits through :meth:`_refit`, since a whole physical zoom is a
    different logical size on every scale. Both through :meth:`event`: Qt
    sends ``DevicePixelRatioChange`` to the widget itself and never routes it
    through ``changeEvent``, and Show is checked as well because a widget
    measured before it had a screen read the primary one's ratio.

    :meth:`set_device_ratio` is that same re-fit, public because it is also
    how a test puts a widget on a 150% screen the offscreen platform does not
    have: set the ratio, then render the widget into an image of that ratio
    without showing it.
    """

    _device_ratio: float = 0.0

    @property
    def device_ratio(self) -> float:
        """Physical pixels per logical pixel -- 1.5 on a screen at 150%."""
        if not self._device_ratio:
            self._device_ratio = self.devicePixelRatioF() or 1.0
        return self._device_ratio

    def set_device_ratio(self, ratio: float) -> None:
        """Draw for a screen of ``ratio`` from now on, re-fitting if that is
        a change."""
        if ratio <= 0 or ratio == self._device_ratio:
            return
        self._device_ratio = ratio
        self._refit()

    def _refit(self) -> None:
        """Take the size, and the picture, the new ratio gives. The widget's
        own; nothing here."""

    def event(self, event: QEvent) -> bool:
        if event.type() in (QEvent.Type.DevicePixelRatioChange, QEvent.Type.Show):
            self.set_device_ratio(self.devicePixelRatioF() or 1.0)
        return super().event(event)


__all__ = [
    "Magnification",
    "ScreenRatio",
    "draw_magnified",
    "edge",
    "logical_rect",
    "physical_area",
    "physical_pixels",
    "physical_rect",
]
