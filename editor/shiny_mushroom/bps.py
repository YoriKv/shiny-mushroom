"""A BPS patch: how a hack is shared, as the difference from the clean cartridge.

:func:`encode` writes one from two unheadered images. The format is a magic
``BPS1``, the source, target and metadata sizes as BPS numbers, a run of
actions that rebuild the target front to back, and the CRC32s of the source,
the target and the patch before its own -- each little-endian. Four actions:

- **SourceRead** copies the source's bytes at the same offset -- what the
  project left alone.
- **TargetRead** carries literal bytes -- what the project changed.
- **SourceCopy** copies from anywhere in the source -- a table the project
  moved, found through an index of the source's aligned blocks.
- **TargetCopy** copies from what is already written; here only one byte
  behind, which is a fill -- an expanded cartridge's padding.

The aim is a patch the size of the change rather than of the cartridge, not
the smallest one. Runs are measured by comparing slices that double and
halve (:func:`_agreeing`), so only a changed byte is ever looked at alone,
which is what keeps a 4 MB cartridge to well under a second in pure Python.
"""

from __future__ import annotations

import zlib

__all__ = ["encode"]

MAGIC = b"BPS1"

#: The four actions, the low two bits of each action's header.
SOURCE_READ, TARGET_READ, SOURCE_COPY, TARGET_COPY = range(4)

#: The source is indexed at every multiple of this, so a moved run twice this
#: long always holds one whole indexed block.
BLOCK = 16

#: Shortest unchanged run worth leaving the literal for: a SourceRead and the
#: TargetRead that resumes after it cost about this much.
MIN_SAME = 4

#: Shortest fill worth a TargetCopy, which carries an offset as well.
MIN_FILL = 8

#: The largest slice one comparison takes while a run is being measured.
_STRIDE = 1 << 16


def encode(source: bytes, target: bytes) -> bytes:
    """The BPS patch that turns ``source`` into ``target``."""
    out = bytearray(MAGIC)
    out += _number(len(source)) + _number(len(target)) + _number(0)
    index: dict[bytes, int] = {}
    for at in range(0, len(source) - BLOCK + 1, BLOCK):
        block = source[at : at + BLOCK]
        # A uniform block is a fill, which the fill branch encodes better.
        if block.count(block[0]) != BLOCK:
            index.setdefault(block, at)

    shared = min(len(source), len(target))
    size = len(target)
    source_cursor = 0  # where the last SourceCopy ended
    target_cursor = 0  # where the last TargetCopy ended
    literal = 0  # where the pending literal bytes start
    at = 0

    def flush(end: int) -> None:
        if end > literal:
            out.extend(_action(TARGET_READ, end - literal))
            out.extend(target[literal:end])

    while at < size:
        # Unchanged: the source's own byte at the same offset.
        if at < shared and target[at] == source[at]:
            length = _agreeing(target, at, source, at, shared - at)
            if length >= MIN_SAME:
                flush(at)
                out += _action(SOURCE_READ, length)
                at += length
                literal = at
                continue
        # A fill: one byte, repeated. Its first byte is copied from the one
        # before it, so a fill that does not continue one starts as a literal.
        if at + 1 < size and target[at] == target[at + 1]:
            length = _agreeing(target, at, target, at + 1, size - at - 1) + 1
            if length >= MIN_FILL:
                if at == 0 or target[at - 1] != target[at]:
                    at += 1
                    length -= 1
                flush(at)
                out += _action(TARGET_COPY, length)
                out += _offset(at - 1 - target_cursor)
                target_cursor = at - 1 + length
                at += length
                literal = at
                continue
        # Moved: a block of the source somewhere else.
        found = index.get(target[at : at + BLOCK])
        if found is not None:
            start = at
            length = BLOCK + _agreeing(
                target,
                at + BLOCK,
                source,
                found + BLOCK,
                min(size - at, len(source) - found) - BLOCK,
            )
            # Back over the literal too: the block was found at its first
            # aligned piece, which need not be where the moved run begins.
            while start > literal and found and target[start - 1] == source[found - 1]:
                start -= 1
                found -= 1
                length += 1
            flush(start)
            out += _action(SOURCE_COPY, length)
            out += _offset(found - source_cursor)
            source_cursor = found + length
            at = start + length
            literal = at
            continue
        at += 1
    flush(size)

    out += zlib.crc32(source).to_bytes(4, "little")
    out += zlib.crc32(target).to_bytes(4, "little")
    out += zlib.crc32(out).to_bytes(4, "little")
    return bytes(out)


def _agreeing(a: bytes, a_at: int, b: bytes, b_at: int, limit: int) -> int:
    """How many bytes ``a`` from ``a_at`` and ``b`` from ``b_at`` share, up to
    ``limit``: slices that double while they match, then halve onto the first
    byte that does not."""
    length = 0
    step = 8
    growing = True
    while step:
        if (
            length + step <= limit
            and a[a_at + length : a_at + length + step]
            == b[b_at + length : b_at + length + step]
        ):
            length += step
            if not growing:
                step >>= 1
            elif step < _STRIDE:
                step <<= 1
        else:
            growing = False
            step >>= 1
    return length


def _number(value: int) -> bytes:
    """``value`` as a BPS number: seven bits a byte, low first, the last byte
    marked by its top bit, and each continuation worth one more than its
    bits -- so every number has exactly one spelling."""
    out = bytearray()
    while True:
        bits = value & 0x7F
        value >>= 7
        if not value:
            out.append(0x80 | bits)
            return bytes(out)
        out.append(bits)
        value -= 1


def _action(kind: int, length: int) -> bytes:
    """An action's header: its length less one, over its kind."""
    return _number((length - 1) << 2 | kind)


def _offset(delta: int) -> bytes:
    """A copy's move from its cursor: the distance, over the sign in bit 0."""
    return _number(abs(delta) << 1 | (delta < 0))
