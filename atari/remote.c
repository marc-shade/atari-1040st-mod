/*
 * REMOTE.ACC: the ST side of ST computer use (spec docs/superpowers/specs/2026-11-26-st-computer-use-design.md,
 * protocol in docs/superpowers/plans/2026-11-26-st-computer-use.md). A desk accessory loaded from the boot floppy's
 * root; the host drives it through files in D:\REMOTE\ (the cartridge's GEMDRIVE folder in DevOps [G] mode).
 *
 * Start: appl_init, menu_register("  Remote"), then the ROM check, once: CRC-32 of the 192 KB at $FC0000.
 *   inject = rom   when the CRC is $D331AF30 (Marc's TOS 1.00, using its private scancode routine)
 *            ring  else, when Iorec(1) returns a sane keyboard record
 *            none  else
 * Loop: evnt_multi(MU_TIMER | MU_MESAG, 200 ms) for ever (a zero delay misbehaves on TOS 1.00). After each return,
 * in accessory context (never from an interrupt), D:\REMOTE\CMD.TXT is read (poll):
 *   - Reading: Fread in even chunks of CHUNK (2,000) bytes until EOF or BATCH_MAX bytes are in. At BATCH_MAX,
 *     one 2-byte read checks for EOF without seeking.
 *   - Header: "RC1 <session:8 hex> <seq:decimal> <count:decimal> <sum:4 hex>\r\n". The sum is the 16-bit sum of the
 *     entire body, including the optional pad space following the last command's CRLF. Sequences at or below
 *     the active session's highest seen sequence are skipped. The batch present at the first look is only recorded
 *     as seen: it is neither run nor answered. A header that does not start "RC1 <8 hex> <decimal>" is ignored.
 *   - An invalid header, body framing, or sum gives "E 0 header|count|sum" before any commands run.
 *   - The ACK is kept until it is written. When ACK.TXT cannot be written the same ACK is retried on later ticks
 *     (no new batch is read meanwhile) and the commands are not run again.
 * ACK.TXT:
 *   RC1 <session> <seq> ok|err <mouse x> <mouse y> <rez>
 *   [E <index> <reason word>]        index 0: the header (reason header, count or sum); 1-based: the first command
 *                                    that failed, none after it run
 *   [V REMOTE 1 rom=<crc> inject=rom|ring|none menu=<id> shift=<Kbshift, 2 hex> buttons=<held-button mask>[ shot=live]]
 *   (shot=live: built with REMOTE_LIVE_SCREEN, as GEMCTL.ACC is; its shot takes no AES lock)
 *                                    (after hello; buttons is graf_mkstate's mask: bit 0 left, bit 1 right)
 * ACK.TXT is written as ACK.TMP, then an old ACK.TXT is deleted (GEMDOS rename refuses an existing name), then
 * ACK.TMP is renamed. An odd-sized ACK gets one space before its last "\r\n" (GEMDRIVE writes even counts only).
 * Commands in this version: hello (rewrite KEYTBL.BIN: Keytbl's unshifted, shifted and Caps Lock tables, 128 bytes
 * each); shot (SCREEN.PI, below); mouse and keyboard commands; wait <ms> (AES timer, 1 to 5000 ms).
 * Anything else: err, "E <i> unknown". Trailing spaces within a command line are ignored.
 * key <sc> d|u sends one edge; tap <sc> [sca] presses and releases a chord, then yields to AES.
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
 * press). shot while any button or key is held releases everything and answers "E <i> held" with nothing
 * captured. Every batch releases the buttons and keys it still holds before its ACK, including after errors.
 *
 * shot copies the resolution, palette and 32,000 bytes at Physbase into bss after Vsync. REMOTE.ACC holds
 * the AES update lock for the copy. GEMCTL.ACC samples the live display without that lock so an open menu
 * can be inspected and closed remotely. The cursor may move during the copy. A changed screen base or
 * resolution during live capture, or a failed lock operation in REMOTE.ACC, returns "E <i> screen".
 * After capture, SCREEN.TMP is written in 4,000-byte chunks (34 + 32,000 = 32,034 bytes, even:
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
extern i32 rom_key_edge(i32 scan, i32 check_room, i32 ignore_caps);

#ifndef REMOTE_ROOT
#define REMOTE_ROOT "D:\\REMOTE\\"
#endif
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
#define KEY_PACE_MS 20                 /* AES timer wait between taps */
#define KEY_SHIFT 0x2A
#define KEY_CONTROL 0x1D
#define KEY_ALT 0x38
#define KEY_CAPS 0x3A
#define MOD_SHIFT 1
#define MOD_CONTROL 2
#define MOD_ALT 4

enum { INJECT_NONE, INJECT_RING, INJECT_ROM };

static char path[256], path2[256];
static char cmdbuf[BATCH_MAX + 2];
static char ack[256];
static u8 keytbl[384];
static u32 crc_table[256];
static u32 rom_crc;
static u8 crash_record[108];            /* TOS 1.00 proc_lives through proc_stk */
enum { REPLY_PLAIN, REPLY_VERSION, REPLY_CRASH };
static int inject;
static i32 menu_id = -1;
static char last_session[9];
static u32 last_seq;
static int have_last;
static int started;                    /* the first look at CMD.TXT is done */
static int ack_pending;                /* ack[0..ack_len) still has to reach ACK.TXT */
static i32 ack_len;
static int held;                       /* the IKBD button bits this accessory pressed and has not released */
static int edged;                      /* a button edge was sent since the pointer last moved */
static u8 keys[128];                    /* ROM make codes pressed by this accessory */
static int keys_held;
static int caps_changed;               /* restore the Caps Lock toggle at batch end */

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

/* Iorec(1) prefix: buffer pointer, byte capacity, head, tail. */
struct keyboard_ring {
    volatile u32 *data;
    u16 size, head, tail;
};

static volatile struct keyboard_ring *ring;

static i32 sv_iorec_sane(void)
{
    u32 buf;
    u16 size, head, tail;
    if (!ring || ((u32)ring & 1) || (u32)ring > 0x400000UL - sizeof *ring) return 0;
    buf = (u32)ring->data;
    size = ring->size;
    head = ring->head;
    tail = ring->tail;
    return buf && !(buf & 1) && buf <= 0x400000UL - size && size >= 4 && !(size & 3)
           && head < size && tail < size && !((head | tail) & 3);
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
    gd_fdelete(at(path, REMOTE_ROOT "KEYTBL.BIN"));    /* Fcreate's truncation is not relied on */
    fh = gd_fcreate(path, 0);
    if (fh < 0) return -1;
    w = gd_fwrite(fh, sizeof keytbl, keytbl);
    c = gd_fclose(fh);
    return (w == (i32)sizeof keytbl && c >= 0) ? 0 : -1;
}

/* ---- shot ---- */

/* SCREEN.PI: 0 when written, -1 for file I/O, -2 if the screen was unavailable. */
static int do_shot(void)
{
    i32 fh, w = 0, c, off, n, rez;
    int i;
    const u8 *scr;
    u8 *shotbuf = shot_buf();
#ifndef REMOTE_LIVE_SCREEN
    if (wind_update(1) <= 0) return -2;               /* BEG_UPDATE */
#endif
    xb_vsync();
    rez = xb_getrez();
    scr = (const u8 *)xb_physbase();
    shotbuf[0] = 0;
    shotbuf[1] = (u8)rez;
    for (i = 0; i < 16; i++) {
        u16 col = (u16)xb_setcolor(i, -1) & 0x0fff;
        shotbuf[2 + 2 * i] = (u8)(col >> 8);
        shotbuf[3 + 2 * i] = (u8)col;
    }
    for (off = 0; off < 32000; off++) shotbuf[34 + off] = scr[off];
#ifdef REMOTE_LIVE_SCREEN
    if (rez != xb_getrez() || scr != (const u8 *)xb_physbase()) return -2;
#else
    if (wind_update(0) <= 0) {                        /* END_UPDATE */
        wind_update(0);                              /* release a lock still owned after the failed call */
        return -2;
    }
#endif
    gd_fdelete(at(path, REMOTE_ROOT "SCREEN.TMP"));    /* a leftover from a write that stopped half way */
    fh = gd_fcreate(path, 0);
    if (fh < 0) return -1;
    for (off = 0; off < SHOT_SIZE && w >= 0; off += SHOT_CHUNK) {
        n = SHOT_SIZE - off > SHOT_CHUNK ? SHOT_CHUNK : SHOT_SIZE - off;
        w = gd_fwrite(fh, n, shotbuf + off);
        if (w != n) w = -1;
    }
    c = gd_fclose(fh);
    if (w < 0 || c < 0) return -1;
    gd_fdelete(at(path2, REMOTE_ROOT "SCREEN.PI"));     /* Frename will not replace an existing name */
    return gd_frename(at(path, REMOTE_ROOT "SCREEN.TMP"), path2) >= 0 ? 0 : -1;
}

/* ---- the mouse ---- */

/* one packet with the held buttons and this motion, then PACE_MS for GEM to see it */
static void packet(i32 dx, i32 dy)
{
    mouse_packet(0xF8 | held, dx & 0xff, dy & 0xff);
    evnt_timer(PACE_MS);
}

/* _hz_200 is supervisor memory. Leave interrupts enabled so it can advance. */
static i32 sv_wait_mouse_edge(void)
{
    volatile const u32 *hz = (volatile const u32 *)0x4BAUL;
    u32 start, polls;
    __asm__ ("" : "+a" (hz));                          /* a plain pointer to GCC: low memory, not "address 0" */
    start = *hz;
    for (polls = 0; polls < 100000UL; polls++) {       /* bound the wait if the clock stops */
        if (*hz - start >= EDGE_TICKS) break;
    }
    return 0;
}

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
    int i, n = 2 * presses;
    for (i = 0; i < n; i++) {
        held = (i & 1) ? held & ~bit : held | bit;
        mouse_packet(0xF8 | held, 0, 0);
        if (i >= n - 2) {
            evnt_timer(PACE_MS);
        } else {
            xb_supexec(sv_wait_mouse_edge);
        }
    }
    edged = 1;
}

static void release_buttons(void)
{
    if (held) {
        held = 0;
        packet(0, 0);
        edged = 1;
    }
}

/* ---- keyboard ---- */

static int modifier(int sc)
{
    return sc == KEY_SHIFT || sc == 0x36 || sc == KEY_CONTROL || sc == KEY_ALT || sc == KEY_CAPS;
}

static unsigned ring_scan, ring_mods;

/* One keyboard long, using the producer ordering the BIOS consumer expects. */
static i32 sv_ring_push(void)
{
    u16 sr;
    unsigned next, ch;
    i32 result = -1;
    ch = ((const u8 *)keytab[!!(ring_mods & MOD_SHIFT)])[ring_scan];
    if (ring_mods & MOD_ALT) ch = 0;
    else if (ring_mods & MOD_CONTROL) ch &= 0x1f;
    __asm__ volatile ("move.w %%sr,%0\n\tori.w #0x0700,%%sr" : "=d"(sr) : : "cc", "memory");
    next = ring->tail + 4;
    if (next >= ring->size) next = 0;
    if (next != ring->head) {
        ring->data[next / 4] = (u32)ring_scan << 16 | ch;
        ring->tail = (u16)next;
        result = 0;
    }
    __asm__ volatile ("move.w %0,%%sr" : : "d"(sr) : "cc", "memory");
    return result;
}

static int key_edge(int sc, int down, int ignore_caps)
{
    if (!down && sc == KEY_ALT && keys[KEY_ALT]) {
        /* TOS maps Alt+Home/Insert to mouse buttons. Their breaks need Alt still down. */
        if (keys[0x47]) rom_key_edge(0xC7, 0, 0);
        if (keys[0x52]) rom_key_edge(0xD2, 0, 0);
    }
    if (rom_key_edge(down ? sc : sc | 0x80, down && !modifier(sc), ignore_caps && !modifier(sc)) < 0) return -1;
    if (down && sc == KEY_CAPS) caps_changed ^= 1;
    keys_held += down - keys[sc];
    keys[sc] = (u8)down;
    return 0;
}

static int tap_key(int sc, unsigned mods)
{
    static const u8 mod_keys[] = {KEY_SHIFT, KEY_CONTROL, KEY_ALT};
    unsigned added = 0;
    int i;
    for (i = 0; i < 3; i++) {
        unsigned bit = 1U << i;
        int mod = mod_keys[i];
        if ((mods & bit) && mod != sc && !keys[mod]) {
            key_edge(mod, 1, 0);
            added |= bit;
        }
    }
    if (key_edge(sc, 1, 1) < 0) return -1;       /* release_all handles the failed batch */
    key_edge(sc, 0, 0);
    for (i = 2; i >= 0; i--)
        if (added & (1U << i)) key_edge(mod_keys[i], 0, 0);
    return 0;
}

/* This runs before the ACK even on a command error. Release ordinary keys before Alt. */
static void release_all(void)
{
    int sc;
    if (keys_held) {
        for (sc = 127; sc >= 0; sc--)
            if (keys[sc]) key_edge(sc, 0, 0);
    }
    if (caps_changed) {
        rom_key_edge(KEY_CAPS, 0, 0);
        rom_key_edge(KEY_CAPS | 0x80, 0, 0);
        caps_changed = 0;
    }
    release_buttons();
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

static int hex_digit(char c)
{
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

/* 0 done, 1 not a keyboard command, -1 with an error reason. */
static int keyboard_cmd(const char *line, const char **why)
{
    const char *a = after(line, "key");
    int tap = !a, hi, lo, sc, down = 1;
    unsigned mods = 0;
    if (tap && !(a = after(line, "tap"))) return 1;
    while (*a == ' ') a++;
    hi = hex_digit(*a);
    if (hi < 0 || hi > 7) goto bad;                 /* bit 7 belongs to the make/break encoding */
    lo = hex_digit(a[1]);
    if (lo < 0 || (a[2] && a[2] != ' ')) goto bad;
    sc = 16 * hi + lo;
    a += 2;
    while (*a == ' ') a++;
    if (tap) {
        for (; *a; a++) {
            if (*a == 's') mods |= MOD_SHIFT;
            else if (*a == 'c') mods |= MOD_CONTROL;
            else if (*a == 'a') mods |= MOD_ALT;
            else goto bad;
        }
    } else {
        if ((*a != 'd' && *a != 'u') || a[1]) goto bad;
        down = *a == 'd';
    }
    if (inject == INJECT_NONE) {
        *why = "nokbd";
        return -1;
    }
    if (inject == INJECT_ROM) {
        if ((tap ? tap_key(sc, mods) : key_edge(sc, down, 0)) < 0) goto full;
    } else if (down && !modifier(sc)) {
        keytab = (const u32 *)xb_keytbl(-1, -1, -1);
        ring_scan = sc;
        ring_mods = mods;
        if (xb_supexec(sv_ring_push) < 0) goto full;
    }
    if (tap) evnt_timer(KEY_PACE_MS);
    return 0;
full:
    *why = "full";
    return -1;
bad:
    *why = "args";
    return -1;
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
        release_buttons();
        if (move_to(v[0], v[1]) < 0) goto missed;
        settle();
        clicks(bit, 1);
    } else if ((a = after(line, "dclick")) != 0) {
        if (args(a, v, 2, &bit) != 2 || bit) goto bad;
        if (!on_screen(v[0], v[1])) goto range;
        release_buttons();
        if (move_to(v[0], v[1]) < 0) goto missed;
        settle();
        clicks(IK_LEFT, 2);
    } else if ((a = after(line, "drag")) != 0) {
        if (args(a, v, 4, &bit) != 4 || bit) goto bad;
        if (!on_screen(v[0], v[1]) || !on_screen(v[2], v[3])) goto range;
        release_buttons();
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
    p = put_str(p, inject == INJECT_ROM ? "rom" : inject == INJECT_RING ? "ring" : "none");
    p = put_str(p, " menu=");
    p = put_num(p, menu_id);
    p = put_str(p, " shift=");
    p = put_hex(p, (u32)sh & 0xff, 2);
    p = put_str(p, " buttons=");
    p = put_num(p, ms[2] & 3);
#ifdef REMOTE_LIVE_SCREEN
    p = put_str(p, " shot=live");                     /* shot takes no AES lock: safe while a menu is dropped */
#endif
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
    gd_fdelete(at(path, REMOTE_ROOT "ACK.TMP"));       /* a leftover from a write that stopped half way */
    fh = gd_fcreate(path, 0);
    if (fh < 0) return fh;
    w = gd_fwrite(fh, n, text);
    c = gd_fclose(fh);
    if (w != n) return w < 0 ? w : -1;
    if (c < 0) return c;
    gd_fdelete(at(path2, REMOTE_ROOT "ACK.TXT"));      /* Frename will not replace an existing name */
    return gd_frename(at(path, REMOTE_ROOT "ACK.TMP"), path2);
}

/* CMD.TXT into cmdbuf: 0 read, 1 missing, 2 oversized (prefix kept), -1 I/O error. */
static int read_batch(i32 *len)
{
    i32 fh, n, total = 0;
    u8 extra[2];
    fh = gd_fopen(at(path, REMOTE_ROOT "CMD.TXT"), 0);
    if (fh < 0) return (fh == -33 || fh == -34) ? 1 : -1;     /* EFILNF, EPTHNF */
    while (total < BATCH_MAX) {
        n = gd_fread(fh, CHUNK, cmdbuf + total);
        if (n < 0 || n > CHUNK) { gd_fclose(fh); return -1; }
        total += n;
        if (n < CHUNK) break;                                 /* a short read, or 0: the end of the file */
    }
    n = total == BATCH_MAX ? gd_fread(fh, sizeof extra, extra) : 0;
    if (gd_fclose(fh) < 0) return -1;
    if (n < 0 || n > (i32)sizeof extra) return -1;
    cmdbuf[total] = 0;
    *len = total;
    return n ? 2 : 0;
}

static i32 sv_snapshot_crash(void)
{
    volatile const u8 *src = (volatile const u8 *)0x380;
    unsigned i;
    __asm__ ("" : "+a" (src));  /* keep the low-memory address in an address register */
    for (i = 0; i < sizeof crash_record; i++) crash_record[i] = src[i];
    return 0;
}

static char *put_crash(char *p)
{
    static const char digits[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    unsigned i;
    p = put_str(p, "X TOS1 ");
    if (crash_record[0] != 0x12 || crash_record[1] != 0x34 ||
        crash_record[2] != 0x56 || crash_record[3] != 0x78)
        return put_str(p, "none\r\n");
    /* 108 bytes produce exactly 144 characters, within the Pico's 256-byte ACK. */
    for (i = 0; i < sizeof crash_record; i += 3) {
        unsigned a = crash_record[i], b = crash_record[i+1], c = crash_record[i+2];
        *p++ = digits[a >> 2];
        *p++ = digits[((a & 3) << 4) | (b >> 4)];
        *p++ = digits[((b & 15) << 2) | (c >> 6)];
        *p++ = digits[c & 63];
    }
    return put_str(p, "\r\n");
}

/* the ACK for a batch, left in ack[] for deliver_ack to write */
static void make_ack(const char *session, u32 seq, int err, const char *why, int reply)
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
    if (reply == REPLY_VERSION) p = put_version(p);
    if (reply == REPLY_CRASH) p = put_crash(p);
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
    i32 n, count = 0, sum = 0;
    char *s, *p, *session, *body, *end, *q, *line;
    u32 seq = 0;
    int i, idx, err = -1, reply = REPLY_PLAIN, r;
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
    if (have_last && seq <= last_seq) {
        for (i = 0; i < 8 && session[i] == last_session[i]; i++) ;
        if (i == 8) { started = 1; return; }               /* seen already */
    }
    for (i = 0; i < 8; i++) last_session[i] = session[i];
    last_seq = seq;
    have_last = 1;
    if (!started) { started = 1; return; }                 /* there before this accessory ran: seen, not run */
    if (r == 2) { why = "count"; goto refuse; }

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
        while (q < end && *q && *q != '\r' && *q != '\n') q++;
        if (end - q < 2 || q[0] != '\r' || q[1] != '\n') goto refuse;
        q += 2;
    }
    {
        u32 t = 0;
        for (p = body; p < end; p++) t += (u8)*p;
        why = "sum";
        if ((t & 0xffff) != (u32)sum) goto refuse;
    }
    why = "count";
    if (q != end && (end - q != 1 || *q != ' ')) goto refuse;

    why = 0;
    line = body;
    for (idx = 1; idx <= count && err < 0; idx++) {
        char *e = line, *t;
        const char *a;
        while (*e != '\n') e++;
        *e = 0;
        t = e;
        while (t > line && (t[-1] == '\r' || t[-1] == ' ')) *--t = 0;
        if (t == line) { err = idx; why = "empty"; }
        else if (line_is(line, "hello")) {
            if (write_keytbl() < 0) { err = idx; why = "keytbl"; }
            else reply = REPLY_VERSION;
        } else if (line_is(line, "crash")) {
            if (count != 1) { err = idx; why = "alone"; }
            else if (rom_crc != ROM_CRC) { err = idx; why = "rom"; }
            else { xb_supexec(sv_snapshot_crash); reply = REPLY_CRASH; }
        } else if (line_is(line, "shot")) {
            if (held || keys_held) {
                err = idx;
                why = "held";
            } else if ((r = do_shot()) < 0) { err = idx; why = r == -2 ? "screen" : "shot"; }
        } else if ((a = after(line, "wait")) != 0) {
            i32 ms;
            int bit;
            if (args(a, &ms, 1, &bit) != 1 || bit || ms < 1 || ms > 5000) {
                err = idx;
                why = "args";
            } else {
                evnt_timer(ms);
            }
        } else {
            r = keyboard_cmd(line, &why);
            if (r == 1) r = mouse_cmd(line, &why);
            if (r != 0) {
                err = idx;
                if (r == 1) why = "unknown";
            }
        }
        line = e + 1;
    }
    release_all();                                         /* nothing stays held after a batch, ended or failed */
    make_ack(session, seq, err, why, reply);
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
    if (rom_crc == ROM_CRC) {
        inject = INJECT_ROM;
    } else {
        ring = (volatile struct keyboard_ring *)xb_iorec(1);
        if (xb_supexec(sv_iorec_sane)) inject = INJECT_RING;
    }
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
