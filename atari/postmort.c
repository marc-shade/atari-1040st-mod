/*
 * POSTMORT.TOS: report the crash TOS recorded when it last showed bombs.
 *
 * On an exception TOS saves the CPU state from $380: the magic $12345678,
 * D0-D7, A0-A7, the exception number, USP and 16 words of supervisor stack
 * (the 68000 exception frame: for a bus or address error that holds the
 * access address, the instruction register, SR and PC). A warm reset keeps it.
 * This copies $380..$3EB (108 bytes) in supervisor mode, then prints it to the
 * screen, writes it to the output file (default C:\POSTMORT.TXT) and sends it
 * through the SidecarTridge debug window as "M <text>" lines. It also prints
 * the TOS version from the OS header ($4F2).
 *
 * Command line: [OUTPATH] [quiet]   quiet = no debug window output.
 * Exit code: 1 when a crash record is present, 0 when not.
 *
 * Gaps / not covered: the layout is the documented TOS 1.x one, checked in
 * Hatari with EmuTOS, not on every ROM; a cold power-on clears the record.
 */
typedef unsigned char u8;
typedef unsigned short u16;
typedef unsigned long u32;
typedef long i32;

extern i32 gd_cconws(const char *s);
extern i32 gd_fcreate(const char *name, i32 attr);
extern i32 gd_fwrite(i32 handle, i32 count, const void *buf);
extern i32 gd_fclose(i32 handle);
extern i32 xb_supexec(i32 (*fn)(void));
extern void dbg_putc(i32 c);

static u32 rec[27];
static u16 tosver;
static char text[1024];
static char *tp;

static i32 grab(void)
{
    volatile u32 *src = (volatile u32 *)0x380;
    volatile u32 *sysbase = (volatile u32 *)0x4f2;
    u16 i;
    for (i = 0; i < 27; i++) rec[i] = src[i];
    tosver = *(volatile u16 *)(*sysbase + 2);
    return 0;
}

static void ch(char c) { if (tp < text + sizeof text - 1) *tp++ = c; }
static void str(const char *s) { while (*s) ch(*s++); }
static void hex(u32 v, u16 digits)
{
    static const char hx[] = "0123456789ABCDEF";
    while (digits) { digits--; ch(hx[(v >> (digits * 4)) & 15]); }
}

/* No pointer tables: they would need relocation, and these programs carry none. */
static void regname(u16 i) { ch(i < 8 ? 'D' : 'A'); ch((char)('0' + (i & 7))); }

i32 main(const u8 *cmd)
{
    char outpath[64];
    u16 i, n = cmd[0], k = 0, quiet = 0, start;
    i32 fh;

    /* tokens: an optional path, an optional "quiet" */
    for (i = 1; i <= n && i < 127; ) {
        while (i <= n && cmd[i] == ' ') i++;
        start = i;
        while (i <= n && cmd[i] != ' ') i++;
        if (i - start == 5 && cmd[start] == 'q' && cmd[start + 1] == 'u') { quiet = 1; continue; }
        if (i > start && k == 0) {
            u16 j;
            for (j = start; j < i && k < 63; j++) outpath[k++] = (char)cmd[j];
        }
    }
    outpath[k] = 0;
    if (!k) { const char *d = "C:\\POSTMORT.TXT"; while (*d) outpath[k++] = *d++; outpath[k] = 0; }

    xb_supexec(grab);
    tp = text;
    str("POSTMORT TOS "); hex(tosver, 4); str("\r\n");
    if (rec[0] != 0x12345678UL) {
        str("no crash record at $380 (magic ");
        hex(rec[0], 8);
        str(")\r\n");
    } else {
        str("exception "); hex(rec[17] >> 24, 2); str(" (2 bus, 3 address, 4 illegal)  USP "); hex(rec[18], 8); str("\r\n");
        for (i = 0; i < 16; i++) {
            regname(i); ch('='); hex(rec[1 + i], 8);
            str((i % 4) == 3 ? "\r\n" : " ");
        }
        str("SSP frame:");
        for (i = 19; i < 27; i++) { ch(' '); hex(rec[i], 8); }
        str("\r\n");
    }
    str("raw");
    for (i = 0; i < 27; i++) { ch(' '); hex(rec[i], 8); }
    str("\r\n");
    *tp = 0;
    gd_cconws(text);

    if (!quiet) {
        for (tp = text; *tp; tp++) {
            if (*tp == '\r') continue;
            if (tp == text || tp[-1] == '\n') { dbg_putc('M'); dbg_putc(' '); }
            dbg_putc((u8)*tp);
        }
    }

    fh = gd_fcreate(outpath, 0);
    if (fh >= 0) {
        u32 len = 0;
        while (text[len]) len++;
        gd_fwrite(fh, (i32)len, text);
        gd_fclose(fh);
    }
    return rec[0] == 0x12345678UL ? 1 : 0;
}
