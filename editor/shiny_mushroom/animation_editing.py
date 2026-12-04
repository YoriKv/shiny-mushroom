"""Editing a table of level animations: the operations the Animations
dialog makes, each from one :class:`~smw_tools.level_animations.Animation`
to the next, so the dialog keeps a list of tables as its undo history and a
test drives every edit without a widget.

A slot keeps the shape the stored form demands -- ``(frame count) x (frame
sets)`` frames, two sets for a trigger that switches between two lists of
frames (:attr:`~smw_tools.lunar_magic_exanimation.Trigger.frame_sets`) -- so
a frame added or removed is added to or removed from both lists at once, and
a frame's file and offset (or value) is edited in one list alone.

Qt-free.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace

from shiny_mushroom.animation_words import PLACES, place_of, word_of
from smw_tools import level_animations as tools
from smw_tools.level_animations import (
    COMPACT_STREAM_BYTES,
    EMPTY_FRAME,
    MAX_SLOTS,
    TYPES,
    VBLANK_BUDGET,
    Animation,
    Frame,
    Kind,
    Slot,
)
from smw_tools.lunar_magic_exanimation import Trigger


class EditRefused(ValueError):
    """An edit the table cannot take, in words."""


#: What a new tile animation starts as: four tiles into FG1's first, from
#: the animated-tiles file.
NEW_TILES = (0x04, 0x0000)


def _blank_frame(slot_type: int, destination: int) -> Frame:
    kind = tools._frame_kind(TYPES[slot_type], destination)
    if kind == "value":
        return Frame.value(0)
    return Frame(tools.GFX33, 0) if kind == "bytes" else EMPTY_FRAME


def new_slot(number: int, type_number: int = NEW_TILES[0]) -> Slot:
    """A slot of ``type_number`` that runs always, one frame, at the start
    of the first place it can write."""
    type_ = TYPES[type_number]
    if type_.kind is Kind.TILES:
        destination = 0x4000 if type_number == 0x0F else NEW_TILES[1]
    elif type_.kind is Kind.BACKGROUND:
        destination = 0
    else:
        destination = 0x0064 if type_.kind is not Kind.ROTATION else 0x0740
    frames = tools.frame_count(type_, Trigger(0), 0)
    return Slot(
        number, type_, Trigger(0), 0, destination,
        tuple(_blank_frame(type_number, destination) for _ in range(frames)),
    )  # fmt: skip


def free_number(table: Animation, after: int = -1) -> int:
    """The first slot number not in use past ``after``, then from 0."""
    used = {one.number for one in table.slots}
    for n in (*range(after + 1, MAX_SLOTS), *range(0, after + 1)):
        if n not in used:
            return n
    raise EditRefused("a table holds 32 animations, and this one is full")


def _put(table: Animation, slot: Slot, number: int | None = None) -> Animation:
    """``table`` with ``slot`` in place of the slot numbered ``number``
    (``slot.number`` by default)."""
    gone = slot.number if number is None else number
    rest = tuple(one for one in table.slots if one.number != gone)
    if any(one.number == slot.number for one in rest):
        raise EditRefused(f"slot {slot.number} is taken")
    return replace(table, slots=(*rest, slot))


def add_slot(table: Animation, after: int = -1, type_number: int = NEW_TILES[0]):
    """``table`` with a new slot at the first free number past ``after``,
    and that number."""
    number = free_number(table, after)
    return _put(table, new_slot(number, type_number)), number


def duplicate_slot(table: Animation, number: int) -> tuple[Animation, int]:
    one = _slot(table, number)
    free = free_number(table, number)
    return _put(table, replace(one, number=free)), free


def remove_slot(table: Animation, number: int) -> Animation:
    _slot(table, number)
    return replace(table, slots=tuple(s for s in table.slots if s.number != number))


def move_slot(table: Animation, number: int, step: int) -> tuple[Animation, int]:
    """The slot moved ``step`` numbers on, trading numbers with whatever is
    there. A slot's number is when it runs -- the frames whose counter is
    the number modulo 8 -- so moving one moves its run."""
    one = _slot(table, number)
    to = number + step
    if not 0 <= to < MAX_SLOTS:
        raise EditRefused("there is no slot past 31, nor before 0")
    other = table.slot(to)
    slots = [s for s in table.slots if s.number not in (number, to)]
    slots.append(replace(one, number=to))
    if other is not None:
        slots.append(replace(other, number=number))
    return replace(table, slots=tuple(slots)), to


def _slot(table: Animation, number: int) -> Slot:
    one = table.slot(number)
    if one is None:
        raise EditRefused(f"there is no slot {number}")
    return one


def _sets(slot: Slot) -> list[list[Frame]]:
    n = slot.frame_count if slot.frames else 0
    if not n:
        return []
    return [
        list(slot.frames[k * n : (k + 1) * n]) for k in range(len(slot.frames) // n)
    ]


def _reshaped(
    slot: Slot, sets: list[list[Frame]], trigger: Trigger | None = None
) -> Slot:
    count = len(sets[0]) if sets else slot.last_frame + 1
    if not 1 <= count <= 256:
        raise EditRefused("an animation has 1 to 256 frames")
    return Slot(
        slot.number, slot.type, slot.trigger if trigger is None else trigger,
        count - 1, slot.destination, tuple(f for one in sets for f in one),
    )  # fmt: skip


def with_type(table: Animation, number: int, type_number: int) -> Animation:
    """The slot as ``type_number``: its trigger, frame count and number kept,
    the destination and frames kept where the new type reads them the same
    way and started afresh where it does not."""
    one = _slot(table, number)
    new = TYPES[type_number]
    if new.kind is Kind.NONE:
        raise EditRefused("type $00 animates nothing")
    destination = one.destination
    same_family = (one.type.kind is Kind.TILES) == (new.kind is Kind.TILES)
    if not same_family or (type_number == 0x0F) != (one.type.number == 0x0F):
        destination = new_slot(number, type_number).destination
    if new.kind is Kind.BACKGROUND:
        destination = 0
    if new.kind in (Kind.COLOURS, Kind.MIRRORED_COLOURS, Kind.ROTATION) and (
        one.type.kind not in (Kind.COLOURS, Kind.MIRRORED_COLOURS, Kind.ROTATION)
    ):
        destination = new_slot(number, type_number).destination
    kept_kind = tools._frame_kind(one.type, one.destination)
    new_kind = tools._frame_kind(new, destination)
    count = tools.frame_count(new, one.trigger, one.last_frame)
    if new_kind == kept_kind and same_family and len(one.frames) == count:
        frames = one.frames
    else:
        frames = tuple(_blank_frame(type_number, destination) for _ in range(count))
    return _put(
        table, Slot(number, new, one.trigger, one.last_frame, destination, frames)
    )


def with_trigger(table: Animation, number: int, trigger: int) -> Animation:
    """The slot on ``trigger``: a trigger with two lists of frames where it
    had one copies the list, and one with a single list keeps the first."""
    one = _slot(table, number)
    new = Trigger(trigger)
    if one.type.kind is Kind.ROTATION or not one.frames:
        return _put(table, replace(one, trigger=new))
    sets = _sets(one)
    wanted = new.frame_sets
    sets = (sets + [list(sets[0])])[:wanted] if wanted > len(sets) else sets[:wanted]
    return _put(table, _reshaped(one, sets, new))


def with_frame_count(table: Animation, number: int, count: int) -> Animation:
    """A rotation's frames between turns, or any other slot's number of
    frames: frames added at the end copy the last, in every list."""
    one = _slot(table, number)
    if not 1 <= count <= 256:
        raise EditRefused("an animation has 1 to 256 frames")
    if one.type.kind is Kind.ROTATION:
        return _put(table, replace(one, last_frame=count - 1))
    sets = [(s + [s[-1]] * count)[:count] for s in _sets(one)]
    return _put(table, _reshaped(one, sets))


def with_destination(table: Animation, number: int, destination: int) -> Animation:
    """The slot writing somewhere else. Colours: the first colour in the low
    byte, the count less one above it; a change between one colour and a
    run changes what a frame is, and the frames start again."""
    one = _slot(table, number)
    before = tools._frame_kind(one.type, one.destination)
    after = tools._frame_kind(one.type, destination)
    frames = one.frames
    if before != after:
        frames = tuple(_blank_frame(one.type.number, destination) for _ in frames)
    return _put(table, replace(one, destination=destination & 0xFFFF, frames=frames))


def with_tile_place(table: Animation, number: int, place: str, tile: int) -> Animation:
    """A tile slot writing into graphics slot ``place`` from its ``tile``."""
    one = _slot(table, number)
    from shiny_mushroom.animation_words import places_for

    found = next((p for p in places_for(one.type) if p.name == place), None)
    if found is None:
        raise EditRefused(f"a {one.type.number:02X} animation cannot write {place}")
    return with_destination(table, number, word_of(found, tile))


def with_colours(table: Animation, number: int, first: int, count: int) -> Animation:
    if not (0 <= first <= 0xFF and 1 <= count <= 0x80):
        raise EditRefused("colours are $00-$FF, a run 1 to 128 of them")
    return with_destination(table, number, (count - 1) << 8 | first)


def with_frame(
    table: Animation, number: int, index: int, frame: Frame, second: bool = False
) -> Animation:
    one = _slot(table, number)
    sets = _sets(one)
    which = 1 if second and len(sets) > 1 else 0
    sets[which][index] = frame
    return _put(table, _reshaped(one, sets))


def add_frame(table: Animation, number: int, index: int | None = None) -> Animation:
    """A frame after ``index`` (the end by default), a copy of the one
    there, in every list."""
    one = _slot(table, number)
    sets = _sets(one)
    if not sets:
        raise EditRefused("a colour rotation has no frames, only a speed")
    at = len(sets[0]) - 1 if index is None else index
    for s in sets:
        s.insert(at + 1, s[at])
    return _put(table, _reshaped(one, sets))


def remove_frame(table: Animation, number: int, index: int) -> Animation:
    one = _slot(table, number)
    sets = _sets(one)
    if not sets or len(sets[0]) == 1:
        raise EditRefused("an animation keeps one frame at least")
    for s in sets:
        del s[index]
    return _put(table, _reshaped(one, sets))


def move_frame(
    table: Animation, number: int, index: int, step: int, second: bool = False
) -> tuple[Animation, int]:
    one = _slot(table, number)
    sets = _sets(one)
    s = sets[1 if second and len(sets) > 1 else 0]
    to = index + step
    if not 0 <= to < len(s):
        raise EditRefused("no frame there")
    s[index], s[to] = s[to], s[index]
    return _put(table, _reshaped(one, sets)), to


def frame_lists(slot: Slot) -> list[list[Frame]]:
    """The slot's frames as its lists: one, or two for a trigger that
    switches between them."""
    return _sets(slot)


def frame_tile(slot: Slot, frame: Frame) -> int:
    """Which tile of its file a tile frame starts at."""
    per = 16 if slot.type.number == 0x0F else 32
    return frame.offset // per


def tile_frame(slot: Slot, file: int, tile: int) -> Frame:
    per = 16 if slot.type.number == 0x0F else 32
    return Frame(file, tile * per)


# -- the budget ----------------------------------------------------------------


@dataclass(frozen=True)
class Budget:
    """The heaviest frame's uploads against what a VBlank carries."""

    worst: int
    group: int
    streaming: int
    budget: int = VBLANK_BUDGET

    @property
    def total(self) -> int:
        return self.worst + self.streaming

    @property
    def over(self) -> bool:
        return self.total > self.budget

    @property
    def lines(self) -> int:
        """About how many lines at the top of the picture are black on the
        heaviest frame: one for every 160 bytes or so past the budget."""
        return 0 if not self.over else -(-(self.total - self.budget) // 160)

    def words(self) -> str:
        streaming = (
            f" and {self.streaming} of the compact level's streaming"
            if self.streaming
            else ""
        )
        head = (
            f"{self.worst:,} bytes of animation on the heaviest frame "
            f"(slots {self.group}, {self.group + 8}, {self.group + 16} and "
            f"{self.group + 24}){streaming}: {self.total:,} of the "
            f"{self.budget:,} a frame's VBlank carries"
        )
        if not self.over:
            return head + "."
        return (
            head + f". Past it, the top of the picture stays black on those "
            f"frames -- up to about {self.lines} line"
            f"{'s' if self.lines != 1 else ''}, one frame in eight; the "
            "animation itself still lands."
        )


def budget(
    level: Animation | None, global_table: Animation | None, compact: bool
) -> Budget:
    worst, group = tools.worst_frame_bytes([level, global_table])
    return Budget(worst, group, COMPACT_STREAM_BYTES if compact else 0)


def problems(
    table: Animation, files: Mapping[int, int], compact: bool
) -> tuple[str, ...]:
    """What the build would say about ``table``, in its words."""
    return tools.check(table, files, compact).problems


__all__ = [
    "PLACES",
    "Budget",
    "EditRefused",
    "add_frame",
    "add_slot",
    "budget",
    "duplicate_slot",
    "frame_lists",
    "move_frame",
    "move_slot",
    "new_slot",
    "place_of",
    "problems",
    "remove_frame",
    "remove_slot",
    "with_colours",
    "with_destination",
    "with_frame",
    "with_frame_count",
    "with_tile_place",
    "with_trigger",
    "with_type",
]
