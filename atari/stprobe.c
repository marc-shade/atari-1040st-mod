/*
 * STPROBE.TOS: report everything software can see of the Atari ST it runs on.
 *
 * Spec: docs/superpowers/specs/2026-11-23-stprobe-design.md. Output lines are "P <key> <value>",
 * hex values with a '$' prefix, ending with "P end lines=<n> sum=$<hex>": n counts the P lines
 * before it (step markers included) and sum is the 32-bit sum of their bytes, each line counted
 * with one '\n' and no '\r'. "P step <name>" lines mark progress, so a crash names its step.
 *
 * Command line (space separated, all optional): L=1|2 level (2), M=<s> MIDI listen seconds (2,
 * 0 skips), O=<path> report file, S=<path> screenshot as a Degas file, B=<path> file to read for
 * the card speed test, D=1 also emit every line on the SidecarTridge debug window ($FBFF00+byte),
 * K=<s> pause after the screen summary (a key ends it), R=1 end with a cold reset of the ST
 * instead of returning to the caller. An empty command line (desktop, studio menu, AUTO folder)
 * means L=2 M=2 O=\STPROBE.TXT K=3: the report goes to the root of the current drive, wherever
 * the program was started from.
 *
 * Level 1 only reads: RAM, system variables, the ROM, registers every ST has, OS calls that report,
 * timing loops, a passive MIDI listen (bytes are counted where the OS buffers them, never taken
 * off its buffer). Every wait on the 200 Hz clock gives up when the clock stops (speed.hz_stalled),
 * and every later timed step is then skipped. Level 2 adds bus-error guarded reads of optional addresses,
 * a guarded instruction test for the CPU, a palette write read back and restored, and one boot
 * sector read from drive A:. Nothing is ever written to a disk except the report and screenshot.
 *
 * Exit code: 0; 2 when the report file could not be written; 3 when the report outgrew its buffer;
 * 4 when there was no memory for its buffers (21 KB).
 *
 * Gaps / not covered: the board revision, chip versions and ROM chip count are invisible to
 * software; a bus error test shows that something decodes an address, not what it is (Hatari and
 * a plain ST both answer at $FFFC21); the speed figures include interrupt time.
 */
/* fixed hardware and system-variable addresses look like null-pointer offsets to GCC */
#pragma GCC diagnostic ignored "-Warray-bounds"
#pragma GCC diagnostic ignored "-Wstringop-overread"

typedef unsigned char u8;
typedef unsigned short u16;
typedef unsigned long u32;
typedef long i32;

extern i32 gd_cconws(const char *s);
extern i32 gd_cconis(void);
extern i32 gd_cnecin(void);
extern i32 gd_fcreate(const char *name, i32 attr);
extern i32 gd_fwrite(i32 handle, i32 count, const void *buf);
extern i32 gd_fopen(const char *name, i32 mode);
extern i32 gd_fread(i32 handle, i32 count, void *buf);
extern i32 gd_fclose(i32 handle);
extern i32 gd_malloc(i32 size);
extern i32 gd_mfree(i32 block);
extern i32 gd_dfree(i32 *info, i32 drive);
extern i32 gd_dgetdrv(void);
extern i32 gd_sversion(void);
extern i32 gd_tgetdate(void);
extern i32 gd_tgettime(void);
extern i32 bi_bconstat(i32 dev);
extern i32 bi_bconin(i32 dev);
extern i32 bi_bcostat(i32 dev);
extern i32 bi_drvmap(void);
extern i32 xb_physbase(void);
extern i32 xb_getrez(void);
extern i32 xb_gettime(void);
extern i32 xb_giread(i32 reg);
extern i32 xb_iorec(i32 dev);
extern i32 xb_floprd(void *buf, i32 dev, i32 sect, i32 track, i32 side, i32 count);
extern i32 xb_supexec(i32 (*fn)(void));
extern i32 sv_readable(i32 addr, i32 word);
extern i32 sv_cputype(void);
extern i32 sv_loops(i32 ticks);
extern i32 sv_coldreset(void);
extern u32 _ssp_start;                  /* crt0.S, OWN_SSTACK */
extern u8 _sstack_top[];
extern i32 sv_copykb(void *src, void *dst, i32 ticks);
extern void dbg_putc(i32 c);

#define RD8(a) (*(volatile u8 *)(a))
#define RD16(a) (*(volatile u16 *)(a))
#define RD32(a) (*(volatile u32 *)(a))
#define HZ() RD32(0x4baUL)

/* ---------------------------------------------------------------- options */

static u8 level = 2, dbg_on, use_file = 1, reset_after;
static u16 midi_s = 2, pause_s = 3;
static char opt_out[80] = "\\STPROBE.TXT", opt_shot[80], opt_bench[80], cmdcopy[128];

static void copyopt(char *dst, const u8 *src, u16 n)
{
    u16 i;
    for (i = 0; i < n && i < 79; i++) dst[i] = (char)src[i];
    dst[i] = 0;
}

static u16 atou(const u8 *s, u16 n)
{
    u16 v = 0, i;
    for (i = 0; i < n && s[i] >= '0' && s[i] <= '9'; i++) v = (u16)(v * 10 + (s[i] - '0'));
    return v;
}

static void parse(const u8 *cmd)
{
    u16 n = cmd[0], i = 1, j;
    if (n > 126) n = 126;
    for (j = 0; j < n; j++) cmdcopy[j] = (char)cmd[1 + j];
    cmdcopy[j] = 0;
    if (n == 0) return;           /* empty: the studio-menu defaults */
    pause_s = 0;
    use_file = 0;
    while (i <= n) {
        u16 start, len;
        while (i <= n && cmd[i] == ' ') i++;
        start = i;
        while (i <= n && cmd[i] != ' ' && cmd[i] != 0 && cmd[i] != '\r') i++;
        len = (u16)(i - start);
        if (len >= 2 && cmd[start + 1] == '=') {
            const u8 *v = cmd + start + 2;
            u16 vl = (u16)(len - 2);
            switch (cmd[start] & 0xdf) {
            case 'L': level = atou(v, vl) == 1 ? 1 : 2; break;
            case 'M': midi_s = atou(v, vl); if (midi_s > 60) midi_s = 60; break;
            case 'O': copyopt(opt_out, v, vl); use_file = opt_out[0] != 0; break;
            case 'S': copyopt(opt_shot, v, vl); break;
            case 'B': copyopt(opt_bench, v, vl); break;
            case 'D': dbg_on = atou(v, vl) == 1; break;
            case 'K': pause_s = atou(v, vl); if (pause_s > 30) pause_s = 30; break;
            case 'R': reset_after = atou(v, vl) == 1; break;
            default: break;
            }
        }
        if (i <= n && (cmd[i] == 0 || cmd[i] == '\r')) break;
    }
}

/* ---------------------------------------------------------------- report lines */

#define OUTSZ 16384UL
static char *out;            /* OUTSZ bytes, then iobuf (4 KB) and crc_table (1 KB): one Malloc in main */
static u32 outn, nlines, lsum;
static u8 overflow;
static char lb[200];
static u16 ln;

static void lc(char c) { if (ln < sizeof lb - 1) lb[ln++] = c; }
static void ls(const char *s) { while (*s) lc(*s++); }
static void lhex(u32 v, u16 digits)
{
    static const char hx[] = "0123456789ABCDEF";
    lc('$');
    while (digits) { digits--; lc(hx[(v >> (digits * 4)) & 15]); }
}
static void ldec(u32 v)
{
    char t[11];
    u16 k = 0;
    do { t[k++] = (char)('0' + v % 10); v /= 10; } while (v);
    while (k) lc(t[--k]);
}
static void lsdec(i32 v) { if (v < 0) { lc('-'); ldec((u32)-v); } else ldec((u32)v); }
static void lyes(u8 v) { ls(v ? "yes" : "no"); }
static void lid(u32 v)      /* a four-character name; anything unprintable as '?' */
{
    i32 s;
    for (s = 24; s >= 0; s -= 8) { char c = (char)(v >> s); lc(c >= 0x20 && c < 0x7f ? c : '?'); }
}

static void key(const char *k) { ln = 0; ls("P "); ls(k); lc(' '); }
static void key2(const char *k, const char *suffix) { ln = 0; ls("P "); ls(k); ls(suffix); lc(' '); }
static void keyn(const char *k, u32 n) { ln = 0; ls("P "); ls(k); ldec(n); lc(' '); }

static void emitraw(void)
{
    u16 i;
    if (dbg_on) { for (i = 0; i < ln; i++) dbg_putc((u8)lb[i]); dbg_putc('\n'); }
    if (!out || outn + ln + 2 > OUTSZ) { overflow = 1; return; }
    for (i = 0; i < ln; i++) out[outn++] = lb[i];
    out[outn++] = '\r';
    out[outn++] = '\n';
}

static void endl(void)
{
    u16 i;
    for (i = 0; i < ln; i++) lsum += (u8)lb[i];
    lsum += '\n';
    nlines++;
    emitraw();
}

/* After the end line: "T <what> <value>" on the debug channel only, one per step on the way out, so a host can
   tell where an ST stopped that never reported its exit. The report parser reads only P lines. */
static void trace(const char *what, i32 v)
{
    u16 i;
    if (!dbg_on) return;
    ln = 0; ls("T "); ls(what); lc(' '); lsdec(v);
    for (i = 0; i < ln; i++) dbg_putc((u8)lb[i]);
    dbg_putc('\n');
}

static void step(const char *name)
{
    key("step"); ln--; lc(' '); ls(name); endl();
    gd_cconws(name);
    gd_cconws(" ");
}

static void kv_hex(const char *k, u32 v, u16 d) { key(k); lhex(v, d); endl(); }
static void kv_dec(const char *k, u32 v) { key(k); ldec(v); endl(); }
static void kv_sdec(const char *k, i32 v) { key(k); lsdec(v); endl(); }
static void kv_yes(const char *k, u8 v) { key(k); lyes(v); endl(); }
static void kv_str(const char *k, const char *s) { key(k); ls(s); endl(); }

/* ---------------------------------------------------------------- supervisor snapshot */

static u32 rom_base, rom_size, sysbase, phystop, cookiep, cartmagic;
static u8 has_fc, has_e0, has_cart, memctrl, os_ok;
static u8 romhdr[32], oshdr[32];
static u8 vregs[4], mfp[16], acia_k, acia_m;
static u16 palette[16];
static u32 sv_l[16];
static u16 sv_w[8];
static u8 sv_b[2];
static u32 cookies[64];
static u16 ncookies;

/* vectors listed in the report; char arrays inline keep the table free of relocations */
static const struct { char name[12]; u16 addr; } VECS[] = {
    {"bus", 0x08}, {"addr", 0x0c}, {"illegal", 0x10}, {"zdiv", 0x14}, {"priv", 0x20}, {"trace", 0x24},
    {"linea", 0x28}, {"linef", 0x2c}, {"hbl", 0x68}, {"vbl", 0x70}, {"trap1", 0x84}, {"trap2", 0x88},
    {"trap13", 0xb4}, {"trap14", 0xb8}, {"mfp_timerd", 0x110}, {"mfp_timerc", 0x114}, {"mfp_acia", 0x118},
    {"mfp_fdc", 0x11c}, {"mfp_timerb", 0x120}, {"mfp_timera", 0x134}, {"etv_timer", 0x400},
    {"etv_critic", 0x404}, {"etv_term", 0x408}, {"swv_vec", 0x46e},
};
#define NVECS (sizeof VECS / sizeof VECS[0])
#define MAXXBRA 6
static u32 vecval[NVECS + 1];
static u32 vecxbra[NVECS + 1][MAXXBRA + 1];   /* ids, then the final target in the last used slot */
static u8 vecnx[NVECS + 1];
static u32 resvalid, resvector;
static u32 crashrec[27];    /* $380..$3EB: TOS's record of its last crash (see sec_sys) */
static u16 nvbls;
static u32 vblq[16], vblqx[16][MAXXBRA + 1];
static u8 vblqn[16];
static u16 nvblq;

static u8 in_ram(u32 a) { return a >= 0x400 && a < phystop; }

static u8 walk_xbra(u32 a, u32 *ids)
{
    u8 n = 0;
    while (n < MAXXBRA && !(a & 1) && a >= 0x40c && a < phystop && RD32(a - 12) == 0x58425241UL) {
        ids[n++] = RD32(a - 8);
        a = RD32(a - 4);
    }
    ids[n] = a;
    return n;
}

static i32 sv_snapshot(void)
{
    u16 i;
    has_fc = (u8)sv_readable(0xfc0000, 1);
    has_e0 = (u8)sv_readable(0xe00000, 1);
    if (has_fc) { rom_base = 0xfc0000UL; rom_size = 0x30000UL; }
    else if (has_e0) { rom_base = 0xe00000UL; rom_size = 0x40000UL; }
    for (i = 0; i < 32; i++) romhdr[i] = rom_size ? RD8(rom_base + i) : 0;
    memctrl = RD8(0x424);
    phystop = RD32(0x42e);
    sysbase = RD32(0x4f2);
    {
        /* read the OS header only where there is memory: RAM, or the ROM window this ST answers in */
        u32 sb = sysbase & 0xffffffUL;
        os_ok = (sb >= 0x400 && sb + 32 <= phystop)
             || (has_fc && sb >= 0xfc0000UL && sb + 32 <= 0xff0000UL)
             || (has_e0 && sb >= 0xe00000UL && sb + 32 <= 0xe40000UL);
        for (i = 0; i < 32; i++) oshdr[i] = os_ok ? RD8(sb + i) : 0;
    }
    sv_l[0] = RD32(0x432);    /* _membot */
    sv_l[1] = RD32(0x436);    /* _memtop */
    sv_l[2] = RD32(0x44e);    /* _v_bas_ad */
    sv_l[3] = RD32(0x4c2);    /* _drvbits */
    sv_l[4] = RD32(0x4f6);    /* _shell_p */
    sv_l[5] = RD32(0x4fa);    /* end_os */
    sv_l[6] = RD32(0x4fe);    /* exec_os */
    sv_l[7] = HZ();
    sv_l[8] = RD32(0x466);    /* _frclock */
    sv_w[0] = RD16(0x4a6);    /* _nflops */
    sv_w[1] = RD16(0x446);    /* _bootdev */
    sv_w[2] = RD16(0x44c);    /* sshiftmd */
    sv_w[3] = RD16(0x440);    /* seekrate */
    sv_b[0] = RD8(0x484);     /* conterm */
    resvalid = RD32(0x426);
    resvector = RD32(0x42a);
    for (i = 0; i < 27; i++) crashrec[i] = RD32(0x380UL + 4UL * i);
    for (i = 0; i < NVECS; i++) {
        vecval[i] = RD32((u32)VECS[i].addr);
        vecnx[i] = in_ram(vecval[i]) ? walk_xbra(vecval[i], vecxbra[i]) : 0;
    }
    nvbls = RD16(0x454);
    nvblq = 0;
    {
        u32 q = RD32(0x456);
        if (!(q & 1) && in_ram(q) && nvbls <= 64 && q + 4UL * nvbls <= phystop) {
            for (i = 0; i < nvbls && nvblq < 16; i++) {
                u32 e = RD32(q + 4 * i);
                if (!e) continue;
                vblq[nvblq] = e;
                vblqn[nvblq] = in_ram(e) ? walk_xbra(e, vblqx[nvblq]) : 0;
                nvblq++;
            }
        }
    }
    cookiep = RD32(0x5a0);
    ncookies = 0;
    if (cookiep && !(cookiep & 1) && cookiep >= 0x600 && cookiep < phystop) {
        volatile u32 *c = (volatile u32 *)cookiep;
        while (ncookies < 32 && (u32)c + 8 <= phystop && c[0]) {     /* each whole entry inside RAM */
            u32 nm = c[0];
            u8 ok = 1;
            i32 s;
            for (s = 24; s >= 0; s -= 8) { u8 ch = (u8)(nm >> s); if (ch < 0x20 || ch >= 0x7f) ok = 0; }
            if (!ok) break;
            cookies[ncookies * 2] = nm;
            cookies[ncookies * 2 + 1] = c[1];
            ncookies++;
            c += 2;
        }
    }
    vregs[0] = RD8(0xff8260);
    vregs[1] = RD8(0xff820a);
    vregs[2] = RD8(0xff8201);
    vregs[3] = RD8(0xff8203);
    for (i = 0; i < 16; i++) palette[i] = RD16(0xff8240 + 2 * i);
    for (i = 0; i < 15; i++) mfp[i] = RD8(0xfffa01 + 2 * i);
    acia_k = RD8(0xfffc00);
    acia_m = RD8(0xfffc04);
    has_cart = (u8)sv_readable(0xfa0000, 1);
    cartmagic = has_cart ? RD32(0xfa0000) : 0;
    return 0;
}

/* level 2: guarded optional addresses, the CPU test, the palette read-back */
static u8 hw_snd, hw_blit, hw_rtc, hw_joy, hw_mste, hw_fpu, ste_pal;
static i32 cputype;

static i32 sv_level2(void)
{
    /* A plain ST stores 3 bits per colour; the 4th reads back as whatever the bus holds, so one write and read
       can agree by chance (Hatari said "yes" on a plain ST once in about ten runs, 2026-11-23). An STE stores
       all 4, so every one of these patterns must read back. */
    static const u16 pat[8] = { 0x000, 0x888, 0x080, 0x808, 0x800, 0x088, 0x008, 0x880 };
    u16 save, i;
    hw_snd = (u8)sv_readable(0xff8901, 0);
    hw_blit = (u8)sv_readable(0xff8a00, 1);
    hw_rtc = (u8)sv_readable(0xfffc21, 0);
    hw_joy = (u8)sv_readable(0xff9202, 1);
    hw_mste = (u8)sv_readable(0xff8e21, 0);
    hw_fpu = (u8)sv_readable(0xfffa40, 1);
    cputype = sv_cputype();
    save = RD16(0xff825e);
    ste_pal = 1;
    for (i = 0; i < 8; i++) {
        *(volatile u16 *)0xff825e = pat[i];
        if ((RD16(0xff825e) & 0x888) != pat[i]) ste_pal = 0;
    }
    *(volatile u16 *)0xff825e = save;
    return 0;
}

/* timing. _hz_200 is moved by Timer C's interrupt; when that stops (masked, a vector pointing elsewhere, a fault),
   a wait on it would never end. Every wait here counts the polls since the clock last moved and gives up after
   NOTICK_POLLS of them (about a second on an 8 MHz ST, still many ticks' worth on a faster CPU); hz_stall then
   says so, and every later timed step is skipped. */
#define NOTICK_POLLS 200000UL
static u32 bench_blocks, bench_kb, vbl_count, hz_now;
static void *copybuf;
static u8 hz_stall, hz_said;

static i32 sv_hz(void) { hz_now = HZ(); return 0; }
static u32 hz(void) { xb_supexec(sv_hz); return hz_now; }

/* wait until _hz_200 reaches until; 0 (and hz_stall) when it stops moving first */
static u8 hz_until(u32 until)
{
    u32 last = HZ(), n = 0;
    while ((i32)(HZ() - until) < 0) {
        u32 h = HZ();
        if (h != last) { last = h; n = 0; }
        else if (++n > NOTICK_POLLS) { hz_stall = 1; return 0; }
    }
    return 1;
}

static i32 sv_bench(void)
{
    i32 r;
    u32 f0;
    r = sv_loops(100);
    if (r < 0) { hz_stall = 1; return 0; }
    bench_blocks = (u32)r;
    if (copybuf) {
        r = sv_copykb(copybuf, (u8 *)copybuf + 16384, 100);
        if (r < 0) { hz_stall = 1; return 0; }
        bench_kb = (u32)r;
    }
    if (!hz_until(HZ() + 1)) return 0;
    f0 = RD32(0x466);
    if (!hz_until(HZ() + 200)) return 0;
    vbl_count = RD32(0x466) - f0;
    return 0;
}

/* the report says once, at the step that found it, that the clock stopped */
static void stall_note(const char *where)
{
    if (hz_stall && !hz_said) { hz_said = 1; kv_str("speed.hz_stalled", where); }
}

/* MIDI and the end pause: each runs as ONE supervisor routine that reads the OS input buffer record
   (Iorec: buffer, size, head, tail) directly, so a 2 s listen costs one Supexec instead of thousands of
   trap calls. The listen only looks: it follows the tail the ACIA interrupt moves and never moves the
   head, so every byte stays in the OS buffer for whoever reads MIDI next. Bytes already waiting when it
   starts are reported as midi.pending, not counted. A buffer that fills (the interrupt drops what does
   not fit) ends the count: midi.full, and the count is a lower bound. */
static u32 midi_n, midi_fe, midi_f8, midi_other;
static u16 midi_pending;
static u8 midi_full;
static u8 midi_first[16];
static u16 midi_nfirst;
static u32 mio, kio;       /* Iorec(2) MIDI and Iorec(1) keyboard, fetched in user mode */
static u8 key_hit;

static i32 sv_midi(void)
{
    u32 end = HZ() + (u32)midi_s * 200, buf = RD32(mio), last = HZ(), polls = 0;
    u16 size = RD16(mio + 4), at = RD16(mio + 8);
    if (!size) return 0;
    midi_pending = (u16)((at + size - RD16(mio + 6)) % size);
    while ((i32)(HZ() - end) < 0) {
        u16 tl = RD16(mio + 8);
        u32 h = HZ();
        while (at != tl) {
            u8 b;
            at = (u16)(at + 1 >= size ? 0 : at + 1);
            b = RD8(buf + at);
            midi_n++;
            if (b == 0xfe) midi_fe++;
            else if (b == 0xf8) midi_f8++;
            else midi_other++;
            if (midi_nfirst < 16) midi_first[midi_nfirst++] = b;
        }
        if ((u16)(tl + 1 >= size ? 0 : tl + 1) == RD16(mio + 6)) midi_full = 1;
        if (h != last) { last = h; polls = 0; }
        else if (++polls > NOTICK_POLLS) { hz_stall = 1; break; }
    }
    return 0;
}

static i32 sv_pause(void)
{
    u32 end = HZ() + (u32)pause_s * 200, last = HZ(), polls = 0;
    u16 tail = RD16(kio + 8);
    while ((i32)(HZ() - end) < 0) {
        u32 h = HZ();
        if (RD16(kio + 8) != tail) { key_hit = 1; break; }
        if (h != last) { last = h; polls = 0; }
        else if (++polls > NOTICK_POLLS) { hz_stall = 1; break; }
    }
    return 0;
}

/* ---------------------------------------------------------------- report sections */

/* volatile keeps these byte reads: GCC otherwise merges them into a word load, and a 68000 takes an
   address error on a word read at an odd address (seen in Hatari on the boot sector's offset 11) */
static u32 be32(const volatile u8 *p) { return ((u32)p[0] << 24) | ((u32)p[1] << 16) | ((u32)p[2] << 8) | p[3]; }
static u16 be16(const volatile u8 *p) { return (u16)((p[0] << 8) | p[1]); }
static u16 le16(const volatile u8 *p) { return (u16)(p[0] | (p[1] << 8)); }

static const char *where(u32 a)
{
    a &= 0xffffffUL;   /* a 68000 drives 24 address lines; TOS 1.x keeps the exception number in the top byte */
    if ((a >= 0xfc0000UL && a < 0xff0000UL) || (a >= 0xe00000UL && a < 0xe40000UL)) return "rom";
    if (a >= 0xfa0000UL && a < 0xfc0000UL) return "cart";
    if (a < 0x400) return "low";
    if (a < phystop) return "ram";
    return "other";
}

static void lvec(u32 a, u8 nx, const u32 *ids)
{
    u8 i;
    lhex(a, 8); lc(' '); ls(where(a));
    if (nx) {
        ls(" xbra=");
        for (i = 0; i < nx; i++) { if (i) lc('>'); lid(ids[i]); }
        ls(" end="); lhex(ids[nx], 8); lc(' '); ls(where(ids[nx]));
    }
}

static u32 *crc_table;

static u32 crc32(const u8 *p, u32 n)
{
    u32 c = 0xffffffffUL, i, k;
    for (i = 0; i < 256; i++) {
        c = i;
        for (k = 0; k < 8; k++) c = (c & 1) ? 0xedb88320UL ^ (c >> 1) : c >> 1;
        crc_table[i] = c;
    }
    c = 0xffffffffUL;
    for (i = 0; i < n; i++) c = crc_table[(c ^ p[i]) & 0xff] ^ (c >> 8);
    return c ^ 0xffffffffUL;
}

static void sec_rom_os(void)
{
    step("rom");
    kv_yes("rom.fc0000", has_fc);
    kv_yes("rom.e00000", has_e0);
    if (rom_size) {
        kv_hex("rom.base", rom_base, 8);
        kv_dec("rom.size", rom_size);
        kv_hex("rom.version", be16(romhdr + 2), 4);
        kv_hex("rom.os_beg", be32(romhdr + 8), 8);
        kv_hex("rom.date", be32(romhdr + 0x18), 8);
        kv_hex("rom.conf", be16(romhdr + 0x1c), 4);
        kv_hex("rom.crc32", crc32((const u8 *)rom_base, rom_size), 8);
    }
    step("os");
    kv_hex("os.header", sysbase, 8);
    kv_yes("os.in_ram", (sysbase & 0xffffffUL) < 0xe00000UL);
    if (os_ok) {
        kv_hex("os.version", be16(oshdr + 2), 4);
        kv_hex("os.date", be32(oshdr + 0x18), 8);
        kv_hex("os.conf", be16(oshdr + 0x1c), 4);
    } else kv_str("os.header_error", "not in RAM or the ROM: not read");
    kv_hex("os.gemdos", (u32)gd_sversion() & 0xffff, 4);
    kv_hex("os.end_os", sv_l[5], 8);
    kv_hex("os.exec_os", sv_l[6], 8);
}

static u32 free_largest, free_total, free_blocks;

/* before the probe allocates its own buffers, so the figures show memory as the probe found it */
static void measure_mem(void)
{
    i32 blk[16];
    u16 n = 0;
    free_largest = (u32)gd_malloc(-1);
    while (n < 16) {
        i32 sz = gd_malloc(-1), p;
        if (sz < 16) break;
        p = gd_malloc(sz);
        if (p <= 0) break;
        blk[n++] = p;
        free_total += (u32)sz;
    }
    free_blocks = n;
    while (n) gd_mfree(blk[--n]);
}

static void sec_mem(u32 basepage)
{
    step("mem");
    kv_hex("mem.memctrl", memctrl, 2);
    kv_hex("mem.phystop", phystop, 8);
    kv_hex("mem.membot", sv_l[0], 8);
    kv_hex("mem.memtop", sv_l[1], 8);
    kv_hex("mem.logbase", sv_l[2], 8);
    kv_hex("mem.physbase", (u32)xb_physbase(), 8);
    kv_hex("mem.basepage", basepage, 8);
    kv_dec("mem.free_largest", free_largest);
    kv_dec("mem.free_total", free_total);
    kv_dec("mem.free_blocks", free_blocks);
}

static void sec_sys(void)
{
    u16 i;
    step("sys");
    kv_dec("sys.nflops", sv_w[0]);
    kv_hex("sys.drvbits", sv_l[3], 8);
    kv_dec("sys.bootdev", sv_w[1]);
    kv_hex("sys.conterm", sv_b[0], 2);
    kv_dec("sys.sshiftmd", sv_w[2]);
    kv_dec("sys.seekrate", sv_w[3]);
    kv_hex("sys.shell_p", sv_l[4], 8);
    kv_hex("sys.ssp_start", _ssp_start, 8);         /* the supervisor stack TOS started us with (crt0.S) */
    kv_hex("sys.ssp_own", (u32)_sstack_top, 8);     /* ours, in bss: where it has been since the first instructions */
    kv_dec("sys.hz_200", sv_l[7]);
    kv_dec("sys.frclock", sv_l[8]);
    kv_dec("sys.cookies", ncookies);
    for (i = 0; i < ncookies; i++) {
        keyn("sys.cookie.", i); lid(cookies[i * 2]); lc(' '); lhex(cookies[i * 2 + 1], 8); endl();
    }
    /* On an exception TOS saves the CPU state from $380: the magic $12345678, D0-D7, A0-A7, the exception
       number in the top byte of $3C4, USP, then 16 words of supervisor stack, which start with the 68000's
       exception frame. A warm reset keeps it, power-off clears it, and nothing dates it. */
    kv_yes("crash.record", crashrec[0] == 0x12345678UL);
    if (crashrec[0] == 0x12345678UL) {
        kv_dec("crash.exception", crashrec[17] >> 24);
        kv_hex("crash.usp", crashrec[18], 8);
        key("crash.regs");
        for (i = 1; i <= 16; i++) { if (i > 1) lc(' '); lhex(crashrec[i], 8); }
        endl();
        key("crash.stack");
        for (i = 19; i < 27; i++) { if (i > 19) lc(' '); lhex(crashrec[i], 8); }
        endl();
    }
}

static void sec_vec(void)
{
    u16 i;
    step("vec");
    for (i = 0; i < NVECS; i++) { key2("vec.", VECS[i].name); lvec(vecval[i], vecnx[i], vecxbra[i]); endl(); }
    key("vec.resvector");
    if (resvalid == 0x31415926UL) lvec(resvector, 0, 0); else ls("none");
    endl();
    kv_dec("vblq.slots", nvbls);
    kv_dec("vblq.used", nvblq);
    for (i = 0; i < nvblq; i++) { keyn("vblq.", i); lvec(vblq[i], vblqn[i], vblqx[i]); endl(); }
}

static void sec_video(void)
{
    u16 i, res = vregs[0] & 3;
    step("video");
    kv_dec("video.res", res);
    kv_dec("video.getrez", (u32)xb_getrez());
    kv_hex("video.sync", vregs[1], 2);
    kv_dec("video.hz", res == 2 ? 71 : (vregs[1] & 2) ? 50 : 60);
    kv_dec("video.vbl_per_s", vbl_count);
    kv_str("video.monitor", (mfp[0] & 0x80) ? "colour" : "mono");
    kv_hex("video.base", ((u32)vregs[2] << 16) | ((u32)vregs[3] << 8), 6);
    key("video.palette");
    for (i = 0; i < 16; i++) { if (i) lc(' '); lhex(palette[i], 3); }
    endl();
}

static void sec_ports(void)
{
    static const char names[10][6] = {"aer", "ddr", "iera", "ierb", "imra", "imrb", "vr", "tacr", "tbcr", "tcdcr"};
    static const u8 idx[10] = {1, 2, 3, 4, 9, 10, 11, 12, 13, 14};
    u16 i;
    step("ports");
    kv_hex("ports.gpip", mfp[0], 2);
    for (i = 0; i < 10; i++) { key2("ports.mfp_", names[i]); lhex(mfp[idx[i]], 2); endl(); }
    kv_hex("ports.psg_a", (u32)xb_giread(14), 2);
    kv_yes("ports.printer_ready", bi_bcostat(0) != 0);
    kv_yes("ports.aux_ready", bi_bcostat(1) != 0);
    kv_hex("ports.kbd_acia", acia_k, 2);
    kv_hex("ports.midi_acia", acia_m, 2);
}

static void sec_clock(void)
{
    step("clock");
    kv_hex("clock.date", (u32)gd_tgetdate() & 0xffff, 4);
    kv_hex("clock.time", (u32)gd_tgettime() & 0xffff, 4);
    kv_hex("clock.ikbd", (u32)xb_gettime(), 8);
}

static void sec_drives(void)
{
    u32 map = (u32)bi_drvmap();
    i32 d, info[4];
    char letter[2] = {0, 0};
    step("drives");
    kv_hex("drives.map", map, 8);
    letter[0] = (char)('A' + gd_dgetdrv());
    kv_str("drives.current", letter);
    for (d = 2; d < 16; d++) {
        i32 r;
        if (!(map & (1UL << d))) continue;
        letter[0] = (char)('A' + d);
        r = gd_dfree(info, d + 1);
        if (r < 0) { key2("drives.", letter); ls("error="); lsdec(r); endl(); continue; }
        key2("drives.", letter);
        ls("total="); ldec((u32)info[1] * (u32)info[2] * (u32)info[3]);
        ls(" free="); ldec((u32)info[0] * (u32)info[2] * (u32)info[3]);
        ls(" cluster="); ldec((u32)info[2] * (u32)info[3]);
        endl();
    }
}

static u8 *iobuf;

static void sec_speed(void)
{
    step("speed");
    copybuf = (void *)gd_malloc(32768);
    if ((i32)copybuf <= 0) copybuf = 0;
    xb_supexec(sv_bench);
    if (copybuf) gd_mfree((i32)copybuf);
    stall_note("speed");
    if (bench_blocks) kv_dec("speed.cpu_loops", bench_blocks * 100UL * 2UL);   /* 100 ticks = 0.5 s */
    if (bench_kb) kv_dec("speed.copy_kbps", bench_kb * 2UL);
    if (opt_bench[0] && !hz_stall) {
        u32 t0 = hz(), t1, bytes = 0, seen = t0;
        u16 still = 0;
        i32 fh = 0, r = 0;
        while (1) {
            fh = gd_fopen(opt_bench, 0);
            if (fh < 0) break;
            while ((r = gd_fread(fh, 4096, iobuf)) > 0) bytes += (u32)r;
            gd_fclose(fh);
            t1 = hz();
            if (t1 != seen) { seen = t1; still = 0; }
            else if (++still > 64) { hz_stall = 1; break; }     /* 64 whole reads and the clock never moved */
            if (r < 0 || (u32)(t1 - t0) >= 200) break;
        }
        t1 = hz();
        stall_note("speed.card");
        if (hz_stall) { /* no rate from a stopped clock */ }
        else if (fh < 0 || r < 0) { key("speed.card_error"); lsdec(fh < 0 ? fh : r); endl(); }
        else if (t1 != t0) {
            kv_dec("speed.card_bytes", bytes);
            kv_dec("speed.card_kbps", bytes / 1024UL * 200UL / (t1 - t0));
        }
    }
}

static void sec_midi(void)
{
    u16 i;
    step("midi");
    if (hz_stall) midi_s = 0;           /* a listen timed by a stopped clock would not end */
    kv_dec("midi.listen_ms", (u32)midi_s * 1000UL);
    if (midi_s) {
        mio = (u32)xb_iorec(2);
        xb_supexec(sv_midi);
        stall_note("midi");
        kv_dec("midi.pending", midi_pending);
        kv_yes("midi.full", midi_full);
    }
    kv_dec("midi.bytes", midi_n);
    kv_dec("midi.active_sensing", midi_fe);
    kv_dec("midi.clock", midi_f8);
    kv_dec("midi.other", midi_other);
    if (midi_nfirst) {
        key("midi.first");
        for (i = 0; i < midi_nfirst; i++) { if (i) lc(' '); lhex(midi_first[i], 2); }
        endl();
    }
}

static void sec_level2(void)
{
    step("hw");
    xb_supexec(sv_level2);
    kv_yes("hw.ste_sound", hw_snd);
    kv_yes("hw.blitter", hw_blit);
    kv_yes("hw.mega_rtc", hw_rtc);
    kv_yes("hw.ste_joypads", hw_joy);
    kv_yes("hw.mste_cache", hw_mste);
    kv_yes("hw.sfp004", hw_fpu);
    kv_yes("hw.cart_port", has_cart);
    if (has_cart) kv_hex("hw.cart_magic", cartmagic, 8);
    step("cpu");
    kv_str("cpu.type", cputype == 0 ? "68000" : cputype == 10 ? "68010" : "68020+");
    kv_yes("video.ste_palette", ste_pal);
}

static void sec_floppy(void)
{
    u16 i, sum = 0;
    i32 r;
    char oem[7];
    step("floppy");
    if (sv_w[0] == 0) { kv_str("floppy.a.read", "skipped (no drive)"); return; }
    r = xb_floprd(iobuf, 0, 1, 0, 0, 1);
    kv_sdec("floppy.a.read", r);
    if (r != 0) return;
    for (i = 0; i < 6; i++) { u8 c = iobuf[2 + i]; oem[i] = (char)(c >= 0x20 && c < 0x7f ? c : '.'); }
    oem[6] = 0;
    kv_str("floppy.a.oem", oem);
    kv_hex("floppy.a.serial", ((u32)iobuf[8] << 16) | ((u32)iobuf[9] << 8) | iobuf[10], 6);
    kv_dec("floppy.a.bps", le16(iobuf + 11));
    kv_dec("floppy.a.spc", iobuf[13]);
    kv_dec("floppy.a.res", le16(iobuf + 14));
    kv_dec("floppy.a.fats", iobuf[16]);
    kv_dec("floppy.a.dirs", le16(iobuf + 17));
    kv_dec("floppy.a.sectors", le16(iobuf + 19));
    kv_hex("floppy.a.media", iobuf[21], 2);
    kv_dec("floppy.a.spf", le16(iobuf + 22));
    kv_dec("floppy.a.spt", le16(iobuf + 24));
    kv_dec("floppy.a.sides", le16(iobuf + 26));
    for (i = 0; i < 512; i += 2) sum = (u16)(sum + be16(iobuf + i));
    kv_hex("floppy.a.checksum", sum, 4);
    kv_yes("floppy.a.exec", sum == 0x1234);
}

/* ---------------------------------------------------------------- files and screen */

static i32 write_all(const char *path, const u8 *a, u32 na, const u8 *b, u32 nb)
{
    i32 fh = gd_fcreate(path, 0), r = 0, c;
    u32 off;
    if (fh < 0) return fh;
    for (off = 0; off < na && r >= 0; off += 4096) {
        u32 n = na - off > 4096 ? 4096 : na - off;
        r = gd_fwrite(fh, (i32)n, a + off);
        if (r != (i32)n) r = r < 0 ? r : -1;
    }
    for (off = 0; off < nb && r >= 0; off += 4000) {
        u32 n = nb - off > 4000 ? 4000 : nb - off;
        r = gd_fwrite(fh, (i32)n, b + off);
        if (r != (i32)n) r = r < 0 ? r : -1;
    }
    c = gd_fclose(fh);                  /* GEMDRIVE may write at the close: its error counts */
    if (r >= 0 && c < 0) r = c;
    return r < 0 ? r : 0;
}

static i32 shot_rc;

/* taken before any report line, so it shows the screen the probe started on; its key comes after the format line */
static void screenshot(void)
{
    u8 head[34];
    u16 i, rez = (u16)xb_getrez();
    head[0] = 0; head[1] = (u8)rez;
    for (i = 0; i < 16; i++) { head[2 + 2 * i] = (u8)(palette[i] >> 8); head[3 + 2 * i] = (u8)palette[i]; }
    shot_rc = write_all(opt_shot, head, 34, (const u8 *)xb_physbase(), 32000);
}

static void screenshot_key(void)
{
    key("video.screenshot");
    if (shot_rc < 0) { ls("error="); lsdec(shot_rc); } else ls(opt_shot);
    endl();
}

static void say(const char *s) { gd_cconws(s); }

static void say_dec(u32 v)
{
    char t[12];
    u16 k = 11;
    t[k] = 0;
    do { t[--k] = (char)('0' + v % 10); v /= 10; } while (v);
    gd_cconws(t + k);
}

i32 main(const u8 *cmd)
{
    i32 rc = 0, w = 0;
    parse(cmd);
    measure_mem();
    out = (char *)gd_malloc((i32)(OUTSZ + 4096 + 1024));
    if ((i32)out <= 0) { say("\r\nSTPROBE: not enough memory for its buffers\r\n"); return 4; }
    iobuf = (u8 *)out + OUTSZ;
    crc_table = (u32 *)(out + OUTSZ + 4096);
    say("\r\nSTPROBE 1.0: ");
    xb_supexec(sv_snapshot);
    if (opt_shot[0]) screenshot();      /* first, so it shows the screen the probe started on */
    kv_str("probe.format", "1");        /* always the first report line */
    kv_str("probe.version", "1.0");
    kv_dec("probe.level", level);
    kv_str("probe.cmdline", cmdcopy[0] ? cmdcopy : "(empty)");
    if (opt_shot[0]) screenshot_key();
    sec_rom_os();
    sec_mem((u32)(cmd - 0x80));
    sec_sys();
    sec_vec();
    sec_speed();
    sec_video();
    sec_ports();
    sec_clock();
    sec_drives();
    sec_midi();
    if (level >= 2) {
        sec_level2();
        sec_floppy();
    }
    ln = 0;
    ls("P end lines="); ldec(nlines); ls(" sum="); lhex(lsum, 8);
    emitraw();
    /* GEMDRIVE v1.1.0 mishandles odd-sized transfers: an odd report gets one more line end, which no reader counts */
    if ((outn & 1) && outn < OUTSZ) out[outn++] = '\n';
    trace("report.done", (i32)outn);
    say("\r\n");
    if (use_file) {
        trace("file.start", (i32)outn);
        w = write_all(opt_out, (const u8 *)out, outn, 0, 0);
        trace("file.done", w);
        if (w < 0) rc = 2;
    }
    if (overflow) rc = 3;
    say("TOS "); say_dec(be16(oshdr + 2) >> 8); say("."); say_dec((be16(oshdr + 2) >> 4) & 15); say_dec(be16(oshdr + 2) & 15);
    say(sysbase < 0xe00000UL ? " (in RAM), " : " (ROM), ");
    say_dec(phystop / 1024); say(" KB, largest free block "); say_dec(free_largest / 1024); say(" KB\r\n");
    say("report: "); say_dec(nlines); say(" lines");
    if (use_file) { say(w < 0 ? ", NOT written to " : ", written to "); say(opt_out); }
    if (overflow) say(", BUFFER FULL: truncated");
    say("\r\n");
    trace("screen.done", 0);
    if (pause_s && !hz_stall) {
        kio = (u32)xb_iorec(1);
        xb_supexec(sv_pause);
        if (key_hit) while (gd_cconis()) gd_cnecin();
    }
    trace("mfree", (i32)out);
    w = gd_mfree((i32)out);
    out = 0;
    trace("mfree.done", w);
    trace("exit", rc);
    if (reset_after) {
        /* R=1: do not return to the caller. Under the DevOps runner on TOS 1.00 a probe that returns crashes
           the ST (9 bombs on the real 1040ST, 2026-11-23), so the worker asks for a cold reset instead. */
        say("restarting the ST (R=1)\r\n");
        trace("reset", 0);
        xb_supexec(sv_coldreset);
    }
    return rc;
}
