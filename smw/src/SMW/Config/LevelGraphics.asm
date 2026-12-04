includeonce

;#############################################################################################################
;# Per-level graphics: a level names its own files, slot by slot, and its animated tiles.
;#
;# The stock game decides which graphics files a level loads from two
;# fields of its header, each a tileset number indexing a 26-row list in
;# SMW_UploadGraphicsFiles -- FGAndBGGFXList for the four background
;# slots FG1, FG2, BG1, FG3, and SpriteGFXList for the four sprite slots
;# SP1-SP4 -- so a level can only ever load one of the sixteen
;# combinations each list holds, and every file it loads is one the
;# stock lists name. Setting !Define_SMW_LevelGraphics to !TRUE gives a
;# level the other answer: a row of its own, laid over what its tilesets
;# would load. The header's tilesets then decide everything else they
;# decide -- Map16 pages, object set, behaviour -- and the graphics are the
;# level's.
;#
;# A row is sixteen little-endian words, one per slot, in this order:
;#
;#   FG1 FG2 BG1 FG3 BG2 BG3 SP1 SP2 SP3 SP4 AN2 LG1 LG2 LG3 LG4 LT3
;#
;# A word is a file number, $000-$FFE -- a stock file, or one the managed
;# graphics let the project add -- and $FFFF keeps the tileset's file for
;# that slot. Eight of them are the VRAM slots the uploader fills, and AN2
;# is the file the level's animated tiles come out of, $FFFF being the
;# game's own GFX33. LG1-LG4 are the four Layer 3 graphics slots the stock
;# game fills with GFX28-GFX2B, and LT3 a Layer 3 tilemap: its file, and
;# over it the tilemap's size and where it starts. BG2 and BG3 are Lunar
;# Magic's two further background slots, 4bpp at tiles $200-$2FF, where the
;# stock Layer 1 tilemap is: a level naming either is a compact level, whose
;# two layer tilemaps share $3000-$3FFF at 64x32 and are streamed as a
;# window around each layer's camera (the compact level's section below).
;#
;# Each kind of word names one shape of file, by the format byte the managed
;# files table keeps: a VRAM slot a 3bpp or 4bpp slot's worth, AN2 animated
;# tiles at 3bpp or 4bpp, LG1-LG4 Layer 3 tiles or GFX28-GFX2B, LT3 a
;# tilemap. A word naming a file of another shape, or a number the table
;# has no stream for -- an imported level's file the project never added --
;# is read as $FFFF, so nothing is ever decompressed from a null pointer or
;# into a buffer its shape does not fit.
;#
;# The animated tiles are not a VRAM slot. The stock game decompresses
;# GFX33 once, during the Nintendo Presents logo, expands it from 3bpp to
;# 4bpp and leaves the result in WRAM at AnimatedTiles, where three
;# four-tile blocks of it are DMA'd into VRAM every frame for the whole
;# session -- so there is no per-level upload to lay a file over, and a
;# level that wants its own animated tiles has to have that decompression
;# run again. For a 3bpp file the stub does exactly what the boot routine
;# does: the file into the staging area at $7E2000, the 3bpp-to-4bpp
;# expansion from there into AnimatedTiles, and then GFX32 back over the
;# staging area, which is where the player's graphics live and what the
;# boot routine leaves there. A 4bpp file decompresses straight into
;# AnimatedTiles, cleared first. Either costs decompressions, so it is done
;# only when it has to be: !RAM_SMW_LevelGraphics_AnimatedFile records which
;# file is in the buffer and a load that wants that file leaves it alone.
;# The record is a word and its complement, because the RAM it is in is
;# never cleared -- see the RAM map. A level wants its AN2 file, and the
;# title, the credits' Yoshi's House and the enemy rollcall -- levels drawn
;# as other screens, which animate tiles out of the same buffer -- want
;# GFX33 back.
;#
;# The feature needs the managed graphics (Config/ManagedGraphicsMemory.asm):
;# its rows and stubs are a fixed-size block at the head of the second
;# graphics bank -- the first one's head is the managed files table, and the
;# two are $4000 bytes each -- and every file a slot names is read through
;# the managed files table, whose rows reach $FFE. $200 rows of sixteen
;# words, one per level number, then the stubs; the graphics banks are two
;# or more with this feature on. The rows are emitted row by row from
;# graphics/levels/level-graphics.asm, a fragment the project build derives
;# from the level containers' ExGFX slots: one %SMW_LevelGraphics(level,
;# sixteen words) per level with a row, and every level the fragment leaves
;# out is $FFFF throughout -- whatever order the lines come in. The shipped
;# fragment names no level, since no shipped container does, so the
;# feature with an unedited table loads exactly what the stock cartridge
;# loads.
;#
;# The Layer 3 slots and the tilemap are not the uploader's. A same-size
;# hook at the tail of SMW_ClearLayer3Tilemap, which every load runs with
;# the screen blanked, squares LG1-LG4 with what the load wants -- a level's
;# own under game mode $12, GFX28-GFX2B for every other screen, so a level's
;# tiles never outlive it -- against a record of what each slot holds; and
;# the hook in SMW_InitializeLevelLayer3 (CODE_00A01F), which the extended
;# level header's stub takes when this feature is off, lands on the
;# tilemap's stub instead, which applies that feature's settings when it is
;# on and then uploads the level's own tilemap in place of the stock image.
;#
;# Two hooks in SMW_UploadGraphicsFiles (Banks/Bank00.asm), each a JSL of
;# exactly the size of the loop it stands in for -- the loop that copies a
;# tileset's four files out of its list -- one per list, both inside the
;# stretch of bank $00 SA-1 Pack leaves alone. Each stub repeats the loop
;# and then, when the load is a level's, lays the loading level's row over
;# the four files; the layer half, which is the later of the two, goes on
;# to settle the animated tiles. The level number is the word the shared
;# stash keeps (Config/LevelNumberStash.asm), planted in
;# SMW_SpecifySublevelToLoad at every sublevel load.
;#
;# **A file number is twelve bits and the uploader's are bytes.** The four
;# files a half uploads are $04-$07, and the cache of what each slot holds
;# is a byte per slot. The high parts sit beside them in RAM of this
;# feature's own: !RAM_SMW_LevelGraphics_SlotFilesHi for $04-$07, written
;# by both stubs on every upload -- zero for a tileset's file -- and
;# !RAM_SMW_LevelGraphics_LoadedSpriteFilesHi and ...LoadedLayerFilesHi for
;# the cache. The stock loop still compares the low bytes and skips a slot
;# that already holds its file; a slot whose cached high part differs from
;# the wanted one has its cached low byte spoiled first, so the compare
;# fails and the slot is uploaded. Three more same-size hooks follow from
;# it: the upload at the head of UploadGFXFile reads the slot's high part
;# and decompresses the file by its whole number
;# (SMW_ManagedGraphics_UploadFile); HandleMode7BossGFX's "no file" is
;# $FFF, the low byte $FF the stock store writes and a high part of $0F the
;# hook writes; and a third, in DecompressGFX32And33 (Banks/Bank00.asm,
;# CODE_00B8D7), plants the animated tiles' record the moment the boot has
;# expanded GFX33, so the record is true from power-on and after a reset
;# alike and a level that keeps the game's tiles never reloads.
;#
;# **A compact level** is one whose row names a 4bpp file in BG2 or BG3,
;# in a level mode with two drawable layers. Its load moves BG1SC and BG2SC
;# to $31 and $39, draws a window of sixteen block rows and thirty-two
;# columns around each layer's camera into the two 64x32 maps, and uploads
;# BG2 and BG3; its frame steps each window towards its camera a row and a
;# column a frame, both if both are owed, and its NMI sends them, holds the
;# scroll registers in a lag frame and moves the stock layout's stripes onto
;# the compact maps, dropping those outside the window. Five same-size hooks
;# in bank $00, at the seams Lunar Magic hooks for its own version, which it
;# runs for every level: this cartridge runs it only for a compact one, and
;# every other level is drawn exactly as the stock cartridge draws it.
;#
;# The define needs a cartridge assembled at 1 MB or larger, which the
;# banks' reservation says rather than letting the image quietly double.
;#############################################################################################################

; Off unless a build asks for it, guarded so --define wins:
; --define Define_SMW_LevelGraphics=1 turns the level graphics on.
if defined("Define_SMW_LevelGraphics") == 0
	!Define_SMW_LevelGraphics = !FALSE
endif

; The rows: $200 of sixteen words. What the whole block comes to -- the
; rows, the two read stubs with their shared tail, the upload and sentinel
; stubs, and the animated tiles' and the boot's -- is the head of the second
; graphics bank the managed graphics' packing starts behind there
; (Config/GraphicsBank.asm), and the editor prices the bank against it. The
; placement asserts what it emitted against it, so a change to a stub is
; caught here.
!Define_SMW_LevelGraphicsSlots		#= $0010
!Define_SMW_LevelGraphicsRowBytes	#= $0020
!Define_SMW_LevelGraphicsRowsBytes	#= $4000
!Define_SMW_LevelGraphicsBlockBytes	#= $4A8A

; The formats each kind of word may name, from the managed graphics' files
; table: a VRAM slot loads a slot's file, 3bpp or 4bpp; the animated tiles
; are 384 tiles of 3bpp or up to $3000 bytes of 4bpp; a Layer 3 graphics
; slot is 2bpp tiles -- or one of the game's own four, GFX28-GFX2B, which
; are stored as plain slot files -- and the tilemap is a tilemap. A word
; naming a file of any other shape, or one the table has no stream for, is
; read as $FFFF.
!Define_SMW_LevelGraphics_SlotFormats		= $02	;> 0 and 1, below this
!Define_SMW_LevelGraphics_AnimatedFormat3BPP	= $02
!Define_SMW_LevelGraphics_AnimatedFormat4BPP	= $04
!Define_SMW_LevelGraphics_Layer3TilesFormat	= $05
!Define_SMW_LevelGraphics_TilemapFormat		= $06
!Define_SMW_LevelGraphics_StockLayer3File	= $28	;> GFX28, LG1's on the stock cartridge; LG2-LG4 the three after it
!Define_SMW_LevelGraphics_NoFormat		= $FF	;> What the format reads as for no file

; The Layer 3 graphics slots: four of $800 bytes, LG1 at Layer 3's tile base
; and each next $400 words on.
!Define_SMW_LevelGraphics_Layer3TileBytes	= $0800

; LT3's word: the file in the low twelve bits, and over it 0Wss. ss is the
; tilemap's size -- 0 the whole 64x64 map, $2000 bytes; 1 its top half,
; $1000; 2 its top-left screen, $800 -- and W where it starts: set, at the
; map's first row, over the status bar's; clear, the status bar's five rows
; ($140 bytes) of the file are skipped and the rest starts at row 5.
!Define_SMW_LevelGraphics_TilemapFileMask	= $0FFF
!Define_SMW_LevelGraphics_TilemapSize		= $3000
!Define_SMW_LevelGraphics_TilemapWhole		= $4000
!Define_SMW_LevelGraphics_StatusBarBytes	= $0140

; What a tilemap file shorter than its size leaves behind it: the blank
; entry SMW_ClearLayer3Tilemap fills the map with, tile $FC over $38.
!Define_SMW_LevelGraphics_Layer3BlankEntry	= $38FC

; A compact level: BG2 and BG3 are 4bpp slots of 128 tiles at VRAM $2000
; and $2800 -- tiles $200-$2FF of the layers' character base, where the
; stock Layer 1 tilemap is -- so the two layer tilemaps share $3000-$3FFF,
; each two screens wide and one tall. FG3's slot is the one before BG2.
!Define_SMW_LevelGraphics_SlotFormat4BPP	= $0001
!Define_SMW_LevelGraphics_SlotBytes		= $1000
!Define_SMW_LevelGraphics_BG2VRAM		= $2000
!Define_SMW_LevelGraphics_BG3VRAM		= $2800
!Define_SMW_LevelGraphics_CompactMap1		= $3000
!Define_SMW_LevelGraphics_CompactMap2		= $3800
!Define_SMW_LevelGraphics_CompactBG1SC		= $31	;> $3000, 64x32
!Define_SMW_LevelGraphics_CompactBG2SC		= $39	;> $3800, 64x32

; The window a compact tilemap holds around its layer's camera, in blocks
; from the camera's: sixteen rows, one above to fourteen below -- 256
; pixels for a 224-line screen, so no row of slack -- and thirty-two
; columns, eight left to twenty-three right, as the stock buffering keeps.
!Define_SMW_LevelGraphics_WindowAbove		= $0001
!Define_SMW_LevelGraphics_WindowBelow		= $000E
!Define_SMW_LevelGraphics_WindowLeft		= $0008
!Define_SMW_LevelGraphics_WindowRight		= $0017

; The kinds of layer a compact level draws, and their extents in blocks.
!Define_SMW_LevelGraphics_KindHorizontal	= $0001	;> horizontal-level objects: screens of the level's height
!Define_SMW_LevelGraphics_KindVertical		= $0002	;> vertical-level objects: $200-byte screens, two across
!Define_SMW_LevelGraphics_KindBackground	= $0003	;> the Layer 2 background
!Define_SMW_LevelGraphics_Layer1Columns		= $0200	;> thirty-two screens; Layer 2's objects have sixteen
!Define_SMW_LevelGraphics_Layer2Screen		= $0010	;> the screen Layer 2's objects start at
!Define_SMW_LevelGraphics_VerticalColumns	= $0020
!Define_SMW_LevelGraphics_VerticalRows		= $00E0	;> fourteen screens of sixteen rows; twenty-eight over a background
!Define_SMW_LevelGraphics_VerticalLayer2	= $1C00	;> Layer 2's objects, past Layer 1's fourteen screens
!Define_SMW_LevelGraphics_BackgroundHalf	= $01B0	;> the stock background's right half, twenty-seven rows on; a paged one's is the custom tiles' figure
!Define_SMW_LevelGraphics_BackgroundBytes	= $0400	;> each tilemap buffer whole: two halves of thirty-two rows, or of twenty-seven and the stock padding
!Define_SMW_LevelGraphics_CompactBlank		= $0025	;> what a block outside the layer shows
!Define_SMW_LevelGraphics_PipeFirst		= $0133	;> the eight tiles the buffering colours by screen

; A pixel position, signed, as the block it is in: A 16-bit in and out.
macro SMW_LevelGraphics_Block()
	CMP.w #$8000
	ROR
	CMP.w #$8000
	ROR
	CMP.w #$8000
	ROR
	CMP.w #$8000
	ROR
endmacro

;#############################################################################################################
;# The fragment's line: one level's row.
;#############################################################################################################

; One level's sixteen words, in slot order FG1, FG2, BG1, FG3, BG2, BG3,
; SP1, SP2, SP3, SP4, AN2, LG1, LG2, LG3, LG4, LT3: a file number, or $FFFF to keep the
; tileset's file -- and for AN2 the game's own GFX33. The line declares the
; level's row as a define keyed on the level number, and the placement
; below emits the table row by row from them -- so the fragment's lines may
; come in any order, a level the fragment names twice keeps the later line,
; and nothing is written anywhere but in sequence. The level is evaluated
; first so the key is one spelling whatever the line wrote.
macro SMW_LevelGraphicsWord(word)
	assert (<word>) == $FFFF || (<word>) < $0FFF, "A level graphics row names a file past $FFE; a word is a file number or $FFFF for the tileset's. Check graphics/levels/level-graphics.asm."
endmacro

; LT3's word is a file number and the tilemap's layout over it, 0Wss in the
; high four bits -- see !Define_SMW_LevelGraphics_TilemapSize below.
macro SMW_LevelGraphicsTilemapWord(word)
	if (<word>) != $FFFF
		assert ((<word>)&$8000) == 0, "A level graphics row's Layer 3 tilemap word has bit 15 set; it is 0Wss over a file number, or $FFFF for none. Check graphics/levels/level-graphics.asm."
		assert ((<word>)&!Define_SMW_LevelGraphics_TilemapSize) != !Define_SMW_LevelGraphics_TilemapSize, "A level graphics row's Layer 3 tilemap word names size 3; ss is 0, 1 or 2. Check graphics/levels/level-graphics.asm."
		assert ((<word>)&!Define_SMW_LevelGraphics_TilemapFileMask) < $0FFF, "A level graphics row's Layer 3 tilemap word names file $FFF, which is never a file. Check graphics/levels/level-graphics.asm."
	endif
endmacro

macro SMW_LevelGraphics(level, fg1, fg2, bg1, fg3, bg2, bg3, sp1, sp2, sp3, sp4, an2, lg1, lg2, lg3, lg4, lt3)
	assert ((<level>)>>9) == 0, "A level graphics row names a level past $1FF. Check graphics/levels/level-graphics.asm."
	%SMW_LevelGraphicsWord(<fg1>)
	%SMW_LevelGraphicsWord(<fg2>)
	%SMW_LevelGraphicsWord(<bg1>)
	%SMW_LevelGraphicsWord(<fg3>)
	%SMW_LevelGraphicsWord(<bg2>)
	%SMW_LevelGraphicsWord(<bg3>)
	%SMW_LevelGraphicsWord(<sp1>)
	%SMW_LevelGraphicsWord(<sp2>)
	%SMW_LevelGraphicsWord(<sp3>)
	%SMW_LevelGraphicsWord(<sp4>)
	%SMW_LevelGraphicsWord(<an2>)
	%SMW_LevelGraphicsWord(<lg1>)
	%SMW_LevelGraphicsWord(<lg2>)
	%SMW_LevelGraphicsWord(<lg3>)
	%SMW_LevelGraphicsWord(<lg4>)
	%SMW_LevelGraphicsTilemapWord(<lt3>)
	!SMW_LevelGraphicsKey #= <level>
	!{SMW_LevelGraphicsRow_!{SMW_LevelGraphicsKey}} = <fg1>,<fg2>,<bg1>,<fg3>,<bg2>,<bg3>,<sp1>,<sp2>,<sp3>,<sp4>,<an2>,<lg1>,<lg2>,<lg3>,<lg4>,<lt3>
endmacro

;#############################################################################################################
;# Where they go: the rows at the head of the second graphics bank, then
;# the stubs, so the fixed-size block is what that bank's packed streams
;# start behind.
;#############################################################################################################

; Place the rows and the stubs. Called from %SMW_PlaceManagedGraphicsHead,
; which orgs to the second graphics bank's head for it.
macro SMW_PlaceLevelGraphics()
if !Define_SMW_LevelGraphics == !TRUE
	assert pc() == !Loc_SMW_GraphicsBank_LevelGraphics, "The level graphics' rows must sit at the head of the second graphics bank, at their fixed address."

; The fragment, graphics/levels/level-graphics.asm: one %SMW_LevelGraphics
; line per level with a row, each declaring the level's row and emitting
; nothing. Read here, where the defines it tests are all in force.
	incsrc "graphics/levels/level-graphics.asm"

; One row per level number, $200 rows of sixteen words -- each level's own
; where the fragment named it, every word $FFFF where it did not. The
; overlay below reads words 0-3 (the layer slots), 6-9 (the sprite slots)
; and 10 (AN2), the Layer 3 stubs 11-14 (LG1-LG4) and 15 (LT3), and the
; compact level's stubs 4 and 5 (BG2, BG3).
SMW_LevelGraphics_Rows:
	!SMW_LevelGraphicsLevel #= 0
	while !SMW_LevelGraphicsLevel < $0200
		if defined("SMW_LevelGraphicsRow_!{SMW_LevelGraphicsLevel}")
			dw !{SMW_LevelGraphicsRow_!{SMW_LevelGraphicsLevel}}
		else
			dw $FFFF,$FFFF,$FFFF,$FFFF,$FFFF,$FFFF,$FFFF,$FFFF,$FFFF,$FFFF,$FFFF,$FFFF,$FFFF,$FFFF,$FFFF,$FFFF
		endif
		!SMW_LevelGraphicsLevel #= !SMW_LevelGraphicsLevel+1
	endwhile
	assert pc() == SMW_LevelGraphics_Rows+!Define_SMW_LevelGraphicsRowsBytes, "The level graphics rows do not end where $200 rows of sixteen words should. Check graphics/levels/level-graphics.asm."
	assert !Define_SMW_LevelGraphicsRowsBytes == $0200*!Define_SMW_LevelGraphicsRowBytes, "The level graphics rows' size is not $200 rows of the row's size."
	assert !Define_SMW_LevelGraphicsRowBytes == 2*!Define_SMW_LevelGraphicsSlots, "A level graphics row is not one word per slot."

; The reads the two bank $00 hooks land on, one per list, each in place of
; the loop that copies a tileset's four files out of its list. Entered as
; the loop was: AXY 8-bit, X = 3, Y = the tileset's row times four, and the
; data bank $00 the list is read through. The loop is repeated -- entry n
; of the row to $07-n, as the uploader expects them -- and then the four
; are handed to the overlay below with A the byte the row's half starts at
; (SP1 is word 6, FG1 word 0) and X which half of the upload cache the
; slots are (0 for the sprites, 4 for the layers).
SMW_LevelGraphics_Sprites:
.Read:
	LDA.w SMW_UploadGraphicsFiles_SpriteGFXList,y	;\ The displaced loop: the
	STA.b !RAM_SMW_Misc_ScratchRAM04,x		;| tileset's four files, entry n
	INY						;| to $07-n
	DEX						;|
	BPL.b .Read					;/
	LDX.b #$00					;> The cache's sprite half
	LDA.b #$0C					;> The row's sprite half: SP1-SP4, words 6-9
	BRA.b SMW_LevelGraphics_Overlay

SMW_LevelGraphics_Layers:
.Read:
	LDA.w SMW_UploadGraphicsFiles_FGAndBGGFXList,y
	STA.b !RAM_SMW_Misc_ScratchRAM04,x
	INY
	DEX
	BPL.b .Read
	LDX.b #$04					;> The cache's layer half
	LDA.b #$00					;> The row's layer half: FG1, FG2, BG1, FG3, words 0-3

; Lay the loading level's row over the four files in $04-$07, when the
; load is a level's, and square the upload cache with the result whether it
; is or not.
;
; Every upload starts with the four slots' high parts zero -- a tileset's
; files are all stock -- because the cache has to be squared on every load:
; the title screen or the overworld wanting $0A3 where a level left $1A3
; is a different file the low bytes alone would call the same.
;
; The row is laid over only when game mode $12 is the caller -- the one
; caller of the uploader that is a level being prepared; the title screen,
; the credits' Yoshi's House and the enemy rollcall prepare levels under
; other modes and keep their tilesets' files, as do the cutscenes and the
; overworld, whose rows ($10-$19) no header can name -- and the row is one
; a header can name, which keeps a Mode 7 room's sprite row ($12, $13, $18)
; exactly as it was. Y is four past the row's first entry when the loop is
; done, so $44 is the first row past a header's sixteen. The level number
; is read where SMW_LevelNumberStash_Store left it, times thirty-two for
; the rows, plus the half; the row's address goes in $00-$02, which the
; decompressor sets before it reads and nothing reads in between, and Y
; walks the half's four words while X walks $07 down to $04: a word that is
; not $FFFF replaces the list's file, its low byte into $04-$07 and its
; high part beside it. $0E-$0F is scratch the uploader sets before it
; reads and its caller has finished with.
SMW_LevelGraphics_Overlay:
	STA.b !RAM_SMW_Misc_ScratchRAM0E		;> The row's half
	STX.b !RAM_SMW_Misc_ScratchRAM0F		;> The cache's half
	LDA.b #$00
	LDX.b #$03
.Stock:
	STA.l !RAM_SMW_LevelGraphics_SlotFilesHi,x	;> A tileset's file is a stock one
	DEX
	BPL.b .Stock
	CPY.b #$44
	BCS.b .Cache					;> Not a header's row
	LDA.l !RAM_SMW_Misc_GameMode
	CMP.b #!Define_SMW_GameMode12_PrepareLevel
	BNE.b .Screen					;> Not a level being prepared
	REP.b #$30					; AXY->16
	LDA.l !RAM_SMW_LevelNumberStash_LoadedLevel
	AND.w #$01FF
	ASL						;\ Times thirty-two: the
	ASL						;| rows are sixteen words, and
	ASL						;| the level is below $200 so
	ASL						;| no shift carries and no ADC
	ASL						;/ needs a CLC
	ADC.w #SMW_LevelGraphics_Rows
	STA.b !RAM_SMW_Misc_ScratchRAM00
	LDA.b !RAM_SMW_Misc_ScratchRAM0E
	AND.w #$00FF
	ADC.b !RAM_SMW_Misc_ScratchRAM00
	STA.b !RAM_SMW_Misc_ScratchRAM00		;> The half's first word
	SEP.b #$20					; A->8
	LDA.b #SMW_LevelGraphics_Rows>>16
	STA.b !RAM_SMW_Misc_ScratchRAM02
	LDY.w #$0000
	LDX.w #$0003
.Slot:
	REP.b #$20					; A->16
	LDA.b [!RAM_SMW_Misc_ScratchRAM00],y
	JSR.w SMW_LevelGraphics_Format
	CMP.w #!Define_SMW_LevelGraphics_SlotFormats
	BCS.b .Keep					;> $FFFF, no file, or not a slot's: the tileset's
	LDA.b [!RAM_SMW_Misc_ScratchRAM00],y
	SEP.b #$20					; A->8
	STA.b !RAM_SMW_Misc_ScratchRAM04,x		;> The low byte, where the uploader reads it
	XBA
	STA.l !RAM_SMW_LevelGraphics_SlotFilesHi,x	;> and the high part beside it
.Keep:
	INY
	INY
	DEX
	BPL.b .Slot
	SEP.b #$30					; AXY->8
	JSR.w SMW_LevelGraphics_Square
	LDA.b !RAM_SMW_Misc_ScratchRAM0E		;\ The layer half, the later of the
	BNE.b .Done					;/ two, settles the animated tiles
	JSR.w SMW_LevelGraphics_Animated
.Done:
	SEP.b #$30					; AXY->8, as the hook found them
	RTL

; A header's row under another game mode is a level drawn as some other
; screen -- the title, the credits' Yoshi's House, the enemy rollcall --
; which animates its tiles out of the same buffer: the tilesets' files, and
; the game's own animated tiles back if a level left its own there.
.Screen:
	JSR.w SMW_LevelGraphics_Square
	LDA.b !RAM_SMW_Misc_ScratchRAM0E
	BNE.b .Return
	JSR.w SMW_LevelGraphics_GameAnimated
	SEP.b #$30					; AXY->8
.Return:
	RTL

.Cache:
	JSR.w SMW_LevelGraphics_Square
	RTL

; Square the upload cache's half $0F names with the four files in $04-$07
; and their high parts. Entered and left with AXY 8-bit. A slot whose
; cached high part is the wanted one is left to the stock compare of the
; low bytes; one whose high part differs takes the wanted high part and a
; low byte that is the wanted one complemented, which the stock compare
; cannot mistake for the file, so the slot is uploaded and the stock loop
; then writes the low byte the slot really holds. The cache's two halves
; are four bytes apart in both places, the low bytes and the high parts,
; so one index walks both: Y the slot, X the slot plus the half.
SMW_LevelGraphics_Square:
	LDA.b !RAM_SMW_Misc_ScratchRAM0F
	CLC
	ADC.b #$03
	TAX
	LDY.b #$03
.Pair:
	PHX
	TYX
	LDA.l !RAM_SMW_LevelGraphics_SlotFilesHi,x	;> The wanted high part
	PLX
	CMP.l !RAM_SMW_LevelGraphics_LoadedSpriteFilesHi,x
	BEQ.b .Same
	STA.l !RAM_SMW_LevelGraphics_LoadedSpriteFilesHi,x
	LDA.w !RAM_SMW_Misc_ScratchRAM04,y
	EOR.b #$FF					;> A low byte that is not the wanted one's
	STA.w !RAM_SMW_Misc_CurrentlyLoadedSpriteGraphicsFiles,x
.Same:
	DEX
	DEY
	BPL.b .Pair
	RTS

; The upload the bank $00 hook at the head of UploadGFXFile lands on, in
; place of its JSL to the decompressor. Entered with AXY 8-bit, Y the
; file's low byte and X the slot from either upload loop -- or anything at
; all from the Layer 3 path, whose credits upload is a stock file and
; whose X is past the slots. The slot's high part goes with it to the
; managed graphics' upload, which returns to UploadGFXFile or past it for
; this JSL.
SMW_LevelGraphics_Upload:
	LDA.b #$00					;> Not a slot: a stock file
	CPX.b #$04
	BCS.b .Number
	LDA.l !RAM_SMW_LevelGraphics_SlotFilesHi,x
.Number:
	JML.l SMW_ManagedGraphics_UploadFile

; HandleMode7BossGFX's "no file", which the bank $00 hook lands here for in
; place of the two loads in front of its store loop: the high parts of all
; four layer slots go to $0F, and the stock loop goes on to store the low
; byte $FF, so the cache holds $FFF, a number no file has. Returns with X
; and A what the displaced loads left in them.
SMW_LevelGraphics_Sentinel:
	LDX.b #$03
	LDA.b #$0F
.Slot:
	STA.l !RAM_SMW_LevelGraphics_LoadedLayerFilesHi,x
	DEX
	BPL.b .Slot
	LDX.b #$03					;\ The displaced loads
	LDA.b #$FF					;/
	RTL

; The animated tiles the loading level asks for: the file its row's AN2
; word names, in the buffer the frame DMAs come out of, or the game's own
; GFX33 -- for $FFFF, and for a word naming no file the table has a stream
; for or a file of neither animated shape. Reached from the layer half of
; the overlay above, so what that half established holds -- the load is a
; level being prepared, and the level number is the one the stash kept.
; Entered with AXY 8-bit, and leaves them so. SMW_LevelGraphics_GameAnimated
; is the same for a screen that is not a level, which always wants GFX33.
;
; A 3bpp file is what DecompressGFX32And33 (Banks/Bank00.asm) does again,
; for another file: the file into the staging area at $7E2000 -- its format
; byte is what sends it there rather than to the decompression buffer,
; which is $C00 bytes and could not hold it -- then the 3bpp-to-4bpp
; expansion out of there into AnimatedTiles, working backwards so the
; growing output never overruns the input it is still reading, and then
; GFX32 decompressed back over the staging area, which is where the
; player's graphics live and what the expansion borrowed the room from. The
; player's tiles are DMA'd out of that area every frame, so a frame landing
; in the middle of this would draw the wrong ones; the screen is blanked for
; the whole of a level's preparation and the frame after this is right
; again, which is the same trade the boot routine makes.
;
; A 4bpp file is already the buffer's shape, and its format byte sends it
; straight into AnimatedTiles: the buffer is cleared first, since the
; decompressor says nowhere how long a file came out, so the tiles past a
; file shorter than $3000 bytes are blank rather than whatever the buffer
; held, and the staging area is never touched. All of it goes through
; SMW_ManagedGraphics_Decompress, which takes the file's whole number.
SMW_LevelGraphics_Animated:
	REP.b #$30					; AXY->16
	LDA.l !RAM_SMW_LevelNumberStash_LoadedLevel
	AND.w #$01FF
	ASL						;\ The level's row, times
	ASL						;| thirty-two as the overlay
	ASL						;| makes it
	ASL						;|
	ASL						;|
	TAX						;/
	LDA.l SMW_LevelGraphics_Rows+$14,x		;> AN2, the row's eleventh word
	STA.b !RAM_SMW_Misc_ScratchRAM0E
	JSR.w SMW_LevelGraphics_Format
	CMP.w #!Define_SMW_LevelGraphics_AnimatedFormat3BPP
	BEQ.b SMW_LevelGraphics_AnimatedLoad
	CMP.w #!Define_SMW_LevelGraphics_AnimatedFormat4BPP
	BEQ.b SMW_LevelGraphics_AnimatedLoad		;> Else $FFFF, no file, or not an animated one

SMW_LevelGraphics_GameAnimated:
	REP.b #$30					; AXY->16
	LDA.w #$0033					;> The game's own animated tiles
	STA.b !RAM_SMW_Misc_ScratchRAM0E		;> What the buffer should hold

SMW_LevelGraphics_AnimatedLoad:
	LDA.b !RAM_SMW_Misc_ScratchRAM0E
	CMP.l !RAM_SMW_LevelGraphics_AnimatedFile	;\ What it does hold, if the
	BNE.b .Load					;| record answers for itself:
	EOR.w #$FFFF					;| a file and that file
	CMP.l !RAM_SMW_LevelGraphics_AnimatedFileCheck	;| complemented, and anything
	BEQ.b .Held					;/ else RAM nothing clears
.Load:
	LDA.b !RAM_SMW_Misc_ScratchRAM0E
	JSR.w SMW_LevelGraphics_Format
	CMP.w #!Define_SMW_LevelGraphics_AnimatedFormat4BPP
	BNE.b .Expand
	LDA.w #$0000					;\ A 4bpp file: the buffer
	LDX.w #$2FFE					;| cleared, so a short file
.Clear:							;| leaves blank tiles behind it
	STA.l !RAM_SMW_Graphics_DecompressedGFX33,x	;|
	DEX						;|
	DEX						;|
	BPL.b .Clear					;/
	LDX.b !RAM_SMW_Misc_ScratchRAM0E		;\ ...and the file decompressed
	SEP.b #$20					;| straight into it
	JSL.l SMW_ManagedGraphics_Decompress		;/
	BRA.b .Record
.Expand:
	LDX.b !RAM_SMW_Misc_ScratchRAM0E		;\ The file, into the
	SEP.b #$20					;| staging area
	JSL.l SMW_ManagedGraphics_Decompress		;/
	LDA.b #!RAM_SMW_Graphics_DecompressedGFX33>>16	;\ The expansion's destination:
	STA.b !RAM_SMW_Misc_ScratchRAM8F		;/ its bank, then its last word
	REP.b #$30					; AXY->16
	LDA.w #!RAM_SMW_Graphics_DecompressedGFX33+$2FFE
	STA.b !RAM_SMW_Misc_ScratchRAM8D
	LDX.w #$23FF					;> The file's last byte
.Tile:
	LDY.w #$0008					;> The tile's eight bp2 bytes
.Plane2:
	LDA.l !RAM_SMW_Graphics_DecompressedGFX32,x
	AND.w #$00FF					;> and no bp3: the file is 3bpp
	STA.b [!RAM_SMW_Misc_ScratchRAM8D]
	DEX
	DEC.b !RAM_SMW_Misc_ScratchRAM8D
	DEC.b !RAM_SMW_Misc_ScratchRAM8D
	DEY
	BNE.b .Plane2
	LDY.w #$0008					;> The tile's eight bp0/bp1 pairs
.Planes01:
	DEX
	LDA.l !RAM_SMW_Graphics_DecompressedGFX32,x
	STA.b [!RAM_SMW_Misc_ScratchRAM8D]
	DEX
	BMI.b .Player					;> Past the file's first byte
	DEC.b !RAM_SMW_Misc_ScratchRAM8D
	DEC.b !RAM_SMW_Misc_ScratchRAM8D
	DEY
	BNE.b .Planes01
	BRA.b .Tile
.Player:
	SEP.b #$20					; A->8
	LDX.w #$0032					;\ The player's graphics, back
	JSL.l SMW_ManagedGraphics_Decompress		;/ over the staging area
.Record:
	REP.b #$30					; AXY->16
	LDA.b !RAM_SMW_Misc_ScratchRAM0E		;\ The record, now the buffer
	STA.l !RAM_SMW_LevelGraphics_AnimatedFile	;| really holds the file: the
	EOR.w #$FFFF					;| word and its complement, which
	STA.l !RAM_SMW_LevelGraphics_AnimatedFileCheck	;/ is what makes it answerable
.Held:
	SEP.b #$30					; AXY->8
	RTS

; The format byte of file A, entered and left with AXY 16-bit: A the format
; off the managed files table, or !Define_SMW_LevelGraphics_NoFormat for a
; word that names no file -- $FFFF, anything past $FFF, and a number whose
; row the table leaves zero, which is one no fragment added. A stream's
; bank is never $00, so the row's bank byte is what says there is one. X
; and Y are kept.
SMW_LevelGraphics_Format:
	CMP.w #!Define_SMW_ManagedGraphicsFileRows
	BCS.b .None
	PHX
	ASL						;\ The row: four bytes
	ASL						;| a file
	TAX						;/
	LDA.l SMW_ManagedGraphics_Files+$02,x		;> The stream's bank, then the format
	PLX
	BIT.w #$00FF
	BEQ.b .None					;> No stream
	XBA
	AND.w #$00FF
	RTS
.None:
	LDA.w #!Define_SMW_LevelGraphics_NoFormat
	RTS

; Part of the decompressed file into VRAM: A the VRAM word address, Y the
; offset into the file at [$00] -- where the decompression put it -- and X
; the bytes, all 16-bit, as they are left. The channel is the one the stock
; tilemap uploads use, free while the screen is blanked for a load, and the
; data bank is one the registers are seen through.
SMW_LevelGraphics_ToVRAM:
	STA.w !REGISTER_VRAMAddressLo
	STX.w DMA[!Define_SMW_TilemapUploadDMAChannel].SizeLo
	TYA
	CLC
	ADC.b !RAM_SMW_Misc_ScratchRAM00
	STA.w DMA[!Define_SMW_TilemapUploadDMAChannel].SourceLo
	LDA.w #((!REGISTER_WriteToVRAMPortLo&$0000FF)<<8)|$01
	STA.w DMA[!Define_SMW_TilemapUploadDMAChannel].Parameters
	SEP.b #$20					; A->8
	LDA.b !RAM_SMW_Misc_ScratchRAM02
	STA.w DMA[!Define_SMW_TilemapUploadDMAChannel].SourceBank
	LDA.b #$80					;> A word at a time
	STA.w !REGISTER_VRAMAddressIncrementValue
	LDA.b #($01<<!Define_SMW_TilemapUploadDMAChannel)
	STA.w !REGISTER_DMAEnable
	REP.b #$20					; A->16
	RTS

; The four Layer 3 graphics slots the load wants, squared with what they
; hold. The bank $00 hook lands here from the tail of
; SMW_ClearLayer3Tilemap, in place of its JSL to the OAM reset, which this
; tail-calls -- so it runs at the start of every load that clears Layer 3,
; with the screen already blanked: every level, and every screen that is
; not one, the overworld, the title, the cutscenes and the credits among
; them. Entered with AXY 8-bit and the data bank $00, and leaves AXY 8-bit.
;
; A level being prepared (game mode $12) wants its row's LG1-LG4 words, a
; word naming no file, or a file that is neither Layer 3 tiles nor one of
; GFX28-GFX2B, being the stock file; everything else wants GFX28-GFX2B, the
; stock game's four. So a level's own tiles never outlive the level: the
; next load of anything else puts the game's own back before that screen
; draws, and before the credits put their letters over part of them. A
; slot whose record already says it holds the file is left alone -- every
; load of a screen after another that wanted the stock four -- and one that
; does not is decompressed into the buffer and uploaded whole, $800 bytes.
; The buffer is cleared first, as the decompressor says nowhere how long a
; file came out, so the tiles past a file shorter than that are blank. A
; level's own slot is never found held: game mode $10 clears Layer 3 ahead
; of every level load, and wants the stock four, so each own slot costs a
; restore and a reload -- two decompressions and two $800-byte uploads --
; at every load of a level that names it, with the screen blanked.
;
; The record is a word and its complement per slot, for the reason the
; animated tiles' is: nothing clears the RAM it is in. It is never wrong
; for long: the Nintendo Presents load clears Layer 3 too, so power-on and
; a reset both put the stock four in and the record with them, and the two
; stock uploads that write this VRAM without it -- the boot's and the
; credits' Yoshi's House, SMW_UploadGraphicsFiles_Layer3 -- write the stock
; four over a record that already says so. The one write the record does
; not see is SMW_UploadBigLayer3LettersToVRAM, the letters of the credits'
; cutscene (game mode $19) and of The End, over the second half of LG2
; under a record that says GFX29; every screen after either wants the stock
; four, so none reloads LG2, which is the stock game's own state there, and
; the game reaches no level again before a reset puts the four back.
SMW_LevelGraphics_Layer3Tiles:
	REP.b #$30					; AXY->16
	LDA.w #$0000					;\ No screen is a compact level
	STA.l !RAM_SMW_LevelGraphics_Compact		;| until its preparation says so
	STA.l !RAM_SMW_LevelGraphics_CompactCheck	;/
	LDX.w #$0006					;> LG4, two bytes a slot, down to LG1
.Slot:
	TXA						;\ The stock file: GFX28 for LG1
	LSR						;| and the next three after it
	ADC.w #!Define_SMW_LevelGraphics_StockLayer3File	;/ (the LSR of an even X leaves no carry)
	STA.b !RAM_SMW_Misc_ScratchRAM0E		;> What the slot should hold
	LDA.l !RAM_SMW_Misc_GameMode
	AND.w #$00FF
	CMP.w #!Define_SMW_GameMode12_PrepareLevel
	BNE.b .Wanted					;> Not a level: the stock file
	PHX
	LDA.l !RAM_SMW_LevelNumberStash_LoadedLevel
	AND.w #$01FF
	ASL						;\ The level's row, times
	ASL						;| thirty-two, plus the slot
	ASL						;|
	ASL						;|
	ASL						;|
	STA.b !RAM_SMW_Misc_ScratchRAM0C		;|
	TXA						;|
	CLC						;|
	ADC.b !RAM_SMW_Misc_ScratchRAM0C		;|
	TAX						;/
	LDA.l SMW_LevelGraphics_Rows+$16,x		;> LG1-LG4, the row's twelfth word on
	PLX
	STA.b !RAM_SMW_Misc_ScratchRAM0C
	SEC						;\ One of the game's own four
	SBC.w #!Define_SMW_LevelGraphics_StockLayer3File	;| is taken as it is
	CMP.w #$0004					;|
	BCC.b .Own					;/
	LDA.b !RAM_SMW_Misc_ScratchRAM0C
	JSR.w SMW_LevelGraphics_Format
	CMP.w #!Define_SMW_LevelGraphics_Layer3TilesFormat
	BNE.b .Wanted					;> $FFFF, no file, or not Layer 3 tiles: the stock file
.Own:
	LDA.b !RAM_SMW_Misc_ScratchRAM0C
	STA.b !RAM_SMW_Misc_ScratchRAM0E
.Wanted:
	LDA.b !RAM_SMW_Misc_ScratchRAM0E
	CMP.l !RAM_SMW_LevelGraphics_Layer3Files,x	;\ What the slot holds, if the
	BNE.b .Load					;| record answers for itself
	EOR.w #$FFFF					;|
	CMP.l !RAM_SMW_LevelGraphics_Layer3FilesCheck,x	;|
	BEQ.b .Next					;/
.Load:
	JSR.w SMW_LevelGraphics_Layer3Upload
	LDA.b !RAM_SMW_Misc_ScratchRAM0E		;\ The record, now the slot
	STA.l !RAM_SMW_LevelGraphics_Layer3Files,x	;| holds the file
	EOR.w #$FFFF					;|
	STA.l !RAM_SMW_LevelGraphics_Layer3FilesCheck,x	;/
.Next:
	DEX
	DEX
	BPL.b .Slot
	SEP.b #$30					; AXY->8, as the hook found them
	JML.l !RAM_SMW_Sprites_ResetSpriteOAMRt		;> The displaced call, whose RTL returns to the hook's caller

; File $0E into Layer 3 graphics slot X -- two bytes a slot, LG1 at 0 -- the
; whole $800 bytes, out of the buffer cleared first. AXY 16-bit in and out,
; X kept.
SMW_LevelGraphics_Layer3Upload:
	PHX
	LDA.w #$0000					;\ The buffer cleared, so a short
	LDX.w #!Define_SMW_LevelGraphics_Layer3TileBytes-$02	;| file leaves blank tiles
.Clear:							;| behind it
	STA.l !RAM_SMW_Graphics_GraphicDecompressionBuffer,x	;|
	DEX						;|
	DEX						;|
	BPL.b .Clear					;/
	LDX.b !RAM_SMW_Misc_ScratchRAM0E		;\ The file, into the buffer
	SEP.b #$20					;|
	JSL.l SMW_ManagedGraphics_Decompress		;/
	REP.b #$30					; AXY->16
	PLX
	TXA						;\ Its slot: Layer 3's tile base
	XBA						;| and $400 words a slot, which
	ASL						;| is the slot's two bytes times
	ORA.w #!VRAM_SMW_Layer3GFXVRAMLocation		;/ $200
	PHX
	LDY.w #$0000
	LDX.w #!Define_SMW_LevelGraphics_Layer3TileBytes
	JSR.w SMW_LevelGraphics_ToVRAM
	PLX
	RTS

; The loading level's Layer 3 image: its own tilemap, when its row names
; one, or the image the stock load picked. The bank $00 hook lands here, in
; place of the read and the branch in SMW_InitializeLevelLayer3 that decide
; whether that image is uploaded, entered by JML with AXY 8-bit and the
; data bank mirroring work RAM. Under the extended level header the level's
; Layer 3 settings are applied first, exactly as that feature's own stub
; applies them (Config/Layer3Settings.asm), since this hook stands where
; that one would.
;
; Only a level being prepared (game mode $12) has a tilemap of its own:
; the title and the credits' Yoshi's House prepare levels too, and keep
; their images. A level's LT3 word that names a Layer 3 tilemap file is
; decompressed -- its format byte sends it to the Layer 3 tilemap buffer in
; bank $7F, since it is up to $2000 bytes, more than the decompression
; buffer, and the staging area would cost the player's graphics a second
; decompression; the buffer is blanked first, since the decompressor says
; nowhere how long a file came out -- and uploaded to Layer 3's tilemap, in the size and at
; the start the word's high bits give, and the stock image is skipped. Everything the stock load decided about the image
; stands: a tide keeps its rising and falling water and its interaction, a
; background its scroll, so the tilemap replaces the picture and nothing
; else. Scratch $00 and $01 hold the image's index for the stock upload and
; are touched only where there is no stock upload.
SMW_LevelGraphics_Layer3Map:
if !Define_SMW_ExtendedLevelHeader == !TRUE
	JSL.l SMW_Layer3Settings_Apply
else
	NOP #4						;> The call's four bytes, so the block is one size whatever else is on
endif
	JSR.w SMW_LevelGraphics_CompactSlots		;> A compact level's BG2 and BG3
	LDA.l !RAM_SMW_Misc_GameMode
	CMP.b #!Define_SMW_GameMode12_PrepareLevel
	BNE.b .Image					;> Not a level: the stock image
	REP.b #$30					; AXY->16
	LDA.l !RAM_SMW_LevelNumberStash_LoadedLevel
	AND.w #$01FF
	ASL						;\ The level's row, times
	ASL						;| thirty-two
	ASL						;|
	ASL						;|
	ASL						;|
	TAX						;/
	LDA.l SMW_LevelGraphics_Rows+$1E,x		;> LT3, the row's sixteenth word
	STA.b !RAM_SMW_Misc_ScratchRAM0C
	CMP.w #$FFFF
	BEQ.b .Stock					;> None
	AND.w #!Define_SMW_LevelGraphics_TilemapFileMask
	STA.b !RAM_SMW_Misc_ScratchRAM0E
	JSR.w SMW_LevelGraphics_Format
	CMP.w #!Define_SMW_LevelGraphics_TilemapFormat
	BNE.b .Stock					;> No file, or not a tilemap: the stock image
	LDA.w #!Define_SMW_LevelGraphics_Layer3BlankEntry	;\ The buffer blanked, so a
	LDX.w #$1FFE					;| file shorter than the size
.Clear:							;| its word names uploads blank
	STA.l !RAM_SMW_Graphics_Layer3TilemapBuffer,x	;| entries past its end
	DEX						;|
	DEX						;|
	BPL.b .Clear					;/
	LDX.b !RAM_SMW_Misc_ScratchRAM0E		;\ The file, into the tilemap
	SEP.b #$20					;| buffer
	JSL.l SMW_ManagedGraphics_Decompress		;/
	REP.b #$30					; AXY->16
	LDA.b !RAM_SMW_Misc_ScratchRAM0C		;\ The size: ss, two bytes an
	AND.w #!Define_SMW_LevelGraphics_TilemapSize	;| entry
	XBA						;|
	LSR						;|
	LSR						;|
	LSR						;|
	TAX						;|
	LDA.l .Sizes,x					;/
	TAX
	LDY.w #$0000					;\ W: from the map's first row
	LDA.w #!VRAM_SMW_Layer3TilemapVRAMLocation	;|
	BIT.b !RAM_SMW_Misc_ScratchRAM0C		;|
	BVS.b .Upload					;/
	TXA						;\ ...or past the status bar's
	SEC						;| five rows, in the file and
	SBC.w #!Define_SMW_LevelGraphics_StatusBarBytes	;| in the map alike
	TAX						;|
	LDY.w #!Define_SMW_LevelGraphics_StatusBarBytes	;|
	LDA.w #!VRAM_SMW_Layer3TilemapVRAMLocation+(!Define_SMW_LevelGraphics_StatusBarBytes/2)	;/
.Upload:
	JSR.w SMW_LevelGraphics_ToVRAM
	SEP.b #$30					; AXY->8
	JML.l SMW_InitializeLevelLayer3_Return00A044	;> ...and no stock image

.Stock:
	SEP.b #$30					; AXY->8
.Image:
	LDA.w !RAM_SMW_Misc_LevelLayer3Settings	;\ The displaced read and branch:
	BNE.b .UploadStock					;| a level with no Layer 3 image
	JML.l SMW_InitializeLevelLayer3_Return00A044	;/ uploads none
.UploadStock:
	JML.l SMW_InitializeLevelLayer3_UploadImage

; The tilemap's size in bytes, by ss.
.Sizes:
	dw $2000,$1000,$0800

;#############################################################################################################
;# A compact level: BG2 and BG3, and the layer tilemaps they displace.
;#############################################################################################################

; Whether a compact level is up: carry set if so, clear otherwise. A word
; and its complement, since the RAM is never cleared by the boot and the
; NMI asks from the first frame on. Entered by JSL from either CPU at
; either width; every register and width is kept.
SMW_LevelGraphics_IsCompact:
	PHP
	REP.b #$20					; A->16
	PHA
	LDA.l !RAM_SMW_LevelGraphics_Compact
	BEQ.b .No
	EOR.l !RAM_SMW_LevelGraphics_CompactCheck
	CMP.w #$FFFF
	BNE.b .No
	PLA
	PLP
	SEC
	RTL
.No:
	PLA
	PLP
	CLC
	RTL

; The kinds of each level mode's two layers, Layer 1's in the low nibble
; and Layer 2's in the high, for the modes a compact level may be in: 1 a
; layer of horizontal-level objects, 2 of vertical-level objects, 3 the
; background. Zero for a mode that is never compact: the four modes the
; game marks unusable that pair the two layouts ($03-$06), the boss rooms
; ($09, $0B, $10) -- three of them Mode 7, where VRAM is another shape --
; and the modes the game cannot load, $12-$1D.
SMW_LevelGraphics_CompactModes:
	db $31,$11,$11,$00,$00,$00,$00,$22	; 00-07
	db $22,$00,$32,$00,$31,$32,$31,$11	; 08-0F
	db $00,$31,$00,$00,$00,$00,$00,$00	; 10-17
	db $00,$00,$00,$00,$00,$00,$31,$11	; 18-1F

; Where each layer's compact tilemap is, by layer.
SMW_LevelGraphics_CompactMaps:
	dw !Define_SMW_LevelGraphics_CompactMap1,!Define_SMW_LevelGraphics_CompactMap2

; The hook in SMW_GameMode12_PrepareLevel lands here by JSL, in place of
; the call to SMW_InitializeLevelLayer1And2Tilemaps -- after the stock PPU
; setup, before the graphics upload. The decision is made here for every
; level prepared, and the stock draw runs whatever it is: a level that is
; not compact is exactly the stock one. A compact level has its Layer 2
; background copied out of the buffer the upload is about to overrun, the
; two tilemap registers moved to the compact maps, and its window drawn
; over what the stock draw left there. Entered with any widths; leaves
; them, and the data bank, as it found them.
SMW_LevelGraphics_PrepareLayers:
	PHP
	PHB
	SEP.b #$30					; AXY->8
	LDA.b #$00					;\ The data bank the stock
	PHA						;| RAM and the registers are
	PLB						;/ seen through
	JSR.w SMW_LevelGraphics_Decide
	JSL.l SMW_InitializeLevelLayer1And2Tilemaps_Main
	JSL.l SMW_LevelGraphics_IsCompact
	BCC.b .Return
	SEP.b #$30					; AXY->8
	LDA.b #!Define_SMW_LevelGraphics_CompactBG1SC
	STA.w !REGISTER_BG1AddressAndSize
	LDA.b #!Define_SMW_LevelGraphics_CompactBG2SC
	STA.w !REGISTER_BG2AddressAndSize
	REP.b #$30					; AXY->16
	LDX.w #$0000
	JSR.w SMW_LevelGraphics_DrawLayer
	LDX.w #$0002
	JSR.w SMW_LevelGraphics_DrawLayer
.Return:
	PLB
	PLP
	RTL

; Whether the level being prepared is compact, written for the frame code
; and the NMI: a level (game mode $12) in a mode that may be, whose row
; names a 4bpp file in BG2 or BG3 -- words 4 and 5, each read through
; SMW_LevelGraphics_Format, so a word naming no file or a file of another
; shape is no BG2 or BG3. Otherwise not compact. A compact level's
; background is copied here too. AXY 8-bit in, the data bank $00.
SMW_LevelGraphics_Decide:
	REP.b #$30					; AXY->16
	LDA.w #$0000
	STA.l !RAM_SMW_LevelGraphics_Compact		;\ Not compact until shown
	STA.l !RAM_SMW_LevelGraphics_CompactCheck	;/ otherwise
	SEP.b #$20					; A->8
	LDA.l !RAM_SMW_Misc_GameMode
	CMP.b #!Define_SMW_GameMode12_PrepareLevel
	BNE.b .Early
	REP.b #$20					; A->16
	LDA.w !RAM_SMW_Misc_LevelModeSetting
	AND.w #$001F
	TAX
	LDA.l SMW_LevelGraphics_CompactModes,x
	AND.w #$00FF
	BNE.b .Mode					;> Else a mode that is never compact
.Early:
	JMP.w .Return
.Mode:
	STA.b !RAM_SMW_Misc_ScratchRAM0E
	LDA.l !RAM_SMW_LevelNumberStash_LoadedLevel
	AND.w #$01FF
	ASL						;\ The level's row, times
	ASL						;| thirty-two
	ASL						;|
	ASL						;|
	ASL						;|
	TAX						;/
	LDA.l SMW_LevelGraphics_Rows+$08,x		;> BG2, the row's fifth word
	JSR.w SMW_LevelGraphics_Format
	CMP.w #!Define_SMW_LevelGraphics_SlotFormat4BPP
	BEQ.b .Compact
	LDA.l SMW_LevelGraphics_Rows+$0A,x		;> BG3, the sixth
	JSR.w SMW_LevelGraphics_Format
	CMP.w #!Define_SMW_LevelGraphics_SlotFormat4BPP
	BNE.b .Return
.Compact:
	LDA.b !RAM_SMW_Misc_ScratchRAM0E
	AND.w #$000F
	STA.l !RAM_SMW_LevelGraphics_CompactKinds
	LDA.b !RAM_SMW_Misc_ScratchRAM0E
	LSR
	LSR
	LSR
	LSR
	STA.l !RAM_SMW_LevelGraphics_CompactKinds+$02
	CMP.w #!Define_SMW_LevelGraphics_KindBackground
	BNE.b .Palette
	LDX.w #!Define_SMW_LevelGraphics_BackgroundBytes-$02	;\ The background's numbers,
.Copy:								;| before the upload's 4bpp
	LDA.l !RAM_SMW_Blocks_Layer2TilesLo,x				;| files overrun the buffer
	STA.l !RAM_SMW_LevelGraphics_CompactBackgroundLo,x		;| they are in
	LDA.l !RAM_SMW_Blocks_Layer2TilesHi,x				;|
	STA.l !RAM_SMW_LevelGraphics_CompactBackgroundHi,x		;|
	DEX								;|
	DEX								;|
	BPL.b .Copy							;/
if !Define_SMW_CustomTiles == !TRUE
	LDA.l !RAM_SMW_CustomTiles_BackgroundHalf	;\ ...and their shape: a paged background's
	NOP #2						;/ thirty-two rows (Config/CustomTiles.asm)
else
	LDA.w #!Define_SMW_LevelGraphics_BackgroundHalf	;\ ...and their shape, the stock
	NOP #3						;/ background's
endif
	STA.l !RAM_SMW_LevelGraphics_CompactBackgroundHalf
.Palette:
	LDA.w #$0000					;\ Layer 1 draws its tiles as
	STA.l !RAM_SMW_LevelGraphics_CompactPalette	;/ they are
	TAY						;\ Layer 2's objects take the
	LDA.l !RAM_SMW_LevelGraphics_CompactKinds+$02	;| palette bit the stock
	CMP.w #!Define_SMW_LevelGraphics_KindBackground	;| builders give them under
	BEQ.b .Layer2					;| tileset $03, and the
	SEP.b #$20					;| background none
	LDA.w !RAM_SMW_Misc_LevelTilesetSetting		;|
	CMP.b #$03					;|
	REP.b #$20					;|
	BNE.b .Layer2					;|
	LDY.w #$1000					;|
.Layer2:						;|
	TYA						;|
	STA.l !RAM_SMW_LevelGraphics_CompactPalette+$02	;/
	LDA.b !RAM_SMW_Misc_ScratchRAM0E		;\ ...and the decision, last
	STA.l !RAM_SMW_LevelGraphics_Compact		;|
	EOR.w #$FFFF					;|
	STA.l !RAM_SMW_LevelGraphics_CompactCheck	;/
.Return:
	SEP.b #$30					; AXY->8
	RTS

; The whole window of layer X, 0 or 2, drawn and uploaded at once, with the
; screen blanked: the window placed on the layer's camera, and its sixteen
; rows built and sent one at a time. A layer of no kind is left alone. AXY
; 16-bit, the data bank $00; X kept.
SMW_LevelGraphics_DrawLayer:
	LDA.l !RAM_SMW_LevelGraphics_CompactKinds,x
	BEQ.b .Return
	TXA						;\ The camera's pair: four bytes
	ASL						;| a layer
	TAY						;/
	LDA.w !RAM_SMW_Mirror_CurrentLayer1XPosLo,y
	%SMW_LevelGraphics_Block()
	STA.l !RAM_SMW_LevelGraphics_CompactColumns,x
	LDA.w !RAM_SMW_Mirror_CurrentLayer1YPosLo,y
	%SMW_LevelGraphics_Block()
	STA.l !RAM_SMW_LevelGraphics_CompactRows,x
	SEC
	SBC.w #$0001					;> The window's first row
.Row:
	PHA
	JSR.w SMW_LevelGraphics_BuildRow
	JSR.w SMW_LevelGraphics_SendRow
	PLA
	INC
	PHA
	SEC
	SBC.l !RAM_SMW_LevelGraphics_CompactRows,x
	CMP.w #!Define_SMW_LevelGraphics_WindowBelow+$01
	PLA
	BCC.b .Row
	LDA.w #$0000
	STA.l !RAM_SMW_LevelGraphics_CompactPending,x
.Return:
	RTS

; The frame hook lands here by JSL, in place of the in-level frame's call
; to SMW_CheckIfLevelTilemapsNeedScrollUpdate, with Layer 1 and Layer 2
; already moved for the frame. A level that is not compact is handed to the
; stock routine. A compact one keeps each layer's window on its camera: a
; layer of horizontal-level objects one column a frame, every kind one row
; a frame, each towards where the camera now is, built into the layer's
; own buffers for the NMI to send. A column and a row of one layer may both
; be owed in a frame, and both are built: the window has no row of slack.
; The column is built against the rows the tilemap holds, then the row
; against the new columns, and the NMI sends the column first, so the one
; row the column drew outside the window is the slot the row overwrites. A
; camera that moved further than a row or a column in a frame is caught up
; a step a frame. Entered as the stock routine is; the widths and the data
; bank are kept.
SMW_LevelGraphics_CompactScroll:
	JSL.l SMW_LevelGraphics_IsCompact
	BCS.b .Compact
	JML.l SMW_CheckIfLevelTilemapsNeedScrollUpdate_Main
.Compact:
	PHP
	PHB
	SEP.b #$20					; A->8
	LDA.b #$00
	PHA
	PLB
	REP.b #$30					; AXY->16
if !Define_SMW_LevelDimensions == !TRUE
	LDA.b !RAM_SMW_Mirror_CurrentLayer1YPosLo	;\ The floor table's third entry,
	STA.l !RAM_SMW_LevelDimensions_CameraFloor+$04	;/ which that feature's scroll check keeps current
else
	NOP #6						;> The same six bytes, so the block is one size
endif
	LDX.w #$0000
	JSR.w SMW_LevelGraphics_ScrollLayer
	LDX.w #$0002
	JSR.w SMW_LevelGraphics_ScrollLayer
	PLB
	PLP
	RTL

; One layer's step towards its camera, X the layer, 0 or 2. AXY 16-bit;
; X kept.
SMW_LevelGraphics_ScrollLayer:
	LDA.l !RAM_SMW_LevelGraphics_CompactKinds,x
	BNE.b .Drawn
	RTS
.Drawn:
	CMP.w #!Define_SMW_LevelGraphics_KindHorizontal
	BNE.b .Rows					;> Every other kind is the map's width
	TXA
	ASL
	TAY
	LDA.w !RAM_SMW_Mirror_CurrentLayer1XPosLo,y
	%SMW_LevelGraphics_Block()
	SEC
	SBC.l !RAM_SMW_LevelGraphics_CompactColumns,x
	BEQ.b .Rows
	BMI.b .Left
	LDA.l !RAM_SMW_LevelGraphics_CompactColumns,x	;\ Right: the column entering at
	INC						;| the window's right edge
	STA.l !RAM_SMW_LevelGraphics_CompactColumns,x	;|
	CLC						;|
	ADC.w #!Define_SMW_LevelGraphics_WindowRight	;/
	BRA.b .Column
.Left:
	LDA.l !RAM_SMW_LevelGraphics_CompactColumns,x	;\ Left: at its left edge
	DEC						;|
	STA.l !RAM_SMW_LevelGraphics_CompactColumns,x	;|
	SEC						;|
	SBC.w #!Define_SMW_LevelGraphics_WindowLeft	;/
.Column:
	JSR.w SMW_LevelGraphics_BuildColumn
	LDA.l !RAM_SMW_LevelGraphics_CompactPending,x
	ORA.w #$0001
	STA.l !RAM_SMW_LevelGraphics_CompactPending,x
.Rows:
	TXA
	ASL
	TAY
	LDA.w !RAM_SMW_Mirror_CurrentLayer1YPosLo,y
	%SMW_LevelGraphics_Block()
	SEC
	SBC.l !RAM_SMW_LevelGraphics_CompactRows,x
	BEQ.b .Return
	BMI.b .Up
	LDA.l !RAM_SMW_LevelGraphics_CompactRows,x	;\ Down: the row entering at the
	INC						;| window's bottom
	STA.l !RAM_SMW_LevelGraphics_CompactRows,x	;|
	CLC						;|
	ADC.w #!Define_SMW_LevelGraphics_WindowBelow	;/
	BRA.b .Row
.Up:
	LDA.l !RAM_SMW_LevelGraphics_CompactRows,x	;\ Up: at its top
	DEC						;|
	STA.l !RAM_SMW_LevelGraphics_CompactRows,x	;|
	SEC						;|
	SBC.w #!Define_SMW_LevelGraphics_WindowAbove	;/
.Row:
	JSR.w SMW_LevelGraphics_BuildRow
	LDA.l !RAM_SMW_LevelGraphics_CompactPending,x
	ORA.w #$0002
	STA.l !RAM_SMW_LevelGraphics_CompactPending,x
.Return:
	RTS

; Layer X's row A (a block row, signed) into its row buffer: the window's
; thirty-two columns in tilemap order -- the tilemap's block column c
; shows the window's column that is c modulo thirty-two -- and the upload
; address, the row modulo sixteen. The buffer is the two tile rows of
; sixty-four tiles, the upper at the front. AXY 16-bit; X kept.
SMW_LevelGraphics_BuildRow:
	STA.l !RAM_SMW_LevelGraphics_CompactWork+$04	;> The row
	JSR.w SMW_LevelGraphics_Begin
	LDA.l !RAM_SMW_LevelGraphics_CompactWork+$04	;\ Sixty-four words a block row
	AND.w #$000F					;|
	ASL						;|
	ASL						;|
	ASL						;|
	ASL						;|
	ASL						;|
	ASL						;|
	CLC						;|
	ADC.l SMW_LevelGraphics_CompactMaps,x		;|
	STA.l !RAM_SMW_LevelGraphics_CompactRowVRAM,x	;/
	LDA.w #$0000					;\ The window's first column: the
	STA.l !RAM_SMW_LevelGraphics_CompactWork+$06	;| map's own for every kind but
	LDA.l !RAM_SMW_LevelGraphics_CompactKinds,x	;| horizontal objects, eight left
	CMP.w #!Define_SMW_LevelGraphics_KindHorizontal	;| of the camera's for those
	BNE.b .First					;|
	LDA.l !RAM_SMW_LevelGraphics_CompactColumns,x	;|
	SEC						;|
	SBC.w #!Define_SMW_LevelGraphics_WindowLeft	;|
	STA.l !RAM_SMW_LevelGraphics_CompactWork+$06	;/
.First:
	LDA.w #$0000
	STA.l !RAM_SMW_LevelGraphics_CompactWork+$02	;> The slot
.Slot:
	SEC						;\ The column this slot shows
	SBC.l !RAM_SMW_LevelGraphics_CompactWork+$06	;|
	AND.w #$001F					;|
	CLC						;|
	ADC.l !RAM_SMW_LevelGraphics_CompactWork+$06	;/
	STA.l !RAM_SMW_LevelGraphics_CompactWork+$08	;> The column
	JSR.w SMW_LevelGraphics_Tile
	TXA						;\ The slot's place: two
	XBA						;| tiles of two bytes, in the
	LSR						;| layer's buffer
	STA.b !RAM_SMW_Misc_ScratchRAM00		;|
	LDA.l !RAM_SMW_LevelGraphics_CompactWork+$02	;|
	ASL						;|
	ASL						;|
	CLC						;|
	ADC.b !RAM_SMW_Misc_ScratchRAM00		;|
	PHX						;|
	TAX						;/
	LDY.w #$0000
	LDA.b [!RAM_SMW_Misc_ScratchRAM0A],y		;\ Top left, bottom left, top
	ORA.b !RAM_SMW_Misc_ScratchRAM02		;| right, bottom right
	STA.l !RAM_SMW_LevelGraphics_CompactRowBuffers,x	;|
	INY						;|
	INY						;|
	LDA.b [!RAM_SMW_Misc_ScratchRAM0A],y		;|
	ORA.b !RAM_SMW_Misc_ScratchRAM02		;|
	STA.l !RAM_SMW_LevelGraphics_CompactRowBuffers+$80,x	;|
	INY						;|
	INY						;|
	LDA.b [!RAM_SMW_Misc_ScratchRAM0A],y		;|
	ORA.b !RAM_SMW_Misc_ScratchRAM02		;|
	STA.l !RAM_SMW_LevelGraphics_CompactRowBuffers+$02,x	;|
	INY						;|
	INY						;|
	LDA.b [!RAM_SMW_Misc_ScratchRAM0A],y		;|
	ORA.b !RAM_SMW_Misc_ScratchRAM02		;|
	STA.l !RAM_SMW_LevelGraphics_CompactRowBuffers+$82,x	;/
	PLX
	LDA.l !RAM_SMW_LevelGraphics_CompactWork+$02
	INC
	STA.l !RAM_SMW_LevelGraphics_CompactWork+$02
	CMP.w #$0020
	BCC.b .Slot
	RTS

; Layer X's column A (a block column, signed) into its column buffer: the
; window's sixteen rows in tilemap order -- the tilemap's block row r shows
; the window's row that is r modulo sixteen -- and the upload address, the
; column modulo thirty-two. The buffer is the two tile columns of
; thirty-two tiles, the left at the front. AXY 16-bit; X kept.
SMW_LevelGraphics_BuildColumn:
	STA.l !RAM_SMW_LevelGraphics_CompactWork+$08	;> The column
	JSR.w SMW_LevelGraphics_Begin
	LDA.l !RAM_SMW_LevelGraphics_CompactWork+$08	;\ Two words a block column,
	AND.w #$000F					;| and the right tilemap screen
	ASL						;| for the second sixteen
	STA.b !RAM_SMW_Misc_ScratchRAM00		;|
	LDA.l !RAM_SMW_LevelGraphics_CompactWork+$08	;|
	AND.w #$0010					;|
	BEQ.b .Left					;|
	LDA.w #$0400					;|
.Left:							;|
	ORA.b !RAM_SMW_Misc_ScratchRAM00		;|
	CLC						;|
	ADC.l SMW_LevelGraphics_CompactMaps,x		;|
	STA.l !RAM_SMW_LevelGraphics_CompactColumnVRAM,x	;/
	LDA.l !RAM_SMW_LevelGraphics_CompactRows,x	;\ The window's first row
	SEC						;|
	SBC.w #!Define_SMW_LevelGraphics_WindowAbove	;|
	STA.l !RAM_SMW_LevelGraphics_CompactWork+$06	;/
	LDA.w #$0000
	STA.l !RAM_SMW_LevelGraphics_CompactWork+$02	;> The slot
.Slot:
	SEC						;\ The row this slot shows
	SBC.l !RAM_SMW_LevelGraphics_CompactWork+$06	;|
	AND.w #$000F					;|
	CLC						;|
	ADC.l !RAM_SMW_LevelGraphics_CompactWork+$06	;/
	STA.l !RAM_SMW_LevelGraphics_CompactWork+$04	;> The row
	JSR.w SMW_LevelGraphics_Tile
	TXA						;\ The slot's place: two
	XBA						;| tiles of two bytes down the
	LSR						;| layer's buffer
	LSR						;|
	STA.b !RAM_SMW_Misc_ScratchRAM00		;|
	LDA.l !RAM_SMW_LevelGraphics_CompactWork+$02	;|
	ASL						;|
	ASL						;|
	CLC						;|
	ADC.b !RAM_SMW_Misc_ScratchRAM00		;|
	PHX						;|
	TAX						;/
	LDY.w #$0000
	LDA.b [!RAM_SMW_Misc_ScratchRAM0A],y		;\ Top left, bottom left, top
	ORA.b !RAM_SMW_Misc_ScratchRAM02		;| right, bottom right
	STA.l !RAM_SMW_LevelGraphics_CompactColumnBuffers,x	;|
	INY						;|
	INY						;|
	LDA.b [!RAM_SMW_Misc_ScratchRAM0A],y		;|
	ORA.b !RAM_SMW_Misc_ScratchRAM02		;|
	STA.l !RAM_SMW_LevelGraphics_CompactColumnBuffers+$02,x	;|
	INY						;|
	INY						;|
	LDA.b [!RAM_SMW_Misc_ScratchRAM0A],y		;|
	ORA.b !RAM_SMW_Misc_ScratchRAM02		;|
	STA.l !RAM_SMW_LevelGraphics_CompactColumnBuffers+$40,x	;|
	INY						;|
	INY						;|
	LDA.b [!RAM_SMW_Misc_ScratchRAM0A],y		;|
	ORA.b !RAM_SMW_Misc_ScratchRAM02		;|
	STA.l !RAM_SMW_LevelGraphics_CompactColumnBuffers+$42,x	;/
	PLX
	LDA.l !RAM_SMW_LevelGraphics_CompactWork+$02
	INC
	STA.l !RAM_SMW_LevelGraphics_CompactWork+$02
	CMP.w #$0010
	BCC.b .Slot
	RTS

; What both builders set up for layer X before their first block: the
; palette bits in $02, and no screen yet in the pointers. AXY 16-bit; X
; kept.
SMW_LevelGraphics_Begin:
	LDA.l !RAM_SMW_LevelGraphics_CompactPalette,x
	STA.b !RAM_SMW_Misc_ScratchRAM02
	LDA.w #$FFFF
	STA.l !RAM_SMW_LevelGraphics_CompactWork+$0A	;> No screen in the pointers
	RTS

; The definition of layer X's block at column Work+$08 and row Work+$04,
; both signed, into the pointer at $0A-$0C, the eight bytes the builders
; copy. A block outside the layer is the blank tile. AXY 16-bit; X kept,
; A and Y not.
SMW_LevelGraphics_Tile:
	LDA.l !RAM_SMW_LevelGraphics_CompactKinds,x
	CMP.w #!Define_SMW_LevelGraphics_KindBackground
	BNE.b .Objects
	JMP.w SMW_LevelGraphics_BackgroundTile
.Blank:
	LDA.w #!Define_SMW_LevelGraphics_CompactBlank
	JMP.w SMW_LevelGraphics_Definition
.Objects:
	CMP.w #!Define_SMW_LevelGraphics_KindVertical
	BEQ.b .Vertical
	LDA.w #!Define_SMW_LevelGraphics_Layer1Columns	;\ Horizontal objects: thirty-two
	CPX.w #$0000					;| screens across for Layer 1,
	BEQ.b .Width					;| sixteen for Layer 2's...
	LSR						;|
.Width:							;|
	CMP.l !RAM_SMW_LevelGraphics_CompactWork+$08	;| (unsigned, so a column left
	BCC.b .Blank					;| of the level is past it too)
	BEQ.b .Blank					;/
	LDA.l !RAM_SMW_LevelGraphics_CompactWork+$04	;\ ...and the level's height down
	BMI.b .Blank					;| (a row above the top is not
	ASL						;| in it either)
	ASL						;|
	ASL						;|
	ASL						;|
	STA.b !RAM_SMW_Misc_ScratchRAM0E		;|
	JSR.w SMW_LevelGraphics_Height			;|
	CMP.b !RAM_SMW_Misc_ScratchRAM0E		;|
	BCC.b .Blank					;|
	BEQ.b .Blank					;/
	LDA.l !RAM_SMW_LevelGraphics_CompactWork+$08	;\ Its screen, Layer 2's the
	LSR						;| second sixteen
	LSR						;|
	LSR						;|
	LSR						;|
	CPX.w #$0000					;|
	BEQ.b .Screen					;|
	ORA.w #!Define_SMW_LevelGraphics_Layer2Screen	;/
.Screen:
	CMP.l !RAM_SMW_LevelGraphics_CompactWork+$0A
	BEQ.b .Pointed
	STA.l !RAM_SMW_LevelGraphics_CompactWork+$0A
	JSR.w SMW_LevelGraphics_ScreenStart
.Pointed:
	LDA.l !RAM_SMW_LevelGraphics_CompactWork+$08	;\ The row's bytes, then the
	AND.w #$000F					;| column
	ORA.b !RAM_SMW_Misc_ScratchRAM0E		;|
	TAY						;/
	BRL.w .Number
.FarBlank:
	JMP.w .Blank

.Vertical:
	LDA.l !RAM_SMW_LevelGraphics_CompactWork+$08	;\ Vertical objects: two screens
	CMP.w #!Define_SMW_LevelGraphics_VerticalColumns	;| across...
	BCS.b .FarBlank					;/
	LDA.l !RAM_SMW_LevelGraphics_CompactWork+$04	;\ ...and fourteen down, or for
	CMP.w #!Define_SMW_LevelGraphics_VerticalRows	;| Layer 1 over a background
	BCC.b .Down					;| twenty-eight, the whole
	CPX.w #$0000					;| buffer, as the loader
	BNE.b .FarBlank					;| places them
	LDA.l !RAM_SMW_LevelGraphics_CompactKinds+$02	;|
	CMP.w #!Define_SMW_LevelGraphics_KindBackground	;|
	BNE.b .FarBlank					;|
	LDA.l !RAM_SMW_LevelGraphics_CompactWork+$04	;|
	CMP.w #!Define_SMW_LevelGraphics_VerticalRows*2	;|
	BCS.b .FarBlank					;/
.Down:
	AND.w #$01F0					;\ Its screen, $200 bytes each,
	ASL						;| Layer 2's after Layer 1's
	ASL						;| fourteen...
	ASL						;|
	ASL						;|
	ASL						;|
	CPX.w #$0000					;|
	BEQ.b .Half					;|
	CLC						;|
	ADC.w #!Define_SMW_LevelGraphics_VerticalLayer2	;/
.Half:
	STA.b !RAM_SMW_Misc_ScratchRAM0E
	LDA.l !RAM_SMW_LevelGraphics_CompactWork+$08	;\ ...the half its column is in...
	AND.w #$0010					;|
	XBA						;|
	LSR						;|
	LSR						;|
	LSR						;|
	LSR						;|
	ORA.b !RAM_SMW_Misc_ScratchRAM0E		;/
	STA.b !RAM_SMW_Misc_ScratchRAM0E
	LDA.l !RAM_SMW_LevelGraphics_CompactWork+$04	;\ ...the row in the screen, and
	AND.w #$000F					;| the column
	ASL						;|
	ASL						;|
	ASL						;|
	ASL						;|
	STA.b !RAM_SMW_Misc_ScratchRAM00		;|
	LDA.l !RAM_SMW_LevelGraphics_CompactWork+$08	;|
	AND.w #$000F					;|
	ORA.b !RAM_SMW_Misc_ScratchRAM00		;|
	CLC						;|
	ADC.b !RAM_SMW_Misc_ScratchRAM0E		;|
	TAY						;/
	LDA.w #!RAM_SMW_Blocks_Map16TableLo&$FFFF	;\ The tables from their start
	STA.b !RAM_SMW_Misc_ScratchRAM04		;|
	STA.b !RAM_SMW_Misc_ScratchRAM07		;|
	SEP.b #$20					;|
	LDA.b #!RAM_SMW_Blocks_Map16TableLo>>16		;|
	STA.b !RAM_SMW_Misc_ScratchRAM06		;|
	LDA.b #!RAM_SMW_Blocks_Map16TableHi>>16		;|
	STA.b !RAM_SMW_Misc_ScratchRAM09		;|
	REP.b #$20					;/
	LDA.w #$FFFF					;\ ...which is no screen's start
	STA.l !RAM_SMW_LevelGraphics_CompactWork+$0A	;/
.Number:
	LDA.b [!RAM_SMW_Misc_ScratchRAM04],y		;\ The Map16 number: the low
	AND.w #$00FF					;| table's byte under the high's
	STA.b !RAM_SMW_Misc_ScratchRAM00		;|
	LDA.b [!RAM_SMW_Misc_ScratchRAM07],y		;|
	XBA						;|
	AND.w #$FF00					;|
	ORA.b !RAM_SMW_Misc_ScratchRAM00		;/
	BRA.b SMW_LevelGraphics_Definition

; The pointers $04-$09 at screen A's start in the two Map16 tables: the
; screen times the level's height, which is also a screen's bytes -- the
; stock $1B0, or the level dimensions' own figure where that feature is on,
; whose screens start exactly there. Thirty-one additions at most, at a
; screen's first block only. AXY 16-bit; X and $0E kept.
SMW_LevelGraphics_ScreenStart:
	PHX
	TAX
	LDA.w #!RAM_SMW_Blocks_Map16TableLo&$FFFF
.Add:
	DEX
	BMI.b .Done
	CLC
if !Define_SMW_LevelDimensions == !TRUE
	ADC.b !RAM_SMW_LevelDimensions_Height		;\ The level's height (Config/LevelDimensions.asm)
	NOP						;/
else
	ADC.w #$01B0
endif
	BRA.b .Add
.Done:
	STA.b !RAM_SMW_Misc_ScratchRAM04
	STA.b !RAM_SMW_Misc_ScratchRAM07
	SEP.b #$20					; A->8
	LDA.b #!RAM_SMW_Blocks_Map16TableLo>>16
	STA.b !RAM_SMW_Misc_ScratchRAM06
	LDA.b #!RAM_SMW_Blocks_Map16TableHi>>16
	STA.b !RAM_SMW_Misc_ScratchRAM09
	REP.b #$20					; A->16
	PLX
	RTS

; The level's height in pixels: A 16-bit out.
SMW_LevelGraphics_Height:
if !Define_SMW_LevelDimensions == !TRUE
	LDA.b !RAM_SMW_LevelDimensions_Height		;\ (Config/LevelDimensions.asm)
	NOP						;/
else
	LDA.w #$01B0
endif
	RTS

; Map16 tile A's definition into the pointer at $0A-$0C, for an object
; layer: a pipe tile in a horizontal layer coloured by its column's screen,
; as the stock buffering colours it -- SMW_CalculateRowOrColumnOfTilemapToUpdate
; repoints the eight pipe tiles before each column it buffers -- and every
; other tile through the definition pointers, or the custom tiles' stub
; where the cartridge has pages past the stock two. Work+$08 the column. AXY
; 16-bit; X kept.
SMW_LevelGraphics_Definition:
	PHA
	SEP.b #$20					; A->8
	LDA.b #SMW_Map16Data_Main>>16
	STA.b !RAM_SMW_Misc_ScratchRAM0C
	REP.b #$20					; A->16
	LDA.l !RAM_SMW_LevelGraphics_CompactKinds,x
	CMP.w #!Define_SMW_LevelGraphics_KindHorizontal
	BNE.b .Pointer
	PLA
	PHA
	SEC
	SBC.w #!Define_SMW_LevelGraphics_PipeFirst
	CMP.w #$0008
	BCS.b .Pointer
	ASL						;\ Eight bytes a pipe tile...
	ASL						;|
	ASL						;|
	STA.b !RAM_SMW_Misc_ScratchRAM00		;/
	PHX
	LDA.l !RAM_SMW_LevelGraphics_CompactWork+$08	;\ ...from its screen's colour
	LSR						;|
	LSR						;|
	LSR						;|
	AND.w #$0006					;|
	TAX						;|
	LDA.l SMW_CalculateRowOrColumnOfTilemapToUpdate_PipeMap16Ptrs,x	;|
	PLX						;|
	CLC						;|
	ADC.b !RAM_SMW_Misc_ScratchRAM00		;|
	STA.b !RAM_SMW_Misc_ScratchRAM0A		;/
	PLA
	RTS
.Pointer:
	PLA
	ASL
	TAY
if !Define_SMW_CustomTiles == !TRUE
	JSL.l SMW_CustomTiles_Definition		;\ A tile on any page (Config/CustomTiles.asm), the
	NOP						;/ size of the stock pair so the block is one size
else
	LDA.w !RAM_SMW_Pointer_Map16Tiles,y
	STA.b !RAM_SMW_Misc_ScratchRAM0A
endif
	RTS

; The background's block at column Work+$08 and row Work+$04: its Map16
; number out of the copy, two halves of sixteen columns -- twenty-seven
; rows of a stock background, thirty-two of a paged one, the half the
; copy's shape names -- repeating every thirty-two rows as the stock
; tilemap repeats it, and its definition out of the background Map16
; table, eight bytes a number. The five rows a stock background has not
; got are the blank tile. AXY 16-bit; X kept.
SMW_LevelGraphics_BackgroundTile:
	LDA.l !RAM_SMW_LevelGraphics_CompactWork+$04
	AND.w #$001F
	ASL						;\ The row's bytes, which are
	ASL						;| inside the half above its
	ASL						;| last row
	ASL						;|
	CMP.l !RAM_SMW_LevelGraphics_CompactBackgroundHalf	;|
	BCC.b .Inside					;/
	LDA.w #!Define_SMW_LevelGraphics_CompactBlank	;> The level's blank tile, not a pipe
	JMP.w SMW_LevelGraphics_Definition
.Inside:
	STA.b !RAM_SMW_Misc_ScratchRAM00		;\ The row's bytes, the column,
	LDA.l !RAM_SMW_LevelGraphics_CompactWork+$08	;|
	AND.w #$000F					;| and the right half the
	ORA.b !RAM_SMW_Misc_ScratchRAM00		;| shape's half on
	STA.b !RAM_SMW_Misc_ScratchRAM00		;|
	LDA.l !RAM_SMW_LevelGraphics_CompactWork+$08	;|
	AND.w #$0010					;|
	BEQ.b .First					;|
	LDA.l !RAM_SMW_LevelGraphics_CompactBackgroundHalf	;|
.First:							;|
	CLC						;|
	ADC.b !RAM_SMW_Misc_ScratchRAM00		;/
	PHX
	TAX
	LDA.l !RAM_SMW_LevelGraphics_CompactBackgroundLo,x	;\ The number, low under high
	AND.w #$00FF					;|
	STA.b !RAM_SMW_Misc_ScratchRAM00		;|
	LDA.l !RAM_SMW_LevelGraphics_CompactBackgroundHi,x	;|
	XBA						;|
	AND.w #$FF00					;|
	ORA.b !RAM_SMW_Misc_ScratchRAM00		;/
	PLX
if !Define_SMW_CustomTiles == !TRUE
	JSL.l SMW_CustomTiles_BackgroundDefinition	;> A number on any background page (Config/CustomTiles.asm)
	RTS
	!SMW_LevelGraphicsPad #= 0			;\ Never reached: the stock arm's
	while !SMW_LevelGraphicsPad < 13		;| length, so the block is one
		NOP					;| size either way
		!SMW_LevelGraphicsPad #= !SMW_LevelGraphicsPad+1	;|
	endwhile					;/
else
	ASL						;\ Eight bytes a number
	ASL						;|
	ASL						;|
	CLC						;|
	ADC.w #SMW_Map16Data_Backgrounds&$FFFF		;|
	STA.b !RAM_SMW_Misc_ScratchRAM0A		;|
	SEP.b #$20					;|
	LDA.b #SMW_Map16Data_Backgrounds>>16		;|
	STA.b !RAM_SMW_Misc_ScratchRAM0C		;|
	REP.b #$20					;/
	RTS
endif

; The NMI's tilemap upload lands here by JSL, in place of the call to
; SMW_UploadLevelLayer1And2Tilemaps, in the NMI of every frame the game
; finished: a level that is not compact is handed to the stock routine,
; and a compact one has each layer's owed column and row sent, the column
; first. Returns with AXY 8-bit, as the stock routine does.
SMW_LevelGraphics_CompactUpload:
	JSL.l SMW_LevelGraphics_IsCompact
	BCS.b .Compact
	JML.l SMW_UploadLevelLayer1And2Tilemaps_Main
.Compact:
	PHB
	SEP.b #$20					; A->8
	LDA.b #$00
	PHA
	PLB
	REP.b #$30					; AXY->16
	LDX.w #$0000
	JSR.w SMW_LevelGraphics_SendLayer
	LDX.w #$0002
	JSR.w SMW_LevelGraphics_SendLayer
	PLB
	SEP.b #$30					; AXY->8
	RTL

; Layer X's owed uploads, the column then the row, and nothing owed after.
; AXY 16-bit, the data bank one the registers are seen through; X kept.
SMW_LevelGraphics_SendLayer:
	LDA.l !RAM_SMW_LevelGraphics_CompactPending,x
	LSR
	BCC.b .Row
	SEP.b #$20					; A->8
	LDA.b #$81					;> Down a column
	STA.w !REGISTER_VRAMAddressIncrementValue
	REP.b #$20					; A->16
	TXA						;\ The layer's column buffer
	XBA						;|
	LSR						;|
	LSR						;|
	CLC						;|
	ADC.w #!RAM_SMW_LevelGraphics_CompactColumnBuffers&$FFFF	;|
	STA.b !RAM_SMW_Misc_ScratchRAM00		;/
	LDA.l !RAM_SMW_LevelGraphics_CompactColumnVRAM,x
	LDY.b !RAM_SMW_Misc_ScratchRAM00
	JSR.w SMW_LevelGraphics_Send			;> The left tile column...
	LDA.l !RAM_SMW_LevelGraphics_CompactColumnVRAM,x
	INC
	JSR.w SMW_LevelGraphics_Send			;> ...and the right, the next $40 bytes
.Row:
	LDA.l !RAM_SMW_LevelGraphics_CompactPending,x
	AND.w #$0002
	BEQ.b .Done
	JSR.w SMW_LevelGraphics_SendRow
.Done:
	LDA.w #$0000
	STA.l !RAM_SMW_LevelGraphics_CompactPending,x
	RTS

; Layer X's row buffer to its row's address: the upper tile row's two
; halves, one per tilemap screen, then the lower's. AXY 16-bit; X kept.
SMW_LevelGraphics_SendRow:
	SEP.b #$20					; A->8
	LDA.b #$80					;> Along a row
	STA.w !REGISTER_VRAMAddressIncrementValue
	REP.b #$20					; A->16
	TXA						;\ The layer's row buffer
	XBA						;|
	LSR						;|
	CLC						;|
	ADC.w #!RAM_SMW_LevelGraphics_CompactRowBuffers&$FFFF	;|
	TAY						;/
	LDA.l !RAM_SMW_LevelGraphics_CompactRowVRAM,x
	JSR.w SMW_LevelGraphics_Send			;> Upper row, left screen
	LDA.l !RAM_SMW_LevelGraphics_CompactRowVRAM,x
	ORA.w #$0400
	JSR.w SMW_LevelGraphics_Send			;> Upper row, right screen
	LDA.l !RAM_SMW_LevelGraphics_CompactRowVRAM,x
	ORA.w #$0020
	JSR.w SMW_LevelGraphics_Send			;> Lower row, left screen
	LDA.l !RAM_SMW_LevelGraphics_CompactRowVRAM,x
	ORA.w #$0420
	JMP.w SMW_LevelGraphics_Send			;> Lower row, right screen

; Thirty-two tiles, $40 bytes, from the compact RAM's Y to VRAM word A,
; on the stock tilemap channel, the increment already set. AXY 16-bit;
; leaves Y on the next $40 bytes, X kept.
SMW_LevelGraphics_Send:
	STA.w !REGISTER_VRAMAddressLo
	STY.w DMA[!Define_SMW_TilemapUploadDMAChannel].SourceLo
	LDA.w #$0040
	STA.w DMA[!Define_SMW_TilemapUploadDMAChannel].SizeLo
	LDA.w #((!REGISTER_WriteToVRAMPortLo&$0000FF)<<8)|$01
	STA.w DMA[!Define_SMW_TilemapUploadDMAChannel].Parameters
	SEP.b #$20					; A->8
	LDA.b #!Define_SMW_LevelGraphics_CompactLocation>>16
	STA.w DMA[!Define_SMW_TilemapUploadDMAChannel].SourceBank
	LDA.b #($01<<!Define_SMW_TilemapUploadDMAChannel)
	STA.w !REGISTER_DMAEnable
	REP.b #$20					; A->16
	TYA
	CLC
	ADC.w #$0040
	TAY
	RTS

; The NMI's lag-frame branch lands here by JML, in place of the branch and
; the jump that pick between writing the two layers' scroll registers and
; the special levels' ending, with Z from the shift of the NMI flag. In a
; frame the game did not finish, a compact level keeps the scroll
; registers where the last finished frame left them: the camera may have
; moved for rows and columns that are not sent until the frame is done, and
; there is no slack in the window to show a wrong one in.
SMW_LevelGraphics_CompactLag:
	BNE.b .Special
	JSL.l SMW_LevelGraphics_IsCompact
	BCS.b .Hold
	JML.l SMW_VBlankRoutine_NMINotSpecialLv
.Hold:
	JML.l SMW_VBlankRoutine_NMIScrollWritten
.Special:
	JML.l SMW_VBlankRoutine_CODE_00827A

; The stripe uploader lands here by JSL for every stripe, in place of the
; width change and the read of its VRAM address, entered with A 8-bit, XY
; 16-bit, Y on the header's third byte and the data bank $00. In a compact
; level a stripe aimed at the stock layer tilemaps, $2000-$3FFF -- the
; block generator's, and any other producer's -- is moved onto the compact
; map of its layer when its tile row is in that layer's window, which is
; the stock address with the lower-screen bit dropped: the compact maps
; hold the same columns, and tile row t of the stock map is the level's
; tile row modulo sixty-four, which the compact map holds at t modulo
; thirty-two. A stripe outside the window is dropped, its data stepped
; over, and the row is drawn from the Map16 tables when the window reaches
; it. Returns with A 16-bit, the address, which is in $03 too for the run-
; length path.
SMW_LevelGraphics_CompactStripe:
	REP.b #$20					; A->16
	LDA.b !RAM_SMW_Misc_ScratchRAM03
	JSL.l SMW_LevelGraphics_IsCompact
	BCC.b .Return
	CMP.w #!VRAM_SMW_Layer1TilemapVRAMLocation
	BCC.b .Return
	CMP.w #!VRAM_SMW_Layer2TilemapVRAMLocation+$1000
	BCS.b .Return
	PHA
	CMP.w #!VRAM_SMW_Layer2TilemapVRAMLocation	;\ The window's first tile row:
	LDA.l !RAM_SMW_LevelGraphics_CompactRows	;| the row the layer's window
	BCC.b .Window					;| is around, less one, times
	LDA.l !RAM_SMW_LevelGraphics_CompactRows+$02	;| two
.Window:						;|
	SEC						;|
	SBC.w #!Define_SMW_LevelGraphics_WindowAbove	;|
	ASL						;|
	STA.b !RAM_SMW_Misc_ScratchRAM0C		;/
	LDA.b $01,s					;\ The stripe's tile row in the
	LSR						;| stock map: five bits, and the
	LSR						;| lower screens' bit over them
	LSR						;|
	LSR						;|
	LSR						;|
	AND.w #$001F					;|
	STA.b !RAM_SMW_Misc_ScratchRAM0E		;|
	LDA.b $01,s					;|
	AND.w #$0800					;|
	LSR						;|
	LSR						;|
	LSR						;|
	LSR						;|
	LSR						;|
	LSR						;|
	ORA.b !RAM_SMW_Misc_ScratchRAM0E		;/
	SEC
	SBC.b !RAM_SMW_Misc_ScratchRAM0C
	AND.w #$003F
	CMP.w #$0020
	BCS.b .Drop
	LDA.b $01,s					;\ The compact map: the row and
	AND.w #$07FF					;| the column within the stock
	STA.b !RAM_SMW_Misc_ScratchRAM0E		;| screens, the lower screens'
	PLA						;| bit dropped, over the layer's
	CMP.w #!VRAM_SMW_Layer2TilemapVRAMLocation	;| map
	LDA.w #!Define_SMW_LevelGraphics_CompactMap1	;|
	BCC.b .Layer1					;|
	LDA.w #!Define_SMW_LevelGraphics_CompactMap2	;|
.Layer1:						;|
	ORA.b !RAM_SMW_Misc_ScratchRAM0E		;|
	STA.b !RAM_SMW_Misc_ScratchRAM03		;/
.Return:
	RTL
.Drop:
	PLA
	LDA.b [!RAM_SMW_Misc_ScratchRAM00],y		;\ The data's bytes: the length
	XBA						;| less one in the header, or a
	AND.w #$3FFF					;| run length's one word
	INC						;|
	STA.b !RAM_SMW_Misc_ScratchRAM03		;|
	LDA.b [!RAM_SMW_Misc_ScratchRAM00],y		;|
	AND.w #$0040					;|
	BEQ.b .Length					;|
	LDA.w #$0002					;|
	STA.b !RAM_SMW_Misc_ScratchRAM03		;/
.Length:
	TYA						;\ Past the header's last two
	CLC						;| bytes and the data
	ADC.w #$0002					;|
	ADC.b !RAM_SMW_Misc_ScratchRAM03		;|
	TAY						;/
	SEP.b #$20					; A->8
	PLA						;\ The hook's return, not taken
	PLA						;|
	PLA						;/
	JML.l SMW_LoadStripeImage_CODE_008726		;> The next stripe

; BG2 and BG3 for a compact level, called from the Layer 3 image stub at
; the load: each slot's file decompressed and uploaded whole, $1000 bytes
; to its 128 tiles -- BG2 at tile $200, BG3 at $280 -- or, for a slot whose
; word names no 4bpp file, the slot before it copied in, FG3's tiles into
; BG2 and BG2's into BG3, which is what Lunar Magic's loader leaves there.
; Scratch $00-$02 are the stock image upload's and are kept. Entered with
; AXY 8-bit and the data bank one the registers are seen through; leaves
; AXY 8-bit.
SMW_LevelGraphics_CompactSlots:
	JSL.l SMW_LevelGraphics_IsCompact
	BCC.b .Return
	REP.b #$30					; AXY->16
	LDA.b !RAM_SMW_Misc_ScratchRAM00
	PHA
	LDA.b !RAM_SMW_Misc_ScratchRAM02
	PHA
	LDY.w #$0008					;> BG2, the row's fifth word
	LDA.w #!Define_SMW_LevelGraphics_BG2VRAM
	JSR.w SMW_LevelGraphics_CompactSlot
	LDY.w #$000A					;> BG3, the sixth
	LDA.w #!Define_SMW_LevelGraphics_BG3VRAM
	JSR.w SMW_LevelGraphics_CompactSlot
	PLA
	STA.b !RAM_SMW_Misc_ScratchRAM02
	PLA
	STA.b !RAM_SMW_Misc_ScratchRAM00
.Return:
	SEP.b #$30					; AXY->8
	RTS

; One of the two: Y the word's offset in the row, A the slot's VRAM word
; address. AXY 16-bit.
SMW_LevelGraphics_CompactSlot:
	STA.b !RAM_SMW_Misc_ScratchRAM0C		;> The slot
	LDA.l !RAM_SMW_LevelNumberStash_LoadedLevel
	AND.w #$01FF
	ASL						;\ The level's row, times
	ASL						;| thirty-two, and the word
	ASL						;|
	ASL						;|
	ASL						;|
	STA.b !RAM_SMW_Misc_ScratchRAM0E		;|
	TYA						;|
	CLC						;|
	ADC.b !RAM_SMW_Misc_ScratchRAM0E		;|
	TAX						;/
	LDA.l SMW_LevelGraphics_Rows,x
	STA.b !RAM_SMW_Misc_ScratchRAM0E
	JSR.w SMW_LevelGraphics_Format
	CMP.w #!Define_SMW_LevelGraphics_SlotFormat4BPP
	BNE.b .Previous
	LDX.b !RAM_SMW_Misc_ScratchRAM0E		;\ The file, into the buffer
	SEP.b #$20					;|
	JSL.l SMW_ManagedGraphics_Decompress		;/
	REP.b #$30					; AXY->16
	LDA.b !RAM_SMW_Misc_ScratchRAM0C
	LDY.w #$0000
	LDX.w #!Define_SMW_LevelGraphics_SlotBytes
	JMP.w SMW_LevelGraphics_ToVRAM
.Previous:
	SEP.b #$20					;\ The slot before it: read
	LDA.b #$80					;| out into the buffer...
	STA.w !REGISTER_VRAMAddressIncrementValue	;|
	REP.b #$20					;|
	LDA.b !RAM_SMW_Misc_ScratchRAM0C		;|
	SEC						;|
	SBC.w #!Define_SMW_LevelGraphics_SlotBytes/2	;|
	STA.w !REGISTER_VRAMAddressLo			;|
	LDA.w !REGISTER_ReadFromVRAMPortLo		;| (a word read and dropped: the
	LDA.w #!RAM_SMW_Graphics_GraphicDecompressionBuffer&$FFFF	;| read port reloads before it
	STA.w DMA[!Define_SMW_TilemapUploadDMAChannel].SourceLo	;| steps, so the first word after
	LDA.w #!Define_SMW_LevelGraphics_SlotBytes	;| an address comes twice)
	STA.w DMA[!Define_SMW_TilemapUploadDMAChannel].SizeLo	;|
	LDA.w #((!REGISTER_ReadFromVRAMPortLo&$0000FF)<<8)|$81	;|
	STA.w DMA[!Define_SMW_TilemapUploadDMAChannel].Parameters	;|
	SEP.b #$20					;|
	LDA.b #!RAM_SMW_Graphics_GraphicDecompressionBuffer>>16	;|
	STA.w DMA[!Define_SMW_TilemapUploadDMAChannel].SourceBank	;|
	LDA.b #($01<<!Define_SMW_TilemapUploadDMAChannel)	;|
	STA.w !REGISTER_DMAEnable			;|
	REP.b #$20					;/
	LDA.w #!RAM_SMW_Graphics_GraphicDecompressionBuffer&$FFFF	;\ ...and written into this one
	STA.b !RAM_SMW_Misc_ScratchRAM00		;|
	SEP.b #$20					;|
	LDA.b #!RAM_SMW_Graphics_GraphicDecompressionBuffer>>16	;|
	STA.b !RAM_SMW_Misc_ScratchRAM02		;|
	REP.b #$20					;|
	LDA.b !RAM_SMW_Misc_ScratchRAM0C		;|
	LDY.w #$0000					;|
	LDX.w #!Define_SMW_LevelGraphics_SlotBytes	;|
	JMP.w SMW_LevelGraphics_ToVRAM			;/

; The boot's record: the bank $00 hook lands here from DecompressGFX32And33
; in place of the pair that points the decompressor at GFX32 once GFX33 is
; expanded, entered by JSL with A and XY 16-bit and the boot's direct page.
; The displaced pair, then the record: the buffer holds the game's own
; GFX33 from here, whatever the record held before -- which is what makes
; it true at power-on, where the RAM holds anything, and after a reset,
; where it holds the last level's file while the boot has put GFX33 back.
SMW_LevelGraphics_Boot:
	LDA.w #SMW_GFX32				;\ The displaced pair: the player's
	STA.b !RAM_SMW_Misc_ScratchRAM8A		;/ file is decompressed next
	LDA.w #$0033					;\ GFX33, and GFX33 complemented
	STA.l !RAM_SMW_LevelGraphics_AnimatedFile	;|
	LDA.w #$0033^$FFFF				;|
	STA.l !RAM_SMW_LevelGraphics_AnimatedFileCheck	;/
	RTL

	assert pc() == SMW_LevelGraphics_Rows+!Define_SMW_LevelGraphicsBlockBytes, "The level graphics block is not the size Define_SMW_LevelGraphicsBlockBytes states. A stub that changed size changes where the graphics bank's packed streams start, so pin the new figure there."
endif
endmacro
