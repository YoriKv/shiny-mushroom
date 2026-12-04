"""Each level's view -- its zoom and the picture pixel in the middle -- kept
across sessions, per project, in the preference store.

A view is the person's, not the project's: two people on one project look at
different corners of it, and a project folder under version control would
carry every scroll as a change. So it lives beside the other per-person state
(:mod:`shiny_mushroom.ui.settings`), keyed by what is open -- the project's
folder, or a cartridge opened without one -- under ``level-views/<owner>/<level>``.
The owner is a hash of the path, because a path is not a key the store can
nest under on every platform.

**Bounded.** A project has at most 512 levels, so one owner's group is at most
512 short strings. Across owners, the :data:`OWNERS_KEPT` used last are kept
and the rest are removed whole, so opening a hundred cartridges over a year
leaves no more than that many groups behind.

What a level opens at when nothing is remembered is :func:`framing`: zoomed out
until the whole level fits the view, centred on it.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path

from shiny_mushroom.ui.canvas import (
    ZOOM_LEVELS,
    as_percent,
    from_percent,
    zoom_level_after,
)
from shiny_mushroom.ui.device_pixels import Magnification
from shiny_mushroom.ui.settings import load_str_setting, save_str_setting, settings

__all__ = [
    "GROUP",
    "OWNERS_KEPT",
    "View",
    "clamped",
    "framing",
    "load_view",
    "owner_of",
    "save_view",
]

#: The preference group every remembered view is under.
GROUP = "level-views"

#: The owners, most recently used first, joined by commas.
OWNERS_KEY = f"{GROUP}/owners"

#: How many projects' (or cartridges') views are kept.
OWNERS_KEPT = 16


@dataclass(frozen=True)
class View:
    """A zoom off the ladder, and the picture pixel in the middle of the view."""

    zoom: float
    x: int
    y: int

    def text(self) -> str:
        """As stored: the zoom in percent, then the pixel, joined by commas."""
        return f"{as_percent(self.zoom)},{self.x},{self.y}"

    @classmethod
    def parse(cls, text: str) -> View | None:
        """A stored view, or ``None`` for text that is not one -- a hand-edited
        config falls back to the level's framing rather than failing."""
        try:
            percent, x, y = (int(part) for part in text.split(","))
        except ValueError:
            return None
        return cls(from_percent(percent), x, y)


def owner_of(path: Path) -> str:
    """The key ``path``'s views are kept under: a project's folder, or a
    cartridge opened without one."""
    spelled = os.path.normcase(str(path.resolve()))
    return hashlib.sha1(spelled.encode("utf-8")).hexdigest()[:16].upper()


def _key(owner: str, level: int) -> str:
    return f"{GROUP}/{owner}/{level:03X}"


def load_view(owner: str, level: int) -> View | None:
    """``level``'s remembered view under ``owner``, or ``None``."""
    return View.parse(load_str_setting(_key(owner, level)))


def save_view(owner: str, level: int, view: View) -> None:
    """Remember ``view`` for ``level`` under ``owner``, and make ``owner`` the
    most recently used, dropping the groups past :data:`OWNERS_KEPT`."""
    save_str_setting(_key(owner, level), view.text())
    owners = [found for found in load_str_setting(OWNERS_KEY).split(",") if found]
    if owners[:1] == [owner]:
        return
    owners = [owner, *(found for found in owners if found != owner)]
    store = settings()
    for dropped in owners[OWNERS_KEPT:]:
        store.remove(f"{GROUP}/{dropped}")
    save_str_setting(OWNERS_KEY, ",".join(owners[:OWNERS_KEPT]))


def clamped(view: View, width: int, height: int) -> View:
    """``view`` for a picture ``width`` by ``height`` pixels: the zoom snapped
    onto the ladder, the middle inside the picture. A level whose dimensions
    shrank since the view was kept opens on its nearest edge."""
    return View(
        zoom_level_after(view.zoom),
        max(0, min(view.x, width - 1)),
        max(0, min(view.y, height - 1)),
    )


def framing(
    width: int,
    height: int,
    room: tuple[int, int],
    ceiling: float,
    start: tuple[int, int],
    ratio: float = 1.0,
) -> View:
    """The view a level never looked at opens at.

    The zoom is the largest step of the ladder, no higher than ``ceiling``, at
    which the whole ``width`` by ``height`` picture fits ``room`` (the
    viewport, in logical pixels) as it is drawn on a screen of ``ratio``
    (:class:`~shiny_mushroom.ui.device_pixels.Magnification`); the smallest
    step where none does. The middle is the picture's, except along an axis
    that still overflows, where it is ``start`` -- the player's spawn -- so a
    level too long to show whole opens where it is entered rather than halfway
    along it.
    """

    def fit(zoom: float) -> tuple[bool, bool]:
        drawn = Magnification.of(zoom, ratio).logical
        return width * drawn <= room[0], height * drawn <= room[1]

    zoom = max(
        (step for step in ZOOM_LEVELS if step <= ceiling and all(fit(step))),
        default=ZOOM_LEVELS[0],
    )
    across, down = fit(zoom)
    x = width // 2 if across else start[0]
    y = height // 2 if down else start[1]
    return clamped(View(zoom, x, y), width, height)
