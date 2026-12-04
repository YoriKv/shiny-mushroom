"""A level's own music and time limit, the extended header's other half.

Under the ``extended-level-header`` feature the cartridge keeps three
``$200``-byte tables in the level bank (:mod:`smw_tools.extended_header`), as
the asm regions ``levels.music``, ``levels.time_digits`` and
``levels.time_setting`` -- the same shape as the stock secondary header's
four, the Lunar Magic tables' and the Layer 3 ones
(:mod:`shiny_mushroom.layer3`), and modelled the same way: a frozen record
and a field per part of it.

The stock game gives a level eight tracks and four time limits to pick from,
both fixed the moment its five header bytes are parsed. These three say
either outright, and a level that says nothing is a level on its header.

No Qt, no emulator: a record in, a record out.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from shiny_mushroom.fields import ByteRecord, Field, Number, Switch
from shiny_mushroom.level_geometry import ANY_SHAPE
from shiny_mushroom.objects import parse_objects, without_records
from smw_tools.extended_header import (
    DEFAULT,
    FRAGMENTS,
    LEVELS,
    MAX_TIME,
    MAX_TRACK,
    MUSIC,
    OBJECTS,
    REGION_IDS,
    ROLES,
    SIZE,
    TIME_DIGITS,
    TIME_SETTING,
    Settings,
    from_records,
)

__all__ = [
    "DEFAULT",
    "FRAGMENTS",
    "LEVELS",
    "MUSIC",
    "REGION_IDS",
    "ROLES",
    "SIZE",
    "TIME_DIGITS",
    "TIME_SETTING",
    "ExtendedHeader",
    "fields",
    "from_records",
    "from_stream",
]

#: What the track box offers, with the value that names none at the bottom of
#: it. The tracks the game ships are ``$01``-``$1D``; a project with custom
#: music has whatever its driver was given, so the box is the whole byte
#: rather than a list of names nothing here can be sure of.
NO_TRACK = 0x00


@dataclass(frozen=True)
class ExtendedHeader(ByteRecord):
    """One level's three bytes, in table order: the music value, the two low
    time digits, and the hundreds digit with the forced-reset flag.

    Edited through :meth:`with_settings` rather than a bit at a time: the
    tooling's :class:`~smw_tools.extended_header.Settings` owns how a track
    and a time limit are spelled across the three, and the fields write
    those.
    """

    size = SIZE
    data: bytes = DEFAULT

    @property
    def is_default(self) -> bool:
        """Whether this level says nothing, and so plays and counts what its
        five header bytes say."""
        return self.data == DEFAULT

    @property
    def settings(self) -> Settings:
        """The fields the three bytes spell, as the tooling reads them."""
        return Settings.read(self.data)

    def with_settings(self, settings: Settings) -> ExtendedHeader:
        return replace(self, data=settings.row)


def _track(record: ExtendedHeader) -> int:
    """The track box's value. A level that names none reads as ``$00``, which
    is also what a level naming track ``$00`` -- silence -- would read as, so
    the switch above it is what tells the two apart."""
    return record.settings.track or NO_TRACK


def _write_track(record: ExtendedHeader, value: int) -> ExtendedHeader:
    return record.with_settings(replace(record.settings, track=value))


def _write_names_track(record: ExtendedHeader, value: int) -> ExtendedHeader:
    """Turn the level's own music on or off. Off is what leaves the header's
    setting standing; on starts from whatever the box last showed, so a tick
    and an untick do not silently retune the level."""
    settings = record.settings
    return record.with_settings(
        replace(settings, track=(settings.track or NO_TRACK) if value else None)
    )


def _write_time(record: ExtendedHeader, value: int) -> ExtendedHeader:
    return record.with_settings(replace(record.settings, time_limit=value))


def _write_forced(record: ExtendedHeader, value: int) -> ExtendedHeader:
    return record.with_settings(replace(record.settings, forced=bool(value)))


def fields() -> tuple[Field, ...]:
    """The rows the header window shows for these three bytes: whether the
    level names a track of its own and which, then what the clock starts at
    and when it is set."""
    return (
        Field(
            key="music-enabled",
            label="Name a music track",
            kind=Switch(),
            read=lambda record: int(record.settings.track is not None),
            write=_write_names_track,
            hint="Play a track of this level's own instead of the one its "
            "header's music setting picks out of eight. Written at the end "
            "of the level load, so a pipe back into the same track does not "
            "restart it.",
        ),
        Field(
            key="music-track",
            label="Track",
            kind=Number(0x00, MAX_TRACK, hexadecimal=True, digits=2),
            read=_track,
            write=_write_track,
            hint="The music value this level plays. $00 is silence; the "
            "tracks the game ships are $01-$1D.",
        ),
        Field(
            key="time-limit",
            label="Time limit",
            kind=Number(0x000, MAX_TIME, hexadecimal=True, digits=3),
            read=lambda record: record.settings.time_limit,
            write=_write_time,
            hint="What the clock starts at, three digits as the status bar "
            "shows them. Zero leaves the header's own time limit standing "
            "unless the reset is forced, which is what leaves a level with "
            "no time limit reachable.",
        ),
        Field(
            key="time-forced",
            label="Reset on every entry",
            kind=Switch(),
            read=lambda record: int(record.settings.forced),
            write=_write_forced,
            hint="Start the clock again whenever the level is entered, "
            "rather than only on the way in from the map.",
        ),
    )


def from_stream(stream: bytes) -> tuple[bytes, bytes]:
    """The row an imported level's object stream names, and the stream with
    the two records taken out of it.

    A Lunar Magic hack says its music and its time limit with objects ``26``
    and ``28``, which this cartridge does not have: their numbers are aliases
    of the water object again, so a record left in an imported stream would
    draw a rectangle of whatever tiles follow that object's tables. The
    settings become table rows and the records go.

    **The last record of each number wins**, which is what the cartridge the
    stream came from would have done: its object pass walked the whole stream
    and each record overwrote what the one before it wrote.

    **A record that opened a screen is replaced rather than dropped.** The
    new-screen bit is the one part of byte 0 a bypass does not spend on
    payload, and the loader counts screens by it, so a record carrying one
    becomes a screen jump to the screen it opened -- the format's own way of
    saying where the cursor is, and the same three bytes, so nothing else in
    the stream moves (:func:`~shiny_mushroom.objects.without_records`). A
    record without the bit affects no screen and simply goes.

    ``stream`` starts at the first record, as
    :meth:`~shiny_mushroom.mwl.Container.payload` hands it over less its five
    header bytes.
    """
    found = {
        obj.number: bytes(obj.data)
        for obj in parse_objects(stream, ANY_SHAPE)
        if obj.number in OBJECTS
    }
    if not found:
        return DEFAULT, bytes(stream)
    held = without_records(stream, ANY_SHAPE, lambda obj: obj.number in OBJECTS)
    return from_records(found).row, held
