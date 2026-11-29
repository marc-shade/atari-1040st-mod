#!/usr/bin/env python3
"""cartemu.py: the ROM file, the cartridge memory image and the acknowledgement of an emulated SidecarTridge cartridge
running md-devops v1.1.0 inside Hatari. The host plays the RP2040 for the unmodified ST code. Every address, value and
order here comes from docs/reference/md-devops-protocol.md ("P" below, by section). JSON Lines out like the other workers.

Usage:
  cartemu.py rom --from FILE [--out FILE]
      FILE is a raw cartridge image or a C header holding the image as a table of 16-bit words (written to the ROM
      as big-endian bytes). The image must be a known build (the sha256 table KNOWN_ROMS); it is written, atomically,
      to --out (default $ATARI_HOME/cart/devops.rom): {"ev":"cart_rom","ok":true,"sha256","version","file"}.
      An image of an unknown build is refused and nothing is written: {"ev":"cart_rom","ok":false,"error"}.
  Exit: 0 ok; 1 refused; 4 bad arguments.

This module holds no ROM bytes: the image is read from the file the rom verb installed. The Hatari side (breakpoints,
register dumps, the debugger files that answer) is cartlink.py.

Gaps / not covered: the image's contents past the ROM and the preset cells are the protocol reference's, never compared
with a real cartridge; Cartridge.command answers every command with the acknowledgement alone (results, slots and the
runner come in later tasks) and poll does nothing yet; the site addresses of the RAM copies assume a 1 MB ST with
Physbase $F8000 and automatic relocation (P 8.2, derived by the reference's author, not run here).
"""
import hashlib
import os
import re
import struct
import sys
import time
from dataclasses import dataclass

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import card  # noqa: E402

CART_BASE = 0xFA0000
IMAGE_SIZE = 0x20000          # P 1.1: $FA0000-$FBFFFF, the cartridge window plus ROM3
ROM_MAX = 0x2800              # P 1.1: the image area ends where the command cells begin
SENTINEL, TOKEN_CELL, SEED_CELL, RESERVED_CELL = 0xFA2800, 0xFA2804, 0xFA2808, 0xFA280C
XLATE_TABLE = 0xFA2900        # P 1.6: 256 words
# P 2.4 "At boot": two different values; the second is the first XOR $DEADBEEF.
BOOT_TOKEN = 0x1A2B3C4D
BOOT_SEED = BOOT_TOKEN ^ 0xDEADBEEF


class CartError(Exception):
    pass


def atari_home():
    return os.environ.get("ATARI_HOME") or os.path.expanduser("~/atari-st")


@dataclass(frozen=True)
class Site:
    """One code copy's breakpoint addresses (P 8.2). wait is (wait, write-wait): the "clear d0" instruction of each."""
    copy: str
    send: int
    wsend: int
    wait: tuple


@dataclass(frozen=True)
class RomInfo:
    version: str
    sha256: str
    sites: tuple


def _sites():
    # P 8.2 table; the RAM copies for a 1 MB ST, Physbase $F8000, auto reloc (B = $F7000, R = $F4000, runner R+$1800)
    return (
        Site("cart-main", 0xFA03C2, 0xFA04A0, (0xFA048A, 0xFA05AE)),
        Site("cart-gemdrive", 0xFA199C, 0xFA1A7A, (0xFA1A64, 0xFA1B88)),
        Site("cart-runner", 0xFA243A, 0xFA2518, (0xFA2502, 0xFA2626)),
        Site("main-ram", 0xF7378, 0xF7456, (0xF7440, 0xF7564)),
        Site("gemdrive-ram", 0xF519C, 0xF527A, (0xF5264, 0xF5388)),
        Site("runner-ram", 0xF603A, 0xF6118, (0xF6102, 0xF6226)),
    )


KNOWN_ROMS = {
    "c3a2201fd034b105d228da067d5bca609da15a274f350ae6c3753386a1d5bddd":
        RomInfo("1.1.0", "c3a2201fd034b105d228da067d5bca609da15a274f350ae6c3753386a1d5bddd", _sites()),
}


def _identify(rom):
    sha = hashlib.sha256(rom).hexdigest()
    info = KNOWN_ROMS.get(sha)
    if info is None:
        raise CartError(f"unknown cartridge image, sha256 {sha} ({len(rom)} bytes): not a known md-devops build")
    return info


def load_rom(path):
    try:
        with open(path, "rb") as f:
            rom = f.read()
    except OSError as e:
        raise CartError(f"cannot read the cartridge image {path}: {e.strerror or e}") from e
    return rom, _identify(rom)


_COMMENTS = re.compile(r"/\*.*?\*/|//[^\n]*", re.S)
_NUMBER = re.compile(r"0[xX][0-9a-fA-F]+|\d+")


def words_from_header(text):
    """The numbers of the first {...} table in a C header (the whole text when it has no braces), each a 16-bit word,
    as big-endian bytes."""
    text = _COMMENTS.sub(" ", text)
    start = text.find("{")
    if start >= 0:
        end = text.find("}", start)
        text = text[start + 1:end if end >= 0 else len(text)]
    words = [int(n, 0) for n in _NUMBER.findall(text)]
    if not words:
        raise CartError("no 16-bit words found in the header")
    for w in words:
        if w > 0xFFFF:
            raise CartError(f"table entry {w:#x} does not fit in 16 bits")
    return struct.pack(f">{len(words)}H", *words)


def rom_from(source):
    """source: a file. A raw image is returned as it is; a C header's word table as big-endian bytes. The real image
    starts with the bytes AB CD EF 42, which are not ASCII, so a file that decodes as ASCII text is a header."""
    try:
        with open(source, "rb") as f:
            data = f.read()
    except OSError as e:
        raise CartError(f"cannot read {source}: {e.strerror or e}") from e
    try:
        text = data.decode("ascii")
    except UnicodeDecodeError:
        return data
    return words_from_header(text)


@dataclass
class Command:
    site: str
    write: bool
    cmd: int
    size: int
    regs: dict
    buffer: object
    token: int


class Cartridge:
    def __init__(self, rom, info, card_dir, *, mem_kb=1024, clock=time.monotonic):
        if len(rom) > ROM_MAX:
            raise CartError(f"the ROM is {len(rom)} bytes; the image area holds {ROM_MAX}")
        self.rom, self.info, self.card, self.mem_kb, self.clock = rom, info, card_dir, mem_kb, clock
        self._seed = BOOT_SEED

    def image(self):
        img = bytearray(IMAGE_SIZE)
        img[:len(self.rom)] = self.rom
        cell = lambda addr, v: img.__setitem__(slice(addr - CART_BASE, addr - CART_BASE + 4), struct.pack(">I", v))
        cell(SENTINEL, 0)                     # P 1.3: 0 is NOP
        cell(TOKEN_CELL, BOOT_TOKEN)          # P 2.4: boot values
        cell(SEED_CELL, BOOT_SEED)
        cell(RESERVED_CELL, 0)                # P 1.1: zeroed at boot
        for b in range(256):                  # P 1.6: every bit of b doubled, read by the ST as a natural word
            v = 0
            for k in range(8):
                if b >> k & 1:
                    v |= 3 << (2 * k)
            struct.pack_into(">H", img, XLATE_TABLE - CART_BASE + 2 * b, v)
        return bytes(img)

    def command(self, c):
        """The acknowledgement (P 2.4 emulator rule), for any command: a fresh seed N different from the token S, then
        S in the token cell, last."""
        s = c.token & 0xFFFFFFFF
        n = (self._seed + 0x9E3779B9) & 0xFFFFFFFF
        while n == s:
            n = (n + 1) & 0xFFFFFFFF
        self._seed = n
        return [(SEED_CELL, struct.pack(">I", n)), (TOKEN_CELL, struct.pack(">I", s))]

    def poll(self, now):
        return []


def _rom_verb(args):
    src = out = None
    i = 0
    while i < len(args):
        if args[i] in ("--from", "--out") and i + 1 < len(args):
            if args[i] == "--from":
                src = args[i + 1]
            else:
                out = args[i + 1]
            i += 2
        else:
            print(f"cartemu.py rom: bad argument {args[i]!r}", file=sys.stderr)
            return 4
    if src is None:
        print("cartemu.py rom: --from FILE is required", file=sys.stderr)
        return 4
    out = out or os.path.join(atari_home(), "cart", "devops.rom")
    try:
        rom = rom_from(src)
        info = _identify(rom)
    except CartError as e:
        card.emit("cart_rom", ok=False, error=str(e))
        return 1
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    tmp = f"{out}.tmp{os.getpid()}"
    with open(tmp, "wb") as f:
        f.write(rom)
    os.replace(tmp, out)
    card.emit("cart_rom", ok=True, sha256=info.sha256, version=info.version, file=out)
    return 0


def main(argv):
    args = list(argv[1:])
    if not args or args[0] != "rom":
        print(__doc__, file=sys.stderr)
        return 4
    return _rom_verb(args[1:])


if __name__ == "__main__":
    sys.exit(main(sys.argv))
