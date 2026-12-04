"""Asking the loader for a level, and everything between the request and the
reply.

A level is drawn by running the cartridge's own loader in the emulator
(:mod:`shiny_mushroom.ui.emulator`), on a thread of its own, so a level is
asked for and arrives later -- :meth:`Loading.load_level` and
:meth:`Loading._show_level` are the two ends of that, and what is here is
everything the gap needs: the lock that keeps an edit off a document about to
be replaced (:meth:`Loading._lock_for_load`), the second half of a cartridge's
first load that captures the player, the one-in-flight rule a held-down arrow
key is held to (:meth:`Loading._refresh_picture`), and the unwind for a load
that never arrived (:meth:`Loading._level_failed`).

The reply is read into the document by :meth:`Loading._read_level`, which is
also what a header edit re-reads without a second round trip; a level going
away is :meth:`Loading._forget_level`. The loader itself is built and released
in :mod:`shiny_mushroom.ui.main_window`, beside the three signals it is asked
through.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import replace
from functools import partial

from PySide6.QtCore import QSize

from shiny_mushroom import project_sprites
from shiny_mushroom.edit import Level
from shiny_mushroom.hexnum import hexnum
from shiny_mushroom.history import History
from shiny_mushroom.level_geometry import geometry, layer2_block_at
from shiny_mushroom.level_snapshot import LevelSnapshot
from shiny_mushroom.objects import parse_objects
from shiny_mushroom.sprite_art import PlayerArt
from shiny_mushroom.sprites import SpriteKind
from shiny_mushroom.ui.loading import CAPTURING
from shiny_mushroom.ui.properties import NO_LEVEL
from shiny_mushroom.ui.window.header import TABLE_SECTIONS
from shiny_mushroom.ui.window.modes import EditorMode, LevelEditing
from smw_tools.features import CUSTOM_SPRITES

__all__ = ["LEVEL_ZOOM", "Loading"]

_log = logging.getLogger(__name__)

# A level never looked at is never opened magnified. A byte map is 256 pixels
# wide and wants magnifying; a level is up to 4096, and inheriting the byte
# map's 4x would open on a hugely magnified corner of one - which reads as the
# render having failed rather than as a zoom setting. The ceiling on the zoom a
# level is framed at (`level_views.framing`), and on the zoom in hand when a
# jump opens one; a level's own remembered view is not capped.
LEVEL_ZOOM = 1


class Loading:
    """:class:`~shiny_mushroom.ui.main_window.MainWindow`'s loading half."""

    # -- levels ---------------------------------------------------------------

    def _level_picked(self, level: int) -> None:
        """The picker asked for a level: the one in hand goes, so ask about it.

        Cancelling puts the picker back on the level actually held. It shows
        what the canvas shows, and leaving it naming a level that was never
        loaded would make the next Previous or Next step from the wrong place.
        """
        if self._may_replace(level):
            self.load_level(level)
        elif self._level is not None:
            self.level_bar.set_level(self._level)

    def open_level_from_map(self, level: int) -> None:
        """Leave the world map and open ``level``, as the map's own buttons
        ask for it -- the cell panel's Open Level and the load path's.

        The load paints the level's canvas, so the map goes down first,
        through the same gate a level switch asks. Either question may
        refuse: the unsaved-level one here, and the unsaved-map one inside
        :meth:`_leave_world`, which puts the menu row back up -- and the
        level below would then load under a canvas the map still holds.
        """
        if not self._may_replace(level):
            return
        self.menu_actions.world_map.setChecked(False)
        self._leave_world()
        if self._mode is EditorMode.WORLD:
            return
        self.load_level(level)

    def load_level(
        self,
        level: int,
        patches: dict[int, bytes] | None = None,
        refreshing: bool = False,
    ) -> None:
        """Ask the emulator for ``level`` and show it when it arrives.

        Returns immediately. The work happens on the loader's thread and comes
        back to :meth:`_show_level` or :meth:`_level_failed`; until then the
        level bar is disabled, which both says "busy" and keeps a second
        request out of the queue while the first is still running.

        **This does not ask about unsaved work**: a load that replaces the
        document is what the gesture already decided on, and the gesture is
        where :meth:`_may_replace` is answered.
        """
        if self._path is None:
            return
        # Note where we were looking before leaving, so that coming back the
        # other way returns to the view rather than to the level's own opening
        # position. Harmless when the load *is* the trail's own doing: it is
        # about to overwrite the entry anyway.
        # Asked of the *argument* rather than of the flag, which is what makes
        # the flag safe to hold at all: a refresh that never came back -- a
        # failed load, an emulator that died -- would otherwise leave it set, and
        # the next real load would keep the document of a different level.
        if self._snapshot is not None and not refreshing:
            self._note_where_we_are_looking()
        # Asked before the loader is built, because building it *is* the boot:
        # the worker starts and runs the cart to the title screen, which is what
        # makes this load seconds rather than a fifth of a second, and the wait
        # is worth naming for the person watching it.
        booting = self._loader is None
        if booting:
            self._start_loader()
        # A load nobody handed patches to still gets the project's, if there is
        # one: a level the project has saved has to come back as *that* level
        # rather than as the cartridge's.
        if patches is None:
            was, self._level = self._level, level
            patches = self._project_patches()
            self._level = was
        # The first request also starts the worker and boots the cart, which is
        # seconds rather than milliseconds - long enough that saying nothing
        # looks like nothing happened.
        self.statusBar().showMessage(f"Loading level {hexnum(level, 3)}...")
        # Set here, where the request is made, so every load says which kind it
        # is rather than inheriting whatever the last one left behind. The
        # palette goes the same way and for the same reason: the capture that
        # comes back has to be read against the colours *this* load booted.
        self._refreshing = refreshing
        self._capture_palette = self._palette_under(patches)
        self._loading = True
        self._refresh_pending = False
        # Which puts the bar out of reach for the load's duration: it is the
        # busy indicator as well as the picker.
        self.sync_level_rows()
        self._lock_for_load(level, replacing=not refreshing, booting=booting)
        self.level_requested.emit(level, patches)

    def _reload_the_canvas_level(self, *, ask: bool = False) -> None:
        """Build the level on the canvas again, from a load made under the
        project as it now stands.

        What every project-tree edit that changes what a level *number means*
        ends with -- a graphics file moved, a level file reverted or restored,
        a label moved, a stream repointed. The document in hand was parsed out
        of bytes the number no longer reads, so it has to be parsed again.

        One place because four sites had written their own two lines and the
        lines had drifted apart. **The unsaved-work question belongs at the
        gesture**, before the files move: asked here it would come too late to
        act on, since a refusal would leave the canvas describing bytes that
        are already gone. ``ask`` is for the one caller whose gesture is in
        another window and cannot ask -- :meth:`_graphics_changed`, where a
        refusal costs only the reload.

        **The mode question is not asked here at all.** The document is rebuilt
        whichever mode holds the canvas; the picture and the chrome wait for
        the level to have the canvas back, which is :meth:`_show_level`'s.
        """
        if self._level is None:
            return
        if ask and not self._may_replace(self._level):
            return
        self.load_level(self._level)

    def _lock_for_load(self, level: int, replacing: bool, booting: bool) -> None:
        """Put the level out of reach while a load that will replace it runs.

        **Only for a load that replaces the document.** Between asking for a
        level and the picture arriving, the document is still the *outgoing*
        level's -- so a drag in that gap moves a record in a level that is on
        its way out, pushes it onto an undo stack about to be thrown away, and
        loses the edit without saying anything. Measured: a drag during a level
        switch moved an object three blocks, and the arriving level came back
        with the object where it started and nothing to undo.

        A **refresh** is the opposite case and must stay live. It brings back a
        picture of the level already held, keeps the document, the selection and
        the undo stack, and costs ~60 ms. That is short, and it is also *every
        edit* -- a held arrow key asks for one per repeat -- so locking it would
        flicker the window out of reach continuously while a level is worked on.

        The bar is **indeterminate**, because there is no progress to report: the
        emulator runs the cart's own loader and either finishes or does not, and
        a bar that crept along on a timer would be an invention.

        **And a modal over it**, because the bar and the disabled view are not
        enough on their own. Neither reaches the keyboard: the shortcuts that act
        on the level are watched for on the *application*, so an arrow key, a
        Delete or an edit typed into the properties panel arrives whatever the
        canvas is doing, and :meth:`_commit` refuses it. Modal is the only shape
        that stops the key being delivered at all.

        **Every replacing load takes it up, not only the slow one.** A
        cartridge's first level is seconds -- the worker starts, the cart boots to
        the title screen, the level loads, and the probe that captures the player
        runs behind it -- and a switch is nearer a fifth of a second. The
        difference is how long the window is out of reach, not whether an edit
        made in that window is dropped. What differs is what it says: ``booting``
        picks the line, so a switch does not claim to be starting an emulator
        that is already running.

        **From the moment the load is asked for**, with no wait first. Holding it
        back until a load has run long -- ``QProgressDialog``'s economy -- would
        keep a fast switch from flashing one up, at the price of a window at the
        start of every load in which the keyboard reaches an editor that will
        refuse it. That window is the defect; the flash is not.

        A refresh, again, gets none of it.
        """
        if replacing:
            # The row a pick carries is the outgoing level's; a dialog
            # reopened over the next one would commit it there.
            self._drop_area_pick()
        self._lock(
            partial(self._loading_dialog.begin, level, booting=booting)
            if replacing
            else None
        )

    def _lock(self, begin: Callable[[], None] | None) -> None:
        """Put the level out of reach, or leave it alone.

        The lock itself is one thing whatever is being loaded --
        :meth:`_lock_for_load` says what it is for -- and ``begin`` is the only
        part that differs: it opens the modal with the line for this kind of
        load. ``None`` is the refresh, which takes none of it.
        """
        replacing = begin is not None
        self._replacing = replacing
        self.view.setEnabled(not replacing)
        self._loading_bar.setVisible(replacing)
        if begin is not None:
            begin()

    def _unlock_after_load(self) -> None:
        """Give the level back, once every part of the load has landed.

        Called from the reply, from the player's artwork arriving behind it, and
        from the failure -- a lock that outlived a failed load would leave the
        editor unusable with no way back short of restarting it.

        **The picture arriving is not the load ending on a cartridge's first
        level.** The probe that captures the player is a second round trip behind
        it, and until it lands the level has no spawn marker: the editor looks
        open, and an edit made against it is refused. So the lock is held across
        both and the dialog says which half it is on; every later load has no
        probe to wait for and ends here.
        """
        if self._awaiting_player_art:
            self._loading_dialog.report(CAPTURING)
            return
        self._replacing = False
        self.view.setEnabled(True)
        self._loading_bar.setVisible(False)
        self._loading_dialog.finish()
        # The cartridge is open and whoever is looking at it is free to press
        # Test Level, which is why the emulator that answers one is booted
        # here rather than then -- see `ready_play_session`. Last, so the boot
        # is behind a window nobody is waiting on, and only over a level that
        # arrived: `_forget_level` unlocks through here too, and it is on its
        # way *out* of a cartridge rather than into one.
        if self._snapshot is not None:
            self.ready_play_session()

    def _show_level(self, snapshot: LevelSnapshot) -> None:
        # A load asked for by an *edit* brings back the picture of a level the
        # editor already holds, so the document it built survives -- along with
        # the selection and the undo stack, which are the whole reason the reload
        # cannot be allowed to look like opening a level.
        refreshing, self._refreshing = self._refreshing, False
        self._loading = False
        # Once a cartridge, and only now that a level is up: the probe runs the
        # game to draw him, so it needs one. Asked for *before* the unlock and
        # waited for by it -- the level is not finished opening until the marker
        # is on it, and the gap between the two is a window where the editor
        # looks ready and an edit is refused. A level whose player could not be
        # captured is a level without a marker rather than a failure, and comes
        # back as ``None`` so this is never left waiting.
        if not refreshing and not self._player_art_asked:
            self._player_art_asked = True
            self._awaiting_player_art = True
            self.player_art_requested.emit()
        self._unlock_after_load()
        previous = self._snapshot if refreshing else None
        if previous is not None and previous.header == snapshot.header:
            # **Keep the graphics the level already had.** An object or sprite
            # edit cannot change them -- VRAM and CGRAM come from the header's
            # tileset -- but a reload comes back with the animated tiles on
            # whatever phase the run happened to stop on, which is a different
            # picture for reasons that have nothing to do with the edit.
            # Measured on level $105, reloading it *unchanged* moved 35 tiles
            # and a palette row, which is 29 blocks of the picture; on $0C2 it
            # is 13% of it. Pinning them stops a drag re-phasing the level's
            # animation under the cursor, and is what leaves the tilemap as the
            # only thing an edit can have changed -- so the diff below is a
            # comparison of two tilemaps rather than of two pictures.
            #
            # Guarded on the header, because a header edit is exactly the case
            # where the tileset *has* changed and the new graphics are the point.
            #
            # The spawn comes along for a related reason: a rebuilt level skips
            # the settling frame, so the player is where the loader put him
            # rather than a frame later, and on a level where he starts falling
            # that is a pixel or two apart. Neither is wrong; drifting between
            # them as you drag is.
            # The camera and Layer 3's scroll are here for the same reason
            # as the spawn, and they matter more: `changed_blocks` reads any of
            # them moving as "something the whole picture is drawn from
            # changed" and falls back to a full render, so leaving them
            # unpinned costs 40 ms of rendering on every other refresh rather
            # than a pixel of marker.
            #
            # What all five have in common is that they describe where the
            # level currently *is*, not what is in it -- and a rebuild does not
            # run a frame of the game, so it cannot advance them the way a full
            # load's settling frame does.
            snapshot = replace(
                snapshot,
                vram=previous.vram,
                # The capture's own colours, not the snapshot's: from the
                # moment a colour is edited the held snapshot wears the
                # recoloured CGRAM, and pinning that would make an undo of the
                # edit have nothing to put back.
                cgram=self._captured_cgram
                if self._captured_cgram is not None
                else previous.cgram,
                spawn=previous.spawn,
                camera_x=previous.camera_x,
                camera_y=previous.camera_y,
                layer3_x=previous.layer3_x,
                layer3_y=previous.layer3_y,
                # Whether that VRAM is laid out compactly goes with it.
                compact=previous.compact,
            )
        if (
            refreshing
            and self._doc is not None
            and self._doc.layer2
            and snapshot.layer2_background
            and (snapshot.layer2_low, snapshot.layer2_high)
            != (self._doc.layer2, self._doc.layer2_high or snapshot.layer2_high)
        ):
            # The document's background wins over the reload's. A refresh
            # carries the edit as a ROM patch when the re-encoding fits its
            # slot -- see `_level_document_patch` -- and this is the case
            # where it could not: the game redecoded the cartridge's own
            # stream, and letting that revert the picture would undo an edit
            # that still stands.
            snapshot = replace(
                snapshot,
                layer2_low=self._doc.layer2,
                layer2_high=self._doc.layer2_high or snapshot.layer2_high,
            )
        # Where each of this level's colours came from, and the level as the
        # palette document has it -- so a saved or held colour edit is on screen
        # without the emulator being asked again. See :meth:`_palette_changed`.
        self._read_provenance(snapshot)
        snapshot = self._recoloured(snapshot)
        self._snapshot = snapshot
        # The panel shows the colours of whatever is on the canvas.
        self._show_palette()
        # And the Map16 editor draws its sheet in the level's own graphics.
        if self._mode is EditorMode.MAP16 and self._map16.ready:
            # A refresh arrived under the mode: the sheet is drawn with the
            # level's graphics, so it follows the new capture.
            self._map16.activate()
        # **Which level this is, before anything reads the snapshot.** Everything
        # keyed by level number -- the test start the marker is drawn at, the
        # catalogue's idea of what it is describing -- is asked for during the
        # read below, and taking the number afterwards meant every one of them
        # answered for the level being left. Measured: with a test start set in
        # one level, opening another drew the marker at the first level's spot.
        self._level = snapshot.level
        self._read_level(keep_document=refreshing, previous=previous)
        if refreshing:
            # A refresh whose header named another tileset dropped the object
            # pictures with the list they belonged to, and this is the path a
            # header edit takes -- so the new tileset's are asked for here.
            # The load below probes for the same reason a load does.
            self._catalog.probe_if_owed()
            # Whatever the document became while this one was out. One load, not
            # one per edit: the picture nobody waited for is not worth drawing.
            if self._refresh_pending:
                self._refresh_pending = False
                self._refresh_picture()
            return
        if not self._level_has_the_canvas:
            # **The canvas is the map's -- or the Map16 sheet's -- so the
            # level does not take it.** Every
            # deliberate level switch is refused over the map at the gesture,
            # but the windows that stay open over it reload the level as a
            # side effect of an edit -- Project > Graphics Files and Project >
            # Level Data both do -- and the load itself has no gesture to be
            # refused at. The document is built and the rows are armed for the
            # mode; the picture and the view are settled on the way back, which
            # is what :attr:`_level_stale` says to :meth:`_leave_world`.
            self._level_stale = True
            self.level_bar.set_level(snapshot.level)
            self._update_title()
            self._refresh_load_path()
            return
        # Where it was last looked at, or framed whole -- see
        # `LevelViews._open_view`. A jump served below centres it again.
        self._open_view(snapshot.level)
        self.level_bar.set_level(snapshot.level)
        self._update_title()
        # Where you have been. After the zoom is settled, because a place is
        # noted as the block in the middle of the viewport and that depends on
        # how much of the level fits in it.
        self._arrive(snapshot.level)
        drawn = sum(1 for sprite in self._sprites if sprite.kind is SpriteKind.SPRITE)
        # Said only where it is true, which is twenty-six level numbers: a
        # "0 on Layer 2" on every other level would read as a layer that is
        # there and empty rather than as one the level does not have.
        layer2 = (
            f" ({len(self._doc.layer2_objects)} on Layer 2)"
            if self._doc is not None and self._doc.layer2_records
            else ""
        )
        self.statusBar().showMessage(
            f"{self.canvas.image.width()}x{self.canvas.image.height()} pixels, "
            f"{len(self._doc.objects) if self._doc else 0} objects{layer2}, "
            f"{len(self._sprites)} sprites ({drawn} drawable), "
            f"loaded in {snapshot.duration * 1000:.0f} ms",
            5000,
        )
        # The load path window follows the open level.
        self._refresh_load_path()
        # Last, and after the zoom is settled: a jump has to scroll to where the
        # record is, and where that lands on screen depends on the zoom the
        # level opened at.
        self._serve_pending()
        self._serve_arrival()
        # Last of all, and only once the level is on the canvas: the catalogue's
        # thumbnails are worth a round trip but nobody is waiting on them, and
        # the loader answers in order.
        self._probe_catalog()

    def _hold_player_art(self, art: PlayerArt | None) -> None:
        """Keep the captured player, draw him, and finish opening the level.

        A repaint is enough for the drawing, unlike a marker that moves: nothing
        of his was in the picture before this arrived, so there is nothing to
        erase. It goes before the unlock so the marker is already on the level
        when the dialog comes down, rather than appearing a frame after it.

        ``art`` is **None when the probe brought nothing back**, and the level is
        handed over either way: a marker that could not be captured is a level
        without one, and an editor that stayed locked waiting for it would be a
        far worse answer than a missing figure.
        """
        if art is not None:
            self._player_art = art
            self._show_picture()
        self._awaiting_player_art = False
        self._unlock_after_load()

    def _read_level(
        self,
        keep_document: bool = False,
        previous: LevelSnapshot | None = None,
    ) -> None:
        """Re-read everything the held snapshot says, and redraw.

        Separate from :meth:`_show_level` because a header edit changes what the
        same snapshot means - the screen count is a header field, and the level
        is that many screens long - without a second emulator round trip.

        ``keep_document`` is what a reload *for an edit* passes. The snapshot
        that comes back is a picture of the level the editor already holds, so
        rebuilding the document from it would hand back the same records under
        different ids and throw away the undo stack -- an edit that undid its own
        history. What is re-read either way is everything derived from the
        picture, above all the footprints, whose offsets an edit has just moved.

        **The shape follows the document when the document is kept**, and the
        snapshot only when a level is being opened. They are the same answer:
        the picture was drawn from the header the document holds, patched into
        the emulator's copy of the cartridge on the way. Preferring the document
        is what says which of the two is the level and which is a picture of it
        -- and it is the difference between a header edit whose shape is in the
        undo stack and one whose shape is whatever the last load happened to
        say.

        ``previous`` is the snapshot this one replaces, and is what turns the
        redraw into a patch: see :meth:`_redraw_over`.
        """
        if self._snapshot is None:
            return
        if not keep_document or self._doc is None:
            # A fresh document, and a history that starts empty: undo belongs to
            # the level being worked on, and a stack that survived a level change
            # would offer to take back an edit made somewhere else.
            custom = (
                self._project is not None
                and CUSTOM_SPRITES.id in self._project.features
            )
            fresh = Level.read(
                self._snapshot.objects,
                self._snapshot.sprites,
                geometry(self._snapshot),
                self._snapshot.header,
                # The pattern as the loader decoded it -- the editable form
                # of the level's Layer 2, where it has one.
                layer2=(
                    self._snapshot.layer2_low
                    if self._snapshot.layer2_background
                    else b""
                ),
                # ...and the other kind of Layer 2, for the levels whose
                # pointer names an object stream instead. Exactly one of the
                # two is ever non-empty.
                layer2_high=(
                    self._snapshot.layer2_high
                    if self._snapshot.layer2_background
                    else b""
                ),
                layer2_objects=self._snapshot.layer2_objects,
                layer2_header=self._snapshot.layer2_header,
                # ...and the five per-level tables, each the project's row
                # where it has one and the image's otherwise.
                **{
                    section.field: self._section_bytes(section, self._snapshot.level)
                    for section in TABLE_SECTIONS
                },
                graphics=self._level_graphics_bytes(self._snapshot.level),
                animation=self._level_animation_region(self._snapshot.level),
                sprite_lists=self._sprite_list_offered(),
                # The built cartridge's own reading of the second extra bit:
                # the snapshot came off that build, so the flag follows what
                # it has rather than what the next build will. A window over
                # a bare cartridge has no project to ask and reads stock.
                custom_sprites=custom,
                extra_counts=self._snapshot.extra_counts,
                # ...and the project's own names for its custom numbers,
                # read off the sprite folders here so the records and the
                # create panel say the same word for one sprite.
                custom_names=(
                    project_sprites.custom_names(self._project) if custom else {}
                ),
            )
            pending, self._pending_repoint = self._pending_repoint, None
            if (
                pending is not None
                and pending[0] == self._snapshot.level
                and self._history is not None
            ):
                # A repoint's own reload: the same replacement, committed onto
                # the level's history as one step wearing the repoint's mark,
                # so the document it replaced -- unsaved edits included -- is
                # an undo away. See :meth:`_walk_repoint`.
                #
                # The rebase keeps the unsaved dot honest for the common case:
                # this document is a fresh parse of what the project holds, so
                # a repoint of a clean level leaves a clean one. A level with
                # edits outstanding keeps its reading, since those edits are
                # down the stack rather than gone -- the dot then errs only
                # towards asking, never towards discarding.
                clean = not self._history.edited
                # The row the dialog edited beside the repoint rides into
                # the same step; the project's saved row is what a repoint
                # of an unedited level reads.
                if pending[2] is not None:
                    fresh = fresh.with_graphics(pending[2])
                self._doc = fresh
                self._history.commit(fresh, pending[1], label=pending[3])
                if clean:
                    self._history.saved()
            else:
                self._doc = fresh
                self._history = History(fresh)
            edit, self._pending_graphics_edit = self._pending_graphics_edit, None
            if edit is not None and edit[0] == self._snapshot.level:
                self._apply_pending_graphics_edit(edit[1])
        shape = self._shape = self._doc.shape
        # What each object actually drew, as blocks. The snapshot reports tilemap
        # offsets, because the loader does; turning one into a block needs the
        # geometry, which is only settled here. Offsets past the end of the level
        # -- an object drawing off the edge -- drop out, and an object the trace
        # has nothing for keeps its record's rectangle.
        #
        # Paired against a fresh parse of the stream rather than against the
        # document's own list, because the two are not the same length: the
        # encoder writes the screen jumps a move needs and the document does not
        # keep them, so zipping the document's records against the loader's
        # footprints would pair a record with somebody else's tiles.
        #
        # Keyed by **uid**, though, and that is a different question from what
        # it is paired by. An offset is a property of the bytes and every edit
        # rewrites them, so a map keyed by offset goes wrong the moment a record
        # is deleted -- every offset after it shifts, and each surviving record
        # inherits its neighbour's tiles. The uid is what an edit carries
        # through, so the offsets are resolved to uids here, once, against the
        # document the snapshot was rendered from.
        #
        # And only when this picture is of the level currently held. A refresh
        # is ~60 ms and the document does not stop moving while it runs: hold an
        # arrow key down and the snapshot that arrives is a picture of the level
        # an edit or two ago. Its footprints describe where
        # those objects *were*, so trusting them would undo exactly the carrying
        # :meth:`_settle` does -- the outlines would snap back a block and then
        # forward again when the next picture landed. The ones already held were
        # carried along with every edit since and are the better answer; a newer
        # picture is already on its way.
        #
        # **Both object streams**, and in the order the loop reached them: the
        # loader runs the same loop again for a Layer 2 level, so the answer is
        # Layer 1's records followed by Layer 2's, and Layer 2's cells are
        # offsets into the other half of the buffer. An offset is only unique
        # *within* a stream, which is why the two are paired separately -- one
        # map from offsets to uids would have Layer 2's first record inherit
        # Layer 1's.
        current = self._doc.streams()[0] == self._snapshot.objects and (
            self._doc.layer2_stream() == self._snapshot.layer2_objects
        )
        if not keep_document or current:
            self._drawn = {}
            at = 0
            for stream, records, block_at in (
                (self._snapshot.objects, self._doc.objects, shape.block_at),
                (
                    self._snapshot.layer2_objects,
                    self._doc.layer2_objects,
                    lambda cell: layer2_block_at(shape, cell),
                ),
            ):
                parsed = parse_objects(stream, shape)
                uids = {obj.offset: obj.uid for obj in records}
                for record, footprint in zip(
                    parsed,
                    self._snapshot.footprints[at : at + len(parsed)],
                    strict=False,
                ):
                    if record.offset not in uids:
                        continue
                    self._drawn[uids[record.offset]] = frozenset(
                        block
                        for block in (block_at(cell) for cell in footprint)
                        if block is not None
                    )
                at += len(parsed)
        # Footprints come from the access counters, which keep one writer per
        # block -- so an object drawn over completely by later ones comes back
        # with an empty set rather than with its blocks. `objects.stack_at`
        # reads an empty entry as "placed no tiles", the same as a screen exit,
        # and such an object is therefore not selectable by clicking it. That is
        # accepted: it is two objects in eighty levels, and the alternative --
        # omitting the entry so the record's own rectangle is used instead --
        # would make a buried object selectable across a box it never drew.
        self._show_screen_grid(shape)
        self._show_screen_exits()
        if not keep_document:
            # A selection belongs to the level it was made in, and the panel has
            # to say so rather than describe an object from the last one.
            self._selection = frozenset()
            self._drop_screen()
            self._marquee = None
            self.properties.show_nothing()
            # And so does what is in hand: an object number picked out of one
            # tileset's list is a different object in the next level's, and a
            # background tile the next level's page may not offer at all.
            self._stop_all_placing()
            # The palette offers this level's page, under this level's
            # colours; the editing mode survives a switch between levels
            # that can serve it and falls back where the new one cannot.
            self._reoffer_background()
        elif self._layer2_chrome_stale:
            # A walk across a repoint step can flip what kind of Layer 2 the
            # level has, and this refresh's snapshot is the first to know --
            # so the kind-derived chrome is re-read here, where an ordinary
            # refresh (every arrow-key repeat) leaves it alone.
            self._layer2_chrome_stale = False
            self._reoffer_background()
        elif self._tables_moved(previous):
            # The Tilemap editor's edit reaches the level as this reload, and
            # what it moved is what the libraries beside the canvas are drawn
            # from -- the Custom Tiles page above all, which is those tables
            # and nothing else. Noted where the level is not on screen, as
            # `_capture_changed` notes its own.
            if self._level_has_the_canvas:
                self._redraw_offers()
            else:
                self._offers_stale = True
        self._sync_level_editing_offer()
        # What can be placed into this level, and what it already holds.
        self._catalog.offer()
        # The footprints and the sprite artwork have both just been re-read, and
        # they are what the resting outlines are traced from.
        self._resting = None
        if keep_document:
            self._check_picture_is_of_this_level()
        # Nothing here decides whether the sprites are decoded again: the plane
        # is a function of the records, their artwork and the memories they are
        # drawn against, and `Picture` compares those itself. A window that had
        # to remember to say so is what let a stale one stay on the canvas.
        self._redraw_over(previous)
        # A level that has just been opened has an empty history and nothing
        # held, and one re-read for an edit has whatever it had -- and the keys
        # for both are the actions' own enabled state.
        self.sync_edit_actions()
        # And there is a level to act on now, which is the other half of what
        # a key can reach.
        self.sync_level_rows()

    def _check_picture_is_of_this_level(self) -> None:
        """Say so when a refresh brought back a picture of a different level
        than the document describes.

        **The invariant a refresh rests on**, and nothing was checking it. The
        streams go out as a patch over the emulator's copy of the cartridge and
        the picture comes back as what the game made of them, so once nothing
        further is queued the two must hold the same bytes. When they do not,
        every derived thing is quietly a picture of the level before the edit:
        the sprite plane is not rebuilt (its trigger is the snapshot's stream
        moving), the artwork for a number the edit added is never captured, and
        the canvas keeps drawing records that are gone. Which is what a deleted
        sprite that will not go away and a new one with no graphics both look
        like -- so it is worth catching where the disagreement is, rather than
        three symptoms later.

        Not an error, and not a dialog: a refresh that lands stale is followed
        by one that does not as soon as anything else is edited, and the level
        in hand is unharmed. The log line is what an investigation needs and the
        status bar is what makes it noticed at all -- warnings go nowhere
        without ``SHINY_MUSHROOM_DEBUG`` set.

        **Only once nothing is queued behind it.** A refresh is ~60 ms and the
        document does not stop moving while it runs, so a picture arriving in
        the middle of a drag is legitimately of the level an edit or two ago --
        see :meth:`_read_level`. That is the ordinary case and not this one.
        """
        if self._doc is None or self._snapshot is None or self._refresh_pending:
            return
        # No patches can be built for an image the base's offsets mean nothing
        # in, so the cartridge's own level is the honest answer there.
        if not self._addressable:
            return
        objects, sprites = self._doc.streams()
        stale = [
            what
            for what, held, drawn in (
                ("objects", objects, self._snapshot.objects),
                ("sprites", sprites, self._snapshot.sprites),
                (
                    "Layer 2 objects",
                    self._doc.layer2_stream(),
                    self._snapshot.layer2_objects,
                ),
            )
            if held != drawn
        ]
        if not stale:
            return
        _log.warning(
            "level $%03X was drawn from a stale %s stream: the document holds "
            "%d/%d bytes and the picture came back from %d/%d",
            self._snapshot.level,
            " and ".join(stale),
            len(objects),
            len(sprites),
            len(self._snapshot.objects),
            len(self._snapshot.sprites),
        )
        self.statusBar().showMessage(
            f"The picture is out of step with the level's {' and '.join(stale)} "
            f"— edit anything to redraw it; please report this",
            8000,
        )

    def _forget_level(self) -> None:
        """Drop the held level. The byte map is not one, and neither is nothing.

        Called when a cart is closed and when one is opened, which is why the
        two things that belong to the *cart* are dropped here as well:

        - **Test starts** are keyed by level number, and level $105 of the next
          cart is a different level -- keeping them would put the marker
          somewhere nobody chose.
        - **The player's artwork** is the cart's own. A hack can draw him
          differently, and the next cart's is a probe or a cache read away.

        The view of the level going is kept first, under the owner it was
        opened for (`LevelViews._remember_view`).
        """
        self._remember_view()
        self._viewing = None
        self._test_start.clear()
        self._offers_stale = False
        self._player_art = None
        self._player_art_asked = False
        self._pending = None
        self._going_to = None
        self._arriving_at = None
        self._snapshot = None
        self._shape = None
        # A screen belongs to the level it is a screen of, and the panel has to
        # stop describing it -- the same rule the record selection follows a
        # few lines down.
        self._drop_screen()
        self.canvas.set_screens_selectable(False)
        self._doc = None
        self._history = None
        self._drawn = {}
        self._selection = frozenset()
        self._marquee = None
        self._resting = None
        # Nor can a refresh waiting for the machine: it would ask for a picture
        # of a document that has gone. Neither is one already in flight -- the
        # reply is disconnected with the loader, and a flag left set would make
        # the next load look like a refresh of a level nobody holds.
        self._refresh_pending = False
        self._refreshing = False
        # And nothing is waiting on a probe for a cartridge that is not open any
        # more. The lock goes with it: a modal left up over no level would have
        # nothing to dismiss it, and a view left disabled no way back. Harmless
        # on the way *in* -- a cart is forgotten before the next one's first
        # level is asked for, which locks again a line later.
        self._awaiting_player_art = False
        self._unlock_after_load()
        # A gesture cannot outlive the level it was made in: a step still being
        # carried when the cart closes would be applied to whatever opens next,
        # and so would an edge still being pulled.
        self._moving = None
        self._floating = None
        self._stretching = None
        self._grip = None
        self._pulled = None
        # ...and neither can something armed but never placed: an object number
        # belongs to a tileset, and the next cartridge's is not this one's.
        self._placing = None
        self._placing_at = None
        self._ghost_art = None
        self._placed_by_drag = False
        # The painting mode goes down with its level: the tile in hand, the
        # library it came from, the selection over its pattern, and the mode
        # itself, whose subject is gone. The clipboard stays, like the record
        # clipboard: copying out of one level and into another is the point.
        self._bg_placing = None
        self._bg_tile_image = None
        self._bg_stroke = None
        self._bg_grab = None
        self._bg_selection = frozenset()
        self._bg_marquee_from = frozenset()
        # The float's edits are already committed, so nothing is lost here;
        # only the right to keep moving them goes down with the level.
        self._bg_hand.land()
        self.level_tile_palette.set_tiles([])
        if self._level_editing is LevelEditing.LAYER2:
            self._level_editing = LevelEditing.RECORDS
            self._sync_level_editing()
        self._sync_level_editing_offer()
        self.view.set_hover_cursor(None)
        self._picture.forget()
        self._sprite_label.clear()
        self.sync_level_rows()
        self.properties.show_nothing(NO_LEVEL)
        # The catalogue's pictures, and everything remembered about having asked
        # for them. They are this cartridge's graphics; the next one's are not
        # these. It also empties the panel, which is what "there is nothing to
        # place into" looks like.
        self._catalog.forget()
        # A byte map has no screens in it, so the grid has nothing to divide -
        # and nothing in it to mark, so the overlays go with the level they
        # belonged to rather than hanging over whatever comes next.
        self.canvas.set_screen_size(QSize())
        self.canvas.set_screen_notes({})
        self.canvas.set_marks(())
        # There is no level, so none of the level keys mean anything: they go
        # dead here and are armed again by the next one that arrives.
        self.sync_edit_actions()

    def _refresh_picture(self) -> None:
        """Ask the emulator to draw the level as the document now has it.

        The level is loaded again with the edited streams written over the
        core's copy of the cartridge -- see
        :func:`~shiny_mushroom.rom_patches.level_patch` -- because the picture is
        the game's own work and there is no shortcut to it that would still be
        the game's answer.

        A cartridge with nowhere to put a stream that has grown is a real
        answer and not a crash: the edit stands, the outlines are right, and the
        status bar says the picture could not be redrawn.

        **One request in flight, and one pending slot that is overwritten.** The
        loader answers requests strictly in order and cannot be told to abandon
        one, so an editor that asked per edit would queue them: measured, four
        arrow-key nudges 150 ms apart produced four serial loads and the right
        picture 1.3 seconds later, and holding the key down did it at the
        keyboard's repeat rate. Only the *last* document is worth a picture, so
        a refresh asked for while one is out sets a flag instead of queueing,
        and :meth:`_show_level` starts the one that matters when the machine
        comes free. The backlog is one load, whatever the fingers do.
        """
        if self._doc is None or self._level is None or self._loader is None:
            return
        if self._loading:
            self._refresh_pending = True
            return
        try:
            patches = self.test_patches()
        except ValueError as error:
            self.statusBar().showMessage(f"Could not redraw the level: {error}", 8000)
            return
        self.load_level(self._level, patches, refreshing=True)

    def _level_failed(self, message: str) -> None:
        # A world map capture reports failure on the same signal, and its
        # unwind is different: back out of the mode, whose canvas never got a
        # picture, rather than re-arming the level chrome.
        if self._awaiting_world:
            self._awaiting_world = False
            self.statusBar().clearMessage()
            self._unlock_after_load()
            self._leave_world()
            self._alert("The world map could not be loaded.", detail=message)
            return
        self.statusBar().clearMessage()
        # A jump whose level never arrived is over. Held, it would fire on
        # whatever level was loaded next and scroll it to a record from a
        # different one.
        self._pending = None
        self._going_to = None
        # And so is a repoint's own reload: the table is written either way,
        # but the undo step belongs to the document that never came -- as
        # does a header accept waiting on a reopen.
        self._pending_repoint = None
        self._pending_graphics_edit = None
        self._drop_area_pick()
        # And the load that failed was not a refresh of anything any more --
        # including one waiting behind it, which would ask the same dead loader
        # the same question and raise a second dialog over this one.
        self._refreshing = False
        self._loading = False
        self._refresh_pending = False
        # Which is what puts the level bar back within reach.
        self.sync_level_rows()
        # Nor is anything still waiting on the probe behind a load that did not
        # arrive: the level it needed to run in never came up, and a lock held
        # for a reply that cannot come is the unusable state again.
        self._awaiting_player_art = False
        self._unlock_after_load()
        self._alert("The level could not be loaded.", detail=message)
