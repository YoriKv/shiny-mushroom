includeonce

;#############################################################################################################
;# Managing banks $08-$0B as one packed run, with the graphics banks behind it.
;#
;# The 52 compressed graphics files live in banks $08-$0B as one bank macro,
;# DATATABLE_SMW_CompressedGraphics, placed by RomMap/ at $088000 and packed to
;# the byte against the fitted padding behind it. So a file's room is the
;# sum of what every file leaves: one redrawn with worse-compressing pixels
;# has to be paid for by another shrinking, and no file can be added at all
;# -- the three pointer tables in Banks/Bank00.asm hold fifty rows, in a
;# bank packed to the byte.
;#
;# Setting !Define_SMW_ManagedGraphicsMemory to !TRUE makes the placement a
;# sequence instead, emitted from the tail of the ROM map
;# (%SMW_PlaceManagedGraphics): at its own map line the macro emits nothing
;# and the run the map gave it is a hole, and invoked again from the tail
;# every file it inserts is emitted back to back, in the macro's order,
;# into runs: the stock four banks whole, and then the graphics banks
;# (Config/GraphicsBank.asm), one run each from its head to its last byte. A file that would run past the end of the run being
;# filled is placed at the start of the next, and the packing never goes
;# back; a file may still straddle a bank boundary inside the stock run, as
;# the shipped files do, because the decompressor's ReadByte follows the
;# bank, but never the edge of a run. Whatever a run has left when the
;# packing moves past it is filled with $FF, as is whatever the run the
;# packing ended in has left and every graphics bank the packing never
;# reached. The stock padding behind the files emits nothing.
;#
;# The files a project adds are packed after the game's own:
;# graphics/added/added-graphics.asm is one %SMW_AddedGraphics(GFXnnn) per
;# added file, read by %SMW_PlaceManagedGraphics, and each inserts
;# its stream through the same macro the stock files use, so the asset's
;# path and its label follow one rule. File numbers are twelve bits: the
;# game's own are $00-$33, and $034-$FFE may be added. $FFF is never a
;# file, and a file's name is GFX and its number in hex, two digits below
;# $100 and three from there -- GFX34, GFXFE, GFX1A3 -- which is what the
;# table below asks the fragments for.
;#
;# The head of the first graphics bank is fixed, and the loader reads it
;# through two hooks, each a JSL of exactly the size of the code it stands
;# in for, both inside the stretch of bank $00 SA-1 Pack leaves alone:
;#
;# - SMW_ManagedGraphics_Files, one four-byte row per file number, $1000
;#   rows: the file's long pointer, then its format byte. The game's own
;#   files' labels are in rows $00-$33, an added file's label is in the row
;#   the added list names, and every other row is zero. The three reads of
;#   the stock tables in SMW_GraphicsDecompressionRoutines_Main are a JSL
;#   to SMW_ManagedGraphics_Pointer, which reads this table instead; the
;#   stock tables stay in bank $00, unread.
;# - The format byte: 0 is 3bpp, the stock path, 1 is 4bpp, 2 is the
;#   animated tiles' 384 tiles of 3bpp and 3 the player's $5D00 bytes of
;#   4bpp. The stock rows are 0 but for the two boot-time files' own, $32
;#   and $33, unless graphics/added/formats.asm declares one of the game's
;#   slot files 4bpp or GFX33 the animated tiles at 4bpp (4), which every
;#   path that reads them can take (SMW_ManagedGraphicsStockRow below); the
;#   added rows come from the same fragment. The
;#   decompression at the head of UploadGFXFile is a JSL to
;#   SMW_ManagedGraphics_Upload, which decompresses as before, reads the
;#   byte, and for 4bpp copies the $1000 decompressed bytes to VRAM as they
;#   are and returns past the stock 3bpp expansion.
;#
;#   The byte also says **where the file decompresses to**, which is the
;#   pointer stub's other half, one destination per format (.Destinations
;#   below): a file of 0, 1 or 5 -- a slot's worth of tiles, or Layer 3's
;#   $800 bytes -- lands in the stock buffer; one of 2 or 3 is too big for
;#   it and lands in the WRAM staging area at $7E2000 the boot-time
;#   decompression uses, where a caller that wants such a file goes to read
;#   it; one of 4, animated tiles already 4bpp, lands in AnimatedTiles
;#   itself, the buffer it is for; and one of 6, a Layer 3 tilemap, in the
;#   Layer 3 tilemap buffer at $7F2000. Nothing in the stock game asks the decompressor for $32 or
;#   $33 -- they are decompressed once, by literal address, during the
;#   Nintendo Presents logo -- so those rows, and the shapes past 3, exist
;#   for the per-level graphics (Config/LevelGraphics.asm).
;#
;# Every stock caller of the decompressor hands it a byte in Y, so through
;# the bank $00 hook a file number is always $00-$FF. A file past $FF is
;# asked for by SMW_ManagedGraphics_Decompress instead, with the whole
;# number in X: it points the decompressor at the file exactly as the hook
;# does and enters SMW_GraphicsDecompressionRoutines_Main where the hook
;# returns to, so the decompression itself is the stock one on every base.
;# SMW_ManagedGraphics_UploadFile is the upload for a number of any width,
;# which the per-level graphics reach with the high part of the slot's
;# file; this feature alone names no file past $FF in any slot.
;#
;# A 4bpp file decompresses to the stock buffer at $7EAD00 and runs $400
;# bytes past its end, over the Layer 2 background buffer at $7EB900. That
;# is harmless at every call: the buffer is built by the level loader and
;# consumed by SMW_InitializeLevelLayer1And2Tilemaps before the graphics
;# are uploaded, and nothing reads it again -- the per-frame Layer 2 table
;# sends a background to Layer2_NoScroll -- the credits build and copy each
;# of theirs before their upload, the overworld's switch-block tables
;# there are written before they are read, and the title screen never
;# uses it. The one path that uploaded graphics first, the enemy rollcall
;# in Banks/Bank00.asm, uploads its tilemaps first under this define, in
;# the order a level does.
;#
;# The define needs a cartridge the graphics banks exist in, 1 MB or
;# larger, which the banks' reservation says rather than letting the image
;# quietly double.
;#############################################################################################################

; Off unless a build asks for it, guarded so --define wins:
; --define Define_SMW_ManagedGraphicsMemory=1 packs the graphics.
if defined("Define_SMW_ManagedGraphicsMemory") == 0
	!Define_SMW_ManagedGraphicsMemory = !FALSE
endif

;#############################################################################################################
;# The runs, in the order the packing fills them.
;#
;# Run 0 is the stock four banks whole, literal like every placement in
;# RomMap/ and checked against the maps rather than derived from them. The
;# runs after it are the graphics banks, one each, from the first bank's
;# streams label -- behind the head below -- or a later bank's first byte
;# past its RATS tag, to the bank's last byte: Config/GraphicsBank.asm
;# states them.
;#############################################################################################################

!Loc_SMW_ManagedGraphicsRun0_Start	#= $088000	;> DATATABLE_SMW_CompressedGraphics, the first file
!Loc_SMW_ManagedGraphicsRun0_End	#= $0C0000	;> the end of bank $0B

; How many file numbers the table holds, how many of them are the game's
; own, and the stubs' size: what the head takes off the first graphics
; bank. Part of the run's budget: the editor prices the banks against the
; same numbers, so a change to a stub is a change to that budget and not
; only to this file. The placement asserts them.
!Define_SMW_ManagedGraphicsFileRows		#= $1000
!Define_SMW_ManagedGraphicsStockFiles		#= $34
!Define_SMW_ManagedGraphicsFileRowBytes		#= $04
!Define_SMW_ManagedGraphicsStubBytes		#= $134
!Define_SMW_ManagedGraphicsHeadBytes		#= (!Define_SMW_ManagedGraphicsFileRows*!Define_SMW_ManagedGraphicsFileRowBytes)+!Define_SMW_ManagedGraphicsStubBytes

; The per-level graphics read their rows and the slots' files out of this
; head, so they cannot be on without it.
if !Define_SMW_LevelGraphics == !TRUE
	if !Define_SMW_ManagedGraphicsMemory == !FALSE
		error "The per-level graphics need the managed graphics: their rows sit at the head of the second graphics bank, the first's head being the files table, and a slot may name a file only the managed table reaches. Assemble with Define_SMW_ManagedGraphicsMemory too."
	endif
endif

; Where the packing has got to, and whether the packing is what is being
; emitted. Reset here, which is once per assembler pass, because this file
; is read at the start of each of them. Run 0 is the stock banks; run k is
; the graphics bank k-1 from the bank define. The two counts are how many
; added files and formats the fragments declared this pass, which the table
; holds against how many rows it found them in.
!SMW_ManagedGraphicsRun		#= 0
!SMW_ManagedGraphicsNext	#= !Loc_SMW_ManagedGraphicsRun0_Start
!SMW_ManagedGraphicsEnd		#= !Loc_SMW_ManagedGraphicsRun0_End
!SMW_ManagedGraphicsEmit	= !FALSE
!SMW_ManagedGraphicsAddedCount	#= 0
!SMW_ManagedGraphicsFormatCount	#= 0

;#############################################################################################################
;# The added files' two fragments, and the macros their lines are.
;#############################################################################################################

; One added file. Declares its number while the fragment is read at the
; start of the pass -- so the files table's row can name its label -- and
; inserts its stream through %SMW_INCGFX, the stock files' own macro, when
; the packing reads the fragment again.
macro SMW_AddedGraphics(graphic)
if !SMW_ManagedGraphicsEmit == !TRUE
	%SMW_INCGFX(<graphic>)
else
	!SMW_<graphic>_Added = !TRUE
	!SMW_ManagedGraphicsAddedCount #= !SMW_ManagedGraphicsAddedCount+1
endif
endmacro

; One file's format: 1 for 4bpp, 2 for the animated tiles' 3bpp shape, 4
; for animated tiles at 4bpp, 5 for Layer 3 tiles, 6 for a Layer 3 tilemap,
; 7 for animation frames, raw bytes only the level animations read.
; A 3bpp file declares nothing, and 3 is the player's own. One of the
; game's own files may be declared too, in the one other shape its paths
; take: SMW_ManagedGraphicsStockRow says which.
macro SMW_GraphicsFormat(graphic, Format)
	assert (<Format>) == 1 || (<Format>) == 2 || (<Format>) == 4 || (<Format>) == 5 || (<Format>) == 6 || (<Format>) == 7, "A graphics format is 1 (4bpp), 2 (animated tiles, 3bpp), 4 (animated tiles, 4bpp), 5 (Layer 3 tiles), 6 (a Layer 3 tilemap) or 7 (animation frames); a 3bpp file is not listed. Check graphics/added/formats.asm."
	!SMW_<graphic>_Format #= <Format>
	!SMW_ManagedGraphicsFormatCount #= !SMW_ManagedGraphicsFormatCount+1
endmacro

; The hex digits a file's name is spelled in, by value: the table below
; builds each row's name out of them, so the name the fragments use is the
; one it asks about.
!SMW_ManagedGraphicsDigit0 = 0
!SMW_ManagedGraphicsDigit1 = 1
!SMW_ManagedGraphicsDigit2 = 2
!SMW_ManagedGraphicsDigit3 = 3
!SMW_ManagedGraphicsDigit4 = 4
!SMW_ManagedGraphicsDigit5 = 5
!SMW_ManagedGraphicsDigit6 = 6
!SMW_ManagedGraphicsDigit7 = 7
!SMW_ManagedGraphicsDigit8 = 8
!SMW_ManagedGraphicsDigit9 = 9
!SMW_ManagedGraphicsDigit10 = A
!SMW_ManagedGraphicsDigit11 = B
!SMW_ManagedGraphicsDigit12 = C
!SMW_ManagedGraphicsDigit13 = D
!SMW_ManagedGraphicsDigit14 = E
!SMW_ManagedGraphicsDigit15 = F

; One row of the files table past the stock files: the label and the
; declared format when the added list names the number, four zero bytes
; otherwise. Each row found is counted, so a fragment line the table never
; asks about -- a number spelled with a leading zero, one of the game's own,
; $FFF or past it, or a line given twice -- is refused below rather than
; dropped. A format for a number the added list does not name is refused
; too: a row nothing loads is a mistake in the fragment.
macro SMW_ManagedGraphicsFileRow(graphic)
if defined("SMW_<graphic>_Added")
	dl SMW_<graphic>
	!SMW_ManagedGraphicsAddedFound #= !SMW_ManagedGraphicsAddedFound+1
	if defined("SMW_<graphic>_Format")
		db !SMW_<graphic>_Format
		!SMW_ManagedGraphicsFormatFound #= !SMW_ManagedGraphicsFormatFound+1
	else
		db $00
	endif
else
	dl $000000
	db $00
endif
endmacro

; One row of the game's own files: the label, then the format. A stock file
; is the shape the game ships it in unless graphics/added/formats.asm
; declares it 4bpp, which only a file every path that reads it can take at
; 4bpp may be: a slot's 3bpp file, $00-$26 and $2C-$2E, as 1 -- the uploads
; copy it whole, and the routines that read GFX00, GFX0B, GFX0F, GFX14 and
; GFX21 as 3bpp data go through the stubs below -- GFX31 as 1 beside
; GFX01, and GFX33 as 4, the animated tiles at 4bpp, which the boot
; decompresses straight into their buffer. Every other stock file has one
; shape: GFX27, Mode 7 characters packed three bits a pixel; GFX28-GFX2B
; and GFX2F, 2bpp Layer 3 tiles; GFX30, half a slot whose other half the
; upload reads out of whatever the buffer last held; GFX32, the player's.
; A declared row is counted with the added files' formats.
macro SMW_ManagedGraphicsStockRow(graphic)
	dl SMW_<graphic>
if defined("SMW_<graphic>_Format")
	if !SMW_ManagedGraphicsFile == $33
		assert !SMW_<graphic>_Format == 4, "GFX33 may be declared 4, the animated tiles at 4bpp, in graphics/added/formats.asm, and nothing else."
	elseif !SMW_ManagedGraphicsFile >= $27 && !SMW_ManagedGraphicsFile <= $2B
		error "graphics/added/formats.asm declares a format for one of the game's files that has only its own shape: GFX27, GFX28-GFX2B, GFX2F, GFX30 and GFX32 are what the game ships them as."
	elseif !SMW_ManagedGraphicsFile == $2F || !SMW_ManagedGraphicsFile == $30 || !SMW_ManagedGraphicsFile == $32
		error "graphics/added/formats.asm declares a format for one of the game's files that has only its own shape: GFX27, GFX28-GFX2B, GFX2F, GFX30 and GFX32 are what the game ships them as."
	else
		assert !SMW_<graphic>_Format == 1, "One of the game's slot files may be declared 1, 4bpp, in graphics/added/formats.asm, and nothing else."
	endif
	db !SMW_<graphic>_Format
	!SMW_ManagedGraphicsFormatFound #= !SMW_ManagedGraphicsFormatFound+1
elseif !SMW_ManagedGraphicsFile == $32
	db $03					;> GFX32, the player's 744 tiles of 4bpp
elseif !SMW_ManagedGraphicsFile == $33
	db $02					;> GFX33, the animated tiles' 384 of 3bpp
else
	db $00					;> a slot's file: what it is, its slot path decides
endif
endmacro

; The added files' numbers and formats, declared. Read here in the
; declaring mode, at the start of every pass and only under the define;
; the streams themselves are read by the packing.
if !Define_SMW_ManagedGraphicsMemory == !TRUE
	incsrc "graphics/added/added-graphics.asm"
	incsrc "graphics/added/formats.asm"
endif

;#############################################################################################################
;# The packing.
;#############################################################################################################

; The stock macro's slot in the ROM map, or its turn in the packing.
; DATATABLE_SMW_CompressedGraphics is invoked twice under the define: from
; its ROM map line, where it orgs to its stock address as ever and emits
; nothing -- the run the map gave it is a hole -- and again from
; %SMW_PlaceManagedGraphics, where it emits every file wherever the packing
; has got to. !SMW_ManagedGraphicsEmit says which; %SMW_INCGFX reads the
; same flag. The turn in the packing has to open at the first run's start,
; which is asserted.
macro SMW_ManagedGraphicsSlot()
if !Define_SMW_ManagedGraphicsMemory == !TRUE && !SMW_ManagedGraphicsEmit == !TRUE
	assert pc() == !Loc_SMW_ManagedGraphicsRun0_Start, "The graphics packing must open at the first run's start. Check %SMW_PlaceManagedGraphics."
endif
endmacro

; Move the packing to the next run, giving the rest of this one to the
; cartridge as $FF. The error names the banks rather than leaving asar to
; report a position.
macro SMW_ManagedGraphicsAdvance()
	if pc() < !SMW_ManagedGraphicsEnd
		fillbyte $FF : fill !SMW_ManagedGraphicsEnd-pc()
	endif
	!SMW_ManagedGraphicsRun #= !SMW_ManagedGraphicsRun+1
	if !SMW_ManagedGraphicsRun > !Define_SMW_GraphicsBankCount
		error "The graphics banks are full: the graphics files no longer fit banks $08-$0B and the graphics banks end to end. Take bytes out of a file, or assemble with more graphics banks (Define_SMW_GraphicsBankCount)."
	endif
	if !SMW_ManagedGraphicsRun == 1
		!SMW_ManagedGraphicsNext #= !Loc_SMW_GraphicsBank_Streams
	elseif !SMW_ManagedGraphicsRun == 2
		!SMW_ManagedGraphicsNext #= !Loc_SMW_GraphicsBank_SecondStreams
	else
		!SMW_ManagedGraphicsNext #= ((!Define_SMW_GraphicsBank+!SMW_ManagedGraphicsRun-1)<<$10)|$8008
	endif
	!SMW_ManagedGraphicsEnd #= ((!Define_SMW_GraphicsBank+!SMW_ManagedGraphicsRun-1)<<$10)|$FFFF
	org !SMW_ManagedGraphicsNext
endmacro

; Find the file of <Size> bytes about to be inserted a run it fits, before
; its label is placed. Called by %SMW_INCGFX while the graphics are
; managed. Moves until a run holds it rather than once: the runs are not
; all one size -- the first graphics bank is what its head leaves, and
; under the per-level graphics the second is what their block leaves, both
; far less than the $7FF7 of every bank after them -- so a file too big for
; the run it moves into can still fit the one after that. Every move fills the run it
; leaves, so a run stepped over reads as $FF to its end like any other.
macro SMW_ManagedGraphicsFit(Size)
	while pc()+(<Size>) > !SMW_ManagedGraphicsEnd
		%SMW_ManagedGraphicsAdvance()
	endwhile
	assert pc()+(<Size>) <= !SMW_ManagedGraphicsEnd, "A graphics file is larger than a graphics bank's run and fits nowhere."
endmacro

;#############################################################################################################
;# The head of the first graphics bank: the files table, then the stubs,
;# then the label the packed streams begin at -- and under the per-level
;# graphics the head of the second bank, their rows and stubs: fixed-size
;# occupants at fixed addresses, so the packing behind them is measured
;# from the layout rather than from where they ended. Placed from
;# %SMW_PlaceManagedGraphics.
;#############################################################################################################

macro SMW_PlaceManagedGraphicsHead()
if !Define_SMW_ManagedGraphicsMemory == !TRUE
	org !Loc_SMW_GraphicsBank_Packed

; One row per file number, $1000 rows of four bytes: the file's long
; pointer, then its format byte -- 0 for 3bpp, 1 for 4bpp, 2 for the
; animated tiles' shape and 3 for the player's. What each is, and where it
; decompresses to, is the top of this file. The game's own files take rows
; $00-$33, with their own formats for the two boot-time files or the one
; the formats fragment declares (SMW_ManagedGraphicsStockRow); every other
; row is an added file's, by the name its number spells, or zero. Row $FFF
; is never a file and is zero whatever the fragments say.
SMW_ManagedGraphics_Files:
	!SMW_ManagedGraphicsFile #= 0
	!SMW_ManagedGraphicsAddedFound #= 0
	!SMW_ManagedGraphicsFormatFound #= 0
	while !SMW_ManagedGraphicsFile < !Define_SMW_ManagedGraphicsFileRows-1
		!SMW_ManagedGraphicsHigh #= (!SMW_ManagedGraphicsFile>>8)&$0F
		!SMW_ManagedGraphicsMiddle #= (!SMW_ManagedGraphicsFile>>4)&$0F
		!SMW_ManagedGraphicsLow #= !SMW_ManagedGraphicsFile&$0F
		if !SMW_ManagedGraphicsFile < $0100
			!SMW_ManagedGraphicsName = GFX!{SMW_ManagedGraphicsDigit!{SMW_ManagedGraphicsMiddle}}!{SMW_ManagedGraphicsDigit!{SMW_ManagedGraphicsLow}}
		else
			!SMW_ManagedGraphicsName = GFX!{SMW_ManagedGraphicsDigit!{SMW_ManagedGraphicsHigh}}!{SMW_ManagedGraphicsDigit!{SMW_ManagedGraphicsMiddle}}!{SMW_ManagedGraphicsDigit!{SMW_ManagedGraphicsLow}}
		endif
		if !SMW_ManagedGraphicsFile < !Define_SMW_ManagedGraphicsStockFiles
			%SMW_ManagedGraphicsStockRow(!SMW_ManagedGraphicsName)
		else
			%SMW_ManagedGraphicsFileRow(!SMW_ManagedGraphicsName)
		endif
		!SMW_ManagedGraphicsFile #= !SMW_ManagedGraphicsFile+1
	endwhile
	dl $000000					;\ $FFF, never a file
	db $00						;/
	assert pc() == SMW_ManagedGraphics_Files+(!Define_SMW_ManagedGraphicsFileRows*!Define_SMW_ManagedGraphicsFileRowBytes), "The managed graphics files table must hold one four-byte row for each of the $1000 file numbers."
	assert !SMW_ManagedGraphicsAddedFound == !SMW_ManagedGraphicsAddedCount, "graphics/added/added-graphics.asm lists a file no row of the table is: a number is GFX and two hex digits below $100, three from $100 to $FFE, never one of the game's own $00-$33, and listed once."
	assert !SMW_ManagedGraphicsFormatFound == !SMW_ManagedGraphicsFormatCount, "graphics/added/formats.asm declares a format for a file added-graphics.asm does not list, or declares one twice."
	; GFX31 is decompressed over GFX01's first 64 tiles after the special
	; world, on whichever path GFX01 takes, so the two are one depth.
	!SMW_ManagedGraphicsPairWide #= 0
	if defined("SMW_GFX01_Format")
		!SMW_ManagedGraphicsPairWide #= !SMW_ManagedGraphicsPairWide+1
	endif
	if defined("SMW_GFX31_Format")
		!SMW_ManagedGraphicsPairWide #= !SMW_ManagedGraphicsPairWide+1
	endif
	assert !SMW_ManagedGraphicsPairWide != 1, "GFX01 and GFX31 are one depth: GFX31 replaces GFX01's first 64 tiles after the special world. Declare both 4bpp in graphics/added/formats.asm, or neither."

; Where a file is and where it decompresses to: the bank $00 hook lands
; here in place of the three reads of the stock tables in
; SMW_GraphicsDecompressionRoutines_Main and the six stores of the
; destination behind them. Entered with A 8-bit and Y the file number,
; 8-bit at every caller, so the number is $00-$FF; X is saved and the
; widths are put back as found, so a caller of any width gets its
; registers back. Widening the index registers leaves Y's high byte zero,
; which is the number's high part.
SMW_ManagedGraphics_Pointer:
	PHX
	PHP
	REP.b #$10				; XY->16
	TYX					;> The file number, as a word
	JSR.w SMW_ManagedGraphics_PointAt
	PLP					; the widths as the hook found them
	PLX
	RTL

; The decompression of any file, $000-$FFE, by its whole number: entered by
; JSL with A 8-bit and X 16-bit the file number. It points the decompressor
; at the file exactly as the hook above does, then makes the stack what
; SMW_GraphicsDecompressionRoutines_Main has made it by the time the hook
; returns -- the caller's data bank and Y pushed, Y as a byte, and the data
; bank $00 -- and jumps to where the hook returns to, so the rest is the
; stock decompression and its own RTL comes back here to the caller. Returns
; with Y as it was, XY 8-bit as the decompressor leaves them, and the
; decompressor's scratch spent.
SMW_ManagedGraphics_Decompress:
	JSR.w SMW_ManagedGraphics_PointAt
	SEP.b #$10				; XY->8, the width Main pushes Y in
	PHB
	PHY
	PEA.w $0000				;\ The data bank Main sets,
	PLB					;| $00
	PLB					;/
	JML.l SMW_GraphicsDecompressionRoutines_LM_JMLHere_DecompressAnyGraphics

; The decompression the bank $00 hook at the head of UploadGFXFile lands
; on, in place of its JSL to the decompressor, for a cartridge whose slots
; name no file past $FF: the high part is zero. Entered with AXY 8-bit, Y
; the file number and the VRAM address and increment already set by the
; caller.
SMW_ManagedGraphics_Upload:
	LDA.b #$00				;> No stock slot list names a file past $FF

; The upload of one slot's file, A its number's high part and Y its low
; byte, AXY 8-bit. The file is decompressed by its whole number -- to the
; stock buffer, $00-$02 pointing at it -- and its format byte read off its
; row. A 3bpp file returns to the stock expansion. A 4bpp file is the $1000
; decompressed bytes copied to VRAM as they are, a word at a time through
; the port the stock loop writes, and then the stock loop is skipped: the
; JSL's return address comes off the stack, the widths go back to what
; UploadGFXFile's callers expect, and the jump lands on its RTS, in its own
; bank, which returns to whichever of the three JSRs called it. The
; decompressed size is $1000 bytes whatever the stock buffer's length, the
; overrun being harmless at every call -- see the top of this file. A 4bpp
; file is copied as the project drew it, so the colours the stock expansion
; moves into the upper half of a palette for four of the game's own files
; are already in its pixels; and GFX01 at 4bpp takes GFX31, at 4bpp too,
; over its first 64 tiles after the special world, as the 3bpp path does.
;
; The stock expansion goes on to compare Y against four of the game's own
; files, $01, $08, $17 and $1E, which it masks into the upper palette half
; and, for $01, swaps for GFX31 after the special world. A file past $FF
; is none of them, so its Y comes back as $00, a file the expansion does
; nothing special for, rather than as a low byte that would pass for one.
SMW_ManagedGraphics_UploadFile:
	XBA					;\ The whole number,
	TYA					;| high part then low
	REP.b #$30				;| AXY->16
	TAX					;/
	PHX					;> Kept for its row, past the decompressor's scratch
	SEP.b #$20				; A->8
	JSL.l SMW_ManagedGraphics_Decompress
	REP.b #$30				; AXY->16
	PLA					;\ The number's row,
	ASL					;| four bytes each
	ASL					;|
	TAX					;/
	SEP.b #$20				; A->8
	LDA.l SMW_ManagedGraphics_Files+$03,x	;> Its format
	BEQ.b .Stock
	CPX.w #$0001*!Define_SMW_ManagedGraphicsFileRowBytes	;\ GFX01 after the special world:
	BNE.b .Whole				;| GFX31 over its first 64 tiles,
	LDA.l !RAM_SMW_Overworld_LevelTileSettings+!Define_SMW_LevelID_ChangeSP2GFX	;| as the 3bpp path below
	BPL.b .Whole				;| swaps them, at 4bpp too
	SEP.b #$10				;| XY->8
	LDY.b #$31				;|
	JSL.l SMW_GraphicsDecompressionRoutines_Main	;/
.Whole:
	REP.b #$30				; AXY->16
	LDY.w #$0000
.Copy:
	LDA.b [!RAM_SMW_Misc_ScratchRAM00],y
	STA.l !REGISTER_WriteToVRAMPortLo
	INY
	INY
	CPY.w #$1000				;> The whole file: 128 tiles of 32 bytes
	BCC.b .Copy
	PLA					;> The JSL's return address, the word
	SEP.b #$30				; AXY->8, as UploadGFXFile returns them
	PLA					;> and its bank
	JML.l SMW_UploadGraphicsFiles_UploadGFXFileDone
.Stock:
	CPX.w #$0100*!Define_SMW_ManagedGraphicsFileRowBytes	;> A file past $FF: its row is $400 or more
	SEP.b #$30				; AXY->8, as the stock decompression leaves them
	BCC.b .Return
	LDY.b #$00				;> None of the game's own the expansion singles out
.Return:
	RTL

; The decompression of a stock file a routine reads as 3bpp data rather than
; uploading -- GFX0F's loading letters, GFX14's overworld water, GFX0B's and
; GFX21's Mode 7 bosses -- in place of the JSL to the decompressor at each:
; entered and left as that JSL is, A and XY 8-bit and Y the file number. A
; 4bpp file is folded back to 3bpp in the buffer, in place and front to
; back, each tile's planes 0 and 1 kept and the low byte of each plane 2/3
; pair, plane 2, after them, so every reader finds the shape the game's own
; file has; its fourth plane is not read there. The buffer's bank is the
; data bank for the fold, and the widths, X and Y go back as found.
SMW_ManagedGraphics_Collapse:
	JSL.l SMW_GraphicsDecompressionRoutines_Main
	PHP
	PHB
	REP.b #$30				; AXY->16
	PHX
	PHY
	TYA					;\ The number's row,
	AND.w #$00FF				;| four bytes each
	ASL					;|
	ASL					;|
	TAX					;/
	SEP.b #$20				; A->8
	LDA.l SMW_ManagedGraphics_Files+$03,x	;> Its format,
	DEC					;  zero for 4bpp alone
	REP.b #$20				; A->16
	BNE.b .Done
	PEA.w ((!RAM_SMW_Graphics_GraphicDecompressionBuffer>>16)<<8)|(!RAM_SMW_Graphics_GraphicDecompressionBuffer>>16)
	PLB					;\ The buffer's bank
	PLB					;/
	LDA.w #$0000				;\ X reads the 4bpp tile,
	TAX					;| Y writes the 3bpp one
	TAY					;/
.Planes01:
	LDA.w !RAM_SMW_Graphics_GraphicDecompressionBuffer&$FFFF,x
	STA.w !RAM_SMW_Graphics_GraphicDecompressionBuffer&$FFFF,y
	INX
	INX
	INY
	INY
	TXA					;\ Sixteen bytes of planes 0
	AND.w #$001F				;| and 1, the tile's first half
	CMP.w #$0010				;|
	BNE.b .Planes01				;/
	SEP.b #$20				; A->8
.Plane2:
	LDA.w !RAM_SMW_Graphics_GraphicDecompressionBuffer&$FFFF,x
	STA.w !RAM_SMW_Graphics_GraphicDecompressionBuffer&$FFFF,y
	INX					;\ Past plane 3's byte
	INX					;/
	INY
	TXA					;\ To the tile's end
	AND.b #$1F				;|
	BNE.b .Plane2				;/
	REP.b #$20				; A->16
	CPX.w #$1000				;> All 128 tiles
	BCC.b .Planes01
.Done:
	PLY
	PLX
	PLB
	PLP
	RTL

; The copy of SP1's tiles $4A-$4F and $5A-$5F that the loading letters
; overwrite, which SMW_RestoreSP1AfterMarioStart puts back: in place of the
; JSL to the decompressor at its head in BufferLoadingLetterTiles, entered
; as that is with AXY 8-bit and Y $00. A 3bpp GFX00 returns to the stock
; copy, which expands each tile as the upload does. A 4bpp GFX00 is already
; what SP1 holds: its twelve tiles are copied whole, $20 bytes each, to the
; same place, and the stock copy is stepped over -- the JSL's return address
; comes off the stack and the jump lands on its last test, CODE_00A8B3, with
; X past the end, AXY 16-bit as the copy leaves them.
SMW_ManagedGraphics_SaveSP1:
	JSL.l SMW_GraphicsDecompressionRoutines_Main
	LDA.l SMW_ManagedGraphics_Files+$03	;> GFX00's format, row 0
	BEQ.b .Return
	REP.b #$30				; AXY->16
	LDX.w #$00BE				;> Six tiles of $20 bytes, a word at a time
.Copy:
	LDA.l !RAM_SMW_Graphics_GraphicDecompressionBuffer+($4A*$20),x
	STA.l !RAM_SMW_Graphics_DecompressedOverworldGFX+$0100,x
	LDA.l !RAM_SMW_Graphics_GraphicDecompressionBuffer+($5A*$20),x
	STA.l !RAM_SMW_Graphics_DecompressedOverworldGFX+$01C0,x
	DEX
	DEX
	BPL.b .Copy
	PLA					;> The JSL's return address, the word
	SEP.b #$20				; A->8
	PLA					;> and its bank
	REP.b #$20				; A->16
	LDX.w #$0180				;> The stock copy's end
	JML.l SMW_BufferLoadingLetterTiles_CODE_00A8B3
.Return:
	RTL

; Point the decompressor at file X: its stream into $8A-$8C, where the
; decompressor reads its source, and the destination its format byte calls
; for into $00-$02. Entered with A 8-bit and X 16-bit, the file number below
; $1000 so the row index is a shift; leaves A 8-bit, X the format times
; two and Y as it was.
;
; Every destination is page-aligned, so the format picks a page and a bank
; out of .Destinations: the stock buffer for a slot's worth of tiles (0, 1)
; and Layer 3's tiles (5), as the displaced stores always wrote; the WRAM
; staging area the boot-time decompression works in for the two shapes it
; holds, the animated tiles' 3bpp (2) and the player's (3); AnimatedTiles
; itself for animated tiles already 4bpp (4), which need no expansion; and
; the Layer 3 tilemap buffer in bank $7F for a tilemap (6), up to $2000
; bytes, which neither the buffer nor the player's graphics can spare. The
; alignment is asserted below rather than assumed.
SMW_ManagedGraphics_PointAt:
	REP.b #$20				; A->16
	TXA					;\ The row: four bytes
	ASL					;| a file
	ASL					;|
	TAX					;/
	SEP.b #$20				; A->8
	LDA.l SMW_ManagedGraphics_Files,x
	STA.b !RAM_SMW_Misc_ScratchRAM8A
	LDA.l SMW_ManagedGraphics_Files+$01,x
	STA.b !RAM_SMW_Misc_ScratchRAM8B
	LDA.l SMW_ManagedGraphics_Files+$02,x
	STA.b !RAM_SMW_Misc_ScratchRAM8C
	LDA.b #$00				;\ The format, two bytes an
	XBA					;| entry, as a wide index
	LDA.l SMW_ManagedGraphics_Files+$03,x	;|
	ASL					;|
	TAX					;/
	LDA.l .Destinations,x
	STA.b !RAM_SMW_Misc_ScratchRAM01
	LDA.l .Destinations+$01,x
	STA.b !RAM_SMW_Misc_ScratchRAM02
	STZ.b !RAM_SMW_Misc_ScratchRAM00
	RTS

; The page and the bank each format decompresses to, 0-6.
.Destinations:
	db !RAM_SMW_Graphics_GraphicDecompressionBuffer>>8,!RAM_SMW_Graphics_GraphicDecompressionBuffer>>16	;> 0: 3bpp slot tiles
	db !RAM_SMW_Graphics_GraphicDecompressionBuffer>>8,!RAM_SMW_Graphics_GraphicDecompressionBuffer>>16	;> 1: 4bpp slot tiles
	db !RAM_SMW_Graphics_DecompressedGFX32>>8,!RAM_SMW_Graphics_DecompressedGFX32>>16			;> 2: animated tiles, 3bpp
	db !RAM_SMW_Graphics_DecompressedGFX32>>8,!RAM_SMW_Graphics_DecompressedGFX32>>16			;> 3: the player's
	db !RAM_SMW_Graphics_DecompressedGFX33>>8,!RAM_SMW_Graphics_DecompressedGFX33>>16			;> 4: animated tiles, 4bpp
	db !RAM_SMW_Graphics_GraphicDecompressionBuffer>>8,!RAM_SMW_Graphics_GraphicDecompressionBuffer>>16	;> 5: Layer 3 tiles
	db !RAM_SMW_Graphics_Layer3TilemapBuffer>>8,!RAM_SMW_Graphics_Layer3TilemapBuffer>>16			;> 6: a Layer 3 tilemap
	assert pc() == SMW_ManagedGraphics_Pointer+!Define_SMW_ManagedGraphicsStubBytes, "The managed graphics stubs are not the size their budget states. Check Define_SMW_ManagedGraphicsStubBytes."
	assert (!RAM_SMW_Graphics_GraphicDecompressionBuffer&$FF) == 0, "The decompression buffer is not page-aligned, so the destination stub cannot pick between it and the staging area by one byte."
	assert (!RAM_SMW_Graphics_DecompressedGFX32&$FF) == 0, "The graphics staging area is not page-aligned, so the destination stub cannot pick between it and the buffer by one byte."
	assert (!RAM_SMW_Graphics_GraphicDecompressionBuffer>>16) == (!RAM_SMW_Graphics_DecompressedGFX32>>16), "The decompression buffer and the graphics staging area are in different banks, so the destination stub cannot write one bank byte for both."
	assert (!RAM_SMW_Graphics_DecompressedGFX33&$FF) == 0, "The animated tiles are not page-aligned, so the destination stub cannot send a 4bpp animated file there."
	assert (!RAM_SMW_Graphics_Layer3TilemapBuffer&$FF) == 0, "The Layer 3 tilemap buffer is not page-aligned, so the destination stub cannot send a tilemap there."

; Where the packed streams begin, once the packing reaches this bank.
SMW_ManagedGraphics_Streams:
	assert pc() == !Loc_SMW_GraphicsBank_Streams, "The graphics bank's head does not end where Config/GraphicsBank.asm says the streams start."

; The per-level graphics' rows and stubs, where that feature is on: a
; fixed-size block at the second graphics bank's head, its edge.
if !Define_SMW_LevelGraphics == !TRUE
	org !Loc_SMW_GraphicsBank_LevelGraphics
	%SMW_PlaceLevelGraphics()
	assert pc() == !Loc_SMW_GraphicsBank_SecondStreams, "The per-level graphics' block does not end where Config/GraphicsBank.asm says the second bank's streams start."
endif
endif
endmacro

;#############################################################################################################
;# The packing, as one sequence: the head, then one org at the first run's
;# start and the stock macro's turn in the packing -- every file inserted
;# where the packing has got to, moved on a run when one would not fit --
;# then the files the project adds, a label where the packed data ends,
;# and the fills.
;#############################################################################################################

; Place the lot. The fills are what the run the packing ended in has left,
; as $FF, then every graphics bank the packing never reached -- the stock
; fill behind the files emits nothing under the define, and a bank the
; assembler never wrote is zeroes otherwise. Called once from each ROM map
; after every bank has emitted, beside the other features' placements; the
; fragment's labels are spelled bare because the map calls this outside any
; namespace. Nothing after the ROM map reads the position this leaves.
macro SMW_PlaceManagedGraphics()
if !Define_SMW_ManagedGraphicsMemory == !TRUE
	%SMW_PlaceManagedGraphicsHead()
	!SMW_ManagedGraphicsEmit = !TRUE
	org !Loc_SMW_ManagedGraphicsRun0_Start
	%DATATABLE_SMW_CompressedGraphics(NULLROM)
SMW_ManagedGraphics_Added:
	incsrc "graphics/added/added-graphics.asm"
	!SMW_ManagedGraphicsEmit = !FALSE
SMW_ManagedGraphics_Free:
	if pc() < !SMW_ManagedGraphicsEnd
		fillbyte $FF : fill !SMW_ManagedGraphicsEnd-pc()
	endif
	!SMW_ManagedGraphicsFillBank #= !SMW_ManagedGraphicsRun
	while !SMW_ManagedGraphicsFillBank < !Define_SMW_GraphicsBankCount
		if !SMW_ManagedGraphicsFillBank == 0
			org !Loc_SMW_GraphicsBank_Streams
		elseif !SMW_ManagedGraphicsFillBank == 1
			org !Loc_SMW_GraphicsBank_SecondStreams
		else
			org ((!Define_SMW_GraphicsBank+!SMW_ManagedGraphicsFillBank)<<$10)|$8008
		endif
		fillbyte $FF : fill (((!Define_SMW_GraphicsBank+!SMW_ManagedGraphicsFillBank)<<$10)|$FFFF)-pc()
		!SMW_ManagedGraphicsFillBank #= !SMW_ManagedGraphicsFillBank+1
	endwhile
endif
endmacro
