"""What every page of the offer dock shares: the one thing in hand.

A page offers things to place and holds at most one of them. It emits what was
picked and does nothing else -- no document, no canvas, no placing -- so the
hand is the same few lines whatever is on offer: arming is idempotent and
announced, putting down is silent, and a hint line says which of the two the
page is in. A subclass keeps what is its own: what it offers, what its hint
says, and how its picker shows that nothing is picked.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QLabel, QWidget

from shiny_mushroom.tile_clipboard import GridStamp


class OfferPage(QWidget):
    """A widget that offers things to place and holds one of them in hand.

    The subclass lays out :attr:`_hint` with the rest of its widgets, and
    answers :meth:`_hint_text` and :meth:`_clear_selection`.
    """

    #: The user put something in hand. Carries it -- what kind of thing is the
    #: subclass's to say.
    armed = Signal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._held: Any = None
        self._hint = QLabel()
        self._hint.setWordWrap(True)

    @property
    def held(self) -> Any:
        """What is in hand, exactly as :attr:`armed` said it, or ``None``."""
        return self._held

    @property
    def hint(self) -> str:
        """What the hint line says. The page's own state, for tests."""
        return self._hint.text()

    def arm(self, payload: Any) -> None:
        """Put ``payload`` in hand and say so; ``None`` is :meth:`disarm`, so
        putting down takes the picker's highlight with it.

        Idempotent, which is what lets a click and a press of Enter both
        arrive at the same row without the second one undoing the first.
        """
        if payload is None:
            self.disarm()
            return
        if payload == self._held:
            return
        self._held = payload
        self._show_state()
        self.armed.emit(payload)

    def disarm(self) -> None:
        """Put down what is in hand, **without saying so**.

        What the window calls once a placement has been made or cancelled: it
        already knows, and an :attr:`armed` round trip back into it would be
        the page telling it what it had just decided.
        """
        self._held = None
        self._clear_selection()
        self._show_state()

    def _arm_region(
        self,
        entries: Iterable[tuple[int, int, int]],
        width: int,
        height: int,
        leaf: Callable[[int], object],
    ) -> None:
        """Arm a rectangle a right drag swept off the picker, whole: each
        ``(dx, dy, number)`` cell as the ``leaf`` its number makes."""
        self.arm(
            GridStamp(
                tuple((dx, dy, leaf(number)) for dx, dy, number in entries),
                width,
                height,
            )
        )

    def _show_state(self) -> None:
        """Put what is in hand, or what is missing, on the hint line."""
        self._hint.setText(self._hint_text())

    def _hint_text(self) -> str:
        """The hint line for what is on offer and what is in hand."""
        raise NotImplementedError

    def _clear_selection(self) -> None:
        """Show that nothing is picked. In a list the current row goes with
        the selection (:func:`clear_picked`)."""
        raise NotImplementedError


def clear_picked(view: Any) -> None:
    """Leave a list with no row picked: neither selected nor current.

    A list keeps a current item that is not selected, and Enter on it means
    "this one" -- so leaving it behind would let a keypress re-arm the thing
    just put down.
    """
    view.clearSelection()
    view.setCurrentItem(None)


__all__ = ["OfferPage", "clear_picked"]
