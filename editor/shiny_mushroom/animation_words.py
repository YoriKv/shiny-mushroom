"""The level animations in words a person reads: what each kind of animation
writes, what each trigger waits for, and where a destination lands, in the
Level Graphics dialog's vocabulary -- a graphics slot and a tile, a palette
row and a column -- rather than a VRAM or CGRAM address.

One vocabulary, in ``docs/editor/terminology.md``. Lunar Magic's numbers for
the type and the trigger go beside ours (``Lunar Magic type $11``), since a
Lunar Magic user looks for them by number.

Qt-free.
"""

from __future__ import annotations

from dataclasses import dataclass

from smw_tools.level_animations import (
    COMPACT_VRAM,
    TYPES,
    Kind,
    Slot,
    TriggerKind,
)
from smw_tools.lunar_magic_exanimation import Trigger, Type

#: The kinds of animation, by Lunar Magic's type number.
TYPE_WORDS: dict[int, str] = {
    **{
        n: f"{TYPES[n].row_bytes // 32} tile{'s' if TYPES[n].row_bytes > 32 else ''}"
        " in a row"
        for n in range(0x01, 0x0F)
    },
    0x0F: "1 Layer 3 tile (2bpp)",
    0x10: "1 tile over two rows",
    0x11: "2 tiles over two rows",
    0x12: "4 tiles over two rows",
    0x13: "Colours",
    0x14: "Colours, into the palette too",
    0x15: "Colours, into the palette too, held at the goal",
    0x16: "Background colour",
    0x17: "Background colour, held at the goal",
    0x18: "Turn colours up",
    0x19: "Turn colours up, down while triggered",
    0x1A: "Turn colours down",
    0x1B: "Turn colours down, up while triggered",
}

#: The triggers the game sets, by number.
_CONDITIONS = {
    0x00: "Always",
    0x01: "Blue P-switch",
    0x02: "Silver P-switch",
    0x03: "ON/OFF switch off",
    0x04: "Star",
    0x05: "Time under 100",
    0x06: "Time under 100, once",
    0x07: "Five dragon coins",
    0x08: "Five dragon coins, once",
}


def type_words(number: int) -> str:
    return TYPE_WORDS.get(number, f"Nothing (type ${number:02X})")


def lunar_magic_type(number: int) -> str:
    return f"Lunar Magic type ${number:02X}"


def trigger_words(number: int) -> str:
    """``Always``, ``ON/OFF switch off``, ``Manual trigger 3``, ``Custom bit
    5``, ``One-shot 12``."""
    if number in _CONDITIONS:
        return _CONDITIONS[number]
    trigger = Trigger(number)
    kind = trigger.kind
    if kind is TriggerKind.MANUAL:
        return f"Manual trigger {trigger.index}"
    if kind is TriggerKind.CUSTOM:
        return f"Custom bit {trigger.index}"
    if kind is TriggerKind.ONE_SHOT:
        return f"One-shot {trigger.index}"
    return f"No meaning here (${number:02X})"


def lunar_magic_trigger(number: int) -> str:
    return f"Lunar Magic trigger ${number:02X}"


#: Every trigger a slot may take, in the order a list offers them.
TRIGGERS = tuple(n for n in range(0x50) if not 0x09 <= n <= 0x0F)

#: Every type a slot may take.
TYPE_NUMBERS = tuple(range(0x01, 0x1C))


# -- destinations ------------------------------------------------------------


@dataclass(frozen=True)
class Place:
    """A graphics slot a tile animation writes into: its name, its first
    VRAM word and how many tiles it holds, and the tile number of its first
    tile in the numbering a Map16 tile, a sprite or Layer 3 names it by."""

    name: str
    word: int
    tiles: int
    first_tile: int
    #: Words a tile takes: 16 at 4bpp, 8 at 2bpp.
    tile_words: int = 16
    compact_only: bool = False


#: The places a 4bpp tile animation lands, as the Level Graphics VRAM panel
#: names them, and BG2 and BG3, which only a compact level has.
PLACES: tuple[Place, ...] = (
    Place("FG1", 0x0000, 128, 0x000),
    Place("FG2", 0x0800, 128, 0x080),
    Place("BG1", 0x1000, 128, 0x100),
    Place("FG3", 0x1800, 128, 0x180),
    Place("BG2", COMPACT_VRAM[0], 128, 0x200, compact_only=True),
    Place("BG3", COMPACT_VRAM[0] + 0x800, 128, 0x280, compact_only=True),
    Place("SP1", 0x6000, 128, 0x00),
    Place("SP2", 0x6800, 128, 0x80),
    Place("SP3", 0x7000, 128, 0x100),
    Place("SP4", 0x7800, 128, 0x180),
)
#: The Layer 3 slots, where a 2bpp tile lands.
LAYER3_PLACES: tuple[Place, ...] = tuple(
    Place(f"LG{n + 1}", 0x4000 + 0x400 * n, 128, 0x80 * n, tile_words=8)
    for n in range(4)
)


def places_for(type_: Type) -> tuple[Place, ...]:
    return LAYER3_PLACES if type_.number == 0x0F else PLACES


def place_of(type_: Type, word: int) -> tuple[Place, int] | None:
    """The place ``word`` is in, and the tile it is there; ``None`` for a
    word no place holds."""
    for place in places_for(type_):
        if place.word <= word < place.word + place.tiles * place.tile_words:
            return place, (word - place.word) // place.tile_words
    return None


def word_of(place: Place, tile: int) -> int:
    return place.word + tile * place.tile_words


def tile_count(type_: Type) -> int:
    """Tiles one frame of a tile animation writes, both rows together."""
    per = 16 if type_.number == 0x0F else 32
    return type_.row_bytes // per * type_.rows


def shape(type_: Type) -> tuple[int, int]:
    """A tile animation's frame as columns and rows of tiles."""
    per = 16 if type_.number == 0x0F else 32
    return type_.row_bytes // per, type_.rows


def destination_words(slot: Slot) -> str:
    """Where a slot writes, in words: ``4 tiles into FG2 at tile $0A0``,
    ``colour $64``, ``colours $40-$47``, ``the background colour``."""
    kind = slot.type.kind
    if kind is Kind.TILES:
        found = place_of(slot.type, slot.vram_address)
        count = tile_count(slot.type)
        what = f"{count} tile{'s' if count != 1 else ''}"
        if found is None:
            return f"{what} into VRAM ${slot.vram_address:04X}, no graphics slot"
        place, tile = found
        return f"{what} into {place.name} at tile ${place.first_tile + tile:03X}"
    if kind is Kind.BACKGROUND:
        return "the background colour"
    first, many = slot.colour, slot.colours
    if kind is Kind.ROTATION:
        return f"turn colours ${first:02X}-${first + many - 1:02X}"
    if many == 1:
        return f"colour ${first:02X}"
    return f"colours ${first:02X}-${first + many - 1:02X}"


def colour_place(colour: int) -> tuple[int, int]:
    """A CGRAM colour as its palette row and column."""
    return colour >> 4, colour & 0xF


def frames_words(slot: Slot) -> str:
    if slot.type.kind is Kind.ROTATION:
        return f"every {slot.last_frame + 1} frames"
    count = slot.frame_count
    sets = " x2" if slot.trigger.frame_sets == 2 else ""
    return f"{count} frame{'s' if count != 1 else ''}{sets}"


def describe(slot: Slot) -> tuple[str, str, str, str]:
    """A slot as a list row: its number, what it animates, its trigger and
    its frames."""
    if slot.type.kind is Kind.TILES:
        # The destination says the count; the type adds only the shape.
        shape_words = {1: "", 2: " over two rows"}[slot.type.rows]
        if slot.type.number == 0x0F:
            shape_words = " (2bpp)"
        animates = destination_words(slot).replace(" into", f"{shape_words} into", 1)
    else:
        animates = f"{type_words(slot.type.number)}: {destination_words(slot)}"
    return (
        f"{slot.number:02d}",
        animates,
        trigger_words(slot.trigger.number),
        frames_words(slot),
    )
