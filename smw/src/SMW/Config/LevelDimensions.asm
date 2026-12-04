includeonce

;#############################################################################################################
;# Custom level dimensions: a horizontal level's height, past the stock
;# twenty-seven rows.
;#
;# A stock horizontal level is thirty-two screens of sixteen columns by
;# twenty-seven rows, and the figure is wired through the game: the
;# per-screen pointer tables (SMW_LevelDataLayoutTables, Banks/Bank00.asm)
;# are built on a stride of $1B0 bytes, the object loader crosses a screen
;# by adding $B0 and a carry, every collision routine treats a Y of $1B0 as
;# the bottom, the camera stops at $C0, and the scrolling tile buffer
;# uploads a column of fifty-four tiles into a tilemap of sixty-four rows
;# -- which is why nothing ever buffers a row: the whole height fits.
;#
;# Setting !Define_SMW_LevelDimensions to !TRUE gives every level a byte,
;# TB0MMMMM, in a $200-byte table of its own (levels/properties/
;# level-dimensions.asm): MMMMM one of the thirty-two heights Lunar Magic's
;# expanded level format names, from fourteen rows to the whole tile buffer
;# as one column; B whether the camera may show the bottom row, which the
;# stock game hides; T the tool's record that the level uses Layer 2,
;# carried and read by nothing here. The heights are Lunar Magic's own
;# table, so a level it saved in one of its modes is the same level here,
;# and a vertical screen jump in the object stream -- the low nibble of a
;# screen jump's second byte, or the swapped form extended object 03 --
;# reaches the rows past the thirty-two an object's own record can name.
;#
;# The design is one table read at the load and a set of same-size
;# operands read at the seams. At every level load (SMW_GameMode11_
;# LoadSublevel, Banks/Bank00.asm, in place of the last-screen store)
;# SMW_LevelDimensions_Init works the level's height out -- the stock height
;# for a vertical level, a boss room, an entrance room standing in for the
;# level, or a byte of $00 -- and writes what the game reads from it:
;#
;# - !RAM_SMW_LevelDimensions_Height, the height in pixels, which is also a
;#   screen's bytes: what the collision routines compare a Y against, what
;#   the object loader adds to cross a screen, what the buffering stops a
;#   column at, what the large canvas object copies. Kept in direct page so
;#   every stock immediate it replaces is replaced by an operand of the
;#   same length.
;# - !RAM_SMW_LevelDimensions_ScreenLo and _ScreenHi, thirty-two entries
;#   each: where every screen starts in the Map16 tables, in place of the
;#   ROM tables' entries for a horizontal level -- the second sixteen are
;#   Layer 2's sixteen screens, at the sixteenth screen as the stock layout
;#   has them. Each reader that indexed the ROM table indexes these, and
;#   the three that read a screen's pointer through the per-mode tables --
;#   the object loader, the block generator and the column builders -- are
;#   handed a pointer to a six-byte record built from the same entries.
;# - !RAM_SMW_LevelDimensions_MaxCameraY, how far down the camera goes,
;#   and the three-word floor table the vertical scroll reads by direction.
;# - The tall bookkeeping below, for a level past the tilemap's height.
;#
;# A level whose height is at most $200 -- thirty-two rows, what the
;# sixty-four tile rows of the level tilemap hold -- runs the stock
;# buffering with its column loop stopped at the height and its two column
;# transfers sized to it (SMW_LevelDimensions_UploadColumns). One taller
;# than that is a **tall level**, and its Layer 1 and interactive Layer 2
;# are drawn the way a vertical level draws its rows and a horizontal one
;# its columns, both at once: the tilemap holds a window of thirty-two rows
;# from eight above the camera to twenty-three below, a column is buffered
;# as those rows in tilemap order, and a row is buffered whenever the camera
;# crosses one, thirty-two columns from eight left of the camera, with the
;# vertical level's own upload. Rows above the level's top or below its
;# bottom and columns off its ends are the blank tile.
;#
;# **Sprites reach the rows too, in Lunar Magic's list format.** A sprite's
;# record names its row in five bits. With bit 5 of the level's sprite
;# header set -- part of the sprite memory setting in the stock game, which
;# this cartridge masks to five bits as Lunar Magic does -- an $FF in the
;# list is a command rather than its end: $FF $00-$7F sets a vertical base
;# for the records after it, in units of thirty-two rows like the object
;# stream's vertical jump; $FF $FE ends the list; $FF $FF is a record whose
;# own first byte is $FF. The walker (SMW_ParseLevelSpriteList,
;# Banks/Bank02.asm) tracks the base from the head of every walk and adds
;# it to a spawned sprite's Y high byte, and in a horizontal level spawns
;# only inside a vertical window around the camera -- one of four, picked
;# by the TT bits of the Lunar Magic spawn byte where those tables are
;# on and the first otherwise -- since the stock walker spawns by the
;# horizontal screen alone and a tall level would spawn its whole column
;# at once. And because that walker spawns only as a column scrolls in, a
;# record the window held back would never be tried again: so when the
;# camera has moved vertically since the last walk, a second pass walks the
;# list spawning the records on the row entering the window at the edge
;# the camera moved towards, within the columns around the camera -- the
;# vertical level's rule, applied to the window's edge. A header without
;# the bit is the stock list, walked as ever. The SA-1 base's pack places
;# sprites with a loader of its own that knows the stock list only, so on
;# that base the format is not offered.
;#
;# What stays the stock game's, and is said here so it is not looked for:
;# screen exits are indexed by the horizontal screen the player is on;
;# Lunar Magic's smart-spawn bit is not read; a Layer 2 background is drawn
;# whole into its tilemap at the load, as a stock level's is, and so repeats
;# down a tall level every thirty-two rows; and the Reznor room, whose
;# platforms are generated a screen at a time by its own code, is a boss
;# room and keeps the stock layout with the other two.
;#
;# The hooks, each exactly one JSL or JML over instructions of the same
;# size, or an operand of the same length in place of a table or an
;# immediate, at the seams Lunar Magic hooks for its own version:
;#
;# - SMW_GameMode11_LoadSublevel (Banks/Bank00.asm): the load, above.
;# - SMW_BeginLoadingLevelData (Banks/Bank05.asm, Loop): the vertical
;#   screen jump is cleared as each layer's object pass begins.
;# - SMW_LoadLevelDataObject (Banks/Bank05.asm): the object loader's
;#   per-screen pointer, with the vertical screen jump added to it.
;# - SMW_ProcessExtendedObjects (Banks/Bank0D.asm): extended objects 01
;#   and 03 dispatch to the two screen jumps below.
;# - SMW_HandleHorizontalSubScreenCrossingForCurrentObject, SMW_GoBackOne-
;#   ScreenAndUpdateLevelDataPointerInObjects, SMW_GoForwardOne..., and
;#   SMW_GrasslandObj33_ForestTreeTop (Banks/Bank0D.asm): a screen is the
;#   height, where the stock adds $B0 and a carry -- the tree top too, as
;#   Lunar Magic 3.02 has it, whose stock arithmetic adds the carry alone
;#   to the high byte.
;# - SMW_UndergroundObj37_LargeCanvas (Banks/Bank0D.asm): a screen's bytes.
;# - SMW_SubOffscreen, all four copies (Banks/Bank01.asm, Bank02.asm,
;#   Bank03.asm): a sprite has fallen out of the level past its own height,
;#   not past $1B0.
;# - SMW_GetPlayerLevelCollisionMap16ID, SMW_GenerateTile (Banks/Bank00.asm),
;#   SMW_HandleNormalSpriteLevelCollision, SMW_NorSprXXX_LineGuidedSprites
;#   (Banks/Bank01.asm), SMW_HandleExtendedSpriteLevelCollision, SMW_Handle-
;#   CapeLevelCollision, SMW_NorSpr035_Yoshi, SMW_CheckForBerryTileCollision-
;#   WithYoshiTongue and SMW_GetBounceSpriteLevelCollisionMap16ID
;#   (Banks/Bank02.asm): the height for the bottom, the RAM tables for the
;#   screens. SMW_GenerateTile, a second time: a changed block's stripe kept
;#   to a tall level's window, its VRAM high byte rebuilt for rows past
;#   thirty-one.
;# - SMW_HandleStandardLevelCameraScroll (Banks/Bank00.asm): the camera's
;#   floor, three sites. SMW_InitializeLevelRAM: whether the camera starts
;#   at the floor, which decides whether vertical scrolling opens.
;# - SMW_SpecifySublevelToLoad (Banks/Bank05.asm), both sprite header
;#   reads: the list-format bit kept and the memory setting masked to five
;#   bits. SMW_ParseLevelSpriteList (Banks/Bank02.asm): the walk's start,
;#   the $FF byte, the load-status check and the Y high byte, for the list
;#   format, its window, its base and its vertical pass, which runs ahead
;#   of the horizontal walk whenever the camera has moved vertically.
;# - SMW_BufferScrollingTiles (Banks/Bank05.asm): both horizontal column
;#   builders are taken over for a tall level and read the RAM screens
;#   otherwise; SMW_CheckIfLevelTilemapsNeedScrollUpdate: rows as well as
;#   columns for a tall level; SMW_UploadLevelLayer1And2Tilemaps
;#   (Banks/Bank00.asm): a column's two transfers sized to the height, and
;#   a row's upload routed to the vertical level's.
;#
;# The table and the stubs are one occupant of the level bank, behind the
;# extended level header and ahead of the custom palettes
;# (Config/LevelBank.asm), and read the loading level out of the shared
;# stash (Config/LevelNumberStash.asm). Nothing here picks a divider or a
;# multiplier: a screen's start is thirty-two additions at the load, and
;# the frame paths index tables. The define needs a cartridge assembled at
;# 1 MB or larger, which the bank's reservation says rather than letting the
;# image quietly double.
;#############################################################################################################

; Off unless a build asks for it, guarded so --define wins:
; --define Define_SMW_LevelDimensions=1 turns the table on.
if defined("Define_SMW_LevelDimensions") == 0
	!Define_SMW_LevelDimensions = !FALSE
endif

; One byte per level. What the whole block comes to -- the table, the
; height table and the stubs -- is !Define_SMW_Block_LevelDimensions,
; declared with every other block in Config/PackedRuns.asm because the
; palettes behind it are read past the same figure and the editor prices
; the bank against it. The placement asserts what it emitted against it.
!Define_SMW_LevelDimensionsTableBytes	#= $0200

; The mode byte's bits.
!Define_SMW_LevelDimensions_ModeMask	= $1F	;> MMMMM: which height
!Define_SMW_LevelDimensions_BottomRow	= $40	;> B: the camera may show the bottom row
!Define_SMW_LevelDimensions_UsesLayer2	= $80	;> T: the tool's record that the level uses Layer 2; read by nothing here

; The geometry every figure below is worked out from.
!Define_SMW_LevelDimensions_StockHeight	= $01B0	;> the stock level: twenty-seven rows of sixteen pixels
!Define_SMW_LevelDimensions_TilemapHeight	= $0200	;> what the level tilemap holds: thirty-two rows
!Define_SMW_LevelDimensions_ScreenHeight	= $00E0	;> what the screen shows
!Define_SMW_LevelDimensions_Row		= $0010	;> one row of blocks, in pixels and in bytes of a screen
!Define_SMW_LevelDimensions_Screens	= $0020	;> screens a horizontal level may have
!Define_SMW_LevelDimensions_Layer2Screen	= $10	;> the screen Layer 2's objects start at, and their entries in the tables
!Define_SMW_LevelDimensions_ColumnDma	= $0040	;> one tilemap column of thirty-two tiles, two bytes each
!Define_SMW_LevelDimensions_BlankTile	= $0025	;> what a row or column outside the level shows
!Define_SMW_LevelDimensions_WindowAbove	= $0080	;> the window starts eight rows above the camera...
!Define_SMW_LevelDimensions_WindowBelow	= $0170	;> ...and ends twenty-three rows below it, thirty-two in all
!Define_SMW_LevelDimensions_WindowLeft	= $0008	;> a row is buffered from eight columns left of the camera

; The sprite header's bits, as Lunar Magic reads them: N the list format,
; MMMMM the sprite memory setting -- five bits, where the stock game read
; six.
!Define_SMW_LevelDimensions_SpriteList	= $20	;> N: the level's sprite list is Lunar Magic's
!Define_SMW_LevelDimensions_SpriteMemory	= $1F	;> MMMMM
!Define_SMW_LevelDimensions_ListEnd	= $FE	;> $FF $FE ends the list
;#############################################################################################################
;# The pieces the stubs below are built from: macros, defined here because
;# asar does not nest a definition inside the placement's, and expanded
;# once per layer where each stub is laid down.
;#############################################################################################################

; The column-shaped uploads, one per layer, as the two hooks in bank $00
; land on them in place of the increment setting that opens each: the
; stock's four transfers -- the left tile column's first thirty-two rows
; and the rest, then the right's -- with the two lengths the load worked
; out from the height in place of the stock $40 and $2C. Entered with AXY
; 8-bit and the data bank $00, in the blank, as the stock upload is; the
; rest of the upload is handed back at the layer's end.
macro SMW_LevelDimensions_UploadColumns(addrlo, addrhi, buffer, done)
	LDY.b #$81				;> Down a column: increment by thirty-two words
	STY.w !REGISTER_VRAMAddressIncrementValue
	LDA.w <addrhi>
	STA.w !REGISTER_VRAMAddressLo
	LDA.w <addrlo>
	STA.w !REGISTER_VRAMAddressHi
	REP.b #$30				; AXY->16
	LDX.w #<buffer>
	LDA.l !RAM_SMW_LevelDimensions_ColumnDma1
	JSR.w SMW_LevelDimensions_Transfer
	SEP.b #$20				; A->8
	LDA.w <addrhi>
	STA.w !REGISTER_VRAMAddressLo
	LDA.w <addrlo>
	CLC
	ADC.b #$08				;> The lower tilemap screens, rows thirty-two on
	STA.w !REGISTER_VRAMAddressHi
	REP.b #$20				; A->16
	LDX.w #<buffer>+$40
	LDA.l !RAM_SMW_LevelDimensions_ColumnDma2
	JSR.w SMW_LevelDimensions_Transfer
	SEP.b #$20				; A->8
	LDA.w <addrhi>
	INC					;> The right tile column
	STA.w !REGISTER_VRAMAddressLo
	LDA.w <addrlo>
	STA.w !REGISTER_VRAMAddressHi
	REP.b #$20				; A->16
	LDX.w #<buffer>+$80
	LDA.l !RAM_SMW_LevelDimensions_ColumnDma1
	JSR.w SMW_LevelDimensions_Transfer
	SEP.b #$20				; A->8
	LDA.w <addrhi>
	INC
	STA.w !REGISTER_VRAMAddressLo
	LDA.w <addrlo>
	CLC
	ADC.b #$08
	STA.w !REGISTER_VRAMAddressHi
	REP.b #$20				; A->16
	LDX.w #<buffer>+$C0
	LDA.l !RAM_SMW_LevelDimensions_ColumnDma2
	JSR.w SMW_LevelDimensions_Transfer
	SEP.b #$30				; AXY->8
	JML.l <done>
endmacro

; The two column builders' pointer hooks land here, in place of the first
; read of the screen's pointer out of the per-mode table, for a level that
; is not tall: A and the index registers 16-bit, X the scrolling direction,
; Y the screen's index times three, $0A-$0C and $0D-$0F the two tables. The
; same record the object loader is handed, from the same RAM screens, and
; the two pointers moved onto it less Y.
macro SMW_LevelDimensions_ColumnPointer(column, screens)
	PHX
	LDA.b <column>,x			;\ The screen over the column
	AND.w #$01F0				;|
	LSR					;|
	LSR					;|
	LSR					;|
	LSR					;|
	CLC					;|
	ADC.w #<screens>			;/
	TAX
	SEP.b #$20				; A->8
	JSR.w SMW_LevelDimensions_BuildRecord
	LDA.b #!RAM_SMW_LevelDimensions_Record>>16
	STA.b !RAM_SMW_Misc_ScratchRAM0C
	STA.b !RAM_SMW_Misc_ScratchRAM0F
	REP.b #$20				; A->16
	TYA
	EOR.w #$FFFF
	SEC
	ADC.w #!RAM_SMW_LevelDimensions_Record
	STA.b !RAM_SMW_Misc_ScratchRAM0A
	CLC
	ADC.w #$0003
	STA.b !RAM_SMW_Misc_ScratchRAM0D
	PLX
	LDA.b [!RAM_SMW_Misc_ScratchRAM0A],y	;\ The displaced pair: the pointer's
	STA.b !RAM_SMW_Pointer_LoMap16BlockDataLo	;/ low word
	RTL
endmacro

; The bank the tile definitions are read from, into the pointer's bank
; byte, as every column builder sets it: the level's tables, or the
; overworld's while its tileset is loaded. A 8-bit.
macro SMW_LevelDimensions_DefinitionBank()
	LDA.b #SMW_Map16Data_Main>>16
	STA.b !RAM_SMW_Misc_ScratchRAM0C
	LDA.w !RAM_SMW_Misc_OverworldAndCutsceneGFXToLoad
	CMP.b #$10
	BMI ?Level
	LDA.b #SMW_Map16Data_OverworldLayer1>>16
	STA.b !RAM_SMW_Misc_ScratchRAM0C
?Level:
endmacro

; The definition of the tile whose number, doubled, is in Y: the pointer at
; $0A, as the column builders take it -- through the custom tiles' stub
; where the cartridge has pages past the stock two. A and the index
; registers 16-bit.
macro SMW_LevelDimensions_Definition()
if !Define_SMW_CustomTiles == !TRUE
	JSL.l SMW_CustomTiles_Definition	;\ The definition of a tile on any page (Config/CustomTiles.asm),
	NOP					;/ the size of the stock pair so the block is one size
else
	LDA.w !RAM_SMW_Pointer_Map16Tiles,y
	STA.b !RAM_SMW_Misc_ScratchRAM0A
endif
endmacro

; The palette bit a Layer 2 level under tileset $03 draws its blocks with,
; as the stock Layer 2 builder ORs it into every word: $1000, or nothing.
; A 8-bit, Y 16-bit; leaves the word in $03.
macro SMW_LevelDimensions_Layer2Palette()
	LDY.w #$0000
	LDA.w !RAM_SMW_Misc_LevelTilesetSetting
	CMP.b #$03
	BNE ?Plain
	LDY.w #$1000
?Plain:
	STY.b !RAM_SMW_Misc_ScratchRAM03
endmacro

; A tall level's column: the thirty-two rows of the window, in tilemap
; order, of the column the scrolling direction names. Entered with A and
; the index registers 16-bit and X the direction; the palette word is in
; $03. The tilemap row R shows the one row of the window that is R modulo
; thirty-two, and a row past the level's bottom -- or above its top, which
; reads as past it unsigned -- is the blank tile. The buffer's layout is the
; stock column's: the left tile column's rows at the front, the right's
; eighty bytes on. The upload address is the stock column's too, the
; tilemap's first row, since the buffer is in tilemap order.
;
; The scratch bytes, both tall builders: $03-$04 the palette word, read
; whole into every tile word and so never a byte of anything else; $00-$02
; the block's number, as the stock builders fetch it; $0A-$0C the
; definition's pointer, which the custom tiles' stub moves; and the rest the
; walk's own -- here $06-$07 the tilemap row, $08-$09 the window's first
; row and $0E-$0F the column.
macro SMW_LevelDimensions_TallColumn(column, camera, buffer, addrlo, addrhi, base, screens, kind)
	LDA.b <column>,x
	STA.b !RAM_SMW_Misc_ScratchRAM0E		;> The block column, screen and all
	AND.w #$01F0				;\ The screen's start, from the RAM
	LSR					;| screens
	LSR					;|
	LSR					;|
	LSR					;|
	CLC					;|
	ADC.w #<screens>			;|
	TAX					;/
	SEP.b #$20				; A->8
	LDA.l !RAM_SMW_LevelDimensions_ScreenLo,x
	STA.b !RAM_SMW_Pointer_LoMap16BlockDataLo
	STA.b !RAM_SMW_Pointer_HiMap16BlockDataLo
	LDA.l !RAM_SMW_LevelDimensions_ScreenHi,x
	STA.b !RAM_SMW_Pointer_LoMap16BlockDataHi
	STA.b !RAM_SMW_Pointer_HiMap16BlockDataHi
	LDA.b #!RAM_SMW_Blocks_Map16TableLo>>16
	STA.b !RAM_SMW_Pointer_LoMap16BlockDataBank
	LDA.b #!RAM_SMW_Blocks_Map16TableHi>>16
	STA.b !RAM_SMW_Pointer_HiMap16BlockDataBank
	LDA.b !RAM_SMW_Misc_ScratchRAM0E		;\ The tilemap column: the low
	AND.b #$0F				;| nibble is the tile column, bit 4
	ASL					;| the tilemap screen
	STA.w <addrhi>				;|
	LDA.b !RAM_SMW_Misc_ScratchRAM0E		;|
	AND.b #$10				;|
	BEQ ?Left				;|
	LDA.b #<base>+$04			;|
	BRA ?Screen				;|
?Left:						;|
	LDA.b #<base>				;|
?Screen:					;|
	STA.w <addrlo>				;/
	LDA.b #$00
	STA.l <kind>				;> A column
	%SMW_LevelDimensions_DefinitionBank()
	REP.b #$20				; A->16
	LDA.b <camera>				;\ The window's first row, times
	AND.w #$FFF0				;| sixteen: eight rows above the
	SEC					;| camera's
	SBC.w #!Define_SMW_LevelDimensions_WindowAbove	;|
	STA.b !RAM_SMW_Misc_ScratchRAM08		;/
	LDA.b !RAM_SMW_Misc_ScratchRAM0E
	AND.w #$000F
	STA.b !RAM_SMW_Misc_ScratchRAM0E		;> The column within the screen
	LDX.w #$0000
	STZ.b !RAM_SMW_Misc_ScratchRAM06		;> The tilemap row, times sixteen
?Row:
	LDA.b !RAM_SMW_Misc_ScratchRAM06		;\ The level row this tilemap row
	SEC					;| shows: the window's row that is
	SBC.b !RAM_SMW_Misc_ScratchRAM08		;| it modulo thirty-two
	AND.w #$01F0				;|
	CLC					;|
	ADC.b !RAM_SMW_Misc_ScratchRAM08		;/
	CMP.b !RAM_SMW_LevelDimensions_Height	;> Outside the level: blank
	BCS ?Blank
	ORA.b !RAM_SMW_Misc_ScratchRAM0E
	TAY
	LDA.b [!RAM_SMW_Pointer_LoMap16BlockDataLo],y
	AND.w #$00FF
	STA.b !RAM_SMW_Misc_ScratchRAM00
	LDA.b [!RAM_SMW_Pointer_HiMap16BlockDataLo],y
	STA.b !RAM_SMW_Misc_ScratchRAM01
	LDA.b !RAM_SMW_Misc_ScratchRAM00
	ASL
	TAY
	BRA ?Define
?Blank:
	LDY.w #!Define_SMW_LevelDimensions_BlankTile*2
?Define:
	%SMW_LevelDimensions_Definition()
	LDY.w #$0000
	LDA.b [!RAM_SMW_Misc_ScratchRAM0A],y
	ORA.b !RAM_SMW_Misc_ScratchRAM03
	STA.w <buffer>,x
	INY
	INY
	LDA.b [!RAM_SMW_Misc_ScratchRAM0A],y
	ORA.b !RAM_SMW_Misc_ScratchRAM03
	STA.w <buffer>+$02,x
	INY
	INY
	LDA.b [!RAM_SMW_Misc_ScratchRAM0A],y
	ORA.b !RAM_SMW_Misc_ScratchRAM03
	STA.w <buffer>+$80,x
	INY
	INY
	LDA.b [!RAM_SMW_Misc_ScratchRAM0A],y
	ORA.b !RAM_SMW_Misc_ScratchRAM03
	STA.w <buffer>+$82,x
	INX
	INX
	INX
	INX
	LDA.b !RAM_SMW_Misc_ScratchRAM06
	CLC
	ADC.w #!Define_SMW_LevelDimensions_Row
	STA.b !RAM_SMW_Misc_ScratchRAM06
	CMP.w #!Define_SMW_LevelDimensions_TilemapHeight
	BCC ?Row
endmacro

; A tall level's row: the thirty-two columns of the window, in tilemap
; order, of the row the scrolling direction names -- the window's first
; when the camera moved up, its last when it moved down. Entered with A
; and the index registers 16-bit, X the direction and the palette word in
; $03. The tilemap column C shows the one column of the window that is C
; modulo thirty-two; a column off the level's thirty-two screens, and every
; column of a row outside the level, is the blank tile. The buffer's layout
; and the upload address are the vertical level's row's: the upper tile
; row at the front, the lower eighty bytes on, and the tilemap row the
; level row modulo thirty-two. The walk's scratch: $06-$07 the row, $08-$09
; the window's first column, $0E-$0F the tilemap column, and $00 the
; tilemap row until the first block's number takes it.
macro SMW_LevelDimensions_TallRow(camerax, cameray, buffer, addrlo, addrhi, base, screens, lastrow, kind)
	LDA.b <cameray>
	AND.w #$FFF0
	STA.l <lastrow>				;> The camera's row this row is buffered at
	CLC
	ADC.l SMW_LevelDimensions_RowOffsets,x
	STA.b !RAM_SMW_Misc_ScratchRAM06		;> The row, times sixteen
	LSR					;\ The tilemap row: the row modulo
	LSR					;| thirty-two
	LSR					;|
	LSR					;|
	AND.w #$001F				;/
	STA.b !RAM_SMW_Misc_ScratchRAM00
	SEP.b #$20				; A->8
	AND.b #$03				;\ Sixty-four words a block row
	ASL					;| within a tilemap screen: the
	ASL					;| address's low byte
	ASL					;|
	ASL					;|
	ASL					;|
	ASL					;|
	STA.w <addrhi>				;/
	LDA.b !RAM_SMW_Misc_ScratchRAM00		;\ ...and its high byte, over the
	LSR					;| tilemap screen: the lower pair
	LSR					;| for rows sixteen on, which is
	AND.b #$07				;| the bit the test below reads
	ORA.b #<base>				;|
	BIT.b #$04				;|
	BEQ ?Upper				;|
	AND.b #$FB				;|
	ORA.b #$08				;|
?Upper:						;|
	STA.w <addrlo>				;/
	LDA.b #$01
	STA.l <kind>				;> A row
	%SMW_LevelDimensions_DefinitionBank()
	LDA.b #!RAM_SMW_Blocks_Map16TableLo>>16
	STA.b !RAM_SMW_Pointer_LoMap16BlockDataBank
	LDA.b #!RAM_SMW_Blocks_Map16TableHi>>16
	STA.b !RAM_SMW_Pointer_HiMap16BlockDataBank
	REP.b #$20				; A->16
	LDA.b <camerax>				;\ The window's first column: eight
	LSR					;| left of the camera's
	LSR					;|
	LSR					;|
	LSR					;|
	SEC					;|
	SBC.w #!Define_SMW_LevelDimensions_WindowLeft	;|
	STA.b !RAM_SMW_Misc_ScratchRAM08		;/
	LDA.b !RAM_SMW_Misc_ScratchRAM06		;\ A row outside the level: every
	CMP.b !RAM_SMW_LevelDimensions_Height	;| column of it off the level, so
	BCC ?Inside				;| every column blank
	LDA.w #$0200				;|
	STA.b !RAM_SMW_Misc_ScratchRAM08		;/
?Inside:
	LDX.w #$0000
	STZ.b !RAM_SMW_Misc_ScratchRAM0E		;> The tilemap column
?Column:
	LDA.b !RAM_SMW_Misc_ScratchRAM0E		;\ The level column this tilemap
	SEC					;| column shows: the window's column
	SBC.b !RAM_SMW_Misc_ScratchRAM08		;| that is it modulo thirty-two
	AND.w #$001F				;|
	CLC					;|
	ADC.b !RAM_SMW_Misc_ScratchRAM08		;/
	CMP.w #!Define_SMW_LevelDimensions_Screens*$10	;> Off the level's screens: blank
	BCS ?Blank
	PHA
	PHX
	LSR					;\ Its screen's start, from the RAM
	LSR					;| screens
	LSR					;|
	LSR					;|
	CLC					;|
	ADC.w #<screens>			;|
	TAX					;|
	SEP.b #$20				; A->8
	LDA.l !RAM_SMW_LevelDimensions_ScreenLo,x	;|
	STA.b !RAM_SMW_Pointer_LoMap16BlockDataLo	;|
	STA.b !RAM_SMW_Pointer_HiMap16BlockDataLo	;|
	LDA.l !RAM_SMW_LevelDimensions_ScreenHi,x	;|
	STA.b !RAM_SMW_Pointer_LoMap16BlockDataHi	;|
	STA.b !RAM_SMW_Pointer_HiMap16BlockDataHi	;|
	REP.b #$20				; A->16
	PLX
	PLA					;/
	AND.w #$000F				;\ The block: the row's bytes, then
	ORA.b !RAM_SMW_Misc_ScratchRAM06		;| the column
	TAY					;/
	LDA.b [!RAM_SMW_Pointer_LoMap16BlockDataLo],y
	AND.w #$00FF
	STA.b !RAM_SMW_Misc_ScratchRAM00
	LDA.b [!RAM_SMW_Pointer_HiMap16BlockDataLo],y
	STA.b !RAM_SMW_Misc_ScratchRAM01
	LDA.b !RAM_SMW_Misc_ScratchRAM00
	ASL
	TAY
	BRA ?Define
?Blank:
	LDY.w #!Define_SMW_LevelDimensions_BlankTile*2
?Define:
	%SMW_LevelDimensions_Definition()
	LDY.w #$0000
	LDA.b [!RAM_SMW_Misc_ScratchRAM0A],y
	ORA.b !RAM_SMW_Misc_ScratchRAM03
	STA.w <buffer>,x
	INY
	INY
	LDA.b [!RAM_SMW_Misc_ScratchRAM0A],y
	ORA.b !RAM_SMW_Misc_ScratchRAM03
	STA.w <buffer>+$80,x
	INX
	INX
	INY
	INY
	LDA.b [!RAM_SMW_Misc_ScratchRAM0A],y
	ORA.b !RAM_SMW_Misc_ScratchRAM03
	STA.w <buffer>,x
	INY
	INY
	LDA.b [!RAM_SMW_Misc_ScratchRAM0A],y
	ORA.b !RAM_SMW_Misc_ScratchRAM03
	STA.w <buffer>+$80,x
	INX
	INX
	INC.b !RAM_SMW_Misc_ScratchRAM0E
	LDA.b !RAM_SMW_Misc_ScratchRAM0E
	CMP.w #$0020
	BCS ?Done
	JMP.w ?Column				;> Too far back for a branch
?Done:
endmacro


;#############################################################################################################
;# Where it goes: behind the extended level header's block, or the Lunar
;# Magic tables', or the per-level code's, or at the
;# packed head -- Config/LevelBank.asm works the address out -- and ahead of
;# the custom palettes, whose blobs are the packed head's growing end.
;#############################################################################################################

; Place the table, the heights and the stubs. Called from %SMW_PlaceLevelBank
; behind the extended level header's block.
macro SMW_PlaceLevelDimensions()
if !Define_SMW_LevelDimensions == !TRUE
	assert pc() == !Loc_SMW_LevelBank_Dimensions, "The level dimensions must follow the extended level header, the Lunar Magic tables, the per-level code, or lead the level bank: the table has to sit at one address per cartridge."

; The table, a fragment the editor writes rows into.
namespace SMW_LevelDimensions
	incsrc "levels/properties/level-dimensions.asm"
	assert pc() == SMW_LevelDimensions_Mode+!Define_SMW_LevelDimensionsTableBytes, "The level dimensions table is not $200 rows. Check levels/properties/level-dimensions.asm."
namespace off

; The thirty-two heights, in pixels -- also each screen's bytes in the
; Map16 tables -- as Lunar Magic's expanded level format numbers them:
; $00 the stock twenty-seven rows, $1C the whole $3800-byte tile buffer as
; one column, $1D-$1F shorter than the screen.
SMW_LevelDimensions_Heights:
	dw $01B0,$01C0,$01D0,$0200,$0220,$0250,$0260,$0280	; 00-07
	dw $02A0,$02C0,$02F0,$0310,$0340,$0380,$03B0,$0400	; 08-0F
	dw $0440,$04A0,$0510,$0590,$0630,$0700,$0800,$0950	; 10-17
	dw $0B30,$0E00,$12A0,$1C00,$3800,$0100,$00F0,$00E0	; 18-1F

; Which level modes take a height of their own: the horizontal modes whose
; layout tables are the standard horizontal ones (SMW_LevelDataLayoutTables_
; Layer1LoPtrs, Banks/Bank00.asm). A vertical mode, a boss room and the two
; modes that pair a horizontal Layer 1 with a vertical Layer 2 keep the
; stock layout whatever the level's byte says.
SMW_LevelDimensions_Accepts:
	db $01,$01,$01,$00,$00,$00,$00,$00	; 00-07
	db $00,$00,$00,$00,$01,$00,$01,$01	; 08-0F
	db $00,$01,$00,$00,$00,$00,$00,$00	; 10-17
	db $00,$00,$00,$00,$00,$00,$01,$01	; 18-1F

; Which of those draw Layer 2 out of objects -- the modes whose Layer 2
; column builder is the horizontal one (SMW_BufferScrollingTiles_Layer2_Main,
; Banks/Bank05.asm) -- and so have Layer 2 rows to buffer in a tall level.
SMW_LevelDimensions_Layer2Objects:
	db $00,$01,$01,$00,$00,$00,$00,$00	; 00-07
	db $00,$00,$00,$00,$00,$00,$00,$01	; 08-0F
	db $00,$00,$00,$00,$00,$00,$00,$00	; 10-17
	db $00,$00,$00,$00,$00,$00,$00,$01	; 18-1F

; The row a vertical scroll buffers, from the camera's row, times sixteen:
; the window's first row when the camera moved up, its last when it moved
; down -- indexed by the scrolling direction, $00 up and $02 down.
SMW_LevelDimensions_RowOffsets:
	dw -!Define_SMW_LevelDimensions_WindowAbove
	dw !Define_SMW_LevelDimensions_WindowBelow

; The four vertical spawn windows a horizontal level's sprites keep to under
; the list format, as offsets from the camera's Y: Lunar Magic's four pairs,
; the top a row less than the word it keeps and the bottom a row more. The
; first is the default, and the last is the whole level.
SMW_LevelDimensions_SpawnTop:
	dw -$00CF,-$003F,-$008F,-$400F
SMW_LevelDimensions_SpawnBottom:
	dw $01C0,$0130,$0170,$4010

; The columns the vertical pass spawns within, as offsets from the camera's
; X: the stock walker's own spread, a little either side of the screen.
!Define_SMW_LevelDimensions_SpawnLeft	= $0040
!Define_SMW_LevelDimensions_SpawnRight	= $0140

;#############################################################################################################
;# The load: the level's height, and everything the game reads from it.
;#############################################################################################################

; The level's height and the camera's floor, from the loading level's byte:
; the stock height unless the byte names another and the level is one it
; applies to -- a horizontal mode of the standard layout
; (SMW_LevelDimensions_Accepts), and the level itself rather than an
; entrance room the load put in its place, told by the Layer 1 pointer the
; load resolved being the level's own table entry, which the six doorway
; rooms' and Chocolate Island 2's chosen rooms' are not. The floor is the
; height less the screen, less a row unless B shows it. Called from the two
; loads below with AXY 16-bit; returns with A 16-bit, the height in its
; direct page pair and the floor in !RAM_SMW_LevelDimensions_MaxCameraY.
SMW_LevelDimensions_Size:
	LDA.w #!Define_SMW_LevelDimensions_StockHeight
	STA.b !RAM_SMW_LevelDimensions_Height
	STZ.b !RAM_SMW_Misc_ScratchRAM02		;> The level's byte: none until shown otherwise
	LDA.l !RAM_SMW_LevelNumberStash_LoadedLevel
	AND.w #$01FF
	STA.b !RAM_SMW_Misc_ScratchRAM00		;> The level, as the table's index
	ASL					;\ Times three: the pointer
	CLC					;| table's stride
	ADC.b !RAM_SMW_Misc_ScratchRAM00		;/
	TAX
	LDA.l SMW_SpecifySublevelToLoad_Layer1DataPtrs,x
	CMP.b !RAM_SMW_Pointer_Layer1DataLo
	BNE .Sized				;> Another room's data: the stock height
	SEP.b #$20				; A->8
	LDA.l SMW_SpecifySublevelToLoad_Layer1DataPtrs+$02,x
	CMP.b !RAM_SMW_Pointer_Layer1DataBank
	BNE .Sized8
	LDX.b !RAM_SMW_Misc_ScratchRAM00
	LDA.l SMW_LevelDimensions_Mode,x
	AND.b #!Define_SMW_LevelDimensions_ModeMask|!Define_SMW_LevelDimensions_BottomRow
	STA.b !RAM_SMW_Misc_ScratchRAM02
	LDY.w #$0001				;\ The level's mode, from its
	LDA.b [!RAM_SMW_Pointer_Layer1DataLo],y	;| header's second byte --
	REP.b #$20				;| widened before the transfer,
	AND.w #$001F				;| since a 16-bit X takes the
	TAX					;| whole accumulator, hidden
	SEP.b #$20				;/ byte and all
	LDA.l SMW_LevelDimensions_Accepts,x
	BNE .Height
	STZ.b !RAM_SMW_Misc_ScratchRAM02		;> Not a level this applies to
	BRA .Sized8
.Height:
	REP.b #$20				; A->16
	LDA.b !RAM_SMW_Misc_ScratchRAM02
	AND.w #!Define_SMW_LevelDimensions_ModeMask
	ASL
	TAX
	LDA.l SMW_LevelDimensions_Heights,x
	STA.b !RAM_SMW_LevelDimensions_Height
.Sized8:
	REP.b #$20				; A->16
.Sized:
	LDA.b !RAM_SMW_LevelDimensions_Height	;\ The camera's floor: the height
	SEC					;| less the screen...
	SBC.w #!Define_SMW_LevelDimensions_ScreenHeight	;|
	STA.b !RAM_SMW_Misc_ScratchRAM04		;/
	SEP.b #$20				; A->8
	LDA.b !RAM_SMW_Misc_ScratchRAM02
	AND.b #!Define_SMW_LevelDimensions_BottomRow
	BNE .Floor				;> ...the whole bottom row on show
	REP.b #$20				; A->16
	LDA.b !RAM_SMW_Misc_ScratchRAM04		;\ ...or less a row again, the
	SEC					;| one the stock game keeps under
	SBC.w #!Define_SMW_LevelDimensions_Row	;| the screen's bottom
	STA.b !RAM_SMW_Misc_ScratchRAM04		;/
.Floor:
	REP.b #$20				; A->16
	LDA.b !RAM_SMW_Misc_ScratchRAM04
	STA.l !RAM_SMW_LevelDimensions_MaxCameraY
	RTS

; The bank $05 load hook lands here, in place of the SEP and the read that
; follow the stock load's last store of the Layer 2 scroll pair, once the
; level's pointers are resolved and its entrance placed -- the seam the
; Lunar Magic tables' stub takes when those are on. The height and the floor
; are measured here, ahead of the two readers that run before the load
; below: the RAM initialisation's vertical-scroll gate and the tables'
; relative placement. Entered with whatever widths the paths into
; CODE_05DA17 left and the data bank $05. Where the tables are on the stub
; hands on to theirs past its stock-figure writes; otherwise it makes the
; displaced pair itself.
SMW_LevelDimensions_Measure:
	PHP
	REP.b #$30				; AXY->16
	JSR.w SMW_LevelDimensions_Size
	PLP
if !Define_SMW_LunarMagicLevels == !TRUE
	REP.b #$30				;\ The tables' stub, past its stock figures
	JML.l SMW_LunarMagicLevels_ScrollSettings_Sized	;/ (Config/LunarMagicLevels.asm)
else
	SEP.b #$30				;\ The displaced pair
	LDA.w !RAM_SMW_Overworld_LevelNumberLo	;|
	RTL					;/
endif

; The bank $00 hook lands here, in place of the store of the last screen
; that follows the RAM initialisation in game mode $11: the level's Layer 1
; pointer is resolved, the entrance placed and the camera mirrors written,
; and neither the camera routine nor the level data load has run. Entered
; with AXY 8-bit and the data bank $00; scratch $00-$0F is free between the
; routines of the load, as the offset routine after this treats it.
;
; The height is the stock one unless the loading level's own byte names
; another and the level is one it applies to: a horizontal mode of the
; standard layout (SMW_LevelDimensions_Accepts), and the level itself rather
; than an entrance room the load put in its place -- told by the Layer 1
; pointer the load resolved being the level's own table entry, which the
; six doorway rooms' and Chocolate Island 2's chosen rooms' are not.
; Everything else is derived: the camera's floor is the height less the
; screen, less a row unless B shows it; a column's two transfers are the
; rows times four bytes, forty each at most; a generated block must stay
; above the tilemap's height, or the level's past it; and a screen's start
; is the last screen's plus the height, thirty-two times.
SMW_LevelDimensions_Init:
	PHP
	REP.b #$30				; AXY->16
	JSR.w SMW_LevelDimensions_Size		;> Again, now the load has settled which room it loads
	LDA.w #$0000
	STA.l !RAM_SMW_LevelDimensions_CameraFloor	;\ The floor by direction: the top for
	STA.l !RAM_SMW_LevelDimensions_CameraFloor+$02	;| up and down, and for the rest where
	LDA.b !RAM_SMW_Mirror_CurrentLayer1YPosLo	;| the camera already is, which the
	STA.l !RAM_SMW_LevelDimensions_CameraFloor+$04	;/ scroll check keeps current
	LDA.w #$FFFF
	STA.l !RAM_SMW_LevelDimensions_LastRowL1	;\ No row buffered yet
	STA.l !RAM_SMW_LevelDimensions_LastRowL2	;/
	LDA.b !RAM_SMW_LevelDimensions_Height
	CMP.w #!Define_SMW_LevelDimensions_TilemapHeight+$01
	BCS .Tall
	LDA.w #!Define_SMW_LevelDimensions_TilemapHeight	;\ A generated block stays in the
	STA.l !RAM_SMW_LevelDimensions_GenerateBound	;/ tilemap's rows, as ever
	LDA.b !RAM_SMW_LevelDimensions_Height	;\ The rows times four: two tiles
	LSR					;| of two bytes a row, split at
	LSR					;/ forty bytes
	CMP.w #!Define_SMW_LevelDimensions_ColumnDma
	BCS .Split
	STA.l !RAM_SMW_LevelDimensions_ColumnDma1	;> Sixteen rows or fewer: one transfer
	LDA.w #$0000
	STA.l !RAM_SMW_LevelDimensions_ColumnDma2
	BRA .Kind				;> A is still the zero: not tall
.Split:
	SEC
	SBC.w #!Define_SMW_LevelDimensions_ColumnDma
	STA.l !RAM_SMW_LevelDimensions_ColumnDma2
	LDA.w #!Define_SMW_LevelDimensions_ColumnDma
	STA.l !RAM_SMW_LevelDimensions_ColumnDma1
	LDA.w #$0000
	BRA .Kind
.Tall:
	STA.l !RAM_SMW_LevelDimensions_GenerateBound	;> ...or in the level's, past them
	LDA.w #!Define_SMW_LevelDimensions_ColumnDma	;\ A window's column is the whole
	STA.l !RAM_SMW_LevelDimensions_ColumnDma1	;| tilemap column
	STA.l !RAM_SMW_LevelDimensions_ColumnDma2	;/
	LDA.w #$0001
.Kind:
	SEP.b #$20				; A->8
	STA.l !RAM_SMW_LevelDimensions_Tall
	LDA.b #$00
	STA.l !RAM_SMW_LevelDimensions_RowJump
	STA.l !RAM_SMW_LevelDimensions_UploadKindL1
	STA.l !RAM_SMW_LevelDimensions_UploadKindL2
	STA.l !RAM_SMW_LevelDimensions_SpriteRowBase
	STA.l !RAM_SMW_LevelDimensions_SpawnWindow	;> The default window, until the Lunar Magic tables name one
	STA.l !RAM_SMW_LevelDimensions_SpriteVerticalPass
	REP.b #$20				; A->16
	LDA.b !RAM_SMW_Mirror_CurrentLayer1YPosLo	;\ No vertical movement yet
	STA.l !RAM_SMW_LevelDimensions_LastSpawnY	;/
	LDA.w #!RAM_SMW_Blocks_Map16TableLo	;> The first screen starts the table
	LDX.w #$0000
.Screen:
	SEP.b #$20				; A->8
	STA.l !RAM_SMW_LevelDimensions_ScreenLo,x
	XBA
	STA.l !RAM_SMW_LevelDimensions_ScreenHi,x
	XBA
	REP.b #$20				; A->16
	CLC
	ADC.b !RAM_SMW_LevelDimensions_Height	;> And each after it a height on
	INX
	CPX.w #!Define_SMW_LevelDimensions_Screens
	BNE .Screen
	PLP
	LDA.b #$20				;\ The displaced pair: the last
	STA.b !RAM_SMW_Camera_LastScreenHoriz	;/ screen the camera may reach
	RTL

;#############################################################################################################
;# The object pass: a screen's pointer, and the vertical screen jump.
;#############################################################################################################

; The bank $05 hook at the head of each layer's object pass lands here, in
; place of the level mode read and the first boss-room compare: the vertical
; screen jump is a fact about one layer's stream, so it starts each pass at
; nothing. Entered with AXY 8-bit; leaves the compare's flags for the branch
; under the hook.
SMW_LevelDimensions_BeginLayer:
	LDA.b #$00
	STA.l !RAM_SMW_LevelDimensions_RowJump
	LDA.w !RAM_SMW_Misc_LevelModeSetting	;\ The displaced pair
	CMP.b #$09				;/
	RTL

; The object loader's hook lands here, in place of the first read of the
; screen's three-byte pointer out of the per-mode table: entered with AXY
; 8-bit, Y the screen's index times three, $00-$02 and $0D-$0F pointing at
; the mode's low- and high-plane tables, and the stock reads of the second
; and third bytes still to come. For a horizontal layer the two pointers
; are moved onto a six-byte record built from the RAM screens -- the
; screen's start, with the vertical screen jump added to the high byte, and
; the two tables' banks -- less Y, so the reads that follow find the record
; at the index they were about to use. A vertical layer keeps the stock
; tables; a stock-height level reads the same numbers either way.
SMW_LevelDimensions_ObjectPointer:
	PHX
	LDA.b !RAM_SMW_Misc_LevelLayoutFlags
	LDX.w !RAM_SMW_Misc_CurrentLayerBeingProcessedLo
	BEQ .Layer1
	LSR
.Layer1:
	AND.b #$01
	BNE .Displaced				;> A vertical layer: the stock tables stand
	LDA.w !RAM_SMW_Blocks_ScreenToPlaceCurrentObject
	CPX.b #$00
	BEQ .Screen
	ORA.b #!Define_SMW_LevelDimensions_Layer2Screen	;> Layer 2's screens are the second sixteen
.Screen:
	TAX
	JSR.w SMW_LevelDimensions_BuildRecord
	LDA.l !RAM_SMW_LevelDimensions_Record+$01	;\ The vertical screen jump over
	CLC					;| the start's high byte:
	ADC.l !RAM_SMW_LevelDimensions_RowJump	;| thirty-two rows a unit,
	STA.l !RAM_SMW_LevelDimensions_Record+$01	;| $200 bytes
	STA.l !RAM_SMW_LevelDimensions_Record+$04	;/
	REP.b #$20				; A->16
	TYA					;\ The record, less the index the
	EOR.w #$FFFF				;| reads add back
	SEC					;|
	ADC.w #!RAM_SMW_LevelDimensions_Record	;/
	STA.b !RAM_SMW_Misc_ScratchRAM00
	CLC
	ADC.w #$0003
	STA.b !RAM_SMW_Misc_ScratchRAM0D
	SEP.b #$20				; A->8
	LDA.b #!RAM_SMW_LevelDimensions_Record>>16
	STA.b !RAM_SMW_Misc_ScratchRAM02
	STA.b !RAM_SMW_Misc_ScratchRAM0F
.Displaced:
	PLX
	LDA.b [!RAM_SMW_Misc_ScratchRAM00],y	;\ The displaced pair: the pointer's
	STA.b !RAM_SMW_Pointer_LoMap16BlockDataLo	;/ first byte
	RTL

; Extended object 01, the screen jump, as the object pointer table
; dispatches it under the define: the stock jump -- the five screen bits of
; the first byte into both screen counters -- and, on a horizontal layer,
; the second byte's low nibble as the vertical screen jump, in units of
; thirty-two rows, for every object after it. Entered as the stock routine
; is, with AXY 8-bit, the record's first two bytes in $0A and $0B, and a
; bank $0D return address on the stack: the return goes through the stock
; routine's own RTS.
SMW_LevelDimensions_ScreenJump:
	LDA.b !RAM_SMW_Misc_ScratchRAM0A
	AND.b #$1F
	STA.w !RAM_SMW_Blocks_ScreenToPlaceCurrentObject
	STA.w !RAM_SMW_Blocks_ScreenToPlaceNextObject
	LDA.b !RAM_SMW_Misc_ScratchRAM0B
	AND.b #$0F
	BRA SMW_LevelDimensions_JumpRows

; Extended object 03, the swapped screen jump, the same way: the first
; byte's five bits are the vertical jump and the second byte's nibble the
; screen, which is what a level one screen wide and the whole buffer tall
; needs. On a vertical layer, where the vertical bits mean nothing, it is
; the stock jump.
SMW_LevelDimensions_SwappedJump:
	JSR.w SMW_LevelDimensions_LayerIsVertical
	BNE SMW_LevelDimensions_ScreenJump
	LDA.b !RAM_SMW_Misc_ScratchRAM0B
	AND.b #$0F
	STA.w !RAM_SMW_Blocks_ScreenToPlaceCurrentObject
	STA.w !RAM_SMW_Blocks_ScreenToPlaceNextObject
	LDA.b !RAM_SMW_Misc_ScratchRAM0A
	AND.b #$1F

; The vertical jump both land on, A the rows in units of thirty-two.
SMW_LevelDimensions_JumpRows:
	ASL					;> Rows times thirty-two is $200 bytes: two of the high byte
	PHA
	JSR.w SMW_LevelDimensions_LayerIsVertical
	BNE .Return
	PLA
	STA.l !RAM_SMW_LevelDimensions_RowJump
	JML.l SMW_ExtendedObj01_ScreenJump_Return
.Return:
	PLA
	JML.l SMW_ExtendedObj01_ScreenJump_Return

; Whether the layer being placed is vertical: Z clear if so. A 8-bit.
SMW_LevelDimensions_LayerIsVertical:
	LDA.b !RAM_SMW_Misc_LevelLayoutFlags
	LDX.w !RAM_SMW_Misc_CurrentLayerBeingProcessedLo
	BEQ .Layer1
	LSR
.Layer1:
	AND.b #$01
	RTS

; The block generator's hook lands here, in place of the first read of the
; screen's pointer out of the per-mode table, the same seam as the object
; loader's: A 8-bit, XY 16-bit, Y the screen's index times three, $04-$06
; the table, X the layer doubled and live after the hook. The same record,
; without the jump -- a generated block's Y is a position, not a record.
SMW_LevelDimensions_GeneratePointer:
	LDA.b !RAM_SMW_Misc_ScratchRAM09		;> The layer's own vertical bit
	AND.b #$01
	BNE .Displaced
	PHX
	LDA.w !RAM_SMW_Misc_CurrentLayerBeingProcessedLo
	BEQ .Layer1
	LDA.b !RAM_SMW_Blocks_XPosHi
	ORA.b #!Define_SMW_LevelDimensions_Layer2Screen
	BRA .Screen
.Layer1:
	LDA.b !RAM_SMW_Blocks_XPosHi
.Screen:
	REP.b #$20				;\ Widened before the transfer: a
	AND.w #$00FF				;| 16-bit X takes the whole
	TAX					;| accumulator, hidden byte and all
	SEP.b #$20				;/
	JSR.w SMW_LevelDimensions_BuildRecord	;> The whole record; the reads take its first three bytes
	REP.b #$20				; A->16
	TYA
	EOR.w #$FFFF
	SEC
	ADC.w #!RAM_SMW_LevelDimensions_Record
	STA.b !RAM_SMW_Misc_ScratchRAM04
	SEP.b #$20				; A->8
	LDA.b #!RAM_SMW_LevelDimensions_Record>>16
	STA.b !RAM_SMW_Misc_ScratchRAM06
	PLX
.Displaced:
	LDA.b [!RAM_SMW_Misc_ScratchRAM04],y	;\ The displaced pair
	STA.b !RAM_SMW_Pointer_LoMap16BlockDataLo	;/
	RTL

; The six-byte record the three pointer hooks above hand the stock reads:
; the screen's start out of the RAM screens, twice over, each copy with
; its Map16 table's bank behind it. X the screen's entry, at either index
; width; A 8-bit, and not kept.
SMW_LevelDimensions_BuildRecord:
	LDA.l !RAM_SMW_LevelDimensions_ScreenLo,x
	STA.l !RAM_SMW_LevelDimensions_Record
	STA.l !RAM_SMW_LevelDimensions_Record+$03
	LDA.l !RAM_SMW_LevelDimensions_ScreenHi,x
	STA.l !RAM_SMW_LevelDimensions_Record+$01
	STA.l !RAM_SMW_LevelDimensions_Record+$04
	LDA.b #!RAM_SMW_Blocks_Map16TableLo>>16
	STA.l !RAM_SMW_LevelDimensions_Record+$02
	LDA.b #!RAM_SMW_Blocks_Map16TableHi>>16
	STA.l !RAM_SMW_LevelDimensions_Record+$05
	RTS

; The block generator's second hook lands here by JSL, in place of the two
; stores that hand its tile routines the camera's edges: A and the index
; registers 16-bit, X and Y the two edges, $0C and $0E the block's X and Y,
; $06 the VRAM address's high byte the stock arithmetic built. In a
; horizontal layer the stock routine tests a block's column alone, since a
; stock level's whole height is in the tilemap, and builds the address's
; high byte out of the whole of the block's Y high byte, which past row
; thirty-one carries into the layer's own bits. Here the high byte is rebuilt
; from the Y high byte's lowest bit -- the tilemap's lower screens, which is
; what a level of thirty-two rows or fewer ever has there, so every such
; level gets the stock byte back -- and a tall level's block outside its
; window, eight rows above the camera's to twenty-three below, or a compact
; level's outside its sixteen (Config/LevelGraphics.asm), has its left edge
; moved past the block so the column test fails and no stripe is written:
; the Map16 tables hold the change, and the window draws it when it gets
; there. A vertical layer is left to the stock test, which is its rows'.
SMW_LevelDimensions_GenerateWindow:
	LDA.b !RAM_SMW_Misc_ScratchRAM09	;\ The layer's vertical bit, before the
	STX.b !RAM_SMW_Misc_ScratchRAM08	;| displaced pair spends its byte
	STY.b !RAM_SMW_Misc_ScratchRAM0A	;/
	AND.w #$0001
	BNE .Return				;> A vertical layer
	SEP.b #$20				; A->8
	LDA.w !RAM_SMW_Misc_CurrentLayerBeingProcessedLo	;\ The high byte: the layer's
	BEQ .Base1				;| tilemap, the column's screen
	LDA.b #(!VRAM_SMW_Layer2TilemapVRAMLocation>>8)	;| and the two row bits as built,
	BRA .Base				;| and the lower screens' bit
.Base1:						;|
	LDA.b #(!VRAM_SMW_Layer1TilemapVRAMLocation>>8)	;|
.Base:						;|
	STA.b !RAM_SMW_Misc_ScratchRAM04	;|
	LDA.b !RAM_SMW_Misc_ScratchRAM06	;|
	AND.b #$07				;|
	ORA.b !RAM_SMW_Misc_ScratchRAM04	;|
	STA.b !RAM_SMW_Misc_ScratchRAM06	;|
	LDA.b !RAM_SMW_Blocks_YPosHi		;|
	AND.b #$01				;|
	ASL					;|
	ASL					;|
	ASL					;|
	TSB.b !RAM_SMW_Misc_ScratchRAM06	;/
	REP.b #$20				; A->16
if !Define_SMW_LevelGraphics == !TRUE
	JSL.l SMW_LevelGraphics_IsCompact	;> Carry set for a compact level
else
	CLC					;\ The same four bytes, so the block is one size
	NOP #3					;/
endif
	LDX.w #$0010				;\ A compact level's window: a row above
	LDY.w #$0100				;/ the camera's, sixteen rows
	BCS .Window
	LDA.l !RAM_SMW_LevelDimensions_Tall
	AND.w #$00FF
	BEQ .Return
	LDX.w #!Define_SMW_LevelDimensions_WindowAbove	;\ A tall level's: eight above,
	LDY.w #!Define_SMW_LevelDimensions_TilemapHeight	;/ thirty-two rows
.Window:
	STX.b !RAM_SMW_Misc_ScratchRAM00	;> The rows above, in pixels
	STY.b !RAM_SMW_Misc_ScratchRAM02	;> The window's height
	LDA.b !RAM_SMW_Mirror_CurrentLayer1YPosLo
	LDX.w !RAM_SMW_Misc_CurrentLayerBeingProcessedLo
	BEQ .Camera
	LDA.b !RAM_SMW_Mirror_CurrentLayer2YPosLo
.Camera:
	AND.w #$FFF0
	SEC
	SBC.b !RAM_SMW_Misc_ScratchRAM00	;\ The block's distance into the
	STA.b !RAM_SMW_Misc_ScratchRAM00	;| window from its first row,
	LDA.b !RAM_SMW_Misc_ScratchRAM0E	;| unsigned, so a block above it
	AND.w #$FFF0				;| is past its end too
	SEC					;|
	SBC.b !RAM_SMW_Misc_ScratchRAM00	;|
	CMP.b !RAM_SMW_Misc_ScratchRAM02	;/
	BCC .Return
	LDA.b !RAM_SMW_Misc_ScratchRAM0C	;\ Outside: the left edge past the
	AND.w #$FFF0				;| block, so the column test fails
	CLC					;|
	ADC.w #$0010				;|
	STA.b !RAM_SMW_Misc_ScratchRAM08	;/
.Return:
	RTL

;#############################################################################################################
;# The camera: whether vertical scrolling opens.
;#############################################################################################################

; The RAM-initialisation hook in bank $00 lands here, in place of the read
; and compare that decide whether vertical scrolling opens -- the camera
; starting anywhere but the floor opens it. The stock compares the camera's
; low byte with $C0, and does here while the floor is $C0; a level with
; another floor compares the whole word with it. Entered with AXY 8-bit;
; leaves the compare's flags for the branch under the hook. Where the Lunar
; Magic tables are on too, their stub owns the seam and carries the same
; compare (Config/LunarMagicLevels.asm).
SMW_LevelDimensions_ScrollOpens:
	REP.b #$20				; A->16
	LDA.l !RAM_SMW_LevelDimensions_MaxCameraY
	CMP.w #$00C0
	BEQ .Stock
	LDA.b !RAM_SMW_Mirror_CurrentLayer1YPosLo
	CMP.l !RAM_SMW_LevelDimensions_MaxCameraY
	SEP.b #$20				; A->8
	RTL
.Stock:
	SEP.b #$20				; A->8
	LDA.b !RAM_SMW_Mirror_CurrentLayer1YPosLo	;\ The displaced pair
	CMP.b #$C0				;/
	RTL

;#############################################################################################################
;# The upload: a column's transfers sized to the height, a row's routed to
;# the vertical level's.
;#############################################################################################################

; The two upload hooks land here in place of the layout flag read and mask
; that pick the column-shaped or the row-shaped upload: a horizontal level's
; pending row upload is row-shaped too. AXY 8-bit; leaves Z for the branch
; under the hook.
SMW_LevelDimensions_UploadKind1:
	LDA.b !RAM_SMW_Misc_LevelLayoutFlags
	AND.b #$01
	ORA.l !RAM_SMW_LevelDimensions_UploadKindL1
	RTL

SMW_LevelDimensions_UploadKind2:
	LDA.b !RAM_SMW_Misc_LevelLayoutFlags
	AND.b #$02
	ORA.l !RAM_SMW_LevelDimensions_UploadKindL2
	RTL

; One tilemap column's transfer, as the stock upload makes its four: A the
; bytes, X the buffer's low word, both 16-bit; the VRAM address and the
; increment already set. Nothing for a transfer of no bytes. The DMA channel
; is the one the stock upload uses.
SMW_LevelDimensions_Transfer:
	BEQ .None
	STA.w DMA[!Define_SMW_TilemapUploadDMAChannel].SizeLo
	STX.w DMA[!Define_SMW_TilemapUploadDMAChannel].SourceLo
	LDA.w #((!REGISTER_WriteToVRAMPortLo&$0000FF)<<8)|$01
	STA.w DMA[!Define_SMW_TilemapUploadDMAChannel].Parameters
	SEP.b #$20				; A->8
	LDA.b #!RAM_SMW_Blocks_Layer1TilesToUploadBuffer>>16
	STA.w DMA[!Define_SMW_TilemapUploadDMAChannel].SourceBank
	LDA.b #($01<<!Define_SMW_TilemapUploadDMAChannel)
	STA.w !REGISTER_DMAEnable
	REP.b #$20				; A->16
.None:
	RTS

SMW_LevelDimensions_UploadColumns1:
	%SMW_LevelDimensions_UploadColumns(!RAM_SMW_Blocks_Layer1VRAMUploadAddressLo, !RAM_SMW_Blocks_Layer1VRAMUploadAddressHi, !RAM_SMW_Blocks_Layer1TilesToUploadBuffer, SMW_UploadLevelLayer1And2Tilemaps_DoneUpdatingLayer1)

SMW_LevelDimensions_UploadColumns2:
	%SMW_LevelDimensions_UploadColumns(!RAM_SMW_Blocks_Layer2VRAMUploadAddressLo, !RAM_SMW_Blocks_Layer2VRAMUploadAddressHi, !RAM_SMW_Blocks_Layer2TilesToUploadBuffer, SMW_UploadLevelLayer1And2Tilemaps_DoneUpdatingLayer2)

;#############################################################################################################
;# The tile buffering: a stock-height column's screen, and a tall level's
;# columns and rows.
;#############################################################################################################

SMW_LevelDimensions_ColumnPointer1:
	%SMW_LevelDimensions_ColumnPointer(!RAM_SMW_Camera_Layer1RowColumnToUpdateLeftUpLo, $0000)

SMW_LevelDimensions_ColumnPointer2:
	%SMW_LevelDimensions_ColumnPointer(!RAM_SMW_Camera_InteractiveLayer2RowColumnToUpdateLeftUpLo, !Define_SMW_LevelDimensions_Layer2Screen)

; The two column builders' takeovers, in place of each builder's opening
; PHP, REP and level mode read: a level that is not tall is handed straight
; back to the stock builder, which reads the RAM screens through the
; pointer hook above; a tall one has its column built here and returns as
; the builder would, the flags restored. Entered from the stock dispatch
; with AXY 8-bit.
SMW_LevelDimensions_Column1:
	PHP
	REP.b #$30				; AXY->16
	LDA.l !RAM_SMW_LevelDimensions_Tall
	AND.w #$00FF
	BNE .Tall
	LDA.w !RAM_SMW_Misc_LevelModeSetting	;> The displaced read
	JML.l SMW_BufferScrollingTiles_Layer1_HorizontalLevel_DimensionsLanding
.Tall:
	STZ.b !RAM_SMW_Misc_ScratchRAM03		;> Layer 1 draws its blocks as they are
	LDA.b !RAM_SMW_Camera_Layer1ScrollingDirection
	AND.w #$00FF
	TAX
	%SMW_LevelDimensions_TallColumn(!RAM_SMW_Camera_Layer1RowColumnToUpdateLeftUpLo, !RAM_SMW_Mirror_CurrentLayer1YPosLo, !RAM_SMW_Blocks_Layer1TilesToUploadBuffer, !RAM_SMW_Blocks_Layer1VRAMUploadAddressLo, !RAM_SMW_Blocks_Layer1VRAMUploadAddressHi, $20, $0000, !RAM_SMW_LevelDimensions_UploadKindL1)
	PLP
	RTL

SMW_LevelDimensions_Column2:
	PHP
	REP.b #$30				; AXY->16
	LDA.l !RAM_SMW_LevelDimensions_Tall
	AND.w #$00FF
	BNE .Tall
	LDA.w !RAM_SMW_Misc_LevelModeSetting	;> The displaced read
	JML.l SMW_BufferScrollingTiles_Layer2_HorizontalLevel_DimensionsLanding
.Tall:
	SEP.b #$20				; A->8
	%SMW_LevelDimensions_Layer2Palette()
	REP.b #$20				; A->16
	LDA.b !RAM_SMW_Camera_Layer2ScrollingDirection
	AND.w #$00FF
	TAX
	%SMW_LevelDimensions_TallColumn(!RAM_SMW_Camera_InteractiveLayer2RowColumnToUpdateLeftUpLo, !RAM_SMW_Mirror_CurrentLayer2YPosLo, !RAM_SMW_Blocks_Layer2TilesToUploadBuffer, !RAM_SMW_Blocks_Layer2VRAMUploadAddressLo, !RAM_SMW_Blocks_Layer2VRAMUploadAddressHi, $30, !Define_SMW_LevelDimensions_Layer2Screen, !RAM_SMW_LevelDimensions_UploadKindL2)
	PLP
	RTL

; The two row builders, one per layer, called from the scroll check below
; with A and the index registers 16-bit and X the direction.
SMW_LevelDimensions_Row1:
	STZ.b !RAM_SMW_Misc_ScratchRAM03
	%SMW_LevelDimensions_TallRow(!RAM_SMW_Mirror_CurrentLayer1XPosLo, !RAM_SMW_Mirror_CurrentLayer1YPosLo, !RAM_SMW_Blocks_Layer1TilesToUploadBuffer, !RAM_SMW_Blocks_Layer1VRAMUploadAddressLo, !RAM_SMW_Blocks_Layer1VRAMUploadAddressHi, $20, $0000, !RAM_SMW_LevelDimensions_LastRowL1, !RAM_SMW_LevelDimensions_UploadKindL1)
	RTS

SMW_LevelDimensions_Row2:
	SEP.b #$20				; A->8
	%SMW_LevelDimensions_Layer2Palette()
	REP.b #$20				; A->16
	%SMW_LevelDimensions_TallRow(!RAM_SMW_Mirror_CurrentLayer2XPosLo, !RAM_SMW_Mirror_CurrentLayer2YPosLo, !RAM_SMW_Blocks_Layer2TilesToUploadBuffer, !RAM_SMW_Blocks_Layer2VRAMUploadAddressLo, !RAM_SMW_Blocks_Layer2VRAMUploadAddressHi, $30, !Define_SMW_LevelDimensions_Layer2Screen, !RAM_SMW_LevelDimensions_LastRowL2, !RAM_SMW_LevelDimensions_UploadKindL2)
	RTS

;#############################################################################################################
;# The sprite list: Lunar Magic's format, its vertical base and its window.
;#############################################################################################################

; The two sprite header reads in bank $05 land here, in place of the read
; and the six-bit mask: the list-format bit is kept for the walker and the
; memory setting is the low five bits, as Lunar Magic reads the byte. A
; 8-bit; leaves the setting in A for the store under the hook.
SMW_LevelDimensions_SpriteHeader:
	LDA.b [!RAM_SMW_Pointer_SpriteListDataLo]
	AND.b #!Define_SMW_LevelDimensions_SpriteList
	STA.l !RAM_SMW_LevelDimensions_SpriteList
	LDA.b [!RAM_SMW_Pointer_SpriteListDataLo]
	AND.b #!Define_SMW_LevelDimensions_SpriteMemory
	RTL

; The walker's read of a record's first byte lands here by JML, in place of
; the compare and branch that ended the stock list at $FF: A the byte, Y on
; it, A 8-bit, XY at the base's index width. A byte that is not $FF is a
; record, handed back. An $FF under the stock header ends the list; under
; Lunar Magic's it opens a command: $FE ends the list, $FF is a record whose
; first byte is $FF -- Y is left on that byte, which is the record's own --
; and anything else is the vertical base for the records after it, in the Y
; high byte's units, which is the value doubled.
SMW_LevelDimensions_SpriteRecord:
	CMP.b #$FF
	BNE .Record
	LDA.l !RAM_SMW_LevelDimensions_SpriteList
	BEQ .End
	INY
	LDA.b [!RAM_SMW_Pointer_SpriteListDataLo],y
	CMP.b #!Define_SMW_LevelDimensions_ListEnd
	BEQ .End
	CMP.b #$FF
	BEQ .Escaped
	ASL
	STA.l !RAM_SMW_LevelDimensions_SpriteRowBase
	INY
	JML.l SMW_ParseLevelSpriteList_LoadSpriteLoopStrt
.Escaped:
	LDA.b #$FF
.Record:
	XBA					;> The record's first byte kept in B
	LDA.l !RAM_SMW_LevelDimensions_SpriteVerticalPass
	BNE .Vertical
	XBA
	JML.l SMW_ParseLevelSpriteList_RecordHead
.Vertical:
	XBA
	JMP.w SMW_LevelDimensions_SpriteVerticalRecord
.End:
	LDA.l !RAM_SMW_LevelDimensions_SpriteVerticalPass
	BNE .Done
	JML.l SMW_ParseLevelSpriteList_Return02A84B
.Done:
	SEP.b #$10				; XY->8: SA-1 Pack's walker runs them 16-bit, and the head loads them 8-bit
	JMP.w SMW_LevelDimensions_SpriteHorizontal

; The walker's screen-boundary test lands here by JML, in place of the store
; of the boundary's high byte and the early return a boundary off the
; level's left edge takes -- after the pack's return frame is built on the
; SA-1 base, so a walk that ends in the no-free-slot return unwinds as ever,
; and before its index widening, so the head's loads are the same 8-bit
; ones on both. Under the list format in a horizontal level, when the
; camera's Y has moved since the last pass, the list is walked first for
; the records on the rows the window's edge swept since then -- its top
; edge when the camera moved up, its bottom when it moved down, from the
; row the edge was on to the row it is on, since a falling camera crosses
; more than a row between two walks -- within the columns around the
; camera. The records come back through the seam above, one at a time, to
; the routine below, and the pass's end hands on to the horizontal walk.
; A the boundary's high byte, AXY 8-bit; $06-$0F are this pass's own, the
; walker's $00-$05 being spent.
SMW_LevelDimensions_SpriteWalk:
	STA.b !RAM_SMW_Misc_ScratchRAM01		;> The boundary's high byte, for the walk after
	LDA.l !RAM_SMW_LevelDimensions_SpriteList
	BEQ .None
	LDA.b !RAM_SMW_Misc_LevelLayoutFlags
	LSR
	BCS .None				;> A vertical level spawns by its rows already
	LDA.l !RAM_SMW_LevelDimensions_SpawnWindow
	AND.b #$03
	ASL
	TAX
	REP.b #$20				; A->16
	LDA.b !RAM_SMW_Mirror_CurrentLayer1YPosLo
	CMP.l !RAM_SMW_LevelDimensions_LastSpawnY
	BEQ .Still
	PHA
	BCC .Up
	CLC					;\ Down: the bottom edge, from where
	ADC.l SMW_LevelDimensions_SpawnBottom,x	;| it was to where it is
	AND.w #$FFF0				;|
	STA.b !RAM_SMW_Misc_ScratchRAM0E		;|
	LDA.l !RAM_SMW_LevelDimensions_LastSpawnY	;|
	CLC					;|
	ADC.l SMW_LevelDimensions_SpawnBottom,x	;|
	AND.w #$FFF0				;|
	STA.b !RAM_SMW_Misc_ScratchRAM06		;/
	BRA .Edge
.Up:
	CLC					;\ Up: the top edge, likewise
	ADC.l SMW_LevelDimensions_SpawnTop,x	;|
	AND.w #$FFF0				;|
	STA.b !RAM_SMW_Misc_ScratchRAM06		;|
	LDA.l !RAM_SMW_LevelDimensions_LastSpawnY	;|
	CLC					;|
	ADC.l SMW_LevelDimensions_SpawnTop,x	;|
	AND.w #$FFF0				;|
	STA.b !RAM_SMW_Misc_ScratchRAM0E		;/
.Edge:
	PLA
	STA.l !RAM_SMW_LevelDimensions_LastSpawnY	;> The rows swept: $06 the first, $0E the last
	LDA.b !RAM_SMW_Mirror_CurrentLayer1XPosLo	;\ The columns: a little either
	SEC					;| side of the screen
	SBC.w #!Define_SMW_LevelDimensions_SpawnLeft	;|
	STA.b !RAM_SMW_Misc_ScratchRAM08		;|
	LDA.b !RAM_SMW_Mirror_CurrentLayer1XPosLo	;|
	CLC					;|
	ADC.w #!Define_SMW_LevelDimensions_SpawnRight	;|
	STA.b !RAM_SMW_Misc_ScratchRAM0A		;/
	SEP.b #$20				; A->8
	LDA.b #$01
	STA.l !RAM_SMW_LevelDimensions_SpriteVerticalPass
	LDA.b #$00
	STA.l !RAM_SMW_LevelDimensions_SpriteRowBase
	LDX.b #$00
	JML.l SMW_ParseLevelSpriteList_WalkStart
.Still:
	SEP.b #$20				; A->8
.None:
; The horizontal walk, from the pass's end or where there was none: no
; vertical pass and no base, since a walk reads the list from its first
; record; the early return the boundary's high byte decides; X cleared
; for the head, whose SA-1 arm loads Y alone. AXY 8-bit.
SMW_LevelDimensions_SpriteHorizontal:
	LDA.b #$00
	STA.l !RAM_SMW_LevelDimensions_SpriteVerticalPass
	STA.l !RAM_SMW_LevelDimensions_SpriteRowBase
	LDA.b !RAM_SMW_Misc_ScratchRAM01
	BMI .Return
	LDX.b #$00
	JML.l SMW_ParseLevelSpriteList_WalkStart
.Return:
	JML.l SMW_ParseLevelSpriteList_Return02A84B

; One record of the vertical pass: A its first byte, Y on it, X its slot,
; A 8-bit, XY at the base's index width. A record on the rows swept,
; within the columns and not yet spawned goes through the stock spawn,
; with its own column in the low byte the horizontal walk fills from the
; screen boundary; every other record is stepped over the stock way.
SMW_LevelDimensions_SpriteVerticalRecord:
	PHA
	AND.b #$F0
	STA.b !RAM_SMW_Misc_ScratchRAM0C
	PLA
	AND.b #$01
	CLC
	ADC.l !RAM_SMW_LevelDimensions_SpriteRowBase
	STA.b !RAM_SMW_Misc_ScratchRAM0D		;> The record's Y, whole
	REP.b #$20				; A->16
	LDA.b !RAM_SMW_Misc_ScratchRAM0C		;\ Above the first row swept
	SEC					;|
	SBC.b !RAM_SMW_Misc_ScratchRAM06		;|
	BMI .Next16				;/
	LDA.b !RAM_SMW_Misc_ScratchRAM0E		;\ Below the last
	SEC					;|
	SBC.b !RAM_SMW_Misc_ScratchRAM0C		;|
	BMI .Next16				;/
	SEP.b #$20				; A->8
	INY
	LDA.b [!RAM_SMW_Pointer_SpriteListDataLo],y	;> XXXXssss
	DEY
	PHA
	AND.b #$F0
	STA.b !RAM_SMW_Misc_ScratchRAM00		;> The column, as the boundary's low byte
	STA.b !RAM_SMW_Misc_ScratchRAM0C
	PLA
	AND.b #$0F
	STA.b !RAM_SMW_Misc_ScratchRAM0D
	LDA.b [!RAM_SMW_Pointer_SpriteListDataLo],y	;\ The screen's fifth bit, from
	AND.b #$02				;| the first byte
	ASL					;|
	ASL					;|
	ASL					;|
	ORA.b !RAM_SMW_Misc_ScratchRAM0D		;|
	STA.b !RAM_SMW_Misc_ScratchRAM0D		;/ The record's X, whole
	REP.b #$20				; A->16
	LDA.b !RAM_SMW_Misc_ScratchRAM0C		;\ Left of the columns
	SEC					;|
	SBC.b !RAM_SMW_Misc_ScratchRAM08		;|
	BMI .Next16				;/
	LDA.b !RAM_SMW_Misc_ScratchRAM0A		;\ Right of them
	SEC					;|
	SBC.b !RAM_SMW_Misc_ScratchRAM0C		;|
	BMI .Next16				;/
	SEP.b #$20				; A->8
	LDA.l !RAM_SMW_Sprites_LoadStatus,x
	BNE .Next
	INY					;> On the second byte, as the spawn has it
	JMP.w SMW_LevelDimensions_SpriteSpawn
.Next16:
	SEP.b #$20				; A->8
.Next:
	INY					;> On the second byte, as the stride expects
	JML.l SMW_ParseLevelSpriteList_LoadNextSprite

; The walker's load-status check lands here by JML, in place of the read and
; the branch that skip a record already spawned and the mark of one that is
; not -- SA-1 Pack's own stub for the same on the sa1 base: X the record's
; slot, Y on its second byte, A 8-bit, XY at the base's index width, $00-$05
; the walker's own. A record already spawned is skipped as ever. Under the
; list format, in a horizontal level, so is one outside the level's vertical
; window: the record's Y -- its four row bits, its fifth in the high byte
; and the base over them -- against the camera's Y plus the window's top and
; bottom, signed. The window is one of four, the byte the Lunar Magic
; tables' load named or the first.
SMW_LevelDimensions_SpriteWindow:
	LDA.l !RAM_SMW_Sprites_LoadStatus,x
	BNE .Skip
	LDA.l !RAM_SMW_LevelDimensions_SpriteList
	BEQ .Spawn
	LDA.b !RAM_SMW_Misc_LevelLayoutFlags
	LSR
	BCS .Spawn				;> A vertical level spawns as the stock does
	DEY
	LDA.b [!RAM_SMW_Pointer_SpriteListDataLo],y
	INY
	PHA
	AND.b #$F0
	STA.b !RAM_SMW_Misc_ScratchRAM06
	PLA
	AND.b #$01
	CLC
	ADC.l !RAM_SMW_LevelDimensions_SpriteRowBase
	STA.b !RAM_SMW_Misc_ScratchRAM07		;> The record's Y, whole
	PHX
	REP.b #$20				; A->16, the window's index whole into an X of either width
	LDA.l !RAM_SMW_LevelDimensions_SpawnWindow
	AND.w #$0003
	ASL
	TAX
	LDA.b !RAM_SMW_Mirror_CurrentLayer1YPosLo
	CLC
	ADC.l SMW_LevelDimensions_SpawnTop,x
	STA.b !RAM_SMW_Misc_ScratchRAM08
	LDA.b !RAM_SMW_Misc_ScratchRAM06
	SEC
	SBC.b !RAM_SMW_Misc_ScratchRAM08		;\ Above the window's top
	BMI .Outside				;/
	LDA.b !RAM_SMW_Mirror_CurrentLayer1YPosLo
	CLC
	ADC.l SMW_LevelDimensions_SpawnBottom,x
	SEC
	SBC.b !RAM_SMW_Misc_ScratchRAM06		;\ Below its bottom
	BMI .Outside				;/
	SEP.b #$20				; A->8
	PLX
	BRA .Spawn
.Outside:
	SEP.b #$20				; A->8
	PLX
.Skip:
	JML.l SMW_ParseLevelSpriteList_LoadNextSprite
.Spawn:
; The spawn of a record, from either walk: marked, its slot in $02, on to
; the stock spawn from the landing after the mark. X the slot, at the
; base's index width; Y on the record's second byte; A 8-bit.
SMW_LevelDimensions_SpriteSpawn:
	LDA.b #$01
	STA.l !RAM_SMW_Sprites_LoadStatus,x
	STX.b !RAM_SMW_Misc_ScratchRAM02
	JML.l SMW_ParseLevelSpriteList_SpriteWindowLanding

; The off-screen routines' bottom test lands here, in place of the high
; byte's read, carry and compare that erase a sprite that has fallen past
; the stock level's bottom -- a Y of $1B0 or more: the sprite's Y against
; the level's own height, which is the same line on the stock level. X the
; slot, at the base's index width; leaves N clear for the erasing branch
; under the hook, as the compare did. One for the normal sprites' tables and
; one for the cluster sprites', in the four copies of the routine.
SMW_LevelDimensions_SpriteBottom:
	LDA.w !RAM_SMW_NorSpr_YPosHi,x
	XBA
	LDA.b !RAM_SMW_NorSpr_YPosLo_x
	REP.b #$20				; A->16
	SEC
	SBC.b !RAM_SMW_LevelDimensions_Height	;> Negative: still in the level
	SEP.b #$20				; A->8, the flags kept
	RTL

SMW_LevelDimensions_ClusterBottom:
	LDA.w !RAM_SMW_ClusterSpr_YPosHi,x
	XBA
	LDA.w !RAM_SMW_ClusterSpr_YPosLo,x
	REP.b #$20				; A->16
	SEC
	SBC.b !RAM_SMW_LevelDimensions_Height
	SEP.b #$20				; A->8, the flags kept
	RTL

; The spawn's Y high byte lands here, in place of the mask and the store:
; A the record's first byte, X the sprite's slot, AXY 8-bit. The stock
; mask -- the fifth row bit alone, or the extra bits with it where the
; custom sprites keep them there -- with the vertical base added over it,
; which is nothing under the stock list.
SMW_LevelDimensions_SpriteRow:
if !Define_SMW_CustomSprites == !TRUE
	AND.b #$01
else
	AND.b #$0D
endif
	CLC
	ADC.l !RAM_SMW_LevelDimensions_SpriteRowBase
	STA.w !RAM_SMW_NorSpr_YPosHi,x
	RTL

;#############################################################################################################
;# The scroll check: rows as well as columns, for a tall level.
;#############################################################################################################

; The bank $05 hook lands here, in place of the width change, layout flag
; read and mask that follow the row-or-column calculation: A and the index
; registers 16-bit, the flags pushed by the routine's own PHP. A level that
; is not tall is handed straight back. A tall one is checked the stock way
; for each layer's columns -- a camera X on a new column buffers the column
; at the edge it moved towards and forgets the other edge's -- and, when no
; column is owed, for its rows: a camera Y on a new row buffers the row at
; the edge it moved towards. One buffer a layer a frame, as the stock has
; it; a row owed in a frame a column took is buffered the next, eight rows
; outside the screen. Layer 2's rows are checked only where the mode draws
; Layer 2 out of objects. Returns as the routine would, the flags pulled.
;
; First, for every level, the camera's Y goes into the third entry of the
; floor table the vertical scroll reads: a level without vertical scrolling
; sends its camera to that entry when the player rises above the scroll
; line, which on the stock level is the bottom it never left, and on a tall
; one must be where the camera already is rather than a floor screens below.
SMW_LevelDimensions_ScrollCheck:
	LDA.b !RAM_SMW_Mirror_CurrentLayer1YPosLo	;\ No scrolling up past here without
	STA.l !RAM_SMW_LevelDimensions_CameraFloor+$04	;/ vertical scrolling
	LDA.l !RAM_SMW_LevelDimensions_Tall
	AND.w #$00FF
	BNE .Tall
	SEP.b #$20				; A->8, the displaced three
	LDA.b !RAM_SMW_Misc_LevelLayoutFlags
	AND.b #$01
	JML.l SMW_CheckIfLevelTilemapsNeedScrollUpdate_DimensionsLanding
.Tall:
	LDA.b !RAM_SMW_Camera_Layer1ScrollingDirection
	AND.w #$00FF
	TAX
	LDA.b !RAM_SMW_Mirror_CurrentLayer1XPosLo
	AND.w #$FFF0
	CMP.b !RAM_SMW_Camera_XYPositionOfLastLayer1VRAMUpdateLeftUpLo,x
	BEQ .Rows1
	STA.b !RAM_SMW_Camera_XYPositionOfLastLayer1VRAMUpdateLeftUpLo,x
	TXA
	EOR.w #$0002
	TAX
	LDA.w #$FFFF
	STA.b !RAM_SMW_Camera_XYPositionOfLastLayer1VRAMUpdateLeftUpLo,x
	JSL.l SMW_BufferScrollingTiles_Layer1_Main
	REP.b #$30				; AXY->16
	BRA .Layer2
.Rows1:
	LDA.b !RAM_SMW_Mirror_CurrentLayer1YPosLo
	AND.w #$FFF0
	CMP.l !RAM_SMW_LevelDimensions_LastRowL1
	BEQ .Layer2
	LDX.w #$0000				;\ Up, unless the camera is lower
	BCC .Up1				;| than it was
	LDX.w #$0002				;/
.Up1:
	JSR.w SMW_LevelDimensions_Row1
.Layer2:
	LDA.w !RAM_SMW_Misc_LevelModeSetting
	AND.w #$00FF
	TAX
	LDA.l SMW_LevelDimensions_Layer2Objects,x
	AND.w #$00FF
	BEQ .Done
	LDA.b !RAM_SMW_Camera_Layer2ScrollingDirection
	AND.w #$00FF
	TAX
	LDA.b !RAM_SMW_Mirror_CurrentLayer2XPosLo
	AND.w #$FFF0
	CMP.b !RAM_SMW_Camera_XYPositionOfLastInteractiveLayer2VRAMUpdateLeftUpLo,x
	BEQ .Rows2
	STA.b !RAM_SMW_Camera_XYPositionOfLastInteractiveLayer2VRAMUpdateLeftUpLo,x
	TXA
	EOR.w #$0002
	TAX
	LDA.w #$FFFF
	STA.b !RAM_SMW_Camera_XYPositionOfLastInteractiveLayer2VRAMUpdateLeftUpLo,x
	JSL.l SMW_BufferScrollingTiles_Layer2_Main
	BRA .Done
.Rows2:
	LDA.b !RAM_SMW_Mirror_CurrentLayer2YPosLo
	AND.w #$FFF0
	CMP.l !RAM_SMW_LevelDimensions_LastRowL2
	BEQ .Done
	LDX.w #$0000
	BCC .Up2
	LDX.w #$0002
.Up2:
	JSR.w SMW_LevelDimensions_Row2
.Done:
	PLP
	RTL

; The screen exit the player takes, in bank $05 in place of the branch and
; the read that pick a vertical level's Y screen over the X one: entered with
; AXY 8-bit, A the layout flags' bit 0 and X the player's X screen; returns
; the index into the exit tables in X. A vertical level indexes them by its
; Y screen, unclamped as in the stock game: above the top it is $FF, the
; slot CODE_05DBAC has just written Yoshi's wings' bonus-level exit to, so
; reading screen 0 there would send the wings to that screen's exit. A
; horizontal level of fewer than $35 rows indexes them by its X screen. A taller one --
; Lunar Magic's rule, so its levels' exits are where it put them -- is a
; grid: as many screens across as the tile buffer holds at the height, an
; eight-bit row of the level's rows split into as many bands as fit the
; thirty-two exits, and the exit the band's first screen plus the X screen.
; From $1C1 rows one screen and thirty-two bands, from $12B two and sixteen,
; from $E1 three and ten, and below that $380 rows over the height screens
; and thirty-two over that bands. The divisions are subtraction loops, the
; largest quotient thirty-two, so the stub runs alike on either CPU.
SMW_LevelDimensions_ExitScreen:
	LSR					;\ A vertical level: the Y screen,
	BCC .Horizontal				;| unclamped
	LDX.b !RAM_SMW_Player_YPosHi		;/
	RTL
.Horizontal:
	LDA.b !RAM_SMW_Player_YPosHi
	BMI .Stock				;> Above the top: the X screen
	REP.b #$30				; AXY->16
	LDA.b !RAM_SMW_LevelDimensions_Height
	LSR
	LSR
	LSR
	LSR
	CMP.w #$0035
	BCC .Stock				;> Under $35 rows: the X screen
	STA.b !RAM_SMW_Misc_ScratchRAM00	;> The rows
	LDY.w #$0001				;\ The screens across, in Y, and
	LDX.w #$0020				;| the bands, in X
	CMP.w #$01C1				;|
	BCS .Grid				;|
	INY					;|
	LDX.w #$0010				;|
	CMP.w #$012B				;|
	BCS .Grid				;|
	INY					;|
	LDX.w #$000A				;|
	CMP.w #$00E1				;|
	BCS .Grid				;/
	STA.b !RAM_SMW_Misc_ScratchRAM02	;\ The screens the buffer holds,
	LDA.w #$0380				;| and the bands thirty-two exits
	JSR.w SMW_LevelDimensions_Divide	;| make of them
	TXY					;|
	STX.b !RAM_SMW_Misc_ScratchRAM02	;|
	LDA.w #$0020				;|
	JSR.w SMW_LevelDimensions_Divide	;/
.Grid:
	STY.b !RAM_SMW_Misc_ScratchRAM04	;> Screens across
	STX.b !RAM_SMW_Misc_ScratchRAM06	;> Bands
	STX.b !RAM_SMW_Misc_ScratchRAM02
	LDA.b !RAM_SMW_Misc_ScratchRAM00
	JSR.w SMW_LevelDimensions_Divide
	STX.b !RAM_SMW_Misc_ScratchRAM02	;> Rows a band
	LDA.b !RAM_SMW_Player_YPosLo
	LSR
	LSR
	LSR
	LSR
	JSR.w SMW_LevelDimensions_Divide	;> The player's band
	CPX.b !RAM_SMW_Misc_ScratchRAM06	;\ The last below the bottom
	BCC .Band				;|
	LDX.b !RAM_SMW_Misc_ScratchRAM06	;|
	DEX					;/
.Band:
	STX.b !RAM_SMW_Misc_ScratchRAM02	;\ Its first exit: the band times
	LDA.w #$0000				;| the screens across
	LDX.b !RAM_SMW_Misc_ScratchRAM04	;|
.Times:						;|
	CLC					;|
	ADC.b !RAM_SMW_Misc_ScratchRAM02	;|
	DEX					;|
	BNE .Times				;/
	SEP.b #$30				; AXY->8
	CLC
	ADC.b !RAM_SMW_Player_XPosHi
	TAX
	RTL
.Stock:
	SEP.b #$30				; AXY->8
	LDX.b !RAM_SMW_Player_XPosHi
	RTL

; A divided by the word at $02, in X: A and XY 16-bit, the divisor nonzero.
; Entered by JML from the head of the background's column builder in bank
; $05 (SMW_BufferScrollingTiles_Layer2_Background) on a cartridge without
; the custom tiles, in place of its PHP, SEP and screen read, with AXY
; 8-bit: the stock background's column, its five rows past the
; twenty-seven the blank tile, sent whole (Config/BackgroundRows.asm) --
; not sized to the level's height, which is not the background's.
SMW_LevelDimensions_BackgroundColumn:
	PHP
	%SMW_BackgroundRows_StockColumn()

SMW_LevelDimensions_Divide:
	LDX.w #$0000
.Loop:
	CMP.b !RAM_SMW_Misc_ScratchRAM02
	BCC .Done
	SBC.b !RAM_SMW_Misc_ScratchRAM02
	INX
	BRA .Loop
.Done:
	RTS

	assert pc()-SMW_LevelDimensions_Mode == !Define_SMW_Block_LevelDimensions, "The level dimensions' block is not the size Config/PackedRuns.asm states. The palettes behind it are read past it, so pin the new figure in Define_SMW_Block_LevelDimensions."
	assert pc() <= !Loc_SMW_LevelBank_RunEnd, "The level dimensions have outgrown the level bank."
endif
endmacro
