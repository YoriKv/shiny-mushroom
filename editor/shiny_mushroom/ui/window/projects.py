"""The project: choosing, making, opening, building it, and knowing whether
its cartridge is current.

A project *is* a ROM -- assembled from the disassembly, the extracted assets
and its own overlay (:mod:`shiny_mushroom.project`) -- so opening one means
building it and opening what came out, and every setting of the project's
that changes what the build reads ends the same way: a rebuild and a reload
(``MainWindow.use_project``). Editing works without one; what a project adds is
somewhere to put the result, and the readings here are about that somewhere --
which project, whether its cartridge is the one its next build would make, and
what a test run could not carry into the cartridge on the canvas that only a
build can (:mod:`shiny_mushroom.ui.window.parts`).

``use_project`` itself stays in :mod:`shiny_mushroom.ui.main_window`, beside
:meth:`~shiny_mushroom.ui.main_window.MainWindow.load_file`, the door it opens
the built cartridge through.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtGui import QActionGroup
from PySide6.QtWidgets import QDialog, QFileDialog

from shiny_mushroom import APP_NAME, cart_patches, source_files
from shiny_mushroom.build import (
    rom_path,
    stale_disassembly,
    symbol_file,
)
from shiny_mushroom.cart_image import headered, headerless
from shiny_mushroom.external_emulator import is_mesen
from shiny_mushroom.project import (
    PROJECT_FILE,
    Project,
    ProjectError,
    projects,
    projects_root,
    unused_name,
)
from shiny_mushroom.setup import (
    SetupError,
    Stage,
    readiness,
    start_project,
)
from shiny_mushroom.ui.features_dialog import FeaturesDialog
from shiny_mushroom.ui.patches_dialog import PatchesDialog
from shiny_mushroom.ui.project_dialog import (
    CART_FILTER,
    BpsDialog,
    CartridgeDialog,
    ChooseProjectDialog,
    NameDialog,
    open_projects_folder,
)
from shiny_mushroom.ui.settings import load_str_setting, save_str_setting
from shiny_mushroom.ui.settings_dialog import SettingsDialog, external_emulator
from shiny_mushroom.ui.source_files_dialog import SourceFilesDialog
from shiny_mushroom.ui.window.parts import (
    BUILD_ONLY,
    CARRIED_FILES,
    DISASSEMBLY,
    POINTER_PARTS,
    SOURCE_FILES,
)
from shiny_mushroom.words import counted
from smw_tools.bases import BaseError
from smw_tools.bases import base as rom_base
from smw_tools.rom_sizes import bytes_label
from smw_tools.symbols import SymbolTable, load_symbols

__all__ = ["EXPORT_KEY", "PROJECT_KEY", "Projects", "project_stamp"]

#: The project last worked in, so a returning session offers it first.
PROJECT_KEY = "project/current"
#: The folder the last ROM was exported to. Where someone puts a built
#: cartridge is a habit -- an emulator's folder, a share, a flash cart -- and it
#: is nowhere near the projects folder, which is why the chooser cannot just
#: open there.
EXPORT_KEY = "export/folder"

#: The chooser's filter for File > Export BPS Patch.
BPS_FILTER = "BPS patches (*.bps);;All files (*)"


def project_stamp(project: Project) -> int | None:
    """When ``project``'s record was last written, or ``None`` without one.

    Every edit the project saves stamps its metadata modified, and the file is
    rewritten atomically each time, so its clock is a change count that never
    repeats -- where the ``modified`` text inside it, kept to the second, would
    call a save made in the same second as the build it followed nothing.
    """
    try:
        return (project.root / PROJECT_FILE).stat().st_mtime_ns
    except OSError:
        return None


class Projects:
    """:class:`~shiny_mushroom.ui.main_window.MainWindow`'s project half."""

    def export_rom(self, *, with_header: bool = False) -> None:
        """Build the open project's cartridge and write a copy of it elsewhere.

        The build comes first, and it is the ordinary one -- assembling is
        skipped when nothing has moved since last time, so exporting work that
        has already been built is the file chooser and a copy. What lands is
        exactly the cartridge the editor edits and Test Level runs; there is no
        second build path for an export to disagree with.

        ``with_header`` puts the 512-byte copier header on the front, which is
        what some emulators, patchers and flash carts still expect. Nothing
        else differs between the two, which is why this is one method behind
        two menu rows.
        """
        built = self._built_for_export()
        if built is None:
            return
        project, image = built
        # `.smc` for the headered spelling and `.sfc` for the plain one: it is
        # what the header meant when the two extensions were copier formats,
        # and what every emulator's file chooser is still written to expect.
        self._write_export(
            f"Export {'Headered ' if with_header else ''}ROM",
            f"{project.name}{'.smc' if with_header else '.sfc'}",
            CART_FILTER,
            headered(image) if with_header else image,
        )

    def export_bps(self) -> None:
        """Build the open project's cartridge and write the BPS patch that
        turns the clean cartridge into it.

        The cartridge is the one :meth:`export_rom` writes, from the same
        build; the clean one is its release's stock build
        (:func:`~shiny_mushroom.build.clean_cartridge`). Both unheadered, as
        the format expects.
        """
        built = self._built_for_export()
        if built is None:
            return
        project, image = built
        patch = BpsDialog.run(project, image, self)
        if patch is None:
            return
        self._write_export("Export BPS Patch", f"{project.name}.bps", BPS_FILTER, patch)

    def _built_for_export(self) -> tuple[Project, bytes] | None:
        """The open project, built, and its cartridge unheadered -- or
        ``None`` where there is none to export, said to the person."""
        project = self._project
        if project is None or not project.buildable:
            self._alert(
                "There is no project to export.",
                detail="An export is a copy of a project's built cartridge; "
                "File > New Project makes one.",
            )
            return None
        if not self._may_export():
            return None
        if self._run_build(project) is None:
            # Nothing to add: the dialog stays up with asar's complaint on it,
            # which is the only thing that says why there is no cartridge.
            return None
        try:
            # Normalised on the way in, so what an export adds is all that
            # differs: a build writes a headerless image, and an export that
            # assumed so would be wrong the day one does not.
            return project, headerless(rom_path(project).read_bytes())
        except OSError as error:
            self._alert(
                "The built cartridge could not be read.",
                detail=error.strerror or str(error),
            )
            return None

    def _write_export(
        self, title: str, name: str, file_filter: str, written: bytes
    ) -> None:
        """Ask where ``written`` goes, offering ``name`` in the folder last
        exported to, and write it there."""
        suffix = Path(name).suffix
        folder = load_str_setting(EXPORT_KEY) or str(Path.home())
        chosen, _ = QFileDialog.getSaveFileName(
            self, f"{APP_NAME} - {title}", str(Path(folder) / name), file_filter
        )
        if not chosen:
            return
        destination = Path(chosen)
        # A name typed without one. A filter may offer several extensions, so
        # which was meant is this row's answer rather than the chooser's.
        if not destination.suffix:
            destination = destination.with_suffix(suffix)
        try:
            destination.write_bytes(written)
        except OSError as error:
            self._alert(
                f"Could not write {destination.name}.",
                detail=error.strerror or str(error),
            )
            return
        # Only once it has landed: a folder that could not be written to is not
        # the one to offer first next time.
        save_str_setting(EXPORT_KEY, str(destination.parent))
        self.statusBar().showMessage(
            f"Exported {destination.name} - {len(written):,} bytes", 5000
        )

    def _project_patches(self) -> dict[int, bytes]:
        """What the open project has already saved for the level being
        loaded, with the Map16 tables the editor is holding over them.

        :func:`~shiny_mushroom.cart_patches.all_patches` with no held document:
        a level *arriving* is the one door where the project's saved streams
        are the answer, because the level being loaded is not yet the one the
        editor holds. The reading rides with it as it does through every other
        door -- a reading no gather makes is a reading nothing clears, which
        would leave a repoint put back to stock reported as still needing a
        build.
        """
        return cart_patches.all_patches(
            self._project,
            self._rom,
            self._level,
            self._addresses,
            self._build_symbols(),
            self._status_message,
            map16=self._map16.held_tables,
            custom=self._map16.held_container,
            note=lambda parts: self._note_skipped(POINTER_PARTS, parts),
        )

    def _build_symbols(self) -> SymbolTable | None:
        """The open project's build symbols, or ``None`` before a first build.

        Held against the file's identity rather than re-parsed per level load:
        the table is asked for on every load and redraw, and only a build
        moves it. A changed stat re-reads; a changed project changes the path,
        which is part of the key.
        """
        if self._project is None:
            return None
        path = symbol_file(self._project)
        try:
            stat = path.stat()
        except OSError:
            return None
        key = (str(path), stat.st_mtime_ns, stat.st_size)
        if self._symbols_held is not None and self._symbols_held[0] == key:
            return self._symbols_held[1]
        try:
            table = load_symbols(path)
        except OSError:
            return None
        self._symbols_held = (key, table)
        return table

    # -- starting a project --------------------------------------------------

    def require_setup(self) -> bool:
        """Get the editor to a state where a level can be edited and kept, or
        report that it could not be.

        **The setup is not optional and it is not partially completable.** Each
        of the states short of :attr:`~shiny_mushroom.setup.Stage.READY` is
        degenerate rather than merely lesser: without a cartridge the emulator
        cannot boot, so there is no picture to edit, and without a project an
        edit is work with nowhere to go that looks exactly like work being kept.
        The app has nothing useful to do in either, so it does not offer to sit
        in one.

        So this loops rather than falling through. Every pass re-asks what is
        missing, because the answer moves: extracting a cartridge is a minute
        during which a project folder can appear, and a dialog can fail without
        the person having chosen to stop. It ends only when the state is
        ``READY``, or when the answer to a step is the one that ends the
        session -- and it says which by returning ``False``, so
        :func:`~shiny_mushroom.app.main` can close without ever showing a window
        that does not work.

        Called before the window is shown, which is what makes "cannot be used"
        literal instead of a matter of greyed-out menus.
        """
        while True:
            where = readiness()
            if where.stage is Stage.READY and self._project is not None:
                return True
            if not where.has_assets:
                if self.choose_cartridge() is None:
                    return False
                continue
            if not self._resolve_project():
                return False

    def _resolve_project(self) -> bool:
        """Open or make the project to work in. False to end the session.

        A returning person is offered the one they were last in, preselected --
        which is nearly always the answer, and is why the last project is
        remembered at all. With none on disk there is nothing to choose between
        and the naming dialog is the whole question.
        """
        existing = projects()
        if not existing:
            return self.new_project() is not None
        answer = ChooseProjectDialog.ask(
            tuple(existing),
            load_str_setting(PROJECT_KEY) or None,
            self,
        )
        if answer is None:
            return False
        if answer is True:
            # "New Project..." from inside the chooser. Backing out of the name
            # is not the end of the session -- there are projects to choose from,
            # so the loop simply asks again and the chooser is there to pick one.
            self.new_project()
            return True
        chosen = next((found for found in existing if found.name == answer), None)
        if chosen is None:
            return True  # vanished between listing and choosing; ask again
        self.use_project(chosen)
        return True

    def choose_cartridge(self, wanted: str | None = None) -> str | None:
        """Ask for a reference cartridge and extract its assets.

        Reachable from the menu as well as from the first run, because the
        assets can be deleted, an extraction can be interrupted, and a second
        release can be added beside the first -- each release's graphics have
        their own set, so a new cartridge adds to what is on disk. Any release
        is taken unless ``wanted`` names one, which is refused by
        :func:`~shiny_mushroom.setup.inspect` for any other, saying why.
        """
        version = CartridgeDialog.run(self, wanted)
        if version is not None:
            self.statusBar().showMessage(
                f"Extracted the {version} cartridge's graphics, music and samples",
                6000,
            )
        return version

    def new_project(self) -> Project | None:
        """Make a project and open it."""
        if not self._may_discard():
            return None
        existing = projects()
        answer = NameDialog.ask(
            unused_name(), tuple(found.name for found in existing), self
        )
        if answer is None:
            return None
        name, base_id, target_id = answer
        try:
            # The base and target are fixed here and never again: an overlay is
            # written in its base's own paths and read against its target's
            # asset set, so there is no later setting that could change either
            # without being a migration. See `docs/smw/rom-bases.md`.
            project = start_project(name, base_id=base_id, target_id=target_id)
        except (SetupError, ProjectError, BaseError, OSError) as error:
            self._alert("The project could not be created.", detail=str(error))
            return None
        self.use_project(project)
        self.statusBar().showMessage(
            f"Created project {project.name} on {project.spec}{self._base_caveat()}",
            8000,
        )
        return project

    def open_project(self, project: Project) -> None:
        """Switch to ``project``, asking about unsaved work first.

        Reopened from its folder rather than taken as handed in, so a project
        naming a ROM base this build does not have is refused by the model --
        with the base named -- instead of being laid over the default and
        quietly assembling stock levels. See
        :meth:`~shiny_mushroom.project.Project.open`.
        """
        if project.root == (self._project.root if self._project else None):
            return
        if not self._may_discard():
            return
        try:
            opened = Project.open(project.root)
        except ProjectError as error:
            self._alert(f"{project.name} could not be opened.", detail=str(error))
            return
        self.use_project(opened)
        self.statusBar().showMessage(
            f"Opened project {opened.name} on {opened.spec}{self._base_caveat()}",
            8000,
        )

    def reveal_projects(self) -> None:
        """Show the projects folder in the desktop's file manager.

        The one place the editor says where its projects actually are: the
        folder is under the platform's application-data directory, which is
        somewhere nobody navigates to by hand on any of the three.
        """
        if not open_projects_folder():
            self._alert(
                "The projects folder could not be opened.",
                detail=str(projects_root()),
            )

    def fill_project_menu(self) -> None:
        """Rebuild the Open Project submenu from what is on disk.

        As it opens rather than when a project is made, because a project folder
        is an ordinary folder: one can appear or vanish while the app is running,
        and a list built once would offer to open something that is gone.
        """
        menu = self.menu_actions.open_projects
        menu.clear()
        found = projects()
        if not found:
            empty = menu.addAction("No projects yet")
            empty.setEnabled(False)
            return
        for project in found:
            # The base beside the name, in the `<base>/<target>` spelling: two
            # projects on different bases build different cartridges, and the
            # name alone does not say which is which.
            action = menu.addAction(f"{project.name}\t{project.spec}")
            action.setCheckable(True)
            action.setChecked(
                self._project is not None and project.root == self._project.root
            )
            # A base this build does not have is shown and disabled rather than
            # left out: the project exists, and a menu it is missing from reads
            # as work that has gone.
            action.setEnabled(project.buildable)
            if not project.buildable:
                action.setToolTip(
                    f"This build does not have the ROM base {project.base_id!r}."
                )
            action.triggered.connect(
                lambda _checked=False, chosen=project: self.open_project(chosen)
            )

    def edit_settings(self) -> None:
        """The application's own preferences, in a form.

        Everything it sets belongs to the person rather than to what they have
        open, so it needs no project and asks nothing about one. The dialog
        writes the store itself on OK; what follows here is the one row a
        preference decides -- Test Level Externally, which is dead unless the
        emulator on file is a Mesen, since warping is the whole of what it
        adds to File > Test ROM Externally. That row carries a key, so it
        cannot wait for its menu to be opened.
        """
        SettingsDialog(self).exec()
        self.sync_project_menu()

    def sync_file_menu(self) -> None:
        """Put the File menu's rows in step with what is open.

        The exports arm on whether there is a project to build -- not on
        whether a cartridge is open. What an export writes is the *project's*
        build, and the image on the canvas may be a byte map or a file handed
        in on the command line, neither of which this offers to copy anywhere.
        """
        exportable = self._project is not None and self._project.buildable
        self.menu_actions.export.setEnabled(exportable)
        self.menu_actions.export_headered.setEnabled(exportable)
        self.menu_actions.export_bps.setEnabled(exportable)
        # The external run hands over what the exports copy, so it asks their
        # question and not a word more: which emulator is set is answered when
        # the row is used, since a row greyed for an unset preference is a row
        # that cannot say what preference it wants.
        self.menu_actions.test_rom_external.setEnabled(exportable)
        # The internal one asks less, because it needs less: a cartridge to
        # play, whether it came from a project or off the command line. A
        # project's stale build is the row's own to run before it plays.
        self.menu_actions.test_rom.setEnabled(self._path is not None)
        self.sync_save_rows()

    def sync_project_menu(self) -> None:
        """Arm the open project's settings on whether there is one to set."""
        self._sync_rom_size_menu()

    def _sync_rom_size_menu(self) -> None:
        """Grey the ROM Size row out when the size is not this window's to
        change: whenever there is no project, since the size is a project's
        setting rather than the application's, and on a base that offers one."""
        project = self._project
        self.menu_actions.rom_sizes.setEnabled(
            project is not None
            and project.buildable
            and rom_base(project.base_id).expandable
        )
        # Patches are a project's setting by the same reasoning, but need no
        # room of their own -- an org-only patch fits a stock cartridge.
        self.menu_actions.patches.setEnabled(project is not None and project.buildable)
        # The features are that build's too: what a switch does is decided
        # against the project's base, its cartridge size and its overlay.
        self.menu_actions.features.setEnabled(project is not None and project.buildable)
        # The Level Data window only reads, so any project will do -- its rows
        # are the project's tree through the overlay, buildable or not.
        self.menu_actions.level_data.setEnabled(project is not None)
        # And the memory map for the same reason. It shows less without a
        # build -- the tables are the symbol file's to place -- but the banks,
        # the level data and the padding are read from the source and are as
        # true before a first build as after one.
        self.menu_actions.memory_map.setEnabled(project is not None)
        # The Audio window needs the project's *build* -- every byte it reads
        # is in the cartridge and every address comes off the symbol file --
        # but the row stays armed with a project and says so when there is no
        # build, which is a reason rather than a dead row.
        self.menu_actions.audio.setEnabled(project is not None)
        # The strings are the project's overlay, so they need one too.
        self.menu_actions.strings.setEnabled(project is not None)
        # The secondary entrances are the project's overlay, like the strings:
        # the tables are read out of its tree and saved back into it.
        self.menu_actions.secondary_entrances.setEnabled(project is not None)
        # Hand editing needs a base tree to copy files out of, which is what
        # buildable answers: an overlay over a base this build has not got can
        # be listed but nothing can be added to it.
        self.menu_actions.source_files.setEnabled(
            project is not None and project.buildable
        )
        # The graphics files are a reading of the project's set, built or not.
        self.menu_actions.graphics_files.setEnabled(project is not None)
        self.menu_actions.import_rom_graphics.setEnabled(project is not None)
        # The external test run is a Level-menu row asking a Project-menu
        # question -- what it opens is the project's build -- and it carries
        # Ctrl+Shift+R, so like Rebuild below it cannot wait for the menu it
        # lives in to be opened: a disabled action's shortcut is a dead key.
        #
        # Plus the one question no other row asks: whether the emulator on file
        # can be told where to start. Only Mesen can, and warping is the whole
        # of what this row adds to File > Test ROM Externally.
        emulator = external_emulator()
        self.menu_actions.test_external.setEnabled(
            project is not None
            and project.buildable
            and emulator is not None
            and is_mesen(emulator)
        )
        self._sync_rebuild_action()

    def _sync_rebuild_action(self) -> None:
        """Arm Rebuild on whether the project's next build has anything to do.

        :func:`~shiny_mushroom.build.needs_build` is the authority and is asked
        where it is decisive and cheap: as a project opens, once its build has
        had its chance. From then on the answer can only turn back to yes, and
        every way it does is known here -- an edit saved into the overlay,
        which rewrites the project's record (:func:`_project_stamp`); a part a
        test run could not carry;
        a hand-edited overlay file or the disassembly moving on disk, both of
        which arrive through :meth:`_note_skipped` -- so the row follows the
        project without a merge per title change and without waiting for the
        menu it lives in to be opened, which its shortcut cannot.

        Greyed out, then, exactly when a build would say "already up to date",
        and a project that cannot build at all has nothing to arm.
        """
        self.menu_actions.rebuild.setEnabled(self._build_is_stale())

    def _build_is_stale(self) -> bool:
        """Whether the open project's next build would have anything to do.

        The reading :meth:`_sync_rebuild_action` arms Rebuild on, asked
        directly by the one row that acts on it rather than on the level in
        hand: File > Test ROM plays the *built* cartridge, so it owes that
        build before it runs --
        :meth:`~shiny_mushroom.ui.window.testing.Testing.test_rom`.
        False without a project to build, which is a cartridge nothing here
        could rebuild anyway.
        """
        project = self._project
        if project is None or not project.buildable:
            return False
        if self._build_current and not project.build_needed:
            return project_stamp(project) != self._built_stamp
        return True

    def fill_rom_size_menu(self) -> None:
        """Rebuild the ROM Size submenu from the open project's **base**.

        As it opens rather than once at construction, because the sizes on offer
        are the base's own and the two bases do not agree: there is no 512 KB
        SA-1 cartridge and no 8 MB LoROM one, and the row a project needs
        checked may not exist in the other's ladder at all. See
        :attr:`smw_tools.bases.RomBase.sizes`.

        Each row says what the size *buys* rather than only how long it is, and
        that is a base question too -- ``sa1``'s stock cartridge is already a
        megabyte, so 2 MB adds half of what it adds on ``vanilla``.
        """
        menu = self.menu_actions.rom_sizes
        menu.clear()
        project = self._project
        if project is None or not project.buildable:
            return
        base = rom_base(project.base_id)
        group = QActionGroup(menu)
        group.setExclusive(True)
        group.triggered.connect(lambda chosen: self.set_rom_size(chosen.data()))
        # Priced once for every row: pricing the growable banks packs every
        # level the project holds.
        refusals = project.size_refusals()
        for size_id in base.sizes:
            row = menu.addAction(base.size_summary(size_id))
            row.setCheckable(True)
            row.setChecked(size_id == project.rom_size_id)
            row.setData(size_id)
            group.addAction(row)
            # A cartridge below what a feature the project has needs is a
            # build that fails, so it is greyed out with the reason on it
            # rather than offered: shrinking is the one resize that takes
            # room away.
            refused = refusals[size_id]
            if refused:
                row.setEnabled(False)
                row.setToolTip(refused)

    def set_rom_size(self, rom_size_id: str) -> None:
        """Build this project into a cartridge of a different size.

        Nothing in the overlay moves -- see
        :meth:`~shiny_mushroom.project.Project.set_rom_size` -- but the ROM is
        assembled again and reloaded, so the level in hand goes back to what the
        project last saved. That is the same trade opening a project makes, and
        it is asked about the same way.
        """
        project = self._project
        if project is None or project.rom_size_id == rom_size_id:
            return
        # The click has already moved the check mark, so every path out from
        # here rebuilds the rows rather than leaving one lit that is not what
        # the project builds.
        refused = project.features_refuse_size(rom_size_id)
        if refused:
            self._alert("The ROM size could not be changed.", detail=refused)
            self.fill_rom_size_menu()
            return
        if not self._may_discard():
            self.fill_rom_size_menu()
            return
        try:
            resized = project.set_rom_size(rom_size_id)
        except (ProjectError, BaseError, OSError) as error:
            self._alert("The ROM size could not be changed.", detail=str(error))
            self.fill_rom_size_menu()
            return
        if not self.use_project(resized):
            return
        base = rom_base(resized.base_id)
        extra = base.room(resized.rom_size_id)
        room = (
            "its base's stock cartridge"
            if not extra
            else f"{bytes_label(extra)} more than stock, free for patches"
        )
        self.statusBar().showMessage(
            f"{resized.name} now builds a {resized.rom_size.label} cartridge - {room}",
            8000,
        )

    def edit_patches(self) -> None:
        """The project's asm patches: toggle, order, add, import, remove.

        The dialog writes through to the project as changes are made -- the
        manifest and the files are the state -- so what is decided here is
        only what happens after: a change to what the build applies leaves the
        cartridge on the canvas stale, and closing the dialog rebuilds and
        reloads exactly the way changing the ROM size does. Declining that --
        there is unsaved work on the canvas -- leaves the change recorded, and
        the next build picks it up.
        """
        project = self._project
        if project is None:
            return
        dialog = PatchesDialog(project, self)
        dialog.exec()
        self._settle_project_dialog(dialog, dialog.applied_changed, "Patch")

    def _adopt_project(self, project: Project) -> None:
        """Hold ``project`` where a dialog or a save handed back a new one for
        the same folder -- a feature that grew the cartridge, a graphics save
        that took a bank -- since :class:`~shiny_mushroom.project.Project` is
        frozen and the window would otherwise go on building the cartridge
        from before. Rebuild follows through :meth:`sync_project_menu`."""
        if project is self._project:
            return
        self._project = project
        self.sync_project_menu()

    def _settle_project_dialog(
        self, dialog: QDialog, changed: bool, subject: str
    ) -> None:
        """What every project-settings dialog does on closing.

        The dialog wrote through to the project as it went -- the manifest and
        the files are the state -- so what is decided here is only what
        happens after: a change to what the build reads leaves the cartridge
        on the canvas stale, and closing rebuilds and reloads exactly the way
        changing the ROM size does. Declining that -- there is unsaved work on
        the canvas -- leaves the change recorded, says so, and the next build
        picks it up. The dialog itself is let go: it was parented to the
        window, and one kept per open would be one more each time.
        """
        dialog.deleteLater()
        if not changed:
            return
        if not self._may_discard():
            self.statusBar().showMessage(
                f"{subject} changes apply at the next build.", 8000
            )
            return
        self.use_project(self._project)

    def edit_features(self) -> None:
        """What this project's cartridge is assembled with beyond the stock
        game: turn a feature on or off, migration and all.

        The dialog writes through as a box is ticked, so what is decided here
        is only what happens after -- and it is the same thing a patch change
        decides: the cartridge on the canvas no longer matches what the
        project would build, so closing rebuilds and reloads.

        The project handed back may not be the one that went in. A feature
        that needs an expansion bank raises the cartridge size on the way on,
        and :class:`~shiny_mushroom.project.Project` is frozen, so the window
        has to take the one the dialog is holding or carry on building the
        cartridge from before.
        """
        project = self._project
        if project is None:
            return
        dialog = FeaturesDialog(project, self)
        dialog.exec()
        self._adopt_project(dialog.project)
        if dialog.applied_changed and dialog.notes:
            self.statusBar().showMessage(dialog.notes[-1], 8000)
        self._settle_project_dialog(dialog, dialog.applied_changed, "Feature")

    def rebuild_project(self) -> bool:
        """Assemble the project again and open what came out.

        **The one door for a change the editor did not make.** Everything the
        editor writes for itself is previewed in place -- a saved level or
        world map is patched over the emulator's copy of the cartridge in a
        third of a second -- but nothing can preview a change to the *code*.
        A hand-edited routine is only in the cartridge once asar has run, and
        only on the canvas once that cartridge is open: the sprite artwork a
        capture reads comes from running the game's own sprite code, so
        editing that code and expecting the picture to follow means running
        the new one.

        :meth:`use_project` is the whole of it, because reopening the built
        cartridge is what refreshes everything derived from one --
        :meth:`load_file` releases the emulator loader, resolves the addresses
        again, re-reads the palettes, drops the level and world map the old
        cartridge answered for and indexes the new image. So this needs no
        list of what an asm change might touch, which is the point: such a
        list could only ever be wrong.

        Offered only while there is something to build -- see
        :meth:`_sync_rebuild_action`; a cartridge that is current is reopened
        by opening the project again, not by a rebuild that would be skipped.
        """
        project = self._project
        if project is None or not project.buildable:
            return False
        # The rebuilt cartridge replaces the level on the canvas, so the same
        # question every other replacement asks is asked here.
        if not self._may_discard():
            return False
        return self.use_project(project)

    def edit_source_files(self) -> None:
        """The files the project holds of its own, for editing by hand.

        Closing rebuilds and reloads exactly as :meth:`edit_patches` does, and
        for the same reason: a file added to or taken out of the overlay is a
        file the build reads differently, so the cartridge on the canvas is
        stale.
        """
        project = self._project
        if project is None:
            return
        dialog = SourceFilesDialog(project, self)
        dialog.exec()
        # A feature switched on from a tab may have grown the cartridge, and
        # a project is frozen: take the one the dialog is holding, as
        # :meth:`edit_features` does.
        self._adopt_project(dialog.project)
        # A file edited through the dialog's own Open button was edited while
        # the *dialog* held the focus, so the window's activation check never
        # ran for it. Asking here is what keeps such an edit from being
        # quietly absorbed as the new baseline.
        self._check_source_files()
        self._settle_project_dialog(dialog, dialog.overlay_changed, "Source file")

    @property
    def project(self) -> Project | None:
        """The project a save goes into, or ``None`` when none is open."""
        return self._project

    def _note_skipped(self, source: str, parts: list[str]) -> None:
        """Keep what a patch gatherer could not make the image carry.

        Recorded by source, because two of them report and they report in the
        same breath: the level document's background arm and the world map's
        tables both run while a test run's patches are gathered, and a
        gatherer with nothing to skip must clear its own reading rather than
        the other's.

        What comes of it is the test window's notice -- see
        :meth:`_show_play`, and it is the reason this is kept at all rather
        than only said in the status bar -- and, where there is a project to
        persist it in, the title's ``[build needed]``.
        """
        if parts:
            self._skipped[source] = list(parts)
        else:
            self._skipped.pop(source, None)
        if self._project is None:
            return
        before = self._project.build_needed
        self._project.note_build_needed(self._skipped_parts())
        if self._project.build_needed != before:
            self._update_title()
        self._sync_rebuild_action()

    def _note_build_only(self, subject: str) -> None:
        """Record that ``subject`` was saved into work only a build can carry.

        Every other reading comes from a patch gatherer saying what it could
        not make the image hold, which means the mechanism can only ever
        report subjects a gatherer speaks for. These have none -- nothing in
        `cart_patches` touches the strings or the music tables, because what
        they save is assembler text rather than bytes at a known offset -- so
        without this they are the one kind of saved edit a test run is
        silently missing rather than reported.

        Accumulated under the one key, since two can be saved before one
        build; :meth:`use_project` clears it when a build runs.
        """
        held = set(self._skipped.get(BUILD_ONLY, ()))
        self._note_skipped(BUILD_ONLY, sorted(held | {subject}))

    def _skipped_parts(self) -> list[str]:
        """Every part the last gather could not carry, in a settled order."""
        return [
            part for source in sorted(self._skipped) for part in self._skipped[source]
        ]

    def _check_source_files(self) -> None:
        """Say so when a file the project holds of its own has moved on disk.

        Nothing watches the overlay: a hand edit is made in somebody else's
        editor, and the build's fingerprint is what actually decides whether
        asar runs again -- so this changes no outcome and only keeps the window
        honest about one. Reported as a part needing a build, because that is
        precisely what it is: the file is in the *next* cartridge, not the one
        on the canvas.

        **Two readings, by what a run can do with the file.** A source file is
        assembler text a run cannot carry, so it is filed under
        :data:`SOURCE_FILES` and the test window says the run is showing the
        build's copy. A file a run patches in -- a raw graphics file, the
        Layer 2 pointer table, a level or overworld table
        (:func:`~shiny_mushroom.source_files.carried_by_a_run`) -- arms
        Rebuild and the title under :data:`CARRIED_FILES` and the run says
        nothing: it has nothing to confess. The editor's own saves come
        through here too -- a graphics save (:meth:`_graphics_changed`), a
        level save carrying a table byte, a repoint and the undo across it
        (:meth:`_walk_repoint`) -- and the same answer is right for them: a
        run shows the edit, the shipped cartridge will not until a build.

        **Both readings are the whole difference from the build, recomputed.**
        Two files moving before one build are two files owed it, so they
        accumulate -- but a file put *back* to what the build assembled owes
        nothing and must drop out again, which an accumulated set could never
        do. A table fragment reverted to the disassembly's own rows is deleted
        from the overlay rather than rewritten, so the deletion is a
        difference like any other and the build clears them all
        (:meth:`use_project`).

        A walk of the overlay and a stat or two a file -- what
        :func:`~shiny_mushroom.source_files.stamps` costs, classifying each
        file and reading none -- which is why this can run on every activation
        where :func:`~shiny_mushroom.build.needs_build`, eleven megabytes of
        fingerprint, could not. Not the cheaper
        :func:`~shiny_mushroom.source_files.overlay_stamps`, which is the
        wrong question here: it counts the files the editor writes for itself
        too, and those move whenever the editor saves.
        """
        project = self._project
        if project is None:
            return
        found = source_files.stamps(project)
        seen, self._source_stamps = self._source_stamps, found
        # Measured against the build every time rather than accumulated:
        # what is owed is the difference from what asar last read, and a
        # file put back to it owes nothing. A reverted table fragment is
        # deleted from the overlay rather than rewritten
        # (:meth:`~shiny_mushroom.project.Project._emit_asm_regions`), so
        # the two sides are walked together -- a file the build assembled
        # and the overlay no longer holds is a difference as much as one
        # that moved.
        behind = sorted(
            relative
            for relative in {*found, *self._built_source_stamps}
            if found.get(relative) != self._built_source_stamps.get(relative)
        )
        carried, sources = [], []
        for one in behind:
            filed = carried if source_files.carried_by_a_run(project, one) else sources
            filed.append(one)
        for key, parts in ((SOURCE_FILES, sources), (CARRIED_FILES, carried)):
            listed = [str(one) for one in parts]
            if list(self._skipped.get(key, ())) != listed:
                self._note_skipped(key, listed)
        # Said only for what has moved since the last look. The reading above
        # is standing and this is a line that scrolls away, so a file already
        # reported is not reported again on every activation -- and a file put
        # back to the build's copy has nothing to announce.
        moved = [one for one in behind if found.get(one) != seen.get(one)]
        if not moved:
            return
        them = "them" if len(moved) > 1 else "it"
        # What *these* files are, not what is outstanding: a run carrying
        # every one of them is the whole of what makes the shorter sentence
        # true, whatever a source file that moved earlier still owes.
        held = set(carried)
        self.statusBar().showMessage(
            f"{'; '.join(map(str, moved))} changed on disk -- Project > Rebuild "
            f"(Ctrl+B) puts {them} in the cartridge"
            + (
                f"; a test run already carries {them}."
                if all(one in held for one in moved)
                else "."
            ),
            8000,
        )

    def _check_disassembly(self) -> None:
        """Say so when the cartridge was built before the disassembly moved.

        The same reading :meth:`_check_source_files` makes, of the other half
        of what a build reads -- so both arrive as the one notion of stale, the
        title's ``[build needed]`` and a line in the status bar.

        It is worth making on its own because what a symbol file predating the
        source costs is invisible until something asks it for a label the
        rename took away: a strings save refused naming a pool bound, a world
        map priced against the stock run instead of the expansion bank it was
        moved to, a memory map drawing a bank as empty. Each of those is one
        rebuild away, and none of them says so.

        On opening a project, where the build has just had its chance: a walk
        of the whole source tree and a stat on each of its ``.asm``, which is
        nothing beside the merge that ran a moment ago and several times what
        the overlay's own check costs -- too much to repeat on every
        activation the way that one is.
        """
        project = self._project
        if project is None:
            return
        stale = stale_disassembly(project)
        self._note_skipped(DISASSEMBLY, [DISASSEMBLY] if stale else [])
        if not stale:
            return
        self.statusBar().showMessage(
            f"The disassembly has changed since {project.name}'s cartridge was "
            f"built ({counted(len(stale), 'file')}, starting with {stale[0]}) "
            f"-- Project > Rebuild (Ctrl+B) builds it against the source in hand.",
            8000,
        )
