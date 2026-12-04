"""Which tests a set of changed files reaches: the rules of ``pytest --changed``
(the root ``conftest.py``), and the import graph they are decided over.

**The import graph is read from source, never run.** A module name resolves
under the import roots it is given, in their order; a name that resolves under
none is the standard library or a third-party package and is no dependency.
At each part the first root holding a package or a module wins; failing both,
a folder without ``__init__.py`` is a namespace package over every root that
has one (``tests`` spans ``smw/tests`` and ``editor/tests``). A name whose first
part is under the roots but which resolves to no file is an edge the graph
cannot draw, and runs everything (:func:`unresolved`). Every ``import`` and ``from
... import`` counts, at any depth (inside a function too), relative ones
included, and so does each name of a module-level ``pytest_plugins``.
``import a.b.c`` depends on ``a/__init__.py``, ``a/b/__init__.py`` and
``a/b/c.py``; ``from a.b import c`` on ``a.b``, and on ``c`` when ``c`` is a
module of its own. A string constant that is a dotted module name under the
roots (``"shiny_mushroom.emu.worker"``, a module a process is started on or a
probe imports by name) counts as importing the longest module it names.

The tree is usually on a mounted Windows drive, so each file is parsed once and
each folder listed once: nothing asks the filesystem the same question twice.

**A changed file is under the first rule that covers it** (:func:`plan`):

1. one of :data:`RUN_ALL`, or any ``conftest.py``, runs everything;
2. one under :data:`SHARED` runs everything: the disassembly and its
   assembler are read through ``smw_tools``, and the emulator core is built
   from its patches and pin, for more tests than any mark lists;
3. a Python file under an import root is matched against each test's closure,
   and a non-Python one as its package's ``__init__.py``;
4. one under a path a test ``watches`` keeps that test;
5. one :func:`ignored` selects nothing;
6. any other file runs everything.

A test's closure (:func:`kept`) is its module's, the ``conftest.py`` files'
above it, and the Python files it watches. **The invariant the rules rely on**:
a file outside every closure is read only by tests that watch it, or its change
runs everything. Rule 4 and rule 5 select fewer tests than everything, so a test
that reads an ignored or a watched path must watch it too;
``smw/tests/test_affected.py`` holds the test sources to that.
"""

from __future__ import annotations

import ast
import os
import re
import shutil
import subprocess
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

INIT = "__init__.py"

#: The import roots, repository-relative, in the order a name resolves: the
#: two packages' parents, the test folders pytest puts on ``sys.path``, and the
#: two script folders tests put there themselves.
IMPORT_ROOTS = (
    "smw",
    "editor",
    "smw/tests",
    "editor/tests",
    "editor/tests/window",
    "editor/tools",
    "packaging",
)
#: A change to any of these runs everything, as does any ``conftest.py``.
RUN_ALL = frozenset({"pyproject.toml", "uv.lock", ".envrc", ".python-version"})
#: Paths a change under which runs everything, whatever watches them, and why:
#: what reads them is more tests than any mark lists.
SHARED = {
    **dict.fromkeys(
        (
            "smw/src",
            "smw/vendor",
            "smw/asar",
            "smw/asar.exe",
            "smw/asar-macos",
            "smw/asar-licenses",
        ),
        "smw_tools reads it for more tests than any mark lists",
    ),
    # The vendored core is built from these into the gitignored mesen-cores/,
    # and every test that boots one depends on what they build.
    **dict.fromkeys(
        (
            "packaging/mesen-patches",
            "packaging/mesen-pin.json",
            "packaging/build_mesen_core.py",
        ),
        "the emulator core every booting test runs is built from it",
    ),
}
#: Folders whose files select nothing of themselves.
IGNORED = ("docs/", "tmp/", ".claude/", ".run/", "screenshots/")
#: Files that select nothing of themselves, besides the root's ``*.md``.
IGNORED_FILES = frozenset(
    {
        "LICENSE",
        "release.sh",
        ".gitignore",
        ".gitattributes",
        ".editorconfig",
        "CLAUDE.local.md.example",
        "editor/README.md",
    }
)
_DOTTED = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+")


class Imports:
    """The import graph of the files under ``roots``.

    ``gone`` names files that count as present though they are missing (the
    files a change deleted), so what imported them still reaches them; each
    imports nothing.
    """

    def __init__(self, roots: Iterable[Path], *, gone: Iterable[Path] = ()) -> None:
        self._roots = tuple(Path(root) for root in roots)
        self._gone = frozenset(Path(path) for path in gone)
        self._listings: dict[Path, dict[str, bool]] = {}
        self._direct: dict[Path, frozenset[Path]] = {}
        self._unresolved: dict[Path, list[str]] = {}

    def is_file(self, path: Path) -> bool:
        if path in self._gone:
            return True
        return self._listing(path.parent).get(path.name) is False

    def closure(self, *paths: Path) -> frozenset[Path]:
        """``paths`` and every file they import, transitively."""
        seen = set(paths)
        stack = list(paths)
        while stack:
            for found in self.direct(stack.pop()):
                if found not in seen:
                    seen.add(found)
                    stack.append(found)
        return frozenset(seen)

    def direct(self, path: Path) -> frozenset[Path]:
        """The files ``path`` itself imports."""
        if path not in self._direct:
            self._direct[path] = self._read(path)
        return self._direct[path]

    def package(self, path: Path) -> Path | None:
        """The ``__init__.py`` of the innermost package holding ``path``, or
        ``None`` when no folder between it and its import root is one."""
        root = next((r for r in self._roots if path.is_relative_to(r)), None)
        if root is None:
            return None
        folder = path.parent
        while folder != root and folder.is_relative_to(root):
            if self.is_file(folder / INIT):
                return folder / INIT
            folder = folder.parent
        return None

    def _listing(self, folder: Path) -> dict[str, bool]:
        """``folder``'s entries, each with whether it is a folder."""
        if folder not in self._listings:
            try:
                with os.scandir(folder) as entries:
                    listing = {entry.name: entry.is_dir() for entry in entries}
            except (FileNotFoundError, NotADirectoryError):
                listing = {}
            self._listings[folder] = listing
        return self._listings[folder]

    def _is_package(self, folder: Path) -> bool:
        return self.is_file(folder / INIT)

    def _is_dir(self, path: Path) -> bool:
        return self._listing(path.parent).get(path.name) is True

    @property
    def unresolved(self) -> dict[Path, list[str]]:
        """Per file read so far, the imports that name something under the
        roots that resolves to no file there: an edge the graph cannot draw."""
        return {path: names for path, names in self._unresolved.items() if names}

    def _read(self, path: Path) -> frozenset[Path]:
        if (
            path in self._gone
            and self._listing(path.parent).get(path.name) is not False
        ):
            return frozenset()
        try:
            tree = ast.parse(path.read_bytes(), filename=str(path))
        except (SyntaxError, ValueError):
            # Half-saved by an editor, or not Python at all: what it imports
            # cannot be read, and the change to it is matched as itself.
            return frozenset()
        found: set[Path] = set()
        missed = self._unresolved.setdefault(path, [])
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    found.update(self._imported(alias.name, missed))
            elif isinstance(node, ast.ImportFrom):
                found.update(self._from(path, node, missed))
            elif (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and _DOTTED.fullmatch(node.value)
            ):
                found.update(self._named(node.value.split(".")))
        for name in _plugins(tree):
            found.update(self._imported(name, missed))
        found.discard(path)
        return frozenset(found)

    def _imported(self, name: str, missed: list[str]) -> list[Path]:
        """The files ``import <name>`` runs; a name whose first part is under
        the roots but which does not resolve whole goes in ``missed``."""
        resolved = self._resolve(self._roots, name.split("."))
        if resolved.started and not resolved.complete:
            missed.append(name)
        return resolved.files

    def _named(self, parts: list[str]) -> list[Path]:
        """The files of the longest module ``parts`` names whole, if any: a
        string may go on past the module to an attribute of it."""
        for end in range(len(parts), 1, -1):
            resolved = self._resolve(self._roots, parts[:end])
            if resolved.complete:
                return resolved.files
        return []

    def _from(self, path: Path, node: ast.ImportFrom, missed: list[str]) -> set[Path]:
        parts = node.module.split(".") if node.module else []
        if node.level:
            base = path.parent
            for _ in range(node.level - 1):
                base = base.parent
            resolved = self._resolve((base,), parts)
            if self._is_package(base):
                resolved.files.insert(0, base / INIT)
            if not resolved.complete:
                missed.append("." * node.level + ".".join(parts))
        else:
            resolved = self._resolve(self._roots, parts)
            if resolved.started and not resolved.complete:
                missed.append(".".join(parts))
        found = set(resolved.files)
        # ``from package import name``: ``name`` may be a module of its own.
        if resolved.complete and resolved.folders:
            for alias in node.names:
                if alias.name != "*":
                    found.update(self._resolve(resolved.folders, [alias.name]).files)
        return found

    def _resolve(self, bases: Sequence[Path], parts: list[str]) -> _Resolved:
        """``parts`` resolved as Python does over the search path ``bases``:
        at each part the first base holding a package (``__init__.py``) or a
        module wins; failing both, every base holding a folder of that name
        contributes to a namespace package, which runs no file."""
        files: list[Path] = []
        folders: tuple[Path, ...] = tuple(bases)
        for index, part in enumerate(parts):
            last = index == len(parts) - 1
            regular = None
            for base in folders:
                if self._is_package(base / part):
                    regular = base / part
                    break
                if self.is_file(base / f"{part}.py"):
                    regular = base / f"{part}.py"
                    break
            if regular is not None and regular.suffix == ".py":
                if not last:
                    return _Resolved(files, False, bool(files) or index > 0)
                files.append(regular)
                return _Resolved(files, True, True, ())
            if regular is not None:
                files.append(regular / INIT)
                folders = (regular,)
                continue
            portions = tuple(
                base / part for base in folders if self._is_dir(base / part)
            )
            if not portions:
                return _Resolved(files, False, index > 0)
            folders = portions
        return _Resolved(files, True, bool(parts), folders)


@dataclass
class _Resolved:
    """What a dotted name resolved to: the files importing it runs, whether
    every part resolved, whether the first did (so the name is the
    repository's, not the standard library's), and, when it names a package,
    the folders a ``from`` import looks for a submodule in."""

    files: list[Path]
    complete: bool
    started: bool
    folders: tuple[Path, ...] = ()


def _plugins(tree: ast.Module) -> list[str]:
    """The names a module-level ``pytest_plugins`` assigns."""
    names: list[str] = []
    for node in tree.body:
        if not (
            isinstance(node, ast.Assign)
            and any(
                isinstance(t, ast.Name) and t.id == "pytest_plugins"
                for t in node.targets
            )
        ):
            continue
        value = node.value
        items = value.elts if isinstance(value, ast.Tuple | ast.List) else [value]
        names += [
            item.value
            for item in items
            if isinstance(item, ast.Constant) and isinstance(item.value, str)
        ]
    return names


# -- what changed ------------------------------------------------------------


def changed_files(root: Path, rev: str) -> list[str]:
    """The repository-relative paths that differ from ``rev`` in the working
    tree, both names of a rename, and the untracked ones, sorted.

    Raises :class:`ValueError` naming git's complaint when ``rev`` is not a
    revision git can compare with."""
    diff = _git(root, "diff", "--name-only", "--no-renames", "-z", rev, "--")
    if diff.returncode:
        raise ValueError(f"git cannot compare with {rev!r}: {diff.stderr.strip()}")
    untracked = _git(root, "ls-files", "--others", "--exclude-standard", "-z")
    if untracked.returncode:
        raise ValueError(f"git ls-files: {untracked.stderr.strip()}")
    names = (diff.stdout + untracked.stdout).split("\0")
    return sorted({name for name in names if name})


@cache
def _git_program() -> str:
    # On WSL the checkout belongs to Windows git; a Linux git beside it would
    # see every file as modified (line endings, file modes).
    return "git.exe" if shutil.which("git.exe") else "git"


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [_git_program(), *args],
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


# -- what a change reaches ---------------------------------------------------


@dataclass
class Plan:
    """What the changed files ask for: everything (with the reason), or the
    files a test's import closure is checked against."""

    files: list[str]
    everything: str | None = None
    imported: set[Path] = field(default_factory=set)


def plan(
    root: Path, files: list[str], watched: Iterable[str], imports: Imports
) -> Plan:
    """Sort each changed file under the rule that covers it; ``watched`` is
    every path or glob a test watches."""
    watched = tuple(watched)
    result = Plan(files)
    for name in files:
        if name in RUN_ALL or name.rsplit("/", 1)[-1] == "conftest.py":
            result.everything = f"{name} changed"
            return result
        shared = next((path for path in SHARED if under(name, path)), None)
        if shared is not None:
            result.everything = f"{name} changed, and {SHARED[shared]}"
            return result
        path = root / name
        if in_roots(name) and name.endswith(".py"):
            result.imported.add(path)
        elif in_roots(name) and (package := imports.package(path)) is not None:
            result.imported.add(package)
        elif not any(matches(name, path) for path in watched) and not ignored(name):
            result.everything = f"{name} changed and no rule covers it"
            return result
    return result


def kept(
    module: Path,
    watches: Sequence[str],
    plan: Plan,
    imports: Imports,
    root: Path,
    memo: dict,
) -> bool:
    """Whether a test of ``module`` that watches ``watches`` is kept: by the
    closure of its module and the ``conftest.py`` files above it, which takes
    in the Python files it watches (a script it runs), or by its watches."""
    scripts = tuple(
        root / path for path in watches if path.endswith(".py") and not _glob(path)
    )
    key = (module, scripts)
    if key not in memo:
        found = conftests(module, root, imports)
        memo[key] = not plan.imported.isdisjoint(
            imports.closure(module, *found, *scripts)
        )
    return memo[key] or any(
        matches(name, path) for path in watches for name in plan.files
    )


def unresolved(imports: Imports, root: Path) -> str | None:
    """Why everything must run when a file the closures took in imports a
    name of the repository's that resolves to no file, or ``None``: the edge
    it stands for cannot be drawn, and dropping it would deselect silently."""
    for path, names in sorted(imports.unresolved.items()):
        return (
            f"{path.relative_to(root).as_posix()} imports {names[0]}, which "
            "resolves to no file under the import roots"
        )
    return None


def conftests(module: Path, root: Path, imports: Imports) -> list[Path]:
    """Every ``conftest.py`` from ``module``'s folder up to ``root``."""
    found = []
    folder = module.parent
    while True:
        if imports.is_file(folder / "conftest.py"):
            found.append(folder / "conftest.py")
        if folder == root or folder == folder.parent:
            return found
        folder = folder.parent


def under(name: str, path: str) -> bool:
    """Whether the repository-relative ``name`` is ``path`` or inside it."""
    path = path.rstrip("/")
    return name == path or name.startswith(f"{path}/")


def matches(name: str, watch: str) -> bool:
    """Whether a change to ``name`` is one ``watch`` names: a path, which takes
    in what is under it, or a glob, where ``*`` stays inside one folder and
    ``**`` crosses any number."""
    if _glob(watch):
        return _pattern(watch).fullmatch(name) is not None
    return under(name, watch)


def _glob(watch: str) -> bool:
    return any(char in watch for char in "*?[")


@cache
def _pattern(glob: str) -> re.Pattern[str]:
    out = []
    index = 0
    while index < len(glob):
        if glob.startswith("**/", index):
            out.append("(?:.*/)?")
            index += 3
        elif glob.startswith("**", index):
            out.append(".*")
            index += 2
        elif glob[index] == "*":
            out.append("[^/]*")
            index += 1
        elif glob[index] == "?":
            out.append("[^/]")
            index += 1
        else:
            out.append(re.escape(glob[index]))
            index += 1
    return re.compile("".join(out))


def in_roots(name: str) -> bool:
    return any(under(name, root) for root in IMPORT_ROOTS)


def ignored(name: str) -> bool:
    """Whether a change to ``name`` selects nothing of itself."""
    if name in IGNORED_FILES:
        return True
    if "/" not in name:
        return name.endswith(".md")
    return name.startswith(IGNORED)
