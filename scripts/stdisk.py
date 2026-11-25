#!/usr/bin/env python3
"""stdisk.py: Atari ST floppy images on this host (raw .ST and compressed .MSA).

    stdisk.py info IMAGE                    geometry, boot sector, free space, sha256
    stdisk.py ls IMAGE                      directory listing of the whole disk (mtools)
    stdisk.py new OUT.ST [--kind 720|360|800|400|820|410] [--label NAME]
                                            a blank Atari FAT12 disk (never overwrites OUT)
    stdisk.py add IMAGE FILE... [--to /DIR] [--yes]
                                            copy host files onto the image (8.3 names); a name already on the
                                            image is replaced only with --yes, and the old image is kept as
                                            IMAGE.<time>.bak beside it
    stdisk.py extract IMAGE --out DIR       copy every file off the image into DIR (must be new or empty)
    stdisk.py rm IMAGE /PATH --yes          delete one file on the image (no backup; refused without --yes)
    stdisk.py mkdir IMAGE /DIR              make a folder on the image
    stdisk.py msa2st IN.MSA OUT.ST          decode MSA to raw
    stdisk.py st2msa IN.ST OUT.MSA          encode raw to MSA (run-length compressed)
    stdisk.py compare A B                   byte compare; names the first differing track
    stdisk.py shelf [DIR]                   the images in a folder (default $ATARI_HOME/floppies), newest first

Output is JSON Lines, one {"ev": ...} per line, like the other workers.
Exit codes: 0 ok, 1 the images differ (compare), 2 cannot read, 4 bad arguments (or a change that needs
--yes), 5 mtools failed.

add, rm and mkdir work on a copy of the image beside it and put the copy in place only when every step
worked, so a verb that fails part way leaves the image as it was.

A raw .ST image is nothing but sectors: track 0 side 0, track 0 side 1, track 1
side 0 ... The geometry comes from the boot sector's BPB when it is consistent
with the file size, else from the size alone (the same rule STWRITE.TOS uses).
MSA (Magic Shadow Archiver) is the same data, one optionally run-length packed
block per track, behind a 10-byte header; the codec here is written from the
published format description.

Gaps / not covered: add / rm / mkdir / ls / extract go through mtools, which only
handles FAT disks (no copy-protected or non-FAT game disks); images in .STX
(Pasti) and .IPF are not handled at all; `new` writes the Atari FAT12 layout the
ST's desktop formatter writes (2 sectors per cluster, 112 root entries), not a
PC layout.
"""
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
BPS = 512
KINDS = {  # --kind -> (cylinders, sides, sectors per track)
    "720": (80, 2, 9), "360": (80, 1, 9), "800": (80, 2, 10), "400": (80, 1, 10), "820": (82, 2, 10), "410": (82, 1, 10),
}
NAME83 = re.compile(r"^[A-Z0-9!#$%&'()\-@^_`{}~]{1,8}(\.[A-Z0-9!#$%&'()\-@^_`{}~]{1,3})?$")


def emit(ev, **fields):
    fields["ev"] = ev
    fields["t"] = round(time.time(), 3)
    sys.stdout.write(json.dumps(fields) + "\n")
    sys.stdout.flush()


# ---------------------------------------------------------------- geometry

def geometry(data):
    """(cylinders, sides, spt, source) of a raw image, or None. Mirrors STWRITE.TOS."""
    size = len(data)
    if size >= BPS:
        bps, nsects, spt, sides = (struct.unpack_from("<H", data, o)[0] for o in (11, 19, 24, 26))
        if bps == BPS and sides in (1, 2) and 8 <= spt <= 18 and nsects >= 320:
            per = spt * sides
            cyls = nsects // per
            if cyls * per == nsects and 30 <= cyls <= 84 and nsects * BPS == size:
                return cyls, sides, spt, "bpb"
    for sides in (2, 1):
        for cyls in (80, 81, 82, 83):
            for spt in (9, 10, 11):
                if cyls * sides * spt * BPS == size:
                    return cyls, sides, spt, "size"
    return None


def density(spt):
    return "DD" if spt <= 11 else "HD"


# ---------------------------------------------------------------- MSA

def msa_decode(blob):
    if len(blob) < 10 or blob[:2] != b"\x0e\x0f":
        raise ValueError("not an MSA file (no 0E 0F signature)")
    spt, sides, first, last = struct.unpack_from(">HHHH", blob, 2)
    sides += 1
    if not (1 <= spt <= 36 and sides in (1, 2) and first <= last <= 85):
        raise ValueError(f"MSA header out of range: spt {spt}, sides {sides}, tracks {first}..{last}")
    track_len = spt * BPS
    out = bytearray()
    pos = 10
    for _ in range((last - first + 1) * sides):
        if pos + 2 > len(blob):
            raise ValueError("MSA file ends inside a track header")
        n = struct.unpack_from(">H", blob, pos)[0]
        pos += 2
        chunk = blob[pos:pos + n]
        if len(chunk) != n:
            raise ValueError("MSA file ends inside a track")
        pos += n
        if n == track_len:
            out += chunk
            continue
        track = bytearray()
        i = 0
        while i < n:
            b = chunk[i]
            if b == 0xE5:
                if i + 4 > n:
                    raise ValueError("MSA run cut short")
                track += bytes([chunk[i + 1]]) * struct.unpack_from(">H", chunk, i + 2)[0]
                i += 4
            else:
                track.append(b)
                i += 1
        if len(track) != track_len:
            raise ValueError(f"MSA track unpacks to {len(track)} bytes, expected {track_len}")
        out += track
    return bytes(out), {"spt": spt, "sides": sides, "first_track": first, "last_track": last}


def msa_encode(data):
    g = geometry(data)
    if not g:
        raise ValueError("cannot tell the geometry of the raw image, so it cannot become an MSA")
    cyls, sides, spt, _ = g
    track_len = spt * BPS
    out = bytearray(b"\x0e\x0f" + struct.pack(">HHHH", spt, sides - 1, 0, cyls - 1))
    for t in range(cyls * sides):
        track = data[t * track_len:(t + 1) * track_len]
        packed = bytearray()
        i = 0
        while i < track_len:
            b = track[i]
            j = i
            while j < track_len and track[j] == b and j - i < 0xFFFF:
                j += 1
            run = j - i
            if run >= 4 or b == 0xE5:
                packed += bytes([0xE5, b]) + struct.pack(">H", run)
            else:
                packed += bytes([b]) * run
            i = j
        if len(packed) < track_len:
            out += struct.pack(">H", len(packed)) + packed
        else:
            out += struct.pack(">H", track_len) + track
    return bytes(out)


def load_raw(path):
    """Raw sector data of IMAGE whatever its container, plus the container name."""
    with open(path, "rb") as f:
        blob = f.read()
    if blob[:2] == b"\x0e\x0f" and path.lower().endswith(".msa"):
        return msa_decode(blob)[0], "msa"
    return blob, "st"


# ---------------------------------------------------------------- mtools

def mtools(args, timeout=120):
    env = dict(os.environ, MTOOLS_SKIP_CHECK="1", MTOOLS_NO_VFAT="1")
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout, env=env)
    except FileNotFoundError:
        return 127, "", "mtools is not installed (dnf install mtools)"
    except subprocess.TimeoutExpired:
        return 124, "", "mtools timed out"
    return r.returncode, r.stdout, r.stderr.strip()


def need_raw(path):
    if path.lower().endswith(".msa"):
        raise ValueError("this verb needs a raw .ST image: convert with msa2st first")
    if not os.path.isfile(path):
        raise FileNotFoundError(path)


def to83(name):
    stem, dot, ext = name.upper().rpartition(".")
    if not dot:
        stem, ext = ext, ""
    clean = lambda s: re.sub(r"[^A-Z0-9!#$%&'()\-@^_`{}~]", "_", s)  # noqa: E731
    out = clean(stem)[:8] + ("." + clean(ext)[:3] if ext else "")
    if not NAME83.match(out):
        raise ValueError(f"{name!r} has no FAT 8.3 form")
    return out


def img_path(p):
    parts = [x for x in (p or "/").replace("\\", "/").split("/") if x not in ("", ".")]
    if any(x == ".." for x in parts):
        raise ValueError("no .. in image paths")
    return "::/" + "/".join(to83(x) for x in parts)


def free_bytes(path):
    rc, out, _ = mtools(["mdir", "-i", path, "::/"])
    m = re.search(r"([\d ]+) bytes free", out) if rc == 0 else None
    return int(m.group(1).replace(" ", "")) if m else None


# ---------------------------------------------------------------- verbs

def cmd_info(path):
    data, container = load_raw(path)
    g = geometry(data)
    sys.path.insert(0, HERE)
    from floppylab import sniff_image  # noqa: E402  (same scripts folder)
    sniff = sniff_image(bytearray(data), BPS) if len(data) >= BPS else {"kind": "unknown", "detail": "shorter than one sector"}
    info = {"path": path, "container": container, "file_bytes": os.path.getsize(path), "raw_bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(), "sniff": sniff}
    if g:
        cyls, sides, spt, src = g
        info["geometry"] = {"cylinders": cyls, "heads": sides, "spt": spt, "bps": BPS, "src": src}
        info["density"] = density(spt)
        info["fits_1040st_drive"] = spt <= 11
    else:
        info["geometry"] = None
    if container == "st" and sniff.get("kind", "").startswith("fat12"):
        info["free_bytes"] = free_bytes(path)
        rc, out, _ = mtools(["mlabel", "-i", path, "-s", "::"])
        m = re.search(r"Volume label is (.+?)\s*$", out, re.M) if rc == 0 else None
        info["label"] = m.group(1).strip() if m else None
    emit("disk", **info)
    return 0


def cmd_ls(path):
    need_raw(path)
    rc, out, err = mtools(["mdir", "-i", path, "-/", "-a", "::/"])
    if rc != 0:
        emit("error", error=f"mdir: {err or out.strip()}")
        return 5
    emit("disk_listing", path=path, lines=out.splitlines()[:600], free_bytes=free_bytes(path))
    return 0


def cmd_new(out, kind, label):
    if kind not in KINDS:
        emit("error", error=f"--kind must be one of {', '.join(KINDS)}")
        return 4
    if os.path.exists(out):
        emit("error", error=f"{out} exists; this verb never overwrites an image")
        return 4
    sys.path.insert(0, os.path.join(HERE, "..", "atari"))
    from mkdisk import build  # noqa: E402  (the same builder the Hatari tests use)
    cyls, sides, spt = KINDS[kind]
    data = build(cyls, sides, spt, False)
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "xb") as f:
        f.write(data)
    if label:
        lab = re.sub(r"[^A-Z0-9_]", "", label.upper())[:11]
        rc, o, err = mtools(["mlabel", "-i", out, "::" + lab])
        if rc != 0:
            emit("log", text=f"label not set: {err or o.strip()}")
    emit("disk_new", path=out, bytes=len(data), cylinders=cyls, heads=sides, spt=spt, label=label or None,
         free_bytes=free_bytes(out))
    return 0


def on_copy(path, change, backup=False):
    """Run change(copy) on a copy of the image beside it; put the copy in place only when it returns 0.
    With backup, the image as it was stays at IMAGE.<time>.bak (a hard link, or a copy where links fail).
    -> (code, backup path or None)."""
    folder, name = os.path.split(os.path.abspath(path))
    tmp = os.path.join(folder, f".{name}.{os.getpid()}.tmp")
    shutil.copy2(path, tmp)
    try:
        code = change(tmp)
        if code != 0:
            return code, None
        bak = None
        if backup:
            stamp = time.strftime("%Y%m%d-%H%M%S")
            for n in range(100):
                bak = f"{path}.{stamp}{'' if n == 0 else f'-{n}'}.bak"
                if not os.path.lexists(bak):
                    break
            else:
                raise OSError(f"no free backup name for {path}")
            try:
                os.link(path, bak)
            except OSError:
                with open(path, "rb") as src, open(bak, "xb") as dst:
                    shutil.copyfileobj(src, dst)
        os.replace(tmp, path)
        return 0, bak
    finally:
        if os.path.lexists(tmp):
            os.unlink(tmp)


def listing(path, folder):
    """{upper-case name: is_dir} of one folder of the image, or None when mdir cannot read it."""
    rc, out, _ = mtools(["mdir", "-b", "-i", path, folder])
    if rc != 0:
        return None
    found = {}
    for line in out.splitlines():
        line = line.strip()
        if line.startswith("::/"):
            found[line.rstrip("/").rsplit("/", 1)[-1].upper()] = line.endswith("/")
    return found


def cmd_add(path, files, to, yes):
    need_raw(path)
    dest = img_path(to)
    plan = {}
    for f in files:
        if not os.path.isfile(f):
            emit("error", error=f"{f}: not a file")
            return 4
        name = to83(os.path.basename(f))
        if name in plan:
            emit("error", error=f"{plan[name]} and {f} both become {name} on the image; add them one at a time or rename one")
            return 4
        plan[name] = f
    there = listing(path, dest)
    if there is None:
        emit("error", error=f"{dest[2:]} is not a folder on the image (mkdir it first)")
        return 4
    folders = [n for n in plan if there.get(n) is True]
    if folders:
        emit("error", error=f"{', '.join(folders)}: a folder of that name is already on the image")
        return 4
    clash = [n for n in plan if n in there]
    if clash and not yes:
        emit("error", error=f"{', '.join(clash)} already on the image in {dest[2:]}: repeat with --yes to replace "
                            f"(the old image is kept as a .bak beside it)", exists=clash)
        return 4
    added = []

    def copy_all(img):
        for name, f in plan.items():
            target = dest.rstrip("/") + "/" + name
            rc, out, err = mtools(["mcopy", "-o", "-i", img, f, target])
            if rc != 0:
                emit("error", error=f"mcopy {name}: {err or out.strip()}; the image is unchanged", added=[])
                return 5
            added.append({"name": target[2:], "bytes": os.path.getsize(f), "replaced": name in there})
        return 0

    code, bak = on_copy(path, copy_all, backup=bool(clash))
    if code != 0:
        return code
    emit("disk_added", path=path, added=added, backup=bak, free_bytes=free_bytes(path))
    return 0


def cmd_extract(path, out):
    need_raw(path)
    if os.path.exists(out) and os.listdir(out):
        emit("error", error=f"{out} is not empty; extract only into a new or empty folder")
        return 4
    os.makedirs(out, exist_ok=True)
    rc, o, err = mtools(["mcopy", "-s", "-n", "-i", path, "::/*", out + "/"])
    if rc != 0:
        emit("error", error=f"mcopy: {err or o.strip()}")
        return 5
    count = sum(len(fs) for _, _, fs in os.walk(out))
    total = sum(os.path.getsize(os.path.join(d, f)) for d, _, fs in os.walk(out) for f in fs)
    emit("disk_extracted", path=path, out=out, files=count, bytes=total)
    return 0


def cmd_simple(tool, path, target, ev):
    need_raw(path)

    def change(img):
        rc, o, err = mtools([tool, "-i", img, img_path(target)])
        if rc != 0:
            emit("error", error=f"{tool}: {err or o.strip()}")
            return 5
        return 0

    code, _ = on_copy(path, change)
    if code != 0:
        return code
    emit(ev, path=path, target=img_path(target)[2:], free_bytes=free_bytes(path))
    return 0


def cmd_convert(src, dst, to_msa):
    if os.path.exists(dst):
        emit("error", error=f"{dst} exists; this verb never overwrites")
        return 4
    with open(src, "rb") as f:
        blob = f.read()
    if to_msa:
        out = msa_encode(blob)
        back = msa_decode(out)[0]
        if back != blob:
            emit("error", error="the MSA did not decode back to the source; nothing written")
            return 5
    else:
        out, head = msa_decode(blob)
    with open(dst, "xb") as f:
        f.write(out)
    emit("disk_converted", src=src, out=dst, src_bytes=len(blob), out_bytes=len(out), to="msa" if to_msa else "st",
         sha256=hashlib.sha256(out).hexdigest(), round_trip_checked=bool(to_msa))
    return 0


def cmd_compare(a, b):
    da, _ = load_raw(a)
    db, _ = load_raw(b)
    if da == db:
        emit("disk_compare", a=a, b=b, same=True, bytes=len(da))
        return 0
    g = geometry(da) or geometry(db)
    first = next((i for i in range(min(len(da), len(db))) if da[i] != db[i]), min(len(da), len(db)))
    where = {"offset": first, "sector": first // BPS}
    if g:
        cyls, sides, spt, _ = g
        s = first // BPS
        where.update(cyl=s // (spt * sides), head=(s // spt) % sides, sec=(s % spt) + 1)
    differing = sum(1 for i in range(0, min(len(da), len(db)), BPS) if da[i:i + BPS] != db[i:i + BPS])
    emit("disk_compare", a=a, b=b, same=False, a_bytes=len(da), b_bytes=len(db), first=where, differing_sectors=differing)
    return 1


SHELF = os.path.join(os.environ.get("ATARI_HOME") or os.path.expanduser("~/atari-st"), "floppies")
IMAGE_EXT = (".st", ".msa", ".img")


def cmd_shelf(folder):
    """Every image file of one folder with its size, age and geometry (read from the file, never guessed from the name)."""
    if not os.path.isdir(folder):
        emit("error", error=f"{folder} is not a folder")
        return 2
    items = []
    for name in os.listdir(folder):
        path = os.path.join(folder, name)
        if not os.path.isfile(path) or not name.lower().endswith(IMAGE_EXT):
            continue
        st = os.stat(path)
        item = {"name": name, "bytes": st.st_size, "mtime": int(st.st_mtime), "geometry": None, "kind": None}
        try:
            data, container = load_raw(path)
            g = geometry(data)
            item["kind"] = container
            if g:
                item["geometry"] = f"{g[0]}x{g[1]}x{g[2]}"
                item["density"] = density(g[2])
        except (OSError, ValueError) as e:
            item["error"] = str(e)
        items.append(item)
    items.sort(key=lambda x: -x["mtime"])
    emit("disk_shelf", folder=os.path.abspath(folder), count=len(items), bytes=sum(x["bytes"] for x in items), images=items)
    return 0


FLAGS = ("--yes",)


def main(argv):
    args = list(argv[1:])
    opts = {}
    rest = []
    yes = any(a in FLAGS for a in args)
    args = [a for a in args if a not in FLAGS]
    i = 0
    while i < len(args):
        if args[i].startswith("--") and i + 1 < len(args):
            opts[args[i][2:]] = args[i + 1]
            i += 2
        else:
            rest.append(args[i])
            i += 1
    if not rest:
        print(__doc__)
        return 4
    verb, rest = rest[0], rest[1:]
    try:
        if verb == "shelf":
            return cmd_shelf(rest[0] if rest else SHELF)
        if verb == "info" and rest:
            return cmd_info(rest[0])
        if verb == "ls" and rest:
            return cmd_ls(rest[0])
        if verb == "new" and rest:
            return cmd_new(rest[0], opts.get("kind", "720"), opts.get("label"))
        if verb == "add" and len(rest) >= 2:
            return cmd_add(rest[0], rest[1:], opts.get("to", "/"), yes)
        if verb == "extract" and rest and opts.get("out"):
            return cmd_extract(rest[0], opts["out"])
        if verb == "rm" and len(rest) >= 2:
            if not yes:
                emit("error", error=f"rm deletes {rest[1]} inside {rest[0]} with no backup; repeat with --yes to go ahead")
                return 4
            return cmd_simple("mdel", rest[0], rest[1], "disk_removed")
        if verb == "mkdir" and len(rest) >= 2:
            return cmd_simple("mmd", rest[0], rest[1], "disk_mkdir")
        if verb == "msa2st" and len(rest) >= 2:
            return cmd_convert(rest[0], rest[1], False)
        if verb == "st2msa" and len(rest) >= 2:
            return cmd_convert(rest[0], rest[1], True)
        if verb == "compare" and len(rest) >= 2:
            return cmd_compare(rest[0], rest[1])
    except (OSError, ValueError) as e:
        emit("error", error=str(e))
        return 2 if isinstance(e, OSError) else 4
    print(__doc__)
    return 4


if __name__ == "__main__":
    sys.exit(main(sys.argv))
