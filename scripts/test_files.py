"""Tests of files.py (the File Manager worker) against a fake File Manager: no cartridge, no network.

The fake answers the routes files.py calls with what md-browser v2.1.1's page scripts expect, and raises on
anything else, so a test that reaches for a route it did not set up fails instead of going to the LAN.

Gaps / not covered: the firmware's own answers (its name validation, what upload_cancel does after a lost
upload_end, whether a copy can go back to idle without a 'completed' phase) are not reproduced; the fake
only stands for the shapes files.py reads. db_search's real CSV shards are not fetched."""
import io
import json
import unittest
from contextlib import redirect_stdout
from unittest import mock

import files


class FakeFM:
    """Route -> answer. An answer is a dict / list (JSON), an exception to raise, or a callable(params)."""

    def __init__(self, routes=None):
        self.routes = {"error.shtml": b"<title>File and Download Manager (v2.1.1)</title>"}
        self.routes.update(routes or {})
        self.calls = []

    def raw(self, route, params=None, timeout=None, body=None):
        self.calls.append((route, dict(params or {})))
        if route not in self.routes:
            raise AssertionError(f"unexpected route {route} {params}")
        a = self.routes[route]
        if callable(a) and not isinstance(a, type):
            a = a(params or {})
        if isinstance(a, BaseException):
            raise a
        if isinstance(a, bytes):
            return 200, a
        return 200, json.dumps(a).encode()

    def routes_called(self):
        return [r for r, _ in self.calls]


def run(argv, fake):
    clock = [1000.0]

    def sleep(s):
        clock[0] += s

    out = io.StringIO()
    with mock.patch.object(files.Files, "raw", lambda self, *a, **k: fake.raw(*a, **k)), \
            mock.patch.object(files.time, "sleep", sleep), mock.patch.object(files.time, "time", lambda: clock[0]), \
            redirect_stdout(out):
        code = files.main(["files.py", "--host", "fake.invalid"] + argv)
    return code, [json.loads(x) for x in out.getvalue().splitlines() if x.startswith("{")], out.getvalue()


class ConfirmTest(unittest.TestCase):
    """G03: the worker refuses a deletion without --yes, before it talks to the device at all."""

    def test_rm_without_yes_refuses_and_contacts_nothing(self):
        fake = FakeFM({"del.cgi": {}})
        code, evs, _ = run(["rm", "/devops/X.ST"], fake)
        self.assertEqual(code, 4)
        self.assertEqual(fake.calls, [])
        self.assertIn("--yes", evs[-1]["error"])

    def test_rm_recursive_without_yes_refuses(self):
        fake = FakeFM({"del.cgi": {}})
        code, _, _ = run(["rm", "/devops/OLD", "--recursive"], fake)
        self.assertEqual(code, 4)
        self.assertNotIn("del.cgi", fake.routes_called())

    def test_rm_with_yes_deletes(self):
        fake = FakeFM({"del.cgi": {}})
        code, evs, _ = run(["rm", "/devops/OLD", "--recursive", "--yes"], fake)
        self.assertEqual(code, 0)
        self.assertIn(("del.cgi", {"folder": "/devops", "src": "OLD", "recursive": 1}), fake.calls)
        self.assertEqual(evs[-1]["ev"], "removed")

    def test_rm_yes_alone_is_not_a_path(self):
        fake = FakeFM({"del.cgi": {}})
        code, _, _ = run(["rm", "--yes"], fake)
        self.assertEqual(code, 4)
        self.assertNotIn("del.cgi", fake.routes_called())

    def test_imgrm_without_yes_refuses_and_contacts_nothing(self):
        fake = FakeFM({"img_del.cgi": {}})
        code, evs, _ = run(["imgrm", "/devops/FLOPPIES/W.st.rw", "/A.PRG"], fake)
        self.assertEqual(code, 4)
        self.assertEqual(fake.calls, [])
        self.assertIn("--yes", evs[-1]["error"])

    def test_imgrm_with_yes_deletes(self):
        fake = FakeFM({"img_del.cgi": {}})
        code, _, _ = run(["imgrm", "/devops/FLOPPIES/W.st.rw", "/A.PRG", "--yes"], fake)
        self.assertEqual(code, 0)
        self.assertIn("img_del.cgi", fake.routes_called())


class NameTest(unittest.TestCase):
    """G13: a new name is one path component: no separators, no '.' or '..', no control characters."""

    BAD = ["../X.ST", "A/B.ST", "A\\B.ST", "..", ".", "", "X\x00.ST"]

    def test_ren_refuses_a_name_that_is_not_one_component(self):
        for bad in self.BAD:
            fake = FakeFM({"ren.cgi": {}})
            code, _, _ = run(["ren", "/devops/X.ST", bad], fake)
            self.assertEqual(code, 4, bad)
            self.assertNotIn("ren.cgi", fake.routes_called(), bad)

    def test_ren_keeps_a_plain_long_name(self):
        fake = FakeFM({"ren.cgi": {}})
        code, evs, _ = run(["ren", "/devops/FLOPPIES/X.ST", "Work disk.st.rw"], fake)
        self.assertEqual(code, 0)
        self.assertEqual(evs[-1]["to"], "/devops/FLOPPIES/Work disk.st.rw")

    def test_imgren_refuses_a_name_that_is_not_one_component(self):
        for bad in self.BAD:
            fake = FakeFM({"img_ren.cgi": {}})
            code, _, _ = run(["imgren", "/devops/W.st.rw", "/A.PRG", bad], fake)
            self.assertEqual(code, 4, bad)
            self.assertNotIn("img_ren.cgi", fake.routes_called(), bad)

    def test_mkst_refuses_an_image_name_that_is_not_one_component(self):
        for bad in self.BAD:
            fake = FakeFM({"mkst.cgi": {"file": "X.st", "sizeBytes": 737280}})
            code, _, _ = run(["mkst", "/devops/FLOPPIES", bad, "720KB"], fake)
            self.assertEqual(code, 4, bad)
            self.assertNotIn("mkst.cgi", fake.routes_called(), bad)

    def test_mkst_with_a_plain_name_creates(self):
        fake = FakeFM({"mkst.cgi": {"file": "BLANK.st", "sizeBytes": 737280}})
        code, evs, _ = run(["mkst", "/devops/FLOPPIES", "BLANK", "720KB"], fake)
        self.assertEqual(code, 0)
        self.assertEqual(evs[-1]["remote"], "/devops/FLOPPIES/BLANK.st")


class FollowTest(unittest.TestCase):
    """G14: a card-side job that goes back to idle after running is finished, with or without a tick callback."""

    def follow(self, states, on_tick=None):
        seq = list(states)
        fake = FakeFM({"copy_status.cgi": lambda p: seq.pop(0) if len(seq) > 1 else seq[0]})
        fm = files.Files("fake.invalid")
        clock = [1000.0]

        def tick(s):
            clock[0] += s

        with mock.patch.object(files.Files, "raw", lambda self, *a, **k: fake.raw(*a, **k)), \
                mock.patch.object(files.time, "sleep", tick), mock.patch.object(files.time, "time", lambda: clock[0]):
            return fm.follow("copy_status.cgi", timeout=30, on_tick=on_tick)

    def test_running_then_idle_ends_without_a_callback(self):
        d = self.follow([{"status": "running"}, {"status": "idle"}, {"status": "idle"}])
        self.assertEqual(d["status"], "idle")

    def test_running_then_idle_ends_with_a_callback(self):
        ticks = []
        d = self.follow([{"status": "running", "percent": 10}, {"status": "idle"}, {"status": "idle"}], ticks.append)
        self.assertEqual(d["status"], "idle")
        self.assertEqual([t["status"] for t in ticks], ["running", "idle"])

    def test_idle_only_is_still_a_timeout(self):
        with self.assertRaises(files.FilesError) as cm:
            self.follow([{"status": "idle"}])
        self.assertEqual(cm.exception.code, "timeout")


class UploadTest(unittest.TestCase):
    """G14: a failed upload_end is cancelled and reconciled; a failed cancel is said, not swallowed."""

    def test_a_lost_upload_end_is_cancelled_and_the_cancel_failure_is_reported(self):
        fake = FakeFM({"upload_start.cgi": {"chunkSize": 4}, "upload_chunk.cgi": {},
                       "upload_end.cgi": files.FilesError(0, "unreachable", "upload_end.cgi: timed out"),
                       "upload_cancel.cgi": files.FilesError(0, "unreachable", "upload_cancel.cgi: timed out")})
        fm = files.Files("fake.invalid")
        with mock.patch.object(files.Files, "raw", lambda self, *a, **k: fake.raw(*a, **k)), \
                mock.patch.object(files.time, "sleep", lambda s: None):
            with self.assertRaises(files.FilesError) as cm:
                fm.put("/devops/X.BIN", b"12345678")
        self.assertIn("upload_cancel.cgi", fake.routes_called())
        self.assertIn("upload_end.cgi", str(cm.exception))
        self.assertIn("upload_cancel.cgi", str(cm.exception))

    def test_the_put_verb_lists_the_file_after_a_lost_upload_end(self):
        listings = [[], [{"n": "X.BIN", "s": 8, "a": 0, "t": 0}]]
        fake = FakeFM({"ls.cgi": lambda p: listings.pop(0) if len(listings) > 1 else listings[0],
                       "upload_start.cgi": {"chunkSize": 8192}, "upload_chunk.cgi": {},
                       "upload_end.cgi": files.FilesError(0, "unreachable", "upload_end.cgi: timed out"),
                       "upload_cancel.cgi": {}})
        import tempfile
        import os
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "X.BIN")
            with open(src, "wb") as f:
                f.write(b"12345678")
            code, evs, _ = run(["put", src, "/devops/X.BIN"], fake)
        self.assertEqual(code, 3)
        last = evs[-1]
        self.assertEqual(last["ev"], "error")
        self.assertEqual(last["listed_size"], 8)
        self.assertEqual(last["expected_bytes"], 8)
        self.assertIn("upload_end.cgi", last["error"])


class FetchTest(unittest.TestCase):
    """G11: fetch takes http URLs only and never echoes the query, credentials or fragment of the URL."""

    def test_a_non_http_url_is_refused_before_the_device_is_asked(self):
        for url in ("https://example.invalid/x.st", "ftp://example.invalid/x.st", "file:///etc/passwd", "example.invalid/x.st", "http:///x.st"):
            fake = FakeFM({"download.cgi": {}, "download_status.cgi": {"status": "completed"}})
            code, _, _ = run(["fetch", url, "/devops/FLOPPIES"], fake)
            self.assertEqual(code, 4, url)
            self.assertNotIn("download.cgi", fake.routes_called(), url)

    def test_the_output_leaves_out_query_and_credentials(self):
        fake = FakeFM({"download.cgi": {}, "download_status.cgi": {"status": "completed"}})
        url = "http://user:pw-secret-1@example.invalid/files/game.st?token=tok-secret-2#frag-secret-3"
        code, evs, text = run(["fetch", url, "/devops/FLOPPIES"], fake)
        self.assertEqual(code, 0)
        for secret in ("pw-secret-1", "tok-secret-2", "frag-secret-3", "user:"):
            self.assertNotIn(secret, text)
        self.assertEqual(evs[-1]["url"], "http://example.invalid/files/game.st?...")
        sent = [p for r, p in fake.calls if r == "download.cgi"][0]
        self.assertEqual(sent["url"], url)

    def test_an_error_that_echoes_the_url_is_scrubbed(self):
        url = "http://user:pw-secret-1@example.invalid/files/game.st?token=tok-secret-2#frag-secret-3"
        quoted = files.urllib.parse.quote(url, safe="")
        for answer in ({"status": "failed", "error": f"could not download {url}"},
                       files.FilesError(500, "http_500", f"download_status.cgi: bad {quoted} token=tok-secret-2")):
            fake = FakeFM({"download.cgi": {}, "download_status.cgi": answer})
            code, evs, text = run(["fetch", url, "/devops/FLOPPIES"], fake)
            self.assertNotEqual(code, 0)
            for secret in ("pw-secret-1", "tok-secret-2", "frag-secret-3", "user:", "user%3A"):
                self.assertNotIn(secret, text)
            self.assertEqual(evs[-1]["ev"], "error")

    def test_raw_scrubs_a_url_parameter_from_a_transport_error(self):
        url = "http://example.invalid/g.st?token=tok-secret-2"

        def urlopen(req, timeout=None):
            raise files.http.client.InvalidURL(f"URL can't contain control characters. {req.full_url!r}")

        with mock.patch.object(files.urllib.request, "urlopen", urlopen):
            with self.assertRaises(files.FilesError) as cm:
                files.Files("fake.invalid").raw("download.cgi", {"folder": "/x", "url": url})
        self.assertNotIn("tok-secret-2", str(cm.exception))
        self.assertIn("InvalidURL", str(cm.exception))

    def test_dbget_still_names_its_public_path(self):
        fake = FakeFM({"download.cgi": {}, "download_status.cgi": {"status": "completed"}})
        code, evs, _ = run(["dbget", "/db/m/MONKEY.ST", "/devops/FLOPPIES"], fake)
        self.assertEqual(code, 0)
        self.assertEqual(evs[-1]["url"], files.DB_BASE + "/db/m/MONKEY.ST")


class DbTest(unittest.TestCase):
    """G27: db reads the one shard of its first word's first character and says so."""

    CSV = "\n".join(['"Monkey Island";x;x;x;"Disk 1";"/db/m/MI1.ST"', '"Monkey Island 2";x;x;x;"Disk 1";"/db/m/MI2.ST"',
                     '"Midi Maze";x;x;x;"Disk";"/db/m/MM.ST"'])

    def test_db_names_the_shard_it_searched(self):
        asked = []

        class Resp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def urlopen(req, timeout=None):
            asked.append(req.full_url)
            return Resp(self.CSV.encode())

        out = io.StringIO()
        with mock.patch.object(files.urllib.request, "urlopen", urlopen), redirect_stdout(out):
            code = files.main(["files.py", "db", "monkey", "island"])
        evs = [json.loads(x) for x in out.getvalue().splitlines()]
        self.assertEqual(code, 0)
        self.assertEqual(asked, [files.DB_BASE + "/db/m.csv"])
        self.assertEqual(evs[-1]["shard"], "m")
        self.assertEqual(evs[-1]["count"], 2)
        self.assertIn("filed under another character were not searched", evs[-1]["scope"])


if __name__ == "__main__":
    unittest.main()
