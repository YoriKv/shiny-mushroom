"""The level's tile palette: the Layer 2 background's Map16 tiles as a library.

The world map's tile palette's sibling for level mode, under the same
contract: it emits what was picked and does nothing else. No document, no
canvas, no placing -- what a click on the level means belongs to the window,
which owns the level document.

**A tab of the create panel rather than a dock of its own.** A level's three
placeable things -- Layer 1's objects, the sprites and the background's Map16
tiles -- are one question asked three ways, so they are three tabs of one panel
and not two panels taking turns in a spot. The tab and the level bar's Editing box
are then two handles on the same choice; which of them the user reached for is
not this widget's business, and picking the Layer 2 tab is what puts the level
in the mode that can place what it offers.

One library today -- the background's tiles, drawn as this level would show
them -- because the background is the one kind of Layer 2 made of Map16
tiles. A stock background offers its own page's 256; a paged one, whose
every tile names its page, offers every background page the cartridge holds
under a **Page box**, ``$80``-``$81`` the stock table's and the rest the
custom tiles' (:meth:`LevelTilePalette.set_pages`). A Layer 2 *object*
level is a second record stream and is placed from the create panel's
catalogue instead, under the same tab and the same mode; Layer 3 is a stock
tilemap the header picks. Neither is a Map16 tile to offer here.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)

from shiny_mushroom.hexnum import hexnum
from shiny_mushroom.tile_clipboard import GridStamp
from shiny_mushroom.ui.lists import TileGrid, add_tile
from shiny_mushroom.ui.offer_page import OfferPage, clear_picked
from shiny_mushroom.ui.tile_palette import OutlinedSelection
from shiny_mushroom.ui.tips import wrap_tip

#: Thumbnails at twice a Map16 tile's size, as the world map's tile palette has.
ICON = 32

#: Why this tile palette has nothing to offer, on its own hint line. A level whose
#: Layer 2 is an object stream does not see it: the create panel gives that
#: level's Layer 2 tab the object catalogue instead, so this tile palette is only ever
#: shown for a level that has a background -- or for one whose background the
#: editor could not read out of the cartridge, which is what this says.
NO_BACKGROUND = "This level has no Layer 2 background to paint."

#: ...and why the Layer 2 *mode* is not on offer at all, said in one place for
#: the two that say it: the create panel's greyed Layer 2 tab and the status
#: line when the mode is asked for anyway. A level has one kind of Layer 2 or
#: the other, and both are editable, so this is left for the level that has
#: neither -- no cartridge yet, or a Layer 2 the editor could not read.
NO_LAYER2 = "This level has no Layer 2 for the editor to edit."
NOTHING_ARMED = (
    "Pick a tile, then click or drag to paint. "
    "Right-click or Alt+click picks up a tile."
)
ARMED = "Placing tile {number}. Drag paints; Shift keeps it; Esc puts it down."
ARMED_REGION = (
    "Placing a {w}x{h} grabbed region. Click stamps it; a drag paints with "
    "it; Esc puts it down."
)


#: A page's thumbnails, or what draws them on first show.
PageImages = Sequence[QImage] | Callable[[], Sequence[QImage]]

#: The first background page, which a background tile's high byte counts
#: from.
BACKGROUND_PAGE = 0x80


@dataclass(frozen=True)
class BackgroundTile:
    """A background placement in hand: one background tile, numbered as the
    tilemap holds it -- its page less ``$80`` in the high byte."""

    number: int

    @property
    def page(self) -> int:
        """The background page the tile is on, ``$80``-``$FF``."""
        return BACKGROUND_PAGE + (self.number >> 8)


class LevelTilePalette(OfferPage):
    """Offers the background's Map16 tiles. Owns no level.

    What is in hand, and what :attr:`armed` carries, is a
    :class:`BackgroundTile` or a :class:`GridStamp` of them.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        #: Every page on offer, ``$80``-``$FF``, as one thumbnail per tile or
        #: what draws them -- drawn the first time the page is shown.
        self._pages: dict[int, PageImages] = {}

        self._page = QComboBox()
        self._page.setToolTip(
            wrap_tip(
                "Which background page the grid shows: $80 and $81 are the "
                "stock background table's, the rest the project's custom "
                "tiles' background pages. A paged background draws from any "
                "of them."
            )
        )
        self._page.activated.connect(lambda _index: self._turned())
        self._picker = QWidget()
        row = QHBoxLayout(self._picker)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(QLabel("Page "))
        row.addWidget(self._page, 1)
        self._picker.setVisible(False)

        self._list = TileGrid(ICON)
        self._list.setItemDelegate(OutlinedSelection(self._list))
        self._list.itemClicked.connect(self._picked)
        # The right button works on the offer as it does on the level: a
        # right click picks exactly as a left one, and a right drag grabs a
        # rectangle of the grid as a stamp.
        self._list.right_picked.connect(self._picked)
        self._list.region_grabbed.connect(self._region_grabbed)
        # Enter means "this one" as well, and arming is idempotent, so the
        # two paths cannot fight over a single row.
        self._list.itemActivated.connect(self._picked)

        layout = QVBoxLayout(self)
        # No margins of its own: it sits under a tab of the create panel, whose layout
        # has already set the distance from the edge of the dock.
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._picker)
        layout.addWidget(self._list, 1)
        layout.addWidget(self._hint)
        self._show_state()

    # -- what is on offer ----------------------------------------------------

    def set_tiles(self, images: Sequence[QImage], first: int = 0) -> None:
        """Offer one page, one tile per image, numbered from ``first`` -- the
        page's first number, so what is armed is the full tile number. Empty
        means the level has no background to edit."""
        if not images:
            self.set_pages({})
            return
        self.set_pages({BACKGROUND_PAGE + (first >> 8): images})

    def set_pages(
        self,
        pages: Mapping[int, PageImages],
        labels: Mapping[int, str] | None = None,
        shown: int | None = None,
    ) -> None:
        """Offer ``pages`` -- background page, ``$80``-``$FF``, to one image
        per tile or what draws them -- the Page box shown only where there
        is more than one, turned to ``shown`` or to the page already shown
        where it is still offered. Empty means the level has no background
        to edit."""
        self.disarm()
        was = self.page
        self._pages = dict(sorted(pages.items()))
        self._page.clear()
        for page in self._pages:
            self._page.addItem((labels or {}).get(page) or hexnum(page), page)
        self._picker.setVisible(len(self._pages) > 1)
        for wanted in (shown, was):
            if wanted in self._pages:
                self._page.setCurrentIndex(list(self._pages).index(wanted))
                break
        self._show_page()

    @property
    def page(self) -> int:
        """The background page the grid shows, or -1 with nothing offered."""
        data = self._page.currentData()
        return -1 if data is None else int(data)

    @property
    def pages(self) -> tuple[int, ...]:
        """Every background page on offer, ascending."""
        return tuple(self._pages)

    def show_page(self, page: int) -> None:
        """Turn the grid to background ``page``, where it is offered; what
        is in hand stays."""
        if page in self._pages and page != self.page:
            self._page.setCurrentIndex(list(self._pages).index(page))
            self._turned()

    def _turned(self) -> None:
        """The grid moved to the Page box's page: what is in hand stays in
        hand -- a tile picked on one page paints on whichever is shown."""
        held = self._held
        self._show_page()
        self.hold(held)

    def _images(self, page: int) -> Sequence[QImage]:
        held = self._pages.get(page, ())
        if callable(held):
            held = tuple(held())
            self._pages[page] = held
        return held

    def _show_page(self) -> None:
        self.disarm()
        self._list.clear()
        page = self.page
        first = (page - BACKGROUND_PAGE) << 8
        for offset, image in enumerate(self._images(page) if page >= 0 else ()):
            number = first + offset
            label = (
                f"Tile {hexnum(number)}"
                if len(self._pages) == 1
                else f"Tile {hexnum(page)}:{hexnum(offset)}"
            )
            add_tile(self._list, image, number, label, size=ICON)
        self._show_state()

    @property
    def count(self) -> int:
        """How many tiles are offered -- the panel's own state, for tests."""
        return self._list.count()

    # -- what is in hand -----------------------------------------------------

    def arm(self, payload: BackgroundTile | GridStamp | None) -> None:
        """Put ``payload`` in hand, announcing it, with the selection on its
        row. A grabbed region selects no row: no one row is what is in
        hand."""
        if payload != self._held and isinstance(payload, BackgroundTile):
            self._select_row(payload.number)
        super().arm(payload)

    def _clear_selection(self) -> None:
        clear_picked(self._list)

    def hold(self, payload: BackgroundTile | GridStamp | None) -> None:
        """Put ``payload`` back in hand **without announcing it**, and put the
        selection back on its row.

        :meth:`disarm`'s opposite, and for the same kind of caller: one that
        already knows, so announcing would be telling it what it just said.
        What a **redraw** of the offer uses -- the same tiles in new colours --
        since :meth:`set_tiles` drops the hand, which is right when the offer
        itself changed and wrong when only its pixels did. A grabbed region
        selects no row: no one row is what is in hand.
        """
        self._held = payload
        if isinstance(payload, BackgroundTile):
            self._select_row(payload.number)
        self._show_state()

    def pickup(self, payload: BackgroundTile) -> None:
        """The eyedropper's entry: turn to the tile's page, select the row
        and arm it, exactly as clicking it would."""
        if len(self._pages) > 1:
            self.show_page(payload.page)
        self._select_row(payload.number)
        self.arm(payload)

    def _select_row(self, number: int) -> None:
        for index in range(self._list.count()):
            item = self._list.item(index)
            if item.data(Qt.ItemDataRole.UserRole) == number:
                self._list.setCurrentItem(item)
                self._list.scrollToItem(item)
                return

    def _picked(self, item: QListWidgetItem) -> None:
        self.arm(BackgroundTile(item.data(Qt.ItemDataRole.UserRole)))

    def _region_grabbed(
        self, entries: list[tuple[int, int, int]], width: int, height: int
    ) -> None:
        """A right drag swept a rectangle of the offer: arm it whole, as the
        stamp the same drag would grab off the pattern. A one-cell drag
        never reaches here -- the grid degrades it to a pick."""
        self._arm_region(entries, width, height, BackgroundTile)

    def _hint_text(self) -> str:
        if self._list.count() == 0:
            return NO_BACKGROUND
        if self._held is None:
            return NOTHING_ARMED
        if isinstance(self._held, GridStamp):
            return ARMED_REGION.format(w=self._held.width, h=self._held.height)
        return ARMED.format(number=self._said(self._held))

    def _said(self, tile: BackgroundTile) -> str:
        """A tile as the grid names it: its number on a page of its own,
        its page and place where the Page box offers several."""
        if len(self._pages) > 1:
            return f"{hexnum(tile.page)}:{hexnum(tile.number & 0xFF)}"
        return hexnum(tile.number)
