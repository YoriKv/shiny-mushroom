"""An arrival: where and how the player enters a level, whichever table said so.

Lunar Magic's level format describes the same thing three times, in three
packings: a level's **main entrance** across the secondary header's four
bytes and three of the four the tool adds, a **secondary entrance** across
six bytes indexed by the entrance number, and a **separate midway entrance**
across four bytes per level. Each names a screen, a position on it, an
entrance action, where the camera starts, and a handful of flags -- and the
secondary entrance's six bytes have a place for every one of them, so that
layout is a superset of the other two.

:class:`Arrival` is those fields once, and this module is the three codecs
onto it, each writing only the bits its packing defines onto bytes the
caller already holds, so everything else in a byte -- the Layer 2 scroll
nibble beside a main entrance's row, the midway screen, a bit the format
leaves spare -- survives a round trip. It also knows where a level container
keeps the midway bytes and the secondary entrance records, beside the
main entrance's, which :mod:`smw_tools.lunar_magic_levels` already reads.

The bit layouts are Lunar Magic's, as the community's write-up of the format
has them, and each is measured against Lunar Magic 3.63's own code running:
a main and a secondary entrance on a save of the stock game, the same rows
entered on both cartridges, and a separate midway entrance on a hack that
uses them, the player read back where these codecs say the bytes put him.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace

from .lunar_magic_container import INFO_BYTES, info_bytes, info_with_bytes

# -- the fields ------------------------------------------------------------------

#: How wide each field is, whichever packing carries it.
SCREEN_MASK = 0x1F
ACTION_MASK = 0x07
COLUMN_MASK = 0x1F  #: ``XXxxx``: a tile column, or the stock index in its low three
ROW_MASK = 0x3FF  #: ``YYYYYYyyyy``: a tile row, or the stock index in its low four
CAMERA_MASK = 0x03  #: one of a layer's four starting heights
OFFSET_MASK = 0x1F  #: ``Fnnnn``: a relative entrance's camera offset, in rows
LEVEL_MASK = 0x1FF

#: The stock position method's indices: eight shared columns, sixteen shared
#: heights -- the low bits of :attr:`Arrival.column` and :attr:`Arrival.row`
#: when :attr:`Arrival.tile` is clear.
STOCK_COLUMN_MASK = 0x07
STOCK_ROW_MASK = 0x0F


@dataclass(frozen=True)
class Arrival:
    """Where the player enters a level, and how.

    ``column`` and ``row`` are read by ``tile``: clear, their low bits index
    the stock game's shared position tables; set -- Lunar Magic's second
    position method -- they are a tile on the level's grid. ``foreground``
    and ``background`` are each layer's starting camera height out of the
    stock four, and with ``relative`` set the two together, under ``offset``'s
    high bit, are instead the camera's distance from the player in rows --
    :attr:`offset` is that five-bit value either way, and :meth:`with_offset`
    writes it.

    ``level`` is the level an arrival loads where its packing names one: a
    secondary entrance's destination, a midway entrance redirected to another
    level. ``None`` is the level the row belongs to.
    """

    screen: int = 0
    column: int = 0
    row: int = 0
    tile: bool = False
    action: int = 0
    foreground: int = 0
    background: int = 0
    relative: bool = False
    offset_high: bool = False
    face_left: bool = False
    slippery: bool = False
    water: bool = False
    level: int | None = None

    def __post_init__(self) -> None:
        for name, mask in (
            ("screen", SCREEN_MASK),
            ("column", COLUMN_MASK),
            ("row", ROW_MASK),
            ("action", ACTION_MASK),
            ("foreground", CAMERA_MASK),
            ("background", CAMERA_MASK),
        ):
            value = getattr(self, name)
            if not 0 <= value <= mask:
                raise ValueError(f"an arrival's {name} is 0-{mask}, not {value}")
        if self.level is not None and not 0 <= self.level <= LEVEL_MASK:
            raise ValueError(f"a level is 0-{LEVEL_MASK}, not {self.level}")

    @property
    def offset(self) -> int:
        """The five bits a relative entrance places the camera by: the two
        camera fields as one nibble, foreground high, under ``offset_high``.
        A row count from the player, ``$10`` up counting back from ``$20``."""
        return (self.offset_high << 4) | (self.foreground << 2) | self.background

    def with_offset(self, offset: int) -> Arrival:
        """This arrival with its camera offset's five bits replaced."""
        if not 0 <= offset <= OFFSET_MASK:
            raise ValueError(f"a camera offset is 0-{OFFSET_MASK}, not {offset}")
        return replace(
            self,
            offset_high=bool(offset & 0x10),
            foreground=(offset >> 2) & CAMERA_MASK,
            background=offset & CAMERA_MASK,
        )

    @property
    def offset_rows(self) -> int:
        """:attr:`offset` as a signed row count, down positive."""
        return self.offset - 0x20 if self.offset_high else self.offset


def _put(byte: int, mask: int, value: int) -> int:
    """``byte`` with the bits under ``mask`` replaced by ``value``, already
    shifted into place."""
    return (byte & ~mask & 0xFF) | (value & mask)


# -- the main entrance -----------------------------------------------------------

#: A main entrance's bytes: the stock secondary header's four, then the four
#: Lunar Magic adds in :mod:`smw_tools.lunar_magic_levels`' order -- entrance,
#: scroll, entrance Y, background.
MAIN_HEADER_BYTES = 4
MAIN_SETTINGS_BYTES = 4


def from_main(header: Sequence[int], settings: Sequence[int]) -> Arrival:
    """The main entrance a level's secondary-header row and its four Lunar
    Magic bytes spell: ``hhhhyyyy 33AAAxxx MMMMffbb NUVEEEEE`` and
    ``IWPXXtTT SHCvvvvv OFYYYYYY RL-ooooo``."""
    h1, h2, h3, h4 = _sized(header, MAIN_HEADER_BYTES, "a secondary-header row")
    entrance, _scroll, entrance_y, background = _sized(
        settings, MAIN_SETTINGS_BYTES, "the Lunar Magic settings"
    )
    return Arrival(
        screen=h4 & SCREEN_MASK,
        column=((entrance >> 3) & 0x03) << 3 | (h2 & 0x07),
        row=(entrance_y & 0x3F) << 4 | (h1 & 0x0F),
        tile=bool(entrance & 0x20),
        action=(h2 >> 3) & ACTION_MASK,
        foreground=(h3 >> 2) & CAMERA_MASK,
        background=h3 & CAMERA_MASK,
        relative=bool(background & 0x80),
        offset_high=bool(entrance_y & 0x40),
        face_left=bool(background & 0x40),
        slippery=bool(entrance & 0x80),
        water=bool(entrance & 0x40),
    )


def onto_main(
    arrival: Arrival, header: Sequence[int], settings: Sequence[int]
) -> tuple[bytes, bytes]:
    """``header`` and ``settings`` with ``arrival`` written over the main
    entrance's bits and every other bit as it was: the scroll nibble, the
    Layer 3 setting, the midway screen, the intro and layout flags, the
    sprite spawn bits, the scroll byte whole, and the background's ``O`` and
    rows."""
    h1, h2, h3, h4 = _sized(header, MAIN_HEADER_BYTES, "a secondary-header row")
    entrance, scroll, entrance_y, background = _sized(
        settings, MAIN_SETTINGS_BYTES, "the Lunar Magic settings"
    )
    h1 = _put(h1, 0x0F, arrival.row)
    h2 = _put(h2, 0x3F, arrival.action << 3 | (arrival.column & 0x07))
    h3 = _put(h3, 0x0F, arrival.foreground << 2 | arrival.background)
    h4 = _put(h4, SCREEN_MASK, arrival.screen)
    entrance = _put(
        entrance,
        0xF8,
        arrival.slippery << 7
        | arrival.water << 6
        | arrival.tile << 5
        | (arrival.column >> 3) << 3,
    )
    entrance_y = _put(entrance_y, 0x7F, arrival.offset_high << 6 | arrival.row >> 4)
    background = _put(background, 0xC0, arrival.relative << 7 | arrival.face_left << 6)
    return bytes((h1, h2, h3, h4)), bytes((entrance, scroll, entrance_y, background))


# -- a secondary entrance --------------------------------------------------------

#: A secondary entrance's bytes, in table order: the destination's low byte,
#: ``bbffyyyy``, ``xxxSSSSS``, ``IPXXDAAA``, ``EFYYYYYY`` and ``RLW-----``.
#: The stock game has the first four and reads three bits of the fourth.
SECONDARY_BYTES = 6

#: ``E`` in the fifth byte: the record is not an arrival at all but an exit
#: to the overworld, and its bytes are an :class:`OverworldExit`'s.
TO_OVERWORLD = 0x80


@dataclass(frozen=True)
class OverworldExit:
    """A secondary entrance that leaves for the overworld instead: Lunar
    Magic's other reading of the six bytes, chosen by :data:`TO_OVERWORLD`.

    ``location`` is the star-pipe index the player is put at when
    ``teleport`` is set, ``event`` the base event when ``use_event`` is, and
    ``action`` how the level is left. ``level`` is the destination the
    record still carries, which nothing reads.
    """

    action: int = 0
    teleport: bool = False
    location: int = 0
    use_event: bool = False
    event: int = 0
    level: int = 0


def from_secondary(record: Sequence[int]) -> Arrival | OverworldExit:
    """What a secondary entrance's six bytes spell. The destination is
    whole: its ninth bit is ``D`` in the fourth byte, which the stock game
    takes from the entrance number instead.

    The second byte's high nibble is ``bbff`` -- the background's height
    above the foreground's, the reverse of a main entrance's ``ffbb`` -- and
    a relative entrance reads the same four bits whole as its offset, in the
    order they are stored."""
    low, b2, b3, b4, b5, b6 = _sized(record, SECONDARY_BYTES, "a secondary entrance")
    level = (b4 & 0x08) << 5 | low
    if b5 & TO_OVERWORLD:
        return OverworldExit(
            action=b4 & ACTION_MASK,
            teleport=bool(b4 & 0x10),
            location=b2,
            use_event=bool(b4 & 0x20),
            event=b3,
            level=level,
        )
    relative = bool(b6 & 0x80)
    high_pair, low_pair = b2 >> 6, (b2 >> 4) & CAMERA_MASK
    return Arrival(
        screen=b3 & SCREEN_MASK,
        column=((b4 >> 4) & 0x03) << 3 | b3 >> 5,
        row=(b5 & 0x3F) << 4 | (b2 & 0x0F),
        tile=bool(b4 & 0x40),
        action=b4 & ACTION_MASK,
        foreground=high_pair if relative else low_pair,
        background=low_pair if relative else high_pair,
        relative=relative,
        offset_high=bool(b5 & 0x40),
        face_left=bool(b6 & 0x40),
        slippery=bool(b4 & 0x80),
        water=bool(b6 & 0x20),
        level=level,
    )


def onto_secondary(arrival: Arrival | OverworldExit, record: Sequence[int]) -> bytes:
    """``record`` with ``arrival`` written over it: every defined bit of the
    six bytes, and the sixth byte's five spare bits as they were. An arrival
    naming no level keeps the record's destination."""
    low, b2, b3, b4, b5, b6 = _sized(record, SECONDARY_BYTES, "a secondary entrance")
    level = (b4 & 0x08) << 5 | low if arrival.level is None else arrival.level
    low, high = level & 0xFF, (level >> 8) << 3
    if isinstance(arrival, OverworldExit):
        return bytes(
            (
                low,
                arrival.location & 0xFF,
                arrival.event & 0xFF,
                arrival.use_event << 5
                | arrival.teleport << 4
                | high
                | (arrival.action & ACTION_MASK),
                TO_OVERWORLD,
                0x00,
            )
        )
    camera = (
        arrival.offset & 0x0F
        if arrival.relative
        else arrival.background << 2 | arrival.foreground
    )
    return bytes(
        (
            low,
            camera << 4 | (arrival.row & 0x0F),
            (arrival.column & 0x07) << 5 | arrival.screen,
            arrival.slippery << 7
            | arrival.tile << 6
            | (arrival.column >> 3) << 4
            | high
            | arrival.action,
            arrival.offset_high << 6 | arrival.row >> 4,
            _put(
                b6,
                0xE0,
                arrival.relative << 7 | arrival.face_left << 6 | arrival.water << 5,
            ),
        )
    )


# -- a separate midway entrance --------------------------------------------------

#: A midway entrance's bytes, in table order: ``IWHMXAAA``, ``yyyyxxxx``,
#: ``RLE-ffbb`` and ``-FYYYYYY``.
MIDWAY_BYTES = 4

#: ``H`` in the first byte: the level has a midway entrance of its own.
#: Clear, the midway entrance is the main one on the midway screen, and only
#: ``M`` -- the midway screen's fifth bit -- is read.
SEPARATE_MIDWAY = 0x20
MIDWAY_SCREEN_HIGH = 0x10

#: ``E`` in the third byte: the midway entrance is another level's, named by
#: the second byte and the third's low bit.
MIDWAY_REDIRECT = 0x20


def midway_is_separate(midway: Sequence[int]) -> bool:
    """Whether a level's four midway bytes give it a midway entrance of its
    own, rather than the main one moved to the midway screen."""
    return bool(_sized(midway, MIDWAY_BYTES, "a midway entrance")[0] & SEPARATE_MIDWAY)


def midway_screen(midway: Sequence[int], header3: int) -> int:
    """The midway screen: the secondary header's nibble under the midway
    bytes' ``M``. Read whether or not the entrance is separate."""
    first = _sized(midway, MIDWAY_BYTES, "a midway entrance")[0]
    return bool(first & MIDWAY_SCREEN_HIGH) << 4 | (header3 >> 4) & 0x0F


def from_midway(midway: Sequence[int], header3: int) -> Arrival:
    """The midway entrance a level's four midway bytes spell, with
    ``header3`` -- the level's third secondary-header byte -- supplying the
    midway screen's low four bits. Always placed at a tile. A redirected
    entrance names its level and carries no position: the two bytes that
    would hold one hold the level instead."""
    b1, b2, b3, b4 = _sized(midway, MIDWAY_BYTES, "a midway entrance")
    common = {
        "screen": midway_screen(midway, header3),
        "tile": True,
        "action": b1 & ACTION_MASK,
        "relative": bool(b3 & 0x80),
        "face_left": bool(b3 & 0x40),
        "slippery": bool(b1 & 0x80),
        "water": bool(b1 & 0x40),
    }
    if b3 & MIDWAY_REDIRECT:
        return Arrival(level=(b3 & 0x01) << 8 | b2, **common)
    return Arrival(
        column=(b1 & 0x08) << 1 | (b2 & 0x0F),
        row=(b4 & 0x3F) << 4 | b2 >> 4,
        foreground=(b3 >> 2) & CAMERA_MASK,
        background=b3 & CAMERA_MASK,
        offset_high=bool(b4 & 0x40),
        **common,
    )


def onto_midway(
    arrival: Arrival, midway: Sequence[int], header3: int
) -> tuple[bytes, int]:
    """``midway`` with ``arrival`` written over it as a separate midway
    entrance, and ``header3`` with the screen's low four bits in its high
    nibble; the spare bits as they were. An arrival naming a level is
    written as a redirect to it."""
    b1, b2, b3, b4 = _sized(midway, MIDWAY_BYTES, "a midway entrance")
    b1 = (
        arrival.slippery << 7
        | arrival.water << 6
        | SEPARATE_MIDWAY
        | (arrival.screen & 0x10)
        | (arrival.column & 0x10) >> 1
        | arrival.action
    )
    flags = arrival.relative << 7 | arrival.face_left << 6
    if arrival.level is not None:
        # The camera bits beside the level's ninth say nothing on a redirect
        # and Lunar Magic leaves what was in them: so does this.
        b2 = arrival.level & 0xFF
        b3 = _put(b3, 0xE1, flags | MIDWAY_REDIRECT | arrival.level >> 8)
    else:
        b2 = (arrival.row & 0x0F) << 4 | (arrival.column & 0x0F)
        b3 = _put(b3, 0xEF, flags | arrival.foreground << 2 | arrival.background)
        b4 = _put(b4, 0x7F, arrival.offset_high << 6 | arrival.row >> 4)
    return bytes((b1, b2, b3, b4)), _put(header3, 0xF0, (arrival.screen & 0x0F) << 4)


# -- the bytes in a container ----------------------------------------------------

#: Where a container of format 3 keeps a level's four midway bytes in its
#: level-information slot, in table order: behind the secondary header's
#: seven and ahead of the byte the tool leaves spare.
MIDWAY_INFO_OFFSETS: tuple[int, ...] = (0x09, 0x0A, 0x0B, 0x0C)


def slot_midway(format: int, info: bytes) -> bytes | None:
    """The four midway bytes a container's level-information slot carries,
    given the file's format byte and the slot whole, or ``None`` for a
    format before 3 or a slot that is not the tool's."""
    return info_bytes(format, info, MIDWAY_INFO_OFFSETS)


def with_container_midway(info: bytes, midway: Sequence[int]) -> bytes:
    """``info`` -- a container's level-information slot -- with the four
    midway bytes written where a format-3 file keeps them."""
    held = bytes(_sized(midway, MIDWAY_BYTES, "a midway entrance"))
    if len(info) != INFO_BYTES:
        raise ValueError(
            f"a level-information slot is {INFO_BYTES} bytes, not {len(info)}"
        )
    return info_with_bytes(info, MIDWAY_INFO_OFFSETS, held)


#: A container's secondary-entrance region: eight bytes of the container's
#: own, then eight a record -- the entrance number as a word, the entrance's
#: second to sixth bytes, and one the tool leaves spare. The destination's
#: low byte is not in the record: it is the level the container was saved
#: from.
ENTRANCE_REGION_HEADER = 8
ENTRANCE_RECORD_BYTES = 8


def container_entrances(region: bytes, level: int) -> dict[int, bytes]:
    """The secondary entrances a container's region records, by entrance
    number, each as the six bytes the tables hold -- ``level``'s low byte
    leading, since every record in a container arrives in the level it was
    saved from.

    The number is the record's word, whole: a Lunar Magic cartridge whose
    entrance tables have been expanded numbers them past ``$1FF``, which is
    more than :data:`KIND_ROWS` holds, and a reader decides what to do with
    one rather than finding it folded onto another."""
    records = region[ENTRANCE_REGION_HEADER:]
    found: dict[int, bytes] = {}
    for at in range(0, len(records) - ENTRANCE_RECORD_BYTES + 1, ENTRANCE_RECORD_BYTES):
        record = records[at : at + ENTRANCE_RECORD_BYTES]
        number = int.from_bytes(record[:2], "little")
        found[number] = bytes((level & 0xFF, *record[2:7]))
    return found


def entrance_region(header: bytes, entrances: dict[int, bytes]) -> bytes:
    """A container's secondary-entrance region holding ``entrances`` --
    six bytes each by entrance number, as :func:`container_entrances`
    returns them -- behind ``header``, the region's own eight bytes, in
    entrance order."""
    if len(header) != ENTRANCE_REGION_HEADER:
        raise ValueError(
            f"the region's header is {ENTRANCE_REGION_HEADER} bytes, not {len(header)}"
        )
    out = bytearray(header)
    for number in sorted(entrances):
        record = bytes(
            _sized(entrances[number], SECONDARY_BYTES, "a secondary entrance")
        )
        out += number.to_bytes(2, "little") + record[1:] + b"\x00"
    return bytes(out)


def _sized(values: Sequence[int], size: int, what: str) -> tuple[int, ...]:
    held = tuple(values)
    if len(held) != size:
        raise ValueError(f"{what} is {size} bytes, not {len(held)}")
    return held


# -- the cartridge's table -------------------------------------------------------

#: The arrival table ``Config/LunarMagicLevels.asm`` places under the
#: ``lunar-magic-levels`` feature: one row of :data:`ROW_BYTES` per arrival,
#: in a secondary entrance's six-byte layout whichever kind it is. The
#: secondary entrances lead, indexed by entrance number; then every level's
#: main entrance, then every level's midway entrance, each indexed by level.
ROW_BYTES = SECONDARY_BYTES
KIND_ROWS = 0x200
SECONDARY_ROW = 0x000
MAIN_ROW = SECONDARY_ROW + KIND_ROWS
MIDWAY_ROW = MAIN_ROW + KIND_ROWS
ROWS = MIDWAY_ROW + KIND_ROWS
TABLE_BYTES = ROWS * ROW_BYTES

#: Two of the sixth byte's spare bits, which a midway row spends: the level
#: has a midway entrance of its own, and that entrance is another level's --
#: the level the row's destination names, which is then loaded in this
#: one's place and entered by its own midway row, as Lunar Magic's
#: cartridge does it. A midway row without :data:`ROW_SEPARATE` is its
#: screen and nothing else -- the main entrance, moved there.
ROW_SEPARATE = 0x10
ROW_REDIRECT = 0x08

#: The fourth byte's bits the stock game reads of a secondary entrance: the
#: action. Everything above it in a stock table is whatever the cartridge
#: shipped with, and means nothing.
STOCK_ACTION_MASK = ACTION_MASK


def main_row(arrival: Arrival) -> bytes:
    """A level's main entrance as a row of the table. It names no level:
    the row's index does."""
    return onto_secondary(replace(arrival, level=0), bytes(ROW_BYTES))


def midway_row(screen: int, arrival: Arrival | None = None) -> bytes:
    """A level's midway row: ``screen`` alone for a level whose midway
    entrance is its main one moved there, or ``arrival`` whole -- which
    carries its own screen -- for one with a midway entrance of its own."""
    if arrival is None:
        if not 0 <= screen <= SCREEN_MASK:
            raise ValueError(f"a midway screen is 0-{SCREEN_MASK}, not {screen}")
        return bytes((0, 0, screen, 0, 0, 0))
    redirect = ROW_REDIRECT if arrival.level is not None else 0
    row = bytearray(
        onto_secondary(replace(arrival, level=arrival.level or 0), bytes(ROW_BYTES))
    )
    row[5] |= ROW_SEPARATE | redirect
    return bytes(row)


def from_midway_row(row: Sequence[int]) -> tuple[int, Arrival | None]:
    """A midway row's screen, and the midway entrance of the level's own it
    holds -- ``None`` where the row is the screen alone."""
    held = _sized(row, ROW_BYTES, "an arrival row")
    screen = held[2] & SCREEN_MASK
    if not held[5] & ROW_SEPARATE:
        return screen, None
    found = from_secondary((*held[:4], held[4] & ~TO_OVERWORLD & 0xFF, held[5]))
    assert isinstance(found, Arrival)
    return screen, found if held[5] & ROW_REDIRECT else replace(found, level=None)


def stock_secondary_row(record: Sequence[int], number: int) -> bytes:
    """A stock secondary entrance -- its four table bytes -- as a row of the
    table: the bits the stock game reads and no others, with the
    destination's ninth bit written down as the entrance number's, which is
    where the stock loader takes it from. An entrance with nothing written
    in it is a row with nothing written in it, the ninth bit included: a
    blank row is how an unused entrance is told from a used one."""
    low, b2, b3, b4 = _sized(record, 4, "a stock secondary entrance")
    action = b4 & STOCK_ACTION_MASK
    if not (low or b2 or b3 or action):
        return bytes(ROW_BYTES)
    high = (number >> 8 & 0x01) << 3
    return bytes((low, b2, b3, high | action, 0, 0))


def stock_rows(
    headers: Sequence[Sequence[int]], entrances: Sequence[Sequence[int]]
) -> bytes:
    """The whole table as the stock game's eight tables spell it: ``headers``
    the secondary header's four, ``entrances`` the secondary entrances'
    four, each :data:`KIND_ROWS` long. What a cartridge ships with, and what
    a project's rows become when the feature is switched on: every arrival
    where the stock tables put it, and none of Lunar Magic's flags."""
    for tables, what in ((headers, "header"), (entrances, "entrance")):
        if len(tables) != 4 or any(len(table) != KIND_ROWS for table in tables):
            raise ValueError(f"the stock {what} tables are four of {KIND_ROWS} rows")
    out = bytearray()
    for number in range(KIND_ROWS):
        out += stock_secondary_row([table[number] for table in entrances], number)
    for level in range(KIND_ROWS):
        header = [table[level] for table in headers]
        out += main_row(from_main(header, bytes(MAIN_SETTINGS_BYTES)))
    for level in range(KIND_ROWS):
        out += midway_row(headers[2][level] >> 4)
    return bytes(out)


def row(table: bytes, index: int) -> bytes:
    """Row ``index`` of the arrival table ``table``."""
    if len(table) != TABLE_BYTES:
        raise ValueError(f"the arrival table is {TABLE_BYTES} bytes, not {len(table)}")
    if not 0 <= index < ROWS:
        raise ValueError(f"an arrival row is 0-{ROWS - 1}, not {index}")
    return table[index * ROW_BYTES : (index + 1) * ROW_BYTES]


def with_row(table: bytes, index: int, held: Sequence[int]) -> bytes:
    """``table`` with row ``index`` replaced."""
    row(table, index)
    new = bytes(_sized(held, ROW_BYTES, "an arrival row"))
    return table[: index * ROW_BYTES] + new + table[(index + 1) * ROW_BYTES :]


#: What heads the shipped fragment, above its one label.
_FRAGMENT_HEAD = """\
; Every arrival, six bytes a row in a secondary entrance's layout:
;   the destination level's low byte
;   bbffyyyy  Layer 2's and Layer 1's starting camera height, the row
;   xxxSSSSS  the column, the screen
;   IPXXDAAA  slippery, placed at a tile, the column's high bits, the
;             destination's ninth bit, the entrance action
;   EFYYYYYY  an exit to the overworld, the camera offset's sign, the tile
;             row's high bits
;   RLW--...  the camera placed from the player, facing left, water; on a
;             midway row $10 for a midway entrance of the level's own and
;             $08 for one that is another level's
; Rows $000-$1FF are the secondary entrances, by entrance number; $200-$3FF
; each level's main entrance, by level; $400-$5FF each level's midway row,
; by level -- its screen alone, unless the level has a midway entrance of
; its own. Read by Config/LunarMagicLevels.asm, which places the player by
; one row at every load.
"""

_KIND_TITLES = (
    "The secondary entrances, by entrance number.",
    "Each level's main entrance, by level.",
    "Each level's midway row, by level.",
)


def fragment(table: bytes, label: str = "Arrivals") -> str:
    """The arrival table as its fragment's text: one ``db`` row per arrival
    under ``label``, each kind under a line of its own."""
    row(table, 0)
    lines = [_FRAGMENT_HEAD.rstrip("\n"), f"{label}:"]
    for index in range(ROWS):
        if index % KIND_ROWS == 0:
            lines.append(f"; {_KIND_TITLES[index // KIND_ROWS]}")
        held = ",".join(f"${value:02X}" for value in row(table, index))
        lines.append(f"\tdb {held} ; {index % KIND_ROWS:03X}")
    return "\n".join(lines) + "\n"
