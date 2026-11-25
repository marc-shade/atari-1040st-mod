"""Tests of card.py's host-side logic with a fake card (no device, no network).

Gaps / not covered: nothing here talks to a cartridge. The fake card answers the way the DevOps API document
(md-devops docs/api.md, read 2026-11-24) and the File Manager pages are described in card.py and files.py; a real
device can differ in timing and in error bodies."""
import contextlib
import io
import json
import unittest
from unittest import mock

import card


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


if __name__ == "__main__":
    unittest.main()
