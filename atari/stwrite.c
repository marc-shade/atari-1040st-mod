/*
 * STWRITE.TOS: write a raw .ST image to the floppy in drive A: of an Atari ST.
 *
 * The reverse of STIMAGE.TOS. Reads the image with GEMDOS from any drive (a
 * SidecarTridge GEMDRIVE folder, for one), writes it track by track with XBIOS
 * Flopwr through the ST's own WD1772 (which handles 720 KB DD media natively),
 * reads every track back with Floprd and compares it. With "format" each track
 * is laid down with Flopfmt first, so a blank or foreign-formatted DD disk works.
 * Progress goes to the screen and to the SidecarTridge debug window, in the same
 * grammar as STIMAGE, so the host draws the same track map.
 *
 * EVERYTHING ON THE DISK IN DRIVE A: IS REPLACED. The host asks for the
 * confirmation; on the ST, ESC aborts between tracks.
 *
 * Command line: [INPATH] [quiet] [format] [noverify] [tracks=N] [sides=N] [spt=N]
 *   INPATH defaults to C:\STWRITE.ST. Geometry comes from the image's boot
 *   sector, else from its size, else from tracks/sides/spt.
 *
 * Debug stream grammar, one line each, newline terminated:
 *   S                                program started
 *   G <cyls> <sides> <spt> <bps> <src>   geometry; src = bpb | size | arg
 *   T <cyl> <side> <ok> <spt> <err>  one track done: ok sectors verified of spt, last error
 *   D <good> <partial> <bad> <bytes> finished (track counts, bytes written)
 *   E <code> <text>                  error, then exit with that code
 *
 * Exit codes: 0 every track written and read back identical, 1 some tracks
 * failed, 2 the image cannot be opened or its geometry is unusable, 3 the disk
 * is write protected or the drive is not ready, 5 aborted with ESC.
 *
 * Freestanding: no libc. Built by build.sh like STIMAGE.
 *
 * Gaps / not covered: 512-byte sectors numbered 1..spt only (no copy
 * protection, no 11-sector formatting: Flopfmt lays down standard gaps, so
 * "format" is refused above 10 sectors per track). After the write TOS still
 * holds its old view of the disk until the next media change or reset.
 */

typedef unsigned char u8;
typedef unsigned short u16;
typedef unsigned long u32;
typedef long i32;

extern i32 gd_cconws(const char *s);
extern i32 gd_cconis(void);
extern i32 gd_cnecin(void);
extern i32 gd_fopen(const char *name, i32 mode);
extern i32 gd_fread(i32 handle, i32 count, void *buf);
extern i32 gd_fseek(i32 offset, i32 handle, i32 mode);
extern i32 gd_fclose(i32 handle);
extern i32 xb_floprd(void *buf, i32 dev, i32 sect, i32 track, i32 side, i32 count);
extern i32 xb_flopwr(void *buf, i32 dev, i32 sect, i32 track, i32 side, i32 count);
extern i32 xb_flopfmt(void *buf, i32 dev, i32 spt, i32 track, i32 side, i32 interleave, i32 virgin);
extern void dbg_putc(i32 c);

#define BPS 512
#define MAX_SPT 18
#define MAX_FMT_SPT 10
#define MAX_CYLS 84
#define TRACK_TRIES 3
#define E_WRPRO (-13)
#define E_DRVNR (-2)
#define E_COMPARE (-99)

struct geo { u16 cyls; u16 sides; u16 spt; const char *src; };

static u16 trackbuf[(MAX_SPT * BPS) / 2];   /* even address for the DMA */
static u16 verbuf[(MAX_SPT * BPS) / 2];
static u16 fmtbuf[12288 / 2];               /* Flopfmt builds the whole raw track here */
static u8 quiet, do_format, no_verify;
static char line[160];
static char msg[112];      /* composed error text; fail() builds its own line from it */
static char inpath[128];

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
   word access, which faults on the 68000 when the offset is odd. */
static u16 rd16le(const u8 *b)
{
    volatile const u8 *v = b;
    u16 lo = v[0], hi = v[1];
    return (u16)(lo | (hi << 8));
}

/* ---- geometry ---- */

static u16 bpb_geometry(const u8 *b, u32 size, struct geo *g)
{
    u16 bps = rd16le(b + 11), nsects = rd16le(b + 19), spt = rd16le(b + 24), sides = rd16le(b + 26);
    u16 per, cyls;
    if (bps != BPS || sides < 1 || sides > 2 || spt < 8 || spt > MAX_SPT || nsects < 320) return 0;
    per = (u16)(spt * sides);
    cyls = (u16)(nsects / per);
    if ((u16)(cyls * per) != nsects) return 0;
    if (cyls < 30 || cyls > MAX_CYLS) return 0;
    if ((u32)nsects * BPS != size) return 0;
    g->cyls = cyls; g->sides = sides; g->spt = spt; g->src = "bpb";
    return 1;
}

static u16 size_geometry(u32 size, struct geo *g)
{
    static const u16 cyls[4] = { 80, 81, 82, 83 };
    static const u16 spts[3] = { 9, 10, 11 };
    u16 c, s, sides;
    for (sides = 2; sides >= 1; sides--) {
        for (c = 0; c < 4; c++) {
            for (s = 0; s < 3; s++) {
                if ((u32)cyls[c] * sides * spts[s] * BPS == size) {
                    g->cyls = cyls[c]; g->sides = sides; g->spt = spts[s]; g->src = "size";
                    return 1;
                }
            }
        }
    }
    return 0;
}

/* ---- one track: format (optional), write, read back, compare ---- */

static u16 same_sectors(u16 spt)
{
    const u8 *a = (const u8 *)trackbuf, *b = (const u8 *)verbuf;
    u16 s, ok = 0;
    for (s = 0; s < spt; s++) {
        u16 i, eq = 1;
        for (i = 0; i < BPS && eq; i++) {
            if (a[i] != b[i]) eq = 0;
        }
        if (eq) ok++;
        a += BPS; b += BPS;
    }
    return ok;
}

static u16 write_track(u16 cyl, u16 side, u16 spt, i32 *err)
{
    u16 t, ok = 0;
    i32 r;
    *err = 0;
    for (t = 0; t < TRACK_TRIES; t++) {
        if (do_format) {
            r = xb_flopfmt(fmtbuf, 0, spt, cyl, side, 1, 0xE5E5);
            if (r != 0) { *err = r; if (r == E_WRPRO || r == E_DRVNR) return 0; continue; }
        }
        r = xb_flopwr(trackbuf, 0, 1, cyl, side, spt);
        if (r != 0) { *err = r; if (r == E_WRPRO || r == E_DRVNR) return 0; continue; }
        if (no_verify) { *err = 0; return spt; }
        r = xb_floprd(verbuf, 0, 1, cyl, side, spt);
        if (r != 0) { *err = r; continue; }
        ok = same_sectors(spt);
        if (ok == spt) { *err = 0; return spt; }
        *err = E_COMPARE;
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
        else if (starts(tok, "format")) do_format = 1;
        else if (starts(tok, "noverify")) no_verify = 1;
        else if (starts(tok, "tracks=")) over->cyls = (u16)parse_num(tok + 7);
        else if (starts(tok, "sides=")) over->sides = (u16)parse_num(tok + 6);
        else if (starts(tok, "spt=")) over->spt = (u16)parse_num(tok + 4);
        else if (!have_path) { put_str(inpath, tok); have_path = 1; }
    }
    if (!have_path) put_str(inpath, "C:\\STWRITE.ST");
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
    u32 bytes = 0, size;
    i32 fh, r, err;
    char *p;

    over.cyls = 0; over.sides = 0; over.spt = 0; over.src = "arg";
    g.cyls = 0; g.sides = 0; g.spt = 0; g.src = "";
    parse_cmdline(cmd, &over);

    out("\033E\033p STWRITE 0.1: raw .ST image to floppy A: \033q\r\n");
    out("Image: ");
    out(inpath);
    out("\r\nThe disk in drive A: is REPLACED. ESC aborts.\r\n\r\n");
    dbg("S\n");

    fh = gd_fopen(inpath, 0);
    if (fh < 0) {
        p = put_str(msg, "cannot open the image, GEMDOS ");
        put_snum(p, fh);
        return fail(2, msg);
    }
    r = gd_fseek(0, fh, 2);
    if (r < (i32)(320L * BPS)) { gd_fclose(fh); return fail(2, "the image is too small to be a floppy"); }
    size = (u32)r;
    gd_fseek(0, fh, 0);
    if (gd_fread(fh, BPS, trackbuf) != BPS) { gd_fclose(fh); return fail(2, "cannot read the image"); }
    gd_fseek(0, fh, 0);

    if (over.cyls && over.sides && over.spt) {
        g = over;
    } else if (!bpb_geometry((const u8 *)trackbuf, size, &g) && !size_geometry(size, &g)) {
        gd_fclose(fh);
        return fail(2, "cannot tell the geometry: give tracks= sides= spt=");
    }
    if (g.cyls < 1 || g.cyls > MAX_CYLS || g.sides < 1 || g.sides > 2 || g.spt < 1 || g.spt > MAX_SPT ||
        (u32)g.cyls * g.sides * g.spt * BPS != size) {
        gd_fclose(fh);
        return fail(2, "geometry does not match the image size");
    }
    if (do_format && g.spt > MAX_FMT_SPT) {
        gd_fclose(fh);
        return fail(2, "format is limited to 10 sectors per track");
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
    p = put_str(p, g.src); p = put_str(p, ")");
    if (do_format) p = put_str(p, ", formatting");
    if (no_verify) p = put_str(p, ", no read-back");
    put_str(p, "\r\n\r\n");
    out(line);

    for (cyl = 0; cyl < g.cyls; cyl++) {
        for (side = 0; side < g.sides; side++) {
            u16 ok;
            if (gd_cconis()) {
                if ((gd_cnecin() & 0xff) == 27) {
                    gd_fclose(fh);
                    return fail(5, "aborted");
                }
            }
            r = gd_fread(fh, (i32)g.spt * BPS, trackbuf);
            if (r != (i32)g.spt * BPS) {
                gd_fclose(fh);
                p = put_str(msg, "image read failed, GEMDOS ");
                put_snum(p, r);
                return fail(2, msg);
            }
            ok = write_track(cyl, side, g.spt, &err);
            if (ok == 0 && (err == E_WRPRO || err == E_DRVNR)) {
                gd_fclose(fh);
                p = put_str(msg, err == E_WRPRO ? "the disk is write protected" : "drive A: is not ready (no disk?)");
                p = put_str(p, ", TOS error ");
                put_snum(p, err);
                return fail(3, msg);
            }
            if (ok == g.spt) { good++; bytes += (u32)g.spt * BPS; out("#"); }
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
    gd_fclose(fh);

    p = put_str(line, "D ");
    p = put_num(p, good); p = put_str(p, " ");
    p = put_num(p, partial); p = put_str(p, " ");
    p = put_num(p, bad); p = put_str(p, " ");
    p = put_num(p, bytes); put_str(p, "\n");
    dbg(line);

    out("\r\n\r\nDone: ");
    p = put_num(line, good); p = put_str(p, " good, ");
    p = put_num(p, partial); p = put_str(p, " partial, ");
    p = put_num(p, bad); p = put_str(p, " failed tracks, ");
    p = put_num(p, bytes); put_str(p, " bytes on the disk.\r\n");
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
