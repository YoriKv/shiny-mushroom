"""Hearing a song: an ``.spc`` played by the core's own sound chip.

The third thing a worker can be. A render worker reads a cartridge and a play
worker runs one; this opens **no cartridge at all**. What it is handed, one at
a time, is an ``.spc`` -- the sound chip's whole state, which is what an
audition composes and what AddmusicK writes beside every song it compiles --
and Mesen opens one of those as a console of its own: the SPC700 resumes from
the file's registers over the file's ARAM, the main CPU is halted behind a stub
cartridge, and the sound device plays what the DSP mixes.

**Why a worker of its own.** A core is built for sound at construction and
there is one core per process (:class:`~shiny_mushroom.emu.core.MesenCore`),
so the loader's core cannot play anything and the play session's core is busy
being a game. This one is built for sound alone -- no renderer, no pad -- and
costs a process and a sound device for as long as the Audio window is open.

**Why the core, and not the emulator in File > Settings.** The previous shape
of this handed the file to whatever program the person had named, which meant
a preview needed one named, launched a window they then had to close, and was
silent about an emulator that could not read ``.spc`` files at all. The core
is already here, plays the format natively, and can be stopped.

Two things the session has to say to the core, and the reason for each:

- **The music player must hold its track.** Given an ``.spc``, Mesen builds a
  playlist of every one in its folder and moves along it on its own -- after a
  track length or three seconds of silence. An audition folder holds every
  song and effect heard so far, and an effect *is* a second of sound and then
  silence, so both are turned off: :meth:`~shiny_mushroom.emu.core.AudioConfig.player`.
- **The clock that says it is running is the sound chip's.** Every wait in
  the core reads the main CPU's cycle counter, and in this console that CPU
  executes ``STP`` at once and never moves. So the resume is confirmed on the
  SPC700's counter instead -- :meth:`~shiny_mushroom.emu.core.MesenCore.spc_cycles`
  -- which is what stops a swallowed resume from reading as a song that
  happens to be silent.

And one thing it must **not** do, which every other session does: run the
load flat out. The core executes from the moment the file is open, so a load
that switches the limiter on and off again around a debugger initialisation
plays seconds of console time in the gap -- a sound effect entirely, the
first bars of a song. The load is paced instead
(:meth:`~shiny_mushroom.emu.core.MesenCore.load_rom`). Nor is the volume any
help here: given an ``.spc``, Mesen takes its master volume from its music
player's own config rather than from ``AudioConfig``, so a core turned down
for the load would play at full volume regardless.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from shiny_mushroom.emu.core import MesenCore


@dataclass
class AuditionSession:
    """One sound-only core, handed ``.spc`` files to play one after another."""

    core: MesenCore

    #: The file playing, or ``None`` before the first and after a stop.
    playing: Path | None = field(default=None, init=False)

    def play(self, path: Path) -> None:
        """Open ``path`` and let it sound, replacing whatever was playing.

        Paced from the first frame -- see the module docstring for why the
        load is not run flat out -- and then the resume is confirmed on the
        sound chip's own clock, for why not the CPU's.
        """
        path = Path(path)
        if not path.is_file():
            raise FileNotFoundError(f"{path} is not there to play")
        self.playing = None
        self.core.load_rom(path, paced=True)
        self.core.start(clock=self.core.spc_cycles)
        self.playing = path

    def stop(self) -> None:
        """Silence, with the file still open: the next play replaces it.

        A pause is the whole of it: Mesen stops the sound device on the way
        into one, so nothing loops out of the last buffer. Nothing to do when
        nothing has played -- there is no machine to pause.
        """
        if self.playing is None:
            return
        self.core.pause()
        self.playing = None

    def status(self) -> dict[str, object]:
        """What is playing, and how far the sound chip has run.

        ``cycles`` is the SPC700's own counter, which a test reads twice to
        see that a song is actually being played rather than merely loaded.
        """
        return {
            "playing": str(self.playing) if self.playing is not None else None,
            "cycles": self.core.spc_cycles() if self.playing is not None else 0,
        }
