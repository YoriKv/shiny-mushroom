; The graphics files the levels name for themselves: one
; %SMW_LevelGraphics(level, fg1, fg2, bg1, fg3, bg2, bg3, sp1, sp2, sp3,
; sp4, an2, lg1, lg2, lg3, lg4, lt3) per level with a row, levels
; ascending -- the level number, then sixteen words in slot order, each a
; file number $000-$FFE or $FFFF where the slot keeps the file the level's
; tileset would load: for AN2 the game's own GFX33, for LG1-LG4 the game's
; GFX28-GFX2B, for LT3 the tileset's own Layer 3 image. LT3's word carries
; the tilemap's layout over its file, 0Wss: ss the size ($2000, $1000 or
; $800 bytes), W set to start at the map's first row rather than below the
; status bar's five. Each line lands on its level's row of the $200-row
; table Config/LevelGraphics.asm fills with $FFFF first, so a level left
; out here loads exactly what its tilesets say. BG2 and BG3 are stored and
; not loaded by the cartridge yet. Only read under
; !Define_SMW_LevelGraphics, into the head of the second graphics bank.
;
; A project build derives this file from its level containers -- the row
; each .mwl keeps in its ExGFX slot -- and writes it into the merged tree;
; nothing keeps it. Shipped empty: no shipped container names a file, so
; the feature with an unedited table loads exactly what the stock
; cartridge loads.
