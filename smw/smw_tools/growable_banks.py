"""The growable runs of expansion banks, and the cartridge they need.

Five features take whole banks above the fixed reservations, as many as
their data needs, and grow upward in one order: the managed graphics
(``Config/GraphicsBank.asm``), the music (``Config/MusicBank.asm``), the
custom tiles (``Config/CustomTilesBank.asm``), the level animations
(``Config/LevelAnimationsBank.asm``) and the managed level banks' streams
(``Config/LevelStreamsBank.asm``). **Each run opens one past the
one below it whether or not that one is reserved** -- the configs default
each first bank from the one below's first bank and count -- so a run that
is switched off still holds its slot, and the topmost run a cartridge
reserves is what decides how large the cartridge has to be. The level
streams' run is the one that may hold no bank at all: its count defaults
to none, and only a project whose levels outgrow the level bank asks for
one.

:func:`layout` is that arithmetic, the configs' defaults restated: where
each run starts and ends, reserved or not. :func:`rom_size_for` is the
smallest cartridge of a base's ladder every reserved run exists in, or
:class:`GrowableBanksError` naming the run that cannot fit and what to
lower. Nothing else sizes a cartridge for these runs: a per-run answer
cannot see the runs above it.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from . import custom_tiles, graphics_memory
from .bases import RomBase
from .rom_sizes import ROM_SIZES, bytes_label

#: The five runs' features, by id -- the strings
#: :mod:`smw_tools.features` declares, spelled here so this module's imports
#: stay its own; a test holds them equal.
GRAPHICS_FEATURE = graphics_memory.FEATURE
MUSIC_FEATURE = "custom-music"
CUSTOM_TILES_FEATURE = "custom-tiles"
ANIMATIONS_FEATURE = "level-animations"
LEVEL_STREAMS_FEATURE = "managed-level-memory"

#: Where ``Config/GraphicsBank.asm`` starts the graphics banks when no build
#: names a bank -- a build with the managed graphics always does, from the
#: base -- and so where the runs above count from on a cartridge without
#: them.
GRAPHICS_BANK_DEFAULT = 0x13

#: How many music banks a build reserves when nobody has said: the config's
#: default, and the slot the custom tiles count past with the music off.
MUSIC_BANK_DEFAULT = 1

#: The highest bank a LoROM cartridge maps ROM in.
LOROM_LAST_BANK = 0x7D

#: The bytes one LoROM bank holds, which is what a bank count costs.
BANK_BYTES = 0x8000


class GrowableBanksError(ValueError):
    """A run of growable banks that no cartridge of the base can hold."""


@dataclass(frozen=True)
class Run:
    """One growable run on one cartridge: its banks, how high it may reach,
    and whether the cartridge reserves it."""

    #: The feature whose switch reserves it.
    feature: str
    #: What a sentence calls it: "the graphics banks".
    name: str
    first: int
    banks: int
    #: The highest bank it may reach on this base.
    ceiling: int
    reserved: bool
    #: What a person lowers to bring it down, in the imperative.
    lower: str

    @property
    def last(self) -> int:
        return self.first + self.banks - 1


def mapped_ceiling(base: RomBase) -> int:
    """The highest bank ``base``'s cartridge maps ROM in at the address the
    source assembles it for: LoROM's ``$7D``, or ``$3F`` on an SA-1
    cartridge, whose Super MMC maps the image's first two megabytes at
    ``$00``-``$3F`` and the rest at ``$80``-``$BF``, ``$40``-``$7D`` being
    BW-RAM."""
    mapped = base.address_map.addressable // base.address_map.bank_size - 1
    return min(mapped, LOROM_LAST_BANK)


def layout(
    base: RomBase,
    graphics_banks: int | None = None,
    music_banks: int | None = None,
    tile_pages: Iterable[int] | None = None,
    animation_banks: int | None = None,
    stream_banks: int | None = None,
) -> tuple[Run, Run, Run, Run, Run]:
    """The five runs on ``base`` -- a base as
    :func:`smw_tools.features.applied` makes it, whose features say which
    runs are reserved -- graphics, music, custom tiles, level animations and
    level streams, in that order.

    Each count is read only where its feature is on, since that is the only
    build that hands it to the assembler: ``graphics_banks`` the managed
    graphics' count (by default, and never below,
    :func:`smw_tools.graphics_memory.minimum_bank_count`), ``music_banks``
    the music's (by default one), and ``tile_pages`` the pages the custom
    tiles hold (by default the four always held), counted into banks by
    :func:`smw_tools.custom_tiles.banks_needed`, and ``animation_banks``
    the level animations' blobs (by default one), and ``stream_banks`` the
    level streams' banks the managed level banks overflow into (by default
    none, which reserves nothing). A run switched off holds the config's
    default slot.
    """
    features = base.features
    least = graphics_memory.minimum_bank_count(base)
    managed = GRAPHICS_FEATURE in features
    graphics = Run(
        feature=GRAPHICS_FEATURE,
        name="the graphics banks",
        first=graphics_memory.graphics_bank(base) if managed else GRAPHICS_BANK_DEFAULT,
        banks=max(graphics_banks or least, least) if managed else least,
        ceiling=graphics_memory.LAST_USABLE_BANK,
        reserved=managed,
        lower="lower the graphics bank count or take graphics files out",
    )
    with_music = MUSIC_FEATURE in features
    music = Run(
        feature=MUSIC_FEATURE,
        name="the music banks",
        first=graphics.last + 1,
        banks=(music_banks or MUSIC_BANK_DEFAULT) if with_music else MUSIC_BANK_DEFAULT,
        ceiling=mapped_ceiling(base),
        reserved=with_music,
        lower="take songs or samples out of the soundtrack",
    )
    with_tiles = CUSTOM_TILES_FEATURE in features
    pages = custom_tiles.ALWAYS_HELD if tile_pages is None else tuple(tile_pages)
    tiles = Run(
        feature=CUSTOM_TILES_FEATURE,
        name="the custom tiles' banks",
        first=music.last + 1,
        banks=custom_tiles.banks_needed(pages) if with_tiles else 1,
        ceiling=mapped_ceiling(base),
        reserved=with_tiles,
        lower="hold fewer custom tile pages",
    )
    with_animations = ANIMATIONS_FEATURE in features
    animations = Run(
        feature=ANIMATIONS_FEATURE,
        name="the level animations' banks",
        first=tiles.last + 1,
        banks=max(1, animation_banks or 1) if with_animations else 1,
        ceiling=mapped_ceiling(base),
        reserved=with_animations,
        lower="animate less",
    )
    with_streams = LEVEL_STREAMS_FEATURE in features and bool(stream_banks)
    streams = Run(
        feature=LEVEL_STREAMS_FEATURE,
        name="the level streams' banks",
        first=animations.last + 1,
        banks=(stream_banks or 0) if with_streams else 0,
        ceiling=mapped_ceiling(base),
        reserved=with_streams,
        lower="take bytes out of the levels",
    )
    return graphics, music, tiles, animations, streams


def stream_room(
    base: RomBase,
    graphics_banks: int | None = None,
    music_banks: int | None = None,
    tile_pages: Iterable[int] | None = None,
    animation_banks: int | None = None,
) -> tuple[int, int]:
    """Where the level streams' banks open on ``base`` and how many they
    may take at most: ``(first bank, banks)``, the count running to the
    lower of the highest bank the base maps (:func:`mapped_ceiling`) and
    the last bank of the largest cartridge its ladder offers. Zero banks
    where the runs below already reach that far. The arguments are
    :func:`layout`'s, the runs the streams' banks open past."""
    first = layout(base, graphics_banks, music_banks, tile_pages, animation_banks)[
        -1
    ].first
    largest = max(ROM_SIZES[size_id].size for size_id in base.sizes)
    top = min(mapped_ceiling(base), largest // BANK_BYTES - 1)
    return first, max(0, top - first + 1)


def stream_limit(
    base: RomBase,
    graphics_banks: int | None = None,
    music_banks: int | None = None,
    tile_pages: Iterable[int] | None = None,
    animation_banks: int | None = None,
) -> str:
    """What ends :func:`stream_room`, as the sentence a refusal carries:
    the banks the level streams may take on ``base`` and what to lower --
    the levels themselves, or a run reserved below them, each of which
    they open past."""
    first, most = stream_room(
        base, graphics_banks, music_banks, tile_pages, animation_banks
    )
    runs = layout(base, graphics_banks, music_banks, tile_pages, animation_banks)
    streams, below = runs[-1], [run for run in runs[:-1] if run.reserved]
    if most:
        reach = (
            f"may take bank ${first:02X}"
            if most == 1
            else f"may take banks ${first:02X}-${first + most - 1:02X}"
        )
    else:
        reach = f"would open at bank ${first:02X}, past the last one"
    return (
        f"{_capital(streams.name)} {reach} on a {base.id} cartridge and no "
        f"more. {_capital(_lowering(streams, below))}"
    )


def reserved(
    base: RomBase,
    graphics_banks: int | None = None,
    music_banks: int | None = None,
    tile_pages: Iterable[int] | None = None,
    animation_banks: int | None = None,
    stream_banks: int | None = None,
) -> tuple[Run, ...]:
    """The runs of :func:`layout` ``base`` reserves, in bank order."""
    runs = layout(
        base, graphics_banks, music_banks, tile_pages, animation_banks, stream_banks
    )
    return tuple(run for run in runs if run.reserved)


def top_bank(
    base: RomBase,
    graphics_banks: int | None = None,
    music_banks: int | None = None,
    tile_pages: Iterable[int] | None = None,
    animation_banks: int | None = None,
    stream_banks: int | None = None,
) -> int | None:
    """The highest bank any run ``base`` reserves reaches, or ``None`` where
    it reserves none -- refused, as :func:`rom_size_for` refuses it, where a
    run passes its ceiling."""
    runs = reserved(
        base, graphics_banks, music_banks, tile_pages, animation_banks, stream_banks
    )
    below: list[Run] = []
    for run in runs:
        if run.last > run.ceiling:
            raise GrowableBanksError(_past_ceiling(base, run, below))
        below.append(run)
    return runs[-1].last if runs else None


def rom_size_for(
    base: RomBase,
    graphics_banks: int | None = None,
    music_banks: int | None = None,
    tile_pages: Iterable[int] | None = None,
    animation_banks: int | None = None,
    stream_banks: int | None = None,
) -> str:
    """The smallest cartridge of ``base``'s ladder every run it reserves
    exists in, as a :mod:`smw_tools.rom_sizes` id -- the base's stock size
    where it reserves none. The arguments are :func:`layout`'s.

    :class:`GrowableBanksError` where a run passes the highest bank it may
    reach on the base, or where the topmost needs a cartridge the base's
    ladder does not offer: a sentence naming the run and what to lower.
    """
    top = top_bank(
        base, graphics_banks, music_banks, tile_pages, animation_banks, stream_banks
    )
    if top is None:
        return base.sizes[0]
    needed = (top + 1) * BANK_BYTES
    for size_id in base.sizes:
        if ROM_SIZES[size_id].size >= needed:
            return size_id
    runs = reserved(
        base, graphics_banks, music_banks, tile_pages, animation_banks, stream_banks
    )
    raise GrowableBanksError(
        f"{_capital(runs[-1].name)} reach bank ${top:02X}, which needs a "
        f"{bytes_label(needed)} cartridge, and {base.id} cannot be built "
        f"at one. {_capital(_lowering(runs[-1], runs[:-1]))}"
    )


def _past_ceiling(base: RomBase, run: Run, below: list[Run]) -> str:
    reach = (
        f"bank ${run.first:02X}"
        if run.banks == 1
        else f"banks ${run.first:02X}-${run.last:02X}"
    )
    return (
        f"{_capital(run.name)} would take {reach}, past bank "
        f"${run.ceiling:02X}, the highest they may reach on a {base.id} "
        f"cartridge. {_capital(_lowering(run, below))}"
    )


def _lowering(run: Run, below: Iterable[Run]) -> str:
    """What to lower to bring ``run`` down: its own data, or a reserved run
    under it, each of which it counts past."""
    ways = [run.lower, *(one.lower for one in reversed(list(below)))]
    return ", or ".join(ways) + "."


def _capital(text: str) -> str:
    return text[:1].upper() + text[1:]
