#!/usr/bin/env python3
"""emu.py: a headless Hatari (the Atari ST emulator) for the atari-1040st mod's emulator view, and the verbs that
drive it. One emulator at a time per ATARI_HOME. JSON Lines out (card.emit: {"ev": ..., "t": epoch}).

  serve [options]       long-lived: start Hatari, own its command fifo, publish its screen, answer the short verbs
                        on a unix socket, and end Hatari on every way out (stop, signal, stdout closed, own death).
    --image PATH          the disk in A: (.st, .msa, or a raw .img, mounted as .st)       --image-b PATH  B:
    --tos 1.00|1.04|PATH  default 1.00: $ATARI_HOME/roms/*.img by the version word at offset 2 (for 1.00 the dump with
                          CRC-32 d331af30 first, else the first by name)
    --monitor color|mono  default color (low resolution; mono is 640 x 400)   --mem 1|2|4  MB, default 1
    --boot hd|floppy      hd (default): TOS boots from C: (<run>/hd/C, holding REMOTE.ACC and DESKTOP.INF), D:
                          (<run>/hd/D) holds the accessory's mailbox, the disk sits in A: (its AUTO programs do not
                          run). C: and D: keep what the ST saves there from start to start. floppy: TOS boots from A:
                          like a real ST (AUTO programs run), no hard disk, no accessory, no mouse verbs
    --copy                mount writable working copies (<run>/a-copy.<ext>, <run>/b-copy.<ext>); without it each
                          disk is a read-only copy in the run folder, so the image file is never written. Working
                          copies are kept: the working copy itself given as the image is used as it is, and one a
                          new --copy would replace is kept as <run>/a-copy-<UTC stamp>.<ext> (named in "kept")
    --desk FILE           with the hd boot: this DESKTOP.INF goes on C: for this start in place of the mod's own
                          (atari/emu_desk.inf). TOS 1.04 reads C:'s; TOS 1.00 under Hatari reads A:'s whatever C:
                          holds (Hatari's hard-disk folder emulation is incomplete before TOS 1.04)
    --fps N               1..15 pictures a second at most, default 10
    --tools DIR           where REMOTE.ACC is (default $ATARI_HOME/tools, then $ATARI_HOME/build/remote/tools)
    --cols C --rows R --style quad|braille|half    the first cell grid (default 80 x 30 quad). quad: 2 x 2 solid
                          blocks a cell (U+2580..U+259F); braille: 2 x 4 dots a cell, finer but dotted in most terminal
                          fonts; half: U+2580, upper and lower half, coarsest
    --cart devops         an emulated SidecarTridge running the DevOps ST code ($ATARI_HOME/cart/devops.rom, a known
                          build; cartemu.py rom installs it) with drive D: on $ATARI_HOME/emu/card. The boot is from A:
                          (--boot hd is refused: Hatari cannot use a cartridge image and its hard-disk emulation
                          together; with no --image A: gets the blank disk), 1 MB only (--mem 2|4 refused: the
                          breakpoint sites of the cartridge code's RAM copies are known for 1 MB). Hatari gets
                          --cartridge <run>/cart.img --parse <run>/cart-bp.ini; every output line goes through
                          cartlink.Link, each command (logged to <run>/cart.log; a retry of the last command from its
                          code copy is logged with dup true, not counted and not answered again) is answered by
                          cartemu.Cartridge with one debugger file. The ST is held at the wait loop that completes a
                          command (cartlink: the hold, <run>/cart-hold) until serve releases it, so no emulated time
                          passes while the answer is worked out: with no latency the release carries the answer (and
                          any redraw made before it); otherwise answers go through the fifo ahead of any queued
                          screenshot request, answers and the countdown's redraws in the order they were made. Every
                          cartridge write also goes into <run>/cart.img at once: Hatari reloads that file on a cold
                          reset, and the cartridge keeps what it wrote across any ST reset. The setup screen's glyphs
                          are the TOS image's own 8x8 system font. Fast-forward stays off.
    --midi vs1680         wire the ST's MIDI ports to a VS-1680 model with no window: vstudio.py peer (the virtual
                          recorder of VS Studio's own folder, ATARI_VSTUDIO) runs as serve's child on two fifos in
                          <run>/vs1680 (from-st, to-st) and writes state.json and traffic.jsonl there; Hatari gets
                          --midi-in to-st --midi-out from-st. The peer starts before Hatari and ends after it; when
                          it dies the ST keeps running with nobody on MIDI (the status events say so)
    --midi-sync Clock|MTC with --midi: what the model sends the ST while its transport runs (default Clock)
    --cart-latency MS     0..10000: each answer is sent this long after its command (default 0); the ST is released
                          at once and runs its wait loop meanwhile, as with a slow RP
    --cart-mute N         the Nth command (counted from 1) gets no answer, so the ST's timeout path runs
    --cart-mute-count K   with --cart-mute: K commands from the Nth on get no answer (1 to 1000, default 1); each
                          retry the ST makes of a command it got no answer to counts as a command, so K counts
                          frames, and a run stopped before K is used up stays silent from the Nth to its end
  Events: {"ev":"emu","state":"starting",...} once; {"ev":"emu","state":"running","pid","tos","rom","rom_crc",
  "monitor","mem","boot","a","b","copy","a_copy","b_copy","run","frames",...,"kept"?} once the first picture is
  decoded (a_copy / b_copy: true a writable working copy, false write-protected, null empty; kept: where earlier
  working copies were kept, only when one was);
  {"ev":"frame","n","w","h","rez","rgb","cols","rows","style","cells"} for each changed picture (both files complete
  before the line); {"ev":"emu","state":"status","fps","speed","accessory","a","b","a_copy","b_copy"} on change, at
  most every 2 s;
  {"ev":"emu","state":"stopped","reason","code"} last (code: Hatari's exit status); {"ev":"error","error"}.
  With --cart the running and status events (and the status verb) carry "cart": {"app","version","mode":
  "setup"|"gemdrive"|"runner","card","latency_ms","muted":[N,...],"commands","not_emulated":[...],"api":
  "127.0.0.1:<port>"}, and a register dump the link cannot pair is reported as {"ev":"cart","state":"error","error"}
  while serve goes on. "api" is the cartridge's HTTP interface (cartapi.py, P 7) on a free loopback port, so the
  workers that drive the real cartridge drive this one with SIDECART_HOST=127.0.0.1:<port>; it closes with serve.
  Exit: 0 stopped by the stop verb, a signal or a closed stdout; 2 another serve runs; 3 Hatari exited or stopped
  answering; 4 bad arguments; 5 Hatari could not be started.

Short verbs (one result event, then exit):
  status                          {"ev":"emu_status","running":bool,...}; exit 0 either way
  stop                            end the emulator, wait (10 s) until it is gone: {"ev":"emu_stop","ok":true}
  key SC d|u                      one key edge; SC one or two hex digits (an ST scancode)
  tap SC [--mods sca]             press and release, with Shift / Control / Alternate held around it
  type TEXT                       the text as key presses 40 ms apart, mapped with the machine's own KEYTBL once
                                  REMOTE.ACC has answered (else a US table); any character without a key: exit 4,
                                  nothing typed. key / tap / type: {"ev":"emu_key","ok":true,"sent":N}; while
                                  another request's keys are still going out: exit 3 "busy typing", nothing sent
  move X Y | click X Y [--button left|right] | dclick X Y | drag X1 Y1 X2 Y2
                                  the mouse through REMOTE.ACC's mailbox (hd boot only):
                                  {"ev":"emu_mouse","verb","ok","x","y","rez","error"}
  shot [--out PNG]                the newest picture as a native-resolution PNG (default
                                  $ATARI_HOME/emu/shots/shot-<UTC>.png): {"ev":"emu_shot","ok":true,"png","w","h","rez"}
  insert PATH [--drive a|b] [--copy]    {"ev":"emu_insert","ok":true,"drive","file","mounted","copy","kept"}
  eject [--drive a|b]             {"ev":"emu_eject","ok":true,"drive","file"}
  reset [--cold]                  {"ev":"emu_reset","ok":true,"cold":bool}
  view [--cols C] [--rows R] [--style quad|braille|half]   the cell grid serve renders (C 20..256, R 8..128)
  runner REQUEST [KEY=VALUE ...] [--data FILE]
                                  with --cart: one request to the emulated cartridge's runner (cartemu.Cartridge
                                  .runner_post; REQUEST is the path below /api/v1/runner, e.g. state, run, load, exec,
                                  unload, cd, res, reset, meminfo, adv, adv/meminfo, adv/jump, adv/load; KEY=VALUE are
                                  its JSON fields as strings, e.g. path=/TOOLS/NOP0.TOS cmdline=..., rez=low,
                                  address=0x...; --data the adv/load body). load, unload, meminfo and adv requests that
                                  wait for the ST are answered once its frame is in or their wait is over (at most 20 s):
                                  {"ev":"emu_runner","ok":status<400,"request","status","body","headers"}; exit 3 when
                                  the status is 400 or more
Exit: 0 ok; 2 no emulator is running; 3 the emulator or the accessory refused or timed out; 4 bad arguments.

Files: run folder $ATARI_HOME/emu/run (0700: lock, state.json, ctl.sock, fifo, trace, hd/C, hd/D/REMOTE, home,
hatari.log, hatari.out, remote-state.json, a-ro.st, the working copies a-copy.st / b-copy.st and the kept ones
a-copy-<stamp>.st ...; with --cart also cart.img, cart-bp.ini, cart-*.ini, cart.log and the last answer files
cart-ans-<n>.*; serve never removes hd or a working copy), pictures in /dev/shm/atari-emu-<uid> (0700:
Hatari's frame.neo, screen-<W>x<H>.rgb, cells-<C>x<R>-<style>.bin; removed when serve ends), shots in
$ATARI_HOME/emu/shots.
Environment: ATARI_HOME (default ~/atari-st); ATARI_HATARI (the Hatari binary, default hatari on PATH) and
ATARI_EMU_FRAMES (the picture folder) exist for tests.

Gaps / not covered: one emulator per ATARI_HOME, and the picture folder is per user, so two ATARI_HOMEs running at
once must set ATARI_EMU_FRAMES apart. Kept working copies stay in the run folder until removed by hand, and a
working copy is never written back to the image it came from. Hatari's stdout is assumed to stay line-flushed (measured with Hatari 2.6.1 only).
With --cart: with no --cart-latency an answer reaches the ST before it leaves the wait loop's first instruction; with
one, answers reach it at fifo granularity (one write every FIFO_GAP_S, then Hatari's next frame); a redraw already
written to the fifo can land after an answer released through the hold; a command
the ST sends after an answer landed between two of its attempts carries the new token and is applied again;
cart.log is rotated to cart.log.1 at CART_LOG_MAX (at most two files); restarting serve restarts the cartridge (the
setup screen and its countdown); the HTTP interface's gaps are cartapi.py's.
"""
import base64
import contextlib
import ctypes
import errno
import fcntl
import json
import os
import re
import select
import selectors
import shutil
import signal
import socket
import stat
import struct
import subprocess
import sys
import threading
import time
import zlib
from operator import itemgetter

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import card  # noqa: E402
import cartapi  # noqa: E402
import cartemu  # noqa: E402
import cartlink  # noqa: E402
import remote  # noqa: E402
import stprobe  # noqa: E402

OK, NOT_RUNNING, REFUSED, BAD_ARGS, NO_START = 0, 2, 3, 4, 5
MIDI_PEERS = ("vs1680",)
MIDI_SYNCS = ("Clock", "MTC")
PEER_READY_S = 15.0         # how long serve waits for the MIDI peer's ready line before it gives up the start
PEER_DIR = "vs1680"         # the peer's folder in the run folder: its fifos, state.json, traffic.jsonl, peer.log


def select_read(fd, timeout):
    """select.select on one readable fd, never with a negative timeout"""
    return select.select([fd], [], [], max(0.0, timeout))
NOT_RUNNING_WORDS = "no emulator is running (start one with: emu.py serve, or /atari emu start)"
DESK_INF = os.path.join(HERE, "..", "atari", "emu_desk.inf")
TOS100_CRC = 0xD331AF30
IMAGE_EXTS = {".st": ".st", ".msa": ".msa", ".img": ".st"}
ANSWER_TIMEOUT_S = 5.0          # screenshot requests unanswered this long end serve
RESEND_S = 1.0                  # a request unanswered this long is taken as lost (seen once around a cold reset)
FIRST_FRAME_S = 30.0            # Hatari must answer its first screenshot request within this after the spawn
FIFO_GAP_S = 0.04               # Hatari 2.6.1 drops some fifo writes closer than a frame: 8 % at 20 ms, none at 40
KEY_PACE_S = FIFO_GAP_S         # one key group a write
STATUS_EVERY_S = 2.0
ACC_FRESH_S = 4.0               # the accessory counts as answering when it polled its mailbox this recently
RENDER_BUDGET_S = 0.05
MOUSE_TIMEOUT_S = 10
MAX_PAIRS = 1024
CARTS = ("devops",)             # the cartridge apps emulated
CART_IMG, CART_BP, CART_LOG = "cart.img", "cart-bp.ini", "cart.log"
CART_LATENCY_MAX_MS = 10000
CART_MUTE_COUNT_MAX = 1000
ANSWERS_KEPT = 64               # answer files older than this many answers are removed (long since read by Hatari)
CART_LOG_MAX = 4 * 1024 * 1024  # cart.log is rotated to cart.log.1 at 4 MB: at most about 8 MB of command log a run


class EmuError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def emit(ev, **fields):
    card.emit(ev, **fields)


# ---------------------------------------------------------------- places

def atari_home():
    return os.environ.get("ATARI_HOME") or os.path.expanduser("~/atari-st")


def run_dir():
    return os.path.join(atari_home(), "emu", "run")


def shots_dir():
    return os.path.join(atari_home(), "emu", "shots")


def frames_dir():
    if os.environ.get("ATARI_EMU_FRAMES"):
        return os.environ["ATARI_EMU_FRAMES"]
    if os.path.isdir("/dev/shm"):
        return f"/dev/shm/atari-emu-{os.getuid()}"
    return os.path.join(run_dir(), "frames")


def make_frames_dir(path):
    """Create the private picture folder, or reuse it only if it is a real folder of ours with no access for others.
    It lives in a shared directory (/dev/shm), so a symlink or someone else's folder in its place is refused."""
    try:
        os.mkdir(path, 0o700)
    except FileExistsError:
        st = os.lstat(path)
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
            raise PermissionError(errno.EPERM, "the picture folder is not a private folder of this user "
                                  "(a symlink, another owner or open permissions); remove it or set ATARI_EMU_FRAMES", path)
    os.chmod(path, 0o700)  # checked above: a real folder, not a symlink


def remove_frames_dir(path):
    """Remove the picture folder; a symlink in its place is unlinked, never followed."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        with contextlib.suppress(OSError):
            os.unlink(path)
    elif st.st_uid == os.getuid():
        shutil.rmtree(path, ignore_errors=True)


def hatari_bin():
    if os.environ.get("ATARI_HATARI"):
        return os.environ["ATARI_HATARI"]
    return shutil.which("hatari") or "hatari"


# ---------------------------------------------------------------- pictures

SCREEN_SIZE = {0: (320, 200, 4), 1: (640, 200, 2), 2: (640, 400, 1)}
NEO_SIZE = 128 + 32000
# PLANE_TABLES[p][b]: the 8 pixels of byte b of bitplane p, one byte each, holding bit p of the colour index
PLANE_TABLES = [[bytes(((b >> (7 - k)) & 1) << p for k in range(8)) for b in range(256)] for p in range(4)]


class Screen:
    """A decoded picture: rez, w, h, idx (one palette index per pixel, row by row), colors (index -> 0xRRGGBB)."""
    __slots__ = ("rez", "w", "h", "idx", "colors")

    def __init__(self, rez, w, h, idx, colors):
        self.rez, self.w, self.h, self.idx, self.colors = rez, w, h, idx, list(colors)


def _st_colour(word, ste):
    def chan(v):
        v &= 0xF
        return (((v & 7) << 1) | (v >> 3)) * 17 if ste else (v & 7) * 255 // 7
    return chan(word >> 8) << 16 | chan(word >> 4) << 8 | chan(word)


def decode_neo(data):
    """Hatari's .neo screenshot (128-byte header: word 1 the resolution, bytes 4..35 the palette; then the 32,000
    screen bytes) -> Screen. Colours as stprobe.degas_to_png: 3-bit ST channels, 4-bit when a palette word uses the
    STE bit; in high resolution bit 0 of palette word 0 set means index 0 is white."""
    if len(data) != NEO_SIZE:
        raise ValueError(f"a .neo screenshot is {NEO_SIZE} bytes, not {len(data)}")
    rez = int.from_bytes(data[2:4], "big")
    if rez not in SCREEN_SIZE:
        raise ValueError(f"resolution word {rez} is not 0, 1 or 2")
    pal = struct.unpack(">16H", data[4:36])
    scr = data[128:]
    w, h, planes = SCREEN_SIZE[rez]
    if planes == 1:
        idx = b"".join(map(PLANE_TABLES[0].__getitem__, scr))
        colors = [0xFFFFFF, 0x000000] if pal[0] & 1 else [0x000000, 0xFFFFFF]
        return Screen(rez, w, h, idx, colors)
    acc = 0
    per = len(scr) // planes
    for p in range(planes):
        pb = bytearray(per)
        pb[0::2] = scr[2 * p::2 * planes]
        pb[1::2] = scr[2 * p + 1::2 * planes]
        acc |= int.from_bytes(b"".join(map(PLANE_TABLES[p].__getitem__, pb)), "big")
    ste = any(c & 0x888 for c in pal)
    return Screen(rez, w, h, acc.to_bytes(w * h, "big"), [_st_colour(c, ste) for c in pal[:1 << planes]])


def _channel_tables(colors):
    pad = [0] * (256 - len(colors))
    return (bytes([c >> 16 & 255 for c in colors] + pad), bytes([c >> 8 & 255 for c in colors] + pad),
            bytes([c & 255 for c in colors] + pad))


def screen_rgb(s):
    """the picture as 3 bytes a pixel, native resolution"""
    r, g, b = _channel_tables(s.colors)
    out = bytearray(len(s.idx) * 3)
    out[0::3] = s.idx.translate(r)
    out[1::3] = s.idx.translate(g)
    out[2::3] = s.idx.translate(b)
    return bytes(out)


# braille dot (column, row) for bits 0..7 of the cell's code point offset
BRAILLE_DOTS = ((0, 0), (0, 1), (0, 2), (1, 0), (1, 1), (1, 2), (0, 3), (1, 3))
# quadrant (column, row) for mask bits 0..3 (UL 1, UR 2, LL 4, LR 8), and the block element drawing each mask
QUADS = ((0, 0), (1, 0), (0, 1), (1, 1))
QUAD_GLYPHS = (0x20, 0x2598, 0x259D, 0x2580, 0x2596, 0x258C, 0x259E, 0x259B,
               0x2597, 0x259A, 0x2590, 0x259C, 0x2584, 0x2599, 0x259F, 0x2588)
STYLES = ("quad", "braille", "half")
PACK = struct.Struct("<III").pack
_PLANS = {}


def _samples(n_px, n_units):
    """sample coordinates per unit when n_px pixels are shown as n_units: up to 4 evenly spaced per unit"""
    sub = max(1, min(4, round(n_px / n_units)))
    return [[min(n_px - 1, int((u + (i + 0.5) / sub) * n_px / n_units)) for i in range(sub)]
            for u in range(n_units)], sub


def _plan(w, h, cols, rows, style):
    """-> (itemgetter over the pixel offsets each cell samples, in cell order; samples per cell; per dot, quadrant
    or half)"""
    key = (w, h, cols, rows, style)
    if key not in _PLANS:
        offs = []
        if style == "quad":
            xs, sx = _samples(w, 2 * cols)
            ys, sy = _samples(h, 2 * rows)
            for r in range(rows):
                for c in range(cols):
                    for dx, dy in QUADS:
                        offs.extend(y * w + x for y in ys[2 * r + dy] for x in xs[2 * c + dx])
            sub = sx * sy
            per = 4 * sub
        elif style == "braille":
            xs, sx = _samples(w, 2 * cols)
            ys, sy = _samples(h, 4 * rows)
            for r in range(rows):
                for c in range(cols):
                    for dx, dy in BRAILLE_DOTS:
                        offs.extend(y * w + x for y in ys[4 * r + dy] for x in xs[2 * c + dx])
            sub = sx * sy
            per = 8 * sub
        else:
            xs, sx = _samples(w, cols)
            ys, sy = _samples(h, 2 * rows)
            for r in range(rows):
                for c in range(cols):
                    for half in (0, 1):
                        offs.extend(y * w + x for y in ys[2 * r + half] for x in xs[c])
            sub = sx * sy
            per = 2 * sub
        if len(_PLANS) > 32:
            _PLANS.clear()
        _PLANS[key] = (itemgetter(*offs), per, sub)
    return _PLANS[key]


def _dist(a, b):
    return ((a >> 16 & 255) - (b >> 16 & 255)) ** 2 + ((a >> 8 & 255) - (b >> 8 & 255)) ** 2 + ((a & 255) - (b & 255)) ** 2


# MASK8[eight 0/1 bytes, dot order] -> the braille bits
MASK8 = {bytes((m >> k) & 1 for k in range(8)): m for m in range(256)}


class _Ctx:
    """per palette: colours, their channels, and the dot tables by (fg, bg)"""

    def __init__(self, colors):
        self.colors = colors
        self.r = tuple(c >> 16 & 255 for c in colors) + (0,) * (256 - len(colors))
        self.g = tuple(c >> 8 & 255 for c in colors) + (0,) * (256 - len(colors))
        self.b = tuple(c & 255 for c in colors) + (0,) * (256 - len(colors))
        self.inks = {}

    def ink(self, fg, bg):
        """translate table: 1 for indices drawn as dots (fg, and further colours nearer fg than bg; a tie to fg)"""
        t = self.inks.get((fg, bg))
        if t is None:
            cf, cb = self.colors[fg], self.colors[bg]
            t = bytearray(256)
            for v, c in enumerate(self.colors):
                t[v] = 1 if v == fg or (v != bg and _dist(c, cf) <= _dist(c, cb)) else 0
            t = self.inks[(fg, bg)] = bytes(t)
        return t


def _two(chunk):
    """-> (background, foreground) palette indices: the most common and the second most common (equal counts: the
    lower index first); None for a one-colour cell"""
    present = set(chunk)
    if len(present) == 1:
        return None
    if len(present) == 2:
        a, b = present
        na, nb = chunk.count(a), chunk.count(b)
        return (a, b) if na > nb or (na == nb and a < b) else (b, a)
    order = sorted(present, key=lambda v: (-chunk.count(v), v))
    return order[0], order[1]


def _braille_cell(chunk, sub, ctx):
    """the cell's most common colour is the background, the second the dots; pixels of further colours go to the
    nearer of the two (a tie to the dots); a dot is on when any of its samples is dot-coloured"""
    pair = _two(chunk)
    if pair is None:
        c = ctx.colors[chunk[0]]
        return PACK(0x20, c, c)
    bg, fg = pair
    t = chunk.translate(ctx.ink(fg, bg))
    if sub == 1:
        mask = MASK8[t]
    else:
        mask = 0
        for bit in range(8):
            if 1 in t[bit * sub:(bit + 1) * sub]:
                mask |= 1 << bit
    return PACK(0x2800 | mask, ctx.colors[fg], ctx.colors[bg])


def _quad_cell(chunk, sub, ctx):
    """2 x 2 solid blocks in two colours chosen as for braille; a quadrant is foreground when at least half of its
    samples are foreground-coloured. A cell drawn in one colour (one colour present, or no quadrant reaching half) is
    a space on that colour"""
    pair = _two(chunk)
    if pair is None:
        c = ctx.colors[chunk[0]]
        return PACK(0x20, c, c)
    bg, fg = pair
    t = chunk.translate(ctx.ink(fg, bg))
    mask = 0
    for q in range(4):
        if 2 * t.count(1, q * sub, (q + 1) * sub) >= sub:
            mask |= 1 << q
    if mask == 0:
        c = ctx.colors[bg]
        return PACK(0x20, c, c)
    return PACK(QUAD_GLYPHS[mask], ctx.colors[fg], ctx.colors[bg])


def _average(seg, ctx):
    n = len(seg)
    h = n // 2
    return ((sum(map(ctx.r.__getitem__, seg)) + h) // n << 16 | (sum(map(ctx.g.__getitem__, seg)) + h) // n << 8
            | (sum(map(ctx.b.__getitem__, seg)) + h) // n)


def _half_cell(chunk, sub, ctx):
    return PACK(0x2580, _average(chunk[:sub], ctx), _average(chunk[sub:], ctx))


CELLS = {"quad": _quad_cell, "braille": _braille_cell, "half": _half_cell}


# QUANT[levels][v]: channel value v put on a grid of that many levels
QUANT = {n: bytes(round(round(v * (n - 1) / 255) * 255 / (n - 1)) for v in range(256)) for n in (6, 4, 3, 2)}


def _bound_pairs(out, max_pairs):
    """out: list of packed cells. When more than max_pairs (fg, bg) pairs are in use, put colours on coarser and
    coarser grids (6, 4, 3, 2 levels a channel: 2 levels leave 8 colours, 64 pairs) until they fit."""
    uniq = set(out)
    if len({c[4:] for c in uniq}) <= max_pairs:
        return out
    cells = {c: struct.unpack("<III", c) for c in uniq}
    colours = {x for _, fg, bg in cells.values() for x in (fg, bg)}
    for levels, t in QUANT.items():
        q = {c: t[c >> 16 & 255] << 16 | t[c >> 8 & 255] << 8 | t[c & 255] for c in colours}
        if len({(q[fg], q[bg]) for _, fg, bg in cells.values()}) <= max_pairs or levels == 2:
            mapped = {c: PACK(cp, q[fg], q[bg]) for c, (cp, fg, bg) in cells.items()}
            return [mapped[c] for c in out]
    return out


def render_cells(s, cols, rows, style, cache, max_pairs=MAX_PAIRS):
    """The picture as cols x rows Raster cells: cols*rows little-endian u32 triplets (code point, fg 0xRRGGBB, bg),
    row by row. quad: 2 x 2 solid blocks a cell (the quadrant block elements); braille: 2 x 4 dots a cell; half:
    U+2580, foreground the upper half, background the lower, colours averaged over the samples. cache: a dict kept
    between frames (cells by their samples)."""
    getter, per, sub = _plan(s.w, s.h, cols, rows, style)
    canon = bytearray(range(256))                     # indices of one colour become the first such index
    first = {}
    for i, c in enumerate(s.colors):
        canon[i] = first.setdefault(c, i)
    ckey = (style, sub, tuple(s.colors))
    if cache.get("key") != ckey or len(cache.get("memo", ())) > 65536:
        cache.clear()
        cache["key"], cache["memo"], cache["ctx"] = ckey, {}, _Ctx(s.colors)
    memo, ctx = cache["memo"], cache["ctx"]
    cell = CELLS[style]
    samples = bytes(getter(s.idx)).translate(canon)
    out = []
    append = out.append
    get = memo.get
    for i in range(0, len(samples), per):
        chunk = samples[i:i + per]
        v = get(chunk)
        if v is None:
            v = memo[chunk] = cell(chunk, sub, ctx)
        append(v)
    return b"".join(_bound_pairs(out, max_pairs))


# ---------------------------------------------------------------- keys

KEY_LINE = re.compile(r"hatari-event (keydown|keyup|keypress) 0x[0-9a-f]{2}")
MOD_KEYS = (("s", 0x2A), ("c", 0x1D), ("a", 0x38))          # left Shift, Control, Alternate


def key_group(sc, edge):
    return [f"hatari-event key{'down' if edge == 'd' else 'up'} 0x{sc:02x}"]


def tap_group(sc, mods):
    held = [k for m, k in MOD_KEYS if m in mods]
    return ([f"hatari-event keydown 0x{k:02x}" for k in held] + [f"hatari-event keypress 0x{sc:02x}"]
            + [f"hatari-event keyup 0x{k:02x}" for k in reversed(held)])


def _us_keymap():
    m = {"\n": (0x1C, ""), "\r": (0x1C, ""), "\t": (0x0F, ""), "\b": (0x0E, ""), " ": (0x39, ""), "\x1b": (0x01, "")}
    for start, plain, shifted in ((0x02, "1234567890-=", "!@#$%^&*()_+"), (0x10, "qwertyuiop[]", "QWERTYUIOP{}"),
                                  (0x1E, "asdfghjkl;'", 'ASDFGHJKL:"'), (0x2C, "zxcvbnm,./", "ZXCVBNM<>?")):
        for i, (a, b) in enumerate(zip(plain, shifted)):
            m[a], m[b] = (start + i, ""), (start + i, "s")
    m["`"], m["~"], m["\\"], m["|"] = (0x29, ""), (0x29, "s"), (0x2B, ""), (0x2B, "s")
    return m


US_KEYMAP = _us_keymap()


def type_groups(text, keymap):
    """text -> one group of fifo lines a character (a Shift chord where the table says so). keymap: {char: (scancode,
    "" | "s")} as remote.keymap makes it (lists when read back from JSON). Raises ValueError naming the first
    character without a key; nothing is typed then."""
    groups = []
    for ch in text:
        entry = keymap.get(ch)
        if entry is None and ch == "\r":
            entry = keymap.get("\n")
        if entry is None or len(entry) != 2:
            raise ValueError(f"no key for {ch!r} on this keyboard; nothing was typed")
        sc, mods = entry
        if type(sc) is not int or not 0 < sc < 0x80 or mods not in ("", "s"):
            raise ValueError(f"the keyboard table has no usable key for {ch!r}; nothing was typed")
        groups.append(tap_group(sc, mods))
    return groups


# ---------------------------------------------------------------- ROMs, images, the run folder

def rom_info(path):
    """-> (version "1.00", CRC-32 as 8 hex digits)"""
    with open(path, "rb") as f:
        data = f.read()
    if len(data) < 0x20000:
        raise EmuError(NO_START, f"{path} is {len(data)} bytes, too small for a TOS ROM")
    v = int.from_bytes(data[2:4], "big")
    return f"{v >> 8:x}.{v & 0xFF:02x}", f"{zlib.crc32(data) & 0xFFFFFFFF:08x}"


def find_rom(spec, home):
    """--tos 1.00 | 1.04 | PATH -> (path, version, crc)"""
    if spec not in ("1.00", "1.04"):
        if not os.path.isfile(spec):
            raise EmuError(NO_START, f"no TOS ROM at {spec}")
        try:
            return (spec, *rom_info(spec))
        except OSError as e:
            raise EmuError(NO_START, f"cannot read the TOS ROM {spec}: {e.strerror}") from None
    folder = os.path.join(home, "roms")
    try:
        names = sorted(n for n in os.listdir(folder) if n.lower().endswith(".img"))
    except OSError:
        names = []
    found = []
    for n in names:
        p = os.path.join(folder, n)
        try:
            version, crc = rom_info(p)
        except (OSError, EmuError):
            continue
        if version == spec:
            found.append((p, version, crc))
    if not found:
        raise EmuError(NO_START, f"no TOS {spec} ROM in {folder} (looked for *.img whose version word at offset 2 "
                                 f"is {spec}); pass --tos PATH or put the dump there")
    if spec == "1.00":
        found.sort(key=lambda f: f[2] != f"{TOS100_CRC:08x}")
    return found[0]


def check_image(path, what="--image"):
    """-> the mount extension; EmuError 4 for an unknown type, 5 for a missing file"""
    ext = os.path.splitext(path)[1].lower()
    if ext not in IMAGE_EXTS:
        raise EmuError(BAD_ARGS, f"{what} {path}: a disk image must be .st, .msa or a raw .img")
    try:
        st = os.stat(path)
    except OSError as e:
        raise EmuError(NO_START, f"{what} {path}: {e.strerror}") from None
    if not stat.S_ISREG(st.st_mode):
        raise EmuError(NO_START, f"{what} {path} is not a regular file")
    if ext == ".img" and (st.st_size == 0 or st.st_size % 512):
        raise EmuError(BAD_ARGS, f"{what} {path} is {st.st_size} bytes, not whole 512-byte sectors")
    return IMAGE_EXTS[ext]


def keep_aside(path):
    """move an earlier working copy (<run>/a-copy.st) to a name no file has (a-copy-<UTC stamp>[-k].st): never
    overwrites anything -> the new path"""
    folder, name = os.path.split(path)
    stem, ext = os.path.splitext(name)
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    k = 1
    while True:
        new = os.path.join(folder, f"{stem}-{stamp}{'' if k == 1 else f'-{k}'}{ext}")
        try:
            os.link(path, new)                      # fails on an existing name, where a rename would replace it
        except FileExistsError:
            k += 1
            continue
        except OSError:                             # a file system without hard links
            if os.path.lexists(new):
                k += 1
                continue
            os.rename(path, new)
            return new
        os.unlink(path)
        return new


def mount_image(run, drive, path, copy):
    """Copy the image into the run folder: writable a-copy.<ext> for --copy, else read-only a-ro.<ext> (Hatari runs
    with --protect-floppy auto, which write-protects a disk whose file it cannot write). A working copy is never lost:
    the drive's working copy given as the image (--copy) is mounted as it is, and one that a new --copy would replace
    is kept as <drive>-copy-<UTC stamp>.<ext>. The copy is made under a temporary name first, so a failed copy leaves
    the run folder as it was. -> (the mount path, [paths the earlier working copies were kept under])"""
    ext = check_image(path, f"drive {drive.upper()}:")
    working = [os.path.join(run, n) for n in sorted(os.listdir(run)) if re.fullmatch(rf"{drive}-copy\.(st|msa)", n)]
    if copy:
        for w in working:
            if os.path.samefile(path, w):
                _drop_mounts(run, drive, keep=w)
                os.chmod(w, 0o600)
                return w, []
    mount = os.path.join(run, f"{drive}-{'copy' if copy else 'ro'}{ext}")
    tmp = mount + ".tmp"
    try:
        shutil.copyfile(path, tmp)
        os.chmod(tmp, 0o600 if copy else 0o400)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    kept = [keep_aside(w) for w in working] if copy else []
    _drop_mounts(run, drive, keep=tmp)
    os.replace(tmp, mount)
    return mount, kept


def _drop_mounts(run, drive, keep):
    """the drive's read-only and blank mounts (never a working copy)"""
    for n in os.listdir(run):
        p = os.path.join(run, n)
        if n.startswith((f"{drive}-ro.", f"{drive}-blank.")) and p != keep:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(p)


def remove_ro_mounts(run):
    """the read-only copies serve mounted (working copies, *-copy.*, are kept)"""
    with contextlib.suppress(OSError):
        for n in os.listdir(run):
            if re.fullmatch(r"[ab]-(ro|blank)\.(st|msa)(\.tmp)?|[ab]-copy\.(st|msa)\.tmp", n):
                with contextlib.suppress(OSError):
                    os.unlink(os.path.join(run, n))


def blank_floppy():
    """an empty FAT12 720 KB disk (80 tracks, 2 sides, 9 sectors; 5 sectors a FAT as TOS formats it; no boot code).
    TOS waits about 20 s at boot for an empty drive A:; with this disk in A: it does not."""
    img = bytearray(737280)
    img[0:11] = b"\xeb\x34\x90EMU   \x00\x00"
    struct.pack_into("<HBHBHHBHHHH", img, 11, 512, 2, 1, 2, 112, 1440, 0xF9, 5, 9, 2, 0)
    for fat in (0, 1):
        img[512 * (1 + 5 * fat):512 * (1 + 5 * fat) + 3] = b"\xf9\xff\xff"
    return bytes(img)


def prepare_run(run, o):
    """the run folder for options o (boot, acc, a, b, copy): hd/C with REMOTE.ACC and DESKTOP.INF and hd/D/REMOTE
    for the hd boot, private home, the disks mounted -> {"a_mounted", "b_mounted", "a_kept", "b_kept", "a_blank"}.
    hd (C: and D:) is kept from start to start, so what the ST saved there stays: only REMOTE.ACC and DESKTOP.INF
    are written again and the mailbox's files removed. With no disk for A: the hd boot and a cartridge boot get a
    blank read-only one there (a-blank.st), reported as A: empty."""
    os.makedirs(run, mode=0o700, exist_ok=True)
    os.chmod(run, 0o700)
    shutil.rmtree(os.path.join(run, "home"), ignore_errors=True)
    os.makedirs(os.path.join(run, "home"))
    if o["boot"] == "hd":
        c = os.path.join(run, "hd", "C")
        box = os.path.join(run, "hd", "D", "REMOTE")
        os.makedirs(c, exist_ok=True)
        os.makedirs(box, exist_ok=True)
        for n in os.listdir(box):
            p = os.path.join(box, n)
            if os.path.isfile(p) or os.path.islink(p):
                os.unlink(p)
        shutil.copyfile(o["acc"], os.path.join(c, "REMOTE.ACC"))
        shutil.copyfile(o.get("desk") or DESK_INF, os.path.join(c, "DESKTOP.INF"))
    paths = {"a_blank": False}
    for d in ("a", "b"):
        paths[f"{d}_mounted"], paths[f"{d}_kept"] = mount_image(run, d, o[d], o["copy"]) if o.get(d) else (None, [])
    if not o.get("a") and (o["boot"] == "hd" or o.get("cart")):
        blank = os.path.join(run, "a-blank.st")
        with contextlib.suppress(FileNotFoundError):
            os.unlink(blank)
        with open(blank, "wb") as f:
            f.write(blank_floppy())
        os.chmod(blank, 0o400)
        paths["a_mounted"], paths["a_blank"] = blank, True
    return paths


def hatari_argv(binary, o, paths, run):
    argv = [binary, "--machine", "st", "--memsize", str(o["mem"]), "--monitor", "mono" if o["monitor"] == "mono" else "rgb",
            "--tos", o["rom"], "--fast-forward", "off", "--fast-boot", "off", "--sound", "off", "--statusbar", "off",
            "--drive-led", "off", "--confirm-quit", "off", "--alert-level", "fatal",
            "--cmd-fifo", os.path.join(run, "fifo"), "--log-file", os.path.join(run, "hatari.log"),
            "--log-level", "info", "--protect-floppy", "auto"]
    for d in ("a", "b"):
        if paths.get(f"{d}_mounted"):
            argv += [f"--disk-{d}", paths[f"{d}_mounted"]]
    if o["boot"] == "hd":
        argv += ["--harddrive", os.path.join(run, "hd"), "--trace", "gemdos", "--trace-file", os.path.join(run, "trace")]
    if o.get("midi_in"):
        argv += ["--midi-in", o["midi_in"], "--midi-out", o["midi_out"]]
    if o.get("cart"):
        argv += ["--cartridge", os.path.join(run, CART_IMG), "--parse", os.path.join(run, CART_BP)]
    return argv


def find_acc(tools):
    dirs = [tools] if tools else [os.path.join(atari_home(), "tools"), os.path.join(atari_home(), "build", "remote", "tools")]
    for d in dirs:
        p = os.path.join(d, "REMOTE.ACC")
        if os.path.isfile(p):
            return p
    raise EmuError(NO_START, f"REMOTE.ACC is in neither {' nor '.join(dirs)}; the hd boot needs it. Build it with: "
                             f"bash atari/build.sh {dirs[0]} remote (or start with --boot floppy, without the mouse)")


# ---------------------------------------------------------------- arguments

def parse_opts(args, spec):
    """args -> (dict of options, positionals). spec: {"--name": "str" | "int" | "flag"}"""
    o, pos, i = {}, [], 0
    while i < len(args):
        a = args[i]
        if a.startswith("--") and len(a) > 2:
            if a not in spec:
                raise EmuError(BAD_ARGS, f"unknown option {a}")
            if spec[a] == "flag":
                o[a] = True
                i += 1
                continue
            if i + 1 >= len(args):
                raise EmuError(BAD_ARGS, f"{a} needs a value")
            v = args[i + 1]
            if spec[a] == "int":
                if not re.fullmatch(r"-?[0-9]+", v):
                    raise EmuError(BAD_ARGS, f"{a} takes a whole number, not {v!r}")
                v = int(v)
            o[a] = v
            i += 2
        else:
            pos.append(a)
            i += 1
    return o, pos


def _bounded(o, name, lo, hi, default):
    v = o.get(name, default)
    if not lo <= v <= hi:
        raise EmuError(BAD_ARGS, f"{name} takes {lo}..{hi}, not {v}")
    return v


def _style(o, default):
    v = o.get("--style", default)
    if v not in STYLES:
        raise EmuError(BAD_ARGS, f"--style takes quad, braille or half, not {v!r}")
    return v


SERVE_SPEC = {"--image": "str", "--image-b": "str", "--tos": "str", "--monitor": "str", "--mem": "int", "--boot": "str",
              "--copy": "flag", "--fps": "int", "--tools": "str", "--cols": "int", "--rows": "int", "--style": "str",
              "--cart": "str", "--cart-latency": "int", "--cart-mute": "int",
              "--cart-mute-count": "int", "--midi": "str", "--midi-sync": "str", "--desk": "str"}


def _parse_cart(o, r):
    """--cart APP [--cart-latency MS] [--cart-mute N [--cart-mute-count K]] into r (cart, cart_latency, cart_mute: the
    numbers of the commands that get no answer), the boot made A:"""
    cart = o.get("--cart")
    r["cart"], r["cart_latency"], r["cart_mute"] = cart, 0, []
    if cart is None:
        if "--cart-latency" in o or "--cart-mute" in o or "--cart-mute-count" in o:
            raise EmuError(BAD_ARGS, "--cart-latency, --cart-mute and --cart-mute-count act on an emulated cartridge: "
                                     "give --cart devops")
        return
    if cart not in CARTS:
        raise EmuError(BAD_ARGS, f"--cart takes {', '.join(CARTS)} (the cartridge app emulated), not {cart!r}")
    if o.get("--boot", "floppy") != "floppy":
        raise EmuError(BAD_ARGS, "--cart boots from A: like the real ST, so --boot hd is refused with it: Hatari cannot "
                                 "use a cartridge image and its own hard-disk emulation together (leave --boot out or "
                                 "give --boot floppy)")
    r["boot"] = "floppy"
    if r["mem"] != 1:
        raise EmuError(BAD_ARGS, f"--cart runs with 1 MB only, not --mem {r['mem']}: the breakpoint sites of the "
                                 f"cartridge code's RAM copies are known for a 1 MB ST (protocol reference 8.2)")
    r["cart_latency"] = _bounded(o, "--cart-latency", 0, CART_LATENCY_MAX_MS, 0)
    if "--cart-mute" in o:
        if o["--cart-mute"] < 1:
            raise EmuError(BAD_ARGS, f"--cart-mute counts commands from 1, not {o['--cart-mute']}")
        count = _bounded(o, "--cart-mute-count", 1, CART_MUTE_COUNT_MAX, 1)
        r["cart_mute"] = list(range(o["--cart-mute"], o["--cart-mute"] + count))
    elif "--cart-mute-count" in o:
        raise EmuError(BAD_ARGS, "--cart-mute-count says how many commands from --cart-mute's on get no answer: give "
                                 "--cart-mute N with it")


def parse_serve(args):
    o, pos = parse_opts(args, SERVE_SPEC)
    if pos:
        raise EmuError(BAD_ARGS, f"serve takes options only, not {' '.join(pos)}")
    r = {"a": o.get("--image"), "b": o.get("--image-b"), "tos": o.get("--tos", "1.00"), "monitor": o.get("--monitor", "color"),
         "mem": o.get("--mem", 1), "boot": o.get("--boot", "hd"), "copy": bool(o.get("--copy")),
         "fps": _bounded(o, "--fps", 1, 15, 10), "tools": o.get("--tools"), "cols": _bounded(o, "--cols", 20, 256, 80),
         "rows": _bounded(o, "--rows", 8, 128, 30), "style": _style(o, "quad")}
    if r["monitor"] not in ("color", "mono"):
        raise EmuError(BAD_ARGS, f"--monitor takes color or mono, not {r['monitor']!r}")
    if r["mem"] not in (1, 2, 4):
        raise EmuError(BAD_ARGS, f"--mem takes 1, 2 or 4 (MB), not {r['mem']}")
    if r["boot"] not in ("hd", "floppy"):
        raise EmuError(BAD_ARGS, f"--boot takes hd or floppy, not {r['boot']!r}")
    _parse_cart(o, r)
    r["midi"], r["midi_sync"] = o.get("--midi"), o.get("--midi-sync")
    if r["midi"] is None and r["midi_sync"] is not None:
        raise EmuError(BAD_ARGS, "--midi-sync sets what the MIDI peer sends: give --midi vs1680 with it")
    if r["midi"] is not None and r["midi"] not in MIDI_PEERS:
        raise EmuError(BAD_ARGS, f"--midi takes {', '.join(MIDI_PEERS)} (the model on the ST's MIDI ports), not {r['midi']!r}")
    if r["midi"] is not None:
        r["midi_sync"] = r["midi_sync"] or "Clock"
        if r["midi_sync"] not in MIDI_SYNCS:
            raise EmuError(BAD_ARGS, f"--midi-sync takes Clock or MTC, not {r['midi_sync']!r}")
    if r["boot"] == "floppy" and not r["a"] and not r["cart"]:
        raise EmuError(BAD_ARGS, "--boot floppy boots from the disk in A:, so it needs --image")
    r["desk"] = o.get("--desk")
    if r["desk"] is not None:
        if r["boot"] != "hd" or r["cart"]:
            raise EmuError(BAD_ARGS, "--desk puts a DESKTOP.INF on C:, which only the hd boot has")
        r["desk"] = os.path.abspath(r["desk"])
    for d in ("a", "b"):
        if r[d]:
            ext = os.path.splitext(r[d])[1].lower()
            if ext not in IMAGE_EXTS:
                raise EmuError(BAD_ARGS, f"{r[d]}: a disk image must be .st, .msa or a raw .img")
            r[d] = os.path.abspath(r[d])
    return r


def resolve(r):
    """the files serve needs; EmuError 5 when one is missing"""
    for d in ("a", "b"):
        if r[d]:
            check_image(r[d], "--image" if d == "a" else "--image-b")
    if r.get("desk"):
        try:
            with open(r["desk"], "rb") as f:
                head = f.read(4096)
        except OSError as e:
            raise EmuError(NO_START, f"--desk {r['desk']}: {e.strerror}") from None
        if b"#" not in head[:16]:
            raise EmuError(NO_START, f"--desk {r['desk']}: not a DESKTOP.INF (it starts with no # line)")
    rom, version, crc = find_rom(r["tos"], atari_home())
    r.update(rom=os.path.abspath(rom), tos=version, rom_crc=crc)
    r["acc"] = find_acc(r["tools"]) if r["boot"] == "hd" else None
    if r.get("midi"):
        r["peer"] = os.path.join(HERE, "vstudio.py")
        if not os.path.isfile(r["peer"]):
            raise EmuError(NO_START, f"--midi {r['midi']} needs {r['peer']} beside emu.py")
    if r.get("cart"):
        path = os.path.join(atari_home(), "cart", f"{r['cart']}.rom")
        try:
            r["cart_rom"] = cartemu.load_rom(path)
            r["font"] = cartemu.tos_font(r["rom"])
        except cartemu.CartError as e:
            hint = (f" (install the cartridge image with: cartemu.py rom --from FILE)" if "cart_rom" not in r else "")
            raise EmuError(NO_START, f"{e}{hint}") from None
        r["card"] = os.path.join(atari_home(), "emu", "card")
    binary = hatari_bin()
    if not (os.path.isfile(binary) and os.access(binary, os.X_OK)):
        raise EmuError(NO_START, f"cannot run hatari ({binary}): install Hatari, or set ATARI_HATARI")
    r["hatari"] = binary
    return r


# ---------------------------------------------------------------- serve

PR_SET_PDEATHSIG = 1


def _prctl_pdeathsig(sig):
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        return libc.prctl(PR_SET_PDEATHSIG, int(sig), 0, 0, 0) == 0
    except (OSError, AttributeError):
        return False


def _child_setup(parent):
    """runs in the Hatari child before exec: die with serve, even when serve is SIGKILLed"""
    def setup():
        _prctl_pdeathsig(signal.SIGKILL)
        if os.getppid() != parent:
            os._exit(1)
    return setup


def _cmdline(pid):
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            return [x.decode("utf-8", "replace") for x in f.read().split(b"\0") if x]
    except OSError:
        return []


def _alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


def ours(pid, fifo):
    """a live process whose command line is Hatari (or a stand-in named so) with our command fifo"""
    argv = _cmdline(pid)
    named = any("hatari" in os.path.basename(a).lower() for a in argv[:2])
    return named and any(a == "--cmd-fifo" and b == fifo for a, b in zip(argv, argv[1:]))


def end_process(pid, grace=2.0):
    with contextlib.suppress(ProcessLookupError):
        os.kill(pid, signal.SIGTERM)
    end = time.monotonic() + grace
    while time.monotonic() < end and _alive(pid):
        time.sleep(0.05)
    if _alive(pid):
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, signal.SIGKILL)
        end = time.monotonic() + 2
        while time.monotonic() < end and _alive(pid):
            time.sleep(0.05)


def publish(path, data):
    """write next to path, then rename: a reader sees the old file or the new one, never part of one"""
    tmp = os.path.join(os.path.dirname(path), "." + os.path.basename(path) + ".tmp")
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)


def write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f)
    os.replace(tmp, path)


SHOT_LINE = re.compile(r"^Screen dump to '(.*)' (succeeded|failed)")
HZ_LINE = re.compile(r"^0*4ba:\s+([0-9a-f]{8})", re.I)
QUIET_OUT = re.compile(r"^(> screenshot |Screen dump to |> m l |0*4ba:)", re.I)
# what Hatari 2.6.1 prints for each cartridge breakpoint hit and each answer file it runs
CART_OUT = re.compile(r"^(> (r|parse |w [lwb] |loadbin |savebin )|  [DA][04] [0-9A-F]{8} |USP  |SR=[0-9A-F]{4} |"
                      r"Prefetch |[0-9a-f]{8} [0-9a-f]{4} |Next PC: |Changed (back to|to input file dir) '|"
                      r"Reading debugger commands from '|\d+\. CPU breakpoint condition\(s\) matched |\tpc & \$ffffff = |"
                      r"  (Wrote|Read) 0x[0-9a-f]+ bytes\.|- '(a4|d6 & \$ffff)' -> )")


class Client:
    def __init__(self, conn):
        self.conn, self.buf, self.done = conn, b"", False


class Serve:
    def __init__(self, o, lock):
        self.o, self.lock = o, lock
        self.run = run_dir()
        self.frames = frames_dir()
        self.neo = os.path.join(self.frames, "frame.neo")      # Hatari rewrites it 10 times a second: memory, not disk
        self.fifo = os.path.join(self.run, "fifo")
        self.trace = os.path.join(self.run, "trace")
        self.sock_path = os.path.join(self.run, "ctl.sock")
        self.log_path = os.path.join(self.run, "hatari.log")
        self.sel = selectors.DefaultSelector()
        self.hatari = None
        self.stop_reason = None
        self.stop_exit = OK
        self.stdout_ok = True
        self.cols, self.rows, self.style = o["cols"], o["rows"], o["style"]
        self.interval = 1.0 / o["fps"]
        self.n = 0
        self.inflight = None              # monotonic time of the screenshot request in flight
        self.asked = None                 # when the unanswered request was last (re)sent
        self.outq = []                    # lines for the next fifo write (one write every FIFO_GAP_S at most)
        self.write_after = 0.0            # no fifo write before this (FIFO_GAP_S after the last, 10 ms after a miss)
        self.resent = 0
        self.next_shot = 0.0
        self.last_key = None              # what the last published frame showed (resolution, palette, screen)
        self.last_neo = None
        self.last_screen = None
        self.running_sent = False
        self.render_cache = {}
        self.render_s = {}                # resolution -> recent decode + render seconds (moving average)
        self.rez_cap = {}                 # resolution -> fps cap when rendering cannot keep the 50 ms budget
        self.sent_times = []
        self.out_buf = b""
        self.trace_tail = b""
        self.acc_seen = None
        self.keyq = []                    # [lines, request]
        self.next_key = 0.0
        self.hz = []                      # (wall, ticks) samples of $4BA
        self.next_hz = 0.0
        self.speed = None
        self.speed_run = [0.0, 0.0]       # emulated seconds, wall seconds over good intervals
        self.last_status = None
        self.last_status_t = None
        self.log_pos = 0
        self.log_waits = []               # [regex, deadline, on_found, on_timeout]
        self.drives = {"a": None, "b": None}
        self.spawned = None
        self.wake_r = self.wake_w = None
        self.out_file = None
        self.ppid = os.getppid()
        self.blank = None
        self.kept = []                    # where earlier working copies were kept at this start
        self.peer = self.peer_log = self.midi = None   # the MIDI peer (--midi): its process, its log, what it reported
        self.cart = self.link = None      # the emulated cartridge (cartemu.Cartridge) and its Hatari side (cartlink.Link)
        self.cartq = []                   # [(due, fifo line)]: answers, sent first in a fifo write once due
        self.cart_n = 0                   # commands seen, the muted ones included
        self.cart_log = None
        self.cart_img = None              # cart.img, open for writing: kept in step with every cartridge write
        self.runner_waits = []            # [(client, request, ticket)]: runner requests waiting for the ST's frame
        # the cartridge's HTTP interface (cartapi) runs on its own threads: this lock is held around every use of the
        # cartridge and of its link, here and there, and never across a wait or a transfer
        self.cart_lock = threading.Lock()
        self.api = self.api_port = None

    # ---- lifecycle

    def main(self):
        reason, code = "stop", OK
        try:
            self.cleanup_stale()
            paths = prepare_run(self.run, self.o)
            for d in ("a", "b"):
                if self.o[d]:
                    self.drives[d] = {"file": self.o[d], "mounted": paths[f"{d}_mounted"], "copy": self.o["copy"]}
            self.kept = paths["a_kept"] + paths["b_kept"]
            self.blank = paths["a_mounted"] if paths["a_blank"] else None
            if self.o.get("cart"):
                self.start_cart()
            self.open_channels()
            if self.cart:
                self.start_api()
            if self.o.get("midi"):
                self.start_peer()
            self.say("emu", state="starting", **self.public_options())
            self.spawn(paths)
            self.write_state()
            self.loop()
            reason, code = self.stop_reason, self.stop_exit
        except EmuError as e:
            self.say("error", error=str(e))
            reason, code = str(e), e.code
        except Exception as e:                      # reported, then the same teardown as every other end
            self.say("error", error=f"serve failed: {type(e).__name__}: {e}")
            reason, code = f"serve failed: {type(e).__name__}", REFUSED
        finally:
            hcode = self.teardown()
        self.say("emu", state="stopped", reason=reason, code=hcode)
        return code

    def say(self, ev, **fields):
        if not self.stdout_ok:
            return
        try:
            emit(ev, **fields)
        except (BrokenPipeError, OSError, ValueError):
            self.stdout_ok = False
            sys.stdout = open(os.devnull, "w")      # nothing more to say, and no flush error at exit
            self.end("stdout closed", OK)

    def end(self, reason, code):
        if self.stop_reason is None:
            self.stop_reason, self.stop_exit = reason, code

    def public_options(self):
        o = self.o
        return {**({"midi": o["midi"], "midi_sync": o["midi_sync"]} if o.get("midi") else {}),
                **({"desk": o["desk"]} if o.get("desk") else {}),"tos": o["tos"], "rom": o["rom"], "monitor": o["monitor"], "mem": o["mem"], "boot": o["boot"],
                "a": o["a"], "b": o["b"], "copy": o["copy"], "fps": o["fps"], "cols": self.cols, "rows": self.rows,
                "style": self.style, "run": self.run, "frames": self.frames, "tools": os.path.dirname(o["acc"]) if o["acc"] else None}

    def cleanup_stale(self):
        """a run folder no serve holds: end a Hatari a dead serve left (by state.json, only when its command line is
        Hatari with our fifo), then remove what serve makes"""
        try:
            with open(os.path.join(self.run, "state.json")) as f:
                st = json.load(f)
            pid = int(st.get("pid") or 0)
        except (OSError, ValueError, TypeError, AttributeError):
            pid = 0
        if pid > 0 and _alive(pid) and ours(pid, self.fifo):
            end_process(pid)
        for n in ("state.json", "ctl.sock", "fifo", "trace", "frame.neo", "remote-state.json", "remote-state.json.lock"):
            with contextlib.suppress(FileNotFoundError, IsADirectoryError):
                os.unlink(os.path.join(self.run, n))
        remove_ro_mounts(self.run)
        remove_frames_dir(self.frames)

    def open_channels(self):
        os.makedirs(os.path.dirname(self.frames) or ".", exist_ok=True)
        make_frames_dir(self.frames)
        self.wake_r, self.wake_w = os.pipe()
        os.set_blocking(self.wake_r, False)
        os.set_blocking(self.wake_w, False)
        signal.set_wakeup_fd(self.wake_w)
        for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            signal.signal(sig, self.on_signal)
        self.sel.register(self.wake_r, selectors.EVENT_READ, self.on_wake)
        old = os.umask(0o177)
        try:
            self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.listener.bind(self.sock_path)
        finally:
            os.umask(old)
        os.chmod(self.sock_path, 0o600)
        self.listener.listen(8)
        self.listener.setblocking(False)
        self.sel.register(self.listener, selectors.EVENT_READ, self.on_accept)
        if self.o["boot"] == "hd":
            os.mkfifo(self.trace, 0o600)
            self.trace_r = os.open(self.trace, os.O_RDONLY | os.O_NONBLOCK)
            self.trace_keep = os.open(self.trace, os.O_WRONLY | os.O_NONBLOCK)     # never EOF before Hatari opens it
            self.sel.register(self.trace_r, selectors.EVENT_READ, self.on_trace)
        with contextlib.suppress(FileNotFoundError):
            os.unlink(self.fifo)
        with contextlib.suppress(FileNotFoundError):
            os.unlink(self.log_path)
        self.out_file = open(os.path.join(self.run, "hatari.out"), "ab")

    def start_peer(self):
        """the MIDI peer on two fifos in <run>/vs1680: started first (it holds both fifo ends Hatari opens, so neither
        open blocks), up once it prints its ready line"""
        d = os.path.join(self.run, PEER_DIR)
        shutil.rmtree(d, ignore_errors=True)
        os.makedirs(d, mode=0o700)
        from_st, to_st = os.path.join(d, "from-st"), os.path.join(d, "to-st")
        for path in (from_st, to_st):
            os.mkfifo(path, 0o600)
        self.peer_log = open(os.path.join(d, "peer.log"), "ab")
        argv = [sys.executable, "-I", self.o["peer"], "peer", "--dir", d, "--sync", self.o["midi_sync"]]
        try:
            self.peer = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=self.peer_log,
                                         preexec_fn=_child_setup(os.getpid()))
        except OSError as e:
            raise EmuError(NO_START, f"cannot start the MIDI peer ({argv[2]}): {e.strerror}") from None
        line = b""
        until = time.monotonic() + PEER_READY_S
        fd = self.peer.stdout.fileno()
        while b"\n" not in line and time.monotonic() < until and self.peer.poll() is None:
            ready, _w, _x = select_read(fd, until - time.monotonic())
            if ready:
                chunk = os.read(fd, 4096)
                if not chunk:
                    break
                line += chunk
        ev = {}
        with contextlib.suppress(ValueError):
            ev = json.loads(line.split(b"\n", 1)[0] or b"{}")
        if ev.get("ev") != "vs_peer" or ev.get("state") != "ready":
            why = ev.get("error") or self.peer_tail() or "it printed no ready line"
            self.end_peer()
            raise EmuError(NO_START, f"the VS-1680 model did not start: {why}")
        self.peer.stdout.close()
        self.o["midi_in"], self.o["midi_out"] = to_st, from_st
        self.midi = {"peer": self.o["midi"], "dir": d, "pid": self.peer.pid, "sync": self.o["midi_sync"],
                     "device": ev.get("device"), "model": ev.get("model")}

    def peer_tail(self):
        """the last line the peer wrote to its log, or ''"""
        try:
            with open(os.path.join(self.midi_dir(), "peer.log"), "rb") as f:
                lines = f.read()[-400:].decode("utf-8", "replace").strip().splitlines()
        except OSError:
            return ""
        return lines[-1] if lines else ""

    def midi_dir(self):
        return os.path.join(self.run, PEER_DIR)

    def midi_info(self):
        """the MIDI peer for the events: where it writes and whether it still runs"""
        if not self.midi:
            return None
        code = self.peer.poll() if self.peer else None
        return {**self.midi, "alive": self.peer is not None and code is None, **({"exit": code} if code is not None else {})}

    def end_peer(self):
        p = self.peer
        if p is not None:
            if p.poll() is None:
                p.terminate()
                with contextlib.suppress(subprocess.TimeoutExpired):
                    p.wait(3)
            if p.poll() is None:
                p.kill()
                p.wait()
            with contextlib.suppress(Exception):
                if p.stdout and not p.stdout.closed:
                    p.stdout.close()
        if self.peer_log:
            self.peer_log.close()
            self.peer_log = None

    def spawn(self, paths):
        argv = hatari_argv(self.o["hatari"], self.o, paths, self.run)
        env = dict(os.environ, HOME=os.path.join(self.run, "home"), SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
        try:
            self.hatari = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                           stderr=subprocess.STDOUT, env=env, cwd=self.run,
                                           preexec_fn=_child_setup(os.getpid()))
        except OSError as e:
            raise EmuError(NO_START, f"cannot start {argv[0]}: {e.strerror}") from None
        self.spawned = time.monotonic()
        os.set_blocking(self.hatari.stdout.fileno(), False)
        self.sel.register(self.hatari.stdout, selectors.EVENT_READ, self.on_hatari_out)

    def write_state(self):
        st = {"serve_pid": os.getpid(), "pid": self.hatari.pid, "fifo": self.fifo, "run": self.run, "frames": self.frames,
              "tos": self.o["tos"], "rom": self.o["rom"], "rom_crc": self.o["rom_crc"], "monitor": self.o["monitor"],
              "mem": self.o["mem"], "boot": self.o["boot"], "copy": self.o["copy"], "fps": self.o["fps"]}
        for d in ("a", "b"):
            st[d], st[f"{d}_mounted"], st[f"{d}_copy"] = self.drive_file(d), self.drive_mount(d), self.drive_copy(d)
        st["a_blank"] = self.drives["a"] is None and self.blank is not None
        write_json(os.path.join(self.run, "state.json"), st)

    def teardown(self):
        """the HTTP interface closed, Hatari gone (quit, then SIGTERM, then SIGKILL), files serve made removed;
        -> Hatari's exit status"""
        code = None
        if self.api is not None:
            self.api.shutdown()
            self.api.server_close()
        h = self.hatari
        if h is not None:
            try:
                if h.poll() is None:
                    time.sleep(max(0.0, min(FIFO_GAP_S, self.write_after - time.monotonic())))
                    self.fifo_write("hatari-shortcut quit")
                    with contextlib.suppress(subprocess.TimeoutExpired):
                        h.wait(3)
                if h.poll() is None:
                    h.terminate()
                    with contextlib.suppress(subprocess.TimeoutExpired):
                        h.wait(2)
                if h.poll() is None:
                    h.kill()
                    h.wait()
            finally:
                code = h.returncode
                with contextlib.suppress(Exception):
                    self.drain_hatari_out()
        for k in list(self.sel.get_map().values()):
            with contextlib.suppress(Exception):
                self.sel.unregister(k.fileobj)
            if isinstance(k.fileobj, socket.socket):
                k.fileobj.close()
        for fd in (getattr(self, "trace_r", None), getattr(self, "trace_keep", None), self.wake_r, self.wake_w):
            if fd is not None:
                with contextlib.suppress(OSError):
                    os.close(fd)
        with contextlib.suppress(ValueError):
            signal.set_wakeup_fd(-1)
        for n in ("ctl.sock", "state.json", "fifo", "trace", "frame.neo"):
            with contextlib.suppress(FileNotFoundError):
                os.unlink(os.path.join(self.run, n))
        self.end_peer()
        remove_ro_mounts(self.run)
        remove_frames_dir(self.frames)
        if self.out_file:
            self.out_file.close()
        if self.cart_log:
            self.cart_log.close()
        if self.cart_img:
            self.cart_img.close()
        return code

    # ---- the emulated cartridge

    def start_cart(self):
        """the cartridge image and the breakpoint script Hatari starts with; answer files of an earlier run removed"""
        o = self.o
        os.makedirs(o["card"], exist_ok=True)
        rom, info = o["cart_rom"]
        for n in os.listdir(self.run):
            if n.startswith("cart-ans-") or n == CART_LOG + ".1":
                os.unlink(os.path.join(self.run, n))
        self.cart = cartemu.Cartridge(rom, info, o["card"], mem_kb=1024, font=o["font"])
        publish(os.path.join(self.run, CART_IMG), self.cart.image())
        self.cart_img = open(os.path.join(self.run, CART_IMG), "r+b", buffering=0)
        self.link = cartlink.Link(info, self.run)
        publish(os.path.join(self.run, CART_BP), cartlink.debugger_script(info, self.run).encode())
        self.cart_log = open(os.path.join(self.run, CART_LOG), "w", buffering=1)

    def start_api(self):
        """the cartridge's HTTP interface (cartapi.serve) on 127.0.0.1, a free port; each runner request it posts
        wakes the loop, so the writes it leaves for the ST go out at once"""
        self.api, self.api_port = cartapi.serve(self.cart, self.cart_lock, notify=self.wake)

    def wake(self):
        """called from the HTTP interface's threads: one byte on the wake pipe ends the loop's select"""
        try:
            os.write(self.wake_w, b"\0")
        except BlockingIOError:
            pass                          # the pipe is full: the loop has a wake-up waiting already

    def cart_info(self):
        o = self.o
        with self.cart_lock:
            mode = self.cart.mode
        return {"app": o["cart"], "version": o["cart_rom"][1].version, "mode": mode, "card": o["card"],
                "latency_ms": o["cart_latency"], "muted": list(o["cart_mute"]), "commands": self.cart_n,
                "not_emulated": list(self.cart.not_emulated),
                "api": f"127.0.0.1:{self.api_port}" if self.api_port else None}

    def cart_send(self, line, due):
        self.cartq.append((due, line))

    def on_cart_line(self, line):
        """One line of Hatari's output through the link. A complete command is logged and answered after
        --cart-latency, unless it is the one --cart-mute withholds (then the cartridge never sees it, as a frame the RP
        dropped) or a retry of the command the cartridge last took from that code copy (Cartridge.repeat: logged with
        the number of the first, not counted, not answered again). A write frame's line also carries its first 32
        bytes in hex ("buf"). A dump the link cannot pair, a command the cartridge cannot take and a host error on the
        way are reported and serve goes on (the ST then retries or times out, as with a frame the RP dropped). The
        cartridge's writes a waiting runner handler made on this frame (the next adv/load chunk) are queued right
        after the answer (cart_poll), so they leave with it."""
        with self.cart_lock:
            self.cart_line(line)

    def cart_line(self, line):
        try:
            c = self.link.feed(line)
            if c is None:
                return
            dup = self.cart.repeat(c)
            if not dup:
                self.cart_n += 1
            muted = not dup and self.cart_n in self.o["cart_mute"]
            entry = {"n": self.cart_n, "t": round(time.time(), 3), "site": c.site, "cmd": f"0x{c.cmd:04x}",
                     "write": c.write, "size": c.size, "token": f"0x{c.token:08x}",
                     "d3": f"0x{c.regs.get('d3', 0):08x}", "d4": f"0x{c.regs.get('d4', 0):08x}",
                     "d5": f"0x{c.regs.get('d5', 0):08x}", "muted": muted, "dup": dup, "mode": self.cart.mode}
            if c.write and c.buffer is not None:
                entry["buf"] = bytes(c.buffer[:32]).hex()
            self.cart_log_line(entry)
            if muted or dup:
                return
            now = time.monotonic()
            self.cart_answer(self.cart.command(c), now + self.o["cart_latency"] / 1000.0)
            self.cart_poll(now)
        except (cartemu.CartError, OSError) as e:
            self.say("cart", state="error", error=f"{type(e).__name__}: {e}" if isinstance(e, OSError) else str(e))
        finally:
            if self.link.take_hold():
                self.cart_release(time.monotonic())

    def cart_release(self, now):
        """Release the ST held at the wait loop it just reached (cartlink: the hold), handing it every cartridge write
        due by now, in the order made (so the answer to the command that loop waits on, unless a --cart-latency
        delays it, and any redraw queued before it), none of which then goes through the fifo. A release Hatari does
        not take, or one the host fails (an OSError, such as a hold fifo that is gone), is reported; those writes stay
        queued for the fifo."""
        n = 0
        while n < len(self.cartq) and self.cartq[n][0] <= now:
            n += 1
        lines = [line[len("hatari-debug "):] for _, line in self.cartq[:n]]
        try:
            self.link.release(lines)
        except (cartemu.CartError, OSError) as e:
            why = f"{type(e).__name__}: {e}" if isinstance(e, OSError) else str(e)
            self.say("cart", state="error", error=f"{why}; {n} answer(s) go through the command fifo instead")
            return
        del self.cartq[:n]

    def cart_log_line(self, entry):
        """one JSON line into cart.log; once the file has reached CART_LOG_MAX bytes it becomes cart.log.1 (an older
        cart.log.1 is dropped) and a new cart.log starts: the two together never hold much more than twice the cap"""
        self.cart_log.write(json.dumps(entry) + "\n")
        if self.cart_log.tell() >= CART_LOG_MAX:
            path = os.path.join(self.run, CART_LOG)
            self.cart_log.close()
            os.replace(path, path + ".1")
            self.cart_log = open(path, "w", buffering=1)

    def cart_poll(self, now):
        writes = self.cart.poll(now)
        if writes:
            self.cart_answer(writes, now)

    def op_runner(self, c, req):
        """Lead ruling 24: one runner request to the cartridge (Cartridge.runner_post), answered with what the
        cartridge's HTTP interface would answer; its writes for the ST go out at once (cart_poll). A request answered
        only once the ST's frame is in waits in runner_waits (runner_replies)."""
        if not self.cart:
            raise EmuError(REFUSED, "no emulated cartridge: the runner needs serve --cart devops")
        request, args = req.get("request"), req.get("args", {})
        if not isinstance(request, str) or not isinstance(args, dict) or "request" in args:
            raise EmuError(BAD_ARGS, "runner takes a request name and an object of its arguments")
        args = dict(args)
        if "data" in req:
            try:
                args["data"] = base64.b64decode(req["data"], validate=True)
            except (TypeError, ValueError) as e:
                raise EmuError(BAD_ARGS, f"runner data is not base64: {e}") from None
        with self.cart_lock:
            res = self.cart.runner_post(request, **args)
            self.cart_poll(time.monotonic())
        if res.get("pending"):
            self.runner_waits.append((c, request, res["ticket"]))
        else:
            self.reply(c, {"ok": True, "request": request, **res})

    def runner_replies(self):
        """the answers that came for runner_waits, taken under the lock and sent after it"""
        done = []
        with self.cart_lock:
            for item in list(self.runner_waits):
                c, request, ticket = item
                res = self.cart.runner_result(ticket)
                if res is not None:
                    self.runner_waits.remove(item)
                    done.append((c, request, res))
        for c, request, res in done:
            self.reply(c, {"ok": True, "request": request, **res})

    def cart_answer(self, writes, due):
        """writes into cart.img at once (Hatari reloads that file on a cold reset, and the RP keeps what it wrote
        across any ST reset) and into the ST's memory through the fifo once due, after every earlier answer"""
        for addr, data in writes:
            if not cartemu.CART_BASE <= addr <= cartemu.CART_BASE + cartemu.IMAGE_SIZE - len(data):
                raise cartemu.CartError(f"a cartridge write at ${addr:X} ({len(data)} bytes) lies outside its window")
            self.cart_img.seek(addr - cartemu.CART_BASE)
            self.cart_img.write(data)
        line = self.link.answer(writes)
        self.cart_send(line, due)
        self.prune_answers(line)

    def prune_answers(self, line):
        m = re.search(r"cart-ans-(\d+)\.ini$", line)
        old = int(m.group(1)) - ANSWERS_KEPT if m else 0
        if old < 1:
            return
        for n in os.listdir(self.run):
            if n == f"cart-ans-{old}.ini" or (n.startswith(f"cart-ans-{old}-") and n.endswith(".bin")):
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(os.path.join(self.run, n))

    # ---- the loop

    def loop(self):
        while self.stop_reason is None:
            now = time.monotonic()
            self.tick(now)
            if self.stop_reason is not None:
                break
            timeout = 0.1
            if self.keyq:
                timeout = min(timeout, max(0.0, self.next_key - now, self.write_after - now))
            if self.outq:
                timeout = min(timeout, max(0.0, self.write_after - now))
            if self.cartq:
                timeout = min(timeout, max(0.0, self.write_after - now, self.cartq[0][0] - now))
            if self.inflight is None:
                timeout = min(timeout, max(0.0, self.next_shot - now))
            for key, _ in self.sel.select(timeout):
                key.data()
                if self.stop_reason is not None:
                    break
            if self.stop_reason is None and self.hatari.poll() is not None:
                self.drain_hatari_out()
                why = "hatari exited"
                if not self.running_sent:
                    self.say("error", error=f"Hatari exited during start (status {self.hatari.returncode}): "
                                            f"{self.log_tail()}")
                self.end(why, REFUSED if self.running_sent else NO_START)
            self.check_stdout()
            if self.stop_reason is None and os.getppid() != self.ppid:
                self.end("parent exited", OK)

    def tick(self, now):
        if self.inflight is not None:
            # before the first picture only FIRST_FRAME_S from the spawn applies (below); the request is sent again
            if self.running_sent and now - self.inflight > ANSWER_TIMEOUT_S:
                self.say("error", error=f"Hatari stopped answering screenshot requests for {ANSWER_TIMEOUT_S:g} s")
                self.end(f"hatari stopped answering for {ANSWER_TIMEOUT_S:g} s", REFUSED if self.running_sent else NO_START)
                return
            if now - self.asked > RESEND_S:
                self.send(f"hatari-debug screenshot {self.neo}")
                self.asked = now          # still one request in flight: the first is taken as lost
                self.resent += 1
        elif now >= self.next_shot:
            self.send(f"hatari-debug screenshot {self.neo}")
            self.inflight = self.asked = now
            self.next_shot = now + self.frame_interval()
        if not self.running_sent and now - self.spawned > FIRST_FRAME_S:
            self.say("error", error=f"Hatari did not answer a screenshot request within {FIRST_FRAME_S:g} s of its "
                                    f"start: {self.log_tail()}")
            self.end("hatari never answered", NO_START)
            return
        if self.running_sent and now >= self.next_hz:
            self.send("hatari-debug m l $4ba 1")
            self.next_hz = now + STATUS_EVERY_S
        if self.cart:
            with self.cart_lock:
                self.cart_poll(now)
            self.runner_replies()
        self.flush(now)
        if self.log_waits:
            self.check_log(now)
        if self.running_sent:
            self.maybe_status(now)

    def frame_interval(self):
        rez = self.last_screen.rez if self.last_screen else None
        cap = self.rez_cap.get(rez)
        return max(self.interval, 1.0 / cap) if cap else self.interval

    def check_stdout(self):
        if not self.stdout_ok:
            return
        try:
            p = select_poll()
            p.register(1, 0)
            for _, ev in p.poll(0):
                if ev & (POLLERR | POLLHUP):
                    self.stdout_ok = False
                    self.end("stdout closed", OK)
        except (OSError, ValueError):
            pass

    def on_signal(self, signum, frame):
        self.end("signal", OK)

    def on_wake(self):
        with contextlib.suppress(OSError):
            os.read(self.wake_r, 512)

    # ---- the fifo

    def fifo_write(self, data):
        """one open, one write, one close (a held-open fifo makes Hatari complain); False when Hatari is not
        reading yet or the pipe is full"""
        if isinstance(data, str):
            data = data + "\n"
        try:
            fd = os.open(self.fifo, os.O_WRONLY | os.O_NONBLOCK)
        except OSError:
            return False
        try:
            n = os.write(fd, data.encode())
            return n == len(data.encode())
        except OSError:
            return False
        finally:
            os.close(fd)

    def send(self, line, then=None):
        """a line for the next fifo write; then() runs once it is written"""
        self.outq.append((line, then))

    def flush(self, now):
        """The one writer of the fifo: at most one write every FIFO_GAP_S, holding the cartridge's due answers first
        (in the order they were made), then the next key group (if one is due) and every queued line. A write Hatari
        did not take is tried again whole."""
        if now < self.write_after:
            return
        ncart = 0
        while ncart < len(self.cartq) and self.cartq[ncart][0] <= now:
            ncart += 1
        group = self.keyq[0] if self.keyq and now >= self.next_key else None
        lines = [line for _, line in self.cartq[:ncart]] + (group[0] if group else []) + [line for line, _ in self.outq]
        if not lines:
            return
        if not self.fifo_write("\n".join(lines)):          # fifo_write ends it with the one newline
            self.write_after = now + 0.01
            return
        self.write_after = now + FIFO_GAP_S
        del self.cartq[:ncart]
        done, self.outq = self.outq, []
        for _, then in done:
            if then:
                then()
        if group:
            self.keyq.pop(0)
            self.next_key = now + KEY_PACE_S
            req = group[1]
            req["left"] -= 1
            if req["left"] == 0:
                self.reply(req["client"], {"ok": True, "sent": req["n"]})

    # ---- Hatari's output

    def on_hatari_out(self):
        try:
            data = os.read(self.hatari.stdout.fileno(), 65536)
        except BlockingIOError:
            return
        except OSError:
            data = b""
        if not data:
            self.sel.unregister(self.hatari.stdout)
            return
        self.take_output(data)

    def drain_hatari_out(self):
        while True:
            try:
                data = os.read(self.hatari.stdout.fileno(), 65536)
            except (BlockingIOError, OSError, ValueError):
                return
            if not data:
                return
            self.take_output(data)

    def take_output(self, data):
        self.out_buf += data
        *lines, self.out_buf = self.out_buf.split(b"\n")
        keep = []
        for raw in lines:
            line = raw.decode("latin-1").rstrip("\r")
            if self.link is not None:
                self.on_cart_line(line)
                if CART_OUT.match(line):              # the breakpoints' dumps and the answers' echo: cart.log has them
                    continue
            m = SHOT_LINE.match(line)
            if m and m.group(1) == self.neo:
                self.inflight = None
                if m.group(2) == "succeeded":
                    self.take_frame()
                continue
            m = HZ_LINE.match(line)
            if m:
                self.take_hz(int(m.group(1), 16))
                continue
            if not QUIET_OUT.match(line):
                keep.append(raw + b"\n")
        if keep and self.out_file:
            self.out_file.write(b"".join(keep))
            self.out_file.flush()

    def take_frame(self, force=False):
        if not force:
            try:
                with open(self.neo, "rb") as f:
                    data = f.read()
            except OSError:
                return
            if len(data) != NEO_SIZE:
                return
            self.last_neo = data
        data = self.last_neo
        if data is None:
            return
        key = data[2:36] + data[128:]
        if key == self.last_key and not force:
            return
        t0 = time.perf_counter()
        try:
            s = decode_neo(data)
        except ValueError:
            return
        rgb = screen_rgb(s)
        cells = render_cells(s, self.cols, self.rows, self.style, self.render_cache)
        took = time.perf_counter() - t0
        avg = self.render_s.get(s.rez)
        self.render_s[s.rez] = took if avg is None else 0.8 * avg + 0.2 * took
        if self.render_s[s.rez] > RENDER_BUDGET_S:
            self.rez_cap[s.rez] = max(1, min(self.o["fps"], int(0.5 / self.render_s[s.rez])))
        else:
            self.rez_cap.pop(s.rez, None)
        if not self.running_sent:
            self.running_sent = True
            self.say("emu", state="running", pid=self.hatari.pid, tos=self.o["tos"], rom=self.o["rom"],
                     rom_crc=self.o["rom_crc"], monitor=self.o["monitor"], mem=self.o["mem"], boot=self.o["boot"],
                     a=self.drive_file("a"), b=self.drive_file("b"), copy=self.o["copy"], run=self.run,
                     frames=self.frames, fps=self.o["fps"], a_mounted=self.drive_mount("a"),
                     b_mounted=self.drive_mount("b"), a_blank=self.blank is not None, a_copy=self.drive_copy("a"),
                     b_copy=self.drive_copy("b"), **({"kept": self.kept} if self.kept else {}),
                     **({"cart": self.cart_info()} if self.cart else {}),
                     **({"midi": self.midi_info()} if self.midi else {}))
        rgb_path = os.path.join(self.frames, f"screen-{s.w}x{s.h}.rgb")
        cells_path = os.path.join(self.frames, f"cells-{self.cols}x{self.rows}-{self.style}.bin")
        publish(rgb_path, rgb)
        publish(cells_path, cells)
        self.prune_frames({os.path.basename(rgb_path), os.path.basename(cells_path), os.path.basename(self.neo)})
        self.last_key, self.last_screen = key, s
        self.n += 1
        now = time.monotonic()
        self.sent_times.append(now)
        self.say("frame", n=self.n, w=s.w, h=s.h, rez=s.rez, rgb=rgb_path, cols=self.cols, rows=self.rows,
                 style=self.style, cells=cells_path)

    def prune_frames(self, keep):
        """pictures of other sizes, once nothing can still be reading them (5 s)"""
        now = time.time()
        with contextlib.suppress(OSError):
            for n in os.listdir(self.frames):
                if n not in keep and not n.startswith("."):
                    p = os.path.join(self.frames, n)
                    with contextlib.suppress(OSError):
                        if now - os.stat(p).st_mtime > 5:
                            os.unlink(p)

    def take_hz(self, ticks):
        now = time.monotonic()
        if self.hz:
            t0, z0 = self.hz[-1]
            if ticks >= z0 and now > t0:
                emulated = (ticks - z0) / 200.0
                self.speed = emulated / (now - t0)
                self.speed_run[0] += emulated
                self.speed_run[1] += now - t0
        self.hz = [(now, ticks)]

    def on_trace(self):
        try:
            data = os.read(self.trace_r, 65536)
        except (BlockingIOError, OSError):
            return
        chunk = self.trace_tail + data
        if b"D:\\REMOTE\\CMD.TXT" in chunk:
            self.acc_seen = time.monotonic()
        self.trace_tail = chunk[-32:]

    def log_tail(self):
        try:
            with open(self.log_path, "rb") as f:
                return " | ".join(f.read().decode("latin-1").strip().splitlines()[-3:])
        except OSError:
            return "no Hatari log"

    def check_log(self, now):
        try:
            with open(self.log_path, "rb") as f:
                f.seek(self.log_pos)
                new = f.read()
        except OSError:
            new = b""
        self.log_pos += len(new)
        text = new.decode("latin-1")
        for w in list(self.log_waits):
            regex, deadline, found, late = w
            m = regex.search(text)
            if m:
                self.log_waits.remove(w)
                found(m)
            elif now > deadline:
                self.log_waits.remove(w)
                late()

    def log_size(self):
        try:
            return os.path.getsize(self.log_path)
        except OSError:
            return 0

    # ---- status

    def accessory(self, now=None):
        if self.o["boot"] != "hd":
            return "off"
        now = time.monotonic() if now is None else now
        return "answering" if self.acc_seen is not None and now - self.acc_seen < ACC_FRESH_S else "silent"

    def fps_now(self, now):
        self.sent_times = [t for t in self.sent_times if now - t <= STATUS_EVERY_S]
        return round(len(self.sent_times) / STATUS_EVERY_S, 1)

    def maybe_status(self, now):
        if self.last_status_t is not None and now - self.last_status_t < STATUS_EVERY_S:
            return
        fps = self.fps_now(now)
        speed = round(self.speed, 2) if self.speed is not None else None
        vals = {"fps": fps, "accessory": self.accessory(now), "a": self.drive_file("a"), "b": self.drive_file("b"),
                "a_copy": self.drive_copy("a"), "b_copy": self.drive_copy("b")}
        if self.cart:
            vals["cart"] = self.cart_info()
        if self.midi:
            vals["midi"] = self.midi_info()
        cap = self.rez_cap.get(self.last_screen.rez) if self.last_screen else None
        if cap:
            vals["fps_cap"] = cap
        last = self.last_status
        changed = last is None or any(last.get(k) != v for k, v in vals.items()) or set(last) - set(vals) - {"speed"}
        if speed is not None and (last is None or last.get("speed") is None or abs(speed - last["speed"]) >= 0.05):
            changed = True
        if not changed:
            return
        fields = dict(vals)
        if speed is not None:
            fields["speed"] = speed
        if cap:
            fields["why"] = (f"decoding and drawing one picture takes {self.render_s[self.last_screen.rez] * 1000:.0f} ms "
                             f"for this screen and cell grid, so at most {cap} pictures a second")
        self.last_status, self.last_status_t = fields, now
        self.say("emu", state="status", **fields)

    def drive_file(self, d):
        return self.drives[d]["file"] if self.drives[d] else None

    def drive_copy(self, d):
        """True: a writable working copy, False: write-protected, None: no disk"""
        return bool(self.drives[d]["copy"]) if self.drives[d] else None

    def drive_mount(self, d):
        if d == "a" and self.drives[d] is None:
            return self.blank
        return self.drives[d]["mounted"] if self.drives[d] else None

    def status_dict(self):
        now = time.monotonic()
        d = {"running": True, "state": "running" if self.running_sent else "starting", "serve_pid": os.getpid(),
             "pid": self.hatari.pid if self.hatari else None, "tos": self.o["tos"], "rom": self.o["rom"],
             "rom_crc": self.o["rom_crc"], "monitor": self.o["monitor"], "mem": self.o["mem"], "boot": self.o["boot"],
             "copy": self.o["copy"], "run": self.run, "frames": self.frames, "accessory": self.accessory(now),
             "fps": self.fps_now(now), "fps_max": self.o["fps"], "n": self.n, "cols": self.cols, "rows": self.rows,
             "style": self.style}
        for k in ("a", "b"):
            d[k], d[f"{k}_mounted"], d[f"{k}_copy"] = self.drive_file(k), self.drive_mount(k), self.drive_copy(k)
        d["a_blank"] = self.drives["a"] is None and self.blank is not None
        if self.last_screen:
            d.update(w=self.last_screen.w, h=self.last_screen.h, rez=self.last_screen.rez)
        if self.speed is not None:
            d["speed"] = round(self.speed, 3)
        if self.speed_run[1] > 0:
            d["speed_run"] = round(self.speed_run[0] / self.speed_run[1], 4)
            d["speed_run_s"] = round(self.speed_run[1], 3)
            d["speed_run_emulated_s"] = round(self.speed_run[0], 3)
        if self.rez_cap:
            d["fps_cap"] = {str(k): v for k, v in self.rez_cap.items()}
        d["render_ms"] = {str(k): round(v * 1000, 1) for k, v in self.render_s.items()}
        d["resent"] = self.resent
        if self.cart:
            d["cart"] = self.cart_info()
        if self.midi:
            d["midi"] = self.midi_info()
        return d

    # ---- the control socket

    def on_accept(self):
        while True:
            try:
                conn, _ = self.listener.accept()
            except (BlockingIOError, InterruptedError):
                return
            conn.setblocking(False)
            c = Client(conn)
            self.sel.register(conn, selectors.EVENT_READ, lambda c=c: self.on_client(c))

    def on_client(self, c):
        try:
            data = c.conn.recv(65536)
        except (BlockingIOError, InterruptedError):
            return
        except OSError:
            data = b""
        if not data:
            self.drop(c)
            return
        c.buf += data
        if len(c.buf) > 1 << 20:
            self.drop(c)
            return
        if b"\n" not in c.buf:
            return
        line = c.buf.split(b"\n", 1)[0]
        with contextlib.suppress(KeyError, ValueError):
            self.sel.unregister(c.conn)
        try:
            req = json.loads(line)
            if not isinstance(req, dict):
                raise ValueError("not an object")
        except ValueError as e:
            self.reply(c, {"ok": False, "error": f"bad request: {e}"})
            return
        try:
            self.handle(c, req)
        except EmuError as e:
            self.reply(c, {"ok": False, "error": str(e), "code": e.code})

    def drop(self, c):
        with contextlib.suppress(KeyError, ValueError):
            self.sel.unregister(c.conn)
        c.conn.close()
        c.done = True

    def reply(self, c, obj):
        if c.done:
            return
        c.done = True
        try:
            c.conn.setblocking(True)
            c.conn.settimeout(2)
            c.conn.sendall((json.dumps(obj) + "\n").encode())
        except OSError:
            pass
        finally:
            c.conn.close()

    def handle(self, c, req):
        op = req.get("op")
        if op == "status":
            self.reply(c, {"ok": True, **self.status_dict()})
        elif op == "keys":
            groups = req.get("groups")
            if not isinstance(groups, list) or not groups or not all(
                    isinstance(g, list) and g and all(isinstance(x, str) and KEY_LINE.fullmatch(x) for x in g) for g in groups):
                raise EmuError(BAD_ARGS, "keys takes groups of 'hatari-event keydown|keyup|keypress 0xNN' lines")
            if self.keyq:
                # another request's keys are still going out: say so now and send none of these, rather than send
                # them late behind a client that has given up waiting
                ahead = len(self.keyq)
                raise EmuError(REFUSED, f"busy typing: {ahead} key presses from another request are still being sent "
                                        f"(about {ahead * KEY_PACE_S:.1f} s more); nothing was sent, try again then")
            r = {"client": c, "left": len(groups), "n": len(groups)}
            self.keyq.extend((g, r) for g in groups)
        elif op == "shot":
            if self.last_neo is None:
                raise EmuError(REFUSED, "no picture yet: the emulator is still starting")
            s = self.last_screen or decode_neo(self.last_neo)
            self.reply(c, {"ok": True, "neo": base64.b64encode(self.last_neo).decode(), "w": s.w, "h": s.h, "rez": s.rez})
        elif op == "view":
            cols, rows, style = req.get("cols", self.cols), req.get("rows", self.rows), req.get("style", self.style)
            if not (isinstance(cols, int) and 20 <= cols <= 256 and isinstance(rows, int) and 8 <= rows <= 128
                    and style in STYLES):
                raise EmuError(BAD_ARGS, "view takes cols 20..256, rows 8..128, style quad, braille or half")
            self.cols, self.rows, self.style = cols, rows, style
            if self.last_neo is not None and self.running_sent:
                self.take_frame(force=True)
            self.reply(c, {"ok": True, "cols": cols, "rows": rows, "style": style})
        elif op == "reset":
            line = "hatari-shortcut coldreset" if req.get("cold") else "hatari-shortcut warmreset"
            cold = bool(req.get("cold"))
            self.send(line, lambda: self.reply(c, {"ok": True, "cold": cold}))
        elif op == "insert":
            self.op_insert(c, req)
        elif op == "eject":
            self.op_eject(c, req)
        elif op == "runner":
            self.op_runner(c, req)
        elif op == "stop":
            self.reply(c, {"ok": True})
            self.end("stop", OK)
        else:
            raise EmuError(BAD_ARGS, f"unknown op {op!r}")

    def drive_arg(self, req):
        d = req.get("drive", "a")
        if d not in ("a", "b"):
            raise EmuError(BAD_ARGS, "drive takes a or b")
        return d

    def op_eject(self, c, req, then=None):
        d = self.drive_arg(req)
        if self.drives[d] is None:
            if then:
                return then()
            raise EmuError(REFUSED, f"drive {d.upper()}: is empty")
        old = self.drives[d]
        pos = self.log_size()
        self.send(f"hatari-option --disk-{d} none")
        self.log_pos = min(self.log_pos, pos) if self.log_waits else pos

        def found(m):
            self.drives[d] = None
            self.write_state()
            if then:
                then()
            else:
                self.reply(c, {"ok": True, "drive": d, "file": old["file"], "mounted": old["mounted"]})

        def late():
            self.reply(c, {"ok": False, "error": f"Hatari did not report drive {d.upper()}: empty within 3 s"})
        self.log_waits.append([re.compile(rf"Floppy {d.upper()}: has been removed"), time.monotonic() + 3, found, late])

    def op_insert(self, c, req):
        d = self.drive_arg(req)
        path = req.get("path")
        if not isinstance(path, str) or not os.path.isabs(path):
            raise EmuError(BAD_ARGS, "insert takes an absolute path")
        copy = bool(req.get("copy"))
        try:
            check_image(path, "insert")
        except EmuError as e:
            raise EmuError(BAD_ARGS, str(e)) from None

        def insert():
            try:
                mount, kept = mount_image(self.run, d, path, copy)
            except (OSError, EmuError) as e:
                self.reply(c, {"ok": False, "error": f"cannot copy {path} into the run folder: {e}"})
                return
            pos = self.log_size()
            self.send(f"hatari-option --disk-{d} {mount}")
            self.log_pos = min(self.log_pos, pos) if self.log_waits else pos

            def found(m):
                self.drives[d] = {"file": path, "mounted": mount, "copy": copy}
                if d == "a":
                    self.blank = None
                self.write_state()
                self.reply(c, {"ok": True, "drive": d, "file": path, "mounted": mount, "copy": copy, "kept": kept})

            def late():
                moved = f"; the earlier working copy was kept as {', '.join(kept)}" if kept else ""
                self.reply(c, {"ok": False, "error": f"Hatari did not report the disk in {d.upper()}: within 3 s "
                                                     f"({self.log_tail()}){moved}"})
            self.log_waits.append([re.compile(rf"Inserted disk '{re.escape(mount)}' to drive {d.upper()}:"),
                                   time.monotonic() + 3, found, late])
        # a disk already there is ejected first, so Hatari writes back (or drops) the old one before its file is replaced
        self.op_eject(c, {"drive": d}, then=insert)


def select_poll():
    import select
    return select.poll()


POLLERR, POLLHUP = 0x008, 0x010


def serve(args):
    o = parse_serve(args)
    run = run_dir()
    os.makedirs(run, mode=0o700, exist_ok=True)
    lock = open(os.path.join(run, "lock"), "a+")
    try:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            other = None
            with contextlib.suppress(OSError, ValueError):
                with open(os.path.join(run, "state.json")) as f:
                    other = json.load(f).get("serve_pid")
            emit("error", error=f"an emulator is already running (serve pid {other}, run folder {run}): "
                                f"stop it first (emu.py stop)")
            return NOT_RUNNING
        resolve(o)
        return Serve(o, lock).main()
    finally:
        lock.close()


# ---------------------------------------------------------------- the short verbs

class NotRunning(Exception):
    pass


def request(op, timeout=10.0, **fields):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        try:
            s.connect(os.path.join(run_dir(), "ctl.sock"))
        except (FileNotFoundError, ConnectionRefusedError):
            raise NotRunning() from None
        s.sendall((json.dumps({"op": op, **fields}) + "\n").encode())
        buf = b""
        while b"\n" not in buf:
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
    except socket.timeout:
        raise EmuError(REFUSED, f"the emulator did not answer {op} within {timeout:g} s") from None
    finally:
        s.close()
    if not buf.strip():
        raise EmuError(REFUSED, f"the emulator closed the connection without answering {op}")
    res = json.loads(buf.split(b"\n", 1)[0])
    if not res.get("ok"):
        raise EmuError(res.get("code", REFUSED), res.get("error", f"{op} failed"))
    return res


def lock_free():
    try:
        with open(os.path.join(run_dir(), "lock"), "a+") as f:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return False
            fcntl.flock(f, fcntl.LOCK_UN)
            return True
    except FileNotFoundError:
        return True


def scancode(s):
    if not re.fullmatch(r"[0-9a-fA-F]{1,2}", s or "") or not 0 < int(s, 16) < 0x80:
        raise EmuError(BAD_ARGS, f"a scancode is one or two hex digits, 01..7F, not {s!r}")
    return int(s, 16)


def send_keys(groups):
    res = request("keys", timeout=10 + len(groups) * KEY_PACE_S * 1.5, groups=groups)
    return res["sent"]


def machine_keymap(st):
    """the machine's own KEYTBL layout (remote's cached table, else a hello now) when REMOTE.ACC answers; else None"""
    if st.get("boot") != "hd" or st.get("accessory") != "answering":
        return None
    state = os.path.join(run_dir(), "remote-state.json")
    cached = remote._read_state(state).get("keymap")
    if isinstance(cached, dict) and cached:
        return cached
    r = remote.Remote(remote.Transport(remote.LocalCard(os.path.join(run_dir(), "hd", "D"))), state)
    try:
        res = r.status(MOUSE_TIMEOUT_S)
    except card.CardError:
        return None
    if not res.get("ok"):
        return None
    cached = remote._read_state(state).get("keymap")
    return cached if isinstance(cached, dict) and cached else None


def verb_type(rest):
    if len(rest) != 1 or not rest[0]:
        raise EmuError(BAD_ARGS, "usage: emu.py type TEXT")
    st = request("status")
    table = machine_keymap(st)
    try:
        groups = type_groups(rest[0], table or US_KEYMAP)
    except ValueError as e:
        raise EmuError(BAD_ARGS, str(e)) from None
    emit("emu_key", ok=True, sent=send_keys(groups), layout="machine" if table else "us")
    return OK


def verb_mouse(verb, rest):
    try:
        cmd = remote.mouse_command(verb, rest)
    except ValueError as e:
        raise EmuError(BAD_ARGS, str(e)) from None
    st = request("status")
    if st.get("boot") != "hd":
        raise EmuError(REFUSED, "the mouse verbs need REMOTE.ACC, which only the hd boot loads; this emulator booted "
                                "from the floppy in A: (--boot floppy). Keys still work: emu.py key / tap / type")
    if st.get("accessory") != "answering":
        raise EmuError(REFUSED, "REMOTE.ACC is not answering (accessory silent): TOS may still be starting, the boot "
                                "may have failed, or a program that is not GEM is running. Keys still work: "
                                "emu.py key / tap / type")
    r = remote.Remote(remote.Transport(remote.LocalCard(os.path.join(run_dir(), "hd", "D"))),
                      os.path.join(run_dir(), "remote-state.json"))
    try:
        res = r.send([cmd], MOUSE_TIMEOUT_S)
    except card.CardError as e:
        raise EmuError(REFUSED, f"the mailbox refused the batch: {e}") from None
    emit("emu_mouse", verb=verb, ok=bool(res.get("ok")), x=res.get("x"), y=res.get("y"), rez=res.get("rez"),
         error=res.get("error"))
    return OK if res.get("ok") else REFUSED


def verb_shot(rest):
    o, pos = parse_opts(rest, {"--out": "str"})
    if pos:
        raise EmuError(BAD_ARGS, "usage: emu.py shot [--out PNG]")
    res = request("shot")
    data = base64.b64decode(res["neo"])
    png = stprobe.degas_to_png(data[2:36] + data[128:], native=True)
    out = o.get("--out")
    if out is None:
        stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        out = os.path.join(shots_dir(), f"shot-{stamp}.png")
        k = 2
        while os.path.exists(out):
            out = os.path.join(shots_dir(), f"shot-{stamp}-{k}.png")
            k += 1
    out = os.path.abspath(out)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    publish(out, png)
    emit("emu_shot", ok=True, png=out, w=res["w"], h=res["h"], rez=res["rez"])
    return OK


def verb_status():
    try:
        st = request("status", timeout=5)
    except NotRunning:
        if lock_free():
            emit("emu_status", running=False)
            return OK
        st = {"answering": False}
        with contextlib.suppress(OSError, ValueError):
            with open(os.path.join(run_dir(), "state.json")) as f:
                st.update(json.load(f))
        emit("emu_status", running=True, **st)
        return OK
    st.pop("ok", None)
    emit("emu_status", **st)
    return OK


def verb_stop():
    request("stop")
    end = time.monotonic() + 10
    while time.monotonic() < end:
        if lock_free():
            emit("emu_stop", ok=True)
            return OK
        time.sleep(0.05)
    raise EmuError(REFUSED, "the emulator did not end within 10 s")


VERBS = ("serve", "status", "stop", "key", "tap", "type", "move", "click", "dclick", "drag", "shot", "insert", "eject",
         "reset", "view", "runner")
RUNNER_TIMEOUT_S = 20.0         # the client's wait: the longest wait of a runner request is load's 10 s


def runner_fields(rest):
    """runner REQUEST [KEY=VALUE ...] [--data FILE] -> (request, {key: value}, the file's bytes in base64 or None)"""
    usage = "usage: emu.py runner REQUEST [KEY=VALUE ...] [--data FILE]"
    if not rest or rest[0].startswith("-") or "=" in rest[0]:
        raise EmuError(BAD_ARGS, usage)
    fields, data, i = {}, None, 1
    while i < len(rest):
        if rest[i] == "--data":
            if i + 1 >= len(rest):
                raise EmuError(BAD_ARGS, usage)
            try:
                with open(rest[i + 1], "rb") as f:
                    data = base64.b64encode(f.read()).decode()
            except OSError as e:
                raise EmuError(BAD_ARGS, f"--data {rest[i + 1]}: {e.strerror or e}") from None
            i += 2
            continue
        k, eq, v = rest[i].partition("=")
        if not eq or not k:
            raise EmuError(BAD_ARGS, f"{usage} ({rest[i]!r} is not KEY=VALUE)")
        fields[k] = v
        i += 1
    return rest[0], fields, data


def run_verb(verb, rest):
    if verb == "serve":
        return serve(rest)
    if verb == "status":
        if rest:
            raise EmuError(BAD_ARGS, "status takes no arguments")
        return verb_status()
    if verb == "stop":
        if rest:
            raise EmuError(BAD_ARGS, "stop takes no arguments")
        return verb_stop()
    if verb == "key":
        if len(rest) != 2 or rest[1] not in ("d", "u"):
            raise EmuError(BAD_ARGS, "usage: emu.py key SC d|u")
        emit("emu_key", ok=True, sent=send_keys([key_group(scancode(rest[0]), rest[1])]))
        return OK
    if verb == "tap":
        o, pos = parse_opts(rest, {"--mods": "str"})
        mods = o.get("--mods", "")
        if len(pos) != 1 or not re.fullmatch(r"[sca]*", mods):
            raise EmuError(BAD_ARGS, "usage: emu.py tap SC [--mods sca] (s Shift, c Control, a Alternate)")
        emit("emu_key", ok=True, sent=send_keys([tap_group(scancode(pos[0]), mods)]))
        return OK
    if verb == "type":
        return verb_type(rest)
    if verb in ("move", "click", "dclick", "drag"):
        return verb_mouse(verb, rest)
    if verb == "shot":
        return verb_shot(rest)
    if verb == "insert":
        o, pos = parse_opts(rest, {"--drive": "str", "--copy": "flag"})
        d = o.get("--drive", "a")
        if len(pos) != 1 or d not in ("a", "b"):
            raise EmuError(BAD_ARGS, "usage: emu.py insert PATH [--drive a|b] [--copy]")
        path = os.path.abspath(pos[0])
        try:
            check_image(path, "insert")
        except EmuError as e:
            raise EmuError(BAD_ARGS, str(e)) from None
        res = request("insert", timeout=15, drive=d, path=path, copy=bool(o.get("--copy")))
        emit("emu_insert", ok=True, drive=d, file=res["file"], mounted=res["mounted"], copy=res["copy"],
             kept=res.get("kept", []))
        return OK
    if verb == "eject":
        o, pos = parse_opts(rest, {"--drive": "str"})
        d = o.get("--drive", "a")
        if pos or d not in ("a", "b"):
            raise EmuError(BAD_ARGS, "usage: emu.py eject [--drive a|b]")
        res = request("eject", timeout=10, drive=d)
        emit("emu_eject", ok=True, drive=d, file=res["file"])
        return OK
    if verb == "reset":
        o, pos = parse_opts(rest, {"--cold": "flag"})
        if pos:
            raise EmuError(BAD_ARGS, "usage: emu.py reset [--cold]")
        res = request("reset", cold=bool(o.get("--cold")))
        emit("emu_reset", ok=True, cold=res["cold"])
        return OK
    if verb == "view":
        o, pos = parse_opts(rest, {"--cols": "int", "--rows": "int", "--style": "str"})
        if pos:
            raise EmuError(BAD_ARGS, "usage: emu.py view [--cols C] [--rows R] [--style quad|braille|half]")
        fields = {}
        if "--cols" in o:
            fields["cols"] = _bounded(o, "--cols", 20, 256, 80)
        if "--rows" in o:
            fields["rows"] = _bounded(o, "--rows", 8, 128, 30)
        if "--style" in o:
            fields["style"] = _style(o, "quad")
        res = request("view", **fields)
        emit("emu_view", ok=True, cols=res["cols"], rows=res["rows"], style=res["style"])
        return OK
    if verb == "runner":
        name, fields, data = runner_fields(rest)
        res = request("runner", timeout=RUNNER_TIMEOUT_S, request=name, args=fields,
                      **({"data": data} if data is not None else {}))
        ok = res["status"] < 400
        emit("emu_runner", ok=ok, request=name, status=res["status"], body=res["body"], headers=res["headers"])
        return OK if ok else REFUSED
    raise EmuError(BAD_ARGS, f"unknown verb {verb}")


def main(argv):
    args = list(argv[1:])
    if not args or args[0] not in VERBS:
        print(__doc__, file=sys.stderr)
        if args:
            emit("error", error=f"unknown verb {args[0]!r}: one of {', '.join(VERBS)}")
        return BAD_ARGS
    try:
        return run_verb(args[0], args[1:])
    except NotRunning:
        emit("error", error=NOT_RUNNING_WORDS)
        return NOT_RUNNING
    except EmuError as e:
        emit("error", error=str(e))
        return e.code


if __name__ == "__main__":
    sys.exit(main(sys.argv))
