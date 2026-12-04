"""What a project's build left behind: where its products are, and what its
symbol file says.

The reading half of :mod:`shiny_mushroom.build`, apart from it because the
project's own mixins ask these questions -- a level's room is priced against
the labels the last build placed -- and they sit *below* the module that
assembles. Nothing here merges a tree or runs the assembler; it finds the
cartridge and the symbol file, parses the one, and answers from it.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from shiny_mushroom.project_files import OUTPUT_DIR
from smw_tools import asm_codec, asm_regions, features, rom_tables
from smw_tools.bases import base as rom_base
from smw_tools.build import symbols_path
from smw_tools.symbols import SymbolTable, load_symbols

if TYPE_CHECKING:
    from shiny_mushroom.project import Project


class BuildError(Exception):
    """The project could not be assembled.

    :attr:`log_path` is where the assembler's whole output went, for a failure
    that came out of running it -- see :class:`~smw_tools.asar.AsarError`,
    which is where it is written. ``None`` for everything else that stops a
    build, which has no compiler output to show.
    """

    def __init__(self, message: str, log_path: Path | None = None) -> None:
        super().__init__(message)
        self.log_path = log_path


def rom_path(project: Project) -> Path:
    """Where ``project``'s own cartridge is, built or not.

    **This is the ROM the editor edits.** Not the reference cartridge -- that is
    only ever an asset source, read once and then not needed again -- but the
    one this project assembles from the disassembly, the extracted assets and
    its own overlay. A new project's is byte-identical to the reference cart,
    because its overlay is empty; from the first save they diverge, and what is
    on the canvas is what the project actually produces.
    """
    return (project.root / OUTPUT_DIR / project.target.output_name).resolve()


def symbol_file(project: Project) -> Path:
    """Where ``project``'s build writes its symbol file, built or not.

    One file for any base. On ``sa1`` the main pass assembles the pack's tree
    too, so its labels land in the same file beside the source's -- which stay
    the right addresses for pricing an asm region, since nothing of the pack
    moves one.
    """
    return symbols_path(
        rom_base(project.base_id), project.target, rom_path(project).parent
    )


#: The last symbol file parsed, by its path and the stamp it was parsed at.
#:
#: One entry, because the window has one project open and a report reads its
#: symbols several times over.
_SYMBOLS: dict[Path, tuple[tuple[int, int], SymbolTable]] = {}


def _symbols(project: Project) -> SymbolTable:
    """``project``'s own build's symbol file, parsed.

    **Remembered against the file's own stamp**, and that is the whole of the
    invalidation rule: size and modification time, the same trade
    :func:`_fingerprint` and the reconcile make, so a symbol file replaced by
    anything at all -- this build, another process, a hand copy -- is read
    again. Nothing here rests on who wrote it.

    Worth remembering because the file is ninety thousand lines and a fifth
    of a second to parse, while the ``stat`` that checks it is three
    milliseconds; and worth checking for exactly that reason, which is the
    opposite of the trade a fragment makes
    (:func:`smw_tools.asm_room.tree_text`), where the ``stat`` is most of the
    read. Every report that prices a fragment asks for this -- the Source
    Files listing, the memory map, a feature switch -- and each of them asked
    more than once.

    Nothing outside may write into the table it hands back; every reader here
    only looks labels up in it.
    """
    path = symbol_file(project)
    try:
        found = path.stat()
    except OSError as error:
        raise BuildError(f"{path} is missing -- build the project first") from error
    stamp = (found.st_size, found.st_mtime_ns)
    held = _SYMBOLS.get(path)
    if held is None or held[0] != stamp:
        held = _SYMBOLS[path] = (stamp, load_symbols(path))
    return held[1]


def built_symbols(project: Project) -> SymbolTable | None:
    """``project``'s build's symbols, or ``None`` where there are none to read.

    :func:`_symbols` for a caller that is writing a *report* rather than
    pricing a save: a project that has never been built, or whose symbol file
    will not parse, is an ordinary state there and the half of the report that
    needs no symbols is still worth showing.
    """
    try:
        return _symbols(project)
    except (BuildError, OSError, ValueError):
        return None


def role_addresses(project: Project) -> dict[str, int] | None:
    """Every :mod:`~smw_tools.rom_tables` role, where ``project``'s own build
    put it -- or ``None`` when the project has no symbol file to ask.

    Resolved from the symbol file rather than read from the declared literals,
    because the literals describe a cartridge nobody edited and this one is not
    necessarily it: a table that grew pushed the ones after it, or a patch
    relocated one, and either way the assembler is the record of where they
    ended up. **This is the primary answer**, not a correction to the
    declarations -- see :func:`_verify_roles`.

    ``None`` means the caller reads through the declarations, which is exactly
    as right as it was before the project was built -- and :func:`build` writes
    a symbol file every time, so an open project answers with the real thing.
    """
    if not symbol_file(project).is_file():
        return None
    try:
        return rom_tables.resolved(project.cartridge_base.tables, _symbols(project))
    except rom_tables.RomTableError as error:
        raise BuildError(str(error)) from error
    except features.FeatureError as error:
        raise BuildError(str(error)) from error


def role_counts(project: Project) -> dict[str, int] | None:
    """How many entries each growable table holds on ``project``'s own build,
    by role -- or ``None`` when the project has no symbol file to ask.

    The count of a table whose scan bound is the table's own length
    (:attr:`smw_tools.asm_regions.FixedTables.growable`) is declared nowhere:
    a save that grew it wrote more rows and the next assemble scanned them.
    So it is read the way :func:`role_addresses` reads a moved table's
    address -- off the distance between the build's own labels
    (:func:`smw_tools.asm_regions.measured_counts`) -- and handed to the same
    places: :meth:`~shiny_mushroom.addresses.Addresses.for_base`, so the
    capture reads every row the cartridge holds, and
    :meth:`~shiny_mushroom.overworld_regions.MapShape.of`, so the document is checked
    against what it was built as.

    Only the growable regions' roles are answered; every other table's count
    is the format's, which the registry already declares.
    """
    if not symbol_file(project).is_file():
        return None
    base = project.cartridge_base
    symbols = _symbols(project)
    counts: dict[str, int] = {}
    try:
        for region in asm_regions.regions(base).values():
            if region.growable:
                counts.update(asm_regions.measured_counts(region, symbols, base))
    except asm_codec.AsmRegionError as error:
        raise BuildError(str(error)) from error
    return counts
