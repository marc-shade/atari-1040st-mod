| stprobe_sys.S: the extra GEMDOS, BIOS and XBIOS stubs STPROBE.TOS needs, its guarded CPU test and
| its timing loops. Linked only into STPROBE.TOS, so the proven tools built from crt0.S stay
| byte-identical. Same conventions as crt0.S: every C-visible stub takes 32-bit stack arguments
| (declare them as long) and preserves d2-d7/a2-a6.

        .text

| ---- GEMDOS (trap #1) ----

        .globl  gd_mfree                | long gd_mfree(void *block)
gd_mfree:
        move.l  4(%sp),-(%sp)
        move.w  #0x49,-(%sp)
        trap    #1
        addq.l  #6,%sp
        rts

        .globl  gd_dfree                | long gd_dfree(long *info, long drive): drive 0 = current, 1 = A:
gd_dfree:
        move.w  10(%sp),-(%sp)          | drive (low word)
        move.l  6(%sp),-(%sp)           | info
        move.w  #0x36,-(%sp)
        trap    #1
        addq.l  #8,%sp
        rts

        .globl  gd_dgetdrv              | long gd_dgetdrv(void): 0 = A:
gd_dgetdrv:
        move.w  #0x19,-(%sp)
        trap    #1
        addq.l  #2,%sp
        rts

        .globl  gd_sversion             | long gd_sversion(void)
gd_sversion:
        move.w  #0x30,-(%sp)
        trap    #1
        addq.l  #2,%sp
        rts

        .globl  gd_tgetdate             | long gd_tgetdate(void)
gd_tgetdate:
        move.w  #0x2a,-(%sp)
        trap    #1
        addq.l  #2,%sp
        rts

        .globl  gd_tgettime             | long gd_tgettime(void)
gd_tgettime:
        move.w  #0x2c,-(%sp)
        trap    #1
        addq.l  #2,%sp
        rts

| ---- BIOS (trap #13) ----

        .globl  bi_bconstat             | long bi_bconstat(long dev): -1 when a character waits
bi_bconstat:
        move.w  6(%sp),-(%sp)
        move.w  #1,-(%sp)
        trap    #13
        addq.l  #4,%sp
        rts

        .globl  bi_bconin               | long bi_bconin(long dev)
bi_bconin:
        move.w  6(%sp),-(%sp)
        move.w  #2,-(%sp)
        trap    #13
        addq.l  #4,%sp
        rts

        .globl  bi_bcostat              | long bi_bcostat(long dev): -1 when the device can take a character
bi_bcostat:
        move.w  6(%sp),-(%sp)
        move.w  #8,-(%sp)
        trap    #13
        addq.l  #4,%sp
        rts

        .globl  bi_drvmap               | long bi_drvmap(void)
bi_drvmap:
        move.w  #10,-(%sp)
        trap    #13
        addq.l  #2,%sp
        rts

| ---- XBIOS (trap #14) ----

        .globl  xb_physbase             | long xb_physbase(void)
xb_physbase:
        move.w  #2,-(%sp)
        trap    #14
        addq.l  #2,%sp
        rts

        .globl  xb_getrez               | long xb_getrez(void)
xb_getrez:
        move.w  #4,-(%sp)
        trap    #14
        addq.l  #2,%sp
        rts

        .globl  xb_gettime              | long xb_gettime(void): the keyboard processor's clock, DOS format
xb_gettime:
        move.w  #23,-(%sp)
        trap    #14
        addq.l  #2,%sp
        rts

        .globl  xb_iorec                | long xb_iorec(long dev): the input buffer record, 0 RS-232, 1 keyboard, 2 MIDI
xb_iorec:
        move.w  6(%sp),-(%sp)
        move.w  #14,-(%sp)
        trap    #14
        addq.l  #4,%sp
        rts

        .globl  xb_giread               | long xb_giread(long reg): read one sound chip register (Giaccess)
xb_giread:
        move.w  6(%sp),%d0
        and.w   #0x7f,%d0               | bit 7 clear = read
        move.w  %d0,-(%sp)
        clr.w   -(%sp)
        move.w  #28,-(%sp)
        trap    #14
        addq.l  #6,%sp
        and.l   #0xff,%d0
        rts

| ---- supervisor-only helpers (call from a Supexec function) ----

| long sv_cputype(void): 0 for a 68000, 10 for a 68010, 20 for a 68020 or later. Tries MOVE from
| CCR (68010 and later) and EXTB.L (68020 and later) with the illegal instruction vector pointed at
| a local handler, interrupts masked. Uses only d0/d1/a0/a1.
        .globl  sv_cputype
sv_cputype:
        move.w  %sr,-(%sp)
        ori.w   #0x0700,%sr
        move.l  0x10.w,%a0              | save the illegal instruction vector
        move.l  %sp,%a1                 | the handler unwinds to here
        pea     8f(%pc)
        move.l  (%sp)+,0x10.w
        moveq   #0,%d0
        .word   0x42c1                  | move.w %ccr,%d1: illegal on a 68000
        moveq   #10,%d0
        pea     9f(%pc)
        move.l  (%sp)+,0x10.w
        .word   0x49c1                  | extb.l %d1: illegal below a 68020
        moveq   #20,%d0
        bra.s   9f
8:      move.l  %a1,%sp                 | drop the exception frame (6 bytes on a 68000, 8 on a 68010)
        moveq   #0,%d0
        bra.s   7f
9:      move.l  %a1,%sp
7:      move.l  %a0,0x10.w
        move.w  (%sp)+,%sr
        rts

| long sv_coldreset(void): never returns. Supervisor only. Clears the magic longs TOS tests at reset
| (memvalid $420, memval2 $43a, and memval3 $51a of TOS 1.02 and later), so the ROM sizes and clears
| memory as it does at power-on, then jumps to the ROM's reset entry: on an ST the long at $4 reads
| the ROM's own, even when the OS that runs was loaded into RAM.
        .globl  sv_coldreset
sv_coldreset:
        move.w  #0x2700,%sr
        clr.l   0x420.w
        clr.l   0x43a.w
        clr.l   0x51a.w
        move.l  0x4.w,%a0
        jmp     (%a0)

| long sv_loops(long ticks): blocks of 100 dbra iterations completed while _hz_200 advances by
| ticks, counted from the next tick edge. Interrupts stay on. Uses only d0/d1/a0/a1. Returns -1 when
| _hz_200 has stopped: no tick edge within EDGE_POLLS polls, or LOOP_MAX blocks before the target
| (100 ticks take about 3,800 blocks on an 8 MHz ST, so the cap leaves room for a CPU 25 times faster).
EDGE_POLLS = 200000
LOOP_MAX = 100000
        .globl  sv_loops
sv_loops:
        move.l  4(%sp),%a0              | ticks
        move.l  #EDGE_POLLS,%d0
        move.l  0x4ba.w,%d1
1:      cmp.l   0x4ba.w,%d1
        bne.s   4f
        subq.l  #1,%d0
        bne.s   1b
        moveq   #-1,%d0                 | no tick edge: the clock has stopped
        rts
4:      move.l  0x4ba.w,%d1
        add.l   %a0,%d1
        move.l  %d1,%a1                 | target tick
        moveq   #0,%d0
2:      move.w  #99,%d1
3:      dbra    %d1,3b
        addq.l  #1,%d0
        cmp.l   #LOOP_MAX,%d0
        bhs.s   5f
        move.l  0x4ba.w,%d1
        sub.l   %a1,%d1
        bmi.s   2b
        rts
5:      moveq   #-1,%d0                 | the clock stopped before the target
        rts

| long sv_copykb(void *src, void *dst, long ticks): KB copied in 16 KB rounds with MOVEM until
| _hz_200 passes ticks, counted from the next tick edge. Both buffers hold 16 KB. Returns -1 when
| _hz_200 has stopped: no tick edge within EDGE_POLLS polls, or COPY_MAX KB before the target (an
| 8 MHz ST copies about 750 KB in 100 ticks).
COPY_MAX = 16000
        .globl  sv_copykb
sv_copykb:
        movem.l %d2-%d7/%a2-%a6,-(%sp)  | 44 bytes
        move.l  48(%sp),%a5             | src
        move.l  52(%sp),%a6             | dst
        move.l  56(%sp),%d0             | ticks
        move.l  #EDGE_POLLS,%d2
        move.l  0x4ba.w,%d1
1:      cmp.l   0x4ba.w,%d1
        bne.s   4f
        subq.l  #1,%d2
        bne.s   1b
        moveq   #-1,%d0                 | no tick edge: the clock has stopped
        bra.s   6f
4:      move.l  0x4ba.w,%d1
        add.l   %d0,%d1
        clr.l   -(%sp)                  | KB copied, at 4(%sp)
        move.l  %d1,-(%sp)              | target tick, at (%sp)
2:      move.l  %a5,%a0
        move.l  %a6,%a1
        move.w  #511,%d0                | 512 x 32 bytes = 16 KB
3:      movem.l (%a0)+,%d1-%d7/%a2
        movem.l %d1-%d7/%a2,(%a1)
        lea     32(%a1),%a1
        dbra    %d0,3b
        addi.l  #16,4(%sp)
        cmpi.l  #COPY_MAX,4(%sp)
        bhs.s   5f
        move.l  0x4ba.w,%d1
        sub.l   (%sp),%d1
        bmi.s   2b
        move.l  4(%sp),%d0
        addq.l  #8,%sp
        bra.s   6f
5:      moveq   #-1,%d0                 | the clock stopped before the target
        addq.l  #8,%sp
6:      movem.l (%sp)+,%d2-%d7/%a2-%a6
        rts
