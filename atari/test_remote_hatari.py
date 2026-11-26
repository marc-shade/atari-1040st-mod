#!/usr/bin/env python3
"""test_remote_hatari.py [CASE...] [--work DIR] [--tools DIR]

Hatari tests of the ST side of ST computer use (spec docs/superpowers/specs/2026-11-26-st-computer-use-design.md).
D: stands for the card's GEMDRIVE folder, so D:\\REMOTE\\ is the card's /REMOTE/. Two set-ups:

- RCCHECK cases: Hatari's bundled EmuTOS with GEMDOS drives C: and D: on two host folders (drives/C, drives/D under
  the case's work folder). Programs are started by RUNARGS.TOS (Hatari's --auto passes no command line) through
  GDBUGS.TOS, which refuses the GEMDOS calls DevOps GEMDRIVE v1.1.0 gets wrong (Fseek, Fread over 4,096 bytes or of
  an odd count).
- REMOTE.ACC cases: Marc's TOS 1.00 dump in low resolution, booting from a floppy image A: built with
  scripts/stdisk.py (FLOPPY: REMOTE.ACC and DESKTOP.INF, from atari/remote_desk.inf, in the root, AUTO\\GDSHIM.PRG,
  which keeps the GDBUGS refusals resident), with one GEMDOS drive D: on the host folder d/ of the case's work
  folder. Hatari's own boot-from-hard-disk default is turned off (tos100_args). The host side writes batches into
  d/REMOTE with remote.Transport over remote.LocalCard, exactly as remote.py does over the cartridge, and reads
  ACK.TXT back. Every GEMDOS call is traced to trace.txt; a batch is sent only once the trace shows the accessory
  looking for D:\\REMOTE\\CMD.TXT.

Cases (default: all):
  check      RCCHECK.TOS with the host's CHECK.IN (scripts/remote.py CHECK_PATTERN) and a stale CHECK.OUT in
             D:\\REMOTE\\: CHECK.OUT must be replaced with seen=1 big=ok (parsed by remote.parse_check_out),
             CHECK.BIG and CHECK.TMP must be gone, GDBUGS must have refused nothing, and the exit code must be 0
  check-bad  the same with one byte of CHECK.IN changed: seen=0 and exit code 1
  hello      REMOTE.ACC on TOS 1.00, a stale ACK.TXT and KEYTBL.BIN in D:\\REMOTE\\, batch seq 1 "hello": ACK.TXT
             must become "RC1 <session> 1 ok <x> <y> 0" plus "V REMOTE 1 rom=d331af30 inject=rom menu=<0-5>
             shift=<2 hex> buttons=0", KEYTBL.BIN must be 384 bytes whose three 128-byte tables all occur in the ROM
             dump ('a' and 'A' at scancode $1E), nothing but CMD.TXT, ACK.TXT and KEYTBL.BIN may be left, and the
             trace must show GDSHIM.PRG started from A:\\AUTO and kept resident (Ptermres)

  once       the same CMD.TXT bytes written twice (the ACK deleted between): one ACK, one run, no ACK for the copy
  badsum     a wrong sum and a body byte changed: "err", "E 0 sum", nothing run
  count      fewer lines than count, a file cut mid-line, count 0: "E 0 count", nothing run; lines after count lines
             are ignored
  onstart    a valid CMD.TXT (seq 9) on the card before boot: no ACK, nothing run; a later seq 10 runs
  long       a 250-line, 5,500-byte batch: count and sum are checked over all of it (three Freads)
  shot       a stale SCREEN.PI and SCREEN.TMP on the card, then "shot": SCREEN.PI must be 32,034 bytes with Hatari's
             own screenshot (hatari-shortcut screenshot, .neo: Hatari's palette and screen memory) as reference: same
             palette, same pixels outside a 16 x 16 box around the pointer position the ACK reports, a picture that is
             not one flat colour, no SCREEN.TMP left, its Fwrites even and at most 4,000 bytes; then remote.py's
             Remote.shot writes a PNG equal to stprobe.degas_to_png of the SCREEN.PI it fetched
  ackretry   ACK.TMP is a folder, so ACK.TXT cannot be written: the batch runs once, the same ACK arrives later

--work defaults to $ATARI_HOME/build/remote-test, --tools to $ATARI_HOME/tools. Needs hatari and
/usr/share/hatari/tos.img, the tools each case names in NEEDS (atari/build.sh TOOLDIR runargs gdbugs rccheck remote
gdshim; nothing here builds them), and for the REMOTE.ACC cases mtools and Marc's TOS 1.00 dump (CRC-32 $D331AF30)
from $TOS100, else $ATARI_HOME/roms/tos100-own-1040st-20261025.img. Hatari runs those without --fast-boot, which
patches the ROM in memory and so changes the CRC the accessory checks.

Gaps / not covered: EmuTOS and Hatari's GEMDOS drive stand in for TOS 1.00 and the cartridge's GEMDRIVE; GDBUGS and
GDSHIM reproduce only the refusals, none of GEMDRIVE's other behavior, and nothing here limits writes to 4,000 bytes.
Hatari warns that its GEMDOS drive is not complete for TOS before 1.04; the calls REMOTE.ACC makes (Fopen, Fread,
Fcreate, Fwrite, Fclose, Fdelete, Frename) worked. The hello case does not prove the GDSHIM refusals fire (only that
GDSHIM stayed resident), and does not look at the Desk menu on screen (menu_register's answer stands for it). The
write_ms and read_ms RCCHECK reports here are emulated time (fast-forward), not the card's speed. The host's side of
the transport over the cartridge (remote.py check, check --upload) is not run here: no cartridge is contacted.
The shot case runs in low resolution only, on the desktop (mostly one colour), and never has a program hold wind_update, so
the blocking wait is not exercised; Hatari's .neo reference is the screen memory and palette Hatari holds.
"""
import os
import re
import shutil
import subprocess
import sys
import time
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
import remote  # noqa: E402

EMUTOS = "/usr/share/hatari/tos.img"


class Hatari:
    """One Hatari run: a 1040ST with 1 MB, the ST's console text in hatari.out, keys through the command fifo.
    tos_args picks the TOS and the drives: emutos_args (the default, EmuTOS with --auto PROGRAM) or tos100_args."""

    def __init__(self, work, auto=None, tos_args=None):
        self.work = work
        self.drives = os.path.join(work, "drives")
        self.fifo = os.path.join(work, f"fifo-{os.getpid()}")
        self.out_path = os.path.join(work, "hatari.out")
        os.makedirs(os.path.join(work, "home"), exist_ok=True)
        os.makedirs(os.path.join(work, "shots"), exist_ok=True)
        env = dict(os.environ, HOME=os.path.join(work, "home"), SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
        cmd = ["hatari", "--machine", "st", "--memsize", "1", "--monitor", "rgb",
               *(tos_args if tos_args is not None else emutos_args(self.drives, auto)),
               "--fast-forward", "on",
               "--sound", "off", "--statusbar", "off", "--confirm-quit", "off", "--cmd-fifo", self.fifo,
               "--conout", "2", "--screenshot-dir", os.path.join(work, "shots"), "--screenshot-format", "neo",
               "--log-file", os.path.join(work, "hatari.log"), "--log-level", "info"]
        with open(self.out_path, "w") as out:
            self.p = subprocess.Popen(cmd, stdout=out, stderr=subprocess.STDOUT, env=env)

    def screen(self):
        with open(self.out_path, "rb") as f:
            return re.sub(rb"\x1b.", b"", f.read()).decode("latin-1")

    def wait_for(self, test, seconds=60):
        t0 = time.time()
        while time.time() - t0 < seconds and self.p.poll() is None:
            if test():
                return True
            time.sleep(0.2)
        return test()

    def send(self, line):
        fd = os.open(self.fifo, os.O_WRONLY | os.O_NONBLOCK)
        os.write(fd, (line + "\n").encode())
        os.close(fd)

    def key(self, k):
        time.sleep(0.5)
        self.send(f"hatari-event keypress {k}")

    def quit(self):
        if self.p.poll() is None and os.path.exists(self.fifo):
            self.send("hatari-shortcut quit")
        try:
            self.p.wait(20)
        except subprocess.TimeoutExpired:
            self.p.kill()
            self.p.wait()
        if os.path.exists(self.fifo):
            os.unlink(self.fifo)


def emutos_args(drives, auto):
    """EmuTOS, medium resolution, GEMDOS drives C: and D: on drives/C and drives/D, --auto PROGRAM"""
    return ["--tos", EMUTOS, "--tos-res", "med", "--harddrive", drives, "--auto", auto, "--fast-boot", "on"]


def tos100_args(work, rom, floppy, d):
    """Marc's TOS 1.00 in low resolution, booting from floppy A:, one GEMDOS drive D: on the host folder d, and a
    trace of every GEMDOS call in trace.txt. Hatari's --harddrive also makes the hard disk the boot drive; the
    configuration file given after it turns that off, so TOS boots from A: (AUTO folder, accessories, DESKTOP.INF)
    as the real ST does. --alert-level fatal: Hatari's warning that its GEMDOS drive wants TOS 1.04 or later would
    otherwise wait for a click on a dialog nobody sees."""
    cfg = os.path.join(work, "floppy-boot.cfg")
    with open(cfg, "w") as f:
        f.write("[HardDisk]\nbBootFromHardDisk = FALSE\n")
    return ["--tos", rom, "--tos-res", "low", "--disk-a", floppy, "--harddrive", d, "--gemdos-drive", "d",
            "--configfile", cfg, "--alert-level", "fatal", "--fast-boot", "off", "--trace", "gemdos",
            "--trace-file", os.path.join(work, "trace.txt")]


def tos100_rom():
    """Marc's TOS 1.00 dump: $TOS100, else $ATARI_HOME/roms (as atari/test_stprobe_hatari.sh)"""
    home = os.environ.get("ATARI_HOME") or os.path.expanduser("~/atari-st")
    return os.environ.get("TOS100") or os.path.join(home, "roms", "tos100-own-1040st-20261025.img")


def rom_crc(path):
    try:
        with open(path, "rb") as f:
            return zlib.crc32(f.read())
    except OSError:
        return None


# The test floppy: (tools file or repo file, folder on the disk, name on the disk). Cases add their own files to it.
FLOPPY = [("REMOTE.ACC", "/", "REMOTE.ACC"), (os.path.join(HERE, "remote_desk.inf"), "/", "DESKTOP.INF"),
          ("GDSHIM.PRG", "/AUTO", "GDSHIM.PRG")]


def make_floppy(work, tools, extra=()):
    """A fresh 720 KB A: image (scripts/stdisk.py) holding FLOPPY plus extra; -> its path"""
    img, stage = os.path.join(work, "a.st"), os.path.join(work, "floppy")
    shutil.rmtree(stage, ignore_errors=True)
    if os.path.exists(img):
        os.unlink(img)
    stdisk = [sys.executable, "-I", os.path.join(HERE, "..", "scripts", "stdisk.py")]

    def run(*a):
        r = subprocess.run([*stdisk, *a], capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError(f"stdisk.py {' '.join(a)}: {r.stdout}{r.stderr}")
    run("new", img, "--kind", "720", "--label", "REMOTE")
    folders = set()
    for src, folder, name in [*FLOPPY, *extra]:
        here = os.path.join(stage, folder.strip("/") or "root")
        os.makedirs(here, exist_ok=True)
        shutil.copy(src if os.path.isabs(src) else os.path.join(tools, src), os.path.join(here, name))
        if folder != "/" and folder not in folders:
            run("mkdir", img, folder)
            folders.add(folder)
        run("add", img, os.path.join(here, name), "--to", folder)
    return img


def fresh_drives(work):
    """drives/C and drives/D\\REMOTE, empty; -> (C, D\\REMOTE) host paths."""
    drives = os.path.join(work, "drives")
    shutil.rmtree(drives, ignore_errors=True)
    c, rd = os.path.join(drives, "C"), os.path.join(drives, "D", "REMOTE")
    os.makedirs(c)
    os.makedirs(rd)
    return c, rd


def run_under_gdbugs(c, program, tail=""):
    """C:\\RUNARGS.TXT that starts C:\\GDBUGS.TOS, which starts program; RUNARGS.RC gets program's exit code."""
    with open(os.path.join(c, "RUNARGS.TXT"), "wb") as f:
        f.write(f"C:\\GDBUGS.TOS\r\n{program} {tail}".rstrip().encode("latin-1") + b"\r\n")


def check_case(work, tools, check, bad):
    """RCCHECK.TOS end to end; bad changes one byte of CHECK.IN, so the ST must answer seen=0."""
    c, rd = fresh_drives(work)
    for n in ("RUNARGS.TOS", "GDBUGS.TOS"):
        shutil.copy(os.path.join(tools, n), c)
    shutil.copy(os.path.join(tools, "RCCHECK.TOS"), rd)
    pattern = bytearray(remote.CHECK_PATTERN)
    if bad:
        pattern[40] ^= 0x01
    with open(os.path.join(rd, "CHECK.IN"), "wb") as f:
        f.write(pattern)
    stale = b"seen=0 write_ms=9 read_ms=9 big=stale\r\n"
    with open(os.path.join(rd, "CHECK.OUT"), "wb") as f:
        f.write(stale)
    run_under_gdbugs(c, "D:\\REMOTE\\RCCHECK.TOS")
    name = "check-bad" if bad else "check"
    out_path, rc_path = os.path.join(rd, "CHECK.OUT"), os.path.join(c, "RUNARGS.RC")

    def answer():
        try:
            with open(out_path, "rb") as f:
                data = f.read()
        except FileNotFoundError:
            return None
        return remote.parse_check_out(data) if data != stale else None

    h = Hatari(work, "C:\\RUNARGS.TOS")
    try:
        if not h.wait_for(lambda: answer() is not None):
            return check(name, False, f"no new CHECK.OUT; screen: {h.screen()[-300:]!r}")
        d = answer()
        h.wait_for(lambda: "press a key" in h.screen(), 20)
        h.key("x")
        done = h.wait_for(lambda: os.path.exists(rc_path) and os.path.getsize(rc_path) > 0, 30)
        rc = open(rc_path).read().strip() if done else None
        m = re.search(r"GDBUGS: (\d+) (\d+) (\d+)", h.screen())
    finally:
        h.quit()
    left = sorted(set(os.listdir(rd)) - {"RCCHECK.TOS", "CHECK.IN", "CHECK.OUT"})
    want_seen, want_rc = (False, "1") if bad else (True, "0")
    ok = (d["seen"] is want_seen and d["big"] == "ok" and rc == want_rc and not left
          and m is not None and m.group(1) == "0" and m.group(2) == "0")
    return check(name, ok, f"CHECK.OUT {d}, exit code {rc}, GDBUGS refused seeks/reads/passed reads "
                           f"{m.groups() if m else None}, files left besides the inputs and CHECK.OUT: {left}")


SESSION = "5e55a001"
TOS100_CRC = 0xD331AF30


def trace_has(path, needle):
    try:
        with open(path, "rb") as f:
            return needle in f.read()
    except FileNotFoundError:
        return False


def tail(path, n=600):
    try:
        with open(path, "rb") as f:
            return f.read()[-n:].decode("latin-1")
    except FileNotFoundError:
        return ""


def boot_remote(work, tools, rd_files=None, extra=()):
    """D: (host folder work/d) with an empty REMOTE folder plus rd_files {name: bytes}, the test floppy, and Hatari
    booted on TOS 1.00 until REMOTE.ACC's first look for D:\\REMOTE\\CMD.TXT shows in the GEMDOS trace.
    -> (Hatari, D: host path, None) or (Hatari, D: host path, what went wrong)."""
    d = os.path.join(work, "d")
    shutil.rmtree(d, ignore_errors=True)
    rd = os.path.join(d, "REMOTE")
    os.makedirs(rd)
    for name, data in (rd_files or {}).items():
        with open(os.path.join(rd, name), "wb") as f:
            f.write(data)
    img = make_floppy(work, tools, extra)
    trace = os.path.join(work, "trace.txt")
    if os.path.exists(trace):
        os.unlink(trace)
    h = Hatari(work, tos_args=tos100_args(work, tos100_rom(), img, d))
    if not h.wait_for(lambda: trace_has(trace, b'Fopen("D:\\REMOTE\\CMD.TXT"'), 90):
        return h, d, f"REMOTE.ACC never looked for D:\\REMOTE\\CMD.TXT; trace ends {tail(trace)!r}"
    return h, d, None


def hello_case(work, tools, check):
    """hello on TOS 1.00 from the boot floppy: ACK.TXT for seq 1 replaces a stale one, with the V line, and
    KEYTBL.BIN holds the three 128-byte tables the ROM itself carries."""
    os.makedirs(work, exist_ok=True)
    stale = {"ACK.TXT": b"RC1 00000000 9 ok 0 0 0\r\n", "KEYTBL.BIN": b"stale"}
    h, d, why = boot_remote(work, tools, stale)
    try:
        if why:
            return check("hello", False, why)
        t = remote.Transport(remote.LocalCard(d))
        t.write_batch("CMD.TMP", "CMD.TXT", remote.make_batch(SESSION, 1, ["hello"]))

        def ours(b):
            a = remote.parse_ack(b)
            return a is not None and a["session"] == SESSION and a["seq"] == 1
        data = t.wait_for("ACK.TXT", ours, 60, 0.2)
        keytbl = t.read("KEYTBL.BIN")
    finally:
        h.quit()
    trace = os.path.join(work, "trace.txt")
    if data is None:
        return check("hello", False, f"no ACK.TXT for seq 1: {t.read('ACK.TXT')!r}; trace ends {tail(trace)!r}")
    a = remote.parse_ack(data)
    v = a["version"] or {}
    with open(tos100_rom(), "rb") as f:
        rom = f.read()
    tables = [keytbl[i:i + 128] for i in (0, 128, 256)] if keytbl and len(keytbl) == 384 else []
    left = sorted(set(os.listdir(os.path.join(d, "REMOTE"))) - {"CMD.TXT", "ACK.TXT", "KEYTBL.BIN"})
    shim = trace_has(trace, b'Pexec(0, "\\AUTO\\GDSHIM.PRG"') and trace_has(trace, b"Ptermres")
    problems = []
    if (a["status"], a["error"], a["rez"]) != ("ok", None, 0) or not (0 <= a["x"] < 320 and 0 <= a["y"] < 200):
        problems.append(f"ACK line {a}")
    if (v.get("version"), v.get("rom"), v.get("inject")) != ("1", "d331af30", "rom") \
            or v.get("menu") not in ("0", "1", "2", "3", "4", "5") \
            or not re.fullmatch(r"[0-9a-f]{2}", v.get("shift", "")) or v.get("buttons") != "0":
        problems.append(f"V line {v}")
    if not tables or any(rom.find(x) < 0 for x in tables) or tables[0][0x1E] != ord("a") or tables[1][0x1E] != ord("A"):
        problems.append(f"KEYTBL.BIN is not the ROM's three tables: {len(keytbl or b'')} bytes")
    if left:
        problems.append(f"files left in D:\\REMOTE: {left}")
    if not shim:
        problems.append("GDSHIM.PRG did not start from A:\\AUTO and stay resident")
    return check("hello", not problems, "; ".join(problems) or
                 f"ACK {data!r}, KEYTBL.BIN 384 bytes found in the ROM, GDSHIM resident, nothing else in D:\\REMOTE")


# ---- batch cases: header checks, run once, never on start

def settle(seconds):
    """real time for the accessory to poll many times (Hatari runs fast-forward; a poll is every 200 ms emulated)"""
    time.sleep(seconds)


def read_ack(d):
    try:
        with open(os.path.join(d, "REMOTE", "ACK.TXT"), "rb") as f:
            return remote.parse_ack(f.read())
    except FileNotFoundError:
        return None


def send_raw(d, data):
    """CMD.TXT with exactly these bytes, through the transport (upload, then rename)"""
    remote.Transport(remote.LocalCard(d)).write_batch("CMD.TMP", "CMD.TXT", data)


def wait_ack(d, seq, seconds=60, session=SESSION):
    """the ACK for (session, seq), or None"""
    t = remote.Transport(remote.LocalCard(d))
    got = t.wait_for("ACK.TXT", lambda b: (lambda a: a is not None and a["session"] == session and a["seq"] == seq)(
        remote.parse_ack(b)), seconds, 0.2)
    return remote.parse_ack(got) if got else None


def count_in_trace(work, needle):
    try:
        with open(os.path.join(work, "trace.txt"), "rb") as f:
            return f.read().count(needle)
    except FileNotFoundError:
        return 0


def drop_ack(d):
    p = os.path.join(d, "REMOTE", "ACK.TXT")
    if os.path.exists(p):
        os.unlink(p)


def hand_batch(session, seq, lines, count=None, sum_delta=0, cut=0):
    """A batch assembled by hand: header count (default len(lines)), sum of the body plus sum_delta, the last cut bytes
    of the file removed"""
    body = "".join(x + "\r\n" for x in lines).encode()
    head = f"RC1 {session} {seq} {len(lines) if count is None else count} {(sum(body) + sum_delta) & 0xFFFF:04x}\r\n"
    data = head.encode() + body
    return data[:len(data) - cut] if cut else data


def once_case(work, tools, check):
    """the same bytes written twice: one ACK, one run (one Fcreate of KEYTBL.BIN), no ACK for the copy"""
    os.makedirs(work, exist_ok=True)
    h, d, why = boot_remote(work, tools)
    try:
        if why:
            return check("once", False, why)
        data = remote.make_batch(SESSION, 1, ["hello"])
        send_raw(d, data)
        first = wait_ack(d, 1)
        if first is None:
            return check("once", False, f"no ACK for seq 1; trace ends {tail(os.path.join(work, 'trace.txt'))!r}")
        drop_ack(d)
        send_raw(d, data)
        settle(3)
        again = read_ack(d)
        runs = count_in_trace(work, b'Fcreate("D:\\REMOTE\\KEYTBL.BIN"')
    finally:
        h.quit()
    ok = first["ok"] and again is None and runs == 1
    return check("once", ok, f"first ACK {first['status']}, ACK after the second write {again}, KEYTBL.BIN created {runs} time(s)")


def badsum_case(work, tools, check):
    """a wrong sum: err, E 0 sum, hello not run (no KEYTBL.BIN); a one-byte change to the body does the same"""
    os.makedirs(work, exist_ok=True)
    h, d, why = boot_remote(work, tools)
    try:
        if why:
            return check("badsum", False, why)
        send_raw(d, hand_batch(SESSION, 1, ["hello"], sum_delta=1))
        a1 = wait_ack(d, 1)
        drop_ack(d)
        data = bytearray(remote.make_batch(SESSION, 2, ["hello", "hello"]))
        data[-3] ^= 0x01                                  # a body byte changed after the sum was made
        send_raw(d, bytes(data))
        a2 = wait_ack(d, 2)
        settle(1)
    finally:
        h.quit()
    made = os.path.exists(os.path.join(d, "REMOTE", "KEYTBL.BIN"))
    ok = bool(a1 and a2 and (a1["status"], a1["error"]) == ("err", (0, "sum")) and
              (a2["status"], a2["error"]) == ("err", (0, "sum")) and not made)
    return check("badsum", ok, f"ACKs {a1 and (a1['status'], a1['error'])}, {a2 and (a2['status'], a2['error'])}, "
                               f"KEYTBL.BIN written: {made}")


def count_case(work, tools, check):
    """fewer lines than count, and a file cut in the middle of its last line: err, E 0 count, nothing run. Extra lines
    after count lines are ignored (not part of the sum): the batch runs."""
    os.makedirs(work, exist_ok=True)
    h, d, why = boot_remote(work, tools)
    try:
        if why:
            return check("count", False, why)
        send_raw(d, hand_batch(SESSION, 1, ["hello", "hello"], count=3))
        a1 = wait_ack(d, 1)
        drop_ack(d)
        full = remote.make_batch(SESSION, 2, ["hello", "hello"])
        send_raw(d, full[:-4])                            # cut inside the last line
        a2 = wait_ack(d, 2)
        drop_ack(d)
        send_raw(d, hand_batch(SESSION, 3, ["hello"], count=0))
        a3 = wait_ack(d, 3)
        made_before = os.path.exists(os.path.join(d, "REMOTE", "KEYTBL.BIN"))
        drop_ack(d)
        body = b"hello\r\n"
        send_raw(d, b"RC1 %s 4 1 %04x\r\n" % (SESSION.encode(), sum(body)) + body + b"junk that is not a command\r\n")
        a4 = wait_ack(d, 4)
    finally:
        h.quit()
    want = ("err", (0, "count"))
    ok = bool(a1 and a2 and a3 and a4 and (a1["status"], a1["error"]) == want and (a2["status"], a2["error"]) == want
              and (a3["status"], a3["error"]) == want and not made_before and a4["status"] == "ok")
    return check("count", ok, f"ACKs {[a and (a['status'], a['error']) for a in (a1, a2, a3, a4)]}, "
                              f"KEYTBL.BIN before the last batch: {made_before}")


def onstart_case(work, tools, check):
    """CMD.TXT seq 9 on the card before boot: no ACK for it and nothing run; a later seq 10 runs"""
    os.makedirs(work, exist_ok=True)
    h, d, why = boot_remote(work, tools, {"CMD.TXT": remote.make_batch(SESSION, 9, ["hello"])})
    try:
        if why:
            return check("onstart", False, why)
        settle(3)
        early = read_ack(d)
        made_early = os.path.exists(os.path.join(d, "REMOTE", "KEYTBL.BIN"))
        send_raw(d, remote.make_batch(SESSION, 10, ["hello"]))
        a10 = wait_ack(d, 10)
    finally:
        h.quit()
    ok = early is None and not made_early and bool(a10 and a10["ok"])
    return check("onstart", ok, f"ACK before seq 10: {early}, KEYTBL.BIN before seq 10: {made_early}, "
                                f"seq 10 ACK {a10 and a10['status']}")


def long_case(work, tools, check):
    """a batch of 250 lines (5,500 bytes, three reads): count and sum hold over all of it, so the first command, which
    is unknown, is what fails, not the header"""
    os.makedirs(work, exist_ok=True)
    h, d, why = boot_remote(work, tools)
    try:
        if why:
            return check("long", False, why)
        data = remote.make_batch(SESSION, 1, ["nope" + "x" * 16] * 250)
        send_raw(d, data)
        a = wait_ack(d, 1)
    finally:
        h.quit()
    ok = bool(a and (a["status"], a["error"]) == ("err", (1, "unknown")))
    return check("long", ok, f"{len(data)} byte batch, ACK {a and (a['status'], a['error'])}")


def ackretry_case(work, tools, check):
    """ACK.TMP is a folder, so the ACK cannot be written: the batch is not run again while the accessory retries, and
    the same ACK arrives once the folder is gone"""
    os.makedirs(work, exist_ok=True)
    h, d, why = boot_remote(work, tools, {})
    try:
        if why:
            return check("ackretry", False, why)
        os.mkdir(os.path.join(d, "REMOTE", "ACK.TMP"))
        send_raw(d, remote.make_batch(SESSION, 1, ["hello"]))
        settle(4)
        blocked = read_ack(d)
        os.rmdir(os.path.join(d, "REMOTE", "ACK.TMP"))
        a = wait_ack(d, 1)
        settle(2)
        runs = count_in_trace(work, b'Fcreate("D:\\REMOTE\\KEYTBL.BIN"')
    finally:
        h.quit()
    ok = blocked is None and bool(a and a["ok"] and a["version"]) and runs == 1
    return check("ackretry", ok, f"ACK while ACK.TMP was a folder: {blocked}, then {a and a['status']}, "
                                 f"KEYTBL.BIN created {runs} time(s)")


def neo_pixels(path):
    """Hatari's .neo screenshot (128-byte header: flag word, resolution word, 16 palette words, ...; then the 32,000
    screen bytes) -> (resolution, [16 palette words], bytes of the screen)"""
    with open(path, "rb") as f:
        n = f.read()
    if len(n) != 128 + 32000:
        raise ValueError(f"{path} is {len(n)} bytes, not a .neo screenshot")
    return int.from_bytes(n[2:4], "big"), [int.from_bytes(n[4 + 2 * i:6 + 2 * i], "big") for i in range(16)], n[128:]


def low_pixel(scr, x, y):
    """the colour index at (x, y) of a low resolution screen (four interleaved bitplanes, 160 bytes a line)"""
    off, bit = y * 160 + (x // 16) * 8, 15 - x % 16
    return sum((((scr[off + 2 * p] << 8 | scr[off + 2 * p + 1]) >> bit) & 1) << p for p in range(4))


def hatari_screenshot(h, work):
    """Hatari's own screenshot of the screen, through the fifo -> the .neo path (None if none appears)"""
    shots = os.path.join(work, "shots")
    before = set(os.listdir(shots))
    h.send("hatari-shortcut screenshot")
    got = []
    h.wait_for(lambda: got.extend(sorted(set(os.listdir(shots)) - before)) or got, 10)
    time.sleep(0.5)                                   # the file is complete
    return os.path.join(shots, got[0]) if got else None


def shot_case(work, tools, check):
    """the screen as the accessory saves it equals the screen as Hatari saves it, away from the pointer"""
    import stprobe
    os.makedirs(work, exist_ok=True)
    if os.path.exists(os.path.join(work, "state.json")):
        os.unlink(os.path.join(work, "state.json"))
    h, d, why = boot_remote(work, tools, {"SCREEN.PI": b"\xaa" * 32034, "SCREEN.TMP": b"stale"})
    try:
        if why:
            return check("shot", False, why)
        time.sleep(3)                                 # the desktop is drawn
        ref_path = hatari_screenshot(h, work)
        if ref_path is None:
            return check("shot", False, "Hatari made no screenshot through the fifo")
        r = remote.Remote(remote.Transport(remote.LocalCard(d)), os.path.join(work, "state.json"))
        res = r.send(["shot"], 60)
        screen_pi = os.path.join(d, "REMOTE", "SCREEN.PI")
        pi = open(screen_pi, "rb").read() if os.path.exists(screen_pi) else b""
        png_res = r.shot(os.path.join(work, "out", "shot.png"), 60)
        pi2 = open(screen_pi, "rb").read() if os.path.exists(screen_pi) else b""
        png = open(png_res["png"], "rb").read() if "png" in png_res else b""
    finally:
        h.quit()
    problems = []
    if not res["ok"]:
        return check("shot", False, f"ACK {res}")
    rez, pal, ref = neo_pixels(ref_path)
    if len(pi) != 34 + 32000:
        return check("shot", False, f"SCREEN.PI is {len(pi)} bytes")
    pi_rez, pi_pal, scr = int.from_bytes(pi[:2], "big"), [int.from_bytes(pi[2 + 2 * i:4 + 2 * i], "big") for i in range(16)], pi[34:]
    if (res["rez"], pi_rez, rez) != (0, 0, 0):
        problems.append(f"resolution ACK {res['rez']}, SCREEN.PI {pi_rez}, Hatari {rez}")
    if pi_pal != pal:
        problems.append(f"palette {pi_pal} != Hatari's {pal}")
    mx, my = res["x"], res["y"]
    bad = [(x, y) for y in range(200) for x in range(320)
           if not (abs(x - mx) <= 8 and abs(y - my) <= 8) and low_pixel(scr, x, y) != low_pixel(ref, x, y)]
    if bad:
        problems.append(f"{len(bad)} pixels differ outside the pointer box at ({mx}, {my}), first {bad[:5]}")
    if len({low_pixel(ref, x, y) for y in range(0, 200, 3) for x in range(0, 320, 3)}) < 2:
        problems.append("the reference screen is one flat colour: the comparison proves little")
    left = sorted(set(os.listdir(os.path.join(d, "REMOTE"))) - {"CMD.TXT", "ACK.TXT", "SCREEN.PI"})
    if left:
        problems.append(f"files left in D:\\REMOTE: {left}")
    writes = re.findall(rb"Fwrite\((\d+), (\d+),", open(os.path.join(work, "trace.txt"), "rb").read())
    sizes = [int(n) for _, n in writes]
    if sizes.count(4000) != 16 or any(n > 4000 or n % 2 for n in sizes):          # two shots of 8 chunks each
        problems.append(f"Fwrite sizes {sizes}")
    want_png = stprobe.degas_to_png(pi2)
    if not png_res["ok"] or png != want_png:
        problems.append(f"Remote.shot PNG {png_res.get('error')} {len(png)} bytes, not the reference picture's")
    return check("shot", not problems, "; ".join(problems) or
                 f"SCREEN.PI 32,034 bytes, palette and all pixels but the pointer box at ({mx}, {my}) equal to Hatari's "
                 f"screenshot, PNG equal to degas_to_png of the second SCREEN.PI, Fwrite sizes {sizes}")


CASES = {
    "check": lambda work, tools, check: check_case(work, tools, check, bad=False),
    "check-bad": lambda work, tools, check: check_case(work, tools, check, bad=True),
    "hello": hello_case,
    "once": once_case,
    "badsum": badsum_case,
    "count": count_case,
    "onstart": onstart_case,
    "long": long_case,
    "ackretry": ackretry_case,
    "shot": shot_case,
}
NEEDS = {"check": ("RUNARGS.TOS", "GDBUGS.TOS", "RCCHECK.TOS"), "check-bad": ("RUNARGS.TOS", "GDBUGS.TOS", "RCCHECK.TOS"),
         **{n: ("REMOTE.ACC", "GDSHIM.PRG") for n in ("hello", "once", "badsum", "count", "onstart", "long", "ackretry", "shot")}}
ON_TOS100 = {"hello", "once", "badsum", "count", "onstart", "long", "ackretry", "shot"}


def main(argv):
    args = list(argv[1:])
    home = os.environ.get("ATARI_HOME") or os.path.expanduser("~/atari-st")
    work = os.path.join(home, "build", "remote-test")
    tools = os.path.join(home, "tools")
    for opt in ("--work", "--tools"):
        if opt in args[:-1]:
            i = args.index(opt)
            if opt == "--work":
                work = args[i + 1]
            else:
                tools = args[i + 1]
            del args[i:i + 2]
    work = os.path.abspath(work)
    names = args or list(CASES)
    unknown = [n for n in names if n not in CASES]
    if unknown:
        print(f"FAIL unknown case {', '.join(unknown)} ({', '.join(CASES)})", flush=True)
        return 2
    missing = sorted({t for n in names for t in NEEDS[n] if not os.path.isfile(os.path.join(tools, t))})
    if missing or not shutil.which("hatari") or not os.path.isfile(EMUTOS):
        print(f"FAIL missing {', '.join(missing) + ' in ' + tools if missing else 'hatari and its EmuTOS'}", flush=True)
        return 2
    if ON_TOS100 & set(names) and (rom_crc(tos100_rom()) != TOS100_CRC or not shutil.which("mcopy")):
        print(f"FAIL needs Marc's TOS 1.00 dump (CRC-32 $D331AF30) at {tos100_rom()} ($TOS100) and mtools", flush=True)
        return 2
    results = []

    def check(name, ok, detail):
        results.append(ok)
        print(f"{'PASS' if ok else 'FAIL'} {name}: {detail}", flush=True)
        return ok

    for n in names:
        CASES[n](os.path.join(work, n), tools, check)
    print(f"remote hatari tests: {sum(results)} pass, {len(results) - sum(results)} fail", flush=True)
    return 0 if results and all(results) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
