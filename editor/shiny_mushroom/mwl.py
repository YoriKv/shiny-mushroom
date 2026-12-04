"""The Lunar Magic level container, which is how the disassembly stores a level.

A level's bytes are not in the ``.asm`` tree as bytes. ``smw/src/SMW/levels/``
holds 245 ``.mwl`` files -- Lunar Magic's own level format -- and Bank ``$06``,
``$07`` and ``$0C`` reach into them with a macro that reads the container's
offset table and ``incbin``\\ s one region out of it::

    %SMW_InsertLevelData(LEVEL_L1_105, 105, SMW_U, LAYER_1)

So a saved edit is a rewritten ``.mwl``, not a patched ROM, and this module is
what rewrites one. Editing anything else about the file is out of scope on
purpose: the regions this does not understand are copied through untouched, so
a level round-trips byte for byte and Lunar Magic can still open the result.

**The layout, as every file in the tree has it.** Four magic bytes, two lengths,
an unused word, the tool's own signature string, and then at ``$40`` a table of
eight ``(offset, size)`` pairs. The regions follow the table contiguously in
table order, the last one ending at the end of the file -- all 245 of them,
without exception, which is what lets a rewrite simply re-lay them out rather
than having to preserve holes.

Each data region begins with eight bytes of its own that the macro skips
(:data:`REGION_HEADER`), so the payload is what comes after them. For Layer 1
that payload is the five-byte level header followed by the object stream; for
the sprite region it is the sprite header byte followed by the sprite records.
Both end in the ``$FF`` their loaders stop at.

The eight are ``flags(4) address(3) 00``: the address is the one the level's
pointer-table entry held in the ROM the tool extracted from, and for Layer 2
the flags say what kind of thing that was: their first byte is Lunar Magic's
Layer 2 kind byte, ``bbBBVFCT``. Any of :data:`LAYER2_BACKGROUND`'s three
bits set -- ``C`` a custom background, ``V`` a vanilla one, ``F`` a tilemap
of 16-bit words -- means the level's Layer 2 was a **background**, and the
payload is then the tilemap Lunar Magic decoded, as 16-bit words whose low
byte is the tile and whose high byte its page within the background group
``bbBB`` names (:meth:`Container.layer2_tiles`); none set means an object
stream, shaped like Layer 1's.
The address is a fact about somebody else's ROM, so nothing here resolves it;
the tilemap is what says which background, by content
(:meth:`Container.layer2_tilemap`).

**What else is in there.** The eight regions are level information, Layer 1,
Layer 2, sprites, palette, secondary entrances, ExAnimation, and the ExGFX and
bypass words, in that order -- Lunar Magic's format, written up at
https://github.com/Ankouno/SMW-Data/blob/master/Misc/MWL%20File%20Format.md.
The disassembly inserts three of them, and the editor writes a fourth: the
ExGFX words are where a level's own graphics row lives
(:attr:`Container.graphics_row`, :meth:`Container.with_graphics_row`) --
Lunar Magic's record of which file each graphics slot loads, which the
``level-graphics`` feature reads through a fragment the build derives from the
containers (:mod:`smw_tools.level_graphics`). The other four are the tool's record of
things the ROM keeps elsewhere: nothing in this build reads them, and they
matter to whoever opens the file next -- Lunar Magic, or a container imported
from another hack. They are carried through a save untouched, and read here
only far enough to say what a container holds: :data:`REGION_NAMES`,
:meth:`Container.region_size`, :attr:`Container.custom_palette`,
:attr:`Container.secondary_entrances` and :attr:`Container.has_exanimation`.
"""

from __future__ import annotations

import struct
from collections.abc import Sequence
from dataclasses import dataclass, replace

from shiny_mushroom.extended_header import from_stream as _music_and_time
from shiny_mushroom.header import HEADER_SIZE
from shiny_mushroom.hexnum import hexnum
from smw_tools import arrivals, lunar_magic_container
from smw_tools.layer3_settings import from_bypass as _layer3_from_bypass
from smw_tools.level_dimensions import slot_mode as _dimensions_mode
from smw_tools.level_dimensions import with_container_mode as _with_dimensions_mode
from smw_tools.level_graphics import (
    BYPASS_BYTES,
    FRESH_REGION,
    INHERIT_ROW,
    bypass_with_row,
    row_from_bypass,
)
from smw_tools.lunar_magic_container import INFO_BYTES as LUNAR_MAGIC_INFO_BYTES
from smw_tools.lunar_magic_container import INFO_FORMAT as LUNAR_MAGIC_INFO_FORMAT
from smw_tools.lunar_magic_levels import HEADER_INFO_OFFSETS as _HEADER_INFO_OFFSETS
from smw_tools.lunar_magic_levels import slot_main as _slot_main
from smw_tools.lunar_magic_levels import slot_settings as _lunar_magic_settings
from smw_tools.lunar_magic_levels import with_container_main as _with_main
from smw_tools.lunar_magic_levels import (
    with_container_settings as _with_lunar_magic_settings,
)

#: What a level container starts with. Checked rather than assumed, because the
#: alternative to noticing is writing a rebuilt table over something else's file.
#: Two letters, a byte the tool varies, and the format: 2 is what Lunar Magic
#: 2.53 wrote -- every container the disassembly ships -- and 3 is what 3.x
#: writes, with the level-information region carrying its four extra bytes
#: (:mod:`smw_tools.lunar_magic_levels`). A blank container starts as 2.
MAGIC = b"LMS\x02"
MAGIC_PREFIX = lunar_magic_container.MAGIC_PREFIX
FORMATS = (2, 3)

#: Where the region table starts, and how wide one entry is. The table's *length*
#: is not stored: it runs from here to wherever the first region begins, which is
#: eight entries in every file the disassembly carries. The build reads the same
#: table, so the two figures are :mod:`smw_tools.lunar_magic_container`'s.
TABLE_START = lunar_magic_container.TABLE_START
ENTRY_SIZE = lunar_magic_container.ENTRY_SIZE

#: Bytes at the front of a data region that belong to the container rather than
#: to the level -- what the insertion macro adds ``$08`` to skip. Copied through
#: unchanged: a rewrite that dropped them would shift every payload eight bytes.
#: :data:`INFO` and :data:`EXGFX` are fields to their first byte and have no such
#: header, so :meth:`Container.payload` is for the data regions only.
REGION_HEADER = 8

#: Which table entry holds what, in the order Lunar Magic writes the eight. The
#: three the editor writes are Layer 1 -- the level header and its object
#: stream -- the sprite list, and the ExGFX words the level's graphics row is
#: kept in; Layer 2 is written for the levels whose pointer names one. The
#: other four are carried through without being changed, and read only to say
#: they are there.
INFO = lunar_magic_container.INFO_SLOT
LAYER1 = 1
LAYER2 = 2
SPRITES = 3
PALETTE = 4
ENTRANCES = 5
EXANIMATION = 6
EXGFX = lunar_magic_container.BYPASS_SLOT

#: What to call each container region in a view of what a container holds.
REGION_NAMES = {
    INFO: "Level information",
    LAYER1: "Layer 1",
    LAYER2: "Layer 2",
    SPRITES: "Sprites",
    PALETTE: "Palette",
    ENTRANCES: "Secondary entrances",
    EXANIMATION: "ExAnimation",
    EXGFX: "ExGFX and bypasses",
}

#: The regions the disassembly never inserts and the editor never writes --
#: Lunar Magic's own record, which only a tool reading the file acts on.
CARRIED = (INFO, PALETTE, ENTRANCES, EXANIMATION)

#: A row keeping every graphics slot the tileset's -- what a container with no
#: row reads -- is :data:`smw_tools.level_graphics.INHERIT_ROW`, imported above.

#: The :data:`EXGFX` region as every shipped container has it, and as a blank
#: one starts: no file in any of the row's nine words, the tool's no-file
#: number in ``AN2``, ``LT3``, ``BG2``, ``BG3`` and ``SP1``, and the stock
#: Layer 3 files ``GFX28``-``GFX2B`` in the last four.
STOCK_EXGFX = FRESH_REGION

#: Bytes per secondary entrance in the :data:`ENTRANCES` region, after the
#: region's own eight.
ENTRANCE_SIZE = 8

#: The Layer 2 region's first byte is Lunar Magic's Layer 2 kind byte,
#: ``bbBBVFCT``, the one its cartridge keeps per level. ``C`` marks a custom
#: background, ``V`` a vanilla one, and ``F`` a background whose words carry
#: a page in the group the top four bits, ``bbBB``, name. Lunar Magic sets
#: ``F`` on every background it exports (``06``, ``16``, ``76``, ``0C``), the
#: disassembly's own containers carry ``F`` alone (``04``), and an object
#: Layer 2 carries none of the three (``00``) -- so any of them is a
#: background.
LAYER2_CUSTOM = 0x02
LAYER2_GROUPED = 0x04
LAYER2_VANILLA = 0x08
LAYER2_BACKGROUND = LAYER2_CUSTOM | LAYER2_GROUPED | LAYER2_VANILLA
LAYER2_GROUP_SHIFT = 4

#: Background pages: the first, and sixteen to a group. A tile's page is
#: ``$80 + 16*group + high byte``; the container a project keeps its pages in
#: numbers them ``$80``-``$FF``, so groups 8-15 -- which Lunar Magic's
#: cartridge can address and no hack measured uses -- have no number here.
BACKGROUND_PAGE = 0x80
BACKGROUND_PAGES_PER_GROUP = 0x10
LAST_BACKGROUND_PAGE = 0xFF
#: The pages the stock background table holds, and so the only ones this
#: cartridge draws a background from today.
STOCK_BACKGROUND_PAGES = (0x80, 0x81)

#: How a background tilemap is laid out in the region -- two halves of sixteen
#: columns, each padded to thirty-two rows of 16-bit words -- and how the game
#: keeps it: the same two halves, twenty-seven rows deep, one byte per tile
#: (``SMW_BufferBGTilemap_Main`` decodes into exactly that). Folding one into
#: the other takes the first twenty-seven rows of each half and the low byte
#: of each word; the high byte is the tile's page within its background group
#: (:meth:`Container.layer2_tiles`), which the stock ROM never stores -- its
#: loader gives a whole background one page, by the blob's address. Rows
#: twenty-seven to thirty-one are rows Lunar Magic's cartridge draws and the
#: stock form has not got: a stock blob is matched on the twenty-seven, and a
#: paged background (:mod:`smw_tools.custom_tiles`) keeps all thirty-two.
TILEMAP_COLUMNS = 16
TILEMAP_ROWS = 27
TILEMAP_PADDED_ROWS = 32
TILEMAP_HALVES = 2


class MwlError(ValueError):
    """A container that could not be read, or could not be rebuilt."""


@dataclass(frozen=True)
class Container:
    """One ``.mwl`` file, as the parts a rewrite has to put back.

    ``prefix`` is everything before the region table -- magic, lengths and the
    signature string -- and ``regions`` is one region per table entry, each the
    whole region including its eight-byte header. Between them they are the
    entire file, so :meth:`write` can rebuild it without consulting the original
    again.
    """

    prefix: bytes
    regions: tuple[bytes, ...]

    # -- reading ------------------------------------------------------------

    @classmethod
    def read(cls, data: bytes) -> Container:
        """Split a container into its regions.

        The table's length is derived from where the first region starts, which
        is the only thing in the file that says how many entries there are.
        """
        if (
            len(data) < TABLE_START + ENTRY_SIZE
            or data[:2] != MAGIC_PREFIX
            or data[3] not in FORMATS
        ):
            raise MwlError("not a Lunar Magic level container")
        first, _ = struct.unpack_from("<II", data, TABLE_START)
        if first < TABLE_START + ENTRY_SIZE or first > len(data):
            raise MwlError(f"region table cannot end at {hexnum(first, 0)}")
        count, remainder = divmod(first - TABLE_START, ENTRY_SIZE)
        if remainder:
            raise MwlError("region table is not a whole number of entries")
        regions = []
        for index in range(count):
            offset, size = struct.unpack_from(
                "<II", data, TABLE_START + index * ENTRY_SIZE
            )
            if offset + size > len(data):
                raise MwlError(f"region {index} runs past the end of the file")
            regions.append(data[offset : offset + size])
        return cls(prefix=data[:TABLE_START], regions=tuple(regions))

    def payload(self, region: int) -> bytes:
        """One region's contents, past the eight bytes the macro skips.

        This is what the assembler pulls into the ROM, and so what the editor
        reads a level out of: for :data:`LAYER1`, the five header bytes and the
        object stream; for :data:`SPRITES`, the sprite stream entire.

        A container whose table stops short of the region is a file this cannot
        read rather than an index error: the table's length is derived from
        where the first region starts, so a truncated one is short by however
        many entries it lost.
        """
        if not 0 <= region < len(self.regions):
            raise MwlError(f"there is no region {region} in this container")
        return self.regions[region][REGION_HEADER:]

    @property
    def recorded_level(self) -> int | None:
        """The level number the tool stamped the container with, or ``None``.

        The :data:`INFO` region opens with a little-endian word saying which
        level Lunar Magic extracted, ahead of the secondary header and midway
        bytes it records beside it. It is a *record*, not a binding -- the
        disassembly connects containers to levels through the pointer tables,
        and for the Chocolate Island 2 sub-files the two genuinely disagree --
        which is exactly why it is worth being able to read.
        """
        info = self._region(INFO)
        if len(info) < 2:
            return None
        return info[0] | (info[1] << 8)

    @property
    def format(self) -> int:
        """The container format, the file's fourth byte: one of :data:`FORMATS`."""
        return self.prefix[3]

    @property
    def lunar_magic_settings(self) -> bytes | None:
        """The level's own three bytes out of the four Lunar Magic keeps
        beyond the stock secondary header, where the container carries them
        -- a format-3 file's level-information region -- and ``None`` where
        it does not (:func:`smw_tools.lunar_magic_levels.slot_settings`).
        What the same four say of the main entrance is
        :attr:`level_arrivals`."""
        return _lunar_magic_settings(self.format, self._region(INFO))

    @property
    def holds_lunar_magic_settings(self) -> bool:
        """Whether the container has somewhere to keep Lunar Magic's bytes: a
        format-3 file whose level-information region is the tool's
        sixty-four bytes. What :meth:`with_lunar_magic_settings` needs."""
        return (
            self.format >= LUNAR_MAGIC_INFO_FORMAT
            and len(self._region(INFO)) == LUNAR_MAGIC_INFO_BYTES
        )

    @property
    def secondary_header(self) -> bytes | None:
        """The level's four secondary-header bytes as the container records
        them, or ``None`` for a container that carries no Lunar Magic bytes
        -- :attr:`lunar_magic_settings`' terms. Beside the entrance, they hold
        what is the level's own: its Layer 2 scroll, its Layer 3 setting, its
        midway screen, the no-Yoshi-intro flag and the two layout bits that
        say which axis an arrival's screen is on."""
        if not self.holds_lunar_magic_settings:
            return None
        info = self._region(INFO)
        return bytes(info[at] for at in _HEADER_INFO_OFFSETS)

    @property
    def level_arrivals(self) -> bytes | None:
        """The level's main and midway entrance as two rows of the arrival
        table (:mod:`smw_tools.arrivals`), or ``None`` for a container that
        carries no Lunar Magic bytes -- :attr:`lunar_magic_settings`' terms.

        The main row is the stock secondary header's entrance bits under the
        ones Lunar Magic adds; the midway row is the midway screen alone, or
        the level's own midway entrance where the file gives it one."""
        info = self._region(INFO)
        main = _slot_main(self.format, info)
        midway = arrivals.slot_midway(self.format, info)
        if main is None or midway is None:
            return None
        header3 = info[_HEADER_INFO_OFFSETS[2]]
        if arrivals.midway_is_separate(midway):
            row = arrivals.midway_row(0, arrivals.from_midway(midway, header3))
        else:
            row = arrivals.midway_row(arrivals.midway_screen(midway, header3))
        return arrivals.main_row(main) + row

    @property
    def entrance_rows(self) -> dict[int, bytes]:
        """The secondary entrances the container records, by entrance
        number, each as a row of the arrival table with no destination
        written: a record arrives in whatever level the container is read
        by, which the file does not decide."""
        return arrivals.container_entrances(self._region(ENTRANCES), 0)

    def with_level_arrivals(self, rows: bytes) -> Container:
        """This container with the level's main and midway rows of the
        arrival table written as Lunar Magic keeps an entrance: the main one
        over the entrance bits of the stock header and of the tool's four
        bytes, the midway one in the midway bytes -- its screen's low four
        bits in the stock header beside it -- and every other bit of the
        region as it was. Refused on :meth:`with_lunar_magic_settings`'
        terms."""
        if not self.holds_lunar_magic_settings:
            raise MwlError(
                "this container does not keep Lunar Magic's entrances: it takes "
                f"a format-{LUNAR_MAGIC_INFO_FORMAT} file with the tool's "
                f"{LUNAR_MAGIC_INFO_BYTES}-byte level-information region"
            )
        if len(rows) != 2 * arrivals.ROW_BYTES:
            raise MwlError(
                f"a level's entrances are {2 * arrivals.ROW_BYTES} bytes, "
                f"not {len(rows)}"
            )
        main = arrivals.from_secondary(rows[: arrivals.ROW_BYTES])
        if not isinstance(main, arrivals.Arrival):
            raise MwlError("a level's main entrance cannot leave for the overworld")
        info = _with_main(self._region(INFO), replace(main, level=None))
        screen, own = arrivals.from_midway_row(rows[arrivals.ROW_BYTES :])
        at = _HEADER_INFO_OFFSETS[2]
        held = arrivals.slot_midway(self.format, info) or bytes(arrivals.MIDWAY_BYTES)
        if own is None:
            midway = bytes(
                (
                    (
                        held[0]
                        & ~(arrivals.SEPARATE_MIDWAY | arrivals.MIDWAY_SCREEN_HIGH)
                    )
                    & 0xFF
                    | (screen & 0x10),
                    *held[1:],
                )
            )
            header3 = (info[at] & 0x0F) | (screen & 0x0F) << 4
        else:
            midway, header3 = arrivals.onto_midway(own, held, info[at])
        info = arrivals.with_container_midway(info, midway)
        info = info[:at] + bytes([header3]) + info[at + 1 :]
        regions = list(self.regions)
        regions[INFO] = info
        return replace(self, regions=tuple(regions))

    def with_lunar_magic_settings(self, settings: bytes) -> Container:
        """This container with ``settings`` written where a format-3 file
        keeps them, every other byte of the region as it was. Refused for a
        container that cannot hold them (:attr:`holds_lunar_magic_settings`):
        a format before 3 reads the region as no settings whatever is written
        there, and a region that is not the tool's sixty-four bytes has no
        such offsets."""
        if not self.holds_lunar_magic_settings:
            raise MwlError(
                "this container does not keep Lunar Magic settings: it takes "
                f"a format-{LUNAR_MAGIC_INFO_FORMAT} file with the tool's "
                f"{LUNAR_MAGIC_INFO_BYTES}-byte level-information region"
            )
        info = self._region(INFO)
        regions = list(self.regions)
        regions[INFO] = _with_lunar_magic_settings(info, settings)
        return replace(self, regions=tuple(regions))

    @property
    def dimensions_byte(self) -> bytes | None:
        """The level dimensions byte a format-3 file keeps in its
        level-information region, between the Lunar Magic bytes -- its
        horizontal level mode -- and ``None`` where the container has none
        (:func:`smw_tools.level_dimensions.slot_mode`)."""
        found = _dimensions_mode(self.format, self._region(INFO))
        return None if found is None else bytes([found])

    def with_dimensions_byte(self, dimensions: bytes) -> Container:
        """This container with the byte written where a format-3 file keeps
        it, every other byte of the region as it was. Refused for a container
        that cannot hold it, on :attr:`holds_lunar_magic_settings`' terms:
        the same region."""
        if not self.holds_lunar_magic_settings:
            raise MwlError(
                "this container does not keep a level dimensions byte: it "
                f"takes a format-{LUNAR_MAGIC_INFO_FORMAT} file with the tool's "
                f"{LUNAR_MAGIC_INFO_BYTES}-byte level-information region"
            )
        if len(dimensions) != 1:
            raise MwlError(f"the dimensions are one byte, not {len(dimensions)}")
        info = self._region(INFO)
        regions = list(self.regions)
        regions[INFO] = _with_dimensions_mode(info, dimensions[0])
        return replace(self, regions=tuple(regions))

    @property
    def layer3_settings(self) -> bytes:
        """The four Layer 3 bytes this container carries, as the cartridge's
        tables keep them (:func:`smw_tools.layer3_settings.from_bypass`).

        Lunar Magic spreads its own Layer 3 settings across the *high* bytes
        of the sixteen bypass words, whose low bytes are the graphics files
        -- so a container that names no file still carries these, and every
        shipped one reads as a level that says nothing. What the two scroll
        settings' values mean is the caveat that module states.
        """
        region = self._region(EXGFX)
        return _layer3_from_bypass(region).row

    @property
    def music_and_time(self) -> bytes:
        """The three music and time bytes this container's level names, as
        the cartridge's tables keep them
        (:func:`shiny_mushroom.extended_header.from_stream`).

        A Lunar Magic hack says both with objects ``26`` and ``28`` in the
        level's own stream. This cartridge has no such objects, so an import
        reads the records here and :meth:`without_music_and_time` takes them
        out; every shipped container carries neither and reads as a level
        that says nothing.

        **Layer 1's stream only.** Whether a level's Layer 2 is a stream at
        all is the ROM's pointer to say and not the container's, and reading
        a background's bytes as records would find objects in a picture.
        """
        return _music_and_time(self.payload(LAYER1)[HEADER_SIZE:])[0]

    def without_music_and_time(self) -> Container:
        """This container with the two records out of its Layer 1 stream --
        see :attr:`music_and_time`. Every other byte of the file, the five
        header bytes included, comes through as it was, and a container
        carrying neither record comes back unchanged."""
        payload = self.payload(LAYER1)
        stream = _music_and_time(payload[HEADER_SIZE:])[1]
        if stream == payload[HEADER_SIZE:]:
            return self
        return self.replacing(LAYER1, payload[:HEADER_SIZE] + stream)

    @property
    def custom_palette(self) -> bool:
        """Whether the level says it uses the palette the container carries.

        Bit 0 of the Layer 1 region's first byte, and clear in all 245 shipped
        files: vanilla has no custom palettes, so their palette regions are a
        copy of what the ROM would have loaded anyway. An imported container
        with the bit set is one whose colours came with it.
        """
        layer1 = self._region(LAYER1)
        return bool(layer1) and bool(layer1[0] & 1)

    @property
    def carried_palette(self) -> bytes | None:
        """The palette the container carries, in Lunar Magic's order -- 256
        colours then the back area colour, 514 bytes -- or ``None`` for a
        container whose region is not that shape. Every shipped file
        carries one, a copy of what the ROM loads; whether the level *wears*
        it is :attr:`custom_palette`."""
        region = self._region(PALETTE)
        payload = region[REGION_HEADER:]
        return payload if len(payload) == 514 else None

    @property
    def secondary_entrances(self) -> int:
        """How many secondary entrances the container records.

        :data:`ENTRANCE_SIZE` bytes each after the region's own eight. The
        disassembly keeps its secondary entrances in the ROM's tables rather
        than in the containers, so these are Lunar Magic's copy, and only a
        tool inserting the file acts on them -- an import, which reads
        :attr:`entrance_rows`.
        """
        entrances = self._region(ENTRANCES)
        return max(0, len(entrances) - REGION_HEADER) // ENTRANCE_SIZE

    @property
    def layer2_kind(self) -> int | None:
        """Lunar Magic's Layer 2 kind byte, ``bbBBVFCT``, out of the Layer 2
        region's own header -- ``None`` where the region has none."""
        layer2 = self._region(LAYER2)
        return layer2[0] if len(layer2) >= 4 else None

    @property
    def layer2_is_background(self) -> bool:
        """Whether the level's Layer 2, where the tool extracted it from, was a
        background tilemap rather than an object stream -- ``C``, ``F`` or
        ``V`` of the kind byte (:data:`LAYER2_BACKGROUND`)."""
        kind = self.layer2_kind
        return kind is not None and bool(kind & LAYER2_BACKGROUND)

    @property
    def layer2_group(self) -> int:
        """The background group a background's pages are counted in: the kind
        byte's ``bbBB`` where ``F`` is set, group 0 where it is clear."""
        kind = self.layer2_kind or 0
        return kind >> LAYER2_GROUP_SHIFT if kind & LAYER2_GROUPED else 0

    def _layer2_words(self, rows: int) -> list[int] | None:
        """A background's 16-bit words in the game's order -- the left half's
        ``rows`` rows, then the right half's -- or ``None``."""
        if not self.layer2_is_background or not 0 < rows <= TILEMAP_PADDED_ROWS:
            return None
        words = self.payload(LAYER2)
        half = TILEMAP_COLUMNS * TILEMAP_PADDED_ROWS * 2
        if len(words) < half * TILEMAP_HALVES:
            return None
        kept = TILEMAP_COLUMNS * rows * 2
        return [
            int.from_bytes(words[at : at + 2], "little")
            for start in range(0, half * TILEMAP_HALVES, half)
            for at in range(start, start + kept, 2)
        ]

    def layer2_pages(self, rows: int = TILEMAP_ROWS) -> tuple[int, ...]:
        """Every background page the background's first ``rows`` rows draw
        from, ascending, numbered as the project's container numbers them --
        ``$80`` plus sixteen a group plus the word's high byte. A page past
        :data:`LAST_BACKGROUND_PAGE` (a group past 7) is listed as the number
        it would be, which no container holds. Empty for a region that is not
        a background."""
        words = self._layer2_words(rows)
        if words is None:
            return ()
        first = BACKGROUND_PAGE + self.layer2_group * BACKGROUND_PAGES_PER_GROUP
        return tuple(sorted({first + (word >> 8) for word in words}))

    def layer2_tiles(self, rows: int = TILEMAP_PADDED_ROWS) -> tuple[int, ...] | None:
        """The background's tiles as the project numbers them, both halves,
        ``rows`` rows each -- all thirty-two unless asked, the shape of a
        paged background -- in the game's order: ``page << 8 | tile``, the
        page as :meth:`layer2_pages` counts it. ``None`` for a region that is
        not a background, one too short for the layout, or one with a page
        past :data:`LAST_BACKGROUND_PAGE` -- a tile no container can name."""
        words = self._layer2_words(rows)
        if words is None:
            return None
        first = BACKGROUND_PAGE + self.layer2_group * BACKGROUND_PAGES_PER_GROUP
        tiles = tuple((first + (word >> 8)) << 8 | word & 0xFF for word in words)
        if any(tile >> 8 > LAST_BACKGROUND_PAGE for tile in tiles):
            return None
        return tiles

    @property
    def layer2_stock_page(self) -> int | None:
        """The one stock background page every drawn tile of the background
        is on -- ``$80`` or ``$81`` -- or ``None`` where it uses another page,
        more than one, or is not a background: a background the stock loader
        could draw, which gives the whole of one blob one page."""
        pages = self.layer2_pages()
        if len(pages) == 1 and pages[0] in STOCK_BACKGROUND_PAGES:
            return pages[0]
        return None

    def layer2_tilemap(self) -> bytes | None:
        """The background tilemap the Layer 2 region holds, as the game keeps
        one: both halves, :data:`TILEMAP_ROWS` deep, one byte per tile -- what
        an LC_RLE1 blob under ``levels/backgrounds/`` decodes to, so the two
        compare byte for byte. ``None`` for a region that is not a background,
        or one too short to hold the layout.
        """
        if not self.layer2_is_background:
            return None
        words = self.payload(LAYER2)
        half = TILEMAP_COLUMNS * TILEMAP_PADDED_ROWS * 2
        if len(words) < half * TILEMAP_HALVES:
            return None
        kept = TILEMAP_COLUMNS * TILEMAP_ROWS * 2
        return b"".join(
            words[start : start + kept : 2]
            for start in range(0, half * TILEMAP_HALVES, half)
        )

    @property
    def has_exanimation(self) -> bool:
        """Whether the container carries ExAnimation data. Empty in every
        shipped file -- the region is written, with nothing after its header."""
        return len(self._region(EXANIMATION)) > REGION_HEADER

    @property
    def graphics_row(self) -> bytes:
        """The level's own graphics row, sixteen words in
        :data:`smw_tools.level_graphics.SLOTS` order, out of the
        :data:`EXGFX` words, ``$FFFF`` where the graphics slot keeps its
        tileset's file and, for the animated tiles, the game's own ``GFX33``.

        Lunar Magic's sixteen words, read by
        :func:`smw_tools.level_graphics.row_from_bypass`: ``$FFFF``, the
        tool's no-file number and a file part of ``$FFF`` are the tileset's,
        and any other number up to ``$FFE`` is the file -- in a slot whose
        enable bit (``G``, ``3`` or ``T`` in AN2's word) is set, every slot
        whose bit is clear being the tileset's. Every shipped container
        reads :data:`INHERIT_ROW`; :attr:`has_graphics_row` is whether this
        one does not.
        """
        region = self._region(EXGFX)
        if len(region) != BYPASS_BYTES:
            return INHERIT_ROW
        return row_from_bypass(region)

    @property
    def has_graphics_row(self) -> bool:
        """Whether any graphics slot of :attr:`graphics_row` names a file."""
        return self.graphics_row != INHERIT_ROW

    def region_size(self, region: int) -> int | None:
        """How many bytes the container gives one region, its own leading bytes
        included, or ``None`` for a region this file does not have.

        Whole regions rather than payloads, because what a region puts in front
        of its contents differs by region and this has to be answerable for all
        eight -- including the ones nothing here can read.
        """
        if not 0 <= region < len(self.regions):
            return None
        return len(self.regions[region])

    def _region(self, region: int) -> bytes:
        """One region, or empty for a container that does not go that far."""
        return self.regions[region] if region < len(self.regions) else b""

    # -- writing ------------------------------------------------------------

    def replacing(self, region: int, payload: bytes) -> Container:
        """This container with one region's payload swapped out.

        The region's own eight bytes are kept, and so is every other region --
        including the ones nothing here understands. That is what makes a saved
        level a *level* edit rather than a rewritten file: everything the editor
        has no opinion about comes through unchanged.
        """
        if not 0 <= region < len(self.regions):
            raise MwlError(f"there is no region {region} in this container")
        kept = self.regions[region][:REGION_HEADER]
        regions = list(self.regions)
        regions[region] = kept + bytes(payload)
        return Container(prefix=self.prefix, regions=tuple(regions))

    def with_layer2_tiles(self, tiles: Sequence[int]) -> Container:
        """This container with its Layer 2 region holding the background
        ``tiles`` -- both halves, thirty-two rows each, in the game's order,
        numbered ``page << 8 | tile`` with pages ``$80``-``$FF`` as
        :meth:`layer2_tiles` reads them back -- as Lunar Magic lays one out:
        each half thirty-two rows of 16-bit words, the high byte the page
        less ``$80``, and the kind byte a background of group 0. The rest of
        the region's header is kept."""
        rows = TILEMAP_PADDED_ROWS
        if len(tiles) != TILEMAP_COLUMNS * rows * TILEMAP_HALVES:
            raise MwlError(
                f"a background is {TILEMAP_COLUMNS * rows * TILEMAP_HALVES} "
                f"tiles, not {len(tiles)}"
            )
        words = bytearray()
        for tile in tiles:
            page = tile >> 8
            if not BACKGROUND_PAGE <= page <= LAST_BACKGROUND_PAGE:
                raise MwlError(f"tile {tile:#06x} is on no background page")
            words += ((page - BACKGROUND_PAGE) << 8 | tile & 0xFF).to_bytes(2, "little")
        if not 0 <= LAYER2 < len(self.regions):
            raise MwlError(f"there is no region {LAYER2} in this container")
        head = bytearray(
            self.regions[LAYER2][:REGION_HEADER].ljust(REGION_HEADER, b"\0")
        )
        head[0] = LAYER2_GROUPED
        regions = list(self.regions)
        regions[LAYER2] = bytes(head) + bytes(words)
        return Container(prefix=self.prefix, regions=tuple(regions))

    def recording(self, level: int) -> Container:
        """This container stamped with ``level`` as its recorded number.

        The one word :attr:`recorded_level` reads, rewritten in place; every
        other byte of the info region -- the secondary header and midway
        bytes Lunar Magic keeps beside it -- and every other region come
        through unchanged. Still a record rather than a binding: the pointer
        tables decide who reads the file, and this only makes the file agree
        with them.
        """
        info = self._region(INFO)
        if len(info) < 2:
            raise MwlError("this container has no info region to record a level in")
        if not 0 <= level <= 0xFFFF:
            raise MwlError(f"{level:#x} is not a level number a container can record")
        regions = list(self.regions)
        regions[INFO] = level.to_bytes(2, "little") + info[2:]
        return Container(prefix=self.prefix, regions=tuple(regions))

    def with_graphics_row(self, row: bytes) -> Container:
        """This container holding ``row`` as its graphics row.

        Each of the sixteen words is rewritten where it does not already
        read as the row says (:func:`smw_tools.level_graphics.
        bypass_with_row`), the enable bits in AN2's word following the slots
        that name a file -- and a word that already reads right is kept
        exactly, which is what makes a container rewritten with the row it
        already holds byte-identical. A row of all ``$FFFF`` is how a row is
        taken away: there is no file to delete, only words to put back to
        what names none.

        A container whose ExGFX region is not the tool's thirty-two bytes -- one
        made by hand, with nothing past the region's entry -- reads as no row, and
        stays as it is for the inherit row; the first row that names a file
        gives it :data:`STOCK_EXGFX` with the row written in.
        """
        if EXGFX >= len(self.regions):
            raise MwlError("this container has no ExGFX region to hold a graphics row")
        row = bytes(row)
        region = self.regions[EXGFX]
        if len(region) != BYPASS_BYTES:
            if row == INHERIT_ROW:
                return self
            region = STOCK_EXGFX
        regions = list(self.regions)
        regions[EXGFX] = bypass_with_row(region, row)
        return Container(prefix=self.prefix, regions=tuple(regions))

    def write(self) -> bytes:
        """Rebuild the file: the table re-derived, the regions laid out after it.

        Contiguously and in table order, which is how every container in the
        tree is already arranged -- so a container read and written back with
        nothing replaced is byte-identical, and one with a longer region simply
        pushes what follows it along.
        """
        table = bytearray()
        body = bytearray()
        start = TABLE_START + len(self.regions) * ENTRY_SIZE
        for region in self.regions:
            table += struct.pack("<II", start + len(body), len(region))
            body += region
        return bytes(self.prefix + table + body)


def read_level(data: bytes) -> tuple[bytes, bytes]:
    """A container's Layer 1 and sprite payloads: ``(header + objects, sprites)``.

    The pair the editor works in, and the same pair
    :func:`~shiny_mushroom.cart_image.object_stream` and
    :func:`~shiny_mushroom.cart_image.sprite_stream` cut out of a cartridge -- so a
    level read from the source tree and one read from a ROM are the same bytes,
    and :class:`~shiny_mushroom.edit.Level` cannot tell which it was handed.
    """
    container = Container.read(data)
    return container.payload(LAYER1), container.payload(SPRITES)


def layer2_payload(data: bytes) -> bytes:
    """A container's Layer 2 payload: five header bytes then the object stream.

    The same shape as :data:`LAYER1`'s, because for the twenty-six level
    numbers whose Layer 2 is a level rather than a background it *is* a level's
    object stream -- and the loader steps over the five in front of it exactly
    as it does Layer 1's.
    """
    return Container.read(data).payload(LAYER2)


def write_level(
    data: bytes,
    layer1: bytes,
    sprites: bytes,
    layer2: bytes | None = None,
    graphics: bytes | None = None,
    lunar_magic: bytes | None = None,
    dimensions: bytes | None = None,
    arrivals_rows: bytes | None = None,
    animation: bytes | None = None,
) -> bytes:
    """``data`` with its Layer 1 and sprite payloads replaced.

    ``layer1`` is the five header bytes followed by the object stream, because
    that is one region in the container and the header is not separable from it.

    ``layer2`` is the same shape for the Layer 2 region, and ``None`` -- the
    usual case -- leaves that region exactly as it was. A container is often
    reached for one of its three regions and not the others: a level whose
    Layer 2 is a background has one here that no bank inserts, and a level
    reading somebody else's Layer 2 writes that container for its Layer 2
    alone.

    ``graphics`` is the level's own graphics row for the ExGFX words
    (:meth:`Container.with_graphics_row`), and ``None`` leaves them alone.

    ``lunar_magic`` is the level's three Lunar Magic settings bytes, written
    into the level-information region where the container keeps them
    (:meth:`Container.with_lunar_magic_settings`) so a file copied out of
    the project agrees with the cartridge's tables; ``None`` leaves the
    region alone, and so does a container that has nowhere to keep them --
    every shipped container, of format 2 -- since the tables are what the
    build reads either way. ``arrivals_rows`` is the level's main and midway
    rows of the arrival table, written the same way and on the same terms
    (:meth:`Container.with_level_arrivals`). ``animation`` is region 6 --
    the level's animations -- whole, and ``None`` leaves it alone.
    """
    container = (
        Container.read(data).replacing(LAYER1, layer1).replacing(SPRITES, sprites)
    )
    if layer2 is not None:
        container = container.replacing(LAYER2, layer2)
    if graphics is not None:
        container = container.with_graphics_row(graphics)
    if lunar_magic is not None and container.holds_lunar_magic_settings:
        container = container.with_lunar_magic_settings(lunar_magic)
    if arrivals_rows is not None and container.holds_lunar_magic_settings:
        container = container.with_level_arrivals(arrivals_rows)
    # The dimensions byte the same way, into the same region.
    if dimensions is not None and container.holds_lunar_magic_settings:
        container = container.with_dimensions_byte(dimensions)
    # The level's animations: region 6 whole, where the container has one
    # and it moved.
    if (
        animation is not None
        and len(container.regions) > EXANIMATION
        and container.regions[EXANIMATION] != animation
    ):
        regions = list(container.regions)
        regions[EXANIMATION] = bytes(animation)
        container = Container(container.prefix, tuple(regions))
    return container.write()


def blank_container(level: int | None = None) -> bytes:
    """A minimal container holding an empty level -- what a brand-new file
    starts from.

    Eight regions in Lunar Magic's own order: the info region carries
    ``level`` as the recorded number (a record, not a binding -- the pointer
    tables are what connect a container to a level), the Layer 1 region a
    zeroed five-byte header and an object stream that is only its ``$FF``
    terminator, the sprite region an empty list, the ExGFX words
    :data:`STOCK_EXGFX` -- no row, but a region a row can be written into --
    and the rest nothing past their own header bytes: no palette claimed,
    nothing carried.
    """
    info = (
        bytes(REGION_HEADER)
        if level is None
        else level.to_bytes(2, "little") + bytes(REGION_HEADER - 2)
    )
    empty = Container(
        prefix=MAGIC + bytes(TABLE_START - len(MAGIC)),
        regions=(info, *(bytes(REGION_HEADER) for _ in range(6)), STOCK_EXGFX),
    ).write()
    return write_level(empty, bytes(5) + b"\xff", b"\x00\xff")
