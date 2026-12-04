includeonce

;#############################################################################################################
;# The level animations' banks: where the compiled tables and the bytes
;# their frames upload live, taking as many banks upward as they need.
;#
;# Every frame is uploaded straight from ROM, so a hack's animations bring
;# their frames' bytes with them -- tens of kilobytes a hack -- and the
;# tables beside them; that is more than the growable features' single run
;# holds, so the animations take a run of whole banks, as the graphics, the
;# music and the custom tiles do.
;#
;# The editor's build packs them (smw_tools.level_animations): one blob a
;# bank, animations/bank-NN.bin, each assembled at its bank's $8008 behind
;# the bank's RATS tag, and never a table or a frame across a bank's end --
;# a DMA's source does not carry into the next bank. Every address inside a
;# blob is sixteen bits in its own bank, and every bank a table or a frame
;# names is counted from this run's first, which the engine adds at run
;# time: so a blob is the same bytes wherever the run starts.
;#
;# **This run declares no address, and that is what lets it sit last.**
;# Every table is reached through the index in the reserved run
;# (Config/LevelAnimations.asm), at one declared address on every
;# cartridge. The run sits one past the custom tiles' banks, whether or not
;# those are reserved, so growing it moves nothing, and growing any run
;# below moves only this one, which declares nothing.
;#
;# How many banks follows from the fragment, animations/level-animations.asm:
;# one %SMW_LevelAnimationsBank(NN) a blob, in order. A cartridge with the
;# feature reserves one bank at least, holding nothing where no level has
;# an animation. The last bank may be no higher than LoROM's $7D, and on an
;# SA-1 cartridge no higher than $3F.
;#############################################################################################################

; The first bank: one past the custom tiles' banks, whether or not those are
; reserved.
if defined("Define_SMW_LevelAnimationsBank") == 0
	!Define_SMW_LevelAnimationsBank #= !Define_SMW_CustomTilesBank+!Define_SMW_CustomTilesBankCount
endif

; The blobs the fragment names, counted: read here to declare, and again
; from the placement to emit.
!SMW_LevelAnimationsEmit = 0
!SMW_LevelAnimationsBlobs #= 0
macro SMW_LevelAnimationsBank(Bank)
	if !SMW_LevelAnimationsEmit == 0
		if $<Bank> != !SMW_LevelAnimationsBlobs
			error "animations/level-animations.asm names bank <Bank> out of order: one line a blob, from 00 up."
		endif
		!SMW_LevelAnimationsBlobs #= !SMW_LevelAnimationsBlobs+1
	else
		org ((!Define_SMW_LevelAnimationsBank+$<Bank>)<<$10)|$8008
SMW_LevelAnimationsBank<Bank>Data:
		incbin "animations/bank-<Bank>.bin"
		assert pc() <= ((!Define_SMW_LevelAnimationsBank+$<Bank>)<<$10)|$FFFF, "A level animations bank's blob runs past its bank's last byte."
	endif
endmacro
if !Define_SMW_LevelAnimations == !TRUE
	incsrc "animations/level-animations.asm"
endif

if !SMW_LevelAnimationsBlobs > 0
	!SMW_LevelAnimationsBanksNeeded #= !SMW_LevelAnimationsBlobs
else
	!SMW_LevelAnimationsBanksNeeded #= 1
endif
if defined("Define_SMW_LevelAnimationsBankCount") == 0
	!Define_SMW_LevelAnimationsBankCount #= !SMW_LevelAnimationsBanksNeeded
endif
!Define_SMW_LevelAnimationsBankBase #= (!Define_SMW_LevelAnimationsBank<<$10)|$8000
!Define_SMW_LevelAnimationsBankLast #= !Define_SMW_LevelAnimationsBank+!Define_SMW_LevelAnimationsBankCount-1
if defined("Define_SMW_SA1")
	!SMW_LevelAnimationsBankCeiling #= $3F
else
	!SMW_LevelAnimationsBankCeiling #= $7D
endif

!SMW_LevelAnimationsBankWanted #= !Define_SMW_LevelAnimations

!Loc_SMW_LevelAnimationsBank_Packed	#= !Define_SMW_LevelAnimationsBankBase+$0008	;> the first blob, and SMW_LevelAnimationsBankStart
!Loc_SMW_LevelAnimationsBank_End	#= (!Define_SMW_LevelAnimationsBankLast<<$10)|$FFFF	;> SMW_LevelAnimationsBankEnd, the last bank's last byte

; The RATS tags over the banks, and the labels that bound the run. Called
; from each ROM map once every bank has emitted, and once more below from
; the initialize pass, for the reason Config/ReservedBank.asm gives.
macro SMW_ReserveLevelAnimationsBanks()
if !SMW_LevelAnimationsBankWanted == !TRUE
	if !Define_SMW_LevelAnimationsBankCount < !SMW_LevelAnimationsBanksNeeded
		error "The level animations need more banks than Define_SMW_LevelAnimationsBankCount reserves. Raise it, or animate less."
	endif
	if !Define_SMW_LevelAnimationsBankLast > !SMW_LevelAnimationsBankCeiling
		error "The level animations' banks run past the last bank this cartridge maps ROM in at the address it was assembled for. Animate less, or lower the runs below them."
	endif
	if !SMW_CustomTilesBankWanted == !TRUE
		if !Define_SMW_LevelAnimationsBank <= !Define_SMW_CustomTilesBankLast
			error "The level animations' banks must lie above the custom tiles' banks. Check the two bank defines."
		endif
	endif
	if !SMW_MusicBankWanted == !TRUE
		if !Define_SMW_LevelAnimationsBank <= !Define_SMW_MusicBankLast
			error "The level animations' banks must lie above the music banks. Check the two bank defines."
		endif
	endif
	if !SMW_GraphicsBankWanted == !TRUE
		if !Define_SMW_LevelAnimationsBank <= !Define_SMW_GraphicsBankLast
			error "The level animations' banks must lie above the graphics banks. Check the two bank defines."
		endif
	endif
	if !SMW_ReservedBankWanted == !TRUE
		if !Define_SMW_LevelAnimationsBank <= !Define_SMW_ReservedBank
			error "The level animations' banks must lie above the growable features' bank. Check the two bank defines."
		endif
	endif
	if !SMW_LevelBankWanted == !TRUE
		if !Define_SMW_LevelAnimationsBank <= !Define_SMW_LevelBank
			error "The level animations' banks must lie above the level bank. Check the two bank defines."
		endif
	endif
	if !SMW_SpriteBankWanted == !TRUE
		if !Define_SMW_LevelAnimationsBank <= !Define_SMW_SpriteBank
			error "The level animations' banks must lie above the sprite bank. Check the two bank defines."
		endif
	endif
	pushpc
	!SMW_LevelAnimationsBankIndex #= 0
	while !SMW_LevelAnimationsBankIndex < !Define_SMW_LevelAnimationsBankCount
		%SMW_ReserveExpansionBank("The level animations' banks", "Define_SMW_LevelAnimationsBank", !Define_SMW_LevelAnimationsBank+!SMW_LevelAnimationsBankIndex, SMW_LevelAnimationsBank!{SMW_LevelAnimationsBankIndex}Start, SMW_LevelAnimationsBank!{SMW_LevelAnimationsBankIndex}End)
		!SMW_LevelAnimationsBankIndex #= !SMW_LevelAnimationsBankIndex+1
	endwhile
	org !Loc_SMW_LevelAnimationsBank_Packed
SMW_LevelAnimationsBankStart:
	org !Loc_SMW_LevelAnimationsBank_End
SMW_LevelAnimationsBankEnd:
	pullpc
	assert (SMW_LevelAnimationsBankStart>>$10) == !Define_SMW_LevelAnimationsBank, "The level animations' banks' run is not in the bank the slot map says it is."
endif
endmacro

if !SMW_LevelAnimationsBankWanted == !TRUE
	if !FileType == !FileType_InitializeROM
		%SMW_ReserveLevelAnimationsBanks()
	endif
endif

; The blobs, one a bank in the fragment's order, each at its bank's head.
; Nothing unless the feature is on. Called from the tail of each ROM map
; after the reservation.
macro SMW_PlaceLevelAnimationsBanks()
if !SMW_LevelAnimationsBankWanted == !TRUE
	!SMW_LevelAnimationsEmit = 1
	incsrc "animations/level-animations.asm"
	!SMW_LevelAnimationsEmit = 0
endif
endmacro
