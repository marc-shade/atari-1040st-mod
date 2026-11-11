/*
 * BOARDPRB.TOS: report what software can see of the ST's board.
 *
 * In supervisor mode (Supexec) it reads the ROM header at $FC0000 (TOS
 * version, build date, country/PAL config), the system variables (memctrl
 * bank config, phystop, _nflops, the OS header pointer, the cookie jar that
 * EmuTOS or TOS 1.06+ build), the shifter resolution and sync registers, the
 * MFP GPIP monitor-detect bit, and it bus-error tests the addresses that
 * only some models decode: STE DMA sound $FF8901, the blitter $FF8A00, the
 * Mega ST clock $FFFC21, STE joypad ports $FF9202, the Mega STE cache
 * $FF8E21, the cartridge port $FA0000 and the 256 KB ROM window $E00000.
 * Then it dumps the ROM (192 KB at $FC0000 for TOS 1.x, else 256 KB at
 * $E00000) to OUTPATH (default
 * C:\TOOLS\ROMDUMP.IMG) so the exact TOS build can be identified by hash.
 *
 * Output: "P key value" lines on the SidecarTridge debug window, the same
 * text on screen and in C:\TOOLS\BOARD.TXT. Exit code 0, or 2 when the
 * ROM dump could not be written.
 *
 * Gaps / not covered: nothing software reads tells how many ROM chips the
 * board has, its revision, or the GLUE/MMU/shifter chip versions; a bus
 * error test shows that something decodes an address, not what it is.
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
extern i32 sv_readable(i32 addr, i32 word);
extern void dbg_putc(i32 c);

static u32 rom_base, rom_size;
static u8 has_fc;
static u8 romhdr[32];
static u8 memctrl, shres, shsync, gpip;
static u32 phystop, sysbase, cookiep, cartmagic, osdate;
static u16 osver;
static u16 nflops;
static u8 has_ste_snd, has_blit, has_rtc, has_joy, has_mste, has_cart, has_e0;
static u32 cookies[48];
static u16 ncookies;
static char text[2048];
static char *tp;

static i32 grab(void)
{
    u16 i;
    /* TOS 1.x lives in the 192 KB window at $FC0000, TOS 2.x/EmuTOS 256K at
       $E00000; test both rather than assume (Hatari's 256K EmuTOS leaves
       $FC0000 undecoded and an unguarded read there bombs). */
    has_fc = (u8)sv_readable(0xfc0000, 1);
    has_e0 = (u8)sv_readable(0xe00000, 1);
    if (has_fc) { rom_base = 0xfc0000UL; rom_size = 0x30000UL; }
    else if (has_e0) { rom_base = 0xe00000UL; rom_size = 0x40000UL; }
    else { rom_base = 0; rom_size = 0; }
    for (i = 0; i < 32; i++) romhdr[i] = rom_size ? *(volatile u8 *)(rom_base + i) : 0;
    memctrl = *(volatile u8 *)0x424;
    phystop = *(volatile u32 *)0x42e;
    nflops = *(volatile u16 *)0x4a6;
    sysbase = *(volatile u32 *)0x4f2;
    /* the running OS, which differs from the ROM under EmuTOS or a RAM TOS */
    osver = *(volatile u16 *)(sysbase + 2);
    osdate = *(volatile u32 *)(sysbase + 0x18);
    cookiep = *(volatile u32 *)0x5a0;
    shres = *(volatile u8 *)0xff8260;
    shsync = *(volatile u8 *)0xff820a;
    gpip = *(volatile u8 *)0xfffa01;
    has_ste_snd = (u8)sv_readable(0xff8901, 0);
    has_blit = (u8)sv_readable(0xff8a00, 1);
    has_rtc = (u8)sv_readable(0xfffc21, 0);
    has_joy = (u8)sv_readable(0xff9202, 1);
    has_mste = (u8)sv_readable(0xff8e21, 0);
    has_cart = (u8)sv_readable(0xfa0000, 1);
    cartmagic = has_cart ? *(volatile u32 *)0xfa0000 : 0;
    ncookies = 0;
    if (cookiep && cookiep < phystop) {
        volatile u32 *c = (volatile u32 *)cookiep;
        while (ncookies < 24 && c[0]) {
            cookies[ncookies * 2] = c[0];
            cookies[ncookies * 2 + 1] = c[1];
            ncookies++;
            c += 2;
        }
    }
    return 0;
}

static void ch(char c) { if (tp < text + sizeof text - 1) *tp++ = c; }
static void str(const char *s) { while (*s) ch(*s++); }
static void hex(u32 v, u16 digits)
{
    static const char hx[] = "0123456789ABCDEF";
    while (digits) { digits--; ch(hx[(v >> (digits * 4)) & 15]); }
}
static void key(const char *k) { str("P "); str(k); ch(' '); }
static void nl(void) { str("\r\n"); }
static void yesno(const char *k, u8 v) { key(k); str(v ? "yes" : "no"); nl(); }
static u32 be32(const u8 *p) { return ((u32)p[0] << 24) | ((u32)p[1] << 16) | ((u32)p[2] << 8) | p[3]; }
static u16 be16(const u8 *p) { return (u16)((p[0] << 8) | p[1]); }

i32 main(const u8 *cmd)
{
    char outpath[64];
    u16 i, n = cmd[0], k = 0;
    i32 fh, wrote = -1;
    u32 off;

    for (i = 1; i <= n && i < 127 && k < 63; i++)
        if (cmd[i] != ' ') outpath[k++] = (char)cmd[i];
    outpath[k] = 0;
    if (!k) { const char *d = "C:\\TOOLS\\ROMDUMP.IMG"; while (*d) outpath[k++] = *d++; outpath[k] = 0; }

    xb_supexec(grab);

    fh = rom_size ? gd_fcreate(outpath, 0) : -1;
    if (fh >= 0) {
        wrote = 0;
        for (off = 0; off < rom_size; off += 8192) {
            i32 r = gd_fwrite(fh, 8192, (const void *)(rom_base + off));
            if (r != 8192) break;
            wrote += r;
        }
        gd_fclose(fh);
    }

    tp = text;
    key("rom_base"); hex(rom_base, 8); nl();
    yesno("rom_fc0000", has_fc);
    key("rom_version"); hex(be16(romhdr + 2), 4); nl();
    key("rom_date"); hex(be32(romhdr + 0x18), 8); nl();
    key("rom_conf"); hex(be16(romhdr + 0x1c), 4); nl();
    key("rom_dosdate"); hex(be16(romhdr + 0x1e), 4); nl();
    key("rom_os_beg"); hex(be32(romhdr + 8), 8); nl();
    key("os_header"); hex(sysbase, 8); nl();
    key("os_version"); hex(osver, 4); nl();
    key("os_date"); hex(osdate, 8); nl();
    key("memctrl"); hex(memctrl, 2); nl();
    key("phystop"); hex(phystop, 8); nl();
    key("nflops"); hex(nflops, 4); nl();
    key("shifter_res"); hex(shres & 3, 2); nl();
    key("sync"); hex(shsync, 2); nl();
    key("gpip"); hex(gpip, 2); nl();
    yesno("ste_dma_sound", has_ste_snd);
    yesno("blitter", has_blit);
    yesno("mega_rtc", has_rtc);
    yesno("ste_joypads", has_joy);
    yesno("mste_cache", has_mste);
    yesno("rom_e00000", has_e0);
    yesno("cart_port", has_cart);
    key("cart_magic"); hex(cartmagic, 8); nl();
    key("cookies"); hex(ncookies, 2); nl();
    for (i = 0; i < ncookies; i++) {
        u32 name = cookies[i * 2];
        str("P cookie ");
        ch((char)(name >> 24)); ch((char)(name >> 16)); ch((char)(name >> 8)); ch((char)name);
        ch(' '); hex(cookies[i * 2 + 1], 8); nl();
    }
    key("romdump"); str(outpath); ch(' '); hex((u32)wrote, 8); nl();
    *tp = 0;

    gd_cconws(text);
    for (tp = text; *tp; tp++) {
        if (*tp == '\r') continue;
        dbg_putc((u8)*tp);
    }
    fh = gd_fcreate("C:\\TOOLS\\BOARD.TXT", 0);
    if (fh >= 0) {
        u32 len = 0;
        while (text[len]) len++;
        gd_fwrite(fh, (i32)len, text);
        gd_fclose(fh);
    }
    return rom_size && wrote == (i32)rom_size ? 0 : 2;
}
