/*
 * RESERVE.PRG: test aid. Run from AUTO, it stays resident holding 192 KB,
 * the RAM a TOS image loaded by RAMTOS/SELTOS takes, so a machine with TOS
 * in ROM (where Hatari's hard disk folder works) has the memory of a RAM
 * TOS setup. Gaps / not covered: RAM TOS lowers phystop instead; programs
 * that size themselves from phystop rather than Malloc(-1) see no change.
 */
typedef long i32;
extern i32 gd_cconws(const char *s);
extern void gd_ptermres(i32 keep, i32 code);

static char hold[196608];
/* volatile so the size is added at run time: a 68000 PC-relative
   displacement cannot reach hold + 192 KB */
static volatile i32 holdsize = sizeof hold;

i32 main(const unsigned char *cmd)
{
    /* the basepage sits 128 bytes before the command line */
    const char *bp = (const char *)cmd - 0x80;
    hold[0] = 1;
    gd_cconws("RESERVE: holding 192 KB\r\n");
    gd_ptermres((i32)(hold - bp) + holdsize, 0);
    return 0;
}
