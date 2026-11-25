"""Tests of floppylab.py's file and safety handling with the drive faked (gap audit 2026-11-24: G05, G23).

Gaps / not covered: no USB floppy drive, block device, sudo or SG_IO call is reached; the SCSI reads and writes, the
media report and sysfs are stand-ins. Dropping to the sudo user is shown through recorded calls, not by running as
root."""
import json
import os

import pytest

import floppylab

GEO = {"cylinders": 2, "heads": 2, "spt": 9, "bps": 512}
BLOCKS = 2 * 2 * 9


def events(capsys):
    return [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]


@pytest.fixture
def drive(monkeypatch):
    """A drive with a 36-sector disk whose every sector reads; records how often it was opened."""
    seen = {"opened": 0}

    def open_device(dev):
        seen["opened"] += 1
        return os.open(os.devnull, os.O_RDONLY), None

    monkeypatch.setattr(floppylab, "resolve_device", lambda arg: ("/dev/fake", {"name": "fake"}))
    monkeypatch.setattr(floppylab, "open_device", open_device)
    monkeypatch.setattr(floppylab, "media_report", lambda fd: {"media": "formatted", "label": "test", "geometry": GEO,
                                                               "blocks": BLOCKS, "block_len": 512})
    monkeypatch.setattr(floppylab, "scsi_read", lambda fd, lba, count, bps=512: (bytes((lba + i) % 251 for i in range(count * bps)), "", 0.0))
    monkeypatch.setattr(floppylab, "fat_listing", lambda path: [])
    return seen


# ---------------------------------------------------------------- G05: where an image is written

def test_image_writes_a_new_file(tmp_path, drive, capsys):
    out = tmp_path / "new" / "disk.img"
    assert floppylab.cmd_image(str(out), None) == 0
    assert out.stat().st_size == BLOCKS * 512
    assert events(capsys)[-1]["verdict"] == "complete"


def test_image_never_replaces_an_existing_file_and_reads_nothing(tmp_path, drive, capsys):
    out = tmp_path / "keep.img"
    out.write_bytes(b"precious")
    assert floppylab.cmd_image(str(out), None) != 0
    assert out.read_bytes() == b"precious"
    assert drive["opened"] == 0
    assert "already exists" in events(capsys)[-1]["reason"]


def test_image_does_not_follow_a_link_to_another_file(tmp_path, drive, capsys):
    target = tmp_path / "shadow"
    target.write_bytes(b"root only")
    link = tmp_path / "out.img"
    link.symlink_to(target)
    assert floppylab.cmd_image(str(link), None) != 0
    assert target.read_bytes() == b"root only"
    assert drive["opened"] == 0


def test_image_does_not_create_the_target_of_a_dangling_link(tmp_path, drive, capsys):
    target = tmp_path / "created-through-link"
    link = tmp_path / "out.img"
    link.symlink_to(target)
    assert floppylab.cmd_image(str(link), None) != 0
    assert not target.exists()


def test_an_image_that_fails_leaves_no_file_of_its_own_behind(tmp_path, drive, monkeypatch, capsys):
    monkeypatch.setattr(floppylab, "media_report", lambda fd: {"media": "none", "label": "no disk"})
    out = tmp_path / "disk.img"
    assert floppylab.cmd_image(str(out), None) == 4
    assert not out.exists()


def test_under_sudo_the_image_is_created_with_the_invoking_users_rights(tmp_path, drive, monkeypatch, capsys):
    calls = []
    real_open = os.open
    out = tmp_path / "disk.img"

    def opener(path, flags, mode=0o777, *a, **k):
        if str(path) == str(out):
            calls.append(("open", euid[0]))
        return real_open(path, flags, mode, *a, **k)

    euid = [0]

    def seteuid(u):
        calls.append(("seteuid", u))
        euid[0] = u

    monkeypatch.setenv("SUDO_UID", "1234")
    monkeypatch.setenv("SUDO_GID", "1234")
    monkeypatch.setattr(floppylab.os, "geteuid", lambda: euid[0])
    monkeypatch.setattr(floppylab.os, "seteuid", seteuid)
    monkeypatch.setattr(floppylab.os, "setegid", lambda g: calls.append(("setegid", g)))
    monkeypatch.setattr(floppylab.os, "setgroups", lambda gs: calls.append(("setgroups", list(gs))))
    monkeypatch.setattr(floppylab.os, "getgroups", lambda: [0])
    monkeypatch.setattr(floppylab, "invoker_groups", lambda uid, gid: [gid])
    monkeypatch.setattr(floppylab.os, "open", opener)
    assert floppylab.cmd_image(str(out), None) == 0
    assert ("open", 1234) in calls
    assert calls.index(("seteuid", 1234)) < calls.index(("open", 1234)) < calls.index(("seteuid", 0))
    assert euid[0] == 0


# ---------------------------------------------------------------- G23: write safeguards

@pytest.fixture
def sysfs(tmp_path, monkeypatch):
    """A /sys/block holding one small removable USB floppy, sdz, and an empty /proc/mounts."""
    block = tmp_path / "sys" / "sdz"
    block.mkdir(parents=True)
    (block / "size").write_text("2880\n")
    (block / "removable").write_text("1\n")
    mounts = tmp_path / "mounts"
    mounts.write_text("")
    monkeypatch.setattr(floppylab, "SYS_BLOCK", str(tmp_path / "sys"))
    monkeypatch.setattr(floppylab, "PROC_MOUNTS", str(mounts))
    monkeypatch.setattr(floppylab, "usb_ids_for", lambda name: {"vendor": "0644", "scsi_vendor": "TEAC", "scsi_model": "USB UF000x",
                                                                "interface_subclass": "04"})
    return mounts


def test_the_floppy_check_passes_an_unmounted_floppy(sysfs):
    info, why = floppylab.writable_floppy("/dev/sdz")
    assert why is None and info["sectors"] == 2880


def test_a_mounted_floppy_is_refused(sysfs):
    sysfs.write_text("/dev/sdz /mnt vfat rw 0 0\n")
    info, why = floppylab.writable_floppy("/dev/sdz")
    assert info is None and "mounted" in why


def test_an_unreadable_mount_table_refuses_the_write(sysfs):
    sysfs.unlink()
    info, why = floppylab.writable_floppy("/dev/sdz")
    assert info is None and "mount" in why


def test_a_cache_flush_that_fails_is_reported_not_swallowed(tmp_path, monkeypatch, capsys):
    image = tmp_path / "in.st"
    image.write_bytes(bytes(BLOCKS * 512))
    dev = tmp_path / "dev"
    dev.write_bytes(bytes(BLOCKS * 512))

    class Fcntl:
        @staticmethod
        def ioctl(fd, req, *a):
            raise OSError(25, "Inappropriate ioctl for device")

    monkeypatch.setattr(floppylab, "resolve_device", lambda arg: (str(dev), {}))
    monkeypatch.setattr(floppylab, "writable_floppy", lambda d: ({"name": "sdz", "sectors": BLOCKS}, None))
    monkeypatch.setattr(floppylab, "disk_layout", lambda fd, info: (BLOCKS, 512, 2, 2, 9, {"media": "formatted", "write_protect": False}))
    monkeypatch.setattr(floppylab, "scsi_write", lambda fd, lba, data, bps=512: (True, "", 0.0))
    monkeypatch.setattr(floppylab, "scsi_read", lambda fd, lba, count, bps=512: (bytes(count * bps), "", 0.0))
    monkeypatch.setattr(floppylab, "fcntl", Fcntl)
    assert floppylab.cmd_write(str(image), str(dev), True) == 0
    evs = events(capsys)
    done = evs[-1]
    assert done["ev"] == "write_done" and "Inappropriate ioctl" in done["cache_flush_error"]
    assert any(e["ev"] == "log" and "cache" in e["text"] for e in evs)


def test_probe_says_whether_the_drive_opens_read_write(tmp_path, monkeypatch, capsys):
    dev = tmp_path / "dev"
    dev.write_bytes(b"")
    monkeypatch.setattr(floppylab, "resolve_device", lambda arg: (str(dev), {}))
    monkeypatch.setattr(floppylab, "open_device", lambda d: (os.open(os.devnull, os.O_RDONLY), None))
    monkeypatch.setattr(floppylab, "media_report", lambda fd: {"media": "none", "label": "no disk"})
    dev.chmod(0o400)
    assert floppylab.cmd_probe(None) == 0
    assert events(capsys)[-1]["rw_access"] is False
    dev.chmod(0o600)
    assert floppylab.cmd_probe(None) == 0
    assert events(capsys)[-1]["rw_access"] is True
