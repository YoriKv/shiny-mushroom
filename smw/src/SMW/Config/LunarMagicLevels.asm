includeonce

;#############################################################################################################
;# Lunar Magic level compatibility: every arrival placed from one table, a
;# level's Layer 2 scroll settings, and its background and sprite spawn
;# settings.
;#
;# Lunar Magic describes where the player enters a level three times over --
;# a level's main entrance across seven of its secondary-header bytes, a
;# secondary entrance across six bytes of its own, a separate midway
;# entrance across four more -- and the secondary entrance's six have a
;# place for everything the other two say. Setting
;# !Define_SMW_LunarMagicLevels to !TRUE gives this cartridge one table of
;# such rows, levels/properties/arrivals.asm, and places the player by one
;# row of it at every load:
;#
;#   the destination level's low byte
;#   bbffyyyy  Layer 2's and Layer 1's starting camera height, the row
;#   xxxSSSSS  the column, the screen
;#   IPXXDAAA  slippery, placed at a tile, the column's high bits, the
;#             destination's ninth bit, the entrance action
;#   EFYYYYYY  an exit to the overworld, the camera offset's sign, the tile
;#             row's high bits
;#   RLW--...  the camera placed from the player, facing left, water
;#
;# Rows $000-$1FF are the secondary entrances, by entrance number; rows
;# $200-$3FF each level's main entrance and rows $400-$5FF each level's
;# midway row, both by level. A midway row is its screen alone -- the main
;# entrance moved there, as the stock game has it -- unless bit 4 of its
;# last byte gives the level a midway entrance of its own, which is then the
;# row whole.
;#
;# **The stock tables' entrance bits are not what places the player.** The
;# stock load still runs, and still reads the secondary header's and the
;# secondary entrances' rows; this file's load stub then places the player,
;# the camera, the entrance action and the midway screen again from the
;# row, so nothing those bits say survives the load. What the secondary
;# header still decides is the level's own: its Layer 2 scroll nibble, its
;# Layer 3 setting, the no-Yoshi-intro flag and the two layout bits. A
;# secondary entrance's destination is read from the row too, at the moment
;# the stock load would have read its own table.
;#
;# Three more tables hold a level's own Lunar Magic settings, one byte per
;# level each, a fragment per table under levels/properties/:
;#
;# - lunar-magic-scroll.asm, SHCvvvvv: S says the level scrolls Layer 2 by
;#   two settings rather than the header's pair, vvvvv the vertical one and
;#   H the horizontal one's fifth bit, over the header's nibble;
;#   C is the tool's own auto-set-screens flag.
;# - lunar-magic-background.asm, O--ooooo: ooooo the background's height in
;#   rows less one, or with O its offset from Layer 1 -- read where an
;#   arrival places the camera from the player.
;# - lunar-magic-spawn.asm, -----tTT: TT which vertical spawn window the
;#   level's sprites keep to under Lunar Magic's sprite list format, handed
;#   to the level dimensions' walker (Config/LevelDimensions.asm) at the
;#   load, and t the smart-spawn flag, read by nothing here.
;#
;# A level Lunar Magic has not touched is $20, $1A and $00 in those, and the
;# shipped arrival rows are the stock tables' own entrances with none of
;# Lunar Magic's flags, so the tables with nothing edited change nothing a
;# stock level does -- but for one thing: a midway entrance lands on the
;# level's own axis, where the stock game puts its screen on X even in a
;# vertical level. No shipped level with a midway point is vertical.
;#
;# **A midway entrance can be another level's.** Bit 3 of a midway row's
;# last byte, beside bit 4, says the level's midway entrance is the level
;# the row's destination names -- its low byte, and D its ninth bit -- and
;# the load then starts over for that level, entering it by its own midway
;# row. Once: a level redirected to is entered, wherever its own row points.
;#
;# **A screen exit and a secondary entrance can each name their own ninth
;# bit.** The stock game takes a destination's ninth bit from the overworld
;# map the player is on, so a level on the main map reaches levels and
;# entrances $000-$0FF and one on a submap $100-$1FF. Lunar Magic lets both
;# say otherwise. A screen exit's flag nibble is wush: with u set, h is the
;# ninth bit of what the exit names -- the level, or with s the secondary
;# entrance -- and with u clear the map's stands. A secondary entrance's
;# row has D, the ninth bit of the level it loads, which is read for any
;# row with something written in it; a blank row loads the level the stock
;# game would, the entrance number's own half.
;#
;# Two things are carried and read by nothing yet: w on a screen exit with
;# u, Lunar Magic's water flag for the level it leads to; and E, a secondary
;# entrance that leaves for the overworld.
;#
;# Nine hooks give those their meaning, each exactly one JSL or JML over
;# instructions of the same size, at the spots Lunar Magic hooks for its own:
;#
;# - SMW_ExtendedObj00_ScreenExit (Banks/Bank0D.asm), the screen-exit
;#   object's two stores: the exit's four flags are kept whole for its
;#   screen, and the level's secondary flag is the one bit that says so.
;# - SMW_SpecifySublevelToLoad (Banks/Bank05.asm, ahead of CODE_05D7D2),
;#   where the overworld map becomes a destination's ninth bit: the exit's
;#   own h is answered instead where its u says so.
;# - SMW_SpecifySublevelToLoad (Banks/Bank05.asm, LM250Hijack_Expand05F800),
;#   where the stock load reads a secondary entrance's destination: the
;#   entrance's row is staged and its first byte returned instead.
;# - SMW_SpecifySublevelToLoad (Banks/Bank05.asm, CODE_05DA17), after the
;#   stock load has taken the header's pair and placed the entrance: the
;#   arrival's row is staged if it is not yet, the player is placed by it,
;#   a level with S set has its two settings written over the pair, and an
;#   arrival with R has its camera and Layer 2 placed.
;# - SMW_InitializeLevelRAM (Banks/Bank00.asm, LM000Hijack_JSLTo05DD00):
;#   the arrival's slippery and water flags, where the stock init decides
;#   the same from the entrance action.
;# - SMW_GameMode11_LoadSublevel (Banks/Bank00.asm, CODE_00A796), the
;#   routine that fixes Layer 2's vertical offset from Layer 1 once per
;#   load: taken over whole, so the self-scrolling settings start their
;#   accumulators, a relative entrance keeps the offset the load already
;#   placed, and the player faces the way the entrance says. The offset
;#   itself is the stock routine's arithmetic, which Lunar Magic leaves
;#   alone: the distance for constant, half of Layer 1's start for medium,
;#   an eighth for every other setting -- the slow pair's included, so the
;#   background starts a little higher than it scrolls, as it always has.
;# - SMW_PlayerState07_ShootOutOfPipe (Banks/Bank00.asm,
;#   LM300Hijack_ShootingDirectionOnLevelLoad): the X speed the shoot-out
;#   loads is read from !RAM_SMW_LM_Misc_PipeShootDirection, which the load
;#   sets, in place of the rightward constant.
;# - SMW_HandleStandardLevelCameraScroll (Banks/Bank00.asm, CODE_00F79D),
;#   the once-a-frame placement of Layer 2 against Layer 1: taken over up to
;#   the point the displacements are measured.
;# - SMW_ProcessScrollSprites (Banks/Bank05.asm, Layer2), the once-a-frame
;#   pass that moves an interactive Layer 2: a self-scrolling setting in a
;#   level whose Layer 2 is interactive steps here, the way a scroll sprite
;#   would, so the layer's committed position moves with it.
;#
;# A self-scrolling setting keeps its state where the Layer 2 scroll sprites
;# keep theirs -- the speed in !RAM_SMW_L2ScrollSpr_XSpeedLo and
;# !RAM_SMW_L2ScrollSpr_YSpeedLo, a byte of fraction in
;# !RAM_SMW_L2ScrollSpr_CurrentState and !RAM_SMW_L2ScrollSpr_Timer, the
;# pixels scrolled so far in !RAM_SMW_L2ScrollSpr_SubXPosLo and, for the
;# vertical axis, in the offset itself -- which is what Lunar Magic does,
;# and is free while no such sprite is active: a level that has one keeps
;# the sprite and the setting is not stepped.
;#
;# Every rule of a main entrance's placement and of the scroll settings was
;# measured against a Lunar Magic 3.63 save running the same level: the
;# tables edited, the level entered, the placement read back off work RAM,
;# on both cartridges. A secondary and a midway entrance are placed by the
;# same code from the same row, and were measured against the main
;# entrance's placement rather than against the tool's.
;#
;# The define needs a cartridge assembled at 1 MB or larger, which the
;# bank's reservation says rather than letting the image quietly double.
;#############################################################################################################

; Off unless a build asks for it, guarded so --define wins:
; --define Define_SMW_LunarMagicLevels=1 turns the tables on.
if defined("Define_SMW_LunarMagicLevels") == 0
	!Define_SMW_LunarMagicLevels = !FALSE
endif

; The three per-level tables, one byte per level each, and the arrival
; table, six bytes a row. What the whole block comes to -- these and the
; stubs behind them -- is !Define_SMW_Block_LunarMagicLevels, declared with
; every other block in Config/PackedRuns.asm because the palettes behind it
; are read past the same figure and the editor prices the bank against it.
; The placement asserts what it emitted against it.
!Define_SMW_LunarMagicLevelsTableBytes	#= $0200
!Define_SMW_LunarMagicLevelsTablesBytes	#= $0003*!Define_SMW_LunarMagicLevelsTableBytes

; The arrival table: three kinds of $200 rows, six bytes a row.
!Define_SMW_LunarMagicLevels_RowBytes		#= $0006
!Define_SMW_LunarMagicLevels_SecondaryRow	#= $0000	;> by entrance number
!Define_SMW_LunarMagicLevels_MainRow		#= $0200	;> by level
!Define_SMW_LunarMagicLevels_MidwayRow		#= $0400	;> by level
!Define_SMW_LunarMagicLevels_Rows		#= $0600
!Define_SMW_LunarMagicLevelsArrivalBytes	#= !Define_SMW_LunarMagicLevels_Rows*!Define_SMW_LunarMagicLevels_RowBytes

; A row's bits, by byte.
!Define_SMW_LunarMagicLevels_Screen		= $1F	;> byte 2, SSSSS
!Define_SMW_LunarMagicLevels_Slippery		= $80	;> byte 3, I
!Define_SMW_LunarMagicLevels_Tile		= $40	;> byte 3, P: the entrance at a tile
!Define_SMW_LunarMagicLevels_HighX		= $30	;> byte 3, XX: the tile column's high two bits
!Define_SMW_LunarMagicLevels_Action		= $07	;> byte 3, AAA
!Define_SMW_LunarMagicLevels_OffsetHigh		= $40	;> byte 4, F: the camera offset's sign
!Define_SMW_LunarMagicLevels_HighY		= $3F	;> byte 4, YYYYYY: the tile row's high six bits
!Define_SMW_LunarMagicLevels_Relative		= $80	;> byte 5, R: the camera from the player
!Define_SMW_LunarMagicLevels_FaceLeft		= $40	;> byte 5, L
!Define_SMW_LunarMagicLevels_Water		= $20	;> byte 5, W
!Define_SMW_LunarMagicLevels_SeparateMidway	= $10	;> byte 5 of a midway row: an entrance of the level's own
!Define_SMW_LunarMagicLevels_MidwayRedirect	= $08	;> byte 5 of a midway row: that entrance is another level's
!Define_SMW_LunarMagicLevels_DestinationHigh	= $08	;> byte 3, D: the destination's ninth bit

; A screen exit's flags, the low nibble of its second byte, wush.
!Define_SMW_LunarMagicLevels_ExitHigh		= $01	;> h: the ninth bit, where u says it is the exit's own
!Define_SMW_LunarMagicLevels_ExitSecondary	= $02	;> s: the exit names a secondary entrance
!Define_SMW_LunarMagicLevels_ExitOwnHigh	= $04	;> u: h is this exit's, not the map's
!Define_SMW_LunarMagicLevels_ExitFlags		= $0F

; The scroll byte's bits.
!Define_SMW_LunarMagicLevels_SeparateScroll	= $80	;> S: the two settings below, not the header's pair
!Define_SMW_LunarMagicLevels_HorizontalHigh	= $40	;> H: the horizontal setting's fifth bit, over the header's nibble
!Define_SMW_LunarMagicLevels_VerticalScroll	= $1F	;> vvvvv: the vertical setting

; The background byte's bits.
!Define_SMW_LunarMagicLevels_BackgroundRelative	= $80	;> O: Layer 2 from Layer 1, not from its height
!Define_SMW_LunarMagicLevels_BackgroundRows	= $1F	;> ooooo: the background's rows less one, or its offset

; The spawn byte's bits.
!Define_SMW_LunarMagicLevels_SpawnWindow	= $03	;> TT

; The stock horizontal level: how far the camera may scroll down, and how
; tall the level is -- the terms Lunar Magic's relative placement works in.
; The two are read out of the RAM the level dimensions keep them in
; (Config/LevelDimensions.asm), which the load stub below writes the stock
; figures into first, so a cartridge without that feature reads these and
; one with it reads the level's own.
!Define_SMW_LunarMagicLevels_MaxCameraY		= $00C0
!Define_SMW_LunarMagicLevels_StockHeight	= $01B0
!Define_SMW_LunarMagicLevels_Row		= $0010	;> a row of blocks, in pixels

; The pipe shoot direction the load writes: rightwards, or leftwards for L.
!Define_SMW_LunarMagicLevels_ShootRight		= $40
!Define_SMW_LunarMagicLevels_ShootLeft		= $C0

; The settings' bands.
!Define_SMW_LunarMagicLevels_FastScroll		= $08	;> 6:5, the one ratio that is not a shift
!Define_SMW_LunarMagicLevels_FirstUnusedScroll	= $09	;> $09-$0F scroll not at all
!Define_SMW_LunarMagicLevels_FirstSelfScroll	= $10	;> $10 up scroll by themselves
!Define_SMW_LunarMagicLevels_SelfScrollSpeeds	= $0C	;> six speeds each way

;#############################################################################################################
;# Where they go: behind the per-level code's block, or at the packed
;# head -- Config/LevelBank.asm works the address out -- and ahead of the
;# custom palettes, whose blobs are the packed head's growing end.
;#############################################################################################################

; Place the four tables and the stubs. Called from %SMW_PlaceLevelBank
; behind the per-level code's block.
macro SMW_PlaceLunarMagicLevels()
if !Define_SMW_LunarMagicLevels == !TRUE
	assert pc() == !Loc_SMW_LevelBank_LunarMagic, "The Lunar Magic tables must follow the per-level code, or lead the level bank: they have to sit at one address per cartridge."

; The three per-level tables and the arrival table, each a fragment the
; editor writes rows into.
namespace SMW_LunarMagicLevels
	incsrc "levels/properties/lunar-magic-scroll.asm"
	assert pc() == SMW_LunarMagicLevels_Scroll+!Define_SMW_LunarMagicLevelsTableBytes, "The Lunar Magic scroll table is not $200 rows. Check levels/properties/lunar-magic-scroll.asm."
	incsrc "levels/properties/lunar-magic-background.asm"
	assert pc() == SMW_LunarMagicLevels_Background+!Define_SMW_LunarMagicLevelsTableBytes, "The Lunar Magic background table is not $200 rows. Check levels/properties/lunar-magic-background.asm."
	incsrc "levels/properties/lunar-magic-spawn.asm"
	assert pc() == SMW_LunarMagicLevels_Spawn+!Define_SMW_LunarMagicLevelsTableBytes, "The Lunar Magic spawn table is not $200 rows. Check levels/properties/lunar-magic-spawn.asm."
	incsrc "levels/properties/arrivals.asm"
	assert pc() == SMW_LunarMagicLevels_Arrivals+!Define_SMW_LunarMagicLevelsArrivalBytes, "The arrival table is not $600 rows of six bytes. Check levels/properties/arrivals.asm."
namespace off

; The secondary-entrance hook in bank $05 lands here, in place of the read
; of the destination's low byte out of the stock table: entered with A
; 8-bit and XY 16-bit, the data bank $05, and Y the entrance number the
; stock load built from the screen exit's byte and the overworld map. The
; entrance's row is staged whole, for the load stub and the two after it to
; place the player by, and its first byte is the destination the stock read
; would have returned. Y is kept: the stock load indexes its own tables
; with it next.
SMW_LunarMagicLevels_SecondaryArrival:
	REP.b #$20				; A->16
	TYA
	AND.w #$01FF
	JSR.w SMW_LunarMagicLevels_Stage
	LDA.l !RAM_SMW_LunarMagicLevels_Arrival	;\ A row with nothing in its first
	ORA.l !RAM_SMW_LunarMagicLevels_Arrival+$02	;| four bytes names no level: the
	SEP.b #$20				;| entrance number's half stands
	BEQ.b .Named				;/ A->8
	LDA.l !RAM_SMW_LunarMagicLevels_Arrival+$03
	AND.b #!Define_SMW_LunarMagicLevels_DestinationHigh
	LSR					;\ D, as the ninth bit of the level
	LSR					;| the load goes on to read
	LSR					;/
	STA.b !RAM_SMW_Misc_ScratchRAM0F
.Named:
	LDA.l !RAM_SMW_LunarMagicLevels_Arrival	;> The destination's low byte
	RTL

; The screen-exit object's hook in bank $0D lands here, in place of its two
; stores: entered with AXY 8-bit, X the exit's screen and the exit's second
; byte in $0B. The four flags are kept whole for the screen, where the stock
; game kept the low one and read it nowhere; the level's secondary flag is
; the one bit that says so, where the stock game shifted the whole byte
; down and so took any flag above it for the same.
SMW_LunarMagicLevels_ExitFlags:
	LDA.b !RAM_SMW_Misc_ScratchRAM0B
	AND.b #!Define_SMW_LunarMagicLevels_ExitFlags
	STA.w !RAM_SMW_Misc_SubscreenExitProperties,x
	AND.b #!Define_SMW_LunarMagicLevels_ExitSecondary
	STA.w !RAM_SMW_Flag_UseSecondaryEntrance
	RTL

; Extended object 02, the expanded screen exit, dispatched here from bank
; $0D's extended-object table in place of the stock table's null entry:
; 000ppppp 0000---- 00000010 dddddddd HHHHw11h, the stock exit with its flag
; nibble wush moved to the low nibble of a fifth byte, u and s always set.
; Entered as every extended object is, AXY 8-bit, the record's first byte in
; $0A and the level data pointer at its fourth. The stock exit's two stores
; are made the same way -- the destination's low byte for the screen, the
; flags through the stub above -- and the pointer is stepped past both
; bytes. HHHH, the destination's bits past the ninth, would name secondary
; entrances past the $1FF this cartridge holds rows for, and are not read.
; Returns through an RTS in bank $0D, to the dispatcher whose JSR is the
; return on the stack.
SMW_LunarMagicLevels_ExpandedExit:
	LDY.b #$01
	LDA.b [!RAM_SMW_Pointer_Layer1DataLo],y	;\ HHHHw11h: its low nibble is
	STA.b !RAM_SMW_Misc_ScratchRAM0B	;/ where the stock exit keeps wush
	DEY
	LDA.b [!RAM_SMW_Pointer_Layer1DataLo],y	;> dddddddd
	PHA
	REP.b #$20				; A->16
	LDA.b !RAM_SMW_Pointer_Layer1DataLo	;\ Past the record's last two bytes
	CLC					;|
	ADC.w #$0002				;|
	STA.b !RAM_SMW_Pointer_Layer1DataLo	;/
	SEP.b #$20				; A->8
	LDA.b !RAM_SMW_Misc_ScratchRAM0A	;\ The exit's screen
	AND.b #$1F				;|
	TAX					;/
	PLA
	STA.w !RAM_SMW_Misc_SubscreenExitEntranceNumberLo,x
	JSL.l SMW_LunarMagicLevels_ExitFlags
	JML.l SMW_ExtendedObj01_ScreenJump_Return

; The load's hook in bank $05 lands here as a screen exit is taken, in place
; of the two instructions that turn the overworld map into a destination's
; ninth bit: entered with AXY 8-bit, A the map the player is on, zero for
; the main one, and X the screen whose exit is being taken. Returns the
; ninth bit in A -- the exit's own h where its u says so, and otherwise the
; map's, one for any submap -- and settles from the same screen's flags
; whether this exit names a secondary entrance, so a level may hold both
; kinds.
SMW_LunarMagicLevels_ExitHigh:
	TAY					;> The map, kept
	LDA.w !RAM_SMW_Misc_SubscreenExitProperties,x
	AND.b #!Define_SMW_LunarMagicLevels_ExitSecondary
	STA.w !RAM_SMW_Flag_UseSecondaryEntrance
	LDA.w !RAM_SMW_Misc_SubscreenExitProperties,x
	BIT.b #!Define_SMW_LunarMagicLevels_ExitOwnHigh
	BEQ.b .Map
	AND.b #!Define_SMW_LunarMagicLevels_ExitHigh
	RTL
.Map:
	TYA
	BEQ.b .Return
	LDA.b #$01
.Return:
	RTL

; Stage row A of the arrival table: the six bytes into
; !RAM_SMW_LunarMagicLevels_Arrival, where every stub of this file reads
; the arrival from. A and XY 16-bit; the scratch word at $08 is spent.
SMW_LunarMagicLevels_Stage:
	JSR.w SMW_LunarMagicLevels_RowOffset
; ...and the entry for a row whose offset X already holds.
SMW_LunarMagicLevels_StageAt:
	LDA.l SMW_LunarMagicLevels_Arrivals,x
	STA.l !RAM_SMW_LunarMagicLevels_Arrival
	LDA.l SMW_LunarMagicLevels_Arrivals+$02,x
	STA.l !RAM_SMW_LunarMagicLevels_Arrival+$02
	LDA.l SMW_LunarMagicLevels_Arrivals+$04,x
	STA.l !RAM_SMW_LunarMagicLevels_Arrival+$04
	RTS

; Row A's offset into the arrival table, in X: the row times six. A and XY
; 16-bit; the scratch word at $08 is spent.
SMW_LunarMagicLevels_RowOffset:
	ASL
	STA.b !RAM_SMW_Misc_ScratchRAM08
	ASL
	CLC
	ADC.b !RAM_SMW_Misc_ScratchRAM08
	TAX
	RTS

; The load hook in bank $05 lands here, in place of the SEP and the read
; that follow the stock load's last store of the pair, once
; !RAM_SMW_Flag_Layer2HorizontalScrollLevelSetting and its vertical twin
; hold the header's pair. Entered with whatever widths the paths into
; CODE_05DA17 left, which the displaced SEP normalised and this does too;
; the data bank is $05, whose low addresses mirror work RAM. The level
; number is the word the shared stash keeps (Config/LevelNumberStash.asm),
; stored earlier in the same routine.
;
; Four things in turn. The arrival's row is staged: a secondary entrance's
; already is, by the hook above; a level entered from the map through its
; midway point takes its midway row, or its main row on the midway row's
; screen where that is all the midway row holds -- or, where the row says
; the midway entrance is another level's, the load starts over for that
; level from the point the stock code has a level number and nothing else,
; and comes back through here for it; every other load takes the level's
; main row. The player is placed by it -- the entrance action,
; the position, the screen on the level's own axis, and the two layers'
; starting heights -- over whatever the stock load placed from its own
; tables. A level with S set has its two scroll settings written over the
; pair. And an arrival with R has its camera and Layer 2 placed from the
; player.
SMW_LunarMagicLevels_ScrollSettings:
	REP.b #$30				; AXY->16
	LDA.w #!Define_SMW_LunarMagicLevels_MaxCameraY	;\ The stock floor and height, for
	STA.l !RAM_SMW_LevelDimensions_MaxCameraY	;| the relative placement and the
	LDA.w #!Define_SMW_LunarMagicLevels_StockHeight	;| RAM initialisation to read, on a
	STA.b !RAM_SMW_LevelDimensions_Height	;/ cartridge with no heights of its own
; ...and the entry a cartridge with heights takes, its load having measured
; the level's own into the same two places first (Config/LevelDimensions.asm).
; AXY 16-bit.
SMW_LunarMagicLevels_ScrollSettings_Sized:
	LDA.l !RAM_SMW_LevelNumberStash_LoadedLevel
	AND.w #$01FF
	STA.b !RAM_SMW_Misc_ScratchRAM04	;> The level, as the tables' index
	SEP.b #$20				; A->8
	LDA.w !RAM_SMW_Counter_SublevelsEntered
	BEQ.b .FromMap
	LDA.w !RAM_SMW_Flag_UseSecondaryEntrance
	BNE.b .Staged				;> A secondary entrance: staged as its level was chosen
.Main:
	REP.b #$20				; A->16
	LDA.b !RAM_SMW_Misc_ScratchRAM04
	CLC
	ADC.w #!Define_SMW_LunarMagicLevels_MainRow
	JSR.w SMW_LunarMagicLevels_Stage
	BRA.b .Staged
.FromMap:
	REP.b #$20				; A->16
	LDA.b !RAM_SMW_Misc_ScratchRAM04
	CLC
	ADC.w #!Define_SMW_LunarMagicLevels_MidwayRow
	JSR.w SMW_LunarMagicLevels_RowOffset
	SEP.b #$20				; A->8
	LDA.l SMW_LunarMagicLevels_Arrivals+$02,x	;\ The midway screen, which is also
	AND.b #!Define_SMW_LunarMagicLevels_Screen	;| what lets the level record a
	STA.w !RAM_SMW_Misc_MidwayEntranceScreen	;/ midway point at all
	STA.b !RAM_SMW_Misc_ScratchRAM06
	LDA.w !RAM_SMW_Flag_OverrideNoYoshiIntroForMidwayEntrance
	BEQ.b .Main				;> The midway point has not been passed
	LDA.l SMW_LunarMagicLevels_Arrivals+$05,x
	BIT.b #!Define_SMW_LunarMagicLevels_SeparateMidway
	BEQ.b .Moved
	AND.b #!Define_SMW_LunarMagicLevels_MidwayRedirect
	BEQ.b .Own
	LDA.l !RAM_SMW_LunarMagicLevels_Redirected
	BNE.b .Moved				;> Redirected here already: this level is the one entered
	INC
	STA.l !RAM_SMW_LunarMagicLevels_Redirected
	LDA.l SMW_LunarMagicLevels_Arrivals,x	;\ The level the row names, into the
	STA.b !RAM_SMW_Misc_ScratchRAM0E	;| scratch the stock load keeps the
	LDA.l SMW_LunarMagicLevels_Arrivals+$03,x	;| level number in
	AND.b #!Define_SMW_LunarMagicLevels_DestinationHigh	;|
	LSR					;|
	LSR					;|
	LSR					;|
	STA.b !RAM_SMW_Misc_ScratchRAM0F	;/
	PLA					;\ The hook's return is dropped: the
	PLA					;| load starts over where the stock
	PLA					;/ code reads the level's pointers
	JML.l SMW_SpecifySublevelToLoad_CODE_05D8B7
.Own:
	REP.b #$20				; A->16
	JSR.w SMW_LunarMagicLevels_StageAt	;> A midway entrance of the level's own
	BRA.b .Staged
.Moved:
	REP.b #$20				; A->16
	LDA.b !RAM_SMW_Misc_ScratchRAM04
	CLC
	ADC.w #!Define_SMW_LunarMagicLevels_MainRow
	JSR.w SMW_LunarMagicLevels_Stage
	SEP.b #$20				; A->8
	LDA.l !RAM_SMW_LunarMagicLevels_Arrival+$02	;\ The main entrance, on the
	AND.b #!Define_SMW_LunarMagicLevels_Screen^$FF	;| midway screen
	ORA.b !RAM_SMW_Misc_ScratchRAM06	;|
	STA.l !RAM_SMW_LunarMagicLevels_Arrival+$02	;/
.Staged:
	SEP.b #$30				; AXY->8
	LDA.b #$00				;\ The next load may be redirected
	STA.l !RAM_SMW_LunarMagicLevels_Redirected	;/ again
	LDA.l !RAM_SMW_LunarMagicLevels_Arrival+$03
	AND.b #!Define_SMW_LunarMagicLevels_Action
	STA.w !RAM_SMW_Misc_LevelHeaderEntranceSettings
	LDA.l !RAM_SMW_LunarMagicLevels_Arrival+$03
	BIT.b #!Define_SMW_LunarMagicLevels_Tile
	BNE.b .Tile
	LDA.l !RAM_SMW_LunarMagicLevels_Arrival+$02	;\ The stock method: xxx and yyyy
	LSR					;| index the stock load's shared
	LSR					;| positions
	LSR					;|
	LSR					;|
	LSR					;|
	TAX					;|
	LDA.l SMW_SpecifySublevelToLoad_EntranceXPosLo,x	;|
	STA.b !RAM_SMW_Player_XPosLo		;|
	LDA.l SMW_SpecifySublevelToLoad_EntranceXPosHi,x	;|
	STA.b !RAM_SMW_Player_XPosHi		;|
	LDA.l !RAM_SMW_LunarMagicLevels_Arrival+$01	;|
	AND.b #$0F				;|
	TAX					;|
	LDA.l SMW_SpecifySublevelToLoad_EntranceYPosLo,x	;|
	STA.b !RAM_SMW_Player_YPosLo		;|
	LDA.l SMW_SpecifySublevelToLoad_EntranceYPosHi,x	;|
	STA.b !RAM_SMW_Player_YPosHi		;/
	BRA.b .Positioned
.Tile:
	AND.b #!Define_SMW_LunarMagicLevels_HighX	;\ The column XXxxx times sixteen:
	LSR					;| XX's high bit is the pixel's
	LSR					;| ninth, its low bit the low
	LSR					;| byte's top
	LSR					;|
	LSR					;|
	STA.b !RAM_SMW_Player_XPosHi		;|
	LDA.b #$00				;|
	ROR					;|
	STA.b !RAM_SMW_Player_XPosLo		;|
	LDA.l !RAM_SMW_LunarMagicLevels_Arrival+$02	;|
	LSR					;|
	AND.b #$70				;|
	TSB.b !RAM_SMW_Player_XPosLo		;/
	LDA.l !RAM_SMW_LunarMagicLevels_Arrival+$01	;\ The row YYYYYYyyyy times
	ASL					;| sixteen
	ASL					;|
	ASL					;|
	ASL					;|
	STA.b !RAM_SMW_Player_YPosLo		;|
	LDA.l !RAM_SMW_LunarMagicLevels_Arrival+$04	;|
	AND.b #!Define_SMW_LunarMagicLevels_HighY	;|
	STA.b !RAM_SMW_Player_YPosHi		;/
.Positioned:
	LDA.l !RAM_SMW_LunarMagicLevels_Arrival+$02
	AND.b #!Define_SMW_LunarMagicLevels_Screen
	TAY					;> The screen, along the level's own axis
	LDA.b !RAM_SMW_Misc_LevelLayoutFlags
	LSR
	BCS.b .VerticalLevel
	STY.b !RAM_SMW_Player_XPosHi
	BRA.b .Camera
.VerticalLevel:
	STY.b !RAM_SMW_Player_YPosHi
	STY.b !RAM_SMW_Mirror_CurrentLayer1YPosHi
	LDA.w !RAM_SMW_Flag_Layer2VerticalScrollLevelSetting
	CMP.b #$03				;> The slow setting's background keeps to its first screen
	BEQ.b .Camera
	STY.b !RAM_SMW_Mirror_CurrentLayer2YPosHi
.Camera:
	LDA.l !RAM_SMW_LunarMagicLevels_Arrival+$05
	BMI.b .Scroll				;> R: placed from the player, once the settings are final
	LDA.l !RAM_SMW_LunarMagicLevels_Arrival+$01
	LSR					;\ ff, Layer 1's starting height
	LSR					;|
	LSR					;|
	LSR					;|
	AND.b #$03				;|
	TAX					;|
	LDA.l SMW_SpecifySublevelToLoad_Layer1InitialYPositions,x	;|
	STA.b !RAM_SMW_Mirror_CurrentLayer1YPosLo	;/
	LDA.l !RAM_SMW_LunarMagicLevels_Arrival+$01
	ASL					;\ bb, Layer 2's
	ROL					;|
	ROL					;|
	AND.b #$03				;|
	TAX					;|
	LDA.l SMW_SpecifySublevelToLoad_Layer2InitialYPositions,x	;|
	STA.b !RAM_SMW_Mirror_CurrentLayer2YPosLo	;/
.Scroll:
	REP.b #$10				; XY->16
	LDX.b !RAM_SMW_Misc_ScratchRAM04	;> The level
	LDA.l SMW_LunarMagicLevels_Scroll,x
	BPL.b .Paired				;> S clear: the header's pair stands
	AND.b #!Define_SMW_LunarMagicLevels_VerticalScroll
	STA.w !RAM_SMW_Flag_Layer2VerticalScrollLevelSetting
	LDA.l SMW_SpecifySublevelToLoad_SecondaryHeader1,x
	LSR					;\ The nibble whole, as the
	LSR					;| horizontal setting: the same
	LSR					;| bits the stock load indexed
	LSR					;/ its pair with
	STA.w !RAM_SMW_Flag_Layer2HorizontalScrollLevelSetting
	LDA.l SMW_LunarMagicLevels_Scroll,x
	AND.b #!Define_SMW_LunarMagicLevels_HorizontalHigh
	BEQ.b .Paired
	LDA.b #$10				;> H: the setting's fifth bit, over the nibble
	TSB.w !RAM_SMW_Flag_Layer2HorizontalScrollLevelSetting
.Paired:
	LDA.l !RAM_SMW_LunarMagicLevels_Arrival+$05
	BPL.b .Done				;> R clear: the fixed camera stands
	LDA.l SMW_LunarMagicLevels_Background,x
	PHA
	AND.b #!Define_SMW_LunarMagicLevels_BackgroundRows
	STA.b !RAM_SMW_Misc_ScratchRAM0B		;> ooooo
	PLA
	AND.b #!Define_SMW_LunarMagicLevels_BackgroundRelative
	STA.b !RAM_SMW_Misc_ScratchRAM0A		;> O, and F under it
	LDA.l !RAM_SMW_LunarMagicLevels_Arrival+$04
	AND.b #!Define_SMW_LunarMagicLevels_OffsetHigh
	TSB.b !RAM_SMW_Misc_ScratchRAM0A
	LDA.l !RAM_SMW_LunarMagicLevels_Arrival+$01
	LSR					;\ The offset's low four bits: the
	LSR					;| camera nibble, as the row
	LSR					;| stores it
	LSR					;/
	STA.b !RAM_SMW_Misc_ScratchRAM02
	JSR.w SMW_LunarMagicLevels_Relative
.Done:
	SEP.b #$30				; AXY->8, the displaced SEP
	LDA.w !RAM_SMW_Overworld_LevelNumberLo	;> The displaced read
	RTL

; The relative placement: the camera from the player, Layer 2 from its
; height or from Layer 1. Entered from the load stub with A 8-bit and XY
; 16-bit; the scroll settings are final, the player's position is, $02
; holds the offset's low four bits, $0A the level's O bit over the
; arrival's F, and $0B the level's ooooo. Leaves the widths as it found
; them and X gone: the stub sets its own after.
;
; The camera: the player's Y plus the five-bit offset times sixteen -- the
; nibble under F, the sign, so a row from -16 to +15 -- and never above the
; level's top.
; Riding Yoshi the camera sits eight pixels higher again in one case only:
; an offset of exactly seven rows up (F over a nibble of 9) in a level whose
; header vertical scroll is its second or third setting, and for the third
; not when the camera is already as far down as it goes. Lunar Magic's own
; rule, measured against its 3.63 save with every setting and offset.
;
; Layer 2, with O clear: a background of ooooo+1 rows starts fourteen rows
; above its own height -- that is, so that its bottom row meets the level's
; bottom when the camera is as far down as it goes -- and where the
; vertical setting moves the layer at all, the offset is what puts it there
; at that camera, and the layer's start follows from the camera's. With O
; set: ooooo as a signed row offset from the camera, $11-$1F counting back
; from $20 -- and $10 puts the layer at the level's top, not at the camera
; -- and the offset what keeps that.
SMW_LunarMagicLevels_Relative:
	SEP.b #$10				; XY->8
	REP.b #$20				; A->16
	LDA.b !RAM_SMW_Misc_LevelLayoutFlags	;\ A vertical level's furthest
	LSR					;| camera is the screen before
	BCS.b .Vertical				;| its last, in pixels -- the
	LDA.l !RAM_SMW_LevelDimensions_MaxCameraY	;| count the load just placed
	BRA.b .Bounded				;| in the byte above the
.Vertical:					;| horizontal one, so the word
	LDA.b !RAM_SMW_Camera_LastScreenHoriz	;| read there is the count times
	AND.w #$FF00				;| $100
	SEC					;|
	SBC.w #$0100				;/
.Bounded:
	STA.b !RAM_SMW_Misc_ScratchRAM04		;> As far down as the camera goes
	SEP.b #$20				; A->8
	STZ.b !RAM_SMW_Misc_ScratchRAM08		;> The Yoshi exception, if any
	LDA.w !RAM_SMW_Player_RidingYoshiFlag
	BEQ.b .NoYoshi
	LDY.b #$04
	LDA.b [!RAM_SMW_Pointer_Layer1DataLo],y	;> The header's vertical scroll
	AND.b #$30
	CMP.b #$30
	BEQ.b .NoYoshi
	STA.b !RAM_SMW_Misc_ScratchRAM08
.NoYoshi:
	LDA.b !RAM_SMW_Misc_ScratchRAM02		;\ ffbb, times sixteen
	ASL					;|
	ASL					;|
	ASL					;|
	ASL					;/
	STA.b !RAM_SMW_Misc_ScratchRAM0C
	STZ.b !RAM_SMW_Misc_ScratchRAM0D
	LDA.b !RAM_SMW_Misc_ScratchRAM0A
	BIT.b #!Define_SMW_LunarMagicLevels_OffsetHigh
	BEQ.b .Upward
	LDA.b #$FF				;> F: rows up
	STA.b !RAM_SMW_Misc_ScratchRAM0D
	LDA.b !RAM_SMW_Misc_ScratchRAM0C
	CMP.b #$90				;> Seven rows up keeps the exception
	BEQ.b .Kept
.Upward:
	STZ.b !RAM_SMW_Misc_ScratchRAM08
.Kept:
	REP.b #$20				; A->16
	LDA.b !RAM_SMW_Misc_ScratchRAM0C
	CLC
	ADC.b !RAM_SMW_Player_YPosLo
	BMI.b .Top
	STA.b !RAM_SMW_Misc_ScratchRAM0C
	LDA.b !RAM_SMW_Misc_ScratchRAM08
	AND.w #$00FF
	BEQ.b .Camera
	CMP.w #$0020
	BNE.b .Higher
	LDA.b !RAM_SMW_Misc_ScratchRAM0C
	CMP.b !RAM_SMW_Misc_ScratchRAM04
	BEQ.b .Camera
.Higher:
	LDA.b !RAM_SMW_Misc_ScratchRAM0C
	SEC
	SBC.w #$0008
	BPL.b .Placed
.Top:
	LDA.w #$0000
	BRA.b .Placed
.Camera:
	LDA.b !RAM_SMW_Misc_ScratchRAM0C
.Placed:
	STA.b !RAM_SMW_Mirror_CurrentLayer1YPosLo
	SEP.b #$20				; A->8
	LDA.b !RAM_SMW_Misc_ScratchRAM0A
	BMI.b .FromLayer1
	LDA.b !RAM_SMW_Misc_ScratchRAM0B
	AND.b #!Define_SMW_LunarMagicLevels_BackgroundRows
	REP.b #$20				; A->16
	AND.w #$00FF
	ASL					;\ Rows to pixels, less the rows
	ASL					;| between the camera's floor and
	ASL					;| the level's bottom, less one:
	ASL					;| fourteen on the stock level,
	CLC					;| and the level's own where
	ADC.l !RAM_SMW_LevelDimensions_MaxCameraY	;| Config/LevelDimensions.asm has
	SEC					;| given it a height
	SBC.b !RAM_SMW_LevelDimensions_Height	;|
	CLC					;|
	ADC.w #!Define_SMW_LunarMagicLevels_Row	;/
	STA.b !RAM_SMW_Mirror_CurrentLayer2YPosLo
	LDY.w !RAM_SMW_Flag_Layer2VerticalScrollLevelSetting
	BEQ.b .Return				;> None: the layer stays there
	LDA.b !RAM_SMW_Misc_ScratchRAM04		;> At the camera's furthest
	JSR.w SMW_LunarMagicLevels_ScaleAny
	EOR.w #$FFFF
	SEC
	ADC.b !RAM_SMW_Mirror_CurrentLayer2YPosLo
	STA.w !RAM_SMW_Camera_Layer2YPosRelativeToLayer1Lo
	LDA.b !RAM_SMW_Mirror_CurrentLayer1YPosLo
	JSR.w SMW_LunarMagicLevels_ScaleAny
	CLC
	ADC.w !RAM_SMW_Camera_Layer2YPosRelativeToLayer1Lo
	STA.b !RAM_SMW_Mirror_CurrentLayer2YPosLo
	BRA.b .Return
.FromLayer1:
	LDA.b !RAM_SMW_Misc_ScratchRAM0B
	REP.b #$20				; A->16
	AND.w #$00FF
	ASL					;\ ooooo to pixels, with the
	ASL					;| flags above shifting up out
	ASL					;| of the way
	ASL					;/
	BIT.w #$0100
	BEQ.b .Forward
	ORA.w #$FF00				;> The values above $10 count back
	CMP.w #$FF00
	BNE.b .Offset
	LDA.w #$0000				;> and $10 puts the layer at the level's top
	BRA.b .Absolute
.Forward:
	AND.w #$00F0
.Offset:
	CLC
	ADC.b !RAM_SMW_Mirror_CurrentLayer1YPosLo
.Absolute:
	STA.b !RAM_SMW_Mirror_CurrentLayer2YPosLo
	LDY.w !RAM_SMW_Flag_Layer2VerticalScrollLevelSetting
	LDA.b !RAM_SMW_Mirror_CurrentLayer1YPosLo
	JSR.w SMW_LunarMagicLevels_ScaleAny
	EOR.w #$FFFF
	SEC
	ADC.b !RAM_SMW_Mirror_CurrentLayer2YPosLo
	STA.w !RAM_SMW_Camera_Layer2YPosRelativeToLayer1Lo
.Return:
	SEP.b #$20				; A->8
	REP.b #$10				; XY->16, as found
	RTS

; A position in A scaled by any setting in Y: the eight ratios through
; the scaler below, and every other value as one to one -- which is what
; the tool's own table answers for them at this seam. A 16-bit, XY 8-bit.
SMW_LunarMagicLevels_ScaleAny:
	CPY.b #$00
	BEQ.b .Whole
	CPY.b #!Define_SMW_LunarMagicLevels_FirstUnusedScroll
	BCS.b .Whole
	JMP.w SMW_LunarMagicLevels_Scale
.Whole:
	RTS

; The RAM-initialisation hook in bank $00 lands here, in place of the read
; and compare that decide whether vertical scrolling opens: entered with
; AXY 8-bit and the data bank $00. The arrival's slippery and water flags
; go into the two the stock init would set from an entrance action. Then
; the displaced pair, whose flags the hook's branch reads. Y is the
; caller's -- the facing direction it stores after the hook -- so the flags
; go in through X.
SMW_LunarMagicLevels_EntranceFlags:
	LDA.l !RAM_SMW_LunarMagicLevels_Arrival+$03
	BPL.b .NotSlippery
	LDX.b #$80
	STX.b !RAM_SMW_Flag_IceLevel
.NotSlippery:
	LDA.l !RAM_SMW_LunarMagicLevels_Arrival+$05
	AND.b #!Define_SMW_LunarMagicLevels_Water
	BEQ.b .Displaced
	LDX.b #$01
	STX.b !RAM_SMW_Flag_UnderwaterLevel
.Displaced:
	REP.b #$20				; A->16
	LDA.l !RAM_SMW_LevelDimensions_MaxCameraY	;\ A level whose floor is not the.Displaced:
	REP.b #$20				; A->16
	LDA.l !RAM_SMW_LevelDimensions_MaxCameraY	;\ A level whose floor is not the
	CMP.w #$00C0				;| stock $C0 -- one with its own
	BEQ.b .Stock				;| height under Config/
	LDA.b !RAM_SMW_Mirror_CurrentLayer1YPosLo	;| LevelDimensions.asm -- compares
	CMP.l !RAM_SMW_LevelDimensions_MaxCameraY	;| the camera's whole Y with it
	SEP.b #$20				; A->8
	RTL					;/
.Stock:
	SEP.b #$20				; A->8
	LDA.b !RAM_SMW_Mirror_CurrentLayer1YPosLo	;\ The displaced pair, for the
	CMP.b #$C0				;/ branch under the hook
	RTL

; The load-time offset the bank $00 hook lands on, in place of the whole of
; the stock routine: entered by JML over its first two instructions, with
; A 8-bit and XY 8-bit as game mode $11 runs, the data bank $00. Layer 1's
; and Layer 2's starting positions are in their mirrors by now, the two
; settings are final, and the RAM initialisation has faced the player
; right. Three things are settled: which way the player faces and is shot
; out of a pipe, from the arrival's L; the self-scrolling settings'
; speed and accumulators, for both axes; and the vertical offset -- Layer
; 2's start less Layer 1's start scaled as the stock routine scales it,
; the whole distance for constant, half for medium and an eighth for every
; other setting, which the frame stub adds back to the camera scaled by
; the setting's own ratio every frame. That is the stock game's arithmetic
; and Lunar Magic's, which leaves this routine alone: the slow pair starts
; its background a little higher than it scrolls on every cartridge. A
; setting that never moves the layer leaves the offset alone, since
; nothing reads it; a self-scrolling one starts at the unscaled distance
; and moves it from there; and a relative entrance keeps the offset the
; load placed with the layer. The level's sprite spawn window is handed
; to the sprite walker on the way. What follows the stock routine's offset --
; the static camera region's start -- is handed back to it.
SMW_LunarMagicLevels_InitialOffset:
	LDA.b #!Define_SMW_LunarMagicLevels_ShootRight
	STA.b !RAM_SMW_LM_Misc_PipeShootDirection
	REP.b #$30				; AXY->16
	LDA.l !RAM_SMW_LevelNumberStash_LoadedLevel
	AND.w #$01FF
	TAX
	SEP.b #$20				; A->8
	LDA.l SMW_LunarMagicLevels_Spawn,x	;\ TT: which vertical spawn window the
	AND.b #!Define_SMW_LunarMagicLevels_SpawnWindow	;| level's sprites keep to under the
	STA.l !RAM_SMW_LevelDimensions_SpawnWindow	;/ list format (Config/LevelDimensions.asm)
	SEP.b #$10				; XY->8
	LDA.l !RAM_SMW_LunarMagicLevels_Arrival+$05
	STA.b !RAM_SMW_Misc_ScratchRAM0C		;> R and L, for the tests below
	BIT.b #!Define_SMW_LunarMagicLevels_FaceLeft
	BEQ.b .Facing
	STZ.b !RAM_SMW_Player_FacingDirection
	LDA.b #!Define_SMW_LunarMagicLevels_ShootLeft
	STA.b !RAM_SMW_LM_Misc_PipeShootDirection
.Facing:
	REP.b #$20				; A->16, the displaced REP.Facing:
	REP.b #$20				; A->16, the displaced REP
	LDX.w !RAM_SMW_Flag_Layer2HorizontalScrollLevelSetting
	JSR.w SMW_LunarMagicLevels_Speed
	STA.w !RAM_SMW_L2ScrollSpr_XSpeedLo
	STY.w !RAM_SMW_L2ScrollSpr_CurrentState
	STZ.w !RAM_SMW_L2ScrollSpr_SubXPosLo
	LDX.w !RAM_SMW_Flag_Layer2VerticalScrollLevelSetting
	JSR.w SMW_LunarMagicLevels_Speed
	STA.w !RAM_SMW_L2ScrollSpr_YSpeedLo
	STY.w !RAM_SMW_L2ScrollSpr_Timer
	LDY.b !RAM_SMW_Misc_ScratchRAM0C
	BMI.b .Done				;> R: the load placed the offset with the layer
	LDY.w !RAM_SMW_Flag_Layer2VerticalScrollLevelSetting
	BEQ.b .Done				;> None: nothing reads the offset
	LDA.b !RAM_SMW_Mirror_CurrentLayer1YPosLo
	CPY.b #!Define_SMW_LunarMagicLevels_FirstSelfScroll
	BCS.b .Scaled				;> Self-scrolling: the whole distance
	CPY.b #$02
	BCC.b .Scaled				;> Constant: the whole distance
	LSR					;> Medium: half
	CPY.b #$03
	BCC.b .Scaled
	LSR					;\ Every other setting an eighth, as
	LSR					;/ the stock routine has it
.Scaled:
	EOR.w #$FFFF				;\ Layer 2's start less that
	SEC					;|
	ADC.b !RAM_SMW_Mirror_CurrentLayer2YPosLo	;/
	STA.w !RAM_SMW_Camera_Layer2YPosRelativeToLayer1Lo
.Done:
	JML.l SMW_GameMode11_LoadSublevel_CODE_00A7B9

; A self-scrolling setting's speed, and the fraction it starts from: X is
; the setting, A 16-bit and XY 8-bit. Returns A the speed in 256ths of a
; pixel a frame -- zero for a setting that does not scroll by itself -- and
; Y the fraction byte the accumulator starts at: zero, or for a speed that
; scrolls back the speed's own low byte, so that the first whole pixel
; comes as many frames in either direction.
SMW_LunarMagicLevels_Speed:
	LDA.w #$0000
	TAY
	CPX.b #!Define_SMW_LunarMagicLevels_FirstSelfScroll
	BCC.b .Return
	CPX.b #!Define_SMW_LunarMagicLevels_FirstSelfScroll+!Define_SMW_LunarMagicLevels_SelfScrollSpeeds
	BCS.b .Return
	TXA
	SEC
	SBC.w #!Define_SMW_LunarMagicLevels_FirstSelfScroll
	ASL					;> Two bytes a speed
	TAX
	LDA.l .Speeds,x
	BPL.b .Return
	TAY					;> The low byte: Y is 8-bit
.Return:
	RTS

.Speeds:
	dw $0040,$0080,$0100,$0200,$0300,$0400
	dw $FFC0,$FF80,$FF00,$FE00,$FD00,$FC00

; The frame placement the bank $00 hook lands on, in place of the stock
; routine's Layer 2 half: entered by JML with A 16-bit and XY 8-bit, the
; data bank $00, Layer 1's new position in its mirror. Each axis in turn:
; a scaled setting places Layer 2 at Layer 1's position scaled, the
; vertical one plus the load's offset; a self-scrolling one steps its
; accumulator -- unless an interactive Layer 2 has the scroll-sprite pass
; do that, or the sprites are frozen, or a scroll sprite of the level's
; own holds the state -- and places the layer at Layer 1 plus what has
; accumulated. Then the stock routine measures the displacements.
SMW_LunarMagicLevels_ScrollLayer2:
	LDY.w !RAM_SMW_Flag_Layer2HorizontalScrollLevelSetting
	BEQ.b .Vertical				;> None: the layer stays put
	CPY.b #!Define_SMW_LunarMagicLevels_FirstSelfScroll
	BCS.b .SelfX
	CPY.b #!Define_SMW_LunarMagicLevels_FirstUnusedScroll
	BCS.b .Vertical
	LDA.b !RAM_SMW_Mirror_CurrentLayer1XPosLo
	JSR.w SMW_LunarMagicLevels_Scale
	STA.b !RAM_SMW_Mirror_CurrentLayer2XPosLo
	BRA.b .Vertical
.SelfX:
	JSR.w SMW_LunarMagicLevels_StepsHere
	BCC.b .PlaceX
	JSR.w SMW_LunarMagicLevels_StepX
.PlaceX:
	LDA.w !RAM_SMW_L2ScrollSpr_SubXPosLo
	CLC
	ADC.b !RAM_SMW_Mirror_CurrentLayer1XPosLo
	STA.b !RAM_SMW_Mirror_CurrentLayer2XPosLo
.Vertical:
	LDY.w !RAM_SMW_Flag_Layer2VerticalScrollLevelSetting
	BEQ.b .Done
	CPY.b #!Define_SMW_LunarMagicLevels_FirstSelfScroll
	BCS.b .SelfY
	CPY.b #!Define_SMW_LunarMagicLevels_FirstUnusedScroll
	BCS.b .Done
	LDA.b !RAM_SMW_Mirror_CurrentLayer1YPosLo
	JSR.w SMW_LunarMagicLevels_Scale
	BRA.b .PlaceY
.SelfY:
	JSR.w SMW_LunarMagicLevels_StepsHere
	BCC.b .Unscaled
	JSR.w SMW_LunarMagicLevels_StepY
.Unscaled:
	LDA.b !RAM_SMW_Mirror_CurrentLayer1YPosLo
.PlaceY:
	CLC
	ADC.w !RAM_SMW_Camera_Layer2YPosRelativeToLayer1Lo
	STA.b !RAM_SMW_Mirror_CurrentLayer2YPosLo
.Done:
	JML.l SMW_HandleStandardLevelCameraScroll_CODE_00F7C2

; Whether the frame placement steps a self-scrolling setting itself:
; carry set to step, clear to leave the accumulator as it is. Not while a
; scroll sprite of the level's own holds the state, not while the sprites
; are frozen, and not in a level whose Layer 2 is interactive and has no
; tide -- there the scroll-sprite pass steps it, so the layer's committed
; position moves too. XY 8-bit; A is not kept.
SMW_LunarMagicLevels_StepsHere:
	CLC
	LDX.w !RAM_SMW_L2ScrollSpr_SpriteID
	BNE.b .Return
	LDX.w !RAM_SMW_Flag_SpritesLocked
	BNE.b .Return
	LDX.b !RAM_SMW_Misc_LevelLayoutFlags
	BPL.b .Steps				;> Layer 2 is a background: step here
	LDX.w !RAM_SMW_Flag_Layer3TideLevel
	BEQ.b .Return
.Steps:
	SEC
.Return:
	RTS

; The scroll-sprite pass the bank $05 hook lands on, in place of the two
; instructions that mark the pass as Layer 2's: entered by JML with AXY
; 8-bit and the data bank $05. A scroll sprite of the level's own takes
; the stock pass. Otherwise a self-scrolling setting in a level whose
; Layer 2 is interactive -- and has no tide, whose pass is Layer 3's --
; steps here while the sprites run and the level is not ending, moving the
; layer's committed position by the same pixels, as a scroll sprite moves
; it; and Layer 2 takes Layer 1's shake for the frame, as the stock scroll
; sprites give it. A level with neither axis self-scrolling has nothing to
; do, which is what the stock pass would have found.
SMW_LunarMagicLevels_AutoScroll:
	LDA.b #$04				;\ The displaced pair: this
	STA.w !RAM_SMW_ScrollSpr_LayerIndex	;/ pass is Layer 2's
	LDA.w !RAM_SMW_L2ScrollSpr_SpriteID
	BNE.b .Sprite
	LDA.w !RAM_SMW_Flag_Layer2HorizontalScrollLevelSetting
	CMP.b #!Define_SMW_LunarMagicLevels_FirstSelfScroll
	BCS.b .Self
	LDA.w !RAM_SMW_Flag_Layer2VerticalScrollLevelSetting
	CMP.b #!Define_SMW_LunarMagicLevels_FirstSelfScroll
	BCC.b .Return
.Self:
	LDA.b !RAM_SMW_Misc_LevelLayoutFlags
	BPL.b .Return				;> A background: the frame placement steps it
	LDA.w !RAM_SMW_Flag_Layer3TideLevel
	ORA.w !RAM_SMW_Flag_SpritesLocked
	ORA.w !RAM_SMW_Timer_EndLevel
	BNE.b .Return
	REP.b #$20				; A->16
	LDA.w !RAM_SMW_Flag_Layer2HorizontalScrollLevelSetting
	AND.w #$00FF
	CMP.w #!Define_SMW_LunarMagicLevels_FirstSelfScroll
	BCC.b .Y
	JSR.w SMW_LunarMagicLevels_StepX
	CLC
	ADC.w !RAM_SMW_Misc_Layer2XPosLo
	STA.w !RAM_SMW_Misc_Layer2XPosLo
.Y:
	LDA.w !RAM_SMW_Flag_Layer2VerticalScrollLevelSetting
	AND.w #$00FF
	CMP.w #!Define_SMW_LunarMagicLevels_FirstSelfScroll
	BCC.b .Shake
	JSR.w SMW_LunarMagicLevels_StepY
	CLC
	ADC.w !RAM_SMW_Misc_Layer2YPosLo
	STA.w !RAM_SMW_Misc_Layer2YPosLo
.Shake:
	LDA.b !RAM_SMW_Mirror_CurrentLayer2YPosLo
	CLC
	ADC.w !RAM_SMW_ShakingLayer1DispYLo
	STA.b !RAM_SMW_Mirror_CurrentLayer2YPosLo
	SEP.b #$20				; A->8
.Return:
	JML.l SMW_ProcessScrollSprites_Return
.Sprite:
	JML.l SMW_ProcessScrollSprites_Layer2_Continue

; One frame of a self-scrolling axis: the speed into the fraction byte,
; the whole pixels that carried out added to what has accumulated, and
; returned in A. A 16-bit and XY 8-bit, so the fraction is one byte both
; ways and the carry is what the word's high byte holds, sign and all.
; Horizontal accumulates in the scroll sprites' sub-position; vertical in
; the load's offset, which the frame placement adds to Layer 1 either way.
SMW_LunarMagicLevels_StepX:
	LDX.w !RAM_SMW_L2ScrollSpr_CurrentState
	TXA
	CLC
	ADC.w !RAM_SMW_L2ScrollSpr_XSpeedLo
	TAX
	STX.w !RAM_SMW_L2ScrollSpr_CurrentState
	JSR.w SMW_LunarMagicLevels_WholePixels
	STA.b !RAM_SMW_Misc_ScratchRAM0C
	CLC
	ADC.w !RAM_SMW_L2ScrollSpr_SubXPosLo
	STA.w !RAM_SMW_L2ScrollSpr_SubXPosLo
	LDA.b !RAM_SMW_Misc_ScratchRAM0C
	RTS

SMW_LunarMagicLevels_StepY:
	LDX.w !RAM_SMW_L2ScrollSpr_Timer
	TXA
	CLC
	ADC.w !RAM_SMW_L2ScrollSpr_YSpeedLo
	TAX
	STX.w !RAM_SMW_L2ScrollSpr_Timer
	JSR.w SMW_LunarMagicLevels_WholePixels
	STA.b !RAM_SMW_Misc_ScratchRAM0C
	CLC
	ADC.w !RAM_SMW_Camera_Layer2YPosRelativeToLayer1Lo
	STA.w !RAM_SMW_Camera_Layer2YPosRelativeToLayer1Lo
	LDA.b !RAM_SMW_Misc_ScratchRAM0C
	RTS

; The high byte of the sum in A as a signed word: the pixels that carried
; out of the fraction this frame.
SMW_LunarMagicLevels_WholePixels:
	AND.w #$FF00
	BPL.b .Forward
	ORA.w #$00FF
.Forward:
	XBA
	RTS

; A position in A scaled by the setting in Y, one of $01-$08: a shift for
; seven of them, six fifths for the eighth. A 16-bit, XY 8-bit; X is kept,
; and the scratch words at $06 and $0C are the only things touched.
SMW_LunarMagicLevels_Scale:
	CPY.b #!Define_SMW_LunarMagicLevels_FastScroll
	BEQ.b .Fast
	STA.b !RAM_SMW_Misc_ScratchRAM0C
	PHX
	TYX
	SEP.b #$20				; A->8
	LDA.l .Shifts,x
	TAX
	REP.b #$20				; A->16
	LDA.b !RAM_SMW_Misc_ScratchRAM0C
.Shift:
	DEX
	BMI.b .Shifted
	LSR
	BRA.b .Shift
.Shifted:
	PLX
	RTS

; How many places each setting shifts: none for constant, then medium,
; slow, medium 2, medium 3, medium 4 and slow 2 in the order the settings
; are numbered. The first entry is none's and is never reached.
.Shifts:
	db $00,$00,$01,$05,$02,$03,$04,$06

; Six fifths: the position plus a fifth of it, the fifth by shift and
; subtract over the sixteen bits. Not the divider: under SA-1 Pack the load
; reaches this on the S-CPU and the frame on the SA-1, and neither CPU has
; the other's, where a loop any 65816 runs alike costs a few hundred cycles
; a frame. The dividend shifts out of the scratch word as the quotient
; shifts in behind it.
.Fast:
	STA.b !RAM_SMW_Misc_ScratchRAM0C	;> The position, added back at the end
	STA.b !RAM_SMW_Misc_ScratchRAM06	;> The dividend, then the quotient
	PHX
	LDX.b #$10
	LDA.w #$0000				;> The remainder
.Bit:
	ASL.b !RAM_SMW_Misc_ScratchRAM06	;> The next dividend bit, into the carry
	ROL					;> and into the remainder
	CMP.w #$0005
	BCC.b .Under
	SBC.w #$0005
	INC.b !RAM_SMW_Misc_ScratchRAM06	;> A quotient bit, in the slot the shift opened
.Under:
	DEX
	BNE.b .Bit
	PLX
	LDA.b !RAM_SMW_Misc_ScratchRAM06	;> The quotient
	CLC
	ADC.b !RAM_SMW_Misc_ScratchRAM0C
	RTS

; Entered by JML from the head of the background's column builder in bank
; $05 (SMW_BufferScrollingTiles_Layer2_Background) on a cartridge with
; neither the custom tiles nor the level dimensions, in place of its PHP,
; SEP and screen read, with AXY 8-bit: the stock background's column, its
; five rows past the twenty-seven the blank tile, which the scroll settings
; can bring on screen, sent whole (Config/BackgroundRows.asm).
SMW_LunarMagicLevels_BackgroundColumn:
	PHP
	%SMW_BackgroundRows_StockColumn()

	assert pc() == SMW_LunarMagicLevels_Scroll+!Define_SMW_Block_LunarMagicLevels, "The Lunar Magic tables' block is not the size Config/PackedRuns.asm states. The palettes behind it are read past the same figure, so pin the new figure in Define_SMW_Block_LunarMagicLevels."
endif
endmacro
