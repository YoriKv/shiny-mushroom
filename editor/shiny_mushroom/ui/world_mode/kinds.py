"""What a world-map selection's keys mean, and the tables each kind is a row of.

The vocabulary the mode and every one of its mixins speak
(:mod:`shiny_mushroom.ui.world_mode`): which **kind** of thing a selection
holds, the record that holds it, and the sets of kinds the gestures branch on
-- which are rows of a transfer table, which exist only on the events view,
which are drawn as marks. Kept apart from the mode so a mixin can ask the
question without importing the class it is mixed into, exactly as
:mod:`shiny_mushroom.ui.window.modes` does for the window.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, auto

from shiny_mushroom.ui.overworld_transfers import (
    EXITS,
    WARPS,
    TransferTable,
)
from shiny_mushroom.ui.tile_palette import (
    STAMP_TABS,
    PaletteTab,
)


class Kind(Enum):
    """What a selection's keys mean -- which part of the map they index."""

    CELLS = auto()  # Layer 1 16x16 cells, keyed by cell_index
    WORDS = auto()  # Layer 2 words, keyed by layer2_index
    STAMPS = auto()  # placements, keyed by the sheet offsets of their blocks
    SPRITES = auto()  # sprite slots
    WARPS = auto()  # star and pipe warp entries, keyed by table entry
    EXITS = auto()  # path-exit entries, keyed by table entry
    SILENT = auto()  # silent-tile slots, keyed by slot
    DESTROY = auto()  # destroyed-tile slots, keyed by slot
    SUBS = auto()  # pass-1 substitution rows, keyed by event


@dataclass(frozen=True)
class Selection:
    """What is held: one kind at a time, however many keys.

    One kind rather than a mixed bag, because every consumer -- the ants, the
    properties panel, an attribute edit -- answers per kind, and a marquee
    that could catch two kinds would need a rule for what an edit to "the
    selection" means. Emptiness keeps the old spelling: ``if self.selection``.
    """

    kind: Kind
    keys: frozenset[int]

    def __bool__(self) -> bool:
        return bool(self.keys)


#: Holding nothing. The kind is arbitrary -- an empty selection has none.
EMPTY_SELECTION = Selection(Kind.CELLS, frozenset())


#: The two kinds that are rows of a transfer table -- the star and pipe warps,
#: and the path exits. One mode edits both, on one tab and one picture: what
#: makes them two *kinds* rather than one is that the tables number their
#: entries apiece, so a key means nothing without saying whose it is.
TRANSFER_KINDS = frozenset({Kind.WARPS, Kind.EXITS})


#: Which table each transfer kind is a row of -- the descriptor that answers
#: where an entry triggers and lands, what a move of it commits, and the hues
#: it is drawn in (:mod:`shiny_mushroom.ui.overworld_transfers`).
TRANSFER_TABLES = {Kind.WARPS: WARPS, Kind.EXITS: EXITS}


#: What an undo step calls one key of each kind -- "Move Warp", "Delete
#: Silent Tile". Both tilemaps' keys are called tiles -- a Layer 2 word is
#: still a "Tile" on the undo stack -- since which layer the edit was on is
#: what the Editing row already says.
STEP_NOUNS = {
    Kind.CELLS: "Tile",
    Kind.WORDS: "Tile",
    Kind.STAMPS: "Placement",
    Kind.SPRITES: "Sprite",
    Kind.WARPS: "Warp",
    Kind.EXITS: "Path Exit",
    Kind.SILENT: "Silent Tile",
    Kind.DESTROY: "Destroyed Tile",
    Kind.SUBS: "Substitution",
}


def step_noun(kind: Kind, count: int = 1) -> str:
    """:data:`STEP_NOUNS` for ``count`` keys of ``kind``: plural past one."""
    noun = STEP_NOUNS[kind]
    return noun if count == 1 else f"{noun}s"


def kind_of(table: TransferTable) -> Kind:
    """Which kind a marker of ``table`` is selected as -- :data:`TRANSFER_TABLES`
    read the other way, by identity, since a table is a descriptor rather
    than a value."""
    return Kind.EXITS if table is EXITS else Kind.WARPS


#: The kinds whose marquee is drawn while it is being swept.
#:
#: A box is worth drawing where the box and the selection are different
#: things: it reaches across the picture by the pixel and catches whichever
#: *records* it touches -- a placement does not fill the tilemap it sits on --
#: so it has to be visible while the ants are somewhere else. Boxing a
#: **tilemap** -- Layer 1's cells, Layer 2's words -- is not that. Every spot
#: inside the box is caught, so the ants already outline the box itself and a
#: second rectangle in another colour is one statement drawn twice.
BOXED_KINDS = frozenset({Kind.SPRITES, Kind.STAMPS, Kind.WARPS, Kind.EXITS})


#: The kinds whose records are drawn as **marks** over the picture rather than
#: being cells of it -- a sprite's marker, a transfer's outlined trigger, an
#: event table's slot -- so the ants ride the marks, a drag's included.
MARKED_KINDS = frozenset(
    {Kind.SPRITES, Kind.WARPS, Kind.EXITS, Kind.SILENT, Kind.DESTROY, Kind.SUBS}
)


#: The tabs each kind is selected and edited on -- one kind per Editing row,
#: the stamps' row standing for both sheet tabs.
LAYER_TABS = {
    Kind.CELLS: (PaletteTab.LAYER1,),
    Kind.WORDS: (PaletteTab.LAYER2,),
    Kind.STAMPS: STAMP_TABS,
    Kind.SPRITES: (PaletteTab.SPRITES,),
    Kind.WARPS: (PaletteTab.TRANSFERS,),
    Kind.EXITS: (PaletteTab.TRANSFERS,),
    # The other two event tables are edited in the same mode as the stamps:
    # their slots are the Events row's records, marked and reached only there.
    Kind.SILENT: STAMP_TABS,
    Kind.DESTROY: STAMP_TABS,
    Kind.SUBS: STAMP_TABS,
}


#: The kinds whose records exist only on the events view -- the placements
#: drawn by the replay, and the two event tables' slot marks beside them. A
#: selection of any goes down with the view: its keys mean nothing on the
#: base map.
EVENTS_VIEW_KINDS = frozenset({Kind.STAMPS, Kind.SILENT, Kind.DESTROY, Kind.SUBS})
