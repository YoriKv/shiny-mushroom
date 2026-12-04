"""What the properties panel and the status line say about what is held or
pointed at.

The panel describes the selection -- one record's editable fields, or a
readout of several -- and the status line the spot under the pointer, both
read off the same document the picture is drawn from, so nothing is described
that the pixels are not showing. The placements' descriptions live with the
records that name them (:mod:`shiny_mushroom.ui.world_mode.records`).

A mixin of :class:`~shiny_mushroom.ui.overworld_mode.OverworldMode`, on the
terms :mod:`shiny_mushroom.ui.world_mode` sets: no state of its own.
"""

from __future__ import annotations

from shiny_mushroom.hexnum import hexnum, hexspot
from shiny_mushroom.overworld_checks import cell_properties
from shiny_mushroom.overworld_events import stamp_uses
from shiny_mushroom.overworld_fields import (
    CellWalk,
    DestroyRow,
    ExitEntry,
    Layer2Entry,
    SilentRow,
    SpriteSlot,
    SubsRow,
    WarpEntry,
    all_silent_row_fields,
    all_subs_row_fields,
    cell_readouts,
    destroy_row_fields,
    exit_entry_fields,
    layer2_fields,
    link_fields,
    load_path_action,
    sprite_fields,
    walk_fields,
    warp_entry_fields,
)
from shiny_mushroom.overworld_geometry import cell_at, cell_place, stacked_tile
from shiny_mushroom.overworld_regions import exit_entry_at, warp_entry_at
from shiny_mushroom.tilemap_word import (
    CHAR_MASK,
    PALETTE_MASK,
    PALETTE_SHIFT,
    PRIORITY_MASK,
    X_FLIP_MASK,
    Y_FLIP_MASK,
)
from shiny_mushroom.ui.world_mode.kinds import (
    TRANSFER_KINDS,
    TRANSFER_TABLES,
    Kind,
)
from shiny_mushroom.words import counted

#: What the properties panel says with a map up and nothing picked.
NOTHING_SELECTED = "Click a tile of the map to see what it is."


class Describing:
    """:class:`~shiny_mushroom.ui.overworld_mode.OverworldMode`'s words: the
    panel's and the status line's."""

    def _described_at(self, kind: Kind, index: int) -> str:
        """The status line for the spot under the pointer."""
        if kind in TRANSFER_KINDS:
            table = TRANSFER_TABLES[kind]
            x, y = table.trigger(self.document, index)
            return (
                f"{table.noun} {hexnum(index)}  {hexspot(x, y)} -> "
                f"{table.landing_place(self.document, index)}"
            )
        if kind is Kind.WORDS:
            word = self.document.layer2_entry(index) if self.document.layer2 else 0
            spot = hexspot(*stacked_tile(index))
            return "  ".join([spot, *self._word_parts(word)])
        if kind is Kind.STAMPS:
            places = len(
                stamp_uses(self._placements_shot(), self._shown_events()).get(index, ())
            )
            named = f"sheet byte {hexnum(index, 3)}"
            return "  ".join(
                [
                    named,
                    *self._word_parts(self.document.sheet_word(index)),
                    counted(places, "place"),
                ]
            )
        x, y = cell_at(index)
        return f"{hexspot(x, y)}  tile {hexnum(self.shown_tiles[index])}"

    @staticmethod
    def _word_parts(word: int) -> list[str]:
        parts = [
            f"tile {hexnum(word & CHAR_MASK, 3)}",
            f"pal {(word & PALETTE_MASK) >> PALETTE_SHIFT}",
        ]
        if word & X_FLIP_MASK:
            parts.append("X flip")
        if word & Y_FLIP_MASK:
            parts.append("Y flip")
        if word & PRIORITY_MASK:
            parts.append("priority")
        return parts

    def _describe_selection(self) -> None:
        if not self.ready or self._panel_commit:
            return
        if not self.selection:
            self._properties.show_nothing(NOTHING_SELECTED)
            return
        if self.selection.kind is Kind.WORDS:
            self._describe_words()
            return
        if self.selection.kind is Kind.STAMPS:
            self._describe_stamps()
            return
        if self.selection.kind is Kind.SPRITES:
            self._describe_sprites()
            return
        if self.selection.kind in TRANSFER_KINDS:
            self._describe_transfers()
            return
        if self.selection.kind is Kind.SILENT:
            self._describe_silent()
            return
        if self.selection.kind is Kind.DESTROY:
            self._describe_destroy()
            return
        if self.selection.kind is Kind.SUBS:
            self._describe_subs()
            return
        if len(self.selection.keys) == 1:
            assert self._snapshot is not None
            (index,) = self.selection.keys
            heading, rows = cell_properties(self.document, self._snapshot, index)
            if self._described_cell() == index:
                # A level cell with the walk table in hand, or a warp or
                # exit trigger: the same facts, with the editable rows --
                # walk directions, destination picks -- in place.
                record = CellWalk(
                    self.document,
                    index,
                    self._level_events_table(),
                    self.levels,
                )
                self._properties.show_fields(heading, self._cell_fields(record), record)
                return
            self._properties.show_properties(heading, rows)
            return
        spots = sorted(cell_at(index) for index in self.selection.keys)
        columns = 1 + max(x for x, _ in spots) - min(x for x, _ in spots)
        rows_tall = 1 + max(y for _, y in spots) - min(y for _, y in spots)
        distinct = {self.document.tile(index) for index in self.selection.keys}
        self._properties.show_properties(
            "World map",
            [
                ("Selected", f"{len(self.selection.keys)} cells"),
                ("Extent", f"{columns} x {rows_tall}"),
                ("Tiles", f"{len(distinct)} distinct"),
            ],
        )

    def _describe_words(self) -> None:
        """One or many Layer 2 words: the editable attribute fields."""
        entry = Layer2Entry(self.document, self.selection.keys)
        if len(self.selection.keys) == 1:
            (index,) = self.selection.keys
            heading = f"Layer 2 word {hexspot(*stacked_tile(index))}"
        else:
            heading = f"{len(self.selection.keys)} Layer 2 words -- edits apply to all"
        self._properties.show_fields(heading, layer2_fields(entry), entry)

    def _describe_transfers(self) -> None:
        """One warp or path-exit entry with its editable trigger, its landing
        and the pick that moves it; a box's catch of several as a readout,
        since the entries are edited one each."""
        table = TRANSFER_TABLES[self.selection.kind]
        if len(self.selection.keys) > 1:
            entries = sorted(self.selection.keys)
            self._properties.show_properties(
                f"{len(entries)} {table.noun} triggers",
                [
                    ("Entries", ", ".join(hexnum(entry) for entry in entries)),
                    (
                        "Land at",
                        ", ".join(
                            table.landing_place(self.document, entry)
                            for entry in entries
                        ),
                    ),
                ],
            )
            return
        (entry,) = self.selection.keys
        x, y = table.trigger(self.document, entry)
        heading = (
            f"{table.noun.capitalize()} {hexnum(entry)} -- "
            f"triggers at {cell_place(x, y)}"
        )
        if self.selection.kind is Kind.EXITS:
            path_exit = ExitEntry(self.document, entry)
            self._properties.show_fields(
                heading, exit_entry_fields(path_exit), path_exit
            )
            return
        record = WarpEntry(self.document, entry)
        self._properties.show_fields(heading, warp_entry_fields(record), record)

    def _describe_silent(self) -> None:
        """The selected silent slot: the same editable columns its table row
        offers -- event, layer, X/Y in the layer's own grain, and the tile
        or block it places. A box's catch of several is a readout, as the
        sprites' is: the slots are edited one each."""
        if len(self.selection.keys) > 1:
            slots = sorted(self.selection.keys)
            events = sorted({self.document.silent_entry(slot)[0] for slot in slots})
            self._properties.show_properties(
                f"{len(slots)} silent slots",
                [
                    ("Slots", ", ".join(str(slot) for slot in slots)),
                    ("Events", ", ".join(hexnum(event) for event in events)),
                ],
            )
            return
        (slot,) = self.selection.keys
        record = SilentRow(self.document, slot)
        event = self.document.silent_entry(slot)[0]
        heading = f"Silent slot {slot} -- event {hexnum(event)}"
        self._properties.show_fields(heading, all_silent_row_fields(record), record)

    def _describe_destroy(self) -> None:
        """The selected destroyed-tile slot: its table row's columns --
        event, the cell, and the readouts for what stands there and what
        the demolition writes."""
        (slot,) = self.selection.keys
        record = DestroyRow(self.document, slot)
        event = self.document.destroy_entry(slot)[0]
        heading = f"Destroyed tile slot {slot} -- event {hexnum(event)}"
        self._properties.show_fields(heading, destroy_row_fields(record), record)

    def _describe_subs(self) -> None:
        """The selected event's substitution row: its table columns -- the
        cell, and the readouts for what stands there and what the swap
        writes."""
        (event,) = self.selection.keys
        record = SubsRow(self.document, event)
        heading = f"Tile substitution -- event {hexnum(event)}"
        self._properties.show_fields(heading, all_subs_row_fields(record), record)

    def _describe_sprites(self) -> None:
        """One sprite slot with its editable type and position; a marquee's
        catch of several as a readout, since the slots are edited one each."""
        if len(self.selection.keys) > 1:
            names = [
                self.document.sprite(slot).name for slot in sorted(self.selection.keys)
            ]
            self._properties.show_properties(
                f"{len(names)} sprite slots",
                [("Slots", ", ".join(str(s) for s in sorted(self.selection.keys)))]
                + [("Sprites", ", ".join(sorted(set(names))))],
            )
            return
        (slot,) = self.selection.keys
        record = SpriteSlot(self.document, slot)
        sprite = self.document.sprite(slot)
        heading = f"Sprite slot {slot} -- {sprite.name}"
        self._properties.show_fields(heading, sprite_fields(record), record)

    def _cell_fields(self, record: CellWalk) -> list:
        """One cell's panel rows: the walk fields where the cell is a
        numbered level, the bare readouts otherwise, whatever transfer the
        cell triggers appended -- see
        :func:`~shiny_mushroom.overworld_fields.link_fields` -- and, on a
        cell that loads a level, the button that traces its load path."""
        walk = self._walk_cell() == record.index
        fields = (
            walk_fields(record, open_level=self.open_level is not None)
            if walk
            else cell_readouts()
        ) + link_fields(record)
        if record.translevel:
            fields.append(load_path_action())
        return fields

    def _walk_cell(self) -> int | None:
        """The one selected cell whose walk directions are editable, or
        ``None``: the selection must be a single cell, the document must
        carry the table, and the cell must hold a numbered level -- an
        unnumbered translevel has no row in a per-translevel table."""
        if (
            not self.ready
            or self.selection.kind is not Kind.CELLS
            or len(self.selection.keys) != 1
            or not self.document.directions
        ):
            return None
        (index,) = self.selection.keys
        translevel = self.document.translevels[index]
        if not 0 < translevel < self.document.shape.directions:
            return None
        return index

    def _described_cell(self) -> int | None:
        """The one selected cell the panel shows *fields* for, or ``None``:
        a walk cell, or any cell that triggers a warp or a path exit."""
        if (
            not self.ready
            or self.selection.kind is not Kind.CELLS
            or len(self.selection.keys) != 1
        ):
            return None
        (index,) = self.selection.keys
        if (
            self._walk_cell() == index
            or warp_entry_at(self.document.warps, index) is not None
            or exit_entry_at(self.document.exits, index) is not None
        ):
            return index
        return None
