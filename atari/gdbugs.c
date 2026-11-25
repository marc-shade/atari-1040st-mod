/*
 * GDBUGS.TOS: Hatari test helper. Starts a program with the GEMDOS calls that DevOps GEMDRIVE v1.1.0 gets wrong
 * refused (gdbugs_sys.S: Fseek, Fread over 4,096 bytes, Fread of an odd count), and returns that program's exit
 * code. test_write_hatari.py runs STWRITE under it, so a writer that still seeks or reads a whole track at once
 * fails in the emulator the way it would fail on the card. Not installed on the card.
 *
 * Command line: PROGRAM [ITS COMMAND LINE...]
 * Prints "GDBUGS: <seeks refused> <reads refused> <reads passed>" when the program returns.
 *
 * Gaps / not covered: see gdbugs_sys.S.
 */
typedef unsigned char u8;
typedef long i32;

extern i32 gd_cconws(const char *s);
extern i32 gd_pexec(i32 mode, const char *name, const char *cmd, const char *env);
extern i32 xb_supexec(i32 (*fn)(void));
extern i32 gb_install(void);
extern i32 gb_remove(void);
extern i32 gb_counts(i32 which);

static char prog[128];
static char tail[128];
static char line[64];

static char *put_num(char *p, i32 v)
{
    char t[12];
    int n = 0;
    if (v < 0) { *p++ = '-'; v = -v; }
    if (v == 0) t[n++] = '0';
    while (v) { t[n++] = (char)('0' + v % 10); v /= 10; }
    while (n) *p++ = t[--n];
    *p = 0;
    return p;
}

i32 main(const u8 *cmd)
{
    int n = cmd[0], i = 1, k = 0, j;
    i32 r;
    char *p;
    if (n > 126) n = 126;
    while (i <= n && cmd[i] == ' ') i++;
    while (i <= n && cmd[i] != ' ' && k < 127) prog[k++] = (char)cmd[i++];
    prog[k] = 0;
    while (i <= n && cmd[i] == ' ') i++;
    for (j = 0; i <= n && j < 125; j++) tail[1 + j] = (char)cmd[i++];
    tail[0] = (char)j;
    tail[1 + j] = 0;
    if (!k) { gd_cconws("GDBUGS: no program given\r\n"); return 2; }
    xb_supexec(gb_install);
    r = gd_pexec(0, prog, tail, (const char *)0);
    xb_supexec(gb_remove);
    p = line;
    p = put_num(p, gb_counts(0)); *p++ = ' ';
    p = put_num(p, gb_counts(1)); *p++ = ' ';
    p = put_num(p, gb_counts(2));
    gd_cconws("\r\nGDBUGS: ");
    gd_cconws(line);
    gd_cconws("\r\n");
    return r;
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
