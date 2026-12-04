"""A screen's exit: the number box on the canvas, the panel it fills, the window.

One screen, one exit, and three ways to reach it: the number box on the
canvas, the properties panel it fills, and the Level Exits window's rows. All
three land in :meth:`ScreenExits.commit_screen_field`, which is why an add made
in one of them shows in the other two without any of them telling each other
-- they are views of the document, and ``_settle`` refreshes every view there
is. Following an exit to the level it names, and arriving there, is here too.
"""

from __future__ import annotations

from PySide6.QtCore import (
    QPoint,
    QRect,
)

from shiny_mushroom import (
    secondary_entrances,
)
from shiny_mushroom.cart_image import arrival_position
from shiny_mushroom.hexnum import hexnum
from shiny_mushroom.level_exits import (
    EXIT_ADD,
    EXIT_FOLLOW,
    EXIT_REMOVE,
    EXIT_SCREEN,
    OCCUPIED,
    ScreenExit,
    exit_columns,
    free_screen,
    screen_fields,
    screen_note,
    with_exit,
    without_exit,
)
from shiny_mushroom.level_geometry import BLOCK
from shiny_mushroom.objects import (
    screen_exits,
)
from shiny_mushroom.ui.canvas import (
    Mark,
)
from shiny_mushroom.ui.marks import (
    screen_marks,
)
from shiny_mushroom.ui.window.modes import EditorMode
from shiny_mushroom.ui.window.parts import (
    EDIT_REFUSED_MS,
)
from smw_tools.arrivals import Arrival

__all__ = ["ScreenExits"]


class ScreenExits:
    """:class:`~shiny_mushroom.ui.main_window.MainWindow`'s screen exits half."""

    def _show_screen_exits(self) -> None:
        """Write each screen's exit into that screen's label, and into the
        Level Exits window while one is up.

        It is the one thing about a screen that is not visible in the picture,
        and the screen number is exactly what the exit is indexed by. The
        window is the same statement as a table, so it follows the document
        from here rather than from a hook of its own.
        """
        self.canvas.set_screen_notes(
            {
                # Layer 1's stream, whichever layer is being edited: an exit is
                # a fact about the level rather than about a layer, and no
                # shipped Layer 2 stream carries one.
                screen: screen_note(
                    ScreenExit(self._doc, screen, (), self._entrances_offered())
                )
                for screen in screen_exits(
                    () if self._doc is None else self._doc.objects
                )
            }
        )
        self._level_exits.refresh()
        self._sync_screen_selecting()

    def _sync_screen_selecting(self) -> None:
        """Offer the screen labels as targets exactly where a screen means
        something, and put a held one down where it does not.

        Three conditions, and each of them is about what the canvas is showing
        rather than about the labels: the level is on it, there is a document
        behind it, and a gesture on it is about Layer 1's records. Painting the
        background is the case worth naming -- the boxes are still drawn there,
        because a screen boundary is worth seeing whatever is being edited, but
        a click on one would select something the mode has no edits for.

        A screen the level no longer reaches goes down too: a header edit can
        make a level shorter, and the ants would be left around a screen with
        no picture under it.
        """
        offered = (
            self._mode is EditorMode.LEVEL
            and self._doc is not None
            and not self._painting
        )
        self.canvas.set_screens_selectable(offered)
        if not offered or (
            self._screen_selected is not None
            and self._screen_selected >= self._doc.shape.screens
        ):
            self._select_screen(None)

    def view_level_exits(self) -> None:
        """Open the Level Exits window, or bring it forward.

        Every screen of the open level that leads out of it, as rows: where it
        goes, whether it arrives through the destination's secondary entrance,
        and the two ways out of the row -- open the level it names, or take the
        exit away. Kept and refreshed like the Level Data window, and its cells
        land in :meth:`commit_screen_field`, which is where the canvas's own
        number boxes land too.
        """
        self._level_exits.open()

    def _select_screen(self, screen: int | None) -> None:
        """Hold ``screen``, or nothing with ``None``.

        The other half of :meth:`_select`, over the one thing in a level that
        is not a record. What it holds is the *screen*, not the exit on it: a
        screen with no exit is exactly the case worth selecting -- it is where
        an exit is added from -- and a screen that has one is described through
        it (:func:`~shiny_mushroom.level_exits.screen_fields`).

        Both handles land here: a click on the number box on the canvas, and a
        row selected in the Level Exits window. The window is told either way,
        so the two never disagree about what is held.
        """
        if self._doc is None and screen is not None:
            return
        if screen == self._screen_selected:
            return
        self._screen_selected = screen
        if screen is not None:
            # Exclusive, the same way round as `_select`'s clause.
            self._select(frozenset())
        self._level_exits.show_screen(screen)
        self._describe_selection()
        self._draw_marks()
        # A held screen is something Copy Selection as Text can say.
        self.sync_edit_actions()

    def _drop_screen(self) -> None:
        """Take the screen selection down without describing anything: what
        :meth:`_select` calls on its way to describing a record."""
        if self._screen_selected is None:
            return
        self._screen_selected = None
        self._level_exits.show_screen(None)

    @property
    def _screen_record(self) -> ScreenExit | None:
        """The held screen as the record its fields are read off, or ``None``
        when a record is held instead."""
        if self._doc is None or self._screen_selected is None or self._selection:
            return None
        return ScreenExit(
            self._doc,
            self._screen_selected,
            self._level_choices,
            self._entrances_offered(),
        )

    def _screen_marks(self) -> list[Mark]:
        """The ants around the held screen, or nothing."""
        record = self._screen_record
        if record is None or self._shape is None:
            return []
        columns, rows = self._shape.screen
        along = record.screen * (rows if self._shape.vertical else columns)
        left, top = (0, along) if self._shape.vertical else (along, 0)
        return screen_marks(
            QRect(left * BLOCK, top * BLOCK, columns * BLOCK, rows * BLOCK)
        )

    def commit_screen_field(self, screen: int, key: str, value: int) -> None:
        """Apply one committed field of ``screen``'s exit.

        The two :class:`~shiny_mushroom.fields.Action` keys are edits of their
        own -- an exit is added and removed rather than written -- and the rest
        go through the descriptor, exactly as a record's do. A write that hands
        the record back unchanged is a refusal rather than a no-op only for the
        screen column, which is the one field that can be turned away, so that
        is the one this says anything about.
        """
        if self._doc is None:
            return
        if key == EXIT_ADD:
            self._add_exit(screen)
            return
        if key == EXIT_REMOVE:
            edited = without_exit(self._doc, screen)
            if edited is not None:
                self._commit(edited, label="Remove Screen Exit")
            return
        record = ScreenExit(
            self._doc, screen, self._level_choices, self._entrances_offered()
        )
        if key == EXIT_FOLLOW:
            self._follow_screen_exit(record)
            return
        for field in screen_fields(record) + exit_columns(record):
            if field.key != key:
                continue
            edited = field.applied(record, value)
            if edited is record:
                if key == EXIT_SCREEN and value != screen:
                    self._status_message(OCCUPIED, EDIT_REFUSED_MS)
                self._refresh_properties()
                return
            if (
                self._commit(edited.document, label="Edit Screen Exit")
                and key == EXIT_SCREEN
            ):
                # The record moved, so what is held is the screen it moved to
                # -- otherwise the panel would go on describing a screen that
                # no longer has an exit while the ants sat on the new one.
                self._select_screen(edited.screen)
            return

    def _follow_screen_exit(self, record: ScreenExit) -> None:
        """Open the level ``record``'s exit leads to.

        Which for an exit marked secondary is what the *arrival tables* say
        rather than the number in the record, that number being a row of
        those tables (:attr:`~shiny_mushroom.level_exits.ScreenExit.landings`).

        A byte both halves of the tables have an entrance written in lands in
        two levels, and a button can only open one: it opens the half the
        open level is in, which is the same reading of a number the whole
        editor takes -- ``$000``-``$0FF`` is the main map's and ``$100``-
        ``$1FF`` a submap's -- and says the other one out loud, because the
        thing that actually decides is which overworld map the player walked
        in from and no table here holds that.
        """
        landings = record.landings
        if not landings:
            self._status_message(
                f"Entrance {hexnum(record.entrance)} is not written in: there is "
                "nothing to open.",
                EDIT_REFUSED_MS,
            )
            return
        here, said = 0, ""
        if len(landings) > 1:
            submap = (
                self._level is not None and self._level >= secondary_entrances.SUBMAP
            )
            here = 1 if submap else 0
            said = (
                f"Entrance {hexnum(record.entrance)} leads to "
                f"{hexnum(landings[here], 3)} from this half of the tables and "
                f"{hexnum(landings[1 - here], 3)} from the other."
            )
        # The rows the levels came out of, in the same order, so the one that
        # was chosen also says where in that level the player lands. Empty for
        # an ordinary exit, which has no row and arrives through the
        # destination's own entrance.
        arrivals = record.arrivals
        self.follow_exit(
            landings[here], arrivals[here] if here < len(arrivals) else None
        )
        # After the load rather than before it, which posts a line of its own:
        # this is the one worth leaving on screen, and it says nothing about
        # whether the load happened.
        if said:
            self._status_message(said, EDIT_REFUSED_MS)

    def follow_exit(
        self, level: int, arrival: secondary_entrances.SecondaryEntrance | None
    ) -> None:
        """Open ``level`` and look at where an exit through ``arrival`` lands.

        The load is asynchronous, so where to look is held rather than acted
        on -- :meth:`_serve_arrival` is the other half. Held before the load
        is asked for and guarded on the level when it comes back, which is
        what a load this one refused leaves behind: an arrival nothing serves
        until that same level is opened again.

        Also the Secondary Entrances window's Go to, which is this gesture
        with the row already in hand rather than found through an exit.
        """
        self._arriving_at = (level, arrival)
        self._level_file_followed(level)

    def _serve_arrival(self) -> None:
        """Look at where the exit the level that just arrived was followed for
        lands.

        Two answers, and the difference is which of them the cartridge has
        already worked out. An exit through a **secondary entrance** names a
        row of the arrival tables, and the destination was loaded through its
        own entrance rather than through that row -- so where the row lands is
        read off it here (:func:`~shiny_mushroom.cart_image.arrival_position`),
        and the level opens looking at a place the load itself never went. An
        **ordinary** exit arrives where the load already put the player, so
        the spawn the snapshot came back with is the answer and no table is
        read.

        Guarded on the level for :meth:`_serve_pending`'s reason: the picker
        can ask for a level while a follow is outstanding, and a view centred
        on another level's arrival would be a scroll nobody asked for.
        """
        arriving, self._arriving_at = self._arriving_at, None
        if arriving is None or self._snapshot is None:
            return
        level, arrival = arriving
        if level != self._level:
            return
        landed = self._snapshot.spawn
        placed = None if arrival is None else arrival.arrival
        # An entrance that leaves for the overworld lands nowhere in a level.
        if (
            isinstance(placed, Arrival)
            and self._rom is not None
            and self._shape is not None
        ):
            try:
                landed = arrival_position(
                    self._rom, placed, self._shape.vertical, where=self._addresses
                )
            except IndexError:
                # An image too short to hold the position tables cannot say
                # where a row lands, and the spawn above is what is left --
                # the fallback :meth:`_level_shape` makes, for its reason.
                pass
        self.view.center_on(QPoint(landed.x, landed.y))

    def _screen_activated(self, screen: int) -> None:
        """A double click on ``screen``'s number box: take the exit it holds.

        The box is the screen's handle, and the only thing a screen holds that
        is somewhere else is its exit -- so the second click is the panel's and
        the window's "Open level" row, reached through the same dispatch rather
        than by loading a level from here. A screen with no exit leads nowhere,
        and the double click is then the click that held it and nothing more.
        """
        if self._doc is None or ScreenExit(self._doc, screen).record is None:
            return
        self.commit_screen_field(screen, EXIT_FOLLOW, 0)

    def add_screen_exit(self) -> None:
        """Put an exit on the lowest screen that has none -- the Level Exits
        window's footer.

        The lowest rather than the held one: the footer is a table-level
        gesture with no row behind it, and a level whose every screen already
        leads somewhere has nowhere for it to go, which it says instead of
        doing nothing.
        """
        if self._doc is None:
            return
        screen = free_screen(self._doc)
        if screen is None:
            self._status_message(
                "Every screen of this level already has an exit", EDIT_REFUSED_MS
            )
            return
        self._add_exit(screen)

    def _add_exit(self, screen: int) -> None:
        """Add an exit on ``screen`` and hold that screen, so the panel and the
        window are both describing what was just made."""
        if self._doc is None:
            return
        if self._commit(with_exit(self._doc, screen), label="Add Screen Exit"):
            self._select_screen(screen)
