"""The game's own animations, as a function of the frame counter: the three
blocks of four tiles ``SMW_LevelTileAnimations_Main`` picks every frame and
``SMW_UploadLevelAnimations`` uploads, and the flashing colour ``$64``.

The level animations' model (:func:`smw_tools.level_animations.step`) says
*that* these run on a frame -- :class:`~smw_tools.level_animations.StockTiles`
and :class:`~smw_tools.level_animations.StockFlash` -- and this module says
what they write, so a preview can draw a level's coins and ``?`` blocks
turning beside its own slots.

The tables are the routine's own (``SMW_LevelTileAnimations``' destination,
behaviour, state, tileset and frame tables, ``Bank05.asm``), held here as the
values they assemble to: a frame is a tile of ``$7E7D00``'s animated tiles
(Lunar Magic's ``$600``-``$87F``, 32 bytes a tile) or of ``$7E2000``'s
``GFX32`` (``$900``-``$BE4``), and each upload is four tiles, ``$80``
bytes. The bytes come out of the capture's work RAM, which is what the load
decompressed there -- the game's ``GFX33`` or a level's animated-tiles file.

Qt-free.
"""

from __future__ import annotations

from dataclasses import dataclass

#: The work RAM the uploads read, as one capture: ``$7E2000`` (``GFX32``)
#: through the end of ``$7E7D00``'s ``$3000`` bytes of animated tiles.
BUFFERS_START = 0x2000
BUFFERS_END = 0xAD00
GFX32 = 0x2000
GFX33 = 0x7D00

#: One upload: four 4bpp tiles.
UPLOAD_BYTES = 0x80

#: ``DATA_05B93B``: where each of a frame's three uploads lands, VRAM words,
#: by ``$14 & 7``. Zero is no upload.
DESTINATIONS = (
    (0x0600, 0x0640, 0x0680),
    (0x0740, 0x0EA0, 0x0800),
    (0x0500, 0x0540, 0x0580),
    (0x05C0, 0x0780, 0x07C0),
    (0x0DA0, 0x06C0, 0x0700),
    (0x04C0, 0x0440, 0x0480),
    (0x0400, 0x0000, 0x0000),
    (0x0000, 0x0000, 0x0000),
)

#: ``DATA_05B96B`` and the six bytes of ``DATA_05B97D`` it runs into: by the
#: upload's index (``($14 & 7) * 3`` and on), 0 one picture, 1 two by a
#: switch, 2 by the level's tileset.
BEHAVIOUR = (0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 1, 1, 1, 1, 2, 2, 2, 2, 2, 0, 0, 1, 0, 2)

#: ``DATA_05B97D``, for the indices of behaviour 1: which switch -- 0 the blue
#: P-switch's timer, 1 the silver's, 2 the ON/OFF switch.
SWITCH = {6: 0, 7: 0, 8: 0, 9: 1, 10: 0, 11: 2, 12: 2, 13: 0}

#: What behaviour 1 adds to the index while its switch holds.
SECOND_STATE = 0x26

#: ``DATA_05B98B``: what behaviour 2 adds, by the level's tileset (``$1931``);
#: tileset ``$0E`` reads the frame table's first byte, zero.
TILESET_OFFSET = (0, 5, 10, 15, 20, 20, 25, 20, 10, 20, 0, 5, 0, 20, 0)


def _four(*tiles: int) -> tuple[int, int, int, int]:
    return tiles * 4 if len(tiles) == 1 else tiles  # type: ignore[return-value]


#: ``FrameData``: each entry's four frames, by ``($14 & $18) >> 3``, as Lunar
#: Magic's tile numbers.
FRAMES: tuple[tuple[int, int, int, int], ...] = (
    _four(0x6C0, 0x6D0, 0x6E0, 0x6F0),  # ? block
    _four(0x6C4, 0x6D4, 0x6E4, 0x6F4),  # note block
    _four(0x6C8),  # turn block
    _four(0x704, 0x714, 0x724, 0x734),  # midpoint gate
    _four(0x6C8, 0x6D8, 0x6E8, 0x6F8),  # turn block, spinning
    _four(0xB6C, 0xB7C, 0xBE0, 0xBE4),  # berry
    _four(0x779),  # blank: P-switch door
    _four(0x779),  # blank: P-switch coin
    _four(0x6B4),  # used block
    _four(0x738, 0x73C, 0x738, 0x73C),  # muncher
    _four(0x779),  # blank: P-switch ? block
    _four(0x778),  # ON/OFF line guide
    _four(0x6A0),  # ON/OFF block, on
    _four(0x6CC, 0x6DC, 0x6EC, 0x6FC),  # coin
    # Tileset group 0
    _four(0x700, 0x710, 0x720, 0x730),
    _four(0x68C, 0x69C, 0x6AC, 0x6BC),
    _four(0x6C0),
    _four(0x6C0),
    _four(0x6C0),
    # 1
    _four(0x700, 0x710, 0x720, 0x730),
    _four(0x68C, 0x69C, 0x6AC, 0x6BC),
    _four(0x600, 0x610, 0x620, 0x630),
    _four(0x630, 0x620, 0x610, 0x600),
    _four(0x708, 0x718, 0x728, 0x718),
    # 2
    _four(0x700, 0x710, 0x720, 0x730),
    _four(0x740, 0x750, 0x760, 0x770),
    _four(0x744, 0x754, 0x764, 0x774),
    _four(0x774, 0x764, 0x754, 0x744),
    _four(0x6C0),
    # 3
    _four(0x70C, 0x71C, 0x72C, 0x71C),
    _four(0x604, 0x614, 0x624, 0x634),
    _four(0x608, 0x618, 0x628, 0x638),
    _four(0x60C, 0x61C, 0x62C, 0x63C),
    _four(0x634, 0x624, 0x614, 0x604),
    # 4
    _four(0x6C0),
    _four(0x74C, 0x75C, 0x76C, 0x75C),
    _four(0x688, 0x698, 0x6A8, 0x6B8),
    _four(0x6C0),
    _four(0x6C0),
    # 5
    _four(0x70C, 0x71C, 0x72C, 0x71C),
    _four(0x748, 0x758, 0x768, 0x758),
    _four(0x6C0),
    _four(0x6C0),
    _four(0x6C0),
    # The second states
    _four(0x6A4),  # P-switch door
    _four(0x6CC, 0x6DC, 0x6EC, 0x6FC),  # coin, for the P-switch's blank
    _four(0x6CC, 0x6DC, 0x6EC, 0x6FC),  # coin, for the used block
    _four(0x6CC, 0x6DC, 0x6EC, 0x6FC),  # coin, for the muncher
    _four(0x6C0, 0x6D0, 0x6E0, 0x6F0),  # ? block, for the P-switch's blank
    _four(0x77C),  # ON/OFF line guide, the other way
    _four(0x6B0),  # ON/OFF block, off
    _four(0x6B4),  # used block, for the coin
)

#: The one destination the upload splits: half at ``$0800`` and half at
#: ``$0900``, the two rows of a 16x16 tile.
SPLIT = 0x0800

#: ``SMW_GlobalPalettes_Flashing_Yellow``'s eight colours, as shipped: what
#: :func:`flash_colour` steps through when the project's palettes say
#: nothing else.
FLASHING = (0x02DF, 0x035F, 0x27FF, 0x5FFF, 0x73FF, 0x5FFF, 0x27FF, 0x035F)
#: Where they sit in ``palettes/smw.pal``.
FLASHING_OFFSET = 0x56C
#: The colour they are written to.
FLASH_COLOUR = 0x64


def source(tile: int) -> int:
    """A frame's work-RAM address in bank ``$7E``, as
    ``%SMW_LMStyleAnimationFrames`` assembles it."""
    if 0x600 <= tile <= 0x87F:
        return GFX33 + (tile - 0x600) * 0x20
    if 0x880 <= tile <= 0x8FF:
        return GFX32
    if 0x900 <= tile <= 0xBE4:
        return GFX32 + (tile - 0x900) * 0x20
    return GFX33


@dataclass(frozen=True)
class Upload:
    """``length`` bytes of work RAM from ``address`` into VRAM from word
    ``vram``."""

    vram: int
    address: int
    length: int = UPLOAD_BYTES


def tile_uploads(
    counter: int,
    tileset: int,
    blue_p_switch: bool = False,
    silver_p_switch: bool = False,
    on_off: bool = False,
) -> tuple[Upload, ...]:
    """What the game's own tile animation uploads on frame counter
    ``counter`` (``$14``) in a level of ``tileset``: the routine's three
    picks, each four tiles, in the order the VBlank makes them."""
    frame = counter & 7
    part = (counter & 0x18) >> 3
    switches = (blue_p_switch, silver_p_switch, on_off)
    picks: list[Upload] = []
    for n in range(3):
        destination = DESTINATIONS[frame][n]
        if not destination:
            continue
        index = frame * 3 + n
        behaviour = BEHAVIOUR[index]
        if behaviour == 1 and switches[SWITCH[index]]:
            index += SECOND_STATE
        elif behaviour == 2:
            index += TILESET_OFFSET[tileset % len(TILESET_OFFSET)]
        address = source(FRAMES[index][part])
        if destination == SPLIT:
            picks += [
                Upload(SPLIT, address, UPLOAD_BYTES // 2),
                Upload(0x0900, address + UPLOAD_BYTES // 2, UPLOAD_BYTES // 2),
            ]
        else:
            picks.append(Upload(destination, address))
    return tuple(picks)


def flash_colour(counter: int, flashing: tuple[int, ...] = FLASHING) -> int:
    """Colour ``$64`` on frame counter ``counter``."""
    return flashing[(counter >> 2) & 7]


def flashing_of(blob: bytes | None) -> tuple[int, ...]:
    """The eight flashing colours out of ``palettes/smw.pal``'s bytes, or
    the shipped ones where there are none."""
    if blob is None or len(blob) < FLASHING_OFFSET + 16:
        return FLASHING
    return tuple(
        int.from_bytes(
            blob[FLASHING_OFFSET + 2 * n : FLASHING_OFFSET + 2 * n + 2], "little"
        )
        & 0x7FFF
        for n in range(8)
    )
