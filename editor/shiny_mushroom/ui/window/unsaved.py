"""Which documents hold unsaved work, and the one question asked before any
of it is lost.

Six documents can hold work the project has not been given -- the level, the
world map, the colours, the strings, the Map16 tables and the custom tiles --
and each is saved separately, so each is asked about separately
(:meth:`Unsaved._unsaved_documents`) through one question
(:meth:`Unsaved._may_lose`). The doors that ask are the ones that would lose
the work: closing or replacing the cartridge (:meth:`Unsaved._may_discard`),
loading another level over the one in hand (:meth:`Unsaved._may_replace`), and
an export, which loses nothing and asks all the same because what is unsaved
is what the exported cartridge will not carry (:meth:`Unsaved._may_export`).

Save and Revert are here too, because they are answered per document: Ctrl+S
saves whichever document the canvas is showing, and the two rows are named
for it (:meth:`Unsaved.sync_save_rows`). The level's own save is here; the
other documents' saves are with their subjects.
"""

from __future__ import annotations

from collections.abc import Callable

from shiny_mushroom.build import BuildError, asm_runs
from shiny_mushroom.cart_image import levels_sharing_layer2
from shiny_mushroom.hexnum import hexnum
from shiny_mushroom.layer2_table import Layer2TableError
from shiny_mushroom.level_pointers import ADDED_BACKGROUND_PREFIX
from shiny_mushroom.navigation import Place
from shiny_mushroom.palettes import PaletteError
from shiny_mushroom.project import HandEditedRegion, ProjectError
from shiny_mushroom.ui.dialogs import Choice, ask, ask_to_save
from shiny_mushroom.ui.window.header import TABLE_SECTIONS
from shiny_mushroom.ui.window.modes import EditorMode
from shiny_mushroom.ui.window.parts import _rebuild_detail
from shiny_mushroom.words import counted
from smw_tools import packed
from smw_tools.asm_codec import AsmRegionError
from smw_tools.asm_room import Run

__all__ = ["NOWHERE_TO_FILE", "Unsaved"]

#: :meth:`MainWindow._background_to_save`'s "edited but unfileable" answer,
#: distinct from "nothing to save": the save must stop rather than quietly
#: drop the background's edit.
NOWHERE_TO_FILE = object()


class Unsaved:
    """:class:`~shiny_mushroom.ui.main_window.MainWindow`'s unsaved-work half."""

    def save_current(self) -> bool:
        """Ctrl+S: save whichever document the canvas is showing."""
        if self._editing_palettes():
            return self.save_palettes()
        if self._mode is EditorMode.WORLD:
            return self.save_world_map()
        if self._mode is EditorMode.MAP16:
            if self._map16.on_stamp_sheet:
                # The sheet is the world map's document, and so is its save.
                return self.save_world_map()
            if self._map16.on_custom:
                return self.save_custom_tiles()
            return self.save_map16_tables()
        return self.save_level()

    def revert_current(self) -> None:
        """The Revert row: put back whichever document has the focus.

        The world map has no revert in this phase, which is why its row is
        greyed (:meth:`sync_save_rows`) -- and why the mode is answered here
        as well: reaching this over the map would put back the *level*, which
        is not the document the row names.
        """
        if self._editing_palettes():
            self.revert_palettes()
            return
        if self._mode is EditorMode.WORLD:
            return
        if self._mode is EditorMode.MAP16:
            if self._map16.on_custom:
                self.revert_custom_tiles()
            elif not self._map16.on_stamp_sheet:
                self.revert_map16_tables()
            return
        self.revert_level()

    @property
    def unsaved(self) -> bool:
        """Whether what is on the canvas has been changed and not written.

        The title's dot marks the view it sits over, so the canvas's own
        document is what counts: the level in :attr:`EditorMode.LEVEL`, the
        world map in :attr:`EditorMode.WORLD`, and never the other one. The
        map survives level switches and mode exits where a level does not,
        so an edited map put away behind a level would otherwise light the
        dot over every level opened afterwards -- with nothing on screen the
        dot could be pointing at.

        **The mode boundary asks nothing.** Each document outlives the mode
        that shows it and comes back as it was left, so a switch has nothing
        to save from and nothing to discard -- a question there could only
        offer a Discard that discarded nothing. What keeps the work from
        being *lost* is :meth:`_may_discard`, asked at the doors that close
        the cartridge, and :meth:`_may_replace` at the ones that replace the
        level.

        The level in hand counts as unsaved the moment the history says it
        has been edited, and every way of replacing it asks first --
        :meth:`_may_replace` -- so no level is ever left behind with work
        outstanding.

        The colours count in either mode, being one document rather than one
        per view: the panel shows the colours of whatever is on the canvas,
        and they are edited from wherever the canvas happens to be. The
        strings are not here at all -- the Strings window marks its own title
        (:func:`~shiny_mushroom.ui.dialogs.mark_unsaved`), so a dot on this
        one would answer for a document that is not under it.

        Without a project there is nowhere for anything to be saved *to*, so
        nothing is unsaved -- the work is in memory and that is what was asked
        for.
        """
        if self._project is None:
            return False
        return self._canvas_unsaved or self._palette_unsaved

    @property
    def _canvas_unsaved(self) -> bool:
        """Whether the document the mode is showing has outstanding edits."""
        if self._mode is EditorMode.WORLD:
            return self._world.edited
        if self._mode is EditorMode.MAP16:
            return self._map16.edited
        return self._level_unsaved

    @property
    def _strings_unsaved(self) -> bool:
        """Whether the Strings window is holding text it has not written.

        Not part of :attr:`unsaved`: the window wears its own dot. This is
        what :meth:`_may_discard` and :meth:`_may_replace` ask at the doors
        that close the cartridge, where the text would otherwise be lost
        without being offered.
        """
        return self._strings is not None and self._strings.unsaved

    @property
    def _level_unsaved(self) -> bool:
        return self._history is not None and self._history.edited

    def save_level(self) -> bool:
        """Write the level on the canvas into the project, reporting success.

        The level's header goes with the object stream because the two are one
        region of the container -- see :mod:`shiny_mushroom.mwl` -- so a header
        edit is saved by this too, and there is no separate way to save one.

        A level that shares its container with others says so. ``$015``, ``$016``
        and ``$017`` are one level with three numbers, not copies, and being told
        afterwards that two other levels changed is worse than being told at all.

        **A Layer 2 object stream is a third file and a second kind of
        sharing.** It lives in whichever container the Layer 2 pointer names --
        for eight levels one they take nothing else from -- and the numbers
        reading it are not the numbers sharing Layer 1, so the readout says
        both.

        Unsaved custom level palettes ride along too -- the tick and a blob's
        colours are level state however they were edited -- while the shared
        file's edits stay the palette surface's own save.
        """
        if not self._have_somewhere_to_save():
            return False
        if self._doc is None or self._snapshot is None or self._level is None:
            return False
        objects, sprites = self._doc.streams()
        background = self._background_to_save()
        if background is NOWHERE_TO_FILE:
            return False
        stock_background = getattr(background, "stock", None)
        paged_background = getattr(background, "paged", None)
        # Whether the save makes the level's background its own: a paged
        # one its Layer 2 entry does not name yet. Asked before the save,
        # which points the entry at it.
        own_before = paged_background is not None and self._layer2_names(
            paged_background[0]
        )
        # The other kind of Layer 2. Passed whenever the level has one rather
        # than only when it was edited: the region is rewritten from what the
        # build would read, so writing back what is already there costs a
        # byte-identical container and keeps one path for both cases.
        layer2 = (
            (self._doc.layer2_header, self._doc.layer2_stream())
            if self._doc.layer2_records
            else None
        )
        # The five per-level tables ride along the same way: whenever the
        # document carries the section and the cartridge keeps its tables. A
        # build since the document was read may have dropped them -- the
        # feature unticked, then Export ROM -- and then the bytes describe a
        # cartridge this is not: they are left out, as the graphics row is on
        # a cartridge without its feature, rather than refusing the save. The
        # runs are computed only when a row actually changed -- a
        # byte-identical save prices nothing and needs no build.
        sections = {
            section.field: self._section_held(section) for section in TABLE_SECTIONS
        }
        try:
            runs: dict[str, Run] | None = None
            if any(
                held != getattr(self._project, section.project_reader)(self._level)
                for section in TABLE_SECTIONS
                if (held := sections[section.field]) is not None
            ):
                runs = asm_runs(self._project)
            written = self._project.save_level(
                self._level,
                self._doc.header + objects,
                sprites,
                background=stock_background,
                paged_background=paged_background,
                layer2=layer2,
                **sections,
                asm_runs=runs,
                # The graphics row rides along too, always: an empty row
                # deletes the level's file, which is what a row set back to
                # the tileset's means.
                graphics=self._doc.graphics,
                # And the animations, region 6 whole: a region nothing moved
                # is not rewritten.
                animation=self._doc.animation or None,
            )
        except packed.RegionFull as error:
            # The background's region is packed to the byte, so this is a
            # real answer: the pattern compresses larger than its group has
            # room for, and another background must shrink to pay for it.
            self._alert(
                "The Layer 2 background no longer fits its run of ROM, so "
                "the level was not saved.",
                detail=f"{error} The backgrounds share one region; longer runs "
                "of one tile compress smaller.",
            )
            return False
        except BuildError as error:
            # The runs come from the project's own build; without one an
            # edited secondary header cannot be priced, so nothing is saved.
            self._alert(
                "The level could not be saved: the project has no build to "
                "price its edited secondary header against.",
                detail=str(error),
            )
            return False
        except HandEditedRegion as error:
            self._alert(
                "The level could not be saved: a secondary-header table has "
                "been edited by hand past what the editor can read.",
                detail=f"{error.reason}. Fix {error.path} by hand, or revert "
                f"it from Project > Source Files. Nothing was saved.",
            )
            return False
        except (AsmRegionError, ProjectError, OSError) as error:
            self._alert(
                f"Level {hexnum(self._level, 3)} could not be saved.",
                detail=_rebuild_detail(str(error)),
            )
            return False
        # A table of animations may need banks the cartridge has not got,
        # and it grows to hold them as every growable run's does.
        if self._doc.animation:
            self._grow_for_animations()
        # Saved is the new baseline, and the stack is left alone: undo has to
        # keep working across a save, because "save, then realise, then undo" is
        # an ordinary sequence.
        self._history.saved()
        # The level palettes ride the level's save: the tick and every colour
        # of a level's own blob are level state, whatever surface they were
        # edited on -- Save Level leaving them behind reads as the save not
        # having worked. Only that half moves; the shared file's edits stay
        # the palette surface's own save, so its history is rebased rather
        # than marked saved whole.
        dressed = ""
        palette_baseline = self._palette_history.baseline
        if palette_baseline.levels != self._level_palettes:
            try:
                self._project.save_level_palettes(self._level_palettes.as_mapping)
            except (ProjectError, PaletteError, OSError) as error:
                self._alert(
                    "The custom level palettes could not be saved.",
                    detail=str(error),
                )
            else:
                self._palette_history.rebase(
                    palette_baseline.with_levels(self._level_palettes)
                )
                self.sync_save_rows()
                dressed = " - the custom level palettes with it"
        self._update_title()
        # The container's sizes just moved, and the viewer is a view of them.
        self._refresh_level_data()
        self._refresh_memory_map()
        also = self._project.also_changes(self._level)
        shared = (
            ""
            if not also
            else " - which is also " + " and ".join(hexnum(n, 3) for n in also)
        )
        if stock_background is not None and self._rom is not None:
            others = levels_sharing_layer2(
                self._rom, self._level, where=self._addresses
            )
            if others:
                shared += (
                    f" - its Layer 2 background is shared with "
                    f"{counted(others, 'other level')}"
                )
        if paged_background is not None:
            shared += self._paged_background_said(paged_background[0], own_before)
        if layer2 is not None:
            # The pointer table's answer rather than the ROM's, because it is
            # the tree being written that decides who reads this stream.
            try:
                borrowers = self._project.levels_sharing_layer2(self._level)
            except (Layer2TableError, ProjectError, OSError):
                borrowers = ()
            if borrowers:
                shared += (
                    " - its Layer 2 is also "
                    + " and ".join(hexnum(n, 3) for n in borrowers)
                    + "'s"
                )
        self.statusBar().showMessage(
            f"Saved level {hexnum(self._level, 3)} to {self._project.name}{shared}"
            f"{dressed} ({counted(len(written), 'file')})",
            5000,
        )
        return True

    def _layer2_names(self, name: str) -> bool:
        """Whether the level's Layer 2 entry names added file ``name``'s
        own background."""
        if self._project is None or self._level is None:
            return False
        try:
            entry = self._project.layer2_table().entry(self._level)
        except (Layer2TableError, ProjectError, OSError, IndexError):
            return False
        return entry.label == ADDED_BACKGROUND_PREFIX + name

    def _paged_background_said(self, name: str, was_own: bool) -> str:
        """What a save's status line says of a paged background it wrote:
        that the level's background became its own -- the levels sharing
        the one it had keep that -- or which other levels read it."""
        assert self._project is not None and self._level is not None
        if not was_own:
            others = 0
            if self._rom is not None and self._addressable:
                others = levels_sharing_layer2(
                    self._rom, self._level, where=self._addresses
                )
            kept = (
                f", which the {counted(others, 'other level')} sharing the "
                "stock one keep"
                if others
                else ""
            )
            return f" - its Layer 2 background is now its own, in {name}{kept}"
        try:
            table = self._project.layer2_table()
            entry = table.entry(self._level)
            others = [n for n in table.levels_pointing(entry) if n != self._level]
        except (Layer2TableError, ProjectError, OSError, IndexError):
            others = []
        if not others:
            return ""
        return (
            f" - its Layer 2 background is shared with "
            f"{counted(len(others), 'other level')}"
        )

    def revert_level(self) -> None:
        """Put the level on the canvas back to what the project last saved.

        Which for a level nobody has saved is the disassembly's own. Deleting
        the overlay's file *is* the revert -- there is no separate record to
        keep in step -- and the level is then loaded again from what the project
        now reads.
        """
        if self._project is None or self._level is None:
            return
        if not self._confirm(
            f"Revert level {hexnum(self._level, 3)}?",
            "Everything changed since the last save is lost, and so is the "
            "undo history.",
        ):
            return
        try:
            self._project.revert_level(self._level)
        except (Layer2TableError, ProjectError, OSError) as error:
            # Files come out of the overlay and a borrowed Layer 2 is rewritten
            # in place, so this reads and writes the tree -- and says so rather
            # than raising out of the menu row the way every other revert does.
            self._alert(
                f"Level {hexnum(self._level, 3)} could not be reverted.",
                detail=str(error),
            )
            return
        self._refresh_level_data()
        self._refresh_memory_map()
        self.load_level(self._level)

    def _may_lose(self, message: str, detail: str, save: Callable[[], bool]) -> bool:
        """Put the unsaved-work question about one document and act on the
        answer. True to go on.

        Save writes the document before whatever was asked for happens, and a
        write that failed says so and stops -- going ahead anyway would throw
        the work away *after* being told to keep it. ``message`` names the
        document and ``detail`` is what going ahead would cost, which is what
        differs between the askers.
        """
        answer = self._ask_to_save(message, detail)
        if answer is Choice.CANCEL:
            return False
        return True if answer is Choice.DISCARD else save()

    def _unsaved_documents(self) -> list[tuple[str, Callable[[], bool]]]:
        """Each document holding work the project has not been given, as the
        question to put about it and the save that answers a Save.

        In the order the questions are asked. The shared palette file and the
        levels' own palettes are one document, so one question covers both;
        the secondary entrances are not here, since their window asks its
        own on the same doors (:meth:`_may_discard`).
        """
        found: list[tuple[str, Callable[[], bool]]] = []
        if self._level_unsaved:
            found.append(
                (
                    f"Level {hexnum(self._level, 3)} has unsaved changes.",
                    self.save_level,
                )
            )
        if self._world.edited:
            found.append(("The world map has unsaved changes.", self.save_world_map))
        if self._palette_unsaved:
            found.append(("The colours have unsaved changes.", self.save_palettes))
        if self._strings_unsaved:
            found.append(("The strings have unsaved changes.", self.save_strings))
        if self._map16.tables_edited:
            found.append(
                ("The Map16 tables have unsaved changes.", self.save_map16_tables)
            )
        if self._map16.custom_edited:
            found.append(
                ("The custom tiles have unsaved changes.", self.save_custom_tiles)
            )
        return found

    def _may_close_palettes(self) -> bool:
        """Settle unsaved colours before the panel closes. True lets it go.

        Beside :meth:`_may_lose_palettes`, with one difference: there Discard
        means "go ahead without saving", because what follows -- a close, a
        reopen -- is what takes the work. Closing the panel takes nothing by
        itself, so Discard here has to do the discarding, or the panel would
        close over edits still colouring the canvas with no surface left
        showing them.
        """
        if not self._palette_unsaved:
            return True
        answer = self._ask_to_save(
            "The colours have unsaved changes.",
            "Discarding reverts to the last save.",
        )
        if answer is Choice.CANCEL:
            return False
        if answer is Choice.DISCARD:
            self._discard_palettes()
            return True
        return self.save_palettes()

    def _may_replace(self, level: int) -> bool:
        """Ask before a load puts ``level`` where the level in hand is.

        **The gesture asks, not :meth:`load_level`.** Every way of asking for a
        level comes through here first -- the picker, the trail, a search result
        -- because cancelling has to leave the gesture's own state alone as well:
        the picker back on the level actually held, the trail's finger where it
        was. By the time a load has been asked for, those have already moved.

        Answered for a reload of the same level too. It replaces the document
        exactly as a switch does, so the work goes the same way.
        """
        if self._project is None or self._level is None or not self._level_unsaved:
            return True
        return self._may_lose(
            f"Level {hexnum(self._level, 3)} has unsaved changes.",
            "Loading it again reverts to the last save."
            if level == self._level
            else f"The editor holds one level, so {hexnum(level, 3)} takes its place.",
            self.save_level,
        )

    def _may_leave_for(self, place: Place | None) -> bool:
        """Whether the trail may step to ``place``. True to go ahead.

        A step within the level in hand is a scroll and costs nothing; only one
        that lands in another level replaces the document.
        """
        if place is None or place.level == self._level:
            return True
        return self._may_replace(place.level)

    def _have_somewhere_to_save(self) -> bool:
        """Whether there is a project to write into, saying so when there is
        not. What each of the three Save routes asks first: the work is in
        memory and stays there, which is worth saying rather than a row that
        quietly does nothing."""
        if self._project is not None:
            return True
        self._alert(
            "There is no project open to save into.",
            detail="File > New Project makes one; the work stays in memory until then.",
        )
        return False

    def _confirm(self, message: str, detail: str = "") -> bool:
        """Ask before something that cannot be taken back. True to go ahead.

        Beside :meth:`_alert` and for the same reason: one surface the tests
        replace, rather than a scattering of ``QMessageBox`` calls that each
        hang the suite under Qt's offscreen platform.
        """
        return ask(self, message, detail)

    def _ask_to_save(self, message: str, detail: str = "") -> Choice:
        """Offer to save work about to be lost. Beside :meth:`_confirm`, and the
        seam the tests replace for the same reason."""
        return ask_to_save(self, message, detail)

    def _may_export(self) -> bool:
        """Offer to save work an export would otherwise leave out. True to go on.

        A build reads the project's overlay off disk, so anything unsaved is
        simply not in the cartridge that gets written -- and every document
        is saved into that overlay, so every one is asked about, exactly as
        :meth:`_may_discard` asks. That is the one way this differs from it:
        nothing is lost by going ahead, so Discard here means "export what the
        project last saved" rather than "throw this away".
        """
        if self._project is None:
            return True
        missing = "Not in the project yet, so the export leaves them out."
        return all(
            self._may_lose(message, missing, save)
            for message, save in self._unsaved_documents()
        )

    def _may_discard(self) -> bool:
        """Ask about unsaved work before something outside the level takes it.

        True to go ahead. Closing, opening a project and resizing the cartridge
        all end with the level in hand gone; :meth:`_may_replace` is the same
        question asked by a load.

        One question per unsaved document (:meth:`_unsaved_documents`),
        because they are saved separately and an answer about one says nothing
        about the other. The colours are among them because a reopened
        cartridge re-reads the palette document (`_read_palette`), so an
        unasked question there was a recolour -- or a level's freshly ticked
        palette -- silently thrown away; the strings because their window goes
        with the project, and a window torn down with the work in it would
        take the edits silently.
        """
        if self._project is not None:
            discarding = "Discarding reverts to the last save."
            if not all(
                self._may_lose(message, discarding, save)
                for message, save in self._unsaved_documents()
            ):
                return False
        # And the secondary entrances, which ask the same way.
        if self._secondary_entrances is not None and (
            not self._secondary_entrances.may_close()
        ):
            return False
        return True

    def sync_save_rows(self) -> None:
        """Name Save and Revert after the document they act on, and arm them.

        The one authority on both. They carry keys as well as rows -- Ctrl+S
        among them -- so this is called when what is being edited changes and
        not only when the menu opens.
        """
        # The panel's own Save button answers with the same truth, whichever
        # surface Ctrl+S means at the moment.
        self.palette_dock.set_unsaved(self._palette_unsaved)
        if self._editing_palettes():
            # The panel with the focus is the document Ctrl+S means -- see
            # :meth:`_edit_surface`, which routes Undo the same way.
            self.menu_actions.save.setText("&Save Palettes")
            self.menu_actions.revert.setText("Re&vert Palettes")
            self.menu_actions.save.setEnabled(self._palette_unsaved)
            self.menu_actions.revert.setEnabled(
                self._project is not None and self._project.palette_edited
            )
            return
        if self._mode is EditorMode.MAP16 and self._map16.on_stamp_sheet:
            # A stamp sheet is the world map's document: Ctrl+S is its save,
            # and the map has no revert.
            self.menu_actions.save.setText("&Save World Map")
            self.menu_actions.revert.setText("Re&vert World Map")
            self.menu_actions.save.setEnabled(
                self._project is not None and self._world.ready
            )
            self.menu_actions.revert.setEnabled(False)
            return
        if self._mode is EditorMode.MAP16 and self._map16.on_custom:
            self.menu_actions.save.setText("&Save Custom Tiles")
            self.menu_actions.revert.setText("Re&vert Custom Tiles")
            self.menu_actions.save.setEnabled(
                self._project is not None and self._map16.ready
            )
            self.menu_actions.revert.setEnabled(
                self._project is not None
                and self._map16.ready
                and (self._project.custom_tiles_edited or self._map16.custom_edited)
            )
            return
        if self._mode is EditorMode.MAP16:
            self.menu_actions.save.setText("&Save Map16 Tables")
            self.menu_actions.revert.setText("Re&vert Map16 Tables")
            self.menu_actions.save.setEnabled(
                self._project is not None and self._map16.ready
            )
            # Revert takes the saved files back out *and* drops the edits in
            # hand -- the old dialog's rule: it stands while either exists.
            self.menu_actions.revert.setEnabled(
                self._project is not None
                and self._map16.ready
                and (self._project.map16_edited or self._map16.tables_edited)
            )
            return
        world = self._mode is EditorMode.WORLD
        self.menu_actions.save.setText("&Save World Map" if world else "&Save Level")
        self.menu_actions.revert.setText(
            "Re&vert World Map" if world else "Re&vert Level"
        )
        if world:
            # Ctrl+S saves the world map here, and there is no revert for it
            # in this phase -- the row says which document it would put back
            # all the same, so a greyed row is not a row about some other one.
            self.menu_actions.save.setEnabled(
                self._project is not None and self._world.ready
            )
            self.menu_actions.revert.setEnabled(False)
        else:
            self.menu_actions.save.setEnabled(
                self._project is not None and self._doc is not None
            )
            self.menu_actions.revert.setEnabled(
                self._project is not None and self._level is not None
            )
