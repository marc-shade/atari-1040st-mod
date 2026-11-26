/*
 * REMOTE.ACC: the ST side of ST computer use (spec docs/superpowers/specs/2026-11-26-st-computer-use-design.md,
 * protocol in docs/superpowers/plans/2026-11-26-st-computer-use.md). A desk accessory loaded from the boot floppy's
 * root; the host drives it through files in D:\REMOTE\ (the cartridge's GEMDRIVE folder in DevOps [G] mode).
 *
 * Start: appl_init, menu_register("  Remote"), then the ROM check, once: CRC-32 of the 192 KB at $FC0000.
 *   inject = rom   when the CRC is $D331AF30 (Marc's TOS 1.00, whose private keyboard routine later tasks call)
 *            ring  else, when Iorec(1) returns a sane keyboard record
 *            none  else
 * Loop: evnt_multi(MU_TIMER | MU_MESAG, 200 ms) for ever (a zero delay misbehaves on TOS 1.00). After each return,
 * in accessory context (never from an interrupt), D:\REMOTE\CMD.TXT is opened; a batch whose session and seq differ
 * from the last one run is run, and ACK.TXT is written:
 *   RC1 <session> <seq> ok|err <mouse x> <mouse y> <rez>
 *   [E <command index, 1-based> <reason word>]                      (the first command that failed; none after it run)
 *   [V REMOTE 1 rom=<crc> inject=rom|ring|none menu=<id> shift=<Kbshift, 2 hex> buttons=<mouse buttons held>]
 *                                                                    (after hello)
 * ACK.TXT is written as ACK.TMP, then an old ACK.TXT is deleted (GEMDOS rename refuses an existing name), then
 * ACK.TMP is renamed. An odd-sized ACK gets one space before its last "\r\n" (GEMDRIVE writes even counts only).
 * Commands in this version: hello (rewrite KEYTBL.BIN: Keytbl's unshifted, shifted and Caps Lock tables, 128 bytes
 * each). Anything else: err, "E <i> unknown". A header that is not "RC1 <8 hex> <decimal> ..." is ignored.
 *
 * GEMDRIVE v1.1.0 rules kept: every path handed to Fopen/Fcreate/Fdelete/Frename sits in a 256-byte zero-padded
 * buffer, reads and writes are even-sized and at most 4,000 bytes, no Fseek, the Fclose result counts.
 * Files written: only D:\REMOTE\ACK.TXT, ACK.TMP and KEYTBL.BIN.
 *
 * Gaps / not covered: the batch header's count and sum are not checked yet, a batch already there when the
 * accessory starts is run, and a batch longer than BATCH bytes is cut (the plan's Task 3 adds those rules). CMD.TXT is
 * read with one Fread of BATCH bytes, more than the file holds: GEMDRIVE v1.1.0's answer to a read past the end of
 * a file is not established (rccheck.c), so only the real ST shows whether that is safe. Desk menu clicks (AC_OPEN)
 * are ignored. Tested in Hatari only (atari/test_remote_hatari.py), with Hatari's GEMDOS drive standing in for
 * GEMDRIVE; the "ring" and "none" answers are not reached on Marc's ROM.
 */
typedef unsigned char u8;
typedef unsigned short u16;
typedef unsigned long u32;
typedef long i32;
typedef short i16;

extern i32 appl_init(void);
extern i32 menu_register(i32 apid, const char *title);
extern i32 evnt_multi(i32 flags, i32 ms, i16 *msg);
extern i32 graf_mkstate(i16 *out);
extern i32 gd_fopen(const char *name, i32 mode);
extern i32 gd_fread(i32 handle, i32 count, void *buf);
extern i32 gd_fcreate(const char *name, i32 attr);
extern i32 gd_fwrite(i32 handle, i32 count, const void *buf);
extern i32 gd_fclose(i32 handle);
extern i32 gd_fdelete(const char *name);
extern i32 gd_frename(const char *old, const char *new_name);
extern i32 xb_supexec(i32 (*fn)(void));
extern i32 xb_keytbl(i32 unshift, i32 shift, i32 caps);
extern i32 xb_iorec(i32 dev);
extern i32 xb_getrez(void);
extern i32 bi_kbshift(i32 mode);
extern i32 sv_readable(i32 addr, i32 word);

#define VERSION "1"
#define MU_MESAG 0x10
#define MU_TIMER 0x20
#define POLL_MS 200
#define ROM_BASE 0xFC0000UL
#define ROM_SIZE 0x30000UL             /* 192 KB */
#define ROM_CRC 0xD331AF30UL           /* Marc's TOS 1.00 (1040ST, dumped 2026-10-25) */
#define BATCH 2048                     /* CMD.TXT bytes read: even, under GEMDRIVE's 4,000-byte limit */

static char path[256], path2[256];
static char cmdbuf[BATCH + 2];
static char ack[256];
static u8 keytbl[384];
static u32 crc_table[256];
static u32 rom_crc;
static int inject;                     /* 0 none, 1 ring, 2 rom (an index: a pointer in .data would need a
                                          relocation, which this position-independent program does not get) */
static i32 menu_id = -1;
static char last_session[9];
static u32 last_seq;
static int have_last;

/* a GEMDRIVE path: the whole 256-byte buffer is readable and zero past the name */
static const char *at(char *buf, const char *s)
{
    int i = 0;
    while (i < 255 && s[i]) { buf[i] = s[i]; i++; }
    while (i < 256) buf[i++] = 0;
    return buf;
}

static char *put_str(char *p, const char *s) { while (*s) *p++ = *s++; return p; }

static char *put_num(char *p, i32 v)
{
    char t[12];
    int n = 0;
    if (v < 0) { *p++ = '-'; v = -v; }
    if (v == 0) t[n++] = '0';
    while (v) { t[n++] = (char)('0' + v % 10); v /= 10; }
    while (n) *p++ = t[--n];
    return p;
}

static char *put_hex(char *p, u32 v, int digits)
{
    while (digits--) *p++ = "0123456789abcdef"[(v >> (digits * 4)) & 15];
    return p;
}

/* ---- the ROM check (supervisor mode, through Supexec: a machine without ROM at $FC0000 bus-errors there) ---- */

static i32 sv_rom_crc(void)
{
    u32 c, i, k;
    const u8 *p = (const u8 *)ROM_BASE;
    rom_crc = 0;
    if (!sv_readable((i32)ROM_BASE, 1) || !sv_readable((i32)(ROM_BASE + ROM_SIZE - 2), 1)) return 0;
    for (i = 0; i < 256; i++) {
        c = i;
        for (k = 0; k < 8; k++) c = (c & 1) ? 0xedb88320UL ^ (c >> 1) : c >> 1;
        crc_table[i] = c;
    }
    c = 0xffffffffUL;
    for (i = 0; i < ROM_SIZE; i++) c = crc_table[(c ^ p[i]) & 0xff] ^ (c >> 8);
    rom_crc = c ^ 0xffffffffUL;
    return 0;
}

/* Iorec(1): buffer pointer, then words size, head, tail, low and high water marks */
static int iorec_sane(void)
{
    const u8 *r = (const u8 *)xb_iorec(1);
    u32 buf;
    u16 size, head, tail;
    if (!r || ((u32)r & 1) || (u32)r >= 0x400000UL) return 0;
    buf = *(const u32 *)r;
    size = *(const u16 *)(r + 4);
    head = *(const u16 *)(r + 6);
    tail = *(const u16 *)(r + 8);
    return buf && !(buf & 1) && buf < 0x400000UL && size >= 4 && !(size & 3) && head < size && tail < size;
}

/* ---- hello ---- */

/* Keytbl's three table pointers, copied in supervisor mode: the tables may sit in ROM, and user-mode reads of ROM
   are not relied on */
static const u32 *keytab;

static i32 sv_copy_keytbl(void)
{
    int i, k;
    for (k = 0; k < 3; k++)
        for (i = 0; i < 128; i++) keytbl[k * 128 + i] = ((const u8 *)keytab[k])[i];
    return 0;
}

/* KEYTBL.BIN: the three tables Keytbl points at, 384 bytes; 0 when written */
static int write_keytbl(void)
{
    i32 fh, w, c;
    keytab = (const u32 *)xb_keytbl(-1, -1, -1);
    xb_supexec(sv_copy_keytbl);
    gd_fdelete(at(path, "D:\\REMOTE\\KEYTBL.BIN"));    /* Fcreate's truncation is not relied on */
    fh = gd_fcreate(path, 0);
    if (fh < 0) return -1;
    w = gd_fwrite(fh, sizeof keytbl, keytbl);
    c = gd_fclose(fh);
    return (w == (i32)sizeof keytbl && c >= 0) ? 0 : -1;
}

static char *put_version(char *p)
{
    i16 ms[4];
    i32 sh = bi_kbshift(-1);
    graf_mkstate(ms);
    p = put_str(p, "V REMOTE " VERSION " rom=");
    p = put_hex(p, rom_crc, 8);
    p = put_str(p, " inject=");
    p = put_str(p, inject == 2 ? "rom" : inject == 1 ? "ring" : "none");
    p = put_str(p, " menu=");
    p = put_num(p, menu_id);
    p = put_str(p, " shift=");
    p = put_hex(p, (u32)sh & 0xff, 2);
    p = put_str(p, " buttons=");
    p = put_num(p, (ms[2] & 1) + ((ms[2] >> 1) & 1));
    return put_str(p, "\r\n");
}

/* ---- the batch ---- */

static int is_hex(char c) { return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'); }

/* the line starting at s equals word (the line ends at '\r', '\n' or the end of the batch) */
static int line_is(const char *s, const char *word)
{
    while (*word) if (*s++ != *word++) return 0;
    return *s == '\r' || *s == '\n' || *s == 0;
}

static i32 write_ack(const char *text, i32 n)
{
    i32 fh, w, c;
    gd_fdelete(at(path, "D:\\REMOTE\\ACK.TMP"));       /* a leftover from a write that stopped half way */
    fh = gd_fcreate(path, 0);
    if (fh < 0) return fh;
    w = gd_fwrite(fh, n, text);
    c = gd_fclose(fh);
    if (w != n) return w < 0 ? w : -1;
    if (c < 0) return c;
    gd_fdelete(at(path2, "D:\\REMOTE\\ACK.TXT"));      /* Frename will not replace an existing name */
    return gd_frename(at(path, "D:\\REMOTE\\ACK.TMP"), path2);
}

/* one look at CMD.TXT: run it when it is a batch not run before */
static void poll(void)
{
    i32 fh, n, c;
    char *s, *p, *session;
    u32 seq = 0;
    int i, idx, err = 0, hello = 0;
    const char *why = 0;
    i16 ms[4];

    fh = gd_fopen(at(path, "D:\\REMOTE\\CMD.TXT"), 0);
    if (fh < 0) return;
    n = gd_fread(fh, BATCH, cmdbuf);
    c = gd_fclose(fh);
    if (n < 0 || c < 0) return;
    cmdbuf[n] = 0;

    /* "RC1 <session:8 hex> <seq:decimal> ...": count and sum are Task 3's */
    s = cmdbuf;
    if (n < 15 || s[0] != 'R' || s[1] != 'C' || s[2] != '1' || s[3] != ' ') return;
    session = s + 4;
    for (i = 0; i < 8; i++) if (!is_hex(session[i])) return;
    if (session[8] != ' ') return;
    p = session + 9;
    if (*p < '0' || *p > '9') return;
    for (i = 0; *p >= '0' && *p <= '9'; i++, p++) {
        if (i == 9) return;
        seq = seq * 10 + (u32)(*p - '0');
    }
    if (*p != ' ' && *p != '\r' && *p != '\n') return;
    if (have_last && seq == last_seq) {
        for (i = 0; i < 8 && session[i] == last_session[i]; i++) ;
        if (i == 8) return;                                /* already run */
    }
    for (i = 0; i < 8; i++) last_session[i] = session[i];
    last_seq = seq;
    have_last = 1;

    while (*p && *p != '\n') p++;                         /* past the header line */
    for (idx = 1; *p && !err; idx++) {
        p++;
        if (!*p) break;
        if (*p == '\r' || *p == '\n') { idx--; continue; } /* an empty line is not a command */
        if (line_is(p, "hello")) {
            if (write_keytbl() < 0) { err = idx; why = "keytbl"; }
            else hello = 1;
        } else {
            err = idx;
            why = "unknown";
        }
        while (*p && *p != '\n') p++;
    }

    graf_mkstate(ms);
    p = put_str(ack, "RC1 ");
    for (i = 0; i < 8; i++) *p++ = session[i];
    *p++ = ' ';
    p = put_num(p, (i32)seq);
    p = put_str(p, err ? " err " : " ok ");
    p = put_num(p, ms[0]);
    *p++ = ' ';
    p = put_num(p, ms[1]);
    *p++ = ' ';
    p = put_num(p, xb_getrez());
    p = put_str(p, "\r\n");
    if (err) {
        p = put_str(p, "E ");
        p = put_num(p, err);
        *p++ = ' ';
        p = put_str(p, why);
        p = put_str(p, "\r\n");
    }
    if (hello) p = put_version(p);
    if ((p - ack) & 1) { p[-2] = ' '; p[-1] = '\r'; *p++ = '\n'; }   /* even length: a space before the last \r\n */
    write_ack(ack, (i32)(p - ack));
}

i32 main(const u8 *basepage)
{
    i16 msg[8];
    i32 apid;
    (void)basepage;
    apid = appl_init();
    menu_id = menu_register(apid, "  Remote");
    xb_supexec(sv_rom_crc);
    if (rom_crc == ROM_CRC) inject = 2;
    else if (iorec_sane()) inject = 1;
    for (;;) {
        evnt_multi(MU_TIMER | MU_MESAG, POLL_MS, msg);
        poll();
    }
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
