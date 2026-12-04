"""What the properties panel says about a world-map cell, and the
cross-checks the game itself never makes.

Both read the document as edited -- the translevel scan recomputed, the
transfers looked up by position, the events replayed -- so what is said is
what the game will do with the map as it stands, not as shipped. The document
is :class:`~shiny_mushroom.overworld.WorldMap`; the replay these judge over is
:mod:`shiny_mushroom.overworld_events`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from shiny_mushroom.hexnum import hexnum, hexspot
from shiny_mushroom.overworld_events import (
    REPLAYED_EVENTS,
    event_touched_tiles,
    replayed,
)
from shiny_mushroom.overworld_geometry import (
    COLUMNS,
    NO_EVENT,
    PAGE_ROWS,
    ROWS,
    WALK_DIRECTIONS,
    WALK_REGULAR_SHIFT,
    WALK_SECRET_SHIFT,
    WALK_VECTORS,
    TileFunction,
    cell_at,
    cell_index,
    is_level_tile,
    tile_function,
)
from shiny_mushroom.overworld_regions import EXITS, STOCK_SHAPE, WARPS, MapShape
from shiny_mushroom.overworld_snapshot import LEVEL_TILE_SETTINGS_SIZE

if TYPE_CHECKING:
    from shiny_mushroom.overworld import WorldMap
    from shiny_mushroom.overworld_snapshot import OverworldSnapshot

__all__ = [
    "NO_EVENT",
    "WALK_DIRECTIONS",
    "WALK_REGULAR_SHIFT",
    "WALK_SECRET_SHIFT",
    "WALK_VECTORS",
    "cell_properties",
    "event_conflicts",
    "event_summary",
    "walk_summary",
    "world_checks",
]


def cell_properties(
    document: WorldMap, snapshot: OverworldSnapshot, index: int
) -> tuple[str, list[tuple[str, str]]]:
    """One cell described as read-only ``(heading, rows)`` --
    the shape :meth:`~shiny_mushroom.ui.properties.PropertiesDock.show_properties`
    takes.

    **Every row survives an edit truthfully.** Position and tile come from the
    document; the translevel and level number are recomputed by the scan over
    the document as it stands; and the walk and event rows index fixed ROM
    tables *by that recomputed translevel* -- which is exactly the lookup the
    game will do with the map as edited. Nothing here reads a position-indexed
    WRAM table that an edit would silently stale.

    The per-translevel *save state* (beaten, midway, events fired) is
    deliberately absent: the capture never loads a save file, so those tables
    are all-clear by construction and a row of constant zeros would read as
    information while carrying none.
    """
    x, y = cell_at(index)
    submap_area = y >= PAGE_ROWS
    tile = document.tile(index)
    # The transfers are position-keyed, so the destination is the cell's
    # even where the tile was moved off it -- and a trigger tile parked on
    # an unlinked cell is honestly a trigger with nowhere to go.
    function = tile_function(tile).value
    warp = WARPS.entry_at(document.warps, index)
    if warp is not None:
        function += f", warps to {WARPS.landing_place(document.warps, warp)}"
    elif WARPS.fires(tile):
        function += ", no warp destination at this cell"
    exit_entry = EXITS.entry_at(document.exits, index)
    if exit_entry is not None:
        function += f", exits to {EXITS.landing_place(document.exits, exit_entry)}"
    elif EXITS.fires(tile):
        function += ", exits the map -- no destination at this cell"
    rows = [
        ("Area", "Submaps" if submap_area else "Main map"),
        ("Tile", hexnum(tile)),
        ("Function", function),
    ]
    translevel = document.translevels[index]
    if translevel:
        level = document.level_of(translevel, submap_area)
        rows.append(("Level", hexnum(level, 3) if level is not None else "none"))
        rows.append(("Translevel", hexnum(translevel)))
        walk_table = document.directions or snapshot.level_directions
        rows.append(("Clear walk", walk_summary(walk_table, translevel)))
        events_table = document.level_events or snapshot.level_events
        rows.append(("Event", event_summary(events_table, translevel)))
    elif is_level_tile(tile):
        # Every level tile is numbered by the scan, so an unnumbered one means
        # the document and the derivation disagree -- say so rather than hide.
        rows.append(("Level", "unnumbered"))
    return f"World map cell {hexspot(x, y)}", rows


def walk_summary(directions: bytes, translevel: int) -> str:
    """The ``nn112233`` walk byte in words: the regular exit's two bits, then
    the secret exit's -- one row, as a read-only readout shows it. The
    per-exit editors read the same two fields through
    :data:`~shiny_mushroom.overworld_geometry.WALK_REGULAR_SHIFT` and
    :data:`~shiny_mushroom.overworld_geometry.WALK_SECRET_SHIFT`."""
    if translevel >= len(directions):
        return "unknown"
    value = directions[translevel]
    regular = WALK_DIRECTIONS[(value >> WALK_REGULAR_SHIFT) & 3]
    secret = WALK_DIRECTIONS[(value >> WALK_SECRET_SHIFT) & 3]
    return f"{regular} (secret exit: {secret})"


def event_conflicts(events: bytes, translevel: int, last: int) -> list[str]:
    """Where this level's event numbering collides with another level's.

    A secret exit fires ``N + 1`` with no table of its own, so a two-exit
    level consumes two consecutive numbers -- and nothing in the game
    cross-checks the table for overlaps. ``last`` is the highest translevel
    the scan hands out, so unreachable padding rows accuse nobody.
    """
    if not 0 <= translevel < len(events):
        return []
    value = events[translevel]
    if value == NO_EVENT:
        return []
    found = []
    for other in range(1, min(last + 1, len(events))):
        if other == translevel:
            continue
        held = events[other]
        if held == NO_EVENT:
            continue
        if held == value:
            found.append(f"event {hexnum(value)} is also translevel {hexnum(other)}'s")
        if held == value + 1:
            found.append(
                f"the secret exit's {hexnum(value + 1)} is "
                f"translevel {hexnum(other)}'s own event"
            )
        if held + 1 == value:
            found.append(
                f"event {hexnum(value)} is also "
                f"translevel {hexnum(other)}'s secret-exit event"
            )
    return found


def event_summary(events: bytes, translevel: int) -> str:
    """Which event this level's clear fires. A secret exit fires the next
    event up, with no table of its own.

    Spelled once, here, because the read-only readout and the editable
    field's quoting row both say it and a level that reads two different
    events off one table is worse than either answer.
    """
    if translevel >= len(events):
        return "unknown"
    value = events[translevel]
    if value == NO_EVENT:
        return "none"
    return f"{hexnum(value)} (secret exit: {hexnum(value + 1)})"


def world_checks(
    document: WorldMap,
    snapshot: OverworldSnapshot,
    shape: MapShape = STOCK_SHAPE,
) -> list[str]:
    """Every cross-check the game itself never makes, over the map as edited.

    ``shape`` is the cartridge's own table extents -- see
    :class:`~shiny_mushroom.overworld_regions.MapShape` -- which is what the
    level-count caps are judged against: a cap holds over a part the document
    does not carry.

    Empty means clean. Facts rather than fixes, one line each: a level count
    past what the save block or the names table can hold, a clear that
    walks onto nothing walkable, an event number past the replay's last, a
    numbering collision (:func:`event_conflicts`), an event that changes
    nothing on the map, and an event that changes the map with no level to
    fire it. Walkability is judged over the **replayed** tilemap -- a tile
    an event reveals counts, exactly as the player finds it.
    """
    said: list[str] = []
    translevels = document.translevels
    events_table = document.level_events or snapshot.level_events
    directions = document.directions or snapshot.level_directions
    last = max(translevels)
    # The level count is capped by RAM, not by any ROM table: the save
    # block is $60 bytes with the event flags directly behind it, and the
    # names table stops three rows earlier still.
    save_cap = LEVEL_TILE_SETTINGS_SIZE - 1
    if last > save_cap:
        over = last - save_cap
        said.append(
            f"the map numbers {last} levels -- the {over} past translevel "
            f"{hexnum(save_cap)} write their save bytes into the event flags"
        )
    # The names table's extent is the **cartridge's**, not the document's: the
    # cap holds whether or not this document carries the part -- the Japanese
    # target's names are its own routine's and never reach the document at all,
    # and the name box still reads past the table there.
    names_cap = shape.level_names - 1
    if last > names_cap:
        over = last - names_cap
        said.append(
            f"{over} level{'' if over == 1 else 's'} past translevel "
            f"{hexnum(names_cap)} -- the name box reads past the level-names table"
        )
    shown, _ = replayed(document, snapshot, range(REPLAYED_EVENTS))
    fired: set[int] = set()
    for held in range(1, min(last + 1, len(events_table))):
        value = events_table[held]
        if value != NO_EVENT:
            fired.add(value)
            fired.add(value + 1)
    for index, translevel in enumerate(translevels):
        if not translevel:
            continue
        x, y = cell_at(index)
        level = document.level_of(translevel, y >= PAGE_ROWS)
        who = (
            f"level {hexnum(level, 3)} at {hexspot(x, y)}"
            if level is not None
            else f"the level at {hexspot(x, y)}"
        )
        if translevel < len(directions):
            byte = directions[translevel]
            walks = [("clear", (byte >> WALK_REGULAR_SHIFT) & 3)]
            if (byte >> WALK_SECRET_SHIFT) & 3 != walks[0][1]:
                walks.append(("secret exit", (byte >> WALK_SECRET_SHIFT) & 3))
            for which, code in walks:
                dx, dy = WALK_VECTORS[code]
                nx, ny = x + dx, y + dy
                stood = (
                    shown[cell_index(nx, ny)]
                    if 0 <= nx < COLUMNS and 0 <= ny < ROWS
                    else None
                )
                if stood is None or tile_function(stood) is TileFunction.NONE:
                    said.append(
                        f"{who}: the {which} walks "
                        f"{WALK_DIRECTIONS[code]} onto nothing walkable"
                    )
        if translevel >= len(events_table):
            continue
        value = events_table[translevel]
        if value == NO_EVENT:
            continue
        if value >= REPLAYED_EVENTS:
            said.append(
                f"{who}: fires event {hexnum(value)}, past the last replayed event $6E"
            )
            continue
        if value == REPLAYED_EVENTS - 1:
            said.append(
                f"{who}: the secret exit's event $6F is past the last replayed event"
            )
        for conflict in event_conflicts(events_table, translevel, last):
            said.append(f"{who}: {conflict}")
        if not event_touched_tiles(document, snapshot, value):
            said.append(f"{who}: event {hexnum(value)} changes nothing on the map")
    for event in range(REPLAYED_EVENTS):
        if event not in fired and event_touched_tiles(document, snapshot, event):
            said.append(f"event {hexnum(event)} changes the map, and no level fires it")
    return said
