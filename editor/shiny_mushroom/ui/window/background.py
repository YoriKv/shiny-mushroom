"""The Layer 2 painting mode: the tile in hand, the block selection, and the
strokes on the shared pattern.

The level's second editing mode -- see
:class:`~shiny_mushroom.ui.window.modes.LevelEditing`. The create panel offers
the background's own page of blocks, a click places one entry of the repeating
pattern, a drag paints a run as one undo step, and every edit goes through the
same document and history as a record edit -- which is what makes Ctrl+Z one
key whichever mode made the last change. With nothing in hand the gestures
select instead -- a click takes one entry, a marquee boxes them -- and the Edit
menu's clipboard rows work the selection the way the world map's Layer 2 tab
does, through the same :class:`~shiny_mushroom.tile_clipboard.FloatController`
(:class:`BackgroundFloat` is the window's answers for it).

The picture is this editor's own to paint here: the background is drawn from
the snapshot's buffer rather than by the game, so a commit patches the changed
blocks directly instead of costing an emulator round trip
(:meth:`Background._show_background`). "Layer 2" names two pathways, though --
a pattern to paint on most levels that have one, and a second record stream on
the twenty-six that do not -- and the second is served by the record handlers
unchanged; :attr:`Background._painting` is the question every dispatcher asks.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QImage, QPainter

from shiny_mushroom import custom_tiles as custom_tiles_model
from shiny_mushroom.build import features_wanted
from shiny_mushroom.cart_image import (
    layer2_background_start,
    layer2_is_paged,
    levels_sharing_layer2,
)
from shiny_mushroom.edit import Level
from shiny_mushroom.hexnum import hexnum
from shiny_mushroom.layer2_table import Layer2TableError
from shiny_mushroom.level import (
    Blocks,
    background_offer_pages,
    background_thumbnails,
    background_tiles,
    pipe_tables,
)
from shiny_mushroom.level_geometry import (
    BACKGROUND_COLUMNS,
    BACKGROUND_PERIOD,
    BACKGROUND_ROWS,
    BLOCK,
    background_entry,
)
from shiny_mushroom.level_pointers import ADDED_BACKGROUND_PREFIX
from shiny_mushroom.level_snapshot import LevelSnapshot
from shiny_mushroom.project import ProjectError
from shiny_mushroom.raster import Raster
from shiny_mushroom.tile_clipboard import (
    DELETE_LABEL,
    PASTE_LABEL,
    FloatController,
    FloatingSelection,
    FloatStep,
    GridStamp,
    SelectionMark,
    TileClipboard,
    centred,
    clamped,
    landing,
    relative,
)
from shiny_mushroom.ui.canvas import Mark
from shiny_mushroom.ui.gestures import box_between, grab_stamp
from shiny_mushroom.ui.level_tile_palette import NO_LAYER2, BackgroundTile
from shiny_mushroom.ui.marks import cell_ants
from shiny_mushroom.ui.render import raster_to_image
from shiny_mushroom.ui.window.modes import EditorMode, LevelEditing
from shiny_mushroom.ui.window.parts import EDIT_REFUSED_MS
from shiny_mushroom.ui.window.unsaved import NOWHERE_TO_FILE
from shiny_mushroom.words import counted
from smw_tools.custom_tiles import BACKGROUND_PAGE, paged_background
from smw_tools.growable_banks import CUSTOM_TILES_FEATURE

if TYPE_CHECKING:
    from shiny_mushroom.ui.main_window import MainWindow

__all__ = ["Background", "BackgroundFloat", "BackgroundSave"]

#: :meth:`Background._bg_pageable`'s answer where only the Custom tiles
#: feature stands between the level and a paged background of its own.
NEEDS_FEATURE = "needs the Custom tiles feature"


@dataclass(frozen=True)
class BackgroundSave:
    """The Layer 2 background half of a level save: a stock background's
    raw-overlay key and pattern, or a paged background's added file and
    tiles -- one of the two."""

    stock: tuple[Path, bytes] | None = None
    paged: tuple[str, tuple[int, ...]] | None = None


class BackgroundFloat(FloatController[frozenset[tuple[int, int]], Level]):
    """What the painting mode has in hand.

    The window's answers for :class:`~shiny_mushroom.tile_clipboard.FloatController`,
    over the level's repeating Layer 2 pattern: one grid, one layer, and the
    window's own commit. The pattern wraps rather than ending, so
    :func:`~shiny_mushroom.level_geometry.background_entry` answers everywhere
    but the five rows a stock background has not got, which are not the
    user's to paint: an entry landing there is dropped.
    """

    def __init__(self, window: MainWindow) -> None:
        super().__init__()
        self.window = window

    def ready(self) -> bool:
        return self.window._doc is not None and self.window._shape is not None

    def document(self) -> Level:
        assert self.window._doc is not None
        return self.window._doc

    def selection(self) -> frozenset[tuple[int, int]]:
        return self.window._bg_selection

    def select(self, selection: frozenset[tuple[int, int]]) -> None:
        self.window._bg_select(selection)

    def nothing(self) -> frozenset[tuple[int, int]]:
        return frozenset()

    def spot(self, x: int, y: int) -> int | None:
        return background_entry(x, y, self.window._bg_rows)

    def bounds(self) -> tuple[int, int]:
        shape = self.window._shape
        assert shape is not None
        return shape.columns, shape.rows

    def place(self, document: Level, placed: dict[int, int]) -> Level:
        return document.layer2_placed(placed)

    def covering(
        self, entries: tuple[tuple[int, int, int], ...], anchor: tuple[int, int]
    ) -> frozenset[tuple[int, int]]:
        return frozenset((anchor[0] + dx, anchor[1] + dy) for dx, dy, _ in entries)

    def spots(self) -> list[tuple[int, int, int]]:
        document = self.document()
        assert document.layer2 and self.window._bg_selection
        rows = self.window._bg_rows
        return [
            (
                column,
                row,
                self.window._bg_tile_at(document, entry),
            )
            for column, row in sorted(self.window._bg_selection)
            if (entry := background_entry(column, row, rows)) is not None
        ]

    def show(self, previous: Level, current: Level) -> None:
        self.window._show_background(current)

    def holds(self, document: Level) -> bool:
        history = self.window._history
        return history is not None and history.level is document

    def replace(
        self,
        held: FloatingSelection[Level],
        document: Level,
        mark: SelectionMark[frozenset[tuple[int, int]]],
    ) -> None:
        history = self.window._history
        assert history is not None
        history.replace(document, mark)
        self.window._settle(history.level)

    def commit(
        self,
        held: FloatingSelection[Level],
        document: Level,
        mark: SelectionMark[frozenset[tuple[int, int]]],
        *,
        label: str,
    ) -> bool:
        return self.window._commit(document, mark, label=label)

    def abandon(self, previous: Level) -> None:
        self.window._sync_background()


class Background:
    """:class:`~shiny_mushroom.ui.main_window.MainWindow`'s Layer 2 painting
    half."""

    # -- editing the Layer 2 background --------------------------------------
    #
    # The level's second editing mode -- see `LevelEditing`. The palette dock
    # offers the background's own page of blocks, a click places one entry of
    # the repeating pattern, a drag paints a run as one undo step, and every
    # edit goes through the same document and history as a record edit --
    # which is what makes Ctrl+Z one key whichever mode made the last change.
    # With nothing in hand the gestures select instead -- a click takes one
    # entry, a marquee boxes them -- and the Edit menu's clipboard rows work
    # the selection the way the world map's Layer 2 tab does.
    # The picture is this editor's own to paint here: the background is drawn
    # from the snapshot's buffer rather than by the game, so a commit patches
    # the changed blocks directly instead of costing an emulator round trip.

    def set_level_editing(self, index: int) -> None:
        """Pick what a gesture on the level edits -- the bar's Editing box,
        Edit > Level Editing and the create panel's tabs all land here, by row
        index."""
        mode = LevelEditing.LAYER2 if index == 1 else LevelEditing.RECORDS
        if mode is self._level_editing:
            self._sync_level_editing()
            return
        if mode is LevelEditing.LAYER2 and not self._layer2_editable():
            self.statusBar().showMessage(NO_LAYER2, 5000)
            self._sync_level_editing()
            return
        # A gesture cannot cross the editing boundary: what is armed belongs
        # to the mode that armed it.
        self._stop_all_placing()
        self._level_editing = mode
        # The record selection is dropped whichever way the mode went, and for
        # one reason both ways: its ids name records of the layer being left.
        # On a background level that means the panel is left behind by
        # painting; on a Layer 2 *level* it means the ants stop marking Layer
        # 1's objects and start marking Layer 2's.
        self._select(frozenset())
        # And so does a held screen: the number boxes are a handle on Layer 1's
        # exits, which is not what a gesture on the background means.
        self._select_screen(None)
        if mode is LevelEditing.LAYER2:
            # Editing a layer that is switched off would work blind, so the
            # view toggle follows the mode in -- and it is the layer being
            # edited either way, pattern or records.
            if not self.options.layer2:
                self.menu_actions.layer2.setChecked(True)
        else:
            # And the painting selection stays behind the same boundary: its
            # keys mean pattern blocks, which the records mode has no ants
            # for. A floating paste is fixed where it sits on the way out.
            self._bg_hand.land()
            self._bg_select(frozenset())
        # The panel comes to the front whichever way the mode went: what was
        # just asked for is a tab of it, and a panel behind the properties
        # dock is a tab nobody can see.
        self.offers.raise_()
        self._sync_level_editing()
        self._sync_screen_selecting()
        self.sync_edit_actions()

    def _sync_level_editing(self) -> None:
        """Show the mode in effect on each of its handles, without asking."""
        index = 1 if self._level_editing is LevelEditing.LAYER2 else 0
        self.level_bar.set_editing(index)
        self.create.set_editing(index)
        for row in self.menu_actions.level_editing.actions():
            row.setChecked(row.data() == index)

    def _sync_level_editing_offer(self) -> None:
        """Arm or grey the Layer 2 editing row, on every handle."""
        editable = self._layer2_editable()
        self.level_bar.offer_layer2(editable)
        self.create.offer_layer2(editable, records=self._layer2_records_editable())
        group = self.menu_actions.level_editing
        # The world map's rows carry the same bare digits, so the two groups
        # are never armed together: a level to edit *and* the level on the
        # canvas is what makes the digits mean these rows.
        group.setEnabled(self._doc is not None and self._mode is EditorMode.LEVEL)
        rows = group.actions()
        if len(rows) > 1:
            rows[1].setEnabled(editable)

    def _background_editable(self) -> bool:
        """Whether this level has a background to paint at all."""
        return (
            self._snapshot is not None
            and self._snapshot.layer2_background
            and self._doc is not None
            and bool(self._doc.layer2)
        )

    def _layer2_records_editable(self) -> bool:
        """Whether this level's Layer 2 is an **object stream** instead.

        The other kind, and the other pathway: such a level has no pattern to
        paint, and its Layer 2 is placed and selected exactly as Layer 1 is.
        Never true at the same time as :meth:`_background_editable` -- a
        level's Layer 2 pointer names one or the other.
        """
        return self._doc is not None and self._doc.layer2_records

    def _layer2_editable(self) -> bool:
        """Whether the Layer 2 editing mode can be entered at all.

        What the Editing box, the Edit menu's row and the create panel's tab
        are armed by. Greyed only for a level with neither kind -- a Layer 2
        background this editor could not read out of the cartridge.
        """
        return self._background_editable() or self._layer2_records_editable()

    @property
    def _painting(self) -> bool:
        """Whether a gesture paints the Layer 2 background.

        Every mode-sensitive dispatcher asks this rather than asking what the
        editing mode is, because "Layer 2" names two different pathways: a
        pattern to paint on most levels that have one, and a second record
        stream on the twenty-six that do not. The record handlers serve the
        second without change -- see :attr:`_objects`.
        """
        return (
            self._level_editing is LevelEditing.LAYER2 and self._background_editable()
        )

    @property
    def _on_layer2(self) -> bool:
        """Whether a *record* gesture works the Layer 2 stream rather than
        Layer 1's. The complement of :attr:`_painting` inside the Layer 2
        mode."""
        return self._level_editing is LevelEditing.LAYER2 and not self._painting

    def _reoffer_background(self) -> None:
        """Re-read the Layer 2 page this level offers, and fall back off the
        painting mode where the level cannot serve it.

        The two halves of "the level's background changed under the chrome",
        asked wherever it can: a level arriving, and a refresh whose snapshot
        is the first to know a repoint flipped what kind of Layer 2 there is.
        """
        self._offer_background()
        if self._level_editing is LevelEditing.LAYER2 and not self._layer2_editable():
            self._level_editing = LevelEditing.RECORDS
            self._sync_level_editing()

    def _offer_background(self) -> None:
        """Fill the level palette with this level's placeable tiles.

        Where the page is drawn, so this is where :attr:`_offers_stale` is
        paid off -- :meth:`_draw_level`'s clearing of :attr:`_level_stale`, for
        the other half of what a capture feeds. A level arriving comes through
        here too, and its page is of the capture that just landed.
        """
        self._offers_stale = False
        snapshot = self._snapshot
        self._offer_custom_tiles()
        if (
            snapshot is None
            or not snapshot.layer2_background
            or not snapshot.layer2_low
        ):
            self.level_tile_palette.set_tiles([])
            return
        # A paged background draws from every page; a stock one from its
        # own, unless an edit may make it a paged one of the level's own.
        doc = self._doc
        paged = (
            (doc is not None and doc.paged_background)
            or snapshot.background_rows > BACKGROUND_ROWS
            or self._bg_pageable() in (None, NEEDS_FEATURE)
        )
        pages = background_offer_pages(snapshot, paged)
        used = (
            {BACKGROUND_PAGE + high for high in doc.layer2_high}
            if doc is not None and doc.paged_background
            else {BACKGROUND_PAGE + (background_tiles(snapshot).start >> 8)}
        )

        def drawn(page: int) -> Callable[[], list[QImage]]:
            return lambda: [
                raster_to_image(raster)
                for raster in background_thumbnails(snapshot, page)
            ]

        labels = {
            page: hexnum(page)
            + (" (stock)" if page < BACKGROUND_PAGE + 2 else "")
            + (", in this background" if page in used else "")
            for page in pages
        }
        self.level_tile_palette.set_pages(
            {page: drawn(page) for page in pages},
            labels,
            shown=min(used & set(pages), default=None),
        )

    def _tables_moved(self, previous: LevelSnapshot | None) -> bool:
        """Whether this snapshot draws its blocks from different Map16 tables
        than the one it replaces.

        What a Tilemap-editor edit does to an open level. A colour or a
        graphics edit comes through :meth:`_capture_changed`, which knows it
        happened; a table edit is known only by the reload the save asks for,
        and the offer pages -- the Custom Tiles grid, the Layer 2 palette --
        are drawn from exactly these bytes. Compared rather than flagged, so
        an ordinary refresh, one per arrow-key repeat, redraws nothing.
        """
        snapshot = self._snapshot
        if previous is None or snapshot is None:
            return False
        return (
            snapshot.map16_defs != previous.map16_defs
            or snapshot.custom_defs != previous.custom_defs
            or snapshot.custom_pages != previous.custom_pages
            or snapshot.pipe_definitions != previous.pipe_definitions
        )

    def _offer_custom_tiles(self) -> None:
        """Fill the create panel's Custom Tiles page: the stock two pages and
        the custom pages the cartridge holds -- every block drawn as this
        level shows it, through the same renderer the canvas uses, the held
        Map16 and custom definitions included.

        A cartridge without the feature is offered nothing: the four
        direct-tile objects are the feature's own, so even a page-0 tile has
        no object to be placed as, and drawing two pages of thumbnails for a
        tab no click can open is work for a page nobody sees. Whether the tab
        opens at all is not decided here -- it is the cartridge's answer and
        is given where the cartridge is taken (:meth:`_use_base`).
        """
        snapshot = self._snapshot
        if snapshot is None or not snapshot.custom_pages:
            self.create.custom.set_pages({})
            return
        blocks = Blocks(snapshot, pipes=pipe_tables(snapshot), ghosts=True)
        used = set(custom_tiles_model.used_pages(snapshot.map16_high))
        # The foreground's pages: a background page is drawn by a paged
        # background, and no object places one.
        held = {
            page
            for page in snapshot.custom_pages
            if page in custom_tiles_model.CUSTOM_PAGES
        }
        pages = [0, 1, *sorted(held | used)]

        def drawn(page: int) -> Callable[[], list[QImage]]:
            return lambda: [
                raster_to_image(
                    Raster(BLOCK, BLOCK, b"".join(blocks.rows(page * 256 + n)))
                )
                for n in range(256)
            ]

        labels = {
            page: f"{hexnum(page)}"
            + (", in this level" if page in used else "")
            + (", not held" if page not in held else "")
            for page in pages
            if page >= custom_tiles_model.FIRST_PAGE
        }
        self.create.custom.set_pages({page: drawn(page) for page in pages}, labels)

    def _bg_armed(self, payload: BackgroundTile | GridStamp) -> None:
        """Take ``payload`` from the palette: the next click places it --
        unless it holds a tile a stock background cannot, on a level that
        cannot be given a paged one (:meth:`_bg_may_page`)."""
        if not self._bg_may_page(self._bg_payload_tiles(payload)):
            self.level_tile_palette.disarm()
            return
        # Arming a placement drops the selection, as it does for records: a
        # click means "put it here" now, so the ants would mark something no
        # gesture can reach. A floating paste is fixed where it sits first.
        self._bg_hand.land()
        self._bg_select(frozenset())
        self._bg_placing = payload
        self._placing_at = None
        self._bg_tile_image = self._bg_ghost_for(payload)
        self.view.set_hover_cursor(Qt.CursorShape.CrossCursor)
        self._draw_marks()
        self.statusBar().showMessage(
            f"Placing a {payload.width}x{payload.height} grabbed region"
            if isinstance(payload, GridStamp)
            else f"Placing tile {hexnum(payload.number)}",
            EDIT_REFUSED_MS,
        )

    def _bg_ghost_for(self, payload: BackgroundTile | GridStamp) -> QImage | None:
        """``payload``'s follow-the-pointer ghost over the Layer 2 pattern.

        Drawn from the capture, which is why :meth:`_capture_changed` asks
        again rather than leaving it as it was picked up: the ghost is a
        promise about what a click will draw, and a stale one lies.
        `OverworldMode._ghost_for` is its twin.
        """
        snapshot = self._snapshot
        if snapshot is None:
            return None
        blocks = Blocks(snapshot, layer2=True)
        if isinstance(payload, GridStamp):
            return self._bg_stamp_image(payload, blocks)
        return raster_to_image(
            Raster(BLOCK, BLOCK, b"".join(blocks.rows(payload.number)))
        )

    @staticmethod
    def _bg_stamp_image(stamp: GridStamp, blocks: Blocks) -> QImage:
        """The grabbed region's own picture, for the ghost: each block's
        raster composed at its offset."""
        image = QImage(
            stamp.width * BLOCK,
            stamp.height * BLOCK,
            QImage.Format.Format_ARGB32_Premultiplied,
        )
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        for dx, dy, leaf in stamp.entries:
            assert isinstance(leaf, BackgroundTile)
            tile = raster_to_image(
                Raster(BLOCK, BLOCK, b"".join(blocks.rows(leaf.number)))
            )
            painter.drawImage(dx * BLOCK, dy * BLOCK, tile)
        painter.end()
        return image

    def _bg_stop_placing(self) -> None:
        """Put the tile down, and roll back a stroke that never committed.

        The Layer 2 mode's half of what the right button and Escape mean;
        safe with nothing in hand, like :meth:`_stop_placing`. A floating
        paste lands too: every caller means "the gesture is over".
        """
        self._bg_hand.land()
        if self._bg_stroke is not None:
            # The stroke's feedback was painted straight into the picture;
            # the document never moved, so it says what to paint back.
            self._bg_stroke = None
            self._sync_background()
        if self._bg_placing is None:
            return
        self._bg_placing = None
        self._bg_tile_image = None
        self._placing_at = None
        self.level_tile_palette.disarm()
        self.view.set_hover_cursor(None)
        self._draw_marks()

    def _bg_clicked(self, pos: QPoint, modifiers: Qt.KeyboardModifier) -> None:
        # Any click lands the floating paste: what follows is a new gesture,
        # and the float's one step is no longer the one being refined.
        self._bg_hand.land()
        if modifiers & Qt.KeyboardModifier.AltModifier:
            self._bg_pick_up(pos)
            return
        if self._bg_placing is not None:
            self._bg_place(pos, modifiers)
            return
        if self._doc is None or not self._doc.layer2:
            return
        # A bare click selects the block under it, shift toggles -- the world
        # map's Layer 2 gestures. The selection is *blocks*, one instance,
        # even though the entry behind each repeats across the level: the
        # ants mark where the gesture works, not everywhere the pattern
        # shows. Shift toggles by the entry, so the selection can never hold
        # the same entry twice under two of its repeats.
        block = (pos.x() // BLOCK, pos.y() // BLOCK)
        rows = self._bg_rows
        entry = background_entry(*block, rows)
        if entry is None:
            # A row a stock background has not got: the cartridge draws it,
            # and nothing there is the user's.
            self._bg_select(frozenset())
            return
        if modifiers & Qt.KeyboardModifier.ShiftModifier:
            twins = {
                held
                for held in self._bg_selection
                if background_entry(*held, rows) == entry
            }
            self._bg_select(
                self._bg_selection - twins if twins else self._bg_selection | {block}
            )
        else:
            self._bg_select(frozenset({block}))

    def _bg_pick_up(self, pos: QPoint) -> None:
        """The eyedropper: arm the tile already at ``pos``."""
        if self._doc is None or not self._doc.layer2 or self._snapshot is None:
            return
        entry = background_entry(pos.x() // BLOCK, pos.y() // BLOCK, self._bg_rows)
        if entry is None:
            return
        self.level_tile_palette.pickup(
            BackgroundTile(self._bg_tile_at(self._doc, entry))
        )

    def _bg_place(self, pos: QPoint, modifiers: Qt.KeyboardModifier) -> None:
        """Put the armed tile into the pattern at ``pos``.

        Plain places once and shift keeps the tool, the record placement's
        convention -- and a drag paints instead, so a run does not need the
        modifier.
        """
        placing = self._bg_placing
        if placing is None or self._doc is None:
            return
        if not self._commit(
            self._bg_placed(self._doc, self._bg_changes(placing, pos)),
            self._bg_hand.mark(),
            label="Place Tile"
            if isinstance(placing, BackgroundTile)
            else "Place Tiles",
        ):
            return
        if not modifiers & Qt.KeyboardModifier.ShiftModifier:
            self._bg_stop_placing()

    def _bg_changes(
        self, placing: BackgroundTile | GridStamp, pos: QPoint
    ) -> dict[int, int]:
        """What the hand writes at ``pos``: one entry for a tile, the whole
        region for a grabbed stamp, its top-left block under the pointer --
        addressed in the pattern as it will be once the tiles land, so a
        stock background they make paged is addressed thirty-two rows deep."""
        column, row = pos.x() // BLOCK, pos.y() // BLOCK
        rows = self._bg_rows
        if self._doc is not None and self._bg_needs_paging(
            self._doc, self._bg_payload_tiles(placing)
        ):
            rows = self._doc.layer2_as_paged().background_rows
        if isinstance(placing, BackgroundTile):
            entry = background_entry(column, row, rows)
            return {} if entry is None else {entry: placing.number}
        changes: dict[int, int] = {}
        for dx, dy, leaf in placing.entries:
            assert isinstance(leaf, BackgroundTile)
            entry = background_entry(column + dx, row + dy, rows)
            if entry is not None:
                changes[entry] = leaf.number
        return changes

    def _bg_drag_begun(self, pos: QPoint, modifiers: Qt.KeyboardModifier) -> None:
        """A drag with a tile in hand paints; with nothing in hand, one begun
        on the selection **moves** it -- lifting it into a float first when it
        is not one yet -- and one begun anywhere else boxes a selection. The
        records' conventions, tile for tile: shift always boxes, so a box can
        still start from inside a selection."""
        if self._doc is None or not self._doc.layer2:
            return
        if self._bg_placing is not None:
            self._bg_stroke = self._doc
            self._bg_paint(pos)
            return
        block = (pos.x() // BLOCK, pos.y() // BLOCK)
        if (
            block in self._bg_selection
            and not modifiers & Qt.KeyboardModifier.ShiftModifier
        ):
            # Taking hold of the selection: a paste already floats, and a
            # settled selection is lifted into one -- its tiles come along
            # and the spots they leave stay blank while it is in the air.
            self._bg_hand.take(*block)
            return
        self._bg_hand.land()
        self._marquee = (pos, pos)
        self._bg_marquee_from = (
            self._bg_selection
            if modifiers & Qt.KeyboardModifier.ShiftModifier
            else frozenset()
        )
        self._bg_select(self._bg_marquee_from | self._bg_caught())

    def _bg_drag_moved(self, pos: QPoint) -> None:
        if self._bg_stroke is not None:
            self._bg_paint(pos)
            return
        if self._bg_hand.grab is not None:
            self._bg_float_hover(pos)
            return
        if self._marquee is None:
            return
        start = self._marquee[0]
        self._marquee = (start, self._bg_clamped(start, pos))
        self._bg_select(self._bg_marquee_from | self._bg_caught())

    def _bg_drag_ended(self, pos: QPoint) -> None:
        """The stroke commits whole: one undo step however far it ran --
        and a carried float lands its step the same way, rewritten in place
        rather than added to."""
        if self._bg_stroke is not None:
            self._bg_paint(pos)
            stroke, self._bg_stroke = self._bg_stroke, None
            # The feedback painted the picture already; the commit is what
            # makes it the document's answer, one step against the level the
            # stroke began on. A stroke that changed nothing commits nothing,
            # and the picture was never touched.
            self._commit(stroke, self._bg_hand.mark(), label="Paint Tiles")
            return
        if self._bg_hand.grab is not None:
            self._bg_float_hover(pos)
            self._bg_hand.settle()
            return
        if self._marquee is None:
            return
        self._bg_drag_moved(pos)
        self._marquee = None
        self._draw_marks()

    def _bg_clamped(self, start: QPoint, pos: QPoint) -> QPoint:
        """``pos`` held within one pattern's reach of ``start``, where a
        marquee or a grab began.

        The pattern repeats every 32 blocks across and every 32 down -- a
        stock background's last five rows being no entry at all -- so a box
        wider than that
        would wrap onto entries it already caught -- a selection overlapping
        itself, a grabbed region holding entries it already holds. Clamped in
        the box's own pixels, so what is drawn and what is caught stop growing
        together.
        """
        c0, r0 = start.x() // BLOCK, start.y() // BLOCK
        rows = BACKGROUND_PERIOD
        left = (c0 - BACKGROUND_COLUMNS + 1) * BLOCK
        top = (r0 - rows + 1) * BLOCK
        return QPoint(
            min(max(pos.x(), left), (c0 + BACKGROUND_COLUMNS) * BLOCK - 1),
            min(max(pos.y(), top), (r0 + rows) * BLOCK - 1),
        )

    def _bg_caught(self) -> frozenset[tuple[int, int]]:
        """Every block the marquee's box covers -- at most one pattern's
        worth, by :meth:`_bg_clamped`, so no entry twice."""
        box = self._marquee_rect()
        if box is None:
            return frozenset()
        return frozenset(
            (column, row)
            for column in range(box.left() // BLOCK, box.right() // BLOCK + 1)
            for row in range(box.top() // BLOCK, box.bottom() // BLOCK + 1)
        )

    def _bg_select(self, blocks: frozenset[tuple[int, int]]) -> None:
        """Hold ``blocks`` as the painting mode's selection, and keep the
        ants and the Edit rows in step -- `_select`'s twin for the pattern."""
        rows = self._bg_rows
        blocks = frozenset(
            block for block in blocks if background_entry(*block, rows) is not None
        )
        if blocks == self._bg_selection:
            return
        self._bg_selection = blocks
        self._draw_marks()
        self.sync_edit_actions()

    def _bg_selection_marks(self) -> list[Mark]:
        """The painting selection's ants: one instance, on the blocks the
        gesture named. The entry behind each block repeats across the level
        and an edit reaches every repeat -- the *picture* says so when one
        lands -- but ants on all of them would bury the level in dashes, so
        they mark where the gesture works."""
        if not self._painting or not self._bg_selection or self._shape is None:
            return []
        return cell_ants(
            [
                QRect(column * BLOCK, row * BLOCK, BLOCK, BLOCK)
                for column, row in sorted(self._bg_selection)
            ]
        )

    # -- the floating selection -----------------------------------------------
    #
    # The machinery is
    # :class:`~shiny_mushroom.tile_clipboard.FloatController`, shared with the
    # world map's; `_bg_hand` is the window's answers for it, above. What is
    # left here is what the gestures mean: which of them land a float, and
    # what the status bar says about one.

    def _bg_float_hover(self, pos: QPoint) -> None:
        """Show the carried float under the pointer."""
        self._bg_hand.hover(pos.x() // BLOCK, pos.y() // BLOCK)

    # -- the painting mode's clipboard ---------------------------------------
    #
    # Copy, cut, paste and delete over the held pattern entries, exactly as
    # the world map's Layer 2 tab has them, and through the same relative
    # geometry -- see :mod:`shiny_mushroom.tile_clipboard`. The window's Edit
    # rows land here while the mode is up, so Ctrl+C is one key whichever
    # part of the level it is copying.

    def _bg_copy(self) -> None:
        """Take a copy of the held blocks' entries, as values with relative
        geometry -- the blocks' own shape, so the copy pastes back looking
        the way it was taken."""
        doc = self._doc
        if doc is None or not doc.layer2 or not self._bg_selection:
            return
        rows = self._bg_rows
        self._bg_clipboard = TileClipboard(
            *relative(
                (column, row, self._bg_tile_at(doc, entry))
                for column, row in sorted(self._bg_selection)
                if (entry := background_entry(column, row, rows)) is not None
            )
        )
        self.sync_edit_actions()
        self.statusBar().showMessage(
            f"Copied {counted(len(self._bg_selection), 'tile')}", 3000
        )

    def _bg_cut(self) -> None:
        """Copy the held entries, then take them out -- in that order, as the
        records cut."""
        self._bg_copy()
        self._bg_delete()

    def _bg_delete(self) -> None:
        """Take the held entries out of the pattern: each goes to tile ``$00``,
        the same spelling of "nothing here" the world map's Layer 2 uses.

        Deleting a **floating** paste means the other thing: put back what
        was beneath. That is an undo of the paste's one step, not a blanking
        of the ground under it.
        """
        held = self._bg_hand.held
        if held is not None:
            if self._bg_hand.cancel() is FloatStep.LANDED:
                # Something else committed over the float's step, so nothing
                # was taken out and nothing is claimed.
                return
            self.statusBar().showMessage(
                f"Deleted {counted(len(held.holes), 'tile')}"
                if held.holes
                else "Removed the floating paste",
                3000,
            )
            return
        if self._doc is None or not self._bg_selection:
            return
        gone = len(self._bg_selection)
        rows = self._bg_rows
        entries = {
            entry
            for block in self._bg_selection
            if (entry := background_entry(*block, rows)) is not None
        }
        # Undoing the deletion brings the tiles back held, which is where the
        # gesture started.
        if self._commit(
            self._doc.layer2_placed(dict.fromkeys(entries, 0)),
            self._bg_hand.mark(),
            label=DELETE_LABEL,
        ):
            self.statusBar().showMessage(f"Deleted {counted(gone, 'tile')}", 3000)
        self._bg_select(frozenset())

    def _bg_paste(self) -> None:
        """Land the clipboard under the pointer -- or centred on the
        viewport, where the user is looking -- and leave it **floating**:
        committed, but still the one edit a drag may move.

        Putting down the armed tile is for the same gesture: a drag paints
        while one is in hand, so a float pasted under it could never be
        grabbed.

        The anchor is clamped so the whole copy sits on the level: the
        pattern behind it wraps every 32 columns, so a copy allowed to hang
        past an edge would wrap onto itself.
        """
        held = self._bg_clipboard
        if held is None or self._doc is None or not self._background_editable():
            return
        self._bg_stop_placing()  # lands a second paste's float too
        assert self._shape is not None
        if self._pointing_at is not None:
            at = self._pointing_at
        else:
            middle = self.view.looking_at
            at = centred(held.entries, (middle.x() // BLOCK, middle.y() // BLOCK))
        anchor = clamped(held.entries, at, self._shape.columns, self._shape.rows)
        base = self._doc
        tiles = [value for _dx, _dy, value in held.entries]
        if self._bg_needs_paging(base, tiles) and self._bg_pageable() is None:
            rows = base.layer2_as_paged().background_rows
        else:
            rows = self._bg_rows
        placed = landing(
            held.entries,
            anchor,
            lambda column, row: background_entry(column, row, rows),
        )
        doc = self._bg_placed(base, placed)
        blocks = self._bg_hand.covering(held.entries, anchor)
        # What the paste was made from is the clipboard, so that is what an
        # undo of it gives back: the copy, floating here again.
        mark = SelectionMark(blocks, held.entries, anchor)
        if doc is not base and not self._commit(doc, mark, label=PASTE_LABEL):
            return
        self._bg_hand.carry(base, held.entries, anchor, mark)
        self._bg_select(blocks)
        self.statusBar().showMessage(
            f"Pasted {counted(len(placed), 'tile')} -- drag to move, "
            "click away to set down",
            3000,
        )

    def _bg_paint(self, pos: QPoint) -> None:
        """Apply the armed tile at ``pos`` to the working stroke, painting
        the changed blocks as immediate feedback -- the document moves only
        when the stroke commits."""
        placing = self._bg_placing
        if placing is None or self._bg_stroke is None:
            return
        painted = self._bg_placed(self._bg_stroke, self._bg_changes(placing, pos))
        if painted is self._bg_stroke:
            return
        self._bg_stroke = painted
        self._show_background(painted)

    def _bg_track(self, pos: QPoint) -> None:
        """Follow the pointer with the tile's ghost while one is in hand,
        painting under it where a stroke is down: :meth:`_track_placement`'s
        twin for the painting mode, over the same :meth:`_move_ghost`."""
        if self._bg_placing is None:
            return
        if self._move_ghost(pos) and self._bg_stroke is not None:
            self._bg_paint(pos)

    def _sync_background(self) -> None:
        """Bring the picture's background in step with the document's.

        The one reconciliation point: a commit, an undo and a stroke rollback
        all land here, and a picture already in step costs nothing.
        """
        if self._snapshot is None or self._doc is None or not self._doc.layer2:
            return
        if not self._snapshot.layer2_background:
            return
        self._show_background(self._doc)

    def _show_background(self, doc: Level) -> None:
        """Paint the picture as it looks with ``doc``'s background behind
        it -- stock or paged, whose planes the snapshot takes whole.

        A patch of the changed blocks' every repeat -- `changed_blocks` fans
        one pattern entry out across the level -- and a full render only when
        it says the whole picture moved, which is :meth:`_redraw_over`'s
        whole job. Nothing is drawn at all before the level's first render:
        there is no picture yet for the pattern to be behind.
        """
        previous = self._snapshot
        if previous is None:
            return
        high = doc.layer2_high or previous.layer2_high
        if (previous.layer2_low, previous.layer2_high) == (doc.layer2, high):
            return
        self._snapshot = replace(previous, layer2_low=doc.layer2, layer2_high=high)
        if not self._picture.drawn:
            return
        self._redraw_over(previous)

    def _bg_right_clicked(self, image: QPoint | None) -> None:
        """The painting half: every block holds a tile, so only a press off
        the picture -- or a level with no pattern -- finds nothing."""
        if (
            image is None
            or self._doc is None
            or not self._doc.layer2
            or self._snapshot is None
        ):
            self._stop_all_placing()
            return
        self._bg_pick_up(image)

    def _bg_right_drag_begun(self, pos: QPoint) -> None:
        if self._doc is None or not self._doc.layer2 or self._snapshot is None:
            return
        self._bg_grab = (pos, pos)
        self._draw_marks()

    def _bg_right_drag_moved(self, pos: QPoint) -> None:
        if self._bg_grab is None:
            return
        start = self._bg_grab[0]
        self._bg_grab = (start, self._bg_clamped(start, pos))
        self._draw_marks()

    def _bg_right_drag_ended(self, pos: QPoint) -> None:
        if self._bg_grab is None:
            return
        start, _ = self._bg_grab
        box = box_between(start, self._bg_clamped(start, pos))
        self._bg_grab = None
        self._draw_marks()
        assert self._doc is not None and self._snapshot is not None
        doc, rows = self._doc, self._bg_rows

        def payload_at(column: int, row: int) -> object | None:
            # The pattern repeats, so every spot the box covers holds one but
            # the rows a stock background has not got.
            entry = background_entry(column, row, rows)
            if entry is None:
                return None
            return BackgroundTile(self._bg_tile_at(doc, entry))

        grab_stamp(
            box, BLOCK, payload_at, self._bg_pick_up, self.level_tile_palette.arm
        )

    # -- a paged background ---------------------------------------------------
    #
    # A stock background's stored stream says low bytes alone, so it draws
    # from one page; a paged background names every tile's page. A stock
    # background painted with a tile off its page becomes a paged one -- the
    # level's own, in its added file's container, which every other level
    # reading the stock one goes on reading.

    @property
    def _bg_rows(self) -> int:
        """Rows in each half of the pattern on the canvas: the document's --
        thirty-two paged, twenty-seven stock."""
        doc = self._doc
        if doc is not None and doc.layer2:
            return doc.background_rows
        if self._snapshot is not None:
            return self._snapshot.background_rows
        return BACKGROUND_ROWS

    def _bg_stock_page(self) -> int:
        """A stock background's page less ``$80``, 0 or 1, as the capture
        says it (:func:`~shiny_mushroom.level.background_page`)."""
        if self._snapshot is None:
            return 0
        return background_tiles(self._snapshot).start >> 8

    def _bg_tile_at(self, doc: Level, index: int) -> int:
        """The background tile at pattern entry ``index`` of ``doc`` --
        numbered as the tilemap holds it, its page less ``$80`` high."""
        if doc.paged_background:
            return doc.layer2_tile(index)
        return self._bg_stock_page() << 8 | doc.layer2[index]

    @staticmethod
    def _bg_payload_tiles(payload: BackgroundTile | GridStamp) -> list[int]:
        """Every tile ``payload`` would place."""
        if isinstance(payload, BackgroundTile):
            return [payload.number]
        return [
            leaf.number
            for _dx, _dy, leaf in payload.entries
            if isinstance(leaf, BackgroundTile)
        ]

    def _bg_needs_paging(self, doc: Level, tiles: Iterable[int]) -> bool:
        """Whether ``tiles`` landing on ``doc``'s background make it paged:
        a stock background and a tile off its one page."""
        if not doc.layer2 or doc.paged_background:
            return False
        page = self._bg_stock_page()
        return any(tile >> 8 != page for tile in tiles)

    def _bg_pageable(self) -> str | None:
        """Why this level's stock background cannot become a paged
        background of its own, or ``None`` where it can: it needs an added
        level file to live in (:meth:`~shiny_mushroom.project.Project
        .paged_background_home`) and the Custom tiles feature to be drawn --
        :data:`NEEDS_FEATURE` where that is all it lacks."""
        project, level = self._project, self._level
        if project is None or level is None:
            return "Open a project to give a level a background of its own."
        try:
            home = project.paged_background_home(level)
        except (Layer2TableError, ProjectError, OSError):
            home = None
        if home is None:
            return (
                f"Level {hexnum(level, 3)}'s background is a stock one, drawn "
                "from one page: only an added level file can hold a background "
                "of its own, which may draw from any background page."
            )
        if CUSTOM_TILES_FEATURE not in features_wanted(project):
            return NEEDS_FEATURE
        return None

    def _bg_may_page(self, tiles: Iterable[int]) -> bool:
        """Whether ``tiles`` may be put in hand for this level's background:
        always for a paged one, or tiles on a stock one's page; otherwise
        where the level can be given a paged background -- the Custom tiles
        feature offered where that is all it lacks, and the reason said
        where it is not."""
        doc = self._doc
        if doc is None or not self._bg_needs_paging(doc, tiles):
            return True
        why = self._bg_pageable()
        if why is None:
            return True
        if why == NEEDS_FEATURE:
            self._want_feature(CUSTOM_TILES_FEATURE)
            return False
        self.statusBar().showMessage(why, 8000)
        return False

    def _bg_placed(self, doc: Level, changes: dict[int, int]) -> Level:
        """``doc`` with ``changes`` placed -- made a paged background first
        where its tiles need one and the level can take one, saying so; a
        stock background that cannot keeps their low bytes."""
        if self._bg_needs_paging(doc, changes.values()) and self._bg_pageable() is None:
            doc = doc.layer2_as_paged()
            self._bg_say_own()
        return doc.layer2_placed(changes)

    def _bg_say_own(self) -> None:
        """Say that the level's background has just become its own."""
        if self._level is None:
            return
        others = 0
        if self._rom is not None and self._addressable:
            others = levels_sharing_layer2(
                self._rom, self._level, where=self._addresses
            )
        sharing = (
            f"; the {counted(others, 'other level')} sharing the stock one keep it"
            if others
            else ""
        )
        self.statusBar().showMessage(
            f"Level {hexnum(self._level, 3)}'s background is now its own, drawn "
            f"from any background page{sharing}",
            8000,
        )

    def _background_to_save(self) -> BackgroundSave | None | object:
        """The Layer 2 background part of a save, if this save carries one.

        ``None`` for the common case -- no background, or one that already
        matches what the project holds. A paged background -- or a stock one
        the project already gives the level as its own -- is filed in its
        added file's container (:meth:`~shiny_mushroom.project.Project
        .paged_background_home`). :data:`NOWHERE_TO_FILE` when a stock
        background *is* edited but cannot be filed: the cartridge's streams
        match none of the project's background files, so there is no name to
        save the edit under, and saving the rest silently would drop it.
        """
        if (
            self._project is None
            or self._doc is None
            or not self._doc.layer2
            or self._snapshot is None
            or not self._snapshot.layer2_background
            or self._level is None
        ):
            return None
        doc = self._doc
        edited = self._history is not None and (
            (doc.layer2, doc.layer2_high)
            != (self._history.baseline.layer2, self._history.baseline.layer2_high)
        )
        try:
            own = (
                self._project.layer2_table()
                .entry(self._level)
                .label.startswith(ADDED_BACKGROUND_PREFIX)
            )
        except (Layer2TableError, ProjectError, OSError, IndexError):
            own = False
        if doc.paged_background or own:
            return self._paged_background_to_save(doc, edited, own)
        key = None
        if self._rom is not None and self._addressable:
            base = layer2_background_start(
                self._rom, self._level, where=self._addresses
            )
            if base is not None and not layer2_is_paged(
                self._rom, self._level, where=self._addresses
            ):
                try:
                    key = self._project.background_key(self._rom, base)
                except (ProjectError, OSError):
                    key = None
        if key is None:
            if edited:
                self._alert(
                    "The Layer 2 background matches none of the project's "
                    "background files, so its edit has nowhere to go.",
                    detail="The cartridge's Layer 2 streams are not the "
                    "project base's -- a hack rearranged bank $0C. The "
                    "level's own streams were not saved either.",
                )
                return NOWHERE_TO_FILE
            return None
        try:
            # The pattern alone: a shipped file can carry one junk byte past
            # it, which is not a difference worth a save.
            if self._project.raw(key)[: len(doc.layer2)] == doc.layer2:
                return None
        except (ProjectError, OSError):
            pass
        return BackgroundSave(stock=(key, doc.layer2))

    def _paged_background_to_save(
        self, doc: Level, edited: bool, own: bool
    ) -> BackgroundSave | None | object:
        """:meth:`_background_to_save` for a paged background: its added
        file and tiles, ``None`` where the project already holds them under
        the level's entry (``own``), and
        :data:`NOWHERE_TO_FILE` where an edited one has no file to go in."""
        assert self._project is not None and self._level is not None
        try:
            home = self._project.paged_background_home(self._level)
        except (Layer2TableError, ProjectError, OSError):
            home = None
        if home is None:
            if not edited:
                return None
            self._alert(
                "The Layer 2 background has no level file to be saved in.",
                detail=f"A background drawn from any page lives in an added "
                f"level file, and level {hexnum(self._level, 3)}'s Layer 2 "
                "entry names none. The level's own streams were not saved "
                "either.",
            )
            return NOWHERE_TO_FILE
        tiles = doc.layer2_as_paged().background_tiles()
        try:
            held = self._project.added_background(home)
        except (ProjectError, OSError):
            held = None
        if own and held is not None and held == paged_background(tiles):
            return None
        return BackgroundSave(paged=(home, tiles))
