"""Tests of remote.py's host side with a fake card (no device, no network, no Hatari).

Gaps / not covered: nothing here talks to a cartridge. The fake card behaves the way card.Card is described in
card.py (and DevOps's rename refusing an existing target with 409, md-devops docs/api.md, read 2026-11-26); a real
device can differ in timing and in error bodies. RCCHECK.TOS itself is tested in atari/test_remote_hatari.py."""
import contextlib
import base64
import io
import json
import os
import tempfile
import unittest
from unittest import mock

import card
import remote
import stprobe


class FakeCard:
    """The GEMDRIVE folder as card.Card shows it: files {path: bytes}, every call recorded in order. A rename onto
    an existing file is refused (409), as DevOps documents; fail_mv makes every rename fail."""
    def __init__(self, files=None, fail_mv=False):
        self.files = dict(files or {})
        self.dirs = set()
        self.calls = []
        self.fail_mv = fail_mv
        self.mode = "devops"

    def ls(self, path, *, timeout=None):
        path = card.norm(path)
        return [{"name": p.rsplit("/", 1)[1], "size": len(b), "is_dir": False}
                for p, b in self.files.items() if (p.rsplit("/", 1)[0] or "/") == path]

    stat = card.Card.stat

    def put(self, p, data, overwrite=True):
        self.calls.append(("put", p))
        if p in self.files and not overwrite:
            raise card.CardError(409, "exists", f"{p} is already there")
        self.files[p] = bytes(data)
        return 200, {}

    def get(self, p, *, timeout=None):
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

    def test_parse_check_out_needs_the_line_end(self):
        """RCCHECK writes CHECK.OUT in place (no rename on D:), so the host can see it half written: only a line that
        ends in \\n and holds all four keys is an answer"""
        line = b"seen=1 write_ms=1360 read_ms=410 big=ok"
        self.assertIsNone(remote.parse_check_out(line))
        self.assertIsNone(remote.parse_check_out(b"seen=1 write_ms=1360 read_ms=410 big=o"))
        d = remote.parse_check_out(line + b"\r\n")
        self.assertEqual((d["seen"], d["big"]), (True, "ok"))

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


class InstallVerbTest(unittest.TestCase):

    def test_install_names_the_temporary_file_when_rename_fails_and_can_be_retried(self):
        c = FakeCard({"/REMOTE/REMOTE.ACC": b"old"}, fail_mv=True)
        rename = c.mv

        def fail_once(a, b):
            try:
                rename(a, b)
            finally:
                c.fail_mv = False

        c.mv = fail_once
        with tempfile.TemporaryDirectory() as tools:
            for name in ("REMOTE.ACC", "RCCHECK.TOS"):
                with open(os.path.join(tools, name), "wb") as f:
                    f.write(name.encode())
            args = ["install", "--tools", tools]
            rc, evs = run_main(args, c)
            self.assertEqual(rc, 3, evs)
            self.assertEqual(c.files, {"/REMOTE/REMOTE.TMP": b"REMOTE.ACC"})
            self.assertIn("/REMOTE/REMOTE.TMP", evs[-1]["error"])
            self.assertEqual(run_main(args, c)[0], 0)
        self.assertEqual(c.files["/REMOTE/REMOTE.ACC"], b"REMOTE.ACC")
        self.assertNotIn("/REMOTE/REMOTE.TMP", c.files)

    def test_install_uploads_three_files_and_deletes_nothing(self):
        untouched = {"/REMOTE/CMD.TXT": b"batch", "/REMOTE/CHECK.OUT": b"result", "/OTHER.TXT": b"other"}
        c = FakeCard(untouched)
        with tempfile.TemporaryDirectory() as tools:
            for name, data in (("REMOTE.ACC", b"accessory"), ("RCCHECK.TOS", b"check program")):
                with open(os.path.join(tools, name), "wb") as f:
                    f.write(data)
            rc, evs = run_main(["install", "--tools", tools], c)
        self.assertEqual(rc, 0, evs)
        with open(os.path.join(os.path.dirname(__file__), "..", "atari", "remote_desk.inf"), "rb") as f:
            desk = f.read()
        installed = {"/REMOTE/REMOTE.ACC": b"accessory", "/REMOTE/RCCHECK.TOS": b"check program",
                     "/REMOTE/DESKTOP.INF": desk}
        files = list(installed)
        self.assertEqual(c.files, untouched | installed)
        self.assertEqual(c.calls, [("mkdirs", "/REMOTE"),
                                   ("put", "/REMOTE/REMOTE.TMP"), ("mv", "/REMOTE/REMOTE.TMP", files[0]),
                                   ("put", "/REMOTE/RCCHECK.TMP"), ("mv", "/REMOTE/RCCHECK.TMP", files[1]),
                                   ("put", "/REMOTE/DESKTOP.TMP"), ("mv", "/REMOTE/DESKTOP.TMP", files[2])])
        self.assertEqual([{k: v for k, v in ev.items() if k != "t"} for ev in evs],
                         [{"ev": "uploaded", "file": path} for path in files]
                         + [{"ev": "install", "ok": True, "files": files}])

    def test_install_missing_default_tool_exits_4_before_opening_card(self):
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, {"ATARI_HOME": home}):
            tools = os.path.join(home, "tools")
            os.mkdir(tools)
            with open(os.path.join(tools, "REMOTE.ACC"), "wb") as f:
                f.write(b"accessory")
            out = io.StringIO()
            with mock.patch.object(remote.card, "open_card") as open_card, contextlib.redirect_stdout(out):
                rc = remote.main(["remote.py", "install"])
            open_card.assert_not_called()
            self.assertEqual(rc, 4)
            error = json.loads(out.getvalue())["error"]
            self.assertIn(os.path.join(tools, "RCCHECK.TOS"), error)
            self.assertIn(f"bash atari/build.sh {tools} remote rccheck", error)

    def test_second_install_replaces_kit_and_preserves_other_files(self):
        untouched = {"/REMOTE/CMD.TXT": b"batch", "/REMOTE/OTHER.TMP": b"other temporary file",
                     "/REMOTE/SUB/REMOTE.ACC": b"nested accessory", "/REMOTE.ACC": b"root accessory"}
        c = FakeCard(untouched)
        with tempfile.TemporaryDirectory() as tools:
            for name, data in (("REMOTE.ACC", b"accessory"), ("RCCHECK.TOS", b"check program")):
                with open(os.path.join(tools, name), "wb") as f:
                    f.write(data)
            args = ["install", "--tools", tools]
            rc, evs = run_main(args, c)
            self.assertEqual(rc, 0, evs)
            desk = c.files["/REMOTE/DESKTOP.INF"]
            c.files["/REMOTE/DESKTOP.INF"] = b"older desktop"
            c.calls.clear()
            for name, data in (("REMOTE.ACC", b"rebuilt accessory"), ("RCCHECK.TOS", b"rebuilt check program")):
                with open(os.path.join(tools, name), "wb") as f:
                    f.write(data)
            rc, evs = run_main(args, c)
        self.assertEqual(rc, 0, evs)
        installed = {"/REMOTE/REMOTE.ACC": b"rebuilt accessory", "/REMOTE/RCCHECK.TOS": b"rebuilt check program",
                     "/REMOTE/DESKTOP.INF": desk}
        self.assertEqual(c.files, untouched | installed)
        kit_paths = set(installed) | {"/REMOTE/REMOTE.TMP", "/REMOTE/RCCHECK.TMP", "/REMOTE/DESKTOP.TMP"}
        changed_paths = {path for op, *paths in c.calls if op in ("rm", "mv", "put") for path in paths}
        self.assertEqual(changed_paths - kit_paths, set())

    def test_install_replaces_stale_kit_temporary_files(self):
        stale = {"/REMOTE/REMOTE.TMP", "/REMOTE/RCCHECK.TMP", "/REMOTE/DESKTOP.TMP"}
        c = FakeCard(dict.fromkeys(stale, b"stale upload"))
        with tempfile.TemporaryDirectory() as tools:
            for name, data in (("REMOTE.ACC", b"accessory"), ("RCCHECK.TOS", b"check program")):
                with open(os.path.join(tools, name), "wb") as f:
                    f.write(data)
            rc, evs = run_main(["install", "--tools", tools], c)
        self.assertEqual(rc, 0, evs)
        self.assertEqual(c.files["/REMOTE/REMOTE.ACC"], b"accessory")
        self.assertEqual(stale.intersection(c.files), set())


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

    def test_crash_ack_rejects_damaged_and_duplicate_records(self):
        head = b"RC1 0000abcd 7 ok 1 2 1\r\n"
        for line in (b"X TOS1", b"X TOS1 ???", b"X TOS1 " + base64.b64encode(bytes(108)),
                     b"X TOS1 EjRWeA==", b"X TOS1 none\r\nX TOS1 none"):
            self.assertIsNone(remote.parse_ack(head + line + b"\r\n"), line)

    def test_crash_ack_short_frame(self):
        raw = bytearray(108)
        raw[:4] = bytes.fromhex("12345678")
        raw[0x44] = 4
        raw[0x4c:0x52] = bytes.fromhex("230000000020")
        info = remote.decode_crash(base64.b64encode(raw))
        self.assertEqual((info["exception"], info["sr"], info["pc"]), (4, "2300", "00000020"))
        self.assertNotIn("access", info)

    def test_encode_header_sum(self):
        """encode is make_batch: the header's sum is the 16-bit sum of the bytes after the header line"""
        data = remote.encode("0000abcd", 7, ["hello", "wait 100", "tap 1E"])
        head, body = data.split(b"\r\n", 1)
        f = head.split()
        self.assertEqual((f[0], f[1], f[2], f[3]), (b"RC1", b"0000abcd", b"7", b"3"))
        self.assertEqual(int(f[4], 16), sum(body) & 0xFFFF)
        changed = bytearray(data)
        changed[-3] ^= 0x01
        self.assertNotEqual(sum(bytes(changed).split(b"\r\n", 1)[1]) & 0xFFFF, int(f[4], 16))

    def test_encode_pads_the_file_to_an_even_size(self):
        """GEMDRIVE v1.1.0 hands back an odd-sized read with its last byte unswapped: the file is even"""
        for cmds in (["hello"], ["tap 1E"], ["hello", "hello"], ["wait 1", "wait 22", "wait 333"]):
            for seq in (1, 12, 123):
                data = remote.encode("0000abcd", seq, cmds)
                head, body = data.split(b"\r\n", 1)
                self.assertEqual(len(data) % 2, 0, (cmds, seq))
                self.assertEqual(int(head.split()[4], 16), sum(body) & 0xFFFF)
                lines = b"".join(c.encode() + b"\r\n" for c in cmds)
                pad = b" " if (len(head) + 2 + len(lines)) % 2 else b""
                self.assertEqual(body, lines + pad)

    def test_parse_ack_gives_ok_as_a_bool(self):
        self.assertIs(remote.parse_ack(b"RC1 0000abcd 7 ok 1 2 0\r\n")["ok"], True)
        a = remote.parse_ack(b"RC1 0000abcd 7 err 1 2 0\r\nE 0 sum\r\n")
        self.assertIs(a["ok"], False)
        self.assertEqual(a["error"], (0, "sum"))


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, s):
        self.now += s


class CardTimeoutTest(unittest.TestCase):
    def test_devops_ack_timeouts_reach_http_without_changing_other_call_defaults(self):
        c = card.Card("unused", "devops", "")
        with mock.patch.object(c.dev, "req", side_effect=[(200, b"ack"), (200, {}), (200, b"ack")]) as req:
            self.assertEqual(c.get("/REMOTE/ACK.TXT", timeout=4), b"ack")
            self.assertIsNone(c.stat("/REMOTE/ACK.TXT", timeout=2))
            self.assertEqual(c.get("/REMOTE/ACK.TXT"), b"ack")
        self.assertEqual([call.kwargs["timeout"] for call in req.call_args_list], [4, 2, 180])

    def test_file_manager_ack_budget_reaches_start_chunk_and_cleanup(self):
        c = card.Card("unused", "files", "")
        clock = FakeClock()
        calls = []

        def raw(route, params=None, timeout=None, body=None):
            calls.append((route, timeout))
            if route == "download_start.cgi":
                clock.sleep(2.5)
                return 200, b'{"fileSize": 3}'
            if route == "download_chunk.cgi":
                clock.sleep(1)
                return 200, b'{"data":"YWNr"}'
            return 200, b'{}'

        with mock.patch.object(c.fm, "raw", side_effect=raw), mock.patch.object(card.time, "monotonic", clock):
            self.assertEqual(c.get("/REMOTE/ACK.TXT", timeout=3), b"ack")
            self.assertEqual(c.get("/REMOTE/ACK.TXT"), b"ack")
        self.assertEqual(calls, [("download_start.cgi", 3), ("download_chunk.cgi", 1), ("download_end.cgi", 1),
                                 ("download_start.cgi", None), ("download_chunk.cgi", 40), ("download_end.cgi", None)])


class RemoteSendTest(unittest.TestCase):
    """Remote.send over a Transport on a host folder standing in for D:\\REMOTE, with a clock that only the test moves."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = os.path.join(self.tmp.name, "state", "atari-remote.json")
        self.card = remote.LocalCard(os.path.join(self.tmp.name, "d"))
        self.card.mkdirs("/REMOTE")
        self.clock = FakeClock()
        self.t = remote.Transport(self.card, sleep=self.clock.sleep, clock=self.clock)

    def answer(self, session, seq, text):
        self.card.put("/REMOTE/ACK.TXT", f"RC1 {session} {seq} {text}".encode())

    def test_session_is_made_once_and_seq_counts_up(self):
        r = remote.Remote(self.t, self.state)
        r.send(["hello"], timeout_s=1)
        with open(self.state) as f:
            s1 = json.load(f)
        self.assertRegex(s1["session"], r"^[0-9a-f]{8}$")
        self.assertEqual(s1["seq"], 1)
        r2 = remote.Remote(self.t, self.state)
        r2.send(["hello"], timeout_s=1)
        with open(self.state) as f:
            s2 = json.load(f)
        self.assertEqual((s2["session"], s2["seq"]), (s1["session"], 2))

    def test_send_returns_the_ack_for_its_own_batch(self):
        r = remote.Remote(self.t, self.state)
        real_sleep = self.clock.sleep
        sent = []

        def sleep(s):
            if not sent:                                    # first poll found nothing: the ST answers now
                batch = self.t.read("CMD.TXT")
                f = batch.split(b"\r\n")[0].split()
                sent.append(batch)
                self.answer("ffffffff", 1, "ok 0 0 0\r\n")  # another session's: not ours
                real_sleep(s)
                self.answer(f[1].decode(), int(f[2]) - 1, "ok 0 0 0\r\n")   # an older seq: not ours
                self.card.put("/REMOTE/ACK.TXT", b"RC1 %s %s ok 160 100 0\r\n" % (f[1], f[2]))
            else:
                real_sleep(s)
        self.t.sleep = sleep
        res = r.send(["hello"], timeout_s=20)
        self.assertTrue(res["ok"])
        self.assertEqual((res["x"], res["y"], res["seq"]), (160, 100, 1))

    def test_an_err_ack_is_returned_with_its_error(self):
        r = remote.Remote(self.t, self.state)

        def sleep(s):
            f = self.t.read("CMD.TXT").split(b"\r\n")[0].split()
            self.card.put("/REMOTE/ACK.TXT", b"RC1 %s %s err 1 2 0\r\nE 0 sum\r\n" % (f[1], f[2]))
        self.t.sleep = sleep
        res = r.send(["hello"], timeout_s=20)
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], (0, "sum"))

    def test_send_times_out_with_the_last_ack_seen(self):
        r = remote.Remote(self.t, self.state)
        self.answer("ffffffff", 5, "ok 3 4 0\r\n")           # an ACK from someone else's batch: the last one seen
        res = r.send(["hello"], timeout_s=2)
        self.assertEqual(res["ok"], False)
        self.assertEqual(res["error"], "timeout")
        self.assertEqual((res["last"]["session"], res["last"]["seq"], res["last"]["x"]), ("ffffffff", 5, 3))
        self.assertGreaterEqual(self.clock.now, 2)

    def test_timeout_without_any_ack_has_no_last(self):
        res = remote.Remote(self.t, self.state).send(["hello"], timeout_s=1)
        self.assertEqual((res["ok"], res["error"], res["last"]), (False, "timeout", None))

    def test_cli_ack_outage_returns_timeout_with_the_last_ack(self):
        stale = b"RC1 ffffffff 5 ok 3 4 0\r\n"
        replies = iter((stale,))

        def get(path, *, timeout=None):
            return next(replies, None) or self.fail_when_offline()

        ls = self.card.ls

        def list_while_online(path, *, timeout=None):
            if self.clock.now:
                self.fail_when_offline()
            return ls(path)

        self.card.get, self.card.ls = get, list_while_online
        with mock.patch.dict(os.environ, {remote.STATE_ENV: self.state}), \
                mock.patch.object(remote, "Transport", return_value=self.t):
            rc, evs = run_main(["click", "10", "20"], self.card)
        self.assertEqual(rc, 3, evs)
        ev = evs[-1]
        self.assertEqual((ev["ev"], ev["ok"], ev["error"], ev["last"]),
                         ("click", False, "timeout", remote.parse_ack(stale)))

    @staticmethod
    def fail_when_offline():
        raise card.CardError(0, "unreachable", "card stopped responding")

    def test_get_and_missing_file_listing_use_remaining_budget_and_matching_ack_counts(self):
        calls = []
        get = self.card.get
        ls = self.card.ls

        def slow_get(path, *, timeout=None):
            calls.append(("get", timeout))
            if len(calls) == 1:
                self.clock.sleep(2.5)
            else:
                self.clock.sleep(1)
                _, session, seq, _, _ = get("/REMOTE/CMD.TXT").split(b"\r\n", 1)[0].split()
                self.card.put(path, b"RC1 %s %s ok 3 4 0\r\n" % (session, seq))
            return get(path)

        def slow_ls(path, *, timeout=None):
            if calls:
                calls.append(("ls", timeout))
                self.clock.sleep(0.1)
            return ls(path)

        self.card.get, self.card.ls = slow_get, slow_ls
        res = remote.Remote(self.t, self.state).send(["hello"], timeout_s=3)
        self.assertEqual(calls, [("get", 3), ("ls", 1), ("get", 1)])
        self.assertGreater(self.clock.now, 3)
        self.assertTrue(res["ok"])

    def test_shared_state_waits_then_reports_busy_without_overwriting_the_mailbox(self):
        other_clock = FakeClock()
        other = remote.Remote(remote.Transport(self.card, sleep=other_clock.sleep, clock=other_clock), self.state)
        race = []
        get = self.card.get

        def get_ack(path, *, timeout=None):
            if not race:
                original = get("/REMOTE/CMD.TXT")
                race.append("second request")
                try:
                    other.send(["move 10 20"], timeout_s=1)
                except card.CardError as e:
                    race.append(e.code)
                else:
                    race.append("second request acquired mailbox")
                race.append(get("/REMOTE/CMD.TXT") == original)
            return get(path)

        self.card.get = get_ack
        remote.Remote(self.t, self.state).send(["hello"], timeout_s=1)
        self.assertEqual(race, ["second request", "busy", True])
        self.assertGreater(other_clock.now, 0)
        self.assertLess(other_clock.now, 60)
        self.card.get = get
        other.send(["hello"], timeout_s=1)
        self.assertEqual(remote._read_state(self.state)["seq"], 2)

    def test_seq_saved_before_write(self):
        seen = []
        real = self.t.write_batch

        def write_batch(*a):
            with open(self.state) as f:
                seen.append(json.load(f)["seq"])
            return real(*a)
        self.t.write_batch = write_batch
        remote.Remote(self.t, self.state).send(["hello"], timeout_s=1)
        remote.Remote(self.t, self.state).send(["hello"], timeout_s=1)
        self.assertEqual(seen, [1, 2])

    def test_a_failed_write_does_not_reuse_the_seq(self):
        def boom(*a):
            raise card.CardError(500, "io_error", "no")
        real, self.t.write_batch = self.t.write_batch, boom
        with self.assertRaises(card.CardError):
            remote.Remote(self.t, self.state).send(["hello"], timeout_s=1)
        self.t.write_batch = real
        remote.Remote(self.t, self.state).send(["hello"], timeout_s=1)
        with open(self.state) as f:
            self.assertEqual(json.load(f)["seq"], 2)

    def test_state_path_env_and_default(self):
        with mock.patch.dict(os.environ, {"ATARI_REMOTE_STATE": "/x/y.json"}):
            self.assertEqual(remote.state_path(), "/x/y.json")
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ATARI_REMOTE_STATE", None)
            self.assertEqual(remote.state_path(), os.path.expanduser("~/.local/state/atari-remote.json"))

    def test_cli_send_and_status_emit_the_result(self):
        def run(argv):
            out = io.StringIO()
            with mock.patch.dict(os.environ, {"ATARI_REMOTE_STATE": self.state}), \
                    mock.patch.object(card, "open_card", return_value=self.card), contextlib.redirect_stdout(out):
                with mock.patch.object(remote, "SEND_TIMEOUT_S", 1):
                    rc = remote.main(argv)
            return rc, [json.loads(x) for x in out.getvalue().splitlines()]
        rc, ev = run(["remote.py", "send", "hello", "tap 1E"])
        self.assertEqual(rc, 3)
        self.assertEqual((ev[-1]["ev"], ev[-1]["error"]), ("send", "timeout"))
        batch = self.card.get("/REMOTE/CMD.TXT")
        self.assertIn(b"hello\r\ntap 1E\r\n", batch)
        rc, ev = run(["remote.py", "status"])
        self.assertIn(b"hello", self.card.get("/REMOTE/CMD.TXT"))
        self.assertEqual(self.card.get("/REMOTE/CMD.TXT").split(b"\r\n")[0].split()[3], b"1")
        rc, ev = run(["remote.py", "send"])
        self.assertEqual(rc, 4)


def make_screen_pi(rez=0, color=0x0700, fill=0xFF):
    """a Degas picture the way the accessory writes SCREEN.PI: resolution word, 16 palette words, 32,000 screen bytes"""
    pal = [0x0000, color] + [0x0000] * 14
    return rez.to_bytes(2, "big") + b"".join(c.to_bytes(2, "big") for c in pal) + bytes([fill]) * 32000


class ShotTest(unittest.TestCase):
    """Remote.shot over a host folder standing in for D:\\REMOTE: a fake ST answers from the sleep hook."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = os.path.join(self.tmp.name, "state.json")
        self.card = remote.LocalCard(os.path.join(self.tmp.name, "d"))
        self.card.mkdirs("/REMOTE")
        self.clock = FakeClock()
        self.t = remote.Transport(self.card, sleep=self.clock.sleep, clock=self.clock)
        self.out = os.path.join(self.tmp.name, "out", "shot.png")

    def st_answers(self, screen=None, status="ok", x=160, y=100, rez=0):
        """the first wait finds CMD.TXT: write SCREEN.PI (when given), then the ACK for that batch"""
        real = self.t.sleep
        self.seen_screen_when_batch_arrived = []

        def sleep(s):
            batch = self.t.read("CMD.TXT")
            if batch is not None and not self.seen_screen_when_batch_arrived:
                self.seen_screen_when_batch_arrived.append(self.t.read("SCREEN.PI"))
                f = batch.split(b"\r\n")[0].split()
                if screen is not None:
                    self.card.put("/REMOTE/SCREEN.PI", screen)
                self.card.put("/REMOTE/ACK.TXT", b"RC1 %s %s %s %d %d %d\r\n" % (f[1], f[2], status.encode(), x, y, rez))
            real(s)
        self.t.sleep = sleep

    def test_shot_writes_png_from_screen_pi(self):
        pic = make_screen_pi()
        self.st_answers(pic)
        res = remote.Remote(self.t, self.state).shot(self.out, timeout_s=5)
        self.assertTrue(res["ok"])
        self.assertEqual((res["png"], res["rez"], res["x"], res["y"]), (self.out, 0, 160, 100))
        with open(self.out, "rb") as f:
            png = f.read()
        self.assertEqual(png, stprobe.degas_to_png(pic))
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(int.from_bytes(png[16:24], "big"), (320 << 32) | 200)
        self.assertRegex(self.card.get("/REMOTE/CMD.TXT"), rb"\r\nshot\r\n ?$")

    def test_shot_on_timeout_returns_no_png(self):
        old = make_screen_pi(color=0x0070)
        self.card.put("/REMOTE/SCREEN.PI", old)              # an earlier shot, still on the card
        res = remote.Remote(self.t, self.state).shot(self.out, timeout_s=2)
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "timeout")
        self.assertNotIn("png", res)
        self.assertFalse(os.path.exists(self.out))
        self.assertFalse(os.path.exists(os.path.dirname(self.out)))
        self.assertIsNone(self.t.read("SCREEN.PI"), "the old picture was left where a later read could take it")

    def test_old_screen_pi_is_gone_before_the_batch_is_written(self):
        self.card.put("/REMOTE/SCREEN.PI", make_screen_pi(color=0x0070))
        self.st_answers(make_screen_pi())
        remote.Remote(self.t, self.state).shot(self.out, timeout_s=5)
        self.assertEqual(self.seen_screen_when_batch_arrived, [None])

    def test_screenshot_download_still_owns_the_mailbox(self):
        pic = make_screen_pi()
        self.st_answers(pic)
        other_clock = FakeClock()
        other = remote.Remote(remote.Transport(self.card, sleep=other_clock.sleep, clock=other_clock), self.state)
        get = self.card.get
        attempted = []

        def get_screen(path, *, timeout=None):
            if path == "/REMOTE/SCREEN.PI" and self.seen_screen_when_batch_arrived and not attempted:
                attempted.append(True)
                with self.assertRaisesRegex(card.CardError, "busy"):
                    other.shot(self.out + ".other", timeout_s=1)
            return get(path)

        self.card.get = get_screen
        self.assertTrue(remote.Remote(self.t, self.state).shot(self.out, timeout_s=5)["ok"])
        self.assertTrue(attempted)

    def test_an_err_ack_gives_no_png_even_with_a_screen_pi_there(self):
        self.st_answers(make_screen_pi(), status="err")
        res = remote.Remote(self.t, self.state).shot(self.out, timeout_s=5)
        self.assertFalse(res["ok"])
        self.assertNotIn("png", res)
        self.assertFalse(os.path.exists(self.out))

    def test_an_ok_ack_without_a_usable_screen_pi_gives_no_png(self):
        for name, screen in (("missing", None), ("short", make_screen_pi()[:-2]), ("bad rez", make_screen_pi(rez=7))):
            with self.subTest(name):
                self.st_answers(screen)
                res = remote.Remote(self.t, self.state).shot(self.out, timeout_s=5)
                self.assertFalse(res["ok"])
                self.assertEqual(res["error"], "screen")
                self.assertNotIn("png", res)
                self.assertFalse(os.path.exists(self.out))
                self.card.rm("/REMOTE/ACK.TXT")
                if screen is not None:
                    self.card.rm("/REMOTE/SCREEN.PI")

    def test_default_folder_and_stamp(self):
        self.st_answers(make_screen_pi())
        with mock.patch.dict(os.environ, {"HOME": self.tmp.name}):
            res = remote.Remote(self.t, self.state).shot(None, timeout_s=5)
        self.assertRegex(res["png"], r"/atari-st/remote/shot-\d{8}T\d{6}Z\.png$")
        self.assertTrue(os.path.isfile(res["png"]))
        self.assertTrue(res["png"].startswith(self.tmp.name))

    def test_cli_shot_emits_the_event(self):
        self.st_answers(make_screen_pi(rez=1), rez=1)
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"ATARI_REMOTE_STATE": self.state}), \
                mock.patch.object(card, "open_card", return_value=self.card), \
                mock.patch.object(remote, "Transport", return_value=self.t), contextlib.redirect_stdout(out):
            rc = remote.main(["remote.py", "shot", "--out", self.out])
        ev = json.loads(out.getvalue().splitlines()[-1])
        self.assertEqual(rc, 0)
        self.assertEqual((ev["ev"], ev["png"], ev["rez"], ev["x"], ev["y"]), ("shot", self.out, 1, 160, 100))
        with open(self.out, "rb") as f:
            png = f.read()
        self.assertEqual(int.from_bytes(png[16:24], "big"), (640 << 32) | 200)
        self.assertEqual((ev["width"], ev["height"]), (640, 200))
        preview = stprobe.degas_to_png(make_screen_pi(rez=1))
        self.assertEqual(int.from_bytes(preview[16:24], "big"), (640 << 32) | 400)


class MouseVerbTest(unittest.TestCase):
    """The host's mouse verbs: each one is one batch of one command, in the plan's Protocol words."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = os.path.join(self.tmp.name, "state.json")
        self.card = remote.LocalCard(os.path.join(self.tmp.name, "d"))
        self.card.mkdirs("/REMOTE")

    def test_mouse_command_lines(self):
        m = remote.mouse_command
        self.assertEqual(m("click", ["10", "20", "--button", "left"]), "click 10 20 l")
        self.assertEqual(m("click", ["10", "20", "--button", "right"]), "click 10 20 r")
        self.assertEqual(m("click", ["10", "20"]), "click 10 20 l")
        self.assertEqual(m("move", ["0", "199"]), "move 0 199")
        self.assertEqual(m("dclick", ["36", "28"]), "dclick 36 28")
        self.assertEqual(m("drag", ["160", "21", "200", "41"]), "drag 160 21 200 41")
        self.assertEqual(m("down", []), "down l")
        self.assertEqual(m("down", ["--button", "right"]), "down r")
        self.assertEqual(m("up", ["--button", "left"]), "up l")

    def test_mouse_command_refuses_bad_arguments(self):
        for verb, a in (("click", ["10"]), ("click", ["10", "20", "--button", "middle"]), ("move", ["a", "b"]),
                        ("move", ["1", "2", "3"]), ("dclick", ["1", "2", "--button", "left"]), ("drag", ["1", "2", "3"]),
                        ("down", ["5"]), ("up", ["--button"]), ("move", ["-1", "2"]), ("move", ["1.5", "2"])):
            with self.assertRaises(ValueError, msg=f"{verb} {a}"):
                remote.mouse_command(verb, a)

    def run_cli(self, argv, answer=None):
        """remote.main with the local card; answer: an ACK status the fake ST writes for the batch, else no ACK"""
        clock = FakeClock()
        t = remote.Transport(self.card, sleep=clock.sleep, clock=clock)
        if answer:
            def sleep(s):
                f = t.read("CMD.TXT").split(b"\r\n")[0].split()
                self.card.put("/REMOTE/ACK.TXT", b"RC1 %s %s %s 10 20 0\r\n" % (f[1], f[2], answer.encode()))
                clock.sleep(s)
            t.sleep = sleep
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"ATARI_REMOTE_STATE": self.state}), \
                mock.patch.object(card, "open_card", return_value=self.card), \
                mock.patch.object(remote, "Transport", return_value=t), \
                mock.patch.object(remote, "SEND_TIMEOUT_S", 1), contextlib.redirect_stdout(out):
            rc = remote.main(argv)
        return rc, [json.loads(x) for x in out.getvalue().splitlines()]

    def body(self):
        return self.card.get("/REMOTE/CMD.TXT").split(b"\r\n", 1)[1]

    def test_cli_click_sends_one_batch_and_emits_the_ack(self):
        rc, ev = self.run_cli(["remote.py", "click", "10", "20", "--button", "left"], answer="ok")
        self.assertEqual(rc, 0)
        self.assertEqual(self.body().rstrip(b" \r\n"), b"click 10 20 l")
        self.assertEqual((ev[-1]["ev"], ev[-1]["ok"], ev[-1]["x"], ev[-1]["y"]), ("click", True, 10, 20))

    def test_cli_each_mouse_verb(self):
        for argv, line in ((["move", "5", "6"], b"move 5 6"), (["dclick", "7", "8"], b"dclick 7 8"),
                           (["drag", "1", "2", "3", "4"], b"drag 1 2 3 4"), (["down", "--button", "right"], b"down r"),
                           (["up"], b"up l")):
            rc, ev = self.run_cli(["remote.py", *argv])
            self.assertEqual(rc, 3, argv)
            self.assertEqual(self.body().rstrip(b" \r\n"), line)
            self.assertEqual((ev[-1]["ev"], ev[-1]["error"]), (argv[0], "timeout"))

    def test_cli_err_ack_exits_3_and_bad_arguments_exit_4_without_a_batch(self):
        rc, ev = self.run_cli(["remote.py", "click", "999", "999"], answer="err")
        self.assertEqual((rc, ev[-1]["ok"]), (3, False))
        self.card.rm("/REMOTE/CMD.TXT")
        rc, ev = self.run_cli(["remote.py", "click", "10"])
        self.assertEqual((rc, ev[-1]["ev"]), (4, "error"))
        self.assertIsNone(self.card.stat("/REMOTE/CMD.TXT"))


def us_keytbl(lower=ord("a")):
    table = bytearray(384)
    table[0x1E], table[128 + 0x1E] = lower, ord("A")
    table[0x02], table[128 + 0x02] = b"1!"
    table[0x09], table[128 + 0x09] = b"8*"
    table[0x0A], table[128 + 0x0A] = b"9("
    table[0x0B], table[128 + 0x0B] = b"0)"
    table[0x0C], table[128 + 0x0C] = b"-_"
    table[0x0D], table[128 + 0x0D] = b"=+"
    table[0x1C] = 13
    for offset in (0, 128):
        table[offset + 0x4A] = ord("-")
        table[offset + 0x4E] = ord("+")
        table[offset + 0x63:offset + 0x73] = b"()/*7894561230.\r"
    return bytes(table)


class KeyboardVerbTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.env = mock.patch.dict(os.environ, {remote.STATE_ENV: os.path.join(tmp.name, "state.json")})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.card = FakeCard({"/REMOTE/KEYTBL.BIN": us_keytbl()})
        self.sent = []
        rename = self.card.mv

        def ack_after_rename(src, dst):
            rename(src, dst)
            if dst == "/REMOTE/CMD.TXT":
                batch = self.card.files[dst]
                self.sent.append(batch)
                _, session, seq, _, _ = batch.split(b"\r\n", 1)[0].split()
                self.card.files["/REMOTE/ACK.TXT"] = b"RC1 %s %s ok 10 20 0\r\n" % (session, seq)
        self.card.mv = ack_after_rename

    def commands(self):
        return [line for batch in self.sent for line in batch.decode("ascii").rstrip(" ").splitlines()[1:]]

    def test_keymap_from_us_table(self):
        mapping = remote.keymap(us_keytbl())
        self.assertEqual(mapping["A"], (0x1E, "s"))
        self.assertEqual(mapping["a"], (0x1E, ""))
        self.assertEqual(mapping["!"], (0x02, "s"))
        self.assertEqual(mapping["+"], (0x0D, "s"))
        self.assertEqual(mapping["*"], (0x09, "s"))
        self.assertEqual(mapping["("], (0x0A, "s"))
        self.assertEqual(mapping[")"], (0x0B, "s"))
        self.assertEqual(mapping["-"], (0x0C, ""))
        self.assertEqual(mapping["1"], (0x02, ""))
        self.assertEqual(mapping["."], (0x71, ""))
        self.assertEqual(mapping["\n"], (0x1C, ""))
        self.assertNotIn("\0", mapping)

    def test_keymap_uses_the_st_character_set(self):
        table = bytearray(us_keytbl())
        table[0x03] = 0x82  # Atari ST é
        self.assertEqual(remote.keymap(bytes(table))["é"], (0x03, ""))

    def test_type_refuses_unmapped_before_sending(self):
        self.assertEqual(run_main(["status"], self.card)[0], 0)
        self.sent.clear()
        rc, evs = run_main(["type", "a" * 1_000 + "☃"], self.card)
        self.assertEqual((rc, self.sent), (4, []))
        self.assertTrue(evs, "type must explain which character it refused")
        self.assertIn("☃", evs[-1]["error"])

    def test_status_refreshes_the_cached_layout_and_type_uses_it(self):
        self.assertEqual(run_main(["status"], self.card)[0], 0)
        self.card.files["/REMOTE/KEYTBL.BIN"] = us_keytbl(ord("q"))
        rc, evs = run_main(["type", "--a!\n"], self.card)
        self.assertEqual(rc, 0, evs)
        self.assertEqual(evs[-1]["ev"], "type")
        self.assertEqual(self.commands(), ["hello", "tap 0C", "tap 0C", "tap 1E", "tap 02 s", "tap 1C"])
        self.assertEqual(run_main(["status"], self.card)[0], 0)
        self.assertEqual(run_main(["type", "q"], self.card)[0], 0)
        self.assertEqual(run_main(["type", "a"], self.card)[0], 4)
        self.assertEqual(self.commands()[-2:], ["hello", "tap 1E"])

    def test_type_splits_long_text_into_even_batches_under_5000_bytes(self):
        self.assertEqual(run_main(["status"], self.card)[0], 0)
        self.sent.clear()
        self.assertEqual(run_main(["type", "A" * 1_200], self.card)[0], 0)
        self.assertGreater(len(self.sent), 1)
        self.assertTrue(all(len(b) < 5000 and len(b) % 2 == 0 for b in self.sent))
        self.assertEqual(self.commands(), ["tap 1E s"] * 1_200)

    def test_type_keeps_the_mailbox_between_batches(self):
        self.assertEqual(run_main(["status"], self.card)[0], 0)
        clock = FakeClock()
        other = remote.Remote(remote.Transport(self.card, sleep=clock.sleep, clock=clock), remote.state_path())
        attempted = []
        test = self

        class Commands(list):
            def __getitem__(self, key):
                if key.start == 1:
                    attempted.append(True)
                    with test.assertRaisesRegex(card.CardError, "busy"):
                        other.send(["hello"], timeout_s=1)
                return super().__getitem__(key)

        with mock.patch.object(remote, "TYPE_BATCH_TAPS", 1), \
                mock.patch.object(remote, "type_commands", return_value=Commands(["tap 1E", "tap 30 s"])):
            rc, evs = run_main(["type", "aB"], self.card)
        self.assertEqual(rc, 0, evs)
        self.assertEqual(attempted, [True])
        self.assertEqual(self.commands(), ["hello", "tap 1E", "tap 30 s"])

    def test_type_stops_at_first_err_ack_and_reports_partial_delivery(self):
        self.assertEqual(run_main(["status"], self.card)[0], 0)
        self.sent.clear()
        rename = self.card.mv

        def refuse_second_batch(src, dst):
            rename(src, dst)
            if dst == "/REMOTE/CMD.TXT" and len(self.sent) == 2:
                ack = self.card.files["/REMOTE/ACK.TXT"]
                self.card.files["/REMOTE/ACK.TXT"] = ack.replace(b" ok ", b" err ") + b"E 64 full\r\n"

        self.card.mv = refuse_second_batch
        batch = remote.TYPE_BATCH_TAPS
        rc, evs = run_main(["type", "a" * batch + "A" * batch + "!"], self.card)
        self.assertEqual(self.commands(), ["tap 1E"] * batch + ["tap 1E s"] * batch)
        self.assertEqual(rc, 3)
        self.assertEqual(evs[-1].get("error"), [64, "full"])
        self.assertEqual(evs[-1].get("typed"), batch + 63)
        self.assertEqual(evs[-1]["ev"], "error")

    def test_keyboard_cli_and_literal_send(self):
        for argv in (["key", "a", "d"], ["key", "2A", "u"], ["tap", "1e"], ["tap", "1E", "sca"],
                     ["send", "--upload", "--tool", "--wait"]):
            rc, evs = run_main(argv, self.card)
            self.assertEqual(rc, 0, argv)
            self.assertEqual(evs[-1]["ev"], argv[0])
        self.assertEqual(self.commands(), ["key 0A d", "key 2A u", "tap 1E", "tap 1E sca",
                                          "--upload", "--tool", "--wait"])
        self.sent.clear()
        for argv in (["key", "2A"], ["key", "02", "up"], ["tap", "100"], ["tap", "zz"], ["tap", "09", "x"],
                     ["type"], ["type", "two", "args"]):
            self.assertEqual(run_main(argv, self.card)[0], 4, argv)
        self.assertEqual(self.sent, [])


def load_hatari_harness():
    """atari/test_remote_hatari.py, loaded by file path (it sits beside scripts/, not in it)."""
    import importlib.util
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "atari", "test_remote_hatari.py")
    spec = importlib.util.spec_from_file_location("test_remote_hatari_under_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


FAULT_WARN = "WARN : Bus Error reading at address $fa54b200, PC=$fc583a addr_e3=fc583a op_e3=302c"


class BootFaultTest(unittest.TestCase):
    def test_boot_faults_reads_hatari_log(self):
        h = load_hatari_harness()
        log = "\n".join([
            "INFO : Hatari starting",
            FAULT_WARN,
            "INFO : something else",
            FAULT_WARN,
            "8 repeats of: " + FAULT_WARN,
            "WARN : Bus Error writing at address $480000, PC=$fecef8 addr_e3=fecef8 op_e3=18dd",
            "INFO : done",
        ])
        self.assertEqual(h.boot_faults(log), [
            "Bus Error reading at address $fa54b200, PC=$fc583a",
            "Bus Error reading at address $fa54b200, PC=$fc583a",
            "Bus Error writing at address $480000, PC=$fecef8"])
        self.assertEqual(h.boot_faults("INFO : Hatari starting\nINFO : done\n"), [])

    def run_boot(self, boots_spec, work_dir=None, preexisting=()):
        """boots_spec: per boot (fault in log, polls, trace text). -> (harness, work, fake boots, rd contents, result)"""
        h = load_hatari_harness()
        if work_dir is None:
            tmp = tempfile.TemporaryDirectory()
            self.addCleanup(tmp.cleanup)
            work_dir = os.path.join(tmp.name, "case-x")
            os.makedirs(work_dir)
        for name in preexisting:
            with open(os.path.join(work_dir, name), "w") as f:
                f.write("earlier evidence")
        boots = []
        seen_rd = []
        floppies = []

        def fake_floppy(work, tools, extra=()):
            if floppies:
                raise AssertionError("make_floppy called twice: the retry must reuse the first image")
            floppies.append("a.st")
            return "a.st"

        def fake_floppy_args(work, rom, img, d):
            self.assertEqual(img, "a.st")
            return []

        class Fake:
            def __init__(self, work, auto=None, tos_args=None):
                n = len(boots)
                boots.append(self)
                fault, self.polls, trace = boots_spec[n]
                self.quit_called = False
                rd = os.path.join(work, "d", "REMOTE")
                seen_rd.append({k: open(os.path.join(rd, k), "rb").read() for k in sorted(os.listdir(rd))})
                with open(os.path.join(work, "hatari.log"), "w") as f:
                    f.write(FAULT_WARN + "\n" if fault else "INFO : fine\n")
                for name, text in (("trace.txt", trace), ("hatari.out", f"out{n}")):
                    with open(os.path.join(work, name), "w") as f:
                        f.write(text)

            def wait_for(self, test, seconds=60):
                return self.polls

            def quit(self):
                self.quit_called = True

        h.RECORDS.clear()
        with mock.patch.object(h, "Hatari", Fake), mock.patch.object(h, "make_floppy", fake_floppy), \
                mock.patch.object(h, "floppy_args", fake_floppy_args), \
                mock.patch.object(h, "tos100_rom", lambda: "rom"), \
                mock.patch.object(h, "tail", lambda *a, **k: "T"):
            result = h.boot_remote(work_dir, "tools", {"ACK.TXT": b"seed\x00\xff bytes"})
        return h, work_dir, boots, seen_rd, result

    SEED = {"ACK.TXT": b"seed\x00\xff bytes"}
    NO_ACC = "GEMDOS 0x3D Fopen(\"DESKTOP.INF\")"
    ACC = 'GEMDOS 0x4B Pexec(3, "REMOTE.ACC", [0]"", 0x0) at PC 0xFD92BC'

    def read(self, work, name):
        with open(os.path.join(work, name)) as f:
            return f.read()

    def test_boot_remote_retries_once_after_a_fault_without_a_poll(self):
        h, work, boots, seen_rd, (hat, d, why) = self.run_boot([(True, False, self.NO_ACC), (False, True, "t1")])
        self.assertEqual(len(boots), 2)
        self.assertTrue(boots[0].quit_called)
        self.assertIs(hat, boots[1])
        self.assertIsNone(why)
        self.assertEqual(seen_rd, [self.SEED, self.SEED])
        self.assertEqual(self.read(work, "hatari.log.boot1"), FAULT_WARN + "\n")
        self.assertEqual(self.read(work, "trace.txt.boot1"), self.NO_ACC)
        self.assertEqual(self.read(work, "hatari.out.boot1"), "out0")
        self.assertEqual(h.RECORDS, [("case-x", "Bus Error reading at address $fa54b200, PC=$fc583a", "retried")])

    def test_boot_remote_returns_the_error_without_retry_when_the_log_has_no_fault(self):
        h, work, boots, seen_rd, (hat, d, why) = self.run_boot([(False, False, self.NO_ACC)])
        self.assertEqual(len(boots), 1)
        self.assertIn("never looked", why)
        self.assertEqual(h.RECORDS, [])
        self.assertIn("evidence kept as *.boot1", why)
        self.assertEqual(self.read(work, "trace.txt.boot1"), self.NO_ACC)
        self.assertEqual(self.read(work, "hatari.out.boot1"), "out0")
        self.assertEqual(self.read(work, "hatari.log.boot1"), "INFO : fine\n")
        self.assertFalse(os.path.exists(os.path.join(work, "trace.txt")))

    def test_second_retry_in_one_folder_keeps_both_sets_of_evidence(self):
        h, work, boots, seen_rd, (hat, d, why) = self.run_boot(
            [(True, False, self.NO_ACC), (False, True, "t1")], preexisting=("hatari.log.boot1", "trace.txt.boot1"))
        self.assertEqual(self.read(work, "hatari.log.boot1"), "earlier evidence")
        self.assertEqual(self.read(work, "trace.txt.boot1"), "earlier evidence")
        self.assertEqual(self.read(work, "hatari.log.boot2"), FAULT_WARN + "\n")
        self.assertEqual(self.read(work, "trace.txt.boot2"), self.NO_ACC)
        self.assertEqual(self.read(work, "hatari.out.boot2"), "out0")

    def test_fault_in_the_retry_boot_gets_its_own_record(self):
        h, work, boots, seen_rd, (hat, d, why) = self.run_boot([(True, False, self.NO_ACC), (True, True, "t1")])
        self.assertIsNone(why)
        self.assertEqual([r[2] for r in h.RECORDS], ["retried", "retry boot restarted itself"])
        self.assertEqual(len(h.RECORDS), 2)

    def test_failed_boot_with_remote_acc_loaded_is_not_retried_but_recorded(self):
        h, work, boots, seen_rd, (hat, d, why) = self.run_boot([(True, False, self.ACC)])
        self.assertEqual(len(boots), 1)
        self.assertIn("never looked", why)
        self.assertEqual(h.RECORDS, [("case-x", "Bus Error reading at address $fa54b200, PC=$fc583a",
                                      "after REMOTE.ACC was loaded, not retried")])
        self.assertIn("evidence kept as *.boot1", why)
        self.assertEqual(self.read(work, "trace.txt.boot1"), self.ACC)
        self.assertEqual(self.read(work, "hatari.log.boot1"), FAULT_WARN + "\n")
        self.assertFalse(os.path.exists(os.path.join(work, "hatari.log")))

    def test_failed_retry_leaves_both_evidence_sets_and_the_plain_names_free(self):
        h, work, boots, seen_rd, (hat, d, why) = self.run_boot(
            [(True, False, self.NO_ACC), (True, False, "second trace")])
        self.assertEqual(len(boots), 2)
        self.assertIn("never looked", why)
        self.assertIn("evidence kept as *.boot2", why)
        self.assertEqual(self.read(work, "trace.txt.boot1"), self.NO_ACC)
        self.assertEqual(self.read(work, "trace.txt.boot2"), "second trace")
        self.assertEqual(self.read(work, "hatari.out.boot2"), "out1")
        for name in ("hatari.log", "trace.txt", "hatari.out"):
            self.assertFalse(os.path.exists(os.path.join(work, name)), name)
        self.assertEqual([r[2] for r in h.RECORDS], ["retried", "retry boot failed"])

    def test_a_successful_boot_keeps_the_plain_names(self):
        h, work, boots, seen_rd, (hat, d, why) = self.run_boot([(False, True, "t0")])
        self.assertIsNone(why)
        self.assertEqual(self.read(work, "trace.txt"), "t0")
        self.assertFalse(os.path.exists(os.path.join(work, "trace.txt.boot1")))

    def test_main_with_an_invalid_case_leaves_no_stale_records(self):
        h = load_hatari_harness()
        h.RECORDS.append(("hello", "Bus Error reading at address $1, PC=$2", "retried"))
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(h.main(["x", "no-such-case"]), 2)
        self.assertEqual(h.RECORDS, [])

    def test_hatari_quit_survives_an_undeliverable_shortcut(self):
        import errno
        h = load_hatari_harness()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        fifo = os.path.join(tmp.name, "fifo")
        open(fifo, "w").close()
        calls = []

        class FakeProc:
            def __init__(self):
                self.dead = False

            def poll(self):
                return 0 if self.dead else None

            def wait(self, timeout=None):
                if not self.dead and not calls:
                    raise h.subprocess.TimeoutExpired("hatari", timeout)
                self.dead = True

            def terminate(self):
                calls.append("terminate")

            def kill(self):
                calls.append("kill")
                self.dead = True

        inst = object.__new__(h.Hatari)
        inst.fifo = fifo
        inst.p = FakeProc()

        def no_reader(*a, **k):
            raise OSError(errno.ENXIO, "no reader")
        with mock.patch.object(h.os, "open", no_reader):
            inst.quit()
        self.assertTrue(calls and calls[0] == "terminate", calls)
        self.assertFalse(os.path.exists(fifo))

    def quit_rig(self, write_exc=None, close_exc=None):
        """-> (harness, Hatari instance without a process, log of calls, fifo path); os.open/write/close are faked."""
        h = load_hatari_harness()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        fifo = os.path.join(tmp.name, "fifo")
        open(fifo, "w").close()
        calls = []

        class FakeProc:
            dead = False

            def poll(self):
                return 0 if self.dead else None

            def wait(self, timeout=None):
                calls.append("wait")
                if not self.dead and "terminate" not in calls and "kill" not in calls and write_exc is None \
                        and close_exc is None:
                    raise h.subprocess.TimeoutExpired("hatari", timeout)
                self.dead = True

            def terminate(self):
                calls.append("terminate")

            def kill(self):
                calls.append("kill")
                self.dead = True

        inst = object.__new__(h.Hatari)
        inst.fifo = fifo
        inst.p = FakeProc()

        def fake_write(fd, data):
            calls.append("write")
            if write_exc:
                raise write_exc
            return len(data)

        def fake_close(fd):
            calls.append("close")
            if close_exc:
                raise close_exc
        self.addCleanup(mock.patch.stopall)
        return h, inst, calls, fifo, fake_write, fake_close

    def test_quit_with_a_failed_write_terminates_closes_and_removes_the_fifo(self):
        import errno
        h, inst, calls, fifo, fw, fc = self.quit_rig(write_exc=OSError(errno.EPIPE, "broken"))
        with mock.patch.object(h.os, "open", lambda *a, **k: 77), mock.patch.object(h.os, "write", fw), \
                mock.patch.object(h.os, "close", fc):
            inst.quit()
        self.assertIn("terminate", calls)
        self.assertIn("close", calls)
        self.assertFalse(os.path.exists(fifo))

    def test_quit_propagates_a_close_error_after_the_process_is_ended(self):
        import errno
        h, inst, calls, fifo, fw, fc = self.quit_rig(close_exc=OSError(errno.EIO, "close failed"))
        with mock.patch.object(h.os, "open", lambda *a, **k: 77), mock.patch.object(h.os, "write", fw), \
                mock.patch.object(h.os, "close", fc):
            with self.assertRaises(OSError) as cm:
                inst.quit()
        self.assertEqual(cm.exception.errno, errno.EIO)
        self.assertNotIn("terminate", calls)
        self.assertIn("wait", calls)
        self.assertFalse(os.path.exists(fifo))

    def test_send_closes_the_descriptor_when_the_write_fails(self):
        import errno
        h, inst, calls, fifo, fw, fc = self.quit_rig(write_exc=OSError(errno.EPIPE, "broken"))
        with mock.patch.object(h.os, "open", lambda *a, **k: 77), mock.patch.object(h.os, "write", fw), \
                mock.patch.object(h.os, "close", fc):
            with self.assertRaises(OSError) as cm:
                inst.send("x")
        self.assertEqual(cm.exception.errno, errno.EPIPE)
        self.assertIn("close", calls)

    def test_give_up_archives_and_reports_even_when_shutdown_raises(self):
        h = load_hatari_harness()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for name in ("hatari.log", "trace.txt", "hatari.out"):
            with open(os.path.join(tmp.name, name), "w") as f:
                f.write(name)

        class Bad:
            def quit(self):
                raise RuntimeError("stuck")
        text = h.give_up(Bad(), tmp.name, "never looked")
        self.assertIn("never looked", text)
        self.assertIn("evidence kept as *.boot1", text)
        self.assertIn("Hatari shutdown: stuck", text)
        for name in ("hatari.log", "trace.txt", "hatari.out"):
            self.assertTrue(os.path.exists(os.path.join(tmp.name, name + ".boot1")))
            self.assertFalse(os.path.exists(os.path.join(tmp.name, name)))

    def test_main_starts_each_invocation_with_no_records(self):
        h = load_hatari_harness()
        h.RECORDS.append(("hello", "Bus Error reading at address $1, PC=$2", "retried"))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            h.main(["x", "no-such-case"])
        h.RECORDS.append(("hello", "Bus Error reading at address $1, PC=$2", "retried"))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            with mock.patch.object(h, "CASES", {}):
                h.main(["x"])
        self.assertNotIn("BOOTFAULT", buf.getvalue())
        self.assertIn("0 boot faults", buf.getvalue())
