/*
 * GDSHIM.PRG: Hatari test helper for REMOTE.ACC, run from the test floppy's AUTO folder. Installs the trap #1 hook
 * of gdbugs_sys.S (the GEMDOS calls DevOps GEMDRIVE v1.1.0 gets wrong refused: Fseek, Fread over 4,096 bytes, Fread
 * of an odd count) and stays resident with Ptermres, so everything that runs after it, the accessory included,
 * meets those refusals the way it would meet the card's bugs. GDBUGS.TOS does the same for one program it starts.
 * Not installed on the card or on Marc's boot floppy.
 *
 * Gaps / not covered: see gdbugs_sys.S (any handle is affected, floppy files included; the device's own failure
 * modes are not reproduced). It keeps its whole memory, crt0.S's 12 KB of stacks included, which costs the test
 * machine that much RAM. The refusal counts are kept but nothing reads them back.
 */
typedef unsigned char u8;
typedef long i32;

extern i32 gd_cconws(const char *s);
extern void gd_ptermres(i32 keep, i32 code);
extern i32 xb_supexec(i32 (*fn)(void));
extern i32 gb_install(void);

i32 main(const u8 *cmd)
{
    const u8 *bp = cmd - 0x80;          /* crt0.S hands main the command line, basepage + $80 */
    i32 keep = 0x100 + *(const i32 *)(bp + 12) + *(const i32 *)(bp + 20) + *(const i32 *)(bp + 28);
    xb_supexec(gb_install);
    gd_cconws("GDSHIM: GEMDRIVE v1.1.0 refusals installed\r\n");
    gd_ptermres(keep, 0);               /* does not return */
    return 0;
}

void *memset(void *d, int c, unsigned long n)
{
    u8 *q = (u8 *)d;
    while (n--) *q++ = (u8)c;
    return d;
}

void *memcpy(void *d, const void *s, unsigned long n)
{
    u8 *q = (u8 *)d;
    const u8 *r = (const u8 *)s;
    while (n--) *q++ = *r++;
    return d;
}
