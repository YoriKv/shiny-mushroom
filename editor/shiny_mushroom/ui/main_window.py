"""The main window: a canvas, the menu that drives it, and a status bar.

The window is built *around* the canvas - it is the central widget, not one
panel among several - so everything here is either something that changes what
the canvas shows (opening a file, picking a level), something that changes how
it shows it (zoom, grid, theme), or a readout of what it is showing.

It is also where the emulator gets connected to the picture, and the connection
is deliberately thin: the window asks :class:`~shiny_mushroom.ui.emulator.LevelLoader`
for a level number and is handed back a snapshot, which it renders and drops on
the canvas. Nothing here knows what a Map16 tile is or that there is a child
process involved.

**What this file holds is the decisions.** Everything with an answer of its own
has been moved out beside it, and each of those is a module rather than a
section:

- :mod:`shiny_mushroom.ui.menus` -- the menu bar, and the :class:`Actions`
  record of the rows the window has to keep in step afterwards.
- :mod:`shiny_mushroom.ui.view_options` -- the seven View toggles and where each
  is remembered between sessions.
- :mod:`shiny_mushroom.ui.picture` -- the level's pixels, and the two-buffer
  rule that lets an edit repaint them instead of re-rendering them.
- :mod:`shiny_mushroom.ui.previews` -- what the create panel offers, and the
  emulator round trips that fill it in.
- :mod:`shiny_mushroom.ui.gestures` -- the arithmetic behind a drag, a grip and
  an arrow key, with no window in it.

And the window's own subjects -- loading a level, the project, the header
dialog, the painting mode, the world map -- are each a mixin in
:mod:`shiny_mushroom.ui.window`, grouped by subject and declaring no state.

What is left here is the state a gesture reads and the order things happen in:
which level is open, what is selected, what a drag is carrying, and when each of
the above is asked. `docs/editor/architecture.md` is the shape of the whole
package.

All user-facing failure goes through :meth:`MainWindow._alert`, one modal
surface rather than a scattering of ``QMessageBox`` calls. That is worth the
indirection for the tests as much as for consistency: under Qt's offscreen
platform a modal ``exec()`` never returns, so the suite replaces this single
method and any dialog a test reaches becomes an assertion instead of a hang.
What either box actually *looks* like is :mod:`shiny_mushroom.ui.dialogs`; what
this window keeps is the method the suite reaches for.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from PySide6.QtCore import (
    QEvent,
    QPoint,
    QRect,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QAction, QActionGroup, QImage, QKeyEvent, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QDockWidget,
    QLabel,
    QMainWindow,
    QProgressBar,
    QToolBar,
    QWidget,
)

from shiny_mushroom import (
    APP_NAME,
    cart_patches,
    patch_conflicts,
    patches,
    secondary_entrances,
    source_files,
)
from shiny_mushroom.addresses import DEFAULT_ADDRESSES, Addresses
from shiny_mushroom.build import BuildError, needs_build, rom_path
from shiny_mushroom.build_output import role_addresses, role_counts
from shiny_mushroom.cart_image import headerless
from shiny_mushroom.catalog import (
    CatalogKey,
    Entry,
)
from shiny_mushroom.edit import Level, Record
from shiny_mushroom.fields import Choice as FieldChoice
from shiny_mushroom.fields import Field
from shiny_mushroom.hexnum import hexnum
from shiny_mushroom.history import History, walked
from shiny_mushroom.index import LevelIndex, Occurrence
from shiny_mushroom.layer2_table import Layer2Entry, RepointMark
from shiny_mushroom.level import block_runs, changed_blocks
from shiny_mushroom.level_files import (
    ContainerNames,
)
from shiny_mushroom.level_geometry import BLOCK, Geometry, PlayerPosition
from shiny_mushroom.level_palettes import LevelPalettes, PaletteDocument
from shiny_mushroom.level_snapshot import LevelSnapshot
from shiny_mushroom.live_index import LiveIndex
from shiny_mushroom.load_path import (
    OPEN_LEVEL,
)
from shiny_mushroom.navigation import Place, Trail
from shiny_mushroom.objects import (
    LevelObject,
    carried_footprints,
)
from shiny_mushroom.objects import stack_at as object_stack_at
from shiny_mushroom.objects import within as objects_within
from shiny_mushroom.overworld_regions import STOCK_SHAPE, MapShape
from shiny_mushroom.palettes import Palette
from shiny_mushroom.project import (
    Project,
)
from shiny_mushroom.setup import (
    assets_ready,
)
from shiny_mushroom.sprite_art import SpriteTile
from shiny_mushroom.sprites import Sprite, at
from shiny_mushroom.sprites import stack_at as sprite_stack_at
from shiny_mushroom.sprites import within as sprites_within
from shiny_mushroom.tile_clipboard import (
    GridStamp,
    SelectionMark,
    TileClipboard,
)
from shiny_mushroom.ui import menus
from shiny_mushroom.ui.animation_panel import AnimationPanel
from shiny_mushroom.ui.animation_play import LevelAnimations
from shiny_mushroom.ui.audio_dialog import AudioDialog
from shiny_mushroom.ui.audition import AuditionPlayer
from shiny_mushroom.ui.brk_dialog import show_brk
from shiny_mushroom.ui.canvas import (
    DEFAULT_ZOOM,
    RESET_ZOOM,
    Canvas,
    GridMode,
    Mark,
    as_percent,
    from_percent,
)
from shiny_mushroom.ui.canvas_view import CanvasView
from shiny_mushroom.ui.dialogs import warn
from shiny_mushroom.ui.emulator import LevelLoader
from shiny_mushroom.ui.find_bar import FindBar
from shiny_mushroom.ui.gestures import (
    GRIP_CURSORS,
    Grip,
    box_between,
    grip_within,
    next_in_stack,
    pulled_to,
    snapped_box,
)
from shiny_mushroom.ui.graphics_dialog import GraphicsDialog
from shiny_mushroom.ui.help_dialogs import AboutDialog, ShortcutGuide, shortcut_sections
from shiny_mushroom.ui.level_bar import LevelBar
from shiny_mushroom.ui.level_data_dialog import LevelDataDialog
from shiny_mushroom.ui.level_exits_dialog import LevelExits
from shiny_mushroom.ui.level_tile_palette import BackgroundTile
from shiny_mushroom.ui.load_path_dialog import LoadPathDialog
from shiny_mushroom.ui.loading import LevelLoadingDialog
from shiny_mushroom.ui.map16_bar import Map16Bar
from shiny_mushroom.ui.map16_mode import Map16Mode
from shiny_mushroom.ui.marks import (
    Floating,
    Stretching,
    moving_marks,
    outlined,
    resting_marks,
)
from shiny_mushroom.ui.memory_map_dialog import MemoryMapDialog
from shiny_mushroom.ui.mode_bar import ModeBar
from shiny_mushroom.ui.offer_dock import OfferDock
from shiny_mushroom.ui.overworld_mode import OverworldMode
from shiny_mushroom.ui.palette_dock import PaletteDock
from shiny_mushroom.ui.picture import Picture
from shiny_mushroom.ui.play import PlayController
from shiny_mushroom.ui.play_window import PlayWindow
from shiny_mushroom.ui.previews import Held, Previews, Thumb
from shiny_mushroom.ui.project_dialog import (
    BuildDialog,
)
from shiny_mushroom.ui.properties import NO_LEVEL, PropertiesDock
from shiny_mushroom.ui.render import DEFAULT_WIDTH, bytes_to_image
from shiny_mushroom.ui.secondary_entrances_dialog import SecondaryEntrancesDialog
from shiny_mushroom.ui.settings import (
    load_bytes_setting,
    load_int_setting,
    save_bytes_setting,
    save_enum_setting,
    save_int_setting,
    save_str_setting,
)
from shiny_mushroom.ui.strings_window import StringsWindow
from shiny_mushroom.ui.theme import THEME_KEY, Theme, apply_theme
from shiny_mushroom.ui.tile_palette import PaletteTab
from shiny_mushroom.ui.toolbars import ModeToolbars
from shiny_mushroom.ui.view_bar import LEVEL_BUTTONS, WORLD_BUTTONS, ViewBar
from shiny_mushroom.ui.view_options import ViewOptions
from shiny_mushroom.ui.window.animations import Animations
from shiny_mushroom.ui.window.background import Background, BackgroundFloat
from shiny_mushroom.ui.window.clipboard import Clipboard
from shiny_mushroom.ui.window.colours import Colours
from shiny_mushroom.ui.window.exits import ScreenExits
from shiny_mushroom.ui.window.find import Finding
from shiny_mushroom.ui.window.graphics import Graphics
from shiny_mushroom.ui.window.header import Header
from shiny_mushroom.ui.window.keys import KeyRouting
from shiny_mushroom.ui.window.level_tree import LevelTree
from shiny_mushroom.ui.window.load_path import LoadPathWindow
from shiny_mushroom.ui.window.loading import Loading
from shiny_mushroom.ui.window.map16 import Map16Environment
from shiny_mushroom.ui.window.modes import EditorMode, LevelEditing
from shiny_mushroom.ui.window.parts import (
    BUILD_ONLY,
    CARRIED_FILES,
    EDIT_REFUSED,
    EDIT_REFUSED_MS,
    EDIT_UNWRITABLE,
    SOURCE_FILES,
)
from shiny_mushroom.ui.window.placing import Placing
from shiny_mushroom.ui.window.project_windows import ProjectWindows
from shiny_mushroom.ui.window.projects import PROJECT_KEY, Projects, project_stamp
from shiny_mushroom.ui.window.properties import SelectionProperties
from shiny_mushroom.ui.window.testing import Testing
from shiny_mushroom.ui.window.trail import Trailing
from shiny_mushroom.ui.window.unsaved import Unsaved
from shiny_mushroom.ui.window.views import LevelViews
from shiny_mushroom.ui.window.world import WorldMap
from shiny_mushroom.ui.world_bar import (
    WorldBar,
    edit_row_of,
)
from shiny_mushroom.ui.world_reveal import RevealFilter
from shiny_mushroom.ui.world_tables import WorldTables
from shiny_mushroom.ui.zoom_bar import ZoomBar
from smw_tools.asm_room import Run
from smw_tools.bases import base as rom_base
from smw_tools.features import (
    FeatureError,
    applied,
)
from smw_tools.rom_sizes import size_for
from smw_tools.symbols import SymbolTable

ZOOM_KEY = "view/zoom"
GEOMETRY_KEY = "window/geometry"
#: Where the dock arrangement is remembered. One arrangement for every
#: editing environment: what each places from is a page of one dock (see
#: :mod:`shiny_mushroom.ui.offer_dock`), so nothing about the docks moves
#: when the environment does.
STATE_KEY = "window/state"

# Refuse to render something enormous as a byte map rather than spending a
# minute building a QImage nobody asked for. 8 MiB is well past the largest SNES
# cartridge, so anything above it was opened by mistake.
MAX_FILE_BYTES = 8 * 1024 * 1024

#: How far past a label an address may be and still be reported as inside it,
#: when a ``BRK`` is named from the project's symbol file. A symbol table has a
#: name every few dozen bytes in code and then nothing at all across a data
#: table, so an unbounded "nearest label below" would confidently place an
#: exception in the last routine before a kilobyte of graphics. Half a kilobyte
#: is longer than the routines in this game and short enough to say nothing
#: rather than something wrong.
BRK_LABEL_REACH = 0x200


# How often a colour being dragged in the picker is allowed to repaint the
# canvas. A palette change invalidates the block and tile caches, so it is a
# whole re-render -- 5 to 12 ms for Layer 1, 28 to 63 for a composite -- and
# the picker reports every mouse move. Eight frames a second is enough to
# choose a colour by and cheap enough that the dialog stays responsive while
# it happens. The undo step is separate: one per pick, on OK.
PALETTE_PREVIEW_MS = 120

# How wide the busy bar in the status bar is. Narrow on purpose: it reports that
# a load is running and nothing else, so it belongs beside the message that says
# which level rather than stretched across the window looking like progress it
# cannot measure.
BUSY_BAR_WIDTH = 120

_log = logging.getLogger(__name__)


def _rom_length(path: Path | None) -> int:
    """How long ``path`` is, or nothing for a file there is no reading.

    A cartridge opened by hand carries its own size in its length, which is
    what :func:`~smw_tools.rom_sizes.size_for` wants; a file that cannot be
    measured is read as the base's stock cartridge, which is what saying
    nothing already means.
    """
    if path is None:
        return 0
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _same_file(one: Path, other: Path) -> bool:
    """Whether two paths name the same file on disk.

    As the filesystem sees it rather than as text: Windows matches a path
    case-insensitively, so the project's own cartridge opened under another
    spelling of its case would compare unequal and be read through the
    default base -- the wrong pointer tables for every offset in this file.
    ``samefile`` needs both to exist; the resolved paths are the fallback
    for a cartridge that has not been built yet.
    """
    try:
        return one.samefile(other)
    except OSError:
        return one.resolve() == other.resolve()


@dataclass(frozen=True)
class _EditSurface:
    """What the Edit menu acts on, whichever of the three things is being
    edited: the level's records, its Layer 2 pattern, or the world map.

    Every Edit row and every Edit key routes through one of these, and
    :meth:`MainWindow._edit_surface` is the only place that decides which --
    so a row wired to a slot is wired to all three, and a mode added later
    cannot be half-connected. The callables are the operations the rows fire;
    the flags are the same questions asked for enablement, and they are read
    eagerly because each is a field or a property away.
    """

    #: One step along this document's undo stack, and what is said about it.
    walk: Callable[[bool], None]
    copy: Callable[[], None]
    cut: Callable[[], None]
    delete: Callable[[], None]
    paste: Callable[[], None]
    #: One committed properties-panel field. The panel is shared, so its
    #: edits route by mode exactly as the canvas's gestures do.
    commit_field: Callable[[str, int], None]
    can_undo: bool
    can_redo: bool
    #: What the next undo and the next redo are called -- the Edit rows'
    #: text -- or ``""`` where there is nothing that way.
    undo_label: str
    redo_label: str
    #: Whether a copy -- and so a cut or a delete -- has something to take.
    can_copy: bool
    can_paste: bool
    #: Whether Bring Forward, Send Back and Duplicate mean anything. Only
    #: records have an order to be in: reordering a tilemap says nothing.
    can_order: bool


@dataclass(frozen=True)
class _ModeChrome:
    """What one of the two non-level environments puts up in place of the
    level's chrome -- :meth:`MainWindow._show_mode_chrome`'s per-mode record,
    read off the menus and bars by :meth:`MainWindow._chrome_of`."""

    #: The menu rows that are the environment's own, shown with it.
    rows: Sequence[QAction]
    #: Its picker bar, taking the level bar's turn.
    bar: QToolBar
    #: Whether that bar has anything to act on yet.
    ready: bool
    #: Its Editing rows, which carry the bare digits.
    editing: QActionGroup
    #: Its H and V rows.
    flips: Sequence[QAction]


class MainWindow(
    Animations,
    Background,
    Clipboard,
    Colours,
    Finding,
    Graphics,
    Header,
    KeyRouting,
    LevelTree,
    LevelViews,
    LoadPathWindow,
    Loading,
    Map16Environment,
    Placing,
    ProjectWindows,
    Projects,
    ScreenExits,
    SelectionProperties,
    Testing,
    Trailing,
    Unsaved,
    WorldMap,
    QMainWindow,
):
    """The application window.

    Assembled from the mixins in :mod:`shiny_mushroom.ui.window`, each one
    subject of the window rather than an object with state of its own -- see
    that package for why the shape is mixins and not delegates. All of the
    state is declared and described here, in ``__init__``; a mixin only reads
    and writes it.
    """

    #: Asks the loader for a level, with the cartridge edits to load it under.
    #: A signal rather than a direct call because the loader lives on another
    #: thread, and connecting to it is what makes Qt marshal the call across
    #: instead of running it here.
    level_requested = Signal(int, object)

    #: Asks the loader to capture what the player looks like. Emitted once a
    #: session, after a level is up: the probe needs a level running, and what
    #: it brings back does not vary with which one.
    player_art_requested = Signal()

    #: Asks the loader to capture the world map, over the project's edited
    #: graphics files as patches. Cached on the worker under that set, so only
    #: the first request a session makes for it pays for the loads.
    overworld_requested = Signal(object)

    #: The catalogue's two round trips are the create panel's supply
    #: (:class:`~shiny_mushroom.ui.previews.Previews`) rather than this window's.
    #: They are connected to the same loader alongside these -- see
    #: :meth:`load_level` -- and nothing here asks for a thumbnail.

    @property
    def _snapshot(self) -> LevelSnapshot | None:
        """The level's capture, as the load or an edit left it."""
        return self.__dict__.get("_capture")

    @_snapshot.setter
    def _snapshot(self, value: LevelSnapshot | None) -> None:
        # The one door every new capture comes through -- a load, an edit's
        # reload, a previewed colour or graphics file -- so the playing
        # animation follows each of them.
        self.__dict__["_capture"] = value
        animations = self.__dict__.get("animations")
        if animations is not None:
            animations.capture_changed()

    @property
    def _picture_snapshot(self) -> LevelSnapshot | None:
        """What the level's picture is drawn from: the capture, its memories
        animated while the animations play."""
        animations = self.__dict__.get("animations")
        return self._snapshot if animations is None else animations.snapshot

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        #: How the level is shown, as against what is in it: the seven View
        #: toggles, restored from the store they were last written to.
        self.options = ViewOptions.load()
        self._path: Path | None = None
        self._level: int | None = None
        self._loader: LevelLoader | None = None
        # The opened file's bytes, kept so an in-memory edit can be turned into
        # a cartridge patch without reading it back off disk - see test_patches.
        self._rom: bytes | None = None
        # The test window, while one is open. One at a time: a run replaces
        # whatever the last one was, and two of them would be two cores.
        self._play: PlayWindow | None = None
        # And the emulator behind it, which outlives it: booted when the
        # cartridge is opened and put down rather than shut when the window
        # closes, so a test run costs a level load and not a boot. See
        # `ready_play_session`.
        self._session: PlayController | None = None
        # The last snapshot is held so the view can be redrawn without paying
        # for the emulator again - see _draw_level.
        self._snapshot = None
        # The level's shape in blocks, held because the position readout needs
        # it: which screen a block is on depends on whether the level runs
        # across or down, and only the geometry knows that.
        self._shape: Geometry | None = None
        # The level's own pixels and everything painted over them, with the
        # sprite plane cached beside them -- see shiny_mushroom.ui.picture.
        self._picture = Picture()
        # What the player looks like, captured once from the cart and kept for
        # the session. Unlike a sprite's, his artwork does not come from the
        # level's tileset, so it does not have to be recaptured per level -- and
        # the capture needs a level to be *running*, so it is asked for after
        # the first load rather than at startup.
        self._player_art = None
        # Whether it has been asked for at all for the cartridge in hand.
        # Separate from holding the artwork, because a probe that found nothing
        # is an answer: asked again per load, a cart whose player cannot be
        # captured would pay for the probe -- and wait behind it -- on every
        # level it opened, for a marker that is never going to arrive.
        self._player_art_asked = False
        # Where a test run starts, per level, when it is not the level's own
        # entrance. **Test state, never level data**: SMW's entrance cannot
        # express an arbitrary position, nothing here is written to a file, and
        # the level on disk is untouched by it. Kept per level so switching away
        # and back does not lose the spot being worked on.
        self._test_start: dict[int, PlayerPosition] = {}
        # The level being edited: both record streams, with the history that
        # takes an edit back. **This is the document.** Everything on the canvas
        # that is not a picture comes out of here, and every gesture that
        # changes something goes through it - see shiny_mushroom.edit.
        #
        # None until a level arrives, which is also what "there is nothing to
        # edit" means: a byte map is not a level and neither is an empty window.
        self._doc: Level | None = None
        self._history: History | None = None
        # Which blocks each object drew, by stream offset. Empty until a load
        # collects it: an object is then known by what it put on screen rather
        # than by the one block its record names.
        self._drawn: dict[int, frozenset[tuple[int, int]]] = {}
        # What is selected, as record ids. A **set**, because every edit gesture
        # applies to as many things as are held, and because the alternative -
        # one record plus a list of others - needs a rule for which is which at
        # every call site.
        #
        # Ids rather than the records themselves: an edit rewrites both streams,
        # so the record objects and their offsets are replaced wholesale, and a
        # selection has to survive that and an undo. Held here rather than on the
        # canvas, which is handed a picture and does not know either kind of
        # thing exists.
        self._selection: frozenset[int] = frozenset()
        # The **screen** held instead, or None. Its own state rather than a
        # member of the selection above, because a screen is not a record: it
        # has no uid, no bytes and no place in either stream, and every edit,
        # drag and clipboard operation there is works on records. The two are
        # exclusive -- what the panel describes is one thing -- and this is the
        # one the number boxes on the canvas select; see `_select_screen`.
        self._screen_selected: int | None = None
        # The selection box being dragged, in image pixels, or None outside one.
        self._marquee: tuple[QPoint, QPoint] | None = None
        # What a shift-marquee adds to: the selection as the box began, which
        # each frame of the drag unions against -- the same starting set,
        # never the one the previous frame produced. Empty for a bare box,
        # which replaces the selection the way a bare click does.
        self._marquee_from: frozenset[int] = frozenset()
        # A drag that is moving the selection: where it began, in image pixels,
        # and how far the selection has been carried from there, in blocks. Both
        # None outside one. The step is measured from where the drag began
        # rather than accumulated per frame, so a selection pushed into a wall
        # and back out again returns to where it started.
        #
        # **The document is not touched while this is set.** The step is drawn,
        # not applied: see `Floating`, and `_drag_ended` for where it lands.
        self._moving: QPoint | None = None
        self._floating: tuple[int, int] | None = None
        # A drag that is resizing the held object: where it began, in image
        # pixels, which of its edges it took hold of, and how far those have
        # actually been pulled, in blocks. All None outside one.
        #
        # **The document is not touched while this is set either**, and for a
        # sharper reason than a move's: a resize changes what the object draws,
        # and what it draws is the game's own work. Committing per frame would
        # ask the emulator for a picture per block crossed -- see `Stretching`
        # for what is drawn in the meantime, and `_drag_ended` for where it
        # lands.
        self._stretching: QPoint | None = None
        self._grip: Grip | None = None
        self._pulled: tuple[int, int] | None = None
        # What the create panel has put in hand, and which block the pointer is
        # offering to put it on. Both None outside a placement.
        #
        # **The third thing a gesture can be holding, and the only one that is
        # not in the level.** A move carries records and a resize pulls an edge
        # of one; this is a record that does not exist until the button comes
        # down, so there is nothing in the document to mark and the ghost is
        # drawn from the catalogue entry instead -- see `marks.Placing`.
        self._placing: Entry | None = None
        self._placing_at: tuple[int, int] | None = None
        # The last picture the ghost drew and the row it was of: what a hand
        # the keys have just reshaped goes on showing while the picture of its
        # new shape is out -- see `_placed`.
        self._ghost_art: tuple[CatalogKey, Thumb] | None = None
        # The Layer 2 background's counterpart of the pair above: the tile in
        # hand while the level's Editing mode is Layer 2, its full-size image
        # for the ghost, and -- during a paint stroke -- the document the
        # stroke is being applied to, committed whole when the button comes
        # up so the stroke is one undo step. See `_bg_place` and friends.
        self._bg_placing: BackgroundTile | GridStamp | None = None
        self._bg_tile_image: QImage | None = None
        self._bg_stroke: Level | None = None
        # A right drag in flight, grabbing a region of the pattern to stamp
        # with: where it began and where the pointer is, in image pixels.
        self._bg_grab: tuple[QPoint, QPoint] | None = None
        # The painting mode's selection: level *blocks*, boxed or clicked out
        # of the picture -- one instance, though the pattern entry behind
        # each repeats across the level -- and the set a shift-marquee
        # extends from. The records' `_selection` twin, kept apart because
        # the two select different things and the modes take turns. What a
        # copy of it holds is values with relative geometry, like the world
        # map's clipboard and unlike the record clipboard below; it outlives
        # the level for the same reason the record clipboard does, with the
        # same caveat about the next level's page reading the same bytes
        # differently. A paste stays in hand in `_bg_hand` until another
        # gesture lands it -- see "the floating selection" below.
        self._bg_selection: frozenset[tuple[int, int]] = frozenset()
        self._bg_marquee_from: frozenset[tuple[int, int]] = frozenset()
        self._bg_clipboard: TileClipboard | None = None
        self._bg_hand = BackgroundFloat(self)
        # What a copy or a cut took, and the tileset the objects in it were
        # copied under. **Records, not bytes**: a stream is only meaningful
        # beside the level that holds it -- the screen jumps in it place the
        # records after it -- so what the clipboard carries is the parsed
        # records, which a paste puts through `added` like any other placement.
        #
        # It belongs to the *cartridge* rather than to the level, which is what
        # makes copying out of one level and into another work at all. The
        # tileset is remembered with it because an object number is a different
        # object in a different one, and a paste that crosses tilesets is worth
        # saying so about; a sprite number means one thing across the cartridge,
        # so nothing is remembered for those.
        self._clipboard: tuple[Record, ...] = ()
        self._clipboard_tileset: int | None = None
        # Which block the pointer was last over, or None when it is not on the
        # picture at all. Held because a paste lands where the pointer is, and
        # the key that asks for one arrives from wherever the keyboard is rather
        # than from the canvas.
        self._pointing_at: tuple[int, int] | None = None
        # Whether the press that began a drag has already been taken as a
        # placement, so its release is not read as a second one. A placement is
        # a *click*, and at 4x zoom the four device pixels that turn one into a
        # drag are a single image pixel -- so a placement that is refused
        # because the hand wobbled is a placement that looks like it did
        # nothing. The press is answered instead, at the position it was aimed
        # at, which is the same rule `Canvas.release_at` follows for a click.
        self._placed_by_drag = False
        # The marks for everything a gesture is *not* holding, held for the
        # length of one. None outside a gesture, and dropped whenever anything
        # they are drawn from changes -- see `_draw_marks`.
        self._resting: tuple[Mark, ...] | None = None
        # Whether the load now in flight was asked for by an edit rather than by
        # somebody opening a level. It decides whether the snapshot that comes
        # back rebuilds the document or only repaints it.
        self._refreshing = False
        # Whether a request is with the loader at all, and whether the document
        # has moved on since it was made. The loader answers in order and cannot
        # be told to abandon a request, so these are what keep a held-down arrow
        # key from queueing a load per repeat -- see `_refresh_picture`.
        self._loading = False
        self._refresh_pending = False
        # Whether the load in flight will **replace the document**, which is a
        # different question from whether one is in flight at all: a refresh
        # brings back a picture of the level already held and leaves everything
        # editable, while opening a level throws the document away. Editing
        # across the second one is editing a level that is on its way out --
        # see :meth:`_lock_for_load`.
        self._replacing = False
        # Whether the probe that captures the player is still out. It is the
        # *second half* of a cartridge's first load: the level is on the canvas
        # by then, but the spawn marker -- where a test run starts, and what
        # R moves -- is not on it until this lands. The level is not
        # open until both have, so this holds the lock the way a load in flight
        # does.
        self._awaiting_player_art = False
        # Where everything in the project is, read off the cartridge when one
        # is opened and kept true of the held document and the saved levels
        # by `_live_index` -- see `Finding`. Empty without a ROM, so nothing
        # has to test for one.
        self._index = LevelIndex()
        self._live_index: LiveIndex | None = None
        #: Whether the cartridge `load_file` is opening is the build of the
        #: project as it stands -- set by `use_project` around the open.
        self._opening_built = False
        # The project a save goes into, or None when none is open. **Editing
        # works without one** -- a level can be looked at, changed and tested
        # entirely in memory -- and what a project adds is somewhere to put the
        # result. Kept apart for that reason: opening one is a decision about
        # where work is kept, not a precondition for doing it.
        self._project: Project | None = None
        # Which ROM base the cartridge on screen was assembled from, and where
        # that base keeps its tables. **Not the project's, but the file's**: a
        # cartridge opened by hand while a project is open is not that project's
        # cartridge, and reading it through a base it was not built on would
        # follow pointer tables that are not there. Kept in step by
        # :meth:`_use_base`, which every path that changes the file goes through.
        self._base_id: str | None = None
        self._target_id: str | None = None
        self._addresses: Addresses = DEFAULT_ADDRESSES
        # The open cartridge's own per-role addresses, resolved from its
        # build's symbol file -- None for a cartridge that has none. Travels
        # with every worker the window starts, so their reads agree with
        # :attr:`_addresses`.
        self._role_addresses: dict[str, int] | None = None
        #: And how many entries its growable tables hold, off the same
        #: symbol file -- :func:`shiny_mushroom.build_output.role_counts`.
        self._role_counts: dict[str, int] | None = None
        # And which capabilities beyond the stock game that cartridge has, as
        # feature ids -- its build's own record. Travels with the workers for
        # :attr:`_role_addresses`' reason, and amends the base every one of
        # them resolves through; see :mod:`smw_tools.features`.
        self._features: tuple[str, ...] = ()
        # And how long that cartridge is, as a rom_sizes id. Beside the
        # features because it is the same kind of fact about it. See
        # `_use_base`.
        self._rom_size: str | None = None
        # How many entries each of the world map's tables holds on it -- the
        # stock format until a cartridge with a feature that grew one is open.
        # See `_use_base`.
        self._map_shape: MapShape = STOCK_SHAPE
        # Where you have been: a browser's back button over levels and views.
        # **Not the undo stack** -- that takes back a change to the level, this
        # takes back a change of view, and interleaving them would mean Back
        # sometimes resurrecting a deleted object. See shiny_mushroom.navigation.
        self._trail = Trail()
        # A place being travelled back (or forward) to, while its level loads.
        # The same shape as the pending search result below and for the same
        # reason: the load is asynchronous, so arriving is a separate event from
        # asking to go.
        self._going_to: Place | None = None
        # A search result being travelled to, while its level is still loading.
        # The whole of what makes a jump across levels work: the load is
        # asynchronous, so the record cannot be selected until it arrives, and
        # by then the click that asked for it is long over.
        self._pending: Occurrence | None = None
        # The level a followed exit leads to and the arrival it leads through,
        # while that level loads -- the same shape as the two above, for the
        # same reason. The arrival is `None` where the exit is an ordinary
        # one: it lands wherever the destination's own entrance does, which is
        # where the load itself puts the player and nothing here has to work
        # out. See :meth:`_serve_arrival`.
        self._arriving_at: (
            tuple[int, secondary_entrances.SecondaryEntrance | None] | None
        ) = None
        # The owner and the level whose view is on the canvas, as it was
        # opened: kept under that owner when the level is left, which a
        # project switch does after the window has moved to the next project.
        # See shiny_mushroom.ui.window.views.
        self._viewing: tuple[str, int] | None = None
        # Which document the central view is editing. Everything level-shaped
        # above stays exactly what it was: the world map's own state lives in
        # `self._world`, and this is only the switch the gesture dispatchers
        # route by.
        self._mode = EditorMode.LEVEL
        # Whether a world map capture is with the loader. Its own flag beside
        # `_loading` because the level flags gate level refreshes, and a world
        # capture must not be mistaken for one.
        self._awaiting_world = False
        # Whether the world map held -- or the capture in flight -- was made
        # over graphics files the project has since changed, so the picture
        # is of files the load no longer sees and the map is captured again
        # before it is looked at -- see `_graphics_changed`.
        self._world_stale = False
        # Where the level view was looking when the world map took the canvas,
        # so leaving the mode comes back to the same place.
        self._level_look: QPoint | None = None
        # Whether a layer toggle moved while the world map held the canvas, so
        # that the level's buffered picture no longer matches the options and
        # leaving the mode must render it again -- see `_redraw_layers`.
        self._level_stale = False
        # And its twin for the libraries drawn beside the canvas: whether the
        # capture moved while another mode held it, so the background page,
        # the ghost and the catalogue's pictures are of colours and graphics
        # that have since changed -- see `_capture_changed`.
        self._offers_stale = False

        # -- the level's editing mode, and the panels held back --
        # Which editing mode a gesture on the level is in: `self._level_editing`,
        # this window's, like the editor mode above.
        self._level_editing = LevelEditing.RECORDS
        # Panels a restored arrangement left floating, kept off screen until the
        # window is -- see `_hold_floating_panels`.
        self._held_panels: list[QWidget] = []
        # -- the world map mode's own readings --
        self._world_runs: dict[str, Run] | None = None
        #: Which submap's palette the panel is currently showing -- see
        #: `_world_changed`, which refreshes it only when this has moved.
        self._world_palette_shown: int | None = None
        # -- the project's windows, each kept while one is open --
        # The Level Data window, while one is open: a modeless view of the
        # open project's containers, refreshed as levels are saved and closed
        # with the project -- see :meth:`view_level_data`.
        self._level_data: LevelDataDialog | None = None
        # The Graphics Files window, kept and closed with the project the
        # same way -- see :meth:`edit_graphics_files`.
        self._graphics_files: GraphicsDialog | None = None
        # The cartridge's memory map, kept for the same reason and closed with
        # the project the same way -- see :meth:`view_memory_map`.
        self._memory_map: MemoryMapDialog | None = None
        # The Audio window, kept and re-read for the memory map's reason: it
        # is a thing to keep beside the work, and its reading goes stale the
        # moment the project is built again.
        self._audio: AudioDialog | None = None
        # The player behind the Audio window's Preview: a third emulator
        # worker, built for sound alone, kept while the window is open and
        # shut with it -- see ``ProjectWindows._hear``.
        self._audition: AuditionPlayer | None = None
        #: The Level Load Path window: one level's chain from overworld
        #: tile to level data, kept and refreshed like the viewers above.
        self._load_path: LoadPathDialog | None = None
        #: The Strings window: the game's text, kept like the viewers above
        #: and closed with the project -- see :meth:`edit_strings`.
        self._strings: StringsWindow | None = None
        # -- the Tilemap editor's owed reload --
        #: Whether a Map16 save is owed a level reload on the way out of the
        #: mode: the reload repaints the canvas, which is the mode's while it
        #: is up, so it waits at the door -- see :meth:`_leave_map16`.
        self._map16_reload_owed = False
        #: The Secondary Entrances window, kept and closed with the project
        #: whose tables it holds -- see :meth:`edit_secondary_entrances`.
        self._secondary_entrances: SecondaryEntrancesDialog | None = None
        # -- what the cartridge holds, read as it is opened --
        #: The cartridge's arrival tables, read when it is opened and kept
        #: for what a screen exit marked secondary offers and where it leads
        #: -- see :meth:`_read_entrances`. ``None`` where nothing could be
        #: read.
        self._entrances: secondary_entrances.Entrances | None = None
        #: The Layer 2 entries the window's pick offers, in list order --
        #: what a committed index resolves through.
        self._load_path_layer2: tuple[Layer2Entry, ...] = ()
        #: Which containers each level number reads -- the picker's map,
        #: kept for the load path's file rows.
        self._container_files: dict[int, ContainerNames] = {}
        # The same rows the level bar's picker is filled from, for every other
        # place that asks for a level -- a screen exit's destination. Built with
        # the names rather than per question: it is 512 rows, and the shared
        # list model behind every picker is keyed on the tuple.
        self._level_choices: tuple[FieldChoice, ...] = ()
        # What the last patch gather could not make the image carry, by the
        # gatherer that found it -- see :meth:`_note_skipped`. Two of them
        # report, so neither may speak for the other.
        self._skipped: dict[str, list[str]] = {}
        # -- edits waiting on a load --
        # An accepted Layer 2 repoint whose reload has not landed yet: the
        # level it belongs to, and the mark its undo step will carry. Consumed
        # by :meth:`_read_level` -- the arriving document commits onto the
        # history instead of starting a new one -- and dropped by any arrival
        # that is not the repoint's own.
        # ...and the graphics row the repoint carried, so the arriving
        # document keeps the row the same dialog edited rather than reading
        # the project's saved one back.
        self._pending_repoint: tuple[int, RepointMark, bytes | None, str] | None = None
        # A graphics-dialog accept whose row first needed the feature, and
        # whose yes rebuilt and reopened the cartridge under it: the level and
        # the row, committed as one step onto the document the reopen's reload
        # brings -- see :meth:`edit_level_graphics`.
        self._pending_graphics_edit: tuple[int, bytes] | None = None
        #: A pick on the canvas for the Level Graphics dialog's tiles page:
        #: the row the dialog held when its Select Layer 1 Area button closed it,
        #: carried until the dialog is opened again over the area swept --
        #: and the two corners of the sweep while one is in flight. ``None``
        #: outside a pick.
        self._area_pick: bytes | None = None
        self._area_box: tuple[QPoint, QPoint] | None = None
        #: Whether the Level Graphics dialog is up with its tiles page, which
        #: is the other window whose saves want the capture's slot files kept
        #: (:meth:`_graphics_window_open`).
        self._level_graphics_open = False
        # Whether the next refresh's arrival must re-sync what the Layer 2
        # kind decides -- the palette's offer and the editing mode. Set by a
        # walk across a repoint step, which can flip the kind under chrome a
        # refresh normally has no reason to touch.
        self._layer2_chrome_stale = False
        # -- the project's build, and what has moved since it --
        # What the hand-editable overlay files looked like when the project was
        # last built or opened -- see :meth:`_check_source_files`. Nothing
        # watches them, so this is what an external edit is noticed against.
        #
        # Two of them, because the two questions are different. The build's is
        # what is *owed*: every file differing from it, and the file it
        # assembled that the overlay no longer holds, are the reading that
        # stands until the next build clears it. The last sweep's is what is
        # *new*, and only that is said in the status bar.
        self._built_source_stamps: dict[Path, tuple[int, int]] = {}
        self._source_stamps: dict[Path, tuple[int, int]] = {}
        # Whether the cartridge on the canvas is the one the project's next
        # build would produce, and the project's modification stamp when that
        # was last true -- see :meth:`_sync_rebuild_action`.
        self._build_current = False
        self._built_stamp: int | None = None
        # Which BRKs this cartridge has already been reported for, as
        # ``(address, signature)``. Cleared when a cartridge is opened, which
        # is the only thing that can change what the code at that address is
        # -- see :meth:`_cartridge_broke`.
        self._brks_shown: set[tuple[int, int]] = set()
        # The project build's symbol table, held against the file it was read
        # from -- see :meth:`_build_symbols`. One slot: a stale key re-reads.
        self._symbols_held: tuple[tuple[str, int, int], SymbolTable] | None = None
        # -- the colours: the palette document, and the capture it recolours --
        # The game's colours, and everything needed to show an edit to them
        # without asking the emulator again -- see :meth:`_palette_changed`.
        #
        # The document is the **project's**, not the level's: the shared file
        # outlives every level switch and every trip to the world map, and the
        # custom level palettes are project state too -- which levels wear one
        # is as much the document as what each holds. The two are edited on
        # one surface, so they undo as one stack: `_palette_history` holds the
        # whole `PaletteDocument`, and these two fields mirror its halves.
        self._palette = Palette()
        self._level_palettes = LevelPalettes()
        self._palette_history: History[PaletteDocument] = History(PaletteDocument())
        # The disassembly's own file, which the document's changes are measured
        # from, and the one the cartridge on the canvas was built with. They
        # part company exactly where this project has saved colours the build
        # has not yet placed.
        self._palette_baseline: bytes | None = None
        self._rom_palette: bytes | None = None
        # The palette file the level capture on the canvas was made **under**,
        # which is not always the cartridge's own: a canvas refresh reloads
        # through `test_patches`, and those carry the document's colours. What
        # provenance is checked against, so a colour already edited is still
        # recognised as coming from the file -- see `_palette_under`.
        self._capture_palette: bytes | None = None
        # What the document changes about each of those, which is what a
        # recolour writes onto the capture taken under it. Recomputed whenever
        # the document or either baseline moves. Two, because the two captures
        # are not always taken under the same colours: the world map is always
        # the cartridge's own, a refreshed level is whatever the refresh booted.
        self._palette_over_rom: dict[int, int] = {}
        self._palette_over_capture: dict[int, int] = {}
        # The level's CGRAM as it was captured, and where each of its colours
        # came from. Kept beside the snapshot rather than in it, because the
        # snapshot's own CGRAM is the recoloured one from the moment a colour
        # is changed.
        self._captured_cgram: bytes | None = None
        self._captured_backdrop: int | None = None
        # -- the graphics: the capture's VRAM, and the files it was loaded with --
        # And the same pair for the graphics: the VRAM as captured, and which
        # eight files the level was loaded with. Kept for the CGRAM's reason --
        # the snapshot's own VRAM stops being the capture the moment a slot is
        # pointed at another file -- and used the same way, by measuring what
        # the document now wants against what the capture was made under. See
        # :meth:`_regraphicsed`.
        self._captured_vram: bytes | None = None
        self._captured_graphics: tuple[int, ...] | None = None
        # And the five Layer 3 words it was loaded under
        # (`level_graphics.layer3_words`): LG1-LG4 and LT3 are swapped into
        # the capture the same way.
        self._captured_layer3: tuple[int | None, ...] | None = None
        # And whether the capture was laid out compactly -- BG2 and BG3 in
        # VRAM words $2000-$2FFF -- as the cartridge decided at the load
        # (`LevelSnapshot.compact`), which is what a row previewed into or out
        # of a compact layout is measured against.
        self._captured_compact = False
        # And the Layer 3 setting it was loaded under, which a row naming a
        # Layer 3 tilemap overrules for the picture (`_regraphicsed`).
        self._captured_layer3_setting = 0
        # The files table's formats as the project builds them, and the
        # project write they were read at (`_format_of`).
        self._formats: Callable[[int], int | None] = lambda _number: None
        self._formats_read: tuple[str | None, int] | None = None
        # The animated tiles file the picture was last *synced* under -- the
        # row's ninth byte, which is the one slot a swap cannot carry. Kept so
        # the move can be spotted rather than the state: a level whose row
        # names a file the capture was not loaded with is a level to ask the
        # emulator about again, and asking on the move rather than on the
        # difference is what keeps a cartridge that cannot show it yet -- the
        # feature off, or the rows not built -- from asking on every edit.
        # Read only where there is a capture to measure against, which is what
        # makes `None` here the game's own tiles rather than "not yet asked".
        self._synced_animated: int | None = None
        # Each file's VRAM form, against the project and its write count: a
        # redraw asks for two per moved slot and decoding one costs a couple of
        # milliseconds, which is the whole margin this seam has over a load.
        self._graphics_vram: dict[
            tuple[str, tuple[int, int] | None, int, int], bytes
        ] = {}
        # Each slot's file as VRAM held it **when the capture was taken** --
        # the one thing the capture itself cannot say, since a slot's run is
        # the file with whatever was written over it since. Kept only while
        # the Graphics window is open, because that is when it earns the
        # ~150 ms it costs to work out: see :meth:`_capture_slot_files`.
        self._captured_slot_vram: tuple[bytes, ...] | None = None
        # What the overlay's raw graphics files were at the last such reading,
        # so a change can be measured against it and the reload skipped when
        # every file that moved is one the eight slots hold.
        self._graphics_stamps: dict[Path, tuple[int, int]] = {}
        # A row being previewed but not committed: what the Level Graphics
        # dialog is showing while it is open. The picture follows it, the
        # document does not, so Cancel is the level exactly as it was.
        self._previewed_graphics: bytes | None = None
        # And the same for the header, which the Level Header dialog drives:
        # its four palette settings are the part of it the canvas can answer
        # without a level load. See :meth:`preview_header`.
        self._previewed_header: bytes | None = None
        # And whose capture it was, with the header it arrived under: what
        # provenance is recomputed from when the document -- not the canvas --
        # moves, a level gaining or losing its own palette being the case.
        self._captured_level: int | None = None
        self._captured_header: bytes | None = None
        self._provenance: list[int] | None = None
        # The backdrop is the PPU's fixed colour rather than a CGRAM entry, so
        # where it came from is its own answer. ``None`` when the sky set does
        # not hold the colour the capture is showing.
        self._backdrop_offset: int | None = None
        # The same pair for the world map, one per submap: each wears a palette
        # of its own.
        self._world_captured: tuple[bytes, ...] = ()
        self._world_provenance: list[list[int] | None] = []
        # Whether the palette panel is the surface being worked in -- what
        # decides which document Ctrl+Z and Ctrl+S mean.
        self._palette_active = False
        # And whether the graphics files are: a save from the Level Tiles
        # page or the pixel editor is a step on this stack, each step the
        # files it wrote as they stood before, so Ctrl+Z writes them back.
        self._graphics_active = False
        self._graphics_history: History[dict[int, tuple[bytes, ...]]] = History({})
        # A repaint owed to a picker still being dragged -- see
        # :data:`PALETTE_PREVIEW_MS`.
        self._palette_pending = False

        self._build_canvas()
        self._build_docks()
        self._build_bars()
        self._build_status_bar()
        self._build_menus()

    def _build_canvas(self) -> None:
        """The canvas and the view it is looked at through, and the two event
        filters that get the editing keys to the level."""
        self.canvas = Canvas()
        # Before anything is connected: the canvas is being put where it was left
        # last session, which is not a change to announce or to write back.
        # Snapped, since a hand-edited or older config can name a percentage this
        # build's ladder does not have.
        self.canvas.set_zoom(
            from_percent(load_int_setting(ZOOM_KEY, as_percent(DEFAULT_ZOOM)))
        )
        self.canvas.set_screens(self.options.screens)
        # Every mode-sensitive gesture goes through a dispatcher -- see "the
        # world map mode" below -- so the level handlers stay exactly what they
        # were and the whole mode question lives in one visible block. The
        # zoom is the one signal both modes mean the same thing by.
        self.canvas.cursor_moved.connect(self._canvas_cursor_moved)
        self.canvas.cursor_left.connect(self._canvas_cursor_left)
        self.canvas.zoom_changed.connect(self._show_zoom)
        self.canvas.clicked.connect(self._canvas_clicked)
        # A click on a screen's own number box, which the canvas offers only
        # while the labels are targets -- see `_sync_screen_selecting`. A
        # second click on the same box takes the exit it holds.
        self.canvas.screen_clicked.connect(self._select_screen)
        self.canvas.screen_activated.connect(self._screen_activated)
        # Which document Edit and Ctrl+S act on follows the surface last worked
        # in -- see :meth:`_editing_palettes`. Any gesture on the canvas hands
        # it back to the level or the map.
        for gesture in (
            self.canvas.clicked,
            self.canvas.screen_clicked,
            self.canvas.screen_activated,
            self.canvas.clicked_away,
            self.canvas.right_clicked,
            self.canvas.drag_begun,
        ):
            gesture.connect(self._left_palettes)
        self.canvas.clicked_away.connect(self._canvas_clicked_away)
        # The right button is the eyedropper. It reaches here from the
        # surround as well as from the picture, which is the point: out there
        # it picks nothing, and picking nothing is how a tool is put down
        # without finding a piece of level to do it over.
        self.canvas.right_clicked.connect(self._canvas_right_clicked)
        self.canvas.double_clicked.connect(self._canvas_double_clicked)
        self.canvas.drag_begun.connect(self._canvas_drag_begun)
        self.canvas.drag_moved.connect(self._canvas_drag_moved)
        self.canvas.drag_ended.connect(self._canvas_drag_ended)
        self.canvas.right_drag_begun.connect(self._canvas_right_drag_begun)
        self.canvas.right_drag_moved.connect(self._canvas_right_drag_moved)
        self.canvas.right_drag_ended.connect(self._canvas_right_drag_ended)

        # The view is what the canvas is looked at through: it scrolls, pans and
        # zooms, and the canvas itself stays a picture of a fixed size.
        self.view = CanvasView(self.canvas)
        self.setCentralWidget(self.view)
        # The one thing that floats over the picture: the world map's reveal
        # cap, up only while the Events row is being edited. A child of the
        # viewport rather than of the canvas, so it stays in the corner
        # being looked at while the map pans and zooms under it -- see
        # `_sync_reveal_filter`, which is the whole of when it is there.
        self.reveal_filter = RevealFilter(self.view.viewport())
        self.reveal_filter.capped.connect(self._reveal_capped)
        # The arrows and the rest of the bare editing keys are taken off the
        # view before it scrolls on them -- see eventFilter. Watched on the view
        # rather than on the application, so those are only ever asked about
        # keys already aimed at the picture.
        self.view.installEventFilter(self)
        # R acts where the pointer is, so it is the picture's from wherever
        # the keyboard is in the window while the pointer is over the level --
        # claimed as space is, and left to a field being typed into.
        self.view.set_pointer_keys(partial(self._start_key, elsewhere=True))
        # Whatever holds the keyboard, for the other half of eventFilter: the
        # *shortcuts* that act on the level have to reach it from wherever the
        # keyboard is, which is a question asked of the focused widget rather
        # than of the picture. See `_wants_the_level_key` and
        # `_follow_the_keyboard`.
        application = QApplication.instance()
        if application is not None:
            application.focusChanged.connect(self._follow_the_keyboard)

    def _build_docks(self) -> None:
        """The right-hand docks, the two non-level modes that share them, and
        the windows built beside them.

        Two occupants of one spot -- the create panel and the world map's
        tile palette -- tabbed with the properties panel, and only the
        current mode's visible. Widgets, mode objects and a timer only:
        every field the window reads is declared in ``__init__``."""
        # Above the properties panel and on the same side, because the two are a
        # pair: this one says what the picture could contain and that one says
        # what one record in it does. Tabbed together rather than stacked, so
        # the dock's width is spent on one of them at a time -- a catalogue of
        # names and a column of value boxes both want the room, and neither is
        # looked at while the other is being used. One dock with a page per
        # editing environment: the level's catalogue, the world map's tile
        # palette and the Map16 environment's VRAM chars, turned to by
        # `_apply_editing_chrome`. The pages are named here as the window has
        # always known them; the dock owns nothing but the turn.
        self.offers = OfferDock(self)
        self.create = self.offers.create
        self.tile_palette = self.offers.tile_palette
        self.map16_panel = self.offers.map16_panel
        self.create.armed.connect(self._arm_placement)
        # The level's third placeable thing lives in the same panel, under its
        # own tab: the Layer 2 background's page of blocks. It says what was
        # picked on its own signal, because a block number is not an entry --
        # and the *tab* says which editing mode a gesture on the level is in,
        # which is `set_level_editing`'s to decide, exactly as the level bar's
        # Editing box is.
        self.level_tile_palette = self.create.layer2
        self.level_tile_palette.armed.connect(self._bg_armed)
        self.create.editing_picked.connect(self.set_level_editing)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.offers)

        # What the panel is offering, and the round trips that fill it in. It
        # reads the window through `_held` -- asked afresh each time rather than
        # captured, because a probe outlives several edits.
        self._catalog = Previews(self.create, self._held, self)
        self._catalog.shaped_ready.connect(self._draw_marks)

        self.properties = PropertiesDock(self)
        self.properties.edited.connect(self._commit_field)
        # Escape in a field is "I am done here": the keyboard goes back to the
        # picture, where the arrows move what is held rather than stepping a
        # spin box. The selection stays -- what was let go of is the panel.
        self.properties.dismissed.connect(self.view.setFocus)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.properties)
        self.tabifyDockWidget(self.offers, self.properties)
        # The properties panel in front on a first run: it is the one that
        # answers a click on the level, which is the first thing anybody does.
        # A remembered arrangement overrides this -- see `_restore_geometry`.
        self.properties.raise_()

        # The palettes, in every mode: the colours are the game's rather than
        # any one level's.
        self.palette_dock = PaletteDock(self)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.palette_dock)
        self.tabifyDockWidget(self.palette_dock, self.properties)
        self.palette_dock.picked.connect(self._entered_palettes)
        # A panel that has been put away is not the surface being worked in,
        # however recently it was.
        self.palette_dock.visibilityChanged.connect(self._palette_shown)
        self.palette_dock.previewed.connect(self._preview_color)
        self.palette_dock.committed.connect(self._commit_color)
        self.palette_dock.cancelled.connect(self._cancel_color)
        self.palette_dock.reset_asked.connect(self._reset_color)
        self.palette_dock.reset_all_asked.connect(self._reset_colors)
        self.palette_dock.custom_toggled.connect(self._custom_palette_toggled)
        self.palette_dock.import_asked.connect(self._import_level_palette)
        self.palette_dock.save_asked.connect(self.save_palettes)
        # Closing the panel settles unsaved colours first -- see
        # :meth:`_may_close_palettes`.
        self.palette_dock.set_close_guard(self._may_close_palettes)
        # Everything the world map mode is: its document, selection and
        # gestures, behind this window -- see shiny_mushroom.ui.overworld_mode.
        # Handed the shared widgets and two callbacks, so what an edit means
        # for the actions and the title stays this window's decision.
        self._world = OverworldMode(
            self.canvas,
            self.view,
            self.properties,
            self.tile_palette,
            self._position_label_text,
            self._world_changed,
        )
        # A row added to one of the map's growable tables is priced against
        # the project's own build -- its symbol file, read once per cartridge
        # and kept until the next one loads, since a rebuild reopens the ROM.
        self._world.price_room = self._price_world_room
        # And where a level cell's Level picker gets its rows: the same list
        # the toolbar's Level box is filled from, read live so it follows the
        # cartridge whose tree names them.
        self._world.level_choices = lambda: self._level_choices
        # And a level cell's panel button opens the window the Level menu's
        # row opens, on the cell the panel is describing.
        self._world.open_load_path = self.view_load_path
        # And the button beside a level cell's number: leave the map and edit
        # the level the tile loads, through both unsaved-work questions.
        self._world.open_level = self.open_level_from_map
        # The four table editors over the same world document -- modeless
        # views, refreshed by `_world_changed` and closed with the mode.
        self.world_tables = WorldTables(
            self._world,
            self,
            self._adopt_shortcuts,
            self._status_message,
            lambda: self._map_shape,
        )
        # The Level Exits window: the open level's screen exits as a table,
        # built on first open and kept, refreshed by `_show_screen_exits`
        # wherever the screen labels are -- the two are one statement about
        # the level and follow the document together.
        self._level_exits = LevelExits(
            self,
            lambda: self._doc,
            lambda: self._level_choices,
            self._entrances_offered,
            self._adopt_shortcuts,
            self.commit_screen_field,
            self.add_screen_exit,
            self._select_screen,
        )
        # Everything the Map16 editing environment is: its document,
        # selection and gestures, behind this window like the world map's --
        # see shiny_mushroom.ui.map16_mode.
        self._map16 = Map16Mode(
            self.canvas,
            self.view,
            self.properties,
            self.map16_panel,
            self._position_label_text,
            self._map16_changed,
            self._world,
        )
        self._palette_timer = QTimer(self)
        self._palette_timer.setSingleShot(True)
        self._palette_timer.setInterval(PALETTE_PREVIEW_MS)
        self._palette_timer.timeout.connect(self._flush_palette_preview)

    def _build_bars(self) -> None:
        """The toolbars, each registered with the modes it belongs to."""
        #: Which toolbars each editor mode puts up, swapped in one place --
        #: see shiny_mushroom.ui.toolbars. Bars register as they are built,
        #: and :meth:`_show_mode_chrome` switches the whole set at once.
        self.toolbars = ModeToolbars()

        self.level_bar = LevelBar(self)
        self.level_bar.level_requested.connect(self._level_picked)
        self._name_levels()
        self.level_bar.editing_picked.connect(self.set_level_editing)
        # Nothing can be asked for until there is a cart to ask. The starting
        # state only, said as the bar is built and before there are menu
        # actions to go with it; from here on the answer is
        # :meth:`sync_level_rows`' alone.
        self.level_bar.setEnabled(False)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, self.level_bar)
        self.toolbars.add(self.level_bar, {EditorMode.LEVEL})

        # The world map's own picker, taking the level bar's turn: each mode's
        # bar is up only while its mode is.
        self.world_bar = WorldBar(self)
        self.world_bar.submap_picked.connect(self._go_to_submap)
        self.world_bar.auto_select_picked.connect(self._world.set_auto_select)
        self.world_bar.palette_picked.connect(self._world.set_palette)
        # The panel shows the framed submap's colours, so it follows the pick.
        self.world_bar.palette_picked.connect(lambda _: self._show_palette())
        # The palette's tab is the one truth about the editing layer; the
        # bar's box is a second handle on it, kept saying the same thing.
        self.world_bar.layer_picked.connect(self._world_layer_picked)
        self.tile_palette.tab_changed.connect(self._world_layer_changed)
        # The Warps/Exits tab arms nothing: its rows reach a warp or path-exit
        # entry already on the map, so a pick is a selection rather than
        # something in hand.
        self.tile_palette.transfer_picked.connect(self._world.select_transfer)
        # A colour of the row being placed under, opened in the Palettes panel.
        self.tile_palette.colour_activated.connect(self.show_palette_offset)
        # And the stamp tabs' button: the sheet the blocks come off, opened
        # in the Tilemap editor.
        self.tile_palette.edit_sheet_asked.connect(self._edit_stamp_sheet)
        self.world_bar.event_picked.connect(self._world_event_picked)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, self.world_bar)
        self.toolbars.add(self.world_bar, {EditorMode.WORLD})

        # And the Map16 environment's, taking the same turn.
        self.map16_bar = Map16Bar(self)
        self.map16_bar.sheet_picked.connect(self._map16_sheet_picked)
        self.map16_bar.editing_picked.connect(self.set_map16_editing)
        self.map16_bar.page_picked.connect(self._map16_page_picked)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, self.map16_bar)
        self.toolbars.add(self.map16_bar, {EditorMode.MAP16})

        # Beside the level bar rather than inside it: a picture zooms whether or
        # not there is a cart behind it, and the level bar is switched off
        # whenever there is nothing to ask for.
        self.zoom_bar = ZoomBar(self.canvas.zoom, self)
        self.zoom_bar.zoom_requested.connect(self.view.set_zoom)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, self.zoom_bar)
        self.toolbars.add(self.zoom_bar)  # every mode's: a picture always zooms

        # At the bottom, where a search bar belongs and where it is furthest
        # from the level picker: the two both move the canvas somewhere else,
        # and having them adjacent would make the wrong one easy to reach for.
        self.find_bar = FindBar(self)
        self._wire_find()
        self.addToolBar(Qt.ToolBarArea.BottomToolBarArea, self.find_bar)
        # Greyed rather than hidden outside the level: its visibility is the
        # user's -- put down from the toolbar menu, brought back by Ctrl+F --
        # so the mode must not write it.
        self.toolbars.add(self.find_bar, {EditorMode.LEVEL}, hides=False)

    def _build_status_bar(self) -> None:
        """The permanent status widgets, and the dialog for a first load."""
        self._position_label = QLabel()
        # What the cursor is over, when that is a sprite. A marker can say
        # "something is here" but not what, and at 1x there is no room to write
        # it into the picture.
        self._sprite_label = QLabel()
        # Shown only while a load that replaces the level is in flight, and
        # indeterminate because there is nothing to report a fraction of: the
        # emulator runs the cart's own loader and either finishes or does not.
        # It sits beside the "Loading level $XXX..." message rather than
        # replacing it, so the bar says *that something is happening* and the
        # message says what.
        self._loading_bar = QProgressBar()
        self._loading_bar.setRange(0, 0)
        self._loading_bar.setTextVisible(False)
        self._loading_bar.setMaximumWidth(BUSY_BAR_WIDTH)
        self._loading_bar.hide()
        # Permanent, so a transient message (the byte count after a load) slides
        # in beside them rather than replacing them.
        self.statusBar().addPermanentWidget(self._loading_bar)
        self.statusBar().addPermanentWidget(self._sprite_label)
        self.statusBar().addPermanentWidget(self._position_label)

        # The other half of the same story, for the one load the bar is not
        # enough for: a cartridge's first level, which is seconds of booting and
        # probing rather than the fifth of a second a switch costs. Built here
        # and shown when there is one, so there is one dialog for the window's
        # life rather than one per load. See shiny_mushroom.ui.loading.
        self._loading_dialog = LevelLoadingDialog(self)

    def _build_menus(self) -> None:
        """The menus, the view bars made out of them, and the starting state.

        Last, because every row is wired to a widget or an option above."""
        #: The menu rows that have to be kept in step afterwards, built by
        #: :func:`shiny_mushroom.ui.menus.build`. Last, because every one of them
        #: is wired to a widget or an option above.
        #:
        #: Not ``actions``, which is ``QWidget``'s own method for the actions
        #: added to a widget: an attribute of that name would shadow it, and the
        #: next caller of ``window.actions()`` would get a ``TypeError`` out of
        #: something that reads as ordinary Qt.
        self.menu_actions = menus.build(self)
        self._build_animations()

        # The View toggles again, as square buttons beside the zoom -- the very
        # action objects the menu holds, so a button and its row check and grey
        # out together with nothing to sync. After the menus, because they are
        # made of them: one bar per mode, swapped with the rest of the chrome.
        self.view_bar = ViewBar(
            self.menu_actions, LEVEL_BUTTONS, "View", "view-bar", self
        )
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, self.view_bar)
        self.toolbars.add(self.view_bar, {EditorMode.LEVEL})
        self.world_view_bar = ViewBar(
            self.menu_actions, WORLD_BUTTONS, "Map View", "world-view-bar", self
        )
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, self.world_view_bar)
        self.toolbars.add(self.world_view_bar, {EditorMode.WORLD})
        # The mode bar: every environment's, since it is how each is reached
        # from the others, and ahead of whichever environment's picker is up
        # so it reads as the row's heading.
        self.mode_bar = ModeBar(self.menu_actions, self)
        self.insertToolBar(self.level_bar, self.mode_bar)
        self.toolbars.add(self.mode_bar, head=True)
        # Every bar is registered: put up the starting mode's arrangement.
        self.toolbars.enter(self._mode)
        # Two of them start out asking a question nothing has answered yet: what
        # there is to undo, and whether the trail goes anywhere.
        self.sync_edit_actions()
        self.sync_go_menu()
        # The view starts focused rather than the first focusable widget on the
        # toolbars, which would be the zoom box - where the keyboard is not much
        # use and space steps the value. Not what makes hold-space-to-pan work:
        # the view takes space back off whichever widget holds the keyboard
        # whenever the pointer is over the picture.
        self.view.setFocus()
        self._restore_geometry()
        self._show_zoom(self.canvas.zoom)
        self._update_title()

    def _build_animations(self) -> None:
        """The level's animations on the canvas and their panel, tabbed
        with the palettes: the View menu's Play Animations row is the
        panel's play button."""
        self.animations = LevelAnimations(
            lambda: self._snapshot,
            lambda: self._project,
            lambda: self._layers,
            self._picture,
            lambda: self._level_has_the_canvas,
            self._show_picture,
            self._draw_level,
            self,
        )
        panel = self.animation_panel = AnimationPanel(self.menu_actions.animate, self)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, panel)
        self.tabifyDockWidget(self.palette_dock, panel)
        self.properties.raise_()
        panel.changed.connect(self.animations.set_triggers)
        panel.fired.connect(self.animations.fire)
        panel.restarted.connect(self.animations.restart)
        self.animations.stepped.connect(panel.show_frame)
        self.animations.tables_changed.connect(self._show_animation_tables)

    def set_animating(self, on: bool) -> None:
        """Play the level's animations on the canvas, or put the capture
        back."""
        self.animations.set_playing(on and self._snapshot is not None)
        if on and self.animations.playing:
            self.animation_panel.show()
            self.animation_panel.raise_()

    def _show_animation_tables(self) -> None:
        preview = self.animations.preview
        if preview is None:
            return
        self.animation_panel.show_tables(
            self.animations.triggers_used(), preview.problems
        )
        self.animation_panel.set_triggers(preview.triggers)

    # -- what there is to do -------------------------------------------------
    #
    # An action is a keyboard shortcut as well as a menu row, and a disabled
    # action's shortcut is a dead key -- so what a row can act on is answered as
    # the answer changes, not when the menu opens. The other two of these live
    # with their subject: `sync_go_menu` with the trail, `sync_project_menu`
    # with the project.

    def sync_level_rows(self) -> None:
        """Arm what acts on the level on the canvas.

        Four menu rows and the level bar, from the three facts that decide
        them: which mode holds the canvas, whether a level is held, and whether
        a load is in flight. One function because three places used to answer
        it and did not agree -- a level arriving armed the rows whatever the
        mode was, which is the level's chrome over a canvas the world map
        still owns.

        The bar is the busy indicator as well as the picker, which is why the
        load is one of the three: it goes off for a load's duration and comes
        back with the picture or with the failure.

        Test is deliberately not asked the mode question. It follows the mode
        the way Save does -- same row, same key, testing whatever is being
        edited -- so what it needs is a cartridge with a level in it, which is
        what a map run carries too.
        """
        rows = self.menu_actions
        level_mode = self._mode is EditorMode.LEVEL
        holding = level_mode and self._doc is not None
        rows.header.setEnabled(holding)
        rows.graphics_row.setEnabled(holding)
        rows.level_animations.setEnabled(holding)
        rows.exits.setEnabled(holding)
        rows.test.setEnabled(self._doc is not None)
        # The Map16 environment's door, armed eagerly rather than when its
        # menu opens: the row carries a shortcut, and a disabled action's
        # shortcut is a dead key. It draws in a level's graphics, so it
        # needs a project for the tables and a level to draw them with.
        rows.map16_mode.setEnabled(
            self._project is not None and self._snapshot is not None
        )
        self.sync_mode_rows()
        self.level_bar.setEnabled(
            level_mode and self._path is not None and not self._loading
        )

    def sync_edit_actions(self) -> None:
        """Grey out what there is nothing to do.

        **Called whenever the document or the selection moves, not only when the
        menu opens.** These actions carry the keys as well as the menu rows, and
        a disabled action's shortcut is a dead key -- so an undo action left
        stale is Ctrl+Z doing nothing until the Edit menu has been opened once,
        which is exactly what it looked like. Two call sites cover every way the
        answer can change: :meth:`_settle` for the document and :meth:`_select`
        for the selection, plus the two places a level arrives and leaves.
        """
        rows = self.menu_actions
        surface = self._edit_surface()
        # Re-run on every mode switch as well, or Ctrl+Z is a dead key -- the
        # same trap the docstring above names.
        rows.undo.setEnabled(surface.can_undo)
        rows.redo.setEnabled(surface.can_redo)
        # And name the step each would take, so what an undo will do is
        # read before it is pressed rather than found out after.
        rows.undo.setText(menus.walk_row("&Undo", surface.undo_label))
        rows.redo.setText(menus.walk_row("&Redo", surface.redo_label))
        # Three rows asking one question: is anything held. Written once,
        # because three copies of `setEnabled` is three chances for one of them
        # to be left out when a fourth is added.
        for row in (rows.cut, rows.copy, rows.delete):
            row.setEnabled(surface.can_copy)
        for row in (rows.forward, rows.back, rows.duplicate):
            row.setEnabled(surface.can_order)
        # Paste asks the clipboard rather than the selection, and somewhere to
        # put it: what was copied outlives both the selection it came from and
        # the level it came out of.
        rows.paste.setEnabled(surface.can_paste)
        # The level's selection whichever surface Edit is on: it describes,
        # and changes nothing.
        rows.copy_text.setEnabled(self._can_copy_as_text)
        # The search follows the document and the selection through the same
        # door: the index, the bar's results and Find Uses of Selection.
        self._sync_find()

    def _edit_surface(self) -> _EditSurface:
        """What the Edit rows act on, from the mode the window is in.

        The one place the three-way choice is made -- see
        :class:`_EditSurface` for why it is worth having only one.
        """
        if self._editing_graphics():
            # The graphics files, after a save from the Level Tiles page or
            # the pixel editor: a document of the project's, like the
            # palettes, with a stack of its own. Nothing to copy or paste
            # here -- the files are edited in their own windows.
            history = self._graphics_history
            return _EditSurface(
                walk=self._walk_graphics,
                copy=lambda: None,
                cut=lambda: None,
                delete=lambda: None,
                paste=lambda: None,
                commit_field=lambda key, value: None,
                can_undo=history.can_undo,
                can_redo=history.can_redo,
                undo_label=history.undo_label,
                redo_label=history.redo_label,
                can_copy=False,
                can_paste=False,
                can_order=False,
            )
        if self._editing_palettes():
            # The palettes are a document of their own, and the panel showing
            # them is where Edit acts while it has the focus. Not by *mode*
            # like the three below, because the colours are the game's rather
            # than any one level's: they are editable in both modes, and an
            # undo that took back a colour because the canvas happened to be
            # showing a level would be routed by the wrong question.
            history = self._palette_history
            return _EditSurface(
                walk=self._walk_palette,
                # A colour is not a record and not a tile. There is nothing to
                # take a copy of, and nothing a paste could mean.
                copy=lambda: None,
                cut=lambda: None,
                delete=lambda: None,
                paste=lambda: None,
                commit_field=lambda key, value: None,
                can_undo=history.can_undo,
                can_redo=history.can_redo,
                undo_label=history.undo_label,
                redo_label=history.redo_label,
                can_copy=False,
                can_paste=False,
                can_order=False,
            )
        if self._mode is EditorMode.WORLD:
            world = self._world
            history = world.history
            return _EditSurface(
                walk=self._walk_world,
                copy=world.copy_selection,
                cut=world.cut_selection,
                delete=world.delete_selection,
                paste=world.paste,
                commit_field=world.commit_field,
                can_undo=history is not None and history.can_undo,
                can_redo=history is not None and history.can_redo,
                undo_label="" if history is None else history.undo_label,
                redo_label="" if history is None else history.redo_label,
                can_copy=world.can_copy,
                can_paste=world.can_paste,
                can_order=False,
            )
        if self._mode is EditorMode.MAP16:
            sheet = self._map16
            return _EditSurface(
                walk=self._walk_map16,
                copy=sheet.copy_selection,
                cut=sheet.cut_selection,
                delete=sheet.delete_selection,
                paste=sheet.paste,
                commit_field=sheet.commit_field,
                can_undo=sheet.can_undo,
                can_redo=sheet.can_redo,
                undo_label=sheet.undo_label,
                redo_label=sheet.redo_label,
                can_copy=sheet.can_copy,
                can_paste=sheet.can_paste,
                can_order=False,
            )
        history = self._history
        if self._painting:
            return _EditSurface(
                walk=self._walk_history,
                copy=self._bg_copy,
                cut=self._bg_cut,
                delete=self._bg_delete,
                paste=self._bg_paste,
                # Painting selects blocks, not records, and the panel
                # describes records: there is no field to commit.
                commit_field=lambda key, value: None,
                can_undo=history is not None and history.can_undo,
                can_redo=history is not None and history.can_redo,
                undo_label="" if history is None else history.undo_label,
                redo_label="" if history is None else history.redo_label,
                can_copy=bool(self._bg_selection),
                can_paste=self._bg_clipboard is not None
                and self._background_editable(),
                can_order=False,
            )
        held = bool(self._selection)
        return _EditSurface(
            walk=self._walk_history,
            copy=self._copy_records,
            cut=self._cut_records,
            delete=self._delete_records,
            paste=self._paste_records,
            commit_field=self._commit_record_field,
            can_undo=history is not None and history.can_undo,
            can_redo=history is not None and history.can_redo,
            undo_label="" if history is None else history.undo_label,
            redo_label="" if history is None else history.redo_label,
            can_copy=held,
            can_paste=self._doc is not None and bool(self._clipboard),
            can_order=held,
        )

    # -- what the canvas shows ----------------------------------------------

    def _base_caveat(self) -> str:
        """What this base cannot show, as a clause to append to a message.

        A base whose player capture is declared off draws no marker, and says
        so here: someone who cannot find Mario should not have to guess whether
        the editor lost him or the level did. No base in the registry declares
        that today -- a base that hands the game's routines to a coprocessor
        renders its levels, its sprites and its player exactly as the default
        base does -- so this is what the next one that cannot would say, and
        the clause is empty until there is one. See
        :class:`~smw_tools.bases.DrivenPaths`.
        """
        if self._addresses.driven.player_art:
            return ""
        return " - the player marker is not drawn on this base"

    @property
    def _addressable(self) -> bool:
        """Whether the image in hand is a cartridge these offsets mean anything
        in.

        Everything the window reads out of a ROM is reached through the base's
        pointer tables, and the first of them is the Layer 1 table -- so an image
        too short to hold it is not a cartridge this file can follow. A byte map
        is one such image and so is the stub the suite's loader hands back, and
        the honest answer for both is to make no patches rather than to read off
        the end of a short file.

        Asked in the three places that build cartridge patches -- a test run, a
        project's saved level, and the catalogue probe -- and asked here rather
        than three times over, because the three had drifted into three
        different explanations of one rule.
        """
        return cart_patches.addressable(self._rom, self._addresses)

    def _use_base(self, path: Path | None) -> None:
        """Take the ROM base and target ``path`` was built on, or the defaults.

        A project records the base its overlay is written against, and its
        cartridge is assembled from that base -- so the pointer tables, the
        secondary header and the routines a rebuild is driven through are all
        that base's. The target rides along because version conditionals move
        tables: a ``J`` project's bank 4 sits two bytes on from ``U``'s.
        Anything else, including a cartridge opened by hand while a project
        happens to be open, is read through the default base and target: it is
        the five shipped releases' base, and a file the editor did not
        assemble has no better claim than that.
        """
        project = self._project
        ours = (
            project is not None
            and path is not None
            and _same_file(path, rom_path(project))
        )
        self._base_id = project.base_id if ours and project else None
        self._target_id = project.target_id if ours and project else None
        # The project cartridge's own answers, where its build wrote a symbol
        # file -- the record of where *that* build put each table, which is
        # what stays right when a patch moves one. Anything else reads through
        # the base's declarations, as before. A symbol file that does not
        # describe this base's build is refused by the resolver; the
        # declarations are the honest remainder, and the person is told.
        self._role_addresses = None
        self._role_counts = None
        # And what that build put *in* the cartridge beyond the stock game:
        # its own record, not the patch manifest -- a patch enabled since is a
        # claim about the next build, and this one is reading this ROM.
        self._features = project.features if ours and project else ()
        # And how long it is, which travels with them for the same reason.
        # The build's record where the ROM is ours, and the file's own length
        # otherwise -- a cartridge opened by hand still has a length.
        self._rom_size = (
            project.rom_size_built
            if ours and project
            else size_for(_rom_length(path), rom_base(self._base_id).sizes)
        )
        if ours and project:
            try:
                self._role_addresses = role_addresses(project)
                self._role_counts = role_counts(project)
            except BuildError as error:
                self.statusBar().showMessage(str(error), 8000)
        try:
            self._addresses = Addresses.for_base(
                self._base_id,
                self._target_id,
                self._role_addresses,
                self._features,
                self._role_counts,
                self._rom_size,
            )
        except FeatureError as error:
            # A cartridge claiming a capability this build has no declaration
            # for is read as the stock base rather than not at all: every
            # unmoved table still answers, which is most of them, and the one
            # thing that must not happen is a silent read through the wrong
            # ones. So it is said, and the features are dropped.
            self._features = ()
            self._addresses = Addresses.for_base(
                self._base_id,
                self._target_id,
                self._role_addresses,
                counts=self._role_counts,
                rom_size=self._rom_size,
            )
            self.statusBar().showMessage(
                f"{error} -- reading this cartridge as a stock {self._base_id}", 8000
            )
        # And how many entries each of the world map's tables holds on it,
        # which every part of the document is read and written against -- a
        # cartridge whose feature grew one has more rows to edit, and one
        # whose last save grew a growable table holds what its build
        # measured -- and this is what carries that from the capture through
        # to the fragment a save emits.
        self._map_shape = MapShape.of(
            applied(rom_base(self._base_id), self._features, self._rom_size)
            if self._features
            else None,
            self._role_counts,
        )
        # And whether the create panel's Custom Tiles tab can be opened at
        # all, which is this same reading: the four direct-tile objects come
        # with the feature, so a cartridge without it has nothing that tab
        # could place. Here, where the cartridge is taken, rather than off a
        # level's capture -- the tab is a fact about the cartridge, the
        # Tilemap editor's Custom tiles sheet reads it from exactly here
        # (:meth:`_custom_container`), and two readings of one fact drift:
        # the capture's arrives only down the paths that open a document,
        # and a tab greyed on a cartridge that carries the feature is a tab
        # nothing later turns back on.
        self.create.offer_custom(self._addresses.custom_tiles_pages is not None)

    def load_file(self, path: Path) -> None:
        """Read ``path`` and render it onto the canvas.

        The one way a cartridge reaches the canvas: the project's own build
        when one is opened, or a path handed in on the command line.
        """
        try:
            size = path.stat().st_size
            if size > MAX_FILE_BYTES:
                self._alert(
                    f"{path.name} is {size / 1024 / 1024:.1f} MB, over the "
                    f"{MAX_FILE_BYTES // 1024 // 1024} MB limit."
                )
                return
            data = path.read_bytes()
        except OSError as error:
            # strerror, not the exception: the filename is already in the
            # message, and repeating the whole repr reads as a crash report.
            self._alert(f"Could not read {path.name}.", detail=error.strerror or "")
            return
        self._close_play()
        self._release_loader()
        # A new cartridge is new code: an exception reported over the last one
        # says nothing about this one, and it should be shown again if it is
        # still there.
        self._brks_shown.clear()
        outgoing, self._path = self._path, path
        self._world_runs = None
        # Before anything reads the image: every offset below is resolved
        # through this.
        self._use_base(path)
        # Headerless, because that is the numbering every offset in
        # shiny_mushroom.emu.smw uses and what the emulator's own copy holds. The
        # byte map above is drawn from the file as it is.
        self._rom = headerless(data)
        # What this cartridge's own colours are, which is what a capture's CGRAM
        # will have come from -- and not always what the project has saved.
        self._read_rom_palette()
        # And where a screen exit marked Secondary entrance lands, which is a
        # table of the cartridge's however it was opened.
        self._read_entrances()
        self._remeasure_palette()
        self._level = None
        self._forget_level()
        # The world map is the outgoing cartridge's too, and the new one has
        # its own; the mode's action arms below, once there is a cart to ask.
        self._forget_overworld()
        # And where you have been, when what is opening is a *different*
        # cartridge: a project switch comes through here rather than through
        # `close_file`, and level $105 of the next cart is somewhere else
        # entirely. The same file reopened is the same cartridge -- a rebuild
        # lands right back here -- so that trail is still of places in it.
        if outgoing is not None and not _same_file(outgoing, path):
            self._trail.clear()
            # And what was copied out of it, for the reason `close_file`
            # gives at length: an object number is whatever the *cartridge's*
            # tables say it is, and a record pasted into a different cart
            # would come out as whatever that one's say. Only a different
            # cart, so a copy survives the rebuild a Test Level does.
            self._clipboard = ()
            self._clipboard_tileset = None
            self._bg_clipboard = None
        # Every object and sprite in the cartridge, and in the project's saved
        # levels over it, before a single level is loaded. Synchronous because
        # it is cheap enough to be: no emulator is involved - see
        # shiny_mushroom.index. A file that is not a cartridge indexes to
        # nothing rather than failing, which is what lets this sit in the path
        # that also opens one as a byte map.
        self._index_cartridge()
        # Every byte the Audio window shows is in this image, so a rebuild --
        # which lands right back here -- is exactly when its reading is stale.
        self._refresh_audio()
        self.canvas.set_image(bytes_to_image(data))
        self.menu_actions.world_map.setEnabled(True)
        self.menu_actions.load_path.setEnabled(True)
        self.sync_level_rows()
        self._update_title()
        self.statusBar().showMessage(f"{len(data):,} bytes", 5000)
        # And straight into a level. The byte map above is what the file *is*,
        # which is worth a glance and is not what the editor is for; opening a
        # cart and then having to ask for a level is a step nobody wants twice.
        # The picture stands until the load arrives a couple of seconds later.
        self.load_level(self.level_bar.level)

    def close_file(self) -> None:
        """Clear the canvas, asking about the level in hand first."""
        if not self._may_discard():
            return
        self._drop_file()

    def _drop_file(self) -> None:
        """Clear the canvas of the open cartridge, the question already
        answered -- :meth:`close_file`'s teardown, which a project switch
        whose build failed takes too (:meth:`use_project`)."""
        self._close_play()
        self._release_loader()
        self._path = None
        self._use_base(None)
        self._rom = None
        self._level = None
        # The colours the closing cartridge was wearing, and where the capture's
        # came from. The document stays -- it belongs to the project.
        self._rom_palette = None
        self._palette_over_rom = {}
        self._palette_over_capture = {}
        self._capture_palette = None
        self._captured_cgram = None
        self._captured_level = None
        self._captured_header = None
        self._previewed_header = None
        self._provenance = None
        self._backdrop_offset = None
        self._world_captured = ()
        self._world_provenance = []
        self._show_palette()
        # The clipboard holds records out of that cart's vocabulary. It outlives
        # a level change deliberately -- copying out of one level and into
        # another is the point of having one -- but an object number is whatever
        # the *cartridge's* tables say it is, and the next one may not say the
        # same thing. Cleared before the level is forgotten, which is what greys
        # Paste out: that is where the edit actions are put back in step.
        self._clipboard = ()
        self._clipboard_tileset = None
        # The pattern clipboard's bytes read through the cart's own Map16
        # page, so it goes down with the cart for the record clipboard's
        # reason.
        self._bg_clipboard = None
        self._forget_level()
        self._forget_overworld()
        # The index belongs to the cartridge, not to the level: searching a
        # closed ROM would offer to jump into a file nobody has open.
        self._drop_index()
        # The trail is of places in *that* cart; level $105 of the next one is
        # somewhere else entirely.
        self._trail.clear()
        self.canvas.set_image(bytes_to_image(b""))
        self.menu_actions.load_path.setEnabled(False)
        self._close_load_path()
        self._level_exits.close()
        self.sync_level_rows()
        self._update_title()

    # The level's two record streams, read out of the document. Properties
    # rather than fields because there is now exactly one place a record lives -
    # an edit rewrites both streams, and a second copy kept beside them would be
    # a chance for the picture and the document to disagree.

    @property
    def _objects(self) -> tuple[LevelObject, ...]:
        """The object stream a gesture is working -- Layer 1's, or Layer 2's
        while the Layer 2 mode is up over a level whose Layer 2 is a level.

        The one place the alternate pathway is chosen: what a click selects,
        what a marquee catches, what the outlines are drawn from and what the
        readout counts are all this list, so routing it here is what makes
        every record gesture reach Layer 2 without any of them knowing there
        is a second stream.
        """
        if self._doc is None:
            return ()
        return self._doc.layer2_objects if self._on_layer2 else self._doc.objects

    @property
    def _sprites(self) -> tuple[Sprite, ...]:
        return () if self._doc is None else self._doc.sprites

    def _redraw_over(self, previous: LevelSnapshot | None) -> None:
        """Bring the picture up to date, repainting it where that is enough.

        A level's picture is megabytes and rendering one costs 11 to 37 ms; an
        edit changes almost none of it. So a reload asked for by an edit
        compares the two snapshots' tilemaps and repaints only the blocks they
        disagree about -- measured on level ``$105``, four blocks and ~0.4 ms
        for a single-object move, against 37 ms to draw the level again.

        The comparison and its bail-out are
        :func:`~shiny_mushroom.level.changed_blocks`; ``None`` from it means
        something the whole picture is drawn from moved, and the answer is the
        render. Opening a level has nothing to repaint and always renders.
        """
        if previous is None or self._snapshot is None or not self._picture.drawn:
            self._draw_level()
            return
        moved = changed_blocks(
            previous, self._snapshot, self._shape, layer3=self.options.layer3
        )
        if moved is None:
            self._draw_level()
            return
        self._repaint_level(block_runs(self._picture_snapshot, moved, **self._layers))
        self._draw_marks()

    @property
    def _layers(self) -> dict[str, bool]:
        """Which of the level's layers the picture is asked for, as the
        keywords both :meth:`Picture.render` and :func:`block_runs` take them
        under -- the render and the repaint have to be of the same picture."""
        return {
            "layer2": self.options.layer2,
            "layer3": self.options.layer3,
            "layer1": self.options.layer1,
        }

    def _draw_level(self) -> None:
        """Re-render the level's pixels from the held snapshot, and show them.

        Kept separate from :meth:`_show_level` because a redraw must not mean a
        reload: the emulator round trip is ~260 ms and the render 11 to 37 --
        Layer 1 alone against Layer 1 composited over Layer 2 -- so re-rendering
        is the cheap half and there is no reason to cache a second picture.

        The whole picture is the expensive way, and an edit does not use it --
        see :meth:`_repaint_level` and :meth:`_redraw_over`.
        """
        if self._snapshot is None:
            return
        self._picture.render(self._picture_snapshot, **self._layers)
        self._level_stale = False
        self._show_picture()
        self._draw_marks()

    def _repaint_level(self, runs: tuple[tuple[int, bytes], ...]) -> None:
        """Redraw only the blocks an edit changes."""
        self._picture.repaint(runs)
        self._show_picture()

    @property
    def _level_has_the_canvas(self) -> bool:
        """Whether the canvas is the level's to paint on.

        **The one place this is asked.** The world map and the Map16 sheet
        each take the canvas for the length of their mode, and a level
        redraw arriving meanwhile must defer rather than paint over them --
        :attr:`_level_stale` is the note it leaves, and
        :meth:`_give_the_canvas_back_to_the_level` reads it. Written as one
        predicate because it was four: three sites asked
        ``is EditorMode.WORLD`` and had never heard of the sheet, so a level
        reload under the Map16 mode -- which Project > Graphics Files and
        Project > Level Data both cause, being reachable from there --
        painted the level over it while every other piece of chrome still
        said Map16. A fifth environment is now one enum member rather than
        a hunt.
        """
        return self._mode is EditorMode.LEVEL

    def _show_picture(self) -> None:
        """Compose the level, its sprites and the player, and hand it over.

        A repaint rather than a re-render, and the whole reason
        :class:`~shiny_mushroom.ui.picture.Picture` keeps two buffers: what is
        painted *over* the level can move -- a dragged sprite, the spawn marker
        following R -- and starting from the clean copy is what
        stops the old pixels being left behind.

        The level's pixels and the sprites standing in them, because a sprite is
        part of the picture rather than a mark over it. What is *marked* over it
        is :meth:`_draw_marks`, and none of that reaches the buffer.

        **Nothing while another mode holds the canvas.** The level's picture
        would be painted over the map or the Map16 sheet, so the composition
        is deferred and :attr:`_level_stale` says so -- the way back out
        redraws from it.
        """
        if self._snapshot is None:
            return
        if not self._level_has_the_canvas:
            self._level_stale = True
            return
        image = self._picture.compose(
            self._picture_snapshot,
            self._sprites,
            show_sprites=self.options.sprites,
            player_art=self._player_art,
            marker=self._player_at(),
        )
        if image is not None:
            self.canvas.set_image(image)

    def _draw_marks(self) -> None:
        """Hand the canvas everything currently marked over the level.

        The whole set every time rather than a diff: it is a list of rectangles,
        the picture is untouched, and a repaint is all it costs - so the two
        view modes and the selection can each just say what they want and let
        this rebuild it.
        """
        objects = self._objects if self.options.objects else ()
        sprites = self._sprites if self.options.sprite_outlines else ()
        carrying = self._carried()
        # **Everything not in the hand is built once per gesture.** A drag
        # touches nothing in the document, so the outlines around the rest of the
        # level cannot change while it runs -- and rebuilding them is the
        # expensive part: each object is traced around the blocks it drew, and
        # the list is rebuilt whole even where `marks._traced` answers for
        # every footprint in it. Rebuilding it every time the pointer crosses a
        # block is work done per frame for a document that has not moved.
        # A placement counts, and it is the case that needs the cache most: the
        # pointer sweeps a whole level looking for where to drop something, with
        # nothing in the document changing between one block and the next.
        holding = (
            self._moving is not None
            or self._marquee is not None
            or self._area_box is not None
            or self._stretching is not None
            or self._placing is not None
            or self._bg_placing is not None
        )
        if not holding:
            self._resting = None
        if self._resting is None:
            resting = resting_marks(
                objects, sprites, self._sprite_art, self._drawn, carrying
            )
            if holding:
                self._resting = tuple(resting)
        else:
            resting = self._resting
        self.canvas.set_marks(
            [
                *resting,
                *self._bg_selection_marks(),
                *self._screen_marks(),
                *moving_marks(
                    objects,
                    sprites,
                    () if self._doc is None else self._doc.records(self._selection),
                    self._sprite_art,
                    self._drawn,
                    self._marquee_mark(),
                    carrying,
                    self._stretched(),
                    self._placed(),
                ),
            ]
        )

    def _carried(self) -> Floating | None:
        """What a drag is holding off the level, or None outside one.

        Asked of the document rather than of the selection, because they are not
        the same set: a screen exit has no position to change, so it stays put
        while the rest of what was caught with it moves.
        """
        if self._floating is None or self._doc is None:
            return None
        columns, rows = self._floating
        return Floating(self._doc.movable(self._selection), columns, rows)

    def _marquee_rect(self) -> QRect | None:
        """The selection box being dragged, as a rectangle, or None outside one.

        Normalised by :func:`~shiny_mushroom.ui.gestures.box_between` rather than
        as it is recorded, because a drag is naturally kept as the two corners it
        was made from and one drawn upwards and to the left has a negative width.
        """
        if self._marquee is None:
            return None
        return box_between(*self._marquee)

    def _marquee_mark(self) -> QRect | None:
        """The box a drag in flight should *draw*, which is not every drag.

        A marquee is worth drawing where the box and the selection are
        different things: it reaches across the picture and catches whichever
        records it touches, so it has to be visible while the ants are
        somewhere else. Boxing a **tilemap** is not that. Every block inside
        the box is caught, so the ants already outline the box itself, and a
        second rectangle in another colour is one statement drawn twice.
        """
        if self._bg_grab is not None:
            # The region a right drag is grabbing to stamp with: unlike the
            # painting marquee, no ants trace it, so the box is the feedback
            # -- drawn as whole blocks, which is what it grabs.
            return snapped_box(*self._bg_grab, BLOCK)
        if self._area_box is not None:
            # The area being swept for the Level Graphics dialog's tiles
            # page: the same rule, since what it picks is whole blocks.
            return snapped_box(*self._area_box, BLOCK)
        if self._painting:
            return None
        return self._marquee_rect()

    def _caught_by_marquee(self) -> frozenset[int]:
        """Every record the box currently covers.

        Sprites in pixels and objects in blocks, each measured the way it is
        already outlined and hit-tested, so what a box catches is what it looks
        like it caught. Sprites only while they are shown, for the same reason a
        click cannot reach a hidden one: what is in the picture is what can be
        picked out of it -- and only while the records mode is up, because a
        sprite belongs to it and not to Layer 2.
        """
        box = self._marquee_rect()
        if box is None or self._doc is None:
            return frozenset()
        left, top, right, bottom = box.left(), box.top(), box.right(), box.bottom()
        caught = {
            obj.uid
            for obj in objects_within(
                self._objects,
                left // BLOCK,
                top // BLOCK,
                right // BLOCK,
                bottom // BLOCK,
                drawn=self._drawn,
            )
        }
        if self.options.any_sprites and not self._on_layer2:
            caught |= {
                sprite.uid
                for sprite in sprites_within(
                    self._doc.sprites, left, top, right, bottom, self._sprite_art
                )
            }
        return frozenset(caught)

    @property
    def _sprite_art(self) -> Mapping[int, tuple[SpriteTile, ...]]:
        """What each sprite in the held level draws, and nothing when there is
        no level. It is what a sprite's outline and the hover readout measure
        their box from, so both go through here rather than reaching into a
        snapshot that may not be there."""
        return {} if self._snapshot is None else self._snapshot.sprite_art

    # -- the screen grid ----------------------------------------------------
    #
    # Two statements the canvas has to be told and cannot work out: how big a
    # screen is in this level, and which screens have an exit on them. Both
    # follow the *document* -- a header edit changes the first and any edit can
    # change the second -- so both are said from a level arriving and from an
    # edit settling, which is why neither is written out twice.

    def _show_screen_grid(self, shape: Geometry) -> None:
        """Divide the picture into ``shape``'s screens."""
        columns, rows = shape.screen
        self.canvas.set_screen_size(QSize(columns * BLOCK, rows * BLOCK))

    # -- the View menu's toggles --------------------------------------------
    #
    # What each one holds is :class:`~shiny_mushroom.ui.view_options.ViewOptions`
    # and is remembered by it; what is here is what each one *costs*. Three
    # answers, and the difference between them is where the toggle's effect
    # lives: in the picture, over it, or in the canvas's own drawing.
    #
    # **All of them are about the level's picture**, so while the world map
    # holds the canvas each records its answer and paints nothing: drawing here
    # would put the level's pixels or its outlines over the map without leaving
    # the mode. Leaving the mode redraws from the options as they then stand.
    # The two exceptions are screens and the grid, which are the canvas's own
    # drawing and mean something over either picture.

    def set_sprites(self, checked: bool) -> None:
        self.options.set("sprites", checked)
        if not self._level_has_the_canvas:
            # Sprites are composed in at :meth:`_show_picture`, which leaving
            # the mode runs anyway; the selection drop waits there too.
            return
        self._drop_a_hidden_sprite()
        # Unlike the other toggles this one is in the picture, so it costs a
        # re-render rather than a repaint - about 10 ms against the emulator's
        # 150, which is why the snapshot is held rather than reloaded.
        self._draw_level()

    def set_sprite_outlines(self, checked: bool) -> None:
        self.options.set("sprite_outlines", checked)
        # Which outlines are drawn at all has changed, and a gesture in progress
        # -- a placement, most plausibly, since the menu is reachable with one in
        # hand -- is holding a cached copy of the old answer.
        self._resting = None
        if not self._level_has_the_canvas:
            return
        self._drop_a_hidden_sprite()
        self._draw_marks()

    def _drop_a_hidden_sprite(self) -> None:
        """Clear the selection if it is a sprite that has just left the picture:
        the ants would be left around nothing, describing something no longer
        there. Both toggles have to be off for that - with either one on the
        sprite is still marked, and still the thing the panel is describing."""
        if self.options.any_sprites or self._doc is None:
            return
        self._select(
            {
                uid
                for uid in self._selection
                if not isinstance(self._doc.record(uid), Sprite)
            }
        )

    def set_objects(self, checked: bool) -> None:
        self.options.set("objects", checked)
        # See `set_sprite_outlines`: this changes what the cached resting
        # outlines would be, and a gesture may be holding the old ones.
        self._resting = None
        if not self._level_has_the_canvas:
            return
        self._draw_marks()

    def set_layer1(self, checked: bool) -> None:
        self.options.set("layer1", checked)
        self._redraw_layers()

    def set_layer2(self, checked: bool) -> None:
        self.options.set("layer2", checked)
        self._redraw_layers()

    def set_layer3(self, checked: bool) -> None:
        self.options.set("layer3", checked)
        self._redraw_layers()

    def _capture_changed(self, offers: bool = True) -> None:
        """Redraw everything the level's capture feeds, after it moved.

        **The canvas is not the only thing drawn from the capture.** The
        Layer 2 background library the create panel offers, the catalogue's
        object and sprite pictures, and the armed Layer 2 tile's
        follow-the-pointer ghost all come out of the same VRAM, CGRAM, Map16
        definitions and backdrop, so a colour edit, a graphics edit or a
        previewed header moves every one of them. The one door the three
        take, because each used to hand-list what to redraw and each listed
        a different subset: the canvas alone.

        `Map16Mode._capture_changed` and `OverworldMode._refresh_offers` are
        the same door for the other two modes, ``offers`` included: off holds
        the libraries back for a picker drag's frames, which cost more than
        the picture and which nobody is looking at mid-drag. They catch up on
        the finished pick.
        """
        self._redraw_layers()
        if not offers:
            return
        if not self._level_has_the_canvas:
            # **The picture is not the only half that waits.** The libraries
            # are the level's too -- 256 background thumbnails and the
            # catalogue's pictures -- and nobody is looking at them while the
            # map or the Map16 sheet holds the canvas, so a colour pick
            # finished under either of them notes them stale rather than
            # spending them. `_give_the_canvas_back_to_the_level` spends it.
            self._offers_stale = True
            return
        self._redraw_offers()

    def _redraw_offers(self) -> None:
        """Draw everything the level offers beside its canvas from the capture
        as it now stands -- :meth:`_capture_changed`'s other half, and what
        :attr:`_offers_stale` is owed."""
        # The library is redrawn, not replaced, so the hand survives it --
        # `set_tiles` drops one, which is right for another level's page and
        # wrong for the same page in new colours.
        held = self.level_tile_palette.held
        self._offer_background()
        if held is not None:
            self.level_tile_palette.hold(held)
        if self._bg_placing is not None:
            self._bg_tile_image = self._bg_ghost_for(self._bg_placing)
        # Cheap when nothing moved: `redraw` keys on what it drew from.
        self._catalog.redraw()

    def _redraw_layers(self) -> None:
        """Draw the level again with the layers as they now stand."""
        if not self._level_has_the_canvas:
            # The canvas is the map's or the Map16 sheet's, so the render
            # waits for the level's return. Unlike the compose-time toggles
            # this one has a buffer to invalidate: the pixels held are of the
            # layers as they were.
            self._level_stale = True
            return
        self._draw_level()

    def set_screens(self, checked: bool) -> None:
        self.options.set("screens", checked)
        self.canvas.set_screens(checked)

    # -- selection ----------------------------------------------------------

    def _select_at(self, pos: QPoint, modifiers: Qt.KeyboardModifier) -> None:
        """Select whatever covers the clicked pixel, or nothing.

        A plain click **replaces** the selection. Off it, it takes the
        **topmost** thing there, which is the one the user is looking at; on it,
        it steps to the next thing down that covers the clicked pixel, and round
        to the top again - so a shell inside a block, or the ground under a ledge
        under a pipe, is reached by clicking it a second time rather than by
        switching layers off to uncover it. The panel and the ants say which of
        them is in hand.

        A **shift** click adds the topmost thing there to the selection, or takes
        it out again if it is already in. It never cycles: shift is for
        assembling a group out of things you can see, and a modifier that
        sometimes reached past what was under the pointer would make that
        guesswork.

        What makes a plain click a repeat is the selection being under it, not
        the pixel being the one clicked last: a hand moves between two clicks,
        and a click anywhere else on the selected thing is still a click on it.
        So there is no cycle to hold on to - where a click lands is decided by
        where the selection is, and it stays right when the selection is changed
        by something other than a click.

        Clicking bare level clears the selection rather than keeping the last
        one: an outline that stays lit while the panel describes something the
        user is no longer pointing at is worse than an empty panel. Shift-
        clicking bare level keeps it, because the gesture says "as well as".

        **None of it applies while something is in hand.** The create panel has
        armed an entry, so a click on the picture is naming a place for it rather
        than picking something out of it -- see :meth:`_place_at`. And an
        **alt** click is the eyedropper, as it is over every tile layer: it
        arms the thing under the pointer rather than selecting it -- see
        :meth:`_pick_up_record`.
        """
        if self._doc is None:
            return
        if modifiers & Qt.KeyboardModifier.AltModifier:
            self._pick_up_record(pos)
            return
        if self._placing is not None:
            self._place_at(pos, modifiers)
            return
        # A click on the picture is about the picture, so a held screen goes
        # down whether or not the click found anything: `_select` only clears
        # it for a click that lands on a record, and clicking bare level while
        # a screen was held has to mean the same "nothing here" it always does.
        self._select_screen(None)
        stack = self._stack_at(pos)
        if modifiers & Qt.KeyboardModifier.ShiftModifier:
            if stack:
                self._select(self._selection ^ {stack[0].uid})
            return
        self._select(
            {next_in_stack(stack, self._selection).uid} if stack else frozenset()
        )

    def _clicked_away(self, modifiers: Qt.KeyboardModifier) -> None:
        """Drop the selection: the gray around the level was clicked.

        The surround is part of what the level is worked in rather than a margin
        beside it, and the one thing it can say is "nothing here" - which makes
        it the easy place to click to put a selection down, with no risk of
        picking something else up on the way. The same answer a click on bare
        level gives, reached without having to find a bare block.

        Held with shift it says nothing at all, exactly as a shift-click on bare
        level does: the gesture means "as well as", and there is nothing there to
        add.
        """
        if not modifiers & Qt.KeyboardModifier.ShiftModifier:
            self._select_screen(None)
            self._select(frozenset())

    # -- dragging -----------------------------------------------------------

    def _drag_begun(self, pos: QPoint, modifiers: Qt.KeyboardModifier) -> None:
        """A drag started at image pixel ``pos``.

        One gesture with four meanings, and which one it is is settled here so
        that nothing downstream has to ask again:

        - **shift** draws a selection box, and that has to be true even over an
          object, or a box could never be started from inside a crowded part of
          a level;
        - a drag begun on the **edge of the one object held**, where that edge
          is one the object's settings byte can move, resizes it -- see
          :meth:`_grip_at`. Ahead of the move, because an edge is the narrower
          claim: it is a few pixels of the object rather than all of it, and a
          gesture aimed at one is not a gesture aimed vaguely at the middle;
        - a drag begun **on something held** moves the whole selection, which is
          what makes a group assembled by shift-clicking draggable as one thing;
        - a drag begun on something *not* held selects it first and then moves
          it, so picking a thing up and moving it is one gesture rather than two.

        A drag begun on bare level is a selection box as well, without the
        modifier -- there is nothing there to move, and sweeping an empty area is
        the other thing that gesture obviously means.

        **With something in hand it is none of the four.** A placement is a click
        and the create panel's tool is not a select tool, so a press that
        travelled is answered as the placement it was meant to be, at the point
        it was aimed at -- see :attr:`_placed_by_drag` for why that is not left to
        the release.
        """
        if self._doc is None:
            return
        if self._placing is not None:
            self._place_at(pos, modifiers)
            self._placed_by_drag = True
            return
        if not modifiers & Qt.KeyboardModifier.ShiftModifier:
            grip = self._grip_at(pos)
            if grip is not None:
                self._grip = grip
                self._stretching = pos
                self._pulled = (0, 0)
                return
            stack = self._stack_at(pos)
            if stack:
                if not any(thing.uid in self._selection for thing in stack):
                    self._select({stack[0].uid})
                if self._doc.movable(self._selection):
                    self._moving = pos
                    self._floating = (0, 0)
                    return
        self._marquee = (pos, pos)
        # A bare marquee replaces the selection, exactly as a bare click
        # does; shift is what says "as well as", on box and click alike.
        self._marquee_from = (
            self._selection
            if modifiers & Qt.KeyboardModifier.ShiftModifier
            else frozenset()
        )
        self._draw_marks()

    def _drag_moved(self, pos: QPoint) -> None:
        """The drag reached ``pos``: grow the box, or carry what is held.

        A move is measured from where the drag **began** against the level as it
        was then, not from the last frame against the level as it is now:
        applying a delta per frame accumulates the trimming at an edge, so a
        selection pushed into a wall and back out again would come back somewhere
        other than where it started.

        **Nothing is edited here.** The step is asked for and drawn -- the
        outlines float a step away over a picture that has not moved -- and the
        level it names is not built until the button comes up. Building it every
        frame is a rewrite of both streams to draw a rectangle somewhere else,
        and the rewritten stream's offsets are not the ones the picture's
        footprints are keyed by, so the outlines it produced were the plain
        record boxes rather than the traced shapes they had a moment earlier.

        Repainted only when the step lands on a different block, which is what
        makes the gesture cost nothing between them: a level is worked at four
        or five device pixels to the image pixel, so most of the movements in a
        drag are inside the block it is already showing.
        """
        if self._stretching is not None:
            self._pull_to(pos)
            return
        if self._moving is not None:
            if self._doc is None:
                return
            step = self._doc.step(
                self._selection,
                pos.x() // BLOCK - self._moving.x() // BLOCK,
                pos.y() // BLOCK - self._moving.y() // BLOCK,
            )
            if step == self._floating:
                return
            self._floating = step
            self._draw_marks()
            return
        if self._marquee is None:
            return
        self._marquee = (self._marquee[0], pos)
        self._select(self._marquee_from | self._caught_by_marquee(), redraw=False)
        self._draw_marks()

    def _drag_ended(self, pos: QPoint) -> None:
        """The drag finished. Commit a move or a resize, or put the box away."""
        # A drag that was a placement has already done its work, at the press
        # rather than here. Nothing else in this method has any state to find,
        # so the flag is what stops the release being read as a second gesture.
        if self._placed_by_drag:
            self._placed_by_drag = False
            return
        if self._stretching is not None:
            self._drag_moved(pos)
            pulled = self._pulled or (0, 0)
            found = self._sizable()
            self._stretching = None
            self._grip = None
            self._pulled = None
            # The one place a pulled edge becomes an edit, so the whole gesture
            # is one undo step -- and an edge let go where it was picked up is
            # not an edit at all, because the fields hand back the record they
            # were given and `replaced` then hands back the level.
            if found is not None and self._doc is not None:
                record, _, sizes = found
                edited, _ = pulled_to(record, sizes, *pulled)
                if self._commit(
                    self._doc.replaced(record.uid, edited),
                    label=f"Resize {self._held_noun([record])}",
                ):
                    return
            # Nothing was committed, so nothing has redrawn: the reach has to be
            # taken off the picture by hand.
            self._draw_marks()
            return
        if self._moving is not None:
            self._drag_moved(pos)
            columns, rows = self._floating or (0, 0)
            self._moving = None
            self._floating = None
            # The one place a carried step becomes an edit, so the whole gesture
            # is one undo step rather than one per frame of it -- and a drag that
            # ended where it began is not an edit at all, because `moved` hands
            # back the level it was given and `_commit` does not commit it.
            if self._doc is not None:
                self._commit(
                    self._doc.moved(self._selection, columns, rows),
                    label=f"Move {self._held_noun()}",
                )
            return
        if self._marquee is None:
            return
        self._drag_moved(pos)
        self._marquee = None
        self._draw_marks()

    # -- resizing by an edge ------------------------------------------------
    #
    # The mouse half of what Shift and an arrow already do, and it drives the
    # same field descriptors -- see `resize_selection`. What is added here is
    # only the geometry: which edge of the outline the pointer is on, and how
    # far it has been pulled.

    def _sizable(self) -> tuple[LevelObject, QRect, dict[str, Field]] | None:
        """The held object, the box it is outlined by, and the extents its
        settings byte offers -- or ``None`` when there is nothing an edge could
        drag.

        Three things have to be true, and each of them is a reason rather than a
        precaution:

        - **exactly one record is held**, because an edge belongs to a
          particular object's footprint, exactly as :meth:`resize_selection`
          says of the keys;
        - it is an **object**. A sprite's box is its artwork's, which is a fact
          about what the game draws rather than a field anything can write;
        - it offers a **width or a height**. A ``length`` deliberately does not
          count: an edge drag says "put this edge here", and a length cannot
          keep that promise -- it steps in the object's own units, growing the
          footprint by one, two or four columns depending on which variant is
          drawn, so the edge would land somewhere other than where it was
          dropped. Shift and an arrow still step it, because a step promises
          nothing about distance.

        The box is the one the object is *outlined* by, around the blocks it
        drew -- not its record's rectangle, which for most objects is one block
        whatever they put on screen. A grip has to be on the line the eye can
        see.
        """
        found = self._selected_fields()
        if found is None:
            return None
        record, fields = found
        if not isinstance(record, LevelObject):
            return None
        sizes = {
            field.key: field
            for field in fields
            if field.key in ("width", "height") and field.editable
        }
        if not sizes:
            return None
        return record, outlined(record, self._drawn), sizes

    def _grip_at(self, pos: QPoint) -> Grip | None:
        """Which of the held object's edges image pixel ``pos`` is on, if any.

        Which object that is and which of its edges can move at all is
        :meth:`_sizable`; where the edges *are* and how near counts as on one is
        :func:`~shiny_mushroom.ui.gestures.grip_within`, which needs the zoom
        because the reach is a distance on the screen rather than in the picture.
        """
        found = self._sizable()
        if found is None:
            return None
        _, box, sizes = found
        return grip_within(pos, box, sizes, self.canvas.logical_zoom)

    def _pull_to(self, pos: QPoint) -> None:
        """The resize drag reached ``pos``: work out how far the edge has come.

        Measured from where the press was and in whole blocks, exactly as a move
        is, and against the object the drag began on -- nothing has been
        committed, so it is still the object it was.

        **Trimmed to what the field can say.** A drag past the largest size the
        nibble holds shows the size that would be got rather than the one being
        reached for, so the picture never promises an edit the byte cannot make.
        Repainted only when that trimmed step changes, which is what keeps a
        drag that is already at the limit free.
        """
        found = self._sizable()
        if found is None or self._stretching is None or self._grip is None:
            return
        record, _, sizes = found
        columns = rows = 0
        if Grip.RIGHT in self._grip:
            columns = pos.x() // BLOCK - self._stretching.x() // BLOCK
        if Grip.BOTTOM in self._grip:
            rows = pos.y() // BLOCK - self._stretching.y() // BLOCK
        _, pulled = pulled_to(record, sizes, columns, rows)
        if pulled == self._pulled:
            return
        self._pulled = pulled
        self._draw_marks()

    def _stretched(self) -> Stretching | None:
        """What a resize drag is reaching for, or ``None`` outside one."""
        if self._pulled is None or self._doc is None:
            return None
        records = self._doc.records(self._selection)
        if len(records) != 1:
            return None
        return Stretching(records[0].uid, *self._pulled)

    def _show_grip(self, pos: QPoint) -> None:
        """Say on the pointer whether the picture is offering an edge here.

        The whole of what makes the gesture findable: an object's edge looks no
        different from its middle, so the cursor is where the editor says which
        of the two the pointer is on.

        A drag in progress keeps the cursor it started with, whatever the
        pointer has since travelled over -- it is still holding that edge, and a
        cursor that changed under a held button would be describing a gesture
        nobody is making.

        A placement in hand keeps its crosshair for a stronger reason: there is
        no edge to take hold of while the pointer is naming a place, and a resize
        cursor over the picture would be offering a gesture the next click is not
        going to make.
        """
        if self._stretching is None and self._placing is None:
            self.view.set_hover_cursor(GRIP_CURSORS.get(self._grip_at(pos)))

    def _drop_grip(self) -> None:
        """The pointer left the picture; there is no edge under it out there."""
        if self._stretching is None and self._placing is None:
            self.view.set_hover_cursor(None)

    def _apply_editing_chrome(self) -> None:
        """Turn the offer dock to the page the current environment places
        from: the level's catalogue, the map's tile palette, the sheet's
        VRAM chars. Also what :meth:`_restore_geometry` asserts over a
        remembered arrangement, which says where the dock is and not what it
        shows.

        The two non-level environments bring the dock to the front on the
        way in: what they place from is behind the properties panel on a
        first run, and a page nobody can see is no offer.
        """
        if self._mode is EditorMode.WORLD:
            self.offers.turn_to(self.tile_palette)
            self.offers.raise_()
        elif self._mode is EditorMode.MAP16:
            self.offers.turn_to(self.map16_panel)
            self.offers.raise_()
        else:
            self.offers.turn_to(self.create)
        # The reveal cap floats over the canvas the three of them share, so
        # the environment coming to the front is what says whether it is
        # there at all.
        self._sync_reveal_filter()

    # -- what the create panel is offering ----------------------------------
    #
    # All of it is :class:`~shiny_mushroom.ui.previews.Previews`, which owns the
    # pictures, the "have we asked" bookkeeping and the two round trips that
    # fill them in. What stays here is the two things it cannot work out for
    # itself: the level it is describing, and when a probe is worth starting.

    def _held(self) -> Held | None:
        """The level on the canvas, as the catalogue needs to see it.

        ``None`` whenever there is no level -- a byte map, an empty window, a
        cartridge between loads -- which is every case in which a question about
        what can be placed has no answer.

        The ROM goes in only when it is one the base's offsets mean anything in,
        because the only thing the catalogue does with it is build patches: a
        probe against a short file would read off the end of it. See
        :attr:`_addressable`.
        """
        if self._doc is None or self._snapshot is None or self._level is None:
            return None
        return Held(
            level=self._level,
            doc=self._doc,
            snapshot=self._snapshot,
            index=self._index,
            drawn=self._drawn,
            rom=self._rom if self._addressable else None,
            addresses=self._addresses,
            assets=self._saved_assets_patch,
        )

    def _probe_catalog(self) -> None:
        """Ask what every object in this tileset draws, once the level is up.

        **After the level is on screen, never before it.** Nobody is waiting on
        a thumbnail, and the loader answers in order -- so a probe asked for
        first would put its ~200 ms in front of the picture somebody is actually
        waiting for. That ordering is the window's to keep, which is why this
        one line stays here rather than moving with the rest.
        """
        self._catalog.probe()

    # -- editing ------------------------------------------------------------
    #
    # Every gesture that changes the level lands here, and every one of them
    # goes the same way: ask the document for the level it would become, commit
    # that, and let the commit decide what has to be redrawn.
    #
    # **The picture is the expensive half, and it is not this window's to draw.**
    # A level is drawn by running the cartridge's own loader, so the only way to
    # see an edited one is to hand the loader the edited bytes and ask again --
    # a round trip of ~60 ms, measured on level $105: ~55 in the worker
    # including IPC, and ~4 here for the picture that comes back, which is a
    # repaint of the blocks the edit moved. Opening a level rather than refreshing
    # one is ~185. The outlines are ~2 ms, being geometry over a
    # picture that is already there. So the two are deliberately split: a gesture
    # moves the outlines at once and asks for the picture after, and a drag does
    # not ask at all until it is let go -- see `_drag_moved`, where the step is
    # drawn rather than applied.

    def _commit(
        self, level: Level | None, mark: SelectionMark | None = None, *, label: str
    ) -> bool:
        """Make ``level`` the document, with an undo step called ``label``, and
        redraw.

        Reports whether anything actually changed. A level that is the one
        already held -- which is what every operation returns when it had
        nothing to do, a drag against the edge or a resize of something with no
        size -- is not committed and costs nothing.

        ``mark`` is what an undo of this step puts the painting mode's
        selection back to -- see
        :meth:`~shiny_mushroom.tile_clipboard.FloatController.mark`. The record
        edits spell none: their selection is uids, which an undo carries home
        with the records themselves.

        **Nothing commits while a level is being opened.** Disabling the view is
        what stops a gesture from starting, and this is what makes it a property
        of the editor rather than of one widget: an edit that arrived anyway --
        a menu action, a shortcut, a test -- would be applied to the outgoing
        level and thrown away with it a moment later.

        That covers the wait for the player's artwork too. There the document is
        already the arriving level's, so the edit would not be lost -- but the
        level is still opening, the marker that says where it starts is not on
        it, and an editor that took an edit in one half of a load and refused it
        in the other would be answering the same gesture two ways.

        **And it says so.** No gesture should reach here at all -- the modal over
        the load takes the keyboard for the whole of it -- but a refusal is only
        the last line if it is also an audible one. An edit turned away without a
        word is an edit the person made, watched do nothing, and has no reason to
        make again, and that is not a state to leave reachable by a path nobody
        has thought of yet.

        **``None`` is the operation's own refusal**, and it gets the same
        treatment for the same reason. It is not a level that changed nothing:
        the edit was one the streams cannot hold -- see
        :meth:`~shiny_mushroom.edit.Level._rebuild` -- and it is the one
        outcome a caller could not otherwise tell from a drag against the edge.
        Every operation reaches this through a call site that already hands its
        result straight here, so the answer is given in one place rather than
        at each gesture. It is said *after* the load's own refusal, which is
        the more useful of the two whenever both are true: an edit made
        against an outgoing level was never going to land whatever its rows
        would have encoded to.
        """
        if self._replacing or self._awaiting_player_art:
            self.statusBar().showMessage(EDIT_REFUSED, EDIT_REFUSED_MS)
            return False
        if level is None:
            self.statusBar().showMessage(EDIT_UNWRITABLE, EDIT_REFUSED_MS)
            return False
        before = self._doc
        if self._history is None or not self._history.commit(level, mark, label=label):
            return False
        self._settle(level)
        # A background-only edit needs no reload: the background is drawn by
        # this editor from the document's own bytes -- `_settle` has already
        # repainted the picture -- and the records the game would redraw have
        # not moved. The emulator's copy catches up through `test_patches`
        # whenever something next asks for it.
        if not self._records_moved(before, level):
            return True
        self._refresh_picture()
        return True

    def _settle(self, level: Level) -> None:
        """Hold ``level`` and put everything that reads it back in step.

        **The observed footprints come along.** They are what the loader saw
        each object draw, and the loader does not run again until the picture is
        redrawn ~60 ms later -- so between the edit and the picture
        they are the only thing the outlines have to go on. Left alone, they
        would describe where each object *was*: the ants would snap back to the
        position a drag started from and then jump forward again when the
        picture landed, which is the one moment the user is looking straight at
        them. :func:`~shiny_mushroom.objects.carried_footprints` moves them with
        the records instead.

        **The shape comes along too**, for the one edit that can change it: a
        header. The picture is a round trip behind, exactly as it is for a move
        -- but the grid, the screen numbers and the position readout are
        geometry over it and are free, so they follow at once rather than
        waiting.
        """
        if self._doc is not None:
            # Both object streams, because a Layer 2 record's outline has to
            # follow its drag the same way Layer 1's does -- and the uids are
            # one pool, so the two calls build up one map.
            self._drawn = carried_footprints(
                self._drawn, self._doc.objects, level.objects
            ) | carried_footprints(
                self._drawn, self._doc.layer2_objects, level.layer2_objects
            )
        moved_animation = self._doc is None or self._doc.animation != level.animation
        self._doc = level
        # The level's own animations play from the document, so an edit and
        # its undo reach the canvas at once.
        if moved_animation:
            self._animation_tables_moved()
        if self._shape != level.shape:
            self._shape = level.shape
            self._show_screen_grid(level.shape)
        # The background is this editor's to paint -- see `_sync_background`.
        # Here, so a commit and an undo repaint it through the one path.
        self._sync_background()
        # And the level's own graphics, for the same reason and by the same
        # rule: the tiles are drawn out of the capture's VRAM, so a row that
        # moved is written into it rather than waited for -- see
        # `_sync_graphics`.
        self._sync_graphics()
        # A record the edit removed cannot stay selected, and the panel has to
        # stop describing it.
        self._select(self._selection)
        # Refreshed rather than rebuilt: an edit made *in* the panel would
        # otherwise destroy the widget it came from, taking the keyboard out of
        # the box the user is still working in. This falls back to a rebuild
        # whenever the rows are no longer the ones on show.
        self._refresh_properties()
        self._show_screen_exits()
        # What the level holds is what the "in this level" filter answers with.
        self._catalog.offer()
        # The outlines of everything a gesture is not holding are cached for the
        # length of that gesture, and this is a gesture that commits while it is
        # still running -- shift-clicking a row of blocks into place. The
        # document has moved, so the cache has to go with it.
        self._resting = None
        self._draw_marks()
        self._update_title()
        # The window is a view of the document too -- the entrance rows
        # and the heading follow every commit and undo.
        self._refresh_load_path()
        # There is something to undo now, or there is not any more, and Ctrl+Z
        # is only a live key while the action behind it is enabled.
        self.sync_edit_actions()

    def _records_moved(self, before: Level | None, after: Level) -> bool:
        """Whether ``after`` differs from ``before`` in anything the *game*
        draws -- everything but the background, which is this editor's own
        rendering and needs no reload to show."""
        return (
            before is None
            or after.objects != before.objects
            or after.sprites != before.sprites
            or after.layer2_objects != before.layer2_objects
            or after.header != before.header
            or after.sprite_header != before.sprite_header
            # The secondary header is read by the game's own load -- the
            # entrance, the camera, the Layer 3 background -- so a change to
            # it is a change to the picture.
            or after.secondary != before.secondary
            # ...as is a change to the Lunar Magic bytes, which the same load
            # reads for Layer 2's scroll, and to the dimensions byte, which
            # it reads for the level's height.
            or after.lunar_magic != before.lunar_magic
            or after.arrivals != before.arrivals
            or after.dimensions != before.dimensions
        )

    def undo(self) -> None:
        """Take back the last edit, in whichever document is on the canvas."""
        self._edit_surface().walk(back=True)

    def redo(self) -> None:
        """Put back the edit that was taken back."""
        self._edit_surface().walk(back=False)

    def _walk_world(self, back: bool) -> None:
        """One step along the world map's stack, said out loud --
        :meth:`_walk_history`'s twin for the map, which keeps its own."""
        history = self._world.history
        if history is None or not (history.can_undo if back else history.can_redo):
            return
        label = history.undo_label if back else history.redo_label
        if back:
            self._world.undo()
        else:
            self._world.redo()
        self.statusBar().showMessage(walked(back, label), 2000)

    def _walk_history(self, back: bool) -> None:
        """Move one step along the undo stack and show where that landed.

        The two directions are the same operation and are written once: ask the
        history to move, and if it did, settle the level it now holds and ask
        for a picture of it. They are **not** :meth:`_commit` -- there is no new
        step to push, and the level being settled is one the stack already
        holds.

        **The selection walks with the document.** What is held now is handed
        to the stack for the step being left -- so coming back finds it as it
        was -- and whatever the step being restored held comes back with it.
        """
        if self._history is None:
            return
        # A step wearing a repoint's mark edits the project's pointer table as
        # well as the document, so it is recognised before the stack moves.
        ahead = self._history.ahead(back)
        if isinstance(ahead, RepointMark):
            self._walk_repoint(back, ahead)
            return
        # A floating paste lands before the walk: it is the top of the stack,
        # so the undo that follows takes the whole paste back in one press.
        # What it was is read off first: a paste in hand is part of the state
        # a step back here should find again.
        mark = self._bg_hand.mark()
        self._bg_hand.land()
        # Read after the landing, which may have rewritten the paste's step,
        # and before the walk, which moves the step to the other stack.
        label = self._history.undo_label if back else self._history.redo_label
        if not (self._history.undo(mark) if back else self._history.redo(mark)):
            return
        before = self._doc
        self._settle(self._history.level)
        self._bg_hand.restore(self._history.mark)
        # The same economy `_commit` keeps: a step that only moved the
        # background was painted by `_settle`, and the game has nothing to
        # redraw.
        if self._records_moved(before, self._history.level):
            self._refresh_picture()
        said = walked(back, label)
        if self._bg_hand.held is not None:
            said += " -- the paste is back in hand; drag to place it"
        self.statusBar().showMessage(said, 2000)

    def _note_pointer(self, pos: QPoint) -> None:
        """Remember which block the pointer is over, for a paste to land on."""
        self._pointing_at = (pos.x() // BLOCK, pos.y() // BLOCK)

    def _forget_pointer(self) -> None:
        """The pointer left the picture: a paste has no block to aim at.

        Cleared rather than left at the last block it was over, which would have
        a paste from the menu bar land wherever the mouse crossed the canvas on
        its way up there.
        """
        self._pointing_at = None

    # -- moving and resizing what is held ------------------------------------
    #
    # The keyboard's half of the two drag gestures above, plus the one edit that
    # has no drag at all. Each is the same shape: ask the document for the level
    # it would become, and commit it.

    def nudge_selection(self, columns: int, rows: int) -> None:
        """Move everything held by whole blocks."""
        if self._doc is not None and self._selection:
            self._commit(
                self._doc.moved(self._selection, columns, rows),
                label=f"Move {self._held_noun()}",
            )

    def resize_selection(self, columns: int, rows: int) -> None:
        """Step the held record's size fields by ``(columns, rows)``.

        One record, because a resize is about a particular object's footprint
        and there is no useful meaning for "resize these six by one" when they
        are different shapes.

        **It drives the same field descriptors the properties panel renders**,
        which is what lets it reach every object the loader was measured sizing
        rather than only the fourteen the format promises. Which nibble of the
        settings byte is a width is a property of the object *and its tileset*,
        measured rather than assumed, and this is a place that has the tileset
        -- a record on its own does not, which is why the decision cannot sit in
        :mod:`shiny_mushroom.edit`.

        A **length** is not an axis. It is one extent in the object's own steps
        -- a slope grows along both axes at once, by an amount that depends on
        which slope -- so all four arrows drive it, forward on right and down.
        Guessing an axis for it would make one pair of arrows silently do
        nothing.

        **An object measured as two lengths gets one arrow pair each**, which is
        the one place a length is given an axis. Neither of them is one -- the
        diagonal ledge's two extents both grow it down and across -- but sharing
        a pair between them would step both at once and leave neither reachable
        on its own, and that is the worse of the two answers.
        """
        found = self._selected_fields()
        if self._doc is None or found is None:
            return
        record, fields = found
        edited = self._resized(record, fields, columns, rows)
        if edited is not record:
            self._commit(
                self._doc.replaced(record.uid, edited),
                label=f"Resize {self._held_noun([record])}",
            )

    @staticmethod
    def _resized(
        record: Record, fields: list[Field], columns: int, rows: int
    ) -> Record:
        """``record`` with its size fields stepped by ``(columns, rows)`` --
        the arithmetic :meth:`resize_selection` explains, over any record
        and its descriptors."""
        by_key = {field.key: field for field in fields}
        if "width" in by_key or "height" in by_key:
            steps = [("width", columns), ("height", rows)]
        elif "length" in by_key:
            steps = [("length", columns + rows)]
        else:
            steps = [("low-length", columns), ("high-length", rows)]
        edited = record
        for key, delta in steps:
            field = by_key.get(key)
            if field is not None and delta:
                edited = field.applied(edited, field.value(edited) + delta)
        return edited

    def reorder_selection(self, delta: int) -> None:
        """Bring everything held one step forward, or send it one step back.

        Order is depth: the loader writes objects in stream order and each
        overwrites what the last one put there, and the sprite list is drawn the
        same way.
        """
        if self._doc is not None and self._selection:
            self._commit(
                self._doc.reordered(self._selection, delta),
                label="Bring Forward" if delta > 0 else "Send Back",
            )

    # -- the world map mode ---------------------------------------------------
    #
    # The canvas is shared between the two documents, so every mode-sensitive
    # gesture arrives at one of these dispatchers and is forwarded whole: to
    # the level handlers exactly as before, or to `self._world`, which owns
    # everything the world map is. The mode question lives here and in the
    # few window services below that answer differently per mode -- undo,
    # save, the title -- and nowhere else.

    def _canvas_clicked(self, pos: QPoint, modifiers: Qt.KeyboardModifier) -> None:
        if self._area_pick is not None and self._mode is EditorMode.LEVEL:
            # A click picks the one block under it.
            self._area_pick_ended(pos, pos)
        elif self._mode is EditorMode.WORLD:
            self._world.clicked(pos, modifiers)
        elif self._mode is EditorMode.MAP16:
            self._map16.clicked(pos, modifiers)
        elif self._painting:
            self._bg_clicked(pos, modifiers)
        else:
            self._select_at(pos, modifiers)

    def _canvas_clicked_away(self, modifiers: Qt.KeyboardModifier) -> None:
        if self._mode is EditorMode.WORLD:
            self._world.clicked_away(modifiers)
        elif self._mode is EditorMode.MAP16:
            self._map16.clicked_away(modifiers)
        elif self._painting:
            # The surround means the same thing to both editing modes:
            # "nothing here", unless shift says "as well as". Putting the
            # selection down is also what sets a floating paste.
            if not modifiers & Qt.KeyboardModifier.ShiftModifier:
                self._bg_hand.land()
                self._bg_select(frozenset())
        else:
            self._clicked_away(modifiers)

    def _start_key(self, event: QKeyEvent, *, elsewhere: bool = False) -> bool:
        """R: set up a test run at the pointer, reporting whether the key
        was taken.

        The level takes R; the map takes R and Shift+R. Ctrl+R is Test
        Level, so it is never taken here. An auto-repeat is taken and does
        nothing, since it would undo the press. With the pointer off the
        picture there is no place to put anything: the key does nothing, and
        is left to its widget when it was aimed ``elsewhere`` than the view
        -- see :meth:`PanningArea.set_pointer_keys`.
        """
        if event.key() != Qt.Key.Key_R:
            return False
        modifiers = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
        plain, shift = Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ShiftModifier
        taken = {EditorMode.LEVEL: (plain,), EditorMode.WORLD: (plain, shift)}
        if modifiers not in taken.get(self._mode, ()):
            return False
        pos = self.view.pointer_pixel()
        if pos is None:
            return not elsewhere
        if not event.isAutoRepeat():
            self._test_setup_at(pos, modifiers)
        return True

    def _test_setup_at(
        self,
        pos: QPoint,
        modifiers: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier,
    ) -> None:
        """What R means at image pixel ``pos``: the level's test start moves
        there, the map's spawn moves there, and with Shift the map's level
        tile there cycles its completion."""
        if self._mode is EditorMode.WORLD:
            self._world.test_setup_at(
                pos, cycle=bool(modifiers & Qt.KeyboardModifier.ShiftModifier)
            )
        elif self._mode is EditorMode.LEVEL:
            self._set_test_start(pos)

    def _canvas_double_clicked(
        self, pos: QPoint, modifiers: Qt.KeyboardModifier
    ) -> None:
        """A plain double click opens the level the clicked thing names.

        The first click of the pair has already selected it -- a screen exit
        record, a level tile on the map -- so this only follows where the
        selection leads, through the same gates the properties panel's Open
        Level button goes through. With a tool in hand, or over anything
        that names no level, the pair stays two ordinary clicks.
        """
        del pos
        if modifiers != Qt.KeyboardModifier.NoModifier:
            return
        if self._mode is EditorMode.WORLD:
            self._load_path_level_edit(OPEN_LEVEL, 1)
        elif (
            self._mode is EditorMode.LEVEL
            and not self._painting
            and self._placing is None
        ):
            self._open_selected_destination()

    def _open_selected_destination(self) -> None:
        """Open the level the held screen exit leads to, if that is what is
        held -- the Open Level button's work, shared with the double click."""
        if self._doc is None:
            return
        held = self._doc.records(self._selection)
        if len(held) != 1 or not isinstance(held[0], LevelObject):
            return
        fields = held[0].fields(self._doc.fg_bg_tileset, self._doc.shape)
        destination = next(
            (found for found in fields if found.key == "destination"), None
        )
        if destination is not None:
            self._level_file_followed(destination.value(held[0]))

    def _canvas_right_clicked(
        self, image: QPoint | None, modifiers: Qt.KeyboardModifier
    ) -> None:
        """The right button is the eyedropper: pick up the thing under the
        pointer, and put the tool down where there is nothing to pick.

        One rule everywhere: a pick that fills the hand replaces whatever
        was in it, and a press that finds nothing -- the surround, bare
        level with no record under it -- is picking up nothing, which is how
        a tool goes down without finding a piece of level to do it over.
        """
        if self._mode is EditorMode.WORLD:
            self._world.right_clicked(image)
        elif self._mode is EditorMode.MAP16:
            self._map16.right_clicked(image)
        elif self._painting:
            self._bg_right_clicked(image)
        else:
            self._record_right_clicked(image)

    # -- the canvas's gestures, forwarded by mode -----------------------------
    #
    # Where the dispatchers above resume, after the menu the right button
    # opens. Same rule: the mode question is asked once, here, and each
    # gesture goes whole to the level's handler or to `self._world`.

    def _canvas_drag_begun(self, pos: QPoint, modifiers: Qt.KeyboardModifier) -> None:
        if self._area_pick is not None and self._mode is EditorMode.LEVEL:
            self._area_box = (pos, pos)
            self._draw_marks()
        elif self._mode is EditorMode.WORLD:
            self._world.drag_begun(pos, modifiers)
        elif self._mode is EditorMode.MAP16:
            self._map16.drag_begun(pos, modifiers)
        elif self._painting:
            self._bg_drag_begun(pos, modifiers)
        else:
            self._drag_begun(pos, modifiers)

    def _canvas_drag_moved(self, pos: QPoint) -> None:
        if self._area_pick is not None and self._mode is EditorMode.LEVEL:
            if self._area_box is not None:
                self._area_box = (self._area_box[0], pos)
                self._draw_marks()
        elif self._mode is EditorMode.WORLD:
            self._world.drag_moved(pos)
        elif self._mode is EditorMode.MAP16:
            self._map16.drag_moved(pos)
        elif self._painting:
            self._bg_drag_moved(pos)
        else:
            self._drag_moved(pos)

    def _canvas_drag_ended(self, pos: QPoint) -> None:
        if self._area_pick is not None and self._mode is EditorMode.LEVEL:
            if self._area_box is not None:
                self._area_pick_ended(self._area_box[0], pos)
        elif self._mode is EditorMode.WORLD:
            self._world.drag_ended(pos)
        elif self._mode is EditorMode.MAP16:
            self._map16.drag_ended(pos)
        elif self._painting:
            self._bg_drag_ended(pos)
        else:
            self._drag_ended(pos)

    # A right drag grabs a region to stamp with, on the tile grids: the
    # world map's cells, tiles and sheets, and the level's Layer 2 pattern.
    # The records mode keeps no grid of values, so it ignores the gesture.

    def _canvas_right_drag_begun(
        self, pos: QPoint, modifiers: Qt.KeyboardModifier
    ) -> None:
        del modifiers
        if self._mode is EditorMode.WORLD:
            self._world.right_drag_begun(pos)
        elif self._mode is EditorMode.MAP16:
            self._map16.right_drag_begun(pos)
        elif self._painting:
            self._bg_right_drag_begun(pos)

    def _canvas_right_drag_moved(self, pos: QPoint) -> None:
        if self._mode is EditorMode.WORLD:
            self._world.right_drag_moved(pos)
        elif self._mode is EditorMode.MAP16:
            self._map16.right_drag_moved(pos)
        elif self._painting:
            self._bg_right_drag_moved(pos)

    def _canvas_right_drag_ended(self, pos: QPoint) -> None:
        if self._mode is EditorMode.WORLD:
            self._world.right_drag_ended(pos)
        elif self._mode is EditorMode.MAP16:
            self._map16.right_drag_ended(pos)
        elif self._painting:
            self._bg_right_drag_ended(pos)

    def _canvas_cursor_moved(self, pos: QPoint) -> None:
        if self._mode is EditorMode.WORLD:
            self._world.cursor_moved(pos)
            return
        if self._mode is EditorMode.MAP16:
            self._map16.cursor_moved(pos)
            return
        self._show_position(pos)
        if self._painting:
            self._bg_track(pos)
            # A paste lands where the pointer is in this mode too.
            self._note_pointer(pos)
            return
        self._show_grip(pos)
        self._track_placement(pos)
        # Where a paste would land. Followed continuously rather than asked
        # for when Ctrl+V arrives, because by then the answer is a question
        # for the canvas about a cursor that may not be over it.
        self._note_pointer(pos)

    def _canvas_cursor_left(self) -> None:
        if self._mode is EditorMode.WORLD:
            self._world.cursor_left()
            return
        if self._mode is EditorMode.MAP16:
            self._map16.cursor_left()
            return
        self._clear_position()
        self._drop_grip()
        self._drop_placement()
        self._forget_pointer()

    def _position_label_text(self, text: str) -> None:
        """The world map mode's status readout, as the callable it was handed."""
        self._position_label.setText(text)

    def _status_message(self, text: str, msecs: int = 0) -> None:
        """The status bar, as the callable a collaborator was handed."""
        self.statusBar().showMessage(text, msecs)

    def _world_layer_changed(self, tab: object) -> None:
        """The palette switched tabs -- by click, eyedropper, the bar or a
        digit: keep the bar's box and the Editing rows saying the same thing.

        The rows are checked rather than triggered, so mirroring the tab does
        not ask for it back.
        """
        assert isinstance(tab, PaletteTab)
        self.world_bar.set_layer(tab)
        # And the reveal cap over the picture, which is the Events row's own
        # chrome: the tab is what puts it up and takes it away.
        self._sync_reveal_filter()
        row = edit_row_of(tab)
        for editing in self.menu_actions.world_editing.actions():
            editing.setChecked(editing.data() == row)

    # -- the three environments, as one ring --------------------------------

    def toggle_level(self, _checked: bool = False) -> None:
        """The Go menu's Level row, or the mode bar's button: come back to
        the level from whichever environment has the canvas. Unchecking it
        means nothing -- the level is left by entering somewhere else -- so
        the row is put back either way."""
        self.enter_mode(EditorMode.LEVEL)

    def enter_mode(self, mode: EditorMode) -> None:
        """Put ``mode``'s picture on the canvas, from wherever the canvas is.

        The one door the mode bar and Ctrl+Tab go through. Each entry
        routes through the level itself when it has to, and each may refuse
        -- a load in flight, unsaved work kept -- so the rows are re-read
        from the mode afterwards rather than trusted.
        """
        if mode is EditorMode.WORLD:
            self._enter_world()
        elif mode is EditorMode.MAP16:
            self._enter_map16()
        elif self._mode is EditorMode.WORLD:
            self._leave_world()
        elif self._mode is EditorMode.MAP16:
            self._leave_map16()
        self.sync_mode_rows()

    def cycle_mode(self, step: int) -> None:
        """Ctrl+Tab and Ctrl+Shift+Tab: the next or previous environment
        that can be entered, round the ring Level, World Map, Map16."""
        rows = self.menu_actions
        ring = (
            (EditorMode.LEVEL, rows.level_mode),
            (EditorMode.WORLD, rows.world_map),
            (EditorMode.MAP16, rows.map16_mode),
        )
        here = next(at for at, (mode, _row) in enumerate(ring) if mode is self._mode)
        for offset in range(1, len(ring)):
            mode, row = ring[(here + step * offset) % len(ring)]
            # The level is always there to come back to, whatever its row
            # -- which is armed only while there is somewhere else -- says.
            if mode is EditorMode.LEVEL or row.isEnabled():
                self.enter_mode(mode)
                return

    def sync_mode_rows(self) -> None:
        """Keep the three environment rows -- and the mode bar's buttons,
        which are the same actions -- saying which picture holds the canvas,
        and arm the level's row and the cycling pair only while there is
        somewhere else to go.

        Called on the way in and out of each environment and after every
        toggle, refused or not: a row the menu or the bar checked ahead of
        an entry that was then refused would otherwise stay checked over the
        wrong picture.
        """
        rows = self.menu_actions
        for row, mode in (
            (rows.level_mode, EditorMode.LEVEL),
            (rows.world_map, EditorMode.WORLD),
            (rows.map16_mode, EditorMode.MAP16),
        ):
            row.setChecked(self._mode is mode)
        elsewhere = rows.world_map.isEnabled() or rows.map16_mode.isEnabled()
        rows.level_mode.setEnabled(elsewhere)
        rows.next_mode.setEnabled(elsewhere)
        rows.previous_mode.setEnabled(elsewhere)

    def _leaving_the_level(self) -> None:
        """What every mode that takes the canvas from the level does first.

        A gesture cannot cross the mode boundary: what is armed belongs to
        the level, and the marquee's arithmetic to its picture. Where the
        view was looking is noted on the way out, so Alt+Left and the way
        back return to it rather than to the level's opening position.

        Called while the mode is still the level's, since that is whose
        state is being put down.
        """
        self._stop_all_placing()
        self._drop_grip()
        if self._snapshot is not None:
            self._note_where_we_are_looking()
        self._level_look = self.view.looking_at

    def _give_the_canvas_back_to_the_level(self) -> None:
        """What every mode that had the canvas does on the way out.

        **The one place the level's chrome comes back**, so a mode cannot
        put back six of the seven things it moved -- which is how the Map16
        environment came to leave the Palette panel saying the level's
        colours were shared when they were its own. Called with the mode
        already flipped back and the leaving mode's own chrome already down.
        """
        if self._offers_stale:
            # A colour or graphics edit landed while the other mode had the
            # canvas, so the libraries beside it are drawn from a capture that
            # has moved -- see `_capture_changed`.
            self._redraw_offers()
        if self._snapshot is not None and self._shape is not None:
            if self._level_stale:
                # A layer toggle moved while the other mode held the canvas,
                # so the buffered pixels are of layers no longer asked for.
                self._draw_level()
            else:
                self._show_picture()
            self._show_screen_grid(self._shape)
            self._show_screen_exits()
            self._draw_marks()
            # The panel was the other mode's, and the held set never moved
            # while it was up -- so it is re-described rather than
            # re-selected: `_select` repaints only on a change, and a stale
            # panel over the level routes its edits through the level's
            # record machinery.
            self._describe_selection()
            # Both sprite toggles may have gone off meanwhile, leaving a
            # selected sprite that is no longer in the picture.
            self._drop_a_hidden_sprite()
            if self._level_look is not None:
                # The level's own zoom first: the other mode zooms the same
                # canvas, and centring after it holds the middle.
                self._restore_level_zoom()
                self.view.center_on(self._level_look)
        else:
            # No level left to give it back to: no picture, rather than the
            # other mode's under a mode flag that says level.
            self.canvas.set_image(bytes_to_image(b""))
            self.canvas.set_marks(())
            self.canvas.set_screen_size(QSize())
            self.canvas.set_screen_notes({})
            self.properties.show_nothing(NO_LEVEL)
        # The panel was the other mode's, colours and name both; the canvas
        # is the level's again, so it is too.
        self._show_palette()
        self._refresh_load_path()
        self.sync_edit_actions()
        self.sync_go_menu()
        self._update_title()
        # A level that arrived while the other mode held the canvas was
        # built and not shown (:meth:`_show_level`), and its catalogue was
        # not probed either: the probe is owed the same way the picture is.
        # Once per tileset, so a level already asked about costs nothing.
        if self._snapshot is not None:
            self._probe_catalog()

    def _chrome_of(self, mode: EditorMode) -> _ModeChrome:
        """What ``mode`` -- one of the two non-level environments -- puts up
        in place of the level's chrome."""
        rows = self.menu_actions
        if mode is EditorMode.WORLD:
            return _ModeChrome(
                rows.world_rows,
                self.world_bar,
                self._world.ready,
                rows.world_editing,
                rows.world_flips,
            )
        assert mode is EditorMode.MAP16
        return _ModeChrome(
            rows.map16_rows,
            self.map16_bar,
            self._map16.ready,
            rows.map16_editing,
            rows.map16_flips,
        )

    def _show_mode_chrome(self, mode: EditorMode, on: bool) -> None:
        """Swap the level-only chrome for ``mode``'s, or back.

        Entered only from level chrome and left only to it: the two non-level
        environments never swap directly (:meth:`enter_mode`). The toolbars
        swap as one registry -- each is declared level-owned, world-owned or
        shared where it is built, and :attr:`toolbars` puts up the mode's set.
        The offer dock's page is :meth:`_apply_editing_chrome`'s: each mode is
        one of the three editing environments, and places from the page that
        is its own. What the two modes share is here once; what the world map
        alone has -- its view toggles, its table editors, the test rows' names
        -- is the one block asked of the mode.
        """
        chrome = self._chrome_of(mode)
        rows = self.menu_actions
        # Each environment's menu rows go with it, rather than sitting in the
        # menus greyed: see :attr:`menus.Actions.world_rows`, which is where
        # the sets are gathered. The arming below is the other question --
        # whether what is here can be acted on -- and the two do not fight:
        # Qt holds a hidden row disabled whatever its enabled state says, and
        # hands that state back when the row returns.
        for row in chrome.rows:
            row.setVisible(on)
        for row in rows.level_rows:
            row.setVisible(not on)
        self.toolbars.enter(mode if on else EditorMode.LEVEL)
        # What the mode puts up may still have nothing to offer: the level
        # bar needs a cart to ask, and the world bar a captured map --
        # entering ahead of the capture leaves it dead until
        # `_show_overworld` fills it.
        chrome.bar.setEnabled(on and chrome.ready)
        self._apply_editing_chrome()
        self.sync_mode_rows()
        # The editing rows carry the bare digits, so they are armed only where
        # a digit can mean a layer: over the level those keys belong to the
        # level's own rows, which `_sync_level_editing_offer` puts down here.
        # Entering the map mirrors the palette's tab, which survives a trip
        # out of the mode along with everything else it holds.
        chrome.editing.setEnabled(on)
        # And the flip rows, H and V over the mode's tiles: armed only while
        # the mode is what the letters can mean.
        for row in chrome.flips:
            row.setEnabled(on)
        # The level's view toggles go dead with the level. For the map there
        # is a second reason: the two sets carry the same Shift+digits, so
        # exactly one of them may be armed -- see :attr:`menus.Actions
        # .world_views`, which is where the two sets are named.
        for row in rows.level_views:
            row.setEnabled(not on)
        if mode is EditorMode.WORLD:
            # The events view means nothing off the world map.
            # :meth:`_leave_world` already unchecked the action while the
            # mode could still act on it; this uncheck is the backstop for
            # any other path into level chrome.
            if not on:
                rows.world_events.setChecked(False)
            # The map's own toggles go dead with it, but stay checked as they
            # are: layer visibility survives a trip out of the mode, and the
            # mode's picture holds the same answer.
            for row in rows.world_views:
                row.setEnabled(on)
            # Not the screen grid: it is one action in both rows -- the page
            # grid is the world map's screens -- so it stays armed in both,
            # and only its key moves. Each row's Shift+digits count from 1
            # with no gaps (see :func:`menus.build`), and the grid is last in
            # both rows: the level's seventh toggle, the map's sixth.
            rows.screens.setShortcut(QKeySequence("Shift+6" if on else "Shift+7"))
            if on:
                self._world_layer_changed(self.tile_palette.tab)
            # The table editors edit the world document, so they arm with the
            # mode and go down with it -- a modeless dialog left open over the
            # level would commit into a picture the canvas is not showing.
            for row in rows.world_dialogs:
                row.setEnabled(on)
            if not on:
                self.world_tables.close()
            # Test follows the mode the way Save does: same action, same
            # shortcut, testing whatever is being edited -- see
            # :meth:`test_level`. And the external run with it, which warps
            # to whichever document is being edited wherever the emulator is
            # Mesen -- see :meth:`test_level_external`.
            rows.test.setText("&Test World Map" if on else "&Test Level")
            rows.test_external.setText(
                "Test World Map &Externally" if on else "Test Level &Externally"
            )
        self._sync_level_editing_offer()
        # The header dialog acts on the *level*, and a header edit ends in a
        # refresh that would repaint the canvas with the level's picture -- so
        # its key goes dead here and comes back exactly as level-armed as it
        # was. Test stays armed: the play window is its own surface, and
        # either kind of run works over the map.
        self.sync_level_rows()
        # A screen of the *level*: over the map the same boxes number the two
        # picture pages, which nothing here has anything to say about.
        self._sync_screen_selecting()
        # Save and Revert answer per mode -- both their labels and whether
        # they can be reached at all. See :meth:`sync_save_rows`.
        self.sync_save_rows()

    # -- keeping the work ----------------------------------------------------

    def use_project(self, project: Project | None, build: bool = True) -> bool:
        """Open ``project``, or close whichever one is open.

        **Opening one means opening its cartridge.** A project is not a folder
        that happens to be selected -- it *is* a ROM, assembled from the
        disassembly, the extracted assets and its own overlay. So this builds it
        if anything has moved since last time and hands the result to
        :meth:`load_file`, which is the same door a cart opened by hand comes
        through.

        Reports whether that worked. A build that fails leaves the project
        selected and nothing loaded, which is a state the caller has to be able
        to see rather than one to paper over -- and *nothing* loaded: a
        cartridge still open from the project being left is torn down rather
        than kept under a project it is not the build of, where every read
        through the project's tree would be of another cartridge's bytes.
        Every caller has already asked about the unsaved work on it.

        **A project whose release has not been extracted asks for that
        cartridge first**, and is not opened if the answer is no. Its build
        reads its target's graphics set, so without one it would fail half a
        minute in with asar naming a file it could not find -- a puzzle, where
        the missing step is a known thing the person can go and get. A project
        made here cannot be in that state, but one copied from another machine
        can, and so can any project once the assets folder has been emptied.

        ``build`` is for a caller that has already built -- there is exactly one,
        the setup -- so the work is not done twice.
        """
        if project is not None and not assets_ready(project.target_id):
            if self.choose_cartridge(wanted=project.target_id) is None:
                return False
        # The viewer reads the outgoing project's tree, so it goes first --
        # whether this is a close or a switch, its rows are about to be wrong.
        self._close_level_data()
        self._close_graphics_files()
        self._close_strings()
        self._forget_map16()
        self._close_secondary_entrances()
        self._close_memory_map()
        self._close_audio()
        self._project = project
        # Nothing is known about the incoming cartridge until its build has run.
        self._build_current = False
        # And nothing is known about what the incoming project has saved: that
        # reading is remembered until the project is written to, so what was
        # read of the last one -- or of this one, before somebody edited its
        # tree in another program -- is dropped here.
        cart_patches.forget_saved()
        # The colours are the project's, and there is one document for all of
        # them: opening a project is where it is read and its undo stack begins.
        self._read_palette()
        # The arrival tables are the project's too, and a screen exit's
        # destination picker names their rows.
        self._read_entrances()
        # The picker names its rows after containers, and which container a
        # level resolves to is the project's tree and release to say.
        self._name_levels()
        # Remembered so a later session offers it first, which is nearly always
        # the answer. Per person rather than per cartridge: it is where their
        # work is, not a property of the file they opened.
        #
        # Only ever *set*, never cleared: what it holds is the last project
        # worked in, and closing one does not change which that was.
        if project is not None:
            save_str_setting(PROJECT_KEY, project.name)
        self._update_title()
        # Rebuild carries a shortcut, so its answer has to follow the project
        # rather than wait for the menu it lives in to be opened.
        self.sync_project_menu()
        if project is None:
            self._built_source_stamps = {}
            self._source_stamps = {}
            self._build_current = False
            return True
        built = self._run_build(project, loading=True) if build else None
        if built is not None:
            project = self._project
        if build and built is None:
            self._build_current = False
            # The outgoing project's cartridge, if one is open: a rebuild of
            # this same project that failed leaves its last build up, which
            # is still this project's.
            if self._path is not None and not _same_file(self._path, rom_path(project)):
                self._drop_file()
            return False
        # After the build, so what the cartridge was assembled from is the
        # baseline an external edit is noticed against -- and the build put
        # every one of them in, so the reading clears with it.
        self._source_stamps = source_files.stamps(project)
        self._built_source_stamps = dict(self._source_stamps)
        self._note_skipped(SOURCE_FILES, [])
        self._note_skipped(CARRIED_FILES, [])
        # The build carries what no patch could, so those readings clear too.
        self._note_skipped(BUILD_ONLY, [])
        # Whether that cartridge is the one the next build would make: the
        # merge it costs is a moment against the build that just ran, and it
        # is the one reading Rebuild's row is armed on. Asked before the
        # cartridge opens, because the search index's first look at the
        # project depends on it: a current build holds every level the
        # project has saved, so none is read from its files.
        current = not needs_build(project)
        self._opening_built = current
        try:
            self.load_file(rom_path(project))
        finally:
            self._opening_built = False
        self._build_current = current
        self._built_stamp = project_stamp(project)
        # And the other half of what the build read. A build that ran cleared
        # this too; one that was skipped, refused or failed is exactly when
        # the symbol file on disk describes a tree that has moved on. After
        # the load, whose own readout would otherwise land on top of this
        # one's.
        self._check_disassembly()
        self._sync_rebuild_action()
        if getattr(built, "rebuilt", False):
            self._say_patch_conflicts(project)
        self._say_build_problems(getattr(built, "problems", ()))
        return True

    def _run_build(self, project: Project, loading: bool = False) -> object | None:
        """Build ``project`` in the build dialog, and hold the project the
        build handed back -- the one door every build the window makes goes
        through. :func:`~shiny_mushroom.build.build` grows the cartridge to
        what the growable banks need (the level streams' banks grow with
        every level saved past the level bank), and :class:`Project` is
        frozen, so the grown one replaces the window's here, said in the
        status bar. ``None`` where the build failed; the dialog has said
        why.

        A build that ran says which patches it found writing the same bytes;
        ``loading`` is a caller about to open the cartridge, whose own
        readout would land on top, and which says it after the load."""
        built = BuildDialog.run(project, self)
        grown = getattr(built, "project", None)
        if grown is not None and grown.rom_size_id != project.rom_size_id:
            self.statusBar().showMessage(
                f"The cartridge is now {grown.rom_size.label}, to hold what "
                f"the project reserves",
                8000,
            )
        if grown is not None and self._project is project:
            self._adopt_project(grown)
            self._update_title()
        if getattr(built, "rebuilt", False) and not loading:
            self._say_patch_conflicts(grown or project)
        return built

    def _say_patch_conflicts(self, project: Project) -> None:
        """Say, once per build, that two enabled patches wrote the same bytes
        (:mod:`shiny_mushroom.patch_conflicts`): the first and the count, and
        where the rest are listed."""
        report = patch_conflicts.last_build(project)
        if report is None or not report.current or not report.conflicts:
            return
        names = {patch.id: patch.name for patch in patches.user_patches(project)}
        first = report.conflicts[0]
        more = (
            f" (and {len(report.conflicts) - 1} more)"
            if len(report.conflicts) > 1
            else ""
        )
        self.statusBar().showMessage(
            f"Built, but patches {' and '.join(names[i] for i in first.patches)} "
            f"write the same bytes at {first.place}{more}. Project > Patches "
            f"marks them.",
            20000,
        )

    def _say_build_problems(self, problems: Sequence[str]) -> None:
        """Say what the build assembled that the cartridge will not do as
        written -- a level graphics slot naming a file the project has not
        got, or one the slot cannot take, which loads as the tileset's
        (:attr:`shiny_mushroom.build.Build.problems`). The status line names
        the first and the count; the log has every one."""
        if not problems:
            return
        for problem in problems:
            _log.warning("build: %s", problem)
        more = f" (and {len(problems) - 1} more)" if len(problems) > 1 else ""
        self.statusBar().showMessage(
            f"Built, but {problems[0]}{more}. Source Files lists them; Project "
            f"> Import from ROM brings a hack's files in.",
            20000,
        )

    # -- what is held ---------------------------------------------------------
    #
    # The selection is ids rather than records -- every edit rewrites both
    # streams, so the objects are replaced wholesale and only an id survives it.
    # What follows turns a pixel into ids and changes which ids are held; what
    # they name is put in front of the properties panel by
    # :mod:`shiny_mushroom.ui.window.properties`.

    def _stack_at(self, pos: QPoint) -> list[LevelObject | Sprite]:
        """Everything the clicked pixel covers, topmost first.

        Sprites first, and only while they are shown - as artwork or as a box,
        either being enough. A sprite stands *in front of* the level, so the
        first click on one is a click on the sprite and not on the ledge behind
        it; the ledge is the next step of the cycle. Switching the layer off
        still takes the sprites out of reach entirely: what is in the picture is
        what can be picked out of it, and an outline with the artwork hidden is
        still something in the picture to click.
        """
        # In pixels for the sprites, because their boxes are their artwork's; in
        # blocks for the objects, because the tilemap is. Each is asked in its
        # own units.
        # And not while Layer 2's records are what a gesture works: a sprite
        # belongs to the other editing mode -- the Editing box says so in as
        # many words -- so it is drawn there and not picked out of the picture.
        sprites = (
            sprite_stack_at(self._sprites, pos.x(), pos.y(), self._sprite_art)
            if self.options.any_sprites and not self._on_layer2
            else []
        )
        # A click lands on any tile the object drew, not just the one its record
        # names -- keyed by uid, the same map `_draw_marks` outlines from, so
        # what a click reaches is what the eye sees. An object the trace said
        # nothing about is absent from it and falls back to its record's own
        # rectangle rather than becoming unclickable.
        objects = object_stack_at(
            self._objects, pos.x() // BLOCK, pos.y() // BLOCK, drawn=self._drawn
        )
        return [*sprites, *objects]

    def _select(self, selection: Collection[int], redraw: bool = True) -> None:
        """Make ``selection`` what is held: the panel, the outlines, the readout.

        Repaints only when the selection actually changed - a second click on the
        same object should cost nothing, and the panel should not flicker through
        its own contents. ``redraw`` is what a marquee turns off: it re-selects
        on every frame of the drag and repaints once itself, and doing it twice
        per frame is visible at a quarter zoom over a whole level.

        Records that are no longer in the level drop out rather than lingering,
        which is what makes this safe to call after an undo: the ids that survive
        are the ones the level still has.
        """
        held = frozenset(selection)
        if self._doc is not None:
            held = frozenset(uid for uid in held if self._doc.record(uid) is not None)
        if held:
            # A record and a screen are not both held: the panel describes one
            # thing, and the ants mark what it describes. Cleared here rather
            # than at each call site so that anything that selects a record --
            # a click, a marquee, a search result, a paste -- takes the screen
            # down by doing so.
            self._drop_screen()
        if held == self._selection:
            return
        self._selection = held
        self._describe_selection()
        # Delete and the two reorder rows act on what is held, and Delete is a
        # key as well as a menu row -- so this is where it is armed and
        # disarmed.
        self.sync_edit_actions()
        if redraw:
            self._draw_marks()

    # -- shutting the machinery down -------------------------------------------
    #
    # The emulator loader, and the unwind for a load that never arrived. It
    # owns a thread and a child process, so it is put away deliberately rather
    # than left to Qt's teardown -- as is the test window, in
    # :mod:`shiny_mushroom.ui.window.testing`.

    def _cartridge_broke(self, reports: list) -> None:
        """Put a ``BRK`` the emulator ran into in front of somebody.

        The rendering half of the exception handler: a custom sprite whose code
        raises one draws nothing, and without this the level simply comes back
        with a sprite missing -- which is the same picture as a sprite the
        editor cannot draw for any other reason and says none of what the
        cartridge was trying to say.

        **One window per exception, not per render.** The canvas re-renders on
        every edit, so a sprite that BRKs would raise the same exception every
        few seconds; a report already shown for an address is put on the status
        line instead until the cartridge is rebuilt, which is the only thing
        that can change the answer.
        """
        fresh = [
            report
            for report in reports
            if (report.address, report.signature) not in self._brks_shown
        ]
        if not fresh:
            if reports:
                self._status_message(
                    f"BRK {hexnum(reports[0].signature)} again at "
                    f"{hexnum(reports[0].address, 6)}"
                )
            return
        for report in fresh:
            self._brks_shown.add((report.address, report.signature))
        show_brk(self, self._named_brk(fresh[0]), others=len(fresh) - 1)

    def _named_brk(self, report):
        """``report`` with the label its address is inside, where the project's
        build has one to give.

        The one thing the editor knows that the worker cannot: the symbol file
        is the project's own record of where this build put every routine, and
        an address inside a hack's own code is a name to somebody who has the
        source open.
        """
        symbols = self._build_symbols()
        if symbols is None:
            return report
        found = None
        for symbol in symbols.by_addr:
            if symbol.addr > report.address:
                break
            found = symbol
        if found is None or report.address - found.addr > BRK_LABEL_REACH:
            return report
        return report.named(found.name, report.address - found.addr)

    def _start_loader(self) -> None:
        """Boot the emulator for the open cartridge and wire it to the window.

        Building the loader *is* the boot: the worker starts and runs the cart
        to the title screen. Every signal is connected here, in both
        directions, and :meth:`_release_loader` is the same list backwards --
        the two are kept side by side so neither can gain a connection the
        other does not know about.
        """
        assert self._path is not None
        self._loader = LevelLoader(
            self._path,
            self._base_id,
            self._target_id,
            self._role_addresses,
            self._features,
            role_counts=self._role_counts,
        )
        self._loader.loaded.connect(self._show_level)
        self._loader.player_art_ready.connect(self._hold_player_art)
        self._loader.failed.connect(self._level_failed)
        self._loader.broke.connect(self._cartridge_broke)
        self._loader.overworld_loaded.connect(self._show_overworld)
        self.level_requested.connect(self._loader.load)
        self.player_art_requested.connect(self._loader.player_art)
        self.overworld_requested.connect(self._loader.load_overworld)
        # The catalogue talks to the same loader on its own two signals --
        # wired here rather than by it, because the loader does not exist
        # until a cartridge does and this is where it is built.
        self._loader.catalog_probed.connect(self._catalog.probed)
        self._loader.sprite_art_ready.connect(self._catalog.sprite_art)
        self._catalog.catalog_requested.connect(self._loader.probe_catalog)
        self._catalog.sprite_art_requested.connect(self._loader.probe_sprite_art)

    def _release_loader(self) -> None:
        """Shut the emulator down and forget it. Safe with none running.

        **Both directions, every signal.** A request already sent has a reply
        queued for this thread, and a queued reply is delivered whatever the
        loader is doing by then -- so a reply left connected across a close or
        an open lands a document the window has no cartridge for, or shows the
        outgoing cart's level as the incoming one's.
        """
        if self._loader is None:
            return
        loader, self._loader = self._loader, None
        self.level_requested.disconnect(loader.load)
        self.player_art_requested.disconnect(loader.player_art)
        self.overworld_requested.disconnect(loader.load_overworld)
        loader.loaded.disconnect(self._show_level)
        loader.player_art_ready.disconnect(self._hold_player_art)
        loader.failed.disconnect(self._level_failed)
        loader.broke.disconnect(self._cartridge_broke)
        loader.overworld_loaded.disconnect(self._show_overworld)
        self._catalog.catalog_requested.disconnect(loader.probe_catalog)
        self._catalog.sprite_art_requested.disconnect(loader.probe_sprite_art)
        loader.catalog_probed.disconnect(self._catalog.probed)
        loader.sprite_art_ready.disconnect(self._catalog.sprite_art)
        loader.shutdown()
        loader.deleteLater()

    # -- view ---------------------------------------------------------------

    def zoom_reset(self) -> None:
        self.view.set_zoom(RESET_ZOOM)

    def set_grid(self, mode: GridMode) -> None:
        self.canvas.set_grid(mode)
        save_enum_setting(menus.GRID_KEY, mode)

    def set_theme(self, theme: Theme) -> None:
        apply_theme(theme)
        save_enum_setting(THEME_KEY, theme)

    # -- readouts -----------------------------------------------------------

    def _update_title(self) -> None:
        """The window's title: what is open, in what, and whether it is saved.

        The dot for unsaved work is the platform-neutral spelling of the same
        thing every editor says with a dot or an asterisk. It is only ever shown
        when there is a project, because without one there is nowhere for
        anything to be unsaved *to*.
        """
        if self._path is None:
            self.setWindowTitle(APP_NAME)
            return
        if self._mode is EditorMode.WORLD:
            what = "World Map - "
        elif self._mode is EditorMode.MAP16:
            what = "Tilemap - "
        else:
            what = f"{hexnum(self._level, 3)} - " if self._level is not None else ""
        project = f"{self._project.name} - " if self._project is not None else ""
        if self._project is not None and self._project.build_needed:
            project = f"{self._project.name} [build needed] - "
        mark = "* " if self.unsaved else ""
        self.setWindowTitle(f"{mark}{what}{project}{self._path.name} - {APP_NAME}")
        # A save is what most often changes the title, and a save is what most
        # often makes a build worth offering.
        self._sync_rebuild_action()

    def _show_position(self, pos: QPoint) -> None:
        # Blocks and hex, not pixels and decimal, because that is the form
        # every other reading of the level is in: an object record names a
        # block, a screen exit is indexed by screen, and both are written the
        # way the ROM writes them. A pixel coordinate would have to be divided
        # and converted before it could be compared with anything.
        column, row = pos.x() // BLOCK, pos.y() // BLOCK
        text = f"{hexnum(column)}, {hexnum(row)}"
        # A byte map has no screens in it, so there is no screen to name.
        if self._shape is not None:
            text += f"    screen {hexnum(self._shape.screen_of(column, row))}"
        self._position_label.setText(text)
        # Identify whatever is under the cursor even with the markers hidden:
        # the sprite is still there, and hiding the outline is about seeing the
        # tiles, not about pretending the level is empty. In pixels, not blocks,
        # so what answers is whatever the cursor is actually over - the same box
        # that is outlined.
        sprite = at(self._sprites, pos.x(), pos.y(), self._sprite_art)
        self._sprite_label.setText(sprite.describe() if sprite else "")

    def _clear_position(self) -> None:
        self._position_label.clear()
        self._sprite_label.clear()

    def _show_zoom(self, zoom: float) -> None:
        """Put the zoom in effect on the toolbar's box, and remember it.

        Driven by the canvas's signal rather than by the places a zoom is asked
        for, which is what makes this the one funnel: a zoom can arrive from the
        toolbar, the menu, Ctrl and the wheel, or a level load, and only the
        canvas sees all four. The toolbar's spin is therefore told rather than
        asked.

        Remembered per person, not per file, as the zoom the canvas starts at
        next launch. A level does not read it: each opens at its own
        remembered view, or framed whole (:mod:`shiny_mushroom.ui.window.views`).
        """
        self.zoom_bar.set_zoom(zoom)
        save_int_setting(ZOOM_KEY, as_percent(zoom))

    def show_shortcuts(self) -> None:
        """Help > Shortcuts: every key this window answers to, on one page.

        The guide is built from the menu bar as it stands when it is asked for,
        so it is read rather than remembered -- see
        :mod:`shiny_mushroom.ui.help_dialogs`.
        """
        ShortcutGuide(shortcut_sections(self), self).exec()

    def show_about(self) -> None:
        AboutDialog(self).exec()

    def _alert(self, message: str, *, title: str = APP_NAME, detail: str = "") -> None:
        """The window's one modal failure surface (see the module docstring)."""
        warn(self, message, title=title, detail=detail)

    # -- session ------------------------------------------------------------

    def _restore_geometry(self) -> None:
        """Put the window back where it was, or size it for the default view.

        The fallback is derived rather than picked: a full byte-map row at the
        canvas's default zoom, plus room for the chrome, so a first launch opens
        showing a whole row instead of a horizontal scrollbar.
        """
        # Where the docks and the toolbar sit is stored separately from the
        # window's own frame, and is restored whether or not the frame was:
        # a first run on a new screen still gets the panel arrangement back.
        stored = load_bytes_setting(STATE_KEY)
        if stored is not None:
            self.restoreState(stored)
        # A remembered arrangement can resurrect another mode's toolbars, and
        # says nothing about which page the offer dock shows: both follow the
        # *mode*, not the last session's layout.
        self._apply_editing_chrome()
        self.toolbars.reassert()
        self.toolbars.order(self)
        stored = load_bytes_setting(GEOMETRY_KEY)
        if stored is None or not self.restoreGeometry(stored):
            self.resize(DEFAULT_WIDTH * DEFAULT_ZOOM + 80, 800)
        self._hold_floating_panels()

    def _hold_floating_panels(self) -> None:
        """Keep panels left undocked off screen until the window itself is up.

        A dock or toolbar left floating is a window in its own right, so Qt puts
        it on screen the moment the arrangement is restored -- which is here, in
        the constructor, before :meth:`require_setup` has asked anything. That
        would show a stray panel beside the project chooser, which is meant to
        be the only thing on screen while a project is being chosen.
        :meth:`showEvent` puts them back, at the geometry they were restored to.
        """
        if self.isVisible():
            return
        panels = (*self.findChildren(QDockWidget), *self.findChildren(QToolBar))
        # `isHidden` rather than `isVisible`: what is being held back is the
        # panel's own answer to whether it should be up, and that is what
        # `showEvent` has to hand back.
        self._held_panels = [
            panel for panel in panels if panel.isFloating() and not panel.isHidden()
        ]
        for panel in self._held_panels:
            panel.hide()

    def showEvent(self, event) -> None:  # noqa: N802, ANN001 - Qt override
        super().showEvent(event)
        for panel in self._held_panels:
            panel.show()
        self._held_panels = []

    def changeEvent(self, event) -> None:  # noqa: N802, ANN001 - Qt override
        super().changeEvent(event)
        # Coming back from the editor the file was handed to is exactly when a
        # hand edit has just happened, and is the one moment worth asking at.
        if event.type() == QEvent.Type.ActivationChange and self.isActiveWindow():
            self._check_source_files()

    def closeEvent(self, event) -> None:  # noqa: N802, ANN001 - Qt override
        # Asked before anything is torn down, so cancelling leaves a window that
        # is still working rather than one whose emulator has already gone.
        if not self._may_discard():
            event.ignore()
            return
        # Asked and answered: a floating palette panel torn down with the
        # window must not ask its own question on the way out.
        self.palette_dock.set_close_guard(None)
        self._remember_view()
        save_bytes_setting(GEOMETRY_KEY, self.saveGeometry())
        save_bytes_setting(STATE_KEY, self.saveState())
        # Before the window goes, not after: each of these owns a thread and a
        # child process, and none is reachable once this object is gone.
        self._close_play()
        self._close_audition()
        self._release_loader()
        super().closeEvent(event)
