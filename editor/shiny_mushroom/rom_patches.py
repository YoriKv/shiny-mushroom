"""The writes that change what a cartridge image holds.

Each function here takes an image and an
:class:`~shiny_mushroom.addresses.Addresses` and hands back a
``{offset: bytes}`` patch that would make the image say something else; what
the image says now is :mod:`shiny_mushroom.cart_image`'s to read. Nothing here
runs the game, holds a core or reads a savestate, which is what lets the
editor's document layer build a patch without an emulator anywhere near it.

A patch is a mapping from **headerless** image offset to the bytes to write
there. Applying one is the caller's business --
:mod:`shiny_mushroom.cart_patches` assembles them for a document,
:meth:`~shiny_mushroom.emu.smw.CartSession.preview` hands one to a running core
-- and the same mapping means the same thing to both.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import TYPE_CHECKING

from shiny_mushroom.addresses import (
    ENTRANCE_SCREEN,
    ENTRANCE_X_INDEX,
    ENTRANCE_Y_INDEX,
    FG_POSITION_INDEX,
    FG_POSITION_SHIFT,
    L2_POSITION_INDEX,
    LAYER2_IS_BACKGROUND,
    LAYER2_PAGED_BACKGROUND,
    Addresses,
)
from shiny_mushroom.header import HEADER_SIZE
from shiny_mushroom.hexnum import hexnum
from shiny_mushroom.level_tables import (
    SECONDARY_HEADER,
)
from shiny_mushroom.level_tables import patch as level_table_patch
from smw_tools import graphics, graphics_memory, level_graphics, packed

if TYPE_CHECKING:
    from smw_tools.compression import Family
from shiny_mushroom.cart_image import (
    ADDED_GRAPHICS,
    GRAPHICS_POINTER_TABLES,
    INHERIT_ROW,
    LAYER2_BG_BANK,
    OUTGROWN,
    TABLED_GRAPHICS,
    UNTABLED_GRAPHICS,
    GraphicsPlacement,
    _level_graphics_at,
    _long,
    camera_start,
    extra_byte_counts,
    free_space,
    graphics_pointer,
    layer1_start,
    layer2_background_start,
    layer2_is_paged,
    layer2_level_start,
    layer2_scroll_shift,
    level_dimensions_bytes,
    level_graphics_rows,
    main_arrival_row,
    managed_graphics,
    object_stream,
    sprite_list_bank,
    sprite_lists,
    sprite_start,
    sprite_stream,
    sublevel_setup_tables,
)
from shiny_mushroom.level_geometry import PlayerPosition
from shiny_mushroom.level_streams import Cartridge, Reader, safe_region
from shiny_mushroom.mwl import LAYER1, LAYER2, SPRITES
from shiny_mushroom.objects import TERMINATOR

#: A row of the arrival table, and the two of its flags a test start clears:
#: placed at a tile (the fourth byte) and the camera from the player (the
#: sixth) -- :mod:`smw_tools.arrivals`' layout.
ARRIVAL_ROW_BYTES = 6
ARRIVAL_TILE = 0x40
ARRIVAL_RELATIVE = 0x80


def layer2_background_patch(
    rom: bytes, level: int, tilemap: bytes, *, where: Addresses
) -> dict[int, bytes] | None:
    """``level``'s Layer 2 background as ``tilemap``, re-encoded in place.

    ``tilemap`` is the pattern's low bytes, exactly as
    :attr:`LevelSnapshot.layer2_low` carries them and the document holds them.
    The stream is LC_RLE1 in ROM and its start is an address other levels'
    pointers share, so it can only be rewritten **in place**: an encoding that
    has outgrown the shipped stream's bytes would overwrite its neighbour.
    That case returns ``None`` -- the edit stands, a build re-places the
    streams, and the caller says the preview could not carry it. ``{}`` means
    there is nothing to patch: the image already decodes to ``tilemap``, or it
    is a stub too short to hold a stream at all.
    """
    from smw_tools.rle import CorruptStream, Variant, decompress, repack

    start = layer2_background_start(rom, level, where=where)
    if start is None:
        return {}
    window = rom[start : start + 2 * len(tilemap)]
    if len(window) < len(tilemap) // 4:
        return {}  # a byte-map stub, not a cartridge
    try:
        # Unsized: the shipped streams decode to $360 *or* $361 bytes -- the
        # odd byte is junk past the pattern -- so the terminator is the truth.
        decoded, consumed = decompress(window, Variant.RLE1)
    except CorruptStream:
        return None
    if decoded[: len(tilemap)] == tilemap:
        return {}
    encoded = repack(window[:consumed], tilemap, Variant.RLE1, size=None, smallest=True)
    if len(encoded) > consumed:
        return None
    return {start: encoded}


def paged_background_patch(
    rom: bytes, level: int, tiles: Sequence[int], *, where: Addresses
) -> dict[int, bytes] | None:
    """``level``'s paged background as ``tiles``, re-encoded in place --
    :func:`layer2_background_patch` for a background whose every tile names
    its page (:func:`smw_tools.custom_tiles.paged_background`, both planes).

    ``{}`` where the level's Layer 2 is no paged background, or the image
    already holds ``tiles``; ``None`` where the new planes compress larger
    than the two the image holds, which only a build can re-place.
    """
    from smw_tools.custom_tiles import CustomTilesError, paged_background
    from smw_tools.rle import CorruptStream, Variant, decompress

    if not layer2_is_paged(rom, level, where=where):
        return {}
    start = layer2_background_start(rom, level, where=where)
    if start is None:
        return {}
    try:
        blob = paged_background(tiles)
    except CustomTilesError:
        return None
    # Two planes of $400 bytes each, which LC_RLE1 never grows past
    # $404 apiece.
    window = rom[start : start + 0x1000]
    try:
        _low, first = decompress(window, Variant.RLE1)
        _high, second = decompress(window[first:], Variant.RLE1)
    except CorruptStream:
        return None
    held = first + second
    if window[:held] == blob:
        return {}
    if len(blob) > held:
        return None
    return {start: blob}


def layer2_entry_patch(
    rom: bytes,
    level: int,
    address: int,
    *,
    background: bool,
    where: Addresses,
    paged: bool = False,
) -> dict[int, bytes]:
    """Point ``level``'s Layer 2 entry at ``address``.

    Three bytes of the pointer table, which is all a Layer 2 repoint is to the
    cartridge -- kind and address travel together, since the bank byte is what
    says "background". ``address`` is the data's 24-bit SNES address, which for
    the editor comes from the project build's own symbol file: the file that
    says what the assembler resolved for the very image being patched.

    A background entry spends its bank byte on the ``$FF`` marker and the
    loader hardcodes the real bank, so an address outside
    :data:`LAYER2_BG_BANK` cannot be written as one -- that case patches
    nothing, as does an entry that already matches and a stub too short to
    hold the table. A paged background's entry is its own bank with the top
    bit set (:data:`~shiny_mushroom.addresses.LAYER2_PAGED_BACKGROUND`).
    """
    if paged:
        long = _long(address)
        entry = bytes((*long[:2], long[2] | LAYER2_PAGED_BACKGROUND))
    elif background:
        if address >> 16 != LAYER2_BG_BANK:
            return {}
        entry = bytes((*_long(address)[:2], LAYER2_IS_BACKGROUND))
    else:
        entry = bytes(_long(address))
    at = where.offset(where.layer2_pointers + level * 3)
    if len(rom) < at + 3 or bytes(rom[at : at + 3]) == entry:
        return {}
    return {at: entry}


def level_graphics_patch(
    rom: bytes, level: int, record: bytes, *, where: Addresses
) -> dict[int, bytes]:
    """The cartridge edit that gives ``level`` this graphics row -- empty
    ``record`` being no row, which is a row of ``$FFFF``. Always safe to patch
    in place, exactly as a secondary header is: the table holds one row per
    level and nothing after it can move. ``{}`` where the image already
    holds the row, or where it has no rows at all -- the caller decides
    what to say about that (:func:`level_graphics_rows`)."""
    return level_graphics_table_patch(rom, {level: record}, where=where)


def level_graphics_table_patch(
    rom: bytes, rows: Mapping[int, bytes], *, where: Addresses
) -> dict[int, bytes]:
    """:func:`level_graphics_patch` for a set of levels at once: the rows
    ``rows`` names, over the image's own, and nothing for a level it leaves
    out.

    The whole answer in one pass -- where the rows are is looked up once
    rather than per level -- for the caller that patches the **whole table**
    (:func:`~shiny_mushroom.cart_patches.saved_level_graphics_patch`): the
    project's rows, and ``$FFFF`` for every level it no longer holds, which
    is 512 rows on every level redraw. A row is patched only where it
    differs.
    """
    head = level_graphics_rows(rom, where=where)
    if head is None:
        return {}
    patches: dict[int, bytes] = {}
    for level, record in rows.items():
        row = INHERIT_ROW if not record else bytes(record)
        if len(row) != level_graphics.ROW_BYTES:
            raise ValueError(
                f"a level's graphics row is {level_graphics.ROW_BYTES} bytes, "
                f"not {len(row)}"
            )
        at = _level_graphics_at(head, level)
        if rom[at : at + len(row)] != row:
            patches[at] = row
    return patches


def cartridge_safe(
    rom: bytes,
    level: int,
    region: int,
    payload: bytes,
    *,
    header: bytes,
    dimension: int | None = None,
    left_out: list[str] | None = None,
    where: Addresses,
) -> bytes:
    """``payload`` -- a Layer 1 or Layer 2 region, five header bytes and
    an object stream, or a sprite list (``region`` is the
    :mod:`~shiny_mushroom.mwl` region it is) -- as **the cartridge being
    patched** can run it: :func:`shiny_mushroom.level_streams.safe_region`
    for the features this image was built with (``where.base``) and the
    level ``header`` -- its Layer 1 header -- describes, at ``dimension``,
    or the image's own dimensions byte for ``level``. Every patch here that
    writes a level's streams into an image writes them through this, and
    what it takes out is said in ``left_out``, prefixed by the region."""
    cart = Cartridge.of(where.base.features)
    if dimension is None:
        row = level_dimensions_bytes(rom, level, where=where)
        dimension = row[0] if row else 0
    safe = safe_region(region, payload, cart, [Reader.of(header, dimension)])
    if left_out is not None:
        left_out.extend(one for one in safe.problems if one not in left_out)
    return safe.payload


def header_patch(
    rom: bytes,
    level: int,
    header: bytes,
    *,
    dimension: int | None = None,
    left_out: list[str] | None = None,
    where: Addresses,
) -> dict[int, bytes]:
    """The cartridge edit that gives ``level`` this header.

    The seam an in-memory edit crosses to reach a running cart: the editor holds
    a level's header as five bytes, and this says where in the image they go.
    Nothing is written here -- the result is a patch map for
    :meth:`SmwLevelLoader.load` or
    :meth:`~shiny_mushroom.emu.play.PlaySession.enter`, both of which apply it to
    the core's copy and to nothing on disk.

    A header is the one part of a level that is always safe to patch in place:
    it is exactly five bytes and it is the first five, so nothing after it
    moves. An object or sprite stream is not -- it is variable length, and a
    longer one would run into whatever the cart put next. What the header
    changes about how the image's own Layer 1 and Layer 2 streams are read
    goes through :func:`cartridge_safe`, which only ever shortens them, so
    a stream the new header makes unsafe is rewritten in place with it.
    """
    if len(header) != HEADER_SIZE:
        raise ValueError(f"a level header is {HEADER_SIZE} bytes, not {len(header)}")
    start = layer1_start(rom, level, where=where)
    # A header names the mode, the tileset and the screen count the image's
    # own streams are read by, so what they hold is run through the
    # cartridge's check under it -- in place, since what the check takes
    # out never lengthens a stream. An image too short to hold the streams
    # -- a stub of its tables -- has nothing behind the header to check.
    held = object_stream(rom, start + HEADER_SIZE)
    if not held or held[-1] != TERMINATOR:
        return {start: bytes(header)}
    safe = cartridge_safe(
        rom,
        level,
        LAYER1,
        bytes(header) + held,
        header=header,
        dimension=dimension,
        left_out=left_out,
        where=where,
    )
    patches = {start: safe if safe[HEADER_SIZE:] != held else safe[:HEADER_SIZE]}
    try:
        layer2_at = layer2_level_start(rom, level, where=where)
    except ValueError:
        layer2_at = None
    if layer2_at is not None and len(rom) >= layer2_at + HEADER_SIZE + 1:
        layer2 = rom[layer2_at : layer2_at + HEADER_SIZE] + object_stream(
            rom, layer2_at + HEADER_SIZE
        )
        kept = cartridge_safe(
            rom,
            level,
            LAYER2,
            layer2,
            header=header,
            dimension=dimension,
            left_out=left_out,
            where=where,
        )
        if kept != layer2:
            patches[layer2_at] = kept
    return patches


def secondary_header_patch(
    rom: bytes,
    level: int,
    secondary: bytes,
    *,
    where: Addresses,
) -> dict[int, bytes]:
    """The cartridge edit that gives ``level`` these secondary-header bytes
    (:func:`shiny_mushroom.level_tables.patch`). The four tables are in
    :func:`sublevel_setup_tables`' window, so a patch here forces the full
    game-mode load a changed entrance needs rather than the fast rebuild."""
    return level_table_patch(rom, level, secondary, SECONDARY_HEADER, where=where)


def level_patch(
    rom: bytes,
    level: int,
    header: bytes,
    objects: bytes,
    sprites: bytes,
    *,
    layer2: tuple[bytes, bytes] | None = None,
    taken: Iterable[range] = (),
    dimension: int | None = None,
    left_out: list[str] | None = None,
    where: Addresses,
) -> dict[int, bytes]:
    """The cartridge edit that makes ``level`` the level the editor is holding.

    **This is the seam a level edit crosses.** The editor never writes a file;
    an edited level reaches a running cartridge as a patch over the emulator's
    own copy of the image, which costs a level load rather than an assembler
    pass. :func:`header_patch` does the same job for the five header bytes
    alone, and this supersedes it whenever the streams are in play, because a
    relocated level takes its header with it.

    Each stream is written back **in place if it still fits**, and it usually
    does: moving, resizing and reordering records leave the length alone, and
    deleting shortens it. A stream that is shorter than the one it replaces
    simply leaves the old tail behind -- the terminator it ends with is what
    stops the walk, so what follows is unreachable rather than wrong.

    A stream that has **grown** cannot go back where it came from: the cart packs
    one level's data against the next, so a longer one would overwrite its
    neighbour. It is relocated instead -- written whole into :func:`free_space`
    and pointed at through the table the game itself resolves. The object stream
    moves with its header, because the header is the five bytes in front of it.

    ``layer2`` is the level's Layer 2 where that is an object stream rather
    than a background -- its own five header bytes and its records -- patched
    by the same two rules through the Layer 2 pointer table. See
    :func:`layer2_level_patch`, which is where that arm lives and where what a
    relocation there costs is written down. ``taken`` is whatever runs of free
    space a caller has already handed out in the same patch -- a relocated
    graphics file, say -- so nothing here is placed over them.

    **What is written is what the cartridge can run**: the header, the
    objects and the sprites go through :func:`cartridge_safe` for this
    image's features and the level's mode, tileset and dimensions --
    ``dimension``, or the image's own byte -- and what that takes out is
    added to ``left_out`` for the caller to say.

    Raises :class:`ValueError` when a grown stream has nowhere to go, which is a
    real answer and not an internal error: the cartridge is full, and the caller
    has to say so rather than load a level that is silently not the one on the
    canvas.
    """
    patches: dict[int, bytes] = {}
    claimed: list[range] = list(taken)

    start = layer1_start(rom, level, where=where)
    header = bytes(header)
    if len(header) != HEADER_SIZE:
        raise ValueError(f"a level header is {HEADER_SIZE} bytes, not {len(header)}")
    safe = cartridge_safe(
        rom,
        level,
        LAYER1,
        header + bytes(objects),
        header=header,
        dimension=dimension,
        left_out=left_out,
        where=where,
    )
    objects = safe[HEADER_SIZE:]
    sprites = cartridge_safe(
        rom,
        level,
        SPRITES,
        bytes(sprites),
        header=header,
        dimension=dimension,
        left_out=left_out,
        where=where,
    )
    header = safe[:HEADER_SIZE]
    if len(objects) <= len(object_stream(rom, start + HEADER_SIZE)):
        patches[start] = header + bytes(objects)
    else:
        payload = header + bytes(objects)
        room = free_space(rom, len(payload), taken=claimed, where=where)
        if room is None:
            raise ValueError(
                f"level {hexnum(level, 3)} has {len(objects)} bytes of objects and the "
                f"cartridge has no free run that long to move them to"
            )
        claimed.append(range(room, room + len(payload)))
        patches[room] = payload
        patches[where.offset(where.layer1_pointers + level * 3)] = bytes(
            _long(where.address(room))
        )

    sprites_at = sprite_start(rom, level, where=where)
    if len(sprites) <= len(
        sprite_stream(
            rom,
            sprites_at,
            extra_byte_counts(rom, where=where),
            list_format=sprite_lists(where),
        )
    ):
        patches[sprites_at] = bytes(sprites)
    else:
        bank = sprite_list_bank(rom, level, where=where)
        if bank is None:
            raise ValueError(
                "this cartridge does not say which bank its sprite data is in, "
                "so a longer sprite list has nowhere to go"
            )
        # The slice of the image that bank maps to, as the map resolves it --
        # so a mirrored bank and a base that maps banks differently both land
        # where the loader will read.
        room = free_space(
            rom,
            len(sprites),
            bank=where.offset((bank << 16) | 0x8000) // where.bank_size,
            taken=claimed,
            where=where,
        )
        if room is None:
            raise ValueError(
                f"level {hexnum(level, 3)} has {len(sprites)} bytes of sprites "
                f"and bank "
                f"{hexnum(bank)} has no free run that long to move them to"
            )
        patches[room] = bytes(sprites)
        # The pointer table holds no bank: the loader supplies it.
        patches[where.offset(where.sprite_pointers + level * 2)] = bytes(
            _long(where.address(room))[:2]
        )

    if layer2 is not None:
        patches |= layer2_level_patch(
            rom,
            level,
            *layer2,
            taken=claimed,
            level_header=header,
            dimension=dimension,
            left_out=left_out,
            where=where,
        )
    return patches


def layer2_level_patch(
    rom: bytes,
    level: int,
    header: bytes,
    objects: bytes,
    *,
    taken: Sequence[range] = (),
    level_header: bytes | None = None,
    dimension: int | None = None,
    left_out: list[str] | None = None,
    where: Addresses,
) -> dict[int, bytes]:
    """The cartridge edit that makes ``level``'s Layer 2 the object stream in
    hand -- its own five header bytes and its records, through
    :func:`cartridge_safe` for the level ``level_header`` describes (the
    image's own Layer 1 header where it is not given).

    Layer 1's two rules, over Layer 2's pointer table: written back in place
    while it still fits, and relocated into :func:`free_space` with the table
    repointed when it has grown. ``taken`` is whatever runs a caller has
    already claimed of that free space, so two relocations in one patch cannot
    be handed the same bytes.

    **A relocation unshares the stream.** Eight level numbers read the one
    level ``$0C4``'s container holds, and repointing this level's entry alone
    leaves the other seven reading the address they always did -- which is what
    a *preview* wants, and is not something a save may do quietly.

    ``{}`` when the image already holds exactly these bytes, and for a level
    whose Layer 2 is a background: there is no stream there to write, and a
    caller asking is one that has nothing to say about this level's Layer 2.
    """
    start = layer2_level_start(rom, level, where=where)
    if start is None or len(rom) < start + HEADER_SIZE + 1:
        return {}
    if len(header) != HEADER_SIZE:
        raise ValueError(f"a level header is {HEADER_SIZE} bytes, not {len(header)}")
    if level_header is None:
        at = layer1_start(rom, level, where=where)
        level_header = rom[at : at + HEADER_SIZE]
    held = object_stream(rom, start + HEADER_SIZE)
    payload = cartridge_safe(
        rom,
        level,
        LAYER2,
        bytes(header) + bytes(objects),
        header=level_header,
        dimension=dimension,
        left_out=left_out,
        where=where,
    )
    objects = payload[HEADER_SIZE:]
    if payload == rom[start : start + HEADER_SIZE] + held:
        return {}
    if len(objects) <= len(held):
        return {start: payload}
    room = free_space(rom, len(payload), taken=taken, where=where)
    if room is None:
        raise ValueError(
            f"level {hexnum(level, 3)} has {len(objects)} bytes of Layer 2 objects and "
            f"the cartridge has no free run that long to move them to"
        )
    return {room: payload} | layer2_entry_patch(
        rom, level, where.address(room), background=False, where=where
    )


def graphics_patch(
    rom: bytes,
    number: int,
    raw: bytes,
    family: Family,
    *,
    taken: Iterable[range] = (),
    where: Addresses,
    fmt: int | None = None,
) -> GraphicsPlacement:
    """The cartridge edit that makes graphics file ``number`` decompress to
    ``raw``.

    The level relocator's two rules, over the graphics pointer tables. The
    stream in the image is decoded to find its slot -- its start is what the
    table says and its length is what the decoder consumes -- and the new
    encoding is written **in place** when it is no longer than that: the
    decoder stops at the stream's own terminator, so a shorter stream leaves
    an unreachable tail behind and nothing else. One that has **grown** cannot
    go back where it came from, since the files are packed to the byte against
    each other, and is relocated instead: written whole into
    :func:`free_space` -- inside one bank, because the decoder's pointer is a
    bank register and a 16-bit address -- and the file's pointer repointed at
    it: the three stock table bytes, or under the managed layout
    (:func:`managed_graphics`) the file's three-byte row. ``taken`` is
    whatever free runs the same patch has already claimed.

    `GFX32` and `GFX33` are reached by literal at boot, so they are patched
    in place or not at all under either layout.

    Under the managed layout an **added** file -- ``$34``-``$FE`` -- whose
    row is ``$000000`` has no slot at all: it was added since the last build.
    It is encoded from scratch, placed whole into free space and its row
    written. Its format byte is made to say ``fmt``, the code the project
    records for the file (:meth:`~shiny_mushroom.project.Project.
    added_graphics_formats`) -- or, with none given, the code its length
    implies (:func:`smw_tools.packed.implied_shape`) -- so a 4bpp file added
    since the last build is uploaded straight rather than through the 3bpp
    expansion; a length the format cannot be is refused. A stock file's raw
    is the length the game decompresses it to, or under the managed layout
    its 4bpp length (:func:`smw_tools.graphics_memory.stock_format_for_size`),
    and its row's format byte is made to say which -- every path that reads
    the byte follows it at run time, but for `GFX33`'s, which the boot
    reaches by literal: a `GFX33` changing depth is refused until a build.

    ``family`` is the LZ member the image's streams are in, which is a fact
    about the target's asset set (:func:`smw_tools.graphics.family_for_set`).

    Empty patches when there is nothing to do: the image already decodes to
    ``raw``, or it is a stub too short to hold the tables or the stream. A
    ``reason`` when the edit cannot be carried -- a grown stream with no free
    run to move to, a grown `GFX32`, a slot that does not decode, a raw of
    the wrong length, an added number on a cartridge with no row for it --
    so the caller can say the cartridge's own is showing until a build.
    """
    from smw_tools.compression import CorruptStream, compress, decompress, repack

    head = managed_graphics(rom, where=where)
    extra: dict[int, bytes] = {}
    if number in graphics.FILE_NUMBERS:
        code = graphics_memory.stock_format_for_size(number, len(raw))
        default = graphics_memory.stock_default_format(number)
        if code is None or (code != default and head is None):
            expected = graphics.decompressed_size(number)
            return GraphicsPlacement.refused(
                f"is {hexnum(len(raw), 4)} bytes where the game decompresses "
                f"it to {hexnum(expected, 4)}"
                + (" without the managed graphics" if code is not None else "")
            )
        if head is not None and head.format(rom, number) != code:
            if number == graphics.ANIMATED_TILES_FILE:
                # The boot reaches GFX33 by literal, assembled for one depth.
                return GraphicsPlacement.refused(
                    "changes depth, which the boot's load of it takes a build to follow"
                )
            extra[head.format_offset(number)] = bytes([code])
    elif head is not None and number in ADDED_GRAPHICS:
        if fmt is None:
            implied = packed.implied_shape(len(raw))
            if implied is None:
                return GraphicsPlacement.refused(
                    f"is {hexnum(len(raw), 4)} bytes, and an added file recorded "
                    f"without a format is $0C00 (3bpp), $1000 (4bpp) or $2400 "
                    f"(animated, 3bpp)"
                )
            fmt = implied.code
        if not graphics_memory.fits(fmt, len(raw)):
            held = graphics_memory.file_format(fmt)
            return GraphicsPlacement.refused(
                f"is {hexnum(len(raw), 4)} bytes, and a file of {held.name} is "
                f"{held.spelled}"
            )
        if head.format(rom, number) != fmt:
            extra[head.format_offset(number)] = bytes([fmt])
    else:
        return GraphicsPlacement.refused(
            "has no row in this cartridge's pointer tables until a build with "
            "the managed graphics on"
        )

    if head is not None:
        address = head.row(rom, number)
        try:
            at = None if address == 0 else where.offset(address)
        except ValueError:
            return GraphicsPlacement.refused(
                f"points at {hexnum(address, 6)}, which this cartridge does not reach"
            )
        if at is None:
            encoded = compress(raw, family, smallest=True)
            room = free_space(rom, len(encoded), taken=taken, where=where)
            if room is None:
                return GraphicsPlacement.refused(
                    "was added since the last build and has no free run of ROM "
                    "to be placed in"
                )
            row = bytes(_long(where.address(room)))
            placed = {room: encoded, head.row_offset(number): row}
            return GraphicsPlacement(placed | extra)
    else:
        at = graphics_pointer(rom, number, where=where)
        if at is None or at >= len(rom):
            return GraphicsPlacement({})
    # Wide enough for any encoding of a file this long -- a stream is its raw
    # form plus a header byte per run at worst -- and stopped by the
    # terminator well before that.
    window = rom[at : at + 2 * len(raw) + 64]
    if len(window) < len(raw) // 4:
        return GraphicsPlacement({})  # a byte-map stub, not a cartridge
    try:
        decoded, consumed = decompress(window, family)
    except CorruptStream:
        return GraphicsPlacement.refused("does not decode from the cartridge")
    if decoded == raw:
        return GraphicsPlacement(extra)
    encoded = repack(window[:consumed], raw, family, smallest=True)
    if len(encoded) <= consumed:
        return GraphicsPlacement({at: encoded} | extra)
    if number in UNTABLED_GRAPHICS:
        return GraphicsPlacement.refused(OUTGROWN)
    room = free_space(rom, len(encoded), taken=taken, where=where)
    if room is None:
        return GraphicsPlacement.refused(OUTGROWN)
    address = where.address(room)
    patches = {room: encoded}
    if head is not None:
        patches[head.row_offset(number)] = bytes(_long(address))
    else:
        for table, byte in zip(GRAPHICS_POINTER_TABLES, _long(address), strict=True):
            patches[where.offset(where.roles[table] + number)] = bytes([byte])
    return GraphicsPlacement(patches | extra)


def patch_key(patches: Mapping[int, bytes] | None) -> tuple[tuple[int, bytes], ...]:
    """``patches`` as something a cache can be keyed on: the same edit spelled
    from any mapping, in any order, gives the same key, and no set at all is
    the empty one."""
    return tuple(
        sorted((offset, bytes(data)) for offset, data in (patches or {}).items())
    )


def patched_image(rom: bytes, patches: Mapping[int, bytes] | None) -> bytes:
    """``rom`` with ``patches`` laid over it.

    For a reader that has to answer a question about the image a load is
    *asking for* before the core has been given the edit;
    :meth:`~shiny_mushroom.emu.smw.CartSession.previewed_image` is that reader
    and says why one exists.

    The whole image rather than the window the caller wants, because a pointer
    followed through it may land anywhere -- half a megabyte copied, which is
    ~0.1 ms against the load it is deciding about.
    """
    if not patches:
        return rom
    image = bytearray(rom)
    for offset, data in patches.items():
        image[offset : offset + len(data)] = data
    return bytes(image)


def patches_reach_graphics(
    patches: Mapping[int, bytes] | None, rom: bytes, *, where: Addresses
) -> bool:
    """Whether any of ``patches`` is a graphics file or its pointer.

    What the rebuild shortcut has to refuse: it runs the loader over a warm
    state that already holds the level's graphics expanded into VRAM, and
    never decompresses one, so a patched file would go unseen. A patch here
    is recognised by where it lands -- in one of the three pointer tables,
    which a relocation rewrites, or at the start of a file's own stream, which
    an in-place rewrite overwrites -- and the starts are read off the image
    the way the game reads them, so a build that moved a file is followed.
    Under the managed layout the tables are the head's two, and the starts
    are every row the pointer table names.
    """
    if not patches:
        return False
    head = managed_graphics(rom, where=where)
    numbers = (
        range(graphics_memory.SENTINEL)
        if head is not None
        else (*TABLED_GRAPHICS, *UNTABLED_GRAPHICS)
    )
    starts = {
        found
        for number in numbers
        if (found := graphics_pointer(rom, number, where=where)) is not None
    }
    # The stock tables stay in the image under the managed layout, unread.
    tables = [
        where.offset(found)
        for table in (() if head is not None else GRAPHICS_POINTER_TABLES)
        if (found := where.roles.get(table)) is not None
    ]
    return any(
        offset in starts
        or (head is not None and head.reaches(offset, len(data)))
        or any(
            offset < start + len(TABLED_GRAPHICS) and offset + len(data) > start
            for start in tables
        )
        for offset, data in patches.items()
    )


def patches_reach_level_graphics(
    patches: Mapping[int, bytes] | None, rom: bytes, *, where: Addresses
) -> bool:
    """Whether any of ``patches`` lands in the per-level graphics tables.

    The other thing the rebuild shortcut has to refuse, and for the same
    reason :func:`patches_reach_graphics` gives: the shortcut runs the loader
    over a warm state and never runs ``SMW_UploadGraphicsFiles``, which is
    where both halves of a row are read -- the overlay that lays the eight
    slots over the tileset lists, and the stub that expands the level's own
    animated tiles into WRAM. A patched row would go unseen either way.

    The window is the rows table (:func:`level_graphics_rows`), so a patch
    to a level's slots and one to its animated file are the same answer.
    ``False`` on an image with no rows, where there is nothing to patch and
    nothing to miss.
    """
    if not patches:
        return False
    head = level_graphics_rows(rom, where=where)
    if head is None:
        return False
    end = head + level_graphics.ROWS_BYTES
    return any(
        offset < end and offset + len(data) > head for offset, data in patches.items()
    )


def entrance_patch(
    rom: bytes,
    level: int,
    start: PlayerPosition,
    vertical: bool = False,
    *,
    where: Addresses,
) -> dict[int, bytes]:
    """The cartridge edit that makes ``level`` start at ``start``.

    A :class:`PlayerPosition` rather than two numbers because the loader copies
    these table entries into ``$0094``/``$0096`` untouched -- so what goes in
    here is what the game will hold, :data:`PLAYER_FEET_OFFSET` above the floor
    the player ends up standing on. Written a floor instead, he loads two blocks
    inside the ground; measured on level ``$004``, he falls through it.

    **Why a patch and not a write to the player's position.** SMW has no
    in-level teleport: a pipe, a door and a screen exit are all sublevel
    reloads. Writing the player somewhere mid-level moves *him* and nothing
    else, and the level is streamed into VRAM a column at a time as the camera
    scrolls -- so the screen keeps showing the columns the scroll code had
    already put there. Rebuilding it by hand does not work either: the routine
    that does it during a load, ``SMW_InitializeLevelLayer1And2Tilemaps``, ends
    in a VRAM DMA, and that only lands while the screen is off. Measured, a
    call to it mid-level runs its 494 instructions and changes nothing.

    So the start is moved the way the cartridge moves it: the loader reads the
    entrance and builds the level around it, which gets the camera, the tilemap
    and the level's sprites right for free because none of it is being
    second-guessed.

    Four bytes for the position, and the awkward one is the third:

    - the Y position, low and high, in the sixteen-entry table this level's
      secondary header indexes;
    - the X position's **low** byte, in the eight-entry table it indexes;
    - the X position's **high** byte, which is not in a position table at all.
      For a horizontal level the loader overwrites it with the level's primary
      entrance *screen*, out of the low five bits of ``$05F600`` -- so that is
      where the coarse half of an X lives. A **vertical** level takes the same
      five bits as its Y high byte instead, and its X comes wholly from the
      position tables.

    Bit 7 of that byte is the no-entrance-room flag
    (:meth:`CartSession.skip_entrance_room`), and is preserved.

    Then up to two more for the **camera** and the background that has to move
    with it, without which the other four are not enough -- see
    :func:`camera_patch`.

    The position tables are shared by every level that indexes the same entry,
    which is safe here for the reason any preview is: one level is loaded per
    test run, and the edit exists only in the emulator's copy.

    **On a cartridge that places the player by the arrival table** the same
    numbers are the level's main row of it rather than its secondary
    header's bits: the screen goes into the row, the two indices are read
    off it, and the row is written whole as one placed by the shared
    positions and a fixed camera -- a start is a place, whatever the
    entrance it stands in for says about tiles or the player-relative
    camera.
    """
    x, y = start.x, start.y
    screen = (y if vertical else x) >> 8
    row_at = main_arrival_row(rom, level, where=where)
    if row_at is None:
        screen_at = where.offset(where.secondary_header_entrance + level)
        y_index = rom[where.offset(where.secondary_header_y + level)] & ENTRANCE_Y_INDEX
        x_index = rom[where.offset(where.secondary_header_x + level)] & ENTRANCE_X_INDEX
        keep = rom[screen_at] & ~ENTRANCE_SCREEN & 0xFF
        patch = {screen_at: bytes([keep | (screen & ENTRANCE_SCREEN)])}
    else:
        row = rom[row_at : row_at + ARRIVAL_ROW_BYTES]
        y_index = row[1] & ENTRANCE_Y_INDEX
        x_index = row[2] >> 5
        patch = {
            row_at + 1: row[1:2],
            row_at + 2: bytes([(row[2] & 0xE0) | (screen & ENTRANCE_SCREEN)]),
            row_at + 3: bytes([row[3] & ~ARRIVAL_TILE & 0xFF]),
            row_at + 5: bytes([row[5] & ~ARRIVAL_RELATIVE & 0xFF]),
        }
    if vertical:
        patch[where.offset(where.entrance_y_low + y_index)] = bytes([y & 0xFF])
        patch[where.offset(where.entrance_x_low + x_index)] = bytes([x & 0xFF])
        patch[where.offset(where.entrance_x_high + x_index)] = bytes([(x >> 8) & 0xFF])
    else:
        patch[where.offset(where.entrance_y_low + y_index)] = bytes([y & 0xFF])
        patch[where.offset(where.entrance_y_high + y_index)] = bytes([(y >> 8) & 0xFF])
        patch[where.offset(where.entrance_x_low + x_index)] = bytes([x & 0xFF])
    return patch | camera_patch(rom, level, start, vertical, where=where)


def camera_patch(
    rom: bytes,
    level: int,
    start: PlayerPosition,
    vertical: bool = False,
    *,
    where: Addresses,
) -> dict[int, bytes]:
    """The two further bytes that put the camera where a start can be seen,
    without taking the background with it.

    **Moving the player without this leaves him off the screen.** The camera's
    starting position is not derived from his: ``SMW_SpecifySublevelToLoad``
    reads it out of :data:`LAYER1_INITIAL_Y`, four coarse heights indexed by
    bits 2-3 of the level's ``$05F400`` entry, and every stock level starts at
    ``$C0`` -- the bottom. A start put two screens up loads with the camera
    still down there and the player above the top edge. Measured on level
    ``$001``, a start at ``y = 80`` loads 112 pixels off the top of the screen.

    And the camera does not come and find him. Vertical scrolling is gated three
    ways, and the *level* usually loses: with ``$1412`` set to the common "not
    unless flying, swimming or climbing", ``CODE_00F869`` pins the camera to
    ``$C0`` outright. Even unpinned it converges at three pixels a frame and
    only once he is standing on something.

    So this patches what the loader reads, exactly as the entrance is patched,
    and the gate opens on its own: ``SMW_InitializeLevelRAM`` runs
    ``LDA $1C : CMP #$C0 : BEQ + : INC Flag_EnableVerticalScroll``, so a level
    whose camera does not start at the bottom has vertical scrolling unlocked
    for it. Setting the camera *is* the mechanism -- there is no flag to force
    and nothing about the level to misrepresent.

    **Layer 2 has to move with it, or it is left behind.** ``CODE_00A796``
    computes ``$7E1417`` -- Layer 2's base offset from Layer 1 -- once during the
    load, as ``layer2_initial - (layer1_initial >> shift)``, and the frame code
    adds it to every position it derives thereafter. Change Layer 1's initial Y
    alone and that offset comes out wrong by the difference, for the whole run:
    the error only *shows* once the camera returns to the level's usual height,
    which is why it reads as the background jumping after a fall. Measured on
    ``$004``, 192 pixels.

    The fix is to assume the answer rather than derive one. Where Layer 2 belongs
    relative to Layer 1 is a property of the level and not of where the player
    came in, so this keeps ``$1417`` at the value the level's *own* entrance
    would have produced, by moving Layer 2's initial Y in step. Layer 3 needs
    nothing: ``SMW_InitializeLevelLayer3`` reads Layer 1's X and never its Y.

    Two cases decline the whole thing and leave the level's own camera:

    - **A vertical level.** ``CODE_05DA12`` gives every one of them
      ``$1412 = 1``, free vertical scroll, which skips the gate entirely -- so
      the camera finds the player by itself and there is nothing here worth
      breaking to speed up. Its Layer 2 offset could rarely be preserved anyway:
      the entrance screen is the high byte of *both* layers' initial Y, so
      moving the start moves both, and measured across the stock cart's vertical
      levels the compensating byte is in range for well under a third of the
      heights a start could be placed at.
    - **A compensation that will not fit in the table's byte.** No stock level
      reaches this -- all 489 horizontal levels whose Layer 2 scrolls vertically
      are expressible across the whole camera range -- but a hack's tables are
      its own, and a shifted background is worse than a camera that stayed put.

    **A start at the level's own height writes the bytes that are already
    there.** :func:`camera_start` clamps to :data:`CAMERA_LOWEST_Y`, and an
    ordinary ground-level start is far enough down to clamp -- so the Layer 2
    compensation comes out as its own current value too, and a run that did not
    need any of this is byte-for-byte the run it was before.
    """
    if vertical:
        return {}
    row_at = main_arrival_row(rom, level, where=where)
    if row_at is None:
        fg = rom[where.offset(where.secondary_header_fg_position + level)]
    else:
        # The row keeps the two heights the other way round, Layer 2's above
        # Layer 1's: read as the secondary header spells them.
        held = rom[row_at + 1]
        fg = (held >> 4 & 0x03) << FG_POSITION_SHIFT | held >> 6
    index = (fg & FG_POSITION_INDEX) >> FG_POSITION_SHIFT
    camera = camera_start(start)
    patch = {where.offset(where.layer1_initial_y + index): bytes([camera])}

    shift = layer2_scroll_shift(rom, level, where=where)
    if shift is None:
        return patch
    layer2_index = fg & L2_POSITION_INDEX
    was = rom[where.offset(where.layer1_initial_y) + index]
    layer2 = rom[where.offset(where.layer2_initial_y) + layer2_index]
    keep = layer2 - (was >> shift) + (camera >> shift)
    if not 0 <= keep <= 0xFF:
        return {}
    patch[where.offset(where.layer2_initial_y + layer2_index)] = bytes([keep])
    return patch


def overworld_patches(
    rom: bytes,
    *,
    tiles: bytes | None = None,
    layer2: bytes | None = None,
    sheets: bytes | None = None,
    sheet_props: bytes | None = None,
    sprites: bytes | None = None,
    asm_sections: dict[str, bytes] | None = None,
    where: Addresses,
) -> tuple[dict[int, bytes], list[str]]:
    """The cartridge edits that make a test run show the world map in hand.

    The third kind of edit at :meth:`test_patches`' seam. ``tiles`` is the
    Layer 1 tilemap, ``sheets`` the two event sheets -- the 2x2 sheet sits
    directly after the 6x6 in ROM as it does in the document -- and
    ``sprites`` the slot table; all three patch in place always, being
    fixed-size tables. ``layer2``'s two
    compressed streams and ``sheet_props``' one patch in place **only if the
    re-encoding fits its own slot**: each stream's start is a label the
    game's code names, so a stream cannot grow past the room the shipped one
    occupies without a build re-placing it. A part that does not fit lands in
    the returned ``skipped`` list -- by the name a status line can show --
    rather than half-applying; a build still saves it, because the region's
    budget pools when asar lays the streams out afresh.

    ``asm_sections`` is the fourth kind: an edited asm region's per-section
    images, keyed by rom_tables role, encoded and padded by
    :mod:`smw_tools.asm_regions` so they patch in place like any fixed table.

    Every part is skipped silently when it already equals the image's -- the
    no-patch answer for an unedited map -- or when the image is too short to
    hold it, which is a byte-map stub rather than a cartridge.
    """
    from smw_tools.rle import CorruptStream, Variant, decompress, repack

    patches: dict[int, bytes] = {}
    skipped: list[str] = []

    def table(address: int, data: bytes) -> None:
        offset = where.offset(address)
        if len(rom) >= offset + len(data) and rom[offset : offset + len(data)] != data:
            patches[offset] = data

    if tiles is not None:
        table(where.overworld_layer1_tilemap, tiles)
    if sheets is not None:
        table(where.overworld_event_tiles, sheets)
    if sprites is not None:
        table(where.overworld_sprite_slots, sprites)
    # Edited asm regions arrive as per-section images keyed by rom_tables
    # role -- already padded by their codec, so every label after them is
    # still where `where` says it is. That invariant is what lets a plain
    # in-place table patch preview an asm edit at all.
    for role, image in (asm_sections or {}).items():
        table(getattr(where, role), image)

    def stream(address: int, raw: bytes, variant: Variant, name: str) -> None:
        start = where.offset(address)
        if len(rom) < start + len(raw) // 4:
            return  # a stub, not a cartridge; nothing to preview against
        window = rom[start : start + 2 * len(raw)]
        try:
            decoded, consumed = decompress(window, variant, size=len(raw))
        except CorruptStream:
            skipped.append(name)
            return
        if decoded == raw:
            return
        encoded = repack(window[:consumed], raw, variant, size=len(raw), smallest=True)
        if len(encoded) <= consumed:
            # No padding: bytes of the old stream left past the new one are
            # unreachable either way -- LC_RLE2's decoder stops at the raw
            # size, and LC_RLE1's at the terminator the re-encoding carries.
            patches[start] = encoded
        else:
            skipped.append(name)

    if layer2 is not None:
        stream(
            where.overworld_layer2_tiles,
            bytes(layer2[0::2]),
            Variant.RLE2,
            "Layer 2 tiles",
        )
        stream(
            where.overworld_layer2_properties,
            bytes(layer2[1::2]),
            Variant.RLE2,
            "Layer 2 attributes",
        )
    if sheet_props is not None:
        stream(
            where.overworld_event_properties,
            sheet_props,
            Variant.RLE1,
            "event stamp attributes",
        )

    return patches, skipped


def patches_reach_sublevel_setup(
    patches: Mapping[int, bytes] | None, where: Addresses
) -> bool:
    """Whether any of ``patches`` moves what :func:`sublevel_setup_tables` names.

    True means the rebuild shortcut would show the *previous* load's answer for
    the player's start, the camera and Layer 3, because the routine that reads
    these tables is not one it runs. The full game-mode load is the only path
    that follows such an edit.
    """
    return any(
        offset < start + size and offset + len(data) > start
        for offset, data in (patches or {}).items()
        for start, size in sublevel_setup_tables(where)
    )


def patches_reach_title_load(
    patches: Mapping[int, bytes] | None, where: Addresses
) -> bool:
    """Whether any of ``patches`` lands in the overworld sprite slot table.

    The slot table is the one patched thing read at title load rather than by
    the mode a request stages, so it is the one edit a cold run must boot
    through the title preparation to show
    (:meth:`CartSession.restore_boot`) -- and that boot costs enough wall
    clock that a run whose patches stay out of the table should not pay it.
    """
    from shiny_mushroom.overworld_sprite_table import SPRITE_TABLE_SIZE

    start = where.offset(where.overworld_sprite_slots)
    end = start + SPRITE_TABLE_SIZE
    return any(
        offset < end and offset + len(data) > start
        for offset, data in (patches or {}).items()
    )
