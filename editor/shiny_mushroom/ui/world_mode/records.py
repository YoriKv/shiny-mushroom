"""Which event-table record a point on the events view names, and what a
gesture on one commits.

The four event tables stack on one picture -- the placements the replay
draws, and the silent, destroyed-tile and substitution slots marked over them
(:mod:`shiny_mushroom.ui.overworld_events`) -- so a click there has to answer
*which record did I mean*, and the answer is one shape for four tables
(:class:`EventRecord`). What follows from the answer is here too: the drag that
carries the record (:class:`PlacementDrag` for a placement, the events module's for
the slots), the arrow-key nudge in each record's own grain, the rows a box
catches, and the entry-table edits -- add, delete, reorder, rehome -- that keep
the canvas selection standing on the row it named.

A mixin of :class:`~shiny_mushroom.ui.overworld_mode.OverworldMode`, on the
terms :mod:`shiny_mushroom.ui.world_mode` sets: no state of its own.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from PySide6.QtCore import QPoint, QRect, Qt

from shiny_mushroom.hexnum import hexnum, hexspot
from shiny_mushroom.level_geometry import BLOCK, TILE
from shiny_mushroom.overworld import WorldMap
from shiny_mushroom.overworld_events import event_snapshot, stamp_index, stamp_uses
from shiny_mushroom.overworld_fields import (
    SheetEntry,
    placement_rehomed,
    placement_row_fields,
)
from shiny_mushroom.overworld_geometry import (
    LAYER2_SIDE,
    TILEMAP_SIZE,
    block_side,
    cell_at,
    cell_index,
    cell_place,
    clamped_cell,
    layer2_index,
    stacked_tile,
)
from shiny_mushroom.overworld_regions import SILENT_REGION, STOCK_SHAPE, table_capacity
from shiny_mushroom.overworld_snapshot import OverworldSnapshot
from shiny_mushroom.ui.gestures import (
    box_between,
)
from shiny_mushroom.ui.overworld_events import (
    DestroyDrag,
    DestroyMarker,
    RecordDrag,
    SilentDrag,
    SilentMarker,
    SubsDrag,
    SubsMarker,
    destroy_all_at,
    destroy_at,
    destroy_markers,
    silent_all_at,
    silent_at,
    silent_markers,
    silent_spot,
    subs_all_at,
    subs_at,
    subs_markers,
)
from shiny_mushroom.ui.tile_palette import (
    STAMP_TABS,
    PlacementPick,
    SilentPick,
)
from shiny_mushroom.ui.world_mode.kinds import (
    EMPTY_SELECTION,
    EVENTS_VIEW_KINDS,
    Kind,
    Selection,
    step_noun,
)
from shiny_mushroom.ui.world_mode.rows import Refusal
from shiny_mushroom.words import counted


def reordered(row: int, entry: int, to: int) -> int:
    """Where ``row`` lands once the placement at ``entry`` is moved to ``to``.

    The shuffle every list makes: the moved row goes where it was sent, and
    everything it stepped over closes up behind it or opens up in front.
    """
    if row == entry:
        return to
    if entry < row <= to:
        return row - 1
    if to <= row < entry:
        return row + 1
    return row


def tile_box(tx: int, ty: int, side: int = 1) -> QRect:
    """The image rect of a ``side``-square of 8x8 tiles whose origin is
    tile ``(tx, ty)`` on the stacked picture."""
    return QRect(tx * TILE, ty * TILE, side * TILE, side * TILE)


@dataclass(frozen=True)
class EventRecord:
    """One row of the events view under the pointer: which table it is a row
    of, and which row.

    ``keys`` is the row's own address in its table -- ``(slot,)`` for a
    silent or destroyed-tile slot, ``(event,)`` for a substitution row, and
    ``(event, entry)`` for a placement, whose table is per event. One
    shape for four tables, because what a click there has to answer is the
    same question four times: *which record did I mean*.
    """

    kind: Kind
    keys: tuple[int, ...]


@dataclass(frozen=True)
class PlacementDrag:
    """One placement mid-drag: which entry, and where it is right now.

    Positions are 8x8 tiles over the two stacked pages -- ``ty`` runs to 128,
    submap half below the main -- because that is the space the pointer moves
    in; the Layer 2 buffer offset is derived once, at :attr:`destination`.
    ``anchor`` is the grabbed tile minus the placement's origin tile, so the
    sheet block tracks the pointer without jumping, exactly as a sprite drag holds.

    A drag with ``entry < 0`` is a **new row on its way in** -- a Ctrl-drag
    duplicate -- carrying its sheet source in :attr:`sheet`; dropping it
    appends the row to ``event`` rather than moving anything
    (:attr:`appends`).
    """

    event: int
    entry: int
    side: int
    anchor: tuple[int, int]
    tx: int
    ty: int
    sheet: int = -1

    def moved(self, point: QPoint) -> PlacementDrag:
        """This drag with the origin under ``point``, kept on the map and in
        one half -- a sheet block cannot straddle the page seam, because the halves
        are separate tilemaps that only the picture stacks."""
        tx = point.x() // TILE - self.anchor[0]
        ty = point.y() // TILE - self.anchor[1]
        tx = max(0, min(LAYER2_SIDE - self.side, tx))
        if ty < LAYER2_SIDE:
            ty = max(0, min(LAYER2_SIDE - self.side, ty))
        else:
            ty = max(LAYER2_SIDE, min(2 * LAYER2_SIDE - self.side, ty))
        return replace(self, tx=tx, ty=ty)

    @property
    def destination(self) -> int:
        """The Layer 2 buffer byte offset the current position means."""
        return layer2_index(self.tx, self.ty % LAYER2_SIDE, self.ty >= LAYER2_SIDE) * 2

    @property
    def rect(self) -> QRect:
        return tile_box(self.tx, self.ty, self.side)

    @property
    def appends(self) -> bool:
        """Whether the drop adds a row rather than moving one."""
        return self.entry < 0

    def said(self, document: WorldMap) -> str:
        what = "new placement" if self.appends else "placement"
        return f"event {hexnum(self.event)} {what} -> {hexspot(self.tx, self.ty)}"

    def applied(self, document: WorldMap) -> WorldMap:
        if self.appends:
            # A duplicate dropping: the new row appends, revealed last.
            return document.placement_inserted(self.event, self.sheet, self.destination)
        return document.placement_moved(self.event, self.entry, self.destination)


class Records:
    """:class:`~shiny_mushroom.ui.overworld_mode.OverworldMode`'s event
    records: what a point on the events view names, and what a gesture on it
    commits."""

    def _nudge_placements(self, dx: int, dy: int) -> bool:
        """Move every held placement ``(dx, dy)`` 8x8 tiles, one undo step --
        the grain a placement drag moves in, and held on the map and inside
        one page half the same way, since a sheet block cannot straddle the
        seam.

        Only the rows the selection actually stands on: its keys are sheet
        bytes, and a box may have caught several rows or the bytes of none at
        all (:meth:`_held_placements`). None of them means the key was not
        this gesture's to claim, so the map scrolls instead.
        """
        held = sorted(self._held_placements())
        if not held:
            return False
        document = self.document
        for event, entry in held:
            side, tx, ty = self._placement_spot(document, event, entry)
            moved = PlacementDrag(event, entry, side, (0, 0), tx, ty).moved(
                QPoint((tx + dx) * TILE, (ty + dy) * TILE)
            )
            document = document.placement_moved(event, entry, moved.destination)
        # And the silent slots the same box caught, each in its own grain.
        for slot in sorted(self._silent_hits):
            if slot < document.shape.silent:
                document = self._silent_moved(document, slot, dx, dy)
        self._commit(document, label=f"Move {step_noun(Kind.STAMPS, len(held))}")
        return True

    def _nudge_silent(self, dx: int, dy: int) -> bool:
        """Move the selected silent slots ``(dx, dy)`` in each one's layer's
        own grain -- 8x8 tiles for a sheet block, held to its page half like
        a placement drag, 16x16 cells for a Layer 1 write -- because the step is a
        statement about the record, exactly as a warp trigger's is."""
        document = self.document
        for slot in sorted(self.selection.keys):
            document = self._silent_moved(document, slot, dx, dy)
        self._commit(
            document,
            label=f"Move {step_noun(Kind.SILENT, len(self.selection.keys))}",
        )
        return True

    @staticmethod
    def _silent_moved(document: WorldMap, slot: int, dx: int, dy: int) -> WorldMap:
        """``document`` with silent slot ``slot`` stepped ``(dx, dy)`` in its
        layer's grain, clamped as its drag is."""
        event, layer, _location, tile = document.silent_entry(slot)
        x, y, stamped, side = silent_spot(document, slot)
        drag = SilentDrag(slot, stamped, side, (0, 0), x, y)
        grain = TILE if stamped else BLOCK
        moved = drag.moved(QPoint((x + dx) * grain, (y + dy) * grain))
        return document.silent_entry_set(slot, event, layer & 1, moved.location, tile)

    def _nudge_destroy(self, dx: int, dy: int) -> bool:
        """Move the selected destroyed-tile slot ``(dx, dy)`` cells."""
        (slot,) = self.selection.keys
        event, location = self.document.destroy_entry(slot)
        x, y = cell_at(min(location, TILEMAP_SIZE - 1))
        self._commit(
            self.document.destroy_entry_set(
                slot, event, cell_index(*clamped_cell(x + dx, y + dy))
            ),
            label=f"Move {step_noun(Kind.DESTROY)}",
        )
        return True

    def _nudge_subs(self, dx: int, dy: int) -> bool:
        """Move the selected event's substitution cell ``(dx, dy)`` cells."""
        (event,) = self.selection.keys
        x, y = cell_at(min(self.document.subs_cell(event), TILEMAP_SIZE - 1))
        self._commit(
            self.document.subs_cell_set(
                event, cell_index(*clamped_cell(x + dx, y + dy))
            ),
            label=f"Move {step_noun(Kind.SUBS)}",
        )
        return True

    def _silent_placed(
        self, to: WorldMap, pick: SilentPick, point: QPoint
    ) -> WorldMap | None:
        """``to`` with a new silent slot appended under ``point``: the copied
        slot's layer and tile, landing where the pointer is in the layer's
        own grain -- a sheet block clamped to its page half like a placement, a Layer
        1 write on the cell -- and named for the focused event, or the
        copy's own event without a focus. Priced exactly as the table's own
        add is (:meth:`add_silent_row`), and the new slot becomes the
        selection, so the panel opens on it."""
        if not to.silent:
            self._status("This map carries no silent-tiles block to add to.")
            return None
        shape = to.shape
        capacity = table_capacity(SILENT_REGION)
        if capacity is not None and shape.silent >= capacity:
            self._status(
                f"No room for a silent slot -- the block is at the {capacity} "
                "slots its scan reaches"
            )
            return None
        location = self._silent_landing(pick, point)
        if location is None:
            return None
        event = self._focus_event if self._focus_event is not None else pick.event
        grown = to.silent_entry_inserted(event, pick.layer & 1, location, pick.tile)
        refused = self._no_room_for(
            "a silent slot", grown, SILENT_REGION, shape.silent < STOCK_SHAPE.silent
        )
        if refused is not None:
            return None
        self._placement_hits = frozenset()
        self._silent_hits = frozenset()
        self.selection = Selection(Kind.SILENT, frozenset({shape.silent}))
        self._status(
            f"Silent slot {shape.silent} added to event {hexnum(event)} -- "
            f"{shape.silent + 1} slots{self._spare_said(SILENT_REGION)}"
        )
        return grown

    def _silent_landing(self, pick: SilentPick, point: QPoint) -> int | None:
        """Where a slot like ``pick`` lands from ``point``, as its table
        stores it -- a Layer 2 entry offset for a sheet block, a cell index for a
        Layer 1 write -- or ``None`` off the map."""
        if pick.stamped:
            if self._tile_of(point) is None:
                return None
            return self._block_drop(PlacementPick(pick.tile), point).destination
        return self._cell_of(point)

    def _silent_ghost_spot(
        self, pick: SilentPick, point: QPoint
    ) -> int | tuple[int, int] | None:
        """Where the ghost of a slot like ``pick`` sits under ``point``: a
        tile pair for a sheet block, a cell index for a Layer 1 write."""
        if pick.stamped:
            if self._tile_of(point) is None:
                return None
            drag = self._block_drop(PlacementPick(pick.tile), point)
            return (drag.tx, drag.ty)
        return self._cell_of(point)

    def _block_drop(self, block: PlacementPick, point: QPoint) -> PlacementDrag:
        """Where the armed sheet block would land from ``point``: its origin
        on the pointed-at tile, clamped to the page half exactly as a
        placement drag is -- the same geometry, so the ghost and the drop agree."""
        event = self._focus_event if self._focus_event is not None else 0
        return PlacementDrag(event, -1, block.side, (0, 0), 0, 0, block.sheet).moved(
            point
        )

    def _shown_records(self) -> tuple[int, ...] | range | None:
        """The events whose silent and destroyed-tile slots are on the
        picture, or ``None`` for none at all.

        The slots are the Events row's own records, so their marks are the
        mode's furniture exactly as the warp marks are the warp row's:
        drawn while the stamps are the layer being edited and the events
        view holds the picture, over the map alone. What is shown follows
        the Event box the way every placement does -- the focused event's slots,
        or every replayed event's without a focus. A parked slot names a
        location that means nothing yet, so it stays with the table dialogs.
        """
        if (
            not self.ready
            or not self._picture.showing_events
            or self._palette.tab not in STAMP_TABS
        ):
            return None
        return self._shown_events()

    def _silent_markers(self, moved: SilentDrag | None = None) -> list[SilentMarker]:
        """The silent slots the picture marks -- every shown one, a drag's
        spot standing in for its slot."""
        shown = self._shown_records()
        if shown is None or not self.document.silent:
            return []
        return silent_markers(self.document, shown, moved)

    def _destroy_markers(self, moved: DestroyDrag | None = None) -> list[DestroyMarker]:
        """The destroyed-tile slots the picture marks, the same way."""
        shown = self._shown_records()
        if shown is None or not self.document.destroy:
            return []
        return destroy_markers(self.document, shown, moved)

    def _silent_at(self, point: QPoint) -> int | None:
        """The silent slot whose mark is under ``point``, or ``None``."""
        return silent_at(self._silent_markers(), point)

    def _destroy_at(self, point: QPoint) -> int | None:
        """The destroyed-tile slot whose mark is under ``point``, or
        ``None``."""
        return destroy_at(self._destroy_markers(), point)

    def _subs_markers(self, moved: SubsDrag | None = None) -> list[SubsMarker]:
        """The substitution rows the picture marks -- every shown event's
        that aims somewhere, a drag's cell standing in for its row."""
        shown = self._shown_records()
        if shown is None or not self.document.subs:
            return []
        return subs_markers(self.document, shown, moved)

    def _subs_at(self, point: QPoint) -> int | None:
        """The event whose substitution mark is under ``point``, or
        ``None``."""
        return subs_at(self._subs_markers(), point)

    def _placements_shot(self) -> OverworldSnapshot:
        """The snapshot everything placement-shaped reads: the capture with
        the document's placements standing in, so a moved placement hit-tests and
        outlines where it moved to."""
        assert self._snapshot is not None
        return event_snapshot(self.document, self._snapshot)

    def _sheet_byte_of(self, point: QPoint) -> int | None:
        """The sheet byte stamped where ``point`` falls, or ``None`` for a
        tile no event stamps -- the base map's own -- and for the events
        view down, where no placement is on the picture to be hit."""
        if not self._picture.showing_events:
            return None
        index = self._tile_of(point)
        if index is None:
            return None
        found = stamp_index(self._placements_shot(), self._shown_events()).get(index)
        return None if found is None else found[2]

    @staticmethod
    def _placement_spot(document: WorldMap, event: int, entry: int) -> tuple[int, ...]:
        """A placement's sheet block: ``(side, tx, ty)`` in 8x8 tiles over the two
        stacked pages -- the space a drag, a nudge and a hit test all count
        in, derived once here so the three agree."""
        sheet, destination = document.events[event][entry]
        return (block_side(sheet), *stacked_tile(destination // 2))

    def _placement_drag(self, event: int, entry: int, point: QPoint) -> PlacementDrag:
        """The placement at ``(event, entry)`` taken hold of at ``point``."""
        side, tx, ty = self._placement_spot(self.document, event, entry)
        anchor = (point.x() // TILE - tx, point.y() // TILE - ty)
        return PlacementDrag(event, entry, side, anchor, tx, ty)

    def _placements_at(self, point: QPoint) -> list[tuple[int, int]]:
        """Every placement whose sheet block covers the tile under ``point``,
        **topmost first** -- the reverse of the replay, since the last row to
        land is the one on the picture.

        The whole stack rather than the row the replay left showing
        (:func:`~shiny_mushroom.overworld_events.stamp_index`), because a click that
        cycles has to reach what is under it. The same guards a drag has: a
        placement is only movable where the document carries the table, the
        events view holds the picture, and the stamps are the layer being
        edited. A silent tile's sheet block is not here -- it has no
        placement, and :meth:`_records_at` names its slot instead.
        """
        if (
            self._active_kind() is not Kind.STAMPS
            or not self.document.events
            or not self._picture.showing_events
        ):
            return []
        index = self._tile_of(point)
        if index is None:
            return []
        tx, ty = stacked_tile(index)
        found: list[tuple[int, int]] = []
        for event in self._shown_events():
            if not 0 <= event < len(self.document.events):
                continue
            for entry in range(len(self.document.events[event])):
                side, ox, oy = self._placement_spot(self.document, event, entry)
                if ox <= tx < ox + side and oy <= ty < oy + side:
                    found.append((event, entry))
        found.reverse()
        return found

    def _records_at(self, point: QPoint) -> tuple[EventRecord, ...]:
        """Every event record under ``point``, **topmost first**.

        The order the picture stacks them in, which is the order a click
        resolves them and the order clicks cycle through them. The **stamp
        layer** answers first, being artwork rather than an outline over it:
        a silent slot's own sheet block over the placements, because the game
        writes the silent tiles after the reveal has run. Then the marks over
        the map -- the silent slots whose write is a Layer 1 cell, the
        destroyed-tile slots, the substitution rows -- each in its own
        table's order (:func:`~shiny_mushroom.ui.overworld_events.silent_all_at`
        and the two beside it).
        """
        silent = silent_all_at(self._silent_markers(), point)
        found = [
            EventRecord(Kind.SILENT, (marker.slot,))
            for marker in silent
            if marker.stamped
        ]
        found += [EventRecord(Kind.STAMPS, at) for at in self._placements_at(point)]
        found += [
            EventRecord(Kind.SILENT, (marker.slot,))
            for marker in silent
            if not marker.stamped
        ]
        found += [
            EventRecord(Kind.DESTROY, (marker.slot,))
            for marker in destroy_all_at(self._destroy_markers(), point)
        ]
        found += [
            EventRecord(Kind.SUBS, (marker.event,))
            for marker in subs_all_at(self._subs_markers(), point)
        ]
        return tuple(found)

    def _selected_record(self) -> EventRecord | None:
        """The one event record the selection stands on, or ``None``.

        What lets the cycle keep no state of its own: a click on an overlap
        asks what is already held and takes the next one down from it, so
        anything else that changes the selection -- a box, a table dialog's
        row click, an undo -- puts the next click back at the top by itself.
        """
        if self.selection.kind is Kind.STAMPS:
            placement = self._selected_placement()
            return None if placement is None else EventRecord(Kind.STAMPS, placement)
        if self.selection.kind not in EVENTS_VIEW_KINDS:
            return None
        if len(self.selection.keys) != 1:
            return None
        (key,) = self.selection.keys
        return EventRecord(self.selection.kind, (key,))

    def _cycled(self, records: tuple[EventRecord, ...]) -> EventRecord:
        """Which record a click takes: the topmost, or the **next one down**
        where what is already held is one of them.

        So a click on an overlap picks what the picture shows there, and
        clicking again walks down through the stack and round to the top --
        which is the only way to reach a placement under a silent tile's
        sheet block, or the substitution row a destroyed cell is drawn over.
        """
        held = self._selected_record()
        if held in records:
            return records[(records.index(held) + 1) % len(records)]
        return records[0]

    def _select_record(self, record: EventRecord) -> None:
        """Hold ``record`` and settle: the row's own keys, and the noted
        entry-table row a placement's panel rows are about."""
        if record.kind is Kind.STAMPS:
            event, entry = record.keys
            self._placement_hits = frozenset({(event, entry)})
            self._silent_hits = frozenset()
            self.selection = Selection(Kind.STAMPS, self._placement_keys(event, entry))
        else:
            self._placement_hits = frozenset()
            self._silent_hits = frozenset()
            self.selection = Selection(record.kind, frozenset(record.keys))
        self._settle_selection()

    def _grabbed_record(self, point: QPoint) -> EventRecord | None:
        """Which event record a drag from ``point`` takes hold of, or
        ``None`` where there is nothing under it to move.

        The **held** one where the selection stands on a record under the
        pointer, so a row reached by clicking down through an overlap is the
        row the drag then carries; the topmost otherwise, which is what the
        picture shows there.
        """
        records = self._records_at(point)
        if not records:
            return None
        held = self._selected_record()
        return held if held in records else records[0]

    def _record_grabbed(
        self, record: EventRecord, point: QPoint, modifiers: Qt.KeyboardModifier
    ) -> RecordDrag | None:
        """``record`` taken hold of at ``point``: the drag that carries it,
        with the selection put on the row -- or ``None`` where the grab was
        refused, the refusal said.

        A placement's drag moves its stamped sheet block; with Ctrl it duplicates
        instead, the copy joining the focused event when one is held and the
        source's own otherwise. The other three tables' records move in their
        own grain -- a silent slot's landing in its layer's, a destroyed-tile
        slot's or a substitution's cell like a warp trigger's.
        """
        if record.kind is Kind.STAMPS:
            event, entry = record.keys
            drag = self._placement_drag(event, entry, point)
            self._placement_hits = frozenset({(event, entry)})
            # Taking hold of a placement selects the row it stands on.
            keys = self._placement_keys(event, entry)
            if modifiers & Qt.KeyboardModifier.ControlModifier:
                duplicated = self._duplicating(drag)
                if duplicated is None:
                    return None
                drag = duplicated
                self._placement_hits = frozenset()
            self.selection = Selection(Kind.STAMPS, keys)
            return drag
        (key,) = record.keys
        self.selection = Selection(record.kind, frozenset({key}))
        begun = {
            Kind.SILENT: SilentDrag.begun,
            Kind.DESTROY: DestroyDrag.begun,
            Kind.SUBS: SubsDrag.begun,
        }[record.kind]
        return begun(self.document, key, point)

    def _say_cycling(self, records: tuple[EventRecord, ...]) -> None:
        """The status line for a click that landed on a stack of records:
        which one is held, where in the stack it is, and that clicking again
        goes on down it. Said only where there is more than one, since that
        is the only time the gesture has anything to offer."""
        held = self._selected_record()
        if held is None:
            return
        self._status(
            f"{self._record_said(held)} -- {records.index(held) + 1} of "
            f"{len(records)} here, click again for the next"
        )

    @staticmethod
    def _record_said(record: EventRecord) -> str:
        """What one record is called in the cycling note."""
        if record.kind is Kind.STAMPS:
            event, entry = record.keys
            return f"event {hexnum(event)} placement {entry}"
        if record.kind is Kind.SILENT:
            return f"silent slot {record.keys[0]}"
        if record.kind is Kind.DESTROY:
            return f"destroyed tile slot {record.keys[0]}"
        return f"event {hexnum(record.keys[0])} substitution"

    def _entry_within(self, event: int, held: int) -> int | None:
        """The global entry index ``held`` as a slot within ``event``, or
        ``None`` where it is not one of that event's.

        The pointer table is the placements' own prefix sums, so the fold is
        the sum of every earlier event's rows -- and the range check is what
        keeps a stale index off a document that has moved under it.
        """
        entry = held - sum(len(each) for each in self.document.events[:event])
        return entry if 0 <= entry < len(self.document.events[event]) else None

    def _placement_keys(self, event: int, entry: int) -> frozenset[int]:
        """The selection keys stamp mode gives a placement: every sheet byte
        of the row's sheet block."""
        sheet, _destination = self.document.events[event][entry]
        return frozenset(range(sheet, sheet + block_side(sheet) ** 2))

    def _held_placements(self) -> frozenset[tuple[int, int]]:
        """The entry-table rows the selection stands on, or nothing.

        The noted rows must still name rows of the document as it stands, and
        together they must still account for exactly the selection's keys --
        otherwise the selection has moved on since the gesture that noted
        them, and what it holds is bytes rather than placements.
        """
        if self.selection.kind is not Kind.STAMPS or not self.document.events:
            return frozenset()
        for event, entry in self._placement_hits:
            if not 0 <= event < len(self.document.events):
                return frozenset()
            if not 0 <= entry < len(self.document.events[event]):
                return frozenset()
        if self._held_keys() != self.selection.keys:
            return frozenset()
        return self._placement_hits

    def _held_keys(self) -> frozenset[int]:
        """Every sheet byte of every noted row's sheet block, together."""
        return frozenset().union(
            frozenset(), *(self._placement_keys(*at) for at in self._placement_hits)
        )

    def _selected_placement(self) -> tuple[int, int] | None:
        """The one entry-table row the selection stands on, or ``None`` where
        it stands on several or on none -- a box may catch more than one, and
        the panel's per-placement rows only mean anything about one."""
        held = self._held_placements()
        if len(held) != 1 or self._silent_hits:
            return None
        (placement,) = held
        return placement

    def _reselect_placements(self) -> None:
        """Re-read the selection off the rows still held, after an edit that
        moved them. Nothing held means nothing selected."""
        keys = self._held_keys()
        self.selection = Selection(Kind.STAMPS, keys) if keys else EMPTY_SELECTION

    def _placement_fields(self, record: SheetEntry) -> list:
        """A stamp selection's panel rows: the one placement's own -- its
        reveal order, event, sheet block, spot, delete and the table's meter --
        and nothing when the selection stands on no single row.

        The sheet block's cells are not here. A placement is a row of the entry
        table, and what the panel edits is the row; the cells' words -- a
        recolour, a flip -- are the sheet's, edited where the sheet is drawn,
        in the Tilemap editor. ``record`` is the selection's bytes still, so
        a commit re-reads them off the row the field moved.
        """
        del record
        placement = self._selected_placement()
        if placement is None:
            return []
        return placement_row_fields(self.document, *placement, self.placement_meter())

    def _duplicating(self, drag: PlacementDrag) -> PlacementDrag | None:
        """The grabbed placement turned into a new row's drag, joining its
        own event -- or ``None`` with the refusal said, when the shared
        table has no room left."""
        if self._no_placement_room(self.document):
            return None
        sheet, _destination = self.document.events[drag.event][drag.entry]
        self._status(
            f"Duplicating into event {hexnum(drag.event)} -- drop to add the row"
        )
        return replace(drag, event=drag.event, entry=-1, sheet=sheet)

    def _delete_placement(self) -> None:
        """The panel's delete action: take the clicked placement out of its
        event. The selection goes down with the row -- the sheet byte it
        held may no longer be shown anywhere."""
        placement = self._selected_placement()
        if placement is None:
            return
        self.delete_event_row(*placement)

    def add_event_row(self, event: int) -> Refusal | None:
        """The table editor's add: append a row to ``event`` -- reveal
        order is the animation, so a new placement starts at the end --
        duplicating the event's last placement so the fresh row lands
        somewhere visible, or stamping the first 6x6 sheet block at the
        picture's corner when the event has none. Refused with the reason
        said, and handed back for the table to show, when the shared table
        has no room."""
        if not self.ready or not 0 <= event < len(self.document.events):
            return None
        refusal = self._placement_room_refusal(self.document)
        if refusal is not None:
            return refusal
        rows = self.document.events[event]
        sheet, destination = rows[-1] if rows else (0, 0)
        self._commit(
            self.document.placement_inserted(event, sheet, destination),
            label="Add Placement",
        )
        self._say_row_count(event, "added", self.document.events)
        return None

    def delete_event_row(self, event: int, entry: int) -> None:
        """Take one placement out of ``event``, from the panel's action or
        the table editor's column. The canvas selection goes down with the
        row when it named it, and renumbers with it when it named a later
        one."""
        if not self.ready or not 0 <= event < len(self.document.events):
            return
        if not 0 <= entry < len(self.document.events[event]):
            return
        held = self._placement_hits
        self._placement_hits = frozenset(
            (at, row - 1 if at == event and row > entry else row)
            for at, row in held
            if (at, row) != (event, entry)
        )
        self._commit(
            self.document.placement_deleted(event, entry), label="Delete Placement"
        )
        if self._placement_hits != held:
            # The row the selection stood on is gone, or renumbered under it:
            # the keys are re-read off what is left, which is nothing when the
            # deleted row was all there was. Settled again afterwards, because
            # the commit above answered the selection as it stood before this
            # rewrote it -- the ants and the panel would be the old row's.
            self._reselect_placements()
            self._settle_selection()
        self._say_row_count(event, "deleted", self.document.events)

    def reorder_event_row(self, event: int, entry: int, to: int) -> None:
        """The table editor's reveal-order commit: move one placement in
        its event's animation, the canvas selection's row renumbering with
        the shuffle."""
        if not self.ready or not 0 <= event < len(self.document.events):
            return
        rows = len(self.document.events[event])
        if not 0 <= entry < rows:
            return
        to = max(0, min(to, rows - 1))
        edited = self.document.placement_reordered(event, entry, to)
        if edited is self.document:
            return
        self._placement_hits = frozenset(
            (at, reordered(row, entry, to) if at == event else row)
            for at, row in self._placement_hits
        )
        self._commit(edited, label="Reorder Placement")

    def rehome_event_row(self, event: int, entry: int, to: int) -> None:
        """Move one placement to event ``to``, appended so it reveals last
        -- the table editor's Event column and the panel's Event field. The
        canvas selection follows the row to its new event, and a later row
        of the old event it named renumbers with the rows."""
        if not self.ready or not 0 <= event < len(self.document.events):
            return
        if not 0 <= entry < len(self.document.events[event]):
            return
        if not 0 <= to < len(self.document.events) or to == event:
            return
        edited = placement_rehomed(self.document, event, entry, to)
        landed = len(edited.events[to]) - 1
        self._placement_hits = frozenset(
            (to, landed)
            if (at, row) == (event, entry)
            else (at, row - 1 if at == event and row > entry else row)
            for at, row in self._placement_hits
        )
        self._commit(edited, label="Move Placement to Event")
        self._say_row_count(to, f"moved from event {hexnum(event)}", edited.events)

    def _rehome_placement(self, value: int) -> None:
        """The panel's Event spin: move the clicked placement to that event.
        The panel is rebuilt rather than refreshed in place -- the row it
        described is another event's now, and every closure named the old
        one -- which is safe here because the spin box's commit has
        returned by the time the describe runs."""
        placement = self._selected_placement()
        if placement is None:
            return
        self.rehome_event_row(*placement, value)

    def _reorder_placement(self, value: int) -> None:
        """The panel's reveal-order spin: move the clicked placement to that
        position in its event's animation, and keep the panel's widgets --
        the edit arrived from one of them, exactly :meth:`commit_field`'s
        trap, so the describe is suppressed and the rows refresh in place."""
        placement = self._selected_placement()
        if placement is None:
            return
        event, entry = placement
        rows = len(self.document.events[event])
        to = max(0, min(value - 1, rows - 1))
        edited = self.document.placement_reordered(event, entry, to)
        if edited is self.document:
            return
        self._placement_hits = frozenset({(event, to)})
        self._panel_commit = True
        try:
            self._commit(edited, label="Reorder Placement")
        finally:
            self._panel_commit = False
        record = SheetEntry(self.document, self.selection.keys)
        self._properties.refresh(self._placement_fields(record), record)

    def _boxed_placements(self) -> frozenset[tuple[int, int]]:
        """Every placement on the picture the box touches.

        Read off the replay's index -- the placement showing at each tile --
        so what the box catches is what is drawn under it, and a sheet block buried
        under a later event's is not. The picture is the rule for *whose*
        placements: every replayed event's with no focus, the focused event's
        alone with one (:meth:`_shown_events`), which is also what a click
        there reaches. The rows caught may be several events', and the
        selection carries them as it carries one event's (:attr:`_placement_hits`).
        """
        assert self._marquee is not None
        box = box_between(*self._marquee)
        found = set()
        for index, (event, held, _offset) in stamp_index(
            self._placements_shot(), self._shown_events()
        ).items():
            # A silent tile's sheet block has no placement to hold.
            if held < 0 or not box.intersects(self._tile_rect(index)):
                continue
            entry = self._entry_within(event, held)
            if entry is not None:
                found.add((event, entry))
        return frozenset(found)

    def _boxed_silent(self) -> frozenset[int]:
        """Every silent slot whose mark the box touches. The slots are the
        events' records beside the placements, and a box over the events'
        work catches both."""
        assert self._marquee is not None
        box = box_between(*self._marquee)
        return frozenset(
            marker.slot
            for marker in self._silent_markers()
            if box.intersects(marker.rect)
        )

    def _record_status(self, point: QPoint, index: int | None) -> str | None:
        """The status line for a silent or destroyed-tile mark under the
        pointer, or ``None`` where a placement outranks them or nothing
        record-shaped is there.

        A placement's tile keeps its sheet-byte line -- the placement is
        what a click there selects -- so the marks only answer where the
        pixels under the pointer are theirs.
        """
        if index is not None:
            tile = self._tile_of(point)
            found = (
                stamp_index(self._placements_shot(), self._shown_events()).get(tile)
                if tile is not None
                else None
            )
            if found is not None and found[1] >= 0:
                return None
        slot = self._silent_at(point)
        if slot is not None:
            event = self.document.silent_entry(slot)[0]
            x, y, stamped, _side = silent_spot(self.document, slot)
            spot = f"tile {hexspot(x, y)}" if stamped else cell_place(x, y)
            return f"silent slot {slot}  event {hexnum(event)}  {spot}"
        slot = self._destroy_at(point)
        if slot is not None:
            event, location = self.document.destroy_entry(slot)
            x, y = cell_at(min(location, TILEMAP_SIZE - 1))
            return (
                f"destroyed tile slot {slot}  event {hexnum(event)}  {cell_place(x, y)}"
            )
        found = self._subs_at(point)
        if found is not None:
            x, y = cell_at(min(self.document.subs_cell(found), TILEMAP_SIZE - 1))
            return f"event {hexnum(found)} substitution  {cell_place(x, y)}"
        return None

    def _describe_stamps(self) -> None:
        """The selected placement: its entry-table row's fields, headed by
        the row -- and still saying when the sheet block shows elsewhere, since
        the sheet is shared artwork.

        Several placements are a readout, as several sprite slots are: the
        rows are edited one each, and the panel lists what was caught rather
        than offering a field that would move them all. The sheet block's own
        cells are never here -- they are edited where the sheet is drawn, in
        the Tilemap editor -- so a selection standing on bytes and no row (a
        silent slot's sheet block on a cartridge with no placements) is a readout
        of what those bytes reach.
        """
        entry = SheetEntry(self.document, self.selection.keys)
        shot = self._placements_shot()
        shown = self._shown_events()
        uses = stamp_uses(shot, shown)
        placement = self._selected_placement()
        if placement is not None:
            event, row = placement
            sheet, _destination = self.document.events[event][row]
            heading = (
                f"Event {hexnum(event)} sheet block {hexnum(sheet, 3)} -- "
                f"row {row + 1} of {len(self.document.events[event])}"
            )
            places = len(uses.get(sheet, ()))
            if places > 1:
                heading += f", used at {places} places"
            self._properties.show_fields(heading, self._placement_fields(entry), entry)
            return
        held = sorted(self._held_placements())
        silent = sorted(
            slot for slot in self._silent_hits if slot < self.document.shape.silent
        )
        if len(held) + len(silent) > 1:
            # A box's catch, listed: which events, which rows and blocks,
            # which silent slots.
            events = sorted(
                {at for at, _row in held}
                | {self.document.silent_entry(slot)[0] for slot in silent}
            )
            blocks = sorted({self.document.events[at][row][0] for at, row in held})
            counts = []
            if held:
                counts.append(counted(len(held), "placement"))
            if silent:
                counts.append(counted(len(silent), "silent slot"))
            rows = [("Events", ", ".join(hexnum(at) for at in events))]
            if held:
                rows.append(
                    (
                        "Rows",
                        ", ".join(
                            f"event {hexnum(at)} row {row + 1}" for at, row in held
                        ),
                    )
                )
                rows.append(
                    ("Sheet blocks", ", ".join(hexnum(block, 3) for block in blocks))
                )
            if silent:
                rows.append(
                    (
                        "Silent slots",
                        ", ".join(
                            f"slot {slot} (event "
                            f"{hexnum(self.document.silent_entry(slot)[0])})"
                            for slot in silent
                        ),
                    )
                )
            self._properties.show_properties(", ".join(counts), rows)
            return
        keys = sorted(self.selection.keys)
        if len(keys) == 1:
            (offset,) = keys
            places = len(uses.get(offset, ()))
            events = {
                event
                for event, _entry, used in stamp_index(shot, shown).values()
                if used == offset
            }
            where = f"used at {counted(places, 'place')}"
            if len(events) == 1:
                (event,) = events
                heading = (
                    f"Event {hexnum(event)} sheet byte {hexnum(offset, 3)} -- {where}"
                )
            else:
                heading = (
                    f"Sheet byte {hexnum(offset, 3)} -- {len(events)} events, {where}"
                )
        else:
            heading = f"{len(keys)} sheet bytes"
        self._properties.show_properties(
            heading,
            [
                ("Bytes", ", ".join(hexnum(offset, 3) for offset in keys)),
                (
                    "Used at",
                    f"{sum(len(uses.get(offset, ())) for offset in keys)} places",
                ),
            ],
        )
