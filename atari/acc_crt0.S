| acc_crt0.S: start-up code of a desk accessory (REMOTE.ACC), built with m68k-linux-gnu-gcc -m68000 -mpcrel.
|
| The AES loads an accessory with Pexec(3) and starts it at the first byte of its text, in user mode, with the
| basepage in a0 and no usable stack (TOS 1.00; research report 2026-11-25, section 3). GEMDOS has already
| cleared the bss and the AES owns the accessory's memory (no Mshrink, no Super, no Pterm: an accessory never
| ends). So: point sp at a stack in our own bss, hand main the basepage, and never come back.
|
| The trap stubs and libgcc helpers come from crt0.S through aes.S (crt0.S assembled with TRAPS_ONLY).
|
| Gaps / not covered: 4,096 bytes of stack is a size picked for remote.c (no recursion, buffers are static), not
| measured; nothing checks for an overflow. Started on anything but the AES (as a .PRG) it would run main on a
| stack TOS never handed out and with a0 not a basepage.

        .text
        .globl  _start
_start:
        move.l  #_acc_stack_top-1f,%d1
1:      lea     1b(%pc),%sp
        add.l   %d1,%sp                 | sp = our stack's top (a 32-bit PC-relative offset: it lies past the bss)
        move.l  %a0,-(%sp)              | main(basepage)
        bsr     main
2:      bra.s   2b                      | main never returns; if it ever did, stay here rather than run off

| The stack sits in .stack, which stimage.ld places after every program's bss.
        .section .stack,"aw",@nobits
        .balign 4
_acc_stack:
        .space  4096
_acc_stack_top:
