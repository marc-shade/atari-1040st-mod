"""Tests of studio.py's build publishing and menu pull against a card held in memory (no device).

build must not touch the three live files (/FLOPPIES/STUDIO.ST, /TOOLS/STUDIO.PRG, /STUDIO.INF) until all three new
copies are on the card and read back identical; menu pull must not write its .bak through a symbolic link.

Gaps / not covered: the fake card stands for DevOps and the File Manager alike; how either app orders a delete and
a rename on the real card, and what it does when interrupted between them, is not exercised here."""
import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

import studio
from card import CardError


class FakeCard:
    mode = "devops"
    version = "test"

    def __init__(self, files, bad_readback=(), fail_put=()):
        self.files = dict(files)
        self.bad_readback = set(bad_readback)
        self.fail_put = set(fail_put)
        self.log = []

    def put(self, path, data, overwrite=True):
        self.log.append(("put", path))
        if path in self.fail_put:
            raise CardError(500, "io", f"{path}: write failed")
        self.files[path] = bytes(data)
        return 200, {}

    def get(self, path):
        if path not in self.files:
            raise CardError(404, "not_found", path)
        data = self.files[path]
        return data[:-1] + b"?" if path in self.bad_readback else data

    def stat(self, path):
        if path not in self.files:
            return None
        return {"name": path.rsplit("/", 1)[1], "size": len(self.files[path]), "is_dir": False}

    def rm(self, path):
        self.log.append(("rm", path))
        del self.files[path]

    def mv(self, src, dst):
        self.log.append(("mv", src, dst))
        if dst in self.files:
            raise CardError(409, "exists", dst)
        self.files[dst] = self.files.pop(src)


OLD = {studio.IMAGE_REMOTE: b"old image", studio.PRG_REMOTE: b"old prg", studio.INF_REMOTE: b"old inf"}


class BuildTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="studio-test-")
        self.addCleanup(shutil.rmtree, self.dir)
        self.image = os.path.join(self.dir, "STUDIO.ST")
        self.prg = os.path.join(self.dir, "STUDIO.PRG")
        self.inf = os.path.join(self.dir, "STUDIO.INF")
        self.mk = os.path.join(self.dir, "mkstudio.sh")
        with open(self.mk, "w") as f:
            f.write('printf "new image" > "$1"\n')
        with open(self.prg, "wb") as f:
            f.write(b"new prg")
        with open(self.inf, "wb") as f:
            f.write(b"wait=5\r\nCubase=D:\\CUBLITE\\CB_LITE.PRG\r\n")
        for name, value in (("IMAGE_LOCAL", self.image), ("PRG_LOCAL", self.prg), ("INF_LOCAL", self.inf), ("MKSTUDIO", self.mk)):
            p = mock.patch.object(studio, name, value)
            p.start()
            self.addCleanup(p.stop)

    def build(self, card):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = studio.cmd_build(card)
        return code, [json.loads(x) for x in out.getvalue().splitlines()]

    def test_a_failed_readback_leaves_all_three_live_files_as_they_were(self):
        card = FakeCard(OLD, bad_readback={"/TOOLS/STUDIO.NEW"})
        code, evs = self.build(card)
        self.assertEqual(code, 3)
        self.assertEqual(card.files, OLD)
        self.assertFalse([op for op in card.log if op[0] == "put" and op[1] in OLD])

    def test_a_failed_upload_leaves_all_three_live_files_as_they_were(self):
        card = FakeCard(OLD, fail_put={"/STUDIO.NEW"})
        code, evs = self.build(card)
        self.assertEqual(code, 3)
        self.assertEqual(card.files, OLD)

    def test_a_good_build_replaces_all_three_and_leaves_no_staged_copy(self):
        card = FakeCard(OLD)
        code, evs = self.build(card)
        self.assertEqual(code, 0)
        self.assertEqual(card.files, {studio.IMAGE_REMOTE: b"new image", studio.PRG_REMOTE: b"new prg",
                                      studio.INF_REMOTE: open(self.inf, "rb").read()})
        self.assertTrue(evs[-1]["verified"])
        # every live file is changed only after all three staged copies were uploaded
        first_live = min(i for i, op in enumerate(card.log) if op[0] in ("rm", "mv"))
        self.assertEqual(sum(1 for op in card.log[:first_live] if op[0] == "put"), 3)

    def test_a_first_build_on_an_empty_card_works(self):
        card = FakeCard({})
        code, _ = self.build(card)
        self.assertEqual(code, 0)
        self.assertEqual(set(card.files), set(OLD))


class PullTest(unittest.TestCase):
    def test_the_backup_is_not_written_through_a_symbolic_link(self):
        d = tempfile.mkdtemp(prefix="studio-test-")
        self.addCleanup(shutil.rmtree, d)
        inf = os.path.join(d, "STUDIO.INF")
        outside = os.path.join(d, "outside.txt")
        with open(inf, "wb") as f:
            f.write(b"wait=1\r\nA=D:\\A.PRG\r\n")
        with open(outside, "wb") as f:
            f.write(b"not yours")
        os.symlink(outside, inf + ".bak")
        out = io.StringIO()
        with mock.patch.object(studio, "INF_LOCAL", inf), contextlib.redirect_stdout(out):
            code = studio.cmd_menu_pull(FakeCard({studio.INF_REMOTE: b"wait=2\r\nB=D:\\B.PRG\r\n"}))
        self.assertEqual(code, 4)
        self.assertEqual(open(outside, "rb").read(), b"not yours")
        self.assertEqual(open(inf, "rb").read(), b"wait=1\r\nA=D:\\A.PRG\r\n")


if __name__ == "__main__":
    unittest.main()
