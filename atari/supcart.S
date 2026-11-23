| supcart.S: a test cartridge for Hatari. Its init routine starts the program built into it the way the
| SidecarTridge DevOps runner starts one: from supervisor mode, inside TOS's boot (cartridge init bit 27,
| before the boot disk), on TOS's own boot stack, with Pexec 5 (make a basepage) and Pexec 4 (go). It then
| stays in a loop, as the runner does. test_stprobe_hatari.sh stops at before_exec and at back and compares
| the caller's stack.
|
| Why it exists: TOS 1.00 starts every program with its supervisor stack at $4DB8, the top of that same boot
| stack. The program's interrupts and system calls then overwrite the caller's frames, and a runner that waits
| for the program to return resumes on garbage (seen on the real 1040ST, 2026-11-23). A program that moves its
| supervisor stack first (crt0.S, OWN_SSTACK) leaves the caller's frames alone.
|
| Build: m68k-linux-gnu-gcc -m68000 -DPRG='"path/PROG.TOS"' -DCMDLINE='"L=1"' -c supcart.S, link at $FA0000,
| pad the binary to 128 KB. The program must need no relocation (ours are position independent).
|
| Gaps / not covered: this is not the DevOps firmware. GEMDRIVE's trap hook, its loader and the runner's own
| stack depth are not here; the program comes from the cartridge image, not from a card.

	.text
	.long	0xABCDEF42		| cartridge magic at $FA0000
	.long	0			| no next header
	.long	0x08000000 + init	| init routine, bit 27: call it before the boot disk
	.long	init
	.word	0, 0
	.long	0
	.asciz	"SUPCART.TOS"
	.even
	.globl	init
init:
	movem.l	%d0-%d7/%a0-%a6, -(%sp)	| the block the test watches: 60 bytes of the caller's registers
	clr.l	-(%sp)
	pea	cmdline(%pc)
	clr.l	-(%sp)
	move.w	#5, -(%sp)		| Pexec 5: a basepage and all free memory
	move.w	#0x4b, -(%sp)
	trap	#1
	lea	16(%sp), %sp
	move.l	%d0, %d7
	ble	stay
	move.l	%d7, %a5
	lea	prg(%pc), %a0
	move.l	2(%a0), %d1		| text length
	move.l	6(%a0), %d2		| data length
	move.l	10(%a0), %d3		| bss length
	lea	28(%a0), %a1
	lea	256(%a5), %a2
	move.l	%a2, 8(%a5)		| p_tbase
	move.l	%d1, 12(%a5)		| p_tlen
	move.l	%d1, %d0
	add.l	%d2, %d0
1:	move.b	(%a1)+, (%a2)+
	subq.l	#1, %d0
	bne	1b
	move.l	8(%a5), %d4
	add.l	%d1, %d4
	move.l	%d4, 16(%a5)		| p_dbase
	move.l	%d2, 20(%a5)		| p_dlen
	add.l	%d2, %d4
	move.l	%d4, 24(%a5)		| p_bbase
	move.l	%d3, 28(%a5)		| p_blen
	move.l	%d4, %a2
	tst.l	%d3
	beq	3f
2:	clr.b	(%a2)+
	subq.l	#1, %d3
	bne	2b
3:	clr.l	-(%sp)
	move.l	%d7, -(%sp)
	clr.l	-(%sp)
	move.w	#4, -(%sp)		| Pexec 4: go
	move.w	#0x4b, -(%sp)
	.globl	before_exec
before_exec:
	trap	#1
	.globl	back
back:
	lea	16(%sp), %sp
	.globl	stay
stay:
	bra	stay

cmdline:
	.byte	9f - 8f
8:	.ascii	CMDLINE
9:	.byte	0
	.even
prg:	.incbin	PRG
	.even
