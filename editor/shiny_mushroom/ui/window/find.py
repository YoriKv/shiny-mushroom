"""Finding a record anywhere in the project, and arriving at it.

The find bar's half of the window: keeping the index true of what the editor
holds, focusing the bar, searching for what is selected or for a row of the
Create panel, jumping to a hit in another level, and revealing the record once
that level's load has landed.
"""

from __future__ import annotations

from shiny_mushroom import project_sprites
from shiny_mushroom.catalog import Entry, Stream
from shiny_mushroom.index import LevelIndex, Occurrence, SearchKind, kind_of
from shiny_mushroom.live_index import LiveIndex, ProjectLevels
from shiny_mushroom.objects import EXTENDED_OBJECT, LevelObject
from shiny_mushroom.sprites import Sprite
from shiny_mushroom.ui.gestures import (
    block_center,
)
from shiny_mushroom.ui.window.modes import EditorMode
from smw_tools.features import CUSTOM_SPRITES

__all__ = ["Finding"]


def entry_target(entry: Entry) -> tuple[SearchKind, int]:
    """What a Create panel row is searched as."""
    if entry.stream is Stream.SPRITE:
        return SearchKind.SPRITE, entry.number
    if entry.number == EXTENDED_OBJECT:
        return SearchKind.EXTENDED, entry.settings
    return SearchKind.STANDARD, entry.number


class Finding:
    """:class:`~shiny_mushroom.ui.main_window.MainWindow`'s find half."""

    # -- the index ----------------------------------------------------------

    def _wire_find(self) -> None:
        """Connect the bar, and the Create panel's Shift+click, once."""
        self.find_bar.jump_requested.connect(self.jump_to)
        self.find_bar.needs_current.connect(self._bring_index_up)
        self.offers.create.find_uses_wanted.connect(self.find_uses_of_entry)

    def _index_cartridge(self) -> None:
        """Index the cartridge just opened, with the project laid over it.

        The project's saved levels are laid over exactly when they are laid
        over the picture -- a project open and an image its offsets mean
        anything in (``all_patches``) -- so a search finds what a load would
        show.
        """
        project = self._project if self._addressable else None
        names = (
            project_sprites.custom_names(project)
            if project is not None and CUSTOM_SPRITES.id in project.features
            else {}
        )
        self._live_index = LiveIndex(
            self._rom,
            where=self._addresses,
            saved=None if project is None else ProjectLevels(project),
            names=names,
            built=project is not None and self._opening_built,
        )
        # The first look at the project before the bar is handed the index, so
        # the place it keeps across a rebuild is looked for in the project as
        # it stands rather than in the cartridge alone.
        self._live_index.refresh()
        self._index = self._live_index.index
        self.find_bar.set_index(self._index)
        self._sync_find()

    def _drop_index(self) -> None:
        """The cartridge is gone: nothing to search."""
        self._live_index = None
        self.find_bar.set_problems(())
        self._index = LevelIndex()
        self.find_bar.set_index(self._index)
        self.find_bar.set_current_level(None)
        self._sync_find()

    def _sync_find(self) -> None:
        """Bring the index up to the document, and the bar, Find Uses of
        Selection and the Create panel's Shift+click up to it.

        Run with :meth:`sync_edit_actions`, which every change to the
        document, the selection and the mode reaches -- so an edit, an undo
        and a level arriving or leaving are seen here. Free when none of them
        moved anything: the document is compared by identity. A write into
        the project is looked for here too, by its write count, and again
        whenever the index is asked anything (:meth:`_bring_index_up`).
        """
        self.menu_actions.find_uses.setEnabled(self._find_target() is not None)
        # Next and Previous step the bar, which is the level environment's.
        level = self._mode is EditorMode.LEVEL
        self.menu_actions.find_next.setEnabled(level)
        self.menu_actions.find_previous.setEnabled(level)
        self.offers.create.set_finds_uses(
            self._mode is EditorMode.LEVEL and bool(self._index)
        )
        self._bring_index_up()

    def _bring_index_up(self) -> None:
        """The index as Save would leave the project now: the held document,
        and whatever has been written into the project since the last look.

        Asked before every answer the bar gives -- a search, a step, the
        per-level list opening -- and by Find Uses, so a save, an import, a
        revert or a remap is seen the moment anything is looked up, whichever
        path wrote it.
        """
        live = self._live_index
        if live is None:
            return
        held = self._level if self._doc is not None else None
        moved = live.hold(held, self._doc, self._history)
        moved = live.refresh() or moved
        self.find_bar.set_problems(live.problems)
        self.find_bar.set_current_level(
            None if held is None else live.representative(held)
        )
        if moved:
            self.find_bar.refresh()

    # -- what to search for -------------------------------------------------

    def _find_target(self) -> tuple[SearchKind, int] | None:
        """What Find Uses of Selection would search for, or ``None``.

        The selection's records, when they are all one kind and one id -- a
        sprite and a custom sprite of one number are one id, as the index
        files them. Nothing selected, a mix, the Layer 2 stream (which the
        index does not hold) and any mode but the level's are ``None``.
        """
        if self._mode is not EditorMode.LEVEL or self._doc is None:
            return None
        if self._on_layer2 or not self._selection:
            return None
        found = {kind_of(record) for record in self._doc.records(self._selection)}
        return found.pop() if len(found) == 1 else None

    def find_uses_of_selection(self) -> None:
        """Ctrl+Shift+F: search for what is selected, placed on it."""
        target = self._find_target()
        if target is None or self._live_index is None or self._doc is None:
            return
        self._bring_index_up()
        first = self._doc.records(self._selection)[0]
        here = Occurrence(
            *target,
            level=self._live_index.representative(self._level),
            column=first.column,
            row=first.row,
            screen=first.screen,
            offset=first.offset,
            uid=first.uid,
            reading=self._live_index.reading,
        )
        self._show_find()
        self.find_bar.search_for(*target, here=here)

    def find_uses_of_entry(self, entry: Entry) -> None:
        """Shift+click on a Create panel row: search for that entry."""
        if self._mode is not EditorMode.LEVEL or not self._index:
            return
        self._show_find()
        self.find_bar.search_for(*entry_target(entry))

    def _show_find(self) -> None:
        self.find_bar.setVisible(True)

    def focus_find(self) -> None:
        """Ctrl+F: show the search bar if it is hidden, and type into it.

        Unhiding is part of the gesture rather than a separate step - the bar
        can be switched off from the View menu, and a shortcut that focused
        something invisible would read as doing nothing at all.
        """
        # Search is over levels, and neither the world map nor the Map16
        # sheet is one: focusing a bar whose every result would load a level
        # over them means nothing.
        if self._mode is not EditorMode.LEVEL:
            return
        self._show_find()
        self.find_bar.focus_query()

    # -- getting there ------------------------------------------------------

    def jump_to(self, where: Occurrence) -> None:
        """Go and look at a search result: its level, selected and in view.

        Two paths, and which one is taken is the whole of the complication. When
        the occurrence is in the level already on the canvas there is nothing to
        wait for and it is revealed here. When it is not, the level has to be
        loaded first -- which is an emulator round trip on another thread -- so
        the occurrence is *held* and revealed when the load comes back.

        Only one is ever held. A second jump before the first arrives replaces
        it, which is what someone leaning on Next means: they want where they
        are going, not every place they passed through.
        """
        if self._rom is None:
            self.find_bar.refuse_jump()
            return
        # F3 reaches the bar's methods whatever the toolbars' enablement, and
        # a jump is a level load: over the world map or the Map16 sheet it
        # would load a level while the mode still says otherwise.
        # Refused jumps say so, and the bar's place stays where it was.
        if self._mode is not EditorMode.LEVEL:
            self.find_bar.refuse_jump()
            return
        if self._here(where.level) and self._snapshot is not None:
            self._pending = None
            self._reveal(where)
            return
        if not self._may_replace(where.level):
            self.find_bar.refuse_jump()
            return
        self._pending = where
        self.load_level(where.level)

    def _here(self, level: int) -> bool:
        """Whether ``level`` -- as the index files it -- is the one on the
        canvas, which may be another number reading the same streams."""
        if self._level is None:
            return False
        if level == self._level:
            return True
        live = self._live_index
        return live is not None and live.representative(self._level) == level

    def _reveal(self, where: Occurrence) -> None:
        """Select the record ``where`` names in the level now held, and show it.

        Matched by **uid** where the occurrence came out of the held document,
        and by **stream offset** where it came from a file -- which is what
        identifies a record there: two identical records in a level are two
        things, and neither position nor contents tells them apart. So the
        search selects the one it found rather than the first that looks like
        it.

        A record that is not there is not an error worth a dialog: the place is
        shown and nothing is selected, rather than claiming to have found
        something.
        """
        # The index is of Layer 1's objects and the sprite list, so a jump
        # into a level being edited on Layer 2 has to come back to the mode
        # that holds what was found -- the ants would otherwise mark a record
        # this mode does not draw outlines for.
        if self._on_layer2:
            self.set_level_editing(0)
        found = self._record_at(where)
        if found is not None:
            self._select({found.uid})
        self.view.center_on(block_center(where.column, where.row))

    def _record_at(self, where: Occurrence) -> LevelObject | Sprite | None:
        """The held level's own record for an occurrence: by uid where it was
        read out of this reading of the document, and otherwise the record at
        its offset only where that is the same id at the same place -- the
        offset may be into bytes the document no longer holds."""
        # Layer 1's objects, not :attr:`_objects`: an occurrence's offset is
        # an offset into the stream the index walked, and that is Layer 1's.
        records = (
            self._sprites
            if where.kind is SearchKind.SPRITE
            else (() if self._doc is None else self._doc.objects)
        )
        live = self._live_index
        if where.uid is not None and live is not None and where.reading == live.reading:
            return next((r for r in records if r.uid == where.uid), None)
        for record in records:
            if record.offset == where.offset:
                same = kind_of(record) == (where.kind, where.number) and (
                    record.column,
                    record.row,
                ) == (where.column, where.row)
                return record if same else None
        return None

    def _serve_pending(self) -> None:
        """Reveal the search result the level that just arrived was loaded for.

        Guarded on the level actually matching: a load can also be asked for by
        the level picker while a jump is outstanding, and revealing a record
        from a different level would select whatever happened to share its
        offset.
        """
        pending, self._pending = self._pending, None
        if pending is not None and self._here(pending.level):
            self._reveal(pending)
