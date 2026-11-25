#!/usr/bin/env python3
"""studio.py: the Atari 1040ST's studio mode: the STUDIO boot menu and its boot disk.

Studio mode = the Drives Emulator app booting /FLOPPIES/STUDIO.ST (TOS 1.04 into RAM, then
STUDIO.PRG, a menu of the music programs) with the SD card's /devops folder as GEMDRIVE D:.
STUDIO.PRG reads its list from D:\\STUDIO.INF first, so the menu is edited by changing the
master list on this host and uploading it to the card while a manage app runs (DevOps or the
File and Download manager: both work, through card.py). Rebuilding the floppy image is only
needed when STUDIO.PRG or the files on the boot disk change.

Verbs (JSON Lines out, one {"ev": ...} per line):
  menu show [--card]          parse the master list: one 'menu' event. --card also fetches the card's
                              /STUDIO.INF and reports whether it matches (a manage app must be running)
  menu add 'Label=D:\\DIR\\PROG.PRG'   append an entry (9 at most; label up to 39 characters, path up to
                              63 with no spaces, a drive letter required; the same limits as STUDIO.PRG)
  menu set N 'Label=Path'     replace entry N;  menu rm N  removes it;  menu wait SECONDS  sets the countdown
  menu push                   upload the master list to /STUDIO.INF and fetch it back to confirm
  menu pull                   the reverse: the card's list replaces the master (a .bak copy is kept)
  build                       run mkstudio.sh, then upload STUDIO.ST (/FLOPPIES), STUDIO.PRG (/TOOLS) and
                              STUDIO.INF (/) as STUDIO.NEW beside each, each fetched back and compared; only
                              when all three are there do they replace the live files (delete, then rename)
  verify [--fix]              the music library against the card: hands over to library.py verify
Host: --host first, else $SIDECART_HOST, else sidecart.local.
Paths, under $ATARI_HOME (else ~/atari-st): build/studio/STUDIO.INF (master list), floppies/STUDIO.ST,
tools/STUDIO.PRG, build/mkstudio.sh (your own recipe for the boot disk; called with the image path).
Each has an override: RETRO_STUDIO_INF, RETRO_STUDIO_IMAGE, RETRO_STUDIO_PRG, RETRO_MKSTUDIO. Card paths are fixed: /STUDIO.INF, /FLOPPIES/STUDIO.ST, /TOOLS/STUDIO.PRG.
Exit: 0 ok; 1 verify found differences; 2 no manage app answering; 3 the card refused; 4 bad
arguments; 5 a build or verify run failed.

Gaps / not covered: the parser follows STUDIO.PRG's rules (studio.c parse) but was checked against
its C only by reading; nothing here restarts the ST (the card's new list is read at the next boot
or menu return); whether a menu entry's program starts on the real 1040ST is not known here. The card
has no way to replace three files at once: build keeps the live set whole through the uploads, but an
interruption during the final delete-and-rename steps (seconds) can still leave it mixed, with the new
copy of each file not yet in place left as STUDIO.NEW in its folder.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from card import CardError, DEFAULT_HOST, open_card  # noqa: E402  (same scripts folder)

ATARI_HOME = os.environ.get("ATARI_HOME") or os.path.expanduser("~/atari-st")
INF_LOCAL = os.environ.get("RETRO_STUDIO_INF") or os.path.join(ATARI_HOME, "build", "studio", "STUDIO.INF")
INF_REMOTE = "/STUDIO.INF"
IMAGE_LOCAL = os.environ.get("RETRO_STUDIO_IMAGE") or os.path.join(ATARI_HOME, "floppies", "STUDIO.ST")
IMAGE_REMOTE = "/FLOPPIES/STUDIO.ST"
PRG_LOCAL = os.environ.get("RETRO_STUDIO_PRG") or os.path.join(ATARI_HOME, "tools", "STUDIO.PRG")
PRG_REMOTE = "/TOOLS/STUDIO.PRG"
MKSTUDIO = os.environ.get("RETRO_MKSTUDIO") or os.path.join(ATARI_HOME, "build", "mkstudio.sh")
LIBRARY = os.path.join(HERE, "library.py")
MAX_ENTRIES = 9      # studio.c MAXE
MAX_LABEL = 39       # studio.c label[][40]
MAX_PATH = 63        # studio.c path[][64]


def emit(ev, **fields):
    fields["ev"] = ev
    fields["t"] = round(time.time(), 3)
    sys.stdout.write(json.dumps(fields) + "\n")
    sys.stdout.flush()


# ---- the list, parsed the way STUDIO.PRG parses it ----

def parse(text):
    """-> (wait, entries, lines): entries carry the index of their line so edits keep comments in place."""
    wait, entries = 10, []
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    for i, raw in enumerate(lines):
        ln = raw.lstrip(" \t")
        if not ln or ln.startswith("#") or "=" not in ln:
            continue
        key, val = ln.split("=", 1)
        if key == "wait":
            m = re.match(r"\d*", val)
            wait = int(m.group(0)) if m and m.group(0) else 0
            continue
        if len(entries) < MAX_ENTRIES:
            label = key.rstrip(" ")[:MAX_LABEL]
            path = val.replace(" ", "")[:MAX_PATH]
            if path:
                entries.append({"n": len(entries) + 1, "label": label, "path": path, "line": i})
    return wait, entries, lines


def load_text(path):
    with open(path, "rb") as f:
        return f.read().decode("latin-1")


def save_text(path, lines, eol):
    """Write the lines back with the file's own line ending (the master uses CRLF, as TOS likes it)."""
    data = eol.join(lines)
    if not data.endswith(eol):
        data += eol
    with open(path, "wb") as f:
        f.write(data.encode("latin-1"))


def check_entry(spec):
    """'Label=D:\\DIR\\PROG.PRG' -> (label, path) or raises ValueError with the reason."""
    if "=" not in spec:
        raise ValueError("an entry is 'Label=D:\\DIR\\PROG.PRG'")
    label, path = spec.split("=", 1)
    label = label.strip()
    path = path.replace(" ", "")
    if not label or label.startswith("#") or label == "wait":
        raise ValueError("the label must not be empty, start with '#' or be 'wait'")
    if len(label) > MAX_LABEL:
        raise ValueError(f"the label is longer than {MAX_LABEL} characters")
    if not re.match(r"^[A-Za-z]:\\", path):
        raise ValueError("the path must start with a drive letter, such as D:\\CUBLITE\\CB_LITE.PRG")
    if len(path) > MAX_PATH:
        raise ValueError(f"the path is longer than {MAX_PATH} characters")
    if path.upper().startswith("C:\\"):
        raise ValueError("C: is the floppy-boot trap: under the Drives Emulator the card is D: (A: is the boot disk)")
    return label, path


def menu_event(wait, entries, card_same=None, card_error=None, source="local"):
    emit("menu", file=INF_LOCAL, remote=INF_REMOTE, wait=wait, source=source,
         entries=[{"n": e["n"], "label": e["label"], "path": e["path"]} for e in entries],
         card_same=card_same, card_error=card_error)


def fetch_card(c):
    """The card's /STUDIO.INF bytes, or raises CardError."""
    return c.get(INF_REMOTE)


def cmd_menu_show(host, with_card):
    text = load_text(INF_LOCAL)
    wait, entries, _ = parse(text)
    same, err = None, None
    if with_card:
        try:
            same = fetch_card(open_card(host)) == text.encode("latin-1")
        except CardError as e:
            err = str(e)
    menu_event(wait, entries, same, err)
    return 0


def cmd_menu_edit(sub, args):
    text = load_text(INF_LOCAL)
    eol = "\r\n" if "\r\n" in text else "\n"
    wait, entries, lines = parse(text)
    if sub == "add":
        if not args:
            emit("error", error="menu add needs 'Label=D:\\DIR\\PROG.PRG'")
            return 4
        if len(entries) >= MAX_ENTRIES:
            emit("error", error=f"the menu already has {MAX_ENTRIES} entries (STUDIO.PRG shows no more); remove one first")
            return 4
        label, path = check_entry(" ".join(args))
        while lines and lines[-1] == "":
            lines.pop()
        lines.append(f"{label}={path}")
    elif sub in ("rm", "set"):
        if not args or not args[0].isdigit() or not 1 <= int(args[0]) <= len(entries):
            emit("error", error=f"menu {sub} needs an entry number from 1 to {len(entries)}")
            return 4
        e = entries[int(args[0]) - 1]
        if sub == "rm":
            del lines[e["line"]]
        else:
            label, path = check_entry(" ".join(args[1:]))
            lines[e["line"]] = f"{label}={path}"
    elif sub == "wait":
        if not args or not args[0].isdigit() or int(args[0]) > 3600:
            emit("error", error="menu wait needs a number of seconds (0 = no countdown, 3600 at most)")
            return 4
        idx = next((i for i, raw in enumerate(lines) if raw.lstrip(" \t").startswith("wait=")), None)
        if idx is None:
            lines.insert(0, f"wait={int(args[0])}")
        else:
            lines[idx] = f"wait={int(args[0])}"
    else:
        emit("error", error=f"unknown menu verb {sub!r}")
        return 4
    save_text(INF_LOCAL, lines, eol)
    wait, entries, _ = parse(load_text(INF_LOCAL))
    menu_event(wait, entries)
    return 0


def put_and_check(c, local, remote, final=None):
    """Upload local to remote (overwrite), fetch it back, compare. Emits one 'transfer' event.
    final: the live name a staged upload is for (the event then names both)."""
    with open(local, "rb") as f:
        data = f.read()
    c.put(remote, data, overwrite=True)
    back = c.get(remote)
    emit("transfer", direction="put", local=os.path.abspath(local), remote=final or remote, bytes=len(data), via=c.mode,
         verified=(back == data), **({"staged": remote} if final else {}))
    return back == data


def cmd_menu_push(c):
    text = load_text(INF_LOCAL)
    wait, entries, _ = parse(text)
    if not entries:
        emit("error", error=f"{INF_LOCAL} has no entries; not uploading an empty menu")
        return 4
    ok = put_and_check(c, INF_LOCAL, INF_REMOTE)
    menu_event(wait, entries, card_same=ok, source="pushed")
    return 0 if ok else 3


def cmd_menu_pull(c):
    data = fetch_card(c)
    bak = INF_LOCAL + ".bak"
    if os.path.islink(bak) or os.path.islink(INF_LOCAL):
        emit("error", error=f"{bak if os.path.islink(bak) else INF_LOCAL} is a symbolic link; not writing through it")
        return 4
    if os.path.exists(INF_LOCAL):
        shutil.copy2(INF_LOCAL, bak)
    with open(INF_LOCAL, "wb") as f:
        f.write(data)
    wait, entries, _ = parse(data.decode("latin-1"))
    emit("transfer", direction="get", local=INF_LOCAL, remote=INF_REMOTE, bytes=len(data), backup=INF_LOCAL + ".bak")
    menu_event(wait, entries, card_same=True, source="pulled")
    return 0


def cmd_build(c):
    if not os.path.exists(MKSTUDIO):
        emit("error", error=f"{MKSTUDIO} is missing")
        return 4
    emit("log", text=f"building {IMAGE_LOCAL} with {MKSTUDIO}")
    r = subprocess.run(["bash", MKSTUDIO, IMAGE_LOCAL], capture_output=True, text=True)
    for line in (r.stdout + r.stderr).splitlines():
        if line.strip():
            emit("log", text=line.rstrip())
    if r.returncode != 0:
        emit("error", error=f"mkstudio.sh exited {r.returncode}")
        return 5
    files = ((IMAGE_LOCAL, IMAGE_REMOTE), (PRG_LOCAL, PRG_REMOTE), (INF_LOCAL, INF_REMOTE))
    for local, _ in files:
        if not os.path.exists(local):
            emit("error", error=f"{local} is missing after the build")
            return 5
    # Stage all three beside the live files first, so a failed or interrupted upload leaves the live set whole.
    staged = []
    for local, remote in files:
        tmp = staged_name(remote)
        try:
            ok = put_and_check(c, local, tmp, final=remote)
        except CardError as e:
            emit("error", error=f"{tmp}: {e}; the live files are unchanged")
            ok = False
        staged.append((tmp, remote, os.path.getsize(local)))
        if not ok:
            drop_staged(c, staged)
            emit("build", image=IMAGE_LOCAL, remote=IMAGE_REMOTE, verified=False, live_changed=False)
            return 3
    all_ok = True
    for tmp, remote, size in staged:
        try:
            if c.stat(remote):
                c.rm(remote)
            c.mv(tmp, remote)
        except CardError as e:
            emit("error", error=f"{remote}: {e}; its new copy is {tmp} on the card, and the live set may be mixed")
            emit("build", image=IMAGE_LOCAL, remote=IMAGE_REMOTE, verified=False, live_changed=True)
            return 3
        st = c.stat(remote)
        placed = bool(st) and st["size"] == size
        emit("log", text=f"{remote}: {'replaced' if placed else 'NOT in place'} ({size} bytes)")
        all_ok = all_ok and placed
    wait, entries, _ = parse(load_text(INF_LOCAL))
    menu_event(wait, entries, card_same=all_ok, source="built")
    emit("build", image=IMAGE_LOCAL, remote=IMAGE_REMOTE, verified=all_ok, live_changed=True)
    return 0 if all_ok else 3


def staged_name(remote):
    """/FLOPPIES/STUDIO.ST -> /FLOPPIES/STUDIO.NEW: the upload's name until all three are on the card."""
    folder, name = remote.rsplit("/", 1)
    return f"{folder}/{name.rsplit('.', 1)[0]}.NEW"


def drop_staged(c, staged):
    for tmp, _, _ in staged:
        try:
            if c.stat(tmp):
                c.rm(tmp)
        except CardError as e:
            emit("log", text=f"{tmp} left on the card: {e}")


def cmd_verify(host, fix):
    """The library check lives in library.py; its 'log' and 'library' events pass straight through."""
    cmd = [sys.executable, "-I", LIBRARY, "--host", host, "verify"] + (["--fix"] if fix else [])
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    for line in p.stdout or []:
        if line.strip():
            sys.stdout.write(line if line.endswith("\n") else line + "\n")
            sys.stdout.flush()
    code = p.wait()
    return code if code in (0, 1, 2, 3, 4) else 5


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
    try:
        if verb == "menu":
            sub = rest[0] if rest else "show"
            if sub == "show":
                return cmd_menu_show(host, "--card" in rest)
            if sub == "push":
                return cmd_menu_push(open_card(host))
            if sub == "pull":
                return cmd_menu_pull(open_card(host))
            return cmd_menu_edit(sub, rest[1:])
        if verb == "build":
            return cmd_build(open_card(host))
        if verb == "verify":
            return cmd_verify(host, "--fix" in rest)
        print(__doc__)
        return 4
    except ValueError as e:
        emit("error", error=str(e))
        return 4
    except FileNotFoundError as e:
        emit("error", error=str(e))
        return 4
    except CardError as e:
        emit("error", error=str(e), status=e.status, code=e.code)
        return 2 if e.status == 0 else 3


if __name__ == "__main__":
    sys.exit(main(sys.argv))
