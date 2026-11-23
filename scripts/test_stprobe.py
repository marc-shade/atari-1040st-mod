"""Tests for stprobe.py: report parsing and its loss check, picking the intact copy, diff rules,
Degas screenshots to PNG, and the report store.  Run: cd scripts && python3 -m unittest test_stprobe -v"""
import json
import os
import struct
import tempfile
import unittest
import zlib

import stprobe


def finish(lines):
    """A report as STPROBE.TOS writes it: the P lines, then the end line counting them and summing their bytes."""
    body = "".join(line + "\n" for line in lines)
    return body + f"P end lines={len(lines)} sum=${sum(body.encode('ascii')) & 0xFFFFFFFF:08X}\n"


SAMPLE = [
    "P probe.format 1",
    "P probe.level 2",
    "P step rom",
    "P rom.version $0100",
    "P rom.crc32 $D331AF30",
    "P step mem",
    "P mem.phystop $00100000",
    "P sys.hz_200 123456",
    "P speed.cpu_loops 1000",
]


class ParseTest(unittest.TestCase):
    def test_intact_report_gives_keys_steps_and_ok(self):
        r = stprobe.parse_report(finish(SAMPLE))
        self.assertTrue(r["ok"], r["problems"])
        self.assertEqual(r["keys"]["rom.version"], "$0100")
        self.assertEqual(r["keys"]["mem.phystop"], "$00100000")
        self.assertEqual(r["steps"], ["rom", "mem"])
        self.assertEqual(r["last_step"], "mem")
        self.assertNotIn("step", r["keys"])
        self.assertEqual(r["problems"], [])

    def test_changed_byte_fails_the_sum(self):
        text = finish(SAMPLE).replace("$0100", "$0104")
        r = stprobe.parse_report(text)
        self.assertFalse(r["ok"])
        self.assertTrue(any("sum" in p for p in r["problems"]), r["problems"])

    def test_dropped_line_fails_the_count(self):
        text = finish(SAMPLE).replace("P rom.crc32 $D331AF30\n", "")
        r = stprobe.parse_report(text)
        self.assertFalse(r["ok"])
        self.assertTrue(any("lines" in p for p in r["problems"]), r["problems"])

    def test_missing_end_line_keeps_data_and_names_the_last_step(self):
        r = stprobe.parse_report("".join(x + "\n" for x in SAMPLE[:6]))
        self.assertFalse(r["ok"])
        self.assertIn("no end line", " ".join(r["problems"]))
        self.assertEqual(r["keys"]["rom.crc32"], "$D331AF30")
        self.assertEqual(r["last_step"], "mem")

    def test_noise_and_crlf_are_ignored(self):
        text = "runner: loaded\r\n" + finish(SAMPLE).replace("\n", "\r\n") + "trailing debug text\n"
        r = stprobe.parse_report(text)
        self.assertTrue(r["ok"], r["problems"])
        self.assertEqual(r["keys"]["speed.cpu_loops"], "1000")

    def test_value_keeps_inner_spaces(self):
        r = stprobe.parse_report(finish(["P vec.trap1 $00FC1234 rom xbra=GDRV"]))
        self.assertEqual(r["keys"]["vec.trap1"], "$00FC1234 rom xbra=GDRV")

    def test_duplicate_key_is_a_problem(self):
        r = stprobe.parse_report(finish(["P a.b 1", "P a.b 2"]))
        self.assertFalse(r["ok"])
        self.assertIn("duplicate key a.b", " ".join(r["problems"]))


class ChooseTest(unittest.TestCase):
    def test_intact_file_wins_over_debug(self):
        good = finish(SAMPLE)
        choice = stprobe.choose_copy(file_text=good, debug_text=good.replace("$0100", "$0999"))
        self.assertEqual(choice["transport"], "file")
        self.assertFalse(choice["damaged"])
        self.assertEqual(choice["report"]["keys"]["rom.version"], "$0100")

    def test_debug_used_when_file_missing(self):
        choice = stprobe.choose_copy(file_text=None, debug_text=finish(SAMPLE))
        self.assertEqual(choice["transport"], "debug")
        self.assertFalse(choice["damaged"])

    def test_both_broken_keeps_the_fuller_copy_marked_damaged(self):
        partial = "".join(x + "\n" for x in SAMPLE[:4])
        fuller = "".join(x + "\n" for x in SAMPLE)
        choice = stprobe.choose_copy(file_text=partial, debug_text=fuller)
        self.assertTrue(choice["damaged"])
        self.assertEqual(choice["transport"], "debug")
        self.assertIn("speed.cpu_loops", choice["report"]["keys"])

    def test_nothing_at_all(self):
        choice = stprobe.choose_copy(file_text=None, debug_text="")
        self.assertTrue(choice["damaged"])
        self.assertEqual(choice["report"]["keys"], {})


class DiffTest(unittest.TestCase):
    def test_changed_added_removed(self):
        a = {"rom.version": "$0100", "hw.blitter": "no", "drives.D": "100 50 1024"}
        b = {"rom.version": "$0104", "hw.blitter": "no", "cpu.type": "68000"}
        got = {(d["key"], d["kind"]) for d in stprobe.diff_keys(a, b)}
        self.assertEqual(got, {("rom.version", "changed"), ("cpu.type", "added"), ("drives.D", "removed")})

    def test_st_palette_ignores_bit_3(self):
        a = {"video.palette": "$777 $F00 $070", "video.ste_palette": "no"}
        b = {"video.palette": "$F77 $700 $870", "video.ste_palette": "no"}
        self.assertEqual(stprobe.diff_keys(a, b), [])                       # a plain ST has 3 bits per colour
        self.assertEqual(len(stprobe.diff_keys(a, b, all_keys=True)), 1)
        c = {"video.palette": "$777 $F00 $071", "video.ste_palette": "no"}
        self.assertEqual([d["key"] for d in stprobe.diff_keys(a, c)], ["video.palette"])
        ste_a, ste_b = dict(a, **{"video.ste_palette": "yes"}), dict(b, **{"video.ste_palette": "yes"})
        self.assertEqual([d["key"] for d in stprobe.diff_keys(ste_a, ste_b)], ["video.palette"])

    def test_volatile_keys_are_skipped_unless_all(self):
        a = {"sys.hz_200": "100", "sys.frclock": "5", "clock.time": "$1234"}
        b = {"sys.hz_200": "900", "sys.frclock": "50", "clock.time": "$9999"}
        self.assertEqual(stprobe.diff_keys(a, b), [])
        self.assertEqual(len(stprobe.diff_keys(a, b, all_keys=True)), 3)

    def test_measured_values_use_a_five_percent_band(self):
        a = {"speed.cpu_loops": "1000", "video.vbl_per_s": "60", "midi.bytes": "0"}
        self.assertEqual(stprobe.diff_keys(a, {"speed.cpu_loops": "1040", "video.vbl_per_s": "60", "midi.bytes": "0"}), [])
        got = {d["key"] for d in stprobe.diff_keys(a, {"speed.cpu_loops": "1100", "video.vbl_per_s": "50", "midi.bytes": "3"})}
        self.assertEqual(got, {"speed.cpu_loops", "video.vbl_per_s", "midi.bytes"})


def png_pixels(png):
    """(width, height, rows of (r,g,b)) from an 8-bit RGB PNG with filter 0, as degas_to_png writes."""
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    pos, idat, w, h = 8, b"", 0, 0
    while pos < len(png):
        n, kind = struct.unpack(">I4s", png[pos:pos + 8])
        data = png[pos + 8:pos + 8 + n]
        if kind == b"IHDR":
            w, h = struct.unpack(">II", data[:8])
            assert data[8:10] == b"\x08\x02", data[8:10]
        elif kind == b"IDAT":
            idat += data
        pos += 12 + n
    raw = zlib.decompress(idat)
    rows, stride = [], 1 + 3 * w
    for y in range(h):
        line = raw[y * stride:(y + 1) * stride]
        assert line[0] == 0
        rows.append([tuple(line[1 + 3 * x:4 + 3 * x]) for x in range(w)])
    return w, h, rows


def degas(rez, palette, screen):
    return struct.pack(">H16H", rez, *palette) + screen


class DegasTest(unittest.TestCase):
    def test_low_res_planes_and_palette(self):
        palette = [0x000, 0x700, 0x070, 0x007] + [0x777] * 12
        screen = bytearray(32000)
        # first 16-pixel group of row 0: pixel 0 colour 1 (plane 0), pixel 1 colour 2 (plane 1),
        # pixel 2 colour 3 (planes 0+1), pixel 3 colour 15 (all planes)
        planes = [0b1011 << 12, 0b0111 << 12, 0b0001 << 12, 0b0001 << 12]
        screen[0:8] = struct.pack(">4H", *planes)
        w, h, rows = png_pixels(stprobe.degas_to_png(degas(0, palette, bytes(screen))))
        self.assertEqual((w, h), (320, 200))
        self.assertEqual(rows[0][:5], [(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 255), (0, 0, 0)])
        self.assertEqual(rows[199][319], (0, 0, 0))

    def test_mono_high_res(self):
        screen = bytearray(32000)
        screen[0] = 0x80  # pixel 0 of row 0 set
        w, h, rows = png_pixels(stprobe.degas_to_png(degas(2, [0x777] + [0] * 15, bytes(screen))))
        self.assertEqual((w, h), (640, 400))
        self.assertEqual(rows[0][0], (0, 0, 0))
        self.assertEqual(rows[0][1], (255, 255, 255))

    def test_medium_res_rows_are_doubled(self):
        palette = [0x000, 0x777, 0x700, 0x070] + [0] * 12
        screen = bytearray(32000)
        screen[0:4] = struct.pack(">2H", 0x8000, 0x0000)  # pixel 0 colour 1
        w, h, rows = png_pixels(stprobe.degas_to_png(degas(1, palette, bytes(screen))))
        self.assertEqual((w, h), (640, 400))
        self.assertEqual(rows[0][0], (255, 255, 255))
        self.assertEqual(rows[1][0], (255, 255, 255))
        self.assertEqual(rows[0][1], (0, 0, 0))

    def test_wrong_size_is_refused(self):
        with self.assertRaises(ValueError):
            stprobe.degas_to_png(b"\x00\x00" + b"\x00" * 100)


class SummaryTest(unittest.TestCase):
    def test_unmeasured_card_rate_has_no_unit(self):
        doc = {"ok": True, "keys": {"cpu.type": "68000", "speed.cpu_loops": "100", "speed.copy_kbps": "900"}, "meta": {}}
        text = "\n".join(stprobe.summarize(doc))
        self.assertIn("card read not measured", text)
        self.assertNotIn("not measured KB/s", text)

    def test_measured_card_rate_keeps_its_unit(self):
        doc = {"ok": True, "keys": {"speed.card_kbps": "41"}, "meta": {}}
        self.assertIn("card read 41 KB/s", "\n".join(stprobe.summarize(doc)))


class StoreTest(unittest.TestCase):
    def test_save_list_and_resolve(self):
        with tempfile.TemporaryDirectory() as d:
            rep = stprobe.parse_report(finish(SAMPLE))
            p1 = stprobe.save(d, rep, {"source": "hatari-tos100"}, stamp="20261123-120000")
            p2 = stprobe.save(d, rep, {"source": "runner"}, stamp="20261123-130000")
            self.assertEqual(os.path.basename(p1), "20261123-120000-hatari-tos100.json")
            with open(p2) as f:
                saved = json.load(f)
            self.assertEqual(saved["keys"]["rom.version"], "$0100")
            self.assertEqual(saved["meta"]["source"], "runner")
            self.assertIn("P end", saved["raw"][-1])
            self.assertEqual(stprobe.resolve(d, "latest"), p2)
            self.assertEqual(stprobe.resolve(d, "-2"), p1)
            self.assertEqual(stprobe.resolve(d, p1), p1)
            with self.assertRaises(FileNotFoundError):
                stprobe.resolve(d, "-3")

    def test_resolve_by_source_or_stem(self):
        with tempfile.TemporaryDirectory() as d:
            rep = stprobe.parse_report(finish(SAMPLE))
            old = stprobe.save(d, rep, {"source": "hatari-tos100"}, stamp="20261123-110000")
            new = stprobe.save(d, rep, {"source": "hatari-tos100"}, stamp="20261123-120000")
            other = stprobe.save(d, rep, {"source": "runner"}, stamp="20261123-130000")
            self.assertEqual(stprobe.resolve(d, "hatari-tos100"), new)      # a source: its newest report
            self.assertEqual(stprobe.resolve(d, "runner"), other)
            self.assertEqual(stprobe.resolve(d, "20261123-110000-hatari-tos100"), old)   # a stem without .json
            with self.assertRaises(FileNotFoundError):
                stprobe.resolve(d, "tos100")                                 # part of a source is not a source

    def test_source_name_is_made_safe(self):
        with tempfile.TemporaryDirectory() as d:
            p = stprobe.save(d, stprobe.parse_report(finish(SAMPLE)), {"source": "../x y"}, stamp="20261123-120000")
            self.assertEqual(os.path.dirname(p), d)
            self.assertEqual(os.path.basename(p), "20261123-120000-x-y.json")


if __name__ == "__main__":
    unittest.main()
