"""The overworld sprite slot table decoded, and where each slot draws.

Thirteen slots of (number, X, Y), read once at title load, and three tables
about the *numbers* rather than the slots: which maps each number is disabled
on, where a submap draws a ghost relative to its main-map position, and where
the smoke draws on each map. Vanilla's bytes are the defaults here; a capture
reads the cartridge's own and the document carries them, so every sprite
decoded from a document answers with its cartridge's tables.

The document the slots are edited in is
:class:`~shiny_mushroom.overworld.WorldMap`; the marks that draw them are
:mod:`shiny_mushroom.ui.overworld_sprites`.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from shiny_mushroom.hexnum import hexnum
from shiny_mushroom.overworld_geometry import PAGE_ROWS, SUBMAP_NAMES

if TYPE_CHECKING:
    from shiny_mushroom.overworld import WorldMap

#: The overworld sprite slot table: 13 slots of 5 bytes -- sprite number,
#: then X and Y as **signed** 16-bit map pixels in the one shared 512x512
#: space (Bowser ships at ``Y = -4``). Read once, at title load.
WORLD_SPRITE_SLOTS = 13
SPRITE_STRIDE = 5
SPRITE_TABLE_SIZE = WORLD_SPRITE_SLOTS * SPRITE_STRIDE

#: The sprite numbers' names, indexed by number -- ``$00`` is the empty slot.
SPRITE_NAMES = (
    "None",
    "Lakitu",
    "Blue Bird",
    "Cheep Cheep",
    "Piranha Plant",
    "Cloud",
    "Koopa Kid",
    "Smoke",
    "Bowser Sign",
    "Bowser",
    "Boo",
)

#: Which maps each sprite number is *disabled* on -- the game's
#: ``DisableSpriteOnXSubmapFlags``, indexed by number minus one. Bit 7 is the
#: main map, bits 6 down to 1 the six submaps in :data:`SUBMAP_NAMES` order,
#: bit 0 unused; a **set** bit disables. Which map shows a sprite is a fact
#: about its *number*, not its slot. These are vanilla's bytes, and only the
#: **default**: a capture reads the cartridge's own table
#: (``OverworldSnapshot.sprite_submap_disable``) and the document carries it,
#: so a base that edits the asm table shows its markers on its own maps.
SPRITE_SUBMAP_DISABLE = (0x7F, 0x21, 0x7F, 0x7F, 0x7F, 0x77, 0x3F, 0xF7, 0xF7, 0x00)

#: Where the submap copy of a Boo in the last slots is drawn, relative to its
#: main-map position -- the game's ``SubmapBoo*PosOffset`` pairs, one per slot
#: from the end. The tables' length is why a ghost works in no other slot.
#: Vanilla's pairs, and only the **default**, exactly as
#: :data:`SPRITE_SUBMAP_DISABLE` is: a capture reads the cartridge's own two
#: tables and the document carries them, so a base that moves a ghost draws
#: its marker where that base puts it.
SUBMAP_BOO_OFFSETS = ((0x30, 0x20), (0x100, -0x90), (-0xF0, 0x10))

#: The Boo's sprite number -- the one type the offsets above apply to.
BOO_SPRITE = 0x0A

#: Where the smoke draws on each map, as absolute map pixels, one pair per
#: map in :data:`SUBMAP_NAMES` order -- the game's ``SMW_OWSpr07_Smoke``
#: ``MapXPos``/``MapYPos`` pairs. Vanilla's, and only the **default**, as
#: :data:`SPRITE_SUBMAP_DISABLE` is: a capture reads the cartridge's own two
#: tables and the document carries them.
#:
#: Not an offset like the ghost's. The smoke's routine writes these over its
#: slot's position every frame before drawing, so they *are* where a Smoke
#: marker belongs, and the slot's own position is never drawn. Their being
#: two entries long is the same fact as sprite $07's disable byte allowing
#: two maps: a third would read the animation table after them.
SMOKE_MAP_POSITIONS = ((0x38, 0x18A), (0x68, 0x6A))

#: The smoke's sprite number -- the one type the positions above apply to.
SMOKE_SPRITE = 0x07

#: The two numbers whose code places them off the trigger tile the player
#: walks onto, rather than from the slot table.
CHEEP_CHEEP_SPRITE = 0x03
KOOPA_KID_SPRITE = 0x06

#: Every number whose own code overwrites the position the slot table loads,
#: and where it puts it instead -- a phrase a panel row prints. A slot
#: holding one of these can be moved in the table all day and the game will
#: not draw it anywhere new, which is worth saying rather than leaving a
#: person to discover it in a test run.
PLACED_BY_CODE: dict[int, str] = {
    CHEEP_CHEEP_SPRITE: "where the trigger tile the player steps on puts it",
    KOOPA_KID_SPRITE: "where the trigger tile the player steps on puts it",
    SMOKE_SPRITE: "one fixed spot per map, from the game's own table",
}


def _paired_words(
    x_table: bytes, y_table: bytes, refusal: str
) -> tuple[tuple[int, int], ...]:
    """Two parallel tables of signed words zipped into pairs.

    The shape every one of these position tables has: the game indexes the X
    and the Y run together, so a pair needs a word from each. Either table
    empty answers empty, which reads at the call site as "nothing better than
    the vanilla default"; tables that cannot be walked together are
    ``refusal``, in the caller's own words.
    """
    if not x_table or not y_table:
        return ()
    if len(x_table) != len(y_table) or len(x_table) % 2:
        raise ValueError(refusal)
    return tuple(
        (
            int.from_bytes(x_table[at : at + 2], "little", signed=True),
            int.from_bytes(y_table[at : at + 2], "little", signed=True),
        )
        for at in range(0, len(x_table), 2)
    )


def smoke_positions(x_table: bytes, y_table: bytes) -> tuple[tuple[int, int], ...]:
    """The two ``SMW_OWSpr07_Smoke`` position tables zipped into ``(x, y)``
    pairs, one per map -- :func:`_paired_words`' contract, over absolute
    positions rather than offsets."""
    return _paired_words(
        x_table, y_table, "the smoke position tables are equal runs of signed words"
    )


def boo_offsets(x_table: bytes, y_table: bytes) -> tuple[tuple[int, int], ...]:
    """The two ``SubmapBoo*PosOffset`` tables zipped into ``(dx, dy)``
    pairs -- :func:`_paired_words`' contract."""
    return _paired_words(
        x_table, y_table, "the ghost offset tables are equal runs of signed words"
    )


@dataclass(frozen=True)
class OverworldSprite:
    """One slot of the sprite table, decoded. Positions are signed map
    pixels -- see :data:`SPRITE_TABLE_SIZE`."""

    slot: int
    sprite_id: int
    x: int
    y: int

    #: The cartridge's disable-bits table, attached by the document that
    #: decoded this slot so every consumer of a sprite answers with it.
    disable: tuple[int, ...] = SPRITE_SUBMAP_DISABLE

    #: The cartridge's ghost offsets, attached the same way and for the same
    #: reason -- they decide where this slot's submap copy is drawn when it
    #: holds a Boo, and how many slots from the end can hold one at all.
    boo_offsets: tuple[tuple[int, int], ...] = SUBMAP_BOO_OFFSETS

    #: The cartridge's per-map smoke positions, attached the same way. They
    #: decide where this slot is drawn -- on every map -- when it holds a
    #: Smoke, because that type's code ignores :attr:`x` and :attr:`y`.
    smoke_positions: tuple[tuple[int, int], ...] = SMOKE_MAP_POSITIONS

    @property
    def placed_by_code(self) -> str:
        """Where this slot's *type* puts itself, ignoring :attr:`x` and
        :attr:`y` -- empty for the types that are drawn where the slot says."""
        return PLACED_BY_CODE.get(self.sprite_id, "")

    @property
    def smoke_spots(self) -> tuple[tuple[int, int, int], ...]:
        """Where a Smoke draws, as ``(map, x, y)`` in map pixels -- one entry
        per map its table reaches and its disable byte allows, and empty for
        every other type.

        A map the type is enabled on but the table has no pair for answers
        nothing: the game reads past the table there, and what it finds is
        not a position this editor can claim to know.
        """
        if self.sprite_id != SMOKE_SPRITE:
            return ()
        return tuple(
            (map_id, x, y)
            for map_id, (x, y) in enumerate(self.smoke_positions)
            if map_id < len(SUBMAP_NAMES)
            and not sprite_disabled_on(self.disable, self.sprite_id, map_id)
        )

    @property
    def name(self) -> str:
        if self.sprite_id < len(SPRITE_NAMES):
            return SPRITE_NAMES[self.sprite_id]
        return hexnum(self.sprite_id)

    @property
    def appears_on(self) -> tuple[str, ...]:
        """The maps this slot's number shows on -- empty for an empty slot.

        A number past the disable table shows on every map, which is
        :func:`sprite_disabled_on`'s rule and therefore what the canvas
        draws: the panel saying "-" while both halves carry the marker
        would be the two disagreeing about one slot.
        """
        if self.sprite_id == 0:
            return ()
        return tuple(
            name
            for map_id, name in enumerate(SUBMAP_NAMES)
            if not sprite_disabled_on(self.disable, self.sprite_id, map_id)
        )


def sprite_disabled_on(disable: Sequence[int], number: int, map_id: int) -> bool:
    """Whether sprite ``number`` is disabled on the map ``map_id`` -- the main
    map ``0``, the six submaps ``1``-``6`` in :data:`SUBMAP_NAMES` order.

    The one place the table's bit order is read, because it is read from the
    markers, the panel, a placement and a framing decision, and four spellings
    of ``0x80 >> map_id`` is three chances to get it the wrong way round.

    A number the table has no row for -- an empty slot, or one past the end --
    is **not** disabled: an unknown number is not a claim that it is hidden,
    and answering "shown everywhere" keeps it findable rather than nowhere.
    """
    if not 1 <= number <= len(disable):
        return False
    return bool(disable[number - 1] & (0x80 >> map_id))


@dataclass(frozen=True)
class SpriteSpot:
    """One place a slot is drawn on the stacked picture, and which half of it
    that is.

    ``submap_half`` is carried rather than derived from ``y``: a sprite the
    game puts above the shared page's top edge -- Bowser, at Y = -4 -- has
    its submap copy drawn *over* the main map's page, and the two halves are
    told apart by which map they are the copy for, not by where they land.
    """

    x: int
    y: int
    submap_half: bool


def sprite_spots(sprite: OverworldSprite) -> tuple[SpriteSpot, ...]:
    """Where a slot shows on the editor's stacked picture, as pixel origins.

    The main-map copy at ``(x, y)`` when the number is enabled there, and the
    submap copy at ``(x, y + 512)`` -- the shared submap area is the picture's
    bottom half -- when it is enabled on any submap, with the cartridge's own
    ghost offsets applied to a Boo in the last slots its tables reach. An
    empty slot answers both copies, so all thirteen stay findable.

    A Smoke is the exception, and answers its own table instead: its code
    overwrites the slot's position every frame with the pair for the map
    being drawn, so it gets one spot per map that table reaches -- which is
    not the same coordinate twice, and need not be near the stored position
    at all. A table that reaches no enabled map falls back to the stored
    position, on the principle every other empty answer here follows: a slot
    that draws nowhere is a slot nobody can click.
    """
    if sprite.sprite_id == SMOKE_SPRITE and sprite.smoke_spots:
        return tuple(
            SpriteSpot(x, y + (PAGE_ROWS * 16 if map_id else 0), bool(map_id))
            for map_id, x, y in sprite.smoke_spots
        )
    on_main = not sprite_disabled_on(sprite.disable, sprite.sprite_id, 0)
    on_submaps = any(
        not sprite_disabled_on(sprite.disable, sprite.sprite_id, map_id)
        for map_id in range(1, len(SUBMAP_NAMES))
    )
    spots = []
    if on_main:
        spots.append(SpriteSpot(sprite.x, sprite.y, False))
    if on_submaps:
        dx = dy = 0
        first_ghost_slot = WORLD_SPRITE_SLOTS - len(sprite.boo_offsets)
        if sprite.sprite_id == BOO_SPRITE and sprite.slot >= first_ghost_slot:
            dx, dy = sprite.boo_offsets[sprite.slot - first_ghost_slot]
        spots.append(SpriteSpot(sprite.x + dx, sprite.y + dy + PAGE_ROWS * 16, True))
    if not spots:
        spots.append(SpriteSpot(sprite.x, sprite.y, False))
    return tuple(spots)


def sprite_markers(document: WorldMap) -> tuple[OverworldSprite, ...]:
    """Every slot of the document's sprite table, decoded -- empty slots
    included, so all thirteen stay findable on the canvas."""
    return tuple(document.sprite(slot) for slot in range(WORLD_SPRITE_SLOTS))
