"""Everything needed to draw a level, as bytes, with no machine attached.

This is the seam the renderer sits behind. A snapshot is plain frozen data --
tilemaps, definitions, VRAM, CGRAM, the streams the level was built from -- and
is meant to outlive whatever produced it: a real core today
(:class:`~shiny_mushroom.emu.smw.SmwLevelLoader`), a static parser later, and
the two diffable against each other because they are the same type.

Outside :mod:`shiny_mushroom.emu` deliberately. Importing anything in that
package loads the ctypes binding, and the editor's rule is that native code
loads only in the emulator worker's process; a module that only wants to *read*
a snapshot -- :mod:`shiny_mushroom.level`, :mod:`shiny_mushroom.preview` and
the ``ui`` side -- must not pay for a core to name the type. The overworld's
answer to this file is
:class:`~shiny_mushroom.overworld_snapshot.OverworldSnapshot`.

Nothing here imports Qt: turning a snapshot into a picture is the ``ui`` side's
job.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from shiny_mushroom.addresses import (
    LAYER2_BG_PAGED_SIZE,
    LAYOUT_LAYER1_VERTICAL,
    MAP16_DEF_SIZE,
    MAP16_TILE_COUNT,
    PIPE_TABLES,
)
from shiny_mushroom.cart_image import LAYER2_PALETTE_BIT, LAYER2_PALETTE_TILESET
from shiny_mushroom.header import field_value
from shiny_mushroom.level_geometry import (
    BACKGROUND_ROWS,
    BLOCK,
    HORIZONTAL_ROWS,
    PAGED_BACKGROUND_ROWS,
    PlayerPosition,
    layer2_start,
)
from shiny_mushroom.sprite_art import SpriteTile, decode_tiles, encode_tiles
from shiny_mushroom.worker_protocol import flat_blobs, split_blob
from smw_tools.custom_tiles import (
    ABSENT_BACKGROUND_TILE,
    BACKGROUND_PAGE,
    PAGE_DEFINITION_BYTES,
)
from smw_tools.custom_tiles import ABSENT_TILE as CUSTOM_ABSENT_TILE
from smw_tools.features import BACKGROUND_ROWS_BLANK_TILE


def _definition(table: bytes, tile: int) -> bytes:
    """One Map16 tile's eight bytes, out of ``table``.

    Zero-padded past the end of the table rather than raising or coming back
    short: a hacked tilemap can name a Map16 tile the tileset does not define, and
    a blank one beats an exception -- or four bytes a caller unpacks as two
    entries -- out of the middle of a draw. Zeros point every quarter at VRAM
    tile 0, which is what the console would show for an undefined tile too.
    The same rule
    :meth:`~shiny_mushroom.overworld_snapshot.OverworldSnapshot.definition`
    follows, because the tilemaps are read the same way.
    """
    start = tile * MAP16_DEF_SIZE
    return table[start : start + MAP16_DEF_SIZE].ljust(MAP16_DEF_SIZE, b"\x00")


#: What the cartridge draws a tile of a page it does not hold as: the
#: stock empty tile, through the stock pointer.
ABSENT_TILE = CUSTOM_ABSENT_TILE

#: The background tile :meth:`LevelSnapshot.layer2_tile` answers for a row of
#: the tilemap a stock background has not got -- past every number a
#: background names, so it is never mistaken for one: on a cartridge that
#: fills those rows it is drawn as the blank Map16 tile, and on one that does
#: not, as nothing (:meth:`LevelSnapshot.background_definition`).
BACKGROUND_TAIL = 0x10000


@dataclass(frozen=True)
class LevelSnapshot:
    """Everything needed to draw a level, and nothing about how to draw it.

    This is the seam. Whatever produces one of these -- a real core today, a
    static parser later -- the renderer's input is the same, and the two can be
    diffed against each other because they are the same type.

    The Map16 tilemap is the level's tile *layout*; the Map16 definitions say
    which four 8x8 tiles each of its entries stands for; VRAM and CGRAM are the
    graphics and colours the game decompressed and uploaded for it. Together
    they are enough to draw the level and nothing has to be parsed out of the
    cartridge to do it. Deliberately not included: a screenshot. The PPU draws a
    256x224 window, which is a fraction of a level and the wrong shape for an
    editor.
    """

    level: int
    header: bytes
    map16_low: bytes
    map16_high: bytes

    #: 512 x 8 bytes, indexed by Map16 number -- the definitions the game's
    #: own pointer table resolved to, flattened. Flattened rather than left as
    #: pointers because the pointers are only meaningful next to the cartridge
    #: they index, and this type is meant to outlive the core that produced it.
    map16_defs: bytes

    vram: bytes
    cgram: bytes

    #: The level's sprite stream verbatim -- a one-byte header, three-byte
    #: records, terminator. Carried raw because reading it needs no emulator and
    #: no cartridge: see :mod:`shiny_mushroom.sprites`.
    sprites: bytes

    #: The level's Layer 1 object stream verbatim, from the first record to the
    #: terminator -- the five header bytes are :attr:`header` and are not
    #: repeated here. This is the level's *source*: the tilemap above is what
    #: the loader made of it, and carries no record of which object wrote which
    #: block. Read by :mod:`shiny_mushroom.objects`.
    objects: bytes

    #: ``$7E005B`` as the loader left it. Bit 0 selects the level's geometry.
    screen_mode: int

    #: The PPU fixed colour, 15-bit BGR. The backdrop a transparent pixel shows.
    back_area_color: int

    #: ``$7E00FE`` as the load left it: the level's height in pixels under the
    #: ``level-dimensions`` feature, and zero on a cartridge without it. The
    #: cartridge's own answer, so it already knows whether the level's mode
    #: takes a height and whether an entrance room stood in for the level;
    #: :attr:`rows` is what the picture and the records are shaped by.
    height: int = 0

    #: The four pipe tables, each :data:`~shiny_mushroom.addresses.PIPE_TILES`
    #: definitions long and in the order ``PipeMap16Ptrs`` holds them. Carried
    #: beside :attr:`map16_defs` rather than folded into it because the pipe
    #: tiles are the one case where a level does not have *a* definition: which
    #: of these four a pipe block is drawn from is decided by its column, every
    #: time the level is drawn -- see
    #: :data:`~shiny_mushroom.addresses.PIPE_TILES`.
    #:
    #: Empty on a snapshot made before this was captured, and on the overworld,
    #: which is what makes the renderer fall back to :attr:`map16_defs`.
    pipe_definitions: tuple[bytes, ...] = ()

    #: The custom pages the cartridge holds, ascending, and their
    #: definitions end to end -- 256 tiles of eight bytes a page, in the
    #: same order -- read off the cartridge's page directory where it
    #: carries the feature, and empty otherwise. A tile of a page listed
    #: resolves here; one of a custom page not listed is drawn as the
    #: cartridge draws it, as tile :data:`ABSENT_TILE`.
    custom_pages: tuple[int, ...] = ()
    custom_defs: bytes = b""

    #: Where the player starts, as the game itself worked it out during this
    #: load -- see :data:`~shiny_mushroom.addresses.PLAYER_X`. The editor draws
    #: him there, and a test run begins there unless the run overrides it. A
    #: :class:`~shiny_mushroom.level_geometry.PlayerPosition`, so
    #: it cannot be read as the floor he stands on; ``spawn.feet`` is that.
    spawn: PlayerPosition = PlayerPosition(0, 0)

    #: What each sprite number in this level draws, keyed by number, captured by
    #: making the game draw it. Empty for a number that draws nothing -- which
    #: is a real answer for a trigger like WarpHole, and *not* an answer for a
    #: sprite that was only missing its context, so a reader must treat it as
    #: "nothing was found" rather than "there is nothing to find".
    #:
    #: One capture per level rather than a cache keyed by sprite number: the
    #: same number looks different under a different sprite tileset, and the
    #: tileset belongs to the level.
    sprite_art: Mapping[int, tuple[SpriteTile, ...]] = field(default_factory=dict)

    #: How many extra bytes each custom number's records carry -- the built
    #: cartridge's own count table, read at load so every reader of this
    #: snapshot's sprite stream walks it with the stride the cartridge does.
    #: Empty on a build without the feature.
    extra_counts: Mapping[int, int] = field(default_factory=dict)

    #: Which blocks each object drew, as Map16 tilemap offsets, indexed the same
    #: way :attr:`objects` parses -- entry *n* belongs to the *n*th record.
    #:
    #: Empty unless the load was asked for them
    #: (:meth:`~shiny_mushroom.emu.smw.SmwLevelLoader.load`), because
    #: collecting them costs about half a load again. Empty is a usable
    #: answer everywhere: without it an object is known only by the block its
    #: record names, which is where the editor started.
    #:
    #: The record's own size field covers just the ``$01``-``$0E`` family; this
    #: covers all of them, because it is what the game's own routines did rather
    #: than what the format admits to. See
    #: :mod:`shiny_mushroom.emu.footprints`.
    footprints: tuple[frozenset[int], ...] = ()

    #: The Layer 2 background's tilemap as the loader decompressed it: two 16x27
    #: screens of Map16 numbers, low bytes and high -- two halves of 16x32 for
    #: a paged background (:attr:`background_rows`) -- which repeat across and
    #: down the level. Empty when the level's Layer 2 is a *level* -- then Layer
    #: 2 is in :attr:`map16_low` with Layer 1, above
    #: :func:`~shiny_mushroom.level_geometry.layer2_start`.
    layer2_low: bytes = b""
    layer2_high: bytes = b""

    #: The definitions a background's Map16 numbers index, from the cartridge's
    #: fixed background table. Separate from :attr:`map16_defs` because they are
    #: a different 512 Map16 tiles, not a different view of the same ones. A
    #: paged background's tiles past them -- a high byte of 2 or more, the
    #: page less ``$80`` -- are the held background pages' among
    #: :attr:`custom_pages`.
    layer2_defs: bytes = b""

    #: Whether this level's Layer 2 is a background rather than an object
    #: stream. From the cartridge's Layer 2 pointer table, not from RAM: the
    #: loader overwrites the pointer's bank byte with the background bank as it
    #: goes, so the ``$FF`` that marked it is gone by the time a capture runs.
    layer2_background: bool = False

    #: The Layer 2 object stream, when the level has one -- the records alone,
    #: cut out of the image exactly as :attr:`objects` is and readable by the
    #: same parser, because a Layer 2 level is a second pass of the same loop.
    #: Empty for a level whose Layer 2 is a background.
    layer2_objects: bytes = b""

    #: The five bytes in front of that stream: the Layer 2 stream's own copy of
    #: a level header, which the loader steps over without reading. Carried so
    #: an edit can put the stream back byte for byte.
    layer2_header: bytes = b""

    #: ``$7E1BE3`` as the loader left it -- whether the level asked for a Layer
    #: 3, and which kind. Zero for most levels.
    layer3_setting: int = 0

    #: Where the loader left Layer 3's scroll -- a *screen* offset into the
    #: 64x64 tilemap, not a level one. Lining it up against the level needs
    #: :attr:`camera_y` as well; see :func:`shiny_mushroom.layer3_render.layer3_origin`.
    layer3_x: int = 0
    layer3_y: int = 0

    #: ``$7E001A`` / ``$7E001C``, the Layer 1 scroll the loader left: where the
    #: camera is looking at the moment this capture was taken. It is what turns
    #: a screen offset into a level one, and every layer whose scroll is
    #: expressed against the screen needs it.
    camera_x: int = 0
    camera_y: int = 0

    #: Whether the level was laid out compactly when it was captured
    #: (``docs/smw/compact-levels.md``): VRAM words ``$2000``-``$2FFF`` hold
    #: BG2's and BG3's tiles -- chars ``$200``-``$2FF`` -- and the two layer
    #: tilemaps share ``$3000``-``$3FFF``. The cartridge's own decision, read
    #: out of the capture's RAM (:data:`smw_tools.level_graphics.COMPACT_RAM`,
    #: the word and its complement); false on a cartridge without the
    #: per-level graphics. The window keeps it describing the VRAM this
    #: snapshot holds, so a preview that lays BG2 and BG3 into a capture taken
    #: the stock way sets it too.
    compact: bool = False

    #: Whether the cartridge draws a stock background's five rows past its
    #: twenty-seven as the blank Map16 tile
    #: (:func:`smw_tools.features.fills_background_rows`, from the features
    #: the capture's cartridge was built with). False leaves them as the
    #: stock game does: VRAM nobody writes, which the editor draws as
    #: nothing. A paged background has all thirty-two rows either way.
    background_fill: bool = False

    #: What a preview of the level's animations carries on from
    #: (:mod:`shiny_mushroom.animation_preview`): the frame counter ``$14``
    #: the capture stopped on, the level animations' engine RAM
    #: (``$7FC000``-``$7FC0FF``, empty on a cartridge without the feature),
    #: the palette mirror CGRAM is copied from (``$0905``, 256 colours), and
    #: the work RAM the game's own tile animation uploads from
    #: (``$7E2000``-``$7EACFF``: ``GFX32`` and the animated tiles), and the
    #: engine's queue with each entry's bytes read out of the cartridge --
    #: what the next VBlank uploads
    #: (:func:`~shiny_mushroom.animation_preview.encode_queue`). Empty
    #: where a capture did not read them, which animates nothing of theirs.
    frame_counter: int = 0
    animation_ram: bytes = b""
    animation_queue: bytes = b""
    palette_mirror: bytes = b""
    animated_buffers: bytes = b""

    #: Wall-clock seconds the load took, for the status bar and for regression
    #: tests that would otherwise not notice a tenfold slowdown.
    duration: float = 0.0

    def tile(self, index: int) -> int:
        """The 16-bit Map16 number at ``index``."""
        return self.map16_low[index] | (self.map16_high[index] << 8)

    @property
    def background_rows(self) -> int:
        """How many rows each half of a Layer 2 background has: thirty-two
        for a paged background, whose two buffers are captured whole, and
        the stock background's twenty-seven otherwise."""
        if len(self.layer2_low) >= LAYER2_BG_PAGED_SIZE:
            return PAGED_BACKGROUND_ROWS
        return BACKGROUND_ROWS

    @property
    def background_tail_filled(self) -> bool:
        """Whether a stock background's five rows past its twenty-seven are
        drawn as the blank Map16 tile: on a cartridge that fills them
        (:attr:`background_fill`), and in a compact level, whose window
        draws them so on any cartridge (``docs/smw/compact-levels.md``)."""
        return self.background_fill or self.compact

    @property
    def background_shown_rows(self) -> int:
        """How many rows of the tilemap's thirty-two the background draws
        something in: all of them for a paged background or where a stock
        one's last five are filled (:attr:`background_tail_filled`), the
        stock twenty-seven otherwise."""
        if self.background_tail_filled:
            return PAGED_BACKGROUND_ROWS
        return self.background_rows

    def layer2_tile(self, index: int | None) -> int:
        """The 16-bit Map16 number Layer 2 holds at ``index``.

        Indexed into whichever buffer this level's Layer 2 lives in, so a caller
        works in tilemap offsets and does not have to know which kind it got.
        ``None`` -- a row a stock background has not got
        (:func:`~shiny_mushroom.level_geometry.layer2_index`) -- is
        :data:`BACKGROUND_TAIL`.
        """
        if index is None:
            return BACKGROUND_TAIL
        if self.layer2_background:
            return self.layer2_low[index] | (self.layer2_high[index] << 8)
        start = layer2_start(self.rows, self.vertical) + index
        return self.map16_low[start] | (self.map16_high[start] << 8)

    def layer2_definition(self, tile: int) -> bytes:
        """The eight bytes defining Layer 2's Map16 tile ``tile``.

        A background reads its own table and a Layer 2 level reads Layer 1's,
        because a Layer 2 level is drawn by the same object routines out of the
        same tileset.

        **A Layer 2 level under tileset $03 is drawn a palette bit higher**,
        which is not in the definitions and is why it is applied here. The
        routine that turns Map16 tiles into BG2's tilemap words
        (``SMW_BufferScrollingTiles_Layer2``, both the initial build and every
        scroll after it) ``ORA``s ``$1000`` into all four words of every
        Map16 tile when the level's FG/BG tileset is ``$03``, and does it for a
        Layer 2 *level* only -- the background arm of the same routine has no
        such step. So the cave's grey-green rock is drawn on Layer 1 and the
        same Map16 tile comes out yellow on Layer 2, which is what Donut Plains 2's
        moving platform is.
        """
        if self.layer2_background:
            return self.background_definition(tile)
        definition = self.definition(tile)
        if self.fg_bg_tileset != LAYER2_PALETTE_TILESET:
            return definition
        # The high byte of each little-endian tilemap word, which is where the
        # palette's top bit sits.
        return bytes(
            byte | LAYER2_PALETTE_BIT if at % 2 else byte
            for at, byte in enumerate(definition)
        )

    def definition(self, tile: int) -> bytes:
        """The eight bytes defining Map16 tile ``tile``: the loader's own for
        the stock two pages, the held page's past them -- and on a cartridge
        with the custom tiles, tile :data:`ABSENT_TILE`'s for a page it does
        not hold, which is what it draws there. With no custom pages at all
        a tile past the stock two is the zero definition, as
        :func:`_definition` answers past a table's end."""
        if tile < MAP16_TILE_COUNT:
            return _definition(self.map16_defs, tile)
        if not self.custom_pages:
            return bytes(MAP16_DEF_SIZE)
        index = self._custom_index.get(tile >> 8)
        if index is None:
            return _definition(self.map16_defs, ABSENT_TILE)
        return _definition(self.custom_defs, index * 256 + (tile & 0xFF))

    def background_definition(self, tile: int) -> bytes:
        """The eight bytes defining background tile ``tile`` -- its page less
        ``$80`` in the high byte: the stock background table's for pages
        ``$80``-``$81``, a held background page's past them, and tile
        :data:`~smw_tools.custom_tiles.ABSENT_BACKGROUND_TILE`'s for a page
        the cartridge does not hold, which is what it draws there.
        :data:`BACKGROUND_TAIL` is the blank Map16 tile's where a stock
        background's last five rows are filled
        (:attr:`background_tail_filled`), and the zero definition where they
        are left, which :class:`~shiny_mushroom.level.Blocks` draws as
        nothing."""
        if tile == BACKGROUND_TAIL:
            if self.background_tail_filled:
                return self.definition(BACKGROUND_ROWS_BLANK_TILE)
            return bytes(MAP16_DEF_SIZE)
        if tile < MAP16_TILE_COUNT:
            return _definition(self.layer2_defs, tile)
        index = self._custom_index.get(BACKGROUND_PAGE + (tile >> 8))
        if index is None:
            return _definition(self.layer2_defs, ABSENT_BACKGROUND_TILE)
        return _definition(self.custom_defs, index * 256 + (tile & 0xFF))

    @property
    def _custom_index(self) -> dict[int, int]:
        """Each held page's place in :attr:`custom_defs`, asked once."""
        found = self.__dict__.get("_custom_index_held")
        if found is None:
            found = {page: n for n, page in enumerate(self.custom_pages)}
            object.__setattr__(self, "_custom_index_held", found)
        return found

    def custom_page(self, page: int) -> bytes:
        """Held custom ``page``'s 256 definitions, or ``b""`` for a page the
        cartridge does not hold."""
        index = self._custom_index.get(page)
        if index is None:
            return b""
        start = index * PAGE_DEFINITION_BYTES
        return self.custom_defs[start : start + PAGE_DEFINITION_BYTES]

    @property
    def screen_count(self) -> int:
        """Screens in the level -- the header's ``screens`` field."""
        return field_value(self.header, "screens")

    @property
    def level_mode(self) -> int:
        """The header's ``level_mode`` field: picks geometry and screen tables."""
        return field_value(self.header, "level_mode")

    @property
    def layer3_in_front(self) -> bool:
        """The header's ``layer3_priority`` field: Layer 3 drawn over all.

        The bit the loader turns into BG mode ``$01`` or ``$09``. Set, Layer 3
        is drawn in front of everything -- which is what a tide's water surface
        wants; clear, it sits behind Layer 1.
        """
        return bool(field_value(self.header, "layer3_priority"))

    @property
    def fg_bg_tileset(self) -> int:
        """The header's ``fg_bg_tileset`` field: graphics slots and Map16."""
        return field_value(self.header, "fg_bg_tileset")

    @property
    def sprite_tileset(self) -> int:
        """Header byte 2 bits 3-0: which four files land in SP1-SP4.

        **A different field from :attr:`fg_bg_tileset`, chosen independently**,
        and that independence is the whole reason a sprite's graphics are a
        question worth asking. The level tileset picks the object dispatch
        table, the tileset-specific Map16 definitions *and* the FG/BG graphics
        row together, so an object offered for this level cannot be drawn out of
        graphics that are not here. A sprite can: its artwork comes from
        ``SpriteGFXList`` indexed by this byte, and nothing ties the two nibbles
        together.
        """
        return field_value(self.header, "sprite_tileset")

    @property
    def rows(self) -> int:
        """How many rows tall a horizontal level is: the height the
        cartridge worked out, or the stock twenty-seven where it worked out
        none. A vertical level's rows are its screens', not this."""
        return self.height // BLOCK if self.height else HORIZONTAL_ROWS

    @property
    def vertical(self) -> bool:
        """Whether Layer 1 is a vertical level.

        Read from the flags byte rather than derived from the level mode: the
        mode is only an index into a table in the cartridge, and this is what
        that lookup produced on the machine that ran the load.
        """
        return bool(self.screen_mode & LAYOUT_LAYER1_VERTICAL)


#: The fields a level snapshot's bytes cross the worker's pipe as, in the order
#: they travel. The framing carries a flat list of blobs, so this tuple is the
#: one place their order is written down: :func:`to_wire` reads it to build the
#: list and :func:`from_wire` to name what arrives. ``pipe_definitions`` is a
#: tuple of equal-length tables and travels concatenated, undone by the count
#: of them; everything else is a plain ``bytes``. One blob per name is the
#: reply: a list of any other length is refused whole.
BLOB_FIELDS = (
    "header",
    "map16_low",
    "map16_high",
    "map16_defs",
    "vram",
    "cgram",
    "sprites",
    "objects",
    "layer2_low",
    "layer2_high",
    "layer2_defs",
    "layer2_header",
    "layer2_objects",
    "pipe_definitions",
    "custom_defs",
    "animation_ram",
    "animation_queue",
    "palette_mirror",
    "animated_buffers",
)


def to_wire(snapshot: LevelSnapshot) -> tuple[dict[str, Any], list[bytes]]:
    """``snapshot`` as the worker's reply: a JSON-shaped header and the blobs
    :data:`BLOB_FIELDS` names. :func:`from_wire` is the other half, and the
    two are the whole of how a level crosses the pipe.
    """
    header = {
        "level": snapshot.level,
        "duration": snapshot.duration,
        "screen_mode": snapshot.screen_mode,
        "back_area_color": snapshot.back_area_color,
        # Small enough for the JSON header: a level has a handful of
        # distinct sprite numbers and each draws a few tiles. The bulk
        # blobs below are the memories, which are not.
        "sprite_art": {
            str(number): encode_tiles(tiles)
            for number, tiles in snapshot.sprite_art.items()
        },
        "extra_counts": {
            str(number): count for number, count in snapshot.extra_counts.items()
        },
        # One list of tilemap offsets per object. A couple of thousand small
        # integers for a whole level, so the header carries it rather than
        # earning another blob.
        "footprints": [sorted(cells) for cells in snapshot.footprints],
        # The layer fields are not derivable on the far side -- the kind of
        # Layer 2 comes from the cartridge's pointer table and the scroll from
        # work RAM -- and a snapshot that arrives without them renders every
        # level as though its Layer 2 were a level and it had no Layer 3.
        "layer2_background": snapshot.layer2_background,
        "height": snapshot.height,
        "layer3_setting": snapshot.layer3_setting,
        "layer3_x": snapshot.layer3_x,
        "layer3_y": snapshot.layer3_y,
        "camera": [snapshot.camera_x, snapshot.camera_y],
        "spawn": [snapshot.spawn.x, snapshot.spawn.y],
        "compact": snapshot.compact,
        "background_fill": snapshot.background_fill,
        "custom_pages": list(snapshot.custom_pages),
        "frame_counter": snapshot.frame_counter,
    }
    return header, flat_blobs(snapshot, BLOB_FIELDS)


def from_wire(header: Mapping[str, Any], blobs: Sequence[bytes]) -> LevelSnapshot:
    """The snapshot :func:`to_wire` wrote.

    ``level``, ``screen_mode``, ``back_area_color``, ``layer2_background`` and
    the three Layer 3 keys are required; a header without any other key reads
    as that field's default.
    """
    named: dict[str, Any] = dict(zip(BLOB_FIELDS, blobs, strict=True))
    named["pipe_definitions"] = split_blob(named["pipe_definitions"], PIPE_TABLES)
    camera_x, camera_y = header.get("camera", (0, 0))
    return LevelSnapshot(
        level=header["level"],
        **named,
        sprite_art={
            int(number): decode_tiles(tiles)
            for number, tiles in header.get("sprite_art", {}).items()
        },
        extra_counts={
            int(number): int(count)
            for number, count in header.get("extra_counts", {}).items()
        },
        screen_mode=header["screen_mode"],
        back_area_color=header["back_area_color"],
        footprints=tuple(frozenset(cells) for cells in header.get("footprints", ())),
        layer2_background=bool(header["layer2_background"]),
        height=int(header.get("height", 0)),
        layer3_setting=header["layer3_setting"],
        layer3_x=header["layer3_x"],
        layer3_y=header["layer3_y"],
        camera_x=camera_x,
        camera_y=camera_y,
        spawn=PlayerPosition(*header.get("spawn", (0, 0))),
        compact=bool(header.get("compact", False)),
        background_fill=bool(header.get("background_fill", False)),
        custom_pages=tuple(int(page) for page in header.get("custom_pages", ())),
        frame_counter=int(header.get("frame_counter", 0)),
        duration=header.get("duration", 0.0),
    )
