; The format of each graphics file that is not its default: one
; %SMW_GraphicsFormat(GFXnnn, code) per file, ascending, each named as
; added-graphics.asm names it. A number left out is its default: 3bpp for
; an added file, the stock upload path, and the shape the game ships for
; one of its own. 1 is 4bpp, $1000 decompressed bytes copied to VRAM as they
; are; 2 is 384 tiles of 3bpp, which decompresses to the staging area at
; $7E2000; 4 is animated tiles at 4bpp; 5 is Layer 3 tiles; 6 is a Layer 3
; tilemap. An added file named here must also be listed in
; added-graphics.asm. One of the game's own files, $00-$33, may be named in
; its one other shape: a slot's 3bpp file and GFX31 as 1, GFX01 and GFX31
; together, and GFX33 as 4. Read by Config/ManagedGraphicsMemory.asm at the
; start of every pass, only under !Define_SMW_ManagedGraphicsMemory.
;
; The editor regenerates this file from the project's graphics files. Shipped
; empty: the checkout adds no files and declares no formats.
