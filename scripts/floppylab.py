#!/usr/bin/env python3
"""floppylab: the USB floppy drive worker of the Atari 1040ST Claude Code mod.

Talks to a USB floppy drive (UFI class, e.g. TEAC FD-05PUB "USB UF000x") with raw SCSI
commands over SG_IO, so the mod sees exactly what the drive reports and reads do not pay
the kernel's five retries per failed sector. Every subcommand prints JSON Lines on stdout,
one event per line, so the mod can stream them into its pane.

    floppylab.py probe [DEV]              drive identity + what the drive says about the media
    floppylab.py image OUT.img [DEV] [--track-tries N] [--sector-tries N]
                                          image the disk track by track, retry failed sectors,
                                          sniff the filesystem, stream progress
    floppylab.py watch SECONDS [DEV]      poll the media report, emit each change (sensor test)
    floppylab.py fs IMG                   FAT sniff + directory listing of an image (mtools)
    floppylab.py verify IMG [DEV]         read the disk and compare it with IMG track by track (read-only)
    floppylab.py write IMG [DEV] --yes [--no-verify]
                                          write IMG (raw .ST/.img, or .MSA) to the disk in the drive and
                                          read every track back. EVERYTHING on that disk is replaced.

Needs access to the block device (root or the disk group). probe, image, watch, fs and verify
never write. `write` is the one verb that does, and it refuses unless all of this holds: --yes
is given; the device is a whole sd* disk that sysfs shows behind a USB interface of the floppy
(UFI) class or with a floppy model name; the kernel reports it no bigger than 5,760 sectors
(2.88 MB, so never a hard disk or a stick); nothing has it mounted or open (O_EXCL); the drive
reports formatted media that is not write protected; and the image is exactly as big as the
medium. The image is written as it is: no formatting step.

Run under sudo (the mod's sudo and ssh-loopback runners), only the block device is opened as root:
the image file `image` writes is created with the rights of the user sudo names (SUDO_UID), as a new
file only (an existing file or a link in its place is refused, never truncated or followed), and
mdir lists it as that user. `probe` reports `rw_access`: whether this process may open the device
read-write, so the mod can pick a runner for `write` that can.

Gaps / not covered: only MFM formats the drive's own controller decodes are readable (a USB
floppy cannot read Amiga, Mac GCR or other non-PC low-level formats; a Roland D-20 disk is
reported by owners as non-standard and may come back as "unknown format" on every sector).
Geometry is taken from the drive's current-capacity descriptor; a disk the drive mis-senses
(stuck HD/DD sensor) is imaged with the wrong geometry and fails on every track, which the
events show as such. Tested on Linux only (SG_IO ioctl).
The drop to the sudo user is tested with recorded calls only, not by running as root.
`write` cannot format: the disk must already carry the format the image needs (a 720 KB image
needs a disk the drive reports as 1,440 sectors; on this TEAC, whose density sensor is stuck on
HD, DD disks are not recognised, so 720 KB Atari disks are written with the ST's own drive
instead: sidecart.py write). The write path was tested against a scsi_debug disk, not on a real
floppy (the only disk at hand is not ours to overwrite).
"""
import contextlib
import ctypes
import fcntl
import json
import os
import pwd
import re
import struct
import subprocess
import sys
import time

SG_IO = 0x2285
SG_DXFER_FROM_DEV = -3
SG_DXFER_TO_DEV = -2
BLKFLSBUF = 0x1261
MAX_FLOPPY_SECTORS = 5760   # 2.88 MB: nothing bigger is ever written
SYS_BLOCK = "/sys/block"
PROC_MOUNTS = "/proc/mounts"
HDR_FMT = "@iiBBHIPPPIIiPBBBBHHiII0P"
SEC = 512

GEOMETRY = {
    # blocks reported -> (cylinders, heads, sectors/track, bytes/sector, label)
    2880: (80, 2, 18, 512, "2HD 1440 KiB"),
    1440: (80, 2, 9, 512, "2DD 720 KiB"),
    2400: (80, 2, 15, 512, "2HD 1200 KiB"),
    1232: (77, 2, 8, 1024, "2HD 1232 KiB (1024 B sectors)"),
    5760: (80, 2, 36, 512, "2ED 2880 KiB"),
}
DESCRIPTOR_TYPE = {1: "unformatted", 2: "formatted", 3: "no media"}


def emit(ev, **fields):
    fields["ev"] = ev
    fields["t"] = round(time.time(), 3)
    sys.stdout.write(json.dumps(fields) + "\n")
    sys.stdout.flush()


# ---------------------------------------------------------------- SCSI plumbing

def sg_io(fd, cdb, length, timeout_ms=30000):
    """Issue one CDB expecting `length` bytes back. Returns (data|None, status, sense_hex, seconds)."""
    data = ctypes.create_string_buffer(max(length, 1))
    sense = ctypes.create_string_buffer(32)
    cdbbuf = ctypes.create_string_buffer(bytes(cdb), len(cdb))
    hdr = bytearray(struct.pack(
        HDR_FMT, ord("S"), SG_DXFER_FROM_DEV, len(cdb), 32, 0, length,
        ctypes.addressof(data), ctypes.addressof(cdbbuf), ctypes.addressof(sense),
        timeout_ms, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0))
    t0 = time.time()
    fcntl.ioctl(fd, SG_IO, hdr)
    dt = time.time() - t0
    f = struct.unpack(HDR_FMT, bytes(hdr))
    status, sb_len, host, drv, resid = f[13], f[16], f[17], f[18], f[19]
    ok = status == 0 and host == 0 and (drv & 0x0F) == 0
    sense_hex = sense.raw[:sb_len].hex(" ")
    return (data.raw[:length - resid] if ok else None), status, sense_hex, dt


def sg_io_out(fd, cdb, payload, timeout_ms=30000):
    """Issue one CDB that sends `payload` to the device. Returns (ok, status, sense_hex, seconds)."""
    data = ctypes.create_string_buffer(bytes(payload), len(payload))
    sense = ctypes.create_string_buffer(32)
    cdbbuf = ctypes.create_string_buffer(bytes(cdb), len(cdb))
    hdr = bytearray(struct.pack(
        HDR_FMT, ord("S"), SG_DXFER_TO_DEV, len(cdb), 32, 0, len(payload),
        ctypes.addressof(data), ctypes.addressof(cdbbuf), ctypes.addressof(sense),
        timeout_ms, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0))
    t0 = time.time()
    fcntl.ioctl(fd, SG_IO, hdr)
    dt = time.time() - t0
    f = struct.unpack(HDR_FMT, bytes(hdr))
    status, sb_len, host, drv, resid = f[13], f[16], f[17], f[18], f[19]
    ok = status == 0 and host == 0 and (drv & 0x0F) == 0 and resid == 0
    return ok, status, sense.raw[:sb_len].hex(" "), dt


def sense_text(sense_hex):
    """Decode fixed-format sense into a short human label."""
    b = bytes.fromhex(sense_hex.replace(" ", "")) if sense_hex else b""
    if len(b) < 14:
        return ""
    key, asc, ascq = b[2] & 0x0F, b[12], b[13]
    known = {
        (0x03, 0x30, 0x02): "unknown format",
        (0x03, 0x30, 0x01): "unknown format",
        (0x03, 0x11, 0x00): "unrecovered read error",
        (0x03, 0x10, 0x00): "ID CRC error",
        (0x03, 0x12, 0x00): "address mark not found",
        (0x03, 0x13, 0x00): "data mark not found",
        (0x02, 0x3A, 0x00): "no media",
        (0x07, 0x3A, 0x00): "no media",
        (0x06, 0x28, 0x00): "media changed",
        (0x02, 0x04, 0x01): "becoming ready",
        (0x07, 0x27, 0x00): "write protected",
        (0x03, 0x03, 0x00): "write fault",
        (0x03, 0x0C, 0x00): "write error",
        (0x05, 0x21, 0x00): "block out of range",
    }
    return known.get((key, asc, ascq), f"sense {key:x}/{asc:02x}/{ascq:02x}")


def read_format_capacities(fd):
    data, status, sense, _ = sg_io(fd, [0x23, 0, 0, 0, 0, 0, 0, 0, 0x40, 0, 0, 0], 64)
    if data is None or len(data) < 4:
        return {"ok": False, "sense": sense_text(sense), "sense_hex": sense}
    n = data[3]
    descs = []
    off = 4
    while off + 8 <= 4 + n and off + 8 <= len(data):
        blocks = int.from_bytes(data[off:off + 4], "big")
        code = data[off + 4] & 0x03
        blen = int.from_bytes(data[off + 5:off + 8], "big")
        descs.append({"blocks": blocks, "block_len": blen, "kib": blocks * blen // 1024,
                      "code": code, "code_text": DESCRIPTOR_TYPE.get(code, f"code {code}")})
        off += 8
    cur = descs[0] if descs else None
    return {"ok": True, "current": cur, "formattable": descs[1:], "raw": data[:4 + n].hex(" ")}


def mode_sense_header(fd):
    data, status, sense, _ = sg_io(fd, [0x5A, 0, 0x3F, 0, 0, 0, 0, 0, 0x48, 0, 0, 0], 72)
    if data is None or len(data) < 4:
        return {"ok": False}
    return {"ok": True, "medium_type": data[2], "write_protect": bool(data[3] & 0x80)}


def scsi_read(fd, lba, count, bps=SEC):
    data, status, sense, dt = sg_io(fd, [0x28, 0, (lba >> 24) & 255, (lba >> 16) & 255, (lba >> 8) & 255,
                                         lba & 255, 0, (count >> 8) & 255, count & 255, 0, 0, 0], count * bps)
    if data is not None and len(data) != count * bps:
        data = None
    return data, sense_text(sense), dt


def scsi_write(fd, lba, data, bps=SEC):
    count = len(data) // bps
    ok, status, sense, dt = sg_io_out(fd, [0x2A, 0, (lba >> 24) & 255, (lba >> 16) & 255, (lba >> 8) & 255,
                                           lba & 255, 0, (count >> 8) & 255, count & 255, 0, 0, 0], data)
    return ok, (sense_text(sense) or (f"status {status}" if not ok else "")), dt


def read_capacity(fd):
    """READ CAPACITY(10): (blocks, block length) or None. The fallback for a device without READ FORMAT CAPACITIES."""
    data, _, _, _ = sg_io(fd, [0x25, 0, 0, 0, 0, 0, 0, 0, 0, 0], 8)
    if data is None or len(data) < 8:
        return None
    return int.from_bytes(data[0:4], "big") + 1, int.from_bytes(data[4:8], "big")


# ---------------------------------------------------------------- device discovery

def detect_device():
    """First removable USB disk that looks like a floppy drive. Returns (dev, info) or (None, reason)."""
    try:
        out = subprocess.run(["lsblk", "-J", "-d", "-o", "NAME,MODEL,VENDOR,TRAN,RM,SIZE,RO,TYPE"],
                             capture_output=True, text=True, timeout=10).stdout
        rows = json.loads(out).get("blockdevices", [])
    except Exception as exc:  # lsblk missing or odd output
        return None, f"lsblk failed: {exc}"
    for r in rows:
        name = r.get("name", "")
        model = (r.get("model") or "").strip()
        vendor = (r.get("vendor") or "").strip()
        tran = r.get("tran")
        usb_ids = usb_ids_for(name)
        looks_floppy = bool(re.search(r"TEAC|UF000|FLOPPY|FDD|Y-E DATA|YEDATA|MITSUMI|SMSC|NEC", f"{model} {vendor}", re.I))
        if tran == "usb" and (looks_floppy or usb_ids.get("vendor") == "0644" or usb_ids.get("interface_subclass") == "04"):
            return f"/dev/{name}", {"name": name, "model": model, "vendor": vendor, "size": r.get("size"),
                                    "ro": r.get("ro"), **usb_ids}
    return None, "no USB floppy drive enumerated (lsblk shows no removable USB disk with a floppy-like model or UFI subclass)"


def usb_ids_for(name):
    """Walk /sys from the block device up to its USB interface for ids and SCSI model."""
    info = {}
    try:
        dev = os.path.realpath(f"/sys/block/{name}/device")
        for key, f in (("scsi_vendor", "vendor"), ("scsi_model", "model"), ("scsi_rev", "rev")):
            p = os.path.join(dev, f)
            if os.path.exists(p):
                info[key] = open(p).read().strip()
        p = dev
        for _ in range(8):
            p = os.path.dirname(p)
            if os.path.exists(os.path.join(p, "bInterfaceSubClass")):
                info["interface_subclass"] = open(os.path.join(p, "bInterfaceSubClass")).read().strip()
                info["interface_protocol"] = open(os.path.join(p, "bInterfaceProtocol")).read().strip()
            if os.path.exists(os.path.join(p, "idVendor")):
                info["vendor"] = open(os.path.join(p, "idVendor")).read().strip()
                info["product"] = open(os.path.join(p, "idProduct")).read().strip()
                for key, f in (("usb_manufacturer", "manufacturer"), ("usb_product", "product"), ("usb_speed", "speed")):
                    fp = os.path.join(p, f)
                    if os.path.exists(fp):
                        info[key] = open(fp).read().strip()
                info["usb_path"] = os.path.basename(p)
                break
    except OSError:
        pass
    return info


def open_device(dev):
    try:
        return os.open(dev, os.O_RDONLY | os.O_NONBLOCK), None
    except PermissionError:
        return None, "permission denied opening the device (needs root or the disk group)"
    except FileNotFoundError:
        return None, "device node not found (the drive is not enumerated, or this process cannot see /dev)"
    except OSError as exc:
        return None, f"cannot open device: {exc}"


def resolve_device(arg):
    if arg:
        return arg, {"name": os.path.basename(arg)}
    return detect_device()


# ---------------------------------------------------------------- files on this host under sudo

def invoker():
    """(uid, gid) of the user who started this run through sudo, while this process is root because of it; else None."""
    if os.geteuid() != 0:
        return None
    try:
        uid, gid = int(os.environ["SUDO_UID"]), int(os.environ["SUDO_GID"])
    except (KeyError, ValueError):
        return None
    return None if uid == 0 else (uid, gid)


def invoker_groups(uid, gid):
    try:
        return os.getgrouplist(pwd.getpwuid(uid).pw_name, gid)
    except KeyError:
        return [gid]


@contextlib.contextmanager
def as_invoker():
    """Inside: the effective user and groups are the sudo user's, so host files get exactly that user's rights."""
    who = invoker()
    if who is None:
        yield None
        return
    uid, gid = who
    saved = os.getgroups()
    os.setgroups(invoker_groups(uid, gid))
    os.setegid(gid)
    os.seteuid(uid)
    try:
        yield who
    finally:
        os.seteuid(0)
        os.setegid(0)
        os.setgroups(saved)


def create_output(path):
    """(fd, None) for a NEW file at `path`, created with the invoking user's rights; (None, reason) otherwise.
    An existing file, or a link (dangling or not) in its place, is refused: nothing is truncated or followed."""
    with as_invoker():
        try:
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o644)
        except FileExistsError:
            return None, f"{path} already exists (a file or a link); image only writes a new file: name another"
        except OSError as exc:
            return None, f"cannot create {path}: {exc}"
    return fd, None


def discard_output(fd, path):
    """Remove the file create_output made, if `path` still names that very file, and close it."""
    try:
        st, now = os.fstat(fd), os.lstat(path)
        if (st.st_dev, st.st_ino) == (now.st_dev, now.st_ino):
            with as_invoker():
                os.unlink(path)
    except OSError:
        pass   # already gone or replaced: what is there now is not ours to remove
    finally:
        os.close(fd)


# ---------------------------------------------------------------- subcommands

def media_report(fd):
    caps = read_format_capacities(fd)
    hdr = mode_sense_header(fd)
    report = {"caps": caps, "write_protect": hdr.get("write_protect") if hdr.get("ok") else None,
              "medium_type_code": hdr.get("medium_type") if hdr.get("ok") else None}
    cur = caps.get("current") if caps.get("ok") else None
    if cur and cur["code"] == 3:
        report["media"] = "none"
        report["label"] = "no disk"
    elif cur:
        geo = GEOMETRY.get(cur["blocks"])
        report["media"] = "formatted" if cur["code"] == 2 else DESCRIPTOR_TYPE.get(cur["code"], "unknown")
        report["blocks"] = cur["blocks"]
        report["block_len"] = cur["block_len"]
        report["label"] = geo[4] if geo else f"{cur['kib']} KiB ({cur['blocks']} x {cur['block_len']} B)"
        report["density"] = "HD" if cur["blocks"] >= 2400 else "DD"
        if geo:
            report["geometry"] = {"cylinders": geo[0], "heads": geo[1], "spt": geo[2], "bps": geo[3]}
    else:
        report["media"] = "unknown"
        report["label"] = caps.get("sense") or "drive gave no capacity report"
    return report


def cmd_probe(dev_arg):
    dev, info = resolve_device(dev_arg)
    if dev is None:
        emit("probe", ok=False, reason=info)
        return 2
    fd, err = open_device(dev)
    if fd is None:
        emit("probe", ok=False, dev=dev, drive=info, reason=err)
        return 3
    try:
        rep = media_report(fd)
    finally:
        os.close(fd)
    try:
        kernel_blocks = int(open(f"/sys/block/{os.path.basename(dev)}/size").read())
    except OSError:
        kernel_blocks = None
    emit("probe", ok=True, dev=dev, drive=info, media=rep, kernel_blocks=kernel_blocks,
         rw_access=os.access(dev, os.R_OK | os.W_OK))
    return 0


def cmd_watch(seconds, dev_arg):
    dev, info = resolve_device(dev_arg)
    if dev is None:
        emit("watch", ok=False, reason=info)
        return 2
    end = time.time() + float(seconds)
    last = None
    emit("watch_start", dev=dev, seconds=float(seconds))
    while time.time() < end:
        fd, err = open_device(dev)
        if fd is None:
            cur = {"label": err, "media": "error"}
        else:
            try:
                cur = media_report(fd)
            finally:
                os.close(fd)
        key = (cur.get("media"), cur.get("blocks"), cur.get("write_protect"))
        if key != last:
            emit("media", dev=dev, media=cur)
            last = key
        time.sleep(1.0)
    emit("watch_end", dev=dev)
    return 0


def sniff_image(img: bytearray, bps: int):
    """Identify the content of a raw image: FAT12 (PC or Atari ST), blank fill, or unknown."""
    boot = bytes(img[:bps])
    if not boot.strip(b"\x00"):
        return {"kind": "unread", "detail": "boot sector was not read"}
    distinct = set(bytes(img))
    if len(distinct) <= 1:
        return {"kind": "blank", "detail": f"whole image is fill byte 0x{list(distinct)[0]:02x}"}
    bps_bpb = int.from_bytes(boot[11:13], "little")
    spc = boot[13]
    reserved = int.from_bytes(boot[14:16], "little")
    nfats = boot[16]
    rootents = int.from_bytes(boot[17:19], "little")
    total = int.from_bytes(boot[19:21], "little")
    media = boot[21]
    spf = int.from_bytes(boot[22:24], "little")
    spt = int.from_bytes(boot[24:26], "little")
    heads = int.from_bytes(boot[26:28], "little")
    bpb_ok = bps_bpb in (512, 1024) and spc in (1, 2, 4) and 1 <= nfats <= 2 and spt in (8, 9, 10, 11, 15, 18, 36) and heads in (1, 2) and total > 0
    if bpb_ok:
        oem = boot[3:11].decode("ascii", "replace")
        atari_checksum = sum(int.from_bytes(boot[i:i + 2], "big") for i in range(0, 512, 2)) & 0xFFFF
        is_x86_jump = boot[0] in (0xEB, 0xE9)
        atari_serial = boot[8:11].hex()
        kind = "fat12-pc" if is_x86_jump else "fat12-atari"
        detail = f"OEM '{oem}' {total} sectors, {spt} spt, {heads} heads, {spc} spc, {nfats} FAT(s) of {spf} sectors, root {rootents} entries, media 0x{media:02x}"
        if not is_x86_jump:
            detail += f"; no x86 jump (Atari-style boot sector, serial {atari_serial}, {'bootable' if atari_checksum == 0x1234 else 'not executable'} checksum)"
        return {"kind": kind, "detail": detail, "bpb": {"bps": bps_bpb, "spc": spc, "nfats": nfats, "root": rootents,
                                                         "total": total, "spt": spt, "heads": heads, "media": media}}
    sig = {b"DOS\x00": "amiga-ofs", b"DOS\x01": "amiga-ffs"}.get(boot[:4])
    if sig:
        return {"kind": sig, "detail": "Amiga boot block signature (a USB floppy normally cannot decode Amiga tracks; this came through anyway)"}
    if boot[:2] in (b"BD", b"LK") or bytes(img[2 * bps:2 * bps + 2]) == b"BD":
        return {"kind": "hfs", "detail": "Macintosh HFS signature"}
    return {"kind": "unknown", "detail": f"no FAT BPB, first bytes {boot[:16].hex(' ')}"}


def fat_listing(path):
    """Directory listing through mtools, when the image is FAT."""
    who = invoker()
    as_user = {"user": who[0], "group": who[1], "extra_groups": []} if who else {}
    try:
        r = subprocess.run(["mdir", "-i", path, "-/", "::/"], capture_output=True, text=True, timeout=30, **as_user)
        if r.returncode == 0:
            return r.stdout.splitlines()[:200]
        return [f"mdir: {r.stderr.strip() or r.stdout.strip()}"]
    except FileNotFoundError:
        return ["mtools (mdir) is not installed"]
    except subprocess.TimeoutExpired:
        return ["mdir timed out"]


def cmd_image(out_path, dev_arg, track_tries=2, sector_tries=1):
    out_fd, why = create_output(out_path)   # before the drive is touched: a minutes-long read for nothing otherwise
    if out_fd is None:
        emit("image_error", out=out_path, reason=why)
        return 64
    try:
        got = read_image(out_path, dev_arg, track_tries, sector_tries)
    except BaseException:
        discard_output(out_fd, out_path)
        raise
    if isinstance(got, dict):
        return finish_image(out_fd, out_path, **got)
    discard_output(out_fd, out_path)
    return got


def read_image(out_path, dev_arg, track_tries, sector_tries):
    """Read the disk: what finish_image needs when it got as far as an image (whole or partial), else the exit code."""
    dev, info = resolve_device(dev_arg)
    if dev is None:
        emit("image_error", reason=info)
        return 2
    fd, err = open_device(dev)
    if fd is None:
        emit("image_error", dev=dev, reason=err)
        return 3
    try:
        rep = media_report(fd)
        emit("media", dev=dev, drive=info, media=rep)
        if rep.get("media") == "none":
            emit("image_error", reason="no disk in the drive")
            return 4
        geo = rep.get("geometry")
        if not geo:
            emit("image_error", reason=f"unsupported geometry: {rep.get('label')}")
            return 5
        cyls, heads, spt, bps = geo["cylinders"], geo["heads"], geo["spt"], geo["bps"]
        total = cyls * heads * spt
        img = bytearray(total * bps)
        zero = bytes(bps)
        read_ok = set()
        emit("image_start", dev=dev, out=out_path, cylinders=cyls, heads=heads, spt=spt, bps=bps, total_sectors=total)
        started = time.time()
        failed_tracks = []
        # phase 1: whole tracks
        for tr in range(cyls * heads):
            cyl, head = tr // heads, tr % heads
            lba = tr * spt
            got = None
            last_err = ""
            tries_used = 0
            for attempt in range(track_tries):
                tries_used = attempt + 1
                data, err_text, _dt = scsi_read(fd, lba, spt, bps)
                if data is not None:
                    got = data
                    break
                last_err = err_text
            if got is not None:
                img[lba * bps:(lba + spt) * bps] = got
                read_ok.update(range(lba, lba + spt))
                emit("track", cyl=cyl, head=head, status="ok", ok=spt, total=spt, tries=tries_used)
            else:
                failed_tracks.append(tr)
                emit("track", cyl=cyl, head=head, status="fail", ok=0, total=spt, tries=track_tries, error=last_err)
            emit("progress", done_tracks=tr + 1, total_tracks=cyls * heads, ok_sectors=len(read_ok),
                 elapsed=round(time.time() - started, 1), phase=1)
        # phase 2: sector by sector on failed tracks (cylinder 0 first: boot, FATs, root dir)
        failed_tracks.sort(key=lambda t: (t // heads > 0, t))
        for tr in failed_tracks:
            cyl, head = tr // heads, tr % heads
            tries = max(sector_tries, 2) if cyl == 0 else sector_tries
            got = 0
            last_err = ""
            for k in range(spt):
                s = tr * spt + k
                for attempt in range(tries):
                    data, err_text, dt = scsi_read(fd, s, 1, bps)
                    if data is not None:
                        img[s * bps:(s + 1) * bps] = data
                        read_ok.add(s)
                        got += 1
                        break
                    last_err = err_text
            status = "ok" if got == spt else ("partial" if got else "fail")
            emit("track", cyl=cyl, head=head, status=status, ok=got, total=spt, tries=tries, error=last_err, phase=2)
            emit("progress", done_tracks=cyls * heads, total_tracks=cyls * heads, ok_sectors=len(read_ok),
                 elapsed=round(time.time() - started, 1), phase=2, retry_tracks_left=len(failed_tracks) - failed_tracks.index(tr) - 1)
    finally:
        os.close(fd)
    return {"img": img, "read_ok": read_ok, "total": total, "bps": bps, "started": started}


def finish_image(out_fd, out_path, img, read_ok, total, bps, started):
    try:
        view = memoryview(img)
        while view:
            view = view[os.write(out_fd, view):]
        os.fsync(out_fd)
    except OSError as exc:
        discard_output(out_fd, out_path)
        emit("image_error", out=out_path, reason=f"cannot write {out_path}: {exc}")
        return 3
    os.close(out_fd)
    sniff = sniff_image(img, bps)
    listing = fat_listing(out_path) if sniff["kind"].startswith("fat12") else []
    unread = total - len(read_ok)
    emit("image_done", out=out_path, bytes=len(img), total_sectors=total, ok_sectors=len(read_ok), unread_sectors=unread,
         elapsed=round(time.time() - started, 1), sniff=sniff, listing=listing,
         verdict=("complete" if unread == 0 else "partial"))
    return 0 if unread == 0 else 1


def writable_floppy(dev):
    """(info, None) when `dev` is a USB floppy drive this tool may write to, else (None, reason).
    Everything here is read from sysfs and /proc: the device is not opened."""
    real = os.path.realpath(dev)
    name = os.path.basename(real)
    if not re.fullmatch(r"sd[a-z]+", name) or not os.path.exists(f"{SYS_BLOCK}/{name}"):
        return None, f"{dev} is not a whole sd* disk"
    try:
        size = int(open(f"{SYS_BLOCK}/{name}/size").read())
        removable = open(f"{SYS_BLOCK}/{name}/removable").read().strip() == "1"
    except (OSError, ValueError) as exc:
        return None, f"cannot read {SYS_BLOCK}/{name}: {exc}"
    if size > MAX_FLOPPY_SECTORS:
        return None, f"{dev} has {size} sectors: bigger than any floppy ({MAX_FLOPPY_SECTORS}), so it is not written"
    ids = usb_ids_for(name)
    model = f"{ids.get('scsi_vendor', '')} {ids.get('scsi_model', '')}"
    test_disk = os.environ.get("FLOPPYLAB_ALLOW_SCSI_DEBUG") == "1" and ids.get("scsi_model", "").startswith("scsi_debug")
    is_usb = bool(ids.get("vendor"))
    floppy_like = ids.get("interface_subclass") == "04" or bool(re.search(r"TEAC|UF000|FLOPPY|FDD|Y-E DATA|YEDATA|MITSUMI", model, re.I))
    if not test_disk and not (is_usb and floppy_like and removable):
        return None, (f"{dev} ({model.strip() or 'unknown model'}) is not a removable USB floppy drive "
                      f"(usb: {is_usb}, floppy class or model: {floppy_like}, removable: {removable})")
    try:
        with open(PROC_MOUNTS) as f:
            sources = [line.split()[0] for line in f if line.strip()]
    except OSError as exc:
        # unread is not unmounted: without the mount table nothing proves the disk is free
        return None, f"cannot read the mount table {PROC_MOUNTS} ({exc}), so {dev} is not written"
    for src in sources:
        if src in (real, dev) or src.startswith(real) or os.path.realpath(src).startswith(real):
            return None, f"{dev} is mounted; unmount it first"
    return {"name": name, "sectors": size, "test_disk": test_disk, **ids}, None


def load_image(path):
    """Raw sector data of a .ST/.img file, or of an .MSA after decoding."""
    if path.lower().endswith(".msa"):
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from stdisk import load_raw  # noqa: E402  (same scripts folder)
        return load_raw(path)[0]
    with open(path, "rb") as f:
        return f.read()


def disk_layout(fd, info):
    """(blocks, bps, cylinders, heads, spt, report) of the medium, or raises ValueError with the reason."""
    rep = media_report(fd)
    if rep.get("media") == "none":
        raise ValueError("no disk in the drive")
    blocks, bps = rep.get("blocks"), rep.get("block_len")
    if not blocks and info.get("test_disk"):
        cap = read_capacity(fd)
        if cap:
            blocks, bps = cap
            rep.update(media="formatted", blocks=blocks, block_len=bps, label=f"{blocks * bps // 1024} KiB test disk")
    if not blocks or rep.get("media") != "formatted":
        raise ValueError(f"the drive does not report formatted media ({rep.get('label')})")
    geo = GEOMETRY.get(blocks)
    cyls, heads, spt = (geo[0], geo[1], geo[2]) if geo else ((blocks + 35) // 36, 2, 18)
    return blocks, bps, cyls, heads, spt, rep


def cmd_verify(image, dev_arg):
    """Read the disk and compare it with the image, track by track. Never writes."""
    def refuse(code, reason):
        emit("verify_error", reason=reason, error=reason)
        return code
    try:
        data = load_image(image)
    except (OSError, ValueError) as exc:
        return refuse(64, f"{image}: {exc}")
    dev, info = resolve_device(dev_arg)
    if dev is None:
        return refuse(2, info)
    fd, err = open_device(dev)
    if fd is None:
        return refuse(3, err)
    started = time.time()
    try:
        try:
            blocks, bps, cyls, heads, spt, rep = disk_layout(fd, writable_floppy(dev)[0] or {})
        except ValueError as exc:
            return refuse(4, str(exc))
        emit("media", dev=dev, media=rep)
        if blocks * bps != len(data):
            return refuse(4, f"the disk holds {blocks * bps} bytes, the image {len(data)}: not the same format")
        tracks = (blocks + spt - 1) // spt
        emit("verify_start", dev=dev, image=image, cylinders=cyls, heads=heads, spt=spt, bps=bps, total_sectors=blocks)
        same = differing = unread = 0
        bad = []
        for t in range(tracks):
            lba = t * spt
            n = min(spt, blocks - lba)
            got, sense, _ = scsi_read(fd, lba, n, bps)
            want = data[lba * bps:(lba + n) * bps]
            if got is None:
                ok, status, error = 0, "fail", sense or "read failed"
                unread += n
            else:
                ok = sum(1 for i in range(n) if got[i * bps:(i + 1) * bps] == want[i * bps:(i + 1) * bps])
                status = "ok" if ok == n else ("fail" if ok == 0 else "partial")
                error = None if ok == n else "differs from the image"
                differing += n - ok
            same += ok
            if status != "ok":
                bad.append({"cyl": t // heads, "head": t % heads, "ok": ok, "total": n, "error": error})
            emit("track", cyl=t // heads, head=t % heads, status=status, ok=ok, total=n, tries=1, error=error, phase=1)
            emit("progress", done_tracks=t + 1, total_tracks=tracks, ok_sectors=same, total_sectors=blocks,
                 elapsed=round(time.time() - started, 1), phase=1)
    finally:
        os.close(fd)
    emit("verify_done", dev=dev, image=image, same=(same == blocks), same_sectors=same, differing_sectors=differing,
         unread_sectors=unread, total_sectors=blocks, bad_tracks=bad[:40], elapsed=round(time.time() - started, 1),
         verdict=("identical" if same == blocks else "different"))
    return 0 if same == blocks else 1


def cmd_write(image, dev_arg, yes, verify=True):
    """Write a raw image to the disk in the USB floppy drive, track by track, reading each track back."""
    def refuse(code, reason, **more):
        emit("write_error", reason=reason, error=reason, **more)
        return code
    if not yes:
        return refuse(64, "write replaces everything on the disk in the USB drive; pass --yes to go ahead")
    try:
        data = load_image(image)
    except (OSError, ValueError) as exc:
        return refuse(64, f"{image}: {exc}")
    dev, info = resolve_device(dev_arg)
    if dev is None:
        return refuse(2, info)
    info, why = writable_floppy(dev)
    if info is None:
        return refuse(4, why)
    try:
        fd = os.open(dev, os.O_RDWR | os.O_NONBLOCK | os.O_EXCL)
    except PermissionError:
        return refuse(3, "permission denied opening the device for writing (needs root or the disk group)")
    except OSError as exc:
        return refuse(3, f"cannot open {dev} for writing: {exc} (busy means something has it mounted or open)")
    started = time.time()
    try:
        try:
            blocks, bps, cyls, heads, spt, rep = disk_layout(fd, info)
        except ValueError as exc:
            return refuse(4, str(exc))
        emit("media", dev=dev, media=rep)
        if rep.get("write_protect"):
            return refuse(4, "the disk is write protected (close the tab on the disk)")
        if blocks * bps != len(data):
            hint = ""
            if len(data) in (737280, 819200) and blocks == 2880:
                hint = (". The drive reports a 1.44 MB disk: a 720/800 KB Atari image needs a DD disk the drive "
                        "recognises, or the Atari's own drive (sidecart write)")
            return refuse(4, f"the disk holds {blocks * bps} bytes, the image {len(data)}: write needs an exact match{hint}")
        tracks = (blocks + spt - 1) // spt
        emit("write_start", dev=dev, image=image, cylinders=cyls, heads=heads, spt=spt, bps=bps, total_sectors=blocks,
             verify=verify, format=False, source="usb")
        good = 0
        bad = []
        for t in range(tracks):
            lba = t * spt
            n = min(spt, blocks - lba)
            want = data[lba * bps:(lba + n) * bps]
            ok, error, tries = 0, None, 0
            for tries in (1, 2):
                wrote, sense, _ = scsi_write(fd, lba, want, bps)
                if not wrote:
                    error = sense or "write failed"
                    if error == "write protected":
                        return refuse(4, "the drive refused the write: the disk is write protected", done=t, total=tracks)
                    continue
                if not verify:
                    ok, error = n, None
                    break
                got, sense, _ = scsi_read(fd, lba, n, bps)
                if got is None:
                    error = f"read back failed: {sense}"
                    continue
                ok = sum(1 for i in range(n) if got[i * bps:(i + 1) * bps] == want[i * bps:(i + 1) * bps])
                error = None if ok == n else "read back differs"
                if ok == n:
                    break
            status = "ok" if ok == n else ("fail" if ok == 0 else "partial")
            good += ok
            if status != "ok":
                bad.append({"cyl": t // heads, "head": t % heads, "ok": ok, "total": n, "error": error})
            emit("track", cyl=t // heads, head=t % heads, status=status, ok=ok, total=n, tries=tries, error=error, phase=1)
            emit("progress", done_tracks=t + 1, total_tracks=tracks, ok_sectors=good, total_sectors=blocks,
                 elapsed=round(time.time() - started, 1), phase=1)
        flush_error = None
        try:
            fcntl.ioctl(fd, BLKFLSBUF)   # the kernel's cached view of the disk is stale after raw writes
        except OSError as exc:
            flush_error = str(exc)
            emit("log", text=f"WARNING: the kernel's cache of {dev} was not dropped ({exc}): a reader may see the old "
                             "contents until the disk is ejected and inserted again")
    finally:
        os.close(fd)
    complete = good == blocks
    emit("write_done", dev=dev, image=image, bytes=len(data), ok_sectors=good, total_sectors=blocks, bad_tracks=bad[:40],
         verify=verify, format=False, verdict=("complete" if complete else "partial"),
         elapsed=round(time.time() - started, 1), source="usb", cache_flush_error=flush_error)
    return 0 if complete else 1


def cmd_fs(path):
    try:
        img = bytearray(open(path, "rb").read())
    except OSError as exc:
        emit("fs", ok=False, reason=str(exc))
        return 2
    bps = 1024 if len(img) == 1232 * 1024 else 512
    sniff = sniff_image(img, bps)
    listing = fat_listing(path) if sniff["kind"].startswith("fat12") else []
    emit("fs", ok=True, path=path, bytes=len(img), sniff=sniff, listing=listing)
    return 0


def main(argv):
    if len(argv) < 2:
        emit("error", reason="usage: floppylab.py probe|image|watch|fs|verify|write ... (see module docstring)")
        return 64
    cmd = argv[1]
    opts = {}
    rest = []
    it = iter(argv[2:])
    flags = set()
    for a in it:
        if a in ("--yes", "--no-verify"):
            flags.add(a)
        elif a.startswith("--"):
            opts[a[2:]] = next(it, None)
        else:
            rest.append(a)
    if cmd == "probe":
        return cmd_probe(rest[0] if rest else None)
    if cmd == "watch":
        return cmd_watch(rest[0] if rest else 60, rest[1] if len(rest) > 1 else None)
    if cmd == "image":
        if not rest:
            emit("error", reason="image needs OUT.img")
            return 64
        return cmd_image(rest[0], rest[1] if len(rest) > 1 else None,
                         int(opts.get("track-tries") or 2), int(opts.get("sector-tries") or 1))
    if cmd == "fs":
        if not rest:
            emit("error", reason="fs needs IMG")
            return 64
        return cmd_fs(rest[0])
    if cmd == "verify":
        if not rest:
            emit("error", reason="verify needs IMG")
            return 64
        return cmd_verify(rest[0], rest[1] if len(rest) > 1 else None)
    if cmd == "write":
        if not rest:
            emit("error", reason="write needs IMG")
            return 64
        return cmd_write(rest[0], rest[1] if len(rest) > 1 else None, "--yes" in flags, "--no-verify" not in flags)
    emit("error", reason=f"unknown subcommand {cmd}")
    return 64


if __name__ == "__main__":
    sys.exit(main(sys.argv))
