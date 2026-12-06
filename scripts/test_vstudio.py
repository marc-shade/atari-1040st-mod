"""Tests of scripts/vstudio.py with a made-up source folder: what status reads of a build, staging (a real FAT
image made with mtools, unpacked and checked), the builder run as the folder has it, the virtual recorder's state and
traffic files, the run folder of the emulator, and the emulator verbs with the user's systemd stood in.

Gaps / not covered: the user's systemd is never asked here (user_systemd is replaced in every test, so the unit that
may be running on this host is not touched): that systemd-run starts Hatari and the virtual recorder was seen by hand
only as "already running" on 2026-12-06. The builder is a stand-in script, not build_studio.py (the real one was run
on a copy of the real folder that day; hooks/vs.test.tsx replays its output)."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import vstudio  # noqa: E402

HAVE_MTOOLS = bool(shutil.which("mformat") and shutil.which("mcopy") and shutil.which("mmd"))


def run_main(*args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = vstudio.main(list(args))
    return code, [json.loads(line) for line in out.getvalue().splitlines()]


def texts(events):
    return [e["text"] for e in events if e["ev"] == "log"]


class Systemd:
    """stands in for vstudio.user_systemd: answers is-active from a list of words (the last one repeats), ExecStart
    from `exec_start`, and keeps every call"""

    def __init__(self, states=("inactive",), exec_start="", run_code=0, run_text=""):
        self.states, self.exec_start, self.run_code, self.run_text = list(states), exec_start, run_code, run_text
        self.calls = []

    def __call__(self, args, timeout=20):
        self.calls.append(list(args))
        if args[:3] == ["systemctl", "--user", "is-active"]:
            word = self.states.pop(0) if len(self.states) > 1 else self.states[0]
            return (0 if word == "active" else 3), word
        if args[:3] == ["systemctl", "--user", "show"]:
            return 0, self.exec_start
        if args[0] == "systemd-run":
            return self.run_code, self.run_text
        return 0, ""

    def ran(self, word):
        return [c for c in self.calls if word in c]


class Folder(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vstudio-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "home")
        self.src = os.path.join(self.tmp, "vs1680")
        self.data = os.path.join(self.tmp, "atari-st")
        os.makedirs(self.home)
        os.makedirs(self.src)
        old = {k: os.environ.get(k) for k in ("HOME", "ATARI_VSTUDIO", "ATARI_HOME")}
        os.environ.update({"HOME": self.home, "ATARI_VSTUDIO": self.src, "ATARI_HOME": self.data})
        self.addCleanup(lambda: [os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v) for k, v in old.items()])
        self.systemd = Systemd()
        real, nap = vstudio.user_systemd, vstudio.time.sleep
        vstudio.user_systemd = self.systemd
        vstudio.time.sleep = lambda _s: None
        self.addCleanup(lambda: (setattr(vstudio, "user_systemd", real), setattr(vstudio.time, "sleep", nap)))

    def write(self, name, data=b"x", age=0.0, folder=None):
        path = os.path.join(folder or self.src, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        at = time.time() - age
        os.utime(path, (at, at))
        return path

    def image(self, prg=b"PROGRAM", extra=True):
        """a 720 KB FAT image in the source folder holding VSTUDIO.PRG (and a text file in a folder)"""
        path = os.path.join(self.src, vstudio.IMAGE)
        with contextlib.suppress(OSError):
            os.unlink(path)
        subprocess.run(["mformat", "-C", "-f", "720", "-i", path, "::"], check=True, capture_output=True)
        work = tempfile.mkdtemp(dir=self.tmp)
        with open(os.path.join(work, vstudio.PRG), "wb") as f:
            f.write(prg)
        subprocess.run(["mcopy", "-i", path, os.path.join(work, vstudio.PRG), "::"], check=True, capture_output=True)
        if extra:
            with open(os.path.join(work, "READ.TXT"), "wb") as f:
                f.write(b"read me")
            subprocess.run(["mmd", "-i", path, "::DOCS"], check=True, capture_output=True)
            subprocess.run(["mcopy", "-i", path, os.path.join(work, "READ.TXT"), "::DOCS/"], check=True, capture_output=True)
        return path


class Status(Folder):
    def test_no_source_folder_is_exit_2_and_names_the_setting(self):
        os.environ["ATARI_VSTUDIO"] = os.path.join(self.tmp, "nowhere")
        code, events = run_main("status")
        self.assertEqual(code, vstudio.NOTHING)
        self.assertEqual((events[0]["ev"], events[0]["found"]), ("vstudio", False))
        self.assertIn("set ATARI_VSTUDIO", events[1]["text"])
        self.assertEqual(self.systemd.calls, [])

    def test_a_folder_with_no_build_says_which_file_is_missing(self):
        self.write(vstudio.PRG)
        code, events = run_main("status")
        self.assertEqual(code, vstudio.NOTHING)
        self.assertEqual((events[0]["found"], events[0]["image"]), (True, None))
        self.assertIn("VSTUDIO.PRG there, VSTUDIO.ST missing", texts(events)[0])

    def test_a_build_is_reported_with_sizes_hashes_and_the_sources_changed_after_it(self):
        prg = self.write(vstudio.PRG, b"P" * 100, age=600)
        self.write(vstudio.IMAGE, b"I" * 200, age=600)
        self.write("studio.c", age=10)          # newer than the program
        self.write("old.h", age=900)            # older
        self.write("test_studio.py", age=10)    # a test: not a source of the program
        self.write("START.TXT", age=10)         # written by the builder
        self.write("notes.md", age=10)          # not a source kind
        self.write(vstudio.MANUAL, age=900)
        self.systemd.states = ["active"]
        code, events = run_main("status")
        self.assertEqual(code, vstudio.OK)
        e = events[0]
        self.assertEqual((e["prg"]["bytes"], e["image"]["bytes"], e["prg"]["path"]), (100, 200, prg))
        self.assertEqual(e["prg"]["sha256"], vstudio.sha256(prg))
        self.assertEqual(e["stale"], ["studio.c"])
        self.assertEqual((e["staged"], e["staged_same"], e["release"], e["release_files"]), (None, False, None, 0))
        self.assertEqual((e["emulator"], e["builder"], e["results"]), ("active", False, None))
        self.assertEqual(e["manual"], os.path.join(self.src, vstudio.MANUAL))
        said = "\n".join(texts(events))
        self.assertIn("sources: 1 changed since that build (studio.c): /atari vs build", said)
        self.assertIn(f"staged: nothing is in {os.path.join(self.data, 'floppies', vstudio.IMAGE)}: /atari vs stage", said)
        self.assertIn("VS-1680 emulator: active", said)

    def test_a_staged_copy_of_another_build_is_called_older(self):
        self.write(vstudio.PRG, age=60)
        self.write(vstudio.IMAGE, b"new", age=60)
        self.write(vstudio.IMAGE, b"old", folder=os.path.join(self.data, "floppies"))
        code, events = run_main("status")
        self.assertEqual((code, events[0]["staged_same"]), (vstudio.OK, False))
        self.assertIn("staged: an older build is in", "\n".join(texts(events)))


@unittest.skipUnless(HAVE_MTOOLS, "mtools (mformat, mcopy, mmd) not installed")
class Stage(Folder):
    def test_stage_copies_the_image_unpacks_it_and_status_then_calls_it_this_build(self):
        self.write(vstudio.PRG, b"PROGRAM")
        src = self.image(b"PROGRAM")
        code, events = run_main("stage")
        self.assertEqual(code, vstudio.OK)
        staged = events[0]
        dst = os.path.join(self.data, "floppies", vstudio.IMAGE)
        rel = os.path.join(self.data, "vstudio", "release")
        self.assertEqual((staged["ev"], staged["image"], staged["release"]), ("vs_staged", dst, rel))
        self.assertEqual(staged["sha256"], vstudio.sha256(src))
        self.assertEqual(staged["files"], ["DOCS/READ.TXT", "VSTUDIO.PRG"])
        with open(os.path.join(rel, "DOCS", "READ.TXT"), "rb") as f:
            self.assertEqual(f.read(), b"read me")
        self.assertFalse(os.path.exists(rel + ".new"))
        self.assertFalse(os.path.exists(dst + ".tmp"))
        code, events = run_main("status")
        self.assertEqual((events[0]["staged_same"], events[0]["release_files"]), (True, 2))
        self.assertIn(f"staged: {dst} is this build; its 2 files are in {rel}", "\n".join(texts(events)))

    def test_an_image_whose_program_is_not_the_one_beside_it_is_refused_and_the_old_release_stays(self):
        old = self.write("KEEP.TXT", b"earlier release", folder=os.path.join(self.data, "vstudio", "release"))
        self.write(vstudio.PRG, b"NEWER PROGRAM")
        self.image(b"PROGRAM")
        code, events = run_main("stage")
        self.assertEqual(code, vstudio.FAILED)
        self.assertIn("the VSTUDIO.PRG on the image is not the VSTUDIO.PRG beside it", events[-1]["error"])
        self.assertTrue(os.path.exists(old))
        self.assertFalse(os.path.exists(os.path.join(self.data, "vstudio", "release.new")))

    def test_a_file_that_is_no_disk_image_is_refused(self):
        self.write(vstudio.PRG, b"PROGRAM")
        self.write(vstudio.IMAGE, b"not a FAT image")
        code, events = run_main("stage")
        self.assertEqual(code, vstudio.FAILED)
        self.assertIn("unpacking the image failed", events[-1]["error"])

    def test_no_image_is_exit_2(self):
        code, events = run_main("stage")
        self.assertEqual(code, vstudio.NOTHING)
        self.assertIn("no VSTUDIO.ST", events[0]["error"])
        self.assertFalse(os.path.exists(os.path.join(self.data, "floppies")))


class Build(Folder):
    def builder(self, body):
        self.write("build_studio.py", body.encode())

    def test_build_runs_the_folder_s_builder_there_and_reports_what_it_made(self):
        self.builder("import os\nopen('VSTUDIO.PRG','wb').write(b'LINKED')\nopen('VSTUDIO.ST','wb').write(b'IMAGE')\nprint('built in', os.path.basename(os.getcwd()))\n")
        code, events = run_main("build")
        self.assertEqual(code, vstudio.OK)
        said = texts(events)
        self.assertIn("  built in vs1680", said)
        self.assertTrue(any(t.startswith("the builder ended with exit 0") and "runs no Hatari suite" in t for t in said))
        report = next(e for e in events if e["ev"] == "vstudio")
        self.assertEqual((report["prg"]["bytes"], report["image"]["bytes"], report["builder"]), (6, 5, True))
        # the build does not ask systemd about the emulator
        self.assertEqual((report["emulator"], self.systemd.calls), ("unknown", []))

    def test_a_builder_that_fails_is_exit_3_with_its_last_words(self):
        self.builder("import sys\nprint('ld: undefined reference to draw')\nsys.exit(1)\n")
        code, events = run_main("build")
        self.assertEqual(code, vstudio.FAILED)
        self.assertIn("  ld: undefined reference to draw", texts(events))
        self.assertIn("the builder ended with exit 1", events[-1]["error"])

    def test_no_builder_is_exit_2(self):
        code, events = run_main("build")
        self.assertEqual(code, vstudio.NOTHING)
        self.assertEqual(events[0]["error"], f"no build_studio.py in {self.src}")


TRACK = {"level": 100, "pan": 64, "status": "Play"}


class Recorder(Folder):
    def session(self, name="session.one", state=None, packets=None, age=0.0):
        folder = os.path.join(self.home, ".local", "state", "atari-vs1680", name)
        if state is not None:
            self.write("state.json", json.dumps(state).encode(), age=age, folder=folder)
        if packets is not None:
            self.write("traffic.jsonl", "".join(p if isinstance(p, str) else json.dumps(p) + "\n" for p in packets).encode(), folder=folder)
        os.makedirs(folder, exist_ok=True)
        return folder

    def state(self, **more):
        return {"mode": "Stopped", "seconds": 0.0, "device": 17, "sync": "Clock", "rx_bytes": 378, "tx_bytes": 657, "tracks": [dict(TRACK) for _ in range(16)], **more}

    def test_the_state_file_is_read_whole_or_not_at_all(self):
        folder = self.session(state=self.state(mode="Playing"))
        got = vstudio.recorder(folder)
        self.assertEqual((got["mode"], len(got["tracks"])), ("Playing", 16))
        self.assertAlmostEqual(got["written"], os.stat(os.path.join(folder, "state.json")).st_mtime, places=2)
        self.write("state.json", b'{"mode": "Stopped"}', folder=folder)     # no tracks: not a recorder state
        self.assertIsNone(vstudio.recorder(folder))
        self.write("state.json", b'{"mode": "Stop', folder=folder)          # half written
        self.assertIsNone(vstudio.recorder(folder))
        self.assertIsNone(vstudio.recorder(os.path.join(self.tmp, "nowhere")))

    def test_traffic_is_the_last_packets_oldest_first_with_bad_lines_left_out(self):
        rows = [{"seq": i, "direction": "RX" if i % 2 else "TX", "message": f"m{i}", "hex": "f0 " * 100, "time": i} for i in range(1, 21)]
        folder = self.session(packets=rows[:10] + ["not json\n", '{"no": "seq"}\n'] + rows[10:])
        got = vstudio.traffic(folder, limit=4)
        self.assertEqual([r["seq"] for r in got], [17, 18, 19, 20])
        self.assertEqual((got[0]["direction"], got[0]["message"]), ("RX", "m17"))
        self.assertEqual(len(got[0]["hex"]), 120)
        self.assertEqual(vstudio.traffic(os.path.join(self.tmp, "nowhere")), [])

    def test_the_run_folder_is_the_one_on_the_unit_s_command_line(self):
        named = self.session("session.named", state=self.state(), age=500)
        self.session("session.newer", state=self.state())
        self.systemd.exec_start = f"ExecStart={{ path=/usr/bin/python3 ; argv[]=/usr/bin/python3 -u virtual_vs.py --run-dir {named} --sync Clock ; ignore_errors=no }}"
        self.assertEqual(vstudio.run_dir(), named)

    def test_with_no_folder_on_the_command_line_it_is_the_newest_session_with_a_state_file(self):
        self.session("session.old", state=self.state(), age=500)
        newest = self.session("session.new", state=self.state(), age=5)
        self.session("session.empty")
        self.assertEqual(vstudio.run_dir(), newest)
        # a folder named on the command line that is gone is not believed
        self.systemd.exec_start = "ExecStart={ argv[]=python3 virtual_vs.py --run-dir /nonexistent/session.x ; }"
        self.assertEqual(vstudio.run_dir(), newest)

    def test_no_session_is_no_run_folder(self):
        self.assertIsNone(vstudio.run_dir())

    def test_emulator_status_of_a_running_one_gives_the_recorder_and_the_last_packets(self):
        packets = [{"seq": i, "direction": "RX", "message": f"Read {i}", "hex": "f0 41 f7", "time": i} for i in range(1, 8)]
        folder = self.session(state=self.state(), packets=packets)
        self.systemd.states = ["active"]
        code, events = run_main("emulator", "status")
        self.assertEqual(code, vstudio.OK)
        e = events[0]
        self.assertEqual((e["ev"], e["state"], e["unit"], e["run_dir"]), ("vs_emulator", "active", vstudio.UNIT, folder))
        self.assertEqual((e["recorder"]["device"], len(e["recorder"]["tracks"]), len(e["traffic"])), (17, 16, 7))
        said = texts(events)
        self.assertIn("  recorder: Stopped at 0.0 s, device ID 17, Clock sync, 378 bytes from the Atari, 657 to it", said)
        self.assertEqual(len([t for t in said if t.startswith("  tracks ")]), 2)
        self.assertEqual([t for t in said if t.startswith("  RX ")], [f"  RX Read {i}  [f0 41 f7]" for i in range(3, 8)])
        # `bench` is the same verb
        self.assertEqual(run_main("bench", "status")[0], vstudio.OK)

    def test_emulator_status_of_a_stopped_one_reads_no_old_session(self):
        self.session(state=self.state())
        code, events = run_main("emulator")
        self.assertEqual(code, vstudio.OK)
        self.assertEqual((events[0]["state"], events[0]["run_dir"], events[0]["recorder"], events[0]["traffic"]), ("inactive", None, None, []))
        self.assertEqual(len(texts(events)), 1)

    def test_a_running_emulator_that_has_written_nothing_says_so(self):
        self.systemd.states = ["active"]
        code, events = run_main("emulator", "status")
        self.assertEqual(code, vstudio.OK)
        self.assertIn("  the recorder has written no state yet: its run folder was not found", texts(events))


class Emulator(Folder):
    def ready(self):
        self.write("virtual_vs.py", b"# stand-in\n")
        self.write(vstudio.IMAGE, b"image")

    def test_start_asks_systemd_for_the_unit_with_a_new_run_folder_and_the_sync(self):
        self.ready()
        self.systemd.states = ["inactive", "active"]
        code, events = run_main("emulator", "start", "--sync", "MTC")
        self.assertEqual(code, vstudio.OK)
        (call,) = self.systemd.ran("systemd-run")
        sessions = os.path.join(self.home, ".local", "state", "atari-vs1680")
        (new,) = os.listdir(sessions)
        self.assertEqual(call, ["systemd-run", "--user", "--collect", f"--unit={vstudio.UNIT}", "/usr/bin/python3", "-u", os.path.join(self.src, "virtual_vs.py"),
                                "--run-dir", os.path.join(sessions, new), "--sync", "MTC"])
        self.assertTrue(new.startswith("session."))
        self.assertEqual(next(e for e in events if e["ev"] == "vs_emulator")["state"], "active")
        self.assertIn("started with MTC sync", texts(events)[-1])

    def test_start_defaults_to_clock_sync(self):
        self.ready()
        self.systemd.states = ["inactive", "active"]
        self.assertEqual(run_main("emulator", "start")[0], vstudio.OK)
        self.assertEqual(self.systemd.ran("systemd-run")[0][-2:], ["--sync", "Clock"])

    def test_start_of_a_running_one_starts_nothing(self):
        self.ready()
        self.systemd.states = ["active"]
        code, events = run_main("emulator", "start")
        self.assertEqual(code, vstudio.OK)
        self.assertEqual(self.systemd.ran("systemd-run"), [])
        self.assertEqual(texts(events)[-1], "already running: /atari vs emulator stop ends it")
        self.assertFalse(os.path.exists(os.path.join(self.home, ".local", "state", "atari-vs1680")))

    def test_a_start_systemd_refuses_is_exit_3_with_its_words(self):
        self.ready()
        self.systemd.run_code, self.systemd.run_text = 1, "Failed to start transient service unit: no display"
        code, events = run_main("emulator", "start")
        self.assertEqual(code, vstudio.FAILED)
        self.assertIn("did not start (inactive): Failed to start transient service unit: no display", events[-1]["error"])

    def test_a_unit_that_started_and_died_is_exit_3(self):
        self.ready()
        self.systemd.states = ["inactive", "failed"]
        code, events = run_main("emulator", "start")
        self.assertEqual(code, vstudio.FAILED)
        self.assertIn("did not start (failed): systemd-run said nothing", events[-1]["error"])

    def test_start_needs_the_emulator_script_and_the_image(self):
        self.write(vstudio.IMAGE, b"image")
        code, events = run_main("emulator", "start")
        self.assertEqual(code, vstudio.NOTHING)
        self.assertIn("needs virtual_vs.py and VSTUDIO.ST", events[0]["error"])
        self.assertEqual(self.systemd.calls, [])

    def test_wrong_words_are_exit_4_and_reach_no_systemd(self):
        self.ready()
        for args in (("emulator", "start", "--sync", "SMPTE"), ("emulator", "start", "--sync"), ("emulator", "start", "now"), ("emulator", "dance"),
                     ("emulator", "stop", "now"), ("emulator", "status", "x", "y"), ("dance",), (), ("status", "x"), ("build", "x"), ("stage", "x")):
            code, events = run_main(*args)
            self.assertEqual(code, vstudio.BAD_ARGS, args)
            self.assertEqual(events[-1]["ev"], "error", args)
        self.assertEqual(self.systemd.calls, [])

    def test_stop_asks_systemd_and_reports_what_the_unit_is_then(self):
        self.systemd.states = ["inactive"]
        code, events = run_main("emulator", "stop")
        self.assertEqual(code, vstudio.OK)
        self.assertEqual(self.systemd.calls[0], ["systemctl", "--user", "stop", vstudio.UNIT + ".service"])
        self.assertEqual((events[0]["state"], events[0]["recorder"]), ("inactive", None))
        self.assertEqual(texts(events), ["VS-1680 emulator: inactive"])

    def test_a_unit_still_running_after_stop_is_exit_3(self):
        self.systemd.states = ["active"]
        code, events = run_main("emulator", "stop")
        self.assertEqual((code, events[0]["state"]), (vstudio.FAILED, "active"))

    def test_an_answer_that_is_not_a_unit_state_is_unknown(self):
        self.systemd.states = ["Failed to connect to bus: No medium found"]
        self.assertEqual(vstudio.bench_state(), "unknown")


if __name__ == "__main__":
    unittest.main()
