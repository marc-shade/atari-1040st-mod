#!/usr/bin/env python3
"""library.py: the Atari 1040ST music software library on this host and on the cartridge's card.

The library lives in $ATARI_LIBRARY/<CATEGORY>/<DIR8>/ (the original archives, SOURCE.txt
with the licence wording, and files/ = what goes to the card). On the card a title is
/SOFTWARE/<CATEGORY>/<DIR8>/** (D:\\SOFTWARE\\... on the ST), every name mapped to upper-case 8.3.
Cubase Lite keeps its older place: sequencers/cubase-lite/CUBLITE -> /CUBLITE.
titles.tsv (category, dir, title, program, licence, rig, screen, note) says what each title is,
whether it suits the rig (Roland D-20, Juno-60 through a MIDI adapter) and which monitor it needs;
manifest.tsv keeps the download URL and the page the licence wording was read on.

Verbs (JSON Lines out, one {"ev": ...} per line):
  status                      local only: one 'title' event per title, then a 'shelf' summary by category
  programs [CAT/]DIR          the programs of one title as D: paths, ready for a menu entry
  verify [--fix] [--cat C] [--title DIR]
                              compare the library with the card (name and size; a folder the device
                              cannot list is checked by downloading each file). --fix uploads what is
                              missing or differs. 'log' lines, then one 'library' summary.
  intake DIR8 CATEGORY [--from STAGING] [--strip] [--skip GLOB]... [--sub ARCHIVE=FOLDER]...
                              unpack a staged title (STAGING/DIR8/*.zip + SOURCE.txt) into the library.
                              --strip drops a single top folder of each archive; --sub sends one
                              archive's content into a subfolder; --skip leaves matching paths out.
Host: --host first, else $SIDECART_HOST, else sidecart.local. Library root: $ATARI_LIBRARY, else
$ATARI_HOME/software (ATARI_HOME defaults to ~/atari-st). Staging: $ATARI_STAGING, else staging/ beside it.
Exit: 0 ok / complete; 1 differences remain; 2 no manage app answering; 3 the device refused; 4 bad arguments;
5 no library folder on this host.

Gaps / not covered: "on the card" is proven by name and size, by bytes only for folders checked by
download and for files uploaded by --fix in File Manager mode (read back). Extras on the card are
reported, never deleted. Nothing here runs a title; whether a program starts on the 1040ST is not
this script's knowledge. intake trusts nothing in an archive: paths are rebuilt component by
component, and nothing from it is executed.
"""
import fnmatch
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import card as cardmod  # noqa: E402
from card import CardError, to83  # noqa: E402

ATARI_HOME = os.environ.get("ATARI_HOME") or os.path.expanduser("~/atari-st")
ROOT = (os.environ.get("ATARI_LIBRARY") or os.path.join(ATARI_HOME, "software")).rstrip("/") or "/"
STAGING = os.environ.get("ATARI_STAGING") or os.path.join(os.path.dirname(ROOT), "staging")
TITLES = os.path.join(ROOT, "titles.tsv")
CUBLITE = os.path.join(ROOT, "sequencers/cubase-lite/CUBLITE")
PROGRAM_EXT = (".prg", ".app", ".tos", ".ttp", ".acc", ".gtp")
ORDER = ["SEQ", "TRACKER", "CHIP", "SAMPLE", "NOTATE", "EDIT", "UTIL", "PLAY", "ALGO"]
CATEGORY_NAMES = {
    "SEQ": "sequencers", "TRACKER": "sample trackers", "CHIP": "YM2149 chip trackers and synths",
    "SAMPLE": "sample editors and drum machines", "NOTATE": "notation", "EDIT": "synth editors and librarians",
    "UTIL": "MIDI utilities", "PLAY": "MIDI file players", "ALGO": "algorithmic composition",
}
emit = cardmod.emit


def categories():
    found = [d for d in os.listdir(ROOT) if d.isupper() and os.path.isdir(os.path.join(ROOT, d))
             and any(os.path.isdir(os.path.join(ROOT, d, a, "files")) for a in os.listdir(os.path.join(ROOT, d)))]
    return sorted(found, key=lambda c: (ORDER.index(c) if c in ORDER else len(ORDER), c))


def read_titles():
    """{(category, dir): {title, program, licence, rig, screen, note}} from titles.tsv."""
    out = {}
    if not os.path.exists(TITLES):
        return out
    with open(TITLES, encoding="utf-8") as f:
        for line in f:
            if not line.strip() or line.startswith("#"):
                continue
            p = (line.rstrip("\n").split("\t") + [""] * 8)[:8]
            out[(p[0], p[1])] = {"title": p[2], "program": p[3], "licence": p[4], "rig": p[5], "screen": p[6], "note": p[7]}
    return out


def title_files(cat, app):
    files = os.path.join(ROOT, cat, app, "files")
    out = []
    for dp, dns, fns in os.walk(files):
        dns.sort()
        for fn in sorted(fns):
            out.append(os.path.join(dp, fn))
    return files, out


def d_path(remote):
    return "D:" + remote.replace("/", "\\")


def title_programs(cat, app):
    """D: paths of every program file of a title (AUTO folder programs and accessories last)."""
    files, paths = title_files(cat, app)
    progs = []
    for lp in paths:
        if lp.lower().endswith(PROGRAM_EXT):
            rel = os.path.relpath(lp, files)
            remote = f"/SOFTWARE/{cat}/{app}" + "".join("/" + to83(x) for x in rel.split(os.sep))
            progs.append((("/AUTO/" in remote.upper() or remote.upper().endswith(".ACC")), remote.count("/"), remote))
    return [d_path(r) for _, _, r in sorted(progs)]


def expected(only_cat=None, only_title=None):
    """{remote path: (local path, size)} for the library (or one category / one title of it)."""
    exp = {}
    for cat in categories():
        if only_cat and cat != only_cat:
            continue
        for app in sorted(os.listdir(os.path.join(ROOT, cat))):
            if only_title and app != only_title:
                continue
            if not os.path.isdir(os.path.join(ROOT, cat, app, "files")):
                continue
            tree = cardmod.local_tree(os.path.join(ROOT, cat, app, "files"), f"/SOFTWARE/{cat}/{app}")
            for rp, lp in tree.items():
                exp[rp] = (lp, os.path.getsize(lp))
    if not only_cat and not only_title and os.path.isdir(CUBLITE):
        for rp, lp in cardmod.local_tree(CUBLITE, "/CUBLITE").items():
            exp[rp] = (lp, os.path.getsize(lp))
    return exp


# ---------------------------------------------------------------- status

def cmd_status():
    meta = read_titles()
    shelf = {}
    total_files = total_bytes = 0
    for cat in categories():
        for app in sorted(os.listdir(os.path.join(ROOT, cat))):
            files, paths = title_files(cat, app)
            if not os.path.isdir(files):
                continue
            size = sum(os.path.getsize(p) for p in paths)
            m = meta.get((cat, app), {})
            progs = title_programs(cat, app)
            emit("title", category=cat, dir=app, title=m.get("title") or app, licence=m.get("licence") or "",
                 rig=m.get("rig") or "", screen=m.get("screen") or "", note=m.get("note") or "",
                 program=(f"D:\\SOFTWARE\\{cat}\\{app}\\{m['program']}" if m.get("program") else (progs[0] if len(progs) == 1 else "")),
                 programs=len(progs), files=len(paths), bytes=size)
            s = shelf.setdefault(cat, {"category": cat, "name": CATEGORY_NAMES.get(cat, cat.lower()), "titles": 0, "files": 0,
                                       "bytes": 0, "rig": 0, "other": 0, "mono": 0})
            s["titles"] += 1
            s["files"] += len(paths)
            s["bytes"] += size
            s["other" if m.get("rig") == "other" else "rig"] += 1
            if m.get("screen") == "mono":
                s["mono"] += 1
            total_files += len(paths)
            total_bytes += size
    held = [{"category": c, "dir": d, **m} for (c, d), m in meta.items() if c == "HELD"]
    cub = sum(len(fns) for _, _, fns in os.walk(CUBLITE)) if os.path.isdir(CUBLITE) else 0
    emit("shelf", root=ROOT, categories=[shelf[c] for c in categories() if c in shelf], titles=sum(s["titles"] for s in shelf.values()),
         files=total_files + cub, bytes=total_bytes, cubase_lite_files=cub, held=held)
    return 0


def find_title(spec):
    spec = spec.strip("/").upper()
    if "/" in spec:
        cat, app = spec.split("/", 1)
        return (cat, app) if os.path.isdir(os.path.join(ROOT, cat, app, "files")) else None
    for cat in categories():
        if os.path.isdir(os.path.join(ROOT, cat, spec, "files")):
            return cat, spec
    return None


def cmd_programs(spec):
    found = find_title(spec)
    if not found:
        emit("error", error=f"{spec!r} is not a title of the library (try CAT/DIR or DIR)")
        return 4
    cat, app = found
    m = read_titles().get((cat, app), {})
    emit("programs", category=cat, dir=app, title=m.get("title") or app, programs=title_programs(cat, app),
         main=(f"D:\\SOFTWARE\\{cat}\\{app}\\{m['program']}" if m.get("program") else ""))
    return 0


# ---------------------------------------------------------------- verify

def cmd_verify(host, fix, only_cat, only_title, report):
    exp = expected(only_cat, only_title)
    titles = len({tuple(p.split("/")[2:4]) for p in exp if p.startswith("/SOFTWARE/")}) + (1 if any(p.startswith("/CUBLITE/") for p in exp) else 0)
    lines = []

    def say(text):
        lines.append(text)
        emit("log", text=text)

    say(f"library: {len(exp)} files in {titles} titles, {sum(s for _, s in exp.values())} bytes")
    try:
        c = cardmod.open_card(host)
    except CardError as e:
        say(f"card: {e.message}")
        emit("library", host=host, fix=fix, exit=2, complete=False, files=len(exp), titles=titles, report=None)
        return 2
    say(f"card: through {c.mode} {c.version or ''}".rstrip())
    tops = ["/SOFTWARE", "/CUBLITE"]
    if only_title or only_cat:
        tops = sorted({"/".join(p.split("/")[:4 if only_title else 3]) for p in exp}) or tops
    have, unlistable = {}, {}
    for top in tops:
        if c.stat(top) or top.count("/") == 1 and any(e["name"] == top[1:] for e in c.ls("/")):
            f, _, u = cardmod.walk(c, top)
            have.update(f)
            unlistable.update(u)
    say(f"card: {len(have)} files listed")
    say(f"folders the device would not list: {len(unlistable)}")

    def hidden(p):
        return any(p.startswith(u + "/") for u in unlistable)

    def compare():
        missing, wrong, by_download = [], [], 0
        for p in sorted(exp):
            lp, size = exp[p]
            if p in have:
                if have[p] != size:
                    wrong.append(p)
            elif hidden(p):
                try:
                    with open(lp, "rb") as fh:
                        same = c.get(p) == fh.read()
                except CardError:
                    same = None
                if same is None:
                    missing.append(p)
                elif not same:
                    wrong.append(p)
                else:
                    by_download += 1
            else:
                missing.append(p)
        return missing, wrong, by_download

    missing, wrong, by_download = compare()
    extra = sorted(p for p in have if p not in exp) if not (only_cat or only_title) else []
    say(f"verified by download: {by_download}")
    say(f"missing on card: {len(missing)}")
    say(f"size or content mismatch: {len(wrong)}")
    say(f"extra on card (left alone): {len(extra)}")
    for p in missing[:40]:
        say(f"  missing {p}")
    for p in wrong[:40]:
        say(f"  differs {p}")
    fixed_ok = fixed_failed = None
    if fix and (missing or wrong):
        fixed_ok = fixed_failed = 0
        made = set()
        todo = missing + wrong
        for i, p in enumerate(todo):
            lp, size = exp[p]
            try:
                with open(lp, "rb") as fh:
                    data = fh.read()
                c.mkdirs(p.rsplit("/", 1)[0], made)
                err = None
                for attempt in range(3):
                    try:
                        c.put(p, data, overwrite=True)
                        err = None
                        break
                    except CardError as e:
                        err = e
                        time.sleep(2)
                if err:
                    raise err
                if c.mode == "files" and c.get(p) != data:
                    raise CardError(0, "readback", "read back differs")
                have[p] = size
                fixed_ok += 1
            except (CardError, OSError) as e:
                fixed_failed += 1
                say(f"FAILED {p}: {str(e)[-120:]}")
            if (i + 1) % 25 == 0 or i + 1 == len(todo):
                emit("log", text=f"uploading: {i + 1} of {len(todo)} ({fixed_failed} failed)")
        say(f"fix: {fixed_ok} uploaded, {fixed_failed} failed")
        missing, wrong, more = compare()
        by_download += more
        say(f"after fix: missing {len(missing)}, mismatched {len(wrong)}")
    complete = not missing and not wrong
    code = 0 if complete else 1
    if report:
        try:
            with open(report, "w", encoding="utf-8") as f:
                f.write("\n".join(lines) + "\n" + "".join(f"extra {p}\n" for p in extra))
        except OSError as e:
            say(f"report not written: {e}")
            report = None
    emit("library", host=host, fix=fix, exit=code, complete=complete, report=report, mode=c.mode, files=len(exp), titles=titles,
         listed=len(have), unlistable=len(unlistable), by_download=by_download, missing=len(missing), mismatched=len(wrong),
         extra=len(extra), fixed_ok=fixed_ok, fixed_failed=fixed_failed, scope=only_title or only_cat or "all")
    return code


# ---------------------------------------------------------------- intake

def safe_parts(name):
    parts = [x for x in name.replace("\\", "/").split("/") if x not in ("", ".")]
    if any(x == ".." for x in parts) or not parts:
        return None
    return parts


def unpack(archive, dest, strip, skips):
    """Unpack a zip into dest without trusting its paths. -> (written, skipped)."""
    members = {}
    try:
        with zipfile.ZipFile(archive) as z:
            infos = [i for i in z.infolist() if not i.is_dir()]
            for i in infos:
                members[i.filename] = z.read(i)
    except (zipfile.BadZipFile, NotImplementedError, OSError) as e:
        # an archive Python refuses (overlapped entries, an odd method): let 7z unpack it into a scratch folder
        scratch = dest + ".7z-scratch"
        shutil.rmtree(scratch, ignore_errors=True)
        os.makedirs(scratch)
        r = subprocess.run(["7z", "x", "-y", f"-o{scratch}", archive], capture_output=True, text=True)
        if r.returncode not in (0, 1):
            shutil.rmtree(scratch, ignore_errors=True)
            raise ValueError(f"{archive}: zipfile said {e}; 7z exited {r.returncode}")
        members = {}
        for dp, _, fns in os.walk(scratch):
            for fn in fns:
                lp = os.path.join(dp, fn)
                if os.path.islink(lp):
                    continue
                with open(lp, "rb") as f:
                    members[os.path.relpath(lp, scratch)] = f.read()
        shutil.rmtree(scratch, ignore_errors=True)
    names = [safe_parts(n) for n in members]
    tops = {p[0] for p in names if p}
    drop = 1 if strip and len(tops) == 1 and all(p is None or len(p) > 1 for p in names) else 0
    written = skipped = 0
    for name, data in members.items():
        parts = safe_parts(name)
        if not parts:
            skipped += 1
            continue
        rel = "/".join(parts[drop:])
        if not rel or any(fnmatch.fnmatch(rel.upper(), s.upper()) for s in skips):
            skipped += 1
            continue
        out = os.path.join(dest, *parts[drop:])
        os.makedirs(os.path.dirname(out), exist_ok=True)
        with open(out, "wb") as f:
            f.write(data)
        written += 1
    return written, skipped


def cmd_intake(dir8, cat, staging, strip, skips, subs):
    dir8, cat = dir8.upper(), cat.upper()
    if to83(dir8) != dir8 or "." in dir8 or not cat.isalnum():
        emit("error", error="DIR8 must be an 8.3 stem and CATEGORY letters and digits")
        return 4
    src = os.path.join(staging, dir8)
    if not os.path.isdir(src):
        emit("error", error=f"{src} is not a staged title")
        return 4
    home = os.path.join(ROOT, cat, dir8)
    files = os.path.join(home, "files")
    if os.path.exists(files):
        emit("error", error=f"{files} exists already; remove it first if the title is to be unpacked again")
        return 4
    os.makedirs(files)
    total = 0
    for name in sorted(os.listdir(src)):
        lp = os.path.join(src, name)
        if not os.path.isfile(lp):
            continue
        shutil.copy2(lp, os.path.join(home, name))
        if name.lower().endswith(".zip"):
            sub = subs.get(name) or subs.get(name.lower())
            dest = os.path.join(files, sub) if sub else files
            os.makedirs(dest, exist_ok=True)
            w, s = unpack(lp, dest, strip, skips)
            total += w
            emit("log", text=f"{name}: {w} files unpacked{f' into {sub}' if sub else ''}, {s} left out")
        elif name != "SOURCE.txt":
            shutil.copy2(lp, os.path.join(files, name))
            total += 1
    tree = cardmod.local_tree(files, f"/SOFTWARE/{cat}/{dir8}")  # raises on an 8.3 clash
    longest = max((len(p) for p in tree), default=0)
    emit("intake", category=cat, dir=dir8, files=total, mapped=len(tree), longest_path=longest, home=home,
         programs=title_programs(cat, dir8))
    return 0


# ---------------------------------------------------------------- main

def take(rest, name, many=False):
    vals = []
    while name in rest:
        i = rest.index(name)
        if i + 1 >= len(rest):
            raise ValueError(f"{name} needs a value")
        vals.append(rest[i + 1])
        del rest[i:i + 2]
    return vals if many else (vals[-1] if vals else None)


def main(argv):
    args = list(argv[1:])
    host = cardmod.DEFAULT_HOST
    if len(args) >= 2 and args[0] == "--host":
        host = args[1]
        args = args[2:]
    if not args:
        print(__doc__)
        return 4
    verb, rest = args[0], args[1:]
    if verb != "intake" and not os.path.isdir(ROOT):
        emit("error", error=f"no library at {ROOT}: set ATARI_LIBRARY (or ATARI_HOME) to a folder laid out as "
                            "CATEGORY/DIR8/files with a titles.tsv; 'intake' fills one")
        return 5
    try:
        if verb in ("status", "titles"):
            return cmd_status()
        if verb == "programs" and rest:
            return cmd_programs(rest[0])
        if verb == "verify":
            fix = "--fix" in rest
            rest = [x for x in rest if x != "--fix"]
            cat, title, report = take(rest, "--cat"), take(rest, "--title"), take(rest, "--report")
            if title:
                found = find_title(title)
                if not found:
                    emit("error", error=f"{title!r} is not a title of the library")
                    return 4
                cat, title = found
            if report is None and not (cat or title):
                report = os.path.join(ROOT, time.strftime("verify-%Y%m%d-%H%M.txt", time.gmtime()))
            return cmd_verify(host, fix, cat.upper() if cat else None, title, report)
        if verb == "intake" and len(rest) >= 2:
            staging = take(rest, "--from") or STAGING
            skips = take(rest, "--skip", many=True)
            subs = dict(x.split("=", 1) for x in take(rest, "--sub", many=True))
            strip = "--strip" in rest
            rest = [x for x in rest if x != "--strip"]
            return cmd_intake(rest[0], rest[1], staging, strip, skips, subs)
        print(__doc__)
        return 4
    except ValueError as e:
        emit("error", error=str(e))
        return 4
    except CardError as e:
        emit("error", error=str(e), status=e.status, code=e.code)
        return 2 if e.code in ("no_manage_app", "unreachable") else 3


if __name__ == "__main__":
    sys.exit(main(sys.argv))
