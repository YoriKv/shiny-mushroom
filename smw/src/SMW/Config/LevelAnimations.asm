includeonce

;#############################################################################################################
;# Level animations: a level's own animated tiles and colours.
;#
;# The stock game animates three blocks of four tiles a frame out of
;# AnimatedTiles and flashes colour $64; nothing a level owns. Setting
;# !Define_SMW_LevelAnimations to !TRUE gives every level a table of up to
;# 32 slots of its own, and the cartridge one global table run in every
;# level before it. A slot is a type -- tiles uploaded to VRAM, one row or
;# two, colours to CGRAM, colours to both palette mirrors, the background
;# colour, a run of colours rotated -- a trigger, a frame count and a
;# destination, and its frames. The semantics are the ones a Lunar Magic
;# cartridge runs, slot for slot:
;#
;# - Slot n runs on the frames whose counter $14 is n modulo 8 and steps one
;#   frame a run, so at most four global and four level slots run in a
;#   frame. The global table's run first, the level's after, and the VBlank
;#   uploads the global entries first, so a level slot wins on the same
;#   tiles.
;# - Nothing animates while $14 is frozen (the player dying, growing, a
;#   message): the frame routine sees the counter it last ran on, empties
;#   the queue and the game's three uploads, and returns.
;# - The load's eight passes of SMW_InitializeLevelTileAnimations run the
;#   frame routine and the upload once for each slot group with the screen
;#   off, so every running slot shows its first frame before the level's
;#   first visible frame.
;# - A lag frame loses nothing: the VBlank skips its upload block while the
;#   game loop has not finished, and the queue the late loop built goes up
;#   at the next one.
;#
;# Frames are uploaded straight from ROM. The editor's build resolves every
;# frame to a file and an offset in it, packs the bytes the frames touch
;# into the level animations' own banks (Config/LevelAnimationsBank.asm)
;# with every table compiled beside them, and writes the index this block
;# leads with: a row of three bytes per level -- the table's address in its
;# bank and the bank's number counted from the run's first bank -- the
;# global table's row, and the settings byte of every level. Nothing reads
;# a RAM buffer the load filled, so no table depends on where a load left
;# a file.
;#
;# A compiled table, in one bank, every address sixteen bits in that bank:
;#
;#   +0  db 2*SS           one more than the highest slot in use, doubled
;#   +1  dw kept, initial  the custom bits: custom = custom & kept | initial
;#   +5  db n, then n pairs of (manual trigger, frame byte) the load sets
;#   +6+2n  dw slot[SS]    each slot's address, 0 for a slot not in use
;#
;# and a slot: db type -- its top bit set for tiles into BG2 or BG3, which
;# run only while a compact level is up -- db trigger, db frame count less
;# one, dw destination,
;# then its frames -- three bytes each (address, bank counted from the
;# run's first) for tiles and for a run of colours, address 0 for a frame
;# that uploads nothing; two each, the value itself, for one colour and the
;# background colour; none for a rotation. A trigger that picks between two
;# runs carries both, the second after the first.
;#
;# The settings byte, PTLG----: P the flashing colour $64 not written, T
;# the game's own tile animations not run, L the level's table not run, G
;# the global table not run.
;#
;# The engine's RAM is Lunar Magic's, in work RAM bank $7F on both bases:
;# the queue at $7FC0C0, the counters at $7FC080, the manual trigger
;# frames at $7FC070, the one-shot bits at $7FC0F8 and the custom bits at
;# $7FC0FC, so code a hack sets its triggers with runs unchanged. The reset
;# zeroes the queue and every trigger byte; a level's load sets the
;# counters, clears the one-shot bits and applies the global table's
;# header then the level's, and leaves the manual frames and custom bits
;# otherwise as they were.
;#
;# Six same-size hooks, at the spots Lunar Magic marks for its own engine,
;# every one reached on the S-CPU under SA-1 Pack:
;#
;# - SMW_BeginLoadingLevelData (Banks/Bank05.asm): the SEP and the STZ
;#   become a JSL to SMW_LevelAnimations_Load and a NOP; the stub ends by
;#   doing the two.
;# - SMW_GameMode14_InLevel, SMW_GameMode1D_LoadYoshisHouse and
;#   SMW_InitializeLevelTileAnimations (Banks/Bank00.asm): each JSL to the
;#   game's tile animations is a JSL to SMW_LevelAnimations_Frame, which
;#   calls them itself unless the level's T bit is set.
;# - SMW_UploadLevelAnimations (Banks/Bank00.asm): its first three
;#   instructions are a JSL to SMW_LevelAnimations_Upload, an RTS and two
;#   NOPs never reached; the stub does the game's three uploads, the queue
;#   and the flashing colour.
;# - SMW_InitializeFirst8KBOfRAM (Banks/Bank00.asm): the REP and the LDX
;#   become a JSL to SMW_LevelAnimations_Reset and a NOP.
;#
;# The index and the stubs are one block in the run the growable features
;# share (Config/ReservedBank.asm), behind the custom tiles and ahead of
;# the text. The define needs a cartridge assembled at 1 MB or larger, and
;# the level number stash, which the level bank lays down.
;#############################################################################################################

; Off unless a build asks for it, guarded so --define wins:
; --define Define_SMW_LevelAnimations=1 turns the animations on.
if defined("Define_SMW_LevelAnimations") == 0
	!Define_SMW_LevelAnimations = !FALSE
endif

; The index: a row of three bytes per level, the global table's row, then a
; settings byte per level.
!Define_SMW_LevelAnimations_Levels		#= $0200
!Define_SMW_LevelAnimations_RowBytes		#= $03
!Define_SMW_LevelAnimations_GlobalRow		#= !Define_SMW_LevelAnimations_Levels*!Define_SMW_LevelAnimations_RowBytes
!Define_SMW_LevelAnimations_SettingsRow		#= !Define_SMW_LevelAnimations_GlobalRow+!Define_SMW_LevelAnimations_RowBytes
!Define_SMW_LevelAnimations_IndexBytes		#= !Define_SMW_LevelAnimations_SettingsRow+!Define_SMW_LevelAnimations_Levels

; The settings byte's bits, and the two the load adds for a table missing.
!Define_SMW_LevelAnimations_NoStockPalette	= $80
!Define_SMW_LevelAnimations_NoStockTiles	= $40
!Define_SMW_LevelAnimations_NoLevel		= $20
!Define_SMW_LevelAnimations_NoGlobal		= $10
!Define_SMW_LevelAnimations_SettingsMask	= $F0

; The slot types and triggers the engine has code for: types $01-$12 tiles,
; $13 colours, $14-$15 mirrored colours, $16-$17 the background colour,
; $18-$1B rotations; triggers $00 always, $01-$08 the game's conditions,
; $10-$1F manual, $20-$2F custom, $30-$4F one-shot. Triggers $09-$0F are
; refused by the build and do nothing here.
!Define_SMW_LevelAnimations_FirstColourType	= $13
!Define_SMW_LevelAnimations_FirstMirrorType	= $14
!Define_SMW_LevelAnimations_FirstBackgroundType	= $16
!Define_SMW_LevelAnimations_FirstRotationType	= $18
!Define_SMW_LevelAnimations_Types		= $1C
!Define_SMW_LevelAnimations_Triggers		= $50

; The queue: eight entries of seven bytes, level slots' 0-3 and the global
; table's 4-7.
!Define_SMW_LevelAnimations_QueueEntryBytes	= $07
!Define_SMW_LevelAnimations_GlobalEntries	= $04*!Define_SMW_LevelAnimations_QueueEntryBytes

; The frame routine's own data bank: the engine's RAM.
!Define_SMW_LevelAnimations_RAMBank		= !RAM_SMW_LevelAnimations_Queue>>16

;#############################################################################################################
;# Where it goes: the index, then the stubs, as one occupant of the reserved
;# run behind the custom tiles and ahead of the text.
;#############################################################################################################

; Place the block. Called from %SMW_PlaceReservedRun at whatever position the
; occupants ahead left.
macro SMW_PlaceLevelAnimations()
if !Define_SMW_LevelAnimations == !TRUE
SMW_LevelAnimations_Start:

; The index the editor's build derives (animations/index.bin): $200 rows of
; three bytes, the global table's row, $200 settings bytes.
SMW_LevelAnimations_Levels:
	incbin "animations/index.bin":0..!Define_SMW_LevelAnimations_GlobalRow
SMW_LevelAnimations_Global:
	incbin "animations/index.bin":!Define_SMW_LevelAnimations_GlobalRow..!Define_SMW_LevelAnimations_SettingsRow
SMW_LevelAnimations_Settings:
	incbin "animations/index.bin":!Define_SMW_LevelAnimations_SettingsRow..!Define_SMW_LevelAnimations_IndexBytes
	assert pc() == SMW_LevelAnimations_Levels+!Define_SMW_LevelAnimations_IndexBytes, "The level animations' index is not a row of three bytes per level, the global row and a settings byte per level."

; Bytes per row of each tile type, $01-$12; the two-row types $10-$12 upload
; two of them.
SMW_LevelAnimations_RowBytes:
	dw $0000,$0020,$0040,$0060,$0080,$00A0,$00C0,$00E0,$0100
	dw $0180,$0200,$0280,$0300,$0380,$0400,$0010,$0020,$0040,$0080

; A bit by its number.
SMW_LevelAnimations_Bits:
	db $01,$02,$04,$08,$10,$20,$40,$80

;#############################################################################################################
;# The load.
;#############################################################################################################

; Entered from SMW_BeginLoadingLevelData in place of its SEP and STZ, with
; the stashed level number the one being loaded. The counters go to $FF,
; the one-shot bits and the queue are cleared, the game's three uploads are
; emptied, and the level's settings byte is read; then the global table's
; header is applied and the level's, each table's list and slot count
; noted -- or the settings byte's G or L bit set where there is none. Ends
; with the two instructions it stands in for.
SMW_LevelAnimations_Load:
	PHB
	SEP.b #$30				; AXY->8
	LDA.b #!Define_SMW_LevelAnimations_RAMBank
	PHA
	PLB
	REP.b #$30				; AXY->16
	LDA.w #$FFFF
	LDX.w #$003E
-:
	STA.w !RAM_SMW_LevelAnimations_LevelCounters&$FFFF,x
	DEX
	DEX
	BPL.b -
	STA.w !RAM_SMW_LevelAnimations_Last&$FFFF
	SEP.b #$20				; A->8
	STA.w !RAM_SMW_LevelAnimations_Runs&$FFFF
	REP.b #$20				; A->16
	STZ.w !RAM_SMW_LevelAnimations_OneShot&$FFFF
	STZ.w (!RAM_SMW_LevelAnimations_OneShot&$FFFF)+$02
	JSR.w SMW_LevelAnimations_ClearQueue
	LDA.w #$0000
	STA.l !RAM_SMW_Graphics_TileAnimationVRAMAddress1Lo
	STA.l !RAM_SMW_Graphics_TileAnimationVRAMAddress2Lo
	STA.l !RAM_SMW_Graphics_TileAnimationVRAMAddress3Lo
	LDA.l !RAM_SMW_LevelNumberStash_LoadedLevel
	AND.w #$01FF
	TAX
	STA.b !RAM_SMW_Misc_ScratchRAM0E
	SEP.b #$20				; A->8
	LDA.l SMW_LevelAnimations_Settings,x
	AND.b #!Define_SMW_LevelAnimations_SettingsMask
	STA.w !RAM_SMW_LevelAnimations_Settings&$FFFF
	REP.b #$20				; A->16
	; The global table first, then the level's.
	LDX.w #!Define_SMW_LevelAnimations_GlobalRow
	LDY.w #!RAM_SMW_LevelAnimations_GlobalSlots&$FFFF
	STY.b !RAM_SMW_Misc_ScratchRAM0A
	LDY.w #!RAM_SMW_LevelAnimations_GlobalTable&$FFFF
	LDA.w #!Define_SMW_LevelAnimations_NoGlobal
	JSR.w SMW_LevelAnimations_Header
	LDA.b !RAM_SMW_Misc_ScratchRAM0E	;\ The level's row: its number times three.
	ASL					;|
	ADC.b !RAM_SMW_Misc_ScratchRAM0E	;|
	TAX					;/
	LDY.w #!RAM_SMW_LevelAnimations_LevelSlots&$FFFF
	STY.b !RAM_SMW_Misc_ScratchRAM0A
	LDY.w #!RAM_SMW_LevelAnimations_LevelTable&$FFFF
	LDA.w #!Define_SMW_LevelAnimations_NoLevel
	JSR.w SMW_LevelAnimations_Header
	PLB
	SEP.b #$30				; AXY->8
	STZ.w !RAM_SMW_Misc_CurrentLayerBeingProcessedLo
	RTL

; One table's header: X its row in the index, Y where its list's long
; address goes in the engine's RAM, $0A where its slot count, doubled,
; goes, and A the settings bit that says it is missing. AXY 16-bit, the
; data bank on the engine's RAM.
SMW_LevelAnimations_Header:
	STA.b !RAM_SMW_Misc_ScratchRAM0C
	STY.b !RAM_SMW_Misc_ScratchRAM06
	LDA.l SMW_LevelAnimations_Levels,x
	BNE.b +
	LDX.b !RAM_SMW_Misc_ScratchRAM0A	;\ No table: a slot count of zero, and
	STA.w $0000,x				;| the bit set.
	SEP.b #$20				;|
	LDA.b !RAM_SMW_Misc_ScratchRAM0C	;|
	TSB.w !RAM_SMW_LevelAnimations_Settings&$FFFF
	REP.b #$20				;|
	RTS					;/
+:
	STA.b !RAM_SMW_Misc_ScratchRAM00
	SEP.b #$20				; A->8
	LDA.l SMW_LevelAnimations_Levels+$02,x
	CLC
	ADC.b #!Define_SMW_LevelAnimationsBank
	STA.b !RAM_SMW_Misc_ScratchRAM02
	REP.b #$20				; A->16
	LDA.b [!RAM_SMW_Misc_ScratchRAM00]	;\ The slot count, doubled.
	AND.w #$00FF				;|
	LDX.b !RAM_SMW_Misc_ScratchRAM0A	;|
	STA.w $0000,x				;/
	LDY.w #$0001				;\ The custom bits.
	LDA.b [!RAM_SMW_Misc_ScratchRAM00],y	;|
	AND.w !RAM_SMW_LevelAnimations_Custom&$FFFF
	LDY.w #$0003				;|
	ORA.b [!RAM_SMW_Misc_ScratchRAM00],y	;|
	STA.w !RAM_SMW_LevelAnimations_Custom&$FFFF
	LDY.w #$0005				;/
	LDA.b [!RAM_SMW_Misc_ScratchRAM00],y	;\ The manual frames the table sets.
	AND.w #$00FF				;|
	STA.b !RAM_SMW_Misc_ScratchRAM04	;|
	INY					;|
--:						;|
	LDA.b !RAM_SMW_Misc_ScratchRAM04	;|
	BEQ.b ++				;|
	DEC.b !RAM_SMW_Misc_ScratchRAM04	;|
	LDA.b [!RAM_SMW_Misc_ScratchRAM00],y	;|
	AND.w #$000F				;|
	TAX					;|
	INY					;|
	SEP.b #$20				;|
	LDA.b [!RAM_SMW_Misc_ScratchRAM00],y	;|
	STA.w !RAM_SMW_LevelAnimations_Manual&$FFFF,x
	REP.b #$20				;|
	INY					;|
	BRA.b --				;/
++:
	TYA					;\ The list, behind the pairs, in the
	CLC					;| table's bank.
	ADC.b !RAM_SMW_Misc_ScratchRAM00	;|
	LDX.b !RAM_SMW_Misc_ScratchRAM06	;|
	STA.w $0000,x				;|
	SEP.b #$20				;|
	LDA.b !RAM_SMW_Misc_ScratchRAM02	;|
	STA.w $0002,x				;|
	REP.b #$20				;/
	RTS

; The eight queue entries' sizes cleared. A 16-bit, the data bank on the
; engine's RAM.
SMW_LevelAnimations_ClearQueue:
	!SMW_LevelAnimationsEntry #= 0
	while !SMW_LevelAnimationsEntry < 8
		STZ.w (!RAM_SMW_LevelAnimations_Queue&$FFFF)+(!SMW_LevelAnimationsEntry*!Define_SMW_LevelAnimations_QueueEntryBytes)
		!SMW_LevelAnimationsEntry #= !SMW_LevelAnimationsEntry+1
	endwhile
	RTS

;#############################################################################################################
;# The reset.
;#############################################################################################################

; Entered from SMW_InitializeFirst8KBOfRAM in place of its REP and LDX: the
; queue, the manual frames, the custom bits and the one-shot bits zeroed,
; so the first VBlank uploads nothing and no trigger starts as whatever
; the console powered on with. Ends with the two instructions it stands in
; for.
SMW_LevelAnimations_Reset:
	REP.b #$30				; AXY->16
	LDA.w #$0000
	LDX.w #$000E
-:
	STA.l !RAM_SMW_LevelAnimations_Manual,x
	DEX
	DEX
	BPL.b -
	STA.l !RAM_SMW_LevelAnimations_Custom
	STA.l !RAM_SMW_LevelAnimations_OneShot
	STA.l !RAM_SMW_LevelAnimations_OneShot+$02
	STA.l !RAM_SMW_LevelAnimations_Settings
	!SMW_LevelAnimationsEntry #= 0
	while !SMW_LevelAnimationsEntry < 8
		STA.l !RAM_SMW_LevelAnimations_Queue+(!SMW_LevelAnimationsEntry*!Define_SMW_LevelAnimations_QueueEntryBytes)
		!SMW_LevelAnimationsEntry #= !SMW_LevelAnimationsEntry+1
	endwhile
	LDX.w #$1FFE
	RTL

;#############################################################################################################
;# The frame.
;#############################################################################################################

; Entered from the three calls of the game's tile animations, with the
; frame counter $14 at the frame being run. A frozen counter empties the
; queue and the game's three uploads; otherwise the game's own animations
; run unless T, then the global table's slots of this frame's group and the
; level's, each into its queue entry. Returns AXY 8-bit, as Lunar Magic's
; does.
;
; Scratch, in direct page: $00-$02 the table's slot list, $03-$05 the slot,
; $06-$0F within a slot; and the engine's own scratch at $7FC020.
SMW_LevelAnimations_Frame:
	PHB
	SEP.b #$30				; AXY->8
	LDA.b #!Define_SMW_LevelAnimations_RAMBank
	PHA
	PLB
	LDA.b !RAM_SMW_Counter_LocalFrames
	CMP.w !RAM_SMW_LevelAnimations_Last&$FFFF
	BNE.b .Run
	REP.b #$20				; A->16
	JSR.w SMW_LevelAnimations_ClearQueue
	LDA.w #$0000
	STA.l !RAM_SMW_Graphics_TileAnimationVRAMAddress1Lo
	STA.l !RAM_SMW_Graphics_TileAnimationVRAMAddress2Lo
	STA.l !RAM_SMW_Graphics_TileAnimationVRAMAddress3Lo
	BRA.b .Done

.Run:
	STA.w !RAM_SMW_LevelAnimations_Last&$FFFF
	LDA.w !RAM_SMW_LevelAnimations_Settings&$FFFF
	AND.b #!Define_SMW_LevelAnimations_NoStockTiles
	BNE.b +
	JSL.l SMW_LevelTileAnimations_Main
+:
	SEP.b #$30				; AXY->8
	LDA.w !RAM_SMW_LevelAnimations_Settings&$FFFF
	AND.b #!Define_SMW_LevelAnimations_NoLevel|!Define_SMW_LevelAnimations_NoGlobal
	CMP.b #!Define_SMW_LevelAnimations_NoLevel|!Define_SMW_LevelAnimations_NoGlobal
	BEQ.b .Done
	INC.w !RAM_SMW_LevelAnimations_Runs&$FFFF
	REP.b #$30				; AXY->16
	JSR.w SMW_LevelAnimations_ClearQueue
	LDA.w !RAM_SMW_LevelAnimations_Settings&$FFFF
	AND.w #!Define_SMW_LevelAnimations_NoGlobal
	BNE.b +
	LDA.w #!RAM_SMW_LevelAnimations_GlobalCounters&$FFFF
	STA.w !RAM_SMW_LevelAnimations_CounterBase&$FFFF
	LDA.w #!Define_SMW_LevelAnimations_GlobalEntries
	STA.w !RAM_SMW_LevelAnimations_EntryBase&$FFFF
	LDX.w #!RAM_SMW_LevelAnimations_GlobalTable&$FFFF
	LDY.w #!RAM_SMW_LevelAnimations_GlobalSlots&$FFFF
	JSR.w SMW_LevelAnimations_Group
+:
	LDA.w !RAM_SMW_LevelAnimations_Settings&$FFFF
	AND.w #!Define_SMW_LevelAnimations_NoLevel
	BNE.b .Done
	LDA.w #!RAM_SMW_LevelAnimations_LevelCounters&$FFFF
	STA.w !RAM_SMW_LevelAnimations_CounterBase&$FFFF
	STZ.w !RAM_SMW_LevelAnimations_EntryBase&$FFFF
	LDX.w #!RAM_SMW_LevelAnimations_LevelTable&$FFFF
	LDY.w #!RAM_SMW_LevelAnimations_LevelSlots&$FFFF
	JSR.w SMW_LevelAnimations_Group
.Done:
	SEP.b #$30				; AXY->8
	PLB
	RTL

; One table's slots of this frame's group: X where the table's list is in
; the engine's RAM and Y its slot count, the counter and queue entry bases
; already set. AXY 16-bit.
SMW_LevelAnimations_Group:
	LDA.w $0000,y
	STA.w !RAM_SMW_LevelAnimations_Slots&$FFFF
	LDA.w $0000,x
	STA.b !RAM_SMW_Misc_ScratchRAM00
	LDA.w $0001,x
	STA.b !RAM_SMW_Misc_ScratchRAM01
	STA.b !RAM_SMW_Misc_ScratchRAM04	; the slot's bank, beside its address
	LDA.b !RAM_SMW_Counter_LocalFrames
	AND.w #$0007
	ASL
	TAY
.Loop:
	CPY.w !RAM_SMW_LevelAnimations_Slots&$FFFF
	BCS.b .Return
	LDA.b [!RAM_SMW_Misc_ScratchRAM00],y
	BEQ.b .Next
	STA.b !RAM_SMW_Misc_ScratchRAM03
	PHY
	TYA					;\ The slot's number, its counter and
	LSR					;| its queue entry: the group's
	PHA					;| own, seven bytes an entry.
	CLC					;|
	ADC.w !RAM_SMW_LevelAnimations_CounterBase&$FFFF
	TAX					;|
	PLA					;|
	LSR					;|
	LSR					;|
	LSR					;|
	STA.b !RAM_SMW_Misc_ScratchRAM0C	;|
	ASL					;|
	ASL					;|
	ASL					;|
	SEC					;|
	SBC.b !RAM_SMW_Misc_ScratchRAM0C	;|
	CLC					;|
	ADC.w !RAM_SMW_LevelAnimations_EntryBase&$FFFF
	STA.w !RAM_SMW_LevelAnimations_Entry&$FFFF
	JSR.w SMW_LevelAnimations_Slot		;/
	REP.b #$30				; AXY->16
	PLY
.Next:
	TYA
	CLC
	ADC.w #$0010
	TAY
	BRA.b .Loop
.Return:
	RTS

; One slot on its frame: [$03] the slot, X its counter, the entry its queue
; entry. The trigger decides whether the slot shows a frame, which of its
; two runs, or nothing; then the type does it. Entered AXY 16-bit; returns
; any width.
SMW_LevelAnimations_Slot:
	SEP.b #$20				; A->8
	LDA.b [!RAM_SMW_Misc_ScratchRAM03]
	BEQ.b .Nothing
	BPL.b +					;\ The top bit: BG2 or BG3 tiles, which only a
if !Define_SMW_LevelGraphics == !TRUE		;| compact level has -- elsewhere that VRAM is
	JSL.l SMW_LevelGraphics_IsCompact	;| Layer 1's tilemap -- so nothing in any
else						;| other.
	CLC					;|
	NOP #3					;|
endif						;|
	BCC.b .Nothing				;|
	LDA.b [!RAM_SMW_Misc_ScratchRAM03]	;|
	AND.b #$7F				;/
+:
	STA.w !RAM_SMW_LevelAnimations_Type&$FFFF
	CMP.b #!Define_SMW_LevelAnimations_Types
	BCS.b .Nothing
	CMP.b #$15				;\ Types $15 and $17 hold their frame while the
	BEQ.b +					;| goal's timer runs.
	CMP.b #$17				;|
	BNE.b ++				;|
+:						;|
	LDA.l !RAM_SMW_Timer_EndLevel		;|
	BNE.b .Nothing				;/
++:
	LDY.w #$0002
	LDA.b [!RAM_SMW_Misc_ScratchRAM03],y
	STA.w !RAM_SMW_LevelAnimations_LastFrame&$FFFF
	DEY
	LDA.b [!RAM_SMW_Misc_ScratchRAM03],y
	STA.w !RAM_SMW_LevelAnimations_Trigger&$FFFF
	STZ.w !RAM_SMW_LevelAnimations_On&$FFFF
	CMP.b #$00
	BEQ.b .Act
	CMP.b #$09
	BCC.b .Condition
	CMP.b #$10
	BCC.b .Nothing
	CMP.b #$20
	BCC.b .Manual
	CMP.b #$30
	BCC.b .Custom
	CMP.b #!Define_SMW_LevelAnimations_Triggers
	BCC.b .OneShot
.Nothing:
	RTS

; $01-$08: the game's conditions. $06 and $08 play their list once from the
; first frame the condition holds, and stay on its last frame.
.Condition:
	JSR.w SMW_LevelAnimations_Condition
	STA.b !RAM_SMW_Misc_ScratchRAM0C
	LDA.w !RAM_SMW_LevelAnimations_Trigger&$FFFF
	CMP.b #$06
	BEQ.b +
	CMP.b #$08
	BEQ.b +
	LDA.b !RAM_SMW_Misc_ScratchRAM0C
	STA.w !RAM_SMW_LevelAnimations_On&$FFFF
	BRA.b .Act
+:
	LDA.b !RAM_SMW_Misc_ScratchRAM0C
	BEQ.b .Nothing
	JSR.w SMW_LevelAnimations_Finished
	BCS.b .Nothing
	BRA.b .Act

; $10-$1F: the frame the manual byte names, shown when it changes.
.Manual:
	REP.b #$20				; A->16
	AND.w #$000F
	TAY
	SEP.b #$20				; A->8
	LDA.w !RAM_SMW_LevelAnimations_Manual&$FFFF,y
	CMP.w $0000,x
	BEQ.b .Nothing
	DEC
	STA.w $0000,x
	BRA.b .Act

; $20-$2F: a custom bit, the second run while it is set.
.Custom:
	SEC
	SBC.b #$20
	JSR.w SMW_LevelAnimations_Bit
	AND.w !RAM_SMW_LevelAnimations_Custom&$FFFF,y
	BEQ.b .Act
	INC.w !RAM_SMW_LevelAnimations_On&$FFFF
	BRA.b .Act

; $30-$4F: a one-shot bit: nothing while it is clear; once set, the list
; once, then the bit cleared on the run after the last frame, which stays.
.OneShot:
	SEC
	SBC.b #$30
	JSR.w SMW_LevelAnimations_Bit
	STA.b !RAM_SMW_Misc_ScratchRAM0C
	AND.w !RAM_SMW_LevelAnimations_OneShot&$FFFF,y
	BEQ.b .Nothing
	JSR.w SMW_LevelAnimations_Finished
	BCC.b .Act
	LDA.b #$FF
	STA.w $0000,x
	LDA.b !RAM_SMW_Misc_ScratchRAM0C
	EOR.b #$FF
	AND.w !RAM_SMW_LevelAnimations_OneShot&$FFFF,y
	STA.w !RAM_SMW_LevelAnimations_OneShot&$FFFF,y
	RTS

.Act:
	LDA.w !RAM_SMW_LevelAnimations_Type&$FFFF
	CMP.b #!Define_SMW_LevelAnimations_FirstRotationType
	BCC.b +
	JMP.w SMW_LevelAnimations_Rotation
+:
	LDA.w $0000,x				;\ The counter steps: past the last
	CMP.w !RAM_SMW_LevelAnimations_LastFrame&$FFFF
	BCC.b +					;| frame, back to the first.
	LDA.b #$FF				;|
+:						;|
	INC					;|
	STA.w $0000,x				;/
	REP.b #$30				; AXY->16
	AND.w #$00FF
	STA.b !RAM_SMW_Misc_ScratchRAM0C	; the frame's index
	LDA.w !RAM_SMW_LevelAnimations_On&$FFFF
	AND.w #$00FF
	BEQ.b +
	LDA.w !RAM_SMW_LevelAnimations_LastFrame&$FFFF	;\ The second run: the
	AND.w #$00FF				;| frame count on.
	SEC					;|
	ADC.b !RAM_SMW_Misc_ScratchRAM0C	;|
	STA.b !RAM_SMW_Misc_ScratchRAM0C	;/
+:
	LDX.w !RAM_SMW_LevelAnimations_Entry&$FFFF
	LDA.w !RAM_SMW_LevelAnimations_Type&$FFFF
	AND.w #$00FF
	CMP.w #!Define_SMW_LevelAnimations_FirstColourType
	BCS.b .NotTiles
	ASL					;\ Tiles: the row's size, the
	TAX					;| destination, and the frame's
	LDA.l SMW_LevelAnimations_RowBytes,x	;| source -- nothing for a frame
	PHA					;| with none.
	LDX.w !RAM_SMW_LevelAnimations_Entry&$FFFF
	JSR.w SMW_LevelAnimations_Source	;|
	PLY					;|
	BCC.b +					;|
	TYA					;|
	STA.w !RAM_SMW_LevelAnimations_Queue&$FFFF,x
	LDY.w #$0003				;|
	LDA.b [!RAM_SMW_Misc_ScratchRAM03],y	;|
	STA.w (!RAM_SMW_LevelAnimations_Queue&$FFFF)+$02,x
+:						;|
	RTS					;/

.NotTiles:
	CMP.w #!Define_SMW_LevelAnimations_FirstBackgroundType
	BCC.b .Colours
	JSR.w SMW_LevelAnimations_Value		;\ The background colour, into both
	STA.l !RAM_SMW_Palettes_BackgroundColorLo
	STA.l !RAM_SMW_Palettes_CopyOfBackgroundColorLo
	RTS					;/

.Colours:
	LDY.w #$0003				;\ The destination whole into the entry, as
	LDA.b [!RAM_SMW_Misc_ScratchRAM03],y	;| Lunar Magic's queue holds it (the VBlank
	STA.w (!RAM_SMW_LevelAnimations_Queue&$FFFF)+$02,x
	AND.w #$00FF				;| reads its low byte), the first colour,
	ASL					;| doubled, in $0E, the count on the stack.
	STA.b !RAM_SMW_Misc_ScratchRAM0E	;|
	LDA.b [!RAM_SMW_Misc_ScratchRAM03],y	;|
	XBA					;|
	AND.w #$007F				;|
	INC					;|
	PHA					;/
	CMP.w #$0001
	BNE.b .Run
	PLA					;\ One colour: the frame is the colour.
	LDA.w !RAM_SMW_LevelAnimations_Type&$FFFF
	AND.w #$00FF
	CMP.w #!Define_SMW_LevelAnimations_FirstMirrorType
	BCS.b +
	LDA.b !RAM_SMW_Misc_ScratchRAM0C	;\ CGRAM straight from the slot's own
	ASL					;| frame, in ROM.
	CLC					;|
	ADC.w #$0005				;|
	CLC					;|
	ADC.b !RAM_SMW_Misc_ScratchRAM03	;|
	STA.w (!RAM_SMW_LevelAnimations_Queue&$FFFF)+$04,x
	SEP.b #$20				;|
	LDA.b !RAM_SMW_Misc_ScratchRAM05	;|
	STA.w (!RAM_SMW_LevelAnimations_Queue&$FFFF)+$06,x
	REP.b #$20				;|
	LDA.w #$8001				;|
	STA.w !RAM_SMW_LevelAnimations_Queue&$FFFF,x
	RTS					;/
+:
	JSR.w SMW_LevelAnimations_Value		;\ Both mirrors, then CGRAM from the
	PHX					;| copy.
	LDX.b !RAM_SMW_Misc_ScratchRAM0E	;|
	STA.l !RAM_SMW_Palettes_PaletteMirror,x	;|
	STA.l !RAM_SMW_Palettes_CopyOfPaletteMirror,x
	PLX					;|
	LDA.w #$8001				;|
	BRA.b .FromMirror			;/

.Run:
	JSR.w SMW_LevelAnimations_Source	;\ A run of colours: from the frame's
	BCS.b +					;| source.
	PLA					;|
	RTS					;|
+:						;|
	LDA.w !RAM_SMW_LevelAnimations_Type&$FFFF
	AND.w #$00FF				;|
	CMP.w #!Define_SMW_LevelAnimations_FirstMirrorType
	BCS.b +					;|
	PLA					;|
	ORA.w #$8000				;|
	STA.w !RAM_SMW_LevelAnimations_Queue&$FFFF,x
	RTS					;/
+:
	LDA.w (!RAM_SMW_LevelAnimations_Queue&$FFFF)+$04,x	;\ Into both mirrors, a
	STA.b !RAM_SMW_Misc_ScratchRAM08	;| word at a time, then
	LDA.w (!RAM_SMW_LevelAnimations_Queue&$FFFF)+$05,x	;| CGRAM from the copy.
	STA.b !RAM_SMW_Misc_ScratchRAM09	;|
	PLA					;|
	PHA					;|
	STA.b !RAM_SMW_Misc_ScratchRAM0C	;|
	PHX					;|
	LDX.b !RAM_SMW_Misc_ScratchRAM0E	;|
	LDY.w #$0000				;|
-:						;|
	LDA.b [!RAM_SMW_Misc_ScratchRAM08],y	;|
	STA.l !RAM_SMW_Palettes_PaletteMirror,x	;|
	STA.l !RAM_SMW_Palettes_CopyOfPaletteMirror,x
	INX					;|
	INX					;|
	INY					;|
	INY					;|
	DEC.b !RAM_SMW_Misc_ScratchRAM0C	;|
	BNE.b -					;|
	PLX					;|
	PLA					;|
	ORA.w #$8000				;/

; The queue entry's size, A, and its source the palette mirror's copy at the
; first colour.
.FromMirror:
	STA.w !RAM_SMW_LevelAnimations_Queue&$FFFF,x
	LDA.w #!RAM_SMW_Palettes_CopyOfPaletteMirror&$FFFF
	CLC
	ADC.b !RAM_SMW_Misc_ScratchRAM0E
	STA.w (!RAM_SMW_LevelAnimations_Queue&$FFFF)+$04,x
	SEP.b #$20				; A->8
	LDA.b #!RAM_SMW_Palettes_CopyOfPaletteMirror>>16
	STA.w (!RAM_SMW_LevelAnimations_Queue&$FFFF)+$06,x
	REP.b #$20				; A->16
	RTS

; A rotation: every frame-count-plus-one runs, the colours turned one place
; in both mirrors and uploaded from the copy. $18 and $1A stop while their
; trigger is off; $19 and $1B turn the other way while it is on. A 8-bit, X
; the counter.
SMW_LevelAnimations_Rotation:
	LDA.w !RAM_SMW_LevelAnimations_Trigger&$FFFF
	BEQ.b +
	LDA.w !RAM_SMW_LevelAnimations_Type&$FFFF
	AND.b #$01
	ORA.w !RAM_SMW_LevelAnimations_On&$FFFF
	BNE.b +
	RTS
+:
	LDA.w $0000,x
	INC
	CMP.w !RAM_SMW_LevelAnimations_LastFrame&$FFFF
	BCS.b +
	STA.w $0000,x
	RTS
+:
	LDA.b #$FF
	STA.w $0000,x
	LDA.w !RAM_SMW_LevelAnimations_Type&$FFFF	;\ Down for $1A and $1B, up for
	AND.b #$01				;| $18 and $19 -- the other way for
	AND.w !RAM_SMW_LevelAnimations_On&$FFFF	;| a reversing type while on.
	STA.b !RAM_SMW_Misc_ScratchRAM0D	;|
	LDA.w !RAM_SMW_LevelAnimations_Type&$FFFF
	LSR					;|
	EOR.b !RAM_SMW_Misc_ScratchRAM0D	;|
	AND.b #$01				;|
	STA.b !RAM_SMW_Misc_ScratchRAM0D	;/ 1: down
	REP.b #$30				; AXY->16
	LDY.w #$0003
	LDA.b [!RAM_SMW_Misc_ScratchRAM03],y
	AND.w #$00FF
	ASL
	STA.b !RAM_SMW_Misc_ScratchRAM0E	; the first colour, doubled
	LDA.b [!RAM_SMW_Misc_ScratchRAM03],y
	XBA
	AND.w #$007F
	STA.b !RAM_SMW_Misc_ScratchRAM06	; the count, less one
	LDA.w #!RAM_SMW_Palettes_PaletteMirror&$FFFF
	JSR.w SMW_LevelAnimations_Turn
	LDA.w #!RAM_SMW_Palettes_CopyOfPaletteMirror&$FFFF
	JSR.w SMW_LevelAnimations_Turn
	LDX.w !RAM_SMW_LevelAnimations_Entry&$FFFF
	LDA.b !RAM_SMW_Misc_ScratchRAM06
	INC
	ORA.w #$8000
	PHA
	LDY.w #$0003				;\ The destination whole into the entry, as
	LDA.b [!RAM_SMW_Misc_ScratchRAM03],y	;| Lunar Magic's queue holds it.
	STA.w (!RAM_SMW_LevelAnimations_Queue&$FFFF)+$02,x	;/
	PLA
	JMP.w SMW_LevelAnimations_Slot_FromMirror

; One mirror's run of colours turned one place: A the mirror's address in
; its bank, $0E the first colour doubled, $06 the count less one, $0D 1 for
; down. AXY 16-bit; the pointer is $08-$0A.
SMW_LevelAnimations_Turn:
	CLC
	ADC.b !RAM_SMW_Misc_ScratchRAM0E
	STA.b !RAM_SMW_Misc_ScratchRAM08	; the first colour's address
	SEP.b #$20				; A->8
	LDA.b #!RAM_SMW_Palettes_PaletteMirror>>16
	STA.b !RAM_SMW_Misc_ScratchRAM0A
	REP.b #$20				; A->16
	LDA.b !RAM_SMW_Misc_ScratchRAM06
	BEQ.b .Return
	ASL
	TAY					; the last colour's offset
	LDA.b !RAM_SMW_Misc_ScratchRAM0D
	AND.w #$00FF
	BNE.b .Down
	LDA.b [!RAM_SMW_Misc_ScratchRAM08],y	;\ Up: the last to the first, every
	PHA					;| other one place on.
-:						;|
	DEY					;|
	DEY					;|
	LDA.b [!RAM_SMW_Misc_ScratchRAM08],y	;|
	INY					;|
	INY					;|
	STA.b [!RAM_SMW_Misc_ScratchRAM08],y	;|
	DEY					;|
	DEY					;|
	BNE.b -					;|
	PLA					;|
	STA.b [!RAM_SMW_Misc_ScratchRAM08]	;|
.Return:					;|
	RTS					;/
.Down:
	STY.b !RAM_SMW_Misc_ScratchRAM0B	;\ Down: the first to the last, every
	LDA.b [!RAM_SMW_Misc_ScratchRAM08]	;| other one place back.
	PHA					;|
	LDY.w #$0000				;|
-:						;|
	INY					;|
	INY					;|
	LDA.b [!RAM_SMW_Misc_ScratchRAM08],y	;|
	DEY					;|
	DEY					;|
	STA.b [!RAM_SMW_Misc_ScratchRAM08],y	;|
	INY					;|
	INY					;|
	CPY.b !RAM_SMW_Misc_ScratchRAM0B	;|
	BNE.b -					;|
	PLA					;|
	STA.b [!RAM_SMW_Misc_ScratchRAM08],y	;|
	RTS					;/

; The frame's three-byte source, $0C its index, into the entry X's source:
; carry set where it has one, clear for a frame that uploads nothing. AXY
; 16-bit; A is lost.
SMW_LevelAnimations_Source:
	LDA.b !RAM_SMW_Misc_ScratchRAM0C
	ASL
	ADC.b !RAM_SMW_Misc_ScratchRAM0C
	CLC
	ADC.w #$0005
	TAY
	LDA.b [!RAM_SMW_Misc_ScratchRAM03],y
	BEQ.b .None
	STA.w (!RAM_SMW_LevelAnimations_Queue&$FFFF)+$04,x
	INY
	INY
	SEP.b #$20				; A->8
	LDA.b [!RAM_SMW_Misc_ScratchRAM03],y
	CLC
	ADC.b #!Define_SMW_LevelAnimationsBank
	STA.w (!RAM_SMW_LevelAnimations_Queue&$FFFF)+$06,x
	REP.b #$20				; A->16
	SEC
	RTS
.None:
	CLC
	RTS

; The frame's two-byte value, $0C its index, in A. AXY 16-bit.
SMW_LevelAnimations_Value:
	LDA.b !RAM_SMW_Misc_ScratchRAM0C
	ASL
	CLC
	ADC.w #$0005
	TAY
	LDA.b [!RAM_SMW_Misc_ScratchRAM03],y
	RTS

; Carry set where the counter X stands on the slot's last frame -- a list
; played to its end -- and clear while it has not started ($FF) or is still
; playing. A 8-bit, kept.
SMW_LevelAnimations_Finished:
	PHA
	LDA.w $0000,x
	CMP.b #$FF
	BEQ.b +
	CMP.w !RAM_SMW_LevelAnimations_LastFrame&$FFFF
	PLA
	RTS
+:
	PLA
	CLC
	RTS

; Bit A (0-31) of a bit field: A the bit's mask and Y its byte. A 8-bit, X
; kept.
SMW_LevelAnimations_Bit:
	REP.b #$20				; A->16
	PHA
	LSR
	LSR
	LSR
	AND.w #$0003
	TAY
	PLA
	AND.w #$0007
	PHX
	TAX
	SEP.b #$20				; A->8
	LDA.l SMW_LevelAnimations_Bits,x
	PLX
	RTS

; Whether condition trigger A ($01-$08) holds: A 1 or 0, 8-bit; X kept.
SMW_LevelAnimations_Condition:
	CMP.b #$05
	BCS.b ++
	CMP.b #$02
	BCC.b .Blue
	BEQ.b .Silver
	CMP.b #$04
	BCC.b .OnOff
	LDA.l !RAM_SMW_Timer_StarPower
	BRA.b .Truth
.Blue:
	LDA.l !RAM_SMW_Timer_BluePSwitch
	BRA.b .Truth
.Silver:
	LDA.l !RAM_SMW_Timer_SilverPSwitch
	BRA.b .Truth
.OnOff:
	LDA.l !RAM_SMW_Flag_OnOffSwitch
.Truth:
	BEQ.b +
	LDA.b #$01
+:
	RTS
++:
	CMP.b #$07
	BCS.b +
	LDA.l !RAM_SMW_Counter_TimerHundreds	;\ $05, $06: time under 100.
	BEQ.b ++				;|
	LDA.b #$00				;|
	RTS					;/
+:
	LDA.l !RAM_SMW_Counter_YoshiCoinsCollected	;\ $07, $08: five dragon
	CMP.b #$05				;| coins.
	BCS.b ++				;|
	LDA.b #$00				;|
	RTS					;/
++:
	LDA.b #$01
	RTS

;#############################################################################################################
;# The VBlank.
;#############################################################################################################

; Entered from SMW_UploadLevelAnimations in place of its head, A and XY
; 8-bit: the game's three uploads, exactly as it makes them, then the global
; table's queue entries and the level's, then -- unless P -- the flashing
; colour $64. Returns AXY 8-bit to the RTS behind the hook.
SMW_LevelAnimations_Upload:
	REP.b #$20				; A->16
	SEP.b #$10				; XY->8
	LDY.b #$80
	STY.w !REGISTER_VRAMAddressIncrementValue
	LDA.w #((!REGISTER_WriteToVRAMPortLo&$0000FF)<<8)+$01
	STA.w DMA[$02].Parameters
	LDY.b #!RAM_SMW_Graphics_DecompressedGFX33>>16
	STY.w DMA[$02].SourceBank
	LDX.b #$04
	LDA.w !RAM_SMW_Graphics_TileAnimationVRAMAddress3Lo
	BEQ.b +
	STA.w !REGISTER_VRAMAddressLo
	LDA.w !RAM_SMW_Graphics_TileAnimationSourceAddress3Lo
	STA.w DMA[$02].SourceLo
	LDA.w #$0080
	STA.w DMA[$02].SizeLo
	STX.w !REGISTER_DMAEnable
+:
	LDA.w !RAM_SMW_Graphics_TileAnimationVRAMAddress2Lo
	BEQ.b +
	STA.w !REGISTER_VRAMAddressLo
	LDA.w !RAM_SMW_Graphics_TileAnimationSourceAddress2Lo
	STA.w DMA[$02].SourceLo
	LDA.w #$0080
	STA.w DMA[$02].SizeLo
	STX.w !REGISTER_DMAEnable
+:
	LDA.w !RAM_SMW_Graphics_TileAnimationVRAMAddress1Lo
	BEQ.b .Queue
	STA.w !REGISTER_VRAMAddressLo
	CMP.w #$0800
	BEQ.b +
	LDA.w !RAM_SMW_Graphics_TileAnimationSourceAddress1Lo
	STA.w DMA[$02].SourceLo
	LDA.w #$0080
	STA.w DMA[$02].SizeLo
	STX.w !REGISTER_DMAEnable
	BRA.b .Queue
+:
	LDA.w !RAM_SMW_Graphics_TileAnimationSourceAddress1Lo
	STA.w DMA[$02].SourceLo
	LDA.w #$0040
	STA.w DMA[$02].SizeLo
	STX.w !REGISTER_DMAEnable
	LDA.w #!VRAM_SMW_Layer1GFXVRAMLocation+$0900
	STA.w !REGISTER_VRAMAddressLo
	LDA.w !RAM_SMW_Graphics_TileAnimationSourceAddress1Lo
	CLC
	ADC.w #$0040
	STA.w DMA[$02].SourceLo
	LDA.w #$0040
	STA.w DMA[$02].SizeLo
	STX.w !REGISTER_DMAEnable
.Queue:
	LDX.b #!Define_SMW_LevelAnimations_GlobalEntries
-:
	JSR.w SMW_LevelAnimations_UploadEntry
	TXA
	CLC
	ADC.w #!Define_SMW_LevelAnimations_QueueEntryBytes
	TAX
	CPX.b #2*!Define_SMW_LevelAnimations_GlobalEntries
	BNE.b -
	LDX.b #$00
-:
	JSR.w SMW_LevelAnimations_UploadEntry
	TXA
	CLC
	ADC.w #!Define_SMW_LevelAnimations_QueueEntryBytes
	TAX
	CPX.b #!Define_SMW_LevelAnimations_GlobalEntries
	BNE.b -
	SEP.b #$30				; AXY->8
	LDA.l !RAM_SMW_LevelAnimations_Settings
	BMI.b +
	LDA.b #!CGRAM_SMW_YoshiCoinFlash
	STA.w !REGISTER_CGRAMAddress
	LDA.b !RAM_SMW_Counter_LocalFrames
	AND.b #$1C
	LSR
	TAX
	LDA.l SMW_GlobalPalettes_Flashing,x
	STA.w !REGISTER_WriteToCGRAMPort
	LDA.l SMW_GlobalPalettes_Flashing+$01,x
	STA.w !REGISTER_WriteToCGRAMPort
+:
	LDA.l !RAM_SMW_LevelAnimations_Runs
	LSR
	LSR
	LSR
	STA.l !RAM_SMW_LevelAnimations_RunsOver8
	RTL

; Queue entry X (its offset) uploaded: tiles to VRAM, a second row $100
; words on where the destination's top bit is set; colours to CGRAM. A
; 16-bit, XY 8-bit, DMA channel 2 set for VRAM, and left so.
SMW_LevelAnimations_UploadEntry:
	LDA.l !RAM_SMW_LevelAnimations_Queue,x
	BEQ.b .Return
	BMI.b .Colours
	STA.w DMA[$02].SizeLo
	LDA.l !RAM_SMW_LevelAnimations_Queue+$04,x
	STA.w DMA[$02].SourceLo
	LDA.l !RAM_SMW_LevelAnimations_Queue+$05,x
	STA.w DMA[$02].SourceHi
	LDA.l !RAM_SMW_LevelAnimations_Queue+$02,x
	STA.w !REGISTER_VRAMAddressLo
	LDY.b #$04
	STY.w !REGISTER_DMAEnable
	LDA.l !RAM_SMW_LevelAnimations_Queue+$02,x
	BPL.b .Return
	CLC
	ADC.w #$0100
	STA.w !REGISTER_VRAMAddressLo
	LDA.l !RAM_SMW_LevelAnimations_Queue,x
	STA.w DMA[$02].SizeLo
	STY.w !REGISTER_DMAEnable
.Return:
	RTS
.Colours:
	ASL
	STA.w DMA[$02].SizeLo
	LDA.l !RAM_SMW_LevelAnimations_Queue+$04,x
	STA.w DMA[$02].SourceLo
	LDA.l !RAM_SMW_LevelAnimations_Queue+$05,x
	STA.w DMA[$02].SourceHi
	LDA.l !RAM_SMW_LevelAnimations_Queue+$02,x
	TAY
	STY.w !REGISTER_CGRAMAddress
	LDA.w #(!REGISTER_WriteToCGRAMPort&$0000FF)<<8
	STA.w DMA[$02].Parameters
	LDY.b #$04
	STY.w !REGISTER_DMAEnable
	LDA.w #((!REGISTER_WriteToVRAMPortLo&$0000FF)<<8)+$01
	STA.w DMA[$02].Parameters
	RTS

	assert pc() == SMW_LevelAnimations_Start+!Define_SMW_Block_LevelAnimations, "The level animations' block is not the size Config/PackedRuns.asm declares for it."
endif
endmacro
