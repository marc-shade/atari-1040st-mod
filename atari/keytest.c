/*
 * KEYTEST.PRG: a GEM test program for the Hatari tests of REMOTE.ACC (atari/test_remote_hatari.py). Never installed
 * on the card or a real floppy.
 *
 * appl_init, no window, then evnt_multi(MU_KEYBD | MU_BUTTON | MU_TIMER, 1 s) for ever. Every keyboard or button
 * event becomes one line in memory, and after each one D:\KEYTEST.TXT is written again whole (Fdelete, Fcreate, one
 * Fwrite, Fclose: no Fseek, which DevOps GEMDRIVE v1.1.0 and GDSHIM refuse):
 *   START                                   the first line, written before the first wait
 *   K <hex word>                            a key: evnt_multi's key word, scancode high byte, ASCII low byte
 *   B <x> <y> <buttons> <clicks>            a left button edge: evnt_multi's mouse x, y, button mask (bit 0 left,
 *                                           bit 1 right) and click count
 * The button wait is for one left click (clicks 1, mask 1), first for the button down (state 1), then for it up
 * (state 0), and so on, so one click gives "B x y 1 1" then "B x y 0 1".
 * Every line has an even length (a space before its "\r\n" when needed), so every write is even (GEMDRIVE writes even
 * counts only). The timer event is only a heartbeat: nothing is written for it.
 *
 * Gaps / not covered: the right button is not watched; lines past LOG_MAX bytes are dropped (the file stops growing);
 * a failed write is not reported anywhere (the test sees a stale or missing file).
 */
typedef unsigned char u8;
typedef long i32;
typedef short i16;

extern i32 appl_init(void);
extern i32 evnt_button_key(i32 flags, i32 clicks, i32 mask, i32 state, i32 ms, i16 *out);
extern i32 gd_fcreate(const char *name, i32 attr);
extern i32 gd_fwrite(i32 handle, i32 count, const void *buf);
extern i32 gd_fclose(i32 handle);
extern i32 gd_fdelete(const char *name);

#define MU_KEYBD 0x01
#define MU_BUTTON 0x02
#define MU_TIMER 0x20
#define LOG_MAX 3000                   /* one Fwrite, under GEMDRIVE's 4,000 bytes */

static char log[LOG_MAX];
static i32 log_len;
static char path[256];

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

/* one line (without its end) into the log, padded to an even length with "\r\n" */
static void add(const char *line, i32 n)
{
    i32 i, need = n + 2 + ((n + 2) & 1);
    if (log_len + need > LOG_MAX) return;
    for (i = 0; i < n; i++) log[log_len++] = line[i];
    if ((n + 2) & 1) log[log_len++] = ' ';
    log[log_len++] = '\r';
    log[log_len++] = '\n';
}

static void save(void)
{
    i32 fh, i;
    const char *s = "D:\\KEYTEST.TXT";
    for (i = 0; s[i]; i++) path[i] = s[i];
    while (i < 256) path[i++] = 0;
    gd_fdelete(path);
    fh = gd_fcreate(path, 0);
    if (fh < 0) return;
    gd_fwrite(fh, log_len, log);
    gd_fclose(fh);
}

i32 main(const u8 *cmdline)
{
    i16 out[6];
    char line[48], *p;
    i32 ev, want = 1;
    (void)cmdline;
    appl_init();
    add("START", 5);
    save();
    for (;;) {
        ev = evnt_button_key(MU_KEYBD | MU_BUTTON | MU_TIMER, 1, 1, want, 1000, out);
        if (ev & MU_BUTTON) {
            p = put_str(line, "B ");
            p = put_num(p, out[0]);
            *p++ = ' ';
            p = put_num(p, out[1]);
            *p++ = ' ';
            p = put_num(p, out[2]);
            *p++ = ' ';
            p = put_num(p, out[5]);
            add(line, (i32)(p - line));
            want = !want;
        }
        if (ev & MU_KEYBD) {
            int k;
            p = put_str(line, "K ");
            for (k = 12; k >= 0; k -= 4) *p++ = "0123456789abcdef"[((unsigned short)out[4] >> k) & 15];
            add(line, (i32)(p - line));
        }
        if (ev & (MU_BUTTON | MU_KEYBD)) save();
    }
}
