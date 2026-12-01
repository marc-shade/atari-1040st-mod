#!/usr/bin/env python3
"""cartfs.py: the card folder side of the emulated SidecarTridge's GEMDRIVE (drive D: on a host folder): ST paths to
host paths, host names to the short names the ST lists, the DTA image, file handles and search slots. Everything here
follows docs/reference/md-devops-protocol.md ("P" below, by section); scripts/cartemu.py's Cartridge.command answers
the P 4 commands with it.

Paths (P 4.3). "X:rest" and "\\rest" are taken from the folder's root, a relative path from the current path; "\\" and
"/" both separate; ".." and "." are resolved here. Each component is matched against the folder's entries by its short
name or, ignoring case, by its host name (the first in name order); a component with no match is taken as given (the
name a file or folder being made gets). Refused (CartError, answered by each command with its own missing-path or
missing-file error): ".." above the root, a drive letter other than D (in either case), a component holding ":" (a
second drive letter), a path starting with "/" (an absolute host path), and any path that leads outside the folder
through a symbolic link. Entries whose name starts with "." and links that lead outside are never listed.

Names (P 4.4). A host folder has no FAT short names, so every name goes through P 4.4's rule: letters, digits and
_!@#$%^&()+=-~`;'<,>.|[]{} kept, uppercased, cut at 13 characters; split at the last "."; a base over 8 characters
becomes its first 6 plus "~1"; the extension at most 3. Two entries of one folder never share a name (Review Focus
2): names already in that form keep it, then the rest in host-name order; a name already taken gets "~1", "~2", ... in
place of the end of its base (at most 8 characters in all).

Attributes: a folder $10, a file $20 (archive: a file the card's FAT holds has it, and P 4.4's attribute match needs it
for a plain search), either with $01 when the host denies its owner write access. Hidden and system bits have no host
counterpart: not kept.

Gaps / not covered: the short names are made fresh at each look, so an entry added or removed can renumber a "~n"
name another entry had (a FAT card keeps them); a link checked here could be swapped before the host call that follows
(the card folder is the owner's); names are latin-1 on the ST side, so a host name outside latin-1 can be listed (by its
short name) but not created; DOS times are local time, clamped to 1980-2107. Fsfirst (cartemu.Cartridge._fsfirst)
matches its pattern against an entry's host name as well as its short name, which P 4.4 step 5 does not say: a pattern
can find an entry whose listed short name it does not match (*.JPEG finds photo.jpeg, listed as PHOTO.JPE).
"""
import collections
import os
import re
import stat
import struct
import time
from dataclasses import dataclass

DRIVE_LETTER = "D"            # lead ruling 6, cartemu.DRIVE
DRIVE_NUMBER = 3

# P 4.2: the GEMDOS error numbers in use
E_GENERIC, E_FILE_NOT_FOUND, E_PATH_NOT_FOUND, E_NO_HANDLES, E_ACCESS_DENIED, E_BAD_HANDLE = -1, -33, -34, -35, -36, -37
E_NO_MEMORY, E_RANGE, E_INTERNAL, E_READ = -39, -64, -65, -93

# FAT attribute bits (P 4.4)
A_READ_ONLY, A_HIDDEN, A_SYSTEM, A_VOLUME, A_DIR, A_ARCHIVE = 0x01, 0x02, 0x04, 0x08, 0x10, 0x20
MATCHED_BITS = A_READ_ONLY | A_HIDDEN | A_SYSTEM | A_DIR | A_ARCHIVE

KEPT_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
                       "_!@#$%^&()+=-~`;'<,>.|[]{}")


class CartError(Exception):
    """the emulated cartridge cannot do what was asked (cartemu re-exports it)"""


class Refused(CartError):
    """an ST path that would leave the card folder (lead ruling 3)"""


def cstr(buf):
    """a NUL-terminated ST string from the bytes a write frame carried (latin-1: every byte is a character)"""
    return bytes(buf).split(b"\0", 1)[0].decode("latin-1")


# ---- names (P 4.4)

def _split(name):
    if "." not in name:
        return name, ""
    base, _, ext = name.rpartition(".")
    return base, ext


def short_name(name):
    """P 4.4 steps 1-4 for a name with no FAT short name"""
    kept = "".join(ch for ch in name if ch in KEPT_CHARS).upper()[:13]
    base, ext = _split(kept)
    if len(base) > 8:
        base = base[:6] + "~1"
    ext = ext[:3]
    return base + ("." + ext if ext else "")


def short_names(names):
    """{host name: short name} for the entries of one folder, no two the same (see the module docstring)"""
    first = {n: short_name(n) for n in names}
    out, taken = {}, set()
    for n in sorted(names, key=lambda n: (first[n] != n, n)):
        s = first[n]
        if s in taken:
            kept = "".join(ch for ch in n if ch in KEPT_CHARS).upper()[:13]
            base, _ = _split(kept)
            _, ext = _split(s)
            k = 1
            while True:
                tail = f"~{k}"
                s = base[:8 - len(tail)] + tail + ("." + ext if ext else "")
                if s not in taken:
                    break
                k += 1
        taken.add(s)
        out[n] = s
    return out


def inside(path, root):
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def entries(folder, root):
    """[(host name, short name)] of a host folder, in host-name order: names starting with '.' and entries whose real
    place is outside root (a link out, or a dangling one) left out. [] for a folder that cannot be listed."""
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    keep = []
    for n in names:
        if n.startswith("."):
            continue
        p = os.path.join(folder, n)
        if os.path.islink(p) and (not os.path.exists(p) or not inside(os.path.realpath(p), root)):
            continue
        keep.append(n)
    shorts = short_names(keep)
    return [(n, shorts[n]) for n in sorted(keep)]


def _match_entry(folder, component, root):
    want = component.upper()
    listed = entries(folder, root)
    for host, short in listed:
        if short == want:
            return host
    for host, _ in listed:
        if host.upper() == want:
            return host
    return component


# ---- paths (P 4.3)

def st_parts(st_path, cwd="\\"):
    """P 4.3: the components below the card folder that an ST path names, '.' and '..' resolved. cwd is the RP's
    current path ('\\' or '\\A\\B'). Refused for the paths of lead ruling 3."""
    s = st_path.split("\0", 1)[0]
    if s.startswith("/"):
        raise Refused(f"{st_path!r}: an absolute host path")
    if len(s) >= 2 and s[1] == ":":
        if s[0].upper() != DRIVE_LETTER:
            raise Refused(f"{st_path!r}: drive {s[0]}: is not the card's drive {DRIVE_LETTER}:")
        s = "\\" + s[2:]                 # P 4.3: "X:rest" is folder + rest (QUIRKS drive_prefix_absolute)
    elif not s.startswith("\\"):
        s = cwd + "\\" + s
    parts = []
    for p in re.split(r"[\\/]", s):
        if p in ("", "."):
            continue
        if p == "..":
            if not parts:
                raise Refused(f"{st_path!r}: '..' above the card folder")
            parts.pop()
            continue
        if ":" in p:
            raise Refused(f"{st_path!r}: a second drive letter")
        parts.append(p)
    return parts


def host_path(card, parts):
    """the host path of components below the card folder, each matched to its entry (see the module docstring);
    refused when its real place is outside the folder"""
    root = os.path.realpath(card)
    here = root
    for p in parts:
        here = os.path.join(here, _match_entry(here, p, root) if os.path.isdir(here) else p)
    if not inside(os.path.realpath(here), root):
        raise Refused(f"{st_form(parts)} leads outside the card folder")
    return here


def resolve(card, st_path, cwd="\\"):
    """an ST path (P 4.3) to the host path under the card folder; CartError (Refused) for anything outside it"""
    return host_path(card, st_parts(st_path, cwd))


def st_form(parts):
    return "\\" + "\\".join(parts)


# ---- entries and the DTA image (P 4.4)

@dataclass(frozen=True)
class Entry:
    host: str
    short: str
    attr: int
    size: int
    mtime: float


def attributes(st):
    a = A_DIR if stat.S_ISDIR(st.st_mode) else A_ARCHIVE
    if not st.st_mode & stat.S_IWUSR:
        a |= A_READ_ONLY
    return a


def entry(folder, host, short):
    """the Entry of one listed name, or None when it is gone"""
    try:
        st = os.stat(os.path.join(folder, host))
    except OSError:
        return None
    return Entry(host, short, attributes(st), 0 if stat.S_ISDIR(st.st_mode) else st.st_size, st.st_mtime)


def dos_time_date(mtime):
    """(DOS time word, DOS date word) of a host time, local, clamped to the years FAT can hold"""
    t = time.localtime(mtime)
    if t.tm_year < 1980:
        return 0, (1 << 5) | 1
    if t.tm_year > 2107:
        return (23 << 11) | (59 << 5) | 29, (127 << 9) | (12 << 5) | 31
    return ((t.tm_hour << 11) | (t.tm_min << 5) | (t.tm_sec // 2),
            ((t.tm_year - 1980) << 9) | (t.tm_mon << 5) | t.tm_mday)


def dta_record(e):
    """P 4.4: the 44-byte DTA image as the ST sees it. Bytes 0-11 and 16-20 are ones the RP never writes (zero here;
    cartemu writes only the others): 12-15 the drive number, 21 the attributes, 22-23 DOS time, 24-25 DOS date, 26-29
    the size, 30-43 the 8.3 name NUL-padded."""
    t, d = dos_time_date(e.mtime)
    name = e.short.encode("latin-1")[:13]
    return (bytes(12) + struct.pack(">I", DRIVE_NUMBER) + bytes(5) + bytes([e.attr & 0xFF])
            + struct.pack(">HHI", t, d, min(e.size, 0xFFFFFFFF)) + name + bytes(14 - len(name)))


def pattern(spec):
    """P 4.4 steps 1-2: (directory part of an Fsfirst spec, its pattern uppercased, '*.*' when empty, a trailing '.*'
    cut off: QUIRKS fsfirst_dot_star)"""
    cut = max(spec.rfind("\\"), spec.rfind("/"))
    folder, pat = (spec[:cut + 1], spec[cut + 1:]) if cut >= 0 else ("", spec)
    pat = (pat or "*.*").upper()
    if pat.endswith(".*"):
        pat = pat[:-2]
    return folder, pat


def matches(pat, name):
    """P 4.4 step 5: '*' any run, '?' one character, case ignored"""
    rx = "".join(".*" if ch == "*" else "." if ch == "?" else re.escape(ch) for ch in pat)
    return re.fullmatch(rx, name, re.IGNORECASE | re.DOTALL) is not None


def attr_match(mask, attr):
    """P 4.4 step 5: the archive bit added to the mask unless the volume-label bit is asked for"""
    if not mask & A_VOLUME:
        mask |= A_ARCHIVE
    return bool(mask & attr & MATCHED_BITS)


# ---- handles (P 4.3) and search slots (P 4.3, 4.4)

class NoHandle(CartError):
    pass


class Handles:
    """P 4.3: 8 slots; handle = FIRST + slot. Each slot holds an open host file descriptor."""
    FIRST = 64
    SLOTS = 8

    def __init__(self):
        self._fds = [None] * self.SLOTS

    def free(self):
        return None in self._fds

    def open(self, path, flags, mode=0o666):
        """-> the handle; NoHandle when every slot is taken (checked before the host is touched); OSError as the host
        gives it"""
        if not self.free():
            raise NoHandle("no free file handle")
        fd = os.open(path, flags | getattr(os, "O_CLOEXEC", 0), mode)
        i = self._fds.index(None)
        self._fds[i] = fd
        return self.FIRST + i

    def fd(self, handle):
        i = (handle & 0xFFFF) - self.FIRST
        return self._fds[i] if 0 <= i < self.SLOTS else None

    def close(self, handle):
        """True when the handle was open"""
        fd = self.fd(handle)
        if fd is None:
            return False
        self._fds[(handle & 0xFFFF) - self.FIRST] = None
        os.close(fd)
        return True

    def close_all(self):
        for i, fd in enumerate(self._fds):
            if fd is not None:
                self._fds[i] = None
                os.close(fd)

    def holds(self, dev, ino):
        """True when an open handle is the host file (dev, ino)"""
        for fd in self._fds:
            if fd is not None:
                st = os.fstat(fd)
                if (st.st_dev, st.st_ino) == (dev, ino):
                    return True
        return False

    def open_count(self):
        return sum(fd is not None for fd in self._fds)


class Searches:
    """P 4.3: 16 slots keyed by the DTA address, the least recently used one taken again when all are in use (by
    FSETDTA and, here, by Fsfirst too: see the report). A slot holds the entries of one search and how far it got."""
    SLOTS = 16

    def __init__(self):
        self._slots = collections.OrderedDict()

    def register(self, dta):
        if dta in self._slots:
            self._slots.move_to_end(dta)
            return
        if len(self._slots) >= self.SLOTS:
            self._slots.popitem(last=False)
        self._slots[dta] = collections.deque()

    def start(self, dta, found):
        self.register(dta)
        self._slots[dta] = collections.deque(found)

    def next(self, dta):
        """the next Entry of the search at dta, or None (an unknown DTA and the end alike: P 4.4)"""
        q = self._slots.get(dta)
        if not q:
            return None
        self._slots.move_to_end(dta)
        return q.popleft()

    def release(self, dta):
        self._slots.pop(dta, None)

    def clear(self):
        self._slots.clear()

    def __contains__(self, dta):
        return dta in self._slots
