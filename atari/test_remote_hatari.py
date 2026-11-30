#!/usr/bin/env python3
"""test_remote_hatari.py [CASE...] [--work DIR] [--tools DIR]

Hatari tests of the ST side of ST computer use (spec docs/superpowers/specs/2026-11-26-st-computer-use-design.md).
D: stands for the card's GEMDRIVE folder, so D:\\REMOTE\\ is the card's /REMOTE/. Two set-ups:

- RCCHECK cases: Hatari's bundled EmuTOS with GEMDOS drives C: and D: on two host folders (drives/C, drives/D under
  the case's work folder). Programs are started by RUNARGS.TOS (Hatari's --auto passes no command line) through
  GDBUGS.TOS, which refuses the GEMDOS calls DevOps GEMDRIVE v1.1.0 gets wrong (Fseek, Fread over 4,096 bytes or of
  an odd count).
- REMOTE.ACC cases: TOS 1.00 or 1.04 in low resolution, booting from a floppy image A: built with
  scripts/stdisk.py (FLOPPY: REMOTE.ACC and DESKTOP.INF, from atari/remote_desk.inf, in the root, AUTO\\GDSHIM.PRG,
  which keeps the GDBUGS refusals resident; cases using KEYTEST add KEYTEST.PRG to the root), with one GEMDOS drive
  D: on the host folder d/ of the case's work folder. Hatari boots from the floppy (floppy_args). The host side
  writes batches into d/REMOTE with remote.Transport over remote.LocalCard and reads ACK.TXT back. Every GEMDOS
  call is traced to trace.txt. The host starts sending batches once the trace shows the accessory looking for
  D:\\REMOTE\\CMD.TXT.

Boot faults: with an AUTO program on the floppy, TOS 1.00 under Hatari's GEMDOS drive emulation took a bus error
during start-up in about 2% of boots (20 of 1,060 measured 2026-11-26), always before REMOTE.ACC loads, e.g.
"Bus Error reading at address $fa54b200, PC=$fc583a" (GEMDOS following a bad link in its buffer list during the first
Fopen of DESKTOP.INF). It also happens with a helper that installs nothing (10 of 300), never without an AUTO program
(0 of 300), and equally with older and newer accessory builds (1 of 80 each): the fault is in the emulator test
stack (Hatari itself wants TOS 1.04 for GEMDOS drives), not in REMOTE.ACC. boot_remote reads hatari.log after the
wait: faults are reported as BOOTFAULT lines and counted in the summary; a boot that faulted and never reached the
poll is redone once (first boot's logs kept as *.boot1, .boot2, ...) unless REMOTE.ACC was already loaded in that
boot's trace, in which case the accessory could be the cause and the error stands; boot faults alone never fail the run.

A case that raises an exception is reported as FAIL with the exception, and the suite goes on.

Cases (default: all):
  check      RCCHECK.TOS with the host's CHECK.IN (scripts/remote.py CHECK_PATTERN) and a stale CHECK.OUT in
             D:\\REMOTE\\: CHECK.OUT must be replaced with seen=1 big=ok (parsed by remote.parse_check_out),
             nothing else may be left (RCCHECK writes CHECK.OUT in place, with no CHECK.TMP and no Frename, and
             deletes CHECK.BIG), GDBUGS must have refused nothing, and the exit code must be 0
  check-bad  the same with one byte of CHECK.IN changed: seen=0 and exit code 1
  hello      REMOTE.ACC on TOS 1.00, a stale ACK.TXT and KEYTBL.BIN in D:\\REMOTE\\, batch seq 1 "hello": ACK.TXT
             must become "RC1 <session> 1 ok <x> <y> 0" plus "V REMOTE 1 rom=d331af30 inject=rom menu=<0-5>
             shift=<2 hex> buttons=0", KEYTBL.BIN must be 384 bytes whose three 128-byte tables all occur in the ROM
             dump ('a' and 'A' at scancode $1E), nothing but CMD.TXT, ACK.TXT and KEYTBL.BIN may be left, and the
             trace must show GDSHIM.PRG started from A:\\AUTO and kept resident (Ptermres)

  once       the same CMD.TXT bytes written twice (the ACK deleted between): one ACK, one run, no ACK for the copy
  badsum     a wrong sum and a body byte changed: "err", "E 0 sum", nothing run
  count      short, cut, zero-count, oversized and trailing-data batches run nothing
  replay     seq 1, seq 2, then seq 1 again: only two runs, ACK still seq 2; a new session accepts seq 1
  onstart    a valid CMD.TXT (seq 9) on the card before boot: no ACK, nothing run; a later seq 10 runs
  long       a 250-line, 5,500-byte batch: count and sum are checked over all of it (three Freads)
  shot       a stale SCREEN.PI and SCREEN.TMP on the card, then "shot": SCREEN.PI must be 32,034 bytes with Hatari's
             own screenshot (hatari-shortcut screenshot, .neo: Hatari's palette and screen memory) as reference: same
             palette, same pixels outside a 16 x 16 box around the pointer position the ACK reports, a picture that is
             not one flat colour, no SCREEN.TMP left, its Fwrites even and at most 4,000 bytes; then remote.py's
             Remote.shot writes a PNG equal to stprobe.degas_to_png of the SCREEN.PI it fetched
  ackretry   ACK.TMP is a folder, so ACK.TXT cannot be written: the batch runs once, the same ACK arrives later
  range      move 319 199 is on the low resolution screen; click 999 999 l, move 320 10 and move -1 10 answer E 1 range
             and leave the pointer there, move 10 answers E 1 args; hello then shows no button held
  dclick     the floppy also carries KEYTEST.PRG (atari/keytest.c). A double-click on the A: icon (the topmost icon
             image on the accessory's screenshot: DESKTOP.INF puts A: in the first row) must open the A: window with
             its frame exactly where remote_desk.inf's first #W line puts it; then a double-click on KEYTEST.PRG's
             icon in it must start KEYTEST (D:\\KEYTEST.TXT starts with START). KEYTEST.PRG's icon is found on the
             accessory's screenshot: the window lists A:'s root by name (AUTO, DESKTOP.INF, KEYTEST.PRG,
             REMOTE.ACC), so it is the third of the four icon images in the window, and the screenshot must agree:
             the second and fourth images the same picture (documents), the third unlike the first two
  click      KEYTEST started as in dclick, then click 100 120 l: KEYTEST.TXT gets the line B 100 120 1 1
  menu       click on the File title (the second word of the menu bar on the accessory's screenshot): more than 200
             pixels under it change on Hatari's screenshot (the accessory's own shot waits while the open menu holds
             the screen); click 200 150 l closes the menu: the accessory's next shot shows those pixels as before
  drag       drag the A: window's title bar by +40, +20, alone in its batch: its ACK puts the pointer exactly at the
             drag's end; the frame moves 20 lines down and to x + 40 rounded to the nearest multiple of 16 (the
             desktop keeps window x positions there), and is gone from where it was
  release    down l alone in a batch, then hello: buttons=0; down l then move 999 0 (E 2 range), then hello: buttons=0
  twoclick   two "click" commands on the A: icon in one batch: the icon is selected and no window opens (two single
             clicks, not a double-click); then down l and dclick on the icon in one batch: the window opens
  heldshot   down l then shot: E 2 held, no SCREEN.PI or SCREEN.TMP written, then hello: buttons=0
  shot-lock  injected BEG_UPDATE and END_UPDATE failures produce E 1 screen; the next shot can take a fresh lock
  rom-mouse  Alt+Home and Alt+Insert leave both buttons up after success, errors and explicit breaks with Ctrl down
  type       KEYTEST started as in dclick, then host status and type: exact TOS key words for Hello, ST!+*() and Return,
             including repeated input in real time to measure keyboard pacing
  type-caps  physical Caps Lock on, then the host types aB1 and the accessory leaves Caps Lock on
  keyfull    KEYTEST started as in dclick: an 80-make burst gives E 64 full; 63 keys arrive and a later tap works.
             A full queue still allows modifier edges, ordinary breaks and Alt+Up, then refuses a character tap.
  tos104     TOS 1.04 reports a different CRC and inject=ring. KEYTEST records unshifted and shifted taps and a
             mouse click. A Shift edge is accepted without a key word, and the full ring accepts taps after draining.
  held       Shift down alone, on a failed batch, and before shot: no Shift stays held and shot refuses the key
  wait       at normal Hatari speed, wait 1000 adds about one second to the ACK; invalid delays give E <i> args

--work defaults to $ATARI_HOME/build/remote-test, --tools to $ATARI_HOME/tools. Needs hatari and the tools each
case names in NEEDS (atari/build.sh TOOLDIR runargs gdbugs rccheck remote gdshim keytest). The RCCHECK cases use
/usr/share/hatari/tos.img. The REMOTE.ACC cases need mtools and Marc's TOS 1.00 dump (CRC-32 $D331AF30) from
$TOS100 or $ATARI_HOME/roms/tos100-own-1040st-20261025.img. The tos104 case uses $TOS104 or
/data/retro/roms/tos104us.img and reports FAIL if that ROM is absent. Hatari runs the accessory cases without
--fast-boot, which patches the ROM in memory and so changes the CRC the accessory checks.

Gaps / not covered: the cause of the boot fault was not narrowed further (not tried: without the D: drive emulation,
with a non-resident AUTO program); Marc's real boot floppy has no AUTO folder. The retry path is tested only with
fakes, since the fault cannot be forced. EmuTOS and Hatari's GEMDOS drive stand in for TOS 1.00 and the cartridge's GEMDRIVE; GDBUGS and
GDSHIM reproduce only the refusals, none of GEMDRIVE's other behavior, and nothing here limits writes to 4,000 bytes.
Hatari warns that its GEMDOS drive is not complete for TOS before 1.04; the calls REMOTE.ACC makes (Fopen, Fread,
Fcreate, Fwrite, Fclose, Fdelete, Frename) worked. The hello case does not prove the GDSHIM refusals fire (only that
GDSHIM stayed resident), and does not look at the Desk menu on screen (menu_register's answer stands for it). The
write_ms and read_ms RCCHECK reports here are emulated time (fast-forward), not the card's speed. The host's side of
the transport over the cartridge (remote.py check, check --upload) is not run here: no cartridge is contacted.
The shot case runs in low resolution only, on the desktop (mostly one colour), and never has a program hold wind_update, so
the blocking wait is not exercised; Hatari's .neo reference is the screen memory and palette Hatari holds. The mouse
cases run in low resolution only and use the left button only; the drag case checks the pointer's end point in the
drag's ACK and the window's place only to the desktop's 16-pixel rounding in x; the menu case opens one title only and
selects no item; the double-click timing is Hatari's default AES double-click rate.
"""
import contextlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import zlib
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
import remote  # noqa: E402

EMUTOS = "/usr/share/hatari/tos.img"


class Hatari:
    """One Hatari run: a 1040ST with 1 MB, the ST's console text in hatari.out, keys through the command fifo.
    tos_args picks the TOS and the drives: emutos_args (the default, EmuTOS with --auto PROGRAM) or floppy_args."""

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
        try:
            os.write(fd, (line + "\n").encode())
        except BaseException:
            with contextlib.suppress(OSError):    # the write's error is the one that matters
                os.close(fd)
            raise
        os.close(fd)

    def deliver(self, line):
        """send(), but False when the line could not be delivered (the FIFO cannot be opened or written); an error
        from closing the descriptor after a successful write propagates."""
        try:
            fd = os.open(self.fifo, os.O_WRONLY | os.O_NONBLOCK)
        except OSError:
            return False
        try:
            os.write(fd, (line + "\n").encode())
        except OSError:
            with contextlib.suppress(OSError):
                os.close(fd)
            return False
        except BaseException:
            with contextlib.suppress(OSError):
                os.close(fd)
            raise
        os.close(fd)
        return True

    def key(self, k):
        time.sleep(0.5)
        self.send(f"hatari-event keypress {k}")

    def quit(self):
        """Ask Hatari to quit; end the process and remove the FIFO on every path. A shortcut that cannot be delivered
        terminates the process; any other error propagates after the wait, kill-on-timeout and FIFO removal."""
        try:
            if self.p.poll() is None and os.path.exists(self.fifo):
                if not self.deliver("hatari-shortcut quit"):
                    self.p.terminate()
        finally:
            try:
                try:
                    self.p.wait(20)
                except subprocess.TimeoutExpired:
                    self.p.kill()
                    self.p.wait()
            finally:
                if os.path.exists(self.fifo):
                    os.unlink(self.fifo)


def emutos_args(drives, auto):
    """EmuTOS, medium resolution, GEMDOS drives C: and D: on drives/C and drives/D, --auto PROGRAM"""
    return ["--tos", EMUTOS, "--tos-res", "med", "--harddrive", drives, "--auto", auto, "--fast-boot", "on"]


def floppy_args(work, rom, floppy, d):
    """TOS in low resolution, booting from floppy A:, one GEMDOS drive D: on the host folder d, and a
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


def tos104_rom():
    return os.environ.get("TOS104") or "/data/retro/roms/tos104us.img"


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


BOOT_FAULT = re.compile(r"Bus Error (reading|writing) at address (\$[0-9a-fA-F]+), PC=(\$[0-9a-fA-F]+)")
RECORDS = []          # (case work folder name, first fault line, "retried" | "restarted itself") per boot fault


def boot_faults(log_text):
    """The "Bus Error ..." lines of a Hatari log, each trimmed to 'Bus Error <reading|writing> at address $X,
    PC=$Y', in order. "N repeats of:" lines are not counted separately."""
    found = []
    for line in log_text.splitlines():
        if re.match(r"\s*\d+ repeats of:", line):
            continue
        m = BOOT_FAULT.search(line)
        if m:
            found.append(f"Bus Error {m.group(1)} at address {m.group(2)}, PC={m.group(3)}")
    return found


def read_log_faults(work):
    try:
        with open(os.path.join(work, "hatari.log"), "rb") as f:
            return boot_faults(f.read().decode("latin-1"))
    except OSError:
        return []


def boot_remote_once(work, tools, rd_files, img, rom):
    d = os.path.join(work, "d")
    shutil.rmtree(d, ignore_errors=True)
    rd = os.path.join(d, "REMOTE")
    os.makedirs(rd)
    for name, data in (rd_files or {}).items():
        with open(os.path.join(rd, name), "wb") as f:
            f.write(data)
    trace = os.path.join(work, "trace.txt")
    if os.path.exists(trace):
        os.unlink(trace)
    h = Hatari(work, tos_args=floppy_args(work, rom or tos100_rom(), img, d))
    if not h.wait_for(lambda: trace_has(trace, b'Fopen("D:\\REMOTE\\CMD.TXT"'), 90):
        return h, d, f"REMOTE.ACC never looked for D:\\REMOTE\\CMD.TXT; trace ends {tail(trace)!r}"
    return h, d, None


def keep_boot_evidence(work):
    """Rename hatari.log, trace.txt and hatari.out to <name>.boot<N>, N the first number none of them has yet."""
    names = ("hatari.log", "trace.txt", "hatari.out")
    n = 1
    while any(os.path.exists(os.path.join(work, f"{name}.boot{n}")) for name in names):
        n += 1
    for name in names:
        src = os.path.join(work, name)
        if os.path.exists(src):
            os.replace(src, f"{src}.boot{n}")
    return n


def give_up(h, work, why):
    """Stop the failed boot's Hatari, keep its files under the next unused .boot<N> and name them in the error."""
    problem = ""
    try:
        h.quit()
    except Exception as e:                        # the evidence is archived and the error reported whatever this did
        problem = f"; Hatari shutdown: {e}"
    n = keep_boot_evidence(work)
    return f"{why}; evidence kept as *.boot{n}{problem}"


def boot_remote(work, tools, rd_files=None, extra=(), rom=None):
    """D: (host folder work/d) with an empty REMOTE folder plus rd_files {name: bytes}, the test floppy, and Hatari
    booted on the supplied ROM (default TOS 1.00) until REMOTE.ACC's first look for D:\\REMOTE\\CMD.TXT shows in
    the GEMDOS trace.
    TOS 1.00 under Hatari's GEMDOS drive sometimes takes a bus error during start-up (see the module docstring).
    Every boot's hatari.log is read and its first fault goes into RECORDS. A boot that never reached the poll after
    a fault is redone once with the same floppy image and rd_files, but only when the accessory cannot be the cause:
    its trace shows no load of REMOTE.ACC (Pexec(3, "REMOTE.ACC"). If REMOTE.ACC was loaded and the boot still
    never polled there is no retry: the error is returned and the fault is recorded as "after REMOTE.ACC was
    loaded, not retried". Every boot given up on has its files kept as *.boot<N> (next unused N, never overwritten),
    and the returned error names the suffix; a successful boot keeps the plain names.
    -> (Hatari, D: host path, None) or (Hatari, D: host path, what went wrong)."""
    img = make_floppy(work, tools, extra)
    case = os.path.basename(work.rstrip(os.sep))
    h, d, why = boot_remote_once(work, tools, rd_files, img, rom)
    faults = read_log_faults(work)
    if why is None:
        if faults:
            RECORDS.append((case, faults[0], "restarted itself"))
        return h, d, why
    if not faults:
        return h, d, give_up(h, work, why)
    if trace_has(os.path.join(work, "trace.txt"), b'Pexec(3, "REMOTE.ACC"'):
        RECORDS.append((case, faults[0], "after REMOTE.ACC was loaded, not retried"))
        return h, d, give_up(h, work, why)
    RECORDS.append((case, faults[0], "retried"))
    give_up(h, work, why)
    h, d, why = boot_remote_once(work, tools, rd_files, img, rom)
    faults = read_log_faults(work)
    if faults:
        RECORDS.append((case, faults[0], "retry boot restarted itself" if why is None else "retry boot failed"))
    if why is not None:
        why = give_up(h, work, why)
    return h, d, why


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
        data[data.index(b"hello")] ^= 0x01                 # a command byte changed after the sum was made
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
    """Only the declared CRLF lines and an optional pad may follow the header. Refused batches never run hello."""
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
        drop_ack(d)
        body = b"hello\r\n"
        trailing = b"junk that is not a command\r\n "
        send_raw(d, b"RC1 %s 4 1 %04x\r\n" % (SESSION.encode(), sum(body)) + body + trailing)
        a4 = wait_ack(d, 4)
        send_raw(d, b"RC1 %s 5 1 %04x\r\n" % (SESSION.encode(), sum(body + trailing)) + body + trailing)
        a5 = wait_ack(d, 5)
        # Make an otherwise valid 6,000-byte prefix, then append two more bytes.
        prefix = b"RC1 %s 6 2 %04x\r\n" % (SESSION.encode(), sum(body + b"wait 1\r\n")) + body + b"wait 1\r\n"
        oversized_body = body + b"wait 1" + b" " * (6000 - len(prefix)) + b"\r\n"
        send_raw(d, b"RC1 %s 6 2 %04x\r\n" % (SESSION.encode(), sum(oversized_body) & 0xffff) + oversized_body + b"  ")
        a6 = wait_ack(d, 6)
        malformed = b"hello\n"
        send_raw(d, b"RC1 %s 7 1 %04x\r\n" % (SESSION.encode(), sum(malformed)) + malformed)
        a7 = wait_ack(d, 7)
        double_pad = body + b"  "
        send_raw(d, b"RC1 %s 8 1 %04x\r\n" % (SESSION.encode(), sum(double_pad)) + double_pad)
        a8 = wait_ack(d, 8)
        limit = (b"RC1 %s 9 2 %04x\r\n" % (SESSION.encode(), sum(oversized_body) & 0xffff)) + oversized_body
        runs = count_in_trace(work, b'Fcreate("D:\\REMOTE\\KEYTBL.BIN"')
        send_raw(d, limit)
        a9 = wait_ack(d, 9)
    finally:
        h.quit()
    errors = [a and a["error"] for a in (a1, a2, a3, a4, a5, a6, a7, a8)]
    return check("count", errors == [(0, k) for k in ("count", "count", "count", "sum", "count", "count", "count", "count")]
                 and runs == 0 and len(limit) == 6000 and bool(a9 and a9["ok"]),
                 f"ACK errors {errors}, refused hello runs {runs}, {len(limit)}-byte ACK {a9 and a9['status']}")


def replay_case(work, tools, check):
    h, d, why = boot_remote(work, tools)
    try:
        if why:
            return check("replay", False, why)
        first = remote.make_batch(SESSION, 1, ["hello"])
        send_raw(d, first)
        a1 = wait_ack(d, 1)
        send_raw(d, remote.make_batch(SESSION, 2, ["hello"]))
        a2 = wait_ack(d, 2)
        send_raw(d, first)
        settle(3)
        replay = read_ack(d)
        runs = count_in_trace(work, b'Fcreate("D:\\REMOTE\\KEYTBL.BIN"')
        other = "5e55a002"
        send_raw(d, remote.make_batch(other, 1, ["hello"]))
        new = wait_ack(d, 1, session=other)
    finally:
        h.quit()
    return check("replay", bool(a1 and a1["ok"] and a2 and a2["ok"] and replay == a2 and runs == 2 and new and new["ok"]),
                 f"after replay ACK seq {replay and replay['seq']}, hello runs {runs}, new session ACK {new and new['status']}")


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


# ---- mouse cases

def screen_pi(d):
    """D:\\REMOTE\\SCREEN.PI -> ([16 palette words], 32,000 screen bytes), or None"""
    try:
        with open(os.path.join(d, "REMOTE", "SCREEN.PI"), "rb") as f:
            pi = f.read()
    except FileNotFoundError:
        return None
    if len(pi) != 34 + 32000:
        return None
    return [int.from_bytes(pi[2 + 2 * i:4 + 2 * i], "big") for i in range(16)], pi[34:]


def take_shot(r, d):
    """the accessory's own screenshot: (ACK, ([palette], screen)) or (ACK, None)"""
    a = r.send(["shot"], 60)
    return a, (screen_pi(d) if a["ok"] else None)


def is_black(pal, scr, x, y):
    return pal[low_pixel(scr, x, y)] & 0x777 == 0


def blobs(pal, scr, x0, y0, x1, y1, lo=16, hi=48):
    """the 8-connected black areas inside [x0, x1) x [y0, y1) whose width and height are both lo..hi pixels (icon
    images; label glyphs, frames and slider bars fall outside that size) -> [(bx0, by0, bx1, by1, mask)], left to
    right then top to bottom; mask is the frozenset of black (x, y) relative to (bx0, by0)"""
    black = {(x, y) for y in range(y0, y1) for x in range(x0, x1) if is_black(pal, scr, x, y)}
    out, seen = [], set()
    for p in sorted(black, key=lambda q: (q[1], q[0])):
        if p in seen:
            continue
        part, todo = [], [p]
        seen.add(p)
        while todo:
            x, y = todo.pop()
            part.append((x, y))
            for q in ((x + dx, y + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)):
                if q in black and q not in seen:
                    seen.add(q)
                    todo.append(q)
        xs, ys = [q[0] for q in part], [q[1] for q in part]
        bx0, by0, bx1, by1 = min(xs), min(ys), max(xs) + 1, max(ys) + 1
        if lo <= bx1 - bx0 <= hi and lo <= by1 - by0 <= hi:
            out.append((bx0, by0, bx1, by1, frozenset((x - bx0, y - by0) for x, y in part)))
    return sorted(out, key=lambda b: (b[0], b[1]))


def centre(b):
    return (b[0] + b[2]) // 2, (b[1] + b[3]) // 2


def inf_window():
    """the first window of atari/remote_desk.inf ("#W <h slider> <v slider> <x> <y> <w> <h> ..." in 8-pixel character
    cells, hex) -> (x, y, w, h) in pixels. Its x is a multiple of 16 on purpose: the desktop moves a window's x to the
    nearest multiple of 16 (seen in Hatari: x 8 opened at 16; windows dragged to x 56, 52 and 79 landed at 64, 48 and
    80)."""
    with open(os.path.join(HERE, "remote_desk.inf"), "rb") as f:
        for line in f.read().decode("latin-1").splitlines():
            if line.startswith("#W "):
                x, y, w, h = (int(v, 16) * 8 for v in line.split()[3:7])
                return x, y, w, h
    raise ValueError("remote_desk.inf has no #W line")


def frame_at(pal, scr, x, y, w, h):
    """a window frame with its top left corner on the screen: black rows y and y + h - 1 over x .. x + w - 1, black
    columns x and x + w - 1 over y .. y + h - 1, as far as they are on the screen (TOS lets a window hang off the
    right and bottom edges)"""
    if not (0 <= x < 320 and 0 <= y < 200):
        return False
    xs, ys = range(x, min(x + w, 320)), range(y, min(y + h, 200))
    return (all(is_black(pal, scr, i, y) for i in xs) and all(is_black(pal, scr, x, j) for j in ys)
            and (y + h > 200 or all(is_black(pal, scr, i, y + h - 1) for i in xs))
            and (x + w > 320 or all(is_black(pal, scr, x + w - 1, j) for j in ys)))


PARK = (300, 195)                                 # the pointer's place while a screenshot is taken: desktop, no icon


def open_a_window(r, d, check, name, bounds=None):
    """double-click the A: icon (DESKTOP.INF puts it in the desktop's first row, first column, so it is the topmost
    icon image on the accessory's screenshot) and check, on the next screenshot, that the A: window's frame is where
    DESKTOP.INF's first #W line puts it (or at the supplied bounds) -> (x, y, w, h, [palette], screen) or None
    (check already failed)"""
    a, shot = take_shot(r, d)
    if shot is None:
        check(name, False, f"first shot failed: {a}")
        return None
    icons = blobs(*shot, 0, 11, 320, 200)
    if not icons:
        check(name, False, "no icon on the desktop screenshot")
        return None
    top = min(icons, key=lambda b: (b[1], b[0]))
    ax, ay = centre(top)
    a = r.send([f"dclick {ax} {ay}", f"move {PARK[0]} {PARK[1]}"], 60)
    if not a["ok"]:
        check(name, False, f"dclick on the A: icon at ({ax}, {ay}): {a}")
        return None
    time.sleep(2)                                 # the window is drawn
    a, shot = take_shot(r, d)
    try:
        wx, wy, ww, wh = bounds if bounds is not None else inf_window()
    except (OSError, ValueError) as e:
        check(name, False, f"could not read the A: window position: {e}")
        return None
    if shot is None or not frame_at(*shot, wx, wy, ww, wh):
        check(name, False, f"no A: window frame at {(wx, wy, ww, wh)} after the dclick at ({ax}, {ay}): {a}")
        return None
    return wx, wy, ww, wh, shot[0], shot[1]


def start_keytest(r, d, check, name, bounds=None):
    """open the A: window, find KEYTEST.PRG's icon in it and double-click that; -> None when KEYTEST.TXT starts with
    START, else check already failed (False). The window lists A:'s root by name: AUTO, DESKTOP.INF, KEYTEST.PRG,
    REMOTE.ACC, so KEYTEST.PRG is the third icon image from the left; the screenshot must agree: four icon images in
    the window, the second and fourth the same picture (two documents), the third unlike both of the first two (an
    application, not a folder or a document)."""
    got = open_a_window(r, d, check, name, bounds)
    if got is None:
        return False
    wx, wy, ww, wh, pal, scr = got
    icons = blobs(pal, scr, wx + 1, wy + 1, wx + ww - 1, wy + wh - 1)
    if len(icons) != 4 or icons[1][4] != icons[3][4] or icons[2][4] in (icons[0][4], icons[1][4]) \
            or icons[0][4] == icons[1][4]:
        return check(name, False, f"the A: window does not show folder, document, application, document: "
                                  f"{[(b[:4], len(b[4])) for b in icons]}")
    kx, ky = centre(icons[2])
    a = r.send([f"dclick {kx} {ky}"], 60)
    kt = os.path.join(d, "KEYTEST.TXT")
    started = a["ok"] and wait_file(kt, lambda b: b.startswith(b"START"), 60)
    if not started:
        return check(name, False, f"dclick on KEYTEST.PRG's icon at ({kx}, {ky}): ACK {a}, KEYTEST.TXT "
                                  f"{tail(kt)!r}")
    return None


def wait_file(path, pred, seconds):
    t0 = time.time()
    while time.time() - t0 < seconds:
        try:
            with open(path, "rb") as f:
                if pred(f.read()):
                    return True
        except FileNotFoundError:
            pass
        time.sleep(0.2)
    return False


KEYTEST_FLOPPY = [("KEYTEST.PRG", "/", "KEYTEST.PRG")]


def mouse_boot(work, tools, extra=(), rom=None):
    os.makedirs(work, exist_ok=True)
    st = os.path.join(work, "state.json")
    if os.path.exists(st):
        os.unlink(st)
    h, d, why = boot_remote(work, tools, extra=extra, rom=rom)
    if why is None:
        time.sleep(3)                             # the desktop is drawn
    return h, d, why, remote.Remote(remote.Transport(remote.LocalCard(d)), st)


def range_case(work, tools, check):
    """click 999 999 l: E 1 range and nothing sent (the pointer stays, no button); the screen edges 319, 199 are in,
    320 and -1 are out; a malformed move is E 1 args"""
    h, d, why, r = mouse_boot(work, tools)
    try:
        if why:
            return check("range", False, why)
        a0 = r.send(["move 319 199"], 60)
        a1 = r.send(["click 999 999 l"], 60)
        a2 = r.send(["move 320 10"], 60)
        a3 = r.send(["move -1 10"], 60)
        a4 = r.send(["move 10"], 60)
        a5 = r.send(["hello"], 60)
    finally:
        h.quit()
    got = [(a["status"], a["error"], a["x"], a["y"]) if "x" in a else a for a in (a0, a1, a2, a3, a4)]
    want = [("ok", None, 319, 199), ("err", (1, "range"), 319, 199), ("err", (1, "range"), 319, 199),
            ("err", (1, "range"), 319, 199), ("err", (1, "args"), 319, 199)]
    buttons = (a5.get("version") or {}).get("buttons")
    return check("range", got == want and buttons == "0", f"ACKs (status, error, x, y) {got}, then hello buttons={buttons}")


def dclick_case(work, tools, check):
    """double-click A:'s icon, then KEYTEST.PRG's icon in the window: KEYTEST runs (KEYTEST.TXT starts with START)"""
    h, d, why, r = mouse_boot(work, tools, KEYTEST_FLOPPY)
    try:
        if why:
            return check("dclick", False, why)
        if start_keytest(r, d, check, "dclick") is False:
            return False
    finally:
        h.quit()
    return check("dclick", True, "A: window opened where DESKTOP.INF puts it, KEYTEST.PRG started from its icon")


def click_case(work, tools, check):
    """click 100 120 l while KEYTEST runs: KEYTEST logs the press there, one click: B 100 120 1 1"""
    h, d, why, r = mouse_boot(work, tools, KEYTEST_FLOPPY)
    try:
        if why:
            return check("click", False, why)
        if start_keytest(r, d, check, "click") is False:
            return False
        a = r.send(["click 100 120 l"], 60)
        kt = os.path.join(d, "KEYTEST.TXT")
        seen = wait_file(kt, lambda b: b"B 100 120 1 1" in b, 20)
        log = open(kt, "rb").read() if os.path.exists(kt) else b""
    finally:
        h.quit()
    lines = [x.strip() for x in log.decode("latin-1").splitlines()]
    return check("click", a["ok"] and seen and "B 100 120 1 1" in lines, f"ACK {a.get('status')} {a['error']} at ({a.get('x')}, "
                                                                        f"{a.get('y')}), KEYTEST.TXT {lines}")


def menu_bar_words(pal, scr):
    """the menu bar's titles as (x0, x1) ink runs of rows 0-9, split at gaps of 8 pixels or more"""
    cols = [x for x in range(320) if any(is_black(pal, scr, x, y) != is_black(pal, scr, 319, 5) for y in range(1, 9))]
    words = []
    for x in cols:
        if words and x - words[-1][1] < 8:
            words[-1][1] = x
        else:
            words.append([x, x])
    return [tuple(w) for w in words]


def region_diff(a, b, x0, y0, x1, y1, skip=()):
    """pixels of two low resolution screens that differ inside [x0, x1) x [y0, y1), outside 16 x 16 boxes at skip"""
    return sum(1 for y in range(y0, y1) for x in range(x0, x1)
               if not any(abs(x - sx) <= 8 and abs(y - sy) <= 8 for sx, sy in skip) and low_pixel(a, x, y) != low_pixel(b, x, y))


def menu_case(work, tools, check):
    """click on the File title (the second word of the menu bar on the accessory's screenshot): the rows under the
    title change (Hatari's screenshot: the accessory's own shot waits while the menu holds the screen); a click off
    the menu closes it: the accessory's next shot shows those rows as before"""
    h, d, why, r = mouse_boot(work, tools)
    try:
        if why:
            return check("menu", False, why)
        a0, before = take_shot(r, d)
        words = menu_bar_words(*before) if before else []
        if len(words) < 2:
            return check("menu", False, f"menu bar titles not found: {words}, shot {a0}")
        fx = (words[1][0] + words[1][1]) // 2
        a1 = r.send([f"click {fx} 4 l"], 60)
        time.sleep(2)
        neo = hatari_screenshot(h, work)
        a2 = r.send(["click 200 150 l"], 60)
        a3, after = take_shot(r, d)
    finally:
        h.quit()
    if not (a1["ok"] and a2["ok"] and after and neo):
        return check("menu", False, f"ACKs {a1}, {a2}, shot {a3}, Hatari screenshot {neo}")
    try:
        _, _, opened = neo_pixels(neo)
    except (OSError, ValueError) as e:
        return check("menu", False, f"Hatari's screenshot {neo} cannot be read: {e}")
    box = (words[1][0] - 8, 11, min(320, words[1][0] + 140), 100)
    skip = [(a0["x"], a0["y"]), (a1["x"], a1["y"]), (a3["x"], a3["y"])]
    changed = region_diff(before[1], opened, *box, skip=skip)
    left = region_diff(before[1], after[1], *box, skip=skip)
    return check("menu", changed > 200 and left == 0,
                 f"File title at x {words[1]}: {changed} pixels under it changed with the menu open, {left} differ "
                 f"after the click off it")


def drag_case(work, tools, check):
    """drag the A: window's title bar by +40, +20: the drag's own ACK (the pointer is read after the drag, before
    anything else moves it) must put the pointer exactly at the drag's end; then the frame is found 20 lines lower,
    and at x + 40 rounded to the nearest multiple of 16, since the desktop keeps a window's x on one ((x + 40 + 8) &
    ~15: 16 -> 64; the rounding alone would let a drag of 40 to 55 pixels pass, the ACK does not), and no longer
    where it was"""
    h, d, why, r = mouse_boot(work, tools)
    try:
        if why:
            return check("drag", False, why)
        got = open_a_window(r, d, check, "drag")
        if got is None:
            return False
        wx, wy, ww, wh, _, _ = got
        gx, gy = wx + ww // 2, wy + 5                 # the middle of the title bar
        a = r.send([f"drag {gx} {gy} {gx + 40} {gy + 20}"], 60)
        r.send([f"move {PARK[0]} {PARK[1]}"], 60)
        time.sleep(2)
        a2, shot = take_shot(r, d)
    finally:
        h.quit()
    nx, ny = (wx + 40 + 8) & ~15, wy + 20
    end = (a.get("x"), a.get("y"))
    ok = bool(a["ok"] and end == (gx + 40, gy + 20) and shot and frame_at(*shot, nx, ny, ww, wh)
              and not frame_at(*shot, wx, wy, ww, wh))
    return check("drag", ok, f"drag ({gx}, {gy}) -> ({gx + 40}, {gy + 20}): ACK {a.get('status')} {a['error']} "
                             f"pointer at {end}; frame "
                             f"{(wx, wy)} -> {(nx, ny)} found: {bool(shot and frame_at(*shot, nx, ny, ww, wh))}, "
                             f"old frame gone: {bool(shot and not frame_at(*shot, wx, wy, ww, wh))}")


def release_case(work, tools, check):
    """down l alone in a batch: after its ACK, hello's graf_mkstate shows no button held; the same after a batch that
    presses and then fails (E 2 range)"""
    h, d, why, r = mouse_boot(work, tools)
    try:
        if why:
            return check("release", False, why)
        a1 = r.send(["down l"], 60)
        b1 = r.send(["hello"], 60)
        a2 = r.send(["down l", "move 999 0"], 60)
        b2 = r.send(["hello"], 60)
    finally:
        h.quit()
    held = [(b.get("version") or {}).get("buttons") for b in (b1, b2)]
    ok = a1["ok"] and (a2.get("status"), a2["error"]) == ("err", (2, "range")) and held == ["0", "0"]
    return check("release", ok, f"down l: {a1.get('status')} {a1['error']}, then buttons={held[0]}; down l + move 999 "
                                f"0: {a2.get('status')} {a2['error']}, then buttons={held[1]}")



def twoclick_case(work, tools, check):
    """two click commands at one pixel in one batch stay two single clicks: two clicks on the A: icon select it but
    do not open its window (the desktop opens it only on a double-click); then down l, then dclick on the icon in one
    batch: the held button is released first and the double-click opens the window where DESKTOP.INF puts it"""
    h, d, why, r = mouse_boot(work, tools)
    try:
        if why:
            return check("twoclick", False, why)
        a0, before = take_shot(r, d)
        if before is None:
            return check("twoclick", False, f"first shot failed: {a0}")
        icons = blobs(*before, 0, 11, 320, 200)
        if not icons:
            return check("twoclick", False, f"no icon image on the first screenshot (ACK {a0.get('status')} "
                                            f"{a0['error']}, pointer at ({a0.get('x')}, {a0.get('y')}))")
        top = min(icons, key=lambda b: (b[1], b[0]))
        ax, ay = centre(top)
        a1 = r.send([f"click {ax} {ay} l", f"click {ax} {ay} l", f"move {PARK[0]} {PARK[1]}"], 60)
        time.sleep(2)
        a2, shot1 = take_shot(r, d)
        a3 = r.send([f"move {PARK[0] - 40} {PARK[1] - 40}", "down l", f"dclick {ax} {ay}", f"move {PARK[0]} {PARK[1]}"],
                    60)
        time.sleep(2)
        a4, shot2 = take_shot(r, d)
    finally:
        h.quit()
    wx, wy, ww, wh = inf_window()
    opened1 = bool(shot1 and frame_at(*shot1, wx, wy, ww, wh))
    if not (a1["ok"] and a3["ok"] and shot1 and shot2):
        return check("twoclick", False, f"two clicks at ({ax}, {ay}): window opened {opened1}; ACKs "
                                        f"{a1.get('status')} {a1['error']}, {a3.get('status')} {a3['error']}, shots "
                                        f"{a2.get('status')} {a2['error']}, {a4.get('status')} {a4['error']}")
    opened2 = frame_at(*shot2, wx, wy, ww, wh)
    selected = region_diff(before[1], shot1[1], top[0], top[1], top[2], top[3], skip=[(a0["x"], a0["y"])])
    ok = not opened1 and selected > 0 and opened2
    return check("twoclick", ok, f"two clicks at ({ax}, {ay}): window opened {opened1}, icon pixels changed {selected}"
                                 f" (selected); down l then dclick: window opened {opened2}")


def heldshot_case(work, tools, check):
    """shot while a button is held is refused: down l, shot -> E 2 held, no SCREEN.PI written; hello then shows
    buttons=0"""
    h, d, why, r = mouse_boot(work, tools)
    try:
        if why:
            return check("heldshot", False, why)
        a = r.send(["down l", "shot"], 60)
        b = r.send(["hello"], 60)
    finally:
        h.quit()
    pi = os.path.exists(os.path.join(d, "REMOTE", "SCREEN.PI")) or os.path.exists(os.path.join(d, "REMOTE", "SCREEN.TMP"))
    buttons = (b.get("version") or {}).get("buttons")
    ok = (a.get("status"), a["error"]) == ("err", (2, "held")) and not pi and buttons == "0"
    return check("heldshot", ok, f"down l + shot: {a.get('status')} {a['error']}, screenshot written {pi}, then "
                                 f"hello buttons={buttons}")


def rom_mouse_case(work, tools, check):
    name = "rom-mouse"
    h, d, why, r = mouse_boot(work, tools, KEYTEST_FLOPPY)
    try:
        if why:
            return check(name, False, why)
        if start_keytest(r, d, check, name) is False:
            return False
        outcomes = []
        for i, (sc, suffix) in enumerate((
                ("47", []), ("52", []),
                ("47", ["key 47 u"]), ("52", ["key 38 u", "key 52 u"]),
                ("47", ["bogus"]))):
            # Clear any buttons left by the previous iteration when run against an unfixed accessory.
            r.send(["key 38 d", "key 47 u", "key 52 u"], 10)
            a = r.send(["key 38 d", f"key {sc} d", "key 1D d", *suffix], 10)
            hello = r.send(["hello"], 10)
            target = (170 + 10 * i, 140)
            moved = r.send([f"move {target[0]} {target[1]}"], 10)
            after = r.send(["hello"], 10)
            outcomes.append((a["error"],
                             (hello.get("version") or {}).get("buttons"),
                             (after.get("version") or {}).get("buttons"),
                             (moved.get("x"), moved.get("y"))))
        expected = [(None, "0", "0", (170 + 10 * i, 140)) for i in range(4)] + [((4, "unknown"), "0", "0", (210, 140))]
        return check(name, outcomes == expected, f"batch error, buttons before and after plain move, destination: {outcomes}")
    finally:
        h.quit()


def shot_lock_case(work, tools, check):
    """Link a test-only wrapper around wind_update. The real AES performs all successful lock operations."""
    name = "shot-lock"
    os.makedirs(work, exist_ok=True)
    obj = os.path.join(tools, "obj")
    inputs = [os.path.join(obj, f) for f in ("acc_crt0.o", "remote.o", "aes.o")]
    missing = [f for f in inputs if not os.path.isfile(f)]
    if missing:
        return check(name, False, f"missing accessory link inputs: {missing}")
    shim, shim_obj, elf, binary, acc = (os.path.join(work, f) for f in
                                        ("wind.S", "wind.o", "remote.elf", "remote.bin", "REMOTE.ACC"))
    with open(shim, "w") as f:
        f.write("""
        .text
        .globl __wrap_wind_update
__wrap_wind_update:
        lea     lock_stage(%pc),%a0
        tst.l   4(%sp)
        beq.s   end_update
        cmp.b   #3,(%a0)
        beq.s   refuse                  | previous END failure still owns the real AES lock
        cmp.b   #1,(%a0)
        beq.s   advance_real
        tst.b   (%a0)
        bne.s   real_update
        addq.b  #1,(%a0)
        bra.s   refuse                  | first BEG fails without taking the real lock
end_update:
        cmp.b   #1,(%a0)
        beq.s   refuse                  | no real lock held after a failed BEG
        cmp.b   #2,(%a0)
        bne.s   check_retry
        addq.b  #1,(%a0)
        bra.s   refuse                  | first END fails before releasing the real lock
check_retry:
        cmp.b   #3,(%a0)
        bne.s   real_update
advance_real:
        addq.b  #1,(%a0)
real_update:
        bra.w   __real_wind_update
refuse:
        moveq   #0,%d0
        rts
        .bss
lock_stage:
        .space  1
""")
    for cmd in (
            ["m68k-linux-gnu-gcc", "-m68000", "-mpcrel", "-c", shim, "-o", shim_obj],
            ["m68k-linux-gnu-ld", "-T", os.path.join(HERE, "stimage.ld"), "--wrap=wind_update", "-o", elf, *inputs, shim_obj],
            ["m68k-linux-gnu-objcopy", "-O", "binary", elf, binary],
            [sys.executable, "-I", os.path.join(HERE, "mkprg.py"), elf, binary, acc, "m68k-linux-gnu-nm"]):
        if not shutil.which(cmd[0]):
            return check(name, False, f"missing {cmd[0]}")
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode:
            return check(name, False, f"{cmd[0]} exited {result.returncode}: {result.stderr.strip()}")
    shutil.copyfile(os.path.join(tools, "GDSHIM.PRG"), os.path.join(work, "GDSHIM.PRG"))
    h, d, why, r = mouse_boot(work, work)
    try:
        if why:
            return check(name, False, why)
        status = []
        for _ in range(3):
            a = r.send(["shot"], 10)
            files = [f for f in ("SCREEN.PI", "SCREEN.TMP") if os.path.exists(os.path.join(d, "REMOTE", f))]
            status.append((a["error"], files))
        want = [((1, "screen"), []), ((1, "screen"), []), (None, ["SCREEN.PI"])]
        return check(name, status == want, f"BEG fault, END fault, then recovery: {status}")
    finally:
        h.quit()


def key_words(data):
    return [line.strip() for line in data.decode("latin-1").splitlines() if line.startswith("K ")]


def real_time(h):
    """Disable fast-forward once the desktop is ready. Return a failure detail if the control FIFO is gone."""
    try:
        h.send("hatari-option --fast-forward off")
    except OSError as e:
        return f"could not set Hatari to real time: {e}"
    return None


def type_case(work, tools, check):
    name = "type"
    h, d, why, r = mouse_boot(work, tools, KEYTEST_FLOPPY)
    try:
        if why:
            return check(name, False, why)
        if start_keytest(r, d, check, name) is False:
            return False
        if why := real_time(h):
            return check(name, False, why)
        keytest = os.path.join(d, "KEYTEST.TXT")
        sample = "Hello, ST!+*()\n"
        words = "2348 1265 266c 266c 186f 332c 3920 1f53 1454 0221 0d2b 092a 0a28 0b29 1c0d".split()
        want = [f"K {w}" for w in words] * 9
        durations = []
        with patch.object(remote.card, "open_card", return_value=r.t.card), \
                patch.dict(os.environ, {remote.STATE_ENV: r.state_file}):
            for argv, expected_count in ((["status"], 0), (["type", sample], len(words)),
                                         (["type", sample * 8], len(want))):
                out = io.StringIO()
                t0 = time.monotonic()
                with contextlib.redirect_stdout(out):
                    rc = remote.main(["remote.py", *argv])
                elapsed = time.monotonic() - t0
                if rc:
                    return check(name, False, f"{argv[0]} exit {rc}; {out.getvalue().splitlines()[0:1]}")
                if not expected_count:
                    continue
                if not wait_file(keytest, lambda b: len(key_words(b)) >= expected_count, 4):
                    count = len(key_words(tail(keytest, 3000).encode("latin-1")))
                    return check(name, False, f"expected {expected_count} key words, saw {count}; "
                                              f"ACK took {elapsed:.2f} s; KEYTEST.TXT ends {tail(keytest)!r}")
                durations.append(f"{elapsed:.2f} s")
        got = key_words(tail(keytest, 3000).encode("latin-1"))
        return check(name, got == want, f"KEYTEST words {got[:len(words)]}; {len(got)}/{len(want)} total; "
                                        f"ACK for {len(words)} then {len(want) - len(words)} taps: {', '.join(durations)}"
                                        + (f"; full log {got}" if got != want else ""))
    finally:
        h.quit()


def type_caps_case(work, tools, check):
    name = "type-caps"
    h, d, why, r = mouse_boot(work, tools, KEYTEST_FLOPPY)
    try:
        if why:
            return check(name, False, why)
        if start_keytest(r, d, check, name) is False:
            return False
        h.key("58")  # Hatari's numeric keypress uses the ST scancode, decimal 58 = $3A.
        out = io.StringIO()
        with patch.object(remote.card, "open_card", return_value=r.t.card), \
                patch.dict(os.environ, {remote.STATE_ENV: r.state_file}), contextlib.redirect_stdout(out):
            status = remote.main(["remote.py", "status"])
            if status == 0:
                typed = remote.main(["remote.py", "type", "aB1"])
        if status:
            return check(name, False, f"status exit {status}: {out.getvalue()}")
        if typed:
            return check(name, False, f"type exit {typed}: {out.getvalue()}")
        # Check the worker's initial hello, then check the restored state on a fresh batch.
        initial = json.loads(out.getvalue().splitlines()[0])
        after = r.send(["hello"], 10)
        keytest = os.path.join(d, "KEYTEST.TXT")
        wait_file(keytest, lambda b: len(key_words(b)) >= 3, 5)
        got = key_words(tail(keytest).encode("latin-1"))
        shifts = [(a.get("version") or {}).get("shift", "00") for a in (initial, after)]
        ok = got == ["K 1e61", "K 3042", "K 0231"] and all(int(s, 16) & 0x10 for s in shifts)
        return check(name, ok, f"KEYTEST {got}, shift before/after {shifts}, type exit {typed}")
    finally:
        h.quit()


def keyfull_case(work, tools, check):
    name = "keyfull"
    try:
        h, d, why, r = mouse_boot(work, tools, KEYTEST_FLOPPY)
        try:
            if why:
                return check(name, False, why)
            if start_keytest(r, d, check, name) is False:
                return False
            if why := real_time(h):
                return check(name, False, why)
            version = r.send(["hello"], 10).get("version") or {}
            if version.get("inject") != "rom":
                return check(name, False, f"expected ROM injection, got {version}")

            keytest = os.path.join(d, "KEYTEST.TXT")
            want = []
            full = ["key 1E d"] * 63
            edges = ["key 2A d", "key 1E u", "key 38 d", "key 48 d", "key 48 u", "key 38 u", "tap 30 c"]
            for cmds, refused in ((["key 1E d"] * 80, 64), (full + edges, len(full) + len(edges))):
                ack = r.send(cmds, 10)
                want.extend(["K 1e61"] * 63)
                wait_file(keytest, lambda b: len(key_words(b)) >= len(want), 8)
                got = key_words(tail(keytest, 3000).encode("latin-1"))
                if (ack.get("status"), ack.get("error")) != ("err", (refused, "full")) or got != want:
                    return check(name, False, f"expected E {refused} full and 63 new K 1e61 words; "
                                              f"ACK {ack}, {got[len(want) - 63:]} after the burst ({len(got)} total)")

                ack = r.send(["tap 30", "hello"], 10)
                want.append("K 3062")
                shift = (ack.get("version") or {}).get("shift")
                wait_file(keytest, lambda b: len(key_words(b)) >= len(want), 8)
                got = key_words(tail(keytest, 3000).encode("latin-1"))
                if not ack["ok"] or shift != "00" or got != want:
                    return check(name, False, f"recovery tap ACK {ack}, KEYTEST.TXT ends {tail(keytest)!r}")
            return check(name, True, "E 64 full and E 70 full; 63 exact key words per burst, edges accepted, "
                                     "both recovery taps arrived with shift=00")
        finally:
            h.quit()
    except OSError as e:
        return check(name, False, str(e))


def tos104_case(work, tools, check):
    name = "tos104"
    h, d, why, r = mouse_boot(work, tools, KEYTEST_FLOPPY, rom=tos104_rom())
    try:
        if why:
            return check(name, False, why)
        hello = r.send(["hello"], 10)
        version = hello.get("version") or {}
        crc = version.get("rom", "")
        if not hello["ok"] or not re.fullmatch(r"[0-9a-f]{8}", crc) or int(crc, 16) == TOS100_CRC \
                or version.get("inject") != "ring":
            return check(name, False, f"expected a non-TOS 1.00 CRC and inject=ring; hello ACK {hello}")
        # TOS 1.04 opens A: at a different position with the same DESKTOP.INF.
        if start_keytest(r, d, check, name, bounds=(0, 56, 304, 96)) is False:
            return False
        if why := real_time(h):
            return check(name, False, why)

        keytest = os.path.join(d, "KEYTEST.TXT")
        for cmd in ("tap 1E", "tap 1E s", "key 2A d", "click 100 120 l"):
            ack = r.send([cmd], 10)
            if not ack["ok"]:
                return check(name, False, f"{cmd}: ACK {ack}")
        want = ["K 1e61", "K 1e41"]
        click = wait_file(keytest, lambda b: any(line.rstrip() == b"B 100 120 1 1" for line in b.splitlines()), 8)
        log = tail(keytest)
        if not click or key_words(log.encode("latin-1")) != want:
            return check(name, False, f"expected unshifted and shifted taps, no Shift word, and a click; log {log!r}")

        ack = r.send(["key 1E d"] * 80, 10)
        if (ack.get("status"), ack["error"]) != ("err", (64, "full")):
            return check(name, False, f"expected E 64 full; ACK {ack}")
        want.extend(["K 1e61"] * 63)
        drained = wait_file(keytest, lambda b: len(key_words(b)) >= len(want), 8)
        if not drained:
            return check(name, False, f"timed out draining the ring; KEYTEST.TXT ends {tail(keytest)!r}")

        ack = r.send(["tap 30", "tap 30 s"], 10)
        want.extend(["K 3062", "K 3042"])
        seen = wait_file(keytest, lambda b: len(key_words(b)) >= len(want), 8)
        got = key_words(tail(keytest, 3000).encode("latin-1"))
        if not ack["ok"] or not seen or got != want:
            return check(name, False, f"expected 63 burst words and two recovery taps; ACK {ack}, words {got}")
        return check(name, True, f"rom={crc} inject=ring; K 1e61 and K 1e41, Shift produced no word, click arrived; "
                                 "E 64 full, 63 burst words and both recovery taps arrived")
    finally:
        h.quit()


def held_case(work, tools, check):
    name = "held"
    h, d, why, r = mouse_boot(work, tools)
    try:
        if why:
            return check(name, False, why)
        checks = []
        for cmds, error in ((["key 2A d"], None), (["key 3A d"], None), (["key 2A d", "wait 0"], (2, "args")),
                            (["down l", "key 2A d", "shot"], (3, "held")),
                            (["key 2A d", "shot"], (2, "held"))):
            a = r.send(cmds, 10)
            b = r.send(["hello"], 10)
            version = b.get("version") or {}
            observed = (a.get("status"), a.get("error"), version.get("shift"), version.get("buttons"))
            expected = ("err" if error else "ok", error, "00", "0")
            checks.append(observed)
            if observed != expected:
                return check(name, False, f"{cmds}: {observed}, expected {expected}")
        files = remote.LocalCard(d)
        shot = any(files.stat(f"/REMOTE/{p}") for p in ("SCREEN.PI", "SCREEN.TMP"))
        return check(name, not shot, f"ACKs and following hello shift/buttons: {checks}; screenshot written {shot}")
    finally:
        h.quit()


def wait_case(work, tools, check):
    name = "wait"
    h, d, why, r = mouse_boot(work, tools)
    try:
        if why:
            return check(name, False, why)
        if why := real_time(h):
            return check(name, False, why)
        times = []
        for cmds in (["hello"], ["hello", "wait 1000"]):
            t0 = time.monotonic()
            a = r.send(cmds, 10)
            times.append(time.monotonic() - t0)
            if not a["ok"]:
                return check(name, False, f"{cmds}: {a}")
        for arg in ("0", "5001", "-1", "abc", "1 2", ""):
            a = r.send(["hello", f"wait {arg}"], 10)
            if (a.get("status"), a.get("error")) != ("err", (2, "args")):
                return check(name, False, f"wait {arg!r} should give E 2 args: {a}")
        delta = times[1] - times[0]
        return check(name, 0.70 <= delta <= 1.35,
                     f"baseline {times[0]:.2f} s, wait 1000 {times[1]:.2f} s, difference {delta:.2f} s")
    finally:
        h.quit()


CASES = {
    "check": lambda work, tools, check: check_case(work, tools, check, bad=False),
    "check-bad": lambda work, tools, check: check_case(work, tools, check, bad=True),
    "hello": hello_case,
    "once": once_case,
    "badsum": badsum_case,
    "count": count_case,
    "replay": replay_case,
    "onstart": onstart_case,
    "long": long_case,
    "ackretry": ackretry_case,
    "shot": shot_case,
    "range": range_case,
    "dclick": dclick_case,
    "click": click_case,
    "menu": menu_case,
    "drag": drag_case,
    "release": release_case,
    "twoclick": twoclick_case,
    "heldshot": heldshot_case,
    "shot-lock": shot_lock_case,
    "rom-mouse": rom_mouse_case,
    "type": type_case,
    "type-caps": type_caps_case,
    "keyfull": keyfull_case,
    "tos104": tos104_case,
    "held": held_case,
    "wait": wait_case,
}
NEEDS = {"check": ("RUNARGS.TOS", "GDBUGS.TOS", "RCCHECK.TOS"), "check-bad": ("RUNARGS.TOS", "GDBUGS.TOS", "RCCHECK.TOS"),
         **{n: ("REMOTE.ACC", "GDSHIM.PRG") for n in ("hello", "once", "badsum", "count", "onstart", "long", "ackretry", "shot",
                                                   "range", "menu", "drag", "release", "twoclick", "heldshot", "held",
                                                   "wait", "replay", "shot-lock")},
         **{n: ("REMOTE.ACC", "GDSHIM.PRG", "KEYTEST.PRG")
            for n in ("dclick", "click", "type", "keyfull", "tos104", "rom-mouse", "type-caps")}}
ON_TOS100 = set(CASES) - {"check", "check-bad", "tos104"}


def main(argv):
    RECORDS.clear()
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
    have_hatari = shutil.which("hatari")
    rom = tos100_rom()
    rom_ok = ON_TOS100 & set(names) and rom_crc(rom) == TOS100_CRC
    missing_mtools = [tool for tool in ("mcopy", "mdir", "mlabel", "mmd") if not shutil.which(tool)]
    missing_floppy_inputs = [path for path in (os.path.join(HERE, "remote_desk.inf"),
                                               os.path.join(HERE, "..", "scripts", "stdisk.py"))
                             if not os.path.isfile(path)]
    results = []
    skipped = 0

    def check(name, ok, detail):
        results.append(ok)
        print(f"{'PASS' if ok else 'FAIL'} {name}: {detail}", flush=True)
        return ok

    for n in names:
        if n == "tos104":
            path = tos104_rom()
            try:
                mode = os.stat(path).st_mode
            except FileNotFoundError:
                check(n, False, f"TOS 1.04 ROM is absent at {path} ($TOS104)")
                continue
            except OSError as e:
                check(n, False, f"cannot check TOS 1.04 ROM at {path}: {e}")
                continue
            if not stat.S_ISREG(mode):
                check(n, False, f"TOS 1.04 ROM at {path} is not a regular file")
                continue
        missing = [t for t in NEEDS[n] if not os.path.isfile(os.path.join(tools, t))]
        if missing:
            check(n, False, f"missing {', '.join(missing)} in {tools}")
            continue
        if not have_hatari:
            check(n, False, "hatari is missing")
            continue
        if n in ON_TOS100 and not rom_ok:
            check(n, False, f"needs Marc's TOS 1.00 dump (CRC-32 $D331AF30) at {rom} ($TOS100)")
            continue
        if n in ON_TOS100 or n == "tos104":
            if missing_mtools or missing_floppy_inputs:
                check(n, False, f"missing {', '.join(missing_mtools + missing_floppy_inputs)}")
                continue
        elif not os.path.isfile(EMUTOS):
            check(n, False, f"missing {EMUTOS}")
            continue
        try:
            CASES[n](os.path.join(work, n), tools, check)
        except Exception as e:                    # a case that raises fails; the suite goes on to the next one
            check(n, False, f"the case raised {type(e).__name__}: {e}")
    for case, fault, what in RECORDS:
        print(f"BOOTFAULT {case}: {fault} ({what})", flush=True)
    print(f"remote hatari tests: {sum(results)} pass, {len(results) - sum(results)} fail, {skipped} skip, "
          f"{len(RECORDS)} boot faults", flush=True)
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
