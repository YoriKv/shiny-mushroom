; The graphics files the project adds: one %SMW_AddedGraphics(GFXnnn) per
; file, ascending, for numbers $034-$FFE. A file's name is GFX and its
; number in hex, two digits below $100 and three from there -- GFX34, GFXFE,
; GFX1A3 -- the one spelling the files table asks for. Read twice by
; Config/ManagedGraphicsMemory.asm, both times only under
; !Define_SMW_ManagedGraphicsMemory: once at the start of every pass, when
; each line only declares its number so the files table's row can name the
; file's label, and once from %SMW_PlaceManagedGraphics, when each line
; inserts the file's compressed stream after the game's own, packed into
; whatever the runs have left. The stream is GFX/<set>/GFXnnn.lz2 (or .lz1)
; of the set the release reads, exactly as the game's own files are found,
; and its label is SMW_GFXnnn.
;
; The editor regenerates this file from the project's added files. Shipped
; empty: the checkout adds no files, so there is nothing to insert.
