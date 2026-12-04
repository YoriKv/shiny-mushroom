"""The search bar: find an object or a sprite anywhere in the project.

Along the bottom of the window rather than in a dialog, because a search here is
not a question asked once -- it is stepped through. Every answer moves the
canvas to a different level, and a modal that had to be dismissed to see what it
found and reopened to find the next one would be in the way of the only thing
anybody does with it.

The bar owns **where in the results you are** and nothing else. It is handed a
:class:`~shiny_mushroom.index.LevelIndex`, works out which occurrences match,
and asks for one; getting there -- loading a level, selecting the record,
scrolling to it -- belongs to whoever owns the document, exactly as picking a
level does in :mod:`~shiny_mushroom.ui.level_bar`. The index moves under it as
the project does (:mod:`shiny_mushroom.live_index`), and :meth:`FindBar.refresh`
runs the same search again without losing the place.

Three kinds, because an id means three different things: ``$0E`` is a tileset
object, an extended object and a sprite at once, and none of the three is in the
same place as the others. The query is an id or a name, within the kind chosen.
"""

from __future__ import annotations

import re

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QComboBox, QLabel, QLineEdit, QMenu, QToolButton, QWidget

from shiny_mushroom.hexnum import hexnum
from shiny_mushroom.index import LevelIndex, Occurrence, SearchKind
from shiny_mushroom.ui.icons import Icon
from shiny_mushroom.ui.toolbars import IconBar
from shiny_mushroom.words import counted

#: What reads as an id rather than a name: one or two hex digits, or any hex
#: number behind the ``$`` the rest of the app writes them with. Everything
#: else is a name. Two digits is every id there is, and no object or sprite
#: name is two letters long, so "$1F", "1f" and "C7" stay ids exactly as when
#: the box took nothing else.
ID_PATTERN = r"\$[0-9A-Fa-f]*|[0-9A-Fa-f]{1,2}"

#: Wide enough for a few words of a name; an id is still the common case.
QUERY_WIDTH = 160

#: What the readout says with nothing being searched for. Not blank: the bar is
#: visible whether or not it is in use, and an empty strip beside two dead
#: buttons reads as broken rather than as idle.
IDLE = "Type an id or a name to search"
#: The kind box's tooltip while it is greyed by a name query.
NAMED_KINDS = "A name is searched for in objects, extended objects and sprites at once"

#: Said once the record the bar was showing has gone -- deleted, undone,
#: discarded -- until a step moves on from where it was.
GONE = "the one shown is no longer there"


def parse_id(text: str) -> int | None:
    """The number ``text`` names, or ``None`` if it names none.

    Hex without being asked, because every id in this application is written in
    hex: an object is ``$1F``, a sprite is ``$C7``, and a search box that read
    ``19`` as nineteen would find the wrong thing silently.
    """
    text = text.strip().removeprefix("$")
    try:
        return int(text, 16)
    except ValueError:
        return None


def parse_query(text: str) -> int | str | None:
    """What ``text`` asks for: an id, a name, or nothing.

    An id is :data:`ID_PATTERN`; ``None`` for an empty box and for a ``$``
    with no number behind it yet, which is someone half way through typing
    one.
    """
    text = text.strip()
    if not text:
        return None
    if re.fullmatch(ID_PATTERN, text):
        return parse_id(text)
    return text


def _same(a: Occurrence, b: Occurrence) -> bool:
    """Whether two occurrences are one record.

    By uid where both come out of one reading of the held document, which an
    edit does not move. Otherwise by stream offset -- but an offset names a
    record only in the bytes it was read from, and an edit, a save or a
    discard rewrites them. So two offsets out of the same bytes are compared
    as they are, and two out of different bytes only count as one record when
    the one at that offset is also the same id at the same place.
    """
    if a.level != b.level or a.kind is not b.kind:
        return False
    if a.uid is not None and b.uid is not None and a.reading == b.reading:
        return a.uid == b.uid
    if a.offset != b.offset:
        return False
    if a.stream is not None and a.stream == b.stream:
        return True
    return (a.number, a.column, a.row) == (b.number, b.column, b.row)


def _place(occurrence: Occurrence) -> tuple[int, bool, int]:
    return occurrence.level, occurrence.kind is SearchKind.SPRITE, occurrence.offset


class FindBar(IconBar):
    """Steps through every place an id or a name occurs. Owns no level and no
    cartridge."""

    #: Go and look at this occurrence. Whoever is listening decides what that
    #: costs -- it is usually a level load.
    jump_requested = Signal(object)
    #: About to answer from the index -- a search, a step, the per-level list
    #: opening. Emitted synchronously, so whoever keeps the index can bring it
    #: up to date first and call :meth:`refresh` if it moved.
    needs_current = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("Find", parent)
        self.setObjectName("find-bar")
        self.setMovable(False)

        self._index = LevelIndex()
        self._matches: tuple[Occurrence, ...] = ()
        # Which match is being shown, or -1 for "the search has not been stepped
        # yet". Distinct from 0 on purpose: the first Next should show the first
        # match rather than the second, and a plain counter cannot say that.
        self._at = -1
        # The occurrence last shown, kept across a refresh so the place survives
        # an edit; and whether it has since gone, in which case `_at` is the
        # match before where it was.
        self._shown: Occurrence | None = None
        self._lost = False
        # Set by `refuse_jump` while a jump is being asked for.
        self._refused = False
        # What of the project the index could not read: see `set_problems`.
        self._problems: tuple[str, ...] = ()
        # The level on the canvas, as the index files it, for the readout and
        # the level list to mark.
        self._current: int | None = None

        self._kinds = QComboBox()
        for kind in SearchKind:
            self._kinds.addItem(kind.label, kind)
        self._kinds.activated.connect(lambda _index: self._search())

        self._query = QLineEdit()
        self._query.setFixedWidth(QUERY_WIDTH)
        self._query.setPlaceholderText("$00 or a name")
        self._query.setClearButtonEnabled(True)
        self._query.textChanged.connect(lambda _text: self._search())
        # Enter steps rather than re-searching: by the time it is pressed the
        # search has already run on the keystrokes, so the only thing left to
        # ask for is the next one.
        self._query.returnPressed.connect(self.find_next)

        # What the id is called, where that can be said at all. A standard
        # object's name is a property of the level's tileset and a search spans
        # every tileset in the cartridge, so there is no answer for one -- see
        # SearchKind.name_of. Each match's own name is in the readout instead.
        self._name = QLabel()
        self._name.setTextFormat(Qt.TextFormat.PlainText)

        self.addWidget(QLabel("Find "))
        self.addWidget(self._kinds)
        self.addWidget(QLabel(" "))
        self.addWidget(self._query)
        self.addWidget(self._name)
        self._previous = self.add_icon_action(
            Icon.PREVIOUS, "&Previous", self.find_previous
        )
        self._next = self.add_icon_action(Icon.NEXT, "&Next", self.find_next)

        # The matches per level, as a list that drops down from the bar: one
        # row per level with its count, the canvas's own level checked, and a
        # row goes to that level's first match. A list rather than a tree
        # dock, because the bar already steps through the uses one at a time
        # and what it lacks is only the overview.
        self._levels_menu = QMenu(self)
        self._levels_menu.aboutToShow.connect(self._fill_levels)
        self._levels = QToolButton()
        self._levels.setMenu(self._levels_menu)
        self._levels.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._levels.setToolTip("Matches per level; pick one to go to its first")
        self.addWidget(self._levels)

        self._readout = QLabel()
        self.addWidget(self._readout)

        # Whether the bar is enabled at all is the toolbars' to say -- it
        # follows the editor's mode (`ModeToolbars.reassert`). What this bar says
        # is only whether there is anything to search: its inputs.
        self._sync_inputs()
        self._update()

    # -- what is being searched ---------------------------------------------

    @property
    def kind(self) -> SearchKind:
        """Which of the three streams is being searched."""
        return self._kinds.currentData()

    @property
    def query(self) -> int | str | None:
        """What the box asks for: an id, a name, or ``None``."""
        return parse_query(self._query.text())

    @property
    def number(self) -> int | None:
        """The id typed, or ``None`` while the box does not name one."""
        query = self.query
        return query if isinstance(query, int) else None

    @property
    def matches(self) -> tuple[Occurrence, ...]:
        """Everywhere the current query occurs, in level order."""
        return self._matches

    @property
    def at(self) -> int:
        """Which match was last asked for, or ``-1`` before any was."""
        return self._at

    @property
    def lost(self) -> bool:
        """Whether the match last shown has gone from the results."""
        return self._lost

    @property
    def searchable(self) -> bool:
        """Whether there is anything to search: the inputs are live."""
        return self._query.isEnabled()

    def set_index(self, index: LevelIndex) -> None:
        """Search this cartridge from now on, keeping the query and -- where
        the record shown is still there, recognised as :meth:`refresh`
        recognises it -- the place. A rebuild reopens the cartridge, and the
        same record in the new one is still the one being looked at; a record
        that is gone starts the place over.

        An empty index greys the inputs rather than leaving them answering
        "no matches" for everything -- there is nothing loaded to search, which
        is a different statement. The bar itself is not switched on or off
        here: that follows the mode, and is the toolbars' alone.
        """
        self._index = index
        self._sync_inputs()
        self._matches = self._run()
        shown = self._shown
        if shown is not None:
            self._settle_on(shown)
            if self._lost:
                self._at, self._shown, self._lost = -1, None, False
        else:
            self._at = -1
        self._update()

    def _sync_inputs(self) -> None:
        """The inputs are live while there is anything to search; the kind box
        only while the query is an id, since a name is looked for in all
        three kinds at once."""
        live = bool(self._index)
        self._query.setEnabled(live)
        named = isinstance(self.query, str)
        self._kinds.setEnabled(live and not named)
        self._kinds.setToolTip(NAMED_KINDS if named else "")

    def refresh(self) -> None:
        """The index has moved: search again, keeping the place.

        The match being shown stays the one shown if it is still there --
        recognised by uid where it came out of the held document, so an edit
        that moves every offset after it does not lose it. If it has gone, the
        bar shows no position and remembers where it was: Next goes to the
        match after that place and Previous to the one before, and an undo
        that brings the record back finds it again.
        """
        self._sync_inputs()
        self._matches = self._run()
        shown = self._shown
        if shown is not None:
            self._settle_on(shown)
        elif self._at >= len(self._matches):
            self._at = -1
        self._update()

    def _settle_on(self, shown: Occurrence) -> None:
        for at, match in enumerate(self._matches):
            if _same(match, shown):
                self._at, self._shown, self._lost = at, match, False
                return
        place = _place(shown)
        self._at = sum(1 for match in self._matches if _place(match) < place) - 1
        self._lost = True

    def set_current_level(self, level: int | None) -> None:
        """Mark ``level`` -- as the index files it -- as the one on the canvas."""
        if level != self._current:
            self._current = level
            self._update()

    def set_kind(self, kind: SearchKind) -> None:
        """Search this stream, without asking for anything."""
        found = self._kinds.findData(kind)
        if found >= 0:
            self._kinds.setCurrentIndex(found)
            self._search()

    def set_number(self, number: int) -> None:
        """Put an id in the box, as the rest of the app writes one."""
        self._query.setText(hexnum(number))

    def set_text(self, text: str) -> None:
        """Put a query in the box, id or name."""
        self._query.setText(text)

    def search_for(
        self, kind: SearchKind, number: int, here: Occurrence | None = None
    ) -> None:
        """Search for ``kind`` ``number``, placed on ``here`` if it is one of
        the matches -- so the first Next goes to the use after it rather than
        to the first in the project. Asks for nothing."""
        self._kinds.setCurrentIndex(self._kinds.findData(kind))
        self._query.blockSignals(True)
        self._query.setText(hexnum(number))
        self._query.blockSignals(False)
        self._search()
        if here is not None:
            for at, match in enumerate(self._matches):
                if _same(match, here):
                    self._at, self._shown = at, match
                    break
        self._update()

    def focus_query(self) -> None:
        """Put the keyboard in the query box, with what is there selected.

        Selected rather than appended to, because reaching for the search a
        second time almost always means looking for something else -- and a
        field that has to be cleared first is one that quietly searches for
        ``$1F1E``.
        """
        self._query.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self._query.selectAll()

    # -- stepping through it -------------------------------------------------

    def find_next(self) -> None:
        self._step(+1)

    def find_previous(self) -> None:
        self._step(-1)

    def _step(self, direction: int) -> None:
        """Move to the next match along and ask for it.

        Wraps, in both directions. A search is a ring rather than a list with
        ends: the whole point is to visit every place an object occurs, and
        stopping at the last one would mean starting over by hand.

        The first step forwards lands on the **first** match and the first step
        backwards on the **last**, which is what ``_at == -1`` buys: without it a
        fresh search would either skip its own first result or need the cursor
        seeded differently depending on which button was pressed. A place whose
        match has gone (:attr:`lost`) sits between two matches, so forwards is
        the one after it and backwards the one before.
        """
        self.needs_current.emit()
        if not self._matches:
            return
        count = len(self._matches)
        if self._lost:
            at = self._at + 1 if direction > 0 else self._at
            self._go((at if at >= 0 else count - 1) % count)
        elif self._at < 0:
            self._go(0 if direction > 0 else count - 1)
        else:
            self._go((self._at + direction) % count)

    def refuse_jump(self) -> None:
        """Said by whoever handles :attr:`jump_requested`, during it, when the
        jump did not happen -- the place stays where it was."""
        self._refused = True

    def _go(self, at: int) -> None:
        """Ask to go to match ``at``; the place moves to it only if the jump
        is not refused (:meth:`refuse_jump`).

        The match is held as an occurrence rather than a number, because the
        jump can move the index under the bar -- revealing a record changes the
        selection, which brings the index up -- and the number it had may then
        be another match's."""
        target = self._matches[at]
        self._refused = False
        self.jump_requested.emit(target)
        if self._refused:
            return
        self._shown = target
        self._settle_on(target)
        self._update()

    def _run(self) -> tuple[Occurrence, ...]:
        query = self.query
        kind = self.kind
        if isinstance(query, str):
            return self._index.find_named(None, query)
        if query is None or query >= kind.limit:
            return ()
        return self._index.find(kind, query)

    def _search(self) -> None:
        """Re-run the search and forget where in the last one we were.

        Called on every keystroke, which it can afford to be: the index is a
        dictionary per level, and a name is matched once per distinct name. The
        cursor is reset because a different search has different results, and
        keeping the position would mean "the third one" pointing at something
        nobody looked for.
        """
        self.needs_current.emit()
        self._sync_inputs()
        self._matches = self._run()
        self._at, self._shown, self._lost = -1, None, False
        self._update()

    # -- what the bar says ------------------------------------------------------

    def _per_level(self) -> dict[int, int]:
        counts: dict[int, int] = {}
        for match in self._matches:
            counts[match.level] = counts.get(match.level, 0) + 1
        return counts

    def _fill_levels(self) -> None:
        """One row per level with matches; the canvas's level checked and bold."""
        self.needs_current.emit()
        self._levels_menu.clear()
        firsts: dict[int, int] = {}
        for at, match in enumerate(self._matches):
            firsts.setdefault(match.level, at)
        for level, count in self._per_level().items():
            row = QAction(f"{hexnum(level, 3)}    {count}", self._levels_menu)
            if level == self._current:
                row.setCheckable(True)
                row.setChecked(True)
                font = row.font()
                font.setBold(True)
                row.setFont(font)
            row.triggered.connect(lambda _on=False, at=firsts[level]: self._go(at))
            self._levels_menu.addAction(row)

    def _update(self) -> None:
        """Put the search's state on the bar: the name, the count, the buttons."""
        number = self.number
        self._name.setText("" if number is None else f" {self.kind.name_of(number)} ")
        found = bool(self._matches)
        self._previous.setEnabled(found)
        self._next.setEnabled(found)
        levels = len(self._per_level())
        self._levels.setText(counted(levels, "level"))
        self._levels.setVisible(found)
        self._readout.setText(self._readout_text() + self._problems_text())
        self._readout.setToolTip("\n".join(self._problems))

    def set_problems(self, problems: tuple[str, ...]) -> None:
        """What of the project the index could not read, one line each --
        named after whatever the readout says, so a level left out of the
        results is never silently missing from them."""
        if problems != self._problems:
            self._problems = problems
            self._update()

    def _problems_text(self) -> str:
        if not self._problems:
            return ""
        if len(self._problems) == 1:
            return f" - {self._problems[0]}"
        return f" - {len(self._problems)} project files do not read (hover for which)"

    def _readout_text(self) -> str:
        """The one line that says what was found and where you are in it.

        Both halves earn their place: the count is the answer to "is this
        anywhere", and the position is the answer to "have I been round yet" --
        which is the only thing that distinguishes the second lap of a search
        from the first. The canvas's own level gets its count beside them.
        """
        query = self.query
        if query is None:
            return f"  {IDLE}"
        if isinstance(query, int) and query >= self.kind.limit:
            return f"  {hexnum(query)} is not a {self.kind.value} id"
        if not self._matches:
            if isinstance(query, str):
                return f'  Nothing named "{query}" in any level'
            return f"  {hexnum(query)} is in no level"
        per_level = self._per_level()
        found = f"{len(self._matches)} in {counted(len(per_level), 'level')}"
        here = per_level.get(self._current) if self._current is not None else None
        if here:
            found += f", {here} in this one"
        if self._lost:
            return f"  {found}; {GONE}"
        if self._at < 0:
            return f"  {found}"
        where = self._matches[self._at]
        seen = f"{self._at + 1} of {len(self._matches)}: {where.describe()}"
        # Which thing it is, where the box does not already say: a name query
        # matches several kinds and ids, and a standard object's name is its
        # level's.
        if isinstance(query, str):
            seen += f" - {where.kind.label} {hexnum(where.number)} {where.name}"
        elif self.kind is SearchKind.STANDARD and where.name:
            seen += f" - {hexnum(where.number)} {where.name}"
        return f"  {seen}"
