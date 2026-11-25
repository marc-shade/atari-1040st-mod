"""Tests of card.py's host-side logic with a fake card (no device, no network).

Gaps / not covered: nothing here talks to a cartridge. The fake card answers the way the DevOps API document
(md-devops docs/api.md, read 2026-11-24) and the File Manager pages are described in card.py and files.py; a real
device can differ in timing and in error bodies."""
import contextlib
import io
import json
import os
import tempfile
import unittest
from unittest import mock

import card
import sidecart


def run_main(argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        rc = card.main(["card.py", *argv])
    return rc, [json.loads(x) for x in out.getvalue().splitlines() if x.startswith("{")]


def no_device(*a, **k):
    raise AssertionError("the cartridge was contacted before the gate refused")


class Recorder:
    """A Card that records rm and rmdir."""
    def __init__(self):
        self.calls = []

    def rm(self, p):
        self.calls.append(("rm", p))

    def rmdir(self, p):
        self.calls.append(("rmdir", p))


class ConfirmTest(unittest.TestCase):
    """rm and rmdir delete with no backup: the worker itself refuses them without --yes (G03)."""

    def test_rm_and_rmdir_refuse_without_yes_and_contact_nothing(self):
        for verb in ("rm", "rmdir"):
            with mock.patch.object(card, "open_card", no_device), mock.patch.object(card, "detect", no_device):
                rc, evs = run_main([verb, "/STUDIO.INF"])
            self.assertEqual(rc, 4, verb)
            self.assertIn("--yes", evs[-1]["error"])

    def test_with_yes_they_run(self):
        for verb in ("rm", "rmdir"):
            rec = Recorder()
            with mock.patch.object(card, "open_card", lambda host: rec):
                rc, evs = run_main([verb, "/STUDIO.INF", "--yes"])
            self.assertEqual(rc, 0, evs)
            self.assertEqual(rec.calls, [(verb, "/STUDIO.INF")])
            self.assertEqual(evs[-1]["remote"], "/STUDIO.INF")


class FakeCard:
    """The GEMDRIVE folder as card.Card shows it: files {path: bytes}, folders, and files that read differently
    from their second download on (replaced on the card while the backup was being taken)."""
    def __init__(self, files, dirs=(), later=None, order=None):
        self.files, self.dirs, self.later = dict(files), set(dirs), dict(later or {})
        self.gets, self.calls = {}, []
        self.order = order if order is not None else []

    def ls(self, path):
        path = card.norm(path)
        out = []
        for p, b in self.files.items():
            if (p.rsplit("/", 1)[0] or "/") == path:
                out.append({"name": p.rsplit("/", 1)[1], "size": len(b), "is_dir": False})
        for d in self.dirs:
            if (d.rsplit("/", 1)[0] or "/") == path:
                out.append({"name": d.rsplit("/", 1)[1], "size": 0, "is_dir": True})
        return out

    stat = card.Card.stat

    def get(self, p):
        n = self.gets[p] = self.gets.get(p, 0) + 1
        return self.later[p] if n > 1 and p in self.later else self.files[p]

    def rm(self, p):
        self.calls.append(("rm", p))
        self.order.append("rm")

    def rmdir(self, p):
        self.calls.append(("rmdir", p))
        self.order.append("rmdir")


TREE = {"/GAMES/A.PRG": b"OLD!", "/GAMES/B.DAT": b"bytes of B"}


class CarefulRemoveTest(unittest.TestCase):
    """card remove: every backup is a new file inside the backup folder, on the disk and read back identical, and a
    file is deleted only when the card still holds the bytes that were backed up (G04, G13)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.backup = os.path.join(self.dir, "backup")
        self.quiet = mock.patch.object(card, "emit", lambda *a, **k: None)
        self.quiet.start()

    def tearDown(self):
        self.quiet.stop()
        self.tmp.cleanup()

    def refused(self, c, code):
        with self.assertRaises(card.CardError) as cm:
            card.careful_remove(c, "/GAMES", self.backup)
        self.assertEqual(cm.exception.code, code, cm.exception.message)
        self.assertEqual(c.calls, [], "something was deleted")
        return cm.exception

    def test_the_whole_folder_goes_once_every_backup_is_on_the_disk_and_checked_again(self):
        order = []
        c = FakeCard(TREE, ["/GAMES"], order=order)
        real_fsync = os.fsync
        with mock.patch.object(sidecart.os, "fsync", lambda fd: (order.append("fsync"), real_fsync(fd))[1]):
            self.assertEqual(card.careful_remove(c, "/GAMES", self.backup), 0)
        self.assertEqual(c.calls, [("rm", "/GAMES/A.PRG"), ("rm", "/GAMES/B.DAT"), ("rmdir", "/GAMES")])
        self.assertLess(order.index("fsync"), order.index("rm"))
        self.assertEqual(c.gets, {"/GAMES/A.PRG": 2, "/GAMES/B.DAT": 2})   # read again just before its delete
        with open(os.path.join(self.backup, "GAMES", "A.PRG"), "rb") as f:
            self.assertEqual(f.read(), b"OLD!")

    def test_a_file_replaced_after_its_backup_is_not_deleted(self):
        c = FakeCard(TREE, ["/GAMES"], later={"/GAMES/A.PRG": b"NEW!"})
        e = self.refused(c, "changed")
        self.assertIn("/GAMES/A.PRG", e.message)
        with open(os.path.join(self.backup, "GAMES", "A.PRG"), "rb") as f:
            self.assertEqual(f.read(), b"OLD!")

    def test_an_existing_backup_file_is_never_overwritten(self):
        os.makedirs(os.path.join(self.backup, "GAMES"))
        keep = os.path.join(self.backup, "GAMES", "A.PRG")
        with open(keep, "wb") as f:
            f.write(b"an earlier backup")
        self.refused(FakeCard(TREE, ["/GAMES"]), "backup_failed")
        with open(keep, "rb") as f:
            self.assertEqual(f.read(), b"an earlier backup")

    def test_a_link_inside_the_backup_folder_is_not_followed(self):
        outside = os.path.join(self.dir, "outside")
        os.makedirs(outside)
        os.makedirs(self.backup)
        os.symlink(outside, os.path.join(self.backup, "GAMES"))
        self.refused(FakeCard(TREE, ["/GAMES"]), "backup_failed")
        self.assertEqual(os.listdir(outside), [])

    def test_a_link_at_the_backup_name_is_not_followed(self):
        outside = os.path.join(self.dir, "outside")
        os.makedirs(outside)
        os.makedirs(os.path.join(self.backup, "GAMES"))
        os.symlink(os.path.join(outside, "stolen"), os.path.join(self.backup, "GAMES", "A.PRG"))
        self.refused(FakeCard(TREE, ["/GAMES"]), "backup_failed")
        self.assertEqual(os.listdir(outside), [])

    def test_a_backup_that_does_not_read_back_identical_stops_the_removal(self):
        real_fsync = os.fsync

        def lossy(fd):
            import stat
            if stat.S_ISREG(os.fstat(fd).st_mode):
                os.ftruncate(fd, 1)          # the disk kept less than was written
            real_fsync(fd)

        with mock.patch.object(sidecart.os, "fsync", lossy):
            self.refused(FakeCard(TREE, ["/GAMES"]), "backup_failed")


class SyncSourceTest(unittest.TestCase):
    """card sync uploads what is in the chosen host folder: a link that leads out of it is refused (G13)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.top = os.path.join(self.tmp.name, "src")
        self.out = os.path.join(self.tmp.name, "secret")
        os.makedirs(self.top)
        os.makedirs(self.out)
        with open(os.path.join(self.out, "key"), "wb") as f:
            f.write(b"not for the card")
        with open(os.path.join(self.top, "a.prg"), "wb") as f:
            f.write(b"program")

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_linked_file_from_outside_is_refused(self):
        os.symlink(os.path.join(self.out, "key"), os.path.join(self.top, "key.txt"))
        with self.assertRaises(ValueError) as cm:
            card.local_tree(self.top, "/X")
        self.assertIn("key.txt", str(cm.exception))

    def test_a_linked_folder_from_outside_is_refused(self):
        os.symlink(self.out, os.path.join(self.top, "more"))
        with self.assertRaises(ValueError):
            card.local_tree(self.top, "/X")

    def test_a_link_to_a_file_inside_the_folder_is_fine(self):
        os.symlink(os.path.join(self.top, "a.prg"), os.path.join(self.top, "b.prg"))
        self.assertEqual(sorted(card.local_tree(self.top, "/X")), ["/X/A.PRG", "/X/B.PRG"])


class WrongAppTest(unittest.TestCase):
    """Another app answering where card.py expected one exits 2, the code the mod answers with its which-app hint;
    in files mode the card folder must exist (G24)."""

    def test_answers_that_are_not_the_manage_app_exit_2(self):
        for err in (card.CardError(404, "http_404", "<html>"), card.CardError(200, "not_json", "not JSON")):
            class Other:
                def ls(self, p):
                    raise err
            with mock.patch.object(card, "open_card", lambda host: Other()):
                rc, evs = run_main(["ls", "/"])
            self.assertEqual(rc, 2, err.code)

    def test_a_foreign_404_in_devops_mode_is_not_an_empty_folder(self):
        c = card.Card("fake", "files", None)
        c.fm, c.dev = None, mock.Mock()
        c.dev.ls.side_effect = sidecart.ApiError(404, "http_404", "<html>")
        with self.assertRaises(card.CardError) as cm:
            c.ls("/FLOPPIES")
        self.assertEqual(cm.exception.code, "http_404")
        c.dev.ls.side_effect = sidecart.ApiError(404, "not_found", "no such folder")
        self.assertEqual(c.ls("/FLOPPIES"), [])

    def test_files_mode_refuses_a_card_folder_that_is_not_on_the_card(self):
        class FM:
            def __init__(self, host): pass
            def ls(self, folder): return [{"name": "apps", "size": 0, "is_dir": True}] if folder == "/" else []
            exists = card.filesmod.Files.exists     # the real lookup over the fake listing
        with mock.patch.object(card, "detect", lambda host: ("files", "1.0", {})), \
                mock.patch.object(card.filesmod, "Files", FM):
            rc, evs = run_main(["ls", "/"])
        self.assertEqual(rc, 4)
        self.assertIn("ATARI_CARD_ROOT", evs[-1]["error"])

    def test_files_mode_works_when_the_card_folder_is_there(self):
        class FM:
            def __init__(self, host): pass
            def ls(self, folder):
                return {"/": [{"name": "devops", "size": 0, "is_dir": True}],
                        card.ROOT: [{"name": "STUDIO.INF", "size": 9, "is_dir": False}]}.get(folder, [])
            exists = card.filesmod.Files.exists
        with mock.patch.object(card, "detect", lambda host: ("files", "1.0", {})), \
                mock.patch.object(card.filesmod, "Files", FM), mock.patch.object(card, "ROOT", "/devops"):
            rc, evs = run_main(["ls", "/"])
        self.assertEqual(rc, 0, evs)
        self.assertEqual(evs[-1]["entries"], [{"name": "STUDIO.INF", "size": 9, "is_dir": False}])


if __name__ == "__main__":
    unittest.main()
