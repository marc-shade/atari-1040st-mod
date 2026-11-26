#!/usr/bin/env python3
"""stprobe.py: run STPROBE.TOS on the Atari, keep its reports on this host, show and compare them.

STPROBE.TOS (atari/stprobe.c) reports what software can see of the ST as lines "P <key> <value>",
ending with "P end lines=<n> sum=$<hex>" so a lost or changed byte is detected. Spec:
docs/superpowers/specs/2026-11-23-stprobe-design.md. Output is JSON Lines like the other workers.

Usage:
  stprobe.py [--host H] run [--level 1|2] [--midi S] [--screenshot] [--drive C] [--timeout S] [--rom]
        DevOps with its runner active. Loads EmuTOS first when the ST runs ROM TOS (programs crash
        under the TOS 1.00 runner), uploads STPROBE.TOS when its size differs, runs it with the debug
        stream open, takes the report file when it checks out (else the debug copy), adds the
        cartridge's own status, stores the result and shows it.
        --rom probes the OS the ST is running and starts no EmuTOS: STPROBE writes no file to the
        card (under the TOS 1.00 runner the call after a card-file write crashes; the worker still
        uploads STPROBE.TOS itself through the cartridge when the card's copy differs), the report
        comes over the debug stream alone, and STPROBE ends with a cold reset of the ST (R=1)
        because its return to DevOps crashes there. The worker then waits (--back S, default 120)
        until the runner is idle and the ST answers again; a probe that returns instead is an error
        (5). No --screenshot in this mode: it is a card file.
        A default run stops (3) when an old report or screenshot on the card cannot be removed, so an
        old file cannot pass for a new one; a requested screenshot that does not arrive makes it 1.
        The basepage is freed only after a clean exit or a load that was never started: after a
        timeout the program may still run, and after a lost program the ST may have restarted.
  stprobe.py import FILE [--source NAME]        a report written in studio mode, by hand or in Hatari
  stprobe.py [--host H] pull [REMOTE] [--source NAME]
        fetch a report from the card through DevOps or the File Manager (default /STPROBE.TXT: with
        an empty command line STPROBE writes \\STPROBE.TXT, the root of the drive it runs on, which
        is D: from the studio menu) and import it (source "studio")
  stprobe.py list                                the stored reports, oldest first
  stprobe.py show [REF]                          one report, decoded (REF: latest, -2, ..., a source name
        such as hatari-tos100 for its newest report, a stored name with or without .json, or a file)
  stprobe.py diff [A] [B] [--all]                what changed from A (default -2) to B (default latest);
        volatile keys (timers, clock) are skipped and measured values move within 5% unless --all

Store: $ATARI_HOME/probes/<UTC stamp>-<source>.json (raw lines, keys, meta), screenshots beside as PNG.
A stored report is never replaced: a name already taken in the same second moves the stamp on by a
second. A report is intact only when its first line is P probe.format with a format this host reads
(1) and its end line's count and sum check out.
Exit codes: 0 ok; 1 report damaged or incomplete; 2 device unreachable; 3 the API or runner refused;
4 bad arguments or tool missing; 5 the probe failed on the ST; 6 timeout, a program the runner lost, or
(--rom) an ST that did not come back after its reset; 7 a worker error (the run log has the traceback).

Gaps / not covered: the run path depends on DevOps's runner and GEMDRIVE on drive --drive (C by default);
EmuTOS replaces the running OS for a runner probe, so os.* and vec.* describe EmuTOS there (rom.* still
reads the ROM); studio mode, Hatari and run --rom probe a real TOS as the running OS. run --rom is tested
against a scripted cartridge (test_stprobe.RunModeTest) and STPROBE's R=1 ending in Hatari on TOS 1.04. Its
one run on the real ST (2026-11-23) delivered the report and reached the reset, but the ST did not answer
the runner again within 180 s: there the run ends with 6 and the ST needs its power switch.
"""
import binascii
import datetime
import glob
import hashlib
import json
import os
import re
import struct
import sys
import time
import traceback
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

ATARI_HOME = os.environ.get("ATARI_HOME") or os.path.expanduser("~/atari-st")
STORE = os.path.join(ATARI_HOME, "probes")
TOOL_LOCAL = os.path.join(ATARI_HOME, "tools", "STPROBE.TOS")
TOOL_REMOTE = "/TOOLS/STPROBE.TOS"
REPORT_REMOTE = "/TOOLS/STPROBE.TXT"
SHOT_REMOTE = "/TOOLS/STPROBE.SCR"
STUDIO_REMOTE = "/STPROBE.TXT"

LINE = re.compile(r"^P (\S+)(?: (.*))?$")
END = re.compile(r"^lines=(\d+) sum=\$([0-9A-Fa-f]{1,8})$")
FORMATS = {"1"}     # the report formats this host reads (the first line, P probe.format <n>)
VOLATILE = {"sys.hz_200", "sys.frclock", "probe.cmdline", "midi.first", "midi.pending", "midi.full"}
VOLATILE_PREFIX = ("clock.",)
MEASURED = {"video.vbl_per_s", "midi.bytes", "midi.active_sensing", "midi.clock", "midi.other", "midi.listen_ms"}
MEASURED_PREFIX = ("speed.",)


_RUNLOG = None      # the RunLog of the run in progress; every event printed also goes into it


def emit(ev, **fields):
    rec = {"ev": ev, "t": round(time.time(), 3), **fields}
    print(json.dumps(rec), flush=True)
    if _RUNLOG:
        _RUNLOG.write("event", event=rec)


# ---------------------------------------------------------------- run log

def brief(x):
    """A value as it goes into a run log: bytes become their length, so an upload stays one short line."""
    if isinstance(x, (bytes, bytearray)):
        return f"<{len(x)} bytes>"
    if isinstance(x, dict):
        return {str(k): brief(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [brief(v) for v in x]
    if x is None or isinstance(x, (bool, int, float, str)):
        return x
    return repr(x)


class RunLog:
    """A run's log on this host: one JSON object per line ({"log": kind, "t": ...}), flushed as written, so a
    worker that dies still leaves everything up to its last call. Kinds: start, call, event, debug, traceback, end."""

    def __init__(self, path):
        self.path = path
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.f = open(path, "a", encoding="utf-8")

    def write(self, kind, **fields):
        if self.f:
            self.f.write(json.dumps({"log": kind, "t": round(time.time(), 3), **fields}) + "\n")
            self.f.flush()

    def close(self):
        if self.f:
            self.f.close()
            self.f = None


class LoggedClient:
    """A sidecart.Client whose every method call goes into the run log: its arguments, how long it took, and its
    result, or its error with the HTTP status and the device's error code. Plain attributes pass through."""

    def __init__(self, client, log):
        self._client, self._log = client, log

    def __getattr__(self, name):
        attr = getattr(self._client, name)
        if not callable(attr):
            return attr

        def call(*args, **kw):
            rec = {"method": name, "args": brief(list(args))}
            if kw:
                rec["kw"] = brief(kw)
            t0 = time.monotonic()
            try:
                result = attr(*args, **kw)
            except Exception as e:
                rec.update(ms=round((time.monotonic() - t0) * 1000), exc=type(e).__name__, error=str(e),
                           status=getattr(e, "status", None), code=getattr(e, "code", None))
                self._log.write("call", **rec)
                raise
            rec.update(ms=round((time.monotonic() - t0) * 1000), result=brief(result))
            self._log.write("call", **rec)
            return result
        return call


# ---------------------------------------------------------------- reports

def parse_report(text):
    """Report lines from any text (debug stream or file): keys, step markers, and the end-line check."""
    raw, keys, steps, problems = [], {}, [], []
    end, count, total = None, 0, 0
    for line in (text or "").splitlines():
        line = line.rstrip("\r")
        m = LINE.match(line)
        if not m:
            continue
        key, value = m.group(1), m.group(2) or ""
        if end is not None:
            problems.append(f"line after the end line: {line[:60]}")
            continue
        raw.append(line)
        if key == "end":
            e = END.match(value)
            end = {"lines": int(e.group(1)), "sum": int(e.group(2), 16)} if e else {"lines": -1, "sum": -1}
            if not e:
                problems.append(f"unreadable end line: {value[:60]}")
            continue
        count += 1
        total += sum((line + "\n").encode("latin-1", "replace"))
        if key == "step":
            steps.append(value)
            continue
        if key in keys:
            problems.append(f"duplicate key {key}")
        keys[key] = value
    total &= 0xFFFFFFFF
    last = steps[-1] if steps else None
    first = raw[0] if raw and not raw[0].startswith("P end") else None
    if first is None:
        problems.append("no P probe.format line: not an STPROBE report")
    elif not first.startswith("P probe.format "):
        problems.append(f"the first line is not P probe.format: {first[:60]}")
    if "probe.format" in keys and keys["probe.format"] not in FORMATS:
        problems.append(f"report format {keys['probe.format'][:20]}: this host reads format {', '.join(sorted(FORMATS))}")
    if end is None:
        problems.append(f"no end line: the probe stopped or bytes were lost (last step {last or 'none'})")
    elif end["lines"] >= 0:
        if end["lines"] != count:
            problems.append(f"the end line counts {end['lines']} lines, {count} arrived")
        if end["sum"] != total:
            problems.append(f"sum mismatch: the end line says ${end['sum']:08X}, the lines add up to ${total:08X}")
    return {"raw": raw, "keys": keys, "steps": steps, "last_step": last, "end": end,
            "ok": not problems, "problems": problems}


def choose_copy(file_text, debug_text):
    """The intact copy, the file first; when neither checks out, the fuller one marked damaged."""
    cands = [(name, parse_report(t)) for name, t in (("file", file_text), ("debug", debug_text)) if t]
    for name, rep in cands:
        if rep["ok"]:
            return {"transport": name, "damaged": False, "report": rep}
    if not cands:
        return {"transport": None, "damaged": True, "report": parse_report("")}
    name, rep = max(cands, key=lambda c: len(c[1]["raw"]))
    return {"transport": name, "damaged": True, "report": rep}


def _num(value):
    tok = (value or "").split(" ", 1)[0]
    try:
        return int(tok[1:], 16) if tok.startswith("$") else float(tok)
    except ValueError:
        return None


def _st_palette(value):
    out = []
    for tok in value.split():
        try:
            out.append(int(tok.lstrip("$"), 16) & 0x777)
        except ValueError:
            out.append(tok)
    return out


def diff_keys(a, b, all_keys=False, band=0.05):
    out = []
    for k in sorted(set(a) | set(b)):
        if not all_keys and (k in VOLATILE or k.startswith(VOLATILE_PREFIX)):
            continue
        if k not in a:
            out.append({"key": k, "kind": "added", "old": None, "new": b[k]})
            continue
        if k not in b:
            out.append({"key": k, "kind": "removed", "old": a[k], "new": None})
            continue
        if a[k] == b[k]:
            continue
        if not all_keys and k == "video.palette" and "yes" not in (a.get("video.ste_palette"), b.get("video.ste_palette")):
            # a plain ST keeps 3 bits per colour; the 4th reads back undefined (it changed between two
            # Hatari runs of the same TOS). Unless a report shows the STE palette, compare 3 bits.
            if _st_palette(a[k]) == _st_palette(b[k]):
                continue
        if not all_keys and (k in MEASURED or k.startswith(MEASURED_PREFIX)):
            x, y = _num(a[k]), _num(b[k])
            if x is not None and y is not None:
                if x == y or (x != 0 and y != 0 and abs(y - x) / abs(x) <= band):
                    continue
        out.append({"key": k, "kind": "changed", "old": a[k], "new": b[k]})
    return out


# ---------------------------------------------------------------- screenshots

def _png(width, height, rows):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + bytes(r) for r in rows)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def degas_to_png(data, *, native=False):
    """An uncompressed Degas picture (resolution word, 16 palette words, 32,000 screen bytes) as an RGB PNG.
    Medium resolution rows are doubled for the screen's shape unless native pixel coordinates are requested."""
    if len(data) < 34 + 32000:
        raise ValueError(f"not a Degas picture: {len(data)} bytes, need {34 + 32000}")
    rez = struct.unpack(">H", data[:2])[0]
    if rez > 2:
        raise ValueError(f"resolution word {rez:#06x}: not an uncompressed Degas picture")
    pal = struct.unpack(">16H", data[2:34])
    scr = data[34:34 + 32000]
    ste = any(c & 0x888 for c in pal)

    def chan(v):
        v &= 0xF
        return (((v & 7) << 1) | (v >> 3)) * 17 if ste else (v & 7) * 255 // 7

    rgb = [bytes((chan(c >> 8), chan(c >> 4), chan(c))) for c in pal]
    rows = []
    if rez == 2:
        on, off = (b"\x00\x00\x00", b"\xff\xff\xff") if pal[0] & 1 else (b"\xff\xff\xff", b"\x00\x00\x00")
        for y in range(400):
            line = bytearray()
            for byte in scr[y * 80:(y + 1) * 80]:
                for bit in range(7, -1, -1):
                    line += on if byte >> bit & 1 else off
            rows.append(line)
        return _png(640, 400, rows)
    planes, groups, width = (4, 20, 320) if rez == 0 else (2, 40, 640)
    for y in range(200):
        line = bytearray()
        for g in range(groups):
            off = y * 160 + g * planes * 2
            words = struct.unpack(f">{planes}H", scr[off:off + planes * 2])
            for bit in range(15, -1, -1):
                idx = 0
                for p in range(planes):
                    idx |= (words[p] >> bit & 1) << p
                line += rgb[idx]
        rows.append(line)
        if rez == 1 and not native:
            rows.append(line)
    return _png(width, len(rows), rows)


# ---------------------------------------------------------------- the store

STAMP = "%Y%m%d-%H%M%S"


def now_stamp():
    return time.strftime(STAMP, time.gmtime())


def next_stamp(stamp):
    return (datetime.datetime.strptime(stamp, STAMP) + datetime.timedelta(seconds=1)).strftime(STAMP)


def free_stamp(folder, suffixes, stamp=None):
    """A stamp (UTC, to the second) for which no <folder>/<stamp><suffix> exists yet. A name already taken in the
    same second moves the stamp on by a second, so names stay unique and in order; meta.taken_utc keeps the time."""
    stamp = stamp or now_stamp()
    while any(os.path.exists(os.path.join(folder, stamp + s)) for s in suffixes):
        stamp = next_stamp(stamp)
    return stamp


def source_name(meta):
    return re.sub(r"[^A-Za-z0-9_.-]+", "-", meta.get("source") or "probe").strip("-.") or "probe"


def save(store_dir, report, meta, stamp=None):
    """Store a report as <stamp>-<source>.json. Never replaces a stored report: a name already taken moves the
    stamp on by a second (see free_stamp). Returns the path."""
    os.makedirs(store_dir, exist_ok=True)
    src = source_name(meta)
    stamp = stamp or now_stamp()
    while True:
        path = os.path.join(store_dir, f"{stamp}-{src}.json")
        doc = {"format": 1, "meta": {**meta, "stamp": stamp}, "ok": report["ok"], "problems": report["problems"],
               "last_step": report["last_step"], "steps": report["steps"], "keys": report["keys"], "raw": report["raw"]}
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, "w") as f:
            json.dump(doc, f, indent=1)
        try:
            os.link(tmp, path)       # fails when the name is taken: an existing report is never replaced
        except FileExistsError:
            stamp = next_stamp(stamp)
            continue
        finally:
            os.unlink(tmp)
        return path


def entries(store_dir):
    return sorted(glob.glob(os.path.join(store_dir, "*.json")))


def resolve(store_dir, ref):
    if ref and os.path.isfile(ref):
        return ref
    files = entries(store_dir)
    if ref in (None, "", "latest"):
        idx = -1
    elif re.fullmatch(r"-\d+", ref):
        idx = int(ref)
    else:
        for named in (os.path.join(store_dir, ref), os.path.join(store_dir, ref + ".json")):
            if os.path.isfile(named):
                return named
        # a source name: the newest report saved from it (stems are <YYYYMMDD-HHMMSS>-<source>)
        same = [f for f in files if os.path.basename(f)[16:-5] == ref]
        if same:
            return same[-1]
        raise FileNotFoundError(f"no report {ref!r} (a file, latest, -2, ..., a name in {store_dir}, or a source name)")
    if idx == 0 or -idx > len(files):
        raise FileNotFoundError(f"{len(files)} report(s) in {store_dir}; {ref or 'latest'} is not one of them")
    return files[idx]


def load(path):
    with open(path) as f:
        return json.load(f)


# ---------------------------------------------------------------- reading a report

COUNTRIES = ["USA", "Germany", "France", "UK", "Spain", "Italy", "Sweden", "Switzerland (French)",
             "Switzerland (German)", "Turkey", "Finland", "Norway", "Denmark", "Saudi Arabia", "Netherlands",
             "Czechoslovakia", "Hungary"]
BANK = {0: "128 KB", 1: "512 KB", 2: "2 MB", 3: "?"}


def known_roms():
    """crc32 -> file name for the ROM images on this host ($ATARI_HOME/roms, Hatari's tos.img)."""
    out = {}
    for p in glob.glob(os.path.join(ATARI_HOME, "roms", "*.img")) + ["/usr/share/hatari/tos.img"]:
        try:
            with open(p, "rb") as f:
                data = f.read()
        except OSError:
            continue
        out.setdefault(binascii.crc32(data) & 0xFFFFFFFF, os.path.basename(p))
        if len(data) > 0x30000:   # a 256 KB image also matches when the ST shows only 192 KB of it
            out.setdefault(binascii.crc32(data[:0x30000]) & 0xFFFFFFFF, os.path.basename(p) + " (first 192 KB)")
    return out


def _hex(keys, k):
    tok = keys.get(k, "").split(" ", 1)[0]
    try:
        return int(tok[1:], 16) if tok.startswith("$") else None
    except ValueError:
        return None


def _tos(ver):
    return f"{ver >> 8:x}.{ver & 0xFF:02x}" if ver is not None else "?"


def _bcd_date(v):
    if v is None:
        return "?"
    s = f"{v:08x}"
    return f"{s[4:]}-{s[:2]}-{s[2:4]}"


def _conf(v):
    if v is None:
        return "?"
    country = COUNTRIES[v >> 1] if (v >> 1) < len(COUNTRIES) else f"country {v >> 1}"
    return f"{country}, {'PAL 50 Hz' if v & 1 else 'NTSC 60 Hz'}"


def _dos_date(v):
    return f"{1980 + (v >> 9)}-{v >> 5 & 15:02d}-{v & 31:02d}" if v is not None else "?"


def _dos_time(v):
    return f"{v >> 11:02d}:{v >> 5 & 63:02d}:{(v & 31) * 2:02d}" if v is not None else "?"


EXCEPTIONS = {2: "bus error", 3: "address error", 4: "illegal instruction", 5: "division by zero", 6: "CHK",
              7: "TRAPV", 8: "privilege violation", 9: "trace", 10: "line-A", 11: "line-F"}
REGS = [f"d{i}" for i in range(8)] + [f"a{i}" for i in range(8)]


def _where(a, phystop=0x400000):
    """What an address points into, by its low 24 bits (all a 68000 drives)."""
    a &= 0xFFFFFF
    if 0xFC0000 <= a < 0xFF0000 or 0xE00000 <= a < 0xF00000:
        return "ROM"
    if 0xFA0000 <= a < 0xFC0000:
        return "cartridge"
    return "RAM" if a < phystop else "no RAM there"


def _crash_lines(k, keys):
    """TOS's record of its last crash ($380: the magic, D0-D7/A0-A7, exception number, USP, 16 words of the
    supervisor stack, whose start is the 68000's exception frame). A warm reset keeps it; power-off clears it;
    TOS does not date it, so it may come from any crash since power-on."""
    if k("crash.record") != "yes":
        return ["Crash record", "  crash record at $380: none"]
    exc = int(k("crash.exception", "0") or 0)
    words = []
    for x in k("crash.stack").split():
        v = int(x.lstrip("$"), 16)
        words += [v >> 16, v & 0xFFFF]
    phystop = _hex(keys, "mem.phystop") or 0x400000
    out = ["Crash record (TOS, at $380; kept by a warm reset, undated)"]
    head = f"  exception {exc} ({EXCEPTIONS.get(exc, 'other')})"
    regs = k("crash.regs").split()
    ssp = int(regs[15].lstrip("$"), 16) if len(regs) == 16 else None
    need = 14 if exc in (2, 3) else 6          # bytes of the 68000's frame for this exception
    if ssp is not None and ssp < phystop < ssp + need:
        # TOS copied 16 words from the stack pointer; past the top of RAM there is no memory to read
        head += (f": supervisor stack at ${ssp:08X}, {phystop - ssp} bytes below the top of RAM: the saved stack is "
                 "not a whole exception frame, so no PC")
    elif exc in (2, 3) and len(words) >= 7:
        pc, access = (words[5] << 16) | words[6], (words[1] << 16) | words[2]
        head += (f": PC ${pc:08X} ({_where(pc, phystop)}), access address ${access:08X} ({_where(access, phystop)}), "
                 f"instruction ${words[3]:04X}, SR ${words[4]:04X}, function code ${words[0] & 0x1F:02X}")
    elif len(words) >= 3:
        pc = (words[1] << 16) | words[2]
        head += f": PC ${pc:08X} ({_where(pc, phystop)}), SR ${words[0]:04X}"
    out.append(head)
    if len(regs) == 16:
        out.append("  " + " ".join(f"{n}={v}" for n, v in zip(REGS[:8], regs[:8])))
        out.append("  " + " ".join(f"{n}={v}" for n, v in zip(REGS[8:], regs[8:])))
    if "crash.usp" in keys:
        out.append(f"  USP {k('crash.usp')}; stack {k('crash.stack')}")
    return out


def trace_lines(lines):
    """The T lines STPROBE sends on the debug channel after its end line, each marking a step on its way out."""
    return [line.rstrip("\r")[2:] for line in lines if line.startswith("T ")]


def exit_missing(timeout, trace):
    if trace:
        return (f'no exit code from the Atari within {timeout:g} s; the ST\'s last trace marker was "{trace[-1]}"; '
                "what arrived is saved")
    return f"no exit code from the Atari within {timeout:g} s, and no trace marker after the report; what arrived is saved"


def exit_lost(trace):
    import sidecart
    marker = f'the ST\'s last trace marker was "{trace[-1]}"' if trace else "no trace marker after the report"
    return f"{sidecart.LOST}; {marker}; what arrived is saved"


def hook_alive(c):
    """Ask the ST from inside DevOps's interrupt hook. It answers while the runner's own loop does not (a program
    hangs or loops, TOS shows bombs), as long as the ST still runs interrupts and the hook is still in its vector.
    {"hook": True, "detail": <meminfo>} or {"hook": False, "detail": <why>}."""
    from sidecart import ApiError
    try:
        return {"hook": True, "detail": c.adv_meminfo()}
    except ApiError as e:
        return {"hook": False, "detail": str(e)}


def alive_text(alive):
    if alive["hook"]:
        return ("the ST still answers from DevOps's interrupt hook: its interrupts run, the runner's own loop "
                "does not")
    return f"the ST does not answer from DevOps's interrupt hook either ({alive['detail']})"


def _kb(v):
    n = _num(v) if isinstance(v, str) else v
    return f"{int(n) // 1024} KB" if n is not None else "?"


def summarize(doc, roms=None):
    """A report as readable lines, section by section; keys it does not decode are listed raw at the end."""
    keys = doc.get("keys", {})
    meta = doc.get("meta", {})
    used = set()
    out = []

    def k(name, default=""):
        used.add(name)
        return keys.get(name, default)

    def h(name):
        used.add(name)
        return _hex(keys, name)

    status = "intact" if doc.get("ok") else "DAMAGED: " + "; ".join(doc.get("problems", []))
    out.append(f"STPROBE report {meta.get('stamp', '?')} from {meta.get('source', '?')} "
               f"(format {k('probe.format', '?')}, level {k('probe.level', '?')}, {status})")
    if doc.get("last_step") and not doc.get("ok"):
        out.append(f"  last step reached: {doc['last_step']}")
    k("probe.version"); k("probe.cmdline"); k("probe.build")

    if any(x.startswith("rom.") for x in keys):
        crc = h("rom.crc32")
        name = (roms or {}).get(crc) if crc is not None else None
        out.append("ROM")
        out.append(f"  TOS {_tos(h('rom.version'))} of {_bcd_date(h('rom.date'))}, {_conf(h('rom.conf'))}; "
                   f"at {k('rom.base', '?')}, {_kb(k('rom.size'))}")
        out.append(f"  crc32 {k('rom.crc32', '?')}" + (f" = {name} on this host" if name else " (no ROM image on this host matches)"))
        k("rom.fc0000"); k("rom.e00000"); k("rom.os_beg")
    if any(x.startswith("os.") for x in keys):
        out.append("Running OS")
        where = "in RAM" if k("os.in_ram") == "yes" else "in ROM"
        if "os.header_error" in keys:
            out.append(f"  OS header not readable at {k('os.header', '?')} ({k('os.header_error')}); GEMDOS {k('os.gemdos', '?')}")
        else:
            out.append(f"  version {_tos(h('os.version'))} of {_bcd_date(h('os.date'))}, {_conf(h('os.conf'))}; header {k('os.header', '?')} {where}; "
                       f"GEMDOS {k('os.gemdos', '?')}")
        k("os.end_os"); k("os.exec_os")
    if any(x.startswith("mem.") for x in keys):
        mc = h("mem.memctrl")
        banks = f"banks {BANK[mc >> 2 & 3]} + {BANK[mc & 3]}" if mc is not None else "banks ?"
        out.append("Memory")
        out.append(f"  {_kb(h('mem.phystop'))} ({banks}); TPA {k('mem.membot', '?')}..{k('mem.memtop', '?')}; "
                   f"screen {k('mem.physbase', '?')}")
        out.append(f"  free: largest block {_kb(k('mem.free_largest'))}, {_kb(k('mem.free_total'))} in {k('mem.free_blocks', '?')} block(s); "
                   f"probe loaded at {k('mem.basepage', '?')}")
        k("mem.logbase")
    if "cpu.type" in keys or any(x.startswith("speed.") for x in keys):
        out.append("CPU and speed")
        out.append(f"  {k('cpu.type', '?')}; {k('speed.cpu_loops', '?')} dbra loops/s; memory copy {k('speed.copy_kbps', '?')} KB/s; "
                   + (f"card read {k('speed.card_kbps')} KB/s" if "speed.card_kbps" in keys else "card read not measured"))
        k("speed.card_bytes")
        if "speed.hz_stalled" in keys:
            out.append(f"  200 Hz clock stopped (found at {k('speed.hz_stalled')}): the timed figures after it are missing")
    if any(x.startswith("video.") for x in keys):
        res = {"0": "low 320x200", "1": "medium 640x200", "2": "high 640x400"}.get(k("video.res"), k("video.res"))
        out.append("Video")
        out.append(f"  {res}, {k('video.monitor', '?')} monitor, {k('video.hz', '?')} Hz nominal, {k('video.vbl_per_s', '?')} VBL/s measured")
        pal = k("video.palette")
        if pal:
            out.append(f"  palette {pal}")
        if "video.ste_palette" in keys:
            out.append(f"  STE 4-bit palette: {k('video.ste_palette')}")
        if "video.screenshot" in keys:
            out.append(f"  screenshot: {k('video.screenshot')}")
        k("video.getrez"); k("video.sync")
    if any(x.startswith("hw.") for x in keys):
        out.append("Optional hardware (bus error tests)")
        names = {"hw.ste_sound": "STE DMA sound", "hw.blitter": "blitter", "hw.mega_rtc": "Mega ST clock (a plain ST may not bus-error here)",
                 "hw.ste_joypads": "STE joypad ports", "hw.mste_cache": "Mega STE cache", "hw.sfp004": "SFP004 FPU",
                 "hw.cart_port": "cartridge port"}
        found = [label for key, label in names.items() if k(key) == "yes"]
        absent = [label for key, label in names.items() if key in keys and keys[key] == "no"]
        out.append(f"  answers: {', '.join(found) or 'none'}; no answer: {', '.join(absent) or 'none'}")
        if "hw.cart_magic" in keys:
            out.append(f"  cartridge header {k('hw.cart_magic')}")
    if any(x.startswith("floppy.") for x in keys):
        out.append("Floppy")
        rc = k("floppy.a.read", "?")
        if rc == "0":
            out.append(f"  drive A: disk present: {k('floppy.a.sectors', '?')} sectors, {k('floppy.a.spt', '?')}/track, "
                       f"{k('floppy.a.sides', '?')} side(s), OEM '{k('floppy.a.oem')}', serial {k('floppy.a.serial', '?')}, "
                       f"boot sector {'EXECUTABLE (a boot program or a virus)' if k('floppy.a.exec') == 'yes' else 'not executable'}")
        else:
            out.append(f"  drive A: boot sector read returned {rc} (no disk, or unreadable)")
        for x in ("bps", "spc", "res", "fats", "dirs", "media", "spf", "checksum"):
            k(f"floppy.a.{x}")
    if any(x.startswith("midi.") for x in keys):
        out.append("MIDI in (passive listen)")
        out.append(f"  {k('midi.bytes', '?')} bytes in {k('midi.listen_ms', '?')} ms: active sensing {k('midi.active_sensing', '?')}, "
                   f"clock {k('midi.clock', '?')}, other {k('midi.other', '?')}" + (f"; first: {k('midi.first')}" if keys.get("midi.first") else ""))
        if "midi.pending" in keys:
            out.append(f"  {k('midi.pending')} waiting before the listen (not counted)"
                       + ("; buffer full, so the count is a lower bound" if k("midi.full") == "yes" else ""))
    if any(x.startswith("ports.") for x in keys):
        g = h("ports.gpip")
        out.append("Ports")
        if g is not None:
            out.append(f"  printer {'busy' if g & 1 else 'not busy'}, RS-232 DCD {'off' if g & 2 else 'on'}, CTS {'off' if g & 4 else 'on'}, "
                       f"RI {'off' if g & 64 else 'on'}; monitor detect bit {'colour' if g & 128 else 'mono'}")
        a = h("ports.psg_a")
        if a is not None:
            out.append(f"  PSG port A {k('ports.psg_a')}: RTS {'on' if not a & 8 else 'off'}, DTR {'on' if not a & 16 else 'off'}, "
                       f"drive A {'selected' if not a & 2 else 'deselected'}")
        out.append(f"  printer ready {k('ports.printer_ready', '?')}, serial ready {k('ports.aux_ready', '?')}; "
                   f"ACIA status keyboard {k('ports.kbd_acia', '?')} MIDI {k('ports.midi_acia', '?')}")
        mfp = [f"{x[10:]} {k(x)}" for x in sorted(keys) if x.startswith("ports.mfp_")]
        if mfp:
            out.append(f"  MFP {', '.join(mfp)}")
    if any(x.startswith("clock.") for x in keys):
        out.append("Clock")
        out.append(f"  GEMDOS {_dos_date(h('clock.date'))} {_dos_time(h('clock.time'))}; keyboard clock {k('clock.ikbd', '?')}")
    if any(x.startswith("drives.") for x in keys):
        out.append("Drives")
        out.append(f"  map {k('drives.map', '?')}, current {k('drives.current', '?')}")
        for x in sorted(keys):
            if re.fullmatch(r"drives\.[A-P](\.error)?", x):
                out.append(f"  {x[7:]}: {k(x)}")
    if any(x.startswith("sys.") for x in keys):
        out.append("System variables")
        out.append(f"  floppies {k('sys.nflops', '?')}, drvbits {k('sys.drvbits', '?')}, boot device {k('sys.bootdev', '?')}, "
                   f"conterm {k('sys.conterm', '?')}, seek rate {k('sys.seekrate', '?')}, shell {k('sys.shell_p', '?')}")
        cookies = [k(x) for x in sorted(keys, key=lambda s: (len(s), s)) if x.startswith("sys.cookie.")]
        out.append(f"  cookie jar: {', '.join(cookies) if cookies else 'none'} ({k('sys.cookies', '0')})")
        k("sys.hz_200"); k("sys.frclock"); k("sys.sshiftmd")
        if "sys.ssp_start" in keys:
            # TOS 1.00 answers $00004DB8 here, the top of its own boot stack (see crt0.S, OWN_SSTACK)
            out.append(f"  supervisor stack at start {k('sys.ssp_start')}, moved to its own at {k('sys.ssp_own', '?')}")
    if "crash.record" in keys:
        out.extend(_crash_lines(k, keys))
    hooks = [x for x in sorted(keys) if x.startswith("vec.") or x.startswith("vblq.")]
    if hooks:
        out.append("Vectors and hooks (address, where it points, XBRA names)")
        for x in hooks:
            out.append(f"  {x:<20} {k(x)}")
    rest = [x for x in sorted(keys) if x not in used]
    if rest:
        out.append("Other keys")
        out.extend(f"  {x} {keys[x]}" for x in rest)
    return out


# ---------------------------------------------------------------- commands

def _saved(path, doc):
    emit("probe_saved", path=path, ok=doc["ok"], problems=doc["problems"], last_step=doc["last_step"],
         keys=len(doc["keys"]), source=doc["meta"].get("source"), transport=doc["meta"].get("transport"))
    emit("probe_report", path=path, lines=summarize(doc, known_roms()))


def cmd_import(path, source, store=STORE, text=None, extra=None):
    if text is None:
        with open(path, encoding="latin-1") as f:
            text = f.read()
    rep = parse_report(text)
    meta = {"source": source, "file": path, "transport": "file", "damaged": not rep["ok"],
            "taken_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **(extra or {})}
    out = save(store, rep, meta)
    _saved(out, load(out))
    return 0 if rep["ok"] else 1


def cmd_pull(host, remote, source, store=STORE):
    import card as cardmod
    try:
        c = cardmod.open_card(host)
        data = c.get(remote)
    except cardmod.CardError as e:
        emit("error", where="pull", error=str(e))
        return 2 if e.code in ("no_manage_app", "unreachable") else 3
    return cmd_import(remote, source, store, text=data.decode("latin-1"), extra={"remote": remote, "via": c.mode})


def cmd_list(store=STORE):
    files = entries(store)
    for p in files:
        try:
            d = load(p)
        except (OSError, ValueError) as e:
            emit("probe_entry", path=p, error=str(e))
            continue
        keys = d.get("keys", {})
        emit("probe_entry", path=p, stamp=d["meta"].get("stamp"), source=d["meta"].get("source"), ok=d.get("ok"),
             keys=len(keys), rom=keys.get("rom.version"), os=keys.get("os.version"), phystop=keys.get("mem.phystop"))
    emit("probe_list", count=len(files), store=store)
    return 0


def cmd_show(ref, store=STORE):
    path = resolve(store, ref)
    emit("probe_report", path=path, lines=summarize(load(path), known_roms()))
    return 0


def cmd_diff(ref_a, ref_b, all_keys, store=STORE):
    pa, pb = resolve(store, ref_a or "-2"), resolve(store, ref_b or "latest")
    a, b = load(pa), load(pb)
    changes = diff_keys(a["keys"], b["keys"], all_keys=all_keys)
    lines = [f"{os.path.basename(pa)} -> {os.path.basename(pb)}: {len(changes)} difference(s)"
             + ("" if all_keys else " (volatile keys skipped, measured values within 5% ignored)")]
    for d in changes:
        if d["kind"] == "changed":
            lines.append(f"  {d['key']}: {d['old']} -> {d['new']}")
        elif d["kind"] == "added":
            lines.append(f"  + {d['key']} {d['new']}")
        else:
            lines.append(f"  - {d['key']} {d['old']}")
    for name, doc in (("first", a), ("second", b)):
        if not doc.get("ok"):
            lines.append(f"  note: the {name} report is damaged: {'; '.join(doc.get('problems', []))}")
    emit("probe_diff", a=pa, b=pb, changes=changes, lines=lines)
    return 0


def cart_status(c):
    """What the cartridge reports about itself, for the report's meta; failures are recorded, not raised."""
    out = {}
    for name, path in (("ping", "/ping"), ("health", "/system/health"), ("volume", "/gemdrive/volume"), ("debug", "/debug")):
        try:
            out[name] = c.req("GET", path)[1]
        except Exception as e:   # recorded in the report's meta; the probe result does not depend on it
            out[name] = {"error": str(e)}
    try:
        out["meminfo"] = c.meminfo()
    except Exception as e:
        out["meminfo"] = {"error": str(e)}
    return out


RESET_LOST = ("STPROBE restarted the ST as asked, but the ST did not come back within {wait:g} s: no idle runner "
              "that answers. Press U at the DevOps setup menu if it is waiting there; otherwise switch the ST's "
              "power off and on. The report is saved")


def cmd_run(host, level, midi, shot, drive, timeout, store=STORE, tool_local=TOOL_LOCAL, client=None, rom=False,
            back_wait=120):
    """Run STPROBE through the DevOps runner. Every run keeps a log in <store>/logs (see RunLog), named by a
    probe_log event before anything else happens; a worker error is caught, kept there with its traceback, and
    returns 7. rom: probe the running OS with no EmuTOS, no card file and a cold reset at the end (see _run)."""
    global _RUNLOG
    import sidecart
    logs = os.path.join(store, "logs")
    log = RunLog(os.path.join(logs, free_stamp(logs, ["-run.jsonl"]) + "-run.jsonl"))
    tool_sha = None
    if os.path.exists(tool_local):
        with open(tool_local, "rb") as f:
            tool_sha = hashlib.sha256(f.read()).hexdigest()
    log.write("start", host=host, level=level, midi=midi, screenshot=shot, drive=drive, timeout=timeout,
              rom=rom, back_wait=back_wait, tool=tool_local, tool_sha256=tool_sha, argv=sys.argv, python=sys.version.split()[0])
    _RUNLOG, sidecart.SINK = log, (lambda rec: log.write("event", event=rec))
    rc = None
    try:
        emit("probe_log", path=log.path)
        rc = _run(LoggedClient(client or sidecart.Client(host), log), log, host, level, midi, shot, drive, timeout,
                  store, tool_local, rom, back_wait)
        return rc
    except Exception as e:
        log.write("traceback", text=traceback.format_exc())
        emit("error", where="worker", error=f"{type(e).__name__}: {e}", log=log.path,
             hint="the run log holds the traceback and every call to the cartridge")
        rc = 7
        return rc
    finally:
        log.write("end", rc=rc)
        _RUNLOG, sidecart.SINK = None, None
        log.close()


def _run(c, log, host, level, midi, shot, drive, timeout, store, tool_local, rom=False, back_wait=120):
    """rom: what was seen on the real 1040ST (TOS 1.00, md-devops v1.1.0) on 2026-11-23 decides this mode. Under
    the ROM TOS runner STPROBE runs and its report arrives intact over the debug stream, but the GEMDOS call
    after a card-file write crashes (10 bombs), and with no file its return to DevOps crashes (9 bombs). So the
    ST gets O= (no file), no S=, and R=1: STPROBE resets the ST itself after its last trace marker, "reset".
    That marker, not an exit code, is the expected end; then the worker waits for the ST to answer again."""
    import sidecart
    from sidecart import ApiError
    drive = (drive or "C").upper()[:1]
    if rom and shot:
        emit("error", where="args", error="no screenshot with --rom: it is a file the ST writes to the card, and under "
             "the ROM TOS runner the call after a card-file write crashes; run without --rom for one")
        return 4
    try:
        before = c.runner()
    except ApiError as e:
        emit("error", where="runner", error=str(e), hint="DevOps must be running with its runner active")
        return 2 if e.code == "unreachable" else 3
    if not before.get("active"):
        emit("error", where="runner", error=sidecart.RUNNER_OFF)
        return 3
    if before.get("busy"):
        emit("error", where="runner", error="runner busy: another command is in flight on the Atari")
        return 3
    try:
        hook = c.adv()           # which interrupt DevOps's hook sits on (vbl or etv_timer): kept with the report
    except ApiError as e:
        hook = {"error": str(e)}
    try:
        tool = sidecart.ensure_tool(c, tool_local, TOOL_REMOTE)
    except FileNotFoundError as e:
        emit("error", where="tool", error=str(e))
        return 4
    def st_path(rel):
        return f"{drive}:" + rel.replace("/", "\\")

    if rom:
        cmdline = f"L={level} M={midi} K=0 D=1 O= B={st_path(tool)} R=1"
    else:
        if not sidecart.ensure_emutos(c):
            emit("error", where="emutos", error="the ST runs ROM TOS and EmuTOS could not be started (programs crash "
                 "under the TOS 1.00 runner); " + alive_text(hook_alive(c)), hook=hook)
            return 3
        # the previous run's files are copied to this host before they are removed; one that cannot be read
        # (other than not being there) stops the run with nothing removed
        prev_dir = os.path.join(store, "card-previous")
        names = [rel.rsplit("/", 1)[-1] for rel in (REPORT_REMOTE, SHOT_REMOTE)]
        stamp = free_stamp(prev_dir, ["-" + n for n in names])
        for rel in (REPORT_REMOTE, SHOT_REMOTE):
            try:
                old = c.get(rel)
            except ApiError as e:
                if e.status == 404:
                    continue
                emit("error", where="card", error=f"could not save the previous {rel} to this host before removing it: {e}")
                return 3
            os.makedirs(prev_dir, exist_ok=True)
            keep = os.path.join(prev_dir, f"{stamp}-{rel.rsplit('/', 1)[-1]}")
            with open(keep, "xb") as f:
                f.write(old)
                f.flush()
                os.fsync(f.fileno())
            emit("log", text=f"previous {rel} kept at {keep}")
            try:
                c.rm(rel)
            except ApiError as e:
                if e.status != 404:
                    # left on the card, it would be fetched after the run and taken for this run's file
                    emit("error", where="card", error=f"could not remove the old {rel} (kept at {keep}): {e}; "
                         "nothing was run, so an old file cannot pass for a new one")
                    return 3
        cmdline = f"L={level} M={midi} K=0 D=1 O={st_path(REPORT_REMOTE)} B={st_path(tool)}"
        if shot:
            cmdline += f" S={st_path(SHOT_REMOTE)}"
    tail = sidecart.DebugTail(c.host)
    tail.start()
    tail.opened.wait(10)
    if tail.error:
        emit("error", where="debug", error=f"debug stream: {tail.error}")
        return 2
    try:
        before, started = sidecart.launch(c, tool, cmdline)
    except ApiError as e:
        tail.stop()
        # a program that loaded and was never started is freed; one whose load failed is not there to free
        try:
            loaded = c.runner().get("last_command") == "PEXEC_LOAD"
        except ApiError:
            loaded = False
        if loaded:
            sidecart.finish(c)
        emit("error", where="load", error=f"the Atari refused to load or start {tool}: {e}", code=e.code)
        return 5
    lines = []

    def tick():
        for line in tail.take():
            lines.append(line)
            log.write("debug", line=line)
            m = LINE.match(line.rstrip("\r"))
            if m and m.group(1) == "step":
                emit("probe_step", step=m.group(2))

    def resetting():
        return rom and any(t.split(" ")[0] == "reset" for t in trace_lines(lines))

    r = sidecart.wait_exit(c, before, started, timeout, tick, stop=resetting)
    for _ in range(15):          # debug bytes trail the exit code by up to a few seconds
        time.sleep(0.2)
        tick()
    reset = None
    if resetting():
        # the ST is restarting: its memory is gone, so there is no basepage to free and no report file to fetch
        emit("log", text=f"STPROBE sent its report and is restarting the ST; waiting up to {back_wait:g} s for it")
        back = sidecart.wait_back(c, back_wait, tick)
        reset = {"back_s": back[0] if back else None, "meminfo": back[1] if back else None, "waited_s": back_wait}
        emit("probe_reset", back=bool(back), seconds=reset["back_s"], meminfo=reset["meminfo"])
    tail.stop()
    tick()
    file_text = None
    if reset is None:
        # free the basepage only after the program ended: after a timeout it may still run, and after a lost
        # program the ST may have restarted, so there is nothing safe to free
        if r is not None and not r.get("lost"):
            sidecart.finish(c)
        if not rom:
            try:
                file_text = c.get(REPORT_REMOTE).decode("latin-1")
            except ApiError as e:
                emit("log", text=f"report file {REPORT_REMOTE}: {e}")
    exit_code = r.get("last_exit_code") if r else None
    # a run that lost the ST: one question through the interrupt hook tells a hung foreground from a dead machine
    lost = reset["back_s"] is None if reset is not None else (r is None or bool(r.get("lost")))
    alive = hook_alive(c) if lost else None
    choice = choose_copy(file_text, "\n".join(lines))
    meta = {"source": "runner", "host": host, "drive": drive, "cmdline": cmdline, "transport": choice["transport"],
            "mode": "rom" if rom else "emutos", "reset": reset, "hook": hook, "alive": alive,
            "damaged": choice["damaged"], "exit_code": exit_code, "elapsed_s": round(time.time() - started, 1),
            "taken_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "cartridge": cart_status(c),
            "debug_lines": len(lines), "file_bytes": len(file_text) if file_text else 0, "log": log.path}
    stamp = free_stamp(store, ["-runner.json", "-runner.png"])
    if shot:
        try:
            png = degas_to_png(c.get(SHOT_REMOTE))
            os.makedirs(store, exist_ok=True)
            meta["screenshot"] = os.path.join(store, f"{stamp}-runner.png")
            with open(meta["screenshot"], "xb") as f:
                f.write(png)
        except (ApiError, ValueError) as e:
            meta["screenshot_error"] = str(e)
    trace = trace_lines(lines)
    meta["trace"] = trace
    path = save(store, choice["report"], meta, stamp=stamp)
    _saved(path, load(path))
    if trace:
        emit("probe_trace", lines=trace)
    if reset is not None:
        if reset["back_s"] is None:
            emit("error", where="reset", error=f"{RESET_LOST.format(wait=back_wait)}; {alive_text(alive)}")
            return 6
        return 1 if choice["damaged"] else 0
    if r is None:
        emit("error", where="exec", error=f"{exit_missing(timeout, trace)}; {alive_text(alive)}")
        return 6
    if r.get("lost"):
        emit("error", where="exec", error=f"{exit_lost(trace)}; {alive_text(alive)}")
        return 6
    if rom:
        # R=1 asked STPROBE to restart the ST; an exit code means it returned instead, so the run did not end as
        # asked (an STPROBE on the card that predates R=1 would do this)
        emit("error", where="reset", error=f"STPROBE returned (exit code {exit_code}) instead of restarting the ST "
             "as R=1 asks: is the card's /TOOLS/STPROBE.TOS current? The report is saved")
        return 5
    if exit_code != 0:
        return 5
    if shot and "screenshot" not in meta:
        emit("error", where="screenshot", error=f"the screenshot was asked for and is missing: "
             f"{meta.get('screenshot_error')}; the report is saved")
        return 1
    return 1 if choice["damaged"] else 0


def _opt(rest, name, default=None):
    if name in rest:
        i = rest.index(name)
        if i + 1 < len(rest):
            value = rest[i + 1]
            del rest[i:i + 2]
            return value
    return default


def main(argv):
    args = list(argv[1:])
    host = os.environ.get("SIDECART_HOST") or "sidecart.local"
    if len(args) >= 2 and args[0] == "--host":
        host, args = args[1], args[2:]
    if not args:
        print(__doc__)
        return 4
    verb, rest = args[0], args[1:]
    try:
        if verb == "run":
            level = int(_opt(rest, "--level", "2"))
            midi = int(_opt(rest, "--midi", "2"))
            drive = _opt(rest, "--drive", "C")
            timeout = float(_opt(rest, "--timeout", str(90 + midi)))
            if level not in (1, 2) or not 0 <= midi <= 60:
                emit("error", error="--level is 1 or 2, --midi 0 to 60 seconds")
                return 4
            back_wait = float(_opt(rest, "--back", "120"))
            return cmd_run(host, level, midi, "--screenshot" in rest, drive, timeout, rom="--rom" in rest,
                           back_wait=back_wait)
        if verb == "import" and rest:
            source = _opt(rest, "--source", "import")
            return cmd_import(os.path.abspath(rest[0]), source)
        if verb == "pull":
            source = _opt(rest, "--source", "studio")
            return cmd_pull(host, rest[0] if rest else STUDIO_REMOTE, source)
        if verb == "list":
            return cmd_list()
        if verb == "show":
            return cmd_show(rest[0] if rest else None)
        if verb == "diff":
            all_keys = "--all" in rest
            refs = [x for x in rest if x != "--all"]
            return cmd_diff(refs[0] if refs else None, refs[1] if len(refs) > 1 else None, all_keys)
    except FileNotFoundError as e:
        emit("error", error=str(e))
        return 4
    emit("error", error=f"unknown or incomplete command: {' '.join(args)}")
    return 4


if __name__ == "__main__":
    sys.exit(main(sys.argv))
