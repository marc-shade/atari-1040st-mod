| studio_sys.S: GEMDOS calls only STUDIO.PRG makes (build.sh links <program>_sys.S after crt0). They live here,
| not in crt0.S, because stprobe_sys.S defines its own gd_dgetdrv.

        .text
        .globl  gd_dgetdrv              | long gd_dgetdrv(void): 0 = A:
gd_dgetdrv:
        move.w  #0x19,-(%sp)
        trap    #1
        addq.l  #2,%sp
        rts

        .globl  gd_dgetpath             | long gd_dgetpath(char *buf, long drive): 0 = current drive, 1 = A:
gd_dgetpath:
        move.w  10(%sp),-(%sp)          | drive (low word)
        move.l  6(%sp),-(%sp)           | buf
        move.w  #0x47,-(%sp)
        trap    #1
        addq.l  #8,%sp
        rts
