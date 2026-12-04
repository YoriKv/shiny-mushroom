"""A project: the folder an edit is saved into, laid over the disassembly.

**Nothing the editor saves touches ``smw/src/``.** A project is a folder of its
own holding a ``project.json`` and a sparse ``overlay/`` -- a mirror of the game
folder containing only the files that have been changed. Saving level ``$105``
writes ``overlay/levels/105.mwl`` and nothing else; a build assembles the tree
as *base then overlay*, so every file nobody has touched is still the
disassembly's own.

That is worth the indirection for three reasons, and they are the whole design:

- **The checkout stays byte-exact.** ``smw/`` is the reference, and the one rule
  the repository has is that it builds all five releases to the pinned hashes.
  An editor that wrote into it would break that with the first save, and the
  gate that catches it runs for four minutes.
- **An edit is reviewable and revertible as a file.** The overlay *is* the diff:
  what is in it is what has been changed, and deleting a file from it puts that
  level back to stock. There is no separate record to keep in step.
- **Several hacks can share one disassembly.** The base is read-only, so a
  project is just a folder, and the expensive thing -- a checkout with its
  extracted assets -- is not copied per project.

Qt-free, like everything outside :mod:`shiny_mushroom.ui`: a project is a
directory layout and a JSON file, and both are testable by handing this a
``tmp_path``.

The container a level's bytes live in is :mod:`smw_tools.levels`'s business, and
rewriting one is :mod:`shiny_mushroom.mwl`'s. This module knows only that a
level resolves to some files under the game folder, and that a saved one goes to
the same relative path under the overlay.

**A project is more than one subject, and each has a module.** Here are the
folder and its ``project.json``, the overlay primitives every subject writes
through, the Map16 tables, the custom tiles, the patch and feature manifests
and the listing. The rest are mixed into :class:`Project` from beside it --
:mod:`shiny_mushroom.project_levels`, :mod:`shiny_mushroom.project_graphics`,
:mod:`shiny_mushroom.project_music`, :mod:`shiny_mushroom.project_overworld`,
:mod:`shiny_mushroom.project_palettes` and
:mod:`shiny_mushroom.project_regions` -- so a caller still asks the project
for all of it and each subject is read in one place. The write and cache
primitives they share are :mod:`shiny_mushroom.project_files`; the four of
those a caller outside the package asks for -- :class:`ProjectError`,
:data:`RAW_NAME`, :func:`forget_readings` and :func:`scanning_once` -- are
published here as well, because this module is the face and that one is the
plumbing, as is :class:`HandEditedRegion` from
:mod:`shiny_mushroom.project_regions`, which the windows catch. A name of
either module nothing outside it asks for is not.
"""

from __future__ import annotations

import json
import re
import shutil
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from shiny_mushroom import custom_tiles as custom_tiles_model
from shiny_mushroom import map16

# Every `x as x` from `project_files` and `project_regions` is published from
# here on purpose, and the redundant alias is what says so -- see the module
# docstring. The plain names are this module's own use, and nothing else.
from shiny_mushroom.project_files import OUTPUT_DIR as OUTPUT_DIR
from shiny_mushroom.project_files import RAW_NAME as RAW_NAME
from shiny_mushroom.project_files import ProjectError as ProjectError
from shiny_mushroom.project_files import (
    _capture,
    _now,
    _remembered,
    _restore,
    _string_list,
    _write_atomic,
)
from shiny_mushroom.project_files import forget_readings as forget_readings
from shiny_mushroom.project_files import scanning_once as scanning_once
from shiny_mushroom.project_graphics import GraphicsFiles, is_sidecar
from shiny_mushroom.project_levels import LevelFiles
from shiny_mushroom.project_music import MusicFiles
from shiny_mushroom.project_overworld import WorldMapFiles
from shiny_mushroom.project_palettes import PaletteFiles
from shiny_mushroom.project_regions import AsmRegionFiles
from shiny_mushroom.project_regions import HandEditedRegion as HandEditedRegion
from smw_tools import custom_tiles as custom_tiles_tools
from smw_tools import growable_banks
from smw_tools import music as music_tools
from smw_tools.bases import (
    BASES,
    DEFAULT_BASE,
    DEFAULT_TARGET,
    BuildTarget,
    RomBase,
)
from smw_tools.bases import base as rom_base
from smw_tools.features import FEATURES, FeatureError, applied
from smw_tools.paths import ASSETS_DIR, GAME_DIR, data_dir
from smw_tools.rom_sizes import ROM_SIZES, STOCK, RomSize

#: The project's own metadata file, and the directory the overlay lives in.
PROJECT_FILE = "project.json"
OVERLAY_DIR = "overlay"

#: Where the project's asm patches live -- see :attr:`Project.patches_dir`.
PATCHES_DIR = "patches"

#: What the build records about the cartridge it produced -- the base, the
#: target, the size, the features and the fingerprint of its inputs. Written
#: by :func:`shiny_mushroom.build.build`; read here because two of those are
#: what the *project* is read through afterwards, and the folder is its own.
BUILD_STATE = ".build-state.json"

#: Feature ids an update merged into another, read as what they became so
#: a project saved before the merge keeps its switch: the three code
#: features and the UberASM dialect are one ``uberasm`` feature
#: (UberASM Support) now, and the PIXI dialect rode into
#: ``custom-sprites`` (Custom sprites (PIXI)) the same way.
MERGED_FEATURES = {
    "level-code": "uberasm",
    "gamemode-code": "uberasm",
    "global-code": "uberasm",
    "pixi": "custom-sprites",
}

#: What the overlay files the extracted graphics, music and samples under. They
#: live outside the source tree, so the overlay needs a name for them that cannot
#: collide with the game folder's own -- see :attr:`Project.roots`.
ASSETS_NAME = "assets"

#: What a project may be called. Lowercase letters and digits with ``-`` and
#: ``_`` between them, starting alphanumeric -- the safe intersection of what
#: Windows, macOS and Linux all accept, with no spaces, no reserved punctuation
#: and no trailing-dot pitfalls. The folder name **is** the project's name, so
#: this is a filesystem rule rather than a style preference. The same
#: expression is stated as :data:`smw_tools.features.ID_PATTERN` for its own
#: reasons; a test pins the two equal.
NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")

#: Names Windows reserves for devices. A folder called ``con`` cannot be created
#: there, and finding that out at save time is worse than refusing it up front.
RESERVED_NAMES = frozenset(
    {"con", "prn", "aux", "nul"}
    | {f"com{digit}" for digit in range(1, 10)}
    | {f"lpt{digit}" for digit in range(1, 10)}
)

#: What a project is called when nobody has said.
DEFAULT_NAME = "new-shiny"


def valid_name(name: str) -> bool:
    """Whether ``name`` can be a project folder on every platform."""
    return bool(NAME_PATTERN.match(name)) and name not in RESERVED_NAMES


def _stock_size(base_id: str) -> str:
    """The size ``base_id`` builds when nobody has chosen one.

    Tolerant of a base this build does not have, because :func:`projects` lists
    one of those rather than refusing it -- and a listing still has to say
    something for the size column.
    """
    return BASES[base_id].stock_size if base_id in BASES else STOCK


def _read_metadata(root: Path) -> tuple[dict, str]:
    """What ``project.json`` under ``root`` holds, and why it could not be read.

    The reason is ``""`` when the file parsed or is absent -- a project made
    before a field was recorded reads as an empty mapping, which every reader
    of it already allows for. Anything else is a file that exists and cannot
    be trusted: unreadable, not UTF-8, not JSON, or not a JSON object.
    """
    try:
        text = (root / PROJECT_FILE).read_text("utf-8")
    except FileNotFoundError:
        return {}, ""
    except (OSError, ValueError) as error:
        return {}, str(error)
    try:
        found = json.loads(text)
    except ValueError as error:
        return {}, str(error)
    if not isinstance(found, dict):
        return {}, "it does not hold a JSON object"
    return found, ""


def _check_rom_size(base_id: str, rom_size_id: str, of: str = "a project") -> None:
    """Refuse a size the project's base cannot be assembled at.

    **The ladder is the base's, not the module's**: ``vanilla`` runs 512 KB to
    4 MB and ``sa1`` 1 MB to 8 MB, and they overlap without agreeing -- there is
    no 512 KB SA-1 cartridge and no 8 MB LoROM one. So this is one question
    rather than "does the size exist" and "may this base be resized" separately.
    See :attr:`smw_tools.bases.RomBase.sizes`.
    """
    offered = rom_base(base_id).sizes
    if rom_size_id not in offered:
        raise ProjectError(
            f"{of} names the ROM size {rom_size_id!r}; the ROM base "
            f"{base_id!r} offers {', '.join(offered)}"
        )


#: Where :func:`projects_root` answers, when something has redirected it. Only
#: :func:`use_projects_root` sets it.
_root: Path | None = None


def use_projects_root(root: Path | None) -> None:
    """Point every later :func:`projects_root` call somewhere else.

    **For tests**, and for the same reason
    :func:`~shiny_mushroom.ui.settings.use_store` exists: without it a test run
    creates folders in the developer's own application-data directory and lists
    the projects they are actually working on. ``None`` puts it back.
    """
    global _root
    _root = root


def projects_root() -> Path:
    """Where projects are kept: the platform's application-data directory.

    Computed here rather than asked of Qt, because this module is Qt-free and
    the emulator worker imports things beside it. The three answers are the
    conventional ones, and each honours the environment variable its platform
    uses so a person who has moved their data directory is followed.
    """
    if _root is not None:
        return _root
    return _data_dir() / "projects"


#: Where :func:`cache_root` answers, when something has redirected it. Its own
#: variable rather than a sibling of ``_root``, because the two are redirected
#: for different reasons: a test points projects somewhere to keep a listing
#: honest, and points the cache somewhere to keep a capture out of the
#: developer's own.
_cache: Path | None = None


def use_cache_root(root: Path | None) -> None:
    """Point every later :func:`cache_root` call somewhere else. **For tests**,
    on the same terms as :func:`use_projects_root`."""
    global _cache
    _cache = root


def cache_root() -> Path:
    """Where derived data that can always be recomputed is kept.

    Beside the projects rather than inside one, because what is filed here is a
    property of a **cartridge** and several projects can share one -- the player
    capture (:mod:`shiny_mushroom.emu.player_cache`), the booted cartridge
    (:mod:`shiny_mushroom.emu.boot_cache`) and the sprite captures
    (:mod:`shiny_mushroom.emu.art_cache`).

    Deleting it costs time and nothing else, which is the property that decides
    what may live here: anything a person would miss belongs in their project.
    """
    if _cache is not None:
        return _cache
    return _data_dir() / "cache"


def _data_dir() -> Path:
    """This application's data directory, by each platform's own convention.

    One rule, in `smw_tools.paths`, because a frozen build extracts cart assets
    into this same directory and that has to be the same directory: projects,
    the cache and the assets are one application's state and are found together
    or not at all.
    """
    return data_dir()


@dataclass(frozen=True)
class CustomTilesSaved:
    """What :meth:`Project.save_custom_tiles` did."""

    #: The overlay files written or taken away: the container, the fragment.
    moved: tuple[Path, ...]
    #: The project that builds the cartridge the pages need -- the one saved
    #: to, unless the cartridge had to grow.
    project: Project
    #: The pages the cartridge holds for the container saved.
    pages: tuple[int, ...]
    #: Whether the cartridge grew to hold them.
    grown: bool


@dataclass(frozen=True)
class Project(
    AsmRegionFiles, GraphicsFiles, LevelFiles, MusicFiles, PaletteFiles, WorldMapFiles
):
    """One project folder, and what can be written into it.

    The **folder name is the identity**, not anything stored inside it. A
    ``project.json`` whose name has drifted from its folder -- which is what
    renaming the folder outside the app produces -- would otherwise make every
    path here point at somewhere that no longer exists, and the folder is the
    thing that actually has to be found.
    """

    root: Path

    #: The disassembly's game folder, which the overlay is laid over. Held so a
    #: test can point a project at a fixture tree, and so a build can ask a
    #: project what it was made against.
    base: Path = GAME_DIR

    #: The extracted graphics, music and samples, which the overlay lies over
    #: too. Separate from :attr:`base` because they are separate on disk and are
    #: reached differently by the build -- see :attr:`roots`.
    assets_base: Path = ASSETS_DIR

    #: Which ROM base and target this project's overlay is written against,
    #: recorded in ``project.json``.
    #:
    #: **An overlay is only meaningful against the tree whose paths it is
    #: expressed in.** ``overlay/SMW/levels/105.mwl`` shadows a file that exists
    #: at that path in *this* base; laid over another it would shadow nothing, or
    #: something else, and the build would quietly assemble stock levels. So the
    #: identity is stored rather than assumed, and :meth:`open` refuses a project
    #: whose base this build does not have.
    base_id: str = DEFAULT_BASE
    target_id: str = DEFAULT_TARGET

    #: How large a cartridge this project assembles into -- see
    #: :mod:`smw_tools.rom_sizes`.
    #:
    #: **Unlike the base, this one changes.** An overlay is written in its base's
    #: paths and means nothing laid over another, which is why :attr:`base_id` is
    #: fixed at creation; the size decides only how far the image is padded past
    #: the last thing in it. Every address the overlay's files land at is where
    #: it was, so switching is a rebuild rather than a migration -- see
    #: :meth:`set_rom_size`.
    #:
    #: Which sizes there are to choose from is the **base's** ladder, and the
    #: two do not agree: ``sa1`` has no 512 KB cartridge and ``vanilla`` no 8 MB
    #: one. The default here is the default base's stock, and every other path
    #: resolves it against the base actually in hand.
    rom_size_id: str = STOCK

    @property
    def rom_size(self) -> RomSize:
        """The cartridge size this project builds, as a value rather than a
        name.

        Checked on the way out, because :func:`projects` lists what a
        ``project.json`` records without validating it -- see :attr:`buildable`.
        """
        _check_rom_size(self.base_id, self.rom_size_id, of=self.name)
        return ROM_SIZES[self.rom_size_id]

    @property
    def target(self) -> BuildTarget:
        """The target this project builds, as a value rather than a name.

        Everything that depends on *which release* -- which level containers the
        tree places, which graphics set the assets come from, what the ROM is
        called -- goes through here.
        """
        return rom_base(self.base_id).target(self.target_id)

    @property
    def spec(self) -> str:
        """What this project is built on, in the ``<base>/<target>`` spelling
        the command line uses: ``vanilla/U``.

        The whole identity in one string, which is what a list of projects has
        room to show. It is the **stored** pair rather than a resolved one, so a
        project naming a base this build does not have still says which -- see
        :attr:`buildable`.
        """
        return f"{self.base_id}/{self.target_id}"

    @property
    @_remembered
    def build_state(self) -> dict:
        """What the last build recorded of this project's **cartridge**
        (:data:`BUILD_STATE`), or an empty mapping for a project never built
        or a record that cannot be read.

        Nothing is not an error: a project built before a field existed, or
        not built at all, answers the same way -- with each reader's own
        fallback. This is the record of the cartridge, so a missing entry is
        always "the stock answer", never "unknown". :attr:`features` and
        :attr:`rom_size_built` are the two readers here;
        :func:`shiny_mushroom.build.needs_build` is the third, comparing the
        whole record against what the next build would make.

        Asked once per project write (:func:`_remembered`), because
        :attr:`cartridge_base` is asked of every editable asm region a patch
        gather touches and this is a file read apiece. The record is written
        by a build rather than by a save, so
        :func:`shiny_mushroom.build.build` drops the readings when it lays
        one down.
        """
        try:
            held = json.loads((self.root / OUTPUT_DIR / BUILD_STATE).read_text("utf-8"))
        except (OSError, ValueError):
            return {}
        return held if isinstance(held, dict) else {}

    @property
    def features(self) -> tuple[str, ...]:
        """Which capabilities this project's **cartridge** has beyond the stock
        game, as ids into :data:`smw_tools.features.FEATURES`.

        Its build's own record (:attr:`build_state`): what a cartridge is was
        decided when it was assembled, and a patch turned on since is a claim
        about the next one. A project with no build answers with its base's own
        features, which is what a cartridge assembled from the stock tree has.
        """
        held = self.build_state.get("features")
        if not isinstance(held, list):
            return rom_base(self.base_id).features if self.buildable else ()
        return tuple(
            dict.fromkeys(MERGED_FEATURES.get(one, one) for one in _string_list(held))
        )

    @property
    def rom_size_built(self) -> str:
        """How long this project's **cartridge** is, as a
        :mod:`smw_tools.rom_sizes` id.

        Its build's own record, exactly as :attr:`features` is and read out of
        the same :attr:`build_state`: what a cartridge is was decided when it
        was assembled, and :attr:`rom_size_id` is a claim about the next one.
        A project with no build answers with its base's stock size, which is
        what a cartridge assembled from the stock tree is.
        """
        stock = rom_base(self.base_id).stock_size if self.buildable else STOCK
        size = self.build_state.get("rom_size")
        return size if isinstance(size, str) and size in ROM_SIZES else stock

    @property
    def cartridge_base(self) -> RomBase:
        """This project's base as its **cartridge** is: the declared base with
        :attr:`features` folded in -- see :mod:`smw_tools.features`.

        The one place anything reading or writing this project's tables
        resolves a base, so a feature reaches the addresses, the traced code
        ranges, the RAM map and every table's entry count at once -- and the
        cartridge's **size** with them, since a feature that uses an expansion
        bank where there is one has less room where there is not -- and it is
        the size that build recorded, for the reason :attr:`features` is the
        set that build recorded.
        """
        return applied(rom_base(self.base_id), self.features, self.rom_size_built)

    @property
    def buildable(self) -> bool:
        """Whether this build has the base, target and size this project names.

        False is not corruption: it is a project made by a build that had a base
        this one does not, and the answer is to say so rather than to hide the
        project or to lay its overlay over the default -- see :meth:`open`.
        """
        return (
            self.base_id in BASES
            and self.target_id in BASES[self.base_id].targets
            and self.rom_size_id in BASES[self.base_id].sizes
        )

    @property
    def name(self) -> str:
        return self.root.name

    @property
    def overlay(self) -> Path:
        return self.root / OVERLAY_DIR

    # -- the folder ---------------------------------------------------------

    @classmethod
    def create(
        cls,
        name: str,
        root: Path | None = None,
        base: Path = GAME_DIR,
        assets_base: Path = ASSETS_DIR,
        base_id: str = DEFAULT_BASE,
        target_id: str = DEFAULT_TARGET,
        rom_size_id: str | None = None,
    ) -> Project:
        """Make a new project folder, refusing to overwrite one.

        ``root`` is the directory projects are kept in, defaulting to
        :func:`projects_root`; passing one is how a test avoids writing into a
        real application-data directory.

        ``base_id`` and ``target_id`` are written into ``project.json`` and
        cannot be changed afterwards -- see :attr:`base_id`. ``rom_size_id`` is
        written there too and *can*, through :meth:`set_rom_size`; ``None``
        means the base's own stock size, which is 512 KB for ``vanilla`` and
        1 MB for ``sa1``.

        The folder this makes asks its build for nothing: a project *the
        editor* starts carries the features
        :data:`shiny_mushroom.setup.NEW_PROJECT_FEATURES` names, which is
        that path's decision and not this one's.
        """
        if not valid_name(name):
            raise ProjectError(
                f"{name!r} is not a usable project name: lowercase letters, "
                f"digits, '-' and '_', starting with a letter or digit"
            )
        folder = (root or projects_root()) / name
        if folder.exists():
            raise ProjectError(f"there is already a project called {name!r}")
        rom_size_id = rom_size_id or _stock_size(base_id)
        _check_rom_size(base_id, rom_size_id)
        project = cls(
            root=folder,
            base=base,
            assets_base=assets_base,
            base_id=base_id,
            target_id=target_id,
            rom_size_id=rom_size_id,
        )
        project.overlay.mkdir(parents=True)
        project._write_metadata(
            {
                "created": _now(),
                "modified": _now(),
                "base": base_id,
                "target": target_id,
                "rom_size": rom_size_id,
            }
        )
        return project

    @classmethod
    def open(
        cls,
        folder: Path,
        base: Path = GAME_DIR,
        assets_base: Path = ASSETS_DIR,
    ) -> Project:
        """Open an existing project folder.

        **A project made against a base this build does not have cannot be
        opened.** Falling back to the default would lay its overlay over a tree
        whose paths mean something else: every shadowed file would shadow
        nothing, the build would succeed, and it would quietly assemble stock
        levels. Refusing names the base that is missing instead.
        """
        if not (folder / PROJECT_FILE).is_file():
            raise ProjectError(f"{folder} is not a project folder")
        # Refused rather than read as empty: the file names the base, the
        # patch and feature state and the deleted levels, so an empty reading
        # would open the overlay as a stock `vanilla/U` project -- and the
        # first save would then write that reading back over the real one.
        if problem := _read_metadata(folder)[1]:
            raise ProjectError(
                f"{folder.name}/{PROJECT_FILE} cannot be read ({problem}). "
                f"Fix it or restore it; nothing was opened."
            )
        project = cls(
            root=folder, base=base, assets_base=assets_base
        )._with_stored_ids()
        if project.base_id not in BASES:
            raise ProjectError(
                f"{folder.name!r} was made against the ROM base "
                f"{project.base_id!r}, which this build does not have -- "
                f"expected one of {', '.join(BASES)}"
            )
        if project.target_id not in rom_base(project.base_id).targets:
            raise ProjectError(
                f"{folder.name!r} was made against {project.spec}, and "
                f"{project.base_id} has no target {project.target_id!r}"
            )
        # Refused rather than quietly built at the stock size: the size decides
        # how much room the cartridge has, and assembling a project smaller than
        # it asked for is a build that can fail for a reason nothing named.
        _check_rom_size(project.base_id, project.rom_size_id, of=folder.name)
        return project

    @property
    def stored_ids(self) -> tuple[str, str, str]:
        """The base, target and ROM size ``project.json`` records, unvalidated.

        Absent means a project made before that field was recorded. Every
        project made before the base was was ``vanilla/U``, the only thing the
        editor could build; every one made before the size was was the stock
        cartridge, for the same reason.

        Unvalidated deliberately, and read in one place: :meth:`open` is what
        refuses a base this build does not have, and :func:`projects` is what
        lists one anyway. Both need the same strings first, and a second copy of
        this fallback is a second place for them to disagree.
        """
        stored = self.metadata
        base_id = stored.get("base", DEFAULT_BASE)
        return (
            base_id,
            stored.get("target", DEFAULT_TARGET),
            # Against the base's own ladder, not the module's: a project that
            # predates the field is its base's stock cartridge, and `sa1`'s is
            # a megabyte rather than the shipped 512 KB.
            stored.get("rom_size") or _stock_size(base_id),
        )

    def _with_stored_ids(self) -> Project:
        """This project with the ids its ``project.json`` records applied.

        What :meth:`open` then validates and :func:`projects` deliberately does
        not: both need the same three strings put on the same project first,
        and doing it twice is two places for them to differ.
        """
        base_id, target_id, rom_size_id = self.stored_ids
        return replace(
            self, base_id=base_id, target_id=target_id, rom_size_id=rom_size_id
        )

    def set_rom_size(self, rom_size_id: str) -> Project:
        """Record a different cartridge size, and hand back the project that
        builds it.

        **Nothing in the overlay moves.** Expanding pads the image out past the
        last thing in it and changes three bytes of the header; every address a
        level, a graphics file or a table lands at is where it was. So this is a
        stored preference and a rebuild, not a migration -- and switching back
        assembles exactly what it did before.

        Frozen like the rest of this class, so the caller has to take the
        project handed back. The one already in hand still names the old size,
        which is what makes "set it, then build the old one" impossible to write
        by accident.

        Refused below what a feature the project asks for needs
        (:meth:`features_refuse_size`): shrinking is the one resize that
        takes room away, and the build would only refuse it later, at the
        reservation.
        """
        _check_rom_size(self.base_id, rom_size_id, of=self.name)
        refused = self.features_refuse_size(rom_size_id)
        if refused:
            raise ProjectError(refused)
        self._write_metadata({"modified": _now(), "rom_size": rom_size_id})
        return replace(self, rom_size_id=rom_size_id)

    def size_refusals(self) -> dict[str, str]:
        """:meth:`features_refuse_size` for every size of this project's
        base's ladder, by size id, with the growable banks priced once --
        what the ROM Size menu fills its rows from, since pricing them packs
        every level the project holds."""
        try:
            wanted = self.cartridge_needed()
        except ProjectError:
            wanted = None
        return {
            size_id: self.features_refuse_size(size_id, needed=wanted)
            for size_id in rom_base(self.base_id).sizes
        }

    def features_refuse_size(self, rom_size_id: str, *, needed: str | None = "") -> str:
        """Why a feature this project asks for could not be built into a
        cartridge of ``rom_size_id``, or ``""`` where every one could.

        A feature that reserves an expansion bank names the smallest
        cartridge the bank exists in
        (:attr:`smw_tools.features.Feature.min_rom_size`), and the switch
        grew the cartridge to it on the way on; the way back down is refused
        while the feature is on, with the feature named, rather than left to
        fail the build. What the ROM size menu greys a row out with, and what
        :meth:`set_rom_size` refuses on.

        ``needed`` is :meth:`cartridge_needed`'s answer where the caller has
        it already (:meth:`size_refusals`), ``None`` for one that could not
        be had; left out, it is asked here.
        """
        size = ROM_SIZES[rom_size_id].size
        needing = [
            FEATURES[held]
            for held in self.feature_state
            if held in FEATURES
            and FEATURES[held].needs is not None
            and FEATURES[held].needs.size > size
        ]
        if not needing:
            wanted_id = needed
            if wanted_id == "":
                try:
                    wanted_id = self.cartridge_needed()
                except ProjectError:
                    wanted_id = None
            if wanted_id is None:
                # No size holds the runs, this one no more than any other;
                # the build says why, and resizing is not what fixes it.
                return ""
            wanted = ROM_SIZES[wanted_id]
            if wanted.size <= size:
                return ""
            return (
                f"The growable banks this project reserves -- its graphics, "
                f"music, custom tiles, animations and level streams -- need a "
                f"{wanted.label} cartridge or larger."
            )
        names = ", ".join(one.name for one in needing)
        wanted = max((one.needs for one in needing), key=lambda one: one.size)
        return (
            f"{names} needs a {wanted.label} cartridge or larger. Turn it off "
            f"under Project > Features first."
        )

    # -- the growable banks ---------------------------------------------------

    def custom_tiles_pages(self) -> tuple[int, ...]:
        """The pages this project's custom tiles hold: the held-pages
        fragment the build reads (``GFX/Map16/held-pages.asm``, the overlay's
        copy where it has one), which is what the assembler counts the
        custom tiles' banks from -- or the four always held, where the tree
        has no such file to read."""
        path = self.source(self.base / custom_tiles_tools.HELD_PAGES_FRAGMENT)
        if not path.is_file():
            return custom_tiles_tools.ALWAYS_HELD
        try:
            return custom_tiles_tools.parse_held_pages(path.read_text(encoding="utf-8"))
        except (OSError, custom_tiles_tools.CustomTilesError) as error:
            raise ProjectError(
                f"{custom_tiles_tools.HELD_PAGES_FRAGMENT} cannot be read: {error}"
            ) from error

    def cartridge_needed(
        self,
        *,
        features: Iterable[str] | None = None,
        graphics_banks: int | None = None,
        music_bytes: int | None = None,
        tile_pages: Iterable[int] | None = None,
        animation_banks: int | None = None,
        stream_banks: int | None = None,
    ) -> str:
        """The smallest cartridge every growable run this project's next
        build reserves exists in -- the managed graphics, the music, the
        custom tiles, the level animations and the level streams, each where
        its feature is on -- as a :mod:`smw_tools.rom_sizes` id
        (:func:`smw_tools.growable_banks.rom_size_for`).

        **The one answer to "what cartridge do the reservations need".**
        Each run opens past the one below whether or not that one is
        reserved, so a size worked out from one run alone can leave the runs
        above it past the cartridge's end; everything that sizes or grows
        the cartridge for a run asks this. Every argument is a *what if*,
        and the project's own state answers the rest: ``features`` the
        features switched on (by default :attr:`feature_state`),
        ``graphics_banks`` the graphics count (:attr:`graphics_banks`),
        ``music_bytes`` the imported soundtrack's blobs
        (:meth:`imported_music_bytes`), ``tile_pages`` the custom tiles'
        held pages (:meth:`custom_tiles_pages`), ``animation_banks`` the
        banks the level animations compile to
        (:func:`shiny_mushroom.level_animations.banks_needed`),
        ``stream_banks`` the level streams' banks the managed level banks
        overflow into (:meth:`level_stream_banks`).

        :class:`ProjectError` -- before anything is written, which is the
        point of asking -- where a run would pass the highest bank it may
        reach: a sentence naming the run and what to lower.
        """
        held = self.feature_state if features is None else tuple(features)
        try:
            base = applied(rom_base(self.base_id), held, self.rom_size_id)
        except FeatureError as error:
            raise ProjectError(str(error)) from error
        counts = self.growable_counts(
            base,
            graphics_banks=graphics_banks,
            music_bytes=music_bytes,
            tile_pages=tile_pages,
            animation_banks=animation_banks,
        )
        if (
            stream_banks is None
            and growable_banks.LEVEL_STREAMS_FEATURE in base.features
        ):
            stream_banks = self.level_stream_banks(base)
        try:
            return growable_banks.rom_size_for(base, *counts, stream_banks)
        except growable_banks.GrowableBanksError as error:
            raise ProjectError(str(error)) from error

    def growable_counts(
        self,
        base: RomBase,
        *,
        graphics_banks: int | None = None,
        music_bytes: int | None = None,
        tile_pages: Iterable[int] | None = None,
        animation_banks: int | None = None,
    ) -> tuple[int | None, int | None, tuple[int, ...] | None, int | None]:
        """What the four growable runs below the level streams' take on
        ``base``, in the order :func:`smw_tools.growable_banks.layout` reads
        them -- the graphics count, the music banks, the custom tiles' held
        pages, the animations' banks -- each argument a *what if* and the
        project's own state the rest, as :meth:`cartridge_needed` reads them.
        Where the level streams' banks open follows from these."""
        # Each run's own reading only where its feature is on: a count the
        # build would not hand over is a file not worth reading.
        if graphics_banks is None:
            graphics_banks = self.graphics_banks
        if music_bytes is None and growable_banks.MUSIC_FEATURE in base.features:
            music_bytes = self.imported_music_bytes()
        music_banks = music_tools.banks_needed(music_bytes) if music_bytes else None
        if tile_pages is None and growable_banks.CUSTOM_TILES_FEATURE in base.features:
            tile_pages = self.custom_tiles_pages()
        if (
            animation_banks is None
            and growable_banks.ANIMATIONS_FEATURE in base.features
        ):
            animation_banks = self.level_animation_banks()
        pages = None if tile_pages is None else tuple(tile_pages)
        return graphics_banks, music_banks, pages, animation_banks

    @_remembered
    def level_animation_banks(self) -> int:
        """How many banks the level animations compile to
        (:func:`shiny_mushroom.level_animations.banks_needed`): every
        level's container and the project file read and compiled, so
        remembered per write."""
        from shiny_mushroom import level_animations

        return level_animations.banks_needed(self)

    def grown_for(
        self,
        *,
        features: Iterable[str] | None = None,
        graphics_banks: int | None = None,
        music_bytes: int | None = None,
        tile_pages: Iterable[int] | None = None,
        animation_banks: int | None = None,
        stream_banks: int | None = None,
    ) -> Project:
        """This project at the cartridge :meth:`cartridge_needed` names for
        the same *what if*, and the project that builds it -- itself where
        its cartridge is already that large, since the cartridge is never
        shrunk. :class:`ProjectError` as there, with nothing written."""
        wanted = self.cartridge_needed(
            features=features,
            graphics_banks=graphics_banks,
            music_bytes=music_bytes,
            tile_pages=tile_pages,
            animation_banks=animation_banks,
            stream_banks=stream_banks,
        )
        if ROM_SIZES[self.rom_size_id].size >= ROM_SIZES[wanted].size:
            return self
        return self.set_rom_size(wanted)

    @property
    @_remembered
    def metadata(self) -> dict:
        """What ``project.json`` says, or an empty mapping if it cannot be read.

        Tolerant here so that :func:`projects` can still list a project whose
        file is broken -- it is :meth:`open` that refuses one, naming the
        reason, and :meth:`_write_metadata` that refuses to write over it. A
        file written by a newer build still parses, so it still opens; a key
        this build does not know survives the merge-on-write below.
        """
        return _read_metadata(self.root)[0]

    def mark_modified(self) -> None:
        """Stamp ``modified``: the project's work has changed on disk. What
        every write into the overlay ends with, this class's own and a
        module's beside it (:mod:`shiny_mushroom.project_code`,
        :mod:`shiny_mushroom.project_sprites`)."""
        self._write_metadata({"modified": _now()})

    def _write_metadata(self, extra: dict) -> None:
        # Read afresh rather than from the remembered copy: a file that stopped
        # parsing while the project was open must not be replaced by a merge
        # over an empty reading, which would drop everything it held.
        held, problem = _read_metadata(self.root)
        if problem:
            raise ProjectError(
                f"{self.name}/{PROJECT_FILE} cannot be read ({problem}), so it "
                f"was not written over; nothing was saved to it."
            )
        # The folder's name last, over whatever the file claimed: the folder is
        # the identity, and a stored name that has drifted from it is stale
        # rather than authoritative.
        merged = {**held, **extra, "name": self.name}
        _write_atomic(self.root / PROJECT_FILE, json.dumps(merged, indent=2) + "\n")

    # -- what is in the overlay ---------------------------------------------

    @property
    def roots(self) -> dict[str, Path]:
        """The base trees the overlay lies over, by the name it files them under.

        Two, and they are not alike: the source tree is ``incbin``\\ ed by paths
        that exist inside it, while the assets are reached through asar's include
        search path from outside it. The overlay keeps them apart by name for
        exactly that reason -- ``overlay/SMW/levels/105.mwl`` and
        ``overlay/assets/GFX/SMW_U/x.lz2`` are unambiguous, where one flat mirror
        of both would not be.
        """
        return {self.base.name: self.base, ASSETS_NAME: self.assets_base}

    def overlaid(self, path: Path) -> Path:
        """Where a file of a base tree lives in this project's overlay.

        Raises :class:`ProjectError` for a path in neither, which is a caller
        asking about a file this project has no opinion on rather than a
        condition worth silently inventing an answer for.
        """
        for name, root in self.roots.items():
            if path.is_relative_to(root):
                return self.overlay / name / path.relative_to(root)
        raise ProjectError(f"{path} is not in anything this project lies over")

    def source(self, path: Path) -> Path:
        """The file the build would read for ``path``: the overlay's copy if
        there is one, and the base tree's otherwise.

        The whole of what "laid over" means, in one function. Everything that
        reads a level -- the editor opening one, a build assembling one -- goes
        through here, so a project is never half applied.
        """
        overlaid = self.overlaid(path)
        return overlaid if overlaid.is_file() else path

    def _shadow_or_revert(
        self, relative: Path, content: str | bytes, stock: str | bytes
    ) -> Path | None:
        """Lay ``content`` over the base tree's ``relative``, or take the
        overlay's copy away where it says exactly what ``stock`` says, and
        answer the file that moved -- ``None`` for content already stock with
        no copy to take away.

        **The overlay holds only what differs.** A file edited back to the
        disassembly's own is a file *removed*, exactly as
        :meth:`revert_level` removes a container, so a project put back
        reverts to nothing rather than to a copy of stock. Metadata is the
        caller's, so a save of several parts stamps once.

        Bytes are refused off-size, :meth:`_save_plain`'s check for
        :meth:`_save_plain`'s reason: what is written this way is a
        fixed-size ``incbin``, and a same-size copy cannot move a byte of
        the ROM map. Text has no such rule -- what it lays over is asm.
        """
        destination = self.overlaid(self.base / relative)
        if content == stock:
            if not destination.is_file():
                return None
            destination.unlink()
            return destination
        if isinstance(content, bytes) and len(content) != len(stock):
            raise ProjectError(
                f"{relative} is {len(stock):#x} bytes, not {len(content):#x}"
            )
        destination.parent.mkdir(parents=True, exist_ok=True)
        _write_atomic(destination, content)
        return destination

    @property
    def changed(self) -> list[Path]:
        """Every file this project has changed, relative to the **overlay root**
        -- so each one carries the name of the tree it belongs to.

        The overlay *is* the diff, so this is a directory walk rather than a
        comparison -- what is in it is what has been edited. The one thing
        the walk leaves out is a tile editor's palette sidecar
        (:func:`is_sidecar`): under :data:`RAW_NAME` only a registry key is a
        build input, and the sidecar is put there for another program to
        read. This is the walk every reading of the overlay shares -- the
        build's fingerprint, the Source Files rows, the stamps the window
        watches -- so it is excluded here and nowhere else.
        """
        if not self.overlay.is_dir():
            return []
        return sorted(
            relative
            for found in self.overlay.rglob("*")
            if found.is_file()
            and not is_sidecar(relative := found.relative_to(self.overlay))
        )

    def shadowed(self, relative: Path) -> Path | None:
        """The base-tree file one overlay entry stands in for, by its
        :attr:`changed` spelling -- and ``None`` for an entry that stands in
        for nothing.

        The inverse of :meth:`overlaid`, and the one question that catches a
        typo'd overlay path: such a file is copied into the merged tree, asar
        never reads it, and the build succeeds having quietly assembled stock.
        ``None`` for :data:`RAW_NAME` too, which shadows nothing by design --
        see :meth:`raw_edits`, which is that side's own question.
        """
        name, *rest = relative.parts
        root = self.roots.get(name)
        if root is None or not rest:
            return None
        found = root.joinpath(*rest)
        return found if found.is_file() else None

    def in_game_folder(self, relative: Path) -> Path | None:
        """The game folder's own spelling of one overlay entry, by its
        :attr:`changed` spelling -- and ``None`` for an entry that is not
        under the game folder at all.

        **The one step between the two ways a file is named here**, and the
        reason it is a method rather than a slice repeated wherever it is
        wanted. The overlay is rooted above the trees it lies over
        (:attr:`roots`), so everything read off it -- :attr:`changed`, the
        Source Files rows, the stamps the window watches -- names a file
        ``SMW/levels/...``; every registry the editor asks *about* a file
        names it as the game folder does, with no tree in front: an asm
        region's files, the palettes, the Map16 set, the level containers.
        Both are a :class:`Path`, so asking one with the other's spelling
        raises nothing and quietly matches nothing, which is a defect that
        can only be found by noticing the answer is wrong.
        """
        name, *rest = relative.parts
        return Path(*rest) if name == self.base.name and rest else None

    def materialize_source(self, path: Path) -> Path:
        """Copy one of the base trees' files into the overlay, to be edited by
        hand, and say where it landed.

        Either spelling. An **absolute** path in one of :attr:`roots` is what a
        caller browsing the disassembly has, and :meth:`overlaid` resolves the
        tree from it; a **relative** one is read as the overlay's own spelling
        -- ``SMW/Banks/Bank06.asm`` -- which is what :attr:`changed`,
        :meth:`shadowed` and :meth:`revert_source` speak and what a row already
        carries. The tree's name is what makes the relative form unambiguous:
        the same path can exist in the game folder and in the assets, so a bare
        ``Banks/Bank06.asm`` is refused rather than guessed at.

        A file the overlay already holds is handed back untouched:
        materializing is how hand editing *starts*, so doing it twice must not
        throw away the first edit.

        The copy keeps the base's mtime (:func:`shutil.copy2`), so a
        materialized file that has not been edited yet stays quiet in every
        stat-keyed reading of the overlay.
        """
        found = path if path.is_absolute() else self.shadowed(path)
        if found is None or not found.is_file():
            raise ProjectError(f"{path} is not a file this project can lay over")
        destination = self.overlaid(found)
        # `is_relative_to` is lexical, so a path climbing out of a tree with
        # `..` satisfies it and lands the copy outside the overlay. This writes
        # a file, so where it writes is checked rather than assumed.
        if not destination.resolve().is_relative_to(self.overlay.resolve()):
            raise ProjectError(f"{path} is not inside this project's overlay")
        if destination.is_file():
            return destination
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(found, destination)
        self.mark_modified()
        return destination

    def revert_source(self, relative: Path) -> Path | None:
        """Take one overlay entry back out, by its :attr:`changed` spelling.

        Deleting the file is the revert, exactly as it is for a level. The
        overlay spelling rather than a base path, because this has to be able
        to remove an entry that shadows nothing -- a stray is precisely what
        somebody most needs to delete, and it has no base file to name it by.

        A path that climbs out of the overlay is refused rather than followed:
        this deletes, and the caller's spelling is the only thing bounding what
        it deletes.
        """
        held = self.overlay / relative
        if not held.resolve().is_relative_to(self.overlay.resolve()):
            raise ProjectError(f"{relative} is not inside this project's overlay")
        if not held.is_file():
            return None
        held.unlink()
        self.mark_modified()
        return held

    def _sync_fragments(self, wanted: Mapping[Path, str | None]) -> list[Path]:
        """Bring each generated fragment to ``wanted``'s text -- ``None`` is
        the disassembly's stock copy, so the overlay's comes out -- and say
        which files moved."""
        moved: list[Path] = []
        for relative, text in wanted.items():
            path = self.overlaid(self.base / relative)
            if text is None:
                if path.is_file():
                    path.unlink()
                    moved.append(path)
                continue
            try:
                found = path.read_text(encoding="utf-8")
            except OSError:
                found = None
            if found != text:
                path.parent.mkdir(parents=True, exist_ok=True)
                _write_atomic(path, text)
                moved.append(path)
        return moved

    # -- plain fixed-size incbins ---------------------------------------------

    def _plain(self, relative: Path, size: int) -> bytes:
        """A fixed-size plain binary the build would read, exactly ``size``.

        Through :meth:`source`, so an edited project reopens as the edit --
        the same rule :meth:`level_streams` states for a level.
        """
        found = self.source(self.base / relative).read_bytes()
        if len(found) != size:
            raise ProjectError(f"{relative} is {len(found):#x} bytes, not {size:#x}")
        return found

    def _save_plain(self, relative: Path, data: bytes, size: int) -> Path:
        """Write one fixed-size plain binary into the overlay.

        The exact-size check **is** the room check: the file is a fixed-size
        ``incbin``, so a same-size copy cannot move a byte of the ROM map and
        an off-size one is refused before anything is written -- which is why
        this needs none of :meth:`save_raw`'s rollback. Metadata is the
        caller's, so a save of several parts stamps once.
        """
        if len(data) != size:
            raise ProjectError(f"{relative} is {size:#x} bytes, not {len(data):#x}")
        destination = self.overlaid(self.base / relative)
        destination.parent.mkdir(parents=True, exist_ok=True)
        _write_atomic(destination, data)
        return destination

    # -- the Map16 tables -----------------------------------------------------

    def map16_tables(self) -> map16.Map16Tables:
        """Every Map16 table the build would include, held for editing --
        this project's copy of a file where it has saved one, the
        disassembly's otherwise, and the castle file this target's build
        includes. See :mod:`shiny_mushroom.map16`.
        """
        return map16.Map16Tables.load(
            self.base,
            self.overlay / self.base.name,
            castle=map16.castle_file(self.target.romid),
        )

    def save_map16(self, tables: map16.Map16Tables) -> list[Path]:
        """Write the held tables into the overlay, and say which files moved.

        Each table is a fixed-size plain ``incbin``, so :meth:`_save_plain`'s
        exact-size check is the whole room check, exactly as it is for a
        palette file. A file equal to the disassembly's leaves no copy -- it
        is taken out of the overlay instead, so the overlay stays the diff --
        and a file the overlay already holds as saved is left alone.
        """
        touched: list[Path] = []
        for name in map16.FILES:
            relative = map16.DIRECTORY / f"{name}.bin"
            held = self.overlaid(self.base / relative)
            stock = (self.base / relative).read_bytes()
            data = tables.file(name)
            if data == stock:
                if held.is_file():
                    held.unlink()
                    touched.append(held)
                continue
            if held.is_file() and held.read_bytes() == data:
                continue
            touched.append(self._save_plain(relative, data, len(stock)))
        tables.mark_saved()
        if touched:
            self.mark_modified()
        return touched

    def revert_map16(self) -> list[Path]:
        """Put every Map16 table back to the disassembly's, and say what was
        removed. Deleting the files is the revert."""
        gone = [held for held in self._map16_overlays() if held.is_file()]
        for held in gone:
            held.unlink()
        if gone:
            self.mark_modified()
        return gone

    def _map16_overlays(self) -> list[Path]:
        return [
            self.overlaid(self.base / map16.DIRECTORY / f"{name}.bin")
            for name in map16.FILES
        ]

    @property
    @_remembered
    def map16_edited(self) -> bool:
        """Whether this project has saved Map16 tables of its own -- a `stat`
        per file of the set, so remembered (:func:`_remembered`)."""
        return any(held.is_file() for held in self._map16_overlays())

    # -- the custom tiles -----------------------------------------------------

    def custom_tiles(self) -> bytes:
        """The custom tiles' container the build would include -- this
        project's copy where it has saved one, the disassembly's otherwise.
        See :mod:`shiny_mushroom.custom_tiles`."""
        return self.source(self.base / custom_tiles_model.CONTAINER).read_bytes()

    def save_custom_tiles(self, container: bytes) -> CustomTilesSaved:
        """Write the held container into the overlay, the held-pages fragment
        after it, and the cartridge grown to hold the pages -- and say what
        moved.

        **The container is the one source of truth**; which pages the
        cartridge holds is derived from it (:func:`smw_tools.custom_tiles.held_pages`)
        and written as ``GFX/Map16/held-pages.asm`` on every save that
        changes it (:meth:`sync_custom_tiles_fragment`), the way the
        graphics fragments follow their files. The pages are priced before
        anything is written: a set no cartridge holds is :class:`ProjectError`
        with the sentence :meth:`cartridge_needed` gives, and a set that
        needs a larger one grows the cartridge, the project handed back being
        the one that builds it. Any failure after the first write puts every
        path back.

        The container is a fixed-size plain ``incbin``, so :meth:`_save_plain`'s
        exact-size check is the whole room check for the file. A container
        equal to the disassembly's leaves no copy -- it is taken out of the
        overlay, so the overlay stays the diff.
        """
        custom_tiles_model.check(container)
        pages = custom_tiles_tools.held_pages(container)
        self.cartridge_needed(tile_pages=pages)
        relative = custom_tiles_model.CONTAINER
        held = self.overlaid(self.base / relative)
        fragment = self.overlaid(self.base / custom_tiles_tools.HELD_PAGES_FRAGMENT)
        before = _capture([held, fragment, self.root / PROJECT_FILE])
        stock = (self.base / relative).read_bytes()
        moved: list[Path] = []
        try:
            if container == stock:
                if held.is_file():
                    held.unlink()
                    moved.append(held)
            elif before[held] != container:
                moved.append(self._save_plain(relative, container, len(stock)))
            moved += self.sync_custom_tiles_fragment(pages)
            project = self.grown_for(tile_pages=pages)
        except BaseException:
            _restore(before)
            raise
        if moved or project is not self:
            project.mark_modified()
        return CustomTilesSaved(tuple(moved), project, pages, project is not self)

    def sync_custom_tiles_fragment(
        self, pages: Iterable[int] | None = None
    ) -> list[Path]:
        """Bring ``GFX/Map16/held-pages.asm`` in step with the pages the
        container holds -- ``pages`` where the caller has them -- and say
        which file moved. A fragment naming what the disassembly's copy
        names, the four always held, has no overlay copy."""
        if pages is None:
            path = self.source(self.base / custom_tiles_model.CONTAINER)
            if not path.is_file():
                return []
            pages = custom_tiles_tools.held_pages(path.read_bytes())
        pages = tuple(pages)
        text = (
            None
            if pages == custom_tiles_tools.ALWAYS_HELD
            else custom_tiles_tools.held_pages_fragment(pages)
        )
        return self._sync_fragments(
            {Path(custom_tiles_tools.HELD_PAGES_FRAGMENT): text}
        )

    def revert_custom_tiles(self) -> Path | None:
        """Put the container back to the disassembly's, and say what was
        removed. Deleting the file is the revert, and the held-pages fragment
        goes with it: the disassembly's container holds the four always held.
        The cartridge keeps its size -- it is never shrunk."""
        held = self.overlaid(self.base / custom_tiles_model.CONTAINER)
        if not held.is_file():
            return None
        held.unlink()
        self.sync_custom_tiles_fragment(custom_tiles_tools.ALWAYS_HELD)
        self.mark_modified()
        return held

    @property
    @_remembered
    def custom_tiles_edited(self) -> bool:
        """Whether this project has saved a container of its own -- one
        `stat`, so remembered (:func:`_remembered`)."""
        return self.overlaid(self.base / custom_tiles_model.CONTAINER).is_file()

    @property
    def patches_dir(self) -> Path:
        """Where this project keeps its asm patches -- beside the overlay,
        not in it. The overlay is the diff against the disassembly, copied
        verbatim into the build tree; a patch is project metadata the build
        *compiles* into the tree, the way the raw resources are.
        """
        return self.root / PATCHES_DIR

    @property
    def patch_state(self) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """The patch manifest: ``(order, enabled)``, unvalidated and tolerant.

        ``order`` is the stable apply-and-display order; ``enabled`` the
        subset that is on, an unordered set held as a list. Tolerant the way
        every metadata reader here is -- a hand-edited file must not stop a
        project from opening -- and unvalidated deliberately:
        :func:`shiny_mushroom.patches.user_patches` is what reconciles the
        names against the files that actually exist.
        """
        held = self.metadata.get("patches", {})
        if not isinstance(held, dict):
            return ((), ())
        return _string_list(held.get("order")), _string_list(held.get("enabled"))

    def set_patch_state(self, order: Iterable[str], enabled: Iterable[str]) -> None:
        """Record the patch manifest."""
        self._write_metadata(
            {
                "patches": {"order": list(order), "enabled": list(enabled)},
                "modified": _now(),
            }
        )

    @property
    def feature_state(self) -> tuple[str, ...]:
        """The features this project has **asked for**, as ids into
        :data:`smw_tools.features.FEATURES`.

        Not :attr:`features`, which is what the cartridge on disk *has*: this
        is a switch someone threw, and it reaches the cartridge at the next
        build. The two part company for exactly as long as a build is owed,
        which is the same gap a toggled patch opens.

        Only a feature the disassembly carries behind a define can be here --
        one the base is built with, or one a patch writes in, arrives whole
        and has no switch (:attr:`smw_tools.features.Feature.switchable`).
        Tolerant and unvalidated like every metadata reader here; what an id
        *means* is checked by :mod:`shiny_mushroom.features`, which is what
        turns one on.
        """
        held = self.metadata.get("features", {})
        if not isinstance(held, dict):
            return ()
        return tuple(
            dict.fromkeys(
                MERGED_FEATURES.get(one, one)
                for one in _string_list(held.get("enabled"))
            )
        )

    def set_feature_state(self, ids: Iterable[str]) -> None:
        """Record which features this project asks its build for."""
        self._write_metadata(
            {
                "features": {"enabled": list(dict.fromkeys(ids))},
                "modified": _now(),
            }
        )

    @property
    def build_needed(self) -> tuple[str, ...]:
        """The parts whose edits outgrew the slots an in-place patch can
        fill -- names for a status line, empty when everything previews.

        A saved part always *builds* correctly -- asar re-places what grew,
        and the ROM map's placement guard refuses a collision loudly -- but a test
        run patches the open cartridge in place, so a part past its slot
        shows the cartridge's own bytes until the project is rebuilt and the
        built image reopened. Recomputed by whoever gathers the patches, and
        persisted so the reading survives the session.
        """
        return _string_list(self.metadata.get("needs_build"))

    def note_build_needed(self, parts: Iterable[str]) -> None:
        """Record which parts need a build to preview: the whole reading, so
        an empty one clears it."""
        kept = tuple(dict.fromkeys(str(part) for part in parts))
        if kept == self.build_needed:
            return
        self._write_metadata({"needs_build": list(kept), "modified": _now()})


def projects(root: Path | None = None) -> list[Project]:
    """Every project in the projects directory, by name.

    **Each carries the base, target and size it actually records**, read out of its
    own ``project.json`` rather than left at the default. A listing that showed
    every project as ``vanilla/U`` would be wrong about exactly the thing a
    listing is for, and a caller that opened one from here would build it
    against the wrong tree.

    Unlike :meth:`Project.open`, a base this build does not have is **not**
    refused here: a list is a description, and a project that cannot be opened
    is still one that exists and is worth saying so about. :attr:`buildable` is
    the question, and the refusal stays where opening happens.
    """
    folder = root or projects_root()
    if not folder.is_dir():
        return []
    return [
        Project(root=entry)._with_stored_ids()
        for entry in sorted(folder.iterdir())
        if (entry / PROJECT_FILE).is_file()
    ]


def unused_name(root: Path | None = None, base: str = DEFAULT_NAME) -> str:
    """A project name nothing is using yet: ``new-shiny``, then ``new-shiny-2``."""
    folder = root or projects_root()
    return numbered_unique(base, lambda name: (folder / name).exists())


#: How many numbered variants :func:`numbered_unique` tries. Far past what
#: anyone reaches by hand, and a bound rather than a policy: the alternative is
#: a loop with no end.
NUMBERED_LIMIT = 1000


def numbered_unique(base: str, taken: Callable[[str], bool]) -> str:
    """``base``, or the first free ``base-2``, ``base-3``, ... .

    The rule project names and patch ids share, because they are the same rule:
    a filename on every platform (:data:`NAME_PATTERN`), made unique against
    what is already there so adding never overwrites. ``base`` is trimmed to 60
    characters before a suffix goes on it, which is what keeps the answer inside
    the 64 the pattern allows.

    **Exhaustion raises**, naming the base -- a thousand names all taken is a
    real condition and deserves to be said. A caller with an exception of its
    own translates it; running off the end of a generator is not a report.
    """
    if not taken(base):
        return base
    for n in range(2, NUMBERED_LIMIT):
        candidate = f"{base[:60]}-{n}"
        if not taken(candidate):
            return candidate
    raise ProjectError(f"a thousand names beginning {base!r} are already taken")
