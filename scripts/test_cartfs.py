"""Tests of the emulated cartridge's GEMDRIVE (scripts/cartfs.py and the P 4 commands of cartemu.Cartridge.command):
one test per command of the protocol reference's section 4 (P 4.2's table), each asserting the exact writes the
cartridge makes before its acknowledgement and the error number of the missing-file case (or, for a command without
one, its error case), plus the path, name, chunking and reset guarantees. Addresses and layouts are written here from
the reference (P 1.4, 4.2-4.8), not taken from the model. Every test works on its own temporary card folder."""
import itertools
import os
import shutil
import struct
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cartemu  # noqa: E402
import cartfs  # noqa: E402
from test_cartemu import hello, synthetic  # noqa: E402

# P 1.4: the GEMDRIVE result area
DGETPATH, DFREE_STATUS, DFREE_INFO, DSETPATH_ST = 0xFA2B00, 0xFA2B80, 0xFA2B84, 0xFA2B90
FOPEN_H, FCLOSE_ST, FSEEK_ST, READ_N, READ_BUF = 0xFA2B94, 0xFA2B98, 0xFA2B9C, 0xFA2BA0, 0xFA2BA4
DTA_FOUND, DTA_IMAGE = 0xFA3BA4, 0xFA3BA8
DCREATE_ST, DDELETE_ST, FCREATE_H, FDELETE_ST = 0xFA3BD8, 0xFA3BDC, 0xFA3BE0, 0xFA3BE4
FATTRIB_ST, FRENAME_ST, WRITE_N = 0xFA3BE8, 0xFA3BEC, 0xFA3BF0
PEXEC_MODE, PEXEC_FRAME, PEXEC_FNAME, PEXEC_CMD, PEXEC_ENV = 0xFA3FF4, 0xFA3FF8, 0xFA3FFC, 0xFA4000, 0xFA4004
EXEC_HEADER, BASEPAGE = 0xFA400C, 0xFA4034
FDATIME_DATE, FDATIME_TIME, FDATIME_ST = 0xFA4120, 0xFA4124, 0xFA4128
SLOT14 = 0xFA2848
TOKEN, SEED = 0xFA2804, 0xFA2808
# P 4.2: the command ids
(RESET_GEM, SAVE_VECTORS, REENTRY_LOCK, REENTRY_UNLOCK, FSETDTA, DFREE, DCREATE, DDELETE, DSETPATH, FCREATE, FOPEN,
 FCLOSE, FDELETE, FSEEK, FATTRIB, DGETPATH_C, PEXEC, FSFIRST, FSNEXT, VERIFY_MEMTOP, FRENAME, FDATETIME, READ_BUFF,
 SAVE_BASEPAGE, SAVE_EXEC_HEADER, WRITE_BUFF, DTA_EXIST, DTA_RELEASE) = (
    0x400, 0x401, 0x403, 0x404, 0x41A, 0x436, 0x439, 0x43A, 0x43B, 0x43C, 0x43D, 0x43E, 0x441, 0x442, 0x443, 0x447,
    0x44B, 0x44E, 0x44F, 0x452, 0x456, 0x457, 0x481, 0x483, 0x484, 0x488, 0x48A, 0x48B)

TOKENS = itertools.count(0x70000000)
DTA = 0x0001F00A                       # a caller's DTA address (any value: the RP keys its slots by it)


def L(v):
    return struct.pack(">i" if v < 0 else ">I", v)


def W(v):
    return struct.pack(">h" if v < 0 else ">H", v)


def path(s, n=256):
    """the bytes the ST write-sends for a path: the string, a NUL and whatever follows, n bytes (P 4.2 'w 256')"""
    b = s.encode("latin-1") + b"\0"
    return b + bytes(n - len(b))


def dos_time(h, m, s):
    return (h << 11) | (m << 5) | (s // 2)


def dos_date(y, mo, d):
    return ((y - 1980) << 9) | (mo << 5) | d


class Card(unittest.TestCase):
    """a cartridge after the ST's HELLO with a fresh card folder; do() sends one GEMDRIVE command and returns the
    writes made ahead of the acknowledgement (which is checked: the seed, then the token, last)"""

    def setUp(self):
        self.card = tempfile.mkdtemp(prefix="cartfs-card-")
        self.addCleanup(shutil.rmtree, self.card, True)
        rom, info = synthetic()
        self.cart = cartemu.Cartridge(rom, info, self.card)
        self.cart.command(hello())

    def do(self, cmd, d3=0, d4=0, d5=0, d6=0, buf=None, site="gemdrive-ram"):
        regs = {"d0": cmd, "d1": 0, "d3": d3 & 0xFFFFFFFF, "d4": d4 & 0xFFFFFFFF, "d5": d5 & 0xFFFFFFFF,
                "d6": d6 & 0xFFFFFFFF, "a4": 0x1000}
        token = next(TOKENS)
        c = cartemu.Command(site, buf is not None, cmd, len(buf) if buf is not None else 0, regs,
                            None if buf is None else bytes(buf), token)
        writes = self.cart.command(c)
        self.assertEqual(writes[-1], (TOKEN, struct.pack(">I", token)))
        self.assertEqual(writes[-2][0], SEED)
        return writes[:-2]

    def put(self, rel, data=b"", mtime=None):
        p = os.path.join(self.card, *rel.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)
        if mtime is not None:
            os.utime(p, (mtime, mtime))
        return p

    def mkdir(self, rel):
        p = os.path.join(self.card, *rel.split("/"))
        os.makedirs(p, exist_ok=True)
        return p

    def fopen(self, st, mode=0):
        w = self.do(FOPEN, d3=mode, buf=path(st))
        self.assertEqual(len(w), 1)
        return struct.unpack(">i", w[0][1])[0]

    def fcreate(self, st, attr=0):
        w = self.do(FCREATE, d3=attr, buf=path(st))
        return struct.unpack(">h", w[0][1])[0]


class CommandTests(Card):
    """one test per command of P 4.2's table"""

    def test_save_vectors(self):
        """P 3.1 step 8 / 4.2: the RP keeps the old vector; nothing for the ST to read"""
        self.assertEqual(self.do(SAVE_VECTORS, d3=0xFC9ABC, d4=0xF4010), [])

    def test_reentry_lock(self):
        self.assertEqual(self.do(REENTRY_LOCK), [(SLOT14, L(1))])

    def test_reentry_unlock(self):
        self.do(REENTRY_LOCK)
        self.assertEqual(self.do(REENTRY_UNLOCK), [(SLOT14, L(0))])

    def test_reset_gem(self):
        """P 4.2: closes all files and DTAs and sets the path to '\\'; no result"""
        self.put("F.TXT", b"x")
        self.mkdir("SUB")
        h = self.fopen("D:\\F.TXT")
        self.do(DSETPATH, buf=path("D:\\SUB"))
        self.assertEqual(self.do(FSFIRST, d3=DTA, buf=path("D:\\*.*", 192))[-1], (DTA_FOUND, W(0)))
        self.assertEqual(self.do(RESET_GEM), [])
        self.assertEqual(self.do(FCLOSE, d3=h), [(FCLOSE_ST, L(-37))])
        self.assertEqual(self.do(FSNEXT, d3=DTA), [(DTA_FOUND, W(-33))])
        self.assertEqual(self.do(DGETPATH_C), [(DGETPATH, b"\0\\")])

    def test_fsetdta(self):
        """P 4.3: FSETDTA registers the address, no result; a registered address with no search behind it gives -33
        to FSNEXT (P 4.4: an unknown DTA and the end alike)"""
        self.assertEqual(self.do(FSETDTA, d3=DTA), [])
        self.assertEqual(self.do(FSNEXT, d3=DTA), [(DTA_FOUND, W(-33))])

    def test_dfree(self):
        """P 4.5: status long 0 and the four longs (free clusters, total clusters, bytes per sector, sectors per
        cluster) of the card folder's file system; -1 when that fails (the folder gone)"""
        st = os.statvfs(self.card)
        spc = st.f_frsize // 512
        want = struct.pack(">IIII", min(st.f_bavail, 0xFFFFFFFF), min(st.f_blocks, 0xFFFFFFFF), 512, spc)
        w = self.do(DFREE, d3=3)
        self.assertEqual(w[0], (DFREE_STATUS, L(0)))
        self.assertEqual(w[1][0], DFREE_INFO)
        got = struct.unpack(">IIII", w[1][1])
        self.assertEqual(got[1:], struct.unpack(">IIII", want)[1:])
        self.assertLessEqual(abs(got[0] - struct.unpack(">I", want[:4])[0]), 64, "free clusters (others write too)")
        shutil.rmtree(self.card)
        self.assertEqual(self.do(DFREE, d3=3), [(DFREE_STATUS, L(-1))])

    def test_dcreate(self):
        """P 4.5: word 0, -36 when it exists, -34 when the path is missing"""
        self.assertEqual(self.do(DCREATE, buf=path("D:\\NEWDIR")), [(DCREATE_ST, W(0))])
        self.assertTrue(os.path.isdir(os.path.join(self.card, "NEWDIR")))
        self.assertEqual(self.do(DCREATE, buf=path("D:\\NEWDIR")), [(DCREATE_ST, W(-36))])
        self.assertEqual(self.do(DCREATE, buf=path("D:\\NOPE\\X")), [(DCREATE_ST, W(-34))])

    def test_ddelete(self):
        """P 4.5: word 0, -34 when missing, -36 when not empty"""
        self.mkdir("EMPTY")
        self.put("FULL/F", b"1")
        self.assertEqual(self.do(DDELETE, buf=path("D:\\EMPTY")), [(DDELETE_ST, W(0))])
        self.assertFalse(os.path.exists(os.path.join(self.card, "EMPTY")))
        self.assertEqual(self.do(DDELETE, buf=path("D:\\EMPTY")), [(DDELETE_ST, W(-34))])
        self.assertEqual(self.do(DDELETE, buf=path("D:\\FULL")), [(DDELETE_ST, W(-36))])
        self.assertTrue(os.path.isfile(os.path.join(self.card, "FULL", "F")))

    def test_dsetpath(self):
        """P 4.3: the status is a long (the ST reads its high word, P 4.5); a missing folder gives -34 and nothing
        changes; a relative path is appended to the current one; 'X:' is dropped"""
        self.mkdir("SUB/INNER")
        self.assertEqual(self.do(DSETPATH, buf=path("D:\\SUB")), [(DSETPATH_ST, L(0))])
        self.assertEqual(self.do(DSETPATH, buf=path("NOPE")), [(DSETPATH_ST, L(-34))])
        self.assertEqual(self.do(DGETPATH_C), [(DGETPATH, b"S\\BU"), (DGETPATH + 5, b"\0")], "unchanged: \\SUB")
        self.assertEqual(self.do(DSETPATH, buf=path("INNER")), [(DSETPATH_ST, L(0))])
        self.assertEqual(self.do(DGETPATH_C), [(DGETPATH, b"S\\BUI\\NNRE"), (DGETPATH + 11, b"\0")],
                         "\\SUB\\INNER and its NUL: 11 bytes")
        self.assertEqual(self.do(DSETPATH, buf=path("\\")), [(DSETPATH_ST, L(0))])
        self.assertEqual(self.do(DGETPATH_C), [(DGETPATH, b"\0\\")])

    def test_fcreate(self):
        """P 4.3: create-always, read/write: the handle as a word; -34 when the folder is missing; -35 when the 8
        slots are taken; the read-only bit of d3 is applied"""
        self.assertEqual(self.do(FCREATE, d3=0, buf=path("D:\\NEW.TXT")), [(FCREATE_H, W(64))])
        self.assertEqual(os.path.getsize(os.path.join(self.card, "NEW.TXT")), 0)
        self.assertEqual(self.do(FCREATE, d3=0, buf=path("D:\\NOPE\\NEW.TXT")), [(FCREATE_H, W(-34))])
        self.assertEqual(self.do(FCREATE, d3=1, buf=path("D:\\RO.TXT")), [(FCREATE_H, W(65))])
        self.assertFalse(os.stat(os.path.join(self.card, "RO.TXT")).st_mode & 0o222, "read-only bit applied")
        for i in range(6):
            self.assertEqual(self.fcreate(f"D:\\N{i}"), 66 + i)
        self.assertEqual(self.do(FCREATE, d3=0, buf=path("D:\\NINTH")), [(FCREATE_H, W(-35))])
        self.assertFalse(os.path.exists(os.path.join(self.card, "NINTH")))

    def test_fopen(self):
        """P 4.3: the handle as a long; -33 when the open fails (the missing file)"""
        self.put("F.TXT", b"abc")
        self.assertEqual(self.do(FOPEN, d3=0, buf=path("D:\\F.TXT")), [(FOPEN_H, L(64))])
        self.assertEqual(self.do(FOPEN, d3=0, buf=path("D:\\MISSING.TXT")), [(FOPEN_H, L(-33))])
        self.assertEqual(self.do(FOPEN, d3=0xABCD0002, buf=path("f.txt")), [(FOPEN_H, L(65))],
                         "relative, any case, the mode's upper half ignored")
        for i in range(6):
            self.fopen("D:\\F.TXT")
        self.assertEqual(self.do(FOPEN, d3=0, buf=path("D:\\F.TXT")), [(FOPEN_H, L(-35))])

    def test_fclose(self):
        """P 4.3: long 0, or -37 for a handle not open (the ST reads the high word, P 4.5)"""
        self.put("F.TXT")
        h = self.fopen("D:\\F.TXT")
        self.assertEqual(self.do(FCLOSE, d3=h), [(FCLOSE_ST, L(0))])
        self.assertEqual(self.do(FCLOSE, d3=h), [(FCLOSE_ST, L(-37))])
        self.assertEqual(self.do(FCLOSE, d3=3), [(FCLOSE_ST, L(-37))])

    def test_fdelete(self):
        """P 4.5: long 0, also when the file is missing (QUIRKS fdelete_missing_ok); -34 when the folder is missing;
        -36 for a read-only file or a folder"""
        p = self.put("F.TXT")
        self.assertEqual(self.do(FDELETE, buf=path("D:\\F.TXT")), [(FDELETE_ST, L(0))])
        self.assertFalse(os.path.exists(p))
        self.assertEqual(self.do(FDELETE, buf=path("D:\\F.TXT")), [(FDELETE_ST, L(0))])
        self.assertEqual(self.do(FDELETE, buf=path("D:\\NOPE\\F.TXT")), [(FDELETE_ST, L(-34))])
        ro = self.put("RO.TXT")
        os.chmod(ro, 0o444)
        self.assertEqual(self.do(FDELETE, buf=path("D:\\RO.TXT")), [(FDELETE_ST, L(-36))])
        self.assertTrue(os.path.exists(ro))
        self.mkdir("DIR")
        self.assertEqual(self.do(FDELETE, buf=path("D:\\DIR")), [(FDELETE_ST, L(-36))])

    def test_fseek(self):
        """P 4.3: modes 0, 1, 2 give the new absolute position; another mode or a position before the start -64; a
        handle not open -37"""
        self.put("F.BIN", bytes(range(10)))
        h = self.fopen("D:\\F.BIN")
        self.assertEqual(self.do(FSEEK, d3=h, d4=4, d5=0), [(FSEEK_ST, L(4))])
        self.assertEqual(self.do(FSEEK, d3=h, d4=2, d5=1), [(FSEEK_ST, L(6))])
        self.assertEqual(self.do(FSEEK, d3=h, d4=-1, d5=2), [(FSEEK_ST, L(9))])
        self.assertEqual(self.do(READ_BUFF, d3=h, d4=4, d5=4), [(READ_N, L(1)), (READ_BUF + 1, b"\x09")])
        self.assertEqual(self.do(FSEEK, d3=h, d4=0, d5=3), [(FSEEK_ST, L(-64))])
        self.assertEqual(self.do(FSEEK, d3=h, d4=-20, d5=1), [(FSEEK_ST, L(-64))])
        self.assertEqual(self.do(FSEEK, d3=h + 1, d4=0, d5=0), [(FSEEK_ST, L(-37))])

    def test_fattrib(self):
        """P 4.5: flag 0 gives the attributes (archive $20 for a host file, folder $10); a non-zero flag sets the
        read-only bit and gives the new attributes; a missing file -33"""
        p = self.put("F.TXT")
        self.mkdir("DIR")
        self.assertEqual(self.do(FATTRIB, d3=0, d4=0, buf=path("D:\\F.TXT", 128)), [(FATTRIB_ST, L(0x20))])
        self.assertEqual(self.do(FATTRIB, d3=0, d4=0, buf=path("D:\\DIR", 128)), [(FATTRIB_ST, L(0x10))])
        self.assertEqual(self.do(FATTRIB, d3=1, d4=1, buf=path("D:\\F.TXT", 128)), [(FATTRIB_ST, L(0x21))])
        self.assertFalse(os.stat(p).st_mode & 0o222)
        self.assertEqual(self.do(FATTRIB, d3=1, d4=0, buf=path("D:\\F.TXT", 128)), [(FATTRIB_ST, L(0x20))])
        self.assertTrue(os.stat(p).st_mode & 0o200)
        self.assertEqual(self.do(FATTRIB, d3=0, d4=0, buf=path("D:\\MISSING", 128)), [(FATTRIB_ST, L(-33))])

    def test_dgetpath(self):
        """P 4.5: the current path and a NUL written raw, so the ST reads each pair swapped (QUIRKS
        dgetpath_pair_swapped): '\\' reaches it as an empty string, '\\SUB' as 'S\\BU' then a byte the RP did not
        write, then the NUL"""
        self.assertEqual(self.do(DGETPATH_C, d3=0), [(DGETPATH, b"\0\\")])
        self.mkdir("SUB")
        self.do(DSETPATH, buf=path("\\SUB"))
        self.assertEqual(self.do(DGETPATH_C, d3=4), [(DGETPATH, b"S\\BU"), (DGETPATH + 5, b"\0")])
        self.mkdir("SUB/AB")
        self.do(DSETPATH, buf=path("AB"))
        self.assertEqual(self.do(DGETPATH_C, d3=0), [(DGETPATH, b"S\\BUA\\\0B")], "\\SUB\\AB and its NUL: 8 bytes")

    def test_pexec(self):
        """P 4.7: the mode word (frame+8), the frame address (d3), the fname, cmdline and envstr pointers (frame+10,
        +14, +18), all natural"""
        frame = bytes(8) + W(3) + L(0x12345678) + L(0x22223333) + L(0x44445555) + bytes(10)
        self.assertEqual(self.do(PEXEC, d3=0x7FF0, buf=frame),
                         [(PEXEC_MODE, W(3)), (PEXEC_FRAME, L(0x7FF0)), (PEXEC_FNAME, L(0x12345678)),
                          (PEXEC_CMD, L(0x22223333)), (PEXEC_ENV, L(0x44445555))])

    def test_save_exec_header(self):
        hdr = bytes([0x60, 0x1A]) + bytes(range(26))
        self.assertEqual(self.do(SAVE_EXEC_HEADER, buf=hdr), [(EXEC_HEADER, hdr)])

    def test_save_basepage(self):
        bp = bytes((i * 3) & 0xFF for i in range(256))
        self.assertEqual(self.do(SAVE_BASEPAGE, buf=bp), [(BASEPAGE, bp)])

    def test_fsfirst(self):
        """P 4.4: the DTA image (only the bytes the RP writes: the drive long at 12, then 21-43: attribute, DOS time,
        DOS date, size, the 8.3 name NUL-padded) and the found-code word 0; -34 for a missing folder, -33 when nothing
        matches; a trailing '.*' is cut off the pattern (QUIRKS fsfirst_dot_star)"""
        t = time.mktime((2024, 3, 15, 13, 45, 30, 0, 0, -1))
        self.put("README.TXT", b"x" * 300, mtime=t)
        w = self.do(FSFIRST, d3=DTA, d4=0, d5=0x2000, buf=path("D:\\*.*", 192))
        rest = (bytes([0x20]) + W(dos_time(13, 45, 30)) + W(dos_date(2024, 3, 15)) + L(300)
                + b"README.TXT" + bytes(4))
        self.assertEqual(w, [(DTA_IMAGE + 12, L(3)), (DTA_IMAGE + 21, rest), (DTA_FOUND, W(0))])
        self.assertEqual(self.do(FSFIRST, d3=DTA, d4=0, buf=path("D:\\NOPE\\*.*", 192)), [(DTA_FOUND, W(-34))])
        self.assertEqual(self.do(FSFIRST, d3=DTA, d4=0, buf=path("D:\\*.XYZ", 192)), [(DTA_FOUND, W(-33))])
        self.put("FOO.TXT")
        self.assertEqual(self.do(FSFIRST, d3=DTA, d4=0, buf=path("D:\\FOO.*", 192)), [(DTA_FOUND, W(-33))],
                         "FOO.* is cut to FOO, which FOO.TXT does not match")
        self.put("FOO")
        self.assertEqual(self.do(FSFIRST, d3=DTA, d4=0, buf=path("D:\\FOO.*", 192))[-1], (DTA_FOUND, W(0)))

    def test_fsfirst_attribute_mask(self):
        """P 4.4: the mask, with the archive bit added unless the volume-label bit is asked for, ANDed with the
        entry's bits: folders only with $10, files (archive) always, nothing for a volume-label search"""
        self.put("F.TXT")
        self.mkdir("SUB")
        self.mkdir(".hidden")

        def names(attr):
            out, w = [], self.do(FSFIRST, d3=DTA, d4=attr, buf=path("\\*.*", 192))
            while w[-1] == (DTA_FOUND, W(0)):
                out.append(w[1][1][9:].rstrip(b"\0").decode())
                w = self.do(FSNEXT, d3=DTA)
            return sorted(out)
        self.assertEqual(names(0), ["F.TXT"])
        self.assertEqual(names(0x10), ["F.TXT", "SUB"])
        self.assertEqual(names(0x08), [])

    def test_fsnext(self):
        """P 4.4: the next entry as Fsfirst writes it; the end and an unknown DTA both give -33 (QUIRKS
        fsnext_end_33)"""
        self.put("A.TXT", b"1")
        self.put("B.TXT", b"22")
        first = self.do(FSFIRST, d3=DTA, d4=0, buf=path("D:\\*.TXT", 192))
        second = self.do(FSNEXT, d3=DTA)
        self.assertEqual(second[-1], (DTA_FOUND, W(0)))
        self.assertEqual([first[1][1][9:].rstrip(b"\0"), second[1][1][9:].rstrip(b"\0")], [b"A.TXT", b"B.TXT"])
        self.assertEqual(second[1][1][5:9], L(2))
        self.assertEqual(self.do(FSNEXT, d3=DTA), [(DTA_FOUND, W(-33))])
        self.assertEqual(self.do(FSNEXT, d3=DTA + 2), [(DTA_FOUND, W(-33))])

    def test_dta_release(self):
        self.put("A.TXT")
        self.put("B.TXT")
        self.do(FSFIRST, d3=DTA, d4=0, buf=path("D:\\*.*", 192))
        self.assertEqual(self.do(DTA_RELEASE, d3=DTA), [])
        self.assertEqual(self.do(FSNEXT, d3=DTA), [(DTA_FOUND, W(-33))])

    def test_dta_exist(self):
        """P 4.2 / 1.4: not sent by this ST build and the reference gives no value for $FA402C: the acknowledgement
        alone (see the report)"""
        self.assertEqual(self.do(DTA_EXIST, d3=DTA), [])

    def test_verify_memtop(self):
        self.assertEqual(self.do(VERIFY_MEMTOP, d3=0xF4000, site="cart-gemdrive"), [])

    def test_hello_in_gemdrive_mode_answers_the_slots(self):
        """HELLO is in P 4.2's table too (P 3.4 has its slots; test_cartemu checks them): a second one, after G, still
        writes them"""
        c = self.cart.command(hello(token=0x12121212))
        self.assertIn((0xFA2838, L(0xF4000)), c)

    def test_frename(self):
        """P 4.5: long 0; -33 when the source is missing; -36 when the destination exists (Frename does not
        replace, rccheck.c relies on it)"""
        self.put("OLD.TXT", b"o")
        self.put("SUB/X")
        self.put("TAKEN.TXT", b"t")
        both = path("D:\\OLD.TXT", 128) + path("D:\\SUB\\NEW.TXT", 128)
        self.assertEqual(self.do(FRENAME, buf=both), [(FRENAME_ST, L(0))])
        self.assertTrue(os.path.isfile(os.path.join(self.card, "SUB", "NEW.TXT")))
        self.assertEqual(self.do(FRENAME, buf=both), [(FRENAME_ST, L(-33))])
        taken = path("D:\\SUB\\NEW.TXT", 128) + path("D:\\TAKEN.TXT", 128)
        self.assertEqual(self.do(FRENAME, buf=taken), [(FRENAME_ST, L(-36))])
        with open(os.path.join(self.card, "TAKEN.TXT"), "rb") as f:
            self.assertEqual(f.read(), b"t")

    def test_fdatetime(self):
        """P 4.8: the low word of d5 as a word at $FA4124, the low word of d6 at $FA4120, status 0; -37 for a handle
        not open; no file time is read or set (QUIRKS fdatime_no_times)"""
        p = self.put("F.TXT", b"x", mtime=1_000_000_000)
        h = self.fopen("D:\\F.TXT")
        self.assertEqual(self.do(FDATETIME, d3=0, d4=h, d5=0xAAAA1234, d6=0xBBBB5678),
                         [(FDATIME_TIME, W(0x1234)), (FDATIME_DATE, W(0x5678)), (FDATIME_ST, L(0))])
        self.assertEqual(self.do(FDATETIME, d3=1, d4=h, d5=0x11112222, d6=0x33334444),
                         [(FDATIME_TIME, W(0x2222)), (FDATIME_DATE, W(0x4444)), (FDATIME_ST, L(0))])
        self.assertEqual(os.stat(p).st_mtime, 1_000_000_000)
        self.assertEqual(self.do(FDATETIME, d3=0, d4=h + 1, d5=0, d6=0), [(FDATIME_ST, L(-37))])

    def test_read_buff(self):
        """P 4.6: min(d4, 4096) bytes; the count long and the data in natural order; an odd count's last byte lands
        one past the count, so the ST's last byte is stale (QUIRKS fread_odd_tail); 0 at the end; -37 for a handle not
        open"""
        data = bytes(range(0x30, 0x3A))
        self.put("F.BIN", data)
        h = self.fopen("D:\\F.BIN")
        self.assertEqual(self.do(READ_BUFF, d3=h, d4=4, d5=4), [(READ_N, L(4)), (READ_BUF, data[:4])])
        self.assertEqual(self.do(READ_BUFF, d3=h, d4=3, d5=3),
                         [(READ_N, L(3)), (READ_BUF, data[4:6]), (READ_BUF + 3, data[6:7])])
        self.assertEqual(self.do(READ_BUFF, d3=h, d4=100, d5=100), [(READ_N, L(3)), (READ_BUF, data[7:9]),
                                                                    (READ_BUF + 3, data[9:10])])
        self.assertEqual(self.do(READ_BUFF, d3=h, d4=4, d5=4), [(READ_N, L(0))])
        self.assertEqual(self.do(READ_BUFF, d3=h + 1, d4=4, d5=4), [(READ_N, L(-37))])
        # d4 decides, not d5 (P 4.6: the ST never decrements d4, so a request that is not a multiple of 4096 gets a
        # whole last chunk; that overrun is the ST side's and shows by itself)
        self.do(FSEEK, d3=h, d4=0, d5=0)
        self.assertEqual(self.do(READ_BUFF, d3=h, d4=6, d5=2), [(READ_N, L(6)), (READ_BUF, data[:6])])
        w = self.fcreate("D:\\WO.BIN")
        self.do(WRITE_BUFF, d3=w, d4=2, d5=7, buf=b"ab")
        self.do(FCLOSE, d3=w)
        wo = self.fopen("D:\\WO.BIN", mode=1)
        self.assertEqual(self.do(READ_BUFF, d3=wo, d4=2, d5=2), [(READ_N, L(-93))], "write-only: a read error")

    def test_write_buff(self):
        """P 4.6: min(d4, 1024) bytes of the chunk; the count long; a repeated non-zero sequence answers the previous
        count without writing again; 0 for a handle not open or a write error (QUIRKS fwrite_errors_zero)"""
        h = self.fcreate("D:\\OUT.BIN")
        self.assertEqual(self.do(WRITE_BUFF, d3=h, d4=5, d5=1, buf=b"hello"), [(WRITE_N, L(5))])
        self.assertEqual(self.do(WRITE_BUFF, d3=h, d4=5, d5=1, buf=b"hello"), [(WRITE_N, L(5))], "a retry")
        chunk = bytes(range(256)) * 4
        self.assertEqual(self.do(WRITE_BUFF, d3=h, d4=2000, d5=2, buf=chunk), [(WRITE_N, L(1024))])
        self.assertEqual(self.do(WRITE_BUFF, d3=h, d4=3, d5=0, buf=b"abc"), [(WRITE_N, L(3))])
        self.assertEqual(self.do(WRITE_BUFF, d3=h, d4=3, d5=0, buf=b"abc"), [(WRITE_N, L(3))], "seq 0: written")
        self.do(FCLOSE, d3=h)
        with open(os.path.join(self.card, "OUT.BIN"), "rb") as f:
            self.assertEqual(f.read(), b"hello" + chunk + b"abcabc")
        self.assertEqual(self.do(WRITE_BUFF, d3=h, d4=3, d5=4, buf=b"abc"), [(WRITE_N, L(0))])
        r = self.fopen("D:\\OUT.BIN", mode=0)
        self.assertEqual(self.do(WRITE_BUFF, d3=r, d4=3, d5=5, buf=b"xyz"), [(WRITE_N, L(0))], "read-only handle")


class PathTests(Card):
    def test_resolve_refuses_escape(self):
        """Review Focus 1 / lead ruling 3: '..' above the root, a second drive letter, an absolute host path and a
        symlink out are refused (CartError) and answered with the command's missing-path or missing-file error;
        nothing outside the card folder is read, written, listed or deleted"""
        outside = tempfile.mkdtemp(prefix="cartfs-outside-")
        self.addCleanup(shutil.rmtree, outside, True)
        secret = os.path.join(outside, "SECRET.TXT")
        with open(secret, "wb") as f:
            f.write(b"secret")
        os.symlink(outside, os.path.join(self.card, "LINK"))
        os.symlink(secret, os.path.join(self.card, "S.TXT"))
        for st in ("..\\..\\X", "D:\\..\\X", "\\SUB\\..\\..\\X", "C:\\X", "D:\\C:\\X", "/etc/passwd",
                   "D:\\LINK\\SECRET.TXT", "LINK\\SECRET.TXT", "D:\\S.TXT", "D:\\LINK"):
            with self.assertRaises(cartemu.CartError, msg=st):
                cartfs.resolve(self.card, st, "\\")
        with self.assertRaises(cartemu.CartError):
            cartfs.resolve(self.card, "..\\..\\X", "\\SUB")
        self.mkdir("SUB")
        self.assertEqual(cartfs.resolve(self.card, "D:\\SUB\\..\\SUB", "\\"), os.path.join(
            os.path.realpath(self.card), "SUB"))
        self.assertEqual(cartfs.resolve(self.card, "..\\A.TXT", "\\SUB"),
                         os.path.join(os.path.realpath(self.card), "A.TXT"))
        # through the commands: each refusal is the command's missing error, and the outside stays as it was
        self.assertEqual(self.do(FOPEN, buf=path("D:\\LINK\\SECRET.TXT")), [(FOPEN_H, L(-33))])
        self.assertEqual(self.do(FOPEN, buf=path("..\\..\\etc\\passwd")), [(FOPEN_H, L(-33))])
        self.assertEqual(self.do(FCREATE, buf=path("D:\\LINK\\NEW.TXT")), [(FCREATE_H, W(-34))])
        self.assertEqual(self.do(FDELETE, buf=path("D:\\S.TXT")), [(FDELETE_ST, L(-34))])
        self.assertEqual(self.do(FDELETE, buf=path("D:\\LINK\\SECRET.TXT")), [(FDELETE_ST, L(-34))])
        self.assertEqual(self.do(DCREATE, buf=path("C:\\NEWDIR")), [(DCREATE_ST, W(-34))])
        self.assertEqual(self.do(DDELETE, buf=path("D:\\LINK")), [(DDELETE_ST, W(-34))])
        self.assertEqual(self.do(DSETPATH, buf=path("D:\\LINK")), [(DSETPATH_ST, L(-34))])
        self.assertEqual(self.do(FATTRIB, d3=1, d4=1, buf=path("D:\\S.TXT", 128)), [(FATTRIB_ST, L(-33))])
        self.assertEqual(self.do(FSFIRST, d3=DTA, buf=path("D:\\LINK\\*.*", 192)), [(DTA_FOUND, W(-34))])
        self.assertEqual(self.do(FRENAME, buf=path("D:\\S.TXT", 128) + path("D:\\T.TXT", 128)), [(FRENAME_ST, L(-33))])
        self.put("MINE.TXT", b"m")
        self.assertEqual(self.do(FRENAME, buf=path("D:\\MINE.TXT", 128) + path("D:\\LINK\\M.TXT", 128)),
                         [(FRENAME_ST, L(-33))])
        self.assertEqual(sorted(os.listdir(outside)), ["SECRET.TXT"])
        with open(secret, "rb") as f:
            self.assertEqual(f.read(), b"secret")
        self.assertTrue(os.stat(secret).st_mode & 0o200)
        # the symlinks out are not listed either
        names, w = [], self.do(FSFIRST, d3=DTA, d4=0x10, buf=path("D:\\*.*", 192))
        while w[-1] == (DTA_FOUND, W(0)):
            names.append(w[1][1][9:].rstrip(b"\0").decode())
            w = self.do(FSNEXT, d3=DTA)
        self.assertEqual(sorted(names), ["MINE.TXT", "SUB"])

    def test_names_not_8_3_follow_protocol(self):
        """P 4.4's short-name rule (a host folder has no FAT short names): letters, digits and the listed punctuation,
        uppercased, at most 13 characters; split at the last '.'; a base over 8 becomes 6 + '~1'; the extension at
        most 3 (QUIRKS short_name_13: the cut comes before the split). Review Focus 2: never two entries with one name
        (the second of a pair gets ~2, ~3 ...), and each opens its own file by its listed name"""
        for host, short in (("longfilename.txt", "LONGFI~1"), ("readme.markdown", "README.MAR"),
                            ("my file (1).txt", "MYFILE~1.TXT"), ("Été.txt", "T.TXT"), ("a.b.c", "A.B.C"),
                            ("CHECK.IN", "CHECK.IN"), ("noext", "NOEXT"), ("x{1}[2];'<,>|", "X{1}[2~1")):
            self.assertEqual(cartfs.short_name(host), short, host)
        for host, data in (("a.txt", b"lower"), ("A.TXT", b"upper"), ("longfilename1.txt", b"one"),
                           ("longfilename2.txt", b"two"), ("LONGFI~1", b"real")):
            self.put(host, data)
        names, w = [], self.do(FSFIRST, d3=DTA, d4=0, buf=path("D:\\*.*", 192))
        while w[-1] == (DTA_FOUND, W(0)):
            names.append(w[1][1][9:].rstrip(b"\0").decode())
            w = self.do(FSNEXT, d3=DTA)
        self.assertEqual(sorted(names), ["A.TXT", "A~1.TXT", "LONGFI~1", "LONGFI~2", "LONGFI~3"])
        for st, data in (("A.TXT", b"upper"), ("A~1.TXT", b"lower"), ("LONGFI~1", b"real"), ("LONGFI~2", b"one"),
                         ("longfi~3", b"two"), ("longfilename2.txt", b"two")):
            h = self.fopen("D:\\" + st)
            self.assertGreaterEqual(h, 64, st)
            got = self.do(READ_BUFF, d3=h, d4=4096, d5=4096)
            n = struct.unpack(">i", got[0][1])[0]
            self.assertEqual(n, len(data), st)
            self.assertEqual(b"".join(d for _, d in got[1:])[:n - 1], data[:n - 1], st)
            self.do(FCLOSE, d3=h)

    def test_read_chunks_reassemble_100k_file(self):
        """P 4.6 as the ST runs it: READ_BUFF with d4 = the request (never decremented) and d5 = bytes still wanted,
        each count's bytes copied, a stop on any count other than 4096: a 100 KB file comes back whole"""
        data = bytes((i * 31 + (i >> 9)) & 0xFF for i in range(100_000))
        self.put("BIG.BIN", data)
        h = self.fopen("D:\\BIG.BIN")
        mem = bytearray(0x1000 + 4096)
        got, wanted, chunks = bytearray(), len(data), 0
        while wanted > 0:
            w = self.do(READ_BUFF, d3=h, d4=len(data), d5=wanted)
            for addr, b in w:
                if addr >= READ_BUF:
                    mem[addr - READ_BUF:addr - READ_BUF + len(b)] = b
            n = struct.unpack(">i", dict(w)[READ_N])[0]
            chunks += 1
            if n <= 0:
                break
            got += mem[:n]
            wanted -= n
            if n != 4096:
                break
        self.assertEqual(bytes(got), data)
        self.assertEqual(chunks, 25)

    def test_reset_closes_handles(self):
        """Review Focus 4: the next HELLO (an ST reset) starts a clean session: handles closed and numbered from 64
        again, searches dropped, the current path back to '\\', the write sequence forgotten"""
        self.put("F.TXT", b"abc")
        self.mkdir("SUB")
        a, b = self.fopen("D:\\F.TXT"), self.fcreate("D:\\G.TXT")
        self.assertEqual((a, b), (64, 65))
        self.assertEqual(self.do(WRITE_BUFF, d3=b, d4=2, d5=9, buf=b"xy"), [(WRITE_N, L(2))])
        self.do(FSFIRST, d3=DTA, d4=0, buf=path("D:\\*.*", 192))
        self.do(DSETPATH, buf=path("\\SUB"))
        self.cart.command(hello(token=0x99990000))
        self.assertEqual(self.do(READ_BUFF, d3=a, d4=3, d5=3), [(READ_N, L(-37))])
        self.assertEqual(self.do(FCLOSE, d3=b), [(FCLOSE_ST, L(-37))])
        self.assertEqual(self.do(FSNEXT, d3=DTA), [(DTA_FOUND, W(-33))])
        self.assertEqual(self.do(DGETPATH_C), [(DGETPATH, b"\0\\")])
        self.assertEqual(self.fopen("F.TXT"), 64)
        c = self.fcreate("D:\\H.TXT")
        self.assertEqual(self.do(WRITE_BUFF, d3=c, d4=2, d5=9, buf=b"zz"), [(WRITE_N, L(2))])
        self.do(FCLOSE, d3=c)
        with open(os.path.join(self.card, "H.TXT"), "rb") as f:
            self.assertEqual(f.read(), b"zz", "the same sequence number after a reset is a new chunk")


class QuirkTests(unittest.TestCase):
    def test_quirks_table_names_each_copied_case_with_its_section(self):
        self.assertEqual(set(cartemu.QUIRKS), {"dgetpath_pair_swapped", "fread_odd_tail", "fdatime_no_times",
                                               "fdatime_slots_in_basepage", "fsnext_end_33", "fdelete_missing_ok",
                                               "fwrite_errors_zero", "fsfirst_dot_star", "drive_prefix_absolute",
                                               "short_name_13", "busy_empty_body", "done_clears_busy_unchecked",
                                               "adv_meminfo_full_submit", "meminfo_timeout_zero_snapshot",
                                               "load_timeout_records", "wait_ends_on_any_busy_clear",
                                               "path_cut_to_126", "fread_count_not_decremented",
                                               "status_long_read_as_word"})
        for key, (section, what) in cartemu.QUIRKS.items():
            self.assertRegex(section, r"^\d+(\.\d+)*$", key)
            self.assertTrue(what, key)


if __name__ == "__main__":
    unittest.main()
