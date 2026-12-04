"""What the analysis commands ask about a base, answered beside the index.

The boundary: ``cli.py`` parses arguments and prints; anything that answers a
question about a base -- which spaces a number could be in, what a cartridge
maps where, what a post-build patch keeps at an address, which labels inside a
routine a name reaches -- belongs here, beside :mod:`smw_tools.address_index`,
where a test can ask it without a parser and a second command can ask it
without copying it.

Everything here takes the base it is asked about. Nothing here is a fact about
the default base, for the reason the index gives: the two bases genuinely
disagree, and an answer that assumed one would be right in the shape of a
wrong one.
"""

from __future__ import annotations

from dataclasses import dataclass

from .address_index import (
    SPACE_FOR_MEMORY,
    AddressIndex,
    IndexedSymbol,
    space_for,
)
from .bases import RomBase
from .codegraph import CodeGraph
from .memory_layout import MemoryLayout
from .ram_map import RamMapError, cpu_address, window_address
from .rom_sizes import ROM_SIZES
from .symbols import Symbol, SymbolTable


def ram_spaces(base: RomBase) -> list[str]:
    """The RAM spaces this base has, in the order they should be searched.

    Read off the base's own RAM map rather than listed, so a base with a
    coprocessor offers its memories and one without is not asked about spaces it
    has none of.
    """
    probes = (0x7E0000, base.ram_map.direct_page, 0x006000, 0x400000)
    found: list[str] = []
    for probe in probes:
        memory = base.ram_map.space_at(probe)
        space = SPACE_FOR_MEMORY[memory] if memory else None
        if space and space not in found:
            found.append(space)
    return found


def rom_bound(base: RomBase) -> int:
    """One past the last ROM address this base's stock cartridge maps."""
    return base.address_map.address(ROM_SIZES[base.stock_size].size - 1) + 1


def plausible_spaces(base: RomBase, addr: int, had_bank: bool) -> list[str]:
    """Which of ``base``'s address spaces a number could belong to.

    A number with a bank is a CPU address and :func:`~smw_tools.address_index.space_for`
    says which one space it is in -- the same classifier the index filed every
    entry by, so a query lands in the space the entry was put in. A bare 16-bit
    number is not a CPU address at all: it could be any RAM the base has, a
    register, or an ARAM, VRAM or DSP number, so every one of those is offered.
    Those three are 16-bit spaces that overlap everything, which is why a
    24-bit address is never offered against them -- doing so answers
    ``$00A6C0`` with an ARAM sample table, which is noise dressed up as a
    result. Ask for them explicitly with ``--space``, or give a bare 16-bit
    address.
    """
    if not had_bank:
        return [*ram_spaces(base), "mmio", "aram", "vram", "dsp"]
    return space_for(base, addr)


def mapping_summary(base: RomBase) -> str:
    """What ``base`` maps where, for the message an unmapped address gets."""
    rom = (
        f"ROM ${base.address_map.address(0):06X}-${rom_bound(base) - 1:06X} "
        f"(upper halves of banks)"
    )
    ram = ", ".join(
        f"{space} {where}"
        for space, where in (
            ("wram", "$7E-$7F"),
            ("iram", "$3000-$37FF"),
            ("bwram", "$40-$4F, window $6000-$7FFF"),
        )
        if space in ram_spaces(base)
    )
    return (
        f"{base.address_map.id}: {rom}, {ram}, SRAM $70:0000, registers "
        f"$2100-$21FF, $4016-$4017, $4200-$421F, $4300-$437F"
    )


def relocated_to(base: RomBase, ix: AddressIndex, addr: int) -> list[IndexedSymbol]:
    """Entries a **post-build patch** put at ``addr``, which the source did not.

    The index holds what the assembler resolved, and on a patched base that is
    only half the story: a patch moves memory again afterwards, so an address
    read off a running cartridge -- a trace, a watch, a crash -- can name a byte
    that appears nowhere in the assembled map. Those moves were measured rather
    than derived (see :mod:`~smw_tools.ram_map`), so this asks the map forwards
    for every entry instead of trying to invert it, which is both exact and
    cheap enough at two thousand entries.

    Entries the map refuses are skipped in silence here: an unmeasured table is
    reported when someone asks for it by name, not guessed at from an address
    that might belong to something else entirely.
    """
    found: list[IndexedSymbol] = []
    for s in ix.symbols:
        if s.vanilla_offset is None or s.name in base.ram_map.role_names:
            continue
        try:
            at = base.ram_map.place(s.vanilla_offset)
        except RamMapError:
            continue
        spellings = {cpu_address(at)} | ({w} if (w := window_address(at)) else set())
        # Where the source assembled the entry at either spelling of this
        # byte it is already the source's own answer, not a relocation.
        if addr in spellings and s.addr not in spellings:
            found.append(s)
    return found


@dataclass(frozen=True)
class Relocation:
    """What else is true about where a relocated memory entry lives.

    Two different moves reach the same byte and only one of them is in the
    source. The map file resolves against the base's defines, so a base that set
    them assembles the entry somewhere other than vanilla's ``$7E`` address --
    :attr:`vanilla` is that address, worth saying because it is what the
    comments, the community maps and every trace of a stock cartridge call this
    byte, and it is ``None`` where the two agree.

    The second is the one no reading of the source can find: a post-build patch
    moves things again, after the assembler is done. :mod:`~smw_tools.ram_map`
    holds what was measured on the running cartridge, so where it disagrees
    with what the source assembled, :attr:`running` is where the byte is -- and
    where it refuses, :attr:`refused` is why, and nothing here knows more.
    """

    #: The ``$7E`` address the entry has on the default base, where this base
    #: assembled it elsewhere.
    vanilla: int | None = None
    #: Where a running cartridge keeps the byte, where the patch moved it after
    #: the assembler.
    running: int | None = None
    #: The map's refusal to place the entry, where it refused.
    refused: str | None = None


def relocation_of(base: RomBase, s: IndexedSymbol) -> Relocation | None:
    """The :class:`Relocation` of ``s``, or ``None`` for a symbol that names no
    work-RAM byte -- a routine, a register, an SRAM entry.

    A role name -- a bound, not a byte -- carries only its vanilla address: the
    relocation of the page it points into says nothing about it, and the
    source's value is the measured one.
    """
    if s.kind != "memory" or s.vanilla_offset is None:
        return None
    vanilla = 0x7E0000 + s.vanilla_offset
    found = Relocation(vanilla=vanilla if s.addr != vanilla else None)
    if s.name in base.ram_map.role_names:
        return found
    try:
        at = base.ram_map.place(s.vanilla_offset)
    except RamMapError as error:
        return Relocation(vanilla=found.vanilla, refused=str(error))
    spellings = {cpu_address(at)} | ({w} if (w := window_address(at)) else set())
    if s.addr not in spellings:
        return Relocation(vanilla=found.vanilla, running=cpu_address(at))
    return found


def inner_labels_named(table: SymbolTable, query: str) -> list[Symbol]:
    """The symbol-file labels ``query`` names: the flattened spelling exactly,
    or the bare label as its file spells it, ``_<label>``-suffixed by whichever
    namespaces hold one."""
    if found := table.by_name.get(query):
        return [found]
    suffix = f"_{query}"
    return sorted(
        (s for s in table.by_name.values() if s.name.endswith(suffix)),
        key=lambda s: s.addr,
    )


def owner_of(g: CodeGraph, label: str) -> str | None:
    """The routine whose namespace ``label``, a flattened symbol-file name,
    sits under -- the longest namespace that prefixes it, or ``None``."""
    return max(
        (
            name
            for name, r in g.routines.items()
            if r.namespace and label.startswith(f"{r.namespace}_")
        ),
        key=len,
        default=None,
    )


def spills_of(g: CodeGraph, layout: MemoryLayout, routine: str) -> list[str]:
    """Every ``entry -> victim`` where ``routine`` stores 16 bits to a
    one-byte entry and the second byte lands in the entry above it -- the
    routine's own view of what :attr:`~smw_tools.memory_layout.MemoryLayout.covered_by`
    records per entry."""
    return sorted(
        {
            f"{a.symbol} -> {victim}"
            for a in g.accesses.get(routine, ())
            if a.kind == "write" and a.width == 16 and a.addressing == "direct"
            for victim, entry in layout.covered_by.items()
            if entry == a.symbol
        }
    )
