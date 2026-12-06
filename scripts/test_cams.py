"""Tests of scripts/cams.py without a camera: the cell grid, zoom boxes, the USB port of a device name, which
frame file counts as a live feed, who holds a device, shots from a frame a feed already has, the watcher's events,
arguments and exit codes, and `cams.py serve` end to end over a frame file another program keeps fresh (the terminal
viewer's place), with a view change and a stop.

Gaps / not covered: no V4L2 device is opened here, so ffmpeg's capture, the settle time of the exposure, a busy
device's error text and the restart of a stalled capture are not exercised (they were run by hand against the two
bench cameras on 2026-12-06; hooks/cams.test.tsx replays what the worker printed then). The pictures are synthetic."""
import contextlib
import io
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cams  # noqa: E402

from PIL import Image  # noqa: E402

ATARI, ROLAND = cams.CAMERAS
# device names no real camera has: port 9.9 and 9.8, so a viewer running on this host is never read by a test
DEV_A = "/nonexistent/pci-0000:00:14.0-usb-0:9.9:1.0-video-index0"
DEV_R = "/nonexistent/pci-0000:00:14.0-usb-0:9.8:1.0-video-index0"


@contextlib.contextmanager
def env(values):
    old = {k: os.environ.get(k) for k in values}
    os.environ.update({k: v for k, v in values.items() if v is not None})
    for k, v in values.items():
        if v is None:
            os.environ.pop(k, None)
    try:
        yield
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def run_main(*args):
    """cams.main([*args]) -> (exit code, [events])"""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = cams.main(list(args))
    return code, [json.loads(line) for line in out.getvalue().splitlines()]


def jpeg(path, w=640, h=480, colour=(200, 40, 40)):
    im = Image.new("RGB", (w, h), colour)
    # a lighter quarter, so a crop of the picture is not the picture
    im.paste((250, 250, 250), (0, 0, w // 2, h // 2))
    tmp = path + ".part"
    im.save(tmp, "JPEG", quality=90)
    os.replace(tmp, path)


class Bench(unittest.TestCase):
    """a temp HOME with no settings file, no watcher and no viewer; the cameras named DEV_A and DEV_R"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="cams-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "home")
        self.frames = os.path.join(self.tmp, "frames")
        self.viewer = os.path.join(self.tmp, "t", "atari-cams-test")
        os.makedirs(self.viewer)
        os.makedirs(self.frames, mode=0o700)     # serve refuses a picture folder others can write
        self.values = {
            "HOME": self.home, "ATARI_HOME": os.path.join(self.home, "atari-st"), "ATARI_CAMS_FRAMES": self.frames,
            "ATARI_CAMERA_DEVICE": DEV_A, "ROLAND_CAMERA_DEVICE": DEV_R, "ATARI_CAMERA_ZOOM": None, "ROLAND_CAMERA_ZOOM": None,
            "ATARI_CAMERA_WATCHER": os.path.join(self.tmp, "watcher"), "ATARI_CAMERA_STATE": os.path.join(self.tmp, "watcher-state"),
            "XDG_RUNTIME_DIR": os.path.join(self.tmp, "run"), "TMPDIR": os.path.join(self.tmp, "t"),
        }
        ctx = env(self.values)
        ctx.__enter__()
        self.addCleanup(ctx.__exit__, None, None, None)
        old_file, old_tmp = cams._FILE, tempfile.tempdir
        cams._FILE, tempfile.tempdir = {}, None
        self.addCleanup(lambda: (setattr(cams, "_FILE", old_file), setattr(tempfile, "tempdir", old_tmp)))


class Geometry(unittest.TestCase):
    def test_fit_keeps_the_shape_in_cells_twice_as_tall_as_wide(self):
        self.assertEqual(cams.fit(960, 540, 108, 32), (108, 30))
        self.assertEqual(cams.fit(960, 540, 80, 24), (80, 22))
        # the height is the limit: fewer columns, the same shape
        self.assertEqual(cams.fit(711, 493, 108, 32), (92, 32))
        self.assertEqual(cams.fit(960, 540, 108, 10), (36, 10))
        self.assertEqual(cams.fit(640, 480, 1, 1), (1, 1))

    def test_parse_zoom_takes_four_ordered_fractions_only(self):
        self.assertEqual(cams.parse_zoom("0.1,0.2,0.9,0.8"), (0.1, 0.2, 0.9, 0.8))
        for bad in ("", "1,2,3", "a,b,c,d", "0.5,0.2,0.4,0.8", "0,0,1.2,1", "0.2,0.9,0.8,0.3", "0,0,0,1"):
            self.assertIsNone(cams.parse_zoom(bad), bad)

    def test_crop_cuts_the_box_and_never_to_nothing(self):
        im = Image.new("RGB", (1000, 500))
        self.assertEqual(cams.crop(im, (0.25, 0.5, 0.75, 1.0)).size, (500, 250))
        self.assertEqual(cams.crop(im, (0.5, 0.5, 0.5001, 0.5001)).size, (1, 1))

    def test_usb_port_reads_the_port_of_a_by_path_name(self):
        self.assertEqual(cams.usb_port(DEV_A), "9.9")
        self.assertEqual(cams.usb_port("/dev/v4l/by-path/pci-0000:00:14.0-usbv2-0:5.1:1.0-video-index0"), "5.1")
        self.assertIsNone(cams.usb_port("/nonexistent/video77"))

    def test_cells_are_twelve_bytes_a_cell(self):
        im = Image.new("RGB", (640, 480), (10, 200, 30))
        data = cams.cells_for(im, 40, 15, {})
        self.assertEqual(len(data), 40 * 15 * 12)
        self.assertEqual(len(cams.cells_for(im, 7, 3, {})), 7 * 3 * 12)


class Zoom(Bench):
    def test_a_set_zoom_wins_and_a_wrong_one_falls_back_to_the_camera_s_own(self):
        self.assertEqual(cams.zoom_box(ROLAND), ROLAND.zoom_default)
        with env({"ROLAND_CAMERA_ZOOM": "0.1,0.1,0.5,0.5"}):
            self.assertEqual(cams.zoom_box(ROLAND), (0.1, 0.1, 0.5, 0.5))
        with env({"ROLAND_CAMERA_ZOOM": "0.9,0.1,0.5,0.5"}):
            self.assertEqual(cams.zoom_box(ROLAND), ROLAND.zoom_default)


class Sharing(Bench):
    def test_the_viewer_s_frame_is_found_by_the_camera_s_port_and_only_while_fresh(self):
        self.assertIsNone(cams.fresh_shared(ATARI))
        path = os.path.join(self.viewer, "9.9.jpg")
        jpeg(path)
        got = cams.fresh_shared(ATARI)
        self.assertEqual(got[:2], ("viewer", path))
        # the other camera has another port
        self.assertIsNone(cams.fresh_shared(ROLAND))
        # older than a live feed's frame can be
        self.assertIsNone(cams.fresh_shared(ATARI, now=time.time() + cams.FRESH_S + 1))
        # an empty file is a frame being written
        open(path, "w").close()
        self.assertIsNone(cams.fresh_shared(ATARI))

    def test_the_watcher_s_frame_is_beside_what_its_snapshots_link_names(self):
        live = os.path.join(self.tmp, "run", "atari-camera")
        os.makedirs(os.path.join(live, "snapshots"))
        os.makedirs(self.values["ATARI_CAMERA_WATCHER"])
        os.symlink(os.path.join(live, "snapshots"), os.path.join(self.values["ATARI_CAMERA_WATCHER"], "snapshots"))
        jpeg(os.path.join(live, "full.jpg"))
        self.assertEqual(cams.fresh_shared(ATARI)[:2], ("watcher", os.path.join(live, "full.jpg")))
        # the watcher watches the Atari's monitor only
        self.assertIsNone(cams.fresh_shared(ROLAND))

    def test_the_newest_fresh_frame_wins_and_the_mod_s_own_is_one_of_them(self):
        viewer = os.path.join(self.viewer, "9.9.jpg")
        own = os.path.join(self.frames, "atari.jpg")
        jpeg(viewer)
        jpeg(own)
        os.utime(viewer, ns=(time.time_ns() - 1_000_000_000, time.time_ns() - 1_000_000_000))
        self.assertEqual(cams.fresh_shared(ATARI, self.frames)[:2], ("own", own))
        # without the mod's folder named, its frame is not a candidate
        self.assertEqual(cams.fresh_shared(ATARI)[:2], ("viewer", viewer))

    def test_a_half_written_jpeg_is_no_picture(self):
        path = os.path.join(self.tmp, "x.jpg")
        jpeg(path)
        self.assertEqual(cams.read_jpeg(path).size, (640, 480))
        with open(path, "rb") as f:
            head = f.read(40)
        with open(path, "wb") as f:
            f.write(head)
        self.assertIsNone(cams.read_jpeg(path))
        self.assertIsNone(cams.read_jpeg(os.path.join(self.tmp, "gone.jpg")))

    def test_holder_names_the_program_that_has_the_device_open(self):
        path = os.path.join(self.tmp, "device")
        open(path, "w").close()
        self.assertIsNone(cams.holder(path))
        with open(path) as f:
            p = subprocess.Popen(["sleep", "30"], stdin=f)
        try:
            for _ in range(50):
                if cams.holder(path):
                    break
                time.sleep(0.05)
            self.assertRegex(cams.holder(path), rf"^sleep \(pid {p.pid}\), started by ")
        finally:
            p.kill()
            p.wait()

    def test_publish_replaces_the_file_whole(self):
        path = os.path.join(self.tmp, "p.bin")
        cams.publish(path, b"one")
        cams.publish(path, b"second")
        with open(path, "rb") as f:
            self.assertEqual(f.read(), b"second")
        self.assertEqual(os.listdir(self.tmp).count(".p.bin.tmp"), 0)


class Shots(Bench):
    def test_a_shot_is_the_frame_a_feed_already_has_and_zoom_cuts_the_camera_s_box(self):
        jpeg(os.path.join(self.viewer, "9.9.jpg"))
        code, events = run_main("shot", "--cam", "atari")
        self.assertEqual(code, cams.OK)
        shot = next(e for e in events if e["ev"] == "cam_shot")
        self.assertEqual((shot["ok"], shot["w"], shot["h"], shot["source"], shot["zoom"]), (True, 640, 480, "viewer", False))
        self.assertTrue(shot["jpg"].startswith(os.path.join(self.home, "atari-st", "cams", "shots") + os.sep))
        self.assertEqual(Image.open(shot["jpg"]).size, (640, 480))
        out = os.path.join(self.tmp, "zoomed.jpg")
        code, events = run_main("shot", "--cam", "atari", "--zoom", "--out", out)
        self.assertEqual(code, cams.OK)
        x0, y0, x1, y1 = ATARI.zoom_default
        self.assertEqual(Image.open(out).size, (int(x1 * 640) - int(x0 * 640), int(y1 * 480) - int(y0 * 480)))
        self.assertIn("zoomed", next(e for e in events if e["ev"] == "log")["text"])

    def test_a_camera_that_is_not_there_gives_no_picture_and_says_which_setting_names_it(self):
        code, events = run_main("shot", "--cam", "roland")
        self.assertEqual(code, cams.NOTHING)
        shot = next(e for e in events if e["ev"] == "cam_shot")
        self.assertFalse(shot["ok"])
        self.assertIn(f"no device at {DEV_R}", shot["error"])
        self.assertIn("ROLAND_CAMERA_DEVICE", shot["error"])
        self.assertEqual(os.listdir(os.path.join(self.home, "atari-st", "cams", "shots")), [])

    def test_one_camera_of_two_missing_is_not_a_whole_shot(self):
        jpeg(os.path.join(self.viewer, "9.9.jpg"))
        code, events = run_main("shot")
        self.assertEqual(code, cams.NOTHING)
        self.assertEqual([(e["cam"], e["ok"]) for e in events if e["ev"] == "cam_shot"], [("atari", True), ("roland", False)])

    def test_out_names_one_file(self):
        code, events = run_main("shot", "--out", os.path.join(self.tmp, "both.jpg"))
        self.assertEqual(code, cams.BAD_ARGS)
        self.assertIn("--out names one file", events[0]["error"])

    def test_old_shots_are_pruned_to_the_newest(self):
        folder = os.path.join(self.tmp, "shots")
        os.makedirs(folder)
        for i in range(6):
            path = os.path.join(folder, f"{i}.jpg")
            open(path, "w").close()
            os.utime(path, (1000 + i, 1000 + i))
        cams.prune(folder, 2)
        self.assertEqual(sorted(os.listdir(folder)), ["4.jpg", "5.jpg"])


class Events(Bench):
    def event(self, seq, name, **more):
        d = os.path.join(self.values["ATARI_CAMERA_STATE"], "events", f"{seq:010d}")
        os.makedirs(d)
        with open(os.path.join(d, "event.json"), "w") as f:
            json.dump({"sequence": seq, "event": name, "time": f"2026-12-06T10:00:{seq:02d}Z", "previous": "desktop", "observed": "dialog", **more}, f)
        return d

    def test_no_event_says_where_it_looked(self):
        code, events = run_main("events")
        self.assertEqual(code, cams.OK)
        self.assertEqual(events[0]["count"], 0)
        self.assertIn(os.path.join(self.values["ATARI_CAMERA_STATE"], "events"), events[1]["text"])

    def test_the_last_events_come_oldest_first_with_the_pictures_that_exist(self):
        for seq in (1, 2, 3):
            d = self.event(seq, "screen-changed")
            if seq == 3:
                jpeg(os.path.join(d, "after.jpg"))
        code, events = run_main("events", "--limit", "2")
        self.assertEqual(code, cams.OK)
        rows = [e for e in events if e["ev"] == "cam_event"]
        self.assertEqual([r["sequence"] for r in rows], [2, 3])
        self.assertEqual(rows[0]["pictures"], [])
        self.assertEqual([os.path.basename(p) for p in rows[1]["pictures"]], ["after.jpg"])
        self.assertEqual((rows[1]["previous"], rows[1]["observed"]), ("desktop", "dialog"))
        self.assertEqual(next(e for e in events if e["ev"] == "cam_events")["count"], 2)

    def test_an_event_folder_with_no_readable_record_is_left_out(self):
        self.event(1, "screen-changed")
        os.makedirs(os.path.join(self.values["ATARI_CAMERA_STATE"], "events", "0000000002"))
        _code, events = run_main("events")
        self.assertEqual([e["sequence"] for e in events if e["ev"] == "cam_event"], [1])


class Arguments(Bench):
    def test_wrong_arguments_are_refused_with_exit_4_before_anything_runs(self):
        for args, word in ((("shot", "--cam", "juno"), "--cam is both, atari or roland"), (("serve", "--mode", "ansi"), "--mode is pixels or cells"),
                           (("serve", "--cols", "9"), "--cols is 10 to 512"), (("serve", "--rows", "300"), "--rows is 4 to 256"),
                           (("serve", "--fps", "0"), "--fps is 1 to 15"), (("events", "--limit", "0"), "--limit is 1 to 200"),
                           (("view", "--zoom", "yes"), "--zoom takes 0 or 1"), (("view", "--cols", "x"), "--cols takes a whole number"),
                           (("shot", "--cam"), "--cam needs a value"), (("shot", "--now"), "unknown argument --now"),
                           (("status", "extra"), "status | shot | serve"), ((), "status | shot | serve"), (("dance",), "status | shot | serve")):
            code, events = run_main(*args)
            self.assertEqual(code, cams.BAD_ARGS, args)
            self.assertIn(word, events[-1]["error"], args)
        self.assertEqual(os.listdir(self.frames), [])

    def test_stop_and_view_with_no_feed_say_so(self):
        code, events = run_main("stop")
        self.assertEqual((code, events[0]["state"], events[1]["text"]), (cams.OK, "none", "no camera feed is running"))
        code, events = run_main("view", "--cols", "100", "--rows", "30")
        self.assertEqual(code, cams.NOTHING)
        self.assertIn("no camera feed is running", events[0]["error"])
        self.assertFalse(os.path.exists(os.path.join(self.frames, "view.json")))

    def test_status_names_each_camera_and_what_is_missing(self):
        jpeg(os.path.join(self.viewer, "9.9.jpg"))
        code, events = run_main("status")
        self.assertEqual(code, cams.OK)
        feeds = {e["cam"]: e for e in events if e["ev"] == "cam"}
        self.assertEqual((feeds["atari"]["state"], feeds["atari"]["source"]), ("live", "viewer"))
        self.assertEqual(feeds["roland"]["state"], "absent")
        self.assertEqual(next(e for e in events if e["ev"] == "cams")["state"], "none")


class Serve(Bench):
    """cams.py serve as its own process, fed by a frame file another program keeps fresh"""

    def start(self, *args):
        self.p = subprocess.Popen([sys.executable, "-I", os.path.join(HERE, "cams.py"), "serve", *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  stdin=subprocess.DEVNULL, text=True, env=dict(os.environ))
        self.addCleanup(self.end)
        self.events = []
        self.more = threading.Condition()

        def pump():
            for line in self.p.stdout:
                with self.more:
                    self.events.append(json.loads(line))
                    self.more.notify_all()
        threading.Thread(target=pump, daemon=True).start()

    def end(self):
        if self.p.poll() is None:
            self.p.kill()
        self.p.wait()
        self.p.stdout.close()
        self.p.stderr.close()

    def wait(self, fits, seconds=15.0):
        """the first event that fits, from the start of the run"""
        until = time.monotonic() + seconds
        with self.more:
            while True:
                for e in self.events:
                    if fits(e):
                        return e
                left = until - time.monotonic()
                if left <= 0:
                    raise AssertionError(f"no such event in {seconds} s; got {self.events}")
                self.more.wait(left)

    def feed(self):
        """keep the viewer's frame of the Atari camera fresh, a new picture each time"""
        stop = threading.Event()
        path = os.path.join(self.viewer, "9.9.jpg")

        def write():
            n = 0
            while not stop.is_set():
                jpeg(path, colour=(n % 250, 90, 160))
                n += 40
                stop.wait(0.3)
        t = threading.Thread(target=write, daemon=True)
        t.start()
        self.addCleanup(lambda: (stop.set(), t.join()))

    def cli(self, *args):
        r = subprocess.run([sys.executable, "-I", os.path.join(HERE, "cams.py"), *args], capture_output=True, text=True, env=dict(os.environ),
                           stdin=subprocess.DEVNULL, timeout=30)
        return r.returncode, [json.loads(line) for line in r.stdout.splitlines()]

    def test_serve_draws_another_program_s_frames_takes_a_view_change_and_stops(self):
        self.feed()
        self.start("--mode", "cells", "--cols", "60", "--rows", "20", "--show", "both")
        running = self.wait(lambda e: e["ev"] == "cams" and e["state"] == "running")
        self.assertEqual((running["pid"], running["frames"], running["mode"], running["cols"], running["rows"]), (self.p.pid, self.frames, "cells", 60, 20))

        live = self.wait(lambda e: e["ev"] == "cam" and e["cam"] == "atari" and e["state"] == "live")
        self.assertEqual(live["source"], "viewer")
        frame = self.wait(lambda e: e["ev"] == "frame" and e["cam"] == "atari")
        # 640 x 480 in 60 x 20 cells: the height is the limit
        self.assertEqual((frame["w"], frame["h"], frame["cols"], frame["rows"], frame["rgb"]), (640, 480, 53, 20, ""))
        self.assertEqual(frame["cells"], os.path.join(self.frames, "atari-cells-53x20.bin"))
        self.assertEqual(os.path.getsize(frame["cells"]), 53 * 20 * 12)
        # a new picture from the other program is a new frame
        self.wait(lambda e: e["ev"] == "frame" and e["cam"] == "atari" and e["n"] >= 3)
        # the other camera is not there, and is said so once
        absent = self.wait(lambda e: e["ev"] == "cam" and e["cam"] == "roland")
        self.assertEqual(absent["state"], "absent")
        self.assertIn("ROLAND_CAMERA_DEVICE", absent["detail"])
        self.assertEqual(len([e for e in self.events if e["ev"] == "cam" and e["cam"] == "roland"]), 1)

        # a second serve is refused, with the first one's pid
        code, events = self.cli("serve")
        self.assertEqual(code, cams.NOTHING)
        self.assertIn(f"already being served (pid {self.p.pid})", events[0]["error"])

        # the view: pixels, zoomed
        code, events = self.cli("view", "--mode", "pixels", "--zoom", "1")
        self.assertEqual((code, events[0]["ev"], events[0]["mode"], events[0]["zoom"]), (cams.OK, "cams_view", "pixels", True))
        x0, y0, x1, y1 = ATARI.zoom_default
        w, h = int(x1 * 640) - int(x0 * 640), int(y1 * 480) - int(y0 * 480)
        pix = self.wait(lambda e: e["ev"] == "frame" and e["rgb"])
        self.assertEqual((pix["w"], pix["h"], pix["cells"]), (w, h, ""))
        self.assertEqual(pix["rgb"], os.path.join(self.frames, f"atari-{w}x{h}.rgb"))
        self.assertEqual(os.path.getsize(pix["rgb"]), w * h * 3)

        # status from another process sees the feed
        code, events = self.cli("status")
        self.assertEqual(next(e for e in events if e["ev"] == "cams")["state"], "running")

        code, events = self.cli("stop")
        self.assertEqual((code, events[0]["state"], events[0]["pid"]), (cams.OK, "stopped", self.p.pid))
        self.assertEqual(self.p.wait(timeout=10), cams.OK)
        stopped = self.wait(lambda e: e["ev"] == "cams" and e["state"] == "stopped")
        self.assertEqual((stopped["reason"], stopped["still_closing"]), ("stop", 0))
        self.assertFalse(os.path.exists(self.frames))

    def test_a_camera_the_view_leaves_out_is_not_read_and_one_shown_again_is(self):
        self.feed()
        self.start("--mode", "cells", "--cols", "40", "--rows", "12", "--show", "roland")
        self.wait(lambda e: e["ev"] == "cam" and e["cam"] == "roland" and e["state"] == "absent")
        time.sleep(0.6)
        self.assertEqual([e for e in self.events if e.get("cam") == "atari"], [])
        code, _ = self.cli("view", "--show", "atari")
        self.assertEqual(code, cams.OK)
        frame = self.wait(lambda e: e["ev"] == "frame" and e["cam"] == "atari")
        self.assertEqual((frame["cols"], frame["rows"]), (32, 12))
        self.p.send_signal(signal.SIGTERM)
        self.assertEqual(self.p.wait(timeout=10), cams.OK)


if __name__ == "__main__":
    unittest.main()
