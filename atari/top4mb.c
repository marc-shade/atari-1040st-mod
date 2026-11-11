/*
 * TOP4MB.PRG: run from the STUDIO disk's AUTO folder before RAMTOS7.PRG.
 *
 * RAMTOS7 (SELTOS) loads the TOS 1.04 image with one Fread of 192 KB at
 * phystop - 192 KB, so the read ends exactly at phystop. Under TOS 1.00 on a
 * 4 MB machine that read returns -1 and RAMTOS7 prints "Error by loading!"
 * (measured in Hatari 2.6.1 with this ST's own TOS 1.00 dump, 2026-10-27:
 * a read ending at $400000 fails, the same read ending at $3F0000 or
 * $3D0000 succeeds, and TOS 1.04 reads to $400000 fine; 1 MB, 2 MB and
 * 2.5 MB machines are unaffected).
 *
 * This program lowers phystop from $400000 to $3F0000 so RAMTOS7 loads at
 * $3C0000 and its read ends 64 KB below the top. The RAM TOS then runs with
 * phystop $3C0000: 3.75 MB for programs instead of 3.8125 MB. On any other
 * memory size it changes nothing. Nothing is printed.
 *
 * Gaps / not covered: real 4 MB hardware (the kit is not installed yet);
 * whether the failing read is TOS 1.00's floppy code or the emulator's DMA
 * is not known, the margin avoids both.
 */
typedef unsigned long u32;
typedef long i32;

extern i32 xb_supexec(i32 (*fn)(void));

static i32 lower(void)
{
    volatile u32 *phystop = (volatile u32 *)0x42e;
    if (*phystop == 0x400000UL)
        *phystop = 0x3f0000UL;
    return 0;
}

int main(void)
{
    xb_supexec(lower);
    return 0;
}
