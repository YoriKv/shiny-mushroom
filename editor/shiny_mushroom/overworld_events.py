"""The overworld's load-time event replay, ported for display.

The game replays every flagged event on every overworld load, in the order of
the event numbers: pass 1 walks the Layer 1 side -- the single-tile
substitution, then the destroyed-castle check, then the silent offscreen tiles
-- and pass 2 stamps the 6x6/2x2 sheet blocks into Layer 2. This is that
replay. It reads the snapshot's tables, with the document's own standing in
wherever it carries them (:func:`event_snapshot` -- the placements, the
silent block, the destroyed tiles, the substitution tables) and the stamp
sheets from the document as well, so an edit to any of them previews
everywhere it is used. What the capture alone can say -- the ROM past the
destroy block that its scan over-reads -- stays the capture's.

What the port deliberately reproduces includes the game's own oddities: the
destroy scan reads past its table (a shipped off-by-$8), a substitution match
at pair $15 writes the next cell too, and the silent scan applies every
matching entry. What it cannot see it skips: a glitch entry naming a location
off the map writes nothing here, where the game would corrupt RAM.

Beside the replay: what one event touches, lights and misses on the map --
the events view's questions -- and the index from every stamped Layer 2 entry
back to the sheet byte and event behind it, which is what a click on the view
resolves through. The document is :class:`~shiny_mushroom.overworld.WorldMap`;
the ui side is :mod:`shiny_mushroom.ui.overworld_events`.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import replace
from functools import lru_cache
from typing import TYPE_CHECKING

from shiny_mushroom.overworld_geometry import (
    LAYER2_SIDE,
    LAYER2_SIZE,
    PAGE_ROWS,
    SHEETS_SIZE,
    TILEMAP_SIZE,
    block_side,
    cell_at,
    layer2_at,
    layer2_index,
)
from shiny_mushroom.overworld_regions import (
    DESTROY_TWO_CELL,
    SWAP_DOUBLED_PAIR,
    MapShape,
    StampPlacements,
    destroy_sections,
    placement_tables,
    silent_sections,
    swap_sections,
    word_at,
)
from shiny_mushroom.overworld_render import changed_cells, changed_layer2

if TYPE_CHECKING:
    from shiny_mushroom.overworld import WorldMap
    from shiny_mushroom.overworld_snapshot import OverworldSnapshot

#: How many events the overworld load replays: ``$00``-``$6E``.
REPLAYED_EVENTS = 0x6F


def _stamp_walk(destination: int, source: int) -> Iterable[tuple[int, int]]:
    """One sheet block's writes, as ``(layer2 entry index, sheet offset)``
    pairs.

    ``destination`` is the entry table's byte offset into the Layer 2 buffer;
    ``source`` decides the sheet block's size by the ``$900`` threshold. The walk is
    row-major through :func:`~shiny_mushroom.overworld_geometry.layer2_index`,
    which is the same arrangement the game's page-carry arithmetic steps
    through -- implemented via the geometry rather than re-porting the
    carries, so the two cannot disagree.

    Out-of-range table data is **skipped, not reproduced**: a tile carried
    off a page's edge (the game's carry wraps it into the next page or off
    the buffer entirely), a sheet offset past ``$D00`` (the game reads
    whatever ROM follows the sheets), and a destination outside the buffer
    all yield nothing. Vanilla's tables stay in range -- the byte-exact
    replay probe is the proof -- so the divergence only shows against a
    hacked table, and drawing nothing beats drawing an invented answer.
    """
    if not 0 <= destination < LAYER2_SIZE:
        return
    side = block_side(source)
    tx0, ty0, submap_area = layer2_at(destination // 2)
    offset = source
    for row in range(side):
        for column in range(side):
            tx, ty = tx0 + column, ty0 + row
            if tx < LAYER2_SIDE and ty < LAYER2_SIDE and offset < SHEETS_SIZE:
                yield layer2_index(tx, ty, submap_area), offset
            offset += 1


def _pass2_entries(entries: bytes, pointers: bytes, event: int) -> range:
    """Event ``event``'s slice of the entry table, as entry indices.

    Clipped to entries the table actually holds, so a corrupt pointer names
    nothing rather than reading past the capture -- which is why every walk of
    the table starts here rather than from the pointer pair itself.
    """
    if (event + 2) * 2 > len(pointers):
        return range(0)
    held = len(entries) // 4
    return range(
        min(word_at(pointers, event * 2), held),
        min(word_at(pointers, (event + 1) * 2), held),
    )


def _pass2_stamps(
    entries: bytes, pointers: bytes, event: int, rows: int | None = None
) -> Iterable[tuple[int, int, int]]:
    """Event ``event``'s pass-2 writes, as ``(entry, layer2 index, sheet
    offset)`` triples in table order.

    :func:`_pass2_entries`' clipped slice unpacked into ``(source,
    destination)`` and walked by :func:`_stamp_walk` -- the four things that
    replay, preview, highlight or hit-test a placement all read the table this
    way, so they cannot disagree about what an event places. ``rows`` stops
    after that many entry-table rows, for the animation mid-reveal.
    """
    found = _pass2_entries(entries, pointers, event)
    if rows is not None:
        found = found[: max(rows, 0)]
    for entry in found:
        source = word_at(entries, entry * 4)
        destination = word_at(entries, entry * 4 + 2)
        for index, offset in _stamp_walk(destination, source):
            yield entry, index, offset


def _write_stamp(
    l2: bytearray, sheets: bytes, props: bytes, index: int, offset: int
) -> None:
    """One stamped Layer 2 entry written into ``l2``.

    Skipped where the buffer is short of it: a synthetic snapshot may carry
    less than :data:`~shiny_mushroom.overworld_geometry.LAYER2_SIZE`, and a
    replay is a picture, not a claim about memory the document does not hold.
    """
    at = index * 2
    if at + 1 < len(l2):
        l2[at] = sheets[offset]
        l2[at + 1] = props[offset]


def _substitute(l1: bytearray, snapshot: OverworldSnapshot, event: int) -> None:
    """Pass 1's single-tile substitution, match at pair $15 doubled.

    A location of zero is **not** "no location": ``CODE_04DA49`` loads the
    table entry and scans unconditionally, so a zero-location event reads
    cell 0 and substitutes it if it matches a from-tile. Vanilla's cell 0
    never matches, which is the only reason the difference is invisible on
    the shipped map -- an edited map with a changeable tile there changes on
    the console, so it must change here too.
    """
    index = _subs_location(snapshot, event)
    if index is None or index >= len(l1):
        return
    current = l1[index]
    for pair in range(len(snapshot.event_l1_from) - 1, -1, -1):
        if snapshot.event_l1_from[pair] == current:
            l1[index] = snapshot.event_l1_to[pair]
            if pair == SWAP_DOUBLED_PAIR and index + 1 < len(l1):
                l1[index + 1] = snapshot.event_l1_to[pair]
            return


def _subs_location(snapshot: OverworldSnapshot, event: int) -> int | None:
    """The cell ``event``'s pass-1 substitution aims at, or ``None`` for an
    event past the location table -- zero included, since the game scans
    cell 0 for it (:func:`_substitute`)."""
    locations = snapshot.event_l1_locations
    if (event + 1) * 2 > len(locations):
        return None
    return word_at(locations, event * 2)


def _destroy_location(snapshot: OverworldSnapshot, event: int) -> int | None:
    """The cell the destroyed-tile check crushes for ``event``, or ``None``
    when no slot names it: the game's scan walks its window from the end, so
    the last slot holding the event is the one that counts."""
    table = snapshot.destroy_events
    slot = next(
        (found for found in range(len(table) - 1, -1, -1) if table[found] == event),
        None,
    )
    if slot is None or (slot + 1) * 2 > len(snapshot.destroy_locations):
        return None
    return word_at(snapshot.destroy_locations, slot * 2)


def _destroy(l1: bytearray, snapshot: OverworldSnapshot, event: int) -> None:
    """The destroyed-tile check: a castle crushed at load, two cells tall
    for the taller ruins."""
    location = _destroy_location(snapshot, event)
    if location is None or location >= len(l1):
        return
    before = snapshot.destroy_before
    tile = next(
        (
            found
            for found in range(len(before) - 1, -1, -1)
            if before[found] == l1[location]
        ),
        None,
    )
    if tile is None:
        return
    if tile >= DESTROY_TWO_CELL:
        l1[location] = snapshot.destroy_top[tile]
        location += 0x10
        if location >= len(l1):
            return
    l1[location] = snapshot.destroy_bottom[tile]


def _silent(
    l1: bytearray,
    l2: bytearray,
    snapshot: OverworldSnapshot,
    sheets: bytes,
    props: bytes,
    event: int,
) -> None:
    """The offscreen tiles a flagged event places with no animation --
    every matching entry, a Layer 1 write or a stamped sheet block each."""
    block = snapshot.silent_tiles
    if len(block) < 6:
        return
    numbers, layers, locations, tile_numbers = silent_sections(block)
    for found in range(len(numbers) - 1, -1, -1):
        if numbers[found] != event:
            continue
        location = word_at(locations, found * 2)
        tile = word_at(tile_numbers, found * 2)
        if layers[found] & 1:
            for index, offset in _stamp_walk(location, tile):
                _write_stamp(l2, sheets, props, index, offset)
        elif location < len(l1):
            l1[location] = tile & 0xFF


def apply_events(
    tiles: bytes,
    layer2: bytes,
    snapshot: OverworldSnapshot,
    sheets: bytes,
    props: bytes,
    events: Iterable[int],
) -> tuple[bytes, bytes]:
    """Both tilemaps with the given events replayed, in the game's order.

    Returns the **input objects** when nothing changed -- the identity
    contract every diff downstream keys off.
    """
    chosen = [event for event in sorted(set(events)) if 0 <= event < REPLAYED_EVENTS]
    l1 = bytearray(tiles)
    l2 = bytearray(layer2)
    # Pass 2 first: the game runs it when the Layer 2 buffer is built -- at
    # file select -- and pass 1 afterwards, in the overworld load itself. So
    # a silent tile's sheet block lands ON TOP of pass 2's where they overlap.
    for event in chosen:
        for _entry, index, offset in _pass2_stamps(
            snapshot.event_entries, snapshot.event_pointers, event
        ):
            _write_stamp(l2, sheets, props, index, offset)
    for event in chosen:
        _substitute(l1, snapshot, event)
        _destroy(l1, snapshot, event)
        _silent(l1, l2, snapshot, sheets, props, event)
    out_tiles = tiles if l1 == tiles else bytes(l1)
    out_layer2 = layer2 if l2 == layer2 else bytes(l2)
    return out_tiles, out_layer2


def event_snapshot(document: WorldMap, snapshot: OverworldSnapshot):
    """``snapshot`` with the document's placements standing in.

    Everything placement-shaped -- the replay, :func:`stamp_index`, the hit-tests
    behind it -- reads the capture's entry and pointer tables. A document
    that carries placements is ahead of that capture, so its consumers are
    handed a snapshot whose tables are the document's own, and every one of
    them stays a pure function of bytes. The capture's object comes back
    unchanged when the document carries nothing or agrees with it, keeping
    the caches downstream warm.
    """
    changes: dict[str, bytes] = {}
    if document.events:
        entries, pointers = placement_tables(document.events)
        if entries != snapshot.event_entries or pointers != snapshot.event_pointers:
            changes["event_entries"] = entries
            changes["event_pointers"] = pointers
    if document.silent and document.silent != snapshot.silent_tiles:
        changes["silent_tiles"] = document.silent
    if document.subs and document.subs != snapshot.event_l1_locations:
        changes["event_l1_locations"] = document.subs
    if document.swaps:
        before, after = swap_sections(document.swaps)
        if before != snapshot.event_l1_from:
            changes["event_l1_from"] = before
        if after != snapshot.event_l1_to:
            changes["event_l1_to"] = after
    if document.destroy:
        # The capture's two slot windows are what the game's scans read. On a
        # stock cartridge that is the table and `destroy_overread` entries
        # past it: the location words run on into the event numbers, and the
        # event numbers into whatever the bank has next. The document owns
        # the block, so its own bytes stand in for the whole of the location
        # window -- its tail is the event table -- and for the head of the
        # event window, whose tail past the block only the ROM has, so it
        # stays the capture's. On a cartridge whose build binds the scans to
        # the table there is no overread and the windows are the document's
        # rows alone: a deleted slot leaves no stale byte behind for the
        # replay to find first.
        shape = MapShape.of_parts(destroy=document.destroy)
        before, top, bottom, *_rest = destroy_sections(document.destroy)
        run = document.destroy[shape.destroy_locations_at :]
        overread = snapshot.destroy_overread
        past = snapshot.destroy_events[-overread:] if overread else b""
        for name, window in (
            ("destroy_before", before),
            ("destroy_top", top),
            ("destroy_bottom", bottom),
            ("destroy_locations", run),
            ("destroy_events", run[shape.destroy * 2 :] + past),
        ):
            if window != getattr(snapshot, name):
                changes[name] = window
    if not changes:
        return snapshot
    return replace(snapshot, **changes)


def replayed(
    document: WorldMap, snapshot: OverworldSnapshot, events: Iterable[int]
) -> tuple[bytes, bytes]:
    """The document's map with events replayed: what the events view shows.

    The stamp sheets and placements come from the **document** where it
    carries them, so an edited sheet block previews everywhere it is used
    and a moved placement previews where it moved to; what it does not carry falls back
    to the capture's baselines.
    """
    snapshot = event_snapshot(document, snapshot)
    return apply_events(
        document.tiles,
        document.layer2 or snapshot.layer2,
        snapshot,
        document.sheets or snapshot.event_sheets,
        document.sheet_props or snapshot.event_sheet_props,
        events,
    )


def replayed_steps(
    document: WorldMap, snapshot: OverworldSnapshot, event: int, steps: int
) -> tuple[bytes, bytes]:
    """The document's map mid-animation: ``event`` alone, stopped just after
    its ``steps``-th placement lands.

    What the screen shows at that moment of the reveal, in the game's own
    order: the demolition the event writes before any placement, then the first
    ``steps`` rows in table order. The Layer 1 substitution and the silent
    tiles run *after* the animation, so they are deliberately absent --
    which is why ``steps`` past the event's last row is not the same picture
    as :func:`replayed` with the event whole. Sources follow the document
    exactly as :func:`replayed`'s do.
    """
    snapshot = event_snapshot(document, snapshot)
    sheets = document.sheets or snapshot.event_sheets
    props = document.sheet_props or snapshot.event_sheet_props
    tiles = document.tiles
    layer2 = document.layer2 or snapshot.layer2
    l1 = bytearray(tiles)
    l2 = bytearray(layer2)
    if 0 <= event < REPLAYED_EVENTS:
        _destroy(l1, snapshot, event)
        for _entry, index, offset in _pass2_stamps(
            snapshot.event_entries, snapshot.event_pointers, event, steps
        ):
            _write_stamp(l2, sheets, props, index, offset)
    out_tiles = tiles if l1 == tiles else bytes(l1)
    out_layer2 = layer2 if l2 == layer2 else bytes(l2)
    return out_tiles, out_layer2


def placement_count(events: StampPlacements) -> int:
    """How many entry-table rows these placements are -- what a meter
    holds against :data:`~shiny_mushroom.overworld_regions.PLACEMENT_BUDGET`."""
    return sum(len(event) for event in events)


# -- what one event does to the map -------------------------------------------


def event_touched_tiles(
    document: WorldMap, snapshot: OverworldSnapshot, event: int
) -> tuple[int, ...]:
    """The Layer 2 words ``event`` changes when it runs alone on the
    document's map -- the focused view's own picture, where every other
    event is left unrun, so nothing of this event's is hidden or set up by
    another's. A changed Layer 1 cell counts as its four Layer 2 cells, so
    the one answer covers both layers on the grid sheet blocks land on --
    16x16 cells would light a halo of untouched words around every
    unaligned sheet block."""
    if not 0 <= event < REPLAYED_EVENTS:
        raise ValueError(f"no event {event:#x} to replay")
    with_it = replayed(document, snapshot, (event,))
    without = replayed(document, snapshot, ())
    tiles = set(changed_layer2(without[1], with_it[1]))
    for cell in changed_cells(without[0], with_it[0]):
        tiles.update(_cell_tiles(cell))
    return tuple(sorted(tiles))


def _cell_tiles(cell: int) -> tuple[int, ...]:
    """A Map16 cell as its four Layer 2 cells -- the sheet blocks' grid."""
    x, y = cell_at(cell)
    submap_area = y >= PAGE_ROWS
    tx, ty = x * 2, (y % PAGE_ROWS) * 2
    return tuple(
        layer2_index(tx + dx, ty + dy, submap_area)
        for dy in range(2)
        for dx in range(2)
    )


def event_highlight_tiles(
    document: WorldMap, snapshot: OverworldSnapshot, event: int
) -> tuple[int, ...]:
    """The 8x8 tiles the focused view lights for ``event``: everything its
    lone replay changes, plus the **whole footprint** of every sheet block
    it stamps -- placements and silent slots, and a silent Layer 1
    write's cell. A sheet block is one thing, so a byte of it that happens to
    equal the base lights with the rest rather than reading as a hole.

    The conditional mechanisms -- pass 1's substitution and the
    destroyed-tile check -- stay diff-only: whether they write at all is
    decided by the map's own tile, and lighting their target while nothing
    fires would claim a cell the event does not change.
    """
    tiles = set(event_touched_tiles(document, snapshot, event))
    shot = event_snapshot(document, snapshot)
    tiles.update(
        index
        for _entry, index, _offset in _pass2_stamps(
            shot.event_entries, shot.event_pointers, event
        )
    )
    numbers, layers, locations, tile_numbers = silent_sections(shot.silent_tiles)
    for slot, number in enumerate(numbers):
        if number == event:
            location = word_at(locations, slot * 2)
            if layers[slot] & 1:
                tiles.update(
                    index
                    for index, _offset in _stamp_walk(
                        location, word_at(tile_numbers, slot * 2)
                    )
                )
            elif location < TILEMAP_SIZE:
                tiles.update(_cell_tiles(location))
    return tuple(sorted(tiles))


def event_missed_tiles(
    document: WorldMap, snapshot: OverworldSnapshot, event: int
) -> tuple[int, ...]:
    """The conditional targets ``event`` aims at and misses on this map:
    the pass-1 substitution's cell when its tile matches no from-entry, and
    the destroyed-tile check's cell when its tile is no ruin's before-tile.
    The focused view tints these rather than lighting them plainly -- the
    event names the cell, but running it here would change nothing.

    A substitution location of zero is skipped: the table's idle value,
    which the game does scan (cell 0 never matches on the shipped map), but
    tinting cell (0, 0) for every idle event would read as information
    while carrying none -- and a zero-location substitution that *fires*
    is the diff's to report.
    """
    if not 0 <= event < REPLAYED_EVENTS:
        raise ValueError(f"no event {event:#x} to replay")
    shot = event_snapshot(document, snapshot)
    l1 = bytearray(document.tiles)
    missed: set[int] = set()
    index = _subs_location(shot, event)
    if index is not None and 0 < index < len(l1):
        if l1[index] in shot.event_l1_from:
            # Fired -- apply it, so the destroy check below reads the tile
            # the game's own per-event sequence would.
            _substitute(l1, shot, event)
        else:
            missed.update(_cell_tiles(index))
    location = _destroy_location(shot, event)
    if location is not None and location < len(l1):
        if l1[location] not in shot.destroy_before:
            missed.update(_cell_tiles(location))
    return tuple(sorted(missed))


# -- from a stamped Layer 2 word back to its sheet byte ----------------------


def _chosen_events(events: Iterable[int] | None) -> tuple[int, ...]:
    """``events`` as a replay-ordered cache key: every replayed event when
    ``None``, else the valid ones ascending -- :func:`apply_events`' order."""
    if events is None:
        return tuple(range(REPLAYED_EVENTS))
    return tuple(event for event in sorted(set(events)) if 0 <= event < REPLAYED_EVENTS)


def stamp_index(
    snapshot: OverworldSnapshot, events: Iterable[int] | None = None
) -> Mapping[int, tuple[int, int, int]]:
    """Every stamped Layer 2 entry, mapped back to the sheet byte behind it.

    ``{layer2 entry index: (event, entry, sheet offset)}``, built in replay
    order so the **last writer wins** -- which is what the player would see,
    and therefore what a click on the events view should select. Only the
    given ``events`` count (every one for ``None``), so a focused view's
    clicks resolve against the events it actually replays. A silent tile's
    sheet block has no placement and carries ``entry = -1 - slot`` instead,
    so a click on one resolves to the slot.
    """
    return _stamp_index(
        snapshot.event_entries,
        snapshot.event_pointers,
        snapshot.silent_tiles,
        _chosen_events(events),
    )


@lru_cache(maxsize=4)
def _stamp_index(
    entries: bytes, pointers: bytes, silent: bytes, shown: tuple[int, ...]
) -> dict[int, tuple[int, int, int]]:
    found: dict[int, tuple[int, int, int]] = {}
    # Pass 2 first and silent tiles after, matching :func:`apply_events`'
    # replay order, so an overlap resolves to the byte the player would see.
    for event in shown:
        for entry, index, offset in _pass2_stamps(entries, pointers, event):
            found[index] = (event, entry, offset)
    if len(silent) >= 6:
        numbers, layers, locations, tile_numbers = silent_sections(silent)
        for event in shown:
            for slot in range(len(numbers) - 1, -1, -1):
                if numbers[slot] != event or not layers[slot] & 1:
                    continue
                for index, offset in _stamp_walk(
                    word_at(locations, slot * 2), word_at(tile_numbers, slot * 2)
                ):
                    found[index] = (event, -1 - slot, offset)
    return found


def stamp_uses(
    snapshot: OverworldSnapshot, events: Iterable[int] | None = None
) -> Mapping[int, tuple[int, ...]]:
    """Every used sheet byte, mapped to the Layer 2 entries it shows at.

    The inverse of :func:`stamp_index`, over its last-writer answers within
    the same ``events`` set: an entry appears under the sheet offset the
    player would actually see there, so editing that byte repaints exactly
    these places. Cached on the same inputs as the index -- the hover status
    line and the selection ants ask on every cursor move.
    """
    return _stamp_uses(
        snapshot.event_entries,
        snapshot.event_pointers,
        snapshot.silent_tiles,
        _chosen_events(events),
    )


@lru_cache(maxsize=4)
def _stamp_uses(
    entries: bytes, pointers: bytes, silent: bytes, shown: tuple[int, ...]
) -> dict[int, tuple[int, ...]]:
    uses: dict[int, list[int]] = {}
    for destination, (_event, _entry, offset) in _stamp_index(
        entries, pointers, silent, shown
    ).items():
        uses.setdefault(offset, []).append(destination)
    return {offset: tuple(sorted(found)) for offset, found in uses.items()}
