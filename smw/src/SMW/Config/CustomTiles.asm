includeonce

;#############################################################################################################
;# Custom tiles: Map16 pages past the stock two, and the objects that place
;# them.
;#
;# The stock game defines 512 Map16 tiles -- pages $00 and $01 -- resolved
;# per tileset at level load through !RAM_SMW_Pointer_Map16Tiles, and every
;# object routine writes one of them. Lunar Magic adds pages $02 to $7F as
;# one flat table, a tile there meaning the same block in every level, with
;# a two-byte "acts-like" word per tile naming the tile it borrows its
;# interaction from, and four standard objects that put such tiles into a
;# level. Setting !Define_SMW_CustomTiles to !TRUE gives this cartridge the
;# same pages, by Lunar Magic's own tile numbers, and the same objects --
;# and Lunar Magic's background pages past the stock table's two.
;#
;# **A page is held or it is not.** GFX/Map16/held-pages.asm names the
;# pages the cartridge holds, one %SMW_CustomTilesPage(xx) a page; the
;# definitions and acts-like words of each are incbin'd by offset out of
;# GFX/Map16/CustomTiles.map16, the container Lunar Magic's own Map16 editor
;# reads and writes, so a project overlays two files and either tool edits
;# the tiles. Pages $02-$05 are always held. Page $00 or $01 named there
;# holds that page's acts-like words, its definitions staying the stock
;# tables.
;#
;# **The page directory** is one row of eight bytes per page, $00-$FF, at
;# the head of this block: the long address of the page's definitions, a
;# zero byte, the long address of its acts-like words, a zero byte. A page
;# not held is a row of zeroes. The pages themselves are in the custom
;# tiles' banks (Config/CustomTilesBank.asm), found only through the rows,
;# which is what lets those banks start wherever the runs below them end.
;# A background page $82-$FF held has its definitions and no acts-like
;# words; rows $80-$81 stay zero, those two pages being the stock
;# background table.
;#
;# **A paged background.** A Layer 2 pointer whose bank byte has its top bit
;# set, other than the stock background's $FF, names a background whose
;# every tile carries its page: two planes, the low bytes and the pages less
;# $80, of two halves of sixteen columns by thirty-two rows -- Lunar Magic's
;# shape, five rows deeper than the stock background's twenty-seven -- which
;# SMW_CustomTiles_Layer2 decodes where the stock load decodes its one, the
;# halves $200 apart where the stock background's are $1B0. The load says
;# which in !RAM_SMW_CustomTiles_BackgroundHalf, and the background's column
;# builder, SMW_CustomTiles_BackgroundColumn, draws a paged background's
;# thirty-two rows into the whole height of the stock tilemap, so it repeats
;# every 512 pixels as the hardware wraps the map; a stock background goes on
;# to the stock builder, and its five rows past the twenty-seven are the
;# blank tile (Config/BackgroundRows.asm). SMW_CustomTiles_BackgroundDefinition draws
;# a background tile from the stock table for pages $80-$81 and from a held
;# page through the directory past them.
;#
;# **The objects**, dispatched from the five tileset tables in bank $0D in
;# place of the five aliases of the water object that hold those numbers on
;# the stock cartridge, and read past the three bytes every standard object
;# has, advancing the level data pointer as the screen exit does:
;#
;# - 22 and 23, four bytes: one page-0 or page-1 tile, its low byte in
;#   byte 3, over the HHHHWWWW rectangle the settings byte spells -- the
;#   generic repeated-tile family's shape, with the tile in the record.
;# - 27 and 29, five to eight bytes: byte 3 is ffpppppp, the form in its
;#   top two bits and the page in the rest, 29 setting page bit 6; byte 4
;#   the tile's low byte. Form 00 places that one tile over HHHHWWWW blocks;
;#   form 01 an hhhhwwww rectangle of consecutive tiles -- a row of the
;#   page being sixteen tiles -- as it is; form 10 such a rectangle, in a
;#   fifth byte, tiled over HHHHWWWW blocks; form 11 the same over 0WWWWWWW
;#   blocks across and, in a sixth byte, HHHHHHHH down. With the settings
;#   byte's high bit set in form 11 an eighth byte names one of Lunar
;#   Magic's conditional flags, which this cartridge reads past and does
;#   not act on: the tiles are placed whatever the flag.
;# - 2D, five bytes: Lunar Magic's reserved user-defined object, read past
;#   and drawing nothing, so a stream carrying one stays in step.
;#
;# The rectangle is walked the way objects 01-0E walk theirs, with the
;# same screen-crossing arithmetic, so a wide object runs on into the next
;# screen and a tall one into the rows below, and a vertical level swaps
;# the axes for these as it does for every object. A count is a nibble --
;# or, in form 11, a byte -- holding blocks less one, and each is counted
;# down through a signed byte after its row or column, as Lunar Magic's
;# cartridge counts it: form 11's height of $80 draws 129 rows, and one of
;# $81-$FF a single row.
;#
;# **Drawing a custom tile.** The four column builders in bank $05 --
;# Layer 1 and Layer 2, horizontal and vertical -- resolve a tile through
;# the pointer table, which has no row past $1FF. A JSL over the two
;# instructions that read it lands on SMW_CustomTiles_Definition, which
;# hands a tile of pages $00-$01 the same pointer, and a tile of a held page
;# the address of its eight bytes through the directory, the bank byte
;# moved to that page's bank for the read and put back to the tables' for
;# the next stock tile. A tile on a page not held draws as tile $025 draws.
;#
;# **Colliding with one.** The player, the sprites, the fireballs and the
;# cape each fetch the tile under a point and hand its page in A and its
;# low byte in !RAM_SMW_Blocks_CurrentlyProcessedMap16TileLo to
;# SMW_ModifyMap16IDForSpecialBlocks, at the four spots Lunar Magic hooks
;# for its own block code. Each JSL becomes one to SMW_CustomTiles_ActsLikeOf,
;# which looks the tile up once -- a tile of pages $00-$01 too, where the
;# cartridge holds their acts-like words -- and again while the word it
;# found names a tile of page $02 or above, as Lunar Magic's own hook
;# chains, and goes on to the stock routine with the tile below $200 it
;# landed on. A tile on a page not held acts like tile $025; a chain that
;# has not landed after eight lookups acts like the cement block $130.
;# Everything downstream, the solid ranges and the special blocks
;# included, sees the stock tile.
;#
;# **A generated tile drops the page.** SMW_GenerateTile keeps bit 0 of the
;# high byte when a page-0 tile is generated over another, and sets it for a
;# page-1 one -- which over a custom tile would leave the page in place. Under
;# the define the two become a store of the page outright, the change Lunar
;# Magic makes there.
;#
;# The directory and the stubs are one block in the run the growable
;# features share (Config/ReservedBank.asm), behind the relocated overworld
;# tables and ahead of the text; the stubs run on either CPU under SA-1 Pack
;# and use no divider, and read the pages by long address, so the pages may
;# sit in any bank either CPU maps ROM in. The define needs a cartridge
;# assembled at 1 MB or larger, which the reservations say rather than
;# letting the image quietly double.
;#############################################################################################################

; Off unless a build asks for it, guarded so --define wins:
; --define Define_SMW_CustomTiles=1 turns the pages and the objects on.
if defined("Define_SMW_CustomTiles") == 0
	!Define_SMW_CustomTiles = !FALSE
endif

; The first page past the stock two, the pages always held from it, and the
; first background page, past the last a foreground tile can name -- and
; the first background page past the stock background table's two.
!Define_SMW_CustomTiles_FirstPage	#= $02
!Define_SMW_CustomTiles_Pages		#= $04
!Define_SMW_CustomTiles_FirstTile	#= !Define_SMW_CustomTiles_FirstPage*$0100
!Define_SMW_CustomTiles_BackgroundPage	#= $80
!Define_SMW_CustomTiles_FirstBackgroundPage	#= $82

; A page: 256 definitions of eight bytes, 256 acts-like words of two.
!Define_SMW_CustomTiles_PageDefinitionBytes	#= $0800
!Define_SMW_CustomTiles_PageActsLikeBytes	#= $0200

; The page directory: one row per page $00-$FF, eight bytes a row -- the
; definitions' long address, a zero byte, the acts-like words' long address,
; a zero byte.
!Define_SMW_CustomTiles_DirectoryRows		#= $0100
!Define_SMW_CustomTiles_DirectoryRowBytes	#= $0008
!Define_SMW_CustomTiles_DirectoryBytes		#= !Define_SMW_CustomTiles_DirectoryRows*!Define_SMW_CustomTiles_DirectoryRowBytes

; What a tile acts like when its chain of acts-like words has not landed
; below page $02 after the depth's lookups: the cement block, Lunar Magic's
; default for a fresh custom tile. And what a tile on a page not held draws
; and acts like: tile $025, the stock empty tile.
!Define_SMW_CustomTiles_ActsLikeDefault	#= $0130
!Define_SMW_CustomTiles_ActsLikeDepth	#= $08
!Define_SMW_CustomTiles_AbsentTile	#= $0025

; What a background tile on a page not held draws: background tile $025,
; the tile the stock load fills a background's tilemap with before it is
; decoded.
!Define_SMW_CustomTiles_AbsentBackgroundTile	#= $0025

; A background's shape: two halves of sixteen columns, the stock
; background's twenty-seven rows deep and a paged one's thirty-two, each
; row sixteen bytes in a plane -- so a half's bytes are its rows times
; sixteen.
!Define_SMW_CustomTiles_StockBackgroundRows	#= $1B
!Define_SMW_CustomTiles_PagedBackgroundRows	#= $20
!Define_SMW_CustomTiles_StockBackgroundHalf	#= $01B0
!Define_SMW_CustomTiles_PagedBackgroundHalf	#= $0200
assert !Define_SMW_CustomTiles_StockBackgroundHalf == !Define_SMW_CustomTiles_StockBackgroundRows*$10, "A stock background half is its rows of sixteen bytes."
assert !Define_SMW_CustomTiles_PagedBackgroundHalf == !Define_SMW_CustomTiles_PagedBackgroundRows*$10, "A paged background half is its rows of sixteen bytes."

; The bank byte of a Layer 2 pointer that names a paged background: its
; data's own bank with the top bit set, the bank's mirror -- where $FF is
; the stock background, and a bank below $80 a stream of objects.
!Define_SMW_CustomTiles_PagedBackgroundBank	#= $80

; Where a page sits in the container: its definitions eight bytes a tile
; from the container's $B0, its acts-like words two a tile from $800B0 --
; the offsets Lunar Magic's format fixes.
!Define_SMW_CustomTiles_ContainerDefinitions	#= $00B0
!Define_SMW_CustomTiles_ContainerActsLike	#= $800B0

; The objects' record grammar. Byte 3 of a 27 or 29: the form in the top
; two bits, the page in the rest; object 29 adds page bit 6.
!Define_SMW_CustomTiles_FormMask	= $C0
!Define_SMW_CustomTiles_PageMask	= $3F
!Define_SMW_CustomTiles_HighPageBit	= $40
!Define_SMW_CustomTiles_WideWidthMask	= $7F	;> form 11's settings byte: the width, less one
!Define_SMW_CustomTiles_ConditionalBit	= $80	;> ...and, set, the eighth byte's presence

;#############################################################################################################
;# The pages held: GFX/Map16/held-pages.asm, one %SMW_CustomTilesPage(xx) a
;# page, ascending, xx two hex digits. Read three times, all under the
;# define: here, where each line only declares its page -- the directory's
;# row names the page's labels, and the custom tiles' banks count what they
;# hold from it -- then twice from %SMW_PlaceCustomTilesBanks, once to emit
;# the definitions of every page from $02 and once the acts-like words of
;# every page.
;#############################################################################################################

; What the fragment is being read for: 0 declaring, 1 the definitions, 2 the
; acts-like words.
!SMW_CustomTilesEmit = 0
!SMW_CustomTilesLastPage #= -1
!SMW_CustomTilesDefinitionPages #= 0
!SMW_CustomTilesActsLikePages #= 0
!SMW_CustomTilesLowActsLike = !FALSE

; Move a block of <Size> bytes about to be emitted to the next custom tiles
; bank when what is left of this one would not hold it: a page is read by a
; sixteen-bit offset from its start, so it never straddles a bank. The last
; byte of a bank is never packed into, so a bank filled to the byte does not
; leave the position in the next one's RATS tag.
macro SMW_CustomTilesFit(Size)
	if (pc()&$FFFF)+(<Size>) > $FFFF
		!SMW_CustomTilesRun #= !SMW_CustomTilesRun+1
		if !SMW_CustomTilesRun >= !Define_SMW_CustomTilesBankCount
			error "The custom tiles' pages have outgrown the banks reserved for them. Hold fewer pages, or assemble with more custom tiles banks (Define_SMW_CustomTilesBankCount)."
		endif
		org ((!Define_SMW_CustomTilesBank+!SMW_CustomTilesRun)<<$10)|$8008
	endif
endmacro

macro SMW_CustomTilesPage(Page)
	!SMW_CustomTilesKey #= $<Page>
	if !SMW_CustomTilesEmit == 0
		if !SMW_CustomTilesKey >= !Define_SMW_CustomTiles_BackgroundPage
			if !SMW_CustomTilesKey < !Define_SMW_CustomTiles_FirstBackgroundPage
				error "GFX/Map16/held-pages.asm names background page $<Page>: pages $80-$81 are the stock background table, which every cartridge has."
			endif
		endif
		if !SMW_CustomTilesKey <= !SMW_CustomTilesLastPage
			error "GFX/Map16/held-pages.asm names page $<Page> out of order or twice: one line a page, ascending."
		endif
		!SMW_CustomTilesLastPage #= !SMW_CustomTilesKey
		!{SMW_CustomTilesHeld_!{SMW_CustomTilesKey}} = <Page>
		if !SMW_CustomTilesKey < !Define_SMW_CustomTiles_BackgroundPage
			!SMW_CustomTilesActsLikePages #= !SMW_CustomTilesActsLikePages+1
		endif
		if !SMW_CustomTilesKey >= !Define_SMW_CustomTiles_FirstPage
			!SMW_CustomTilesDefinitionPages #= !SMW_CustomTilesDefinitionPages+1
		else
			!SMW_CustomTilesLowActsLike = !TRUE
		endif
	elseif !SMW_CustomTilesEmit == 1
		if !SMW_CustomTilesKey >= !Define_SMW_CustomTiles_FirstPage
			%SMW_CustomTilesFit(!Define_SMW_CustomTiles_PageDefinitionBytes)
			!SMW_CustomTilesFrom #= !Define_SMW_CustomTiles_ContainerDefinitions+(!SMW_CustomTilesKey*!Define_SMW_CustomTiles_PageDefinitionBytes)
			!SMW_CustomTilesTo #= !SMW_CustomTilesFrom+!Define_SMW_CustomTiles_PageDefinitionBytes
SMW_CustomTiles_Page<Page>:
			incbin "GFX/Map16/CustomTiles.map16":!SMW_CustomTilesFrom..!SMW_CustomTilesTo
		endif
	elseif !SMW_CustomTilesKey < !Define_SMW_CustomTiles_BackgroundPage
		%SMW_CustomTilesFit(!Define_SMW_CustomTiles_PageActsLikeBytes)
		!SMW_CustomTilesFrom #= !Define_SMW_CustomTiles_ContainerActsLike+(!SMW_CustomTilesKey*!Define_SMW_CustomTiles_PageActsLikeBytes)
		!SMW_CustomTilesTo #= !SMW_CustomTilesFrom+!Define_SMW_CustomTiles_PageActsLikeBytes
SMW_CustomTiles_ActsLike<Page>:
		incbin "GFX/Map16/CustomTiles.map16":!SMW_CustomTilesFrom..!SMW_CustomTilesTo
	endif
endmacro

if !Define_SMW_CustomTiles == !TRUE
	incsrc "GFX/Map16/held-pages.asm"
	; The first page the collision hook looks up: page $02, or page $00 where
	; the cartridge holds acts-like words for either stock page. One operand
	; either way, so the block is one size whatever is held.
	if !SMW_CustomTilesLowActsLike == !TRUE
		!SMW_CustomTilesFirstLookedUp #= $00
	else
		!SMW_CustomTilesFirstLookedUp #= !Define_SMW_CustomTiles_FirstPage
	endif
	!SMW_CustomTilesPageIndex #= !Define_SMW_CustomTiles_FirstPage
	while !SMW_CustomTilesPageIndex < !Define_SMW_CustomTiles_FirstPage+!Define_SMW_CustomTiles_Pages
		if defined("SMW_CustomTilesHeld_!{SMW_CustomTilesPageIndex}") == 0
			error "GFX/Map16/held-pages.asm leaves out one of pages $02-$05, which every cartridge with the custom tiles holds."
		endif
		!SMW_CustomTilesPageIndex #= !SMW_CustomTilesPageIndex+1
	endwhile
endif

;#############################################################################################################
;# Where they go: the directory, then the stubs, as one occupant of the
;# reserved run behind the relocated overworld tables and ahead of the
;# text. The directory leads so that its address is the run's head plus the
;# blocks ahead, the way every occupant's is declared.
;#############################################################################################################

; Place the block. Called from %SMW_PlaceReservedRun at whatever position the
; occupants ahead left.
macro SMW_PlaceCustomTiles()
if !Define_SMW_CustomTiles == !TRUE

; The page directory: a row per page, the definitions' and the acts-like
; words' long addresses for a page held -- pages $00 and $01 having no
; definitions here -- and zeroes for a page not.
SMW_CustomTiles_Pages:
	!SMW_CustomTilesPageIndex #= 0
	while !SMW_CustomTilesPageIndex < !Define_SMW_CustomTiles_DirectoryRows
		if defined("SMW_CustomTilesHeld_!{SMW_CustomTilesPageIndex}")
			if !SMW_CustomTilesPageIndex >= !Define_SMW_CustomTiles_FirstPage
				dl SMW_CustomTiles_Page!{SMW_CustomTilesHeld_!{SMW_CustomTilesPageIndex}}
			else
				dl $000000
			endif
			db $00
			if !SMW_CustomTilesPageIndex < !Define_SMW_CustomTiles_BackgroundPage
				dl SMW_CustomTiles_ActsLike!{SMW_CustomTilesHeld_!{SMW_CustomTilesPageIndex}}
			else
				dl $000000
			endif
			db $00
		else
			dd $00000000,$00000000
		endif
		!SMW_CustomTilesPageIndex #= !SMW_CustomTilesPageIndex+1
	endwhile
	assert pc() == SMW_CustomTiles_Pages+!Define_SMW_CustomTiles_DirectoryBytes, "The custom tiles' page directory is not a row of eight bytes per page."

;#############################################################################################################
;# The column builders' hook.
;#############################################################################################################

; Entered from the four column builders in bank $05, and the compact-level
; builder, in place of the two instructions that turn a tile number into
; the address of its definition: A and the index registers 16-bit, Y the
; tile number doubled, and the three bytes at !RAM_SMW_Misc_ScratchRAM0A
; the pointer the builder reads the eight bytes through, its bank byte
; already the tables'. Leaves the pointer on the tile's definition: the
; stock pointer for a tile of pages $00-$01, the page's own through the
; directory for one held, tile $025's for one not; X kept. The bank byte is
; moved to the page's bank for a custom tile and put back to the tables'
; for the next stock one, since the builder sets it once per column -- a
; bank of $10 or above is always a custom page's, the stock tables' never,
; and the overworld names no custom tile, so its own bank is never the one
; put back.
SMW_CustomTiles_Definition:
	CPY.w #!Define_SMW_CustomTiles_FirstTile*2
	BCS.b .Custom
	LDA.w !RAM_SMW_Pointer_Map16Tiles,y	;> The displaced pair: the stock definition
.Stock:
	STA.b !RAM_SMW_Misc_ScratchRAM0A
	SEP.b #$20				; A->8
	LDA.b !RAM_SMW_Misc_ScratchRAM0C
	CMP.b #$10
	BCC.b .Kept
	LDA.b #SMW_Map16Data_Main>>16		;> A custom tile earlier in the column moved it
	STA.b !RAM_SMW_Misc_ScratchRAM0C
.Kept:
	REP.b #$20				; A->16
	RTL
.Custom:
	PHX
	TYA					;\ The page's row: the page, doubled
	XBA					;| in the high byte, eight bytes a row
	AND.w #$00FE				;|
	ASL					;|
	ASL					;|
	TAX					;/
	LDA.l SMW_CustomTiles_Pages+$02,x	;\ No bank, no page
	AND.w #$00FF				;|
	BEQ.b .Absent				;/
	SEP.b #$20				; A->8
	STA.b !RAM_SMW_Misc_ScratchRAM0C
	REP.b #$20				; A->16
	TYA					;\ The tile's eight bytes in the page
	AND.w #$01FE				;|
	ASL					;|
	ASL					;|
	CLC					;|
	ADC.l SMW_CustomTiles_Pages,x		;|
	STA.b !RAM_SMW_Misc_ScratchRAM0A	;/
	PLX
	RTL
.Absent:
	PLX
	LDA.w !RAM_SMW_Pointer_Map16Tiles+(!Define_SMW_CustomTiles_AbsentTile*2)
	BRA.b .Stock

;#############################################################################################################
;# The collision hook.
;#############################################################################################################

; Entered in place of the JSL to SMW_ModifyMap16IDForSpecialBlocks_Main at
; the four spots that fetch the tile under a point: A 8-bit and the tile's
; page, !RAM_SMW_Blocks_CurrentlyProcessedMap16TileLo its low byte, X and
; Y the caller's own. A tile of pages $00-$01 goes straight on to the stock
; routine unless the cartridge holds acts-like words for one of them, in
; which case the compare at the head is against page $00 and every tile is
; looked up, as Lunar Magic's own hook looks every tile up. Any
; other is looked up through the directory -- its page's acts-like words,
; read with the data bank on the page's bank -- and the word found looked
; up again while it names a tile of page $02 or above, up to the depth
; above, so the stock routine, and everything after it, sees a tile below
; $200: its page in A, its low byte in the same RAM byte. A tile of a page
; with no acts-like words acts like itself below $200 and like tile $025
; above it.
SMW_CustomTiles_ActsLikeOf:
	CMP.b #!SMW_CustomTilesFirstLookedUp	;> $02, or $00 where pages $00-$01 have words: never taken
	BCC.b .Vanilla
	PHX
	PHY
	PHP
	PHB
	REP.b #$10				; XY->16
	SEP.b #$20				; A->8
	XBA					;> The page into B
	LDA.w !RAM_SMW_Blocks_CurrentlyProcessedMap16TileLo
	REP.b #$20				; A->16: the tile
	LDY.w #!Define_SMW_CustomTiles_ActsLikeDepth
.Resolve:
	TAX					;\ The page's row, eight bytes a row
	XBA					;|
	AND.w #$00FF				;|
	ASL					;|
	ASL					;|
	ASL					;|
	PHX					;| ...and the tile kept
	TAX					;/
	LDA.l SMW_CustomTiles_Pages+$06,x	;\ No bank, no words
	AND.w #$00FF				;|
	BEQ.b .Absent				;/
	SEP.b #$20				; A->8
	PHA					;\ The data bank on the page's
	PLB					;/
	REP.b #$20				; A->16
	PLA					;\ The tile's word in the page
	AND.w #$00FF				;|
	ASL					;|
	CLC					;|
	ADC.l SMW_CustomTiles_Pages+$04,x	;|
	TAX					;|
	LDA.w $0000,x				;/
	CMP.w #!Define_SMW_CustomTiles_FirstTile
	BCC.b .Resolved
	DEY
	BNE.b .Resolve
	LDA.w #!Define_SMW_CustomTiles_ActsLikeDefault
	BRA.b .Resolved
.Absent:
	PLA					;\ A tile below $200 is itself,
	CMP.w #!Define_SMW_CustomTiles_FirstTile	;| one above it the absent tile
	BCC.b .Resolved				;|
	LDA.w #!Define_SMW_CustomTiles_AbsentTile	;/
.Resolved:
	SEP.b #$20				; A->8
	PLB					;> The caller's data bank, before the RAM store
	STA.w !RAM_SMW_Blocks_CurrentlyProcessedMap16TileLo
	XBA					;> The page it acts on
	PLP
	PLY
	PLX
.Vanilla:
	JML.l SMW_ModifyMap16IDForSpecialBlocks_Main

;#############################################################################################################
;# The background: a paged background's load, and the definition of a
;# background tile on any page.
;#############################################################################################################

; Entered by JML from SMW_LoadSublevel in place of the compare and branch
; that test the Layer 2 pointer's bank for $FF, the stock background: A
; 8-bit and that bank, XY 16-bit. Every load first says the stock
; background's half, $1B0. A bank of $FF goes on to the stock background's
; load, and one below $80 to the stock object stream's. Any other names a
; paged background, whose data is in the bank less its top bit: two planes,
; each in the stock RLE and ending in $FF $FF, the low bytes then the high,
; each decoding to $400 bytes -- two halves of sixteen columns by
; thirty-two rows, the left half's rows first. A high byte is the tile's
; background page less $80, so 0 and 1 are the stock table's two pages.
; The planes are decoded straight into the two tilemap buffers, each of
; which the stock load sizes at $400 bytes, the high plane over what the
; stock load fills with one page; the half is then $200, and the load goes
; on to the objects as the stock background's does.
SMW_CustomTiles_Layer2:
	PHA
	REP.b #$20				; A->16
	LDA.w #!Define_SMW_CustomTiles_StockBackgroundHalf
	STA.l !RAM_SMW_CustomTiles_BackgroundHalf
	SEP.b #$20				; A->8
	PLA
	CMP.b #$FF
	BEQ.b .Stock
	CMP.b #!Define_SMW_CustomTiles_PagedBackgroundBank
	BCS.b .Paged
	JML.l SMW_LoadSublevel_Layer2Level
.Stock:
	JML.l SMW_LoadSublevel_LM_JMLHere_OriginalBG
.Paged:
	AND.b #!Define_SMW_CustomTiles_PagedBackgroundBank-1
	STA.b !RAM_SMW_Pointer_Layer2DataBank
	LDY.w #$0000
	LDX.w #$0000
	JSR.w SMW_CustomTiles_BackgroundPlane
	LDX.w #!RAM_SMW_Blocks_Layer2TilesHi-!RAM_SMW_Blocks_Layer2TilesLo
	JSR.w SMW_CustomTiles_BackgroundPlane
	REP.b #$20				; A->16
	LDA.w #!Define_SMW_CustomTiles_PagedBackgroundHalf
	STA.l !RAM_SMW_CustomTiles_BackgroundHalf
	SEP.b #$20				; A->8
	LDA.b #SMW_Backgrounds_Layer2>>16	;\ What the stock background's
	STA.b !RAM_SMW_Pointer_Layer2DataBank	;| load leaves behind it
	STZ.w !RAM_SMW_UnusedRAM_CopyOfLevelTilesetSetting	;|
	STZ.w !RAM_SMW_Misc_LevelTilesetSetting	;/
	JML.l SMW_LoadSublevel_Layer2Level

; One plane of a paged background, from the Layer 2 pointer plus Y into
; the low tilemap buffer plus X: a command byte, then a run of the next byte
; repeated (bit 7 set) or the next bytes copied, the low seven bits the
; count less one, to the $FF $FF that ends the plane. Y is left past it. A
; 8-bit, XY 16-bit.
SMW_CustomTiles_BackgroundPlane:
	REP.b #$20				; A->16
	LDA.b [!RAM_SMW_Pointer_Layer2DataLo],y
	CMP.w #$FFFF
	SEP.b #$20				; A->8
	BEQ.b .End
	LDA.b [!RAM_SMW_Pointer_Layer2DataLo],y
	INY
	BIT.b #$80
	BNE.b .Run
	STA.b !RAM_SMW_Misc_ScratchRAM00
.Copy:
	LDA.b [!RAM_SMW_Pointer_Layer2DataLo],y
	INY
	STA.l !RAM_SMW_Blocks_Layer2TilesLo,x
	INX
	DEC.b !RAM_SMW_Misc_ScratchRAM00
	BPL.b .Copy
	BRA.b SMW_CustomTiles_BackgroundPlane
.Run:
	AND.b #$7F
	STA.b !RAM_SMW_Misc_ScratchRAM00
	LDA.b [!RAM_SMW_Pointer_Layer2DataLo],y
	INY
.Fill:
	STA.l !RAM_SMW_Blocks_Layer2TilesLo,x
	INX
	DEC.b !RAM_SMW_Misc_ScratchRAM00
	BPL.b .Fill
	BRA.b SMW_CustomTiles_BackgroundPlane
.End:
	INY
	INY
	RTS

; The definition of background tile A -- its page less $80 in the high
; byte -- into the pointer at !RAM_SMW_Misc_ScratchRAM0A, with Y zero, so
; the eight bytes are read up from it: the stock background table for
; pages $80-$81, a held page's through the directory, and tile $025's for
; a page not held. Called from the background builder in bank $05 in place
; of the shift that indexed the stock table, and from the compact
; background rows; AXY 16-bit, X kept.
SMW_CustomTiles_BackgroundDefinition:
	CMP.w #$0200
	BCS.b .Paged
.Stock:
	ASL
	ASL
	ASL
	CLC
	ADC.w #SMW_Map16Data_Backgrounds&$FFFF
	STA.b !RAM_SMW_Misc_ScratchRAM0A
	SEP.b #$20				; A->8
	LDA.b #SMW_Map16Data_Backgrounds>>16
	STA.b !RAM_SMW_Misc_ScratchRAM0C
	REP.b #$20				; A->16
	LDY.w #$0000
	RTL
.Paged:
	PHX
	PHA
	XBA					;\ The page's row: $80 on, eight
	AND.w #$007F				;| bytes a row
	ORA.w #!Define_SMW_CustomTiles_BackgroundPage	;|
	ASL					;|
	ASL					;|
	ASL					;|
	TAX					;/
	LDA.l SMW_CustomTiles_Pages+$02,x	;\ No bank, no page
	AND.w #$00FF				;|
	BEQ.b .Absent				;/
	SEP.b #$20				; A->8
	STA.b !RAM_SMW_Misc_ScratchRAM0C
	REP.b #$20				; A->16
	PLA					;\ The tile's eight bytes in the
	AND.w #$00FF				;| page
	ASL					;|
	ASL					;|
	ASL					;|
	CLC					;|
	ADC.l SMW_CustomTiles_Pages,x		;|
	STA.b !RAM_SMW_Misc_ScratchRAM0A	;/
	PLX
	LDY.w #$0000
	RTL
.Absent:
	PLA
	PLX
	LDA.w #!Define_SMW_CustomTiles_AbsentBackgroundTile
	BRA.b .Stock

; Entered by JML from the head of the background's column builder in bank
; $05 (SMW_BufferScrollingTiles_Layer2_Background), in place of its PHP,
; SEP and screen read, with AXY 8-bit: the load's initial draw, one column
; of the background a call, !RAM_SMW_Blocks_ScreenToPlaceCurrentObject the
; column. A stock background runs the stock builder and has the five rows
; past its twenty-seven drawn as the blank tile (Config/BackgroundRows.asm).
; A paged one has its column's thirty-two rows built here into the Layer 2
; upload buffer in the stock column's layout -- the left tile column's
; sixty-four tiles at the front, the right's $80 bytes on -- at the stock
; column's upload address. Either way the column is sent whole here, the
; screen being blanked for the whole draw, and no upload is left pending.
SMW_CustomTiles_BackgroundColumn:
	PHP
	SEP.b #$30				; AXY->8
	LDA.l !RAM_SMW_CustomTiles_BackgroundHalf+$01
	CMP.b #!Define_SMW_CustomTiles_PagedBackgroundHalf>>8
	BNE.b .Stock
	JMP.w .Paged
.Stock:
	%SMW_BackgroundRows_StockColumn()
.Paged:
	LDA.w !RAM_SMW_Blocks_ScreenToPlaceCurrentObject	;\ The upload address, as the
	AND.b #$0F				;| stock builder works it out
	ASL					;|
	STA.w !RAM_SMW_Blocks_Layer2VRAMUploadAddressHi	;|
	LDY.b #$30				;|
	LDA.w !RAM_SMW_Blocks_ScreenToPlaceCurrentObject	;|
	AND.b #$10				;|
	BEQ.b .LeftScreen			;|
	LDY.b #$34				;|
.LeftScreen:					;|
	TYA					;|
	STA.w !RAM_SMW_Blocks_Layer2VRAMUploadAddressLo	;/
	REP.b #$30				; AXY->16
	LDA.w !RAM_SMW_Blocks_ScreenToPlaceCurrentObject	;\ The column's first block in the
	AND.w #$000F				;| planes: its column, in the right
	STA.b !RAM_SMW_Misc_ScratchRAM08	;| half $200 on
	LDA.w !RAM_SMW_Blocks_ScreenToPlaceCurrentObject	;|
	AND.w #$0010				;|
	BEQ.b .LeftHalf				;|
	LDA.w #!Define_SMW_CustomTiles_PagedBackgroundHalf	;|
	TSB.b !RAM_SMW_Misc_ScratchRAM08	;/
.LeftHalf:
	LDX.w #$0000
.Block:
	PHX
	LDX.b !RAM_SMW_Misc_ScratchRAM08	;\ The tile: its page less $80
	LDA.l !RAM_SMW_Blocks_Layer2TilesHi,x	;| over its low byte
	XBA					;|
	AND.w #$FF00				;|
	STA.b !RAM_SMW_Misc_ScratchRAM00	;|
	LDA.l !RAM_SMW_Blocks_Layer2TilesLo,x	;|
	AND.w #$00FF				;|
	ORA.b !RAM_SMW_Misc_ScratchRAM00	;/
	PLX
	JSL.l SMW_CustomTiles_BackgroundDefinition
	LDA.b [!RAM_SMW_Misc_ScratchRAM0A],y	;\ Top left, bottom left, top
	STA.w !RAM_SMW_Blocks_Layer2TilesToUploadBuffer,x	;| right, bottom right, as the
	INY					;| stock builder lays them
	INY					;|
	LDA.b [!RAM_SMW_Misc_ScratchRAM0A],y	;|
	STA.w !RAM_SMW_Blocks_Layer2TilesToUploadBuffer+$02,x	;|
	INY					;|
	INY					;|
	LDA.b [!RAM_SMW_Misc_ScratchRAM0A],y	;|
	STA.w !RAM_SMW_Blocks_Layer2TilesToUploadBuffer+$80,x	;|
	INY					;|
	INY					;|
	LDA.b [!RAM_SMW_Misc_ScratchRAM0A],y	;|
	STA.w !RAM_SMW_Blocks_Layer2TilesToUploadBuffer+$82,x	;/
	INX
	INX
	INX
	INX
	LDA.b !RAM_SMW_Misc_ScratchRAM08
	CLC
	ADC.w #$0010
	STA.b !RAM_SMW_Misc_ScratchRAM08
	CPX.w #!Define_SMW_CustomTiles_PagedBackgroundRows*4
	BCC.b .Block
	%SMW_BackgroundRows_Send()
	PLP
	RTL

;#############################################################################################################
;# The objects. Each is entered as every standard object is -- from
;# SMW_ExecutePtr_Long out of a tileset's dispatch table, A, X and Y 8-bit,
;# the level data pointer on the byte after the record's third, the
;# position in !RAM_SMW_Blocks_SubScrPos, the settings byte in
;# !RAM_SMW_Blocks_SizeOrType and the two Map16 write pointers on the
;# screen -- and leaves as one, back into bank $0D's dispatcher, which
;# returns to the loop.
;#
;# The scratch bytes the walk works in:
;#   $00 the width less one, $01 the rows left, $02 the columns left in
;#   the row; $04-$05 the row's start, the two bytes the stock primitives
;#   preserve; $06-$07 the base tile; $08-$09 the selection's width and
;#   height, each less one; $0C-$0D how far into the selection the column
;#   and the row are; $0E-$0F the tile the row starts on.
;#############################################################################################################

; Objects 22 and 23: one tile, its low byte the fourth record byte, its
; page the object number's low bit, over the settings byte's HHHHWWWW.
; The dispatch tables in bank $0D name each routine by the slot's own
; label, which on the stock cartridge is an alias of the water object.
SMW_StandardObj22_DirectTilePage0_Main:
SMW_StandardObj23_DirectTilePage1_Main:
SMW_CustomTiles_Object23:
SMW_CustomTiles_Object22:
	LDY.b #$00
	LDA.b [!RAM_SMW_Pointer_Layer1DataLo],y	;> Byte 3: the tile's low byte
	STA.b !RAM_SMW_Misc_ScratchRAM06
	LDA.b !RAM_SMW_Blocks_ObjectNumber
	AND.b #$01				;> 22 is page 0, 23 page 1
	STA.b !RAM_SMW_Misc_ScratchRAM07
	JSR.w SMW_CustomTiles_SizedByNibbles
	STZ.b !RAM_SMW_Misc_ScratchRAM08		;\ A one-tile selection
	STZ.b !RAM_SMW_Misc_ScratchRAM09		;/
	LDA.b #$01				;> One byte past the three
	JMP.w SMW_CustomTiles_Draw

; Object 2D: Lunar Magic's reserved five-byte object, read past.
SMW_StandardObj2D_UserDefined_Main:
SMW_CustomTiles_Object2D:
	LDA.b #$02
	JSR.w SMW_CustomTiles_Advance
	JMP.w SMW_CustomTiles_Return

; The settings byte's HHHHWWWW as the rectangle: the width less one into
; $00, the height less one into $01.
SMW_CustomTiles_SizedByNibbles:
	LDA.b !RAM_SMW_Blocks_SizeOrType
	AND.b #$0F
	STA.b !RAM_SMW_Misc_ScratchRAM00
	LDA.b !RAM_SMW_Blocks_SizeOrType
	LSR
	LSR
	LSR
	LSR
	STA.b !RAM_SMW_Misc_ScratchRAM01
	RTS

; A's hhhhwwww as the selection: its width less one into $08, its height
; less one into $09.
SMW_CustomTiles_Selection:
	PHA
	AND.b #$0F
	STA.b !RAM_SMW_Misc_ScratchRAM08
	PLA
	LSR
	LSR
	LSR
	LSR
	STA.b !RAM_SMW_Misc_ScratchRAM09
	RTS

; Move the level data pointer A bytes on, past what the record added to
; the three the loop read.
SMW_CustomTiles_Advance:
	CLC
	ADC.b !RAM_SMW_Pointer_Layer1DataLo
	STA.b !RAM_SMW_Pointer_Layer1DataLo
	LDA.b !RAM_SMW_Pointer_Layer1DataHi
	ADC.b #$00
	STA.b !RAM_SMW_Pointer_Layer1DataHi
	RTS

; Objects 27 and 29: the tile's page and form in byte 3, its low byte in
; byte 4, and what the form adds after. Every form ends in the walk below,
; with A the bytes it read past the three.
SMW_StandardObj27_DirectTiles_Main:
SMW_StandardObj29_DirectTilesHighPages_Main:
SMW_CustomTiles_Object29:
SMW_CustomTiles_Object27:
	LDY.b #$00
	LDA.b [!RAM_SMW_Pointer_Layer1DataLo],y	;> Byte 3: ffpppppp
	PHA
	AND.b #!Define_SMW_CustomTiles_PageMask
	STA.b !RAM_SMW_Misc_ScratchRAM07
	LDA.b !RAM_SMW_Blocks_ObjectNumber
	CMP.b #$29
	BNE.b .LowPages
	LDA.b #!Define_SMW_CustomTiles_HighPageBit
	TSB.b !RAM_SMW_Misc_ScratchRAM07
.LowPages:
	INY
	LDA.b [!RAM_SMW_Pointer_Layer1DataLo],y	;> Byte 4: the tile's low byte
	STA.b !RAM_SMW_Misc_ScratchRAM06
	PLA
	ASL					;\ The form, out of the top
	ROL					;| two bits
	ROL					;|
	AND.b #$03				;/
	BEQ.b .OneTile
	CMP.b #$01
	BEQ.b .AsItIs
	CMP.b #$02
	BEQ.b .Tiled
; Form 11, multi-screen: 0WWWWWWW in the settings byte, hhhhwwww in byte
; 5, HHHHHHHH in byte 6, and an eighth byte with the settings' high bit.
	LDA.b !RAM_SMW_Blocks_SizeOrType
	AND.b #!Define_SMW_CustomTiles_WideWidthMask
	STA.b !RAM_SMW_Misc_ScratchRAM00
	INY
	LDA.b [!RAM_SMW_Pointer_Layer1DataLo],y	;> Byte 5: the selection
	JSR.w SMW_CustomTiles_Selection
	INY
	LDA.b [!RAM_SMW_Pointer_Layer1DataLo],y	;> Byte 6: the height, less one
	STA.b !RAM_SMW_Misc_ScratchRAM01
	LDA.b #$04
	BIT.b !RAM_SMW_Blocks_SizeOrType
	BPL.b SMW_CustomTiles_Draw
	INC					;> The conditional byte, read past
	BRA.b SMW_CustomTiles_Draw
; Form 10, a selection tiled over the settings byte's rectangle.
.Tiled:
	JSR.w SMW_CustomTiles_SizedByNibbles
	INY
	LDA.b [!RAM_SMW_Pointer_Layer1DataLo],y	;> Byte 5: the selection
	JSR.w SMW_CustomTiles_Selection
	LDA.b #$03
	BRA.b SMW_CustomTiles_Draw
; Form 01, a selection placed as it is: the rectangle is the selection.
.AsItIs:
	LDA.b !RAM_SMW_Blocks_SizeOrType
	JSR.w SMW_CustomTiles_Selection
	LDA.b !RAM_SMW_Misc_ScratchRAM08
	STA.b !RAM_SMW_Misc_ScratchRAM00
	LDA.b !RAM_SMW_Misc_ScratchRAM09
	STA.b !RAM_SMW_Misc_ScratchRAM01
	LDA.b #$02
	BRA.b SMW_CustomTiles_Draw
; Form 00, one tile over the settings byte's rectangle.
.OneTile:
	JSR.w SMW_CustomTiles_SizedByNibbles
	STZ.b !RAM_SMW_Misc_ScratchRAM08
	STZ.b !RAM_SMW_Misc_ScratchRAM09
	LDA.b #$02				;> ...and into the walk below

; The walk, entered with A the bytes to read past and $00, $01, $06-$09
; set: the rectangle row by row, each row column by column, the selection
; repeating along both. Each tile's page goes to the high table and its low
; byte to the low table through the stock primitives' own arithmetic. A
; column past the sixteenth steps both pointers a screen on in a horizontal
; layer and a half screen, $100, in a vertical one; a row past the sixteenth
; carries into their high bytes, $100 on in a horizontal layer and the next
; screen, $200, in a vertical one -- where Lunar Magic's cartridge puts both. A
; selection's column adds to the row's first tile's low byte alone, so a
; row that passes $xFF wraps to $x00 of its own page, and its next row is
; sixteen tiles on, carrying into the page: Lunar Magic's own numbering.
SMW_CustomTiles_Draw:
	JSR.w SMW_CustomTiles_Advance
	STZ.b !RAM_SMW_Misc_ScratchRAM0C
	STZ.b !RAM_SMW_Misc_ScratchRAM0D
	LDA.b !RAM_SMW_Misc_ScratchRAM06		;\ The first row starts
	STA.b !RAM_SMW_Misc_ScratchRAM0E		;| on the base tile
	LDA.b !RAM_SMW_Misc_ScratchRAM07		;|
	STA.b !RAM_SMW_Misc_ScratchRAM0F		;/
	LDA.b !RAM_SMW_Misc_ScratchRAM00
	STA.b !RAM_SMW_Misc_ScratchRAM02
	LDA.b !RAM_SMW_Pointer_LoMap16BlockDataLo	;\ Preserve the row's start,
	STA.b !RAM_SMW_Misc_ScratchRAM04		;| as the stock primitive does
	LDA.b !RAM_SMW_Pointer_LoMap16BlockDataHi	;|
	STA.b !RAM_SMW_Misc_ScratchRAM05		;/
	LDY.b !RAM_SMW_Blocks_SubScrPos
.Tile:
	LDA.b !RAM_SMW_Misc_ScratchRAM0F		;\ The page: the row's first
	STA.b [!RAM_SMW_Pointer_HiMap16BlockDataLo],y	;/ tile's
	LDA.b !RAM_SMW_Misc_ScratchRAM0C		;\ The low byte: the row's first
	CLC					;| tile's plus how far along the
	ADC.b !RAM_SMW_Misc_ScratchRAM0E		;| selection the column is, in
	STA.b [!RAM_SMW_Pointer_LoMap16BlockDataLo],y	;/ the page
	INY
	TYA
	AND.b #$0F
	BNE.b .SameScreen
	JSR.w SMW_CustomTiles_VerticalLayer	;\ Past the last of sixteen
	BCC.b .Across				;| columns: in a vertical
	LDA.b !RAM_SMW_Pointer_LoMap16BlockDataHi	;| layer the next half screen,
	INC					;| $100 on, the right half or
	BRA.b .Stepped				;/ the next screen's left
.Across:
	LDA.b !RAM_SMW_Pointer_LoMap16BlockDataLo	;\ In a horizontal one both
	CLC					;| pointers a screen on, the
if !Define_SMW_LevelDimensions == !TRUE
	ADC.b !RAM_SMW_LevelDimensions_Height	;| level's height
else
	ADC.b #$B0				;| stock $1B0
endif
	STA.b !RAM_SMW_Pointer_LoMap16BlockDataLo	;|
	STA.b !RAM_SMW_Pointer_HiMap16BlockDataLo	;|
	LDA.b !RAM_SMW_Pointer_LoMap16BlockDataHi	;|
if !Define_SMW_LevelDimensions == !TRUE
	ADC.b !RAM_SMW_LevelDimensions_Height+$01	;|
else
	ADC.b #$01				;|
endif
.Stepped:					;|
	STA.b !RAM_SMW_Pointer_LoMap16BlockDataHi	;|
	STA.b !RAM_SMW_Pointer_HiMap16BlockDataHi	;/
	INC.w !RAM_SMW_Blocks_ScreenToPlaceNextObject
	LDA.b !RAM_SMW_Blocks_SubScrPos
	AND.b #$F0
	TAY
.SameScreen:
	LDA.b !RAM_SMW_Misc_ScratchRAM0C		;\ Along the selection,
	CMP.b !RAM_SMW_Misc_ScratchRAM08		;| and round again past
	BCC.b .Along				;| its last column
	LDA.b #$FF				;|
.Along:						;|
	INC					;|
	STA.b !RAM_SMW_Misc_ScratchRAM0C		;/
	DEC.b !RAM_SMW_Misc_ScratchRAM02
	BPL.b .Tile
	LDA.b !RAM_SMW_Misc_ScratchRAM04		;\ Back to the row's start,
	STA.b !RAM_SMW_Pointer_LoMap16BlockDataLo	;| as the stock primitive
	STA.b !RAM_SMW_Pointer_HiMap16BlockDataLo	;| restores it
	LDA.b !RAM_SMW_Misc_ScratchRAM05		;|
	STA.b !RAM_SMW_Pointer_LoMap16BlockDataHi	;|
	STA.b !RAM_SMW_Pointer_HiMap16BlockDataHi	;|
	LDA.w !RAM_SMW_Blocks_ScreenToPlaceCurrentObject	;|
	STA.w !RAM_SMW_Blocks_ScreenToPlaceNextObject	;/
	LDA.b !RAM_SMW_Blocks_SubScrPos		;\ A row down, carrying
	CLC					;| into the pointers' high
	ADC.b #$10				;| bytes past the sixteenth:
	STA.b !RAM_SMW_Blocks_SubScrPos		;| $100 on in a horizontal
	TAY					;| layer, the screen's next
	BCC.b .Row				;| sixteen rows, and $200 in
	JSR.w SMW_CustomTiles_VerticalLayer	;| a vertical one, the next
	LDA.b !RAM_SMW_Pointer_LoMap16BlockDataHi	;| screen, as the two stock
	ADC.b #$01				;| crossing primitives step
	STA.b !RAM_SMW_Pointer_LoMap16BlockDataHi	;|
	STA.b !RAM_SMW_Pointer_HiMap16BlockDataHi	;|
	STA.b !RAM_SMW_Misc_ScratchRAM05		;/
.Row:
	LDA.b !RAM_SMW_Misc_ScratchRAM00
	STA.b !RAM_SMW_Misc_ScratchRAM02
	STZ.b !RAM_SMW_Misc_ScratchRAM0C
	LDA.b !RAM_SMW_Misc_ScratchRAM0D		;\ Down the selection, and
	CMP.b !RAM_SMW_Misc_ScratchRAM09		;| round again past its
	BCC.b .Down				;| last row: the row's first
	STZ.b !RAM_SMW_Misc_ScratchRAM0D		;| tile back on the base
	LDA.b !RAM_SMW_Misc_ScratchRAM06		;|
	STA.b !RAM_SMW_Misc_ScratchRAM0E		;|
	LDA.b !RAM_SMW_Misc_ScratchRAM07		;|
	STA.b !RAM_SMW_Misc_ScratchRAM0F		;|
	BRA.b .Rows				;|
.Down:						;|
	INC.b !RAM_SMW_Misc_ScratchRAM0D		;|
	REP.b #$20				; A->16	;| ...or a page row on
	LDA.b !RAM_SMW_Misc_ScratchRAM0E		;|
	CLC					;|
	ADC.w #$0010				;|
	STA.b !RAM_SMW_Misc_ScratchRAM0E		;|
	SEP.b #$20				; A->8	;/
.Rows:
	DEC.b !RAM_SMW_Misc_ScratchRAM01
	BMI.b SMW_CustomTiles_Return
	JMP.w .Tile

; Carry set where the layer being drawn is vertical: bit 0 of the layout
; flags for Layer 1, bit 1 for Layer 2. A is lost, X and Y kept.
SMW_CustomTiles_VerticalLayer:
	PHX
	LDA.b !RAM_SMW_Misc_LevelLayoutFlags
	LDX.w !RAM_SMW_Misc_CurrentLayerBeingProcessedLo
	BEQ.b .Layer1
	LSR
.Layer1:
	PLX
	LSR
	RTS

; Back to the dispatcher in bank $0D, whose RTL ends the object: the
; return the dispatcher's JSR left is pulled and pushed again under that
; bank, since an RTS here would return into this one.
SMW_CustomTiles_Return:
	REP.b #$10				; XY->16
	PLX
	LDA.b #SMW_ProcessStandardAndTilesetSpecificObjects_Main>>16
	PHA
	PHX
	SEP.b #$10				; XY->8
	RTL

	assert pc()-SMW_CustomTiles_Pages == !Define_SMW_Block_CustomTiles, "The custom tiles' block is not the size Config/PackedRuns.asm states. The text behind it is read past it, so pin the new figure in Define_SMW_Block_CustomTiles."
	assert pc() <= !Loc_SMW_ReservedBank_End, "The custom tiles have outgrown the reserved run."
endif
endmacro
