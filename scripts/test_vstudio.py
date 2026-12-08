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

HAS_GEMCTL = vstudio.has_gemctl
HAVE_MTOOLS = bool(shutil.which("mformat") and shutil.which("mcopy") and shutil.which("mmd"))
# the real VS-1680 model, read where it is (never written): the peer is also run against it when this host has it
REAL_VS = os.environ.get("ATARI_VSTUDIO_REAL", os.path.expanduser("~/atari-st/vs1680"))
HAVE_REAL_MODEL = os.path.isfile(os.path.join(REAL_VS, "virtual_vs_midi.py"))

# a stand-in for virtual_vs_midi: the interface the peer uses, answering every chunk with its bytes reversed
STAND_IN_MODEL = """
LEVEL, PAN, STATUS, TAKE, METER_TX = 0, 16, 32, 48, 64
STATUS_NAMES = ["Play", "Rec", "Mute"]


class Recorder:
    def __init__(self, send, device, sync, meter_wav=None):
        self.send, self.device, self.sync = send, device - 1, sync
        self.mode, self.clock_count, self.mtc_count = "Stopped", 0, 0
        self.counts = {"RX": 0, "TX": 0}
        self.params = [100] * 16 + [64] * 16 + [0] * 16 + [0] * 16 + [0]
        self.locators = [None] * 8
        self.track_meters = [0] * 16
        self.log = []

    def position(self):
        return 1.5

    def feed(self, chunk):
        self.counts["RX"] += len(chunk)
        self.log.append((len(self.log) + 1, "RX", "chunk", bytes(chunk)))
        out = bytes(reversed(chunk))
        self.counts["TX"] += len(out)
        self.log.append((len(self.log) + 1, "TX", "echo", out))
        self.send(out)

    def tick(self):
        pass
"""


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
        # a TOS 1.00 image as emu.find_rom knows one: the version word at offset 2
        roms = os.path.join(self.data, "roms")
        os.makedirs(roms, exist_ok=True)
        self.rom = os.path.join(roms, "tos100.img")
        with open(self.rom, "wb") as f:
            f.write(b"\x60\x1e\x01\x00" + bytes(0x30000 - 4))

    def test_start_asks_systemd_for_the_unit_with_a_new_run_folder_and_the_sync(self):
        self.ready()
        self.systemd.states = ["inactive", "active"]
        code, events = run_main("emulator", "start", "--sync", "MTC")
        self.assertEqual(code, vstudio.OK)
        (call,) = self.systemd.ran("systemd-run")
        sessions = os.path.join(self.home, ".local", "state", "atari-vs1680")
        (new,) = os.listdir(sessions)
        self.assertEqual(call, ["systemd-run", "--user", "--collect", f"--unit={vstudio.UNIT}", "/usr/bin/python3", "-u", os.path.join(self.src, "virtual_vs.py"),
                                "--rom", self.rom, "--run-dir", os.path.join(sessions, new), "--sync", "MTC"])
        self.assertTrue(new.startswith("session."))
        self.assertEqual(next(e for e in events if e["ev"] == "vs_emulator")["state"], "active")
        self.assertIn("started with MTC sync", texts(events)[-1])

    def test_start_with_control_boots_the_control_disk_with_the_emulated_cartridge_and_its_own_relay_log(self):
        self.ready()
        self.write(vstudio.CONTROL_IMAGE, b"control image")
        vstudio.has_gemctl = lambda image: True
        self.addCleanup(setattr, vstudio, "has_gemctl", HAS_GEMCTL)
        self.systemd.states = ["inactive", "active"]
        code, events = run_main("emulator", "start", "--control", "--sync", "MTC")
        self.assertEqual(code, vstudio.OK)
        (call,) = self.systemd.ran("systemd-run")
        sessions = os.path.join(self.home, ".local", "state", "atari-vs1680")
        (new,) = os.listdir(sessions)
        run = os.path.join(sessions, new)
        self.assertEqual(call, ["systemd-run", "--user", "--collect", f"--unit={vstudio.UNIT}", f"--setenv=VS_STUDIO_DEBUG_LOG={run}/remote.jsonl",
                                "/usr/bin/python3", "-u", os.path.join(self.src, "virtual_vs.py"), "--rom", self.rom, "--run-dir", run, "--sync", "MTC",
                                "--disk", os.path.join(self.src, vstudio.CONTROL_IMAGE), "--sidecart-control"])
        self.assertIn(f"--link {run}/studio.link", texts(events)[-1])

    def test_start_with_control_refuses_a_control_disk_without_gemctl_and_a_missing_rom(self):
        self.ready()
        self.write(vstudio.CONTROL_IMAGE, b"control image")
        vstudio.has_gemctl = lambda image: False
        self.addCleanup(setattr, vstudio, "has_gemctl", HAS_GEMCTL)
        self.systemd.states = ["inactive"]
        code, events = run_main("emulator", "start", "--control")
        self.assertEqual(code, vstudio.NOTHING)
        self.assertIn("has no GEMCTL.ACC", events[-1]["error"])
        os.unlink(self.rom)
        code, events = run_main("emulator", "start")
        self.assertEqual(code, vstudio.NOTHING)
        self.assertIn("no TOS 1.00 ROM", events[-1]["error"])
        self.assertEqual(self.systemd.ran("systemd-run"), [])

    def test_start_with_control_and_no_control_build_starts_nothing(self):
        self.ready()
        self.systemd.states = ["inactive"]
        code, events = run_main("emulator", "start", "--control")
        self.assertEqual(code, vstudio.NOTHING)
        self.assertEqual(self.systemd.ran("systemd-run"), [])
        self.assertIn("vs build --ref feature/sidecart-control", events[-1]["error"])
        self.assertEqual(run_main("emulator", "start", "--colour")[0], vstudio.BAD_ARGS)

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


class Peer(Folder):
    """the windowless model emu.py serve runs on its MIDI fifos: started as serve starts it, fed through the fifo
    the ST writes, read back from the one the ST reads"""

    def start(self, folder, *extra):
        self.run = os.path.join(self.tmp, "run")
        os.makedirs(self.run, mode=0o700)
        for name in ("from-st", "to-st"):
            os.mkfifo(os.path.join(self.run, name), 0o600)
        env = dict(os.environ, ATARI_VSTUDIO=folder)
        p = subprocess.Popen([sys.executable, "-I", os.path.join(HERE, "vstudio.py"), "peer", "--dir", self.run, *extra],
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)

        def end():
            if p.poll() is None:
                p.terminate()
            p.communicate(timeout=10)
        self.addCleanup(end)
        ready = json.loads(p.stdout.readline())
        return p, ready

    def exchange(self, data, want, wait=10.0):
        """write DATA where the ST's MIDI out goes, then read the model's answer until WANT bytes came"""
        w = os.open(os.path.join(self.run, "from-st"), os.O_WRONLY | os.O_NONBLOCK)
        r = os.open(os.path.join(self.run, "to-st"), os.O_RDONLY | os.O_NONBLOCK)
        self.addCleanup(os.close, r)
        os.write(w, data)
        os.close(w)
        got, until = b"", time.monotonic() + wait
        while len(got) < want and time.monotonic() < until:
            with contextlib.suppress(BlockingIOError):
                got += os.read(r, 4096)
        return got

    def state(self, until_rx, wait=10.0):
        end = time.monotonic() + wait
        while time.monotonic() < end:
            rec = vstudio.recorder(self.run)
            if rec and rec["rx_bytes"] >= until_rx:
                return rec
        return vstudio.recorder(self.run)

    def test_the_model_answers_on_the_st_s_input_and_writes_its_state_and_traffic(self):
        self.write("virtual_vs_midi.py", STAND_IN_MODEL.encode())
        p, ready = self.start(self.src, "--sync", "MTC", "--device", "5")
        self.assertEqual((ready["ev"], ready["state"], ready["sync"], ready["device"]), ("vs_peer", "ready", "MTC", 5))
        self.assertEqual(ready["model"], os.path.join(self.src, "virtual_vs_midi.py"))
        self.assertEqual(self.exchange(b"\xf0\x01\x02\xf7", 4), b"\xf7\x02\x01\xf0")
        rec = self.state(4)
        self.assertEqual((rec["mode"], rec["device"], rec["sync"], rec["rx_bytes"], rec["tx_bytes"], rec["peer"]), ("Stopped", 5, "MTC", 4, 4, "embedded"))
        self.assertEqual(len(rec["tracks"]), 16)
        self.assertEqual(rec["tracks"][0], {"level": 100, "pan": 64, "status": "Play", "take": 1, "meter": 0})
        p.terminate()
        _out, err = p.communicate(timeout=10)
        self.assertEqual(p.returncode, 0)
        self.assertIn(b"VS-1680 model ended", err)
        self.assertEqual([(x["direction"], x["hex"]) for x in vstudio.traffic(self.run)], [("RX", "f0 01 02 f7"), ("TX", "f7 02 01 f0")])
        self.assertFalse(os.path.exists(os.path.join(self.src, "__pycache__")))      # nothing written in VS Studio's folder

    @unittest.skipUnless(HAVE_REAL_MODEL, f"no VS-1680 model at {REAL_VS}")
    def test_the_real_model_answers_vs_studio_s_parameter_read(self):
        p, ready = self.start(REAL_VS)
        self.assertEqual((ready["state"], ready["sync"], ready["device"]), ("ready", "Clock", 17))
        # the read VS Studio sent on 2026-12-06 under Hatari (RQ1, device 17, 10 levels at 02 06 30) and the model's reply
        read = bytes.fromhex("f0 41 10 00 0e 11 02 06 30 00 00 0a 3e f7")
        got = self.exchange(read, 21)
        self.assertEqual(got.hex(" "), "f0 41 10 00 0e 12 02 06 30 64 64 64 64 64 64 64 64 64 64 60 f7")
        self.assertEqual(self.state(14)["rx_bytes"], 14)

    def test_a_missing_fifo_or_model_starts_nothing(self):
        run = os.path.join(self.tmp, "nofifo")
        os.makedirs(run)
        code, events = run_main("peer", "--dir", run)
        self.assertEqual(code, vstudio.NOTHING)
        self.assertIn("is not a fifo", events[-1]["error"])
        for name in ("from-st", "to-st"):
            os.mkfifo(os.path.join(run, name), 0o600)
        code, events = run_main("peer", "--dir", run)
        self.assertEqual(code, vstudio.NOTHING)
        self.assertIn("no virtual_vs_midi.py in", events[-1]["error"])

    def test_wrong_words_are_exit_4(self):
        for args in ([], ["--dir"], ["--dir", "/x", "--sync", "SMPTE"], ["--dir", "/x", "--device", "33"], ["--dir", "/x", "--speed", "2"]):
            code, events = run_main("peer", *args)
            self.assertEqual(code, vstudio.BAD_ARGS, args)


DESK_INF = (b"#a000000\r\n#E 1B 02 \r\n#W 00 00 08 02 46 13 08 A:\\*.*@\r\n#W 00 00 0D 08 2A 0B 00 @\r\n"
            b"#M 00 00 00 FF A FLOPPY DISK@ @\r\n")


@unittest.skipUnless(HAVE_MTOOLS, "mtools missing")
class Open(Folder):
    """vstudio.py open with emu.py's short verbs stood in: where it double-clicks, and when it does not"""

    def disk(self, inf=DESK_INF):
        """VSTUDIO.ST's root as built on 2026-12-06: one folder and six files"""
        path = os.path.join(self.tmp, "VSTUDIO.ST")
        subprocess.run(["mformat", "-C", "-f", "720", "-i", path, "::"], check=True, capture_output=True)
        subprocess.run(["mmd", "-i", path, "::MT_PRO"], check=True, capture_output=True)
        for name in ("VSREMOTE.TOS", "START.TXT", "DESKTOP.INF", "VSTUDIO.PRG", "VSTUDIO.RSC", "STUDIO.TXT"):
            src = self.write(name, inf if name == "DESKTOP.INF" else b"x", folder=os.path.join(self.tmp, "files"))
            subprocess.run(["mcopy", "-i", path, src, "::"], check=True, capture_output=True)
        return path

    def test_the_icon_is_placed_from_the_window_and_the_listing(self):
        # folders first, then files by name: VSTUDIO.PRG is the sixth icon, 39 + 72 * 5 right of the window at x 64
        self.assertEqual(vstudio.prg_icon(self.disk()), ((463, 58), None))

    def test_an_icon_past_the_first_row_or_no_window_is_not_guessed(self):
        narrow = DESK_INF.replace(b"08 02 46 13 08 A:", b"08 02 14 13 08 A:")
        spot, why = vstudio.prg_icon(self.disk(narrow))
        self.assertIsNone(spot)
        self.assertIn("past its first row of 1", why)
        spot, why = vstudio.prg_icon(self.disk(DESK_INF.replace(b"A:\\*.*@", b"@")))
        self.assertIsNone(spot)
        self.assertIn("opens no A: window", why)

    def emu(self, status, on_dclick=None):
        calls = []

        def verb(*args, timeout=30):
            calls.append([str(a) for a in args])
            if args[0] == "status":
                return 0, dict(status)
            if args[0] == "dclick":
                if on_dclick:
                    on_dclick()
                return 0, {"ok": True}
            return 4, {}
        real = vstudio.emu_verb
        vstudio.emu_verb = verb
        old = vstudio.OPEN_SETTLE_S
        vstudio.OPEN_SETTLE_S = 0
        self.addCleanup(lambda: (setattr(vstudio, "emu_verb", real), setattr(vstudio, "OPEN_SETTLE_S", old)))
        return calls

    def model(self, rx):
        folder = os.path.join(self.tmp, "vs1680")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "state.json"), "w") as f:
            json.dump({"mode": "Stopped", "seconds": 0, "device": 17, "rx_bytes": rx, "tx_bytes": 0, "sync": "Clock", "tracks": [{}] * 16}, f)
        return folder

    def test_it_double_clicks_the_icon_and_waits_for_vs_studio_s_first_bytes(self):
        folder = self.model(0)
        calls = self.emu({"running": True, "boot": "hd", "accessory": "answering", "rez": 1, "a_mounted": self.disk(), "midi": {"dir": folder}},
                         on_dclick=lambda: self.model(98))
        code, events = run_main("open")
        self.assertEqual(code, vstudio.OK)
        self.assertIn(["dclick", "463", "58"], calls)
        opened = [e for e in events if e["ev"] == "vs_open"][0]
        self.assertEqual((opened["ok"], opened["x"], opened["y"], opened["rx"]), (True, 463, 58, 98))
        self.assertEqual([e["state"] for e in events if e["ev"] == "vs_emulator"], ["embedded"])

    def test_vs_studio_already_talking_is_not_clicked_again(self):
        calls = self.emu({"running": True, "boot": "hd", "accessory": "answering", "rez": 1, "a_mounted": self.disk(), "midi": {"dir": self.model(500)}})
        code, events = run_main("open")
        self.assertEqual(code, vstudio.OK)
        self.assertFalse([c for c in calls if c[0] == "dclick"])
        self.assertTrue([e for e in events if e["ev"] == "vs_open"][0]["already"])

    def test_what_it_refuses_before_any_click(self):
        disk = self.disk()
        for status, words in (({"running": False}, "no emulated ST is running"),
                              ({"running": True, "boot": "floppy"}, "booted from its floppy"),
                              ({"running": True, "boot": "hd", "accessory": "answering", "rez": 0, "tos": "1.04", "a_mounted": disk},
                               "with TOS 1.04 the desktop comes from C:\\DESKTOP.INF"),
                              ({"running": True, "boot": "hd", "accessory": "answering", "rez": 0, "tos": "1.00", "a_mounted": disk},
                               "with TOS 1.00 the desktop takes VSTUDIO.ST's DESKTOP.INF from A:"),
                              ({"running": True, "boot": "hd", "accessory": "answering", "rez": 1}, "drive A: of the emulated ST is empty")):
            calls = self.emu(status)
            code, events = run_main("open")
            self.assertEqual(code, vstudio.NOTHING, words)
            self.assertIn(words, events[-1]["error"])
            self.assertFalse([c for c in calls if c[0] == "dclick"], words)

    def test_no_answer_after_the_click_is_exit_3(self):
        folder = self.model(0)
        self.emu({"running": True, "boot": "hd", "accessory": "answering", "rez": 1, "a_mounted": self.disk(), "midi": {"dir": folder}})
        code, events = run_main("open", "--timeout", "10")
        self.assertEqual(code, vstudio.FAILED)
        self.assertFalse([e for e in events if e["ev"] == "vs_open"][0]["ok"])
        self.assertIn("sent the VS-1680 model nothing", events[-1]["error"])

    def test_wrong_words_are_exit_4(self):
        for args in (["--timeout"], ["--timeout", "5"], ["--timeout", "x"], ["--wait", "10"]):
            self.assertEqual(run_main("open", *args)[0], vstudio.BAD_ARGS, args)


class Transport(Folder):
    """vstudio.py transport with emu.py's short verbs stood in and the model's state file written by the test: which
    button is clicked, and that the answer is the model's mode, not the click"""

    def setUp(self):
        super().setUp()
        self.folder = os.path.join(self.tmp, "run-vs1680")
        os.makedirs(self.folder)
        self.calls = []
        self.after_click = {}

        def verb(*args, timeout=30):
            self.calls.append([str(a) for a in args])
            if args[0] == "status":
                return 0, dict(self.status)
            if args[0] == "click":
                hook = self.after_click.get((args[1], args[2]))
                if hook:
                    hook()
                return 0, {"ok": True}
            return 4, {}
        real = vstudio.emu_verb
        vstudio.emu_verb = verb
        self.addCleanup(setattr, vstudio, "emu_verb", real)
        self.status = {"running": True, "boot": "hd", "rez": 1, "midi": {"dir": self.folder}}
        self.model("Stopped", 12.0, rx=500)

    def model(self, mode, seconds, rx=500):
        with open(os.path.join(self.folder, "state.json"), "w") as f:
            json.dump({"mode": mode, "seconds": seconds, "device": 17, "rx_bytes": rx, "tx_bytes": 0, "sync": "Clock", "tracks": [{}] * 16}, f)

    def clicks(self):
        return [(int(c[1]), int(c[2])) for c in self.calls if c[0] == "click"]

    def test_each_button_is_clicked_at_its_centre_on_vs_studio_s_row(self):
        # studio_ui.c: box(1+56*i, 12, 54, 10), so the centre of button i is 28 + 56 i, 17
        self.assertEqual([vstudio.transport_spot(w) for w in vstudio.TRANSPORT],
                         [(28, 17), (84, 17), (140, 17), (196, 17), (252, 17), (308, 17), (364, 17)])

    def test_play_clicks_play_and_answers_when_the_model_plays(self):
        self.after_click[(196, 17)] = lambda: self.model("Playing", 12.1)
        code, events = run_main("transport", "play")
        self.assertEqual(code, vstudio.OK)
        self.assertEqual(self.clicks(), [(196, 17)])
        done = [e for e in events if e["ev"] == "vs_transport"][0]
        self.assertEqual((done["ok"], done["what"], done["want"], done["mode"]), (True, "play", "Playing", "Playing"))
        self.assertIn("play: the VS-1680 model is Playing at 12.1 s", texts(events))

    def test_record_answers_vs_studio_s_question_with_yes(self):
        self.after_click[vstudio.CONFIRM_YES] = lambda: self.model("Recording", 12.0)
        code, events = run_main("transport", "record")
        self.assertEqual(code, vstudio.OK)
        self.assertEqual(self.clicks(), [(308, 17), vstudio.CONFIRM_YES])

    def test_zero_waits_for_the_model_at_zero_not_only_stopped(self):
        # stopped but still at 12 s: not done
        code, events = run_main("transport", "zero", "--timeout", "1")
        self.assertEqual(code, vstudio.FAILED)
        self.assertIn("not Stopped at 0 s", events[-1]["error"])
        self.calls.clear()
        self.after_click[(28, 17)] = lambda: self.model("Stopped", 0.0)
        self.assertEqual(run_main("transport", "zero")[0], vstudio.OK)

    def test_a_model_that_does_not_follow_is_exit_3_with_its_mode(self):
        code, events = run_main("transport", "fwd", "--timeout", "1")
        self.assertEqual(code, vstudio.FAILED)
        done = [e for e in events if e["ev"] == "vs_transport"][0]
        self.assertEqual((done["ok"], done["want"], done["mode"]), (False, "Forward", "Stopped"))
        self.assertIn("fwd: the VS-1680 model is Stopped at 12.0 s", events[-1]["error"])

    def test_what_it_refuses_before_any_click(self):
        cases = (({"running": False}, None, "no emulated ST is running"),
                 ({"running": True, "boot": "hd", "rez": 1}, None, "no VS-1680 model on its MIDI ports"),
                 ({"running": True, "boot": "floppy", "midi": {"dir": self.folder}}, None, "booted from its floppy"),
                 (self.status, 0, "VS Studio has sent the VS-1680 model nothing yet"))
        for status, rx, words in cases:
            self.status, self.calls = status, []
            if rx is not None:
                self.model("Stopped", 0.0, rx=rx)
            code, events = run_main("transport", "play")
            self.assertEqual(code, vstudio.NOTHING, words)
            self.assertIn(words, events[-1]["error"])
            self.assertEqual(self.clicks(), [], words)

    def test_wrong_words_are_exit_4(self):
        for args in ([], ["pause"], ["play", "--timeout"], ["play", "--timeout", "0"], ["play", "--wait", "3"]):
            self.assertEqual(run_main("transport", *args)[0], vstudio.BAD_ARGS, args)
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(shutil.which("git"), "needs git")
class GitBuild(Folder):
    """vs build from a ref of a git repository: exported, built there, the checkout never written"""

    def setUp(self):
        super().setUp()
        os.environ.pop("ATARI_VSTUDIO", None)
        self.repo = os.path.join(self.tmp, "vs-studio")
        os.makedirs(self.repo)
        os.environ["ATARI_VSTUDIO_GIT"] = self.repo
        self.addCleanup(os.environ.pop, "ATARI_VSTUDIO_GIT", None)
        self.git("init", "-q", "-b", "main")
        self.commit("import os\nopen('VSTUDIO.PRG','wb').write(b'ONE')\nopen('VSTUDIO.ST','wb').write(b'IMAGE1')\n", "first")

    def git(self, *args):
        subprocess.run(["git", "-C", self.repo, "-c", "user.email=t@t", "-c", "user.name=t", "-c", "commit.gpgsign=false", *args],
                       check=True, capture_output=True)

    def commit(self, builder, subject):
        with open(os.path.join(self.repo, "build_studio.py"), "w") as f:
            f.write(builder)
        self.git("add", "build_studio.py")
        self.git("commit", "-q", "-m", subject)

    def test_build_exports_the_ref_builds_it_there_and_status_names_the_commit(self):
        code, events = run_main("build")
        self.assertEqual(code, vstudio.OK)
        export = vstudio.export_dir()
        self.assertEqual(vstudio.source_dir(), export)
        with open(os.path.join(export, "VSTUDIO.PRG"), "rb") as f:
            self.assertEqual(f.read(), b"ONE")
        self.assertFalse(os.path.exists(os.path.join(self.repo, "VSTUDIO.PRG")), "the checkout is never written")
        ref = vstudio.export_ref()
        self.assertEqual((ref["ref"], ref["subject"], ref["control"]), ("main", "first", False))
        report = next(e for e in events if e["ev"] == "vstudio")
        self.assertEqual(report["ref"]["sha"], ref["sha"])
        self.assertTrue(any(t.startswith("  built from main at ") for t in texts(events)))
        # the ref moves on: status says so and names the build that would follow it
        self.commit("import os\nopen('VSTUDIO.PRG','wb').write(b'TWO')\nopen('VSTUDIO.ST','wb').write(b'IMAGE2')\n", "second")
        code, events = run_main("status")
        self.assertTrue(any("main has moved on to" in t and "/atari vs build --ref main" in t for t in texts(events)))
        self.assertEqual(run_main("build", "--ref", "main")[0], vstudio.OK)
        with open(os.path.join(export, "VSTUDIO.PRG"), "rb") as f:
            self.assertEqual(f.read(), b"TWO")
        self.assertTrue(os.path.islink(export))
        self.assertEqual(len(os.listdir(vstudio.builds_dir())) - 1, 2, "the build and the one before it are kept (and .lock)")

    def test_an_unknown_ref_or_a_failing_build_leaves_the_export_as_it_was(self):
        self.assertEqual(run_main("build")[0], vstudio.OK)
        before = vstudio.export_ref()["sha"]
        code, events = run_main("build", "--ref", "no-such-branch")
        self.assertEqual(code, vstudio.NOTHING)
        self.assertIn("no ref 'no-such-branch'", events[-1]["error"])
        self.assertIn("main", events[-1]["error"])
        self.commit("import sys\nsys.exit(3)\n", "broken")
        code, events = run_main("build")
        self.assertEqual(code, vstudio.FAILED)
        self.assertEqual(vstudio.export_ref()["sha"], before)
        self.assertEqual(run_main("build", "--ref", "--upload-pack=x")[0], vstudio.BAD_ARGS)

    def test_a_folder_named_in_atari_vstudio_is_built_in_place_and_takes_no_ref(self):
        os.environ["ATARI_VSTUDIO"] = self.src
        self.assertEqual(vstudio.source_dir(), self.src)
        self.assertEqual(run_main("build", "--ref", "main")[0], vstudio.BAD_ARGS)


class GitBuildLock(GitBuild):
    def test_a_second_build_while_one_runs_is_refused_and_changes_nothing(self):
        self.assertEqual(run_main("build")[0], vstudio.OK)
        before = os.path.realpath(vstudio.export_dir())
        import fcntl
        with open(os.path.join(vstudio.builds_dir(), ".lock"), "w") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            code, events = run_main("build")
        self.assertEqual(code, vstudio.FAILED)
        self.assertIn("another vs build is running", events[-1]["error"])
        self.assertEqual(os.path.realpath(vstudio.export_dir()), before)
