"""The Level Data window: the project's level tree, and the edits its rows make.

One window over everything the project knows about its levels -- which file
holds each, what each is called, what the pointers say and how much room a
stream has -- and the edits made from its rows: remapping a level to another
number, repointing a stream, adding, renaming, deleting and reverting a level
file, and the labels a container carries. Kept and re-read rather than rebuilt,
so the work in it survives a level switch.

The project's graphics files sit here too: the window that edits them is the
Project menu's, but what a saved graphics edit costs is a level reload, which
is the same question every row here asks.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path

from PySide6.QtWidgets import QDialog, QFileDialog, QInputDialog

from shiny_mushroom import (
    custom_tiles,
    level_animations,
    level_graphics,
    level_palettes,
    mwl,
    secondary_entrances,
)
from shiny_mushroom.build import (
    BuildError,
    asm_runs,
    features_wanted,
    save_region_models,
)
from shiny_mushroom.header import HEADER_SIZE
from shiny_mushroom.hexnum import hexnum
from shiny_mushroom.layer2_table import Layer2Entry, Layer2TableError
from shiny_mushroom.level_data import LevelData, level_label_rows, level_number_rows
from shiny_mushroom.level_files import (
    container_names,
    level_choices,
    level_file_rows,
)
from shiny_mushroom.level_pointers import LevelPointersError, StreamTarget
from shiny_mushroom.level_streams import Cartridge, lengthened, safe_container
from shiny_mushroom.level_tables import SECONDARY_HEADER
from shiny_mushroom.memory_map import LevelBudgets, level_budgets
from shiny_mushroom.mwl import Container, MwlError, blank_container
from shiny_mushroom.palettes import PaletteError
from shiny_mushroom.placed_tiles import container_problems
from shiny_mushroom.project import RAW_NAME, Project, ProjectError, forget_readings
from shiny_mushroom.project_files import _capture, _restore
from shiny_mushroom.ui.add_level_file_dialog import (
    BLANK,
    COPY,
    IMPORT_TITLE,
    AddLevelFileDialog,
    ImportLevelDialog,
    usable_name,
)
from shiny_mushroom.ui.level_data_dialog import LevelDataDialog
from shiny_mushroom.ui.remap_level_dialog import RemapLevelDialog
from smw_tools.asm_codec import AsmRegionError
from smw_tools.features import CUSTOM_TILES, MANAGED_LEVEL_MEMORY
from smw_tools.graphics import name_for
from smw_tools.levels import LEVELS_DIR, undecorated
from smw_tools.paths import GAME_DIR

__all__ = ["LevelTree"]


class LevelTree:
    """:class:`~shiny_mushroom.ui.main_window.MainWindow`'s level-tree half."""

    def view_level_data(self) -> None:
        """Open the project's level data -- numbers, labels and files as
        three tabs -- or bring the window forward.

        One dialog, kept, exactly as the overworld tables are: 512 numbers
        and 245 files are a place to work through. It is a view of the
        *project's* tree -- overlay included, so a remapped number reads as
        the remap and an edited level shows its edited sizes -- which is why
        it needs a project and goes down with one.
        """
        if self._project is None:
            return
        if self._level_data is None:
            self._level_data = LevelDataDialog(self)
            self._level_data.level_activated.connect(self._level_file_followed)
            self._level_data.pointers_edited.connect(self.edit_level_pointers)
            self._level_data.layer2_edited.connect(self.edit_level_layer2)
            self._level_data.remap_requested.connect(self.remap_level)
            self._level_data.add_requested.connect(self.add_level_file)
            self._level_data.import_requested.connect(self.import_level_files)
            self._level_data.rename_requested.connect(self.rename_level_file)
            self._level_data.recorded_level_edited.connect(self.record_level_number)
            self._level_data.delete_requested.connect(self.delete_level_files)
            self._level_data.revert_requested.connect(self.revert_level_files)
            self._level_data.restore_requested.connect(self.restore_level_files)
            self._level_data.delete_labels_requested.connect(self.delete_level_labels)
            self._level_data.restore_labels_requested.connect(self.restore_level_labels)
            self._adopt_shortcuts(self._level_data)
        self._level_data.show_data(self._level_data_rows())
        self._level_data.show()
        self._level_data.raise_()
        self._level_data.activateWindow()

    def _name_levels(self) -> None:
        """Tell the level picker which container each of its rows reads.

        Without a project that is the checkout's own tree, which is what a
        cart opened by hand was built from anyway.
        """
        project = self._project
        base = GAME_DIR if project is None else project.base
        target = None if project is None else project.target
        placed = None if project is None else project.level_map()
        self._container_files = container_names(base, target, placed)
        self._level_choices = level_choices(self._container_files)
        self.level_bar.show_files(self._container_files)
        # A destination picker on show is filled from the old names -- a
        # project's remap renames a level while the panel is up.
        self._refresh_properties()
        self._level_exits.refresh()

    def _level_data_rows(self) -> LevelData:
        """The window's three tabs over the project as it stands, and what
        its pickers may point a number at."""
        project = self._project
        if project is None:
            return LevelData(numbers=[], labels=[], files=[])
        layer1, sprites = project.level_pointer_labels()
        try:
            layer2 = project.layer2_table()
        except (Layer2TableError, OSError):
            layer2 = None
        added = project.added_level_files()
        deleted = project.deleted_level_labels()
        return LevelData(
            numbers=level_number_rows(
                layer1,
                sprites,
                project.level_definitions(),
                layer2,
                project.repointed_levels(),
            ),
            labels=level_label_rows(
                project.base, project.target, layer1, sprites, layer2, added, deleted
            ),
            files=level_file_rows(
                project.base,
                project.target,
                project.source,
                project.level_map(),
                added,
                deleted,
                tuple(sorted(project._edited_containers())),
            ),
            layer1_targets=project.layer1_targets(),
            sprite_targets=project.sprite_targets(),
            layer2_choices=() if layer2 is None else project.layer2_choices(),
            budgets=self._level_budgets(project),
        )

    def _level_budgets(self, project: Project) -> LevelBudgets | None:
        """Where ``project`` writes its level data, for the window's foot, or
        ``None`` when a container it prices cannot be read -- the tables are
        worth showing without the bars."""
        try:
            return level_budgets(project)
        except (ProjectError, OSError):
            return None

    def _refresh_level_data(self) -> None:
        """Bring the open window up to date after something moved a container
        or a pointer table. Cheap to skip: a closed window re-reads on open.
        The find bar's counts are on screen whatever is open, so the search
        index looks at the project again here too."""
        if self._level_data is not None and self._level_data.isVisible():
            self._level_data.show_data(self._level_data_rows())
        self._bring_index_up()

    def remap_level(self, level: int = -1, container: str = "") -> None:
        """Point a level number at other containers, through the viewer's
        dialog -- ``level`` is where the flow starts, ``-1`` for the level on
        the canvas, and ``container`` the file the viewer had selected, which
        the pickers open on.

        The remap is a project edit, not a document one, so it does not join
        the level's undo stack the way the header dialog's Layer 2 repoint
        does: it can name any of the 512 numbers, most of which are not the
        level in hand, and taking one back is remapping back -- the dialog
        starts from the current mapping, so the way back is always on it.

        A remap of the level on the canvas replaces the document, exactly as
        loading it fresh would -- the number now *means* another file -- so it
        asks :meth:`_may_replace`'s question first and applies nothing when
        the answer is no. The reload previews through the same seam a saved
        level does: :func:`~shiny_mushroom.cart_patches.all_patches`
        compares the project's streams -- now the remapped container's --
        against the cartridge's own, so the picture is right before any build.
        """
        project = self._project
        if project is None:
            return
        placed = project.level_map()
        names = container_names(project.base, project.target, placed)
        if level < 0:
            level = self._level if self._level is not None else 0
        dialog = RemapLevelDialog(
            names,
            project.layer1_targets(),
            project.sprite_targets(),
            level,
            self._level_data or self,
            container=container or None,
            gap=project.layer2_gap,
            layer2=project.layer2_for_container,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted.value:
            return
        self.edit_level_pointers(
            dialog.chosen_level, dialog.chosen_layer1(), dialog.chosen_sprites()
        )

    def edit_level_pointers(
        self,
        level: int,
        layer1: StreamTarget | None,
        sprites: StreamTarget | None,
    ) -> None:
        """Point ``level``'s entries at ``layer1`` and ``sprites`` -- ``None``
        for a stream left where it is -- and reload the level if it is the
        one on the canvas. What the remap dialog and the Level Data window's
        pointer cells both end in; :meth:`remap_level` says why it is a
        project edit rather than an undo step.

        A Layer 1 move takes the level's Layer 2 with it: the container
        records what its level had there
        (:meth:`~shiny_mushroom.project.Project.layer2_for_container`), and
        without it the number would draw its old background under the new
        level -- or hang on a Layer 2 mode with nothing to walk. A container
        that names none the tree holds leaves the entry alone, and the status
        line says so.
        """
        project = self._project
        if project is None or (layer1 is None and sprites is None):
            return
        if level == self._level and not self._may_replace(level):
            return
        try:
            carried = self._save_pointers(level, layer1, sprites)
        except (LevelPointersError, Layer2TableError, ProjectError, OSError) as error:
            self._alert(
                f"Level {hexnum(level, 3)} could not be remapped.", detail=str(error)
            )
            return
        self._pointers_moved(level, layer1, carried)

    def _save_pointers(
        self,
        level: int,
        layer1: StreamTarget | None,
        sprites: StreamTarget | None,
    ) -> Layer2Entry | None:
        """Write ``level``'s pointers -- :meth:`edit_level_pointers`' write,
        raising what the project raises -- and hand back the Layer 2 entry
        the Layer 1 move carried."""
        project = self._project
        assert project is not None
        carried = (
            None if layer1 is None else project.layer2_for_container(layer1.container)
        )
        if (
            carried is None
            and layer1 is not None
            and not project.layer2_table().entry(level).background
        ):
            # A background neither the tree holds nor the build inserts -- a
            # file's paged background without the custom tiles -- over a
            # number whose Layer 2 is objects: the cartridge would decode
            # those objects as the background's tilemap, so the nearest
            # stock background stands in.
            carried = project.nearest_background(layer1.container)
        project.save_level_pointers(level, layer1, sprites, layer2=carried)
        return carried

    def _pointers_moved(
        self, level: int, layer1: StreamTarget | None, carried: Layer2Entry | None
    ) -> None:
        """What a pointer edit ends with: the views brought up to date, the
        status line saying what ``level`` reads, and the canvas reloaded
        where it holds that level."""
        project = self._project
        if project is None:
            return
        self._name_levels()
        self._refresh_level_data()
        self._refresh_memory_map()
        where = project.level_file(level)
        read = (
            "nothing"
            if where is None
            else where.layer1.stem
            if where.one_file
            else f"{where.layer1.stem} (Layer 1) and {where.sprites.stem} (sprites)"
        )
        if carried is not None:
            read += f", with {carried.describe()} as its Layer 2"
        elif layer1 is not None:
            read += "; its Layer 2 stays where it was"
        self.statusBar().showMessage(
            f"Level {hexnum(level, 3)} now reads {read}.", 5000
        )
        if level == self._level:
            # The number in hand means another file now; the document has to
            # be rebuilt from a load made under the new tables.
            self._reload_the_canvas_level()

    def edit_level_layer2(self, level: int, entry: Layer2Entry) -> None:
        """Point ``level``'s Layer 2 entry at ``entry``, from the Level Data
        window's cell.

        The level on the canvas goes through :meth:`_repoint_layer2`, so the
        repoint is one undo step and the reload carries the work in hand.
        Any other number is a project edit like a remap: the table is
        written, and the number loads under it when it is next opened --
        :func:`~shiny_mushroom.cart_patches.layer2_pointer_patch` previews
        the entry over the cartridge's own on every load.
        """
        project = self._project
        if project is None:
            return
        if level == self._level:
            self._repoint_layer2(entry)
            return
        try:
            project.save_layer2_pointer(level, entry)
        except (Layer2TableError, ProjectError, OSError) as error:
            self._alert(
                f"Level {hexnum(level, 3)}'s Layer 2 could not be repointed.",
                detail=str(error),
            )
            return
        self._refresh_level_data()
        self._refresh_memory_map()
        self.statusBar().showMessage(
            f"Level {hexnum(level, 3)}'s Layer 2 now reads {entry.describe()}", 5000
        )

    def rename_level_file(self, name: str) -> None:
        """Call an added container something else, through the Level Data
        window: the level numbers reading it follow the new name."""
        project = self._project
        if project is None:
            return
        new_name, accepted = QInputDialog.getText(
            self._level_data or self,
            "Rename a Level File",
            f"New name for {name}.mwl:",
            text=name,
        )
        new_name = new_name.strip()
        if not accepted or not new_name or new_name == name:
            return
        try:
            written = project.rename_level_file(name, new_name)
        except (LevelPointersError, ProjectError, OSError) as error:
            self._alert(f"{name}.mwl could not be renamed.", detail=str(error))
            return
        self._name_levels()
        self._refresh_level_data()
        self.statusBar().showMessage(f"{name}.mwl is now {written.stem}.mwl.", 5000)

    def record_level_number(self, name: str, level: int) -> None:
        """Stamp a container with the level number it records, through the
        Level Data window's cell. A record the game never reads, so nothing
        on the canvas changes; the file is edited, so its row says so."""
        project = self._project
        if project is None:
            return
        try:
            project.record_level_in_file(name, level)
        except (ProjectError, OSError) as error:
            self._alert(f"{name}.mwl could not be restamped.", detail=str(error))
            return
        self._refresh_level_data()
        self.statusBar().showMessage(
            f"{name}.mwl now records level {hexnum(level, 3)}.", 5000
        )

    def add_level_file(self) -> None:
        """Bring a new container into the project, through the viewer's dialog.

        The bytes come from wherever the dialog chose -- a blank level, a copy
        of a container as the build would read it (the overlay's version, so
        copying an edited level copies the edit), or an ``.mwl`` from disk,
        which is how a level made in Lunar Magic comes in. The project
        validates and files it, and
        :meth:`~shiny_mushroom.project.Project.sync_level_fragments` writes the
        overlay fragment that puts it in the next build.
        """
        project = self._project
        if project is None:
            return
        shipped = {path.stem for path in (project.base / LEVELS_DIR).glob("*.mwl")}
        offered = tuple(
            sorted(shipped | set(project.added_level_files()), key=str.lower)
        )
        dialog = AddLevelFileDialog(offered, self._level_data or self)
        if dialog.exec() != QDialog.DialogCode.Accepted.value:
            return
        kind, detail = dialog.chosen_source
        try:
            if kind == BLANK:
                data = blank_container()
            elif kind == COPY:
                data = project.source(
                    project.base / LEVELS_DIR / f"{detail}.mwl"
                ).read_bytes()
            else:
                found, _ = QFileDialog.getOpenFileName(
                    self, "Add a Level File", "", "Lunar Magic levels (*.mwl)"
                )
                if not found:
                    return
                data = Path(found).read_bytes()
            # The music and time records come out of every container that
            # carries them, whichever source it came from: this cartridge
            # dispatches 26 and 28 as the water object. Nothing here has a
            # level number to write the settings to -- Add a File does not
            # point one -- so what they said is reported rather than kept,
            # and importing the file instead is what lands it.
            # Lunar Magic's animations come in converted, the row's AN2 word
            # out, as Import brings them (shiny_mushroom.level_animations);
            # with no level number there is no settings byte to keep.
            converted = level_animations.convert_container(Container.read(data))
            stripped = converted.container.without_music_and_time()
            dropped = stripped.write() != converted.container.write()
            # The streams are packed into the managed level banks, so the
            # first add offers to turn the feature on -- the same migration
            # the Features dialog runs, rebuild and all -- and a file holding
            # Lunar Magic's direct-tile objects offers the custom tiles with
            # it, in one question. The rebuild's reopen puts the viewer away
            # with the outgoing cartridge, so it comes back below with the
            # add in it.
            viewing = self._level_data is not None and self._level_data.isVisible()
            if not self._want_features(_needed_for(stripped)):
                return
            project = self._project
            # What the next build's cartridge cannot run goes as Import
            # takes it out (shiny_mushroom.level_streams), and is said.
            kept, left_out = safe_container(
                stripped, Cartridge.of(features_wanted(project))
            )
            written = project.add_level_file(dialog.chosen_name, kept.write())
        except (MwlError, ProjectError, OSError) as error:
            self._alert("The level file could not be added.", detail=str(error))
            return
        if viewing and not self._level_data.isVisible():
            self.view_level_data()
        else:
            self._refresh_level_data()
        said = f"{written.stem}.mwl added. Remap a level number at it to open it."
        if dropped:
            said += (
                " Its music and time limit objects were left out; import the "
                "file instead to keep what they said."
            )
        if left_out:
            said += f" {_left_out_said(left_out).capitalize()}."
        self.statusBar().showMessage(said, 8000)

    def import_level_files(self) -> None:
        """Bring ``.mwl`` files in from outside, whole: each is added, the
        level number it records is pointed at it, and the palette beside it
        becomes that level's own.

        What a Lunar Magic export is: ``105.mwl`` recording level ``$105``,
        and ``105.pal`` beside it where the palette was exported too. A
        container that carries a palette of its own -- the bit Lunar Magic
        sets when the level uses it -- dresses the level in that where no
        ``.pal`` sits beside the file. The dialog per file lets the name and
        the number be changed and the pointing declined.
        """
        project = self._project
        if project is None:
            return
        chosen, _filter = QFileDialog.getOpenFileNames(
            self, IMPORT_TITLE, "", "Lunar Magic levels (*.mwl)"
        )
        for path in map(Path, chosen):
            if not self._import_level_file(path):
                return

    def _import_level_file(self, path: Path) -> bool:
        """One file of :meth:`import_level_files`; ``False`` to stop the
        batch, on a cancel or a refusal."""
        project = self._project
        if project is None:
            return False
        try:
            data = path.read_bytes()
            container = Container.read(data)
        except (OSError, MwlError) as error:
            self._alert(f"{path.name} could not be read.", detail=str(error))
            return False
        # Lunar Magic's animations come in converted, every frame naming the
        # file it reads, and the row's AN2 word -- which feeds only those
        # frames in Lunar Magic and the game's own animated tiles here --
        # taken out (shiny_mushroom.level_animations).
        animations = level_animations.convert_container(container)
        container = animations.container
        shipped = {held.stem for held in (project.base / LEVELS_DIR).glob("*.mwl")}
        offered = tuple(
            sorted(shipped | set(project.added_level_files()), key=str.lower)
        )
        recorded = container.recorded_level
        if recorded is not None and not 0 <= recorded < 0x200:
            recorded = None
        beside = path.with_suffix(".pal")
        blob: bytes | None = None
        try:
            if beside.is_file():
                blob = level_palettes.read_pal(beside.read_bytes())
                palette = f"{beside.name} beside it becomes the level's own palette."
            elif container.custom_palette and container.carried_palette is not None:
                blob = level_palettes.from_container(container.carried_palette)
                palette = "The palette the file carries becomes the level's own."
            else:
                palette = (
                    "No palette comes with it: the level wears the shared colours."
                )
        except PaletteError as error:
            self._alert(f"{beside.name} could not be read.", detail=str(error))
            return False
        dialog = ImportLevelDialog(
            offered,
            usable_name(path.stem, offered),
            recorded,
            palette,
            self._level_data or self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted.value:
            return False
        name, level = dialog.chosen_name, dialog.chosen_level
        # Everything the import needs is asked for before anything lands:
        # the managed level banks the file is packed into, and -- since a
        # stock cartridge reads Lunar Magic's direct-tile objects as
        # three-byte tileset objects and every record after one from the
        # wrong byte -- the custom tiles where the file holds them; then the
        # unsaved work of the level the import replaces on the canvas.
        wanted = _needed_for(container) + list(
            level_animations.needed_features(animations)
        )
        if not self._want_features(wanted):
            return False
        project = self._project
        if project is None:
            return False
        if level is not None and level == self._level and not self._may_replace(level):
            return False
        # The music and time records leave the stream here: this cartridge
        # dispatches 26 and 28 as the water object, so one left in would draw
        # a rectangle of whatever tiles follow it. What they said becomes the
        # level's table rows below. Then what the cartridge cannot run goes
        # too, named in the status line (shiny_mushroom.level_streams).
        cart = Cartridge.of(features_wanted(project))
        sized = container.dimensions_byte if cart.level_dimensions else None
        kept, left_out = safe_container(
            container.without_music_and_time(), cart, (sized[0] if sized else 0,)
        )
        return self._land_level_file(
            name,
            kept.write(),
            level,
            blob,
            path.name,
            container.lunar_magic_settings,
            container.layer3_settings,
            container.music_and_time,
            container.dimensions_byte,
            container.level_arrivals,
            container.entrance_rows,
            container.secondary_header,
            left_out,
            animations,
        )

    def _land_level_file(
        self,
        name: str,
        data: bytes,
        level: int | None,
        blob: bytes | None,
        source: str,
        settings: bytes | None = None,
        layer3: bytes | None = None,
        music_and_time: bytes | None = None,
        dimensions: bytes | None = None,
        arrivals: bytes | None = None,
        entrances: Mapping[int, bytes] | None = None,
        header: bytes | None = None,
        left_out: Sequence[str] = (),
        animations: level_animations.ConvertedLevel | None = None,
    ) -> bool:
        """Add the container, point ``level`` at it, dress the level in
        ``blob`` and give it ``settings`` -- the level's own bytes out of the
        four a Lunar Magic container carries beyond the secondary header,
        where the project's cartridge keeps them -- and its entrances, the
        main and midway rows in ``arrivals`` and the secondary entrances the
        file records in ``entrances``, where the cartridge places the player
        by the arrival table, and its secondary header ``header``: the whole
        of what importing one file does, past the asking. ``left_out`` names
        the records the container came in with that the cartridge cannot
        run, which are already out of ``data``. The settings land only
        where the built cartridge already keeps the tables, since a
        container always carries some and a level that has not picked a
        scroll setting of its own is not a reason to grow the cartridge.

        **Every question is asked before this runs** (:meth:`_import_level_file`),
        and the writes are one decision: every file the project holds is
        captured first, and a write that fails -- the file, a table, the
        pointers -- puts every one back and says why, so the number never
        loads its old level under the imported file's header bits."""
        viewing = self._level_data is not None and self._level_data.isVisible()
        if not self._want_feature(MANAGED_LEVEL_MEMORY.id):
            return False
        project = self._project
        held = _held_files(project)
        try:
            written = project.add_level_file(name, data)
            said = f"{written.stem}.mwl added"
            # A level whose Layer 2 is objects the build cannot insert --
            # an empty region -- would be refused at the remap, after its
            # tables had been written over the number's own level: so it
            # lands unpointed, and nothing else moves. A file's own stream
            # of objects or background is inserted with it, and points.
            gap = (
                None
                if level is None
                else project.layer2_gap(
                    level,
                    container=written.stem,
                    entry=project.layer2_for_container(written.stem),
                )
            )
            if gap is not None:
                self._alert(
                    f"{source} was added, but level {hexnum(level, 3)} is not "
                    "pointed at it.",
                    detail=f"{gap.reason} Its file holds no Layer 2 the "
                    "build can insert.",
                )
                level = None
            carried = None
            layer1 = None
            if level is not None:
                layer1 = next(
                    (
                        t
                        for t in project.layer1_targets()
                        if t.container == written.stem
                    ),
                    None,
                )
                sprites = next(
                    (
                        t
                        for t in project.sprite_targets()
                        if t.container == written.stem
                    ),
                    None,
                )
                # The settings land before the pointers move: the reload
                # after them reads the tables as they stand.
                headed = header is not None and self._settle_secondary_header(
                    level, header, strict=True
                )
                settled = settings is not None and self._settle_lunar_magic(
                    level, settings, strict=True
                )
                entered = self._settle_arrivals(
                    level, arrivals, entrances or {}, strict=True
                )
                placed = layer3 is not None and self._settle_layer3(
                    level, layer3, strict=True
                )
                timed = music_and_time is not None and self._settle_music_and_time(
                    level, music_and_time, strict=True
                )
                sized = dimensions is not None and self._settle_level_dimensions(
                    level, dimensions, strict=True
                )
                animated = animations is not None and _settle_animations(
                    project, level, animations
                )
                if layer1 is not None or sprites is not None:
                    carried = self._save_pointers(level, layer1, sprites)
        except (
            AsmRegionError,
            BuildError,
            LevelPointersError,
            Layer2TableError,
            ProjectError,
            secondary_entrances.EntrancesError,
            OSError,
        ) as error:
            detail = str(error)
            try:
                _restore_held(project, held)
            except OSError as undone:
                detail += f" The project could not be put back whole: {undone}"
            self._alert(f"{source} could not be imported.", detail=detail)
            self._refresh_level_data()
            return False
        if level is not None:
            self._pointers_moved(level, layer1, carried)
            said += f", read by level {hexnum(level, 3)}"
            if blob is not None and self._dress_level(
                level, blob, label="Import Level Palette"
            ):
                said += ", wearing its palette"
            if settled:
                said += ", with its Lunar Magic settings"
            if entered:
                said += f", {entered}"
            if placed:
                said += ", placing Layer 3 its own way"
            if timed:
                said += ", naming its own music and time limit"
            if sized:
                said += ", at its own height"
            if headed:
                said += ", laid out as its header says"
            if animated:
                said += ", with its animations"
        else:
            said += ". Remap a level number at it to open it"
        if left_out:
            said += f", {_left_out_said(left_out)}"
        if viewing and not (self._level_data and self._level_data.isVisible()):
            self.view_level_data()
        else:
            self._refresh_level_data()
        said += _animations_said(project, animations)
        if animations is not None and animations.animated:
            # The frames' bytes take banks of the animations' own run, and
            # the cartridge grows to hold them as every growable run's does.
            try:
                grown = project.grown_for()
            except ProjectError as error:
                said += f". {error}"
            else:
                if grown is not project:
                    self._adopt_project(grown)
                    project = grown
                    said += f". The cartridge is now {grown.rom_size.label}"
        missing = _missing_graphics(project, data, level)
        if missing:
            said += (
                f". Its graphics name {missing}, which the project has not got: "
                f"Project > Import from ROM brings a hack's in"
            )
        # A background the build inserts as the file's own draws whatever
        # pages it names; only one that is not inserted keeps the number's.
        undrawn = (
            "" if carried is not None and carried.paged else _undrawn_background(data)
        )
        if undrawn:
            said += f". {undrawn}"
        tiles = _placed_tile_problems(
            project, data, own_background=carried is not None and carried.paged
        )
        if tiles:
            said += f". {tiles[0].upper()}{tiles[1:]}"
        self.statusBar().showMessage(
            said + ".", 15000 if missing or undrawn or tiles else 8000
        )
        return True

    def _settle_secondary_header(
        self, level: int, header: bytes, strict: bool = False
    ) -> bool:
        """Write a container's four secondary-header bytes into the project's
        tables for ``level`` and say whether anything landed. Every cartridge
        keeps the tables; the layout bits among them are what tell the load
        which axis a vertical level's arrival screen is on, and a level
        imported over another keeps that level's otherwise."""
        project = self._project
        if project is None:
            return False
        try:
            if project.secondary_header(level) == header:
                return False
            project.save_table_row(level, SECONDARY_HEADER, header, asm_runs(project))
        except (AsmRegionError, BuildError, ProjectError, OSError) as error:
            if strict:
                raise
            self._alert(
                f"Level {hexnum(level, 3)}'s secondary header was not written.",
                detail=str(error),
            )
            return False
        return True

    def _settle_lunar_magic(
        self, level: int, settings: bytes, strict: bool = False
    ) -> bool:
        """Write a container's four Lunar Magic bytes into the project's
        tables for ``level``, where the cartridge keeps them, and say whether
        anything landed. Not offered the feature: see :meth:`_land_level_file`."""
        project = self._project
        if project is None or not project.has_lunar_magic_settings:
            return False
        try:
            if project.lunar_magic_settings(level) == settings:
                return False
            project.save_lunar_magic_settings(level, settings, asm_runs(project))
        except (AsmRegionError, BuildError, ProjectError, OSError) as error:
            if strict:
                raise
            self._alert(
                f"Level {hexnum(level, 3)}'s Lunar Magic settings were not written.",
                detail=str(error),
            )
            return False
        return True

    def _settle_arrivals(
        self,
        level: int,
        rows: bytes | None,
        entrances: Mapping[int, bytes],
        strict: bool = False,
    ) -> str:
        """Write a container's entrances into the project's arrival table
        for ``level``, where the cartridge places the player by it, and say
        what landed -- empty for nothing. Not offered the feature, on
        :meth:`_settle_lunar_magic`'s terms.

        ``rows`` are the level's main and midway rows. ``entrances`` are the
        secondary entrances the file records, which arrive in ``level``: each
        is written at its own number where that number is free or already
        lands here, and left out -- and counted -- where another level's
        entrance holds it, since a number is the cartridge's and an import
        does not get to take one."""
        project = self._project
        if project is None or not project.has_arrivals:
            return ""
        landed: list[str] = []
        try:
            if rows is not None and project.level_arrivals(level) != rows:
                project.save_level_arrivals(level, rows, asm_runs(project))
                landed.append("entered its own way")
            document = secondary_entrances.Entrances.from_project(project)
            taken = 0
            written = 0
            beyond = sum(
                1 for number in entrances if number >= secondary_entrances.COUNT
            )
            for number, row in sorted(entrances.items()):
                if number >= secondary_entrances.COUNT:
                    # A Lunar Magic cartridge with its entrance tables
                    # expanded numbers them past what this one holds.
                    continue
                held = secondary_entrances.SecondaryEntrance(document, number)
                if held.in_use and held.destination != level:
                    taken += 1
                    continue
                # The destination is this level, whole: its low byte, and its
                # ninth bit where the row keeps one.
                row = bytes(
                    (level & 0xFF, row[1], row[2], (row[3] & 0xF7) | (level >> 8) << 3)
                ) + bytes(row[4:])
                edited = document.with_entry(number, row)
                written += edited is not document
                document = edited
            if written:
                save_region_models(project, document.models())
                landed.append(
                    f"with {written} secondary entrance{'s' if written != 1 else ''}"
                )
            if taken:
                numbers = "numbers are" if taken != 1 else "number is"
                landed.append(f"leaving out {taken} whose {numbers} in use")
            if beyond:
                landed.append(f"leaving out {beyond} numbered past $1FF")
        except (
            AsmRegionError,
            BuildError,
            ProjectError,
            secondary_entrances.EntrancesError,
            OSError,
        ) as error:
            if strict:
                raise
            self._alert(
                f"Level {hexnum(level, 3)}'s entrances were not written.",
                detail=str(error),
            )
        return ", ".join(landed)

    def _settle_level_dimensions(
        self, level: int, dimensions: bytes, strict: bool = False
    ) -> bool:
        """Write a container's dimensions byte into the project's table for
        ``level``, where the cartridge keeps it, and say whether anything
        landed -- :meth:`_settle_lunar_magic`'s rule, for the same reason."""
        project = self._project
        if project is None or not project.has_level_dimensions:
            return False
        try:
            if project.level_dimensions(level) == dimensions:
                return False
            project.save_level_dimensions(level, dimensions, asm_runs(project))
        except (AsmRegionError, BuildError, ProjectError, OSError) as error:
            if strict:
                raise
            self._alert(
                f"Level {hexnum(level, 3)}'s dimensions were not written.",
                detail=str(error),
            )
            return False
        return True

    def _settle_layer3(self, level: int, settings: bytes, strict: bool = False) -> bool:
        """Write a container's four Layer 3 bytes into the project's tables
        for ``level``, where the cartridge keeps them, and say whether
        anything landed -- :meth:`_settle_lunar_magic`'s rule, for the same
        reason."""
        project = self._project
        if project is None or not project.has_layer3_settings:
            return False
        try:
            if project.layer3_settings(level) == settings:
                return False
            project.save_layer3_settings(level, settings, asm_runs(project))
        except (AsmRegionError, BuildError, ProjectError, OSError) as error:
            if strict:
                raise
            self._alert(
                f"Level {hexnum(level, 3)}'s Layer 3 settings were not written.",
                detail=str(error),
            )
            return False
        return True

    def _settle_music_and_time(
        self, level: int, settings: bytes, strict: bool = False
    ) -> bool:
        """Write the three bytes a container's ``26`` and ``28`` records
        named into the project's tables for ``level``, and say whether
        anything landed -- :meth:`_settle_lunar_magic`'s rule, for the same
        reason. The records themselves are already out of the stream the
        file was added from (:meth:`add_level_file`'s caller)."""
        project = self._project
        if project is None or not project.has_extended_header:
            return False
        try:
            if project.extended_header(level) == settings:
                return False
            project.save_extended_header(level, settings, asm_runs(project))
        except (AsmRegionError, BuildError, ProjectError, OSError) as error:
            if strict:
                raise
            self._alert(
                f"Level {hexnum(level, 3)}'s music and time limit were not written.",
                detail=str(error),
            )
            return False
        return True

    def delete_level_files(self, names: list) -> None:
        """Take the named containers' level data out of the build, through
        the viewer.

        Asked about first, and the question differs by what a delete is:
        a file the project added has no other copy and goes for good, while
        one the game ships stays on disk, loads as the empty level and can be
        restored -- which is what makes deleting the game's own levels the
        way to make room. The project is what refuses an added file some
        level number still reads. A deletion that empties the level on the
        canvas reloads it, through the unsaved-work question first.
        """
        project = self._project
        if project is None or not names:
            return
        added = set(project.added_level_files())
        gone = [name for name in names if name in added]
        kept = [name for name in names if name not in added]
        listed = ", ".join(f"{name}.mwl" for name in names)
        detail = []
        if kept:
            detail.append(
                f"{len(kept)} of the game's own: every level reading one loads "
                f"as an empty level, and Restore puts it back."
            )
        if gone:
            detail.append(
                f"{len(gone)} added by this project: the file's level data is "
                f"lost, and any container it was copied from is untouched."
            )
        if not self._confirm(f"Delete {listed}?", " ".join(detail)):
            return
        if self._reads_any(names) and not self._may_replace(self._level):
            return
        failed = []
        for name in names:
            try:
                project.delete_level_file(name)
            except (ProjectError, OSError) as error:
                failed.append(f"{name}.mwl: {error}")
        self._level_files_changed(names, failed, "deleted")

    def revert_level_files(self, names: list) -> None:
        """Put the named containers back to the game's own bytes, through the
        viewer -- the file-wise form of Revert Level."""
        project = self._project
        if project is None or not names:
            return
        listed = ", ".join(f"{name}.mwl" for name in names)
        if not self._confirm(
            f"Revert {listed}?",
            "Every edit saved to these files is lost, and so is any undo "
            "history of a level on the canvas that reads them.",
        ):
            return
        if self._reads_any(names) and not self._may_replace(self._level):
            return
        failed = []
        for name in names:
            try:
                project.revert_level_file(name)
            except (ProjectError, OSError) as error:
                failed.append(f"{name}.mwl: {error}")
        self._level_files_changed(names, failed, "reverted")

    def restore_level_files(self, names: list) -> None:
        """Put the named deleted containers back into the build."""
        project = self._project
        if project is None or not names:
            return
        if self._reads_any(names) and not self._may_replace(self._level):
            return
        failed = []
        for name in names:
            try:
                project.restore_level_file(name)
            except (ProjectError, OSError) as error:
                failed.append(f"{name}.mwl: {error}")
        self._level_files_changed(names, failed, "restored")

    def delete_level_labels(self, labels: list) -> None:
        """Take the named labels' streams out of the build, through the
        Level Data window's label tab: a stream at a time, where the file
        tab's Delete is every stream of a file. Asked about first; a
        deletion that empties a stream of the level on the canvas reloads
        it, through the unsaved-work question."""
        project = self._project
        if project is None or not labels:
            return
        listed = ", ".join(labels)
        if not self._confirm(
            f"Delete {listed}?",
            "Each stream is inserted as the empty level: every level number "
            "naming the label loads it empty, and Restore puts it back.",
        ):
            return
        if self._reads_labels(labels) and not self._may_replace(self._level):
            return
        try:
            moved = project.delete_level_labels(labels)
        except (ProjectError, OSError) as error:
            self._alert("The labels could not be deleted.", detail=str(error))
            return
        self._level_labels_changed(labels, len(moved), "deleted")

    def restore_level_labels(self, labels: list) -> None:
        """Put the named deleted labels' streams back into the build."""
        project = self._project
        if project is None or not labels:
            return
        if self._reads_labels(labels) and not self._may_replace(self._level):
            return
        try:
            moved = project.restore_level_labels(labels)
        except (ProjectError, OSError) as error:
            self._alert("The labels could not be restored.", detail=str(error))
            return
        self._level_labels_changed(labels, len(moved), "restored")

    def _level_labels_changed(self, labels: list, done: int, did: str) -> None:
        self._name_levels()
        self._refresh_level_data()
        self._refresh_memory_map()
        if done:
            self.statusBar().showMessage(
                f"{done} level label{'s' if done != 1 else ''} {did}.", 5000
            )
        if self._reads_labels(labels):
            self._reload_the_canvas_level()

    def _reads_labels(self, labels: list) -> bool:
        """Whether the level on the canvas names one of ``labels`` in any of
        its three entries."""
        project = self._project
        if project is None or self._level is None:
            return False
        wanted = {undecorated(label) for label in labels}
        try:
            held = set(project.level_labels(self._level))
            held.add(undecorated(project.layer2_table().entry(self._level).label))
        except (LevelPointersError, Layer2TableError, OSError):
            return False
        return bool(held & wanted)

    def _reads_any(self, names: list) -> bool:
        """Whether the level on the canvas reads one of ``names``."""
        project = self._project
        if project is None or self._level is None:
            return False
        where = project.level_file(self._level)
        if where is None:
            return False
        held = {path.stem for path in where.paths}
        layer2 = project.layer2_file(self._level)
        if layer2 is not None:
            held.add(layer2.stem)
        return bool(held & set(names))

    def _level_files_changed(self, names: list, failed: list, did: str) -> None:
        """What every file-wise gesture ends with: the viewer and the memory
        map brought up to date, the canvas level reloaded where it read one
        of the files, and what could not be done said by file."""
        if failed:
            self._alert(f"Not every file could be {did}.", detail="\n".join(failed))
        self._name_levels()
        self._refresh_level_data()
        self._refresh_memory_map()
        done = len(names) - len(failed)
        if done:
            self.statusBar().showMessage(
                f"{done} level file{'s' if done != 1 else ''} {did}.", 5000
            )
        if self._reads_any(names):
            self._reload_the_canvas_level()

    def _close_level_data(self) -> None:
        """Put the viewer away with the project it was reading."""
        if self._level_data is not None:
            self._level_data.close()


def _settle_animations(
    project: Project, level: int, animations: level_animations.ConvertedLevel
) -> bool:
    """Write the settings byte a converted file carried as ``level``'s own
    in the project file, and say whether the level has animations at all;
    the cartridge grows with the banks they compile to."""
    if animations.setting is not None:
        held = level_animations.project_animations(project)
        if held.settings[level] != animations.setting & 0xF0:
            level_animations.save_project_animations(
                project, held.with_setting(level, animations.setting)
            )
    return animations.animated


def _animations_said(
    project: Project, animations: level_animations.ConvertedLevel | None
) -> str:
    """What the status line says of a file's animations: the graphics
    files its frames read that the project has not got, what did not
    convert, a trigger only a hack's code sets."""
    if animations is None or not animations.animated:
        return ""
    said = ""
    missing = level_animations.missing_files(project, animations.files)
    if missing:
        named = ", ".join(f"GFX{one:03X}" for one in missing)
        said += (
            f". Its animations read {named}, which the project has not got: "
            "Project > Import from ROM brings a hack's in, and they animate "
            "once it does"
        )
    if animations.notes:
        more = len(animations.notes) - 1
        said += f". Its animations: {animations.notes[0]}" + (
            f", and {more} more" if more else ""
        )
    if animations.needs_hack_code:
        said += ". Some of its animations wait on triggers only a hack's own code sets"
    return said


def _needed_for(container: Container) -> list[str]:
    """The features a level file needs of the cartridge before it can be
    brought in: the managed level banks it is packed into, and the custom
    tiles where it holds Lunar Magic's direct-tile objects or a background
    drawn from a page past the stock table's two, which the custom tiles'
    load draws as a paged background."""
    needed = [MANAGED_LEVEL_MEMORY.id]
    paged = container.layer2_is_background and container.layer2_stock_page is None
    if lengthened(container) or paged:
        needed.insert(0, CUSTOM_TILES.id)
    return needed


def _left_out_said(left_out: Sequence[str]) -> str:
    """What a file came in without, for a status line."""
    more = len(left_out) - 1
    return (
        f"leaving out what the cartridge cannot run: {left_out[0]}"
        f"{f', and {more} more' if more else ''}"
    )


def _held_files(project: Project) -> dict[Path, bytes | None]:
    """Every file an import can write, as it is now: the project's record
    files and its overlay, past the raw graphics an import of a level never
    touches -- what :func:`_restore_held` puts back."""
    paths = [path for path in project.root.iterdir() if path.is_file()]
    if project.overlay.is_dir():
        raw = project.overlay / RAW_NAME
        paths += [
            path
            for path in project.overlay.rglob("*")
            if path.is_file() and raw not in path.parents
        ]
    return _capture(paths)


def _restore_held(project: Project, held: dict[Path, bytes | None]) -> None:
    """Put the project back as :func:`_held_files` found it: every file it
    held, and none it did not."""
    known = set(held)
    if project.overlay.is_dir():
        raw = project.overlay / RAW_NAME
        for path in project.overlay.rglob("*"):
            if path.is_file() and path not in known and raw not in path.parents:
                path.unlink(missing_ok=True)
    for path in project.root.iterdir():
        if path.is_file() and path not in known:
            path.unlink(missing_ok=True)
    _restore(held)
    forget_readings()


def _undrawn_background(data: bytes) -> str:
    """What to say of a container whose Layer 2 background draws from a
    background page past the stock table's two and is not inserted as the
    file's own paged background -- ``""`` for one that does not, or is no
    background. The tilemap stays in the level's file
    (:meth:`~shiny_mushroom.mwl.Container.layer2_tiles`); without the custom
    tiles the cartridge draws backgrounds from pages ``$80``-``$81`` alone,
    so the level keeps the background its number had."""
    try:
        pages = Container.read(data).layer2_pages()
    except MwlError:
        return ""
    past = [page for page in pages if page not in mwl.STOCK_BACKGROUND_PAGES]
    if not past:
        return ""
    spelled = ", ".join(hexnum(page) for page in past)
    return (
        f"Its background draws from background pages {spelled}, and without "
        f"the custom tiles the cartridge draws a background from pages "
        f"$80-$81 only: the level keeps its number's background, and the "
        f"tilemap stays in its file"
    )


def _placed_tile_problems(
    project: Project, data: bytes, *, own_background: bool = False
) -> str:
    """What a container's direct-tile records place that the next build
    draws otherwise -- tiles of pages the project does not hold, tiles that
    need the compact layout in a level that is not compact, the conditional
    flag, and the pages its own background draws from where the level is
    pointed at it (``own_background``,
    :func:`shiny_mushroom.placed_tiles.container_problems`) -- spelled
    for the status line, ``""`` for nothing, or on a cartridge without the
    custom tiles, where the records are left out and said so already."""
    wanted = features_wanted(project)
    if CUSTOM_TILES.id not in wanted:
        return ""
    try:
        held = Container.read(data)
        container = project.custom_tiles()
        header = held.payload(mwl.LAYER1)[:HEADER_SIZE]
        row = held.graphics_row if held.has_graphics_row else b""
        compact = len(header) == HEADER_SIZE and level_graphics.is_compact(
            header, row, level_graphics.format_lookup(project)
        )
        said = container_problems(
            held,
            container,
            custom_tiles.held_pages(container),
            compact,
            Cartridge.of(wanted),
            own_background=own_background,
        )
    except (MwlError, ProjectError, OSError, ValueError):
        return ""
    return "; ".join(said)


def _missing_graphics(project: Project, data: bytes, level: int | None) -> str:
    """The graphics files a container's row names that ``project`` has no
    file under, spelled for a status line -- ``GFX1A3, GFX1A4`` -- or ``""``
    for none (:func:`shiny_mushroom.level_graphics.unloadable`)."""
    try:
        row = Container.read(data).graphics_row
    except MwlError:
        return ""
    found = sorted(
        {
            one.file
            for one in level_graphics.unloadable(project, {level or 0: row})
            if one.missing
        }
    )
    if not found:
        return ""
    named = ", ".join(name_for(file) for file in found[:6])
    return named + (f" and {len(found) - 6} more" if len(found) > 6 else "")
