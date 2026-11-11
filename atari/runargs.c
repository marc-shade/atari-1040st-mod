/*
 * RUNARGS.TOS: test helper. Reads RUNARGS.TXT from the current directory
 * (line 1: program path, line 2: command line), starts that program with
 * Pexec, writes its exit code as decimal text to RUNARGS.RC and returns it.
 * Exists because Hatari's --auto starts a program without a command line and
 * the host cannot see an exit code; it is not installed on the card.
 */
typedef unsigned char u8;
typedef long i32;

extern i32 gd_cconws(const char *s);
extern i32 gd_fopen(const char *name, i32 mode);
extern i32 gd_fread(i32 handle, i32 count, void *buf);
extern i32 gd_fclose(i32 handle);
extern i32 gd_fcreate(const char *name, i32 attr);
extern i32 gd_fwrite(i32 handle, i32 count, const void *buf);
extern i32 gd_pexec(i32 mode, const char *name, const char *cmd, const char *env);

static char text[400];
static char prog[130];
static char tail[130];

i32 main(const u8 *cmd)
{
    i32 fh, n, i = 0, k;
    (void)cmd;
    fh = gd_fopen("RUNARGS.TXT", 0);
    if (fh < 0) { gd_cconws("RUNARGS: no RUNARGS.TXT\r\n"); return 2; }
    n = gd_fread(fh, 399, text);
    gd_fclose(fh);
    if (n < 1) return 2;
    text[n] = 0;
    k = 0;
    while (i < n && text[i] != '\r' && text[i] != '\n' && k < 128) prog[k++] = text[i++];
    prog[k] = 0;
    while (i < n && (text[i] == '\r' || text[i] == '\n')) i++;
    k = 0;
    while (i < n && text[i] != '\r' && text[i] != '\n' && k < 125) tail[1 + k++] = text[i++];
    tail[0] = (char)k;
    tail[1 + k] = 0;
    n = gd_pexec(0, prog, tail, (const char *)0);
    fh = gd_fcreate("RUNARGS.RC", 0);
    if (fh >= 0) {
        char num[14];
        i32 v = n, d = 0, j;
        char rev[12];
        k = 0;
        if (v < 0) { num[k++] = '-'; v = -v; }
        if (v == 0) rev[d++] = '0';
        while (v) { rev[d++] = (char)('0' + (v % 10)); v /= 10; }
        for (j = d - 1; j >= 0; j--) num[k++] = rev[j];
        gd_fwrite(fh, k, num);
        gd_fclose(fh);
    }
    return n;
}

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
