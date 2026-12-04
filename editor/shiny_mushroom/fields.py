"""What a record's fields *are*, so a panel can show and edit them generically.

A list of label/value strings is all a *readout* needs and nothing an editor can
use: a string does not say what range a value has, whether it is a choice from a
list, or how to put an edited value back into the record. This module is that
description, and the readout is derived from it rather than written beside it --
see :func:`pairs` -- so the two cannot disagree about one record.

A :class:`Field` is one row: what to call it, what kind of value it holds, how
to read it off a record and -- when it can be edited at all -- how to write it
back. :mod:`shiny_mushroom.objects` and :mod:`shiny_mushroom.sprites` each
declare their own list, so **adding a property is appending a descriptor** and
the panel does not change. Fields that are one thing said in parts share a row
by naming it -- see :attr:`Field.group` and :func:`grouped`.

Three things are deliberate.

**A write returns a new record, it does not mutate one.** Records are frozen
dataclasses and every edit in :mod:`shiny_mushroom.edit` is a rewrite, so a
field's job ends at "here is the record you would have if this value changed".
What to do with it -- put it in the level, push the old one onto the undo stack,
re-render -- belongs to whoever owns the document.

**The descriptors work in the record's own semantic fields**, never in raw
bytes. A field writes to ``column`` or ``settings``, and the encoders in
``objects.py`` and ``sprites.py`` keep sole ownership of how those reach the
stream -- the nibble swap in a vertical level, the screen cursor, the four-byte
screen exit. A descriptor that assembled bytes itself would be a second encoder
to keep in step with the first.

**Qt-free, like everything it describes.** A field list is a fact about the
format and is tested by reading it back, without a window. Turning one into a
spin box is :mod:`shiny_mushroom.ui.properties`'s job.

**A record that is nothing but bytes gets its fields from the bytes.** The
per-level tables -- the header, the secondary header, the Lunar Magic and
Layer 3 settings, the dimensions and sprite-header bytes -- hold no semantic
field a descriptor could write to: a record there *is* its bytes, and every
one of its fields is a run of bits in one of them. :class:`ByteRecord` is that
record, and :func:`bit_field` and :func:`flag` are the descriptors over it,
so which byte a value sits in and how it is put back are said once here rather
than once per table. A record over another document -- a secondary entrance is
a row of four whole tables -- offers the same :meth:`ByteRecord.bits` and
:meth:`ByteRecord.with_bits` over its own bytes and takes the same
descriptors.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, ClassVar, Self

from shiny_mushroom.hexnum import hexbytes, hexnum
from shiny_mushroom.tilemap_word import (
    PALETTE_MASK,
    PALETTE_SHIFT,
    PRIORITY_MASK,
    X_FLIP_MASK,
    Y_FLIP_MASK,
)

if TYPE_CHECKING:
    from shiny_mushroom.level_geometry import Geometry

#: What comes between two fields sharing a row, in the panel and in the text a
#: readout makes of them -- one string, so "Pos: $03, $04" reads the same in
#: both places.
SEPARATOR = ", "

#: What a value reads as when it is not one value: a multi-record selection
#: whose records disagree about a bit. The same dash a :class:`Flags` row with
#: nothing set shows, and for the same reason -- a row that said nothing at all
#: would read as a missing one.
UNDECIDED = "-"

#: The group a column and a row share. Both streams place a record the same way
#: and so name the row the same way, for the reason :func:`record_rows` is here
#: rather than written twice: one thing said in two modules drifts.
POSITION = "Pos"

#: What a mixed attribute reads as across a multi-selection: a value outside
#: every field's range, so writing any real value back counts as an edit for
#: every key rather than being skipped as "already there", and a flag row
#: part-fills its box until a click decides it.
MIXED = -1

#: What a mixed attribute reads as where it is read as text.
MIXED_TEXT = "mixed"


def uniform(values: Iterable[int]) -> int:
    """The one value ``values`` all agree on, or :data:`MIXED`.

    Every multi-selection record -- the overworld's Layer 2 cells, the Map16
    tables' cells, the custom tiles' -- reads an attribute this way, so the
    rule is written once.
    """
    found = set(values)
    return found.pop() if len(found) == 1 else MIXED


def uniform_text(values: Iterable[str]) -> str:
    """The one text ``values`` all agree on, or :data:`MIXED_TEXT` --
    :func:`uniform` for a row that is read and never written."""
    found = set(values)
    return found.pop() if len(found) == 1 else MIXED_TEXT


def mixed_hex(value: int, digits: int) -> str:
    """``value`` as a hex readout, :data:`MIXED_TEXT` for :data:`MIXED`."""
    return MIXED_TEXT if value == MIXED else hexnum(value, digits)


@dataclass(frozen=True)
class Choice:
    """One option of a :class:`Choices` field: the value, and what to call it.

    ``detail`` is words *beside* the label rather than part of it -- shown in
    the popup and searched through, absent from the closed box. What that is
    for is a list whose entries are addressed by a short name but recognised by
    a long one: a level is picked as ``$009`` and remembered as Donut Plains 2,
    and a box wide enough for the second is a box nobody wants on a row of
    numbers.
    """

    value: int
    label: str
    detail: str = ""


@dataclass(frozen=True)
class Number:
    """A whole number, bounded, shown in hex or in decimal.

    The bounds are the *format's*, not a policy: an object's column is bounded
    by the level, a settings byte by the byte. A panel clamps to them rather
    than refusing, because a value typed past the end of a range is a reach for
    the end of the range.
    """

    minimum: int
    maximum: int
    #: Shown and typed in base 16, with a ``$`` in front. True for anything the
    #: format itself is written in -- object numbers, settings bytes, screens --
    #: and false for counts, which are read as counts.
    hexadecimal: bool = False
    #: How many hex digits to pad to. Two by default because that is how this
    #: format is written and read everywhere else -- a column is `$01`, not
    #: `$1` -- and deriving it from :attr:`maximum` instead would make the same
    #: field read differently in a small level than in a big one.
    digits: int = 2
    #: What a step of one means, for a widget that offers stepping. Sizes and
    #: positions step by one; nothing yet steps by more.
    step: int = 1


@dataclass(frozen=True)
class Choices:
    """A value picked from a named list.

    **A value not in the list stays selectable**, shown as its bare number. The
    editor's name tables come from the disassembly and are not complete -- an
    unnamed object number is `Unknown`, and a hack may use a number no table
    mentions -- so a picker that silently snapped an unlisted value onto the
    nearest listed one would corrupt the record it was opened to inspect.
    """

    options: tuple[Choice, ...]
    #: Whether the picker showing this is worth searching rather than
    #: scrolling. True for the lists that are hundreds of entries long and are
    #: reached for by name -- the levels -- and false for the rest, where a
    #: search field over a dozen names costs a keystroke to skip. A fact about
    #: the *list*, which is why it is here rather than at each place one is
    #: shown.
    searchable: bool = False

    def label_for(self, value: int) -> str | None:
        for choice in self.options:
            if choice.value == value:
                return choice.label
        return None


@dataclass(frozen=True)
class Switch:
    """A yes or a no, ticked rather than picked from a list of two.

    A dropdown over one bit is a menu whose entries are the answer and its
    opposite: a click to open it, both entries to read, and a second click to
    say what a tick says by being there or not. So a field that is a yes or a
    no says so, and the panel draws a box.

    A :class:`Choices` of two is still right for a pair that is *not* one --
    "Layer 1" and "Layer 2" are two answers, not an answer and its absence.

    **Anything but 0 or 1 is neither**, which is what a multi-record selection
    whose records disagree reads as: :data:`UNDECIDED`, shown as a part-filled
    box. It is a state a selection arrives in and never one a click puts the
    box back into -- ticking it says the same answer for every record.
    """

    #: What the two answers are called where the value is read as text rather
    #: than ticked -- a readout, a status line, a multi-record summary.
    off: str = "No"
    on: str = "Yes"

    def text_for(self, value: int) -> str:
        """The value as the row reads. :data:`UNDECIDED` for neither."""
        if value not in (0, 1):
            return UNDECIDED
        return self.on if value else self.off


@dataclass(frozen=True)
class Flags:
    """Named bits of one value, each offered as its own switch.

    ``bits`` is the mask and the name of every bit shown, in the order they
    are shown. A bit no entry names is not the field's to touch -- see
    :attr:`mask` -- so a byte with an unused low bit keeps whatever it held.

    What a set bit *means* is the field's business and not this one's: the
    overworld's table says which maps a sprite is **disabled** on, and the
    panel offers the maps it appears on by inverting the byte in the field's
    read and write. This only ever renders "set is on", which is why it can
    be read without knowing which table is behind it.
    """

    bits: tuple[tuple[int, str], ...]

    @property
    def mask(self) -> int:
        """Every bit this field offers -- the whole of what an edit changes."""
        held = 0
        for mask, _ in self.bits:
            held |= mask
        return held

    def text_for(self, value: int) -> str:
        """The set bits' names, as the row reads. A dash for none, because an
        empty row reads as a missing one."""
        return (
            SEPARATOR.join(name for mask, name in self.bits if value & mask)
            or UNDECIDED
        )


@dataclass(frozen=True)
class Readout:
    """A row that is shown and never edited.

    Not everything a record says is a value with a range. The bytes themselves,
    the record's index in its stream, which branch of the loader it takes --
    those are read, and an editable-looking box around them would be a lie about
    what the editor can do.
    """


@dataclass(frozen=True)
class Action:
    """A button: pressing it asks the record's owner to *start* something --
    a pick on the canvas, say -- rather than writing a value.

    The panel emits the field's key with a value of one, exactly the shape a
    committed edit arrives in, and what happens next belongs to whoever owns
    the document. No ``read`` and no ``write``: an action has no value, so
    :meth:`Field.applied` treats it as read-only and the owner dispatches on
    the key instead.
    """

    caption: str


#: What a field holds. The union is the seam a new widget arrives through: a
#: flag, a bit field, a level picker.
Kind = Number | Choices | Switch | Flags | Readout | Action


@dataclass(frozen=True)
class Field:
    """One row of the properties panel.

    ``read`` and ``write`` work in whole numbers because every field in this
    format is one -- a position, an id, a size, a flag -- and a panel that only
    has to render integers and choices is a panel with no per-type branches in
    it. A :class:`Readout` field has neither and carries ``show`` instead.
    """

    #: Stable identity for the row, used to keep a widget across a refresh
    #: rather than rebuilding the panel under the user's cursor.
    key: str
    label: str
    kind: Kind

    #: Read the value off a record. ``None`` only for a :class:`Readout`.
    read: Callable[[Any], int] | None = None

    #: The record this one would be with the field set. ``None`` makes the row
    #: read-only, which is the honest rendering for a value that is derived
    #: rather than stored -- a record's screen follows its position, so it is
    #: shown and not offered.
    write: Callable[[Any, int], Any] | None = None

    #: How to render the value as text. Defaulted from :attr:`kind`, and given
    #: explicitly where the useful rendering is not the number -- which is
    #: every :func:`readout`, whose value is a name or a run of bytes.
    show: Callable[[Any], str] | None = None

    #: One line explaining the field, for a tooltip. Worth writing for anything
    #: whose name does not carry it: "Settings" says nothing, and what the byte
    #: means is the single most confusing thing about this format.
    #:
    #: **What the field is, and any rule an edit runs into -- nothing else.**
    #: A hint is read while reaching for the control, so it carries what the
    #: user needs to work it and leaves out which table it indexes, how many
    #: bits it is and why the game does it that way. Those belong in
    #: ``docs/smw/`` or beside the label in the disassembly.
    #: :func:`~shiny_mushroom.ui.tips.wrap_tip` breaks a long one into lines,
    #: but needing more than two of them means it has not been cut down far
    #: enough.
    hint: str = ""

    #: What to call the row this field shares with its neighbours, for the
    #: fields that are one thing said in parts -- a column and a row are a
    #: position, and two rows for it is two rows saying half of one. Consecutive
    #: fields carrying the same group are shown together under it, in place of
    #: their own labels; the empty string is a row of the field's own. See
    #: :func:`grouped`.
    group: str = ""

    @property
    def editable(self) -> bool:
        return self.write is not None

    def value(self, record: Any) -> int:
        """The field's current value. Zero for a :class:`Readout`, which has
        none -- callers reach for :meth:`text` there."""
        return 0 if self.read is None else self.read(record)

    def text(self, record: Any) -> str:
        """The field as it reads on screen."""
        if self.show is not None:
            return self.show(record)
        if isinstance(self.kind, Action):
            return self.kind.caption
        value = self.value(record)
        if isinstance(self.kind, Choices):
            return self.kind.label_for(value) or hexnum(value)
        if isinstance(self.kind, Switch):
            return self.kind.text_for(value)
        if isinstance(self.kind, Flags):
            return self.kind.text_for(value)
        if isinstance(self.kind, Number) and self.kind.hexadecimal:
            return hexnum(value, self.kind.digits)
        return str(value)

    def clamped(self, value: int) -> int:
        """``value`` brought inside the field's range."""
        if isinstance(self.kind, Number):
            return max(self.kind.minimum, min(self.kind.maximum, value))
        return value

    def applied(self, record: Any, value: int) -> Any:
        """``record`` with this field set to ``value``, clamped.

        Returns the record unchanged when the field cannot be written or the
        value is already what it is -- which is what lets a caller tell a real
        edit from a commit of an untouched box, and so keep the latter out of
        the undo stack.
        """
        if self.write is None:
            return record
        value = self.clamped(value)
        if self.read is not None and self.read(record) == value:
            return record
        return self.write(record, value)


def readout(label: str, show: Callable[[Any], str], hint: str = "") -> Field:
    """A shown-not-edited row, which is most of what a record says."""
    return Field(
        key=label.lower().replace(" ", "-"),
        label=label,
        kind=Readout(),
        show=show,
        hint=hint,
    )


def record_rows(what: str) -> list[Field]:
    """The two rows every record ends with, whichever stream it came from.

    Both streams' records carry an index and their own bytes, and both want
    them said the same way -- so they are said once here rather than twice in
    the two modules that declare fields.

    Last in the list because they are what a reader falls back to rather than
    what they came for, and both because between them they answer "is this the
    record I think it is" without anything having to be trusted. ``what`` names
    the stream, since "index" alone does not say index of what.
    """
    return [
        readout(
            f"{what} index",
            lambda record: str(record.index),
            "Position in the stream, which is also depth: later records are "
            "drawn over earlier ones.",
        ),
        readout(
            "Bytes",
            lambda record: hexbytes(record.data),
            "The record as the cartridge holds it.",
        ),
    ]


def screen_row(hint: str) -> Field:
    """The screen a record falls on: shown, and never offered as a field.

    Both streams derive it rather than storing it as a value of its own, and
    offering it beside the position would let the two disagree about a record
    the format cannot express that way. *How* each derives it differs -- the
    object stream counts a cursor up to it, a sprite's own bytes carry it --
    so the hint saying why is the caller's and the row is not.
    """
    return readout("Screen", lambda record: hexnum(record.screen), hint)


def position_rows(shape: Geometry) -> list[Field]:
    """The column and row, as blocks in the level, on one row as a position.

    The same pair for both streams: a record is placed the same way in each and
    bounded by the same thing -- the level's own shape -- so it is declared here
    rather than twice, for the reason :func:`record_rows` is.

    Written through the record's ``placed_at`` rather than by setting the
    attribute, so its screen follows its position -- which is the invariant both
    streams are built on and the one thing a hand-set position would break.
    """
    return [
        Field(
            key="column",
            label="Column",
            group=POSITION,
            kind=Number(0, max(0, shape.columns - 1), hexadecimal=True),
            read=lambda record: record.column,
            write=lambda record, value: record.placed_at(value, record.row, shape),
            hint="Blocks from the left of the level.",
        ),
        Field(
            key="row",
            label="Row",
            group=POSITION,
            kind=Number(0, max(0, shape.rows - 1), hexadecimal=True),
            read=lambda record: record.row,
            write=lambda record, value: record.placed_at(record.column, value, shape),
            hint="Blocks from the top of the level.",
        ),
    ]


def grouped(fields: Iterable[Field]) -> list[list[Field]]:
    """A field list as the rows it is shown in.

    Consecutive fields carrying the same :attr:`Field.group` are one row, and
    everything else is a row of its own. Said here rather than in the panel
    because *which fields are one thing* is a fact about the record -- and
    because a readout derived from the same list has to draw the same rows, or
    the two descriptions of one record disagree about how many it has.
    """
    rows: list[list[Field]] = []
    for found in fields:
        if found.group and rows and rows[-1][-1].group == found.group:
            rows[-1].append(found)
        else:
            rows.append([found])
    return rows


def label_of(row: Sequence[Field]) -> str:
    """What a row is called: the group's name, or the single field's own."""
    return row[0].group or row[0].label


def pairs(fields: Iterable[Field], record: Any) -> list[tuple[str, str]]:
    """A field list rendered as the label/value pairs a readout wants.

    The old shape of the panel, kept because a status line, a test and a
    multi-record summary all want the text and none of them wants a widget.
    Deriving it from the fields rather than beside them is what stops the two
    from drifting -- grouped rows included, so a position reads as one pair
    here exactly as it is one row on screen.
    """
    return [
        (label_of(row), SEPARATOR.join(found.text(record) for found in row))
        for row in grouped(fields)
    ]


def choices(names: Sequence[tuple[int, str]]) -> Choices:
    """A :class:`Choices` from ``(value, label)`` pairs, in the given order."""
    return Choices(tuple(Choice(value, label) for value, label in names))


# -- records that are their bytes ---------------------------------------------


def bits_of(data: bytes, byte: int, shift: int, mask: int) -> int:
    """The run of bits ``mask`` wide, ``shift`` up byte ``byte`` of ``data``."""
    return (data[byte] >> shift) & mask


def with_bits_in(data: bytes, byte: int, shift: int, mask: int, value: int) -> bytes:
    """``data`` with that run of bits holding ``value``, the rest of the byte
    as it was. What every write to a :class:`ByteRecord` narrows to, and the
    one place the arithmetic is spelled."""
    held = bytearray(data)
    held[byte] = (held[byte] & ~(mask << shift)) | ((value & mask) << shift)
    return bytes(held)


@dataclass(frozen=True)
class ByteRecord:
    """A record that is a fixed run of bytes, edited a bit-run at a time.

    The shape every per-level table row has: :attr:`size` bytes, frozen like
    every record, so an edit is a new one. :meth:`with_bits` is the write
    everything narrows to and :meth:`bits` the read; a subclass adds its
    constants, its default and the fields that name its bits, and nothing
    else.
    """

    #: How many bytes the record is. A subclass's, checked on construction so
    #: a table row of the wrong length is refused where it is read rather
    #: than where a field first reaches past it.
    size: ClassVar[int]

    data: bytes

    def __post_init__(self) -> None:
        if len(self.data) != self.size:
            raise ValueError(
                f"{type(self).__name__} is {self.size} bytes, not {len(self.data)}"
            )

    def with_byte(self, index: int, value: int) -> Self:
        """This record with byte ``index`` set to ``value``, whole."""
        held = bytearray(self.data)
        held[index] = value & 0xFF
        return replace(self, data=bytes(held))

    def bits(self, byte: int, shift: int, mask: int) -> int:
        return bits_of(self.data, byte, shift, mask)

    def with_bits(self, byte: int, shift: int, mask: int, value: int) -> Self:
        return replace(self, data=with_bits_in(self.data, byte, shift, mask, value))


@dataclass(frozen=True)
class BitField(Field):
    """A :class:`Field` that is a run of bits in one byte of its record, and
    says which -- what a tooltip's "byte 1, bits 4-0" and a test that every
    bit of a record belongs to exactly one field are read from."""

    byte: int = 0
    shift: int = 0
    bits: int = 0

    @property
    def mask(self) -> int:
        """The bits this field owns, in place in its byte."""
        return ((1 << self.bits) - 1) << self.shift


def bit_field(
    key: str,
    label: str,
    byte: int,
    shift: int,
    bits: int,
    hint: str,
    *,
    choices: Choices | None = None,
    hexadecimal: bool = True,
    offset: int = 0,
) -> BitField:
    """A field over ``bits`` bits, ``shift`` up byte ``byte`` of a record
    offering :meth:`ByteRecord.bits` and :meth:`ByteRecord.with_bits`.

    A :class:`Number` over the run's range unless ``choices`` names its values,
    and in hex unless said otherwise -- the tables are read in hex everywhere
    else. ``offset`` is what the stored run is short of the value meant: a
    header's screen count is stored minus one, so the field reads and takes
    the count and stores the count less one. A write is clamped to the run
    rather than spilled into its neighbour, whatever the kind: every caller
    is a widget that bounds its own value, and a byte has no room for one to
    spill into.
    """
    mask = (1 << bits) - 1
    minimum, maximum = offset, mask + offset

    def read(record: Any) -> int:
        return record.bits(byte, shift, mask) + offset

    def write(record: Any, value: int) -> Any:
        stored = min(max(value, minimum), maximum) - offset
        return record.with_bits(byte, shift, mask, stored)

    return BitField(
        key=key,
        label=label,
        kind=choices
        if choices is not None
        else Number(
            minimum,
            maximum,
            hexadecimal=hexadecimal,
            digits=1 if maximum < 0x10 else 2,
        ),
        read=read,
        write=write,
        hint=hint,
        byte=byte,
        shift=shift,
        bits=bits,
    )


def flag(key: str, label: str, byte: int, mask: int, hint: str) -> BitField:
    """A :class:`Switch` over the bit ``mask`` names in byte ``byte``."""
    low = (mask & -mask).bit_length() - 1
    return BitField(
        key=key,
        label=label,
        kind=Switch(),
        read=lambda record: 1 if record.bits(byte, 0, mask) else 0,
        write=lambda record, value: record.with_bits(
            byte, 0, mask, mask if value else 0
        ),
        hint=hint,
        byte=byte,
        shift=low,
        bits=mask.bit_length() - low,
    )


# -- records that are tilemap words -------------------------------------------


class WordCells:
    """One or many SNES tilemap words under one selection, read as one.

    The reading half of a multi-selection record whose every key names a
    tilemap word. A subclass is a frozen dataclass carrying ``keys`` and
    says where a key's word lives; a record that is shown and never written
    stops here.
    """

    keys: frozenset[Any]

    def _word(self, key: Any) -> int:
        """The word ``key`` names."""
        raise NotImplementedError

    def uniform(self, extract: Callable[[int], int]) -> int:
        """What ``extract`` answers over every key, or :data:`MIXED`."""
        return uniform(extract(self._word(key)) for key in self.keys)


class EditableWordCells(WordCells):
    """:class:`WordCells` that can be written: a subclass adds how a set of
    changed words becomes a new record."""

    def _with_words(self, changes: dict[Any, int]) -> Self:
        """This record with each key in ``changes`` holding its new word."""
        raise NotImplementedError

    def with_bits(self, mask: int, bits: int) -> Self:
        """This record with ``mask``'s bits set to ``bits`` on every key."""
        return self._with_words(
            {key: (self._word(key) & ~mask & 0xFFFF) | bits for key in self.keys}
        )


def _word_flag(key: str, label: str, mask: int, hint: str) -> Field:
    return Field(
        key=key,
        label=label,
        kind=Switch(),
        read=lambda e: e.uniform(lambda word: 1 if word & mask else 0),
        write=lambda e, value: e.with_bits(mask, mask if value else 0),
        hint=hint,
    )


def word_attribute_fields() -> list[Field]:
    """What a tilemap word offers besides its char: palette row, flips and
    priority, then the word whole.

    Read through :meth:`WordCells.uniform` and written through
    :meth:`EditableWordCells.with_bits`. The char's own row leads the list
    and is each caller's, because whether it is edited in place or placed
    from a palette is a fact about the document the word lives in.
    """
    return [
        Field(
            key="palette-row",
            label="Palette row",
            kind=Number(0, 7),
            read=lambda e: e.uniform(
                lambda word: (word & PALETTE_MASK) >> PALETTE_SHIFT
            ),
            write=lambda e, value: e.with_bits(
                PALETTE_MASK, (value & 7) << PALETTE_SHIFT
            ),
            hint="Which sixteen-colour row the char's pixels index.",
        ),
        _word_flag("x-flip", "X flip", X_FLIP_MASK, "Mirror the char left to right."),
        _word_flag("y-flip", "Y flip", Y_FLIP_MASK, "Mirror the char top to bottom."),
        _word_flag(
            "priority",
            "Priority",
            PRIORITY_MASK,
            "Draw this char in front of lower-priority layers.",
        ),
        readout(
            "Entry",
            lambda e: mixed_hex(e.uniform(lambda word: word), 4),
            hint="The raw tilemap word, attributes included.",
        ),
    ]
