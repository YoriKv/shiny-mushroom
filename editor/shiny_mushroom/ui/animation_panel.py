"""The Animations panel: the level's animations played on the canvas, and the
game state a person flips to see each of them.

A dock beside the palettes. Its play button is the View menu's *Play
Animations* row (one :class:`~PySide6.QtGui.QAction`), so the two cannot
disagree. Under it, what the game would set: the ON/OFF switch, the two
P-switches, the star, the timer under 100, five dragon coins -- each a
check box, since each is a state the level is in -- then a spin box for
every manual trigger the level's tables use (the frame it names), a check
box for every custom bit, and a button for every one-shot, which fires it
on the next frame as the game's own code would. Under those, every
problem the build would say about what is animated: a frame whose file the
project lacks, a BG2 or BG3 target in a level that is not compact -- each
of which the preview, like the cartridge, uploads nothing for.

It owns no state of the animation's: it says what was flipped
(:attr:`changed`, :attr:`fired`) and is told what to show
(:meth:`show_tables`, :meth:`show_frame`).
"""

from __future__ import annotations

from collections.abc import Iterable

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QCheckBox,
    QDockWidget,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from shiny_mushroom.animation_words import trigger_words
from shiny_mushroom.ui.properties import HexSpinBox
from smw_tools.level_animations import NO_TRIGGERS, TriggerKind, Triggers
from smw_tools.lunar_magic_exanimation import Trigger

OBJECT_NAME = "animations"

#: The switches, in the order the panel lists them: the field of
#: :class:`~smw_tools.level_animations.Triggers` and what it is called.
SWITCHES = (
    ("on_off", "ON/OFF switch off"),
    ("blue_p_switch", "Blue P-switch running"),
    ("silver_p_switch", "Silver P-switch running"),
    ("star", "Star running"),
    ("time_under_100", "Time under 100"),
)


class AnimationPanel(QDockWidget):
    """Play, pause and the trigger state, over the level on the canvas."""

    #: The triggers as the panel now has them.
    changed = Signal(object)
    #: A one-shot fired: its bit (0-31).
    fired = Signal(int)
    #: Start again from the capture.
    restarted = Signal()

    def __init__(self, play: QAction, parent: QWidget | None = None) -> None:
        super().__init__("Animations", parent)
        self.setObjectName(OBJECT_NAME)
        body = QWidget()
        layout = QVBoxLayout(body)
        top = QHBoxLayout()
        self._play = QToolButton()
        self._play.setDefaultAction(play)
        self._play.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        restart = QPushButton("Restart")
        restart.setToolTip("Start again from the frame the level was captured on")
        restart.clicked.connect(self.restarted)
        top.addWidget(self._play)
        top.addWidget(restart)
        top.addStretch(1)
        layout.addLayout(top)
        self._frame = QLabel()
        layout.addWidget(self._frame)

        game = QGroupBox("Game state")
        form = QVBoxLayout(game)
        self._switches: dict[str, QCheckBox] = {}
        for field, words in SWITCHES:
            box = QCheckBox(words)
            box.toggled.connect(self._said)
            form.addWidget(box)
            self._switches[field] = box
        self._coins = QCheckBox("Five dragon coins")
        self._coins.toggled.connect(self._said)
        form.addWidget(self._coins)
        layout.addWidget(game)

        self._hack = QGroupBox("Set by a hack's own code")
        self._hack_form = QFormLayout(self._hack)
        layout.addWidget(self._hack)
        self._manual: dict[int, QSpinBox] = {}
        self._custom: dict[int, QCheckBox] = {}

        self._problems = QLabel()
        self._problems.setWordWrap(True)
        self._problems.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        layout.addWidget(self._problems)
        layout.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)
        self.setWidget(scroll)
        self._quiet = False
        self._base = NO_TRIGGERS
        self.show_tables((), ())

    # -- what is shown ---------------------------------------------------------

    def show_tables(self, triggers: Iterable[int], problems: Iterable[str]) -> None:
        """The controls for the triggers ``triggers`` names past the game's
        own, and ``problems`` under them."""
        used = sorted({Trigger(n) for n in triggers}, key=lambda t: t.number)
        self._quiet = True
        while self._hack_form.rowCount():
            self._hack_form.removeRow(0)
        self._manual, self._custom = {}, {}
        for trigger in used:
            words = trigger_words(trigger.number)
            if trigger.kind is TriggerKind.MANUAL:
                box = HexSpinBox(2)
                box.setRange(0, 255)
                box.setValue(self._base.manual[trigger.index])
                box.setToolTip(
                    f"The frame manual trigger {trigger.index} names: the game "
                    "shows it when the number changes"
                )
                box.valueChanged.connect(self._said)
                self._hack_form.addRow(f"{words}, frame", box)
                self._manual[trigger.index] = box
            elif trigger.kind is TriggerKind.CUSTOM:
                box = QCheckBox(words)
                box.setChecked(bool(self._base.custom >> trigger.index & 1))
                box.toggled.connect(self._said)
                self._hack_form.addRow(box)
                self._custom[trigger.index] = box
            elif trigger.kind is TriggerKind.ONE_SHOT:
                button = QPushButton(f"Fire {words.lower()}")
                button.setToolTip("Plays its frames once, from the next frame")
                button.clicked.connect(
                    lambda _c=False, bit=trigger.index: self.fired.emit(bit)
                )
                self._hack_form.addRow(button)
        self._hack.setVisible(self._hack_form.rowCount() > 0)
        said = list(problems)
        self._problems.setText(
            "Not animated, as on the cartridge:\n" + "\n".join(f"- {p}" for p in said)
            if said
            else ""
        )
        self._problems.setVisible(bool(said))
        self._quiet = False

    def show_frame(self, counter: int, frames: int) -> None:
        self._frame.setText(f"Frame counter ${counter:02X}, {frames} frames played")

    def set_triggers(self, triggers: Triggers) -> None:
        """Show ``triggers`` -- the capture's manual frames and custom bits
        -- without saying it back."""
        self._base = triggers
        self._quiet = True
        for field, box in self._switches.items():
            box.setChecked(bool(getattr(triggers, field)))
        self._coins.setChecked(triggers.dragon_coins >= 5)
        for n, box in self._manual.items():
            box.setValue(triggers.manual[n])
        for n, box in self._custom.items():
            box.setChecked(bool(triggers.custom >> n & 1))
        self._quiet = False

    # -- what is said ----------------------------------------------------------

    @property
    def triggers(self) -> Triggers:
        manual = list(self._base.manual)
        for n, box in self._manual.items():
            manual[n] = box.value()
        custom = self._base.custom
        for n, box in self._custom.items():
            custom = custom | 1 << n if box.isChecked() else custom & ~(1 << n)
        values = {field: box.isChecked() for field, box in self._switches.items()}
        return Triggers(
            **values,
            dragon_coins=5 if self._coins.isChecked() else 0,
            manual=tuple(manual),
            custom=custom & 0xFFFF,
        )

    def _said(self, *_args: object) -> None:
        if not self._quiet:
            self.changed.emit(self.triggers)
