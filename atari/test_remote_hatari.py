#!/usr/bin/env python3
"""test_remote_hatari.py [CASE...] [--work DIR] [--tools DIR]

Hatari tests of the ST side of ST computer use (spec docs/superpowers/specs/2026-11-26-st-computer-use-design.md).
Hatari runs its bundled EmuTOS with GEMDOS drives C: and D: on two host folders (drives/C, drives/D under the case's
work folder); D: stands for the card's GEMDRIVE folder, so D:\\REMOTE\\ is the card's /REMOTE/. Programs are started
by RUNARGS.TOS (Hatari's --auto passes no command line) through GDBUGS.TOS, which refuses the GEMDOS calls DevOps
GEMDRIVE v1.1.0 gets wrong (Fseek, Fread over 4,096 bytes or of an odd count).

Cases (default: all):
  check      RCCHECK.TOS with the host's CHECK.IN (scripts/remote.py CHECK_PATTERN) and a stale CHECK.OUT in
             D:\\REMOTE\\: CHECK.OUT must be replaced with seen=1 big=ok (parsed by remote.parse_check_out),
             CHECK.BIG and CHECK.TMP must be gone, GDBUGS must have refused nothing, and the exit code must be 0
  check-bad  the same with one byte of CHECK.IN changed: seen=0 and exit code 1

--work defaults to $ATARI_HOME/build/remote-test, --tools to $ATARI_HOME/tools. Needs hatari and
/usr/share/hatari/tos.img, and RUNARGS.TOS, GDBUGS.TOS and RCCHECK.TOS in the tools folder
(atari/build.sh TOOLDIR runargs gdbugs rccheck; nothing here builds them). No ROM image of a real TOS is needed.

Gaps / not covered: EmuTOS and Hatari's GEMDOS drive stand in for TOS 1.00 and the cartridge's GEMDRIVE; GDBUGS
reproduces only the refusals, none of GEMDRIVE's other behavior, and nothing here limits writes to 4,000 bytes. The
write_ms and read_ms RCCHECK reports here are emulated time (fast-forward), not the card's speed. The host's side of
the transport over the cartridge (remote.py check, check --upload) is not run here: no cartridge is contacted.
"""
import os
import re
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
import remote  # noqa: E402

EMUTOS = "/usr/share/hatari/tos.img"


class Hatari:
    """One Hatari run: EmuTOS, a 1040ST with 1 MB, GEMDOS drives on the subfolders of drives/, --auto PROGRAM, the
    ST's console text in hatari.out, keys through the command fifo."""

    def __init__(self, work, auto):
        self.work = work
        self.drives = os.path.join(work, "drives")
        self.fifo = os.path.join(work, f"fifo-{os.getpid()}")
        self.out_path = os.path.join(work, "hatari.out")
        os.makedirs(os.path.join(work, "home"), exist_ok=True)
        env = dict(os.environ, HOME=os.path.join(work, "home"), SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
        cmd = ["hatari", "--tos", EMUTOS, "--machine", "st", "--memsize", "1", "--monitor", "rgb", "--tos-res", "med",
               "--harddrive", self.drives, "--auto", auto, "--fast-forward", "on", "--fast-boot", "on",
               "--sound", "off", "--statusbar", "off", "--confirm-quit", "off", "--cmd-fifo", self.fifo,
               "--conout", "2", "--log-file", os.path.join(work, "hatari.log"), "--log-level", "info"]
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


CASES = {
    "check": lambda work, tools, check: check_case(work, tools, check, bad=False),
    "check-bad": lambda work, tools, check: check_case(work, tools, check, bad=True),
}
NEEDS = {"check": ("RUNARGS.TOS", "GDBUGS.TOS", "RCCHECK.TOS"), "check-bad": ("RUNARGS.TOS", "GDBUGS.TOS", "RCCHECK.TOS")}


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
