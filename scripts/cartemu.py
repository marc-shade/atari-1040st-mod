#!/usr/bin/env python3
"""cartemu.py: the ROM file, the cartridge memory image, the setup screen and the acknowledgement of an emulated
SidecarTridge cartridge running md-devops v1.1.0 inside Hatari. The host plays the RP2040 for the unmodified ST code.
Every address, value and order here comes from docs/reference/md-devops-protocol.md ("P" below, by section). JSON
Lines out like the other workers.

Usage:
  cartemu.py rom --from FILE [--out FILE]
      FILE is a raw cartridge image or a C header holding the image as a table of 16-bit words (written to the ROM
      as big-endian bytes). The image must be a known build (the sha256 table KNOWN_ROMS); it is written, atomically,
      to --out (default $ATARI_HOME/cart/devops.rom): {"ev":"cart_rom","ok":true,"sha256","version","file"}.
      An image of an unknown build is refused and nothing is written: {"ev":"cart_rom","ok":false,"error"}.
  Exit: 0 ok; 1 refused; 4 bad arguments.

This module holds no ROM bytes: the image is read from the file the rom verb installed. The Hatari side (breakpoints,
register dumps, the debugger files that answer) is cartlink.py.

The setup screen (P 3): the RP's menu drawn into the framebuffer with the TOS image's own 8x8 system font (tos_font;
the wording is this emulator's, the two prompt rows are P 3.2's), the 20 s countdown to the runner (poll), and the
keys: G (sentinel 4) and U (sentinel 5) once a HELLO has arrived, V toggles the hook vector setting (shown at once,
written to slot 16 by the next HELLO, as P 3.4 has it), X and o, d, r, t say they are not emulated
(Cartridge.not_emulated), any key stops the countdown. Commands acted on: HELLO (slots 10 to 16 and the whole menu
redrawn, P 3.4; the mode and the sentinel the RP holds are kept, so after an ST reset following G the ST goes on to
GEMDRIVE again; a HELLO also starts a clean GEMDRIVE session: handles and searches closed, path back to the root),
KEYSTROKE, TERMINAL_START (a line saying the terminal is not emulated), REENTRY_LOCK / UNLOCK (slot 14, P 4.1), and
every GEMDRIVE command of P 4.2 (Cartridge._handlers): drive D: is the card folder, names, paths, DTA records and
handles in cartfs.py, nothing outside the card folder read, written, listed or deleted (cartfs.resolve). Where the RP
answers differently from what its ST side expects, the RP's behaviour is copied and named in QUIRKS. Every other
command gets the acknowledgement alone. A frame that repeats the last command taken from its
code copy, token included, is a retry and is dropped (Cartridge.repeat; P 2.5, P 9 item 8).

The runner (P 5, 7.3): Cartridge.runner_post takes the requests of the runner's HTTP interface (state, run, load,
exec, unload, cd, res, reset, meminfo, adv, adv/meminfo, adv/jump, adv/load) and answers with the status and body the
interface gives, checking in P 7.3.3's order with P 7.3.2's argument rules; the cells and the sentinel a request writes
(P 1.5, 5.2, 5.5) are handed to the ST by the next poll. The state is P 5.3's (submit records, done records, the
records a wait's expiry makes) and runner_state renders it as P 7.3.1 does. As on the RP, one handler runs at a time:
a handler that waits (load and unload on busy, meminfo, adv/meminfo and adv/load's snapshot fetch on meminfo pending,
adv/load's chunks on the chunk acknowledgement; P 7.3.4) holds the interface until its flag changes, checked after each
frame, or its time is over, checked at each poll; requests posted meanwhile are served after it, in order
(runner_result). A GEMDRIVE HELLO with the runner active clears busy, cwd and the cd errno and arms the relaunch ticker
(P 5.4: sentinel 5 at +200 ms, then every 500 ms until DONE_HELLO; the reset request arms it at +3 s). The debug window
(P 6) is not emulated (debug_info, debug_log: zero counters, an empty stream). The RP-side defects of the runner that
P's Gaps item 3 lists are copied and named in QUIRKS.

Gaps / not covered: the image's contents past the ROM and the preset cells are the protocol reference's, never compared
with a real cartridge; the HTTP layer of P 7.3.0, 7.3.2 and 7.4 (Host, chunked bodies, the 256-byte body limit, the
JSON body's 411, 415 and scanner, 405, 503 no_sd_card, the headers, the line feed after a body, the unescaped cwd and
path in the state body, and the card, volume, health and debug routes) is scripts/cartapi.py's, not here: a JSON body
reaches a handler as a RequestBody read key by key, so its refusals (BodyRefused) answer in P 7.3.3's order; that one handler at a time holds the interface rests on the firmware's
own comment (P Gaps item 11); a reset ends a load or unload wait because a GEMDRIVE HELLO clears busy (P 5.3 with
7.3.4, composed here, not stated there), and the 500 no_snapshot of a meminfo wait needs a DONE_HELLO inside its 1 s;
the adv/load size query is read with the address's C number rules (P 7.3.6 says only "unparsable"); whether the
relaunch ticker runs while a handler waits is not in P (here it does); the ticker is checked at each poll (serve: at
most every 0.1 s), not every 10 ms as on the RP; DTA_EXIST is answered with the
acknowledgement alone (P does not give the value the ST reads at $FA402C); the GEMDRIVE answers were checked against
P and in Hatari under TOS 1.04 only for the commands DLIST.TOS and RCCHECK.TOS make; the menu keys
are taken whatever their case (P 3.3 does not say how the RP compares them); a retry that reaches the ST after an
answer landed between two of its attempts carries the new token and is taken as a new request (frames alone cannot
tell it from the same key pressed again); the site addresses of the RAM copies assume a 1 MB
ST with Physbase $F8000 and automatic relocation (P 8.2; observed in Hatari under TOS 1.00 and 1.04 for the main and
GEMDRIVE copies, not yet for the runner's).
"""
import abc
import errno
import hashlib
import os
import re
import stat
import struct
import sys
import time
from dataclasses import dataclass

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import card  # noqa: E402
import cartfs  # noqa: E402
from cartfs import CartError  # noqa: E402,F401  (defined there so cartfs needs nothing from here)

CART_BASE = 0xFA0000
IMAGE_SIZE = 0x20000          # P 1.1: $FA0000-$FBFFFF, the cartridge window plus ROM3
ROM_MAX = 0x2800              # P 1.1: the image area ends where the command cells begin
SENTINEL, TOKEN_CELL, SEED_CELL, RESERVED_CELL = 0xFA2800, 0xFA2804, 0xFA2808, 0xFA280C
XLATE_TABLE = 0xFA2900        # P 1.6: 256 words
# P 2.4 "At boot": two different values; the second is the first XOR $DEADBEEF.
BOOT_TOKEN = 0x1A2B3C4D
BOOT_SEED = BOOT_TOKEN ^ 0xDEADBEEF
FRAMEBUFFER = 0xFAE0C0        # P 1.1 / 1.6: 320 x 200, 1 bit a pixel, 40 bytes a row, written pair-swapped
FB_BYTES = 8000
COLS, TEXT_ROWS = 40, 25      # P 3.2: 8 x 8 cells, 40 x 24, then the information strip (y 192-199) as row 24
MESSAGE_ROW, STRIP_ROW = 20, 24

# P 3.1 / 4.2: the command ids this cartridge acts on so far (the GEMDRIVE file commands are the next task's)
TERMINAL_START, KEYSTROKE = 0x0000, 0x0001
REENTRY_LOCK, REENTRY_UNLOCK, HELLO = 0x0403, 0x0404, 0x0450
# P 1.3 sentinel values the setup screen writes
SENT_START_GEMDRIVE, SENT_START_RUNNER = 4, 5
COUNTDOWN_S = 20              # P 3.3
DRIVE = 3                     # lead ruling: the drive letter is fixed D: (P 3.4 step 5 names the slot, not the default)
FIRST_HANDLE = 64             # P 3.4 step 6
HOOKS = (("vbl", 0x70), ("etv_timer", 0x400))   # P 1.2 slot 16, P 3.4 step 4


def slot(i):
    """P 1.2: shared-variable slot i"""
    return 0xFA2810 + 4 * i


def _long(v):
    return struct.pack(">I", v & 0xFFFFFFFF)


def _word(v):
    return struct.pack(">H", v & 0xFFFF)


def _signed(v):
    v &= 0xFFFFFFFF
    return v - 0x100000000 if v & 0x80000000 else v


# P 4.2: the GEMDRIVE commands
(RESET_GEM, SAVE_VECTORS, FSETDTA, DFREE, DCREATE, DDELETE, DSETPATH, FCREATE, FOPEN, FCLOSE, FDELETE, FSEEK, FATTRIB,
 DGETPATH, PEXEC, FSFIRST, FSNEXT, VERIFY_MEMTOP, FRENAME, FDATETIME, READ_BUFF, SAVE_BASEPAGE, SAVE_EXEC_HEADER,
 WRITE_BUFF, DTA_EXIST, DTA_RELEASE) = (
    0x0400, 0x0401, 0x041A, 0x0436, 0x0439, 0x043A, 0x043B, 0x043C, 0x043D, 0x043E, 0x0441, 0x0442, 0x0443, 0x0447,
    0x044B, 0x044E, 0x044F, 0x0452, 0x0456, 0x0457, 0x0481, 0x0483, 0x0484, 0x0488, 0x048A, 0x048B)
# P 1.4: the GEMDRIVE result area (APP_FREE $FA2B00 plus the offsets there)
R_DGETPATH, R_DFREE, R_DFREE_INFO, R_DSETPATH, R_FOPEN = 0xFA2B00, 0xFA2B80, 0xFA2B84, 0xFA2B90, 0xFA2B94
R_FCLOSE, R_FSEEK, R_READ_N, R_READ_BUF = 0xFA2B98, 0xFA2B9C, 0xFA2BA0, 0xFA2BA4
R_DTA_FOUND, R_DTA = 0xFA3BA4, 0xFA3BA8
R_DCREATE, R_DDELETE, R_FCREATE, R_FDELETE, R_FATTRIB, R_FRENAME, R_WRITE_N = (
    0xFA3BD8, 0xFA3BDC, 0xFA3BE0, 0xFA3BE4, 0xFA3BE8, 0xFA3BEC, 0xFA3BF0)
R_PEXEC_MODE, R_PEXEC_FRAME, R_PEXEC_FNAME, R_PEXEC_CMD, R_PEXEC_ENV = 0xFA3FF4, 0xFA3FF8, 0xFA3FFC, 0xFA4000, 0xFA4004
R_EXEC_HEADER, R_BASEPAGE = 0xFA400C, 0xFA4034
R_FDATIME_DATE, R_FDATIME_TIME, R_FDATIME = 0xFA4120, 0xFA4124, 0xFA4128
READ_CHUNK, WRITE_CHUNK = 4096, 1024     # P 4.6

# P 1.5, 5: the runner. Cells the RP fills, the sentinels it writes, the frames the ST sends back.
R_RUN_PATH, R_RUN_CMDLINE, R_RUN_REZ, R_RUN_BASEPAGE, R_ADV_BUF = 0xFA4300, 0xFA4380, 0xFA4490, 0xFA4494, 0xFA6B00
RUN_CELL = 128                            # P 1.5: the path and the command line cells, 128 bytes each
(SENT_EXECUTE, SENT_CD, SENT_RES, SENT_MEMINFO, SENT_LOAD, SENT_EXEC, SENT_UNLOAD) = range(0x0502, 0x0509)
SENT_ADV_RESET, SENT_ADV_MEMINFO, SENT_ADV_JUMP, SENT_ADV_LOAD = 0x0601, 0x0603, 0x0604, 0x0605
(DONE_EXECUTE, DONE_CD, DONE_HELLO, DONE_RES, DONE_MEMINFO, DONE_LOAD, DONE_EXEC, DONE_UNLOAD) = range(0x0582, 0x058A)
ADV_JUMP_DONE, ADV_CHUNK_DONE = 0x0680, 0x0681
ADV_CHUNK = 8192                          # P 5.5: adv/load chunks, staged at $FA6B00
BODY_MAX = 4 * 1024 * 1024                # P 7.3.6: adv/load takes at most 4 MiB (exactly 4 MiB allowed)
RELAUNCH_HELLO_S, RELAUNCH_RESET_S, RELAUNCH_EVERY_S = 0.2, 3.0, 0.5       # P 5.4
WAIT_LOAD_S, WAIT_UNLOAD_S, WAIT_MEMINFO_S, WAIT_CHUNK_S = 10.0, 5.0, 1.0, 1.0   # P 7.3.4
HOOK_NAMES = {0: "vbl", 1: "etv_timer"}   # P 5.1 step 3.4: DONE_HELLO's vector id; any other: "unknown" (P 7.3.3)
DEBUG_RING = 8192                         # P 6: the debug byte ring is 8 KB
# P 7.3.1's GET /api/v1/runner body, in its order ("ok" first); runner_state() adds P 5.3's other fields after these
RUNNER_FIELDS = ("active", "busy", "cwd", "last_command", "last_path", "last_exit_code", "last_cd_errno",
                 "last_res_errno", "loaded_basepage", "last_load_errno", "last_started_at_ms", "last_finished_at_ms")
ACCEPTED = {"ok": True, "accepted": True}            # P 7.3.0: the 202 body
SNAPSHOT_FIELDS = ("membottom", "memtop", "phystop", "screenmem", "basepage", "bank0_kb", "bank1_kb")   # P 5.2, 7.3.4
ZERO_SNAPSHOT = dict.fromkeys(SNAPSHOT_FIELDS, 0)     # P 5.3: what a meminfo wait's expiry stores

# Lead rulings 2 and 5: where the reference records a probable defect on the cartridge (RP) side, the model behaves as
# the firmware does. Each such case: key -> (P section, what is copied). Defects of the ST-side code are not here: that
# code runs for real in Hatari and shows them by itself (the report lists them).
QUIRKS = {
    "dgetpath_pair_swapped": ("4.5", "Dgetpath's path and its NUL are written raw, so the ST reads each byte pair "
                                     "swapped: '\\' arrives as an empty string, '\\SUB' as 'S\\BU' and a stale byte"),
    "fread_odd_tail": ("4.6", "an odd READ_BUFF count: the last byte goes one past the count, so the ST's last byte is "
                              "whatever that cell held"),
    "fread_count_not_decremented": ("4.6", "READ_BUFF reads min(d4, 4096) bytes, d4 being the original request, which "
                                           "the ST never decrements, and d5 (bytes still wanted) unused: a request "
                                           "that is not a multiple of 4096, on a file with more data, gets a whole "
                                           "final 4096-byte chunk, past the caller's buffer, and a count above the "
                                           "request"),
    "status_long_read_as_word": ("4.5", "Dsetpath, Fclose and Fdelete write their status as a long and the ST reads "
                                        "a word, its high half: 0 stays 0 and every error reaches the ST as -1"),
    "fdatime_no_times": ("4.8", "Fdatime neither reads nor sets file times: the low words of d5 and d6 go to the words "
                                "at +0 of $FA4124 and $FA4120, status 0; the ST reads bytes +2,+3 of each"),
    "fdatime_slots_in_basepage": ("1.4", "the Fdatime slots $FA4120-$FA412B lie inside the saved basepage "
                                         "($FA4034-$FA4133): an Fdatime overwrites basepage bytes $EC-$F7"),
    "fsnext_end_33": ("4.4", "the end of a listing (and an unknown DTA) is -33, not GEMDOS's -49"),
    "fdelete_missing_ok": ("4.5", "Fdelete of a missing file in an existing folder reports 0"),
    "fwrite_errors_zero": ("4.6", "WRITE_BUFF to a handle not open, or a failed write, reports 0 bytes, not a GEMDOS "
                                  "error (the ST turns <= 0 into -92)"),
    "fsfirst_dot_star": ("4.4", "a trailing '.*' is cut from the pattern, so FOO.* finds FOO and FOO\\ but not "
                                "FOO.TXT"),
    "drive_prefix_absolute": ("4.3", "'X:rest' is taken from the folder's root, not from the current path"),
    "short_name_13": ("4.4", "a name with no FAT short name is cut at 13 characters before the extension is split "
                             "off: longfilename.txt lists as LONGFI~1, no extension"),
    "busy_empty_body": ("7.3.0", "the runner's 503 busy answer has an empty body (with Retry-After: 1), where the "
                                 "interface's documentation gives it a JSON body"),
    # the runner's state and HTTP side (P Gaps item 3, runner pass)
    "done_clears_busy_unchecked": ("5.5", "every done record clears busy and stores its value whatever is in flight: "
                                          "a hook $0586 during a running program clears the busy flag run or exec "
                                          "set, and the program's DONE_EXECUTE or DONE_EXEC is then stored under "
                                          "last_command MEMINFO"),
    "adv_meminfo_full_submit": ("7.3.5", "adv/meminfo and adv/load's snapshot fetch have no busy check, yet make a "
                                         "full MEMINFO submit: busy set, last_command MEMINFO, last_path cleared"),
    "meminfo_timeout_zero_snapshot": ("7.3.6", "a meminfo wait that expires stores an all-zero snapshot as present; "
                                               "adv/load never refetches a stored snapshot, so every adv/load is "
                                               "ram_overflow until a DONE_HELLO"),
    "load_timeout_records": ("7.3.4", "a load wait that expires records LOAD done with 0 (busy and the basepage "
                                      "cleared, load errno 0) and an unload wait UNLOAD done with -1, though the ST "
                                      "may still act; no expiry clears the sentinel, and a late DONE is stored"),
    "wait_ends_on_any_busy_clear": ("7.3.4", "the load and unload waits end on anything that clears busy, not only "
                                             "their own DONE: a load can answer 200 with basepage 0"),
    "path_cut_to_126": ("7.3.2", "a 127-byte path is cut to 126 bytes when it is staged for the ST"),
}


def atari_home():
    return os.environ.get("ATARI_HOME") or os.path.expanduser("~/atari-st")


class BadPath(ValueError):
    """a path P 7.3.2 refuses with 400 bad_path; the text says why"""


def percent_decode(raw):
    """P 7.3.2 step 2 and P 7.4.0: bytes percent-decoded once; "+" stays a plus. BadPath for an invalid escape or
    %00"""
    out, i = bytearray(), 0
    while i < len(raw):
        if raw[i] == 0x25:                                    # '%'
            h = raw[i + 1:i + 3]
            if len(h) < 2 or not all(c in b"0123456789abcdefABCDEF" for c in h) or h == b"00":
                raise BadPath("an invalid percent escape")
            out.append(int(h, 16))
            i += 3
        else:
            out.append(raw[i])
            i += 1
    return bytes(out)


def normal_path(raw):
    """P 7.3.2 step 3 (and P 7.4.0's path pipeline): a leading / implied, repeated slashes and "." segments dropped,
    ASCII letters upper-cased -> "/" or "/SEG/SEG". BadPath for a byte below $20 or above $7F or a ".." segment"""
    if any(c < 0x20 or c > 0x7F for c in raw):
        raise BadPath("a byte below $20 or above $7F")
    segs = []
    for seg in raw.split(b"/"):
        if seg in (b"", b"."):
            continue
        if seg == b"..":
            raise BadPath("a '..' segment")
        segs.append(seg.decode("ascii").upper())
    return "/" + "/".join(segs)


class BodyRefused(CartError):
    """raised by a RequestBody when the HTTP layer refuses the request body at the moment the handler first reads it
    (P 7.3.0, 7.3.2: 411, 415, 422 bad_json); the handler's answer is .response"""

    def __init__(self, response):
        super().__init__(f"{response['status']} {response['body'].get('code')}")
        self.response = response


class RequestBody(abc.ABC):
    """the JSON body of a runner request as the HTTP layer reads it (cartapi.JsonBody), given to runner_post as its
    one argument body=. The handler reads each key when P 7.3.3 has it read, after the gate, so the body's own
    refusals come in the reference's order"""

    @abc.abstractmethod
    def get(self, key):
        """the decoded string value of key, None when the key is missing or its value is not a string; may raise
        BodyRefused"""


def _response(status, body, headers=None):
    """what the real HTTP interface answers (P 7): the status, the JSON body (None: an empty body), the headers"""
    return {"status": status, "body": body, "headers": dict(headers or {})}


def _refusal(status, code, message, **extra):
    """P 7.1: errors are {"ok":false,"code":...,"message":...}"""
    return _response(status, {"ok": False, "code": code, "message": message, **extra})


def _c_number(raw):
    """P 7.3.2: text read as C's strtoul does with base 0 on the RP (32-bit unsigned long): leading white space, an
    optional sign, then "0x" hex, a leading "0" octal, or decimal; a minus wraps, an overflow saturates at
    $FFFFFFFF. -> int, or None when no digits were read or anything is left after them"""
    i, n = 0, len(raw)
    while i < n and raw[i] in b" \t\n\v\f\r":
        i += 1
    neg = False
    if i < n and raw[i] in b"+-":
        neg = raw[i] == 0x2D
        i += 1
    base, digits = 10, b"0123456789"
    if raw[i:i + 2].lower() == b"0x" and i + 2 < n and raw[i + 2] in b"0123456789abcdefABCDEF":
        base, digits = 16, b"0123456789abcdefABCDEF"
        i += 2
    elif raw[i:i + 1] == b"0":
        base, digits = 8, b"01234567"
    j = i
    while j < n and raw[j] in digits:
        j += 1
    if j == i or j != n:
        return None
    value = min(int(raw[i:j], base), 0xFFFFFFFF)
    return (-value) & 0xFFFFFFFF if neg and value != 0xFFFFFFFF else value


def _st_address(raw):
    """P 7.3.2 address (adv/jump, adv/load): bytes parsed by _c_number -> int, or None when it does not parse, lies
    above $FFFFFF (a minus wraps there) or is odd"""
    v = _c_number(raw)
    return v if v is not None and v <= 0xFFFFFF and v % 2 == 0 else None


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


FONT_NAME = b"8x8 system font\0"


def tos_font(path):
    """The TOS image's own 8x8 system font, 2048 bytes, glyph c at bytes c*8 .. c*8+7 (top row first). Found through
    the GEM font header in the image (the one named "8x8 system font"); its data pointer is an ST address, turned into
    a file offset with the image's own base (the long at offset 8 of a TOS image)."""
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError as e:
        raise CartError(f"cannot read the TOS image {path}: {e.strerror or e}") from e
    at = data.find(FONT_NAME)
    if at < 4 or len(data) < at - 4 + 88:
        raise CartError(f"{path}: no font header named '8x8 system font' found; the setup screen needs the TOS "
                        f"image's own 8x8 font")
    h = at - 4
    first, last = struct.unpack_from(">hh", data, h + 36)
    dat, width, height = struct.unpack_from(">Ihh", data, h + 76)
    if (first, last, width, height) != (0, 255, 256, 8):
        raise CartError(f"{path}: its 8x8 system font is not 8 rows of 256 characters, one byte each (characters "
                        f"{first}..{last}, form {width} x {height})")
    base = struct.unpack_from(">I", data, 8)[0]
    off = dat - base
    if not 0 <= off <= len(data) - 2048:
        raise CartError(f"{path}: the font data address ${dat:X} lies outside the image, which is mapped at ${base:X}")
    return bytes(data[off + r * 256 + c] for c in range(256) for r in range(8))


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
    """The RP2040 side. mode: "setup" (the setup screen, P 3), "gemdrive" (G: boot goes on with drive D:), "runner"
    (U or the countdown). font: tos_font()'s 2048 bytes; without one the setup screen is not drawn (the framebuffer
    stays empty) and everything else behaves the same."""

    not_emulated = ("Booster", "File Manager", "Drives Emulator", "debug window", "terminal (Esc)",
                    "setup key o (GEMDRIVE folder)", "setup key d (drive letter)", "setup key r (reloc)",
                    "setup key t (memtop)")

    def __init__(self, rom, info, card, *, mem_kb=1024, clock=time.monotonic, font=None):
        if len(rom) > ROM_MAX:
            raise CartError(f"the ROM is {len(rom)} bytes; the image area holds {ROM_MAX}")
        if font is not None and len(font) != 2048:
            raise CartError(f"the font is {len(font)} bytes, not 2048 (256 glyphs of 8 rows)")
        self.rom, self.info, self.card, self.mem_kb, self.clock, self.font = rom, info, card, mem_kb, clock, font
        self._seed = BOOT_SEED
        self._mode = "setup"
        self._hello = None                # (screen, phystop, kb) of the last GEMDRIVE HELLO; None: launches refused
        self._hook = 0                    # index into HOOKS
        self._start = clock()             # the countdown runs from power-on (P 3.3)
        self._counting = True
        self._left = COUNTDOWN_S
        self._strip = None                # the information strip's words when the countdown is not running
        self._message = ""
        self._fb = bytes(FB_BYTES)        # what the framebuffer holds now, in the order the ST shows it
        self._applied = {}                # code copy -> identity of the last command applied from it (see repeat)
        # GEMDRIVE (P 4): open files, searches, the current path, the last WRITE_BUFF (sequence, count)
        self._handles = cartfs.Handles()
        self._searches = cartfs.Searches()
        self._cwd = "\\"
        self._wlast = None
        self._handlers = {
            RESET_GEM: self._reset_gem, SAVE_VECTORS: self._nothing, FSETDTA: self._fsetdta, DFREE: self._dfree,
            DCREATE: self._dcreate, DDELETE: self._ddelete, DSETPATH: self._dsetpath, FCREATE: self._fcreate,
            FOPEN: self._fopen, FCLOSE: self._fclose, FDELETE: self._fdelete, FSEEK: self._fseek,
            FATTRIB: self._fattrib, DGETPATH: self._dgetpath, PEXEC: self._pexec, FSFIRST: self._fsfirst,
            FSNEXT: self._fsnext, VERIFY_MEMTOP: self._nothing, FRENAME: self._frename, FDATETIME: self._fdatetime,
            READ_BUFF: self._read_buff, SAVE_BASEPAGE: self._save_basepage, SAVE_EXEC_HEADER: self._save_exec_header,
            WRITE_BUFF: self._write_buff, DTA_EXIST: self._nothing, DTA_RELEASE: self._dta_release}
        # the runner (P 5): its state (P 5.3), the relaunch ticker (P 5.4: 0 when not armed), the writes runner_post
        # leaves for the ST (handed over by poll), the requests waiting for a frame and the results not yet taken
        self._run = self._runner_clean()
        self._relaunch = 0.0
        self._out = []
        self._handler = None              # the request whose handler waits (P 7.3.4): {"ticket", "until", ...}
        self._queue = []                  # [(ticket, request, args)] posted while a handler waits
        self._serving = None              # the ticket of the handler running now
        self._results = {}                # ticket -> response
        self._ticket = 0
        self._frames = {
            DONE_EXECUTE: self._done_execute, DONE_CD: self._done_cd, DONE_HELLO: self._done_hello,
            DONE_RES: self._done_res, DONE_MEMINFO: self._done_meminfo, DONE_LOAD: self._done_load,
            DONE_EXEC: self._done_exec, DONE_UNLOAD: self._done_unload, ADV_JUMP_DONE: self._adv_jump_done,
            ADV_CHUNK_DONE: self._adv_chunk_done}
        self._requests = {
            "state": self._req_state, "run": self._req_run, "load": self._req_load, "exec": self._req_exec,
            "unload": self._req_unload, "cd": self._req_cd, "res": self._req_res, "reset": self._req_reset,
            "meminfo": self._req_meminfo, "adv": self._req_adv, "adv/meminfo": self._req_adv_meminfo,
            "adv/jump": self._req_adv_jump, "adv/load": self._req_adv_load}

    @property
    def mode(self):
        return self._mode

    @property
    def active(self):
        """P 5.3: set by U or by the countdown; never cleared in this build"""
        return self._mode == "runner"

    # ---- the setup screen (P 3.2)

    def _rows(self):
        """[(text, reverse)] for the 25 character rows. The wording is this emulator's own; the two prompt rows are
        P 3.2's."""
        rows = [("", False)] * TEXT_ROWS
        rows[0] = (f" SidecarTridge DevOps {self.info.version} (emulated)", True)
        rows[2] = ("GEMDRIVE: on      Card: host folder", False)
        card = self.card if len(self.card) <= 31 else "..." + self.card[-28:]
        reloc = memtop = None
        if self._hello:
            screen, phystop, kb = self._hello
            reloc = memtop = (screen - 0x4000) & 0xFFFFFFFC
            bad = " (!)" if kb and phystop != kb * 1024 else ""
        name, vec = HOOKS[self._hook]
        settings = [f"Folder:  {card}",
                    "Drive:   D:",
                    f"Reloc:   auto, ${reloc:X}" if self._hello else "Reloc:   auto (screen - 16 KB)",
                    f"Memtop:  auto, ${memtop:X}" if self._hello else "Memtop:  auto (= reloc)",
                    f"Phystop: ${phystop:X}{bad}" if self._hello else "Phystop: -",
                    f"Screen:  ${screen:X}" if self._hello else "Screen:  -",
                    f"Hook:    {name} (${vec:X})",
                    "API:     none",
                    "USB:     none"]
        for i, text in enumerate(settings):
            rows[4 + i] = (text, False)
        rows[MESSAGE_ROW] = (self._message, False)
        rows[22] = ("[G]EMDRIVE r[U]nner [X] Booster", False)
        rows[23] = ("Select an option: ", False)
        if self._counting:
            strip = f"Runner starts in {self._left} s; any key stops it"
        else:
            strip = self._strip or ""
        rows[STRIP_ROW] = (strip, False)
        return rows

    def _render(self):
        fb = bytearray(FB_BYTES)
        for r, (text, rev) in enumerate(self._rows()):
            text = text[:COLS].ljust(COLS)
            for col, ch in enumerate(text):
                g = self.font[(ord(ch) & 0xFF) * 8:(ord(ch) & 0xFF) * 8 + 8]
                for y in range(8):
                    fb[(r * 8 + y) * COLS + col] = g[y] ^ 0xFF if rev else g[y]
        return bytes(fb)

    @staticmethod
    def _swapped(block):
        """P 1.6: the RP writes the framebuffer raw, so the ST sees each byte pair swapped and rotates it back"""
        return bytes(block[i ^ 1] for i in range(len(block)))

    def _screen_writes(self, full=False):
        """the framebuffer's changed character rows, as blocks of whole rows (320 bytes each); full: every row"""
        if self.font is None:
            return []
        new = self._render()
        size = 8 * COLS
        changed = [r for r in range(TEXT_ROWS)
                   if full or new[r * size:(r + 1) * size] != self._fb[r * size:(r + 1) * size]]
        out, i = [], 0
        while i < len(changed):
            j = i
            while j + 1 < len(changed) and changed[j + 1] == changed[j] + 1:
                j += 1
            lo, hi = changed[i] * size, (changed[j] + 1) * size
            out.append((FRAMEBUFFER + lo, self._swapped(new[lo:hi])))
            i = j + 1
        self._fb = new
        return out

    def _say(self, text):
        self._message = text

    def _stop_countdown(self, strip):
        if self._counting:
            self._counting = False
            self._strip = strip

    def _launch(self, sentinel, mode, what):
        """G and U (P 3.3): refused until a GEMDRIVE HELLO has arrived; otherwise the sentinel the ST acts on"""
        if self._hello is None:
            self._say(f"No HELLO from the ST yet: {what} waits")
            return []
        self._mode = mode
        self._say(f"{what}: the ST goes on")
        return [(SENTINEL, _long(sentinel))]

    # ---- commands

    def _on_hello(self, c):
        """P 3.4: the slots, in the order it gives, then the menu redrawn and launches allowed"""
        screen, phystop, kb = c.regs.get("d3", 0), c.regs.get("d4", 0), c.regs.get("d5", 0)
        self._hello = (screen, phystop, kb)
        self._reset_gem(c)                # Review Focus 4: an ST reset starts a clean GEMDRIVE session
        if self.active:                   # P 5.3 / 5.4: busy, cwd and the cd errno cleared, the relaunch armed
            self._run.update(busy=False, cwd="", cwd_prev="", cd_errno=None)
            self._relaunch = self.clock() + RELAUNCH_HELLO_S
        reloc = (screen - 0x4000) & 0xFFFFFFFC
        return [(slot(10), _long(reloc)), (slot(11), _long(reloc)), (slot(16), _long(HOOKS[self._hook][1])),
                (slot(12), _long(DRIVE)), (slot(13), _long(ord("D"))), (slot(14), _long(0)),
                (slot(15), _long(FIRST_HANDLE))]

    def _on_key(self, d3):
        """P 3.3. A single-key menu takes the letter whatever its case (see the report: P does not say how the
        RP compares; shift only changes the case there)."""
        if self._mode != "setup":
            return []
        self._stop_countdown("Countdown stopped")
        ch = chr(d3 & 0xFF).lower()
        if ch == "g":
            return self._launch(SENT_START_GEMDRIVE, "gemdrive", "GEMDRIVE")
        if ch == "u":
            return self._launch(SENT_START_RUNNER, "runner", "Runner")
        if ch == "x":
            self._say("Booster is not emulated")
        elif ch == "v":                             # P 3.3 / 3.4: a setting; only HELLO writes slot 16
            self._hook ^= 1
            self._say(f"Hook: {HOOKS[self._hook][0]} from the next reset")
        elif ch and ch in "odrt":
            self._say({"o": "Key o (folder) is not emulated", "d": "Key d (drive) is not emulated: D: fixed",
                       "r": "Key r (reloc) is not emulated: auto", "t": "Key t (memtop) is not emulated: auto"}[ch])
        return []

    @staticmethod
    def identity(c):
        """What makes two frames the same request: the code copy, the command and its payload (the registers P 2.6
        names, and the bytes of a write variant) and the token. The ST reads its token from the seed cell at each
        attempt (P 2.4, 2.5), and that cell changes only when an answer lands, so every retry of an unanswered frame
        carries the token of the first, while a new request, even an identical one, carries the fresh seed."""
        return (c.site, c.write, c.cmd, c.size, tuple(c.regs.get(k, 0) for k in ("d3", "d4", "d5", "d6")),
                None if c.buffer is None else bytes(c.buffer), c.token)

    def repeat(self, c):
        """True for a frame that repeats the last command applied from its code copy (P 2.5, P 9 item 8)"""
        return self._applied.get(c.site) == self.identity(c)

    def command(self, c):
        """The answer to one command: its results, any sentinel change, then the acknowledgement (P 2.4 emulator rule):
        a fresh seed N different from the token S, then S in the token cell, last. None for a repeat (see repeat):
        it is dropped, as the RP drops a frame arriving before the first is answered (P 9 item 8); the answer to the
        first carries the token both wait on."""
        if self.repeat(c):
            return None
        self._applied[c.site] = self.identity(c)
        writes = []
        if c.cmd == HELLO:
            writes += self._on_hello(c)
        elif c.cmd == KEYSTROKE:
            writes += self._on_key(c.regs.get("d3", 0))
        elif c.cmd == TERMINAL_START:
            if self._mode == "setup":
                self._say("The terminal (Esc) is not emulated")
        elif c.cmd == REENTRY_LOCK:                 # P 4.1: the lock must really be set, or Dgetdrv recurses
            writes.append((slot(14), _long(1)))
        elif c.cmd == REENTRY_UNLOCK:
            writes.append((slot(14), _long(0)))
        elif c.cmd in self._frames:
            writes += self._frames[c.cmd](c)
        elif c.cmd in self._handlers:
            writes += self._handlers[c.cmd](c)
        if c.cmd == HELLO:                         # P 3.4 step 7, P 9 item 3: the whole menu redrawn
            writes += self._screen_writes(full=True)
        elif self._mode == "setup":
            writes += self._screen_writes()
        self._check_wait()                          # P 7.3.4: a waiting handler sees the frame's effect at once
        return writes + self._ack(c.token)

    # ---- GEMDRIVE (P 4): each handler returns the result writes of its command (P 1.4, 4.2-4.8)

    @staticmethod
    def _nothing(c):
        """SAVE_VECTORS, VERIFY_MEMTOP (nothing for the ST to read) and DTA_EXIST: this ST build never sends it and
        the reference gives no value for its result cell $FA402C, so it gets the acknowledgement alone"""
        return []

    def _reset_gem(self, c):
        """P 4.2 RESET_GEM (and every HELLO): all files closed, all searches dropped, the path back to '\\'"""
        self._handles.close_all()
        self._searches.clear()
        self._cwd = "\\"
        self._wlast = None
        return []

    @staticmethod
    def _buffer(c, n):
        if not c.write or c.buffer is None:
            raise CartError(f"command ${c.cmd:04X} came without the buffer it carries (expected a write frame)")
        return bytes(c.buffer[:n])

    def _st_path(self, c, n=256):
        return cartfs.cstr(self._buffer(c, n))

    def _host(self, st_path):
        return cartfs.resolve(self.card, st_path, self._cwd)

    def _fsetdta(self, c):
        self._searches.register(c.regs.get("d3", 0))
        return []

    def _dta_release(self, c):
        self._searches.release(c.regs.get("d3", 0))
        return []

    def _dfree(self, c):
        """P 4.5: status 0 and free clusters, total clusters, 512 bytes a sector, sectors a cluster of the file
        system the card folder is on; -1 when that cannot be read"""
        try:
            st = os.statvfs(self.card)
        except OSError:
            return [(R_DFREE, _long(cartfs.E_GENERIC))]
        info = struct.pack(">IIII", min(st.f_bavail, 0xFFFFFFFF), min(st.f_blocks, 0xFFFFFFFF), 512,
                           max(1, st.f_frsize // 512))
        return [(R_DFREE, _long(0)), (R_DFREE_INFO, info)]

    def _dcreate(self, c):
        """P 4.5: word 0, -36 (exists, or the host refuses), -34 (no such folder above it)"""
        try:
            os.mkdir(self._host(self._st_path(c)))
            r = 0
        except cartfs.Refused:
            r = cartfs.E_PATH_NOT_FOUND
        except OSError as e:
            r = cartfs.E_PATH_NOT_FOUND if e.errno in (errno.ENOENT, errno.ENOTDIR) else cartfs.E_ACCESS_DENIED
        return [(R_DCREATE, _word(r))]

    def _ddelete(self, c):
        """P 4.5: word 0, -34 (missing or not a folder), -36 (not empty, read-only, the card folder itself)"""
        try:
            p = self._host(self._st_path(c))
            if p == os.path.realpath(self.card):
                r = cartfs.E_ACCESS_DENIED
            elif os.path.islink(p) or not os.path.isdir(p):
                r = cartfs.E_PATH_NOT_FOUND
            elif cartfs.attributes(os.stat(p)) & cartfs.A_READ_ONLY:
                r = cartfs.E_ACCESS_DENIED
            else:
                os.rmdir(p)
                r = 0
        except cartfs.Refused:
            r = cartfs.E_PATH_NOT_FOUND
        except OSError as e:
            r = cartfs.E_PATH_NOT_FOUND if e.errno in (errno.ENOENT, errno.ENOTDIR) else cartfs.E_ACCESS_DENIED
        return [(R_DDELETE, _word(r))]

    def _dsetpath(self, c):
        """P 4.3: a leading 'X:' dropped; an absolute path replaces the current one, a relative one is appended after
        '\\'; it must be a folder under the card folder, else -34 and nothing changes. The status is a long (P 1.4)
        that the ST reads as a word, so -34 reaches it as -1 (QUIRKS status_long_read_as_word)."""
        s = self._st_path(c)
        try:
            if len(s) >= 2 and s[1] == ":":
                if s[0].upper() != cartfs.DRIVE_LETTER:
                    raise cartfs.Refused(f"{s!r}: drive {s[0]}:")
                s = s[2:]
            if s.startswith("/"):
                raise cartfs.Refused(f"{s!r}: an absolute host path")
            parts = cartfs.st_parts(s if s.startswith("\\") else self._cwd + "\\" + s)
            ok = os.path.isdir(cartfs.host_path(self.card, parts))
        except cartfs.Refused:
            ok = False
        if ok:
            self._cwd = cartfs.st_form(parts)
        return [(R_DSETPATH, _long(0 if ok else cartfs.E_PATH_NOT_FOUND))]

    def _dgetpath(self, c):
        """P 4.5: the current path and a NUL as raw bytes (QUIRKS dgetpath_pair_swapped)"""
        return self._raw(R_DGETPATH, (self._cwd + "\0").encode("latin-1"))

    @staticmethod
    def _raw(addr, data):
        """P 0.2: bytes the RP writes raw at offset k reach the ST at k XOR 1 (addr even): pairs swapped, an odd last
        byte one further on, the byte before it left as it was"""
        pairs = len(data) - len(data) % 2
        out = [(addr, bytes(data[i ^ 1] for i in range(pairs)))] if pairs else []
        if len(data) % 2:
            out.append((addr + len(data), data[-1:]))
        return out

    def _fcreate(self, c):
        """P 4.3: create-always, read/write, then the read-only bit of d3 (hidden, system and archive have no host
        counterpart). Word: the handle, -35 (no slot, or the host refuses the open), -34 (no such folder), -36 (the
        read-only bit could not be set)"""
        try:
            p = self._host(self._st_path(c))
            h = self._handles.open(p, os.O_RDWR | os.O_CREAT | os.O_TRUNC)
        except cartfs.Refused:
            return [(R_FCREATE, _word(cartfs.E_PATH_NOT_FOUND))]
        except cartfs.NoHandle:
            return [(R_FCREATE, _word(cartfs.E_NO_HANDLES))]
        except OSError as e:
            return [(R_FCREATE, _word(cartfs.E_PATH_NOT_FOUND if e.errno in (errno.ENOENT, errno.ENOTDIR)
                                      else cartfs.E_NO_HANDLES))]
        if c.regs.get("d3", 0) & cartfs.A_READ_ONLY:
            fd = self._handles.fd(h)
            try:
                os.fchmod(fd, stat.S_IMODE(os.fstat(fd).st_mode) & ~0o222)
            except OSError:
                self._handles.close(h)
                return [(R_FCREATE, _word(cartfs.E_ACCESS_DENIED))]
        return [(R_FCREATE, _word(h))]

    def _fopen(self, c):
        """P 4.3: d3's low word: 0 read-only, 1 write, 2 read/write (any other: read-only). Long: the handle, -35 (no
        slot), -33 (the open fails: missing, a folder, refused by the host)"""
        mode = c.regs.get("d3", 0) & 0xFFFF
        flags = {1: os.O_WRONLY, 2: os.O_RDWR}.get(mode, os.O_RDONLY)
        try:
            p = self._host(self._st_path(c))
            r = cartfs.E_FILE_NOT_FOUND if os.path.isdir(p) else self._handles.open(p, flags)
        except cartfs.Refused:
            r = cartfs.E_FILE_NOT_FOUND
        except cartfs.NoHandle:
            r = cartfs.E_NO_HANDLES
        except OSError:
            r = cartfs.E_FILE_NOT_FOUND
        return [(R_FOPEN, _long(r))]

    def _fclose(self, c):
        """P 4.3: long 0 or -37 (the ST reads its high word, P 4.5: QUIRKS status_long_read_as_word)"""
        try:
            r = 0 if self._handles.close(c.regs.get("d3", 0)) else cartfs.E_BAD_HANDLE
        except OSError:
            r = cartfs.E_BAD_HANDLE                   # the slot is free already; P 4.3 names no other result
        return [(R_FCLOSE, _long(r))]

    def _fdelete(self, c):
        """P 4.5: long 0, also for a missing file (QUIRKS fdelete_missing_ok); -34 (no such folder, or refused); -36
        (a folder, a read-only file, the host refuses); the ST reads its high word (QUIRKS status_long_read_as_word)"""
        try:
            p = self._host(self._st_path(c))
            if os.path.isdir(p):
                r = cartfs.E_ACCESS_DENIED
            elif not os.path.lexists(p):
                r = 0 if os.path.isdir(os.path.dirname(p)) else cartfs.E_PATH_NOT_FOUND
            elif cartfs.attributes(os.stat(p)) & cartfs.A_READ_ONLY:
                r = cartfs.E_ACCESS_DENIED
            else:
                os.unlink(p)
                r = 0
        except cartfs.Refused:
            r = cartfs.E_PATH_NOT_FOUND
        except OSError:
            r = cartfs.E_ACCESS_DENIED
        return [(R_FDELETE, _long(r))]

    def _fseek(self, c):
        """P 4.3: d4 offset, d3 handle, d5 mode (0 start, 1 current, 2 end). Long: the new position; -64 for another
        mode or a position before the start; -37"""
        fd = self._handles.fd(c.regs.get("d3", 0))
        if fd is None:
            return [(R_FSEEK, _long(cartfs.E_BAD_HANDLE))]
        mode = c.regs.get("d5", 0) & 0xFFFF
        try:
            if mode not in (0, 1, 2):
                r = cartfs.E_RANGE
            else:
                base = (0, os.lseek(fd, 0, os.SEEK_CUR), os.fstat(fd).st_size)[mode]
                target = base + _signed(c.regs.get("d4", 0))
                r = os.lseek(fd, target, os.SEEK_SET) if target >= 0 else cartfs.E_RANGE
        except OSError:
            r = cartfs.E_RANGE
        return [(R_FSEEK, _long(r))]

    def _fattrib(self, c):
        """P 4.5: 128 bytes of path. Flag 0: the attributes; another flag: the read-only bit set from d4 (hidden and
        system have no host counterpart) and the attributes then; -33 (cannot stat), -36 (cannot set)"""
        try:
            p = self._host(self._st_path(c, 128))
            st = os.stat(p)
        except (cartfs.Refused, OSError):
            return [(R_FATTRIB, _long(cartfs.E_FILE_NOT_FOUND))]
        if not c.regs.get("d3", 0) & 0xFFFF:
            return [(R_FATTRIB, _long(cartfs.attributes(st)))]
        mode = stat.S_IMODE(st.st_mode)
        mode = mode & ~0o222 if c.regs.get("d4", 0) & cartfs.A_READ_ONLY else mode | stat.S_IWUSR
        try:
            os.chmod(p, mode)
            r = cartfs.attributes(os.stat(p))
        except OSError:
            r = cartfs.E_ACCESS_DENIED
        return [(R_FATTRIB, _long(r))]

    def _frename(self, c):
        """P 4.5: 256 bytes, the source path (128) then the destination (128). Long 0; -33 (source missing, or either
        refused); -36 (the destination exists: no replacing, or the host refuses)"""
        buf = self._buffer(c, 256)
        try:
            src = self._host(cartfs.cstr(buf[:128]))
            dst = self._host(cartfs.cstr(buf[128:256]))
        except cartfs.Refused:
            return [(R_FRENAME, _long(cartfs.E_FILE_NOT_FOUND))]
        if not os.path.lexists(src):
            r = cartfs.E_FILE_NOT_FOUND
        elif os.path.lexists(dst):
            r = cartfs.E_ACCESS_DENIED
        else:
            try:
                os.rename(src, dst)
                r = 0
            except OSError as e:
                r = cartfs.E_FILE_NOT_FOUND if e.errno in (errno.ENOENT, errno.ENOTDIR) else cartfs.E_ACCESS_DENIED
        return [(R_FRENAME, _long(r))]

    def _pexec(self, c):
        """P 4.7: from the 32 bytes of the argument frame: the mode word (+8), the frame address (d3), the fname,
        cmdline and envstr pointers (+10, +14, +18), all natural"""
        f = self._buffer(c, 32).ljust(32, b"\0")
        return [(R_PEXEC_MODE, f[8:10]), (R_PEXEC_FRAME, _long(c.regs.get("d3", 0))), (R_PEXEC_FNAME, f[10:14]),
                (R_PEXEC_CMD, f[14:18]), (R_PEXEC_ENV, f[18:22])]

    def _save_exec_header(self, c):
        return [(R_EXEC_HEADER, self._buffer(c, 32))]

    def _save_basepage(self, c):
        return [(R_BASEPAGE, self._buffer(c, 256))]

    def _dta_writes(self, e, code):
        """P 4.4: the DTA image's bytes the RP writes (12-15, 21-43) and the found-code word"""
        rec = cartfs.dta_record(e)
        return [(R_DTA + 12, rec[12:16]), (R_DTA + 21, rec[21:44]), (R_DTA_FOUND, _word(code))]

    def _fsfirst(self, c):
        """P 4.4: d3 DTA, d4 attributes, 192 bytes of the spec. A hit: the DTA image and found-code 0; else the slot
        is released and the found-code is -34 (missing folder) or -33"""
        dta, mask = c.regs.get("d3", 0), c.regs.get("d4", 0) & 0xFF
        folder, pat = cartfs.pattern(self._st_path(c, 192))
        try:
            here = cartfs.host_path(self.card, cartfs.st_parts(folder, self._cwd))
            missing = not os.path.isdir(here)
        except cartfs.Refused:
            missing = True
        if missing:
            self._searches.release(dta)
            return [(R_DTA_FOUND, _word(cartfs.E_PATH_NOT_FOUND))]
        found = []
        for host, short in cartfs.entries(here, os.path.realpath(self.card)):
            e = cartfs.entry(here, host, short)
            if e and cartfs.attr_match(mask, e.attr) and (cartfs.matches(pat, short) or cartfs.matches(pat, host)):
                found.append(e)
        if not found:
            self._searches.release(dta)
            return [(R_DTA_FOUND, _word(cartfs.E_FILE_NOT_FOUND))]
        self._searches.start(dta, found[1:])
        return self._dta_writes(found[0], 0)

    def _fsnext(self, c):
        """P 4.4: the next entry; -33 at the end and for an unknown DTA (QUIRKS fsnext_end_33)"""
        e = self._searches.next(c.regs.get("d3", 0))
        if e is None:
            return [(R_DTA_FOUND, _word(cartfs.E_FILE_NOT_FOUND))]
        return self._dta_writes(e, 0)

    def _read_buff(self, c):
        """P 4.6: d3 handle, d4 the request (min(d4, 4096) bytes are read), d5 bytes still wanted (not used by the
        RP: QUIRKS fread_count_not_decremented). The count long, then the data in natural order (QUIRKS
        fread_odd_tail); -37; -93 on a read error"""
        fd = self._handles.fd(c.regs.get("d3", 0))
        if fd is None:
            return [(R_READ_N, _long(cartfs.E_BAD_HANDLE))]
        want = min(c.regs.get("d4", 0) & 0xFFFFFFFF, READ_CHUNK)
        data = b""
        try:
            while len(data) < want:
                got = os.read(fd, want - len(data))
                if not got:
                    break
                data += got
        except OSError:
            return [(R_READ_N, _long(cartfs.E_READ))]
        out = [(R_READ_N, _long(len(data)))]
        if len(data) > 1:
            out.append((R_READ_BUF, data[:len(data) - len(data) % 2]))
        if len(data) % 2:
            out.append((R_READ_BUF + len(data), data[-1:]))
        return out

    def _write_buff(self, c):
        """P 4.6: d3 handle, d4 bytes left (min(d4, 1024) of the chunk are written), d5 the sequence: a non-zero
        sequence equal to the last one is a retry and gets the last count without a write. The count long; 0 for a
        handle not open or a failed write (QUIRKS fwrite_errors_zero)"""
        fd = self._handles.fd(c.regs.get("d3", 0))
        if fd is None:
            return [(R_WRITE_N, _long(0))]
        seq = c.regs.get("d5", 0) & 0xFFFFFFFF
        if seq and self._wlast is not None and self._wlast[0] == seq:
            return [(R_WRITE_N, _long(self._wlast[1]))]
        n = min(c.regs.get("d4", 0) & 0xFFFFFFFF, WRITE_CHUNK)
        data = self._buffer(c, n)
        if len(data) < n:
            raise CartError(f"WRITE_BUFF asks for {n} bytes and its frame carries {len(data)}")
        try:
            view = memoryview(data)
            while view:
                view = view[os.write(fd, view):]
            r = n
        except OSError:
            r = 0
        self._wlast = (seq, r)
        return [(R_WRITE_N, _long(r))]

    def _fdatetime(self, c):
        """P 4.8: d3 flag, d4 handle, d5 and d6 the caller's two longs; -37 for a handle not open, else the low
        words of d5 and d6 and status 0 (QUIRKS fdatime_no_times, fdatime_slots_in_basepage)"""
        if self._handles.fd(c.regs.get("d4", 0)) is None:
            return [(R_FDATIME, _long(cartfs.E_BAD_HANDLE))]
        return [(R_FDATIME_TIME, _word(c.regs.get("d5", 0))), (R_FDATIME_DATE, _word(c.regs.get("d6", 0))),
                (R_FDATIME, _long(0))]

    # ---- the runner (P 5, 7.3)

    @staticmethod
    def _runner_clean():
        """the runner state (P 5.3) at power-on: busy, cwd ("" when never set or cleared) and the saved previous cwd,
        the last command (None before any) and its path ("" when cleared), the exit code and the cd, res and load
        errnos (None while their flag is clear), the loaded basepage (0: none), the times (ms; finished 0 while a
        command is in flight), the MEMINFO snapshot (None: none present) and meminfo pending, the chunk
        acknowledgement, and the advanced fields from DONE_HELLO (vector id None before one)"""
        return {"busy": False, "cwd": "", "cwd_prev": "", "cmd": None, "path": "", "exit": None, "cd_errno": None,
                "res_errno": None, "basepage": 0, "load_errno": None, "started": 0, "finished": 0, "snapshot": None,
                "pending": False, "chunk_ack": False, "adv": False, "vector": None}

    def _ms(self):
        """the RP's uptime in ms (from the cartridge's start), as an unsigned 32-bit count (P 5.3)"""
        return int((self.clock() - self._start) * 1000) & 0xFFFFFFFF

    def _state_body(self):
        """P 7.3.1: GET /api/v1/runner, in its key order"""
        r = self._run
        return {"ok": True, "active": self.active, "busy": r["busy"], "cwd": r["cwd"], "last_command": r["cmd"],
                "last_path": r["path"] or None, "last_exit_code": r["exit"], "last_cd_errno": r["cd_errno"],
                "last_res_errno": r["res_errno"], "loaded_basepage": r["basepage"] or None,
                "last_load_errno": r["load_errno"],
                "last_started_at_ms": None if r["cmd"] is None else r["started"],
                "last_finished_at_ms": None if r["cmd"] is None or not r["finished"] else r["finished"]}

    def _adv_body(self):
        """P 7.3.3 adv status: installed only while active; the vector named only while installed"""
        installed = self.active and self._run["adv"]
        return {"ok": True, "active": self.active, "installed": installed,
                "hook_vector": HOOK_NAMES.get(self._run["vector"], "unknown") if installed else "unknown"}

    def runner_state(self):
        """P 5.3: the RP's runner state. The fields of P 7.3.1's GET /api/v1/runner body (RUNNER_FIELDS, rendered as
        there), then meminfo (the stored MEMINFO snapshot as meminfo answers it, None when none is present),
        adv_installed and hook_vector (as adv status gives them)."""
        st = {k: v for k, v in self._state_body().items() if k != "ok"}
        snap = self._run["snapshot"]
        adv = self._adv_body()
        st.update(meminfo=None if snap is None else self._snapshot_body(snap), adv_installed=adv["installed"],
                  hook_vector=adv["hook_vector"])
        return st

    def runner_post(self, request, **args):
        """One request of the runner's HTTP interface (P 7.2, 7.3), by its path below /api/v1/runner: "state" (GET
        /api/v1/runner), "run", "load", "exec", "unload", "cd", "res", "reset", "meminfo", "adv", "adv/meminfo",
        "adv/jump", "adv/load". args are the decoded values of the request's JSON keys (path, cmdline, rez, address:
        strings), and for adv/load the query's address and size (strings) and the raw body as data (bytes). The HTTP
        layer gives the JSON keys instead as one body= RequestBody, read key by key in P 7.3.3's order.
        -> {"status", "body", "headers"}: what the interface answers (body None: an empty body, as the 503 busy
        answer has). The RP's HTTP server runs one handler at a time and a handler that waits (load, unload,
        meminfo, adv/meminfo, adv/load) holds it until its flag changes or its time is over (P 7.3.4): such a
        request, and any request posted while one waits, -> {"status": None, "pending": True, "ticket"}; its answer
        comes from runner_result once its handler has run. The writes the ST must get (cells, then the sentinel) are
        handed over by the next poll()."""
        self._ticket += 1
        ticket = self._ticket
        if self._handler is not None:
            self._queue.append((ticket, request, args))
            return {"status": None, "pending": True, "ticket": ticket}
        res = self._serve(ticket, request, args)
        if res is None:
            return {"status": None, "pending": True, "ticket": ticket}
        self._drain()
        return res

    def runner_result(self, ticket):
        """the answer to a pending runner_post once it is there (handed over once), else None"""
        return self._results.pop(ticket, None)

    def runner_idle(self):
        """True when no runner handler waits and none is queued: the RP's one HTTP handler is free (P 7.3.4)"""
        return self._handler is None and not self._queue

    def open_on_st(self, host):
        """True when one of the ST's GEMDRIVE file handles (P 4.3) has the host file open (P 7.4.8: such a file is
        not deleted)"""
        try:
            st = os.stat(host)
        except OSError:
            return False
        return self._handles.holds(st.st_dev, st.st_ino)

    def uptime_ms(self):
        """the RP's uptime clock (P 7.3.1: ms since the RP booted, here since the cartridge was made), 32 bits"""
        return self._ms()

    def debug_info(self):
        """P 7.2 GET /api/v1/debug. The debug window (P 6) is not emulated: the ST emits a byte by reading
        $FBFF00 + c, which stock Hatari cannot watch, so the counters stay zero"""
        return {"ok": True, "firmware_mode": self._mode != "setup", "ring_used": 0, "ring_capacity": DEBUG_RING,
                "bytes_dropped": 0, "usbcdc_attached": False, "usbcdc_dropped": 0}

    @staticmethod
    def debug_log():
        """P 7.2 GET /api/v1/debug/log: the debug byte stream, empty here (the debug window is not emulated, P 6)"""
        return b""

    # the one handler at a time (P 7.3.4)

    def _serve(self, ticket, request, args):
        """run one request's handler: its answer, or None when the handler waits (self._handler)"""
        handler = self._requests.get(request)
        if handler is None:
            return _refusal(404, "not_found", f"no runner request {request!r}")
        self._serving = ticket
        try:
            return handler(args)
        except BodyRefused as e:            # the body's own refusal, at the point the handler read it (P 7.3.3)
            return e.response
        finally:
            self._serving = None

    def _wait(self, until, then, expire, seconds):
        """the handler waits until until() holds (then() answers, or waits again) or seconds pass (expire()
        answers); -> None, the handler's "no answer yet\""""
        self._handler = {"ticket": self._serving, "until": until, "then": then, "expire": expire,
                         "deadline": self.clock() + seconds}
        return None

    def _check_wait(self, now=None):
        """end the waiting handler when its flag has changed (checked after each frame, as the RP's wait pumps the
        cartridge ring) or, given now, when its time is over; then serve the requests queued behind it"""
        h = self._handler
        if h is None:
            return
        if h["until"]():
            step = h["then"]
        elif now is not None and now >= h["deadline"]:
            step = h["expire"]
        else:
            return
        self._handler = None
        self._serving = h["ticket"]
        try:
            res = step()
        finally:
            self._serving = None
        if res is not None:
            self._results[h["ticket"]] = res
        self._drain()

    def _drain(self):
        while self._handler is None and self._queue:
            ticket, request, args = self._queue.pop(0)
            res = self._serve(ticket, request, args)
            if res is not None:
                self._results[ticket] = res

    # checks (P 7.3.2, 7.3.3)

    def _gate(self, busy_check=True):
        """409 runner_inactive when the runner is not active; with busy_check, 503 with an empty body and
        Retry-After: 1 while busy (QUIRKS busy_empty_body); None when the request may go on"""
        if not self.active:
            return _refusal(409, "runner_inactive", "the runner is not active (U or the countdown starts it)")
        if busy_check and self._run["busy"]:
            return _response(503, None, {"Retry-After": "1"})
        return None

    @staticmethod
    def _scan(args, key, limit):
        """P 7.3.2's JSON scanner for one string key: -> its bytes (UTF-8, as the body carries them), None when the
        key is missing or not a string, or 422 bad_json when the value does not fit the key's buffer (limit bytes).
        With a RequestBody as args["body"] the value comes from it (BodyRefused, raised there, is answered by _serve)"""
        body = args.get("body")
        v = body.get(key) if isinstance(body, RequestBody) else args.get(key)
        if not isinstance(v, str):
            return None
        raw = v.encode("utf-8", "surrogateescape")
        if len(raw) > limit:
            return _refusal(422, "bad_json", f"{key} is {len(raw)} bytes; its buffer holds {limit}")
        return raw

    def _resolve_path(self, raw):
        """P 7.3.2 path steps 1 to 3: the join to the cwd, the percent-decoding, the normalisation. -> the normalised
        path ("/" or "/SEG/SEG") or a refusal"""
        if not raw.startswith(b"/"):
            cwd = self._run["cwd"].encode("latin-1")
            raw = (b"/" if cwd in (b"", b"/") else cwd + b"/") + raw
        if len(raw) + 1 > RUN_CELL:
            return _refusal(400, "name_too_long", f"the path joined to the cwd is {len(raw)} bytes")
        try:
            return normal_path(percent_decode(raw))
        except BadPath as e:
            return _refusal(400, "bad_path", str(e))

    def _card_stat(self, norm):
        """P 7.3.2 step 4 and 7.3.3: the normalised path on the card -> "file", "dir" or a refusal (404 not_found,
        500 disk_error)"""
        parts = [p for p in norm.split("/") if p]
        try:
            host = cartfs.host_path(self.card, parts)
        except cartfs.Refused:
            return _refusal(404, "not_found", f"{norm} is not on the card")
        try:
            st = os.stat(host)
        except (FileNotFoundError, NotADirectoryError):
            return _refusal(404, "not_found", f"{norm} is not on the card")
        except OSError as e:
            return _refusal(500, "disk_error", f"{norm}: {e.strerror or e}")
        return "dir" if stat.S_ISDIR(st.st_mode) else "file"

    @staticmethod
    def _st_cell(raw):
        """P 7.3.2: the path as typed, each / as \\, at most 126 bytes (QUIRKS path_cut_to_126), NUL-padded"""
        return raw.replace(b"/", b"\\")[:RUN_CELL - 2].ljust(RUN_CELL, b"\0")

    def _program(self, args):
        """run and load after their gate (P 7.3.3) -> (path cell, cmdline cell, normalised path) or a refusal"""
        raw = self._scan(args, "path", RUN_CELL - 1)
        if raw is None:
            return _refusal(422, "unprocessable", "the JSON body needs a path string")
        if isinstance(raw, dict):
            return raw
        cmd = self._scan(args, "cmdline", RUN_CELL - 1)
        if isinstance(cmd, dict):
            return cmd
        cmd = cmd or b""
        norm = self._resolve_path(raw)
        if isinstance(norm, dict):
            return norm
        if norm == "/":
            return _refusal(400, "bad_path", "the path names the root")
        kind = self._card_stat(norm)
        if isinstance(kind, dict):
            return kind
        if kind == "dir":
            return _refusal(404, "is_directory", f"{norm} is a folder")
        cmd_cell = (bytes([len(cmd)]) + cmd).ljust(RUN_CELL, b"\0")      # P 1.5: TOS form, the length byte first
        return [(R_RUN_PATH, self._st_cell(raw)), (R_RUN_CMDLINE, cmd_cell)], norm

    # records (P 5.3)

    def _submit(self, cmd, sentinel, cells, path=None, clear_exit=True, **more):
        """a submit record (busy set, the command, started now and finished 0; the exit code cleared unless
        clear_exit is False; last_path the normalised path, "" to clear it, None to leave it), then the cells and
        the sentinel for the ST"""
        r = self._run
        r.update(busy=True, cmd=cmd, started=self._ms(), finished=0, **more)
        if clear_exit:
            r["exit"] = None
        if path is not None:
            r["path"] = path
        self._out += cells + [(SENTINEL, _long(sentinel))]

    def _record(self, cmd):
        """the generic command record (RESET, JUMP, adv LOAD): both times now, the exit code and the path cleared"""
        now = self._ms()
        self._run.update(cmd=cmd, started=now, finished=now, exit=None, path="")

    def _meminfo_submit(self, sentinel):
        self._submit("MEMINFO", sentinel, [], path="", clear_exit=False, pending=True)

    def _done(self, **fields):
        """a done record: busy cleared, finished now, the fields stored"""
        self._run.update(busy=False, finished=self._ms(), **fields)

    def _load_done(self, r):
        if r > 0:
            self._done(basepage=r, load_errno=None)
        else:
            self._done(basepage=0, load_errno=r)

    def _unload_done(self, r):
        if r == 0:
            self._done(basepage=0, load_errno=None)
        else:
            self._done(load_errno=r)

    def _meminfo_done(self, snap):
        self._done(snapshot=snap, pending=False)

    @staticmethod
    def _snapshot_body(snap):
        """P 7.3.4: the meminfo fields, then decoded (either bank non-zero)"""
        return {**snap, "decoded": (snap["bank0_kb"], snap["bank1_kb"]) != (0, 0)}

    # handlers (P 7.3.3)

    def _req_state(self, args):
        return _response(200, self._state_body())

    def _req_adv(self, args):
        return _response(200, self._adv_body())

    def _req_run(self, args):
        """EXECUTE: the ST path and cmdline, the submit, sentinel $0502; 202 (no wait)"""
        got = self._gate() or self._program(args)
        if isinstance(got, dict):
            return got
        cells, norm = got
        self._submit("EXECUTE", SENT_EXECUTE, cells, path=norm)
        return _response(202, ACCEPTED)

    def _req_load(self, args):
        """LOAD: 409 program_already_loaded while a basepage is stored, then as run; sentinel $0506; waits for busy
        to clear (10 s)"""
        got = self._gate()
        if got is None and self._run["basepage"]:
            got = _refusal(409, "program_already_loaded", f"a program is loaded at ${self._run['basepage']:X}")
        got = got or self._program(args)
        if isinstance(got, dict):
            return got
        cells, norm = got
        self._submit("PEXEC_LOAD", SENT_LOAD, cells, path=norm, load_errno=None)
        return self._wait(lambda: not self._run["busy"], self._load_answer, self._load_expired, WAIT_LOAD_S)

    def _load_answer(self):
        r = self._run
        if r["load_errno"] is not None:
            return _refusal(422, "pexec_failed", f"Pexec(3) gave {r['load_errno']}", gemdos_errno=r["load_errno"])
        return _response(200, {"ok": True, "loaded": True, "basepage": r["basepage"]})

    def _load_expired(self):
        self._load_done(0)                    # QUIRKS load_timeout_records: the made-up LOAD done with 0
        return _refusal(504, "gateway_timeout", "no DONE_LOAD within 10 s")

    def _loaded(self):
        if not self._run["basepage"]:
            return _refusal(409, "no_program_loaded", "no program is loaded (load one first)")
        return None

    def _req_exec(self, args):
        """EXEC: the cached basepage at $FA4494, the submit, sentinel $0507; 202"""
        refused = self._gate() or self._loaded()
        if refused:
            return refused
        self._submit("PEXEC_EXEC", SENT_EXEC, [(R_RUN_BASEPAGE, _long(self._run["basepage"]))])
        return _response(202, ACCEPTED)

    def _req_unload(self, args):
        """UNLOAD: the basepage remembered and written, the submit, sentinel $0508; waits for busy to clear (5 s)"""
        refused = self._gate() or self._loaded()
        if refused:
            return refused
        base = self._run["basepage"]
        self._submit("PEXEC_UNLOAD", SENT_UNLOAD, [(R_RUN_BASEPAGE, _long(base))], load_errno=None)

        def answer():
            e = self._run["load_errno"]
            if e is not None:
                return _refusal(422, "mfree_failed", f"Mfree gave {e}", gemdos_errno=e)
            return _response(200, {"ok": True, "unloaded": True, "basepage": base})

        def expired():
            self._unload_done(-1)             # the made-up UNLOAD done with -1 (P 5.3)
            return _refusal(504, "gateway_timeout", "no DONE_UNLOAD within 5 s")
        return self._wait(lambda: not self._run["busy"], answer, expired, WAIT_UNLOAD_S)

    def _req_cd(self, args):
        """CD: the path (a folder; "/" not checked), the ST path, the submit (the cwd changes at once, the previous
        one saved), sentinel $0503; 202"""
        refused = self._gate()
        if refused:
            return refused
        raw = self._scan(args, "path", RUN_CELL - 1)
        if raw is None:
            return _refusal(422, "unprocessable", "the JSON body needs a path string")
        if isinstance(raw, dict):
            return raw
        norm = self._resolve_path(raw)
        if isinstance(norm, dict):
            return norm
        if norm != "/":
            kind = self._card_stat(norm)
            if isinstance(kind, dict):
                return kind
            if kind != "dir":
                return _refusal(400, "bad_path", f"{norm} is not a folder")
        r = self._run
        self._submit("CD", SENT_CD, [(R_RUN_PATH, self._st_cell(raw))], path=norm, clear_exit=False, cd_errno=None,
                     cwd_prev=r["cwd"], cwd=norm)
        return _response(202, ACCEPTED)

    def _req_res(self, args):
        """RES: rez "low" (0) or "med" (1) as the word at $FA4490 (the word after it 0), sentinel $0504; 202"""
        refused = self._gate()
        if refused:
            return refused
        rez = self._scan(args, "rez", 7)
        if rez is None:
            return _refusal(422, "unprocessable", 'the JSON body needs rez: "low" or "med"')
        if isinstance(rez, dict):
            return rez
        if rez not in (b"low", b"med"):
            return _refusal(400, "bad_request", 'rez is "low" or "med"')
        self._submit("RES", SENT_RES, [(R_RUN_REZ, struct.pack(">HH", (b"low", b"med").index(rez), 0))], path="",
                     clear_exit=False, res_errno=None)
        return _response(202, ACCEPTED)

    def _req_reset(self, args):
        """reset: the RESET record (busy forced false, cwd, the previous cwd and the cd errno cleared), sentinel
        $0601, the relaunch at now + 3 s (P 5.4); no busy check, no hook check (P 7.3.5)"""
        refused = self._gate(busy_check=False)
        if refused:
            return refused
        self._record("RESET")
        self._run.update(busy=False, cwd="", cwd_prev="", cd_errno=None)
        self._out.append((SENTINEL, _long(SENT_ADV_RESET)))
        self._relaunch = self.clock() + RELAUNCH_RESET_S
        return _response(202, ACCEPTED)

    def _meminfo_wait(self):
        def answer():
            snap = self._run["snapshot"]
            if snap is None:                  # P 7.3.3: written in the handler; only a DONE_HELLO inside the wait
                return _refusal(500, "no_snapshot", "no MEMINFO snapshot")
            return _response(200, {"ok": True, **self._snapshot_body(snap)})
        return self._wait(lambda: not self._run["pending"], answer, self._meminfo_expired, WAIT_MEMINFO_S)

    def _meminfo_expired(self):
        self._meminfo_done(dict(ZERO_SNAPSHOT))   # QUIRKS meminfo_timeout_zero_snapshot
        return _refusal(504, "gateway_timeout", "no MEMINFO frame within 1 s")

    def _req_meminfo(self, args):
        """MEMINFO: the submit, sentinel $0505; waits for meminfo pending to clear (1 s)"""
        refused = self._gate()
        if refused:
            return refused
        self._meminfo_submit(SENT_MEMINFO)
        return self._meminfo_wait()

    def _req_adv_meminfo(self, args):
        """P 7.3.5: no busy check and no hook check, yet a full MEMINFO submit (QUIRKS adv_meminfo_full_submit);
        sentinel $0603; waits as meminfo does"""
        refused = self._gate(busy_check=False)
        if refused:
            return refused
        self._meminfo_submit(SENT_ADV_MEMINFO)
        return self._meminfo_wait()

    def _vbl_hook(self):
        """P 5.5: adv/jump and adv/load are refused unless DONE_HELLO reported vector id 0 (VBL)"""
        if self._run["vector"] != 0:
            return _refusal(409, "wrong_hook", f"the advanced hook is {self._adv_body()['hook_vector']}, not vbl")
        return None

    def _req_adv_jump(self, args):
        """JUMP: slot 17 = the address, the JUMP record (busy untouched), sentinel $0604; 202; no RAM range check"""
        refused = self._gate(busy_check=False) or self._vbl_hook()
        if refused:
            return refused
        raw = self._scan(args, "address", 23)
        if raw is None:
            return _refusal(422, "unprocessable", "the JSON body needs an address string")
        if isinstance(raw, dict):
            return raw
        addr = _st_address(raw)
        if addr is None:
            return _refusal(400, "bad_request", "address: decimal, 0x hex or 0 octal, even, at most $FFFFFF")
        self._out += [(slot(17), _long(addr)), (SENTINEL, _long(SENT_ADV_JUMP))]
        self._record("JUMP")
        return _response(202, ACCEPTED)

    def _req_adv_load(self, args):
        """P 7.3.6 in its order: the gate and the hook, the body (411, 413), the query's address and size, the
        snapshot (fetched only when none is stored or one is pending), the RAM range, then 8192-byte chunks at
        $FA6B00 (slot 18 the target, slot 19 the length, sentinel $0605), each waited for (1 s); 200, then the LOAD
        record"""
        refused = self._gate(busy_check=False) or self._vbl_hook()
        if refused:
            return refused
        data = args.get("data") or b""
        if not data:
            return _refusal(411, "length_required", "adv/load needs a body")
        if len(data) > BODY_MAX:
            return _refusal(413, "payload_too_large", f"the body is {len(data)} bytes; at most {BODY_MAX}")
        text = args.get("address")
        raw = text.encode("utf-8", "surrogateescape") if isinstance(text, str) else b""
        if not raw or len(raw) > 23:
            return _refusal(400, "bad_request", "the query needs an address of at most 23 bytes")
        addr = _st_address(raw)
        if addr is None:
            return _refusal(400, "bad_request", "address: decimal, 0x hex or 0 octal, even, at most $FFFFFF")
        size = args.get("size")
        count = len(data)
        if isinstance(size, str) and size:
            n = _c_number(size.encode("utf-8", "surrogateescape"))
            if not n:
                return _refusal(400, "bad_request", f"size {size!r} is not a byte count above 0")
            count = min(n, count)
        job = {"address": addr, "data": bytes(data[:count]), "sent": 0}
        if self._run["pending"] or self._run["snapshot"] is None:
            self._meminfo_submit(SENT_ADV_MEMINFO)

            def fetched():
                if self._run["snapshot"] is None:
                    return _refusal(500, "no_snapshot", "no MEMINFO snapshot")
                return self._adv_load_go(job)
            return self._wait(lambda: not self._run["pending"], fetched, self._meminfo_expired, WAIT_MEMINFO_S)
        return self._adv_load_go(job)

    def _adv_load_go(self, job):
        m = self._run["snapshot"]
        end = job["address"] + len(job["data"])
        if job["address"] < m["membottom"] or end > 0xFFFFFFFF or end > m["phystop"]:
            return _refusal(400, "ram_overflow", f"${job['address']:X}+{len(job['data'])} lies outside "
                                                 f"[${m['membottom']:X}, ${m['phystop']:X}]")
        return self._adv_chunk(job)

    def _adv_chunk(self, job):
        """the next chunk: the acknowledgement cleared, the writes, the wait; after the last one, 200 and the LOAD
        record"""
        if job["sent"] >= len(job["data"]):
            self._record("LOAD")
            return _response(200, {"ok": True, "loaded": True, "address": job["address"], "bytes": len(job["data"])})
        part = job["data"][job["sent"]:job["sent"] + ADV_CHUNK]
        target = job["address"] + job["sent"]
        job["sent"] += len(part)
        self._run["chunk_ack"] = False
        self._out += [(R_ADV_BUF, part), (slot(18), _long(target)), (slot(19), _long(len(part))),
                      (SENTINEL, _long(SENT_ADV_LOAD))]
        return self._wait(lambda: self._run["chunk_ack"], lambda: self._adv_chunk(job),
                          lambda: _refusal(504, "gateway_timeout", "no $0681 within 1 s"), WAIT_CHUNK_S)

    # frames from the runner (P 5.2, 5.5): each done record also sets the sentinel back to 0 ahead of the
    # acknowledgement (P 5.2); none looks at what is in flight (QUIRKS done_clears_busy_unchecked)

    def _done_execute(self, c):
        self._done(exit=_signed(c.regs.get("d3", 0)))
        return [(SENTINEL, _long(0))]

    def _done_exec(self, c):
        self._done(exit=_signed(c.regs.get("d3", 0)))
        return [(SENTINEL, _long(0))]

    def _done_cd(self, c):
        r = _signed(c.regs.get("d3", 0))
        if r:                                         # P 5.3: the cwd back to the saved one on a non-zero result
            self._run["cwd"] = self._run["cwd_prev"]
        self._done(cd_errno=r)
        return [(SENTINEL, _long(0))]

    def _done_res(self, c):
        self._done(res_errno=_signed(c.regs.get("d3", 0)))
        return [(SENTINEL, _long(0))]

    def _done_load(self, c):
        self._load_done(_signed(c.regs.get("d3", 0)))
        return [(SENTINEL, _long(0))]

    def _done_unload(self, c):
        self._unload_done(_signed(c.regs.get("d3", 0)))
        return [(SENTINEL, _long(0))]

    def _done_hello(self, c):
        """P 5.3: the session reset (the last command, its path, the exit code and the times kept), then the hook
        as reported (bit 0 installed, bits 8-15 the vector id, $FF when not installed), the relaunch ticker
        cancelled, the sentinel 0"""
        d3 = c.regs.get("d3", 0)
        keep = {k: self._run[k] for k in ("cmd", "path", "exit", "started", "finished")}
        self._run = {**self._runner_clean(), **keep}
        installed = bool(d3 & 1)
        self._run.update(adv=installed, vector=(d3 >> 8 & 0xFF) if installed else 0xFF)
        self._relaunch = 0.0
        return [(SENTINEL, _long(0))]

    def _done_meminfo(self, c):
        """$0586 (P 5.2 MEMINFO and P 5.5's hook alike): the 24-byte struct becomes the snapshot"""
        buf = self._buffer(c, 24)
        if len(buf) < 24:
            raise CartError(f"MEMINFO frame carries {len(buf)} bytes, not 24")
        self._meminfo_done(dict(zip(SNAPSHOT_FIELDS, struct.unpack(">IIIIIHH", buf))))
        return [(SENTINEL, _long(0))]

    def _adv_jump_done(self, c):
        return [(SENTINEL, _long(0))]

    def _adv_chunk_done(self, c):
        self._run["chunk_ack"] = True
        return [(SENTINEL, _long(0))]

    def _ack(self, token):
        s = token & 0xFFFFFFFF
        n = (self._seed + 0x9E3779B9) & 0xFFFFFFFF
        while n == s:
            n = (n + 1) & 0xFFFFFFFF
        self._seed = n
        return [(SEED_CELL, _long(n)), (TOKEN_CELL, _long(s))]

    def poll(self, now):
        """What the RP does on its own (P 9): the end of a runner handler whose wait is over (P 7.3.4); the writes
        the runner's handlers left for the ST; the countdown, redrawn once a second, at 0 the same as U (items 4, 5);
        the relaunch ticker (item 6, P 5.4: sentinel 5 once its time has passed, then again every 500 ms while the
        runner is active)."""
        self._check_wait(now)
        writes, self._out = self._out, []
        writes += self._countdown(now)
        if self.active and self._relaunch and now >= self._relaunch:
            writes.append((SENTINEL, _long(SENT_START_RUNNER)))
            self._relaunch = now + RELAUNCH_EVERY_S
        return writes

    def _countdown(self, now):
        if self._mode != "setup" or not self._counting:
            return []
        left = max(0, min(COUNTDOWN_S, COUNTDOWN_S - int(now - self._start)))
        if left == self._left:
            return []
        self._left = left
        if left > 0:
            return self._screen_writes()
        self._stop_countdown("Countdown over")
        writes = self._launch(SENT_START_RUNNER, "runner", "Runner")
        return writes + self._screen_writes()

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
        if self.font is not None:                         # P 9 item 1: the menu is drawn at power-up
            self._fb = self._render()
            img[FRAMEBUFFER - CART_BASE:FRAMEBUFFER - CART_BASE + FB_BYTES] = self._swapped(self._fb)
        return bytes(img)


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
