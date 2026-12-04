"""The search index kept true of the project as Save would leave it.

:func:`~shiny_mushroom.index.build_index` reads a cartridge, and the cartridge
the editor opens is the project's last build. Two things can be newer than it,
and a search has to see both:

- **the level on the canvas**, whose held document
  (:attr:`MainWindow._doc <shiny_mushroom.ui.main_window.MainWindow>`) carries
  every edit made since the level was opened, saved or not;
- **a level the project holds that the cartridge does not**: one with a saved
  file in the overlay, a deleted label or a remapped pointer that the opened
  cartridge was not built from.

So each indexed level is answered by the first of three that has it: the held
document, the project's files, the cartridge. :class:`LiveIndex` holds the
cartridge's reading and lays the other two over it **one level at a time**
(:meth:`~shiny_mushroom.index.LevelIndex.put_level`): an edit re-reads the
document's records and nothing else, and a write re-reads the levels whose
files or pointers moved.

**Which level numbers read which streams is the project's to say**, from its
pointer tables as they stand -- the same tables a load follows -- so a level
remapped or added since the build is filed under its own number, and a pair
the project has split is two entries. Levels reading the same pair of streams
are one entry, under the lowest number. Only without a project are the
cartridge's own pointers the answer.

Qt-free: the window tells it what it holds (:meth:`LiveIndex.hold`) and asks it
to look at the project again (:meth:`LiveIndex.refresh`), and each answers
whether anything a search could find has moved.
"""

from __future__ import annotations

from collections.abc import Hashable, Mapping
from dataclasses import replace
from hashlib import blake2b
from itertools import count
from typing import TYPE_CHECKING, Protocol

from shiny_mushroom.header import HEADER_SIZE, field_value
from shiny_mushroom.hexnum import hexnum
from shiny_mushroom.index import (
    LevelIndex,
    Occurrence,
    occurrences,
    read_cartridge,
    read_sprites,
    shape_from_header,
)
from shiny_mushroom.mwl import MwlError, read_level
from shiny_mushroom.objects import parse_objects
from shiny_mushroom.project_files import writes
from shiny_mushroom.project_levels import EMPTY_LAYER1, EMPTY_SPRITES
from shiny_mushroom.token_table import TokenTableError
from smw_tools.asm_codec import AsmRegionError
from smw_tools.levels import undecorated

if TYPE_CHECKING:
    from pathlib import Path

    from shiny_mushroom.addresses import Addresses
    from shiny_mushroom.edit import Level
    from shiny_mushroom.project import Project
    from smw_tools.levels import LevelFile

#: What a survey says of one level number: which pair of streams it reads,
#: and the state of the project's files for it -- ``None`` where it reads the
#: checkout's own files under the checkout's own pointers.
type Placement = tuple[Hashable, Hashable | None]


#: Reading numbers, unique in the process rather than per index: a result kept
#: across a rebuild -- which makes a new index -- must not take a uid of the
#: old index's reading for one of the new one's.
_READINGS = count(1)


class UnreadableFile(Exception):
    """A project file a survey or a level's read needed does not read; the
    message names it and says why, for the person to be told."""


class SavedLevels(Protocol):
    """What a live index asks a project. :class:`ProjectLevels` is the real
    one; a test hands in a fake."""

    def generation(self) -> int:
        """A number that moves whenever anything may have been written."""
        ...

    def survey(self) -> Mapping[int, Placement]:
        """Every level number the project places -> its :data:`Placement`.
        Raises :class:`UnreadableFile` where the tables do not read."""
        ...

    def streams(self, level: int) -> tuple[bytes, bytes] | None:
        """``(header + objects, sprites)`` as the last survey found them.
        Raises :class:`UnreadableFile` where a container does not read."""
        ...

    def dimensions(self, level: int) -> bytes | None:
        """The level's dimensions row where the project holds one. Raises
        :class:`UnreadableFile` where the table does not read."""
        ...


class ProjectLevels:
    """:class:`SavedLevels` over a :class:`~shiny_mushroom.project.Project`.

    **One reading of the project per survey.** The pointer tables, the level
    map, the overlay's containers and the deleted labels are read once, and
    each overlay container is stat'd once, however many level numbers read it;
    :meth:`streams` then reads against that survey rather than asking the
    project afresh per level, which is
    :meth:`~shiny_mushroom.project_levels.LevelFiles.level_streams`' answer
    without its per-call lookups. A file's state is its size and
    modification time, the same trade the build's fingerprint makes.
    """

    def __init__(self, project: Project) -> None:
        self._project = project
        self._map: dict[int, LevelFile] = {}
        self._labels: dict[int, tuple[str, str]] = {}
        self._edited: dict[str, Path] = {}
        self._deleted: frozenset[str] = frozenset()
        self._read: dict[Path, tuple[bytes, bytes]] = {}

    def generation(self) -> int:
        # Every write into any project steps this, removals included -- see
        # `project_files.writes`.
        return writes()

    def survey(self) -> dict[int, Placement]:
        project = self._project
        self._map = {}
        self._read = {}
        try:
            self._edited = project.edited_containers()
            self._deleted = frozenset(project.deleted_level_labels())
            self._map = project.level_map()
            layer1, sprites = project.level_pointer_labels()
            repointed = set(project.repointed_levels())
        except (OSError, TokenTableError) as error:
            self._map = {}
            raise UnreadableFile(
                f"the level pointer tables do not read ({error})"
            ) from error
        stats = {path: _stat(path) for path in self._edited.values()}
        found: dict[int, Placement] = {}
        for level, where in self._map.items():
            if level >= len(layer1) or level >= len(sprites):
                continue
            labels = (undecorated(layer1[level]), undecorated(sprites[level]))
            self._labels[level] = labels
            files = tuple(
                sorted(
                    {
                        stats[self._edited[path.stem]]
                        for path in where.paths
                        if path.stem in self._edited
                    }
                )
            )
            gone = tuple(label in self._deleted for label in labels)
            saved = bool(files) or any(gone) or level in repointed
            found[level] = (labels, (files, gone) if saved else None)
        return found

    def streams(self, level: int) -> tuple[bytes, bytes] | None:
        where = self._map.get(level)
        labels = self._labels.get(level)
        if where is None or labels is None:
            return None
        # A deleted label's stream is the empty level the build inserts under
        # it -- what the number loads as, not what the file holds.
        layer1 = (
            EMPTY_LAYER1 if labels[0] in self._deleted else self._parts(where.layer1)[0]
        )
        sprites = (
            EMPTY_SPRITES
            if labels[1] in self._deleted
            else self._parts(where.sprites)[1]
        )
        return layer1, sprites

    def _parts(self, path: Path) -> tuple[bytes, bytes]:
        """A container's two streams, the overlay's copy where it has one,
        read once per survey."""
        held = self._read.get(path)
        if held is None:
            source = self._project.source(path)
            try:
                held = self._read[path] = read_level(source.read_bytes())
            except (OSError, MwlError) as error:
                raise UnreadableFile(
                    f"{source.name} does not read ({error})"
                ) from error
        return held

    def dimensions(self, level: int) -> bytes | None:
        # The row the build will read: the overlay's where it has saved one,
        # and empty -- the cartridge then answers -- without the tables.
        project = self._project
        if not project.has_level_dimensions:
            return None
        try:
            row = project.level_dimensions(level)
        except (OSError, AsmRegionError) as error:
            raise UnreadableFile(
                f"the level dimensions table does not read ({error})"
            ) from error
        return row or None


def _stat(path: Path) -> tuple[str, int, int]:
    try:
        found = path.stat()
    except OSError:
        return (path.name, -1, -1)
    return (path.name, found.st_mtime_ns, found.st_size)


class LiveIndex:
    """A cartridge's index with the held document and the project laid over
    it. :attr:`index` is the one :class:`LevelIndex` the window searches, and
    it is changed in place.

    Made from the cartridge alone; the project is first looked at by the
    first :meth:`refresh`.

    ``built`` says the cartridge is the build of the project's files as they
    stand -- what the build's own up-to-date test
    (:func:`~shiny_mushroom.build.needs_build`) answers, asked before the
    index is made. The first survey is then the record of what the cartridge
    holds, and a level placed exactly as it was then is read from the
    cartridge rather than from its files until a write moves it. Without it,
    a level with a saved file, a deleted label or a remap is read from the
    project's files, and every other from the cartridge.

    A project file that does not read is never answered for by the cartridge's
    older records: the level is left out of the index, and :attr:`problems`
    says which file and why. Tables that do not read leave the cartridge's
    grouping in place, said the same way.
    """

    def __init__(
        self,
        rom: bytes,
        *,
        where: Addresses,
        saved: SavedLevels | None = None,
        names: Mapping[int, str] | None = None,
        built: bool = False,
    ) -> None:
        self._rom = rom
        self._where = where
        self._saved = saved
        self._names = dict(names or {})
        # What a cartridge occurrence's offset is into: these bytes, so a
        # reopen of the same image is the same reading of them.
        tag = ("cartridge", blake2b(rom, digest_size=16).digest())
        reading = read_cartridge(rom, where=where, names=self._names, stream=tag)
        #: The cartridge's records by *its* representatives, and which of
        #: them each level number reads under the cartridge's pointers.
        self._cartridge = reading.found
        self._cart_claims = reading.claims
        #: Level number -> the level its records are filed under.
        self._claims = dict(reading.claims)
        #: What the window searches.
        self.index = LevelIndex(sprite_tilesets=reading.sprite_tilesets)
        self._built = built
        #: Why the tables could not be surveyed, and representative -> why
        #: its saved files could not be read.
        self._tables_problem: str | None = None
        self._unreadable: dict[int, str] = {}
        self._survey: dict[int, Placement] | None = None
        #: The survey the cartridge was built from, where that is known.
        self._baseline: dict[int, Placement] | None = None
        #: Representative -> (the placement read, its records or why not).
        self._read: dict[int, tuple[Placement, tuple[Occurrence, ...] | str]] = {}
        #: Representative -> what was last put into the index for it.
        self._shown: dict[int, Hashable] = {}
        self._generation: int | None = None
        #: (level, document, reading) for the level on the canvas, or ``None``;
        #: a serial that moves whenever it does, and its records per filing.
        self._held: tuple[int, Level, int] | None = None
        self._held_serial = 0
        self._held_records: tuple[int, int, tuple[Occurrence, ...]] | None = None
        #: What the held document's uids were handed out by, and the number
        #: that reading goes by -- see :attr:`reading`.
        self._lineage: object | None = None
        #: The number of the reading the held document's uids belong to;
        #: stepped whenever the lineage changes, and carried on every
        #: occurrence read out of the document
        #: (:attr:`~shiny_mushroom.index.Occurrence.reading`).
        self.reading = 0
        self._settle_all()

    @property
    def problems(self) -> tuple[str, ...]:
        """What of the project could not be read, one line each, for the
        person to be told: the tables, then each level left out."""
        found = [] if self._tables_problem is None else [self._tables_problem]
        found += [
            f"{hexnum(rep, 3)} is left out: {why}"
            for rep, why in sorted(self._unreadable.items())
        ]
        return tuple(found)

    def representative(self, level: int) -> int:
        """The level ``level``'s records are filed under: the lowest level
        number reading the same streams, or ``level`` itself."""
        return self._claims.get(level, level)

    def hold(
        self, level: int | None, doc: Level | None, lineage: object | None = None
    ) -> bool:
        """The document on the canvas is ``doc``, of ``level`` -- or there is
        none. Whether the index moved.

        Free when the document has not changed: documents are immutable, so
        the same object is the same records. Otherwise one level's records are
        read out of the document, and a level the canvas has let go of goes
        back to what the project or the cartridge holds for it.

        ``lineage`` is what hands the document's uids out -- the window's undo
        history, which a level read afresh replaces. A new one starts a new
        :attr:`reading`, because its records are numbered from one again and a
        uid kept from the last would name some other record.
        """
        if lineage is not self._lineage:
            self._lineage = lineage
            self.reading = next(_READINGS)
        held = None if level is None or doc is None else (level, doc, self.reading)
        old = self._held
        if old is None and held is None:
            return False
        if (
            old is not None
            and held is not None
            and old[0] == held[0]
            and old[1] is held[1]
            and old[2] == held[2]
        ):
            return False
        self._held = held
        self._held_serial += 1
        touched = {self.representative(one[0]) for one in (old, held) if one}
        return self._settle(touched)

    def refresh(self) -> bool:
        """Look at the project again; whether the index moved.

        Free unless something has been written since the last look. Then it
        is one survey of the project and a read of each level whose placement
        moved.
        """
        saved = self._saved
        if saved is None:
            return False
        generation = saved.generation()
        if generation == self._generation:
            return False
        self._generation = generation
        try:
            survey = dict(saved.survey())
        except UnreadableFile as error:
            survey = {}
            self._tables_problem = str(error)
        else:
            self._tables_problem = None
        self._survey = survey
        if self._built and self._baseline is None:
            self._baseline = dict(survey)
        if survey:
            claimed: dict[Hashable, int] = {}
            self._claims = {
                level: claimed.setdefault(survey[level][0], level)
                for level in sorted(survey)
            }
        else:
            self._claims = dict(self._cart_claims)
        return self._settle_all()

    # -- putting each level's records in the index ----------------------------

    def _settle_all(self) -> bool:
        """Every entry from its first source, and none for a number that no
        longer is one."""
        reps = set(self._claims.values())
        moved = False
        for gone in set(self._shown) - reps:
            del self._shown[gone]
            self._unreadable.pop(gone, None)
            moved = self.index.put_level(gone, None) or moved
        return self._settle(reps) or moved

    def _settle(self, reps: set[int]) -> bool:
        """Put each of ``reps``' records from its first source into the
        index, where that source has changed since the last time."""
        moved = False
        for rep in reps:
            key, records = self._source(rep)
            if rep in self._shown and self._shown[rep] == key:
                continue
            self._shown[rep] = key
            moved = self.index.put_level(rep, records) or moved
        return moved

    def _source(self, rep: int) -> tuple[Hashable, tuple[Occurrence, ...] | None]:
        """Where ``rep``'s records come from now, and the records: the held
        document, the project's files, the cartridge, in that order."""
        held = self._held
        if held is not None and self.representative(held[0]) == rep:
            self._unreadable.pop(rep, None)
            return ("held", self._held_serial, rep), self._held_occurrences(rep)
        survey = self._survey
        placement = None if survey is None else survey.get(rep)
        if placement is not None and not self._as_built(rep, placement):
            read = self._read.get(rep)
            if read is None or read[0] != placement:
                try:
                    found: tuple[Occurrence, ...] | str = self._read_saved(
                        rep, placement
                    )
                except UnreadableFile as error:
                    found = str(error)
                read = self._read[rep] = (placement, found)
            if isinstance(read[1], str):
                self._unreadable[rep] = read[1]
                return ("unreadable", placement), None
            self._unreadable.pop(rep, None)
            return ("saved", placement), read[1]
        self._unreadable.pop(rep, None)
        cart = self._cart_claims.get(rep)
        return ("cartridge", cart), self._cart_records(rep, cart)

    def _as_built(self, rep: int, placement: Placement) -> bool:
        """Whether the cartridge holds ``rep``'s streams as the project now
        places them."""
        if self._baseline is not None:
            return self._baseline.get(rep) == placement
        return placement[1] is None

    def _held_occurrences(self, rep: int) -> tuple[Occurrence, ...]:
        cached = self._held_records
        if cached is not None and cached[:2] == (self._held_serial, rep):
            return cached[2]
        assert self._held is not None
        _level, doc, reading = self._held
        found = occurrences(
            rep,
            doc.objects,
            doc.sprites,
            doc.fg_bg_tileset,
            reading=reading,
            stream=("held", reading, self._held_serial),
        )
        self._held_records = (self._held_serial, rep, found)
        return found

    def _cart_records(
        self, rep: int, cart: int | None
    ) -> tuple[Occurrence, ...] | None:
        """The cartridge's records for the streams ``rep`` reads, filed under
        ``rep`` -- which is not the cartridge's own representative where the
        project groups the numbers differently."""
        found = None if cart is None else self._cartridge.get(cart)
        if found is None or cart == rep:
            return found
        return tuple(replace(occurrence, level=rep) for occurrence in found)

    def _read_saved(self, rep: int, placement: Placement) -> tuple[Occurrence, ...]:
        """A level's records from the project's files, with the shape its own
        saved header gives it. Raises :class:`UnreadableFile` where they do
        not read."""
        saved = self._saved
        assert saved is not None
        streams = saved.streams(rep)
        if streams is None:
            return ()
        layer1, sprites = streams
        header = layer1[:HEADER_SIZE]
        if len(header) < HEADER_SIZE:
            raise UnreadableFile(
                f"its saved header is {len(header)} bytes, not {HEADER_SIZE}"
            )
        shape = shape_from_header(
            self._rom, rep, header, where=self._where, dimensions=saved.dimensions(rep)
        )
        objects = parse_objects(layer1[HEADER_SIZE:], shape)
        return occurrences(
            rep,
            objects,
            read_sprites(sprites, shape, self._rom, self._where, self._names),
            field_value(header, "fg_bg_tileset"),
            stream=("saved", placement),
        )
