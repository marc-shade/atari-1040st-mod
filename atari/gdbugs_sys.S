| gdbugs_sys.S: the trap #1 hook of GDBUGS.TOS (a Hatari test helper, never installed on the card).
|
| It stands for the DevOps GEMDRIVE v1.1.0 calls that the STPROBE spec records as broken: Fseek (#19), Fread of
| more than 4,096 bytes (#22) and Fread of an odd count (#21). Each such call is refused (Fseek with EINVFN -32,
| Fread with ERROR -1) instead of going wrong the way the device's does, so a program that still makes one ends
| visibly. Every other call goes on to the handler that was there before.
|
| Gaps / not covered: the device's own failure modes (a buffer overrun, a read from the wrong place) are not
| reproduced; any handle is affected, not only files on the card.

        .text
        .globl  gb_install              | long gb_install(void): Supexec only; hooks trap #1
gb_install:
        lea     old1(%pc),%a0
        move.l  0x84.w,(%a0)
        lea     hook(%pc),%a0
        move.l  %a0,0x84.w
        moveq   #0,%d0
        rts

        .globl  gb_remove               | long gb_remove(void): Supexec only; puts the old handler back
gb_remove:
        move.l  old1(%pc),0x84.w
        moveq   #0,%d0
        rts

        .globl  gb_counts               | long gb_counts(long which): 0 seeks refused, 1 reads refused, 2 reads passed
gb_counts:
        move.l  4(%sp),%d0
        lsl.l   #2,%d0
        lea     counts(%pc),%a0
        move.l  (%a0,%d0.l),%d0
        rts

hook:
        movem.l %d0/%a0,-(%sp)
        btst    #5,8(%sp)               | the S bit of the caller's SR: arguments on the supervisor stack
        bne.s   1f
        move.l  %usp,%a0
        bra.s   2f
1:      lea     14(%sp),%a0             | past the 8 saved bytes and the 6-byte exception frame
2:      move.w  (%a0),%d0
        cmp.w   #0x42,%d0               | Fseek
        beq.s   seek
        cmp.w   #0x3f,%d0               | Fread(handle.w, count.l, buffer.l)
        bne.s   pass
        move.l  4(%a0),%d0
        cmp.l   #4096,%d0
        bhi.s   read
        btst    #0,%d0
        bne.s   read
        lea     counts+8(%pc),%a0
        addq.l  #1,(%a0)
pass:
        movem.l (%sp)+,%d0/%a0
        move.l  old1(%pc),-(%sp)
        rts
seek:
        lea     counts(%pc),%a0
        addq.l  #1,(%a0)
        movem.l (%sp)+,%d0/%a0
        moveq   #-32,%d0
        rte
read:
        lea     counts+4(%pc),%a0
        addq.l  #1,(%a0)
        movem.l (%sp)+,%d0/%a0
        moveq   #-1,%d0
        rte

        .data
        .balign 4
old1:   .long   0
counts: .long   0, 0, 0
