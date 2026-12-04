"""Copy, cut, paste, duplicate and delete, over as many records as are held.

Nothing here does for a single record what it does not do for a group: what a
copy takes is ``Level.records(selection)``, which is one record or six by the
same call, and ``Level.landing`` carries whatever it is given as one shape.

**The clipboard holds records, not bytes.** A stream is only meaningful beside
the level that holds it -- the jumps in it place the records after it, and
``_rebuild`` re-derives them per write -- so a clipboard of bytes would have to
be re-parsed against a geometry it was not copied under. The records go back in
through ``added``, which is the same door a placement from the create panel
uses.

**And it is this window's, not the system's.** What is on it is records from
*this cartridge's* vocabulary: an object number is a different object under a
different tileset and a sprite number is whatever that cart's tables say.
Offering that to another application, or taking a paste from one, would be
offering a number without the thing that gives it a meaning.

**Copy Selection as Text is the exception, and it is text.** It puts what is
held on the system clipboard as a description -- the level, the stream and
index, every row the properties panel shows (:mod:`shiny_mushroom.record_text`)
-- for a bug report or a chat, and nothing reads it back as records.
"""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtGui import QGuiApplication

from shiny_mushroom.edit import Record, group_origin
from shiny_mushroom.hexnum import hexnum
from shiny_mushroom.level_exits import screen_fields
from shiny_mushroom.objects import LevelObject
from shiny_mushroom.record_text import described, stream_names
from shiny_mushroom.ui.gestures import (
    landing_beside,
)
from shiny_mushroom.words import counted

__all__ = ["Clipboard"]


class Clipboard:
    """:class:`~shiny_mushroom.ui.main_window.MainWindow`'s clipboard half."""

    def delete_selection(self) -> None:
        """Take everything held out of whatever is being edited."""
        self._edit_surface().delete()

    def _delete_records(self) -> None:
        """Take the held records out of the level.

        Commands included, unlike a move: a screen exit has no position to drag
        but it is a record like any other, and this is how one is taken out.
        """
        if self._doc is None or not self._selection:
            return
        gone = len(self._selection)
        if self._commit(
            self._doc.without(self._selection),
            label=f"Delete {self._held_noun()}",
        ):
            self._select(frozenset())
            self.statusBar().showMessage(f"Deleted {counted(gone, 'record')}", 3000)

    def copy_selection(self) -> None:
        """Take a copy of everything held."""
        self._edit_surface().copy()

    def _copy_records(self) -> None:
        """Take a copy of the held records.

        The records themselves, ids and offsets and all -- every one of those is
        overwritten on the way back in, by :meth:`~shiny_mushroom.edit.Level.added`
        for the id and by the rewrite for the rest. What survives the trip is
        what a record actually *is*: its number, its settings and where it sits
        relative to the others.
        """
        if self._doc is None or not self._selection:
            return
        self._clipboard = tuple(self._doc.records(self._selection))
        self._clipboard_tileset = self._doc.fg_bg_tileset
        self.sync_edit_actions()
        self.statusBar().showMessage(
            f"Copied {counted(len(self._clipboard), 'record')}", 3000
        )

    @property
    def _can_copy_as_text(self) -> bool:
        """Whether a level is on the canvas with a record or a screen held."""
        return (
            self._level_has_the_canvas
            and self._doc is not None
            and self._level is not None
            and (bool(self._selection) or self._screen_record is not None)
        )

    def selection_text(self) -> str:
        """What is held, a line per record in the order the level's streams
        list them -- or the held screen -- as :mod:`shiny_mushroom.record_text`
        writes it. Empty with nothing held."""
        if not self._can_copy_as_text:
            return ""
        assert self._doc is not None and self._level is not None
        screen = self._screen_record
        if screen is not None:
            where = f"screen {hexnum(screen.screen)}"
            if screen.record is None:
                return described(self._level, [where, "no exit"], (), screen)
            return described(self._level, [where], screen_fields(screen), screen)
        streams = stream_names(self._doc)
        return "\n".join(
            described(
                self._level,
                [f"{streams[record.uid]} [{record.index}]"],
                self._record_fields(record),
                record,
            )
            for record in self._doc.records(self._selection)
        )

    def copy_selection_as_text(self) -> None:
        """Ctrl+I, a key with no menu row: put :meth:`selection_text` on the
        system clipboard."""
        text = self.selection_text()
        if not text:
            return
        QGuiApplication.clipboard().setText(text)
        lines = text.count("\n") + 1
        self.statusBar().showMessage(
            f"Copied {counted(lines, 'line')} of text to the clipboard", 3000
        )

    def cut_selection(self) -> None:
        """Take a copy of everything held and then take it out.

        Copy and delete, in that order and with nothing between them, so a cut
        whose delete is refused -- a level still opening -- has still filled the
        clipboard. The undo step is the delete's: taking a copy changes nothing
        about the document and has nothing to take back.
        """
        self._edit_surface().cut()

    def _cut_records(self) -> None:
        """Copy the held records, then take them out."""
        if self._doc is None or not self._selection:
            return
        self._copy_records()
        gone = len(self._selection)
        if self._commit(
            self._doc.without(self._selection), label=f"Cut {self._held_noun()}"
        ):
            self._select(frozenset())
            self.statusBar().showMessage(f"Cut {counted(gone, 'record')}", 3000)

    def paste(self) -> None:
        """Put the clipboard into whatever is being edited, at the pointer."""
        self._edit_surface().paste()

    def _paste_records(self) -> None:
        """Put the record clipboard into the level, at the pointer.

        **Where the pointer is**, when it is on the picture: a paste is a
        placement, and the only placement gesture this editor has already puts
        what is in hand under the cursor. Where it is not -- a paste from the
        menu, or with the mouse out in the panels -- the copy lands one block
        down and right of where it was taken from, which is the same offset a
        duplicate uses and for the same reason: a copy that arrives exactly on
        top of the original looks like a gesture that did nothing.
        """
        if self._doc is None or not self._clipboard:
            return
        at = self._pointing_at or landing_beside(group_origin(self._clipboard))
        self._put_down(self._clipboard, at, "Pasted", "Paste")

    def duplicate_selection(self) -> None:
        """Put a second copy of everything held into the level.

        Copy and paste in one gesture, and deliberately **not** through the
        clipboard: duplicating something is not a statement about what you want
        to paste next, and an editor that threw away a copy every time one was
        duplicated would be losing work in a way nothing on the screen says.

        It ignores the pointer, unlike a paste. A duplicate says "another one of
        these, here" rather than "one of these, there", so it lands beside the
        original wherever the mouse happens to be resting.
        """
        if self._doc is None or not self._selection:
            return
        records = self._doc.records(self._selection)
        self._put_down(
            records, landing_beside(group_origin(records)), "Duplicated", "Duplicate"
        )

    def _put_down(
        self, records: Sequence[Record], at: tuple[int, int], said: str, verb: str
    ) -> None:
        """Land ``records`` with their origin at ``at``, and hold what arrived:
        ``said`` is the status line's past tense, ``verb`` the undo step's.

        The one place a paste and a duplicate differ is the anchor they work
        out, so everything after that is here: trim the group into the level,
        add it on top, select it, say so.

        **What was placed is selected**, exactly as a placement's is, and for
        the same reason -- it is the thing you just made, it is what the
        properties panel should be describing, and the arrows are how it is
        moved off the thing it landed on. The ids are consecutive because
        :meth:`~shiny_mushroom.edit.Level.added` hands them out in order, so the
        range is the answer and nothing has to be collected.

        A placement still in hand is put down, because a ghost under the pointer
        and ants around what has just arrived are the two answers to one question
        that :meth:`_arm_placement` already refuses to have both of. **After the
        commit**, so a paste refused by a level still opening leaves the tool
        armed -- the same bargain :meth:`_place_at` makes, and for the same
        reason: the gesture was fine and the moment was not.
        """
        if self._doc is None or not records:
            return
        first = self._doc.next_uid
        landed = self._doc.landing(records, *at)
        if not self._commit(
            self._doc.added(*landed, layer2=self._on_layer2),
            label=f"{verb} {self._held_noun(landed)}",
        ):
            return
        self._stop_placing()
        self._select(frozenset(range(first, first + len(landed))))
        self.statusBar().showMessage(
            f"{said} {counted(len(landed), 'record')}{self._tileset_caveat(landed)}",
            5000,
        )

    def _tileset_caveat(self, records: Sequence[Record]) -> str:
        """What to add to a paste's readout when it crossed tilesets.

        An object number is a different object in a different tileset -- five
        tables, fifteen tilesets -- so a paste into a level that does not share
        the one the copy was taken under puts down a record that says what it
        said and *means* something else. Refusing it would be worse: the number
        is what was copied, hacks share objects across tilesets deliberately,
        and the editor has no business deciding which of those this is. So it
        lands, and the readout says what happened.

        Sprites are not mentioned. A sprite number means one thing across the
        cartridge -- only its artwork depends on a tileset, and that is the
        create panel's warning to give, not this one's.
        """
        # Guarded on the *document*, which is what the tileset is read out of.
        # The snapshot is a picture of it and says nothing about whether there
        # is a level to compare against.
        if self._clipboard_tileset is None or self._doc is None:
            return ""
        now = self._doc.fg_bg_tileset
        if now == self._clipboard_tileset:
            return ""
        if not any(isinstance(found, LevelObject) for found in records):
            return ""
        return (
            f" - copied under tileset {hexnum(self._clipboard_tileset, 0)}, "
            f"this level is {hexnum(now, 0)}"
        )
