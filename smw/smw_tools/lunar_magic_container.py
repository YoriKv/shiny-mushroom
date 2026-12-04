"""A Lunar Magic level container's table: where each slot's bytes are.

A ``.mwl`` opens with a header -- ``LM``, a byte the tool varies, the format
byte -- and at :data:`TABLE_START` a table of eight entries, one per slot,
each an offset long and a size long, little-endian. The table's length is
not stored: it runs to wherever the first slot begins, eight entries in every
file the disassembly carries. This module reads one slot through that table
and nothing else; what a slot's bytes *mean* is the reading feature's --
:mod:`smw_tools.lunar_magic_levels` and :mod:`smw_tools.level_dimensions`
for the level-information slot, :mod:`smw_tools.level_graphics` for the
ExGFX words.
"""

from __future__ import annotations

from collections.abc import Sequence

#: What a container starts with, before the byte the tool varies and the
#: format byte.
MAGIC_PREFIX = b"LM"

#: Where the table starts and how wide one entry is: the offset long, then
#: the size long.
TABLE_START = 0x40
ENTRY_SIZE = 8

#: The slots the tooling reads: the level-information slot, first of the
#: eight, and the ExGFX-and-bypasses slot, last.
INFO_SLOT = 0
BYPASS_SLOT = 7

#: How long the level-information slot is in a file Lunar Magic 3 writes, and
#: the container format that carries the bytes the features read out of it:
#: the fourth byte of the file. Format 2 -- every container the disassembly
#: ships, written by Lunar Magic 2.53 -- keeps zeros there, which read as no
#: settings at all.
INFO_BYTES = 0x40
INFO_FORMAT = 3


def slot(data: bytes, index: int) -> bytes | None:
    """The bytes slot ``index`` holds in the container ``data``, read the way
    the insertion macro reads a stream -- the slot's entry in the table, then
    the slot -- or ``None`` for a file that is not a container, or whose
    entry points past its end."""
    entry = TABLE_START + index * ENTRY_SIZE
    if len(data) < entry + ENTRY_SIZE or data[: len(MAGIC_PREFIX)] != MAGIC_PREFIX:
        return None
    offset = int.from_bytes(data[entry : entry + 4], "little")
    size = int.from_bytes(data[entry + 4 : entry + ENTRY_SIZE], "little")
    if offset + size > len(data):
        return None
    return bytes(data[offset : offset + size])


def info_bytes(format: int, info: bytes, offsets: Sequence[int]) -> bytes | None:
    """The bytes at ``offsets`` in a level-information slot, given the file's
    format byte and the slot whole, or ``None`` for a format before
    :data:`INFO_FORMAT` or a slot that is not the tool's :data:`INFO_BYTES`."""
    if format < INFO_FORMAT or len(info) != INFO_BYTES:
        return None
    return bytes(info[at] for at in offsets)


def info_with_bytes(info: bytes, offsets: Sequence[int], values: bytes) -> bytes:
    """``info`` -- a container's level-information slot -- with ``values``
    written at ``offsets``, where a format-3 file keeps them; every other
    byte as it was."""
    if len(info) != INFO_BYTES:
        raise ValueError(
            f"a level-information slot is {INFO_BYTES} bytes, not {len(info)}"
        )
    out = bytearray(info)
    for at, value in zip(offsets, values, strict=True):
        out[at] = value
    return bytes(out)
