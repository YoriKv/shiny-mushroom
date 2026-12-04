"""The world map as a document, and every edit to a part of it.

The overworld is not built from objects the way a level is. Its Layer 1 is a
flat table of ``$800`` Map16 tile numbers, block-copied out of the cartridge at
load, and every other part of it -- the Layer 2 buffer, the stamp sheets, the
sprite slots, the per-translevel tables, the event tables, the warps and path
exits -- is a flat table too. So the document here (:class:`WorldMap`) is
those tables, and an edit is "this index now holds that value". The fixed
tables never insert or delete, so an index there is an identity; where a
table grows (:attr:`~shiny_mushroom.overworld_regions.MapShape.grows`), a
row's number is its place in the scan, and an insert or delete renumbers what
follows.

The model is six modules, each importing only what is below it:

- :mod:`shiny_mushroom.overworld_geometry` -- what the game's own addressing
  and tile tables say about a position, with no document in hand;
- :mod:`shiny_mushroom.overworld_regions` -- how a part becomes an asm-region
  model and back, what shape a cartridge declares, and the two transfer
  tables' formats;
- :mod:`shiny_mushroom.overworld_sprite_table` -- the sprite slot table
  decoded, and where each slot draws;
- this module -- the document and its edits, and the translevel repoint that
  keeps the per-translevel rows with their levels;
- :mod:`shiny_mushroom.overworld_events` -- the game's load-time event
  replay, ported for display;
- :mod:`shiny_mushroom.overworld_checks` -- what the panel says about a cell
  and the cross-checks;

with :mod:`shiny_mushroom.overworld_render` drawing the document's bytes as
pixels.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace

from shiny_mushroom.overworld_geometry import (
    LAYER2_ENTRY_COUNT,
    LAYER2_SIZE,
    NO_EVENT,
    SHEETS_SIZE,
    SUBMAP_NAMES,
    TILEMAP_SIZE,
    level_number,
    scan_translevels,
)
from shiny_mushroom.overworld_regions import (
    DESTROY_REGION,
    DESTROY_TILES,
    EXITS,
    SILENT_REGION,
    SWAPS_REGION,
    TRANSLEVEL_LEVELS_COUNT,
    WARPS,
    MapShape,
    StampPlacements,
    Transfer,
    check_grown_part,
    check_part,
    exit_links,
    table_allows,
    warp_links,
    word_at,
)
from shiny_mushroom.overworld_sprite_table import (
    SMOKE_MAP_POSITIONS,
    SPRITE_NAMES,
    SPRITE_STRIDE,
    SPRITE_SUBMAP_DISABLE,
    SPRITE_TABLE_SIZE,
    SUBMAP_BOO_OFFSETS,
    WORLD_SPRITE_SLOTS,
    OverworldSprite,
)

#: The word vanilla's own padding rows hold -- what a freshly numbered
#: level's name row starts as.
BLANK_LEVEL_NAME = 0x02C0


def _packed_words(values: Iterable[int]) -> bytes:
    return b"".join(value.to_bytes(2, "little") for value in values)


#: The shipped transfer tables, as the default parts a document without a
#: capture carries -- the same bytes as ``overworld/tables/star-pipe-warps.asm``
#: and ``path-exits.asm``, exactly as
#: :data:`~shiny_mushroom.overworld_sprite_table.SPRITE_SUBMAP_DISABLE`
#: restates the disable table. Packed as :mod:`shiny_mushroom.overworld_regions`
#: describes the parts.
VANILLA_WARPS: bytes = _packed_words(
    (
        0x0011, 0x000A, 0x0009, 0x000B, 0x0012, 0x000A, 0x0007, 0x020A, 0x0203,
        0x0410, 0x0412, 0x041C, 0x0414, 0x0612, 0x0200, 0x0612, 0x0010, 0x0617,
        0x0014, 0x061C, 0x0014, 0x061C, 0x0617, 0x0511, 0x0511, 0x0414, 0x0106,
        # trigger grid rows
        0x0007, 0x0003, 0x0010, 0x000E, 0x0017, 0x0018, 0x0012, 0x0014, 0x000B,
        0x0003, 0x0001, 0x0009, 0x0009, 0x001D, 0x000E, 0x0018, 0x000F, 0x0016,
        0x0010, 0x0018, 0x0002, 0x001D, 0x0018, 0x0013, 0x0011, 0x0003, 0x0007,
        # landing pixel X with the submap in bits 9-12
        0x04A8, 0x0438, 0x0908, 0x0928, 0x09C8, 0x0948, 0x0D28, 0x0118, 0x00A8,
        0x0098, 0x00B8, 0x0128, 0x00A8, 0x0078, 0x0D28, 0x0408, 0x0D78, 0x0108,
        0x0DC8, 0x0148, 0x0DC8, 0x0948, 0x0B18, 0x0D78, 0x0268, 0x0DC8, 0x0D28,
        # landing pixel Y
        0x0148, 0x00B8, 0x0038, 0x0018, 0x0098, 0x0098, 0x01D8, 0x0078, 0x0038,
        0x0108, 0x00E8, 0x0178, 0x0188, 0x0128, 0x0188, 0x00E8, 0x0168, 0x00F8,
        0x0188, 0x0108, 0x01D8, 0x0038, 0x0138, 0x0188, 0x0078, 0x01D8, 0x01D8,
    )
)  # fmt: skip

_VANILLA_EXIT_POSITIONS = (
    # (trigger Y, X, submap), then the landings in the same shape
    (0x0140, 0x0028, 0), (0x0150, 0x0058, 0), (0x0010, 0x0048, 1),
    (0x0010, 0x0098, 1), (0x00A0, 0x00D8, 0), (0x0140, 0x0058, 2),
    (0x0090, 0x01E8, 4), (0x0160, 0x00E8, 0), (0x00A0, 0x01C8, 0),
    (0x0160, 0x0088, 3), (0x0108, 0x0190, 0), (0x01E8, 0x0010, 3),
    (0x0110, 0x01C8, 0), (0x01F0, 0x0088, 3),
    (0x0000, 0x0048, 1), (0x0000, 0x0098, 1), (0x0150, 0x0028, 0),
    (0x0160, 0x0058, 0), (0x0150, 0x0058, 2), (0x0090, 0x00D8, 0),
    (0x0150, 0x00E8, 0), (0x00A0, 0x01E8, 4), (0x0150, 0x0088, 3),
    (0x00B0, 0x01C8, 0), (0x01E8, 0x0000, 3), (0x0108, 0x01A0, 0),
    (0x0200, 0x0088, 3), (0x0100, 0x01C8, 0),
)  # fmt: skip

_VANILLA_EXIT_CELLS = (
    (0x00, 0x04), (0x00, 0x09), (0x14, 0x02), (0x15, 0x05), (0x14, 0x05),
    (0x09, 0x0D), (0x15, 0x0E), (0x09, 0x1E), (0x15, 0x08), (0x0A, 0x1C),
    (0x1E, 0x00), (0x10, 0x19), (0x1F, 0x08), (0x10, 0x1C),
)  # fmt: skip

VANILLA_EXITS: bytes = b"".join(
    y.to_bytes(2, "little") + x.to_bytes(2, "little") + bytes([submap])
    for y, x, submap in _VANILLA_EXIT_POSITIONS
) + b"".join(bytes([row, column]) for row, column in _VANILLA_EXIT_CELLS)

#: The shipped links, for the cartridge-shaped facts tests pin and for any
#: caller with no document in hand.
WARP_LINKS: Mapping[int, tuple[int, int]] = warp_links(VANILLA_WARPS)
EXIT_LINKS: Mapping[int, tuple[int, int]] = exit_links(VANILLA_EXITS)


# -- the translevel repoint ---------------------------------------------------
#
# Placing or removing a level tile renumbers every later level, and four ROM
# tables are indexed by that number. Two of them the document carries and the
# repoint below moves: the walk directions and the level events. Two of them
# the game's *code* hardwires and no table shuffle can fix -- the repoint's
# caller warns instead:

#: The translevel the game compares against ``$7E13BF`` for the Valley of
#: Bowser earthquake cue -- ``!Define_SMW_LevelID_EarthquakeEvent``.
EARTHQUAKE_TRANSLEVEL = 0x18

#: The two translevels whose save bytes double as the Special World global
#: flags (``!RAM_SMW_Overworld_LevelTileSettings+$48``/``+$49``): whatever
#: levels wear these numbers share their save slots with those flags.
SPECIAL_FLAG_TRANSLEVELS = (0x48, 0x49)

#: The hardwired numbers with the words a warning names them by.
HARDWIRED_TRANSLEVELS = {
    EARTHQUAKE_TRANSLEVEL: "the earthquake cue",
    SPECIAL_FLAG_TRANSLEVELS[0]: "a Special World flag slot",
    SPECIAL_FLAG_TRANSLEVELS[1]: "a Special World flag slot",
}


def translevel_moves(before: bytes, after: bytes) -> dict[int, int]:
    """Which levels a tilemap edit renumbered: old translevel to new, for
    every cell numbered in both scans whose number changed. A level tile
    placed or removed shows up in the *other* levels' moves, not its own."""
    old = scan_translevels(before)
    new = scan_translevels(after)
    return {
        was: now
        for was, now in zip(old, new, strict=True)
        if was and now and was != now
    }


def repointed_translevel_rows(
    before: bytes,
    after: bytes,
    table: bytes,
    default: int | Callable[[int, int], int],
    width: int = 1,
) -> bytes:
    """``table`` -- one ``width``-byte row per translevel -- with its rows
    following the renumber from tilemap ``before`` to ``after``.

    Every cell numbered in both scans keeps its row; a cell whose level tile
    is new gets ``default`` (little-endian over the row) -- a value every new
    row shares, or a function of ``(cell, translevel)`` for a table whose
    fresh row depends on where the tile stands
    (:func:`fresh_translevel_level`). Rows no scan reaches keep their bytes,
    so a tilemap edit that renumbers nothing returns ``table`` itself -- the
    identity contract every no-op diff downstream keys off.
    """
    old = scan_translevels(before)
    new = scan_translevels(after)
    out = bytearray(table)
    for cell, (was, now) in enumerate(zip(old, new, strict=True)):
        if not now or (now + 1) * width > len(out):
            continue
        if was and (was + 1) * width <= len(table):
            out[now * width : (now + 1) * width] = table[
                was * width : (was + 1) * width
            ]
        else:
            blank = default(cell, now) if callable(default) else default
            out[now * width : (now + 1) * width] = blank.to_bytes(width, "little")
    if out == table:
        return table
    return bytes(out)


def fresh_translevel_level(cell: int, translevel: int) -> int:
    """The remap table's row for a level tile new at ``cell``: the
    arithmetic's answer for its own cell, which is what the cartridge loads
    with no table at all, rather than some fixed level every new tile would
    share -- the one :func:`repointed_translevel_rows` default a static value
    cannot spell."""
    return level_number(translevel, cell >= TILEMAP_SIZE // 2) or 0


@dataclass(frozen=True)
class WorldMap:
    """The world map as a document: every part of it the editor can edit.

    Immutable like :class:`~shiny_mushroom.edit.Level`, and under the same
    contract: an operation returns a new document, or **``self`` when it had
    nothing to do**, which is the identity
    :class:`~shiny_mushroom.history.History` keys no-ops off. Nothing here needs
    a uid: the fixed tables never insert or delete, so an index there *is* an
    identity, and where a table grows -- the placements, the silent slots,
    the swap pairs, the warps, the path exits, the destroy slots on a
    cartridge whose scan follows them -- a row's number is its place in the
    scan, and an insert or delete renumbers what follows, which the mode's
    selection and the table dialogs' rebuilt records follow.

    One document rather than one per part, so one history carries every kind
    of edit and one dirty flag answers for all of them. A part can be absent
    (``b""``) -- a phase-one document, or a synthetic one in a test -- and an
    operation on an absent part **raises** rather than silently doing nothing.
    """

    #: The Layer 1 tilemap: ``$800`` Map16 numbers, one per cell.
    tiles: bytes

    #: The Layer 2 tilemap: ``$4000`` bytes of interleaved 8x8 entries, even
    #: byte the tile number, odd the ``YXPCCCTT`` attributes -- see
    #: :func:`~shiny_mushroom.overworld_geometry.layer2_word` for the
    #: arrangement. Empty when not carried.
    layer2: bytes = b""

    #: The event stamp sheets and their properties, ``$D00`` bytes each --
    #: what the revealed paths look like. Carried as a pair: every sheet byte
    #: has a properties byte at the same offset.
    sheets: bytes = b""
    sheet_props: bytes = b""

    #: The sprite slot table, 65 bytes -- see
    #: :data:`~shiny_mushroom.overworld_sprite_table.SPRITE_TABLE_SIZE`.
    sprites: bytes = b""

    #: The per-translevel walk-directions table, ``$71`` bytes -- which way
    #: the player walks after clearing each level.
    directions: bytes = b""

    #: The per-translevel event table, ``$60`` bytes -- which event each
    #: level's clear fires, ``$FF`` for none; the secret exit fires the next
    #: number up with no table of its own.
    level_events: bytes = b""

    #: The per-translevel level-name words, ``$BA`` bytes -- carried only on
    #: the international targets, whose word format the editable region
    #: speaks. :meth:`level_name` / :meth:`level_name_set` read and write a
    #: row; the repoint keeps the rows with their levels. What a word says is
    #: :mod:`shiny_mushroom.level_names`' business.
    level_names: bytes = b""

    #: The per-translevel level numbers, ``$C0`` bytes of ``$60`` words --
    #: which level each translevel loads. Carried only on a cartridge with
    #: the ``translevel-remap`` feature, whose table this is; empty
    #: everywhere else, where the game computes the number and
    #: :func:`~shiny_mushroom.overworld_geometry.level_number`'s arithmetic
    #: is the truth. :meth:`translevel_level` / :meth:`translevel_level_set`
    #: read and write a row; :meth:`level_of` answers the way the cartridge
    #: in hand does, table or arithmetic; the repoint keeps the rows with
    #: their levels.
    translevel_levels: bytes = b""

    #: The star/pipe warp and path-exit tables, packed as
    #: :mod:`shiny_mushroom.overworld_regions` describes -- tables whose
    #: searches follow their rows, so the entries add and delete. Defaulted
    #: to the shipped tables rather than absent, like :attr:`sprite_disable`:
    #: the connectors and the properties panel read them on every cell, and
    #: vanilla's answer is the right one wherever a capture supplied nothing
    #: better. Which is which, and how an entry is read and edited, is the
    #: :class:`~shiny_mushroom.overworld_regions.Transfer` descriptor's --
    #: :data:`~shiny_mushroom.overworld_regions.WARPS` and
    #: :data:`~shiny_mushroom.overworld_regions.EXITS` -- which the
    #: ``transfer_*`` methods take.
    warps: bytes = VANILLA_WARPS
    exits: bytes = VANILLA_EXITS

    #: The Layer 2 event placements: where each event stamps its sheet blocks.
    #: Empty when not carried, like every other part.
    events: StampPlacements = ()

    #: The silent-tiles block -- ``$108`` bytes on a stock cartridge, and a
    #: table whose scans follow its rows, so the slots add and delete: the
    #: four parallel tables of the offscreen tiles flagged events place with
    #: no animation -- event numbers, layers, locations, tile numbers. Empty
    #: when not carried.
    silent: bytes = b""

    #: The destroyed-tiles block -- ``$3F`` bytes on a stock cartridge: the
    #: ruin kinds' before, top and bottom tiles --
    #: :data:`~shiny_mushroom.overworld_regions.DESTROY_TILES` of each --
    #: then the scan's location words and event numbers, laid out as the ROM
    #: lays them out. The scan rows add and delete only on a cartridge whose
    #: build binds the scan to the table
    #: (:attr:`~shiny_mushroom.overworld_regions.MapShape.grows`). Empty when
    #: not carried.
    destroy: bytes = b""

    #: The pass-1 substitution's location table, ``$E0`` bytes: one cell word
    #: per event, naming where the event substitutes a Layer 1 tile. What
    #: appears there is whatever :attr:`swaps` maps the current tile onto --
    #: the location says *where* and never *what*. Empty when not carried.
    subs: bytes = b""

    #: The substitution's before/after pairs: the from-tiles, then as many
    #: matching to-tiles -- ``$2C`` bytes on a stock cartridge, and a table
    #: whose scans follow its rows, so the pairs add and delete -- shared by
    #: every event -- the game's own arrangement, so an edit here changes
    #: every substitution landing on that tile at once. Empty when not
    #: carried.
    swaps: bytes = b""

    #: Which maps show each sprite number -- the cartridge's own table where
    #: a capture supplied one, vanilla's otherwise. Defaulted rather than
    #: absent, like :attr:`warps`: every sprite decoded from the document
    #: answers ``appears_on`` and its map spots through it, so there is no
    #: state where the markers have nothing to go on.
    #:
    #: Editable through :meth:`sprite_disable_set`, and saved as the
    #: ``overworld.sprite_submaps`` asm region. One row per sprite *number*,
    #: so an edit moves every slot holding that number at once -- which is
    #: the game's own arrangement and not this editor's simplification.
    sprite_disable: tuple[int, ...] = SPRITE_SUBMAP_DISABLE

    #: Where a submap draws a ghost, relative to its main-map position --
    #: the cartridge's own pairs where a capture supplied them, vanilla's
    #: otherwise. Context on the same terms as :attr:`sprite_disable`.
    sprite_boo_offsets: tuple[tuple[int, int], ...] = SUBMAP_BOO_OFFSETS

    #: Where the smoke draws on each map -- the cartridge's own pairs where a
    #: capture supplied them, vanilla's otherwise. Context on the same terms
    #: as :attr:`sprite_disable`.
    sprite_smoke_positions: tuple[tuple[int, int], ...] = SMOKE_MAP_POSITIONS

    @property
    def shape(self) -> MapShape:
        """How many entries each of this document's tables holds.

        **Read off the parts**, not carried beside them: every table is a
        whole number of fixed-width entries, so its length is the count, and
        a document cannot disagree with its own bytes about how much of it
        there is. A part this document does not carry counts zero, which is
        what every operation on one already refuses over.

        What checks a part against the *cartridge* is :meth:`read`, once,
        where the shape it is supposed to have is known.
        """
        return MapShape.of_parts(
            directions=self.directions,
            level_events=self.level_events,
            level_names=self.level_names,
            events=self.events,
            silent=self.silent,
            destroy=self.destroy,
            subs=self.subs,
            swaps=self.swaps,
            warps=self.warps,
            exits=self.exits,
        )

    @classmethod
    def read(
        cls,
        tiles: bytes,
        *,
        layer2: bytes | None = None,
        sheets: bytes | None = None,
        sheet_props: bytes | None = None,
        sprites: bytes | None = None,
        directions: bytes | None = None,
        level_events: bytes | None = None,
        level_names: bytes | None = None,
        translevel_levels: bytes | None = None,
        events: StampPlacements | None = None,
        silent: bytes | None = None,
        destroy: bytes | None = None,
        subs: bytes | None = None,
        swaps: bytes | None = None,
        sprite_disable: bytes | None = None,
        sprite_boo_offsets: Sequence[tuple[int, int]] | None = None,
        sprite_smoke_positions: Sequence[tuple[int, int]] | None = None,
        warps: bytes | None = None,
        exits: bytes | None = None,
        shape: MapShape | None = None,
    ) -> WorldMap:
        """The document these parts' bytes describe.

        ``shape`` is the **cartridge's** own --
        :meth:`~shiny_mushroom.overworld_regions.MapShape.of` over the base
        its ROM was built from -- and every variable-length part is checked
        against it, so a capture that read the wrong number of entries is
        refused here rather than saved back short.

        Without one the parts decide, and each is checked only for holding a
        whole number of entries: a synthetic map in a test, and a document
        built before any capture, have no cartridge to be right about. Either
        way :attr:`shape` afterwards is what the parts hold.
        """
        if len(tiles) != TILEMAP_SIZE:
            raise ValueError(
                f"a world map is {TILEMAP_SIZE:#x} bytes, not {len(tiles):#x}"
            )
        if layer2 is not None and len(layer2) != LAYER2_SIZE:
            raise ValueError(
                f"a Layer 2 tilemap is {LAYER2_SIZE:#x} bytes, not {len(layer2):#x}"
            )
        if (sheets is None) != (sheet_props is None):
            raise ValueError("the stamp sheets and their properties are a pair")
        for name, part in (("sheets", sheets), ("properties", sheet_props)):
            if part is not None and len(part) != SHEETS_SIZE:
                raise ValueError(
                    f"the stamp {name} are {SHEETS_SIZE:#x} bytes, not {len(part):#x}"
                )
        if sprites is not None and len(sprites) != SPRITE_TABLE_SIZE:
            raise ValueError(
                f"the sprite table is {SPRITE_TABLE_SIZE} bytes, not {len(sprites)}"
            )
        check_part(
            "walk-directions table", directions, 1, shape.directions if shape else None
        )
        check_part(
            "level-events table", level_events, 1, shape.level_events if shape else None
        )
        check_part(
            "level-names table", level_names, 2, shape.level_names if shape else None
        )
        check_part(
            "translevel-levels table",
            translevel_levels,
            2,
            TRANSLEVEL_LEVELS_COUNT,
        )
        if events is not None and events != ():
            if shape is not None and len(events) != shape.stamp_events:
                raise ValueError(
                    f"the placements name {shape.stamp_events} events, "
                    f"not {len(events)}"
                )
            for event in events:
                for sheet, destination in event:
                    if not (0 <= sheet <= 0xFFFF and 0 <= destination <= 0xFFFF):
                        raise ValueError("a placement is two words")
        # The growable parts are held to what their scans reach, not to the
        # cartridge's count: a save that grew one is ahead of the build it
        # was priced against until the next assemble, and is still the edit.
        check_grown_part("silent-tiles block", silent, 6, SILENT_REGION)
        # The destroyed-tiles block grows only on a cartridge whose build binds
        # its scan to the table -- the stock scan reads eight entries past it,
        # and a part that is not its length would put the over-read elsewhere.
        if shape is not None and DESTROY_REGION not in shape.grows:
            check_part(
                "destroyed-tiles block", destroy, 3, DESTROY_TILES + shape.destroy
            )
        else:
            check_grown_part(
                "destroyed-tiles block",
                destroy,
                3,
                DESTROY_REGION,
                head=DESTROY_TILES * 3,
            )
        check_part("substitution locations", subs, 2, shape.subs if shape else None)
        # The pairs travel with the locations -- the replay reads them as one
        # mechanism, and a lone half would preview the disassembly's other
        # half under an edit the console will not make.
        if (subs is None) != (swaps is None):
            raise ValueError(
                "the substitution locations and their swap pairs are a pair"
            )
        check_grown_part("substitution pairs", swaps, 2, SWAPS_REGION)
        if sprite_disable is not None and len(sprite_disable) != len(
            SPRITE_SUBMAP_DISABLE
        ):
            raise ValueError(
                f"the sprite disable table is {len(SPRITE_SUBMAP_DISABLE)} "
                f"bytes, not {len(sprite_disable)}"
            )
        if sprite_boo_offsets is not None:
            if len(sprite_boo_offsets) > WORLD_SPRITE_SLOTS:
                raise ValueError(
                    f"the ghost offsets reach {len(sprite_boo_offsets)} slots, "
                    f"past the {WORLD_SPRITE_SLOTS} the table has"
                )
            for pair in sprite_boo_offsets:
                if len(pair) != 2 or not all(-0x8000 <= n <= 0x7FFF for n in pair):
                    raise ValueError("a ghost offset is a pair of signed words")
        if sprite_smoke_positions is not None:
            if len(sprite_smoke_positions) > len(SUBMAP_NAMES):
                raise ValueError(
                    f"the smoke positions reach {len(sprite_smoke_positions)} "
                    f"maps, past the {len(SUBMAP_NAMES)} there are"
                )
            for pair in sprite_smoke_positions:
                if len(pair) != 2 or not all(-0x8000 <= n <= 0x7FFF for n in pair):
                    raise ValueError("a smoke position is a pair of signed words")
        # The two parts that fall back to the shipped tables rather than to
        # absence are checked **after** the fallback: what the document will
        # hold is what has to be within its scan's reach. A supplied part is
        # a growable table's, ahead of the build it was priced against like
        # the silent block; the fallback is vanilla's table, which is held to
        # the cartridge's count where one is known -- a cartridge whose
        # feature grew its warp table is not one vanilla's 27 rows describe,
        # and a save over them would write its table back short.
        held_warps = bytes(warps) if warps else VANILLA_WARPS
        held_exits = bytes(exits) if exits else VANILLA_EXITS
        for transfer, supplied, held in (
            (WARPS, warps, held_warps),
            (EXITS, exits, held_exits),
        ):
            check_grown_part(transfer.tables, held, transfer.stride, transfer.region)
            if shape is not None and not supplied:
                check_part(
                    transfer.tables,
                    held,
                    transfer.stride,
                    getattr(shape, transfer.part),
                )
        return cls(
            bytes(tiles),
            layer2=bytes(layer2) if layer2 else b"",
            sheets=bytes(sheets) if sheets else b"",
            sheet_props=bytes(sheet_props) if sheet_props else b"",
            sprites=bytes(sprites) if sprites else b"",
            directions=bytes(directions) if directions else b"",
            level_events=bytes(level_events) if level_events else b"",
            level_names=bytes(level_names) if level_names else b"",
            translevel_levels=bytes(translevel_levels) if translevel_levels else b"",
            events=tuple(tuple(tuple(pair) for pair in event) for event in events)
            if events
            else (),
            silent=bytes(silent) if silent else b"",
            destroy=bytes(destroy) if destroy else b"",
            subs=bytes(subs) if subs else b"",
            swaps=bytes(swaps) if swaps else b"",
            sprite_disable=tuple(sprite_disable)
            if sprite_disable
            else SPRITE_SUBMAP_DISABLE,
            sprite_boo_offsets=tuple(
                (int(dx), int(dy)) for dx, dy in sprite_boo_offsets
            )
            if sprite_boo_offsets
            else SUBMAP_BOO_OFFSETS,
            sprite_smoke_positions=tuple(
                (int(x), int(y)) for x, y in sprite_smoke_positions
            )
            if sprite_smoke_positions
            else SMOKE_MAP_POSITIONS,
            warps=held_warps,
            exits=held_exits,
        )

    def tile(self, index: int) -> int:
        """The Map16 number in this cell."""
        if not 0 <= index < TILEMAP_SIZE:
            raise ValueError(f"no cell with index {index:#x}")
        return self.tiles[index]

    def placed(self, cells: Mapping[int, int]) -> WorldMap:
        """This map with each index holding its given tile.

        Returns ``self`` when nothing changes -- an empty mapping, or tiles
        that are already there.
        """
        changed = bytearray(self.tiles)
        for index, tile in cells.items():
            if not 0 <= index < TILEMAP_SIZE:
                raise ValueError(f"no cell with index {index:#x}")
            if not 0 <= tile <= 0xFF:
                raise ValueError(f"no Map16 tile {tile:#x} on the overworld")
            changed[index] = tile
        if changed == self.tiles:
            return self
        return replace(self, tiles=bytes(changed))

    def filled(self, indices: Iterable[int], tile: int) -> WorldMap:
        """This map with one tile stamped over every given cell."""
        return self.placed({index: tile for index in indices})

    def layer2_entry(self, index: int) -> int:
        """The Layer 2 word at entry ``index`` -- see
        :func:`~shiny_mushroom.overworld_geometry.layer2_index` for the index
        space."""
        self._require_layer2()
        if not 0 <= index < LAYER2_ENTRY_COUNT:
            raise ValueError(f"no Layer 2 entry with index {index:#x}")
        return self.layer2[index * 2] | (self.layer2[index * 2 + 1] << 8)

    def layer2_placed(self, entries: Mapping[int, int]) -> WorldMap:
        """This map with each Layer 2 index holding its given 16-bit entry.

        The same contract as :meth:`placed`: ``self`` when nothing changes.
        """
        self._require_layer2()
        changed = bytearray(self.layer2)
        for index, word in entries.items():
            if not 0 <= index < LAYER2_ENTRY_COUNT:
                raise ValueError(f"no Layer 2 entry with index {index:#x}")
            if not 0 <= word <= 0xFFFF:
                raise ValueError(f"a Layer 2 entry is 16 bits, not {word:#x}")
            changed[index * 2] = word & 0xFF
            changed[index * 2 + 1] = word >> 8
        if changed == self.layer2:
            return self
        return replace(self, layer2=bytes(changed))

    def _require_layer2(self) -> None:
        if not self.layer2:
            raise ValueError("this document carries no Layer 2")

    def sheet_entry(self, offset: int) -> tuple[int, int]:
        """The stamp sheet's ``(tile, properties)`` pair at ``offset``."""
        self._require_sheets()
        if not 0 <= offset < SHEETS_SIZE:
            raise ValueError(f"no stamp sheet byte at {offset:#x}")
        return self.sheets[offset], self.sheet_props[offset]

    def sheet_placed(self, cells: Mapping[int, tuple[int, int]]) -> WorldMap:
        """This map with each sheet offset holding its ``(tile, properties)``
        pair -- both parts written together, because the game reads them as
        one entry. The same contract as :meth:`placed`.
        """
        self._require_sheets()
        tiles = bytearray(self.sheets)
        props = bytearray(self.sheet_props)
        for offset, (tile, prop) in cells.items():
            if not 0 <= offset < SHEETS_SIZE:
                raise ValueError(f"no stamp sheet byte at {offset:#x}")
            if not (0 <= tile <= 0xFF and 0 <= prop <= 0xFF):
                raise ValueError("a sheet entry is two bytes: tile, properties")
            tiles[offset] = tile
            props[offset] = prop
        if tiles == self.sheets and props == self.sheet_props:
            return self
        return replace(self, sheets=bytes(tiles), sheet_props=bytes(props))

    def sheet_word(self, offset: int) -> int:
        """The sheet entry at ``offset`` as one 16-bit tilemap word.

        The spelling Layer 2 uses -- a sheet entry is the same format, split
        across two parallel tables only because the game stores it that way,
        so everything that draws or edits an entry speaks words and the bit
        layout stays in here.
        """
        tile, prop = self.sheet_entry(offset)
        return tile | (prop << 8)

    def sheet_words_placed(self, words: Mapping[int, int]) -> WorldMap:
        """:meth:`sheet_placed` over whole words, the shape
        :meth:`sheet_word` reads back."""
        return self.sheet_placed(
            {offset: (word & 0xFF, word >> 8) for offset, word in words.items()}
        )

    def _require_sheets(self) -> None:
        if not self.sheets:
            raise ValueError("this document carries no stamp sheets")

    def sprite(self, slot: int) -> OverworldSprite:
        """Slot ``slot`` of the sprite table, decoded."""
        self._require_sprites()
        if not 0 <= slot < WORLD_SPRITE_SLOTS:
            raise ValueError(f"no sprite slot {slot}")
        at = slot * SPRITE_STRIDE
        x = int.from_bytes(self.sprites[at + 1 : at + 3], "little", signed=True)
        y = int.from_bytes(self.sprites[at + 3 : at + 5], "little", signed=True)
        return OverworldSprite(
            slot,
            self.sprites[at],
            x,
            y,
            disable=self.sprite_disable,
            boo_offsets=self.sprite_boo_offsets,
            smoke_positions=self.sprite_smoke_positions,
        )

    def sprite_replaced(self, slot: int, sprite_id: int) -> WorldMap:
        """This map with ``slot`` holding sprite ``sprite_id``, position kept.
        The same contract as :meth:`placed`."""
        self._require_sprites()
        if not 0 <= slot < WORLD_SPRITE_SLOTS:
            raise ValueError(f"no sprite slot {slot}")
        if not 0 <= sprite_id < len(SPRITE_NAMES):
            raise ValueError(f"no overworld sprite {sprite_id:#x}")
        changed = bytearray(self.sprites)
        changed[slot * SPRITE_STRIDE] = sprite_id
        if changed == self.sprites:
            return self
        return replace(self, sprites=bytes(changed))

    def sprite_moved(self, slot: int, x: int, y: int) -> WorldMap:
        """This map with ``slot`` at signed map pixel ``(x, y)``.
        The same contract as :meth:`placed`."""
        self._require_sprites()
        if not 0 <= slot < WORLD_SPRITE_SLOTS:
            raise ValueError(f"no sprite slot {slot}")
        for name, value in (("X", x), ("Y", y)):
            if not -0x8000 <= value <= 0x7FFF:
                raise ValueError(f"a sprite's {name} is a signed word, not {value}")
        changed = bytearray(self.sprites)
        at = slot * SPRITE_STRIDE
        changed[at + 1 : at + 3] = x.to_bytes(2, "little", signed=True)
        changed[at + 3 : at + 5] = y.to_bytes(2, "little", signed=True)
        if changed == self.sprites:
            return self
        return replace(self, sprites=bytes(changed))

    def _require_sprites(self) -> None:
        if not self.sprites:
            raise ValueError("this document carries no overworld sprites")

    def direction(self, translevel: int) -> int:
        """The ``nn112233`` walk byte for ``translevel``."""
        self._require_directions()
        if not 0 <= translevel < len(self.directions):
            raise ValueError(f"no walk-direction entry {translevel:#x}")
        return self.directions[translevel]

    def direction_set(self, translevel: int, value: int) -> WorldMap:
        """This map with ``translevel``'s walk byte set.
        The same contract as :meth:`placed`."""
        self._require_directions()
        if not 0 <= translevel < len(self.directions):
            raise ValueError(f"no walk-direction entry {translevel:#x}")
        if not 0 <= value <= 0xFF:
            raise ValueError(f"a walk byte is 8 bits, not {value:#x}")
        changed = bytearray(self.directions)
        changed[translevel] = value
        if changed == self.directions:
            return self
        return replace(self, directions=bytes(changed))

    def _require_directions(self) -> None:
        if not self.directions:
            raise ValueError("this document carries no walk directions")

    def level_event(self, translevel: int) -> int:
        """The event number ``translevel``'s clear fires, ``$FF`` for none."""
        self._require_level_events()
        if not 0 <= translevel < len(self.level_events):
            raise ValueError(f"no level-event entry {translevel:#x}")
        return self.level_events[translevel]

    def level_event_set(self, translevel: int, value: int) -> WorldMap:
        """This map with ``translevel``'s event number set.
        The same contract as :meth:`placed`."""
        self._require_level_events()
        if not 0 <= translevel < len(self.level_events):
            raise ValueError(f"no level-event entry {translevel:#x}")
        if not 0 <= value <= 0xFF:
            raise ValueError(f"an event number is 8 bits, not {value:#x}")
        changed = bytearray(self.level_events)
        changed[translevel] = value
        if changed == self.level_events:
            return self
        return replace(self, level_events=bytes(changed))

    def level_name(self, translevel: int) -> int:
        """The name word ``translevel``'s level-name box is assembled from --
        the row of the per-translevel table, as a little-endian word. What
        the word *says* is :mod:`shiny_mushroom.level_names`' business."""
        self._require_level_names()
        if not 0 <= translevel < len(self.level_names) // 2:
            raise ValueError(f"no level-name entry {translevel:#x}")
        return int.from_bytes(
            self.level_names[translevel * 2 : translevel * 2 + 2], "little"
        )

    def level_name_set(self, translevel: int, word: int) -> WorldMap:
        """This map with ``translevel``'s name word set.
        The same contract as :meth:`placed`."""
        self._require_level_names()
        if not 0 <= translevel < len(self.level_names) // 2:
            raise ValueError(f"no level-name entry {translevel:#x}")
        if not 0 <= word <= 0xFFFF:
            raise ValueError(f"a name word is 16 bits, not {word:#x}")
        changed = bytearray(self.level_names)
        changed[translevel * 2 : translevel * 2 + 2] = word.to_bytes(2, "little")
        if changed == self.level_names:
            return self
        return replace(self, level_names=bytes(changed))

    def _require_level_names(self) -> None:
        if not self.level_names:
            raise ValueError("this document carries no level-names table")

    def level_of(self, translevel: int, submap_area: bool) -> int | None:
        """The level ``translevel`` loads on this document's cartridge: its
        remap row where the table is carried, the arithmetic where not --
        the one question every "Level" readout asks."""
        return level_number(translevel, submap_area, self.translevel_levels)

    def translevel_level(self, translevel: int) -> int:
        """The remap table's row for ``translevel``."""
        self._require_translevel_levels()
        if not 0 <= translevel < len(self.translevel_levels) // 2:
            raise ValueError(f"no translevel-level entry {translevel:#x}")
        at = translevel * 2
        return int.from_bytes(self.translevel_levels[at : at + 2], "little")

    def translevel_level_set(self, translevel: int, level: int) -> WorldMap:
        """This map with ``translevel``'s level number set.
        The same contract as :meth:`placed`.

        Any of the 512 levels, including the ones the stock arithmetic cannot
        spell -- the table is read whole, which is half of what it is for.
        """
        self._require_translevel_levels()
        if not 0 <= translevel < len(self.translevel_levels) // 2:
            raise ValueError(f"no translevel-level entry {translevel:#x}")
        if not 0 <= level <= 0x1FF:
            raise ValueError(f"a level number is $000-$1FF, not {level:#x}")
        changed = bytearray(self.translevel_levels)
        changed[translevel * 2 : translevel * 2 + 2] = level.to_bytes(2, "little")
        if changed == self.translevel_levels:
            return self
        return replace(self, translevel_levels=bytes(changed))

    def _require_translevel_levels(self) -> None:
        if not self.translevel_levels:
            raise ValueError(
                "this document carries no translevel-levels table -- the "
                "cartridge computes its level numbers"
            )

    def sprite_disable_set(self, number: int, value: int) -> WorldMap:
        """This map with sprite ``number``'s disable byte set -- which maps
        that sprite appears on. The same contract as :meth:`placed`.

        The row is the *number's*, so this moves every slot holding it. The
        low bit is nothing the game reads; it is kept rather than masked,
        because the byte written back is the cartridge's own.
        """
        if not 1 <= number <= len(self.sprite_disable):
            raise ValueError(f"no sprite disable entry for number {number:#x}")
        if not 0 <= value <= 0xFF:
            raise ValueError(f"a disable byte is 8 bits, not {value:#x}")
        if self.sprite_disable[number - 1] == value:
            return self
        changed = list(self.sprite_disable)
        changed[number - 1] = value
        return replace(self, sprite_disable=tuple(changed))

    def _require_level_events(self) -> None:
        if not self.level_events:
            raise ValueError("this document carries no level-events table")

    def placement_moved(self, event: int, entry: int, destination: int) -> WorldMap:
        """This map with one placement pointing at ``destination`` --
        a byte offset into the Layer 2 buffer, even because the buffer's
        entries are words. The same contract as :meth:`placed`.

        Only the destination moves: which sheet block an entry draws is
        :meth:`placement_reblocked`'s, and the block's own bytes are the
        sheet's, edited through :meth:`sheet_placed`.
        """
        if not 0 <= destination < LAYER2_SIZE or destination % 2:
            raise ValueError(f"{destination:#x} is not a Layer 2 buffer offset")
        return self._placement_replaced(event, entry, destination=destination)

    def placement_reblocked(self, event: int, entry: int, sheet: int) -> WorldMap:
        """This map with one placement drawing the sheet block at ``sheet``
        -- the block's first byte, whose side of the ``$900`` boundary is
        also its size. The same contract as :meth:`placed`.

        Only the sheet block changes: where the entry stamps it is the
        destination, moved through :meth:`placement_moved`.
        """
        if not 0 <= sheet < SHEETS_SIZE:
            raise ValueError(f"no stamp sheet byte at {sheet:#x}")
        return self._placement_replaced(event, entry, sheet=sheet)

    def _placement_replaced(
        self,
        event: int,
        entry: int,
        sheet: int | None = None,
        destination: int | None = None,
    ) -> WorldMap:
        """This map with placement ``entry`` of ``event`` holding the given
        word(s), the other kept -- the one rewrite behind
        :meth:`placement_moved` and :meth:`placement_reblocked`, which each check
        their own word first."""
        self._require_events()
        if not 0 <= event < len(self.events):
            raise ValueError(f"no event {event:#x} in the placements")
        if not 0 <= entry < len(self.events[event]):
            raise ValueError(f"event {event:#x} has no placement {entry}")
        held_sheet, held_destination = self.events[event][entry]
        row = (
            held_sheet if sheet is None else sheet,
            held_destination if destination is None else destination,
        )
        if row == self.events[event][entry]:
            return self
        placements = list(self.events[event])
        placements[entry] = row
        events = list(self.events)
        events[event] = tuple(placements)
        return replace(self, events=tuple(events))

    def placement_inserted(self, event: int, sheet: int, destination: int) -> WorldMap:
        """This map with a new placement appended to ``event``'s rows.

        Appended, so the new sheet block reveals last -- row order is the
        animation. No budget check here: the document is data, the mode
        meters the shipped slot, and a save prices the project's own room.
        """
        self._require_events()
        if not 0 <= event < len(self.events):
            raise ValueError(f"no event {event:#x} in the placements")
        if not 0 <= sheet < SHEETS_SIZE:
            raise ValueError(f"no stamp sheet byte at {sheet:#x}")
        if not 0 <= destination < LAYER2_SIZE or destination % 2:
            raise ValueError(f"{destination:#x} is not a Layer 2 buffer offset")
        events = list(self.events)
        events[event] = (*events[event], (sheet, destination))
        return replace(self, events=tuple(events))

    def placement_deleted(self, event: int, entry: int) -> WorldMap:
        """This map with one placement taken out of ``event``'s rows; the
        later rows close the gap, so their reveal order moves up one."""
        self._require_events()
        if not 0 <= event < len(self.events):
            raise ValueError(f"no event {event:#x} in the placements")
        if not 0 <= entry < len(self.events[event]):
            raise ValueError(f"event {event:#x} has no placement {entry}")
        events = list(self.events)
        rows = list(events[event])
        del rows[entry]
        events[event] = tuple(rows)
        return replace(self, events=tuple(events))

    def placement_reordered(self, event: int, entry: int, to: int) -> WorldMap:
        """This map with one placement moved to position ``to`` of its
        event's reveal order. The same contract as :meth:`placed`."""
        self._require_events()
        if not 0 <= event < len(self.events):
            raise ValueError(f"no event {event:#x} in the placements")
        rows = list(self.events[event])
        if not (0 <= entry < len(rows) and 0 <= to < len(rows)):
            raise ValueError(f"event {event:#x} has no such placements to reorder")
        if to == entry:
            return self
        rows.insert(to, rows.pop(entry))
        events = list(self.events)
        events[event] = tuple(rows)
        return replace(self, events=tuple(events))

    def _require_events(self) -> None:
        if not self.events:
            raise ValueError("this document carries no placements")

    def silent_entry(self, slot: int) -> tuple[int, int, int, int]:
        """Silent slot ``slot`` decoded: ``(event, layer, location, tile)``.

        ``layer`` is the game's byte -- bit 0 set means a Layer 2 sheet block,
        clear a single Layer 1 write; ``location`` indexes the layer's own
        tilemap and ``tile`` is a Map16 number or a sheet source with it.
        """
        self._require_silent()
        shape = self.shape
        if not 0 <= slot < shape.silent:
            raise ValueError(f"no silent-tile slot {slot}")
        return (
            self.silent[slot],
            self.silent[shape.silent_layers_at + slot],
            word_at(self.silent, shape.silent_locations_at + slot * 2),
            word_at(self.silent, shape.silent_tiles_at + slot * 2),
        )

    def silent_entry_set(
        self, slot: int, event: int, layer: int, location: int, tile: int
    ) -> WorldMap:
        """This map with silent slot ``slot`` holding the given entry whole.
        The same contract as :meth:`placed`."""
        self._require_silent()
        shape = self.shape
        if not 0 <= slot < shape.silent:
            raise ValueError(f"no silent-tile slot {slot}")
        if not 0 <= event <= 0xFF:
            raise ValueError(f"an event number is 8 bits, not {event:#x}")
        if layer not in (0, 1):
            raise ValueError(f"a silent tile's layer is 0 or 1, not {layer}")
        for name, value in (("location", location), ("tile", tile)):
            if not 0 <= value <= 0xFFFF:
                raise ValueError(f"a silent tile's {name} is a word, not {value:#x}")
        changed = bytearray(self.silent)
        changed[slot] = event
        changed[shape.silent_layers_at + slot] = layer
        at = shape.silent_locations_at + slot * 2
        changed[at : at + 2] = location.to_bytes(2, "little")
        at = shape.silent_tiles_at + slot * 2
        changed[at : at + 2] = tile.to_bytes(2, "little")
        if changed == self.silent:
            return self
        return replace(self, silent=bytes(changed))

    def silent_entry_inserted(
        self, event: int, layer: int, location: int, tile: int
    ) -> WorldMap:
        """This map with a new silent slot appended, holding the given entry.
        Refused past what the block may hold
        (:func:`~shiny_mushroom.overworld_regions.table_allows`) -- the
        scan's own reach; what fits the cartridge's run of ROM is the save's
        question, and the mode's before it."""
        self._require_silent()
        shape = self.shape
        if not table_allows(SILENT_REGION, shape.silent + 1):
            raise ValueError(
                f"the silent-tiles block cannot hold {shape.silent + 1} slots"
            )
        grown = self.silent[: shape.silent_layers_at] + b"\0"
        grown += self.silent[shape.silent_layers_at : shape.silent_locations_at] + b"\0"
        grown += (
            self.silent[shape.silent_locations_at : shape.silent_tiles_at] + b"\0\0"
        )
        grown += self.silent[shape.silent_tiles_at :] + b"\0\0"
        return replace(self, silent=grown).silent_entry_set(
            shape.silent, event, layer, location, tile
        )

    def silent_entry_deleted(self, slot: int) -> WorldMap:
        """This map with silent slot ``slot`` taken out, the later slots
        closing up by one. Refused below one slot, which the scan cannot do
        without -- an unwanted last slot is parked on an event that never
        runs instead."""
        self._require_silent()
        shape = self.shape
        if not 0 <= slot < shape.silent:
            raise ValueError(f"no silent-tile slot {slot}")
        if not table_allows(SILENT_REGION, shape.silent - 1):
            raise ValueError("the silent-tiles block cannot lose its last slot")
        events = bytearray(self.silent[: shape.silent_layers_at])
        layers = bytearray(
            self.silent[shape.silent_layers_at : shape.silent_locations_at]
        )
        locations = bytearray(
            self.silent[shape.silent_locations_at : shape.silent_tiles_at]
        )
        tiles = bytearray(self.silent[shape.silent_tiles_at :])
        del events[slot]
        del layers[slot]
        del locations[slot * 2 : slot * 2 + 2]
        del tiles[slot * 2 : slot * 2 + 2]
        return replace(self, silent=bytes(events + layers + locations + tiles))

    def _require_silent(self) -> None:
        if not self.silent:
            raise ValueError("this document carries no silent-tiles block")

    def destroy_entry(self, slot: int) -> tuple[int, int]:
        """Destroy slot ``slot`` decoded: ``(event, location)``.

        ``location`` is a Layer 1 cell index -- the ruin's *top* cell, since a
        two-cell ruin writes the row below as well.
        """
        self._require_destroy()
        shape = self.shape
        if not 0 <= slot < shape.destroy:
            raise ValueError(f"no destroyed-tile slot {slot}")
        return (
            self.destroy[shape.destroy_events_at + slot],
            word_at(self.destroy, shape.destroy_locations_at + slot * 2),
        )

    def destroy_entry_set(self, slot: int, event: int, location: int) -> WorldMap:
        """This map with destroy slot ``slot`` holding the given row whole.
        The same contract as :meth:`placed`."""
        self._require_destroy()
        shape = self.shape
        if not 0 <= slot < shape.destroy:
            raise ValueError(f"no destroyed-tile slot {slot}")
        if not 0 <= event <= 0xFF:
            raise ValueError(f"an event number is 8 bits, not {event:#x}")
        if not 0 <= location <= 0xFFFF:
            raise ValueError(
                f"a destroyed tile's location is a word, not {location:#x}"
            )
        changed = bytearray(self.destroy)
        changed[shape.destroy_events_at + slot] = event
        at = shape.destroy_locations_at + slot * 2
        changed[at : at + 2] = location.to_bytes(2, "little")
        if changed == self.destroy:
            return self
        return replace(self, destroy=bytes(changed))

    def destroy_ruin(self, kind: int) -> tuple[int, int, int]:
        """Ruin kind ``kind`` decoded: ``(before, top, bottom)`` Map16 tiles.

        The scan matches a cell against ``before``; a kind at or past index 3
        is two cells tall and writes ``top`` where it matched and ``bottom``
        the row below, and a shorter one writes only ``bottom``.
        """
        self._require_destroy()
        shape = self.shape
        if not 0 <= kind < DESTROY_TILES:
            raise ValueError(f"no ruin kind {kind}")
        return (
            self.destroy[kind],
            self.destroy[shape.destroy_top_at + kind],
            self.destroy[shape.destroy_bottom_at + kind],
        )

    def destroy_ruin_set(
        self, kind: int, before: int, top: int, bottom: int
    ) -> WorldMap:
        """This map with ruin kind ``kind`` holding the given triple whole.
        The same contract as :meth:`placed`."""
        self._require_destroy()
        shape = self.shape
        if not 0 <= kind < DESTROY_TILES:
            raise ValueError(f"no ruin kind {kind}")
        for name, value in (("before", before), ("top", top), ("bottom", bottom)):
            if not 0 <= value <= 0xFF:
                raise ValueError(f"a ruin's {name} tile is a byte, not {value:#x}")
        changed = bytearray(self.destroy)
        changed[kind] = before
        changed[shape.destroy_top_at + kind] = top
        changed[shape.destroy_bottom_at + kind] = bottom
        if changed == self.destroy:
            return self
        return replace(self, destroy=bytes(changed))

    def _require_destroy(self) -> None:
        if not self.destroy:
            raise ValueError("this document carries no destroyed-tiles block")

    def destroy_entry_inserted(self, event: int, location: int) -> WorldMap:
        """This map with a new destroy slot appended, holding the given entry
        -- the highest-numbered slot, which the scan tries first. Refused past
        what the table's reader could reach
        (:func:`~shiny_mushroom.overworld_regions.table_allows`); whether the
        cartridge's scan follows the rows at all, and what fits its run, are
        the mode's questions before this."""
        self._require_destroy()
        shape = self.shape
        if not table_allows(DESTROY_REGION, shape.destroy + 1):
            raise ValueError(
                f"the destroyed-tiles block cannot hold {shape.destroy + 1} slots"
            )
        if not 0 <= event <= 0xFF:
            raise ValueError(f"an event number is 8 bits, not {event:#x}")
        if not 0 <= location <= 0xFFFF:
            raise ValueError(f"a destroy location is a word, not {location:#x}")
        kinds = self.destroy[: shape.destroy_locations_at]
        locations = self.destroy[shape.destroy_locations_at : shape.destroy_events_at]
        events = self.destroy[shape.destroy_events_at :]
        return replace(
            self,
            destroy=kinds
            + locations
            + location.to_bytes(2, "little")
            + events
            + bytes([event]),
        )

    def destroy_entry_deleted(self, slot: int) -> WorldMap:
        """This map with destroy slot ``slot`` taken out, the later slots
        closing up by one. Refused below one slot, which the scan cannot do
        without -- an unwanted last slot is parked on an event that never
        runs instead."""
        self._require_destroy()
        shape = self.shape
        if not 0 <= slot < shape.destroy:
            raise ValueError(f"no destroyed-tile slot {slot}")
        if not table_allows(DESTROY_REGION, shape.destroy - 1):
            raise ValueError("the destroyed-tiles block cannot lose its last slot")
        kinds = self.destroy[: shape.destroy_locations_at]
        locations = bytearray(
            self.destroy[shape.destroy_locations_at : shape.destroy_events_at]
        )
        events = bytearray(self.destroy[shape.destroy_events_at :])
        del locations[slot * 2 : slot * 2 + 2]
        del events[slot]
        return replace(self, destroy=kinds + bytes(locations) + bytes(events))

    def subs_cell(self, event: int) -> int:
        """The cell index event ``event``'s substitution aims at.

        Zero is the table's idle value -- the game still scans cell 0, so
        "no substitution" is only as true as cell 0 matching no from-tile.
        """
        self._require_subs()
        if not 0 <= event < self.shape.subs:
            raise ValueError(f"no substitution row for event {event:#x}")
        return word_at(self.subs, event * 2)

    def subs_cell_set(self, event: int, location: int) -> WorldMap:
        """This map with event ``event``'s substitution aimed at
        ``location``. The same contract as :meth:`placed`."""
        self._require_subs()
        if not 0 <= event < self.shape.subs:
            raise ValueError(f"no substitution row for event {event:#x}")
        if not 0 <= location <= 0xFFFF:
            raise ValueError(f"a substitution location is a word, not {location:#x}")
        changed = bytearray(self.subs)
        changed[event * 2 : event * 2 + 2] = location.to_bytes(2, "little")
        if changed == self.subs:
            return self
        return replace(self, subs=bytes(changed))

    def swap_pair(self, pair: int) -> tuple[int, int]:
        """Substitution pair ``pair`` decoded: ``(before, after)`` Map16
        tiles. The scan matches a location's tile against ``before`` from the
        last pair down;
        :data:`~shiny_mushroom.overworld_regions.SWAP_DOUBLED_PAIR` writes
        the next cell too."""
        self._require_subs()
        pairs = self.shape.swaps
        if not 0 <= pair < pairs:
            raise ValueError(f"no substitution pair {pair}")
        return self.swaps[pair], self.swaps[pairs + pair]

    def swap_pair_set(self, pair: int, before: int, after: int) -> WorldMap:
        """This map with substitution pair ``pair`` holding the given tiles.
        The same contract as :meth:`placed`."""
        self._require_subs()
        pairs = self.shape.swaps
        if not 0 <= pair < pairs:
            raise ValueError(f"no substitution pair {pair}")
        for name, value in (("before", before), ("after", after)):
            if not 0 <= value <= 0xFF:
                raise ValueError(f"a pair's {name} tile is a byte, not {value:#x}")
        changed = bytearray(self.swaps)
        changed[pair] = before
        changed[pairs + pair] = after
        if changed == self.swaps:
            return self
        return replace(self, swaps=bytes(changed))

    def swap_pair_inserted(self, before: int, after: int) -> WorldMap:
        """This map with a new substitution pair appended -- the table's last
        row, which the scans try first. Refused past what the table may hold
        (:func:`~shiny_mushroom.overworld_regions.table_allows`); what fits
        the cartridge's run of ROM is the save's question, and the mode's
        before it."""
        self._require_subs()
        pairs = self.shape.swaps
        if not table_allows(SWAPS_REGION, pairs + 1):
            raise ValueError(f"the substitution pairs cannot hold {pairs + 1} rows")
        for name, value in (("before", before), ("after", after)):
            if not 0 <= value <= 0xFF:
                raise ValueError(f"a pair's {name} tile is a byte, not {value:#x}")
        froms, tos = self.swaps[:pairs], self.swaps[pairs:]
        return replace(self, swaps=froms + bytes([before]) + tos + bytes([after]))

    def swap_pair_deleted(self, pair: int) -> WorldMap:
        """This map with substitution pair ``pair`` taken out, the later
        pairs closing up -- so the doubled pair's place, fixed in the game's
        code, may come to hold another pair's tiles, as the table's note says.
        Refused below one pair, which the scans cannot do without."""
        self._require_subs()
        pairs = self.shape.swaps
        if not 0 <= pair < pairs:
            raise ValueError(f"no substitution pair {pair}")
        if not table_allows(SWAPS_REGION, pairs - 1):
            raise ValueError("the substitution pairs cannot lose their last row")
        froms, tos = bytearray(self.swaps[:pairs]), bytearray(self.swaps[pairs:])
        del froms[pair]
        del tos[pair]
        return replace(self, swaps=bytes(froms + tos))

    def _require_subs(self) -> None:
        if not self.subs:
            raise ValueError("this document carries no substitution tables")

    # -- the transfers -------------------------------------------------------
    #
    # One edit each, over whichever table the caller hands in: the
    # descriptor reads and rewrites the part's bytes, and the document holds
    # the entry to the table's extent and answers `self` for a rewrite that
    # changed nothing. The `warp_*` / `exit_*` spellings below are the same
    # edits with the table named.

    def _transfer_part(self, transfer: Transfer, entry: int) -> bytes:
        """This document's part for ``transfer``, with ``entry`` held to it."""
        part = getattr(self, transfer.part)
        if not 0 <= entry < transfer.entries(part):
            raise ValueError(f"no {transfer.noun} entry {entry}")
        return part

    def _transfer_replaced(self, transfer: Transfer, part: bytes) -> WorldMap:
        """This map with ``transfer``'s part replaced by ``part`` -- ``self``
        where the bytes are the same."""
        if part == getattr(self, transfer.part):
            return self
        return replace(self, **{transfer.part: part})

    def transfer_row(self, transfer: Transfer, entry: int) -> tuple[bytes, ...]:
        """Entry ``entry``'s whole record -- its slice of each of the
        transfer's tables, which is everything a copy of it has to carry."""
        return transfer.row(self._transfer_part(transfer, entry), entry)

    def transfer_row_appended(
        self, transfer: Transfer, row: tuple[bytes, ...]
    ) -> WorldMap:
        """This map with ``row`` -- a :meth:`transfer_row` record -- added as
        the transfer's last entry, which the search tries first, so it
        answers its cell over any earlier entry on the same one.

        Refused past what the search reaches
        (:func:`~shiny_mushroom.overworld_regions.table_allows`); what fits
        the cartridge's run of ROM is the mode's question first.
        """
        part = getattr(self, transfer.part)
        count = transfer.entries(part)
        if not table_allows(transfer.region, count + 1):
            raise ValueError(f"the {transfer.tables} cannot hold {count + 1} entries")
        return replace(self, **{transfer.part: transfer.appended(part, row)})

    def transfer_duplicated(self, transfer: Transfer, entry: int) -> WorldMap:
        """This map with a copy of entry ``entry`` appended, on
        :meth:`transfer_row_appended`'s terms -- so the copy answers the cell
        until it is moved."""
        return self.transfer_row_appended(transfer, self.transfer_row(transfer, entry))

    def transfer_deleted(self, transfer: Transfer, entry: int) -> WorldMap:
        """This map with entry ``entry`` taken out of all the transfer's
        tables, the later entries closing up -- and renumbering, which is the
        canvas selection's and the Warps/Exits tab's to follow. Refused below
        one entry."""
        part = self._transfer_part(transfer, entry)
        if not table_allows(transfer.region, transfer.entries(part) - 1):
            raise ValueError(f"the {transfer.tables} cannot lose their last entry")
        return replace(self, **{transfer.part: transfer.deleted(part, entry)})

    def transfer_retargeted(
        self, transfer: Transfer, entry: int, x: int, y: int
    ) -> WorldMap:
        """This map with entry ``entry`` landing on the cell at ``(x, y)`` --
        the transfer's own ``retargeted``. The same contract as
        :meth:`placed`."""
        part = self._transfer_part(transfer, entry)
        return self._transfer_replaced(transfer, transfer.retargeted(part, entry, x, y))

    def transfer_trigger_moved(
        self, transfer: Transfer, entry: int, x: int, y: int
    ) -> WorldMap:
        """This map with entry ``entry`` triggering on the cell at ``(x, y)``
        -- the transfer's own ``trigger_moved``. The same contract as
        :meth:`placed`."""
        part = self._transfer_part(transfer, entry)
        return self._transfer_replaced(
            transfer, transfer.trigger_moved(part, entry, x, y)
        )

    def transfer_trigger_mapped(
        self, transfer: Transfer, entry: int, submap: int
    ) -> WorldMap:
        """This map with entry ``entry``'s trigger standing on ``submap``.

        The trigger's grid position stays; which page of the picture the cell
        is on follows the map, since submap zero *is* the main page. The same
        contract as :meth:`placed`.
        """
        part = self._transfer_part(transfer, entry)
        if not 0 <= submap < len(SUBMAP_NAMES):
            raise ValueError(f"no submap {submap}")
        return self._transfer_replaced(
            transfer, transfer.trigger_mapped(part, entry, submap)
        )

    def warp_row(self, entry: int) -> tuple[bytes, ...]:
        """:meth:`transfer_row` over the warps."""
        return self.transfer_row(WARPS, entry)

    def warp_row_appended(self, row: tuple[bytes, ...]) -> WorldMap:
        """:meth:`transfer_row_appended` over the warps."""
        return self.transfer_row_appended(WARPS, row)

    def warp_duplicated(self, entry: int) -> WorldMap:
        """:meth:`transfer_duplicated` over the warps."""
        return self.transfer_duplicated(WARPS, entry)

    def warp_deleted(self, entry: int) -> WorldMap:
        """:meth:`transfer_deleted` over the warps."""
        return self.transfer_deleted(WARPS, entry)

    def warp_retargeted(self, entry: int, x: int, y: int) -> WorldMap:
        """:meth:`transfer_retargeted` over the warps."""
        return self.transfer_retargeted(WARPS, entry, x, y)

    def warp_trigger_moved(self, entry: int, x: int, y: int) -> WorldMap:
        """:meth:`transfer_trigger_moved` over the warps."""
        return self.transfer_trigger_moved(WARPS, entry, x, y)

    def warp_trigger_mapped(self, entry: int, submap: int) -> WorldMap:
        """:meth:`transfer_trigger_mapped` over the warps."""
        return self.transfer_trigger_mapped(WARPS, entry, submap)

    def exit_row(self, entry: int) -> tuple[bytes, ...]:
        """:meth:`transfer_row` over the path exits."""
        return self.transfer_row(EXITS, entry)

    def exit_row_appended(self, row: tuple[bytes, ...]) -> WorldMap:
        """:meth:`transfer_row_appended` over the path exits."""
        return self.transfer_row_appended(EXITS, row)

    def exit_duplicated(self, entry: int) -> WorldMap:
        """:meth:`transfer_duplicated` over the path exits."""
        return self.transfer_duplicated(EXITS, entry)

    def exit_deleted(self, entry: int) -> WorldMap:
        """:meth:`transfer_deleted` over the path exits."""
        return self.transfer_deleted(EXITS, entry)

    def exit_retargeted(self, entry: int, x: int, y: int) -> WorldMap:
        """:meth:`transfer_retargeted` over the path exits."""
        return self.transfer_retargeted(EXITS, entry, x, y)

    def exit_trigger_moved(self, entry: int, x: int, y: int) -> WorldMap:
        """:meth:`transfer_trigger_moved` over the path exits."""
        return self.transfer_trigger_moved(EXITS, entry, x, y)

    def exit_trigger_mapped(self, entry: int, submap: int) -> WorldMap:
        """:meth:`transfer_trigger_mapped` over the path exits."""
        return self.transfer_trigger_mapped(EXITS, entry, submap)

    @property
    def translevels(self) -> bytes:
        """What the scan hands out over this map as it stands -- see
        :func:`~shiny_mushroom.overworld_geometry.scan_translevels`."""
        return scan_translevels(self.tiles)


def repointed(before: WorldMap, document: WorldMap) -> tuple[WorldMap, dict[int, int]]:
    """``document`` with its per-translevel rows following the renumber from
    ``before``'s tilemap, and the moves that drove them.

    What makes a Layer 1 edit safe to make: the walk-directions,
    level-events and level-names tables are indexed by the derived
    translevel, so when an edit renumbers the levels, each level's rows move
    with it -- a fresh level tile starts with no walks, no event and the
    blank name. The two hardwired numbers
    (:data:`HARDWIRED_TRANSLEVELS`) cannot be fixed by any table shuffle;
    the caller reads the moves and says so.
    """
    if document.tiles == before.tiles:
        return document, {}
    moves = translevel_moves(before.tiles, document.tiles)
    if not moves:
        return document, {}
    changed: dict[str, bytes] = {}
    if document.directions:
        changed["directions"] = repointed_translevel_rows(
            before.tiles, document.tiles, document.directions, 0
        )
    if document.level_events:
        changed["level_events"] = repointed_translevel_rows(
            before.tiles, document.tiles, document.level_events, NO_EVENT
        )
    if document.level_names:
        changed["level_names"] = repointed_translevel_rows(
            before.tiles,
            document.tiles,
            document.level_names,
            BLANK_LEVEL_NAME,
            width=2,
        )
    if document.translevel_levels:
        changed["translevel_levels"] = repointed_translevel_rows(
            before.tiles,
            document.tiles,
            document.translevel_levels,
            fresh_translevel_level,
            width=2,
        )
    changed = {
        part: rows
        for part, rows in changed.items()
        if rows is not getattr(document, part)
    }
    if changed:
        document = replace(document, **changed)
    return document, moves


def carried_rows(
    before: WorldMap, document: WorldMap, pairs: Iterable[tuple[int, int]]
) -> tuple[WorldMap, dict[int, int]]:
    """``document`` with each carried level's rows following its tile, and
    the moves that did it -- old translevel to new, where they differ.

    :func:`repointed` maps rows cell-wise, which is right for every level
    that stayed put and wrong for one an edit **carried**: at its old cell
    the level looks deleted and at its new cell it looks fresh, so its rows
    would be dropped for defaults. The gesture that moved it knows the
    identity the scan cannot see -- ``pairs`` are ``(from_cell, to_cell)``
    indexes -- and this writes each carried level's ``before`` rows at its
    new number, over whatever the cell-wise map put there. Composed *after*
    :func:`repointed`, in the same edit, so one undo still takes the tiles
    and every table back together. A pair whose cells carry no level in
    the matching scan says nothing and is skipped.
    """
    old = scan_translevels(before.tiles)
    new = scan_translevels(document.tiles)
    numbered = [
        (old[from_cell], new[to_cell])
        for from_cell, to_cell in pairs
        if old[from_cell] and new[to_cell]
    ]
    moves = {was: now for was, now in numbered if was != now}
    changed: dict[str, bytes] = {}
    for part, width in (
        ("directions", 1),
        ("level_events", 1),
        ("level_names", 2),
        ("translevel_levels", 2),
    ):
        source = getattr(before, part)
        held = getattr(document, part)
        if not source or not held:
            continue
        rows = bytearray(held)
        for was, now in numbered:
            if (was + 1) * width > len(source) or (now + 1) * width > len(held):
                continue
            rows[now * width : (now + 1) * width] = source[
                was * width : (was + 1) * width
            ]
        if bytes(rows) != held:
            changed[part] = bytes(rows)
    if changed:
        document = replace(document, **changed)
    return document, moves


__all__ = [
    "BLANK_LEVEL_NAME",
    "EARTHQUAKE_TRANSLEVEL",
    "EXIT_LINKS",
    "HARDWIRED_TRANSLEVELS",
    "SPECIAL_FLAG_TRANSLEVELS",
    "VANILLA_EXITS",
    "VANILLA_WARPS",
    "WARP_LINKS",
    "WorldMap",
    "carried_rows",
    "fresh_translevel_level",
    "repointed",
    "repointed_translevel_rows",
    "translevel_moves",
]
