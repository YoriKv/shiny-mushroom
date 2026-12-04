includeonce

;#############################################################################################################
;# The level streams' banks: where the managed level banks pack the streams
;# that no longer fit banks $06 and $07 and the level bank, taking as many
;# banks upward as the levels need.
;#
;# A Lunar Magic hack's levels come to more than the two stock banks and the
;# level bank hold -- one level placed tile by tile is twenty kilobytes of
;# objects on its own -- so the packing (Config/ManagedLevelMemory.asm) goes
;# on past the level bank into a run of whole banks, as the graphics, the
;# music, the custom tiles and the level animations do.
;#
;# Each bank is one further run of the packing: from behind its RATS tag at
;# $8008 to its last byte, which nothing is packed into, and a stream never
;# crosses a bank's end -- the loaders walk a stream with a 16-bit index
;# from a 24-bit pointer, which does not carry into the next bank.
;#
;# **This run declares no address, and that is what lets it sit last.**
;# Every stream is reached through the pointer tables and the sprite-bank
;# table, which are assembled from the streams' own labels, so the run may
;# start wherever the runs below it end. It sits one past the level
;# animations' banks, whether or not those are reserved, so growing it moves
;# nothing, and growing any run below moves only this one.
;#
;# How many banks is the build's to say, with
;# --define Define_SMW_LevelStreamsBankCount: the editor works out the
;# smallest count the project's streams fit, as the packing lays them. The
;# count defaults to none, which reserves nothing and leaves the packing its
;# four runs. The run is reserved only with the managed level banks on.
;#
;# Every bank of it is addressed below $80, which is what a Layer 2 pointer
;# needs: a bank byte of $80 or above names a background, not a stream. The
;# last bank may be no higher than LoROM's $7D, and on an SA-1 cartridge no
;# higher than $3F: the Super MMC maps the image's first two megabytes at
;# banks $00-$3F, where this source assembles them.
;#############################################################################################################

; The first bank: one past the level animations' banks, whether or not
; those are reserved.
if defined("Define_SMW_LevelStreamsBank") == 0
	!Define_SMW_LevelStreamsBank #= !Define_SMW_LevelAnimationsBank+!Define_SMW_LevelAnimationsBankCount
endif
if defined("Define_SMW_LevelStreamsBankCount") == 0
	!Define_SMW_LevelStreamsBankCount #= 0
endif
!Define_SMW_LevelStreamsBankLast #= !Define_SMW_LevelStreamsBank+!Define_SMW_LevelStreamsBankCount-1
if defined("Define_SMW_SA1")
	!SMW_LevelStreamsBankCeiling #= $3F
else
	!SMW_LevelStreamsBankCeiling #= $7D
endif

; Whether anything wants the banks at all: the managed level banks, with a
; bank to reserve. A build without both reserves nothing, so a stock
; cartridge gains no RATS tag and no symbol.
!SMW_LevelStreamsBankWanted = !FALSE
if !Define_SMW_ManagedLevelMemory == !TRUE
	if !Define_SMW_LevelStreamsBankCount > 0
		!SMW_LevelStreamsBankWanted = !TRUE
	endif
endif

; How many runs the packing fills: the four of Config/ManagedLevelMemory.asm,
; and one a bank of this run.
!SMW_ManagedLevelRuns #= 4+!Define_SMW_LevelStreamsBankCount

!Loc_SMW_LevelStreamsBank_Packed	#= (!Define_SMW_LevelStreamsBank<<$10)|$8008	;> the first bank's run, and SMW_LevelStreamsBankStart
!Loc_SMW_LevelStreamsBank_End	#= (!Define_SMW_LevelStreamsBankLast<<$10)|$FFFF	;> SMW_LevelStreamsBankEnd, the last bank's last byte

; The RATS tags over the banks, and the labels that bound the run. Called
; from each ROM map before the managed level banks are packed, and once more
; below from the initialize pass, for the reason Config/ReservedBank.asm
; gives.
macro SMW_ReserveLevelStreamsBanks()
if !SMW_LevelStreamsBankWanted == !TRUE
	if !Define_SMW_LevelStreamsBankLast > !SMW_LevelStreamsBankCeiling
		error "The level streams' banks run past the last bank this cartridge maps ROM in at the address it was assembled for. Take bytes out of the levels, or lower the runs below them."
	endif
	if !SMW_LevelAnimationsBankWanted == !TRUE
		if !Define_SMW_LevelStreamsBank <= !Define_SMW_LevelAnimationsBankLast
			error "The level streams' banks must lie above the level animations' banks. Check the two bank defines."
		endif
	endif
	if !SMW_CustomTilesBankWanted == !TRUE
		if !Define_SMW_LevelStreamsBank <= !Define_SMW_CustomTilesBankLast
			error "The level streams' banks must lie above the custom tiles' banks. Check the two bank defines."
		endif
	endif
	if !SMW_MusicBankWanted == !TRUE
		if !Define_SMW_LevelStreamsBank <= !Define_SMW_MusicBankLast
			error "The level streams' banks must lie above the music banks. Check the two bank defines."
		endif
	endif
	if !SMW_GraphicsBankWanted == !TRUE
		if !Define_SMW_LevelStreamsBank <= !Define_SMW_GraphicsBankLast
			error "The level streams' banks must lie above the graphics banks. Check the two bank defines."
		endif
	endif
	if !SMW_SpriteBankWanted == !TRUE
		if !Define_SMW_LevelStreamsBank <= !Define_SMW_SpriteBank
			error "The level streams' banks must lie above the sprite bank. Check the two bank defines."
		endif
	endif
	if !Define_SMW_LevelStreamsBank <= !Define_SMW_LevelBank
		error "The level streams' banks must lie above the level bank. Check the two bank defines."
	endif
	pushpc
	!SMW_LevelStreamsBankIndex #= 0
	while !SMW_LevelStreamsBankIndex < !Define_SMW_LevelStreamsBankCount
		%SMW_ReserveExpansionBank("The level streams' banks", "Define_SMW_LevelStreamsBank", !Define_SMW_LevelStreamsBank+!SMW_LevelStreamsBankIndex, SMW_LevelStreamsBank!{SMW_LevelStreamsBankIndex}Start, SMW_LevelStreamsBank!{SMW_LevelStreamsBankIndex}End)
		!SMW_LevelStreamsBankIndex #= !SMW_LevelStreamsBankIndex+1
	endwhile
	org !Loc_SMW_LevelStreamsBank_Packed
SMW_LevelStreamsBankStart:
	org !Loc_SMW_LevelStreamsBank_End
SMW_LevelStreamsBankEnd:
	pullpc
	assert (SMW_LevelStreamsBankStart>>$10) == !Define_SMW_LevelStreamsBank, "The level streams' banks' run is not in the bank the slot map says it is."
endif
endmacro

if !SMW_LevelStreamsBankWanted == !TRUE
	if !FileType == !FileType_InitializeROM
		%SMW_ReserveLevelStreamsBanks()
	endif
endif
