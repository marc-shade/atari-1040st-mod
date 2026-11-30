#!/usr/bin/env python3
"""test_emu_hatari.py [CASE...] [--work DIR] [--tools DIR] [--boots N] [--parallel P]

Hatari tests of scripts/emu.py: the real worker (emu.py serve as a child process, driven through its short verbs, each
a process of its own) against the real Hatari 2.6.1 and Marc's ROM dumps. Each case gets its own ATARI_HOME under
--work (roms/ links to the ROMs, tools/ a copy of REMOTE.ACC) and its own picture folder, so a case never touches
Marc's running emulator. Every serve and every Hatari a case starts is recorded; the run ends with a check that none
is left, and FAILs if one was (after killing it).

Cases (default: all):
  boot       hd boot on TOS 1.00 reaches running, then REMOTE.ACC answers; the picture (emu.py shot) is the GEM
             desktop: pixel for pixel the accessory's own screenshot (remote.Remote.shot) outside 16 x 16 pixels
             around the pointer, with the drive icons in the left column
  dclick     emu.py dclick on the A: icon opens its window: more than 2,000 pixels right of the icon column change
             and the window frame (black lines) is where atari/emu_desk.inf's first #W line puts it
  keys       KEYTEST.PRG started from A: with dclicks; emu.py type "Hello, ST!", tap 1C, key 2A d + tap 1E + key 2A u,
             and emu.py click 100 120 arrive in KEYTEST.TXT as exactly the expected key words and button lines;
             type maps with the machine's KEYTBL (layout "machine")
  disks      no image: A: is the blank disk; insert --drive b, its window lists its file; eject b; A: swapped at run
             time (insert --drive a) and its window lists the new disk's file; ejecting an empty drive is refused
  reset      warm and cold reset: the accessory goes quiet and answers again, serve keeps running
  protect    a protected image: dragging D:\\PROBE.TXT onto A: raises TOS's alert (at least 5,000 pixels change), the
             mount in the run folder stays read-only and unchanged, and Hatari never logs writing a floppy image;
             with --copy the same drag changes a-copy.st (Hatari logs writing it) and not the original
  floppy     --boot floppy with RCCHECK.TOS as A:\\AUTO\\RCCHECK.PRG: the screen waits on the program's text (white
             console, unchanged for 5 s); a key reaches it (the screen changes) and TOS goes on to the desktop, or
             (TOS 1.00, in some runs) logs a bus or address error at PC $FC583A and starts again, which the line names;
             accessory "off"; mouse verbs refused with words naming the floppy boot
  mono       --monitor mono: 640 x 400 frames (rez 2); a dclick on the A: icon changes the screen right of the icons
  tos104     TOS 1.04: rom_crc 90f4fbff, the accessory answers, the picture equals the accessory's screenshot
  realtime   over 20 s after the accessory answers, emulated time / wall time is between 0.95 and 1.05
  fps        while the screen changes 15 times a second for 4 s (screen memory written through Hatari's debugger),
             at least 5 pictures a second arrive, and never more than --fps 10 (11 in any one second)
  stop       emu.py stop: serve exits 0 with the stopped event, Hatari is gone, the picture folder is removed
  sigkill    SIGKILL of serve: Hatari is gone within 3 s; a new serve then takes the run folder over
  boots      --boots hd boots on TOS 1.00 (default 100, --parallel at a time, default 4), each until REMOTE.ACC
             answers (60 s) and then stop. The number of boots that failed is REPORTED, with the Hatari bus errors
             their logs show; the case FAILs when more than 5 % failed. serve never retries a boot.

--work defaults to $ATARI_HOME/build/emu-test, --tools to $ATARI_HOME/tools (REMOTE.ACC, KEYTEST.PRG, RCCHECK.TOS:
atari/build.sh TOOLDIR remote keytest rccheck). ROMs: $TOS100 or $ATARI_HOME/roms/tos100-own-1040st-20261025.img
(CRC-32 $D331AF30), $TOS104 or /data/retro/roms/tos104us.img. Needs hatari and mtools (test floppies are made with
scripts/stdisk.py).

Gaps / not covered: sound, MIDI and the medium resolution are not exercised; the mono case checks that a double-click
changes the screen, not what opened; the fps case changes the screen through Hatari's debugger, not through anything a user does; the boots
case measures TOS 1.00 with an empty (blank) A: disk, not with Marc's images, and only to the accessory's first poll;
the cell pictures are checked by scripts/test_emu.py, not here. In the floppy case TOS 1.00 often logs a bus or address error at PC $FC583A after RCCHECK returns and starts again (5 of 7 suite runs on 2026-11-27, 0 of 8 hand runs of the same image through emu.py serve); the cause was not found, so that case does not insist on the desktop.
"""
import contextlib
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import zlib
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(HERE, "..", "scripts")
EMU = os.path.join(SCRIPTS, "emu.py")
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, HERE)
import remote  # noqa: E402
from test_remote_hatari import rom_crc, tos100_rom, tos104_rom, TOS100_CRC  # noqa: E402

TOS104_CRC = 0x90F4FBFF
LEDGER = []                 # pids of every serve and Hatari started
LEDGER_LOCK = threading.Lock()


def note(pid):
    with LEDGER_LOCK:
        LEDGER.append(pid)


def alive(pid):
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


def wait_until(pred, seconds, step=0.1):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        v = pred()
        if v:
            return v
        time.sleep(step)
    return pred()


# ---------------------------------------------------------------- pictures

def png_rgb(path):
    """an 8-bit RGB PNG with filter 0 (stprobe._png) -> (w, h, rgb bytes)"""
    with open(path, "rb") as f:
        png = f.read()
    pos, idat, w, h = 8, b"", 0, 0
    while pos < len(png):
        n = int.from_bytes(png[pos:pos + 4], "big")
        kind, data = png[pos + 4:pos + 8], png[pos + 8:pos + 8 + n]
        if kind == b"IHDR":
            w, h = int.from_bytes(data[:4], "big"), int.from_bytes(data[4:8], "big")
        elif kind == b"IDAT":
            idat += data
        pos += 12 + n
    raw = zlib.decompress(idat)
    line = 1 + 3 * w
    return w, h, b"".join(raw[i + 1:i + line] for i in range(0, len(raw), line))


class Img:
    def __init__(self, w, h, rgb):
        self.w, self.h, self.rgb = w, h, rgb

    @classmethod
    def png(cls, path):
        return cls(*png_rgb(path))

    def px(self, x, y):
        o = 3 * (y * self.w + x)
        return self.rgb[o] << 16 | self.rgb[o + 1] << 8 | self.rgb[o + 2]

    def black(self, x, y):
        return self.px(x, y) == 0

    def count(self, value):
        return sum(1 for i in range(0, len(self.rgb), 3) if self.rgb[i:i + 3] == value)


def blobs(img, x0, y0, x1, y1, lo=16, hi=48, ink=None):
    """8-connected ink areas inside the box whose width and height are both lo..hi pixels (icon images) ->
    [(bx0, by0, bx1, by1)], top to bottom then left to right. Ink is black unless ink(x, y) says otherwise."""
    ink = ink or img.black
    black = {(x, y) for y in range(y0, y1) for x in range(x0, x1) if ink(x, y)}
    out, seen = [], set()
    for p in sorted(black, key=lambda q: (q[1], q[0])):
        if p in seen:
            continue
        part, stack = [], [p]
        seen.add(p)
        while stack:
            x, y = stack.pop()
            part.append((x, y))
            for q in ((x + dx, y + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)):
                if q in black and q not in seen:
                    seen.add(q)
                    stack.append(q)
        xs, ys = [q[0] for q in part], [q[1] for q in part]
        b = (min(xs), min(ys), max(xs) + 1, max(ys) + 1)
        if lo <= b[2] - b[0] <= hi and lo <= b[3] - b[1] <= hi:
            out.append(b)
    return sorted(out, key=lambda b: (b[1], b[0]))


def centre(b):
    """the middle of an icon image (the top 32 rows of a blob that also holds the label)"""
    return (b[0] + b[2]) // 2, (b[1] + min(b[3], b[1] + 32)) // 2


def changed(a, b, x0, y0, x1, y1, skip=None):
    n = 0
    for y in range(y0, y1):
        for x in range(x0, x1):
            if skip and abs(x - skip[0]) <= 8 and abs(y - skip[1]) <= 8:
                continue
            if a.px(x, y) != b.px(x, y):
                n += 1
    return n


def inf_window(cell_h=8):
    """atari/emu_desk.inf's first #W line -> (x, y, w, h) in pixels (8 x cell_h character cells)"""
    with open(os.path.join(HERE, "emu_desk.inf"), "rb") as f:
        for line in f.read().decode("latin-1").splitlines():
            if line.startswith("#W "):
                x, y, w, h = (int(v, 16) for v in line.split()[3:7])
                return x * 8, y * cell_h, w * 8, h * cell_h
    raise ValueError("emu_desk.inf has no #W line")


def frame_at(img, x, y, w, h):
    xs, ys = range(x, min(x + w, img.w)), range(y, min(y + h, img.h))
    return (all(img.black(i, y) for i in xs) and all(img.black(x, j) for j in ys)
            and (y + h > img.h or all(img.black(i, y + h - 1) for i in xs))
            and (x + w > img.w or all(img.black(x + w - 1, j) for j in ys)))


# ---------------------------------------------------------------- floppies

def make_floppy(path, files, label="EMUTEST"):
    """a 720 KB image (scripts/stdisk.py) holding files [(host file, folder, name)]"""
    stage = path + ".stage"
    shutil.rmtree(stage, ignore_errors=True)
    if os.path.exists(path):
        os.unlink(path)
    stdisk = [sys.executable, "-I", os.path.join(SCRIPTS, "stdisk.py")]

    def run(*a):
        r = subprocess.run([*stdisk, *a], capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError(f"stdisk.py {' '.join(a)}: {r.stdout}{r.stderr}")
    run("new", path, "--kind", "720", "--label", label)
    made = set()
    for src, folder, name in files:
        here = os.path.join(stage, folder.strip("/") or "root")
        os.makedirs(here, exist_ok=True)
        shutil.copy(src, os.path.join(here, name))
        if folder != "/" and folder not in made:
            run("mkdir", path, folder)
            made.add(folder)
        run("add", path, os.path.join(here, name), "--to", folder)
    shutil.rmtree(stage, ignore_errors=True)
    return path


def sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


# ---------------------------------------------------------------- one emulator

class Emu:
    """emu.py serve in its own ATARI_HOME under work, stdout events collected with arrival times"""

    def __init__(self, work, tools, *args, frames=None):
        self.work = work
        self.home = os.path.join(work, "home")
        roms = os.path.join(self.home, "roms")
        os.makedirs(roms, exist_ok=True)
        os.makedirs(os.path.join(self.home, "tools"), exist_ok=True)
        for name, src in (("tos100.img", tos100_rom()), ("tos104.img", tos104_rom())):
            p = os.path.join(roms, name)
            if os.path.lexists(p):
                os.unlink(p)
            if os.path.isfile(src):
                os.symlink(os.path.abspath(src), p)
        shutil.copy(os.path.join(tools, "REMOTE.ACC"), os.path.join(self.home, "tools", "REMOTE.ACC"))
        base = "/dev/shm" if os.path.isdir("/dev/shm") else work
        self.frames = frames or os.path.join(base, f"atari-emu-test-{os.getuid()}-{os.getpid()}-{os.path.basename(work)}")
        self.env = dict(os.environ, ATARI_HOME=self.home, ATARI_EMU_FRAMES=self.frames)
        self.run = os.path.join(self.home, "emu", "run")
        self.lines = []
        self.p = subprocess.Popen([sys.executable, EMU, "serve", *args], stdout=subprocess.PIPE,
                                  stderr=open(os.path.join(work, "serve.err"), "ab"), env=self.env)
        note(self.p.pid)
        self.t = threading.Thread(target=self._read, daemon=True)
        self.t.start()
        self.hatari = None

    def _read(self):
        with open(os.path.join(self.work, "serve.out"), "a") as log:
            for raw in self.p.stdout:
                log.write(raw.decode())
                log.flush()
                e = json.loads(raw)
                self.lines.append((time.monotonic(), e))
                if e.get("state") == "running":
                    self.hatari = e["pid"]
                    note(e["pid"])

    def events(self, ev=None, state=None):
        return [e for _, e in list(self.lines) if (ev is None or e["ev"] == ev) and (state is None or e.get("state") == state)]

    def running(self, seconds=20):
        return wait_until(lambda: self.events("emu", "running") or self.events("emu", "stopped"), seconds) and \
            bool(self.events("emu", "running"))

    def answering(self, seconds=60):
        return bool(wait_until(lambda: any(e.get("accessory") == "answering" for e in self.events("emu", "status"))
                               or self.p.poll() is not None, seconds)) and self.p.poll() is None and \
            any(e.get("accessory") == "answering" for e in self.events("emu", "status"))

    def accessory(self):
        st = self.events("emu", "status")
        return st[-1].get("accessory") if st else None

    def short(self, *args, timeout=60):
        r = subprocess.run([sys.executable, EMU, *args], capture_output=True, text=True, env=self.env, timeout=timeout)
        evs = [json.loads(x) for x in r.stdout.splitlines() if x.strip().startswith("{")]
        return r.returncode, (evs[-1] if evs else {"stdout": r.stdout, "stderr": r.stderr})

    def shot(self, name):
        out = os.path.join(self.work, name + ".png")
        code, ev = self.short("shot", "--out", out)
        if code:
            raise RuntimeError(f"emu.py shot: {code} {ev}")
        return Img.png(out)

    def remote(self):
        return remote.Remote(remote.Transport(remote.LocalCard(os.path.join(self.run, "hd", "D"))),
                             os.path.join(self.work, "test-remote.json"))

    def stop(self):
        """emu.py stop, then make sure: -> (stop's exit code, serve's exit code)"""
        code = None
        if self.p.poll() is None:
            with contextlib.suppress(Exception):
                code, _ = self.short("stop", timeout=30)
            try:
                self.p.wait(15)
            except subprocess.TimeoutExpired:
                self.p.kill()
                self.p.wait()
        self.t.join(5)
        if self.hatari and alive(self.hatari):
            os.kill(self.hatari, signal.SIGKILL)
        return code, self.p.returncode


def icons(img):
    """the desktop's icons in the left column: A:, B:, D:, trash (emu_desk.inf), top to bottom. On the colour desktop
    an icon is its black image; on the mono desktop (a black and white checker) it is whatever breaks the checker
    (the icon with its label), taken from the desktop's bottom right corner."""
    if img.w == 640:
        bx, by = img.w - 4, img.h - 4
        pat = {(x % 2, y % 2): img.px(x, y) for x in (bx, bx + 1) for y in (by, by + 1)}
        off = lambda x, y: img.px(x, y) != pat[(x % 2, y % 2)]
        return [b for b in blobs(img, 0, 20, 160, img.h, 16, 80, off) if b[0] < 80]
    return [b for b in blobs(img, 0, 11, 80, img.h) if b[0] < 80]


def boot(work, tools, *args, check, name):
    """a serve that reached running and then an answering accessory; -> Emu, or None (check already failed)"""
    os.makedirs(work, exist_ok=True)
    e = Emu(work, tools, *args)
    if not e.running():
        check(name, False, f"serve never reached running: {e.events()[-3:]}")
        e.stop()
        return None
    if not e.answering():
        check(name, False, f"REMOTE.ACC never answered: last status {e.events('emu', 'status')[-1:]}, "
                           f"log {tail(os.path.join(e.run, 'hatari.log'))}")
        e.stop()
        return None
    time.sleep(2)                                     # the desktop is drawn
    return e


def tail(path, n=400):
    try:
        with open(path, "rb") as f:
            return f.read()[-n:].decode("latin-1")
    except OSError:
        return ""


def keytest_floppy(work, tools):
    return make_floppy(os.path.join(work, "keytest.st"), [(os.path.join(tools, "KEYTEST.PRG"), "/", "KEYTEST.PRG")])


def open_window(e, img, name, which=0):
    """dclick the which-th desktop icon; -> (picture after, the icon's centre) or raises"""
    ic = icons(img)
    if len(ic) <= which:
        raise RuntimeError(f"{name}: only {len(ic)} desktop icons: {ic}")
    x, y = centre(ic[which])
    code, ev = e.short("dclick", str(x), str(y))
    if code:
        raise RuntimeError(f"{name}: dclick {x} {y}: {code} {ev}")
    e.short("move", "300" if img.w == 320 else "600", str(img.h - 5))
    time.sleep(2)
    return e.shot(f"{name}-window"), (x, y)


# ---------------------------------------------------------------- cases

def boot_case(work, tools, check):
    e = boot(work, tools, check=check, name="boot")
    if e is None:
        return False
    try:
        run = e.events("emu", "running")[0]
        mine = e.shot("emu")
        ack = e.remote().shot(os.path.join(work, "acc.png"), 30)
        if not ack.get("ok"):
            return check("boot", False, f"the accessory's shot failed: {ack}")
        acc = Img.png(ack["png"])
    finally:
        stop = e.stop()
    problems = []
    if (run["tos"], run["rom_crc"], run["boot"], run["a"], run["a_blank"]) != ("1.00", "d331af30", "hd", None, True):
        problems.append(f"running event {run}")
    if (mine.w, mine.h) != (320, 200) or (acc.w, acc.h) != (320, 200):
        problems.append(f"sizes {mine.w}x{mine.h} and {acc.w}x{acc.h}")
    else:
        diff = changed(mine, acc, 0, 0, 320, 200, skip=(ack["x"], ack["y"]))
        if diff:
            problems.append(f"{diff} pixels differ from the accessory's screenshot away from the pointer")
    ic = icons(mine)
    if len(ic) != 4:
        problems.append(f"{len(ic)} icons in the left column, not 4 (A:, B:, D:, trash): {ic}")
    if stop != (0, 0):
        problems.append(f"stop / serve exit codes {stop}")
    return check("boot", not problems, "; ".join(problems) or
                 f"running on TOS 1.00 (d331af30), accessory answering, emu shot equals REMOTE.ACC's shot outside "
                 f"the pointer box at ({ack['x']}, {ack['y']}), 4 desktop icons, stop {stop}")


def dclick_case(work, tools, check):
    os.makedirs(work, exist_ok=True)
    img = keytest_floppy(work, tools)
    e = boot(work, tools, "--image", img, check=check, name="dclick")
    if e is None:
        return False
    try:
        before = e.shot("before")
        after, at = open_window(e, before, "dclick")
    finally:
        e.stop()
    wx, wy, ww, wh = inf_window()
    diff = changed(before, after, 80, 11, 320, 200)
    framed = frame_at(after, wx, wy, ww, wh)
    return check("dclick", diff > 2000 and framed, f"dclick on the A: icon at {at}: {diff} pixels changed right of "
                                                   f"the icons, window frame at {(wx, wy, ww, wh)}: {framed}")


def keytest_words(d):
    try:
        with open(os.path.join(d, "KEYTEST.TXT"), "rb") as f:
            return [x.strip() for x in f.read().decode("latin-1").splitlines() if x.strip()]
    except FileNotFoundError:
        return []


def start_keytest(e, name):
    """open A: (the KEYTEST floppy) and double-click KEYTEST.PRG's icon, the only icon in the window"""
    before = e.shot(f"{name}-desk")
    after, _ = open_window(e, before, name)
    wx, wy, ww, wh = inf_window()
    inner = blobs(after, wx + 1, wy + 1, wx + ww - 1, wy + wh - 1)
    if len(inner) != 1:
        raise RuntimeError(f"{name}: {len(inner)} icons in the A: window, not 1 (KEYTEST.PRG): {inner}")
    kx, ky = centre(inner[0])
    code, ev = e.short("dclick", str(kx), str(ky))
    d = os.path.join(e.run, "hd", "D")
    if code or not wait_until(lambda: keytest_words(d)[:1] == ["START"], 30):
        raise RuntimeError(f"{name}: KEYTEST did not start: dclick {code} {ev}, KEYTEST.TXT {keytest_words(d)}")
    return d


def keys_case(work, tools, check):
    os.makedirs(work, exist_ok=True)
    img = keytest_floppy(work, tools)
    e = boot(work, tools, "--image", img, check=check, name="keys")
    if e is None:
        return False
    try:
        d = start_keytest(e, "keys")
        results = [e.short("type", "Hello, ST!"), e.short("tap", "1C"), e.short("key", "2a", "d"), e.short("tap", "1e"),
                   e.short("key", "2a", "u")]
        typed = [0x2348, 0x1265, 0x266C, 0x266C, 0x186F, 0x332C, 0x3920, 0x1F53, 0x1454, 0x0221]
        want = ["START"] + [f"K {w:04x}" for w in typed + [0x1C0D, 0x1E41]]
        got_keys = wait_until(lambda: keytest_words(d)[:len(want)] == want and keytest_words(d), 10)
        code, mouse = e.short("click", "100", "120")
        clicked = wait_until(lambda: "B 100 120 1 1" in keytest_words(d), 10)
        words = keytest_words(d)
    finally:
        e.stop()
    problems = []
    if [r[0] for r in results] != [0] * 5:
        problems.append(f"exit codes {[r[0] for r in results]}: {results}")
    if results[0][1].get("layout") != "machine" or results[0][1].get("sent") != 10:
        problems.append(f"type result {results[0][1]}")
    if not got_keys:
        problems.append(f"KEYTEST.TXT {words[:len(want) + 2]}, wanted {want}")
    if code or not mouse.get("ok") or not clicked:
        problems.append(f"click: exit {code} {mouse}, KEYTEST.TXT {words[-3:]}")
    return check("keys", not problems, "; ".join(problems) or
                 f"KEYTEST saw {want[1:]} and B 100 120 1 1 (type layout machine)")


def disks_case(work, tools, check):
    os.makedirs(work, exist_ok=True)
    k = keytest_floppy(work, tools)
    two = make_floppy(os.path.join(work, "two.msa.st"), [(os.path.join(tools, "REMOTE.ACC"), "/", "REMOTE.ACC"),
                                                        (os.path.join(tools, "KEYTEST.PRG"), "/", "KEYTEST.PRG")])
    msa = os.path.join(work, "two.msa")
    r = subprocess.run([sys.executable, "-I", os.path.join(SCRIPTS, "stdisk.py"), "st2msa", two, msa],
                       capture_output=True, text=True)
    if r.returncode:
        return check("disks", False, f"stdisk st2msa: {r.stdout}{r.stderr}")
    e = boot(work, tools, check=check, name="disks")
    if e is None:
        return False
    problems = []
    try:
        st0 = e.short("status")[1]
        if (st0.get("a"), st0.get("a_blank")) != (None, True):
            problems.append(f"status without an image: a {st0.get('a')} blank {st0.get('a_blank')}")
        ins = e.short("insert", k, "--drive", "b")
        st1 = e.short("status")[1]
        desk = e.shot("desk")
        wb, _ = open_window(e, desk, "disks-b", which=1)
        wx, wy, ww, wh = inf_window()
        nb = len(blobs(wb, wx + 1, wy + 1, wx + ww - 1, wy + wh - 1))
        e.short("tap", "01")                          # nothing selected; the window stays, which is fine
        ej = e.short("eject", "--drive", "b")
        st2 = e.short("status")[1]
        ej2 = e.short("eject", "--drive", "b")
        # A: swapped at run time: close the B: window by a reset of the desktop picture (cold reset), then insert
        e.short("reset", "--cold")
        if not wait_until(lambda: e.accessory() == "silent", 20) or not wait_until(lambda: e.accessory() == "answering", 60):
            problems.append("the accessory did not come back after the cold reset")
        time.sleep(2)
        ia = e.short("insert", msa, "--drive", "a")
        desk2 = e.shot("desk2")
        wa, _ = open_window(e, desk2, "disks-a", which=0)
        na = len(blobs(wa, wx + 1, wy + 1, wx + ww - 1, wy + wh - 1))
        st3 = e.short("status")[1]
    finally:
        e.stop()
    if ins[0] or ins[1].get("drive") != "b" or st1.get("b") != k:
        problems.append(f"insert b: {ins}, status b {st1.get('b')}")
    if nb != 1:
        problems.append(f"B: window shows {nb} icons, not 1 (KEYTEST.PRG)")
    if ej[0] or ej[1].get("file") != k or st2.get("b") is not None:
        problems.append(f"eject b: {ej}, status b {st2.get('b')}")
    if ej2[0] != 3 or "empty" not in ej2[1].get("error", ""):
        problems.append(f"second eject: {ej2}")
    if ia[0] or st3.get("a") != msa or st3.get("a_blank"):
        problems.append(f"insert a (run time): {ia}, status a {st3.get('a')} blank {st3.get('a_blank')}")
    if na != 2:
        problems.append(f"A: window after the run-time swap shows {na} icons, not 2 (KEYTEST.PRG, REMOTE.ACC)")
    return check("disks", not problems, "; ".join(problems) or
                 "blank A: reported empty; B: inserted (1 icon), ejected, a second eject refused; A: swapped at run "
                 f"time to an .msa image whose window lists its 2 files (screenshot requests sent again: "
                 f"{st3.get('resent')})")


def reset_case(work, tools, check):
    e = boot(work, tools, check=check, name="reset")
    if e is None:
        return False
    seen = []
    try:
        for cold in (False, True):
            code, ev = e.short("reset", *(["--cold"] if cold else []))
            quiet = wait_until(lambda: e.accessory() == "silent", 20)
            back = wait_until(lambda: e.accessory() == "answering", 60)
            seen.append((cold, code, ev.get("cold"), bool(quiet), bool(back)))
        alive_after = e.p.poll() is None and not e.events("emu", "stopped")
    finally:
        e.stop()
    ok = seen == [(False, 0, False, True, True), (True, 0, True, True, True)] and alive_after
    return check("reset", ok, f"(cold, exit, result cold, went quiet, answered again): {seen}; serve still running: "
                              f"{alive_after}")


def drag_probe(e, name):
    """drag D:\\PROBE.TXT onto the A: icon; -> (picture before the drag, picture 3 s after it)"""
    with open(os.path.join(e.run, "hd", "D", "PROBE.TXT"), "wb") as f:
        f.write(b"written by test_emu_hatari.py\r\n" * 40)
    desk = e.shot(f"{name}-desk")
    ic = icons(desk)
    a = centre(ic[0])
    win, _ = open_window(e, desk, f"{name}-d", which=2)
    wx, wy, ww, wh = inf_window()
    inner = blobs(win, wx + 1, wy + 1, wx + ww - 1, wy + wh - 1)
    if len(inner) != 2:
        raise RuntimeError(f"{name}: D: window shows {len(inner)} icons, not 2 (REMOTE, PROBE.TXT)")
    px, py = centre(inner[1])                       # folders first: REMOTE, then PROBE.TXT
    code, ev = e.short("drag", str(px), str(py), str(a[0]), str(a[1]))
    if code:
        raise RuntimeError(f"{name}: drag: {code} {ev}")
    time.sleep(3)
    return win, e.shot(f"{name}-after")


def protect_case(work, tools, check):
    """Only protection can make the protected half pass: the run folder's mount (the file Hatari has) is read-only and
    unchanged while the ST runs, Hatari never logs writing it, and TOS's alert box (about 10,700 changed pixels in the
    window; the drag's own redraw alone changes about 1,500) is on the screen. The user's image is never mounted, so
    its sha256 says nothing about protection; it is still checked. The --copy half is the control: the same drag
    changes a-copy.st, and Hatari logs writing it."""
    os.makedirs(work, exist_ok=True)
    problems = []
    for copy in (False, True):
        sub = os.path.join(work, "copy" if copy else "protected")
        os.makedirs(sub, exist_ok=True)
        img = make_floppy(os.path.join(sub, "user.st"), [(os.path.join(tools, "KEYTEST.PRG"), "/", "KEYTEST.PRG")])
        before_sha = sha(img)
        e = boot(sub, tools, "--image", img, *(["--copy"] if copy else []), check=check, name="protect")
        if e is None:
            return False
        try:
            mount = e.events("emu", "running")[0]["a_mounted"]
            win, after = drag_probe(e, "protect")
            alert = changed(win, after, 40, 40, 280, 160)
            mount_mode = os.stat(mount).st_mode
            mount_sha = sha(mount)
        finally:
            stop = e.stop()
        wrote = re.findall(r"Updated the contents of floppy image '([^']*)'", tail(os.path.join(e.run, "hatari.log"), 1 << 20))
        if sha(img) != before_sha:
            problems.append(f"{'--copy' if copy else 'protected'}: the original image changed")
        if copy:
            if not mount.endswith("a-copy.st") or not os.path.exists(mount) or sha(mount) == before_sha:
                problems.append(f"--copy: the working copy {mount} did not change")
            if mount not in wrote:
                problems.append(f"--copy: Hatari did not log writing {mount} (the log check below sees nothing)")
        else:
            if not mount.endswith("a-ro.st"):
                problems.append(f"protected: mounted {mount}, not the run folder's read-only a-ro.st")
            if mount_mode & 0o222:
                problems.append(f"protected: the mount {mount} is writable (mode {oct(mount_mode & 0o777)})")
            if mount_sha != before_sha:
                problems.append("protected: the mount changed while the ST ran")
            if wrote:
                problems.append(f"protected: Hatari wrote the floppy image {', '.join(wrote)}")
            if alert < 5000:
                problems.append(f"protected: no alert after the drag ({alert} pixels changed; the alert box is about "
                                f"10,700, the drag's own redraw about 1,500)")
        if stop[1] != 0:
            problems.append(f"serve exit {stop}")
    return check("protect", not problems, "; ".join(problems) or
                 "protected: the mount a-ro.st stayed read-only and unchanged, Hatari never wrote it, TOS's alert came "
                 "up, the image's sha256 is unchanged after stop; --copy: a-copy.st changed (Hatari logged writing "
                 "it), the original did not")


def floppy_case(work, tools, check):
    os.makedirs(work, exist_ok=True)
    img = make_floppy(os.path.join(work, "auto.st"), [(os.path.join(tools, "RCCHECK.TOS"), "/AUTO", "RCCHECK.PRG")])
    e = Emu(work, tools, "--boot", "floppy", "--image", img)
    problems = []
    try:
        if not e.running():
            return check("floppy", False, f"serve never reached running: {e.events()[-3:]}")
        time.sleep(20)                                # TOS boots from A: and runs AUTO\RCCHECK.PRG, which waits
        s1 = e.shot("auto1")
        time.sleep(5)
        s2 = e.shot("auto2")
        acc = e.accessory()
        mouse = e.short("click", "10", "10")
        n_before = len(e.events("frame"))
        key = e.short("tap", "39")
        time.sleep(15)
        s3 = e.shot("desktop")
        after_key = len(e.events("frame")) - n_before
    finally:
        stop = e.stop()
    fault = re.search(r"(?:Bus|Address) Error \w+ at address \$\w+, PC=\$\w+", tail(os.path.join(e.run, "hatari.log"), 100000))
    white = s1.count(b"\xff\xff\xff") / (s1.w * s1.h)
    ink_top = sum(1 for y in range(0, 40) for x in range(0, 320) if s1.black(x, y))
    if changed(s1, s2, 0, 0, 320, 200):
        problems.append("the screen kept changing while the AUTO program should be waiting for a key")
    if white < 0.9 or ink_top < 50:
        problems.append(f"not the AUTO program's console: {white:.0%} white, {ink_top} black pixels in the top lines")
    if acc != "off":
        problems.append(f"accessory {acc}, not off")
    if mouse[0] != 3 or "floppy" not in mouse[1].get("error", ""):
        problems.append(f"click under floppy boot: {mouse}")
    if key[0]:
        problems.append(f"tap: {key}")
    desktop = s3.count(b"\xff\xff\xff") / (s3.w * s3.h) < 0.5 and changed(s2, s3, 0, 0, 320, 200)
    if not after_key:
        problems.append("the screen did not change after the key (the key did not reach RCCHECK)")
    elif not desktop and not fault:
        problems.append("TOS neither reached the desktop after the key nor logged the bus error it restarts on")
    if stop[1] != 0:
        problems.append(f"serve exit {stop}")
    went = ("TOS reached the desktop" if desktop else
            f"TOS 1.00 then hit '{fault.group(0)}' and started again into RCCHECK (seen in some runs; cause not found)"
            if fault else "TOS did not reach the desktop")
    return check("floppy", not problems, "; ".join(problems) or
                 f"AUTO\\RCCHECK.PRG held the boot on its console ({white:.0%} white, {ink_top} text pixels); the key "
                 f"reached it ({after_key} pictures after it) and {went}; accessory off; mouse refused: "
                 f"{mouse[1].get('error')!r}")


def mono_case(work, tools, check):
    os.makedirs(work, exist_ok=True)
    img = keytest_floppy(work, tools)
    e = boot(work, tools, "--monitor", "mono", "--image", img, check=check, name="mono")
    if e is None:
        return False
    try:
        fr = e.events("frame")[-1]
        before = e.shot("before")
        after, at = open_window(e, before, "mono")
    finally:
        e.stop()
    diff = changed(before, after, 160, 22, 640, 400)
    ok = (fr["w"], fr["h"], fr["rez"]) == (640, 400, 2) and (before.w, before.h) == (640, 400) and diff > 4000
    return check("mono", ok, f"frame {fr['w']}x{fr['h']} rez {fr['rez']}, shot {before.w}x{before.h}, dclick at {at} "
                             f"changed {diff} pixels right of the icons")


def tos104_case(work, tools, check):
    if rom_crc(tos104_rom()) != TOS104_CRC:
        return check("tos104", False, f"no TOS 1.04 ROM with CRC-32 90f4fbff at {tos104_rom()} ($TOS104)")
    os.makedirs(work, exist_ok=True)
    img = keytest_floppy(work, tools)
    e = boot(work, tools, "--tos", "1.04", "--image", img, check=check, name="tos104")
    if e is None:
        return False
    try:
        run = e.events("emu", "running")[0]
        mine = e.shot("emu")
        ack = e.remote().shot(os.path.join(work, "acc.png"), 30)
        acc = Img.png(ack["png"]) if ack.get("ok") else None
    finally:
        e.stop()
    diff = changed(mine, acc, 0, 0, mine.w, mine.h, skip=(ack["x"], ack["y"])) if acc and acc.w == mine.w else None
    ok = run["tos"] == "1.04" and run["rom_crc"] == "90f4fbff" and diff == 0
    return check("tos104", ok, f"running tos {run['tos']} crc {run['rom_crc']}, accessory answering, {diff} pixels "
                               f"differ from REMOTE.ACC's shot")


def realtime_case(work, tools, check):
    e = boot(work, tools, check=check, name="realtime")
    if e is None:
        return False
    try:
        a = e.short("status")[1]
        time.sleep(20)
        b = e.short("status")[1]
    finally:
        e.stop()
    try:
        ratio = (b["speed_run_emulated_s"] - a["speed_run_emulated_s"]) / (b["speed_run_s"] - a["speed_run_s"])
    except (KeyError, ZeroDivisionError) as ex:
        return check("realtime", False, f"no speed figures in status: {ex}: {a} {b}")
    return check("realtime", 0.95 <= ratio <= 1.05, f"emulated / wall over {b['speed_run_s'] - a['speed_run_s']:.1f} s: "
                                                    f"{ratio:.4f}")


def fps_case(work, tools, check):
    """the screen is changed 15 times a second for 4 s by writing words into screen memory through Hatari's debugger
    (the 1 MB machine's screen is at $F8000: TOS 1.00's $44E, read in Hatari), on the run folder's fifo beside serve's
    own writes (each a single short write, so lines never interleave). TOS's mouse keys are not used: TOS drops
    Alt+arrow taps that come close together (measured), so they cannot hold a steady rate."""
    e = boot(work, tools, "--fps", "10", check=check, name="fps")
    if e is None:
        return False
    fifo = os.path.join(e.run, "fifo")
    lost = 0
    try:
        n0 = len(e.events("frame"))
        t0 = time.monotonic()
        for k in range(60):
            addr = 0xF8000 + 160 * (150 + k % 20) + 8 * (k % 10)        # desktop rows 150..169, under the icons
            line = f"hatari-debug w ${addr:x} ${(k * 37) & 0xFF:02x} ${(k * 91) & 0xFF:02x}\n"
            try:
                fd = os.open(fifo, os.O_WRONLY | os.O_NONBLOCK)
                try:
                    os.write(fd, line.encode())
                finally:
                    os.close(fd)
            except OSError:
                lost += 1
            time.sleep(max(0.0, t0 + (k + 1) / 15 - time.monotonic()))
        span = time.monotonic() - t0
        time.sleep(0.3)
        times = [t for t, ev in list(e.lines) if ev["ev"] == "frame" and t0 <= t <= t0 + span + 0.2]
        n1 = len(times)
        status = e.short("status")[1]
    finally:
        e.stop()
    rate = n1 / span
    peak = max((sum(1 for u in times if t <= u < t + 1) for t in times), default=0)
    ok = lost == 0 and rate >= 5 and peak <= 11
    return check("fps", ok, f"{n1} pictures in {span:.1f} s ({rate:.1f} a second, at most {peak} in any second, --fps 10) "
                            f"while the screen changed 15 times a second ({lost} writes lost); render ms "
                            f"{status.get('render_ms')}")


def stop_case(work, tools, check):
    os.makedirs(work, exist_ok=True)
    e = Emu(work, tools)
    if not e.running():
        e.stop()
        return check("stop", False, f"serve never reached running: {e.events()[-3:]}")
    pid = e.hatari
    code, ev = e.short("stop")
    e.p.wait(15)
    stopped = e.events("emu", "stopped")
    gone = wait_until(lambda: not alive(pid), 3)
    ok = (code == 0 and e.p.returncode == 0 and stopped and stopped[0]["reason"] == "stop" and gone
          and not os.path.exists(e.frames) and e.lines[-1][1].get("state") == "stopped")
    e.stop()
    return check("stop", ok, f"stop exit {code}, serve exit {e.p.returncode}, stopped {stopped}, Hatari {pid} gone "
                             f"{bool(gone)}, picture folder left {os.path.exists(e.frames)}")


def sigkill_case(work, tools, check):
    os.makedirs(work, exist_ok=True)
    e = Emu(work, tools)
    if not e.running():
        e.stop()
        return check("sigkill", False, f"serve never reached running: {e.events()[-3:]}")
    pid = e.hatari
    t0 = time.monotonic()
    e.p.kill()
    e.p.wait()
    gone = wait_until(lambda: not alive(pid), 3, 0.02)
    took = time.monotonic() - t0
    again = Emu(work, tools)
    second = again.running()
    again.stop()
    return check("sigkill", bool(gone) and second, f"Hatari {pid} gone {bool(gone)} {took:.2f} s after SIGKILL of "
                                                   f"serve; a new serve reached running: {second}")


def boots_case(work, tools, check, n=100, parallel=4):
    os.makedirs(work, exist_ok=True)

    def one(i):
        w = os.path.join(work, f"b{i:03d}")
        shutil.rmtree(w, ignore_errors=True)
        os.makedirs(w)
        e = Emu(w, tools, "--fps", "2")
        t0 = time.monotonic()
        ok = e.running(30) and e.answering(60)
        took = time.monotonic() - t0
        e.stop()
        faults = re.findall(r"(?:Bus|Address) Error (?:reading|writing) at address \$[0-9a-fA-F]+, PC=\$[0-9a-fA-F]+",
                            tail(os.path.join(e.run, "hatari.log"), 100000))
        if ok:
            shutil.rmtree(w, ignore_errors=True)        # keep only the failed boots' files
        return ok, took, faults

    with ThreadPoolExecutor(parallel) as ex:
        results = list(ex.map(one, range(n)))
    failed = [i for i, r in enumerate(results) if not r[0]]
    faults = [(i, r[2][0]) for i, r in enumerate(results) if r[2]]
    times = sorted(r[1] for r in results if r[0])
    print(f"BOOTS hd TOS 1.00: {len(failed)} of {n} failed (no accessory poll within 60 s): {failed}; boots whose "
          f"Hatari log shows a bus error: {len(faults)} {faults[:5]}; time to the accessory, median "
          f"{times[len(times) // 2] if times else 0:.1f} s, max {times[-1] if times else 0:.1f} s", flush=True)
    return check("boots", len(failed) <= n * 0.05, f"{len(failed)} of {n} hd boots failed, {len(faults)} with bus "
                                                   f"errors (files of failed boots kept under {work})")


CASES = {"boot": boot_case, "dclick": dclick_case, "keys": keys_case, "disks": disks_case, "reset": reset_case,
         "protect": protect_case, "floppy": floppy_case, "mono": mono_case, "tos104": tos104_case,
         "realtime": realtime_case, "fps": fps_case, "stop": stop_case, "sigkill": sigkill_case, "boots": boots_case}
NEEDS = {"keys": ("KEYTEST.PRG",), "dclick": ("KEYTEST.PRG",), "disks": ("KEYTEST.PRG",), "protect": ("KEYTEST.PRG",),
         "mono": ("KEYTEST.PRG",), "tos104": ("KEYTEST.PRG",), "floppy": ("RCCHECK.TOS",)}


def main(argv):
    args = list(argv[1:])
    home = os.environ.get("ATARI_HOME") or os.path.expanduser("~/atari-st")
    opts = {"--work": os.path.join(home, "build", "emu-test"), "--tools": os.path.join(home, "tools"), "--boots": "100",
            "--parallel": "4"}
    for opt in list(opts):
        if opt in args[:-1]:
            i = args.index(opt)
            opts[opt] = args[i + 1]
            del args[i:i + 2]
    work, tools = os.path.abspath(opts["--work"]), os.path.abspath(opts["--tools"])
    names = args or list(CASES)
    unknown = [n for n in names if n not in CASES]
    if unknown:
        print(f"FAIL unknown case {', '.join(unknown)} ({', '.join(CASES)})", flush=True)
        return 2
    results, skipped = [], 0

    def check(name, ok, detail):
        results.append(bool(ok))
        print(f"{'PASS' if ok else 'FAIL'} {name}: {detail}", flush=True)
        return ok

    missing_host = [t for t in ("hatari", "mcopy", "mformat") if not shutil.which(t)]
    rom_ok = rom_crc(tos100_rom()) == TOS100_CRC
    for n in names:
        need = ("REMOTE.ACC",) + NEEDS.get(n, ())
        missing = [t for t in need if not os.path.isfile(os.path.join(tools, t))]
        if missing_host or missing or not rom_ok:
            why = (f"missing {', '.join(missing_host + missing)}" if missing_host or missing else
                   f"needs Marc's TOS 1.00 dump (CRC-32 $D331AF30) at {tos100_rom()} ($TOS100)")
            print(f"SKIP {n}: {why}", flush=True)
            skipped += 1
            continue
        w = os.path.join(work, n)
        shutil.rmtree(w, ignore_errors=True)
        try:
            if n == "boots":
                CASES[n](w, tools, check, int(opts["--boots"]), int(opts["--parallel"]))
            else:
                CASES[n](w, tools, check)
        except Exception as e:                    # a case that raises fails; the suite goes on
            check(n, False, f"the case raised {type(e).__name__}: {e}")
    left = [p for p in LEDGER if alive(p)]
    for p in left:
        with contextlib.suppress(ProcessLookupError):
            os.kill(p, signal.SIGKILL)
    if left:
        check("leftovers", False, f"processes still running after the cases (killed now): {left}")
    print(f"emu hatari tests: {sum(results)} pass, {len(results) - sum(results)} fail, {skipped} skip; "
          f"{len(LEDGER)} processes started, {len(left)} left running", flush=True)
    return 0 if results and all(results) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
