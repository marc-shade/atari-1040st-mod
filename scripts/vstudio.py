#!/usr/bin/python3
"""VS Studio: the Roland VS-1680 controller for the 1040ST (VSTUDIO.PRG), as built in its own source folder.
This worker does not hold the program's source: it reports on that folder's build, runs its builder, stages the
release where the mod's other verbs find it, and starts or stops the desktop bench (Hatari with the virtual VS-1680).

  vstudio.py status            the build: program and disk image (size, sha256, when), sources newer than it, the
                               staged copy, the tools the builder needs, the virtual bench
  vstudio.py build             run the folder's own build_studio.py, then report the new build
  vstudio.py stage             copy VSTUDIO.ST to floppies/ under the data folder and unpack its files to
                               vstudio/release/ there (what `emu start VSTUDIO.ST`, `card put` and `card sync` take)
  vstudio.py emulator start [--sync Clock|MTC] | stop | status
                               the VS-1680 emulator: Hatari with VS Studio wired by MIDI to a virtual VS-1680, two
                               windows on this host's desktop (a user unit); status also gives what the virtual
                               recorder last wrote of itself (transport, 16 tracks) and its last MIDI packets

Settings (the environment, else ~/.config/atari-1040st/settings.env): ATARI_VSTUDIO (the source folder, default
~/atari-st/vs1680), ATARI_HOME (the mod's data folder, default ~/atari-st).

JSON lines on stdout: {"ev":"vstudio", ...} the build as data, {"ev":"vs_staged", ...},
{"ev":"vs_emulator","state","run_dir","recorder","traffic"},
{"ev":"log","text"} for a person, {"ev":"error","error"}.
Exit codes: 0 done, 2 nothing to do it with (no folder, no build), 3 the step failed, 4 bad arguments.

Gaps / not covered: `build` runs the folder's builder as it is and reports its exit; it runs none of the folder's
Hatari suites (test_studio_hatari.py, test_virtual_vs.py), so a build that links is not a build that works. A
source newer than the program is found by file times only. The VS-1680 emulator needs a desktop session; starting
it is asked of the user's systemd (directly, else over an ssh loopback), its windows are not looked at from here,
and its state is what the virtual recorder writes to its run folder, not what the real VS-1680 would do.
"""
import contextlib
import hashlib
import json
import os
import shlex
import shutil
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


def source_dir():
    return setting("ATARI_VSTUDIO", os.path.expanduser("~/atari-st/vs1680"))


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


def verb_emulator(rest):
    what = rest[0] if rest else "status"
    folder = source_dir()
    if what == "status" and len(rest) <= 1:
        emulator_report()
        return OK
    if what == "stop" and len(rest) == 1:
        code, text = user_systemd(["systemctl", "--user", "stop", UNIT + ".service"], timeout=40)
        st = bench_state()
        emit("vs_emulator", state=st, unit=UNIT, run_dir=None, recorder=None, traffic=[])
        log(f"VS-1680 emulator: {st}" + (f" ({text})" if code != 0 and text else ""))
        return OK if st in ("inactive", "failed") else FAILED
    if what == "start":
        sync = "Clock"
        if len(rest) == 3 and rest[1] == "--sync" and rest[2] in ("Clock", "MTC"):
            sync = rest[2]
        elif len(rest) != 1:
            emit("error", error="vstudio.py emulator start [--sync Clock|MTC]")
            return BAD_ARGS
        script = os.path.join(folder, "virtual_vs.py")
        if not os.path.exists(script) or not os.path.exists(os.path.join(folder, IMAGE)):
            emit("error", error=f"the VS-1680 emulator needs virtual_vs.py and {IMAGE} in {folder}")
            return NOTHING
        if bench_state() in ("active", "activating"):
            emulator_report()
            log("already running: /atari vs emulator stop ends it")
            return OK
        os.makedirs(sessions_dir(), mode=0o700, exist_ok=True)
        new = tempfile.mkdtemp(prefix="session.", dir=sessions_dir())
        code, text = user_systemd(["systemd-run", "--user", "--collect", f"--unit={UNIT}", "/usr/bin/python3", "-u", script,
                                   "--run-dir", new, "--sync", sync])
        time.sleep(2.5)
        st = bench_state()
        if code != 0 or st not in ("active", "activating"):
            emit("vs_emulator", state=st, unit=UNIT, run_dir=None, recorder=None, traffic=[])
            emit("error", error=f"the VS-1680 emulator did not start ({st}): {text[-300:] or 'systemd-run said nothing'}; "
                                f"journalctl --user -u {UNIT} has its words")
            return FAILED
        emulator_report()
        log(f"started with {sync} sync: Hatari and the virtual recorder open as two windows on this host's desktop; "
            f"double-click {PRG} in Hatari's drive A window")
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
    emit("vstudio", dir=folder, found=True, prg=prg, image=image, stale=stale, missing_tools=missing, builder=os.path.exists(os.path.join(folder, "build_studio.py")),
         staged=staged, staged_same=bool(staged and image and staged["sha256"] == image["sha256"]), release=rel if release else None, release_files=len(release),
         emulator=bench, manual=manual if os.path.exists(manual) else None, results=results if os.path.exists(results) else None)
    if not prg or not image:
        log(f"VS Studio: {folder} holds no build yet ({PRG} {'there' if prg else 'missing'}, {IMAGE} {'there' if image else 'missing'}): /atari vs build")
        return NOTHING
    log(f"VS Studio in {folder}")
    log(f"  {PRG}  {prg['bytes']} bytes, built {when(prg['mtime'])}, sha256 {prg['sha256']}")
    log(f"  {IMAGE}   {image['bytes']} bytes, built {when(image['mtime'])}, sha256 {image['sha256']}")
    log("  sources: " + (f"{len(stale)} changed since that build ({', '.join(stale[:6])}{', ...' if len(stale) > 6 else ''}): /atari vs build" if stale else "none changed since that build"))
    if staged and image and staged["sha256"] == image["sha256"]:
        log(f"  staged: {staged['path']} is this build" + (f"; its {len(release)} files are in {rel}" if release else "; its files are not unpacked (/atari vs stage)"))
    else:
        log(f"  staged: {'an older build is' if staged else 'nothing is'} in {staged_image()}: /atari vs stage")
    log("  builder tools: " + ("all found" if not missing else f"missing {', '.join(missing)}"))
    if with_bench:
        log(f"  VS-1680 emulator: {bench}" + (" (/atari vs emulator status shows the recorder)" if bench == "active" else ""))
    return OK


def verb_build():
    folder = source_dir()
    builder = os.path.join(folder, "build_studio.py")
    if not os.path.exists(builder):
        emit("error", error=f"no build_studio.py in {folder}")
        return NOTHING
    log(f"running {builder}")
    try:
        r = subprocess.run(["/usr/bin/python3", builder], cwd=folder, capture_output=True, text=True, timeout=600, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        emit("error", error="the builder did not end in 10 minutes")
        return FAILED
    for line in (r.stdout + r.stderr).strip().splitlines()[-25:]:
        log("  " + line[:300])
    if r.returncode != 0:
        emit("error", error=f"the builder ended with exit {r.returncode}; the build in {folder} is as it was")
        return FAILED
    log("the builder ended with exit 0 (it compares the program on the image with the one it linked; it runs no Hatari suite)")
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
    if verb == "build" and not rest:
        return verb_build()
    if verb == "stage" and not rest:
        return verb_stage()
    if verb in ("emulator", "bench"):
        return verb_emulator(rest)
    emit("error", error="vstudio.py: status | build | stage | emulator start [--sync Clock|MTC] | emulator stop | emulator status")
    return BAD_ARGS


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
