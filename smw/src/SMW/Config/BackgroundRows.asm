includeonce

;#############################################################################################################
;# A stock background's five rows past its twenty-seven.
;#
;# The Layer 2 tilemap is sixty-four tiles square, so a background repeats
;# every thirty-two block rows down a level. The stock background is
;# twenty-seven rows deep, and the stock column builder,
;# SMW_BufferScrollingTiles_Layer2_Background, writes those and leaves the
;# tilemap's other five rows as the console left them, which no stock level
;# scrolls to. A tall level and a level of its own height
;# (Config/LevelDimensions.asm) and Lunar Magic's Layer 2 scroll settings
;# and relative placement (Config/LunarMagicLevels.asm) do scroll to them;
;# so a cartridge with either of those, or with the custom tiles
;# (Config/CustomTiles.asm), whose paged backgrounds fill all thirty-two
;# rows and whose stub already takes the column over, draws the five as the
;# blank tile, Map16 tile $025 -- what a compact level's background window
;# (Config/LevelGraphics.asm) and a row outside a level's height show.
;#
;# The column builder's head is a JML to one stub: the custom tiles' where
;# that feature is on, otherwise the level dimensions', otherwise the Lunar
;# Magic tables'. Each of the three carries its stub whatever else the
;# cartridge has, so its block is one size on every cartridge. The stub
;# runs the stock builder's twenty-seven rows into the upload buffer,
;# returning to itself through a return address it pushes under the
;# builder's flags, fills the five rows behind them with the blank tile,
;# and sends the whole column -- the sixty-four tiles of each tile column --
;# itself, the screen being blanked for the whole draw. It leaves no upload
;# pending, so neither the stock transfer of fifty-four tiles nor the level
;# dimensions' transfer sized to the level's height sends anything over it.
;#
;# The stock background's two buffers hold its $360 tiles and then $A0 of
;# the stock load's fill, tile $25 on the background's page; nothing reads
;# that fill. The stock builder reads twenty-seven rows a half, a compact
;# level's copy draws the blank tile past them, and the graphics upload
;# that follows the draw decompresses over the low buffer.
;#############################################################################################################

; Whether any feature that can bring the five rows on screen is on. Read
; after the three files that set those switches; they are 0 or 1, so the OR
; is whether any is.
!SMW_BackgroundRowsWanted #= !Define_SMW_CustomTiles|!Define_SMW_LevelDimensions|!Define_SMW_LunarMagicLevels

; What the five rows show: Map16 tile $025, through the level's Map16
; pointers, as a compact level's window shows them.
!Define_SMW_BackgroundRows_BlankTile	#= $0025

; A column of the upload buffer: the left tile column's sixty-four tiles,
; two bytes each, then the right's -- each in two transfers of thirty-two,
; the upper tilemap screen's and the lower's.
!Define_SMW_BackgroundRows_Transfer	#= $0040
!Define_SMW_BackgroundRows_Transfers	#= $0004

; The stock background's column, for a stub entered by JML from the head of
; the column builder in bank $05 with AXY 8-bit and the caller's flags
; already pushed: the builder's twenty-seven rows, the five behind them,
; the column sent, and the caller's flags back.
macro SMW_BackgroundRows_StockColumn()
	PHK					;\ A return to the rows behind,
	PER.w ?Rows-$01				;| under the flags the builder's
	PHP					;/ own PLP takes back
	SEP.b #$30				; AXY->8
	LDA.w !RAM_SMW_Blocks_ScreenToPlaceCurrentObject	;> The displaced read
	JML.l SMW_BufferScrollingTiles_Layer2_Background_CustomTilesLanding
?Rows:
	%SMW_BackgroundRows_Blank()
	%SMW_BackgroundRows_Send()
	PLP
	RTL
endmacro

; The five rows past the stock twenty-seven of the upload buffer's column,
; each the blank tile's four words in the stock column's layout: top left,
; bottom left, top right, bottom right. Leaves AXY 16-bit.
macro SMW_BackgroundRows_Blank()
	REP.b #$30				; AXY->16
	LDA.w !RAM_SMW_Pointer_Map16Tiles+(!Define_SMW_BackgroundRows_BlankTile*$02)
	STA.b !RAM_SMW_Misc_ScratchRAM0A
	SEP.b #$20				; A->8
	LDA.b #SMW_Map16Data_Main>>16
	STA.b !RAM_SMW_Misc_ScratchRAM0C
	REP.b #$20				; A->16
	LDX.w #!Define_SMW_CustomTiles_StockBackgroundRows*$04
?Block:
	LDY.w #$0000
	LDA.b [!RAM_SMW_Misc_ScratchRAM0A],y
	STA.w !RAM_SMW_Blocks_Layer2TilesToUploadBuffer,x
	LDY.w #$0002
	LDA.b [!RAM_SMW_Misc_ScratchRAM0A],y
	STA.w !RAM_SMW_Blocks_Layer2TilesToUploadBuffer+$02,x
	LDY.w #$0004
	LDA.b [!RAM_SMW_Misc_ScratchRAM0A],y
	STA.w !RAM_SMW_Blocks_Layer2TilesToUploadBuffer+$80,x
	LDY.w #$0006
	LDA.b [!RAM_SMW_Misc_ScratchRAM0A],y
	STA.w !RAM_SMW_Blocks_Layer2TilesToUploadBuffer+$82,x
	INX
	INX
	INX
	INX
	CPX.w #!Define_SMW_CustomTiles_PagedBackgroundRows*$04
	BCC.b ?Block
endmacro

; The upload buffer's column sent whole, at the address the builder wrote:
; the left tile column down the upper tilemap screen and the lower, then the
; right, on the stock upload's DMA channel, and no upload left pending.
; Entered with XY 16-bit; leaves A 8-bit.
macro SMW_BackgroundRows_Send()
	SEP.b #$20				; A->8
	LDA.b #$81				;> Down a column
	STA.l !REGISTER_VRAMAddressIncrementValue
	LDY.w #$0000
?Transfer:
	TYA					;\ The tile column: the left for
	LSR					;| the first two transfers, the
	CLC					;| right for the last two
	ADC.w !RAM_SMW_Blocks_Layer2VRAMUploadAddressHi	;|
	STA.l !REGISTER_VRAMAddressLo		;/
	TYA					;\ The screen: the upper for the
	AND.b #$01				;| first of each pair, the lower,
	BEQ.b ?Upper				;| thirty-two rows on, for the
	LDA.b #$08				;| second
?Upper:						;|
	CLC					;|
	ADC.w !RAM_SMW_Blocks_Layer2VRAMUploadAddressLo	;|
	STA.l !REGISTER_VRAMAddressHi		;/
	REP.b #$20				; A->16
	TYA					;\ The transfer's thirty-two tiles
	XBA					;| in the buffer
	LSR					;|
	LSR					;|
	CLC					;|
	ADC.w #!RAM_SMW_Blocks_Layer2TilesToUploadBuffer	;|
	STA.l DMA[!Define_SMW_TilemapUploadDMAChannel].SourceLo	;/
	LDA.w #!Define_SMW_BackgroundRows_Transfer
	STA.l DMA[!Define_SMW_TilemapUploadDMAChannel].SizeLo
	LDA.w #((!REGISTER_WriteToVRAMPortLo&$0000FF)<<8)|$01
	STA.l DMA[!Define_SMW_TilemapUploadDMAChannel].Parameters
	SEP.b #$20				; A->8
	LDA.b #!RAM_SMW_Blocks_Layer2TilesToUploadBuffer>>16
	STA.l DMA[!Define_SMW_TilemapUploadDMAChannel].SourceBank
	LDA.b #($01<<!Define_SMW_TilemapUploadDMAChannel)
	STA.l !REGISTER_DMAEnable
	INY
	CPY.w #!Define_SMW_BackgroundRows_Transfers
	BCC.b ?Transfer
	STZ.w !RAM_SMW_Blocks_Layer2VRAMUploadAddressLo	;> Nothing left for the upload that follows
endmacro
