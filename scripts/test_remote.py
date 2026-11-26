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


class LocalCardTest(unittest.TestCase):
    """remote.LocalCard: a host folder standing in for the card (the Hatari harness's D:), with the card.Card calls
    Transport makes and the same refusals the fake card above has."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.c = remote.LocalCard(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def host(self, *parts):
        return os.path.join(self.root, *parts)

    def test_put_get_stat_ls_on_a_host_folder(self):
        self.c.mkdirs("/REMOTE")
        self.c.put("/remote/cmd.txt", b"RC1 batch")
        with open(self.host("REMOTE", "CMD.TXT"), "rb") as f:
            self.assertEqual(f.read(), b"RC1 batch", "names are stored upper case, as GEMDOS writes them")
        self.assertEqual(self.c.get("/REMOTE/CMD.TXT"), b"RC1 batch")
        self.assertEqual(self.c.stat("/REMOTE/CMD.TXT"), {"name": "CMD.TXT", "size": 9, "is_dir": False})
        self.assertIsNone(self.c.stat("/REMOTE/ACK.TXT"))
        self.assertEqual(self.c.ls("/"), [{"name": "REMOTE", "size": 0, "is_dir": True}])
        self.assertEqual(self.c.ls("/NOWHERE"), [])

    def test_missing_files_and_refusals_raise_card_errors(self):
        self.c.mkdirs("/REMOTE")
        for call in (lambda: self.c.get("/REMOTE/NOPE.TXT"), lambda: self.c.rm("/REMOTE/NOPE.TXT"),
                     lambda: self.c.mv("/REMOTE/NOPE.TXT", "/REMOTE/B.TXT")):
            with self.assertRaises(card.CardError) as e:
                call()
            self.assertEqual(e.exception.status, 404)
        self.c.put("/REMOTE/A.TXT", b"a")
        self.c.put("/REMOTE/B.TXT", b"b")
        with self.assertRaises(card.CardError) as e:
            self.c.mv("/REMOTE/A.TXT", "/REMOTE/B.TXT")
        self.assertEqual(e.exception.status, 409, "a rename onto an existing name is refused, as DevOps does")
        with self.assertRaises(card.CardError) as e:
            self.c.put("/REMOTE/A.TXT", b"x", overwrite=False)
        self.assertEqual(e.exception.status, 409)
        self.assertEqual(self.c.get("/REMOTE/A.TXT"), b"a")
        with self.assertRaises(ValueError):
            self.c.get("/../etc/passwd")

    def test_a_file_the_st_wrote_in_lower_case_is_found(self):
        os.makedirs(self.host("REMOTE"))
        with open(self.host("REMOTE", "ack.txt"), "wb") as f:
            f.write(b"RC1")
        self.assertEqual(self.c.get("/REMOTE/ACK.TXT"), b"RC1")
        self.assertEqual(self.c.stat("/REMOTE/ACK.TXT")["size"], 3)

    def test_transport_over_a_local_card(self):
        self.c.mkdirs("/REMOTE")
        t = remote.Transport(self.c)
        t.write_batch("CMD.TMP", "CMD.TXT", b"first")
        t.write_batch("CMD.TMP", "CMD.TXT", b"second")
        self.assertEqual(sorted(os.listdir(self.host("REMOTE"))), ["CMD.TXT"])
        self.assertEqual(t.read("CMD.TXT"), b"second")
        self.assertIsNone(t.read("ACK.TXT"))


class BatchFormatTest(unittest.TestCase):
    """CMD.TXT and ACK.TXT as the plan's Protocol section defines them."""

    def test_make_batch_header_counts_and_sums_the_body(self):
        data = remote.make_batch("0000abcd", 7, ["hello", "wait 100"])
        body = b"hello\r\nwait 100\r\n"
        self.assertEqual(data, b"RC1 0000abcd 7 2 %04x\r\n" % (sum(body) & 0xFFFF) + body)

    def test_make_batch_refuses_what_the_st_could_not_parse(self):
        for session, seq, cmds in (("abcd", 1, ["hello"]), ("0000abcg", 1, ["hello"]), ("0000abcd", -1, ["hello"]),
                                   ("0000abcd", 1, ["a\r\nb"])):
            with self.assertRaises(ValueError):
                remote.make_batch(session, seq, cmds)

    def test_parse_ack_ok_with_version(self):
        a = remote.parse_ack(b"RC1 0000abcd 7 ok 160 100 0\r\n"
                             b"V REMOTE 1 rom=d331af30 inject=rom menu=0 shift=00 buttons=0 \r\n")
        self.assertEqual((a["session"], a["seq"], a["status"], a["x"], a["y"], a["rez"]), ("0000abcd", 7, "ok", 160, 100, 0))
        self.assertIsNone(a["error"])
        self.assertEqual(a["version"], {"version": "1", "rom": "d331af30", "inject": "rom", "menu": "0", "shift": "00",
                                        "buttons": "0"})

    def test_parse_ack_err_line(self):
        a = remote.parse_ack(b"RC1 0000abcd 8 err 1 2 1\r\nE 2 unknown\r\n")
        self.assertEqual((a["status"], a["error"], a["version"]), ("err", (2, "unknown"), None))

    def test_parse_ack_refuses_other_text(self):
        for text in (b"", b"RC1 0000abcd 7 maybe 1 2 0\r\n", b"RC2 0000abcd 7 ok 1 2 0\r\n", b"RC1 0000abcd x ok 1 2 0\r\n",
                     b"\xff\xfe"):
            self.assertIsNone(remote.parse_ack(text), text)
