"""Tests of stdisk.py's verbs that change an image: rm needs --yes, add refuses name clashes and replaces only with
--yes (keeping the old image as a .bak), and a verb that fails part way leaves the image as it was.

They run the worker's own main() on scratch images in a temporary folder, through the real mtools.

Gaps / not covered: images on a filesystem without hard links (the .bak then comes from a copy, not exercised
here); mtools versions other than the one installed on this host."""
import contextlib
import glob
import hashlib
import io
import json
import os
import shutil
import tempfile
import unittest

import stdisk


def run(*argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = stdisk.main(["stdisk.py", *argv])
    return code, [json.loads(x) for x in out.getvalue().splitlines() if x.startswith("{")]


def digest(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def names(img, folder="::/"):
    rc, out, err = stdisk.mtools(["mdir", "-b", "-i", img, folder])
    assert rc == 0, err
    return sorted(x.strip() for x in out.splitlines() if x.strip())


@unittest.skipUnless(shutil.which("mcopy"), "mtools is not installed")
class ImageChangeTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="stdisk-test-")
        self.addCleanup(shutil.rmtree, self.dir)
        self.img = os.path.join(self.dir, "DISK.ST")
        code, _ = run("new", self.img, "--kind", "360")
        self.assertEqual(code, 0)

    def host_file(self, name, data):
        path = os.path.join(self.dir, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def test_rm_refuses_without_yes_and_leaves_the_file(self):
        self.assertEqual(run("add", self.img, self.host_file("A.PRG", b"x" * 100))[0], 0)
        code, evs = run("rm", self.img, "/A.PRG")
        self.assertEqual(code, 4)
        self.assertIn("--yes", evs[-1]["error"])
        self.assertEqual(names(self.img), ["::/A.PRG"])
        code, _ = run("rm", self.img, "/A.PRG", "--yes")
        self.assertEqual(code, 0)
        self.assertEqual(names(self.img), [])

    def test_a_yes_before_the_arguments_is_a_flag_not_an_option_value(self):
        self.assertEqual(run("add", self.img, self.host_file("A.PRG", b"x"))[0], 0)
        code, _ = run("--yes", "rm", self.img, "/A.PRG")
        self.assertEqual(code, 0)
        self.assertEqual(names(self.img), [])

    def test_add_refuses_two_files_with_the_same_8_3_name(self):
        before = digest(self.img)
        a = self.host_file("one/readme.txt", b"first")
        b = self.host_file("two/README.TXT", b"second")
        code, evs = run("add", self.img, a, b)
        self.assertEqual(code, 4)
        self.assertIn("README.TXT", evs[-1]["error"])
        self.assertEqual(digest(self.img), before)

    def test_add_over_an_existing_name_needs_yes_and_keeps_a_backup(self):
        self.assertEqual(run("add", self.img, self.host_file("A.PRG", b"old" * 10))[0], 0)
        before_bytes = open(self.img, "rb").read()
        new = self.host_file("new/a.prg", b"new" * 20)
        code, evs = run("add", self.img, new)
        self.assertEqual(code, 4)
        self.assertIn("--yes", evs[-1]["error"])
        self.assertEqual(open(self.img, "rb").read(), before_bytes)
        self.assertEqual(glob.glob(self.img + ".*.bak"), [])

        code, evs = run("add", self.img, new, "--yes")
        self.assertEqual(code, 0)
        backups = glob.glob(self.img + ".*.bak")
        self.assertEqual(len(backups), 1)
        self.assertEqual(open(backups[0], "rb").read(), before_bytes)
        self.assertEqual(evs[-1].get("backup"), backups[0])
        rc, out, err = stdisk.mtools(["mtype", "-i", self.img, "::/A.PRG"])
        self.assertEqual(out, "new" * 20)

    def test_add_into_a_folder_with_a_folder_of_that_name_is_refused_even_with_yes(self):
        self.assertEqual(run("mkdir", self.img, "/A.PRG")[0], 0)
        before = digest(self.img)
        code, _ = run("add", self.img, self.host_file("A.PRG", b"x"), "--yes")
        self.assertEqual(code, 4)
        self.assertEqual(digest(self.img), before)

    def test_an_add_that_fails_part_way_leaves_the_image_unchanged(self):
        before = digest(self.img)
        small = self.host_file("SMALL.TXT", b"fits")
        huge = self.host_file("HUGE.BIN", os.urandom(400 * 1024))   # more than a 360 KB disk holds
        code, evs = run("add", self.img, small, huge)
        self.assertEqual(code, 5)
        self.assertEqual(digest(self.img), before)
        self.assertEqual(sorted(os.listdir(self.dir)), sorted(["DISK.ST", "SMALL.TXT", "HUGE.BIN"]))


if __name__ == "__main__":
    unittest.main()
