"""The editable asm regions a project holds: a fragment read as the build
would read it, priced against the run of ROM it shares, written into the
overlay and taken back out.

One of :class:`~shiny_mushroom.project.Project`'s subjects, in a module of
its own. The boundary is that a fragment's grammar and its room are one
subject and the folder that holds it another: :mod:`smw_tools.asm_regions`
declares what a region *is* and :mod:`smw_tools.asm_room` what run of ROM its
fragment is assembled into, and this is what a project does with both -- a
save that is refused whole where it will not fit, a revert that is a
deletion, and a fragment hand-edited past the grammar that is left alone.
Its one refusal, :class:`HandEditedRegion`, is here beside the check that
raises it, and published from :mod:`shiny_mushroom.project` for the windows
that catch it.

**A mixin rather than a view**, for the reason
:mod:`shiny_mushroom.project_graphics` gives: every caller still asks the
project, and ``self`` is that project.
"""

from __future__ import annotations

from pathlib import Path

from shiny_mushroom.project_files import ProjectError, _scanned, _write_atomic
from smw_tools import asm_codec, asm_regions, asm_room
from smw_tools.bases import RomBase


class HandEditedRegion(ProjectError):
    """A region the editor owns whose overlay fragment has been hand-edited
    past the emitter's grammar, so a structured save refuses to write over it.

    The editor's fragments are whole-file overlay entries it rewrites from a
    model, so a save is an overwrite -- and for a region whose document
    *defaults* rather than carries (the warp, exit and sprite-disable tables),
    a fragment that did not parse leaves the document holding vanilla, which
    would otherwise be written back as a revert and **delete** the hand-edited
    file. Refusing here is what keeps the grammar the ownership fence: what
    the editor can read it may rewrite, and what it cannot it leaves alone.
    """

    def __init__(self, region_id: str, path: Path, reason: str) -> None:
        self.region_id = region_id
        #: The overlay fragment, which is the file to fix or revert.
        self.path = path
        #: The parse failure, which names the line.
        self.reason = reason
        super().__init__(
            f"{region_id} is hand-edited past what the editor can read "
            f"({reason}). Fix or revert {path}; nothing was saved."
        )


class AsmRegionFiles:
    """A project's editable asm regions: what each holds, what a save of one
    has to fit, and the fragments it writes.

    Mixed into :class:`~shiny_mushroom.project.Project`, whose overlay,
    metadata and cartridge base every method here goes through -- ``self``
    is that project.
    """

    # -- editable asm regions -------------------------------------------------

    def asm_rows(self, region_id: str):
        """A region's rows as the build would read them: the overlay's fragment
        if this project saved one, the disassembly's otherwise.

        The model is whatever the region's codec speaks -- see
        :mod:`smw_tools.asm_regions`. A hand-edited overlay fragment that has
        left the emitter's grammar raises
        :class:`~smw_tools.asm_codec.AsmRegionError` naming the file and
        line, which the caller surfaces rather than guessing around.
        """
        region = self._applicable_region(region_id)
        return region.parse(self._region_text(region), self.cartridge_base)

    @_scanned
    def _region_text(self, region: asm_codec.AsmRegion) -> str:
        """``region``'s fragment as the build would assemble it: every file
        it spans, each the overlay's where this project saved one and the
        disassembly's otherwise, joined in ROM order. A region of one file is
        that file; one split an entry a file (the messages) reads as the
        index splices it, so a shadowed entry sits among unshadowed ones.

        **Read once inside a :func:`scanning_once` block and no longer**
        (:func:`_scanned`), because half of what it reads is the overlay and
        a hand edit lands there without this process writing anything. What
        the block buys is the repetition: pricing one fragment reads every
        other member of the run it shares, so a pass over all twenty-one
        regions asks for the same handful of fragments dozens of times, and
        on a checkout under a mounted Windows drive a read is milliseconds.
        Outside a block every caller reads the disk, which is the answer that
        cannot be stale.
        """
        return region.read(
            lambda path: self.source(self.base / path).read_text("utf-8")
        )

    def _region_overlays(self, region: asm_codec.AsmRegion) -> list[Path]:
        """Every overlay file ``region`` owns, held or not: its declared
        files, plus any the overlay holds of its shape -- a grown region's
        added entries, which no declaration lists."""
        declared = [self.overlaid(self.base / path) for path in region.files]
        if region.fixed_files:
            # Nothing else can be the region's, so the walk could only turn
            # up files already listed -- and it is a directory walk and a
            # stat a file, once per region, on the pass that asks all
            # twenty-one whether they are edited.
            return declared
        folder = self.overlaid(self.base / region.path.parent)
        found = [
            path
            for path in (sorted(folder.rglob("*")) if folder.is_dir() else ())
            if path.is_file()
            and region.owns(path.relative_to(self.overlaid(self.base)))
            and path not in declared
        ]
        return declared + found

    def _applicable_region(
        self, region_id: str, base: RomBase | None = None
    ) -> asm_codec.AsmRegion:
        """The region, or a refusal for a target whose build routes around
        its fragment -- an overlay written there would be silently ignored,
        the stock-build failure the overlay must never allow."""
        region = asm_regions.region_for(region_id, base or self.cartridge_base)
        if not region.applies_to(self.target_id):
            raise asm_codec.AsmRegionError(
                f"{region_id} does not apply to target {self.target_id}: "
                f"its build assembles a different payload"
            )
        return region

    def save_asm_regions(
        self,
        models: dict[str, object],
        runs: dict[str, asm_room.Run],
        base: RomBase | None = None,
    ) -> list[Path]:
        """Write asm regions into the overlay: every region given, or nothing.

        ``runs`` is per region the run of ROM the project's own build put its
        fragment in, and who else is in it --
        :func:`shiny_mushroom.build.asm_runs` reads that out of the build's
        symbol file. Every region is emitted (and so priced) before anything
        is written, which is what makes a refused save not a save without any
        rollback: :class:`~smw_tools.asm_codec.AsmRegionFull` can only be
        raised while the overlay is still untouched.

        A region whose rows equal the disassembly's is *reverted* rather than
        written -- the overlay is the diff, and an edit that puts the stock
        rows back is not a diff worth keeping. Only the regions that differ
        are emitted, so only those need a run.

        ``base`` is the cartridge the fragment is being written *for*,
        defaulting to :attr:`cartridge_base` -- which is what every save
        means. It is passed only while a feature is being switched: the
        project is then between two cartridges, and the overlay has to be
        re-fitted to the one it is going to rather than to the one its last
        build produced (:mod:`shiny_mushroom.features`).
        """
        return self._write_asm_regions(self._emit_asm_regions(models, runs, base))

    def _emit_asm_regions(
        self,
        models: dict[str, object],
        runs: dict[str, asm_room.Run],
        base: RomBase | None = None,
    ) -> list[tuple[asm_codec.AsmRegion, dict[Path, str] | None]]:
        """Price every region, and say what each one would be written as.

        ``None`` for a region whose rows are the disassembly's own: that is a
        revert rather than a write, and it needs no run.

        **Pure**: nothing has moved when this returns and nothing has moved
        when it raises, which is what lets a save that will not fit be refused
        whole. :meth:`save_world_map` calls this before it writes its own parts
        for exactly that reason, and hands what comes back to
        :meth:`_write_asm_regions` afterwards rather than emitting a second
        time. The hand-edit check belongs here for the same reason: the write
        runs last, after the raw and plain parts have landed, so a refusal
        there would leave those written.
        """
        for_cart = base if base is not None else self.cartridge_base
        emitted: list[tuple[asm_codec.AsmRegion, dict[Path, str] | None]] = []
        wrote: dict[str, int] = {}
        reverted: dict[str, int] = {}
        for region_id, model in models.items():
            region = self._applicable_region(region_id, for_cart)
            self._check_readable(region_id, region, for_cart)
            stock = self.asm_region_stock(region_id, for_cart)
            if model == stock:
                emitted.append((region, None))
                # Priced all the same: its overlay fragment is about to be
                # deleted, so what it takes of a run it shares is the
                # disassembly's rows and not the ones still on disk.
                reverted[region_id] = region.fits(model, None)
                continue
            if region_id not in runs:
                raise ProjectError(
                    f"saving {region_id} needs its run -- "
                    "see shiny_mushroom.build.asm_runs"
                )
            # Emitted unpriced, then priced by the run below: a fragment that
            # shares one is bounded by what the others leave, and that is not a
            # number this can ask of the fragment alone. Handed the stock rows
            # so a region of several files writes the ones that differ.
            emitted.append((region, region.emit_files(model, None, for_cart, stock)))
            wrote[region_id] = region.fits(model, None)
        self._price_runs(wrote, reverted, runs, for_cart)
        return emitted

    def _price_runs(
        self,
        wrote: dict[str, int],
        reverted: dict[str, int],
        runs: dict[str, asm_room.Run],
        base: RomBase,
    ) -> None:
        """Refuse a save whose fragments no longer fit the runs they share.

        Priced per **run** and not per fragment. Two that share one may each fit
        on its own and not together, which is the whole of what a shared run
        means -- and a fragment nothing is saving still occupies its rows, so
        the members left alone are counted at what the project holds for them.

        **What this save is giving back counts too.** A member of the same save
        whose rows went back to the disassembly's is a revert rather than a
        write, so it is not in ``wrote`` -- and reading it off disk would price
        it at the overlay fragment the write is about to delete. A save that
        shrinks one member to stock while growing another would be refused for
        room it is handing over in the same breath.
        """
        held = {**reverted, **wrote}
        for region_id in wrote:
            run = runs[region_id]
            used = dict(held)
            for member in run.members:
                if member in used:
                    continue
                other = self._applicable_region(member, base)
                used[member] = other.fits(
                    other.parse(self._region_text(other), base), None
                )
            spare = run.spare(used)
            if spare < 0:
                needed = sum(used.get(m, 0) for m in run.members)
                changed = ", ".join(sorted(set(wrote) & set(run.members)))
                # What the members may have, so the run's reservation comes off
                # it -- `spare` subtracts that too, and a room that did not
                # would report an overflow smaller than the reservation as a
                # negative number of bytes to take back out.
                raise asm_codec.AsmRegionFull(changed, needed, run.size - run.reserved)

    def _check_readable(
        self,
        region_id: str,
        region: asm_codec.AsmRegion,
        base: RomBase | None = None,
    ) -> None:
        """Refuse to write over a fragment the editor can no longer read.

        Only an overlay fragment can be hand-edited -- the base tree's own is
        the disassembly's and this project never writes there -- so a region
        with nothing in the overlay is always writable.
        """
        held = [path for path in self._region_overlays(region) if path.is_file()]
        if not held:
            return
        try:
            region.parse(self._region_text(region), base or self.cartridge_base)
        except asm_codec.AsmRegionError as error:
            raise HandEditedRegion(region_id, held[0], str(error)) from error

    def _write_asm_regions(
        self, emitted: list[tuple[asm_codec.AsmRegion, dict[Path, str] | None]]
    ) -> list[Path]:
        """Write what :meth:`_emit_asm_regions` priced, and say which files
        moved. Infallible by then: the pricing is where a save is refused.

        A region's files not among the emitted ones are the disassembly's --
        a revert whole, the entries of a split region that came back to
        stock, or the added entries of a grown one that shrank -- and any
        overlay copy of them goes, for the same reason a stock save is a
        delete: the overlay is the diff."""
        written: list[Path] = []
        touched = False
        for region, texts in emitted:
            kept = (
                set()
                if texts is None
                else {self.overlaid(self.base / path) for path in texts}
            )
            for destination in self._region_overlays(region):
                if destination not in kept and destination.is_file():
                    destination.unlink()
                    touched = True
            if texts is None:
                continue
            for path, text in texts.items():
                destination = self.overlaid(self.base / path)
                destination.parent.mkdir(parents=True, exist_ok=True)
                _write_atomic(destination, text)
                written.append(destination)
                touched = True
        if touched:
            self.mark_modified()
        return written

    def revert_asm_region(self, region_id: str) -> Path | None:
        """Take one region's edit back out of the overlay. Deleting the
        fragment is the revert, exactly as it is for a level."""
        region = asm_regions.declared_region(region_id)
        held = [path for path in self._region_overlays(region) if path.is_file()]
        if not held:
            return None
        for path in held:
            path.unlink()
        self.mark_modified()
        return held[0]

    def asm_region_edited(self, region_id: str) -> bool:
        """Whether this project has saved ``region_id``."""
        # The declared lookup: edited-ness is a fact about the overlay file,
        # and a feature's own region still names its fragment on a cartridge
        # without the feature -- where the answer is simply "no".
        region = asm_regions.declared_region(region_id)
        if not region.applies_to(self.target_id):
            return False
        return any(path.is_file() for path in self._region_overlays(region))

    def asm_region_stock(self, region_id: str, base: RomBase | None = None):
        """A region's rows as the disassembly ships them, the overlay ignored
        -- what a model is compared against to decide whether a save is an
        edit at all. ``None`` when the base tree does not carry the fragment:
        a minimal base has nothing to edit, and nothing to compare against --
        as does a region whose fragment this project's target never
        assembles.

        ``base`` is the cartridge to read them as, defaulting to this
        project's own -- see :meth:`save_asm_regions` for the one caller that
        passes another."""
        for_cart = base if base is not None else self.cartridge_base
        try:
            region = asm_regions.region_for(region_id, for_cart)
        except asm_codec.AsmRegionError:
            # A feature's own region on a cartridge without the feature --
            # nothing assembles the fragment, so there is nothing to edit.
            return None
        if not region.applies_to(self.target_id):
            return None
        try:
            text = asm_room.tree_text(region, self.base)
        except OSError:
            # The base tree does not carry the fragment -- a minimal base has
            # nothing to edit and nothing to compare against.
            return None
        return region.parse(text, for_cart)
