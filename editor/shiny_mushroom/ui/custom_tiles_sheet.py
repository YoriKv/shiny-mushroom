"""The Tilemap editor's sheet of custom tiles: the stock two pages and one
custom page under them, the custom page drawn from the project's Lunar Magic
container and edited there.

A :class:`~shiny_mushroom.ui.map16_sheets.Sheet` like the tables' and the
world map's stamp sheets, over the same 8x8 cell grid: three pages one under
the other, sixteen tiles to a row -- the stock ``$00`` and ``$01``, then the
custom page on show, any of ``$02``-``$7F`` (:meth:`CustomTilesSheet.set_page`).
A picture block's index is its place on the sheet;
:meth:`~CustomTilesSheet.tile_of_block` turns it into the Map16 number a
level names, which on the stock pages is the index itself and on the third
page is the page's own tiles. One page at a
time because 126 pages are not one scroll: the Map16 bar's Page box is the
list a person walks (:mod:`shiny_mushroom.ui.map16_bar`).

The container is walked by a snapshot :class:`~shiny_mushroom.history.History`
of the environment's own whose document is its bytes whole, so an edit on
any page is one step on one stack. Every gesture the mode has -- selection,
the eyedropper, a stamp, the clipboard, the flips -- works here unchanged,
because a custom tile is four tilemap words like any other; what the sheet
adds is what the container has that the tables do not, the acts-like word
the properties panel edits (:mod:`shiny_mushroom.custom_tiles_fields`) --
for a stock tile too, whose word is the identity until somebody sets it.

**The stock pages' definitions are shown, not owned.** They are drawn from
the held Map16 tables through the tables sheet's tileset -- the same picture
that sheet shows -- and a write to their cells goes nowhere here: the tables
sheet is where they change. What they are for is the hand and the clipboard:
a stock tile carries its acts-like word, itself by default, so picking one
up or copying it and landing it on a custom page gives the custom tile the
stock definition *and* that number as its acts-like -- the one gesture that
makes a custom tile behave as a stock one without typing a number.

**A background page shows under the stock background table.** Turned to
one of ``$82``-``$FF``, the sheet is the stock background table's two pages,
``$80``-``$81``, above that page: the table drawn from the Map16 tables'
``Backgrounds`` file and shown, not owned, as the stock foreground pages
are, and the page the container's. A background tile has no acts-like
word, so the properties panel offers none. The table itself is edited on
:class:`StockBackgroundsSheet`, which the Page box's ``$80``-``$81`` row
puts on the canvas: its two pages over the Map16 tables' own history, since
the file is theirs and saves with them.

The picture is drawn in the tables sheet's tileset -- the graphics a level
of that tileset would show the tiles with -- over a foreground page, and in
the open level's own graphics over a background page, which no tileset's
files draw; the pages are tinted in turn so the three read as three.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace

from PySide6.QtCore import QRect
from PySide6.QtGui import QColor, QImage

from shiny_mushroom import custom_tiles
from shiny_mushroom.custom_tiles_fields import (
    BACKGROUNDS_FILE,
    STOCK_BACKGROUND_HINT,
    BackgroundTableCells,
    CustomCellsEntry,
    CustomTilesEntry,
    StockCellsEntry,
    background_tile_fields,
    backgrounds_with_words,
    custom_tile_fields,
    stock_cell_fields,
)
from shiny_mushroom.fields import Field
from shiny_mushroom.hexnum import hexnum
from shiny_mushroom.level_geometry import BLOCK
from shiny_mushroom.level_snapshot import LevelSnapshot
from shiny_mushroom.map16_fields import cell_fields
from shiny_mushroom.ui.canvas import Mark
from shiny_mushroom.ui.map16_render import (
    SHEET_COLUMNS,
    Viewed,
    blit_block,
    sheet_image,
)
from shiny_mushroom.ui.map16_sheets import (
    BLANK_WORD,
    LEVEL_GRAPHICS,
    UNUSED_WORD,
    Cell,
    HistorySheet,
    Sheet,
    TablesSheet,
    quadrant_short,
    quadrant_title,
)
from shiny_mushroom.ui.marks import tint
from smw_tools.map16 import EMPTY_TILE, PAGE

#: The sheet in tiles: the stock two pages and the custom page on show.
STOCK_TILES = custom_tiles.FIRST_TILE
SHEET_TILES = STOCK_TILES + PAGE
SHEET_PAGES = SHEET_TILES // PAGE

#: The sheet in cells: sixteen tiles a row, the three pages stacked.
CELL_COLUMNS = SHEET_COLUMNS * 2
CELL_ROWS = SHEET_TILES // SHEET_COLUMNS * 2

#: The word every cell of a blanked custom tile is put to: Lunar Magic's
#: empty tile, which the sheet draws as the cartridge draws it -- the
#: whole page starts as one, and hatching a thousand of them would say
#: nothing the picture does not.
EMPTY_WORD = int.from_bytes(EMPTY_TILE[:2], "little")

#: The tint over every other page, so the three read as three.
PAGE_TINT = QColor(80, 160, 255, 40)

#: Why the sheet cannot be shown, on the status line.
NO_FEATURE = (
    "This cartridge has no custom tiles: switch the Custom tiles feature on "
    "under Project > Features and rebuild."
)

#: Why a write onto the stock pages went nowhere, on the status line.
STOCK_PAGES_READ_ONLY = (
    "Pages $00 and $01 are the Map16 tables': pick a tileset row in the "
    "Sheet box to edit them. Here they can be copied and picked up onto a "
    "custom page."
)

#: Why a write onto the stock background table went nowhere.
STOCK_BACKGROUNDS_READ_ONLY = (
    "Pages $80 and $81 are the stock background table: pick $80-$81 in the "
    "Page box to edit them. Here they can be copied and picked up onto a "
    "background page."
)

#: How the tables' definitions reach the sheet: a stock tile's eight bytes
#: under the tileset the tables sheet shows -- or a stock background tile's,
#: ``$8000``-``$81FF``, out of the tables' ``Backgrounds`` file.
StockOf = Callable[[int], bytes]

#: The stock background table in tiles: its two pages.
STOCK_BACKGROUND_TILES = 2 * PAGE


def _block_of(cell: Cell) -> tuple[int, int]:
    """Which picture block ``cell`` belongs to, and which storage-order
    quadrant of it the cell is."""
    x, y = cell
    block = (y // 2) * SHEET_COLUMNS + x // 2
    return block, (x % 2) * 2 + y % 2


class CustomTilesSheet(HistorySheet[bytes]):
    """The custom tiles under the stock two pages: sixteen a row, one
    container as the document."""

    noun = "tile"
    side = 2
    columns = CELL_COLUMNS
    rows = CELL_ROWS
    blank_acts = custom_tiles.ACTS_LIKE_DEFAULT

    def __init__(self) -> None:
        super().__init__()
        self._stock_of: StockOf | None = None
        self._image = QImage()
        #: The container the picture was last painted from.
        self._shown: bytes | None = None
        #: The custom page under the stock two.
        self._page = custom_tiles.FIRST_PAGE

    # -- the page on show ----------------------------------------------------

    @property
    def page(self) -> int:
        """The page the sheet's third page shows: a custom page, or a
        background page ``$82``-``$FF``."""
        return self._page

    @property
    def background(self) -> bool:
        """Whether a background page is on show, under the stock background
        table rather than the stock foreground pages."""
        return self._page in custom_tiles.BACKGROUND_PAGES

    def set_page(self, page: int) -> bool:
        """Show ``page`` -- a custom page under the stock two, or a
        background page under the stock background table -- saying whether
        it moved: the same document, another picture."""
        if (
            page not in custom_tiles.CUSTOM_PAGES
            and page not in custom_tiles.BACKGROUND_PAGES
        ) or page == self._page:
            return False
        self._page = page
        self._forget_picture()
        return True

    def tile_of_block(self, block: int) -> int:
        """The tile picture block ``block`` stands for: a Map16 number on a
        foreground page, ``page << 8 | tile`` on a background one."""
        if block < STOCK_TILES:
            return block + (
                custom_tiles.FIRST_BACKGROUND_TILE if self.background else 0
            )
        return self._page * PAGE + block - STOCK_TILES

    def block_of_tile(self, tile: int) -> int | None:
        """Where ``tile`` is on the picture, or ``None`` for one of a page
        not on show."""
        if self.background and custom_tiles.is_stock_background(tile):
            return tile - custom_tiles.FIRST_BACKGROUND_TILE
        if not self.background and custom_tiles.is_stock(tile):
            return tile
        if tile >> 8 == self._page:
            return STOCK_TILES + (tile & 0xFF)
        return None

    def _tile_of(self, cell: Cell) -> tuple[int, int]:
        """Which Map16 tile ``cell`` belongs to, and which storage-order
        quadrant of it the cell is."""
        block, quadrant = _block_of(cell)
        return self.tile_of_block(block), quadrant

    # -- lifecycle ---------------------------------------------------------

    def show(
        self,
        container: bytes,
        snapshot_for: Callable[[int], LevelSnapshot | None],
        tileset: int,
        stock_of: StockOf,
    ) -> None:
        """Stand the sheet up over ``container``, drawing the stock pages
        with what ``stock_of`` answers per tile -- the tables sheet's held
        document under its tileset."""
        custom_tiles.check(container)
        self._stock_of = stock_of
        self._open(container, snapshot_for, tileset)

    def forget(self) -> None:
        self._stock_of = None
        super().forget()

    def capture(self) -> bool:
        """Re-read the capture: the tables sheet's tileset over a foreground
        page, and the open level's own graphics over a background page,
        which no tileset's files draw."""
        if not self.background:
            return super().capture()
        if self.history is None or self._snapshot_for is None:
            return False
        fresh = self._snapshot_for(LEVEL_GRAPHICS)
        if fresh is None:
            return False
        self._snapshot = fresh
        self._forget_picture()
        return True

    def _forget_picture(self) -> None:
        self._image = QImage()
        self._shown = None

    # -- the contract -------------------------------------------------------

    @property
    def shown(self) -> bool:
        """Whether the sheet holds a document at all -- the cartridge has
        the feature and the project's container was read."""
        return self.history is not None

    @property
    def label(self) -> str:
        if self.background:
            return (
                f"Custom tiles, background page {hexnum(self._page)} under the "
                "stock background table $80-$81"
            )
        return (
            f"Custom tiles, page {hexnum(self._page)} under the stock "
            f"{hexnum(0)}-{hexnum(custom_tiles.FIRST_PAGE - 1)}"
        )

    @property
    def read_only_note(self) -> str:  # type: ignore[override]
        """Why a write onto the stock pages on show went nowhere."""
        return STOCK_BACKGROUNDS_READ_ONLY if self.background else STOCK_PAGES_READ_ONLY

    def stock_definition(self, tile: int) -> bytes:
        """A stock tile's eight bytes, as the tables sheet holds them -- a
        foreground tile's under its tileset, a stock background tile's out
        of its ``Backgrounds`` file."""
        assert self._stock_of is not None
        return self._stock_of(tile)

    @staticmethod
    def _stock(tile: int) -> bool:
        return custom_tiles.is_stock(tile) or custom_tiles.is_stock_background(tile)

    def _definition(self, container: bytes, tile: int) -> bytes:
        if self._stock(tile):
            return self.stock_definition(tile)
        return custom_tiles.definition_of(container, tile)

    def editable(self, cell: Cell) -> bool:
        return self.holds(cell) and custom_tiles.is_definable(self._tile_of(cell)[0])

    def word(self, document: object, cell: Cell) -> int:
        assert isinstance(document, bytes)
        tile, quadrant = self._tile_of(cell)
        raw = self._definition(document, tile)
        return int.from_bytes(raw[quadrant * 2 : quadrant * 2 + 2], "little")

    def with_words(self, document: object, words: Mapping[Cell, int]) -> object:
        assert isinstance(document, bytes)
        changes = {
            self._tile_of(cell): word
            for cell, word in words.items()
            if self.editable(cell)
        }
        if all(custom_tiles.word_of(document, *key) == w for key, w in changes.items()):
            return document
        return custom_tiles.with_words(document, changes)

    def acts_like_at(self, document: object, block: int) -> int | None:
        """What the tile at picture ``block`` acts like, as its word says --
        the identity for a stock tile nobody has set."""
        assert isinstance(document, bytes)
        tile = self.tile_of_block(block)
        if custom_tiles.is_foreground(tile):
            return custom_tiles.acts_like_of(document, tile)
        return None

    def with_acts(self, document: object, acts: Mapping[Cell, int]) -> object:
        assert isinstance(document, bytes)
        carried: dict[int, set[int]] = {}
        for cell, value in acts.items():
            carried.setdefault(self.block_at(cell), set()).add(value)
        wanted = self.side * self.side
        for block, values in carried.items():
            tile = self.tile_of_block(block)
            if not custom_tiles.is_custom(tile) or len(values) != 1:
                continue
            cells = sum(1 for cell in acts if self.block_at(cell) == block)
            if cells != wanted:
                continue
            (value,) = values
            if custom_tiles.acts_like_of(document, tile) != value:
                document = custom_tiles.with_acts_like(document, tile, value)
        return document

    def blank(self, whole_blocks: bool) -> int:
        return EMPTY_WORD if whole_blocks else BLANK_WORD

    def _viewed_of(self, container: bytes) -> Viewed:
        assert self._snapshot is not None
        return Viewed(
            self._snapshot,
            lambda block: self._definition(container, self.tile_of_block(block)),
        )

    def viewed(self) -> Viewed:
        return self._viewed_of(self.document)

    def render(self, document: object) -> QImage:
        assert isinstance(document, bytes)
        self._image = sheet_image(self._viewed_of(document), SHEET_TILES)
        self._shown = document
        return self._image

    def repaint(self, document: object) -> QImage:
        """Repaint the tiles on show that moved. The stock pages' pictures
        move only on the tables sheet, and coming back from it re-reads the
        capture and renders whole; their acts-like words draw nothing."""
        assert isinstance(document, bytes)
        if self._image.isNull() or self._shown is None:
            return self.render(document)
        changed = custom_tiles.changed_tiles(self._shown, document)
        self._shown = document
        if not changed:
            return self._image
        viewed = self._viewed_of(document)
        for tile in sorted(changed):
            block = self.block_of_tile(tile)
            if block is not None and custom_tiles.is_definable(tile):
                blit_block(self._image, viewed, block)
        return self._image

    def marks(self) -> list[Mark]:
        rows = PAGE // SHEET_COLUMNS
        return [
            tint(
                QRect(0, page * rows * BLOCK, SHEET_COLUMNS * BLOCK, rows * BLOCK),
                PAGE_TINT,
            )
            for page in range(SHEET_PAGES)
            if page % 2
        ]

    def entry(
        self, document: object, cells: frozenset[Cell], blocks: frozenset[int]
    ) -> tuple[str, list[Field], object]:
        assert isinstance(document, bytes)
        if blocks:
            return self._tiles_entry(document, blocks)
        return self._cells_entry(document, cells)

    def _tiles_entry(
        self, document: bytes, blocks: frozenset[int]
    ) -> tuple[str, list[Field], object]:
        tiles = frozenset(self.tile_of_block(block) for block in blocks)
        record = CustomTilesEntry(document, tiles, self.stock_definition)
        stock = sum(1 for tile in tiles if self._stock(tile))
        noun = "background tile" if self.background else "custom tile"
        if len(tiles) == 1:
            (tile,) = tiles
            kind = (
                ("Background tile" if self.background else "Map16 tile")
                if stock
                else noun.capitalize()
            )
            digits = 4 if self.background else 3
            heading = f"{kind} {hexnum(tile, digits)}" + (" -- stock" if stock else "")
        elif stock == len(tiles):
            kind = "background tiles" if self.background else "Map16 tiles"
            heading = f"{len(tiles)} {kind} -- stock"
        elif stock:
            heading = f"{len(tiles)} tiles ({stock} stock)"
        else:
            heading = f"{len(tiles)} {noun}s"
        if self.background:
            return heading, background_tile_fields(record), record
        return heading, custom_tile_fields(record), record

    def _cells_entry(
        self, document: bytes, cells: frozenset[Cell]
    ) -> tuple[str, list[Field], object]:
        keys = frozenset(self._tile_of(cell) for cell in cells)
        stock = frozenset(key for key in keys if self._stock(key[0]))
        custom = keys - stock
        digits = 4 if self.background else 3
        if not custom:
            record = StockCellsEntry(self.stock_definition, stock)
            if len(stock) == 1:
                ((tile, quadrant),) = stock
                heading = (
                    f"Tile {hexnum(tile, digits)}, {quadrant_title(quadrant)} cell "
                    "-- stock"
                )
            else:
                heading = f"{len(stock)} cells -- stock"
            if self.background:
                return heading, stock_cell_fields(record, STOCK_BACKGROUND_HINT), record
            return heading, stock_cell_fields(record), record
        record = CustomCellsEntry(document, custom)
        if len(custom) == 1 and not stock:
            ((tile, quadrant),) = custom
            kind = "Background tile" if self.background else "Custom tile"
            heading = f"{kind} {hexnum(tile, digits)}, {quadrant_title(quadrant)} cell"
        elif not stock:
            heading = f"{len(custom)} cells"
        else:
            heading = f"{len(custom)} cells ({len(stock)} stock left out)"
        return heading, cell_fields(record), record

    def document_of(self, entry: object) -> object:
        if isinstance(entry, StockCellsEntry):
            return self.document
        assert isinstance(entry, (CustomTilesEntry, CustomCellsEntry))
        return entry.container

    def note(self, document: object, cell: Cell) -> str:
        tile, quadrant = self._tile_of(cell)
        corner = quadrant_short(quadrant)
        char = hexnum(self.word(document, cell) & 0x3FF, 3)
        if custom_tiles.is_stock_background(tile):
            return (
                f"Background tile {hexnum(tile, 4)} {corner.upper()}  char {char}  "
                f"page {hexnum(tile >> 8)} -- the stock background table, "
                "edited under $80-$81"
            )
        if self.background:
            return (
                f"Background tile {hexnum(tile, 4)} {corner.upper()}  char {char}  "
                f"page {hexnum(tile >> 8)} -- drawn by paged backgrounds"
            )
        if custom_tiles.is_stock(tile):
            return (
                f"Tile {hexnum(tile, 3)} {corner.upper()}  char {char}  "
                f"page {hexnum(tile >> 8)} -- stock, edited on a tileset's sheet"
            )
        return (
            f"Custom tile {hexnum(tile, 3)} {corner.upper()}  char {char}  "
            f"page {hexnum(tile >> 8)} -- shared by every level"
        )


# -- the stock background table ----------------------------------------------


def _background_block(cell: Cell) -> tuple[int, int]:
    """Which table tile ``cell`` belongs to, ``$000``-``$1FF``, and which
    storage-order quadrant of it the cell is."""
    return _block_of(cell)


class StockBackgroundsSheet(Sheet):
    """The stock background table, pages ``$80``-``$81``, sixteen tiles a
    row: the Map16 tables' ``Backgrounds`` file, edited on the **tables'
    own history** -- the file is theirs, so one undo stack covers both and
    the tables' save writes it -- and drawn in the open level's own
    graphics, as the custom tiles' background pages are."""

    noun = "tile"
    side = 2
    columns = CELL_COLUMNS
    rows = STOCK_BACKGROUND_TILES // SHEET_COLUMNS * 2

    def __init__(self, tables: TablesSheet) -> None:
        self._tables = tables
        self._snapshot: LevelSnapshot | None = None
        self._image = QImage()
        #: The table the picture was last painted from.
        self._shown: bytes | None = None

    # -- the tables' history, borrowed ----------------------------------------

    @property
    def ready(self) -> bool:
        return self._tables.history is not None and self._snapshot is not None

    @property
    def label(self) -> str:
        return "Stock background table, pages $80-$81"

    @property
    def document(self) -> Mapping[str, bytes]:
        return self._tables.document

    @property
    def edited(self) -> bool:
        return self._tables.edited

    @property
    def can_undo(self) -> bool:
        return self._tables.can_undo

    @property
    def can_redo(self) -> bool:
        return self._tables.can_redo

    @property
    def undo_label(self) -> str:
        return self._tables.undo_label

    @property
    def redo_label(self) -> str:
        return self._tables.redo_label

    def commit(self, document: object, *, label: str) -> bool:
        return self._tables.commit(document, label=label)

    def undo(self) -> bool:
        return self._tables.undo()

    def redo(self) -> bool:
        return self._tables.redo()

    # -- the words ------------------------------------------------------------

    @staticmethod
    def _table(document: object) -> bytes:
        assert isinstance(document, Mapping)
        return document[BACKGROUNDS_FILE]

    def raw(self, document: object, tile: int) -> bytes:
        """Table tile ``tile``'s eight bytes, ``$000``-``$1FF``."""
        return self._table(document)[tile * 8 : tile * 8 + 8]

    def word(self, document: object, cell: Cell) -> int:
        tile, quadrant = _background_block(cell)
        raw = self.raw(document, tile)
        return int.from_bytes(raw[quadrant * 2 : quadrant * 2 + 2], "little")

    def with_words(self, document: object, words: Mapping[Cell, int]) -> object:
        assert isinstance(document, Mapping)
        changes = {
            _background_block(cell): word
            for cell, word in words.items()
            if self.holds(cell)
        }
        return backgrounds_with_words(document, changes)

    def blank(self, whole_blocks: bool) -> int:
        return UNUSED_WORD if whole_blocks else BLANK_WORD

    # -- the picture ----------------------------------------------------------

    def capture(self) -> bool:
        fresh = self._tables.snapshot_for_level()
        if fresh is None:
            return False
        self._snapshot = fresh
        self._image = QImage()
        self._shown = None
        return True

    def _viewed_of(self, document: object) -> Viewed:
        assert self._snapshot is not None
        table = self._table(document)
        return Viewed(self._snapshot, lambda block: table[block * 8 : block * 8 + 8])

    def viewed(self) -> Viewed:
        return self._viewed_of(self.document)

    def render(self, document: object) -> QImage:
        self._image = sheet_image(self._viewed_of(document), STOCK_BACKGROUND_TILES)
        self._shown = self._table(document)
        return self._image

    def repaint(self, document: object) -> QImage:
        table = self._table(document)
        if self._image.isNull() or self._shown is None:
            return self.render(document)
        shown, self._shown = self._shown, table
        viewed = self._viewed_of(document)
        for tile in range(STOCK_BACKGROUND_TILES):
            if table[tile * 8 : tile * 8 + 8] != shown[tile * 8 : tile * 8 + 8]:
                blit_block(self._image, viewed, tile)
        return self._image

    def marks(self) -> list[Mark]:
        rows = PAGE // SHEET_COLUMNS
        return [
            tint(
                QRect(0, rows * BLOCK, SHEET_COLUMNS * BLOCK, rows * BLOCK),
                PAGE_TINT,
            )
        ]

    # -- the properties panel -------------------------------------------------

    def entry(
        self, document: object, cells: frozenset[Cell], blocks: frozenset[int]
    ) -> tuple[str, list[Field], object]:
        assert isinstance(document, Mapping)
        if blocks:
            tiles = frozenset(custom_tiles.FIRST_BACKGROUND_TILE + b for b in blocks)
            record = CustomTilesEntry(
                b"",
                tiles,
                lambda tile: self.raw(
                    document, tile - custom_tiles.FIRST_BACKGROUND_TILE
                ),
            )
            if len(tiles) == 1:
                (tile,) = tiles
                heading = f"Background tile {hexnum(tile, 4)}"
            else:
                heading = f"{len(tiles)} background tiles"
            fields = [
                replace(found, hint=_TABLE_HINT)
                for found in background_tile_fields(record)
            ]
            return heading, fields, record
        keys = frozenset(_background_block(cell) for cell in cells)
        cells_record = BackgroundTableCells(document, keys)
        if len(keys) == 1:
            ((tile, quadrant),) = keys
            heading = (
                f"Background tile "
                f"{hexnum(custom_tiles.FIRST_BACKGROUND_TILE + tile, 4)}, "
                f"{quadrant_title(quadrant)} cell"
            )
        else:
            heading = f"{len(keys)} cells"
        return heading, cell_fields(cells_record), cells_record

    def document_of(self, entry: object) -> object:
        if isinstance(entry, BackgroundTableCells):
            return entry.files
        return self.document

    def note(self, document: object, cell: Cell) -> str:
        tile, quadrant = _background_block(cell)
        number = custom_tiles.FIRST_BACKGROUND_TILE + tile
        char = hexnum(self.word(document, cell) & 0x3FF, 3)
        return (
            f"Background tile {hexnum(number, 4)} "
            f"{quadrant_short(quadrant).upper()}  char {char}  page "
            f"{hexnum(number >> 8)} -- the stock background table, read by every "
            "background on its page"
        )


#: What a stock background tile's definition row says on its own sheet.
_TABLE_HINT = (
    "The eight bytes of the stock background table, Backgrounds.bin in the "
    "Map16 tables: four tilemap words in storage order. Switch to Cells "
    "(8x8) to edit them; they save with the Map16 tables. A background tile "
    "has no acts-like word."
)


__all__ = [
    "CELL_COLUMNS",
    "STOCK_BACKGROUNDS_READ_ONLY",
    "StockBackgroundsSheet",
    "STOCK_TILES",
    "CELL_ROWS",
    "NO_FEATURE",
    "SHEET_PAGES",
    "SHEET_TILES",
    "STOCK_PAGES_READ_ONLY",
    "CustomTilesSheet",
]
