includeonce

;#############################################################################################################
;# The custom tiles' banks: where the Map16 pages a project holds live,
;# taking as many banks upward as the pages need.
;#
;# A page is $800 bytes of definitions and $200 of acts-like words, and a
;# Lunar Magic hack holds up to 126 of them -- some 160 KB -- so the pages
;# cannot share the growable features' single run (Config/ReservedBank.asm)
;# and need a run of whole banks, as the managed graphics and the custom
;# music do.
;#
;# Each bank is reserved whole behind a RATS tag of its own, for the reason
;# the other reservations give: asar's freespace search takes any long
;# enough run of $00, and a bank the packing has not reached is exactly that,
;# so what holds a bank is the tag over it and a bank boundary is the only
;# line that needs no tuning. SMW_CustomTilesBankStart names the first
;# bank's run and SMW_CustomTilesBankEnd the last bank's last byte.
;#
;# **This run declares no address, and that is what lets it sit last.**
;# Every page is reached through the page directory in the reserved run
;# (Config/CustomTiles.asm), which is at one declared address on every
;# cartridge and is assembled from the pages' own labels, so the pages may
;# start wherever the runs below them end. The run sits above the music
;# banks, which sit above the graphics banks: each run's head is where the
;# one below it ends, so growing this one -- the last -- moves nothing at
;# all, and growing either run below it moves only the runs above that,
;# none of which declares an address.
;#
;# Which bank the run starts in therefore follows the music banks: one past
;# the last of them, whether or not those are reserved, so no combination
;# of the runs can collide. A build may still name its own with
;# --define Define_SMW_CustomTilesBank, and the reservation refuses one that
;# would land on any bank below.
;#
;# How many banks follows from the pages held, which the fragment declares
;# before anything is reserved: the count is what the packing below needs,
;# worked out the way the packing lays the pages, unless a build names one
;# with --define Define_SMW_CustomTilesBankCount, which may be more and is
;# refused if fewer.
;#
;# The last bank may be no higher than LoROM's $7D, and on an SA-1
;# cartridge no higher than $3F: the Super MMC maps the image's first two
;# megabytes at banks $00-$3F, where this source assembles them, and puts
;# the rest at $80-$BF. The reservation needs a cartridge every bank of it
;# exists in, and says so rather than letting the image quietly double.
;#############################################################################################################

; The first bank: one past the music banks, whether or not those are
; reserved. %SMW_ReserveCustomTilesBanks asserts that the run landed in it.
if defined("Define_SMW_CustomTilesBank") == 0
	!Define_SMW_CustomTilesBank #= !Define_SMW_MusicBank+!Define_SMW_MusicBankCount
endif

; How many banks the pages need, laid as %SMW_PlaceCustomTilesBanks lays
; them: every page's definitions from $02 up, then every page's acts-like
; words, each block moved to the next bank where what is left of one would
; not hold it, and no bank's last byte packed into.
!SMW_CustomTilesBanksNeeded #= 1
!SMW_CustomTilesCursor #= $8008
!SMW_CustomTilesCounted #= 0
while !SMW_CustomTilesCounted < !SMW_CustomTilesDefinitionPages+!SMW_CustomTilesActsLikePages
	if !SMW_CustomTilesCounted < !SMW_CustomTilesDefinitionPages
		!SMW_CustomTilesSize #= !Define_SMW_CustomTiles_PageDefinitionBytes
	else
		!SMW_CustomTilesSize #= !Define_SMW_CustomTiles_PageActsLikeBytes
	endif
	if !SMW_CustomTilesCursor+!SMW_CustomTilesSize > $FFFF
		!SMW_CustomTilesBanksNeeded #= !SMW_CustomTilesBanksNeeded+1
		!SMW_CustomTilesCursor #= $8008
	endif
	!SMW_CustomTilesCursor #= !SMW_CustomTilesCursor+!SMW_CustomTilesSize
	!SMW_CustomTilesCounted #= !SMW_CustomTilesCounted+1
endwhile
if defined("Define_SMW_CustomTilesBankCount") == 0
	!Define_SMW_CustomTilesBankCount #= !SMW_CustomTilesBanksNeeded
endif
!Define_SMW_CustomTilesBankBase #= (!Define_SMW_CustomTilesBank<<$10)|$8000
!Define_SMW_CustomTilesBankLast #= !Define_SMW_CustomTilesBank+!Define_SMW_CustomTilesBankCount-1
if defined("Define_SMW_SA1")
	!SMW_CustomTilesBankCeiling #= $3F
else
	!SMW_CustomTilesBankCeiling #= $7D
endif

; Whether anything wants the banks at all. A build without the custom tiles
; reserves nothing, so a stock cartridge gains no RATS tag and no symbol.
!SMW_CustomTilesBankWanted #= !Define_SMW_CustomTiles

!Loc_SMW_CustomTilesBank_Tag	#= !Define_SMW_CustomTilesBankBase+$0000	;> the first bank's RATS tag, 8 bytes
!Loc_SMW_CustomTilesBank_Packed	#= !Define_SMW_CustomTilesBankBase+$0008	;> the first page, and SMW_CustomTilesBankStart
!Loc_SMW_CustomTilesBank_End	#= (!Define_SMW_CustomTilesBankLast<<$10)|$FFFF	;> SMW_CustomTilesBankEnd, the last bank's last byte

; The RATS tags over the banks, and the labels that bound the run. Called
; from each ROM map once every bank has emitted -- and once more below, from
; the initialize pass, which is the one that matters: asar chooses freespace
; against the file as it stands when a pass starts, so the tags have to be
; on disk before the pass that assembles a patch (Config/ReservedBank.asm
; has the measurement). The ROM map's call writes the same bytes again,
; which is where the end label comes from.
macro SMW_ReserveCustomTilesBanks()
if !SMW_CustomTilesBankWanted == !TRUE
	if !Define_SMW_CustomTilesBankCount < !SMW_CustomTilesBanksNeeded
		error "The custom tiles' pages need more banks than Define_SMW_CustomTilesBankCount reserves. Raise it, or hold fewer pages."
	endif
	if !Define_SMW_CustomTilesBankLast > !SMW_CustomTilesBankCeiling
		error "The custom tiles' banks run past the last bank this cartridge maps ROM in at the address it was assembled for. Hold fewer pages, or lower the runs below them."
	endif
	if !SMW_ReservedBankWanted == !TRUE
		if !Define_SMW_CustomTilesBank <= !Define_SMW_ReservedBank
			error "The custom tiles' banks must lie above the growable features' bank. Check the two bank defines."
		endif
	endif
	if !SMW_LevelBankWanted == !TRUE
		if !Define_SMW_CustomTilesBank <= !Define_SMW_LevelBank
			error "The custom tiles' banks must lie above the level bank. Check the two bank defines."
		endif
	endif
	if !SMW_SpriteBankWanted == !TRUE
		if !Define_SMW_CustomTilesBank <= !Define_SMW_SpriteBank
			error "The custom tiles' banks must lie above the sprite bank. Check the two bank defines."
		endif
	endif
	if !SMW_GraphicsBankWanted == !TRUE
		if !Define_SMW_CustomTilesBank <= !Define_SMW_GraphicsBankLast
			error "The custom tiles' banks must lie above the graphics banks. Check the two bank defines."
		endif
	endif
	if !SMW_MusicBankWanted == !TRUE
		if !Define_SMW_CustomTilesBank <= !Define_SMW_MusicBankLast
			error "The custom tiles' banks must lie above the music banks. Check the two bank defines."
		endif
	endif
	pushpc
	; One reservation each, for the graphics banks' reason: a bank the packing
	; never reaches still has to read as taken.
	!SMW_CustomTilesBankIndex #= 0
	while !SMW_CustomTilesBankIndex < !Define_SMW_CustomTilesBankCount
		%SMW_ReserveExpansionBank("The custom tiles' banks", "Define_SMW_CustomTilesBank", !Define_SMW_CustomTilesBank+!SMW_CustomTilesBankIndex, SMW_CustomTilesBank!{SMW_CustomTilesBankIndex}Start, SMW_CustomTilesBank!{SMW_CustomTilesBankIndex}End)
		!SMW_CustomTilesBankIndex #= !SMW_CustomTilesBankIndex+1
	endwhile
	; And the run's own two labels over the lot of them: the first bank's head
	; and the last bank's last byte. Placed rather than aliased so a symbol
	; file carries both.
	org !Loc_SMW_CustomTilesBank_Packed
SMW_CustomTilesBankStart:
	org !Loc_SMW_CustomTilesBank_End
SMW_CustomTilesBankEnd:
	pullpc
	assert (SMW_CustomTilesBankStart>>$10) == !Define_SMW_CustomTilesBank, "The custom tiles' banks' run is not in the bank the slot map says it is."
	assert SMW_CustomTilesBankEnd == !Loc_SMW_CustomTilesBank_End, "The custom tiles' banks' end label is not where the layout says the last bank ends."
endif
endmacro

; The same reservation, laid down in the initialize pass -- see the macro.
if !SMW_CustomTilesBankWanted == !TRUE
	if !FileType == !FileType_InitializeROM
		%SMW_ReserveCustomTilesBanks()
	endif
endif

; The banks themselves, as one sequence: one org at the first bank's head,
; then the definitions of every page held from $02 up, then the acts-like
; words of every page held, each block in fragment order and moved to the
; next bank's head where this one would not hold it. Nothing unless the
; feature is on, in which case nothing else shares the run.
;
; Called from the tail of each ROM map after the reservation, once every
; bank has emitted. Nothing after the ROM map reads the position this
; leaves.
macro SMW_PlaceCustomTilesBanks()
if !SMW_CustomTilesBankWanted == !TRUE
	org !Loc_SMW_CustomTilesBank_Packed
	!SMW_CustomTilesRun #= 0
	!SMW_CustomTilesEmit = 1
	incsrc "GFX/Map16/held-pages.asm"
	!SMW_CustomTilesEmit = 2
	incsrc "GFX/Map16/held-pages.asm"
	!SMW_CustomTilesEmit = 0
	assert pc() <= !Loc_SMW_CustomTilesBank_End, "The custom tiles' pages have outgrown the banks reserved for them."
	assert !SMW_CustomTilesRun == !SMW_CustomTilesBanksNeeded-1, "The custom tiles' pages took more banks than the count worked out for them. Check the count's loop against the placement."
endif
endmacro
