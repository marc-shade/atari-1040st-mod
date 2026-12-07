#!/usr/bin/env python3
"""remote.py: the host side of ST computer use, through files in the card's /REMOTE/ folder (D:\\REMOTE\\ on the ST).

The ST side reads what the host writes there and writes its answers back (spec:
docs/superpowers/specs/2026-11-26-st-computer-use-design.md). Every file the host hands the ST is uploaded under a
temporary name and then renamed, so the ST never reads a half-written one. The card is reached through card.py
(DevOps or the File Manager, whichever manage app runs).

Verbs (JSON Lines out, one {"ev": ...} per line):
  install [--tools DIR]          upload REMOTE.ACC and RCCHECK.TOS (default $ATARI_HOME/tools) and the repository's
                                 DESKTOP.INF to /REMOTE/. Replaces kit files and their temporary files. Emits one
                                 uploaded event per file, then {"ev":"install","ok":true,"files":[...]}
  check --upload [--tool PATH]   put RCCHECK.TOS (default $ATARI_HOME/tools/RCCHECK.TOS) and CHECK.IN (64 bytes of
                                 the known pattern) in /REMOTE/, and remove a CHECK.OUT left from an earlier run
  check [--wait S]               read the CHECK.OUT that RCCHECK.TOS wrote on the ST (waiting up to S seconds,
                                 default 10): {"ev":"check","seen":bool,"write_ms":int,"read_ms":int,"api_ms":int,
                                 "big":"ok"|<what failed>}. seen: the ST read the host's CHECK.IN intact; write_ms /
                                 read_ms: the ST's own 200 Hz timing of a 32,000-byte write and read-back through
                                 GEMDRIVE; api_ms: how long the cartridge took to hand CHECK.OUT over
  send CMD...                    one batch of commands (each argument one command: remote.py send hello "tap 1E"),
                                 then wait up to 20 s for its ACK: {"ev":"send","ok":bool,"session","seq","x","y",
                                 "rez","error":[index,word]|null|"timeout","version":...,"last":...}. Session and seq
                                 live in $ATARI_REMOTE_STATE (default ~/.local/state/atari-remote.json)
  shot [--out PNG]               send "shot", fetch /REMOTE/SCREEN.PI and write it as a PNG (default
                                 ~/atari-st/remote/shot-<UTC stamp>.png): {"ev":"shot","ok":true,"png":path,"rez":n,
                                 "x":..,"y":..,"width":..,"height":..} in native pixels. An old SCREEN.PI on the card
                                 is removed first, and a timeout, an err
                                 ACK or an unusable SCREEN.PI gives {"ok":false,...} with no "png"
  status                         send "hello", show the ROM check and cache the machine's KEYTBL.BIN layout
  key SC d|u                     one keyboard edge; SC takes one or two hex digits. The ST releases held keys
                                 at the end of the batch. Use send for chords with explicit edges.
  tap SC [MODS]                  press and release one key with optional s (Shift), c (Control), a (Alternate)
  type TEXT                      send one literal argument as taps using the layout cached by status. Characters
                                 without a mapping are refused before sending any batch. Newline uses Return.
  move X Y                       the mouse: each verb is one batch of one command (mouse_command), its ACK
  click X Y [--button B]         emitted as send's is but with ev the verb's name. move: the pointer to screen pixel
  dclick X Y                     X, Y; click: move, press, release (B left or right, default left); dclick: two
  drag X1 Y1 X2 Y2               left clicks; drag: to X1 Y1, left down, to X2 Y2, left up; down / up: one edge
  down [--button B]              of button B where the pointer is. Coordinates are whole numbers >= 0; whether they
  up [--button B]                are on the screen is the ST's call (current resolution: "E 1 range" in the ACK,
                                 nothing pressed). The ST releases every button still held when a batch ends.
                                 click, dclick and drag release any held button first; chords: down/up in one batch
  wait <ms> is a batch command: remote.py send "wait 1000" hello. send and type treat their arguments literally.
Host: --host first, else $SIDECART_HOST, else sidecart.local.

For the Hatari harness and later verbs: LocalCard(root) is a host folder with the card calls Transport makes;
make_batch builds CMD.TXT and parse_ack reads ACK.TXT (formats: the plan's Protocol section).
Exit: 0 ok; 1 the ST did not see CHECK.IN or its 32 KB check failed; 2 no manage app answering; 3 the device refused,
or no CHECK.OUT in time (command verbs: also an ACK that says err, or no ACK in time);
4 bad arguments.

Gaps / not covered: run only against a fake card and Hatari (atari/test_remote_hatari.py), never yet against the
cartridge in [G] mode, so the API answering while the ST runs, and GEMDRIVE's real speed, are unmeasured. Replacing
a file deletes the old one before the rename (DevOps refuses a rename onto an existing name, per its API document,
not seen on the device): for that moment the name is absent, which the ST must treat as "nothing new". A temporary
file left by a failed rename stays on the card until the next write replaces it. LocalCard models only the rename
refusal and missing-file errors, not GEMDRIVE's limits or the device's timing.
"""
from contextlib import contextmanager
import base64
import fcntl
import json
import os
import re
import secrets
import shlex
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import card  # noqa: E402
import stprobe  # noqa: E402
from card import CardError, emit  # noqa: E402

FOLDER = "/REMOTE"


class Transport:
    """Files in the card's /REMOTE/ folder, by bare 8.3 name."""

    def __init__(self, c, folder=FOLDER, sleep=time.sleep, clock=time.monotonic):
        self.card, self.folder = c, folder
        self.sleep, self.clock = sleep, clock
        self.last_ms = None          # how long the last read that found its file took

    def path(self, name):
        return f"{self.folder}/{name}"

    def write_batch(self, name_tmp, name_final, data, *, replace=True):
        """Upload as name_tmp, then rename to name_final. With replace=False, refuse either existing name.
        Raises CardError when a step fails; name_final then holds no part of data."""
        tmp, final = self.path(name_tmp), self.path(name_final)
        self.card.put(tmp, data, overwrite=replace)
        if self.card.stat(final):
            if not replace:
                raise CardError(409, "exists", f"{final} is already on the card")
            self.card.rm(final)
        try:
            self.card.mv(tmp, final)
        except CardError as e:
            raise CardError(e.status, e.code, f"rename to {final} failed after uploading {tmp}: {e.message}") from e

    def read(self, name, *, deadline=None):
        """The file's bytes, or None when it is not there. Other failures raise CardError."""
        p = self.path(name)
        t0 = self.clock()
        try:
            data = self.card.get(p) if deadline is None else self.card.get(p, timeout=max(1, deadline - t0))
        except CardError as e:
            # the two apps word a missing file differently: the listing says whether it is there
            if deadline is None:
                entry = self.card.stat(p)
            elif (e.status == 404 or e.code == "refused") and self.clock() < deadline:
                entry = self.card.stat(p, timeout=max(1, deadline - self.clock()))
            else:
                raise
            if entry is None:
                return None
            raise
        self.last_ms = int(round((self.clock() - t0) * 1000))
        return data

    def wait_for(self, name, pred, timeout_s, interval_s=0.5, *, bounded=False):
        """Read name until pred(bytes) holds; the bytes, or None when timeout_s runs out first."""
        end = self.clock() + timeout_s
        while True:
            data = self.read(name, deadline=end if bounded else None)
            if data is not None and pred(data):
                return data
            left = end - self.clock()
            if left <= 0:
                return None
            self.sleep(min(interval_s, left) if bounded else interval_s)
            if bounded and self.clock() >= end:
                return None


class LocalCard:
    """A host folder standing in for the card's GEMDRIVE folder, with the card.Card calls Transport makes (ls, stat,
    get, put, mkdir, mkdirs, rm, mv). The Hatari harness points it at the folder Hatari serves as D:. Paths are card
    paths (card.norm: upper case 8.3); a host name in another case is found too. Refusals are CardErrors as the
    device gives them: 404 for a missing file, 409 for a rename onto an existing name (DevOps's rule) and for a put
    with overwrite=False onto one."""

    mode = "local"

    def __init__(self, root):
        self.root = os.path.abspath(root)

    def _host(self, path):
        """card path -> host path; each component that is not there under its own name is matched ignoring case"""
        p = self.root
        for part in [x for x in card.norm(path).split("/") if x]:
            q = os.path.join(p, part)
            if not os.path.lexists(q) and os.path.isdir(p):
                q = next((os.path.join(p, n) for n in sorted(os.listdir(p)) if n.upper() == part), q)
            p = q
        return p

    def ls(self, path="/", *, timeout=None):
        d = self._host(path)
        if not os.path.isdir(d):
            return []
        out = []
        for n in sorted(os.listdir(d)):
            full = os.path.join(d, n)
            is_dir = os.path.isdir(full)
            out.append({"name": n.upper(), "size": 0 if is_dir else os.path.getsize(full), "is_dir": is_dir})
        return out

    stat = card.Card.stat

    def get(self, path, *, timeout=None):
        try:
            with open(self._host(path), "rb") as f:
                return f.read()
        except (FileNotFoundError, IsADirectoryError):
            raise CardError(404, "not_found", f"{card.norm(path)} not found") from None

    def put(self, path, data, overwrite=True):
        h = self._host(path)
        if os.path.exists(h) and not overwrite:
            raise CardError(409, "exists", f"{card.norm(path)} is already there")
        if not os.path.isdir(os.path.dirname(h)):
            raise CardError(404, "not_found", f"no folder for {card.norm(path)}")
        with open(h, "wb") as f:
            f.write(bytes(data))
        return 200, {}

    def mkdir(self, path):
        os.makedirs(self._host(path), exist_ok=True)

    def mkdirs(self, path, made=None):
        self.mkdir(path)

    def rm(self, path):
        h = self._host(path)
        if not os.path.isfile(h):
            raise CardError(404, "not_found", f"{card.norm(path)} not found")
        os.unlink(h)

    def mv(self, src, dst):
        a, b = self._host(src), self._host(dst)
        if not os.path.exists(a):
            raise CardError(404, "not_found", f"{card.norm(src)} not found")
        if os.path.exists(b):
            raise CardError(409, "conflict", f"{card.norm(dst)} exists")
        os.rename(a, b)


# ---------------------------------------------------------------- batches (CMD.TXT) and answers (ACK.TXT)

HEX8 = re.compile(r"^[0-9a-f]{8}$")


def make_batch(session, seq, commands):
    """CMD.TXT: 'RC1 <session:8 hex> <seq> <count> <sum:4 hex>\\r\\n', then one command per line; sum is the 16-bit
    sum of every byte after the header line. A file of odd size gets one space after the last '\\r\\n'
    (counted in the sum): GEMDRIVE v1.1.0 hands back an odd-sized read with its
    last byte unswapped, so the file is always even."""
    if not HEX8.match(session) or not isinstance(seq, int) or seq < 0:
        raise ValueError(f"a batch needs an 8-digit lower-case hex session and a seq >= 0, not {session!r} {seq!r}")
    if not commands or any(not c.strip() or "\r" in c or "\n" in c for c in commands):
        raise ValueError("a batch is one or more commands, each one non-empty line")
    body = "".join(c.rstrip(" ") + "\r\n" for c in commands).encode("ascii")
    head_len = len(f"RC1 {session} {seq} {len(commands)} 0000\r\n")
    if (head_len + len(body)) % 2:
        body += b" "
    return f"RC1 {session} {seq} {len(commands)} {sum(body) & 0xFFFF:04x}\r\n".encode("ascii") + body


encode = make_batch      # the one implementation; the plan's name for it


ACK_HEAD = re.compile(r"^RC1 ([0-9a-f]{8}) (\d+) (ok|err) (-?\d+) (-?\d+) (\d+)$")


def decode_crash(payload):
    if payload == "none":
        return {"present": False}
    raw = base64.b64decode(payload, validate=True)
    if len(raw) != 108 or raw[:4] != bytes.fromhex("12345678"):
        raise ValueError("invalid TOS crash record")
    exception = raw[0x44]
    frame = raw[0x4c:]
    result = {"present": True, "raw_hex": raw.hex(), "exception": exception}
    if exception in (2, 3):
        result.update(access=frame[2:6].hex(), instruction=frame[6:8].hex())
        frame = frame[8:]
    result.update(sr=frame[:2].hex(), pc=frame[2:6].hex())
    return result


def parse_ack(data):
    """ACK.TXT -> {session, seq, status 'ok'|'err', ok (bool), x, y, rez, error: (command index, word) | None (index 0:
    the batch header or its count or sum), version: {...} | None}, or
    None when the first line is not an ACK. The V line (after hello) gives version and its key=value fields."""
    try:
        lines = [x.strip() for x in data.decode("ascii").split("\n") if x.strip()]
    except UnicodeDecodeError:
        return None
    m = ACK_HEAD.match(lines[0]) if lines else None
    if not m:
        return None
    a = {"session": m.group(1), "seq": int(m.group(2)), "status": m.group(3), "ok": m.group(3) == "ok", "x": int(m.group(4)),
         "y": int(m.group(5)), "rez": int(m.group(6)), "error": None, "version": None}
    for x in lines[1:]:
        f = x.split()
        if f[0] == "E" and len(f) == 3 and f[1].isdigit():
            a["error"] = (int(f[1]), f[2])
        elif f[0] == "V" and len(f) >= 3 and f[1] == "REMOTE":
            a["version"] = {"version": f[2], **dict(y.split("=", 1) for y in f[3:] if "=" in y)}
        elif f[0] == "X":
            if len(f) != 3 or f[1] != "TOS1" or "crash" in a or not a["ok"]:
                return None
            try:
                a["crash"] = decode_crash(f[2])
            except ValueError:
                return None
    return a


# ---------------------------------------------------------------- sending a batch

SEND_TIMEOUT_S = 20
LOCK_TIMEOUT_S = 20
STATE_ENV = "ATARI_REMOTE_STATE"
TYPE_BATCH_TAPS = 480  # At most 4800 body bytes, plus the RC1 header and even padding, under 5000 bytes.
# Atari ST character codes 0x80..0xFF in byte order, as used by Hatari's charset conversion.
ST_EXTENDED_CHARS = (
    "ÇüéâäàåçêëèïîìÄÅ"
    "ÉæÆôöòûùÿÖÜ¢£¥ßƒ"
    "áíóúñÑªº¿⌐¬½¼¡«»"
    "ãõØøœŒÀÃÕ¨´†¶©®™"
    "ĳĲאבגדהוזחטיכלמנ"
    "סעפצקרשתןךםףץ§∧∞"
    "αβΓπΣσµτΦΘΩδ∮φ∈∩"
    "≡±≥≤⌠⌡÷≈°∙·√ⁿ²³¯"
)


def state_path():
    return os.environ.get(STATE_ENV) or os.path.expanduser("~/.local/state/atari-remote.json")


def _read_state(path):
    try:
        with open(path) as f:
            st = json.load(f)
        if HEX8.fullmatch(st["session"]) and type(st["seq"]) is int and st["seq"] >= 0:
            return st
    except (OSError, ValueError, KeyError, TypeError):
        return {}
    return {}


def keymap(keytbl: bytes) -> dict[str, tuple[int, str]]:
    """Prefer main-block keys, then unshifted keys, then the first scan code."""
    if len(keytbl) != 384:
        raise ValueError("KEYTBL.BIN must hold three 128-byte tables")
    mapping = {"\n": (0x1C, "")}
    keypad = {}
    for offset, mods in ((0, ""), (128, "s")):
        for sc, code in enumerate(keytbl[offset:offset + 128]):
            if code:
                char = chr(code) if code < 128 else ST_EXTENDED_CHARS[code - 128]
                choices = keypad if sc in (0x4A, 0x4E) or 0x63 <= sc <= 0x72 else mapping
                choices.setdefault(char, (sc, mods))
    for char, binding in keypad.items():
        mapping.setdefault(char, binding)
    return mapping


def type_commands(text, state_file):
    if not text:
        raise ValueError("type needs one non-empty text argument")
    mapping = _read_state(state_file).get("keymap")
    if not isinstance(mapping, dict) or not mapping:
        raise ValueError("type needs a keyboard layout; run status first")
    commands = []
    for ch in text:
        entry = mapping.get(ch)
        if not isinstance(entry, list) or len(entry) != 2:
            raise ValueError(f"no key for {ch!r}")
        sc, mods = entry
        if type(sc) is not int or not 0 <= sc <= 0x7f or mods not in ("", "s"):
            raise ValueError("invalid cached keyboard layout; run status again")
        commands.append(f"tap {sc:02X}" + (f" {mods}" if mods else ""))
    return commands


class Remote:
    """Batches to the accessory over a Transport. The state file holds {"session": 8 hex digits, "seq": n}: the
    session is made when the file is created, seq counts every batch sent and is saved before the batch is written, so
    a failed or timed-out send never gives its seq to a later batch. Status adds the cached keymap."""

    def __init__(self, transport, state_file):
        self.t, self.state_file = transport, state_file

    @contextmanager
    def transaction(self):
        """Own the mailbox and any reply files for the entire operation."""
        os.makedirs(os.path.dirname(os.path.abspath(self.state_file)), exist_ok=True)
        end = self.t.clock() + LOCK_TIMEOUT_S
        with open(self.state_file + ".lock", "a") as lock:
            while True:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError as e:
                    left = end - self.t.clock()
                    if left <= 0:
                        raise CardError(0, "busy", f"another remote request holds {lock.name}") from e
                    self.t.sleep(min(0.1, left))
            yield

    def _update_state(self, layout=None):
        """Reserve a sequence or save the layout while the caller owns the transaction."""
        st = _read_state(self.state_file) or {"session": secrets.token_hex(4), "seq": 0}
        if layout is None:
            st["seq"] += 1
        else:
            st["keymap"] = layout
        tmp = self.state_file + ".tmp"
        with open(tmp, "w") as f:
            json.dump(st, f)
        os.replace(tmp, self.state_file)
        return st["session"], st["seq"]

    def send(self, cmds, timeout_s=SEND_TIMEOUT_S):
        with self.transaction():
            return self._send(cmds, timeout_s)

    def _send(self, cmds, timeout_s):
        """Write one batch and wait for its ACK: parse_ack's dict for it ('ok' tells whether every command ran), or
        {"ok": False, "error": "timeout", "last": <the last ACK read, whoever's, or None>}. Upload errors propagate."""
        session, seq = self._update_state()
        data = make_batch(session, seq, cmds)
        last = []

        def ours(b):
            a = parse_ack(b)
            if a is not None:
                last[:] = [a]
            return a is not None and a["session"] == session and a["seq"] == seq
        self.t.write_batch("CMD.TMP", "CMD.TXT", data)
        failure = {}
        try:
            got = self.t.wait_for("ACK.TXT", ours, timeout_s, 0.2, bounded=True)
        except CardError as e:
            got = None
            failure["detail"] = str(e)
        if got is None:
            return {"ok": False, "error": "timeout", "session": session, "seq": seq, "last": last[0] if last else None,
                    **failure}
        return parse_ack(got)

    def status(self, timeout_s=SEND_TIMEOUT_S):
        with self.transaction():
            res = self._send(["hello"], timeout_s)
            if not res["ok"]:
                return res
            table = self.t.read("KEYTBL.BIN")
            if table is None or len(table) != 384:
                self._update_state({})
                return {**res, "ok": False, "error": "keytbl", "detail": "missing or invalid KEYTBL.BIN"}
            self._update_state(keymap(table))
        return res


    def shot(self, out=None, timeout_s=SEND_TIMEOUT_S):
        """Send "shot" and write the ST's screen as a PNG at out (default ~/atari-st/remote/shot-<UTC stamp>.png;
        folders are made). An older SCREEN.PI is removed from the card before the batch is written, so the file read
        after this batch's ACK is the one that batch wrote. -> the ACK's dict plus "png" when a picture was written;
        no "png" (and ok False) on a timeout, an err ACK, or an ok ACK whose SCREEN.PI is missing or not a Degas
        picture of 34 + 32,000 bytes (error "screen")."""
        with self.transaction():
            old = self.t.path("SCREEN.PI")
            if self.t.card.stat(old):
                self.t.card.rm(old)
            res = self._send(["shot"], timeout_s)
            if not res["ok"]:
                return res
            data = self.t.read("SCREEN.PI")
        try:
            if data is None or len(data) != 34 + 32000:
                raise ValueError(f"SCREEN.PI is {'missing' if data is None else f'{len(data)} bytes'}")
            png = stprobe.degas_to_png(data, native=True)
        except ValueError as e:
            return {**res, "ok": False, "error": "screen", "detail": str(e)}
        if out is None:
            stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
            out = os.path.join(os.path.expanduser("~/atari-st/remote"), f"shot-{stamp}.png")
        os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
        with open(out, "wb") as f:
            f.write(png)
        return {**res, "png": out, "width": int.from_bytes(png[16:20], "big"),
                "height": int.from_bytes(png[20:24], "big")}


# ---------------------------------------------------------------- the transport check (RCCHECK.TOS)

# CHECK.IN: 64 bytes, byte i = (i * 7 + 3) & 0xFF. atari/rccheck.c holds the same definition.
CHECK_PATTERN = bytes((i * 7 + 3) & 0xFF for i in range(64))
CHECK_FIELDS = ("seen", "write_ms", "read_ms", "big")


def parse_check_out(data):
    """CHECK.OUT's 'seen=<0|1> write_ms=<n> read_ms=<n> big=<word>' and its line end -> dict, or None when it is not
    that yet. RCCHECK writes CHECK.OUT in place (Frename never reaches the cartridge on D:), so a file without its
    final \\n can be one the ST has not finished writing."""
    if not data.endswith(b"\n"):
        return None
    try:
        f = dict(x.split("=", 1) for x in data.decode("ascii").split() if "=" in x)
    except UnicodeDecodeError:
        return None
    if any(k not in f for k in CHECK_FIELDS) or f["seen"] not in ("0", "1"):
        return None
    if not (f["write_ms"].isdigit() and f["read_ms"].isdigit()):
        return None
    return {"seen": f["seen"] == "1", "write_ms": int(f["write_ms"]), "read_ms": int(f["read_ms"]), "big": f["big"]}


def default_tools():
    home = os.environ.get("ATARI_HOME") or os.path.expanduser("~/atari-st")
    return os.path.join(home, "tools")


def default_tool():
    return os.path.join(default_tools(), "RCCHECK.TOS")


def install(host, tools):
    sources = (("REMOTE.ACC", "REMOTE.TMP", os.path.join(tools, "REMOTE.ACC")),
               ("RCCHECK.TOS", "RCCHECK.TMP", os.path.join(tools, "RCCHECK.TOS")),
               ("DESKTOP.INF", "DESKTOP.TMP", os.path.join(HERE, "..", "atari", "remote_desk.inf")))
    payloads = []
    for name, tmp, src in sources:
        try:
            with open(src, "rb") as f:
                payloads.append((name, tmp, f.read()))
        except OSError as e:
            emit("error", error=f"cannot read {src}: {e.strerror}. "
                                f"Build the tools with: bash atari/build.sh {shlex.quote(tools)} remote rccheck")
            return 4

    c = card.open_card(host)
    t = Transport(c)
    c.mkdirs(FOLDER)
    files = []
    for name, tmp, data in payloads:
        t.write_batch(tmp, name, data)
        path = t.path(name)
        files.append(path)
        emit("uploaded", file=path)
    emit("install", ok=True, files=files)
    return 0


def check_upload(host, tool):
    with open(tool, "rb") as f:
        prog = f.read()
    c = card.open_card(host)
    t = Transport(c)
    c.mkdirs(FOLDER)
    if c.stat(t.path("CHECK.OUT")):
        c.rm(t.path("CHECK.OUT"))     # RCCHECK's answer from an earlier run would read as this run's
    c.put(t.path("RCCHECK.TOS"), prog, overwrite=True)
    t.write_batch("CHECKIN.TMP", "CHECK.IN", CHECK_PATTERN)
    emit("uploaded", host=host, mode=c.mode, tool=os.path.abspath(tool), bytes=len(prog),
         remote=[t.path("RCCHECK.TOS"), t.path("CHECK.IN")],
         next="on the ST in [G] mode: copy RCCHECK.TOS from D:\\REMOTE\\ to the floppy in A: and double-click it "
              "there (DevOps v1.1.0 cannot start a program from D: on TOS 1.00), then run: remote.py check")
    return 0


def check_read(host, wait_s):
    t = Transport(card.open_card(host))
    data = t.wait_for("CHECK.OUT", lambda b: parse_check_out(b) is not None, wait_s)
    if data is None:
        there = t.read("CHECK.OUT")
        emit("error", error=(f"{t.path('CHECK.OUT')} is not RCCHECK's answer: {there[:80]!r}" if there is not None else
                             f"no {t.path('CHECK.OUT')} after {wait_s} s: run RCCHECK.TOS on the ST first, from the floppy in A:, not from D:"))
        return 3
    d = parse_check_out(data)
    emit("check", seen=d["seen"], write_ms=d["write_ms"], read_ms=d["read_ms"], api_ms=t.last_ms, big=d["big"])
    return 0 if d["seen"] and d["big"] == "ok" else 1


def send_verb(host, cmds, ev="send"):
    res = Remote(Transport(card.open_card(host)), state_path()).send(cmds, SEND_TIMEOUT_S)
    emit(ev, **res)
    return 0 if res["ok"] else 3


def type_verb(host, text):
    state = state_path()
    cmds = type_commands(text, state)
    r = Remote(Transport(card.open_card(host)), state)
    with r.transaction():
        for i in range(0, len(cmds), TYPE_BATCH_TAPS):
            res = r._send(cmds[i:i + TYPE_BATCH_TAPS], SEND_TIMEOUT_S)
            if res.get("status") == "err":
                error = res["error"]
                preceding = max(0, error[0] - 1) if error else 0
                emit("error", typed=i + preceding, **res)
                return 3
            if not res["ok"]:
                break
    emit("type", **res)
    return 0 if res["ok"] else 3


def keyboard_command(verb, args):
    if not args or not re.fullmatch(r"[0-9a-fA-F]{1,2}", args[0]):
        raise ValueError(f"{verb}: scancode takes one or two hex digits")
    sc = args[0].upper().zfill(2)
    if verb == "key":
        if len(args) != 2 or args[1] not in ("d", "u"):
            raise ValueError("usage: remote.py key SC d|u")
        return f"key {sc} {args[1]}"
    if len(args) > 2 or (len(args) == 2 and not re.fullmatch(r"[sca]*", args[1])):
        raise ValueError("tap modifiers can use only s, c and a")
    mods = args[1] if len(args) == 2 else ""
    flags = "".join(m for m in "sca" if m in mods)
    return f"tap {sc}" + (f" {flags}" if flags else "")


# verb -> how many coordinates, whether --button is taken
MOUSE_VERBS = {"move": (2, False), "click": (2, True), "dclick": (2, False), "drag": (4, False), "down": (0, True),
               "up": (0, True)}
BUTTONS = {"left": "l", "right": "r"}


def mouse_command(verb, args):
    """remote.py's mouse verb arguments -> the batch command (the plan's Protocol): 'click 10 20 --button left' ->
    'click 10 20 l'. The button defaults to left. Raises ValueError for anything else."""
    n, takes_button = MOUSE_VERBS[verb]
    args = list(args)
    button = "left"
    if "--button" in args:
        i = args.index("--button")
        if not takes_button or i + 1 >= len(args) or args[i + 1] not in BUTTONS:
            raise ValueError(f"{verb}: --button takes left or right" if takes_button else f"{verb} takes no --button")
        button = args[i + 1]
        del args[i:i + 2]
    if len(args) != n or not all(re.fullmatch(r"[0-9]{1,5}", a) for a in args):
        raise ValueError(f"{verb} needs {n} pixel coordinates (whole numbers >= 0), not {' '.join(args) or 'none'}")
    words = [verb, *[str(int(a)) for a in args]]
    if takes_button:
        words.append(BUTTONS[button])
    return " ".join(words)


def shot_verb(host, out):
    res = Remote(Transport(card.open_card(host)), state_path()).shot(out, SEND_TIMEOUT_S)
    emit("shot", **res)
    return 0 if res["ok"] else 3


def main(argv):
    args = list(argv[1:])
    host = card.DEFAULT_HOST
    if len(args) >= 2 and args[0] == "--host":
        host = args[1]
        args = args[2:]
    if not args or args[0] not in ("install", "check", "send", "status", "shot", "key", "tap", "type", *MOUSE_VERBS):
        print(__doc__)
        return 4
    rest = args[1:]
    try:
        if args[0] == "install":
            if rest and (len(rest) != 2 or rest[0] != "--tools" or not rest[1]):
                raise ValueError("usage: remote.py install [--tools DIR]")
            return install(host, rest[1] if rest else default_tools())
        if args[0] == "status":
            r = Remote(Transport(card.open_card(host)), state_path())
            res = r.status(SEND_TIMEOUT_S)
            emit("send", **res)
            return 0 if res["ok"] else 3
        if args[0] == "shot":
            if rest and (rest[0] != "--out" or len(rest) != 2):
                emit("error", error="usage: remote.py shot [--out PNG]")
                return 4
            return shot_verb(host, rest[1] if rest else None)
        if args[0] in MOUSE_VERBS:
            return send_verb(host, [mouse_command(args[0], rest)], args[0])
        if args[0] in ("key", "tap"):
            return send_verb(host, [keyboard_command(args[0], rest)], args[0])
        if args[0] == "type":
            if len(rest) != 1:
                raise ValueError("usage: remote.py type TEXT")
            return type_verb(host, rest[0])
        if args[0] == "send":
            if not rest:
                emit("error", error="send needs at least one command, e.g. remote.py send hello")
                return 4
            return send_verb(host, rest)
        if "--upload" in rest:
            tool = rest[rest.index("--tool") + 1] if "--tool" in rest[:-1] else default_tool()
            if not os.path.isfile(tool):
                emit("error", error=f"{tool} is not there: build it with atari/build.sh OUTDIR rccheck, or pass --tool PATH")
                return 4
            return check_upload(host, tool)
        wait_s = float(rest[rest.index("--wait") + 1]) if "--wait" in rest[:-1] else 10.0
        return check_read(host, wait_s)
    except ValueError as e:
        emit("error", error=str(e))
        return 4
    except CardError as e:
        wrong = e.code in ("no_manage_app", "unreachable", "not_json", "http_404", "http_405")
        emit("error", error=str(e), status=e.status, code=e.code)
        return 2 if wrong else 3


if __name__ == "__main__":
    sys.exit(main(sys.argv))
