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


if __name__ == "__main__":
    unittest.main()
