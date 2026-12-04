includeonce

;#############################################################################################################
;# The extended level header: what a level says about itself that its five
;# header bytes have no room for.
;#
;# A level header is five bytes at the front of its Layer 1 data, and every
;# one of the forty bits is spoken for (SMW_LoadLevelHeader_Main,
;# Banks/Bank05.asm). So a level's music is one of eight rows of
;# LevelMusicTable, its time limit one of four rows of TimerTable, and how
;# its Layer 3 behaves is not the level's business at all -- it comes with
;# whichever image the tileset loads.
;#
;# The game's own answer to a header that ran out of room is the secondary
;# header: $200-byte tables in bank $05, indexed by the level number, read
;# at the load rather than carried next to the level data. Setting
;# !Define_SMW_ExtendedLevelHeader to !TRUE gives this cartridge seven more
;# tables of the same shape, in the level bank:
;#
;# - The four Layer 3 tables (Config/Layer3Settings.asm), which say how a
;#   level scrolls Layer 3, where it starts and which screen it is drawn on.
;# - The music table below: the value the level's music register takes,
;#   plus one, so a row of $00 is a level that says nothing.
;# - The two time tables below: three digits and a flag deciding when they
;#   are written.
;#
;# Every row ships as $00, so the tables with nothing edited change nothing
;# a stock level does.
;#
;# **The music and the time limit are one hook, at the end of the level
;# load** (SMW_LoadSublevel, Banks/Bank05.asm) -- behind the header parse
;# that set both, and ahead of game mode $11 handing the music register to
;# the sound chip, so what a level says here is what is played and counted
;# and the header's own value never reaches either. Once per load, which is
;# what the music rules below need: they read what the register already
;# holds, so a second application would answer about the first.
;#
;# **The two rules the header's own music write keeps are kept here.** Bit 7
;# of !RAM_SMW_Misc_MusicRegisterBackup says the track playing is not an
;# ordinary one and is carried onto the value written; bit 6 says the track
;# asked for is the one already playing, and setting it is what stops a pipe
;# back into the same music restarting it. Neither is in the table -- both
;# are worked out from what is playing, exactly as SMW_LoadLevelHeader_Main
;# works them out.
;#
;# **The time limit is written where the header's is**, on the way in from
;# the map and nowhere else, unless the row's force bit says on every entry
;# -- which is what a room the player is meant to be timed in from any
;# direction wants, and the only way to a time limit of zero, since three
;# zero digits otherwise mean the header's setting stands.
;#
;# The seven tables and their stubs are one occupant of the level bank,
;# behind the Lunar Magic tables and ahead of the custom palettes
;# (Config/LevelBank.asm), and read the loading level out of the shared
;# stash (Config/LevelNumberStash.asm). The define needs a cartridge
;# assembled at 1 MB or larger, which the bank's reservation says rather
;# than letting the image quietly double.
;#############################################################################################################

; Off unless a build asks for it, guarded so --define wins:
; --define Define_SMW_ExtendedLevelHeader=1 turns the tables on.
if defined("Define_SMW_ExtendedLevelHeader") == 0
	!Define_SMW_ExtendedLevelHeader = !FALSE
endif

; The Layer 3 half of the header, which reads the define above and is placed
; from the sequence below.
incsrc "Config/Layer3Settings.asm"

; One byte per level in each table. What the whole block comes to -- the
; seven tables and the stubs behind them -- is
; !Define_SMW_Block_ExtendedLevelHeader, declared with every other block in
; Config/PackedRuns.asm because the palettes behind it are read past the
; same figure and the editor prices the bank against it. The placement
; asserts what it emitted against it.
!Define_SMW_ExtendedLevelHeaderTableBytes	#= $0200

; A digit is a nibble, and the time setting byte's high bit is the force
; flag: the timer written on every entry rather than only on the way in
; from the map.
!Define_SMW_ExtendedLevelHeader_DigitMask	= $0F
!Define_SMW_ExtendedLevelHeader_ForceBit	= $80

; What the music register's two high bits mean where the header sets it, and
; where this does: bit 7 says the track playing is not an ordinary one, and
; bit 6 that the track asked for is the one already playing and is not to be
; restarted.
!Define_SMW_ExtendedLevelHeader_MusicSpecial	= $80
!Define_SMW_ExtendedLevelHeader_MusicSameTrack	= $40

;#############################################################################################################
;# Where they go: behind the Lunar Magic tables' block, or the per-level
;# code's, or at the packed head --
;# Config/LevelBank.asm works the address out -- and ahead of the custom
;# palettes, whose blobs are the packed head's growing end.
;#############################################################################################################

; Place the seven tables and the stubs. Called from %SMW_PlaceLevelBank
; behind the Lunar Magic tables' block.
macro SMW_PlaceExtendedLevelHeader()
if !Define_SMW_ExtendedLevelHeader == !TRUE
	assert pc() == !Loc_SMW_LevelBank_ExtendedHeader, "The extended level header must follow the Lunar Magic tables, the per-level code, or lead the level bank: its tables have to sit at one address per cartridge."

; The block's head, which the assert at the foot measures from: the Layer 3
; tables and their stubs, then this file's own.
SMW_ExtendedLevelHeader_Start:
	%SMW_PlaceLayer3Settings()

; The three tables, each a fragment the editor writes rows into.
namespace SMW_ExtendedLevelHeader
	incsrc "levels/properties/music.asm"
	assert pc() == SMW_ExtendedLevelHeader_Music+!Define_SMW_ExtendedLevelHeaderTableBytes, "The music table is not $200 rows. Check levels/properties/music.asm."
	incsrc "levels/properties/time-digits.asm"
	assert pc() == SMW_ExtendedLevelHeader_TimeDigits+!Define_SMW_ExtendedLevelHeaderTableBytes, "The time digits table is not $200 rows. Check levels/properties/time-digits.asm."
	incsrc "levels/properties/time-setting.asm"
	assert pc() == SMW_ExtendedLevelHeader_TimeSetting+!Define_SMW_ExtendedLevelHeaderTableBytes, "The time setting table is not $200 rows. Check levels/properties/time-setting.asm."
namespace off

;#############################################################################################################
;# The load hook: the level's music and time limit, over the header's.
;#############################################################################################################

; The bank $05 hook lands here, in place of the compare and the branch that
; decide whether the enemy rollcall's sprite reset runs -- the end of the
; level load, with both layers' objects placed and the header's music and
; timer values standing. Entered with A, X and Y 8-bit and the data bank
; mirroring work RAM, which is what the displaced instructions were read
; under. Scratch is not touched: nothing after the load reads $00-$0F, but
; the register the force bit is tested from is the table's own row rather
; than a copy of it, so there is nothing to keep.
SMW_ExtendedLevelHeader_Apply:
	REP.b #$30				; AXY->16
	LDA.l !RAM_SMW_LevelNumberStash_LoadedLevel	;\ The loading level, whole
	AND.w #$01FF				;| -- doors and pipes included
	TAX					;/
	SEP.b #$20				; A->8
	LDA.l SMW_ExtendedLevelHeader_Music,x	;\ The track, plus one:
	BEQ.b .Timer				;| a row of zero names none
	DEC					;/
	BIT.w !RAM_SMW_Misc_MusicRegisterBackup	;\ A special track stays special
	BPL.b .Ordinary				;|
	ORA.b #!Define_SMW_ExtendedLevelHeader_MusicSpecial	;/
.Ordinary:
	CMP.w !RAM_SMW_Misc_MusicRegisterBackup	;\ ...and the track already
	BNE.b .Changed				;| playing is not restarted
	ORA.b #!Define_SMW_ExtendedLevelHeader_MusicSameTrack	;/
.Changed:
	STA.w !RAM_SMW_Misc_MusicRegisterBackup
.Timer:
	LDA.l SMW_ExtendedLevelHeader_TimeSetting,x	;\ F---CCCC: the force bit
	BMI.b .Set				;/ writes on every entry
	AND.b #!Define_SMW_ExtendedLevelHeader_DigitMask	;\ The hundreds digit over the
	ORA.l SMW_ExtendedLevelHeader_TimeDigits,x	;| two the other table spells:
	BEQ.b .Done				;/ three zero digits name none
	LDA.w !RAM_SMW_Counter_SublevelsEntered	;\ ...and unforced, only on the
	BNE.b .Done				;/ way in from the map
.Set:
	LDA.l SMW_ExtendedLevelHeader_TimeSetting,x
	AND.b #!Define_SMW_ExtendedLevelHeader_DigitMask
	STA.w !RAM_SMW_Counter_TimerHundreds
	LDA.l SMW_ExtendedLevelHeader_TimeDigits,x	;\ BBBBAAAA: the tens over
	PHA					;| the ones
	LSR					;|
	LSR					;|
	LSR					;|
	LSR					;|
	STA.w !RAM_SMW_Counter_TimerTens	;|
	PLA					;|
	AND.b #!Define_SMW_ExtendedLevelHeader_DigitMask	;|
	STA.w !RAM_SMW_Counter_TimerOnes	;/
.Done:
	SEP.b #$30				; AXY->8, as the hook found them
	LDA.w !RAM_SMW_Misc_GameMode		;\ The displaced compare and branch,
	CMP.b #!Define_SMW_GameMode22_FadeOutToEnemyRollcall	;| over a read of its own
	BPL.b .Rollcall				;/ since A carried the row
	JML.l SMW_LoadSublevel_ExtendedHeaderLanding
.Rollcall:
	JML.l SMW_LoadSublevel_CODE_05809C

	assert pc()-SMW_ExtendedLevelHeader_Start == !Define_SMW_Block_ExtendedLevelHeader, "The extended level header's block is not the size Config/PackedRuns.asm states. The palettes behind it are read past it, so pin the new figure in Define_SMW_Block_ExtendedLevelHeader."
	assert pc() <= !Loc_SMW_LevelBank_RunEnd, "The extended level header has outgrown the level bank."
endif
endmacro
