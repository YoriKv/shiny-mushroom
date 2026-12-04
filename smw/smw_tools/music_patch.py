"""Custom music, the build's half: AddmusicK's runtime patch, pointed at our data.

:mod:`smw_tools.music` runs the user's AddmusicK and writes what one run
produced into the tree -- the blobs, the fragment, and the patch the tool
generated to read them, kept exactly as written. That is import time. This
module is build time: the patch the run left is rewritten so a build can
assemble it against where the ROM map placed the blobs, and then assembled by
this repository's own asar. Nothing here runs the tool; nothing in
:mod:`smw_tools.music` reads this module.

Standard library only and no Qt, like the rest of :mod:`smw_tools`.
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from .music import PATCH_ENTRY, MusicError, patch_files

if TYPE_CHECKING:
    from .symbols import SymbolTable

#: What the tool's generated patch calls the things we place ourselves. Its
#: pointer rows name a label eight bytes ahead of its own RATS tag, which is
#: exactly where our blob starts -- the tag is what it needs to find its data
#: again in a ROM it patched, and the assembler placing ours makes it
#: unnecessary.
_PLACED = re.compile(
    r"^org [$][0-9A-Fa-f]{6}\n(music|brr)([0-9A-Fa-f]{2}): incbin \"bin/\1\2\.bin\"\n",
    re.MULTILINE,
)
_DRIVER = re.compile(
    r"^org !SPCProgramLocation[ \t]*\r?\n\s*incbin \"bin/main\.bin\"[ \t]*\r?\n?",
    re.MULTILINE,
)
_PROGRAM_LOC = re.compile(r"^!SPCProgramLocation\s*=\s*[$][0-9A-Fa-f]+", re.MULTILINE)
_NAMED = re.compile(r"(music|brr)([0-9A-Fa-f]{2})\+8")

#: The tool's own way into the frame: a `JML` over five bytes of the main loop
#: -- the call to the game mode and the store that ends the frame. Those five
#: bytes are the disassembly's one frame hook, which the per-frame code feature
#: also wants, so the patch is turned round instead: it is entered by a `JSL`
#: from that hook rather than taking the bytes, and returns instead of jumping
#: back into the main loop.
_HIJACK = re.compile(
    r"^org [$]8075[ \t]*\r?\n\s*JML MainLabel[ \t]*\r?\n", re.MULTILINE
)
#: The tool's own sample-group table, which the fragment emits instead.
_GROUPS_INCLUDE = re.compile(
    r'^\s*incsrc "SongSampleList\.asm"[ \t]*\r?\n', re.MULTILINE
)
_RETURN = re.compile(r"^\s*JML [$]00806B\|!Bank\b[^\n]*$", re.MULTILINE)
#: The tool's rewrite of ``LevelMusicTable`` into its own numbering, in its
#: tweaks. The generated ``custom-tracks.asm`` makes our table assemble those
#: values already, so the hunk would write what is there -- except over a row
#: the editor repointed, which it would quietly put back. The one table hunk
#: with no ``read1`` guard of its own, so it is taken out on the way to the
#: assembler; the overworld pair guards itself against a table already in the
#: tool's numbering.
_LEVEL_TABLE_HUNK = re.compile(
    r"^org \$0584DB[ \t]*\r?\n\s*db [^\n]*\r?\n", re.MULTILINE
)


class PatchError(MusicError):
    """AddmusicK's generated patch could not be rewritten."""


def placed_labels(
    symbols: SymbolTable, prefix: str = "SMW_CustomMusic_"
) -> dict[str, int]:
    """Where our own build put each blob, by the name AddmusicK knows it as.

    ``symbols`` is the table this build emitted. The disassembly's labels are
    ``Song01`` and ``Sample00``; the tool's rows say ``music01`` and ``brr00``,
    so this is the one place the two vocabularies meet.
    """
    found: dict[str, int] = {}
    for name, symbol in symbols.by_name.items():
        if not name.startswith(prefix):
            continue
        tail = name[len(prefix) :]
        # Exactly two hex digits, so the three tables -- SamplePointers,
        # SampleLoops and SampleGroups -- are not read as samples of their own.
        if match := re.fullmatch(r"(Song|Sample)([0-9A-Fa-f]{2})", tail):
            kind = "music" if match.group(1) == "Song" else "brr"
            found[f"{kind}{match.group(2).upper()}"] = symbol.addr
        elif tail == "Driver":
            found["driver"] = symbol.addr
        elif tail == "FrameHook":
            found["framehook"] = symbol.addr
        elif tail == "SampleGroups":
            found["samplegroups"] = symbol.addr
    return found


def rewrite_patch(text: str, placed: Mapping[str, int]) -> str:
    """Point AddmusicK's patch at the data our own ROM map placed.

    The tool compiles the songs and writes the runtime that plays them; where
    the bytes go is the disassembly's to say. So the patch's own placement
    comes out -- every ``org``/``incbin`` pair, and the driver's -- and its
    pointer rows are rewritten to the addresses our build reports, which is the
    whole of the join between the two.

    **The three tables stay where the tool puts them.** Its runtime reads
    ``MusicPtrs``, ``SamplePtrs`` and ``SampleLoopPtrs`` with absolute indexed
    addressing inside its own bank, so moving them would mean changing
    instructions rather than data -- and they are a few bytes a song, where the
    sequences and samples are kilobytes. What moves is what is big.

    Raises :class:`PatchError` naming any blob the patch wants and the build
    did not place, because a row left pointing at a dropped ``incbin`` would
    assemble to an address in nothing.
    """
    wanted = {f"{kind}{index.upper()}" for kind, index in _NAMED.findall(text)} | (
        {"driver"} if _DRIVER.search(text) else set()
    )
    missing = sorted(one for one in wanted if one not in placed)
    if missing:
        raise PatchError(
            f"AddmusicK's patch names {', '.join(missing)}, which this build "
            f"did not place. The cartridge has to be built with the compiled "
            f"music in it before the patch can point at it."
        )

    # The placement comes out first, so what is left naming a blob is a
    # pointer row and nothing else.
    #
    # **Every substitution below is counted.** A release that spells one of
    # these differently would otherwise leave the tool's own placement in the
    # patch, which assembles the same songs a second time into banks nothing
    # declared -- a silent wrong answer, where a refusal is a message. The
    # anchors have not moved in the five years of this tool's history, but that
    # is a reason to check cheaply rather than a reason not to check.
    text, dropped = _PLACED.subn("", text)
    _expect(dropped, len(wanted) - (1 if "driver" in wanted else 0), "org/incbin pair")
    text, dropped = _DRIVER.subn("", text)
    _expect(dropped, 1 if "driver" in wanted else 0, "driver placement")
    text, named = _NAMED.subn(
        lambda one: f"${placed[f'{one.group(1)}{one.group(2).upper()}']:06X}", text
    )
    _expect(bool(named), bool(wanted - {"driver"}), "pointer row")
    text, moved = _PROGRAM_LOC.subn(
        f"!SPCProgramLocation = ${placed['driver']:06X}", text, count=1
    )
    _expect(moved, 1 if "driver" in wanted else 0, "driver's location")

    # And the frame: entered from the disassembly's own hook instead of taking
    # the main loop's five bytes, and returning instead of jumping back into
    # it. One exit to turn round -- the routine's pushes and pulls are already
    # balanced, so an RTL after them is what a JSL needs.
    if "framehook" in placed:
        text, hijacked = _HIJACK.subn(
            f"org ${placed['framehook']:06X}\n\tJSL MainLabel\n\tRTL\n", text
        )
        if hijacked:
            text, returned = _RETURN.subn("\tRTL", text)
            if returned != 1:
                raise PatchError(
                    f"AddmusicK's runtime has {returned} ways back into the "
                    f"main loop, not the one this rewrite turns into a return"
                )
    # And the sample groups: the tool writes them into a freespace search of
    # its own, and the fragment already emits the same table -- a word per
    # music value naming its list, then the lists, each a count and that many
    # sample numbers. So its file is dropped and every reference to the table
    # becomes the address ours landed at. \b keeps !SampleGroupPtrsLoc, which
    # is a different thing, out of it.
    if "samplegroups" in placed:
        text, dropped = _GROUPS_INCLUDE.subn("", text)
        _expect(dropped, 1, "sample-group include")
        text, named = re.subn(
            r"\bSampleGroupPtrs\b", f"${placed['samplegroups']:06X}", text
        )
        _expect(bool(named), True, "sample-group table")
    return text


def _expect(found: object, wanted: object, what: str) -> None:
    """Refuse a rewrite that did not find what it was rewriting."""
    if found != wanted:
        raise PatchError(
            f"AddmusicK's generated patch has {found} of what this expected to "
            f"be {wanted}: the {what}. This release spells something "
            f"differently from the ones the rewrite was written against, and "
            f"guessing would put the songs in the cartridge twice."
        )


def apply_patch(
    patch_dir: Path, rom: Path, symbols: SymbolTable, asar: Path, work: Path
) -> bool:
    """Assemble the sound driver's runtime into ``rom``, and say whether it ran.

    ``patch_dir`` is where a project keeps what AddmusicK generated; ``symbols``
    the table this build emitted, which is where the data ended up. Answers
    ``False`` for a project that has imported nothing, which is not a failure --
    there is no runtime to write because there is nothing to play.

    **The patch is rewritten before it is assembled**, never applied as it
    stands: :func:`rewrite_patch` takes out its placement and points it at what
    the ROM map placed instead. It is then assembled by *this* repository's
    asar, in a directory of its own, so what reaches the cartridge is a build
    pass rather than a tool writing to it.
    """
    source = patch_dir / PATCH_ENTRY
    if not source.is_file():
        return False
    placed = placed_labels(symbols)
    if not placed:
        raise PatchError(
            "this build placed no custom music, so the sound driver's runtime "
            "has nothing to point at -- the cartridge has to be assembled with "
            "Define_SMW_CustomMusic on"
        )
    # The tool's own directory shape, because one include reaches out of it.
    # The one table hunk with no guard of its own comes out on the way -- see
    # _LEVEL_TABLE_HUNK -- counted across the lot, so a release that moves it
    # refuses rather than quietly putting a repointed row back.
    dropped = 0
    for name in patch_files(patch_dir)[1:]:
        (work / name).parent.mkdir(parents=True, exist_ok=True)
        held = (patch_dir / name).read_text(encoding="utf-8", errors="replace")
        held, taken = _LEVEL_TABLE_HUNK.subn("", held)
        dropped += taken
        (work / name).write_text(held, encoding="utf-8")
    _expect(dropped, 1, "level music table rewrite")
    written = work / "SNES" / "runtime.asm"
    written.parent.mkdir(parents=True, exist_ok=True)
    written.write_text(
        rewrite_patch(source.read_text(encoding="utf-8", errors="replace"), placed),
        encoding="utf-8",
    )
    done = subprocess.run(  # noqa: S603 - our own vendored assembler
        [
            str(asar.resolve()),
            "--fix-checksum=off",
            written.name,
            str(rom.resolve()),
        ],
        cwd=written.parent,
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        check=False,
    )
    if done.returncode != 0:
        raise PatchError(
            f"the sound driver's runtime could not be assembled into the "
            f"cartridge:\n\n{(done.stdout + done.stderr).strip()}"
        )
    return True
