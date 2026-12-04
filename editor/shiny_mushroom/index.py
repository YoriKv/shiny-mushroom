"""Where every object and sprite in a cartridge is, by id and by name.

Answers "which levels have a spring board in them, and where" without loading a
single one of them. The whole cartridge is walked once when a ROM is opened and
the result is a lookup: an id or a name, and the places it occurs, in level
order. :mod:`shiny_mushroom.live_index` keeps that lookup true of the project as
Save would leave it -- the level being edited and the levels saved since the
last build -- by replacing one level's entry at a time (:meth:`LevelIndex.put_level`).

**No emulator, and that is what makes it affordable.** Asking the game to load a
level costs ~150 ms, so indexing 512 of them that way would be well over a
minute of the user waiting. But neither stream needs the game: both are in the
cartridge, and :func:`~shiny_mushroom.objects.parse_objects` and
:func:`~shiny_mushroom.sprites.parse_sprites` already read them from bytes.
Everything else a level's shape depends on -- the screen count, the level mode,
whether Layer 2 is a background -- is a byte of the ROM too.

**Every occurrence carries its own name**, read where it was found: a
standard object's in the tileset of the level it is in, an extended object's
and a sprite's from the bundled metadata (or the project's name for a custom
sprite). A number means different things in different tilesets, so no single
name belongs to standard object ``$30`` -- but each *use* of it has one, and
that is what a name query matches (:meth:`LevelIndex.find_named`).

The same sweep answers a second question, and gets it for nothing: **which
sprite tilesets the cartridge places each sprite number under**
(:meth:`LevelIndex.shipped_under`). Every level's header is already being read
for the level's shape, and the sprite tileset is one nibble of it. It is the
evidence behind whether a sprite's graphics will be loaded where you are putting
it -- see :func:`~shiny_mushroom.catalog.art_verdict` for why that is evidence
and not a rule -- and it stays the cartridge's: an unsaved placement is not
evidence of what the game ships.

**Levels sharing a stream are indexed once.** The stock cart points 277 of its
512 level slots at one unused stream, and a search that reported all 277 would
put 276 copies of the same record between the user and the next real one. Two
levels are the same entry here exactly when the cartridge's own pointer tables
send them to the same bytes -- so a hack whose levels are all distinct loses
nothing, and the collapse can never merge two levels that differ.
"""

from __future__ import annotations

from collections.abc import Hashable, Iterable, Mapping
from dataclasses import dataclass
from enum import Enum

from shiny_mushroom.addresses import Addresses
from shiny_mushroom.cart_image import (
    extra_byte_counts,
    layer1_start,
    layer2_is_background,
    level_dimensions_bytes,
    object_stream,
    sprite_lists,
    sprite_start,
    sprite_stream,
    vertical_level,
)
from shiny_mushroom.header import HEADER_SIZE, field_value
from shiny_mushroom.hexnum import hexnum, hexspot
from shiny_mushroom.level_dimensions import effective_rows as dimension_rows
from shiny_mushroom.level_geometry import HORIZONTAL_ROWS, Geometry, level_shape
from shiny_mushroom.metadata import OBJECTS
from shiny_mushroom.objects import EXTENDED_OBJECT, LevelObject, parse_objects
from shiny_mushroom.sprites import Sprite, name_of, parse_sprites
from shiny_mushroom.words import matches_search, search_needles
from smw_tools.features import CUSTOM_SPRITES
from smw_tools.levels import LEVEL_COUNT


class SearchKind(Enum):
    """What a search is over.

    Three, because an id means three different things depending on which stream
    it is read from and which half of an object record it sits in. ``$0E`` is a
    tileset object, an extended object and a sprite all at once, and none of the
    three is in the same place as the others.
    """

    STANDARD = "standard object"
    EXTENDED = "extended object"
    SPRITE = "sprite"

    @property
    def label(self) -> str:
        """What to put in front of a user."""
        return self.value.capitalize()

    def name_of(self, number: int) -> str:
        """What ``number`` is called, where that can be said at all.

        A standard object's name is a property of the **level's tileset**, and
        an index spans every tileset in the cartridge -- so there is no one
        answer and this gives none, rather than picking a tileset and being
        wrong for the other fourteen. The other two are tileset-independent.
        """
        if self is SearchKind.SPRITE:
            return name_of(number)
        if self is SearchKind.EXTENDED:
            return OBJECTS.extended.get(number, "")
        return ""

    @property
    def limit(self) -> int:
        """One past the largest id this kind can hold.

        An object number is six bits; an extended object number and a sprite
        number are both a whole byte.
        """
        return 0x40 if self is SearchKind.STANDARD else 0x100


@dataclass(frozen=True)
class Occurrence:
    """One record, and enough about it to go and look at it.

    :attr:`offset` is what identifies it in the stream it was read from -- the
    same byte offset :class:`~shiny_mushroom.objects.LevelObject` and
    :class:`~shiny_mushroom.sprites.Sprite` are told apart by, and the reason a
    jump can select the record it found rather than the first one that looks
    like it. The position is carried as well because it is what a search result
    *reads* as, and because scrolling to it must not wait for the level.
    """

    kind: SearchKind
    number: int
    level: int
    column: int
    row: int
    screen: int
    offset: int
    #: What the record is called where it is: a standard object in its own
    #: level's tileset, anything else as the metadata (or the project, for a
    #: custom sprite) names it. Empty where nothing names it.
    name: str = ""
    #: The record's uid in the level the editor holds, for an occurrence read
    #: out of that document; ``None`` for one read from a file. An edit moves
    #: every offset after it and the uid does not move, so this is what a
    #: result held across an edit is recognised by.
    uid: int | None = None
    #: Which reading of the held level :attr:`uid` belongs to. A level read
    #: afresh numbers its records from one again, so a uid means nothing
    #: outside the reading that handed it out -- see
    #: :attr:`shiny_mushroom.live_index.LiveIndex.reading`.
    reading: int | None = None
    #: The bytes :attr:`offset` is an offset into: equal for two occurrences
    #: read from the same bytes, and only then are their offsets comparable.
    #: An edit rewrites the stream, so the held document's records are of
    #: bytes no file holds. ``None`` where nothing says.
    stream: Hashable = None

    def describe(self) -> str:
        """One line for a readout: which level, and where in it."""
        return f"{hexnum(self.level, 3)} at {hexspot(self.column, self.row)}"


def _stream_order(occurrence: Occurrence) -> tuple[bool, int]:
    """Objects before sprites, each stream by offset: the order a level's
    records are listed in. Standard and extended objects share one stream, so
    they share one ordering."""
    return occurrence.kind is SearchKind.SPRITE, occurrence.offset


type _Key = tuple[SearchKind, int]


class LevelIndex:
    """Every occurrence in a cartridge, by level, kind and id.

    Built by :func:`build_index`; empty by default, which is what a window
    holding no ROM has and what keeps every caller from having to test for one.
    Kept by level rather than by id so that :meth:`put_level` replaces one
    level's records without touching the other two hundred: an answer by id is
    then a walk over the levels, which is a few hundred dictionary lookups.
    """

    def __init__(
        self,
        occurrences: Mapping[SearchKind, Mapping[int, Iterable[Occurrence]]]
        | None = None,
        levels: Iterable[int] = (),
        sprite_tilesets: Mapping[int, frozenset[int]] | None = None,
    ) -> None:
        found: dict[int, list[Occurrence]] = {level: [] for level in levels}
        for ids in (occurrences or {}).values():
            for of_id in ids.values():
                for occurrence in of_id:
                    found.setdefault(occurrence.level, []).append(occurrence)
        self._records: dict[int, tuple[Occurrence, ...]] = {}
        self._by_id: dict[int, dict[_Key, tuple[Occurrence, ...]]] = {}
        self._order: tuple[int, ...] | None = None
        for level, records in found.items():
            self._store(level, tuple(sorted(records, key=_stream_order)))
        #: Sprite number -> the **sprite tilesets** the cartridge itself places
        #: it under. See :meth:`shipped_under`.
        self._sprite_tilesets = dict(sprite_tilesets or {})

    @classmethod
    def of_levels(
        cls,
        found: Mapping[int, Iterable[Occurrence]],
        sprite_tilesets: Mapping[int, frozenset[int]] | None = None,
    ) -> LevelIndex:
        """An index of these levels' records, each level's in stream order."""
        index = cls(sprite_tilesets=sprite_tilesets)
        for level, records in found.items():
            index.put_level(level, records)
        return index

    @property
    def levels(self) -> tuple[int, ...]:
        """The levels indexed -- one per distinct pair of streams, so shorter
        than the cartridge's level count wherever slots are shared."""
        if self._order is None:
            self._order = tuple(sorted(self._records))
        return self._order

    def records(self, level: int) -> tuple[Occurrence, ...]:
        """Everything indexed in ``level``, objects then sprites."""
        return self._records.get(level, ())

    def put_level(self, level: int, records: Iterable[Occurrence] | None) -> bool:
        """Replace what ``level`` holds, or take it out with ``None``; whether
        anything changed.

        The one way the index moves after it is built, so an edit costs the
        records of the level it was made in and nothing else.
        """
        if records is None:
            if level not in self._records:
                return False
            del self._records[level]
            del self._by_id[level]
            self._order = None
            return True
        held = tuple(sorted(records, key=_stream_order))
        if level in self._records and self._records[level] == held:
            return False
        if level not in self._records:
            self._order = None
        self._store(level, held)
        return True

    def _store(self, level: int, records: tuple[Occurrence, ...]) -> None:
        by_id: dict[_Key, list[Occurrence]] = {}
        for occurrence in records:
            by_id.setdefault((occurrence.kind, occurrence.number), []).append(
                occurrence
            )
        self._records[level] = records
        self._by_id[level] = {key: tuple(found) for key, found in by_id.items()}

    def find(self, kind: SearchKind, number: int) -> tuple[Occurrence, ...]:
        """Every occurrence of ``number``, in level order then stream order.

        Empty for an id that occurs nowhere, which is an ordinary answer: most
        of the 256 sprite numbers are not in the stock cart.
        """
        key = (kind, number)
        return tuple(
            occurrence
            for level in self.levels
            for occurrence in self._by_id[level].get(key, ())
        )

    def find_named(self, kind: SearchKind | None, query: str) -> tuple[Occurrence, ...]:
        """Every occurrence of ``kind`` -- of all three for ``None`` -- whose
        :attr:`~Occurrence.name` carries every word of ``query``, in any order
        and case blind: the editor's one filter rule,
        :func:`~shiny_mushroom.words.matches_search`.

        A standard object matches by its name *in the tileset of the level it
        is in*: "ledge" finds object ``$30`` where that tileset calls it a
        ledge and not where it is something else. In level order then stream
        order, like :meth:`find` -- across kinds too, the objects' stream
        before the sprites' -- so the order is the one a level's records are
        listed in whichever kinds match; empty for a query with no words.
        """
        needles = search_needles(query)
        if not needles:
            return ()
        # One verdict per distinct name: a search over sixteen thousand records
        # asks about a few hundred names.
        verdicts: dict[str, bool] = {}
        found: list[Occurrence] = []
        for level in self.levels:
            for occurrence in self._records[level]:
                if kind is not None and occurrence.kind is not kind:
                    continue
                verdict = verdicts.get(occurrence.name)
                if verdict is None:
                    verdict = verdicts[occurrence.name] = bool(
                        occurrence.name
                    ) and matches_search(occurrence.name, needles)
                if verdict:
                    found.append(occurrence)
        return tuple(found)

    def count(self, kind: SearchKind, number: int) -> int:
        return len(self.find(kind, number))

    def ids(self, kind: SearchKind) -> tuple[int, ...]:
        """Which ids of this kind occur anywhere, ascending."""
        return tuple(
            sorted(
                {
                    number
                    for by_id in self._by_id.values()
                    for found, number in by_id
                    if found is kind
                }
            )
        )

    def total(self, kind: SearchKind) -> int:
        """How many records of this kind the index holds."""
        return sum(
            1
            for records in self._records.values()
            for occurrence in records
            if occurrence.kind is kind
        )

    def shipped_under(self, number: int) -> frozenset[int]:
        """Which **sprite tilesets** this cartridge places sprite ``number``
        under.

        The evidence behind "will this sprite's graphics be loaded here", and it
        is evidence rather than a rule: SMW has no table saying which GFX files
        a sprite needs. What it draws is decided by its own drawing code and by
        which of ``SpriteGFXList``'s four files the level's **sprite tileset**
        (header byte 2, bits 0-3) put in SP1-SP4 -- and that field is chosen
        independently of the level tileset, so a sprite genuinely can be placed
        somewhere its artwork is not loaded.

        What the shipped cartridge does is the best answer available without
        running the game for every sprite in every tileset. An **empty** set is
        therefore not "this sprite is broken everywhere": it means the cart
        never places this number at all, and nothing is known either way. The
        two have to stay distinguishable -- see
        :func:`~shiny_mushroom.catalog.art_verdict`. Read once off the
        cartridge and never moved by :meth:`put_level`: a sprite placed a
        moment ago is not evidence of where its artwork loads.
        """
        return self._sprite_tilesets.get(number, frozenset())

    def __bool__(self) -> bool:
        return any(self._records.values())


@dataclass(frozen=True)
class CartridgeReading:
    """One sweep of a cartridge: each walked level's records, which level
    stands for which, and where each sprite number is shipped."""

    #: Representative level -> its records, objects then sprites.
    found: dict[int, tuple[Occurrence, ...]]
    #: Every level number whose pointers resolve -> the representative that
    #: reads the same streams (itself, for most).
    claims: dict[int, int]
    #: Sprite number -> the sprite tilesets the cartridge places it under.
    sprite_tilesets: dict[int, frozenset[int]]

    def index(self) -> LevelIndex:
        return LevelIndex.of_levels(self.found, self.sprite_tilesets)


def build_index(
    rom: bytes, *, where: Addresses, names: Mapping[int, str] | None = None
) -> LevelIndex:
    """Walk every level in ``rom`` and index what is in it.

    ``rom`` is the **headerless** image, like every other offset in
    :mod:`shiny_mushroom.emu.smw`, and ``where`` is the ROM base it was
    assembled from -- the pointer tables this walk follows are the base's, not
    the game's, so a project built on another one is indexed through its own.
    ``names`` is the project's names for its custom sprites.

    Total by construction: a file that is not a Super Mario World cartridge is
    an ordinary thing to open -- the window draws any file as a byte map -- and
    an index of one is empty rather than an exception. A level whose pointers do
    not resolve is skipped for the same reason: one broken entry in a hack must
    not cost the other 511.
    """
    return read_cartridge(rom, where=where, names=names).index()


def read_cartridge(
    rom: bytes,
    *,
    where: Addresses,
    names: Mapping[int, str] | None = None,
    stream: Hashable = None,
) -> CartridgeReading:
    """:func:`build_index`'s sweep, with what a live index needs kept apart:
    which level each level number is filed under. ``stream`` tags every
    occurrence (:attr:`Occurrence.stream`)."""
    found: dict[int, tuple[Occurrence, ...]] = {}
    # Sprite number -> the sprite tilesets it is shipped under. Collected on the
    # same sweep because it is the same walk: every level's header is already
    # being read for its shape, and the field is one nibble of it.
    tilesets: dict[int, set[int]] = {}
    claims = _representatives(rom, where)
    for level in sorted(set(claims.values())):
        records = _read_level(rom, level, where, names or {}, stream)
        if records is None:
            continue
        found[level] = records
        sprite_tileset = _sprite_tileset(rom, level, where)
        if sprite_tileset is None:
            continue
        for occurrence in records:
            if occurrence.kind is SearchKind.SPRITE:
                tilesets.setdefault(occurrence.number, set()).add(sprite_tileset)
    return CartridgeReading(
        found,
        {level: rep for level, rep in claims.items() if rep in found},
        {number: frozenset(under) for number, under in tilesets.items()},
    )


def occurrences(
    level: int,
    objects: Iterable[LevelObject],
    sprites: Iterable[Sprite],
    tileset: int,
    *,
    reading: int | None = None,
    stream: Hashable = None,
) -> tuple[Occurrence, ...]:
    """One level's records as occurrences, each named where it is.

    ``tileset`` is the level's FG/BG tileset (header byte 4), which is what a
    standard object's number means in. ``reading`` is given for records out of
    the document the editor holds, and keeps each record's uid with it;
    ``stream`` names the bytes their offsets are into.
    """
    uids = reading is not None
    found = [
        Occurrence(
            *_object_entry(obj),
            level=level,
            column=obj.column,
            row=obj.row,
            screen=obj.screen,
            offset=obj.offset,
            name=obj.name(tileset),
            uid=obj.uid if uids else None,
            reading=reading,
            stream=stream,
        )
        for obj in objects
    ]
    found += [
        Occurrence(
            SearchKind.SPRITE,
            sprite.number,
            level,
            sprite.column,
            sprite.row,
            sprite.screen,
            sprite.offset,
            name=sprite.name,
            uid=sprite.uid if uids else None,
            reading=reading,
            stream=stream,
        )
        for sprite in sprites
    ]
    return tuple(found)


def _sprite_tileset(rom: bytes, level: int, where: Addresses) -> int | None:
    """A level's sprite tileset: header byte 2, bits 3-0.

    Its own field, and **not** the tileset that decides what an object number
    means -- that is byte 4. The two are chosen independently, which is the
    whole reason a sprite's graphics are a question worth asking and an object's
    are not. ``None`` for a level whose header cannot be read, which the caller
    treats as "this level is no evidence" rather than as a tileset.
    """
    try:
        base = layer1_start(rom, level, where=where)
    except (ValueError, IndexError):
        return None
    header = rom[base : base + HEADER_SIZE]
    if len(header) < HEADER_SIZE:
        return None
    return header[2] & 0x0F


def _representatives(rom: bytes, where: Addresses) -> dict[int, int]:
    """Every level number -> the level walked for it: one per distinct pair of
    streams.

    One ascending pass, and the lowest level to claim a pair of streams keeps
    it. Every level in the cartridge can be opened -- the emulated loader holds
    the branch that reads ``$00`` as "no override" open for the numbers the
    request cannot otherwise name -- so the lowest is as good an answer as any
    other and is the one a search result should name.

    A level whose **Layer 1** pointer does not resolve gets no key and is dropped
    here; it would fail in :func:`_read_level` anyway, and this keeps the failure
    in one place. A level whose *sprite* pointer does not resolve is kept, keyed
    on ``None`` in that half -- see :func:`_sprite_key`.
    """
    claimed: dict[tuple[int, int | None], int] = {}
    claims: dict[int, int] = {}
    for level in range(LEVEL_COUNT):
        try:
            key = (
                layer1_start(rom, level, where=where),
                _sprite_key(rom, level, where),
            )
        except (ValueError, IndexError):
            continue
        # The first level to claim a pair of streams keeps it: they are the
        # same bytes reached by several numbers, and one occurrence is what a
        # search result should be.
        claims[level] = claimed.setdefault(key, level)
    return claims


def _sprite_key(rom: bytes, level: int, where: Addresses) -> int | None:
    """Where a level's sprite stream is, for telling two levels apart.

    ``None`` when it cannot be resolved, which on a cartridge whose sprite data
    bank has been hijacked is *every* level -- see
    :func:`~shiny_mushroom.cart_image.sprite_data_bank`. Levels are then told apart
    by their Layer 1 pointer alone, which is a coarser answer than usual and a
    far better one than dropping the whole cartridge: its objects are perfectly
    readable and are most of what is in it.
    """
    try:
        return sprite_start(rom, level, where=where)
    except (ValueError, IndexError):
        return None


def _read_level(
    rom: bytes,
    level: int,
    where: Addresses,
    names: Mapping[int, str],
    tag: Hashable = None,
) -> tuple[Occurrence, ...] | None:
    """Everything in one level, as occurrences.

    ``None`` when the level's own data cannot be read at all, which for a real
    cartridge never happens and for an arbitrary file is the usual answer.

    **The two streams fail independently.** They are resolved through different
    tables and, in the sprite stream's case, through an instruction a hack may
    have replaced -- so a cartridge can perfectly well have readable objects and
    unreachable sprites. Losing the objects too would throw away most of the
    cartridge over the half that broke.
    """
    try:
        base = layer1_start(rom, level, where=where)
        header = rom[base : base + HEADER_SIZE]
        shape = shape_of(rom, level, where=where)
        objects = parse_objects(object_stream(rom, base + HEADER_SIZE), shape)
    except (ValueError, IndexError):
        return None
    try:
        stream = sprite_stream(
            rom,
            sprite_start(rom, level, where=where),
            extra_byte_counts(rom, where=where),
            list_format=sprite_lists(where),
        )
    except (ValueError, IndexError):
        stream = b""
    sprites = read_sprites(stream, shape, rom, where, names)
    return occurrences(
        level, objects, sprites, field_value(header, "fg_bg_tileset"), stream=tag
    )


def read_sprites(
    stream: bytes,
    shape: Geometry,
    rom: bytes,
    where: Addresses,
    names: Mapping[int, str],
) -> list[Sprite]:
    """One level's sprite records, or none where they cannot be read.

    Read with the cartridge's own custom-sprite facts -- the extra-byte stride
    off its count table, the custom bit only where its features say the
    loader reads one -- so what the search finds is what the level places.
    """
    if not stream:
        return []
    try:
        return parse_sprites(
            stream,
            shape,
            CUSTOM_SPRITES.id in where.base.features,
            extra_byte_counts(rom, where=where),
            names,
            list_format=sprite_lists(where),
        )
    except (ValueError, IndexError):
        return []


def _object_entry(obj: LevelObject) -> tuple[SearchKind, int]:
    """Which kind an object record is searchable as, and under which id.

    Object number ``$00`` is not an object: its settings byte is a second
    opcode, so the id that matters for one of those is the settings byte and the
    kind is :attr:`SearchKind.EXTENDED`. That covers the screen exit and the
    screen jump as well -- they are extended objects ``$00`` and ``$01``, and
    being able to find every exit in a cartridge is worth more than excluding
    them for placing no tiles.
    """
    if obj.number == EXTENDED_OBJECT:
        return SearchKind.EXTENDED, obj.settings
    return SearchKind.STANDARD, obj.number


def kind_of(record: LevelObject | Sprite) -> tuple[SearchKind, int]:
    """What a held record is searched as: its kind and its id."""
    if isinstance(record, Sprite):
        return SearchKind.SPRITE, record.number
    return _object_entry(record)


def shape_of(rom: bytes, level: int, *, where: Addresses) -> Geometry:
    """A level's shape, read entirely off the cartridge.

    The one part that is not simply a header field is ``vertical``: header byte
    1 holds a level *mode*, and whether that mode is vertical is a byte of
    ``VerticalTable`` -- see :func:`~shiny_mushroom.cart_image.vertical_level`. It
    matters here as much as anywhere, because a vertical level swaps the
    position nibbles of every object and sprite record in it.
    """
    base = layer1_start(rom, level, where=where)
    return shape_from_header(rom, level, rom[base : base + HEADER_SIZE], where=where)


def shape_from_header(
    rom: bytes,
    level: int,
    header: bytes,
    *,
    where: Addresses,
    dimensions: bytes | None = None,
) -> Geometry:
    """A level's shape from its five header bytes, with the rest read off the
    cartridge -- :func:`shape_of` for a header that is not the cartridge's, such
    as one a project has saved. ``dimensions`` is the level's dimensions row
    where the caller holds one, and the cartridge's otherwise.
    """
    if len(header) < HEADER_SIZE:
        raise ValueError(f"level {hexnum(level, 3)} has no header in this image")
    mode = header[1] & 0x1F
    if dimensions is None:
        dimensions = level_dimensions_bytes(rom, level, where=where)
    return level_shape(
        screen_count=(header[0] & 0x1F) + 1,
        vertical=vertical_level(rom, mode, where=where),
        layer2_background=layer2_is_background(rom, level, where=where),
        rows=dimension_rows(dimensions[0], mode) if dimensions else HORIZONTAL_ROWS,
    )
