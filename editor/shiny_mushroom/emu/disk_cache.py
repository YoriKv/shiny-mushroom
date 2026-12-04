"""What the emulator's caches on disk share: a file written whole or not at
all, a keyed file format, the name of the core, and a bound on the directory.

Three caches live under :func:`~shiny_mushroom.project.cache_root`, each a
file per cartridge: the player capture (:mod:`~shiny_mushroom.emu.player_cache`),
the booted machine (:mod:`~shiny_mushroom.emu.boot_cache`) and the sprite
artwork (:mod:`~shiny_mushroom.emu.art_cache`). A build makes a new cartridge
every time, so each is a directory that would grow by a file per build without
:func:`prune`.

Standard library only and core-free: the player capture is read in the editor's
process, the other two in the worker's.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import time
from collections.abc import Mapping
from contextlib import suppress
from enum import Enum
from pathlib import Path

#: How many bytes a key and a body digest each are.
DIGEST = hashlib.sha256().digest_size


def library_digest(library: Path) -> str:
    """What names a core library in every cache key: its bytes' digest."""
    return hashlib.sha256(library.read_bytes()).hexdigest()[:32]


#: The modules a worker's cached answers are made by, outside
#: ``shiny_mushroom.emu`` itself: where a base keeps everything, the title
#: screen's game modes among it.
CODE_MODULES = ("shiny_mushroom.addresses",)


def code_digest() -> bytes:
    """What names the code that made a cached answer, for :func:`cartridge_key`.

    From a checkout, the source of every loaded module of
    ``shiny_mushroom.emu`` and of :data:`CODE_MODULES`, read through each
    module's own loader -- so a change to how the boot stops, what the probe
    does or what a file holds is another key without anybody raising a
    number. Frozen, there is no source to read: the executable's own bytes,
    which carry the archive every module's code is in. Called once a worker
    has imported its session, so the set read is the one that runs.
    """
    digest = hashlib.sha256()
    if getattr(sys, "frozen", False):
        digest.update(Path(sys.executable).read_bytes())
        return digest.digest()
    names = sorted(
        name
        for name in list(sys.modules)
        if name.startswith("shiny_mushroom.emu.") or name in CODE_MODULES
    )
    for name in names:
        spec = sys.modules[name].__spec__
        assert spec is not None and spec.origin is not None, name
        source = spec.loader.get_data(spec.origin)  # type: ignore[union-attr]
        for part in (name.encode(), source):
            digest.update(len(part).to_bytes(4, "little"))
            digest.update(part)
    return digest.digest()


def cartridge_key(
    kind: bytes,
    code: bytes,
    image: bytes,
    core: str,
    config: bytes,
    opened: Mapping[str, object],
) -> bytes:
    """The key a worker's cache is filed under: everything the machine it
    booted is a function of, and the code that made the answer.

    - ``kind``: which cache.
    - ``code``: :func:`code_digest`, so a change to the code that boots,
      probes or writes the file is another key.
    - ``image``: the cartridge as the core mapped it -- after a copier header
      is stripped and any patch the core applies on its own -- rather than
      the file, because that is what runs.
    - ``core``: :func:`library_digest`, since a state or a capture is what one
      build of the emulator made of the cartridge.
    - ``config``: the bytes of the ``SnesConfig`` pushed before the load --
      the power-on memory, the controller ports, every field -- so a change
      to any of them is another key rather than a judgement about which can
      matter.
    - ``opened``: the rest of what the worker was opened with -- base,
      target, the build's role addresses and counts, its features -- which
      decide where the session reads the game mode and everything else.
    """
    digest = hashlib.sha256()
    for part in (
        kind,
        code,
        hashlib.sha256(image).digest(),
        core.encode(),
        hashlib.sha256(config).digest(),
        json.dumps(opened, sort_keys=True).encode(),
    ):
        digest.update(len(part).to_bytes(4, "little"))
        digest.update(part)
    return digest.digest()


def write_whole(path: Path, data: bytes) -> None:
    """Put ``data`` at ``path`` whole or not at all.

    Written to a file of this process's own beside it and renamed over it, so
    neither a reader nor a second writer -- another editor over the same
    cartridge -- ever sees part of one. The scratch name does not end in the
    cache's suffix, so :func:`prune` never counts or deletes one in flight.
    Raises the ``OSError`` that stopped it; nothing is left behind.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, scratch = tempfile.mkstemp(
        dir=path.parent, prefix=f".{path.name}.", suffix=".tmp"
    )
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(data)
        os.replace(scratch, path)
    except BaseException:
        with suppress(OSError):
            os.unlink(scratch)
        raise


def touch(path: Path) -> None:
    """Mark ``path`` used, so :func:`prune` drops the cartridge nobody has
    opened for longest rather than the one written longest ago."""
    with suppress(OSError):
        os.utime(path)


#: How old a scratch file of :func:`write_whole` has to be before
#: :func:`prune` takes it for one a killed process left: far past any write,
#: which is a few hundred KB.
SCRATCH_AGE = 60 * 60


def prune(root: Path, suffix: str, keep: int) -> None:
    """Keep the ``keep`` most recently used ``*suffix`` files in ``root``, and
    remove the scratch files of writes that never finished.

    A file that cannot be stat'ed or removed -- another process's, gone or
    held -- is passed over rather than ending the pass.
    """

    def used(path: Path) -> float | None:
        try:
            return path.stat().st_mtime
        except OSError:
            return None

    try:
        held = [(used(path), path) for path in root.glob(f"*{suffix}")]
        scratch = [(used(path), path) for path in root.glob(".*.tmp")]
    except OSError:
        return
    held = sorted((when, path) for when, path in held if when is not None)
    stale = time.time() - SCRATCH_AGE
    doomed = [path for _when, path in held[:-keep]] + [
        path for when, path in scratch if when is not None and when < stale
    ]
    for path in doomed:
        with suppress(OSError):
            path.unlink(missing_ok=True)


class Miss(Enum):
    """Why :func:`read_keyed` gave no body."""

    MISSING = "there is no file"
    #: Not this format or version, cut short, or changed since it was written.
    DAMAGED = "the file is damaged"
    #: Whole, and made under another key.
    OTHER_KEY = "the file was made under another key"


def read_keyed(path: Path, magic: bytes, key: bytes) -> tuple[bytes | None, str]:
    """The body of the file at ``path`` when it is whole, starts with
    ``magic`` and was made under ``key``; else ``None`` and why, in words.

    The format is ``magic``, the key, the body's digest, the body. The digest
    is what tells a file cut short or changed on disk from a good one before
    anything acts on it.
    """
    try:
        held = path.read_bytes()
    except FileNotFoundError:
        return None, Miss.MISSING.value
    except OSError as error:
        return None, f"the file could not be read ({error})"
    start = len(magic)
    made_under = held[start : start + DIGEST]
    digest = held[start + DIGEST : start + 2 * DIGEST]
    body = held[start + 2 * DIGEST :]
    if (
        not held.startswith(magic)
        or not body
        or hashlib.sha256(body).digest() != digest
    ):
        return None, Miss.DAMAGED.value
    if made_under != key:
        return None, Miss.OTHER_KEY.value
    return body, ""


def write_keyed(path: Path, magic: bytes, key: bytes, body: bytes) -> None:
    """Write ``body`` under ``key`` in :func:`read_keyed`'s format, whole or
    not at all. Raises the ``OSError`` that stopped it."""
    write_whole(path, magic + key + hashlib.sha256(body).digest() + body)


__all__ = [
    "DIGEST",
    "Miss",
    "CODE_MODULES",
    "SCRATCH_AGE",
    "cartridge_key",
    "code_digest",
    "library_digest",
    "prune",
    "read_keyed",
    "touch",
    "write_keyed",
    "write_whole",
]
