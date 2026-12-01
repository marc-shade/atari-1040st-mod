"""Tests of the decisions in atari/test_cart_hatari.py (the Hatari cart suite) that need no Hatari: when a failed first
AUTO boot is the known ST-side start fault (task 3d), how auto_boot redoes it, and the cap on how many a run may
have. The cart.log entries are shaped like the real ones (task 3c lead run, task 3d k285). Importing the suite module
starts nothing and collects no Hatari case (only the names below are imported)."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "atari"))
sys.path.insert(0, HERE)
import test_cart_hatari as suite  # noqa: E402


def entry(n, cmd, site="gemdrive-ram", dup=False):
    return {"n": n, "t": 1796009921.0 + n, "site": site, "cmd": cmd, "write": False, "size": 0, "token": "0x0",
            "d3": "0x0000a936", "d4": "0x00000000", "d5": "0x00000000", "muted": False, "dup": dup, "mode": "gemdrive"}


BOOT = [entry(1, "0x0001", "main-ram"), entry(2, "0x0450", "main-ram"), entry(3, "0x0401", "gemdrive-ram")]


def lead_shape():
    """the lead's failing run: LOCK/UNLOCK pairs, the log ends at an UNLOCK (bus error PC $FC60E0 followed)"""
    return BOOT + [entry(4, "0x0403"), entry(5, "0x0404"), entry(6, "0x0403"), entry(7, "0x0404")]


def k285_shape():
    """k285: the log ends at a LOCK (bus error PC $FC9378 followed)"""
    return BOOT + [entry(4, "0x0403"), entry(5, "0x0404"), entry(6, "0x0403")]


class Decision(unittest.TestCase):
    def test_lead_shape_ending_at_unlock_is_a_fault(self):
        self.assertTrue(suite.auto_start_fault("1.04", True, lead_shape(), []))

    def test_k285_shape_ending_at_lock_is_a_fault(self):
        # the decision takes no bus error input (it does not read hatari.log): a run with no bus error line is this
        # same input, and AutoBoot.test_fault_with_no_bus_error_says_so covers how auto_boot records one
        self.assertTrue(suite.auto_start_fault("1.04", True, k285_shape(), []))

    def test_reason_says_what_was_checked(self):
        why = suite.auto_start_fault("1.04", True, k285_shape(), [])
        self.assertIn("2 LOCK", why)
        self.assertIn("no GEMDRIVE file command", why)

    def test_tos_100_is_not(self):
        self.assertIsNone(suite.auto_start_fault("1.00", True, lead_shape(), []))

    def test_a_file_command_is_not(self):
        log = lead_shape() + [entry(8, "0x043d")]
        self.assertIsNone(suite.auto_start_fault("1.04", True, log, []))

    def test_a_repeated_file_command_does_not_count(self):
        log = lead_shape() + [entry(8, "0x043d", dup=True)]
        self.assertTrue(suite.auto_start_fault("1.04", True, log, []))

    def test_a_cart_error_event_is_not(self):
        err = {"ev": "cart", "state": "error", "why": "release failed"}
        self.assertIsNone(suite.auto_start_fault("1.04", True, lead_shape(), [err]))

    def test_another_outcome_is_not(self):
        self.assertIsNone(suite.auto_start_fault("1.04", False, lead_shape(), []))

    def test_no_lock_from_gemdrive_ram_is_not(self):
        log = BOOT + [entry(4, "0x0403", "main-ram"), entry(5, "0x0404", "main-ram")]
        self.assertIsNone(suite.auto_start_fault("1.04", True, log, []))
        self.assertIsNone(suite.auto_start_fault("1.04", True, BOOT, []))


class Cap(unittest.TestCase):
    def test_one_fault_is_within_the_known_rate(self):
        self.assertIsNone(suite.auto_fault_cap([("dlist104", "no bus error", "retried")]))

    def test_two_faults_exceed_it(self):
        msg = suite.auto_fault_cap([("dlist104", "no bus error", "retried"), ("rccheck104", "x", "retried")])
        self.assertIn("2 in 855", msg)
        self.assertIn("hold", msg)
        self.assertIn("2 cases (dlist104, rccheck104)", msg)

    def test_one_case_whose_retry_failed_is_one_case(self):
        # M3e-3: its two records (retried, retry failed) are one case; the case fails by itself
        faults = [("dlist104", "no bus error", "retried"), ("dlist104", "no bus error", "retry failed")]
        self.assertIsNone(suite.auto_fault_cap(faults))
        self.assertEqual(suite.fault_cases(faults), ["dlist104"])

    def test_the_summary_counts_faults_and_cases(self):
        faults = [("dlist104", "no bus error", "retried"), ("dlist104", "no bus error", "retry failed")]
        with mock.patch.object(suite, "AUTO_FAULTS", faults), \
                mock.patch.object(suite, "CASES", {"fake": (lambda w, check, tos: check("fake", True, "ok"), "1.04")}), \
                mock.patch.object(suite.shutil, "which", return_value="/usr/bin/hatari"), \
                mock.patch.object(suite, "LEDGER", []), \
                mock.patch("builtins.print") as said:
            with tempfile.TemporaryDirectory() as d:
                self.assertEqual(suite.main(["x", "--work", d, "fake"]), 0)
        lines = [str(c.args[0]) for c in said.call_args_list if c.args]
        summary = [x for x in lines if x.startswith("cart hatari tests:")]
        self.assertEqual(len(summary), 1, lines)
        self.assertIn("2 AUTO start faults in 1 case;", summary[0])
        self.assertFalse([x for x in lines if x.startswith("FAIL ")], lines)

    def test_main_exits_non_zero_with_every_case_passed(self):
        with mock.patch.object(suite, "AUTO_FAULTS", [("a", "no bus error", "retried"), ("b", "no bus error", "retried")]), \
                mock.patch.object(suite, "CASES", {"fake": (lambda w, check, tos: check("fake", True, "ok"), "1.04")}), \
                mock.patch.object(suite.shutil, "which", return_value="/usr/bin/hatari"), \
                mock.patch.object(suite, "LEDGER", []):
            with tempfile.TemporaryDirectory() as d:
                self.assertEqual(suite.main(["x", "--work", d, "fake"]), 1)

    def test_main_exits_zero_with_one_fault(self):
        with mock.patch.object(suite, "AUTO_FAULTS", [("a", "no bus error", "retried")]), \
                mock.patch.object(suite, "CASES", {"fake": (lambda w, check, tos: check("fake", True, "ok"), "1.04")}), \
                mock.patch.object(suite.shutil, "which", return_value="/usr/bin/hatari"), \
                mock.patch.object(suite, "LEDGER", []):
            with tempfile.TemporaryDirectory() as d:
                self.assertEqual(suite.main(["x", "--work", d, "fake"]), 0)


class Frames(unittest.TestCase):
    def test_two_suite_processes_get_different_folders_for_the_same_case(self):
        # two runs with different --work folders whose last component and case name agree (task 3d concern 3)
        with mock.patch.object(suite.os, "getpid", return_value=111):
            a = suite.frames_folder("/dev/shm", "/x/one/dlist104", "dlist104")
        with mock.patch.object(suite.os, "getpid", return_value=222):
            b = suite.frames_folder("/dev/shm", "/y/two/dlist104", "dlist104")
        self.assertNotEqual(a, b)

    def test_cases_of_one_process_stay_apart(self):
        self.assertNotEqual(suite.frames_folder("/dev/shm", "/x/dlist104", "dlist104"),
                            suite.frames_folder("/dev/shm", "/x/dlist104", "dlist104-retry"))


class FakeServe:
    """stands in for Serve: a run folder holding the cart.log and hatari.log that boot number n should leave"""
    boots = []          # one dict per boot, taken in order: {"log": [...], "bus": [...], "errors": [...], "done": bool}
    made = []

    def __init__(self, work, name, *args, card=None, env=None):
        self.name = name
        self.spec = FakeServe.boots[len(FakeServe.made)]
        FakeServe.made.append(self)
        self.run = tempfile.mkdtemp(prefix="fakeserve")
        self.card = self.run
        with open(os.path.join(self.run, "cart.log"), "w") as f:
            for e in self.spec["log"]:
                f.write(json.dumps(e) + "\n")
        with open(os.path.join(self.run, "hatari.log"), "w") as f:
            for line in self.spec["bus"]:
                f.write(line + "\n")
        self.finished = False

    def running(self, seconds=30):
        return {"ev": "emu", "state": "running"}

    def events(self, ev=None, state=None):
        return [e for e in self.spec["errors"] if (ev is None or e["ev"] == ev) and (state is None or e.get("state") == state)]

    def short(self, *a, timeout=60):
        return 0, {}

    def stop(self):
        return 0, 0


def run_boot(tos, boots):
    FakeServe.boots, FakeServe.made = boots, []
    suite.AUTO_FAULTS.clear()
    suite.BOOT_FAULTS.clear()
    with tempfile.TemporaryDirectory() as work, mock.patch.object(suite, "Serve", FakeServe), \
            mock.patch.object(suite.time, "sleep", lambda s: None):
        prg = os.path.join(work, "X.PRG")
        with open(prg, "wb") as f:
            f.write(b"\x60\x1a" + bytes(40))
        out = suite.auto_boot(work, "dlist104", tos, [(prg, "X.PRG")], {}, lambda s: s.spec["done"], seconds=0.2)
    return out[1], len(FakeServe.made)


BAD = {"log": k285_shape(), "bus": ["WARN : Bus Error writing at address $fc936e, PC=$fc9378 addr_e3=fc9378"],
       "errors": [], "done": False}
GOOD = {"log": lead_shape() + [entry(8, "0x043d")], "bus": [], "errors": [], "done": True}


class AutoBoot(unittest.TestCase):
    def test_fault_then_good_boot_passes_and_is_counted(self):
        why, boots = run_boot("1.04", [BAD, GOOD])
        self.assertIsNone(why)
        self.assertEqual(boots, 2)
        self.assertEqual(suite.AUTO_FAULTS, [("dlist104", "WARN : Bus Error writing at address $fc936e, PC=$fc9378 addr_e3=fc9378",
                                              "retried")])

    def test_fault_with_no_bus_error_says_so(self):
        quiet = dict(BAD, bus=[])
        why, boots = run_boot("1.04", [quiet, GOOD])
        self.assertIsNone(why)
        self.assertEqual(suite.AUTO_FAULTS[0][1], "no bus error")

    def test_two_faults_fail_with_retry_failed_and_no_third_boot(self):
        why, boots = run_boot("1.04", [BAD, BAD])
        self.assertIn("never came", why)
        self.assertEqual(boots, 2)
        self.assertEqual([r[2] for r in suite.AUTO_FAULTS], ["retried", "retry failed"])

    def test_tos_100_bus_error_that_is_not_known_is_not_redone(self):
        why, boots = run_boot("1.00", [BAD, GOOD])
        self.assertIn("bus error", why)
        self.assertEqual(boots, 1)
        self.assertEqual(suite.AUTO_FAULTS, [])

    def test_a_good_first_boot_records_nothing(self):
        why, boots = run_boot("1.04", [GOOD])
        self.assertIsNone(why)
        self.assertEqual((boots, suite.AUTO_FAULTS), (1, []))

    def test_a_cart_error_event_is_not_redone(self):
        err = dict(BAD, errors=[{"ev": "cart", "state": "error"}])
        why, boots = run_boot("1.04", [err, GOOD])
        self.assertIn("bus error", why)
        self.assertEqual(boots, 1)


class LaunchFaults100(unittest.TestCase):
    """launch_fault_problems_100: the faults a TOS 1.00 launch from a D: window may leave (dlaunch100)"""
    BUS = ("Bus", "writing", 0, 16699208)
    RESTART2 = ["restart", "restart"]

    def test_bus_error_per_launch_with_restarts_passes(self):
        self.assertEqual(suite.launch_fault_problems_100([self.BUS, self.BUS], self.RESTART2), [])

    def test_bus_error_then_halt_with_more_faults_passes(self):
        self.assertEqual(suite.launch_fault_problems_100([self.BUS, ("Address", "reading", 1, 0xFC4D96)], ["halt"]), [])

    def test_address_error_after_the_bus_errors_then_restarts_passes(self):
        """2026-12-01 failing run on 52413e6 (1 of 5): bus error twice, an address error reading $61024E75 at PC
        $FC583A in ROM, and GEM started again after both launches"""
        fl = [self.BUS, self.BUS, ("Address", "reading", 1627541109, 16537658)]
        self.assertEqual(suite.launch_fault_problems_100(fl, self.RESTART2), [])

    def test_address_error_before_a_bus_error_fails(self):
        fl = [self.BUS, ("Address", "reading", 1627541109, 16537658), self.BUS]
        self.assertTrue(suite.launch_fault_problems_100(fl, self.RESTART2))

    def test_address_error_outside_rom_fails(self):
        fl = [self.BUS, self.BUS, ("Address", "reading", 1627541109, 0x1000)]
        self.assertTrue(suite.launch_fault_problems_100(fl, self.RESTART2))

    def test_address_error_writing_fails(self):
        fl = [self.BUS, self.BUS, ("Address", "writing", 1627541109, 16537658)]
        self.assertTrue(suite.launch_fault_problems_100(fl, self.RESTART2))

    def test_two_address_errors_fail(self):
        a = ("Address", "reading", 1627541109, 16537658)
        self.assertTrue(suite.launch_fault_problems_100([self.BUS, self.BUS, a, a], self.RESTART2))

    def test_another_bus_error_fails(self):
        fl = [self.BUS, self.BUS, ("Bus", "writing", 0x1FFC0A4A, 0xFC4D96)]
        self.assertTrue(suite.launch_fault_problems_100(fl, self.RESTART2))

    def test_missing_bus_error_fails(self):
        self.assertTrue(suite.launch_fault_problems_100([self.BUS], self.RESTART2))


def run_folder(files):
    """a fake serve whose run folder holds files {name: text}"""
    d = tempfile.mkdtemp(prefix="t7run")
    for n, text in files.items():
        with open(os.path.join(d, n), "w", encoding="latin-1") as f:
            f.write(text)
    return type("S", (), {"run": d})()


def e_line(v):
    """the debugger's answer to e, as hatari.out holds it"""
    return f"= %{v:b} (bin), #{v} (dec), ${v:x} (hex)\n"


class Task7Helpers(unittest.TestCase):
    """pexec_watch's records, GEMDOS's memory lists, the fault lines and the mouse keys (task 7)"""

    def test_watch_marks_reads_the_three_records_in_order(self):
        out = "".join(["> e $7B000001\n", e_line(0x7B000001), "> e pc\n", e_line(0xFE3616), e_line(1158),
                       e_line(0x7A000000), e_line(0x00060000 | 0x1234), e_line(0xFFFFFFE0), e_line(1158),
                       "  value at ($4d1c).l = $50000\n",
                       e_line(0x7C000001), e_line(0xFFFFFFE0), e_line(1158)])
        marks = suite.watch_marks(run_folder({"hatari.out": out}))
        self.assertEqual(marks, [("in", 1, 0xFE3616, 1158), ("exit", 6, -32, 1158), ("out", 1, -32, 1158)])

    def test_watch_marks_of_a_missing_file_is_empty(self):
        self.assertEqual(suite.watch_marks(run_folder({})), [])

    def test_runner_card_skips_fails_or_gives_nop0(self):
        """the checks every runner case shares before its boot (runner_session and runload use the same one)"""
        d = tempfile.mkdtemp(prefix="t7card-")
        self.addCleanup(shutil.rmtree, d, True)
        good = bytes(28) + suite.NOP0_TEXT + bytes(4)
        with open(os.path.join(d, "good.tos"), "wb") as f:
            f.write(good)
        with open(os.path.join(d, "bad.tos"), "wb") as f:
            f.write(bytes(36))
        with mock.patch.object(suite, "tos_case", return_value="SKIP x: TOS 1.00 image absent"):
            self.assertEqual(suite.runner_card("x", "1.00"), ("skip", "SKIP x: TOS 1.00 image absent"))
        with mock.patch.object(suite, "tos_case", return_value=None):
            with mock.patch.object(suite, "NOP0", os.path.join(d, "absent.tos")):
                kind, why = suite.runner_card("x", "1.00")
                self.assertEqual(kind, "skip")
                self.assertIn("absent.tos is absent", why)
            with mock.patch.object(suite, "NOP0", os.path.join(d, "bad.tos")):
                kind, why = suite.runner_card("x", "1.00")
                self.assertEqual(kind, "fail")
                self.assertIn("not the Pterm0 program", why)
            with mock.patch.object(suite, "NOP0", os.path.join(d, "good.tos")):
                self.assertEqual(suite.runner_card("x", "1.00"), ("ok", good))

    def test_gemdos_memory_walks_both_lists(self):
        ram = bytearray(0x100000)
        put = lambda a, v: ram.__setitem__(slice(a, a + 4), v.to_bytes(4, "big"))
        mpb = suite.MPB["1.00"]
        put(mpb, 0x5000)                     # mp_mfl -> one free MD
        put(0x5000 + 4, 0xEBC2), put(0x5000 + 8, 955454)
        put(mpb + 4, 0x5100)                 # mp_mal -> two MDs
        put(0x5100, 0x5200), put(0x5100 + 4, 0xA20E), put(0x5100 + 8, 256), put(0x5100 + 12, 0xA102)
        put(0x5200 + 4, 0xA202), put(0x5200 + 8, 12), put(0x5200 + 12, 0xA102)
        free, alloc = suite.gemdos_memory(bytes(ram), "1.00")
        self.assertEqual(free, [(0xEBC2, 955454)])
        self.assertEqual(alloc, [(0xA20E, 256, 0xA102), (0xA202, 12, 0xA102)])

    def test_faults_reads_bus_and_address_errors(self):
        log = ("INFO : Inserted disk\n"
               "WARN : Bus Error writing at address $0, PC=$fecf48 addr_e3=fecf48 op_e3=1ac6\n"
               "WARN : Address Error writing at address $ffffffe1, PC=$f4d4e addr_e3=f4d4e op_e3=2947\n")
        self.assertEqual(suite.faults(run_folder({"hatari.log": log})),
                         [("Bus", "writing", 0, 0xFECF48), ("Address", "writing", 0xFFFFFFE1, 0xF4D4E)])

    def test_mouse_groups_moves_by_eights_then_ones_and_double_clicks(self):
        g = suite.mouse_groups(("move", -17, 0), "dclick")
        left = [["hatari-event keypress 0x4b"]] * 2
        fine = [["hatari-event keydown 0x2a"], ["hatari-event keypress 0x4b"], ["hatari-event keyup 0x2a"]]
        click = [["hatari-event keydown 0x52"], ["hatari-event keyup 0x52"], ["hatari-event keydown 0x52"],
                 ["hatari-event keyup 0x52"]]
        self.assertEqual(g, [["hatari-event keydown 0x38"]] + left + fine + click + [["hatari-event keyup 0x38"]])

    def test_mouse_groups_never_put_a_modifier_change_next_to_another_key(self):
        # a modifier byte 1.28 ms ahead of an arrow or Insert byte lets the keyboard interrupt's forkq land inside the
        # AES dispatcher's forkq (see mouse_groups); every Alternate or Shift press or release goes in a group alone
        for actions in ((("move", -112, 24), "dclick"), (("move", 0, -64),), (("move", 13, -5),), ("dclick",)):
            for group in suite.mouse_groups(*actions):
                mods = [line for line in group if line.split()[1] in ("keydown", "keyup")
                        and int(line.split()[2], 16) in (suite.ALT, suite.SHIFT)]
                self.assertTrue(not mods or len(group) == 1, f"{actions}: {group}")

    def test_ran7_is_a_42_byte_program_that_exits_7(self):
        self.assertEqual(len(suite.RAN7), 42)
        self.assertEqual(suite.RAN7[:2], b"\x60\x1a")
        self.assertEqual(int.from_bytes(suite.RAN7[2:6], "big"), len(suite.RAN7_TEXT))
        self.assertEqual(suite.RAN7[28:38], suite.RAN7_TEXT)


if __name__ == "__main__":
    unittest.main()
