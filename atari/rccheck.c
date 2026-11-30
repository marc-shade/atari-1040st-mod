/*
 * RCCHECK.TOS: the transport check of ST computer use, run once on the real ST in DevOps [G] mode (GEMDRIVE as D:).
 *
 * It answers the spec's first risk: does the ST see a file the host just wrote through the cartridge, and is a
 * 32,000-byte write (one screenshot) through GEMDRIVE fast enough?
 *   1. reads the first 64 bytes of D:\REMOTE\CHECK.IN; seen=1 only when they are the known pattern
 *      (byte i = (i * 7 + 3) & 0xFF, the same definition as CHECK_PATTERN in scripts/remote.py)
 *   2. writes D:\REMOTE\CHECK.BIG, 32,000 bytes in 4,000-byte chunks, timed with the 200 Hz counter at $4BA (read in
 *      supervisor mode through Supexec), then reads it back in 4,000-byte chunks, timed the same way, compares it with
 *      what was written and deletes it
 *   3. writes "seen=<0|1> write_ms=<n> read_ms=<n> big=<word>" and "\r\n" to D:\REMOTE\CHECK.OUT in place: an
 *      existing CHECK.OUT is deleted, CHECK.OUT is created, the line written in one Fwrite, the file closed. No
 *      temporary name and no Frename: GEMDRIVE v1.1.0 never passes a Frename on D: to the cartridge (its drive test
 *      reads a4, which Frename does not set; seen in Hatari with the real ROM image, 2026-11-29), so a rename on D:
 *      never happens. The host knows the file is complete by its line end (remote.py parse_check_out). big is "ok",
 *      or the step that failed: nomem, create, write, close, open, read, differs, delete. A time that was not
 *      measured is 0. A CHECK.TMP left by an older RCCHECK (which wrote CHECK.TMP, then renamed it) is deleted at
 *      start.
 *   4. shows the same line and waits for a key.
 * Exit code: 0 when seen=1 and big=ok, 1 when not, 2 when CHECK.OUT could not be written.
 *
 * GEMDRIVE v1.1.0 rules kept: every path handed to Fopen/Fcreate/Fdelete sits in a 256-byte zero-padded
 * buffer, reads and writes are at most 4,000 bytes and even-sized, no Fseek, the Fclose result counts.
 *
 * Gaps / not covered: the 200 Hz counter gives 5 ms steps, so each time is +-5 ms. In Hatari (test_remote_hatari.py)
 * the times are emulated, not GEMDRIVE's; only the real ST gives the numbers the spec asks for. The run measures one
 * write and one read, not a spread.
 */
typedef unsigned char u8;
typedef unsigned short u16;
typedef unsigned long u32;
typedef long i32;

extern i32 gd_cconws(const char *s);
extern i32 gd_cnecin(void);
extern i32 gd_fopen(const char *name, i32 mode);
extern i32 gd_fread(i32 handle, i32 count, void *buf);
extern i32 gd_fcreate(const char *name, i32 attr);
extern i32 gd_fwrite(i32 handle, i32 count, const void *buf);
extern i32 gd_fclose(i32 handle);
extern i32 gd_fdelete(const char *name);
extern i32 gd_malloc(i32 size);
extern i32 xb_supexec(i32 (*fn)(void));

#define BIG 32000UL
#define CHUNK 4000UL
#define IN_SIZE 64

static char path[256];
static u8 inbuf[IN_SIZE];
static u8 *big, *back;                 /* Malloc'ed: 64,000 bytes of bss would put the small variables out of
                                          the 16-bit PC-relative reach of the code */
static char line[80];
static u32 hz_now;

/* _hz_200, the 200 Hz counter: supervisor-only, so read through Supexec */
static i32 sv_hz(void)
{
    u32 v;
    __asm__ volatile ("move.l 0x4ba.w,%0" : "=d"(v));
    hz_now = v;
    return 0;
}
static u32 hz(void) { xb_supexec(sv_hz); return hz_now; }

/* a GEMDRIVE path: the whole 256-byte buffer is readable and zero past the name */
static const char *at(char *buf, const char *s)
{
    int i = 0;
    while (i < 255 && s[i]) { buf[i] = s[i]; i++; }
    while (i < 256) buf[i++] = 0;
    return buf;
}

static char *put_str(char *p, const char *s) { while (*s) *p++ = *s++; return p; }

static char *put_num(char *p, u32 v)
{
    char t[12];
    int n = 0;
    if (v == 0) t[n++] = '0';
    while (v) { t[n++] = (char)('0' + v % 10); v /= 10; }
    while (n) *p++ = t[--n];
    return p;
}

/* step 1: the host's 64 bytes. Exactly 64 are asked for: GEMDRIVE v1.1.0's answer to a read past the end of a file
   is not established, so a longer request could misreport a good file. Anything after them is not looked at. */
static int seen_in(void)
{
    i32 fh = gd_fopen(at(path, "D:\\REMOTE\\CHECK.IN"), 0), n, c;
    int i;
    if (fh < 0) return 0;
    n = gd_fread(fh, IN_SIZE, inbuf);
    c = gd_fclose(fh);
    if (n != IN_SIZE || c < 0) return 0;
    for (i = 0; i < IN_SIZE; i++)
        if (inbuf[i] != (u8)((i * 7 + 3) & 0xFF)) return 0;
    return 1;
}

/* step 2: one timed write and one timed read-back of 32,000 bytes; -> "ok" or the step that failed */
static const char *big_check(u32 *write_ms, u32 *read_ms)
{
    const char *bad = 0;
    i32 fh, c;
    u32 off, t0;
    big = (u8 *)gd_malloc((i32)(2 * BIG));
    *write_ms = *read_ms = 0;
    if ((i32)big <= 0) return "nomem";
    back = big + BIG;
    for (off = 0; off < BIG; off++) big[off] = (u8)(off + (off >> 8));   /* no two 4,000-byte chunks alike */

    t0 = hz();
    fh = gd_fcreate(at(path, "D:\\REMOTE\\CHECK.BIG"), 0);
    if (fh < 0) return "create";
    for (off = 0; off < BIG && !bad; off += CHUNK)
        if (gd_fwrite(fh, (i32)CHUNK, big + off) != (i32)CHUNK) bad = "write";
    c = gd_fclose(fh);                 /* GEMDRIVE may write at the close: its error counts */
    if (!bad && c < 0) bad = "close";
    *write_ms = (hz() - t0) * 5;

    if (!bad) {
        t0 = hz();
        fh = gd_fopen(at(path, "D:\\REMOTE\\CHECK.BIG"), 0);
        if (fh < 0) bad = "open";
        else {
            for (off = 0; off < BIG && !bad; off += CHUNK)
                if (gd_fread(fh, (i32)CHUNK, back + off) != (i32)CHUNK) bad = "read";
            c = gd_fclose(fh);
            if (!bad && c < 0) bad = "close";
            *read_ms = (hz() - t0) * 5;
        }
    }
    if (!bad)
        for (off = 0; off < BIG; off++)
            if (back[off] != big[off]) { bad = "differs"; break; }
    if (gd_fdelete(at(path, "D:\\REMOTE\\CHECK.BIG")) < 0 && !bad) bad = "delete";
    return bad ? bad : "ok";
}

/* step 3: the answer, written in place; the host waits for its line end */
static i32 write_out(const char *text, i32 n)
{
    i32 fh, w, c;
    gd_fdelete(at(path, "D:\\REMOTE\\CHECK.OUT"));    /* an answer from an earlier run */
    fh = gd_fcreate(path, 0);
    if (fh < 0) return fh;
    w = gd_fwrite(fh, n, text);
    c = gd_fclose(fh);
    if (w != n) return w < 0 ? w : -1;
    return c < 0 ? c : 0;
}

i32 main(const u8 *cmd)
{
    u32 write_ms, read_ms;
    int seen;
    const char *bigrc;
    char *p;
    i32 n, rc;
    (void)cmd;
    gd_cconws("RCCHECK: transport check, D:\\REMOTE\\\r\n");
    gd_fdelete(at(path, "D:\\REMOTE\\CHECK.TMP"));     /* left by an older RCCHECK, which renamed it */
    seen = seen_in();
    bigrc = big_check(&write_ms, &read_ms);
    p = line;
    p = put_str(p, "seen=");
    *p++ = (char)('0' + seen);
    p = put_str(p, " write_ms=");
    p = put_num(p, write_ms);
    p = put_str(p, " read_ms=");
    p = put_num(p, read_ms);
    p = put_str(p, " big=");
    p = put_str(p, bigrc);
    if ((p - line) & 1) *p++ = ' ';    /* "\r\n" keeps the length even: GEMDRIVE writes even counts only */
    p = put_str(p, "\r\n");
    *p = 0;
    n = (i32)(p - line);
    gd_cconws(line);
    rc = write_out(line, n);
    if (rc < 0) {
        gd_cconws("RCCHECK: D:\\REMOTE\\CHECK.OUT not written\r\n");
        rc = 2;
    } else
        rc = (seen && bigrc[0] == 'o') ? 0 : 1;
    gd_cconws("press a key\r\n");
    gd_cnecin();
    return rc;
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
