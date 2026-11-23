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


if __name__ == "__main__":
    unittest.main()
