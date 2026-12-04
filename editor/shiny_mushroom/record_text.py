"""What is selected in a level, as plain text to paste into a bug report.

A line per thing: where it is -- the level, then the stream and the record's
index in it, or the screen -- then every row the properties panel shows for it,
label and value, through the same field list (:func:`~shiny_mushroom.fields.pairs`),
so the text and the panel cannot disagree. The parts are joined by
:data:`PARTS`, which no label or value contains, so a line splits back into
them and greps by any one of them.

A button (:class:`~shiny_mushroom.fields.Action`) is a row of the panel and not
a fact about the record, and is left out.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

from shiny_mushroom.edit import Level
from shiny_mushroom.fields import Action, Field, pairs
from shiny_mushroom.hexnum import hexnum

__all__ = ["PARTS", "described", "stream_names"]

#: Between the parts of a line.
PARTS = " | "


def stream_names(document: Level) -> dict[int, str]:
    """Which of the level's three streams holds each record, by uid -- built
    once for a whole selection rather than searched per record."""
    named = {found.uid: "Layer 1 objects" for found in document.objects}
    named.update((found.uid, "Sprites") for found in document.sprites)
    named.update((found.uid, "Layer 2 objects") for found in document.layer2_objects)
    return named


def described(
    level: int, where: Sequence[str], fields: Iterable[Field], record: Any
) -> str:
    """One line: ``level``, the parts of ``where``, then ``fields`` as the
    panel reads them off ``record``."""
    shown = [found for found in fields if not isinstance(found.kind, Action)]
    return PARTS.join(
        [
            f"level {hexnum(level, 3)}",
            *where,
            *(f"{label}: {value}" for label, value in pairs(shown, record)),
        ]
    )
