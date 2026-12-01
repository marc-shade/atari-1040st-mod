#!/usr/bin/env python3
"""test_cart_hatari.py [CASE...] [--work DIR] [--tools DIR]

Hatari tests of the emulated SidecarTridge (scripts/cartemu.py, scripts/cartlink.py, emu.py serve --cart): the real
worker against the real Hatari 2.6.1, the real DevOps ST-side image ($ATARI_HOME/cart/devops.rom, never copied into
the repository) and Marc's TOS dumps. Each case gets its own ATARI_HOME under --work (roms/ and cart/ hold links to
the real files) and its own picture folder, so a case never touches Marc's running emulator. Every serve and Hatari
started is recorded; the run ends with a check that none is left.

Cases (default: all):
  tos100, tos104       test_setup_then_g_reaches_desktop under TOS 1.00 (CRC-32 d331af30) or 1.04 (CRC-32 90f4fbff)
  reset100, reset104   test_resets under TOS 1.00 or 1.04
  wipe100, wipe104     test_gemdrive_wiped_by_auto_load under TOS 1.00 or 1.04: assert a reproduced defect
  dlist104             test_d_lists_card_folder under TOS 1.04 (fastload bit set)
  rccheck104           test_rccheck_from_a_passes under TOS 1.04 (fastload bit set)
  runner100, runner104 test_runner_load_exec under TOS 1.00 or 1.04
  run100, run104       test_runner_run_on_tos100_reports_minus_32 under TOS 1.00 or 1.04
  workers100, workers104 test_workers_drive_emulated_runner under TOS 1.00 or 1.04
  dlaunch100, dlaunch104 test_launch_from_d_on_tos100 under TOS 1.00 (a reproduced defect) or 1.04 (the control)
  runload100, runload104 test_load_after_failed_run_on_tos100 under TOS 1.00 (a reproduced defect) or 1.04
test_setup_then_g_reaches_desktop:
  A plain floppy boot (no cartridge) is shot first. Then serve --cart devops --boot floppy: the running event says
  cart.mode "setup"; once the cartridge has seen its first command (the ST's HELLO) the screen is shot: not blank, at
  least 2,000 pixels away from the plain boot's picture, and the title row and P 3.2's two prompt rows are pixel for
  pixel those texts drawn here, independently of the model, with this TOS's own 8x8 font (ink black, paper white), so
  the byte order of the model's framebuffer writes (P 1.6) is checked against what the ST shows. A second shot 2.5 s
  later differs only in the information strip (y 192-199: the countdown). The G key (emu.py tap 22) makes cart.mode
  "gemdrive" and the desktop appears: its menu bar (y 10 one black line across the screen, white rows above it with
  the menu titles in black), its background painted to the bottom right, and two shots 2 s apart equal (the icons
  drawn). Both setup shots and the desktop are kept in --work.
test_resets: serve --cart devops; after the HELLO the o key stops the countdown (o is not emulated: one line, nothing
  else). Warm reset at the setup screen: a new HELLO, the setup screen again (title and prompt rows equal to their
  texts in the TOS font), cart.mode "setup", and G still launches: mode "gemdrive" and the desktop. Warm reset after
  G: a new HELLO, the desktop again with no key, mode "gemdrive". Cold reset after G (Hatari reloads cart.img, which
  serve keeps in step with the cartridge's writes): a new HELLO, the desktop again with no key, mode "gemdrive". No
  cart error event. Each screen is kept in --work.

test_gemdrive_wiped_by_auto_load (lead ruling 15): DLIST.TOS (below) as A:\\AUTO\\DLIST.PRG as built, without the
  fastload bit; serve --cart devops boots from it, G once the HELLO is in. Hatari debugger breakpoints added through
  ATARI_HATARI (wipe_watch) save, from the emulated ST's own memory, $F4000-$F5400 (GEMDRIVE's relocated code on 1 MB)
  at TOS's Pexec(0) of the program and again at its first instruction, the program's basepage, and the 68000's
  exception frame of the first bus error after that. PASS when all of this is seen: that range not all zero before
  the load, all zero at the first instruction, then a bus error (the bombs) and no finished D:\\LIST.TXT. The PASS
  line says it asserts a reproduced defect of DevOps v1.1.0 with that TOS and gives the addresses, the TPA, and the
  fault's address and PC as measured. The cause (task 3 report, finding 1): the cartridge lowers memtop to $F4000
  after GEMDOS built its free memory up to $F8000, so GEMDRIVE lies in the AUTO program's TPA, which TOS clears when
  loading it (TOS 1.00 always; TOS 1.04 unless the PRG fastload bit is set). Not compensated in the model (rulings 2
  and 15). With the bit set, wipe104 fails (GEMDRIVE kept, DLIST runs: the case's red, task 3c report); wipe100 still
  passes (TOS 1.00 ignores the bit).
test_d_lists_card_folder: DLIST.TOS (atari/dlist.c, built into --work by atari/build.sh each run) as
  A:\\AUTO\\DLIST.PRG with the fastload bit set; the card holds DLIST_CARD plus OUT, a link to a folder outside the
  card. LIST.TXT, which DLIST writes to D:, must list DLIST_WANT (short names worked out by hand from P 4.4) and
  nothing else, end the listing with -33, and record the expected results of Dcreate, Dsetpath, Ddelete, Fattrib,
  Fopen, Fseek and Fclose; the other lines (Dfree's numbers, Dgetpath's, Fread's and Fdatime's bytes) are printed for
  the report.
test_rccheck_from_a_passes: an A: image (scripts/stdisk.py) with RCCHECK.TOS (from --tools, default
  /data/retro/build/remote/tools; built with atari/build.sh when absent there) as A:\\AUTO\\RCCHECK.PRG with the
  fastload bit set, scripts/remote.py's CHECK_PATTERN as CHECK.IN and an older RCCHECK's leftover CHECK.TMP in the
  card's REMOTE folder; serve --cart devops boots from it, G once the HELLO is in (lead ruling 1: RCCHECK starts from
  A:, never from D:). CHECK.OUT must appear in the card's REMOTE folder and parse (remote.parse_check_out, line end
  included) with seen=1 and big=ok; CHECK.BIG and CHECK.TMP must be gone; no FRENAME ($0456) frame may have come
  (lead ruling 17: RCCHECK writes CHECK.OUT in place, since the ST never sends a Frename on D:, task 3 finding 2);
  cart.log must hold an FOPEN write frame whose bytes start with D:\\REMOTE\\CHECK.IN and a NUL; no cart error event.
test_runner_load_exec and test_runner_run_on_tos100_reports_minus_32 (runner_session): serve --cart devops from the
  blank floppy, NOP0.TOS (/data/retro/build/nop, the Pterm0 program: exit code 0) at D:\\TOOLS on the card, U once the
  HELLO is in, the runner's DONE_HELLO awaited (emu.py runner adv: hook_vector vbl); requests go through emu.py runner
  (lead ruling 24). load then exec: load 200 with DONE_LOAD's basepage, exec 202, then busy false, last_command
  PEXEC_EXEC and last_path /TOOLS/NOP0.TOS (P 7.3.1), last_exit_code 0, the program still loaded, runner frames
  DONE_HELLO, DONE_LOAD, DONE_EXEC and nothing else. run: 202, then busy false, last_command EXECUTE, last_path
  /TOOLS/NOP0.TOS and last_exit_code -32 under TOS 1.00 (GEMDRIVE turns the runner's Pexec(0) into a mode 6, which TOS
  1.00 does not have, P 4.7; the real ST measured -32 on 2026-11-23) and 0 under TOS 1.04, GEMDRIVE's PEXEC frame
  carrying mode 0, runner frames DONE_HELLO and DONE_EXECUTE. No cart error event and no bus error in any.
test_launch_from_d_on_tos100 (task 7): A:\\DESKTOP.INF is atari/remote_desk.inf (drive D: as the icon CARD), the
  card holds RAN7.TOS (made here: Pterm(7)); after G the desktop is driven by the keyboard's mouse (Alternate + arrows,
  Alternate + Insert; serve's keys op): CARD double-clicked (a D: window: an Fsfirst on D: must follow), RAN7.TOS
  double-clicked, twice. Hatari debugger files (pexec_watch) record each Pexec(0) at the trap and on its return with
  all of RAM, and every Pexec's mode and result at TOS's common exit; GEMDOS's memory lists are read from the dumps
  (MPB). TOS 1.00: each launch's Pexec(0) returns -32 after TOS's exits "mode 5, a basepage" and "mode 6, -32", the
  free memory goes from about 955,000 bytes to 0 with every byte of it owned by the desktop process that called
  Pexec, GEMDRIVE's code is still there, then one bus error writing $0 at PC $FECF48 per launch and either a new
  HELLO (GEM started again) or a halt of the 68000 (serve stops Hatari), which ends the case. TOS 1.04: 7 twice, the
  free memory the same before and after, no fault, no restart. A bus error reading $FFFF8610 at PC $FC9558 before the
  first launch (BOOT_FAULT_104: 2 of 9 such TOS 1.04 boots in task 7, TOS then starts again) is counted as a boot
  fault (BOOTFAULT line), not a failure. Keys are sent only once the cartridge traffic has been quiet for 4 s (quiet):
  sent sooner after a desktop appeared they were followed three times by one more TOS 1.00 start with no fault logged.
test_load_after_failed_run_on_tos100 (lead ruling 26): runner_session's boot with pexec_watch on Pexec mode 5 (the
  calls GEMDRIVE's loader makes); run then load of D:\\TOOLS\\NOP0.TOS. TOS 1.00: the run ends -32 (TOS's exit "mode 6,
  -32"), its Pexec(5) TPA is still allocated with no free memory at the load's Pexec(5), which returns -39, then an
  address error writing $FFFFFFE1 (-39 + 8) at PC $F4D4E (GEMDRIVE stores through Pexec's result as a basepage) and the
  load is never answered (the 68000 then halts: serve stops Hatari). TOS 1.04: the run ends 0, the load gets the run's
  basepage again and answers 200 with it, the free memory at both Pexec(5)s is the same.
dlist104 and rccheck104 (lead ruling 16): the fastload bit on the floppy copies keeps TOS 1.04 from clearing
  GEMDRIVE (see the wipe cases); each PASS line says so, and a pass there does not show that a program without the
  bit (RCCHECK.TOS and DLIST.TOS as built have flags 0) works.
The AUTO boots (auto_boot): a TOS 1.00 boot that took the suite's known bus error at PC $FC583A and never gave its
  result is redone once (BOOTFAULT lines, counted in the summary), as atari/test_remote_hatari.py does; wipe100 is the
  one case left that boots TOS 1.00 with an AUTO program.
Fixed 2026-11-29 (task 3b): on TOS 1.04 the AUTO program often never started. The ST ran on in GEMDRIVE's wait loops
  while the host answered (a frame or more of emulated time each), the timer C interrupt saved its registers there on
  the AUTO process's stack, which lies inside its own basepage, and overwrote p_defdrv; Fsfirst then failed (-34) or
  Pexec returned at once. The ST is now held at each wait loop until its answer is in (cartlink: the hold).
Still there (task 3d, the real firmware plus the real TOS 1.04, no answer latency): GEMDRIVE's trap handler and the
  nested GEMDOS call of its drive test run on that same in-basepage stack, down to $A8D2, and an interrupt (VBL or
  timer C) arriving there writes its frame over basepage cells, in the caught run over GEMDOS's saved-context pointer,
  so GEMDOS returns into ROM and the 68000 halts (or TOS's path code takes a bus error). Rate: 2 in 855 dlist104 runs
  in Hatari. The emulated cartridge is not changed to hide it. The suite recognises it (auto_start_fault): a TOS 1.04
  boot whose result never came, with no GEMDRIVE file command in cart.log, at least one LOCK from GEMDRIVE's RAM copy
  and no cart error event from serve; a bus error line (PC $FC9378, $FC60E0 or none) may or may not be there. Such a
  boot is redone once (AUTOFAULT line, counted in the summary as "AUTO start faults", with the cases they came in);
  if the second boot also gives no result the case fails and the record says "retry failed". The fault in more than
  one case of one suite run fails the run even when every case passed (auto_fault_cap): the known rate does not
  explain it, so the hold (task 3b) is the first thing to check. A TOS 1.04 AUTO program that does not start fails its
  case, unless its boot meets that recognition (or shows the TOS 1.00 boot fault's line, lead ruling 1): then it is
  redone once first, whatever the cause (see Gaps).
The picture folder of each serve (ATARI_EMU_FRAMES) carries the suite's process id, so two suite runs at once do not
  share one.

--work defaults to $ATARI_HOME/build/cart-test. Needs hatari. A case whose TOS image or the cartridge image is absent
is SKIPPED with the reason.

Gaps / not covered: only the colour monitor (low resolution) is exercised; the countdown's end, U, V, X and the keys
that are not emulated are covered by scripts/test_cartemu.py, not here; nothing is checked on the desktop beyond its
menu bar (drive D: has no desktop icon without a DESKTOP.INF that names it). Only 1 MB is run, so the wipe range is
the 1 MB one; nothing here was run on a real ST, so the wipe on hardware is inferred from TOS and the ROM image
behaving the same there. No case runs RCCHECK.TOS or DLIST.TOS without the fastload bit to completion: from
A:\\AUTO they cannot get there on this firmware (wipe cases); a start from the desktop is not run. The AUTO start
fault was measured in Hatari only (not run on a real ST); the $FC60E0 landing of it was not caught under a watch, so
that it is the same mechanism as the $FC9378 one is inferred; the recognition does not check which cell was
overwritten, so a different defect that gives the same log (no file command, a GEMDRIVE LOCK, no cart error) on TOS
1.04 would also be redone once, and counted, and fails the run if there are two. dlaunch and runload (task 7): the
desktop positions (POINTER_START, CARD_ICON, RAN7_ICON) were measured in Hatari with remote_desk.inf and are not
derived; the bombs themselves are not checked on screen (the shots 0.2 s apart in task 7 never caught them), only the
fault lines and the debugger's records; which of restart, restart with an address error, or halt follows a TOS 1.00 launch was not explained (task 7
report); the address-error outcome was seen once (1 of 5 runs on 52413e6), its attribution to a launch is not checked (hatari.log does not say which), and
the split of the other 4 runs was not recorded; TOS's addresses (PEXEC_EXIT, MPB, RUN_100) come from the ROM dumps' disassembly, not from a symbol table.
The spec's acceptance 2 asks that a 100 KB file read back identical: that is shown on the model only
(scripts/test_cartfs.py PathTests.test_read_chunks_reassemble_100k_file, the ST's READ_BUFF loop replayed); no case
here reads a large file through the real GEMDRIVE code in Hatari.
"""
import contextlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(HERE, "..", "scripts")
EMU = os.path.join(SCRIPTS, "emu.py")
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, HERE)
import cartemu  # noqa: E402
import emu  # noqa: E402
import remote  # noqa: E402
from test_emu_hatari import Img, alive, changed, note, wait_until, LEDGER  # noqa: E402
from test_remote_hatari import rom_crc, tos100_rom, tos104_rom, TOS100_CRC  # noqa: E402

TOS104_CRC = 0x90F4FBFF
G_SCANCODE = "22"


def cart_rom():
    home = os.environ.get("ATARI_HOME") or os.path.expanduser("~/atari-st")
    for p in (os.path.join(home, "cart", "devops.rom"), "/data/retro/cart/devops.rom"):
        if os.path.isfile(p):
            return p
    return os.path.join(home, "cart", "devops.rom")


def frames_folder(base, work, name):
    """the picture folder (ATARI_EMU_FRAMES) of one serve: unique per suite process (task 3d: two suite runs at once,
    whose work folders end alike, shared one folder and 7 of 60 failed), uid, work folder and case"""
    return os.path.join(base, f"atari-cart-test-{os.getuid()}-{os.getpid()}-{os.path.basename(work)}-{name}")


class Serve:
    """emu.py serve in its own ATARI_HOME under work; stdout events collected"""

    def __init__(self, work, name, *args, card=None, env=None):
        """card: {path under the card folder: bytes, or None for a folder, or ("link", target)} made before serve
        starts; env: more environment for serve (ATARI_HATARI for a case that adds its own debugger breakpoints)"""
        self.work = os.path.join(work, name)
        os.makedirs(self.work, exist_ok=True)
        self.home = os.path.join(self.work, "home")
        self.card = os.path.join(self.home, "emu", "card")
        for rel, what in (card or {}).items():
            p = os.path.join(self.card, *rel.split("/"))
            os.makedirs(p if what is None else os.path.dirname(p), exist_ok=True)
            if isinstance(what, tuple):
                os.symlink(what[1], p)
            elif what is not None:
                with open(p, "wb") as f:
                    f.write(what)
        for sub, links in (("roms", (("tos100.img", tos100_rom()), ("tos104.img", tos104_rom()))),
                           ("cart", (("devops.rom", cart_rom()),))):
            os.makedirs(os.path.join(self.home, sub), exist_ok=True)
            for n, src in links:
                p = os.path.join(self.home, sub, n)
                if os.path.lexists(p):
                    os.unlink(p)
                if os.path.isfile(src):
                    os.symlink(os.path.abspath(src), p)
        base = "/dev/shm" if os.path.isdir("/dev/shm") else self.work
        self.env = dict(os.environ, ATARI_HOME=self.home,
                        ATARI_EMU_FRAMES=frames_folder(base, work, name),
                        **(env or {}))
        self.run = os.path.join(self.home, "emu", "run")
        self.lines = []
        self.hatari = None
        self.p = subprocess.Popen([sys.executable, EMU, "serve", *args], stdout=subprocess.PIPE,
                                  stderr=open(os.path.join(self.work, "serve.err"), "ab"), env=self.env)
        note(self.p.pid)
        self.t = threading.Thread(target=self._read, daemon=True)
        self.t.start()

    def _read(self):
        with open(os.path.join(self.work, "serve.out"), "a") as log:
            for raw in self.p.stdout:
                log.write(raw.decode())
                log.flush()
                e = json.loads(raw)
                self.lines.append(e)
                if e.get("state") == "running":
                    self.hatari = e["pid"]
                    note(e["pid"])

    def events(self, ev=None, state=None):
        return [e for e in list(self.lines) if (ev is None or e["ev"] == ev) and (state is None or e.get("state") == state)]

    def running(self, seconds=30):
        """the running event, or None when serve stopped or did not get there in time"""
        wait_until(lambda: self.events("emu", "running") or self.events("emu", "stopped"), seconds)
        found = self.events("emu", "running")
        return found[0] if found else None

    def cart(self, pred, seconds):
        """the first cart dict of a status event that satisfies pred, waiting up to seconds"""
        def find():
            for e in self.events("emu", "status"):
                if "cart" in e and pred(e["cart"]):
                    return e["cart"]
            return None
        return wait_until(lambda: find() or self.p.poll() is not None, seconds) and find()

    def short(self, *args, timeout=60):
        r = subprocess.run([sys.executable, EMU, *args], capture_output=True, text=True, env=self.env, timeout=timeout)
        evs = [json.loads(x) for x in r.stdout.splitlines() if x.strip().startswith("{")]
        return r.returncode, (evs[-1] if evs else {"stdout": r.stdout, "stderr": r.stderr})

    def shot(self, name):
        out = os.path.join(self.work, name + ".png")
        code, ev = self.short("shot", "--out", out)
        if code:
            raise RuntimeError(f"emu.py shot: {code} {ev}")
        return Img.png(out), out

    def stop(self):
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


# Rows that do not depend on the HELLO: 22 and 23 are P 3.2's prompt rows, verbatim; row 0 is the title this emulator
# draws, in reverse video across the whole row.
STATIC_ROWS = {0: (" SidecarTridge DevOps 1.1.0 (emulated)", True), 22: ("[G]EMDRIVE r[U]nner [X] Booster", False),
               23: ("Select an option: ", False)}


def expected_rows(tos):
    """{row: [8 lines of 320 booleans]}: STATIC_ROWS drawn with this TOS's own 8x8 font, written here independently
    of the cartridge model, so a model that puts bytes in the wrong order fails"""
    font = cartemu.tos_font(tos)
    out = {}
    for r, (text, rev) in STATIC_ROWS.items():
        text = text.ljust(40)
        out[r] = [[bool((font[ord(text[x // 8]) * 8 + dy] ^ (0xFF if rev else 0)) >> (7 - x % 8) & 1)
                   for x in range(320)] for dy in range(8)]
    return out


def row_mismatch(img, want):
    """pixels of the character rows in want whose ink (black) is not where the model put it, or whose paper is not white"""
    bad = 0
    for r, lines in want.items():
        for dy, line in enumerate(lines):
            for x, ink in enumerate(line):
                px = img.px(x, r * 8 + dy)
                if px != (0x000000 if ink else 0xFFFFFF):
                    bad += 1
    return bad


def menu_bar(img):
    """the GEM desktop's menu bar: y 10 one black line across, y 0-9 white with the menu titles in black"""
    if img.w != 320 or not all(img.px(x, 10) == 0 for x in range(320)):
        return False
    top = [img.px(x, y) for y in range(10) for x in range(320)]
    return set(top) <= {0, 0xFFFFFF} and top.count(0) >= 200


def desktop(img, before):
    """the menu bar, the desktop painted to its bottom right corner (the colour desktop is not white there), and the
    same picture as the shot before (GEM has finished drawing the icons)"""
    return (menu_bar(img) and img.px(319, 199) != 0xFFFFFF and before is not None and before.w == img.w
            and before.rgb == img.rgb)


def test_setup_then_g_reaches_desktop(work, check, tos):
    """one TOS (1.00 or 1.04): the setup screen, G, the desktop (see the module docstring)"""
    name = f"tos{tos.replace('.', '')}"
    rom = tos100_rom() if tos == "1.00" else tos104_rom()
    want_crc = TOS100_CRC if tos == "1.00" else TOS104_CRC
    if rom_crc(rom) != want_crc:
        print(f"SKIP {name}: no TOS {tos} image with CRC-32 {want_crc:08x} at {rom}", flush=True)
        return None
    if not os.path.isfile(cart_rom()):
        print(f"SKIP {name}: the cartridge image {cart_rom()} is absent (cartemu.py rom --from FILE)", flush=True)
        return None
    os.makedirs(work, exist_ok=True)
    blank = os.path.join(work, "blank.st")
    with open(blank, "wb") as f:
        f.write(emu.blank_floppy())
    problems = []
    plain = Serve(work, "plain", "--boot", "floppy", "--image", blank, "--tos", tos)
    try:
        if not plain.running():
            return check(name, False, f"the plain boot never reached running: {plain.events()[-3:]}")
        time.sleep(5)
        plain_img, _ = plain.shot("plain")
    finally:
        plain.stop()
    s = Serve(work, "cart", "--cart", "devops", "--boot", "floppy", "--tos", tos)
    try:
        run = s.running()
        if not run:
            return check(name, False, f"serve --cart never reached running: {s.events()[-3:]}")
        if run.get("cart", {}).get("mode") != "setup":
            problems.append(f"running event cart {run.get('cart')}")
        if not s.cart(lambda c: c["commands"] >= 1, 20):
            return check(name, False, f"the cartridge saw no command (HELLO) within 20 s: "
                                      f"{s.events('emu', 'status')[-1:]}")
        time.sleep(1.0)
        setup1, setup1_png = s.shot("setup")
        time.sleep(2.5)
        setup2, setup2_png = s.shot("setup2")
        code, ev = s.short("tap", G_SCANCODE)
        if code:
            problems.append(f"tap G: {code} {ev}")
        gem = s.cart(lambda c: c["mode"] == "gemdrive", 15)
        shots = [None]

        def settled():
            img = s.shot("desktop")[0]
            shots.append(img)
            return desktop(img, shots[-2])
        desk = wait_until(settled, 60, step=2.0)
        desk_png = os.path.join(s.work, "desktop.png")
        status = s.short("status")[1].get("cart")
    finally:
        stop = s.stop()
    ink = setup1.count(b"\x00\x00\x00")
    if not 0.01 * 64000 < ink < 0.6 * 64000 or setup1.count(b"\xff\xff\xff") < 0.3 * 64000:
        problems.append(f"the setup screen looks blank or flooded: {ink} black pixels")
    diff_plain = changed(setup1, plain_img, 0, 0, 320, 200)
    if diff_plain < 2000:
        problems.append(f"the setup screen differs from the plain boot's picture in only {diff_plain} pixels")
    bad = row_mismatch(setup1, expected_rows(rom))
    if bad:
        problems.append(f"{bad} pixels of the title and prompt rows differ from those texts in the TOS font")
    above = changed(setup1, setup2, 0, 0, 320, 192)
    strip = changed(setup1, setup2, 0, 192, 320, 200)
    if above or not strip:
        problems.append(f"between the two setup shots {above} pixels changed above the strip and {strip} in it "
                        f"(the countdown should change the strip only)")
    if not gem:
        problems.append(f"cart.mode never became gemdrive after G: last status cart {status}")
    if not desk:
        problems.append("no painted desktop with its menu bar within 60 s of G")
    if stop[1] != 0:
        problems.append(f"serve exit {stop}")
    return check(name, not problems, "; ".join(problems) or
                 f"setup screen ({ink} ink pixels, {diff_plain} pixels away from the plain boot, title and prompt rows "
                 f"equal to their texts in the TOS font), countdown ticking in the strip ({strip} pixels), G gave "
                 f"mode gemdrive after {gem['commands']} commands and the painted desktop with its menu bar; shots "
                 f"{setup1_png}, {setup2_png}, {desk_png}")


test_setup_then_g_reaches_desktop.__test__ = False      # a script case (takes work, check, tos), not a pytest test


def hellos(s):
    """the GEMDRIVE HELLOs the cartridge took (cart.log: repeats of a frame are logged with dup true)"""
    try:
        with open(os.path.join(s.run, "cart.log")) as f:
            return sum(1 for line in f if (e := json.loads(line))["cmd"] == "0x0450" and not e.get("dup"))
    except FileNotFoundError:
        return 0


def settled_desktop(s, name, seconds=60):
    shots = [None]

    def settled():
        img = s.shot(name)[0]
        shots.append(img)
        return desktop(img, shots[-2])
    return wait_until(settled, seconds, step=2.0)


def test_resets(work, check, tos):
    """one TOS: warm reset at the setup screen, warm reset after G, cold reset after G (see the module docstring)"""
    name = f"reset{tos.replace('.', '')}"
    rom = tos100_rom() if tos == "1.00" else tos104_rom()
    want_crc = TOS100_CRC if tos == "1.00" else TOS104_CRC
    if rom_crc(rom) != want_crc:
        print(f"SKIP {name}: no TOS {tos} image with CRC-32 {want_crc:08x} at {rom}", flush=True)
        return None
    if not os.path.isfile(cart_rom()):
        print(f"SKIP {name}: the cartridge image {cart_rom()} is absent (cartemu.py rom --from FILE)", flush=True)
        return None
    os.makedirs(work, exist_ok=True)
    problems, seen = [], []
    s = Serve(work, "cart", "--cart", "devops", "--boot", "floppy", "--tos", tos)

    def mode():
        return (s.short("status")[1].get("cart") or {}).get("mode")

    def after_reset(cold, n):
        code, ev = s.short("reset", *(["--cold"] if cold else []))
        if code:
            problems.append(f"reset{' --cold' if cold else ''}: {code} {ev}")
        if not wait_until(lambda: hellos(s) >= n, 60, step=0.5):
            problems.append(f"no HELLO {n} within 60 s of the {'cold' if cold else 'warm'} reset")
            return False
        return True
    try:
        if not s.running():
            return check(name, False, f"serve --cart never reached running: {s.events()[-3:]}")
        if not wait_until(lambda: hellos(s) >= 1, 20, step=0.5):
            return check(name, False, "the cartridge saw no HELLO within 20 s")
        time.sleep(1.0)
        s.short("tap", "18")                                   # o: stops the countdown
        time.sleep(1.0)
        if after_reset(False, 2):                              # warm reset at the setup screen
            time.sleep(1.5)
            img, _ = s.shot("warm-setup")
            bad = row_mismatch(img, expected_rows(rom))
            m = mode()
            seen.append(f"warm reset at setup: setup screen ({bad} pixels off its rows), mode {m}")
            if bad or m != "setup":
                problems.append(f"after a warm reset at the setup screen: {bad} pixels of the title and prompt rows "
                                f"differ, mode {m}")
        s.short("tap", G_SCANCODE)
        if not s.cart(lambda c: c["mode"] == "gemdrive", 15) or not settled_desktop(s, "after-g"):
            problems.append("G after the warm reset did not give mode gemdrive and the desktop")
        for cold, n, shot in ((False, 3, "warm-after-g"), (True, 4, "cold-after-g")):
            if not after_reset(cold, n):
                continue
            desk = settled_desktop(s, shot)
            m = mode()
            seen.append(f"{'cold' if cold else 'warm'} reset after G: {'desktop' if desk else 'no desktop'}, mode {m}")
            if not desk or m != "gemdrive":
                problems.append(f"after a {'cold' if cold else 'warm'} reset after G: desktop {bool(desk)}, mode {m}")
        errors = s.events("cart", "error")
        if errors:
            problems.append(f"cart error events: {errors[:3]}")
    finally:
        stop = s.stop()
    if stop[1] != 0:
        problems.append(f"serve exit {stop}")
    return check(name, not problems, "; ".join(problems) or "; ".join(seen) + f"; shots in {s.work}")


test_resets.__test__ = False

TOOLS = ["/data/retro/build/remote/tools"]   # main's --tools replaces it
BUS_ERROR = "Bus Error"
FASTLOAD = 0x01               # PRG header flags, low byte (offset 25): only the bss is cleared on load (TOS 1.04)
KNOWN_FAULT = "pc=$fc583a"   # the suite's TOS 1.00 AUTO-boot fault (atari/test_remote_hatari.py); only it is retried


def floppy(work, files):
    """a fresh 720 KB A: image (scripts/stdisk.py) with files [(host file, folder on the disk, name on the disk)]"""
    img = os.path.join(work, "a.st")
    stage = os.path.join(work, "floppy")
    shutil.rmtree(stage, ignore_errors=True)
    if os.path.exists(img):
        os.unlink(img)
    stdisk = [sys.executable, "-I", os.path.join(SCRIPTS, "stdisk.py")]

    def run(*a):
        r = subprocess.run([*stdisk, *a], capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError(f"stdisk.py {' '.join(a)}: {r.stdout}{r.stderr}")
    run("new", img, "--kind", "720", "--label", "CARTTEST")
    folders = set()
    for src, folder, name in files:
        os.makedirs(os.path.join(stage, folder.strip("/") or "root"), exist_ok=True)
        staged = os.path.join(stage, folder.strip("/") or "root", name)
        shutil.copy(src, staged)
        if folder != "/" and folder not in folders:
            run("mkdir", img, folder)
            folders.add(folder)
        run("add", img, staged, "--to", folder)
    return img


def tool(work, name, src):
    """name (e.g. RCCHECK.TOS) from the tools folder; built there with atari/build.sh when absent; DLIST.TOS (no copy
    in the tools folder: it is this suite's helper) is built into work every run. -> path, or None (build failed:
    printed)"""
    if src != "dlist":
        p = os.path.join(TOOLS[0], name)
        if os.path.isfile(p):
            return p
    out = os.path.join(work, "tools")
    r = subprocess.run(["bash", os.path.join(HERE, "build.sh"), out, src], capture_output=True, text=True)
    p = os.path.join(out, name)
    if r.returncode or not os.path.isfile(p):
        print(f"build.sh {src}: {r.returncode} {r.stderr[-400:]}", flush=True)
        return None
    return p


def cart_log(s):
    """every line of cart.log (and of cart.log.1 before it), oldest first"""
    out = []
    for name in ("cart.log.1", "cart.log"):
        try:
            with open(os.path.join(s.run, name)) as f:
                out += [json.loads(line) for line in f]
        except FileNotFoundError:
            continue
    return out


def read_bin(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except FileNotFoundError:
        return None


def bus_errors(s):
    try:
        with open(os.path.join(s.run, "hatari.log"), "rb") as f:
            return [line.strip() for line in f.read().decode("latin-1").splitlines() if BUS_ERROR in line]
    except FileNotFoundError:
        return []


BOOT_FAULTS = []          # (case, first bus error line, what was done)
AUTO_FAULTS = []          # (case, first bus error line or "no bus error", what was done): the TOS 1.04 AUTO start fault
KNOWN_AUTO_FAULT_RATE = "2 in 855 runs"   # task 3d: dlist104 in Hatari
GEMDRIVE_SITE = "gemdrive-ram"
LOCK, UNLOCK = "0x0403", "0x0404"


def file_commands(log):
    """the GEMDRIVE file commands in cart.log entries (P 4.2 ids 0x04xx outside QUIET, not a repeat of a frame)"""
    return [e for e in log if e["cmd"].startswith("0x04") and e["cmd"] not in QUIET and not e["dup"]]


def auto_start_fault(tos, never_came, log, cart_errors):
    """Is this failed first boot the known ST-side AUTO start fault (task 3d)? A pure decision. tos: the TOS the case
    boots ("1.04"); never_came: the outcome is "the AUTO program's result never came within N s of G" (not no HELLO, a
    failed tap or a serve exit code); log: the cart.log entries; cart_errors: serve's cart error events of the run.
    A fault when all hold: TOS 1.04; no result; no GEMDRIVE file command in the log; at least one LOCK from
    GEMDRIVE's RAM copy (GEMDRIVE was installed and the AUTO runner reached a GEMDOS call); no cart error event (the
    hold did not fail). A bus error line may or may not be there, so it is not an input.
    -> why it is recognised, or None"""
    if tos != "1.04" or not never_came or cart_errors or file_commands(log):
        return None
    locks = sum(1 for e in log if e["cmd"] == LOCK and e["site"] == GEMDRIVE_SITE and not e["dup"])
    if not locks:
        return None
    return (f"TOS 1.04, no result, no GEMDRIVE file command, {locks} LOCK from {GEMDRIVE_SITE}, no cart error event: "
            f"the known ST-side AUTO start fault of task 3d")


def fault_cases(faults):
    """-> the cases with an AUTO start fault, each once, in the order first recorded (a case whose retry also failed
    has two records)"""
    return list(dict.fromkeys(case for case, _, _ in faults))


def auto_fault_cap(faults):
    """-> a line to print when a suite run recognised the AUTO start fault in more than one case (the known rate does
    not explain that), else None. Counted by case: a case whose retry also failed is one case, and fails by itself"""
    cases = fault_cases(faults)
    if len(cases) <= 1:
        return None
    return (f"AUTO start faults in {len(cases)} cases ({', '.join(cases)}) in one run: more than the known ST-side rate "
            f"({KNOWN_AUTO_FAULT_RATE}) explains; check the hold (task 3b) first")


def auto_boot(work, case, tos, auto, card, done, seconds=120, fastload=True, hatari=None):
    """serve --cart devops booting from an A: image whose AUTO folder holds auto [(host file, name)], with the card
    folder made from card (Serve's card); G once the HELLO is in; then wait up to seconds for done(serve) to be true.
    hatari: a Hatari wrapper for serve (ATARI_HATARI), for a case that adds its own breakpoints.
    Lead ruling 1: a boot that took the suite's rare TOS 1.00 AUTO-boot fault (a bus error at PC $FC583A) and never got
    there is redone once, and reported; any other bus error fails the case with its line. Of the cases left, only
    wipe100 boots TOS 1.00 with an AUTO program, and the fault was seen in this suite's TOS 1.00 AUTO boots (task 3).
    fastload (lead ruling 16): each AUTO program goes on the disk with the fastload bit (bit 0 of the PRG header's flags
    long) set, or, with fastload False, as built (flags 0, as RCCHECK.TOS and DLIST.TOS are). GEMDRIVE sits at reloc
    $F4000, inside the free memory GEMDOS built before the cartridge's install wrote memtop $F4000 to $436, so an AUTO
    program's basepage gets a TPA up to $F8000 and TOS clears that whole TPA when loading it unless fastload is set
    (TOS 1.04 honours the bit; TOS 1.00 does not, so there GEMDRIVE is always wiped before the program runs). The
    wipe100 and wipe104 cases assert that reproduced defect; with the bit set, dlist104 and rccheck104 run, which shows
    nothing about a program without it. An ST-side property, not compensated in the model (lead ruling 2).
    -> (serve, stopped already, None) or (serve, what went wrong)"""
    fast = os.path.join(work, "fastload" if fastload else "asbuilt")
    os.makedirs(fast, exist_ok=True)
    disk = []
    for src, name in auto:
        with open(src, "rb") as f:
            prg = bytearray(f.read())
        if prg[:2] != b"\x60\x1a":
            raise RuntimeError(f"{src} is not a PRG")
        if fastload:
            prg[25] |= FASTLOAD
        copy = os.path.join(fast, name)
        with open(copy, "wb") as f:
            f.write(prg)
        disk.append((copy, "/AUTO", name))
    img = floppy(work, disk)
    for attempt in (1, 2):
        s = Serve(work, case if attempt == 1 else f"{case}-retry", "--cart", "devops", "--boot", "floppy", "--tos",
                  tos, "--image", img, card=card, env={"ATARI_HATARI": hatari} if hatari else None)
        why = None
        never_came = False
        try:
            if not s.running():
                why = f"serve --cart never reached running: {s.events()[-3:]}"
            elif not wait_until(lambda: hellos(s) >= 1, 30, step=0.5):
                why = "the cartridge saw no HELLO within 30 s"
            else:
                time.sleep(1.0)
                code, ev = s.short("tap", G_SCANCODE)
                if code:
                    why = f"tap G: {code} {ev}"
                elif not wait_until(lambda: done(s), seconds, step=1.0):
                    why = f"the AUTO program's result never came within {seconds} s of G"
                    never_came = True
        finally:
            stop = s.stop()
        if why is None and stop[1] != 0:
            why = f"serve exit {stop}"
        faults = bus_errors(s)
        known = [f for f in faults if KNOWN_FAULT in f.lower()]
        if why is None:
            if known:
                BOOT_FAULTS.append((case, known[0], "boot went on"))
            return s, None
        # the TOS 1.04 AUTO start fault (task 3d), decided before any bus error ends the case
        auto = auto_start_fault(tos, never_came, cart_log(s), s.events("cart", "error")) if why else None
        if auto:
            line = faults[0] if faults else "no bus error"
            if attempt == 2:
                AUTO_FAULTS.append((case, line, "retry failed"))
                return s, why
            AUTO_FAULTS.append((case, line, "retried"))
            print(f"AUTOFAULT {case}: {line} ({auto}); booting once more", flush=True)
            continue
        if faults and not known:
            return s, f"{why}; bus error: {faults[0]}"
        if not known or attempt == 2:
            if known:
                BOOT_FAULTS.append((case, known[0], "retry failed"))
            return s, why
        BOOT_FAULTS.append((case, known[0], "retried"))
        print(f"BOOTFAULT {case}: {known[0]} ({why}); booting once more", flush=True)
    return s, why


QUIET = {"0x0001", "0x0401", "0x0403", "0x0404", "0x0450", "0x0452"}   # keystroke, boot and lock traffic


def diagnosis(s):
    """why an AUTO program gave no result, from cart.log and hatari.log (findings of 2026-11-29, see auto_boot and the
    task-3 report): no GEMDRIVE file command at all means TOS's Pexec never started the program"""
    log = cart_log(s)
    files = file_commands(log)
    hellos_seen = sum(1 for e in log if e["cmd"] == "0x0450")
    if not files:
        return f"no GEMDRIVE file command came: the AUTO program never ran ({hellos_seen} HELLO)"
    return f"{len(files)} GEMDRIVE file commands came, the last {files[-1]['cmd']} ({hellos_seen} HELLO)"


def write_frames(log):
    return [e for e in log if e["write"] and not e["dup"]]


def command_counts(log):
    counts = {}
    for e in log:
        if not e["dup"]:
            counts[e["cmd"]] = counts.get(e["cmd"], 0) + 1
    return counts


STALE_TMP = b"seen=0 write_ms=9 read_ms=9 big=stale\r\n"     # what an older RCCHECK could leave as CHECK.TMP


def test_rccheck_from_a_passes(work, check, tos):
    """RCCHECK.TOS from A:\\AUTO (as RCCHECK.PRG) with the host's CHECK.IN and an older RCCHECK's leftover CHECK.TMP
    in <card>/REMOTE: CHECK.OUT must parse with seen=1 and big=ok (remote.parse_check_out: the whole line, its end
    included), CHECK.BIG and CHECK.TMP must be gone, no FRENAME ($0456) frame may have come (lead ruling 17: RCCHECK
    writes CHECK.OUT in place, since the ST never sends a Frename on D:), the open of CHECK.IN must have come as a
    write frame carrying that path, and the cartridge must have reported no error.
    Lead ruling 16: RCCHECK.PRG goes on the floppy with the fastload bit set (auto_boot). Without it TOS clears
    GEMDRIVE when loading the program (wipe104), so a pass here does not show that RCCHECK.TOS as built (flags 0)
    works from A:\\AUTO."""
    name = f"rccheck{tos.replace('.', '')}"
    rom = tos100_rom() if tos == "1.00" else tos104_rom()
    if rom_crc(rom) != (TOS100_CRC if tos == "1.00" else TOS104_CRC) or not os.path.isfile(cart_rom()):
        print(f"SKIP {name}: TOS {tos} image or cartridge image {cart_rom()} absent", flush=True)
        return None
    os.makedirs(work, exist_ok=True)
    rccheck = tool(work, "RCCHECK.TOS", "rccheck")
    if rccheck is None:
        return check(name, False, "RCCHECK.TOS is neither in the tools folder nor buildable")
    out = lambda s: os.path.join(s.card, "REMOTE", "CHECK.OUT")
    card = {"REMOTE/CHECK.IN": remote.CHECK_PATTERN, "REMOTE/CHECK.TMP": STALE_TMP}
    s, why = auto_boot(work, name, tos, [(rccheck, "RCCHECK.PRG")], card,
                       lambda s: remote.parse_check_out(read_bin(out(s)) or b"") is not None)
    if why:
        left = sorted(os.listdir(os.path.join(s.card, "REMOTE")))
        return check(name, False, f"{why}; {diagnosis(s)}; the card's REMOTE holds {left}")
    problems = []
    text = read_bin(out(s))
    got = remote.parse_check_out(text)
    if not got or not got["seen"] or got["big"] != "ok":
        problems.append(f"CHECK.OUT {text!r} parses as {got}")
    left = [n for n in ("CHECK.BIG", "CHECK.TMP") if os.path.exists(os.path.join(s.card, "REMOTE", n))]
    if left:
        problems.append(f"left in the card's REMOTE: {left}")
    log = cart_log(s)
    frames = write_frames(log)
    want = b"D:\\REMOTE\\CHECK.IN\0".hex()
    opens = [e for e in frames if e["cmd"] == "0x043d" and e.get("buf", "").startswith(want)]
    if not opens:
        problems.append(f"no FOPEN write frame carrying D:\\REMOTE\\CHECK.IN; write frames {frames[:3]}")
    errors = s.events("cart", "error")
    if errors:
        problems.append(f"cart error events: {errors[:3]}")
    counts = command_counts(log)
    if counts.get("0x0456"):
        problems.append(f"{counts['0x0456']} FRENAME frames came: RCCHECK should not rename on D:")
    return check(name, not problems, "; ".join(problems) or
                 f"RCCHECK.PRG with the fastload bit set (lead ruling 16: this does not show that a program without "
                 f"it works); CHECK.OUT {text.strip().decode()!r} written in place, no FRENAME frame, the leftover "
                 f"CHECK.TMP and CHECK.BIG gone; {len(frames)} write frames, e.g. {json.dumps(opens[0])}; "
                 f"commands {json.dumps(counts, sort_keys=True)}; logs in {s.run}")


test_rccheck_from_a_passes.__test__ = False

# The card of test_d_lists_card_folder and what DLIST must list for it: the short names worked out by hand from P 4.4
# (13 characters, then the split; a second name the same gets ~1, ~2 in the model's order), not by the model's code.
README = b"Hello from the card\r\n"
DLIST_CARD = {"README.TXT": README, "longfilename.txt": b"long", "a.txt": b"lower", "A.TXT": b"upper",
              "SUB/INNER.TXT": b"inner", ".hidden": b"dot"}
DLIST_WANT = [("A.TXT", "20", 5), ("A~1.TXT", "20", 5), ("LONGFI~1", "20", 4), ("README.TXT", "20", len(README)),
              ("SUB", "10", 0)]


def test_d_lists_card_folder(work, check, tos):
    """DLIST.TOS (atari/dlist.c) from A:\\AUTO: the names, attributes and sizes Fsfirst/Fsnext give for D:\\*.* must be
    DLIST_WANT (no hidden entry, nothing behind a link out of the card, no two entries with one name), the listing's
    end code -33 (QUIRKS fsnext_end_33), and DLIST's further calls the results the model gives (each line recorded).
    Lead ruling 16: DLIST.PRG goes on the floppy with the fastload bit set (auto_boot). Without it TOS clears GEMDRIVE
    when loading the program (wipe104), so a pass here does not show that a program without the bit works."""
    name = f"dlist{tos.replace('.', '')}"
    rom = tos100_rom() if tos == "1.00" else tos104_rom()
    if rom_crc(rom) != (TOS100_CRC if tos == "1.00" else TOS104_CRC) or not os.path.isfile(cart_rom()):
        print(f"SKIP {name}: TOS {tos} image or cartridge image {cart_rom()} absent", flush=True)
        return None
    os.makedirs(work, exist_ok=True)
    dlist = tool(work, "DLIST.TOS", "dlist")
    if dlist is None:
        return check(name, False, "DLIST.TOS could not be built (atari/build.sh)")
    outside = os.path.join(work, "outside")
    os.makedirs(outside, exist_ok=True)
    with open(os.path.join(outside, "SECRET.TXT"), "wb") as f:
        f.write(b"not the card's")
    card = dict(DLIST_CARD, OUT=("link", outside))
    listing = lambda s: os.path.join(s.card, "LIST.TXT")

    def finished(s):
        try:
            with open(listing(s), "rb") as f:
                return f.read().rstrip().endswith(b"DONE")
        except FileNotFoundError:
            return False
    s, why = auto_boot(work, name, tos, [(dlist, "DLIST.PRG")], card, finished)
    if why:
        return check(name, False, f"{why}; {diagnosis(s)}")
    with open(listing(s), "rb") as f:
        text = f.read().decode("latin-1")
    lines = [line.split() for line in text.splitlines() if line.strip()]
    entries = sorted((p[1], p[2], int(p[3])) for p in lines if p[0] == "N")
    rest = {p[0]: p[1:] for p in lines if p[0] != "N"}
    problems = []
    if entries != DLIST_WANT:
        problems.append(f"listing {entries}, want {DLIST_WANT}")
    expect = {"END": ["-33"], "DCREATE": ["0"], "DSETPATH": ["0"], "DSETROOT": ["0"], "DDELETE": ["0"],
              "FATTRIB": ["32"], "FOPEN": ["64"], "FSEEK": ["5", str(len(README))], "FCLOSE": ["0"]}
    for k, v in expect.items():
        if rest.get(k) != v:
            problems.append(f"{k} {rest.get(k)}, want {v}")
    if (rest.get("DFREE") or ["?"])[0] != "0":
        problems.append(f"DFREE {rest.get('DFREE')}")
    if os.path.exists(os.path.join(s.card, "NEWDIR")):
        problems.append("NEWDIR is still in the card folder")
    errors = s.events("cart", "error")
    if errors:
        problems.append(f"cart error events: {errors[:3]}")
    log = cart_log(s)
    counts = command_counts(log)
    return check(name, not problems, "; ".join(problems) or
                 "DLIST.PRG with the fastload bit set (lead ruling 16: this does not show that a program without it "
                 f"works); listing {entries}; " + "; ".join(f"{k} {' '.join(v)}" for k, v in rest.items()) +
                 f"; {len(write_frames(log))} write frames; commands {json.dumps(counts, sort_keys=True)}; "
                 f"LIST.TXT and logs in {s.work}")


test_d_lists_card_folder.__test__ = False

# GEMDRIVE's relocated code on a 1 MB ST (reloc = memtop = $F4000, P 3.4 and 10), the range task 3 found cleared
WIPE_FROM, WIPE_TO = 0xF4000, 0xF5400
WORK_GRACE_S = 5.0       # how long the case waits after the bus error before it checks the program's work
BUS_LINE = re.compile(r"Bus Error (reading|writing) at address \$([0-9a-f]+), PC=\$([0-9a-f]+)", re.I)


def wipe_watch(work):
    """Hatari debugger files that record GEMDRIVE's memory from the emulated ST itself, chained as the Hatari manual's
    "Chaining breakpoints" does: at TOS's Pexec(0) of the AUTO program (GemdosOpcode $4B, mode 0: the first after
    boot), WIPE_FROM-WIPE_TO before the program is loaded; at the program's first instruction (pc = TEXT, from its
    basepage), the same range and the basepage; at the first bus error after that (pc = the bus error vector), the
    68000's 14-byte exception frame. Each breakpoint runs once and only saves memory (:trace, no stop, no registers
    printed, so serve's cartridge link is not fed). -> (Hatari wrapper for ATARI_HATARI, {name: file savebin writes});
    the wrapper removes those files before it starts Hatari, so a retried boot never reads the first boot's."""
    d = os.path.join(work, "watch")
    os.makedirs(d, exist_ok=True)
    out = {n: os.path.join(d, f"{n}.bin") for n in ("pexec", "first", "basepage", "bus")}
    size = WIPE_TO - WIPE_FROM
    files = {
        "start.ini": f"b GemdosOpcode = $4B && OsCallParam = 0 :trace :once :file {d}/pexec.ini\n",
        "pexec.ini": f"savebin {out['pexec']} ${WIPE_FROM:x} ${size:x}\n"
                     f"b pc = TEXT :trace :once :file {d}/first.ini\n",
        "first.ini": f"savebin {out['first']} ${WIPE_FROM:x} ${size:x}\n"
                     f'savebin {out["basepage"]} "TEXT-$100" $100\n'
                     f"b pc = ($8) :trace :once :file {d}/bus.ini\n",
        "bus.ini": f'savebin {out["bus"]} "a7" 14\n',
    }
    return hatari_wrapper(d, files, out), out


def hatari_wrapper(d, files, out):
    """writes the debugger files {name: text} into d and a Hatari wrapper for ATARI_HATARI that removes the files savebin
    writes (out's paths), so a retried boot never reads an earlier one's, then runs hatari with --parse d/start.ini"""
    for n, text in files.items():
        with open(os.path.join(d, n), "w") as f:
            f.write(text)
    wrapper = os.path.join(d, "hatari")
    with open(wrapper, "w") as f:
        f.write(f"#!{sys.executable} -I\n"
                "import os, sys\n"
                f"for p in {sorted(out.values())!r}:\n"
                "    if os.path.exists(p):\n"
                "        os.unlink(p)\n"
                f"os.execv({shutil.which('hatari')!r}, ['hatari', '--parse', {os.path.join(d, 'start.ini')!r}, "
                "*sys.argv[1:]])\n")
    os.chmod(wrapper, 0o755)
    return wrapper


def test_gemdrive_wiped_by_auto_load(work, check, tos, fastload=False):
    """Lead ruling 15: asserts a reproduced defect of DevOps v1.1.0, not a working path. DLIST.TOS goes in A:\\AUTO
    as built (no fastload bit); from Hatari's own memory (wipe_watch): GEMDRIVE's code at WIPE_FROM-WIPE_TO is not
    all zero at TOS's Pexec(0) of the program (GEMDRIVE installed, program not yet loaded), it is all zero at the
    program's first instruction (TOS cleared the TPA, which holds it), and the ST then takes a bus error (the bus
    error vector runs: bombs) while DLIST's work, D:\\LIST.TXT ending DONE, is not done. PASS when all three are seen,
    FAIL when any is not, so a change in fidelity shows. fastload True puts the bit on the copy (the TOS 1.04 red:
    TOS then clears only the bss, assertion 2 fails)."""
    name = f"wipe{tos.replace('.', '')}"
    rom = tos100_rom() if tos == "1.00" else tos104_rom()
    if rom_crc(rom) != (TOS100_CRC if tos == "1.00" else TOS104_CRC) or not os.path.isfile(cart_rom()):
        print(f"SKIP {name}: TOS {tos} image or cartridge image {cart_rom()} absent", flush=True)
        return None
    os.makedirs(work, exist_ok=True)
    dlist = tool(work, "DLIST.TOS", "dlist")
    if dlist is None:
        return check(name, False, "DLIST.TOS could not be built (atari/build.sh)")
    wrapper, out = wipe_watch(work)
    listing = lambda s: os.path.join(s.card, "LIST.TXT")
    crash = {}

    def listed(s):
        data = read_bin(listing(s))
        return data is not None and data.rstrip().endswith(b"DONE")

    def ended(s):
        """the bus error came WORK_GRACE_S ago, or the program did its work"""
        if os.path.isfile(out["bus"]):
            crash.setdefault(s.work, time.monotonic())
            return time.monotonic() - crash[s.work] >= WORK_GRACE_S
        return listed(s)
    s, why = auto_boot(work, name, tos, [(dlist, "DLIST.PRG")], dict(DLIST_CARD), ended, fastload=fastload,
                       hatari=wrapper)
    if why:
        return check(name, False, f"{why}; {diagnosis(s)}")
    before, first, page, frame = (read_bin(out[n]) for n in ("pexec", "first", "basepage", "bus"))
    span = f"${WIPE_FROM:X}-${WIPE_TO:X}"
    problems = []
    if before is None or len(before) != WIPE_TO - WIPE_FROM:
        problems.append(f"no record of {span} at TOS's Pexec(0) of the program")
    elif not any(before):
        problems.append(f"{span} read all zero at Pexec(0), before the program was loaded: GEMDRIVE was not there")
    if first is None or len(first) != WIPE_TO - WIPE_FROM:
        problems.append("the program's first instruction was never reached")
    elif any(first):
        problems.append(f"{span} still held {sum(1 for b in first if b)} non-zero bytes at the program's first "
                        f"instruction: not wiped")
    lines = bus_errors(s)
    if frame is None or len(frame) != 14:
        problems.append("no bus error after the program's first instruction")
    elif not lines:
        problems.append("the bus error vector ran but hatari.log has no Bus Error line")
    if listed(s):
        problems.append("the program's work was done: LIST.TXT ends with DONE")
    if problems:
        return check(name, False, "; ".join(problems) + f"; {diagnosis(s)}; logs in {s.work}")
    bp = [int.from_bytes(page[i:i + 4], "big") for i in (0, 4, 8)]           # p_lowtpa, p_hitpa, p_tbase
    access, stacked = int.from_bytes(frame[2:6], "big"), int.from_bytes(frame[10:14], "big")
    m = BUS_LINE.search(lines[0])
    hatari_said = (f"{m.group(1)} at address ${int(m.group(2), 16):X}, PC ${int(m.group(3), 16):X}" if m
                   else lines[0])
    return check(name, True,
                 f"asserts a reproduced defect of DevOps v1.1.0 with TOS {tos}, not a working path: DLIST.PRG in "
                 f"A:\\AUTO {'WITH' if fastload else 'without'} the fastload bit; GEMDRIVE's code at {span} held "
                 f"{sum(1 for b in before if b)} non-zero bytes at TOS's Pexec(0) of the program and read all zero at "
                 f"its first instruction (${bp[2]:X}; TPA ${bp[0]:X}-${bp[1]:X}); then the ST took a bus error "
                 f"({hatari_said}; exception frame: access address ${access:X}, stacked PC ${stacked:X}) and "
                 f"LIST.TXT was never completed; logs in {s.work}")


test_gemdrive_wiped_by_auto_load.__test__ = False

NOP0 = "/data/retro/build/nop/NOP0.TOS"
NOP0_TEXT = bytes.fromhex("42674e41")     # clr.w -(sp); trap #1: Pterm0, so the program's own exit code is 0
NOP0_EXIT = 0
U_SCANCODE = "16"
RUNNER_SITE = "runner-ram"


def runner_req(s, request, *fields):
    """emu.py runner REQUEST KEY=VALUE...: -> the emu_runner event (or what came instead)"""
    return s.short("runner", request, *fields, timeout=40)[1]


def runner_state(s):
    return runner_req(s, "state").get("body") or {}


def tos_case(name, tos):
    """the SKIP line's reason when this TOS image or the cartridge image is absent, else None"""
    rom = tos100_rom() if tos == "1.00" else tos104_rom()
    if rom_crc(rom) != (TOS100_CRC if tos == "1.00" else TOS104_CRC) or not os.path.isfile(cart_rom()):
        return f"SKIP {name}: TOS {tos} image or cartridge image {cart_rom()} absent"
    return None


def runner_card(name, tos):
    """what every runner case needs before its boot: this TOS image, the cartridge image and NOP0.TOS, the Pterm0
    program -> ("ok", NOP0's bytes); ("skip", the SKIP line) when an image or NOP0 is absent; ("fail", why) when NOP0
    is not Pterm0"""
    skip = tos_case(name, tos)
    if skip:
        return "skip", skip
    if not os.path.isfile(NOP0):
        return "skip", f"SKIP {name}: {NOP0} is absent"
    with open(NOP0, "rb") as f:
        nop0 = f.read()
    if nop0[28:32] != NOP0_TEXT:
        return "fail", f"{NOP0} is not the Pterm0 program this case expects (text {nop0[28:32].hex()})"
    return "ok", nop0


def runner_boot(work, tos, nop0, env=None):
    """serve --cart devops booting TOS from the blank floppy with NOP0.TOS at D:\\TOOLS (env: more environment for
    serve, such as a case's own ATARI_HATARI); U once the HELLO is in; the runner's DONE_HELLO awaited (GET adv:
    hook_vector vbl) -> (serve, None) ready for the case's steps, or (serve, why) with serve already stopped"""
    os.makedirs(work, exist_ok=True)
    s = Serve(work, "cart", "--cart", "devops", "--boot", "floppy", "--tos", tos, card={"TOOLS/NOP0.TOS": nop0}, env=env)
    why = None
    try:
        if not s.running():
            why = f"serve --cart never reached running: {s.events()[-3:]}"
        elif not wait_until(lambda: hellos(s) >= 1, 30, step=0.5):
            why = "the cartridge saw no HELLO within 30 s"
        else:
            time.sleep(1.0)
            code, ev = s.short("tap", U_SCANCODE)
            if code:
                why = f"tap U: {code} {ev}"
            elif not wait_until(lambda: (runner_req(s, "adv").get("body") or {}).get("hook_vector") == "vbl", 30,
                                step=0.5):
                why = f"no DONE_HELLO with the VBL hook within 30 s of U: {runner_req(s, 'adv')}"
    except BaseException:
        s.stop()                          # as the callers' finally did before the boot moved here; then it goes on up
        raise
    if why:
        s.stop()
    return s, why


def runner_session(work, name, tos, steps):
    """runner_card, runner_boot, then steps(serve, problems, seen). Every case also needs no cart error event, no bus
    error and serve's own exit 0. -> check's value, or None when skipped"""
    kind, got = runner_card(name, tos)
    if kind == "skip":
        print(got, flush=True)
        return None
    if kind == "fail":
        return name, False, got
    s, why = runner_boot(work, tos, got)
    if why:
        return name, False, why
    problems, seen = [], []
    try:
        steps(s, problems, seen)
        s.shot("after")
        errors = s.events("cart", "error")
        if errors:
            problems.append(f"cart error events: {errors[:3]}")
    finally:
        stop = s.stop()
    if stop[1] != 0:
        problems.append(f"serve exit {stop}")
    faults = bus_errors(s)
    if faults:
        problems.append(f"bus errors: {faults[:3]}")
    log = cart_log(s)
    seen.append(f"commands {json.dumps(command_counts(log), sort_keys=True)}; logs and after.png in {s.work}")
    return name, not problems, "; ".join(problems + seen)


def wait_idle(s, seconds=30):
    """the runner's state once busy is false again (the DONE frame came), or the last state seen"""
    got = [{}]

    def idle():
        got[0] = runner_state(s)
        return got[0].get("busy") is False
    wait_until(idle, seconds, step=0.5)
    return got[0]


def test_runner_load_exec(work, check, tos):
    """P 5.2 LOAD then EXEC of D:\\TOOLS\\NOP0.TOS (from /data/retro/build/nop): load answers 200 with the basepage
    DONE_LOAD carried, exec answers 202 and the program's own exit code (0, Pterm0) comes with DONE_EXEC; afterwards
    the runner is idle (busy false), its last command PEXEC_EXEC, the program still loaded (P 5.3: only an UNLOAD clears
    it)."""
    name = f"runner{tos.replace('.', '')}"

    def steps(s, problems, seen):
        ld = runner_req(s, "load", "path=/TOOLS/NOP0.TOS")
        body = ld.get("body") or {}
        if ld.get("status") != 200 or not body.get("loaded") or not (body.get("basepage") or 0) > 0:
            problems.append(f"load: {ld}")
            return
        base = body["basepage"]
        seen.append(f"load 200, basepage ${base:X}")
        ex = runner_req(s, "exec")
        if ex.get("status") != 202:
            problems.append(f"exec: {ex}")
            return
        st = wait_idle(s)
        want = {"busy": False, "last_command": "PEXEC_EXEC", "last_path": "/TOOLS/NOP0.TOS",
                "last_exit_code": NOP0_EXIT, "loaded_basepage": base}
        got = {k: st.get(k) for k in want}
        if got != want:
            problems.append(f"after exec the state is {got}, want {want}")
        seen.append(f"exec 202, then the state {got}")
        log = [e for e in cart_log(s) if not e["dup"]]
        done = [(e["cmd"], e["d3"]) for e in log if e["site"] == RUNNER_SITE]
        want_frames = [("0x0584", "0x00000001"), ("0x0587", f"0x{base:08x}"), ("0x0588", f"0x{NOP0_EXIT:08x}")]
        if done != want_frames:
            problems.append(f"runner frames {done}, want {want_frames}")
        seen.append(f"runner frames {done}")
    name, ok, detail = runner_session(work, name, tos, steps) or (name, None, None)
    if ok is None:
        return None
    return check(name, ok, detail)


test_runner_load_exec.__test__ = False


def test_runner_run_on_tos100_reports_minus_32(work, check, tos):
    """P 5.2 EXECUTE (run) of D:\\TOOLS\\NOP0.TOS: GEMDRIVE handles the runner's Pexec(0) itself and hands TOS a
    Pexec mode 6, which TOS 1.04 has and TOS 1.00 does not (P 4.7), so under TOS 1.00 the run ends with
    last_exit_code -32 (EINVFN; the real ST measured -32 on 2026-11-23) and under TOS 1.04 with the program's own exit
    code (0). The fidelity check of the brief."""
    name = f"run{tos.replace('.', '')}"
    want_code = -32 if tos == "1.00" else NOP0_EXIT

    def steps(s, problems, seen):
        r = runner_req(s, "run", "path=/TOOLS/NOP0.TOS")
        if r.get("status") != 202:
            problems.append(f"run: {r}")
            return
        st = wait_idle(s)
        want = {"busy": False, "last_command": "EXECUTE", "last_path": "/TOOLS/NOP0.TOS",
                "last_exit_code": want_code}
        got = {k: st.get(k) for k in want}
        if got != want:
            problems.append(f"after run the state is {got}, want {want}")
        seen.append(f"run 202, then the state {got}")
        log = [e for e in cart_log(s) if not e["dup"]]
        pexec = [e for e in log if e["cmd"] == "0x044b"]
        if not pexec or pexec[0]["buf"][16:20] != "0000":
            problems.append(f"no PEXEC mode 0 frame from GEMDRIVE: {pexec[:1]}")
        done = [(e["cmd"], e["d3"]) for e in log if e["site"] == RUNNER_SITE]
        want_frames = [("0x0584", "0x00000001"), ("0x0582", f"0x{want_code & 0xFFFFFFFF:08x}")]
        if done != want_frames:
            problems.append(f"runner frames {done}, want {want_frames}")
        seen.append(f"runner frames {done}")
    name, ok, detail = runner_session(work, name, tos, steps) or (name, None, None)
    if ok is None:
        return None
    return check(name, ok, detail)


test_runner_run_on_tos100_reports_minus_32.__test__ = False

# Task 7: what GEMDOS does when a program on D: is started. Addresses read from Marc's ROM dumps with
# m68k-linux-gnu-objdump (task 7 report): Pexec's common exit (unlk a6: the mode is the word at 8(a6), the result in
# d0) and the memory parameter block Malloc's first fit walks (mp_mfl, mp_mal; MD = {link, start, length, owner}).
PEXEC_EXIT = {"1.00": 0xFC8316, "1.04": 0xFC8696}
MPB = {"1.00": 0x56EC, "1.04": 0x5328}
RUN_100 = 0x602C                  # TOS 1.00's current process (run)
RAN7_TEXT = bytes.fromhex("3f3c00073f3c004c4e41")           # move.w #7,-(sp); move.w #$4C,-(sp); trap #1: Pterm(7)
RAN7 = bytes.fromhex("601a0000000a" + "00" * 22) + RAN7_TEXT + bytes(4)    # PRG header (text 10 bytes), no fixups
RAN7_EXIT = 7
LAUNCHES = 2
POINTER_START = (160, 100)        # where GEM puts the pointer when the desktop starts (low resolution)
CARD_ICON = (48, 124)             # remote_desk.inf's D: icon ("#M 00 02 00 FF D CARD"), measured on both TOS
RAN7_ICON = (48, 60)              # RAN7.TOS's icon in the D: window (remote_desk.inf's first #W slot), measured
ALT, SHIFT, INSERT = 0x38, 0x2A, 0x52
ARROWS = {"left": 0x4B, "right": 0x4D, "up": 0x48, "down": 0x50}
FAULT_LINE = re.compile(r"(Bus|Address) Error (reading|writing) at address \$([0-9a-f]+), PC=\$([0-9a-f]+)", re.I)
EINVFN, ENSMEM = -32, -39
# Seen in 2 of 9 TOS 1.04 floppy boots to the desktop with remote_desk.inf in task 7, right after G while GEM starts
# (Hatari also logs FDC DMA pushes to $3F86x6, outside RAM); TOS then starts again and the second boot is normal. Not
# traced. Counted as a boot fault (BOOTFAULT line) when it comes before the first launch.
BOOT_FAULT_104 = ("Bus", "reading", 0xFFFF8610, 0xFC9558)
HEX_VALUE = re.compile(r"\$([0-9a-f]+) \(hex\)")       # the debugger's e output: "= ... $1f (hex)"


def pexec_watch(work, tos, mode, calls):
    """Hatari debugger files chained as wipe_watch's are: the first calls GEMDOS Pexec calls of this mode
    (GemdosOpcode $4B, OsCallParam mode) are recorded at the trap #1 (marker $7B00000n, pc, VBL; all 1 MB of RAM in
    inN.bin) and at the instruction after it, back in the caller (marker $7C00000n, d0, VBL; RAM in outN.bin); TOS's
    Pexec exit (PEXEC_EXIT) records every Pexec's mode and result (marker $7A000000, the long at 8(a6), d0, VBL). The
    values go to hatari.out with the debugger's e command (echo aborts Hatari 2.6.1). At most 3 of these breakpoints
    exist at once: with the 24 serve sets, Hatari 2.6.1 aborted (4 runs) or crashed (1) each time a debugger file
    added a 32nd breakpoint (task 7).
    -> (wrapper for ATARI_HATARI, {name: path savebin writes})"""
    d = os.path.join(work, "watch")
    os.makedirs(d, exist_ok=True)
    out = {f"{k}{n}": os.path.join(d, f"{k}{n}.bin") for n in range(1, calls + 1) for k in ("in", "out")}
    arm = lambda n: f"b GemdosOpcode = $4B && OsCallParam = {mode} :trace :once :file {d}/in{n}.ini\n"
    files = {"start.ini": arm(1) + f"b pc = ${PEXEC_EXIT[tos]:x} :trace :file {d}/exit.ini\n",
             "exit.ini": "e $7A000000\ne (a6+8)\ne d0\ne VBL\n"}
    for n in range(1, calls + 1):
        files[f"in{n}.ini"] = (f"e $7B00000{n}\ne pc\ne VBL\nsavebin {out[f'in{n}']} $0 $100000\n"
                               f'b pc = "pc+2" :trace :once :file {d}/out{n}.ini\n')
        files[f"out{n}.ini"] = (f"e $7C00000{n}\ne d0\ne VBL\nsavebin {out[f'out{n}']} $0 $100000\n"
                                + (arm(n + 1) if n < calls else ""))
    return hatari_wrapper(d, files, out), out


def signed(v):
    return v - (1 << 32) if v & 0x80000000 else v


def watch_marks(s):
    """pexec_watch's records in hatari.out, in order: ("exit", mode, d0, VBL), ("in", n, pc, VBL), ("out", n, d0, VBL)"""
    try:
        with open(os.path.join(s.run, "hatari.out"), "rb") as f:
            text = f.read().decode("latin-1").splitlines()
    except FileNotFoundError:
        return []
    vals = [int(m.group(1), 16) for line in text if line.startswith("= ") and (m := HEX_VALUE.search(line))]
    marks = []
    for i, v in enumerate(vals):
        if v == 0x7A000000 and i + 3 < len(vals):
            marks.append(("exit", vals[i + 1] >> 16, signed(vals[i + 2]), vals[i + 3]))
        elif v >> 4 in (0x7B00000, 0x7C00000) and 0 < v & 0xF and i + 2 < len(vals):
            marks.append(("in" if v >> 24 == 0x7B else "out", v & 0xF, signed(vals[i + 1]) if v >> 24 == 0x7C
                          else vals[i + 1], vals[i + 2]))
    return marks


def gemdos_memory(ram, tos):
    """GEMDOS's memory lists in a RAM dump -> (free [(start, length)], allocated [(start, length, owner)])"""
    L = lambda a: int.from_bytes(ram[a:a + 4], "big") if 0 <= a <= len(ram) - 4 else 0
    lists = []
    for off in (0, 4):
        mds, a = [], L(MPB[tos] + off)
        while a and len(mds) < 200:
            mds.append((L(a + 4), L(a + 8), L(a + 12)))
            a = L(a)
        lists.append(mds)
    return [(a, n) for a, n, _ in lists[0]], lists[1]


def faults(s):
    """hatari.log's bus and address errors -> [(kind, "reading"|"writing", address, PC)]"""
    try:
        with open(os.path.join(s.run, "hatari.log"), "rb") as f:
            text = f.read().decode("latin-1")
    except FileNotFoundError:
        return []
    return [(m.group(1), m.group(2), int(m.group(3), 16), int(m.group(4), 16)) for m in FAULT_LINE.finditer(text)]


def mouse_groups(*actions):
    """key groups for serve's keys op that drive GEM's pointer with the keyboard (Alternate + arrow moves it 8 pixels,
    Alternate + Shift + arrow 1, Alternate + Insert is the left button): ("move", dx, dy) or "dclick".
    Alternate is held from the first group to the last, and every press or release of Alternate or Shift is a group of
    its own, a fifo write (KEY_PACE_S) away from any arrow or Insert. GEM's AES queues a fork when its dispatcher sees
    the shift state change, through forkq (TOS 1.00 $FE42D2, 1.04 $FDE254), which reads and bumps its tail index without
    masking interrupts; the mouse packet an Alternate + arrow or Insert makes is queued through forkq from the keyboard
    interrupt. With both keys in one group their bytes come 1.28 ms apart, and that interrupt sometimes lands inside the
    dispatcher's forkq: one slot is written twice and the next is counted but never written. While that slot is still
    the zero it was at GEM's start, the dispatcher calls address 0, the 68000 takes an illegal instruction, the desktop
    dies and TOS starts again (a new HELLO, no bus or address error in hatari.log). Seen in Hatari on TOS 1.00 and 1.04."""
    ev = lambda kind, sc: f"hatari-event key{kind} 0x{sc:02x}"
    groups = [[ev("down", ALT)]]
    for a in actions:
        if a == "dclick":
            groups += [[ev("down", INSERT)], [ev("up", INSERT)], [ev("down", INSERT)], [ev("up", INSERT)]]
            continue
        _, dx, dy = a
        for delta, (minus, plus) in ((dx, ("left", "right")), (dy, ("up", "down"))):
            key = ARROWS[minus if delta < 0 else plus]
            big, small = divmod(abs(delta), 8)
            groups += [[ev("press", key)]] * big
            if small:
                groups += [[ev("down", SHIFT)]] + [[ev("press", key)]] * small + [[ev("up", SHIFT)]]
    return groups + [[ev("up", ALT)]]


def desk(s, *actions):
    """sends mouse_groups(actions) through serve's keys op (emu.send_keys, run with this serve's environment)"""
    groups = mouse_groups(*actions)
    r = subprocess.run([sys.executable, "-I", "-c", "import json, sys; sys.path.insert(0, sys.argv[1]); import emu; "
                        "print(emu.send_keys(json.loads(sys.argv[2])))", SCRIPTS, json.dumps(groups)],
                       env=s.env, capture_output=True, text=True, timeout=60)
    if r.returncode:
        raise RuntimeError(f"keys {actions}: {r.returncode} {r.stdout} {r.stderr[-400:]}")


def move(a, b):
    return ("move", b[0] - a[0], b[1] - a[1])


def count(s, cmd):
    return sum(1 for e in cart_log(s) if e["cmd"] == cmd and not e["dup"])


def quiet(s, seconds=4.0, limit=30.0):
    """waits until cart.log has not grown for seconds (the ST has stopped talking to the cartridge) -> bool"""
    last, since, t0 = None, time.monotonic(), time.monotonic()
    while time.monotonic() - t0 < limit:
        n = len(cart_log(s))
        if n != last:
            last, since = n, time.monotonic()
        elif time.monotonic() - since >= seconds:
            return True
        time.sleep(0.5)
    return False


ROM_100 = (0xFC0000, 0xFF0000)     # TOS 1.00's ROM


def launch_fault_problems_100(fl, outcomes):
    """TOS 1.00 launch faults (faults() after the first launch) and outcomes -> [problem]. Wanted: one bus error writing
    $0 at PC $FECF48 per launch, first; then
    - when the 68000 halted: anything more (the halt is the second fault);
    - when GEM started again after every launch: nothing more, or one address error reading, in ROM, after the bus
      errors (2026-12-01, 1 of 5 runs on 52413e6: reading $61024E75 at PC $FC583A, GEM still restarted both times).
    Any other extra fault, or an address error anywhere else, is a problem."""
    null = ("Bus", "writing", 0, 0xFECF48)
    problems = []
    if fl.count(null) != len(outcomes):
        problems.append(f"faults {fl}, want one bus error writing $0 at PC $FECF48 per launch")
    extra = [f for f in fl if f != null]
    if extra and outcomes[-1:] != ["halt"]:
        kind, rw, _, pc = extra[0]
        known = (len(extra) == 1 and (kind, rw) == ("Address", "reading") and ROM_100[0] <= pc < ROM_100[1]
                 and fl[-1] == extra[0] and outcomes == ["restart"] * len(outcomes))
        if not known:
            problems.append(f"faults {fl}: more than the bus error, with no halt (the one other outcome accepted: "
                            f"one address error reading in ROM after the bus errors, with a restart after each launch)")
    return problems


def test_launch_from_d_on_tos100(work, check, tos):
    """Task 7: RAN7.TOS (Pterm(7)) on the card, started twice from a D: window on the desktop, driven by the keyboard's
    mouse (floppy boot: no REMOTE.ACC). TOS 1.00 asserts a reproduced defect of DevOps v1.1.0, not a working path:
    each launch's Pexec(0) returns -32 (GEMDRIVE's loader got a basepage from Pexec(5), then handed TOS a mode 6, which
    TOS 1.00 does not have), every byte that was free went to the desktop process and stays there, the desktop then
    writes through a null pointer (a bus error writing $0 at PC $FECF48, AES code; Malloc had nothing left), with
    GEMDRIVE's code at WIPE_FROM-WIPE_TO kept. After that TOS's bomb handler either starts GEM again (a new HELLO; 18
    of 19 launches in task 7), or the same with one address error reading in ROM after the bus errors (1 of 5 runs on
    52413e6, 2026-12-01: reading $61024E75 at PC $FC583A, GEM restarted after both launches), or the 68000 halts on a
    second fault (1 of 19; serve then stops the emulator), which ends the case early and is said in the PASS line.
    All counts are Hatari only, for the one program tried; which outcome occurs is not explained. TOS 1.04, the control: Pexec(0) returns 7 both times and the free memory
    is the same after as before; no bus error, no restart."""
    name = f"dlaunch{tos.replace('.', '')}"
    skip = tos_case(name, tos)
    if skip:
        print(skip, flush=True)
        return None
    os.makedirs(work, exist_ok=True)
    wrapper, dumps = pexec_watch(work, tos, 0, LAUNCHES)
    img = floppy(work, [(os.path.join(HERE, "remote_desk.inf"), "/", "DESKTOP.INF")])
    s = Serve(work, "cart", "--cart", "devops", "--boot", "floppy", "--tos", tos, "--image", img,
              card={"RAN7.TOS": RAN7}, env={"ATARI_HATARI": wrapper})
    problems, seen, outcomes = [], [], []
    try:
        if not s.running():
            return check(name, False, f"serve --cart never reached running: {s.events()[-3:]}")
        if not wait_until(lambda: hellos(s) >= 1, 30, step=0.5):
            return check(name, False, "the cartridge saw no HELLO within 30 s")
        time.sleep(1.0)
        code, ev = s.short("tap", G_SCANCODE)
        if code:
            return check(name, False, f"tap G: {code} {ev}")
        if not settled_desktop(s, "desktop"):
            return check(name, False, f"no desktop within 60 s of G; logs in {s.work}")
        # GEM's start-up traffic over first: a TOS 1.04 boot that faulted (BOOT_FAULT_104) starts again about then
        quiet(s)
        if not settled_desktop(s, "desktop"):
            return check(name, False, f"no settled desktop after G's start-up traffic; logs in {s.work}")
        booted = faults(s)
        at = POINTER_START
        for k in range(1, LAUNCHES + 1):
            if at == POINTER_START:
                listed, boots = count(s, "0x044e"), hellos(s)
                desk(s, move(at, CARD_ICON), "dclick")
                if not wait_until(lambda: count(s, "0x044e") > listed, 20, step=0.5):
                    again = "; a new HELLO came instead, no fault logged" if hellos(s) > boots else ""
                    return check(name, False, f"launch {k}: no Fsfirst on D: after the double-click on CARD{again}; "
                                              f"outcomes so far {outcomes}; logs in {s.work}")
                settled_desktop(s, f"window-{k}")
                desk(s, move(CARD_ICON, RAN7_ICON))
                at = RAN7_ICON
            s.shot(f"pre-launch-{k}")
            boots = hellos(s)
            desk(s, "dclick")
            if not wait_until(lambda: any(m[:2] == ("out", k) for m in watch_marks(s)), 30, step=0.5):
                return check(name, False, f"launch {k}: no Pexec(0) came back within 30 s of the double-click "
                                          f"({watch_marks(s)[-4:]}); logs in {s.work}")
            wait_until(lambda: hellos(s) > boots or s.events("emu", "stopped"), 20, step=0.5)
            if hellos(s) > boots:
                outcomes.append("restart")
                # GEM started again: the pointer is back in the middle, the window closed. The cartridge traffic
                # has to be over first. (The extra start with no fault logged after keys sent about 4 s after the
                # new HELLO, twice in task 7, was most likely the AES fork-queue race mouse_groups describes.)
                quiet(s)
                at = POINTER_START
            elif s.events("emu", "stopped"):
                outcomes.append("halt")     # the 68000 stopped (Hatari's halt dialog; serve gave up on it)
                break
            else:
                outcomes.append("none")
            if not settled_desktop(s, f"after-launch-{k}"):
                problems.append(f"launch {k}: no settled desktop within 60 s")
        errors = s.events("cart", "error")
        if errors:
            problems.append(f"cart error events: {errors[:3]}")
    finally:
        stop = s.stop()
    if stop[1] != 0 and outcomes[-1:] != ["halt"]:
        problems.append(f"serve exit {stop}")
    marks, fl = watch_marks(s), faults(s)
    if fl[:len(booted)] != booted:
        problems.append(f"hatari.log's faults changed: {booted} at the desktop, {fl} at the end")
    for f in booted:
        if tos == "1.04" and f == BOOT_FAULT_104:
            BOOT_FAULTS.append((name, f"{f[0]} Error {f[1]} at address ${f[2]:X}, PC=${f[3]:X} before the first "
                                      f"launch", "boot went on"))
        else:
            problems.append(f"a fault before the first launch: {f}")
    seen.append(f"faults before the first launch {[(k_, rw, f'${a:X}', f'${pc:X}') for k_, rw, a, pc in booted]}")
    fl = fl[len(booted):]
    for k in range(1, len(outcomes) + 1):
        i = next((j for j, m in enumerate(marks) if m[:2] == ("in", k)), None)
        o = next((j for j, m in enumerate(marks) if m[:2] == ("out", k)), None)
        before, after = read_bin(dumps[f"in{k}"]), read_bin(dumps[f"out{k}"])
        if i is None or o is None or o < i or before is None or after is None:
            problems.append(f"launch {k}: the Pexec(0) record is incomplete ({marks})")
            continue
        exits = [(m[1], m[2]) for m in marks[i:o] if m[0] == "exit"]
        result = marks[o][2]
        free_in, alloc_in = gemdos_memory(before, tos)
        free_out, alloc_out = gemdos_memory(after, tos)
        kept = [sum(1 for b in ram[WIPE_FROM:WIPE_TO] if b) for ram in (before, after)]
        took = [md for md in alloc_out if md not in alloc_in]
        run = int.from_bytes(before[RUN_100:RUN_100 + 4], "big") if tos == "1.00" else None
        seen.append(f"launch {k}: Pexec(0) at PC ${marks[i][2]:X} returned {result}; TOS's Pexec exits "
                    f"{[(mode, d0 if d0 < 0 else f'${d0:X}') for mode, d0 in exits]}; free "
                    f"{sum(n for _, n in free_in)} bytes before, {sum(n for _, n in free_out)} after; blocks taken "
                    f"{[(f'${a:X}', n, f'${o_:X}') for a, n, o_ in took]}; GEMDRIVE {kept[0]}/{kept[1]} non-zero bytes")
        if not all(kept):
            problems.append(f"launch {k}: GEMDRIVE's code at ${WIPE_FROM:X}-${WIPE_TO:X} read all zero")
        if tos == "1.00":
            if result != EINVFN:
                problems.append(f"launch {k}: Pexec(0) returned {result}, want {EINVFN}")
            if [m for m, _ in exits] != [5, 6] or not exits[0][1] > 0 or exits[1][1] != EINVFN:
                problems.append(f"launch {k}: TOS's Pexec exits {exits}, want a mode 5 basepage then mode 6 {EINVFN}")
            if free_out or not free_in:
                problems.append(f"launch {k}: free {free_in} before, {free_out} after; want all of it taken")
            if sum(n for _, n, _ in took) != sum(n for _, n in free_in) or any(o_ != run for _, _, o_ in took):
                problems.append(f"launch {k}: blocks taken {took}, want all {sum(n for _, n in free_in)} free bytes "
                                f"owned by the caller ${run:X}")
        else:
            if result != RAN7_EXIT:
                problems.append(f"launch {k}: Pexec(0) returned {result}, want RAN7's exit code {RAN7_EXIT}")
            if not any(mode == 5 and d0 > 0 for mode, d0 in exits) or any(d0 < 0 for _, d0 in exits):
                problems.append(f"launch {k}: TOS's Pexec exits {exits}")
            if free_out != free_in:
                problems.append(f"launch {k}: free {free_in} before, {free_out} after; want them equal")
    if tos == "1.00":
        if outcomes not in (["restart"] * LAUNCHES, ["halt"], ["restart"] * (LAUNCHES - 1) + ["halt"]):
            problems.append(f"after the launches: {outcomes}, want GEM to start again after each (or the 68000 to "
                            f"halt after the last one reached)")
        problems += launch_fault_problems_100(fl, outcomes)
    else:
        if outcomes != ["none"] * LAUNCHES:
            problems.append(f"after the launches: {outcomes}, want the desktop back with no restart")
        if fl:
            problems.append(f"faults {fl}")
    seen.append(f"after each launch {outcomes}; faults {[(k_, rw, f'${a:X}', f'${pc:X}') for k_, rw, a, pc in fl]}; "
                f"logs and shots in {s.work}")
    if problems:
        return check(name, False, "; ".join(problems + seen))
    lead = (f"asserts a reproduced defect of DevOps v1.1.0 with TOS 1.00, not a working path: a program started "
            f"from a D: window never runs, the desktop loses all free memory to it and takes a bus error; "
            if tos == "1.00" else "the TOS 1.04 control: RAN7 ran both times and all memory came back; ")
    return check(name, True, lead + "; ".join(seen))


test_launch_from_d_on_tos100.__test__ = False


def test_load_after_failed_run_on_tos100(work, check, tos):
    """Lead ruling 26 (task 4 concern 1): the runner's run then load of D:\\TOOLS\\NOP0.TOS, with the Pexec(5) calls
    of GEMDRIVE's loader watched (pexec_watch). TOS 1.00 asserts a reproduced defect of DevOps v1.1.0: the run's
    Pexec(5) gives a basepage, the mode 6 that follows gets -32 (the run's exit code) and the loader never frees the
    TPA, so at the load's Pexec(5) GEMDOS has no free memory, that call returns -39 (ENSMEM), and GEMDRIVE stores
    through it as a basepage pointer: an address error writing $FFFFFFE1 (-39 + 8) at PC $F4D4E; the load is never
    answered. TOS 1.04, the control: the run exits 0, its memory comes back, and the load's basepage is the run's."""
    name = f"runload{tos.replace('.', '')}"
    kind, got = runner_card(name, tos)
    if kind == "skip":
        print(got, flush=True)
        return None
    if kind == "fail":
        return check(name, False, got)
    os.makedirs(work, exist_ok=True)
    wrapper, dumps = pexec_watch(work, tos, 5, 2)
    s, why = runner_boot(work, tos, got, env={"ATARI_HATARI": wrapper})
    if why:
        return check(name, False, why)
    problems, seen = [], []
    try:
        r = runner_req(s, "run", "path=/TOOLS/NOP0.TOS")
        st = wait_idle(s) if r.get("status") == 202 else {}
        exit_code = st.get("last_exit_code")
        ld = runner_req(s, "load", "path=/TOOLS/NOP0.TOS")
        loaded = (ld.get("body") or {}).get("basepage") if ld.get("status") == 200 else None
        if tos == "1.00":
            halted = wait_until(lambda: s.p.poll() is not None, 30, step=0.5)
            seen.append(f"serve {'stopped' if halted else 'still running'}: "
                        f"{[e.get('reason') for e in s.events('emu', 'stopped')]}")
        else:
            s.shot("after")
        errors = s.events("cart", "error")
        if errors:
            problems.append(f"cart error events: {errors[:3]}")
    finally:
        stop = s.stop()
    marks, fl = watch_marks(s), faults(s)
    rets = {m[1]: m[2] for m in marks if m[0] == "out"}
    exits = [(m[1], m[2]) for m in marks if m[0] == "exit"]
    mem = {n: gemdos_memory(ram, tos) for n, p in dumps.items() if (ram := read_bin(p)) is not None}
    free = {n: sum(x for _, x in v[0]) for n, v in mem.items()}
    seen[:0] = [f"run {r.get('status')}, exit code {exit_code}; load answered {ld.get('status')} "
                f"{ld.get('body') or ld.get('error')}; GEMDRIVE's Pexec(5) returned "
                f"{[f'${v:X}' if isinstance(v, int) and v > 0 else v for v in (rets.get(1), rets.get(2))]}; "
                f"TOS's Pexec exits {[(mode, d0 if d0 < 0 else f'${d0:X}') for mode, d0 in exits]}; free at the "
                f"calls {free}; faults {[(k_, rw, f'${a:X}', f'${pc:X}') for k_, rw, a, pc in fl]}"]
    first = rets.get(1)
    if not (isinstance(first, int) and first > 0):
        problems.append("the run's Pexec(5) gave no basepage")
    elif tos == "1.00":
        if exit_code != EINVFN or (6, EINVFN) not in exits:
            problems.append(f"the run: exit code {exit_code}, TOS's exits {exits}; want mode 6 refused with {EINVFN}")
        if rets.get(2) != ENSMEM:
            problems.append(f"the load's Pexec(5) returned {rets.get(2)}, want {ENSMEM}")
        if "in2" not in mem or free["in2"] or not any(a == first for a, _, _ in mem["in2"][1]):
            problems.append(f"at the load's Pexec(5): {mem.get('in2')}; want no free memory and the run's TPA "
                            f"(${first:X}) still allocated")
        else:
            owner = [(f"${a:X}", n, f"${o:X}") for a, n, o in mem["in2"][1] if a == first]
            seen.append(f"the run's TPA still allocated at the load: {owner}")
        want = ("Address", "writing", (ENSMEM + 8) & 0xFFFFFFFF, 0xF4D4E)
        if not fl or fl[0] != want:
            problems.append(f"first fault {fl[:1]}, want an address error writing $FFFFFFE1 at PC $F4D4E")
        if ld.get("status") == 200:
            problems.append("the load was answered 200")
    else:
        if exit_code != NOP0_EXIT:
            problems.append(f"the run's exit code {exit_code}, want {NOP0_EXIT}")
        if rets.get(2) != first or loaded != first:
            problems.append(f"the load's basepage {rets.get(2)} (runner: {loaded}), want the run's ${first:X}")
        if "in2" not in mem or free.get("in2") != free.get("in1"):
            problems.append(f"free memory {free}: the run's memory did not come back")
        if fl:
            problems.append(f"faults {fl}")
        if stop[1] != 0:
            problems.append(f"serve exit {stop}")
    seen.append(f"logs in {s.work}")
    if problems:
        return check(name, False, "; ".join(problems + seen))
    lead = ("asserts a reproduced defect of DevOps v1.1.0 with TOS 1.00, not a working path: the failed run leaks its "
            "TPA and the next load stores through Pexec's -39; " if tos == "1.00" else "the TOS 1.04 control; ")
    return check(name, True, lead + "; ".join(seen))


test_load_after_failed_run_on_tos100.__test__ = False

SIDECART = os.path.join(SCRIPTS, "sidecart.py")
RAMLOAD_SIZES = (8192, 65536)      # one adv/load chunk (P 7.3.6), then eight


def worker(s, api, *args, timeout=120):
    """scripts/sidecart.py ARGS against the emulated cartridge's HTTP interface (SIDECART_HOST=api), unchanged ->
    (exit code, its events, seconds it took)"""
    env = dict(os.environ, SIDECART_HOST=api)
    t0 = time.monotonic()
    r = subprocess.run([sys.executable, SIDECART, *args], capture_output=True, text=True, env=env, timeout=timeout)
    took = time.monotonic() - t0
    with open(os.path.join(s.work, "workers.log"), "a") as log:
        log.write(f"$ SIDECART_HOST={api} sidecart.py {' '.join(args)}\n{r.stdout}{r.stderr}exit {r.returncode} "
                  f"in {took:.2f} s\n")
    return r.returncode, [json.loads(x) for x in r.stdout.splitlines() if x.startswith("{")], took


def test_workers_drive_emulated_runner(work, check, tos):
    """Task 5: the owner's worker, unchanged, drives the emulated runner through the HTTP interface (cartapi.py), on a
    fresh boot: sidecart.py status (exit 0, the ROM's version, the runner active), then sidecart.py exec
    /TOOLS/NOP0.TOS (load, exec, its exit code, unload): exit 0 with runner_load 200 and a basepage, runner_unload 200
    with the same basepage, runner_exit exit_code 0; the runner idle afterwards with last_command PEXEC_UNLOAD and
    nothing loaded (the exit code cleared by the UNLOAD submit, P 5.3). Then sidecart.py ramload into the memory NOP0 had (freed by the unload) of one chunk and of eight:
    both 200 with the byte count, and the time per extra chunk printed (the adv/load rate). The debug stream is not
    exercised: sidecart.py's DebugTail connects to port 80 of the host part of SIDECART_HOST, so through
    127.0.0.1:<port> it opens nothing (sidecart.py exec waits 10 s for it and goes on)."""
    name = f"workers{tos.replace('.', '')}"

    def steps(s, problems, seen):
        api = (s.events("emu", "running")[0].get("cart") or {}).get("api")
        if not api or not api.startswith("127.0.0.1:"):
            problems.append(f"the running event names no loopback api: {s.events('emu', 'running')[0].get('cart')}")
            return
        code, evs, _ = worker(s, api, "status")
        ev = evs[-1] if evs else {}
        want_version = "v" + cartemu.load_rom(cart_rom())[1].version      # P 7.4.1: the release tag (ruling 37)
        if code != 0 or not ev.get("ok") or ev.get("version") != want_version or not (ev.get("runner") or {}).get("active"):
            problems.append(f"sidecart.py status: exit {code}, {ev}")
            return
        seen.append(f"status exit 0, version {ev['version']}, runner active")
        code, evs, took = worker(s, api, "exec", "/TOOLS/NOP0.TOS", "--timeout", "60")
        kinds = {e["ev"]: e for e in evs}
        ld, un, ex = kinds.get("runner_load", {}), kinds.get("runner_unload", {}), kinds.get("runner_exit", {})
        base = ld.get("basepage") or 0
        if (code != 0 or ld.get("status") != 200 or not base > 0 or un.get("status") != 200 or un.get("basepage") != base
                or ex.get("exit_code") != NOP0_EXIT or "error" in kinds):
            problems.append(f"sidecart.py exec: exit {code}, events {evs}")
            return
        seen.append(f"exec exit 0 in {took:.1f} s: load 200 basepage ${base:X}, unload 200, exit_code {NOP0_EXIT}")
        st = wait_idle(s)
        want = {"busy": False, "last_command": "PEXEC_UNLOAD", "loaded_basepage": None,
                "last_exit_code": None}                    # P 5.3: the UNLOAD submit clears the exit code
        got = {k: st.get(k) for k in want}
        if got != want:
            problems.append(f"after exec the state is {got}, want {want}")
        times = []
        for n in RAMLOAD_SIZES:
            blob = os.path.join(s.work, f"ram{n}.bin")
            with open(blob, "wb") as f:
                f.write(bytes(range(256)) * (n // 256))
            code, evs, took = worker(s, api, "ramload", blob, f"0x{base:X}", "--yes")
            ev = evs[-1] if evs else {}
            if code != 0 or ev.get("status") != 200 or (ev.get("response") or {}).get("bytes") != n:
                problems.append(f"sidecart.py ramload {n} bytes at ${base:X}: exit {code}, {ev}")
                return
            times.append(took)
        extra = (RAMLOAD_SIZES[1] - RAMLOAD_SIZES[0]) // 8192
        seen.append(f"ramload {RAMLOAD_SIZES[0]} bytes in {times[0]:.2f} s, {RAMLOAD_SIZES[1]} in {times[1]:.2f} s: "
                    f"{(times[1] - times[0]) / extra * 1000:.0f} ms per extra 8 KiB chunk")
    name, ok, detail = runner_session(work, name, tos, steps) or (name, None, None)
    if ok is None:
        return None
    return check(name, ok, detail)


test_workers_drive_emulated_runner.__test__ = False

CASES = {"tos100": (test_setup_then_g_reaches_desktop, "1.00"), "tos104": (test_setup_then_g_reaches_desktop, "1.04"),
         "reset100": (test_resets, "1.00"), "reset104": (test_resets, "1.04"),
         "wipe100": (test_gemdrive_wiped_by_auto_load, "1.00"), "wipe104": (test_gemdrive_wiped_by_auto_load, "1.04"),
         "dlist104": (test_d_lists_card_folder, "1.04"), "rccheck104": (test_rccheck_from_a_passes, "1.04"),
         "runner100": (test_runner_load_exec, "1.00"), "runner104": (test_runner_load_exec, "1.04"),
         "run100": (test_runner_run_on_tos100_reports_minus_32, "1.00"),
         "run104": (test_runner_run_on_tos100_reports_minus_32, "1.04"),
         "workers100": (test_workers_drive_emulated_runner, "1.00"),
         "workers104": (test_workers_drive_emulated_runner, "1.04"),
         "dlaunch100": (test_launch_from_d_on_tos100, "1.00"), "dlaunch104": (test_launch_from_d_on_tos100, "1.04"),
         "runload100": (test_load_after_failed_run_on_tos100, "1.00"),
         "runload104": (test_load_after_failed_run_on_tos100, "1.04")}


def main(argv):
    args = list(argv[1:])
    home = os.environ.get("ATARI_HOME") or os.path.expanduser("~/atari-st")
    work = os.path.join(home, "build", "cart-test")
    if "--work" in args[:-1]:
        i = args.index("--work")
        work = args[i + 1]
        del args[i:i + 2]
    if "--tools" in args[:-1]:
        i = args.index("--tools")
        TOOLS[0] = args[i + 1]
        del args[i:i + 2]
    work = os.path.abspath(work)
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

    if not shutil.which("hatari"):
        print("SKIP all: hatari is not on PATH", flush=True)
        return 0
    for n in names:
        w = os.path.join(work, n)
        shutil.rmtree(w, ignore_errors=True)
        try:
            case, tos = CASES[n]
            if case(w, check, tos) is None:
                skipped += 1
        except Exception as e:                    # a case that raises fails; the suite goes on
            check(n, False, f"the case raised {type(e).__name__}: {e}")
    left = [p for p in LEDGER if alive(p)]
    for p in left:
        with contextlib.suppress(ProcessLookupError):
            os.kill(p, signal.SIGKILL)
    if left:
        check("leftovers", False, f"processes still running after the cases (killed now): {left}")
    for case, fault, what in BOOT_FAULTS:
        print(f"BOOTFAULT {case}: {fault} ({what})", flush=True)
    for case, fault, what in AUTO_FAULTS:
        print(f"AUTOFAULT {case}: {fault} ({what})", flush=True)
    print(f"cart hatari tests: {sum(results)} pass, {len(results) - sum(results)} fail, {skipped} skip; "
          f"{len(BOOT_FAULTS)} boot faults; {len(AUTO_FAULTS)} AUTO start faults in {len(fault_cases(AUTO_FAULTS))} "
          f"case{'' if len(fault_cases(AUTO_FAULTS)) == 1 else 's'}; {len(LEDGER)} processes started, "
          f"{len(left)} left running", flush=True)
    capped = auto_fault_cap(AUTO_FAULTS)
    if capped:
        print(f"FAIL {capped}", flush=True)
    return 0 if results and all(results) and not capped else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
