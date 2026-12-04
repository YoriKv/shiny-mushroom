"""Build Mesen's emulation core for this machine.

The editor drives ``MesenCore`` -- the emulator without its .NET front end --
through ctypes. Mesen's makefile has a ``core`` target that builds exactly that
shared library and nothing else, so no .NET SDK is involved on Linux or macOS;
Windows builds the same thing from ``InteropDLL/InteropDLL.vcxproj``.

    uv run python packaging/build_mesen_core.py

With no arguments it clones the revision pinned in ``mesen-pin.json`` and puts
the result in ``mesen-cores/<os>-<arch>/`` at the repository root -- uncommitted,
and the first place :func:`shiny_mushroom.emu.core.library_path` looks. That is the
development path: build a core, and the editor and its tests use it.

``--source <MesenCE checkout>`` builds from a local checkout instead of
cloning. The checkout must be at the pinned commit and is never written: it is
copied, without its ``.git``, into ``smw/tmp/mesen-copy/`` and built there.

Either tree is reused only while it is the same commit with the same patches
(:func:`tree_stamp`); any other is put back to the pristine commit first, build
objects included, because Mesen's makefile does not track header dependencies
and a patch that changes a header would otherwise link objects compiled against
the old layout.

``--output <dir>`` installs into ``<dir>/<os>-<arch>/`` instead. No core is
committed: a release builds every platform's with this script in the *Mesen
core* workflow, which it calls first, and bundles them.

Build dependencies:

- **Linux** -- ``libsdl2-dev`` and ``libx11-dev``, plus ``clang``; ``g++`` is
  the fallback when no ``clang++`` is on the path.
- **macOS** -- ``brew install sdl2``.
- **Windows** -- Visual Studio 2022 build tools; the build runs through MSBuild.

**Compiler.** clang is the makefile's default and what upstream releases are
built with, and on Linux it makes a core that spends a third less CPU per
emulated frame than gcc's. So the build takes clang whenever ``clang++`` is
installed, says so when it falls back to gcc, and ``--gcc`` forces gcc.

SDL's renderer and key manager are linked but never called: the editor passes a
software renderer and ``noInput``, so nothing needs a display at runtime. Its
sound manager is what a play worker's audio comes out of on Linux and macOS --
``uv run pytest`` opens no device at all
(``shiny_mushroom.emu.core.MesenCore.NO_AUDIO_ENV``), which is what keeps the
suite silent on a developer's machine and runnable on a CI box with no card.

**Licence.** Mesen is GPLv3 and so is this repository, so bundling it is
permitted; what it obliges is offering Mesen's corresponding source alongside any
release. The pin file and the ``provenance.json`` written next to each library
are what that offer points at -- which is why this script builds only from a
commit git can name, never from whatever tree happens to be lying around.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PIN_FILE = Path(__file__).resolve().parent / "mesen-pin.json"
DEV_ROOT = REPO / "mesen-cores"
CHECKOUT_ROOT = REPO / "smw/tmp/mesen-src"
COPY_ROOT = REPO / "smw/tmp/mesen-copy"
#: The file in a build tree that says which commit and patches it holds.
STAMP = ".shiny-mushroom-tree"
PATCH_DIR = Path(__file__).resolve().parent / "mesen-patches"

#: The source trees :func:`smoke_test` puts on the path. Both, because the
#: ctypes binding reads its memory map from ``smw_tools`` -- and neither package
#: is installed on the runner that builds a release core. The test suite checks
#: the whole chain imports from these two alone.
SOURCE_TREES = (REPO / "editor", REPO / "smw")

#: Filename per OS, mirroring ``shiny_mushroom.emu.core._LIBRARY_FILENAMES``. The
#: test suite checks the two agree.
LIBRARY_NAMES = {
    "Linux": "MesenCore.so",
    "Darwin": "MesenCore.dylib",
    "Windows": "MesenCore.dll",
}


def pin() -> dict[str, str]:
    return json.loads(PIN_FILE.read_text())


def platform_dir() -> str:
    """``<os>-<arch>`` for this machine, as ``mesen-cores/`` lays cores out."""
    system = {"Linux": "linux", "Darwin": "macos", "Windows": "windows"}[
        platform.system()
    ]
    machine = platform.machine().lower()
    arch = "arm64" if machine in ("arm64", "aarch64") else "x64"
    return f"{system}-{arch}"


def checkout(ref: str, into: Path) -> Path:
    """Clone the pinned Mesen revision, or reuse an existing checkout of it."""
    if (into / ".git").exists():
        current = _git(into, "rev-parse", "HEAD")
        wanted = _git(into, "rev-parse", ref + "^{commit}") if current else ""
        if current and current == wanted:
            print(f"> reusing  {into} at {ref}")
            return into
        shutil.rmtree(into)

    into.parent.mkdir(parents=True, exist_ok=True)
    print(f"> cloning  {pin()['repository']} at {ref}")
    subprocess.run(
        [
            "git",
            "clone",
            "--depth",
            "1",
            "--branch",
            ref,
            pin()["repository"],
            str(into),
        ],
        check=True,
    )
    return into


def check_source(source: Path) -> str:
    """The commit of a local MesenCE checkout, after checking it is the pin's."""
    if not (source / "Core").is_dir() or not (source / "InteropDLL").is_dir():
        raise SystemExit(f"{source} is not a MesenCE checkout (no Core/, InteropDLL/)")
    commit = _git(source, "rev-parse", "HEAD")
    if commit != pin()["commit"]:
        raise SystemExit(
            f"{source} is at {commit or 'no commit git can name'}, not the pinned "
            f"{pin()['commit']} ({pin()['ref']}). The binding mirrors that "
            "revision's structures, and a tree git cannot name cannot be offered "
            "as the corresponding source."
        )
    return commit


def tree_stamp(commit: str) -> str:
    """What a build tree is: the commit, and each patch by name and digest."""
    lines = [commit]
    for patch in patches():
        digest = hashlib.sha256(patch.read_bytes()).hexdigest()
        lines.append(f"{patch.name} {digest}")
    return "\n".join(lines) + "\n"


def is_current(tree: Path, commit: str) -> bool:
    """Whether ``tree`` already holds ``commit`` with today's patches applied."""
    stamp = tree / STAMP
    return stamp.exists() and stamp.read_text() == tree_stamp(commit)


def reset_clone(tree: Path) -> None:
    """Put a clone back to its commit: patches reverted, build objects gone."""
    print(f"> resetting {tree} to its commit")
    for args in (("reset", "--hard", "-q"), ("clean", "-fdxq")):
        subprocess.run(["git", *args], cwd=tree, env=_bounded(tree), check=True)


def copy_tree(source: Path, into: Path) -> None:
    """Replace ``into`` with a copy of ``source``, leaving its ``.git`` behind."""
    if into.exists():
        shutil.rmtree(into)
    print(f"> copying  {source} -> {into}")
    shutil.copytree(source, into, ignore=shutil.ignore_patterns(".git"))


def patches() -> list[Path]:
    """The patches applied on top of the pin, in name order.

    Each is a fix this project needs and upstream does not yet carry. They are
    files rather than a fork so that what is changed is reviewable in one place
    and the pin stays a plain upstream commit -- and because **GPL-3.0 requires
    a modified version to carry prominent notices of what was changed**, which
    is exactly what a patch directory is.
    """
    return sorted(PATCH_DIR.glob("*.patch"))


def apply_patches(tree: Path) -> list[str]:
    """Apply every patch to the pristine ``tree``, and say which.

    ``--ignore-whitespace`` because the patches are stored with LF endings, as
    everything in this repository is, while Mesen's tree checks out CRLF. Only
    the line terminators differ and `git apply` compares bytes, so without it a
    correct patch is refused.

    **A patch that touches nothing fails here.** Run inside a directory that
    is not a repository's top level, ``git apply`` reads a ``diff --git``
    patch's paths against the enclosing repository's root, skips every file
    outside the working directory and exits 0 -- which is what a copy under
    this checkout's ``smw/tmp/`` is. ``GIT_CEILING_DIRECTORIES`` stops it
    finding this repository; and every file a patch names must then have
    changed, so any other way of skipping is caught as well.
    """
    applied = []
    for patch in patches():
        named = re.findall(r"^\+\+\+ b/(\S+)", patch.read_text(), re.MULTILINE)
        before = {name: _digest(tree / name) for name in named}
        result = subprocess.run(
            ["git", "apply", "-v", "-p1", "--ignore-whitespace", str(patch)],
            cwd=tree,
            capture_output=True,
            text=True,
            env=_bounded(tree),
        )
        if result.returncode != 0:
            raise SystemExit(
                f"{patch.name} does not apply to {tree}:\n{result.stderr}\n"
                "The pin has moved under the patch, or upstream has fixed it. "
                "Rebase or delete the patch -- do not build an unpatched core, "
                "because what these fix is not visible in a smoke test."
            )
        untouched = [name for name in named if _digest(tree / name) == before[name]]
        if not named or untouched:
            raise SystemExit(
                f"git apply reported {patch.name} applied to {tree}, but it "
                f"changed {', '.join(untouched) or 'no file it names'}:\n"
                f"{result.stdout}{result.stderr}"
            )
        print(f"> patched  {patch.name}")
        applied.append(patch.name)
    return applied


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else ""


def _bounded(tree: Path) -> dict[str, str]:
    """An environment in which git looks for a repository in ``tree`` and no
    higher -- so a tree without a ``.git`` is plain files, never this checkout."""
    return {**os.environ, "GIT_CEILING_DIRECTORIES": str(tree.parent)}


def _git(cwd: Path, *args: str) -> str:
    try:
        return subprocess.run(
            ["git", *args],
            cwd=cwd,
            capture_output=True,
            text=True,
            check=True,
            env=_bounded(cwd),
        ).stdout.strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        return ""


def wants_gcc(compiler: str | None) -> bool:
    """Whether to tell the makefile to use gcc, for ``--clang``/``--gcc``/neither."""
    if compiler == "gcc":
        return True
    if platform.system() == "Windows" or shutil.which("clang++"):
        return False
    if compiler == "clang":
        raise SystemExit("--clang was given but there is no clang++ on the path")
    print(
        "> clang++ not found: building with gcc, which makes a slower core. "
        "Install clang to build what the release workflow builds."
    )
    return True


def build(source: Path, jobs: int, use_gcc: bool) -> Path:
    """Build the shared library and return where it landed."""
    name = LIBRARY_NAMES[platform.system()]

    if platform.system() == "Windows":
        # The makefile is POSIX-only; on Windows the same library comes out of
        # the InteropDLL project, which is what the solution builds for the UI.
        #
        # SolutionDir has to be passed explicitly. MSBuild only defines it when
        # a *solution* drives the build; for a direct .vcxproj it is empty, and
        # this project's OutDir is "$(SolutionDir)\bin\win-$(PlatformTarget)\
        # $(Configuration)\". Empty makes that "\bin\win-x64\Release\" -- the
        # root of the current drive. The compile then succeeds and writes the
        # library somewhere this script never looks, so the failure surfaces as
        # "produced no MesenCore.dll" with nothing in the build log to explain
        # it. The trailing separator is the MSBuild convention for the property.
        print("> building MesenCore with MSBuild")
        result = subprocess.run(
            [
                "msbuild",
                str(source / "InteropDLL" / "InteropDLL.vcxproj"),
                f"/p:SolutionDir={source}{os.sep}",
                "/p:Configuration=Release",
                "/p:Platform=x64",
                f"/m:{jobs}",
            ]
        )
        if result.returncode != 0:
            raise SystemExit(
                "the Mesen core build failed. On Windows this needs the Visual "
                "Studio 2022 build tools: the project pins PlatformToolset v143, "
                "which earlier Visual Studio versions do not provide."
            )
    else:
        env = {**os.environ}
        if use_gcc:
            # clang is the makefile's default and produces faster code; gcc is
            # the fallback for a machine without it (see wants_gcc). The objects
            # carry no record of their compiler, so switching over an existing
            # checkout needs a `make clean` first.
            env["USE_GCC"] = "true"
        print(f"> building MesenCore in {source} (make core -j{jobs})")
        result = subprocess.run(["make", "core", f"-j{jobs}"], cwd=source, env=env)
        if result.returncode != 0:
            raise SystemExit(
                "the Mesen core build failed. This is usually missing build "
                "dependencies -- see this script's module docstring."
            )

    found = [p for p in source.rglob(name) if p.is_file()]
    if not found:
        raise SystemExit(
            f"the build reported success but produced no {name} under {source}. "
            "On Windows this usually means OutDir resolved outside the source "
            "tree -- check that /p:SolutionDir reached MSBuild."
        )

    # Both builds leave more than one copy around -- the makefile copies the
    # library to bin/ as pgohelperlib, MSBuild writes per-configuration output
    # trees -- and picking a stale one would install whatever was there before
    # this run. Prefer the build output proper, then fall back to whichever copy
    # this build actually just wrote.
    hint = "Release" if platform.system() == "Windows" else "InteropDLL"
    preferred = [p for p in found if hint in p.parts]
    return max(preferred or found, key=lambda p: p.stat().st_mtime)


def install(library: Path, source: Path, destination: Path, applied: list[str]) -> Path:
    destination.mkdir(parents=True, exist_ok=True)
    target = destination / library.name
    shutil.copy2(library, target)

    (destination / "provenance.json").write_text(
        json.dumps(
            {
                **pin(),
                "commit": _git(source, "rev-parse", "HEAD") or pin()["commit"],
                "described": _git(source, "describe", "--tags", "--always")
                or pin()["ref"],
                "built_on": platform.platform(),
                "platform": platform_dir(),
                # What this core is, beyond the commit. A library built from a
                # patched tree is not the pinned upstream one, and the offer of
                # corresponding source has to point at both.
                "patches": applied,
            },
            indent=2,
        )
        + "\n"
    )
    return target


def smoke_test(library: Path) -> None:
    """Load the library and ask its version, so a bad build fails here.

    Cheap, and it catches the failures that otherwise surface much later: a
    library missing a runtime dependency, built for the wrong architecture, or
    linked against something the runner has and a user will not.
    """
    sys.path[:0] = [str(tree) for tree in SOURCE_TREES]
    os.environ["SHINY_MUSHROOM_MESEN_CORE"] = str(library)
    from shiny_mushroom.emu.core import MesenCore

    core = MesenCore()
    print(f"> loaded   MesenCore reports version {'.'.join(map(str, core.version))}")
    core.release()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source",
        help="build from a local MesenCE checkout at the pinned commit instead "
        "of cloning; it is copied, never written",
    )
    parser.add_argument("--ref", help="Mesen revision to clone (default: the pin file)")
    parser.add_argument(
        "--output",
        help="install into OUTPUT/<os>-<arch>/ instead of mesen-cores/",
    )
    parser.add_argument("--jobs", type=int, default=os.cpu_count() or 4)
    compiler = parser.add_mutually_exclusive_group()
    compiler.add_argument(
        "--clang",
        action="store_const",
        const="clang",
        dest="compiler",
        help="build with clang, and fail rather than fall back (default: clang "
        "when clang++ is installed, gcc otherwise)",
    )
    compiler.add_argument(
        "--gcc",
        action="store_const",
        const="gcc",
        dest="compiler",
        help="build with gcc even when clang is installed (slower code)",
    )
    parser.add_argument("--skip-smoke-test", action="store_true")
    args = parser.parse_args()

    if platform.system() not in LIBRARY_NAMES:
        raise SystemExit(f"no Mesen core target defined for {platform.system()}")

    if args.source:
        # The checkout names the commit; the copy is what gets patched and built.
        source = Path(args.source).expanduser().resolve()
        commit = check_source(source)
        tree = COPY_ROOT
        if not is_current(tree, commit):
            copy_tree(source, tree)
    else:
        source = tree = checkout(args.ref or pin()["ref"], CHECKOUT_ROOT)
        commit = _git(tree, "rev-parse", "HEAD")
        if not is_current(tree, commit):
            reset_clone(tree)

    root = Path(args.output) if args.output else DEV_ROOT
    if is_current(tree, commit):
        applied = [patch.name for patch in patches()]
        print(f"> reusing  {tree}, patched with {', '.join(applied) or 'nothing'}")
    else:
        applied = apply_patches(tree)
        (tree / STAMP).write_text(tree_stamp(commit))
    library = build(tree, args.jobs, use_gcc=wants_gcc(args.compiler))
    target = install(library, source, root / platform_dir(), applied)

    if not args.skip_smoke_test:
        smoke_test(target)

    print(f"> installed {target} ({target.stat().st_size / 1_048_576:.1f} MB)")
    print("> a release builds its own cores in the 'Mesen core' workflow")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
