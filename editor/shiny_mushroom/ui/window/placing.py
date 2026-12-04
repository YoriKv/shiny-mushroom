"""What the Create panel has put in hand, and the ghost that shows where it
would land.

The one gesture that brings a record into the level rather than moving one
that is already there, and the only one whose subject does not exist until it
lands. What is in hand comes from the create panel
(:mod:`shiny_mushroom.ui.create`) as a catalogue entry; where it goes is a
click on the picture; what it *becomes* is the entry's own answer, so nothing
here knows more about the difference between an object and a sprite than the
rest of the window does. The keys that resize the held record shape the one in
hand the same way (:meth:`Placing.resize_placing`, :meth:`Placing.cycle_variant`),
and the right button is the eyedropper that fills the hand from the level
(:meth:`Placing._pick_up_record`).

The Layer 2 painting mode has a hand of its own, over the same ghost
(:mod:`shiny_mushroom.ui.window.background`); :meth:`Placing._stop_all_placing`
puts both down.
"""

from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QImage, QPainter

from shiny_mushroom.catalog import DIRECT_CATEGORY, Entry, direct_entry, key_of
from shiny_mushroom.edit import Record
from shiny_mushroom.fields import Field
from shiny_mushroom.level import Blocks, pipe_tables
from shiny_mushroom.level_geometry import BLOCK
from shiny_mushroom.objects import LevelObject, direct_tile_of
from shiny_mushroom.raster import Raster
from shiny_mushroom.tile_clipboard import GridStamp
from shiny_mushroom.ui.marks import Placing as PlacingMark
from shiny_mushroom.ui.render import raster_to_image
from shiny_mushroom.ui.window.parts import EDIT_REFUSED_MS

__all__ = ["Placing"]


class Placing:
    """:class:`~shiny_mushroom.ui.main_window.MainWindow`'s placing half."""

    # -- placing something new ----------------------------------------------
    #
    # The one gesture that brings a record into the level rather than moving one
    # that is already there, and the only one whose subject does not exist until
    # it lands. What is in hand comes from the create panel
    # (:mod:`shiny_mushroom.ui.create`) as a catalogue entry; where it goes is a
    # click on the picture; what it *becomes* is the entry's own answer, so this
    # file knows no more about the difference between an object and a sprite here
    # than it does anywhere else.

    def _arm_placement(self, entry: Entry) -> None:
        """Take ``entry`` from the create panel: the next click places one.

        **The selection is dropped**, so the ghost is the only mark in the
        picture saying "this is what the next gesture is about". Two of them --
        ants around something held and a ghost under the pointer -- would be two
        answers to the same question, and the arrows and Delete would still be
        acting on the first while the eye is on the second.
        """
        self._placing = entry
        self._placing_at = None
        self._ghost_art = None
        self._select(frozenset())
        # A crosshair, because the pointer is now naming a place rather than
        # picking something out of the picture. It goes through the same hover
        # channel a grip does, so panning still wins over both.
        self.view.set_hover_cursor(Qt.CursorShape.CrossCursor)
        self._draw_marks()
        self.statusBar().showMessage(f"Placing {entry.label}", EDIT_REFUSED_MS)

    def _stop_placing(self) -> None:
        """Put down whatever is in hand and go back to selecting.

        What the right button does, what Escape does, and what an ordinary
        placement does to itself. Safe with nothing in hand, which is what lets
        the right button be connected to it unconditionally: a right press with
        nothing armed means nothing, and doing nothing is how that is said.
        """
        if self._placing is None:
            return
        self._placing = None
        self._placing_at = None
        self._ghost_art = None
        # Told rather than asked: the panel's highlight is its own way of saying
        # what is in hand, and it cannot know that a click on the level has put
        # the thing down. It does not emit on the way back, so this cannot loop.
        self.create.disarm()
        self.view.set_hover_cursor(None)
        self._draw_marks()

    def _place_at(self, pos: QPoint, modifiers: Qt.KeyboardModifier) -> None:
        """Put what is in hand into the level at image pixel ``pos``.

        **Plain places once; shift keeps the tool.** A single placement is by far
        the common case and an editor that stayed armed after it would make every
        following click add another copy of the last thing -- so the tool puts
        itself down, and the modifier is how a row of coins or a line of blocks
        is laid out without going back to the panel between each one.

        What is placed lands **on top** of the stream and is then selected, which
        is one statement rather than two: it is the thing you just made, it is
        the thing the properties panel should be describing, and the reorder keys
        are how it goes behind something.

        A refused commit -- a level still opening -- leaves the tool armed and
        says so in the status bar through :meth:`_commit`, because the gesture
        was fine and the moment was not.
        """
        entry = self._placing
        if entry is None or self._doc is None:
            return
        # Read before the edit: `added` hands out this number, and afterwards
        # the document's counter has already moved past it.
        uid = self._doc.next_uid
        record = entry.at(pos.x() // BLOCK, pos.y() // BLOCK, self._doc.shape)
        if record is None:
            # An entry with no record to place -- a command the catalogue
            # names and the level cannot hold at a block.
            self.statusBar().showMessage(
                "The Create panel cannot place this one", EDIT_REFUSED_MS
            )
            return
        if not self._commit(
            self._doc.added(record, layer2=self._on_layer2),
            label=f"Place {self._held_noun([record])}",
        ):
            return
        self._select({uid})
        self.statusBar().showMessage(f"Placed {entry.label}", 3000)
        if not modifiers & Qt.KeyboardModifier.ShiftModifier:
            self._stop_placing()

    def _stop_all_placing(self) -> None:
        """Put down whatever either level mode has in hand -- the records'
        armed object and the pattern's armed tile, the pattern's floating
        paste landed with it. What every caller means is "the gesture is
        over", and no hand may survive that."""
        self._stop_placing()
        self._bg_stop_placing()

    def _track_placement(self, pos: QPoint) -> None:
        """Follow the pointer with the ghost while a record is in hand."""
        if self._placing is not None:
            self._move_ghost(pos)

    def _move_ghost(self, pos: QPoint) -> bool:
        """Put the ghost on ``pos``'s block, reporting whether it moved.

        Repainted only when the block changes, exactly as a drag's step is: a
        level is worked at four or five device pixels to the image pixel, so most
        of the pointer's travel is inside the block already being shown.
        """
        at = (pos.x() // BLOCK, pos.y() // BLOCK)
        if at == self._placing_at:
            return False
        self._placing_at = at
        self._draw_marks()
        return True

    def _drop_placement(self) -> None:
        """The pointer left the picture: there is nowhere out there to put it.

        The tool stays armed -- reaching for the panel or the menu bar is not
        putting something down -- and only the ghost goes, because a mark left
        over a block the pointer is no longer on would be pointing at a placement
        that is not being offered.
        """
        if self._placing_at is None:
            return
        self._placing_at = None
        self._draw_marks()

    def _placed(self) -> PlacingMark | None:
        """What a placement would put down, and where.

        **The picture where there is one.** A preview has been rendered for most
        of what the panel offers, and it is the measured answer to a question the
        ghost used to have to guess at: an object's real footprint rather than
        its record's rectangle, and a sprite's real artwork rather than the one
        block it is anchored to. Where nothing has been rendered -- an extended
        object, or a sprite still being probed -- the record's own extent is the
        fallback, which is what the ghost always used to be.
        """
        if self._bg_placing is not None:
            # The painting mode's ghost: the armed tile itself -- or the
            # grabbed region -- over whichever block the pointer is naming.
            if self._placing_at is None:
                return None
            column, row = self._placing_at
            if isinstance(self._bg_placing, GridStamp):
                return PlacingMark(
                    column,
                    row,
                    self._bg_placing.width,
                    self._bg_placing.height,
                    art=self._bg_tile_image,
                    offset=(0, 0),
                )
            return PlacingMark(
                column, row, 1, 1, art=self._bg_tile_image, offset=(0, 0)
            )
        if self._placing is None or self._placing_at is None or self._doc is None:
            return None
        column, row = self._placing_at
        extent = self._placing.preview(column, row, self._doc.shape)
        if self._placing.category == DIRECT_CATEGORY:
            # A direct-tile entry needs no probe: what it places is the
            # tiles it names, drawn as the level draws them.
            art = self._direct_art(self._placing)
            if art is not None:
                return PlacingMark(
                    column, row, extent[2], extent[3], art=art, offset=(0, 0)
                )
            return PlacingMark(*extent)
        # The row's picture, or the reshaped hand's own once it has been
        # probed -- the first ask sends the probe, and the answer repaints.
        found = self._catalog.thumb_for(self._placing)
        if found is not None:
            self._ghost_art = (self._placing.key, found)
        elif self._holds_ghost_art(self._placing):
            # Reshaped, and the picture of the new shape is still out: the
            # hand goes on being drawn as it last was rather than collapsing
            # to the record's rectangle for the length of a load. A tap of V
            # otherwise flashed a whole object down to one block and back.
            assert self._ghost_art is not None
            found = self._ghost_art[1]
        if found is None:
            return PlacingMark(*extent)
        return PlacingMark(
            column,
            row,
            extent[2],
            extent[3],
            art=found.image,
            offset=(found.dx, found.dy),
        )

    def _direct_art(self, entry: Entry) -> QImage | None:
        """A direct-tile entry's ghost: the tile, or the grabbed rectangle
        of consecutive tiles, drawn from the capture as the level would show
        them. ``None`` with no capture to draw from."""
        snapshot = self._snapshot
        if snapshot is None or self._doc is None:
            return None
        record = entry.at(0, 0, self._doc.shape)
        if not isinstance(record, LevelObject):
            return None
        fields = {field.key: field for field in record.fields(0, self._doc.shape)}
        if "tile" not in fields:
            return None
        base = fields["tile"].read(record)
        width, height = record.width, record.height
        blocks = Blocks(snapshot, pipes=pipe_tables(snapshot), ghosts=True)
        image = QImage(
            width * BLOCK, height * BLOCK, QImage.Format.Format_ARGB32_Premultiplied
        )
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        for dy in range(height):
            for dx in range(width):
                number = base + dy * 16 + dx if entry.settings else base
                tile = raster_to_image(
                    Raster(BLOCK, BLOCK, b"".join(blocks.rows(number & 0x7FFF)))
                )
                painter.drawImage(dx * BLOCK, dy * BLOCK, tile)
        painter.end()
        return image

    def _holds_ghost_art(self, entry: Entry) -> bool:
        """Whether the picture already on screen still stands for ``entry``.

        Only while the shape it has been reshaped into is out being drawn, and
        only for a picture of this same row: another row's artwork under the
        pointer would be a ghost of something the click is not going to place.
        """
        held = self._ghost_art
        return (
            held is not None and held[0] == entry.key and self._catalog.awaiting(entry)
        )

    def cycle_variant(self, by: int = 1) -> None:
        """V: step the variant of the held object, or of the one in hand --
        forward, or back with Shift (``by`` of -1).

        An object whose settings byte has a nibble measured as a *variant*
        -- which form of it is drawn -- offers that nibble as a field, and
        this steps it round the sixteen, where an arrow will not: a variant
        is not a size, and stepping it by accident would silently turn a
        bullet shooter into a different shooter. Deliberately, by its own
        key, it is exactly what is wanted. A record with no such field does
        nothing.
        """
        if self._placing is not None:
            found = self._placing_fields()
            if found is None:
                return
            record, fields = found
            edited = self._cycled(record, fields, by)
            if edited is not record:
                self._reshape_placing(edited)
            return
        found = self._selected_fields()
        if self._doc is None or found is None:
            return
        record, fields = found
        edited = self._cycled(record, fields, by)
        if edited is not record:
            self._commit(self._doc.replaced(record.uid, edited), label="Change Variant")

    @staticmethod
    def _cycled(record: Record, fields: list[Field], by: int) -> Record:
        field = next(
            (found for found in fields if found.key.endswith("-variant")), None
        )
        if field is None:
            return record
        return field.applied(record, (field.value(record) + by) & 0x0F)

    # -- shaping what is in hand ---------------------------------------------
    #
    # The same keys that resize the held record shape the one the Create
    # panel armed: what the ghost shows is what the next click places, so
    # Shift+arrows and V step the entry's template record where they would
    # step the held one. The panel is told quietly -- the row is still the
    # row; only what placing it produces has moved.

    def resize_placing(self, columns: int, rows: int) -> None:
        """Shift+arrows with something in hand: step its size fields."""
        found = self._placing_fields()
        if found is None:
            return
        record, fields = found
        edited = self._resized(record, fields, columns, rows)
        if edited is not record:
            self._reshape_placing(edited)

    def _placing_fields(self) -> tuple[Record, list[Field]] | None:
        """The record the ghost stands for and the fields it offers: the
        entry's template, or the fresh record it would place -- at the
        ghost's block, or the origin while the pointer is off the picture,
        which the placement overwrites anyway."""
        entry = self._placing
        if entry is None or self._doc is None:
            return None
        record = entry.template
        if record is None:
            column, row = self._placing_at or (0, 0)
            record = entry.at(column, row, self._doc.shape)
        if record is None:
            return None
        return record, self._record_fields(record)

    def _reshape_placing(self, record: Record) -> None:
        entry = self._placing
        assert entry is not None
        self._placing = replace(entry, template=record)
        self.create.rearm(self._placing)
        self._draw_marks()

    def _record_right_clicked(self, image: QPoint | None) -> None:
        """The records half of the right button: the record eyedropper, or
        the way back to selecting where it has nothing to pick."""
        if self._doc is not None and image is not None and self._pick_up_record(image):
            return
        self._stop_all_placing()

    def _pick_up_record(self, pos: QPoint) -> bool:
        """The eyedropper over records: arm the create panel with the thing
        under ``pos``, so the next click places another one -- reporting
        whether anything was armed.

        The held record when it is under the pointer -- the one reached by
        clicking down through a stack -- and the topmost otherwise, which is
        what a click there would take. The entry is the catalogue's own for
        the record's key, so what is armed is exactly what the panel offers,
        and a record the catalogue does not offer -- an unnamed object
        number, a screen jump -- says so rather than arming a guess.

        **The record rides along as the entry's template**, so what the next
        click places is the thing picked up as it is -- its size, its
        variant, a sprite's extra bits, an exit's destination -- and not the
        catalogue's fresh one of its kind.
        """
        stack = self._stack_at(pos)
        if not stack:
            return False
        record = next(
            (found for found in stack if found.uid in self._selection), stack[0]
        )
        if isinstance(record, LevelObject) and record.direct:
            return self._pick_up_direct(record)
        key = key_of(record)
        entry = next(
            (found for found in self.create.catalog(key[0]) if found.key == key),
            None,
        )
        if entry is None:
            self.statusBar().showMessage(
                "The Create panel does not offer this one", EDIT_REFUSED_MS
            )
            return False
        self.create.show_tab(entry.stream)
        # Through the panel's own arming, so the highlight, the hint line and
        # the ghost all follow as they do for a row picked by hand.
        self.create.arm(replace(entry, template=record))
        return True

    def _pick_up_direct(self, record: LevelObject) -> bool:
        """The eyedropper over a direct-tile object: the Custom Tiles tab,
        turned to the tile the record names and holding it as it stands.

        Its own path because that tab offers no list to look an entry up in:
        an entry there is made from a tile
        (:func:`~shiny_mushroom.catalog.direct_entry`), so the pick-up builds
        the one the record came from rather than searching the object
        catalogue, which leaves these four objects out on purpose.
        """
        if not self.create.offers_custom:
            self.statusBar().showMessage(
                "The Create panel does not offer this one", EDIT_REFUSED_MS
            )
            return False
        entry = direct_entry(record)
        self.create.pick_up_custom(
            replace(entry, template=record), direct_tile_of(record)
        )
        return True
