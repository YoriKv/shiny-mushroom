"""What a copy of the map holds and where a paste or a lifted selection lands.

Copy, cut, paste and delete over whatever is held, one kind at a time. A
tilemap copy is **values with relative geometry** (:class:`WorldClipboard`),
because a cell is only its value; a transfer copy is **whole rows**
(:class:`TransferCopy`), because a transfer is a record spread across its
table's sections. A tile paste stays in hand as a float
(:class:`WorldFloat` over
:class:`~shiny_mushroom.tile_clipboard.FloatController`, shared with the level's
Layer 2 painting mode), the one edit a drag may still move; a record paste
appends and cannot. A stamp selection is deliberately outside all four: a sheet
byte is used in many places at once, so "cut it" and "paste it there" have no
honest meaning.

A mixin of :class:`~shiny_mushroom.ui.overworld_mode.OverworldMode`, on the
terms :mod:`shiny_mushroom.ui.world_mode` sets: no state of its own.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from PySide6.QtCore import QPoint

from shiny_mushroom.hexnum import hexspot
from shiny_mushroom.level_geometry import BLOCK, TILE
from shiny_mushroom.overworld import WorldMap, carried_rows, repointed
from shiny_mushroom.overworld_geometry import (
    COLUMNS,
    LAYER2_SIDE,
    PAGE_ROWS,
    ROWS,
    cell_at,
    cell_index,
    layer2_index,
    stacked_tile,
)
from shiny_mushroom.overworld_regions import table_allows
from shiny_mushroom.overworld_sprite_table import WORLD_SPRITE_SLOTS
from shiny_mushroom.tile_clipboard import (
    PASTE_LABEL,
    FloatController,
    FloatingSelection,
    FloatStep,
    SelectionMark,
    TileClipboard,
    centred,
    landing,
    relative,
)
from shiny_mushroom.ui.overworld_sprites import (
    clamped_pixel,
)
from shiny_mushroom.ui.overworld_transfers import (
    EXITS,
    WARPS,
)
from shiny_mushroom.ui.world_mode.kinds import (
    EMPTY_SELECTION,
    LAYER_TABS,
    TRANSFER_KINDS,
    TRANSFER_TABLES,
    Kind,
    Selection,
    step_noun,
)
from shiny_mushroom.words import counted

if TYPE_CHECKING:
    from shiny_mushroom.ui.overworld_mode import OverworldMode


@dataclass(frozen=True)
class WorldClipboard(TileClipboard):
    """What a world-map copy holds: a
    :class:`~shiny_mushroom.tile_clipboard.TileClipboard` -- values with
    relative geometry, because an index is an identity here and there is no
    record to carry one in -- plus which **kind** of entry was copied. The
    payload is a Map16 tile for cells, a Layer 2 word for Layer 2 cells, a
    sprite number for sprites, and the units are the kind's own: cells, 8x8
    tiles, or map pixels.

    The kind is where the copy came *from*, which is where it goes back.
    """

    kind: Kind


@dataclass(frozen=True)
class TransferCopy:
    """What a copy of transfer entries holds: **whole rows**, with the
    triggers' geometry relative to the copy's top-left corner.

    The deliberate contrast with :class:`WorldClipboard`, which holds values
    because a tilemap entry *is* only its value. A transfer is a record: its
    bytes are spread across its table's parallel sections, its entry number
    is an identity rather than a position, and where it lands is as much of
    it as where it fires. So a copy carries the row whole and a paste appends
    one -- the same shape a sprite copy would have if a sprite were more than
    a number, and nothing at all like a cell's.

    The geometry is the **trigger** cells', which is what the map shows and
    what a paste under the pointer lands on. The landing rides along inside
    the row and is not moved: two copies of a warp that fires on different
    cells and lands on the same one is the ordinary reason to copy one.
    """

    #: Which table the rows are of -- :attr:`Kind.WARPS` or
    #: :attr:`Kind.EXITS`. A paste puts them back in the table they came
    #: from and nowhere else: the two tables' rows are packed differently
    #: and are read by different code in the game.
    kind: Kind
    #: Each row as ``(dx, dy, record)`` from the copy's corner, the record
    #: being the entry's slice of each of its table's sections.
    entries: tuple[tuple[int, int, tuple[bytes, ...]], ...]
    #: Where that corner was taken from, in cells.
    origin: tuple[int, int]


#: What a copy of each kind is called in the status line.
COPY_NOUNS = {
    Kind.CELLS: "cell",
    Kind.WORDS: "tile",
    Kind.SPRITES: "sprite",
    Kind.WARPS: WARPS.noun,
    Kind.EXITS: EXITS.noun,
}


#: The kinds whose copy is a **record** rather than a spot on a grid: a
#: sprite in a slot, and a transfer as a row of its table.
#:
#: What they share is everything the paste path branches on. None of them
#: lands on a grid spot that can already be occupied, so none can float -- a
#: float is the right to keep moving tiles that overwrote something, and
#: there is nothing underneath a record. And each is short of somewhere to
#: go for a reason of its own -- no empty slot, no room in the run of ROM --
#: so each says its own shortfall rather than the tilemaps' "fell off the
#: edge".
RECORD_KINDS = frozenset({Kind.SPRITES, Kind.WARPS, Kind.EXITS})


def cell_spot(x: int, y: int) -> int | None:
    """Layer 1's addressing for a paste's
    :func:`~shiny_mushroom.tile_clipboard.landing`: the cell's index, or
    ``None`` for a spot off the map."""
    return cell_index(x, y) if 0 <= x < COLUMNS and 0 <= y < ROWS else None


def layer2_spot(tx: int, ty: int) -> int | None:
    """Layer 2's addressing for the same call, over the two stacked pages:
    ``ty`` runs to 128, submap half below the main."""
    if 0 <= tx < LAYER2_SIDE and 0 <= ty < 2 * LAYER2_SIDE:
        return layer2_index(tx, ty % LAYER2_SIDE, ty >= LAYER2_SIDE)
    return None


def shared_y(y: int) -> int:
    """A picture ``y`` as a sprite position. The slots live in the one shared
    512x512 space, so a spot on the picture's submap half names the same
    position its bottom copy shows."""
    page = PAGE_ROWS * BLOCK
    return y - page if y >= page else y


class WorldFloat(FloatController[Selection, WorldMap]):
    """What the world map has in hand.

    The mode's answers for
    :class:`~shiny_mushroom.tile_clipboard.FloatController`, over whichever of
    the three grids that can float the float is on: :attr:`kind` says which,
    and means nothing while nothing floats.

    A Layer 1 float carries the **repoint** inside its one step: every settle
    re-derives ``repointed(base, moved)``, so the per-level tables follow the
    tiles at every position the float ever holds -- a save mid-float is as
    consistent as any commit -- and one undo takes tiles and tables back
    together, exactly as :meth:`OverworldMode._commit` promises.
    """

    def __init__(self, mode: OverworldMode) -> None:
        super().__init__()
        self.mode = mode
        #: Which grid the float's numbers count in -- Layer 1 cells, Layer 2
        #: tiles or a stamp sheet's own.
        self.kind: Kind = Kind.WORDS
        #: What the last settle's repoint moved, for :meth:`finished` to say.
        self._renumbers: dict[int, int] = {}

    def ready(self) -> bool:
        return self.mode.ready

    def document(self) -> WorldMap:
        return self.mode.document

    def selection(self) -> Selection:
        return self.mode.selection

    def select(self, selection: Selection) -> None:
        self.mode.selection = selection

    def nothing(self) -> Selection:
        return EMPTY_SELECTION

    def spot(self, x: int, y: int) -> int | None:
        return self.mode._spot_of(self.kind)(x, y)

    def bounds(self) -> tuple[int, int]:
        return self.mode._bounds_of(self.kind)

    def place(self, document: WorldMap, placed: dict[int, int]) -> WorldMap:
        if self.kind is Kind.CELLS:
            return document.placed(placed)
        return document.layer2_placed(placed)

    def covering(
        self, entries: tuple[tuple[int, int, int], ...], anchor: tuple[int, int]
    ) -> Selection:
        return Selection(self.kind, frozenset(landing(entries, anchor, self.spot)))

    def spots(self) -> list[tuple[int, int, int]]:
        return self.mode._grid_spots(self.kind, self.mode.selection.keys)

    def show(self, previous: WorldMap, current: WorldMap) -> None:
        self.mode._redraw(previous, current)

    def holds(self, document: WorldMap) -> bool:
        history = self.mode.history
        return history is not None and history.level is document

    def carrying(self, selection: Selection) -> None:
        # The kind rides in the selection, which is the one place a world map
        # keeps it.
        self.kind = selection.kind

    def hovering(self, anchor: tuple[int, int]) -> None:
        self.mode._refresh_marks()
        self.mode._status(f"Floating selection -> {hexspot(*anchor)}")

    def moved(
        self, held: FloatingSelection[WorldMap], anchor: tuple[int, int]
    ) -> WorldMap:
        """The settle's document, with Layer 1's tables carried along.

        The repoint runs against ``base`` on **every** settle, so however many
        times the float moves, the tables always say what the tiles' *current*
        positions mean and never accumulate a stale renumber from a position
        it only passed through. The repoint cannot see that the carried levels
        are the same levels -- at the hole each looks deleted, at the landing
        fresh -- so :func:`~shiny_mushroom.overworld.carried_rows` follows it,
        moving each carried level's own rows to its new number.
        """
        moved = super().moved(held, anchor)
        self._renumbers = {}
        if self.kind is not Kind.CELLS:
            return moved
        moved, self._renumbers = repointed(held.baseline, moved)
        if held.holes:
            # A lift owes holes, and each hole names the level whose tile the
            # float carries: entries and holes were built side by side, so the
            # pairs are the identity the scan lacks. A paste owes none -- its
            # levels really are fresh.
            moved, carried = carried_rows(
                held.baseline,
                moved,
                [
                    (cell_index(hx, hy), cell_index(anchor[0] + dx, anchor[1] + dy))
                    for (hx, hy), (dx, dy, _) in zip(
                        held.holes, held.entries, strict=True
                    )
                    if cell_spot(anchor[0] + dx, anchor[1] + dy) is not None
                ],
            )
            self._renumbers.update(carried)
        return moved

    def replace(
        self,
        held: FloatingSelection[WorldMap],
        document: WorldMap,
        mark: SelectionMark[Selection],
    ) -> None:
        assert self.mode.history is not None
        self.mode.history.replace(document, mark)

    def commit(
        self,
        held: FloatingSelection[WorldMap],
        document: WorldMap,
        mark: SelectionMark[Selection],
        *,
        label: str,
    ) -> bool:
        # The document is repointed already, so the raw commit and not
        # `OverworldMode._commit`, which would repoint the repointed tables a
        # second time.
        assert self.mode.history is not None
        self.mode.history.commit(document, mark, label=label)
        return True

    def finished(
        self,
        held: FloatingSelection[WorldMap],
        anchor: tuple[int, int],
        previous: WorldMap,
    ) -> None:
        if self._renumbers:
            self.mode._say_renumbered(self._renumbers)
        # The hover painted the tiles; what the repoint moved is rows, so this
        # catches up whatever reads them -- the events twin here, the
        # level-number labels through the settle the caller makes.
        self.mode._redraw(previous)
        self.mode._refresh_stamp_offers(held.baseline)

    def abandon(self, previous: WorldMap) -> None:
        self.mode._redraw(previous)

    def rewrite(
        self,
        held: FloatingSelection[WorldMap],
        document: WorldMap,
        mark: SelectionMark[Selection],
    ) -> None:
        # A Layer 1 hole is a level tile gone, so the repoint runs here too.
        assert self.mode.history is not None
        before = self.mode.document
        document, renumbers = repointed(held.baseline, document)
        self.mode.history.replace(document, mark)
        if renumbers:
            self.mode._say_renumbered(renumbers)
        self.mode._redraw(before)

    def write(
        self,
        held: FloatingSelection[WorldMap],
        document: WorldMap,
        mark: SelectionMark[Selection],
        *,
        label: str,
    ) -> None:
        self.mode._commit(document, mark, label=label)


class Clipboard:
    """:class:`~shiny_mushroom.ui.overworld_mode.OverworldMode`'s clipboard
    and floating selection."""

    # -- the clipboard ---------------------------------------------------------
    #
    # Copy, cut, paste and delete over whatever is held, one kind at a time.
    # A stamp selection is deliberately outside all four: a sheet byte is used
    # in many places at once, so "cut it" and "paste it there" have no honest
    # meaning -- editing one goes through the properties panel instead.

    @property
    def can_copy(self) -> bool:
        """Whether a copy (and so a cut or a delete) has something to take."""
        return bool(self.selection) and self.selection.kind in COPY_NOUNS

    @property
    def can_paste(self) -> bool:
        """Whether a paste has something to put, into a part the map carries.

        A copy belongs to the layer it was taken off: a cell's Map16 tile
        counts in cells, a Layer 2 word in 8x8 tiles, a sprite is not a tile,
        and a transfer row goes back into the one table it is packed for.
        """
        if not self.ready or self.clipboard is None:
            return False
        kind = self.clipboard.kind
        if kind is Kind.WORDS and not self.document.layer2:
            return False
        if kind is Kind.SPRITES and not self.document.sprites:
            return False
        if kind in TRANSFER_KINDS and not TRANSFER_TABLES[kind].entries(self.document):
            return False
        return True

    def copy_selection(self) -> None:
        """Take a copy of everything held: values with relative geometry for
        the tilemaps and the sprites, whole rows for the transfers."""
        if not self.can_copy:
            return
        kind, keys = self.selection.kind, sorted(self.selection.keys)
        if kind in TRANSFER_KINDS:
            self._copy_transfers(kind, keys)
            return
        if kind is Kind.SPRITES:
            spots = []
            for slot in keys:
                sprite = self.document.sprite(slot)
                spots.append((sprite.x, sprite.y, sprite.sprite_id))
        else:
            spots = self._grid_spots(kind, keys)
        self.clipboard = WorldClipboard(*relative(spots), kind)
        self._status(f"Copied {counted(len(spots), COPY_NOUNS[kind])}")
        self._changed()

    def _grid_spots(
        self, kind: Kind, keys: Iterable[int]
    ) -> list[tuple[int, int, int]]:
        """Each held tilemap entry as ``(x, y, value)`` in its grid's own
        units and key order -- Layer 1 cells, or Layer 2 cells over the two
        stacked pages -- which is what a copy holds and a float carries."""
        document = self.document
        if kind is Kind.CELLS:
            return [(*cell_at(index), document.tile(index)) for index in sorted(keys)]
        return [
            (*stacked_tile(index), document.layer2_entry(index))
            for index in sorted(keys)
        ]

    def _copy_transfers(self, kind: Kind, entries: list[int]) -> None:
        """Take a copy of the held transfer entries as a
        :class:`TransferCopy`: each row whole, keyed on where its trigger
        fires so a paste can land them under the pointer in the shape they
        were copied in."""
        table = TRANSFER_TABLES[kind]
        spots = [
            (*table.trigger(self.document, entry), table.row(self.document, entry))
            for entry in entries
        ]
        left = min(x for x, _, _ in spots)
        top = min(y for _, y, _ in spots)
        self.clipboard = TransferCopy(
            kind,
            tuple((x - left, y - top, row) for x, y, row in spots),
            (left, top),
        )
        self._status(f"Copied {counted(len(spots), COPY_NOUNS[kind])}")
        self._changed()

    def cut_selection(self) -> None:
        """Copy, then delete -- in that order, as the level editor cuts."""
        if not self.can_copy:
            return
        self.copy_selection()
        self.delete_selection()

    def delete_selection(self) -> None:
        """Take everything held out of the map's part: a cell goes to tile
        ``$00``, a Layer 2 word to ``$0000``, a sprite to the empty
        slot -- each part's own spelling of "nothing here".

        A **transfer** has no such spelling: an entry is a row of a table,
        and a table with a blank row in it is a table whose search still
        reads that row. So deleting one takes the row *out*, the entries
        after it closing up and renumbering -- what
        :meth:`delete_warp_row` does, in one undo step for the whole
        selection.

        A **floating** paste is the exception: deleting it puts back what
        was beneath, an undo of the paste's step rather than a blanking of
        the ground under it -- see :meth:`_cancel_float`.
        """
        if self._hand.held is not None:
            self._cancel_float()
            return
        if not self.can_copy:
            return
        kind, keys = self.selection.kind, self.selection.keys
        if kind in TRANSFER_KINDS:
            self._delete_transfers(kind, keys)
            return
        if kind is Kind.CELLS:
            edited = self.document.placed(dict.fromkeys(keys, 0))
        elif kind is Kind.WORDS:
            edited = self.document.layer2_placed(dict.fromkeys(keys, 0))
        else:
            edited = self.document
            for slot in keys:
                edited = edited.sprite_replaced(slot, 0)
        # Undoing the deletion brings what was taken back held, which is
        # where the gesture started.
        mark = self._hand.mark()
        self.selection = EMPTY_SELECTION
        self._commit_or_settle(
            edited, mark, label=f"Delete {step_noun(kind, len(keys))}"
        )

    def _delete_transfers(self, kind: Kind, entries: frozenset[int]) -> None:
        """Take the held transfer entries out of their table, as one step.

        Highest first, so each deletion renumbers only entries already gone
        -- the same reason the table dialog deletes a column at a time from
        the bottom. The table's floor stops the last row from going: a
        cartridge's code scans a table with a length, and a table with no
        rows is a scan over the bytes after it.
        """
        table = TRANSFER_TABLES[kind]
        edited = self.document
        gone = 0
        for entry in sorted(entries, reverse=True):
            if not table_allows(table.region, table.entries(edited) - 1):
                break
            edited = table.deleted(edited, entry)
            gone += 1
        noun = COPY_NOUNS[kind]
        if not gone:
            self._status(f"The {noun} tables keep at least one entry")
            return
        # Undoing the deletion brings what was taken back held, as every
        # other delete here does.
        mark = self._hand.mark()
        self.selection = EMPTY_SELECTION
        self._commit_or_settle(edited, mark, label=f"Delete {step_noun(kind, gone)}")
        left = len(entries) - gone
        short = "" if not left else f" -- {left} kept, a table keeps at least one entry"
        self._status(
            f"Deleted {counted(gone, noun)}{short}{self._spare_said(table.region)}"
        )

    def paste(self) -> None:
        """Land the clipboard under the pointer, or beside where it was taken.

        What lands becomes the selection, as a level paste holds what
        arrived. Parts that would fall off the picture are left out; sprites
        land in empty slots, as many as there are.

        What fell off the picture is said.

        A transfer's rows are **appended** to their own table, priced against
        the cartridge's room a row at a time: what stops one is no room, not
        an edge, and that is what gets said.
        """
        if not self.can_paste:
            return
        # Landing a second paste's float, and putting the armed tile down
        # with it: a drag paints while one is in hand, so a float pasted
        # under it could never be grabbed.
        self.stop_placing()
        held = self.clipboard
        assert held is not None
        kind = held.kind
        if kind in TRANSFER_KINDS:
            assert isinstance(held, TransferCopy)
            self._paste_transfers(held, kind)
            return
        assert isinstance(held, WorldClipboard)
        landed: set[int] = set()
        if kind is Kind.SPRITES:
            edited = self.document
            empty = [
                slot
                for slot in range(WORLD_SPRITE_SLOTS)
                if edited.sprite(slot).sprite_id == 0
            ]
            ax, ay = self._paste_anchor(held, kind)
            ay = shared_y(ay)
            for dx, dy, sprite_id in held.entries:
                if not empty:
                    break
                slot = empty.pop(0)
                edited = edited.sprite_replaced(slot, sprite_id).sprite_moved(
                    slot, clamped_pixel(ax + dx), clamped_pixel(ay + dy)
                )
                landed.add(slot)
            if len(landed) < len(held.entries):
                short = len(held.entries) - len(landed)
                self._status(
                    f"Only {len(landed)} of {len(held.entries)} pasted -- "
                    f"{counted(short, 'more empty slot')} needed"
                )
        elif kind is Kind.CELLS:
            anchor = self._paste_anchor(held, kind)
            placing = landing(held.entries, anchor, cell_spot)
            landed.update(placing)
            edited = self.document.placed(placing)
        else:
            anchor = self._paste_anchor(held, kind)
            entries = landing(held.entries, anchor, layer2_spot)
            landed.update(entries)
            edited = self.document.layer2_placed(entries)
        if kind not in RECORD_KINDS and len(landed) < len(held.entries):
            # A record says its own shortfall above, in the terms that
            # stopped it. Everything else fell off the picture.
            short = len(held.entries) - len(landed)
            self._status(
                f"Only {len(landed)} of {len(held.entries)} pasted -- "
                f"{short} fell off the edge"
            )
        if landed:
            # The paste lands on its own layer: what arrived is the selection,
            # and a selection only means anything on the layer being edited. A
            # tab already on that layer is left where it is -- the two stamp
            # tabs are one layer at two block sizes.
            tabs = LAYER_TABS[kind]
            if self._palette.tab not in tabs:
                self._palette.set_tab(tabs[0])
            self.selection = Selection(kind, frozenset(landed))
        mark = None
        kept: tuple[tuple[int, int, int], ...] = ()
        if kind not in RECORD_KINDS and landed:
            # Only the entries that landed float; a part clipped off at the
            # picture's edge is gone, and a move must not resurrect it.
            spot = self._spot_of(kind)
            kept = tuple(
                (dx, dy, what)
                for dx, dy, what in held.entries
                if spot(anchor[0] + dx, anchor[1] + dy) is not None
            )
            # What the paste was made from is the clipboard, so that is what
            # an undo of it gives back: the copy, floating here again.
            mark = SelectionMark(self.selection, kept, anchor)
        base = self.document
        self._commit_or_settle(
            edited,
            mark,
            label=f"Paste {step_noun(kind, len(landed))}"
            if kind in RECORD_KINDS
            else PASTE_LABEL,
        )
        if kind not in RECORD_KINDS and landed:
            # A tile paste stays in hand: committed -- for cells, repointed
            # by the commit it just rode -- but floating, the one edit a
            # drag may still move.
            self._hand.kind = kind
            self._hand.carry(base, kept, anchor, mark)

    def _paste_transfers(self, held: TransferCopy, kind: Kind) -> None:
        """Land a transfer copy: each row appended to its own table, its
        trigger moved to where the copy's shape puts it under the pointer.

        **Appended, not placed.** A transfer has no spot on the map that it
        occupies -- any number of entries may name one cell, and the game
        takes the highest-numbered that does -- so a paste adds rows rather
        than overwriting anything, and what lands is the selection.

        Priced a row at a time against the cartridge's run of ROM, since
        that is what a table growing costs and the run is shared. A copy that
        runs out of room part-way lands what fitted and says what did not:
        the alternative is refusing the whole paste over its last row, which
        loses the rows that would have fitted for nothing.

        The trigger moves through the table's own ``moved``, so a pasted path
        exit keeps the sub-cell offsets its row carries and both tables pick
        their stored submap by the page the cell is on. A row whose cell
        falls off the picture is dropped, exactly as a tilemap paste's is.
        """
        table = TRANSFER_TABLES[kind]
        ax, ay = self._paste_anchor(held, kind)
        edited = self.document
        landed: set[int] = set()
        for dx, dy, row in held.entries:
            x, y = ax + dx, ay + dy
            if not (0 <= x < COLUMNS and 0 <= y < ROWS):
                continue
            if not table_allows(table.region, table.entries(edited) + 1):
                break
            grown = table.appended(edited, row)
            if self._no_room_for(
                f"a {table.noun}",
                grown,
                table.region,
                table.entries(grown) <= table.stock,
            ):
                break
            entry = table.entries(grown) - 1
            edited = table.moved(grown, entry, x, y)
            landed.add(entry)
        noun = COPY_NOUNS[kind]
        if not landed:
            self._status(f"Nothing pasted -- no room for a {noun}")
            return
        if self._palette.tab not in LAYER_TABS[kind]:
            self._palette.set_tab(LAYER_TABS[kind][0])
        # The rows first, then the ants on them: the entries the paste made
        # do not exist until the commit lands, and a selection naming one
        # before then is a readout of a table row that is not there yet.
        self._commit(
            edited, self._hand.mark(), label=f"Paste {step_noun(kind, len(landed))}"
        )
        self.selection = Selection(kind, frozenset(landed))
        self._settle_selection()
        short = len(held.entries) - len(landed)
        said = "" if not short else f" -- {short} more had nowhere to go"
        self._status(
            f"Pasted {counted(len(landed), noun)}{said}{self._spare_said(table.region)}"
        )

    def _paste_anchor(
        self, held: WorldClipboard | TransferCopy, kind: Kind
    ) -> tuple[int, int]:
        """Where the copy's top-left lands, in the units of the grid it is
        landing on -- ``kind``'s, which is not always the clipboard's own.

        Under the pointer when it is on the picture, and
        :func:`~shiny_mushroom.tile_clipboard.centred` on the viewport
        otherwise. A sprite's units are pixels and the tile kinds' their own
        grid's; either way what comes back is on the picture that is up.
        """
        if kind is Kind.SPRITES:
            if self._cursor is not None:
                return self._cursor.x(), self._cursor.y()
            middle = self._view.looking_at
            return middle.x(), middle.y()
        side = self._side_of(kind)
        bound_x, bound_y = self._bounds_of(kind)
        if self._cursor is not None:
            x, y = self._cursor.x() // side, self._cursor.y() // side
        else:
            middle = self._view.looking_at
            x, y = centred(held.entries, (middle.x() // side, middle.y() // side))
        return max(0, min(bound_x - 1, x)), max(0, min(bound_y - 1, y))

    def _commit_or_settle(
        self, edited: WorldMap, mark: SelectionMark | None = None, *, label: str
    ) -> None:
        """Commit ``edited`` as a step called ``label``, and settle even when it
        changes nothing: the callers just moved the selection, and a no-op
        commit settles nothing."""
        before = self.document
        self._commit(edited, mark, label=label)
        if self.document is before:
            self._settle_selection()

    # -- the floating selection -------------------------------------------------
    #
    # The machinery is :class:`WorldFloat` over
    # :class:`~shiny_mushroom.tile_clipboard.FloatController`, shared with the
    # level's Layer 2 painting mode. What is left here is what the gestures
    # mean: which of them land a float, which grid a point is read in, and
    # what the status bar says.

    def _spot_of(self, kind: Kind) -> Callable[[int, int], int | None]:
        """A kind's grid addressing: what index, if any, it keeps at a spot."""
        if kind is Kind.CELLS:
            return cell_spot
        return layer2_spot

    def _bounds_of(self, kind: Kind) -> tuple[int, int]:
        """A kind's grid size, in its own units -- what a float clamps to and
        a pointerless paste centres in."""
        if kind is Kind.CELLS or kind in TRANSFER_KINDS:
            return COLUMNS, ROWS
        return LAYER2_SIDE, 2 * LAYER2_SIDE

    @staticmethod
    def _side_of(kind: Kind) -> int:
        """A kind's grid step in pixels, for reading a point into it. A
        transfer's is the cell's: both tables hold a grid position."""
        return BLOCK if kind is Kind.CELLS or kind in TRANSFER_KINDS else TILE

    def _cancel_float(self) -> None:
        """Delete the float: what a move owed comes back, and the gesture's
        own count is what the status line says."""
        held = self._hand.held
        noun = COPY_NOUNS[self._hand.kind]
        if self._hand.cancel() is FloatStep.NOTHING:
            return
        assert held is not None
        self._status(
            f"Deleted {counted(len(held.holes), noun)}"
            if held.holes
            else "Removed the floating paste"
        )
        self._settle_selection()

    def _grab_float(self, point: QPoint) -> bool:
        """Take hold of the tile selection when ``point`` is on one of its
        tiles -- lifting a settled selection into a float first -- reporting
        whether the drag is now carrying it."""
        kind = self.selection.kind
        if kind not in (Kind.CELLS, Kind.WORDS) or not self.selection:
            return False
        if kind is Kind.WORDS and not self.document.layer2:
            return False
        if self._hand.held is not None and self._hand.kind is not kind:
            return False
        side = self._side_of(kind)
        gx, gy = point.x() // side, point.y() // side
        index = self._spot_of(kind)(gx, gy)
        if index is None or index not in self.selection.keys:
            return False
        self._hand.kind = kind
        self._hand.take(gx, gy)
        return True

    def _float_hover(self, point: QPoint) -> None:
        """Show the carried float under the pointer."""
        side = self._side_of(self._hand.kind)
        self._hand.hover(point.x() // side, point.y() // side)

    def _settle_float(self) -> None:
        """Write the carried float where the drag left it, and put everything
        that reads the selection back in step."""
        if self._hand.settle() is not FloatStep.NOTHING:
            self._settle_selection()
