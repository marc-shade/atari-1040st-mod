| dlist_sys.S: the GEMDOS stubs DLIST.TOS (dlist.c) needs beyond crt0.S's. Same convention as crt0.S: every
| C-visible argument is a 32-bit stack long; the low word is passed where GEMDOS takes a word.

        .text
        .globl  dl_fsfirst              | long dl_fsfirst(const char *spec, long attr)
dl_fsfirst:
        move.w  10(%sp),-(%sp)          | attr (low word)
        move.l  6(%sp),-(%sp)           | spec
        move.w  #0x4e,-(%sp)
        trap    #1
        addq.l  #8,%sp
        rts

        .globl  dl_fsnext               | long dl_fsnext(void)
dl_fsnext:
        move.w  #0x4f,-(%sp)
        trap    #1
        addq.l  #2,%sp
        rts

        .globl  dl_fgetdta              | long dl_fgetdta(void): the DTA address
dl_fgetdta:
        move.w  #0x2f,-(%sp)
        trap    #1
        addq.l  #2,%sp
        rts

        .globl  dl_dfree                | long dl_dfree(void *buf, long drive): 0 current, 1 A:, ...
dl_dfree:
        move.w  10(%sp),-(%sp)          | drive (low word)
        move.l  6(%sp),-(%sp)           | buf
        move.w  #0x36,-(%sp)
        trap    #1
        addq.l  #8,%sp
        rts

        .globl  dl_dcreate              | long dl_dcreate(const char *path)
dl_dcreate:
        move.l  4(%sp),-(%sp)
        move.w  #0x39,-(%sp)
        trap    #1
        addq.l  #6,%sp
        rts

        .globl  dl_ddelete              | long dl_ddelete(const char *path)
dl_ddelete:
        move.l  4(%sp),-(%sp)
        move.w  #0x3a,-(%sp)
        trap    #1
        addq.l  #6,%sp
        rts

        .globl  dl_dgetpath             | long dl_dgetpath(char *buf, long drive): 0 current, 1 A:, ...
dl_dgetpath:
        move.w  10(%sp),-(%sp)          | drive (low word)
        move.l  6(%sp),-(%sp)           | buf
        move.w  #0x47,-(%sp)
        trap    #1
        addq.l  #8,%sp
        rts

        .globl  dl_fattrib              | long dl_fattrib(const char *name, long flag, long attr)
dl_fattrib:
        move.w  14(%sp),-(%sp)          | attr (low word)
        move.w  12(%sp),-(%sp)          | flag (low word)
        move.l  8(%sp),-(%sp)           | name
        move.w  #0x43,-(%sp)
        trap    #1
        lea     10(%sp),%sp
        rts

        .globl  dl_fdatime              | long dl_fdatime(void *buf, long handle, long flag): flag 0 get, 1 set
dl_fdatime:
        move.w  14(%sp),-(%sp)          | flag (low word)
        move.w  12(%sp),-(%sp)          | handle (low word)
        move.l  8(%sp),-(%sp)           | buf
        move.w  #0x57,-(%sp)
        trap    #1
        lea     10(%sp),%sp
        rts
