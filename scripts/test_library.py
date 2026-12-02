"""Tests of library.py verify and intake against a library in a temporary folder and a card held in memory.

verify: an unknown category or an empty scope is not a complete check, a repair is judged from a new listing of the
card (not from what the host meant to upload), and --bytes compares the content of files whose size matches.
intake: nothing is read through, or written through, a symbolic link, and --sub cannot leave the title's folder.

Gaps / not covered: the fake card answers like DevOps with every folder listable; the File Manager's slower paths,
folders the device will not list, and real uploads are not exercised."""
import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
import zipfile
from unittest import mock

import card as cardmod
import library


class FakeCard:
    """A card as {path: bytes}; drop_puts names uploads that report success and never land."""
    mode = "devops"
    version = "test"

    def __init__(self, files, drop_puts=()):
        self.files = dict(files)
        self.drop_puts = set(drop_puts)

    def ls(self, path="/"):
        path = path.rstrip("/") or "/"
        pre = "" if path == "/" else path
        names = {}
        for p, data in self.files.items():
            if p.startswith(pre + "/"):
                rest = p[len(pre) + 1:]
                head = rest.split("/", 1)[0]
                names[head] = (len(data), "/" in rest)
        return [{"name": n, "size": 0 if d else s, "is_dir": d} for n, (s, d) in sorted(names.items())]

    def stat(self, path):
        folder, name = path.rsplit("/", 1)
        return next((e for e in self.ls(folder or "/") if e["name"] == name), None)

    def get(self, path):
        if path not in self.files:
            raise cardmod.CardError(404, "not_found", path)
        return self.files[path]

    def put(self, path, data, overwrite=True):
        if path not in self.drop_puts:
            self.files[path] = bytes(data)
        return 200, {}

    def mkdirs(self, path, made=None):
        pass


class LibraryCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="library-test-")
        self.addCleanup(shutil.rmtree, self.dir)
        self.root = os.path.join(self.dir, "software")
        self.staging = os.path.join(self.dir, "staging")
        for name, value in (("ROOT", self.root), ("STAGING", self.staging), ("TITLES", os.path.join(self.root, "titles.tsv")),
                            ("CUBLITE", os.path.join(self.root, "sequencers/cubase-lite/CUBLITE"))):
            p = mock.patch.object(library, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.put_local("SEQ/ALPHA/files/ALPHA.PRG", b"A" * 64)
        self.put_local("SEQ/ALPHA/files/DATA/SONG.MID", b"M" * 10)

    def put_local(self, rel, data):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def main(self, *argv, card=None):
        out = io.StringIO()
        with mock.patch.object(cardmod, "open_card", lambda host: card), contextlib.redirect_stdout(out):
            code = library.main(["library.py", *argv])
        return code, [json.loads(x) for x in out.getvalue().splitlines()]

    def card_with_library(self):
        return FakeCard({"/SOFTWARE/SEQ/ALPHA/ALPHA.PRG": b"A" * 64, "/SOFTWARE/SEQ/ALPHA/DATA/SONG.MID": b"M" * 10})


class StatusVsTest(LibraryCase):
    def titles(self, *rows):
        with open(library.TITLES, "w", encoding="utf-8") as f:
            f.write("# category\tdir\ttitle\tprogram\tlicence\trig\tscreen\tnote\tvs\tvs_basis\n")
            for r in rows:
                f.write("\t".join(r) + "\n")

    def title_event(self):
        code, events = self.main("status")
        self.assertEqual(code, 0)
        return [e for e in events if e["ev"] == "title" and e["dir"] == "ALPHA"][0]

    def test_a_ten_column_row_carries_vs_and_its_basis(self):
        self.titles(("SEQ", "ALPHA", "Alpha", "ALPHA.PRG", "free", "d20", "any", "n", "spp", "hatari"))
        e = self.title_event()
        self.assertEqual((e["vs"], e["vs_basis"]), ("spp", "hatari"))

    def test_an_eight_column_row_reads_empty(self):
        self.titles(("SEQ", "ALPHA", "Alpha", "ALPHA.PRG", "free", "d20", "any", "n"))
        e = self.title_event()
        self.assertEqual((e["vs"], e["vs_basis"]), ("", ""))
        self.assertEqual(e["note"], "n")

    def test_mixed_case_reads_lower_case(self):
        self.titles(("SEQ", "ALPHA", "Alpha", "ALPHA.PRG", "free", "d20", "any", "n", "SPP", "Docs"))
        e = self.title_event()
        self.assertEqual((e["vs"], e["vs_basis"]), ("spp", "docs"))

    def test_unknown_values_read_empty(self):
        self.titles(("SEQ", "ALPHA", "Alpha", "ALPHA.PRG", "free", "d20", "any", "n", "maybe", "guess"))
        e = self.title_event()
        self.assertEqual((e["vs"], e["vs_basis"]), ("", ""))

    def test_clock_and_no_are_kept(self):
        self.titles(("SEQ", "ALPHA", "Alpha", "ALPHA.PRG", "free", "d20", "any", "n", "clock", ""))
        self.assertEqual(self.title_event()["vs"], "clock")
        self.titles(("SEQ", "ALPHA", "Alpha", "ALPHA.PRG", "free", "d20", "any", "n", "no", "docs"))
        self.assertEqual(self.title_event()["vs"], "no")


class VerifyTest(LibraryCase):
    def test_a_category_the_library_does_not_have_is_an_error_not_a_complete_check(self):
        code, evs = self.main("verify", "--cat", "SEQUENCERS", card=self.card_with_library())
        self.assertEqual(code, 4)
        self.assertNotIn(True, [e.get("complete") for e in evs])

    def test_a_library_with_nothing_to_check_is_not_complete(self):
        shutil.rmtree(os.path.join(self.root, "SEQ"))
        os.makedirs(self.root, exist_ok=True)
        code, evs = self.main("verify", card=FakeCard({}))
        self.assertNotEqual(code, 0)
        self.assertNotIn(True, [e.get("complete") for e in evs])

    def test_the_whole_library_on_the_card_is_complete_and_says_it_was_checked_by_size(self):
        code, evs = self.main("verify", "--cat", "SEQ", card=self.card_with_library())
        self.assertEqual(code, 0)
        self.assertEqual((evs[-1]["complete"], evs[-1]["by_size"], evs[-1]["by_bytes"]), (True, 2, 0))

    def test_a_repair_that_did_not_land_is_found_by_listing_the_card_again(self):
        card = FakeCard({"/SOFTWARE/SEQ/ALPHA/ALPHA.PRG": b"A" * 64}, drop_puts={"/SOFTWARE/SEQ/ALPHA/DATA/SONG.MID"})
        code, evs = self.main("verify", "--fix", "--cat", "SEQ", card=card)
        self.assertEqual(code, 1)
        self.assertEqual((evs[-1]["complete"], evs[-1]["missing"]), (False, 1))

    def test_bytes_finds_a_same_size_file_with_other_content(self):
        card = self.card_with_library()
        card.files["/SOFTWARE/SEQ/ALPHA/ALPHA.PRG"] = b"B" * 64
        self.assertEqual(self.main("verify", "--cat", "SEQ", card=card)[0], 0)
        code, evs = self.main("verify", "--bytes", "--cat", "SEQ", card=card)
        self.assertEqual(code, 1)
        self.assertEqual((evs[-1]["mismatched"], evs[-1]["by_bytes"]), (1, 1))


class IntakeTest(LibraryCase):
    def stage(self, dir8, files):
        src = os.path.join(self.staging, dir8)
        os.makedirs(src, exist_ok=True)
        with zipfile.ZipFile(os.path.join(src, "PROG.ZIP"), "w") as z:
            for name, data in files.items():
                z.writestr(name, data)
        with open(os.path.join(src, "SOURCE.txt"), "w") as f:
            f.write("licence: freeware\n")
        return src

    def test_a_staged_symbolic_link_is_refused_and_nothing_is_unpacked(self):
        src = self.stage("BETA", {"BETA.PRG": b"x"})
        secret = os.path.join(self.dir, "secret.txt")
        with open(secret, "w") as f:
            f.write("outside the staging folder")
        os.symlink(secret, os.path.join(src, "README.TXT"))
        code, evs = self.main("intake", "BETA", "SEQ")
        self.assertEqual(code, 4)
        self.assertIn("symbolic link", evs[-1]["error"])
        self.assertFalse(os.path.exists(os.path.join(self.root, "SEQ", "BETA")))

    def test_a_symbolic_link_already_in_the_title_folder_is_not_written_through(self):
        self.stage("BETA", {"BETA.PRG": b"x"})
        outside = os.path.join(self.dir, "outside.txt")
        with open(outside, "w") as f:
            f.write("keep me")
        home = os.path.join(self.root, "SEQ", "BETA")
        os.makedirs(home)
        os.symlink(outside, os.path.join(home, "SOURCE.txt"))
        code, evs = self.main("intake", "BETA", "SEQ")
        self.assertEqual(code, 4)
        self.assertEqual(open(outside).read(), "keep me")

    def test_sub_cannot_point_outside_the_title(self):
        self.stage("BETA", {"BETA.PRG": b"x"})
        code, evs = self.main("intake", "BETA", "SEQ", "--sub", "PROG.ZIP=../../escape")
        self.assertEqual(code, 4)
        self.assertFalse(os.path.exists(os.path.join(self.root, "escape")))
        self.assertFalse(os.path.exists(os.path.join(self.root, "SEQ", "BETA", "files")))

    def test_a_clean_intake_still_works(self):
        self.stage("BETA", {"BETA/BETA.PRG": b"x", "BETA/DOC.TXT": b"y"})
        code, evs = self.main("intake", "BETA", "SEQ", "--strip", "--sub", "PROG.ZIP=BIN")
        self.assertEqual(code, 0)
        self.assertEqual(evs[-1]["programs"], ["D:\\SOFTWARE\\SEQ\\BETA\\BIN\\BETA.PRG"])


if __name__ == "__main__":
    unittest.main()
