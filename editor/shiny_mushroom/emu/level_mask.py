"""The bytes of a cartridge a build that changes only level data can change,
and what one level's capture reads out of them.

The sprite art file (:mod:`shiny_mushroom.emu.art_cache`) is keyed by the
cartridge, and a whole-image digest makes every save of a level a new
cartridge: an object added to one level throws away every level's captures.
So the file's key digests the image with **the level data masked out** --
:func:`masked_digest` over the regions :func:`plan` names -- and every entry
it holds carries **its level's context** (:func:`level_context`): the bytes of
those masked regions that the capture's machine was made from. An entry is
served only while its context is still the cartridge's.

**The regions come from what the build declares.** The level banks are the
runs ``Config/ManagedLevelMemory.asm`` packs, stated in
:mod:`smw_tools.levels` and held against every ROM map by its tests; the level
bank's run and the level streams' banks open at labels the build's symbol
file carries; the tables that name a stream by address are roles and labels;
an instruction whose operand is masked is checked to be the instruction the
source assembles there. The symbol file is the build's of this very image:
asar writes the image's CRC-32 into it, and :func:`mask_for` compares.

**And every masked byte is accounted for from the image itself**
(:func:`plan`): it is a stream the editor's own readers parse to its end
from a label of the build's, a row of a table whose every entry names the
start of one of those streams, a header field, or the fill the build emits
behind the streams -- and nothing else. A byte none of those account for,
and a label of anything but level data inside the regions, is what a user's
patch or the project's own code placed there, which no context would see:
the cartridge is keyed by its whole image instead, the first such address
named in the log. So is a cartridge with no symbol file, or one that does
not describe it.

Leaving a byte out of the mask never makes a capture wrong: one a level-only
build changes costs a recapture, nothing more. What would make one wrong is a
masked byte a capture depends on -- which is why the context holds
everything the capture's machine read out of the masked regions: the level's
own three streams, and the title level's with the entrance rooms its load
may take (the machine every load starts from is the title screen's). The
pointer rows, the sprite-bank table and the tables naming entrance rooms and
Chocolate Island 2's sub-levels are masked as locators: the editor's load
reads only the level's own rows, and the RAM those rows are copied into is
read by the loaders, and by the spawners reading their own level's sprite
list, alone.

Qt-free and core-free: bytes in, bytes out.
"""

from __future__ import annotations

import bisect
import hashlib
import logging
import re
import zlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from shiny_mushroom.addresses import (
    LAYER2_IS_BACKGROUND,
    Addresses,
    layer2_bank_is_paged,
)
from shiny_mushroom.cart_image import (
    extra_byte_counts,
    layer1_start,
    object_stream,
    sprite_lists,
    sprite_start,
)
from shiny_mushroom.header import HEADER_SIZE
from shiny_mushroom.sprites import LIST_END, NEW_LIST, TERMINATOR, stream_end
from smw_tools import levels, rle
from smw_tools.custom_tiles import BACKGROUND_TILES

_log = logging.getLogger(__name__)

#: Tagged into the digest, so a masked digest can never equal a digest of a
#: whole image or of another masking scheme.
MASKED = b"shiny-mushroom level-masked image 1\n"

#: Every level the pointer tables hold a row for.
LEVEL_COUNT = levels.LEVEL_COUNT

#: The pointer tables' row widths: ``dl``, ``dl`` and ``dw``.
POINTER_WIDTHS = {"layer1_pointers": 3, "layer2_pointers": 3, "sprite_pointers": 2}

#: The labels each pointer table is assembled under, which the symbol file
#: must place where the worker's addresses say -- the check that the file
#: beside the cartridge describes it.
POINTER_LABELS = {
    "layer1_pointers": "SMW_SpecifySublevelToLoad_Layer1DataPtrs",
    "layer2_pointers": "SMW_SpecifySublevelToLoad_Layer2DataPtrs",
    "sprite_pointers": "SMW_SpecifySublevelToLoad_SpriteDataPtrs",
}

#: Tables in ``SMW_SpecifySublevelToLoad`` that name streams by address, and
#: how many of their bytes do: Chocolate Island 2's nine Layer 1 and nine
#: sprite rows (``dw``), the six entrance rooms' Layer 1 (``dl``), and the
#: first entrance room's Layer 2, the one row of that table that is a stream
#: rather than a background.
LOCATOR_TABLES = {
    "SMW_SpecifySublevelToLoad_Layer1Ptrs": 9 * 2,
    "SMW_SpecifySublevelToLoad_SpritePtrs": 9 * 2,
    "SMW_SpecifySublevelToLoad_LevelEntranceLayer1": 6 * 3,
    "SMW_SpecifySublevelToLoad_LevelEntranceLayer2": 3,
}

#: The no-Yoshi entrance room's sprite list, loaded as three ``LDA #imm``
#: / ``STA dp`` pairs: where the first pair starts past the label, and the
#: two opcodes each pair must be before its operand is masked.
ENTRANCE_SPRITES_LABEL = "SMW_SpecifySublevelToLoad_CODE_05DA60"
ENTRANCE_SPRITES_AT = 30
LDA_IMMEDIATE = 0xA9
STA_DIRECT = 0x85
LDY_IMMEDIATE = 0xA0

#: Where the title screen asks for its level: ``LDA #level+$24`` then
#: ``LDY #map``, the request :func:`shiny_mushroom.cart_image.level_request_bytes`
#: spells.
TITLE_REQUEST_LABEL = "SMW_GameMode11_LoadSublevel_CODE_0096CB"
REQUEST_ADJUST = 0x24

#: The managed level banks' labels: where the first run's streams start
#: behind its head, where the level bank's run opens, and each level
#: streams' bank (``SMW_LevelStreamsBank<n>Start``).
MANAGED_STREAMS_LABEL = "SMW_ManagedLevelMemory_Streams"
LEVEL_BANK_STREAMS_LABEL = levels.LEVEL_BANK_CODE_LABELS[1]
STREAMS_BANK_LABEL = re.compile(r"SMW_LevelStreamsBank(\d+)Start")

#: The level whose load Chocolate Island 2's tables stand in for
#: (``!Define_SMW_LevelID_ChocolateIsland2``): its rows supply the banks the
#: stock tables' ``dw`` rows leave out.
CHOCOLATE_ISLAND_2 = 0x024

#: The head's Chocolate Island 2 bank table: the last nine words before the
#: first stream.
HEAD_BANK_TABLE = 9 * 2

#: The managed level banks' sprite-bank table, a role.
SPRITE_BANKS_ROLE = "level_sprite_banks"

#: The cartridge header's ROM size byte, and its checksum complement and
#: checksum: what asar rewrites when the cartridge grows or any byte moves.
HEADER_SIZE_BYTE = (0x00FFD7, 1)
HEADER_CHECKSUMS = (0x00FFDC, 4)

#: One bank of the image, in bytes: what a level streams' bank is masked as,
#: its RATS tag included -- and the tag itself, eight bytes at the bank's
#: start that protect the run from behind it to the bank's last byte.
BANK_BYTES = 0x8000
RATS_TAG = b"STAR"
RATS_BYTES = 8

#: The managed head's bank table and the tail's sprite-bank table, by label:
#: tables in the masked regions, every row checked by :func:`_references`.
CI2_BANKS_LABEL = "SMW_ManagedLevelMemory_ChocolateIsland2Layer1_Banks"
SPRITE_BANKS_LABEL = "SMW_ManagedLevelMemory_SpriteBanks"

#: The three kinds of stream a label in the level banks names, by the label
#: the insertion macros give it (``%SMW_InsertLevelData``,
#: ``%SMW_InsertLevelBackground``): an object stream (a level's Layer 1 or
#: Layer 2, five header bytes and records to ``$FF``), a sprite list, and an
#: added file's paged background (two LC_RLE1 planes).
LAYER = "layer"
SPRITES = "sprites"
BACKGROUND = "background"
STREAM_LABELS = {
    LAYER: re.compile(
        r"SMW_LEVEL_L[12]_\w+|ShinyLevel_L[12]_\w+|SMW_UnusedLevelData_\w+L[12]"
    ),
    SPRITES: re.compile(
        r"SMW_LEVEL_SP_\w+|ShinyLevel_SP_\w+"
        r"|SMW_UnusedLevelData_\w+Spr|SMW_UnusedLevelData_GoalTape\d*"
    ),
    BACKGROUND: re.compile(r"ShinyLevel_BG_\w+"),
}

#: The other labels the build places inside the masked regions, none of
#: which costs a byte or names one that is not level data: the bank markers,
#: where the packing's sequence is, the runs' and banks' bounds, the header's
#: fields and the tables.
PLACE_LABEL = re.compile(
    r"ROMBANK[0-9A-F]{2}_(?:START|END)|SMW_SpriteDataBank"
    r"|SMW_ManagedLevelMemory_(?:Streams|Added|Free)"
    r"|SMW_LevelBank_(?:Code|Streams)|SMW_LevelBankStart"
    r"|SMW_LevelStreamsBank\d*(?:Start|End)"
    r"|SNES_Header_\d+_Program(?:Size|Checksum|Complement)"
)

#: What a run may hold behind and between its streams: ``$FF``, which the
#: packing and the stock fitted padding fill with -- and in the level bank
#: and a level streams' bank, which the packing leaves as their reservation
#: did, ``$FF`` up to wherever it moved on and the unwritten zeroes after.
FILLED = "filled"
RESERVED = "reserved"

_LABEL_LINE = re.compile(r"^([0-9A-Fa-f]{2}):([0-9A-Fa-f]{4}) (\S+)$")


def symbols_beside(rom: Path) -> Path:
    """Where a build put ``rom``'s symbol file: beside it, ``.sym`` for its
    suffix (:func:`smw_tools.build.symbols_path`)."""
    return rom.with_suffix(".sym")


@dataclass(frozen=True)
class Symbols:
    """What :func:`plan` reads out of a build's WLA symbol file: every label,
    and the CRC-32 of the image the build wrote, which asar records in its
    ``[rom checksum]`` section -- ``None`` where the file has none."""

    labels: dict[str, int]
    checksum: int | None


def read_symbols(path: Path) -> Symbols:
    """The labels and the image checksum of the WLA symbol file at ``path``,
    read up to the address-to-line mapping that follows them, which is most
    of the file and nothing here needs. ``OSError`` for a file that cannot be
    read."""
    labels: dict[str, int] = {}
    checksum = None
    section = ""
    with path.open(encoding="latin-1") as lines:
        for raw in lines:
            line = raw.strip()
            if line.startswith("["):
                section = line.lower()
                if section == "[addr-to-line mapping]":
                    break
                continue
            if section == "[labels]":
                match = _LABEL_LINE.match(line)
                if match is not None:
                    labels.setdefault(
                        match.group(3),
                        (int(match.group(1), 16) << 16) | int(match.group(2), 16),
                    )
            elif section == "[rom checksum]" and line and checksum is None:
                try:
                    checksum = int(line, 16)
                except ValueError:
                    pass
    return Symbols(labels, checksum)


class Unmasked(ValueError):
    """Why a cartridge's level data cannot be masked: its key is the whole
    image."""


@dataclass(frozen=True)
class LevelMask:
    """The regions of one cartridge a level-only build may change.

    ``fixed`` is the part that does not depend on how much level data there
    is, and is digested as itself; ``streams_banks`` the level streams' banks,
    whose count follows the levels, and so are only masked. Both are
    ``(start, end)`` offsets into the headerless image, ``end`` exclusive.
    ``title`` is the level the title screen loads.

    ``streams`` is every stream in the regions, by the offset it starts at,
    read to its end -- what the contexts are made of -- and
    ``entrance_rooms`` the offsets of the streams the title level's load
    reads when it takes an entrance room.
    """

    fixed: tuple[tuple[int, int], ...]
    streams_banks: tuple[tuple[int, int], ...]
    title: int
    streams: Mapping[int, bytes] = field(default_factory=dict, compare=False)
    entrance_rooms: tuple[int, ...] = field(default=(), compare=False)


def plan(image: bytes, where: Addresses, symbols: Mapping[str, int]) -> LevelMask:
    """The regions of ``image`` a level-only build may change, read off
    ``where`` and the build's labels ``symbols`` and accounted for byte by
    byte from ``image``; :class:`Unmasked` naming what is missing, disagrees
    or is not level data, when they cannot be."""

    def offset(address: int) -> int:
        try:
            return where.offset(address)
        except ValueError as error:
            raise Unmasked(f"${address:06X} is not in this cartridge") from error

    def span(address: int, size: int) -> tuple[int, int]:
        start = offset(address)
        if start + size > len(image):
            raise Unmasked(f"${address:06X} runs past the image")
        return start, start + size

    def label(name: str) -> int:
        if name not in symbols:
            raise Unmasked(f"the symbol file has no {name}")
        return symbols[name]

    tables: list[tuple[int, int]] = []
    for role, width in POINTER_WIDTHS.items():
        address = where.roles.get(role)
        if address is None or symbols.get(POINTER_LABELS[role]) != address:
            raise Unmasked(
                f"the symbol file does not place {POINTER_LABELS[role]} where "
                f"the cartridge's {role} role is"
            )
        tables.append(span(address, LEVEL_COUNT * width))
    for name, size in LOCATOR_TABLES.items():
        tables.append(span(label(name), size))
    operands = _entrance_sprites(image, symbols, span)
    tables.extend((at, at + 1) for at in operands)
    for address, size in (HEADER_SIZE_BYTE, HEADER_CHECKSUMS):
        tables.append(span(address, size))

    runs: list[tuple[int, int, str]] = []
    streams_banks: list[tuple[int, int]] = []
    managed = levels.is_managed(where.base)
    stock_runs = levels.MANAGED_RUNS
    if managed:
        head = symbols.get(MANAGED_STREAMS_LABEL)
        if head != stock_runs[0].start + levels.MANAGED_HEAD_BYTES:
            raise Unmasked(
                f"the symbol file does not open the managed level banks' "
                f"streams where {MANAGED_STREAMS_LABEL} is declared"
            )
        tables.append(span(head - HEAD_BANK_TABLE, HEAD_BANK_TABLE))
        runs.append((*span(head, stock_runs[0].end - head), FILLED))
        runs.append((*span(stock_runs[1].start, stock_runs[1].size), FILLED))
        tail = levels.PACKING_RUNS[-1]
        runs.append((*span(tail.start, tail.size), FILLED))
        if where.roles.get(SPRITE_BANKS_ROLE) != levels.SPRITE_BANKS_AT:
            raise Unmasked(
                f"the cartridge's {SPRITE_BANKS_ROLE} role is not the managed "
                "level banks' table"
            )
        tables.append(span(levels.SPRITE_BANKS_AT, LEVEL_COUNT))
        bank = symbols.get(LEVEL_BANK_STREAMS_LABEL)
        end = (levels.level_bank(where.base) << 16) | levels.LEVEL_BANK_END
        if bank is None or bank >> 16 != end >> 16:
            raise Unmasked(
                f"the symbol file places no {LEVEL_BANK_STREAMS_LABEL} in the "
                "level bank"
            )
        runs.append((*span(bank, end - bank), RESERVED))
        for name, address in symbols.items():
            if not STREAMS_BANK_LABEL.fullmatch(name):
                continue
            if address & 0xFFFF != levels.LEVEL_BANK_RUN:
                raise Unmasked(f"{name} is not behind its bank's RATS tag")
            start, end_at = span(address & ~0xFFFF | 0x8000, BANK_BYTES)
            _rats(image, start, name)
            streams_banks.append((start, end_at))
            runs.append((start + RATS_BYTES, end_at, RESERVED))
    else:
        # The stock banks: every stream and the fitted fill behind each
        # bank macro, which a deleted level grows.
        runs.append((*span(stock_runs[0].start, stock_runs[0].size), FILLED))
        runs.append((*span(stock_runs[1].start, stock_runs[1].size), FILLED))

    streams, kinds = _account(image, where, symbols, tables, runs, streams_banks)
    rooms = _references(image, where, symbols, operands, streams, kinds, managed)
    in_banks = set(streams_banks)
    fixed = tables + [
        (start, end) for start, end, _ in runs if not _within(start, in_banks)
    ]
    return LevelMask(
        fixed=tuple(sorted(fixed)),
        streams_banks=tuple(sorted(streams_banks)),
        title=_title_level(image, symbols, offset),
        streams=streams,
        entrance_rooms=rooms,
    )


def _within(at: int, regions) -> bool:  # noqa: ANN001
    return any(start <= at < end for start, end in regions)


def _rats(image: bytes, start: int, name: str) -> None:
    """Refuse a level streams' bank whose RATS tag is not the one its
    reservation writes: ``STAR``, then the protected length less one and its
    complement, the run from behind the tag to the bank's last byte."""
    size = BANK_BYTES - RATS_BYTES - 1 - 1
    tag = RATS_TAG + size.to_bytes(2, "little") + (size ^ 0xFFFF).to_bytes(2, "little")
    if image[start : start + RATS_BYTES] != tag:
        raise Unmasked(f"the bank {name} opens has no level streams' RATS tag")


def _kind(name: str) -> str | None:
    for kind, pattern in STREAM_LABELS.items():
        if pattern.fullmatch(name):
            return kind
    return None


def _read(
    image: bytes, start: int, kind: str, counts: Mapping[int, int], lists: bool
) -> bytes | None:
    """The stream of ``kind`` at ``start``, read to its end by the editor's own
    readers within ``image`` -- which the caller cuts off at the end of the run
    the stream is in -- or ``None`` where it does not end there."""
    if kind == LAYER:
        return _objects(image, start)
    if kind == BACKGROUND:
        try:
            low, used = rle.decompress(image[start:], rle.Variant.RLE1)
            high, more = rle.decompress(image[start + used :], rle.Variant.RLE1)
        except rle.CorruptStream:
            return None
        if len(low) < BACKGROUND_TILES or len(high) < BACKGROUND_TILES:
            return None
        return image[start : start + used + more]
    try:
        end = stream_end(image, start, counts, lists)
    except (ValueError, IndexError):
        return None
    if not start < end <= len(image):
        return None
    # Ended on its terminator, not where the walk gave up: Lunar Magic's list
    # format closes with $FF $FE, the stock list with $FF.
    deep = lists and bool(image[start] & NEW_LIST)
    closing = bytes((TERMINATOR, LIST_END)) if deep else bytes((TERMINATOR,))
    if image[end - len(closing) : end] != closing:
        return None
    return image[start:end]


def _account(
    image: bytes,
    where: Addresses,
    symbols: Mapping[str, int],
    tables: list[tuple[int, int]],
    runs: list[tuple[int, int, str]],
    streams_banks: list[tuple[int, int]],
) -> tuple[dict[int, bytes], dict[int, set[str]]]:
    """Every stream the build's labels place in the runs, read to its end --
    and :class:`Unmasked` for a label inside the regions that names anything
    but level data, a stream that does not end inside its run, or a byte of a
    run that is neither a stream nor the fill the build emits there."""
    regions = sorted(
        [*tables, *((start, end) for start, end, _ in runs), *streams_banks]
    )
    starts = [start for start, _ in regions]
    run_starts = sorted(runs)
    counts = extra_byte_counts(image, where=where)
    lists = sprite_lists(where)
    streams: dict[int, bytes] = {}
    kinds: dict[int, set[str]] = {}
    for name, address in sorted(symbols.items(), key=lambda item: item[1]):
        try:
            at = where.offset(address)
        except ValueError:
            continue
        index = bisect.bisect_right(starts, at) - 1
        if index < 0 or at >= regions[index][1]:
            continue
        kind = _kind(name)
        if kind is None:
            if PLACE_LABEL.fullmatch(name) or name in _TABLE_LABELS:
                continue
            raise Unmasked(
                f"{name} at ${address:06X} is inside the level data and is "
                "not level data"
            )
        run = next((end for start, end, _ in run_starts if start <= at < end), None)
        if run is None:
            raise Unmasked(f"{name} at ${address:06X} is a stream outside the runs")
        stream = _read(image[:run], at, kind, counts, lists)
        if stream is None:
            raise Unmasked(
                f"{name} at ${address:06X} does not read to its end inside its run"
            )
        streams[at] = stream
        kinds.setdefault(at, set()).add(kind)
    _filled(image, where, runs, streams)
    return streams, kinds


def _filled(
    image: bytes,
    where: Addresses,
    runs: list[tuple[int, int, str]],
    streams: Mapping[int, bytes],
) -> None:
    """Refuse a run with a byte no stream covers that is not the fill the
    build emits there, naming the first."""
    spans = sorted((start, start + len(data)) for start, data in streams.items())
    for (_, last), (first, _) in zip(spans, spans[1:], strict=False):
        if first < last:
            raise Unmasked(
                f"the stream at ${where.address(first):06X} starts inside the "
                "one before it"
            )
    for start, end, fill in runs:
        at = start
        for first, last in spans:
            if last <= at or first >= end:
                continue
            _gap(image, where, at, first, fill)
            at = last
        _gap(image, where, at, end, fill)


def _gap(image: bytes, where: Addresses, start: int, end: int, fill: str) -> None:
    """Refuse ``start``-``end`` unless it is ``$FF`` throughout -- or, in a
    run its reservation leaves, ``$FF`` then the unwritten zeroes."""
    gap = image[start:end]
    rest = gap.lstrip(b"\xff")
    at = len(gap) - len(rest)
    if fill == RESERVED:
        at += len(rest) - len(rest.lstrip(b"\x00"))
    if at < len(gap):
        raise Unmasked(
            f"${where.address(start + at):06X} is inside the level data and is "
            "neither a stream nor the build's fill"
        )


def _references(
    image: bytes,
    where: Addresses,
    symbols: Mapping[str, int],
    operands: list[int],
    streams: Mapping[int, bytes],
    kinds: Mapping[int, set[str]],
    managed: bool,
) -> tuple[int, ...]:
    """Refuse a masked table with a row that does not name the start of a
    stream of its kind: every level's three rows and its sprite-bank row,
    Chocolate Island 2's sub-levels and their banks, the entrance rooms.
    Returns the offsets of the entrance rooms' streams, which the title
    level's load may read."""

    def need(at: int, kind: str, what: str) -> int:
        if kind not in kinds.get(at, ()):
            raise Unmasked(f"{what} names no {kind} stream of the build's")
        return at

    def named(address: int, kind: str, what: str) -> int:
        try:
            at = where.offset(address)
        except ValueError as error:
            raise Unmasked(f"{what} names ${address:06X}, not in the image") from error
        return need(at, kind, what)

    for level in range(LEVEL_COUNT):
        try:
            layer1 = layer1_start(image, level, where=where)
            sprites = sprite_start(image, level, where=where)
        except ValueError as error:
            raise Unmasked(f"level ${level:03X}'s rows: {error}") from error
        need(layer1, LAYER, f"level ${level:03X}'s Layer 1 row")
        need(sprites, SPRITES, f"level ${level:03X}'s sprite row")
        if managed:
            # The sprite-bank table's row, whether or not the loader's hook
            # is what reads it: masked, so it names a list or is refused.
            word = where.offset(where.sprite_pointers + level * 2)
            named(
                (image[where.offset(levels.SPRITE_BANKS_AT) + level] << 16)
                | int.from_bytes(image[word : word + 2], "little"),
                SPRITES,
                f"level ${level:03X}'s sprite-bank row",
            )
        row = where.offset(where.layer2_pointers + level * 3)
        low, high, bank = image[row : row + 3]
        if bank == LAYER2_IS_BACKGROUND:
            continue
        if layer2_bank_is_paged(bank):
            address = ((bank & 0x7F) << 16) | (high << 8) | low
            named(address, BACKGROUND, f"level ${level:03X}'s Layer 2 row")
        else:
            named(
                (bank << 16) | (high << 8) | low,
                LAYER,
                f"level ${level:03X}'s Layer 2 row",
            )

    ci2 = CHOCOLATE_ISLAND_2
    layer1_rows = where.offset(symbols["SMW_SpecifySublevelToLoad_Layer1Ptrs"])
    sprite_rows = where.offset(symbols["SMW_SpecifySublevelToLoad_SpritePtrs"])
    sprite_bank = where.address(sprite_start(image, ci2, where=where)) >> 16
    if managed:
        bank_rows = where.offset(symbols[MANAGED_STREAMS_LABEL] - HEAD_BANK_TABLE)
    else:
        layer1_bank = image[where.offset(where.layer1_pointers + ci2 * 3) + 2]
    for row in range(HEAD_BANK_TABLE // 2):
        if managed:
            bank_word = int.from_bytes(
                image[bank_rows + 2 * row : bank_rows + 2 * row + 2], "little"
            )
            if bank_word > 0xFF:
                raise Unmasked("Chocolate Island 2's bank table holds no bank")
            layer1_bank = bank_word
        word = int.from_bytes(
            image[layer1_rows + 2 * row : layer1_rows + 2 * row + 2], "little"
        )
        named((layer1_bank << 16) | word, LAYER, "Chocolate Island 2's Layer 1 table")
        word = int.from_bytes(
            image[sprite_rows + 2 * row : sprite_rows + 2 * row + 2], "little"
        )
        named((sprite_bank << 16) | word, SPRITES, "Chocolate Island 2's sprite table")

    rooms = []
    entrances = where.offset(symbols["SMW_SpecifySublevelToLoad_LevelEntranceLayer1"])
    for row in range(
        LOCATOR_TABLES["SMW_SpecifySublevelToLoad_LevelEntranceLayer1"] // 3
    ):
        address = int.from_bytes(
            image[entrances + 3 * row : entrances + 3 * row + 3], "little"
        )
        rooms.append(named(address, LAYER, "an entrance room's Layer 1 row"))
    layer2 = where.offset(symbols["SMW_SpecifySublevelToLoad_LevelEntranceLayer2"])
    address = int.from_bytes(image[layer2 : layer2 + 3], "little")
    rooms.append(named(address, LAYER, "the entrance room's Layer 2 row"))
    low, high, bank = (image[at] for at in operands)
    rooms.append(
        named(
            (bank << 16) | (high << 8) | low, SPRITES, "the entrance room's sprite list"
        )
    )
    return tuple(rooms)


_TABLE_LABELS = frozenset(
    {*POINTER_LABELS.values(), *LOCATOR_TABLES, CI2_BANKS_LABEL, SPRITE_BANKS_LABEL}
)


def _entrance_sprites(image: bytes, symbols: Mapping[str, int], span) -> list[int]:  # noqa: ANN001
    """The offsets of the no-Yoshi entrance room's sprite list operands --
    its low, high and bank bytes, each an ``LDA #imm`` operand -- where the
    three pairs are the instructions the source assembles there."""
    if ENTRANCE_SPRITES_LABEL not in symbols:
        raise Unmasked(f"the symbol file has no {ENTRANCE_SPRITES_LABEL}")
    start, _ = span(symbols[ENTRANCE_SPRITES_LABEL] + ENTRANCE_SPRITES_AT, 12)
    found = []
    for pair in range(3):
        at = start + pair * 4
        if image[at] != LDA_IMMEDIATE or image[at + 2] != STA_DIRECT:
            raise Unmasked(
                "the no-Yoshi entrance room's sprite list is not loaded by the "
                "game's own instructions"
            )
        found.append(at + 1)
    return found


def _title_level(image: bytes, symbols: Mapping[str, int], offset) -> int:  # noqa: ANN001
    """The level the title screen loads, off the request its code makes."""
    if TITLE_REQUEST_LABEL not in symbols:
        raise Unmasked(f"the symbol file has no {TITLE_REQUEST_LABEL}")
    at = offset(symbols[TITLE_REQUEST_LABEL])
    lda, flag, ldy, high = image[at : at + 4]
    if lda != LDA_IMMEDIATE or ldy != LDY_IMMEDIATE or flag <= REQUEST_ADJUST or high:
        raise Unmasked("the title screen's level request is not the game's own")
    return flag - REQUEST_ADJUST


def masked_digest(image: bytes, mask: LevelMask) -> bytes:
    """``image`` digested with every region of ``mask`` zeroed and its
    trailing zeroes dropped -- which is what masks the image's length: a
    grown cartridge is the smaller one with zeroes behind it, the level
    streams' banks it grew for zeroed with them."""
    masked = bytearray(image)
    for start, end in (*mask.fixed, *mask.streams_banks):
        masked[start:end] = bytes(end - start)
    digest = hashlib.sha256(MASKED)
    digest.update(repr((mask.fixed, mask.title)).encode())
    digest.update(bytes(masked).rstrip(b"\x00"))
    return digest.digest()


def mask_for(rom: Path, image: bytes, where: Addresses) -> LevelMask:
    """:func:`plan` for the cartridge at ``rom``, from the symbol file beside
    it; :class:`Unmasked` where there is none, it cannot be read, or it is
    another image's -- the checksum asar recorded in it is not ``image``'s,
    which is what a worker opening while a build writes the two finds."""
    path = symbols_beside(rom)
    try:
        symbols = read_symbols(path)
    except FileNotFoundError as error:
        raise Unmasked(f"there is no symbol file at {path}") from error
    except OSError as error:
        raise Unmasked(f"the symbol file {path} cannot be read: {error}") from error
    if symbols.checksum is None:
        raise Unmasked(f"the symbol file {path} records no image checksum")
    if symbols.checksum != zlib.crc32(image):
        raise Unmasked(f"the symbol file {path} is another image's")
    return plan(image, where, symbols.labels)


def art_image(
    rom: Path, image: bytes, where: Addresses
) -> tuple[bytes, LevelContexts | None]:
    """What stands for the image in the sprite art file's key, and the level
    contexts its entries are served by: the masked digest and
    :class:`LevelContexts` where the level data can be masked, and the
    image itself and ``None`` -- the whole-image key -- where it cannot,
    which is logged with the reason."""
    try:
        mask = mask_for(rom, image, where)
    except Unmasked as reason:
        _log.info("the sprite art file is keyed by the whole cartridge: %s", reason)
        return image, None
    return MASKED + masked_digest(image, mask), LevelContexts(image, where, mask)


@dataclass
class LevelContexts:
    """:func:`level_context` over one cartridge image, each level read once:
    what the loader's :attr:`~shiny_mushroom.emu.smw.SmwLevelLoader.art_context`
    is. ``image`` is the cartridge as opened -- a preview patches the core's
    copy, and a context is a fact about the cartridge the file is keyed by."""

    image: bytes
    where: Addresses
    mask: LevelMask
    _found: dict[int, bytes] = field(default_factory=dict, init=False)

    def __call__(self, level: int) -> bytes:
        found = self._found.get(level)
        if found is None:
            found = self._found[level] = level_context(
                self.image, self.where, level, self.mask
            )
        return found


def level_context(image: bytes, where: Addresses, level: int, mask: LevelMask) -> bytes:
    """What a capture in ``level`` read out of the masked regions, digested:
    the level's own three streams, the title level's, and the entrance
    rooms' the title level's load may take.

    Each stream is reached the loader's way, through its pointer row, and is
    the one :func:`plan` read to its end -- which it did for every row, or the
    image would not have been masked.
    """
    digest = hashlib.sha256(b"level context 2\n")
    parts = [
        stream
        for one in sorted({level, mask.title})
        for stream in _level_streams(image, where, one, mask)
    ]
    parts += [mask.streams[at] for at in mask.entrance_rooms]
    for part in parts:
        digest.update(len(part).to_bytes(4, "little"))
        digest.update(part)
    return digest.digest()


def _level_streams(
    image: bytes, where: Addresses, level: int, mask: LevelMask
) -> tuple[bytes, bytes, bytes]:
    """``level``'s Layer 1 (header and objects), its Layer 2 (a stream, a
    paged background, or the pointer row of a stock background) and its
    sprite list."""
    layer1 = mask.streams[layer1_start(image, level, where=where)]
    row = where.offset(where.layer2_pointers + level * 3)
    entry = image[row : row + 3]
    if entry[2] == LAYER2_IS_BACKGROUND:
        layer2 = entry
    else:
        bank = entry[2] & 0x7F if layer2_bank_is_paged(entry[2]) else entry[2]
        layer2 = mask.streams[where.offset((bank << 16) | (entry[1] << 8) | entry[0])]
    return layer1, layer2, mask.streams[sprite_start(image, level, where=where)]


def _objects(image: bytes, start: int) -> bytes | None:
    """The five header bytes and the object stream at ``start``, through its
    terminator, or ``None`` where the walk found none."""
    if start + HEADER_SIZE >= len(image):
        return None
    objects = object_stream(image, start + HEADER_SIZE)
    if not objects or objects[-1] != 0xFF:
        return None
    return image[start : start + HEADER_SIZE] + objects
