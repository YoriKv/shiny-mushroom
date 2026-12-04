"""Everything about editing the world map, given a canvas and two docks.

The world map mode's whole state machine, kept beside the window rather than in
it: the document and its history, the selection, the marquee, what is in hand,
and the picture. :class:`~shiny_mushroom.ui.main_window.MainWindow` owns *when*
this mode is active -- it swaps the canvas's picture and the docks' visibility
and routes gestures here while the world map is up -- and this class owns what
every gesture means once it arrives.

The canvas still owns no model: gestures arrive here as image-pixel points, and
everything painted goes back out as an image and overlays. The document is a
:class:`~shiny_mushroom.overworld.WorldMap` under the same identity contract as
a level, so :class:`~shiny_mushroom.history.History` carries it unchanged -- one
history over every part, which is what makes an undo take back whichever kind
of edit came last.

**Which layer a gesture edits follows the palette's tab, and nothing else.**
The Layer 1 tab selects and places 16x16 cells; the Layer 2 tab selects and
places 8x8 entries; the two stamp tabs select and place the event entry
table's placements; the Sprites tab selects and places the markers; the Warps/Exits
tab selects and drags the star and pipe warp triggers **and the path exits**,
which are rows of the game's own position tables and place nothing -- a
cartridge has as many of either as its code scans. Both tables are drawn
at once there, told apart by hue: the warp magenta and the exit teal the
map's key already spends on them. Each layer is scenery to the others, the
events view included -- it shows the placements drawn over the map, but what is
drawn never moves what a gesture edits. The toolbar's "Editing" box is the
same choice under another handle -- the window routes its picks to the tab.
What is armed is the dock's typed payload, so a click dispatches on what is
in hand rather than on bookkeeping of its own.

**The stamp sheets' contents are drawn elsewhere, on this document.** The
Map16 environment (Go > Map16 Tiles) puts either sheet on the canvas and
commits what it draws through :meth:`OverworldMode.commit_sheets`, so one
history, one dirty flag and one Ctrl+S span both, and an undo made on the
map reaches an edit made on a sheet. While it holds the canvas this mode
keeps its picture current and shows nothing (:meth:`OverworldMode.lend_canvas`).

Edits re-render locally -- only the cells that changed are patched -- so no
placement costs an emulator round trip.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import replace

from PySide6.QtCore import QObject, QPoint, QRect, QSize, Qt
from PySide6.QtGui import QImage

from shiny_mushroom.fields import Choice
from shiny_mushroom.hexnum import hexnum, hexspot
from shiny_mushroom.history import History
from shiny_mushroom.level import Blocks
from shiny_mushroom.level_geometry import BLOCK, TILE
from shiny_mushroom.map16_words import flipped_words, mirrored, mirrored_words
from shiny_mushroom.overworld import HARDWIRED_TRANSLEVELS, WorldMap, repointed
from shiny_mushroom.overworld_events import (
    REPLAYED_EVENTS,
    event_highlight_tiles,
    event_missed_tiles,
    replayed,
    replayed_steps,
)
from shiny_mushroom.overworld_fields import (
    DESTROY_ROW_DELETE,
    EXIT_PICK,
    EXIT_ROW_DELETE,
    LOAD_PATH,
    OPEN_LEVEL,
    PLACEMENT_DELETE,
    PLACEMENT_EVENT,
    PLACEMENT_ORDER,
    SILENT_ROW_DELETE,
    WARP_PICK,
    WARP_ROW_DELETE,
    CellWalk,
    DestroyRow,
    ExitEntry,
    Layer2Entry,
    SheetEntry,
    SilentRow,
    SpriteSlot,
    SubsRow,
    WarpEntry,
    all_silent_row_fields,
    all_subs_row_fields,
    destroy_row_fields,
    exit_entry_fields,
    layer2_fields,
    sprite_fields,
    warp_entry_fields,
)
from shiny_mushroom.overworld_geometry import (
    COLUMNS,
    LAYER2_SIDE,
    NO_EVENT,
    PAGE_ROWS,
    ROWS,
    SUBMAP_NAMES,
    TILEMAP_SIZE,
    block_side,
    cell_at,
    cell_index,
    cell_place,
    clamped_cell,
    layer2_at,
    layer2_cell,
    layer2_index,
    level_number,
    sheet_at,
    spawn_for_cell,
    submap_at,
    submap_region,
)
from shiny_mushroom.overworld_regions import (
    STOCK_SHAPE,
    MapShape,
    StampPlacements,
    decoded_placements,
    destroy_part,
    exits_part,
    warps_part,
)
from shiny_mushroom.overworld_render import (
    WorldPainters,
    changed_cells,
    changed_layer2,
    changed_sheet_bytes,
    layer2_thumbnails,
    sheet_block_raster,
    sheet_block_thumbnails,
    submap_page_cells,
    tile_thumbnails,
    world_blocks,
)
from shiny_mushroom.overworld_snapshot import OverworldSnapshot
from shiny_mushroom.overworld_sprite_table import (
    SPRITE_NAMES,
    WORLD_SPRITE_SLOTS,
    OverworldSprite,
    boo_offsets,
    smoke_positions,
    sprite_disabled_on,
)
from shiny_mushroom.tile_clipboard import (
    GridStamp,
    SelectionMark,
)
from shiny_mushroom.tilemap_word import Layer2Word
from shiny_mushroom.ui.canvas import (
    Canvas,
)
from shiny_mushroom.ui.canvas_view import CanvasView
from shiny_mushroom.ui.gestures import (
    block_center,
    box_between,
    grab_stamp,
)
from shiny_mushroom.ui.overworld_events import (
    RecordDrag,
    silent_all_at,
)
from shiny_mushroom.ui.overworld_picture import WorldPicture
from shiny_mushroom.ui.overworld_sprites import (
    SpriteDrag,
    clamped_pixel,
    glyph_image,
    markers,
    player_marker_image,
    slot_at,
    sprite_art_image,
)
from shiny_mushroom.ui.overworld_transfers import (
    EXITS,
    WARPS,
    TransferDrag,
    TransferMarker,
    TransferTable,
    marker_at,
)
from shiny_mushroom.ui.overworld_transfers import mark_image as transfer_mark_image
from shiny_mushroom.ui.overworld_transfers import markers as transfer_markers
from shiny_mushroom.ui.properties import PropertiesDock
from shiny_mushroom.ui.render import compose_stamp, raster_to_image
from shiny_mushroom.ui.tile_palette import (
    ICON,
    STAMP_TABS,
    Layer1Tile,
    PaletteTab,
    PlacementPick,
    SilentPick,
    SpritePick,
    TilePalette,
    TransferRow,
)
from shiny_mushroom.ui.world_marks import (
    EXIT_MARK_COLOR,
    WARP_MARK_COLOR,
)
from shiny_mushroom.ui.world_mode.clipboard import (
    Clipboard,
    TransferCopy,
    WorldClipboard,
    WorldFloat,
    layer2_spot,
    shared_y,
)
from shiny_mushroom.ui.world_mode.describe import NOTHING_SELECTED, Describing
from shiny_mushroom.ui.world_mode.kinds import (
    EMPTY_SELECTION,
    EVENTS_VIEW_KINDS,
    LAYER_TABS,
    TRANSFER_KINDS,
    TRANSFER_TABLES,
    Kind,
    Selection,
    kind_of,
    step_noun,
)
from shiny_mushroom.ui.world_mode.marks import (
    LANDING_CAP,
    SPAWN_MARK_COLOR,
    WALK_CLEAR_COLOR,
    WALK_SECRET_COLOR,
    Marks,
    focus_dim,
    focus_miss,
)
from shiny_mushroom.ui.world_mode.records import PlacementDrag, Records
from shiny_mushroom.ui.world_mode.rows import (
    Refusal,
    Room,
    RoomPricer,
    Rows,
)
from shiny_mushroom.words import counted

__all__ = [
    "EXIT_MARK_COLOR",
    "EXITS",
    "LANDING_CAP",
    "NO_EMPTY_SLOT",
    "NO_FOCUS_NOTE",
    "NO_VIEW_NOTE",
    "NOTHING_SELECTED",
    "SPAWN_MARK_COLOR",
    "UNSTAMPED_NOTE",
    "WALK_CLEAR_COLOR",
    "WALK_SECRET_COLOR",
    "WARP_MARK_COLOR",
    "Kind",
    "OverworldMode",
    "Refusal",
    "Room",
    "Selection",
    "focus_dim",
    "focus_miss",
    "hidden_here_note",
    "placed_by_code_note",
]


#: Where the mode gets the rows a level picker offers -- the window's, which
#: holds the tree that names the levels. See :attr:`OverworldMode.levels`.
LevelPicker = Callable[[], tuple[Choice, ...]]


#: The panel's delete actions, by the kind whose one selected record each
#: takes out of its table.
_ROW_DELETES = {
    SILENT_ROW_DELETE: Kind.SILENT,
    DESTROY_ROW_DELETE: Kind.DESTROY,
    WARP_ROW_DELETE: Kind.WARPS,
    EXIT_ROW_DELETE: Kind.EXITS,
}

#: The kinds whose panel is one record's fields: how the rows are described,
#: and the field record they are built on -- constructed over the document
#: and the one selected key.
_RECORD_PANELS: dict[Kind, tuple[Callable[..., list], type]] = {
    Kind.SPRITES: (sprite_fields, SpriteSlot),
    Kind.WARPS: (warp_entry_fields, WarpEntry),
    Kind.EXITS: (exit_entry_fields, ExitEntry),
    Kind.SILENT: (all_silent_row_fields, SilentRow),
    Kind.DESTROY: (destroy_row_fields, DestroyRow),
    Kind.SUBS: (all_subs_row_fields, SubsRow),
}


#: The refusal for a click on an unstamped tile while the events view is on.
UNSTAMPED_NOTE = "That tile is the base map's -- turn Overworld Events off to edit it."

#: The refusal for a stamp gesture with the events view down.
NO_VIEW_NOTE = (
    "The events view is down -- pick an event in the Event box to see stamps."
)

#: The refusal for a sheet block placed with no event focused.
NO_FOCUS_NOTE = "Focus one event in the Event box to add a placement to it."

#: The refusal for a sprite placement with nowhere to land.
NO_EMPTY_SLOT = "Every sprite slot is in use -- delete or retype one first."


def placed_by_code_note(sprite: OverworldSprite) -> str:
    """Why a slot whose type places itself does not move.

    Said on every gesture that would move it -- a drag, a nudge, the
    placement that put it there -- because the marker looks like every other
    marker and the panel's rows are one glance away: the gesture is where a
    person finds out, so it is where the reason belongs.
    """
    return (
        f"{sprite.name} is placed by its own code -- {sprite.placed_by_code}. "
        "The slot's position is never drawn."
    )


def hidden_here_note(name: str, framed: str, appears_on: Sequence[str]) -> str:
    """What a placement says when the framed map's own table hides the type
    just placed.

    Not a refusal: the placement is exactly what the cartridge allows, and
    the game would spend the slot the same way. The marker is drawn either
    way -- the editor hides none of them -- so what earns a line is that the
    console will not draw it on the map being looked at, which the marker
    alone cannot say.
    """
    if not appears_on:
        return (
            f"{name} is hidden on every map -- the slot is spent. Tick a map "
            "in Appears on to show it."
        )
    return (
        f"{name} does not appear on {framed} -- the game draws it on "
        f"{', '.join(appears_on)}. Tick {framed} in Appears on to show it here."
    )


#: One page of the map, in pixels -- what the canvas's screen grid divides at.
PAGE = QSize(COLUMNS * BLOCK, COLUMNS * BLOCK)


class OverworldMode(Records, Rows, Marks, Clipboard, Describing, QObject):
    """The world map's document, selection and gestures, behind the window.

    Assembled from the mixins in :mod:`shiny_mushroom.ui.world_mode`, each one
    subject of the mode; what is left here is the state, the view and the
    gesture dispatchers -- what decides which subject a gesture is about.
    """

    def __init__(
        self,
        canvas: Canvas,
        view: CanvasView,
        properties: PropertiesDock,
        palette: TilePalette,
        status: Callable[[str], None],
        changed: Callable[[], None],
    ) -> None:
        super().__init__()
        self._canvas = canvas
        self._view = view
        self._properties = properties
        self._palette = palette
        self._status = status
        #: Told after anything the window reflects elsewhere -- a commit, an
        #: undo, a save -- so action enablement and the title bar follow.
        self._changed = changed

        self._snapshot: OverworldSnapshot | None = None
        #: The block cache the framed map's palette draws from -- the shared
        #: submap page, and every offer the dock previews. Rebuilt per
        #: palette pick.
        self._painter: Blocks | None = None
        #: And the main map's, palette 0's, built once with the capture: the
        #: game only ever shows that page under its own colours, so framing a
        #: submap leaves it alone. See
        #: :class:`~shiny_mushroom.overworld_render.WorldPainters`.
        self._main_painter: Blocks | None = None
        self.history: History[WorldMap] | None = None
        self._shape: MapShape = STOCK_SHAPE
        self.selection: Selection = EMPTY_SELECTION
        self._marquee: tuple[QPoint, QPoint] | None = None
        self._marquee_from: frozenset[int] = frozenset()
        self._marquee_kind: Kind = Kind.CELLS
        #: A right drag in flight, grabbing a region to stamp with: where it
        #: began and where the pointer is, in image pixels. Its own state
        #: rather than :attr:`_marquee`'s, because the two gestures can never
        #: share a button and mean different things on release.
        self._stamp_grab: tuple[QPoint, QPoint] | None = None
        #: What is in hand, exactly as the palette armed it, and where the
        #: pointer is offering to put it -- a cell index for a Layer 1 tile, a
        #: Layer 2 entry index for a word, a pixel pair for a sprite.
        self._placing: (
            Layer1Tile | Layer2Word | SpritePick | PlacementPick | SilentPick | None
        ) = None
        self._placing_at: int | tuple[int, int] | None = None
        #: The armed thing's picture, for the ghost. A Layer 1 tile reuses its
        #: palette thumbnail; a Layer 2 word is rendered when armed.
        self._placing_image: QImage | None = None
        #: A paint stroke in progress: the document plus everything the drag
        #: has crossed, committed whole when the button comes up.
        self._stroke: WorldMap | None = None
        #: A tile paste or lift still in hand -- committed, but the one edit
        #: a drag may move, each move rewriting its single history step. See
        #: :class:`WorldFloat`.
        self._hand = WorldFloat(self)
        self._picture = WorldPicture()
        #: Whether another mode holds the canvas while this document is
        #: edited through it -- the Map16 environment drawing a stamp sheet.
        #: While lent, the picture and the marks are kept up to date and not
        #: shown; :meth:`activate` takes the canvas back.
        self._canvas_lent = False
        #: Whether the palette's tab was a stamp tab when it last changed --
        #: what tells leaving the stamps from a move between two other
        #: layers, which the events view has no business following. See
        #: :meth:`_tab_changed`.
        self._on_stamps = palette.tab in STAMP_TABS
        self._thumbnails: list[QImage] = []
        #: Whether what the dock offers still shows the colours the map does --
        #: see :meth:`recolour`, which is the one thing that lets them part.
        self._offers_stale = False
        #: The replayed parts the events twin was last drawn from, so an edit
        #: patches only what the replay disagrees about. ``None`` whenever the
        #: twin does not exist.
        self._replayed: tuple[bytes, bytes] | None = None
        #: The one event the events view is focusing, and the 8x8 tiles it owns
        #: on the shown picture -- everything else washes out while a focus
        #: is held. ``None`` shows every event undimmed.
        self._focus_event: int | None = None
        self._focus_tiles: tuple[int, ...] = ()
        #: The focused event's conditional targets that miss on this
        #: map, tinted rather than lit -- see `_refocus`.
        self._focus_missed: tuple[int, ...] = ()
        #: The entry-table row the focused event's animation preview is
        #: stopped after, or ``None`` with no preview up -- see
        #: :meth:`preview_event_step`.
        self._preview_step: int | None = None
        #: A record mid-drag -- a sprite marker, a placement, a warp
        #: or path-exit trigger, or an event table's slot -- committed once
        #: at release. One at a time, whichever kind: every drag answers
        #: :class:`~shiny_mushroom.ui.overworld_events.RecordDrag`, so the
        #: dispatchers never ask which. :meth:`_drag_as` answers a marker
        #: builder that wants its own kind.
        self._record_drag: RecordDrag | None = None
        #: Which entry-table rows the last stamp gesture named, as
        #: ``(event, entry)``. A click notes the one it hit and a box the
        #: ones it caught: a stamp selection's keys are *sheet bytes*, which
        #: cannot say which placement of a repeated sheet block was meant, so the
        #: gesture's own answer is kept beside them -- see
        #: :meth:`_held_placements`.
        self._placement_hits: frozenset[tuple[int, int]] = frozenset()
        #: The silent slots a box caught beside those placements -- the
        #: events' other records on the picture, ringed, listed and nudged
        #: with them. Slots caught alone are a silent-kind selection instead.
        self._silent_hits: frozenset[int] = frozenset()
        #: A destination pick in flight: which transfer table,
        #: its table entry, and the trigger cell whose panel started it. The
        #: next click on a cell retargets the entry there; Escape or a right
        #: click puts the gesture down like anything else in hand.
        self._picking_link: tuple[TransferTable, int, int] | None = None
        #: Test-run state, held for the session like the level editor's test
        #: start: where R put the spawn (a cell index, or None
        #: for the game's default), and which levels are marked complete --
        #: cell index to "the secret exit too". Cells rather than translevels,
        #: because an edit renumbers translevels under the marks.
        self.test_spawn: int | None = None
        self.completed: dict[int, bool] = {}
        #: Which map is framed -- the whole picture stays drawn, and the
        #: chosen map's region wears the frame and, for a submap, the camera
        #: hint -- and which submap's palette the picture is drawn with.
        #: Separate, because the palette can be picked on its own to preview
        #: a map under other colours.
        self._submap = 0
        self._region = QRect(*submap_region(0))
        self._palette_index = 0
        #: Whether a gesture frames for itself: with the flag up, a click or
        #: grab on another map's ground switches the frame (and so the
        #: palette) to that map before the gesture lands.
        self._auto_select = True
        #: Whether the sprite markers are drawn at all -- the sprite layer's
        #: own toggle, beside the two tile layers'.
        self._show_sprites = True
        #: Whether the framing marks are drawn -- the framed map's box, and
        #: a submap's border mask -- and whether the tile marks are. View
        #: toggles like the layers', held per session like them. The tile
        #: marks start down: they cover the map they describe, and are asked
        #: for when a path is the question rather than the picture.
        self._show_frame = True
        self._show_tile_marks = False
        #: The markers' pictures and boxes, per sprite number: the captured
        #: artwork where the cartridge answered one, drawn under the framed
        #: map's palette. A number outside these keeps the numbered glyph and
        #: its one-block box.
        self._sprite_images: dict[int, tuple[QImage, QPoint]] = {}
        self._sprite_boxes: dict[int, QRect] = {}
        #: The same artwork under palette 0, for the copies standing on the
        #: main map's page -- the same dict object while the main map is
        #: framed. See :meth:`_build_sprite_visuals`.
        self._main_sprite_images: dict[int, tuple[QImage, QPoint]] = {}
        #: The player's captured figure and its corner offset, for the spawn
        #: marker -- decoded once per capture, against the capture's own
        #: memories rather than the palette in effect, exactly as the level's
        #: marker is. ``None`` keeps the green box as the spawn mark.
        self._player_image: tuple[QImage, QPoint] | None = None
        #: The mode's own clipboard, like the window's for the level: what
        #: was copied outlives the selection it came from, and a reload. Only
        #: closing the cartridge drops it.
        self.clipboard: WorldClipboard | TransferCopy | None = None
        #: Where the pointer last was over the picture, for a paste to land
        #: under it. ``None`` whenever it is off the canvas.
        self._cursor: QPoint | None = None
        #: Whether a properties-panel edit is mid-commit -- see
        #: :meth:`commit_field` for why the describe must wait it out.
        self._panel_commit = False
        #: How a row added to one of the growable tables is priced against
        #: the cartridge's room -- the window's, which holds the project and
        #: its build; ``None`` while there is neither, when the stock
        #: cartridge's shape is all the mode can hold a table to.
        self.price_room: RoomPricer | None = None
        #: Where the Level picker on a level cell gets its rows -- the
        #: window's, the same list the toolbar's Level box is filled from;
        #: ``None`` while there is no cartridge tree to name them, when the
        #: picker falls back to bare numbers.
        self.level_choices: LevelPicker | None = None
        #: What a level cell's Level Load Path button asks for -- the
        #: window's, since the mode owns no windows. ``None`` leaves the
        #: button dead, which is what a headless test wiring none gets.
        self.open_load_path: Callable[[], None] | None = None
        #: What a level cell's Open Level button asks for -- the window's for
        #: the same reason, since the load replaces the document the canvas
        #: holds. ``None`` leaves the button dead, as above.
        self.open_level: Callable[[int], None] | None = None

        palette.armed.connect(self._armed)
        palette.tab_changed.connect(self._tab_changed)

    # -- state the window reads ----------------------------------------------

    @property
    def ready(self) -> bool:
        """Whether a map has been shown and gestures mean anything."""
        return self.history is not None

    @property
    def levels(self) -> tuple[Choice, ...]:
        """The rows a level picker offers, or empty with no tree behind it --
        what a :class:`~shiny_mushroom.overworld_fields.CellWalk` carries."""
        return self.level_choices() if self.level_choices is not None else ()

    @property
    def document(self) -> WorldMap:
        assert self.history is not None
        return self.history.level

    @property
    def snapshot(self) -> OverworldSnapshot | None:
        """The capture the mode stands on -- what a test run reads its ROM
        tables from. None until a map has been shown."""
        return self._snapshot

    @property
    def edited(self) -> bool:
        """Whether the map differs from what was loaded or last saved."""
        return self.history is not None and self.history.edited

    @property
    def image(self) -> QImage | None:
        """The picture as it stands -- what entering the mode shows."""
        return self._picture.image

    @property
    def shown_tiles(self) -> bytes:
        """The Layer 1 tilemap the canvas is showing: the replayed one while
        the events view is up, the document's otherwise.

        The one authority for every system that reads tiles beside the
        picture -- the tile marks, the status line -- so nothing describes a
        tile the pixels are not showing. Layer 2's twin authority is
        :meth:`_placements_shot`. The translevels stay the document's on either
        view: the game scans them from the pristine tilemap before any event
        replays.
        """
        if self._picture.showing_events and self._replayed is not None:
            return self._replayed[0]
        return self.document.tiles

    # -- showing a map --------------------------------------------------------

    def show(
        self,
        snapshot: OverworldSnapshot,
        tiles: bytes | None = None,
        layer2: bytes | None = None,
        sheets: bytes | None = None,
        sheet_props: bytes | None = None,
        sprites: bytes | None = None,
        directions: bytes | None = None,
        level_events: bytes | None = None,
        level_names: bytes | None = None,
        translevel_levels: bytes | None = None,
        events: StampPlacements | None = None,
        silent: bytes | None = None,
        destroy: bytes | None = None,
        subs: bytes | None = None,
        swaps: bytes | None = None,
        warps: bytes | None = None,
        exits: bytes | None = None,
        shape: MapShape | None = None,
        sprite_disable: Sequence[int] | None = None,
    ) -> None:
        """Take a snapshot and stand the mode up on it.

        The optional parts are the project's saved ones when there are any,
        so a saved edit reopens as the edit and the history's base is what is
        on disk -- the snapshot's own parts are the cartridge's. The sheet
        pair travels together: a caller with only half falls back to the
        snapshot for both, since the document refuses a lone half.

        ``shape`` is how many entries this cartridge's tables hold -- the
        window's, resolved from the base its ROM was built on. Every part is
        checked against it, so a capture or a saved fragment that does not fit
        this cartridge is refused here instead of being edited and written
        back short. ``None`` lets the parts decide, which is all a synthetic
        capture can claim.
        """
        self._snapshot = snapshot
        #: The cartridge's shape, kept for what the document's own cannot say:
        #: which tables grow on this cartridge (:attr:`MapShape.grows`) -- a
        #: synthetic capture's is the stock one.
        self._shape = shape if shape is not None else STOCK_SHAPE
        # Palette 0 explicitly rather than the capture's own CGRAM: the map
        # opens framed on the main map, and that is the palette every later
        # pick of it resolves to.
        cgrams = snapshot.submap_cgram or (snapshot.cgram,)
        self._main_painter = world_blocks(replace(snapshot, cgram=cgrams[0]))
        self._painter = self._main_painter
        if sheets is None or sheet_props is None:
            sheets, sheet_props = snapshot.event_sheets, snapshot.event_sheet_props
        if sprites is None:
            sprites = snapshot.sprite_slots
        # Whether the capture carried the table at all, not whether it is the
        # stock length: how many entries this cartridge has is what the capture
        # just read, and `WorldMap.read` is where the two are held to `shape`.
        if directions is None and snapshot.level_directions:
            directions = snapshot.level_directions
        if level_events is None and snapshot.level_events:
            level_events = snapshot.level_events
        if events is None and snapshot.event_entries and snapshot.event_pointers:
            events = decoded_placements(snapshot.event_entries, snapshot.event_pointers)
        if silent is None and snapshot.silent_tiles:
            silent = snapshot.silent_tiles
        # The substitution's two tables travel together, like the sheet pair:
        # the document refuses a lone half, so a caller with only one falls
        # back to the capture for both -- and a capture that answered only
        # half leaves the part absent rather than handing the document one.
        if subs is None or swaps is None:
            subs = snapshot.event_l1_locations
            swaps = snapshot.event_l1_from + snapshot.event_l1_to
        if not subs or not swaps:
            subs = swaps = b""
        if destroy is None:
            destroy = destroy_part(
                snapshot.destroy_before,
                snapshot.destroy_top,
                snapshot.destroy_bottom,
                snapshot.destroy_locations,
                snapshot.destroy_events,
                (shape or STOCK_SHAPE).destroy,
            )
        if warps is None:
            warps = warps_part(
                snapshot.warp_trigger_columns,
                snapshot.warp_trigger_rows,
                snapshot.warp_landings_x,
                snapshot.warp_landings_y,
            )
        if exits is None:
            exits = exits_part(
                snapshot.exit_triggers,
                snapshot.exit_landings,
                snapshot.exit_landing_cells,
            )
        document = WorldMap.read(
            tiles if tiles is not None else snapshot.tiles,
            layer2=layer2 if layer2 is not None else snapshot.layer2,
            # `or None`: a synthetic snapshot with no event capture leaves the
            # part absent rather than handing the document an empty pair.
            sheets=sheets or None,
            sheet_props=sheet_props or None,
            sprites=sprites or None,
            directions=directions or None,
            level_events=level_events or None,
            # No snapshot fallback: whether the captured words are the
            # editable format is a fact about the *target*, which the window
            # decides -- the J build's names are its own.
            level_names=level_names or None,
            translevel_levels=translevel_levels or None,
            events=events or None,
            silent=silent or None,
            destroy=destroy or None,
            subs=subs or None,
            swaps=swaps or None,
            sprite_disable=sprite_disable
            if sprite_disable is not None
            else snapshot.sprite_submap_disable or None,
            sprite_boo_offsets=boo_offsets(
                snapshot.sprite_boo_x_offsets, snapshot.sprite_boo_y_offsets
            )
            or None,
            sprite_smoke_positions=smoke_positions(
                snapshot.sprite_smoke_x_positions, snapshot.sprite_smoke_y_positions
            )
            or None,
            warps=warps,
            exits=exits,
            shape=shape,
        )
        self.history = History(document)
        self._reset_gestures()
        self._reset_framing()
        self._drop_focus()

        self._replayed = None
        self._picture.render(
            snapshot, document.tiles, document.layer2 or None, self._painters
        )
        if self._picture.showing_events:
            # The view survives a reload: the twin was just invalidated, so
            # it is drawn afresh from the new capture's replay.
            self._render_events()
        self._thumbnails = [
            raster_to_image(raster)
            for raster in tile_thumbnails(snapshot, painter=self._painter)
        ]
        self._palette.set_tiles(self._thumbnails)
        self._palette.set_layer2(self._draw_layer2)
        self._palette.set_stamps(
            self._draw_sheet_blocks if self.document.sheets else None
        )
        self._build_sprite_visuals()
        self._player_image = player_marker_image(snapshot.player())
        self._palette.set_sprites(self._sprite_offers())
        self._palette.set_transfers(self._transfer_offers())
        self.activate()
        self._changed()

    def forget(self) -> None:
        """Drop the held map: the cartridge it came from is going away.

        The palette empties too -- its thumbnails were drawn from that
        cartridge's graphics. The canvas is left alone: whoever closes the
        cartridge decides what it shows next.
        """
        self._snapshot = None
        self._painter = None
        self._main_painter = None
        self.history = None
        self._reset_gestures()
        self.test_spawn = None
        self.completed = {}
        self._reset_framing()
        self.clipboard = None
        self._cursor = None
        self._picture.forget()
        self._replayed = None
        self._drop_focus()
        self._thumbnails = []
        self._sprite_images = {}
        self._main_sprite_images = {}
        self._sprite_boxes = {}
        self._player_image = None
        self._palette.set_tiles([])
        self._palette.set_layer2(None)
        self._palette.set_stamps(None)
        self._palette.set_sprites([])
        self._palette.set_transfers([])
        self._view.set_hover_cursor(None)

    def _reset_gestures(self) -> None:
        """Put down everything a gesture holds -- the selection, a marquee, a
        grab, the hand, a drag, a destination pick. What showing a map and
        forgetting one both owe: neither leaves a gesture anything to be
        about."""
        self.selection = EMPTY_SELECTION
        self._marquee = None
        self._stamp_grab = None
        self._placing = None
        self._placing_at = None
        self._placing_image = None
        self._stroke = None
        self._hand.land()
        self._record_drag = None
        self._placement_hits = frozenset()
        self._silent_hits = frozenset()
        self._picking_link = None

    def _reset_framing(self) -> None:
        """Frame the main map under its own palette, with the view toggles
        at their starting positions."""
        self._submap = 0
        self._region = QRect(*submap_region(0))
        self._palette_index = 0
        self._show_sprites = True
        self._show_frame = True
        self._show_tile_marks = False

    def _drop_focus(self) -> None:
        """Put the events view's focus down, and the step preview with it --
        the preview is a reading of the focused event's animation."""
        self._focus_event = None
        self._focus_tiles = ()
        self._focus_missed = ()
        self._preview_step = None

    def _show_active_picture(self) -> bool:
        """Put the map on the canvas, with the page grid that goes with it
        -- and say whether there was one."""
        if self._picture.image is not None:
            self._canvas.set_image(self._picture.image)
            self._canvas.set_screen_size(PAGE)
            self._canvas.set_screen_notes(self._screen_notes())
            return True
        return False

    def activate(self) -> None:
        """Put this mode's picture and marks on the canvas.

        The window calls it on entering the mode; :meth:`show` calls it because
        showing a map *is* entering. The canvas is shared with the level, so
        nothing here runs while the mode is dormant -- the window routes
        gestures only while it is up.
        """
        self._canvas_lent = False
        if not self._show_active_picture():
            return
        self._refresh_marks()
        self._describe_selection()

    def lend_canvas(self) -> None:
        """Another mode is taking the canvas while this document stays
        editable through it: keep the picture and the marks current, show
        neither. :meth:`activate` takes the canvas back."""
        self._canvas_lent = True

    @property
    def canvas_lent(self) -> bool:
        return self._canvas_lent

    def commit_sheets(self, document: WorldMap, *, label: str) -> bool:
        """Make ``document`` -- this one with its stamp sheets edited -- the
        present, as one undo step called ``label`` with no selection mark: the Map16
        environment's way of drawing on a sheet, so the edit sits on the
        map's own history and an undo pressed over the map takes it back.
        Says whether anything was committed."""
        if self.history is None:
            return False
        before = self.history.level
        self._commit(document, label=label)
        return self.history.level is not before

    @property
    def framed_snapshot(self) -> OverworldSnapshot | None:
        """The capture under the framed submap's palette -- what every offer
        and the stamp sheets are drawn in."""
        if self._snapshot is None:
            return None
        cgrams = self.palette_cgrams
        index = max(0, min(self._palette_index, len(cgrams) - 1))
        if index == 0 or not cgrams:
            return self._snapshot
        return replace(self._snapshot, cgram=cgrams[index])

    # -- the events view -------------------------------------------------------

    @property
    def events_view(self) -> bool:
        """Whether the canvas shows the map with every event replayed."""
        return self._picture.showing_events

    def set_events_view(self, on: bool) -> None:
        """Show the map as an overworld load would build it -- every event
        replayed, or with a focus that one event alone -- or the base map
        the document edits.

        Every event rather than a save file's subset, because the capture
        never loads a save: a per-save view would be pretence; the focus is
        the deliberate exception, one event isolated by hand. Leaving the
        view puts down a stamp selection with it -- its keys mean nothing on
        the base map.
        """
        if not self.ready or on == self._picture.showing_events:
            return
        if not on:
            # The focus is a statement about the replayed picture, so it goes
            # down with the view.
            self._drop_focus()
        if on and not self._picture.has_events:
            self._render_events()
        elif on:
            # The twin may still hold another focus's replay -- bring it
            # back to the set this showing replays.
            self._retwin(self.document)
        image = self._picture.show_events(on)
        if image is not None:
            self._canvas.set_image(image)
        if not on and self.selection.kind in EVENTS_VIEW_KINDS and self.selection:
            self.selection = EMPTY_SELECTION
            self._settle_selection()
        else:
            # The tile marks read the shown tilemap, which the toggle just
            # swapped from under them.
            self._refresh_marks()
        self._changed()

    @property
    def focus_event(self) -> int | None:
        """The one event the events view is focusing, or ``None`` for all."""
        return self._focus_event

    def set_focus_event(self, event: int | None) -> None:
        """Show ``event`` alone on the events view, or back to every event.

        The view replays only the focused event, every other one left
        unrun, and everything the event itself does not touch washes out --
        so which tiles belong to it reads straight off the picture.
        Focusing turns the events view on -- the focus is a statement about
        the replayed picture -- and leaving the view puts the focus down.
        """
        if not self.ready:
            return
        if event is not None and not 0 <= event < REPLAYED_EVENTS:
            raise ValueError(f"no event {event:#x} to focus")
        if event == self._focus_event:
            if event is not None and not self._picture.showing_events:
                self.set_events_view(True)
            return
        self._focus_event = event
        # The step preview is a reading of one event's animation; it does
        # not survive the focus moving to another.
        self._preview_step = None
        if event is not None and not self._picture.showing_events:
            # The focus is set first, so the view goes up already replaying
            # the focused event alone.
            self.set_events_view(True)
            self._refocus()
        elif self._picture.has_events:
            if self._retwin(self.document) and self._picture.image is not None:
                self._canvas.set_image(self._picture.image)
        else:
            self._refocus()
        if event is None:
            self._status("Showing every event")
        else:
            said = (
                f"Focusing event {hexnum(event)} alone -- "
                f"{counted(len(self._focus_tiles), 'tile')} on the shown map"
            )
            if self._focus_missed:
                said += "; the red tint is a conditional write that misses here"
            self._status(said)
        self._refresh_marks()
        self._changed()

    def _shown_events(self) -> tuple[int, ...] | range:
        """The events the view replays: every one, or the focused event
        alone, the others left unrun."""
        if self._focus_event is None:
            return range(REPLAYED_EVENTS)
        return (self._focus_event,)

    @property
    def preview_step(self) -> int | None:
        """The entry-table row the animation preview is stopped after, or
        ``None`` with no preview up."""
        return self._preview_step

    def preview_event_step(self, entry: int | None) -> None:
        """Freeze the focused event's reveal animation just after row
        ``entry`` lands, or put the preview down with ``None``.

        The twin shows what the screen shows at that moment of the reveal:
        the demolition the event writes at its start, then the rows up to
        and including ``entry`` -- the later rows, the Layer 1 tile swap and
        the silent tiles, which the game runs after the animation, still to
        come. Only the replayed picture changes: the focus wash, the placement
        hit-tests and the use counts stay the whole event's, because the
        preview is a reading of the animation rather than a different shown
        set. Nothing to preview without a focused event.
        """
        if not self.ready:
            return
        if entry is not None and (
            self._focus_event is None
            or not 0 <= self._focus_event < len(self.document.events)
        ):
            return
        if entry == self._preview_step:
            return
        self._preview_step = entry
        if (
            self._picture.has_events
            and self._retwin(self.document)
            and self._picture.image is not None
        ):
            self._canvas.set_image(self._picture.image)
        # The tile marks read the shown tilemap, which the preview swaps.
        self._refresh_marks()
        if entry is None:
            if self._focus_event is not None:
                self._status(f"Event {hexnum(self._focus_event)} whole again")
        else:
            total = len(self.document.events[self._focus_event])
            self._status(
                f"Event {hexnum(self._focus_event)} stopped after reveal "
                f"{entry + 1} of {total} -- later rows, the tile swap and "
                f"the silent tiles still to come"
            )
        # The window shows where the preview stands -- the reveal cap over
        # the canvas -- so the two handles on it, that panel and the table's
        # row selection, each move the other.
        self._changed()

    def _refocus(self, document: WorldMap | None = None) -> None:
        """Recompute the tiles the focused event owns on the shown picture
        -- whole sheet blocks, not just the bytes that change the base."""
        if self._focus_event is None:
            self._focus_tiles = ()
            self._focus_missed = ()
            return
        assert self._snapshot is not None
        held = document if document is not None else self.document
        self._focus_tiles = event_highlight_tiles(
            held, self._snapshot, self._focus_event
        )
        lit = set(self._focus_tiles)
        # The lit tiles win where the two overlap: a stamped tile the event
        # owns outright is not also a refusal.
        self._focus_missed = tuple(
            index
            for index in event_missed_tiles(held, self._snapshot, self._focus_event)
            if index not in lit
        )

    def _replay_shown(self, source: WorldMap) -> tuple[bytes, bytes]:
        """The twin's parts: the shown events replayed whole, or -- with a
        step preview up -- the focused event's animation stopped early."""
        assert self._snapshot is not None
        if self._focus_event is not None and self._preview_step is not None:
            return replayed_steps(
                source, self._snapshot, self._focus_event, self._preview_step + 1
            )
        return replayed(source, self._snapshot, self._shown_events())

    def _render_events(self) -> None:
        """Draw the events twin from the document as it stands."""
        assert self._snapshot is not None
        tiles, layer2 = self._replay_shown(self.document)
        self._replayed = (tiles, layer2)
        self._picture.render_events(
            self._snapshot, tiles, layer2 or None, self._painters
        )

    def _retwin(self, source: WorldMap) -> bool:
        """Bring the events twin and the focus wash up to date with
        ``source`` and the shown event set; ``True`` when pixels changed.

        A fresh replay diffed against the last, patched cell by cell -- which
        is what lets a sheet edit, whose base cells never change, repaint
        every place the sheet block shows, and a focus switch repaint only what the
        events it added or dropped touch.
        """
        assert self._snapshot is not None
        fresh = self._replay_shown(source)
        stale, self._replayed = self._replayed, fresh
        # The focus follows the same document the twin was patched from,
        # so the wash never outlines a stale replay.
        self._refocus(source)
        twin_cells = self._parts_between(stale, fresh) if stale else []
        if not twin_cells:
            return False
        self._picture.repaint_events(
            self._snapshot,
            fresh[0],
            fresh[1] or None,
            twin_cells,
            self._painters,
        )
        return True

    # -- layers, submaps and palettes -----------------------------------------

    @property
    def layer1_shown(self) -> bool:
        return self._picture.layer1_shown

    @property
    def layer2_shown(self) -> bool:
        return self._picture.layer2_shown

    def set_layer1_shown(self, on: bool) -> None:
        """Draw the map with Layer 1 in or out of the picture."""
        self._set_layers(on, self._picture.layer2_shown)

    def set_layer2_shown(self, on: bool) -> None:
        """Draw the map with Layer 2 in or out of the picture."""
        self._set_layers(self._picture.layer1_shown, on)

    def _set_layers(self, layer1: bool, layer2: bool) -> None:
        if not self.ready or self._snapshot is None:
            return
        if (layer1, layer2) == (self._picture.layer1_shown, self._picture.layer2_shown):
            return
        self._picture.set_layers(layer1, layer2)
        self._redraw_everything()

    @property
    def submap(self) -> int:
        """The submap the toolbar last framed."""
        return self._submap

    @property
    def palette_index(self) -> int:
        """Which submap's palette the picture is drawn with."""
        return self._palette_index

    @property
    def _painters(self) -> WorldPainters:
        """The pair the picture is drawn from: the main map's page under
        palette 0, the shared submap page under the framed submap's."""
        assert self._main_painter is not None and self._painter is not None
        return WorldPainters(self._main_painter, self._painter)

    @property
    def palette_cgrams(self) -> tuple[bytes, ...]:
        """One CGRAM per submap when the capture carried them; the base
        capture's alone otherwise, so index 0 always answers."""
        if self._snapshot is None:
            return ()
        return self._snapshot.submap_cgram or (self._snapshot.cgram,)

    def go_to_submap(self, submap: int) -> None:
        """Frame ``submap``, under its own palette.

        The whole stacked picture stays drawn and editable -- every
        coordinate stays what it was, the selection survives, and every
        sprite marker keeps drawing. Framing is the main map's frame box,
        or a submap's border mask, over the chosen map's region, the view
        centred on it, and the palette following.
        """
        if not self.ready:
            return
        self._submap = submap
        self._region = QRect(*submap_region(submap))
        self.set_palette(min(submap, len(self.palette_cgrams) - 1))
        self._view.center_on(self._region.center())
        # The frame moved, even when the palette pick redrew nothing.
        self._refresh_marks()

    @property
    def auto_select(self) -> bool:
        """Whether gestures frame the map they land on."""
        return self._auto_select

    def set_auto_select(self, on: bool) -> None:
        self._auto_select = on

    def _auto_frame(self, point: QPoint) -> None:
        """Frame the map whose ground ``point`` is on, palette following and
        the view staying put -- the gesture is already looking there.

        Only while nothing is in hand: framing brings the palette, and a
        palette switch puts the hand down (see :meth:`set_palette`), which
        would cost a placement its brush mid-gesture -- and a destination
        pick its target, on the very click that was to retarget it.
        """
        if (
            not self._auto_select
            or self._placing is not None
            or self._picking_link is not None
        ):
            return
        if point.y() < PAGE_ROWS * BLOCK:
            submap = 0
        else:
            submap = submap_at(point.x(), point.y() - PAGE_ROWS * BLOCK)
        if submap == self._submap:
            return
        self._submap = submap
        self._region = QRect(*submap_region(submap))
        self.set_palette(min(submap, len(self.palette_cgrams) - 1))
        self._refresh_marks()
        # The window's bar shows the framed map; told so it follows.
        self._changed()

    @property
    def sprites_shown(self) -> bool:
        return self._show_sprites

    def set_sprites_shown(self, on: bool) -> None:
        """Draw the sprite markers, or put the whole sprite layer away.

        An overlay change only -- the markers sit in front of the picture --
        so no re-render. A held sprite selection goes down with the layer:
        ants around something invisible describe nothing.
        """
        if not self.ready or on == self._show_sprites:
            return
        self._show_sprites = on
        if not on and self.selection.kind is Kind.SPRITES and self.selection:
            self.selection = EMPTY_SELECTION
            self._settle_selection()
            return
        self._refresh_marks()

    @property
    def frame_shown(self) -> bool:
        return self._show_frame

    def set_frame_shown(self, on: bool) -> None:
        """Draw the framing marks -- the framed map's box and a submap's
        border mask -- or put them away. Overlays only, so no re-render."""
        if not self.ready or on == self._show_frame:
            return
        self._show_frame = on
        self._refresh_marks()

    @property
    def tile_marks_shown(self) -> bool:
        return self._show_tile_marks

    def set_tile_marks_shown(self, on: bool) -> None:
        """Draw the tile marks -- every level tile's walk arrows, every
        path tile's step, the warp boxes -- or put them away. Overlays
        only, like the frame."""
        if not self.ready or on == self._show_tile_marks:
            return
        self._show_tile_marks = on
        self._refresh_marks()

    @staticmethod
    def _screen_notes() -> dict[int, str]:
        """The page labels: the two pages named for what they are. The
        shared page stays "Submaps" whichever submap is framed -- all seven
        live on it, and the frame box already says which one is picked."""
        return {0: SUBMAP_NAMES[0], 1: "Submaps"}

    def set_palette(self, index: int) -> None:
        """Draw everything with submap ``index``'s palette.

        Everything, not just the map: the dock's thumbnails are offers of
        what a placement will draw, so they follow the palette too. What is
        armed is put down first -- its ghost was drawn under the old colours,
        and the dock's refill drops its held row anyway.
        """
        if not self.ready or self._snapshot is None:
            return
        cgrams = self.palette_cgrams
        index = max(0, min(index, len(cgrams) - 1))
        if index == self._palette_index:
            return
        self._palette_index = index
        self.stop_placing()
        # Only the shared page's cache moves: the main map keeps palette 0's,
        # which is the one the game ever shows it under -- see
        # :class:`~shiny_mushroom.overworld_render.WorldPainters`. Index 0 reuses
        # that cache rather than decoding the same graphics twice.
        self._painter = (
            self._main_painter
            if index == 0
            else world_blocks(replace(self._snapshot, cgram=cgrams[index]))
        )
        self._repaint_submap_page()
        self._refresh_offers()

    def recolour(self, snapshot: OverworldSnapshot, offers: bool = True) -> None:
        """Show the map already loaded under ``snapshot``'s colours.

        What a palette edit does to the world map: the document, the history
        and the selection are untouched -- only the CGRAMs the picture is
        coloured from have moved -- so this is a redraw and not a reload.

        Both painters go, unlike a palette *pick*: a colour edit can move the
        main map's page as well as the framed submap's, so there is no half of
        the picture that is known not to have changed.

        ``offers`` is what a **live preview** turns off. Everything the dock
        offers -- a thumbnail per tile, the sprite artwork, the 8x8 sheet, the
        ghost under the pointer -- is redrawn by :meth:`_refresh_offers`, and a
        colour dragged in the picker asks for this eight times a second. The
        map itself follows every frame; the offers catch up when the pick is
        finished, which is the one moment anybody looks at them. A sheet on
        the canvas holds its colours for the drag with them, rather than
        being swapped out for the map underneath.
        """
        if self._snapshot is None:
            return
        if snapshot is not self._snapshot:
            self._snapshot = snapshot
            cgrams = self.palette_cgrams
            index = max(0, min(self._palette_index, len(cgrams) - 1))
            self._main_painter = world_blocks(replace(snapshot, cgram=cgrams[0]))
            self._painter = (
                self._main_painter
                if index == 0
                else world_blocks(replace(snapshot, cgram=cgrams[index]))
            )
            self._player_image = player_marker_image(snapshot.player())
            self._redraw_everything()
            self._offers_stale = True
        # Asked even where the colours did not move, because a drag that ends
        # on the frame it started leaves the offers owing a redraw all the same.
        if offers and self._offers_stale:
            self._refresh_offers()
            self._offers_stale = False

    def _refresh_offers(self) -> None:
        """Redraw everything the dock offers, under the palette now in force.

        The thumbnails are offers of what a placement will draw, so they follow
        the colours exactly as the map does -- and so do the sprite markers and
        the 8x8 sheet, when one is up.
        """
        assert self._snapshot is not None
        self._thumbnails = [
            raster_to_image(raster)
            for raster in tile_thumbnails(self._snapshot, painter=self._painter)
        ]
        self._palette.set_tiles(self._thumbnails)
        self._palette.set_layer2(self._draw_layer2)
        self._palette.set_stamps(
            self._draw_sheet_blocks if self.document.sheets else None
        )
        self._build_sprite_visuals()
        self._palette.set_sprites(self._sprite_offers())
        if self._placing is not None:
            # The ghost under the pointer is an offer too -- it previews what
            # a click will draw -- so it follows the colours with the rest,
            # and after the thumbnails it may be taken from.
            self._placing_image = self._ghost_for(self._placing)
            # And the dock is told what is still in hand: the setters above
            # drop it, which is right when the offer itself changed and
            # wrong here, where the same tiles came back in new colours.
            # Otherwise the panel shows nothing held while a click still
            # places.
            self._palette.hold(self._placing)
        self._refresh_marks()

    def _build_sprite_visuals(self) -> None:
        """Decode the capture's sprite artwork, once per palette the picture
        is drawn under.

        Two sets, because the picture is drawn under two palettes: the
        main-map half's markers wear palette 0's colours like the page they
        stand on, and the shared half's the framed submap's. One set while
        the main map is framed, where the two palettes are the same one.

        The boxes come off the framed set alone -- they are what a click is
        tested against, and a marker's reach is its tiles' geometry, which no
        palette moves.
        """
        self._sprite_images = {}
        self._main_sprite_images = {}
        self._sprite_boxes = {}
        if self._snapshot is None:
            return
        art = self._snapshot.sprite_tiles()
        cgrams = self.palette_cgrams
        cgram = cgrams[self._palette_index] if cgrams else self._snapshot.cgram
        for number in art:
            made = sprite_art_image(number, art, self._snapshot.vram, cgram)
            if made is None:
                continue
            image, corner = made
            self._sprite_images[number] = (image, corner)
            self._sprite_boxes[number] = QRect(
                corner.x(), corner.y(), image.width(), image.height()
            )
        if self._palette_index == 0 or not cgrams:
            self._main_sprite_images = self._sprite_images
            return
        for number in art:
            made = sprite_art_image(number, art, self._snapshot.vram, cgrams[0])
            if made is not None:
                self._main_sprite_images[number] = made

    def _sprite_offers(self) -> list[tuple[int, QImage]]:
        """The sprites tab's rows: every placeable number, pictured.

        Under the framed palette, like every other offer the dock makes: what
        a placement draws is a statement about the map being edited.
        """
        return [
            (number, self._marker_image(number))
            for number in range(1, len(SPRITE_NAMES))
        ]

    def _marker_image(self, sprite_id: int, main_half: bool = False) -> QImage:
        """What a marker (and the tab, and the ghost) shows for a number.

        ``main_half`` picks the main map's palette rather than the framed
        map's -- the marker copies standing on the top page, which is drawn
        under palette 0 whatever is framed.
        """
        held = (self._main_sprite_images if main_half else self._sprite_images).get(
            sprite_id
        )
        return held[0] if held is not None else glyph_image(sprite_id)

    def _repaint_submap_page(self) -> None:
        """Redraw the shared submap page under the palette just picked.

        What a palette pick actually changes: the main map's page is drawn
        under palette 0 whatever is framed, so half the picture -- and the
        half above the one the pick is about -- cannot have moved. The runs
        land exactly what a whole render would have put there; see
        :func:`~shiny_mushroom.overworld_render.submap_page_cells`.

        The twin moves with the base while it is the picture on screen, and
        is dropped when it is not: it would be a page out of date in the old
        palette, and :meth:`set_events_view` draws it again on demand rather
        than a replay and a second render being paid for here.
        """
        assert self._snapshot is not None
        cells = submap_page_cells()
        self._picture.repaint(
            self._snapshot,
            self.document.tiles,
            self.document.layer2 or None,
            cells,
            self._painters,
        )
        if not self._picture.has_events:
            pass
        elif self._picture.showing_events and self._replayed is not None:
            self._picture.repaint_events(
                self._snapshot,
                self._replayed[0],
                self._replayed[1] or None,
                cells,
                self._painters,
            )
        else:
            self._picture.forget_events()
        self._show_active_picture()

    def _redraw_everything(self) -> None:
        """Render both buffers afresh and put the active one on the canvas."""
        assert self._snapshot is not None
        self._picture.render(
            self._snapshot,
            self.document.tiles,
            self.document.layer2 or None,
            self._painters,
        )
        # The render drops the twin. Drawn again only for a view that is
        # showing it -- one that is not gets it back from
        # :meth:`set_events_view`, which renders on demand, rather than
        # paying a replay and a second full render on every palette switch
        # for a picture nobody is looking at.
        if self._picture.showing_events:
            self._render_events()
        self._show_active_picture()

    # -- gestures, routed from the window -------------------------------------

    def clicked(self, point: QPoint, modifiers: Qt.KeyboardModifier) -> None:
        self._auto_frame(point)
        # Any click lands the floating paste: what follows is a new gesture,
        # and the float's one step is no longer the one being refined.
        self._hand.land()
        if self._picking_link is not None:
            # The pick lands first -- framing puts the hand down, and the
            # pick is what is in hand -- and then the frame follows the click
            # to the map it landed on, as it does for any other.
            self._finish_link_pick(point)
            self._auto_frame(point)
            return
        if modifiers & Qt.KeyboardModifier.AltModifier:
            self.pick_up(point)
            return
        if self._placing is not None:
            self._place(point, modifiers)
            return
        kind = self._active_kind()
        if kind in TRANSFER_KINDS:
            # Both tables are on the picture: the mark under the pointer is
            # which of them the click means, as it is for a drag and for the
            # status line. The tab's own kind decides only what a box catches.
            found = self._transfer_at(point)
            if found is not None:
                kind = kind_of(found.table)
        index = self._key_of(point, kind)
        if kind is Kind.STAMPS:
            # The four event tables stack on one picture, so a click there
            # answers with **one of the records under it** -- the topmost,
            # and the next one down when that is what is already held. The
            # selection is the row itself: a placement's sheet block of
            # bytes, a slot, an event. The sheet block's own bytes stay reachable
            # through the eyedropper and the Map16 environment's sheets.
            records = self._records_at(point)
            if records:
                self._select_record(self._cycled(records))
                if len(records) > 1:
                    self._say_cycling(records)
                return
            # Nothing of the document's own here. A stamped tile still
            # selects its sheet byte below -- a silent tile's sheet block on a
            # cartridge carrying no placements is the case that reaches it --
            # and the noted row goes down with the gesture that noted it.
            self._placement_hits = frozenset()
            self._silent_hits = frozenset()
        if index is None:
            if kind is Kind.STAMPS and self._tile_of(point) is not None:
                self._status(
                    UNSTAMPED_NOTE if self._picture.showing_events else NO_VIEW_NOTE
                )
            # A spot with nothing selectable on it -- an unstamped tile,
            # bare map on the sprites tab: a plain click holds nothing,
            # exactly as a click off the picture does. Shift keeps the
            # selection, as `clicked_away` keeps it.
            if not modifiers & Qt.KeyboardModifier.ShiftModifier and self.selection:
                self.selection = EMPTY_SELECTION
                self._settle_selection()
            return
        if (
            modifiers & Qt.KeyboardModifier.ShiftModifier
            and self.selection.kind is kind
        ):
            self.selection = Selection(kind, self.selection.keys ^ {index})
        else:
            self.selection = Selection(kind, frozenset({index}))
        self._settle_selection()

    def clicked_away(self, modifiers: Qt.KeyboardModifier) -> None:
        if modifiers & Qt.KeyboardModifier.ShiftModifier:
            return
        self._hand.land()
        self.selection = EMPTY_SELECTION
        self._settle_selection()

    def drag_begun(
        self,
        point: QPoint,
        modifiers: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier,
    ) -> None:
        self._auto_frame(point)
        if isinstance(self._placing, (SpritePick, PlacementPick, SilentPick)):
            # One sprite -- or one table row -- per click: a stroke of
            # thirteen slots or a row per crossed tile is never what a drag
            # means.
            self._place(point, Qt.KeyboardModifier.NoModifier)
            return
        if self._placing is not None:
            # A stroke: paint everything the drag crosses, on a working copy.
            # The document is untouched until the button comes up, so the
            # whole stroke is one undo step -- see :meth:`drag_ended`.
            self._stroke = self.document
            self._paint(point)
            return
        # A drag that takes hold of a Layer 1 or Layer 2 selection carries
        # it whole -- lifted into a float first when it is not one yet --
        # and one from anywhere else fixes a float where it sits. Shift
        # always boxes, the convention every selection here keeps.
        if not modifiers & Qt.KeyboardModifier.ShiftModifier and self._grab_float(
            point
        ):
            return
        self._hand.land()
        # A drag that takes hold of a marker moves the sprite -- the marquee
        # never catches one, so the two gestures cannot collide.
        slot = self._slot_at(point)
        if slot is not None:
            self.selection = Selection(Kind.SPRITES, frozenset({slot}))
            # Unless the type places itself: the drag would write a position
            # the game overwrites before it draws, so it is refused with the
            # reason rather than accepted and quietly undone by the console.
            placed = self.document.sprite(slot).placed_by_code
            if placed:
                self._status(placed_by_code_note(self.document.sprite(slot)))
            else:
                self._record_drag = SpriteDrag.begun(self.document, slot, point)
            self._settle_selection()
            return
        # A drag that takes hold of a trigger mark moves that entry of
        # whichever table it is a row of -- cell-grained, since both tables
        # hold a grid position.
        found = self._transfer_at(point)
        if found is not None:
            self.selection = Selection(kind_of(found.table), frozenset({found.entry}))
            self._record_drag = TransferDrag.begun(
                self.document, found.table, found.entry, point
            )
            self._settle_selection()
            return
        # A drag that takes hold of an event record moves it: a placement's
        # stamped sheet block, a silent slot's landing in its layer's own grain, a
        # destroyed-tile slot's or a substitution's cell like a warp trigger
        # -- one undo step at the drop. Which record is the one a click there
        # would take (:meth:`_grabbed_record`), so a row reached by clicking
        # down through an overlap is the row the drag then carries. Only in
        # stamp mode: a placement on the picture is scenery to every other layer,
        # so a Layer 2 drag under one boxes the tiles it crosses.
        #
        # With Ctrl a placement duplicates instead of moving: the copy joins
        # the focused event when one is held, the source's own otherwise.
        record = self._grabbed_record(point)
        self._placement_hits = frozenset()
        self._silent_hits = frozenset()
        if record is not None:
            drag = self._record_grabbed(record, point, modifiers)
            if drag is None:
                return
            self._record_drag = drag
            self._settle_selection()
            return
        if self._active_kind() is Kind.STAMPS and not self._picture.showing_events:
            # No placement is on the picture for a box to touch -- the same
            # answer a click there gives, for the same reason.
            self._status(NO_VIEW_NOTE)
            return
        self._marquee = (point, point)
        self._marquee_kind = self._active_kind()
        if (
            self._marquee_kind in TRANSFER_KINDS
            and self.selection.kind in TRANSFER_KINDS
            and modifiers & Qt.KeyboardModifier.ShiftModifier
        ):
            # Both transfer tables are on the picture, and a shift-box adds
            # to what is held: the table already selected is the one being
            # added to, whichever of the two a bare box would have caught.
            self._marquee_kind = self.selection.kind
        # A bare marquee replaces the selection, as a bare click does; shift
        # is what says "as well as", on box and click alike -- except over the
        # placements, where a click has no shift either: a placement is held whole
        # and two of them are two entry-table rows, not a bigger one.
        self._marquee_from = (
            self.selection.keys
            if modifiers & Qt.KeyboardModifier.ShiftModifier
            and self._marquee_kind is not Kind.STAMPS
            and self.selection.kind is self._marquee_kind
            else frozenset()
        )

    def drag_moved(self, point: QPoint) -> None:
        if self._stroke is not None:
            self._paint(point)
            return
        if self._hand.grab is not None:
            self._float_hover(point)
            return
        if self._record_drag is not None:
            # The mark tracks the pointer; the document waits for the release.
            self._record_drag = self._record_drag.moved(point)
            self._status(self._record_drag.said(self.document))
            self._refresh_marks()
            return
        if self._marquee is None:
            return
        self._marquee = (self._marquee[0], point)
        self.selection = self._boxed()
        self._settle_selection()

    def drag_ended(self, point: QPoint) -> None:
        if self._stroke is not None:
            self._paint(point)
            stroke, self._stroke = self._stroke, None
            # The tool stays in hand: a stroke is how many of one tile get
            # laid, and right-click or Escape is the way to put it down.
            self._commit(stroke, self._hand.mark(), label="Paint Tiles")
            return
        if self._hand.grab is not None:
            self._float_hover(point)
            self._settle_float()
            return
        if self._record_drag is not None:
            drag, self._record_drag = self._record_drag.moved(point), None
            appended = isinstance(drag, PlacementDrag) and drag.appends
            if appended:
                # A duplicate dropping: the new row appends, revealed last,
                # and is the row the selection then stands on.
                self._placement_hits = frozenset(
                    {(drag.event, len(self.document.events[drag.event]))}
                )
            self._commit(
                drag.applied(self.document),
                label="Duplicate Placement"
                if appended
                else f"Move {step_noun(self.selection.kind)}",
            )
            if appended:
                self._say_row_count(drag.event, "added", self.document.events)
            self._refresh_marks()
            self._describe_selection()
            return
        if self._marquee is None:
            return
        self._marquee = (self._marquee[0], point)
        self.selection = self._boxed()
        self._marquee = None
        self._settle_selection()

    def cursor_moved(self, point: QPoint) -> None:
        # Followed continuously so a paste can land under the pointer -- the
        # same reason the level editor notes it (see `MainWindow._note_pointer`).
        self._cursor = QPoint(point)
        # A marker under the pointer describes itself while the sprite layer
        # is being edited -- the same reach a click has -- unless something
        # is being placed.
        if self._placing is None:
            slot = self._slot_at(point)
            if slot is not None:
                sprite = self.document.sprite(slot)
                self._status(
                    f"slot {sprite.slot}  {sprite.name}  "
                    f"{hexspot(sprite.x, sprite.y, 3)}"
                )
                return
        if isinstance(self._placing, SpritePick):
            spot = (point.x(), point.y())
            if spot != self._placing_at:
                self._placing_at = spot
                self._refresh_marks()
            self._status(hexspot(point.x(), point.y(), 3))
            return
        if isinstance(self._placing, SilentPick):
            # A slot in hand lands where a slot of its layer can: a sheet
            # block on any tile, clamped like a placement; a Layer 1 write on a cell.
            spot = self._silent_ghost_spot(self._placing, point)
            if spot != self._placing_at:
                self._placing_at = spot
                self._refresh_marks()
            return
        if isinstance(self._placing, PlacementPick):
            # A sheet block in hand lands on any tile -- its ghost is the
            # block's own footprint, clamped to the page half like a
            # placement drag.
            drag = self._block_drop(self._placing, point)
            spot = (drag.tx, drag.ty)
            if spot != self._placing_at:
                self._placing_at = spot
                self._refresh_marks()
            self._status(hexspot(drag.tx, drag.ty))
            return
        kind = self._active_kind()
        if kind in TRANSFER_KINDS:
            # Both tables are on the picture at once, so what the pointer is
            # over is what gets described -- the tab's own kind only decides
            # which table a box would catch.
            found = self._transfer_at(point)
            if found is not None:
                kind = kind_of(found.table)
        index = self._key_of(point, kind)
        if kind is Kind.STAMPS and self._placing is None:
            said = self._record_status(point, index)
            if said is not None:
                self._status(said)
                return
        if index is None:
            if kind is Kind.SPRITES:
                # Bare map on the sprite layer: nothing to describe, but the
                # pointer is still somewhere a paste can land.
                self._status(hexspot(point.x(), point.y(), 3))
                return
            if kind in TRANSFER_KINDS:
                # Bare map in transfer mode: the cell, since a trigger is
                # dropped onto one and a landing picked on one.
                cell = self._cell_of(point)
                self._status("" if cell is None else cell_place(*cell_at(cell)))
                return
            if kind is Kind.STAMPS and self._tile_of(point) is not None:
                # A real tile, just not a stamped one: say so rather than
                # falling silent, and put the ghost down -- there is nothing
                # here a placement could be picked from.
                self._status(
                    UNSTAMPED_NOTE if self._picture.showing_events else NO_VIEW_NOTE
                )
                if self._placing_at is not None:
                    self._placing_at = None
                    self._refresh_marks()
                return
            self.cursor_left()
            return
        self._status(self._described_at(kind, index))
        if self._placing is not None:
            # The ghost sits on the tile under the pointer -- for a placement,
            # that is the use being pointed at, not the sheet byte behind it.
            spot = self._tile_of(point) if kind is Kind.STAMPS else index
            if spot != self._placing_at:
                self._placing_at = spot
                self._refresh_marks()

    def cursor_left(self) -> None:
        self._cursor = None
        self._status("")
        if self._placing_at is not None:
            self._placing_at = None
            self._refresh_marks()

    def right_clicked(self, point: QPoint | None) -> None:
        """The right button is the eyedropper: pick up what is under the
        pointer, and put the hand down where there is nothing to pick.

        One rule with two halves. A pick that fills the hand replaces
        whatever was in it, so the button re-arms as fast as it arms; a
        press that finds nothing -- the surround, a tab that arms nothing --
        is picking up nothing, which is how a tool is put down without
        finding a piece of map to do it over. A destination pick in hand is
        always put down first: it is a gesture, not a thing, and no pick
        replaces it. What cannot be armed but can be held -- a transfer
        entry -- is selected instead, as a plain click would select it.
        """
        if not self.ready:
            return
        if point is None or self._picking_link is not None:
            self.stop_placing()
            return
        if self.pick_up(point):
            return
        self.stop_placing()
        self.select_under(point)

    def right_drag_begun(self, point: QPoint) -> None:
        """A right drag grabs a region to stamp with, on the tile grids --
        cells, Layer 2 words. The record-shaped kinds
        have no region to grab, and a right drag over them stays nothing."""
        if not self.ready or self._grab_kind() is None:
            return
        self._stamp_grab = (QPoint(point), QPoint(point))
        self._refresh_marks()

    def right_drag_moved(self, point: QPoint) -> None:
        if self._stamp_grab is None:
            return
        self._stamp_grab = (self._stamp_grab[0], QPoint(point))
        self._refresh_marks()

    def right_drag_ended(self, point: QPoint) -> None:
        if self._stamp_grab is None:
            return
        start, _ = self._stamp_grab
        self._stamp_grab = None
        kind = self._grab_kind()
        if kind is None:
            self._refresh_marks()
            return
        armed = False

        def arm(stamp: GridStamp) -> None:
            # Through the palette's own arming, like the eyedropper: the
            # ghost and the hint follow as they do for a single pick. The
            # marks refresh on the way -- `_armed` settles the selection.
            nonlocal armed
            armed = True
            self._palette.arm(stamp)

        grab_stamp(
            box_between(start, point),
            self._side_of(kind),
            self._payload_at(kind),
            self.pick_up,
            arm,
        )
        if not armed:
            self._refresh_marks()

    def _grab_kind(self) -> Kind | None:
        """The tile grid a right drag would grab from, or ``None`` where the
        active kind keeps no grid of values -- sprites, stamps, transfers."""
        kind = self._active_kind()
        if kind is Kind.WORDS and not self.document.layer2:
            return None
        return kind if kind in (Kind.CELLS, Kind.WORDS) else None

    def _payload_at(self, kind: Kind) -> Callable[[int, int], object | None]:
        """What a grid spot holds under ``kind``, as the arming payload a
        stamp's leaf is -- what :func:`grab_stamp` sweeps the region with."""
        spot = self._spot_of(kind)

        def payload_at(x: int, y: int) -> object | None:
            index = spot(x, y)
            if index is None:
                return None
            if kind is Kind.CELLS:
                return Layer1Tile(self.document.tile(index))
            return Layer2Word(self.document.layer2_entry(index))

        return payload_at

    def select_under(self, point: QPoint) -> None:
        """Hold what is under ``point``, unless it is held already.

        What a right click falls back to when nothing there can be armed:
        the thing under the pointer is held -- exactly as a plain click
        would hold it -- and a selection the pointer is already on is kept
        whole, so a group is not collapsed to the one record the click
        landed on. Nothing under the pointer keeps the selection too:
        dropping one would be a gesture nobody made.
        """
        if not self.ready or self._placing is not None or self._picking_link:
            return
        kind = self._active_kind()
        if kind in TRANSFER_KINDS:
            found = self._transfer_at(point)
            if found is not None:
                kind = kind_of(found.table)
        if kind is Kind.STAMPS:
            records = self._records_at(point)
            if not records:
                return
            if self._selected_record() in records:
                return
        else:
            index = self._key_of(point, kind)
            if index is None:
                return
            if self.selection.kind is kind and index in self.selection.keys:
                return
        self.clicked(point, Qt.KeyboardModifier.NoModifier)

    # -- test-run setup -------------------------------------------------------

    def test_setup_at(self, point: QPoint, *, cycle: bool = False) -> None:
        """R at the pointer is test-run setup, as it is in the level editor:
        plain sets or clears the spawn, and ``cycle`` (Shift+R) on a level
        tile cycles whether it counts as already complete."""
        if not self.ready:
            return
        self._auto_frame(point)
        index = self._cell_of(point)
        if index is None:
            return
        if cycle:
            self._cycle_completed(index)
        else:
            self._toggle_spawn(index)
        self._refresh_marks()
        self._changed()

    def _toggle_spawn(self, index: int) -> None:
        """R over the marked cell clears it, like the level's start."""
        if self.test_spawn == index:
            self.test_spawn = None
            self._status("Test run starts at the game's own spawn")
            return
        self.test_spawn = index
        x, y = cell_at(index)
        spawn = spawn_for_cell(x, y)
        self._status(
            f"Test run starts at {hexspot(x, y)} on {SUBMAP_NAMES[spawn.submap]}"
        )

    def _cycle_completed(self, index: int) -> None:
        """Unmarked, complete, complete with the secret exit, unmarked."""
        translevel = self.document.translevels[index]
        if not translevel:
            self._status("Only a level tile can be marked complete")
            return
        level = self.document.level_of(translevel, bool(index & 0x400))
        if level is None:
            self._status("This tile's translevel is past the remap table")
            return
        state = self.completed.get(index)
        if state is None:
            self.completed[index] = False
            said = "complete"
        elif state is False:
            self.completed[index] = True
            said = "complete with the secret exit"
        else:
            del self.completed[index]
            self._status(f"Level {hexnum(level, 3)} no longer marked complete")
            return
        self._status(f"Level {hexnum(level, 3)} marked {said}{self._event_note(index)}")

    def _level_events_table(self) -> bytes:
        """The level-events rows everything event-shaped quotes: the
        document's where it carries them, the capture's otherwise."""
        if self.ready and self.document.level_events:
            return self.document.level_events
        return b"" if self._snapshot is None else self._snapshot.level_events

    def _event_note(self, index: int) -> str:
        """Which events a mark counts as already run, for the status line."""
        if self._snapshot is None:
            return ""
        translevel = self.document.translevels[index]
        events = self._level_events_table()
        if translevel >= len(events) or events[translevel] == NO_EVENT:
            return ""
        event = events[translevel]
        if self.completed.get(index):
            return f" -- events {hexnum(event)} and {hexnum(event + 1)} already run"
        return f" -- event {hexnum(event)} already run"

    def arrow(self, dx: int, dy: int) -> bool:
        """Nudge the selection by ``(dx, dy)``, in whatever unit the records
        it holds are kept in. Reports whether the key meant anything, so the
        window can let an idle press scroll.

        Each record moves in the grain its own table keeps: a sprite in map
        pixels, which is what its slot stores; a warp or path-exit trigger in
        **cells**; a placement in **8x8 tiles**, the grid its sheet block
        sits on; an event table's slot in whichever of the two its layer
        works in. Same rhythm throughout -- one a press, eight with Shift --
        because the step is a statement about the record and not about the
        picture.
        """
        if not self.ready or not self.selection:
            return False
        if self.selection.kind in TRANSFER_KINDS:
            return self._nudge_transfers(dx, dy)
        if self.selection.kind is Kind.STAMPS:
            return self._nudge_placements(dx, dy)
        if self.selection.kind is Kind.SILENT:
            return self._nudge_silent(dx, dy)
        if self.selection.kind is Kind.DESTROY:
            return self._nudge_destroy(dx, dy)
        if self.selection.kind is Kind.SUBS:
            return self._nudge_subs(dx, dy)
        if self.selection.kind is not Kind.SPRITES:
            return False
        document = self.document
        moved = False
        for slot in sorted(self.selection.keys):
            sprite = document.sprite(slot)
            # A self-placing type is nudged nowhere, for the reason a drag of
            # one is refused -- and the key is still claimed, so the map does
            # not scroll out from under a selection that meant to move.
            if sprite.placed_by_code:
                self._status(placed_by_code_note(sprite))
                continue
            moved = True
            document = document.sprite_moved(
                slot, clamped_pixel(sprite.x + dx), clamped_pixel(sprite.y + dy)
            )
        if moved:
            self._commit(
                document,
                label=f"Move {step_noun(Kind.SPRITES, len(self.selection.keys))}",
            )
        return True

    def _nudge_transfers(self, dx: int, dy: int) -> bool:
        """Move every selected trigger ``(dx, dy)`` cells, one undo step --
        the selection's own table, since a selection holds one kind.

        Held inside the picture per entry rather than refused as a group: a
        run of triggers walked into the edge should stop there, not stop the
        ones beside it moving. A path exit keeps its sub-cell offsets through
        the move, which is its table's rule and not this one's.
        """
        table = TRANSFER_TABLES[self.selection.kind]
        document = self.document
        for entry in sorted(self.selection.keys):
            x, y = table.trigger(document, entry)
            document = table.moved(document, entry, *clamped_cell(x + dx, y + dy))
        self._commit(
            document,
            label=f"Move {step_noun(self.selection.kind, len(self.selection.keys))}",
        )
        return True

    def escape(self) -> bool:
        """Escape means "put that down", then "hold nothing". Reports whether
        it meant anything, so the window can pass an idle press along.

        A destination pick is a gesture in hand like an armed tile, and is
        asked about first: arming one drops the hand it was armed from, so
        the selection it is about is all that is left to find otherwise --
        and putting *that* down would leave the pick armed, ready to
        retarget the entry on the next click nobody meant as one.
        """
        if self._picking_link is not None or self._placing is not None:
            self.stop_placing()
            return True
        if self.selection:
            # Putting the selection down is also what sets a floating paste.
            self._hand.land()
            self.selection = EMPTY_SELECTION
            self._settle_selection()
            return True
        return False

    # -- placement ------------------------------------------------------------

    def _armed(self, payload: object) -> None:
        image = self._ghost_for(payload)
        if image is None:
            return
        self._placing = payload
        self._placing_image = image
        self._placing_at = None
        self._hand.land()
        self.selection = EMPTY_SELECTION
        self._view.set_hover_cursor(Qt.CursorShape.CrossCursor)
        self._settle_selection()

    def _ghost_for(self, payload: object) -> QImage | None:
        """``payload``'s follow-the-pointer ghost, or ``None`` where it is
        nothing this mode places.

        Drawn from the capture and the palette in force, which is why it is
        asked again whenever those move (:meth:`_refresh_offers`) rather
        than only when the tool is picked up: the ghost is a promise about
        what a click will draw, and a stale one lies.
        """
        if isinstance(payload, Layer1Tile):
            if not 0 <= payload.number < len(self._thumbnails):
                return None
            return self._thumbnails[payload.number]
        if isinstance(payload, SpritePick):
            return self._marker_image(payload.sprite_id)
        if isinstance(payload, Layer2Word):
            assert self._snapshot is not None
            (raster,) = layer2_thumbnails(
                self._snapshot, [payload.word], painter=self._painter
            )
            return raster_to_image(raster)
        if isinstance(payload, PlacementPick):
            assert self._painter is not None
            return raster_to_image(
                sheet_block_raster(self.document, payload.sheet, self._painter)
            )
        if isinstance(payload, SilentPick):
            if payload.stamped:
                assert self._painter is not None
                return raster_to_image(
                    sheet_block_raster(self.document, payload.tile, self._painter)
                )
            if not 0 <= payload.tile < len(self._thumbnails):
                return None
            return self._thumbnails[payload.tile]
        if isinstance(payload, GridStamp):
            return self._stamp_image(payload)
        return None

    def _stamp_image(self, stamp: GridStamp) -> QImage:
        """The grabbed region's own picture, for the ghost: each leaf's
        thumbnail composed at its offset in the region
        (:func:`~shiny_mushroom.ui.render.compose_stamp`).

        A Layer 1 byte past the thumbnails -- a tile number the Map16 table
        has no block for -- leaves its spot of the ghost empty, as
        :meth:`_ghost_for` arms nothing for one picked alone: the ghost
        promises what a click will draw, and nothing is drawn for it.
        """
        words = isinstance(stamp.leaf, Layer2Word)
        side = TILE if words else BLOCK
        if words:
            assert self._snapshot is not None
            tiles = [
                raster_to_image(raster)
                for raster in layer2_thumbnails(
                    self._snapshot,
                    [leaf.word for _, _, leaf in stamp.entries],
                    painter=self._painter,
                )
            ]
        else:
            tiles = [
                self._thumbnails[leaf.number]
                if 0 <= leaf.number < len(self._thumbnails)
                else None
                for _, _, leaf in stamp.entries
            ]
        return compose_stamp(
            stamp.width,
            stamp.height,
            side,
            (
                (dx, dy, tile)
                for (dx, dy, _), tile in zip(stamp.entries, tiles, strict=True)
                if tile is not None
            ),
        )

    @property
    def armed(self) -> bool:
        """Whether a tool is in hand: a tile, a word, a sprite pick, a
        stamp -- or a destination pick, which is a gesture held the same
        way."""
        return self._placing is not None or self._picking_link is not None

    def stop_placing(self) -> None:
        """Put down what is in hand, if anything -- a destination pick
        included, which is a gesture in hand the way an armed tile is. The
        floating paste lands too: every caller means "the gesture is over"."""
        self._hand.land()
        if self._picking_link is not None:
            self._picking_link = None
            self._status("The destination pick was put down")
        if self._placing is None:
            return
        if self._stroke is not None:
            # A stroke abandoned mid-drag: the pixels painted for feedback
            # belong to a document that will never be committed.
            stroke, self._stroke = self._stroke, None
            self._redraw(stroke)
        self._placing = None
        self._placing_at = None
        self._placing_image = None
        self._palette.disarm()
        self._view.set_hover_cursor(None)
        self._refresh_marks()

    def _place(self, point: QPoint, modifiers: Qt.KeyboardModifier) -> None:
        placed = self._applied(self.document, point)
        if placed is None:
            return
        self._commit(placed, self._hand.mark(), label=self._placing_label())
        # Shift keeps the tool -- the level editor's convention -- and a plain
        # click places once.
        if not modifiers & Qt.KeyboardModifier.ShiftModifier:
            self.stop_placing()

    def _paint(self, point: QPoint) -> None:
        """One step of a stroke: the working copy gains this spot's tile and
        the picture follows, for feedback the document has not committed."""
        assert self._stroke is not None
        painted = self._applied(self._stroke, point)
        if painted is None or painted is self._stroke:
            return
        before, self._stroke = self._stroke, painted
        self._redraw(before, painted)

    def _placing_label(self) -> str:
        """What a placement of the thing in hand is called on the undo stack:
        the kind :meth:`_applied` lands it as."""
        held = self._placing
        if isinstance(held, SpritePick):
            return f"Place {step_noun(Kind.SPRITES)}"
        if isinstance(held, SilentPick):
            return f"Place {step_noun(Kind.SILENT)}"
        if isinstance(held, PlacementPick):
            # A pick adds an entry-table row: "Place Placement" says nothing.
            return f"Add {step_noun(Kind.STAMPS)}"
        if isinstance(held, GridStamp):
            return "Place Tiles"
        return "Place Tile"

    def _applied(self, to: WorldMap, point: QPoint) -> WorldMap | None:
        """``to`` with what is in hand placed under ``point``, or ``None``
        where there is nothing to land on -- a spot off the map, or, for a
        sprite, a map with no table.

        A Layer 2 word always lands on the map's own tilemap: the events
        view draws placements over it, but drawing is not editing -- the
        placements are edited in stamp mode.
        """
        assert self._placing is not None
        if isinstance(self._placing, SpritePick):
            if not to.sprites:
                self._status("This map carries no sprite table to place into.")
                return None
            slot = next(
                (
                    slot
                    for slot in range(WORLD_SPRITE_SLOTS)
                    if to.sprite(slot).sprite_id == 0
                ),
                None,
            )
            if slot is None:
                self._status(NO_EMPTY_SLOT)
                return None
            x = clamped_pixel(point.x())
            y = clamped_pixel(shared_y(point.y()))
            placed = to.sprite_replaced(slot, self._placing.sprite_id).sprite_moved(
                slot, x, y
            )
            self._say_if_hidden_here(placed.sprite(slot))
            return placed
        if isinstance(self._placing, Layer1Tile):
            index = self._cell_of(point)
            if index is None:
                return None
            return to.placed({index: self._placing.number})
        if isinstance(self._placing, GridStamp):
            return self._stamp_applied(to, self._placing, point)
        if isinstance(self._placing, SilentPick):
            return self._silent_placed(to, self._placing, point)
        if isinstance(self._placing, PlacementPick):
            if not to.events:
                self._status("This map carries no event placements to add to.")
                return None
            if self._focus_event is None:
                self._status(NO_FOCUS_NOTE)
                return None
            if self._no_placement_room(to):
                return None
            drag = self._block_drop(self._placing, point)
            # The new row appends, revealed last -- and becomes the
            # selection, so the panel opens on the placement just made.
            self._placement_hits = frozenset(
                {(self._focus_event, len(to.events[self._focus_event]))}
            )
            self._silent_hits = frozenset()
            self.selection = Selection(
                Kind.STAMPS,
                frozenset(
                    range(self._placing.sheet, self._placing.sheet + drag.side**2)
                ),
            )
            placed = to.placement_inserted(
                self._focus_event, self._placing.sheet, drag.destination
            )
            self._say_row_count(self._focus_event, "added", placed.events)
            return placed
        if not to.layer2:
            # A document that carries no Layer 2. The palette offers the tab
            # whatever the map holds, so the reach is refused here as the
            # sprite and stamp tables are above -- said, not raised.
            self._status("This map carries no Layer 2 to place into.")
            return None
        index = self._tile_of(point)
        if index is None:
            return None
        return to.layer2_placed({index: self._placing.word})

    def _stamp_applied(
        self, to: WorldMap, stamp: GridStamp, point: QPoint
    ) -> WorldMap | None:
        """``to`` with the grabbed region laid down, its top-left cell under
        ``point``. Which grid it lands on is the stamp's own -- the leaf type
        it was grabbed as -- not the tab's: a region of cells stays a region
        of cells wherever it is put down."""
        if isinstance(stamp.leaf, Layer1Tile):
            kind = Kind.CELLS
        elif to.layer2:
            kind = Kind.WORDS
        else:
            self._status("This map carries no Layer 2 to place into.")
            return None
        side = self._side_of(kind)
        spot = self._spot_of(kind)
        left, top = point.x() // side, point.y() // side
        changes: dict[int, int] = {}
        for dx, dy, leaf in stamp.entries:
            index = spot(left + dx, top + dy)
            if index is None:
                continue
            changes[index] = leaf.number if isinstance(leaf, Layer1Tile) else leaf.word
        if not changes:
            return None
        if kind is Kind.CELLS:
            return to.placed(changes)
        return to.layer2_placed(changes)

    def pick_up(self, point: QPoint) -> bool:
        """The eyedropper: put what is under the pointer in hand, on its tab,
        reporting whether anything was picked.

        Each layer picks its own, whatever the picture is showing: Layer 2
        picks the map's own entry even where a placement is drawn over it,
        and a stamp tab picks the whole sheet block behind the stamped tile, armed to be
        placed again. A sprite marker answers first on the sprite layer, as
        it does for a click; on the tile layers it is scenery.

        A map carrying no Layer 2 keeps every gesture on cells -- see
        :meth:`_active_kind` -- and the eyedropper with them. The transfer
        row has no eyedropper at all: its tab arms nothing, so there is no
        hand for one to fill, and ``False`` is how a right click there knows
        to fall back to selecting.
        """
        if self._palette.tab is PaletteTab.TRANSFERS:
            return False
        slot = self._slot_at(point)
        if slot is not None and self.document.sprite(slot).sprite_id:
            self._palette.pickup(SpritePick(self.document.sprite(slot).sprite_id))
            return True
        if self._palette.tab in STAMP_TABS:
            # A silent slot's mark answers first, as it does for a click: the
            # slot is copied whole -- layer, tile and event -- to be added
            # again, where a stamped sheet block alone would lose the record.
            silent = silent_all_at(self._silent_markers(), point)
            if silent:
                event, layer, _location, tile = self.document.silent_entry(
                    silent[0].slot
                )
                self._palette.pickup(SilentPick(layer & 1, tile, event))
                return True
            offset = self._sheet_byte_of(point)
            if offset is None:
                return False
            _block, row, column, _small = sheet_at(offset)
            side = block_side(offset)
            self._palette.pickup(PlacementPick(offset - (row * side + column)))
            return True
        if self._palette.tab is PaletteTab.LAYER2 and self.document.layer2:
            index = self._tile_of(point)
            if index is None:
                return False
            self._palette.pickup(Layer2Word(self.document.layer2_entry(index)))
            return True
        index = self._cell_of(point)
        if index is None:
            return False
        self._palette.pickup(Layer1Tile(self.document.tile(index)))
        return True

    # -- editable properties ---------------------------------------------------

    def _say_if_hidden_here(self, sprite: OverworldSprite) -> None:
        """Say where a just-placed sprite will actually draw, when that is not
        under the pointer.

        The marker is under the pointer whatever the framed map's table says,
        so this line is the only thing that tells the placement apart from
        one the console would show. A type that places itself says that
        instead, and says it whichever map is framed: the click chose a slot
        and a number, and nothing else about it took.
        """
        if sprite.placed_by_code:
            self._status(placed_by_code_note(sprite))
            return
        if not sprite_disabled_on(
            self.document.sprite_disable, sprite.sprite_id, self._submap
        ):
            return
        self._status(
            hidden_here_note(sprite.name, SUBMAP_NAMES[self._submap], sprite.appears_on)
        )

    def commit_field(self, key: str, value: int) -> None:
        """The properties panel edited ``key``: apply it to the selection.

        The same no-op discipline as the level's `_commit_field`: a value
        already in place commits nothing and refreshes nothing. The pick
        keys are the exception -- an :class:`~shiny_mushroom.fields.Action`
        carries no value, so they start the destination gesture instead.
        """
        if not self.ready:
            return
        if key in (WARP_PICK, EXIT_PICK):
            self._begin_link_pick(key)
            return
        if key == LOAD_PATH:
            if self.open_load_path is not None:
                self.open_load_path()
            return
        if key == OPEN_LEVEL:
            level = self._selected_cell_level()
            if self.open_level is not None and level is not None:
                self.open_level(level)
            return
        if key == PLACEMENT_DELETE:
            self._delete_placement()
            return
        if key == PLACEMENT_ORDER:
            self._reorder_placement(value)
            return
        if key == PLACEMENT_EVENT:
            self._rehome_placement(value)
            return
        if key in _ROW_DELETES:
            kind = _ROW_DELETES[key]
            if self.selection.kind is kind and len(self.selection.keys) == 1:
                (held,) = self.selection.keys
                self._delete_row(kind, held)
            return
        if self.selection.kind in _RECORD_PANELS and len(self.selection.keys) == 1:
            # The key is read once and bound: the record is built again after
            # the commit -- see the refresh at the end -- and has to be the
            # same record.
            (held,) = self.selection.keys
            describe, record = _RECORD_PANELS[self.selection.kind]

            def rebuild(document: WorldMap) -> object:
                return record(document, held)

            noun = step_noun(self.selection.kind)
        elif self.selection.kind in (Kind.WORDS, Kind.STAMPS):
            on_tiles = self.selection.kind is Kind.WORDS
            many = Layer2Entry if on_tiles else SheetEntry
            describe = layer2_fields if on_tiles else self._placement_fields

            def rebuild(document: WorldMap) -> object:
                # The keys read live rather than captured: a placement
                # field that swaps the block leaves the selection standing
                # on another block's bytes, re-read below before the panel
                # is refreshed.
                return many(document, self.selection.keys)

            noun = step_noun(self.selection.kind, len(self.selection.keys))
        elif self._described_cell() is not None:
            index = self._described_cell()
            level_events = self._level_events_table()
            describe = self._cell_fields

            def rebuild(document: WorldMap) -> object:
                return CellWalk(document, index, level_events, self.levels)

            noun = "Tile"
        else:
            return
        entry = rebuild(self.document)
        field = next((found for found in describe(entry) if found.key == key), None)
        if field is None:
            return
        edited = field.applied(entry, value)
        if edited is entry:
            return
        # The commit must not rebuild the panel: the edit arrived from one
        # of its widgets, and `_describe_selection`'s rebuild would delete
        # that widget inside its own signal -- Qt then walks back into the
        # dead spin box and crashes. Suppress the describe and refresh the
        # rows in place instead, which also keeps the keyboard in the box.
        self._panel_commit = True
        try:
            self._commit(edited.document, label=f"Edit {noun}")
        finally:
            self._panel_commit = False
        if self.selection.kind is Kind.STAMPS and self._placement_hits:
            # A placement field may have moved the row or swapped its block:
            # the selection is the rows it named, so its bytes are re-read
            # off them and the ants follow the footprint.
            self._reselect_placements()
            self._refresh_marks()
        refreshed = rebuild(self.document)
        self._properties.refresh(describe(refreshed), refreshed)

    def _delete_row(self, kind: Kind, key: int) -> None:
        """The panel's delete action on the one selected record of ``kind``:
        take it out of its table, through the table's own delete."""
        if kind in TRANSFER_KINDS:
            self.delete_transfer_row(kind, key)
        elif kind is Kind.SILENT:
            self.delete_silent_row(key)
        else:
            self.delete_destroy_row(key)

    def commit_table_field(
        self,
        record,
        fields_for,
        key: str,
        value: int,
        *,
        label: str,  # noqa: ANN001
    ) -> None:
        """A table editor committed one cell: apply it to the document, as a
        step called ``label`` -- the table's own name for an edit of it.

        Generic over any table whose rows are field records against the
        document -- the record and its fields function come from whoever
        opened the table, and the same no-op discipline as
        :meth:`commit_field` keeps an untouched cell out of the history.
        The panel refreshes through the commit's own settle, so a table
        edit on the selected trigger's row updates its "Warps to" too.
        """
        if not self.ready:
            return
        field = next((found for found in fields_for(record) if found.key == key), None)
        if field is None:
            return
        edited = field.applied(record, value)
        if edited is record:
            return
        self._commit(edited.document, label=label)

    def show_cell(self, index: int) -> None:
        """A table's row click: put the ants on the cell at ``index`` and
        bring it into view -- the panel describes the cell through the
        selection's own settle."""
        if not self.ready or not 0 <= index < TILEMAP_SIZE:
            return
        self.selection = Selection(Kind.CELLS, frozenset({index}))
        self._settle_selection()
        self._view.center_on(block_center(*cell_at(index)))

    def show_transfer_trigger(self, kind: Kind, entry: int) -> None:
        """A transfer table's row click: ``entry``'s trigger cell, shown --
        an entry the document does not carry is refused, not read off the
        end."""
        table = TRANSFER_TABLES[kind]
        if not self.ready or not 0 <= entry < table.entries(self.document):
            return
        self.show_cell(cell_index(*table.trigger(self.document, entry)))

    def select_transfer(self, row: TransferRow) -> None:
        """The Warps/Exits tab's row pick: select that entry and bring its
        trigger into view.

        The tab's rows are how an entry parked under a placement or a page
        away is reached at all, so the pick moves the view as a table's row
        click does -- and selects the *entry*, since that is what the mode
        edits and what the panel then offers. The row says which table it
        came from, because the two number their entries apiece.
        """
        if not self.ready:
            return
        kind = Kind.EXITS if row.exits else Kind.WARPS
        table = TRANSFER_TABLES[kind]
        if not 0 <= row.entry < table.entries(self.document):
            return
        self.selection = Selection(kind, frozenset({row.entry}))
        self._settle_selection()
        self._view.center_on(block_center(*table.trigger(self.document, row.entry)))

    # -- undo, redo, save ------------------------------------------------------

    def undo(self) -> None:
        self._walk(back=True)

    def redo(self) -> None:
        self._walk(back=False)

    def saved(self) -> None:
        """Take the document as it stands to be the saved one."""
        assert self.history is not None
        self.history.saved()
        self._changed()

    def _walk(self, back: bool) -> None:
        """One step along the stack, with the selection walking beside the
        document: what is held now goes to the step being left, and whatever
        the step being restored held comes back -- a paste among the things
        that can, back into hand. The mark is the
        :class:`~shiny_mushroom.tile_clipboard.SelectionMark` the hand makes
        (:meth:`WorldFloat.mark`).

        The **picture** walks with them: a step made on a stamp sheet is
        undone with that sheet on the canvas, one made on the map with the
        map -- :meth:`_follow_mark`."""
        assert self.history is not None
        # A floating paste lands before the walk: it is the top of the stack,
        # so the undo that follows takes the whole paste back in one press.
        # What it was is read off first, being part of the state a step back
        # here should find again.
        mark = self._hand.mark()
        self._hand.land()
        before = self.history.level
        moved = self.history.undo(mark) if back else self.history.redo(mark)
        if not moved:
            return
        self._follow_mark(self.history.mark)
        self._hand.restore(self.history.mark)
        self._redraw(before)
        self._refresh_stamp_offers(before)
        self._refresh_transfer_offers(before)
        self._settle_selection()
        if self._hand.held is not None:
            self._status("The paste is back in hand -- drag it to place it")

    def _follow_mark(self, mark: object) -> None:
        """Arm the Editing row a restored mark was made on.

        A paste lands on its own layer, and an undo of one comes back to it:
        a float restored under a tab whose grid its numbers do not count in
        would drag against the wrong coordinates.

        A step whose mark held nothing names no picture -- an empty selection
        is spelled the same on every one of them -- so the canvas is left
        where the user put it.
        """
        if not isinstance(mark, SelectionMark):
            return
        selection = mark.selection
        if not selection.keys:
            return
        tabs = LAYER_TABS[selection.kind]
        if self._palette.tab not in tabs:
            self._palette.set_tab(tabs[0])

    # -- transforms ------------------------------------------------------------

    def flip(self, x: bool = False, y: bool = False, mirror: bool = False) -> None:
        """H / V: the selected Layer 2 words as one picture, the words
        changing places across the axis and each one's bit toggling; with
        ``mirror`` off, each word flipped where it stands. A Layer 2 hand is
        flipped rather than the selection while there is one.

        Layer 2 alone: a Layer 1 cell is a Map16 number and a placement a
        sheet block's, and neither carries a flip of its own.
        """
        if not self.ready:
            return
        held = self._placing
        if held is not None:
            if isinstance(held, Layer2Word):
                self._palette.pickup(mirrored(held, x=x, y=y))
            elif isinstance(held, GridStamp) and isinstance(held.leaf, Layer2Word):
                flipped = mirrored(held, x=x, y=y)
                if not mirror:
                    # In place: the words stay where they are.
                    flipped = GridStamp(
                        tuple(
                            (dx, dy, leaf)
                            for (dx, dy, _), (_, _, leaf) in zip(
                                held.entries, flipped.entries, strict=True
                            )
                        ),
                        flipped.width,
                        flipped.height,
                    )
                self._palette.arm(flipped)
            return
        if self.selection.kind is not Kind.WORDS or not self.document.layer2:
            return
        # Each map's tiles mirror within their own box: the main map and
        # the shared submap area are two pictures, and an index says which.
        changed: dict[int, int] = {}
        for area in (False, True):
            words = {
                (tx, ty): self.document.layer2_entry(index)
                for index in self.selection.keys
                for tx, ty, here in (layer2_at(index),)
                if here is area
            }
            if not words:
                continue
            moved = (
                mirrored_words(words, x=x, y=y)
                if mirror
                else flipped_words(words, x=x, y=y)
            )
            changed.update(
                (layer2_index(tx, ty, area), word) for (tx, ty), word in moved.items()
            )
        self._commit(self.document.layer2_placed(changed), label="Flip Tiles")
        self._describe_selection()

    def _commit(
        self, document: WorldMap, mark: SelectionMark | None = None, *, label: str
    ) -> None:
        """Make ``document`` the present, as one undo step called ``label``.

        ``mark`` is what an undo of that step puts the selection back to --
        the :class:`~shiny_mushroom.tile_clipboard.SelectionMark` the hand
        makes (:meth:`WorldFloat.mark`). A step without one leaves the
        selection alone, which is what a sprite's own keys, unmoved by any
        edit, want.
        """
        assert self.history is not None
        before = self.history.level
        # A Layer 1 edit that renumbers the levels carries the walk and
        # event rows along -- part of the same commit, so one undo takes
        # back the tiles and the tables together.
        document, moves = repointed(before, document)
        if not self.history.commit(document, mark, label=label):
            return
        if moves:
            self._say_renumbered(moves)
        self._redraw(before, document)
        self._refresh_stamp_offers(before)
        self._refresh_transfer_offers(before)
        self._settle_selection()

    def _refresh_stamp_offers(self, before: WorldMap) -> None:
        """Redraw the palette's sheet block thumbnails when an edit -- or an undo
        -- changed the sheet bytes they are drawn from."""
        if (
            before.sheets != self.document.sheets
            or before.sheet_props != self.document.sheet_props
        ):
            self._palette.refresh_stamps()

    def _refresh_transfer_offers(self, before: WorldMap) -> None:
        """Re-offer the Warps/Exits tab's rows when an edit -- or an undo --
        moved a trigger or a landing: the rows read the tables out, so a row
        that did not follow the map would be a stale readout."""
        if before.warps != self.document.warps or before.exits != self.document.exits:
            self._palette.set_transfers(self._transfer_offers())

    def _transfer_offers(self) -> list[tuple[TransferRow, str, QImage]]:
        """The Warps/Exits tab's rows: every entry of both tables the document
        carries, the warps then the path exits, each numbered as it is on the
        map and saying where it triggers and where it lands.

        The table is named in the row rather than left to the mark's hue: a
        list is read as words, and ``$05`` is a row of both tables.
        """
        if not self.ready:
            return []
        rows: list[tuple[TransferRow, str, QImage]] = []
        for kind in (Kind.WARPS, Kind.EXITS):
            table = TRANSFER_TABLES[kind]
            for entry in range(table.entries(self.document)):
                x, y = table.trigger(self.document, entry)
                rows.append(
                    (
                        TransferRow(kind is Kind.EXITS, entry),
                        f"{table.noun.capitalize()} {hexnum(entry)}  "
                        f"{hexspot(x, y)} -> "
                        f"{table.landing_place(self.document, entry)}",
                        transfer_mark_image(table, entry, ICON),
                    )
                )
        return rows

    def _say_renumbered(self, moves: dict[int, int]) -> None:
        """The repoint's status line: how many levels moved, and any
        hardwired number -- compared in the game's code, beyond a table
        shuffle -- that names a different level now."""
        said = (
            f"{counted(len(moves), 'level')} renumbered -- "
            "their per-level rows moved with them"
        )
        crossed = sorted(
            found
            for found in HARDWIRED_TRANSLEVELS
            if found in moves or found in moves.values()
        )
        if crossed:
            names = ", ".join(
                f"{hexnum(found)} ({HARDWIRED_TRANSLEVELS[found]})" for found in crossed
            )
            said += f". Hardwired in code, unmoved: {names}"
        self._status(said)

    # -- internals -------------------------------------------------------------

    def _active_kind(self) -> Kind:
        """What a bare click or marquee selects: the palette tab's kind.

        The tab -- the world bar's Editing box under another handle -- is the
        whole gate. What the picture is showing never moves it: the events
        view is a *view*, so Layer 2 edits the map's own tilemap whether or
        not placements are drawn over it, exactly as the level editor's Layer 2
        mode edits Layer 2 whichever layers are on.

        A part only counts once the document carries it -- a map shown
        without a Layer 2 (a synthetic test snapshot) keeps every gesture on
        cells rather than raising out of an entry read.
        """
        if self._palette.tab is PaletteTab.SPRITES:
            return Kind.SPRITES
        if self._palette.tab is PaletteTab.TRANSFERS:
            # Which of the two a *click* means is decided by the mark under
            # it; this is what a box catches and what an empty stretch of map
            # falls back to, so the warps answer while there are any.
            if self.ready and self.document.warps:
                return Kind.WARPS
            if self.ready and self.document.exits:
                return Kind.EXITS
            return Kind.CELLS
        if self._palette.tab in STAMP_TABS:
            if self.ready and self.document.sheets:
                return Kind.STAMPS
            return Kind.CELLS
        if (
            self._palette.tab is PaletteTab.LAYER2
            and self.ready
            and self.document.layer2
        ):
            return Kind.WORDS
        return Kind.CELLS

    def _tab_changed(self, _tab: object) -> None:
        """The palette switched layers: a selection means nothing off the
        layer it was made on, and a tool in hand goes down with the tab it
        came from -- the dock already dropped its row, this drops the ghost.

        Opening a stamp tab raises the events view: the stamps only exist on
        the replayed picture, so asking for them is asking for it -- the same
        statement focusing an event makes. **Leaving the stamps puts it back
        down**, every event or a focused one alike: the ask went with the
        tab, and another layer is edited over the map the document holds, not
        over a picture the replay wrote. Only leaving *the stamps* does that
        -- a move between two other layers says nothing about the view, so a
        hand-raised one stays up.
        """
        on_stamp_sheet, was_stamps = self._palette.tab in STAMP_TABS, self._on_stamps
        self._on_stamps = on_stamp_sheet
        self.stop_placing()
        if (
            on_stamp_sheet
            and self.ready
            and self.document.sheets
            and not self._picture.showing_events
        ):
            self.set_events_view(True)
        elif was_stamps and not on_stamp_sheet:
            self.set_events_view(False)
        if self.selection and self._palette.tab not in LAYER_TABS[self.selection.kind]:
            self.selection = EMPTY_SELECTION
            self._settle_selection()
        else:
            # The transfer triggers are furniture drawn only while their own
            # row is armed, so moving on or off it changes the picture with
            # no selection changing hands.
            self._refresh_marks()

    def _key_of(self, point: QPoint, kind: Kind) -> int | None:
        if kind is Kind.CELLS:
            return self._cell_of(point)
        if kind is Kind.STAMPS:
            return self._sheet_byte_of(point)
        if kind is Kind.SPRITES:
            return self._slot_at(point)
        if kind in TRANSFER_KINDS:
            found = self._transfer_at(point)
            if found is None or kind_of(found.table) is not kind:
                return None
            return found.entry
        return self._tile_of(point)

    def _visible_markers(self, moved: SpriteDrag | None = None) -> list:
        """The marker instances the picture draws: every one of them, while
        the sprite layer is on.

        Framing does not filter them. A marker is where a slot's bytes put
        it, and a slot the framed map's table hides is still the slot being
        edited -- hiding its marker took the thing under the pointer away
        mid-edit and made a slot's own position unfindable. Which maps a
        type draws on is said in the properties panel and in
        :func:`hidden_here_note`, where saying it costs nothing.
        """
        if not self._show_sprites or not self.ready or not self.document.sprites:
            return []
        return markers(self.document, moved, boxes=self._sprite_boxes)

    def _transfer_markers(
        self, kind: Kind, moved: TransferDrag | None = None
    ) -> list[TransferMarker]:
        """One transfer table's triggers as the picture draws them: every
        entry, while the transfers are the layer being edited.

        Only then. A trigger is not a layer of the map -- it is a row of a
        position table, and forty outlined cells over the artwork would be
        furniture on every other gesture. The connectors a
        *cell* selection draws (:meth:`_connector_marks`) stay the way in
        from anywhere else, one transfer at a time.
        """
        if not self.ready:
            return []
        if self._palette.tab is not PaletteTab.TRANSFERS:
            return []
        return transfer_markers(self.document, TRANSFER_TABLES[kind], moved)

    def _all_transfer_markers(
        self, moved: TransferDrag | None = None
    ) -> list[TransferMarker]:
        """Both tables' triggers, the warps first and the path exits over
        them -- the order the picture draws them in, and so the order a click
        resolves them by."""
        return self._transfer_markers(Kind.WARPS, moved) + self._transfer_markers(
            Kind.EXITS, moved
        )

    def _transfer_at(self, point: QPoint) -> TransferMarker | None:
        """The transfer entry whose mark is under ``point``, or ``None``.

        Within a table the highest-numbered wins a shared cell, as the game's
        own search answers and as the drawing order shows; between the two,
        the exit does, because it is the one drawn on top. Nothing in either
        table says anything about the other -- a cell can honestly be both,
        and the marker on top is the one the click takes.
        """
        return marker_at(self._all_transfer_markers(self._drag_as(TransferDrag)), point)

    def _slot_at(self, point: QPoint) -> int | None:
        """The slot whose *shown* marker is under ``point``; later slots win
        an overlap, as they draw on top. Only while the sprite layer is the
        one being edited -- on the tile layers a marker is scenery, and the
        gesture belongs to the tile under it."""
        if self._palette.tab is not PaletteTab.SPRITES:
            return None
        return slot_at(self._visible_markers(), point)

    def _selected_cell_level(self) -> int | None:
        """Which level the selected cell loads, or ``None`` where the panel's
        Open Level button has nothing to open.

        Read the way the game reads it -- the remap row where the cartridge
        carries one, the arithmetic otherwise -- so the button opens the
        level the panel's own Level row names.
        """
        index = self._walk_cell()
        if index is None:
            return None
        return level_number(
            self.document.translevels[index],
            cell_at(index)[1] >= PAGE_ROWS,
            self.document.translevel_levels,
        )

    def _begin_link_pick(self, key: str) -> None:
        """A panel button asked for a destination: arm the pick, so the next
        click on a cell retargets the selected trigger's entry there.

        Which entry is asked of the selection, whichever kind it is: in
        transfer mode the selected *entry* is the answer, and over the map it
        is the one the selected cell triggers. The two spellings of "this
        warp" mean the same row, so the pick that follows is the same
        gesture.
        """
        if self.selection.kind in TRANSFER_KINDS and len(self.selection.keys) == 1:
            table = TRANSFER_TABLES[self.selection.kind]
            (entry,) = self.selection.keys
            index = cell_index(*table.trigger(self.document, entry))
        else:
            index = self._described_cell()
            if index is None:
                return
            table = WARPS if key == WARP_PICK else EXITS
            entry = table.entry_at(self.document, index)
            if entry is None:
                return
        # Whatever else was in hand goes down first -- two armed gestures
        # would race for the same click.
        self.stop_placing()
        self._picking_link = (table, entry, index)
        x, y = cell_at(index)
        self._status(
            f"Click where the {table.noun} at {hexspot(x, y)} should land"
            " -- Esc cancels"
        )

    def _finish_link_pick(self, point: QPoint) -> None:
        """The armed pick's click: retarget the entry to the cell under it."""
        assert self._picking_link is not None
        table, entry, source = self._picking_link
        self._picking_link = None
        index = self._cell_of(point)
        if index is None:
            self._status("The pick landed off the map -- the destination is unchanged")
            return
        x, y = cell_at(index)
        retargeted = table.retargeted(self.document, entry, x, y)
        # Commit-or-settle: picking the destination it already has is not an
        # edit, but the panel and the status line still answer the gesture.
        self._commit_or_settle(
            retargeted, label=f"Set {table.noun.title()} Destination"
        )
        sx, sy = cell_at(source)
        self._status(
            f"The {table.noun} at {hexspot(sx, sy)} now lands at {cell_place(x, y)}"
        )

    def _cell_of(self, point: QPoint) -> int | None:
        x, y = point.x() // BLOCK, point.y() // BLOCK
        if not (0 <= x < COLUMNS and 0 <= y < ROWS):
            return None
        return cell_index(x, y)

    def _tile_of(self, point: QPoint) -> int | None:
        return layer2_spot(point.x() // TILE, point.y() // TILE)

    def _boxed(self) -> Selection:
        """What the marquee holds as it stands.

        Stamp mode is the one kind whose keys are not what the box catches:
        the keys are sheet bytes, and the *placements* it caught are noted
        beside them, because a sheet block used twice in one event has one set of
        bytes and two footprints. Every other kind is its keys and nothing
        else, added to whatever a shift-box started from.
        """
        if self._marquee_kind is Kind.STAMPS:
            self._placement_hits = self._boxed_placements()
            self._silent_hits = self._boxed_silent()
            if not self._placement_hits and self._silent_hits:
                # Slots alone are the silent kind's own selection, one or
                # many -- the kind a click on one gives.
                slots, self._silent_hits = self._silent_hits, frozenset()
                return Selection(Kind.SILENT, slots)
            return Selection(Kind.STAMPS, self._held_keys())
        if self._marquee_kind in TRANSFER_KINDS:
            return self._boxed_transfers()
        return Selection(self._marquee_kind, self._marquee_from | self._caught())

    def _boxed_transfers(self) -> Selection:
        """What a box over the transfers holds: the warps it touches, or the
        path exits where it touches no warp.

        Both tables are on the picture and a box can cross either, but a
        selection holds one kind (:class:`Selection`) -- so the two are ranked
        rather than mixed. The warps first, being the more numerous table and
        the one an empty stretch of map falls back to; a box meaning the
        exits is drawn where no warp is, and the status line says which kind
        it came away with. A shift-box adds to what is held, so it catches
        that table alone -- see :meth:`drag_begun`.
        """
        assert self._marquee is not None
        box = box_between(*self._marquee)
        caught = {
            kind: frozenset(
                marker.entry
                for marker in self._transfer_markers(kind)
                if box.intersects(marker.rect)
            )
            for kind in (Kind.WARPS, Kind.EXITS)
        }
        if self._marquee_from:
            kind = self._marquee_kind
            return Selection(kind, self._marquee_from | caught[kind])
        kind = Kind.WARPS if caught[Kind.WARPS] else Kind.EXITS
        return Selection(kind, caught[kind])

    def _caught(self) -> frozenset[int]:
        """Every spot of the marquee's kind its box intersects.

        Stamp mode is not here -- its box catches placements rather than
        spots, and :meth:`_boxed_placements` is that; nor are the transfers,
        which rank two tables and answer with the kind as well as the keys
        (:meth:`_boxed_transfers`). So the grid is the kind's own: 8x8 tiles
        on Layer 2, 16x16 cells on Layer 1. The sprite markers
        catch by their own reach instead of by a grid, since a record is
        somewhere rather than being a cell.
        """
        assert self._marquee is not None
        box = box_between(*self._marquee)
        if self._marquee_kind is Kind.SPRITES:
            return frozenset(
                marker.sprite.slot
                for marker in self._visible_markers()
                if box.intersects(marker.rect)
            )
        on_tiles = self._marquee_kind is Kind.WORDS
        side = TILE if on_tiles else BLOCK
        if on_tiles:
            columns, rows = LAYER2_SIDE, 2 * LAYER2_SIDE
        else:
            columns, rows = COLUMNS, ROWS
        left, right = box.left() // side, box.right() // side
        top, bottom = box.top() // side, box.bottom() // side
        spots = [
            (x, y)
            for y in range(max(0, top), min(rows - 1, bottom) + 1)
            for x in range(max(0, left), min(columns - 1, right) + 1)
        ]
        if on_tiles:
            return frozenset(
                layer2_index(x, y % LAYER2_SIDE, y >= LAYER2_SIDE) for x, y in spots
            )
        return frozenset(cell_index(x, y) for x, y in spots)

    def _cells_between(self, before: WorldMap, after: WorldMap) -> list[int]:
        """Every 16x16 cell two documents' pictures disagree about -- their
        drawn parts through :meth:`_parts_between`, which is the same diff
        over the replayed pair."""
        return self._parts_between(
            (before.tiles, before.layer2), (after.tiles, after.layer2)
        )

    def _sheet_bytes_between(self, before: WorldMap, after: WorldMap) -> list[int]:
        """Every sheet offset two documents' sheet entries disagree about --
        both tables, since the game reads them as one entry."""
        if not before.sheets or not after.sheets:
            return []
        moved = set(changed_sheet_bytes(before.sheets, after.sheets))
        moved.update(changed_sheet_bytes(before.sheet_props, after.sheet_props))
        return sorted(moved)

    def _redraw(self, before: WorldMap, after: WorldMap | None = None) -> None:
        """Bring the picture on the canvas up to date with the change from
        ``before`` to ``after`` -- the document, unless a stroke's or a
        float's working copy is ahead of it.

        The one call every edit path makes. A sheet edit -- made in the
        Map16 environment through :meth:`commit_sheets` -- has no cell of
        its own to patch; the events twin follows it through
        :meth:`_repaint`'s replay, wherever the sheet block is used.
        """
        source = after if after is not None else self.document
        self._repaint(self._cells_between(before, source), of=source)

    def _repaint(self, cells: list[int], of: WorldMap | None = None) -> None:
        """Patch just these cells into the picture and show it.

        ``of`` is the document to draw from -- the held one, unless a
        stroke's working copy is ahead of it. When the events twin exists it
        is patched too -- :meth:`_retwin`.
        """
        assert self._snapshot is not None
        source = of if of is not None else self.document
        patched = False
        if cells:
            self._picture.repaint(
                self._snapshot,
                source.tiles,
                source.layer2 or None,
                cells,
                self._painters,
            )
            patched = True
        if self._picture.has_events:
            patched = self._retwin(source) or patched
        if patched and self._picture.image is not None and not self._canvas_lent:
            self._canvas.set_image(self._picture.image)

    @staticmethod
    def _parts_between(
        before: tuple[bytes, bytes], after: tuple[bytes, bytes]
    ) -> list[int]:
        """Every 16x16 cell two ``(tiles, layer2)`` pairs disagree about: a
        Layer 1 cell each, and the cell each changed Layer 2 entry sits in."""
        cells = set(changed_cells(before[0], after[0]))
        cells.update(
            layer2_cell(index) for index in changed_layer2(before[1], after[1])
        )
        return sorted(cells)

    def _draw_layer2(self, words: Sequence[int]) -> list[QImage]:
        """The palette's Layer 2 thumbnailer, over this snapshot's graphics."""
        if self._snapshot is None:
            return []
        return [
            raster_to_image(raster)
            for raster in layer2_thumbnails(
                self._snapshot, words, painter=self._painter
            )
        ]

    def _draw_sheet_blocks(self, small: bool) -> list[QImage]:
        """The palette's sheet block thumbnailer: one image per sheet block of the asked
        sheet, drawn from the document's own bytes."""
        if self._snapshot is None or not self.ready or not self.document.sheets:
            return []
        return [
            raster_to_image(raster)
            for raster in sheet_block_thumbnails(
                self.document, self._snapshot, small=small, painter=self._painter
            )
        ]

    def _settle_selection(self) -> None:
        self._refresh_marks()
        # The properties panel describes what is on the canvas, which while
        # the canvas is lent is another mode's selection.
        if not self._canvas_lent:
            self._describe_selection()
        self._changed()

    def _refresh_marks(self) -> None:
        if self._canvas_lent:
            return
        self._canvas.set_marks(self._marks())

    def _drag_as[D](self, kind: type[D]) -> D | None:
        """The record drag in flight where it is a ``kind``, else ``None`` --
        what a marker builder is handed so the dragged record's mark tracks
        the pointer while the document waits for the release."""
        drag = self._record_drag
        return drag if isinstance(drag, kind) else None
