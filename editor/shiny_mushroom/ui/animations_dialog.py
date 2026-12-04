"""The Animations dialog: a table of level animations -- a level's own, or the
project's global table and a level's settings -- as a list of slots and the
slot in hand.

**The shape the level's other per-level records take.** Like the Level
Graphics dialog it is opened over the document's record, edits a draft, and
hands the draft back on OK as one undo step of the window's history (the
global table's OK writes the project file, as Secondary Entrances writes its
tables); inside it, every edit is a step of its own undo history, so Ctrl+Z
walks the draft back. A list of up to 32 slots each with frames is a master
and a detail, not a grid -- a row of the Tables window holds bytes, and a
slot holds a list -- so the slots are a list on the left and the slot in
hand is edited on the right: what it animates and where, its trigger, its
frames.

Every word is :mod:`shiny_mushroom.animation_words`', and every problem the
build's (:func:`smw_tools.level_animations.check`), said as it is made. The
meter is the heaviest frame against the VBlank's budget. A tile frame is
picked by pointing at a graphics file's sheet (:class:`FramePicker`), a
colour with the colour dialog the palettes use; the slot in hand plays in
the corner as it would on the cartridge.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from PySide6.QtCore import QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QImage,
    QKeySequence,
    QMouseEvent,
    QPainter,
    QPen,
    QPixmap,
    QShortcut,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from shiny_mushroom import animation_editing as edits
from shiny_mushroom import animation_words as words
from shiny_mushroom.graphics import raster
from shiny_mushroom.palettes import snes_color
from shiny_mushroom.ui.properties import HexSpinBox
from shiny_mushroom.ui.render import raster_to_image
from smw_tools import graphics as codec
from smw_tools.level_animations import (
    Animation,
    Frame,
    Kind,
    Setting,
    Slot,
)

TITLE = "Animations"

#: Each settings bit, as the global dialog's check boxes say it.
SETTING_WORDS = (
    (Setting.NO_STOCK_PALETTE, "The game's flashing colour ($64) off"),
    (Setting.NO_STOCK_TILES, "The game's own tile animations (coins, ? blocks) off"),
    (Setting.NO_LEVEL, "This level's own animations off"),
    (Setting.NO_GLOBAL, "The global animations off in this level"),
)

#: How big the sheet and the slot's preview are drawn.
SHEET_ZOOM = 2
PREVIEW_ZOOM = 4


@dataclass(frozen=True)
class Sources:
    """What the dialog reads beside the table: the graphics files a frame
    can name (number -> name), the bytes of each as frames read it, the
    capture's CGRAM to draw them in, and whether the level is compact."""

    files: Mapping[int, str]
    file_bytes: Callable[[int], bytes | None]
    cgram: bytes
    compact: bool
    #: The other table the level runs beside this one, for the meter.
    beside: Animation | None = None
    #: A Lunar Magic table not yet converted, and what converts it.
    unconverted: bool = False
    convert: Callable[[], Animation | None] | None = None


def _hex(n: int, width: int = 2) -> str:
    return f"${n:0{width}X}"


def _sheet(data: bytes, two_bpp: bool, cgram: bytes, row: int) -> QImage:
    fmt = codec.TileFormat.PLANAR_2BPP if two_bpp else codec.TileFormat.PLANAR_4BPP
    size = fmt.tile_bytes
    data = data[: len(data) - len(data) % size]
    tiles = codec.decode_tiles(fmt, data) if data else []
    width = 4 if two_bpp else 16
    colours = [
        snes_color(
            int.from_bytes(
                cgram[2 * (row * width + n) : 2 * (row * width + n) + 2], "little"
            )
        )
        for n in range(width)
    ]
    return raster_to_image(raster(tiles, colours))


class SheetPicture(QLabel):
    """A file's sheet, sixteen tiles to a row, with a run of tiles marked;
    a click says which tile it landed on."""

    clicked = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._image = QImage()
        self._marked: tuple[int, int] = (0, 0)
        self.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)

    def set_sheet(self, image: QImage, first: int, count: int) -> None:
        self._image, self._marked = image, (first, count)
        self._draw()

    def _draw(self) -> None:
        if self._image.isNull():
            self.clear()
            return
        z = SHEET_ZOOM
        picture = QPixmap.fromImage(
            self._image.scaled(self._image.width() * z, self._image.height() * z)
        )
        painter = QPainter(picture)
        painter.setPen(QPen(QColor(255, 255, 0), 2))
        first, count = self._marked
        for n in range(first, first + count):
            x, y = (n % 16) * 8 * z, (n // 16) * 8 * z
            painter.drawRect(x, y, 8 * z - 1, 8 * z - 1)
        painter.end()
        self.setPixmap(picture)
        self.setFixedSize(picture.size())

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt override
        at: QPoint = event.position().toPoint()
        z = SHEET_ZOOM * 8
        self.clicked.emit((at.y() // z) * 16 + at.x() // z)


class FramePicker(QDialog):
    """A tile frame picked by pointing: a graphics file's sheet, drawn in a
    palette row of the level's, with the frame's run of tiles marked; a click
    moves the run, kept inside the file."""

    def __init__(
        self, slot: Slot, frame: Frame, sources: Sources, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Pick a Frame")
        self._slot, self._sources = slot, sources
        self._two = slot.type.number == 0x0F
        self._count = words.tile_count(slot.type)
        form = QFormLayout()
        self._file = QComboBox()
        for number, name in sorted(sources.files.items()):
            self._file.addItem(f"{name}", number)
        at = self._file.findData(frame.file)
        self._file.setCurrentIndex(max(0, at))
        self._row = QSpinBox()
        self._row.setRange(0, 63 if self._two else 15)
        self._row.setValue(1 if self._two else 4)
        self._row.setToolTip("The level's palette row the sheet is drawn in")
        form.addRow("Graphics file", self._file)
        form.addRow("Drawn in palette row", self._row)
        self._sheet = SheetPicture()
        self._sheet.clicked.connect(self._point)
        scroll = QScrollArea()
        scroll.setWidget(self._sheet)
        scroll.setMinimumSize(16 * 8 * SHEET_ZOOM + 24, 320)
        self._said = QLabel()
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(scroll, 1)
        layout.addWidget(self._said)
        layout.addWidget(buttons)
        self._tile = edits.frame_tile(slot, frame) if not frame.is_empty else 0
        self._file.currentIndexChanged.connect(lambda _i: self._show())
        self._row.valueChanged.connect(lambda _v: self._show())
        self._show()

    @property
    def frame(self) -> Frame:
        return edits.tile_frame(self._slot, self._file.currentData(), self._tile)

    def _tiles_in_file(self) -> int:
        data = self._sources.file_bytes(self._file.currentData()) or b""
        return len(data) // (16 if self._two else 32)

    def point(self, tile: int) -> None:
        """Start the frame at ``tile``, kept inside the file."""
        self._point(tile)

    def _point(self, tile: int) -> None:
        self._tile = max(0, min(tile, self._tiles_in_file() - self._count))
        self._show()

    def _show(self) -> None:
        data = self._sources.file_bytes(self._file.currentData()) or b""
        self._sheet.set_sheet(
            _sheet(data, self._two, self._sources.cgram, self._row.value()),
            self._tile, self._count,
        )  # fmt: skip
        self._said.setText(
            f"Tiles {_hex(self._tile, 3)}-{_hex(self._tile + self._count - 1, 3)} "
            f"of {self._file.currentText()}: {self._count} tile"
            f"{'s' if self._count != 1 else ''}, as the frame uploads them"
        )


class AnimationsDialog(QDialog):
    """One table of animations, edited as a draft with its own undo."""

    def __init__(
        self,
        title: str,
        table: Animation,
        sources: Sources,
        parent: QWidget | None = None,
        *,
        level: int | None = None,
        setting: int | None = None,
        other: str = "",
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self._sources = sources
        self._history: list[tuple[Animation, int]] = [(table, setting or 0)]
        self._at = 0
        self._number: int | None = None
        self._quiet = False
        self._tick = 0

        layout = QVBoxLayout(self)
        intro = QLabel(other)
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self._unconverted = QWidget()
        row = QHBoxLayout(self._unconverted)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(
            QLabel(
                "This level's file holds Lunar Magic's animations, not converted: "
                "the build animates nothing from them."
            ),
            1,
        )
        convert = QPushButton("&Convert")
        convert.clicked.connect(self._convert)
        row.addWidget(convert)
        self._unconverted.setVisible(sources.unconverted)
        layout.addWidget(self._unconverted)

        split = QSplitter()
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        self._slots = QTableWidget(0, 4)
        self._slots.setHorizontalHeaderLabels(["Slot", "Animates", "Trigger", "Frames"])
        self._slots.verticalHeader().setVisible(False)
        self._slots.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._slots.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._slots.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        header = self._slots.horizontalHeader()
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for column in (0, 2, 3):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        self._slots.itemSelectionChanged.connect(self._picked)
        lv.addWidget(self._slots, 1)
        buttons = QHBoxLayout()
        for text, slot in (
            ("&Add", self._add_slot),
            ("D&uplicate", self._duplicate_slot),
            ("&Remove", self._remove_slot),
            ("Earlier", lambda: self._move_slot(-1)),
            ("Later", lambda: self._move_slot(1)),
        ):
            button = QPushButton(text)
            button.clicked.connect(slot)
            buttons.addWidget(button)
        lv.addLayout(buttons)
        split.addWidget(left)

        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        form = self._form = QFormLayout()
        self._type = QComboBox()
        for n in words.TYPE_NUMBERS:
            self._type.addItem(
                f"{words.type_words(n)}  ({words.lunar_magic_type(n)})", n
            )
        self._type.currentIndexChanged.connect(self._typed)
        form.addRow("Animates", self._type)
        self._trigger = QComboBox()
        for n in words.TRIGGERS:
            self._trigger.addItem(
                f"{words.trigger_words(n)}  ({words.lunar_magic_trigger(n)})", n
            )
        self._trigger.currentIndexChanged.connect(self._triggered)
        form.addRow("Trigger", self._trigger)
        self._place = QComboBox()
        self._place.currentIndexChanged.connect(self._placed)
        self._tile = HexSpinBox(3)
        self._tile.valueChanged.connect(self._placed)
        where = QHBoxLayout()
        where.addWidget(self._place)
        where.addWidget(QLabel("tile"))
        where.addWidget(self._tile)
        self._where_tiles = QWidget()
        self._where_tiles.setLayout(where)
        where.setContentsMargins(0, 0, 0, 0)
        form.addRow("Into", self._where_tiles)
        self._palette_row = QSpinBox()
        self._palette_row.setRange(0, 15)
        self._column = QSpinBox()
        self._column.setRange(0, 15)
        self._colours = QSpinBox()
        self._colours.setRange(1, 128)
        for box in (self._palette_row, self._column, self._colours):
            box.valueChanged.connect(self._coloured)
        colours = QHBoxLayout()
        colours.setContentsMargins(0, 0, 0, 0)
        colours.addWidget(QLabel("row"))
        colours.addWidget(self._palette_row)
        colours.addWidget(QLabel("column"))
        colours.addWidget(self._column)
        colours.addWidget(QLabel("colours"))
        colours.addWidget(self._colours)
        self._where_colours = QWidget()
        self._where_colours.setLayout(colours)
        form.addRow("Colours from", self._where_colours)
        self._count = QSpinBox()
        self._count.setRange(1, 256)
        self._count.valueChanged.connect(self._counted)
        self._count_label = QLabel("Frames")
        form.addRow(self._count_label, self._count)
        rv.addLayout(form)

        self._frames_box = QGroupBox("Frames")
        frames = QHBoxLayout(self._frames_box)
        self._lists: list[QListWidget] = []
        self._list_labels: list[QLabel] = []
        for _n in range(2):
            column = QVBoxLayout()
            label = QLabel()
            listing = QListWidget()
            listing.itemDoubleClicked.connect(lambda _i, k=_n: self._pick_frame(k))
            column.addWidget(label)
            column.addWidget(listing, 1)
            frames.addLayout(column)
            self._lists.append(listing)
            self._list_labels.append(label)
        fbuttons = QVBoxLayout()
        for text, slot in (
            ("&Pick...", lambda: self._pick_frame(self._focused_list())),
            ("Add frame", self._add_frame),
            ("Remove frame", self._remove_frame),
            ("Up", lambda: self._move_frame(-1)),
            ("Down", lambda: self._move_frame(1)),
        ):
            button = QPushButton(text)
            button.clicked.connect(slot)
            fbuttons.addWidget(button)
        fbuttons.addStretch(1)
        frames.addLayout(fbuttons)
        rv.addWidget(self._frames_box, 1)

        self._preview = QLabel()
        self._preview.setMinimumSize(QSize(160, 72))
        self._preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._preview.setToolTip("The slot in hand, playing as the cartridge plays it")
        rv.addWidget(self._preview)
        split.addWidget(right)
        split.setStretchFactor(1, 1)
        layout.addWidget(split, 1)

        self._settings: dict[int, QCheckBox] = {}
        if setting is not None:
            box = QGroupBox(
                f"Level {level:03X}'s settings" if level is not None else "Settings"
            )
            sv = QVBoxLayout(box)
            for bit, text in SETTING_WORDS:
                check = QCheckBox(text)
                check.toggled.connect(self._set_setting)
                sv.addWidget(check)
                self._settings[int(bit)] = check
            layout.addWidget(box)

        self._meter = QProgressBar()
        self._meter.setTextVisible(True)
        layout.addWidget(self._meter)
        self._meter_words = QLabel()
        self._meter_words.setWordWrap(True)
        layout.addWidget(self._meter_words)
        self._problems = QLabel()
        self._problems.setWordWrap(True)
        layout.addWidget(self._problems)

        bottom = QHBoxLayout()
        self._undo = QPushButton("Undo")
        self._undo.clicked.connect(self.undo)
        self._redo = QPushButton("Redo")
        self._redo.clicked.connect(self.redo)
        bottom.addWidget(self._undo)
        bottom.addWidget(self._redo)
        bottom.addStretch(1)
        ok = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        ok.accepted.connect(self.accept)
        ok.rejected.connect(self.reject)
        bottom.addWidget(ok)
        layout.addLayout(bottom)
        QShortcut(QKeySequence.StandardKey.Undo, self, self.undo)
        QShortcut(QKeySequence.StandardKey.Redo, self, self.redo)

        self._player = QTimer(self)
        self._player.setInterval(1000 // 60 * 8)
        self._player.timeout.connect(self._play)
        self._player.start()
        self.resize(1100, 760)
        self._show(select=table.slots[0].number if table.slots else None)

    # -- the draft ---------------------------------------------------------------

    @property
    def table(self) -> Animation:
        return self._history[self._at][0]

    @property
    def setting(self) -> int:
        return self._history[self._at][1]

    def _apply(
        self, table: Animation, select: int | None = None, setting: int | None = None
    ) -> None:
        state = (table, self.setting if setting is None else setting)
        if state == self._history[self._at]:
            return
        del self._history[self._at + 1 :]
        self._history.append(state)
        self._at += 1
        self._show(self._number if select is None else select)

    def _try(self, make: Callable[[], Animation | tuple[Animation, int]]) -> None:
        if self._quiet:
            return
        try:
            made = make()
        except (edits.EditRefused, ValueError) as error:
            self._problems.setText(str(error))
            return
        if isinstance(made, tuple):
            self._apply(made[0], made[1])
        else:
            self._apply(made)

    def undo(self) -> None:
        if self._at:
            self._at -= 1
            self._show(self._number)

    def redo(self) -> None:
        if self._at + 1 < len(self._history):
            self._at += 1
            self._show(self._number)

    # -- showing it ----------------------------------------------------------------

    def _slot(self) -> Slot | None:
        return None if self._number is None else self.table.slot(self._number)

    def _show(self, select: int | None) -> None:
        self._quiet = True
        table = self.table
        self._slots.setRowCount(len(table.slots))
        row_of = None
        for row, one in enumerate(table.slots):
            for column, text in enumerate(words.describe(one)):
                item = QTableWidgetItem(text)
                item.setData(Qt.ItemDataRole.UserRole, one.number)
                self._slots.setItem(row, column, item)
            if one.number == select:
                row_of = row
        if row_of is None and table.slots:
            row_of, select = 0, table.slots[0].number
        self._number = select if table.slots else None
        if row_of is not None:
            self._slots.selectRow(row_of)
        else:
            self._slots.clearSelection()
        self._show_slot()
        for bit, check in self._settings.items():
            check.setChecked(bool(self.setting & bit))
        self._undo.setEnabled(self._at > 0)
        self._redo.setEnabled(self._at + 1 < len(self._history))
        self._show_checks()
        self._quiet = False

    def _show_slot(self) -> None:
        one = self._slot()
        for widget in (self._type, self._trigger, self._frames_box, self._count):
            widget.setEnabled(one is not None)
        if one is None:
            self._form.setRowVisible(self._where_tiles, False)
            self._form.setRowVisible(self._where_colours, False)
            for listing in self._lists:
                listing.clear()
            return
        self._type.setCurrentIndex(self._type.findData(one.type.number))
        self._trigger.setCurrentIndex(self._trigger.findData(one.trigger.number))
        kind = one.type.kind
        tiles = kind is Kind.TILES
        colours = kind in (Kind.COLOURS, Kind.MIRRORED_COLOURS, Kind.ROTATION)
        self._form.setRowVisible(self._where_tiles, tiles)
        self._form.setRowVisible(self._where_colours, colours)
        if tiles:
            self._place.clear()
            for place in words.places_for(one.type):
                if place.compact_only and not self._sources.compact:
                    label = f"{place.name} (a compact level only)"
                else:
                    label = place.name
                self._place.addItem(label, place.name)
            found = words.place_of(one.type, one.vram_address)
            if found is not None:
                place, tile = found
                self._place.setCurrentIndex(self._place.findData(place.name))
                self._tile.setRange(
                    place.first_tile, place.first_tile + place.tiles - 1
                )
                self._tile.setValue(place.first_tile + tile)
        if colours:
            row, column = words.colour_place(one.colour)
            self._palette_row.setValue(row)
            self._column.setValue(column)
            self._colours.setValue(one.colours)
        rotation = kind is Kind.ROTATION
        self._count_label.setText("Turns every (frames)" if rotation else "Frames")
        self._count.setValue(one.last_frame + 1)
        self._frames_box.setVisible(not rotation)
        lists = edits.frame_lists(one)
        for k, listing in enumerate(self._lists):
            listing.clear()
            shown = k < len(lists)
            listing.setVisible(shown)
            self._list_labels[k].setVisible(shown)
            if not shown:
                continue
            if len(lists) == 2:
                state = words.trigger_words(one.trigger.number)
                self._list_labels[k].setText(
                    f"While {state} does not hold" if k == 0 else f"While {state} holds"
                )
            else:
                self._list_labels[k].setText("In turn")
            for n, frame in enumerate(lists[k]):
                QListWidgetItem(f"{n:3d}  {self._frame_words(one, frame)}", listing)

    def _frame_words(self, slot: Slot, frame: Frame) -> str:
        if frame.is_empty:
            return "nothing"
        if frame.is_value:
            return f"colour {_hex(frame.offset, 4)}"
        name = self._sources.files.get(
            frame.file, f"GFX{frame.file:03X} (not in the project)"
        )
        if slot.type.kind is Kind.TILES:
            return f"{name}, tile {_hex(edits.frame_tile(slot, frame), 3)}"
        return f"{name}, at {_hex(frame.offset, 4)}"

    def _show_checks(self) -> None:
        sizes = {}
        named = {
            frame.file
            for one in self.table.slots
            if one.reads_files
            for frame in one.frames
            if not frame.is_empty
        }
        for number in named:
            data = self._sources.file_bytes(number)
            if data is not None:
                sizes[number] = len(data)
        problems = edits.problems(self.table, sizes, self._sources.compact)
        self._problems.setText(
            "\n".join(f"- {p}" for p in problems)
            if problems
            else "Nothing the build would refuse."
        )
        budget = edits.budget(self.table, self._sources.beside, self._sources.compact)
        self._meter.setRange(0, max(budget.budget, budget.total))
        self._meter.setValue(budget.total)
        self._meter.setFormat(f"{budget.total:,} of {budget.budget:,} bytes a frame")
        self._meter_words.setText(budget.words())

    # -- edits -----------------------------------------------------------------------

    def _picked(self) -> None:
        if self._quiet:
            return
        rows = self._slots.selectionModel().selectedRows()
        if rows:
            item = self._slots.item(rows[0].row(), 0)
            self._number = item.data(Qt.ItemDataRole.UserRole)
            self._quiet = True
            self._show_slot()
            self._quiet = False

    def _add_slot(self) -> None:
        self._try(
            lambda: edits.add_slot(
                self.table, -1 if self._number is None else self._number
            )
        )

    def _duplicate_slot(self) -> None:
        if self._number is not None:
            self._try(lambda: edits.duplicate_slot(self.table, self._number))

    def _remove_slot(self) -> None:
        if self._number is not None:
            self._try(lambda: edits.remove_slot(self.table, self._number))

    def _move_slot(self, step: int) -> None:
        if self._number is not None:
            self._try(lambda: edits.move_slot(self.table, self._number, step))

    def _typed(self) -> None:
        if self._number is not None:
            self._try(
                lambda: edits.with_type(
                    self.table, self._number, self._type.currentData()
                )
            )

    def _triggered(self) -> None:
        if self._number is not None:
            self._try(
                lambda: edits.with_trigger(
                    self.table, self._number, self._trigger.currentData()
                )
            )

    def _placed(self) -> None:
        one = self._slot()
        if one is None or self._quiet or self._place.currentData() is None:
            return
        place = next(
            p for p in words.places_for(one.type) if p.name == self._place.currentData()
        )
        tile = min(max(self._tile.value() - place.first_tile, 0), place.tiles - 1)
        if self.sender() is self._place:
            tile = 0
        self._try(
            lambda: edits.with_tile_place(self.table, one.number, place.name, tile)
        )

    def _coloured(self) -> None:
        if self._number is None:
            return
        first = self._palette_row.value() * 16 + self._column.value()
        count = min(self._colours.value(), 256 - first)
        self._try(lambda: edits.with_colours(self.table, self._number, first, count))

    def _counted(self) -> None:
        if self._number is not None:
            self._try(
                lambda: edits.with_frame_count(
                    self.table, self._number, self._count.value()
                )
            )

    def _focused_list(self) -> int:
        return 1 if self._lists[1].hasFocus() and self._lists[1].isVisible() else 0

    def _frame_index(self, k: int) -> int:
        row = self._lists[k].currentRow()
        return max(row, 0)

    def _add_frame(self) -> None:
        if self._number is not None:
            k = self._focused_list()
            self._try(
                lambda: edits.add_frame(self.table, self._number, self._frame_index(k))
            )

    def _remove_frame(self) -> None:
        if self._number is not None:
            k = self._focused_list()
            self._try(
                lambda: edits.remove_frame(
                    self.table, self._number, self._frame_index(k)
                )
            )

    def _move_frame(self, step: int) -> None:
        if self._number is None:
            return
        k = self._focused_list()
        index = self._frame_index(k)

        def moved() -> Animation:
            table, to = edits.move_frame(self.table, self._number, index, step, k == 1)
            return table

        self._try(moved)

    def _pick_frame(self, k: int) -> None:
        one = self._slot()
        if one is None:
            return
        index = self._frame_index(k)
        frame = edits.frame_lists(one)[k][index]
        if frame.is_value:
            red, green, blue = snes_color(frame.offset)
            chosen = QColorDialog.getColor(
                QColor(red, green, blue), self, "Frame Colour"
            )
            if not chosen.isValid():
                return
            from shiny_mushroom.graphics import snes_value

            value = Frame.value(
                snes_value((chosen.red(), chosen.green(), chosen.blue()))
            )
            self._try(
                lambda: edits.with_frame(self.table, one.number, index, value, k == 1)
            )
            return
        if one.type.kind is not Kind.TILES:
            return
        picker = FramePicker(one, frame, self._sources, self)
        if picker.exec():
            picked = picker.frame
            self._try(
                lambda: edits.with_frame(self.table, one.number, index, picked, k == 1)
            )
        picker.deleteLater()

    def _set_setting(self) -> None:
        if self._quiet:
            return
        value = 0
        for bit, check in self._settings.items():
            if check.isChecked():
                value |= bit
        self._apply(self.table, setting=value)

    def _convert(self) -> None:
        if self._sources.convert is None:
            return
        converted = self._sources.convert()
        if converted is not None:
            self._unconverted.setVisible(False)
            self._apply(converted)

    # -- the slot in hand, playing ---------------------------------------------

    def _play(self) -> None:
        self._tick += 1
        one = self._slot()
        if one is None:
            self._preview.clear()
            return
        kind = one.type.kind
        if kind is Kind.ROTATION:
            colours = [
                int.from_bytes(self._sources.cgram[2 * c : 2 * c + 2], "little")
                for c in range(one.colour, min(one.colour + one.colours, 256))
            ]
            turns = self._tick * 8 // (one.last_frame + 1)
            shift = turns % max(1, len(colours)) * one.type.direction
            colours = colours[-shift:] + colours[:-shift] if shift else colours
            self._preview.setPixmap(self._swatches(colours))
            return
        lists = edits.frame_lists(one)
        if not lists or not lists[0]:
            return
        frame = lists[0][self._tick % len(lists[0])]
        if frame.is_value:
            self._preview.setPixmap(self._swatches([frame.offset]))
            return
        data = self._sources.file_bytes(frame.file)
        if data is None or frame.is_empty:
            self._preview.setText("uploads nothing")
            return
        if kind is Kind.TILES:
            columns, rows = words.shape(one.type)
            per = 16 if one.type.number == 0x0F else 32
            body = data[frame.offset : frame.offset + per * columns * rows]
            fmt = (
                codec.TileFormat.PLANAR_2BPP
                if per == 16
                else codec.TileFormat.PLANAR_4BPP
            )
            tiles = codec.decode_tiles(fmt, body[: len(body) - len(body) % per])
            row = 1 if per == 16 else 4
            width = 4 if per == 16 else 16
            palette = [
                snes_color(
                    int.from_bytes(
                        self._sources.cgram[
                            2 * (row * width + n) : 2 * (row * width + n) + 2
                        ],
                        "little",
                    )
                )
                for n in range(width)
            ]
            image = raster_to_image(raster(tiles, palette, columns=columns))
            self._preview.setPixmap(
                QPixmap.fromImage(
                    image.scaled(
                        image.width() * PREVIEW_ZOOM, image.height() * PREVIEW_ZOOM
                    )
                )
            )
            return
        colours = [
            int.from_bytes(
                data[frame.offset + 2 * n : frame.offset + 2 * n + 2], "little"
            )
            for n in range(one.colours)
        ]
        self._preview.setPixmap(self._swatches(colours))

    def _swatches(self, colours: list[int]) -> QPixmap:
        size = 16
        picture = QPixmap(
            max(1, min(len(colours), 16)) * size, size * max(1, -(-len(colours) // 16))
        )
        painter = QPainter(picture)
        for n, value in enumerate(colours):
            red, green, blue = snes_color(value)
            painter.fillRect(
                (n % 16) * size, (n // 16) * size, size, size, QColor(red, green, blue)
            )
        painter.end()
        return picture
