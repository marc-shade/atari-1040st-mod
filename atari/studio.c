/*
 * STUDIO.PRG: a boot menu that starts programs from their own folder.
 *
 * TOS 1.04's DESKTOP.INF "#Z 01 A:\STUDIO.PRG@" line starts one program at
 * boot, but with the current directory left at the boot drive's root, so a
 * program that loads files relative to itself (Cubase looks for MROS\ that
 * way) fails. STUDIO reads STUDIO.INF from D: (the card under the Drives
 * Emulator), else C:, else A: (the boot floppy's copy), shows up to 9 entries,
 * and starts the chosen one after Dsetdrv + Dsetpath to its folder.
 * With no key pressed it starts the first
 * entry when the countdown ends; it shows the menu again when the program
 * quits. Q or Esc returns to the desktop. S restarts the SidecarTridge into
 * the Drives Emulator setup screen and reboots the ST with it; X there goes
 * on to the Booster menu.
 *
 * STUDIO.INF, one entry per line, '#' starts a comment:
 *     Cubase Lite=C:\CUBLITE\CB_LITE.PRG
 *     wait=10          seconds before the first entry starts (0 = no countdown)
 *
 * Gaps / not covered: text screen only (VT52 over the GEM screen); a program
 * that changes resolution may leave the menu in it; paths up to 63 chars.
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
extern i32 gd_fclose(i32 handle);
extern i32 gd_dsetdrv(i32 drive);
extern i32 gd_dsetpath(const char *path);
extern i32 gd_pexec(i32 mode, const char *name, const char *cmd, const char *env);
extern i32 xb_supexec(i32 (*fn)(void));
extern i32 gd_malloc(i32 size);
static u16 tosver;
static i32 rdver(void) { tosver = *(volatile u16 *)(*(volatile u32 *)0x4f2 + 2); return 0; }

/*
 * The Drives Emulator's restart command (GEMDRVEMUL_RESTART_CALL, app 0x04
 * command 0x8C in md-drives-emulator rp/src/include/gemdrive.h), sent the way
 * its tests/atarist/src/sidecart.c does: every word is the offset of a read
 * from the middle of the ROM3 window, and the device answers by writing back
 * the seed it last left at ROM4 + $8204 as the token at ROM4 + $8200. The
 * device then reboots into its setup screen, so the ST reboots too, after the
 * two seconds or so the device needs. Supervisor mode only.
 */
static void sc_word(u16 v) { (void)*(volatile u8 *)(0xFB8000L + (i32)(short)v); }

static i32 sc_restart(void)
{
    volatile u32 *token = (volatile u32 *)0xFA8200L, *seed = (volatile u32 *)0xFA8204L;
    volatile u32 *hz200 = (volatile u32 *)0x4baL;
    u16 cmd = 0x048C, size = 4, retry;
    for (retry = 0; retry < 5; retry++) {
        u32 t = *seed, deadline;
        i32 wait;
        sc_word(0xABCD); sc_word(cmd); sc_word(size);
        sc_word((u16)t); sc_word((u16)(t >> 16));
        sc_word((u16)(cmd + size + (u16)t + (u16)(t >> 16)));
        for (wait = 200000; wait > 0; wait--) {
            if (*token == t && *seed != t) {
                deadline = *hz200 + 6 * 200;
                while (*hz200 < deadline) {}
                __asm__ volatile("move.w #0x2700,%sr\n\tmove.l 4.w,%a0\n\tjmp (%a0)");
            }
        }
    }
    return -1;
}

#define MAXE 9
static char label[MAXE][40];
static char path[MAXE][64];
static u16 nent;
static u16 waitsec = 10;
static char inf[2048];
static u32 ticks;

static i32 rdhz(void) { ticks = *(volatile u32 *)0x4ba; return 0; }
static u32 now(void) { xb_supexec(rdhz); return ticks; }

static void put(const char *s) { gd_cconws(s); }
static void putn(u16 v)
{
    char b[6];
    u16 i = 5;
    b[5] = 0;
    do { b[--i] = (char)('0' + v % 10); v /= 10; } while (v && i);
    put(b + i);
}

static i32 load(const char *name)
{
    i32 fh = gd_fopen(name, 0), n;
    if (fh < 0) return -1;
    n = gd_fread(fh, sizeof inf - 1, inf);
    gd_fclose(fh);
    if (n < 0) n = 0;
    inf[n] = 0;
    return n;
}

static void parse(void)
{
    char *p = inf;
    nent = 0;
    while (*p) {
        char *ln = p, *eq = 0, *e;
        while (*p && *p != '\r' && *p != '\n') { if (*p == '=' && !eq) eq = p; p++; }
        e = p;
        while (*p == '\r' || *p == '\n') p++;
        while (ln < e && (*ln == ' ' || *ln == '\t')) ln++;
        if (ln >= e || *ln == '#' || !eq) continue;
        if (eq - ln == 4 && ln[0] == 'w' && ln[1] == 'a' && ln[2] == 'i' && ln[3] == 't') {
            u16 v = 0;
            char *q = eq + 1;
            while (q < e && *q >= '0' && *q <= '9') v = (u16)(v * 10 + (*q++ - '0'));
            waitsec = v;
            continue;
        }
        if (nent < MAXE) {
            u16 k = 0;
            char *q;
            for (q = ln; q < eq && k < 39; q++) label[nent][k++] = *q;
            while (k && label[nent][k - 1] == ' ') k--;
            label[nent][k] = 0;
            k = 0;
            for (q = eq + 1; q < e && k < 63; q++) if (*q != ' ') path[nent][k++] = *q;
            path[nent][k] = 0;
            if (k) nent++;
        }
    }
}

static void menu(void)
{
    u16 i;
    put("\033E\033f\r\n  ATARI STUDIO\r\n  ------------\r\n\r\n");
    for (i = 0; i < nent; i++) {
        put("  "); putn((u16)(i + 1)); put("  "); put(label[i]); put("\r\n");
    }
    put("\r\n  S  SidecarTridge setup (X there: Booster)\r\n  Q  desktop\r\n\r\n  TOS ");
    xb_supexec(rdver);
    putn((u16)(tosver >> 8)); put("."); putn((u16)((tosver >> 4) & 15)); putn((u16)(tosver & 15));
    put("   free RAM "); putn((u16)(gd_malloc(-1) >> 10)); put(" KB\r\n\r\n");
}

/* Start entry i from its own folder. */
static i32 launch(u16 i)
{
    char dir[64];
    const char *s = path[i];
    u16 k = 0, cut = 0;
    i32 r;
    if (s[0] && s[1] == ':') {
        char d = s[0];
        if (d >= 'a' && d <= 'z') d = (char)(d - 32);
        gd_dsetdrv(d - 'A');
        s += 2;
    }
    for (k = 0; s[k] && k < 63; k++) { dir[k] = s[k]; if (s[k] == '\\') cut = k; }
    dir[cut ? cut : 1] = 0;
    if (!cut) dir[0] = '\\';
    gd_dsetpath(dir);
    put("\033E");
    r = gd_pexec(0, path[i], "\0", 0);
    if (r < 0) {
        put("\r\n  could not start "); put(path[i]); put(" (error -"); putn((u16)(-r)); put(")\r\n  press a key\r\n");
        gd_cnecin();
    }
    return r;
}

i32 main(const u8 *cmd)
{
    u16 first = 1;
    (void)cmd;
    /* The card first, so the list can be edited there over the network: D:
       when the Drives Emulator's GEMDRIVE is D: (as C: it makes the ST boot
       from the card instead of the floppy), C: for other setups */
    if (load("D:\\STUDIO.INF") < 0 && load("C:\\STUDIO.INF") < 0 && load("A:\\STUDIO.INF") < 0) {
        put("\033E\r\n  STUDIO: no STUDIO.INF on D:, C: or A:\r\n  press a key\r\n");
        gd_cnecin();
        return 1;
    }
    parse();
    if (!nent) { put("\033E\r\n  STUDIO: STUDIO.INF has no entries\r\n"); gd_cnecin(); return 1; }
    for (;;) {
        i32 c = -1;
        menu();
        if (first && waitsec) {
            u32 t0 = now(), left = waitsec + 1;
            put("  starting "); put(label[0]); put(" in ");
            while (!gd_cconis()) {
                u32 el = (now() - t0) / 200;
                if (el >= waitsec) { c = '1'; break; }
                if (waitsec - el != left) {
                    left = waitsec - el;
                    put("\033j"); putn((u16)left); put("s \033k");
                }
            }
            put("\r\n");
        }
        first = 0;
        if (c < 0) c = gd_cnecin() & 0xff;
        if (c == 'q' || c == 'Q' || c == 27) { put("\033E\033e"); return 0; }
        if (c == 's' || c == 'S') {
            put("\033E\r\n  Restarting the SidecarTridge, the ST reboots with it...\r\n");
            xb_supexec(sc_restart);
            put("  The SidecarTridge did not answer (is the Drives Emulator running?)\r\n  press a key\r\n");
            gd_cnecin();
        }
        if (c >= '1' && c < '1' + (i32)nent) launch((u16)(c - '1'));
    }
}
