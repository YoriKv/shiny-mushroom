"""The extended level header: the music and time limit a level names itself.

A level header is five bytes at the front of its Layer 1 data and every one
of the forty bits is read, so a level's music is one of eight rows of
``LevelMusicTable`` and its time limit one of four rows of ``TimerTable``.
The game's own answer to a header with no room left is the secondary header
-- ``$200``-byte tables indexed by the level number, read at the load rather
than carried beside the level data -- and the ``extended-level-header``
feature (``Config/ExtendedLevelHeader.asm``) adds seven more of that shape:
the four Layer 3 tables (:mod:`smw_tools.layer3_settings`) and the three
this module carries.

Three bytes per level, in the order the block emits them::

    Music        MMMMMMMM   the music register's value, plus one
    TimeDigits   BBBBAAAA   the tens digit, the ones digit
    TimeSetting  F---CCCC   the forced reset, the hundreds digit

**A row of zeros is a level that says nothing**, and the header's own
setting stands. A track of zero names none, and three zero digits name no
time limit unless the force flag is set -- which is what leaves a time limit
of zero reachable, and is Lunar Magic's rule as much as this cartridge's.

**The force flag is a condition, not a value.** Without it the timer is
written where the header's own write happens -- on the way in from the map,
``!RAM_SMW_Counter_SublevelsEntered`` zero -- and with it on every entry,
which is what a room the player is meant to be timed in from any direction
wants.

**Where a Lunar Magic hack keeps the same two settings is objects**, ``26``
and ``28``, three-byte records in the level's own stream that spend the bits
a placed object keeps its position in on their payload. This cartridge has
no such objects -- a setting for the level does not belong in the stream,
where its meaning depends on how many of it there are and which came last --
so an imported container's records are converted to these rows and taken out
of the stream. :func:`from_records` is that conversion, and it is a copy
rather than an encoding: a record's settings byte *is* the row this module
writes, masked for the time record.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .bases import RomBase
from .levels import LEVEL_COUNT

#: The feature the tables exist under, by id, and the asar define the config
#: guards. Both halves of the extended level header share them --
#: :mod:`smw_tools.layer3_settings` reads them from here.
FEATURE = "extended-level-header"
DEFINE = "Define_SMW_ExtendedLevelHeader"

#: How many levels each of the header's tables holds a byte for, and what one
#: table comes to.
LEVELS = LEVEL_COUNT
TABLE_BYTES = LEVELS

#: The three bytes, in the order the block emits them.
SIZE = 3
MUSIC, TIME_DIGITS, TIME_SETTING = range(SIZE)

#: The editor's asm regions holding the tables, in byte order.
REGION_IDS: tuple[str, ...] = (
    "levels.music",
    "levels.time_digits",
    "levels.time_setting",
)

#: The roles the feature declares each table under, in the same order, and
#: the fragment each is emitted from.
ROLES: tuple[str, ...] = (
    "level_music",
    "level_time_digits",
    "level_time_setting",
)
FRAGMENTS: tuple[Path, ...] = (
    Path("levels/properties/music.asm"),
    Path("levels/properties/time-digits.asm"),
    Path("levels/properties/time-setting.asm"),
)

#: The three labels the fragments carry, without the namespace the placement
#: wraps them in, and the stub behind the tables.
LABELS: tuple[str, ...] = ("Music", "TimeDigits", "TimeSetting")
NAMESPACE = "SMW_ExtendedLevelHeader"
STUB_LABEL = f"{NAMESPACE}_Apply"

#: What every shipped row holds: a level that says nothing, and so a level
#: whose music and clock are its header's.
DEFAULT = bytes(SIZE)

#: A digit is a nibble, and the time setting byte's high bit is the forced
#: reset.
DIGIT_MASK = 0x0F
FORCE = 0x80

#: The highest track a row can name and the highest time limit: the whole
#: byte less the one value that names no track, and three digits.
MAX_TRACK = 0xFE
MAX_TIME = 0xFFF

#: The two object numbers Lunar Magic gives the same two settings, and the
#: bytes one of its records is.
MUSIC_OBJECT = 0x26
TIME_OBJECT = 0x28
OBJECTS = (MUSIC_OBJECT, TIME_OBJECT)
RECORD_BYTES = 3


@dataclass(frozen=True)
class Settings:
    """One level's three bytes, as the fields they spell."""

    #: The music register's value, or ``None`` for a level whose header
    #: still names its track.
    track: int | None = None

    #: The three digits as one number, ``$000``-``$FFF``.
    time_limit: int = 0

    #: Whether the timer is written on every entry rather than only on the
    #: way in from the map.
    forced: bool = False

    @classmethod
    def read(cls, row: bytes) -> Settings:
        """The settings a level's three table bytes spell."""
        row = bytes(row).ljust(SIZE, b"\x00")
        stored = row[MUSIC]
        setting = row[TIME_SETTING]
        digits = row[TIME_DIGITS]
        return cls(
            track=None if stored == 0 else stored - 1,
            time_limit=(setting & DIGIT_MASK) << 8 | digits,
            forced=bool(setting & FORCE),
        )

    @property
    def row(self) -> bytes:
        """The three table bytes these settings are written as."""
        wanted = self.time_limit & MAX_TIME
        return bytes(
            (
                0 if self.track is None else (self.track + 1) & 0xFF,
                wanted & 0xFF,
                (FORCE if self.forced else 0) | (wanted >> 8 & DIGIT_MASK),
            )
        )

    @property
    def names_a_time(self) -> bool:
        """Whether the clock is set at all.

        Three zero digits name none -- the header's own setting stands --
        unless the reset is forced, which is the only way to a time limit of
        zero.
        """
        return self.time_limit != 0 or self.forced

    @property
    def is_default(self) -> bool:
        """Whether this level says nothing, and so runs on its header."""
        return self.row == DEFAULT


def is_enabled(base: RomBase) -> bool:
    """Whether ``base`` carries the header's tables -- see :data:`FEATURE`."""
    return FEATURE in base.features


def rows(tables: bytes) -> tuple[Settings, ...]:
    """Every level's settings, from the three tables laid end to end."""
    return tuple(
        Settings.read(
            bytes(tables[table * TABLE_BYTES + level] for table in range(SIZE))
        )
        for level in range(LEVELS)
    )


# -- what a Lunar Magic hack's object stream carries -----------------------------


def is_record(number: int) -> bool:
    """Whether ``number`` is one of Lunar Magic's two bypass objects."""
    return number in OBJECTS


def from_records(records: dict[int, bytes]) -> Settings:
    """The settings an imported level's ``26`` and ``28`` records name.

    ``records`` is the record found for each object number, whichever of the
    two the stream carried; a stream carrying neither gives the settings a
    level that says nothing has. Where a stream carries a number **twice**
    the caller passes the last one, which is what the cartridge those records
    came from would have acted on: the object pass walks the whole stream and
    each record overwrites what the one before it wrote.

    The records' own grammar::

        26: N10-UUUU 0110uuuu MMMMMMMM
        28: N10-BBBB 1000AAAA F---CCCC

    Both keep their payload where a placed object keeps its position, which
    is what made them settings for the level rather than something standing
    in it. The music record carries its track twice -- in the settings byte
    and again in the two nibbles -- and the cartridge read the settings byte,
    so that is the byte taken here. The time record spells its hundreds and
    its force flag in the settings byte and its tens and ones in the
    nibbles, which is exactly what :data:`TIME_SETTING` and
    :data:`TIME_DIGITS` hold.
    """
    music = _record(records.get(MUSIC_OBJECT))
    time = _record(records.get(TIME_OBJECT))
    stored = music[2]
    return Settings(
        track=None if stored == 0 else stored - 1,
        time_limit=(time[2] & DIGIT_MASK) << 8
        | (time[0] & DIGIT_MASK) << 4
        | (time[1] & DIGIT_MASK),
        forced=bool(time[2] & FORCE),
    )


def _record(found: bytes | None) -> bytes:
    """One record, padded to the three bytes the format is -- a stream that
    ended inside its last record names nothing rather than reading past
    it."""
    return bytes(found or b"").ljust(RECORD_BYTES, b"\x00")
