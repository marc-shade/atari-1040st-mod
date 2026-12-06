#!/usr/bin/python3
"""The bench cameras: one on the Atari's monitor, one on the Roland VS-1680. Live pictures for the mod's Cameras view,
single frames for Read, and the screen watcher's kept events.

  cams.py status                                   each camera: device, present, who feeds it, who holds it
  cams.py shot [--cam atari|roland|both] [--zoom] [--out FILE.jpg]
                                                   one JPEG a camera (the frame a running feed has, else one capture)
  cams.py serve [--cols N] [--rows N] [--mode pixels|cells] [--show both|atari|roland] [--zoom] [--fps N]
                                                   run until told to end; JSON lines on stdout (below)
  cams.py view [--cols N] [--rows N] [--mode M] [--show S] [--zoom 0|1]
                                                   change what a running serve renders (written to its control file)
  cams.py stop                                     end a running serve
  cams.py events [--limit N]                       the screen watcher's kept events, newest last

serve prints {"ev":"cams","state":"running","pid","frames","show","zoom","mode"} first, then for each camera
{"ev":"cam","cam","name","state":"live"|"waiting"|"busy"|"absent"|"error","source":"own"|"watcher"|"viewer"|null,
"detail"} whenever that changes and {"ev":"frame","cam","n","w","h","rgb","cols","rows","cells","source"} for each
new picture (the files are complete before the line; rgb is "" in cells mode, cells is "" in pixels mode), and
{"ev":"cams","state":"stopped","reason","still_closing"} last (still_closing: captures that had not let go of
their camera when serve gave up waiting for them; they are killed).

A V4L2 camera streams to one program at a time. So a camera is read, in this order, from: this worker's own capture
when it runs; the screen watcher's full frame (camera.sh start, the Atari camera only); the terminal viewer's frames
(atari-cams, both cameras); and only then by opening the device. A device another program holds is reported busy
with that program's name, and tried again every 3 s.

Settings (the environment, else ~/.config/atari-1040st/settings.env): ATARI_CAMERA_DEVICE, ROLAND_CAMERA_DEVICE (a
V4L2 device path), ATARI_CAMERA_ZOOM, ROLAND_CAMERA_ZOOM (x0,y0,x1,y1 as fractions of the frame: what --zoom keeps),
ATARI_HOME (shots go to cams/shots under it, the newest 60 kept), ATARI_CAMERA_STATE (the watcher's state folder,
default ~/.local/state/atari-camera), ATARI_CAMERA_WATCHER (the folder of the watcher's camera.sh, default
~/atari-st/camera). ATARI_CAMS_FRAMES (the picture folder) exists for tests.

Exit codes: 0 done, 2 nothing to do it with (no camera answered, no serve running), 3 refused, 4 bad arguments.

Gaps / not covered: the default devices and zoom rectangles are this bench's two RealSense cameras on their current
USB ports and stands; another port or a moved camera needs the settings above. While this worker holds a camera,
the watcher and the viewer cannot open it (and the other way round, unless they share a frame file as above). The
shared frames are as fresh as their writer makes them (the watcher writes its full frame twice a second). Nothing
here reads what a picture shows: that is for whoever looks at the JPEG.
"""
import contextlib
import ctypes
import fcntl
import glob
import io
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

OK, NOTHING, REFUSED, BAD_ARGS = 0, 2, 3, 4
USB = "/dev/v4l/by-path/pci-0000:00:14.0-usb-0:"
FRESH_S = 2.5            # a shared frame older than this is not a live feed
RETRY_S = 3.0            # how often a camera with no feed is tried again
STALL_S = 6.0            # an own capture with no new frame this long is restarted
SHOTS_KEPT = 60
PIXELS_MAX_W = 960
CELL_COLOURS = 32        # 32 colours a picture: at most 1,024 (foreground, background) pairs in a Raster
MODES = ("pixels", "cells")
SHOWS = ("both", "atari", "roland")


class Cam:
    def __init__(self, key, name, dev_key, dev_default, zoom_key, zoom_default):
        self.key, self.name, self.dev_key, self.dev_default = key, name, dev_key, dev_default
        self.zoom_key, self.zoom_default = zoom_key, zoom_default


CAMERAS = (
    Cam("atari", "Atari 1040ST", "ATARI_CAMERA_DEVICE", USB + "1.1:1.0-video-index0", "ATARI_CAMERA_ZOOM", (.236, .31, .792, .995)),
    Cam("roland", "Roland VS-1680", "ROLAND_CAMERA_DEVICE", USB + "5.1:1.0-video-index0", "ROLAND_CAMERA_ZOOM", (.47, .22, .735, .665)),
)


def emit(ev, **fields):
    fields["ev"] = ev
    fields["t"] = round(time.time(), 3)
    sys.stdout.write(json.dumps(fields) + "\n")
    sys.stdout.flush()


def log(text):
    emit("log", text=text)


# ---------------------------------------------------------------- settings and places

def settings_file():
    path = os.path.expanduser("~/.config/atari-1040st/settings.env")
    out = {}
    with contextlib.suppress(OSError):
        with open(path, encoding="utf-8") as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip("'\"")
    return out


_FILE = None


def setting(key, default=None):
    global _FILE
    if os.environ.get(key):
        return os.environ[key]
    if _FILE is None:
        _FILE = settings_file()
    return _FILE.get(key) or default


def atari_home():
    return setting("ATARI_HOME") or os.path.expanduser("~/atari-st")


def shots_dir():
    return os.path.join(atari_home(), "cams", "shots")


def frames_dir():
    if os.environ.get("ATARI_CAMS_FRAMES"):
        return os.environ["ATARI_CAMS_FRAMES"]
    if os.path.isdir("/dev/shm"):
        return f"/dev/shm/atari-cams-{os.getuid()}"
    return os.path.join(atari_home(), "cams", "frames")


def watcher_state():
    return setting("ATARI_CAMERA_STATE") or os.path.expanduser("~/.local/state/atari-camera")


def watcher_scripts():
    """the folder of the watcher's camera.sh: its snapshots link names where the live frames are"""
    return setting("ATARI_CAMERA_WATCHER") or os.path.expanduser("~/atari-st/camera")


def device(cam):
    return setting(cam.dev_key, cam.dev_default)


def parse_zoom(text):
    """'x0,y0,x1,y1' as fractions of the frame -> the tuple, or None when it is not four numbers 0 <= a < b <= 1"""
    try:
        x0, y0, x1, y1 = (float(p) for p in str(text).split(","))
    except ValueError:
        return None
    return (x0, y0, x1, y1) if 0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1 else None


def zoom_box(cam):
    return parse_zoom(setting(cam.zoom_key, "")) or cam.zoom_default


def usb_port(dev):
    """the USB port of a V4L2 device ('1.1', '5.1'), from its by-path name; None when it has none"""
    names = [dev]
    with contextlib.suppress(OSError):
        real = os.path.realpath(dev)
        for link in glob.glob("/dev/v4l/by-path/*"):
            if os.path.realpath(link) == real:
                names.append(link)
    for name in names:
        m = re.search(r"-usb(?:v\d)?-\d+:([0-9.]+):\d+\.\d+-video", name)
        if m:
            return m.group(1)
    return None


# ---------------------------------------------------------------- who has a camera

def holder(dev):
    """the program that has the device open, in words; None when none is seen (another user's is not visible)"""
    try:
        real = os.path.realpath(dev)
    except OSError:
        return None
    for fd in glob.glob("/proc/[0-9]*/fd/*"):
        try:
            if os.readlink(fd) != real:
                continue
        except OSError:
            continue
        pid = int(fd.split("/")[2])
        if pid == os.getpid():
            continue
        return describe_pid(pid)
    return None


def _comm(pid):
    with contextlib.suppress(OSError):
        with open(f"/proc/{pid}/comm", encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    return "?"


def describe_pid(pid):
    words = f"{_comm(pid)} (pid {pid})"
    with contextlib.suppress(OSError, ValueError, IndexError):
        with open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace") as f:
            ppid = int(f.read().rsplit(")", 1)[1].split()[1])
        with open(f"/proc/{ppid}/cmdline", "rb") as f:
            argv = [a.decode(errors="replace") for a in f.read().split(b"\0") if a]
        script = next((os.path.basename(a) for a in argv[1:] if not a.startswith("-")), None)
        parent = script if argv and os.path.basename(argv[0]).startswith("python") and script else os.path.basename(argv[0])
        words += f", started by {parent}"
    return words


# ---------------------------------------------------------------- frames other programs already write

def shared_candidates(cam, own_dir=None):
    """(source, path) pairs a live frame of this camera may be read from, best first"""
    out = []
    if own_dir:
        out.append(("own", os.path.join(own_dir, cam.key + ".jpg")))
    if cam.key == "atari":
        link = os.path.join(watcher_scripts(), "snapshots")
        if os.path.islink(link):
            out.append(("watcher", os.path.join(os.path.dirname(os.path.realpath(link)), "full.jpg")))
        if os.environ.get("XDG_RUNTIME_DIR"):
            out.append(("watcher", os.path.join(os.environ["XDG_RUNTIME_DIR"], "atari-camera", "full.jpg")))
    port = usb_port(device(cam))
    if port:
        for tmp in dict.fromkeys((tempfile.gettempdir(), "/tmp")):
            for path in sorted(glob.glob(os.path.join(tmp, "atari-cams-*", port + ".jpg"))):
                out.append(("viewer", path))
    return out


def fresh_shared(cam, own_dir=None, now=None):
    """-> (source, path, mtime_ns) of the newest frame fresh enough to be a live feed, or None"""
    now = time.time() if now is None else now
    best = None
    for source, path in shared_candidates(cam, own_dir):
        try:
            st = os.stat(path)
        except OSError:
            continue
        if st.st_size and now - st.st_mtime <= FRESH_S and (best is None or st.st_mtime_ns > best[2]):
            best = (source, path, st.st_mtime_ns)
    return best


def read_jpeg(path):
    """-> a PIL RGB image, or None when the file is gone or not a whole picture yet"""
    from PIL import Image
    try:
        with open(path, "rb") as f:
            data = f.read()
        with Image.open(io.BytesIO(data)) as im:
            return im.convert("RGB")
    except (OSError, ValueError, SyntaxError):
        return None


def crop(im, box):
    x0, y0, x1, y1 = box
    return im.crop((int(x0 * im.width), int(y0 * im.height), max(int(x0 * im.width) + 1, int(x1 * im.width)),
                    max(int(y0 * im.height) + 1, int(y1 * im.height))))


# ---------------------------------------------------------------- capture

def _die_with_parent(parent):
    def setup():
        with contextlib.suppress(OSError, AttributeError):
            ctypes.CDLL(None, use_errno=True).prctl(1, int(signal.SIGKILL), 0, 0, 0)   # PR_SET_PDEATHSIG
        if os.getppid() != parent:
            os._exit(1)
    return setup


def capture_argv(dev, out, fps):
    return ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-f", "v4l2", "-input_format", "yuyv422",
            "-framerate", "15", "-video_size", "1280x720", "-i", dev, "-an", "-vf", f"fps={fps}", "-threads", "1",
            "-q:v", "3", "-f", "image2", "-update", "1", "-atomic_writing", "1", out]


SETTLE_FRAMES = 52   # at 15 a second: the cameras' auto exposure needs about 3.5 s (measured 2026-12-06: the
                     # VS-1680 camera's fifth frame is black, its mean brightness level from 3.5 s on)


def one_frame(dev, out, timeout=20.0):
    """one JPEG from the device, taken once the exposure has settled; -> None, or why not in words"""
    argv = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-f", "v4l2", "-input_format", "yuyv422",
            "-framerate", "15", "-video_size", "1280x720", "-i", dev, "-an", "-vf", rf"select=gte(n\,{SETTLE_FRAMES})", "-frames:v", "1",
            "-q:v", "2", out]
    try:
        r = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        return "ffmpeg is not installed"
    except subprocess.TimeoutExpired:
        return f"the camera gave no frame in {timeout:.0f} s"
    if r.returncode != 0 or not os.path.exists(out):
        return capture_error(dev, r.stderr)
    return None


def capture_error(dev, stderr):
    last = (stderr.strip().splitlines() or ["ffmpeg ended without a word"])[-1].replace(dev, "the camera")
    if "busy" in last.lower():
        who = holder(dev)
        return f"held by {who}" if who else "held by another program (not one of this user's)"
    return last[:200]


# ---------------------------------------------------------------- pictures for the pane

def fit(w, h, cols, rows):
    """the cell grid for a w x h picture inside cols x rows, a cell twice as tall as wide"""
    c = max(1, min(cols, 512))
    r = max(1, round(c * h / w / 2))
    if r > rows:
        r = max(1, rows)
        c = max(1, min(c, round(r * 2 * w / h)))
    return c, r


def cells_for(im, cols, rows, cache):
    """half blocks: the picture as cols x (2 * rows) points in CELL_COLOURS colours, two a cell"""
    from PIL import Image
    import emu
    small = im.resize((cols, rows * 2), Image.Resampling.BILINEAR).quantize(CELL_COLOURS, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    pal = small.getpalette()[:CELL_COLOURS * 3]
    colours = [pal[i] << 16 | pal[i + 1] << 8 | pal[i + 2] for i in range(0, len(pal), 3)]
    return emu.render_cells(emu.Screen(1, cols, rows * 2, small.tobytes(), colours), cols, rows, "half", cache)


def publish(path, data):
    tmp = os.path.join(os.path.dirname(path), "." + os.path.basename(path) + ".tmp")
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)


DYING = []          # [ffmpeg process, when to kill it]: captures close() ended and reap() has not collected yet
KILL_AFTER_S = 2.0
END_WAIT_S = 4.0     # how long serve waits at its end for the captures to let go of the cameras


def reap():
    """collect the captures close() ended, killing one that ignored its SIGTERM; never waits"""
    for item in DYING[:]:
        p, kill_at = item
        if p.poll() is None:
            if kill_at is not None and time.monotonic() >= kill_at:
                p.kill()
                item[1] = None
            continue
        with contextlib.suppress(OSError):
            p.stderr.close()
        DYING.remove(item)


class Feed:
    """one camera inside serve"""

    def __init__(self, cam, frames, fps):
        self.cam, self.frames, self.fps = cam, frames, fps
        self.dev = device(cam)
        self.own = os.path.join(frames, cam.key + ".jpg")
        self.proc = None
        self.started = 0.0
        self.retry = 0.0
        self.stamp = None
        self.n = 0
        self.said = None
        self.cache = {}
        self.rendered = None

    def say(self, state, source=None, detail=""):
        now = (state, source, detail)
        if now != self.said:
            self.said = now
            emit("cam", cam=self.cam.key, name=self.cam.name, state=state, source=source, detail=detail)

    def close(self):
        """end the own capture without waiting for it: a camera can take seconds to let go of its stream, and the
        loop must keep serving the other one and hear a stop meanwhile. reap() finishes the job."""
        p, self.proc = self.proc, None
        if p:
            if p.poll() is None:
                p.terminate()
            DYING.append([p, time.monotonic() + KILL_AFTER_S])
        with contextlib.suppress(OSError):
            os.unlink(self.own)

    def open(self, now):
        with contextlib.suppress(OSError):
            os.unlink(self.own)
        try:
            self.proc = subprocess.Popen(capture_argv(self.dev, self.own, self.fps), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                         stderr=subprocess.PIPE, text=True, preexec_fn=_die_with_parent(os.getpid()))
        except OSError as e:
            self.retry = now + RETRY_S
            return self.say("error", None, f"cannot start ffmpeg: {e.strerror}")
        os.set_blocking(self.proc.stderr.fileno(), False)
        self.started = now

    def source(self, now):
        """-> (source, path, stamp) of the frame to show now, or None; starts, restarts or ends the own capture"""
        other = fresh_shared(self.cam)
        if other and self.proc is None:
            return other
        if self.proc is not None:
            if self.proc.poll() is not None:
                why = capture_error(self.dev, self.proc.stderr.read() or "")
                self.close()
                self.retry = now + RETRY_S
                self.say("busy" if why.startswith("held by") else "error", None, why)
                return other
            got = fresh_shared(self.cam, self.frames)
            if got and got[0] == "own":
                return got
            if now - self.started > STALL_S:
                self.close()
                self.retry = now + RETRY_S
                self.say("error", None, f"the camera gave no frame in {STALL_S:.0f} s; trying again")
            return other
        if now < self.retry:
            return None
        if not os.path.exists(self.dev):
            self.retry = now + RETRY_S
            self.say("absent", None, f"{self.dev} is not there (unplugged, or another USB port: set {self.cam.dev_key})")
            return None
        self.open(now)
        if self.proc is not None and self.said is None:
            self.say("waiting", "own", "opening the camera")
        return None

    def tick(self, now, view):
        got = self.source(now)
        if not got:
            return
        source, path, stamp = got
        want = (stamp, path, view["mode"], view["cols"], view["rows"], view["zoom"])
        if want == self.rendered:
            return
        im = read_jpeg(path)
        if im is None:
            return
        self.rendered = want
        if view["zoom"]:
            im = crop(im, zoom_box(self.cam))
        from PIL import Image
        rgb = cells = ""
        cols = rows = 0
        if view["mode"] == "pixels":
            if im.width > PIXELS_MAX_W:
                im = im.resize((PIXELS_MAX_W, max(1, round(im.height * PIXELS_MAX_W / im.width))), Image.Resampling.BILINEAR)
            rgb = os.path.join(self.frames, f"{self.cam.key}-{im.width}x{im.height}.rgb")
            publish(rgb, im.tobytes())
        else:
            cols, rows = fit(im.width, im.height, view["cols"], view["rows"])
            cells = os.path.join(self.frames, f"{self.cam.key}-cells-{cols}x{rows}.bin")
            publish(cells, cells_for(im, cols, rows, self.cache))
        self.n += 1
        self.say("live", source, "")
        emit("frame", cam=self.cam.key, n=self.n, w=im.width, h=im.height, rgb=rgb, cols=cols, rows=rows, cells=cells, source=source)


# ---------------------------------------------------------------- serve

def make_frames(path):
    import emu
    os.makedirs(os.path.dirname(path), exist_ok=True)
    emu.make_frames_dir(path)


def read_view(path, view):
    with contextlib.suppress(OSError, ValueError):
        with open(path, encoding="utf-8") as f:
            got = json.load(f)
        for k in ("cols", "rows"):
            if isinstance(got.get(k), int) and 1 <= got[k] <= 512:
                view[k] = got[k]
        if got.get("mode") in MODES:
            view["mode"] = got["mode"]
        if got.get("show") in SHOWS:
            view["show"] = got["show"]
        if isinstance(got.get("zoom"), bool):
            view["zoom"] = got["zoom"]


def serve(o):
    frames = frames_dir()
    try:
        make_frames(frames)
    except OSError as e:
        emit("error", error=f"the picture folder {frames}: {e.strerror or e}")
        return REFUSED
    lock = open(os.path.join(frames, "serve.lock"), "a+")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock.seek(0)
        emit("error", error=f"the cameras are already being served (pid {lock.read().strip() or '?'}): cams.py stop first")
        return NOTHING
    lock.seek(0)
    lock.truncate()
    lock.write(str(os.getpid()))
    lock.flush()
    view = {"cols": o["cols"], "rows": o["rows"], "mode": o["mode"], "show": o["show"], "zoom": o["zoom"]}
    control = os.path.join(frames, "view.json")
    with contextlib.suppress(OSError):
        os.unlink(control)
    feeds = {c.key: Feed(c, frames, o["fps"]) for c in CAMERAS}
    ending = []
    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sig, lambda s, _f: ending.append(signal.Signals(s).name))
    parent = os.getppid()
    emit("cams", state="running", pid=os.getpid(), frames=frames, **view)
    seen = None
    reason = "stop"
    try:
        while not ending:
            if os.getppid() != parent:
                reason = "the program that started it ended"
                break
            with contextlib.suppress(OSError):
                m = os.stat(control).st_mtime_ns
                if m != seen:
                    seen = m
                    read_view(control, view)
            reap()
            now = time.monotonic()
            for key, feed in feeds.items():
                if view["show"] in ("both", key):
                    feed.tick(now, view)
                elif feed.proc is not None or feed.said is not None:
                    feed.close()
                    feed.said = feed.rendered = None
            time.sleep(0.1)
    finally:
        for feed in feeds.values():
            feed.close()
        # the cameras are free once their captures are gone: give them a moment, then say which are not
        until = time.monotonic() + END_WAIT_S
        while DYING and time.monotonic() < until:
            reap()
            time.sleep(0.05)
        held = len(DYING)
        for p, _at in DYING:
            with contextlib.suppress(OSError):
                p.kill()
        import emu
        emu.remove_frames_dir(frames)
        emit("cams", state="stopped", reason=reason if not ending else "stop", still_closing=held)
    return OK


def serve_pid():
    """the pid of a running serve, or None"""
    path = os.path.join(frames_dir(), "serve.lock")
    try:
        with open(path, "a+") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                lock.seek(0)
                return int(lock.read().strip() or 0) or None
    except (OSError, ValueError):
        pass
    return None


def verb_view(o):
    pid = serve_pid()
    if not pid:
        emit("error", error="no camera feed is running (cams.py serve, or /atari cam start)")
        return NOTHING
    control = os.path.join(frames_dir(), "view.json")
    now = {}
    read_view(control, now)
    for k in ("cols", "rows", "mode", "show", "zoom"):
        if o.get(k) is not None:
            now[k] = o[k]
    publish(control, json.dumps(now).encode())
    emit("cams_view", ok=True, **now)
    return OK


def verb_stop():
    pid = serve_pid()
    if not pid:
        emit("cams", state="none")
        log("no camera feed is running")
        return OK
    os.kill(pid, signal.SIGTERM)
    for _ in range(50):
        if not serve_pid():
            break
        time.sleep(0.1)
    emit("cams", state="stopped" if not serve_pid() else "stopping", pid=pid)
    log(f"camera feed (pid {pid}) {'ended' if not serve_pid() else 'was asked to end'}")
    return OK


# ---------------------------------------------------------------- status, shot, events

def cam_report(cam):
    dev = device(cam)
    present = os.path.exists(dev)
    got = fresh_shared(cam, frames_dir())
    who = holder(dev) if present else None
    state = "live" if got else "absent" if not present else "busy" if who else "free"
    return {"cam": cam.key, "name": cam.name, "device": dev, "present": present, "state": state, "source": got[0] if got else None,
            "frame": got[1] if got else None, "age_s": round(time.time() - got[2] / 1e9, 2) if got else None, "holder": who,
            "zoom": list(zoom_box(cam))}


def verb_status():
    pid = serve_pid()
    emit("cams", state="running" if pid else "none", pid=pid, frames=frames_dir())
    log(f"camera feed of the mod: {'running (pid %d)' % pid if pid else 'not running (/atari cam start)'}")
    for cam in CAMERAS:
        r = cam_report(cam)
        emit("cam", **r)
        if r["state"] == "live":
            words = f"live from {SOURCE_WORDS[r['source']]}, last frame {r['age_s']} s ago" + (f"; device held by {r['holder']}" if r["holder"] else "")
        elif r["state"] == "absent":
            words = f"no device at {r['device']} (unplugged, or another USB port: set {cam.dev_key})"
        elif r["state"] == "busy":
            words = f"held by {r['holder']}, which shares no frame file this worker knows"
        else:
            words = "free: nothing reads it now"
        log(f"{cam.name} camera: {words}")
    with contextlib.suppress(OSError, ValueError):
        with open(os.path.join(watcher_state(), "health.json"), encoding="utf-8") as f:
            h = json.load(f)
        log(f"screen watcher: last health report {h.get('time', '?')}, camera {h.get('camera', '?')}, newest event {h.get('newest_event', '?')}")
    return OK


SOURCE_WORDS = {"own": "the mod's own capture", "watcher": "the screen watcher's frame (camera.sh)", "viewer": "the terminal viewer's frame (atari-cams)"}


def prune(folder, keep):
    files = sorted(glob.glob(os.path.join(folder, "*.jpg")), key=os.path.getmtime)
    for path in files[:max(0, len(files) - keep)]:
        with contextlib.suppress(OSError):
            os.unlink(path)


def verb_shot(o):
    keys = [c.key for c in CAMERAS] if o["cam"] == "both" else [o["cam"]]
    if o.get("out") and len(keys) != 1:
        emit("error", error="--out names one file: give --cam atari or --cam roland with it")
        return BAD_ARGS
    folder = shots_dir()
    os.makedirs(folder, exist_ok=True)
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    def take(cam):
        """-> (picture, source, why not): the frame a feed already has, else one capture of its own"""
        got = fresh_shared(cam, frames_dir())
        im = read_jpeg(got[1]) if got else None
        if im is not None:
            return im, got[0], None
        dev = device(cam)
        if not os.path.exists(dev):
            return None, None, f"no device at {dev} (unplugged, or another USB port: set {cam.dev_key})"
        with tempfile.TemporaryDirectory(prefix="atari-shot-") as tmp:
            raw = os.path.join(tmp, "frame.jpg")
            why = one_frame(dev, raw)
            if why is not None:
                return None, None, why
            im = read_jpeg(raw)
            return (im, "one capture", None) if im is not None else (None, None, "the camera's frame did not decode")

    # two cameras are two devices: their captures (a few seconds each, for the exposure) run side by side
    import concurrent.futures
    wanted = [cam for cam in CAMERAS if cam.key in keys]
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(wanted)) as pool:
        taken = list(pool.map(take, wanted))
    done = 0
    for cam, (im, source, why) in zip(wanted, taken):
        out = o.get("out") or os.path.join(folder, f"{stamp}-{cam.key}{'-zoom' if o['zoom'] else ''}.jpg")
        if im is None:
            emit("cam_shot", cam=cam.key, ok=False, error=why)
            log(f"{cam.name} camera: no picture: {why}")
            continue
        if o["zoom"]:
            im = crop(im, zoom_box(cam))
        im.save(out, "JPEG", quality=92)
        done += 1
        emit("cam_shot", cam=cam.key, ok=True, jpg=out, w=im.width, h=im.height, source=source, zoom=o["zoom"])
        log(f"{cam.name} camera: {out} ({im.width} x {im.height}, from {SOURCE_WORDS.get(source, source)}{', zoomed' if o['zoom'] else ''})")
    if not o.get("out"):
        prune(folder, SHOTS_KEPT)
    return OK if done == len(keys) else NOTHING


def verb_events(o):
    folder = os.path.join(watcher_state(), "events")
    dirs = sorted(d for d in glob.glob(os.path.join(folder, "[0-9]" * 10)) if os.path.isdir(d))[-o["limit"]:]
    if not dirs:
        emit("cam_events", count=0, folder=folder)
        log(f"the screen watcher has kept no event in {folder} (it is started per session: camera.sh start)")
        return OK
    for d in dirs:
        try:
            with open(os.path.join(d, "event.json"), encoding="utf-8") as f:
                meta = json.load(f)
        except (OSError, ValueError):
            continue
        pics = [p for p in (os.path.join(d, n) for n in ("before.jpg", "after.jpg")) if os.path.exists(p)]
        emit("cam_event", sequence=meta.get("sequence"), event=meta.get("event"), time=meta.get("time"), previous=meta.get("previous"),
             observed=meta.get("observed"), pictures=pics)
        log(f"{meta.get('sequence')}  {meta.get('time')}  {meta.get('event')}: {meta.get('previous')} -> {meta.get('observed')}  {' '.join(pics)}")
    emit("cam_events", count=len(dirs), folder=folder)
    return OK


# ---------------------------------------------------------------- the command line

class BadArgs(Exception):
    pass


def parse(args, spec):
    """spec: {'--name': (key, kind)} with kind int | str | flag | bool01; -> dict"""
    out = {}
    i = 0
    while i < len(args):
        a = args[i]
        if a not in spec:
            raise BadArgs(f"unknown argument {a}")
        key, kind = spec[a]
        if kind == "flag":
            out[key] = True
            i += 1
            continue
        if i + 1 >= len(args):
            raise BadArgs(f"{a} needs a value")
        val = args[i + 1]
        if kind == "int":
            if not re.fullmatch(r"\d{1,4}", val):
                raise BadArgs(f"{a} takes a whole number")
            out[key] = int(val)
        elif kind == "bool01":
            if val not in ("0", "1"):
                raise BadArgs(f"{a} takes 0 or 1")
            out[key] = val == "1"
        else:
            out[key] = val
        i += 2
    return out


def checked(o):
    if o.get("mode") is not None and o["mode"] not in MODES:
        raise BadArgs("--mode is pixels or cells")
    if o.get("show") is not None and o["show"] not in SHOWS:
        raise BadArgs("--show is both, atari or roland")
    if o.get("cam") is not None and o["cam"] not in SHOWS:
        raise BadArgs("--cam is both, atari or roland")
    for k, lo, hi in (("cols", 10, 512), ("rows", 4, 256), ("fps", 1, 15), ("limit", 1, 200)):
        if o.get(k) is not None and not lo <= o[k] <= hi:
            raise BadArgs(f"--{k} is {lo} to {hi}")
    return o


VIEW_SPEC = {"--cols": ("cols", "int"), "--rows": ("rows", "int"), "--mode": ("mode", "str"), "--show": ("show", "str")}


def main(argv):
    verb, rest = (argv[0] if argv else ""), argv[1:]
    try:
        if verb == "status" and not rest:
            return verb_status()
        if verb == "stop" and not rest:
            return verb_stop()
        if verb == "shot":
            o = checked(parse(rest, {"--cam": ("cam", "str"), "--zoom": ("zoom", "flag"), "--out": ("out", "str")}))
            return verb_shot({"cam": o.get("cam", "both"), "zoom": o.get("zoom", False), "out": o.get("out")})
        if verb == "serve":
            o = checked(parse(rest, {**VIEW_SPEC, "--zoom": ("zoom", "flag"), "--fps": ("fps", "int")}))
            return serve({"cols": o.get("cols", 80), "rows": o.get("rows", 24), "mode": o.get("mode", "cells"), "show": o.get("show", "both"),
                          "zoom": o.get("zoom", False), "fps": o.get("fps", 4)})
        if verb == "view":
            return verb_view(checked(parse(rest, {**VIEW_SPEC, "--zoom": ("zoom", "bool01")})))
        if verb == "events":
            return verb_events({"limit": checked(parse(rest, {"--limit": ("limit", "int")})).get("limit", 12)})
    except BadArgs as e:
        emit("error", error=f"cams.py {verb}: {e}")
        return BAD_ARGS
    emit("error", error="cams.py: status | shot | serve | view | stop | events (see the file's first lines)")
    return BAD_ARGS


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
