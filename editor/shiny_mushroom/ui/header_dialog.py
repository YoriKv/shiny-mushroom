"""The level header editor: a modal over the five header bytes.

Modal because a header is a small, self-contained set of decisions about the
level as a whole -- there is nothing on the canvas to point at while making
them, and nothing else to do until they are made or abandoned. Cancel has to
mean the level is exactly as it was, which a docked panel editing in place
cannot promise.

The dialog holds an edited copy and hands it back on accept; it never touches
the cartridge, and neither does the window it belongs to. What each field *is*
lives in :mod:`shiny_mushroom.header`, and its rows are drawn by the same
widget factory every other record's are
(:func:`~shiny_mushroom.ui.properties.field_widget`), so a field added there
appears here without this file changing.

**The Layer 2 subsection is a passenger, and says so.** What a level's Layer 2
shows is not in the header at all -- it is the level's slot in the game's
Layer 2 pointer table -- but the header dialog is where every other
whole-level decision is made, so the pointer is offered here rather than
behind a menu row nobody would find. It is drawn under its own rule and its
own caption precisely because its scope differs: the five bytes go into the
document alone, while a repoint is written to the project the moment the
dialog is accepted. Both land on the same undo stack -- the repoint as a step
that rewrites the table on the way back
(:meth:`~shiny_mushroom.ui.main_window.MainWindow._walk_repoint`).

**Which is also why one check lives here rather than in either half.** The
level mode and the Layer 2 entry are the two halves of a pair that hangs the
cartridge -- a mode that reads Layer 2 as objects over an entry that is a
background image -- and this is the one place both can move at once. So the
check weighs the *edited* header against the *chosen* entry and holds OK shut
on the pair, which lets a mode edited out of the way in the same accept be
the fix rather than a second refusal.

**The level's other per-level records are sections of the same dialog** --
the dimensions, the sprite header, the entrance, the Lunar Magic settings,
Layer 3, the music and time limit -- under their own rules and captions like
the Layer 2 one. Each is the level's, in the document beside the five bytes
(:mod:`shiny_mushroom.secondary_header`, :mod:`shiny_mushroom.lunar_magic`
and the rest), edited through the record's own fields with the properties
panel's widgets, and handed back on accept for one commit with the header --
so cancel keeps its meaning for all of them. A section appears only where the
document carries the record: the Lunar Magic one on a cartridge built with
the ``lunar-magic-levels`` feature, the Layer 3 one, the dimensions and the
music and time one with ``extended-level-header``
(:mod:`shiny_mushroom.layer3`, :mod:`shiny_mushroom.level_dimensions`,
:mod:`shiny_mushroom.extended_header`).

**The level's own graphics row is not here**, though the header decides what
it is laid over: it is eight bytes the cartridge only has room for under a
feature, and it has a dialog of its own
(:mod:`shiny_mushroom.ui.level_graphics_dialog`). What the two share is the
header -- a slot left on "the tileset's" follows the two tileset fields
edited here, which is why that dialog reads the header rather than holding
one.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from PySide6.QtCore import QSize
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from shiny_mushroom.arrival import LevelArrivals, main_fields, midway_fields
from shiny_mushroom.extended_header import ExtendedHeader
from shiny_mushroom.extended_header import fields as extended_header_fields
from shiny_mushroom.fields import BitField, Field
from shiny_mushroom.header import Header, field_value
from shiny_mushroom.header import fields as header_fields
from shiny_mushroom.hexnum import hexbytes
from shiny_mushroom.layer2_table import Layer2Entry
from shiny_mushroom.layer3 import Layer3Settings
from shiny_mushroom.layer3 import fields as layer3_fields
from shiny_mushroom.level_dimensions import Dimensions, layer2_screens
from shiny_mushroom.level_dimensions import applies as dimensions_apply
from shiny_mushroom.level_dimensions import fields as dimensions_fields
from shiny_mushroom.level_geometry import horizontal_screens
from shiny_mushroom.lunar_magic import LunarMagicSettings
from shiny_mushroom.lunar_magic import fields as lunar_magic_fields
from shiny_mushroom.secondary_header import SecondaryHeader
from shiny_mushroom.secondary_header import fields as secondary_fields
from shiny_mushroom.sprite_header import SpriteHeader
from shiny_mushroom.sprite_header import fields as sprite_header_fields
from shiny_mushroom.ui.dialogs import (
    ChoiceBox,
    ok_cancel,
    section_heading,
    selectable_label,
    warn,
)
from shiny_mushroom.ui.palette_grid import Swatch, SwatchGrid
from shiny_mushroom.ui.properties import field_widget, refill_field
from shiny_mushroom.ui.tips import wrap_tip

if TYPE_CHECKING:
    from shiny_mushroom.project_levels import Layer2Gap

TITLE = "Level Header"

#: Shown under the fields. A header is five bytes and an editor for it should
#: say which five: it is what a hex editor, the disassembly and any other tool
#: will show, and the only way to check an edit against them.
BYTES_LABEL = "Bytes"

#: The one thing the dialog promises about scope. Stated in the dialog rather
#: than only in a status message, because "did this write to my ROM?" is the
#: first question an editor has to answer without being asked.
SCOPE_NOTE = "Changes apply in memory. The cartridge is not written."

#: How much of the screen the dialog may open across. The fields scroll, so a
#: dialog that would be taller than this opens at this height with the rest one
#: scroll away rather than off the bottom edge.
SCREEN_SHARE = 0.9

#: How big a swatch is in the colour preview beside a palette field. Smaller
#: than the palette panel's, because these are here to be compared at a glance
#: rather than picked from.
PREVIEW_CELL = 12

#: Said of the previews. They are not editable here for the dialog's own
#: reason: Cancel has to mean the level is exactly as it was, and a colour is
#: not part of the level -- it is the game's, shared by every level that reads
#: the same set.
PREVIEW_TIP = "What this setting looks like. Colours are edited in the Palettes panel."

#: The fields worth showing colours beside, and how many colours each stands
#: for: twelve for the three that select a set -- the two rows of six the
#: loader writes -- and one for the backdrop, which is not a CGRAM entry at all.
#: The count is the strip's width, so a one-colour field does not reserve a
#: row of twelve to draw one swatch in.
PREVIEW_FIELDS = {
    "background_palette": 12,
    "foreground_palette": 12,
    "sprite_palette": 12,
    "back_area_color": 1,
}

#: The Layer 2 subsection's caption and its own scope note -- the opposite
#: promise from :data:`SCOPE_NOTE`, which is why it is stated separately: the
#: pointer is not part of the header, and choosing another writes the project's
#: copy of the pointer table when the dialog is accepted.
LAYER2_TITLE = "Layer 2"
LAYER2_NOTE = (
    "Not part of the header: the level's Layer 2 pointer. Changing it "
    "repoints this level alone, and reloads it on OK."
)

#: The two record sections' captions and notes: the secondary header the
#: stock game keeps per level, and the four bytes Lunar Magic adds to it.
ENTRANCE_KEY = "entrance"
ENTRANCE_TITLE = "Entrance and camera"
ENTRANCE_NOTE = (
    "Not part of the header: the level's four secondary-header bytes, kept "
    "in the cartridge's tables. Saved with the level."
)
LUNAR_MAGIC_KEY = "lunar-magic"
LUNAR_MAGIC_TITLE = "Lunar Magic settings"
LUNAR_MAGIC_NOTE = (
    "The level's own Lunar Magic settings, kept in the level bank's tables. "
    "Saved with the level."
)
ARRIVALS_KEY = "arrivals"
MAIN_ENTRANCE_TITLE = "Main entrance"
MAIN_ENTRANCE_NOTE = (
    "Where the level is entered from the map, and through a screen exit that "
    "names no secondary entrance: its row of the cartridge's arrival table. "
    "Saved with the level."
)
MIDWAY_ENTRANCE_TITLE = "Midway entrance"
MIDWAY_ENTRANCE_NOTE = (
    "Where the level is entered once its midway point has been passed. A "
    "screen of zero, and the midway point records nothing. Saved with the "
    "level."
)

LAYER3_KEY = "layer3"
LAYER3_TITLE = "Layer 3"
LAYER3_NOTE = (
    "How this level's Layer 3 scrolls, where it starts and which screen it "
    "is drawn on, kept in the level bank's tables. A level whose Layer 3 is "
    "a tide keeps the tide. Saved with the level."
)

SPRITE_HEADER_KEY = "sprite-header"
SPRITE_HEADER_TITLE = "Sprite header"
SPRITE_HEADER_NOTE = (
    "The byte the level's sprite list opens with: which sprite memory row its "
    "sprites use and whether they float. Saved with the level's sprites."
)

DIMENSIONS_KEY = "dimensions"
DIMENSIONS_TITLE = "Level dimensions"
DIMENSIONS_NOTE = (
    "How tall this horizontal level is and whether its bottom row is shown, "
    "kept in the level bank's table. The screen count above is held to what "
    "the tile buffer has room for at the height. Saved with the level, and "
    "the level is re-read at the new height on OK."
)

EXTENDED_KEY = "extended_header"
EXTENDED_TITLE = "Music and time limit"
EXTENDED_NOTE = (
    "The track this level plays and what its clock starts at, past the eight "
    "tracks and four times the five bytes above can name. Kept in the level "
    "bank's tables and written at the end of the level load, so these win "
    "over the header's own. Saved with the level."
)


@dataclass(frozen=True)
class HeaderEdit:
    """What an accepted dialog decided: the header as edited, and each
    other section where it was offered and moved -- ``None`` for a section
    left as it was, or never offered, so a caller acts only on an actual
    decision."""

    header: bytes
    layer2: Layer2Entry | None = None
    secondary: bytes | None = None
    lunar_magic: bytes | None = None
    layer3: bytes | None = None
    extended_header: bytes | None = None
    dimensions: bytes | None = None
    sprite_header: int | None = None
    arrivals: bytes | None = None


@dataclass(frozen=True)
class Layer2Options:
    """What the Layer 2 dropdown offers, and where the level points today.

    Built by the window from the open project -- see
    :meth:`~shiny_mushroom.project.Project.layer2_choices` -- and absent
    entirely when there is no project to write a repoint into, which is what
    keeps the dialog's own promise ("the cartridge is not written") honest
    for everything it actually shows.
    """

    choices: tuple[Layer2Entry, ...]
    current: Layer2Entry


class HeaderDialog(QDialog):
    """Edit a level header. :attr:`header` is the edited copy."""

    def __init__(
        self,
        header: bytes,
        parent: QWidget | None = None,
        layer2: Layer2Options | None = None,
        colours: Callable[[str, int], Sequence[int]] | None = None,
        gap: Callable[[bytes, Layer2Entry], Layer2Gap | None] | None = None,
        preview: Callable[[bytes | None], None] | None = None,
        tracks: Sequence[str] | None = None,
        secondary: bytes | None = None,
        lunar_magic: bytes | None = None,
        layer3: bytes | None = None,
        extended_header: bytes | None = None,
        dimensions: bytes | None = None,
        sprite_header: int | None = None,
        sprite_list: bool = False,
        placed: tuple[int, int] = (0, 0),
        layer2_background: bool = True,
        arrivals: bytes | None = None,
    ) -> None:
        super().__init__(parent)
        #: What the level's Layer 2 is where no Layer 2 section is offered
        #: -- a cartridge opened without a project -- since the height
        #: budget still turns on it (:meth:`_layer2_background`). A
        #: background unless the caller says otherwise, which is what the
        #: stock game's levels mostly are.
        self._layer2_background_given = layer2_background
        #: How many screens the level's objects reach on each layer --
        #: :meth:`~shiny_mushroom.edit.Level.screens_placed` -- which a
        #: height has to leave room for; see :meth:`accept`. Zero from a
        #: caller with no level in hand, and then no height is refused.
        self._placed = placed
        #: The two records as edited, and as they came in: a section is
        #: offered for a record the caller handed over, and hands back only
        #: what moved. Frozen records, so an edit is a replacement.
        self._records: dict[str, object] = {}
        self._given: dict[str, bytes] = {}
        self._record_widgets: dict[tuple[str, str], tuple[Field, QWidget]] = {}
        if secondary is not None:
            self._given[ENTRANCE_KEY] = bytes(secondary)
            self._records[ENTRANCE_KEY] = SecondaryHeader(bytes(secondary))
        if lunar_magic is not None:
            self._given[LUNAR_MAGIC_KEY] = bytes(lunar_magic)
            self._records[LUNAR_MAGIC_KEY] = LunarMagicSettings(bytes(lunar_magic))
        if arrivals is not None:
            self._given[ARRIVALS_KEY] = bytes(arrivals)
            self._records[ARRIVALS_KEY] = LevelArrivals(bytes(arrivals))
        if layer3 is not None:
            self._given[LAYER3_KEY] = bytes(layer3)
            self._records[LAYER3_KEY] = Layer3Settings(bytes(layer3))
        if extended_header is not None:
            self._given[EXTENDED_KEY] = bytes(extended_header)
            self._records[EXTENDED_KEY] = ExtendedHeader(bytes(extended_header))
        if dimensions is not None:
            self._given[DIMENSIONS_KEY] = bytes(dimensions)
            self._records[DIMENSIONS_KEY] = Dimensions(bytes(dimensions))
        if sprite_header is not None:
            self._given[SPRITE_HEADER_KEY] = bytes([sprite_header])
            self._records[SPRITE_HEADER_KEY] = SpriteHeader(bytes([sprite_header]))
        self._sprite_list = sprite_list
        self.setWindowTitle(TITLE)
        #: The five bytes as edited, a frozen record like the sections'. What
        #: this project's eight music settings are called goes into its
        #: fields: the shipped names are a table Project > Audio can change,
        #: so a project's own are asked for and the shipped ones are the
        #: fallback for a window with no project --
        #: :func:`~shiny_mushroom.music_tables.setting_names`.
        self._record = Header(bytes(header))
        self._fields: dict[str, BitField] = {
            found.key: found for found in header_fields(tracks)
        }
        self._editors: dict[str, tuple[Field, QWidget]] = {}
        self._layer2 = layer2
        self._layer2_pick: QComboBox | None = None
        #: :meth:`~shiny_mushroom.project.Project.layer2_gap` bound to this
        #: level, asked of the pair in hand. Left out -- by a test standing
        #: the form up on its own, or by a dialog with no Layer 2 subsection
        #: -- the check is not made here and the save still refuses.
        self._gap = gap
        self._gap_note: QLabel | None = None
        #: What a palette field's setting looks like, asked of the window --
        #: which is where the palette file and the build's symbols are. Absent
        #: without a project, and then no preview is drawn at all.
        self._colours = colours
        #: The canvas behind the dialog, told the edited header on every
        #: change -- :meth:`~shiny_mushroom.ui.main_window.MainWindow.preview_header`,
        #: which shows the part of it a repaint can answer for. Absent in a
        #: test standing the form up on its own, and then nothing is shown.
        self._preview = preview

        self._previews: dict[str, SwatchGrid] = {}

        form = QFormLayout()
        for field in self._fields.values():
            editor = field_widget(field, self._record, self._header_edited)
            editor.setToolTip(f"{wrap_tip(field.hint)}\n\n{_position(field)}")
            self._editors[field.key] = (field, editor)
            label = QLabel(f"{field.label}:")
            label.setToolTip(editor.toolTip())
            form.addRow(label, self._with_preview(field.key, editor))

        # Monospace, because the point of the readout is that the five bytes
        # line up with the same five in a hex editor -- which is also what makes
        # it worth being able to drag out of.
        self._bytes = selectable_label(font=QFont("monospace"))
        form.addRow(f"{BYTES_LABEL}:", self._bytes)

        note = QLabel(SCOPE_NOTE)
        note.setWordWrap(True)

        buttons = ok_cancel(self)

        page = QVBoxLayout()
        page.setContentsMargins(0, 0, 0, 0)
        page.addLayout(form)
        page.addWidget(note)
        if layer2 is not None:
            self._build_layer2(page, layer2)
        if DIMENSIONS_KEY in self._records:
            self._build_record(
                page,
                DIMENSIONS_KEY,
                DIMENSIONS_TITLE,
                DIMENSIONS_NOTE,
                list(dimensions_fields()),
            )
        if SPRITE_HEADER_KEY in self._records:
            self._build_record(
                page,
                SPRITE_HEADER_KEY,
                SPRITE_HEADER_TITLE,
                SPRITE_HEADER_NOTE,
                list(sprite_header_fields(self._sprite_list)),
            )
        if ENTRANCE_KEY in self._records:
            self._build_record(
                page,
                ENTRANCE_KEY,
                ENTRANCE_TITLE,
                ENTRANCE_NOTE,
                list(secondary_fields(lunar_magic=LUNAR_MAGIC_KEY in self._records)),
            )
        if ARRIVALS_KEY in self._records:
            # One record, two sections: the level's main row and its midway
            # row of the arrival table.
            self._build_record(
                page,
                ARRIVALS_KEY,
                MAIN_ENTRANCE_TITLE,
                MAIN_ENTRANCE_NOTE,
                list(main_fields()),
            )
            self._build_record(
                page,
                ARRIVALS_KEY,
                MIDWAY_ENTRANCE_TITLE,
                MIDWAY_ENTRANCE_NOTE,
                list(midway_fields()),
            )
        if LUNAR_MAGIC_KEY in self._records:
            self._build_record(
                page,
                LUNAR_MAGIC_KEY,
                LUNAR_MAGIC_TITLE,
                LUNAR_MAGIC_NOTE,
                list(lunar_magic_fields()),
            )
        if LAYER3_KEY in self._records:
            self._build_record(
                page,
                LAYER3_KEY,
                LAYER3_TITLE,
                LAYER3_NOTE,
                list(layer3_fields()),
            )
        if EXTENDED_KEY in self._records:
            self._build_record(
                page,
                EXTENDED_KEY,
                EXTENDED_TITLE,
                EXTENDED_NOTE,
                list(extended_header_fields()),
            )
        page.addStretch(1)

        # **The fields scroll, and the buttons do not.** Thirteen rows, a
        # wrapped scope note and the Layer 2 subsection under it come to more
        # than a short screen has room for, and the level mode's own note
        # appears and disappears under them -- so what does not fit is reached
        # by scrolling rather than by squeezing every row above it. OK and
        # Cancel stay outside the area, because a dialog whose accept can
        # scroll out of sight is a dialog with no way out.
        body = QWidget()
        body.setLayout(page)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setWidget(body)
        self._scroll = scroll

        layout = QVBoxLayout(self)
        layout.addWidget(scroll, 1)
        layout.addWidget(buttons)
        self._ok = buttons.button(QDialogButtonBox.StandardButton.Ok)

        self._show_bytes()
        self._weigh_the_pair()
        self.resize(self._opening_size(body, buttons))

    def _opening_size(self, body: QWidget, buttons: QWidget) -> QSize:
        """Big enough for every field, and no bigger than the screen.

        A scroll area asks for very little, so the size is taken from what is
        *inside* it: left to its own hint the dialog would open a few rows tall
        with every field to be scrolled to. Clamped to the screen at the other
        end, which is the case the area is here for -- past that the rows would
        be off the bottom edge rather than one scroll away.
        """
        layout = self.layout()
        margins = layout.contentsMargins()
        wanted = QSize(
            body.sizeHint().width() + margins.left() + margins.right(),
            body.sizeHint().height()
            + margins.top()
            + margins.bottom()
            + layout.spacing()
            + buttons.sizeHint().height(),
        )
        screen = self.screen() or QApplication.primaryScreen()
        if screen is None:
            return wanted
        room = screen.availableGeometry()
        height = min(wanted.height(), int(room.height() * SCREEN_SHARE))
        width = wanted.width()
        if height < wanted.height():
            # Held to the screen, so the scroll bar is there and takes its
            # width out of the fields -- which would put a horizontal bar under
            # them for the sake of a dozen pixels.
            width += self.style().pixelMetric(
                QStyle.PixelMetric.PM_ScrollBarExtent, None, self
            )
        return QSize(min(width, int(room.width() * SCREEN_SHARE)), height)

    # -- what is being edited -----------------------------------------------

    @property
    def header(self) -> bytes:
        """The edited header. Equal to the one passed in until something moves."""
        return self._record.data

    @property
    def layer2(self) -> Layer2Entry | None:
        """Where the level's Layer 2 should now point -- ``None`` while the
        pick is where it started, or when the section was never offered, so a
        caller acts only on an actual decision."""
        if self._layer2 is None or self._layer2_pick is None:
            return None
        chosen = self._layer2_pick.currentData()
        return None if chosen == self._layer2.current else chosen

    def set_field(self, key: str, value: int) -> None:
        """Set one header field by name, as an edit from its widget would --
        by the value meant, so an offset field takes its count and not its
        stored row."""
        self._header_edited(key, value)

    def set_layer2(self, entry: Layer2Entry) -> None:
        """Pick a Layer 2 entry, driving the widget as :meth:`set_field` does."""
        if self._layer2_pick is not None:
            self._layer2_pick.setCurrentIndex(self._offered(entry))

    def _offered(self, entry: Layer2Entry) -> int:
        """Which row of the dropdown is ``entry``, or ``-1``.

        Asked of the choices rather than of ``QComboBox.findData``, which
        compares a Python payload by **identity**: every entry the window hands
        in is read from its own parse of the pointer table, so it is never the
        same object as the equal one in the list, and the dropdown came up
        blank on a level whose pointer it was showing.
        """
        if self._layer2 is None:
            return -1
        return next(
            (row for row, held in enumerate(self._layer2.choices) if held == entry),
            -1,
        )

    # -- construction --------------------------------------------------------

    def _build_layer2(self, layout: QVBoxLayout, options: Layer2Options) -> None:
        """The Layer 2 subsection: a rule, a caption, one dropdown, its note.

        Visibly a different compartment from the header fields above it,
        because it *is* one -- see the module docstring for the scope split
        the separation is stating.
        """
        layout.addWidget(section_heading(LAYER2_TITLE))

        pick = ChoiceBox()
        for entry in options.choices:
            pick.addItem(entry.describe(), entry)
        pick.setCurrentIndex(self._offered(options.current))
        pick.setToolTip(wrap_tip(LAYER2_NOTE))
        pick.currentIndexChanged.connect(self._weigh_the_pair)
        # The pick is the other half of the height budget: an object stream
        # behind Layer 1 leaves it sixteen screens whatever the height.
        pick.currentIndexChanged.connect(self._hold_screens_to_the_height)
        self._layer2_pick = pick
        form = QFormLayout()
        label = QLabel("Layer 2 data:")
        label.setToolTip(wrap_tip(LAYER2_NOTE))
        form.addRow(label, pick)
        layout.addLayout(form)

        note = QLabel(LAYER2_NOTE)
        note.setWordWrap(True)
        layout.addWidget(note)

        self._gap_note = QLabel()
        self._gap_note.setWordWrap(True)
        self._gap_note.hide()
        layout.addWidget(self._gap_note)

    def _build_record(
        self,
        layout: QVBoxLayout,
        key: str,
        title: str,
        note_text: str,
        fields: list[Field],
    ) -> None:
        """A record section: a rule, a caption, one row per field, a note.

        The same compartment the Layer 2 subsection is -- a different
        document than the five bytes, said so by the caption and the note --
        and the same widgets the properties panel edits a record with, so a
        secondary-header field reads and commits here exactly as it does
        there. An edit replaces the frozen record and refills the section's
        widgets from it; nothing reaches the level until accept.
        """
        layout.addWidget(section_heading(title))
        form = QFormLayout()
        record = self._records[key]
        for found in fields:
            widget = field_widget(
                found,
                record,
                lambda field_key, value, section=key: self._record_edited(
                    section, field_key, value
                ),
            )
            widget.setToolTip(wrap_tip(found.hint))
            self._record_widgets[(key, found.key)] = (found, widget)
            label = QLabel(f"{found.label}:")
            label.setToolTip(wrap_tip(found.hint))
            form.addRow(label, widget)
        layout.addLayout(form)
        note = QLabel(note_text)
        note.setWordWrap(True)
        layout.addWidget(note)

    def _record_edited(self, section: str, key: str, value: int) -> None:
        """A record section's row committed: the new record, and every row
        of the section refilled from it, since a field can read bits another
        field's write moved."""
        found, _ = self._record_widgets[(section, key)]
        record = self._records[section]
        edited = found.applied(record, value)
        if edited is record:
            return
        self._records[section] = edited
        if section == DIMENSIONS_KEY:
            self._hold_screens_to_the_height()
        for (held_section, field_key), (field, _) in self._record_widgets.items():
            if held_section == section:
                refill_field(
                    self._record_widgets, (held_section, field_key), field, edited
                )

    def _hold_screens_to_the_height(self) -> None:
        """Keep the header's screen count to what the tile buffer holds at
        the level's height: a screen past that would be written past the
        buffer's end. Only a horizontal mode the dimensions apply to is
        bounded here -- a vertical level's bound is the loader's own -- and
        the Layer 2 kind decides whether Layer 1 has the whole buffer or its
        first sixteen screens."""
        if DIMENSIONS_KEY not in self._records:
            return
        mode = field_value(self.header, "level_mode")
        if not dimensions_apply(mode):
            return
        rows = self._records[DIMENSIONS_KEY].rows
        budget = horizontal_screens(rows, self._layer2_background())
        if field_value(self.header, "screens") > budget:
            self.set_field("screens", budget)

    def _layer2_background(self) -> bool:
        """Whether the level's Layer 2, as picked, is a background tilemap
        rather than objects -- the caller's word for it where no Layer 2
        section was offered."""
        if self._layer2 is None:
            return self._layer2_background_given
        chosen = (
            self._layer2_pick.currentData()
            if self._layer2_pick is not None
            else self._layer2.current
        )
        return bool(chosen.background)

    def _height_refusal(self) -> str | None:
        """Why the height as picked cannot be accepted, or ``None``.

        The screen count above is *held* to the height, but the objects
        already on the screens past it are not moved by a header edit, and
        the cartridge would write every one of them past the tile buffer's
        end -- the loader's pointer wraps into low RAM, over the stack. So a
        height with no room for the level's objects is refused, naming the
        screen to clear, rather than accepted and crashed on.
        """
        if DIMENSIONS_KEY not in self._records:
            return None
        if not dimensions_apply(field_value(self.header, "level_mode")):
            return None
        record = self._records[DIMENSIONS_KEY]
        background = self._layer2_background()
        layer1, layer2 = self._placed
        fits = horizontal_screens(record.rows, background)
        if layer1 > fits:
            return (
                f"At {record.rows} rows the tile buffer has room for {fits} "
                f"screens, and this level places objects up to screen "
                f"${layer1 - 1:02X}. An object past the last screen that fits "
                "is written past the buffer's end, into work RAM. Pick a "
                "shorter height, or remove those objects first."
            )
        fits = 0 if background else layer2_screens(record.value)
        if not background and layer2 > fits:
            return (
                f"At {record.rows} rows the tile buffer has room for {fits} "
                f"screens of Layer 2 objects behind Layer 1's sixteen, and "
                f"this level's Layer 2 places objects up to screen "
                f"${layer2 - 1:02X}. Pick a shorter height, or remove those "
                "objects first."
            )
        return None

    def accept(self) -> None:  # noqa: D102 -- QDialog's
        refused = self._height_refusal()
        if refused is not None:
            warn(self, refused, title="Level dimensions")
            return
        super().accept()

    def set_record_field(self, section: str, key: str, value: int) -> None:
        """Set one record section's field by name, as an edit would."""
        self._record_edited(section, key, value)

    def _record_bytes(self, section: str) -> bytes | None:
        """A section's bytes if it was offered and moved, else ``None``."""
        if section not in self._records:
            return None
        held = self._records[section].data
        return None if held == self._given[section] else held

    @property
    def secondary(self) -> bytes | None:
        """The edited secondary header, or ``None`` while it is as given."""
        return self._record_bytes(ENTRANCE_KEY)

    @property
    def lunar_magic(self) -> bytes | None:
        """The edited Lunar Magic settings, or ``None`` while as given."""
        return self._record_bytes(LUNAR_MAGIC_KEY)

    @property
    def arrivals(self) -> bytes | None:
        """The edited main and midway rows, or ``None`` while as given."""
        return self._record_bytes(ARRIVALS_KEY)

    @property
    def layer3(self) -> bytes | None:
        """The edited Layer 3 settings, or ``None`` while as given."""
        return self._record_bytes(LAYER3_KEY)

    @property
    def dimensions(self) -> bytes | None:
        """The edited dimensions byte, or ``None`` while as given."""
        return self._record_bytes(DIMENSIONS_KEY)

    @property
    def sprite_header(self) -> int | None:
        """The edited sprite header, or ``None`` while as given."""
        if SPRITE_HEADER_KEY not in self._records:
            return None
        edited = self._records[SPRITE_HEADER_KEY].value
        return None if edited == self._given[SPRITE_HEADER_KEY][0] else edited

    @property
    def extended_header(self) -> bytes | None:
        """The edited music and time limit, or ``None`` while as given."""
        return self._record_bytes(EXTENDED_KEY)

    def _header_edited(self, key: str, value: int) -> None:
        """A header row committed: the new record, and the row refilled from
        it -- the widget shows what the record says, however the value
        arrived, and a value already there is no edit at all."""
        found = self._fields[key]
        edited = found.applied(self._record, value)
        if edited is self._record:
            return
        self._record = edited
        refill_field(self._editors, key, found, edited)
        self._show_bytes()
        self._show_preview(key)
        if key == "level_mode":
            self._hold_screens_to_the_height()
        # Every field, not only the ones the canvas can answer for: which those
        # are is the window's to know, and it is the cheap comparison there.
        if self._preview is not None:
            self._preview(self.header)
        # The level mode is the header's half of the pair below; no other
        # field can put the dialog in or out of that state.
        if key == "level_mode":
            self._weigh_the_pair()

    def _weigh_the_pair(self) -> None:
        """Say whether the header and the Layer 2 entry in hand would load,
        and hold OK shut while they would not.

        Both halves as they stand in the dialog, not as the project holds
        them: a level mode moved out of the way here is the fix, and refusing
        it for the mode still in the container would be refusing the answer.
        """
        gap = None
        if self._gap is not None and self._layer2_pick is not None:
            gap = self._gap(self.header, self._layer2_pick.currentData())
        self._ok.setEnabled(gap is None)
        if self._gap_note is None:
            return
        self._gap_note.setText("" if gap is None else gap.refusing_a_repoint)
        self._gap_note.setVisible(gap is not None)

    def _show_bytes(self) -> None:
        self._bytes.setText(hexbytes(self.header))

    # -- the colours a setting stands for -------------------------------------

    def _with_preview(self, key: str, editor: QWidget) -> QWidget:
        """``editor``, with the colours its setting selects beside it.

        A number is not a palette. Which of eight background sets a level loads
        is a decision about what it *looks* like, and picking it by number and
        finding out afterwards is a round trip through a level load.
        """
        if self._colours is None or key not in PREVIEW_FIELDS:
            return editor
        preview = SwatchGrid(PREVIEW_FIELDS[key], cell=PREVIEW_CELL)
        preview.setEnabled(False)
        preview.setToolTip(wrap_tip(PREVIEW_TIP))
        self._previews[key] = preview
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(editor)
        row.addWidget(preview)
        row.addStretch(1)
        holder = QWidget()
        holder.setLayout(row)
        self._show_preview(key)
        return holder

    def _show_preview(self, key: str) -> None:
        preview = self._previews.get(key)
        if preview is None or self._colours is None:
            return
        found = self._colours(key, field_value(self.header, key))
        # No offsets: these are a picture of the setting, not somewhere to
        # edit. See :data:`PREVIEW_TIP`.
        preview.set_swatches([Swatch(colour) for colour in found])

    # -- opening it ----------------------------------------------------------

    @classmethod
    def edit(
        cls,
        parent: QWidget | None,
        header: bytes,
        layer2: Layer2Options | None = None,
        colours: Callable[[str, int], Sequence[int]] | None = None,
        gap: Callable[[bytes, Layer2Entry], Layer2Gap | None] | None = None,
        preview: Callable[[bytes | None], None] | None = None,
        tracks: Sequence[str] | None = None,
        secondary: bytes | None = None,
        lunar_magic: bytes | None = None,
        layer3: bytes | None = None,
        extended_header: bytes | None = None,
        dimensions: bytes | None = None,
        sprite_header: int | None = None,
        sprite_list: bool = False,
        placed: tuple[int, int] = (0, 0),
        layer2_background: bool = True,
        arrivals: bytes | None = None,
    ) -> HeaderEdit | None:
        """Show the dialog; return what was decided, or ``None`` if cancelled.

        One entry point rather than a build-exec-read dance at the call site,
        so that "cancel changes nothing" is a property of this method instead
        of something every caller has to remember. The result carries the
        edited header and, for each other section, what moved or ``None``,
        which for most accepts is all of them.
        """
        dialog = cls(
            header,
            parent,
            layer2=layer2,
            colours=colours,
            gap=gap,
            preview=preview,
            tracks=tracks,
            secondary=secondary,
            layer3=layer3,
            lunar_magic=lunar_magic,
            extended_header=extended_header,
            dimensions=dimensions,
            sprite_header=sprite_header,
            sprite_list=sprite_list,
            placed=placed,
            layer2_background=layer2_background,
            arrivals=arrivals,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        return HeaderEdit(
            dialog.header,
            dialog.layer2,
            dialog.secondary,
            dialog.lunar_magic,
            dialog.layer3,
            dialog.extended_header,
            dialog.dimensions,
            dialog.sprite_header,
            dialog.arrivals,
        )


def _position(field: BitField) -> str:
    """Where the field lives, for the tooltip: byte and bits."""
    high = field.shift + field.bits - 1
    bits = f"bit {field.shift}" if field.bits == 1 else f"bits {high}-{field.shift}"
    return f"Header byte {field.byte}, {bits}."
