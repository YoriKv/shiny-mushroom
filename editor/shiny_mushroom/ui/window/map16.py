"""Everything the window does for the Map16 environment: entering and leaving,
the sheet's picture, its chrome and bar, and its two saves.

The mode itself -- the tables, the custom tiles, the selection and the
gestures -- is :mod:`shiny_mushroom.ui.map16_mode`, behind the window like the
world map's. What is here is the window's side: reading the project's tables
on the way in (:meth:`Map16Environment._enter_map16`), the level's capture
re-dressed in whichever tileset's files the sheet shows
(:meth:`Map16Environment._map16_snapshot`), the bar and the rows kept true to
the mode (:meth:`Map16Environment._map16_changed`), and the two documents'
saves and reverts, which differ only in what they write
(:meth:`Map16Environment._save_map16_document`).

The mode boundary is the window's own, shared with the world map
(``MainWindow._show_mode_chrome``); a stamp sheet is the world map's document,
and its save is that mode's.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

from shiny_mushroom import custom_tiles, level_graphics
from shiny_mushroom.cart_image import vram_with_graphics
from shiny_mushroom.cart_patches import unpreviewed_note
from shiny_mushroom.custom_tiles import CustomTilesError
from shiny_mushroom.hexnum import hexnum
from shiny_mushroom.history import walked
from shiny_mushroom.level_snapshot import LevelSnapshot
from shiny_mushroom.map16 import TILESET_COUNT, Map16Error
from shiny_mushroom.project import Project, ProjectError
from shiny_mushroom.ui.map16_bar import SHEET_2X2, SHEET_6X6
from shiny_mushroom.ui.map16_mode import GRAINS
from shiny_mushroom.ui.window.modes import EditorMode

__all__ = ["Map16Environment"]


class Map16Environment:
    """:class:`~shiny_mushroom.ui.main_window.MainWindow`'s Map16 half."""

    # -- the Map16 environment -------------------------------------------------

    def toggle_map16(self, checked: bool) -> None:
        """The Go menu's checkable row: enter the mode, or come back."""
        if checked:
            self._enter_map16()
        else:
            self._leave_map16()
        self.sync_mode_rows()

    def _enter_map16(self) -> None:
        """Put the Map16 sheet on the canvas, loading the tables if need be."""
        if self._mode is EditorMode.MAP16:
            return
        if self._mode is EditorMode.WORLD:
            # Through the level: no pair of the non-level modes knows how to
            # unwind the other's chrome.
            self._leave_world()
            if self._mode is EditorMode.WORLD:
                self.menu_actions.map16_mode.setChecked(False)
                return
        if (
            self._path is None
            or self._project is None
            or self._snapshot is None
            or self._replacing
            or self._loading
        ):
            self.menu_actions.map16_mode.setChecked(False)
            return
        tables = self._map16.tables
        if tables is None:
            try:
                tables = self._project.map16_tables()
            except (Map16Error, ProjectError, OSError) as error:
                self._alert("The Map16 tables could not be read.", detail=str(error))
                self.menu_actions.map16_mode.setChecked(False)
                return
        self._leaving_the_level()
        self._mode = EditorMode.MAP16
        self.menu_actions.map16_mode.setChecked(True)
        self._show_mode_chrome(EditorMode.MAP16, True)
        if self._map16.tables is tables and self._map16.history is not None:
            # The document outlives the mode, exactly as the world map's
            # does: coming back finds it as it was left.
            self._map16.activate()
        else:
            tileset = self._snapshot.fg_bg_tileset
            if tileset >= TILESET_COUNT:
                # $0F names no tables of its own; opening another tileset's
                # in its place would edit files this level never reads, so
                # the sheet opens on the shared view and says so.
                self.statusBar().showMessage(
                    f"Tileset {hexnum(tileset)} has no Map16 tables of its "
                    "own: showing tileset $00's.",
                    8000,
                )
                tileset = 0
            self._map16.show(
                tables, self._map16_snapshot, tileset, self._custom_container()
            )
        self._map16_changed()
        # The dock's row-colour strip follows the mode: the panel refeeds it
        # now that the sheet holds the canvas.
        self._show_palette()
        self._update_title()

    def _leave_map16(self) -> None:
        """Give the canvas back to the level, exactly as it was left."""
        if self._mode is not EditorMode.MAP16:
            return
        self._map16.stop_placing()
        self._mode = EditorMode.LEVEL
        self.menu_actions.map16_mode.setChecked(False)
        self._show_mode_chrome(EditorMode.MAP16, False)
        owed, self._map16_reload_owed = self._map16_reload_owed, False
        self._give_the_canvas_back_to_the_level()
        if owed:
            # The save's reload waited at the door: the canvas was the
            # sheet's, and now the level's picture is the one to redraw.
            self._refresh_picture()

    def _map16_changed(self) -> None:
        """The Map16 mode moved: keep the bar, the rows and the title in
        step -- :meth:`_world_changed`'s twin."""
        if self._mode is not EditorMode.MAP16:
            return
        self.map16_bar.set_sheet(self._map16.sheet_index)
        self.map16_bar.set_edit_rows(self._map16.edit_rows)
        self.map16_bar.set_editing(GRAINS.index(self._map16.grain))
        self.map16_bar.offer_stamp_sheets(self._world.ready)
        self.map16_bar.offer_custom_sheet(self._map16.custom_ready)
        self.map16_bar.show_pages(
            self._map16.custom_pages(
                self._level_custom_pages(), self._level_background_pages()
            )
            if self._map16.on_pages
            else (),
            self._map16.custom_page,
        )
        self.map16_bar.setEnabled(self._map16.ready)
        for row in self.menu_actions.map16_editing.actions():
            row.setChecked(row.data() == GRAINS.index(self._map16.grain))
        if self._map16.tables_edited or self._map16.custom_edited:
            # The tables the emulator is handed carry the held document, so
            # the level's picture is owed a redraw for an edit and not only
            # for a save -- spent on the way out, whose canvas it is.
            self._map16_reload_owed = True
        self.sync_edit_actions()
        self.sync_save_rows()
        # The trail is the level's -- the sheet is not a place on it -- so
        # Back and Forward grey out here as they do over the map. They stay
        # visible in every mode, so nothing else would take them down.
        self.sync_go_menu()
        self._update_title()

    def _edit_stamp_sheet(self, small: bool) -> None:
        """The Tiles panel's Edit Sheet button: put that stamp sheet on the
        canvas in the Tilemap editor.

        The environment is entered exactly as its Go row enters it -- through
        the level, since no pair of the non-level modes unwinds the other's
        chrome -- and the sheet is then picked as the Sheet box picks one. A
        refused entry leaves the map where it was.
        """
        self.toggle_map16(True)
        if self._mode is not EditorMode.MAP16:
            return
        self._map16_sheet_picked(SHEET_2X2 if small else SHEET_6X6)

    def _map16_sheet_picked(self, index: int) -> None:
        """The Map16 bar's Sheet box: show that sheet. A stamp sheet needs
        the world map captured; refused, the box snaps back to the sheet on
        the canvas, and the status line says why."""
        if not self._map16.set_sheet(index):
            self.map16_bar.set_sheet(self._map16.sheet_index)
            return
        # The palette panel and the dock's colour strip follow the sheet:
        # the level's colours over the tables, the framed submap's over a
        # stamp sheet.
        self._show_palette()
        self._update_title()

    def _level_custom_pages(self) -> tuple[int, ...]:
        """The custom pages the level on the canvas places, for the Page box
        to mark -- its Layer 1 tilemap's high bytes, and a Layer 2 level's."""
        snapshot = self._snapshot
        if snapshot is None:
            return ()
        return custom_tiles.used_pages(snapshot.map16_high)

    def _level_background_pages(self) -> tuple[int, ...]:
        """The background pages the level on the canvas draws its
        background from, for the Page box to mark: a paged background's
        every page, a stock one's page -- out of its high bytes."""
        snapshot = self._snapshot
        if snapshot is None or not snapshot.layer2_background:
            return ()
        return custom_tiles.used_background_pages(snapshot.layer2_high)

    def _map16_page_picked(self, page: int) -> None:
        """The Map16 bar's Page box: put that custom page under the stock
        two, and say so where the page is one the cartridge on screen has no
        room for yet."""
        if not self._map16.set_custom_page(page):
            self._map16_changed()
            return
        self._update_title()
        rom = self._rom
        container = self._map16.held_container
        if rom is None or container is None or not self._addressable:
            return
        if page in custom_tiles.held_pages(
            container
        ) and page in custom_tiles.unpreviewed(
            container, rom, self._addresses, self._build_symbols()
        ):
            self.statusBar().showMessage(unpreviewed_note([page]), 8000)

    def flip_map16(
        self, x: bool = False, y: bool = False, mirror: bool = False
    ) -> None:
        """The Map16 environment's flip rows: the hand, or the selection."""
        if self._mode is EditorMode.MAP16:
            self._map16.flip(x=x, y=y, mirror=mirror)

    def set_map16_editing(self, index: int) -> None:
        """The Map16 bar's Editing box, the Edit menu's row, or its digit
        key: edit at that grain."""
        if self._mode is EditorMode.MAP16:
            self._map16.set_grain(index)

    def _map16_snapshot(self, tileset: int) -> LevelSnapshot | None:
        """The captured level wearing ``tileset``'s own FG/BG slot files.

        The mode shows any tileset's tables, and the honest picture draws
        them with that tileset's graphics: the four layer slots are swapped
        over the captured VRAM exactly as :meth:`_regraphicsed` swaps a
        graphics row's. The colours stay the open level's -- a palette is a
        level's, not a tileset's -- and so does the animated half of FG1,
        which no slot file supplies. Anything this cannot answer falls back
        to the capture unchanged, and so does :data:`~shiny_mushroom.ui
        .map16_sheets.LEVEL_GRAPHICS`: a background page is the open level's,
        drawn in its graphics whatever tileset the tables are shown in.
        """
        snapshot = self._snapshot
        if snapshot is None:
            return None
        if (
            tileset < 0
            or tileset == snapshot.fg_bg_tileset
            or self._rom is None
            or not self._addressable
            or self._captured_graphics is None
            or self._captured_vram is None
        ):
            return snapshot
        try:
            _sprite_row, fgbg_row = level_graphics.tileset_rows(
                self._rom, self._addresses, snapshot.sprite_tileset, tileset
            )
        except (level_graphics.LevelGraphicsError, ValueError):
            return snapshot
        swaps = []
        for slot in range(4):
            was = self._captured_graphics[slot]
            now = fgbg_row[slot]
            if was == now:
                continue
            held = self._graphics_file_vram(was, snapshot.fg_bg_tileset)
            fresh = self._graphics_file_vram(now, tileset)
            if held is None or fresh is None or held == fresh:
                continue
            swaps.append((slot, held, fresh))
        if not swaps:
            return snapshot
        return replace(snapshot, vram=vram_with_graphics(self._captured_vram, swaps))

    def save_map16_tables(self) -> bool:
        """Write the Map16 tables into the project, reporting success."""
        project, sheet = self._project, self._map16
        return self._save_map16_document(
            "Map16 tables",
            ready=sheet.ready and project is not None,
            write=lambda: project.save_map16(sheet.write_tables()),
            saved=sheet.saved,
            error=Map16Error,
        )

    def _save_map16_document(
        self,
        what: str,
        *,
        ready: bool,
        write: Callable[[], None],
        saved: Callable[[], None],
        error: type[Exception],
    ) -> bool:
        """Write one of the Tilemap editor's two documents into the project,
        reporting success -- the tables or the custom tiles, which save the
        same way and differ in ``write``, what ``saved`` tells the mode, and
        the ``error`` the model raises."""
        if not self._have_somewhere_to_save():
            return False
        if not ready:
            return False
        try:
            write()
        except (error, ProjectError, OSError) as failure:
            self._alert(f"The {what} could not be saved.", detail=str(failure))
            return False
        saved()
        # The level's picture is drawn from the cartridge, so it is owed a
        # reload -- on the way out of the mode, whose canvas this is.
        self._map16_reload_owed = True
        self.statusBar().showMessage(f"Saved the {what}", 4000)
        self._map16_changed()
        return True

    def _revert_map16_document(
        self,
        what: str,
        *,
        ready: bool,
        detail: str,
        revert: Callable[[], None],
        said: str,
        error: type[Exception],
    ) -> None:
        """Take one of the Tilemap editor's two documents back out of the
        project and reload it, asking first -- :meth:`_save_map16_document`'s
        counterpart, over the same pair."""
        if self._project is None or not ready:
            return
        if not self._confirm(f"Revert the {what}?", detail):
            return
        try:
            revert()
        except (error, ProjectError, OSError) as failure:
            self._alert(f"The {what} could not be reverted.", detail=str(failure))
            return
        self._map16_reload_owed = True
        self.statusBar().showMessage(said, 4000)
        self._map16_changed()

    def _custom_container(self) -> bytes | None:
        """The project's custom tiles for the Tilemap editor, or ``None``
        where the cartridge on screen was not built with the feature -- the
        sheet is offered for a cartridge that draws it, not for a switch
        that is waiting on a build."""
        if self._project is None or self._addresses.custom_tiles_pages is None:
            return None
        try:
            return self._project.custom_tiles()
        except (ProjectError, OSError) as error:
            self.statusBar().showMessage(
                f"The custom tiles could not be read: {error}", 8000
            )
            return None

    def save_custom_tiles(self) -> bool:
        """Write the custom tiles' container into the project, reporting
        success."""
        project, sheet = self._project, self._map16
        container = sheet.held_container
        grown: list[Project] = []

        def write() -> None:
            saved = project.save_custom_tiles(container)
            if saved.grown:
                grown.append(saved.project)

        done = self._save_map16_document(
            "custom tiles",
            ready=container is not None and project is not None,
            write=write,
            saved=sheet.custom_saved,
            error=CustomTilesError,
        )
        if grown:
            # The pages took a bank past the cartridge's end: the project that
            # builds the larger one is the one to hold, as a graphics save's is.
            self._adopt_project(grown[0])
            self.statusBar().showMessage(
                f"Saved the custom tiles; the cartridge is now "
                f"{grown[0].rom_size.label} to hold their pages",
                8000,
            )
        return done

    def revert_custom_tiles(self) -> None:
        """Take the saved container back out of the project, and reload."""
        project, sheet = self._project, self._map16

        def revert() -> None:
            project.revert_custom_tiles()
            sheet.show_custom(project.custom_tiles())

        self._revert_map16_document(
            "custom tiles",
            ready=sheet.custom_ready,
            detail="The saved container is taken out of the project, every edit "
            "in hand is lost, and so is the undo history. The pages reload as "
            "the disassembly ships them.",
            revert=revert,
            said="Custom tiles put back",
            error=CustomTilesError,
        )

    def revert_map16_tables(self) -> None:
        """Take every saved Map16 file back out of the project, and reload."""
        project, sheet = self._project, self._map16

        def revert() -> None:
            project.revert_map16()
            sheet.show(project.map16_tables(), self._map16_snapshot, sheet.tileset)

        self._revert_map16_document(
            "Map16 tables",
            ready=sheet.ready,
            detail="Every saved edit is taken out of the project, every edit in "
            "hand is lost, and so is the undo history. The tables reload as "
            "the disassembly ships them.",
            revert=revert,
            said="Map16 tables put back",
            error=Map16Error,
        )

    def _map16_busy(self) -> str:
        """Why an import may not write the project's Map16 now, or ``""``:
        the Tilemap editor holding edits nobody saved, which the import
        would write under."""
        if self._map16.custom_edited or self._map16.tables_edited:
            return (
                "the Tilemap editor holds unsaved Map16 edits. Save or revert "
                "them first."
            )
        return ""

    def _map16_imported(self) -> None:
        """An import wrote the project's Map16: the Tilemap editor's
        documents are read again -- at once over the canvas the mode holds,
        and otherwise on the next entry, which reads what it has not got."""
        project = self._project
        if project is None:
            return
        if self._mode is EditorMode.MAP16:
            try:
                tables = project.map16_tables()
            except (Map16Error, ProjectError, OSError) as error:
                self._alert("The Map16 tables could not be read.", detail=str(error))
                return
            self._map16.show(
                tables,
                self._map16_snapshot,
                self._map16.tileset,
                self._custom_container(),
            )
            self._map16_changed()
        else:
            self._map16.forget()
        self._map16_reload_owed = False

    def _walk_map16(self, back: bool) -> None:
        """One step along the Map16 stack, said out loud."""
        taken = self._map16.walk(back)
        if taken is not None:
            self.statusBar().showMessage(walked(back, taken), 2000)

    def _forget_map16(self) -> None:
        """Drop the Map16 environment with the project it was editing.

        Through the ordinary way out, so the canvas is the level's again --
        its picture, zoom and middle -- before the mode says so: a mode flag
        flipped over the sheet's picture would have the sheet's view noted
        as the level's. The reload a sheet edit owed is not spent: the
        project it was for is going.
        """
        self._map16_reload_owed = False
        self._leave_map16()
        self.menu_actions.map16_mode.setChecked(False)
        self._map16_reload_owed = False
        self._map16.forget()
        self.map16_bar.setEnabled(False)
