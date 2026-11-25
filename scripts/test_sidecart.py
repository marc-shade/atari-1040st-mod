"""Tests of sidecart.py's host-side logic against recorded runner states (no device).

Gaps / not covered: nothing here talks to a cartridge; the states are the ones md-devops v1.1.0 reported on
2026-11-23 while STPROBE crashed under the TOS 1.00 runner."""
import unittest
from unittest import mock

import sidecart

BEFORE = {"active": True, "busy": False, "last_command": "PEXEC_LOAD", "last_exit_code": None,
          "last_finished_at_ms": 3045974, "last_started_at_ms": 3045830, "loaded_basepage": 41222}
BUSY = {"active": True, "busy": True, "last_command": "PEXEC_EXEC", "last_exit_code": None,
        "last_finished_at_ms": None, "last_started_at_ms": 3046011, "loaded_basepage": 41222}
# what the runner reported 65 s into a run whose program crashed: idle again, same exec, never finished
LOST = {"active": True, "busy": False, "last_command": "PEXEC_EXEC", "last_exit_code": None,
        "last_finished_at_ms": None, "last_started_at_ms": 3046011, "loaded_basepage": None}
DONE = {"active": True, "busy": False, "last_command": "PEXEC_EXEC", "last_exit_code": 0,
        "last_finished_at_ms": 3050000, "last_started_at_ms": 3046011, "loaded_basepage": 41222}


class Runner:
    def __init__(self, states):
        self.states = list(states)

    def runner(self):
        return self.states.pop(0) if len(self.states) > 1 else self.states[0]


class WaitExitTest(unittest.TestCase):
    def wait(self, states, timeout=30):
        with mock.patch.object(sidecart.time, "sleep", lambda s: None):
            return sidecart.wait_exit(Runner(states), BEFORE, sidecart.time.time(), timeout)

    def test_an_exit_code_ends_the_wait(self):
        r = self.wait([BUSY, BUSY, DONE])
        self.assertEqual(r["last_exit_code"], 0)
        self.assertFalse(r.get("lost"))

    def test_a_runner_idle_again_with_no_exit_is_a_lost_program_not_a_timeout(self):
        r = self.wait([BUSY, BUSY, LOST])
        self.assertIsNotNone(r)
        self.assertTrue(r["lost"])
        self.assertIsNone(r["last_exit_code"])

    def test_idle_before_the_exec_was_seen_busy_keeps_waiting(self):
        # the first poll can come before the runner picked the exec up
        r = self.wait([BEFORE, BUSY, DONE])
        self.assertEqual(r["last_exit_code"], 0)

    def test_a_stop_condition_ends_the_wait_while_the_runner_is_still_busy(self):
        polls = []
        with mock.patch.object(sidecart.time, "sleep", lambda s: None):
            r = sidecart.wait_exit(Runner([BUSY]), BEFORE, sidecart.time.time(), 30,
                                   on_tick=lambda: polls.append(1), stop=lambda: len(polls) >= 3)
        self.assertEqual(r, {"stopped": True})
        self.assertEqual(len(polls), 3)

    def test_an_exit_code_wins_over_the_stop_condition(self):
        with mock.patch.object(sidecart.time, "sleep", lambda s: None):
            r = sidecart.wait_exit(Runner([DONE]), BEFORE, sidecart.time.time(), 30, stop=lambda: True)
        self.assertEqual(r["last_exit_code"], 0)


class Back:
    """A cartridge after the ST restarted: runner states in turn, and meminfo answers (or errors) in turn."""
    def __init__(self, states, meminfos):
        self.states, self.meminfos, self.asked = list(states), list(meminfos), 0

    def runner(self):
        return self.states.pop(0) if len(self.states) > 1 else self.states[0]

    def meminfo(self):
        self.asked += 1
        a = self.meminfos.pop(0) if len(self.meminfos) > 1 else self.meminfos[0]
        if isinstance(a, Exception):
            raise a
        return a


NO_ANSWER = sidecart.ApiError(504, "gateway_timeout", "Runner did not respond within 10 s")


class WaitBackTest(unittest.TestCase):
    def wait(self, c, timeout=30):
        with mock.patch.object(sidecart.time, "sleep", lambda s: None), mock.patch.object(sidecart, "emit", lambda *a, **k: None):
            return sidecart.wait_back(c, timeout)

    def test_the_st_is_back_when_the_runner_is_idle_and_meminfo_answers(self):
        c = Back([BUSY, BUSY, LOST], [{"basepage": 0xFC0000}])
        seconds, m = self.wait(c)
        self.assertEqual(m, {"basepage": 0xFC0000})
        self.assertGreaterEqual(seconds, 0)
        self.assertEqual(c.asked, 1)          # meminfo is a command to the ST: not sent while the runner is busy

    def test_an_idle_runner_whose_st_does_not_answer_is_not_back_yet(self):
        c = Back([LOST], [NO_ANSWER, NO_ANSWER, {"basepage": 0xFC0000}])
        seconds, m = self.wait(c)
        self.assertEqual(m["basepage"], 0xFC0000)
        self.assertEqual(c.asked, 3)

    def test_an_inactive_runner_is_not_back(self):
        c = Back([{"active": False, "busy": False}], [{"basepage": 0xFC0000}])
        self.assertIsNone(self.wait(c, timeout=0.02))
        self.assertEqual(c.asked, 0)

    def test_none_when_the_st_never_answers(self):
        self.assertIsNone(self.wait(Back([LOST], [NO_ANSWER]), timeout=0.02))


class NoDevice:
    """A Client that must not be used: any call to the cartridge fails the test."""
    def __init__(self, host):
        self.host = host

    def __getattr__(self, name):
        raise AssertionError(f"the cartridge was called ({name}) before the gate refused")


class StwriteGateTest(unittest.TestCase):
    """Starting STWRITE through run, exec or load needs --yes, judged on the path the runner gets (norm_path),
    so spellings that only normalise to STWRITE (a long s, NBSP or NEL padding, '.' segments) are caught too."""
    SPELLINGS = ["/TOOLS/STWRITE.TOS", "/TOOLS/\u017ftwrite.tos", "\u00a0/TOOLS/STWRITE.TOS\u0085",
                 "TOOLS/./STWRITE.TOS/.", "\\tools\\stwrite.ttp"]

    def test_run_exec_and_load_refuse_stwrite_without_yes_and_touch_nothing(self):
        import io, contextlib, json
        for verb in ("run", "exec", "load"):
            for path in self.SPELLINGS:
                out = io.StringIO()
                with mock.patch.object(sidecart, "Client", NoDevice), mock.patch.object(sidecart, "DebugTail", NoDevice), \
                        contextlib.redirect_stdout(out):
                    rc = sidecart.main(["sidecart.py", verb, path, "A:\\X.ST"])
                self.assertEqual(rc, 4, (verb, path, out.getvalue()))
                err = [json.loads(line) for line in out.getvalue().splitlines() if '"error"' in line][-1]
                self.assertIn("STWRITE", err["error"])
                self.assertIn("--yes", err["error"])

    def test_with_yes_first_the_gate_lets_it_through_and_the_program_keeps_its_own_words(self):
        seen = []
        with mock.patch.object(sidecart, "cmd_exec", lambda c, p, cl, t: seen.append((p, cl)) or 0):
            rc = sidecart.main(["sidecart.py", "exec", "--yes", "/TOOLS/STWRITE.TOS", "--timeout", "9", "A:\\X.ST", "--yes"])
        self.assertEqual(rc, 0)
        self.assertEqual(seen, [("/TOOLS/STWRITE.TOS", "A:\\X.ST --yes")])

    def test_a_path_that_looks_like_an_option_is_refused_and_never_counts_as_the_yes(self):
        # as the mod builds st run with the path value '--yes' (and, last, a load of a program named like an option)
        for argv in (["exec", "--yes", "--timeout", "240", "/TOOLS/STWRITE.TOS"], ["exec", "--yes", "--yes", "--timeout", "9"],
                     ["load", "--yes", "--yes"], ["run", " -x"], ["exec", "--timeout", "9", "/TOOLS/STWRITE.TOS"]):
            with mock.patch.object(sidecart, "Client", NoDevice), mock.patch.object(sidecart, "DebugTail", NoDevice):
                rc, evs = run_main(argv)
            self.assertEqual(rc, 4, (argv, evs))
            self.assertIn("'-'", evs[-1]["error"], argv)

    def test_the_gate_judges_the_path_the_program_is_started_from(self):
        gated, started = [], []
        real = sidecart.start_gate
        with mock.patch.object(sidecart, "start_gate", lambda p: gated.append(p) or real(p)), \
                mock.patch.object(sidecart, "cmd_exec", lambda c, p, cl, t: started.append((p, cl, t)) or 0):
            for argv in (["exec", "/TOOLS/X.TOS", "--timeout", "9", "A:"], ["exec", "--yes", "/TOOLS/STWRITE.TOS", "--timeout", "9"]):
                self.assertEqual(run_main(argv)[0], 0)
        self.assertEqual(gated, [p for p, _, _ in started])
        self.assertEqual(started, [("/TOOLS/X.TOS", "A:", 9.0), ("/TOOLS/STWRITE.TOS", "", 9.0)])

    def test_a_timeout_without_its_value_is_bad_arguments(self):
        with mock.patch.object(sidecart, "Client", NoDevice):
            self.assertEqual(run_main(["exec", "/TOOLS/X.TOS", "--timeout"])[0], 4)

    def test_other_programs_need_no_yes(self):
        self.assertIsNone(sidecart.start_gate("/TOOLS/BOARDPRB.TOS"))
        self.assertIsNone(sidecart.start_gate("/TOOLS/STWRITEX.TOS"))


def run_main(argv):
    import io, contextlib, json
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        rc = sidecart.main(["sidecart.py", *argv])
    return rc, [json.loads(x) for x in out.getvalue().splitlines() if x.startswith("{")]


class Recorder:
    """A Client that records the destructive calls and answers them as md-devops does."""
    def __init__(self, host):
        self.host, self.calls = host, []

    def rm(self, rel):
        self.calls.append(("rm", rel))
        return 200, {}

    def rmdir(self, rel):
        self.calls.append(("rmdir", rel))
        return 200, {}

    def reset(self):
        self.calls.append(("reset",))
        return 202, {"ok": True}


class ConfirmTest(unittest.TestCase):
    """rm, rmdir and reset delete with no backup or reset the ST: the worker refuses them without --yes (G03)."""

    def test_rm_rmdir_and_reset_refuse_without_yes_and_contact_nothing(self):
        for argv in (["rm", "/STUDIO.INF"], ["rmdir", "/OLD"], ["reset"]):
            with mock.patch.object(sidecart, "Client", NoDevice):
                rc, evs = run_main(argv)
            self.assertEqual(rc, 4, argv)
            self.assertIn("--yes", evs[-1]["error"])

    def test_with_yes_they_run(self):
        made = []

        def client(host):
            made.append(Recorder(host))
            return made[-1]

        for argv, call in ((["rm", "/STUDIO.INF", "--yes"], ("rm", "/STUDIO.INF")), (["rmdir", "--yes", "/OLD"], ("rmdir", "/OLD")),
                           (["reset", "--yes"], ("reset",))):
            with mock.patch.object(sidecart, "Client", client):
                rc, evs = run_main(argv)
            self.assertEqual(rc, 0, (argv, evs))
            self.assertEqual(made[-1].calls, [call])


class RemoveClient:
    """md-devops for cmd_remove: listings from files {path: bytes}, and files that read differently from their second
    download on."""
    def __init__(self, files, dirs=(), later=None, order=None):
        self.host = "fake"
        self.files, self.dirs, self.later = dict(files), set(dirs), dict(later or {})
        self.gets, self.calls = {}, []
        self.order = order if order is not None else []

    def ls(self, path):
        path = sidecart.norm_path(path)
        entries = [{"name": p.rsplit("/", 1)[1], "size": len(b), "is_dir": False}
                   for p, b in self.files.items() if (p.rsplit("/", 1)[0] or "/") == path]
        entries += [{"name": d.rsplit("/", 1)[1], "size": 0, "is_dir": True}
                    for d in self.dirs if (d.rsplit("/", 1)[0] or "/") == path]
        return {"entries": entries, "truncated": False}

    def get(self, p):
        n = self.gets[p] = self.gets.get(p, 0) + 1
        return self.later[p] if n > 1 and p in self.later else self.files[p]

    def rm(self, p):
        self.calls.append(("rm", p))
        self.order.append("rm")
        return 200, {}

    def rmdir(self, p):
        self.calls.append(("rmdir", p))
        self.order.append("rmdir")
        return 200, {}


class RemoveTest(unittest.TestCase):
    """sidecart.py remove: the same backup rules as card remove (G04)."""
    TREE = {"/GAMES/A.PRG": b"OLD!", "/GAMES/B.DAT": b"bytes of B"}

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.backup = sidecart.os.path.join(self.tmp.name, "backup")
        self.events = []
        self.quiet = mock.patch.object(sidecart, "emit", lambda ev, **k: self.events.append((ev, k)))
        self.quiet.start()

    def tearDown(self):
        self.quiet.stop()
        self.tmp.cleanup()

    def test_the_folder_goes_once_every_backup_is_on_the_disk_and_checked_again(self):
        order = []
        c = RemoveClient(self.TREE, ["/GAMES"], order=order)
        real_fsync = sidecart.os.fsync
        with mock.patch.object(sidecart.os, "fsync", lambda fd: (order.append("fsync"), real_fsync(fd))[1]):
            self.assertEqual(sidecart.cmd_remove(c, "/GAMES", self.backup, None), 0)
        self.assertEqual(c.calls, [("rm", "/GAMES/A.PRG"), ("rm", "/GAMES/B.DAT"), ("rmdir", "/GAMES")])
        self.assertLess(order.index("fsync"), order.index("rm"))
        self.assertEqual(c.gets, {"/GAMES/A.PRG": 2, "/GAMES/B.DAT": 2})

    def test_a_file_replaced_after_its_backup_is_not_deleted(self):
        c = RemoveClient(self.TREE, ["/GAMES"], later={"/GAMES/A.PRG": b"NEW!"})
        self.assertNotEqual(sidecart.cmd_remove(c, "/GAMES", self.backup, None), 0)
        self.assertEqual(c.calls, [])
        self.assertIn("/GAMES/A.PRG", self.events[-1][1]["error"])

    def test_an_existing_backup_file_is_never_overwritten(self):
        os_ = sidecart.os
        os_.makedirs(os_.path.join(self.backup, "GAMES"))
        keep = os_.path.join(self.backup, "GAMES", "A.PRG")
        with open(keep, "wb") as f:
            f.write(b"an earlier backup")
        c = RemoveClient(self.TREE, ["/GAMES"])
        self.assertNotEqual(sidecart.cmd_remove(c, "/GAMES", self.backup, None), 0)
        self.assertEqual(c.calls, [])
        with open(keep, "rb") as f:
            self.assertEqual(f.read(), b"an earlier backup")

    def test_a_link_inside_the_backup_folder_is_not_followed(self):
        os_ = sidecart.os
        outside = os_.path.join(self.tmp.name, "outside")
        os_.makedirs(outside)
        os_.makedirs(self.backup)
        os_.symlink(outside, os_.path.join(self.backup, "GAMES"))
        c = RemoveClient(self.TREE, ["/GAMES"])
        self.assertNotEqual(sidecart.cmd_remove(c, "/GAMES", self.backup, None), 0)
        self.assertEqual(c.calls, [])
        self.assertEqual(os_.listdir(outside), [])


class FakeSock:
    """A connection to /debug/log: recv hands out the scripted reads in turn. When the script is used up it is
    end of stream, unless silent: then a read with a timeout times out, and a read without one would block forever
    (recorded, and answered as end of stream so the test ends)."""
    def __init__(self, reads, silent=False):
        self.reads, self.silent = list(reads), silent
        self.timeout, self.blocked = "unset", False

    def sendall(self, data):
        pass

    def settimeout(self, t):
        self.timeout = t

    def recv(self, n):
        if self.reads:
            return self.reads.pop(0)
        if self.silent:
            if self.timeout is None:
                self.blocked = True
                return b""
            raise sidecart.socket.timeout("timed out")
        return b""

    def shutdown(self, how):
        pass

    def close(self):
        pass


HEAD = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\nConnection: close\r\n\r\n"


class DebugTailTest(unittest.TestCase):
    """The debug stream reader (G15)."""

    def tail(self, sock):
        t = sidecart.DebugTail("fake")
        with mock.patch.object(sidecart.socket, "create_connection", lambda *a, **k: sock), \
                mock.patch.object(sidecart.select, "select", lambda r, w, x, t=None: (r, [], [])):
            t.run()                     # in this thread: the test waits for it to end
        return t

    def test_body_bytes_that_came_with_the_headers_are_not_lost_at_end_of_stream(self):
        t = self.tail(FakeSock([HEAD + b"c\r\nD 160 0 0 1\n\r\n0\r\n\r\n"]))
        self.assertEqual(t.take(), ["D 160 0 0 1"])
        self.assertIsNone(t.error)

    def test_any_split_of_the_stream_gives_the_same_lines(self):
        body = b"8\r\nS start\n\r\n11\r\nT 0 0 9 9 0\nG 80 \r\n8\r\n2 9 512\n\r\n0\r\n\r\n"
        whole = HEAD + body
        t = self.tail(FakeSock([whole[i:i + 1] for i in range(len(whole))]))
        self.assertEqual(t.take(), ["S start", "T 0 0 9 9 0", "G 80 2 9 512"])
        self.assertIsNone(t.error)

    def test_a_stream_cut_off_before_its_last_chunk_keeps_its_lines_and_says_so(self):
        t = self.tail(FakeSock([HEAD + b"8\r\nreset 0\n\r\n", b"4\r\nT 0 \r\n"]))
        self.assertEqual(t.take(), ["reset 0", "T 0 "])
        self.assertIn("closed", t.error)

    def test_wait_open_names_a_stream_still_not_open_after_the_wait(self):
        t = sidecart.DebugTail("fake")           # never started: as a name lookup that hangs looks from outside
        self.assertIn("did not open", t.wait_open(0.01))
        t.opened.set()
        self.assertIsNone(t.wait_open(0.01))
        t.error = "debug stream refused: HTTP/1.1 404 Not Found"
        self.assertEqual(t.wait_open(0.01), t.error)

    def test_a_server_that_never_sends_headers_times_out_instead_of_hanging(self):
        sock = FakeSock([], silent=True)
        t = self.tail(sock)
        self.assertFalse(sock.blocked, "the header read had no timeout")
        self.assertIn("headers", t.error)
        self.assertTrue(t.opened.is_set())


class Emu:
    """A cartridge for ensure_emutos, launch and cmd_exec: meminfo answers in turn (an Exception is raised), runner
    states in turn, and an exec that can fail."""
    def __init__(self, meminfos=({"basepage": 0xFC0000},), states=(BEFORE,), exec_error=None):
        self.host = "fake"
        self.meminfos, self.states, self.exec_error = list(meminfos), list(states), exec_error
        self.calls = []

    def meminfo(self):
        a = self.meminfos.pop(0) if len(self.meminfos) > 1 else self.meminfos[0]
        if isinstance(a, Exception):
            raise a
        return a

    def runner(self):
        return self.states.pop(0) if len(self.states) > 1 else self.states[0]

    def load(self, path, cmdline=""):
        self.calls.append("load")
        return 200, {"basepage": 41222}

    def exec_(self):
        self.calls.append("exec")
        if self.exec_error:
            raise self.exec_error
        return 202, {"ok": True}

    def unload(self):
        self.calls.append("unload")
        return 200, {"basepage": 41222}


LOADED = {"active": True, "busy": False, "last_command": "PEXEC_LOAD", "last_exit_code": None,
          "last_finished_at_ms": 3045974, "loaded_basepage": 41222}


class RecoveryTest(unittest.TestCase):
    """ensure_emutos, launch and cmd_exec when the cartridge answers badly or not at all (G18)."""

    def setUp(self):
        self.events = []
        self.patches = [mock.patch.object(sidecart, "emit", lambda ev, **k: self.events.append((ev, k))),
                        mock.patch.object(sidecart.time, "sleep", lambda s: None)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def logs(self):
        return " | ".join(k.get("text") or k.get("error") or "" for _, k in self.events)

    def test_a_meminfo_reply_without_the_os_header_is_a_no_not_a_crash(self):
        notes = []
        self.assertFalse(sidecart.ensure_emutos(Emu([{"membottom": 40960}]), notes=notes))
        self.assertIn("OS header", notes[-1])

    def test_a_failed_first_meminfo_is_a_no_with_its_reason(self):
        notes = []
        self.assertFalse(sidecart.ensure_emutos(Emu([NO_ANSWER]), notes=notes))
        self.assertIn("Runner did not respond", notes[-1])

    def test_errors_while_waiting_for_emutos_are_reported(self):
        c = Emu([{"basepage": 0xFC0000}, NO_ANSWER], states=[BEFORE])
        notes = []
        self.assertFalse(sidecart.ensure_emutos(c, wait=0.05, notes=notes))
        self.assertIn("Runner did not respond", self.logs())
        self.assertIn("Runner did not respond", notes[-1])

    def test_an_exec_refused_after_a_load_frees_the_loaded_program(self):
        c = Emu(states=[BEFORE, LOADED], exec_error=sidecart.ApiError(409, "runner_inactive", "runner not active"))
        with self.assertRaises(sidecart.ApiError) as cm:
            sidecart.launch(c, "/TOOLS/X.TOS", "")
        self.assertEqual(c.calls, ["load", "exec", "unload"])
        self.assertIn("freed", cm.exception.message)

    def test_a_lost_exec_answer_while_the_program_runs_leaves_its_memory_alone(self):
        c = Emu(states=[BEFORE, BUSY], exec_error=sidecart.ApiError(0, "unreachable", "timed out"))
        with self.assertRaises(sidecart.ApiError) as cm:
            sidecart.launch(c, "/TOOLS/X.TOS", "")
        self.assertNotIn("unload", c.calls)
        self.assertEqual(cm.exception.code, "exec_uncertain")
        self.assertIn("may be running", cm.exception.message)

    def test_exec_does_not_free_the_memory_of_a_program_that_may_still_run(self):
        class NoTail:
            def __init__(self, host): self.opened = __import__("threading").Event()
            def start(self): self.opened.set()
            def wait_open(self, s=10): return None
            def take(self): return []
            def stop(self): pass
        c = Emu(states=[BEFORE, BUSY])
        with mock.patch.object(sidecart, "DebugTail", NoTail):
            rc = sidecart.cmd_exec(c, "/TOOLS/X.TOS", "", 0.01)
        self.assertEqual(rc, 6)
        self.assertNotIn("unload", c.calls)
        self.assertIn("unload", self.events[-1][1]["error"])      # tells how to free it once the program ended


class Clock:
    """time for sidecart: sleeping moves the clock, so the 15 s drain after an exit takes no real time."""
    def __init__(self):
        self.t = 1_000_000.0

    def time(self):
        return self.t

    def sleep(self, s):
        self.t += s


class LinesTail:
    """A debug stream that delivers the given lines at the first take."""
    lines = []

    def __init__(self, host):
        self.pending = list(LinesTail.lines)

    def start(self):
        pass

    def wait_open(self, s=10):
        return None

    def take(self):
        out, self.pending = self.pending, []
        return out

    def stop(self):
        pass


class Disk:
    """md-devops around one STIMAGE or STWRITE run that exits 0: the card holds files {path: bytes}."""
    def __init__(self, files=None):
        self.host = "fake"
        self.files = dict(files or {})
        self.states = [BEFORE, BEFORE, DONE]

    def ls(self, path):
        return {"entries": [], "truncated": False}

    def runner(self):
        return self.states.pop(0) if len(self.states) > 1 else self.states[0]

    def load(self, path, cmdline=""):
        return 200, {"basepage": 41222}

    def exec_(self):
        return 202, {"ok": True}

    def unload(self):
        return 200, {"basepage": 41222}

    def get(self, rel):
        return self.files[rel]

    def put(self, rel, data, overwrite=False):
        self.files[rel] = bytes(data)
        return 200, {}


IMAGE = bytes(737280)   # 80 x 2 x 9 x 512


class DiskVerdictTest(unittest.TestCase):
    """A disk job is called complete only with evidence from the ST: its geometry and every track, or its own D line
    vouching for every track and byte (G19)."""

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.events = []
        self.patches = [mock.patch.object(sidecart, "emit", lambda ev, **k: self.events.append((ev, k))),
                        mock.patch.object(sidecart, "time", Clock()),
                        mock.patch.object(sidecart, "DebugTail", LinesTail),
                        mock.patch.object(sidecart, "ensure_tool", lambda c, local, remote: remote),
                        mock.patch.object(sidecart, "ensure_emutos", lambda c, **k: True)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def image(self, lines):
        LinesTail.lines = lines
        out = sidecart.os.path.join(self.tmp.name, "X.ST")
        rc = sidecart.cmd_image(Disk({"/FLOPPIES/X.ST": IMAGE}), "X", "/FLOPPIES", "C", out, "local", "/TOOLS/STIMAGE.TOS",
                                900, False)
        return rc, [k for ev, k in self.events if ev == "image_done"][-1]

    def write(self, lines):
        LinesTail.lines = lines
        img = sidecart.os.path.join(self.tmp.name, "IN.ST")
        with open(img, "wb") as f:
            f.write(IMAGE)
        rc = sidecart.cmd_write(Disk(), img, True, False, False, "C", "/TOOLS/STWRITE.ST", "local", "/TOOLS/STWRITE.TOS", 1500)
        return rc, [k for ev, k in self.events if ev == "write_done"][-1]

    def test_an_image_with_no_word_from_the_st_is_not_complete(self):
        rc, done = self.image([])
        self.assertEqual((rc, done["verdict"]), (1, "partial"))

    def test_an_image_whose_track_lines_were_lost_is_complete_on_the_st_s_d_line(self):
        rc, done = self.image(["G 80 2 9 512 bpb", "D 160 0 0 737280"])
        self.assertEqual((rc, done["verdict"]), (0, "complete"))

    def test_an_image_without_a_geometry_line_is_complete_when_the_d_line_vouches_for_every_byte(self):
        rc, done = self.image(["D 160 0 0 737280"])
        self.assertEqual((rc, done["verdict"], done["expected_bytes"]), (0, "complete", 737280))

    def test_an_image_whose_d_line_counts_no_tracks_is_not_complete(self):
        rc, done = self.image(["G 80 2 9 512 bpb", "D 0 0 0 0"])
        self.assertEqual((rc, done["verdict"]), (1, "partial"))

    def test_a_write_whose_d_line_counts_no_tracks_is_not_complete(self):
        rc, done = self.write(["G 80 2 9 512 size", "D 0 0 0 0"])
        self.assertEqual((rc, done["verdict"]), (1, "partial"))

    def test_a_write_whose_track_lines_were_lost_is_complete_on_the_st_s_d_line(self):
        rc, done = self.write(["G 80 2 9 512 size", "D 160 0 0 737280"])
        self.assertEqual((rc, done["verdict"]), (0, "complete"))


class WrongAppTest(unittest.TestCase):
    """A 404 without md-devops's error envelope comes from another app on the cartridge: exit 2, the code the mod
    answers with its which-app hint (G24)."""
    FOREIGN = sidecart.ApiError(404, "http_404", "<html>File Manager</html>")

    def test_a_foreign_404_exits_2_and_says_devops_is_not_answering(self):
        foreign = self.FOREIGN

        class Other(NoDevice):
            def meminfo(self):
                raise foreign
        with mock.patch.object(sidecart, "Client", Other):
            rc, evs = run_main(["meminfo"])
        self.assertEqual(rc, 2)
        self.assertIn("DevOps", evs[-1]["hint"])

    def test_devops_s_own_404_stays_a_refusal(self):
        class Missing(NoDevice):
            def meminfo(self):
                raise sidecart.ApiError(404, "not_found", "no such route")
        with mock.patch.object(sidecart, "Client", Missing):
            self.assertEqual(run_main(["meminfo"])[0], 3)

    def test_exec_against_another_app_exits_2(self):
        foreign = self.FOREIGN

        class Other(Emu):
            def load(self, path, cmdline=""):
                raise foreign

        class NoTail:
            def __init__(self, host): self.opened = __import__("threading").Event()
            def start(self): self.opened.set()
            def wait_open(self, s=10): return None
            def stop(self): pass
        with mock.patch.object(sidecart, "DebugTail", NoTail), mock.patch.object(sidecart, "emit", lambda *a, **k: None):
            self.assertEqual(sidecart.cmd_exec(Other(), "/TOOLS/X.TOS", "", 5), 2)


if __name__ == "__main__":
    unittest.main()
