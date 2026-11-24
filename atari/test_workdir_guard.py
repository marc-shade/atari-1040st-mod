"""test_stprobe_hatari.sh deletes its WORKDIR before each run: it must only ever delete a folder it made.

Runs the script with no hatari, ROMs or build in reach (ATARI_HOME and PATH point at empty places), so a guard
that comes after the delete shows up as a lost file. Gaps / not covered: the full Hatari run is not started here.
"""
import os
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "test_stprobe_hatari.sh")
MARKER = ".stprobe-test-work"


def run(workdir, home):
    env = {"PATH": "/usr/bin:/bin", "HOME": home, "ATARI_HOME": home, "TOS104": "/nonexistent", "TOS100": "/nonexistent"}
    return subprocess.run(["bash", SCRIPT, workdir], env=env, capture_output=True, text=True, timeout=120)


class WorkdirGuardTest(unittest.TestCase):
    def test_a_folder_it_did_not_make_is_left_alone(self):
        with tempfile.TemporaryDirectory() as d:
            work = os.path.join(d, "results")
            os.makedirs(work)
            keep = os.path.join(work, "keep.txt")
            with open(keep, "w") as f:
                f.write("mine")
            r = run(work, d)
            self.assertNotEqual(r.returncode, 0)
            self.assertTrue(os.path.exists(keep), r.stdout + r.stderr)
            self.assertIn(MARKER, r.stdout + r.stderr)

    def test_a_new_folder_and_its_own_earlier_folder_are_used(self):
        with tempfile.TemporaryDirectory() as d:
            fresh = os.path.join(d, "fresh")
            run(fresh, d)
            self.assertTrue(os.path.exists(os.path.join(fresh, MARKER)))
            stale = os.path.join(fresh, "old-run.log")
            open(stale, "w").close()
            run(fresh, d)
            self.assertFalse(os.path.exists(stale))      # its own folder is cleared for the new run
            self.assertTrue(os.path.exists(os.path.join(fresh, MARKER)))


if __name__ == "__main__":
    unittest.main()
