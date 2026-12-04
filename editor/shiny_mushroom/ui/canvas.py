"""The canvas: the editor's primary surface, and what the window is built
around.

A fixed-size widget, shown through a
:class:`~shiny_mushroom.ui.canvas_view.CanvasView` - which is where scrolling,
panning and the wheel live. **It owns no model.** It is handed a ready
:class:`QImage` and only scales, paints and measures it, reporting the mouse in
*image-pixel* coordinates so that whatever ends up owning the document can
decide what a gesture means. Keeping it model-free is what lets it be tested by
handing it an image and reading pixels back, with no application behind it.

What it does own is everything that is a property of the *picture* rather than
of the document: the zoom (:data:`ZOOM_LEVELS`), the two grids and the screen
labels, the marks it is handed to stroke over the picture
(:class:`Mark` -- geometry and colours, never a record), and which gesture a
press turned out to be (:data:`DRAG_THRESHOLD`, measured on the screen because
what it measures is a hand). None of that needs a level to be true of a
picture, which is why none of it is upstairs.

Zoom is a **ladder of fixed steps**, never a continuous scale: whole multiples
to magnify, and halvings below 1:1 to read a whole level at once. Nothing in
between, in either direction. A scale like 1.5 or a third lands source pixels on
uneven numbers of device pixels, so a row of identical tiles renders with
visibly uneven gutters; a whole multiple gives every source pixel the same size
as its neighbours, and a halving gives every *surviving* pixel the same size.
Halving is also the only reduction nearest-neighbour can do evenly - it keeps
one pixel in two, or one in four, rather than inventing an average of them.

A step on the ladder is what the reader *asks* for; what the picture is drawn
at is that step made whole in **physical** pixels
(:class:`~shiny_mushroom.ui.device_pixels.Magnification`). On an unscaled
screen the two are the same. On one scaled to 150% a whole logical zoom is not a
whole physical one -- 1x would be 1.5 physical pixels a game pixel, drawn as
uneven columns -- so 100% there is two physical pixels a game pixel, the nearest
whole number to what was asked, and every edge, line and hit-test below is
worked in those physical pixels: the picture through a transform, the grid and
the outlines with the screen's scale undone, and every point mapped back to a
pixel by :meth:`Canvas.image_pos`, the exact inverse of the draw.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum
from math import ceil, lcm

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QImage,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QPixmap,
    QPolygonF,
)
from PySide6.QtWidgets import QWidget

from shiny_mushroom.ui.device_pixels import (
    Magnification,
    ScreenRatio,
    draw_magnified,
    logical_rect,
    physical_area,
    physical_pixels,
    physical_rect,
)

# The zoom ladder, as multipliers of the picture's own pixels -- what the reader
# asks for, made whole in physical pixels where it is drawn (`Magnification`).
# Every step, no gaps: a level is thousands of pixels wide, so the useful range
# is the low end of it -
# 1x to see a whole level, 5x to place a single block - and a ladder that
# reached the magnifications a tile editor wants would spend most of its steps
# above anything the canvas is used for.
#
# The two reductions are what a *level* needs and a byte map does not: 4096
# pixels of level is wider than any window at 1:1, and at a quarter the whole of
# even the widest one fits on screen at once, which is the view its structure -
# where the ground runs, where the screens fall - is read in.
ZOOM_LEVELS: tuple[float, ...] = (0.25, 0.5, 1.0, 2.0, 3.0, 4.0, 5.0)
DEFAULT_ZOOM = 4.0

# Where "Reset Zoom" goes: 1:1, one device pixel per image pixel. Reset means
# "put the picture back to what it actually is", and that is the only level on
# the ladder that neither magnifies nor drops pixels. It is also the level a
# whole screen of level is read at, which is what the reset is reached for after
# a magnified look at one corner of it.
RESET_ZOOM = 1.0


def zoom_level_after(zoom: float, steps: int = 0) -> float:
    """The level ``steps`` along the ladder from ``zoom``, clamped to its ends.

    Stepping walks the list rather than adding to the value, so the gap under 1
    is one step like every other and zooming out from 1x lands on 0.5x instead
    of on nothing. With ``steps`` left at zero this is the snap: an off-ladder
    number - a typed one, or a remembered one from a build with a different
    ladder - becomes the nearest level, the lower one when it falls exactly
    between two.
    """
    at = min(range(len(ZOOM_LEVELS)), key=lambda i: (abs(ZOOM_LEVELS[i] - zoom), i))
    return ZOOM_LEVELS[max(0, min(len(ZOOM_LEVELS) - 1, at + steps))]


# The app *talks* in percent - the control, the readout and the remembered
# preference are all "25%", "400%" - while the canvas *works* in the multiplier,
# because that is what every line of geometry below multiplies by. These two
# functions are the whole of the boundary between the two, and every level is a
# whole number of percent, so the round trip is lossless in both directions.


def as_percent(zoom: float) -> int:
    """A zoom multiplier as the percentage the app shows and stores."""
    return round(zoom * 100)


def from_percent(percent: int) -> float:
    """A percentage back to the multiplier the canvas scales by."""
    return percent / 100


# The neutral surround behind the image: a fixed mid-gray rather than a theme
# color, so it never biases how the artwork's own colors read. The canvas paints
# it wherever the widget is larger than the image.
CANVAS_BACKGROUND = QColor(0x80, 0x80, 0x80)

# The grid's two levels, by role rather than by size - which is what makes the
# lattice readable without being told what it is counting. A neutral light gray
# for the **fine** level (the unit being worked in) and a saturated blue for the
# **structural** one above it (the group that unit sits inside).
#
# Hue, not two opacities of white, is what separates a gridline from the artwork
# at a glance: white lines vanish into white pixels, which is most of what a
# bright sprite is, while nothing in a console palette reads as this blue.
GRID_FINE_COLOR = QColor(0xC8, 0xC8, 0xC8)
GRID_STRUCTURE_COLOR = QColor(0x00, 0x00, 0xFF)

# The lattice **fades as its cells get small on screen**, and a level is dropped
# once it is nearly invisible. A grid line is one physical pixel, so a lattice of
# cells n physical pixels apart covers 1/n of every row and column: the 8-pixel
# tile grid drawn opaque at 1:1 buries close to a quarter of the picture. Below
# GRID_FADE_PX the line's opacity falls in proportion to the cell, which keeps
# the ink the lattice lays over the picture -- opacity times coverage -- at what
# it is at GRID_FADE_PX however small the cells get: it tints the art rather than
# burying it, and thins away as the view zooms out with nothing popping in or out
# at a threshold. Under GRID_MIN_ALPHA -- a cell of four physical pixels -- a
# level is not worth drawing at all: at half size the tile lattice bows out and
# the block lattice holds the grid alone, and at a quarter neither is drawn.
#
# Measured in **physical** pixels, because the coverage is: the same lattice
# lays the same share of ink over the picture at every screen scale.
GRID_FADE_PX = 32
GRID_MIN_ALPHA = 32


# The largest lattice period, in physical pixels a side, worth holding as one
# tile. The lattice is laid down as a tiled pixmap of one period of it rather
# than stroked a line at a time, because a translucent line is far dearer to
# stroke than to blit: a 1x level's faded block grid cost ~60 ms a repaint
# stroked and ~1 ms tiled. Past this the period is a block at a magnification
# where the lines are few, and they are filled one by one instead.
GRID_PATTERN_MAX = 512


def grid_alpha(cell: int) -> int:
    """The opacity a lattice of cells ``cell`` physical pixels apart is drawn
    at: full from :data:`GRID_FADE_PX` up, in proportion below it, and 0 -- not
    drawn -- once that is under :data:`GRID_MIN_ALPHA`."""
    alpha = min(255, 255 * cell // GRID_FADE_PX)
    return alpha if alpha >= GRID_MIN_ALPHA else 0


# The screen grid is a different instrument from the lattice above and is drawn
# in a different key. A screen is 256 pixels of level rather than a unit of
# artwork, so its lines are sparse enough to be dark and translucent instead of
# bright: they mark a boundary the level data cares about without competing with
# the picture at any zoom. Each screen is labelled with its own number, because
# that number is what the object stream, the screen exits and the properties
# panel all count in - a boundary with no number on it leaves the reader
# counting screens by hand.
SCREEN_LINE_COLOR = QColor(33, 33, 33, 181)
SCREEN_LABEL_COLOR = QColor(255, 255, 255, 214)

# A screen carrying a note - a screen exit - is called out rather than merely
# labelled: the note is what makes that screen different from its neighbours.
SCREEN_NOTE_COLOR = QColor(239, 140, 41, 214)

# Label geometry, in device pixels and therefore the same size at every zoom.
# The number is a readout about the level, not part of the picture, so it should
# not grow with it - at 5x a label drawn in image pixels would be four times the
# height of a block.
LABEL_PADDING = 2
LABEL_POINT_SIZE = 8

# The hairline under a filled mark -- a `Mark.wedge`. Black, because that is
# the understroke every stroked mark already wears here and in the tile palette:
# a fill of any hue lands on artwork of the same hue sooner or later, and the
# outline is what keeps its shape readable when it does.
MARK_OUTLINE = QColor(0x00, 0x00, 0x00)

# The wedge's smallest legs in device pixels, and how small it may get and
# still wear the outline: three pixels is the least that still reads as a
# triangle rather than as a dot, and under six the hairline is most of what
# is drawn.
WEDGE_FLOOR = 3.0
WEDGE_OUTLINED = 6.0

# The smallest radius a line's endcap is drawn at, in device pixels. A
# reducing zoom takes a `Mark.line_cap` down with the picture like any
# other image-pixel extent, and under this it stops reading as a ring at the
# end of the line and becomes a thickening of it -- so this is where it stops
# shrinking.
CAP_FLOOR = 2.0

# How far the pointer has to travel, in **device** pixels, before a press stops
# being a click and becomes a drag.
#
# Device rather than image pixels, because what this measures is a hand: the
# wobble in a click is the same few pixels of desk whether the picture is
# magnified five times or reduced to a quarter, and a threshold in image pixels
# would be four times as forgiving at 4x as at 1x. It is also why the canvas
# owns the number at all - which gesture a press turned into is a fact about the
# pointer, not about the document.
DRAG_THRESHOLD = 4

#: The mouse's two side buttons, which mean Back and Forward everywhere a
#: browser is involved and mean nothing to the picture. Named here because the
#: canvas is where they have to be *declined*: an event a widget accepts stops
#: there, so the buttons only reach the window that walks the trail by being
#: left alone on the way past.
SIDE_BUTTONS = frozenset({Qt.MouseButton.BackButton, Qt.MouseButton.ForwardButton})


def label_box(
    metrics,  # noqa: ANN001 - Qt's QFontMetrics, passed through
    text: str,
    edge_x: int,
    edge_y: int,
    bottom: bool = False,
    right: bool = False,
) -> QRect:
    """Where :func:`draw_label` would put its box, in device pixels.

    Its own function because the box is also hit-tested: a screen's label can
    be clicked, and the only thing that knows how big it is is the font it is
    drawn in. One piece of arithmetic, so what is drawn and what is aimed at
    cannot drift apart.
    """
    height = metrics.height()
    width = metrics.horizontalAdvance(text) + LABEL_PADDING * 2
    return QRect(
        edge_x - width if right else edge_x + 1,
        edge_y - height if bottom else edge_y + 1,
        width,
        height,
    )


def _holds(box: QRect, pos: QPoint | QPointF) -> bool:
    """Whether ``box`` covers ``pos``, a widget position that may fall between
    two logical pixels -- which a ``QRect`` will not be asked."""
    return (
        box.left() <= pos.x() < box.left() + box.width()
        and box.top() <= pos.y() < box.top() + box.height()
    )


def _label_font(font: QFont) -> QFont:
    """``font`` at the labels' fixed point size -- the one every label is
    drawn in, and the one its box is measured in."""
    font = QFont(font)
    font.setPointSize(LABEL_POINT_SIZE)
    return font


def draw_label(
    painter: QPainter,
    text: str,
    edge_x: int,
    edge_y: int,
    fill: QColor,
    metrics=None,  # noqa: ANN001 - Qt's QFontMetrics, passed through
    bottom: bool = False,
    right: bool = False,
) -> None:
    """A filled text box just inside a corner, at the labels' fixed device
    size -- what the screen numbers draw, shared with the
    :attr:`Mark.label` marks and with the same mark drawn into a list
    row's icon
    (:func:`shiny_mushroom.ui.overworld_transfers.mark_image`).

    ``edge_x`` and ``edge_y`` are the edges the box hangs from -- the
    rectangle's left and top, or with ``right`` and ``bottom`` its right and
    bottom. The box's own width and height are the font's and are only known
    here, which is why the corner is chosen here rather than by the caller
    passing a smaller rectangle.
    """
    if metrics is None:
        painter.setFont(_label_font(painter.font()))
        metrics = painter.fontMetrics()
    box = label_box(metrics, text, edge_x, edge_y, bottom=bottom, right=right)
    painter.fillRect(box, fill)
    painter.setPen(SCREEN_LABEL_COLOR)
    painter.drawText(box, Qt.AlignmentFlag.AlignCenter, text)


@dataclass(frozen=True)
class Mark:
    """One rectangle stroked over the picture, in **image-pixel** coordinates.

    The canvas is handed geometry, never a model: a box is a rectangle and a
    colour, and what it stands for - an object, a sprite, the selection - is the
    caller's business. That is what keeps the canvas testable by handing it
    rectangles and reading pixels back, and what lets the same three fields
    carry every mark the editor draws.

    The line never scales with the zoom -- **one device pixel** unless
    :attr:`width` says otherwise. A mark is a readout about the picture
    rather than part of it: at 4x a line scaled with the artwork would be four
    pixels of furniture over every object in the level, and at a quarter it
    would be three quarters of a pixel, which nearest-neighbour renders as
    nothing at all.

    ``dash`` is in image pixels and *is* scaled, so a magnified mark keeps
    the rhythm it has at 1:1 - but it is not allowed to scale away, and stays
    legible at the reducing zooms. ``inset`` is in device pixels and is not
    scaled at all: it separates two lines of one mark, which is a fact about
    lines rather than about the picture.
    """

    rect: QRect
    color: QColor
    #: Run length of the dashes, or 0 for a solid line.
    dash: int = 0
    #: The stroke's width in **device pixels** -- like the line itself it does
    #: not scale with the picture, and the default is the one-pixel line every
    #: other mark draws. A wider stroke under a narrower one is how an
    #: arrow gets the halo the ants get from their two lines.
    width: float = 1.0
    #: A direction to draw as a small arrow instead of stroking :attr:`rect`:
    #: shaft and open head filling the rectangle, pointing along this
    #: ``(dx, dy)`` vector, antialiased -- vector art in the mark's key,
    #: not artwork's. Still geometry: what the arrow *means*, and which way
    #: is worth pointing, is the caller's business.
    arrow: tuple[float, float] | None = None
    #: A segment to draw instead of stroking :attr:`rect`: this ``(dx, dy)``
    #: extent in **image pixels**, centred in the rectangle, antialiased at
    #: the mark's fixed stroke weight. The extent scales with the picture
    #: the way the rectangle does, so a diagonal drawn at 1:1 stays that
    #: diagonal at every zoom.
    line: tuple[float, float] | None = None

    #: A filled right triangle to draw in :attr:`rect`'s top-right corner
    #: instead of stroking it: this leg length in **image pixels**, scaled
    #: with the picture the way :attr:`line` is and held to a floor so a
    #: reduced map keeps a mark rather than a speck. Filled in :attr:`color`
    #: over a black outline, the understroke every other mark wears. A corner
    #: rather than the middle, where a mark sits over the artwork itself.
    #: Still geometry: what the wedge *means* is the caller's business.
    wedge: float = 0.0

    #: How a :attr:`line` ends: a ring of this radius in **image pixels**
    #: around the segment's far end -- the ``(dx, dy)`` end, not the one it
    #: starts from -- in the same stroke of the same pen. An **endcap**, not a
    #: second mark: one mark draws both, so the ring is where the line
    #: stops rather than something drawn near where it stops.
    #:
    #: The radius scales with the picture the way :attr:`line` does, and is
    #: held to :data:`CAP_FLOOR` so a reduced picture keeps a ring rather than
    #: a blot. Ignored without a :attr:`line` to end. Still geometry: what
    #: the line and its end stand for is the caller's business.
    line_cap: float = 0.0

    #: Text to draw instead of stroking :attr:`rect`: a small filled box in
    #: the rectangle's top-left corner, in the screen labels' treatment and
    #: at their fixed device size -- a readout about the spot, not artwork.
    #: :attr:`color` fills the box. What the text says is the caller's
    #: business, exactly as a screen note's is.
    label: str = ""
    #: Which corner the :attr:`label` sits in: the rectangle's top-left, or
    #: the corner these two move it to. Several readouts about one rectangle
    #: have to sit at different corners to all be read, and a corner is
    #: where a label hides the least of what it is a readout about.
    label_bottom: bool = False
    label_right: bool = False
    #: How far inside ``rect`` to draw, in **device pixels** -- which is how a
    #: two-tone outline is drawn: the same rectangle twice, an inset of one
    #: putting the second line immediately inside the first.
    #:
    #: Device rather than image pixels, and so **not** scaled, for the reason
    #: the line itself is not: the two lines are one mark, and a gap between
    #: them that grows with the zoom turns a hairline understroke into a band
    #: of artwork with a stripe on either side.
    inset: int = 0

    #: Blocks to trace the outline *of*, instead of stroking :attr:`rect`. Given
    #: them, the canvas strokes the boundary of their union: interior edges
    #: cancel, so an L-shaped object is outlined as an L and a slope as a slope
    #: rather than as the box that contains them both. :attr:`rect` is still the
    #: bounding box, and is what culling uses.
    #:
    #: Still geometry and still no model: these are rectangles, and what they add
    #: up to is the caller's business.
    cells: tuple[QRect, ...] = ()

    #: A picture to draw into :attr:`rect`, under the line, at the same
    #: nearest-neighbour scale the canvas draws everything else at.
    #:
    #: Still no model. This is pixels and a rectangle to put them in, exactly as
    #: :meth:`Canvas.set_image` is -- what the picture is *of* is the caller's
    #: business, and the canvas cannot tell a ghosted object from a sprite from
    #: an arbitrary bitmap.
    #:
    #: :attr:`opacity` is what makes it read as a ghost rather than as part of
    #: the level, and it is the caller's number for the same reason the colours
    #: are.
    image: QImage | None = None
    opacity: float = 1.0


class GridMode(Enum):
    """What the grid counts. ``value`` is the stable string persisted in app
    settings."""

    OFF = "off"
    TILE = "tile"  # 8x8, the console's native tile
    BLOCK = "block"  # 16x16, four tiles - what the game's level data addresses

    @property
    def levels(self) -> tuple[tuple[int, QColor], ...]:
        """The lattices to draw, as ``(cell side in image pixels, color)``, in
        paint order.

        Coarsest last, and where two levels coincide the structural line is the
        one that survives: the fine pass leaves out every line the structural
        one draws, since a faded line laid over another would mix the two
        rather than show the one that matters.
        """
        if self is GridMode.BLOCK:
            return ((8, GRID_FINE_COLOR), (16, GRID_STRUCTURE_COLOR))
        if self is GridMode.TILE:
            return ((8, GRID_FINE_COLOR),)
        return ()


class Canvas(ScreenRatio, QWidget):
    """Paints an image at a zoom off the ladder, with an optional two-level
    grid."""

    #: The mouse moved over image pixel ``(x, y)``. Not emitted while the cursor
    #: is over the surround, so a reader can treat every emission as a real
    #: coordinate rather than re-checking bounds.
    cursor_moved = Signal(QPoint)
    #: The mouse left the image (either the widget or just the painted area).
    cursor_left = Signal()
    #: A button was pressed and released on image pixel ``(x, y)`` without the
    #: pointer travelling far enough to be a drag, with the modifiers held at the
    #: press.
    #:
    #: The modifiers are part of the gesture rather than something the listener
    #: fetches afterwards: by the time a click is handled the key may have been
    #: let go, and a shift-click that arrives as a plain one replaces a selection
    #: instead of adding to it. What shift *means* is still nothing to do with
    #: the canvas.
    clicked = Signal(QPoint, Qt.KeyboardModifier)
    #: The second click of a left double click, on image pixel ``(x, y)``.
    #:
    #: Emitted **as well as** the pair of ordinary clicks, never instead of
    #: them: a repeated placement and a repeated selection need the second
    #: click to stay a click, so a listener that opens something on a double
    #: click has to be one that means nothing extra for two singles -- see
    #: :meth:`double_click_at`.
    double_clicked = Signal(QPoint, Qt.KeyboardModifier)
    #: A press travelled far enough to be a drag. Carries where it **began** -
    #: not where the pointer is now - because that is the point the gesture is
    #: measured from, and by the time the threshold is crossed the press is
    #: several pixels in the past.
    drag_begun = Signal(QPoint, Qt.KeyboardModifier)
    #: The drag reached image pixel ``(x, y)``, clamped into the picture so a
    #: gesture that leaves it still has somewhere to be.
    drag_moved = Signal(QPoint)
    #: The drag ended there. Always follows a :attr:`drag_begun`, so a listener
    #: can hold state between the two without checking whether it is in one.
    drag_ended = Signal(QPoint)
    #: The **right** button was pressed and released without travelling: on
    #: image pixel ``(x, y)``, or on the surround with ``None`` for the pixel.
    #:
    #: Reported wherever it lands, because what it asks for -- pick up the
    #: thing under the pointer -- needs the surround too: out there is nothing
    #: to pick, and picking nothing is how a tool in hand is put down. Reported
    #: at the release rather than the press, like :attr:`clicked`, because a
    #: right press that travels is a :attr:`right_drag_begun` instead and the
    #: difference is only visible in hindsight.
    right_clicked = Signal(object, Qt.KeyboardModifier)
    #: A right press travelled far enough to be a drag. Carries where it
    #: began, for the reason :attr:`drag_begun` does. Its own signal rather
    #: than a button argument on `drag_begun`, because the two gestures share
    #: nothing: a left drag is a marquee or a stroke over the document, a
    #: right drag grabs a rectangle to stamp with, and a button argument would
    #: put a branch in every listener that only ever wants one of them.
    right_drag_begun = Signal(QPoint, Qt.KeyboardModifier)
    #: The right drag reached image pixel ``(x, y)``, clamped into the picture
    #: like :attr:`drag_moved`.
    right_drag_moved = Signal(QPoint)
    #: The right drag ended there. Always follows a :attr:`right_drag_begun`.
    right_drag_ended = Signal(QPoint)
    #: A button was pressed **off** the picture - on the gray the image is
    #: surrounded by, or on the sliver of widget a fractional zoom leaves beyond
    #: its last column.
    #:
    #: No position, because there is nothing there to have a position in: what
    #: the surround says is "not the level", which is what makes it the place to
    #: click to mean nothing in particular. The modifiers come along because a
    #: shift-press on the surround still begins a gesture - a marquee dragged in
    #: from outside the level is an ordinary way to catch its first column.
    clicked_away = Signal(Qt.KeyboardModifier)
    #: A screen's own number box was clicked, while the labels are targets --
    #: see :meth:`set_screens_selectable`. Its own signal rather than a
    #: :attr:`clicked` on the pixel underneath, because the two say different
    #: things: the picture is the level's artwork, and the box in its corner is
    #: a handle on the *screen*, which is what an exit is indexed by.
    screen_clicked = Signal(int)
    #: A screen's number box was **double** clicked, while the labels are
    #: targets. The box is the screen's handle, and double clicking a handle is
    #: the ordinary way to say "open what this names" -- what a screen names,
    #: and whether it names anything at all, being the document's business
    #: rather than the picture's.
    screen_activated = Signal(int)
    #: The zoom settled on a new level. Anything displaying the zoom listens for
    #: this rather than reading it back after calling a zoom method: the canvas
    #: snaps and clamps what it is given, so the caller's number is not
    #: necessarily the one in effect, and a caller that never went through the
    #: window at all would leave a readout stale.
    zoom_changed = Signal(float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._image = QImage()
        self._zoom = DEFAULT_ZOOM
        # What the zoom lands on, on this screen: kept rather than recomputed,
        # since every mark of every repaint asks it.
        self._magnification = Magnification.of(DEFAULT_ZOOM, self.device_ratio)
        self._grid = GridMode.OFF
        # The lattice's one period as a tile, with the strips that put back the
        # lines along the picture's top and left edges, and what it was drawn
        # for -- rebuilt only when the zoom, the ratio or the mode moves it.
        self._grid_tile: tuple[object, QPixmap, QPixmap, QPixmap] | None = None
        # A screen is a property of the picture, not of the document: the canvas
        # is told how big the cells are and what to write in them, and never
        # what a screen means. An invalid size is "this picture has none",
        # which is the byte map's answer.
        self._screen = QSize()
        self._screen_notes: dict[int, str] = {}
        self._screen_labels = True
        self._screens_selectable = False
        self._show_screens = False
        self._marks: tuple[Mark, ...] = ()
        # The gesture in progress: where the button went down, in widget
        # coordinates -- fractional, as Qt reports them on a scaled screen --
        # which button it was, what was held with it, and whether
        # it has travelled far enough to be a drag. All of it is cleared on
        # release, so "no press" is one state rather than several that can
        # disagree -- and one gesture at a time, whichever button began it.
        self._press: QPointF | None = None
        self._button = Qt.MouseButton.LeftButton
        # And where it went down in the *picture*, resolved at the press rather
        # than at the release -- refused off the picture, and clamped into it
        # for the drag that must answer either way. Resolved then because the
        # zoom can change under a held button, Ctrl+wheel, and a widget position
        # mapped through the new one names a block nobody pressed.
        self._press_at: QPoint | None = None
        self._press_within = QPoint()
        self._modifiers = Qt.KeyboardModifier.NoModifier
        self._dragging = False
        # Hover coordinates arrive only with a button held unless tracking is on,
        # and the status bar has to follow a bare cursor.
        self.setMouseTracking(True)
        # paintEvent fills its whole exposed rect before doing anything else, so
        # Qt can skip erasing the widget first - one less full-width fill per
        # repaint, and no flicker between the erase and the image.
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self._resize()

    # -- what is shown ------------------------------------------------------

    @property
    def image(self) -> QImage:
        return self._image

    def set_image(self, image: QImage) -> None:
        """Show ``image``. An empty image clears the canvas."""
        self._image = image
        self._resize()
        self.update()

    @property
    def zoom(self) -> float:
        """The step of the ladder the picture is at -- what the reader asked
        for, and what the zoom box shows."""
        return self._zoom

    @property
    def magnification(self) -> Magnification:
        """What :attr:`zoom` lands on, on this screen: the whole physical
        pixels a game pixel is drawn over."""
        return self._magnification

    @property
    def logical_zoom(self) -> float:
        """Logical pixels per image pixel, as the picture is actually drawn.

        :attr:`zoom` itself on an unscaled screen, and close to it on a scaled
        one: whatever measures a distance on the picture in the widget's own
        coordinates -- a scroll anchor, a grip's reach -- measures by this.
        """
        return self._magnification.logical

    def set_zoom(self, zoom: float) -> None:
        """Set the zoom, snapped to the nearest level on :data:`ZOOM_LEVELS`."""
        zoom = zoom_level_after(zoom)
        if zoom == self._zoom:
            return
        self._zoom = zoom
        self._refit()
        self.zoom_changed.emit(zoom)

    def _refit(self) -> None:
        """Land the zoom on the screen's physical pixels again, and take the
        size that gives -- after a zoom, and when the screen's ratio changed."""
        self._magnification = Magnification.of(self._zoom, self.device_ratio)
        self._resize()
        self.update()

    @property
    def marks(self) -> tuple[Mark, ...]:
        return self._marks

    def set_marks(self, marks: Sequence[Mark]) -> None:
        """Stroke ``marks`` over the picture, replacing whatever was there.

        The whole set at once, in paint order, because that is how the caller
        thinks about them: which box wins where two coincide is a decision about
        what they mean, and the canvas has no way to make it.

        Cheap enough to re-send on every selection change - the picture itself is
        untouched, so nothing is re-rendered and nothing is copied.
        """
        self._marks = tuple(marks)
        self.update()

    @property
    def grid(self) -> GridMode:
        return self._grid

    def set_grid(self, mode: GridMode) -> None:
        if mode is self._grid:
            return
        self._grid = mode
        self.update()

    # -- screens ------------------------------------------------------------

    @property
    def screen_size(self) -> QSize:
        """The screen cell in image pixels, or an invalid size for none."""
        return self._screen

    def set_screen_size(self, size: QSize, labels: bool = True) -> None:
        """Divide the picture into cells of ``size`` for the screen grid.

        Cells are numbered left to right, then top to bottom - which is the
        level's own numbering either way round, because a level is one cell tall
        when it runs sideways and one cell wide when it runs down.

        ``labels`` is whether each cell carries that number in its corner. A
        picture whose cells are not screens -- a stamp sheet's blocks -- wants
        the same division without the counting, and says so here rather than
        leaving a number nobody addresses anything by over the artwork.
        """
        self._screen = size
        self._screen_labels = labels
        self.update()

    @property
    def screen_labels(self) -> bool:
        """Whether a cell of the screen grid carries its number."""
        return self._screen_labels

    @property
    def screens(self) -> bool:
        return self._show_screens

    def set_screens(self, shown: bool) -> None:
        if shown is self._show_screens:
            return
        self._show_screens = shown
        self.update()

    @property
    def screen_notes(self) -> dict[int, str]:
        """What each noted screen says, by screen number -- a copy, so a
        reader cannot edit the canvas's own."""
        return dict(self._screen_notes)

    def set_screen_notes(self, notes: dict[int, str]) -> None:
        """Extra text for particular screens, by screen number.

        A noted screen's label is called out in :data:`SCREEN_NOTE_COLOR`. What
        is worth noting is the caller's business; the canvas only knows that
        some screens have something to say.
        """
        self._screen_notes = dict(notes)
        self.update()

    @property
    def screens_selectable(self) -> bool:
        """Whether a click on a screen's number box is a gesture."""
        return self._screens_selectable

    def set_screens_selectable(self, selectable: bool) -> None:
        """Make the screen labels targets: a click on one emits
        :attr:`screen_clicked` and reaches nothing under it.

        Off by default, and it has to be asked for rather than assumed. A label
        sits over the top-left corner of every screen, which is a part of the
        picture like any other -- so an environment that has nothing to say
        about a screen must keep those pixels clickable, or a level would have
        sixteen small holes in it where a gesture goes nowhere.
        """
        self._screens_selectable = selectable

    def screen_at_label(self, pos: QPoint | QPointF) -> int | None:
        """Which screen's number box covers widget position ``pos``, or
        ``None`` -- for a position on no box, and for a picture whose labels
        are not being drawn at all.

        Measured from the same font and the same arithmetic that draws them
        (:func:`label_box`, :meth:`_screen_corner`), because a hit area the eye
        cannot see is worse than none: the box is only a handle if it is
        exactly the thing that looks like one.
        """
        if not (self._show_screens and self._screen_labels and self._screen.isValid()):
            return None
        image = self.image_pos(pos)
        if image is None:
            return None
        column = image.x() // max(1, self._screen.width())
        row = image.y() // max(1, self._screen.height())
        screen = row * self._screens_across() + column
        left, top = self._screen_corner(column, row)
        box = label_box(
            self._label_metrics(), self._screen_label_text(screen), left, top
        )
        return screen if _holds(box, pos) else None

    def _screens_across(self) -> int:
        """Screens per row of the picture, which is how a cell's column and row
        become the one number the level counts in."""
        return max(1, -(-self._image.width() // max(1, self._screen.width())))

    def _screen_corner(self, column: int, row: int) -> tuple[int, int]:
        """The logical corner a screen's label hangs from: the line on its
        left and top edges, as :func:`label_box` takes them."""
        mag = self._magnification
        return (
            self._after_line(mag.edge(column * self._screen.width())),
            self._after_line(mag.edge(row * self._screen.height())),
        )

    def _after_line(self, physical: int) -> int:
        """The logical edge a label inside a line at ``physical`` hangs from:
        one short of the first logical pixel wholly past the line, which is
        where :func:`label_box` puts the box. The line's own column on an
        unscaled screen."""
        return self._magnification.logical_ceil(physical + 1) - 1

    def _label_metrics(self) -> QFontMetrics:
        """The font the labels are drawn in, measured. The widget's own at the
        labels' fixed point size -- what a painter would hand back, asked for
        without one."""
        return QFontMetrics(_label_font(self.font()))

    def _screen_label_text(self, screen: int) -> str:
        """What one screen's box says: its number, and its note where it has
        one."""
        note = self._screen_notes.get(screen)
        return f"{screen:02X}" if note is None else f"{screen:02X} {note}"

    # -- geometry -----------------------------------------------------------

    def _resize(self) -> None:
        """Re-fix the widget to the image's size at the current zoom.

        Fixed, not a size *hint*: the scroll area sizes its scrollbars from the
        widget's actual geometry, and a hint alone leaves the canvas stretched to
        the viewport with the image floating in a corner.

        Every logical pixel the picture's last physical one reaches into
        (:meth:`Magnification.extent`): on a scaled screen a whole physical
        zoom is rarely a whole logical one, and rounding down would leave the
        last column with nowhere to be drawn.
        """
        mag = self._magnification
        self.setFixedSize(
            QSize(
                max(1, mag.extent(self._image.width())),
                max(1, mag.extent(self._image.height())),
            )
        )

    def image_pos(self, pos: QPoint | QPointF) -> QPoint | None:
        """Map a widget position to an image pixel, or ``None`` if it is outside
        the painted area.

        **The one hit-test.** Every gesture that names a pixel -- a click, a
        hover, a drag, a resize grip, the eyedropper, a screen's label -- comes
        through here or :meth:`image_pos_within`, and both are the exact inverse
        of the draw (:meth:`Magnification.pixel`): the physical pixel under the
        point, then the image pixel drawn over it. Fractional positions are
        taken as they are, which on a scaled screen is the only way to tell two
        physical pixels of one logical one apart.

        At a reducing zoom several image pixels share one physical pixel, and
        this answers with the first of them.
        """
        mag = self._magnification
        x, y = mag.pixel(pos.x()), mag.pixel(pos.y())
        if 0 <= x < self._image.width() and 0 <= y < self._image.height():
            return QPoint(x, y)
        return None

    def image_pos_within(self, pos: QPoint | QPointF) -> QPoint:
        """The same, held inside the picture instead of refused.

        What a *drag* needs, and the reason the two are separate: a press has to
        be able to say "not on the level", while a gesture already under way has
        to keep answering after the pointer has left it. Dragging a selection
        box off the right-hand edge should catch the last column, not stop.

        An empty image has no pixel to clamp to, and answers with its origin.
        """
        mag = self._magnification
        return QPoint(
            max(0, min(self._image.width() - 1, mag.pixel(pos.x()))),
            max(0, min(self._image.height() - 1, mag.pixel(pos.y()))),
        )

    def widget_rect(self, source: QRect) -> QRectF:
        """A rectangle of image pixels where it is drawn, in the widget's own
        logical coordinates -- exactly, fractions and all, which on a scaled
        screen a whole-pixel rectangle cannot say."""
        box = self._device_rect(source)
        ratio = self._magnification.ratio
        return QRectF(
            box.x() / ratio, box.y() / ratio, box.width() / ratio, box.height() / ratio
        )

    def _device_rect(self, source: QRect) -> QRect:
        """A rectangle of image pixels, as the **physical** rectangle its draw
        covers.

        Each edge is rounded on its own and the far one is derived from the near
        one, so a reducing zoom cannot round one rectangle's width up while its
        neighbour's near edge rounds down and leave a seam between two repaints.
        """
        return physical_rect(self._magnification, source)

    # -- painting -----------------------------------------------------------

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802 - Qt override
        painter = QPainter(self)
        painter.fillRect(event.rect(), CANVAS_BACKGROUND)
        if self._image.isNull():
            return
        # Nearest-neighbour, stated rather than assumed. Qt's default happens to
        # be off, but a smoothed upscale of pixel art is wrong in a way that is
        # easy to introduce and hard to notice in a screenshot, so the canvas
        # does not rely on the default staying put. It is also what makes the
        # reducing levels honest: half a picture of pixel art is every other
        # pixel of it, not an average that shows colours the artwork never had.
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        # Draw only the exposed region, scaled from the source rectangle it came
        # from. Blitting the whole image on every partial repaint costs the full
        # rescale for a few dirty rows. Through a transform rather than into a
        # target rectangle, which is what puts every image pixel on exactly the
        # same whole number of physical pixels on a scaled screen too.
        mag = self._magnification
        target = event.rect().intersected(self.rect())
        area = physical_area(mag, target)
        first = QPoint(
            mag.pixel_of_physical(area.left()), mag.pixel_of_physical(area.top())
        )
        last = QPoint(
            mag.pixel_of_physical(area.right() + 1),
            mag.pixel_of_physical(area.bottom() + 1),
        )
        source = QRect(first, last).intersected(self._image.rect())
        draw_magnified(painter, mag, self._image, source)
        # The marks below sit on the picture's edges, which on a scaled screen
        # fall between logical pixels: they are placed and stroked in physical
        # ones, so a one-pixel line is one physical pixel and lands on the edge
        # it marks rather than beside it.
        with physical_pixels(painter, mag.ratio):
            self._draw_grid(painter, area)
            if self._show_screens and self._screen.isValid():
                self._draw_lattice(
                    painter,
                    area,
                    self._screen.width(),
                    self._screen.height(),
                    SCREEN_LINE_COLOR,
                )
        if self._show_screens and self._screen.isValid() and self._screen_labels:
            self._draw_screen_labels(painter, area)
        # Last, over both grids: a mark singles out one particular thing in the
        # level, and a lattice line through the box around it would read as part
        # of the box.
        if self._marks:
            self._draw_marks(painter, target)

    def grid_lattices(self) -> tuple[tuple[int, QColor], ...]:
        """The lattices the grid draws at this zoom, as ``(cell side in image
        pixels, color)``, fine first -- each faded by its cell's size in
        physical pixels (:func:`grid_alpha`), and left out where it would be
        too faint to see or where its cells are not a whole number of physical
        pixels and the lines would land unevenly."""
        mag = self._magnification
        drawn: list[tuple[int, QColor]] = []
        for cell, color in self._grid.levels:
            if not mag.whole(cell):
                continue
            alpha = grid_alpha(mag.edge(cell))
            if not alpha:
                continue
            faded = QColor(color)
            faded.setAlpha(alpha * color.alpha() // 255)
            drawn.append((cell, faded))
        return tuple(drawn)

    def _draw_grid(self, painter: QPainter, area: QRect) -> None:
        """Draw the current mode's lattices over ``area``, in physical pixels.

        The fine level leaves out the lines the structural one draws: faded,
        two lines on one column would mix rather than show the one that
        matters.

        One period of the whole lattice is a tile (:meth:`_grid_pattern`),
        repeated over the area anchored on the picture's corner -- inset by a
        pixel, since the picture's own top and left edges carry no line, with
        the two edge strips putting back the lines that cross them.
        """
        lattices = self.grid_lattices()
        if not lattices:
            return
        mag = self._magnification
        period = mag.edge(lcm(*(cell for cell, _ in lattices)))
        if period > GRID_PATTERN_MAX:
            for at, (cell, color) in enumerate(lattices):
                coarser = tuple(other for other, _ in lattices[at + 1 :])
                self._draw_lattice(painter, area, cell, cell, color, skip=coarser)
            return
        tile, top, left = self._grid_pattern(lattices, period)
        span_w = mag.edge(self._image.width())
        span_h = mag.edge(self._image.height())
        inside = area.intersected(QRect(1, 1, span_w - 1, span_h - 1))
        if not inside.isEmpty():
            painter.drawTiledPixmap(
                inside, tile, QPoint(inside.x() % period, inside.y() % period)
            )
        if area.top() == 0 and span_w > 1:
            strip = QRect(QPoint(max(1, area.left()), 0), QPoint(area.right(), 0))
            strip = strip.intersected(QRect(1, 0, span_w - 1, 1))
            if not strip.isEmpty():
                painter.drawTiledPixmap(strip, top, QPoint(strip.x() % period, 0))
        if area.left() == 0 and span_h > 1:
            strip = QRect(QPoint(0, max(1, area.top())), QPoint(0, area.bottom()))
            strip = strip.intersected(QRect(0, 1, 1, span_h - 1))
            if not strip.isEmpty():
                painter.drawTiledPixmap(strip, left, QPoint(0, strip.y() % period))

    def _grid_pattern(
        self, lattices: tuple[tuple[int, QColor], ...], period: int
    ) -> tuple[QPixmap, QPixmap, QPixmap]:
        """One ``period`` (physical pixels) of the lattice as a tile, and the
        strips of it the picture's top and left edges take: the lines that
        cross each edge, without the one along it.

        Filled by replacing rather than blending, so where two lines cross the
        pixel is the later lattice's colour once -- not a faded line laid over
        another, which would be darker than either.
        """
        key = (lattices, self._magnification, period)
        held = self._grid_tile
        if held is not None and held[0] == key:
            return held[1], held[2], held[3]
        mag = self._magnification
        image = QImage(period, period, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        for at, (cell, color) in enumerate(lattices):
            coarser = [mag.edge(other) for other, _ in lattices[at + 1 :]]
            step = mag.edge(cell)
            for offset in range(0, period, step):
                if any(offset % other == 0 for other in coarser):
                    continue
                painter.fillRect(QRect(offset, 0, 1, period), color)
                painter.fillRect(QRect(0, offset, period, 1), color)
        painter.end()
        # Row and column 1 carry only the lines that cross them: no lattice is
        # drawn with cells under four physical pixels (`grid_alpha`).
        tile = QPixmap.fromImage(image)
        top = QPixmap.fromImage(image.copy(0, 1, period, 1))
        left = QPixmap.fromImage(image.copy(1, 0, 1, period))
        self._grid_tile = (key, tile, top, left)
        return tile, top, left

    def _draw_lattice(
        self,
        painter: QPainter,
        area: QRect,
        cell_x: int,
        cell_y: int,
        color: QColor,
        skip: tuple[int, ...] = (),
    ) -> None:
        """Rule ``area`` (physical pixels) every ``cell_x`` and ``cell_y``
        **image** pixels in ``color`` -- each line on the physical edge the
        picture's own pixel lands on, one physical pixel wide, and none on a
        multiple of a ``skip`` cell, which a coarser lattice draws instead.
        Filled rather than stroked: a translucent stroke costs several times
        the fill of the same pixels.

        Starts at the first line inside ``area`` rather than at zero: on a large
        image most of the lattice is scrolled out of view. The lines *on* the
        picture's own edges are skipped -- there is nothing on the far side of
        one to separate it from.
        """
        mag = self._magnification
        width, height = self._image.width(), self._image.height()
        for cell, span, low, high, vertical in (
            (cell_x, width, area.left(), area.right(), True),
            (cell_y, height, area.top(), area.bottom(), False),
        ):
            cell = max(1, cell)
            start = max(1, mag.pixel_of_physical(low) // cell)
            stop = mag.pixel_of_physical(high) // cell + 1
            for line in range(start, stop + 1):
                at = line * cell
                if at >= span or any(at % other == 0 for other in skip):
                    continue
                edge = mag.edge(at)
                if not low <= edge <= high:
                    continue
                if vertical:
                    painter.fillRect(QRect(edge, area.top(), 1, area.height()), color)
                else:
                    painter.fillRect(QRect(area.left(), edge, area.width(), 1), color)

    def _draw_marks(self, painter: QPainter, area: QRect) -> None:
        """Stroke each mark's rectangle over the exposed rect.

        Pens are one device pixel wide and are never scaled, which is the whole
        point of drawing these here rather than into the picture: an outline
        painted into the image at 1:1 loses three quarters of itself the moment
        the picture is drawn at a quarter, and the zoom that fits a whole level
        on screen is exactly the one an object box is wanted at.

        A device pixel is a **physical** one. The strokes, the traced outlines
        and the ghosted pictures sit on the picture's own edges, so they are
        placed and drawn with the screen's scale undone and land on those
        edges on a scaled screen too. The labels and the antialiased marks --
        an arrow, a segment, a wedge -- are drawn in logical pixels at the same
        places, so text keeps its size and a floor keeps its meaning.

        A mark is skipped where nothing it *draws* falls in ``area`` --
        measured by :meth:`_footprint`, not by its rectangle. The widget paints
        opaquely, so a scroll repaints only the strip it exposed, and a mark
        that reaches past its rectangle -- a label's box, a line's end -- has
        to be redrawn there whether or not the rectangle is.
        """
        mag = self._magnification
        metrics: QFontMetrics | None = None
        for mark in self._marks:
            # Device pixels, unscaled: an inset separates the two lines of one
            # mark, and a magnified gap between them is not that mark magnified.
            inset = mark.inset
            box = self._device_rect(mark.rect)
            # Qt strokes a rectangle *through* the far edge of the QRect it is
            # given, one pixel past the box; taking that pixel back keeps the
            # outline inside the thing it is outlining.
            rect = box.adjusted(inset, inset, -inset - 1, -inset - 1)
            if rect.width() < 0 or rect.height() < 0:
                continue
            if mark.label and metrics is None:
                metrics = self._label_metrics()
            if not self._footprint(mark, rect, metrics).intersects(area):
                continue
            if mark.image is not None and not mark.image.isNull():
                # Under the line, so an outline is never half-hidden by the
                # picture it surrounds. Nearest-neighbour and stated, for the
                # reason `paintEvent` states it for the level itself.
                with physical_pixels(painter, mag.ratio):
                    painter.setOpacity(mark.opacity)
                    painter.setRenderHint(
                        QPainter.RenderHint.SmoothPixmapTransform, False
                    )
                    painter.drawImage(box, mark.image)
            if mark.label:
                edge_x, edge_y = self._label_edges(mark, rect)
                draw_label(
                    painter,
                    mark.label,
                    edge_x,
                    edge_y,
                    mark.color,
                    bottom=mark.label_bottom,
                    right=mark.label_right,
                )
                continue
            pen = QPen(mark.color, mark.width)
            if mark.dash:
                # In pen widths, which is device pixels here, so the pattern is
                # the same rhythm wherever the picture is scrolled to.
                dash = self._mark_scale(mark.dash, floor=2)
                pen.setDashPattern((dash, dash))
                pen.setCapStyle(Qt.PenCapStyle.FlatCap)
            painter.setPen(pen)
            if mark.wedge:
                self._draw_wedge(
                    painter,
                    mark.wedge * mag.logical,
                    self._logical_box(box),
                    mark.color,
                )
            elif mark.arrow is not None:
                self._draw_arrow(painter, mark.arrow, self._logical_box(box))
            elif mark.line is not None:
                self._draw_segment(
                    painter, mark.line, self._logical_box(box), mark.line_cap
                )
            else:
                with physical_pixels(painter, mag.ratio):
                    if mark.cells:
                        painter.drawPath(self._outline_of(mark.cells))
                    else:
                        painter.drawRect(rect)

    def _logical_box(self, box: QRect) -> QRectF:
        """A physical rectangle in the widget's logical coordinates, exactly --
        where an antialiased mark is laid out."""
        ratio = self._magnification.ratio
        return QRectF(
            box.x() / ratio, box.y() / ratio, box.width() / ratio, box.height() / ratio
        )

    def _label_edges(self, mark: Mark, rect: QRect) -> tuple[int, int]:
        """The logical edges a mark's label hangs from, given the physical
        rectangle its outline is stroked on: just inside the stroke at the
        near corner, just short of it at the far one -- the stroke's own
        column and row on an unscaled screen."""
        mag = self._magnification
        edge_x = (
            mag.logical_floor(rect.right())
            if mark.label_right
            else self._after_line(rect.left())
        )
        edge_y = (
            mag.logical_floor(rect.bottom())
            if mark.label_bottom
            else self._after_line(rect.top())
        )
        return edge_x, edge_y

    def _footprint(
        self, mark: Mark, rect: QRect, metrics: QFontMetrics | None
    ) -> QRect:
        """The logical pixels ``mark`` draws on -- what culling asks about.

        ``rect`` is the inset physical rectangle the outline is stroked on. A
        label hangs its box off a corner of it and is as wide as its text; a
        line runs its extent through the centre and ends in a ring; every
        other mark stays inside the rectangle it is given.
        """
        mag = self._magnification
        if mark.label:
            assert metrics is not None
            edge_x, edge_y = self._label_edges(mark, rect)
            return label_box(
                metrics,
                mark.label,
                edge_x,
                edge_y,
                bottom=mark.label_bottom,
                right=mark.label_right,
            )
        if mark.line is not None:
            device = logical_rect(mag, self._device_rect(mark.rect))
            half_x = abs(mark.line[0]) * mag.logical / 2
            half_y = abs(mark.line[1]) * mag.logical / 2
            reach = 0.0
            if mark.line_cap:
                reach = max(CAP_FLOOR, mark.line_cap * mag.logical)
            grow = ceil(max(half_x, half_y) + reach + mark.width)
            return device.adjusted(-grow, -grow, grow, grow)
        return logical_rect(mag, rect.adjusted(0, 0, 1, 1))

    def _draw_segment(
        self,
        painter: QPainter,
        extent: tuple[float, float],
        box: QRectF,
        cap: float = 0.0,
    ) -> None:
        """A straight stroke of ``extent`` image pixels through ``box``'s
        centre -- a :attr:`Mark.line` -- ending in a ring of ``cap``
        image pixels where it stops.

        Antialiased for the arrow's reason: most of what this draws is
        diagonal. The ring is drawn here, in the pen and the pass the line
        is, because it is the line's **end** rather than a mark beside it:
        the two share a centre by construction, and nothing can order them
        apart or give one a colour the other has not got.
        """
        zoom = self._magnification.logical
        center = box.center()
        half_x = extent[0] * zoom / 2
        half_y = extent[1] * zoom / 2
        pen = painter.pen()
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        far = QPointF(center.x() + half_x, center.y() + half_y)
        painter.drawLine(QPointF(center.x() - half_x, center.y() - half_y), far)
        if cap:
            reach = max(CAP_FLOOR, cap * zoom)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(far, reach, reach)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)

    @staticmethod
    def _draw_wedge(
        painter: QPainter, reach: float, box: QRectF, color: QColor
    ) -> None:
        """A filled right triangle in ``box``'s top-right corner, its legs
        ``reach`` logical pixels long -- a :attr:`Mark.wedge`.

        The same treatment the tile palette paints into a thumbnail's corner,
        so one shape means one thing in both keys: the fill over a hairline
        black outline, which is what keeps it read over artwork of any
        colour. Antialiased for the arrow's reason -- the hypotenuse is a
        diagonal.

        Held to a floor so a reduced map keeps a mark rather than a speck --
        and the outline goes at that size, where a hairline around three
        pixels of triangle is most of the triangle: what has to survive the
        reducing zooms is the hue, not the edge around it.
        """
        reach = max(WEDGE_FLOOR, min(reach, box.width(), box.height()))
        right, top = box.x() + box.width(), box.y()
        wedge = QPolygonF(
            [
                QPointF(right - reach, top),
                QPointF(right, top),
                QPointF(right, top + reach),
            ]
        )
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(
            QPen(MARK_OUTLINE, 1.0) if reach >= WEDGE_OUTLINED else Qt.PenStyle.NoPen
        )
        painter.setBrush(color)
        painter.drawPolygon(wedge)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)

    @staticmethod
    def _draw_arrow(
        painter: QPainter, direction: tuple[float, float], box: QRectF
    ) -> None:
        """A small vector arrow filling ``box``: a shaft with an open head,
        pointing along ``direction``.

        Antialiased, unlike the rectangle strokes: a diagonal head stroke
        aliases into stairsteps at the one-pixel weights marks draw at,
        where a rectangle's axis-aligned lines cannot. The geometry scales
        with the picture -- the rect is image pixels like every mark's --
        while the stroke keeps the mark's fixed weight, which is what
        makes it read as a mark about the map rather than pixels in it.
        """
        dx, dy = direction
        length = (dx * dx + dy * dy) ** 0.5
        if not length:
            return
        dx, dy = dx / length, dy / length
        center = box.center()
        # Held to a floor so the reducing zooms leave a mark, not a speck.
        half = max(2.5, min(box.width(), box.height()) / 2)
        tip = QPointF(center.x() + dx * half, center.y() + dy * half)
        pen = painter.pen()
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.drawLine(QPointF(center.x() - dx * half, center.y() - dy * half), tip)
        # The head: the tip's two strokes, swept 45 degrees back from it.
        sweep = half * 0.65
        for side in (-1.0, 1.0):
            painter.drawLine(
                tip,
                QPointF(
                    tip.x() + (-dx + side * dy) * sweep,
                    tip.y() + (-dy - side * dx) * sweep,
                ),
            )
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)

    def _outline_of(self, cells: tuple[QRect, ...]) -> QPainterPath:
        """The boundary of a set of blocks, in physical pixels.

        United as a path rather than stroked cell by cell, so the edges two
        neighbouring blocks share are not drawn: a run of forty ledge blocks is
        one outline, not forty boxes. ``simplified`` is what merges them.

        The line lands on the union's outer edge rather than one pixel inside
        it, unlike a rectangle mark -- which is the right reading for an
        outline that surrounds a region rather than marking one rectangle.
        """
        path = QPainterPath()
        for cell in cells:
            path.addRect(self._device_rect(cell))
        return path.simplified()

    def _mark_scale(self, length: int, floor: int = 1) -> int:
        """A mark length in image pixels, in physical pixels.

        Scaled with the picture so a magnified mark keeps its proportions,
        but never below ``floor``: the reducing zooms would otherwise round a
        dash away to nothing, which is the failure this whole path exists to
        avoid.
        """
        return max(floor, self._magnification.edge(length)) if length else 0

    def _draw_screen_labels(self, painter: QPainter, area: QRect) -> None:
        """The screens' numbers, each in the corner its lines meet at, over
        ``area`` (physical pixels).

        Not suppressed at low zoom, unlike the lattice: one line every 256
        pixels of level is still sparse at a quarter, and the zooms that fit a
        whole level on screen are exactly where its boundaries matter most.
        The lines themselves are :meth:`_draw_lattice`'s, in physical pixels;
        the labels are text and keep the widget's logical size, hung from the
        logical corner just inside those lines (:meth:`_screen_corner`) --
        which is also what :meth:`screen_at_label` aims at.
        """
        mag = self._magnification
        across = self._screens_across()
        font = painter.font()
        font.setPointSize(LABEL_POINT_SIZE)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        width, height = self._screen.width(), self._screen.height()
        columns = range(
            mag.pixel_of_physical(area.left()) // width,
            mag.pixel_of_physical(area.right()) // width + 1,
        )
        rows = range(
            mag.pixel_of_physical(area.top()) // height,
            mag.pixel_of_physical(area.bottom()) // height + 1,
        )
        for column in columns:
            for row in rows:
                left, top = self._screen_corner(column, row)
                self._draw_screen_label(
                    painter, metrics, row * across + column, left, top
                )

    def _draw_screen_label(
        self, painter: QPainter, metrics, screen: int, left: int, top: int
    ) -> None:
        """One screen's number, in a filled box in its top-left corner.

        The box sits just inside the boundary rather than on it, so the line and
        the label read as one object without the label hiding the corner the
        eye is using to place it.
        """
        note = self._screen_notes.get(screen)
        draw_label(
            painter,
            self._screen_label_text(screen),
            left,
            top,
            SCREEN_LINE_COLOR if note is None else SCREEN_NOTE_COLOR,
            metrics=metrics,
        )

    # -- input --------------------------------------------------------------

    # Every handler hands on the position as Qt reports it, fractions and all:
    # on a scaled screen two physical pixels share a logical one, and rounding
    # the point first would aim a click at the pixel beside the one under it.

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt override
        self.move_to(event.position())

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt override
        # The two side buttons are nobody's here: they walk the trail, which is
        # the window's, and are left *ignored* so Qt carries them up to it
        # rather than stopping them on the picture.
        if event.button() in SIDE_BUTTONS:
            event.ignore()
            return
        self.press_at(event.position(), event.button(), event.modifiers())

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt override
        # Declined here for the reason a press is, and it is the *second* tap
        # of a hurried pair that arrives as this: swallowing it would make the
        # second one go nowhere.
        if event.button() in SIDE_BUTTONS:
            event.ignore()
            return
        self.double_click_at(event.position(), event.button(), event.modifiers())

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt override
        self.release_at(event.position(), event.button())

    # The three below are public because the widget is not the whole surface: the
    # canvas is exactly as big as its image, so the gray around a level belongs
    # to the view, which hands gestures made there to these in the canvas's own
    # coordinates. One surface, and one place that decides what a press, a drag
    # and a release on it amount to.

    def press_at(
        self,
        pos: QPoint | QPointF,
        button: Qt.MouseButton,
        modifiers: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier,
    ) -> None:
        """Begin a gesture at widget position ``pos``, wherever it was made.

        Nothing is emitted yet for a left or right press, because what either
        *is* is not known until it ends: a press that stays put is a click and
        one that travels is a drag, and the difference is only visible in
        hindsight. The middle button is the view's, which pans with it, and
        is dropped here.

        A right press is tracked wherever it lands, with no pixel when it has
        none: picking up nothing is how a tool is put down, and the surround
        is the reliable place to find nothing.

        While a gesture is in flight, every other button is dropped: a second
        press must not steal the state out from under a stroke that has not
        ended yet, and whatever it would have meant is not worth guessing at
        mid-gesture.
        """
        if self._press is not None:
            return
        if button not in (Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton):
            return
        self._button = button
        self._press = QPointF(pos)
        self._press_at = self.image_pos(pos)
        self._press_within = self.image_pos_within(pos)
        self._modifiers = modifiers
        self._dragging = False

    def double_click_at(
        self,
        pos: QPoint | QPointF,
        button: Qt.MouseButton = Qt.MouseButton.LeftButton,
        modifiers: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier,
    ) -> None:
        """The second click of a double click, at widget position ``pos``.

        Only the number boxes answer to it, and only while they are targets: a
        box is a handle on its screen, and a double click on a handle opens
        what the handle names. The click that came first has already held the
        screen, so the pair reads as one gesture -- hold it, then go where it
        leads.

        Everywhere else the second click is another click, which is what Qt
        makes it by default and what a repeated placement or a repeated
        selection needs it to stay -- and it is *also* reported as
        :attr:`double_clicked`, so a listener can open what the clicked thing
        names without taking the click away from anyone.
        """
        if button == Qt.MouseButton.LeftButton and self._screens_selectable:
            screen = self.screen_at_label(pos)
            if screen is not None:
                self.screen_activated.emit(screen)
                return
        if button == Qt.MouseButton.LeftButton:
            image = self.image_pos(pos)
            if image is not None:
                self.double_clicked.emit(image, modifiers)
        self.press_at(pos, button, modifiers)

    def move_to(self, pos: QPoint | QPointF) -> None:
        """Follow the pointer to widget position ``pos``.

        Two things at once, because one movement is both: the hover readout
        every listener already had, and the drag that a held button turns it
        into. A drag begins the moment the pointer has travelled
        :data:`DRAG_THRESHOLD`, and from then on the position is **clamped into
        the picture** -- a marquee dragged past the edge of the level should
        reach the edge rather than stop reporting.
        """
        image = self.image_pos(pos)
        if image is None:
            self.cursor_left.emit()
        else:
            self.cursor_moved.emit(image)
        if self._press is None:
            return
        if not self._dragging:
            travelled = QPointF(pos) - self._press
            if max(abs(travelled.x()), abs(travelled.y())) < DRAG_THRESHOLD:
                return
            self._dragging = True
            if self._button == Qt.MouseButton.RightButton:
                self.right_drag_begun.emit(self._press_within, self._modifiers)
            else:
                self.drag_begun.emit(self._press_within, self._modifiers)
        if self._button == Qt.MouseButton.RightButton:
            self.right_drag_moved.emit(self.image_pos_within(pos))
        else:
            self.drag_moved.emit(self.image_pos_within(pos))

    def release_at(
        self, pos: QPoint | QPointF, button: Qt.MouseButton | None = None
    ) -> None:
        """End the gesture: a drag if it travelled, and a click if it did not.

        Only the button that began the gesture may end it: the release of a
        button whose press was dropped mid-gesture is dropped the same way.
        ``None`` means the caller does not know which button came up and
        trusts that it is the held one.
        """
        if button is not None and self._press is not None and button != self._button:
            return
        press, dragging, image = self._press, self._dragging, self._press_at
        button = self._button
        self._press, self._press_at, self._dragging = None, None, False
        if press is None:
            return
        if dragging:
            if button == Qt.MouseButton.RightButton:
                self.right_drag_ended.emit(self.image_pos_within(pos))
            else:
                self.drag_ended.emit(self.image_pos_within(pos))
            return
        # A click is reported from where it was *pressed*, not released: within
        # the threshold the two are the same block anyway, and the press is the
        # position the person aimed at.
        if button == Qt.MouseButton.RightButton:
            self.right_clicked.emit(image, self._modifiers)
            return
        if self._screens_selectable:
            screen = self.screen_at_label(press)
            if screen is not None:
                self.screen_clicked.emit(screen)
                return
        if image is None:
            self.clicked_away.emit(self._modifiers)
        else:
            self.clicked.emit(image, self._modifiers)

    def leaveEvent(self, event) -> None:  # noqa: N802, ANN001 - Qt override
        self.cursor_left.emit()
        super().leaveEvent(event)
