"""Tests of scripts/stlink.py with stand-in clients: a made-up VS Studio checkout whose sidecart/control.py and
gem_control.py record their argv and answer as the real ones do (one JSON line; exit 0, 1 or 2), and relay folders
made the way relay.py makes them (a private folder with two FIFOs).

Gaps / not covered: the real clients and a real relay are not run here; that path was run by hand on 2026-12-08
against VS Studio's own Hatari bench (virtual_vs.py --sidecart-control, its emulated cartridge and relay): gem
status, screen and launch-studio, then Studio info, page, transport play and stop (the virtual VS-1680 followed),
screen, and the late-answer follow-up after launch-studio. The USB scan reads this host's /sys as it is."""
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import stlink  # noqa: E402

CLIENT = r'''
import json, os, sys
log = os.environ["STAND_IN_LOG"]
with open(log, "a") as f:
    f.write(json.dumps([os.path.basename(sys.argv[0])] + sys.argv[1:]) + "\n")
mode = os.environ.get("STAND_IN_MODE", "ok")
args = sys.argv[1:]
action = [a for a in args if not a.startswith("--") and a not in (os.environ.get("STAND_IN_PORT", ""),)]
if mode == "silent":
    sys.exit(0)
if mode == "declined":
    print(json.dumps({"result": "busy", "page": "Audio"})); sys.exit(2)
if mode == "timeout" and os.path.basename(sys.argv[0]) == "control.py":
    print("SidecarTridge received the request. Timed out waiting for VS Studio.", file=sys.stderr); sys.exit(1)
if mode == "late" and os.path.basename(sys.argv[0]) == "gem_control.py":
    sys.exit("GEM acknowledged the double-click, but Studio did not answer. Capture the desktop before trying another click.")
if "screen" in args:
    open(args[-1], "wb").write(b"\x89PNG stand-in")
print(json.dumps({"result": "ok", "page": "Arrange", "desk": 0, "strip": 1, "bank": 1, "track": 1, "pending": 0, "prompt": "none", "audio_waiting": 1}
                 if os.path.basename(sys.argv[0]) == "control.py" else
                 {"ok": True, "x": 10, "y": 20, "rez": 1, "version": {"version": "1", "shot": os.environ["STAND_IN_SHOT"]}
                  if os.environ.get("STAND_IN_SHOT") else None}))
'''


def run_main(*argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = stlink.main(list(argv))
    return code, [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]


def texts(events):
    return [e["text"] for e in events if e["ev"] == "log"]


class Link(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="stlink-test-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.home = os.path.join(self.tmp, "home")
        self.clients = os.path.join(self.tmp, "vs-studio-control")
        os.makedirs(os.path.join(self.clients, "sidecart"))
        os.makedirs(self.home)
        for name in ("control.py", "gem_control.py", "relay.py"):
            with open(os.path.join(self.clients, "sidecart", name), "w") as f:
                f.write(CLIENT)
        self.calls = os.path.join(self.tmp, "calls.jsonl")
        keep = {k: os.environ.get(k) for k in ("HOME", "ATARI_VSCONTROL", "ATARI_HOME", "ATARI_VS_LINK", "STAND_IN_LOG", "STAND_IN_MODE",
                                                 "STAND_IN_SHOT", "VS_STUDIO_WIFI_PSK", "PICO_HOST", "VS_STUDIO_DEBUG_LOG")}
        self.addCleanup(lambda: [os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v) for k, v in keep.items()])
        for k in ("ATARI_VS_LINK", "STAND_IN_MODE", "STAND_IN_SHOT", "VS_STUDIO_WIFI_PSK", "PICO_HOST", "VS_STUDIO_DEBUG_LOG"):
            os.environ.pop(k, None)
        os.environ.update({"HOME": self.home, "ATARI_VSCONTROL": self.clients, "ATARI_HOME": os.path.join(self.tmp, "data"),
                           "STAND_IN_LOG": self.calls})
        stlink.time.sleep = lambda s: None

    def relay(self, path):
        os.makedirs(path, mode=0o700)
        os.chmod(path, 0o700)
        for name in ("input", "output"):
            os.mkfifo(os.path.join(path, name), 0o600)
        return path

    def client_calls(self):
        with contextlib.suppress(OSError):
            with open(self.calls) as f:
                return [json.loads(x) for x in f]
        return []


class Status(Link):
    def test_status_names_the_clients_the_relays_and_the_wifi_settings_but_never_the_key(self):
        self.relay(os.path.join(self.home, "vs-studio-link"))
        os.environ.update({"VS_STUDIO_WIFI_PSK": "00" * 32, "PICO_HOST": "192.0.2.7"})
        code, events = run_main("status")
        self.assertEqual(code, stlink.OK)
        data = next(e for e in events if e["ev"] == "link")
        self.assertTrue(all(data["clients"].values()))
        self.assertEqual([(x["path"], x["live"]) for x in data["links"][:2]],
                         [(os.path.join(self.home, "vs-studio-link"), True), (os.path.join(self.home, "vs-wifi-link"), False)])
        self.assertEqual(data["wifi"], {"host": "192.0.2.7", "key_in_env": True})
        self.assertNotIn("00" * 32, json.dumps(events))
        self.assertIn(f"  relay {self.home}/vs-studio-link: LIVE", texts(events))

    def test_no_relay_says_how_the_operator_starts_one(self):
        code, events = run_main("status")
        self.assertEqual(code, stlink.OK)
        self.assertTrue(texts(events)[-1].startswith("no live relay: the operator starts one"))

    def test_a_folder_others_can_read_or_without_its_fifos_is_not_a_relay(self):
        loose = os.path.join(self.tmp, "loose")
        self.relay(loose)
        os.chmod(loose, 0o755)
        self.assertEqual(stlink.link_state(loose), (False, "not a private folder of this user (the clients refuse it)"))
        empty = os.path.join(self.tmp, "empty")
        os.makedirs(empty, mode=0o700)
        self.assertEqual(stlink.link_state(empty), (False, "no input FIFO"))


class Clients(Link):
    def test_studio_runs_control_py_on_the_one_live_relay_and_reports_its_reply(self):
        link = self.relay(os.path.join(self.home, "vs-studio-link"))
        code, events = run_main("studio", "page", "arrange")
        self.assertEqual(code, stlink.OK)
        (call,) = self.client_calls()
        self.assertEqual(call, ["control.py", "--link", link, "page", "arrange"])
        reply = next(e for e in events if e["ev"] == "link_reply")
        self.assertEqual((reply["channel"], reply["action"], reply["result"], reply["via"]), ("studio", "page", "ok", "link"))
        self.assertTrue(texts(events)[-1].startswith("VS Studio page: ok in "))
        self.assertIn("page Arrange", texts(events)[-1])
        self.assertIn("waiting for a Roland reply", texts(events)[-1])

    def test_a_live_emulator_relay_is_never_picked_without_link_and_blocks_the_default(self):
        emulated = self.relay(os.path.join(self.home, ".local", "state", "atari-vs1680", "session.abc", "studio.link"))
        real = self.relay(os.path.join(self.home, "vs-studio-link"))
        os.environ["ATARI_VS_LINK"] = real
        code, events = run_main("gem", "click", "1", "2")
        self.assertEqual(code, stlink.NOTHING)
        self.assertIn("VS-1680 emulator's relay is live", events[-1]["error"])
        self.assertEqual(self.client_calls(), [])
        self.assertEqual(run_main("gem", "--link", emulated, "status")[0], stlink.OK)
        self.assertEqual(self.client_calls()[0][:3], ["gem_control.py", "--link", emulated])

    def test_gem_passes_this_mod_as_the_bench_and_a_screen_gets_a_png_under_the_data_folder(self):
        link = self.relay(os.path.join(self.home, "vs-wifi-link"))
        code, events = run_main("gem", "screen")
        self.assertEqual(code, stlink.OK)
        (call,) = self.client_calls()
        self.assertEqual(call[:5], ["gem_control.py", "--link", link, "--bench", os.path.dirname(HERE)])
        png = call[-1]
        self.assertTrue(png.startswith(os.path.join(self.tmp, "data", "stlink", "shots")) and png.endswith("-gem.png"))
        self.assertEqual(next(e for e in events if e["ev"] == "link_reply")["reply"]["screen"], png)
        self.assertTrue(os.path.isfile(png))

    def test_two_live_relays_or_none_run_nothing_until_one_is_named(self):
        self.assertEqual(run_main("studio", "info")[0], stlink.NOTHING)
        a = self.relay(os.path.join(self.home, "vs-studio-link"))
        self.relay(os.path.join(self.home, "vs-wifi-link"))
        code, events = run_main("studio", "info")
        self.assertEqual(code, stlink.NOTHING)
        self.assertIn("two relays are live", events[-1]["error"])
        self.assertEqual(self.client_calls(), [])
        self.assertEqual(run_main("studio", "--link", a, "info")[0], stlink.OK)
        self.assertEqual(run_main("studio", "--link", a, "key", "-")[0], stlink.OK)  # the minus key itself
        os.environ["ATARI_VS_LINK"] = os.path.join(self.tmp, "gone")
        code, events = run_main("studio", "info")
        self.assertEqual((code, events[-1]["error"]), (stlink.NOTHING, f"ATARI_VS_LINK {self.tmp}/gone: absent"))

    def test_a_screen_after_a_move_onto_the_menu_bar_is_refused_until_a_press_closes_the_menu(self):
        link = self.relay(os.path.join(self.home, "vs-studio-link"))
        self.assertEqual(run_main("gem", "move", "84", "4")[0], stlink.OK)
        code, events = run_main("gem", "screen")
        self.assertEqual(code, stlink.NOTHING)
        self.assertIn("menu bar at 84,4", events[-1]["error"])
        self.assertEqual(run_main("gem", "--link", link, "screen")[0], stlink.NOTHING)  # same port, named
        self.assertEqual(run_main("gem", "move", "300", "100")[0], stlink.OK)  # may be inside the dropped menu
        self.assertEqual(run_main("gem", "screen")[0], stlink.NOTHING)
        self.assertEqual(run_main("gem", "click", "300", "100")[0], stlink.OK)
        self.assertEqual(run_main("gem", "screen")[0], stlink.OK)
        self.assertEqual(run_main("gem", "batch", "move 84 4", "wait 300", "move 100 30", "down l", "up l")[0], stlink.OK)
        self.assertEqual(run_main("gem", "screen")[0], stlink.OK)
        self.assertEqual(run_main("gem", "batch", "click 5 5 l", "move 30 2")[0], stlink.OK)
        self.assertEqual(run_main("gem", "screen")[0], stlink.NOTHING)
        # an accessory whose shot takes no AES lock (GEMCTL.ACC with shot=live) may be shot with the menu open
        os.environ["STAND_IN_SHOT"] = "live"
        before = len(self.client_calls())
        self.assertEqual(run_main("gem", "screen")[0], stlink.OK)
        self.assertEqual([c[-1] for c in self.client_calls()[before:]][:1], ["status"])  # asked first, then shot

    def test_wrong_arguments_run_no_client(self):
        self.relay(os.path.join(self.home, "vs-studio-link"))
        for argv in (("studio", "key", "--tty"), ("studio", "page", "-x"), ("studio", "click", "1"), ("studio", "dance"), ("gem", "drag", "1", "2"), ("studio",), ("gem", "screen", "a.png", "b.png")):
            self.assertEqual(run_main(*argv)[0], stlink.BAD_ARGS, argv)
        self.assertEqual(run_main("studio", "--wifi", "192.0.2.7", "info")[0], stlink.NOTHING)  # no key in the environment
        self.assertEqual(self.client_calls(), [])

    def test_a_declined_input_and_a_timeout_are_exit_3(self):
        self.relay(os.path.join(self.home, "vs-studio-link"))
        os.environ["STAND_IN_MODE"] = "declined"
        code, events = run_main("studio", "click", "500", "100")
        self.assertEqual(code, stlink.FAILED)
        self.assertEqual(next(e for e in events if e["ev"] == "link_reply")["result"], "busy")
        os.environ["STAND_IN_MODE"] = "silent"
        code, events = run_main("studio", "info")
        self.assertEqual(code, stlink.FAILED)
        self.assertIn("the client gave no reply", events[-1]["error"])
        os.environ["STAND_IN_MODE"] = "timeout"
        code, events = run_main("studio", "transport", "play")
        self.assertEqual(code, stlink.FAILED)
        self.assertEqual(events[-1]["error"], "studio transport: SidecarTridge received the request. Timed out waiting for VS Studio.")

    def test_launch_studio_asks_studio_s_state_again_but_never_repeats_the_double_click(self):
        link = self.relay(os.path.join(self.home, "vs-studio-link"))
        os.environ["STAND_IN_MODE"] = "late"
        code, events = run_main("gem", "launch-studio", "470", "58")
        self.assertEqual(code, stlink.OK)
        calls = self.client_calls()
        self.assertEqual([c[0] for c in calls], ["gem_control.py", "control.py"])
        self.assertEqual(calls[1], ["control.py", "--link", link, "state"])
        self.assertIn("VS Studio answered: page Arrange (on the 1. later state query)", texts(events)[-1])


if __name__ == "__main__":
    unittest.main()
