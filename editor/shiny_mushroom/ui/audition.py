"""Hearing a song off the UI thread.

The third :class:`~shiny_mushroom.ui.emulator.SupervisorHost`, out of the same
arrangement as the loader's and the play session's and for the same reason:
:class:`~shiny_mushroom.emu.supervisor.AuditionSupervisor` blocks, and its
first call -- starting a worker, building a core and opening a sound device --
is a second or more that would freeze the Audio window on the first Preview.

What is different is how little there is. Two requests, play and stop, each a
queued call answered by a signal; no pump, because a song plays itself once the
core is at console speed and nothing needs collecting from it. The window keeps
one of these for as long as the Audio window is open and shuts it with it --
:mod:`shiny_mushroom.ui.window.project_windows` is where that is decided.
"""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import Signal, Slot

from shiny_mushroom.emu.supervisor import AuditionSupervisor
from shiny_mushroom.ui.emulator import SupervisorHost

_log = logging.getLogger(__name__)


class AuditionPlayer(SupervisorHost):
    """One sound-only worker, on one thread, playing what it is handed."""

    #: A file is playing. Carries the title it was asked for under, for the
    #: status line.
    playing = Signal(str)

    #: Whatever was playing has been stopped.
    stopped = Signal()

    #: Something went wrong and the player is over: the worker crashed twice
    #: on one file, or a file could not be opened. The owner drops the player,
    #: and the next Preview builds a fresh one.
    failed = Signal(str)

    _play_requested = Signal(object, str)
    _stop_requested = Signal()

    def __init__(self, *, audio: bool = True) -> None:
        super().__init__(AuditionSupervisor(audio=audio), "shiny-mushroom-audition")
        #: Whether anything has been played on this worker: a stop before
        #: that would start a worker only to tell it there is nothing to stop.
        self._played = False
        self._play_requested.connect(self._play)
        self._stop_requested.connect(self._stop)
        self._start()

    def play(self, path: Path, title: str) -> None:
        """Play ``path``, replacing whatever is playing. Returns at once; the
        reply is :attr:`playing` or :attr:`failed`."""
        self._play_requested.emit(Path(path), title)

    def stop(self) -> None:
        """Silence. Returns at once; the reply is :attr:`stopped`."""
        self._stop_requested.emit()

    @Slot(object, str)
    def _play(self, path: Path, title: str) -> None:
        try:
            self._supervisor.play(path)
        except Exception as error:  # noqa: BLE001 - a thread boundary reports everything
            self.failed.emit(str(error))
            return
        self._played = True
        self.playing.emit(title)

    @Slot()
    def _stop(self) -> None:
        if not self._played:
            self.stopped.emit()
            return
        try:
            self._supervisor.stop()
        except Exception as error:  # noqa: BLE001 - a thread boundary reports everything
            self.failed.emit(str(error))
            return
        self.stopped.emit()
