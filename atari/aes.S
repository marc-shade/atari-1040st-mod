| aes.S: the AES calls, and the XBIOS/BIOS stubs beyond crt0.S's, that REMOTE.ACC (remote.c) uses; it also brings
| in crt0.S's GEMDOS/XBIOS stubs and libgcc helpers (assembled with TRAPS_ONLY, so without crt0.S's start code).
|
| Every C-visible function takes 32-bit stack arguments only (declare them as long or as pointers), like crt0.S's.
| The AES is trap #2 with d0 = $C8 and d1 = the address of the parameter block, six pointers to the control,
| global, int_in, int_out, addr_in and addr_out arrays (Digital Research AES guide). The block is filled with
| PC-relative addresses on every call, since a position-independent program holds no absolute address.
| d0-d2/a0-a2 are scratch across every function here (build.sh compiles C with TRAP_SAFE).
|
| Gaps / not covered: one parameter block, so the functions are not reentrant (an accessory is one thread);
| evnt_multi waits for the timer and messages only (every mouse and button field is 0); no AES call checks the
| application id that appl_init returned.

#define TRAPS_ONLY
#include "crt0.S"

        .text

| control[] = { opcode, int_in count, int_out count, addr_in count, addr_out count }
        .macro  ctl op, ni, no, nai, nao
        lea     aes_control(%pc),%a0
        move.w  #\op,(%a0)+
        move.w  #\ni,(%a0)+
        move.w  #\no,(%a0)+
        move.w  #\nai,(%a0)+
        move.w  #\nao,(%a0)
        .endm

| the AES call itself, control[] already set: -> d0 = int_out[0], sign-extended
aes_trap:
        lea     aes_pb(%pc),%a0
        lea     aes_control(%pc),%a1
        move.l  %a1,(%a0)+
        lea     aes_global(%pc),%a1
        move.l  %a1,(%a0)+
        lea     aes_intin(%pc),%a1
        move.l  %a1,(%a0)+
        lea     aes_intout(%pc),%a1
        move.l  %a1,(%a0)+
        lea     aes_addrin(%pc),%a1
        move.l  %a1,(%a0)+
        lea     aes_addrout(%pc),%a1
        move.l  %a1,(%a0)
        lea     aes_pb(%pc),%a0
        move.l  %a0,%d1
        move.l  #0xc8,%d0
        trap    #2
        move.w  aes_intout(%pc),%d0
        ext.l   %d0
        rts

        .globl  appl_init               | long appl_init(void): the application id, -1 on failure
appl_init:
        ctl     10, 0, 1, 0, 0
        bra     aes_trap

        .globl  menu_register           | long menu_register(long apid, const char *title): the Desk menu slot 0-5, -1 none
menu_register:
        ctl     35, 1, 1, 1, 0
        lea     aes_intin(%pc),%a0
        move.w  6(%sp),(%a0)            | apid (low word)
        lea     aes_addrin(%pc),%a0
        move.l  8(%sp),(%a0)            | title
        bra     aes_trap

        .globl  evnt_multi              | long evnt_multi(long flags, long ms, short msg[8]): the events that happened
evnt_multi:
        ctl     25, 16, 7, 1, 0
        lea     aes_intin(%pc),%a0
        moveq   #15,%d0
1:      clr.w   (%a0)+                  | every button, rectangle and count field 0
        dbra    %d0,1b
        lea     aes_intin(%pc),%a0
        move.w  6(%sp),(%a0)            | ev_mflags
        move.w  10(%sp),28(%a0)         | ev_mtlocount: the delay's low word
        move.w  8(%sp),30(%a0)          | ev_mthicount: its high word
        lea     aes_addrin(%pc),%a0
        move.l  12(%sp),(%a0)           | ev_mmgpbuff
        bra     aes_trap

        .globl  evnt_timer              | long evnt_timer(long ms)
evnt_timer:
        ctl     24, 2, 1, 0, 0
        lea     aes_intin(%pc),%a0
        move.w  6(%sp),(%a0)            | low word
        move.w  4(%sp),2(%a0)           | high word
        bra     aes_trap

        .globl  graf_mkstate            | long graf_mkstate(short out[4]): out = mouse x, y, buttons, shift keys
graf_mkstate:
        ctl     79, 0, 5, 0, 0
        bra.s   out4

        .globl  graf_handle             | long graf_handle(short out[4]): the VDI handle; out = wchar, hchar, wbox, hbox
graf_handle:
        ctl     77, 0, 5, 0, 0
out4:   bsr     aes_trap
        move.l  4(%sp),%a0
        lea     aes_intout+2(%pc),%a1
        move.w  (%a1)+,(%a0)+
        move.w  (%a1)+,(%a0)+
        move.w  (%a1)+,(%a0)+
        move.w  (%a1)+,(%a0)+
        rts

        .globl  wind_update             | long wind_update(long mode): 1 BEG_UPDATE, 0 END_UPDATE, 3 BEG_MCTRL, 2 END_MCTRL
wind_update:
        ctl     107, 1, 1, 0, 0
        lea     aes_intin(%pc),%a0
        move.w  6(%sp),(%a0)
        bra     aes_trap

| ---- XBIOS (trap #14) and BIOS (trap #13) beyond crt0.S's ----

        .globl  xb_physbase             | long xb_physbase(void): the displayed screen
xb_physbase:
        move.w  #2,-(%sp)
        bra.s   xb0

        .globl  xb_getrez               | long xb_getrez(void): 0 low, 1 medium, 2 high
xb_getrez:
        move.w  #4,-(%sp)
        bra.s   xb0

        .globl  xb_kbdvbase             | long xb_kbdvbase(void): the keyboard/MIDI vector table
xb_kbdvbase:
        move.w  #34,-(%sp)
        bra.s   xb0

        .globl  xb_vsync                | long xb_vsync(void): wait for the next vertical blank
xb_vsync:
        move.w  #37,-(%sp)
xb0:    trap    #14
        addq.l  #2,%sp
        rts

        .globl  xb_iorec                | long xb_iorec(long dev): the device's IOREC (1 = keyboard)
xb_iorec:
        move.w  6(%sp),-(%sp)
        move.w  #14,-(%sp)
        trap    #14
        addq.l  #4,%sp
        rts

        .globl  xb_setcolor             | long xb_setcolor(long index, long color): the old color; color -1 reads only
xb_setcolor:
        move.w  10(%sp),-(%sp)          | color (low word)
        move.w  8(%sp),-(%sp)           | index (low word)
        move.w  #7,-(%sp)
        trap    #14
        addq.l  #6,%sp
        rts

        .globl  xb_keytbl               | long xb_keytbl(long unshift, long shift, long caps): -> {unshift, shift, caps}
xb_keytbl:                              | pointers to the three 128-byte tables; -1 keeps a table
        move.l  12(%sp),-(%sp)          | caps
        move.l  12(%sp),-(%sp)          | shift
        move.l  12(%sp),-(%sp)          | unshift
        move.w  #16,-(%sp)
        trap    #14
        lea     14(%sp),%sp
        rts

        .globl  bi_kbshift              | long bi_kbshift(long mode): the shift-key state byte; mode -1 reads only
bi_kbshift:
        move.w  6(%sp),-(%sp)
        move.w  #11,-(%sp)
        trap    #13
        addq.l  #4,%sp
        rts

        .bss
        .balign 4
aes_pb:         .space  24
aes_addrin:     .space  8
aes_addrout:    .space  4
aes_control:    .space  10
aes_global:     .space  30
aes_intin:      .space  32
aes_intout:     .space  14
        .balign 2
