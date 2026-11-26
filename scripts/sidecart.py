#!/usr/bin/env python3
"""sidecart.py: talk to a SidecarTridge Multi-device running the DevOps app.

The DevOps microfirmware (md-devops) serves an HTTP API on port 80 with no
authentication: /api/v1/ping, /system/health, /gemdrive/{volume,files,folders},
/runner/..., /debug/log. This is a clean-room client over urllib and a raw
socket (for the debug stream) against the endpoints documented at
docs.sidecartridge.com and in md-devops docs/api.md, read 2026-10-24. Output is
JSON Lines, one {"ev": ...} per line, with the same track/progress/image_*
events as floppylab.py so the mod shares one parser.

Usage:
  sidecart.py [--host H] status              ping, health, volume and runner in one 'sidecart' event
  sidecart.py ls [PATH]                       list a GEMDRIVE folder (default /)
  sidecart.py tree [PATH]                     list a folder and everything under it: one 'listing' per
                                              folder, 'unlistable' for folders the device will not list,
                                              a 'tree' summary last
  sidecart.py get REMOTE LOCAL                download a file from the card
  sidecart.py put LOCAL REMOTE [--overwrite]  upload (4 MB cap, FAT 8.3 names)
  sidecart.py rm REMOTE --yes | rmdir REMOTE --yes (empty folder)   delete with no backup (refused without --yes)
  sidecart.py mkdir REMOTE | mv FROM TO | mvdir FROM TO
  sidecart.py remove REMOTE --backup DIR [--known LOCAL]
        delete a file or a whole folder the careful way: every file is downloaded into DIR
        first and its size checked against the listing (--known LOCAL: a single file is also
        compared byte for byte with LOCAL); each copy is a new file in DIR (never over an
        existing one, never through a link), flushed to the disk and read back. Nothing is
        deleted unless every copy checks out, and a folder with an unlistable subfolder is
        refused. Each file is downloaded again just before its delete and is left alone, with
        everything after it, when it no longer matches its copy. Files go first, folders last,
        deepest first.
  sidecart.py runner                          runner status
  sidecart.py exec [--yes] PATH [--timeout S] [CMDLINE...]   (in that order; PATH never starts with '-')
        run a program on the ST and wait for its exit code: load (Pexec 3), exec
        (Pexec 4), unload (Mfree), relaying its debug output. Works on every TOS.
        exec, run and load of STWRITE need --yes before the path (it writes over drive A:).
  sidecart.py run PATH [CMDLINE...]           the runner's own Pexec(0) run: TOS 1.04+ only.
        On TOS 1.00/1.02 the GEMDRIVE loader's final Pexec(6) returns -32 without
        running the program and leaks the TPA, so the NEXT run bombs (md-devops v1.1.0).
  sidecart.py load PATH [CMDLINE...] | unload | meminfo
  sidecart.py reset --yes                     reset the ST from the VBL hook (md-devops calls it a cold reset;
                                              works when a program has bombed)
  sidecart.py cd PATH                         change the runner's working folder (Dsetpath)
  sidecart.py res low|med                     switch the ST's screen resolution (colour monitors only)
  sidecart.py adv                             advanced runner state: hook installed, which vector
  sidecart.py adv-meminfo                     memory snapshot read from inside the VBL hook (works when wedged)
  sidecart.py jump ADDRESS --yes              rte to ADDRESS (even, 24 bit) from the VBL hook; crashes the ST
                                              when the address holds no code
  sidecart.py ramload FILE ADDRESS [--size N] --yes
                                              copy a host file into the ST's RAM at ADDRESS through the VBL hook
  sidecart.py log [SECONDS]                   stream the debug window (default 60 s)
  sidecart.py image NAME [--folder /FLOPPIES] [--drive C] [--out LOCAL]
                   [--tool-local P] [--tool-remote /TOOLS/STIMAGE.TOS] [--timeout 900]
        run STIMAGE.TOS on the ST to dump the disk in its drive A: to
        <drive>:\\<folder>\\NAME.ST, draw progress from the debug stream, then
        pull the image to LOCAL (default $ATARI_HOME/floppies/NAME.ST) and sniff it.
  sidecart.py write IMAGE --yes [--format] [--noverify] [--drive C] [--remote /TOOLS/STWRITE.ST]
                   [--tool-local P] [--tool-remote /TOOLS/STWRITE.TOS] [--timeout 1500]
        write a raw .ST (or .MSA) image to the floppy in the ST's drive A: with STWRITE.TOS.
        IMAGE is a file on this host (uploaded to --remote first) or, when no such local
        file exists, a path on the card. EVERYTHING on that floppy is replaced, hence --yes.
        --format lays every track down first (blank or foreign disks, 9 or 10 sectors);
        every track is read back and compared unless --noverify. Double density only:
        the 1040ST's drive cannot write an 18-sector image.

Host: --host, else $SIDECART_HOST, else sidecart.local (a host without mDNS needs
the cartridge's IP address there). Files on this host: $ATARI_HOME, else ~/atari-st
(floppies/ for images, tools/ for the built ST programs).
Exit codes: 0 ok; 1 partial image; 2 device unreachable or another app answering (an HTTP 404/405
without md-devops's error envelope); 3 the API refused;
4 bad arguments or tool missing; 5 the ST program failed; 6 timeout.

Known device quirk (md-devops v1.1.0, measured 2026-10-26): listing a folder whose
path is 48 characters or longer drops the connection (a fixed 80 byte buffer for the
JSON opener in handle_files_list); files in such folders can still be fetched and put.
`ls` reports it as the error code `listing_dropped`, `tree` as an 'unlistable' event.

Gaps / not covered: the runner must be active or every run returns 409 (it starts
by itself about 20 s after the DevOps setup menu appears if no key is pressed, or
at once with [U]); `write --format` has never run on real hardware and cannot be
tested in Hatari (see atari/test_write_hatari.py); the API has no auth, so this trusts the
LAN; the debug ring drops bytes when nobody reads it, which is why the stream is
opened before the program starts; launching or installing SidecarTridge apps is
booster.py (the Booster app manager), not the DevOps API.
"""
import base64
import http.client
import json
import os
import re
import select
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_HOST = os.environ.get("SIDECART_HOST") or "sidecart.local"
ATARI_HOME = os.environ.get("ATARI_HOME") or os.path.expanduser("~/atari-st")
LIST_PATH_DROP = 48  # md-devops v1.1.0 drops the listing of a folder whose path is this long or longer
NAME83 = re.compile(r"^[A-Z0-9!#$%&'()\-@^_`{}~]{1,8}(\.[A-Z0-9!#$%&'()\-@^_`{}~]{1,3})?$")
MAX_PUT = 4 * 1024 * 1024
DEFAULT_TOOL_LOCAL = os.path.join(ATARI_HOME, "tools", "STIMAGE.TOS")
DEFAULT_TOOL_REMOTE = "/TOOLS/STIMAGE.TOS"
DEFAULT_IMAGES = os.path.join(ATARI_HOME, "floppies")
DEFAULT_WRITER_LOCAL = os.path.join(ATARI_HOME, "tools", "STWRITE.TOS")
DEFAULT_WRITER_REMOTE = "/TOOLS/STWRITE.TOS"
DEFAULT_WRITE_REMOTE = "/TOOLS/STWRITE.ST"   # scratch copy of a host image; never one of the library images
RUNNER_OFF = ("runner inactive: it starts by itself about 20 s after the DevOps setup menu appears "
              "(or at once with [U] on the Atari)")


# A caller that keeps a run log sets SINK to a function of one event; every event printed here also goes to it.
SINK = None


def emit(ev, **fields):
    fields["ev"] = ev
    fields["t"] = round(time.time(), 3)
    sys.stdout.write(json.dumps(fields) + "\n")
    sys.stdout.flush()
    if SINK:
        SINK(dict(fields))


class ApiError(Exception):
    def __init__(self, status, code, message):
        super().__init__(f"{status} {code}: {message}")
        self.status, self.code, self.message = status, code, message


NOT_DEVOPS = "the answer is not DevOps's (no md-devops error envelope): another cartridge app is running, so DevOps must be launched first"


def not_devops(e):
    """True for an HTTP error without md-devops's JSON envelope on a missing route: another app on the cartridge
    answered (md-devops docs/api.md: every non-2xx JSON response carries {"ok", "code", "message"})."""
    return e.code in ("http_404", "http_405")


def norm_path(p):
    """GEMDRIVE path: forward slashes, upper case, FAT 8.3 components, no '..'."""
    p = (p or "/").replace("\\", "/").strip()
    parts = [x for x in p.split("/") if x not in ("", ".")]
    if any(x == ".." for x in parts):
        raise ValueError("no .. in GEMDRIVE paths")
    parts = [x.upper() for x in parts]
    for x in parts:
        if not NAME83.match(x):
            raise ValueError(f"{x!r} is not a FAT 8.3 name")
    return "/" + "/".join(parts)


def resolve(host):
    try:
        return socket.gethostbyname(host)
    except OSError:
        return None


class Client:
    def __init__(self, host, timeout=15):
        self.host = host
        self.base = f"http://{host}/api/v1"
        self.timeout = timeout

    def req(self, method, path, body=None, raw=False, timeout=None):
        headers = {}
        data = None
        if isinstance(body, (bytes, bytearray)):
            data = bytes(body)
            headers["Content-Type"] = "application/octet-stream"
        elif body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        elif method in ("POST", "PUT", "DELETE"):
            data = b""
        r = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(r, timeout=timeout or self.timeout) as resp:
                payload = resp.read()
                if raw:
                    return resp.status, payload
                return resp.status, (json.loads(payload) if payload.strip() else {})
        except urllib.error.HTTPError as e:
            payload = e.read()
            try:
                d = json.loads(payload)
            except ValueError:
                d = {}
            raise ApiError(e.code, d.get("code") or f"http_{e.code}", d.get("message") or payload[:200].decode("latin-1"))
        except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as e:
            raise ApiError(0, "unreachable", str(getattr(e, "reason", e)))

    def files_url(self, rel):
        return "/gemdrive/files" + urllib.parse.quote(norm_path(rel))

    def folders_url(self, rel):
        return "/gemdrive/folders" + urllib.parse.quote(norm_path(rel))

    def ls(self, path="/", *, timeout=None):
        p = norm_path(path)
        try:
            return self.req("GET", "/gemdrive/files?" + urllib.parse.urlencode({"path": p}), timeout=timeout)[1]
        except ApiError as e:
            if e.code == "unreachable" and len(p) >= LIST_PATH_DROP:
                raise ApiError(0, "listing_dropped", f"{p}: the device drops folder listings for paths of "
                               f"{LIST_PATH_DROP}+ characters (md-devops v1.1.0); its files can still be fetched")
            raise

    def get(self, rel, *, timeout=180):
        return self.req("GET", self.files_url(rel), raw=True, timeout=timeout)[1]

    def put(self, rel, data, overwrite=False):
        if len(data) > MAX_PUT:
            raise ValueError(f"{len(data)} bytes is over the 4 MB upload cap")
        return self.req("PUT", self.files_url(rel) + f"?overwrite={1 if overwrite else 0}", body=data, timeout=300)

    def rm(self, rel):
        return self.req("DELETE", self.files_url(rel))

    def mkdir(self, rel):
        return self.req("POST", self.folders_url(rel))

    def rmdir(self, rel):
        return self.req("DELETE", self.folders_url(rel))

    def mv(self, rel, to):
        return self.req("POST", self.files_url(rel) + "/rename", body={"to": norm_path(to)})

    def mvdir(self, rel, to):
        return self.req("POST", self.folders_url(rel) + "/rename", body={"to": norm_path(to)})

    def runner(self):
        return self.req("GET", "/runner")[1]

    def run(self, path, cmdline=""):
        return self.req("POST", "/runner/run", body={"path": norm_path(path), "cmdline": cmdline[:127]})

    def reset(self):
        return self.req("POST", "/runner/reset")

    # The load / exec / unload trio uses Pexec modes 3 and 4 plus Mfree, which every TOS has.
    # `run` (Pexec 0) ends in the loader calling Pexec mode 6, which TOS 1.00 and 1.02 refuse
    # with -32 and which then leaks the TPA, so the next run bombs (md-devops v1.1.0 gemdrive.s).
    def load(self, path, cmdline=""):
        return self.req("POST", "/runner/load", body={"path": norm_path(path), "cmdline": cmdline[:127]}, timeout=25)

    def exec_(self):
        return self.req("POST", "/runner/exec")

    def unload(self):
        return self.req("POST", "/runner/unload", timeout=15)

    def meminfo(self):
        return self.req("GET", "/runner/meminfo", timeout=8)[1]

    def cd(self, path):
        return self.req("POST", "/runner/cd", body={"path": norm_path(path)})

    def res(self, rez):
        return self.req("POST", "/runner/res", body={"rez": rez})

    # The advanced runner works from inside the ST's VBL interrupt, so it still answers
    # when the foreground program is wedged or has bombed.
    def adv(self):
        return self.req("GET", "/runner/adv")[1]

    def adv_meminfo(self):
        return self.req("POST", "/runner/adv/meminfo", timeout=8)[1]

    def jump(self, address):
        return self.req("POST", "/runner/adv/jump", body={"address": f"0x{address:X}"})

    def adv_load(self, address, data, size=None):
        q = {"address": f"0x{address:X}"}
        if size is not None:
            q["size"] = str(size)
        return self.req("POST", "/runner/adv/load?" + urllib.parse.urlencode(q), body=bytes(data), timeout=300)


def parse_address(text):
    """Decimal, 0xHEX or $HEX; must be even and fit 24 bits (the 68000 address bus)."""
    t = text.strip()
    value = int(t[1:], 16) if t.startswith("$") else int(t, 0)
    if value < 0 or value > 0xFFFFFF or value % 2:
        raise ValueError(f"{text}: an address must be even and within $0..$FFFFFF")
    return value


def launch(c, path, cmdline):
    """load then exec; returns (runner state before exec, start time). Raises ApiError on a refused load, and on an
    exec that failed: a program the runner still holds merely loaded is freed first (code kept, message says so);
    when the runner shows it running, or cannot say, its memory is left alone (code exec_uncertain)."""
    for attempt in range(3):
        try:
            status, d = c.load(path, cmdline)
            break
        except ApiError as e:
            if e.code == "program_already_loaded":
                c.unload()
            elif e.code == "unreachable" and attempt < 2:
                # seen live: the device resets the first connection after a large upload
                emit("log", text=f"load: {e}; retrying")
                time.sleep(2)
            else:
                raise
    else:
        raise ApiError(0, "load_failed", f"{path}: no load succeeded after 3 tries")
    emit("runner_load", path=norm_path(path), cmdline=cmdline, status=status, basepage=d.get("basepage"))
    before = c.runner()
    try:
        status, d = c.exec_()
    except ApiError as e:
        try:
            r = c.runner()
        except ApiError:
            r = None
        if r and not r.get("busy") and r.get("last_command") == "PEXEC_LOAD" and r.get("loaded_basepage"):
            finish(c)
            err = ApiError(e.status, e.code, f"exec of {norm_path(path)} failed ({e.message}); the loaded program was freed")
        else:
            seen = ("busy" if r.get("busy") else f"last command {r.get('last_command')}") if r else "no answer"
            err = ApiError(e.status, "exec_uncertain", f"exec of {norm_path(path)}: {e.message}; the runner reports {seen}: "
                           f"the program may be running on the ST, so its memory was left alone (sidecart.py unload "
                           f"frees it once it has ended)")
        err.stage = "exec"
        raise err
    emit("runner_exec", path=norm_path(path), status=status, response=d)
    return before, time.time()


DEFAULT_EMUTOS_REMOTE = "/TOOLS/EMUTOS.PRG"


def ensure_emutos(c, remote=DEFAULT_EMUTOS_REMOTE, wait=150, notes=None):
    """Start the RAM version of EmuTOS through the runner when the ST still runs its ROM TOS.

    Seen live 2026-10-24 on a TOS 1.00 1040ST with md-devops v1.1.0: programs run by the
    runner under ROM TOS crash inside the GEMDRIVE code (a user-mode read of _nflops at $4A6),
    and under EmuTOS 1.4 (emu256us.prg) they run clean. The OS header pointer at $4F2
    (meminfo `basepage`) is $FC0000 for the ROM and a RAM address once EmuTOS is loaded.
    The DevOps runner starts before the AUTO folder, so this cannot happen at boot.
    Returns True when the ST runs a RAM OS at the end. When it returns False, the reason is
    logged and, given a list as notes, appended to it."""
    def no(why):
        emit("log", text=why)
        if notes is not None:
            notes.append(why)
        return False

    try:
        m = c.meminfo()
    except ApiError as e:
        return no(f"meminfo failed, so which OS runs is unknown: {e}")
    header = m.get("basepage")
    if not isinstance(header, int):
        return no(f"meminfo gave no OS header address (basepage {header!r}), so which OS runs is unknown")
    if header < 0xE00000:
        emit("log", text=f"OS already in RAM (header at {header:#x}); EmuTOS not reloaded")
        return True
    emit("log", text=f"ROM TOS (header at {header:#x}): starting EmuTOS from {remote}")
    try:
        launch(c, remote, "")
    except ApiError as e:
        return no(f"the Atari runs ROM TOS and EmuTOS could not be started: {e}")
    time.sleep(15)
    deadline = time.time() + wait
    said = None
    while time.time() < deadline:
        try:
            m = c.meminfo()
            header = m.get("basepage")
            if isinstance(header, int) and header < 0xE00000:
                emit("log", text=f"EmuTOS running (OS header at {header:#x}, membottom {m.get('membottom')})")
                return True
            now = f"OS header at {header:#x}" if isinstance(header, int) else f"no OS header address ({header!r})"
        except ApiError as e:
            now = f"meminfo failed: {e}"
        if now != said:
            emit("log", text=f"waiting for EmuTOS: {now}")
            said = now
        time.sleep(5)
    return no(f"EmuTOS was started but not seen running within {wait:g} s (last: {said})")


LOST = "the program never returned: the runner is idle again with no exit code (the ST crashed or restarted)"


def wait_exit(c, before, started, timeout, on_tick=None, stop=None):
    """Poll the runner until the exec that followed `before` reports an exit code. Returns the state, or None on
    timeout. A runner that was busy with the exec and is idle again without a finish time or an exit code has lost
    the program (seen 2026-11-23: STPROBE crashed, TOS restarted, the runner came back 65 s in); that state is
    returned at once with "lost": True instead of waiting out the timeout. `stop` is asked after every poll that
    brought no exit code; when it answers true the wait ends with {"stopped": True} (a program that announced it
    will never return)."""
    seen_busy = False
    while time.time() - started < timeout:
        if on_tick:
            on_tick()
        try:
            r = c.runner()
        except ApiError as e:
            emit("log", text=f"runner poll failed: {e}")
            r = None
        if r and r.get("last_finished_at_ms") != before.get("last_finished_at_ms") and r.get("last_exit_code") is not None:
            return r
        if stop and stop():
            return {"stopped": True}
        if r and r.get("busy"):
            seen_busy = True
        elif (r and seen_busy and r.get("last_command") == "PEXEC_EXEC" and r.get("last_finished_at_ms") is None
              and r.get("last_exit_code") is None):
            return {**r, "lost": True}
        time.sleep(0.5)
    return None


def wait_back(c, timeout, on_tick=None):
    """After the ST restarted: wait until the runner is active and idle again and the ST answers meminfo. Returns
    (seconds waited, meminfo), or None on timeout. The runner's state alone is the cartridge's view; meminfo is
    answered by the ST, so it is the evidence that the ST's side of the runner is alive. It is a command to the
    ST and is not sent while the runner is inactive or busy."""
    started = time.time()
    said = None
    while time.time() - started < timeout:
        if on_tick:
            on_tick()
        try:
            r = c.runner()
            if r.get("active") and not r.get("busy"):
                return round(time.time() - started, 1), c.meminfo()
            now = f"runner active={r.get('active')} busy={r.get('busy')}"
        except ApiError as e:
            now = str(e)
        if now != said:
            emit("log", text=f"waiting for the ST: {now}")
            said = now
        time.sleep(2)
    return None


def finish(c):
    """Free the basepage after a run; a failure here is reported, not fatal."""
    try:
        status, d = c.unload()
        emit("runner_unload", status=status, basepage=d.get("basepage"))
    except ApiError as e:
        emit("log", text=f"unload: {e}")


class DebugTail(threading.Thread):
    """Reads GET /debug/log (a chunked, long-lived stream) over a raw socket so it
    can be stopped cleanly from another thread; decoded lines land in .lines."""

    def __init__(self, host):
        super().__init__(daemon=True)
        self.host = host
        self.lines = []
        self.lock = threading.Lock()
        self.opened = threading.Event()
        self.stopping = threading.Event()
        self.error = None
        self.sock = None
        # SIDECART_RAW=<file>: keep the undecoded stream (chunk framing included) for tracing.
        # The device takes about two connections at a time, so a second reader is no option.
        raw = os.environ.get("SIDECART_RAW")
        self.raw = open(raw, "ab") if raw else None

    def stop(self):
        self.stopping.set()
        if self.sock:
            try:
                self.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def wait_open(self, seconds=10):
        """Wait for the stream to open: None when it did, else what went wrong (its error, or that it is still not
        open after the wait)."""
        if not self.opened.wait(seconds):
            return f"the debug stream did not open within {seconds:g} s"
        return self.error

    def take(self):
        with self.lock:
            out, self.lines = self.lines, []
        return out

    # Connecting and reading the headers must end within this many seconds, so a caller's opened.wait(10) always
    # finds either an open stream or an error (a server that accepts and then says nothing used to hang the reader).
    HEADER_SECONDS = 8.0

    def run(self):
        try:
            deadline = time.time() + self.HEADER_SECONDS
            self.sock = socket.create_connection((self.host, 80), timeout=5)
            self.sock.sendall(f"GET /api/v1/debug/log HTTP/1.1\r\nHost: {self.host}\r\nConnection: close\r\n\r\n".encode())
            buf = b""
            while b"\r\n\r\n" not in buf:
                left = deadline - time.time()
                if left <= 0:
                    raise OSError(f"no headers from the debug stream within {self.HEADER_SECONDS:g} s")
                self.sock.settimeout(left)
                try:
                    chunk = self.sock.recv(4096)
                except socket.timeout:
                    raise OSError(f"no headers from the debug stream within {self.HEADER_SECONDS:g} s")
                if not chunk:
                    raise OSError("stream closed before headers")
                buf += chunk
            self.sock.settimeout(None)
            head, buf = buf.split(b"\r\n\r\n", 1)
            status = head.split(b"\r\n", 1)[0].decode("latin-1")
            if " 200 " not in status + " ":
                raise OSError(f"debug stream refused: {status}")
            chunked = b"chunked" in head.lower()
            self.opened.set()
            state = {"buf": b"", "text": b"", "left": -1, "ended": False}

            def feed(data):
                """Decode the chunk framing of data (any split), keep complete lines in .lines."""
                if not chunked:
                    state["text"] += data
                else:
                    state["buf"] += data
                    while not state["ended"]:
                        if state["left"] < 0:
                            if b"\r\n" not in state["buf"]:
                                break
                            size_line, state["buf"] = state["buf"].split(b"\r\n", 1)
                            try:
                                state["left"] = int(size_line.split(b";")[0].strip() or b"0", 16)
                            except ValueError:
                                state["left"] = 0
                            if state["left"] == 0:
                                state["ended"] = True       # the last chunk: the server ends the stream
                                break
                        take = min(state["left"], len(state["buf"]))
                        state["text"] += state["buf"][:take]
                        state["buf"] = state["buf"][take:]
                        state["left"] -= take
                        if state["left"] > 0:
                            break
                        if len(state["buf"]) < 2:
                            break                            # wait for the CRLF after the chunk
                        if state["buf"][:2] == b"\r\n":
                            state["buf"] = state["buf"][2:]
                        state["left"] = -1
                while b"\n" in state["text"]:
                    line, state["text"] = state["text"].split(b"\n", 1)
                    with self.lock:
                        self.lines.append(line.decode("latin-1").rstrip("\r"))

            if buf:
                if self.raw:
                    self.raw.write(buf)
                    self.raw.flush()
                feed(buf)                    # body bytes that arrived with the headers
            while not self.stopping.is_set() and not state["ended"]:
                ready, _, _ = select.select([self.sock], [], [], 0.5)
                if not ready:
                    continue
                data = self.sock.recv(4096)
                if not data:
                    if chunked and not self.stopping.is_set():
                        self.error = "the debug stream closed before its end (no last chunk)"
                    break
                if self.raw:
                    self.raw.write(data)
                    self.raw.flush()
                feed(data)
            if state["text"].strip():
                with self.lock:
                    self.lines.append(state["text"].decode("latin-1").rstrip("\r"))
        except OSError as e:
            if not self.stopping.is_set():
                self.error = str(e)
        finally:
            self.opened.set()
            if self.sock:
                try:
                    self.sock.close()
                except OSError:
                    pass


# ---- commands ----

def cmd_status(c):
    try:
        ping = c.req("GET", "/ping")[1]
    except ApiError as e:
        emit("sidecart", ok=False, host=c.host, ip=resolve(c.host), error=str(e))
        return 2
    health = c.req("GET", "/system/health")[1]
    try:
        vol = c.req("GET", "/gemdrive/volume")[1]
    except ApiError as e:
        vol = {"error": e.code}
    runner = c.runner()
    debug = c.req("GET", "/debug")[1]
    emit("sidecart", ok=True, host=c.host, ip=resolve(c.host), version=ping.get("version"),
         uptime_s=ping.get("uptime_s"), wifi=health.get("wifi"), heap_free=(health.get("heap") or {}).get("free"),
         crash_count=(health.get("reset") or {}).get("crash_count"),
         volume={"total_b": vol.get("total_b"), "free_b": vol.get("free_b"), "fs": vol.get("fs_type"), "error": vol.get("error")},
         runner={k: runner.get(k) for k in ("active", "busy", "cwd", "last_command", "last_path", "last_exit_code")},
         debug={k: debug.get(k) for k in ("ring_used", "bytes_dropped", "usbcdc_attached")})
    return 0


def cmd_ls(c, path):
    d = c.ls(path)
    emit("listing", path=norm_path(path), entries=d.get("entries", []), truncated=d.get("truncated", False))
    return 0


def walk(c, top, files, folders, unlistable):
    """Everything under top: files -> [(path, size)], folders -> [path], unlistable -> [(path, error)]."""
    try:
        d = c.ls(top)
    except ApiError as e:
        if e.code == "listing_dropped":
            unlistable.append((top, e.message))
            emit("unlistable", path=top, error=e.message)
            return
        raise
    entries = d.get("entries", [])
    emit("listing", path=top, entries=entries, truncated=d.get("truncated", False))
    for e in entries:
        p = top.rstrip("/") + "/" + e["name"]
        if e.get("is_dir"):
            folders.append(p)
            walk(c, p, files, folders, unlistable)
        else:
            files.append((p, int(e.get("size", 0))))


class BackupError(Exception):
    """A backup copy that could not be made safely; nothing may be deleted on the strength of it."""


def _fsync_dir(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def keep_backup(backup_dir, rel, data):
    """Write one backup copy at backup_dir/rel and return its path. The copy is a new file (an existing file is never
    overwritten), no link below backup_dir is followed (so it cannot land outside it), it is flushed to the disk with
    its folder, and it is read back and compared with data. Any failure raises BackupError."""
    try:
        os.makedirs(backup_dir, exist_ok=True)
        folder = backup_dir
        for part in [x for x in rel.strip("/").split("/")[:-1] if x]:
            folder = os.path.join(folder, part)
            if os.path.islink(folder):
                raise BackupError(f"{folder} is a link: a backup is never written through one")
            if not os.path.isdir(folder):
                os.mkdir(folder)
                _fsync_dir(os.path.dirname(folder))
        dest = os.path.join(folder, rel.rstrip("/").rsplit("/", 1)[-1])
        try:
            fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o644)
        except FileExistsError:
            raise BackupError(f"{dest} already exists (or is a link): a backup is never overwritten")
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        _fsync_dir(folder)
        with open(dest, "rb") as f:
            back = f.read()
    except OSError as e:
        raise BackupError(f"backup of {rel} into {backup_dir}: {e}")
    if back != data:
        raise BackupError(f"{dest} reads back {len(back)} bytes that differ from the {len(data)} downloaded")
    return dest


def cmd_tree(c, path):
    top = norm_path(path)
    files, folders, unlistable = [], [], []
    walk(c, top, files, folders, unlistable)
    emit("tree", path=top, files=len(files), folders=len(folders), bytes=sum(s for _, s in files),
         unlistable=[p for p, _ in unlistable])
    return 0


def cmd_remove(c, remote, backup_dir, known):
    """Back up, check, then delete: a file, or a folder with everything under it. Every backup is a new file, on the
    disk and read back identical (keep_backup) before anything is deleted; each file is downloaded once more just
    before its delete and must still hold the backed-up bytes, so a file replaced meanwhile is left alone."""
    top = norm_path(remote)
    if top == "/":
        emit("error", error="not removing the card's root")
        return 4
    parent, name = top.rsplit("/", 1)
    entry = next((e for e in c.ls(parent or "/").get("entries", []) if e.get("name") == name), None)
    if entry is None:
        emit("error", error=f"{top} is not on the card")
        return 3
    files, folders, unlistable = [], [], []
    if entry.get("is_dir"):
        walk(c, top, files, folders, unlistable)
        if unlistable:
            emit("error", error=f"{len(unlistable)} folder(s) under {top} cannot be listed, so their contents cannot be "
                                f"backed up: not deleting anything ({unlistable[0][0]} first)")
            return 3
    else:
        files.append((top, int(entry.get("size", 0))))
    kept = {}
    for p, size in files:
        data = c.get(p)
        if len(data) != size:
            emit("error", error=f"{p}: downloaded {len(data)} bytes but the listing says {size}: not deleting anything")
            return 5
        identical = None
        if known and len(files) == 1:
            with open(known, "rb") as f:
                identical = f.read() == data
        if identical is False:
            emit("error", error=f"{p}: differs from {known}: not deleting anything")
            return 5
        try:
            kept[p] = keep_backup(backup_dir, p, data)
        except BackupError as e:
            emit("error", error=f"{e}: not deleting anything")
            return 5
        emit("backup", remote=p, local=os.path.abspath(kept[p]), bytes=len(data), listed=size,
             identical_to=known if identical else None)
    removed = 0
    for p, _ in files:
        with open(kept[p], "rb") as f:
            saved = f.read()
        now = c.get(p)
        if now != saved:
            emit("error", error=f"{p} changed on the card after its backup ({len(saved)} bytes kept, {len(now)} there "
                                f"now): not deleted, and nothing after it; {removed} file(s) removed before it, "
                                f"their copies in {os.path.abspath(backup_dir)}")
            return 5
        c.rm(p)
        removed += 1
        emit("removed", remote=p, kind="file")
    for p in sorted(folders, key=len, reverse=True):
        c.rmdir(p)
        emit("removed", remote=p, kind="folder")
    if entry.get("is_dir"):
        c.rmdir(top)
        emit("removed", remote=top, kind="folder")
    emit("remove", remote=top, files=len(files), folders=len(folders) + (1 if entry.get("is_dir") else 0),
         backup=os.path.abspath(backup_dir))
    return 0


def cmd_get(c, remote, local):
    data = c.get(remote)
    os.makedirs(os.path.dirname(os.path.abspath(local)), exist_ok=True)
    with open(local, "wb") as f:
        f.write(data)
    emit("transfer", direction="get", remote=norm_path(remote), local=os.path.abspath(local), bytes=len(data))
    return 0


def cmd_put(c, local, remote, overwrite):
    with open(local, "rb") as f:
        data = f.read()
    rel = norm_path(remote)
    if rel.endswith("/") or rel == "/":
        rel = norm_path(rel + "/" + os.path.basename(local))
    status, d = c.put(rel, data, overwrite)
    emit("transfer", direction="put", remote=rel, local=os.path.abspath(local), bytes=len(data), status=status,
         created=(status == 201), response=d)
    return 0


START_GATED = re.compile(r"^STWRITE\.(TOS|TTP|PRG)$")


def start_gate(path):
    """Why starting this program needs --yes, or None. Judged on norm_path's result, the path the runner gets, so
    every spelling that reaches STWRITE is caught. A renamed copy of STWRITE is not (the name is all there is)."""
    name = norm_path(path).rsplit("/", 1)[-1]
    if START_GATED.match(name):
        return f"{name} writes over the floppy in the Atari's drive A:; pass --yes (before the path) to start it"
    return None


def cmd_run(c, path, cmdline):
    status, d = c.run(path, cmdline)
    emit("runner_run", path=norm_path(path), cmdline=cmdline, status=status, response=d)
    return 0


def cmd_exec(c, path, cmdline, timeout):
    """Run a program on the Atari the safe way (load, exec, wait for its exit code, unload) and
    relay its debug output. Exit 0 when the program exited 0, 1 for any other exit code, 5 when
    the load was refused, 6 on timeout."""
    tail = DebugTail(c.host)
    tail.start()
    tail.opened.wait(10)
    try:
        before, started = launch(c, path, cmdline)
    except ApiError as e:
        tail.stop()
        if not_devops(e):
            emit("error", where="load", error=str(e), code=e.code, status=e.status, hint=NOT_DEVOPS)
            return 2
        emit("error", where=getattr(e, "stage", "load"), error=str(e), code=e.code, status=e.status)
        return 5

    def tick():
        for line in tail.take():
            emit("debug", text=line)

    r = wait_exit(c, before, started, timeout, tick)
    # debug bytes trail the exit code by up to a few seconds
    for _ in range(15):
        time.sleep(0.2)
        tick()
    tail.stop()
    if r is None:
        # the program may still be running: freeing its memory now would pull it out from under it
        emit("error", where="exec", error=f"no exit code from the Atari within {timeout:g} s; the program may still run, "
                                          f"so its memory was not freed (sidecart.py unload once it has ended)")
        return 6
    if r.get("lost"):
        emit("error", where="exec", error=LOST)   # the ST restarted: its memory, the loaded program with it, is gone
        return 6
    finish(c)
    emit("runner_exit", path=norm_path(path), exit_code=r.get("last_exit_code"), elapsed=round(time.time() - started, 1))
    return 0 if r.get("last_exit_code") == 0 else 1


def cmd_log(c, seconds):
    tail = DebugTail(c.host)
    tail.start()
    why = tail.wait_open(10)
    if why:
        tail.stop()
        emit("error", where="debug", error=why)
        return 2
    emit("debug_open", host=c.host, seconds=seconds)
    deadline = time.time() + seconds
    while time.time() < deadline and tail.is_alive():
        for line in tail.take():
            emit("debug", text=line)
        time.sleep(0.2)
    tail.stop()
    for line in tail.take():
        emit("debug", text=line)
    return 0


def ensure_tool(c, tool_local, tool_remote):
    """Make sure an Atari-side tool (STIMAGE.TOS, STWRITE.TOS) is on the card: decode a bundled
    copy if the build output is missing, create the remote folder, upload when size differs."""
    if not os.path.exists(tool_local):
        b64 = os.path.join(HERE, "..", "atari", os.path.basename(tool_local) + ".b64")
        if not os.path.exists(b64):
            raise FileNotFoundError(f"{tool_local} missing and no bundled {b64}; run atari/build.sh")
        os.makedirs(os.path.dirname(tool_local), exist_ok=True)
        with open(b64, "rb") as f, open(tool_local, "wb") as out:
            out.write(base64.b64decode(f.read()))
    with open(tool_local, "rb") as f:
        data = f.read()
    rel = norm_path(tool_remote)
    folder, name = rel.rsplit("/", 1)
    try:
        listing = c.ls(folder or "/")
    except ApiError as e:
        if e.status != 404:
            raise
        c.mkdir(folder)
        listing = {"entries": []}
    present = [x for x in listing.get("entries", []) if x.get("name") == name and not x.get("is_dir")]
    if present and present[0].get("size") == len(data):
        emit("tool", remote=rel, bytes=len(data), uploaded=False)
        return rel
    c.put(rel, data, overwrite=True)
    emit("tool", remote=rel, bytes=len(data), uploaded=True)
    return rel


def cmd_image(c, name, folder, drive, out, tool_local, tool_remote, timeout, quiet_st):
    name = name.upper()
    if name.lower().endswith(".st"):
        name = name[:-3]
    if not NAME83.match(name) or "." in name:
        reason = f"{name!r} is not a FAT 8.3 stem (1 to 8 characters)"
        emit("image_error", reason=reason, error=reason)
        return 4
    folder = norm_path(folder)
    remote_img = norm_path(folder + "/" + name + ".ST")
    st_path = f"{drive.upper()[:1]}:" + remote_img.replace("/", "\\")
    out = out or os.path.join(DEFAULT_IMAGES, name + ".ST")

    try:
        tool = ensure_tool(c, tool_local, tool_remote)
    except FileNotFoundError as e:
        emit("image_error", reason=str(e), error=str(e))
        return 4
    notes = []
    if not ensure_emutos(c, notes=notes):
        reason = f"EmuTOS is not running and STIMAGE crashes under the TOS 1.00 runner: {notes[-1] if notes else 'no reason given'}"
        emit("image_error", reason=reason, error=reason)
        return 3
    try:
        c.ls(folder)
    except ApiError as e:
        if e.status == 404:
            c.mkdir(folder)
        else:
            raise

    before = c.runner()
    if not before.get("active"):
        reason = RUNNER_OFF
        emit("image_error", reason=reason, error=reason)
        return 3
    if before.get("busy"):
        reason = "runner busy: another command is in flight on the Atari"
        emit("image_error", reason=reason, error=reason)
        return 3

    tail = DebugTail(c.host)
    tail.start()
    why = tail.wait_open(10)
    if why:
        tail.stop()
        reason = f"debug stream: {why}"
        emit("image_error", reason=reason, error=reason)
        return 2

    cmdline = st_path + (" quiet" if quiet_st else "")
    try:
        before, started = launch(c, tool, cmdline)
    except ApiError as e:
        tail.stop()
        reason = f"the Atari refused to load {tool}: {e}" + (f" ({NOT_DEVOPS})" if not_devops(e) else "")
        emit("image_error", reason=reason, error=reason, code=e.code, status=e.status)
        return 2 if not_devops(e) else 5

    geo = None
    total_tracks = 0
    done_tracks = 0
    ok_sectors = 0
    total_sectors = 0
    bad_tracks = []
    st_done = None
    st_error = None
    finished = None
    last_poll = 0.0
    quiet_since = None

    def handle(line):
        nonlocal geo, total_tracks, done_tracks, ok_sectors, total_sectors, st_done, st_error
        parts = line.strip().split()
        if not parts:
            return
        tag = parts[0]
        if tag == "S":
            emit("log", text="STIMAGE started on the Atari")
        elif tag == "G" and len(parts) >= 5:
            cyls, sides, spt, bps = (int(x) for x in parts[1:5])
            geo = {"cylinders": cyls, "heads": sides, "spt": spt, "bps": bps, "src": parts[5] if len(parts) > 5 else "?"}
            total_tracks = cyls * sides
            total_sectors = total_tracks * spt
            # same shapes as floppylab.py so the pane shares one handler
            emit("media", dev="atari:A", media={"media": "formatted", "label": f"{cyls}x{sides}x{spt} via Atari drive A:",
                 "density": "DD" if spt < 15 else "HD", "blocks": total_sectors, "write_protect": None, "geometry": geo})
            emit("image_start", dev="atari:A", out=out, remote=remote_img, cylinders=cyls, heads=sides, spt=spt, bps=bps,
                 total_sectors=total_sectors, source=geo["src"])
        elif tag == "T" and len(parts) >= 5:
            cyl, side, ok, spt = (int(x) for x in parts[1:5])
            err = parts[5] if len(parts) > 5 else "0"
            status_ = "ok" if ok == spt else ("fail" if ok == 0 else "partial")
            done_tracks += 1
            ok_sectors += ok
            if status_ != "ok":
                bad_tracks.append({"cyl": cyl, "head": side, "ok": ok, "total": spt, "error": err})
            emit("track", cyl=cyl, head=side, status=status_, ok=ok, total=spt, tries=1,
                 error=None if err == "0" else f"TOS {err}", phase=1)
            emit("progress", done_tracks=done_tracks, total_tracks=total_tracks, ok_sectors=ok_sectors,
                 total_sectors=total_sectors, elapsed=round(time.time() - started, 1), phase=1)
        elif tag == "D" and len(parts) >= 5:
            st_done = {"good": int(parts[1]), "partial": int(parts[2]), "bad": int(parts[3]), "bytes": int(parts[4])}
        elif tag == "E":
            st_error = {"code": int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else -1, "text": " ".join(parts[2:])}
        else:
            emit("debug", text=line)

    while True:
        for line in tail.take():
            handle(line)
        if st_done is not None or st_error is not None:
            if quiet_since is None:
                quiet_since = time.time()
            elif time.time() - quiet_since > 1.5:
                finished = c.runner()
                break
        now = time.time()
        if now - last_poll >= 1.5:
            last_poll = now
            try:
                r = c.runner()
            except ApiError as e:
                emit("log", text=f"runner poll failed: {e}")
                r = None
            if r and r.get("last_finished_at_ms") != before.get("last_finished_at_ms") and r.get("last_exit_code") is not None:
                finished = r
                # The exit code reaches the API before the device has flushed the last debug
                # bytes (seen live: the final 5 T lines and the D line came after it), so keep
                # reading until the ST's own D or E line arrives.
                drain_until = time.time() + 15
                while st_done is None and st_error is None and time.time() < drain_until:
                    for line in tail.take():
                        handle(line)
                    time.sleep(0.2)
                if st_done is None and st_error is None:
                    emit("log", text="no D line from the Atari within 15 s of its exit; track counts may be short")
                break
        if now - started > timeout:
            tail.stop()
            reason = f"timed out after {timeout:g} s waiting for the Atari"
            emit("image_error", reason=reason, error=reason, done=done_tracks, total=total_tracks)
            return 6
        time.sleep(0.2)
    tail.stop()
    finish(c)

    exit_code = finished.get("last_exit_code") if finished else None
    if st_error is not None or (exit_code is not None and exit_code not in (0, 1)):
        reason = (st_error or {}).get("text") or f"STIMAGE exit {exit_code}"
        emit("image_error", reason=reason, error=reason, exit_code=exit_code,
             st_code=(st_error or {}).get("code"), done=done_tracks, total=total_tracks)
        return 5

    data = c.get(remote_img)
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "wb") as f:
        f.write(data)
    expected = total_sectors * (geo["bps"] if geo else 512) if geo else None
    sys.path.insert(0, HERE)
    from floppylab import sniff_image, fat_listing  # noqa: E402  (same scripts folder)
    sniff = sniff_image(bytearray(data), geo["bps"] if geo else 512)
    listing = fat_listing(out) if sniff.get("kind") in ("fat", "atari") else []
    # The debug ring can drop bytes, which loses whole T lines (seen live: 156 of 160 arrived
    # for a disk the ST read completely). The ST's own D line and exit code are the authority, when
    # that line counts every track (as the G line has it) and every byte of the image pulled.
    vouched = (st_done is not None and exit_code == 0 and st_done.get("partial") == 0 and st_done.get("bad") == 0
               and st_done.get("good", 0) > 0 and st_done.get("bytes") == len(data)
               and (geo is None or st_done.get("good") == total_tracks))
    if vouched and geo is None:
        expected = st_done["bytes"]
        emit("log", text=f"no geometry line arrived on the debug stream; the Atari's D line vouches for "
                         f"{st_done['good']} good tracks, {len(data)} bytes")
    elif vouched:
        if ok_sectors != total_sectors:
            emit("log", text=f"{total_tracks - done_tracks} track lines lost on the debug stream; "
                             f"the Atari reports all {st_done.get('good')} tracks good")
        ok_sectors = total_sectors
    # complete needs evidence: a known size that matches, and every sector read (track lines or the D line)
    size_ok = expected is not None and expected == len(data)
    complete = exit_code == 0 and size_ok and (ok_sectors == total_sectors if geo else vouched)
    emit("image_done", out=out, path=out, remote=remote_img, bytes=len(data), expected_bytes=expected,
         size_ok=size_ok, ok_sectors=ok_sectors, total_sectors=total_sectors,
         unread_sectors=max(0, total_sectors - ok_sectors), bad_tracks=bad_tracks, st=st_done, exit_code=exit_code,
         sniff=sniff, listing=listing, verdict=("complete" if complete else "partial"),
         elapsed=round(time.time() - started, 1), source="atari")
    return 0 if complete else 1


def cmd_write(c, image, yes, fmt, noverify, drive, remote, tool_local, tool_remote, timeout):
    """Write a raw floppy image to the disk in the ST's drive A: with STWRITE.TOS.

    Events: 'media' and 'track' / 'progress' exactly as `image` emits them (so one track map
    serves both), 'write_start' once the ST reports the geometry, then 'write_done' or
    'write_error'. Exit 0 every track written and read back identical, 1 some tracks failed,
    3 the API refused or the runner is off, 4 bad arguments, 5 the ST program failed, 6 timeout."""
    def refuse(code, reason, **more):
        emit("write_error", reason=reason, error=reason, **more)
        return code

    if not yes:
        return refuse(4, "write replaces everything on the floppy in the Atari's drive A:; pass --yes to go ahead")
    sys.path.insert(0, HERE)
    from stdisk import geometry, load_raw  # noqa: E402  (same scripts folder)

    local = os.path.isfile(image)
    if local:
        try:
            data, container = load_raw(image)
        except (OSError, ValueError) as e:
            return refuse(4, f"{image}: {e}")
        remote_img = norm_path(remote)
    else:
        try:
            remote_img = norm_path(image)
        except ValueError as e:
            return refuse(4, f"{image}: no such file on this host, and not a card path ({e})")
        try:
            data = c.get(remote_img)
        except ApiError as e:
            return refuse(3, f"{remote_img}: not on this host and not on the card ({e})")
        container = "card"
    g = geometry(data)
    if not g:
        return refuse(4, f"{image}: {len(data)} bytes is no floppy geometry this tool knows (not a raw .ST image?)")
    cyls, sides, spt, src = g
    if spt > 11:
        return refuse(4, f"{image}: {spt} sectors per track is a high density image; the 1040ST's drive is double density")
    if fmt and spt > 10:
        return refuse(4, f"{image}: --format handles 9 or 10 sectors per track, this image has {spt}")
    emit("log", text=f"image {image}: {cyls} tracks, {sides} sides, {spt} sectors ({src}), {len(data)} bytes, {container}")

    try:
        tool = ensure_tool(c, tool_local, tool_remote)
    except FileNotFoundError as e:
        return refuse(4, str(e))
    if local:
        folder = remote_img.rsplit("/", 1)[0] or "/"
        try:
            c.ls(folder)
        except ApiError as e:
            if e.status != 404:
                raise
            c.mkdir(folder)
        c.put(remote_img, data, overwrite=True)
        back = c.get(remote_img)
        if back != data:
            return refuse(3, f"{remote_img}: the copy on the card does not read back identical; nothing written to the floppy")
        emit("log", text=f"image uploaded to {remote_img} and read back identical")
    notes = []
    if not ensure_emutos(c, notes=notes):
        return refuse(3, "EmuTOS is not running and the runner's programs crash under TOS 1.00: "
                         f"{notes[-1] if notes else 'no reason given'}")
    before = c.runner()
    if not before.get("active"):
        return refuse(3, RUNNER_OFF)
    if before.get("busy"):
        return refuse(3, "runner busy: another command is in flight on the Atari")

    tail = DebugTail(c.host)
    tail.start()
    why = tail.wait_open(10)
    if why:
        tail.stop()
        return refuse(2, f"debug stream: {why}")
    st_path = f"{drive.upper()[:1]}:" + remote_img.replace("/", "\\")
    cmdline = st_path + (" format" if fmt else "") + (" noverify" if noverify else "")
    try:
        before, started = launch(c, tool, cmdline)
    except ApiError as e:
        tail.stop()
        return refuse(2 if not_devops(e) else 5, f"the Atari refused to load {tool}: {e}"
                      + (f" ({NOT_DEVOPS})" if not_devops(e) else ""), code=e.code, status=e.status)

    total_tracks = cyls * sides
    total_sectors = total_tracks * spt
    state = {"done": 0, "ok": 0, "bad": [], "st_done": None, "st_error": None, "geo": False}

    def handle(line):
        parts = line.strip().split()
        if not parts:
            return
        tag = parts[0]
        if tag == "S":
            emit("log", text="STWRITE started on the Atari")
        elif tag == "G" and len(parts) >= 5:
            state["geo"] = True
            geo = {"cylinders": int(parts[1]), "heads": int(parts[2]), "spt": int(parts[3]), "bps": int(parts[4]),
                   "src": parts[5] if len(parts) > 5 else "?"}
            emit("media", dev="atari:A", media={"media": "writing", "label": f"{cyls}x{sides}x{spt} to Atari drive A:",
                 "density": "DD", "blocks": total_sectors, "write_protect": False, "geometry": geo})
            emit("write_start", dev="atari:A", image=image, remote=remote_img, cylinders=geo["cylinders"], heads=geo["heads"],
                 spt=geo["spt"], bps=geo["bps"], total_sectors=total_sectors, source=geo["src"], format=fmt, verify=not noverify)
        elif tag == "T" and len(parts) >= 5:
            cyl, side, ok, n = (int(x) for x in parts[1:5])
            err = parts[5] if len(parts) > 5 else "0"
            status_ = "ok" if ok == n else ("fail" if ok == 0 else "partial")
            state["done"] += 1
            state["ok"] += ok
            if status_ != "ok":
                state["bad"].append({"cyl": cyl, "head": side, "ok": ok, "total": n, "error": err})
            emit("track", cyl=cyl, head=side, status=status_, ok=ok, total=n, tries=1,
                 error=None if err == "0" else ("read back differs" if err == "-99" else f"TOS {err}"), phase=1)
            emit("progress", done_tracks=state["done"], total_tracks=total_tracks, ok_sectors=state["ok"],
                 total_sectors=total_sectors, elapsed=round(time.time() - started, 1), phase=1)
        elif tag == "D" and len(parts) >= 5:
            state["st_done"] = {"good": int(parts[1]), "partial": int(parts[2]), "bad": int(parts[3]), "bytes": int(parts[4])}
        elif tag == "E":
            state["st_error"] = {"code": int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else -1, "text": " ".join(parts[2:])}
        else:
            emit("debug", text=line)

    finished = None
    last_poll = 0.0
    quiet_since = None
    while True:
        for line in tail.take():
            handle(line)
        if state["st_done"] is not None or state["st_error"] is not None:
            if quiet_since is None:
                quiet_since = time.time()
            elif time.time() - quiet_since > 1.5:
                finished = c.runner()
                break
        now = time.time()
        if now - last_poll >= 1.5:
            last_poll = now
            try:
                r = c.runner()
            except ApiError as e:
                emit("log", text=f"runner poll failed: {e}")
                r = None
            if r and r.get("last_finished_at_ms") != before.get("last_finished_at_ms") and r.get("last_exit_code") is not None:
                finished = r
                drain_until = time.time() + 15   # the exit code arrives before the last debug bytes
                while state["st_done"] is None and state["st_error"] is None and time.time() < drain_until:
                    for line in tail.take():
                        handle(line)
                    time.sleep(0.2)
                break
        if now - started > timeout:
            tail.stop()
            return refuse(6, f"timed out after {timeout:g} s waiting for the Atari; the floppy is partly written",
                          done=state["done"], total=total_tracks)
        time.sleep(0.2)
    tail.stop()
    finish(c)

    exit_code = finished.get("last_exit_code") if finished else None
    st_done, st_error = state["st_done"], state["st_error"]
    if st_error is not None or exit_code not in (0, 1):
        reason = (st_error or {}).get("text") or f"STWRITE exit {exit_code}"
        return refuse(5, reason, exit_code=exit_code, st_code=(st_error or {}).get("code"), done=state["done"], total=total_tracks)
    ok_sectors = state["ok"]
    # The debug ring can drop whole T lines; the ST's own D line and exit code are the authority, when that line
    # counts every track of the image and every byte of it.
    if (st_done is not None and exit_code == 0 and st_done.get("partial") == 0 and st_done.get("bad") == 0
            and st_done.get("good") == total_tracks and st_done.get("bytes") == len(data)):
        if ok_sectors != total_sectors:
            emit("log", text=f"{total_tracks - state['done']} track lines lost on the debug stream; "
                             f"the Atari reports all {st_done.get('good')} tracks good")
        ok_sectors = total_sectors
    complete = exit_code == 0 and ok_sectors == total_sectors
    emit("write_done", image=image, remote=remote_img, bytes=len(data), ok_sectors=ok_sectors, total_sectors=total_sectors,
         bad_tracks=state["bad"], st=st_done, exit_code=exit_code, format=fmt, verify=not noverify,
         verdict=("complete" if complete else "partial"), elapsed=round(time.time() - started, 1))
    return 0 if complete else 1


def main(argv):
    args = list(argv[1:])
    host = DEFAULT_HOST
    if len(args) >= 2 and args[0] == "--host":
        host = args[1]
        args = args[2:]
    if not args:
        print(__doc__)
        return 4
    verb, rest = args[0], args[1:]
    if verb in ("rm", "rmdir", "reset"):
        # these delete with no backup or reset the ST: refused here, before the cartridge is asked anything
        yes = "--yes" in rest
        rest = [x for x in rest if x != "--yes"]
        if not yes and (rest or verb == "reset"):
            what = {"rm": "deletes that file on the card with no backup", "rmdir": "deletes that folder on the card",
                    "reset": "cold-resets the Atari: whatever runs on it is lost"}[verb]
            emit("error", where=verb, error=f"{verb} {what}; pass --yes to go ahead")
            return 4
    c = Client(host)
    try:
        if verb in ("status", "ping"):
            return cmd_status(c)
        if verb == "ls":
            return cmd_ls(c, rest[0] if rest else "/")
        if verb == "tree":
            return cmd_tree(c, rest[0] if rest else "/")
        if verb == "rmdir" and rest:
            c.rmdir(rest[0])
            emit("removed", remote=norm_path(rest[0]), kind="folder")
            return 0
        if verb == "mv" and len(rest) >= 2:
            c.mv(rest[0], rest[1])
            emit("moved", remote=norm_path(rest[0]), to=norm_path(rest[1]), kind="file")
            return 0
        if verb == "mvdir" and len(rest) >= 2:
            c.mvdir(rest[0], rest[1])
            emit("moved", remote=norm_path(rest[0]), to=norm_path(rest[1]), kind="folder")
            return 0
        if verb == "remove" and rest:
            opts = {"--backup": None, "--known": None}
            i = 1
            while i < len(rest):
                if rest[i] in opts and i + 1 < len(rest):
                    opts[rest[i]] = rest[i + 1]
                    i += 2
                else:
                    i += 1
            if not opts["--backup"]:
                emit("error", error="remove needs --backup DIR (where the files go before they are deleted)")
                return 4
            return cmd_remove(c, rest[0], opts["--backup"], opts["--known"])
        if verb == "get" and len(rest) >= 2:
            return cmd_get(c, rest[0], rest[1])
        if verb == "put" and len(rest) >= 2:
            return cmd_put(c, rest[0], rest[1], "--overwrite" in rest)
        if verb == "rm" and rest:
            c.rm(rest[0])
            emit("removed", remote=norm_path(rest[0]))
            return 0
        if verb == "mkdir" and rest:
            c.mkdir(rest[0])
            emit("created", remote=norm_path(rest[0]))
            return 0
        if verb == "runner":
            emit("runner", **c.runner())
            return 0
        if verb in ("run", "exec", "load") and rest:
            # The options are taken off first, then the gate judges the very path the program is started from.
            # The order is fixed: --yes counts only as the first word, the path comes next, and exec's --timeout S
            # is taken out of the words after the path; the other words are the program's own command line. A path
            # that starts with '-' is refused, so no value in the path's place is ever read as an option (the mod
            # builds `exec [--yes] PATH --timeout S WORDS`: a path value of '--yes' must not become the yes).
            yes = rest[0] == "--yes"
            rest = rest[1:] if yes else rest
            if not rest:
                emit("error", where=verb, error=f"{verb} needs the program's path")
                return 4
            path, more = rest[0], rest[1:]
            if path.strip().startswith("-"):
                emit("error", where=verb, error=f"{path!r}: a program path cannot start with '-' (--yes goes first, "
                                                f"then the path, then --timeout S and the program's own words)")
                return 4
            timeout = 300.0
            if verb == "exec" and "--timeout" in more:
                i = more.index("--timeout")
                if i + 1 >= len(more):
                    emit("error", where=verb, error="--timeout needs a number of seconds")
                    return 4
                timeout = float(more[i + 1])
                more = more[:i] + more[i + 2:]
            words = " ".join(more)
            why = start_gate(path)
            if why and not yes:
                emit("error", where=verb, error=why)
                return 4
            if verb == "run":
                return cmd_run(c, path, words)
            if verb == "exec":
                return cmd_exec(c, path, words, timeout)
            status, d = c.load(path, words)
            emit("runner_load", path=norm_path(path), status=status, basepage=d.get("basepage"))
            return 0
        if verb == "unload":
            finish(c)
            return 0
        if verb == "meminfo":
            emit("meminfo", **c.meminfo())
            return 0
        if verb == "reset":
            status, d = c.reset()
            emit("reset", status=status, response=d)
            return 0
        if verb == "log":
            return cmd_log(c, int(rest[0]) if rest else 60)
        if verb == "cd" and rest:
            status, d = c.cd(rest[0])
            emit("runner_cd", path=norm_path(rest[0]), status=status, response=d)
            return 0
        if verb == "res" and rest:
            if rest[0] not in ("low", "med"):
                emit("error", error="res takes low or med (the runner refuses high: that is the mono monitor)")
                return 4
            status, d = c.res(rest[0])
            emit("runner_res", rez=rest[0], status=status, response=d)
            return 0
        if verb == "adv":
            emit("adv", **c.adv())
            return 0
        if verb == "adv-meminfo":
            emit("meminfo", source="vbl", **c.adv_meminfo())
            return 0
        if verb == "jump" and rest:
            if "--yes" not in rest:
                emit("error", error="jump makes the ST continue at that address and crashes it when no code is there; pass --yes")
                return 4
            address = parse_address(rest[0])
            status, d = c.jump(address)
            emit("adv_jump", address=address, hex=f"${address:06X}", status=status, response=d)
            return 0
        if verb == "ramload" and len(rest) >= 2:
            if "--yes" not in rest:
                emit("error", error="ramload overwrites the ST's RAM at that address; pass --yes")
                return 4
            address = parse_address(rest[1])
            size = int(rest[rest.index("--size") + 1]) if "--size" in rest else None
            with open(rest[0], "rb") as f:
                data = f.read()
            status, d = c.adv_load(address, data, size)
            emit("adv_load", file=rest[0], address=address, hex=f"${address:06X}", sent=len(data), status=status, response=d)
            return 0
        if verb == "write" and rest:
            opts = {"--drive": "C", "--remote": DEFAULT_WRITE_REMOTE, "--tool-local": DEFAULT_WRITER_LOCAL,
                    "--tool-remote": DEFAULT_WRITER_REMOTE, "--timeout": "1500"}
            i = 1
            while i < len(rest):
                if rest[i] in opts and i + 1 < len(rest):
                    opts[rest[i]] = rest[i + 1]
                    i += 2
                else:
                    i += 1
            return cmd_write(c, rest[0], "--yes" in rest, "--format" in rest, "--noverify" in rest, opts["--drive"],
                             opts["--remote"], opts["--tool-local"], opts["--tool-remote"], float(opts["--timeout"]))
        if verb == "image" and rest:
            opts = {"--folder": "/FLOPPIES", "--drive": "C", "--out": None, "--tool-local": DEFAULT_TOOL_LOCAL,
                    "--tool-remote": DEFAULT_TOOL_REMOTE, "--timeout": "900"}
            quiet_st = "--quiet-st" in rest
            i = 1
            while i < len(rest):
                if rest[i] in opts and i + 1 < len(rest):
                    opts[rest[i]] = rest[i + 1]
                    i += 2
                else:
                    i += 1
            return cmd_image(c, rest[0], opts["--folder"], opts["--drive"], opts["--out"], opts["--tool-local"],
                             opts["--tool-remote"], float(opts["--timeout"]), quiet_st)
        print(__doc__)
        return 4
    except ValueError as e:
        emit("error", error=str(e))
        return 4
    except ApiError as e:
        if not_devops(e):
            emit("error", error=str(e), status=e.status, code=e.code, hint=NOT_DEVOPS)
            return 2
        emit("error", error=str(e), status=e.status, code=e.code)
        return 2 if e.status == 0 else 3
    except FileNotFoundError as e:
        emit("error", error=str(e))
        return 4


if __name__ == "__main__":
    sys.exit(main(sys.argv))
