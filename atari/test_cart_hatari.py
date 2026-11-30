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
  rccheck100, rccheck104   test_rccheck_from_a_passes under TOS 1.00 or 1.04
  dlist100, dlist104   test_d_lists_card_folder under TOS 1.00 or 1.04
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

test_rccheck_from_a_passes: an A: image (scripts/stdisk.py) with RCCHECK.TOS (from --tools, default
  /data/retro/build/remote/tools; built with atari/build.sh when absent there) as A:\\AUTO\\RCCHECK.PRG, and
  scripts/remote.py's CHECK_PATTERN as CHECK.IN in the card's REMOTE folder; serve --cart devops boots from it, G once
  the HELLO is in (lead ruling 1: RCCHECK starts from A:, never from D:). CHECK.OUT must appear in the card's REMOTE
  folder and parse (remote.parse_check_out) with seen=1 and big=ok; CHECK.BIG and CHECK.TMP must be gone; cart.log must
  hold an FOPEN write frame whose bytes start with D:\\REMOTE\\CHECK.IN and a NUL; no cart error event.
test_d_lists_card_folder: DLIST.TOS (atari/dlist.c, built into --work by atari/build.sh each run) as
  A:\\AUTO\\DLIST.PRG; the card holds DLIST_CARD plus OUT, a link to a folder outside the card. LIST.TXT, which DLIST
  writes to D:, must list DLIST_WANT (short names worked out by hand from P 4.4) and nothing else, end the listing with
  -33, and record the expected results of Dcreate, Dsetpath, Ddelete, Fattrib, Fopen, Fseek and Fclose; the other
  lines (Dfree's numbers, Dgetpath's, Fread's and Fdatime's bytes) are printed for the report.
Both: a TOS 1.00 boot that took a bus error and never gave its result is redone once (BOOTFAULT lines, counted in the
summary), as atari/test_remote_hatari.py does; the AUTO programs go on A: with the PRG fastload bit set (auto_boot).
Known on 2026-11-29 (task 3 report), each an ST or TOS side property the model does not compensate (lead ruling 2):
  - TOS 1.00 ignores fastload and clears the whole TPA, which holds GEMDRIVE ($F4000): rccheck100 and dlist100 fail
    with a bus error before the program's first D: call.
  - rccheck104 fails at RCCHECK's last step: its CHECK.TMP parses seen=1 big=ok, but Frename never reaches the
    cartridge (GEMDRIVE's Frename drive test reads a4, P Gaps 3), so CHECK.OUT never appears.
  Fixed 2026-11-29 (task 3b): on TOS 1.04 the AUTO program often never started. The ST ran on in GEMDRIVE's wait loops
    while the host answered (a frame or more of emulated time each), the timer C interrupt saved its registers there
    on the AUTO process's stack, which lies inside its own basepage, and overwrote p_defdrv; Fsfirst then failed (-34)
    or Pexec returned at once. The ST is now held at each wait loop until its answer is in (cartlink: the hold).

--work defaults to $ATARI_HOME/build/cart-test. Needs hatari. A case whose TOS image or the cartridge image is absent
is SKIPPED with the reason.

Gaps / not covered: only the colour monitor (low resolution) is exercised; the countdown's end, U, V, X and the keys
that are not emulated are covered by scripts/test_cartemu.py, not here; nothing is checked on the desktop beyond its
menu bar (drive D: has no desktop icon without a DESKTOP.INF that names it).
"""
import contextlib
import json
import os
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


class Serve:
    """emu.py serve in its own ATARI_HOME under work; stdout events collected"""

    def __init__(self, work, name, *args, card=None):
        """card: {path under the card folder: bytes, or None for a folder, or ("link", target)} made before serve
        starts"""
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
                        ATARI_EMU_FRAMES=os.path.join(base, f"atari-cart-test-{os.getuid()}-{os.path.basename(work)}-{name}"))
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


def bus_errors(s):
    try:
        with open(os.path.join(s.run, "hatari.log"), "rb") as f:
            return [line.strip() for line in f.read().decode("latin-1").splitlines() if BUS_ERROR in line]
    except FileNotFoundError:
        return []


BOOT_FAULTS = []          # (case, first bus error line, what was done)


def auto_boot(work, case, tos, auto, card, done, seconds=120):
    """serve --cart devops booting from an A: image whose AUTO folder holds auto [(host file, name)], with the card
    folder made from card (Serve's card); G once the HELLO is in; then wait up to seconds for done(serve) to be true.
    Lead ruling 1: a boot that took the suite's rare TOS 1.00 AUTO-boot fault (a bus error at PC $FC583A) and never got
    there is redone once, and reported; any other bus error fails the case with its line.
    Each AUTO program goes on the disk with the fastload bit (bit 0 of the PRG header's flags long) set: GEMDRIVE sits
    at reloc $F4000, inside the free memory GEMDOS built before the cartridge's install wrote memtop $F4000 to $436, so
    an AUTO program's basepage gets a TPA up to $F8000 and TOS clears that whole TPA when loading it unless fastload is
    set (TOS 1.04 honours the bit; TOS 1.00 does not, so there GEMDRIVE is wiped before the program runs). Observed
    2026-11-29 in Hatari, TOS 1.04: without the bit $F4000-$F5400 read all zero at the program's first instruction and
    the next trap crashed; with it they still held GEMDRIVE and DLIST ran. An ST-side property, not compensated in
    the model (lead ruling 2). -> (serve, stopped already, None) or (serve, what went wrong)"""
    fast = os.path.join(work, "fastload")
    os.makedirs(fast, exist_ok=True)
    disk = []
    for src, name in auto:
        with open(src, "rb") as f:
            prg = bytearray(f.read())
        if prg[:2] != b"\x60\x1a":
            raise RuntimeError(f"{src} is not a PRG")
        prg[25] |= FASTLOAD
        copy = os.path.join(fast, name)
        with open(copy, "wb") as f:
            f.write(prg)
        disk.append((copy, "/AUTO", name))
    img = floppy(work, disk)
    for attempt in (1, 2):
        s = Serve(work, case if attempt == 1 else f"{case}-retry", "--cart", "devops", "--boot", "floppy", "--tos",
                  tos, "--image", img, card=card)
        why = None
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
    files = [e for e in log if e["cmd"].startswith("0x04") and e["cmd"] not in QUIET and not e["dup"]]  # P 4.2 ids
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


def test_rccheck_from_a_passes(work, check, tos):
    """RCCHECK.TOS from A:\\AUTO (as RCCHECK.PRG) with the host's CHECK.IN in <card>/REMOTE: CHECK.OUT must parse with
    seen=1 and big=ok, CHECK.BIG and CHECK.TMP must be gone, the open of CHECK.IN must have come as a write frame
    carrying that path, and the cartridge must have reported no error"""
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
    s, why = auto_boot(work, name, tos, [(rccheck, "RCCHECK.PRG")], {"REMOTE/CHECK.IN": remote.CHECK_PATTERN},
                       lambda s: os.path.isfile(out(s)))
    if why:
        tmp = os.path.join(s.card, "REMOTE", "CHECK.TMP")
        extra = ""
        if os.path.isfile(tmp):
            with open(tmp, "rb") as f:
                extra = f"; CHECK.TMP {remote.parse_check_out(f.read())}"
            if not any(e["cmd"] == "0x0456" for e in cart_log(s)):
                extra += (" and no FRENAME frame: RCCHECK's Frename(CHECK.TMP, CHECK.OUT) never reached the cartridge "
                          "(the ST's Frename drive test reads a4, which Frename never sets: P Gaps 3, G:668-672)")
        return check(name, False, f"{why}; {diagnosis(s)}{extra}")
    problems = []
    with open(out(s), "rb") as f:
        text = f.read()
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
    return check(name, not problems, "; ".join(problems) or
                 f"CHECK.OUT {text.strip().decode()!r}; {len(frames)} write frames, e.g. {json.dumps(opens[0])}; "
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
    end code -33 (QUIRKS fsnext_end_33), and DLIST's further calls the results the model gives (each line recorded)"""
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
                 f"listing {entries}; " + "; ".join(f"{k} {' '.join(v)}" for k, v in rest.items()) +
                 f"; {len(write_frames(log))} write frames; commands {json.dumps(counts, sort_keys=True)}; "
                 f"LIST.TXT and logs in {s.work}")


test_d_lists_card_folder.__test__ = False

CASES = {"tos100": (test_setup_then_g_reaches_desktop, "1.00"), "tos104": (test_setup_then_g_reaches_desktop, "1.04"),
         "reset100": (test_resets, "1.00"), "reset104": (test_resets, "1.04"),
         "rccheck100": (test_rccheck_from_a_passes, "1.00"), "rccheck104": (test_rccheck_from_a_passes, "1.04"),
         "dlist100": (test_d_lists_card_folder, "1.00"), "dlist104": (test_d_lists_card_folder, "1.04")}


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
    print(f"cart hatari tests: {sum(results)} pass, {len(results) - sum(results)} fail, {skipped} skip; "
          f"{len(BOOT_FAULTS)} boot faults; {len(LEDGER)} processes started, {len(left)} left running", flush=True)
    return 0 if results and all(results) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
