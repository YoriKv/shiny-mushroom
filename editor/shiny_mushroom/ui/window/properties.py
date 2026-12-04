"""What is held, put in front of the properties panel, and an edit taken back.

The selection is ids; this turns what they name into the rows the panel
(:mod:`shiny_mushroom.ui.properties`) shows -- one record's fields, or what a
group has in common -- and commits a field's new value as an edit of the
document.
"""

from __future__ import annotations

from collections.abc import Sequence

from shiny_mushroom.edit import Record, bounding_blocks
from shiny_mushroom.fields import Field
from shiny_mushroom.hexnum import hexnum
from shiny_mushroom.level_exits import (
    screen_fields,
    screen_heading,
)
from shiny_mushroom.objects import (
    OPEN_DESTINATION,
    LevelObject,
)
from shiny_mushroom.sprites import Sprite
from shiny_mushroom.words import counted

__all__ = ["SelectionProperties"]


class SelectionProperties:
    """:class:`~shiny_mushroom.ui.main_window.MainWindow`'s properties half."""

    def _held_noun(self, records: Sequence[Record] | None = None) -> str:
        """What an undo step calls ``records`` -- the held ones by default:
        "Sprite", "Objects", or "Records" for a mix of the two.

        Counted, because "Undo Move Sprite" over a group of six would promise
        less than the press takes back.
        """
        if records is None:
            records = [] if self._doc is None else self._doc.records(self._selection)
        sprites = sum(isinstance(record, Sprite) for record in records)
        if sprites and sprites < len(records):
            return "Records"
        noun = "Sprite" if sprites else "Object"
        return noun if len(records) == 1 else f"{noun}s"

    def _selected_fields(self) -> tuple[Record, list[Field]] | None:
        """The one held record and the fields it offers, if exactly one is held.

        An object needs the level's tileset to say what it is and a sprite does
        not, which is the whole of the difference between the two here: both
        hand back a record and a list of descriptors, and the panel has never
        known which kind of thing it is describing.
        """
        if self._doc is None:
            return None
        records = self._doc.records(self._selection)
        if len(records) != 1:
            return None
        thing = records[0]
        return thing, self._record_fields(thing)

    def _record_fields(self, record: Record) -> list[Field]:
        """The fields ``record`` offers, whichever kind it is."""
        assert self._doc is not None
        if isinstance(record, Sprite):
            return record.fields(self._doc.shape)
        return record.fields(self._doc.fg_bg_tileset, self._doc.shape)

    def _refresh_properties(self) -> None:
        """Put the held record's current values back into the panel's widgets.

        Called after an edit rather than after a selection change: the record
        is a different object every time -- every edit is a rewrite -- and the
        rows have to follow it without the panel being rebuilt under the
        keyboard. A selection that is no longer one record falls back to
        describing it from scratch.
        """
        screen = self._screen_record
        if screen is not None:
            # The rows change with the screen -- adding an exit swaps one set
            # for the other -- and the panel rebuilds itself when the keys no
            # longer match, so a refresh is all this has to say either way.
            self.properties.refresh(screen_fields(screen), screen)
            return
        found = self._selected_fields()
        if found is None:
            self._describe_selection()
            return
        record, fields = found
        self.properties.refresh(fields, record)

    def _commit_field(self, key: str, value: int) -> None:
        """Apply one committed property-panel field, wherever it belongs."""
        self._edit_surface().commit_field(key, value)

    def _commit_record_field(self, key: str, value: int) -> None:
        """Apply one committed property-panel field to whatever is held.

        A held **screen** takes the whole of the panel, so it takes the whole
        of this too -- see :meth:`commit_screen_field`, which is also where the
        Level Exits window's cells land.

        The panel says which field and what value; what that *means* is the
        field descriptor's, and where it lands is the document's. Nothing here
        knows what a column or a settings byte is, which is what lets a new
        property be one descriptor in :mod:`shiny_mushroom.objects` and nothing
        in this file.
        """
        if self._screen_selected is not None and not self._selection:
            self.commit_screen_field(self._screen_selected, key, value)
            return
        if key == OPEN_DESTINATION:
            # An Action, not a write: the button asks to leave for the level
            # the held exit names, and the document is not touched.
            self._open_selected_destination()
            return
        found = self._selected_fields()
        if self._doc is None or found is None:
            return
        record, fields = found
        for field in fields:
            if field.key != key:
                continue
            edited = field.applied(record, value)
            if edited is record:
                # The value is what it already was, or the field cannot be
                # written. Either way there is no edit, and pushing one would
                # put a step in the undo stack for tabbing through a box.
                self._refresh_properties()
                return
            if not self._commit(
                self._doc.replaced(record.uid, edited),
                label=f"Edit {self._held_noun([record])}",
            ):
                # Refused, or nothing changed once the streams were rewritten.
                # The widget is showing a value the record does not have, so
                # put the record's own back.
                self._refresh_properties()
            return

    def _describe_selection(self) -> None:
        """Put what is held into the properties panel.

        One record is described in full through its own fields, because that is
        what the panel is for. Several are counted instead: the fields of six
        objects laid end to end answer no question anyone asked, and what a
        group selection needs to say is how big it is and what is in it.
        """
        if self._doc is None:
            return
        screen = self._screen_record
        if screen is not None:
            self.properties.show_fields(
                screen_heading(screen), screen_fields(screen), screen
            )
            return
        records = self._doc.records(self._selection)
        if not records:
            self.properties.show_nothing()
            return
        if len(records) == 1:
            found = self._selected_fields()
            if found is not None:
                record, fields = found
                heading = (
                    record.describe()
                    if isinstance(record, Sprite)
                    else record.describe(self._doc.fg_bg_tileset)
                )
                self.properties.show_fields(heading, fields, record)
            return
        objects = sum(1 for record in records if isinstance(record, LevelObject))
        sprites = len(records) - objects
        parts = []
        if objects:
            parts.append(counted(objects, "object"))
        if sprites:
            parts.append(counted(sprites, "sprite"))
        rows = [("Selected", " and ".join(parts))]
        box = bounding_blocks(records)
        if box is not None:
            left, top, right, bottom = box
            rows.append(("Covering", f"{right - left + 1} x {bottom - top + 1} blocks"))
            rows.append(("From", f"{hexnum(left)}, {hexnum(top)}"))
        self.properties.show_properties(f"{len(records)} records selected", rows)
