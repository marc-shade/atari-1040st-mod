#!/usr/bin/env python3
"""card.py: the files of the cartridge's GEMDRIVE folder, through whichever manage app is running.

Two SidecarTridge apps serve the microSD card on the network:
  devops  the DevOps toolkit: /api/v1 jailed to the GEMDRIVE folder (/devops on the card), FAT 8.3
          names, 4 MB per upload, plus the runner (programs on the ST), which only DevOps has
  files   the File and Download manager: the whole card, long names, chunked transfers, and a
          network route back to Booster
This module gives both one face for the paths the ST sees as its hard disk: "/FLOPPIES/STUDIO.ST"
here is D:\\FLOPPIES\\STUDIO.ST on the Atari and /devops/FLOPPIES/STUDIO.ST on the card. The menu,
the boot disk, the library and the image shelf all go through it, so they work in either app.

Verbs (JSON Lines out, one {"ev": ...} per line):
  detect                     one 'cartridge' event: mode devops | files | booster | offline
  status                     the manage app, its version, the volume when the app reports one
  ls [PATH] | tree [PATH]
  get REMOTE LOCAL | put LOCAL REMOTE [--mkdirs] | mkdir PATH | mv FROM TO
  rm PATH --yes | rmdir PATH --yes   delete a file / an empty folder with no backup (refused without --yes)
  remove PATH --backup DIR   delete a file or folder the careful way: every file is downloaded into
                             DIR and compared in size with the listing before anything is deleted; each
                             copy is a new file (never over an existing one, never through a link), on the
                             disk and read back, and each file is downloaded again right before its delete
                             and left alone, with everything after it, when it no longer matches its copy
  sync LOCALDIR REMOTEDIR [--dry]   upload a host folder (names mapped to upper-case 8.3), skipping
                             files already there with the same size; a link leading out of LOCALDIR is refused
Host: --host first, else $SIDECART_HOST, else sidecart.local. Card folder: $ATARI_CARD_ROOT, else /devops.
Exit: 0 ok; 1 differences left (sync --dry); 2 no manage app answering (or another app answering); 3 the device
refused; 4 bad arguments, or (File Manager) a card folder that is not on the card.

Gaps / not covered: neither app has a hash route, so "same" means same name and size unless the
caller downloads and compares (put --check does). DevOps cannot list a folder whose path is 48+
characters (it drops the connection); `tree` reports those as unlistable and `remove` refuses them.
The card folder is assumed to be /devops for both apps (true on this card, read 2026-11-10); a
changed GEMDRIVE folder on the DevOps setup screen needs $ATARI_CARD_ROOT to match. Through the
File Manager a missing card folder is refused, but a card folder that exists and is simply not the
one DevOps is set to cannot be told apart (neither app reports DevOps's setting).
"""
import copy
import http.client
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import files as filesmod  # noqa: E402
import sidecart  # noqa: E402

DEFAULT_HOST = os.environ.get("SIDECART_HOST") or "sidecart.local"
ROOT = "/" + (os.environ.get("ATARI_CARD_ROOT") or "/devops").strip("/")
BOOSTER_TITLE = "SidecarTridge Multi-device"
ALLOWED = set(b"ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._~!#$%&()@^{}-")
NET_ERRORS = (urllib.error.URLError, http.client.HTTPException, OSError, TimeoutError)
UA = "atari-1040st/1.0"


def emit(ev, **fields):
    fields["ev"] = ev
    fields["t"] = round(time.time(), 3)
    sys.stdout.write(json.dumps(fields) + "\n")
    sys.stdout.flush()


class CardError(Exception):
    def __init__(self, status, code, message):
        super().__init__(f"{code}: {message}")
        self.status, self.code, self.message = status, code, message


def to83(component):
    """One path component -> upper-case FAT 8.3 (the mapping the library has used since 2026-10-11)."""
    n = bytes(b if b in ALLOWED else 0x5F for b in component.upper().encode("utf-8")).decode("ascii")
    stem, ext = (n.rsplit(".", 1) if "." in n else (n, ""))
    stem = stem.replace(".", "")[:8]
    ext = ext[:3]
    return f"{stem}.{ext}" if ext else stem


def norm(path):
    return sidecart.norm_path(path)


def http_get(url, timeout):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read()


def detect(host, timeout=3.0):
    """What answers on the cartridge: (mode, version, extra) with mode devops | files | booster | offline."""
    try:
        s, b = http_get(f"http://{host}/api/v1/ping", timeout)
        if s == 200:
            try:
                d = json.loads(b or b"{}")
            except ValueError:
                d = {}
            if "version" in d or "uptime_s" in d:
                return "devops", d.get("version"), d
    except NET_ERRORS:
        pass  # a 404, a dropped connection (Booster drops unknown paths) or no host: the pages decide
    try:
        s, b = http_get(f"http://{host}/", timeout)
    except NET_ERRORS as e:
        return "offline", None, {"error": str(getattr(e, "reason", e))}
    text = b.decode("latin-1")
    if BOOSTER_TITLE in text:
        m = re.search(re.escape(BOOSTER_TITLE) + r" \(([^)]*)\)", text)
        return "booster", (m.group(1) if m else None), {}
    if filesmod.TITLE in text:
        return "files", filesmod.Files(host).version() or None, {}
    return "offline", None, {"error": "a web server answered on port 80 but it is none of DevOps, the File Manager or Booster"}


DETAIL = {
    "devops": "DevOps toolkit: manage mode (card files, runner: programs on the ST)",
    "files": "File and Download manager: manage mode (whole card, images, downloads; can return to Booster by itself)",
    "booster": "Booster: no app running; launch one (devops, files, studio, ...)",
    "offline": "no network app answering: studio mode (Drives Emulator), another app without network, or the ST is off",
}


class Card:
    """The GEMDRIVE folder of the card through DevOps or the File Manager."""

    def __init__(self, host, mode, version):
        self.host, self.mode, self.version = host, mode, version
        self.dev = sidecart.Client(host) if mode == "devops" else None
        self.fm = filesmod.Files(host) if mode == "files" else None
        self.max_put = sidecart.MAX_PUT if mode == "devops" else None

    def _abs(self, path):
        p = norm(path)
        return ROOT if p == "/" else ROOT + p

    def _file_manager(self, timeout):
        if timeout is None:
            return self.fm
        # A File Manager get can start, read several chunks, and close a download.
        # Give each RPC the remaining budget, including the cleanup call.
        end = time.monotonic() + timeout
        fm = copy.copy(self.fm)

        def raw(route, params=None, timeout=None, body=None):
            left = end - time.monotonic()
            if left <= 0 and route != "download_end.cgi":
                raise filesmod.FilesError(0, "timeout", "card request deadline expired")
            try:
                return self.fm.raw(route, params, min(timeout or fm.timeout, max(1, left)), body)
            except filesmod.FilesError as e:
                if e.code == "unreachable":
                    # The usual chunk retry delay would spend the ACK poll's budget.
                    raise filesmod.FilesError(e.status, "timeout", e.message) from e
                raise

        fm.raw = raw
        return fm

    def ls(self, path="/", *, timeout=None):
        """[{'name','size','is_dir'}]; a missing folder is an empty list."""
        p = norm(path)
        try:
            if self.dev:
                d = self.dev.ls(p, **({"timeout": timeout} if timeout is not None else {}))
                if d.get("truncated"):
                    raise CardError(200, "truncated", f"{p}: the device cut the listing at 1000 entries")
                return [{"name": e["name"], "size": int(e.get("size", 0)), "is_dir": bool(e.get("is_dir"))}
                        for e in d.get("entries") or []]
            return [{"name": e["name"], "size": e["size"], "is_dir": e["is_dir"]}
                    for e in self._file_manager(timeout).ls(self._abs(p))]
        except sidecart.ApiError as e:
            if e.status == 404 and not sidecart.not_devops(e):
                return []        # DevOps's own not_found: a missing folder (a bare 404 is another app answering)
            raise CardError(e.status, e.code, e.message)
        except filesmod.FilesError as e:
            raise CardError(e.status, e.code, e.message)

    def stat(self, path, *, timeout=None):
        p = norm(path)
        folder, name = p.rsplit("/", 1)
        entries = self.ls(folder or "/", **({"timeout": timeout} if timeout is not None else {}))
        return next((e for e in entries if e["name"].upper() == name), None)

    def get(self, path, *, timeout=None):
        try:
            if self.dev:
                return self.dev.get(norm(path), **({"timeout": timeout} if timeout is not None else {}))
            return self._file_manager(timeout).get(self._abs(path))
        except sidecart.ApiError as e:
            raise CardError(e.status, e.code, e.message)
        except filesmod.FilesError as e:
            raise CardError(e.status, e.code, e.message)

    def put(self, path, data, overwrite=True):
        p = norm(path)
        if self.max_put and len(data) > self.max_put:
            raise CardError(0, "too_big", f"{p}: {len(data)} bytes is over DevOps' 4 MB upload cap; the File Manager has none")
        try:
            if self.dev:
                return self.dev.put(p, data, overwrite=overwrite)
            if not overwrite and self.fm.exists(self._abs(p)):
                raise CardError(409, "exists", f"{p} is already on the card")
            self.fm.put(self._abs(p), data)
            return 200, {}
        except sidecart.ApiError as e:
            raise CardError(e.status, e.code, e.message)
        except filesmod.FilesError as e:
            raise CardError(e.status, e.code, e.message)

    def mkdir(self, path):
        """Create one folder; an existing one is fine."""
        p = norm(path)
        try:
            if self.dev:
                try:
                    self.dev.mkdir(p)
                except sidecart.ApiError as e:
                    if e.status not in (409,) and "exist" not in f"{e.code} {e.message}".lower():
                        raise
            else:
                self.fm.mkdirs(self._abs(p))
        except sidecart.ApiError as e:
            raise CardError(e.status, e.code, e.message)
        except filesmod.FilesError as e:
            raise CardError(e.status, e.code, e.message)

    def mkdirs(self, path, made=None):
        parts = [x for x in norm(path).split("/") if x]
        for i in range(1, len(parts) + 1):
            d = "/" + "/".join(parts[:i])
            if made is not None and d in made:
                continue
            self.mkdir(d)
            if made is not None:
                made.add(d)

    def rm(self, path):
        try:
            return self.dev.rm(norm(path)) if self.dev else self.fm.rm(self._abs(path))
        except sidecart.ApiError as e:
            raise CardError(e.status, e.code, e.message)
        except filesmod.FilesError as e:
            raise CardError(e.status, e.code, e.message)

    def rmdir(self, path):
        try:
            return self.dev.rmdir(norm(path)) if self.dev else self.fm.rm(self._abs(path), recursive=False)
        except sidecart.ApiError as e:
            raise CardError(e.status, e.code, e.message)
        except filesmod.FilesError as e:
            raise CardError(e.status, e.code, e.message)

    def mv(self, src, dst):
        a, b = norm(src), norm(dst)
        try:
            if self.dev:
                st = self.stat(a)
                return self.dev.mvdir(a, b) if st and st["is_dir"] else self.dev.mv(a, b)
            fa, na = a.rsplit("/", 1)
            fb, nb = b.rsplit("/", 1)
            if fa == fb:
                return self.fm.ren(self._abs(a), nb)
            if na != nb:
                raise CardError(0, "unsupported", "the File Manager moves between folders or renames in place, not both at once")
            self.fm.call("move_start.cgi", {"srcFolder": self._abs(fa or "/"), "src": na, "dstFolder": self._abs(fb or "/")})
            self.fm.follow("copy_status.cgi")
            return self.fm.call("copy_reset.cgi")
        except sidecart.ApiError as e:
            raise CardError(e.status, e.code, e.message)
        except filesmod.FilesError as e:
            raise CardError(e.status, e.code, e.message)

    def volume(self):
        if not self.dev:
            return None
        try:
            return self.dev.req("GET", "/gemdrive/volume")[1]
        except sidecart.ApiError:
            return None


def open_card(host):
    mode, version, extra = detect(host)
    if mode not in ("devops", "files"):
        hint = ("Booster is up: launch a manage app (devops or files)" if mode == "booster" else
                "nothing answers: the cartridge is in studio mode or the ST is off; reach Booster with X on a setup screen")
        raise CardError(0, "no_manage_app", f"no manage app at {host} ({mode}). {hint}")
    c = Card(host, mode, version)
    if mode == "files":
        # the File Manager sees the whole card and lists a missing folder as empty: without this check a wrong
        # ATARI_CARD_ROOT would send every operation to a folder the ST does not see as D:
        try:
            top = c.fm.exists(ROOT)
        except filesmod.FilesError as e:
            raise CardError(e.status, e.code, e.message)
        if not top or not top["is_dir"]:
            raise CardError(0, "card_root_missing", f"{ROOT} is not a folder on the card, so it cannot be the GEMDRIVE "
                                                    f"folder: set ATARI_CARD_ROOT to the folder named on the DevOps setup screen")
    return c


# ---------------------------------------------------------------- walking, syncing, careful removal

def walk(c, top, on_listing=None):
    """-> (files {path: size}, folders [path], unlistable {path: reason}) under top."""
    files, folders, unlistable = {}, [], {}
    stack = [norm(top)]
    while stack:
        cur = stack.pop()
        try:
            entries = c.ls(cur)
        except CardError as e:
            if e.code in ("listing_dropped", "unreachable"):
                unlistable[cur] = e.message[-120:]
                continue
            raise
        if on_listing:
            on_listing(cur, entries)
        for e in entries:
            p = cur.rstrip("/") + "/" + e["name"]
            if e["is_dir"]:
                folders.append(p)
                stack.append(p)
            else:
                files[p] = e["size"]
    return files, folders, unlistable


def local_tree(local, remote):
    """{remote path: local path} for every file under a host folder, names mapped to 8.3; raises on a name clash."""
    out, seen = {}, {}
    base = norm(remote)
    top = os.path.realpath(local)

    def inside(path):
        real = os.path.realpath(path)
        return real == top or real.startswith(top.rstrip(os.sep) + os.sep)

    for dp, dns, fns in os.walk(local):
        dns.sort()
        for dn in dns:
            if os.path.islink(os.path.join(dp, dn)) and not inside(os.path.join(dp, dn)):
                raise ValueError(f"{os.path.join(dp, dn)} is a link to a folder outside {local}: not syncing from it")
        for fn in sorted(fns):
            lp = os.path.join(dp, fn)
            if os.path.islink(lp) and not inside(lp):
                raise ValueError(f"{lp} is a link to a file outside {local}: not uploading it")
            rel = os.path.relpath(lp, local)
            rp = base.rstrip("/") + "".join("/" + to83(x) for x in rel.split(os.sep))
            if rp in seen:
                raise ValueError(f"{lp} and {seen[rp]} both map to {rp} in 8.3 names")
            seen[rp] = lp
            out[rp] = lp
    return out


def sync(c, local, remote, dry=False, on_file=None):
    """Upload what is missing or differs in size. -> (uploaded, skipped, failed [(remote, reason)])."""
    want = local_tree(local, remote)
    have, _, unlistable = walk(c, remote) if c.stat(remote) or norm(remote) == "/" else ({}, [], {})
    made, up, skip, failed = set(), 0, 0, []
    for rp in sorted(want):
        lp = want[rp]
        size = os.path.getsize(lp)
        hidden = any(rp.startswith(u + "/") for u in unlistable)
        if not hidden and have.get(rp) == size:
            skip += 1
            continue
        if dry:
            up += 1
            if on_file:
                on_file(rp, lp, "would upload")
            continue
        try:
            with open(lp, "rb") as f:
                data = f.read()
            if hidden:
                try:
                    if c.get(rp) == data:
                        skip += 1
                        continue
                except CardError:
                    pass
            c.mkdirs(rp.rsplit("/", 1)[0] or "/", made)
            last = None
            for attempt in range(3):
                try:
                    c.put(rp, data, overwrite=True)
                    last = None
                    break
                except CardError as e:
                    last = e
                    time.sleep(2)
            if last:
                raise last
            up += 1
            if on_file:
                on_file(rp, lp, "uploaded")
        except (CardError, OSError) as e:
            failed.append((rp, str(e)[-160:]))
            if on_file:
                on_file(rp, lp, f"FAILED {e}")
    return up, skip, failed


def careful_remove(c, remote, backup_dir):
    """Back up every file under remote, check each size against the listing, then delete files and folders.

    Every backup is a new file under backup_dir, flushed to the disk and read back identical (sidecart.keep_backup)
    before anything is deleted. Each file is downloaded once more right before its delete and must still hold the
    backed-up bytes; a file replaced on the card meanwhile stops the removal there. Neither app has a hash route, so
    that second download is the check (twice the transfer time); a change between it and the delete is not seen."""
    top = norm(remote)
    if top == "/":
        raise ValueError("refusing to remove the card folder itself")
    st = c.stat(top)
    if not st:
        raise CardError(404, "not_found", f"{top} is not on the card")
    if st["is_dir"]:
        files, folders, unlistable = walk(c, top)
        if unlistable:
            for p, why in unlistable.items():
                emit("unlistable", path=p, error=why)
            raise CardError(0, "unlistable", f"{top} holds {len(unlistable)} folder(s) the device will not list; nothing was deleted")
    else:
        files, folders = {top: st["size"]}, []
    kept = {}
    for p in sorted(files):
        data = c.get(p)
        if len(data) != files[p]:
            raise CardError(0, "size_mismatch", f"{p}: downloaded {len(data)} bytes, the listing says {files[p]}; nothing was deleted")
        try:
            kept[p] = sidecart.keep_backup(backup_dir, p, data)
        except sidecart.BackupError as e:
            raise CardError(0, "backup_failed", f"{e}; nothing was deleted")
        emit("backup", remote=p, local=kept[p], bytes=len(data))
    removed = 0
    for p in sorted(files):
        with open(kept[p], "rb") as f:
            saved = f.read()
        now = c.get(p)
        if now != saved:
            raise CardError(0, "changed", f"{p} changed on the card after its backup ({len(saved)} bytes kept, {len(now)} "
                                          f"there now): not deleted, and nothing after it; {removed} file(s) removed "
                                          f"before it, their copies in {os.path.abspath(backup_dir)}")
        c.rm(p)
        removed += 1
        emit("removed", remote=p)
    for p in sorted(folders, key=lambda x: -x.count("/")):
        c.rmdir(p)
        emit("removed", remote=p, kind="folder")
    if st["is_dir"]:
        c.rmdir(top)
        emit("removed", remote=top, kind="folder")
    emit("remove", remote=top, files=len(files), folders=len(folders) + (1 if st["is_dir"] else 0), backup=os.path.abspath(backup_dir))
    return 0


# ---------------------------------------------------------------- verbs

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
    if verb in ("rm", "rmdir"):
        # these delete with no backup: refused here, before the cartridge is asked anything, unless --yes is given
        yes = "--yes" in rest
        rest = [x for x in rest if x != "--yes"]
        if rest and not yes:
            what = "that file" if verb == "rm" else "that folder"
            emit("error", error=f"{verb} deletes {what} on the card with no backup; pass --yes to go ahead "
                                f"(remove PATH --backup DIR keeps a copy first)")
            return 4
    try:
        if verb == "detect":
            mode, version, extra = detect(host)
            detail = DETAIL[mode] + (f" ({extra['error']})" if extra.get("error") else "")
            emit("cartridge", host=host, mode=mode, version=version, detail=detail,
                 uptime_s=extra.get("uptime_s") if mode == "devops" else None)
            return 0
        c = open_card(host)
        if verb == "status":
            emit("card", host=host, mode=c.mode, version=c.version, root=ROOT, volume=c.volume(), max_put=c.max_put)
            return 0
        if verb == "ls":
            p = norm(rest[0] if rest else "/")
            emit("listing", path=p, entries=c.ls(p), mode=c.mode)
            return 0
        if verb == "tree":
            p = norm(rest[0] if rest else "/")
            files, folders, unlistable = walk(c, p, lambda cur, es: emit("listing", path=cur, entries=es))
            for u, why in unlistable.items():
                emit("unlistable", path=u, error=why)
            emit("tree", path=p, files=len(files), folders=len(folders), bytes=sum(files.values()), unlistable=sorted(unlistable))
            return 0
        if verb == "get" and len(rest) >= 2:
            data = c.get(rest[0])
            os.makedirs(os.path.dirname(os.path.abspath(rest[1])), exist_ok=True)
            with open(rest[1], "wb") as f:
                f.write(data)
            emit("transfer", direction="get", remote=norm(rest[0]), local=os.path.abspath(rest[1]), bytes=len(data), mode=c.mode)
            return 0
        if verb == "put" and len(rest) >= 2:
            mk = "--mkdirs" in rest
            check = "--check" in rest
            rest = [x for x in rest if x not in ("--mkdirs", "--check", "--overwrite")]
            with open(rest[0], "rb") as f:
                data = f.read()
            p = norm(rest[1])
            existed = c.stat(p) is not None
            if mk:
                c.mkdirs(p.rsplit("/", 1)[0] or "/")
            c.put(p, data, overwrite=True)
            seen = c.stat(p)
            ok = bool(seen) and seen["size"] == len(data)
            if ok and check:
                ok = c.get(p) == data
            emit("transfer", direction="put", local=os.path.abspath(rest[0]), remote=p, bytes=len(data), created=not existed,
                 verified=ok, checked="bytes" if check else "size", mode=c.mode)
            return 0 if ok else 3
        if verb == "mkdir" and rest:
            c.mkdirs(rest[0])
            emit("created", remote=norm(rest[0]))
            return 0
        if verb == "rm" and rest:
            c.rm(rest[0])
            emit("removed", remote=norm(rest[0]))
            return 0
        if verb == "rmdir" and rest:
            c.rmdir(rest[0])
            emit("removed", remote=norm(rest[0]), kind="folder")
            return 0
        if verb == "mv" and len(rest) >= 2:
            c.mv(rest[0], rest[1])
            emit("moved", remote=norm(rest[0]), to=norm(rest[1]))
            return 0
        if verb == "remove" and rest:
            if "--backup" not in rest or rest.index("--backup") + 1 >= len(rest):
                emit("error", error="remove needs --backup DIR (where the files go before they are deleted)")
                return 4
            return careful_remove(c, rest[0], rest[rest.index("--backup") + 1])
        if verb == "sync" and len(rest) >= 2:
            dry = "--dry" in rest
            up, skip, failed = sync(c, rest[0], rest[1], dry, lambda rp, lp, what: emit("log", text=f"{what} {rp}"))
            emit("sync", local=os.path.abspath(rest[0]), remote=norm(rest[1]), uploaded=up, skipped=skip, failed=len(failed),
                 failures=failed[:20], dry=dry, mode=c.mode)
            return 3 if failed else (1 if dry and up else 0)
        print(__doc__)
        return 4
    except ValueError as e:
        emit("error", error=str(e))
        return 4
    except FileNotFoundError as e:
        emit("error", error=str(e))
        return 4
    except CardError as e:
        # not_json and a bare 404/405 are another app answering where the manage app was expected
        wrong = e.code in ("no_manage_app", "unreachable", "not_json", "http_404", "http_405")
        emit("error", error=str(e), status=e.status, code=e.code)
        return 2 if wrong else (4 if e.code == "card_root_missing" else 3)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
