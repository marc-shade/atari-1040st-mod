#!/usr/bin/env python3
"""files.py: the SidecarTridge "File and Download manager" app (md-browser) over its web API.

While that app runs, the cartridge serves the WHOLE microSD card on port 80 (no login): folders,
files, chunked upload and download, a look inside .ST images, blank images, MSA <-> ST and STX -> ST
conversion, unzip on the card, a URL-to-card downloader (the Atari ST public floppy database uses
it), and /booster.cgi, which sends the cartridge back to Booster without a key press on the ST.
Clean-room client of the routes its own page scripts use (md-browser v2.1.1 rp/src/mngr_httpd.c
and fs/fmanager_home.shtml, read 2026-11-10). Output is JSON Lines, one {"ev": ...} per line.

Paths are absolute card paths ("/devops/FLOPPIES/STUDIO.ST"); long file names are allowed here,
which is how .st.rw (read/write floppy images for the Drives Emulator) can be handled at all.

Verbs:
  status                         one 'files' event: is the app answering, its version
  ls PATH | tree PATH            folder listing(s): 'listing' events, 'tree' summary last
  get REMOTE LOCAL               download (2 KB base64 chunks: about 20 KB/s)
  put LOCAL REMOTE [--mkdirs]    upload (8 KB chunks), then the size is checked in a listing
  mkdir PATH | rm PATH [--recursive] --yes | ren PATH NEWNAME | attr PATH [--hidden 0|1] [--readonly 0|1]
  copy SRC DSTFOLDER | move SRC DSTFOLDER       card-side copy / move, followed to the end
  imgls IMAGE [INNER]            look inside a .st / .st.rw image: entries + geometry and free space
  imgget IMAGE INNER DSTFOLDER   copy a file or folder out of an image to the card
  imgput SRC IMAGE [INNER]       copy a card file into a .st.rw image
  imgrm IMAGE INNER [--recursive] --yes | imgren IMAGE INNER NEWNAME      (.st.rw only)
  mkst FOLDER NAME TYPE [--label L] [--rw]      blank image; TYPE 360KB | 720KB | 1.44MB | 2.88MB
  convert PATH                   .msa -> .st, or .st / .st.rw -> .msa, next to the source
  stx PATH                       STX: preflight verdict, then convert to .st when it can be done
  unzip PATH DESTFOLDER          unpack a .zip on the card
  fetch URL FOLDER               the card downloads URL into FOLDER (http only, URL up to 256 chars); the
                                 output names the URL without its query, user, password or fragment
  db WORDS...                    search the Atari ST public floppy database (ataristdb.sidecartridge.com):
                                 the database keeps one list per first character, and db reads only the
                                 list for the first word's first character: a hit holds every word, and a
                                 title filed under another character is not searched
  dbget DBPATH FOLDER            download one database image to the card (DBPATH from a 'db' hit)
  booster [--wait]               return the cartridge to Booster (resets the ST)
NEWNAME and mkst's NAME are one name: no / or \\, not . or .., no control characters.
rm and imgrm delete with no backup and refuse without --yes.
Host: --host first, else $SIDECART_HOST, else sidecart.local.
Exit: 0 ok; 2 the File Manager is not answering; 3 the device refused; 4 bad arguments; 6 timeout.

Gaps / not covered: no auth on the device (LAN only). The app has no hash route, so `put` proves
size by listing and content only when the caller downloads the file again. Listings come in 4 KB
pages; a folder changing while it is paged can repeat or skip an entry. `db` needs this host to reach
ataristdb.sidecartridge.com itself; `fetch` needs the cartridge to reach the URL.
"""
import base64
import http.client
import json
import os
import random
import re
import string
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_HOST = os.environ.get("SIDECART_HOST") or "sidecart.local"
TITLE = "File and Download Manager"
BOOSTER_TITLE = "SidecarTridge Multi-device"
DB_BASE = "http://ataristdb.sidecartridge.com"
AM_RDO, AM_HID, AM_DIR = 0x01, 0x02, 0x10
UA = "atari-1040st/1.0"
NET_ERRORS = (urllib.error.URLError, http.client.HTTPException, OSError, TimeoutError)
IMAGE_TYPES = ("360KB", "720KB", "1.44MB", "2.88MB")


def emit(ev, **fields):
    fields["ev"] = ev
    fields["t"] = round(time.time(), 3)
    sys.stdout.write(json.dumps(fields) + "\n")
    sys.stdout.flush()


class FilesError(Exception):
    def __init__(self, status, code, message):
        super().__init__(f"{code}: {message}")
        self.status, self.code, self.message = status, code, message


def split(path):
    """'/a/b/c.st' -> ('/a/b', 'c.st'); the folder of a top-level name is '/'."""
    p = "/" + "/".join(x for x in (path or "").replace("\\", "/").split("/") if x not in ("", "."))
    if ".." in p.split("/"):
        raise ValueError("no .. in card paths")
    if p == "/":
        raise ValueError("a file or folder name is needed, not the card root")
    folder, name = p.rsplit("/", 1)
    return folder or "/", name


def clean(path):
    p = "/" + "/".join(x for x in (path or "/").replace("\\", "/").split("/") if x not in ("", "."))
    if ".." in p.split("/"):
        raise ValueError("no .. in card paths")
    return p


def one_name(name, what="a name"):
    """A single path component for the device (a new name, an image name), or ValueError."""
    if not name or name in (".", "..") or "/" in name or "\\" in name or any(ord(c) < 32 or ord(c) == 127 for c in name):
        raise ValueError(f"{what} must be one file or folder name (no / or \\, not . or .., no control "
                         f"characters): {name!r}")
    return name


def shown_url(url):
    """A URL fit for output: scheme, host and path; any user, password, query or fragment left out."""
    u = urllib.parse.urlsplit(url)
    host = u.hostname or ""
    if u.port:
        host += f":{u.port}"
    return f"{u.scheme}://{host}{u.path}" + ("?..." if u.query or u.fragment else "")


def scrub(text, url):
    """text with every secret-bearing part of url replaced: the URL itself (by shown_url), its netloc
    when it holds a user or password, the user info, password, query, fragment and each query value, raw and
    percent-encoded. For error text from urllib / http.client / a device, which can echo the URL."""
    text = str(text)
    if not url:
        return text
    u = urllib.parse.urlsplit(url)
    parts = {url: shown_url(url)}
    userinfo = u.netloc.rpartition("@")[0]
    if userinfo:
        parts[u.netloc] = shown_url(url).split("://", 1)[1].split("/", 1)[0]
        parts[userinfo] = "..."
        for x in (u.username, u.password):
            if x and len(x) >= 3:
                parts[x] = "..."
    for whole in (u.query, u.fragment):
        if whole:
            parts[whole] = "..."
    for _, value in urllib.parse.parse_qsl(u.query, keep_blank_values=False):
        if len(value) >= 3:
            parts[value] = "..."
    variants = {}
    for raw, shown in parts.items():
        for form in (raw, urllib.parse.quote(raw, safe=""), urllib.parse.quote(raw), urllib.parse.quote_plus(raw),
                     urllib.parse.unquote(raw)):
            variants.setdefault(form, shown)
    for form in sorted(variants, key=len, reverse=True):
        text = text.replace(form, variants[form])
    return text


def why(e, url):
    """An exception for output: its type and a reason scrubbed of url's secret-bearing parts."""
    return f"{type(e).__name__}: {scrub(getattr(e, 'reason', None) or e, url)}"


def http_url(url):
    """The URL when it is http://host/..., else ValueError (the device downloads over plain http only)."""
    u = urllib.parse.urlsplit(url)
    if u.scheme.lower() != "http" or not u.hostname:
        raise ValueError(f"fetch takes an http://host/... URL (the cartridge downloads over plain http only), "
                         f"not {shown_url(url) if u.scheme and u.hostname else 'that'}")
    return url


def token():
    return "".join(random.choice(string.ascii_lowercase + string.digits) for _ in range(12))


class Files:
    """One File Manager on one host. Every call returns the device's JSON or raises FilesError."""

    def __init__(self, host, timeout=20):
        self.host = host
        self.timeout = timeout

    def raw(self, route, params=None, timeout=None, body=None):
        url = f"http://{self.host}/{route}"
        if params:
            url += "?" + urllib.parse.urlencode(params, quote_via=urllib.parse.quote, safe="")
        headers = {"User-Agent": UA}
        if body is not None:
            headers["Content-Type"] = "application/octet-stream"
        req = urllib.request.Request(url, data=body, method="POST" if body is not None else "GET", headers=headers)
        # a URL parameter (fetch's) may carry a token: no error text names it
        hidden = [str(v) for v in (params or {}).values() if re.match(r"(?i)^[a-z][a-z0-9+.-]*://", str(v))]
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            raise FilesError(e.code, f"http_{e.code}", self._scrub(f"{route}: {e.reason}", url, hidden))
        except NET_ERRORS as e:
            raise FilesError(0, "unreachable", self._scrub(f"{route}: {type(e).__name__}: {getattr(e, 'reason', e)}", url, hidden))

    @staticmethod
    def _scrub(text, url, hidden):
        for v in hidden:
            text = scrub(text, v)
        return scrub(text, url) if hidden else text

    def call(self, route, params=None, timeout=None, body=None):
        _, payload = self.raw(route, params, timeout, body)
        try:
            d = json.loads(payload.decode("utf-8", "replace") or "null")
        except ValueError:
            raise FilesError(200, "not_json", f"{route}: the device answered something that is not JSON "
                                              f"({payload[:60]!r}); is the File Manager the running app?")
        if isinstance(d, dict) and d.get("error"):
            raise FilesError(200, "refused", f"{route}: {d['error']}")
        return d

    # ---- which app is this ----

    def version(self):
        """The app's version string ('' when the page does not carry one) when the File Manager answers, else None."""
        try:
            _, b = self.raw("error.shtml", timeout=4)
        except FilesError:
            return None
        m = re.search(re.escape(TITLE) + r"\s*\(([^)]*)\)", b.decode("latin-1"))
        if m:
            return m.group(1)
        return "" if TITLE in b.decode("latin-1") else None

    # ---- folders and files ----

    def ls(self, folder):
        """Every entry of a card folder: [{'name','size','is_dir','attr','mtime'}]. Missing folder -> []."""
        folder = clean(folder)
        out, offset = [], 0
        for _ in range(4000):
            page = self.call("ls.cgi", {"folder": folder, **({"nextItem": offset} if offset else {})})
            if not isinstance(page, list):
                raise FilesError(200, "bad_listing", f"ls {folder}: unexpected answer {str(page)[:80]}")
            more = bool(page) and page[-1] == {}
            if more:
                page = page[:-1]
            for e in page:
                attr = int(e.get("a", 0))
                out.append({"name": e.get("n", ""), "size": int(e.get("s", 0)), "is_dir": bool(attr & AM_DIR),
                            "attr": attr, "mtime": int(e.get("t", 0))})
            offset += len(page)
            if not more or not page:
                break
        return out

    def exists(self, path):
        folder, name = split(path)
        return next((e for e in self.ls(folder) if e["name"].upper() == name.upper()), None)

    def mkdir(self, path):
        folder, name = split(path)
        return self.call("mkdir.cgi", {"folder": folder, "src": name})

    def mkdirs(self, path):
        """Create every missing folder of an absolute folder path."""
        parts = [x for x in clean(path).split("/") if x]
        cur = ""
        for part in parts:
            parent = cur or "/"
            if not any(e["is_dir"] and e["name"].upper() == part.upper() for e in self.ls(parent)):
                self.call("mkdir.cgi", {"folder": parent, "src": part})
            cur += "/" + part

    def rm(self, path, recursive=False):
        folder, name = split(path)
        d = self.call("del.cgi", {"folder": folder, "src": name, "recursive": 1 if recursive else 0})
        if isinstance(d, dict) and d.get("directoryNotEmpty"):
            raise FilesError(200, "not_empty", f"{path} is a folder with content (recursive not asked)")
        return d

    def ren(self, path, newname):
        folder, name = split(path)
        one_name(newname, "the new name")
        return self.call("ren.cgi", {"folder": folder, "src": name, "dst": newname})

    def attr(self, path, hidden=None, readonly=None):
        folder, name = split(path)
        p: dict = {"folder": folder, "src": name}
        if hidden is not None:
            p["hidden"] = 1 if hidden else 0
        if readonly is not None:
            p["readonly"] = 1 if readonly else 0
        return self.call("attr.cgi", p)

    def put(self, path, data, on_progress=None):
        """Upload bytes to an absolute card path (replaces an existing file)."""
        folder, name = split(path)
        tk = token()
        d = self.call("upload_start.cgi", {"token": tk, "folder": folder, "src": name})
        size = int(d.get("chunkSize") or 8192)
        try:
            chunks = max(1, (len(data) + size - 1) // size)
            for i in range(chunks):
                part = bytes(data[i * size:(i + 1) * size])
                if part or i == 0:
                    for attempt in range(3):
                        try:
                            if part:
                                self.call("upload_chunk.cgi", {"token": tk, "chunk": i}, timeout=40, body=part)
                            break
                        except FilesError as e:
                            if e.code != "unreachable" or attempt == 2:
                                raise
                            time.sleep(1.5)
                if on_progress:
                    on_progress(min(len(data), (i + 1) * size), len(data))
            self.call("upload_end.cgi", {"token": tk})
        except BaseException as e:
            try:
                self.call("upload_cancel.cgi", {"token": tk})
            except FilesError as ce:
                if isinstance(e, FilesError):
                    raise FilesError(e.status, e.code, f"{e.message}; then the cancel failed too ({ce}): "
                                                       f"what {path} holds on the card is not known") from e
                raise e  # an interrupt stays an interrupt; the failed cancel rides along as its context
            raise

    def get(self, path, on_progress=None):
        folder, name = split(path)
        tk = token()
        d = self.call("download_start.cgi", {"token": tk, "folder": folder, "src": name})
        size, total = int(d.get("chunkSize") or 2048), int(d.get("fileSize") or 0)
        out = bytearray()
        try:
            for i in range((total + size - 1) // size):
                part = None
                for attempt in range(3):
                    try:
                        part = self.call("download_chunk.cgi", {"token": tk, "chunk": i}, timeout=40)
                        break
                    except FilesError as e:
                        if e.code != "unreachable" or attempt == 2:
                            raise
                        time.sleep(1.5)
                out += base64.b64decode((part or {}).get("data", ""))
                if on_progress:
                    on_progress(len(out), total)
        finally:
            try:
                self.call("download_end.cgi", {"token": tk})
            except FilesError:
                pass
        if len(out) != total:
            raise FilesError(200, "short_read", f"{path}: got {len(out)} of {total} bytes")
        return bytes(out)

    # ---- long operations the card runs by itself ----

    def follow(self, status_route, done=("completed",), failed=("failed", "cancelled"), timeout=900, on_tick=None):
        deadline = time.time() + timeout
        last = None  # the last state handed to on_tick
        before = None  # the status of the poll before this one
        while time.time() < deadline:
            time.sleep(1.0)
            try:
                d = self.call(status_route, timeout=15)
            except FilesError as e:
                if e.code == "unreachable":
                    continue
                raise
            st = str(d.get("status", ""))
            if on_tick and d != last:
                on_tick(d)
                last = d
            if st in done:
                return d
            if st in failed:
                raise FilesError(200, "failed", f"{status_route}: {d.get('error') or st}")
            if st == "idle" and before not in (None, "idle"):
                return d
            before = st
        raise FilesError(0, "timeout", f"{status_route}: not finished after {timeout} s")

    def booster(self):
        return self.call("booster.cgi")


# ---------------------------------------------------------------- the floppy database

def db_search(words, limit=40):
    """(url, hits, shard): entries of the public floppy database whose name holds every word, searched in the
    database's one CSV for the first word's first character (it keeps one per first character). A name
    filed under another character is not searched."""
    words = [w.lower() for w in words if w]
    if not words:
        raise ValueError("db needs at least one word")
    first = words[0][0]
    letter = first if first.isalnum() else "_"
    url = f"{DB_BASE}/db/{letter}.csv"
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=40) as r:
        text = r.read().decode("utf-8", "replace")
    hits = []
    for line in text.splitlines():
        f = [x.strip().strip('"') for x in line.split(";")]
        if len(f) < 6 or not f[0]:
            continue
        if all(w in f[0].lower() for w in words):
            hits.append({"name": f[0], "label": f[4], "path": f[5]})
            if len(hits) >= limit:
                break
    return url, hits, letter


# ---------------------------------------------------------------- verbs

def need(fm):
    v = fm.version()
    if v is None:
        emit("error", error=f"the File Manager is not answering at {fm.host}: launch it from Booster (app 'files')")
        return None
    return v


def opt(rest, name, default=None):
    if name in rest:
        i = rest.index(name)
        if i + 1 < len(rest):
            val = rest[i + 1]
            del rest[i:i + 2]
            return val
    return default


def flag(rest, name):
    if name in rest:
        rest.remove(name)
        return True
    return False


def walk(fm, top, on_listing):
    files = folders = size = 0
    stack = [clean(top)]
    while stack:
        cur = stack.pop()
        entries = fm.ls(cur)
        on_listing(cur, entries)
        for e in entries:
            if e["is_dir"]:
                folders += 1
                stack.append(cur.rstrip("/") + "/" + e["name"])
            else:
                files += 1
                size += e["size"]
    return files, folders, size


def wait_booster(host, seconds=90):
    deadline = time.time() + seconds
    while time.time() < deadline:
        time.sleep(3)
        try:
            req = urllib.request.Request(f"http://{host}/", headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=4) as r:
                if BOOSTER_TITLE in r.read().decode("latin-1"):
                    return True
        except NET_ERRORS:
            pass
    return False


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
    fm = Files(host)
    try:
        if verb == "db":
            url, hits, shard = db_search(rest)
            for h in hits:
                emit("db_hit", **h)
            emit("db", source=url, count=len(hits), words=rest, shard=shard,
                 scope=f"only the database's list for {shard!r} (one list per first character) was searched "
                       f"for names holding every word; names filed under another character were not searched")
            return 0
        if verb in ("rm", "imgrm") and not flag(rest, "--yes"):
            emit("error", error=f"{verb} deletes on the card with no backup; pass --yes to go ahead")
            return 4
        if verb == "fetch" and rest:
            http_url(rest[0])
        if verb == "ren" and len(rest) >= 2:  # these three are checked before the device is asked anything
            one_name(rest[1], "the new name")
        if verb == "imgren" and len(rest) >= 3:
            one_name(rest[2], "the new name")
        if verb == "mkst" and len(rest) >= 2:
            one_name(rest[1], "the image name")
        version = need(fm)
        if version is None:
            return 2
        if verb == "status":
            emit("files", host=host, ok=True, version=version, title=TITLE)
            return 0
        if verb == "ls":
            path = clean(rest[0] if rest else "/")
            emit("listing", path=path, entries=fm.ls(path))
            return 0
        if verb == "tree":
            top = clean(rest[0] if rest else "/")
            files, folders, size = walk(fm, top, lambda p, es: emit("listing", path=p, entries=es))
            emit("tree", path=top, files=files, folders=folders, bytes=size, unlistable=[])
            return 0
        if verb == "get" and len(rest) >= 2:
            data = fm.get(rest[0])
            os.makedirs(os.path.dirname(os.path.abspath(rest[1])), exist_ok=True)
            with open(rest[1], "wb") as f:
                f.write(data)
            emit("transfer", direction="get", remote=clean(rest[0]), local=os.path.abspath(rest[1]), bytes=len(data))
            return 0
        if verb == "put" and len(rest) >= 2:
            mk = flag(rest, "--mkdirs")
            with open(rest[0], "rb") as f:
                data = f.read()
            folder, name = split(rest[1])
            if mk:
                fm.mkdirs(folder)
            existed = fm.exists(rest[1]) is not None
            try:
                fm.put(rest[1], data)
            except FilesError as e:
                # the upload broke (perhaps only its last answer was lost): say what the card lists now
                try:
                    seen, why = fm.exists(rest[1]), None
                except FilesError as le:
                    seen, why = None, str(le)
                emit("error", error=str(e), status=e.status, code=e.code, remote=clean(rest[1]), expected_bytes=len(data),
                     listed_size=seen["size"] if seen else None, listing_error=why,
                     note="the card's copy is not verified: compare listed_size with expected_bytes, or put again")
                return 2 if why and e.code == "unreachable" else 3  # 2 only when the listing could not reach it either
            seen = fm.exists(rest[1])
            ok = bool(seen) and seen["size"] == len(data)
            emit("transfer", direction="put", local=os.path.abspath(rest[0]), remote=clean(rest[1]), bytes=len(data),
                 created=not existed, verified=ok, listed_size=seen["size"] if seen else None)
            return 0 if ok else 3
        if verb == "mkdir" and rest:
            fm.mkdirs(rest[0])
            emit("created", remote=clean(rest[0]))
            return 0
        if verb == "rm" and [x for x in rest if x != "--recursive"]:
            rec = flag(rest, "--recursive")
            fm.rm(rest[0], rec)
            emit("removed", remote=clean(rest[0]), recursive=rec)
            return 0
        if verb == "ren" and len(rest) >= 2:
            fm.ren(rest[0], rest[1])
            emit("moved", remote=clean(rest[0]), to=split(rest[0])[0].rstrip("/") + "/" + rest[1])
            return 0
        if verb == "attr" and rest:
            hid, ro = opt(rest, "--hidden"), opt(rest, "--readonly")
            fm.attr(rest[0], None if hid is None else hid == "1", None if ro is None else ro == "1")
            emit("attr", remote=clean(rest[0]), hidden=hid, readonly=ro)
            return 0
        if verb in ("copy", "move") and len(rest) >= 2:
            folder, name = split(rest[0])
            fm.call(f"{verb}_start.cgi", {"srcFolder": folder, "src": name, "dstFolder": clean(rest[1])})
            d = fm.follow("copy_status.cgi", on_tick=lambda s: emit("progress_card", **{k: s.get(k) for k in
                          ("status", "operation", "percent", "filesDone", "filesTotal", "bytesDone", "bytesTotal")}))
            fm.call("copy_reset.cgi")
            emit("moved" if verb == "move" else "copied", remote=clean(rest[0]), to=clean(rest[1]), status=d.get("status"))
            return 0
        if verb == "imgls" and rest:
            folder, name = split(rest[0])
            inner = clean(rest[1]) if len(rest) > 1 else "/"
            items, meta, offset = [], {}, 0
            for _ in range(400):
                d = fm.call("img_ls.cgi", {"folder": folder, "image": name, "path": inner,
                                           **({"nextItem": offset} if offset else {})})
                page = d.get("items", []) if isinstance(d, dict) else []
                meta = (d.get("meta") or meta) if isinstance(d, dict) else meta
                more = bool(page) and page[-1] == {}
                if more:
                    page = page[:-1]
                items += [{"name": e.get("n", ""), "size": int(e.get("s", 0)), "is_dir": bool(int(e.get("a", 0)) & AM_DIR)}
                          for e in page]
                offset += len(page)
                if not more or not page:
                    break
            emit("image_listing", image=clean(rest[0]), path=inner, entries=items, meta=meta)
            return 0
        if verb == "imgget" and len(rest) >= 3:
            folder, name = split(rest[0])
            fm.call("img_copy_start.cgi", {"folder": folder, "image": name, "srcPath": clean(rest[1]), "dstFolder": clean(rest[2])})
            d = fm.follow("copy_status.cgi")
            fm.call("copy_reset.cgi")
            emit("copied", image=clean(rest[0]), remote=clean(rest[1]), to=clean(rest[2]), status=d.get("status"))
            return 0
        if verb == "imgput" and len(rest) >= 2:
            sfolder, sname = split(rest[0])
            folder, name = split(rest[1])
            fm.call("img_import_start.cgi", {"srcFolder": sfolder, "src": sname, "folder": folder, "image": name,
                                             "dstPath": clean(rest[2]) if len(rest) > 2 else "/"})
            d = fm.follow("copy_status.cgi")
            fm.call("copy_reset.cgi")
            emit("copied", remote=clean(rest[0]), image=clean(rest[1]), status=d.get("status"))
            return 0
        if verb == "imgrm" and len([x for x in rest if x != "--recursive"]) >= 2:
            rec = flag(rest, "--recursive")
            folder, name = split(rest[0])
            fm.call("img_del.cgi", {"folder": folder, "image": name, "srcPath": clean(rest[1]), "recursive": 1 if rec else 0})
            emit("removed", image=clean(rest[0]), remote=clean(rest[1]))
            return 0
        if verb == "imgren" and len(rest) >= 3:
            folder, name = split(rest[0])
            fm.call("img_ren.cgi", {"folder": folder, "image": name, "srcPath": clean(rest[1]), "dst": rest[2].upper()})
            emit("moved", image=clean(rest[0]), remote=clean(rest[1]), to=rest[2].upper())
            return 0
        if verb == "mkst" and len(rest) >= 3:
            label, rw = opt(rest, "--label"), flag(rest, "--rw")
            if rest[2] not in IMAGE_TYPES:
                emit("error", error=f"TYPE is one of {', '.join(IMAGE_TYPES)}")
                return 4
            p = {"folder": clean(rest[0]), "type": rest[2], "name": rest[1], "ext": "st.rw" if rw else "st"}
            if label:
                p["label"] = label[:11]
            d = fm.call("mkst.cgi", p)
            emit("created", remote=clean(rest[0]).rstrip("/") + "/" + str(d.get("file", rest[1])), bytes=d.get("sizeBytes"), kind="image")
            return 0
        if verb == "convert" and rest:
            folder, name = split(rest[0])
            d = fm.call("floppy_convert.cgi", {"folder": folder, "src": name}, timeout=180)
            emit("converted", remote=clean(rest[0]), file=d.get("file"), conversion=d.get("conversion"))
            return 0
        if verb == "stx" and rest:
            folder, name = split(rest[0])
            pre = fm.call("stx_preflight.cgi", {"folder": folder, "name": name}, timeout=120)
            emit("stx_preflight", remote=clean(rest[0]), **{k: pre.get(k) for k in
                 ("verdict", "cylinders", "sides", "sectors", "lossless", "metadata", "dataloss", "standardGeometry")})
            if flag(rest, "--preflight"):
                return 0
            fm.call("stx_convert_start.cgi", {"folder": folder, "name": name})
            d = fm.follow("stx_convert_status.cgi")
            emit("converted", remote=clean(rest[0]), status=d.get("status"), conversion="stx_to_st")
            return 0
        if verb == "unzip" and len(rest) >= 2:
            folder, name = split(rest[0])
            fm.call("unzip_start.cgi", {"folder": folder, "name": name, "dest": clean(rest[1])})
            d = fm.follow("unzip_status.cgi", on_tick=lambda s: emit("progress_card", status=s.get("status"),
                          percent=s.get("percent"), filesDone=s.get("entriesDone"), filesTotal=s.get("entriesTotal")))
            emit("unzipped", remote=clean(rest[0]), to=clean(rest[1]), status=d.get("status"), entries=d.get("entriesDone"))
            return 0
        if verb in ("fetch", "dbget") and len(rest) >= 2:
            url = http_url(rest[0]) if verb == "fetch" else DB_BASE + "/" + rest[0].lstrip("/")
            if len(url) > 256:
                emit("error", error="the device takes URLs of 256 characters at most")
                return 4
            try:
                fm.call("download.cgi", {"folder": clean(rest[1]), "url": url})
                d = fm.follow("download_status.cgi", timeout=600)
            except FilesError as e:  # the device's own error text may echo the URL
                raise FilesError(e.status, e.code, scrub(e.message, url)) from None
            emit("fetched", url=shown_url(url), folder=clean(rest[1]), status=d.get("status"))
            return 0
        if verb == "booster":
            d = fm.booster()
            emit("booster", host=host, status=d.get("status"))
            if "--wait" in rest:
                up = wait_booster(host)
                emit("cartridge", host=host, mode="booster" if up else "offline", version=None,
                     detail="Booster is back" if up else "Booster did not answer within 90 s of the request")
                return 0 if up else 6
            return 0
        print(__doc__)
        return 4
    except ValueError as e:
        emit("error", error=str(e))
        return 4
    except FileNotFoundError as e:
        emit("error", error=str(e))
        return 4
    except FilesError as e:
        emit("error", error=str(e), status=e.status, code=e.code)
        return 2 if e.status == 0 and e.code == "unreachable" else (6 if e.code == "timeout" else 3)
    except NET_ERRORS as e:
        emit("error", error=f"network: {getattr(e, 'reason', e)}")
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
