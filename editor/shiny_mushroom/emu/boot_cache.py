"""The booted cartridge, kept on disk so the next worker over it restores
instead of booting.

Booting is the one fixed cost of every worker -- the render worker at each
cartridge opened, the play worker at its first run, and every crash restart --
and what it produces is two savestates: the *pre-title* and *title* anchors of
:meth:`~shiny_mushroom.emu.smw.CartSession.prepare`. Those are a function of
the cartridge, the core, the configuration the core was given, the addresses
the session read the game mode through and the code that booted it, which is
exactly what :func:`~shiny_mushroom.emu.disk_cache.cartridge_key` names; so
one file per key holds them, and a later worker under the same key writes them
back into its state directory and starts from there.

Runs in the worker, and needs no core: what is done with the states, and what
is checked of the machine they restore, is the session's.
"""

from __future__ import annotations

import struct
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from shiny_mushroom.emu.disk_cache import (
    prune,
    read_keyed,
    touch,
    write_keyed,
)

#: What a boot cache file starts with.
MAGIC = b"shiny-mushroom boot\n"

#: What a boot cache is named, under the cache directory.
SUFFIX = ".boot"

#: How many cartridges' boots to keep. A file is two savestates, a few hundred
#: KB, and every build is a new cartridge and a new file -- the render worker's
#: and the play worker's, which are booted with different controllers and so
#: keyed apart.
KEEP = 8

#: The anchors a boot leaves, in the order they are written. The pre-title
#: one is absent when the boot overshot it -- see
#: :attr:`~shiny_mushroom.emu.smw.CartSession._pretitle_state`.
ANCHORS = ("pretitle", "title")

_LENGTH = struct.Struct("<I")


@dataclass(frozen=True)
class BootCache:
    """One cartridge's boot, at ``root``, under ``key``."""

    root: Path
    key: bytes

    @property
    def path(self) -> Path:
        return self.root / f"{self.key.hex()[:32]}{SUFFIX}"

    def read(self) -> tuple[dict[str, bytes] | None, str]:
        """The anchors, by name, when the file is whole and this key's; else
        ``None`` and why, in words."""
        body, why = read_keyed(self.path, MAGIC, self.key)
        if body is None:
            return None, why
        anchors = _decode(body)
        if anchors is None:
            return None, "the file holds no title anchor"
        touch(self.path)
        return anchors, ""

    def write(self, anchors: Mapping[str, bytes]) -> None:
        """File ``anchors`` whole or not at all, and drop the boots past
        :data:`KEEP`. Raises the ``OSError`` that stopped it."""
        write_keyed(self.path, MAGIC, self.key, _encode(anchors))
        prune(self.root, SUFFIX, KEEP)


def _encode(anchors: Mapping[str, bytes]) -> bytes:
    parts = []
    for name in ANCHORS:
        if name in anchors:
            label = name.encode()
            state = anchors[name]
            parts += [bytes([len(label)]), label, _LENGTH.pack(len(state)), state]
    return b"".join(parts)


def _decode(body: bytes) -> dict[str, bytes] | None:
    """The anchors, or ``None`` for a body this build does not read: one
    whose digest held but whose layout does not. The key names the code that
    wrote it (:func:`~shiny_mushroom.emu.disk_cache.code_digest`), so only a
    file someone else wrote under it gets here."""
    anchors: dict[str, bytes] = {}
    at = 0
    try:
        while at < len(body):
            size = body[at]
            name = body[at + 1 : at + 1 + size].decode()
            at += 1 + size
            (length,) = _LENGTH.unpack_from(body, at)
            at += _LENGTH.size
            if name not in ANCHORS or at + length > len(body):
                return None
            anchors[name] = body[at : at + length]
            at += length
    except (IndexError, UnicodeDecodeError, struct.error):
        return None
    return anchors if "title" in anchors else None


__all__ = ["ANCHORS", "KEEP", "SUFFIX", "BootCache"]
