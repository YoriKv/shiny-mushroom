"""The level graphics editor: a modal over the level's own graphics row.

Which file each of the sixteen slots loads -- the Layer 1 and 2 tiles, the
sprite tiles, the animated tiles and Layer 3's tiles and tilemap, grouped
under those headings and named in the model's words
(:data:`~shiny_mushroom.level_graphics.SLOT_GROUPS`) -- over what the level
header's two tilesets would load (:mod:`shiny_mushroom.level_graphics`). Modal for
the header dialog's reason -- a small, self-contained set of decisions about
the level as a whole, with nothing on the canvas to point at while making
them -- and a dialog of its own rather than a page of that one because the
two answer different questions: the header is five bytes of the game's own
level record, and this is eight bytes the cartridge only has room for under
a feature the project has to carry.

The row goes into the document, so an accept is one undo step and the same
save, and Cancel leaves the level exactly as it was. Each slot's first entry
is **the file the level's tileset loads there now**, read off the cartridge
for the header the document holds -- so a slot left on it is a slot that
follows the header, and changing the header in the other dialog changes what
this one shows next time it is opened.

Offered only with a project: the row is saved into the level's own container
and reaches the cartridge through a feature of the project's, which the
accept offers when the row first names a file.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from shiny_mushroom.graphics import CGRAM_ROWS, row_name
from shiny_mushroom.header import field_value
from shiny_mushroom.hexnum import hexnum
from shiny_mushroom.level_graphics import (
    ADDED_FILE,
    ANIMATED_FILES,
    ANIMATED_TILES,
    BACKGROUND_FILES,
    CATALOGUE_OF_SLOT,
    EDITED_SLOTS,
    INHERIT_ROW,
    LAYER3_FILES,
    LAYER_ROW,
    SLOT_FILES,
    SLOT_GROUPS,
    SPRITE_ROW,
    TILEMAP_COVERS,
    TILEMAP_FILES,
    animated_file,
    compact_files,
    file_of,
    is_compact,
    is_inherit,
    other_vram,
    slot_file,
    slot_label,
    slot_sheets,
    slot_title,
    takes_a_row,
    tilemap_sizes_for,
    tilemap_word_for,
    vram_bands,
    with_files,
)
from shiny_mushroom.level_tiles import Area, surface_of_file, tiles_of_file
from shiny_mushroom.pixel_edit import Surface
from shiny_mushroom.ui.dialogs import ChoiceBox, WheelNeedsFocus, ok_cancel, warn
from shiny_mushroom.ui.level_tiles_pane import (
    LevelTilesPane,
    TilesHost,
    colour_editable_under,
    colour_edits,
    colour_offsets_of,
)
from shiny_mushroom.ui.pixel_editor import PixelEditor
from shiny_mushroom.ui.render import raster_to_image
from shiny_mushroom.ui.searchable_combo import SearchableComboBox
from shiny_mushroom.ui.tables import style_note
from shiny_mushroom.ui.tips import wrap_tip
from shiny_mushroom.ui.vram_slots import ROW_GAP, Slot, VramRun, VramSlots
from shiny_mushroom.ui.zooming import ZoomedArea, ZoomPicker
from smw_tools.graphics import FILE_NUMBERS, GraphicsError, fits_a_slot, name_for
from smw_tools.graphics_memory import FORMAT_4BPP
from smw_tools.level_graphics import (
    COMPACT_MODES,
    COMPACT_SLOTS,
    LAYER_SLOTS,
    TILEMAP_SIZES,
    UPLOAD_SLOTS,
    tilemap_layout,
    tilemap_word,
)

#: The slots the dialog edits, in its order: the eight VRAM slots, the
#: animated tiles, then BG2, BG3, the four Layer 3 graphics slots and the
#: Layer 3 tilemap -- all sixteen of the row.
SLOTS = EDITED_SLOTS

#: The slot the picture behind the dialog cannot follow as it is picked:
#: the animated tiles, which reach VRAM out of a WRAM buffer no capture
#: holds. The eight upload slots, BG2 and BG3 and the five Layer 3 slots are
#: written into the capture (:func:`shiny_mushroom.cart_image.
#: vram_with_graphics`, :func:`~shiny_mushroom.cart_image.vram_with_compact`,
#: :func:`~shiny_mushroom.cart_image.vram_with_layer3`).
UNPREVIEWED = ("AN2",)

TITLE = "Level Graphics"

#: The two pages, where the dialog has a level to show tiles of.
SLOTS_TAB = "Slots"
TILES_TAB = "Level Tiles"

#: The dialog's third way out, beside Accepted and Rejected: closed so the
#: window can sweep an area of the level for the tiles page. The row as it
#: stood goes with it (:class:`AreaPick`) and comes back when the dialog is
#: opened again over the area.
PICK = 2


@dataclass(frozen=True)
class AreaPick:
    """What :meth:`LevelGraphicsDialog.edit` hands back when the tiles page
    asked for an area: the row the slots held at that moment, so nothing a
    reader had picked is lost across the round trip."""

    graphics: bytes


#: The footer: whose the row is, and what it costs. Part of the document like
#: the header's five bytes -- one accept, one undo step, the same save -- but
#: reaching the cartridge only through the feature, which is what the accept
#: offers when the row first names a file.
GRAPHICS_NOTE = (
    "Which file each slot loads, over the header's tilesets. Needs the "
    "Per-level graphics feature, offered on OK."
)

#: Said under the row once the animated tiles have been pointed somewhere
#: else. The other eight show as they are picked -- their files are written
#: into the capture's VRAM -- and this one cannot: the animated tiles are
#: expanded into a WRAM buffer on the way into the level and reach VRAM three
#: four-tile blocks at a time, so the picture behind the dialog waits for the
#: accept, which loads the level again.
ANIMATED_NOTE = (
    "The animated tiles show once you press OK: the level is loaded again for "
    "them, where the other eight are shown as you pick them."
)

#: Said while BG2 or BG3 names a file in a level mode that is never laid out
#: compactly (:data:`smw_tools.level_graphics.COMPACT_MODES`): the cartridge
#: loads the level as though neither slot named anything.
UNLOADED_COMPACT_NOTE = (
    "Level mode {mode:02X} never loads BG2 or BG3: only a level that can be "
    "laid out compactly has room for tiles $200-$2FF, and this one is loaded "
    "as though neither slot named a file."
)

#: The headings a slot's list falls into: what the row names that the
#: choices do not, the game's own files and the project's.
NAMED_HEADING = "Named by this level"
STOCK_HEADING = "The game's files"
ADDED_HEADING = "The project's files"

#: LT3's two layout controls.
COVERS_TIP = (
    "How much of Layer 3's 64x64 tilemap the file is uploaded over: only "
    "sizes the file holds are offered."
)
STATUS_BAR_BOX = "Keep the status bar's rows"
STATUS_BAR_TIP = (
    "Leave the top five rows of the map to the status bar, uploading the file "
    "from row 5 and skipping its own first five rows; clear, the file is "
    "uploaded from the first row, over the status bar's."
)


class FileChoiceBox(WheelNeedsFocus, SearchableComboBox):
    """A slot's list of files: searchable by number and by name, since a
    project that imported a hack's graphics offers two or three hundred, and
    headed by whose files they are."""


def _fill_files(pick: SearchableComboBox, catalogue: Sequence[tuple[int, str, str]]):
    """Add ``catalogue``'s files to ``pick`` under a heading for the game's
    and one for the project's -- an added file is any number past the set's."""
    heading = None
    for number, name, purpose in catalogue:
        wanted = STOCK_HEADING if number in FILE_NUMBERS else ADDED_HEADING
        if wanted != heading:
            pick.add_heading(wanted)
            heading = wanted
        pick.addItem(f"{name} - {purpose}", number)


def _row_label(slot: str) -> QWidget:
    """A row's label: what the slot is under its heading, and Lunar Magic's
    abbreviation beside it in the note ink."""
    widget = QWidget()
    row = QHBoxLayout(widget)
    row.setContentsMargins(0, 0, 0, 0)
    row.addWidget(QLabel(f"{slot_label(slot)}:"))
    abbreviation = QLabel(slot)
    style_note(abbreviation)
    abbreviation.setWordWrap(False)
    row.addWidget(abbreviation)
    row.addStretch(1)
    widget.setToolTip(wrap_tip(_slot_tip(SLOTS.index(slot))))
    return widget


#: Said over disabled slots when the level's mode is one the game prepares as
#: a Mode 7 boss scene: the uploader takes the boss path before the feature's
#: hooks, so the row would never be read
#: (:data:`shiny_mushroom.level_graphics.MODE7_BOSS_MODES`).
MODE7_NOTE = (
    "A boss room (level mode $09, $0B or $10) is a Mode 7 scene with fixed "
    "graphics, so no row is read. Change the level mode to name files here."
)

#: What a slot's first entry says: the file the level's tileset loads there
#: now, or that nothing could be read when the cartridge cannot say.
TILESET_ENTRY = "Tileset's: {file}"
TILESET_UNKNOWN = "Tileset's file"

#: The animated tiles' first entry, which has no tileset behind it to read:
#: the file every level loads unless it says otherwise, named outright
#: because it is the same file on every cartridge.
ANIMATED_ENTRY = "The game's: GFX33"

#: The other slots' first entries, which no tileset fills either: BG2 and
#: BG3 load nothing unless a level names a file, LG1-LG4 hold the game's
#: own Layer 3 files, and LT3 leaves the tileset's Layer 3 image.
FIRST_ENTRIES: dict[str, str] = {
    "AN2": ANIMATED_ENTRY,
    "BG2": "Nothing",
    "BG3": "Nothing",
    "LG1": "The game's: GFX28",
    "LG2": "The game's: GFX29",
    "LG3": "The game's: GFX2A",
    "LG4": "The game's: GFX2B",
    "LT3": "The tileset's Layer 3 image",
}

#: The window's reader for a header's two tileset rows -- the four files
#: ``SpriteGFXList`` names for its sprite tileset and the four
#: ``FGAndBGGFXList`` names for its FG/BG tileset -- or ``None`` where the
#: image cannot answer.
TilesetRows = Callable[[bytes], "tuple[bytes, bytes] | None"]

#: The window's reader for what a level whose row is *this* would be drawn
#: out of: its VRAM and its CGRAM, or ``None`` with no capture to answer
#: from. Asked again on every slot moved, so the picture is the swap the
#: canvas is showing rather than a load waited for.
VramFor = Callable[[bytes], "tuple[bytes, bytes] | None"]

#: Over the VRAM panel, and the whole of it on hover: what the picture is.
VRAM_NOTE = "VRAM Preview"

#: The palette picker's first entry: the row each half of VRAM is usually
#: drawn under, which is what the panel shows until somebody picks one.
VRAM_ROW_DEFAULT = "Each half's own"

#: How much of the column the dialog opens with in view. Four bands at 1x is
#: the height the panel had when it was two columns of four, and the height a
#: modal can give a picture beside the eight decisions it is there for; the
#: rest of the column scrolls.
VRAM_BANDS = 4
VRAM_TIP = (
    "The level's VRAM, 128 tiles a slot, in the colours each half is drawn "
    "under. Hatched tiles are animated."
)

#: What the panel calls a band, where the slot's own name is not the whole
#: story. `FG1` is the one: `ROUTINE_SMW_LevelTileAnimations` DMAs the animated
#: tiles over its lower half every frame, and `DATA_05B93B`'s sixteen
#: destinations under `!VRAM_SMW_Layer1GFXVRAMLocation` cover VRAM words
#: `$0400`-`$07FF` with no gaps -- tiles `$40`-`$7F` exactly. So half of what
#: that band shows is `GFX33`, whatever file the slot names, and pointing the
#: slot elsewhere moves only the top four rows of the sheet. Named here rather
#: than in :data:`smw_tools.level_graphics.SLOTS`, which is what the row itself
#: calls its eight bytes.
VRAM_BAND_NAMES = {"FG1": "FG1 + Anims"}


def _runs_after(
    bands: Sequence[tuple[str, int]], index: int, compact: bool
) -> tuple[VramRun, ...]:
    """The VRAM between band ``index`` of ``bands`` and the next one, as
    lines for the panel to write under that band -- the tilemaps and the
    2bpp Layer 3 tiles of :func:`~shiny_mushroom.level_graphics.other_vram`
    for the layout, placed by their word addresses rather than pinned to a
    band by hand, so a layout that moves a slot moves the lines with it."""
    below = bands[index][1] // 2
    above = bands[index + 1][1] // 2 if index + 1 < len(bands) else None
    return tuple(
        VramRun(name=what, address=hexnum(at, 4))
        for at, what in other_vram(compact)
        if below < at and (above is None or at < above)
    )


def _spoken_for(slot: str) -> frozenset[int]:
    """The tiles of ``slot``'s band the animated tiles own
    (:data:`~shiny_mushroom.level_graphics.ANIMATED_TILES`): none of BG2's
    or BG3's."""
    if slot not in SLOTS[:UPLOAD_SLOTS]:
        return frozenset()
    return ANIMATED_TILES[SLOTS.index(slot)]


@dataclass(frozen=True)
class _VramPane:
    """The right-hand pane: what VRAM holds while the eight decisions are
    being made, and the reader it is drawn from.

    One value rather than five attributes on the dialog, because the pane is
    all-or-nothing -- a dialog built without a :data:`VramFor` has none of it
    -- and five separate ``| None`` attributes are five things a reader could
    guard on, four of them wrong. The dialog holds
    :attr:`LevelGraphicsDialog._vram_pane`, and narrowing that narrows the
    lot.
    """

    #: What goes into the dialog's layout.
    widget: QWidget
    #: The eight slots as VRAM holds them, and the scrolled window onto them.
    view: VramSlots
    area: ZoomedArea
    #: What the picture is drawn at, and the colours it is guessed under.
    zoom: ZoomPicker
    palette: ChoiceBox
    #: What a level whose row is the one on screen would be drawn out of.
    read: VramFor

    @classmethod
    def build(cls, read: VramFor) -> _VramPane:
        """The pane, laid out at a zoom and scrolled -- the Map16 window's
        own arrangement, and its shared picker
        (:mod:`shiny_mushroom.ui.zooming`)."""
        widget = QWidget()
        column = QVBoxLayout(widget)
        column.setContentsMargins(0, 0, 0, 0)
        heading = QHBoxLayout()
        heading.addWidget(QLabel(VRAM_NOTE))
        heading.addStretch(1)
        zoom_label = QLabel("&Zoom:")
        heading.addWidget(zoom_label)
        zoom = ZoomPicker()
        zoom_label.setBuddy(zoom)
        heading.addWidget(zoom)
        column.addLayout(heading)
        under = QHBoxLayout()
        palette_label = QLabel("&Palette:")
        under.addWidget(palette_label)
        # A tile's palette is its tilemap entry's, never the file's, so the
        # panel's colours are a guess: the first entry is the one the model
        # makes per half of VRAM, and the sixteen after it are the reader
        # overruling it for all eight slots at once.
        palette = ChoiceBox()
        palette.addItem(VRAM_ROW_DEFAULT, None)
        for row in range(CGRAM_ROWS):
            palette.addItem(row_name(row), row)
        palette.setToolTip(wrap_tip(VRAM_TIP))
        palette_label.setBuddy(palette)
        under.addWidget(palette, 1)
        column.addLayout(under)
        view = VramSlots()
        view.setToolTip(wrap_tip(VRAM_TIP))
        area = ZoomedArea(view, zoom)
        column.addWidget(area, 1)
        return cls(
            widget=widget, view=view, area=area, zoom=zoom, palette=palette, read=read
        )


class LevelGraphicsDialog(QDialog):
    """Edit a level's graphics row. :attr:`graphics` is the edited copy."""

    #: The row as it stands, emitted whenever a slot moves. **The canvas
    #: follows it while the dialog is open**: the tiles are drawn out of the
    #: capture's VRAM, so showing a slot's new file is writing that file into
    #: it, not asking the game to load the level again -- which is what makes
    #: it worth doing per dropdown rather than on OK. Nothing is committed by
    #: it; the window puts the document's own row back when the dialog closes,
    #: whichever way it closed.
    changed = Signal(bytes)

    def __init__(
        self,
        header: bytes,
        graphics: bytes = b"",
        parent: QWidget | None = None,
        choices: Sequence[tuple[int, str, str]] = (),
        animated: Sequence[tuple[int, str, str]] = (),
        tileset_rows: TilesetRows | None = None,
        vram: VramFor | None = None,
        tiles: TilesHost | None = None,
        area: Area | None = None,
        layer3: Sequence[tuple[int, str, str]] = (),
        tilemaps: Sequence[tuple[int, str, str]] = (),
        tilemap_sizes: Mapping[int, int] | None = None,
        backgrounds: Sequence[tuple[int, str, str]] = (),
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(TITLE)
        #: The tiles page, or ``None`` where no host was passed and the
        #: dialog is the row alone; and the area it shows.
        self._tiles_pane: LevelTilesPane | None = None
        self._area = area
        #: The level's header: not edited here, and asked two things -- which
        #: files its tilesets load, for each slot's first entry, and whether
        #: its level mode is one whose row the game would ever read.
        self._header = bytes(header)
        #: The row as it came in, what a slot may name -- ``(number, name,
        #: purpose)``, :func:`shiny_mushroom.level_graphics.choices` -- and
        #: one combo per slot.
        self._graphics = bytes(graphics)
        self._choices = tuple(choices)
        #: What the row's ninth byte may name, which is a catalogue of its
        #: own: not a VRAM slot's file but the 384 tiles the animated tiles
        #: are expanded out of
        #: (:func:`shiny_mushroom.level_graphics.animated_choices`).
        self._animated = tuple(animated)
        #: And the Layer 3 slots' two
        #: (:func:`shiny_mushroom.level_graphics.slot_choices`).
        self._layer3 = tuple(layer3)
        self._tilemaps = tuple(tilemaps)
        #: What BG2 and BG3 may: the project's 4bpp files
        #: (:data:`~shiny_mushroom.level_graphics.BACKGROUND_FILES`), which
        #: is also what says whether the row as it stands lays the level out
        #: compactly.
        self._backgrounds = tuple(backgrounds)
        #: Each tilemap file's length, which LT3's word records beside it.
        self._tilemap_sizes = dict(tilemap_sizes or {})
        self._tileset_rows = tileset_rows
        self._slots: dict[str, QComboBox] = {}
        #: Each upload slot's Edit and Clone, and the tiles host they act
        #: through -- absent without one, as the tiles page is.
        self._edit_buttons: dict[str, QPushButton] = {}
        self._clone_buttons: dict[str, QPushButton] = {}
        self._tiles_host = tiles
        #: The pixel editor over a slot's file, while one is open.
        self._file_editor: PixelEditor | None = None
        #: The eight files the header's tilesets load, which is what a slot
        #: naming none of its own is showing -- ``None`` where the cartridge
        #: could not say (:meth:`_refresh_tileset_files`).
        self._tileset_files: tuple[int, ...] | None = None
        #: The VRAM pane, or ``None`` where no reader was passed and the
        #: dialog is the eight decisions alone. The one thing to guard on.
        self._vram_pane: _VramPane | None = None

        layout = QVBoxLayout(self)
        # Two panes: the eight decisions, and what VRAM holds while they are
        # being made. The buttons span both, since they end the dialog.
        panes = QHBoxLayout()
        self._tabs: QTabWidget | None = None
        if tiles is None:
            layout.addLayout(panes, 1)
        else:
            # With a level to read, the row is one page and its tiles the
            # other: the buttons still end the dialog, and only the row
            # waits for OK -- a tile edit is a file save, made on the spot.
            self._tabs = QTabWidget()
            slots_page = QWidget()
            slots_page.setLayout(panes)
            self._tabs.addTab(slots_page, SLOTS_TAB)
            self._tiles_pane = LevelTilesPane(tiles)
            self._tiles_pane.pick_requested.connect(lambda: self.done(PICK))
            self._tiles_pane.area_chosen.connect(self.set_area)
            self._tiles_pane.saved.connect(lambda _said: self._show_vram())
            self._tabs.addTab(self._tiles_pane, TILES_TAB)
            layout.addWidget(self._tabs, 1)
            if area is not None:
                self._tabs.setCurrentWidget(self._tiles_pane)
            QShortcut(QKeySequence.StandardKey.Copy, self, self._copy_tiles)
            QShortcut(QKeySequence.StandardKey.Paste, self, self._paste_tiles)
        left = QVBoxLayout()
        panes.addLayout(left)
        held = self._graphics or INHERIT_ROW
        offered = {
            number
            for catalogue in (
                self._choices,
                self._backgrounds,
                self._animated,
                self._layer3,
                self._tilemaps,
            )
            for number, _name, _purpose in catalogue
        }
        fields: dict[str, QWidget] = {}
        for index, slot in enumerate(SLOTS):
            uploads = index < UPLOAD_SLOTS
            pick = FileChoiceBox()
            pick.addItem(FIRST_ENTRIES.get(slot, TILESET_UNKNOWN), None)
            file = file_of(slot_file(held, slot), slot)
            # A slot naming a file the choices do not list -- one the project
            # does not have, or one of a shape the slot cannot take -- keeps
            # it as a row of its own that says which, so a dialog opened and
            # accepted over such a level hands the same row back rather than
            # quietly moving the slot.
            catalogue = self._catalogue(slot)
            if file is not None and all(file != n for n, _a, _b in catalogue):
                pick.add_heading(NAMED_HEADING)
                pick.addItem(f"{name_for(file)} - {_unoffered(file, offered)}", file)
            _fill_files(pick, catalogue)
            pick.setCurrentIndex(self._offered_file(pick, file))
            pick.setToolTip(wrap_tip(_slot_tip(index)))
            pick.currentIndexChanged.connect(self._slot_moved)
            self._slots[slot] = pick
            field: QWidget = pick
            if tiles is not None and uploads:
                # The file the slot holds, painted in the pixel editor, or
                # copied into a file of the project's own that the slot then
                # names -- the two things a row is for beyond choosing.
                field = QWidget()
                row = QHBoxLayout(field)
                row.setContentsMargins(0, 0, 0, 0)
                row.addWidget(pick, 1)
                edit_button = QPushButton("&Edit...")
                edit_button.setToolTip(
                    wrap_tip(
                        "Paint the file this slot holds in Mushroom Paint; "
                        "Save writes it back into the file."
                    )
                )
                edit_button.clicked.connect(lambda _=False, i=index: self.edit_slot(i))
                row.addWidget(edit_button)
                clone_button = QPushButton("Cl&one...")
                clone_button.setToolTip(
                    wrap_tip(
                        "Copy the file this slot holds into a file of the "
                        "project's own, and point the slot at the copy. Needs "
                        "Growable graphics."
                    )
                )
                clone_button.clicked.connect(
                    lambda _=False, i=index: self.clone_slot(i)
                )
                row.addWidget(clone_button)
                self._edit_buttons[slot] = edit_button
                self._clone_buttons[slot] = clone_button
            fields[slot] = field

        # LT3's word is a layout as well as a file: how much of the 64x64
        # map the file covers, and whether the status bar's rows are left
        # standing (:func:`smw_tools.level_graphics.tilemap_word`).
        self._covers = ChoiceBox()
        self._covers.setToolTip(wrap_tip(COVERS_TIP))
        self._covers.currentIndexChanged.connect(lambda _i: self._layout_moved())
        self._status_bar = QCheckBox(STATUS_BAR_BOX)
        self._status_bar.setToolTip(wrap_tip(STATUS_BAR_TIP))
        self._status_bar.toggled.connect(lambda _on: self._layout_moved())
        lt3 = slot_file(held, "LT3")
        lt3_file = file_of(lt3, "LT3")
        #: LT3's whole word as the dialog stands, layout and all -- held to a
        #: size the file has, from the moment the dialog opens.
        self._lt3_word = (
            None
            if lt3_file is None
            else tilemap_word_for(lt3_file, self._tilemap_length(lt3_file), lt3)
        )

        #: The headings the rows stand under, by heading.
        self._groups: dict[str, QGroupBox] = {}
        for heading, members in SLOT_GROUPS:
            box = QGroupBox(heading)
            form = QFormLayout(box)
            for slot in members:
                form.addRow(_row_label(slot), fields[slot])
                if slot == "LT3":
                    form.addRow(QLabel("Covers:"), self._covers)
                    form.addRow(QLabel(""), self._status_bar)
            self._groups[heading] = box
            left.addWidget(box)

        self._mode7_note = QLabel(MODE7_NOTE)
        self._mode7_note.setWordWrap(True)
        left.addWidget(self._mode7_note)

        self._animated_note = QLabel(ANIMATED_NOTE)
        self._animated_note.setWordWrap(True)
        style_note(self._animated_note)
        left.addWidget(self._animated_note)

        self._compact_note = QLabel()
        self._compact_note.setWordWrap(True)
        style_note(self._compact_note)
        left.addWidget(self._compact_note)

        note = QLabel(GRAPHICS_NOTE)
        note.setWordWrap(True)
        note.setMinimumWidth(320)
        left.addWidget(note)
        left.addStretch(1)

        if vram is not None:
            self._vram_pane = _VramPane.build(vram)
            self._vram_pane.palette.currentIndexChanged.connect(
                lambda _i: self._show_vram()
            )
            panes.addWidget(self._vram_pane.widget, 1)

        layout.addWidget(ok_cancel(self))

        self._refresh_tileset_files()
        self._sync_tilemap_layout()
        self._weigh_the_mode()
        self._weigh_the_animated_tiles()
        self._show_vram()
        self._fit_vram()
        self._sync_slot_buttons()

    # -- what is being edited -----------------------------------------------

    @property
    def graphics(self) -> bytes:
        """The edited graphics row, or empty when every slot keeps its
        tileset's file -- which is a level with no row. The slots the dialog
        does not show keep what the opened row held."""
        row = with_files(
            self._graphics,
            {slot: self._word(slot) for slot in SLOTS},
        )
        return b"" if is_inherit(row) else row

    def _word(self, slot: str) -> int | None:
        """What the row holds for ``slot`` as the dialog stands: the file
        picked, and for LT3 the tilemap's word over it, its layout kept from
        the row that came in (:func:`~shiny_mushroom.level_graphics.
        tilemap_word_for`)."""
        file = self._slots[slot].currentData()
        if slot != "LT3" or file is None:
            return file
        return self._lt3_word

    def _tilemap_length(self, file: int) -> int:
        """How long tilemap file ``file`` is, or the whole map's length for
        one the project does not hold, whose word is then kept as it is."""
        return self._tilemap_sizes.get(file, TILEMAP_SIZES[0])

    @property
    def tilemap_layout(self) -> tuple[int, bool] | None:
        """LT3's layout as the dialog stands -- its size in bytes and whether
        it keeps the status bar's rows -- or ``None`` with no tilemap."""
        if self._lt3_word is None or self._slots["LT3"].currentData() is None:
            return None
        _file, size, whole = tilemap_layout(self._lt3_word)
        return size, not whole

    def set_tilemap_layout(self, size: int, keep_status_bar: bool) -> None:
        """Drive the two layout controls, as a reader would."""
        self._covers.setCurrentIndex(max(0, self._covers.findData(size)))
        self._status_bar.setChecked(keep_status_bar)

    def _sync_tilemap_layout(self) -> None:
        """Offer the sizes LT3's file holds, and show its word's layout."""
        file = self._slots["LT3"].currentData()
        word = self._lt3_word if file is not None else None
        self._covers.blockSignals(True)
        self._status_bar.blockSignals(True)
        try:
            self._covers.clear()
            sizes = (
                TILEMAP_SIZES
                if file is None
                else tilemap_sizes_for(self._tilemap_sizes.get(file))
            )
            for size in sizes:
                self._covers.addItem(f"{TILEMAP_COVERS[size]} (${size:X} bytes)", size)
            if word is not None:
                _file, size, whole = tilemap_layout(word)
                self._covers.setCurrentIndex(max(0, self._covers.findData(size)))
                self._status_bar.setChecked(not whole)
            reads = takes_a_row(self._header)
            self._covers.setEnabled(word is not None and reads)
            self._status_bar.setEnabled(word is not None and reads)
        finally:
            self._covers.blockSignals(False)
            self._status_bar.blockSignals(False)

    def _layout_moved(self) -> None:
        """A layout control moved: LT3's word follows, and the picture."""
        file = self._slots["LT3"].currentData()
        size = self._covers.currentData()
        if file is None or size is None:
            return
        self._lt3_word = tilemap_word(
            file, size=size, whole=not self._status_bar.isChecked()
        )
        self._announce()

    def _catalogue(self, slot: str) -> tuple[tuple[int, str, str], ...]:
        """What ``slot`` may name, by the catalogue its shape is
        (:data:`~shiny_mushroom.level_graphics.CATALOGUE_OF_SLOT`)."""
        return {
            SLOT_FILES: self._choices,
            BACKGROUND_FILES: self._backgrounds,
            ANIMATED_FILES: self._animated,
            LAYER3_FILES: self._layer3,
            TILEMAP_FILES: self._tilemaps,
        }[CATALOGUE_OF_SLOT[slot]]

    def _slot_moved(self) -> None:
        """A slot was pointed somewhere else: say what the row now is, and
        show it. A tilemap picked is laid out at its own length, keeping
        whether the status bar stands (:func:`~shiny_mushroom.level_graphics.
        tilemap_word_for`)."""
        file = self._slots["LT3"].currentData()
        if file is not None and file_of(self._lt3_word, "LT3") != file:
            self._lt3_word = tilemap_word_for(
                file, self._tilemap_length(file), self._lt3_word
            )
        self._sync_tilemap_layout()
        self._announce()

    def _announce(self) -> None:
        self.changed.emit(self.graphics)
        self._show_vram()
        self._weigh_the_animated_tiles()
        self._sync_slot_buttons()

    # -- the slots' own buttons ---------------------------------------------------

    def _sync_slot_buttons(self) -> None:
        """Arm Edit and Clone where the slot holds a file a slot can take:
        neither means anything over a slot the cartridge could not name."""
        host = self._tiles_host
        files = self._effective_files()
        for index, slot in enumerate(SLOTS[:UPLOAD_SLOTS]):
            edit_button = self._edit_buttons.get(slot)
            if edit_button is None:
                continue
            file = files[index]
            have = file is not None and _takes_a_slot(file)
            edit_button.setEnabled(have and self._vram_pane is not None)
            self._clone_buttons[slot].setEnabled(
                have and host is not None and host.clone is not None
            )

    def _slot_file(self, index: int) -> int | None:
        file = self._effective_files()[index]
        return file if file is not None and _takes_a_slot(file) else None

    @property
    def file_editor(self) -> PixelEditor | None:
        return self._file_editor

    def edit_slot(self, index: int) -> PixelEditor | None:
        """Open the pixel editor over the file slot ``index`` holds -- the
        whole file, sixteen tiles to a row, under the palette row the VRAM
        panel draws that slot in -- and hand it back. Its Save writes the
        file whole through the host, as the tiles page's does."""
        host, pane = self._tiles_host, self._vram_pane
        number = self._slot_file(index)
        if host is None or pane is None or number is None:
            return None
        if self._file_editor is not None:
            self._file_editor.raise_()
            self._file_editor.activateWindow()
            return self._file_editor
        held = host.file(number)
        capture = pane.read(self.graphics)
        if held is None or capture is None:
            self._warn(f"GFX{number:02X} could not be read for editing.")
            return None
        _vram, cgram = capture
        row = pane.palette.currentData()
        if row is None:
            row = LAYER_ROW if index < LAYER_SLOTS else SPRITE_ROW
        surface = surface_of_file(held, row, cgram, host.backdrop())
        baseline = surface.palette
        offsets = colour_offsets_of(host)

        def save(painted: Surface) -> str:
            # Against what was last saved, not what was first opened: a
            # second save after a recolour or a stroke would otherwise
            # report the same colours changed, write them again, and write
            # the whole file again for nothing.
            nonlocal baseline, held
            said = []
            colours = colour_edits(painted, baseline, offsets)
            if colours and host.save_colours is not None:
                note = host.save_colours(colours)
                said.append(
                    f"{len(colours)} colours changed" + (f". {note}" if note else "")
                )
            tiles = tiles_of_file(painted, held)
            if tiles == list(held.tiles):
                said.append("no tile changed")
            else:
                note = host.save({number: tiles})
                said.append(f"GFX{number:02X} written" + (f". {note}" if note else ""))
            baseline = painted.palette
            held = replace(held, tiles=tuple(tiles))
            return "; ".join(said)

        editor = PixelEditor(
            surface,
            save,
            title=f"Mushroom Paint - GFX{number:02X}",
            describe=lambda n: f"GFX{number:02X} tile {hexnum(n, 2)}",
            colour_editable=colour_editable_under(host),
            parent=self,
        )
        editor.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        editor.saved.connect(lambda _said: self._show_vram())
        editor.finished.connect(self._file_editor_closed)
        self._file_editor = editor
        editor.open()
        return editor

    def _file_editor_closed(self) -> None:
        self._file_editor = None

    def _warn(self, message: str) -> None:
        """Say that something did not work -- the seam the tests answer
        through, since a message box never returns offscreen."""
        warn(self, message, title=TITLE)

    def clone_slot(self, index: int) -> int | None:
        """Copy the file slot ``index`` holds into a file of the project's
        own, through the host, and point the slot at the copy -- offered on
        every upload slot's list from then on, since the project now has
        it. The new number, or ``None`` for a declined or refused clone."""
        host = self._tiles_host
        number = self._slot_file(index)
        if host is None or host.clone is None or number is None:
            return None
        try:
            new = host.clone(number, self)
        except GraphicsError as error:
            self._warn(f"GFX{number:02X} was not cloned: {error}")
            return None
        if new is None:
            return None
        self._offer_added_file(new)
        pick = self._slots[SLOTS[index]]
        pick.setCurrentIndex(self._offered_file(pick, new))
        return new

    def _offer_added_file(self, number: int) -> None:
        """List ``number`` on every upload slot as an added file, where it
        is not listed yet, by the project's name for it and its format where
        the host can say (:attr:`TilesHost.purpose`)."""
        host = self._tiles_host
        purpose = host.purpose(number) if host is not None and host.purpose else ""
        entry = (number, name_for(number), purpose or ADDED_FILE)
        if entry not in self._choices:
            self._choices = (*self._choices, entry)
        for slot in SLOTS[:UPLOAD_SLOTS]:
            pick = self._slots[slot]
            if self._offered_file(pick, number) < 0:
                if not any(
                    pick.itemText(row) == ADDED_HEADING and pick.is_heading(row)
                    for row in range(pick.count())
                ):
                    pick.add_heading(ADDED_HEADING)
                pick.addItem(f"{entry[1]} - {entry[2]}", number)

    # -- the tiles page ---------------------------------------------------------

    @property
    def tiles_pane(self) -> LevelTilesPane | None:
        return self._tiles_pane

    @property
    def area(self) -> Area | None:
        """The area the tiles page shows, or ``None``."""
        return self._area

    def set_area(self, area: Area | None) -> None:
        """Show ``area`` on the tiles page, and bring the page forward."""
        self._area = area
        self._show_vram()
        if self._tabs is not None and self._tiles_pane is not None:
            self._tabs.setCurrentWidget(self._tiles_pane)

    def _on_tiles_page(self) -> bool:
        return (
            self._tabs is not None
            and self._tiles_pane is not None
            and self._tabs.currentWidget() is self._tiles_pane
        )

    def _copy_tiles(self) -> None:
        """Ctrl+C: the area, while the tiles page is in front. The slots page
        has nothing a copy could mean."""
        if self._on_tiles_page():
            assert self._tiles_pane is not None
            self._tiles_pane.copy()

    def _paste_tiles(self) -> None:
        if self._on_tiles_page():
            assert self._tiles_pane is not None
            self._tiles_pane.paste()

    def _weigh_the_animated_tiles(self) -> None:
        """Say that the ninth row waits for the accept, once it has moved.

        Only once it has: the note is about a picture that is not keeping up,
        and a row nobody has touched has nothing to keep up with
        (:data:`ANIMATED_NOTE`).
        """
        opened = animated_file(self._graphics)
        self._animated_note.setVisible(animated_file(self.graphics) != opened)
        self._weigh_the_compact_slots()

    def _weigh_the_compact_slots(self) -> None:
        """Say so while BG2 or BG3 names a file the level's mode will not
        load (:data:`UNLOADED_COMPACT_NOTE`)."""
        mode = field_value(self._header, "level_mode")
        row = self.graphics or INHERIT_ROW
        named = any(slot_file(row, slot) is not None for slot in COMPACT_SLOTS)
        unloaded = named and mode not in COMPACT_MODES and takes_a_row(self._header)
        self._compact_note.setText(UNLOADED_COMPACT_NOTE.format(mode=mode))
        self._compact_note.setVisible(unloaded)

    def _format_of(self, number: int) -> int | None:
        """A file's format as far as the dialog's catalogues say: 4bpp for
        one BG2 and BG3 are offered, and nothing a compact level asks about
        otherwise."""
        offered = any(number == one for one, _name, _purpose in self._backgrounds)
        return FORMAT_4BPP if offered else None

    @property
    def compact(self) -> bool:
        """Whether the row as it stands lays the level out compactly --
        BG2 and BG3 in VRAM words ``$2000``-``$2FFF``, the layer tilemaps
        moved up past them (:func:`~shiny_mushroom.level_graphics.
        is_compact`)."""
        return is_compact(self._header, self.graphics, self._format_of)

    # -- what VRAM holds ------------------------------------------------------

    def _fit_vram(self) -> None:
        """Open with a slot's whole width and :data:`VRAM_BANDS` of the
        column in view.

        A scroll area asks for almost nothing, so a dialog that let it would
        open with the panel squeezed to a band and the picture it is there for
        scrolled out of sight. The floor is a fixed size -- a slot is 128
        tiles whatever is in it -- so zooming in scrolls rather than growing
        the dialog, and the eight bands scroll past a window onto four.
        """
        pane = self._vram_pane
        if pane is None:
            return
        frame = 2 * pane.area.frameWidth()
        bar = pane.area.verticalScrollBar().sizeHint().width()
        band = pane.view.band_height(1)
        pane.area.setMinimumSize(
            pane.view.sizeHint().width() + frame + bar,
            VRAM_BANDS * (band + ROW_GAP) - ROW_GAP + frame,
        )

    def _effective_files(self) -> tuple[int | None, ...]:
        """Which file each of the eight VRAM slots loads as the dialog
        stands: the one it names, or its tileset's where it names none --
        ``None`` for a slot whose file the cartridge could not say. The
        animated tiles are not one of the eight and are not here."""
        files: list[int | None] = []
        for index, slot in enumerate(SLOTS[:UPLOAD_SLOTS]):
            named = self._slots[slot].currentData()
            if named is None and self._tileset_files is not None:
                named = self._tileset_files[index]
            files.append(named)
        return tuple(files)

    def _show_vram(self) -> None:
        """Draw what VRAM holds for the row as it stands.

        The row is *asked about* rather than applied: the caller works the
        answer out of the capture the canvas is drawn from, so a slot moved
        here shows the file it now names without waiting for a level load.
        A capture that cannot be read leaves the panel empty rather than the
        dialog broken -- the eight decisions do not depend on the picture.
        """
        pane = self._vram_pane
        if pane is None:
            return
        held = pane.read(self.graphics)
        compact = self.compact
        eight = self._effective_files()
        files = dict(zip(SLOTS[:UPLOAD_SLOTS], eight, strict=True))
        if compact:
            files.update(
                zip(
                    COMPACT_SLOTS,
                    compact_files(self.graphics, eight, self._format_of),
                    strict=True,
                )
            )
        layer = [files[slot] for slot in SLOTS[:LAYER_SLOTS]]
        if compact:
            layer += [files[slot] for slot in COMPACT_SLOTS]
        if self._tiles_pane is not None:
            # The same capture, read as the tiles of one area under the row
            # as it stands -- so a slot moved on the other page moves what
            # file each of those tiles is written back into.
            vram, cgram = held if held is not None else (None, None)
            self._tiles_pane.show_area(self._area, vram, cgram, layer)
        try:
            sheets = (
                ()
                if held is None
                else slot_sheets(*held, pane.palette.currentData(), compact=compact)
            )
        except GraphicsError:
            sheets = ()
        bands = vram_bands(compact)
        pane.view.set_slots(
            [
                Slot(
                    name=VRAM_BAND_NAMES.get(slot, slot),
                    file="" if files[slot] is None else f"GFX{files[slot]:02X}",
                    address=hexnum(at // 2, 4),
                    sheet=raster_to_image(sheets[index]),
                    spoken_for=_spoken_for(slot),
                    runs=_runs_after(bands, index, compact),
                )
                for index, (slot, at) in enumerate(bands)
            ]
            if sheets
            else []
        )

    def set_graphics(self, slot: str, file: int | None) -> None:
        """Name ``file`` in ``slot`` -- ``None`` for the tileset's -- driving
        the widget rather than going round it, so the control is the single
        source of the row however the change arrived."""
        pick = self._slots[slot]
        pick.setCurrentIndex(self._offered_file(pick, file))

    @staticmethod
    def _offered_file(pick: QComboBox, file: int | None) -> int:
        """Which row of a slot's combo names ``file`` -- ``None`` being the
        tileset's, always row 0 -- or ``-1``. By value rather than by
        position, since the rows are the file numbers."""
        return next(
            (row for row in range(pick.count()) if pick.itemData(row) == file), -1
        )

    def _refresh_tileset_files(self) -> None:
        """Word every slot's first entry from the level's header: the file
        the tileset would load there, named as the choices name it."""
        rows = None
        if self._tileset_rows is not None:
            rows = self._tileset_rows(self._header)
        names = {number: name for number, name, _ in self._choices}
        # The row order is the layer four then the sprite four, which is
        # the FG/BG list's row followed by the sprite list's.
        files = None if rows is None else (*rows[1], *rows[0])
        self._tileset_files = files
        for index, slot in enumerate(SLOTS[:UPLOAD_SLOTS]):
            text = TILESET_UNKNOWN
            if files is not None:
                file = files[index]
                text = TILESET_ENTRY.format(file=names.get(file, f"GFX{file:02X}"))
            self._slots[slot].setItemText(0, text)

    def _weigh_the_mode(self) -> None:
        """Hold the slots shut, and say why, over a level mode whose row the
        game never reads. The row itself is kept and handed back, so a mode
        changed out of the way in the header dialog brings the slots back
        exactly as they were."""
        reads = takes_a_row(self._header)
        for pick in self._slots.values():
            pick.setEnabled(reads)
        self._sync_tilemap_layout()
        self._mode7_note.setVisible(not reads)

    @classmethod
    def edit(
        cls,
        parent: QWidget | None,
        header: bytes,
        graphics: bytes = b"",
        *,
        choices: Sequence[tuple[int, str, str]] = (),
        animated: Sequence[tuple[int, str, str]] = (),
        tileset_rows: TilesetRows | None = None,
        vram: VramFor | None = None,
        preview: Callable[[bytes], None] | None = None,
        tiles: TilesHost | None = None,
        area: Area | None = None,
        layer3: Sequence[tuple[int, str, str]] = (),
        tilemaps: Sequence[tuple[int, str, str]] = (),
        tilemap_sizes: Mapping[int, int] | None = None,
        backgrounds: Sequence[tuple[int, str, str]] = (),
    ) -> bytes | AreaPick | None:
        """Show the dialog; return the edited row, ``None`` if cancelled, or
        an :class:`AreaPick` when the tiles page asked the window to sweep
        an area -- the row as it stood rides in it, for the reopen.

        One entry point rather than a build-exec-read dance at the call site,
        so that "cancel changes nothing" is a property of this method instead
        of something every caller has to remember. The row is empty when
        every slot keeps its tileset's file, which is a level with no row.

        ``preview`` is told the row on every slot moved, for a caller that
        shows it (:attr:`changed`); putting the picture back afterwards is
        that caller's, since it is the one that knows what "back" is.
        ``vram`` is asked what a level with that row would be drawn out of,
        for the panel that shows it (:data:`VramFor`); left out, the dialog
        is the decisions alone. ``choices`` is what each of the eight VRAM
        slots may name and ``animated`` what the ninth byte may
        (:func:`shiny_mushroom.level_graphics.animated_choices`), and
        ``layer3`` and ``tilemaps`` what LG1-LG4 and LT3 may, and
        ``backgrounds`` what BG2 and BG3 may. ``tiles``
        is the window's side of the tiles page
        (:class:`~shiny_mushroom.ui.level_tiles_pane.TilesHost`); left out,
        there is no such page. ``area`` opens it on an area already picked.
        """
        dialog = cls(
            header,
            graphics,
            parent,
            choices=choices,
            animated=animated,
            tileset_rows=tileset_rows,
            vram=vram,
            tiles=tiles,
            area=area,
            layer3=layer3,
            tilemaps=tilemaps,
            tilemap_sizes=tilemap_sizes,
            backgrounds=backgrounds,
        )
        if preview is not None:
            dialog.changed.connect(preview)
        result = dialog.exec()
        row: bytes | AreaPick | None
        if result == PICK:
            row = AreaPick(dialog.graphics)
        else:
            row = (
                dialog.graphics if result == QDialog.DialogCode.Accepted.value else None
            )
        # Parented to the window so that it opens over it, which makes the
        # window its owner: without this, every visit to the page would leave
        # a dialog alive for as long as the window is.
        dialog.deleteLater()
        return row


def _takes_a_slot(file: int) -> bool:
    """Whether Edit and Clone mean anything over ``file``: a stock file the
    uploader writes into a slot, or any added file -- the only ones a slot's
    list offers, and not the set's to ask :func:`fits_a_slot` about."""
    return file not in FILE_NUMBERS or fits_a_slot(file)


def _unoffered(file: int, offered: set[int]) -> str:
    """Why a file a slot names is not among its choices: a file of a shape
    the slot cannot take -- one of the game's that is uploaded some other
    way, or one the project has in another catalogue -- or a number the
    project has no file under at all, which the cartridge loads as nothing
    and an import of the hack's graphics would bring in."""
    if file in FILE_NUMBERS or file in offered:
        return "not a file this slot takes"
    return "missing: the project has no such file"


def _slot_tip(index: int) -> str:
    """What a slot is, for the tooltip: its name in full, which list fills it
    on a stock cartridge and which of that list's entries -- or, for the
    slots no tileset fills, what the cartridge does with them."""
    slot = SLOTS[index]
    title = f"{slot_title(slot)} ({slot})"
    if slot == "AN2":
        return (
            f"{title}: the file the animated blocks, lava, coins and conveyors "
            f"are copied out of. Decompressed and expanded into WRAM on the way "
            f"into the level, not uploaded to a VRAM slot. Not the level's own "
            f"animations, whose frames name their files themselves: those are "
            f"Level > Animations."
        )
    if slot in COMPACT_SLOTS:
        return (
            f"{title}: 128 more 4bpp tiles for Layer 1 and 2, Lunar Magic's. A "
            f"level naming a file here is laid out compactly to make room for "
            f"them -- its two layer tilemaps move up to $3000-$3FFF -- in any "
            f"level mode but the boss rooms and the unusable ones. Naming "
            f"nothing here copies in the slot before it."
        )
    if slot == "LT3":
        return f"{title}: a Layer 3 tilemap file, drawn in place of the tileset's."
    if slot.startswith("LG"):
        return (
            f"{title}: 2bpp tiles; the game's own GFX{0x27 + int(slot[2]):02X} "
            f"where a level names none."
        )
    if index < LAYER_SLOTS:
        return f"{title}: entry {index} of the FG/BG tileset's row of FGAndBGGFXList."
    return (
        f"{title}: entry {index - LAYER_SLOTS} of the sprite tileset's row of "
        f"SpriteGFXList."
    )
