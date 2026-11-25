/*
 * STIMAGE.TOS: dump the floppy in drive A: of an Atari ST to a raw .ST image.
 *
 * Runs on an ST/STE/Mega under TOS or EmuTOS. Reads with XBIOS Floprd (the
 * ST's own WD1772, which handles 720 KB DD media natively), writes with GEMDOS
 * to any drive (a SidecarTridge GEMDRIVE folder, for one), and reports progress
 * on screen and to the SidecarTridge debug window (a byte read at $FBFF00 + c),
 * so a PC watching the DevOps debug stream can draw the track map live.
 *
 * Command line: [OUTPATH] [quiet] [tracks=N] [sides=N] [spt=N]
 *   OUTPATH defaults to C:\STIMAGE.ST. quiet turns the debug window off.
 *   tracks/sides/spt override what the boot sector says.
 *
 * The dump goes to OUTPATH with its extension replaced by .TMP (C:\STIMAGE.TMP),
 * and only a complete, closed dump replaces OUTPATH (Fdelete, then Frename). An
 * abort or a write error deletes the temporary file, so an earlier OUTPATH is
 * left as it was; a file already at the temporary name is overwritten.
 *
 * Debug stream grammar, one line each, newline terminated:
 *   S                                program started
 *   G <cyls> <sides> <spt> <bps> <src>   geometry; src = bpb | probe | arg
 *   T <cyl> <side> <ok> <spt> <err>  one track done: ok sectors of spt, last error
 *   D <good> <partial> <bad> <bytes> finished (track counts)
 *   E <code> <text>                  error, then exit with that code
 *
 * Exit codes: 0 complete, 1 some sectors unreadable (zero filled), 2 no readable
 * disk, 3 cannot create the output file, 4 write, close or rename error (when
 * only the rename failed, the dump is in the .TMP file), 5 aborted with ESC.
 *
 * Freestanding: no libc. Built by build.sh with m68k-linux-gnu-gcc -m68000
 * -mpcrel plus crt0.S, which also supplies the libgcc helpers for 32-bit math.
 *
 * Gaps / not covered: non-512-byte sectors, sectors outside 1..spt (copy
 * protected tracks), and formats the WD1772 cannot see (Amiga, Mac GCR) are out
 * of reach of Floprd; those need a flux reader.
 */

typedef unsigned char u8;
typedef unsigned short u16;
typedef unsigned long u32;
typedef long i32;

extern i32 gd_cconws(const char *s);
extern i32 gd_cconis(void);
extern i32 gd_cnecin(void);
extern i32 gd_fcreate(const char *name, i32 attr);
extern i32 gd_fwrite(i32 handle, i32 count, const void *buf);
extern i32 gd_fclose(i32 handle);
extern i32 gd_fdelete(const char *name);
extern i32 gd_frename(const char *oldname, const char *newname);
extern i32 xb_floprd(void *buf, i32 dev, i32 sect, i32 track, i32 side, i32 count);
extern void dbg_putc(i32 c);

#define BPS 512
#define MAX_SPT 18
#define MAX_CYLS 84
#define TRACK_TRIES 3
#define SECTOR_TRIES 2

struct geo { u16 cyls; u16 sides; u16 spt; const char *src; };

static u16 trackbuf[(MAX_SPT * BPS) / 2];   /* even address for the DMA */
static u8 quiet;
static char line[128];
static char outpath[128];
static char tmppath[132];

/* OUTPATH with its extension (after the last '.' of the last path component) replaced by .TMP. */
static void make_tmppath(void)
{
    u16 i, dot = 0, n = 0;
    for (i = 0; outpath[i]; i++) {
        tmppath[i] = outpath[i];
        if (outpath[i] == '.') dot = i;
        if (outpath[i] == '\\' || outpath[i] == ':') dot = 0;
    }
    n = dot ? dot : i;
    tmppath[n++] = '.'; tmppath[n++] = 'T'; tmppath[n++] = 'M'; tmppath[n++] = 'P'; tmppath[n] = 0;
    for (i = 0; tmppath[i] && (tmppath[i] | 0x20) == (outpath[i] | 0x20); i++) {}
    if (!tmppath[i] && !outpath[i]) tmppath[n - 1] = 'Q';   /* OUTPATH is a .TMP itself: use .TMQ */
}

/* ---- a tiny string kit, since there is no libc ---- */

static void out(const char *s) { gd_cconws(s); }

static void dbg(const char *s)
{
    if (quiet) return;
    while (*s) dbg_putc((u8)*s++);
}

static char *put_str(char *p, const char *s)
{
    while (*s) *p++ = *s++;
    *p = 0;
    return p;
}

static char *put_num(char *p, u32 v)
{
    char t[12];
    u16 n = 0;
    if (v == 0) t[n++] = '0';
    while (v) { t[n++] = (char)('0' + (v % 10)); v /= 10; }
    while (n) *p++ = t[--n];
    *p = 0;
    return p;
}

static char *put_snum(char *p, i32 v)
{
    if (v < 0) { *p++ = '-'; v = -v; }
    return put_num(p, (u32)v);
}

static u16 starts(const char *s, const char *pre)
{
    while (*pre) { if (*s++ != *pre++) return 0; }
    return 1;
}

static u32 parse_num(const char *s)
{
    u32 v = 0;
    while (*s >= '0' && *s <= '9') { v = v * 10 + (u32)(*s - '0'); s++; }
    return v;
}

/* Byte by byte through volatile: GCC otherwise merges the two loads into one
   word access, which faults on the 68000 when the offset is odd (the BPB
   fields at offsets 11, 19 and so on are). */
static u16 rd16le(const u8 *b)
{
    volatile const u8 *v = b;
    u16 lo = v[0], hi = v[1];
    return (u16)(lo | (hi << 8));
}

/* ---- the drive ---- */

static i32 rd(void *buf, u16 sect, u16 cyl, u16 side, u16 count)
{
    return xb_floprd(buf, 0, sect, cyl, side, count);
}

static i32 rd_retry(void *buf, u16 sect, u16 cyl, u16 side, u16 count, u16 tries)
{
    i32 r = -1;
    u16 t;
    for (t = 0; t < tries && r != 0; t++) r = rd(buf, sect, cyl, side, count);
    return r;
}

/* Geometry from the boot sector's BPB (Intel byte order on the Atari too). */
static u16 bpb_geometry(struct geo *g)
{
    const u8 *b = (const u8 *)trackbuf;
    u16 bps, nsects, spt, sides, per, cyls;
    if (rd_retry(trackbuf, 1, 0, 0, 1, TRACK_TRIES) != 0) return 0;
    bps = rd16le(b + 11);
    nsects = rd16le(b + 19);
    spt = rd16le(b + 24);
    sides = rd16le(b + 26);
    if (bps != BPS || sides < 1 || sides > 2 || spt < 8 || spt > MAX_SPT || nsects < 320) return 0;
    per = (u16)(spt * sides);
    cyls = (u16)(nsects / per);
    if ((u16)(cyls * per) != nsects) cyls++;
    if (cyls < 30 || cyls > MAX_CYLS) return 0;
    g->cyls = cyls;
    g->sides = sides;
    g->spt = spt;
    g->src = "bpb";
    return 1;
}

/* Geometry by trying the drive: highest sector that reads on track 0, then sides, then extra tracks. */
static u16 probe_geometry(struct geo *g)
{
    static const u16 cand[5] = { 18, 11, 10, 9, 8 };
    u16 i, spt = 0, c;
    for (i = 0; i < 5 && spt == 0; i++) {
        if (rd(trackbuf, cand[i], 0, 0, 1) == 0) spt = cand[i];
    }
    if (spt == 0) return 0;
    g->spt = spt;
    g->sides = (rd(trackbuf, 1, 0, 1, 1) == 0) ? 2 : 1;
    if (rd(trackbuf, 1, 79, 0, 1) == 0 || rd(trackbuf, 1, 78, 0, 1) == 0 || rd(trackbuf, 1, 77, 0, 1) == 0) {
        c = 80;
        while (c < MAX_CYLS && rd(trackbuf, 1, c, 0, 1) == 0) c++;
    } else {
        c = 40;
    }
    g->cyls = c;
    g->src = "probe";
    return 1;
}

/* Read one track into trackbuf. Returns the number of good sectors; bad ones are zero filled. */
static u16 read_track(u16 cyl, u16 side, u16 spt, i32 *err)
{
    u16 s, ok = 0;
    i32 r = rd_retry(trackbuf, 1, cyl, side, spt, TRACK_TRIES);
    if (r == 0) { *err = 0; return spt; }
    *err = r;
    for (s = 1; s <= spt; s++) {
        u8 *dst = (u8 *)trackbuf + ((u32)(s - 1) << 9);
        r = rd_retry(dst, s, cyl, side, 1, SECTOR_TRIES);
        if (r == 0) {
            ok++;
        } else {
            u16 i;
            *err = r;
            for (i = 0; i < BPS; i++) dst[i] = 0;
        }
    }
    return ok;
}

/* ---- main ---- */

static void parse_cmdline(const u8 *cmd, struct geo *over)
{
    char tok[64];
    u16 n = cmd[0], i = 1, have_path = 0;
    if (n > 126) n = 126;
    while (i <= n) {
        u16 tl = 0;
        while (i <= n && cmd[i] == ' ') i++;
        while (i <= n && cmd[i] != ' ' && tl < 63) tok[tl++] = (char)cmd[i++];
        tok[tl] = 0;
        if (tl == 0) continue;
        if (starts(tok, "quiet")) quiet = 1;
        else if (starts(tok, "tracks=")) over->cyls = (u16)parse_num(tok + 7);
        else if (starts(tok, "sides=")) over->sides = (u16)parse_num(tok + 6);
        else if (starts(tok, "spt=")) over->spt = (u16)parse_num(tok + 4);
        else if (!have_path) { put_str(outpath, tok); have_path = 1; }
    }
    if (!have_path) put_str(outpath, "C:\\STIMAGE.ST");
}

static i32 fail(i32 code, const char *text)
{
    char *p = put_str(line, "E ");
    p = put_num(p, (u32)code);
    p = put_str(p, " ");
    p = put_str(p, text);
    put_str(p, "\n");
    dbg(line);
    out("\r\nERROR: ");
    out(text);
    out("\r\n");
    return code;
}

i32 main(const u8 *cmd)
{
    struct geo g, over;
    u16 cyl, side, good = 0, partial = 0, bad = 0, col = 0;
    u32 bytes = 0;
    i32 fh, r, err;
    char *p;

    over.cyls = 0; over.sides = 0; over.spt = 0; over.src = "arg";
    g.cyls = 0; g.sides = 0; g.spt = 0; g.src = "";
    parse_cmdline(cmd, &over);

    out("\033E\033p STIMAGE 0.1: floppy A: to raw .ST image \033q\r\n");
    out("Output: ");
    out(outpath);
    out("\r\nESC aborts.\r\n\r\n");
    dbg("S\n");

    if (!bpb_geometry(&g) && !probe_geometry(&g)) {
        return fail(2, "no readable disk in drive A:");
    }
    if (over.cyls) { g.cyls = over.cyls; g.src = "arg"; }
    if (over.sides) { g.sides = over.sides; g.src = "arg"; }
    if (over.spt) { g.spt = over.spt; g.src = "arg"; }
    if (g.cyls < 1 || g.cyls > MAX_CYLS || g.sides < 1 || g.sides > 2 || g.spt < 1 || g.spt > MAX_SPT) {
        return fail(2, "geometry out of range");
    }

    p = put_str(line, "G ");
    p = put_num(p, g.cyls); p = put_str(p, " ");
    p = put_num(p, g.sides); p = put_str(p, " ");
    p = put_num(p, g.spt); p = put_str(p, " ");
    p = put_num(p, BPS); p = put_str(p, " ");
    p = put_str(p, g.src); put_str(p, "\n");
    dbg(line);
    out("Geometry: ");
    p = put_num(line, g.cyls); p = put_str(p, " tracks, ");
    p = put_num(p, g.sides); p = put_str(p, " sides, ");
    p = put_num(p, g.spt); p = put_str(p, " sectors/track (");
    p = put_str(p, g.src); put_str(p, ")\r\n\r\n");
    out(line);

    make_tmppath();
    fh = gd_fcreate(tmppath, 0);
    if (fh < 0) {
        p = put_str(line, "cannot create output file, GEMDOS ");
        put_snum(p, fh);
        return fail(3, line);
    }

    for (cyl = 0; cyl < g.cyls; cyl++) {
        for (side = 0; side < g.sides; side++) {
            u16 ok;
            if (gd_cconis()) {
                if ((gd_cnecin() & 0xff) == 27) {
                    gd_fclose(fh);
                    gd_fdelete(tmppath);
                    return fail(5, "aborted");
                }
            }
            ok = read_track(cyl, side, g.spt, &err);
            r = gd_fwrite(fh, (i32)g.spt * BPS, trackbuf);
            if (r != (i32)g.spt * BPS) {
                gd_fclose(fh);
                gd_fdelete(tmppath);
                p = put_str(line, "write failed, GEMDOS ");
                put_snum(p, r);
                return fail(4, line);
            }
            bytes += (u32)g.spt * BPS;
            if (ok == g.spt) { good++; out("#"); }
            else if (ok) { partial++; out("+"); }
            else { bad++; out("x"); }
            if (++col == 40) { col = 0; out("\r\n"); }

            p = put_str(line, "T ");
            p = put_num(p, cyl); p = put_str(p, " ");
            p = put_num(p, side); p = put_str(p, " ");
            p = put_num(p, ok); p = put_str(p, " ");
            p = put_num(p, g.spt); p = put_str(p, " ");
            p = put_snum(p, err); put_str(p, "\n");
            dbg(line);
        }
    }
    r = gd_fclose(fh);
    if (r < 0) {
        gd_fdelete(tmppath);
        p = put_str(line, "closing the output failed, GEMDOS ");
        put_snum(p, r);
        return fail(4, line);
    }
    r = gd_fdelete(outpath);            /* GEMDOS Frename will not replace a file */
    if (r == 0 || r == -33) r = gd_frename(tmppath, outpath);   /* -33: there was none */
    if (r < 0) {
        p = put_str(line, "cannot replace the output, GEMDOS ");
        p = put_snum(p, r);
        p = put_str(p, "; the dump is in ");
        put_str(p, tmppath);
        return fail(4, line);
    }

    p = put_str(line, "D ");
    p = put_num(p, good); p = put_str(p, " ");
    p = put_num(p, partial); p = put_str(p, " ");
    p = put_num(p, bad); p = put_str(p, " ");
    p = put_num(p, bytes); put_str(p, "\n");
    dbg(line);

    out("\r\n\r\nDone: ");
    p = put_num(line, good); p = put_str(p, " good, ");
    p = put_num(p, partial); p = put_str(p, " partial, ");
    p = put_num(p, bad); p = put_str(p, " unreadable tracks, ");
    p = put_num(p, bytes); put_str(p, " bytes written.\r\n");
    out(line);
    return (partial || bad) ? 1 : 0;
}

/* GCC may still emit these for struct copies; keep them trivial and loop based. */
void *memset(void *d, int c, unsigned long n)
{
    u8 *p = (u8 *)d;
    while (n--) *p++ = (u8)c;
    return d;
}

void *memcpy(void *d, const void *s, unsigned long n)
{
    u8 *p = (u8 *)d;
    const u8 *q = (const u8 *)s;
    while (n--) *p++ = *q++;
    return d;
}
