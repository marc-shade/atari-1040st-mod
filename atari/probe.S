| probe.S: tiny TOS programs that check one thing each about the way a program
| runs under the SidecarTridge DevOps runner. Assembled by hand (build.sh has no target for it).
|
|   MODE 1  Pterm(7) at once: does the runner report a program's exit code?
|   MODE 2  write "HELLO FROM PROBE" to the debug window (reads of $FBFF00+byte),
|           then Pterm(0): does the debug stream carry what a program emits?
|   MODE 3  what crt0.S does before main: own stack, Mshrink, Cconws, then
|           debug text and Pterm(0).
|   MODE 9  a deliberate address error (word read at an odd address): which exit
|           code does a crashed program produce under the host TOS?

#ifndef MODE
#error "MODE is required"
#endif

        .text
        .globl  _start
_start:
        move.l  4(%sp),%a5              | basepage
        lea     _stack_top(%pc),%sp
#if MODE == 3
        move.l  #0x100,%d0
        add.l   12(%a5),%d0
        add.l   20(%a5),%d0
        add.l   28(%a5),%d0
        move.l  %d0,-(%sp)
        move.l  %a5,-(%sp)
        clr.w   -(%sp)
        move.w  #0x4a,-(%sp)            | Mshrink(0, basepage, size)
        trap    #1
        lea     12(%sp),%sp
        pea     banner(%pc)
        move.w  #0x09,-(%sp)            | Cconws(banner)
        trap    #1
        addq.l  #6,%sp
#endif
#if MODE == 9
        lea     oddword(%pc),%a0
        move.w  (%a0),%d0               | address error on a 68000
#endif
#if MODE == 2 || MODE == 3
        lea     hello(%pc),%a1
        lea     0xfbff00,%a0
1:      moveq   #0,%d0
        move.b  (%a1)+,%d0
        beq     2f
        tst.b   (%a0,%d0.l)             | one debug byte per read
        bra     1b
2:
#endif
#if MODE == 1
        move.w  #7,-(%sp)
#else
        clr.w   -(%sp)
#endif
        move.w  #0x4c,-(%sp)            | Pterm(code)
        trap    #1

hello:  .asciz  "HELLO FROM PROBE\n"
banner: .asciz  "\r\nPROBE 3: stack, Mshrink, Cconws, debug\r\n"
        .even
oddbase: .byte  0
oddword: .byte  1, 2, 3
        .even

        .data
        .word   0

        .bss
        .even
_stack: .space  1024
_stack_top:
