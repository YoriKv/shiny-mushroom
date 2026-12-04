"""How a world-map document part becomes an asm-region model and back, and
what shape a cartridge declares.

Every part of the document is a flat ROM table, and most of them are saved as
:mod:`smw_tools.asm_regions` fragments: the region declares the table's format
once, this module reads and writes the document's bytes through that codec,
and a stride here cannot drift from the one the fragment is written at.
:class:`MapShape` is how many entries each variable-length table holds -- read
off the parts themselves for a document, off a cartridge for the caller that
has one -- and the ``*_sections`` splitters cut a part back into the ROM tables
it was joined from, by the part's own length.

The two **transfer** tables -- the star and pipe warps and the path exits --
are described here as well (:class:`Transfer`): where an entry triggers and
lands, and how its bytes are edited, so the document, the fields and the map's
marks are written once for both and handed the table's own readers.

Nothing here holds a document. The geometry it stands on is
:mod:`shiny_mushroom.overworld_geometry`; the document that carries the parts
is :class:`~shiny_mushroom.overworld.WorldMap`.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import lru_cache
from typing import TYPE_CHECKING

from shiny_mushroom.hexnum import hexspot
from shiny_mushroom.overworld_geometry import (
    COLUMNS,
    MAP_EXIT_TILES,
    PAGE_ROWS,
    PIPE_TILES,
    ROWS,
    STAR_TILE,
    SUBMAP_NAMES,
    cell_at,
    cell_index,
    spawn_for_cell,
    trigger_submap,
)
from smw_tools import asm_codec, asm_regions

if TYPE_CHECKING:
    from smw_tools.bases import RomBase

#: How many ruin kinds the destroyed-tiles block describes -- the
#: before/top/bottom triples ahead of its scan rows. Not part of
#: :class:`MapShape`: the routine's own search is an immediate (``LDX #$04``),
#: so no feature can grow it without rewriting the code, and the count is read
#: from the region that writes the table rather than written down twice.
DESTROY_TILES = asm_regions.entry_count("overworld_destroy_before")

#: The first ruin kind that is two cells tall. The routine's ``CPX #$0003``
#: decides, so kinds below this write only their bottom tile and their
#: top-tile bytes are dead.
DESTROY_TWO_CELL = 3

#: How many before/after pairs the pass-1 substitution ships with -- the
#: stock cartridge's count, read from the region that writes the table rather
#: than written down twice. A document's own is :attr:`MapShape.swaps`: the
#: three scans take the table's length as their bound, so the pairs add and
#: delete like the silent slots.
SWAP_PAIRS = asm_regions.entry_count("overworld_event_layer1_from")

#: The one substitution pair that writes two cells: a match at this index
#: writes the after-tile at the location *and* the next cell along -- the
#: routine's own ``CPX`` against the pair index, not a fact about the table,
#: so a grown table's new pairs are ordinary and a deleted earlier pair
#: moves whatever follows it into this place.
SWAP_DOUBLED_PAIR = 0x15


#: The document's placements: one tuple of ``(sheet offset,
#: destination)`` word pairs per event that owns a slice.
StampPlacements = tuple[tuple[tuple[int, int], ...], ...]


@dataclass(frozen=True)
class MapShape:
    """How many entries each of the world map's variable-length tables holds.

    **A fact about one cartridge, not about the game.** A count here is one
    of two kinds. Baked into the code that scans its table, so no edit moves
    it -- but a patch that rewrites that code does, and declares the new
    number as a feature's entry count (:mod:`smw_tools.features`): a
    cartridge that grew its warp table has 64 warps to show, edit and save,
    and an editor holding 27 would drop the rest on the floor. Or read by a
    scan that follows the table's own rows (:attr:`grows`), so an insert or a
    delete in the document moves it, and the count is whatever the last save
    left.

    Two ways to one value. :meth:`of_parts` reads it **off the parts
    themselves** -- a table is a whole number of fixed-width entries, so its
    length says how many it holds -- which is what
    :attr:`~shiny_mushroom.overworld.WorldMap.shape` is and what makes a
    document unable to disagree with its own bytes. :meth:`of` reads it off a
    **cartridge**, for the caller that has one and not yet its parts:
    :meth:`~shiny_mushroom.overworld.WorldMap.read` holds every part to it.
    """

    #: The walk-directions table: one ``nn112233`` byte per translevel the
    #: scan can hand out.
    directions: int

    #: The level-events table: one event number per translevel, ``$FF`` for
    #: none -- ``LevelEventNumbers``.
    level_events: int

    #: The level-names pointer table: one 16-bit word per translevel the name
    #: box can show, on every target. The *word format* is version-forked --
    #: the Japanese build decodes it with its own routine -- so the document
    #: carries this part only on the international targets.
    level_names: int

    #: How many events own a slice of the event entry table -- one less than
    #: its pointer table's entries, whose last is a shared end marker.
    stamp_events: int

    #: The silent-tiles block: four parallel arrays of this many.
    silent: int

    #: The destroyed-tiles block's scan rows: one location word and one event
    #: number each. The ruin-kind triples ahead of them are
    #: :data:`DESTROY_TILES`, which no cartridge varies.
    destroy: int

    #: The pass-1 substitution's location table: one cell word per event the
    #: replay loop can reach. The before/after pairs it matches against are
    #: :data:`SWAP_PAIRS` on a stock cartridge -- a table that grows, since
    #: its scans take the table's own length as their bound.
    subs: int

    #: How many before/after pairs the substitution's scans walk.
    swaps: int

    #: How many entries each transfer's search walks.
    warps: int
    exits: int

    #: The tables that grow on this cartridge, by :mod:`smw_tools.asm_regions`
    #: id: their scan follows their rows and reads nothing past them, so a
    #: save may add and delete rows -- priced against the cartridge's room,
    #: which is the mode's question. The silent tiles, the swap pairs, the
    #: warps and the path exits on every build; the destroyed tiles on one
    #: that binds its scan to the table's labels
    #: (:attr:`~smw_tools.bases.RomBase.label_bound_scans`), which on a stock
    #: build reads eight entries past the table and cannot move or grow.
    grows: frozenset[str] = frozenset()

    @classmethod
    def of_parts(
        cls,
        *,
        directions: bytes = b"",
        level_events: bytes = b"",
        level_names: bytes = b"",
        events: StampPlacements = (),
        silent: bytes = b"",
        destroy: bytes = b"",
        subs: bytes = b"",
        swaps: bytes = b"",
        warps: bytes = b"",
        exits: bytes = b"",
    ) -> MapShape:
        """The shape these parts hold: each one's length over its stride.

        The whole of how a document knows its own shape -- and how a function
        handed one part rather than the document reads that part's section
        boundaries. A part left out counts zero, which is what an absent one
        holds.
        """
        return cls(
            directions=len(directions),
            level_events=len(level_events),
            level_names=len(level_names) // 2,
            stamp_events=len(events),
            silent=len(silent) // 6,
            # Three bytes an entry across both halves of the block, so the
            # scan rows are what is left once the ruin kinds are taken off.
            destroy=max(0, len(destroy) // 3 - DESTROY_TILES),
            subs=len(subs) // 2,
            swaps=len(swaps) // 2,
            warps=len(warps) // 8,
            exits=len(exits) // 12,
            grows=_grows(None),
        )

    @classmethod
    def of(
        cls, base: RomBase | None = None, counts: Mapping[str, int] | None = None
    ) -> MapShape:
        """The shape ``base``'s cartridge declares; the stock one for ``None``.

        Resolved through :mod:`smw_tools.asm_regions`, which owns every table's
        format and answers a grown one per base -- so this module never writes
        a count down. ``counts`` is what one build *measured* for the tables
        whose scan follows their rows, by role
        (:func:`shiny_mushroom.build_output.role_counts`), read in preference to the
        declaration: a cartridge that grew its silent block holds that many.
        """

        def count(role: str, base: RomBase | None) -> int:
            if counts is not None and role in counts:
                return counts[role]
            return asm_regions.entry_count(role, base)

        return cls(
            directions=count("overworld_level_directions", base),
            level_events=count("overworld_level_events", base),
            level_names=count("overworld_level_names", base),
            stamp_events=count("overworld_event_pointers", base) - 1,
            silent=count("overworld_silent_tiles", base),
            destroy=count("overworld_destroy_events", base),
            subs=count("overworld_event_layer1_locations", base),
            swaps=count("overworld_event_layer1_from", base),
            warps=count("overworld_warp_trigger_columns", base),
            exits=count("overworld_exit_triggers", base),
            grows=_grows(base),
        )

    # -- what the packed parts measure ---------------------------------------
    #
    # Every part is its entries end to end, so a size is a count times a
    # stride and a section boundary is a count times an offset. Written here
    # once so no reader multiplies by 8 and hopes.

    @property
    def level_names_size(self) -> int:
        return self.level_names * 2

    @property
    def silent_size(self) -> int:
        return self.silent * 6

    @property
    def destroy_size(self) -> int:
        return (DESTROY_TILES + self.destroy) * 3

    @property
    def subs_size(self) -> int:
        return self.subs * 2

    @property
    def swaps_size(self) -> int:
        return self.swaps * 2

    @property
    def warps_size(self) -> int:
        return self.warps * 8

    @property
    def exits_size(self) -> int:
        return self.exits * 12

    #: Where the warp part's second, third and fourth word tables start.
    @property
    def warp_rows_at(self) -> int:
        return self.warps * 2

    @property
    def warp_x_at(self) -> int:
        return self.warps * 4

    @property
    def warp_y_at(self) -> int:
        return self.warps * 6

    #: Where the exit part's landing records and grid pairs start.
    @property
    def exit_landings_at(self) -> int:
        return self.exits * 5

    @property
    def exit_cells_at(self) -> int:
        return self.exits * 10

    #: Where the silent block's layers, locations and tile numbers start.
    @property
    def silent_layers_at(self) -> int:
        return self.silent

    @property
    def silent_locations_at(self) -> int:
        return self.silent * 2

    @property
    def silent_tiles_at(self) -> int:
        return self.silent * 4

    #: Where the destroyed-tiles block's five tables start -- the three
    #: ruin-kind tables, then the scan's locations and event numbers.
    @property
    def destroy_top_at(self) -> int:
        return DESTROY_TILES

    @property
    def destroy_bottom_at(self) -> int:
        return DESTROY_TILES * 2

    @property
    def destroy_locations_at(self) -> int:
        return DESTROY_TILES * 3

    @property
    def destroy_events_at(self) -> int:
        return DESTROY_TILES * 3 + self.destroy * 2


def _grows(base: RomBase | None) -> frozenset[str]:
    """The regions whose tables grow on ``base`` -- the stock cartridge's for
    ``None`` -- :attr:`smw_tools.asm_codec.AsmRegion.grows`. The stock
    answer is held, since every document's own shape asks it."""
    if base is None:
        return _STOCK_GROWS
    return frozenset(
        region.id for region in asm_regions.regions(base).values() if region.grows
    )


_STOCK_GROWS: frozenset[str] = frozenset(
    region.id for region in asm_regions.regions().values() if region.grows
)


def table_allows(region_id: str, entries: int) -> bool:
    """Whether ``region_id``'s table may hold ``entries`` rows once its scan
    follows them: its stock count for a table that never grows, one up to its
    reader's reach for one that can --
    :meth:`smw_tools.asm_codec.AsmRegion.within_reach`, the registry's word
    on which is which. Whether it grows on the cartridge *in hand* is
    :attr:`MapShape.grows`, which the mode holds a document to first."""
    return asm_regions.region_for(region_id).within_reach(entries)


def table_capacity(region_id: str) -> int | None:
    """The most rows ``region_id``'s reader scans, or ``None`` for a table
    bounded by room alone."""
    return asm_regions.region_for(region_id).capacity


#: The stock cartridge's shape -- what a document reading its own parts comes
#: out with wherever nothing has grown a table, and the fallback for a caller
#: with no cartridge in hand: a synthetic document in a test, or one built
#: before a capture arrives.
STOCK_SHAPE = MapShape.of()

#: How many placements the cartridge's event entry table holds -- shared by every
#: event, which is why the mode meters additions against it. The save prices
#: the project's own room exactly; this is the shipped slot it starts from.
PLACEMENT_BUDGET = 0x173


#: The :mod:`smw_tools.asm_regions` regions the document's parts are the ROM
#: image of -- the ids every codec below and the stamp tables' one resolve
#: through.
WARP_REGION = "overworld.star_pipe_warps"
SILENT_REGION = "overworld.silent_tiles"
DESTROY_REGION = "overworld.destroyed_tiles"
EXIT_REGION = "overworld.path_exits"
LEVEL_NAMES_REGION = "overworld.level_names"
PLACEMENT_REGION = "overworld.layer2_events"
SUBS_REGION = "overworld.event_tile_locations"
SWAPS_REGION = "overworld.event_tile_swaps"
TRANSLEVEL_LEVELS_REGION = "overworld.translevel_levels"

#: The remap table's shape: one word per translevel, `$60` rows -- the
#: ``translevel-remap`` feature's own table, fixed because everything else
#: indexed by translevel is.
TRANSLEVEL_LEVELS_COUNT = 0x60
TRANSLEVEL_LEVELS_SIZE = TRANSLEVEL_LEVELS_COUNT * 2


def word_at(data: bytes, at: int) -> int:
    """The little-endian word at ``at``, over what ``data`` actually holds.

    A word past the end reads as zero and one straddling it as its low byte:
    every table read through this is a capture's, and a truncated one is a
    part the document declines rather than a crash in the middle of drawing.
    """
    return int.from_bytes(data[at : at + 2], "little")


# -- the region codecs --------------------------------------------------------


@lru_cache(maxsize=8)
def _sized_region(region_id: str, entries: int) -> asm_codec.AsmRegion:
    """``region_id``'s region with ``entries`` rows in each of its sections.

    The count is the data's own rather than the stock format's: a cartridge
    whose feature grew one of these tables has a longer part, and the region
    has to be told so before its codec will read or write one -- see
    :meth:`~smw_tools.asm_codec.AsmRegion.with_entry_counts`. One number
    sizes every section, because every region reached from here is a set of
    parallel tables one loop indexes.
    """
    # The declared lookup rather than `region_for`: the format is the
    # registry's whatever cartridge is in hand, and the translevel-levels
    # region is withheld from `regions()` on a base without its feature.
    region = asm_regions.declared_region(region_id)
    return region.with_entry_counts(dict.fromkeys(region.entry_counts(), entries))


def _region_model(  # noqa: ANN202 - the region codec's shape
    region_id: str, sections: tuple[bytes, ...], entries: int
):
    """``sections`` as ``region_id``'s model, through the region's own codec.

    What a row of one of these tables *is* -- how wide its values are and how
    they group -- is declared once, in :mod:`smw_tools.asm_regions`, which is
    also what emits and parses the fragment a save writes. Reading the part
    through the same codec is what stops a stride here from drifting from the
    one the fragment is written at.
    """
    region = _sized_region(region_id, entries)
    return region.decode(dict(zip(region.sections, sections, strict=True)))


def _region_bytes(region_id: str, model) -> bytes:  # noqa: ANN001 - codec shape
    """``region_id``'s model back as the document's part, sections in table
    order -- :func:`_region_model`'s inverse, through the same codec.

    The count is the model's own and no room is given, so nothing is priced:
    this packs a document part, and what a save must fit is asked where the
    save is, against the project's own symbol file.
    """
    entries = len(model[0]) if model else 0
    region = _sized_region(region_id, entries)
    images = region.encode(model)
    return b"".join(images[role] for role in region.sections)


def warp_region_model(warps: bytes) -> tuple[tuple[int, ...], ...]:
    """The part as the ``overworld.star_pipe_warps`` region's model: four
    tuples of words."""
    return _region_model(
        WARP_REGION, warp_sections(warps), MapShape.of_parts(warps=warps).warps
    )


def warps_from_model(model: tuple[tuple[int, ...], ...]) -> bytes:
    """The region's model packed back into the document's part."""
    return _region_bytes(WARP_REGION, model)


def silent_region_model(silent: bytes) -> tuple[tuple[int, ...], ...]:
    """The part as the ``overworld.silent_tiles`` region's model: the event
    numbers and layers as bytes, the locations and tile numbers as words."""
    return _region_model(
        SILENT_REGION, silent_sections(silent), MapShape.of_parts(silent=silent).silent
    )


def silent_from_model(model: tuple[tuple[int, ...], ...]) -> bytes:
    """The region's model packed back into the document's part."""
    return _region_bytes(SILENT_REGION, model)


def silent_sections(silent: bytes) -> tuple[bytes, bytes, bytes, bytes]:
    """The part as its four per-section ROM images, in table order.

    Split by the part's own length -- six bytes a slot across the four
    parallel arrays -- so a cartridge with a longer block splits its own,
    exactly as :func:`warp_sections` does.
    """
    slots = len(silent) // 6
    return (
        silent[:slots],
        silent[slots : slots * 2],
        silent[slots * 2 : slots * 4],
        silent[slots * 4 : slots * 6],
    )


@lru_cache(maxsize=4)
def _destroy_region(slots: int) -> asm_codec.AsmRegion:
    """The destroyed-tiles region with ``slots`` scan rows.

    Its own helper rather than :func:`_sized_region`, which sizes every
    section alike: this region is two tables of different lengths, and the
    ruin-kind triples are :data:`DESTROY_TILES` whatever the scan holds.
    """
    region = asm_regions.region_for(DESTROY_REGION)
    return region.with_entry_counts(
        {
            "overworld_destroy_locations": slots,
            "overworld_destroy_events": slots,
        }
    )


def destroy_region_model(destroy: bytes) -> tuple[tuple[int, ...], ...]:
    """The part as the ``overworld.destroyed_tiles`` region's model: the
    three ruin-kind tables as bytes, then the scan's location words and
    event numbers."""
    slots = MapShape.of_parts(destroy=destroy).destroy
    region = _destroy_region(slots)
    return region.decode(
        dict(zip(region.sections, destroy_sections(destroy), strict=True))
    )


def destroy_from_model(model: tuple[tuple[int, ...], ...]) -> bytes:
    """The region's model packed back into the document's part."""
    region = _destroy_region(len(model[-1]) if model else 0)
    images = region.encode(model)
    return b"".join(images[role] for role in region.sections)


def destroy_sections(destroy: bytes) -> tuple[bytes, bytes, bytes, bytes, bytes]:
    """The part as its five per-section ROM images, in table order --
    before, top and bottom tiles, then the scan's locations and events.

    Split by the part's own length, like :func:`silent_sections`: three bytes
    an entry across both halves, with the ruin kinds fixed, so a cartridge
    whose scan table grew splits its own.
    """
    shape = MapShape.of_parts(destroy=destroy)
    return (
        destroy[: shape.destroy_top_at],
        destroy[shape.destroy_top_at : shape.destroy_bottom_at],
        destroy[shape.destroy_bottom_at : shape.destroy_locations_at],
        destroy[shape.destroy_locations_at : shape.destroy_events_at],
        destroy[shape.destroy_events_at : shape.destroy_size],
    )


def subs_region_model(subs: bytes) -> tuple[tuple[int, ...], ...]:
    """The part as the ``overworld.event_tile_locations`` region's model:
    one tuple of cell words, one per event."""
    return _region_model(SUBS_REGION, (subs,), MapShape.of_parts(subs=subs).subs)


def subs_from_model(model) -> bytes:  # noqa: ANN001 - the region codec's shape
    """The region's model packed back into the document's part."""
    return _region_bytes(SUBS_REGION, model)


def swaps_region_model(swaps: bytes) -> tuple[tuple[int, ...], ...]:
    """The part as the ``overworld.event_tile_swaps`` region's model: the
    before tiles and the after tiles, as many of each as the part holds."""
    return _region_model(
        SWAPS_REGION, swap_sections(swaps), MapShape.of_parts(swaps=swaps).swaps
    )


def swaps_from_model(model) -> bytes:  # noqa: ANN001 - the region codec's shape
    """The region's model packed back into the document's part."""
    return _region_bytes(SWAPS_REGION, model)


def swap_sections(swaps: bytes) -> tuple[bytes, bytes]:
    """The part as its two per-section ROM images -- the before tiles, then
    the after tiles -- split by the part's own length like every other
    section split here."""
    half = len(swaps) // 2
    return swaps[:half], swaps[half:]


def exit_region_model(exits: bytes):  # noqa: ANN201 - the region codec's shape
    """The part as the ``overworld.path_exits`` region's model: two tuples
    of (pixel Y, pixel X, submap) rows and one of (grid row, column) pairs."""
    return _region_model(
        EXIT_REGION, exit_sections(exits), MapShape.of_parts(exits=exits).exits
    )


def exits_from_model(model) -> bytes:  # noqa: ANN001 - the region codec's shape
    """The region's model packed back into the document's part."""
    return _region_bytes(EXIT_REGION, model)


def level_names_region_model(level_names: bytes) -> tuple[tuple[int, ...], ...]:
    """The part as the ``overworld.level_names`` region's model: one tuple
    of words."""
    return _region_model(
        LEVEL_NAMES_REGION,
        (level_names,),
        MapShape.of_parts(level_names=level_names).level_names,
    )


def level_names_from_model(model) -> bytes:  # noqa: ANN001 - the region codec's shape
    """The region's model packed back into the document's part."""
    return _region_bytes(LEVEL_NAMES_REGION, model)


def translevel_levels_region_model(part: bytes) -> tuple[tuple[int, ...], ...]:
    """The part as the ``overworld.translevel_levels`` region's model: one
    tuple of words."""
    return _region_model(TRANSLEVEL_LEVELS_REGION, (part,), len(part) // 2)


def translevel_levels_from_model(model) -> bytes:  # noqa: ANN001 - codec shape
    """The region's model packed back into the document's part."""
    return _region_bytes(TRANSLEVEL_LEVELS_REGION, model)


@lru_cache(maxsize=4)
def placement_tables(placements: StampPlacements) -> tuple[bytes, bytes]:
    """The entry and pointer tables these placements encode to.

    Derived through the region codec rather than by a copy of its arithmetic,
    so the replay, the preview patch and a save cannot disagree about what
    the placements mean in bytes.
    """
    region = asm_regions.region_for(PLACEMENT_REGION)
    assert isinstance(region, asm_regions.EventStamps)
    # No room: what these have to fit is asked where a save is priced, and a
    # replay has to draw whatever the document holds either way.
    images = region.encode(placements)
    return images[region.entries_role], images[region.pointers_role]


def decoded_placements(entries: bytes, pointers: bytes) -> StampPlacements | None:
    """The placements a capture's tables describe, or ``None`` for tables the
    codec refuses -- a cart whose event system a hijack rebuilt reads as
    "not carried" rather than as an error, exactly like an absent part.
    """
    region = asm_regions.region_for(PLACEMENT_REGION)
    try:
        return region.decode(
            {region.sections[0]: entries, region.sections[1]: pointers}
        )
    except asm_codec.AsmRegionError:
        return None


# -- a capture's tables as document parts -------------------------------------


def warps_part(
    trigger_columns: bytes,
    trigger_rows: bytes,
    landings_x: bytes,
    landings_y: bytes,
) -> bytes | None:
    """The warp tables joined into the document's part, or ``None`` when the
    capture did not carry them whole.

    Whole is the four tables agreeing on a whole number of entries, not a
    count: how many the cartridge has is what the capture just read, and the
    part is what tells the document -- see :class:`MapShape`.
    """
    sections = (trigger_columns, trigger_rows, landings_x, landings_y)
    entries = len(trigger_columns) // 2
    if not entries or any(len(section) != entries * 2 for section in sections):
        return None
    return b"".join(sections)


def exits_part(triggers: bytes, landings: bytes, cells: bytes) -> bytes | None:
    """The exit tables joined into the document's part, or ``None`` --
    :func:`warps_part`'s rule, on this transfer's three tables."""
    entries = len(cells) // 2
    if (
        not entries
        or len(triggers) != entries * 5
        or len(landings) != entries * 5
        or len(cells) != entries * 2
    ):
        return None
    return triggers + landings + cells


def destroy_part(
    before: bytes,
    top: bytes,
    bottom: bytes,
    locations: bytes,
    events: bytes,
    slots: int,
) -> bytes | None:
    """The destroyed-tiles tables joined into the document's part, or ``None``
    when the capture did not carry them whole.

    ``slots`` is how many scan rows the *table* holds, which the capture
    cannot say for itself: the game scans past its own table, so the two
    windows it reads are longer than the tables in them and run on into what
    the bank has next. The part carries the tables; the overread is the
    replay's business -- see
    :func:`~shiny_mushroom.overworld_events.event_snapshot`.
    """
    kinds = (before, top, bottom)
    if slots <= 0 or any(len(kind) != DESTROY_TILES for kind in kinds):
        return None
    if len(locations) < slots * 2 or len(events) < slots:
        return None
    return b"".join(kinds) + locations[: slots * 2] + events[:slots]


def check_part(name: str, part: bytes | None, stride: int, entries: int | None) -> None:
    """Refuse a part that is not this table's shape.

    ``entries`` is the cartridge's count where the caller had one, and the
    part must be exactly that; without one the only claim a part can fail is
    its own format -- a whole number of fixed-width entries. See
    :meth:`~shiny_mushroom.overworld.WorldMap.read`.
    """
    if part is None:
        return
    if entries is not None:
        if len(part) != entries * stride:
            raise ValueError(
                f"the {name} is {entries * stride:#x} bytes on this cartridge, "
                f"not {len(part):#x}"
            )
    elif stride > 1 and len(part) % stride:
        raise ValueError(
            f"the {name} is {stride} bytes an entry, and {len(part):#x} is not "
            f"a whole number of them"
        )


def check_grown_part(
    name: str, part: bytes | None, stride: int, region: str, head: int = 0
) -> None:
    """Refuse a growable part its table's reader could not scan.

    Not the cartridge's count: a table whose scan follows its rows holds
    whatever the last save gave it, and a part is right as long as it is a
    whole number of entries from one up to the reader's reach --
    :func:`table_allows`. ``head`` is what precedes the rows in the part (the
    destroyed-tiles block's ruin kinds). See
    :meth:`~shiny_mushroom.overworld.WorldMap.read`.
    """
    if part is None:
        return
    if len(part) < head or (len(part) - head) % stride:
        raise ValueError(
            f"the {name} is {stride} bytes an entry, and {len(part):#x} is not "
            f"a whole number of them"
        )
    if not table_allows(region, (len(part) - head) // stride):
        raise ValueError(
            f"the {name} holds {(len(part) - head) // stride} entries, which its "
            f"scan cannot reach"
        )


# -- where the warps and exits lead -------------------------------------------
#
# Both transfers are keyed on the player's *position*, not on the tile: the
# tile is the trigger, and Bank04's tables say where each spot leads. The
# tables are document parts -- captured off the cartridge, editable, and
# saved as asm-region fragments -- packed in ROM order:
#
# - ``warps``: eight bytes an entry, across four parallel word tables --
#   trigger grid column with the submap in the high byte, trigger grid row,
#   landing pixel X with the submap in bits 9-12, landing pixel Y. Each
#   direction of a two-way pipe is its own entry, and the Special World's
#   one-way doors are honestly one-way.
# - ``exits``: twelve bytes an entry -- the trigger and landing as five-byte
#   (pixel Y, pixel X, submap) records, then the landing's (grid row, grid
#   column) pairs, which the shipped table deviates from ``pixel >> 4`` on
#   where a landing sits mid-walk.
#
# How many entries either holds is the cartridge's own answer, so every size
# and section boundary below comes from a :class:`MapShape` -- the document's
# own, read off the part it is splitting.
#
# Cells on the stacked picture, submap positions a page down. A destination
# is an ``(x, y)`` pair rather than a cell index: one shipped exit lands a
# row *below* the shared page -- the player walks in from the border -- so
# it may name a cell the tilemap does not have.
#
# The two tables differ in how their bytes are packed and in nothing else the
# map does with them, so each reader and each edit is written for one table
# below and :class:`Transfer` hands the pair to the document, the fields and
# the marks, which are written once.


def warp_sections(warps: bytes) -> tuple[bytes, bytes, bytes, bytes]:
    """The part split back into its four ROM tables, in section order.

    The split is the part's own length: four equal word tables, so a
    cartridge with more warps splits its own longer part correctly without
    anything here being told how many it has.
    """
    each = len(warps) // 4
    return (
        warps[:each],
        warps[each : each * 2],
        warps[each * 2 : each * 3],
        warps[each * 3 :],
    )


def exit_sections(exits: bytes) -> tuple[bytes, bytes, bytes]:
    """The part split back into its three ROM tables, in section order --
    :func:`warp_sections`' rule at this transfer's 5/5/2 strides."""
    entries = len(exits) // 12
    return (
        exits[: entries * 5],
        exits[entries * 5 : entries * 10],
        exits[entries * 10 :],
    )


#: How many bytes one entry takes in each of the warp tables' four sections,
#: and in each of the exit tables' three -- what a :func:`transfer_row` slice
#: is cut at, and the strides :func:`warp_sections` and :func:`exit_sections`
#: split the parts on.
WARP_STRIDES = (2, 2, 2, 2)
EXIT_STRIDES = (5, 5, 2)


def transfer_row(
    sections: tuple[bytes, ...], strides: tuple[int, ...], entry: int
) -> tuple[bytes, ...]:
    """One entry's whole record: its slice of each of the transfer's parallel
    tables, in section order.

    A transfer is a record spread across two, three or four tables, and every
    caller that carries one whole -- the clipboard, an append -- wants all of
    it or none. Which tables and which strides is the transfer's business
    (:data:`WARP_STRIDES`, :data:`EXIT_STRIDES`); cutting the row is the same
    arithmetic either way.
    """
    return tuple(
        section[entry * stride : (entry + 1) * stride]
        for section, stride in zip(sections, strides, strict=True)
    )


def transfer_appended(
    sections: tuple[bytes, ...], row: tuple[bytes, ...], strides: tuple[int, ...]
) -> bytes:
    """The transfer's part with ``row`` added as its last entry -- each
    section with that section's slice of the row on its end, joined back into
    the one part the document keeps.

    The last entry is the one the game's search tries first, in both tables:
    a row appended here answers its cell over any earlier entry standing on
    the same one.
    """
    if len(row) != len(strides) or any(
        len(part) != stride for part, stride in zip(row, strides, strict=True)
    ):
        raise ValueError(f"a transfer row is {strides} bytes, not {row}")
    return b"".join(section + part for section, part in zip(sections, row, strict=True))


def _picture_cell(x: int, y: int, submap: int) -> tuple[int, int]:
    """A grid position on one map, as the stacked picture's cell."""
    return x, y + (PAGE_ROWS if submap else 0)


def _stored_place(x: int, y: int, submap: int) -> str:
    """A landing named on its *stored* map --
    :func:`~shiny_mushroom.overworld_geometry.cell_place`'s reading for the
    transfers, whose tables carry the byte the overlapping viewports make
    undeducible from the cell."""
    where = SUBMAP_NAMES[submap] if submap < len(SUBMAP_NAMES) else f"map {submap}"
    return f"{hexspot(x, y)} on {where}"


def _checked_cell(x: int, y: int) -> None:
    if not (0 <= x < COLUMNS and 0 <= y < ROWS):
        raise ValueError(f"no cell at {hexspot(x, y)}")


# The warps: four parallel word tables.


def warp_trigger(warps: bytes, entry: int) -> tuple[int, int]:
    """Where warp ``entry`` triggers, as a picture ``(x, y)`` cell."""
    trigger = word_at(warps, entry * 2)
    row = word_at(warps, MapShape.of_parts(warps=warps).warp_rows_at + entry * 2)
    return _picture_cell(trigger & 0xFF, row, trigger >> 8)


def warp_trigger_submap(warps: bytes, entry: int) -> int:
    """Which map warp ``entry``'s trigger stands on -- the stored byte, not
    a derivation: the submap viewports overlap, and the shipped table names
    Vanilla Dome for a cell the nearest camera would call the Forest's."""
    return word_at(warps, entry * 2) >> 8


def warp_landing(warps: bytes, entry: int) -> tuple[int, int]:
    """Where warp ``entry`` lands, as a picture ``(x, y)`` cell."""
    shape = MapShape.of_parts(warps=warps)
    packed = word_at(warps, shape.warp_x_at + entry * 2)
    pixel_y = word_at(warps, shape.warp_y_at + entry * 2)
    return _picture_cell((packed & 0x1FF) >> 4, pixel_y >> 4, (packed >> 9) & 0x0F)


def warp_landing_submap(warps: bytes, entry: int) -> int:
    """Which map warp ``entry`` lands on -- the stored bits, which in the
    viewport overlaps can honestly differ from the nearest camera's answer."""
    at = MapShape.of_parts(warps=warps).warp_x_at
    return (word_at(warps, at + entry * 2) >> 9) & 0x0F


def warp_landing_place(warps: bytes, entry: int) -> str:
    """Where warp ``entry`` lands, named on the landing's stored map."""
    x, y = warp_landing(warps, entry)
    return _stored_place(x, y, warp_landing_submap(warps, entry))


def _warp_retargeted(warps: bytes, entry: int, x: int, y: int) -> bytes:
    """The part with warp ``entry`` landing on the cell at ``(x, y)``.

    The landing is the node's center pixel, with the submap decided the way
    :func:`~shiny_mushroom.overworld_geometry.spawn_for_cell` decides one --
    the nearest camera, since the viewports overlap.
    """
    shape = MapShape.of_parts(warps=warps)
    landing = spawn_for_cell(x, y)
    changed = bytearray(warps)
    at = shape.warp_x_at + entry * 2
    changed[at : at + 2] = (landing.x | (landing.submap << 9)).to_bytes(2, "little")
    at = shape.warp_y_at + entry * 2
    changed[at : at + 2] = landing.y.to_bytes(2, "little")
    return bytes(changed)


def _warp_trigger_moved(warps: bytes, entry: int, x: int, y: int) -> bytes:
    """The part with warp ``entry`` triggering on the cell at ``(x, y)``.

    The stored submap follows the page, not the viewport
    (:func:`~shiny_mushroom.overworld_geometry.trigger_submap`): a move within
    the submap half keeps the entry's own submap -- the viewports overlap, so
    deriving one could silently rename the map the shipped table chose -- and
    only a move onto the half whose byte cannot be right picks a new one
    (main page forces the main map; a main-map entry moved onto the submap
    half starts from the nearest camera, correctable through
    :func:`_warp_trigger_mapped`).
    """
    _checked_cell(x, y)
    submap = trigger_submap(warp_trigger_submap(warps, entry), x, y)
    changed = bytearray(warps)
    changed[entry * 2 : entry * 2 + 2] = (x | (submap << 8)).to_bytes(2, "little")
    at = MapShape.of_parts(warps=warps).warp_rows_at + entry * 2
    changed[at : at + 2] = (y % PAGE_ROWS).to_bytes(2, "little")
    return bytes(changed)


def _warp_trigger_mapped(warps: bytes, entry: int, submap: int) -> bytes:
    """The part with warp ``entry``'s trigger standing on ``submap``.

    The trigger's grid position stays; which page of the picture the cell
    is on follows the map, since submap zero *is* the main page.
    """
    changed = bytearray(warps)
    changed[entry * 2 + 1] = submap
    return bytes(changed)


# The path exits: two tables of five-byte records, and one of grid pairs.


def _exit_record(exits: bytes, at: int) -> tuple[int, int]:
    """The picture cell the five-byte exit record at ``at`` names.

    The record is (pixel Y, pixel X, submap) in that order, and both the
    trigger and the landing sections hold it -- which is why the offset is
    the argument and the section is the caller's.
    """
    return _picture_cell(
        word_at(exits, at + 2) >> 4, word_at(exits, at) >> 4, exits[at + 4]
    )


def exit_trigger(exits: bytes, entry: int) -> tuple[int, int]:
    """Where path exit ``entry`` triggers, as a picture ``(x, y)`` cell."""
    return _exit_record(exits, entry * 5)


def exit_trigger_submap(exits: bytes, entry: int) -> int:
    """Which map path exit ``entry``'s trigger stands on -- the stored byte,
    on :func:`warp_trigger_submap`'s terms."""
    return exits[entry * 5 + 4]


def exit_landing(exits: bytes, entry: int) -> tuple[int, int]:
    """Where exit ``entry`` lands, as a picture ``(x, y)`` cell -- from the
    landing pixels, which is where the walk-in actually shows the player."""
    at = MapShape.of_parts(exits=exits).exit_landings_at + entry * 5
    return _exit_record(exits, at)


def exit_landing_place(exits: bytes, entry: int) -> str:
    """Where exit ``entry`` lands, named on the landing's stored map."""
    x, y = exit_landing(exits, entry)
    at = MapShape.of_parts(exits=exits).exit_landings_at
    return _stored_place(x, y, exits[at + entry * 5 + 4])


def _exit_retargeted(exits: bytes, entry: int, x: int, y: int) -> bytes:
    """The part with path exit ``entry`` landing on the cell at ``(x, y)``.

    The landing position is the node's center like a warp's, and the grid
    pair follows it as ``pixel >> 4`` -- the shipped rows that deviate stay
    as they are until retargeted.
    """
    shape = MapShape.of_parts(exits=exits)
    landing = spawn_for_cell(x, y)
    changed = bytearray(exits)
    at = shape.exit_landings_at + entry * 5
    changed[at : at + 2] = landing.y.to_bytes(2, "little")
    changed[at + 2 : at + 4] = landing.x.to_bytes(2, "little")
    changed[at + 4] = landing.submap
    at = shape.exit_cells_at + entry * 2
    changed[at] = landing.y >> 4
    changed[at + 1] = landing.x >> 4
    return bytes(changed)


def _exit_trigger_moved(exits: bytes, entry: int, x: int, y: int) -> bytes:
    """The part with path exit ``entry`` triggering on the cell at ``(x, y)``.

    The trigger is matched against the walking player's *exact* pixel
    position, and where inside the cell that pixel falls depends on the path
    the player arrives by -- the shipped rows carry both conventions -- so
    the entry keeps its own sub-cell offsets and only the cell moves. The
    stored submap follows :func:`_warp_trigger_moved`'s rule.
    """
    _checked_cell(x, y)
    at = entry * 5
    pixel_y, pixel_x = word_at(exits, at), word_at(exits, at + 2)
    submap = trigger_submap(exits[at + 4], x, y)
    changed = bytearray(exits)
    changed[at : at + 2] = (((y % PAGE_ROWS) << 4) | (pixel_y & 0xF)).to_bytes(
        2, "little"
    )
    changed[at + 2 : at + 4] = ((x << 4) | (pixel_x & 0xF)).to_bytes(2, "little")
    changed[at + 4] = submap
    return bytes(changed)


def _exit_trigger_mapped(exits: bytes, entry: int, submap: int) -> bytes:
    """The part with path exit ``entry``'s trigger standing on ``submap`` --
    :func:`_warp_trigger_mapped`'s contract."""
    changed = bytearray(exits)
    changed[entry * 5 + 4] = submap
    return bytes(changed)


@dataclass(frozen=True)
class Transfer:
    """One transfer table's format: how its part is read, and how an entry
    of it is edited, all over the bare bytes of the part.

    A descriptor rather than two copies of everything downstream. The two
    tables are packed differently -- four parallel word tables against three
    byte-record ones -- and that difference is kept in the readers and
    editors this holds; what the document, the fields and the map's marks do
    with an entry is the same on either, so each is written once and handed
    the table. The document's own methods take one of these and answer with a
    new document (:meth:`~shiny_mushroom.overworld.WorldMap.transfer_row` and
    its siblings); everything here is bytes in, bytes or facts out.
    """

    #: The :class:`~shiny_mushroom.overworld.WorldMap` attribute the part is
    #: carried as -- ``warps`` or ``exits``.
    part: str
    #: What one row is called in a status line or a heading: ``warp $05``.
    noun: str
    #: How the transfer is said to happen -- ``warps`` or ``exits`` -- for a
    #: readout of where a trigger cell leads: "warps to ...".
    verb: str
    #: What the whole part is called where a refusal names it.
    tables: str
    #: The :mod:`smw_tools.asm_regions` region the table's bytes are the ROM
    #: image of -- what an added row is priced against and held to.
    region: str
    #: How many bytes one entry takes in each of the part's sections.
    strides: tuple[int, ...]
    #: The part split into its sections, in table order.
    sections: Callable[[bytes], tuple[bytes, ...]]
    #: Whether the game reads this table at all for a player standing on a
    #: Map16 tile: an entry parked anywhere else is a row that can never fire.
    fires: Callable[[int], bool]
    trigger: Callable[[bytes, int], tuple[int, int]]
    trigger_submap: Callable[[bytes, int], int]
    landing: Callable[[bytes, int], tuple[int, int]]
    landing_place: Callable[[bytes, int], str]
    #: The part with an entry landing on a cell, triggering on a cell, and
    #: standing on a submap -- ``(part, entry, x, y)`` for the first two,
    #: ``(part, entry, submap)`` for the last.
    retargeted: Callable[[bytes, int, int, int], bytes]
    trigger_moved: Callable[[bytes, int, int, int], bytes]
    trigger_mapped: Callable[[bytes, int, int], bytes]

    @property
    def stride(self) -> int:
        """How many bytes one entry takes across every section."""
        return sum(self.strides)

    @property
    def stock(self) -> int:
        """How many entries the shipped cartridge's table holds."""
        return getattr(STOCK_SHAPE, self.part)

    def entries(self, part: bytes) -> int:
        """How many entries ``part`` holds -- its length over the stride."""
        return len(part) // self.stride

    def row(self, part: bytes, entry: int) -> tuple[bytes, ...]:
        """Entry ``entry``'s whole record -- :func:`transfer_row` on this
        table's sections."""
        return transfer_row(self.sections(part), self.strides, entry)

    def appended(self, part: bytes, row: tuple[bytes, ...]) -> bytes:
        """``part`` with ``row`` as its last entry -- :func:`transfer_appended`
        on this table's sections."""
        return transfer_appended(self.sections(part), row, self.strides)

    def deleted(self, part: bytes, entry: int) -> bytes:
        """``part`` with ``entry`` taken out of every section, the later
        entries closing up."""
        kept = []
        for section, stride in zip(self.sections(part), self.strides, strict=True):
            held = bytearray(section)
            del held[entry * stride : (entry + 1) * stride]
            kept.append(bytes(held))
        return b"".join(kept)

    def triggers(self, part: bytes) -> tuple[tuple[int, int], ...]:
        """Every entry's trigger cell, in table order. Cached: the panel asks
        which entry a cell triggers on every cursor move, and the table does
        not move under it."""
        return _transfer_triggers(self, part)

    def links(self, part: bytes) -> Mapping[int, tuple[int, int]]:
        """Every entry's link: trigger cell index to destination ``(x, y)``
        cell.

        The game searches its tables from the last entry down and takes the
        first match, so a later entry shadows an earlier one at the same spot
        -- which insertion order reproduces here.
        """
        return _transfer_links(self, part)

    def entry_at(self, part: bytes, index: int) -> int | None:
        """The entry triggered standing on cell ``index``, or ``None`` -- the
        highest matching entry, as the game's own search answers."""
        spot = cell_at(index)
        found = self.triggers(part)
        for entry in reversed(range(len(found))):
            if found[entry] == spot:
                return entry
        return None


@lru_cache(maxsize=16)
def _transfer_triggers(transfer: Transfer, part: bytes) -> tuple[tuple[int, int], ...]:
    return tuple(
        transfer.trigger(part, entry) for entry in range(transfer.entries(part))
    )


@lru_cache(maxsize=16)
def _transfer_links(transfer: Transfer, part: bytes) -> Mapping[int, tuple[int, int]]:
    links: dict[int, tuple[int, int]] = {}
    for entry, (x, y) in enumerate(transfer.triggers(part)):
        if 0 <= x < COLUMNS and 0 <= y < ROWS:
            links[cell_index(x, y)] = transfer.landing(part, entry)
    return links


def _fires_warp(tile: int) -> bool:
    """Whether the warp handler reads its table standing on ``tile``: a star
    or a pipe."""
    return tile == STAR_TILE or tile in PIPE_TILES


def _fires_exit(tile: int) -> bool:
    """Whether the path-exit handler reads its table standing on ``tile``:
    one that steps off the map."""
    return tile in MAP_EXIT_TILES


#: The star and pipe warps: four parallel word tables, eight bytes an entry.
WARPS = Transfer(
    part="warps",
    noun="warp",
    verb="warps",
    tables="warp tables",
    region=WARP_REGION,
    strides=WARP_STRIDES,
    sections=warp_sections,
    fires=_fires_warp,
    trigger=warp_trigger,
    trigger_submap=warp_trigger_submap,
    landing=warp_landing,
    landing_place=warp_landing_place,
    retargeted=_warp_retargeted,
    trigger_moved=_warp_trigger_moved,
    trigger_mapped=_warp_trigger_mapped,
)

#: The path exits: two tables of five-byte records and one of grid pairs,
#: twelve bytes an entry.
EXITS = Transfer(
    part="exits",
    noun="path exit",
    verb="exits",
    tables="exit tables",
    region=EXIT_REGION,
    strides=EXIT_STRIDES,
    sections=exit_sections,
    fires=_fires_exit,
    trigger=exit_trigger,
    trigger_submap=exit_trigger_submap,
    landing=exit_landing,
    landing_place=exit_landing_place,
    retargeted=_exit_retargeted,
    trigger_moved=_exit_trigger_moved,
    trigger_mapped=_exit_trigger_mapped,
)

#: Both transfers, in the order the map draws them.
TRANSFERS = (WARPS, EXITS)


def warp_links(warps: bytes) -> Mapping[int, tuple[int, int]]:
    """Every warp's link -- :meth:`Transfer.links` for :data:`WARPS`."""
    return WARPS.links(warps)


def exit_links(exits: bytes) -> Mapping[int, tuple[int, int]]:
    """Every path exit's link -- :meth:`Transfer.links` for :data:`EXITS`."""
    return EXITS.links(exits)


def warp_entry_at(warps: bytes, index: int) -> int | None:
    """The warp entry triggered standing on cell ``index``, or ``None`` --
    :meth:`Transfer.entry_at` for :data:`WARPS`."""
    return WARPS.entry_at(warps, index)


def exit_entry_at(exits: bytes, index: int) -> int | None:
    """The path-exit entry triggered at cell ``index``, or ``None`` --
    :meth:`Transfer.entry_at` for :data:`EXITS`."""
    return EXITS.entry_at(exits, index)
