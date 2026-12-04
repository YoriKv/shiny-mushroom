"""The little English a status line and a panel heading need.

Every readout here counts something -- cells copied, rows added, bytes spare
-- and says the count with its noun. The plural is the one decision, made
once: no noun the editor counts pluralises irregularly, so an ``s`` is the
whole of it.

Qt-free and dependency-free, like everything outside :mod:`shiny_mushroom.ui`.
"""

from __future__ import annotations

from collections.abc import Sequence


def counted(count: int, noun: str) -> str:
    """``count`` of ``noun``, with the ``s`` where English wants one:
    ``1 cell``, ``2 cells``."""
    return f"{count} {noun}{'' if count == 1 else 's'}"


def search_needles(query: str) -> tuple[str, ...]:
    """The words of a search, lowered: what :func:`matches_search` wants.

    Every filter box in the editor reads its text through this and matches
    through that, so "koopa green" finds the same rows in the Create panel,
    the level picker, the Strings window and the Shortcuts guide.
    """
    return tuple(query.lower().split())


def matches_search(text: str, needles: Sequence[str]) -> bool:
    """Whether ``text`` contains every word of the search, in any order.

    Word-wise rather than one substring so "donut 2" finds
    "Level009_DonutPlains2_Main": a name puts the place, the number and which
    room it is in an order the reader has no reason to have memorised, and a
    literal-substring search makes them reproduce it.
    """
    lowered = text.lower()
    return all(needle in lowered for needle in needles)
