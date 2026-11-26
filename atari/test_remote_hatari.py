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
               "--conout", "2", "--screenshot-dir", os.path.join(work, "shots"), "--screenshot-format", "png",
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


CASES = {
    "check": lambda work, tools, check: check_case(work, tools, check, bad=False),
    "check-bad": lambda work, tools, check: check_case(work, tools, check, bad=True),
    "hello": hello_case,
}
NEEDS = {"check": ("RUNARGS.TOS", "GDBUGS.TOS", "RCCHECK.TOS"), "check-bad": ("RUNARGS.TOS", "GDBUGS.TOS", "RCCHECK.TOS"),
         "hello": ("REMOTE.ACC", "GDSHIM.PRG")}
ON_TOS100 = {"hello"}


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
