"""Bringing a Lunar Magic hack's Map16 into a project: the half of Import from
ROM that is not graphics.

:mod:`smw_tools.lunar_magic_map16` reads what the hack's ROM holds and
:func:`smw_tools.custom_tiles_import.from_lunar_magic` turns it into the two
stores a project keeps Map16 in -- the custom tiles' container and the stock
``.bin`` tables. This module weighs that against what the project already
holds, as a **plan** a person reads before anything is written, and writes the
plan in one operation (:func:`apply`).

The rules, which are the plan's and nowhere else:

- **Page numbers are kept.** The hack's page ``$41`` is the project's page
  ``$41``, so a level imported from it (Import .mwl) names the right tiles
  with no translation -- a tile's number is the one objects ``22``-``29``
  carry.
- **A custom page lands whole**: its 256 definitions and 256 acts-like words.
  A page the hack leaves empty is not a page it brings. A page the project
  already holds exactly as it would land is left alone; one it holds
  differently is a **conflict**, settled for all at once -- the hack's over
  the project's, or the project's kept -- as a graphics file's is.
- **The hack's edits to the stock pages** -- pages ``$00``-``$01`` in the
  shared and tileset tables, their acts-like words, and the background pages
  ``$80``-``$81`` -- are a separate choice (``with_stock``), **on by
  default**: every level of the hack is drawn and collides with them, so an
  imported level is not the hack's level without them; but they change those
  tiles for every level of the project, the stock ones included, which the
  plan says. An edit is a tile the hack holds differently from the **stock**
  tables, never from the project's: Lunar Magic stores all 512 stock tiles,
  so a tile the hack left alone is the stock one, and taking it would revert
  the project's own edit. Only the hack's edits land, over the project's own
  tables and words; a tile both changed, differently, is a **conflict**
  settled by the same choice as a page's.
- **Background pages ``$82``-``$FF``** land in the container by the same
  conflict rule, and the cartridge holds each that is not empty, as it holds
  a foreground page: a level's paged background draws from them.
- **The room is priced before the write**: the pages held after the import,
  the custom tiles banks they pack into and the cartridge every growable run
  then needs (:meth:`~shiny_mushroom.project.Project.cartridge_needed`), the
  Custom tiles feature counted on where the import switches it on.

Qt-free; the dialog is :mod:`shiny_mushroom.ui.rom_import_dialog`.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from shiny_mushroom import custom_tiles as custom_tiles_model
from shiny_mushroom.map16 import DIRECTORY as TABLES_DIRECTORY
from shiny_mushroom.map16 import FILES as TABLE_FILES
from shiny_mushroom.map16 import Map16Tables, castle_file
from shiny_mushroom.project_files import ProjectError, _capture, _restore
from smw_tools import custom_tiles, map16
from smw_tools.custom_tiles_import import BACKGROUND_HALF, Conversion, from_lunar_magic
from smw_tools.features import CUSTOM_TILES
from smw_tools.lunar_magic_map16 import Map16, read
from smw_tools.lunar_magic_rom import Layout, LunarMagicRomError
from smw_tools.rom_sizes import ROM_SIZES

if TYPE_CHECKING:
    from shiny_mushroom.project import Project

PAGE_BYTES = custom_tiles.PAGE_DEFINITION_BYTES
ACTS_BYTES = custom_tiles.PAGE_ACTS_LIKE_BYTES
ACTS_ENTRY = custom_tiles.ACTS_LIKE_ENTRY

#: The stock pages' acts-like words: pages ``$00`` and ``$01``.
STOCK_PAGES = (0, 1)

#: The background pages the stock table holds, and the ones past them the
#: container holds for the custom tiles.
DRAWN_BACKGROUND_PAGES = (0x80, 0x81)
KEPT_BACKGROUND_PAGES = range(0x82, 0x100)


def read_map16(image: bytes, layout: Layout) -> tuple[Map16 | None, str]:
    """The Map16 ``image`` holds, or ``None`` and why it cannot be read --
    an image whose Lunar Magic routines are not where and what Lunar Magic
    writes them. The bytes are untrusted, and a malformed image is refused
    rather than half-read."""
    try:
        return read(image, layout), ""
    except LunarMagicRomError as error:
        return None, str(error)
    except (ValueError, IndexError, KeyError, OverflowError) as error:
        return None, f"its Map16 tables do not hold together ({error})"


# -- the pages ----------------------------------------------------------------


@dataclass(frozen=True)
class PageIn:
    """One of the hack's pages, as it would land."""

    page: int
    #: How many of its tiles are not Lunar Magic's empty tile acting like
    #: the cement block -- a background page counts its drawn tiles.
    tiles: int
    #: Whether the project holds the page already, differently.
    conflict: bool

    @property
    def background(self) -> bool:
        return self.page >= custom_tiles.BACKGROUND_PAGE


def _background_at(page: int) -> int:
    return BACKGROUND_HALF + (page - custom_tiles.BACKGROUND_PAGE) * PAGE_BYTES


def _page_bytes(container: bytes, page: int) -> bytes:
    """Everything a page is in a container: a foreground page's definitions
    and acts-like words, a background page's definitions."""
    if page >= custom_tiles.BACKGROUND_PAGE:
        at = _background_at(page)
        return container[at : at + PAGE_BYTES]
    return custom_tiles.page_definitions(container, page) + custom_tiles.page_acts_like(
        container, page
    )


def _empty_page(page: int) -> bytes:
    if page >= custom_tiles.BACKGROUND_PAGE:
        return map16.EMPTY_TILE * map16.PAGE
    return map16.EMPTY_TILE * map16.PAGE + (
        custom_tiles.ACTS_LIKE_DEFAULT.to_bytes(2, "little") * map16.PAGE
    )


def _tiles_in(data: bytes, page: int) -> int:
    defs = data[:PAGE_BYTES]
    acts = data[PAGE_BYTES:]
    default = custom_tiles.ACTS_LIKE_DEFAULT.to_bytes(2, "little")
    count = 0
    for n in range(map16.PAGE):
        drawn = defs[n * 8 : n * 8 + 8] != map16.EMPTY_TILE
        acting = (
            page < custom_tiles.BACKGROUND_PAGE and acts[n * 2 : n * 2 + 2] != default
        )
        count += drawn or acting
    return count


def _write_page(out: bytearray, page: int, data: bytes) -> None:
    if page >= custom_tiles.BACKGROUND_PAGE:
        at = _background_at(page)
        out[at : at + PAGE_BYTES] = data
        return
    at = map16.definitions_offset(page)
    out[at : at + PAGE_BYTES] = data[:PAGE_BYTES]
    at = map16.acts_like_offset(page)
    out[at : at + ACTS_BYTES] = data[PAGE_BYTES:]


# -- the plan -----------------------------------------------------------------


@dataclass(frozen=True)
class StockEdits:
    """What the hack changed on the stock pages -- against the stock tables,
    counted where it differs from the project too."""

    #: The stock tables holding a tile the hack changes, by name.
    tables: tuple[str, ...] = ()
    #: How many stock tile definitions -- table entries -- the hack changes.
    entries: int = 0
    #: How many tiles of pages ``$00``-``$01`` the hack makes act like
    #: another tile.
    acts_like: int = 0
    #: How many tiles of background pages ``$80``-``$81`` the hack changes.
    background: int = 0
    #: How many of those the project has changed too, differently: settled
    #: by the plan's ``replace``.
    conflicts: int = 0

    @property
    def any(self) -> bool:
        return bool(self.entries or self.acts_like or self.background)

    def lands(self, replace: bool) -> bool:
        """Whether taking the edits writes anything, conflicts settled by
        ``replace``."""
        changes = self.entries + self.acts_like + self.background
        return changes > self.conflicts or (replace and self.conflicts > 0)


@dataclass(frozen=True)
class Map16Plan:
    """What importing a hack's Map16 would do to the project -- read, not
    written (:func:`apply` writes it)."""

    conversion: Conversion
    #: Every custom and kept background page the hack brings, conflicts
    #: included, ascending.
    incoming: tuple[PageIn, ...]
    #: Pages the project already holds exactly as they would land.
    identical: tuple[int, ...]
    stock: StockEdits
    replace: bool
    with_stock: bool
    #: The project's container as it would be written.
    container: bytes
    #: The stock tables as they would be written, by name: the project's
    #: own, with the hack's edits over them unless those are left out.
    tables: Mapping[str, bytes]
    #: The pages the cartridge holds after the import.
    held: tuple[int, ...]
    #: How many custom tiles banks those pack into.
    banks: int
    #: The cartridge every growable run then needs, or why none holds it.
    rom_size: str | None
    refused: str
    #: The features the import switches on, by id.
    features: tuple[str, ...]
    notes: tuple[str, ...] = field(default=())

    @property
    def conflicts(self) -> tuple[PageIn, ...]:
        return tuple(one for one in self.incoming if one.conflict)

    @property
    def landing(self) -> tuple[PageIn, ...]:
        """The pages the import writes."""
        return tuple(one for one in self.incoming if self.replace or not one.conflict)

    @property
    def fits(self) -> bool:
        return self.rom_size is not None

    @property
    def nothing_to_do(self) -> bool:
        return not self.landing and not (
            self.with_stock and self.stock.lands(self.replace)
        )

    @property
    def kept_backgrounds(self) -> tuple[PageIn, ...]:
        """The background pages past ``$81`` that land."""
        return tuple(one for one in self.landing if one.background)


def _three_way[T](stock: T, ours: T, theirs: T, replace: bool) -> tuple[T, bool]:
    """One tile's merge: the hack's where it changed the stock one and the
    project did not, the project's where only it did, and where both did,
    differently, ``replace``'s pick -- and whether that was a conflict."""
    if theirs == stock or theirs == ours:
        return ours, False
    if ours == stock:
        return theirs, False
    return (theirs if replace else ours), True


@dataclass(frozen=True)
class _StockMerge:
    edits: StockEdits
    #: The stock tables with the hack's edits over the project's own.
    tables: dict[str, bytes]
    #: Pages ``$00``-``$01``'s acts-like words the same way, by tile.
    acts_like: dict[int, int]


def _merge_stock(
    conversion: Conversion,
    stock_tables: Mapping[str, bytes],
    project_tables: Mapping[str, bytes],
    stock_container: bytes,
    held: bytes,
    replace: bool,
) -> _StockMerge:
    """The hack's edits to the stock pages -- every table entry and every
    acts-like word of pages ``$00``-``$01`` it holds differently from the
    stock ones -- over the project's own, counted where they change it."""
    size = map16.DEF_SIZE
    entries = background = acts = conflicts = 0
    touched: set[str] = set()
    tables: dict[str, bytes] = {}
    for name, ours in project_tables.items():
        stock = stock_tables[name]
        theirs = conversion.tables[name]
        if theirs == stock:
            tables[name] = ours
            continue
        out = bytearray(ours)
        for at in range(0, len(ours), size):
            span = slice(at, at + size)
            merged, clash = _three_way(stock[span], ours[span], theirs[span], replace)
            out[span] = merged
            if theirs[span] == stock[span] or theirs[span] == ours[span]:
                continue
            touched.add(name)
            conflicts += clash
            if name == "Backgrounds":
                background += 1
            else:
                entries += 1
        tables[name] = bytes(out)
    words: dict[int, int] = {}
    for page in STOCK_PAGES:
        for n in range(map16.PAGE):
            tile = page << 8 | n
            stock = custom_tiles.acts_like_word(stock_container, tile)
            ours = custom_tiles.acts_like_word(held, tile)
            theirs = custom_tiles.acts_like_word(conversion.container, tile)
            words[tile], clash = _three_way(stock, ours, theirs, replace)
            if theirs not in (stock, ours):
                acts += 1
                conflicts += clash
    return _StockMerge(
        StockEdits(
            tables=tuple(sorted(touched)),
            entries=entries,
            acts_like=acts,
            background=background,
            conflicts=conflicts,
        ),
        tables,
        words,
    )


def _stock_tables(project: Project) -> dict[str, bytes]:
    """The disassembly's own tables, under this target's castle file -- what
    a hack's stock pages are read as edits of."""
    tables = Map16Tables.load(project.base, castle=castle_file(project.target.romid))
    return {name: tables.file(name) for name in map16.TABLES}


def _project_tables(project: Project) -> dict[str, bytes]:
    tables = project.map16_tables()
    return {name: tables.file(name) for name in map16.TABLES}


def plan(
    project: Project,
    hack: Map16,
    *,
    replace: bool = False,
    with_stock: bool = True,
    graphics_banks: int | None = None,
) -> Map16Plan:
    """What importing ``hack``'s Map16 into ``project`` would do, priced.

    ``replace`` settles every conflicting page at once; ``with_stock`` takes
    the hack's edits to the stock pages. ``graphics_banks`` is the graphics
    bank count the rest of the import leaves the project at, so the
    cartridge priced is the one the whole import needs. Nothing is
    written."""
    tables = _project_tables(project)
    stock_tables = _stock_tables(project)
    conversion = from_lunar_magic(hack, stock_tables)
    held = project.custom_tiles()
    merged = _merge_stock(
        conversion,
        stock_tables,
        tables,
        custom_tiles.shipped_container(stock_tables),
        held,
        replace,
    )
    if with_stock:
        # The tables merged, the container's copies of them derived again
        # and the stock pages' words merged; every custom page is written
        # below, the hack's or the project's.
        out = bytearray(custom_tiles.shipped_container(merged.tables))
        for tile, word in merged.acts_like.items():
            at = map16.acts_like_offset(tile >> 8) + (tile & 0xFF) * ACTS_ENTRY
            out[at : at + ACTS_ENTRY] = word.to_bytes(ACTS_ENTRY, "little")
    else:
        out = bytearray(held)
    incoming: list[PageIn] = []
    identical: list[int] = []
    pages = [*custom_tiles_model.CUSTOM_PAGES, *KEPT_BACKGROUND_PAGES]
    for page in pages:
        theirs = _page_bytes(conversion.container, page)
        ours = _page_bytes(held, page)
        empty = _empty_page(page)
        if theirs == empty:
            _write_page(out, page, ours)
            continue
        if theirs == ours:
            identical.append(page)
            _write_page(out, page, ours)
            continue
        conflict = ours != empty
        incoming.append(PageIn(page, _tiles_in(theirs, page), conflict))
        _write_page(out, page, theirs if replace or not conflict else ours)
    # Without the stock edits ``base`` is the project's container, so its own
    # words for the stock pages and its derived copies of them stay.
    container = bytes(out)
    pages_held = custom_tiles.held_pages(container)
    wanted = list(project.feature_state)
    features: tuple[str, ...] = ()
    from shiny_mushroom.build import features_wanted

    if CUSTOM_TILES.id not in features_wanted(project):
        features = (CUSTOM_TILES.id,)
        wanted.append(CUSTOM_TILES.id)
    try:
        rom_size: str | None = project.cartridge_needed(
            features=wanted, graphics_banks=graphics_banks, tile_pages=pages_held
        )
        refused = ""
    except ProjectError as error:
        rom_size, refused = None, str(error)
    return Map16Plan(
        conversion=conversion,
        incoming=tuple(incoming),
        identical=tuple(identical),
        stock=merged.edits,
        replace=replace,
        with_stock=with_stock,
        container=container,
        tables=merged.tables if with_stock else tables,
        held=pages_held,
        banks=custom_tiles.banks_needed(pages_held),
        rom_size=rom_size,
        refused=refused,
        features=features,
        notes=conversion.notes,
    )


# -- the write ------------------------------------------------------------------


def _paths(project: Project) -> list[Path]:
    from shiny_mushroom.project import PROJECT_FILE

    return [
        project.overlaid(project.base / custom_tiles_model.CONTAINER),
        project.overlaid(project.base / custom_tiles.HELD_PAGES_FRAGMENT),
        *(
            project.overlaid(project.base / TABLES_DIRECTORY / f"{name}.bin")
            for name in TABLE_FILES
        ),
        project.root / PROJECT_FILE,
    ]


def apply(project: Project, planned: Map16Plan) -> Project:
    """Write ``planned`` and hand back the project that builds the result:
    the features it switches on switched, the container and its held-pages
    fragment saved, the stock tables written where the stock edits are
    taken, and the cartridge grown to hold every growable run. Every path it
    touches is captured first, and any failure puts all of it back. A plan
    that does not fit is refused before anything is written."""
    from shiny_mushroom import features as switches

    if not planned.fits:
        raise ProjectError(
            f"the custom tiles cannot hold the import: {planned.refused}"
        )
    held = _capture(_paths(project))
    try:
        for feature_id in planned.features:
            project = switches.enable(project, feature_id).project
        saved = project.save_custom_tiles(planned.container)
        project = saved.project
        if planned.with_stock:
            tables = project.map16_tables()
            for name, data in planned.tables.items():
                if tables.file(name) != data:
                    tables.set_file(name, data)
            project.save_map16(tables)
        project.mark_modified()
    except BaseException:
        # Anything at all: a refused import is not an import.
        _restore(held)
        raise
    return project


def apply_with[R](
    project: Project, planned: Map16Plan | None, then: Callable[[Project], R] | None
) -> tuple[Project, R | None]:
    """Write ``planned`` and then ``then`` -- the graphics half of Import
    from ROM -- over the project it hands back, as one operation: a failure
    of either puts back every path the Map16 half touched, ``then`` being
    one that lands everything or nothing itself
    (:meth:`~shiny_mushroom.project.Project.import_graphics`). Hands back the
    project the Map16 half left, and what ``then`` answered."""
    if planned is None:
        return project, None if then is None else then(project)
    held = _capture(_paths(project))
    try:
        project = apply(project, planned)
        result = None if then is None else then(project)
    except BaseException:
        _restore(held)
        raise
    return project, result


def summary(planned: Map16Plan) -> list[str]:
    """The plan in lines a person reads before saying yes."""
    lines = []
    custom = [one for one in planned.landing if not one.background]
    if custom:
        tiles = sum(one.tiles for one in custom)
        lines.append(
            f"{len(custom)} Map16 pages land, {tiles:,} tiles: "
            f"${custom[0].page:02X}-${custom[-1].page:02X}."
        )
    else:
        lines.append("No custom Map16 page lands.")
    if planned.identical:
        lines.append(
            f"{len(planned.identical)} pages the project already holds exactly; "
            "left alone."
        )
    if planned.conflicts:
        verb = "replaced by the hack's" if planned.replace else "kept as the project's"
        lines.append(
            f"{len(planned.conflicts)} pages the project holds differently, {verb}."
        )
    stock = planned.stock
    if stock.any:
        said = (
            f"The hack changes {stock.entries:,} stock tile definitions, "
            f"{stock.background:,} background tiles on pages $80-$81, and makes "
            f"{stock.acts_like} stock tile{'s' if stock.acts_like != 1 else ''} "
            "act like another"
        )
        if not planned.with_stock:
            said += "; left out."
        else:
            said += "; they change those tiles for every level."
            if stock.conflicts:
                verb = "the hack's taken" if planned.replace else "the project's kept"
                said += (
                    f" {stock.conflicts:,} of them the project has changed too, "
                    f"differently: {verb}."
                )
        lines.append(said)
    if planned.fits:
        lines.append(
            f"Room: {len(planned.held)} pages held after the import, in "
            f"{planned.banks} custom tiles bank{'s' if planned.banks != 1 else ''}; "
            f"the cartridge is then {ROM_SIZES[planned.rom_size].label}."
        )
    else:
        lines.append(f"Room: {planned.refused}")
    if planned.features:
        lines.append("Switches on: Custom tiles.")
    return lines


__all__ = [
    "DRAWN_BACKGROUND_PAGES",
    "KEPT_BACKGROUND_PAGES",
    "Map16Plan",
    "PageIn",
    "StockEdits",
    "apply",
    "apply_with",
    "plan",
    "read_map16",
    "summary",
]
