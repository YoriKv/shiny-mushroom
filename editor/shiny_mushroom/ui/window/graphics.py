"""The level's graphics files: the dialog, the tiles page's area pick, and
keeping the capture's VRAM true to the project's files.

Two windows edit the files a level draws with. Project > Graphics Files
(:mod:`shiny_mushroom.ui.graphics_dialog`) is the project's whole set, a sheet
per file, kept and closed with the project; Level > Graphics
(:mod:`shiny_mushroom.ui.level_graphics_dialog`) is the open level's own row
of eight slots -- an edit to the document like the header, under a feature --
and a tiles page over any area of the level, swept on the canvas. Both are
here, with the row's reader for a level arriving.

**A repainted or repointed file reaches the canvas without the game being
asked again.** The canvas draws every tile out of the VRAM the capture was
taken with, so a slot pointed at another file, or a file repainted since, is
that file's bytes written where the old one's are
(:meth:`Graphics._regraphicsed`) -- the colours' trick applied to the tiles,
and a couple of milliseconds against the 195 ms a level load costs. What that
needs kept beside the capture, and when it is worth paying for, is
:meth:`Graphics._capture_slot_files`; the one slot no swap can carry, the
animated tiles, asks for a load on the move
(:meth:`Graphics._weigh_the_animated_tiles`).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QWidget

from shiny_mushroom import graphics, level_graphics
from shiny_mushroom.cart_image import (
    COMPACT_SLOT_VRAM,
    SLOT_VRAM,
    gfx_list_rows,
    level_graphics_row,
    vram_with_compact,
    vram_with_graphics,
    vram_with_layer3,
)
from shiny_mushroom.header import field_value
from shiny_mushroom.hexnum import hexbytes, hexnum
from shiny_mushroom.history import walked
from shiny_mushroom.level import Blocks, pipe_tables
from shiny_mushroom.level_geometry import BLOCK, geometry, layer2_index, layer2_shape
from shiny_mushroom.level_tiles import Area, FileTiles
from shiny_mushroom.project import Project, ProjectError, scanning_once
from shiny_mushroom.project_files import writes
from shiny_mushroom.ui import graphics_dialog
from shiny_mushroom.ui.gestures import snapped_box
from shiny_mushroom.ui.graphics_dialog import GraphicsDialog, over_budget
from shiny_mushroom.ui.level_graphics_dialog import AreaPick, LevelGraphicsDialog
from shiny_mushroom.ui.level_tiles_pane import PICK_PROMPT, TilesHost
from shiny_mushroom.ui.window.modes import EditorMode
from smw_tools import graphics as codec
from smw_tools import packed
from smw_tools.features import LEVEL_GRAPHICS, MANAGED_GRAPHICS_MEMORY
from smw_tools.graphics import GraphicsError
from smw_tools.level_graphics import (
    COMPACT_SLOTS,
    STOCK_LAYER3,
    UPLOADED_SLOTS,
    tilemap_layout,
)
from smw_tools.level_graphics import decode as decode_graphics
from smw_tools.level_graphics import effective as effective_graphics

#: ``!RAM_SMW_Misc_LevelLayer3Settings``' value for a tileset image.
LAYER3_TILESET_IMAGE = 3

#: What a Layer 3 file's raw bytes are remembered under beside the eight
#: slots' VRAM forms, which are keyed by the tileset that masks them.
LAYER3_KEY = "layer3"

__all__ = ["NO_GRAPHICS_ROW", "TILESETS_OWN", "Graphics"]

#: Said when Level Graphics is asked for and there is nothing it could offer:
#: no project to save a row into, or an image whose tileset lists cannot be
#: read. The row is the project's, so a window with only a cartridge open has
#: nowhere to put one -- which is worth saying rather than greying a row whose
#: absence would look like the feature not existing.
NO_GRAPHICS_ROW = (
    "A level's own graphics need a project: the row reaches the cartridge "
    "through its build."
)

#: How the status line names a row that keeps every slot the tileset's, which
#: is a level with no row at all.
TILESETS_OWN = "the tileset's"

#: What a Level Graphics accept is called on the level's undo stack.
GRAPHICS_LABEL = "Set Level Graphics"


def files_label(edits: Mapping[int, object]) -> str:
    """What a save of graphics files is called on their undo stack: the one
    file by name, which is what the files dialog and the note call it, and
    the files as a group when there are several."""
    if len(edits) == 1:
        (number,) = edits
        return f"Edit GFX{number:02X}"
    return "Edit Graphics Files"


class Graphics:
    """:class:`~shiny_mushroom.ui.main_window.MainWindow`'s graphics half."""

    def _level_graphics_bytes(self, level: int) -> bytes:
        """``level``'s own graphics row, for the document.

        The project's saved row first -- the level's container's -- and the
        project's *answer* whenever there is one: its empty is a level with
        no row, and the image's own row is then one a build carried before
        the row was set back. The image is asked only without a project, or
        where the container cannot be read; empty when neither can say.
        """
        if self._project is not None:
            try:
                return self._project.level_graphics_record(level)
            except (ProjectError, OSError):
                pass
        if self._rom is not None and self._addressable:
            try:
                return level_graphics_row(self._rom, level, where=self._addresses)
            except ValueError:
                return b""
        return b""

    def edit_graphics_files(self) -> None:
        """Open the project's graphics files -- a sheet per file, PNG in and
        out, the tile-editor handover -- or bring the window forward.

        Kept, like the Level Data window, and closed with the project. It
        draws under the level on screen's colours, which
        :meth:`_show_palette` keeps handing it as levels come and go.
        """
        if self._project is None:
            return
        if self._graphics_files is None:
            self._graphics_files = GraphicsDialog(self._project, self)
            self._graphics_files.overlay_changed.connect(self._graphics_changed)
            self._graphics_files.feature_needed.connect(self._graphics_feature_needed)
            self._graphics_files.project_replaced.connect(
                self._graphics_project_replaced
            )
            self._graphics_files.map16_imported.connect(self._map16_imported)
            self._graphics_files.map16_busy = self._map16_busy
        # A feature switch whose rebuild was declined leaves the window
        # holding a project the dialog has not seen: the same folder, and
        # the one whose settings the next save is priced by.
        self._graphics_files.adopt(self._project)
        self._graphics_files.show_colours(
            self._canvas_cgram(), self._held_palette_blob()
        )
        self._graphics_files.show()
        self._graphics_files.raise_()
        self._graphics_files.activateWindow()
        # Now that somebody is working in here, keep what a swap needs: a save
        # then reaches the canvas without asking the game for the level again.
        self._capture_slot_files()

    def import_rom_graphics(self, path: Path | None = None) -> bool:
        """Project > Import from ROM: the Graphics Files window,
        opened or brought forward, and its own import run over it -- one
        dialog and one write path whichever way in, and the window left up
        showing the files that landed."""
        self.edit_graphics_files()
        dialog = self._graphics_files
        if dialog is None:
            return False
        return dialog.import_rom(path)

    def _close_graphics_files(self) -> None:
        """Put the window away with the project it was reading."""
        if self._graphics_files is not None:
            self._graphics_files.close()
            self._graphics_files.deleteLater()
            self._graphics_files = None
        # And stop paying for what only that window's saves used.
        self._capture_slot_files()

    def _graphics_feature_needed(self, gesture: str, number: int) -> None:
        """An add, a clone, a delete, an import or a stock file made 4bpp in
        the Graphics window needs the managed
        graphics banks: offer the feature the way the first level-file add
        does (:meth:`add_level_file`) -- asked first, then the Features
        dialog's own switch, rebuild and reopen -- and finish the gesture.

        The reopen puts the Graphics window away with the outgoing cartridge,
        so the gesture is finished on the one :meth:`edit_graphics_files`
        brings back, over the project the switch handed out. A no, or a
        refused switch, ends here: the dialog asked nothing yet.
        """
        if not self._want_feature(MANAGED_GRAPHICS_MEMORY.id):
            return
        self.edit_graphics_files()
        dialog = self._graphics_files
        if dialog is None:
            return
        if gesture == graphics_dialog.ADD:
            dialog.add_file()
        elif gesture == graphics_dialog.CLONE:
            dialog.clone_file(number)
        elif gesture == graphics_dialog.DELETE:
            dialog.delete_file(number)
        elif gesture == graphics_dialog.IMPORT_ROM:
            dialog.import_rom()
        elif gesture == graphics_dialog.CONVERT:
            dialog.convert_file(number)

    def _graphics_project_replaced(self, project: Project, note: str) -> None:
        """A graphics save took a bank, and the project that builds the grown
        cartridge is a new one: hold it, as :meth:`edit_features` holds the
        one a switch hands back, and say what the save did. Rebuild follows
        through :meth:`sync_project_menu`, and the reload the dialog asks
        for next arms it again over the new project."""
        self._adopt_project(project)
        if note:
            self.statusBar().showMessage(note, 8000)

    def _graphics_changed(self) -> None:
        """A graphics file moved in the overlay: the level on the canvas is
        loaded again so the relocation preview shows it -- the reload a
        reverted level file gets (:meth:`_level_files_changed`), through the
        same unsaved-work question -- and the build-needed reading follows.

        The world map goes the same way, since it loads graphics too. A held
        capture is marked stale, so the next entry to the mode captures the
        map again rather than showing it; a map on screen is captured again
        now, and shown under the new capture with its edits kept
        (:meth:`_show_overworld`). A capture already in flight is left to
        land -- the stale mark has it asked for again on arrival.
        """
        self._check_source_files()
        self._sync_rebuild_action()
        # The managed graphics runs are drawn from the packing, which an
        # added or grown file moved.
        self._refresh_memory_map()
        if self._world.ready or self._awaiting_world:
            self._world_stale = True
        # The canvas first, where the swap can carry it: a repainted file the
        # level loads is written over the capture's VRAM and the picture is
        # right at once. Only then is the reload weighed, since what the swap
        # settled is what the reload no longer has to.
        moved = (
            self._graphics_swap_covers()
            if self._captured_slot_vram is not None
            else None
        )
        if moved is not None:
            self._sync_graphics()
            self._absorb_graphics(moved)
        else:
            self._reload_the_canvas_level(ask=True)
        if self._mode is EditorMode.WORLD and not self._awaiting_world:
            self._recapture_stale_world()

    def edit_level_graphics(self) -> None:
        """Edit the loaded level's own graphics row, and the tiles of any
        area of it -- the two pages of the Level Graphics dialog.

        **The row is an edit like any other**, the way the header is: it is
        part of the document, so an accept is one undo step, the same save,
        and the picture a round trip later -- which the row needs, since
        which file a slot loads is decided by the loader and not by anything
        the canvas could recolour in place.

        Two things make it a dialog of its own rather than the header's
        second page. It is not the game's level record: a stock cartridge has
        nowhere to keep it, and it reaches one only through the
        ``level-graphics`` feature -- which is why an accept whose row first
        names a file offers that feature the way the palette tick does. And
        it is read *against* the header rather than being part of it: each
        slot's first entry is the file the header's tileset loads there,
        which is what makes a row of "the tileset's" a row that follows the
        header rather than a copy of it.

        A no to the feature keeps the row as it was, rather than one the save
        would write and no build would read. A yes rebuilds and reopens the
        cartridge, which drops the document, so the accept waits for the
        reload and commits onto what it brings -- see
        :attr:`_pending_graphics_edit`.

        **The tiles page's Layer 1 area is picked on the canvas.** Its button
        closes the dialog as an :class:`AreaPick` carrying the row as it
        stood, this window sweeps a rectangle of blocks
        (:meth:`_area_pick_ended`), and the dialog is opened again on that
        page with the area and the row -- see :meth:`_open_level_graphics`.
        Layer 2 is shown whole, and needs no pick (:meth:`_layer2_area`).
        """
        self._open_level_graphics(None, None)

    def _open_level_graphics(self, carried: bytes | None, area: Area | None) -> None:
        """Open the dialog -- over ``carried`` rather than the document's row
        where a pick brought one back, and on the tiles page over ``area``
        where one was swept -- and commit whatever it hands back."""
        if self._doc is None or self._snapshot is None:
            return
        level = self._snapshot.level
        # Five lists of the project's files and their lengths: one reading of
        # the raw folder for all of them, not one each.
        with scanning_once():
            choices = self._graphics_choices()
            animated = level_graphics.animated_choices(self._project)
            layer3 = level_graphics.slot_choices(
                self._project, level_graphics.LAYER3_FILES
            )
            tilemaps = level_graphics.slot_choices(
                self._project, level_graphics.TILEMAP_FILES
            )
            backgrounds = level_graphics.slot_choices(
                self._project, level_graphics.BACKGROUND_FILES
            )
            tilemap_sizes = (
                None if self._project is None else self._project.added_graphics_sizes()
            )
        if not choices:
            self._status_message(NO_GRAPHICS_ROW, 8000)
            return
        host = self._level_tiles_host()
        # While the tiles page is up, keep what a swap needs, exactly as the
        # Graphics window's being open does: a save from that page then
        # reaches the canvas without asking the game for the level again.
        self._level_graphics_open = host is not None
        if host is not None:
            self._capture_slot_files()
        result: bytes | AreaPick | None = None
        try:
            result = LevelGraphicsDialog.edit(
                self,
                self._doc.header,
                self._doc.graphics if carried is None else carried,
                choices=choices,
                animated=animated,
                layer3=layer3,
                tilemaps=tilemaps,
                tilemap_sizes=tilemap_sizes,
                backgrounds=backgrounds,
                tileset_rows=self._tileset_rows_for,
                vram=self.graphics_vram,
                preview=self.preview_graphics,
                tiles=host,
                area=area,
            )
        finally:
            self._level_graphics_open = False
            if host is not None:
                self._capture_slot_files()
            # The picture goes back to the document's row whichever way the
            # dialog closed: an accept commits below and lands on the same
            # picture, and a cancel is the level exactly as it was. A pick
            # keeps showing the row it carries, since the dialog is coming
            # back over it.
            if not isinstance(result, AreaPick):
                self.preview_graphics(None)
        if isinstance(result, AreaPick):
            self._begin_area_pick(result.graphics)
            return
        graphics = result
        if graphics is None or graphics == self._doc.graphics:
            return
        if not level_graphics.is_inherit(graphics) and not self._want_feature(
            LEVEL_GRAPHICS.id
        ):
            self._status_message(
                f"Level {hexnum(level, 3)}'s graphics were left as they were: "
                f"the {LEVEL_GRAPHICS.name} feature is off.",
                8000,
            )
            return
        if self._doc is None:
            # A yes rebuilt and reopened the cartridge, and the document went
            # with it: the accept waits for the reload and commits onto the
            # document it brings.
            self._pending_graphics_edit = (level, graphics)
            return
        if self._commit(self._doc.with_graphics(graphics), label=GRAPHICS_LABEL):
            self.statusBar().showMessage(
                f"Level {hexnum(level, 3)}'s graphics are now "
                f"{hexbytes(graphics) if graphics else TILESETS_OWN}",
                5000,
            )

    # -- the tiles page: picking an area, and the files behind it ------------

    def _level_tiles_host(self) -> TilesHost | None:
        """The window's side of the Level Graphics dialog's tiles page, or
        ``None`` -- no page -- without a project to save files into or a
        capture to read the level's blocks from."""
        if self._project is None or self._snapshot is None:
            return None
        return TilesHost(
            words=self._area_words,
            backdrop=self._area_backdrop,
            file=self._area_file,
            save=self._save_area_files,
            name=f"level {hexnum(self._snapshot.level, 3)}",
            colour_offsets=self._area_colour_offsets,
            save_colours=self._save_area_colours,
            clone=self._clone_graphics_file,
            purpose=self._added_purpose,
            layer2=self._layer2_area,
        )

    def _added_purpose(self, number: int) -> str:
        """How the Level Graphics dialog lists added file ``number`` -- the
        words :func:`~shiny_mushroom.level_graphics.slot_choices` gives it --
        or nothing for a number the project has no added file under."""
        if self._project is None:
            return ""
        try:
            with scanning_once():
                shape = self._project.added_graphics_shapes().get(number)
                if shape is None:
                    return ""
                return level_graphics.added_purpose(
                    number,
                    self._project.added_graphics_slots().get(number, ""),
                    shape,
                    self._project.added_graphics_sizes().get(number),
                )
        except (ProjectError, OSError):
            return ""

    def _clone_graphics_file(self, number: int, parent: QWidget) -> int | None:
        """The Level Graphics dialog's Clone: file ``number`` copied into a
        number asked for over ``parent`` (:func:`graphics_dialog.clone_file`),
        the project it handed back adopted where the copy grew it, and the
        new number handed back -- ``None`` when the ask was declined. A
        :class:`GraphicsError` is the refusal, the feature's absence one:
        the Features dialog is where it is switched, and a rebuild under a
        modal is not a thing to start from a button on it."""
        project = self._project
        if project is None:
            raise GraphicsError("no project is open to clone the file into")
        if not project.graphics_managed:
            raise GraphicsError(
                f"cloning a file needs the {MANAGED_GRAPHICS_MEMORY.name} feature, "
                f"which Project > Features switches on"
            )
        saved = graphics_dialog.clone_file(project, number, parent)
        if saved is None:
            return None
        if saved.grew:
            self._graphics_project_replaced(saved.project, saved.note)
        self._graphics_changed()
        return saved.number

    def _area_colour_offsets(self) -> list[int | None]:
        """Where each colour on the canvas comes from, for the pixel
        editor's palette: the same answer the palette panel's swatches
        carry, ``None`` for a colour the file does not back."""
        swatches, _backdrop = self._scene_swatches()
        return [swatch.offset for swatch in swatches]

    def _save_area_colours(self, edits: Mapping[int, int]) -> str:
        """The pixel editor's recoloured entries, committed as the panel
        commits a pick -- one step each on the palettes' own stack, and
        the canvas recoloured with them. Nothing is written to disk here:
        Save Palettes is still that, as it is for a pick."""
        for offset, value in sorted(edits.items()):
            self._commit_color(offset, value)
        return "Save Palettes writes them."

    def _layer2_area(self) -> Area | None:
        """The whole of the level's Layer 2 as an area for the tiles page --
        a background's 32x27 pattern (32x32 paged), or a Layer 2 level's own shape
        (:func:`~shiny_mushroom.level_geometry.layer2_shape`) -- or ``None`` with no
        capture."""
        snapshot = self._snapshot
        if snapshot is None or (snapshot.layer2_background and not snapshot.layer2_low):
            return None
        return Area.of_layer2(layer2_shape(snapshot))

    def _area_words(self, area: Area) -> tuple[int, ...] | None:
        """The four tilemap words of every block of ``area``, block after
        block across each row, as the level draws them -- the pipe table a
        column chose included (:meth:`~shiny_mushroom.level.Blocks.words`)
        on Layer 1, and Layer 2's own tilemap and definitions on Layer 2;
        ``None`` with no capture, or for an area the layer no longer has."""
        snapshot = self._snapshot
        if snapshot is None:
            return None
        words: list[int] = []
        if area.layer == 2:
            shape = layer2_shape(snapshot)
            if area.clipped(shape) != area:
                return None
            blocks = Blocks(snapshot, layer2=True)
            for row in range(area.row, area.row + area.rows):
                for column in range(area.column, area.column + area.columns):
                    index = layer2_index(snapshot, shape, column, row)
                    words.extend(blocks.words(snapshot.layer2_tile(index)))
            return tuple(words)
        shape = geometry(snapshot)
        if area.clipped(shape) != area:
            return None
        blocks = Blocks(snapshot, pipes=pipe_tables(snapshot))
        for row in range(area.row, area.row + area.rows):
            for column in range(area.column, area.column + area.columns):
                number = snapshot.tile(shape.index(column, row))
                words.extend(blocks.words(number, column))
        return tuple(words)

    def _area_backdrop(self) -> int:
        return 0 if self._snapshot is None else self._snapshot.back_area_color

    def _area_file(self, number: int) -> FileTiles | None:
        """File ``number`` as an edit to the level's tiles needs it: the
        project's copy, overlay first, and which of its tiles the uploader
        masks under the level's FG/BG tileset -- or ``None`` where it cannot
        be read."""
        if self._project is None:
            return None
        try:
            fmt = graphics.file_format(self._project, number)
            tiles = graphics.tiles(self._project, number)
        except (GraphicsError, packed.PackedError, ProjectError, OSError):
            return None
        tileset = (
            0 if self._doc is None else field_value(self._doc.header, "fg_bg_tileset")
        )
        return FileTiles(number, fmt, tuple(tiles), codec.masked_tiles(number, tileset))

    def _save_area_files(self, edits: Mapping[int, Sequence[bytes]]) -> str:
        """Save every file an area edit touched, as one step on the graphics
        undo stack: the files as they stood ride the step, so Ctrl+Z writes
        them back (:meth:`_walk_graphics`). A :class:`GraphicsError` is the
        refusal, worded for the page's message box, and costs no step."""
        before = {n: self._file_tiles_now(n) for n in edits}
        before = {n: tiles for n, tiles in before.items() if tiles is not None}
        note = self._write_area_files(edits)
        held = self._graphics_history.level
        self._graphics_history.commit(
            {**held, **{n: tuple(tiles) for n, tiles in edits.items()}},
            before,
            label=files_label(edits),
        )
        self._entered_graphics()
        return note

    def _file_tiles_now(self, number: int) -> tuple[bytes, ...] | None:
        """File ``number``'s tiles as the project holds them, or ``None``
        where it cannot be read -- a step then has nothing to put back."""
        if self._project is None:
            return None
        try:
            return tuple(graphics.tiles(self._project, number))
        except (GraphicsError, packed.PackedError, ProjectError, OSError):
            return None

    def _editing_graphics(self) -> bool:
        """Whether the graphics files are what Ctrl+Z means: the surface
        last worked in, as :meth:`_editing_palettes` is for the colours."""
        return self._graphics_active

    def _entered_graphics(self) -> None:
        """A graphics file was written: the files are the document being
        worked in, until a gesture on the canvas or a colour pick."""
        self._graphics_active = True
        self._palette_active = False
        self.sync_edit_actions()

    def _walk_graphics(self, back: bool) -> None:
        """One step along the graphics stack: write the files as they stood
        on the other side of the step, and record what they hold now for
        the walk back."""
        ahead = self._graphics_history.ahead(back)
        if not isinstance(ahead, dict):
            return
        history = self._graphics_history
        label = history.undo_label if back else history.redo_label
        other = {n: self._file_tiles_now(n) for n in ahead}
        other = {n: tiles for n, tiles in other.items() if tiles is not None}
        if not (
            self._graphics_history.undo(other)
            if back
            else self._graphics_history.redo(other)
        ):
            return
        try:
            self._write_area_files({n: list(tiles) for n, tiles in ahead.items()})
        except GraphicsError as error:
            self._status_message(f"The files could not be written back: {error}", 8000)
            return
        self.sync_edit_actions()
        self.statusBar().showMessage(walked(back, label), 2000)

    def _write_area_files(self, edits: Mapping[int, Sequence[bytes]]) -> str:
        """Write every file an area edit touched, whole, the way the Graphics
        window saves one: priced first, so a refusal comes with the numbers
        and nothing is written; then each through the project, a save that
        took a bank adopted; then the canvas, where the swap carries the
        repainted files (:meth:`_graphics_changed`)."""
        project = self._project
        if project is None:
            raise GraphicsError("no project is open to save the files into")
        encoded: list[tuple[int, bytes]] = []
        for number, tiles in sorted(edits.items()):
            name = codec.name_for(number)
            try:
                fmt = graphics.file_format(project, number)
                price = graphics.price(project, number, tiles)
            except (packed.PackedError, ProjectError, OSError) as error:
                raise GraphicsError(f"{name} could not be priced: {error}") from error
            if not price.fits:
                raise GraphicsError(over_budget(name, price, project.graphics_managed))
            encoded.append((number, codec.encode_tiles(fmt, tiles)))
        notes: list[str] = []
        for number, raw in encoded:
            name = codec.name_for(number)
            try:
                saved = project.save_graphics(number, raw)
            except packed.RegionFull as error:
                raise GraphicsError(
                    f"{name} was not saved: its run would need {error.used:,} bytes "
                    f"and has {error.budget:,}"
                ) from error
            except (packed.PackedError, ProjectError, OSError) as error:
                raise GraphicsError(f"{name} was not saved: {error}") from error
            if saved.grew:
                self._graphics_project_replaced(saved.project, saved.note)
                project = saved.project
            if saved.note:
                notes.append(saved.note)
        self._graphics_changed()
        return " ".join(notes)

    def _begin_area_pick(self, carried: bytes) -> None:
        """Start sweeping an area of the level for the tiles page: the
        canvas takes the next left drag (or click) as the rectangle of
        blocks, Escape puts the pick down, and either way the dialog comes
        back over ``carried``."""
        self._area_pick = bytes(carried)
        self._area_box = None
        # The canvas keeps showing the row the dialog held, since the
        # dialog is coming back over it.
        self.preview_graphics(self._area_pick)
        self.canvas.setCursor(Qt.CursorShape.CrossCursor)
        self._status_message(PICK_PROMPT)

    def _area_pick_ended(self, start: QPoint, end: QPoint) -> None:
        """The sweep finished between two level pixels: the whole blocks
        between them, held within the level, are the area."""
        box = snapped_box(start, end, BLOCK)
        area = Area.of_pixels(box.left(), box.top(), box.right(), box.bottom())
        if self._snapshot is not None:
            area = area.clipped(geometry(self._snapshot))
        self._end_area_pick(area)

    def _cancel_area_pick(self) -> None:
        """Put the pick down: the dialog comes back over the row it carried,
        with no area."""
        self._end_area_pick(None)

    def _end_area_pick(self, area: Area | None) -> None:
        carried = self._area_pick
        self._drop_area_pick()
        if carried is not None:
            self._open_level_graphics(carried, area)

    def _drop_area_pick(self) -> None:
        """Forget a pick without bringing the dialog back -- what a level
        going away does, and the tail of every pick."""
        if self._area_pick is None and self._area_box is None:
            return
        self._area_pick = None
        self._area_box = None
        self.canvas.unsetCursor()
        self.statusBar().clearMessage()
        self._draw_marks()

    def _apply_pending_graphics_edit(self, graphics: bytes) -> None:
        """Commit a graphics-dialog accept that waited for a reopen -- see
        :attr:`_pending_graphics_edit` -- onto the document just read, and ask
        for the picture the new row draws."""
        if self._doc is None or self._history is None:
            return
        changed = self._doc.with_graphics(graphics)
        if changed is self._doc or not self._history.commit(
            changed, label=GRAPHICS_LABEL
        ):
            return
        self._doc = changed
        self._refresh_picture()

    def _graphics_choices(self) -> list[tuple[int, str, str]]:
        """What the graphics dialog offers each slot, or nothing -- no dialog
        -- without a project to save a row into, or over an image whose
        tileset lists cannot be read."""
        if self._project is None or self._rom is None or not self._addressable:
            return []
        try:
            if gfx_list_rows(self._rom, where=self._addresses) is None:
                return []
            return level_graphics.choices(self._project)
        except (ProjectError, ValueError, OSError):
            return []

    def _tileset_rows_for(self, header: bytes) -> tuple[bytes, bytes] | None:
        """The four files each of ``header``'s two tilesets loads, off the
        cartridge, for the Graphics page's first entries; ``None`` where the
        image cannot say."""
        if self._rom is None or not self._addressable:
            return None
        try:
            return level_graphics.tileset_rows(
                self._rom,
                self._addresses,
                field_value(header, "sprite_tileset"),
                field_value(header, "fg_bg_tileset"),
            )
        except ValueError:
            return None

    def _effective_graphics(self, header: bytes, row: bytes) -> tuple[int, ...] | None:
        """The eight files a level with this header and this row loads, or
        ``None`` where the cartridge cannot say which files its tilesets name.

        The stubs' own arithmetic
        (:func:`smw_tools.level_graphics.effective`), over the two tileset
        rows read off the image for ``header``.
        """
        rows = self._tileset_rows_for(header)
        if rows is None:
            return None
        sprite_row, fgbg_row = rows
        try:
            record = decode_graphics(row) if row else None
            return effective_graphics(record, sprite_row=sprite_row, fgbg_row=fgbg_row)
        except (level_graphics.LevelGraphicsError, ValueError):
            return None

    def _graphics_file_vram(self, number: int, tileset: int) -> bytes | None:
        """File ``number`` in the form the uploader would put it in VRAM, or
        ``None`` where it cannot be read or has no slot of that shape.

        The project's own copy, overlay first -- so a repainted file previews
        as repainted, and a row is only ever previewed where there is a project
        to have one.

        **Remembered against the file's own stamp**, not the project's write
        count: a save moves one file, and keying on the project would throw
        away the seven that did not move and cost the whole 160 ms again on
        every save. The stamp comes from the reading
        :meth:`_graphics_swap_covers` has just taken, so the file that moved
        misses and the rest hit; a stock file the overlay does not hold has no
        stamp and never changes.
        """
        if self._project is None:
            return None
        try:
            stamp = self._graphics_stamps.get(graphics.raw_path(self._project, number))
        except (ProjectError, GraphicsError):
            stamp = None
        key = (str(self._project.root), stamp, number, tileset)
        held = self._graphics_vram.get(key)
        if held is None:
            try:
                held = codec.vram_bytes(number, self._project.graphics(number), tileset)
            except (ProjectError, GraphicsError, OSError):
                held = b""
            if len(self._graphics_vram) > 128:  # a redraw asks for a handful
                self._graphics_vram.clear()
            self._graphics_vram[key] = held
        return held or None

    def _regraphicsed(self, snapshot, row=None):  # noqa: ANN001, ANN202 - a snapshot
        """``snapshot`` as ``row`` has it -- the document's graphics row, or
        what a dialog is previewing over it, where ``row`` is ``None``.

        The colours' trick applied to the tiles. The canvas draws every tile
        out of the VRAM the capture was taken with, so a slot pointed at
        another file needs that file's bytes written where the old one's are
        -- not a level load, which is the 195 ms the picture would otherwise
        wait for a dropdown. What the capture was booted with is
        :attr:`_captured_graphics`; what the document now wants is the same
        arithmetic over the row it holds.

        Handed back unchanged when no slot moved, so a caller can tell a
        regraphic from a redraw with nothing to do -- :meth:`_recoloured`'s
        identity, for the same reason.

        A ``row`` is passed only by :meth:`graphics_vram`, which is asking
        what a row *would* look like rather than showing the one in force.
        """
        if self._captured_vram is None or self._captured_graphics is None:
            return snapshot
        if self._doc is None:
            return snapshot
        if row is None:
            row = (
                self._doc.graphics
                if self._previewed_graphics is None
                else self._previewed_graphics
            )
        wanted = self._effective_graphics(self._doc.header, row)
        tileset = field_value(self._doc.header, "fg_bg_tileset")
        swaps = []
        for slot, (was, now) in enumerate(
            zip(self._captured_graphics, wanted or self._captured_graphics, strict=True)
        ):
            # What the slot held when the capture was taken. Kept outright
            # while the Graphics window is open, which is what lets a file
            # *repainted* since be swapped as well as a slot pointed
            # elsewhere; worked out from the file otherwise, which is right
            # exactly while its pixels have not moved.
            if self._captured_slot_vram is not None:
                held = self._captured_slot_vram[slot]
            elif was == now:
                continue
            else:
                held = self._graphics_file_vram(was, tileset)
            fresh = self._graphics_file_vram(now, tileset)
            if held is None or fresh is None or held == fresh:
                continue
            swaps.append((slot, held, fresh))
        # **Always built from the capture**, never from the snapshot in hand:
        # a row put back -- an undo, or a dialog cancelled -- wants the files
        # the level loaded with, and the snapshot on screen is wearing the ones
        # it is being asked to drop.
        vram = (
            self._captured_vram
            if not swaps
            else vram_with_graphics(self._captured_vram, swaps)
        )
        tiles, tilemap = self._layer3_swaps(row)
        if tiles or tilemap is not None:
            vram = vram_with_layer3(vram, tiles, tilemap)
        # BG2 and BG3, which the stock layout keeps Layer 1's tilemap in. The
        # renderer draws from tile graphics and never from a VRAM tilemap, so
        # a row that makes the level compact is drawn by writing the two into
        # the capture whichever way it was laid out -- and one that stops it
        # being compact has the two cleared, since what the cartridge would
        # put there is a tilemap only a load streams.
        compact = self._compact_under(row)
        if compact or self._captured_compact:
            vram = vram_with_compact(
                vram, self._compact_tiles(row, vram) if compact else None
            )
        # A Layer 3 tilemap the row names is drawn whatever the header's
        # Layer 3 setting says: the cartridge uploads it and shows it for a
        # level whose setting is none, as Lunar Magic's does -- so the picture
        # takes it as the tileset image it stands in for.
        setting = self._captured_layer3_setting
        if not setting and level_graphics.slot_file(row, "LT3") is not None:
            setting = LAYER3_TILESET_IMAGE
        if (
            vram == snapshot.vram
            and compact == snapshot.compact
            and setting == snapshot.layer3_setting
        ):
            return snapshot
        return replace(snapshot, vram=vram, compact=compact, layer3_setting=setting)

    def _format_of(self) -> level_graphics.FormatOf:
        """The files table's format for each file number, as the project
        builds it (:func:`~shiny_mushroom.level_graphics.format_lookup`) --
        read once per project write, since the redraw path asks it of every
        row that names BG2 or BG3."""
        key = (None if self._project is None else str(self._project.root), writes())
        if self._formats_read != key:
            try:
                self._formats = level_graphics.format_lookup(self._project)
            except (ProjectError, OSError):
                self._formats = level_graphics.format_lookup(None)
            self._formats_read = key
        return self._formats

    def _compact_under(self, row: bytes) -> bool:
        """Whether the level with ``row`` is laid out compactly: the
        cartridge's decision made again over the document's header
        (:func:`~shiny_mushroom.level_graphics.is_compact`), the capture's
        own with no document -- and no question at all, and no reading of
        the files, for a row naming neither BG2 nor BG3."""
        if self._doc is None:
            return self._captured_compact
        if all(level_graphics.slot_file(row, slot) is None for slot in COMPACT_SLOTS):
            return False
        return level_graphics.is_compact(self._doc.header, row, self._format_of())

    def _compact_tiles(self, row: bytes, vram: bytes) -> tuple[bytes, bytes]:
        """What BG2 and BG3 hold for ``row`` in a compact level, in their VRAM
        form: a file the slot names, or the slot before it copied in -- FG3's
        run of ``vram`` as the swaps above left it, or BG2's
        (:func:`~shiny_mushroom.level_graphics.compact_sources`). A named file
        that cannot be read keeps what a compact capture holds there, and is
        blank in one that was not."""
        assert self._doc is not None
        tileset = field_value(self._doc.header, "fg_bg_tileset")
        fg3 = SLOT_VRAM[UPLOADED_SLOTS.index("FG3")]
        out: list[bytes] = []
        sources = level_graphics.compact_sources(row, self._format_of())
        for slot, source, at in zip(
            COMPACT_SLOTS, sources, COMPACT_SLOT_VRAM, strict=True
        ):
            if source == "FG3":
                held = vram[fg3 : fg3 + codec.SLOT_BYTES]
            elif source != slot:
                held = out[0]
            else:
                file = level_graphics.slot_file(row, slot)
                held = (
                    None if file is None else self._graphics_file_vram(file, tileset)
                ) or (
                    vram[at : at + codec.SLOT_BYTES] if self._captured_compact else b""
                )
            out.append(held)
        return out[0], out[1]

    def _layer3_swaps(
        self, row: bytes
    ) -> tuple[list[tuple[int, bytes, bytes]], tuple[bytes, int, bool] | None]:
        """What ``row`` moves in Layer 3 against what the capture was loaded
        under: ``(slot, held, wanted)`` for each of LG1-LG4 whose file moved,
        and the tilemap LT3 now names where its word moved -- for
        :func:`~shiny_mushroom.cart_image.vram_with_layer3`.

        A Layer 3 graphics slot naming nothing holds its stock file,
        ``GFX28``-``GFX2B``, which is what is swapped out or back. A tilemap
        set back to the tileset's image is not drawn: the capture is the only
        copy of whatever image the level had, so the picture keeps what it
        holds until the level is loaded again."""
        captured = self._captured_layer3
        if captured is None or self._project is None:
            return [], None
        now = level_graphics.layer3_words(row)
        tiles = []
        for slot, (was, wanted) in enumerate(zip(captured[:4], now[:4], strict=True)):
            stock = STOCK_LAYER3[level_graphics.LAYER3_ROW_SLOTS[slot]]
            was = stock if was is None else was
            wanted = stock if wanted is None else wanted
            if was == wanted:
                continue
            held, fresh = self._layer3_file(was), self._layer3_file(wanted)
            if held is not None and fresh is not None:
                tiles.append((slot, held, fresh))
        tilemap = None
        if now[4] is not None and now[4] != captured[4]:
            file, size, whole = tilemap_layout(now[4])
            raw = self._layer3_file(file)
            if raw is not None:
                tilemap = (raw, size, whole)
        return tiles, tilemap

    def _layer3_file(self, number: int) -> bytes | None:
        """File ``number``'s raw bytes for a Layer 3 swap -- 2bpp tiles or a
        tilemap, both uploaded as they are -- remembered beside the eight
        slots' forms (:meth:`_graphics_file_vram`) against the file's stamp."""
        if self._project is None:
            return None
        try:
            stamp = self._graphics_stamps.get(graphics.raw_path(self._project, number))
        except (ProjectError, GraphicsError):
            stamp = None
        key = (str(self._project.root), stamp, number, LAYER3_KEY)
        held = self._graphics_vram.get(key)
        if held is None:
            try:
                held = self._project.graphics(number)
            except (ProjectError, GraphicsError, packed.PackedError, OSError):
                held = b""
            if len(self._graphics_vram) > 128:
                self._graphics_vram.clear()
            self._graphics_vram[key] = held
        return held or None

    def _graphics_window_open(self) -> bool:
        """Whether somebody is working in the Graphics window right now -- or
        in the Level Graphics dialog's tiles page, whose saves want the same
        swap (:meth:`_save_area_files`)."""
        return self._level_graphics_open or (
            self._graphics_files is not None and self._graphics_files.isVisible()
        )

    def _capture_slot_files(self) -> None:
        """Work out each slot's file as the capture holds it, or drop it.

        **The cost is paid only while the Graphics window is open.** Swapping a
        *repainted* file into the picture needs that file's bytes as of the
        capture -- the capture alone cannot tell a tile the file put there from
        one the animated tiles or the player wrote over it -- and working the
        eight out costs about 150 ms, most of it decompressing shipped
        streams. That is more than a level load can afford on the redraw path,
        which is every object dragged; it is nothing against opening a window,
        and it is exactly then that a save wants to reach the canvas without a
        195 ms reload. So the window's being open is the switch.

        Without them a slot is still swapped when the *row* points it at
        another file, which needs no such baseline -- see :meth:`_regraphicsed`.
        """
        self._graphics_stamps = self._raw_graphics_stamps()
        if not self._graphics_window_open() or self._captured_graphics is None:
            self._captured_slot_vram = None
            return
        tileset = (
            0
            if self._captured_header is None
            else field_value(self._captured_header, "fg_bg_tileset")
        )
        found = [
            self._graphics_file_vram(number, tileset)
            for number in self._captured_graphics
        ]
        self._captured_slot_vram = (
            None if any(one is None for one in found) else tuple(found)
        )

    def _raw_graphics_stamps(self) -> dict[Path, tuple[int, int]]:
        """What the overlay's raw graphics files are now -- a stat apiece over
        the files the project has edited, and none at all for one that has
        edited nothing."""
        if self._project is None:
            return {}
        try:
            return graphics.stamps(self._project)
        except (ProjectError, OSError):
            return {}

    def _graphics_swap_covers(self) -> frozenset[int] | None:
        """Which files moved since the last reading, when the swap can carry
        all of them -- or ``None`` when the game has to be asked again.

        The swap reaches the eight slots and nothing else, so a file uploaded
        elsewhere -- `GFX32`, `GFX33`, the Layer 3 files -- or one this level
        does not load at all leaves the picture to a reload, as does a change
        this cannot account for. Reading it moves the baseline on, so it is
        asked once per change.
        """
        if self._project is None or self._captured_graphics is None:
            return None
        now = self._raw_graphics_stamps()
        before, self._graphics_stamps = self._graphics_stamps, now
        moved = {
            path for path in set(before) | set(now) if before.get(path) != now.get(path)
        }
        if not moved:
            return None
        # BG2's and BG3's files too: a compact level's two are written from
        # their files outright on every swap, so a repainted one is carried.
        numbers = set(self._captured_graphics)
        if self._doc is not None and self._compact_under(self._doc.graphics):
            numbers |= {
                file
                for slot in COMPACT_SLOTS
                if (file := level_graphics.slot_file(self._doc.graphics, slot))
                is not None
            }
        try:
            slots = {
                graphics.raw_path(self._project, number): number for number in numbers
            }
        except (ProjectError, GraphicsError):
            return None
        if not moved <= set(slots):
            return None
        return frozenset(slots[path] for path in moved)

    def _sync_graphics(self) -> None:
        """Put the picture in the graphics the level's row names.

        The colours' path (:meth:`_palette_changed`) for the tiles: the
        snapshot is re-made over the capture and the layers repainted, with no
        second opinion asked of the emulator. Cheap enough to run on every
        document step and on every slot a dialog moves -- a swap is a couple of
        milliseconds of decoding and a repaint, against the 195 ms a level load
        costs.
        """
        if self._snapshot is None:
            return
        regraphicsed = self._regraphicsed(self._snapshot)
        if regraphicsed is not self._snapshot:
            self._snapshot = regraphicsed
            self._capture_changed()
            if self._mode is EditorMode.MAP16 and self._map16.ready:
                # The sheet is drawn from the capture the swap just moved:
                # the mode re-reads it through its per-tileset door, as it
                # does for a colour edit (:meth:`_palette_changed`). Without
                # this a file saved from the pixel editor under the sheet
                # showed only on the next entry to the mode.
                self._map16.recolour()
        self._weigh_the_animated_tiles()

    def _weigh_the_animated_tiles(self) -> None:
        """Ask for the picture again when the level's **animated tiles** have
        moved, since the swap above cannot carry them.

        The other eight slots are a file's bytes written into the capture's
        VRAM, which is why a dropdown costs milliseconds. The ninth is not:
        the animated tiles are decompressed and expanded into a WRAM buffer on
        the way into the level and reach VRAM three four-tile blocks at a
        time, so what a new file looks like is the game's own answer and there
        is no shortcut to it -- :func:`~shiny_mushroom.level_graphics.animated_file`.

        **The document's row, and on the move.** A row a dialog is only
        previewing is deliberately not read here: a load per dropdown is what
        the swap exists to avoid, so the ninth row waits for the accept, which
        is a commit like any other. And it is the *change* that asks, not the
        difference, so an image that cannot show it yet -- no rows in the
        cartridge until a build -- is asked once and not once per edit.
        """
        if self._doc is None or self._captured_vram is None:
            return
        wanted = level_graphics.animated_file(self._doc.graphics)
        before, self._synced_animated = self._synced_animated, wanted
        if before != wanted:
            self._refresh_picture()

    def graphics_vram(self, row: bytes) -> tuple[bytes, bytes] | None:
        """What a level whose graphics row is ``row`` is drawn out of: its
        VRAM and its CGRAM, or ``None`` with no capture.

        The capture with that row's slots swapped into it
        (:meth:`_regraphicsed`) -- what the Level Graphics dialog draws its
        panel of slots from, and the same bytes the canvas beside it is
        wearing. Asked *about* a row rather than told one, so the panel and
        the canvas's own preview (:meth:`preview_graphics`) can be driven by
        the same signal in either order.
        """
        if self._snapshot is None:
            return None
        held = self._regraphicsed(self._snapshot, row)
        return held.vram, held.cgram

    def _absorb_graphics(self, moved: frozenset[int]) -> None:
        """Make what is on the canvas the capture the next swap measures from.

        A repainted file reaches the picture by being written over the capture
        -- so once it is there, *that* is what the level is wearing, and a
        second save of the same file has to be measured against it rather than
        against the bytes the game uploaded.

        ``moved`` is the files that changed, and only their slots are worked
        out again: the other seven are what they were, and re-deriving them
        would cost the whole 160 ms the window paid once on the way in.
        """
        if self._snapshot is None or self._doc is None:
            return
        self._captured_vram = self._snapshot.vram
        self._captured_compact = self._snapshot.compact
        self._captured_layer3 = level_graphics.layer3_words(self._doc.graphics)
        wanted = self._effective_graphics(self._doc.header, self._doc.graphics)
        if wanted is not None:
            self._captured_graphics = wanted
        if self._captured_slot_vram is None or wanted is None:
            self._capture_slot_files()
            return
        tileset = field_value(self._doc.header, "fg_bg_tileset")
        held = list(self._captured_slot_vram)
        for slot, number in enumerate(wanted):
            if number not in moved:
                continue
            fresh = self._graphics_file_vram(number, tileset)
            if fresh is None:
                # Nothing to measure the next save against: fall back to
                # working the eight out, and to a reload if even that cannot.
                self._capture_slot_files()
                return
            held[slot] = fresh
        self._captured_slot_vram = tuple(held)

    def preview_graphics(self, row: bytes | None) -> None:
        """Show ``row`` on the canvas without committing it -- what the Level
        Graphics dialog drives while it is open, and ``None`` to go back to
        the document's own row, which is what closing it does either way."""
        if row == self._previewed_graphics:
            return
        self._previewed_graphics = None if row is None else bytes(row)
        self._sync_graphics()
