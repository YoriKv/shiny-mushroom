"""Snapshot undo over an immutable document.

A :class:`History` is a stack of whole documents rather than a log of
reversible actions. Nothing here calls a method of what it holds -- only
identity is used -- so any immutable document whose operations return ``self``
for a no-op gets the same undo the day it exists: a
:class:`~shiny_mushroom.edit.Level`, the world map, a Map16 sheet, a palette,
a pixel editor's surface.

No Qt, no emulator, no window.
"""

from __future__ import annotations

from typing import NamedTuple

#: How deep the undo stack goes. Each entry is a whole document -- a level's two
#: record lists, which is tens of kilobytes for the largest level in the
#: cartridge -- so this is a bound on a session's memory rather than on anyone's
#: patience.
HISTORY_DEPTH = 200


def walked(back: bool, label: str) -> str:
    """What the status line says once a walk has crossed the step ``label``:
    "Undid Move Sprite", "Redid Paste Tiles" -- or a plain "Undo" / "Redo"
    for a step pushed without a name."""
    if not label:
        return "Undo" if back else "Redo"
    return f"{'Undid' if back else 'Redid'} {label}"


class _Step[T](NamedTuple):
    """One entry of either stack: the document on the far side of a step,
    what to restore beside it, and what the step is called."""

    document: T
    mark: object
    label: str


class History[T]:
    """Snapshot undo over an immutable document, a
    :class:`~shiny_mushroom.edit.Level` first among them.

    A stack of whole documents rather than a log of reversible actions, which is
    the right trade here for a reason that is about the *format* and not about
    convenience: an edit rewrites both streams, so what an "inverse action"
    would have to restore is the stream, and a stream is exactly what a snapshot
    already is. It also means a new kind of edit is undoable the day it is
    written, with nothing to remember to add.

    A level is a few kilobytes of records, so :data:`HISTORY_DEPTH` of them is
    small enough not to be worth being clever about.

    Nothing here calls a method of what it holds -- only identity is used -- so
    any immutable document whose operations return ``self`` for a no-op gets
    the same undo the day it exists. The world map is one.

    **A step may carry a mark beside its document**, opaque here: whatever the
    caller needs putting back when that document comes back. What a selection
    was is the reason it exists -- an undo that restores the tiles and leaves
    the ants where the edit left them has only half taken the edit back -- and
    it is *not* part of the document, because a selection is not something a
    save writes. Every push says what to restore with what it pushes: a commit
    for the document it leaves behind, an undo or a redo for the one it is
    stepping off. A step pushed without one restores nothing, which is how an
    edit whose selection needs no help stays as it was.

    **A step carries a label**: what the user did, in the editor's words --
    "Move Sprite", "Paint Tiles". It is named when the step is pushed and
    travels with it across every walk, so :attr:`undo_label` and
    :attr:`redo_label` always name the step the next walk would cross. A
    caller that pushes without one gets a step that reads as a plain "Undo".
    """

    def __init__(self, level: T) -> None:
        self._level = level
        #: What was loaded. Kept so the window can tell an edited level from an
        #: untouched one without walking the stack.
        self._baseline = level
        self._past: list[_Step[T]] = []
        self._future: list[_Step[T]] = []
        self._mark: object = None

    @property
    def level(self) -> T:
        """The document as it now stands."""
        return self._level

    @property
    def mark(self) -> object:
        """What the last :meth:`undo` or :meth:`redo` restored beside the
        document, or ``None`` for a step that carried no mark."""
        return self._mark

    @property
    def baseline(self) -> T:
        """The level as it was last loaded or saved -- what :attr:`edited` is
        measured against.

        Offered as well as the boolean because "has anything changed" is not
        always the question. Turning an edit into a cartridge patch needs to
        know *which part* changed: a header that has moved is five bytes at a
        known offset, and a stream that has moved may have to be relocated.
        """
        return self._baseline

    @property
    def edited(self) -> bool:
        """Whether anything has changed since the level was read."""
        return self._level is not self._baseline

    @property
    def can_undo(self) -> bool:
        return bool(self._past)

    @property
    def can_redo(self) -> bool:
        return bool(self._future)

    @property
    def undo_label(self) -> str:
        """What the next :meth:`undo` takes back, or ``""`` with nothing to
        undo or a step pushed without a name."""
        return self._past[-1].label if self._past else ""

    @property
    def redo_label(self) -> str:
        """What the next :meth:`redo` puts back, as :attr:`undo_label`."""
        return self._future[-1].label if self._future else ""

    def commit(self, level: T, mark: object = None, *, label: str = "") -> bool:
        """Make ``level`` the present, reporting whether anything changed.

        A level that is the one already held is **not** committed, and that is
        what keeps the stack honest: an operation returns ``self`` when it had
        nothing to do -- a drag that hit the edge of the level, a resize of
        something that has no size -- and an undo entry for each of those would
        mean pressing undo several times to take back one edit.

        ``mark`` is what an undo of this step puts back beside the level it
        goes back to -- the selection the edit was made from. ``label`` is
        what the step is called (:attr:`undo_label`).

        Anything new discards the redo branch, which is what every editor does
        and what anyone who has just typed over a redo expects.
        """
        if level is self._level:
            return False
        self._past.append(_Step(self._level, mark, label))
        del self._past[:-HISTORY_DEPTH]
        self._future.clear()
        self._level = level
        return True

    def note(self, mark: object, *, label: str = "") -> None:
        """A step that moves the document not at all and carries only a mark.

        What a floating selection dragged somewhere else is: nothing is written
        while the pixels are in the air, and yet the drag is an interaction an
        undo has to take back, and a redo has to put the pixels up again. The
        step's document is the one already held, so :attr:`edited` does not
        move; only the mark does. Discards the redo branch, as any new step
        does, since what came after was made from somewhere else. ``label``
        is what the step is called, as for :meth:`commit`.
        """
        self._past.append(_Step(self._level, mark, label))
        del self._past[:-HISTORY_DEPTH]
        self._future.clear()

    def saved(self) -> None:
        """Take the level as it stands to be the saved one.

        What :attr:`edited` is measured against moves; **the stack does not**.
        Saving is not an edit and not a barrier: undo has to keep working across
        one, because "save, then realise, then undo" is an ordinary sequence and
        an editor that answered it by having forgotten everything would be worse
        than one that never saved at all.

        Which also means :attr:`edited` can go back to true by *undoing* past the
        save, and that is correct: the level no longer matches what is on disk.
        """
        self._baseline = self._level

    def rebase(self, baseline: T) -> None:
        """Take ``baseline`` to be the saved document -- :meth:`saved` for a save
        that wrote only part of what stands, moving only that part's measure.

        The caller builds ``baseline`` from the old one with the written part
        replaced, so :attr:`edited` keeps answering for the part still owed.
        The stack is left alone, exactly as :meth:`saved` leaves it.
        """
        self._baseline = baseline

    def replace(self, level: T, mark: object = None) -> bool:
        """Swap the present for ``level`` without a step of its own.

        What a gesture still refining its **last** commit uses -- a floating
        paste dragged somewhere else -- so however far the refinement travels,
        one undo takes the whole journey back. The caller owns the claim that
        the present *is* its commit; this only keeps the stack honest about
        the two ways a refinement can degenerate:

        - Replacing with what is already held is nothing, exactly as
          :meth:`commit` treats it.
        - Replacing with what the last commit was **made from** collapses the
          step instead of keeping it: the edit has gone back to changing
          nothing, and an undo entry for nothing is the failure ``commit``
          refuses.

        The redo branch is left alone. A refinement can only follow its own
        commit, and that commit already cleared it.

        ``mark`` **overwrites** the step's own, because the refinement is where
        the step now stands: a paste dragged three blocks on comes back into
        hand where it last was, not where it first landed. A collapsed step
        takes its mark with it, having no document left to restore beside.

        The step **keeps its label**: a paste dragged somewhere better is
        still the paste.
        """
        if level is self._level:
            return False
        if self._past and self._past[-1].document is level:
            self._level = self._past.pop().document
        elif self._past:
            self._level = level
            self._past[-1] = self._past[-1]._replace(mark=mark)
        else:
            self._level = level
        return True

    def ahead(self, back: bool) -> object:
        """The mark the next :meth:`undo` (``back``) or :meth:`redo` would
        restore, without walking.

        What a caller that must act *around* a walk reads first: a step whose
        mark says it needs more than the document put back -- a Layer 2
        repoint, whose pointer lives in the project rather than in the
        document -- has to be recognised before the stack moves, or a failure
        to do that outside work would leave the stack already walked.
        """
        stack = self._past if back else self._future
        return stack[-1].mark if stack else None

    def undo(self, mark: object = None) -> bool:
        """Step back one edit, reporting whether there was one.

        ``mark`` is what a redo back to here restores -- the selection as it
        stands now, which the step being stepped off never got to say.
        """
        if not self._past:
            return False
        step = self._past.pop()
        self._future.append(_Step(self._level, mark, step.label))
        self._level, self._mark = step.document, step.mark
        return True

    def redo(self, mark: object = None) -> bool:
        """Step forward again, reporting whether there was anywhere to go.

        ``mark`` is what an undo back to here restores, as it is for
        :meth:`undo`.
        """
        if not self._future:
            return False
        step = self._future.pop()
        self._past.append(_Step(self._level, mark, step.label))
        self._level, self._mark = step.document, step.mark
        return True
