"""Import from ROM: a Lunar Magic hack's graphics and Map16 brought into the
project in one gesture -- they are one thing to a person, and a hack's levels
need both.

The plans are :mod:`shiny_mushroom.rom_graphics_import`'s and
:mod:`shiny_mushroom.rom_map16_import`'s, read and priced before anything is
written; this dialog shows them, lets the choices they leave open be made --
whether each half comes at all, what a conflict does in each, whether the
stock graphics files and the stock Map16 pages the hack changed come too,
and what each graphics file no level names is brought in as, if anything --
re-plans on each, and hands back the plans to write on Import. The write
itself is the caller's
(:meth:`shiny_mushroom.ui.graphics_dialog.GraphicsDialog.import_rom`), one
operation that lands everything or nothing.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QRadioButton,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from shiny_mushroom import rom_animations_import as animations_model
from shiny_mushroom import rom_graphics_import as model
from shiny_mushroom import rom_map16_import as map16_model
from shiny_mushroom.project import Project, ProjectError
from shiny_mushroom.ui.dialogs import ChoiceBox, warn
from shiny_mushroom.ui.tables import PaddedCells, plain_table, style_note
from smw_tools import graphics as codec

TITLE = "Import from ROM"

#: The two lists' columns.
FILE_COLUMNS = ("File", "Kind", "Format", "Hack's size", "Compiled", "Note")
SKIP_COLUMNS = ("File", "Kind", "Size", "Why")
STOCK_COLUMNS = ("File", "Compiled", "Note")
UNNAMED_COLUMNS = ("File", "Size", "Bring in as")
PAGE_COLUMNS = ("Page", "Tiles", "Kind", "Note")

#: What the stock Map16 choice says under it.
STOCK_MAP16_NOTE = (
    "The hack's levels are drawn and collide with its own pages $00-$01 and "
    "$80-$81, so an imported level is only the hack's with them -- but the "
    "tiles the hack changed change for every level, the stock levels "
    "included."
)

#: An unnamed file's first choice, and the "all" picker's two that are not a
#: kind: every row its own, and every row back to skipped.
SKIP = "Skip"
EACH_OWN = "Each as its row says"
SKIP_ALL = "Skip them all"

#: What the Unnamed tab says over its list.
UNNAMED_NOTE = (
    "No level of the hack names these, and their length fits more than one "
    "kind of file, so they are skipped unless you say what each is -- a hack's "
    "overworld or a patch loads files no level names."
)


def kind_text(kind: str, slots: tuple[str, ...]) -> str:
    """A Kind cell: the kind, with Lunar Magic's abbreviations of the slots
    that name the file beside it -- ``Layer 1 and 2 tiles (BG1, BG2)``."""
    return f"{kind} ({', '.join(slots)})" if slots else kind


def _cell(text: str, right: bool = False) -> QTableWidgetItem:
    item = QTableWidgetItem(text)
    if right:
        item.setTextAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
    return item


class RomImportDialog(QDialog):
    """The plans for one hack's graphics and Map16, and the choices over
    them. :attr:`plan` and :attr:`map16_plan` are what Import accepts --
    ``None`` for a half left out."""

    def __init__(
        self,
        project: Project,
        hack: model.HackRom,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(TITLE)
        self.setMinimumSize(820, 560)
        self._project = project
        self._hack = hack
        self._encodings = model.Encodings()
        layout = QVBoxLayout(self)

        self._summary = QLabel()
        self._summary.setWordWrap(True)
        self._summary.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        layout.addWidget(self._summary)

        self._take_graphics = QCheckBox("Import the hack's &graphics files")
        self._take_graphics.setChecked(bool(hack.files))
        self._take_graphics.setEnabled(bool(hack.files))
        self._take_graphics.toggled.connect(lambda _on: self._replan_animations())
        self._take_map16 = QCheckBox()
        self._take_map16.setChecked(hack.map16 is not None)
        self._take_map16.setEnabled(hack.map16 is not None)
        self._take_map16.setText(
            "Import the hack's &Map16 pages"
            if hack.map16 is not None
            else f"No Map16 to import: {hack.map16_refused}"
        )
        self._take_map16.toggled.connect(lambda _on: self._replan_map16())
        self._take_animations = QCheckBox()
        self._take_animations.setChecked(hack.animations is not None)
        self._take_animations.setEnabled(hack.animations is not None)
        self._take_animations.setText(
            "Import the hack's &animations"
            if hack.animations is not None
            else "No animations to import"
            + (f": {hack.animations_refused}" if hack.animations_refused else "")
        )
        self._take_animations.toggled.connect(lambda _on: self._replan_animations())
        halves = QHBoxLayout()
        halves.addWidget(self._take_graphics)
        halves.addWidget(self._take_map16)
        halves.addWidget(self._take_animations)
        halves.addStretch(1)
        layout.addLayout(halves)

        self._replace = QRadioButton("&Replace them with the hack's")
        self._keep = QRadioButton("&Keep the project's")
        self._keep.setChecked(True)
        self._conflict_label = QLabel()
        layout.addWidget(self._conflict_label)
        layout.addWidget(self._replace)
        layout.addWidget(self._keep)
        self._replace.toggled.connect(lambda _on: self._replan())

        self._stock = QCheckBox()
        self._stock.setChecked(False)
        self._stock.toggled.connect(lambda _on: self._replan())
        layout.addWidget(self._stock)
        self._stock_note = QLabel(
            "A stock file replaces the project's own GFXnn for every level that "
            "loads it, the stock levels included."
        )
        self._stock_note.setWordWrap(True)
        style_note(self._stock_note)
        layout.addWidget(self._stock_note)

        self._page_conflicts = QLabel()
        self._replace_pages = QRadioButton("Replace the &pages with the hack's")
        self._keep_pages = QRadioButton("Keep the project's pa&ges")
        self._keep_pages.setChecked(True)
        pages_row = QHBoxLayout()
        pages_row.addWidget(self._page_conflicts)
        pages_row.addWidget(self._replace_pages)
        pages_row.addWidget(self._keep_pages)
        pages_row.addStretch(1)
        layout.addLayout(pages_row)
        self._replace_pages.toggled.connect(lambda _on: self._replan_map16())
        self._stock_map16 = QCheckBox()
        self._stock_map16.setChecked(True)
        self._stock_map16.toggled.connect(lambda _on: self._replan_map16())
        layout.addWidget(self._stock_map16)
        self._stock_map16_note = QLabel(STOCK_MAP16_NOTE)
        style_note(self._stock_map16_note)
        layout.addWidget(self._stock_map16_note)

        self._animation_conflicts = QLabel()
        self._replace_animations = QRadioButton(
            "Replace the a&nimations with the hack's"
        )
        self._keep_animations = QRadioButton("Keep the project's anima&tions")
        self._keep_animations.setChecked(True)
        animations_row = QHBoxLayout()
        animations_row.addWidget(self._animation_conflicts)
        animations_row.addWidget(self._replace_animations)
        animations_row.addWidget(self._keep_animations)
        animations_row.addStretch(1)
        layout.addLayout(animations_row)
        self._replace_animations.toggled.connect(lambda _on: self._replan_animations())

        self._tabs = QTabWidget()
        self._files = plain_table(FILE_COLUMNS)
        self._files.setItemDelegate(PaddedCells(self._files))
        self._skips = plain_table(SKIP_COLUMNS)
        self._skips.setItemDelegate(PaddedCells(self._skips))
        self._stock_table = plain_table(STOCK_COLUMNS)
        self._stock_table.setItemDelegate(PaddedCells(self._stock_table))
        self._tabs.addTab(self._files, "Files")
        self._tabs.addTab(self._skips, "Skipped")
        self._tabs.addTab(self._stock_table, "Stock files")
        #: The files no level names: a picker per row of what each is
        #: brought in as, and one over the list for all of them at once.
        self._chosen: dict[int, str] = {}
        self._row_picks: dict[int, ChoiceBox] = {}
        unnamed_page = QWidget()
        unnamed_layout = QVBoxLayout(unnamed_page)
        unnamed_note = QLabel(UNNAMED_NOTE)
        unnamed_note.setWordWrap(True)
        style_note(unnamed_note)
        unnamed_layout.addWidget(unnamed_note)
        every = QHBoxLayout()
        every_label = QLabel("&All of them:")
        every.addWidget(every_label)
        self._all_pick = ChoiceBox()
        every_label.setBuddy(self._all_pick)
        every.addWidget(self._all_pick)
        every.addStretch(1)
        unnamed_layout.addLayout(every)
        self._unnamed = plain_table(UNNAMED_COLUMNS)
        self._unnamed.setItemDelegate(PaddedCells(self._unnamed))
        unnamed_layout.addWidget(self._unnamed, 1)
        self._tabs.addTab(unnamed_page, "Unnamed")
        self._unnamed_page = unnamed_page
        self._pages = plain_table(PAGE_COLUMNS)
        self._pages.setItemDelegate(PaddedCells(self._pages))
        self._tabs.addTab(self._pages, "Map16 pages")
        layout.addWidget(self._tabs, 1)

        self._buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        ok = self._buttons.button(QDialogButtonBox.StandardButton.Ok)
        ok.setText("&Import")
        self._buttons.accepted.connect(self.accept)
        self._buttons.rejected.connect(self.reject)
        layout.addWidget(self._buttons)

        self._plan = self._planned()
        self._map16_plan = self._planned_map16()
        self._animations_plan = self._planned_animations()
        self._fill_unnamed(self._plan)
        self._all_pick.currentIndexChanged.connect(lambda _i: self._choose_all())
        self._show()

    @property
    def plan(self) -> model.Plan | None:
        """The graphics plan Import writes, ``None`` with the graphics left
        out."""
        return self._plan if self._take_graphics.isChecked() else None

    @property
    def map16_plan(self) -> map16_model.Map16Plan | None:
        """The Map16 plan Import writes, ``None`` with the Map16 left out."""
        if not self._take_map16.isChecked():
            return None
        return self._map16_plan

    @property
    def animations_plan(self) -> animations_model.AnimationsPlan | None:
        """The animations plan Import writes, ``None`` with them left out."""
        if not self._take_animations.isChecked():
            return None
        return self._animations_plan

    def set_animations(self, *, take: bool, replace: bool = False) -> None:
        """Bring the animations in or not, and settle their conflicts, as a
        reader would."""
        self._take_animations.setChecked(take)
        (self._replace_animations if replace else self._keep_animations).setChecked(
            True
        )

    def _planned_animations(self) -> animations_model.AnimationsPlan | None:
        # Priced over the graphics half's bank count where it is taken:
        # the two grow one cartridge.
        graphics = self._take_graphics.isChecked() and self._plan is not None
        return animations_model.plan(
            self._project,
            self._hack,
            replace=self._replace_animations.isChecked(),
            graphics_banks=self._plan.banks if graphics else None,
        )

    def _replan_animations(self) -> None:
        try:
            self._animations_plan = self._planned_animations()
        except (ProjectError, OSError, ValueError) as error:
            warn(self, f"The animations could not be planned: {error}", title=TITLE)
            return
        self._show()

    def set_halves(self, *, graphics: bool, map16: bool) -> None:
        """Bring in either half or both, as a reader would."""
        self._take_graphics.setChecked(graphics)
        self._take_map16.setChecked(map16)

    def set_map16_choices(self, *, replace: bool, with_stock: bool) -> None:
        """Drive the Map16 half's two choices, as a reader would."""
        (self._replace_pages if replace else self._keep_pages).setChecked(True)
        self._stock_map16.setChecked(with_stock)

    def _planned_map16(self) -> map16_model.Map16Plan | None:
        if self._hack.map16 is None:
            return None
        graphics = self._plan if self._take_graphics.isChecked() else None
        return map16_model.plan(
            self._project,
            self._hack.map16,
            replace=self._replace_pages.isChecked(),
            with_stock=self._stock_map16.isChecked(),
            graphics_banks=graphics.banks if graphics is not None else None,
        )

    def _replan_map16(self) -> None:
        """Plan the Map16 again for the choices as they stand, saying a plan
        that cannot be made and keeping the last."""
        try:
            self._map16_plan = self._planned_map16()
        except (ProjectError, OSError, ValueError) as error:
            warn(self, f"The Map16 could not be planned: {error}", title=TITLE)
            return
        self._show()

    def choose(self, number: int, kind: str | None) -> None:
        """Bring unnamed file ``number`` in as ``kind`` -- ``None`` skips it
        -- driving its row's picker, as a reader would."""
        pick = self._row_picks[number]
        pick.setCurrentIndex(max(0, pick.findData(kind)))

    def choose_all(self, kind: str | None) -> None:
        """Every unnamed file that may be ``kind`` brought in as it, and the
        rest skipped; ``None`` skips them all."""
        self._all_pick.setCurrentIndex(
            max(0, self._all_pick.findData(SKIP_ALL if kind is None else kind))
        )

    def set_choices(self, *, replace: bool, with_stock: bool) -> None:
        """Drive the two choices, as a reader would."""
        (self._replace if replace else self._keep).setChecked(True)
        self._stock.setChecked(with_stock)

    def _planned(self) -> model.Plan:
        return model.plan(
            self._project,
            self._hack,
            replace=self._replace.isChecked(),
            with_stock=self._stock.isChecked(),
            chosen=self._chosen,
            encodings=self._encodings,
        )

    def _replan(self) -> None:
        """Plan again for the choices as they stand. A plan that cannot be
        made -- the project's files unreadable under it -- is said, and the
        last plan stands: a Qt slot is no place for a traceback."""
        try:
            self._plan = self._planned()
            # The graphics banks the Map16's cartridge is priced over moved,
            # and the animations' with it.
            self._map16_plan = self._planned_map16()
            if hasattr(self, "_animations_plan"):
                self._animations_plan = self._planned_animations()
        except (ProjectError, OSError, ValueError) as error:
            warn(self, f"The import could not be planned: {error}", title=TITLE)
            return
        self._show()

    def _show(self) -> None:
        planned = self._plan
        graphics = self._take_graphics.isChecked()
        lines = model.summary(planned) if graphics else ["Graphics: left out."]
        mapped = self._map16_plan
        if mapped is not None and self._take_map16.isChecked():
            lines += map16_model.summary(mapped)
            lines += [f"Note: {note}." for note in mapped.notes]
        elif self._hack.map16 is not None:
            lines.append("Map16: left out.")
        animated = getattr(self, "_animations_plan", None)
        taking = animated is not None and self._take_animations.isChecked()
        if taking:
            lines += animations_model.summary(animated)
            if not animated.fits:
                lines.append(f"The animations cannot be imported: {animated.refused}.")
        elif self._hack.animations is not None:
            lines.append("Animations: left out.")
        conflicted = taking and bool(animated.conflicts)
        self._animation_conflicts.setText("The project's animations differ:")
        for widget in (
            self._animation_conflicts,
            self._replace_animations,
            self._keep_animations,
        ):
            widget.setVisible(conflicted)
        self._summary.setText("\n".join(lines))
        self._show_map16(mapped)
        conflicts = len(planned.conflicts)
        self._conflict_label.setText(
            f"{conflicts} file{'s' if conflicts != 1 else ''} the project already "
            f"holds differently under the same number:"
        )
        for widget in (self._conflict_label, self._replace, self._keep):
            widget.setVisible(graphics and bool(conflicts))
        able = sum(1 for one in planned.stock if one.raw is not None)
        self._stock.setText(
            f"Also import the &stock files the hack changed ({able} of "
            f"{len(planned.stock)})"
        )
        self._stock.setEnabled(graphics and able > 0)
        self._stock.setVisible(graphics)
        self._stock_note.setVisible(graphics and bool(planned.stock))
        self._fill_files(planned)
        self._fill_skips(planned)
        self._fill_stock(planned)
        self._tabs.setTabText(1, f"Skipped ({len(planned.skipped)})")
        self._tabs.setTabText(2, f"Stock files ({len(planned.stock)})")
        self._tabs.setTabText(0, f"Files ({len(planned.incoming)})")
        self._tabs.setTabText(
            3,
            f"Unnamed ({len(planned.chosen)} of {len(planned.unnamed)})",
        )
        self._tabs.setTabVisible(3, bool(planned.unnamed))
        for index in range(4):
            self._tabs.setTabEnabled(index, graphics)
        ok = self._buttons.button(QDialogButtonBox.StandardButton.Ok)
        ok.setEnabled(self._importable())

    def _importable(self) -> bool:
        """Whether Import has something to write and room for all of it."""
        halves = []
        if self._take_graphics.isChecked():
            halves.append((self._plan.fits, self._plan.nothing_to_do))
        mapped = self.map16_plan
        if mapped is not None:
            halves.append((mapped.fits, mapped.nothing_to_do))
        animated = self.animations_plan if hasattr(self, "_animations_plan") else None
        if animated is not None:
            halves.append((animated.fits, animated.nothing_to_do))
        return (
            bool(halves)
            and all(fits for fits, _nothing in halves)
            and not all(nothing for _fits, nothing in halves)
        )

    def _show_map16(self, mapped: map16_model.Map16Plan | None) -> None:
        """The Map16 half's controls and its page list."""
        on = mapped is not None and self._take_map16.isChecked()
        conflicts = len(mapped.conflicts) if mapped is not None else 0
        # A stock tile both sides changed is settled by the same choice.
        tiles = (
            mapped.stock.conflicts if mapped is not None and mapped.with_stock else 0
        )
        said = []
        if conflicts:
            said.append(f"{conflicts} Map16 page{'s' if conflicts != 1 else ''}")
        if tiles:
            said.append(f"{tiles} stock tile{'s' if tiles != 1 else ''}")
        self._page_conflicts.setText(
            f"{' and '.join(said)} the project holds differently:"
        )
        for widget in (self._page_conflicts, self._replace_pages, self._keep_pages):
            widget.setVisible(on and bool(conflicts or tiles))
        stock = mapped.stock if mapped is not None else None
        any_stock = stock is not None and stock.any
        self._stock_map16.setText(
            "Also import the hack's edits to the &stock Map16 pages $00-$01 and "
            f"$80-$81 ({stock.entries + stock.background} tiles, "
            f"{stock.acts_like} acting like another)"
            if stock is not None
            else "Also import the hack's edits to the stock Map16 pages"
        )
        self._stock_map16.setVisible(on and any_stock)
        self._stock_map16_note.setVisible(on and any_stock)
        rows = mapped.incoming if mapped is not None else ()
        index = self._tabs.indexOf(self._pages)
        self._tabs.setTabVisible(index, on)
        self._tabs.setTabText(index, f"Map16 pages ({len(rows)})")
        self._pages.setRowCount(len(rows))
        for row, one in enumerate(rows):
            if one.background:
                kind = "background"
            else:
                kind = "custom"
            if one.conflict:
                note = (
                    "replaces the project's"
                    if mapped is not None and mapped.replace
                    else "the project's is kept"
                )
            else:
                note = ""
            cells = (
                (f"${one.page:02X}", False),
                (f"{one.tiles}", True),
                (kind, False),
                (note, False),
            )
            for column, (text, right) in enumerate(cells):
                self._pages.setItem(row, column, _cell(text, right))
        self._pages.resizeColumnsToContents()

    def _fill_files(self, planned: model.Plan) -> None:
        rows = planned.incoming
        self._files.setRowCount(len(rows))
        for index, one in enumerate(rows):
            note = one.note
            if one.collapsed:
                note = "; ".join(filter(None, ("kept as 3bpp", note)))
            if one.conflict:
                note = "; ".join(
                    filter(
                        None,
                        (
                            "replaces the project's"
                            if planned.replace
                            else "the project's is kept",
                            note,
                        ),
                    )
                )
            cells = (
                (one.name, False),
                (kind_text(one.kind, one.slots), False),
                (one.shape.label, False),
                (f"${one.source_size:X}", True),
                (f"{one.encoded:,}", True),
                (note, False),
            )
            for column, (text, right) in enumerate(cells):
                self._files.setItem(index, column, _cell(text, right))
        self._files.resizeColumnsToContents()

    def _fill_skips(self, planned: model.Plan) -> None:
        rows = planned.skipped
        self._skips.setRowCount(len(rows))
        for index, one in enumerate(rows):
            cells = (
                (codec.name_for(one.number), False),
                (kind_text(one.kind, one.slots), False),
                (f"${one.size:X}", True),
                (one.reason, False),
            )
            for column, (text, right) in enumerate(cells):
                self._skips.setItem(index, column, _cell(text, right))
        self._skips.resizeColumnsToContents()

    def _fill_stock(self, planned: model.Plan) -> None:
        rows = planned.stock
        self._stock_table.setRowCount(len(rows))
        for index, one in enumerate(rows):
            if one.raw is None:
                note = f"cannot replace the project's: {one.reason}"
            elif planned.with_stock:
                note = "replaces the project's"
            else:
                note = "left out"
            cells = (
                (codec.file_name(one.number), False),
                (f"{one.encoded:,}" if one.raw is not None else "", True),
                (note, False),
            )
            for column, (text, right) in enumerate(cells):
                self._stock_table.setItem(index, column, _cell(text, right))
        self._stock_table.resizeColumnsToContents()

    def _fill_unnamed(self, planned: model.Plan) -> None:
        """The Unnamed tab's rows, once: what each file may be does not move
        with the other choices, so the pickers are built with the dialog and
        only the plan is made again as they move."""
        rows = planned.unnamed
        self._unnamed.setRowCount(len(rows))
        kinds = [kind for kind in model.KINDS if any(kind in one.kinds for one in rows)]
        self._all_pick.addItem(EACH_OWN, None)
        self._all_pick.addItem(SKIP_ALL, SKIP_ALL)
        for kind in kinds:
            self._all_pick.addItem(f"Each that can be: {kind}", kind)
        for index, one in enumerate(rows):
            self._unnamed.setItem(index, 0, _cell(codec.name_for(one.number)))
            self._unnamed.setItem(index, 1, _cell(f"${one.size:X}", True))
            pick = ChoiceBox()
            pick.addItem(SKIP, None)
            for kind in one.kinds:
                pick.addItem(kind, kind)
            pick.currentIndexChanged.connect(
                lambda _i, n=one.number, p=pick: self._chose(n, p.currentData())
            )
            self._unnamed.setCellWidget(index, 2, pick)
            self._row_picks[one.number] = pick
        self._unnamed.resizeColumnsToContents()

    def _chose(self, number: int, kind: str | None) -> None:
        if kind is None:
            self._chosen.pop(number, None)
        else:
            self._chosen[number] = kind
        if not self._choosing_all:
            self._replan()

    _choosing_all = False

    def _choose_all(self) -> None:
        """Set every row from the "all" picker, and plan once."""
        wanted = self._all_pick.currentData()
        if wanted is None:
            return
        self._choosing_all = True
        try:
            for one in self._plan.unnamed:
                kind = wanted if wanted in one.kinds else None
                pick = self._row_picks[one.number]
                pick.setCurrentIndex(max(0, pick.findData(kind)))
        finally:
            self._choosing_all = False
        self._replan()
