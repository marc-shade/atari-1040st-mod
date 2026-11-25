#!/usr/bin/env python3
"""test_studio_hatari.py [WORKDIR] [TOOLDIR]

Run STUDIO.PRG inside Hatari (its bundled EmuTOS, GEMDOS drives C: and D: on two host folders), started by
RUNARGS.TOS from C:\\, and drive it with key presses through Hatari's command fifo while reading its screen text
(Hatari's --conout 2). One run checks, in order:

  fallback  D:\\STUDIO.INF is empty, so STUDIO must fall back to C:\\STUDIO.INF and show its entry
  check     that entry's folder does not exist: STUDIO must say so and start nothing
  reread    the test then writes a new D:\\STUDIO.INF; after the next key STUDIO must show the new entry
  folder    entry 1 is C:\\MARK2\\RUNARGS.TOS, which reads RUNARGS.TXT from its current folder and writes RUNARGS.RC
            there: it must find them in C:\\MARK2
  restore   Q quits STUDIO; the RUNARGS.TOS that started it then writes its RUNARGS.RC to its own current folder,
            which must be C:\\ again (STUDIO puts the drive and folder back after each program)

WORKDIR defaults to $ATARI_HOME/build/studio-test, TOOLDIR to $ATARI_HOME/tools. Needs: hatari and
/usr/share/hatari/tos.img, and STUDIO.PRG and RUNARGS.TOS in TOOLDIR (atari/build.sh TOOLDIR studio runargs builds
them; nothing here builds them). No ROM image of a real TOS is needed.

Gaps / not covered: STUDIO runs on TOS 1.04 from the STUDIO boot floppy on the real ST, with the Drives Emulator's
GEMDRIVE as D:; here it runs on EmuTOS with Hatari's GEMDOS drives. The S key (restart into the Drives Emulator) and
the countdown are not exercised.
"""
import os
import re
import shutil
import subprocess
import sys
import time

EMUTOS = "/usr/share/hatari/tos.img"
TOOLS = ("STUDIO.PRG", "RUNARGS.TOS")


def main(argv):
    home = os.environ.get("ATARI_HOME") or os.path.expanduser("~/atari-st")
    work = os.path.abspath(argv[1] if len(argv) > 1 else os.path.join(home, "build", "studio-test"))
    tools = argv[2] if len(argv) > 2 else os.path.join(home, "tools")
    missing = [n for n in TOOLS if not os.path.isfile(os.path.join(tools, n))]
    if missing or not shutil.which("hatari") or not os.path.isfile(EMUTOS):
        print(f"FAIL missing {', '.join(missing) + ' in ' + tools if missing else 'hatari and its EmuTOS'}", flush=True)
        return 2
    drives = os.path.join(work, "drives")
    shutil.rmtree(drives, ignore_errors=True)
    c, d = os.path.join(drives, "C"), os.path.join(drives, "D")
    os.makedirs(os.path.join(c, "MARK2"))
    os.makedirs(d)
    os.makedirs(os.path.join(work, "home"), exist_ok=True)
    shutil.copy(os.path.join(tools, "STUDIO.PRG"), c)
    shutil.copy(os.path.join(tools, "RUNARGS.TOS"), c)
    shutil.copy(os.path.join(tools, "RUNARGS.TOS"), os.path.join(c, "MARK2"))

    def write(path, text):
        with open(path, "wb") as f:
            f.write(text.encode("latin-1"))

    write(os.path.join(c, "RUNARGS.TXT"), "C:\\STUDIO.PRG\r\n\r\n")
    write(os.path.join(c, "MARK2", "RUNARGS.TXT"), "C:\\NOPE.TOS\r\n\r\n")   # starts nothing, so it returns -33
    write(os.path.join(c, "STUDIO.INF"), "wait=0\r\nFirst from C=C:\\NOPE\\NOPE.TOS\r\n")
    write(os.path.join(d, "STUDIO.INF"), "")

    fifo = os.path.join(work, f"fifo-{os.getpid()}")
    out_path = os.path.join(work, "hatari.out")
    env = dict(os.environ, HOME=os.path.join(work, "home"), SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
    cmd = ["hatari", "--tos", EMUTOS, "--machine", "st", "--memsize", "1", "--monitor", "rgb", "--tos-res", "med",
           "--harddrive", drives, "--auto", "C:\\RUNARGS.TOS", "--fast-forward", "on", "--fast-boot", "on",
           "--sound", "off", "--statusbar", "off", "--confirm-quit", "off", "--cmd-fifo", fifo, "--conout", "2",
           "--log-file", os.path.join(work, "hatari.log"), "--log-level", "info"]
    with open(out_path, "w") as out:
        p = subprocess.Popen(cmd, stdout=out, stderr=subprocess.STDOUT, env=env)

    def screen():
        with open(out_path, "rb") as f:
            return re.sub(rb"\x1b.", b"", f.read()).decode("latin-1")

    def wait_for(test, seconds=60):
        t0 = time.time()
        while time.time() - t0 < seconds and p.poll() is None:
            if test():
                return True
            time.sleep(0.2)
        return False

    def key(k):
        time.sleep(0.5)
        fd = os.open(fifo, os.O_WRONLY | os.O_NONBLOCK)
        os.write(fd, f"hatari-event keypress {k}\n".encode())
        os.close(fd)

    results = []

    def check(name, ok, detail):
        results.append(ok)
        print(f"{'PASS' if ok else 'FAIL'} {name}: {detail}", flush=True)
        return ok

    try:
        shown = wait_for(lambda: "First from C" in screen() or "has no entries" in screen() or "no STUDIO.INF" in screen())
        if check("fallback", shown and "First from C" in screen(), "C:\\STUDIO.INF's entry shown after an empty D:\\STUDIO.INF"
                 if shown and "First from C" in screen() else f"screen: {screen()[-200:]!r}"):
            mark = len(screen())
            key("1")
            said = wait_for(lambda: "press a key" in screen()[mark:])
            check("check", said and "NOPE" in screen()[mark:], "a missing folder is reported" if said else "no message")
            write(os.path.join(d, "STUDIO.INF"), "wait=0\r\nSecond on D=C:\\MARK2\\RUNARGS.TOS\r\n")
            mark = len(screen())
            key("x")
            if check("reread", wait_for(lambda: "Second on D" in screen()[mark:], 20), "the new D:\\STUDIO.INF shown after the key"):
                key("1")
                rc2 = os.path.join(c, "MARK2", "RUNARGS.RC")
                got = wait_for(lambda: os.path.exists(rc2) and os.path.getsize(rc2) > 0, 30)
                check("folder", got and open(rc2).read().strip() == "-33",
                      "entry 1 ran in C:\\MARK2" if got else "C:\\MARK2\\RUNARGS.RC never written")
                time.sleep(1)
                key("q")
                rc1 = os.path.join(c, "RUNARGS.RC")
                got = wait_for(lambda: os.path.exists(rc1) and os.path.getsize(rc1) > 0, 30)
                check("restore", got and open(rc1).read().strip() == "0" and open(rc2).read().strip() == "-33",
                      "C:\\RUNARGS.RC is STUDIO's exit 0, C:\\MARK2's file untouched" if got else
                      f"C:\\RUNARGS.RC not written; C:\\MARK2\\RUNARGS.RC holds {open(rc2).read().strip() if os.path.exists(rc2) else None!r}")
    finally:
        if p.poll() is None and os.path.exists(fifo):
            fd = os.open(fifo, os.O_WRONLY | os.O_NONBLOCK)
            os.write(fd, b"hatari-shortcut quit\n")
            os.close(fd)
        try:
            p.wait(20)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
        if os.path.exists(fifo):
            os.unlink(fifo)
    want = 5
    print(f"studio hatari tests: {sum(results)} pass, {want - sum(results)} fail", flush=True)
    return 0 if sum(results) == want and all(results) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
