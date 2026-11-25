#!/usr/bin/env python3
"""test_write_hatari.py [WORKDIR] [TOOLDIR]

Run STWRITE.TOS inside Hatari (EmuTOS, GEMDOS drive C: on a host folder): write
a patterned source image from C: to the floppy image in drive A:, quit Hatari
cleanly so it saves the floppy image, then compare that image with the source
byte for byte and check the program's exit code (RUNARGS.TOS leaves it in
RUNARGS.RC).

WORKDIR defaults to $ATARI_HOME/build/hatari-write-test, TOOLDIR to
$ATARI_HOME/tools. Needs: hatari (its bundled EmuTOS, /usr/share/hatari/tos.img),
and STWRITE.TOS, RUNARGS.TOS and GDBUGS.TOS in TOOLDIR (atari/build.sh TOOLDIR
builds all three; nothing here builds them). No ROM image of a real TOS is needed.

Cases: plain write over a disk of the same geometry (80x2x9, 80x1x9, 80x2x10),
"noverify", the same writes started through GDBUGS.TOS, which refuses the calls
DevOps GEMDRIVE v1.1.0 gets wrong (Fseek, Fread over 4,096 bytes or of an odd
count), a write-protected disk (exit 3, disk unchanged), an image of an
unusable size (exit 2, disk unchanged), an image that ends inside its last
track under GDBUGS (exit 2, disk unchanged: the whole image is read before the
first track is written), and "format", which Hatari cannot do.

Gaps / not covered: the "format" option is NOT tested here. Hatari 2.6.1
rejects the WD1772 Write Track command on raw .ST images (its fdc trace says
"write track not supported"), so Flopfmt fails in the emulator whatever the
caller does; the format case below only checks that this failure ends with
exit 3 and an untouched disk. Formatting needs a real ST and a scratch disk.
Hatari's floppy model also accepts any sector write, so bad media, drive speed
and a real WD1772 are not exercised.
"""
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))


def run_case(work, tools, tag, src_spec, dst_spec, args, protect, want_rc, want_same, bugs=False):
    hd = os.path.join(work, "hd-" + tag)
    src = os.path.join(work, f"src-{tag}.st")
    dst = os.path.join(work, f"dst-{tag}.st")
    before = os.path.join(work, f"dst-{tag}.before")
    shutil.rmtree(hd, ignore_errors=True)
    os.makedirs(hd)
    for name in TOOLS:
        shutil.copy(os.path.join(tools, name), hd)
    mk = ["/usr/bin/python3", "-I", os.path.join(HERE, "mkdisk.py")]
    if src_spec[0] == "raw":
        with open(src, "wb") as f:
            f.write(os.urandom(src_spec[1]))
    elif src_spec[0] == "short":   # a real image with its last 512 bytes cut off
        subprocess.run(mk + [src, "--cyls", str(src_spec[1]), "--sides", str(src_spec[2]), "--spt", str(src_spec[3]), "--pattern"],
                       check=True, capture_output=True)
        os.truncate(src, os.path.getsize(src) - 512)
    else:
        subprocess.run(mk + [src, "--cyls", str(src_spec[0]), "--sides", str(src_spec[1]), "--spt", str(src_spec[2]), "--pattern"],
                       check=True, capture_output=True)
    subprocess.run(mk + [dst, "--cyls", str(dst_spec[0]), "--sides", str(dst_spec[1]), "--spt", str(dst_spec[2])],
                   check=True, capture_output=True)
    shutil.copy(dst, before)
    shutil.copy(src, os.path.join(hd, "STWRITE.ST"))
    with open(os.path.join(hd, "RUNARGS.TXT"), "wb") as f:
        if bugs:
            f.write(("C:\\GDBUGS.TOS\r\nC:\\STWRITE.TOS C:\\STWRITE.ST " + args + "\r\n").encode())
        else:
            f.write(("C:\\STWRITE.TOS\r\nC:\\STWRITE.ST " + args + "\r\n").encode())
    fifo = os.path.join(work, f"fifo-{os.getpid()}-{tag}")
    env = dict(os.environ, HOME=os.path.join(work, "home"), SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
    cmd = ["hatari", "--tos", "/usr/share/hatari/tos.img", "--machine", "st", "--memsize", "1", "--monitor", "rgb",
           "--tos-res", "med", "--disk-a", dst, "--protect-floppy", protect, "--harddrive", hd,
           "--auto", "C:\\RUNARGS.TOS", "--fast-forward", "on", "--fastfdc", "on", "--fast-boot", "on",
           "--sound", "off", "--statusbar", "off", "--confirm-quit", "off", "--cmd-fifo", fifo, "--conout", "2",
           "--log-file", os.path.join(work, f"hatari-{tag}.log"), "--log-level", "info"]
    with open(os.path.join(work, f"hatari-{tag}.out"), "w") as out:
        p = subprocess.Popen(cmd, stdout=out, stderr=subprocess.STDOUT, env=env)
    rc_file = os.path.join(hd, "RUNARGS.RC")
    t0 = time.time()
    while time.time() - t0 < 240 and p.poll() is None:
        if os.path.exists(rc_file) and os.path.getsize(rc_file) > 0:
            break
        time.sleep(0.25)
    time.sleep(0.5)
    if p.poll() is None and os.path.exists(fifo):
        fd = os.open(fifo, os.O_WRONLY | os.O_NONBLOCK)
        os.write(fd, b"hatari-shortcut quit\n")
        os.close(fd)
    try:
        p.wait(20)
    except subprocess.TimeoutExpired:
        p.kill()
        p.wait()
    try:
        os.unlink(fifo)
    except OSError:
        pass
    try:
        with open(rc_file) as f:
            rc = int(f.read().strip())
    except (OSError, ValueError):
        rc = None
    with open(src, "rb") as f:
        s = f.read()
    with open(dst, "rb") as f:
        d = f.read()
    with open(before, "rb") as f:
        b = f.read()
    same = s == d
    untouched = d == b
    ok = rc == want_rc and same == want_same and (want_same or untouched)
    print(f"{'PASS' if ok else 'FAIL'} {tag}: exit {rc} (want {want_rc}), disk equals source: {same} (want {want_same}), "
          f"disk untouched: {untouched}, {time.time() - t0:.0f}s", flush=True)
    return ok


TOOLS = ("STWRITE.TOS", "RUNARGS.TOS", "GDBUGS.TOS")


def main(argv):
    home = os.environ.get("ATARI_HOME") or os.path.expanduser("~/atari-st")
    work = argv[1] if len(argv) > 1 else os.path.join(home, "build", "hatari-write-test")
    tools = argv[2] if len(argv) > 2 else os.path.join(home, "tools")
    missing = [n for n in TOOLS if not os.path.isfile(os.path.join(tools, n))]
    if missing or not shutil.which("hatari") or not os.path.isfile("/usr/share/hatari/tos.img"):
        what = ", ".join(missing) + f" in {tools} (atari/build.sh {tools} builds them)" if missing else "hatari and its EmuTOS"
        print(f"FAIL missing {what}", flush=True)
        return 2
    os.makedirs(os.path.join(work, "home"), exist_ok=True)
    cases = [
        ("plain-80x2x9", (80, 2, 9), (80, 2, 9), "", "off", 0, True),
        ("plain-80x1x9", (80, 1, 9), (80, 1, 9), "", "off", 0, True),
        ("plain-80x2x10", (80, 2, 10), (80, 2, 10), "", "off", 0, True),
        ("noverify", (80, 2, 9), (80, 2, 9), "noverify", "off", 0, True),
        ("gemdrive-80x2x9", (80, 2, 9), (80, 2, 9), "", "off", 0, True, True),
        ("gemdrive-80x2x10", (80, 2, 10), (80, 2, 10), "", "off", 0, True, True),
        ("gemdrive-short", ("short", 80, 2, 9), (80, 2, 9), "tracks=80 sides=2 spt=9", "off", 2, False, True),
        ("protected", (80, 2, 9), (80, 2, 9), "", "on", 3, False),
        ("badsize", ("raw", 500000), (80, 2, 9), "", "off", 2, False),
        ("format-refused-by-hatari", (80, 2, 9), (80, 2, 9), "format", "off", 3, False),
    ]
    results = [run_case(work, tools, *c) for c in cases]
    print(f"hatari write tests: {sum(results)} pass, {len(results) - sum(results)} fail")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
