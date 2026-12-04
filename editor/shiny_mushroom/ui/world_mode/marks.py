"""Everything drawn over the picture, read off the state the mode holds.

The map's overlays, in the canvas's own vector key: the focus wash and the
framed submap's border mask, the tile marks that say what the walker does with
a tile, the sprite markers, the test-run marks, the transfers' outlined
triggers and where a selected one leads, the event tables' slot marks, the
selection's ants, the marquee, the grab, and the ghost of whatever is in hand.
:meth:`Marks._marks` is the one list the canvas is handed, in the order the
marks stack; everything else here is one mark's geometry or colour.

A mixin of :class:`~shiny_mushroom.ui.overworld_mode.OverworldMode`, on the
terms :mod:`shiny_mushroom.ui.world_mode` sets: no state of its own -- it reads
the mode's and paints.
"""

from __future__ import annotations

from PySide6.QtCore import QRect
from PySide6.QtGui import QColor, QImage

from shiny_mushroom.level_geometry import BLOCK, TILE
from shiny_mushroom.overworld_events import stamp_uses
from shiny_mushroom.overworld_geometry import (
    DEFAULT_SPAWN,
    LAYER2_SIDE,
    NO_EVENT,
    WALK_VECTORS,
    TileFunction,
    cell_at,
    path_step,
    spawn_cell,
    stacked_tile,
    submap_screen,
    submap_window,
    tile_function,
)
from shiny_mushroom.overworld_regions import exit_links, warp_links
from shiny_mushroom.tile_clipboard import (
    GridStamp,
)
from shiny_mushroom.ui.canvas import (
    SCREEN_LINE_COLOR,
    SCREEN_NOTE_COLOR,
    Mark,
)
from shiny_mushroom.ui.gestures import (
    block_center,
    box_between,
    snapped_box,
)
from shiny_mushroom.ui.marks import (
    MARQUEE_COLOR,
    NO_LINE,
    PLACING_COLOR,
    SELECTION_LINE,
    ants,
    cell_ants,
    ghost,
)
from shiny_mushroom.ui.overworld_events import (
    DESTROY_LABEL_COLOR,
    DESTROY_MARK_COLOR,
    RECORD_OUTLINE_INSET,
    SILENT_LABEL_COLOR,
    SILENT_MARK_COLOR,
    SUBS_LABEL_COLOR,
    SUBS_MARK_COLOR,
    DestroyDrag,
    SilentDrag,
    SubsDrag,
)
from shiny_mushroom.ui.overworld_sprites import (
    EMPTY_OPACITY,
    SpriteDrag,
    glyph_image,
)
from shiny_mushroom.ui.overworld_transfers import (
    TransferDrag,
    TransferMarker,
)
from shiny_mushroom.ui.tile_palette import (
    Layer1Tile,
    PlacementPick,
    SilentPick,
    SpritePick,
)
from shiny_mushroom.ui.world_marks import (
    EXIT_MARK_COLOR,
    MARK_LINE_WIDTH,
    MARK_UNDER_WIDTH,
    WARP_MARK_COLOR,
    WARP_WEDGE,
    path_hue,
)
from shiny_mushroom.ui.world_mode.kinds import (
    BOXED_KINDS,
    MARKED_KINDS,
    TRANSFER_KINDS,
    Kind,
    kind_of,
)
from shiny_mushroom.ui.world_mode.records import PlacementDrag, tile_box

# The test-run marks, in the ants' two-line treatment -- black underneath so
# they survive any artwork, and a hue on top that neither the selection nor
# the marquee nor the ghost uses. Amber says "this level is already beaten";
# the warmer orange says "both exits are". Green says "the run starts here",
# and is only the fallback: where the capture answered the player's own
# figure, that figure standing on the cell is the mark.
SPAWN_MARK_COLOR = QColor(0x30, 0xE0, 0x50)


COMPLETED_MARK_COLOR = QColor(0xFF, 0xC8, 0x28)


SECRET_MARK_COLOR = QColor(0xFF, 0x70, 0x20)


# The radius of the ring a transfer's connector ends in, in image pixels: a
# quarter of a block, so the circle is half a cell across and sits inside the
# landing cell rather than over its neighbours. The line's own endcap, not a
# second mark beside it -- see `OverworldMode._connector`.
LANDING_CAP = BLOCK / 4


#: The wash over what a framed submap's border hides: the parts of the
#: console screen the Layer 3 border covers, dimmed rather than blanked so
#: the map stays readable underneath while clearly not part of the view.
BORDER_MASK_COLOR = QColor(0x00, 0x00, 0x00, 0x96)


_washes: dict[int, QImage] = {}


def _wash_tile(color: QColor) -> QImage:
    """A wash's image: one translucent pixel, stretched over each strip it
    covers -- an overlay is a rectangle and a picture, and this is the
    smallest picture that fills one.

    Cached per colour, and the cache is what the marks are told apart by:
    every overlay of one wash carries the same image object, which is how a
    reader -- and a test -- says which wash a mark is.
    """
    tile = _washes.get(color.rgba())
    if tile is None:
        tile = QImage(1, 1, QImage.Format.Format_ARGB32)
        tile.fill(color.rgba())
        _washes[color.rgba()] = tile
    return tile


def border_mask() -> QImage:
    """The mask over what a framed submap's border hides."""
    return _wash_tile(BORDER_MASK_COLOR)


#: The wash over everything a focused event does not touch -- the events
#: view's "this event only" dimming, a shade deeper than the border mask so
#: the event's own tiles stand out plainly against the rest of the map.
FOCUS_DIM_COLOR = QColor(0x00, 0x00, 0x00, 0xA8)


def focus_dim() -> QImage:
    """The wash over the map the focused event leaves alone."""
    return _wash_tile(FOCUS_DIM_COLOR)


#: The tint over a focused event's conditional targets that miss -- the
#: substitution or destroy cell whose tile fails the condition. Lit like
#: the event's own tiles (the event names the cell), red because running
#: the event here would change nothing.
FOCUS_MISS_COLOR = QColor(0xD0, 0x28, 0x28, 0x66)


def focus_miss() -> QImage:
    """The tint over a focused event's conditional targets that miss."""
    return _wash_tile(FOCUS_MISS_COLOR)


def focus_strips(tiles: frozenset[int]) -> list[QRect]:
    """The rects covering every 8x8 tile **not** in ``tiles``: full-width
    bands over tile rows the event leaves alone, merged down the page, and
    the runs between a row's kept tiles -- a handful of stretched washes
    rather than thousands of tile-sized ones. Tile-grained because sheet
    blocks land on the 8x8 grid: a 16x16 wash would leave a halo of
    untouched tiles lit around every unaligned sheet block."""
    kept_rows: dict[int, list[int]] = {}
    for index in tiles:
        tx, ty = stacked_tile(index)
        kept_rows.setdefault(ty, []).append(tx)
    width, height = LAYER2_SIDE, 2 * LAYER2_SIDE
    strips: list[QRect] = []
    band: int | None = None
    for y in range(height):
        kept = sorted(kept_rows.get(y, ()))
        if not kept:
            band = y if band is None else band
            continue
        if band is not None:
            strips.append(QRect(0, band * TILE, width * TILE, (y - band) * TILE))
            band = None
        cursor = 0
        for x in kept:
            if x > cursor:
                strips.append(QRect(cursor * TILE, y * TILE, (x - cursor) * TILE, TILE))
            cursor = x + 1
        if cursor < width:
            strips.append(QRect(cursor * TILE, y * TILE, (width - cursor) * TILE, TILE))
    if band is not None:
        strips.append(QRect(0, band * TILE, width * TILE, (height - band) * TILE))
    return strips


def border_strips(screen: QRect, window: QRect) -> list[QRect]:
    """The four rects of ``screen`` outside ``window`` -- what the border
    covers, as strips the mask can be stretched over."""
    strips = [
        QRect(
            screen.x(),
            screen.y(),
            screen.width(),
            window.y() - screen.y(),
        ),
        QRect(
            screen.x(),
            window.y() + window.height(),
            screen.width(),
            screen.y() + screen.height() - window.y() - window.height(),
        ),
        QRect(
            screen.x(),
            window.y(),
            window.x() - screen.x(),
            window.height(),
        ),
        QRect(
            window.x() + window.width(),
            window.y(),
            screen.x() + screen.width() - window.x() - window.width(),
            window.height(),
        ),
    ]
    return [strip for strip in strips if strip.width() > 0 and strip.height() > 0]


# The tile marks: what a Layer 1 tile does under the walker, drawn in the
# overlays' own vector key -- thin fixed-weight strokes over a black
# understroke, the ants' two-line survivability worn by lines instead of
# boxes. A level tile's walk-off directions are small arrows at the cell's
# edges: white for the regular exit, and the secret exit in the test-run
# marks' orange, because that hue already means "the secret exit" here.
WALK_CLEAR_COLOR = QColor(0xFF, 0xFF, 0xFF)


WALK_SECRET_COLOR = SECRET_MARK_COLOR


# The path hues, the warp wedge's magenta and the two stroke weights are the
# tile palette's as well, so they live in `world_marks` -- one key, worn here
# over the map and there over the thumbnails.

# A level cell carries two readouts, and they are told apart by corner and by
# colour rather than by being read. The **level number** is the identity of the
# thing -- what every other part of the editor calls it, and what a reader is
# looking for when they scan the map -- so it takes the top-left corner a screen
# number takes, in the screen notes' orange. The **event** its clear fires is a
# fact about the cell rather than its name, so it sits in the opposite corner in
# a quiet grey, present for whoever is tracing the event chain and out of the way
# of everyone else.
LEVEL_LABEL_COLOR = SCREEN_NOTE_COLOR


EVENT_LABEL_COLOR = QColor(0x50, 0x50, 0x50, 0xD6)


class Marks:
    """:class:`~shiny_mushroom.ui.overworld_mode.OverworldMode`'s overlays:
    everything drawn over the picture."""

    def _keyed_marks(self, kind: Kind) -> list[tuple[int, QRect]]:
        """Every record mark of ``kind`` on the picture as ``(key, rect)``,
        a drag's spot standing in for its record: every copy of a sprite
        slot, a transfer's trigger cell -- the cell the entry names, not the
        one it lands on, which wears the ring -- an event table's slot
        footprint."""
        if kind is Kind.SPRITES:
            markers = self._visible_markers(self._drag_as(SpriteDrag))
            return [(marker.sprite.slot, marker.rect) for marker in markers]
        if kind in TRANSFER_KINDS:
            markers = self._transfer_markers(kind, self._drag_as(TransferDrag))
            return [(marker.entry, marker.rect) for marker in markers]
        if kind is Kind.SILENT:
            markers = self._silent_markers(self._drag_as(SilentDrag))
            return [(marker.slot, marker.rect) for marker in markers]
        if kind is Kind.DESTROY:
            markers = self._destroy_markers(self._drag_as(DestroyDrag))
            return [(marker.slot, marker.rect) for marker in markers]
        markers = self._subs_markers(self._drag_as(SubsDrag))
        return [(marker.event, marker.rect) for marker in markers]

    def _selection_rects(self) -> tuple[QRect, ...]:
        if self.selection.kind in MARKED_KINDS:
            # The ants ride the records' own marks, drag included.
            return tuple(
                rect
                for key, rect in self._keyed_marks(self.selection.kind)
                if key in self.selection.keys
            )
        if self.selection.kind is Kind.WORDS:
            return tuple(
                self._tile_rect(index) for index in sorted(self.selection.keys)
            )
        if self.selection.kind is Kind.STAMPS:
            held = self._held_placements()
            if held:
                # The gesture named placements: the ants ride their own
                # footprints, not the block's other uses -- and the silent
                # slots a box caught beside them.
                return tuple(self._placement_rect(*at) for at in sorted(held)) + tuple(
                    marker.rect
                    for marker in self._silent_markers()
                    if marker.slot in self._silent_hits
                )
            # A sheet byte is selected everywhere it is used: the ants are
            # honest about what an edit to it will repaint.
            uses = stamp_uses(self._placements_shot(), self._shown_events())
            return tuple(
                self._tile_rect(index)
                for offset in sorted(self.selection.keys)
                for index in uses.get(offset, ())
            )
        return tuple(
            QRect(x * BLOCK, y * BLOCK, BLOCK, BLOCK)
            for x, y in sorted(cell_at(index) for index in self.selection.keys)
        )

    def _placement_rect(self, event: int, entry: int) -> QRect:
        """Where one entry-table row's block sits on the map."""
        side, tx, ty = self._placement_spot(self.document, event, entry)
        return tile_box(tx, ty, side)

    @staticmethod
    def _tile_rect(index: int) -> QRect:
        return tile_box(*stacked_tile(index))

    def _marks(self) -> list[Mark]:
        marks: list[Mark] = []
        # The focus wash first, directly over the picture: everything the
        # focused event does not touch dims, and every mark -- the frame,
        # the tile marks, the ants -- stays at full strength on top.
        if self._picture.showing_events and self._focus_event is not None:
            # A missed conditional target stays lit -- the event names the
            # cell -- so it is kept out of the dim and tinted red instead:
            # running the event here would change nothing.
            kept = frozenset(self._focus_tiles) | frozenset(self._focus_missed)
            for strip in focus_strips(kept):
                marks.append(Mark(strip, NO_LINE, image=focus_dim()))
            for index in self._focus_missed:
                marks.append(Mark(self._tile_rect(index), NO_LINE, image=focus_miss()))
        # The frame next, under every mark. The main map's is its page's
        # box in the screen grid's treatment. A submap's camera is fixed on
        # one console screen, and the Layer 3 border covers most of that
        # screen's edges -- so its frame is the strips the border covers,
        # washed out, and the window they leave open is the frame's only
        # edge: no box of its own, so the mark never reads as a selection.
        # The mask is unclamped: a strip hanging past the page still says
        # "the console shows border here", wherever it falls on the picture.
        if self._show_frame:
            if self._submap:
                screen = QRect(*submap_screen(self._submap))
                window = QRect(*submap_window(self._submap))
                for strip in border_strips(screen, window):
                    marks.append(Mark(strip, NO_LINE, image=border_mask()))
            else:
                marks.append(Mark(self._region, SCREEN_LINE_COLOR))
        # The tile marks next, still scenery: how the paths connect.
        if self._show_tile_marks:
            marks += self._tile_marks()
        # The sprite markers, so the selection ants and the placing
        # ghost draw over them. Every shown slot, dimmed where empty.
        for marker in self._visible_markers(self._drag_as(SpriteDrag)):
            marks.append(
                Mark(
                    marker.rect,
                    NO_LINE,
                    image=self._marker_image(
                        marker.sprite.sprite_id, main_half=not marker.submap_half
                    )
                    if marker.sprite.sprite_id
                    else glyph_image(0),
                    opacity=1.0 if marker.sprite.sprite_id else EMPTY_OPACITY,
                )
            )
        # The test-run marks, under the selection so its ants stay on top:
        # amber for a completed level, orange for one beaten both ways, and
        # the spawn marker last of the three, over any mark it shares a cell
        # with. The marker is the player's own captured figure standing where
        # the run starts -- the game's default spawn until R moves it,
        # exactly the level marker's contract -- and a capture that
        # answered no figure keeps the green box, then only for a moved spawn:
        # the default needs no box saying where it already is.
        for index, secret in sorted(self.completed.items()):
            marks += self._test_mark(
                index, SECRET_MARK_COLOR if secret else COMPLETED_MARK_COLOR
            )
        if self._player_image is not None:
            image, corner = self._player_image
            x, y = (
                cell_at(self.test_spawn)
                if self.test_spawn is not None
                else spawn_cell(DEFAULT_SPAWN)
            )
            # Anchored at the node's center pixel, the position the game's
            # own position words hold for a player standing on a cell -- the
            # captured tiles carry their offsets from exactly that point.
            box = QRect(block_center(x, y) + corner, image.size())
            marks.append(Mark(box, NO_LINE, image=image))
        elif self.test_spawn is not None:
            marks += self._test_mark(self.test_spawn, SPAWN_MARK_COLOR)
        # The warp and path-exit triggers and where each of them leads,
        # while the transfers are what is being edited -- under the ants,
        # which mark the one selected entry on top of them.
        marks += self._transfer_marks()
        # The other event tables' records, while the stamps are -- each in
        # its own key, so the kinds of event work are told apart at a glance
        # on the one picture that shows them all. Drawn in the reverse of
        # the order a click resolves them, so the mark on top is the one a
        # click there selects.
        marks += self._subs_marks()
        marks += self._destroy_marks()
        marks += self._silent_marks()
        # Where a selected warp or exit cell leads, under the ants.
        marks += self._connector_marks()
        marks += self._ant_marks()
        marks += self._marquee_marks()
        marks += self._grab_marks()
        if self._placing is not None and self._placing_at is not None:
            if isinstance(self._placing, SpritePick):
                x, y = self._placing_at
                box = self._sprite_boxes.get(
                    self._placing.sprite_id, QRect(0, 0, BLOCK, BLOCK)
                ).translated(x, y)
            elif isinstance(self._placing, Layer1Tile):
                x, y = cell_at(self._placing_at)
                box = QRect(x * BLOCK, y * BLOCK, BLOCK, BLOCK)
            elif isinstance(self._placing, PlacementPick):
                box = tile_box(*self._placing_at, self._placing.side)
            elif isinstance(self._placing, SilentPick):
                if self._placing.stamped:
                    box = tile_box(*self._placing_at, self._placing.side)
                else:
                    x, y = cell_at(self._placing_at)
                    box = QRect(x * BLOCK, y * BLOCK, BLOCK, BLOCK)
            elif isinstance(self._placing, GridStamp):
                stamp = self._placing
                if isinstance(stamp.leaf, Layer1Tile):
                    x, y = cell_at(self._placing_at)
                    box = QRect(
                        x * BLOCK,
                        y * BLOCK,
                        stamp.width * BLOCK,
                        stamp.height * BLOCK,
                    )
                else:
                    tx, ty = stacked_tile(self._placing_at)
                    box = QRect(
                        tx * TILE, ty * TILE, stamp.width * TILE, stamp.height * TILE
                    )
            else:
                box = self._tile_rect(self._placing_at)
            marks += ghost(box, self._placing_image)
        placement_drag = self._drag_as(PlacementDrag)
        if placement_drag is not None:
            # The block's footprint at the pointer, in the placing treatment:
            # the move lands where the outline sits.
            marks += ants(placement_drag.rect, PLACING_COLOR)
        return marks

    def _marquee_marks(self) -> list[Mark]:
        """The box being swept, where its kind is one that draws one -- see
        :data:`BOXED_KINDS`. Nothing at all otherwise, drag or no drag."""
        if self._marquee is None or self._marquee_kind not in BOXED_KINDS:
            return []
        return ants(box_between(*self._marquee), MARQUEE_COLOR)

    def _grab_marks(self) -> list[Mark]:
        """The region a right drag is grabbing, in the placing treatment
        rather than the marquee's: what it sweeps becomes a tool, not a
        selection."""
        kind = self._grab_kind()
        if self._stamp_grab is None or kind is None:
            return []
        # Whole cells of the grid being grabbed, as its selection is drawn.
        return ants(snapped_box(*self._stamp_grab, self._side_of(kind)), PLACING_COLOR)

    def _ant_marks(self) -> list[Mark]:
        """The selection's marching ants: one bounding stroke carrying every
        held spot's own box, in whichever grid the kind counts in."""
        if not self.selection:
            return []
        cells = self._selection_rects()
        return cell_ants(cells) if cells else []

    def _tile_marks(self) -> list[Mark]:
        """One mark per functional tile: what the walker does with it.

        A path tile draws its own step vector -- the game's, so a diagonal
        path reads as a diagonal -- hued by function, and in the exit teal
        where stepping onto it leaves the map. A warp tile wears the tile
        palette's own magenta wedge in its top-right corner -- the one mark
        drawn the same shape in both keys, since it has no number to be said
        with -- clear of the two labels a level cell carries on its left. A
        numbered level tile wears an arrow per exit at the edge its clear
        walks off, the secret exit's only where it differs -- the table
        carries a value either way, and a second arrow repeating the first
        would be noise on every level without a secret exit -- and its
        clear's event number as a label, for the levels that fire one. A level
        cell also wears its **level number** in its top-left corner, and its
        event in the opposite one -- name and consequence, told apart by corner
        and colour rather than by being read. The functions
        read the **shown** tilemap, so the events view marks the paths the
        replay reveals; the arrows stay the document's, as the translevels
        do.
        """
        walk_table = self.document.directions or (
            self._snapshot.level_directions if self._snapshot else b""
        )
        translevels = self.document.translevels
        marks: list[Mark] = []
        for index, tile in enumerate(self.shown_tiles):
            function = tile_function(tile)
            if function is TileFunction.NONE:
                continue
            x, y = cell_at(index)
            left, top = x * BLOCK, y * BLOCK
            hue = path_hue(tile)
            if hue is not None:
                step = path_step(tile)
                assert step is not None
                box = QRect(left, top, BLOCK, BLOCK)
                marks += self._two_stroke(box, hue, line=step)
                continue
            if function in (TileFunction.STAR_WARP, TileFunction.PIPE_WARP):
                marks.append(
                    Mark(
                        QRect(left, top, BLOCK, BLOCK),
                        WARP_MARK_COLOR,
                        wedge=BLOCK * WARP_WEDGE,
                    )
                )
            translevel = translevels[index]
            # What the level is called, in the corner a screen number takes.
            # Its *level* number rather than the translevel the tables are
            # indexed by: that is what the level list, the title bar and every
            # dialog name it, and a submap cell's two numbers differ.
            level = self.document.level_of(translevel, bool(index & 0x400))
            if level is not None:
                marks.append(
                    Mark(
                        QRect(left, top, BLOCK, BLOCK),
                        LEVEL_LABEL_COLOR,
                        label=f"{level:03X}",
                    )
                )
            if translevel and translevel < len(walk_table):
                byte = walk_table[translevel]
                regular, secret = (byte >> 6) & 3, (byte >> 4) & 3
                marks += self._two_stroke(
                    self._arrow_box(left, top, regular),
                    WALK_CLEAR_COLOR,
                    arrow=WALK_VECTORS[regular],
                )
                if secret != regular:
                    marks += self._two_stroke(
                        self._arrow_box(left, top, secret),
                        WALK_SECRET_COLOR,
                        arrow=WALK_VECTORS[secret],
                    )
            # The event the level's clear fires, in the far corner from the
            # level number so the two never collide. Indexed by the translevel
            # the scan just handed out, so an edit that renumbers the levels
            # moves every label with them on the next refresh.
            events = self._level_events_table()
            if translevel and translevel < len(events):
                event = events[translevel]
                if event != NO_EVENT:
                    marks.append(
                        Mark(
                            QRect(left, top, BLOCK, BLOCK),
                            EVENT_LABEL_COLOR,
                            label=f"{event:02X}",
                            label_bottom=True,
                        )
                    )
        return marks

    def _transfer_marks(self) -> list[Mark]:
        """Every warp and path-exit entry, while the transfers are the layer
        being edited: a two-tone outline on its trigger cell with its entry
        number boxed in the corner, in its own table's hue -- and, for the
        entries that are **selected**, where each one leads.

        Every record is marked at once, because "which cells carry the player
        off this map" is the question the mode is opened to answer. Where
        they go is a different question, asked of one record at a time:
        twenty-seven warps and their exits all reaching across the page would
        be spaghetti rather than a graph, so the connector is the selection's
        and follows it, exactly as a selected *cell*'s connector does
        (:meth:`_connector_marks`).

        **The hue is which table**, magenta for a warp and teal for a path
        exit, because the entry numbers cannot be: the tables number their
        rows apiece, so two marks reading ``05`` are two records and the
        colour is what says so. Both are the map key's own hues for those
        transfers, the ones the connectors and the tile marks already wear.

        The connector is :meth:`_connector`, the same one a selected Layer 1
        tile draws, so "where does this go" is answered in one picture
        whichever layer asked. Drawn under the marks, because a connector is
        an aside about one record and the marks are every record there is.
        """
        marks: list[Mark] = []
        leads: list[Mark] = []
        for marker in self._all_transfer_markers(self._drag_as(TransferDrag)):
            marks += self._record_outline(marker.rect, marker.table.mark)
            marks.append(
                Mark(
                    marker.rect,
                    marker.table.label,
                    label=f"{marker.entry:02X}",
                    label_right=True,
                )
            )
            if self._transfer_held(marker) and marker.span != (0, 0):
                leads += self._connector(
                    marker.rect, marker.landing_rect, marker.table.mark
                )
        # The connectors under every mark, not among them: a landing cell is
        # very often a trigger of its own, and a line crossing a mark is an
        # aside crossing the record it is about.
        return leads + marks

    def _transfer_held(self, marker: TransferMarker) -> bool:
        """Whether ``marker``'s entry is the selected one -- what decides
        that its connector is drawn."""
        return (
            self.selection.kind is kind_of(marker.table)
            and marker.entry in self.selection.keys
        )

    def _silent_marks(self) -> list[Mark]:
        """Every shown silent slot's mark: an outline in the silent slate
        around the slot's footprint -- the sheet block it stamps, or the one cell
        its Layer 1 write lands on -- with the slot's event as a corner
        label.

        Drawn lowest slot last, on top, matching what a click selects --
        the game applies the block from the last slot down, so the lowest
        slot's write is the one on the picture.
        """
        marks: list[Mark] = []
        for marker in reversed(self._silent_markers(self._drag_as(SilentDrag))):
            marks += self._record_outline(marker.rect, SILENT_MARK_COLOR)
            marks.append(
                Mark(
                    marker.rect,
                    SILENT_LABEL_COLOR,
                    label=f"{marker.event:02X}",
                )
            )
        return marks

    def _destroy_marks(self) -> list[Mark]:
        """Every shown destroyed-tile slot's mark: an outline in the rubble
        red around the cell the demolition crushes -- both cells, where the
        map's tile there is a two-cell ruin's -- with the slot's event as a
        corner label.

        Drawn in slot order, so the highest-numbered slot -- the one the
        scan finds first -- lands on top, matching what a click selects.
        """
        marks: list[Mark] = []
        for marker in self._destroy_markers(self._drag_as(DestroyDrag)):
            marks += self._record_outline(marker.rect, DESTROY_MARK_COLOR)
            marks.append(
                Mark(marker.rect, DESTROY_LABEL_COLOR, label=f"{marker.event:02X}")
            )
        return marks

    def _subs_marks(self) -> list[Mark]:
        """Every shown substitution row's mark: an outline in the
        substitution gold around the cell the event's tile swap aims at --
        both cells, where the map's tile there matches the doubled pair --
        with the event as a corner label.

        Drawn in event order, so the highest-numbered event -- the one whose
        write pass 1 lands last -- sits on top, matching what a click
        selects.
        """
        marks: list[Mark] = []
        for marker in self._subs_markers(self._drag_as(SubsDrag)):
            marks += self._record_outline(marker.rect, SUBS_MARK_COLOR)
            marks.append(
                Mark(marker.rect, SUBS_LABEL_COLOR, label=f"{marker.event:02X}")
            )
        return marks

    @staticmethod
    def _record_outline(box: QRect, color: QColor) -> list[Mark]:
        """An event-table record's mark: a solid outline around its
        footprint, in its table's hue, over a black line just outside it.

        Two solid lines touching rather than the ants' dashes: a record's
        mark is furniture about the spot and not a selection, and a solid box
        in a hue the ants never wear cannot be mistaken for one.
        The black outer line is what keeps the colour legible over artwork
        of any brightness -- and it is the line the ants replace when the
        record is selected, so the hue stays beside them.
        """
        return [
            Mark(box, SELECTION_LINE),
            Mark(box, color, inset=RECORD_OUTLINE_INSET),
        ]

    def _connector_marks(self) -> list[Mark]:
        """Where each selected Layer 1 cell's warp or exit leads:
        :meth:`_connector` from the cell to the one it lands on.

        Selection-driven rather than always on -- forty connectors crossing
        the page seam at once would be spaghetti, and "where does this go"
        is asked of one tile at a time. Both transfers are keyed on the
        game's hardcoded *positions*, so the connector follows the cell,
        exactly as the transfer would, wherever the trigger tile is.
        """
        if self.selection.kind is not Kind.CELLS:
            return []
        marks: list[Mark] = []
        for index in sorted(self.selection.keys):
            for links, color in (
                (warp_links(self.document.warps), WARP_MARK_COLOR),
                (exit_links(self.document.exits), EXIT_MARK_COLOR),
            ):
                destination = links.get(index)
                if destination is None:
                    continue
                x1, y1 = cell_at(index)
                x2, y2 = destination
                marks += self._connector(
                    QRect(x1 * BLOCK, y1 * BLOCK, BLOCK, BLOCK),
                    QRect(x2 * BLOCK, y2 * BLOCK, BLOCK, BLOCK),
                    color,
                )
        return marks

    @staticmethod
    def _connector(here: QRect, there: QRect, color: QColor) -> list[Mark]:
        """Where one transfer leads: the two-line stroke from ``here``'s
        centre to ``there``'s, ending in a ring on the landing cell.

        One picture for both the layer that edits the transfers and the
        layer that stands on their trigger tiles -- the question is the same
        one, so the answer is drawn the same way, in the table's own hue.

        The ring is the segment's own endcap
        (:attr:`~shiny_mushroom.ui.canvas.Mark.line_cap`), one stroke of
        one pen, rather than an arrowhead or a box drawn beside it: both
        transfers are one-way, each direction of a two-way pipe being its
        own entry, and a line that stops in a ring stops somewhere without a
        second mark to read.
        """
        # The united box centres the segment on the two cells' midpoint,
        # which is what the line primitive draws around.
        span = (there.x() - here.x(), there.y() - here.y())
        return Marks._two_stroke(here | there, color, line=span, line_cap=LANDING_CAP)

    @staticmethod
    def _two_stroke(
        box: QRect,
        color: QColor,
        arrow: tuple[int, int] | None = None,
        line: tuple[int, int] | None = None,
        line_cap: float = 0.0,
    ) -> list[Mark]:
        """One vector mark worn twice: the black understroke, then the
        colour over it -- the ants' two lines, worn by strokes."""
        return [
            Mark(
                box,
                SELECTION_LINE,
                width=MARK_UNDER_WIDTH,
                arrow=arrow,
                line=line,
                line_cap=line_cap,
            ),
            Mark(
                box,
                color,
                width=MARK_LINE_WIDTH,
                arrow=arrow,
                line=line,
                line_cap=line_cap,
            ),
        ]

    @staticmethod
    def _arrow_box(left: int, top: int, code: int) -> QRect:
        """Where a walk arrow sits: the half-block box against the cell's
        edge in the walk's own direction."""
        dx, dy = WALK_VECTORS[code]
        side = BLOCK // 2
        return QRect(left + 4 + dx * 4, top + 4 + dy * 4, side, side)

    @staticmethod
    def _test_mark(index: int, color: QColor) -> list[Mark]:
        """One test-run mark: the ants' two-line treatment in its own hue."""
        x, y = cell_at(index)
        return ants(QRect(x * BLOCK, y * BLOCK, BLOCK, BLOCK), color)
