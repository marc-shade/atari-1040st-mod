#!/usr/bin/python3
"""VS Studio: the Roland VS-1680 controller for the 1040ST (VSTUDIO.PRG), as built in its own source folder.
This worker does not hold the program's source: it reports on that folder's build, runs its builder, stages the
release where the mod's other verbs find it, and starts or stops the desktop bench (Hatari with the virtual VS-1680).

  vstudio.py status            the build: program and disk image (size, sha256, when), sources newer than it, the
                               staged copy, the tools the builder needs, the virtual bench
  vstudio.py build             run the folder's own build_studio.py, then report the new build
  vstudio.py stage             copy VSTUDIO.ST to floppies/ under the data folder and unpack its files to
                               vstudio/release/ there (what `emu start VSTUDIO.ST`, `card put` and `card sync` take)
  vstudio.py emulator start [--sync Clock|MTC] [--tos 1.00|1.04|ROM] [--control] | stop | status
                               the VS-1680 emulator: Hatari with VS Studio wired by MIDI to a virtual VS-1680, two
                               windows on this host's desktop (a user unit); status also gives what the virtual
                               recorder last wrote of itself (transport, 16 tracks) and its last MIDI packets
  vstudio.py emulator status --dir DIR
                               the same report of a VS-1680 model wired to the mod's emulated ST (emu.py serve
                               --midi vs1680 runs it in DIR = <run>/vs1680), with no systemd unit asked
  vstudio.py peer --dir DIR [--sync Clock|MTC] [--device 1..32]
                               the VS-1680 model with no window, for emu.py serve --midi vs1680: the virtual recorder
                               of the source folder (virtual_vs_midi.Recorder) reads the ST's MIDI out from the fifo
                               DIR/from-st and answers on DIR/to-st, and writes DIR/state.json (like the desktop
                               bench's) and DIR/traffic.jsonl. One line on stdout, {"ev":"vs_peer","state":"ready",...}
                               once both fifos are open; then only its log (stderr). Ends on SIGTERM or when its
                               parent ends.
  vstudio.py open [--timeout S]
                               in the mod's emulated ST (hd boot, VSTUDIO.ST in A:, medium resolution): wait for the
                               desktop and REMOTE.ACC, double-click VSTUDIO.PRG in the disk's A: window, then wait
                               (default 120 s in all) for VS Studio's first MIDI bytes at the model
  vstudio.py transport zero|rew|fwd|play|stop|record|out [--timeout S]
                               in the same emulated ST with VS Studio running: click that button of VS Studio's
                               transport row (record also answers its "Record on armed VS tracks?" with Yes), then
                               wait (default 8 s) until the VS-1680 model is in the mode it should be: zero Stopped at
                               0 s, rew Rewind, fwd Forward, play Playing, stop Stopped, record Recording, out Playing

Settings (the environment, else ~/.config/atari-1040st/settings.env): ATARI_VSTUDIO (the source folder, default
~/atari-st/vs1680), ATARI_HOME (the mod's data folder, default ~/atari-st).

JSON lines on stdout: {"ev":"vstudio", ...} the build as data, {"ev":"vs_staged", ...},
{"ev":"vs_emulator","state","run_dir","recorder","traffic"} (state "embedded" for --dir),
{"ev":"vs_transport","ok","what","want","mode","seconds","waited_s"}, {"ev":"vs_open","ok","x","y","rx","waited_s"} ("already": true when VS Studio was talking to the model and nothing was
clicked),
{"ev":"log","text"} for a person, {"ev":"error","error"}.
Exit codes: 0 done, 2 nothing to do it with (no folder, no build), 3 the step failed, 4 bad arguments.

Gaps / not covered: `build` runs the folder's builder as it is and reports its exit; it runs none of the folder's
Hatari suites (test_studio_hatari.py, test_virtual_vs.py), so a build that links is not a build that works. A
source newer than the program is found by file times only. The VS-1680 emulator needs a desktop session; starting
it is asked of the user's systemd (directly, else over an ssh loopback), its windows are not looked at from here,
and its state is what the virtual recorder writes to its run folder, not what the real VS-1680 would do.
`peer` imports that model from the source folder as it is and runs it with no meter WAV. `open` finds VSTUDIO.PRG's
icon from the disk's DESKTOP.INF window and its root listing, with GEM's medium-resolution icon spacing measured on
TOS 1.00 under Hatari (72 pixels a slot). With serve's hd boot TOS 1.00 takes A:'s DESKTOP.INF (window and medium
resolution), not C:'s, seen on 2026-12-06 next to Hatari's log line "Please use at least TOS v1.04 for the HD directory
emulation"; TOS 1.04 takes C:'s, so `vs boot` gives serve the disk's own with --desk (seen to open VS Studio on 1.04
the same day); without it `open` refuses before any click. Only the window's first row is placed, and a missed click
shows only as no MIDI after it. `transport` clicks the row VS Studio draws (studio_ui.c: button i at x 1+56i, 54 wide,
y 12 to 22; Yes at x 525 to 578, y 187 and below); it reads the model, not the real VS-1680.
"""
import contextlib
import fcntl
import hashlib
import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time

OK, NOTHING, FAILED, BAD_ARGS = 0, 2, 3, 4
UNIT = "atari-vs-virtual-bench"
PRG, IMAGE, MANUAL, RESULTS = "VSTUDIO.PRG", "VSTUDIO.ST", "STUDIO.TXT", "HATARI-RESULTS.md"
TOOLS = ("m68k-linux-gnu-gcc", "m68k-linux-gnu-ld", "m68k-linux-gnu-objcopy", "mcopy", "mtype", "hatari")
SOURCE_EXTS = (".c", ".h", ".S", ".ld", ".py", ".TXT")


def emit(ev, **fields):
    fields["ev"] = ev
    fields["t"] = round(time.time(), 3)
    sys.stdout.write(json.dumps(fields) + "\n")
    sys.stdout.flush()


def log(text):
    emit("log", text=text)


def settings_file():
    out = {}
    with contextlib.suppress(OSError):
        with open(os.path.expanduser("~/.config/atari-1040st/settings.env"), encoding="utf-8") as f:
            for raw in f:
                line = raw.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    out[k.strip()] = v.strip().strip("'\"")
    return out


def setting(key, default):
    return os.environ.get(key) or settings_file().get(key) or default


LEGACY_DIR = "~/atari-st/vs1680"
CONTROL_IMAGE = "VSCTRL.ST"  # the SidecarTridge control build (build_studio.py --sidecart-control C), GEMCTL.ACC added


def repo_dir():
    """VS Studio's git repository (Codex's checkouts are worktrees of it); builds are exported from it by ref"""
    return os.path.expanduser(setting("ATARI_VSTUDIO_GIT", "~/Projects/vs-studio"))


def export_dir():
    """a symlink to the newest finished build in vstudio/builds/, switched in one rename (vs build)"""
    return os.path.join(atari_home(), "vstudio", "src")


def builds_dir():
    return os.path.join(atari_home(), "vstudio", "builds")


def export_ref():
    """-> {"repo","ref","sha","subject","date","control","built"} of the build `vs build` exported, or None"""
    with contextlib.suppress(OSError, ValueError):
        with open(os.path.join(export_dir(), ".vsref.json"), encoding="utf-8") as f:
            got = json.load(f)
        if isinstance(got, dict) and got.get("sha"):
            return got
    return None


def source_dir():
    """ATARI_VSTUDIO when set (a folder built in place, as before); else the export `vs build` made from the git
    repository; else the old folder ~/atari-st/vs1680"""
    named = setting("ATARI_VSTUDIO", "")
    if named:
        return os.path.expanduser(named)
    if export_ref():
        return export_dir()
    return os.path.expanduser(LEGACY_DIR)


def git(*args, timeout=30):
    """git in the repository -> stdout, or None"""
    try:
        r = subprocess.run(["git", "-C", repo_dir(), *args], capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout if r.returncode == 0 else None


def repo_heads():
    """the repository's local branches and tags: [{"ref","sha","date","subject"}], newest first"""
    out = git("for-each-ref", "--sort=-creatordate", "--format=%(refname:short)\t%(objectname:short)\t%(creatordate:short)\t%(subject)",
              "refs/heads", "refs/tags")
    rows = []
    for line in (out or "").splitlines():
        parts = line.split("\t", 3)
        if len(parts) == 4:
            rows.append({"ref": parts[0], "sha": parts[1], "date": parts[2], "subject": parts[3][:100]})
    return rows


def atari_home():
    return setting("ATARI_HOME", os.path.expanduser("~/atari-st"))


def staged_image():
    return os.path.join(atari_home(), "floppies", IMAGE)


def release_dir():
    return os.path.join(atari_home(), "vstudio", "release")


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def file_info(path):
    """-> {"path","bytes","sha256","mtime"} or None when the file is not there"""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return {"path": path, "bytes": st.st_size, "sha256": sha256(path), "mtime": round(st.st_mtime)}


def stale_sources(folder, built):
    """source files of the folder changed after the program was built (test files and build outputs left out)"""
    out = []
    for name in sorted(os.listdir(folder)):
        if not name.endswith(SOURCE_EXTS) or name.startswith("test_") or name == "START.TXT":
            continue
        with contextlib.suppress(OSError):
            if os.stat(os.path.join(folder, name)).st_mtime > built + 1:
                out.append(name)
    return out


def when(mtime):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(mtime))


# ---------------------------------------------------------------- the user's systemd (the desktop bench)

def user_systemd(args, timeout=20):
    """systemctl --user / systemd-run --user: directly, else over an ssh loopback (a worker started without the
    user's bus). -> (returncode, text)"""
    env = dict(os.environ)
    env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout, env=env, stdin=subprocess.DEVNULL)
        text = (r.stdout + r.stderr).strip()
        if "Failed to connect" not in text:
            return r.returncode, text
    except (OSError, subprocess.TimeoutExpired) as e:
        text = str(e)
    try:
        r = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "localhost", shlex.join(args)],
                           capture_output=True, text=True, timeout=timeout + 15, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, f"{text}; over ssh: {e}"
    return r.returncode, (r.stdout + r.stderr).strip()


def bench_state():
    code, text = user_systemd(["systemctl", "--user", "is-active", UNIT + ".service"])
    word = (text.splitlines() or [""])[-1].strip()
    return word if word in ("active", "inactive", "failed", "activating", "deactivating") else "unknown"


def sessions_dir():
    return os.path.expanduser("~/.local/state/atari-vs1680")


def run_dir():
    """the running emulator's run folder: named on its unit's command line, else the newest session folder that
    holds a state file. None when there is none."""
    code, text = user_systemd(["systemctl", "--user", "show", UNIT + ".service", "-p", "ExecStart", "--no-pager"])
    words = text.replace(";", " ").split()
    if "--run-dir" in words[:-1]:
        folder = words[words.index("--run-dir") + 1]
        if os.path.isdir(folder):
            return folder
    best = None
    with contextlib.suppress(OSError):
        for name in os.listdir(sessions_dir()):
            state = os.path.join(sessions_dir(), name, "state.json")
            with contextlib.suppress(OSError):
                at = os.stat(state).st_mtime
                if best is None or at > best[0]:
                    best = (at, os.path.dirname(state))
    return best[1] if best else None


def recorder(folder):
    """what the virtual VS-1680 last wrote of itself (state.json) -> dict, or None when it wrote nothing readable"""
    try:
        with open(os.path.join(folder, "state.json"), encoding="utf-8") as f:
            data = json.load(f)
        at = os.stat(os.path.join(folder, "state.json")).st_mtime
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("tracks"), list):
        return None
    data["written"] = round(at, 3)
    return data


def traffic(folder, limit=8):
    """the last MIDI packets the virtual VS-1680 logged (traffic.jsonl), oldest first; RX is from the Atari"""
    out = []
    try:
        with open(os.path.join(folder, "traffic.jsonl"), "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - 16384))
            tail = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return out
    for line in tail[-limit - 1:]:
        with contextlib.suppress(ValueError):
            row = json.loads(line)
            if isinstance(row, dict) and "seq" in row:
                out.append({"seq": row.get("seq"), "direction": str(row.get("direction", "")), "message": str(row.get("message", "")),
                            "hex": str(row.get("hex", ""))[:120], "time": row.get("time")})
    return out[-limit:]


def emulator_report():
    """emit the emulator's state as data and as lines for a person; -> systemd's word for the unit"""
    st = bench_state()
    folder = run_dir() if st in ("active", "activating") else None
    rec = recorder(folder) if folder else None
    packets = traffic(folder) if folder else []
    emit("vs_emulator", state=st, unit=UNIT, run_dir=folder, recorder=rec, traffic=packets)
    log(f"VS-1680 emulator ({UNIT}: Hatari with VS Studio beside the virtual recorder): {st}")
    if rec:
        tracks = rec["tracks"]
        log(f"  recorder: {rec.get('mode', '?')} at {float(rec.get('seconds') or 0):.1f} s, device ID {rec.get('device', '?')}, {rec.get('sync', '?')} sync, "
            f"{rec.get('rx_bytes', 0)} bytes from the Atari, {rec.get('tx_bytes', 0)} to it")
        for start in (0, 8):
            row = tracks[start:start + 8]
            if row:
                log(f"  tracks {start + 1:>2}-{start + len(row):<2} level " + " ".join(f"{int(t.get('level', 0)):>3}" for t in row)
                    + "   " + " ".join(str(t.get("status", "?"))[:4].ljust(4) for t in row))
        for row in packets[-5:]:
            log(f"  {row['direction']:<2} {row['message']}  [{row['hex']}]")
        log(f"  run folder {folder} (state.json, traffic.jsonl, hatari.log, gemdos.log)")
    elif st in ("active", "activating"):
        log("  the recorder has written no state yet" + (f" in {folder}" if folder else ": its run folder was not found"))
    return st


def say_recorder(rec, packets, folder):
    tracks = rec["tracks"]
    log(f"  recorder: {rec.get('mode', '?')} at {float(rec.get('seconds') or 0):.1f} s, device ID {rec.get('device', '?')}, {rec.get('sync', '?')} sync, "
        f"{rec.get('rx_bytes', 0)} bytes from the Atari, {rec.get('tx_bytes', 0)} to it")
    for start in (0, 8):
        row = tracks[start:start + 8]
        if row:
            log(f"  tracks {start + 1:>2}-{start + len(row):<2} level " + " ".join(f"{int(t.get('level', 0)):>3}" for t in row)
                + "   " + " ".join(str(t.get("status", "?"))[:4].ljust(4) for t in row))
    for row in packets[-5:]:
        log(f"  {row['direction']:<2} {row['message']}  [{row['hex']}]")
    log(f"  run folder {folder}")


def embedded_report(folder):
    """the model emu.py serve --midi vs1680 runs, read from its folder"""
    rec = recorder(folder)
    packets = traffic(folder) if rec else []
    emit("vs_emulator", state="embedded", unit=None, run_dir=folder, recorder=rec, traffic=packets)
    log("VS-1680 model wired to the mod's emulated ST" + ("" if rec else f": nothing written yet in {folder}"))
    if rec:
        say_recorder(rec, packets, folder)


# ---------------------------------------------------------------- the model with no window, on the emulator's MIDI

PEER_STATE_EVERY_S = 0.1


def verb_peer(rest):
    o, i = {"sync": "Clock", "device": 17}, 0
    while i < len(rest):
        k = rest[i]
        v = rest[i + 1] if i + 1 < len(rest) else None
        if k not in ("--dir", "--sync", "--device") or v is None:
            emit("error", error="vstudio.py peer --dir DIR [--sync Clock|MTC] [--device 1..32]")
            return BAD_ARGS
        o[k[2:]] = v
        i += 2
    if "dir" not in o or o["sync"] not in ("Clock", "MTC") or not str(o["device"]).isdigit() or not 1 <= int(o["device"]) <= 32:
        emit("error", error="vstudio.py peer --dir DIR [--sync Clock|MTC] [--device 1..32]")
        return BAD_ARGS
    folder, run = source_dir(), o["dir"]
    from_st, to_st = os.path.join(run, "from-st"), os.path.join(run, "to-st")
    for path in (from_st, to_st):
        if not os.path.exists(path) or not stat_is_fifo(path):
            emit("error", error=f"{path} is not a fifo (emu.py serve --midi vs1680 makes both)")
            return NOTHING
    if not os.path.isfile(os.path.join(folder, "virtual_vs_midi.py")):
        emit("error", error=f"no virtual_vs_midi.py in {folder} (the VS-1680 model of VS Studio's folder, ATARI_VSTUDIO)")
        return NOTHING
    sys.path.insert(0, folder)
    # the folder is VS Studio's own: nothing is written into it
    sys.dont_write_bytecode = True
    try:
        from virtual_vs_midi import Recorder, STATUS, STATUS_NAMES, TAKE, LEVEL, PAN, METER_TX
    except Exception as e:                      # its own code: whatever it raises is the reason it cannot run
        emit("error", error=f"the model in {folder} did not load: {type(e).__name__}: {e}")
        return FAILED
    rx = os.open(from_st, os.O_RDONLY | os.O_NONBLOCK)
    tx = os.open(to_st, os.O_RDWR | os.O_NONBLOCK)
    pending = bytearray()
    model = Recorder(pending.extend, int(o["device"]), o["sync"])
    ending = []
    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sig, lambda s_, _f: ending.append(s_))
    parent = os.getppid()
    emit("vs_peer", state="ready", dir=run, pid=os.getpid(), sync=o["sync"], device=int(o["device"]),
         model=os.path.join(folder, "virtual_vs_midi.py"))
    # the reader of stdout stops reading after that line: what follows is the log
    sys.stdout.flush()
    sys.stdout = sys.stderr
    print(f"VS-1680 model up: device {o['device']}, {o['sync']} sync, fifos in {run}", file=sys.stderr, flush=True)
    logged = 0
    last_state = None
    last_write = 0.0

    def persist(f):
        nonlocal logged
        for index, direction, desc, payload in model.log:
            if index > logged:
                f.write(json.dumps({"seq": index, "direction": direction, "message": desc, "hex": payload.hex(" "),
                                    "time": time.time()}) + "\n")
                logged = index

    def write_state():
        nonlocal last_state
        data = {"mode": model.mode, "seconds": model.position(), "device": model.device + 1, "rx_bytes": model.counts["RX"],
                "tx_bytes": model.counts["TX"], "sync": model.sync, "clock_pulses": model.clock_count, "mtc_pieces": model.mtc_count,
                "meters_enabled": bool(model.params[METER_TX]), "locators": list(model.locators), "peer": "embedded",
                "tracks": [{"level": model.params[LEVEL + i], "pan": model.params[PAN + i], "status": STATUS_NAMES[model.params[STATUS + i]],
                            "take": model.params[TAKE + i] + 1, "meter": model.track_meters[i]} for i in range(16)]}
        if data == last_state:
            return
        last_state = data
        tmp = os.path.join(run, "state.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(json.dumps(data) + "\n")
        os.replace(tmp, os.path.join(run, "state.json"))

    code = OK
    with open(os.path.join(run, "traffic.jsonl"), "a", buffering=1, encoding="utf-8") as f:
        try:
            write_state()
            while not ending and os.getppid() == parent:
                try:
                    data = os.read(rx, 8192)
                except BlockingIOError:
                    data = b""
                # in pieces, as the desktop bench does, so no packet leaves the model's bounded log before it is kept
                for i in range(0, len(data), 64):
                    model.feed(data[i:i + 64])
                    persist(f)
                model.tick()
                persist(f)
                if pending:
                    try:
                        del pending[:os.write(tx, pending)]
                    except BlockingIOError:
                        if len(pending) > 65536:
                            print("the ST stopped reading its MIDI input: 64 KB waiting", file=sys.stderr, flush=True)
                            code = FAILED
                            break
                now = time.monotonic()
                if now - last_write >= PEER_STATE_EVERY_S:
                    write_state()
                    last_write = now
                time.sleep(0.005)
        finally:
            persist(f)
            write_state()
            os.close(rx)
            os.close(tx)
    print("VS-1680 model ended" + (" (its parent ended)" if os.getppid() != parent else ""), file=sys.stderr, flush=True)
    return code


def stat_is_fifo(path):
    import stat as st_
    return st_.S_ISFIFO(os.stat(path).st_mode)


# ---------------------------------------------------------------- open VS Studio in the mod's emulated ST

HERE = os.path.dirname(os.path.abspath(__file__))
# GEM's desktop in medium resolution (640 x 200, 8 x 8 characters), measured on TOS 1.00 under Hatari 2026-12-06:
# a window's first icon is centred 39 pixels right of its left edge and 42 below its top; icons sit 72 pixels apart
ICON_DX, ICON_DY, ICON_SLOT, ICON_MARGIN = 39, 42, 72, 24
OPEN_SETTLE_S = 4.0


def prg_icon(image):
    """-> ((x, y), None) where VSTUDIO.PRG's icon is in the A: window the disk's DESKTOP.INF opens, or (None, why)"""
    try:
        inf = subprocess.run(["mtype", "-i", image, "::DESKTOP.INF"], capture_output=True, timeout=30, stdin=subprocess.DEVNULL)
        listing = subprocess.run(["mdir", "-b", "-i", image, "::/"], capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, f"mtools could not read {image}: {e}"
    window = None
    for line in inf.stdout.decode("latin-1").splitlines():
        parts = line.split()
        if parts[:1] == ["#W"] and len(parts) >= 9 and parts[8].upper().startswith("A:\\"):
            window = [int(x, 16) for x in parts[3:7]]
            break
    if inf.returncode != 0 or window is None:
        return None, f"the DESKTOP.INF on {image} opens no A: window"
    names = [x[3:] for x in listing.stdout.splitlines() if x.startswith("::/")]
    order = sorted(n_[:-1] for n_ in names if n_.endswith("/")) + sorted(n_ for n_ in names if not n_.endswith("/"))
    if PRG not in order:
        return None, f"no {PRG} in the root of {image}"
    k = order.index(PRG)
    col, row, width, _height = window
    per_row = max(1, (width * 8 - ICON_MARGIN) // ICON_SLOT)
    if k >= per_row:
        return None, f"{PRG} is icon {k + 1} of the A: window, past its first row of {per_row}: double-click it in the Emulator view"
    return (col * 8 + ICON_DX + ICON_SLOT * k, row * 8 + ICON_DY), None


def emu_verb(*args, timeout=30):
    """one emu.py short verb -> (exit code, its last event)"""
    try:
        r = subprocess.run([sys.executable, "-I", os.path.join(HERE, "emu.py"), *map(str, args)], capture_output=True, text=True,
                           timeout=timeout, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as e:
        return FAILED, {"error": str(e)}
    last = {}
    for line in r.stdout.splitlines():
        with contextlib.suppress(ValueError):
            last = json.loads(line)
    return r.returncode, last


def verb_open(rest):
    timeout = 120.0
    if rest:
        if len(rest) != 2 or rest[0] != "--timeout" or not rest[1].isdigit() or not 10 <= int(rest[1]) <= 600:
            emit("error", error="vstudio.py open [--timeout 10..600]")
            return BAD_ARGS
        timeout = float(rest[1])
    start = time.monotonic()
    until = start + timeout
    answered = None
    while True:
        code, st = emu_verb("status")
        if not st.get("running"):
            emit("error", error="no emulated ST is running: /atari vs boot starts one with VS Studio's disk")
            return NOTHING
        if st.get("boot") != "hd":
            emit("error", error="this emulated ST booted from its floppy, so it has no mouse to open VS Studio with: "
                                "double-click VSTUDIO.PRG in the Emulator view, or /atari vs boot")
            return NOTHING
        if st.get("accessory") == "answering" and answered is None:
            answered = time.monotonic()
        if answered is not None and time.monotonic() - answered >= OPEN_SETTLE_S:
            break
        if time.monotonic() > until:
            emit("error", error=f"the emulated ST's desktop was not up in {timeout:.0f} s (REMOTE.ACC {st.get('accessory')})")
            return FAILED
        time.sleep(1.0)
    folder = (st.get("midi") or {}).get("dir")
    rec = recorder(folder) if folder else None
    if rec and int(rec.get("rx_bytes") or 0) > 0:
        # VS Studio already talks to the model: a double-click now would land in its own window
        emit("vs_open", ok=True, x=None, y=None, rx=int(rec["rx_bytes"]), waited_s=round(time.monotonic() - start, 1), already=True)
        log(f"VS Studio is already running: the VS-1680 model has had {rec['rx_bytes']} bytes from it; nothing was clicked")
        embedded_report(folder)
        return OK
    if st.get("rez") != 1:
        tos = st.get("tos")
        emit("error", error=f"the ST is in {'low' if st.get('rez') == 0 else 'high' if st.get('rez') == 2 else 'an unknown'} resolution and "
                            "VS Studio needs medium: " + (
                                "with TOS 1.04 the desktop comes from C:\\DESKTOP.INF, so VSTUDIO.ST's medium resolution and A: window are not "
                                "used; in the Emulator view pick Options > Set Preferences > Medium, open drive A and double-click VSTUDIO.PRG, "
                                "or start with TOS 1.00 (the default), whose desktop takes them from A:" if tos != "1.00" else
                                "with TOS 1.00 the desktop takes VSTUDIO.ST's DESKTOP.INF from A:, which sets it; is VSTUDIO.ST in A:?"))
        return NOTHING
    image = st.get("a_mounted") or st.get("a")
    if not image:
        emit("error", error="drive A: of the emulated ST is empty: /atari vs boot puts VSTUDIO.ST there")
        return NOTHING
    spot, why = prg_icon(image)
    if spot is None:
        emit("error", error=why)
        return NOTHING
    x, y = spot
    code, ev = emu_verb("dclick", x, y)
    if code != 0 or not ev.get("ok"):
        emit("error", error=f"the double-click on {PRG} at ({x}, {y}) was refused: {ev.get('error') or f'exit {code}'}")
        return FAILED
    log(f"double-clicked {PRG} at ({x}, {y}) in the A: window")
    if not folder:
        emit("vs_open", ok=True, x=x, y=y, rx=None, waited_s=round(time.monotonic() - start, 1))
        log("this emulated ST has no MIDI peer, so nothing here can see VS Studio start: the Emulator view shows it")
        return OK
    while time.monotonic() < until:
        rec = recorder(folder)
        if rec and int(rec.get("rx_bytes") or 0) > 0:
            emit("vs_open", ok=True, x=x, y=y, rx=int(rec["rx_bytes"]), waited_s=round(time.monotonic() - start, 1))
            log(f"VS Studio is running: the VS-1680 model has had {rec['rx_bytes']} bytes from it")
            embedded_report(folder)
            return OK
        time.sleep(1.0)
    emit("vs_open", ok=False, x=x, y=y, rx=0, waited_s=round(time.monotonic() - start, 1))
    emit("error", error=f"VS Studio sent the VS-1680 model nothing in {timeout:.0f} s after the double-click: the Emulator view "
                        f"shows what the ST did (a second double-click there opens it if the first missed)")
    return FAILED


# VS Studio's transport row (studio_ui.c, in the source folder): button i at x 1 + 56 i, 54 wide, y 12 to 22
TRANSPORT = ("zero", "rew", "fwd", "play", "stop", "record", "out")
TRANSPORT_WANT = {"zero": "Stopped", "rew": "Rewind", "fwd": "Forward", "play": "Playing", "stop": "Stopped",
                  "record": "Recording", "out": "Playing"}
TRANSPORT_Y = 17
CONFIRM_YES = (551, 193)        # the notice line's Yes: x 525 to 578, y 187 and below
ZERO_S = 0.5                    # how close to 0 s the model must be after zero


def transport_spot(what):
    return 28 + 56 * TRANSPORT.index(what), TRANSPORT_Y


def verb_transport(rest):
    usage = "vstudio.py transport zero|rew|fwd|play|stop|record|out [--timeout 1..60]"
    if not rest or rest[0] not in TRANSPORT or len(rest) not in (1, 3):
        emit("error", error=usage)
        return BAD_ARGS
    what, wait = rest[0], 8.0
    if len(rest) == 3:
        if rest[1] != "--timeout" or not rest[2].isdigit() or not 1 <= int(rest[2]) <= 60:
            emit("error", error=usage)
            return BAD_ARGS
        wait = float(rest[2])
    code, st = emu_verb("status")
    if not st.get("running"):
        emit("error", error="no emulated ST is running: /atari vs boot starts one with VS Studio open")
        return NOTHING
    folder = (st.get("midi") or {}).get("dir")
    if not folder:
        emit("error", error="this emulated ST has no VS-1680 model on its MIDI ports, so nothing would answer VS Studio: /atari vs boot")
        return NOTHING
    if st.get("boot") != "hd":
        emit("error", error="this emulated ST booted from its floppy, so it has no mouse to press VS Studio's buttons with")
        return NOTHING
    before = recorder(folder)
    if not before or int(before.get("rx_bytes") or 0) == 0:
        emit("error", error="VS Studio has sent the VS-1680 model nothing yet, so it is not running: /atari vs open opens it")
        return NOTHING
    start = time.monotonic()
    x, y = transport_spot(what)
    clicks = [(x, y)] + ([CONFIRM_YES] if what == "record" else [])
    for i, (cx, cy) in enumerate(clicks):
        if i:
            time.sleep(0.5)          # VS Studio draws its question before the Yes is there to press
        code, ev = emu_verb("click", cx, cy)
        if code != 0 or not ev.get("ok"):
            emit("error", error=f"the click at ({cx}, {cy}) was refused: {ev.get('error') or f'exit {code}'}")
            return FAILED
    want = TRANSPORT_WANT[what]
    until = time.monotonic() + wait
    rec = before
    while True:
        rec = recorder(folder) or rec
        mode, secs = rec.get("mode"), float(rec.get("seconds") or 0)
        if mode == want and (what != "zero" or secs <= ZERO_S):
            break
        if time.monotonic() >= until:
            emit("vs_transport", ok=False, what=what, want=want, mode=mode, seconds=round(secs, 2), waited_s=round(time.monotonic() - start, 1))
            emit("error", error=f"{what}: the VS-1680 model is {mode} at {secs:.1f} s after {wait:.0f} s, not {want}"
                                + (" at 0 s" if what == "zero" else "") + ": VS Studio may be asking a question or on a page that "
                                "swallows the click (the Emulator view shows it)")
            return FAILED
        time.sleep(0.2)
    emit("vs_transport", ok=True, what=what, want=want, mode=mode, seconds=round(secs, 2), waited_s=round(time.monotonic() - start, 1))
    log(f"{what}: the VS-1680 model is {mode} at {secs:.1f} s")
    return OK


def verb_emulator(rest):
    what = rest[0] if rest else "status"
    folder = source_dir()
    if what == "status" and len(rest) <= 1:
        emulator_report()
        return OK
    if what == "status" and len(rest) == 3 and rest[1] == "--dir":
        embedded_report(rest[2])
        return OK
    if what == "stop" and len(rest) == 1:
        code, text = user_systemd(["systemctl", "--user", "stop", UNIT + ".service"], timeout=40)
        st = bench_state()
        emit("vs_emulator", state=st, unit=UNIT, run_dir=None, recorder=None, traffic=[])
        log(f"VS-1680 emulator: {st}" + (f" ({text})" if code != 0 and text else ""))
        return OK if st in ("inactive", "failed") else FAILED
    if what == "start":
        sync, control, tos, words = "Clock", False, "1.00", rest[1:]
        while words:
            if words[0] == "--sync" and len(words) > 1 and words[1] in ("Clock", "MTC"):
                sync, words = words[1], words[2:]
            elif words[0] == "--tos" and len(words) > 1:
                tos, words = words[1], words[2:]
            elif words[0] == "--control":
                control, words = True, words[1:]
            else:
                emit("error", error="vstudio.py emulator start [--sync Clock|MTC] [--tos 1.00|1.04|ROM] [--control]")
                return BAD_ARGS
        script = os.path.join(folder, "virtual_vs.py")
        disk = os.path.join(folder, CONTROL_IMAGE if control else IMAGE)
        if not os.path.exists(script) or not os.path.exists(disk):
            emit("error", error=f"the VS-1680 emulator needs virtual_vs.py and {os.path.basename(disk)} in {folder}" +
                 (": /atari vs build --ref feature/sidecart-control makes the control build" if control else ""))
            return NOTHING
        if control and not has_gemctl(disk):
            emit("error", error=f"{disk} has no GEMCTL.ACC: /atari vs build --ref feature/sidecart-control makes the control disk with it")
            return NOTHING
        # virtual_vs.py needs a TOS image (--rom is required since the control branch); the same ones emu start finds
        import emu  # noqa: PLC0415 (only here: the emulator's ROM finder)
        try:
            rom = emu.find_rom(tos, atari_home())[0]
        except emu.EmuError as e:
            emit("error", error=str(e))
            return NOTHING
        if bench_state() in ("active", "activating"):
            emulator_report()
            log("already running: /atari vs emulator stop ends it")
            return OK
        os.makedirs(sessions_dir(), mode=0o700, exist_ok=True)
        new = tempfile.mkdtemp(prefix="session.", dir=sessions_dir())
        extra = []
        if control:
            # the emulated cartridge's relay logs to the session folder, not the bench's shared remote.jsonl
            extra = ["--disk", disk, "--sidecart-control"]
        code, text = user_systemd(["systemd-run", "--user", "--collect", f"--unit={UNIT}",
                                   *([f"--setenv=VS_STUDIO_DEBUG_LOG={new}/remote.jsonl"] if control else []),
                                   "/usr/bin/python3", "-u", script, "--rom", rom, "--run-dir", new, "--sync", sync, *extra])
        time.sleep(2.5)
        st = bench_state()
        if code != 0 or st not in ("active", "activating"):
            emit("vs_emulator", state=st, unit=UNIT, run_dir=None, recorder=None, traffic=[])
            emit("error", error=f"the VS-1680 emulator did not start ({st}): {text[-300:] or 'systemd-run said nothing'}; "
                                f"journalctl --user -u {UNIT} has its words")
            return FAILED
        emulator_report()
        log(f"started with {sync} sync: Hatari and the virtual recorder open as two windows on this host's desktop; "
            f"double-click {PRG} in Hatari's drive A window" +
            (f"; Linux control through the emulated cartridge: name its relay on every command, e.g. /atari gem status --link {new}/studio.link "
             f"(without --link, gem and vs ctl refuse while this relay is live, so nothing meant for it reaches the real ST)" if control else ""))
        return OK
    emit("error", error="vstudio.py emulator start [--sync Clock|MTC] | stop | status")
    return BAD_ARGS


# ---------------------------------------------------------------- status, build, stage

def report(with_bench=True):
    folder = source_dir()
    if not os.path.isdir(folder):
        emit("vstudio", dir=folder, found=False)
        log(f"VS Studio: no source folder at {folder} (set ATARI_VSTUDIO in ~/.config/atari-1040st/settings.env)")
        return NOTHING
    prg, image = file_info(os.path.join(folder, PRG)), file_info(os.path.join(folder, IMAGE))
    staged = file_info(staged_image())
    stale = stale_sources(folder, prg["mtime"]) if prg else []
    missing = [t for t in TOOLS if not shutil.which(t)]
    rel = release_dir()
    release = [f for _d, _s, fs in os.walk(rel) for f in fs] if os.path.isdir(rel) else []
    bench = bench_state() if with_bench else "unknown"
    manual = os.path.join(folder, MANUAL)
    results = os.path.join(folder, RESULTS)
    ref = export_ref() if folder == export_dir() else None
    heads = repo_heads()
    control = file_info(os.path.join(folder, CONTROL_IMAGE))
    emit("vstudio", dir=folder, found=True, prg=prg, image=image, stale=stale, missing_tools=missing, builder=os.path.exists(os.path.join(folder, "build_studio.py")),
         ref=ref, heads=heads[:6], control=control,
         staged=staged, staged_same=bool(staged and image and staged["sha256"] == image["sha256"]), release=rel if release else None, release_files=len(release),
         emulator=bench, manual=manual if os.path.exists(manual) else None, results=results if os.path.exists(results) else None)
    if not prg or not image:
        log(f"VS Studio: {folder} holds no build yet ({PRG} {'there' if prg else 'missing'}, {IMAGE} {'there' if image else 'missing'}): /atari vs build")
        return NOTHING
    log(f"VS Studio in {folder}")
    if ref:
        log(f"  built from {ref['ref']} at {ref['sha'][:7]} ({ref['date']}: {ref['subject'][:90]}) of {ref['repo']}")
        moved = [h for h in heads if h["ref"] == ref["ref"] and not ref["sha"].startswith(h["sha"])]
        if moved:
            log(f"  {ref['ref']} has moved on to {moved[0]['sha']} ({moved[0]['date']}: {moved[0]['subject'][:80]}): /atari vs build --ref {ref['ref']}")
    elif folder == os.path.expanduser(LEGACY_DIR) and heads:
        log(f"  this is the old folder; VS Studio's repository is {repo_dir()}: /atari vs build builds a ref of it (default main)")
    if heads:
        log("  repository: " + "; ".join(f"{h['ref']} {h['sha']} {h['date']}" for h in heads[:4]))
    log(f"  {PRG}  {prg['bytes']} bytes, built {when(prg['mtime'])}, sha256 {prg['sha256']}")
    log(f"  {IMAGE}   {image['bytes']} bytes, built {when(image['mtime'])}, sha256 {image['sha256']}")
    log("  sources: " + (f"{len(stale)} changed since that build ({', '.join(stale[:6])}{', ...' if len(stale) > 6 else ''}): /atari vs build" if stale else "none changed since that build"))
    if staged and image and staged["sha256"] == image["sha256"]:
        log(f"  staged: {staged['path']} is this build" + (f"; its {len(release)} files are in {rel}" if release else "; its files are not unpacked (/atari vs stage)"))
    else:
        log(f"  staged: {'an older build is' if staged else 'nothing is'} in {staged_image()}: /atari vs stage")
    if control:
        log(f"  {CONTROL_IMAGE} {control['bytes']} bytes, sha256 {control['sha256'][:16]}...: the SidecarTridge control build with GEMCTL.ACC (vs emulator start --control boots it)")
    log("  builder tools: " + ("all found" if not missing else f"missing {', '.join(missing)}"))
    if with_bench:
        log(f"  VS-1680 emulator: {bench}" + (" (/atari vs emulator status shows the recorder)" if bench == "active" else ""))
    return OK


def run_builder(folder, *args):
    """run the folder's build_studio.py -> exit code (its last lines logged)"""
    builder = os.path.join(folder, "build_studio.py")
    log(f"running {builder}" + (f" {' '.join(args)}" if args else ""))
    try:
        r = subprocess.run(["/usr/bin/python3", builder, *args], cwd=folder, capture_output=True, text=True, timeout=600, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        emit("error", error="the builder did not end in 10 minutes")
        return 124
    lines = [x for x in (r.stdout + r.stderr).strip().splitlines() if "RWX permissions" not in x and "GNU-stack" not in x and "deprecated" not in x]
    for line in lines[-12:]:
        log("  " + line[:300])
    return r.returncode


def has_gemctl(image):
    """-> True when the control disk holds GEMCTL.ACC in its root (mdir)"""
    try:
        r = subprocess.run(["mdir", "-b", "-i", image, "::GEMCTL.ACC"], capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return r.returncode == 0 and "GEMCTL.ACC" in r.stdout.upper()


def control_disk(folder):
    """VSCTRL.ST (the SidecarTridge control build) with GEMCTL.ACC added from this mod's atari/build.sh, so a Hatari
    bench or a floppy boot has the GEM accessory on A: while C: holds its mailbox -> True when made"""
    if run_builder(folder, "--sidecart-control", "C") != 0 or not os.path.exists(os.path.join(folder, CONTROL_IMAGE)):
        emit("error", error=f"the control build ({CONTROL_IMAGE}) failed")
        return False
    out = os.path.join(folder, ".gemctl")
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    try:
        r = subprocess.run(["bash", os.path.join(here, "atari", "build.sh"), out, "gemctl"], capture_output=True, text=True, timeout=300, stdin=subprocess.DEVNULL)
        if r.returncode == 0:
            r = subprocess.run(["mcopy", "-o", "-i", os.path.join(folder, CONTROL_IMAGE), os.path.join(out, "GEMCTL.ACC"), "::GEMCTL.ACC"],
                               capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as e:
        emit("error", error=f"GEMCTL.ACC: {e}")
        return False
    if r.returncode != 0:
        emit("error", error=f"GEMCTL.ACC was not built or not added to {CONTROL_IMAGE}: {(r.stdout + r.stderr).strip()[-300:]}")
        return False
    if not has_gemctl(os.path.join(folder, CONTROL_IMAGE)):
        emit("error", error=f"GEMCTL.ACC is not on {CONTROL_IMAGE} after mcopy")
        return False
    log(f"  {CONTROL_IMAGE}: the control build, with GEMCTL.ACC (this mod's atari/build.sh gemctl) on A:")
    return True


def build_in_place(folder):
    if not os.path.exists(os.path.join(folder, "build_studio.py")):
        emit("error", error=f"no build_studio.py in {folder}")
        return NOTHING
    code = run_builder(folder)
    if code != 0:
        emit("error", error=f"the builder ended with exit {code}; the build in {folder} is as it was")
        return FAILED
    log("the builder ended with exit 0 (it compares the program on the image with the one it linked; it runs no Hatari suite)")
    return report(with_bench=False)


def verb_build(rest):
    """build from a ref of the git repository in an export of its own: a checkout someone works in is never written"""
    named = setting("ATARI_VSTUDIO", "")
    if named:
        if rest:
            emit("error", error=f"ATARI_VSTUDIO names {named}, built in place: --ref needs it unset")
            return BAD_ARGS
        return build_in_place(os.path.expanduser(named))
    ref = setting("ATARI_VSTUDIO_REF", "main")
    if len(rest) == 2 and rest[0] == "--ref" and rest[1]:
        ref = rest[1]
    elif rest:
        emit("error", error="vstudio.py build [--ref REF]")
        return BAD_ARGS
    if ref.startswith("-"):
        emit("error", error=f"not a ref: {ref}")
        return BAD_ARGS
    sha = (git("rev-parse", "--verify", "--end-of-options", ref + "^{commit}") or "").strip()
    if not sha:
        heads = ", ".join(h["ref"] for h in repo_heads()[:8])
        emit("error", error=f"no ref {ref!r} in {repo_dir()} (ATARI_VSTUDIO_GIT)" + (f"; it has {heads}" if heads else ": not a git repository"))
        return NOTHING
    date, subject = ((git("log", "-1", "--format=%cs%x09%s", sha) or "").strip().split("\t", 1) + [""])[:2]
    os.makedirs(builds_dir(), exist_ok=True)
    lock = open(os.path.join(builds_dir(), ".lock"), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock.close()
        emit("error", error="another vs build is running (vstudio/builds/.lock): wait for it")
        return FAILED
    with lock:
        return export_and_build(ref, sha, date, subject)


def export_and_build(ref, sha, date, subject):
    work = tempfile.mkdtemp(prefix=f"{sha[:7]}-", dir=builds_dir())
    log(f"exporting {ref} ({sha[:7]} {date} {subject[:80]}) from {repo_dir()} to {work}")
    try:
        arch = subprocess.Popen(["git", "-C", repo_dir(), "archive", sha], stdout=subprocess.PIPE, stdin=subprocess.DEVNULL)
        untar = subprocess.run(["tar", "-x", "-C", work], stdin=arch.stdout, capture_output=True, timeout=120)
        arch.stdout.close()
        if arch.wait(timeout=60) != 0 or untar.returncode != 0:
            raise OSError(untar.stderr.decode(errors="replace")[-200:] or "git archive failed")
    except (OSError, subprocess.TimeoutExpired) as e:
        shutil.rmtree(work, ignore_errors=True)
        emit("error", error=f"export failed: {e}")
        return FAILED
    if not os.path.exists(os.path.join(work, "build_studio.py")):
        shutil.rmtree(work, ignore_errors=True)
        emit("error", error=f"{ref} has no build_studio.py")
        return NOTHING
    code = run_builder(work)
    if code != 0 or not os.path.exists(os.path.join(work, PRG)):
        shutil.rmtree(work, ignore_errors=True)
        emit("error", error=f"the builder ended with exit {code}; the build in {export_dir()} is as it was")
        return FAILED
    control = os.path.exists(os.path.join(work, "sidecart", "control.py"))
    if control and not control_disk(work):
        shutil.rmtree(work, ignore_errors=True)
        emit("error", error=f"{ref} has the SidecarTridge control code but its control disk was not made; the build in {export_dir()} is as it was")
        return FAILED
    made = control
    with open(os.path.join(work, ".vsref.json"), "w", encoding="utf-8") as f:
        json.dump({"repo": repo_dir(), "ref": ref, "sha": sha, "date": date, "subject": subject, "control": made, "built": round(time.time())}, f)
    os.chmod(work, 0o755)
    # switch the pointer in one rename; a reader sees the old build or the new one, never neither
    previous = os.path.realpath(export_dir()) if os.path.islink(export_dir()) else None
    if os.path.isdir(export_dir()) and not os.path.islink(export_dir()):
        shutil.rmtree(export_dir())  # an export made before builds/ existed
    tmp = os.path.join(os.path.dirname(export_dir()), f".src-{os.getpid()}")
    with contextlib.suppress(FileNotFoundError):
        os.unlink(tmp)
    os.symlink(work, tmp)
    os.replace(tmp, export_dir())
    keep = {work, previous}
    for name in os.listdir(builds_dir()):
        p = os.path.join(builds_dir(), name)
        if os.path.isdir(p) and p not in keep:
            shutil.rmtree(p, ignore_errors=True)
    log(f"built {ref} at {sha[:7]} in {work}" + (f"; {CONTROL_IMAGE} too (Linux control: /atari vs link)" if made else "; no SidecarTridge control in this ref") +
        " (the builder compares the program on the image with the one it linked; it runs no Hatari suite)")
    return report(with_bench=False)


def verb_stage():
    folder = source_dir()
    src = os.path.join(folder, IMAGE)
    if not os.path.exists(src):
        emit("error", error=f"no {IMAGE} in {folder}: /atari vs build")
        return NOTHING
    dst = staged_image()
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    tmp = dst + ".tmp"
    shutil.copyfile(src, tmp)
    os.replace(tmp, dst)
    rel = release_dir()
    work = rel + ".new"
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)
    try:
        r = subprocess.run(["mcopy", "-s", "-n", "-i", dst, "::*", work + "/"], capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as e:
        shutil.rmtree(work, ignore_errors=True)
        emit("error", error=f"mcopy could not unpack the image: {e}")
        return FAILED
    if r.returncode != 0 or not os.path.exists(os.path.join(work, PRG)):
        shutil.rmtree(work, ignore_errors=True)
        emit("error", error=f"unpacking the image failed (mcopy exit {r.returncode}): {r.stderr.strip()[-200:]}")
        return FAILED
    if sha256(os.path.join(work, PRG)) != sha256(os.path.join(folder, PRG)):
        shutil.rmtree(work, ignore_errors=True)
        emit("error", error=f"the {PRG} on the image is not the {PRG} beside it in {folder}: build again before staging")
        return FAILED
    shutil.rmtree(rel, ignore_errors=True)
    os.replace(work, rel)
    files = sorted(os.path.relpath(os.path.join(d, f), rel) for d, _s, fs in os.walk(rel) for f in fs)
    emit("vs_staged", image=dst, sha256=sha256(dst), release=rel, files=files)
    log(f"staged {dst} (sha256 {sha256(dst)}) and its {len(files)} files in {rel}")
    return OK


def main(argv):
    verb, rest = (argv[0] if argv else ""), argv[1:]
    if verb == "status" and not rest:
        return report()
    if verb == "build":
        return verb_build(rest)
    if verb == "stage" and not rest:
        return verb_stage()
    if verb in ("emulator", "bench"):
        return verb_emulator(rest)
    if verb == "peer":
        return verb_peer(rest)
    if verb == "open":
        return verb_open(rest)
    if verb == "transport":
        return verb_transport(rest)
    emit("error", error="vstudio.py: status | build | stage | emulator start [--sync Clock|MTC] | emulator stop | emulator status [--dir DIR] | peer --dir DIR | open | transport WHAT")
    return BAD_ARGS


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
