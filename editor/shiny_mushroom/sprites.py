"""The level's sprite list: what is in it, where each one is, and marking them.

Positions and identities need no emulator. The sprite stream is three bytes per
record and the arithmetic that turns one into a position is small -- it is the
*appearance* that the cartridge only expresses as code, and that is not what
this module is for. Everything here is derived from
``SMW_ParseLevelSpriteList`` and checked against the running cart: the
pointer this resolves from matches the one the game puts in ``$7E00CE``, and the
numbers it reads out are the ones that turn up in ``!RAM_SMW_NorSpr_SpriteID``.

Two things in that routine are not visible in the record layout and are the
reason this is a module rather than three lines at the call site:

- **A vertical level swaps a sprite's axes**, exactly as it swaps an object's.
  Byte 0's high nibble is the Y coordinate in a horizontal level and the X
  coordinate in a vertical one.
- **The two "extra bits" live inside the position's high byte.** The game masks
  byte 0 with ``$0D`` -- bit 0 is the coordinate's 9th bit, bits 2-3 are the
  extra bits, and they share the byte deliberately. Masking all three as
  position puts any sprite with extra bits set hundreds of pixels away -- which
  is also what the cartridge does to it: the loader leaves them in the Y high
  byte, ``SubOffscreen`` reads that as having fallen out of the level, and the
  sprite is deleted on the frame it spawns. The goal tape is the one sprite
  that takes them back out first, and reads them as which exit it activates.
"""

from __future__ import annotations

from collections.abc import Generator, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from enum import Enum
from typing import TYPE_CHECKING

from shiny_mushroom import glyphs
from shiny_mushroom.fields import (
    Field,
    Flags,
    choices,
    pairs,
    position_rows,
    readout,
    record_rows,
    screen_row,
)
from shiny_mushroom.hexnum import hexnum, hexspot
from shiny_mushroom.level_geometry import (
    ANY_SHAPE,
    BLOCK,
    SCREEN_COLUMNS,
    TILE,
    Geometry,
)
from shiny_mushroom.metadata import SPRITES
from shiny_mushroom.sprite_art import CUSTOM_ART_BASE
from smw_tools.sprite_code import is_custom_record

if TYPE_CHECKING:
    # An annotation only: this module reads the sprite stream and never
    # captures art, so naming the tile type must not put the ctypes
    # binding into every process that parses a level.
    from shiny_mushroom.sprite_art import SpriteTile

#: Bytes per record. The sprite stream has no variable-length records -- unlike
#: the object stream, where the screen exit takes a fourth byte.
RECORD_SIZE = 3

#: Ends the stream.
TERMINATOR = 0xFF

#: A sanity bound, not a format limit: the stream is walked until a terminator,
#: and a pointer that does not lead to one would otherwise walk the cartridge.
MAX_RECORDS = 512


class UnencodableSprite(ValueError):
    """A sprite whose byte 0 would be the :data:`TERMINATOR` the loader stops
    at, so the records behind it would never be read.

    One combination reaches it, and only in a vertical level: column ``$1F``
    fills the high nibble and bit 0, a screen of ``$10`` or more sets bit 1,
    and both extra bits set fill bits 2-3. Every one of those is data with
    nowhere else to go -- unlike an object's new-screen bit, which
    :func:`~shiny_mushroom.objects.encode_objects` can say a second way -- so
    the placement is refused rather than written, and
    :meth:`shiny_mushroom.edit.Level._rebuild` turns the refusal into the
    ``None`` every operation hands back: the level is left alone, and the
    editor says why rather than appearing to have ignored the gesture.
    """


#: Where each of the loader's ranges begins. Every one of these is a comparison
#: in ``ROUTINE_SMW_ParseLevelSpriteList``, in the order it makes them, and the
#: arithmetic beside each is the loader's own -- which is why a sprite number is
#: not one index but four.
FIRST_SHOOTER = 0xC9  # shooter table, IDs counting from 1
FIRST_GENERATOR = 0xCB  # generator table, IDs counting from 1
FIRST_STUNNED = 0xDA  # sprite = number - $DA + $04, spawned stunned
FIRST_SCROLL = 0xE7  # ID = number - $E7, into the layer 1 scroll table

#: The first Koopa, which is where the stunned range lands: the loader does
#: ``SBC #$DA / ADC #GreenKoopa``, so ``$DA`` is a stunned green Koopa.
GREEN_KOOPA = 0x04

#: The goal tape, and the one sprite on this cartridge that reads its extra
#: bits. Its ``Status01`` copies the whole Y high byte into ``$187B`` and
#: masks the coordinate back down to ``AND #$01``, so it survives bits that
#: delete any other sprite -- see :meth:`Sprite.fields`.
GOAL_TAPE = 0x7B

#: What the goal tape makes of those two bits: crossing the tape stores
#: ``bits + 1`` into ``$0DD5``, the exit the level activates.
GOAL_EXITS = (
    (0, "Normal exit"),
    (1, "Secret exit"),
    (2, "Yoshi's Island, no exit"),
    (3, "Exit 4"),
)

#: What each scroll command makes of its scroll type -- the six bits of its
#: record the loader keeps for it (:func:`_scroll_type`) -- as the choices its
#: panel offers. Read off each command's init routine in the scroll dispatch
#: table, ``Ptrs05BCF0``: the ones listed index a table of their own by the
#: type, and the number of entries in that table is the number of types the
#: command has. A command absent here never reads the type at all --
#: ``NorSpr0EC``, ``0ED``, ``0EE``, ``0F0``, ``0F2`` and ``0F4`` load one fixed
#: behaviour -- so its panel offers no field for it.
#:
#: The names are the disassembly's own where its tables say more than an
#: ordinal, and an ordinal where they do not: ``NorSpr0F3``'s two entries pick
#: a maximum speed of ``$80`` or ``$100`` sub-pixels, and the rest pick a path,
#: a range or a pair of timers that the tables number and nothing names.
SCROLL_TYPES: dict[int, tuple[tuple[int, str], ...]] = {
    0xE7: tuple((n, f"Auto-scroll {n + 1}") for n in range(5)),
    0xE8: tuple((n, f"Auto-scroll {n + 1}") for n in range(5)),
    0xE9: tuple((n, f"Layer 2 smash {n + 1}") for n in range(3)),
    0xEA: tuple((n, f"Layer 2 scroll {n + 1}") for n in range(5)),
    0xEB: tuple((n, f"Type {n}") for n in range(2)),
    0xEF: tuple((n, f"Layer 2 sideways scroll {n + 1}") for n in range(2)),
    0xF1: tuple((n, f"Type {n}") for n in range(4)),
    0xF3: ((0, "Slow"), (1, "Fast")),
    0xF5: tuple((n, f"Layer 2 sink or rise {n + 1}") for n in range(3)),
}

#: The numbers inside those ranges that the loader intercepts first, each one a
#: routine that loads several sprites at once rather than the one the record
#: names. ``$DE`` sits inside the stunned range and ``$E0``-``$E6`` between it
#: and the scroll commands, so neither is reachable by indexing a table; which
#: number reaches which is the chain of comparisons in
#: ``NorSpr0E1_LoadBooCeiling``. The names are bundled with the rest -- see
#: :mod:`shiny_mushroom.metadata`.
LOADERS = SPRITES.loaders

#: What a number the tables do not cover is called. ``$F6`` and up index past
#: the fifteen scroll routines; the cart never places one, and a hack that does
#: gets an honest answer rather than a name.
UNKNOWN = "Unknown"


class SpriteKind(Enum):
    """What a sprite number means, from the ranges the loader branches on.

    Only :attr:`SPRITE` puts a sprite where the record says. The rest are
    spawners and commands that an editor must not draw as if they were enemies
    -- but must still show, because they are in the level and they do something.
    """

    SPRITE = "sprite"
    SPAWNER = "spawner"  # shooters, generators, and the multi-sprite loaders
    COMMAND = "command"  # layer scroll commands

    @classmethod
    def of(cls, number: int) -> SpriteKind:
        if number < FIRST_SHOOTER:
            return cls.SPRITE
        if number < FIRST_STUNNED:  # $C9-$CA shooters, $CB-$D9 generators
            return cls.SPAWNER
        if number < FIRST_SCROLL:
            # $DA-$DF are drawn: the loader turns them into Koopas and spawns
            # them stunned. The loaders in among them are not -- each one puts
            # its own sprites somewhere else, or nowhere yet.
            return cls.SPAWNER if number in LOADERS else cls.SPRITE
        return cls.COMMAND


class SpriteCategory(Enum):
    """What sort of thing a sprite is: an enemy, a powerup, a platform.

    Beside :class:`SpriteKind` rather than instead of it, because the two answer
    different questions. A *kind* is what the loader does with the number, and
    it decides what this module does: whether the record has a position, what
    glyph stands in for it, whether it can have artwork at all. A *category* is
    what the sprite is **for**, and it decides nothing here -- it is what a
    person sorts the catalogue by when they are looking for something to put in
    a level, and what the properties panel says a record is.

    **This is the one thing about a sprite the cartridge does not decide.** The
    ranges, the names and the behaviour flags are all read out of the
    disassembly; nothing in the ROM says a Koopa is an enemy, and the tweaker
    bits do not imply it either -- a Thwomp and a Rex share most of theirs. So
    the normal sprites' categories are written down by hand in
    `smw_tools.sprite_categories`, which is the only judgement in the generated
    metadata and is checked against the dispatch table both ways so that a
    sprite cannot silently fall out of it. See :mod:`shiny_mushroom.metadata`.

    :attr:`SPAWNER` and :attr:`COMMAND` are the exception and are not judged:
    for a shooter, a generator, a loader or a scroll command there is nothing
    left to decide once the loader's range is known, so the metadata carries
    them by the range they fall in. Both
    are also available to an ordinary sprite that earns one -- an exploding
    block carries an enemy, and so does a bubble.
    """

    ENEMY = "enemy"
    BOSS = "boss"
    HAZARD = "hazard"
    POWERUP = "powerup"
    ITEM = "item"
    PLATFORM = "platform"
    TERRAIN = "terrain"
    TRIGGER = "trigger"
    NPC = "npc"
    EFFECT = "effect"
    SPAWNER = "spawner"
    COMMAND = "command"
    #: A dispatch table entry the disassembly found no use for. Read off the
    #: routine's own name rather than decided -- see `sprite_categories`.
    UNUSED = "unused"
    #: A number no table names. Not a sort of sprite: the same answer
    #: :data:`UNKNOWN` is for a name, said the same way.
    UNKNOWN = "unknown"

    @property
    def label(self) -> str:
        """The word for a panel. ``NPC`` is the one that is not a capitalised
        lower-case word, and spelling it "Npc" would look like a typo."""
        return "NPC" if self is SpriteCategory.NPC else self.value.capitalize()


def category_of(number: int) -> SpriteCategory:
    """What sort of thing this sprite number is.

    **A lookup, and deliberately nothing more.** The bundled table carries an
    answer for every sprite number a dispatch table names -- not the pieces of
    one -- because a category is a fact about a number rather than about a
    situation: it is the same in every level, in every session and on every
    cartridge, so there is nothing for a rule here to be a function *of*. The
    work of turning the loader's four ranges into one flat table was done once
    and is written down in the bundled metadata, which is also where the stunned
    Koopas are filed with the Koopas.

    The one sprite question that stays a runtime one is which sprites the level
    in front of you contains, and that belongs to the level rather than here.
    """
    return _category(SPRITES.categories.get(number))


def placements(number: int) -> int | None:
    """How many times the shipped levels place this sprite, or ``None`` where
    nobody has counted.

    Scanned out of every level container in the disassembly by
    `editor/tools/scan_sprite_usage.py` and bundled with the names -- so this is
    a measurement of the game, available without a cartridge open, and not the
    same thing as :meth:`~shiny_mushroom.index.LevelIndex.shipped_under`, which
    answers the narrower question of *which sprite tilesets* a loaded ROM places
    it under.

    **Zero does not mean unused.** Fifty named sprites are placed by no level
    and are in the game regardless, because something else puts them there: a
    Bullet Bill comes out of a shooter, Yoshi hatches out of an egg, and
    Magikoopa's magic is thrown rather than placed. What this counts is records
    in level data. Reading more than that into it is the mistake the count
    exists to make unnecessary.

    ``None`` rather than ``0`` for an unscanned file, because "no level places
    this" and "nobody has looked" are different answers and only the first is
    evidence.
    """
    if not SPRITES.usage:
        return None
    return SPRITES.usage.get(number, 0)


def _category(name: str | None) -> SpriteCategory:
    """One category as the file spells it. A word the enum does not carry is
    :attr:`SpriteCategory.UNKNOWN` rather than an error: the file is generated
    from a checked table, so the only way here is a bundled file newer than the
    code reading it, and refusing to name a sprite is better than refusing to
    open the level it is in."""
    try:
        return SpriteCategory(name)
    except ValueError:
        return SpriteCategory.UNKNOWN


#: What stands in for each kind when there is nothing to draw. Keyed on the kind
#: rather than on the number, because what makes a record undrawable is what it
#: *is*: a spawner and a command have nothing at their own block by design,
#: while an ordinary sprite with no capture is a gap in what was observed rather
#: than a fact about the game. The three look different for that reason.
GLYPHS = {
    SpriteKind.SPRITE: glyphs.MISSING,
    SpriteKind.SPAWNER: glyphs.SPAWNER,
    SpriteKind.COMMAND: glyphs.COMMAND,
}

#: Sprite number -> the number it becomes when something reveals it, for the
#: sprites the cartridge draws nothing for until then. ``$C7``, the invisible
#: mushroom, is the one the disassembly has been read end to end for: it draws
#: nothing and, on contact, writes ``$74`` over its own entry in the game's
#: sprite ID table -- so from that moment it *is* a mushroom, and a mushroom is
#: the only honest thing to show for it. See :mod:`shiny_mushroom.metadata`.
#:
#: Not every invisible sprite has one. ``$8E``, the warp hole, has no drawing
#: code at any point in its life; it gets a glyph, and inventing a revealed form
#: for it would be a picture of something that is never on screen.
REVEALS = SPRITES.reveals


def artwork(
    number: int, art: Mapping[int, tuple[SpriteTile, ...]]
) -> tuple[tuple[SpriteTile, ...], bool]:
    """The tiles to draw for a sprite number, and whether the game hides them.

    One place decides this, because two would eventually disagree: the outline,
    the hit test and the picture all have to be about the same tiles, and a
    revealed mushroom that is painted but not measured would be a sprite you
    could see and not click.
    """
    tiles = art.get(number, ())
    if tiles:
        return tiles, False
    revealed = REVEALS.get(number)
    if revealed is None:
        return (), False
    return art.get(revealed, ()), True


def name_of(number: int) -> str:
    """What the disassembly calls this sprite number.

    The four tables in :mod:`shiny_mushroom.metadata` are indexed the way their
    own dispatchers index them, so this is where a level's sprite number is
    turned into the right index -- the same arithmetic the loader does.
    """
    if number < FIRST_SHOOTER:
        return SPRITES.normal.get(number, UNKNOWN)
    # Both of these count from 1, as the game numbers them: `ShooterSpr01` is
    # the first shooter, and is stream number $C9.
    if number < FIRST_GENERATOR:
        return SPRITES.shooter.get(number - FIRST_SHOOTER + 1, UNKNOWN)
    if number < FIRST_STUNNED:
        return SPRITES.generator.get(number - FIRST_GENERATOR + 1, UNKNOWN)
    if number < FIRST_SCROLL:
        if number in LOADERS:
            return LOADERS[number]
        koopa = SPRITES.normal.get(number - FIRST_STUNNED + GREEN_KOOPA, UNKNOWN)
        return f"{koopa} (stunned)"
    return SPRITES.scroll.get(number, UNKNOWN)


#: The rows a horizontal level's sprite record can name on its own: five
#: bits. A level whose sprite header carries :data:`NEW_LIST` reaches the
#: rows past them through the list's vertical base, in units of this many
#: rows; one whose header does not keeps its sprites in the first thirty-two
#: however tall it is. A vertical level counts rows by screens and is not
#: bounded by this.
SPRITE_ROWS = 32

#: The sprite header's bits. ``NEW_LIST`` is Lunar Magic's list format,
#: which the ``level-dimensions`` feature reads: an ``$FF`` in the list is
#: then a command rather than its end -- ``$FF $00``-``$7F`` sets the
#: vertical base for the records after it, ``$FF $FE`` ends the list and
#: ``$FF $FF`` is a record whose first byte is ``$FF``. The stock game reads
#: the bit as part of the memory setting, which the feature masks to five
#: bits as Lunar Magic does.
BUOYANCY = 0x80
BUOYANCY_LAYER2 = 0x40
NEW_LIST = 0x20
MEMORY_MASK = 0x1F
LIST_END = 0xFE
LIST_BASE_MAX = 0x7F


def sprite_shape(shape: Geometry, deep: bool = False) -> Geometry:
    """``shape`` as a sprite may be placed in it: a horizontal level's rows
    held to :data:`SPRITE_ROWS`, unless ``deep`` -- the level's list format
    reaches the rest."""
    if deep or shape.vertical or shape.rows <= SPRITE_ROWS:
        return shape
    return replace(shape, rows=SPRITE_ROWS)


@dataclass(frozen=True)
class Sprite:
    """One record, placed."""

    number: int
    #: Block coordinates in the level, the same units the Map16 tilemap uses.
    column: int
    row: int
    screen: int
    extra_bits: int

    #: Position in the level's sprite list, counting from zero. Also its depth:
    #: the records are drawn in order, so a higher index covers a lower one.
    index: int = 0

    #: Byte offset of the record within the stream, and the record itself. The
    #: offset is what identifies a sprite: two identical records in a level are
    #: two sprites, and neither position nor contents tells them apart. Not the
    #: index, which moves when a record before it is inserted or deleted.
    #:
    #: All three are defaulted because a sprite is also built by hand to ask a
    #: question about geometry -- what it covers, what is under a pixel -- and
    #: inventing a record to ask that would say nothing. :func:`parse_sprites`
    #: sets them.
    offset: int = 0
    data: bytes = b""

    #: A number that identifies this record for as long as the level is open --
    #: an object's :attr:`~shiny_mushroom.objects.LevelObject.uid`, from the same
    #: pool, so one number names one record whichever stream it came from. See
    #: that attribute for why a selection is held by it rather than by
    #: :attr:`offset`.
    uid: int = 0

    #: Whether this record was read off a cartridge whose extra bits can mean
    #: anything at all -- the custom sprites feature. Carried on the record
    #: rather than asked per call because everything derived from it -- the
    #: name, the artwork key, the properties row -- has to answer the same
    #: way for one record, and on a stock cartridge the bit is position that
    #: deletes the sprite, not a meaning.
    custom_capable: bool = False

    #: Whether the level's sprite list reaches the rows past the thirty-two a
    #: record names on its own -- its header carries :data:`NEW_LIST`. A
    #: property of the record for the reason :attr:`custom_capable` is: a
    #: reparse has to answer the way the first read did, and the bound a
    #: placement keeps to follows it.
    deep: bool = False

    #: Whether the level this record was read from is vertical, which decides
    #: which of its two block coordinates its first byte's high nibble is --
    #: the column there, the row in a horizontal level. Stamped at the parse
    #: for the reason :attr:`deep` is; it only ever matters to a scroll
    #: command, whose nibble is its scroll type rather than a position, and
    #: which is drawn with that nibble held out of the block (:attr:`block`).
    vertical: bool = False

    #: The extra bytes a custom record carries behind its three, as many as
    #: the sprite's metadata declares -- the loader's own stride, consumed
    #: by the spawn seam into the slot's tables. Empty for every vanilla
    #: record and for a custom sprite that declares none.
    extra_bytes: bytes = b""

    #: What the project calls this number where the custom bit hands the
    #: record to its own code -- stamped at the parse, like
    #: :attr:`custom_capable`, so every reparse names the record the way
    #: the first read did. Empty for a vanilla record, and for a custom
    #: sprite the project never named.
    custom_name: str = ""

    @property
    def kind(self) -> SpriteKind:
        return SpriteKind.of(self.number)

    @property
    def custom(self) -> bool:
        """Whether this record spawns the project's own sprite.

        The second extra bit, PIXI's convention, read only where the
        cartridge reads it: a normal-range number on a custom-sprites build.
        The goal tape is the one number that cannot carry it -- Lunar Magic
        spends both of its extra bits on secret exits -- and the spawn stub
        leaves its flag unset, so this says the same.
        """
        return (
            self.custom_capable
            and self.kind is SpriteKind.SPRITE
            and self.number != GOAL_TAPE
            and bool(self.extra_bits & 0b10)
        )

    @property
    def art_key(self) -> int:
        """Which capture draws this record: the number, or the custom space's
        copy of it -- a custom sprite's picture is its own code's, not the
        vanilla sprite's that shares its byte."""
        return self.number | CUSTOM_ART_BASE if self.custom else self.number

    @property
    def category(self) -> SpriteCategory:
        return category_of(self.number)

    @property
    def placements(self) -> int | None:
        """How many times the shipped levels place this sprite number. See
        :func:`placements` for what the answer is and is not evidence of."""
        return placements(self.number)

    @property
    def movable(self) -> bool:
        """Whether this record has a position an edit can change.

        A scroll command has none: the bits an ordinary sprite spends on the
        across axis and its extra bits are one field for a command -- the
        layer's scroll type -- so moving one would rewrite what it does. It
        still sits on a screen, and that screen is still where it acts, but the
        editor has nothing finer to offer than the record it already has.
        """
        return self.kind is not SpriteKind.COMMAND

    @property
    def block(self) -> tuple[int, int]:
        """The block this record is drawn at, and hit-tested at.

        An ordinary sprite's is its position. A scroll command's is its
        position with the scroll type held out of it: the low nibble of its
        across axis -- the row in a horizontal level, the column in a
        vertical one (:attr:`vertical`) -- is the type, not a coordinate, so a
        command drawn at the record's raw block would move down the level
        every time its type was changed. The rest of the axis is kept, since
        it is the record's and nothing reads it as the type.
        """
        if self.kind is not SpriteKind.COMMAND:
            return self.column, self.row
        if self.vertical:
            return self.column & ~0x0F, self.row
        return self.column, self.row & ~0x0F

    def placed_at(self, column: int, row: int, shape: Geometry) -> Sprite:
        """This sprite with its block moved to ``(column, row)``.

        The screen goes with it, for the reason an object's does: a record's
        screen is not an independent field but which screen the position falls
        on, and ``shape`` decides which axis is counted. In a horizontal level
        the row is held to the thirty-two a sprite's record can name
        (:data:`SPRITE_ROWS`) unless the level's list reaches further
        (:attr:`deep`): a row past them would otherwise wrap in the five bits
        and land the sprite somewhere else.

        A scroll command keeps its scroll type: the nibble of the across axis
        the type lives in is the record's, not the target's, so a command
        placed by a click lands on the click's screen with the type it had
        rather than one read off where the click fell -- see :attr:`block`.
        """
        if not shape.vertical and not self.deep:
            row = min(row, SPRITE_ROWS - 1)
        if self.kind is SpriteKind.COMMAND:
            if shape.vertical:
                column = (column & ~0x0F) | (self.column & 0x0F)
            else:
                row = (row & ~0x0F) | (self.row & 0x0F)
        return replace(
            self, column=column, row=row, screen=shape.screen_of(column, row)
        )

    @property
    def name(self) -> str:
        """What this sprite is, in the disassembly's own vocabulary -- or the
        project's, for a record the custom bit hands to its own code."""
        if self.custom:
            return self.custom_name or f"Custom sprite {hexnum(self.number)}"
        return name_of(self.number)

    def describe(self) -> str:
        """One line for a status bar, and the heading over the properties.

        Which sprite number this is, what that number is called, and where it
        sits -- and nothing else, because everything else the record says is a
        row below it.
        """
        return f"{hexnum(self.number)} {self.name} - {hexspot(*self.block)}"

    def properties(self, shape: Geometry | None = None) -> list[tuple[str, str]]:
        """Every field of the record, as label/value pairs.

        Derived from :meth:`fields`, for the reason an object's is: the readout
        and the editors describe one record and must not be able to disagree
        about it.
        """
        return pairs(self.fields(shape or ANY_SHAPE), self)

    def fields(self, shape: Geometry) -> list[Field]:
        """Every field of the record, as descriptors a panel can edit.

        The same rules an object's list follows -- identity is a choice from
        the disassembly's own names, the position is editable and the screen it
        implies is not, and a command gets its own field in place of a position
        it does not have.

        **The sprite number is a plain number as well as a choice.** There are
        two hundred of them and the useful ones are scattered across the range,
        so the list is how a sprite is found; but a number the tables do not
        name is still a legal record, and :class:`~shiny_mushroom.fields.Choices`
        keeps it selectable rather than snapping it onto a neighbour.

        **The extra bits are position on this cartridge and are not offered as
        their own row.** Only the goal tape reads them, and it gets a row named
        for what it reads them as.

        **A scroll command's row is its scroll type**, offered as the choice
        of behaviours that command has (:data:`SCROLL_TYPES`), and not at all
        for a command that reads none.
        """
        rows: list[Field] = [
            Field(
                key="number",
                label="Sprite",
                kind=choices(_sprite_choices()),
                read=lambda spr: spr.number,
                write=lambda spr, value: replace(spr, number=value),
                hint="Which sprite this record spawns.",
            ),
            readout(
                "Category",
                lambda spr: spr.category.label,
                "What sort of thing this is.",
            ),
            screen_row(
                "Which screen the sprite's position falls on. Not a field of "
                "its own -- it follows the position."
            ),
        ]
        if self.movable:
            rows += position_rows(sprite_shape(shape, self.deep))
            # The extra bits are not offered beside the position, because on
            # this cartridge they *are* position: the loader masks byte 0 with
            # $0D and they land in the sprite's Y high byte, where SubOffscreen
            # reads them as having fallen out of the level and deletes the
            # record. Only the goal tape takes them back out again, so only
            # the goal tape gets a row -- under the name of what it does with
            # them. Shooters mask them off ($01) and a scroll command spends
            # them on its type, below.
            #
            # A custom-sprites cartridge is the exception the feature exists
            # to make: its spawn stub reads the second bit as *this number is
            # the project's own*, so the row appears exactly where the bit
            # means something -- and nowhere else, because on a stock
            # cartridge setting it deletes the sprite on the frame it spawns.
            if (
                self.custom_capable
                and self.kind is SpriteKind.SPRITE
                and self.number != GOAL_TAPE
            ):
                rows.append(
                    Field(
                        key="custom",
                        label="Custom",
                        kind=Flags(((0b10, "Custom sprite"),)),
                        read=lambda spr: spr.extra_bits,
                        write=lambda spr, value: replace(spr, extra_bits=value),
                        hint="Set, this record spawns the project's own "
                        "sprite of this number -- its code and properties "
                        "under Project > Source Files -- instead of the "
                        "game's.",
                    )
                )
            if self.number == GOAL_TAPE:
                rows.append(
                    Field(
                        key="exit",
                        label="Exit",
                        kind=choices(GOAL_EXITS),
                        read=lambda spr: spr.extra_bits,
                        write=lambda spr, value: replace(spr, extra_bits=value),
                        hint="Which exit crossing this tape activates. 2 "
                        "moves the player to the Yoshi's Island submap; "
                        "3 has no event on the shipped overworld.",
                    )
                )
        elif self.number in SCROLL_TYPES:
            # A scroll command spends the bits a position and the extra bits
            # would use on one field, the layer's scroll type, so the position
            # rows are replaced by this one rather than shown beside it -- and
            # only for a command that reads the type; the others load one
            # behaviour whatever the bits hold, and a field over them would be
            # a choice that changes nothing. The list is the command's own
            # (:data:`SCROLL_TYPES`), and a value past it -- a record placed
            # by an editor that wrote a position into these bits -- stays
            # selectable as its number, as an unlisted sprite number does.
            rows.append(
                Field(
                    key="scroll-type",
                    label="Scroll type",
                    kind=choices(SCROLL_TYPES[self.number]),
                    read=lambda spr: _scroll_type(spr, shape),
                    write=lambda spr, value: _write_scroll_type(spr, value, shape),
                    hint="Which of this command's scrolling behaviours it "
                    "sets for its layer.",
                )
            )
        rows += record_rows("Sprite")
        return rows


def _sprite_choices() -> list[tuple[int, str]]:
    """Every sprite number, with the name the disassembly gives it.

    The whole byte, not only the named part: unlike an object number, a sprite
    number is meaningful across the range -- the shooters, generators and
    loaders are all up there -- and :func:`name_of` already does the arithmetic
    that turns a number into whichever table names it.
    """
    return [(number, f"{hexnum(number)} {name_of(number)}") for number in range(0x100)]


def _scroll_type(sprite: Sprite, shape: Geometry) -> int:
    """A scroll command's type: the top six bits of its first byte.

    The loader keeps them for the layer's scrolling behaviour (``LSR / LSR``
    into ``!RAM_SMW_L1ScrollSpr_ScrollTypeIndex``), and they are the same six
    bits an ordinary sprite spends on its across axis and its extra bits.
    """
    across = sprite.column if shape.vertical else sprite.row
    return ((across & 0x0F) << 2) | (sprite.extra_bits & 0x03)


def _write_scroll_type(sprite: Sprite, value: int, shape: Geometry) -> Sprite:
    """The command with a new scroll type.

    Written through the *semantic* fields the six bits are made of, not over
    the record's bytes: :func:`_sprite_bytes` builds byte 0 from the across axis
    and the extra bits and never looks at :attr:`Sprite.data`, so a raw-byte
    edit would be discarded by the next rewrite without saying so.
    """
    across = sprite.column if shape.vertical else sprite.row
    across = (across & ~0x0F) | ((value >> 2) & 0x0F)
    if shape.vertical:
        moved = replace(sprite, column=across)
    else:
        moved = replace(sprite, row=across)
    return replace(moved, extra_bits=value & 0x03)


def _walk(
    stream: bytes, start: int, counts: Mapping[int, int], list_format: bool
) -> Generator[tuple[int, int], None, int]:
    """Each record of the stream at ``start`` as ``(offset, base)``, and where
    the stream ends as the generator's return value.

    The one walk of a sprite stream, so where a record sits, which rows its
    list has reached and where the stream stops can never come from two
    readings of the same bytes. ``offset`` is the record's first byte and
    ``base`` the list's vertical base in rows; the end is one past the
    terminator, or where the walk gave up on bytes that hold none.
    """
    deep = list_format and len(stream) > start and bool(stream[start] & NEW_LIST)
    base = 0
    cursor = start + 1  # past the header byte: memory setting and buoyancy
    for _ in range(MAX_RECORDS):
        if cursor >= len(stream):
            return cursor
        if stream[cursor] == TERMINATOR:
            if not deep:
                return cursor + 1
            if cursor + 1 >= len(stream):
                return cursor + 1
            # A command: the base, the end, or the escape for a record whose
            # own first byte is $FF -- which is then read as that record,
            # from its first byte on.
            command = stream[cursor + 1]
            if command == LIST_END:
                return cursor + 2
            if command != TERMINATOR:
                # The base's seven bits, as the cartridge reads them: its
                # `ASL` into the Y high byte drops the eighth, so a byte the
                # format reserves ($80-$FD) reads as the base below it.
                base = (command & LIST_BASE_MAX) * SPRITE_ROWS
                cursor += 2
                continue
            cursor += 1
        if cursor + RECORD_SIZE > len(stream):
            return cursor
        yield cursor, base
        first, number = stream[cursor], stream[cursor + 2]
        cursor += RECORD_SIZE
        if counts and is_custom_record(first, number):
            # A custom record's extra bytes, stepped over exactly as the
            # loader's stride does.
            cursor += counts.get(number, 0)
    return cursor


def sprite_records(
    stream: bytes, counts: Mapping[int, int] = {}, list_format: bool = False
) -> Iterator[tuple[int, int]]:
    """Each record of a sprite stream, in order, as ``(offset, base)``.

    ``counts`` is the custom sprites' extra-byte stride -- empty where the
    cartridge reads no custom bit -- and ``list_format`` whether it reads the
    header's bit 5 as Lunar Magic's list format.
    """
    yield from _walk(stream, 0, counts, list_format)


def stream_end(
    image: bytes, start: int, counts: Mapping[int, int] = {}, list_format: bool = False
) -> int:
    """One past the last byte of the sprite stream at ``start`` in ``image``."""
    walk = _walk(image, start, counts, list_format)
    while True:
        try:
            next(walk)
        except StopIteration as done:
            return done.value


def parse_sprites(
    stream: bytes,
    shape: Geometry,
    custom_sprites: bool = False,
    extra_counts: Mapping[int, int] = {},
    custom_names: Mapping[int, str] = {},
    list_format: bool = False,
) -> list[Sprite]:
    """Read a sprite stream into placed sprites.

    ``stream`` is the one-byte header followed by three-byte records; a
    terminator or a short tail ends it. ``shape`` decides the axis swap, so the
    same stream reads differently in a vertical level -- which is not a quirk of
    this code but of the loader it follows. ``custom_sprites`` says whether the
    cartridge these records are for reads the second extra bit as the custom
    flag -- see :attr:`Sprite.custom` -- and ``extra_counts`` how many extra
    bytes each custom number's records carry behind their three, which is the
    loader's own stride: a stream read under the wrong counts misparses from
    the first custom record on, exactly as the cartridge would.
    ``custom_names`` is what the project calls each custom number, stamped
    onto the records the bit marks so everything derived from one -- the
    status bar, the properties heading, the create panel's key -- says the
    project's own word for it. ``list_format`` says whether the cartridge
    reads the header's bit 5 as Lunar Magic's list format -- the
    ``level-dimensions`` feature on a base whose loader is the game's own;
    the stock game reads the bit as part of the memory setting, and the
    stream is then three-byte records to the first ``$FF`` whatever the
    header holds.
    """
    sprites = []
    deep = list_format and bool(stream and stream[0] & NEW_LIST)
    stride = extra_counts if custom_sprites else {}
    for offset, base in sprite_records(stream, stride, list_format):
        record = stream[offset : offset + RECORD_SIZE]
        first, second, number = record
        extra = b""
        named = ""
        if custom_sprites and is_custom_record(first, number):
            held = extra_counts.get(number, 0)
            extra = stream[offset + RECORD_SIZE : offset + RECORD_SIZE + held]
            named = custom_names.get(number, "")

        screen = (second & 0x0F) | ((first << 3) & 0x10)
        along = screen * SCREEN_COLUMNS + (second >> 4)
        # Bit 0 only. Bits 2-3 are the extra bits, riding in the same byte.
        across = (first >> 4) | ((first & 0x01) << 4)
        # The list's vertical base reaches the rows past the five bits, in a
        # horizontal level; a vertical one counts rows by screens and the
        # loader's base is meaningless there, so it is not applied.
        if not shape.vertical:
            across += base
        column, row = (across, along) if shape.vertical else (along, across)
        sprites.append(
            Sprite(
                number=number,
                column=column,
                row=row,
                screen=screen,
                extra_bits=(first >> 2) & 0x03,
                index=len(sprites),
                offset=offset,
                data=record,
                custom_capable=custom_sprites,
                extra_bytes=extra,
                custom_name=named,
                deep=deep,
                vertical=shape.vertical,
            )
        )
    return sprites


def encode_sprites(
    sprites: Iterable[Sprite], shape: Geometry, header: int, list_format: bool = False
) -> bytes:
    """Write placed sprites back out as a sprite stream, header and terminator.

    The exact inverse of :func:`parse_sprites` for a stream nobody has edited:
    ``encode_sprites(parse_sprites(s, shape), shape, s[0]) == s``. Simpler than
    the object stream's encoder in the one way that matters -- every record is
    three bytes and none of them is a command that moves a cursor -- so the list
    that goes in is the list that comes out, record for record, and a caller can
    zip its own identities back on by position.

    ``header`` is the byte the stream opens with: the sprite memory setting,
    the buoyancy flags and the list-format bit. Not a record; read here for
    :data:`NEW_LIST` alone, which with ``list_format`` decides whether the
    stream carries base commands, and passed through otherwise so a stream can
    be rewritten without the caller having to know what is in it.

    Raises :class:`UnencodableSprite` for the one placement the format cannot
    hold -- see the exception.
    """
    stream = bytearray((header,))
    deep = list_format and bool(header & NEW_LIST)
    base = 0
    for sprite in sprites:
        if deep and not shape.vertical:
            # The vertical base the record needs: the unit of thirty-two
            # rows its row is in, set by a command where it changes.
            wanted = (sprite.row // SPRITE_ROWS) * SPRITE_ROWS
            if wanted != base:
                stream += bytes((TERMINATOR, wanted // SPRITE_ROWS))
                base = wanted
        record = _sprite_bytes(sprite, shape, escape=deep)
        if deep and record[0] == TERMINATOR:
            stream.append(TERMINATOR)  # the escape: an $FF that is a record
        stream += record
        # The record's own extra bytes, behind its three -- the loader's
        # stride for a custom number that declares any. What the record
        # holds is what goes back out; keeping them to the declared count is
        # the document's business, at the moment the count is a question.
        stream += sprite.extra_bytes
    stream.append(TERMINATOR)
    if deep:
        stream.append(LIST_END)
    return bytes(stream)


def _sprite_bytes(sprite: Sprite, shape: Geometry, escape: bool = False) -> bytes:
    """One sprite as its three bytes.

    Every field lands back in the bits :func:`parse_sprites` reads it out of,
    which for byte 0 means three different ones interleaved: the across axis
    split between its high nibble and bit 0, the extra bits in bits 2-3, and the
    screen's fifth bit in bit 1. They share the byte deliberately, and writing
    the position over all of it is the mistake this function exists to not make.
    """
    along, across = (
        (sprite.row, sprite.column) if shape.vertical else (sprite.column, sprite.row)
    )
    screen, within = divmod(along, SCREEN_COLUMNS)
    first = (
        ((across & 0x0F) << 4)
        | ((across >> 4) & 0x01)
        | (((screen >> 4) & 0x01) << 1)
        | ((sprite.extra_bits & 0x03) << 2)
    )
    if first == TERMINATOR and not escape:
        raise UnencodableSprite(
            f"a sprite at {hexspot(sprite.column, sprite.row)} with extra "
            f"bits {sprite.extra_bits} would end the stream where it stands"
        )
    second = ((within & 0x0F) << 4) | (screen & 0x0F)
    return bytes((first, second, sprite.number))


@dataclass(frozen=True)
class Bounds:
    """A rectangle in image pixels, top-left inclusive."""

    left: int
    top: int
    width: int
    height: int

    def contains(self, x: int, y: int) -> bool:
        return (
            self.left <= x < self.left + self.width
            and self.top <= y < self.top + self.height
        )

    def at(self, x: int, y: int) -> Bounds:
        """The same box with its corner taken as relative to ``(x, y)``."""
        return Bounds(x + self.left, y + self.top, self.width, self.height)


def bounds(sprite: Sprite, art: Mapping[int, tuple[SpriteTile, ...]]) -> Bounds:
    """What the sprite covers on screen: the box its captured tiles fill.

    A sprite is not the block it is recorded on -- a Banzai Bill is five blocks
    wide and a Koopa stands a block taller than its record says. The box the
    game's own drawing code fills is the honest answer to both "what am I
    pointing at" and "where does this reach", and it is the same box either
    question is asked of, so the outline and the hit test cannot disagree.

    The record's block is the origin and :func:`_extent` is the reach from it,
    fallback included -- a sprite with no captured art is its own block, which
    is the floor the marker has always been: the record is in the level and it
    does something, whether or not anything is drawn for it.
    """
    tiles, _ = artwork(sprite.art_key, art)
    column, row = sprite.block
    return _extent(tiles).at(column * BLOCK, row * BLOCK)


def _extent(tiles: Sequence[SpriteTile]) -> Bounds:
    """The box a capture's tiles fill, measured from the sprite's own origin.

    Offsets are signed, so ``left`` and ``top`` are negative for anything
    reaching above or to the left of the record's block. No tiles at all -- a
    spawner, a command, or a sprite the probe could not make draw -- is one
    block at the origin: the floor a marker and a glyph are drawn in, so the
    outline, the hit test and the picture agree about a stood-in sprite.
    """
    if not tiles:
        return Bounds(0, 0, BLOCK, BLOCK)
    left = min(tile.x for tile in tiles)
    top = min(tile.y for tile in tiles)
    right = max(tile.x + _tile_side(tile) for tile in tiles)
    bottom = max(tile.y + _tile_side(tile) for tile in tiles)
    return Bounds(left, top, right - left, bottom - top)


def _tile_side(tile: SpriteTile) -> int:
    """How far one OAM object reaches from its own corner. A large object is the
    four quadrants of a block, whichever way it is flipped."""
    return BLOCK if tile.large else TILE


def stack_at(
    sprites: list[Sprite],
    x: int,
    y: int,
    art: Mapping[int, tuple[SpriteTile, ...]],
) -> list[Sprite]:
    """Every sprite covering an image pixel, front to back.

    Reversed, because later records draw on top: the first of the list is what
    the pixel *shows*, and the rest are what is hidden behind it. Sprites
    overlap freely -- a Koopa on a moving platform, a shell inside a block --
    and the whole stack is what lets a repeated click reach past the front one
    instead of forcing the layer off to get at what is under it.
    """
    return [
        sprite for sprite in reversed(sprites) if bounds(sprite, art).contains(x, y)
    ]


def within(
    sprites: Iterable[Sprite],
    left: int,
    top: int,
    right: int,
    bottom: int,
    art: Mapping[int, tuple[SpriteTile, ...]],
) -> list[Sprite]:
    """Every sprite whose artwork reaches into a **pixel** rectangle, in record
    order.

    Pixels rather than blocks, because that is what a sprite's box is measured
    in -- and touching is enough, for the reason it is enough for an object: a
    Banzai Bill is five blocks wide, and a box over its nose has caught the
    Banzai Bill.
    """
    caught = []
    for sprite in sprites:
        box = bounds(sprite, art)
        if (
            box.left <= right
            and box.left + box.width > left
            and box.top <= bottom
            and box.top + box.height > top
        ):
            caught.append(sprite)
    return caught


def at(
    sprites: list[Sprite],
    x: int,
    y: int,
    art: Mapping[int, tuple[SpriteTile, ...]],
) -> Sprite | None:
    """The sprite covering an image pixel, if any. Later records win, as they
    draw on top."""
    stack = stack_at(sprites, x, y, art)
    return stack[0] if stack else None
