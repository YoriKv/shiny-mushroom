"""Testing it: the test runs, what they carry, and the window they use.

Test > Level plays what is on the canvas and Test > World Map walks the map,
both in the one play window (:mod:`shiny_mushroom.ui.play_window`) -- a second
emulator in a second process, so the picture on the canvas stays where it is.

Two rows are the odd ones out and are here for the name they share. File > Test
ROM builds the project's cartridge and hands the file to whatever emulator the
person has set (:mod:`shiny_mushroom.external_emulator`); Test Level Externally
sends a Lua warp with it, so a Mesen starts where the canvas is
(:mod:`shiny_mushroom.mesen_lua`). Neither patches anything, because the editor
did not start that program: both carry what has been *saved*.

**The emulator is booted before anybody asks for a run.** It is started when a
cartridge's first level lands on the canvas
(:meth:`Testing.ready_play_session`) and lives here rather than in the window,
so pressing Test Level asks a machine already at the title screen for a level
-- two tenths of a second -- instead of starting a process and booting a cart
for three seconds behind a black screen. Closing the window leaves it standing;
what ends it is the cartridge changing, which is :meth:`Testing._close_play`
and the three doors that call it.

**This is the seam an in-memory edit crosses.** Nothing the editor changes is
written to a file for a test run; the run gets it by patching the emulator's
own copy of the cartridge -- see :meth:`Testing.test_patches` for the kinds of
edit that ride, and what is said when one of them cannot.

Not a test module: pytest collects ``test_*.py`` and ``*_test.py`` alone, and
``testpaths`` names ``editor/tests`` rather than the package.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path

from PySide6.QtCore import QPoint

from shiny_mushroom import cart_patches
from shiny_mushroom.addresses import LAYOUT_LAYER1_VERTICAL
from shiny_mushroom.build import rom_path
from shiny_mushroom.cart_image import initial_level_flags
from shiny_mushroom.edit import Level
from shiny_mushroom.external_emulator import LaunchError, is_mesen, launch
from shiny_mushroom.hexnum import hexnum, hexspot
from shiny_mushroom.level_geometry import BLOCK, PlayerPosition
from shiny_mushroom.mesen_lua import SCRIPT_NAME, level_script, overworld_script
from shiny_mushroom.overworld_geometry import (
    DEFAULT_SPAWN,
    WorldSpawn,
    cell_at,
    spawn_for_cell,
)
from shiny_mushroom.overworld_snapshot import save_tables
from shiny_mushroom.project import scanning_once
from shiny_mushroom.rom_patches import entrance_patch
from shiny_mushroom.ui.controls_dialog import ControlsDialog
from shiny_mushroom.ui.play import PlayController
from shiny_mushroom.ui.play_window import OverworldRun, PlayWindow
from shiny_mushroom.ui.settings_dialog import external_emulator
from shiny_mushroom.ui.window.modes import EditorMode
from shiny_mushroom.ui.window.parts import (
    BUILD_ONLY,
    CARRIED_FILES,
    DISASSEMBLY,
    LEVEL_PARTS,
    POINTER_PARTS,
    SOURCE_FILES,
)

__all__ = ["Testing"]


class Testing:
    """:class:`~shiny_mushroom.ui.main_window.MainWindow`'s test-run half."""

    def test_level(self) -> None:
        """Play what is on the canvas, edits and all, in its own window.

        A second emulator in a second process, so the picture on the canvas
        stays where it is and a crash while testing costs the test rather than
        the session, in the one window :meth:`_show_play` keeps.

        The action follows the mode -- over the world map it is "Test World
        Map" and runs :meth:`test_world_map` instead, so one shortcut tests
        whatever is being edited.

        **A run that would not be the level on the canvas says so first.** A
        stream with nowhere to go stops the run the way it stops a save
        (:meth:`_alert`); anything else the image could not be made to carry
        is said and then run, since the rest of the level still is the
        canvas's -- :meth:`_warn_unpatched`.
        """
        if self._mode is EditorMode.WORLD:
            self.test_world_map()
            return
        if self._snapshot is None or self._path is None:
            return
        try:
            patches = self.test_patches()
        except ValueError as error:
            self._alert(
                f"Level {hexnum(self._snapshot.level, 3)} could not be built into a "
                f"test run, so none was started.",
                detail=f"{error}. Only a build can place a stream this long; "
                f"the run would have played the cartridge's own level.",
            )
            return
        self._warn_unpatched()
        self._show_play(self._snapshot.level, patches)

    def edit_controls(self) -> None:
        """What drives the test window's pad, and the offer to import a set.

        A preference of the person's rather than the project's, so it needs no
        cartridge and asks about none. A run that is already up is told to take
        the new bindings rather than being left on the ones it opened with:
        somebody who has just imported their controller wants to try it in the
        window they imported it for.
        """
        if ControlsDialog(self).exec() and self._play is not None:
            self._play.reload_controls()

    def test_world_map(self) -> None:
        """Walk the world map, edits, marked completions and spawn included.

        The same window and worker a level test uses, asked for the other kind
        of run: the game is booted straight onto the map with a fabricated
        save whose tables :func:`~shiny_mushroom.overworld_snapshot.save_tables`
        derives from the marks, standing where the marker R put says.

        The run carries the level document too, so it is refused and warned
        about on exactly the terms :meth:`test_level` gives.
        """
        if self._path is None:
            return
        try:
            run = self._overworld_run()
        except ValueError as error:
            self._alert(
                "The world map could not be built into a test run, so none "
                "was started.",
                detail=f"{error}. The run carries the canvas level as well as "
                f"the map, and only a build can place a stream this long.",
            )
            return
        if run is None:
            self.statusBar().showMessage("The world map is still loading.", 4000)
            return
        self._warn_unpatched()
        self._show_play(None, None, overworld=run)

    def test_rom(self) -> None:
        """Play the whole cartridge, at its title screen, in the play window.

        File's row, because it tests no document in particular: it is the
        cartridge, run -- from the screen the game boots to, through the file
        select and out onto the map, in the editor's own emulator. Nothing is
        patched into it, which is exactly what separates this from Test Level:
        what plays is the *built* image, so an edit that has not been saved
        and assembled is not in it.

        **Which is why it builds first where a build is owed.** A level test
        carries an in-memory edit by patching the emulator's copy of the
        cartridge; nothing can patch in a change to the code, and this run
        does not patch at all. So a stale build is rebuilt through
        :meth:`~shiny_mushroom.ui.main_window.MainWindow.rebuild_project` --
        which asks about unsaved work, reopens what came out, and takes the
        play session down with the cartridge it replaced.

        A build that is *current* is asked the export's question instead, and
        asked it first: the answer changes the question after it. Saving is
        what puts a project ahead of its build, so work saved here leaves a
        build owed, and the second line below is what then runs it. Discarding
        leaves the build current and runs it, which is what discarding meant.
        Neither is asked twice, because only one of them ever has anything
        left to ask about.

        A cartridge opened by hand has no build to owe, so it simply runs.
        """
        if not self._build_is_stale() and not self._may_export():
            return
        if self._build_is_stale() and not self.rebuild_project():
            return
        if self._path is None:
            self._alert(
                "There is no cartridge to test.",
                detail="This run plays the open cartridge from its title "
                "screen; File > Open Project opens one.",
            )
            return
        self._show_play(None, None, cartridge=True)

    def test_rom_external(self) -> None:
        """Build the project's cartridge and open it *elsewhere*, at its title
        screen.

        :meth:`test_rom`'s run in somebody else's emulator: the file
        :meth:`export_rom` would copy, handed to whatever is set in File >
        Settings -- the ordinary build, skipped when nothing has moved -- so
        there is nothing here that could disagree with what the project
        produces.

        The run is of what has been *saved*: a build reads the project's
        overlay off disk, so the unsaved-work question an export asks is asked
        here, on the same terms.
        """
        self._run_externally(warp=False)

    def test_level_external(self) -> None:
        """Build the cartridge and open it *where the canvas is*.

        :meth:`test_rom_external`'s run with the one thing an emulator the editor
        merely launched cannot normally be asked for: a starting point. Mesen
        takes a Lua script on its command line and runs it against the machine,
        so the same warp the editor's own test window drives from Python is
        written out as a script and handed over with the cartridge --
        :mod:`shiny_mushroom.mesen_lua`. The row follows the mode the way Test
        Level does: the level on the canvas, or the world map.

        **Dead unless the emulator on file is a Mesen**, because the warp is
        the whole of what this adds to the row above it -- see
        :meth:`~shiny_mushroom.ui.main_window.MainWindow._sync_rom_size_menu`,
        which greys it. Called anyway -- a shortcut is not the only way in --
        it says which of the two is missing.

        A warp that cannot be *written* is a different matter, and not a run
        that does not happen: the cartridge is still the project's and it still
        opens. What is lost is where it starts, which the status line says.
        """
        self._run_externally(warp=True)

    def _run_externally(self, *, warp: bool) -> None:
        """Both external runs: build, hand the cartridge over, say what happened.

        One method because they differ in one thing -- whether a warp script
        goes with the cartridge -- and agree on everything that can refuse
        them: a project to build, an emulator to open it in, work that would
        not be in the build, and an assembly that failed.
        """
        project = self._project
        if project is None or not project.buildable:
            self._alert(
                "There is no project to test.",
                detail="An external test run opens a project's built "
                "cartridge; File > New Project makes one.",
            )
            return
        emulator = external_emulator()
        if emulator is None:
            self._alert(
                "No external emulator is set.",
                detail="File > Settings names the emulator these rows open the "
                "built cartridge in.",
            )
            return
        if warp and not is_mesen(emulator):
            self._alert(
                f"{emulator.name} cannot be told where to start.",
                detail="Only Mesen runs a script the editor writes for it, "
                "which is what a warp is. File > Test ROM Externally opens "
                "the same cartridge at its title screen.",
            )
            return
        if not self._may_export():
            return
        if self._run_build(project) is None:
            # Nothing to add: the dialog is still up with asar's complaint on
            # it, which is the only thing that says why there is no cartridge.
            return
        cartridge = rom_path(project)
        script, where = (
            self._warp_script(cartridge)
            if warp
            else (None, "it starts at the title screen.")
        )
        try:
            launch(emulator, cartridge, script)
        except LaunchError as error:
            self._alert(
                f"{emulator.name} could not be started.",
                detail=f"{error} File > Settings is where the emulator is set.",
            )
            return
        self.statusBar().showMessage(
            f"Opened {cartridge.name} in {emulator.name} - "
            + (f"warping to {where}." if script is not None else where),
            8000,
        )

    def _warp_script(self, cartridge: Path) -> tuple[Path | None, str]:
        """The Lua warp for this run, and what the status line should say.

        ``(None, reason)`` whenever there is not going to be one -- a document
        that has not arrived yet, a level whose request needs a branch this
        cartridge no longer has, a file that could not be written. Each of
        those is a run that still happens, so the reason is worded to finish
        "Opened <cart> in <emulator> - ".

        The script is written beside the built cartridge and rewritten by every
        run: it is a product of the build in the same sense the ROM is, and
        keeping one per project is what stops a folder of stale warps.
        """
        try:
            text = self._warp_lua()
        except (ValueError, OSError) as error:
            # :class:`BranchNotTheGames` among them, and the cartridge that
            # could not be read for it: neither is a reason to hold the run
            # back, so both are said and then launched past.
            return None, f"it starts at the title screen: {error}."
        if text is None:
            return None, "it starts at the title screen."
        script = cartridge.with_name(SCRIPT_NAME)
        try:
            script.write_text(text, newline="\n")
        except OSError as error:
            return None, (
                f"it starts at the title screen: {SCRIPT_NAME} could not be "
                f"written ({error.strerror or error})."
            )
        return script, self._warp_label()

    def _warp_lua(self) -> str | None:
        """The script for whichever document is being edited, or None for one
        that is not up yet -- a cartridge still opening, a map still loading."""
        if self._mode is EditorMode.WORLD:
            state = self._overworld_save_state()
            if state is None:
                return None
            spawn, settings, flags = state
            return overworld_script(
                spawn.submap,
                spawn.x,
                spawn.y,
                settings,
                flags,
                where=self._addresses,
            )
        if self._snapshot is None:
            return None
        # The built cartridge rather than the image on the canvas: the build
        # that just ran may have moved the branch the request needs, and it is
        # the file the emulator is about to open that has to be asked about.
        return level_script(
            self._snapshot.level,
            rom_path(self._project).read_bytes(),
            where=self._addresses,
        )

    def _warp_label(self) -> str:
        """What the run warps to, as the status line says it."""
        if self._mode is EditorMode.WORLD:
            return "the world map"
        assert self._snapshot is not None
        return f"level {hexnum(self._snapshot.level, 3)}"

    def _warn_unpatched(self) -> None:
        """Say, before a run opens, what it will not be showing.

        The save's counterpart, and the reason this is a modal rather than
        only the status line and the test window's standing notice: an edit
        that cannot reach the image is told with the numbers when it is
        *saved*, and somebody who has just been refused a save and then sees
        a test run come up quietly reads the run as agreeing with the canvas.
        It does not, and the two answers have to be as loud as each other.

        Said every time, for the same reason the save says it every time: the
        run is about to be wrong in a way nothing in the picture shows.

        The words are the standing notice's (:meth:`_play_notice`), so the two
        cannot drift: which parts, and whether they outgrew their run or were
        never patchable at all, is decided once.
        """
        line, detail = self._play_notice()
        if not line:
            return
        self._alert(
            "This test run will not show everything the editor is holding.",
            detail=f"{detail} Everything else in the run is as the editor has it.",
        )

    def _show_play(
        self,
        level: int | None,
        patches: Mapping[int, bytes] | None,
        overworld: OverworldRun | None = None,
        *,
        cartridge: bool = False,
    ) -> None:
        """Put a run up in the play window, building one only if there is none.

        The window is reused where there is one, and it is told the run afresh
        every time: the canvas may have moved on since it was opened, and
        restarting a level nobody is looking at would be worse than not
        reusing it. All three kinds of run go through here, so which cartridge
        the run is made on is said once.

        And what the run could **not** be made to carry is said once here too
        -- the two that patch have just gathered their patches, so
        :meth:`_note_skipped` holds the reading either of them needs.
        """
        if self._path is None:
            return
        # A song being auditioned stops: the run about to start has sound of
        # its own, and two machines heard at once is neither. The player is
        # kept, since the Audio window it belongs to is still open.
        self._stop_audition()
        # A cartridge run carries nothing the editor holds, so the notice --
        # which says which held edit could not be patched in -- has nothing to
        # answer for, and left standing it would be the last run's.
        notice = ("", "") if cartridge else self._play_notice()
        if self._play is not None:
            if cartridge:
                self._play.test_cartridge()
            elif overworld is None:
                self._play.test(level, patches)
            else:
                self._play.test_overworld(overworld)
            self._play.set_notice(*notice)
            self._play.raise_()
            self._play.activateWindow()
            return
        session = self.ready_play_session()
        if session is None:
            return
        self._play = PlayWindow(
            session,
            self._path,
            level,
            patches,
            self,
            overworld=overworld,
            cartridge=cartridge,
        )
        self._play.set_notice(*notice)
        self._play.closed.connect(self._forget_play)
        self._play.show()

    def ready_play_session(self) -> PlayController | None:
        """The booted emulator a test run is asked of, started if it is not up.

        Called when a cartridge's first level lands as well as by
        :meth:`_show_play`, and that is the point of it: the process, the core,
        the ROM and the cart's own boot to the title screen are three of the
        three and a bit seconds a first run used to cost, they have nothing to
        do with which level is asked for, and they can all be paid while
        somebody is looking at their level rather than at a black screen.

        ``None`` without a cartridge, which is the one state in which there is
        nothing to boot. A boot that fails is not reported here -- see
        :meth:`~shiny_mushroom.ui.play.PlayController._boot`.
        """
        if self._path is None:
            return None
        if self._session is None:
            self._session = PlayController(
                self._path,
                base_id=self._base_id,
                target_id=self._target_id,
                role_addresses=self._role_addresses,
                features=self._features,
                role_counts=self._role_counts,
            )
            self._session.failed.connect(self._play_session_failed)
            self._session.boot()
        return self._session

    def _play_session_failed(self, _message: str) -> None:
        """Drop a session that has reported a failure.

        The window says what went wrong and closes -- see
        :meth:`~shiny_mushroom.ui.play_window.PlayWindow._failed` -- and this
        is the other half: a play worker is never retried, so the session
        behind that failure must not be the one the next run is asked of. The
        next run builds a fresh one and pays the boot, which is the honest
        price of a crash.
        """
        self._drop_play_session()

    def _drop_play_session(self) -> None:
        """Shut the test emulator down, if there is one. Safe with none."""
        session, self._session = self._session, None
        if session is not None:
            session.shutdown()
            session.deleteLater()

    def _play_notice(self) -> tuple[str, str]:
        """What the test window says this run is not showing, and why.

        Empty when everything the editor holds reached the image, and three
        kinds of reading otherwise -- see :meth:`_note_skipped`.

        **A skipped part** is one a gatherer could not carry: the edit no
        longer fits the room the built image gives it, and only a build
        re-places it.

        **A :data:`SOURCE_FILES` part** is a file of the project's own that
        moved on disk since the cartridge was built. Nothing outgrew anything
        and nothing was skipped: it is assembler text, and the run shows what
        the last build made of it -- said in its own words, since the skipped
        parts' would be false of it.

        **A :data:`BUILD_ONLY` subject** was never patchable at all. The
        strings and the music tables are saved as assembler text rather than
        as bytes at a known offset, so there is nothing in
        :mod:`shiny_mushroom.cart_patches` that could carry them and nothing
        outgrew anything -- said in their own sentence rather than in the
        skipped parts', which would be false of them.

        :data:`DISASSEMBLY` is filed beside them because it is the same
        reading -- a build is owed -- but it is none of them and does not
        take their words: the cartridge is simply older than the source it was
        built from. It is said only when there is nothing more immediate to
        say instead. :data:`CARRIED_FILES` is filed for the same reason and
        never said at all: every run patches those files in, so the run is
        showing the edit and has nothing to report.
        """
        held = self._skipped.get(BUILD_ONLY, ())
        sources = self._skipped.get(SOURCE_FILES, ())
        parts = [
            part
            for source in sorted(self._skipped)
            if source not in (BUILD_ONLY, SOURCE_FILES, CARRIED_FILES, DISASSEMBLY)
            for part in self._skipped[source]
        ]
        if parts or sources or held:
            said = []
            if parts:
                said.append(
                    f"The {' and '.join(parts)} on the canvas no longer fits "
                    f"the run of ROM the built image gives it, so it cannot be "
                    f"patched in."
                )
            if sources:
                said.append(
                    f"The saved {' and '.join(sources)} changed on disk since "
                    f"this cartridge was built, so the run shows the build's "
                    f"copy."
                )
            if held:
                said.append(
                    f"The saved {' and '.join(held)} are assembler text a "
                    f"build carries rather than bytes a run can be patched "
                    f"with."
                )
            # The source files and the build-only subjects are already saved
            # -- what they are waiting on is the assembler -- so a run showing
            # only those is not asked to save anything first.
            said.append(
                "Rebuild, then open the built image."
                if not parts
                else "Save and rebuild, then open the built image."
            )
            return (
                f"Showing the cartridge's {' and '.join([*parts, *sources, *held])}",
                " ".join(said),
            )
        if DISASSEMBLY in self._skipped:
            return (
                "Showing a cartridge built before the disassembly moved",
                "The disassembly has changed since this cartridge was built, "
                "so this is the older build running. Project > Rebuild (Ctrl+B) "
                "builds it against the source in hand.",
            )
        return "", ""

    def _overworld_save_state(self) -> tuple[WorldSpawn, bytes, bytes] | None:
        """Where the map run starts and the save tables it starts with.

        The half of a world-map run that is about the *map* rather than about
        the cartridge, so both runs that need it can ask: the emulator the
        editor owns, whose run also carries patches, and the external one,
        whose cartridge already has the project's saved edits in it.

        The tables come from the **document** -- the marks are cell-keyed, the
        translevel scan is recomputed, and the event and direction rows are the
        document's own where it carries them, so a repointed or edited table
        means the map as edited; the capture answers only where the document
        has no part. ``None`` before there is a map to answer for.
        """
        snapshot = self._world.snapshot
        if self._rom is None or snapshot is None or not self._world.ready:
            return None
        settings, flags = save_tables(
            self._world.document.tiles,
            self._world.document.level_events or snapshot.level_events,
            self._world.document.directions or snapshot.level_directions,
            initial_level_flags(self._rom, where=self._addresses),
            self._world.completed,
        )
        if self._world.test_spawn is not None:
            spawn = spawn_for_cell(*cell_at(self._world.test_spawn))
        else:
            spawn = DEFAULT_SPAWN
        return spawn, settings, flags

    def _overworld_run(self) -> OverworldRun | None:
        """Everything a world-map test run is made of, or None without a map.

        The save tables come from the *document* -- the marks are cell-keyed,
        the translevel scan is recomputed, and the event and direction rows
        are the document's own where it carries them, so a repointed or
        edited table means the map as edited; the capture answers only where
        the document has no part. The patches carry the level document too --
        its Layer 2 pointer riding along, exactly as a direct test run carries
        it -- but without its entrance override: a level entered from the map
        should show its edits, through its own front door.
        """
        state = self._overworld_save_state()
        if state is None:
            return None
        spawn, settings, flags = state
        # The same set a direct run boots, minus the entrance override: the
        # overworld loads graphics and Map16 tables too, and a level entered
        # from the map has to find its blocks as the editor holds them.
        patches = self._all_patches()
        return OverworldRun(
            submap=spawn.submap,
            x=spawn.x,
            y=spawn.y,
            tile_settings=settings,
            event_flags=flags,
            patches=patches,
        )

    def test_patches(self) -> dict[int, bytes]:
        """The cartridge edits that make a test run show what the editor holds.

        **This is the seam an in-memory edit crosses.** Nothing the editor
        changes is written to a file; a test run gets it by patching the
        emulator's own copy of the cartridge, which costs a level load rather
        than an assembler pass. Every future kind of edit joins here.

        Three kinds today. The **level document**, and which of its two halves
        moved decides how:

        - **A stream that has changed** takes the header with it, in one
          :func:`~shiny_mushroom.rom_patches.level_patch` call, because a stream
          that has *grown* has to be relocated and the header is what points at
          it. The two cannot be patched independently once that is on the table.
        - **A header on its own** -- a header edit, or a header the project has
          saved -- is five bytes at a known offset, so it can never disturb what
          comes after and needs none of the relocation machinery. Which also
          means it still works on a cartridge that machinery cannot read.

        The streams are compared against the **cartridge's own** -- see
        :func:`~shiny_mushroom.cart_patches.level_document_patch` -- so a level
        the project has saved but the build has not yet re-placed is carried
        too, not only the edit still in hand.

        The **test start**, which is here rather than being written into the
        running game because SMW has no in-level teleport: moving the player
        moves him and nothing else, and the level is streamed into VRAM as the
        camera scrolls, so the screen keeps whatever the scroll code had already
        put there. Patching the entrance instead makes the loader build the
        level around the new start, which gets the camera, the terrain and the
        level's sprites right because none of it is being second-guessed. See
        :func:`~shiny_mushroom.rom_patches.entrance_patch`.

        And the **world map** -- see :meth:`_world_map_patch`. Beating the
        level being tested walks out onto the overworld, and it has to be the
        overworld the editor holds, unsaved edits included.
        """
        if self._snapshot is None or self._rom is None or self._doc is None:
            return {}
        if not self._addressable:
            return {}
        # One reading of the project's overlay for the whole gather: what is
        # edited, what is packed and which files the project adds are each
        # asked for by more than one arm below, and none of it can change
        # while one patch set is being built.
        with scanning_once():
            return self._test_patches()

    def _test_patches(self) -> dict[int, bytes]:
        """:meth:`test_patches`' body, inside its one reading of the overlay."""
        assert self._snapshot is not None and self._rom is not None
        return self._all_patches(entrance=self._entrance_patch())

    # -- where a run starts ----------------------------------------------------
    #
    # Test state, never level data: SMW's entrance cannot express an arbitrary
    # position, nothing here is written to a file, and the level on disk is
    # untouched by it -- see `MainWindow._test_start`. The R key that
    # moves it is dispatched by mode in the window; what the key means is
    # here.

    def _test_start_for(self, level: int | None = None) -> PlayerPosition | None:
        """Where a test of ``level`` starts, or None to use its own entrance."""
        if level is None:
            level = self._level
        return None if level is None else self._test_start.get(level)

    def _player_at(self) -> PlayerPosition | None:
        """Where the player marker is.

        The override if there is one, and otherwise what the game itself worked
        out during the load. None when there is no level to stand in.

        Both are :class:`~shiny_mushroom.level_geometry.PlayerPosition`, which is what
        lets this have one return type at all: the override arrives from R
        over a floor and the spawn from the game's own ``$0096``, and only the
        first of those needs converting.
        """
        if self._snapshot is None:
            return None
        override = self._test_start_for()
        return self._snapshot.spawn if override is None else override

    def _set_test_start(self, pos: QPoint) -> None:
        """R: move the test start to the block under the pointer.

        Snapped to the block grid and to its floor, so the player stands on
        what was pointed at rather than inside it -- a level is built out of these
        blocks, and a start that is repeatable is worth more here than one that
        is exact to the pixel.

        **This is the one place a floor is meant**, and so the one place that
        converts. The key says "his feet here"; everything downstream -- the
        marker, the entrance patch, the game -- means ``$0096``, which sits
        above them. :meth:`~shiny_mushroom.level_geometry.PlayerPosition.standing_on`
        is that conversion and the only way in.

        R over the block he already stands on clears the override and puts
        him back at the level's own entrance, which is the only way back and
        is why it is the same key rather than a menu item.
        """
        if self._snapshot is None or self._level is None:
            return
        block_x = (pos.x() // BLOCK) * BLOCK
        floor_y = (pos.y() // BLOCK) * BLOCK + BLOCK
        start = PlayerPosition.standing_on(block_x, floor_y)
        if self._player_at() == start:
            self._test_start.pop(self._level, None)
            where = "the level's own entrance"
        else:
            self._test_start[self._level] = start
            where = hexspot(start.x, start.feet, 4)
        # A repaint, not a redraw. The marker has *moved*, which used to mean
        # drawing the level again -- the one buffer was written into and never
        # cleared, so painting him at the new place left him at the old one too.
        # `_show_picture` now composes from a clean copy every time, so his old
        # pixels were never in it.
        self._show_picture()
        self.statusBar().showMessage(f"Test start: {where}", 4000)

    def _entrance_patch(self) -> dict[int, bytes]:
        """The test start's override of this level's entrance, where one is
        set. A run entered *from the world map* has none: a level reached
        through its own front door should show its edits, not a test start."""
        assert self._snapshot is not None and self._rom is not None
        start = self._test_start_for()
        if start is None:
            return {}
        return entrance_patch(
            self._rom,
            self._snapshot.level,
            start,
            vertical=bool(self._snapshot.screen_mode & LAYOUT_LAYER1_VERTICAL),
            where=self._addresses,
        )

    def _all_patches(
        self,
        entrance: Mapping[int, bytes] | None = None,
        doc: Level | None = None,
    ) -> dict[int, bytes]:
        """Everything the editor holds and the project has saved, over the
        image -- :func:`cart_patches.all_patches` with this window's own
        documents handed in.

        The held level document wins over the project's saved streams for the
        level on the canvas; every *other* level's saved data rides along, so
        a run that walks into one through a screen exit finds it as saved. The
        colours have to be booted rather than recoloured, since a running game
        cannot be asked to recolour itself, and the overworld the run lands on
        has to be the one the editor holds.

        ``doc`` stands in for the held document where a caller has one the
        window has not committed -- a repoint's reload, carrying the header the
        same dialog edited (`MainWindow._repoint_layer2`).

        The gather's own reading rides with it: what the Layer 2 pointer arm
        could not resolve goes where the level document's and the world map's
        skipped parts go, so a repoint put back to stock clears it.
        """
        return cart_patches.all_patches(
            self._project,
            self._rom,
            self._level,
            self._addresses,
            self._build_symbols(),
            self._status_message,
            document=lambda taken: self._level_document_patch(doc, taken=taken),
            map16=self._map16.held_tables,
            held=[
                *([entrance] if entrance else []),
                self._world_map_patch(),
                self._palette_patch(),
                self._level_palette_patch(),
            ],
            note=lambda parts: self._note_skipped(POINTER_PARTS, parts),
        )

    def _saved_assets_patch(self) -> dict[int, bytes]:
        """The project's saved graphics over the image, with the Map16
        tables the editor is holding -- saved or not, they are what the
        sheet shows and so what a run has to agree with.

        One reading of the overlay for the whole gather, because there is no
        outer one: this is called from the catalogue's probe batches
        (:meth:`~shiny_mushroom.ui.previews.Previews.send_batch`) rather than
        from inside :meth:`test_patches`, and the arms below ask what is
        edited and what is packed several times over.
        """
        with scanning_once():
            return cart_patches.saved_assets_patch(
                self._project,
                self._rom,
                self._addresses,
                self._build_symbols(),
                self._status_message,
                map16=self._map16.held_tables,
            )

    def _level_document_patch(
        self, doc: Level | None = None, taken: Sequence[range] = ()
    ) -> dict[int, bytes]:
        """The level document's half of the seam: the stream-and-header or
        header-only patch :meth:`test_patches` documents, and nothing else --
        no entrance override, which is why a world-map run can share it.

        ``doc`` stands in for the held document where a caller has one the
        window has not committed -- a repoint's reload, carrying the header
        the same dialog edited."""
        if self._snapshot is None:
            return {}
        return cart_patches.level_document_patch(
            doc if doc is not None else self._doc,
            self._history,
            self._rom,
            self._snapshot.level,
            self._addresses,
            self._status_message,
            lambda parts: self._note_skipped(LEVEL_PARTS, parts),
            has_background=bool(self._snapshot.layer2_background),
            taken=taken,
        )

    def _forget_play(self) -> None:
        """Let the closed window go, and keep the emulator it was showing.

        The session is the editor's, not the window's: it is still booted, it
        still holds the savestate the last run left, and the next Test Level
        is a restore rather than a boot. :meth:`_drop_play_session` is what
        ends it, and only the cartridge changing calls that.
        """
        play, self._play = self._play, None
        if play is not None:
            play.deleteLater()

    def _close_play(self) -> None:
        """Shut the test window and its emulator down. Safe with neither.

        Called at the doors where the cartridge stops being the cartridge --
        opened, closed, or the window itself going away. The session boots one
        image and patches that image for every run, so a cartridge that has
        been replaced or rebuilt is a session that has to go with it.
        """
        if self._play is not None:
            self._play.close()
        self._drop_play_session()
