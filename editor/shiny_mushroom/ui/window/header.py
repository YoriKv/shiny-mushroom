"""The Level Header dialog, and the per-level table rows it edits beside the
document.

A level's header is five bytes at the front of its object stream, and the
document holds them (:mod:`shiny_mushroom.edit`). Beside them the cartridge
keeps a byte or four per level in each of five table groups
(:mod:`shiny_mushroom.level_tables`) -- the secondary header, the Lunar Magic
settings, the Layer 3 settings, the music and time limit, the dimensions byte
-- and the document carries each as a section of its own, read here as a
level arrives and edited in the same dialog as the header. What the dialog
looks like is :mod:`shiny_mushroom.ui.header_dialog`; what is here is how the
window reads each section, which of them it offers, and what an accept does.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from shiny_mushroom import cart_patches
from shiny_mushroom.cart_image import (
    extended_header_bytes,
    layer3_bytes,
    level_arrivals_bytes,
    level_dimensions_bytes,
    lunar_magic_bytes,
    secondary_header_bytes,
    vertical_level,
)
from shiny_mushroom.edit import Level
from shiny_mushroom.hexnum import hexbytes, hexnum
from shiny_mushroom.history import walked
from shiny_mushroom.layer2_table import Layer2Entry, Layer2TableError, RepointMark
from shiny_mushroom.level_dimensions import effective_rows
from shiny_mushroom.level_geometry import Geometry, level_shape
from shiny_mushroom.music_tables import MusicTableError
from shiny_mushroom.mwl import MwlError
from shiny_mushroom.project import ProjectError
from shiny_mushroom.project_levels import Layer2Gap
from shiny_mushroom.ui.header_dialog import HeaderDialog, Layer2Options
from shiny_mushroom.ui.window.parts import POINTER_PARTS
from smw_tools.asm_codec import AsmRegionError

__all__ = [
    "DIMENSIONS",
    "EXTENDED_HEADER",
    "LAYER3",
    "LUNAR_MAGIC",
    "SECONDARY_HEADER",
    "TABLE_SECTIONS",
    "Header",
    "TableSection",
]


@dataclass(frozen=True)
class TableSection:
    """One of the per-level byte tables the document carries beside its
    streams, and the header dialog edits as a section of its own.

    Five of them, one shape (:mod:`shiny_mushroom.level_tables`), and the
    window reads and saves each the same way: the project's rows first, the
    image's own where there is no project, and nothing at all where the
    project's built cartridge keeps no such tables -- so the descriptor names
    where each is read from and which project switch says whether it is kept.
    """

    #: The :class:`~shiny_mushroom.edit.Level` field, and the keyword
    #: :meth:`~shiny_mushroom.edit.Level.read`,
    #: :meth:`~shiny_mushroom.ui.header_dialog.HeaderDialog.edit` and
    #: :meth:`~shiny_mushroom.project.Project.save_level` take it under.
    field: str
    #: The :class:`~shiny_mushroom.project.Project` method reading one
    #: level's row out of the overlay.
    project_reader: str
    #: The project property saying its cartridge keeps the tables, or
    #: ``None`` for tables every cartridge has.
    project_flag: str | None
    #: The image's own reading, for a session with no project.
    rom_reader: Callable[..., bytes]


#: What an accept of the header dialog is called on the undo stack -- one
#: step for everything the dialog moved, a repoint riding with it included.
HEADER_LABEL = "Edit Header"

SECONDARY_HEADER = TableSection(
    "secondary", "secondary_header", None, secondary_header_bytes
)
LUNAR_MAGIC = TableSection(
    "lunar_magic", "lunar_magic_settings", "has_lunar_magic_settings", lunar_magic_bytes
)
ARRIVALS = TableSection(
    "arrivals", "level_arrivals", "has_arrivals", level_arrivals_bytes
)
LAYER3 = TableSection("layer3", "layer3_settings", "has_layer3_settings", layer3_bytes)
EXTENDED_HEADER = TableSection(
    "extended_header", "extended_header", "has_extended_header", extended_header_bytes
)
DIMENSIONS = TableSection(
    "dimensions", "level_dimensions", "has_level_dimensions", level_dimensions_bytes
)

#: Every section, in the order the header dialog shows them.
TABLE_SECTIONS: tuple[TableSection, ...] = (
    SECONDARY_HEADER,
    LUNAR_MAGIC,
    ARRIVALS,
    LAYER3,
    EXTENDED_HEADER,
    DIMENSIONS,
)


class Header:
    """:class:`~shiny_mushroom.ui.main_window.MainWindow`'s header half."""

    def _section_bytes(self, section: TableSection, level: int) -> bytes:
        """``level``'s row of ``section``'s tables, for the document.

        The project's rows first -- they carry what has been saved, which the
        session's ROM image predates -- and the image where there is no
        project or its fragment cannot be read. Empty only when neither can
        answer, which is what a document with nothing to edit there carries
        and no document operation minds.
        """
        if self._project is not None:
            try:
                return getattr(self._project, section.project_reader)(level)
            except (AsmRegionError, ProjectError, OSError):
                pass
        if self._rom is not None and self._addressable:
            try:
                return section.rom_reader(self._rom, level, where=self._addresses)
            except IndexError:
                # An image long enough for the pointer tables and not for
                # these: it says nothing, as it does for an arrival
                # (:meth:`_serve_arrival`).
                pass
        return b""

    def _section_held(self, section: TableSection) -> bytes | None:
        """The document's bytes of ``section``, as the header dialog edits
        them and the save writes them, or ``None`` where there is nothing to
        edit or write: a document with no bytes, or a project whose built
        cartridge no longer keeps the tables -- the section would edit bytes
        no save could land."""
        assert self._doc is not None
        held = getattr(self._doc, section.field) or None
        if held is not None and not self._section_kept(section):
            return None
        return held

    def _section_kept(self, section: TableSection) -> bool:
        """Whether the open project's cartridge keeps ``section``'s tables
        -- true without a project, and for a section every cartridge has."""
        return (
            section.project_flag is None
            or self._project is None
            or bool(getattr(self._project, section.project_flag))
        )

    def _sprite_list_offered(self) -> bool:
        """Whether the header dialog offers Lunar Magic's sprite list
        format: the level dimensions feature reads it."""
        return self._project is not None and self._project.has_level_dimensions

    # -- the level's own settings -------------------------------------------

    def edit_header(self) -> None:
        """Edit the loaded level's header.

        **An edit like any other**, and that is the whole of what this method
        is: the header is part of the document, so the dialog's five bytes go
        through :meth:`_commit` exactly as a dragged object does. One undo step,
        the same save, and the picture a round trip later -- because a header is
        the one thing that changes what the *game* draws, and the only honest
        way to see a level under a different tileset is to hand the loader the
        different tileset and ask again.

        An accept that also repointed Layer 2 is still one undo step, but a
        different one: the header rides into the repoint's reload as part of
        the held document instead of committing first, and the step the reload
        commits carries both -- see :meth:`_repoint_layer2`.

        The dialog's other sections -- the five per-level tables of
        :data:`TABLE_SECTIONS`, the sprite header and the Layer 2 pointer --
        come back the same way, each only where it moved, and all but the
        pointer go into the same document before the one commit: the
        entrance is read by the game's own load, so the reload the commit
        asks for shows it.

        The level's own graphics row is a dialog of its own
        (:meth:`edit_level_graphics`): it is not the game's level record, and
        the cartridge only has room for it under a feature.

        That is a change of footing worth stating, because it used to be the
        opposite. The header was held beside the document, so an edit to it
        re-read the level in place: instant, and drawing the new screen count
        out of the **old** load's graphics and tilemap. A tileset changed that
        way showed a picture the game would never produce, and one made a screen
        longer showed whatever the old tilemap held past its end. It is a fifth
        of a second slower now and it is what the cartridge does.

        The shape is worked out here rather than by the document, which has no
        cartridge to ask -- see :meth:`_shape_for` -- and goes in with the bytes
        so the two can never arrive separately.

        **The four palette settings are shown while the dialog is open**, on
        the canvas behind it rather than only as swatches in the form: a set is
        the same twelve colours read from another place in the same file, so
        moving one is arithmetic over the capture and costs a repaint. The
        other nine fields wait for the reload, for the reason above. See
        :meth:`preview_header`.
        """
        if self._doc is None or self._snapshot is None:
            return
        try:
            result = HeaderDialog.edit(
                self,
                self._doc.header,
                layer2=self._layer2_options(),
                colours=self._header_colours,
                gap=self._layer2_gap_for_level,
                preview=self.preview_header,
                tracks=self._music_setting_names(),
                **{
                    section.field: self._section_held(section)
                    for section in TABLE_SECTIONS
                },
                sprite_header=self._doc.sprite_header,
                sprite_list=self._sprite_list_offered(),
                placed=self._doc.screens_placed(),
                # The height budget turns on which kind of Layer 2 the level
                # has, which the document says where no project offers the
                # pointer section.
                layer2_background=not self._doc.layer2_records,
            )
        finally:
            # The picture goes back to the document's header whichever way the
            # dialog closed, exactly as the graphics dialog's does: an accept
            # reloads onto the same colours, and a cancel is the level as it
            # was. Before the accept is acted on, so nothing below is reading
            # a canvas still wearing a preview.
            self.preview_header(None)
        if result is None:
            return
        edited, repointed = result.header, result.layer2
        # The entrance, the Lunar Magic bytes, the Layer 3 settings and the
        # music and time limit ride with the header as one edit: the dialog
        # handed back only what moved.
        doc: Level | None = self._doc
        if result.secondary is not None:
            doc = doc.with_secondary(result.secondary)
        if result.lunar_magic is not None:
            doc = doc.with_lunar_magic(result.lunar_magic)
        if result.arrivals is not None:
            doc = doc.with_arrivals(result.arrivals)
        if result.layer3 is not None:
            doc = doc.with_layer3(result.layer3)
        if result.extended_header is not None:
            doc = doc.with_extended_header(result.extended_header)
        # The dimensions byte is a shape as well as a byte: the rows the
        # records are placed in. It goes in with the shape the header and
        # the byte together give, and the header edit below reads the same
        # byte, so the two agree about the level whichever moved.
        #
        # **Three of the operations can refuse**, each handing back ``None``
        # for a sprite the reshaped list cannot hold -- and a refusal is the
        # whole accept's: a document with the entrance moved and the shape
        # not would be half the dialog, so it is said once, through the same
        # line every unwritable edit gets, and nothing is committed.
        if result.dimensions is not None:
            doc = doc.with_dimensions(
                result.dimensions, self._shape_for(edited, result.dimensions)
            )
            if doc is None:
                self._commit(None, label=HEADER_LABEL)
                return
        if result.sprite_header is not None:
            doc = doc.with_sprite_header(result.sprite_header)
            if doc is None:
                self._commit(None, label=HEADER_LABEL)
                return
        if edited != doc.header:
            doc = doc.with_header(edited, self._shape_for(edited, doc.dimensions))
            if doc is None:
                self._commit(None, label=HEADER_LABEL)
                return
        if repointed is not None:
            # One accept, one undo step. The header bytes are not committed on
            # their own: they ride into the repoint's reload as part of the
            # held document, so the step the reload commits carries both and
            # one undo takes the whole dialog back.
            self._repoint_layer2(repointed, carrying=doc, label=HEADER_LABEL)
            return
        if doc is not self._doc and self._commit(doc, label=HEADER_LABEL):
            self.statusBar().showMessage(
                f"Level header is now {hexbytes(edited)}", 5000
            )

    def _layer2_options(self) -> Layer2Options | None:
        """What the header dialog's Layer 2 subsection should offer.

        ``None`` -- no subsection -- without a project to write a repoint
        into, and for a tree or a level number the table cannot answer for; a
        header edit works in memory alone, but a pointer edit has nowhere to
        live except the project's copy of ``levels/pointers/layer2.asm``.
        """
        if self._project is None or self._level is None:
            return None
        try:
            table = self._project.layer2_table()
            offered = self._project.layer2_choices()
        except (Layer2TableError, ProjectError, OSError):
            return None
        if self._level >= len(table.entries) or not offered:
            return None
        return Layer2Options(choices=offered, current=table.entry(self._level))

    def _layer2_gap_for_level(
        self, header: bytes, entry: Layer2Entry
    ) -> Layer2Gap | None:
        """The header dialog's check, bound to the open level: whether these
        five bytes over that entry would hang the load. ``None`` without a
        project, which is the same dialog with no Layer 2 subsection."""
        if self._project is None or self._level is None:
            return None
        try:
            return self._project.layer2_gap(self._level, entry=entry, header=header)
        except (Layer2TableError, ProjectError, MwlError, OSError):
            # A tree that cannot answer is not a level that will not load.
            return None

    def _repoint_layer2(
        self,
        entry: Layer2Entry,
        carrying: Level | None = None,
        label: str = "Repoint Layer 2",
    ) -> None:
        """Write the level's Layer 2 pointer into the project, and reload.

        A reload rather than a redraw, because whether Layer 2 is a background
        decides the level's *shape* -- how every object and sprite record is
        read -- so the document has to be rebuilt from a load made under the
        new pointer.

        **One undo step, all the same.** The reload replaces the document, but
        it commits onto the level's history rather than starting one -- the
        arriving document is pushed with a :class:`RepointMark`, which is what
        lets a walk back across it rewrite the table and put the replaced
        document back. :meth:`_walk_repoint` is the other half.

        **And it carries the work in hand.** ``carrying`` -- the held document,
        with whatever the dialog changed beside the pointer -- is written over
        the image the reload draws from, so unsaved edits come through the
        replacement instead of being discarded by it. That is why nothing asks
        about unsaved work here any more: what survives the reload needs no
        question, and what a kind flip cannot carry (the other kind's Layer 2)
        is one Ctrl+Z away.

        ``label`` is what the step is called: the repoint's own name, or the
        header dialog's when the repoint rode in on one of its accepts.
        """
        if self._project is None or self._level is None:
            return
        try:
            before = self._project.layer2_table().entry(self._level)
            self._project.save_layer2_pointer(
                self._level, entry, header=None if carrying is None else carrying.header
            )
        except (Layer2TableError, ProjectError, OSError) as error:
            self._alert(
                f"Level {hexnum(self._level, 3)}'s Layer 2 could not be repointed.",
                detail=str(error),
            )
            return
        self._pending_repoint = (
            self._level,
            RepointMark(before, entry),
            None if carrying is None else carrying.graphics,
            label,
        )
        self._repointed_layer2(entry)
        # The whole gather rather than the pointer and the document alone: the
        # reload draws a picture, and a picture is drawn over the project's
        # saved graphics, the held Map16 tables and every other level's saved
        # rows. The new entry is already written into the project, so the
        # gather's own pointer arm reads it.
        try:
            patches = self._all_patches(doc=carrying)
        except ValueError as error:
            # A cartridge with nowhere to put a stream that has grown: the
            # reload shows what the project holds, and the held edits are on
            # the undo stack rather than in the picture.
            self.statusBar().showMessage(
                f"The held edits could not ride the reload: {error}", 8000
            )
            patches = self._project_patches()
        self.load_level(self._level, patches)

    def _repointed_layer2(self, entry: Layer2Entry) -> None:
        """Everything a rewritten Layer 2 pointer changes besides the level:
        the viewers reading the table, and the standing build-needed reading.

        The gather is run for its ``note`` rather than for its bytes: the note
        is what says whether the entry now written can be made to show without
        a build -- and what clears the reading when a repoint is taken back,
        rather than leaving ``[build needed]`` standing over a stock table.
        The reload that follows gathers the bytes it boots on for itself.
        """
        self._layer2_pointer_patch()
        self._refresh_level_data()
        self._refresh_memory_map()
        self.statusBar().showMessage(
            f"Level {hexnum(self._level, 3)}'s Layer 2 now reads {entry.describe()}",
            5000,
        )

    def _shape_for(self, header: bytes, dimensions: bytes | None = None) -> Geometry:
        """The shape a level with these header bytes would have.

        Four inputs, and only one of them is simply a header field:

        - **The screen count** is header byte 0, stored minus one.
        - **Whether it runs down** is not in the header at all. Byte 1 holds a
          level *mode*, and whether that mode is vertical is a byte of the
          cartridge's ``VerticalTable`` -- so it is asked of the ROM, through
          the same lookup the game's own header parser makes. While the mode has
          not changed, the snapshot's answer is preferred: that is the flags
          byte the game wrote on the machine that ran the load, which is a
          better answer than re-reading the table it came from.
        - **Whether Layer 2 is a background** is a property of the level rather
          than of its header -- it is the level's Layer 2 pointer -- so it comes
          from the load unchanged and no header *bytes* can move it. Repointing
          Layer 2 (:meth:`_repoint_layer2`) changes it by reloading the level,
          which is what keeps this answer the load's alone.

        - **How many rows tall it is** is the document's dimensions byte --
          ``dimensions``, or the document's own -- read against the mode,
          since a mode the ``level-dimensions`` feature leaves alone keeps the
          stock rows whatever the byte says; and the load's own answer where
          the document carries no byte, which is a cartridge without the
          feature.

        An image too short to hold the table is answered with what the load
        said, for the reason :meth:`test_patches` gives: reading off the end of
        a stub is worse than a stale answer about a level it cannot draw.
        """
        vertical = self._snapshot.vertical
        mode = header[1] & 0x1F
        if self._rom is not None and mode != self._snapshot.level_mode:
            try:
                vertical = vertical_level(self._rom, mode, where=self._addresses)
            except IndexError:
                pass
        held = self._doc.dimensions if dimensions is None else dimensions
        rows = effective_rows(held[0], mode) if held else self._snapshot.rows
        return level_shape(
            screen_count=(header[0] & 0x1F) + 1,
            vertical=vertical,
            layer2_background=self._snapshot.layer2_background,
            rows=rows,
        )

    def preview_header(self, header: bytes | None) -> None:
        """Show ``header``'s colours on the canvas without committing them --
        what the Level Header dialog drives while it is open, and ``None`` to
        go back to the document's own header, which is what closing it does
        either way.

        **The four palette fields, and deliberately nothing else.** A set is
        twelve colours read from another place in the same file, so moving one
        is arithmetic over the capture and the picture is exact
        (:func:`~shiny_mushroom.palette_map.with_header_sets`). The rest of the
        header is not: a tileset decides which graphics load *and* which Map16
        definitions the tiles come out of and what each object number means, a
        level mode decides the geometry, and a screen count decides how much
        tilemap there is -- none of which a repaint over the capture can
        follow. Those are what the accept's reload is for
        (:meth:`edit_header`), and showing a half-answer for them would be the
        picture the game never produces that the reload exists to avoid.
        """
        held = None if header is None else bytes(header)
        if held == self._previewed_header:
            return
        self._previewed_header = held
        if self._snapshot is None:
            return
        recoloured = self._recoloured(self._snapshot)
        if recoloured is not self._snapshot:
            self._snapshot = recoloured
            self._capture_changed()

    def _music_setting_names(self) -> tuple[str, ...] | None:
        """What the open project calls its eight header music settings.

        ``None`` with no project, or with a table this cannot read back, which
        leaves the header field showing the shipped game's own names -- the
        honest answer when there is no project's table to read.
        """
        if self._project is None:
            return None
        try:
            return self._project.music_setting_names()
        except (MusicTableError, ProjectError, OSError):
            return None

    def _layer2_pointer_patch(self) -> dict[int, bytes]:
        """The project's repointed Layer 2 entry for this level, over the
        image's own table -- the label resolved through :meth:`_build_symbols`.

        A repoint whose label no symbol file resolves is one more thing a run
        cannot be made to show, so it reports where the others do."""
        return cart_patches.layer2_pointer_patch(
            self._project,
            self._rom,
            self._level,
            self._addresses,
            self._build_symbols(),
            lambda parts: self._note_skipped(POINTER_PARTS, parts),
        )

    def _walk_repoint(self, back: bool, mark: RepointMark) -> None:
        """Walk across a Layer 2 repoint step -- :meth:`_walk_history` for the
        one step whose edit is not in the document.

        The pointer lives in the project's table, so whichever way the walk
        crosses it the table is rewritten to the end being stepped onto --
        and rewritten *first*, because a table that cannot be written must
        leave the stack where it is. The mark is handed back into the walk,
        which files it with the step's other half: it stays on the boundary
        for the walk back the other way.

        The document that comes back was parsed under the other pointer, so
        nothing derived from this one survives. The selection, the hand and
        the footprints are dropped rather than pruned -- the replacing parse
        re-used the uid pool, so a stale id would answer for somebody else's
        record -- and the picture, the palette's offer and the editing mode
        follow from the refresh (:attr:`_layer2_chrome_stale`).
        """
        if self._project is None or self._level is None or self._history is None:
            return
        target = mark.before if back else mark.after
        label = self._history.undo_label if back else self._history.redo_label
        try:
            self._project.save_layer2_pointer(self._level, target)
        except (Layer2TableError, ProjectError, OSError) as error:
            self._alert(
                f"Level {hexnum(self._level, 3)}'s Layer 2 could not be repointed.",
                detail=str(error),
            )
            return
        if not (self._history.undo(mark) if back else self._history.redo(mark)):
            return
        self._bg_hand.land()
        self._bg_select(frozenset())
        self._stop_all_placing()
        self._select(frozenset(), redraw=False)
        self._drawn = {}
        self._settle(self._history.level)
        self._layer2_chrome_stale = True
        self._repointed_layer2(target)
        self._refresh_picture()
        self.statusBar().showMessage(
            f"{walked(back, label)} -- Layer 2 reads {target.describe()} again",
            3000,
        )
