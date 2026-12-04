"""The per-level byte tables: one byte per level in each of a group's tables,
read off a cartridge, patched into one, and saved as the asm regions the
build assembles them from.

Five groups share one shape. The secondary header is four ``$200``-byte tables
in bank ``$05`` that every cartridge has; the Lunar Magic settings, the Layer 3
settings, the music and time limit and the level dimensions are the same shape
again, added by a feature and present only where the cartridge was built with
it. A sixth is the other way up: a level's entrances are two whole rows of one
table, the arrival table, rather than a byte in each of several
(:attr:`LevelTableGroup.stride`). Each group's record and fields are its own module's --
:mod:`shiny_mushroom.secondary_header`, :mod:`shiny_mushroom.lunar_magic`,
:mod:`shiny_mushroom.layer3`, :mod:`shiny_mushroom.extended_header`,
:mod:`shiny_mushroom.level_dimensions` -- and what those modules declare
about the tables (the regions, the roles, the row size, the stock row) is
gathered here into a :class:`LevelTableGroup`, so that everything that reads,
patches, saves or refuses a row does it once, for whichever group it is
handed.

What is here is the image side: where a group's tables are in a cartridge
(:func:`tables`), a level's row read off one (:func:`bytes_of`) and the patch
that gives a level another (:func:`patch`). The project side --
:meth:`~shiny_mushroom.project_levels.LevelFiles.table_row` and its save --
and the run side, :func:`shiny_mushroom.cart_patches.saved_level_tables_patch`,
take the same group. Qt-free, like everything outside
:mod:`shiny_mushroom.ui`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from shiny_mushroom import (
    arrival,
    extended_header,
    layer3,
    level_dimensions,
    lunar_magic,
    secondary_header,
)
from smw_tools import extended_header as extended_header_tools
from smw_tools import level_dimensions as level_dimensions_tools
from smw_tools import lunar_magic_levels

if TYPE_CHECKING:
    from shiny_mushroom.addresses import Addresses
    from smw_tools.bases import RomBase


@dataclass(frozen=True)
class LevelTableGroup:
    """One family of per-level tables: a byte per level in each, the row a
    level's bytes across them in table order."""

    #: What the tables are called, as a noun a sentence can follow with
    #: "table" or "tables": ``Layer 3``, ``music and time``.
    name: str

    #: What a level's row is called: ``Layer 3 settings``, ``dimensions``.
    settings: str

    #: The asm regions the tables are saved through, one fragment per table,
    #: in table order -- and the :mod:`smw_tools.rom_tables` roles a
    #: cartridge keeps them under, in the same order.
    region_ids: tuple[str, ...]
    roles: tuple[str, ...]

    #: How many bytes a row is: one per table.
    size: int

    #: The row a level carries untouched, or ``None`` for a group whose
    #: default is the disassembly's own rows rather than one value -- the
    #: secondary header, where every level's row is the game's.
    default: bytes | None

    #: The feature whose tables these are, or ``None`` for tables every
    #: cartridge has. A row of a feature's group is saved and patched only on
    #: a cartridge built with the feature, since the regions are the
    #: feature's own and the roles are declared only where it is on.
    feature_id: str | None

    #: What a level with a row of its own is said to do, for the feature's
    #: switch to refuse with: ``carry Lunar Magic settings``.
    said: str

    #: The fragments under ``levels/properties/`` that hold the tables, as a
    #: glob a person can find in Source Files: ``lunar-magic-*``.
    fragments: str

    #: What "back to stock" is, for the same refusal: ``the defaults``.
    stock: str = "the defaults"

    #: For a group whose rows sit together in **one** table instead of a
    #: byte in each of several: how many bytes one of the table's rows is,
    #: and which of its rows are a level's -- each of :attr:`bases` plus the
    #: level. Zero, the default, is a byte per table. A level's row of the
    #: group is then its rows of the table, back to back in ``bases`` order.
    stride: int = 0
    bases: tuple[int, ...] = ()

    def spans(self, level: int) -> tuple[tuple[int, int], ...]:
        """Where ``level``'s bytes are in each of the group's tables, as
        byte ranges from a table's start: one byte at the level for a byte
        per table, the level's whole rows for a :attr:`stride` group -- in
        the order a row holds them."""
        if not self.stride:
            return ((level, level + 1),)
        return tuple(
            ((base + level) * self.stride, (base + level + 1) * self.stride)
            for base in self.bases
        )

    def carried_by(self, base: RomBase) -> bool:
        """Whether a cartridge of ``base`` has the tables at all."""
        return self.feature_id is None or self.feature_id in base.features

    def check(self, values: bytes) -> None:
        """Refuse a row that is not one of these tables' rows."""
        if len(values) != self.size:
            raise ValueError(
                f"a {self.name} row is {self.size} byte{'s' if self.size != 1 else ''}"
                f", not {len(values)}"
            )


SECONDARY_HEADER = LevelTableGroup(
    name="secondary header",
    settings="secondary header",
    region_ids=secondary_header.REGION_IDS,
    roles=secondary_header.ROLES,
    size=secondary_header.SIZE,
    default=None,
    feature_id=None,
    said="carry a secondary header of their own",
    fragments="1, 2, 3, 4",
)

LUNAR_MAGIC = LevelTableGroup(
    name="Lunar Magic",
    settings="Lunar Magic settings",
    region_ids=lunar_magic.REGION_IDS,
    roles=lunar_magic.ROLES,
    size=lunar_magic.SIZE,
    default=lunar_magic.DEFAULT,
    feature_id=lunar_magic_levels.FEATURE,
    said="carry Lunar Magic settings",
    fragments="lunar-magic-*",
)

LAYER3 = LevelTableGroup(
    name="Layer 3",
    settings="Layer 3 settings",
    region_ids=layer3.REGION_IDS,
    roles=layer3.ROLES,
    size=layer3.SIZE,
    default=layer3.DEFAULT,
    feature_id=extended_header_tools.FEATURE,
    said="place Layer 3 themselves",
    fragments="layer3-*",
)

EXTENDED_HEADER = LevelTableGroup(
    name="music and time",
    settings="music and time settings",
    region_ids=extended_header.REGION_IDS,
    roles=extended_header.ROLES,
    size=extended_header.SIZE,
    default=extended_header.DEFAULT,
    feature_id=extended_header_tools.FEATURE,
    said="name a music track or a time limit of their own",
    fragments="music, time-*",
)

LEVEL_DIMENSIONS = LevelTableGroup(
    name="level dimensions",
    settings="dimensions",
    region_ids=level_dimensions.REGION_IDS,
    roles=level_dimensions.ROLES,
    size=level_dimensions.SIZE,
    default=level_dimensions.DEFAULT_BYTES,
    feature_id=level_dimensions_tools.FEATURE,
    said="have dimensions of their own",
    fragments="level-dimensions",
    stock="the stock height",
)

ARRIVALS = LevelTableGroup(
    name="arrival",
    settings="entrances",
    region_ids=(lunar_magic_levels.ARRIVALS_REGION_ID,),
    roles=(lunar_magic_levels.ARRIVALS_ROLE,),
    size=arrival.SIZE,
    default=None,
    feature_id=lunar_magic_levels.FEATURE,
    said="have entrances placed Lunar Magic's way",
    fragments="arrivals",
    stock="the stock entrance",
    stride=arrival.ROW,
    bases=arrival.BASES,
)

#: Every group, in the order a level's save writes them and a run patches
#: them.
GROUPS = (
    SECONDARY_HEADER,
    LUNAR_MAGIC,
    ARRIVALS,
    LAYER3,
    EXTENDED_HEADER,
    LEVEL_DIMENSIONS,
)


def tables(group: LevelTableGroup, where: Addresses) -> tuple[int, ...] | None:
    """``group``'s tables' addresses in table order, or ``None`` on a
    cartridge whose base does not carry them -- a feature's roles are
    declared only where the feature is on."""
    found = tuple(where.roles.get(role) for role in group.roles)
    if any(one is None for one in found):
        return None
    return found  # type: ignore[return-value]


def bytes_of(
    rom: bytes, level: int, group: LevelTableGroup, *, where: Addresses
) -> bytes:
    """``level``'s row of ``group``, read off the image -- its bytes of each
    table, in table order -- and empty where the image's base keeps no such
    tables. The fallback source for a session with no project to ask, and the
    baseline a preview patch is measured against."""
    found = tables(group, where)
    if found is None:
        return b""
    spans = group.spans(level)
    return b"".join(
        rom[where.offset(table) + start : where.offset(table) + end]
        for table in found
        for start, end in spans
    )


def patch(
    rom: bytes, level: int, values: bytes, group: LevelTableGroup, *, where: Addresses
) -> dict[int, bytes]:
    """The cartridge edit that gives ``level`` the row ``values``: its
    bytes of each table, always safe in place, since each table holds a fixed
    run per level and nothing after it can move. Nothing at all on a cartridge
    without the tables -- the row then describes a build this image is not --
    and nothing for a byte the image already holds."""
    group.check(values)
    found = tables(group, where)
    if found is None:
        return {}
    patches: dict[int, bytes] = {}
    at = 0
    for table in found:
        for start, end in group.spans(level):
            for index in range(start, end):
                offset = where.offset(table) + index
                if rom[offset] != values[at]:
                    patches[offset] = values[at : at + 1]
                at += 1
    return patches
