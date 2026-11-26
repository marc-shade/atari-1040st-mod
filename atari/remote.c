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
 * in accessory context (never from an interrupt), D:\REMOTE\CMD.TXT is read (poll):
 *   - Reading: Fread in even chunks of CHUNK (2,000) bytes until one returns fewer than asked (EOF: GEMDRIVE v1.1.0's
 *     Fread returns what the card file holds and 0 after it) or BATCH_MAX bytes are in. Nothing depends on how a read
 *     past the end answers: the batch is run only when its own count and sum check out.
 *   - Header: "RC1 <session:8 hex> <seq:decimal> <count:decimal> <sum:4 hex>\r\n". The sum is the 16-bit sum of the
 *     bytes of the first <count> lines after it; bytes after those lines are ignored. A batch whose session and seq
 *     are the last one seen is skipped. The batch present at the first look (after a reset or load) is only recorded
 *     as seen: it is neither run nor answered. A header that does not start "RC1 <8 hex> <decimal>" is ignored.
 *   - A batch that is seen is run at most once: it is marked seen before its commands run. A bad header, fewer than
 *     <count> complete lines, or a wrong sum is answered "err" with "E 0 header|count|sum" and nothing runs.
 *   - The ACK is kept until it is written. When ACK.TXT cannot be written the same ACK is retried on later ticks
 *     (no new batch is read meanwhile) and the commands are not run again.
 * ACK.TXT:
 *   RC1 <session> <seq> ok|err <mouse x> <mouse y> <rez>
 *   [E <index> <reason word>]        index 0: the header (reason header, count or sum); 1-based: the first command
 *                                    that failed, none after it run
 *   [V REMOTE 1 rom=<crc> inject=rom|ring|none menu=<id> shift=<Kbshift, 2 hex> buttons=<held-button mask>]
 *                                    (after hello; buttons is graf_mkstate's mask: bit 0 left, bit 1 right)
 * ACK.TXT is written as ACK.TMP, then an old ACK.TXT is deleted (GEMDOS rename refuses an existing name), then
 * ACK.TMP is renamed. An odd-sized ACK gets one space before its last "\r\n" (GEMDRIVE writes even counts only).
 * Commands in this version: hello (rewrite KEYTBL.BIN: Keytbl's unshifted, shifted and Caps Lock tables, 128 bytes
 * each); shot (SCREEN.PI, below); the mouse commands (below). Anything else: err, "E <i> unknown". Trailing spaces on
 * a command line are ignored (the host pads a batch to an even size that way).
 *
 * Mouse: move <x> <y>, down l|r, up l|r, click <x> <y> l|r, dclick <x> <y> (left), drag <x1> <y1> <x2> <y2> (left).
 * click, dclick and drag start from no button held (they release any held one first); build chords with down/up.
 * Coordinates are screen pixels; a point outside the current resolution (low 320 x 200, medium 640 x 200, high
 * 640 x 400) is refused with "E <i> range" before anything is sent; a malformed line is "E <i> args". Every packet is
 * one IKBD relative packet [$F8 | held buttons, dx, dy] handed to the live mousevec (aes.S mouse_packet: Supexec,
 * IPL 6, accessory context only), then a 20 ms AES timer wait so GEM sees it. A move reads the position with
 * graf_mkstate, sends deltas of at most 100 per packet, reads back and corrects, four rounds in all; still more than
 * 1 pixel off: "E <i> move". The held buttons stay set in the packets of a move (a drag). After a button edge the
 * pointer stays still for 600 ms before it moves again or a new press (down, click, dclick, drag) starts: the AES
 * reports a press only once its double-click wait is over, with the pointer position of that moment (in Hatari a
 * drag that moved 400 ms after the press was taken as a click where the pointer had gone; 500 ms worked), and a
 * press inside that wait counts as a second click (two click commands at one pixel became a double-click). A click
 * or double-click is all its edges inside one command; up to its last press they are at least 5 ticks of the 200 Hz
 * timer apart within one accessory turn (no AES wait, so another program's time slice cannot split a double-click),
 * then the last press is held over one 20 ms AES wait (so a program sees the button down) and released. click,
 * dclick and drag first release any button still held (a dclick after "down l" would otherwise lose its first
 * press). shot while
 * a button is held releases it and answers "E <i> held" with nothing captured (its screen lock could wait for ever
 * behind a program tracking that button). When the batch ends, ran or failed, every button still held is released
 * (one packet).
 *
 * shot: wind_update(BEG_UPDATE) (it blocks while another program holds the screen, a dropped menu or a dialog: TOS
 * 1.00 has no check-and-return mode, so the batch then takes as long as that program does and the host times out),
 * Vsync, the resolution (Getrez), the 16 palette words (Setcolor(i, -1)) and the 32,000 bytes at Physbase copied into
 * bss, wind_update(END_UPDATE); then SCREEN.TMP is written in 4,000-byte chunks (34 + 32,000 = 32,034 bytes, even:
 * resolution word, 16 palette words, screen: the STPROBE/Degas format), an old SCREEN.PI is deleted and SCREEN.TMP is
 * renamed to it. The shot is taken before the batch's later commands and the ACK, so the ACK's mouse position is
 * from after the copy.
 *
 * GEMDRIVE v1.1.0 rules kept: every path handed to Fopen/Fcreate/Fdelete/Frename sits in a 256-byte zero-padded
 * buffer, reads and writes are even-sized and at most 4,000 bytes, no Fseek, the Fclose result counts.
 * Files written: only D:\REMOTE\ACK.TXT, ACK.TMP, KEYTBL.BIN, SCREEN.TMP and SCREEN.PI.
 *
 * Gaps / not covered: GEMDRIVE v1.1.0's Fread is known only from reading its source (md-devops gemdrive.s .Fread_core,
 * rp/src/gemdrive.c handleReadBuffCall), not from a real ST: end of file shows as a short read there, and an odd-sized
 * read comes back with its last byte unswapped (hence the host's even padding). A batch longer than BATCH_MAX bytes
 * loses its lines past that and is refused by count or sum. Desk menu clicks (AC_OPEN) are ignored. Tested in Hatari
 * only (atari/test_remote_hatari.py), with Hatari's GEMDOS drive standing in for GEMDRIVE; the "ring" and "none"
 * answers are not reached on Marc's ROM. Mouse: tested in low resolution only; the 600 ms settle is measured against
 * Hatari's default double-click rate, not a rate set slower with the Control Panel, nor on the real ST; a program
 * that replaces mousevec or scales the motion gets "E <i> move" after four rounds; that a busy program cannot
 * split a double-click is reasoned from the pacing, not provoked in a test; the right button is not exercised by
 * any test.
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
extern u8 *shot_buf(void);
extern i32 xb_physbase(void);
extern i32 xb_vsync(void);
extern i32 xb_setcolor(i32 index, i32 color);
extern i32 wind_update(i32 mode);
extern i32 bi_kbshift(i32 mode);
extern i32 sv_readable(i32 addr, i32 word);
extern i32 evnt_timer(i32 ms);
extern i32 mouse_packet(i32 b0, i32 dx, i32 dy);

#define VERSION "1"
#define MU_MESAG 0x10
#define MU_TIMER 0x20
#define POLL_MS 200
#define ROM_BASE 0xFC0000UL
#define ROM_SIZE 0x30000UL             /* 192 KB */
#define ROM_CRC 0xD331AF30UL           /* Marc's TOS 1.00 (1040ST, dumped 2026-10-25) */
#define CHUNK 2000                     /* one Fread: even, under GEMDRIVE's 4,000-byte limit */
#define SHOT_CHUNK 4000                /* one Fwrite of a shot: even, GEMDRIVE's limit */
#define SHOT_SIZE (34 + 32000)
#define BATCH_MAX 6000                 /* CMD.TXT bytes kept: a multiple of CHUNK */
#define PACE_MS 20                     /* the AES timer wait after every mouse packet */
#define STEP_MAX 100                   /* the largest delta in one packet */
#define SETTLE_MS 600                  /* after a button edge, before the pointer moves or a new press starts */
#define EDGE_TICKS 5                   /* 200 Hz ticks between the edges of a click or double-click (>= 20 ms) */
#define MOVE_ROUNDS 4                  /* a move, then up to 3 corrections */
#define IK_LEFT 2                      /* IKBD packet button bits */
#define IK_RIGHT 1

static char path[256], path2[256];
static char cmdbuf[BATCH_MAX + 2];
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
static int started;                    /* the first look at CMD.TXT is done */
static int ack_pending;                /* ack[0..ack_len) still has to reach ACK.TXT */
static i32 ack_len;
static int held;                       /* the IKBD button bits this accessory pressed and has not released */
static int edged;                      /* a button edge was sent since the pointer last moved */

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

/* ---- shot ---- */

/* SCREEN.PI: 0 when written */
static int do_shot(void)
{
    i32 fh, w = 0, c, off, n, rez;
    int i;
    const u8 *scr;
    u8 *shotbuf = shot_buf();
    wind_update(1);                                  /* BEG_UPDATE: the screen is ours until END_UPDATE */
    xb_vsync();
    rez = xb_getrez();
    shotbuf[0] = 0;
    shotbuf[1] = (u8)rez;
    for (i = 0; i < 16; i++) {
        u16 col = (u16)xb_setcolor(i, -1) & 0x0fff;
        shotbuf[2 + 2 * i] = (u8)(col >> 8);
        shotbuf[3 + 2 * i] = (u8)col;
    }
    scr = (const u8 *)xb_physbase();
    for (off = 0; off < 32000; off++) shotbuf[34 + off] = scr[off];
    wind_update(0);                                  /* END_UPDATE */
    gd_fdelete(at(path, "D:\\REMOTE\\SCREEN.TMP"));    /* a leftover from a write that stopped half way */
    fh = gd_fcreate(path, 0);
    if (fh < 0) return -1;
    for (off = 0; off < SHOT_SIZE && w >= 0; off += SHOT_CHUNK) {
        n = SHOT_SIZE - off > SHOT_CHUNK ? SHOT_CHUNK : SHOT_SIZE - off;
        w = gd_fwrite(fh, n, shotbuf + off);
        if (w != n) w = -1;
    }
    c = gd_fclose(fh);
    if (w < 0 || c < 0) return -1;
    gd_fdelete(at(path2, "D:\\REMOTE\\SCREEN.PI"));     /* Frename will not replace an existing name */
    return gd_frename(at(path, "D:\\REMOTE\\SCREEN.TMP"), path2) >= 0 ? 0 : -1;
}

/* ---- the mouse ---- */

/* one packet with the held buttons and this motion, then PACE_MS for GEM to see it */
static void packet(i32 dx, i32 dy)
{
    mouse_packet(0xF8 | held, dx & 0xff, dy & 0xff);
    evnt_timer(PACE_MS);
}

/* the 200 Hz system timer (_hz_200, $4BA: supervisor memory) */
static volatile u32 hz_now;
static i32 sv_hz200(void)
{
    volatile const u32 *hz = (volatile const u32 *)0x4BAUL;
    __asm__ ("" : "+a" (hz));                          /* a plain pointer to GCC: low memory, not "address 0" */
    hz_now = *hz;
    return 0;
}
static u32 hz200(void) { xb_supexec(sv_hz200); return hz_now; }

/* after a button edge, wait out the AES double-click time once, so what comes next is neither read as part of that
   click nor placed where the pointer goes next */
static void settle(void)
{
    if (edged) {
        evnt_timer(SETTLE_MS);
        edged = 0;
    }
}

/* the pointer to (x, y), already checked against the screen: 0 there (within 1 pixel), -1 not */
static int move_to(i32 x, i32 y)
{
    i16 ms[4];
    i32 dx, dy, sx, sy;
    int round;
    for (round = 0; round < MOVE_ROUNDS; round++) {
        graf_mkstate(ms);
        dx = x - ms[0];
        dy = y - ms[1];
        if (!dx && !dy) return 0;
        settle();
        while (dx || dy) {
            sx = dx > STEP_MAX ? STEP_MAX : dx < -STEP_MAX ? -STEP_MAX : dx;
            sy = dy > STEP_MAX ? STEP_MAX : dy < -STEP_MAX ? -STEP_MAX : dy;
            packet(sx, sy);
            dx -= sx;
            dy -= sy;
        }
    }
    graf_mkstate(ms);
    dx = x - ms[0];
    dy = y - ms[1];
    return (dx >= -1 && dx <= 1 && dy >= -1 && dy <= 1) ? 0 : -1;
}

/* one button edge at the pointer's position */
static void button(int bit, int down)
{
    held = down ? held | bit : held & ~bit;
    packet(0, 0);
    edged = 1;
}

/* a click (presses 1) or double-click (presses 2) where the pointer is. Every edge up to the last press is paced by
   the 200 Hz timer inside this one accessory turn, so no other program's time slice can stretch the gap between the
   presses past the double-click time (the AES gets each edge through mousevec as it happens); with the last press
   held the accessory waits PACE_MS on the AES timer, so a program can see the button down, then releases it and
   waits PACE_MS again. */
static void clicks(int bit, int presses)
{
    u32 t0, spins;
    int i, n = 2 * presses;
    for (i = 0; i < n; i++) {
        held = (i & 1) ? held & ~bit : held | bit;
        mouse_packet(0xF8 | held, 0, 0);
        if (i >= n - 2) {
            evnt_timer(PACE_MS);
        } else {
            t0 = hz200();
            for (spins = 0; hz200() - t0 < EDGE_TICKS && spins < 100000UL; spins++) ;   /* a stopped clock ends it */
        }
    }
    edged = 1;
}

/* every button this accessory holds up again (batch end, any error) */
static void release_all(void)
{
    if (held) {
        held = 0;
        packet(0, 0);
        edged = 1;
    }
}

/* the arguments of a mouse command: decimal numbers (a leading '-' allowed, so a negative one reads as out of range)
   and, last, an optional l or r. -> how many numbers, -1 when the line is not that shape */
static int args(const char *s, i32 *num, int max, int *bit)
{
    int n = 0, neg;
    i32 v;
    *bit = 0;
    for (;;) {
        if (*s == 0) return n;
        if (*s != ' ') return -1;
        while (*s == ' ') s++;
        if ((s[0] == 'l' || s[0] == 'r') && (s[1] == 0 || s[1] == ' ')) {
            if (*bit) return -1;
            *bit = s[0] == 'l' ? IK_LEFT : IK_RIGHT;
            s++;
            while (*s == ' ') s++;
            return *s ? -1 : n;
        }
        neg = *s == '-';
        if (neg) s++;
        if (*s < '0' || *s > '9' || n == max) return -1;
        for (v = 0; *s >= '0' && *s <= '9'; s++) {
            if (v > 99999) return -1;
            v = v * 10 + (*s - '0');
        }
        num[n++] = neg ? -v : v;
    }
}

/* the word after the command name, or 0 when line does not start with name followed by a space or its end */
static const char *after(const char *line, const char *name)
{
    while (*name) if (*line++ != *name++) return 0;
    return (*line == ' ' || *line == 0) ? line : 0;
}

/* a point on the screen in the current resolution: low 320 x 200, medium 640 x 200, high 640 x 400 */
static int on_screen(i32 x, i32 y)
{
    i32 rez = xb_getrez(), w = rez == 0 ? 320 : 640, h = rez == 2 ? 400 : 200;
    return x >= 0 && x < w && y >= 0 && y < h;
}

/* a mouse command: 0 done, 1 not a mouse command, else *why set and -1 */
static int mouse_cmd(const char *line, const char **why)
{
    const char *a;
    i32 v[4];
    int bit;
    if ((a = after(line, "move")) != 0) {
        if (args(a, v, 2, &bit) != 2 || bit) goto bad;
        if (!on_screen(v[0], v[1])) goto range;
        if (move_to(v[0], v[1]) < 0) goto missed;
    } else if ((a = after(line, "down")) != 0 || (a = after(line, "up")) != 0) {
        if (args(a, v, 0, &bit) != 0 || !bit) goto bad;
        if (line[0] == 'd') settle();                      /* a new press is not part of an earlier click */
        button(bit, line[0] == 'd');
    } else if ((a = after(line, "click")) != 0) {
        if (args(a, v, 2, &bit) != 2 || !bit) goto bad;
        if (!on_screen(v[0], v[1])) goto range;
        release_all();
        if (move_to(v[0], v[1]) < 0) goto missed;
        settle();
        clicks(bit, 1);
    } else if ((a = after(line, "dclick")) != 0) {
        if (args(a, v, 2, &bit) != 2 || bit) goto bad;
        if (!on_screen(v[0], v[1])) goto range;
        release_all();
        if (move_to(v[0], v[1]) < 0) goto missed;
        settle();
        clicks(IK_LEFT, 2);
    } else if ((a = after(line, "drag")) != 0) {
        if (args(a, v, 4, &bit) != 4 || bit) goto bad;
        if (!on_screen(v[0], v[1]) || !on_screen(v[2], v[3])) goto range;
        release_all();
        if (move_to(v[0], v[1]) < 0) goto missed;
        settle();
        button(IK_LEFT, 1);
        if (move_to(v[2], v[3]) < 0) goto missed;
        button(IK_LEFT, 0);
    } else {
        return 1;
    }
    return 0;
bad:
    *why = "args";
    return -1;
range:
    *why = "range";
    return -1;
missed:
    *why = "move";
    return -1;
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
    p = put_num(p, ms[2] & 3);
    return put_str(p, "\r\n");
}

/* ---- the batch ---- */

static int is_hex(char c) { return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'); }

/* the command line s (NUL-terminated, trailing spaces already cut) equals word */
static int line_is(const char *s, const char *word)
{
    while (*word) if (*s++ != *word++) return 0;
    return *s == 0;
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

/* CMD.TXT into cmdbuf: 0 read (*len bytes), 1 no such file, -1 could not be read (nothing is known of the batch) */
static int read_batch(i32 *len)
{
    i32 fh, n, total = 0;
    fh = gd_fopen(at(path, "D:\\REMOTE\\CMD.TXT"), 0);
    if (fh < 0) return (fh == -33 || fh == -34) ? 1 : -1;     /* EFILNF, EPTHNF */
    while (total < BATCH_MAX) {
        n = gd_fread(fh, CHUNK, cmdbuf + total);
        if (n < 0 || n > CHUNK) { gd_fclose(fh); return -1; }
        total += n;
        if (n < CHUNK) break;                                 /* a short read, or 0: the end of the file */
    }
    if (gd_fclose(fh) < 0) return -1;
    cmdbuf[total] = 0;
    *len = total;
    return 0;
}

/* the ACK for a batch, left in ack[] for deliver_ack to write */
static void make_ack(const char *session, u32 seq, int err, const char *why, int hello)
{
    char *p;
    int i;
    i16 ms[4];
    graf_mkstate(ms);
    p = put_str(ack, "RC1 ");
    for (i = 0; i < 8; i++) *p++ = session[i];
    *p++ = ' ';
    p = put_num(p, (i32)seq);
    p = put_str(p, err >= 0 ? " err " : " ok ");
    p = put_num(p, ms[0]);
    *p++ = ' ';
    p = put_num(p, ms[1]);
    *p++ = ' ';
    p = put_num(p, xb_getrez());
    p = put_str(p, "\r\n");
    if (err >= 0) {
        p = put_str(p, "E ");
        p = put_num(p, err);
        *p++ = ' ';
        p = put_str(p, why);
        p = put_str(p, "\r\n");
    }
    if (hello) p = put_version(p);
    if ((p - ack) & 1) { p[-2] = ' '; p[-1] = '\r'; *p++ = '\n'; }   /* even length: a space before the last \r\n */
    ack_len = (i32)(p - ack);
    ack_pending = 1;
}

static void deliver_ack(void)
{
    if (write_ack(ack, ack_len) >= 0) ack_pending = 0;
}

/* one look at CMD.TXT: run it when it is a batch not seen before, once */
static void poll(void)
{
    i32 n, count = 0, sum = 0, blen;
    char *s, *p, *session, *body, *end, *q, *line;
    u32 seq = 0;
    int i, idx, err = -1, hello = 0, r;
    const char *why = 0;

    if (ack_pending) { deliver_ack(); return; }          /* the batch ran; its answer is not out yet */
    r = read_batch(&n);
    if (r < 0) return;
    if (r == 1) { started = 1; return; }
    s = cmdbuf;
    if (n < 15 || s[0] != 'R' || s[1] != 'C' || s[2] != '1' || s[3] != ' ') { started = 1; return; }
    session = s + 4;
    for (i = 0; i < 8; i++) if (!is_hex(session[i])) { started = 1; return; }
    if (session[8] != ' ') { started = 1; return; }
    p = session + 9;
    if (*p < '0' || *p > '9') { started = 1; return; }
    for (i = 0; *p >= '0' && *p <= '9'; i++, p++) {
        if (i == 9) { started = 1; return; }
        seq = seq * 10 + (u32)(*p - '0');
    }
    if (*p != ' ' && *p != '\r' && *p != '\n') { started = 1; return; }
    if (have_last && seq == last_seq) {
        for (i = 0; i < 8 && session[i] == last_session[i]; i++) ;
        if (i == 8) { started = 1; return; }               /* seen already */
    }
    for (i = 0; i < 8; i++) last_session[i] = session[i];
    last_seq = seq;
    have_last = 1;
    if (!started) { started = 1; return; }                 /* there before this accessory ran: seen, not run */

    /* " <count:decimal> <sum:4 hex>\r\n", then the lines the sum covers */
    end = cmdbuf + n;
    why = "header";
    if (*p != ' ') goto refuse;
    p++;
    if (*p < '0' || *p > '9') goto refuse;
    for (i = 0; *p >= '0' && *p <= '9'; i++, p++) {
        if (i == 4) goto refuse;
        count = count * 10 + (*p - '0');
    }
    if (*p != ' ') goto refuse;
    p++;
    for (i = 0; i < 4; i++, p++) {
        if (!is_hex(*p)) goto refuse;
        sum = sum * 16 + (*p <= '9' ? *p - '0' : *p - 'a' + 10);
    }
    if (p[0] != '\r' || p[1] != '\n') goto refuse;
    body = p + 2;
    why = "count";
    if (count < 1) goto refuse;
    q = body;
    for (i = 0; i < count; i++) {
        while (q < end && *q != '\n') q++;
        if (q >= end) goto refuse;                         /* fewer complete lines than the header says */
        q++;
    }
    blen = (i32)(q - body);
    {
        u32 t = 0;
        for (i = 0; i < blen; i++) t += (u8)body[i];
        why = "sum";
        if ((t & 0xffff) != (u32)sum) goto refuse;
    }

    why = 0;
    line = body;
    for (idx = 1; idx <= count && err < 0; idx++) {
        char *e = line, *t;
        while (*e != '\n') e++;
        *e = 0;
        t = e;
        while (t > line && (t[-1] == '\r' || t[-1] == ' ')) *--t = 0;
        if (t == line) { err = idx; why = "empty"; }
        else if (line_is(line, "hello")) {
            if (write_keytbl() < 0) { err = idx; why = "keytbl"; }
            else hello = 1;
        } else if (line_is(line, "shot")) {
            if (held) {                                    /* the screen lock could wait for ever with it held */
                release_all();
                err = idx;
                why = "held";
            } else if (do_shot() < 0) { err = idx; why = "shot"; }
        } else if ((r = mouse_cmd(line, &why)) < 0) {
            err = idx;
        } else if (r == 1) {
            err = idx;
            why = "unknown";
        }
        line = e + 1;
    }
    release_all();                                         /* nothing stays held after a batch, ended or failed */
    make_ack(session, seq, err, why, hello);
    deliver_ack();
    return;
refuse:
    make_ack(session, seq, 0, why, 0);
    deliver_ack();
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
