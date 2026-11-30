/*
 * DLIST.TOS: Hatari test helper of the emulated SidecarTridge (atari/test_cart_hatari.py, cases dlist104, wipe100
 * and wipe104).
 * Started from A:\AUTO (as DLIST.PRG) once the DevOps cartridge has installed GEMDRIVE as D:. Not for the real card.
 *
 * 1. Lists D:\*.* with Fsfirst/Fsnext, attributes $10 (files and folders), into memory first, so the file it writes
 *    afterwards is not in the listing.
 * 2. Makes a few more GEMDOS calls that GEMDRIVE answers, each result recorded as the ST program sees it.
 * 3. Writes D:\LIST.TXT, one line each ("\r\n"), the last one "DONE":
 *      N <name> <attribute, 2 hex digits> <size>     one per entry, in the order found
 *      END <the code that ended the listing>
 *      DFREE <rc> <free clusters> <total clusters> <bytes a sector> <sectors a cluster>   Dfree(buf, 4)
 *      DCREATE <rc>                Dcreate("D:\NEWDIR")
 *      DSETPATH <rc>               Dsetpath("D:\NEWDIR")
 *      DGETPATH <rc> <hex>         Dgetpath(buf, 0), buf filled with $EE first: its first 10 bytes
 *      DSETROOT <rc>               Dsetpath("D:\")
 *      DDELETE <rc>                Ddelete("D:\NEWDIR")
 *      FATTRIB <rc>                Fattrib("D:\README.TXT", 0, 0)
 *      FOPEN <rc>                  Fopen("D:\README.TXT", 0)
 *      FREAD <rc> <hex>            Fread(h, 5, buf), buf filled with $EE first: its first 6 bytes (an odd count)
 *      FSEEK <rc> <rc>             Fseek(5, h, 0), then Fseek(0, h, 2)
 *      FDATIME <rc> <hex>          Fdatime(buf, h, 0), buf holding $11223344 $55667788 first: its first 8 bytes
 *      FCLOSE <rc>                 Fclose(h)
 *      DONE
 *    The whole text is written with one Fwrite of an even count.
 * Then it makes A: the current drive again (Fsfirst on D: leaves D: current, P 4.4) and returns 0, or 1 when
 * LIST.TXT could not be written.
 *
 * Every path handed to GEMDOS sits in a 256-byte zero-padded buffer (GEMDRIVE write-sends 256 bytes from it).
 *
 * Gaps / not covered: only what the lines above name; Pexec, Frename and Fwrite of an odd count are not exercised here
 * (RCCHECK covers even writes; Frename never reaches the cartridge on D:, P section 10).
 */
typedef unsigned char u8;
typedef unsigned short u16;
typedef unsigned long u32;
typedef long i32;

extern i32 gd_cconws(const char *s);
extern i32 gd_fopen(const char *name, i32 mode);
extern i32 gd_fread(i32 handle, i32 count, void *buf);
extern i32 gd_fcreate(const char *name, i32 attr);
extern i32 gd_fwrite(i32 handle, i32 count, const void *buf);
extern i32 gd_fclose(i32 handle);
extern i32 gd_fseek(i32 offset, i32 handle, i32 mode);
extern i32 gd_dsetdrv(i32 drive);
extern i32 gd_dsetpath(const char *path);
extern i32 dl_fsfirst(const char *spec, i32 attr);
extern i32 dl_fsnext(void);
extern i32 dl_fgetdta(void);
extern i32 dl_dfree(void *buf, i32 drive);
extern i32 dl_dcreate(const char *path);
extern i32 dl_ddelete(const char *path);
extern i32 dl_dgetpath(char *buf, i32 drive);
extern i32 dl_fattrib(const char *name, i32 flag, i32 attr);
extern i32 dl_fdatime(void *buf, i32 handle, i32 flag);

static char path[256];
static char text[4096];
static char *out;                         /* set in main: an initialised pointer would need a relocation */
static u32 scratch_l[40];                 /* longs: Dfree's buffer must be even */
#define scratch ((u8 *)scratch_l)              /* a macro: an address in initialised data would need a relocation */

static const char *at(const char *s)
{
    int i = 0;
    while (i < 255 && s[i]) { path[i] = s[i]; i++; }
    while (i < 256) path[i++] = 0;
    return path;
}

static void put_str(const char *s)
{
    while (*s && out < text + sizeof text - 8) *out++ = *s++;
}

static void put_num(i32 v)
{
    char t[12];
    int n = 0;
    u32 u = (u32)v;
    if (v < 0) { put_str("-"); u = (u32)(-v); }
    if (u == 0) t[n++] = '0';
    while (u) { t[n++] = (char)('0' + u % 10); u /= 10; }
    while (n) { char c[2]; c[0] = t[--n]; c[1] = 0; put_str(c); }
}

static void put_hex(const u8 *p, int n)
{
    static const char digits[] = "0123456789abcdef";
    char c[3];
    int i;
    c[2] = 0;
    for (i = 0; i < n; i++) { c[0] = digits[p[i] >> 4]; c[1] = digits[p[i] & 15]; put_str(c); }
}

static void line_end(void) { put_str("\r\n"); }

static void fill(u8 *p, int n, u8 v) { while (n--) *p++ = v; }

static void listing(void)
{
    u8 *dta = (u8 *)dl_fgetdta();
    i32 rc = dl_fsfirst(at("D:\\*.*"), 0x10);
    while (rc == 0) {
        put_str("N ");
        put_str((const char *)dta + 30);
        put_str(" ");
        put_hex(dta + 21, 1);
        put_str(" ");
        put_num((i32)(((u32)dta[26] << 24) | ((u32)dta[27] << 16) | ((u32)dta[28] << 8) | dta[29]));
        line_end();
        rc = dl_fsnext();
    }
    put_str("END ");
    put_num(rc);
    line_end();
}

static void calls(void)
{
    i32 rc, h, i;
    u32 *di = scratch_l;

    fill(scratch, 16, 0);
    rc = dl_dfree(scratch, 4);
    put_str("DFREE "); put_num(rc);
    for (i = 0; i < 4; i++) { put_str(" "); put_num((i32)di[i]); }
    line_end();

    put_str("DCREATE "); put_num(dl_dcreate(at("D:\\NEWDIR"))); line_end();
    put_str("DSETPATH "); put_num(gd_dsetpath(at("D:\\NEWDIR"))); line_end();
    fill(scratch, 128, 0xEE);
    rc = dl_dgetpath((char *)scratch, 0);
    put_str("DGETPATH "); put_num(rc); put_str(" "); put_hex(scratch, 10); line_end();
    put_str("DSETROOT "); put_num(gd_dsetpath(at("D:\\"))); line_end();
    put_str("DDELETE "); put_num(dl_ddelete(at("D:\\NEWDIR"))); line_end();
    put_str("FATTRIB "); put_num(dl_fattrib(at("D:\\README.TXT"), 0, 0)); line_end();

    h = gd_fopen(at("D:\\README.TXT"), 0);
    put_str("FOPEN "); put_num(h); line_end();
    fill(scratch, 16, 0xEE);
    rc = gd_fread(h, 5, scratch);
    put_str("FREAD "); put_num(rc); put_str(" "); put_hex(scratch, 6); line_end();
    put_str("FSEEK "); put_num(gd_fseek(5, h, 0));
    put_str(" "); put_num(gd_fseek(0, h, 2)); line_end();
    scratch[0] = 0x11; scratch[1] = 0x22; scratch[2] = 0x33; scratch[3] = 0x44;
    scratch[4] = 0x55; scratch[5] = 0x66; scratch[6] = 0x77; scratch[7] = 0x88;
    rc = dl_fdatime(scratch, h, 0);
    put_str("FDATIME "); put_num(rc); put_str(" "); put_hex(scratch, 8); line_end();
    put_str("FCLOSE "); put_num(gd_fclose(h)); line_end();
}

i32 main(const u8 *cmd)
{
    i32 fh, n, w, c;
    (void)cmd;
    out = text;
    gd_cconws("DLIST: D:\\*.* to D:\\LIST.TXT\r\n");
    listing();
    calls();
    put_str("DONE");
    line_end();
    n = (i32)(out - text);
    if (n & 1) { text[n - 2] = ' '; text[n - 1] = '\r'; *out++ = '\n'; n++; }   /* an even count: " \r\n" */
    fh = gd_fcreate(at("D:\\LIST.TXT"), 0);
    w = fh < 0 ? fh : gd_fwrite(fh, n, text);
    c = fh < 0 ? fh : gd_fclose(fh);
    gd_dsetdrv(0);
    gd_cconws(w == n && c >= 0 ? "DLIST: written\r\n" : "DLIST: D:\\LIST.TXT not written\r\n");
    return (w == n && c >= 0) ? 0 : 1;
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
