"""Adding and deleting rows of the tables that grow, priced against the
cartridge's room.

Six of the world map's tables grow -- the event rows, the silent slots, the
substitution pairs, the warps, the path exits and, on a cartridge whose build
binds its scan to the table, the destroyed tiles. Every add costs bytes in a
run of ROM the tables share, so each is priced before it lands: by the window
where it holds a project and a build (:data:`RoomPricer`), and held to the stock
cartridge's slot otherwise. What is refused is said once, in words the status
line and the table dialog's footer share (:class:`Refusal`), and what would
help -- the relocation feature, or taking rows back out -- is part of the
refusal.

A mixin of :class:`~shiny_mushroom.ui.overworld_mode.OverworldMode`, on the
terms :mod:`shiny_mushroom.ui.world_mode` sets: no state of its own.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from shiny_mushroom.hexnum import hexnum
from shiny_mushroom.overworld import WorldMap
from shiny_mushroom.overworld_events import placement_count
from shiny_mushroom.overworld_regions import (
    DESTROY_REGION,
    PLACEMENT_BUDGET,
    PLACEMENT_REGION,
    SILENT_REGION,
    STOCK_SHAPE,
    SWAPS_REGION,
    StampPlacements,
    table_allows,
    table_capacity,
)
from shiny_mushroom.ui.overworld_transfers import (
    TransferTable,
)
from shiny_mushroom.ui.world_mode.kinds import (
    EMPTY_SELECTION,
    TRANSFER_TABLES,
    Kind,
    Selection,
    step_noun,
)
from smw_tools.features import OVERWORLD_TABLES_RELOCATED


@dataclass(frozen=True)
class Room:
    """What a would-be document's run of ROM has to spare -- the answer the
    window's pricer gives the mode before a row is added.

    ``spare`` is bytes left in the region's run with the document's rows in
    place, negative by how much it would overflow; ``relocated`` whether the
    cartridge's overworld tables already sit in the expansion bank the
    relocation feature reserves -- which decides what the refusal suggests:
    the feature, or taking rows back out.
    """

    spare: int
    relocated: bool


@dataclass(frozen=True)
class Refusal:
    """Why a row was not added: what was refused, why, and what would help.

    The status line says it in one breath (:attr:`said`); a table dialog's
    footer button, where the click was, says it in a warning the remedy can
    be read from -- the same words, so the two never disagree.
    """

    what: str
    why: str
    remedy: str

    @property
    def said(self) -> str:
        return f"{self.what}: {self.why}. {self.remedy}"

    @property
    def headline(self) -> str:
        return f"{self.what}: {self.why}."


#: How the mode prices a would-be document against the cartridge: handed the
#: document and the region id of the table that grew, answers its run's
#: :class:`Room`, or ``None`` where nothing can -- a cartridge with no
#: project or no build behind it.
RoomPricer = Callable[[WorldMap, str], Room | None]


#: The feature that gives the overworld's tables room to grow -- what a
#: refusal for room points at. Read off the declaration rather than spelled
#: out again, so a renamed feature cannot leave this pointing at a row that is
#: no longer called that.
RELOCATION_FEATURE = f"Project > Features > {OVERWORLD_TABLES_RELOCATED.name}"


def spare_said(spare: int) -> str:
    """``N bytes spare in the run`` -- or over it, for a negative number."""
    if spare < 0:
        return f"{-spare:,} byte{'' if spare == -1 else 's'} over the run"
    return f"{spare:,} byte{'' if spare == 1 else 's'} spare in the run"


def renumbered_after(keys: frozenset[int], gone: int) -> frozenset[int]:
    """``keys`` with row ``gone`` taken out of the table they index: the row
    itself dropped, and every later one a row lower -- how a canvas selection,
    or a box's noted slots, follow a delete that closes a table up."""
    return frozenset(key - 1 if key > gone else key for key in keys if key != gone)


class Rows:
    """:class:`~shiny_mushroom.ui.overworld_mode.OverworldMode`'s growable
    tables: the adds, the deletes, and the pricing of each against the
    cartridge."""

    def _no_placement_room(self, document: WorldMap) -> bool:
        """Whether ``document``'s shared entry table has no room for one more
        row, the refusal said when it has not: every event's rows come out of
        one table, so this is the same answer wherever a row is being added.

        Priced against the cartridge's own run of ROM where the window can
        price one -- a relocated table has a bank to grow into -- and held
        to the stock slot's ``$173`` rows otherwise, which is the whole of
        the room a stock cartridge gives the table.
        """
        return self._placement_room_refusal(document) is not None

    def _placement_room_refusal(self, document: WorldMap) -> Refusal | None:
        """Why one more placement will not fit ``document``'s shared entry
        table, or ``None`` where it will -- :meth:`_no_placement_room` as the
        table editor's footer wants it, with the reason to show."""
        grown = document.placement_inserted(0, 0, 0) if document.events else document
        return self._no_room_for(
            "a placement",
            grown,
            PLACEMENT_REGION,
            placement_count(grown.events) <= PLACEMENT_BUDGET,
        )

    def _no_room_for(
        self, what: str, grown: WorldMap, region_id: str, stock_fits: bool
    ) -> Refusal | None:
        """Why ``grown`` -- the document with one more row in ``region_id``'s
        table -- no longer fits that table's run of ROM, said on the status
        line and handed back; ``None`` where it fits.

        ``stock_fits`` is whether the grown table still fits the stock
        cartridge's slot, which is all there is to hold it to where nothing
        can price the real run -- no project, or none built yet. What the
        refusal suggests is what would help: the relocation feature where the
        tables still sit in their stock slots, which every one of them fills
        to the byte; taking rows back out where they are already in the bank
        and the shared run is spent all the same.
        """
        room = self.price_room(grown, region_id) if self.price_room else None
        if room is None:
            if stock_fits:
                return None
            refusal = Refusal(
                f"No room for {what}",
                "a stock cartridge's table fills its run of ROM to the byte",
                f"Build the project to price the real room, or turn on "
                f"{RELOCATION_FEATURE} and rebuild",
            )
        elif room.spare >= 0:
            return None
        elif room.relocated:
            refusal = Refusal(
                f"No room for {what}",
                f"the overworld tables' shared run is {-room.spare:,} "
                f"byte{'' if room.spare == -1 else 's'} short",
                "Delete rows first",
            )
        else:
            refusal = Refusal(
                f"No room for {what}",
                "the table fills its run of ROM to the byte",
                f"Turn on {RELOCATION_FEATURE} and rebuild",
            )
        self._status(refusal.said)
        return refusal

    def placement_meter(self) -> str:
        """The shared entry table's meter: its rows, and what is left to
        grow into -- bytes spare in the run where the window can price it,
        the stock slot's row budget otherwise."""
        used = placement_count(self.document.events)
        spare = self._spare(PLACEMENT_REGION)
        if spare is None:
            return f"{hexnum(used, 3)} of {hexnum(PLACEMENT_BUDGET, 3)} rows used"
        return f"{hexnum(used, 3)} rows, {spare_said(spare)}"

    def _spare(self, region_id: str) -> int | None:
        """Bytes ``region_id``'s run has left with the document as it stands,
        or ``None`` where nothing can say."""
        if self.price_room is None or not self.ready:
            return None
        room = self.price_room(self.document, region_id)
        return None if room is None else room.spare

    def _say_row_count(self, event: int, what: str, events: StampPlacements) -> None:
        """Say what happened to an event's rows, with the shared table's
        meter -- the one readout every add and delete answers with."""
        self._status(f"Event {hexnum(event)} row {what} -- {self.placement_meter()}")

    # -- the other growable event tables: silent slots and swap pairs -------

    def add_silent_row(self) -> Refusal | None:
        """The silent table's add: append a slot, duplicating the last one so
        the new row lands somewhere findable -- parked on the focused event
        where one is held, since that is whose slots the table is showing.
        Refused with the reason said, and handed back for the table to show,
        when the block is at its scan's reach or its run of ROM has no room."""
        if not self.ready or not self.document.silent:
            return None
        shape = self.document.shape
        capacity = table_capacity(SILENT_REGION)
        if capacity is not None and shape.silent >= capacity:
            refusal = Refusal(
                "No room for a silent slot",
                f"the block is at the {capacity} slots its scan reaches",
                "Retarget a slot instead",
            )
            self._status(refusal.said)
            return refusal
        event, layer, location, tile = self.document.silent_entry(shape.silent - 1)
        if self._focus_event is not None:
            event = self._focus_event
        # The layer masked to the bit the game reads, as every edit of the
        # byte is: a parked slot's byte may carry anything above it.
        grown = self.document.silent_entry_inserted(event, layer & 1, location, tile)
        refusal = self._no_room_for(
            "a silent slot", grown, SILENT_REGION, shape.silent < STOCK_SHAPE.silent
        )
        if refusal is not None:
            return refusal
        self._commit(grown, label=f"Add {step_noun(Kind.SILENT)}")
        self._status(
            f"Silent slot {shape.silent} added -- {shape.silent + 1} slots"
            f"{self._spare_said(SILENT_REGION)}"
        )
        return None

    def delete_silent_row(self, slot: int) -> None:
        """Take one slot out of the silent block, from the panel's action or
        the table's column; the slots after it close up, and a canvas
        selection standing on one of them renumbers with the block -- or
        goes down with the slot it stood on."""
        if not self.ready or not self.document.silent:
            return
        shape = self.document.shape
        if not 0 <= slot < shape.silent:
            return
        if not table_allows(SILENT_REGION, shape.silent - 1):
            self._status(
                "The silent-tiles block keeps at least one slot -- park it on "
                "an event that never runs"
            )
            return
        if self.selection.kind is Kind.SILENT:
            kept = renumbered_after(self.selection.keys, slot)
            self.selection = Selection(Kind.SILENT, kept) if kept else EMPTY_SELECTION
        # A slot a stamp-mode box caught renumbers with the block the same way.
        self._silent_hits = renumbered_after(self._silent_hits, slot)
        self._commit(
            self.document.silent_entry_deleted(slot),
            label=f"Delete {step_noun(Kind.SILENT)}",
        )
        self._status(
            f"Silent slot {slot} deleted -- {shape.silent - 1} slots"
            f"{self._spare_said(SILENT_REGION)}"
        )

    def add_swap_row(self) -> Refusal | None:
        """The pairs table's add: append a pair that changes nothing -- tile
        $00 onto itself -- to be aimed by editing; an appended pair is the
        one the scans try first, so a copy of the last would shadow it.
        Refused with the reason said, and handed back for the table to show,
        when the run has no room."""
        if not self.ready or not self.document.subs:
            return None
        pairs = self.document.shape.swaps
        if not table_allows(SWAPS_REGION, pairs + 1):
            refusal = Refusal(
                "No room for a substitution pair",
                "the table is at what its scans reach",
                "Retarget a pair instead",
            )
            self._status(refusal.said)
            return refusal
        grown = self.document.swap_pair_inserted(0, 0)
        refusal = self._no_room_for(
            "a substitution pair", grown, SWAPS_REGION, pairs < STOCK_SHAPE.swaps
        )
        if refusal is not None:
            return refusal
        self._commit(grown, label="Add Substitution Pair")
        self._status(
            f"Substitution pair {hexnum(pairs)} added -- {pairs + 1} pairs"
            f"{self._spare_said(SWAPS_REGION)}"
        )
        return None

    def delete_swap_row(self, pair: int) -> None:
        """Take one pair out of the table; the later pairs close up."""
        if not self.ready or not self.document.subs:
            return
        pairs = self.document.shape.swaps
        if not 0 <= pair < pairs:
            return
        if not table_allows(SWAPS_REGION, pairs - 1):
            self._status("The substitution pairs keep at least one pair")
            return
        self._commit(
            self.document.swap_pair_deleted(pair), label="Delete Substitution Pair"
        )
        self._status(
            f"Substitution pair {hexnum(pair)} deleted -- {pairs - 1} pairs"
            f"{self._spare_said(SWAPS_REGION)}"
        )

    # -- the destroyed tiles, and the two transfers' tables ------------------

    def _not_grown_here(self, what: str, region_id: str, table: str) -> Refusal | None:
        """The refusal for a table whose scan does not follow its rows on
        this cartridge -- the destroyed tiles on a stock build, which reads a
        literal count past the table -- or ``None`` where it does."""
        if region_id in self._shape.grows:
            return None
        refusal = Refusal(
            f"No adding or deleting {what}",
            f"this cartridge's scan reads a fixed number of {table} rows, and "
            f"past them",
            f"Turn on {RELOCATION_FEATURE} and rebuild: that binds the scan "
            f"to the table, so its rows add and delete",
        )
        self._status(refusal.said)
        return refusal

    def add_destroy_row(self) -> Refusal | None:
        """The destroyed-tiles table's add: append a slot, duplicating the
        last one -- parked on the focused event where one is held. Refused,
        with the reason said and handed back, on a cartridge whose scan does
        not follow the rows, at the scan's reach, or for room."""
        if not self.ready or not self.document.destroy:
            return None
        refusal = self._not_grown_here(
            "a destroyed-tile slot", DESTROY_REGION, "destroyed-tile"
        )
        if refusal is not None:
            return refusal
        shape = self.document.shape
        capacity = table_capacity(DESTROY_REGION)
        if capacity is not None and shape.destroy >= capacity:
            refusal = Refusal(
                "No room for a destroyed-tile slot",
                f"the block is at the {capacity} slots its scan reaches",
                "Retarget a slot instead",
            )
            self._status(refusal.said)
            return refusal
        event, location = self.document.destroy_entry(shape.destroy - 1)
        if self._focus_event is not None:
            event = self._focus_event
        grown = self.document.destroy_entry_inserted(event, location)
        refusal = self._no_room_for(
            "a destroyed-tile slot", grown, DESTROY_REGION, False
        )
        if refusal is not None:
            return refusal
        self._commit(grown, label=f"Add {step_noun(Kind.DESTROY)}")
        self._status(
            f"Destroyed-tile slot {shape.destroy} added -- {shape.destroy + 1} slots"
            f"{self._spare_said(DESTROY_REGION)}"
        )
        return None

    def delete_destroy_row(self, slot: int) -> Refusal | None:
        """Take one slot out of the destroyed-tiles block; the slots after it
        close up, and a canvas selection on one of them renumbers -- or goes
        down with the slot. Refused on a cartridge whose scan does not follow
        the rows, and below one slot."""
        if not self.ready or not self.document.destroy:
            return None
        refusal = self._not_grown_here(
            "a destroyed-tile slot", DESTROY_REGION, "destroyed-tile"
        )
        if refusal is not None:
            return refusal
        shape = self.document.shape
        if not 0 <= slot < shape.destroy:
            return None
        if not table_allows(DESTROY_REGION, shape.destroy - 1):
            self._status(
                "The destroyed-tiles block keeps at least one slot -- park it "
                "on an event that never runs"
            )
            return None
        if self.selection.kind is Kind.DESTROY:
            kept = renumbered_after(self.selection.keys, slot)
            self.selection = Selection(Kind.DESTROY, kept) if kept else EMPTY_SELECTION
        self._commit(
            self.document.destroy_entry_deleted(slot),
            label=f"Delete {step_noun(Kind.DESTROY)}",
        )
        self._status(
            f"Destroyed-tile slot {slot} deleted -- {shape.destroy - 1} slots"
            f"{self._spare_said(DESTROY_REGION)}"
        )
        return None

    @staticmethod
    def transfer_table(kind: Kind) -> TransferTable:
        """Which transfer table ``kind`` is a row of -- what a table dialog
        asks to name its rows."""
        return TRANSFER_TABLES[kind]

    def add_transfer_row(self, kind: Kind) -> Refusal | None:
        """A transfer table's add: append a copy of the last entry -- the one
        the search tries first, so the copy answers its cell until it is
        moved. A path exit's sub-cell pixel offsets copy with it, since its
        trigger is matched against the walking player's exact position.
        Refused, with the reason said and handed back, at the search's reach
        or for room."""
        table = TRANSFER_TABLES[kind]
        if not self.ready or not table.entries(self.document):
            return None
        count = table.entries(self.document)
        if not table_allows(table.region, count + 1):
            refusal = Refusal(
                f"No room for a {table.noun}",
                f"the tables are at the {table_capacity(table.region)} entries "
                f"the search reaches",
                "Move an entry instead",
            )
            self._status(refusal.said)
            return refusal
        grown = table.duplicated(self.document, count - 1)
        refusal = self._no_room_for(
            f"a {table.noun}", grown, table.region, count < table.stock
        )
        if refusal is not None:
            return refusal
        self._commit(grown, label=f"Add {step_noun(kind)}")
        self._status(
            f"{table.noun.capitalize()} {hexnum(count)} added -- {count + 1} entries"
            f"{self._spare_said(table.region)}"
        )
        return None

    def delete_transfer_row(self, kind: Kind, entry: int) -> None:
        """Take one entry out of a transfer table, from the panel's action or
        the table's column; the entries after it close up, and a canvas
        selection on one of them renumbers -- or goes down with the entry.
        The table's floor stops the last row from going: a cartridge's code
        scans a table with a length, and a table with no rows is a scan over
        the bytes after it."""
        table = TRANSFER_TABLES[kind]
        if not self.ready or not table.entries(self.document):
            return
        count = table.entries(self.document)
        if not 0 <= entry < count:
            return
        if not table_allows(table.region, count - 1):
            self._status(f"The {table.noun} tables keep at least one entry")
            return
        if self.selection.kind is kind:
            kept = renumbered_after(self.selection.keys, entry)
            self.selection = Selection(kind, kept) if kept else EMPTY_SELECTION
        self._commit(
            table.deleted(self.document, entry), label=f"Delete {step_noun(kind)}"
        )
        self._status(
            f"{table.noun.capitalize()} {hexnum(entry)} deleted -- {count - 1} entries"
            f"{self._spare_said(table.region)}"
        )

    def _spare_said(self, region_id: str) -> str:
        """``, N bytes spare in the run`` for a status line, or nothing where
        nothing can price the run."""
        spare = self._spare(region_id)
        return "" if spare is None else f", {spare_said(spare)}"
