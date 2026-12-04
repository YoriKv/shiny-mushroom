"""The create panel's Custom Tiles tab: a Map16 page's Map16 tiles as a
library, placed as Lunar Magic's direct-tile objects.

The level's tile palette's sibling (:mod:`shiny_mushroom.ui.level_tile_palette`)
under the same contract: it offers Map16 tiles drawn as this level shows them,
emits what was picked, and owns nothing. What differs is what a pick *is*: not
a Map16 tile to paint into a pattern but a catalogue
:class:`~shiny_mushroom.catalog.Entry` for the object stream -- object ``22``
or ``23`` for a stock Map16 tile, ``27`` for a custom one -- so the window arms
it exactly as it arms a row of the object catalogue, and a click places a
record the resize keys grow.

**A Map16 page picker over the grid**, because the tab offers more than one
Map16 page: the stock two, whose Map16 tiles the four-byte objects place a byte
cheaper, and the custom pages the cartridge holds. The right button works as it
does on every grid: a right click picks as a left one, and a right drag grabs a
rectangle of the page as one object -- ``27``'s "selection as it is" form
(:func:`~shiny_mushroom.catalog.direct_region`), the Tilemap editor's stamp
gesture with an object as the stamp.

**The grid is exactly sixteen Map16 tiles wide**, whatever the dock's width. A
grabbed region is read off the grid as drawn, and object ``27`` places a
rectangle of *consecutive* Map16 numbers sixteen to a row of the page -- so a
grid that wrapped at any other count would grab a box of Map16 tiles the
object cannot name. The list is held at that width, with room for its scrollbar,
and centred where the dock is wider; the thumbnails are the Map16 tile's
own sixteen pixels at 1.5:1, big enough to read one by. **The grid's width
is a rule about the grid, not a floor under the dock**: a tab that made
the dock refuse to be dragged narrower than its own width would size the
level editor's whole offer dock from the one tab, so the tab clips where
the dock is narrower instead (:meth:`CustomTilesPage.minimumSizeHint`).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)

from shiny_mushroom.catalog import Entry, direct_region, direct_tile
from shiny_mushroom.hexnum import hexnum
from shiny_mushroom.ui.custom_tiles_sheet import NO_FEATURE
from shiny_mushroom.ui.lists import TileGrid, add_tile
from shiny_mushroom.ui.offer_page import OfferPage, clear_picked
from shiny_mushroom.ui.tile_palette import OutlinedSelection
from shiny_mushroom.ui.tips import wrap_tip
from smw_tools.map16 import PAGE

#: Thumbnails at 1.5:1 with the artwork: a Map16 tile is sixteen pixels
#: square, and sixteen of them at twenty-four take a dock a level editor
#: can still work beside.
ICON = 24

#: A page's thumbnails, or what draws them on first show.
PageImages = Sequence[QImage] | Callable[[], Sequence[QImage]]

#: Map16 tiles to a row of a Map16 page, and so of the grid.
COLUMNS = 16

#: What the hint line says with nothing to offer, nothing in hand, and
#: something in hand.
NO_LEVEL = "Load a level to place tiles into it."

#: Why the create panel's Custom Tiles tab is greyed, said where a greyed tab
#: is the only thing to ask: the Tilemap editor's own sentence for a cartridge
#: without the feature (:data:`~shiny_mushroom.ui.custom_tiles_sheet
#: .NO_FEATURE`). The four direct-tile objects are the feature's own -- the
#: stock two pages are placeable only through them -- so such a cartridge has
#: nothing this tab could put in a level, not even a page-0 tile.
NOTHING_ARMED = (
    "Pick a tile, then click the level to place it; the arrow keys and the "
    "properties panel grow it. A right drag grabs a rectangle to place whole."
)
ARMED = "Placing {what}. Click places it; Shift keeps it; right-click stops."


class CustomTilesPage(OfferPage):
    """Offers a Map16 page's Map16 tiles as direct-tile objects. Owns no level.

    What is in hand, and what :attr:`armed` carries, is a catalogue ``Entry``:
    a picked tile, or a grabbed region as one object.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        #: Every page on offer, by page number, as one thumbnail per tile --
        #: or how to draw them, drawn the first time the page is shown: a
        #: project may hold 126 pages, and nobody looks at most of them.
        self._pages: dict[int, PageImages] = {}

        self._page = QComboBox()
        self._page.setToolTip(
            wrap_tip(
                "Which Map16 page the grid shows: the game's own two, or the "
                "project's custom pages."
            )
        )
        self._page.activated.connect(lambda _index: self._show_page())

        self._list = TileGrid(ICON)
        self._list.setItemDelegate(OutlinedSelection(self._list))
        # Sixteen to a row, always: the region grab reads the drawn grid.
        self._list.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        # Two pixels of slack: the viewport must hold sixteen and not
        # seventeen, and the frame and scrollbar are the style's own sizes.
        self._list.setFixedWidth(
            COLUMNS * ICON
            + 2
            + 2 * self._list.frameWidth()
            + self._list.verticalScrollBar().sizeHint().width()
        )
        self._list.itemClicked.connect(self._picked)
        self._list.right_picked.connect(self._picked)
        self._list.region_grabbed.connect(self._region_grabbed)
        self._list.itemActivated.connect(self._picked)

        picker = QWidget()
        row = QHBoxLayout(picker)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(QLabel("Page "))
        row.addWidget(self._page, 1)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(picker)
        layout.addWidget(self._list, 1, Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(self._hint)
        self._show_state()

    def minimumSizeHint(self) -> QSize:  # noqa: N802 - Qt's name
        """As tall as the tab needs and as narrow as the dock likes.

        The grid is held at sixteen Map16 tiles, which is wider than the other
        offer pages ask for -- and a fixed width is a minimum as well as a
        maximum, so left alone this one tab would set the floor for the
        whole offer dock, tile palette and world map included. The dock is
        one dock; a grid clipped at the edges is this tab's problem to have.
        """
        return QSize(0, super().minimumSizeHint().height())

    # -- what is on offer ----------------------------------------------------

    def set_pages(
        self,
        pages: Mapping[int, PageImages],
        labels: Mapping[int, str] | None = None,
    ) -> None:
        """Offer ``pages`` -- page number to one image per tile, or to what
        draws them -- keeping the page shown where it is still offered, each
        listed under ``labels``' words where it has some. Empty means there
        is no level to place into."""
        self.disarm()
        shown = self.page
        self._pages = dict(sorted(pages.items()))
        self._page.clear()
        for page in self._pages:
            label = (labels or {}).get(page) or (
                f"{hexnum(page)}" + ("" if page >= 2 else "  (game's own)")
            )
            self._page.addItem(label, page)
        if shown in self._pages:
            self._page.setCurrentIndex(list(self._pages).index(shown))
        self._show_page()

    def _images(self, page: int) -> Sequence[QImage]:
        """``page``'s thumbnails, drawn now where they were offered as a
        drawing and kept for the next time."""
        held = self._pages.get(page, ())
        if callable(held):
            held = tuple(held())
            self._pages[page] = held
        return held

    @property
    def page(self) -> int:
        """The page the grid shows, or -1 with nothing offered."""
        data = self._page.currentData()
        return -1 if data is None else int(data)

    def show_page(self, page: int) -> None:
        """Turn the grid to ``page``, where it is offered."""
        if page in self._pages:
            self._page.setCurrentIndex(list(self._pages).index(page))
            self._show_page()

    @property
    def count(self) -> int:
        """How many tiles the grid shows -- the page's own state, for tests."""
        return self._list.count()

    def _show_page(self) -> None:
        self.disarm()
        self._list.clear()
        page = self.page
        for offset, image in enumerate(self._images(page)):
            number = page * PAGE + offset
            add_tile(
                self._list,
                image,
                number,
                f"Tile {hexnum(number, 3 if number < 0x200 else 4)}",
                size=ICON,
            )
        self._show_state()

    # -- what is in hand -----------------------------------------------------

    def pick_up(self, entry: Entry, tile: int) -> None:
        """Turn the grid to ``tile``'s page, highlight it, and arm ``entry``:
        the right button's pick-up of a direct-tile object already in the
        level, arriving where a pick of the same tile by hand would.

        A tile on a page this cartridge does not hold is still armed -- the
        record under the pointer is what was picked up -- and the grid stays
        where it is, having nothing to show for it.
        """
        self.show_page(tile // PAGE)
        if self.page == tile // PAGE:
            self._list.setCurrentRow(tile % PAGE)
        self.arm(entry)

    def _clear_selection(self) -> None:
        clear_picked(self._list)

    def _picked(self, item: QListWidgetItem) -> None:
        number = int(item.data(Qt.ItemDataRole.UserRole))
        self.arm(direct_tile(number))

    def _region_grabbed(
        self, entries: list[tuple[int, int, int]], width: int, height: int
    ) -> None:
        """A right drag swept a rectangle of the page: arm it whole as one
        object, from its top-left tile. Anything past sixteen a side is what
        the form cannot say, and is cut to it."""
        if not entries:
            return
        left = min(dx for dx, _dy, _n in entries)
        top = min(dy for _dx, dy, _n in entries)
        base = next(n for dx, dy, n in entries if dx == left and dy == top)
        self.arm(direct_region(base, min(width, 16), min(height, 16)))

    def _hint_text(self) -> str:
        if not self._pages:
            return NO_LEVEL
        if self._held is not None:
            return ARMED.format(what=self._held.name)
        return NOTHING_ARMED


__all__ = [
    "ARMED",
    "COLUMNS",
    "ICON",
    "NOTHING_ARMED",
    "NO_LEVEL",
    "NO_FEATURE",
    "CustomTilesPage",
]
