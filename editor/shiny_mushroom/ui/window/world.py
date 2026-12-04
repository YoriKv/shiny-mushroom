"""Everything the window does for the world map environment: entering and
leaving, the capture, its chrome and bar, and its save.

The mode itself -- document, history, selection, gestures -- is
:mod:`shiny_mushroom.ui.overworld_mode`, behind the window and handed the
shared widgets. What is here is the window's side: asking the loader for the
map and taking it in (:meth:`WorldMap._request_overworld`,
:meth:`WorldMap._show_overworld`), the world bar and the reveal cap kept true
to the mode (:meth:`WorldMap._world_changed`), the six View toggles that mean
something only while the map has the canvas, the room a growable table is
priced against, and the save that writes the map into the project
(:meth:`WorldMap.save_world_map`).

The mode boundary is the window's own -- entering routes through the level, and
the chrome swap is shared with the Map16 environment
(``MainWindow._show_mode_chrome``) -- so :meth:`WorldMap._enter_world` and
:meth:`WorldMap._leave_world` are the two ends here and nothing more.
"""

from __future__ import annotations

from collections.abc import Callable

from shiny_mushroom import cart_patches
from shiny_mushroom.build import BuildError, asm_runs, world_map_room
from shiny_mushroom.overworld import WorldMap as WorldDocument
from shiny_mushroom.project import HandEditedRegion, ProjectError
from shiny_mushroom.project_overworld import (
    OVERWORLD_NAMES_REGION,
    OVERWORLD_PARTS,
    world_region_models,
)
from shiny_mushroom.ui.overworld_mode import Room
from shiny_mushroom.ui.tile_palette import STAMP_TABS
from shiny_mushroom.ui.window.modes import EditorMode
from shiny_mushroom.ui.window.parts import WORLD_PARTS, WORLD_TABLES, _rebuild_detail
from shiny_mushroom.ui.world_bar import EDIT_ROWS, EVERY_EVENT, NO_EVENTS
from shiny_mushroom.ui.world_reveal import WHOLE
from smw_tools import packed
from smw_tools.asm_codec import AsmRegionError, AsmRegionFull
from smw_tools.asm_regions import region_for
from smw_tools.asm_room import Run
from smw_tools.features import OVERWORLD_TABLES_RELOCATED

__all__ = ["WorldMap"]


class WorldMap:
    """:class:`~shiny_mushroom.ui.main_window.MainWindow`'s world map half."""

    def _set_world_view(self, apply: Callable[[bool], None], on: bool) -> None:
        """One of the map's View toggles: applied only while the map has the
        canvas. Each toggle's action stays checked as it is off the map --
        layer visibility survives a trip out of the mode -- and the mode's
        picture holds the same answer when it comes back."""
        if self._mode is EditorMode.WORLD:
            apply(on)

    def set_world_events(self, on: bool) -> None:
        """The View toggle: the world map with every event replayed."""
        self._set_world_view(self._world.set_events_view, on)

    def set_world_layer1(self, on: bool) -> None:
        """The View toggle: the world map with Layer 1 in or out."""
        self._set_world_view(self._world.set_layer1_shown, on)

    def set_world_layer2(self, on: bool) -> None:
        """The View toggle: the world map with Layer 2 in or out."""
        self._set_world_view(self._world.set_layer2_shown, on)

    def set_world_sprites(self, on: bool) -> None:
        """The View toggle: the world map's sprite markers in or out."""
        self._set_world_view(self._world.set_sprites_shown, on)

    def set_world_frame(self, on: bool) -> None:
        """The View toggle: the framed map's box and border mask in or out."""
        self._set_world_view(self._world.set_frame_shown, on)

    def set_world_tile_marks(self, on: bool) -> None:
        """The View toggle: the tile-function marks in or out."""
        self._set_world_view(self._world.set_tile_marks_shown, on)

    # -- the world map's chrome ------------------------------------------------
    #
    # Entering and leaving the mode, and everything the window puts up or
    # takes down with it: the bars, the menu rows, the panels' turns, the
    # capture the mode is waiting on, and the map's own Save.

    def _world_changed(self) -> None:
        """The world map's document or selection moved: keep the chrome true."""
        self.sync_edit_actions()
        self._update_title()
        # Focusing an event turns the events view on inside the mode; the
        # menu toggle and the bar's box follow rather than lead. Re-checking
        # an already-checked action emits nothing, so this cannot loop.
        if self._mode is EditorMode.WORLD:
            self.menu_actions.world_events.setChecked(self._world.events_view)
        self.world_bar.set_event(self._world_event_pick())
        # Auto-select framing moves the map inside the mode; the bar's map
        # and palette boxes follow rather than lead, as the event box does.
        self.world_bar.set_submap(self._world.submap)
        self.world_bar.set_palette(self._world.palette_index)
        # The panel is the framed submap's colours, so a framing that moved the
        # palette moves it too -- the bar's own palette box reaches
        # `_show_palette` directly, but framing a submap does not. Only when
        # the palette has actually moved: this hook fires on every placement,
        # and rebuilding 256 swatches and the file's named runs under an
        # unchanged palette buys nothing.
        if self._world.palette_index != self._world_palette_shown:
            self._show_palette()
        # A table editor is a view of the same document, so every commit, undo
        # and destination pick lands in its rows too. The event and silent
        # tables also follow the Event box's focus, which arrives through this
        # same hook.
        self.world_tables.refresh()
        self._sync_reveal_filter()
        self._refresh_load_path()

    def _sync_reveal_filter(self) -> None:
        """Put the reveal cap over the map, or take it away.

        Up only while the Events row is the one being edited -- the reveals
        it counts are the entry table's rows, which is what that row edits --
        and alive only with an event focused, since an animation is one
        event's and the all-events view has no single one to step. Off the
        world map entirely it is gone: the level and the Map16 environment
        are looked at through the same viewport.
        """
        on = self._mode is EditorMode.WORLD and self.tile_palette.tab in STAMP_TABS
        self.reveal_filter.setVisible(on)
        if not on:
            return
        event = self._world.focus_event
        events = self._world.document.events if self._world.ready else ()
        rows = len(events[event]) if event is not None and event < len(events) else 0
        step = self._world.preview_step
        self.reveal_filter.follow(rows, WHOLE if step is None else step + 1)
        self.reveal_filter.place()

    def _reveal_capped(self, cap: int) -> None:
        """The panel's pick: freeze the focused event's animation just after
        that reveal, or -- the cap put down -- show it whole again."""
        if self._world.ready:
            self._world.preview_event_step(None if cap == WHOLE else cap - 1)

    def _go_to_submap(self, submap: int) -> None:
        """The world bar's pick: frame the submap, palette following.

        Framing reports nothing back -- unlike the auto-frame a gesture makes,
        which goes through `_world_changed` -- so the bar's palette box and the
        panel's colours are moved here.
        """
        self._world.go_to_submap(submap)
        self.world_bar.set_palette(self._world.palette_index)
        self._show_palette()

    def _world_layer_picked(self, index: int) -> None:
        """The world bar's layer pick: move the palette to that tab, which
        owns what a layer switch means for the selection and the hand. The
        Events row stands for both stamp tabs -- it keeps the one already
        open, and opens the 2x2 sheet otherwise."""
        tabs = EDIT_ROWS[index][1]
        tab = self.tile_palette.tab if self.tile_palette.tab in tabs else tabs[0]
        self.tile_palette.set_tab(tab)

    def set_world_editing(self, index: int) -> None:
        """The Edit menu's Overworld Editing row, or its digit key: edit that
        part of the map. The bar's box and the menu are two handles on the
        palette's tab, so both take the same route to it."""
        self._world_layer_picked(index)

    def _world_event_picked(self, pick: int) -> None:
        """The world bar's event pick: isolate one event on the events view
        -- that event alone replayed and focused -- or show every event, or
        none: the base map, the view down."""
        if not self._world.ready:
            return
        if pick >= 0:
            self._world.set_focus_event(pick)
            return
        self._world.set_events_view(pick == EVERY_EVENT)
        if pick == EVERY_EVENT:
            self._world.set_focus_event(None)

    def _world_event_pick(self) -> int:
        """The bar's Event box row for the mode's state: the focused event,
        every event, or -- the view down -- none."""
        if self._world.focus_event is not None:
            return self._world.focus_event
        return EVERY_EVENT if self._world.events_view else NO_EVENTS

    def toggle_world_map(self, checked: bool) -> None:
        """The Go menu's checkable row: enter the mode, or come back."""
        if checked:
            self._enter_world()
        else:
            self._leave_world()
        self.sync_mode_rows()

    def _enter_world(self) -> None:
        """Put the world map on the canvas, fetching it first if need be."""
        if self._mode is EditorMode.WORLD:
            return
        if self._mode is EditorMode.MAP16:
            # Through the level: no pair of the non-level modes knows how to
            # unwind the other's chrome.
            self._leave_map16()
            if self._mode is EditorMode.MAP16:
                self.menu_actions.world_map.setChecked(False)
                return
        # Not during a load -- a replacing one holds the lock, and even a
        # refresh is about to paint the *level's* picture onto the canvas
        # this mode is taking over.
        if (
            self._path is None
            or self._loader is None
            or self._replacing
            or self._loading
        ):
            self.menu_actions.world_map.setChecked(False)
            return
        self._leaving_the_level()
        self._mode = EditorMode.WORLD
        self._show_mode_chrome(EditorMode.WORLD, True)
        # The panel shows the colours of whatever is on the canvas, so the mode
        # is what moves it: the map's, and named for the map. A capture still
        # in flight leaves it empty until `_show_overworld` calls back -- which
        # is the truth, the level's colours no longer being on screen.
        self._show_palette()
        if self._world.ready and not self._world_stale:
            self._world.activate()
            self._world_changed()
            self.sync_go_menu()
        else:
            self._request_overworld()
        self._refresh_load_path()
        # The title names the mode and marks the mode's own unsaved work, so
        # it changes on the way in whether or not a map is here to show yet.
        self._update_title()

    def _leave_world(self) -> None:
        """Give the canvas back to the level, exactly as it was left."""
        if self._mode is EditorMode.LEVEL:
            return
        self._world.stop_placing()
        # The events view goes down *before* the mode flips: the uncheck
        # routes through :meth:`set_world_events`, whose world-mode guard
        # would drop it a line later -- leaving the mode showing the events
        # twin against an unchecked toggle the next time the map comes up.
        self.menu_actions.world_events.setChecked(False)
        self._mode = EditorMode.LEVEL
        self.menu_actions.world_map.setChecked(False)
        self._show_mode_chrome(EditorMode.WORLD, False)
        self._give_the_canvas_back_to_the_level()

    def flip_world(
        self, x: bool = False, y: bool = False, mirror: bool = False
    ) -> None:
        """The world map's flip rows: the Layer 2 hand, or the selected
        Layer 2 tiles."""
        if self._mode is EditorMode.WORLD:
            self._world.flip(x=x, y=y, mirror=mirror)

    def _request_overworld(self) -> None:
        """Ask the loader for the world map, under the replacing-load lock.

        The same lock a level switch takes, for the same reason: between the
        request and the reply the canvas is about to be replaced, and an edit
        made in the gap would land in a document on its way out.

        The request carries the project's edited graphics files, and only
        those: the map loads its files out of the image the way a level does,
        so an edited one shows only in a capture run over the patched image.
        The colours are recoloured on this side (:meth:`_recoloured_world`)
        and the map's own tables are the document's, so neither rides along.
        """
        self._awaiting_world = True
        self._world_stale = False
        self.statusBar().showMessage("Loading the world map...")
        self._lock(self._loading_dialog.begin_overworld)
        self.overworld_requested.emit(
            cart_patches.saved_graphics_patch(
                self._project, self._rom, self._addresses, self._status_message
            )
        )

    def _show_overworld(self, snapshot) -> None:  # noqa: ANN001 - a queued signal
        self._awaiting_world = False
        self._unlock_after_load()
        self.statusBar().clearMessage()
        if self._mode is not EditorMode.WORLD:
            # The mode was left while the capture ran -- the cartridge was
            # closed, or the fetch failed the toggle back. The snapshot is
            # kept by the worker either way, so nothing is lost.
            return
        if self._world.ready:
            # A map already up, captured again over the graphics as they now
            # stand: a redraw under the new capture, not a reload -- the
            # document, its history and the selection stay, exactly as they
            # do under a colour edit.
            self._world.recolour(self._recoloured_world(snapshot))
            self._world.activate()
            self._world_changed()
            self.sync_go_menu()
            self._recapture_stale_world()
            return
        tiles = layer2 = sheets = sheet_props = sprites = None
        # The parts the project keeps as editable asm regions, each under the
        # name :meth:`OverworldMode.show` takes it as. One table --
        # :data:`~shiny_mushroom.project_overworld.OVERWORLD_PARTS`, the same one the
        # save writes them through -- so a part cannot be saveable and reopen
        # as something else, and a thirteenth cannot be added to one and not
        # the other.
        saved: dict[str, object] = dict.fromkeys(part.name for part in OVERWORLD_PARTS)
        if self._project is not None:
            # Per part, because the parts fail separately: a project with a
            # saved Layer 1 and no Layer 2 baselines still opens with the
            # saved half. What a project cannot say, the capture already
            # holds.
            try:
                tiles = self._project.overworld_tiles()
            except (ProjectError, OSError):
                tiles = None
            try:
                layer2 = self._project.overworld_layer2()
            except (ProjectError, packed.PackedError, OSError):
                layer2 = None
            try:
                sheets = self._project.overworld_sheets()
                sheet_props = self._project.overworld_sheet_props()
            except (ProjectError, packed.PackedError, OSError):
                sheets = sheet_props = None
            try:
                sprites = self._project.overworld_sprites()
            except (ProjectError, OSError):
                sprites = None
            unreadable: list[str] = []
            for part in OVERWORLD_PARTS:
                try:
                    region_for(part.region, self._project.cartridge_base)
                except AsmRegionError:
                    # A feature's own table on a cartridge without the
                    # feature -- the translevel remap's. Nothing assembles
                    # it, so there is nothing to read and nothing to report.
                    continue
                try:
                    saved[part.name] = part.from_model(
                        self._project.asm_rows(part.region)
                    )
                except (ProjectError, AsmRegionError, OSError) as error:
                    saved[part.name] = None
                    unreadable.append(str(error))
            if unreadable:
                # The message is the only thing that names the file and the
                # line, and the map opens on the cartridge's own bytes either
                # way -- so saying nothing would leave somebody looking at a
                # table their edit is missing from with no way to find out why.
                self._status_message(
                    f"{len(unreadable)} saved overworld table"
                    f"{'' if len(unreadable) == 1 else 's'} could not be read: "
                    f"{'; '.join(unreadable)}",
                    12000,
                )
        # The captured name words are the editable region's format only on
        # the targets whose build assembles that fragment -- J's are its own
        # routine's, and the document honestly carries nothing there.
        if saved["level_names"] is None and region_for(
            OVERWORLD_NAMES_REGION
        ).applies_to(self._target_id):
            saved["level_names"] = snapshot.level_names or None
        snapshot = self._recoloured_world(snapshot)
        try:
            self._world.show(
                snapshot,
                tiles,
                layer2,
                sheets,
                sheet_props,
                sprites,
                shape=self._map_shape,
                **saved,
            )
        except ValueError as error:
            # A part that is not this cartridge's shape: a capture of a
            # cartridge whose tables its build's record disagrees about, or a
            # saved fragment from before a feature grew one. Refused with the
            # table named rather than opened at the wrong length, which is what
            # would edit some rows and write the rest off the end.
            self._leave_world()
            self._alert(
                "The world map does not match what this cartridge was built as.",
                detail=f"{error}. Rebuild and reopen its ROM to put the two "
                f"back in step; the levels are unaffected.",
            )
            return
        # The toggle may have been checked while the capture was in flight;
        # the mode only applies a view it was ready for.
        self._world.set_events_view(self.menu_actions.world_events.isChecked())
        # The map arriving is what gives the world bar something to frame.
        self.world_bar.set_palettes(self._world.palette_cgrams)
        self.world_bar.set_submap(self._world.submap)
        self.world_bar.set_auto_select(self._world.auto_select)
        self.world_bar.set_palette(self._world.palette_index)
        # After the map is up, not before: the panel shows the framed submap's
        # colours, and which submap that is, is the mode's to say.
        self._show_palette()
        self._world_layer_changed(self.tile_palette.tab)
        self.world_bar.set_event(self._world_event_pick())
        self.world_bar.setEnabled(True)
        self.sync_go_menu()
        # The map arriving is what makes Ctrl+S mean something here.
        self.sync_save_rows()
        self._recapture_stale_world()

    def _recapture_stale_world(self) -> None:
        """Ask for the map again when a graphics change overtook the capture
        that just arrived -- it was requested over files the project no
        longer has. Once the reply is in, so a capture is never in flight
        twice."""
        if self._world_stale and self._mode is EditorMode.WORLD:
            self._request_overworld()

    def _forget_overworld(self) -> None:
        """Drop the world map with the cartridge it came from.

        Through the ordinary way out (:meth:`_leave_world`), so the mode and
        the canvas never disagree -- :meth:`_forget_map16`'s reason.
        """
        self.world_tables.close()
        if self._mode is EditorMode.WORLD:
            self._leave_world()
        self.menu_actions.world_map.setChecked(False)
        self.menu_actions.world_map.setEnabled(False)
        self.sync_mode_rows()
        self._awaiting_world = False
        self._world_stale = False
        self._level_look = None
        self._level_stale = False
        self._offers_stale = False
        self._map16.drop_world()
        self._world.forget()
        # After the forget, so re-checking cannot re-render a dropped map:
        # the mode's guards answer "not ready" and only the actions move.
        self.menu_actions.world_layer1.setChecked(True)
        self.menu_actions.world_layer2.setChecked(True)
        self.menu_actions.world_sprites.setChecked(True)
        self.menu_actions.world_frame.setChecked(True)
        self.menu_actions.world_tile_marks.setChecked(False)
        self.world_bar.set_palettes(())
        self.world_bar.set_submap(0)
        self.world_bar.setEnabled(False)

    def _price_world_room(self, document: WorldDocument, region_id: str) -> Room | None:
        """The world map mode's pricer: what ``region_id``'s run has to spare
        with ``document``'s rows in it, and whether the cartridge's tables
        already sit in the expansion bank -- or ``None`` for a cartridge
        with no project or no build to price against, which is the answer
        that holds the mode to the stock shape."""
        if self._project is None:
            return None
        try:
            if self._world_runs is None:
                self._world_runs = asm_runs(self._project)
            spare = world_map_room(
                self._project,
                world_region_models(document),
                self._world_runs,
                region_id,
            )
        except (BuildError, ProjectError, AsmRegionError, KeyError, OSError):
            return None
        return Room(spare, OVERWORLD_TABLES_RELOCATED.id in self._features)

    def save_world_map(self) -> bool:
        """Write the world map into the project, reporting success."""
        if not self._have_somewhere_to_save():
            return False
        if not self._world.ready:
            return False
        document = self._world.document
        # The asm-region parts, as the models the save will build from them
        # -- so what needs a budget can be decided here: only a table that
        # differs from the disassembly's own rows is priced, and a map whose
        # tables are stock saves without a build.
        models = world_region_models(document)
        runs: dict[str, Run] | None = None
        try:
            changed = [
                region_id
                for region_id, model in models.items()
                if (stock := self._project.asm_region_stock(region_id)) is not None
                and model != stock
            ]
            if changed:
                runs = asm_runs(self._project)
            self._project.save_world_map(
                tiles=document.tiles,
                layer2=document.layer2 or None,
                sheets=document.sheets or None,
                sheet_props=document.sheet_props or None,
                sprites=document.sprites or None,
                directions=document.directions or None,
                level_events=document.level_events or None,
                level_names=document.level_names or None,
                translevel_levels=document.translevel_levels or None,
                events=document.events or None,
                silent=document.silent or None,
                destroy=document.destroy or None,
                subs=document.subs or None,
                swaps=document.swaps or None,
                warps=document.warps or None,
                exits=document.exits or None,
                sprite_disable=document.sprite_disable,
                asm_runs=runs,
            )
        except AsmRegionFull as error:
            self._alert(
                "The world map could not be saved: its event placements no "
                "longer fit their run of ROM.",
                detail=f"{error.used:,} bytes against {error.room:,} - "
                f"{error.used - error.room:,} must come back out. "
                f"Nothing was saved.",
            )
            return False
        except HandEditedRegion as error:
            # Refused rather than overwritten: the table was edited by hand
            # past what the editor can read, so what it holds is not in this
            # document and saving would throw it away.
            self._alert(
                "The world map could not be saved: one of its tables has been "
                "edited by hand past what the editor can read.",
                detail=f"{error.reason}. Fix {error.path} by hand, or revert "
                f"it from Project > Source Files. Nothing was saved.",
            )
            return False
        except BuildError as error:
            # The runs come from the project's own build; without one an
            # edited asm table cannot be priced, so nothing is saved.
            self._alert(
                "The world map could not be saved: the project has no build "
                "to price its edited overworld tables against.",
                detail=str(error),
            )
            return False
        except packed.RegionFull as error:
            # Not a ProjectError, and worth its own words: the map did not
            # fit, and the way out is taking bytes back out of it.
            what = "Layer 2" if error.region == packed.OVERWORLD_LAYER2 else "event"
            self._alert(
                f"The world map could not be saved: its {what} data no "
                f"longer fits its run of ROM.",
                detail=f"{error.used:,} bytes compressed against "
                f"{error.budget:,} - {error.used - error.budget:,} must "
                f"come back out. Nothing was saved.",
            )
            return False
        except (AsmRegionError, ProjectError, OSError) as error:
            # The asm-region half is the pricing: the runs are read off this
            # build's own symbol file, and a label it has no answer for stops
            # the save rather than moving a row into a run nobody measured.
            self._alert(
                "The world map could not be saved.",
                detail=_rebuild_detail(str(error)),
            )
            return False
        self._world.saved()
        # The overworld's tables went into the overlay, so a memory map on
        # screen is showing the rows they held before this save.
        self._refresh_memory_map()
        # Refresh the build-needed reading against the open cartridge: the
        # save itself always lands (a build re-places what grew), but a part
        # past its in-place slot cannot preview until a rebuild.
        self._world_map_patch()
        said = f"Saved the world map to {self._project.name}"
        if self._project.build_needed:
            said += (
                f" -- {', '.join(self._project.build_needed)} "
                f"need{'s' if len(self._project.build_needed) == 1 else ''} "
                f"a build to preview"
            )
        self.statusBar().showMessage(said, 5000)
        return True

    def _world_parts(self) -> cart_patches.WorldParts:
        """The overworld tables a test run must agree with.

        The in-memory document wins where there is one -- saved or not, it is
        what the visuals show -- and the project's saved overlay answers when
        the mode was never opened.
        """
        if not self._world.ready:
            return cart_patches.world_parts_from_project(
                self._project,
                lambda parts: self._note_skipped(WORLD_TABLES, parts),
            )
        return cart_patches.world_parts_from_map(self._world.document)

    def _world_map_patch(self) -> dict[int, bytes]:
        """The world map as the editor holds it, over the image's own tables."""
        return cart_patches.world_map_patch(
            self._world_parts(),
            self._rom,
            self._addresses,
            self._status_message,
            lambda parts: self._note_skipped(WORLD_PARTS, parts),
        )
