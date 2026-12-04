"""Captured sprite artwork, kept on disk between sessions over one cartridge.

The loader keeps every capture it makes, keyed ``(level, header, number,
position)`` -- see :meth:`~shiny_mushroom.emu.sprite_probe.SpriteProbe._artwork`
for why that is the whole of what one is a function of over one cartridge
image. Across workers the cartridge, the core, its configuration and the code
are the rest of it, and :func:`~shiny_mushroom.emu.disk_cache.cartridge_key`
names them: so a file per cartridge key holds that worker's captures, and the
next one over the same key starts with them instead of probing.

**Only what was captured over that cartridge.** A worker previews edits by
patching its copy of the image (:meth:`~shiny_mushroom.emu.smw.CartSession.preview`),
and a capture taken under a preview was taken over another image than the
one the key names. Those stay in the worker's memory for its session and are
never written here -- see
:attr:`~shiny_mushroom.emu.smw.SmwLevelLoader._unfiled`.

**Only for as long as the level is what it was.** The key masks out the
level data (:mod:`shiny_mushroom.emu.level_mask`), so one file serves every
build that changed only levels; each level's captures travel with the
context they were taken in -- what the capture read out of those masked
bytes, :func:`~shiny_mushroom.emu.level_mask.level_context` -- and the loader
serves them only while the cartridge's context for that level is the same.

Three things travel in the file, and all are the loader's own state:

- **each level's context**, for every level with a capture or a key below;
- **the captures**, in the loader's least-recently-used order, which is what
  bounds them: the loader keeps
  :attr:`~shiny_mushroom.emu.smw.SmwLevelLoader.art_cache_size` and writes what
  it keeps;
- **the keys seen to draw nothing once**, which are not captures. An empty
  capture is kept only the second time it is seen
  (:meth:`~shiny_mushroom.emu.sprite_probe.SpriteProbe._remember_art`), and an
  empty one is among the captures only once it has been; a key seen empty once
  comes back as seen once, so the next sighting -- in this session or a later
  one -- is the second.

Runs in the worker, and needs no core.
"""

from __future__ import annotations

import struct
import zlib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from shiny_mushroom.emu.disk_cache import (
    prune,
    read_keyed,
    touch,
    write_keyed,
)
from shiny_mushroom.emu.player_cache import TILE
from shiny_mushroom.sprite_art import SpriteTile

#: What a sprite art file starts with.
MAGIC = b"shiny-mushroom sprite art\n"

#: What a sprite art file is named, under the cache directory.
SUFFIX = ".spriteart"

#: How many cartridges' captures to keep. A build that changes anything but
#: level data is a new key and a new file; each is at most the loader's bound
#: of captures, tens of KB.
KEEP = 8

#: ``(level, header, number, (x, y))``, as the loader keys a capture.
ArtKey = tuple[int, bytes, int, tuple[int, int]]

#: A key's fixed fields after the level: the number, then the position.
_KEY_TAIL = struct.Struct("<Hii")
_COUNT = struct.Struct("<I")
_CONTEXT = struct.Struct("<H32s")


@dataclass(frozen=True)
class ArtCache:
    """One cartridge's sprite captures, at ``root``, under ``key``."""

    root: Path
    key: bytes

    @property
    def path(self) -> Path:
        return self.root / f"{self.key.hex()[:32]}{SUFFIX}"

    def read(
        self,
    ) -> tuple[
        dict[ArtKey, tuple[SpriteTile, ...]], list[ArtKey], dict[int, bytes], str
    ]:
        """``(captures, seen empty once, contexts by level, why)`` -- the first
        three empty and the last saying why when the file is missing, damaged
        or another key's."""
        body, why = read_keyed(self.path, MAGIC, self.key)
        if body is None:
            return {}, [], {}, why
        decoded = _decode(body)
        if decoded is None:
            return {}, [], {}, "the file is not one this build reads"
        touch(self.path)
        return *decoded, ""

    def write(
        self,
        art: Mapping[ArtKey, tuple[SpriteTile, ...]],
        silent: Iterable[ArtKey],
        contexts: Mapping[int, bytes],
    ) -> None:
        """File the captures, the keys seen empty once and the context of
        every level they name, whole or not at all, and drop the files past
        :data:`KEEP`. Raises the ``OSError`` that stopped it."""
        write_keyed(self.path, MAGIC, self.key, _encode(art, silent, contexts))
        prune(self.root, SUFFIX, KEEP)


def _encode_key(key: ArtKey) -> bytes:
    level, header, number, (x, y) = key
    return (
        struct.pack("<HB", level, len(header)) + header + _KEY_TAIL.pack(number, x, y)
    )


def _encode(
    art: Mapping[ArtKey, tuple[SpriteTile, ...]],
    silent: Iterable[ArtKey],
    contexts: Mapping[int, bytes],
) -> bytes:
    parts = [_COUNT.pack(len(contexts))]
    parts += [_CONTEXT.pack(level, context) for level, context in contexts.items()]
    parts += [_COUNT.pack(len(art))]
    for key, tiles in art.items():
        parts += [_encode_key(key), struct.pack("<H", len(tiles))]
        parts += [
            TILE.pack(tile.x, tile.y, tile.tile, tile.attributes, int(tile.large))
            for tile in tiles
        ]
    silent = list(silent)
    parts += [_COUNT.pack(len(silent))]
    parts += [_encode_key(key) for key in silent]
    return zlib.compress(b"".join(parts))


def _decode(
    body: bytes,
) -> tuple[dict[ArtKey, tuple[SpriteTile, ...]], list[ArtKey], dict[int, bytes]] | None:
    """The file's three parts, or ``None`` for a body this build does not read:
    one whose digest held but whose layout does not. The key names the code
    that wrote it (:func:`~shiny_mushroom.emu.disk_cache.code_digest`), so
    only a file someone else wrote under it gets here."""
    try:
        raw = zlib.decompress(body)
        at = 0

        def key() -> ArtKey:
            nonlocal at
            level, size = struct.unpack_from("<HB", raw, at)
            at += 3
            header = raw[at : at + size]
            at += size
            number, x, y = _KEY_TAIL.unpack_from(raw, at)
            at += _KEY_TAIL.size
            return level, header, number, (x, y)

        (count,) = _COUNT.unpack_from(raw, at)
        at += _COUNT.size
        contexts: dict[int, bytes] = {}
        for _ in range(count):
            level, context = _CONTEXT.unpack_from(raw, at)
            at += _CONTEXT.size
            contexts[level] = context
        (count,) = _COUNT.unpack_from(raw, at)
        at += _COUNT.size
        art: dict[ArtKey, tuple[SpriteTile, ...]] = {}
        for _ in range(count):
            found = key()
            (tiles,) = struct.unpack_from("<H", raw, at)
            at += 2
            drawn = []
            for _ in range(tiles):
                x, y, tile, attributes, large = TILE.unpack_from(raw, at)
                at += TILE.size
                drawn.append(SpriteTile(x, y, tile, attributes, bool(large)))
            art[found] = tuple(drawn)
        (count,) = _COUNT.unpack_from(raw, at)
        at += _COUNT.size
        silent = [key() for _ in range(count)]
    except (zlib.error, struct.error):
        return None
    if at != len(raw):
        return None
    return art, silent, contexts


__all__ = ["KEEP", "SUFFIX", "ArtCache", "ArtKey"]
