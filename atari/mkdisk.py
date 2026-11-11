#!/usr/bin/env python3
"""mkdisk.py OUT.st [--cyls 80] [--sides 2] [--spt 9] [--pattern]

Write a FAT12 Atari ST floppy image with a valid BPB (Intel byte order, as TOS
expects), two FATs, a root directory and, with --pattern, one file PATTERN.BIN
plus a unique signature in every data sector, so a dump of the image can be
compared with it byte for byte and a misplaced sector shows up.
Without --pattern the image is a blank formatted disk.
"""
import argparse
import os
import struct
import sys

BPS = 512


def set_fat12(fat, idx, val):
    off = (idx * 3) // 2
    if idx % 2 == 0:
        fat[off] = val & 0xFF
        fat[off + 1] = (fat[off + 1] & 0xF0) | ((val >> 8) & 0x0F)
    else:
        fat[off] = (fat[off] & 0x0F) | ((val << 4) & 0xF0)
        fat[off + 1] = (val >> 4) & 0xFF


def build(cyls, sides, spt, pattern):
    nsects = cyls * sides * spt
    spc = 2
    res = 1
    nfats = 2
    ndirs = 112
    media = 0xF9 if sides == 2 else 0xF8
    dir_sects = (ndirs * 32 + BPS - 1) // BPS
    # sectors per FAT: enough 12-bit entries for every cluster
    clusters = (nsects - res - dir_sects) // spc
    spf = ((clusters + 2) * 3 + 1) // 2
    spf = (spf + BPS - 1) // BPS
    clusters = (nsects - res - nfats * spf - dir_sects) // spc

    img = bytearray(nsects * BPS)
    boot = bytearray(BPS)
    boot[0:2] = b"\x60\x38"
    boot[2:8] = b"Loader"
    boot[8:11] = os.urandom(3)
    struct.pack_into("<HBHBHHBHHHH", boot, 11, BPS, spc, res, nfats, ndirs, nsects, media, spf, spt, sides, 0)
    # keep the boot sector non bootable: its word checksum must not be 0x1234
    words = sum(struct.unpack(">256H", boot)) & 0xFFFF
    if words == 0x1234:
        boot[511] ^= 1
    img[0:BPS] = boot

    fat = bytearray(spf * BPS)
    set_fat12(fat, 0, 0xF00 | media)
    set_fat12(fat, 1, 0xFFF)
    root = bytearray(dir_sects * BPS)
    data_start = (res + nfats * spf + dir_sects) * BPS

    if pattern:
        # one file over the first min(50, clusters) clusters, a running counter inside
        nclu = min(50, clusters)
        size = nclu * spc * BPS
        for c in range(nclu):
            set_fat12(fat, 2 + c, 0xFFF if c == nclu - 1 else 3 + c)
        entry = bytearray(32)
        entry[0:11] = b"PATTERN BIN"
        entry[11] = 0x20
        struct.pack_into("<HHHI", entry, 22, 0x6000, 0x5A41, 2, size)
        root[0:32] = entry
        for i in range(size // 2):
            struct.pack_into("<H", img, data_start + i * 2, i & 0xFFFF)
        # every other data sector gets its own signature too
        first_free = data_start + size
        for s in range(first_free // BPS, nsects):
            sig = b"SECTOR %05d CYL %03d SIDE %d SEC %02d " % (s, s // (spt * sides), (s // spt) % sides, (s % spt) + 1)
            img[s * BPS:s * BPS + len(sig)] = sig
            struct.pack_into("<I", img, s * BPS + BPS - 4, s)

    fat_off = res * BPS
    for n in range(nfats):
        img[fat_off + n * spf * BPS:fat_off + (n + 1) * spf * BPS] = fat
    root_off = (res + nfats * spf) * BPS
    img[root_off:root_off + len(root)] = root
    return bytes(img)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out")
    ap.add_argument("--cyls", type=int, default=80)
    ap.add_argument("--sides", type=int, default=2)
    ap.add_argument("--spt", type=int, default=9)
    ap.add_argument("--pattern", action="store_true")
    a = ap.parse_args()
    if not (1 <= a.sides <= 2 and 8 <= a.spt <= 18 and 30 <= a.cyls <= 86):
        print("geometry out of range", file=sys.stderr)
        return 2
    img = build(a.cyls, a.sides, a.spt, a.pattern)
    with open(a.out, "wb") as f:
        f.write(img)
    print(f"{a.out}: {len(img)} bytes, {a.cyls}x{a.sides}x{a.spt}, {'pattern' if a.pattern else 'blank'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
