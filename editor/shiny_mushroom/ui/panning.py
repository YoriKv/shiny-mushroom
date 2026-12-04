"""Middle-drag, or hold space and drag: the pan every scrolled picture in the
editor offers.

The level's viewport (:mod:`~shiny_mushroom.ui.canvas_view`) and every
magnified sheet (:class:`~shiny_mushroom.ui.zooming.ZoomedArea`) are scroll
areas over a picture larger than the window onto it, and both move the
paper the same way. What that takes -- the button, the key, the drag, the
hand on the pointer, and the application-wide watch that arms the key -- is
written once here, and a subclass adds only what its picture needs: the
cursor the picture wears when the hand is not over it (:meth:`PanningArea
._picture_cursor`), and any further navigation it answers before a gesture
reaches the picture (:meth:`PanningArea._navigate`).

**Two ways to grab the paper.** The middle button is never an edit, so a
drag with it pans by itself. The left button is how every edit is expressed,
so it pans only while space is held -- the held key is what distinguishes
moving the paper from drawing on it, the same reason image editors settled
on it. Either way the pan's events never reach the picture, so a pan can
never be mistaken for a click; and a middle press made while another button
is down is left alone, so it cannot cut into a stroke in flight.

**A pan lasts only while its button is down.** Its release can go astray --
a dialog opening mid-drag, an alt-tab with the button held -- so the drag
also ends on a move that no longer carries the button, and whenever the view
loses the focus or the window or application loses activation.

**The pointer arms it, not the focus.** Reaching for space is not a claim on
the keyboard, and a press that lands on the zoom box or the level picker
instead would leave the gesture silently dead: the drag that follows takes
focus, but the key that would have armed it has already been spent
elsewhere, and no second press arrives while it is still held. So the key is
watched for the whole application and claimed whenever the pointer is over
this view -- which is the rule every image editor already behaves by, and
the one a hand cursor appearing under the pointer describes. A hold so
claimed is owned until it is let go: the release is taken wherever the
pointer has gone since, and the window deactivating out from under it ends
it, as does the focus leaving.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QEvent, QObject, QPoint, Qt
from PySide6.QtGui import QCursor, QKeyEvent, QMouseEvent
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QLineEdit,
    QPlainTextEdit,
    QScrollArea,
    QTextEdit,
    QWidget,
)


def types_text(widget: QWidget | None) -> bool:
    """Whether ``widget`` is one a key is typed into: a line, a number box,
    an editable dropdown, a text area."""
    if isinstance(widget, QComboBox):
        return widget.isEditable()
    return isinstance(widget, (QLineEdit, QAbstractSpinBox, QTextEdit, QPlainTextEdit))


class PanningArea(QScrollArea):
    """A scroll area whose content is panned by a middle-drag, or by holding
    space and dragging.

    The picture is whatever :meth:`setWidget` was handed. A subclass that
    wants the picture's own gestures handled somewhere other than the
    picture overrides the three mouse handlers and asks :meth:`_navigate`
    first, as the level's viewport does for its surround.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        # Click and tab both have to be able to land here, or space arrives at
        # whatever else took focus - the level bar's spin box, most likely - and
        # panning silently does nothing.
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        # The pan: whether space is down, where a drag began in screen
        # pixels, the button dragging and the scroll it began from, and
        # whether the application's keys are being watched -- see
        # :meth:`_watch_the_keyboard`.
        self._pan_held = False
        self._pan_origin: QPoint | None = None
        self._pan_button = Qt.MouseButton.NoButton
        self._pan_scroll = (0, 0)
        self._watching = False
        # What answers the keys the pointer aims -- see
        # :meth:`set_pointer_keys`.
        self._pointer_keys: Callable[[QKeyEvent], bool] | None = None

    # -- the state ------------------------------------------------------------

    @property
    def panning(self) -> bool:
        """Whether a pan drag is in progress."""
        return self._pan_origin is not None

    @property
    def pan_held(self) -> bool:
        """Whether space is down over this view."""
        return self._pan_held

    def _set_pan_held(self, held: bool) -> None:
        self._pan_held = held
        # Letting go of space ends the drag it armed; a middle-drag never
        # needed the key, so it carries on.
        if not held and self._pan_button == Qt.MouseButton.LeftButton:
            self._pan_origin = None
        self._watch_the_keyboard()
        self._apply_cursor()

    def _end_pan(self) -> None:
        """End a drag in progress, whichever button began it; the key, if
        held, stays held."""
        if self._pan_origin is None:
            return
        self._pan_origin = None
        self._watch_the_keyboard()
        self._apply_cursor()

    # -- the key ----------------------------------------------------------------

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 - Qt override
        # Auto-repeat ignored on both edges: holding space is one gesture, and
        # the repeats would otherwise re-arm it between a press and its release.
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._set_pan_held(True)
            event.accept()
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event: QKeyEvent) -> None:  # noqa: N802 - Qt override
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._set_pan_held(False)
            event.accept()
            return
        super().keyReleaseEvent(event)

    def focusOutEvent(self, event) -> None:  # noqa: N802, ANN001 - Qt override
        # The release of a key held while the window changes goes to whatever
        # took focus, so a space held across an alt-tab would still read as held
        # on the way back - with the hand cursor to match. A drag's button
        # release goes astray the same way.
        self._end_pan()
        self._set_pan_held(False)
        super().focusOutEvent(event)

    def enterEvent(self, event) -> None:  # noqa: N802, ANN001 - Qt override
        super().enterEvent(event)
        self._watch_the_keyboard()

    def leaveEvent(self, event) -> None:  # noqa: N802, ANN001 - Qt override
        super().leaveEvent(event)
        self._watch_the_keyboard()

    def _watch_the_keyboard(self) -> None:
        """Listen to the whole application's keys, or stop listening.

        A filter on the application is asked about **every event of every
        object** in the program -- building one table editor's worth of
        cells is tens of thousands of them -- and each question costs a
        call out of Qt and into Python whatever the answer. So the filter
        is only installed while it could say yes.

        Which is: while the pointer is on this view, the condition
        :meth:`_claim_space_elsewhere` already puts on the press; or while
        a hold claimed that way, or a drag, is still down, since the release
        is owned wherever the pointer has gone since, and so is the window
        or the application deactivating out from under it.
        """
        wanted = self._pan_held or self.panning or self.underMouse()
        if wanted == self._watching:
            return
        application = QApplication.instance()
        if application is None:
            return
        self._watching = wanted
        if wanted:
            application.installEventFilter(self)
        else:
            application.removeEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        """Intercept the picture's own input, and space aimed anywhere else.

        A widget inside a scroll area gets the mouse itself, so without this
        the view would only ever see gestures made on the gray surround.
        ``setWidget`` already installs this filter for the scroll area's own
        bookkeeping (resizes, layout requests); the base call keeps that
        working.

        This is also installed on the application, so ``watched`` is usually
        some widget with no connection to the picture at all. Everything
        below says no to those quickly and hands them back untouched.
        """
        kind = event.type()
        if kind in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            if self._claim_space_elsewhere(watched, event):
                return True
            if kind == QEvent.Type.KeyPress and self._claim_key_elsewhere(
                watched, event
            ):
                return True
        elif (
            kind == QEvent.Type.WindowDeactivate and watched is self.window()
        ) or kind == QEvent.Type.ApplicationDeactivate:
            # The release of a key or a button held across an alt-tab is
            # delivered to whatever the next window is, so it never comes back
            # here. Focus covers only the case where the view had it; this
            # covers the rest.
            self._end_pan()
            self._set_pan_held(False)
        elif watched is self.widget() and self._navigate(event):
            return True
        return super().eventFilter(watched, event)

    def _claim_space_elsewhere(self, watched: QObject, event: QKeyEvent) -> bool:
        """Take a space press aimed at another widget, when this view is what
        the pointer is on.

        Declined unless every one of these holds, which is what stops it being a
        keyboard grab over the whole application:

        - it is space, and not the auto-repeat of a press already claimed;
        - the key was going to *this window* -- so a dialog, a menu and an open
          dropdown all keep their own space;
        - this view does not already have the key, in which case Qt's own
          delivery is the right path and :meth:`keyPressEvent` handles it;
        - the pointer is over this view.

        The last is asked of the **press only**. A hold claimed here is owned
        until it is let go, or moving the pointer off the picture mid-gesture
        would eat the release and leave the hand stuck open.
        """
        if event.key() != Qt.Key.Key_Space or event.isAutoRepeat():
            return False
        if self.hasFocus() or not self._in_this_window(watched):
            return False
        if event.type() == QEvent.Type.KeyRelease:
            if not self._pan_held:
                return False
            self._set_pan_held(False)
            return True
        if not self.underMouse():
            return False
        self._set_pan_held(True)
        return True

    def set_pointer_keys(self, handler: Callable[[QKeyEvent], bool] | None) -> None:
        """Have ``handler`` answer key presses aimed at other widgets of this
        window while the pointer is over this view, reporting whether it took
        each -- the keys that act where the pointer is.

        Claimed on the terms :meth:`_claim_space_elsewhere` puts on space,
        and one more: a widget being typed into keeps its keys. With this
        view holding the keyboard the handler is not asked; whoever handles
        the view's own keys answers them.
        """
        self._pointer_keys = handler

    def _claim_key_elsewhere(self, watched: QObject, event: QKeyEvent) -> bool:
        if self._pointer_keys is None or event.key() == Qt.Key.Key_Space:
            return False
        if self.hasFocus() or not self._in_this_window(watched):
            return False
        if not self.underMouse() or types_text(QApplication.focusWidget()):
            return False
        return self._pointer_keys(event)

    def _in_this_window(self, watched: QObject) -> bool:
        window = self.window()
        return isinstance(watched, QWidget) and (
            watched is window or window.isAncestorOf(watched)
        )

    # -- the cursor -------------------------------------------------------------

    def _picture_cursor(self) -> QCursor | Qt.CursorShape | None:
        """What the picture wears while the hand is not over it: a cursor to
        set, or ``None`` for the picture's own default. A subclass answers
        with whatever its picture is offering."""
        return None

    def _apply_cursor(self) -> None:
        """Show the pan state on the pointer, over both the picture and the
        surround -- and what the picture offers where it does not."""
        picture = self.widget()
        if self.panning:
            shape = Qt.CursorShape.ClosedHandCursor
        elif self._pan_held:
            shape = Qt.CursorShape.OpenHandCursor
        else:
            # The picture's own, so only the picture: there is no edge to take
            # hold of out on the gray, and a resize cursor over it would be
            # offering a gesture that is not there.
            self.viewport().unsetCursor()
            if picture is not None:
                own = self._picture_cursor()
                if own is None:
                    picture.unsetCursor()
                else:
                    picture.setCursor(own)
            return
        self.viewport().setCursor(shape)
        if picture is not None:
            picture.setCursor(shape)

    # -- the drag ---------------------------------------------------------------

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt override
        if not self._navigate(event):
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt override
        if not self._navigate(event):
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt override
        if not self._navigate(event):
            super().mouseReleaseEvent(event)

    def _navigate(self, event: QEvent) -> bool:
        """Handle ``event`` as navigation, reporting whether it was consumed.

        The pan alone here; a subclass with more to answer -- the level
        viewport's wheel zoom -- extends it.
        """
        kind = event.type()
        # The second press of a quick pair arrives as a double click, and is
        # as much the start of a drag as the first.
        pressed = kind in (
            QEvent.Type.MouseButtonPress,
            QEvent.Type.MouseButtonDblClick,
        )
        if pressed and self.panning:
            # Another button mid-pan: dropped, as its release will be.
            return True
        if pressed:
            return self._begin_pan(event)
        if kind == QEvent.Type.MouseMove and self.panning:
            if not event.buttons() & self._pan_button:
                # Its release went astray: the drag is over, and this move is
                # an ordinary one over the picture.
                self._end_pan()
                return False
            self._pan_to(event)
            return True
        if kind == QEvent.Type.MouseButtonRelease and self.panning:
            if event.button() == self._pan_button:
                # The drag ends; the key does not. Letting go of the button
                # with space still down leaves the hand open, ready for the
                # next one.
                self._end_pan()
            return True
        return False

    def _pans(self, event: QMouseEvent) -> bool:
        """Whether ``event``'s press grabs the paper: the middle button on its
        own, or the left one while space is held."""
        button = event.button()
        if button == Qt.MouseButton.MiddleButton:
            return not event.buttons() & ~Qt.MouseButton.MiddleButton
        return self._pan_held and button == Qt.MouseButton.LeftButton

    def _begin_pan(self, event: QMouseEvent) -> bool:
        # Any click in the view is also a claim on the keyboard: the picture is
        # what the user is working in, so space has to reach here afterwards.
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        if not self._pans(event):
            return False
        self._pan_button = event.button()
        # Screen coordinates, and the scroll offsets they started from, so the
        # drag stays continuous where it crosses between the image and the
        # surround - and so it cannot chase itself as the content moves under
        # the pointer.
        self._pan_origin = event.globalPosition().toPoint()
        self._pan_scroll = (
            self.horizontalScrollBar().value(),
            self.verticalScrollBar().value(),
        )
        # Watched until it ends, for the deactivation that would strand it.
        self._watch_the_keyboard()
        self._apply_cursor()
        return True

    def _pan_to(self, event: QMouseEvent) -> None:
        delta = event.globalPosition().toPoint() - self._pan_origin
        # Subtracted: the content follows the pointer, which means the window
        # onto it moves the other way.
        self.horizontalScrollBar().setValue(self._pan_scroll[0] - delta.x())
        self.verticalScrollBar().setValue(self._pan_scroll[1] - delta.y())


__all__ = ["PanningArea"]
