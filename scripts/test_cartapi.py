"""Tests of scripts/cartapi.py: the emulated cartridge's HTTP interface (protocol reference section 7, "P" below) over
a real loopback socket, with a Cartridge on a temporary card folder and no Hatari. The test plays both sides the
serve loop of emu.py connects: a pump thread that polls the cartridge under the shared lock (as serve's loop does) and
keeps the writes meant for the ST, and the ST itself (frames handed to Cartridge.command under the lock)."""
import http.client
import json
import os
import re
import select
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cartapi  # noqa: E402
import cartemu  # noqa: E402
from test_cartemu import (synthetic, hello, key, frame, meminfo_struct, sentinel_writes,  # noqa: E402
                          DONE_HELLO, DONE_LOAD, DONE_EXEC, DONE_UNLOAD, DONE_MEMINFO, ADV_CHUNK_DONE,
                          S_LOAD, S_EXEC, S_UNLOAD, S_MEMINFO, S_ADV_MEMINFO, S_ADV_LOAD)

NOP0 = b"\x60\x1a" + bytes(34)
JSON_HEADERS = {"Content-Type": "application/json"}


class held:
    """the shared lock for the test's own use, given up after 5 s: a lock somebody keeps fails the test, never hangs
    it"""

    def __init__(self, lock):
        self.lock = lock

    def __enter__(self):
        if not self.lock.acquire(timeout=5):
            raise AssertionError("the cartridge lock was not free within 5 s: somebody keeps it")

    def __exit__(self, *exc):
        self.lock.release()


class Pump(threading.Thread):
    """serve's loop, reduced to what the cartridge needs: Cartridge.poll under the lock every 10 ms; the writes it
    hands over are kept in order (the ST's view of the sentinel)"""

    def __init__(self, cart, lock):
        super().__init__(daemon=True)
        self.cart, self.lock = cart, lock
        self.writes = []
        self.stopping = threading.Event()

    def run(self):
        while not self.stopping.wait(0.01):
            with self.lock:
                self.writes += self.cart.poll(time.monotonic())

    def sentinels(self):
        with held(self.lock):
            return sentinel_writes(self.writes)


class ApiCase(unittest.TestCase):
    def setUp(self):
        self.card = tempfile.mkdtemp(prefix="cartapi-card-")
        self.addCleanup(shutil.rmtree, self.card, True)
        os.makedirs(os.path.join(self.card, "TOOLS"))
        with open(os.path.join(self.card, "TOOLS", "NOP0.TOS"), "wb") as f:
            f.write(NOP0)
        rom, info = synthetic()
        self.cart = cartemu.Cartridge(rom, info, self.card)
        self.lock = threading.Lock()
        self.pump = Pump(self.cart, self.lock)
        self.pump.start()
        self.addCleanup(self.pump.join, 2)
        self.addCleanup(self.pump.stopping.set)
        self.srv, self.port = cartapi.serve(self.cart, self.lock)
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    # ---- the ST's side

    def st(self, c):
        with held(self.lock):
            return self.cart.command(c)

    def runner(self, hook=0):
        """HELLO, U, the runner's DONE_HELLO: the runner active with the hook on vector id hook (0 VBL)"""
        self.st(hello())
        self.st(key(ord("u"), 0x16))
        self.st(frame(DONE_HELLO, 1 | hook << 8))

    def wait_sentinel(self, value, seconds=3.0, count=1):
        """until the pump has handed the ST sentinel value count times (counted from the start)"""
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if self.pump.sentinels().count(value) >= count:
                return
            time.sleep(0.005)
        self.fail(f"sentinel ${value:04X} never reached the ST {count} times: {[hex(s) for s in self.pump.sentinels()]}")

    # ---- the HTTP side

    def http(self, method, path, body=None, headers=None, timeout=10):
        """-> (status, [(header, value)] in the order sent, body bytes)"""
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            r = conn.getresponse()
            return r.status, r.getheaders(), r.read()
        finally:
            conn.close()

    def call(self, method, path, body=None, headers=None):
        """-> (status, decoded JSON body or None for an empty one)"""
        if isinstance(body, dict):
            body, headers = json.dumps(body).encode(), {**JSON_HEADERS, **(headers or {})}
        status, _, data = self.http(method, path, body, headers)
        return status, (json.loads(data) if data else None)

    def background(self, *args, **kw):
        """call() on its own thread -> (thread, box): box["r"] holds the answer once the thread ends"""
        box = {}
        t = threading.Thread(target=lambda: box.update(r=self.call(*args, **kw)), daemon=True)
        t.start()
        return t, box

    def raw(self, data, seconds=5.0):
        """data sent as it is on a fresh connection; -> everything the server sent before it closed"""
        with socket.create_connection(("127.0.0.1", self.port), timeout=seconds) as s:
            s.sendall(data)
            out = b""
            while True:
                got = s.recv(65536)
                if not got:
                    return out
                out += got

    def settle(self, keep=0):
        """until the server holds at most keep connections (P 7.4.0 allows two at once; a client that has read its
        answer can still hold its slot for the moment the server takes to see it close)"""
        end = time.monotonic() + 3
        while self.srv.connections() > keep and time.monotonic() < end:
            time.sleep(0.005)
        self.assertLessEqual(self.srv.connections(), keep)

    def assert_error(self, got, status, code):
        self.assertEqual((got[0], got[1] and got[1].get("ok"), got[1] and got[1].get("code")), (status, False, code))

    def assert_lock_free(self, what):
        """the shared lock can be taken at once: nobody holds it across a wait or a transfer"""
        took = self.lock.acquire(timeout=0.05)
        if took:
            self.lock.release()
        self.assertTrue(took, f"the cartridge lock was held during {what}")


class StatusTests(ApiCase):
    def test_status_shape(self):
        """P 7.4.1 ping: exactly the device's {ok, version, uptime_s}, version the release tag "v" + the ROM's
        version as the real cartridge says it (ruling 37: no "emulated" key); P 7.3.0's header order and the line
        feed after the body; GET /api/v1/debug answers the cartridge's debug_info"""
        status, headers, data = self.http("GET", "/api/v1/ping")
        self.assertEqual(status, 200)
        self.assertEqual([h for h, _ in headers], ["Server", "Connection", "Content-Type", "Content-Length"])
        self.assertEqual(dict(headers)["Server"], "md-devops/test")
        self.assertEqual(dict(headers)["Connection"], "close")
        self.assertEqual(dict(headers)["Content-Type"], "application/json")
        self.assertEqual(int(dict(headers)["Content-Length"]), len(data))
        self.assertTrue(data.endswith(b"}\n"))
        body = json.loads(data)
        self.assertEqual(list(body), ["ok", "version", "uptime_s"])
        self.assertEqual((body["ok"], body["version"]), (True, "vtest"))
        self.assertIsInstance(body["uptime_s"], int)
        self.assertEqual(self.call("GET", "/api/v1/debug"), (200, self.cart.debug_info()))

    def test_head_is_get_without_the_body(self):
        """P 7.1, 7.3.1: HEAD gives the headers GET gives, with no body"""
        _, get_headers, data = self.http("GET", "/api/v1/runner")
        status, head_headers, empty = self.http("HEAD", "/api/v1/runner")
        self.assertEqual((status, empty), (200, b""))
        self.assertEqual(head_headers, get_headers)
        self.assertEqual(int(dict(head_headers)["Content-Length"]), len(data))


class RequestTests(ApiCase):
    def test_unknown_path_404(self):
        """P 7.1, 7.3.0: unknown paths, unknown runner actions and the endpoints no worker calls answer 404
        not_found as an unknown path does"""
        for path in ("/api/v1/nothing", "/nothing", "/", "/api/v1/runner/nothing", "/api/v1/runner/adv/nothing",
                     "/api/v1/debug/test/panic"):
            self.assert_error(self.call("GET", path), 404, "not_found")
        self.assert_error(self.call("POST", "/api/v1/debug/test/hang", b"", JSON_HEADERS), 404, "not_found")

    def test_wrong_method_on_a_runner_action_is_405_with_allow(self):
        """P 7.3.0: 405 with Allow, POST for every action but meminfo and adv, which allow GET"""
        for method, path, allow in (("GET", "/api/v1/runner/run", "POST"), ("GET", "/api/v1/runner/reset", "POST"),
                                    ("POST", "/api/v1/runner/meminfo", "GET"), ("POST", "/api/v1/runner/adv", "GET"),
                                    ("GET", "/api/v1/runner/adv/load", "POST")):
            status, headers, data = self.http(method, path, b"" if method == "POST" else None)
            self.assertEqual((status, dict(headers).get("Allow")), (405, allow), (method, path))
            self.assertEqual([h for h, _ in headers], ["Server", "Connection", "Allow", "Content-Type",
                                                       "Content-Length"])
            self.assertFalse(json.loads(data)["ok"])
        # P 7.4.0: the exact routes (the runner's state among them) allow GET and HEAD
        for path in ("/api/v1/runner", "/api/v1/ping", "/api/v1/system/health", "/api/v1/gemdrive/volume",
                     "/api/v1/gemdrive/files", "/api/v1/debug", "/api/v1/debug/log"):
            status, headers, _ = self.http("POST", path, b"")
            self.assertEqual((status, dict(headers).get("Allow")), (405, "GET, HEAD"), path)

    def test_request_level_checks_come_first(self):
        """P 7.3.0: no Host is 400 bad_request, a chunked body 411, a POST or PUT body over 256 bytes 413, before
        the router and before the runner's own checks (the runner is inactive here: 409 would come later)"""
        out = self.raw(b"GET /api/v1/ping HTTP/1.1\r\nConnection: close\r\n\r\n")
        self.assertTrue(out.startswith(b"HTTP/1.1 400 "), out[:40])
        self.assertEqual(json.loads(out.split(b"\r\n\r\n", 1)[1])["code"], "bad_request")
        out = self.raw(b"POST /api/v1/runner/run HTTP/1.1\r\nHost: x\r\nTransfer-Encoding: chunked\r\n"
                       b"Content-Type: application/json\r\n\r\n2\r\n{}\r\n0\r\n\r\n")
        self.assertTrue(out.startswith(b"HTTP/1.1 411 "), out[:40])
        self.assertEqual(json.loads(out.split(b"\r\n\r\n", 1)[1])["code"], "length_required")
        big = json.dumps({"path": "/TOOLS/NOP0.TOS", "pad": "x" * 240}).encode()
        self.assertGreater(len(big), 256)
        self.assert_error(self.call("POST", "/api/v1/runner/run", big, JSON_HEADERS), 413, "payload_too_large")
        self.assert_error(self.call("POST", "/api/v1/nothing", big, JSON_HEADERS), 413, "payload_too_large")
        self.assert_error(self.call("POST", "/api/v1/runner/exec", big, JSON_HEADERS), 413, "payload_too_large")
        pad = 256 - len(json.dumps({"path": "/TOOLS/NOP0.TOS", "pad": ""}))
        ok256 = json.dumps({"path": "/TOOLS/NOP0.TOS", "pad": "x" * pad}).encode()
        self.assertEqual(len(ok256), 256)
        self.assert_error(self.call("POST", "/api/v1/runner/run", ok256, JSON_HEADERS), 409, "runner_inactive")

    def test_no_card_is_503_before_the_runner_handler(self):
        """P 7.3.0: without the card, paths starting /api/v1/runner/load or /api/v1/runner/run answer 503
        no_sd_card before the handler, so before 409 runner_inactive"""
        gone = self.card + ".away"
        os.rename(self.card, gone)
        try:
            for path in ("/api/v1/runner/load", "/api/v1/runner/run", "/api/v1/runner/runx"):
                self.assert_error(self.call("POST", path, {"path": "/TOOLS/NOP0.TOS"}), 503, "no_sd_card")
            self.assert_error(self.call("POST", "/api/v1/runner/cd", {"path": "/"}), 409, "runner_inactive")
        finally:
            os.rename(gone, self.card)


class RunnerTests(ApiCase):
    def test_runner_endpoints(self):
        """every runner endpoint the workers call, through HTTP, against the model and a played ST: P 7.2, 7.3"""
        status, body = self.call("GET", "/api/v1/runner")
        self.assertEqual(status, 200)
        self.assertEqual(list(body), ["ok"] + list(cartemu.RUNNER_FIELDS))
        self.assertEqual((body["active"], body["cwd"], body["last_command"]), (False, "", None))
        self.assert_error(self.call("POST", "/api/v1/runner/run", {"path": "/TOOLS/NOP0.TOS"}), 409,
                          "runner_inactive")
        self.runner()
        self.assertEqual(self.call("GET", "/api/v1/runner/adv"),
                         (200, {"ok": True, "active": True, "installed": True, "hook_vector": "vbl"}))
        # load: waits for DONE_LOAD (P 7.3.4)
        t, box = self.background("POST", "/api/v1/runner/load", {"path": "/tools/nop0.tos", "cmdline": ""})
        self.wait_sentinel(S_LOAD)
        self.assertNotIn("r", box)
        self.st(frame(DONE_LOAD, 0x7A000))
        t.join(5)
        self.assertEqual(box["r"], (200, {"ok": True, "loaded": True, "basepage": 0x7A000}))
        # exec: 202 with the exact body of P 7.3.0
        status, headers, data = self.http("POST", "/api/v1/runner/exec", b"")
        self.assertEqual((status, data), (202, b'{"ok":true,"accepted":true}\n'))
        self.wait_sentinel(S_EXEC)
        # busy: 503, no body, Retry-After: 1 between Connection and Content-Type (P 7.3.0)
        status, headers, data = self.http("POST", "/api/v1/runner/run", json.dumps({"path": "/TOOLS/NOP0.TOS"}),
                                          JSON_HEADERS)
        self.assertEqual((status, data), (503, b""))
        self.assertEqual(headers, [("Server", "md-devops/test"), ("Connection", "close"), ("Retry-After", "1"),
                                   ("Content-Type", "application/json"), ("Content-Length", "0")])
        self.st(frame(DONE_EXEC, 0))
        body = self.call("GET", "/api/v1/runner")[1]
        self.assertEqual((body["busy"], body["last_command"], body["last_exit_code"], body["loaded_basepage"]),
                         (False, "PEXEC_EXEC", 0, 0x7A000))
        # meminfo: waits for $0586
        t, box = self.background("GET", "/api/v1/runner/meminfo")
        self.wait_sentinel(S_MEMINFO)
        self.st(frame(DONE_MEMINFO, buf=meminfo_struct()))
        t.join(5)
        self.assertEqual(box["r"], (200, {"ok": True, "membottom": 0x0A000, "memtop": 0xF4000, "phystop": 0x100000,
                                          "screenmem": 0xF8000, "basepage": 0x9F00, "bank0_kb": 512,
                                          "bank1_kb": 512, "decoded": True}))
        # unload: waits for DONE_UNLOAD
        t, box = self.background("POST", "/api/v1/runner/unload", b"")
        self.wait_sentinel(S_UNLOAD)
        self.st(frame(DONE_UNLOAD, 0))
        t.join(5)
        self.assertEqual(box["r"], (200, {"ok": True, "unloaded": True, "basepage": 0x7A000}))
        self.assertEqual(self.call("POST", "/api/v1/runner/cd", {"path": "/TOOLS"}),
                         (202, {"ok": True, "accepted": True}))
        self.st(frame(0x0583, 0))
        self.assertEqual(self.call("GET", "/api/v1/runner")[1]["cwd"], "/TOOLS")
        self.assertEqual(self.call("POST", "/api/v1/runner/res", {"rez": "low"})[0], 202)
        self.st(frame(0x0585, 0))
        # adv/meminfo: no busy check, waits for $0586 (P 7.3.5)
        t, box = self.background("POST", "/api/v1/runner/adv/meminfo", b"")
        self.wait_sentinel(S_ADV_MEMINFO)
        self.st(frame(DONE_MEMINFO, buf=meminfo_struct()))
        t.join(5)
        self.assertEqual(box["r"][0], 200)
        self.assertEqual(self.call("POST", "/api/v1/runner/adv/jump", {"address": "0x7A000"}),
                         (202, {"ok": True, "accepted": True}))
        self.st(frame(0x0680))
        # adv/load: the raw body in 8192-byte chunks (P 7.3.6); the stored snapshot is used
        data = bytes(range(256)) * 40
        t, box = self.background("POST", "/api/v1/runner/adv/load?address=0x20000&size=10000", data,
                                 {"Content-Type": "application/octet-stream"})
        for n in range(2):
            self.wait_sentinel(S_ADV_LOAD, count=n + 1)
            self.st(frame(ADV_CHUNK_DONE))
        t.join(5)
        self.assertEqual(box["r"], (200, {"ok": True, "loaded": True, "address": 0x20000, "bytes": 10000}))
        with self.lock:
            chunks = [d for a, d in self.pump.writes if a == 0xFA6B00]
        self.assertEqual(b"".join(chunks), data[:10000])
        self.assertEqual(self.call("POST", "/api/v1/runner/reset", b""), (202, {"ok": True, "accepted": True}))
        self.assertEqual(self.call("GET", "/api/v1/runner")[1]["last_command"], "RESET")

    def test_json_body_rules_in_the_reference_order(self):
        """P 7.3.3 run: 409, 503, then 411 (Content-Length 0), 415, 422 bad_json or unprocessable (path), 422
        bad_json (cmdline); P 7.3.2's scanner: an object first, string values only, six escapes decoded, any other
        escape anywhere the scanner passes is bad_json, nothing after the matched value checked"""
        run = "/api/v1/runner/run"
        self.assert_error(self.call("POST", run, b"", {"Content-Type": "text/plain"}), 409, "runner_inactive")
        self.runner()
        self.assert_error(self.call("POST", run, b"", JSON_HEADERS), 411, "length_required")
        self.assert_error(self.call("POST", run, b'{"path":"/TOOLS/NOP0.TOS"}', {"Content-Type": "text/json"}), 415,
                          "unsupported_media")
        self.assert_error(self.call("POST", run, b'{"path":"/TOOLS/NOP0.TOS"}'), 415, "unsupported_media")
        cases = [(b"[1]", 422, "bad_json"), (b'  "path"', 422, "bad_json"), (b"{}", 422, "unprocessable"),
                 (b'{"cmdline":"x"}', 422, "unprocessable"), (b'{"path":5}', 422, "unprocessable"),
                 (b'{"path":"/TOOLS/NO', 422, "bad_json"), (b'{"path":"/A\\u0041"}', 422, "bad_json"),
                 (b'{"x":"\\u0041","path":"/TOOLS/NOP0.TOS"}', 422, "bad_json"),
                 (b'{"path":"/TOOLS/NOP0.TOS","cmdline":"\\q"}', 422, "bad_json"),
                 (b'{"path":"/' + b"A" * 127 + b'"}', 422, "bad_json"),
                 (b'{"path":"/../TOOLS"}', 400, "bad_path")]
        for body, status, code in cases:
            self.assert_error(self.call("POST", run, body, JSON_HEADERS), status, code)
        # accepted: the escapes decoded, any case of the media type, text after the matched value never checked
        for body, ctype in ((b'{"path":"\\/TOOLS\\/NOP0.TOS"}', "Application/JSON; charset=utf-8"),
                            (b' {"path":"/TOOLS/NOP0.TOS","cmdline":"a\\tb"} \\q', "application/json")):
            self.assertEqual(self.call("POST", run, body, {"Content-Type": ctype}),
                             (202, {"ok": True, "accepted": True}), body)
            self.st(frame(0x0582, 0))
        state = self.call("GET", "/api/v1/runner")[1]
        self.assertEqual((state["last_command"], state["last_path"]), ("EXECUTE", "/TOOLS/NOP0.TOS"))
        self.wait_sentinel(0x0502, count=2)
        with self.lock:
            cells = [d for a, d in self.pump.writes if a == 0xFA4380]
        self.assertEqual(cells[-1][:4], b"\x03a\tb")        # the decoded cmdline, its length byte first (P 1.5)

    def test_state_body_carries_cwd_unescaped(self):
        """P 7.3.1: the state endpoint writes cwd and last_path without escaping (cartapi QUIRKS state_unescaped)"""
        os.makedirs(os.path.join(self.card, 'A"B'))
        self.runner()
        self.assertEqual(self.call("POST", "/api/v1/runner/cd", {"path": '/a"b'})[0], 202)
        _, _, data = self.http("GET", "/api/v1/runner")
        self.assertIn(b'"cwd":"/A"B","last_command":"CD","last_path":"/A"B",', data)
        self.assertIn("state_unescaped", cartapi.QUIRKS)


class ConcurrencyTests(ApiCase):
    def test_two_clients_at_once(self):
        """P 7.3.4 as the model has it (P Gaps item 11: whether the real RP lets two requests overlap a wait is not
        determined): one handler at a time, so a state request posted while a load waits is answered after it, and
        a ping waits too; the lock is free all the while; no torn state"""
        self.runner()
        t1, b1 = self.background("POST", "/api/v1/runner/load", {"path": "/TOOLS/NOP0.TOS"})
        self.wait_sentinel(S_LOAD)
        t2, b2 = self.background("GET", "/api/v1/runner")
        time.sleep(0.3)
        self.assertEqual((b1, b2), ({}, {}))
        self.assert_lock_free("a load wait with a request queued behind it")
        self.st(frame(DONE_LOAD, 0x7A000))
        for t in (t1, t2):
            t.join(5)
        self.assertEqual(b1["r"], (200, {"ok": True, "loaded": True, "basepage": 0x7A000}))
        self.assertEqual((b2["r"][0], b2["r"][1]["busy"], b2["r"][1]["loaded_basepage"]), (200, False, 0x7A000))
        self.settle()
        t1, b1 = self.background("GET", "/api/v1/runner/meminfo")
        self.wait_sentinel(S_MEMINFO)
        t2, b2 = self.background("GET", "/api/v1/ping")
        time.sleep(0.3)
        self.assertEqual((b1, b2), ({}, {}))                     # P 7.3.4: nothing else runs while a handler waits
        self.st(frame(DONE_MEMINFO, buf=meminfo_struct()))
        for t in (t1, t2):
            t.join(5)
        self.assertEqual((b1["r"][0], b2["r"][0]), (200, 200))

    def test_a_put_waits_while_a_runner_handler_waits(self):
        """P 7.3.4: nothing else runs while a runner handler waits; the PUT that goes before the router (P 7.4.5)
        skips the no-card test and the 256-byte cap, not this rule: a PUT posted during a load wait is answered only
        after the load's DONE, and no file is written before it"""
        self.runner()
        t1, b1 = self.background("POST", "/api/v1/runner/load", {"path": "/TOOLS/NOP0.TOS"})
        self.wait_sentinel(S_LOAD)
        box = {}
        t2 = threading.Thread(target=lambda: box.update(r=self.http(
            "PUT", "/api/v1/gemdrive/files/UP.BIN", b"u" * 300, {"Content-Type": "application/octet-stream"})),
            daemon=True)
        t2.start()
        time.sleep(0.3)
        self.assertEqual((b1, box), ({}, {}))
        self.assertFalse(os.path.exists(os.path.join(self.card, "UP.BIN")))
        self.st(frame(DONE_LOAD, 0x7A000))
        for t in (t1, t2):
            t.join(5)
        self.assertEqual(b1["r"][0], 200)
        self.assertEqual(box["r"][0], 201)
        with open(os.path.join(self.card, "UP.BIN"), "rb") as f:
            self.assertEqual(f.read(), b"u" * 300)

    def test_a_quiet_debug_log_with_a_stray_byte_never_stops_the_server(self):
        """review finding (fix round 1): nothing done under Server.slots may block. A /debug/log client sends one
        stray byte and stays quiet; its handler takes the byte. Here the accept thread is made to lose that race on
        purpose: any select it makes that reports a socket readable returns only after the handler has had 0.6 s
        (it polls every 0.2 s) to take the byte, so a peek made after such a select would wait for a byte that
        never comes. New connections must still be accepted, answered and released"""
        real = cartapi.select.select

        class Racing:
            @staticmethod
            def select(r, w, x, timeout=None):
                got = real(r, w, x, timeout)
                if threading.current_thread().name == "cartapi" and got[0]:
                    time.sleep(0.6)
                return got
        cartapi.select = Racing
        self.addCleanup(setattr, cartapi, "select", select)
        log = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        self.addCleanup(log.close)
        log.sendall(b"GET /api/v1/debug/log HTTP/1.1\r\nHost: x\r\n\r\n")
        self.assertTrue(log.recv(4096).startswith(b"HTTP/1.1 200 OK"))
        log.sendall(b"x")                                   # the stray byte; the client then stays quiet
        got = []
        for _ in range(5):
            try:
                got.append(self.http("GET", "/api/v1/ping", timeout=5)[0])
            except OSError as e:
                got.append(repr(e))
        self.assertEqual(got, [200] * 5)
        self.assertEqual(self.srv.connections(), 1)         # the debug log's slot only: each ping was released

    def test_a_third_connection_is_aborted(self):
        """P 7.4.0: at most two connections at once; a third is aborted at accept (no answer), and a connection
        is taken again once one of the two has closed"""
        self.runner()
        t1, b1 = self.background("POST", "/api/v1/runner/load", {"path": "/TOOLS/NOP0.TOS"})
        self.wait_sentinel(S_LOAD)
        t2, b2 = self.background("GET", "/api/v1/runner")
        time.sleep(0.2)
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as s:
            try:
                s.sendall(b"GET /api/v1/ping HTTP/1.1\r\nHost: x\r\n\r\n")
                got = s.recv(4096)
            except (ConnectionResetError, BrokenPipeError):
                got = b""
        self.assertEqual(got, b"")
        self.st(frame(DONE_LOAD, 0x7A000))
        for t in (t1, t2):
            t.join(5)
        self.assertEqual((b1["r"][0], b2["r"][0]), (200, 200))
        self.settle()
        self.assertEqual(self.call("GET", "/api/v1/ping")[0], 200)

    def test_a_waiting_handler_does_not_hold_the_lock(self):
        """review focus: a thread waiting for a runner result never holds the lock, so the ST's frames are answered
        at once (the serve loop takes the same lock for every command)"""
        self.runner()
        t, box = self.background("GET", "/api/v1/runner/meminfo")
        self.wait_sentinel(S_MEMINFO)
        for _ in range(10):
            self.assert_lock_free("a meminfo wait")
            time.sleep(0.02)
        self.st(frame(DONE_MEMINFO, buf=meminfo_struct()))
        t.join(5)
        self.assertEqual(box["r"][0], 200)

    def test_a_client_that_goes_away_still_has_its_answer_collected(self):
        """Task 4 open item (b): a client that disconnects while its load waits leaves no result behind in the model"""
        self.runner()
        body = json.dumps({"path": "/TOOLS/NOP0.TOS"}).encode()
        s = socket.create_connection(("127.0.0.1", self.port))
        s.sendall(b"POST /api/v1/runner/load HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\n"
                  b"Content-Length: %d\r\n\r\n%s" % (len(body), body))
        self.wait_sentinel(S_LOAD)
        s.close()
        self.st(frame(DONE_LOAD, 0x7A000))
        end = time.monotonic() + 3
        while time.monotonic() < end:
            with self.lock:
                left = dict(self.cart._results)     # the model's uncollected answers (no public view of them)
            if not left:
                break
            time.sleep(0.01)
        self.assertEqual(left, {})
        self.assertEqual(self.call("GET", "/api/v1/runner")[1]["loaded_basepage"], 0x7A000)

    def busy_cpu(self):
        """two processes per CPU spinning in Python for the rest of the test, so the server's threads wait for a CPU
        as on a loaded host (this is what made the earlier slot counting refuse sequential clients)"""
        spin = [subprocess.Popen([sys.executable, "-c", "while True: pass"]) for _ in range(2 * (os.cpu_count() or 4))]

        def stop():
            for p in spin:
                p.kill()
                p.wait()
        self.addCleanup(stop)

    def big_folder(self, name="BIG", n=1000):
        os.makedirs(os.path.join(self.card, name))
        for i in range(n):
            open(os.path.join(self.card, name, f"F{i:04d}.TXT"), "wb").close()

    def stalled(self, request):
        """a connection that sends request and reads nothing (a 4 KiB receive buffer), so a large answer stays
        unacknowledged"""
        s = socket.socket()
        s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
        s.settimeout(10)
        s.connect(("127.0.0.1", self.port))
        s.sendall(request)
        self.addCleanup(s.close)
        return s

    @staticmethod
    def read_all(s):
        out = b""
        while True:
            got = s.recv(65536)
            if not got:
                return out
            out += got

    def refused(self):
        """True when a new connection gets no answer (aborted at accept: P 7.4.0). The abort follows the accept, so
        under load its reset can reach the client while connect() is still returning: that is a refusal too. A
        connection refused outright (ConnectionRefusedError: nothing listening) is not P's abort and fails the test"""
        try:
            s = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        except ConnectionRefusedError:
            raise
        except ConnectionResetError:
            return True
        with s:
            try:
                s.sendall(b"GET /api/v1/ping HTTP/1.1\r\nHost: x\r\n\r\n")
                return s.recv(4096) == b""
            except (ConnectionResetError, BrokenPipeError):
                return True

    def test_sequential_clients_never_see_a_reset_under_a_busy_cpu(self):
        """P 7.4.0 "When a connection slot is released": a client that reads one whole answer and connects again is
        never refused, whatever the server's threads are doing: an answer's slot is free once its last byte is
        acknowledged (or the peer closed), a download's once its last byte is queued, a HEAD's at once; never on
        whether a handler thread has ended"""
        self.busy_cpu()
        self.big_folder(n=40)
        with open(os.path.join(self.card, "README.TXT"), "wb") as f:
            f.write(b"hello")
        steps = [("GET", "/api/v1/ping"), ("GET", "/api/v1/runner"), ("GET", "/api/v1/gemdrive/files?path=/BIG"),
                 ("GET", "/api/v1/gemdrive/files/README.TXT"), ("HEAD", "/api/v1/gemdrive/files/README.TXT"),
                 ("POST", "/api/v1/runner/run"), ("GET", "/api/v1/nothing")]
        resets = []
        for i in range(210):
            method, path = steps[i % len(steps)]
            try:
                self.http(method, path, b"" if method == "POST" else None)
            except ConnectionResetError as e:
                resets.append((i, method, path, str(e)))
        self.assertEqual(resets, [])
        self.assertEqual([n for n in self.srv.notes if "aborted" in n], [])

    def test_a_handler_thread_slow_to_end_keeps_no_slot(self):
        """P 7.4.0: the slot follows the device's condition, not the emulator's threads: with every handler thread
        held 0.5 s after its answer (as a loaded host can hold it), strictly sequential clients are never refused"""
        finish = cartapi.Handler.finish

        def slow_finish(handler):
            finish(handler)
            time.sleep(0.5)
        cartapi.Handler.finish = slow_finish
        self.addCleanup(setattr, cartapi.Handler, "finish", finish)
        got = []
        for _ in range(6):
            try:
                got.append(self.http("GET", "/api/v1/ping")[0])
            except ConnectionResetError as e:
                got.append(str(e))
        self.assertEqual(got, [200] * 6)

    def test_a_third_connection_while_two_answers_are_unacknowledged_is_aborted(self):
        """P 7.4.0: an answer holds its slot until its last byte is acknowledged: two listings (the listing end is
        released when the closing chunk is acknowledged) to clients that read nothing hold both slots, so a third
        connection is aborted; once both clients have read everything the slots are free again"""
        self.big_folder()
        a = self.stalled(b"GET /api/v1/gemdrive/files?path=/BIG HTTP/1.1\r\nHost: x\r\n\r\n")
        b = self.stalled(b"GET /api/v1/gemdrive/files?path=/BIG HTTP/1.1\r\nHost: x\r\n\r\n")
        time.sleep(0.5)                                  # both answers written as far as the sockets take them
        self.assertTrue(self.refused())
        self.assertEqual(self.srv.connections(), 2)
        for s in (a, b):
            body = self.read_all(s)
            self.assertTrue(body.endswith(b"0\r\n\r\n"), body[-20:])
            s.close()
        self.assertEqual(self.call("GET", "/api/v1/ping")[0], 200)
        self.assertEqual(len([n for n in self.srv.notes if "aborted" in n]), 1)

    def test_a_download_frees_its_slot_once_its_last_byte_is_queued(self):
        """P 7.4.0: a download with a body is released when its last byte is queued, acknowledged or not; a HEAD at
        once"""
        with open(os.path.join(self.card, "MID.BIN"), "wb") as f:
            f.write(b"m" * 3000)                                 # fits the sockets' buffers: queued at once
        a = self.stalled(b"GET /api/v1/gemdrive/files/MID.BIN HTTP/1.1\r\nHost: x\r\n\r\n")
        time.sleep(0.5)                                          # a's transfer (and its busy flag) is over
        b = self.stalled(b"HEAD /api/v1/gemdrive/files/MID.BIN HTTP/1.1\r\nHost: x\r\n\r\n")
        time.sleep(0.5)
        self.assertEqual(self.call("GET", "/api/v1/ping")[0], 200)    # a and b hold no slot, neither read
        self.assertTrue(self.read_all(a).endswith(b"\r\n\r\n" + b"m" * 3000))
        self.assertTrue(self.read_all(b).startswith(b"HTTP/1.1 200 OK"))
        self.assertEqual([n for n in self.srv.notes if "aborted" in n], [])

    def test_a_held_debug_log_takes_a_slot(self):
        """P 7.4.0, 7.4.9: /debug/log holds its slot until the client leaves: with it and an unacknowledged listing,
        a third connection is aborted; when the debug client closes, its slot is free"""
        self.big_folder()
        log = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        log.sendall(b"GET /api/v1/debug/log HTTP/1.1\r\nHost: x\r\n\r\n")
        self.assertTrue(log.recv(4096).startswith(b"HTTP/1.1 200 OK"))
        a = self.stalled(b"GET /api/v1/gemdrive/files?path=/BIG HTTP/1.1\r\nHost: x\r\n\r\n")
        time.sleep(0.5)
        self.assertTrue(self.refused())
        log.close()
        self.assertEqual(self.call("GET", "/api/v1/ping")[0], 200)
        self.read_all(a)

    def aborts(self):
        return [n for n in self.srv.notes if "aborted" in n]

    def first_bytes(self, s):
        """until the server has written something to s (peeked, nothing taken)"""
        s.settimeout(10)
        self.assertNotEqual(s.recv(1, socket.MSG_PEEK), b"")

    def try_ping(self, where, failures):
        try:
            status = self.http("GET", "/api/v1/ping")[0]
            if status != 200:
                failures.append((where, status))
        except ConnectionResetError as e:
            failures.append((where, str(e)))

    def test_releasing_a_held_connection_and_connecting_at_once_is_never_refused(self):
        """P 7.4.0 (76fd2a0): a client's close is handled before its next connection is counted, so closing a held
        /debug/log or an unacknowledged answer and connecting at once never meets that connection in the count;
        repeated under a busy CPU"""
        self.busy_cpu()
        self.big_folder()
        listing = b"GET /api/v1/gemdrive/files?path=/BIG HTTP/1.1\r\nHost: x\r\n\r\n"
        failures = []
        for i in range(25):
            log = socket.create_connection(("127.0.0.1", self.port), timeout=10)
            log.sendall(b"GET /api/v1/debug/log HTTP/1.1\r\nHost: x\r\n\r\n")
            self.first_bytes(log)
            a = self.stalled(listing)
            self.first_bytes(a)
            log.close()                                     # the debug log released ...
            self.try_ping((i, "after the debug log closed"), failures)      # ... and a connection at once
            b = self.stalled(listing)
            self.first_bytes(b)
            a.close()                                       # an unacknowledged answer released (a reset: unread data)
            self.try_ping((i, "after an unacknowledged answer closed"), failures)
            b.close()
        self.assertEqual(failures, [], self.aborts())

    def test_a_download_then_an_upload_back_to_back_never_see_busy(self):
        """P 7.4.0 (df68072): the body flag is freed in the same step as the slot, before the client can see the end
        of the download, so an upload sent at once is never 503 busy; repeated under a busy CPU"""
        self.busy_cpu()
        data = bytes(range(256)) * 12
        with open(os.path.join(self.card, "SRC.BIN"), "wb") as f:
            f.write(data)
        got = []
        for i in range(150):
            status, _, body = self.http("GET", "/api/v1/gemdrive/files/SRC.BIN")
            if status != 200 or body != data:
                got.append((i, "GET", status, body[:80]))
            status, _, body = self.http("PUT", "/api/v1/gemdrive/files/DST.BIN?overwrite=1", data,
                                        {"Content-Type": "application/octet-stream"})
            if status != (201 if i == 0 else 200):              # P 7.4.5: created, then overwritten
                got.append((i, "PUT", status, body[:80]))
        self.assertEqual(got, [], self.aborts())

    def test_a_silent_connection_is_closed_after_the_idle_limit(self):
        """P 7.4.0: a connection with no traffic for the idle limit (20 s on the RP; shortened here) is closed and
        its slot is free; a debug log is exempt"""
        self.srv.idle_s = 0.4
        log = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        log.sendall(b"GET /api/v1/debug/log HTTP/1.1\r\nHost: x\r\n\r\n")
        self.assertTrue(log.recv(4096).startswith(b"HTTP/1.1 200 OK"))
        silent = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        time.sleep(0.2)
        self.assertTrue(self.refused())                     # the debug log and the silent one hold both slots
        silent.settimeout(5)
        self.assertEqual(silent.recv(4096)[:0], b"")       # closed by the server (no answer is owed)
        time.sleep(0.5)
        self.assertEqual(self.call("GET", "/api/v1/ping")[0], 200)
        log.settimeout(0.2)
        with self.assertRaises(socket.timeout):
            log.recv(4096)                                  # the quiet debug log is still open
        log.close()
        silent.close()

    def test_binds_loopback_only(self):
        """every listener binds 127.0.0.1: another loopback address and this host's LAN address are refused"""
        self.assertEqual(self.srv.server_address[0], "127.0.0.1")
        others = ["127.0.0.2"]
        u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            u.connect(("192.0.2.1", 9))              # TEST-NET-1: no packet is sent, the kernel picks the interface
            others.append(u.getsockname()[0])
        except OSError:
            pass                                       # no route at all: the loopback alias still checks the bind
        finally:
            u.close()
        for addr in others:
            with self.assertRaises(ConnectionRefusedError, msg=addr):
                socket.create_connection((addr, self.port), timeout=2).close()
        self.assertEqual(self.call("GET", "/api/v1/ping")[0], 200)

    def test_debug_log_streams_chunked(self):
        """P 7.4.9: GET /api/v1/debug/log answers 200 with a chunked stream at once; the debug window is not
        emulated, so nothing comes on it; no last chunk is ever sent: the stream only ends with the connection;
        HEAD gets the headers and the end marker"""
        out = self.raw(b"HEAD /api/v1/debug/log HTTP/1.1\r\nHost: x\r\n\r\n")
        head, _, rest = out.partition(b"\r\n\r\n")
        self.assertEqual(head.split(b"\r\n"), [b"HTTP/1.1 200 OK", b"Server: md-devops/test", b"Connection: close",
                                               b"Content-Type: application/octet-stream",
                                               b"Transfer-Encoding: chunked"])
        self.assertEqual(rest, b"0\r\n\r\n")
        s = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        s.sendall(b"GET /api/v1/debug/log HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n")
        head = b""
        while b"\r\n\r\n" not in head:
            got = s.recv(4096)
            self.assertTrue(got, head)
            head += got
        lines = head.split(b"\r\n\r\n")[0].split(b"\r\n")
        self.assertEqual(lines[0], b"HTTP/1.1 200 OK")
        self.assertIn(b"Transfer-Encoding: chunked", lines)
        self.assertEqual(self.call("GET", "/api/v1/ping")[0], 200)     # the open stream holds nothing up
        self.srv.shutdown()
        self.srv.server_close()
        rest = head.split(b"\r\n\r\n", 1)[1]
        while True:
            got = s.recv(4096)
            if not got:
                break
            rest += got
        s.close()
        self.assertEqual(rest, b"")



class CardCase(ApiCase):
    """a card folder with a file, a host name in lower case, a hidden name, and links leading out of the folder; the
    folder beside it (outside) holds what no route may read or write"""

    def setUp(self):
        super().setUp()
        self.outside = tempfile.mkdtemp(prefix="cartapi-outside-")
        self.addCleanup(shutil.rmtree, self.outside, True)
        with open(os.path.join(self.outside, "SECRET.TXT"), "wb") as f:
            f.write(b"secret")
        with open(os.path.join(self.card, "README.TXT"), "wb") as f:
            f.write(b"hello")
        with open(os.path.join(self.card, "lower.txt"), "wb") as f:
            f.write(b"low")
        with open(os.path.join(self.card, ".hidden"), "wb") as f:
            f.write(b"h")
        os.symlink(self.outside, os.path.join(self.card, "LINK"))
        os.symlink(os.path.join(self.outside, "SECRET.TXT"), os.path.join(self.card, "LFILE.TXT"))

    def outside_untouched(self):
        self.assertEqual(sorted(os.listdir(self.outside)), ["SECRET.TXT"])
        with open(os.path.join(self.outside, "SECRET.TXT"), "rb") as f:
            self.assertEqual(f.read(), b"secret")

    def listing(self, path=None):
        q = "" if path is None else "?" + urllib_quote({"path": path})
        return self.call("GET", "/api/v1/gemdrive/files" + q)

    def put(self, rel, data, overwrite=None):
        q = "" if overwrite is None else f"?overwrite={overwrite}"
        return self.http("PUT", "/api/v1/gemdrive/files" + rel + q, data,
                         {"Content-Type": "application/octet-stream"})


def urllib_quote(d):
    import urllib.parse
    return urllib.parse.urlencode(d)


MTIME = re.compile(r"^(19[89]\d|20\d\d|210[0-7])-\d\d-\d\dT\d\d:\d\d:[0-5][02468]$")


class GemdriveStatusTests(CardCase):
    def test_status_shape(self):
        """P 7.4.2 health: the keys in their order; what the emulator has is real, every hardware-bound key and build
        null (lead ruling), "emulated": true added; P 7.4.3 volume: {ok, total_b, free_b, fs_type} for the whole
        volume, fs_type UNKNOWN (a host folder is none of FAT12, FAT16, FAT32, EXFAT)"""
        status, body = self.call("GET", "/api/v1/system/health")
        self.assertEqual(status, 200)
        self.assertEqual(list(body), ["ok", "version", "build", "debug", "uptime_s", "heap", "stack", "code_in_ram",
                                      "reset", "watchdog", "rom3_overruns", "debugcap_dropped", "usbcdc_dropped",
                                      "wifi", "emulated"])
        self.assertEqual((body["ok"], body["version"], body["build"], body["debug"], body["emulated"]),
                         (True, "vtest", None, False, True))            # P 7.4.1, ruling 37: "v" + version
        self.assertIsInstance(body["uptime_s"], int)
        for k in ("heap", "stack", "code_in_ram", "reset", "watchdog", "rom3_overruns", "debugcap_dropped",
                  "usbcdc_dropped", "wifi"):
            self.assertIsNone(body[k], k)
        status, body = self.call("GET", "/api/v1/gemdrive/volume")
        vfs = os.statvfs(self.card)
        self.assertEqual(status, 200)
        self.assertEqual(list(body), ["ok", "total_b", "free_b", "fs_type"])
        self.assertEqual((body["total_b"], body["fs_type"]), (vfs.f_blocks * vfs.f_frsize, "UNKNOWN"))
        self.assertIsInstance(body["free_b"], int)
        gone = self.card + ".away"
        os.rename(self.card, gone)
        try:
            self.assert_error(self.call("GET", "/api/v1/gemdrive/volume"), 503, "no_sd_card")
            self.assert_error(self.call("GET", "/api/v1/gemdrive/files"), 503, "no_sd_card")
            self.assertEqual(self.call("GET", "/api/v1/system/health")[0], 200)     # no card needed
        finally:
            os.rename(gone, self.card)


class ListingTests(CardCase):
    def test_ls(self):
        """P 7.4.4: a chunked JSON listing {ok, path, entries [{name, size, is_dir, mtime}], truncated}; names
        upper-cased; folders size 0; mtime YYYY-MM-DDTHH:MM:SS in even seconds; the query path normalised; a file
        is 422 is_file, a missing folder 404 not_found, '..' 400 bad_path; entries a link leading out of the folder
        and hidden host names are not listed (cartfs.entries)"""
        status, headers, data = self.http("GET", "/api/v1/gemdrive/files")
        self.assertEqual(status, 200)
        self.assertEqual([h for h, _ in headers], ["Server", "Connection", "Content-Type", "Transfer-Encoding"])
        self.assertTrue(data.endswith(b"}\n"))
        body = json.loads(data)
        self.assertEqual(list(body), ["ok", "path", "entries", "truncated"])
        self.assertEqual((body["path"], body["truncated"]), ("/", False))
        got = {e["name"]: (e["size"], e["is_dir"]) for e in body["entries"]}
        self.assertEqual(got, {"TOOLS": (0, True), "README.TXT": (5, False), "LOWER.TXT": (3, False)})
        for e in body["entries"]:
            self.assertEqual(list(e), ["name", "size", "is_dir", "mtime"])
            self.assertRegex(e["mtime"], MTIME)
        self.assertEqual(self.listing("/tools")[1]["path"], "/TOOLS")
        self.assertEqual([e["name"] for e in self.listing("tools/./")[1]["entries"]], ["NOP0.TOS"])
        self.assertEqual(self.listing("")[1]["path"], "/")
        self.assert_error(self.listing("/README.TXT"), 422, "is_file")
        self.assert_error(self.listing("/NOPE"), 404, "not_found")
        self.assert_error(self.listing("/../TOOLS"), 400, "bad_path")
        self.assert_error(self.call("GET", "/api/v1/gemdrive/files?path=%ZZ"), 400, "bad_path")
        # P 7.4.0: the request path is cut to 191 bytes, silently: what lies past byte 191 is never seen
        target = "/api/v1/gemdrive/files/" + "./" * 79 + "README.TXT"
        self.assertEqual(len(target), 191)
        self.assertEqual(self.http("GET", target + "ZZZ")[::2], (200, b"hello"))
        # HEAD: the headers and the end marker, no entries
        out = self.raw(b"HEAD /api/v1/gemdrive/files HTTP/1.1\r\nHost: x\r\n\r\n")
        self.assertTrue(out.startswith(b"HTTP/1.1 200 OK\r\n"))
        self.assertTrue(out.endswith(b"\r\n\r\n0\r\n\r\n"), out)

    def test_listing_quirks(self):
        """P 7.4.4 steps 7 and 11 (cartapi QUIRKS listing_48_drop, listing_1000_truncated): a normalised path of 48
        bytes or more closes the connection with no answer; exactly 1,000 entries report truncated"""
        deep47 = "/AAAAAAAA/BBBBBBBB/CCCCCCCC/DDDDDDDD/EEEEEEEE/F"
        os.makedirs(self.card + deep47)
        os.makedirs(self.card + deep47 + "F")
        self.assertEqual((len(deep47), len(deep47 + "F")), (47, 48))
        self.assertEqual(self.listing(deep47)[0], 200)
        q = urllib_quote({"path": deep47 + "F"}).encode()
        self.assertEqual(self.raw(b"GET /api/v1/gemdrive/files?" + q + b" HTTP/1.1\r\nHost: x\r\n\r\n"), b"")
        for n, name in ((999, "ALMOST"), (1000, "FULL")):
            os.makedirs(os.path.join(self.card, name))
            for i in range(n):
                open(os.path.join(self.card, name, f"F{i:04d}"), "wb").close()
            body = self.listing("/" + name)[1]
            self.assertEqual((len(body["entries"]), body["truncated"]), (n, n == 1000), name)
        self.assertIn("listing_48_drop", cartapi.QUIRKS)
        self.assertIn("listing_1000_truncated", cartapi.QUIRKS)


class TransferTests(CardCase):
    def test_put_get_roundtrip(self):
        """P 7.4.5 and 7.4.6: PUT creates (201, Location) or with overwrite=1 replaces (200); GET gives the bytes
        back with P's headers; the 8.3 rule on the last component; ranges"""
        data = bytes(range(256)) * 12
        status, headers, body = self.put("/new.bin", data, 0)
        self.assertEqual((status, json.loads(body)), (201, {"ok": True, "path": "/NEW.BIN", "size": 3072}))
        self.assertEqual([h for h, _ in headers], ["Server", "Connection", "Location", "Content-Type",
                                                   "Content-Length"])
        self.assertEqual(dict(headers)["Location"], "/api/v1/gemdrive/files/NEW.BIN")
        with open(os.path.join(self.card, "NEW.BIN"), "rb") as f:
            self.assertEqual(f.read(), data)
        self.assert_error((self.put("/NEW.BIN", b"x", 0)[0], json.loads(self.put("/NEW.BIN", b"x", 0)[2])), 409,
                          "conflict")
        self.assertEqual(self.put("/NEW.BIN", b"x")[0], 409)                    # overwrite absent is 0
        self.assertEqual(json.loads(self.put("/NEW.BIN", b"x", 2)[2])["code"], "bad_query")
        status, headers, body = self.put("/NEW.BIN", data[::-1], 1)
        self.assertEqual((status, "Location" in dict(headers)), (200, False))
        self.assertEqual(json.loads(body)["size"], len(data))
        status, headers, got = self.http("GET", "/api/v1/gemdrive/files/new.bin")
        self.assertEqual((status, got), (200, data[::-1]))
        self.assertEqual(headers, [("Server", "md-devops/test"), ("Connection", "close"), ("Accept-Ranges", "bytes"),
                                   ("Content-Type", "application/octet-stream"), ("Content-Length", "3072")])
        status, head_headers, empty = self.http("HEAD", "/api/v1/gemdrive/files/NEW.BIN")
        self.assertEqual((status, head_headers, empty), (200, headers, b""))
        # ranges (P 7.4.6 step 5)
        rev = data[::-1]
        for rng, want_status, want, crange in (("bytes=0-", 200, rev, None), ("bytes=10-19", 206, rev[10:20],
                                               "bytes 10-19/3072"), ("bytes=-5", 206, rev[-5:], "bytes 3067-3071/3072"),
                                               ("bytes=3070-9999", 206, rev[3070:], "bytes 3070-3071/3072"),
                                               ("bytes=-9999", 200, rev, None)):
            status, headers, got = self.http("GET", "/api/v1/gemdrive/files/NEW.BIN", headers={"Range": rng})
            self.assertEqual((status, got, dict(headers).get("Content-Range")), (want_status, want, crange), rng)
        for rng in ("bytes=3072-", "bytes=5-4", "bytes=-0", "items=1-2", "bytes=1-2,4-5", "bytes=12"):
            status, headers, got = self.http("GET", "/api/v1/gemdrive/files/NEW.BIN", headers={"Range": rng})
            self.assertEqual((status, json.loads(got)["code"], dict(headers).get("Content-Range")),
                             (416, "range_invalid", "bytes */3072"), rng)
            self.assertEqual([h for h, _ in headers], ["Server", "Connection", "Content-Range", "Content-Type",
                                                       "Content-Length"])
        # refusals
        self.assert_error(self.call("GET", "/api/v1/gemdrive/files/TOOLS"), 404, "is_directory")
        self.assert_error(self.call("GET", "/api/v1/gemdrive/files/NOPE.BIN"), 404, "not_found")
        self.assert_error(self.call("GET", "/api/v1/gemdrive/files/"), 404, "not_found")
        for rel, code in (("/LONGNAME9.TXT", "name_too_long"), ("/A.TEXT", "name_too_long"), ("/A.B.C", "bad_path"),
                          ("/A+B", "bad_path"), ("/.X", "bad_path"), ("/TOOLS/A%2AB", "bad_path"), ("/C:", "bad_path")):
            self.assertEqual((self.put(rel, b"x", 1)[0], json.loads(self.put(rel, b"x", 1)[2])["code"]),
                             (400, code), rel)
        self.assertEqual(json.loads(self.put("/TOOLS", b"x", 1)[2])["code"], "is_directory")
        self.assertEqual(json.loads(self.put("//", b"x", 1)[2])["code"], "conflict")
        self.assertEqual(json.loads(self.put("/NODIR/X.BIN", b"x", 1)[2])["code"], "not_found")
        self.assertEqual(json.loads(self.put("/X/rename", b"x", 1)[2])["code"], "method_not_allowed")
        empty = self.put("/EMPTY.BIN", b"", 0)
        self.assertEqual((empty[0], os.path.getsize(os.path.join(self.card, "EMPTY.BIN"))), (201, 0))
        out = self.raw(b"PUT /api/v1/gemdrive/files/NOLEN.BIN HTTP/1.1\r\nHost: x\r\n\r\n")
        self.assertTrue(out.startswith(b"HTTP/1.1 411 "), out[:40])
        out = self.raw(b"PUT /api/v1/gemdrive/files/BIG.BIN HTTP/1.1\r\nHost: x\r\nContent-Length: 4194305\r\n\r\n")
        self.assertTrue(out.startswith(b"HTTP/1.1 413 "), out[:40])
        self.assertFalse(os.path.exists(os.path.join(self.card, "BIG.BIN")))
        self.outside_untouched()

    def test_an_interrupted_put_is_deleted(self):
        """P 7.4.5: a body that ends early: the half-written file is deleted, an overwritten one with it (cartapi
        QUIRKS put_partial_deleted)"""
        for rel, overwrite in (("PART.BIN", 0), ("README.TXT", 1)):
            with socket.create_connection(("127.0.0.1", self.port), timeout=5) as s:
                s.sendall(b"PUT /api/v1/gemdrive/files/%s?overwrite=%d HTTP/1.1\r\nHost: x\r\nContent-Length: 1000"
                          b"\r\n\r\n%s" % (rel.encode(), overwrite, b"z" * 10))
                time.sleep(0.2)
            end = time.monotonic() + 3
            while os.path.exists(os.path.join(self.card, rel)) and time.monotonic() < end:
                time.sleep(0.01)
            self.assertFalse(os.path.exists(os.path.join(self.card, rel)), rel)
        self.assertIn("put_partial_deleted", cartapi.QUIRKS)

    def test_a_file_transfer_never_holds_the_lock_and_sets_the_busy_flag(self):
        """review focus: file bytes are never read or written with the lock held, so a slow download or upload
        does not delay the ST; P 7.4.5, 7.4.6: one shared flag, so a second transfer meanwhile is 503 busy with a
        JSON body and Retry-After: 1"""
        big = os.urandom(3 * 1024 * 1024)
        with open(os.path.join(self.card, "BIG.BIN"), "wb") as f:
            f.write(big)
        s = socket.create_connection(("127.0.0.1", self.port), timeout=10)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
        s.sendall(b"GET /api/v1/gemdrive/files/BIG.BIN HTTP/1.1\r\nHost: x\r\n\r\n")
        got = s.recv(4096)
        self.assertTrue(got.startswith(b"HTTP/1.1 200 OK"))
        for _ in range(10):                       # the server is blocked writing to a client that does not read
            self.assert_lock_free("a download")
            time.sleep(0.02)
        status, headers, body = self.http("GET", "/api/v1/gemdrive/files/README.TXT")
        self.assertEqual((status, json.loads(body)["code"], dict(headers).get("Retry-After")), (503, "busy", "1"))
        self.settle(1)
        self.assertEqual(self.put("/OTHER.BIN", b"x", 0)[0], 503)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 20)       # now take the rest quickly
        while True:
            more = s.recv(1 << 16)
            if not more:
                break
            got += more
        s.close()
        self.assertEqual(got.split(b"\r\n\r\n", 1)[1], big)
        # an upload whose body trickles in: the lock stays free
        s = socket.create_connection(("127.0.0.1", self.port), timeout=10)
        s.sendall(b"PUT /api/v1/gemdrive/files/SLOW.BIN HTTP/1.1\r\nHost: x\r\nContent-Length: 8\r\n\r\nabcd")
        time.sleep(0.1)
        for _ in range(5):
            self.assert_lock_free("an upload")
            time.sleep(0.02)
        s.sendall(b"efgh")
        reply = b""
        while True:
            more = s.recv(4096)
            if not more:
                break
            reply += more
        s.close()
        self.assertTrue(reply.startswith(b"HTTP/1.1 201 "), reply[:40])
        with open(os.path.join(self.card, "SLOW.BIN"), "rb") as f:
            self.assertEqual(f.read(), b"abcdefgh")


class FolderTests(CardCase):
    def test_mkdir_mv_rm(self):
        """P 7.4.7, 7.4.8: folder create (201, Location), file and folder rename ({ok, from, to}; "to" from the
        card folder's root, not percent-decoded), file and folder delete (204, no body), each with its refusals"""
        status, headers, body = self.http("POST", "/api/v1/gemdrive/folders/games", b"")
        self.assertEqual((status, json.loads(body)), (201, {"ok": True, "path": "/GAMES"}))
        self.assertEqual(dict(headers)["Location"], "/api/v1/gemdrive/folders/GAMES")
        self.assertTrue(os.path.isdir(os.path.join(self.card, "GAMES")))
        for path, status, code in (("/GAMES", 409, "conflict"), ("/README.TXT", 409, "conflict"),
                                   ("/NOPE/SUB", 404, "not_found"), ("/TOOLONGNAME", 400, "name_too_long"),
                                   ("//", 409, "conflict")):
            self.assert_error(self.call("POST", "/api/v1/gemdrive/folders" + path, b""), status, code)
        self.assert_error(self.call("POST", "/api/v1/gemdrive/folders/", b""), 404, "not_found")
        self.assertEqual(self.put("/GAMES/A.TOS", b"game", 0)[0], 201)
        mv = "/api/v1/gemdrive/files/GAMES/A.TOS/rename"
        self.assertEqual(self.call("POST", mv, {"to": "/games/b.tos"}),
                         (200, {"ok": True, "from": "/GAMES/A.TOS", "to": "/GAMES/B.TOS"}))
        self.assertEqual(self.call("POST", "/api/v1/gemdrive/files/GAMES/B.TOS/rename", {"to": "C.TOS"}),
                         (200, {"ok": True, "from": "/GAMES/B.TOS", "to": "/C.TOS"}))
        with open(os.path.join(self.card, "C.TOS"), "rb") as f:
            self.assertEqual(f.read(), b"game")
        cmv = "/api/v1/gemdrive/files/C.TOS/rename"
        self.assertEqual(self.call("POST", cmv, {"to": "/C.TOS"})[0], 200)
        for body, status, code in (({"to": "/README.TXT"}, 409, "conflict"), ({"to": "/TOOLS"}, 409, "conflict"),
                                   ({"to": "/NODIR/X.TOS"}, 404, "not_found"), ({"to": "/"}, 409, "conflict"),
                                   ({"to": "/LONGNAME9.TOS"}, 400, "name_too_long"), ({"x": "/D.TOS"}, 422,
                                   "unprocessable"), ({"to": "/" + "A" * 191}, 422, "bad_json")):
            self.assert_error(self.call("POST", cmv, body), status, code)
        self.assert_error(self.call("POST", cmv, b"", JSON_HEADERS), 411, "length_required")
        self.assert_error(self.call("POST", cmv, b'{"to":"/D.TOS"}', {"Content-Type": "text/plain"}), 415,
                          "unsupported_media")
        self.assert_error(self.call("POST", "/api/v1/gemdrive/files/GAMES/rename", {"to": "/G2"}), 404,
                          "is_directory")
        self.assert_error(self.call("POST", "/api/v1/gemdrive/files/NOPE.TOS/rename", {"to": "/N2.TOS"}), 404,
                          "not_found")
        self.assertEqual(self.call("POST", cmv, {"to": "/%41.TOS"})[1]["to"], "/%41.TOS")    # never decoded
        self.assertTrue(os.path.isfile(os.path.join(self.card, "%41.TOS")))
        # folders
        self.assertEqual(self.call("POST", "/api/v1/gemdrive/folders/GAMES/rename", {"to": "/PLAY"}),
                         (200, {"ok": True, "from": "/GAMES", "to": "/PLAY"}))
        self.assert_error(self.call("POST", "/api/v1/gemdrive/folders/PLAY/rename", {"to": "/PLAY/SUB"}), 422,
                          "unprocessable")
        self.assertEqual(self.call("POST", "/api/v1/gemdrive/folders/GHOST/rename", {"to": "/GHOST"})[0], 200)
        self.assert_error(self.call("POST", "/api/v1/gemdrive/folders//rename", {"to": "/X"}), 409, "conflict")
        self.assert_error(self.call("POST", "/api/v1/gemdrive/folders/README.TXT/rename", {"to": "/R2"}), 404,
                          "is_file")
        # deletes
        self.assertEqual(self.put("/PLAY/KEEP.TXT", b"k", 0)[0], 201)
        status, headers, body = self.http("DELETE", "/api/v1/gemdrive/files/%2541.TOS")
        self.assertEqual((status, body, dict(headers)["Content-Type"], dict(headers)["Content-Length"]),
                         (204, b"", "application/json", "0"))
        self.assert_error(self.call("DELETE", "/api/v1/gemdrive/files/%2541.TOS"), 404, "not_found")
        self.assert_error(self.call("DELETE", "/api/v1/gemdrive/files/PLAY"), 404, "is_directory")
        self.assert_error(self.call("DELETE", "/api/v1/gemdrive/files/"), 404, "not_found")
        self.assert_error(self.call("DELETE", "/api/v1/gemdrive/folders/PLAY"), 409, "conflict")    # not empty
        self.assert_error(self.call("DELETE", "/api/v1/gemdrive/folders/README.TXT"), 404, "is_file")
        self.assert_error(self.call("DELETE", "/api/v1/gemdrive/folders//"), 409, "conflict")
        self.assertEqual(self.put("/RO.TXT", b"r", 0)[0], 201)
        os.chmod(os.path.join(self.card, "RO.TXT"), 0o444)
        self.assert_error(self.call("DELETE", "/api/v1/gemdrive/files/RO.TXT"), 409, "conflict")     # read-only
        self.assertTrue(os.path.exists(os.path.join(self.card, "RO.TXT")))
        self.assertEqual(self.call("DELETE", "/api/v1/gemdrive/files/PLAY/KEEP.TXT")[0], 204)
        self.assertEqual(self.call("DELETE", "/api/v1/gemdrive/folders/PLAY")[0], 204)
        self.assertFalse(os.path.exists(os.path.join(self.card, "PLAY")))
        # wrong methods (P 7.4.0)
        for method, path, allow in (("POST", "/api/v1/gemdrive/files/C.TOS", "GET, HEAD, DELETE"),
                                    ("GET", "/api/v1/gemdrive/files/C.TOS/rename", "POST"),
                                    ("GET", "/api/v1/gemdrive/folders/TOOLS", "POST, DELETE"),
                                    ("GET", "/api/v1/gemdrive/folders/TOOLS/rename", "POST")):
            status, headers, _ = self.http(method, path, b"" if method == "POST" else None)
            self.assertEqual((status, dict(headers).get("Allow")), (405, allow), (method, path))
        self.outside_untouched()

    def test_a_file_the_st_holds_open_is_not_deleted(self):
        """P 7.4.8: unlink "denied" when the ST holds the file open (a GEMDRIVE handle) is 409 conflict"""
        self.runner()
        fopen = cartemu.Command("gemdrive-ram", True, 0x043D, 14, {"d0": 0x43D, "d3": 0}, b"D:\\README.TXT\0",
                                0x33330001)
        self.st(fopen)
        self.assert_error(self.call("DELETE", "/api/v1/gemdrive/files/README.TXT"), 409, "conflict")
        self.assertTrue(os.path.exists(os.path.join(self.card, "README.TXT")))
        self.st(cartemu.Command("gemdrive-ram", False, 0x043E, 2, {"d0": 0x43E, "d3": 64}, None, 0x33330002))
        self.assertEqual(self.call("DELETE", "/api/v1/gemdrive/files/README.TXT")[0], 204)


class EscapeTests(CardCase):
    def test_path_escape_refused(self):
        """review focus: a path that tries to leave the card folder ('..' in any spelling, a second drive letter, an
        absolute host path, a link inside the folder leading out) is refused with the protocol's error, and nothing
        outside the folder is read, listed, written, renamed or deleted"""
        for path in ("/api/v1/gemdrive/files/../SECRET.TXT", "/api/v1/gemdrive/files/%2E%2E/SECRET.TXT",
                     "/api/v1/gemdrive/files/TOOLS/..%2F..%2FSECRET.TXT", "/api/v1/gemdrive/files/A%00"):
            self.assert_error(self.call("GET", path), 400, "bad_path")
        self.assert_error(self.listing("/.."), 400, "bad_path")
        for path in ("/api/v1/gemdrive/files/LFILE.TXT", "/api/v1/gemdrive/files/LINK/SECRET.TXT",
                     "/api/v1/gemdrive/files/C:/SECRET.TXT", "/api/v1/gemdrive/files/" + self.outside + "/SECRET.TXT"):
            status, _, body = self.http("GET", path)
            self.assertEqual((status, json.loads(body)["code"]), (404, "not_found"), path)
            self.assertNotIn(b"secret", body)
        self.assert_error(self.listing("/LINK"), 404, "not_found")
        names = [e["name"] for e in self.listing("/")[1]["entries"]]
        self.assertNotIn("LINK", names)
        self.assertNotIn("LFILE.TXT", names)
        self.assertEqual(json.loads(self.put("/LINK/NEW.TXT", b"x", 1)[2])["code"], "not_found")
        self.assertEqual(json.loads(self.put("/LFILE.TXT", b"overwritten", 1)[2])["code"], "not_found")
        self.assert_error(self.call("DELETE", "/api/v1/gemdrive/files/LFILE.TXT"), 404, "not_found")
        self.assert_error(self.call("DELETE", "/api/v1/gemdrive/files/LINK/SECRET.TXT"), 404, "not_found")
        self.assert_error(self.call("DELETE", "/api/v1/gemdrive/folders/LINK"), 404, "not_found")
        self.assert_error(self.call("POST", "/api/v1/gemdrive/folders/LINK/SUB", b""), 404, "not_found")
        self.assert_error(self.call("POST", "/api/v1/gemdrive/files/README.TXT/rename", {"to": "/LINK/R.TXT"}), 404,
                          "not_found")
        self.assert_error(self.call("POST", "/api/v1/gemdrive/files/LFILE.TXT/rename", {"to": "/MINE.TXT"}), 404,
                          "not_found")
        self.assert_error(self.call("POST", "/api/v1/gemdrive/files/README.TXT/rename", {"to": "/../R.TXT"}), 400,
                          "bad_path")
        self.assert_error(self.call("POST", "/api/v1/gemdrive/folders/LINK/rename", {"to": "/MINE"}), 404,
                          "not_found")
        self.runner()
        self.assert_error(self.call("POST", "/api/v1/runner/run", {"path": "/LFILE.TXT"}), 404, "not_found")
        self.assert_error(self.call("POST", "/api/v1/runner/cd", {"path": "/LINK"}), 404, "not_found")
        self.outside_untouched()
        self.assertTrue(os.path.islink(os.path.join(self.card, "LFILE.TXT")))
        self.assertTrue(os.path.isfile(os.path.join(self.card, "README.TXT")))


class WorkerTests(CardCase):
    """the owner's workers, unchanged, as subprocesses against the emulated interface (SIDECART_HOST)"""

    def worker(self, script, *args):
        env = dict(os.environ, SIDECART_HOST=f"127.0.0.1:{self.port}")
        env.pop("ATARI_CARD_ROOT", None)
        r = subprocess.run([sys.executable, os.path.join(HERE, script), *args], capture_output=True, text=True,
                           env=env, timeout=60)
        return r.returncode, [json.loads(x) for x in r.stdout.splitlines() if x.startswith("{")], r.stderr

    def test_workers_against_the_interface(self):
        code, evs, err = self.worker("sidecart.py", "status")
        self.assertEqual(code, 0, (evs, err))
        ev = evs[-1]
        self.assertEqual((ev["ev"], ev["ok"], ev["version"], ev["volume"]["fs"], ev["runner"]["active"]),
                         ("sidecart", True, "vtest", "UNKNOWN", False))
        self.assertEqual(ev["debug"], {"ring_used": 0, "bytes_dropped": 0, "usbcdc_attached": False})
        self.assertEqual((ev["wifi"], ev["heap_free"], ev["crash_count"]), (None, None, None))   # health's nulls
        code, evs, err = self.worker("card.py", "ls", "/")
        self.assertEqual(code, 0, (evs, err))
        self.assertEqual((evs[-1]["mode"], sorted(e["name"] for e in evs[-1]["entries"])),
                         ("devops", ["LOWER.TXT", "README.TXT", "TOOLS"]))
        here = tempfile.mkdtemp(prefix="cartapi-worker-")
        self.addCleanup(shutil.rmtree, here, True)
        local = os.path.join(here, "up.bin")
        data = os.urandom(70000)
        with open(local, "wb") as f:
            f.write(data)
        code, evs, err = self.worker("card.py", "put", local, "/TOOLS/UP.BIN", "--check")
        self.assertEqual(code, 0, (evs, err))
        self.assertEqual((evs[-1]["verified"], evs[-1]["created"], evs[-1]["checked"]), (True, True, "bytes"))
        back = os.path.join(here, "back.bin")
        code, evs, err = self.worker("card.py", "get", "/TOOLS/UP.BIN", back)
        self.assertEqual(code, 0, (evs, err))
        with open(back, "rb") as f:
            self.assertEqual(f.read(), data)
        code, evs, err = self.worker("card.py", "rm", "/TOOLS/UP.BIN", "--yes")
        self.assertEqual((code, evs[-1]["ev"]), (0, "removed"), (evs, err))
        self.assertFalse(os.path.exists(os.path.join(self.card, "TOOLS", "UP.BIN")))
        code, evs, err = self.worker("card.py", "mkdir", "/NEWDIR/SUB")
        self.assertEqual(code, 0, (evs, err))
        self.assertTrue(os.path.isdir(os.path.join(self.card, "NEWDIR", "SUB")))
        code, evs, err = self.worker("card.py", "mv", "/NEWDIR/SUB", "/NEWDIR/SUB2")
        self.assertEqual(code, 0, (evs, err))
        code, evs, err = self.worker("sidecart.py", "ls", "/NEWDIR")
        self.assertEqual([e["name"] for e in evs[-1]["entries"]], ["SUB2"])
        code, evs, err = self.worker("sidecart.py", "rmdir", "/NEWDIR/SUB2", "--yes")
        self.assertEqual(code, 0, (evs, err))
        code, evs, err = self.worker("sidecart.py", "runner")
        self.assertEqual(code, 0, (evs, err))
        # P 7.4.4 step 7 (QUIRKS listing_48_drop): the worker's own workaround (sidecart.py's listing_dropped) works
        # against the emulator: tree reports the 48-byte folder unlistable and goes on; a file in it is still fetched
        deep = "/AAAAAAAA/BBBBBBBB/CCCCCCCC/DDDDDDDD/EEEEEEEE/FF"
        os.makedirs(self.card + deep)
        with open(self.card + deep + "/IN.TXT", "wb") as f:
            f.write(b"deep")
        code, evs, err = self.worker("sidecart.py", "tree", "/AAAAAAAA")
        self.assertEqual(code, 0, (evs, err))
        self.assertEqual([e["path"] for e in evs if e["ev"] == "unlistable"], [deep])
        self.assertEqual(evs[-1]["unlistable"], [deep])
        code, evs, err = self.worker("sidecart.py", "ls", deep)
        self.assertNotEqual(code, 0)
        self.assertEqual(evs[-1].get("code"), "listing_dropped", evs)
        code, evs, err = self.worker("sidecart.py", "get", deep + "/IN.TXT", os.path.join(here, "in.txt"))
        self.assertEqual(code, 0, (evs, err))
        with open(os.path.join(here, "in.txt"), "rb") as f:
            self.assertEqual(f.read(), b"deep")
        self.outside_untouched()


if __name__ == "__main__":
    unittest.main()
