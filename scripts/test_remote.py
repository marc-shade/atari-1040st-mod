"""Tests of remote.py's host side with a fake card (no device, no network, no Hatari).

Gaps / not covered: nothing here talks to a cartridge. The fake card behaves the way card.Card is described in
card.py (and DevOps's rename refusing an existing target with 409, md-devops docs/api.md, read 2026-11-26); a real
device can differ in timing and in error bodies. RCCHECK.TOS itself is tested in atari/test_remote_hatari.py."""
import contextlib
import io
import json
import os
import tempfile
import unittest
from unittest import mock

import card
import remote


class FakeCard:
    """The GEMDRIVE folder as card.Card shows it: files {path: bytes}, every call recorded in order. A rename onto
    an existing file is refused (409), as DevOps documents; fail_mv makes every rename fail."""
    def __init__(self, files=None, fail_mv=False):
        self.files = dict(files or {})
        self.dirs = set()
        self.calls = []
        self.fail_mv = fail_mv
        self.mode = "devops"

    def ls(self, path):
        path = card.norm(path)
        return [{"name": p.rsplit("/", 1)[1], "size": len(b), "is_dir": False}
                for p, b in self.files.items() if (p.rsplit("/", 1)[0] or "/") == path]

    stat = card.Card.stat

    def put(self, p, data, overwrite=True):
        self.calls.append(("put", p))
        self.files[p] = bytes(data)
        return 200, {}

    def get(self, p):
        self.calls.append(("get", p))
        if p not in self.files:
            raise card.CardError(404, "not_found", f"{p} not found")
        return self.files[p]

    def rm(self, p):
        self.calls.append(("rm", p))
        if p not in self.files:
            raise card.CardError(404, "not_found", f"{p} not found")
        del self.files[p]

    def mv(self, a, b):
        self.calls.append(("mv", a, b))
        if self.fail_mv:
            raise card.CardError(500, "io_error", "rename failed")
        if b in self.files:
            raise card.CardError(409, "conflict", f"{b} exists")
        self.files[b] = self.files.pop(a)

    def mkdirs(self, p, made=None):
        self.calls.append(("mkdirs", p))
        self.dirs.add(p)


class TransportTest(unittest.TestCase):
    """The ST never sees a half-written file: write_batch uploads under a temporary name and renames it."""

    def test_write_batch_puts_tmp_then_renames(self):
        c = FakeCard()
        remote.Transport(c).write_batch("CMD.TMP", "CMD.TXT", b"RC1 batch")
        self.assertEqual(c.calls[0], ("put", "/REMOTE/CMD.TMP"))
        self.assertEqual(c.calls[-1], ("mv", "/REMOTE/CMD.TMP", "/REMOTE/CMD.TXT"))
        self.assertNotIn(("put", "/REMOTE/CMD.TXT"), c.calls, "the final name was written directly")
        self.assertEqual(c.files, {"/REMOTE/CMD.TXT": b"RC1 batch"})

    def test_a_failing_rename_raises_and_leaves_no_final_file(self):
        c = FakeCard(fail_mv=True)
        with self.assertRaises(card.CardError):
            remote.Transport(c).write_batch("CMD.TMP", "CMD.TXT", b"RC1 batch")
        self.assertNotIn("/REMOTE/CMD.TXT", c.files)
        self.assertNotIn(("put", "/REMOTE/CMD.TXT"), c.calls)

    def test_an_older_final_file_is_removed_before_the_rename(self):
        c = FakeCard({"/REMOTE/CMD.TXT": b"old batch"})
        remote.Transport(c).write_batch("CMD.TMP", "CMD.TXT", b"new batch")
        self.assertEqual([x[0] for x in c.calls if x[0] != "get"], ["put", "rm", "mv"])
        self.assertEqual(c.files, {"/REMOTE/CMD.TXT": b"new batch"})

    def test_read_is_none_for_a_missing_file_and_the_bytes_otherwise(self):
        t = remote.Transport(FakeCard({"/REMOTE/ACK.TXT": b"RC1"}))
        self.assertIsNone(t.read("NOPE.TXT"))
        self.assertEqual(t.read("ACK.TXT"), b"RC1")

    def test_read_raises_when_a_file_that_is_there_cannot_be_fetched(self):
        c = FakeCard({"/REMOTE/ACK.TXT": b"RC1"})

        def broken(p):
            raise card.CardError(500, "io_error", "card read failed")
        c.get = broken
        with self.assertRaises(card.CardError):
            remote.Transport(c).read("ACK.TXT")

    def test_wait_for_returns_the_bytes_once_the_predicate_holds(self):
        c = FakeCard()
        now = [0.0]

        def sleep(s):
            now[0] += s
            if now[0] >= 2:
                c.files["/REMOTE/ACK.TXT"] = b"RC1 2"
            elif now[0] >= 1:
                c.files["/REMOTE/ACK.TXT"] = b"RC1 1"
        t = remote.Transport(c, sleep=sleep, clock=lambda: now[0])
        self.assertEqual(t.wait_for("ACK.TXT", lambda b: b.endswith(b"2"), 10), b"RC1 2")

    def test_wait_for_gives_up_after_the_timeout(self):
        now = [0.0]

        def sleep(s):
            now[0] += s
        t = remote.Transport(FakeCard(), sleep=sleep, clock=lambda: now[0])
        self.assertIsNone(t.wait_for("ACK.TXT", lambda b: True, 3))
        self.assertGreaterEqual(now[0], 3)
        self.assertLess(now[0], 4)


class CheckFormatTest(unittest.TestCase):
    """CHECK.IN and CHECK.OUT, the formats RCCHECK.TOS shares with this module."""

    def test_check_in_is_the_64_byte_pattern(self):
        self.assertEqual(len(remote.CHECK_PATTERN), 64)
        self.assertEqual(remote.CHECK_PATTERN[:4], bytes([3, 10, 17, 24]))
        self.assertEqual(remote.CHECK_PATTERN[63], (63 * 7 + 3) & 0xFF)

    def test_check_out_parses(self):
        d = remote.parse_check_out(b"seen=1 write_ms=1235 read_ms=410 big=ok \r\n")
        self.assertEqual(d, {"seen": True, "write_ms": 1235, "read_ms": 410, "big": "ok"})
        self.assertFalse(remote.parse_check_out(b"seen=0 write_ms=5 read_ms=5 big=read\r\n")["seen"])

    def test_a_check_out_without_its_fields_is_not_accepted(self):
        for text in (b"", b"seen=1 write_ms=5\r\n", b"seen=2 write_ms=5 read_ms=5\r\n", b"seen=1 write_ms=x read_ms=5\r\n"):
            self.assertIsNone(remote.parse_check_out(text), text)


def run_main(argv, c):
    out = io.StringIO()
    with mock.patch.object(remote.card, "open_card", lambda host: c), contextlib.redirect_stdout(out):
        rc = remote.main(["remote.py", *argv])
    return rc, [json.loads(x) for x in out.getvalue().splitlines() if x.startswith("{")]


class CheckVerbTest(unittest.TestCase):

    def test_upload_puts_the_tool_and_check_in_and_clears_an_old_check_out(self):
        c = FakeCard({"/REMOTE/CHECK.OUT": b"seen=1 write_ms=1 read_ms=1 big=ok\r\n"})
        with tempfile.TemporaryDirectory() as d:
            tool = os.path.join(d, "RCCHECK.TOS")
            with open(tool, "wb") as f:
                f.write(b"\x60\x1a program")
            rc, evs = run_main(["check", "--upload", "--tool", tool], c)
        self.assertEqual(rc, 0, evs)
        self.assertEqual(c.files, {"/REMOTE/RCCHECK.TOS": b"\x60\x1a program", "/REMOTE/CHECK.IN": remote.CHECK_PATTERN})
        self.assertIn(("mkdirs", "/REMOTE"), c.calls)
        self.assertIn(("mv", "/REMOTE/CHECKIN.TMP", "/REMOTE/CHECK.IN"), c.calls)
        self.assertEqual(evs[-1]["ev"], "uploaded")

    def test_upload_without_the_tool_is_refused_before_the_card_is_touched(self):
        c = FakeCard()
        rc, evs = run_main(["check", "--upload", "--tool", "/nonexistent/RCCHECK.TOS"], c)
        self.assertEqual(rc, 4)
        self.assertEqual(c.calls, [])

    def test_check_reports_what_the_st_wrote(self):
        c = FakeCard({"/REMOTE/CHECK.OUT": b"seen=1 write_ms=1235 read_ms=410 big=ok \r\n"})
        rc, evs = run_main(["check"], c)
        self.assertEqual(rc, 0, evs)
        ev = evs[-1]
        self.assertEqual((ev["ev"], ev["seen"], ev["write_ms"], ev["read_ms"], ev["big"]), ("check", True, 1235, 410, "ok"))
        self.assertIsInstance(ev["api_ms"], int)

    def test_a_check_the_st_failed_exits_1(self):
        for text in (b"seen=0 write_ms=1 read_ms=1 big=ok\r\n", b"seen=1 write_ms=1 read_ms=1 big=differs\r\n"):
            rc, evs = run_main(["check"], FakeCard({"/REMOTE/CHECK.OUT": text}))
            self.assertEqual(rc, 1, text)
            self.assertEqual(evs[-1]["ev"], "check")

    def test_no_check_out_in_time_exits_3(self):
        with mock.patch.object(remote.time, "sleep", lambda s: None):
            rc, evs = run_main(["check", "--wait", "0"], FakeCard())
        self.assertEqual(rc, 3)
        self.assertEqual(evs[-1]["ev"], "error")
