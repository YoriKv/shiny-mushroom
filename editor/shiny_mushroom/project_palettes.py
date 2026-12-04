"""The game's colours as a project holds them: the palette table, saved back
into the files the build reads it from, and the custom palette a level wears.

One of :class:`~shiny_mushroom.project.Project`'s subjects, in a module of
its own. :mod:`shiny_mushroom.palettes` says what the table is and how it is
cut out of its six files; :mod:`shiny_mushroom.level_palettes` what a level's
own blob and the two fragments the build assembles it through are. This is
what the overlay does with both -- a save that lands each colour in the file
the table read it from, a level's palette that is one ``.pal`` file and no
record, and a revert that is a deletion
([``docs/editor/palette-editing.md``]).

**A mixin rather than a view**, for the reason
:mod:`shiny_mushroom.project_graphics` gives: every caller still asks the
project, and ``self`` is that project.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path

from shiny_mushroom import level_palettes, palettes
from shiny_mushroom.project_files import ProjectError, _write_atomic

#: Where the custom level palettes live inside the game tree's namespace --
#: overlay files that shadow nothing, like the added containers, one
#: ``<level>.pal`` of :data:`shiny_mushroom.level_palettes.SIZE` bytes per
#: level that wears one. Deleting the file *is* the removal.
LEVEL_PALETTES_DIR = Path("palettes/levels")

#: What such a file is called: the level number, three upper-case hex digits.
LEVEL_PALETTE_NAME = re.compile(r"^[0-9A-F]{3}\.pal$")


class PaletteFiles:
    """A project's colours: the global table and every level's own.

    Mixed into :class:`~shiny_mushroom.project.Project`, whose overlay,
    metadata and level arithmetic every method here goes through -- ``self``
    is that project.
    """

    # -- the game's colours ---------------------------------------------------

    def _palette_files(self, *, stock: bool = False) -> dict[Path, bytes]:
        """Every file the palette table is assembled out of.

        The build reads the table from six files -- a ``.tpl`` per set where
        Lunar Magic exported one, ``palettes/smw.pal`` for the rest -- so this
        is where "the palettes" stops being one file. Through :meth:`source`
        unless ``stock``, which is what makes an edited project reopen as the
        edit; the disassembly's own copy is read either way, because its length
        is the room check every one of them has to pass.
        """
        out: dict[Path, bytes] = {}
        for relative in palettes.FILES:
            original = (self.base / relative).read_bytes()
            if stock:
                out[relative] = original
                continue
            found = self.source(self.base / relative).read_bytes()
            if len(found) != len(original):
                raise ProjectError(
                    f"{relative} is {len(found):#x} bytes, not {len(original):#x}"
                )
            out[relative] = found
        return out

    def palette(self) -> bytes:
        """The palette table the build would assemble -- this project's colours
        where it has saved any, and the disassembly's own everywhere else.

        Every palette in the game is in here; see
        :mod:`shiny_mushroom.palettes` for what the runs inside it are and why
        an edit to one is global.
        """
        return palettes.assemble(self._palette_files())

    def stock_palette(self) -> bytes:
        """The **disassembly's** palette table, whatever this project has saved.

        The base the held document's changes are measured from, so that putting
        a colour back means the game's own colour and not whatever was saved
        last. :meth:`palette` is the other question -- what the build would
        read -- and the two differ exactly where this project has edited.
        """
        return palettes.assemble(self._palette_files(stock=True))

    def save_palette(self, blob: bytes) -> list[Path]:
        """Write the game's colours into the overlay, and say which files moved.

        The table is cut out of several files, so a saved blob is **split back
        the way the table reads it**: a colour edited in the back area colours
        lands in ``Sky.tpl``, one in the ending palettes in ``smw.pal``, and a
        file no edit reached is not written at all. Everything a ``.tpl`` holds
        outside the ranges the table reads -- its header, the columns of a row
        the game never loads -- is copied through untouched, so the file stays
        one Lunar Magic opens.

        Each file is a fixed-size ``incbin``, so the size check
        :meth:`_save_plain` makes is the whole of the room check: a same-size
        file cannot move a byte of the ROM map, and there is no region to price
        and nothing to roll back.

        **Colours edited back to the game's own leave no file.** The overlay is
        the diff, so a file that matches the disassembly's is taken out of it
        rather than written as a copy -- the same rule :meth:`save_raw` keeps
        for a compressed resource, and what makes :attr:`palette_edited` mean
        what it says.
        """
        if len(blob) != palettes.BLOB_SIZE:
            raise ProjectError(
                f"the palette table is {palettes.BLOB_SIZE:#x} bytes, "
                f"not {len(blob):#x}"
            )
        stock = self._palette_files(stock=True)
        wanted = palettes.split(blob, stock)
        touched: list[Path] = []
        for relative, data in wanted.items():
            if moved := self._shadow_or_revert(relative, data, stock[relative]):
                touched.append(moved)
        if touched:
            self.mark_modified()
        return touched

    def revert_palette(self) -> list[Path]:
        """Put the game's colours back to the disassembly's own, and say what
        was removed. Deleting the files is the revert, exactly as it is for a
        level; a project that never saved any reverts to nothing.

        The custom level palettes go with them: the disassembly dresses no
        level in its own colours, so "the disassembly's own" takes every one
        of those files out too.
        """
        gone = [
            held
            for held in self._palette_overlays()
            + self._level_palette_files()
            + [
                self.overlaid(self.base / relative)
                for relative in (
                    level_palettes.POINTERS_FRAGMENT,
                    level_palettes.DATA_FRAGMENT,
                )
            ]
            if held.is_file()
        ]
        for held in gone:
            held.unlink()
        if gone:
            self.mark_modified()
        return gone

    def _palette_overlays(self) -> list[Path]:
        """Where this project's copy of each palette file would live."""
        return [self.overlaid(self.base / relative) for relative in palettes.FILES]

    @property
    def palette_edited(self) -> bool:
        """Whether this project has saved colours of its own -- the global
        files or any level's."""
        return any(
            held.is_file()
            for held in self._palette_overlays() + self._level_palette_files()
        )

    def _level_palette_dir(self) -> Path:
        """Where the custom level palettes live: overlay files that shadow
        nothing, like the added containers."""
        return self.overlaid(self.base / LEVEL_PALETTES_DIR)

    def _level_palette_files(self) -> list[Path]:
        """Every saved level palette, in level order."""
        folder = self._level_palette_dir()
        if not folder.is_dir():
            return []
        return sorted(
            path for path in folder.glob("*.pal") if LEVEL_PALETTE_NAME.match(path.name)
        )

    def level_palettes(self) -> dict[int, bytes]:
        """The palettes this project's levels wear, by level number.

        Derived from the overlay rather than recorded, on the overlay's own
        principle; a file of the wrong size is refused by name rather than
        read into a patch that would misplace every colour after it.
        """
        out: dict[int, bytes] = {}
        for path in self._level_palette_files():
            data = path.read_bytes()
            if len(data) != level_palettes.SIZE:
                raise ProjectError(
                    f"{path.name} is {len(data):#x} bytes, and a level palette "
                    f"is {level_palettes.SIZE:#x}"
                )
            out[int(path.stem, 16)] = data
        return out

    def save_level_palettes(self, held: Mapping[int, bytes]) -> list[Path]:
        """Make ``held`` the saved level palettes, and say which files moved.

        The whole answer at once -- a level absent from ``held`` loses its
        file -- because the document is saved whole: which levels wear one is
        as much the state as what each one holds.

        The ``.pal`` blobs and the two fragments the build assembles them
        through move together: the pointer rows and the incbins are derived
        from exactly the set being saved, so writing them here is what keeps
        a build from ever seeing the two disagree
        (``Config/LevelCustomPalettes.asm``). A save back to no palettes
        takes the overlay fragments out too, and the disassembly's stock
        copies -- zero rows, no blobs -- answer again.

        Refused past the level bank's room -- :meth:`level_bank_spare` with
        this many blobs at the bank's head. The bank alone holds
        :data:`shiny_mushroom.level_palettes.CAPACITY`, fewer behind the
        project's code and the per-level tables ahead of the blobs. Level
        streams packed in behind them move on into the level streams' banks
        to make room; only where those cannot hold them is a palette that
        would push them out refused, here rather than at the build.
        """
        for level, blob in held.items():
            level_palettes.check_level(level)
            level_palettes.check(blob)
        if self.level_bank_spare(len(held)) < 0:
            raise ProjectError(
                f"{len(held)} levels wear a custom palette, and the level "
                f"bank holds {self.level_palette_capacity()} beside what "
                f"else it carries"
            )
        folder = self._level_palette_dir()
        touched: list[Path] = []
        wanted = {level_palettes.pal_name(level): blob for level, blob in held.items()}
        for name, blob in sorted(wanted.items()):
            path = folder / name
            if path.is_file() and path.read_bytes() == blob:
                continue
            folder.mkdir(parents=True, exist_ok=True)
            _write_atomic(path, blob)
            touched.append(path)
        fragments: dict[Path, str | None] = {
            level_palettes.POINTERS_FRAGMENT: None,
            level_palettes.DATA_FRAGMENT: None,
        }
        if held:
            fragments[level_palettes.POINTERS_FRAGMENT] = (
                level_palettes.pointer_fragment(held)
            )
            fragments[level_palettes.DATA_FRAGMENT] = level_palettes.data_fragment(held)
        touched.extend(self._sync_fragments(fragments))
        # Stale blobs go last, once everything the new state needs is on
        # disk: a save cut short mid-way then leaves extra files nothing
        # references -- which the next save removes -- rather than fragments
        # naming incbins that are gone, which is a build that fails.
        for path in self._level_palette_files():
            if path.name not in wanted:
                path.unlink()
                touched.append(path)
        if touched:
            self.mark_modified()
        return touched
