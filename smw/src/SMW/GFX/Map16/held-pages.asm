; The Map16 pages the cartridge holds under the custom tiles: one
; %SMW_CustomTilesPage(xx) a page, ascending, xx the page in two hex digits.
; A foreground page $02-$7F holds its 256 definitions and 256 acts-like
; words, both out of GFX/Map16/CustomTiles.map16 at the offsets Lunar
; Magic's format fixes; page $00 or $01 holds only its acts-like words, its
; definitions being the stock tables; a background page $82-$FF holds its
; 256 definitions, pages $80-$81 being the stock background table. Pages
; $02-$05 are always held. Read
; three times under !Define_SMW_CustomTiles: once by Config/CustomTiles.asm
; to declare the pages, twice by Config/CustomTilesBank.asm to emit them.
;
; The editor regenerates this file from the project's container: a page is
; held when any of its tiles or acts-like words is not the empty default.
%SMW_CustomTilesPage(02)
%SMW_CustomTilesPage(03)
%SMW_CustomTilesPage(04)
%SMW_CustomTilesPage(05)
