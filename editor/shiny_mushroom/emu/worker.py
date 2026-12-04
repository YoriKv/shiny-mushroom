"""The child process that owns the emulator core.

This is the only module in the editor that opens the emulator core, and it runs
nowhere near the Qt event loop. If Mesen segfaults -- a bad ROM, an ABI drift, a
genuine bug -- this process dies and
:class:`shiny_mushroom.emu.supervisor.EmulatorSupervisor` notices and restarts it.
The editor sees an exception on one call instead of losing the application and
whatever the user had open.

Two details make that isolation actually hold:

**stdout is claimed before anything else runs.** The protocol uses the process's
own stdout, and native libraries write to file descriptor 1 whenever they feel
like it -- one stray ``printf`` in the middle of a frame would desynchronise the
stream and look like corruption. So fd 1 is duplicated to a private descriptor
for our exclusive use and then pointed at stderr, where anything the core prints
is merely visible rather than damaging.

**Everything is done at the file-descriptor level.** A ``--windowed`` PyInstaller
build on Windows has no console, and ``sys.stdout`` there can be ``None``; the
descriptors the parent supplied still exist.
"""

from __future__ import annotations

import base64
import faulthandler
import io
import logging
import os
import queue
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any, BinaryIO

from shiny_mushroom import configure_logging, level_snapshot, overworld_snapshot
from shiny_mushroom import worker_protocol as protocol
from shiny_mushroom.brk import BrkRaised, BrkReport
from shiny_mushroom.worker_protocol import (
    MODE_AUDITION,
    MODE_PLAY,
    MODE_RENDER,
    WORKER_FLAG,
    decode_patches,
)

_log = logging.getLogger(__name__)

__all__ = ["WORKER_FLAG", "main"]


def _claim_stdout() -> io.BufferedWriter:
    """Take sole ownership of the protocol channel; send fd 1 to stderr."""
    private = os.dup(1)
    os.dup2(2, 1)
    return os.fdopen(private, "wb")


class _Session:
    """The worker's state: one core, one session, for the process's lifetime."""

    def __init__(self) -> None:
        self.core = None
        self.loader = None
        self.play = None
        self.audition = None
        self._state_dir: tempfile.TemporaryDirectory | None = None
        #: The core library's digest, read once at the open: the ``open``
        #: reply carries it and the caches' keys are made of it.
        self._core_digest = ""
        #: How the cartridge reached its title screen, for the ``open`` reply.
        self._boot = ""

    def open_rom(
        self,
        rom: Path | None,
        mode: str = MODE_RENDER,
        *,
        audio: bool = True,
        base_id: str | None = None,
        target_id: str | None = None,
        role_addresses: dict[str, int] | None = None,
        features: list[str] | None = None,
        role_counts: dict[str, int] | None = None,
        cache: Path | None = None,
    ) -> dict[str, Any]:
        # Imported here, not at module scope, so that a worker which is only
        # ever asked to report its unavailability does not need the library to
        # exist -- and so an import error arrives as a protocol reply rather
        # than a process that dies before saying anything.
        from shiny_mushroom.addresses import Addresses
        from shiny_mushroom.emu import art_cache, boot_cache, level_mask
        from shiny_mushroom.emu.audition import AuditionSession
        from shiny_mushroom.emu.core import MesenCore
        from shiny_mushroom.emu.disk_cache import code_digest, library_digest
        from shiny_mushroom.emu.play import PlaySession
        from shiny_mushroom.emu.smw import SmwLevelLoader
        from shiny_mushroom.memtype import MemoryType

        if self.core is not None:
            raise RuntimeError("this worker already has a ROM open")
        if mode not in (MODE_RENDER, MODE_PLAY, MODE_AUDITION):
            raise RuntimeError(f"unknown worker mode {mode!r}")
        if mode == MODE_AUDITION:
            # No cartridge, no addresses and no savestates: the files this
            # worker plays arrive with each request, and a sound-only core is
            # the whole of what it holds -- see :mod:`shiny_mushroom.emu.audition`.
            self.core = MesenCore(audio=audio, single_track=True)
            self._core_digest = library_digest(self.core.library)
            self.audition = AuditionSession(core=self.core)
            return self._opened(mode)
        if rom is None:
            raise RuntimeError(f"a {mode} worker needs a cartridge to open")

        # Resolved before the core is built, so a base this build does not have
        # -- or a feature it does not declare -- is refused while the process
        # still has nothing open, rather than after a ROM is loaded, where the
        # failure reads as a bad cartridge. The overrides are the project
        # build's own per-role answers and the features what that build put in
        # the cartridge: between them, what keeps a patched ROM readable.
        #
        # The cartridge's *size* is the third such fact, and the one nobody
        # has to send: it is the length of the file about to be opened, so it
        # is read off that rather than threaded down the protocol beside the
        # other two -- and a ROM opened by hand is answered as exactly as a
        # project's own build.
        addresses = Addresses.for_rom(
            Path(rom), base_id, target_id, role_addresses, features or (), role_counts
        )
        playing = mode == MODE_PLAY
        self.core = MesenCore(
            video=playing,
            audio=playing and audio,
        )
        if playing:
            # Before the ROM: the console builds its control devices from the
            # settings as it is constructed, which is what LoadRom does.
            self.core.attach_controller()
        self.core.load_rom(rom)
        self._core_digest = library_digest(self.core.library)
        self._state_dir = tempfile.TemporaryDirectory(prefix="shiny_mushroom-states-")
        state_dir = Path(self._state_dir.name)

        keys: dict[bytes, bytes] = {}
        contexts = None
        if cache is not None:
            opened = {
                "base": base_id,
                "target": target_id,
                "addresses": role_addresses,
                "features": features,
                "counts": role_counts,
            }
            code = code_digest()
            keys = {
                b"boot": cache_key(self.core, b"boot", code, self._core_digest, opened)
            }
            if not playing:
                # The boot is a function of every byte; the sprite art file
                # outlives a build that changed only levels -- see
                # :mod:`shiny_mushroom.emu.level_mask`.
                art_image, contexts = level_mask.art_image(
                    Path(rom), self.core.read_all(MemoryType.SNES_PRG_ROM), addresses
                )
                keys[b"sprite art"] = cache_key(
                    self.core,
                    b"sprite art",
                    code,
                    self._core_digest,
                    opened,
                    image=art_image,
                )
        boot = boot_cache.BootCache(cache, keys[b"boot"]) if cache is not None else None
        if playing:
            self.play = PlaySession(
                core=self.core,
                state_dir=state_dir,
                addresses=addresses,
                boot_cache=boot,
            )
            session = self.play
        else:
            self.loader = SmwLevelLoader(
                core=self.core,
                state_dir=state_dir,
                addresses=addresses,
                boot_cache=boot,
                art_file=(
                    art_cache.ArtCache(cache, keys[b"sprite art"])
                    if cache is not None
                    else None
                ),
                art_context=contexts,
            )
            self.loader.read_art_file()
            session = self.loader
        # Before the boot, so a cartridge that BRKs on its way to the title
        # screen is reported as that rather than as a cart that never booted.
        session.watch_for_brk()
        if playing:
            self.play.open()
        else:
            self.loader.prepare()
        self._boot = "restored" if session.boot_restored else "booted"
        return self._opened(mode)

    def _opened(self, mode: str) -> dict[str, Any]:
        """The ``open`` reply: the core's version, the digest of its library
        -- which names the core in the player capture's cache key -- and
        whether the cartridge was ``"booted"`` or ``"restored"`` from the
        boot cache."""
        return {
            "version": list(self.core.version),
            "core": self._core_digest,
            "mode": mode,
            "boot": self._boot,
        }

    # -- playing -----------------------------------------------------------

    def _playing(self):
        if self.play is None:
            raise RuntimeError("this worker is not a play session")
        return self.play

    def _rendering(self):
        if self.loader is None:
            raise RuntimeError("no ROM is open")
        return self.loader

    def _auditioning(self):
        if self.audition is None:
            raise RuntimeError("this worker is not an audition session")
        return self.audition

    # -- auditioning -------------------------------------------------------

    def play_file(self, path: Path) -> tuple[dict[str, Any], list[bytes]]:
        """Play one ``.spc``, replacing whatever was playing."""
        self._auditioning().play(path)
        return {}, []

    def stop_file(self) -> tuple[dict[str, Any], list[bytes]]:
        self._auditioning().stop()
        return {}, []

    def audition_status(self) -> tuple[dict[str, Any], list[bytes]]:
        return dict(self._auditioning().status()), []

    def enter_level(
        self, level: int, patches: dict[int, bytes], options: dict[str, Any]
    ) -> tuple[dict[str, Any], list[bytes]]:
        from shiny_mushroom.play_request import PlayerState, PlayOptions

        player = PlayerState(**options.get("player", {}))
        entry = self._playing().enter(
            level,
            patches or None,
            PlayOptions(
                player=player,
                entrance_room=bool(options.get("entrance_room", False)),
            ),
        )
        return {
            "level": entry.level,
            "duration": entry.duration,
            "reused": entry.reused,
            "game_mode": entry.game_mode,
        }, []

    def loadout(self, player: dict[str, Any]) -> tuple[dict[str, Any], list[bytes]]:
        from shiny_mushroom.play_request import PlayerState

        self._playing().apply_loadout(PlayerState(**player))
        return {}, []

    def enter_overworld(
        self, request: dict[str, Any]
    ) -> tuple[dict[str, Any], list[bytes]]:
        entry = self._playing().enter_overworld(
            int(request["submap"]),
            int(request["x"]),
            int(request["y"]),
            base64.b64decode(request["tile_settings"]),
            base64.b64decode(request["event_flags"]),
            decode_patches(request.get("patches", {})) or None,
        )
        return {
            "duration": entry.duration,
            "reused": entry.reused,
            "game_mode": entry.game_mode,
        }, []

    def enter_cartridge(self) -> tuple[dict[str, Any], list[bytes]]:
        """Run the cartridge itself, from its title screen and with no edits."""
        entry = self._playing().enter_cartridge()
        return {"duration": entry.duration, "game_mode": entry.game_mode}, []

    def brk_note(self) -> dict[str, Any]:
        """``{"brks": [...]}`` for whatever the session kept, or nothing."""
        session = self.play or self.loader
        reports = session.taken_brks() if session is not None else []
        return {"brks": [report.as_dict() for report in reports]} if reports else {}

    def carry_on_past_brk(self) -> tuple[dict[str, Any], list[bytes]]:
        """Execute the ``BRK`` the run is stopped at and let it carry on."""
        self._playing().carry_on_past_brk()
        return {}, []

    def beat_level(self, secret: bool) -> tuple[dict[str, Any], list[bytes]]:
        return dict(self._playing().complete_level(secret)), []

    def peek(self, offset: int, length: int) -> tuple[dict[str, Any], list[bytes]]:
        """A work-RAM window, for tests that assert on the machine's state."""
        from shiny_mushroom.addresses import RamView

        session = self._playing()
        return {}, [RamView(session.core, session.addresses).slice(offset, length)]

    def slots(self, table: int) -> tuple[dict[str, Any], list[bytes]]:
        """Every sprite slot of one table, for tests that assert on them.

        Separate from :meth:`peek` because :meth:`peek` names bytes by their
        vanilla work-RAM offset and slots 12-21 do not have one -- they exist
        only on a base with More Sprites. See
        :meth:`shiny_mushroom.addresses.RamView.slots`.
        """
        from shiny_mushroom.addresses import RamView

        session = self._playing()
        return {}, [RamView(session.core, session.addresses).slots(table)]

    def hold_buttons(self, buttons: int) -> None:
        """Hold exactly ``buttons`` from now on. **Runs on the reading thread.**

        The one request served off the reading thread rather than queued
        behind the pump: a pump is a reply held open for up to a frame, and a
        press that queued behind it would land a frame late -- two, on a
        still screen. Applied as it is read instead, so a press is on the
        emulated pad within a pipe write of being made. Before a play session
        exists there is no pad to hold, and the press is dropped.
        """
        if self.play is not None:
            self.play.set_buttons(buttons)

    def pump(
        self, buttons: int | None, seen: int, paused: bool | None
    ) -> tuple[dict[str, Any], list[bytes]]:
        """One turn of the play loop: pause state in, the next picture out.

        Everything the window needs per frame in one round trip, because the
        alternative is three, and this one runs sixty times a second. A long
        poll: the reply is **held until the next frame** (or the wait's
        timeout), so frames cross the pipe at the emulator's own cadence --
        see :meth:`~shiny_mushroom.emu.play.PlaySession.await_frame`.

        ``buttons`` may still ride a pump, for a caller that drives the pad
        and the picture from one loop; the window does not, because a press
        it made would wait for the reply in flight -- see :meth:`hold_buttons`.
        """
        session = self._playing()
        if paused is not None:
            session.set_paused(paused)
        if buttons is not None:
            session.set_buttons(buttons)
        frame = session.await_frame(seen)
        header = {
            "sequence": frame.sequence if frame else seen,
            "presented": session.presented,
            "paused": session.paused,
            "game_mode": session.game_mode(),
        }
        # A run stopped at a BRK draws no frames, so the pump is the one thing
        # still crossing the pipe and the only place the window can be told.
        # Carried on every pump while the machine is stopped, because the
        # window may have been closed and reopened over the same session.
        report = session.brk()
        if report is not None:
            header["brk"] = report.as_dict()
        if frame is None:
            return header, []
        header["width"] = frame.width
        header["height"] = frame.height
        return header, [frame.pixels]

    # -- rendering ---------------------------------------------------------

    def load_level(
        self, level: int, patches: dict[int, bytes], footprints: bool = False
    ) -> tuple[dict[str, Any], list[bytes]]:
        snapshot = self._rendering().load(level, patches or None, footprints=footprints)
        return level_snapshot.to_wire(snapshot)

    def load_overworld(
        self, palettes: bool = True, patches: dict[int, bytes] | None = None
    ) -> tuple[dict[str, Any], list[bytes]]:
        snapshot = self._rendering().load_overworld(
            palettes=palettes, patches=patches or None
        )
        return overworld_snapshot.to_wire(snapshot)

    def replayed_overworld(self) -> tuple[dict[str, Any], list[bytes]]:
        tiles, layer2 = self._rendering().probe_replayed_overworld()
        return {}, [tiles, layer2]

    def player_art(self) -> tuple[dict[str, Any], list[bytes]]:
        """What the player looks like, for a marker at the level's start.

        Asked for after a level is loaded, because the probe needs one running
        -- and asked for once, because the answer does not vary with the level.
        """
        from shiny_mushroom.sprite_art import encode_tiles

        art = self._rendering().capture_player_art()
        header = {"tiles": encode_tiles(art.tiles)}
        # The memories from the moment of the capture, not the level's: the
        # player's tiles are DMA'd per frame and a level snapshot's VRAM was
        # taken before that happened.
        return header, [art.vram, art.cgram]

    def sprite_artwork(
        self, numbers: list[int], level: int, header: bytes
    ) -> tuple[dict[str, Any], list[bytes]]:
        """Capture artwork for sprite numbers the loaded level does not hold.

        What a catalogue preview needs. ``level`` and ``header`` come from the
        parent rather than being re-derived here, so the answers land in the
        same cache the level's own capture fills and neither side probes a
        number the other already has.

        Tiles only, and no memories: the caller is drawing these against the
        level's own VRAM and CGRAM, which it already has from the load.
        """
        from shiny_mushroom.sprite_art import encode_tiles

        art = self._rendering().artwork_for(numbers, level, header)
        return {
            "sprite_art": {
                str(number): encode_tiles(tiles) for number, tiles in art.items()
            }
        }, []

    def close(self) -> None:
        # The savestate directory goes whether or not the core lets go
        # cleanly: a release that raises is the process's last act either way,
        # and the directory is what would otherwise be left on disk.
        try:
            if self.core is not None:
                self.core.release()
                self.core = None
        finally:
            self.loader = None
            self.play = None
            self.audition = None
            if self._state_dir is not None:
                self._state_dir.cleanup()
                self._state_dir = None


def cache_key(
    core: Any,
    kind: bytes,
    code: bytes,
    library: str,
    opened: dict[str, Any],
    image: bytes | None = None,
) -> bytes:
    """The key ``kind`` of cache is filed under for the cartridge ``core`` has
    open -- :func:`~shiny_mushroom.emu.disk_cache.cartridge_key` over what the
    core holds.

    The image and the configuration are read **off the core**, not the file
    and not the defaults: the image as mapped is what runs, and the
    configuration is the one this load pushed. ``opened`` is everything the
    worker was opened with besides the ROM -- base, target, the build's role
    addresses and counts, its features. ``image`` stands for the core's image
    where given: the sprite art file's level-masked digest
    (:func:`~shiny_mushroom.emu.level_mask.art_image`).
    """
    from shiny_mushroom.emu.disk_cache import cartridge_key
    from shiny_mushroom.memtype import MemoryType

    assert core.config is not None
    return cartridge_key(
        kind,
        code,
        core.read_all(MemoryType.SNES_PRG_ROM) if image is None else image,
        library,
        bytes(core.config),
        {**opened, "features": sorted(opened.get("features") or ())},
    )


def _dispatch(
    session: _Session, request: dict[str, Any]
) -> tuple[dict[str, Any], list[bytes]]:
    """Answer one request, turning a cartridge that stopped into a report.

    Every op crosses this line, so the translation from "the core stopped at a
    break" to "the cartridge raised exception ``$2A`` at ``$01A4C7``" is made
    once. What the core gathered while the machine was stopped is already a
    :class:`~shiny_mushroom.brk.BrkReport` -- the session built it -- so all
    that happens here is that it is put on an exception the reply knows how to
    carry.

    Recognised by what it carries rather than by its class, which is what keeps
    :mod:`shiny_mushroom.emu.core` out of this module's imports:
    :class:`~shiny_mushroom.emu.core.CoreBroke` is the only exception in the
    editor with a report for evidence.
    """
    try:
        return _serve(session, request)
    except Exception as exc:
        evidence = getattr(exc, "evidence", None)
        if isinstance(evidence, BrkReport):
            raise BrkRaised(evidence) from exc
        raise


def _serve(
    session: _Session, request: dict[str, Any]
) -> tuple[dict[str, Any], list[bytes]]:
    op = request.get("op")
    if op == "ping":
        return {"pong": True}, []
    if op == "open":
        return session.open_rom(
            Path(request["rom"]) if request.get("rom") else None,
            request.get("mode", MODE_RENDER),
            audio=bool(request.get("audio", True)),
            base_id=request.get("base"),
            target_id=request.get("target"),
            role_addresses=request.get("addresses"),
            features=request.get("features"),
            role_counts=request.get("counts"),
            cache=Path(request["cache"]) if request.get("cache") else None,
        ), []
    if op == "load":
        return session.load_level(
            int(request["level"]),
            decode_patches(request.get("patches", {})),
            bool(request.get("footprints", False)),
        )
    if op == "overworld":
        return session.load_overworld(
            bool(request.get("palettes", True)),
            decode_patches(request.get("patches", {})),
        )
    if op == "overworld_replay":
        return session.replayed_overworld()
    if op == "player_art":
        return session.player_art()
    if op == "sprite_art":
        return session.sprite_artwork(
            [int(number) for number in request["numbers"]],
            int(request["level"]),
            base64.b64decode(request["header"]),
        )
    if op == "enter":
        return session.enter_level(
            int(request["level"]),
            decode_patches(request.get("patches", {})),
            request.get("options", {}),
        )
    if op == "enter_overworld":
        return session.enter_overworld(request)
    if op == "enter_cartridge":
        return session.enter_cartridge()
    if op == "carry_on_past_brk":
        return session.carry_on_past_brk()
    if op == "beat_level":
        return session.beat_level(bool(request.get("secret", False)))
    if op == "peek":
        return session.peek(int(request["offset"]), int(request["length"]))
    if op == "slots":
        return session.slots(int(request["table"]))
    if op == "loadout":
        return session.loadout(request.get("player", {}))
    if op == "pump":
        buttons = request.get("buttons")
        return session.pump(
            None if buttons is None else int(buttons),
            int(request.get("seen", 0)),
            request.get("paused"),
        )
    if op == "play":
        return session.play_file(Path(request["path"]))
    if op == "stop":
        return session.stop_file()
    if op == "status":
        return session.audition_status()
    raise RuntimeError(f"unknown request {op!r}")


#: The one request that is not answered: ``{"op": "buttons", "buttons": n}``
#: is applied by the reading thread the moment it is read and never reaches
#: the serving loop, so nothing is written back for it and the request after
#: it still gets the next reply. See :meth:`_Session.hold_buttons`.
BUTTONS_OP = "buttons"


def _read_requests(
    stdin: BinaryIO, session: _Session, inbox: queue.SimpleQueue
) -> None:
    """Read the pipe until it closes, handing every request on but one.

    The serving thread is inside a pump for most of a run -- a reply held
    open until the next frame -- so it cannot also be the one that notices a
    press. This thread does nothing but read: a buttons request is applied
    here and dropped, everything else is queued for the serving thread in
    the order it arrived, and the end of the stream is queued as ``None``.
    """
    while True:
        try:
            request, _ = protocol.read_message(stdin)
        except protocol.ProtocolError:
            inbox.put(None)  # the parent went away; that is a normal shutdown
            return
        if request.get("op") == BUTTONS_OP:
            try:
                session.hold_buttons(int(request.get("buttons", 0)))
            except Exception:  # noqa: BLE001 - a press is not worth a dead worker
                _log.debug("a buttons request could not be applied", exc_info=True)
            continue
        inbox.put(request)


def main() -> int:
    """Serve requests until the parent closes the pipe."""
    out = _claim_stdout()
    stdin = os.fdopen(os.dup(0), "rb")

    # A native crash otherwise leaves nothing but a return code. This puts the
    # C-level stack on stderr, which the supervisor captures and attaches to the
    # error it raises.
    faulthandler.enable(file=sys.stderr)

    # The loader logs from *this* process, so the handler has to be installed
    # here too -- the parent's does the child no good across a pipe. Stdout is
    # the protocol channel and claimed above, so this goes to stderr, which the
    # supervisor already captures.
    configure_logging()

    session = _Session()
    inbox: queue.SimpleQueue = queue.SimpleQueue()
    threading.Thread(
        target=_read_requests,
        args=(stdin, session, inbox),
        daemon=True,
        name="emu-stdin",
    ).start()
    try:
        while True:
            request = inbox.get()
            if request is None:
                return 0
            try:
                header, blobs = _dispatch(session, request)
            except Exception as exc:  # noqa: BLE001 - the boundary reports everything
                reply: dict[str, Any] = {
                    "ok": False,
                    "error": f"{type(exc).__name__}: {exc}",
                }
                # A request that failed because the cartridge hit a BRK comes
                # with the whole report, so the editor can put the exception in
                # front of somebody instead of "the routine did not return".
                report = getattr(exc, "report", None)
                if isinstance(report, BrkReport):
                    reply["brk"] = report.as_dict()
                protocol.write_message(out, reply)
            else:
                # Every successful reply carries whatever BRKs the request met
                # and carried on past -- one custom sprite's exception does not
                # stop a level from loading, and the level's reply is where the
                # editor is listening.
                protocol.write_message(
                    out, {"ok": True, **header, **session.brk_note()}, blobs
                )
    finally:
        session.close()


if __name__ == "__main__":
    raise SystemExit(main())
