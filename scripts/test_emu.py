"""Tests of scripts/emu.py without Hatari: .neo decoding, the cell pictures, fifo lines, arguments and exit codes, the
ROM lookup, the run folder, and `emu.py serve` against a fake Hatari (a small Python script that reads the command
fifo and answers screenshot requests like Hatari 2.6.1 does)."""
import base64
import contextlib
import io
import json
import os
import random
import shutil
import signal
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cartemu  # noqa: E402
import emu  # noqa: E402
import stprobe  # noqa: E402
from test_cartemu import FONT, hello, key, synthetic  # noqa: E402
import cartlink  # noqa: E402
from test_cartlink import Reader, dump  # noqa: E402

GREEN, BLACK, WHITE, RED = 0x00FF00, 0x000000, 0xFFFFFF, 0xFF0000
REAL_TOS100 = "/data/retro/roms/tos100-own-1040st-20261025.img"


def run_main(*args, env=None):
    """emu.main(['emu.py', *args]) -> (exit code, [events])"""
    out = io.StringIO()
    with contextlib.redirect_stdout(out), _env(env or {}):
        code = emu.main(["emu.py", *args])
    return code, [json.loads(x) for x in out.getvalue().splitlines() if x.strip()]


@contextlib.contextmanager
def _env(values):
    old = {k: os.environ.get(k) for k in values}
    os.environ.update({k: v for k, v in values.items() if v is not None})
    for k, v in values.items():
        if v is None:
            os.environ.pop(k, None)
    try:
        yield
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def neo(rez, pal, scr):
    head = bytearray(128)
    head[2:4] = rez.to_bytes(2, "big")
    head[4:36] = struct.pack(">16H", *pal)
    return bytes(head) + bytes(scr)


def png_rgb(png):
    """an 8-bit RGB PNG from stprobe._png (filter 0 everywhere) -> raw RGB bytes"""
    pos, idat, w = 8, b"", None
    while pos < len(png):
        n = int.from_bytes(png[pos:pos + 4], "big")
        kind, data = png[pos + 4:pos + 8], png[pos + 8:pos + 8 + n]
        if kind == b"IHDR":
            w = int.from_bytes(data[:4], "big")
        elif kind == b"IDAT":
            idat += data
        pos += 12 + n
    raw = zlib.decompress(idat)
    line = 1 + 3 * w
    return b"".join(raw[i + 1:i + line] for i in range(0, len(raw), line))


class DecodeTest(unittest.TestCase):
    def test_low_known_pixels(self):
        scr = bytearray(32000)
        scr[0] |= 0x80          # (0, 0): plane 0 and plane 2 -> index 5
        scr[4] |= 0x80
        for p in range(4):      # (17, 1): every plane -> index 15; row 1 at 160, group 1 at +8, bit 14
            scr[160 + 8 + 2 * p] |= 0x40
        pal = [0x777] + [0] * 15
        pal[5], pal[15] = 0x700, 0x070
        s = emu.decode_neo(neo(0, pal, scr))
        self.assertEqual((s.rez, s.w, s.h), (0, 320, 200))
        self.assertEqual(s.idx[0], 5)
        self.assertEqual(s.idx[320 + 17], 15)
        self.assertEqual(sum(1 for v in s.idx if v), 2)
        rgb = emu.screen_rgb(s)
        self.assertEqual(len(rgb), 320 * 200 * 3)
        self.assertEqual(rgb[0:3], b"\xff\x00\x00")
        self.assertEqual(rgb[3:6], b"\xff\xff\xff")
        o = (320 + 17) * 3
        self.assertEqual(rgb[o:o + 3], b"\x00\xff\x00")

    def test_medium_known_pixel(self):
        scr = bytearray(32000)
        o = 199 * 160 + 156     # (639, 199): group 39, bit 0 of both planes -> index 3
        scr[o + 1] |= 1
        scr[o + 3] |= 1
        pal = [0x777, 0x700, 0x070, 0x007] + [0] * 12
        s = emu.decode_neo(neo(1, pal, scr))
        self.assertEqual((s.rez, s.w, s.h), (1, 640, 200))
        self.assertEqual(s.idx[199 * 640 + 639], 3)
        self.assertEqual(sum(1 for v in s.idx if v), 1)
        rgb = emu.screen_rgb(s)
        self.assertEqual(rgb[-3:], b"\x00\x00\xff")

    def test_high_polarity(self):
        scr = bytearray(32000)
        scr[0] = 0x80           # (0, 0) set
        white0 = emu.screen_rgb(emu.decode_neo(neo(2, [0x777] + [0] * 15, scr)))
        self.assertEqual(len(white0), 640 * 400 * 3)
        self.assertEqual(white0[0:3], b"\x00\x00\x00")      # palette word 0 = 0x777: index 0 white, set bits black
        self.assertEqual(white0[3:6], b"\xff\xff\xff")
        black0 = emu.screen_rgb(emu.decode_neo(neo(2, [0x000] + [0] * 15, scr)))
        self.assertEqual(black0[0:3], b"\xff\xff\xff")
        self.assertEqual(black0[3:6], b"\x00\x00\x00")

    def test_matches_stprobe_for_every_resolution(self):
        rnd = random.Random(7)
        for rez in (0, 1, 2):
            scr = bytes(rnd.getrandbits(8) for _ in range(32000))
            pal = [rnd.getrandbits(12) & 0x777 for _ in range(16)]
            pal[3] |= 0x808 if rez == 0 else 0          # one STE colour in low: 4-bit channels
            data = neo(rez, pal, scr)
            want = png_rgb(stprobe.degas_to_png(data[2:36] + data[128:], native=True))
            self.assertEqual(emu.screen_rgb(emu.decode_neo(data)), want, f"resolution {rez}")

    def test_refuses_wrong_size_and_resolution(self):
        with self.assertRaises(ValueError):
            emu.decode_neo(b"\0" * 32127)
        with self.assertRaises(ValueError):
            emu.decode_neo(neo(3, [0] * 16, bytes(32000)))


def tiny(w, h, colors, rows):
    """a Screen from rows of index strings"""
    idx = bytes(int(c, 16) for r in rows for c in r)
    assert len(idx) == w * h
    return emu.Screen(0, w, h, idx, colors)


def triplets(data):
    return [struct.unpack("<III", data[i:i + 12]) for i in range(0, len(data), 12)]


class CellsTest(unittest.TestCase):
    def test_braille_exact(self):
        colors = [GREEN, BLACK, WHITE, RED]
        s = tiny(4, 8, colors, [
            "1000",
            "0000",
            "0000",
            "0100",
            "1122",
            "1022",
            "0020",
            "0300",
        ])
        # cell (1, 1) is x 2..3, y 4..7: white 2,2 / 2,2 / 2,0 / 0,0 -> white background, green dots
        cells = triplets(emu.render_cells(s, 2, 2, "braille", {}))
        self.assertEqual(cells, [
            (0x2800 | 0x01 | 0x80, BLACK, GREEN),      # (0,0) and (1,3) black on green
            (0x20, GREEN, GREEN),                      # one colour: a space
            (0x2800 | 0x01 | 0x08 | 0x02 | 0x80, BLACK, GREEN),   # red at (1,7) is nearer black than green
            (0x2800 | 0x20 | 0x40 | 0x80, GREEN, WHITE),
        ])

    def test_braille_samples_thin_lines(self):
        """a one-pixel line survives scaling 8 pixels per dot down: a dot lights when any of its samples is ink"""
        rows = ["0" * 16] * 32
        rows = [r for r in rows]
        rows[13] = "1" * 16
        s = tiny(16, 32, [WHITE, BLACK], rows)
        cells = triplets(emu.render_cells(s, 2, 2, "braille", {}))
        self.assertTrue(all(c[0] != 0x20 for c in cells[:2]), cells)      # the line is in the first cell row
        self.assertTrue(all(c[0] == 0x20 for c in cells[2:]), cells)

    def test_half_exact(self):
        colors = [GREEN, BLACK, WHITE, RED]
        s = tiny(2, 4, colors, ["12", "30", "00", "21"])
        cells = triplets(emu.render_cells(s, 2, 2, "half", {}))
        self.assertEqual(cells, [(0x2580, BLACK, RED), (0x2580, WHITE, GREEN),
                                 (0x2580, GREEN, WHITE), (0x2580, GREEN, BLACK)])

    def test_half_area_average(self):
        s = tiny(4, 4, [BLACK, WHITE], ["0111", "1111", "0000", "0000"])
        cells = triplets(emu.render_cells(s, 2, 1, "half", {}))
        self.assertEqual(cells, [(0x2580, 0xBFBFBF, BLACK), (0x2580, WHITE, BLACK)])

    # the quadrant glyph for each mask (UL 1, UR 2, LL 4, LR 8), written out from the Unicode block elements
    QUAD_GLYPHS = (0x20, 0x2598, 0x259D, 0x2580, 0x2596, 0x258C, 0x259E, 0x259B,
                   0x2597, 0x259A, 0x2590, 0x259C, 0x2584, 0x2599, 0x259F, 0x2588)

    def test_quad_every_mask(self):
        """16 cells of 4 x 2 pixels, cell m showing mask m: a quadrant (2 x 1 pixels, both sampled) holds one black
        pixel when its bit is set. White is the more common colour (a 4 to 4 tie goes to the lower index), so black is
        the foreground, and a quadrant half black is drawn black"""
        top, bottom = "", ""
        for m in range(16):
            top += ("10" if m & 1 else "00") + ("10" if m & 2 else "00")
            bottom += ("10" if m & 4 else "00") + ("10" if m & 8 else "00")
        s = tiny(64, 2, [WHITE, BLACK], [top, bottom])
        cells = triplets(emu.render_cells(s, 16, 1, "quad", {}))
        expected = [(0x20, WHITE, WHITE)] + [(self.QUAD_GLYPHS[m], BLACK, WHITE) for m in range(1, 16)]
        self.assertEqual(cells, expected)
        self.assertEqual([c[0] for c in cells], [0x20, 0x2598, 0x259D, 0x2580, 0x2596, 0x258C, 0x259E, 0x259B,
                                                 0x2597, 0x259A, 0x2590, 0x259C, 0x2584, 0x2599, 0x259F, 0x2588])

    def test_quad_two_colours(self):
        """2 x 2 pixels a cell, one sample a quadrant: the most common colour is the background, the second the
        foreground (equal counts: the lower palette index first), further colours go to the nearer of the two (a tie
        to the foreground); a one-colour cell is a space on that colour"""
        colors = [GREEN, BLACK, WHITE, RED]
        s = tiny(8, 2, colors, ["00231233",
                                "13202133"])
        cells = triplets(emu.render_cells(s, 4, 1, "quad", {}))
        self.assertEqual(cells, [
            (0x2584, BLACK, GREEN),     # green 2, black 1, red 1: black before red by index; red is nearer black
            (0x2590, GREEN, WHITE),     # white 2; green before red by index; red is as near white as green: green
            (0x259E, WHITE, BLACK),     # black 2, white 2: black (index 1) is the background
            (0x20, RED, RED),           # one colour
        ])

    def test_quad_at_least_half(self):
        """4 x 4 pixels a cell, 2 x 2 samples a quadrant: a quadrant is foreground when at least half of its samples
        are; a cell whose quadrants are all less than half foreground is a space on the background"""
        s = tiny(8, 4, [WHITE, BLACK], ["11101010",
                                        "00000000",
                                        "00111010",
                                        "00100000"])
        cells = triplets(emu.render_cells(s, 2, 1, "quad", {}))
        # cell 0: UL 2 of 4, UR 1 of 4, LL 0, LR 3 of 4 -> UL + LR; cell 1: every quadrant 1 of 4 -> none
        self.assertEqual(cells, [(0x259A, BLACK, WHITE), (0x20, WHITE, WHITE)])

    def test_quad_is_the_default(self):
        self.assertEqual(emu.parse_serve([])["style"], "quad")
        self.assertEqual(emu.parse_serve(["--style", "braille"])["style"], "braille")
        self.assertEqual(emu.parse_serve(["--style", "half"])["style"], "half")
        with self.assertRaises(emu.EmuError) as e:
            emu.parse_serve(["--style", "sextant"])
        self.assertIn("quad, braille or half", str(e.exception))

    def test_pairs_bounded(self):
        colors = [((i * 37) % 256) << 16 | ((i * 91) % 256) << 8 | ((i * 53) % 256) for i in range(256)]
        rnd = random.Random(3)
        rows = ["".join("%02x" % rnd.randrange(256) for _ in range(64)) for _ in range(64)]
        idx = b"".join(bytes.fromhex(r) for r in rows)
        s = emu.Screen(0, 64, 64, idx, colors)
        raw = triplets(emu.render_cells(s, 64, 32, "half", {}, max_pairs=10 ** 9))
        self.assertGreater(len({c[1:] for c in raw}), 1024)          # the picture needs bounding
        cells = triplets(emu.render_cells(s, 64, 32, "half", {}))
        self.assertEqual(len(cells), 64 * 32)
        self.assertLessEqual(len({c[1:] for c in cells}), 1024)
        raw = triplets(emu.render_cells(s, 64, 32, "quad", {}, max_pairs=10 ** 9))
        self.assertGreater(len({c[1:] for c in raw}), 1024)          # quad needs bounding here too
        cells = triplets(emu.render_cells(s, 64, 32, "quad", {}))
        self.assertEqual(len(cells), 64 * 32)
        self.assertLessEqual(len({c[1:] for c in cells}), 1024)
        self.assertEqual([c[0] for c in cells], [c[0] for c in raw])  # bounding changes colours, never glyphs

    def test_sizes_for_every_resolution(self):
        for rez in (0, 1, 2):
            s = emu.decode_neo(neo(rez, [0x777] + [0x123] * 15, bytes(range(256)) * 125))
            for style in ("quad", "braille", "half"):
                data = emu.render_cells(s, 80, 30, style, {})
                self.assertEqual(len(data), 80 * 30 * 12)

    def test_cache_follows_palette(self):
        cache = {}
        a = emu.Screen(0, 2, 4, bytes(8), [GREEN])
        b = emu.Screen(0, 2, 4, bytes(8), [RED])
        self.assertEqual(triplets(emu.render_cells(a, 1, 1, "braille", cache)), [(0x20, GREEN, GREEN)])
        self.assertEqual(triplets(emu.render_cells(b, 1, 1, "braille", cache)), [(0x20, RED, RED)])


class FifoLinesTest(unittest.TestCase):
    def test_scancodes_are_hex(self):
        self.assertEqual(emu.key_group(0x02, "d"), ["hatari-event keydown 0x02"])
        self.assertEqual(emu.key_group(0x1E, "u"), ["hatari-event keyup 0x1e"])

    def test_tap_chord(self):
        self.assertEqual(emu.tap_group(0x10, "as"), [
            "hatari-event keydown 0x2a", "hatari-event keydown 0x38",
            "hatari-event keypress 0x10",
            "hatari-event keyup 0x38", "hatari-event keyup 0x2a"])
        self.assertEqual(emu.tap_group(0x39, ""), ["hatari-event keypress 0x39"])

    def test_type_plan_us(self):
        groups = emu.type_groups("aA;\n", emu.US_KEYMAP)
        self.assertEqual(groups, [
            ["hatari-event keypress 0x1e"],
            ["hatari-event keydown 0x2a", "hatari-event keypress 0x1e", "hatari-event keyup 0x2a"],
            ["hatari-event keypress 0x27"],
            ["hatari-event keypress 0x1c"]])

    def test_type_plan_machine_table(self):
        table = {"\n": [0x1C, ""], "z": [0x15, ""], "Z": [0x15, "s"]}           # a German layout's z
        self.assertEqual(emu.type_groups("zZ", table), [
            ["hatari-event keypress 0x15"],
            ["hatari-event keydown 0x2a", "hatari-event keypress 0x15", "hatari-event keyup 0x2a"]])

    def test_type_refuses_unknown_character(self):
        with self.assertRaisesRegex(ValueError, "'€'"):
            emu.type_groups("a€", emu.US_KEYMAP)

    def test_line_check(self):
        self.assertTrue(emu.KEY_LINE.fullmatch("hatari-event keypress 0x1e"))
        self.assertFalse(emu.KEY_LINE.fullmatch("hatari-shortcut quit"))
        self.assertFalse(emu.KEY_LINE.fullmatch("hatari-event keypress 2"))

    def test_pacing(self):
        # Hatari 2.6.1 drops some fifo writes that come closer than a frame (measured: 8 % at 20 ms, none at 40 ms)
        self.assertEqual(emu.FIFO_GAP_S, 0.04)
        self.assertEqual(emu.KEY_PACE_S, emu.FIFO_GAP_S)


class CartQueueTest(unittest.TestCase):
    def test_cartridge_answer_goes_ahead_of_queued_lines(self):
        o = emu.parse_serve([])
        o.update(acc=None, rom="/r.img", rom_crc="0", tos="1.00")
        s = emu.Serve(o, None)
        written = []
        s.fifo_write = lambda data: written.append(data) or True
        s.send("hatari-debug screenshot /x/frame.neo")
        s.keyq.append((["hatari-event keypress 0x22"], {"client": None, "left": 2, "n": 2}))
        s.cart_send("hatari-debug parse /x/cart-ans-1.ini", due=0.0)
        s.flush(1.0)
        self.assertEqual(written[0].split("\n"), ["hatari-debug parse /x/cart-ans-1.ini", "hatari-event keypress 0x22",
                                                  "hatari-debug screenshot /x/frame.neo"])

    def test_a_late_answer_waits_for_its_time(self):
        o = emu.parse_serve([])
        o.update(acc=None, rom="/r.img", rom_crc="0", tos="1.00")
        s = emu.Serve(o, None)
        written = []
        s.fifo_write = lambda data: written.append(data) or True
        s.cart_send("hatari-debug parse /x/cart-ans-1.ini", due=5.0)
        s.flush(4.9)
        self.assertEqual(written, [])
        s.flush(5.0)
        self.assertEqual(written, ["hatari-debug parse /x/cart-ans-1.ini"])


class CartAnswerTest(unittest.TestCase):
    """Serve's side of the emulated cartridge without Hatari: frames are handed to on_cart_line as the link would
    return them, the fifo is a list. Guarantee tested here: cartridge writes reach Hatari in the order the cartridge
    made them (answers and the countdown's redraws alike), each once due, so a later write never overtakes an earlier
    answer and only answers touch the token and seed cells."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="emu-cart-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def serve(self, latency_ms=0, mute=None, mute_count=None):
        args = ["--cart", "devops", "--cart-latency", str(latency_ms)] + (["--cart-mute", str(mute)] if mute else [])
        args += ["--cart-mute-count", str(mute_count)] if mute_count else []
        o = emu.parse_serve(args)
        o.update(acc=None, rom="/r.img", rom_crc="0", tos="1.00", card=os.path.join(self.tmp, "card"),
                 cart_rom=synthetic(), font=FONT)
        s = emu.Serve(o, None)
        s.run = self.tmp
        s.start_cart()
        self.addCleanup(s.cart_img.close)
        self.addCleanup(s.cart_log.close)
        self.frames = []
        s.link.feed = lambda line: self.frames.pop(0) if line == "frame" else None
        self.written = []
        s.fifo_write = lambda data: self.written.append(data) or True
        return s

    def give(self, s, *commands):
        for c in commands:
            self.frames.append(c)
            s.on_cart_line("frame")

    def answers(self):
        """[(ini path, its lines)] for every parse line written to the fifo, in order"""
        out = []
        for data in self.written:
            for line in data.split("\n"):
                path = line.split("hatari-debug parse ", 1)[1]
                with open(path) as f:
                    out.append((path, f.read().split("\n")[:-1]))
        return out

    @staticmethod
    def lock(token):
        return cartemu.Command("gemdrive-ram", False, 0x0403, 0, {"d0": 0x403, "d1": 0, "d3": 0, "d4": 0, "d5": 0,
                                                                  "d6": 0, "a4": 0}, None, token)

    def image(self):
        with open(os.path.join(self.tmp, "cart.img"), "rb") as f:
            return f.read()

    def test_two_answers_from_two_code_copies_keep_order_and_tokens(self):
        s = self.serve(latency_ms=500)
        t0 = time.monotonic()
        self.give(s, hello(token=0xA1A1A1A1), self.lock(0xB2B2B2B2))
        s.flush(t0 + 0.2)
        self.assertEqual(self.written, [], "nothing before the latency has passed")
        s.flush(time.monotonic() + 0.6)
        got = self.answers()
        self.assertEqual(len(got), 2)
        self.assertLess(int(got[0][0].rsplit("-", 1)[1].split(".")[0]), int(got[1][0].rsplit("-", 1)[1].split(".")[0]))
        self.assertEqual(got[0][1][-1], "w l $fa2804 $a1a1a1a1")       # each ends with its own token, last (P 2.4)
        self.assertEqual(got[1][1][-1], "w l $fa2804 $b2b2b2b2")
        self.assertIn("w l $fa2848 $1", got[1][1])                     # the lock, slot 14
        self.assertEqual(s.cart_info()["commands"], 2)

    def test_a_countdown_redraw_waits_behind_an_answer_not_yet_due(self):
        s = self.serve(latency_ms=500)
        t0 = time.monotonic()
        s.cart._start = t0 - 1.5                                       # the countdown is at 19 s
        self.give(s, hello(token=0xC3C3C3C3))
        s.cart_poll(t0 + 0.1)                                          # 18 s: a redraw of the strip
        s.flush(t0 + 0.2)
        self.assertEqual(self.written, [], "the redraw does not go ahead of the answer")
        s.flush(time.monotonic() + 0.6)
        got = self.answers()
        self.assertEqual(len(self.written), 1, "both in one fifo write")
        self.assertEqual(len(got), 2)
        self.assertEqual(got[0][1][-1], "w l $fa2804 $c3c3c3c3")
        redraw = got[1][1]
        self.assertTrue(redraw and all(line.startswith("loadbin ") for line in redraw), redraw)
        self.assertFalse([l for l in redraw if "$fa2804" in l or "$fa2808" in l], "a redraw never acknowledges")
        self.assertEqual(s.cartq, [])

    def test_a_repeated_frame_is_applied_counted_and_answered_once(self):
        s = self.serve(latency_ms=500)
        self.give(s, hello(token=0xD4D4D4D4))
        v = key(ord("v"), 0x2F, token=0xE5E5E5E5)
        self.give(s, v, v, v)
        self.assertEqual(s.cart_info()["commands"], 2)
        s.flush(time.monotonic() + 0.6)
        got = self.answers()
        self.assertEqual(len(got), 2)
        self.assertEqual(got[1][1][-1], "w l $fa2804 $e5e5e5e5")
        self.assertEqual(s.cart._hook, 1, "toggled once")
        log = [json.loads(l) for l in open(os.path.join(self.tmp, "cart.log"))]
        self.assertEqual([(e["n"], e["dup"]) for e in log], [(1, False), (2, False), (2, True), (2, True)])

    def test_a_muted_frame_is_not_a_repeat_so_its_retry_is_answered(self):
        s = self.serve(mute=1)
        h = hello(token=0xF6F6F6F6)
        self.give(s, h, h)
        s.flush(time.monotonic() + 0.1)
        got = self.answers()
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0][1][-1], "w l $fa2804 $f6f6f6f6")
        self.assertEqual(s.cart_info()["commands"], 2)

    def test_a_mute_count_silences_the_retries_too(self):
        """--cart-mute 1 --cart-mute-count 3: the command and its next two retries go unanswered (each retry is a frame
        of its own, not a repeat, as above), the fourth frame is answered; the log marks all four"""
        s = self.serve(mute=1, mute_count=3)
        self.assertEqual(s.cart_info()["muted"], [1, 2, 3])
        h = hello(token=0xF6F6F6F6)
        self.give(s, h, h, h)
        s.flush(time.monotonic() + 0.1)
        self.assertEqual(self.answers(), [])
        self.give(s, h)
        s.flush(time.monotonic() + 0.1)
        got = self.answers()
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0][1][-1], "w l $fa2804 $f6f6f6f6")
        log = [json.loads(l) for l in open(os.path.join(self.tmp, "cart.log"))]
        self.assertEqual([(e["n"], e["muted"], e["dup"]) for e in log],
                         [(1, True, False), (2, True, False), (3, True, False), (4, False, False)])

    def test_cart_img_follows_every_write(self):
        """Hatari reloads cart.img on a cold reset (observed): the file holds what the RP holds"""
        s = self.serve(latency_ms=500)
        self.assertEqual(struct.unpack_from(">I", self.image(), 0x2800)[0], 0)
        self.give(s, hello(token=0x17171717), key(ord("g"), 0x22, token=0x28282828))
        img = self.image()                                             # at once, before the answers are due
        self.assertEqual(struct.unpack_from(">I", img, 0x2800)[0], 4)
        self.assertEqual(struct.unpack_from(">I", img, 0x2838)[0], 0xF4000)
        self.assertEqual(struct.unpack_from(">I", img, 0x2804)[0], 0x28282828)
        self.assertEqual(img[0xE0C0:0xE0C0 + 8000], cartemu.Cartridge._swapped(s.cart._fb))
        self.assertEqual(len(img), cartemu.IMAGE_SIZE)

    def test_cart_log_is_capped(self):
        """cart.log is rotated once it reaches emu.CART_LOG_MAX bytes: the line that crosses the cap is the last of the
        file, which becomes cart.log.1 (an older .1 is dropped); no line is lost from the two files"""
        self.addCleanup(setattr, emu, "CART_LOG_MAX", emu.CART_LOG_MAX)
        emu.CART_LOG_MAX = 3000
        s = self.serve()
        for i in range(100):
            self.give(s, self.lock(0x50000000 + i))
        log = os.path.join(self.tmp, "cart.log")
        sizes = [os.path.getsize(p) for p in (log, log + ".1")]
        self.assertFalse(os.path.exists(log + ".2"))
        line = max(len(l) for p in (log, log + ".1") for l in open(p, "rb"))
        self.assertLess(sizes[0], 3000, "the current file is under the cap")
        self.assertGreaterEqual(sizes[1], 3000)
        self.assertLess(sizes[1], 3000 + line, "rotated as soon as it reached the cap")
        ns = [json.loads(l)["n"] for p in (log + ".1", log) for l in open(p)]
        self.assertEqual(ns, list(range(ns[0], 101)), "the newest lines, in order, none missing")
        self.assertLess(ns[0], 100 - 3000 // line)

    def test_cart_log_shows_a_write_frames_bytes(self):
        """a write frame's log line carries its length and its first 32 bytes in hex, so a path string can be read
        there"""
        s = self.serve()
        buf = b"D:\\REMOTE\\CHECK.IN" + bytes(256 - 18)
        c = cartemu.Command("gemdrive-ram", True, 0x043D, 256, {"d0": 0x43D, "d1": 0, "d3": 0, "d4": 0, "d5": 0,
                                                                "d6": 256, "a4": 0x1000}, buf, 0x61616161)
        self.give(s, c)
        e = [json.loads(l) for l in open(os.path.join(self.tmp, "cart.log"))][-1]
        self.assertEqual((e["cmd"], e["write"], e["size"]), ("0x043d", True, 256))
        self.assertEqual(e["buf"], buf[:32].hex())


class CartHoldTest(unittest.TestCase):
    """Serve with the real link: Hatari's output lines go through cartlink.Link, Hatari's side of the hold fifo is a
    reader thread. Guarantee tested here (task 3b): with no --cart-latency, the answer reaches the ST while the ST is
    still held at the wait loop that completed the command, so no emulated time passes between the command and its
    answer (the ST's interrupts would otherwise run on the caller's stack inside GEMDRIVE's wait loop, which overwrote
    TOS 1.04's AUTO basepage); a latency, a mute or a repeat releases the ST at once and the old fifo path applies."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="emu-hold-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def serve(self, latency_ms=0, mute=None):
        args = ["--cart", "devops", "--cart-latency", str(latency_ms)] + (["--cart-mute", str(mute)] if mute else [])
        o = emu.parse_serve(args)
        o.update(acc=None, rom="/r.img", rom_crc="0", tos="1.00", card=os.path.join(self.tmp, "card"),
                 cart_rom=synthetic(), font=FONT)
        s = emu.Serve(o, None)
        s.run = self.tmp
        s.start_cart()
        self.addCleanup(s.cart_img.close)
        self.addCleanup(s.cart_log.close)
        self.written = []
        s.fifo_write = lambda data: self.written.append(data) or True
        self.events = []
        s.say = lambda ev, **kw: self.events.append((ev, kw))
        return s

    def lock(self, s, token):
        """the dumps Hatari prints for one REENTRY_LOCK from the GEMDRIVE RAM copy; -> the reader that took the
        release"""
        g = [x for x in s.o["cart_rom"][1].sites if x.copy == "gemdrive-ram"][0]
        send = dump(g.send, [0x403, 0, 0, 0x3774, 0, 0, 0, 0xFFFF], disasm="move.l $00fa2808 [12340004],d2")
        wait = dump(g.wait[0], [0, 0, token, 0, 0, 0, 0, 0x6FFFF])
        reader = Reader(os.path.join(self.tmp, cartlink.HOLD))
        for line in send + wait:
            s.on_cart_line(line)
        reader.join(5)
        self.assertFalse(reader.is_alive(), "the ST was released")
        return reader

    def test_the_answer_reaches_the_st_while_it_is_held(self):
        s = self.serve()
        r = self.lock(s, 0x12340004)
        lines = r.data.decode().splitlines()
        self.assertEqual(len(lines), 1, lines)
        self.assertTrue(lines[0].startswith("parse ") and lines[0].endswith(".ini"), lines)
        with open(lines[0].split(" ", 1)[1]) as f:
            body = f.read().splitlines()
        self.assertIn("w l $fa2848 $1", body)                         # the lock, slot 14
        self.assertEqual(body[-1], "w l $fa2804 $12340004")           # acknowledged last (P 2.4)
        s.flush(time.monotonic() + 1)
        self.assertEqual(self.written, [], "nothing more through the fifo")
        self.assertEqual(s.cartq, [])
        self.assertEqual(self.events, [])

    def test_answers_made_before_the_hold_go_first(self):
        s = self.serve()
        s.cart._start = time.monotonic() - 1.5                        # the countdown is at 19 s
        s.cart_poll(time.monotonic())                                 # a redraw, queued for the fifo
        self.assertEqual(len(s.cartq), 1)
        r = self.lock(s, 0x12340004)
        lines = r.data.decode().splitlines()
        self.assertEqual(len(lines), 2, "the redraw, then the answer")
        with open(lines[1].split(" ", 1)[1]) as f:
            self.assertEqual(f.read().splitlines()[-1], "w l $fa2804 $12340004")
        self.assertEqual(s.cartq, [])

    def test_a_latency_releases_the_st_at_once_and_answers_through_the_fifo_later(self):
        s = self.serve(latency_ms=300)
        r = self.lock(s, 0x12340004)
        self.assertEqual(r.data, b"", "released unanswered")
        s.flush(time.monotonic() + 1)
        self.assertEqual(len(self.written), 1)
        self.assertTrue(self.written[0].startswith("hatari-debug parse "))

    def test_a_muted_command_releases_the_st_unanswered(self):
        s = self.serve(mute=1)
        r = self.lock(s, 0x12340004)
        self.assertEqual(r.data, b"")
        s.flush(time.monotonic() + 1)
        self.assertEqual(self.written, [])

    def test_a_release_nobody_reads_is_reported_and_the_answer_goes_through_the_fifo(self):
        s = self.serve()
        s.link.release_timeout = 0.2
        g = [x for x in s.o["cart_rom"][1].sites if x.copy == "gemdrive-ram"][0]
        for line in (dump(g.send, [0x403, 0, 0, 0x3774, 0, 0, 0, 0xFFFF]) +
                     dump(g.wait[0], [0, 0, 0x12340004, 0, 0, 0, 0, 0x6FFFF])):
            s.on_cart_line(line)
        self.assertEqual([e for e, kw in self.events if e == "cart" and kw.get("state") == "error"], ["cart"])
        s.flush(time.monotonic() + 1)
        self.assertEqual(len(self.written), 1, "the answer is not lost")

    def test_a_release_that_fails_with_an_os_error_is_reported_and_the_answer_goes_through_the_fifo(self):
        """M3-3: the link's release can fail with an OSError of its own (here its os.stat of a hold fifo that is
        gone); it is reported as a CartError is, and the answer stays queued for the command fifo"""
        s = self.serve()
        os.remove(os.path.join(self.tmp, cartlink.HOLD))
        g = [x for x in s.o["cart_rom"][1].sites if x.copy == "gemdrive-ram"][0]
        for line in (dump(g.send, [0x403, 0, 0, 0x3774, 0, 0, 0, 0xFFFF]) +
                     dump(g.wait[0], [0, 0, 0x12340004, 0, 0, 0, 0, 0x6FFFF])):
            s.on_cart_line(line)
        errors = [kw.get("error", "") for e, kw in self.events if e == "cart" and kw.get("state") == "error"]
        self.assertEqual(len(errors), 1, self.events)
        self.assertRegex(errors[0], r"^FileNotFoundError: .*cart-hold.*; 1 answer\(s\) go through the command fifo "
                                    r"instead$")
        s.flush(time.monotonic() + 1)
        self.assertEqual(len(self.written), 1, "the answer is not lost")


class CartRunnerOpTest(unittest.TestCase):
    """Lead ruling 24: the runner op forwards a request to Cartridge.runner_post inside serve's own loop and replies
    with what it answers; the writes it leaves for the ST go out at once through the fifo; a request the interface
    answers only once the ST's frame came (meminfo here) is replied to when that frame is in."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="emu-runner-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def serve(self, cart=True):
        o = emu.parse_serve(["--cart", "devops"] if cart else [])
        o.update(acc=None, rom="/r.img", rom_crc="0", tos="1.00", card=os.path.join(self.tmp, "card"),
                 cart_rom=synthetic(), font=FONT)
        s = emu.Serve(o, None)
        s.run = self.tmp
        self.replies = []
        s.reply = lambda c, obj: self.replies.append((c, obj))
        if not cart:
            return s
        s.start_cart()
        self.addCleanup(s.cart_img.close)
        self.addCleanup(s.cart_log.close)
        self.frames = []
        s.link.feed = lambda line: self.frames.pop(0) if line == "frame" else None
        self.written = []
        s.fifo_write = lambda data: self.written.append(data) or True
        return s

    def give(self, s, c):
        self.frames.append(c)
        s.on_cart_line("frame")

    def fifo_lines(self):
        out = []
        for data in self.written:
            for line in data.split("\n"):
                with open(line.split("hatari-debug parse ", 1)[1]) as f:
                    out += f.read().split("\n")[:-1]
        return out

    def test_runner_op_forwards_a_request_and_its_writes_go_out(self):
        s = self.serve()
        s.handle("c1", {"op": "runner", "request": "state"})
        c, r = self.replies[-1]
        self.assertEqual((c, r["ok"], r["request"], r["status"], r["body"]["active"]), ("c1", True, "state", 200, False))
        s.handle("c2", {"op": "runner", "request": "run", "args": {"path": "/X.TOS"}})
        self.assertEqual((self.replies[-1][1]["status"], self.replies[-1][1]["body"]["code"]), (409, "runner_inactive"))
        os.makedirs(os.path.join(self.tmp, "card"), exist_ok=True)
        with open(os.path.join(self.tmp, "card", "X.TOS"), "wb") as f:
            f.write(b"\x60\x1a")
        self.give(s, hello(token=0x10101010))
        self.give(s, key(ord("u"), 0x16, token=0x20202020))
        self.assertEqual(s.cart.mode, "runner")
        s.flush(time.monotonic() + 1)
        self.written.clear()
        s.handle("c3", {"op": "runner", "request": "run", "args": {"path": "/X.TOS", "cmdline": "hi"}})
        self.assertEqual(self.replies[-1], ("c3", {"ok": True, "request": "run", "status": 202,
                                                   "body": {"ok": True, "accepted": True}, "headers": {}}))
        s.flush(time.monotonic() + 2)                                  # past the fifo gap the first flush left
        lines = self.fifo_lines()
        self.assertEqual(lines[-1], "w l $fa2800 $502", "the cells, then the sentinel, at once (P 5.2)")
        self.assertTrue(any(l.startswith("loadbin ") and l.endswith("$fa4300") for l in lines), lines)

    def test_a_waiting_request_is_replied_to_when_its_frame_is_in(self):
        s = self.serve()
        self.give(s, hello(token=0x10101010))
        self.give(s, key(ord("u"), 0x16, token=0x20202020))
        s.handle("c1", {"op": "runner", "request": "meminfo"})
        self.assertEqual(self.replies, [], "no reply before the ST's frame")
        s.runner_replies()
        self.assertEqual(self.replies, [])
        done = cartemu.Command("runner-ram", True, 0x0586, 24, {"d0": 0x586, "d1": 0, "d3": 0, "d4": 0, "d5": 0,
                                                                "d6": 24, "a4": 0},
                               struct.pack(">IIIIIHH", 0xA000, 0xF4000, 0x100000, 0xF8000, 0, 512, 512), 0x30303030)
        self.give(s, done)
        s.runner_replies()
        c, r = self.replies[-1]
        self.assertEqual((c, r["status"], r["body"]["phystop"], r["body"]["bank0_kb"]), ("c1", 200, 0x100000, 512))
        self.assertEqual(s.runner_waits, [])

    def test_adv_load_data_is_base64_and_bad_requests_are_refused(self):
        s = self.serve()
        s.handle("c1", {"op": "runner", "request": "adv/load", "args": {"address": "0x1000"},
                        "data": base64.b64encode(b"ab").decode()})
        self.assertEqual(self.replies[-1][1]["body"]["code"], "runner_inactive")
        for req in ({"op": "runner"}, {"op": "runner", "request": 5}, {"op": "runner", "request": "run", "args": []},
                    {"op": "runner", "request": "run", "args": {"request": "x"}},
                    {"op": "runner", "request": "adv/load", "data": "!!not base64"}):
            with self.assertRaises(emu.EmuError, msg=req) as cm:
                s.handle("c", req)
            self.assertEqual(cm.exception.code, emu.BAD_ARGS, req)
        with self.assertRaises(emu.EmuError) as cm:
            self.serve(cart=False).handle("c", {"op": "runner", "request": "state"})
        self.assertEqual(cm.exception.code, emu.REFUSED)
        self.assertIn("--cart", str(cm.exception))

    def test_runner_verb_arguments(self):
        self.assertEqual(emu.runner_fields(["load", "path=/A B.TOS", "cmdline=x=y"]),
                         ("load", {"path": "/A B.TOS", "cmdline": "x=y"}, None))
        data = os.path.join(self.tmp, "blob.bin")
        with open(data, "wb") as f:
            f.write(b"\x00\xff")
        self.assertEqual(emu.runner_fields(["adv/load", "address=0x1000", "--data", data]),
                         ("adv/load", {"address": "0x1000"}, base64.b64encode(b"\x00\xff").decode()))
        for bad in ([], ["run", "path"], ["run", "=x"], ["adv/load", "--data", os.path.join(self.tmp, "none")],
                    ["run", "--data"]):
            with self.assertRaises(emu.EmuError, msg=bad) as cm:
                emu.runner_fields(bad)
            self.assertEqual(cm.exception.code, emu.BAD_ARGS, bad)


class ArgsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="emu-args-")
        self.env = {"ATARI_HOME": self.tmp, "ATARI_EMU_FRAMES": os.path.join(self.tmp, "frames")}

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_usage(self):
        self.assertEqual(run_main(env=self.env)[0], 4)
        code, ev = run_main("bogus", env=self.env)
        self.assertEqual(code, 4)

    def test_bad_verb_arguments(self):
        for args in (("key", "zz", "d"), ("key", "1e"), ("key", "1e", "x"), ("tap", "123"), ("tap", "1e", "--mods", "x"),
                     ("view", "--cols", "19"), ("view", "--rows", "129"), ("view", "--style", "ascii"),
                     ("move", "1"), ("click", "1", "2", "--button", "middle"), ("drag", "1", "2", "3"),
                     ("insert",), ("eject", "--drive", "c"), ("reset", "--hot"), ("type",),
                     ("runner",), ("runner", "run", "path"),
                     ("serve", "--fps", "0"), ("serve", "--fps", "16"), ("serve", "--mem", "3"),
                     ("serve", "--monitor", "tv"), ("serve", "--boot", "floppy"), ("serve", "--style", "x"),
                     ("serve", "--cols", "300"), ("serve", "--frobnicate")):
            code, ev = run_main(*args, env=self.env)
            self.assertEqual(code, 4, args)
            self.assertEqual(ev[-1]["ev"], "error", args)

    def test_not_running(self):
        img = os.path.join(self.tmp, "x.st")
        with open(img, "wb") as f:
            f.write(bytes(737280))
        for args in (("key", "1e", "d"), ("tap", "1e"), ("type", "hi"), ("move", "1", "2"), ("shot",),
                     ("insert", img), ("eject",), ("reset",), ("view", "--cols", "40"), ("stop",),
                     ("runner", "state")):
            code, ev = run_main(*args, env=self.env)
            self.assertEqual(code, 2, args)
            self.assertIn("no emulator is running", ev[-1]["error"], args)
        code, ev = run_main("status", env=self.env)
        self.assertEqual((code, ev[-1]["ev"], ev[-1]["running"]), (0, "emu_status", False))

    def test_serve_refuses_cart_with_hd_boot(self):
        code, ev = run_main("serve", "--cart", "devops", "--boot", "hd", env=self.env)
        self.assertEqual(code, 4)
        self.assertIn("A:", ev[-1]["error"])
        self.assertIn("--boot hd", ev[-1]["error"])

    def test_serve_refuses_cart_with_more_than_1_mb(self):
        for mem in ("2", "4"):
            code, ev = run_main("serve", "--cart", "devops", "--mem", mem, env=self.env)
            self.assertEqual(code, 4, mem)
            self.assertIn("1 MB", ev[-1]["error"])
            self.assertIn("breakpoint", ev[-1]["error"])

    def test_cart_options(self):
        r = emu.parse_serve(["--cart", "devops"])
        self.assertEqual((r["cart"], r["boot"], r["mem"], r["cart_latency"], r["cart_mute"]), ("devops", "floppy", 1, 0, []))
        r = emu.parse_serve(["--cart", "devops", "--boot", "floppy", "--cart-latency", "150", "--cart-mute", "3"])
        self.assertEqual((r["boot"], r["cart_latency"], r["cart_mute"]), ("floppy", 150, [3]))
        r = emu.parse_serve(["--cart", "devops", "--cart-mute", "3", "--cart-mute-count", "4"])
        self.assertEqual(r["cart_mute"], [3, 4, 5, 6])
        r = emu.parse_serve(["--cart", "devops", "--cart-mute", "7", "--cart-mute-count", "1000"])
        self.assertEqual(r["cart_mute"], list(range(7, 1007)))
        self.assertIsNone(emu.parse_serve([])["cart"])
        for args in (("--cart", "booster"), ("--cart-latency", "10"), ("--cart-mute", "1"),
                     ("--cart", "devops", "--cart-latency", "-1"), ("--cart", "devops", "--cart-latency", "10001"),
                     ("--cart", "devops", "--cart-mute", "0"), ("--cart-mute-count", "2"),
                     ("--cart", "devops", "--cart-mute-count", "2"),
                     ("--cart", "devops", "--cart-mute", "1", "--cart-mute-count", "0"),
                     ("--cart", "devops", "--cart-mute", "1", "--cart-mute-count", "1001")):
            with self.assertRaises(emu.EmuError, msg=args) as cm:
                emu.parse_serve(list(args))
            self.assertEqual(cm.exception.code, 4, args)

    def test_unknown_image_type(self):
        p = os.path.join(self.tmp, "x.txt")
        open(p, "w").write("x")
        code, ev = run_main("serve", "--image", p, env=self.env)
        self.assertEqual(code, 4)
        self.assertIn(".st", ev[-1]["error"])


def write_rom(path, version, font=False):
    """a stand-in TOS image: the version word; with font, also an 8x8 system font header and a made-up font (each
    glyph seven rows of its character code), so that a cartridge can draw its setup screen"""
    data = bytearray(196608)
    data[2:4] = version.to_bytes(2, "big")
    if font:
        struct.pack_into(">I", data, 8, 0xFC0000)
        struct.pack_into(">hh", data, 0x1000, 1, 9)
        data[0x1004:0x1004 + 15] = b"8x8 system font"
        struct.pack_into(">hh", data, 0x1000 + 36, 0, 255)
        struct.pack_into(">IIIhh", data, 0x1000 + 68, 0, 0, 0xFC2000, 256, 8)
        for c in range(256):
            for r in range(7):
                data[0x2000 + r * 256 + c] = c
    with open(path, "wb") as f:
        f.write(data)


REAL_CART = next((p for p in (os.path.join(os.environ.get("ATARI_HOME") or "/data/retro", "cart", "devops.rom"),
                              "/data/retro/cart/devops.rom") if os.path.isfile(p)), None)


class RomTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="emu-rom-")
        self.roms = os.path.join(self.tmp, "roms")
        os.makedirs(self.roms)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_by_version_word_first_by_name(self):
        write_rom(os.path.join(self.roms, "b.img"), 0x0100)
        write_rom(os.path.join(self.roms, "a.img"), 0x0100)
        write_rom(os.path.join(self.roms, "c.img"), 0x0104)
        self.assertEqual(emu.find_rom("1.00", self.tmp)[:2], (os.path.join(self.roms, "a.img"), "1.00"))
        self.assertEqual(emu.find_rom("1.04", self.tmp)[:2], (os.path.join(self.roms, "c.img"), "1.04"))

    @unittest.skipUnless(os.path.isfile(REAL_TOS100), "Marc's TOS 1.00 dump is not on this host")
    def test_prefers_marcs_tos100(self):
        write_rom(os.path.join(self.roms, "a.img"), 0x0100)
        shutil.copy(REAL_TOS100, os.path.join(self.roms, "z.img"))
        path, version, crc = emu.find_rom("1.00", self.tmp)
        self.assertEqual((path, version, crc), (os.path.join(self.roms, "z.img"), "1.00", "d331af30"))

    def test_path_and_missing(self):
        p = os.path.join(self.tmp, "mine.rom")
        write_rom(p, 0x0104)
        self.assertEqual(emu.find_rom(p, self.tmp)[:2], (p, "1.04"))
        with self.assertRaises(emu.EmuError) as e:
            emu.find_rom("1.04", os.path.join(self.tmp, "nowhere"))
        self.assertEqual(e.exception.code, 5)
        self.assertIn("1.04", str(e.exception))
        with self.assertRaises(emu.EmuError) as e:
            emu.find_rom(os.path.join(self.tmp, "absent.img"), self.tmp)
        self.assertEqual(e.exception.code, 5)


class LayoutTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="emu-layout-")
        self.tools = os.path.join(self.tmp, "tools")
        os.makedirs(self.tools)
        with open(os.path.join(self.tools, "REMOTE.ACC"), "wb") as f:
            f.write(b"ACC!")
        self.img = os.path.join(self.tmp, "disk one.st")
        with open(self.img, "wb") as f:
            f.write(bytes(737280))

    def tearDown(self):
        for root, dirs, files in os.walk(self.tmp):
            for n in files:
                os.chmod(os.path.join(root, n), 0o600)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_desk_puts_the_given_desktop_inf_on_c_and_the_next_start_without_it_gets_the_mod_s_again(self):
        run = os.path.join(self.tmp, "run")
        desk = os.path.join(self.tmp, "DESKTOP.INF")
        with open(desk, "wb") as f:
            f.write(b"#E 1B 02 \r\n#W 00 00 08 02 46 13 08 A:\\*.*@\r\n")
        o = {"boot": "hd", "acc": os.path.join(self.tools, "REMOTE.ACC"), "monitor": "color", "mem": 1,
             "rom": "/r.img", "a": self.img, "b": None, "copy": False, "desk": desk}
        emu.prepare_run(run, o)
        c_inf = os.path.join(run, "hd", "C", "DESKTOP.INF")
        self.assertEqual(open(c_inf, "rb").read(), open(desk, "rb").read())
        o["desk"] = None
        emu.prepare_run(run, o)
        self.assertEqual(open(c_inf, "rb").read(), open(os.path.join(HERE, "..", "atari", "emu_desk.inf"), "rb").read())

    def test_desk_options(self):
        self.assertIsNone(emu.parse_serve([])["desk"])
        self.assertEqual(emu.parse_serve(["--desk", "x/DESKTOP.INF"])["desk"], os.path.abspath("x/DESKTOP.INF"))
        for bad in (["--desk", "D.INF", "--boot", "floppy", "--image", self.img], ["--desk", "D.INF", "--cart", "devops"]):
            with self.assertRaises(emu.EmuError) as cm:
                emu.parse_serve(bad)
            self.assertEqual(cm.exception.code, emu.BAD_ARGS, bad)

    def test_a_desk_that_is_missing_or_no_desktop_inf_starts_nothing(self):
        not_inf = os.path.join(self.tmp, "NOTES.TXT")
        with open(not_inf, "wb") as f:
            f.write(b"hello")
        for path, words in ((os.path.join(self.tmp, "none.inf"), "No such file"), (not_inf, "not a DESKTOP.INF")):
            r = emu.parse_serve(["--desk", path, "--tools", self.tools])
            with self.assertRaises(emu.EmuError) as cm:
                emu.resolve(r)
            self.assertEqual(cm.exception.code, emu.NO_START)
            self.assertIn(words, str(cm.exception))

    def test_hd(self):
        run = os.path.join(self.tmp, "run")
        o = {"boot": "hd", "acc": os.path.join(self.tools, "REMOTE.ACC"), "monitor": "color", "mem": 1,
             "rom": "/r.img", "a": self.img, "b": None, "copy": False}
        paths = emu.prepare_run(run, o)
        self.assertEqual(stat.S_IMODE(os.stat(run).st_mode), 0o700)
        self.assertEqual(open(os.path.join(run, "hd", "C", "REMOTE.ACC"), "rb").read(), b"ACC!")
        self.assertEqual(open(os.path.join(run, "hd", "C", "DESKTOP.INF"), "rb").read(),
                         open(os.path.join(HERE, "..", "atari", "emu_desk.inf"), "rb").read())
        self.assertTrue(os.path.isdir(os.path.join(run, "hd", "D", "REMOTE")))
        mount = paths["a_mounted"]
        self.assertEqual(os.path.dirname(mount), run)
        self.assertNotIn(" ", mount)
        self.assertFalse(os.access(mount, os.W_OK))            # protected: a read-only copy, --protect-floppy auto
        argv = emu.hatari_argv("/usr/bin/hatari", o, paths, run)
        self.assertEqual(argv[argv.index("--harddrive") + 1], os.path.join(run, "hd"))
        self.assertEqual(argv[argv.index("--disk-a") + 1], mount)
        self.assertEqual(argv[argv.index("--protect-floppy") + 1], "auto")
        self.assertEqual(argv[argv.index("--fast-boot") + 1], "off")
        self.assertEqual(argv[argv.index("--fast-forward") + 1], "off")
        self.assertEqual(argv[argv.index("--alert-level") + 1], "fatal")
        self.assertEqual(argv[argv.index("--monitor") + 1], "rgb")
        self.assertIn("--trace-file", argv)
        self.assertNotIn("--disk-b", argv)

    def test_hd_without_a_disk_gets_a_blank_one(self):
        run = os.path.join(self.tmp, "run")
        o = {"boot": "hd", "acc": os.path.join(self.tools, "REMOTE.ACC"), "monitor": "color", "mem": 1,
             "rom": "/r.img", "a": None, "b": None, "copy": False}
        paths = emu.prepare_run(run, o)
        self.assertTrue(paths["a_blank"])
        self.assertEqual(paths["a_mounted"], os.path.join(run, "a-blank.st"))
        data = open(paths["a_mounted"], "rb").read()
        self.assertEqual(len(data), 737280)
        self.assertEqual(struct.unpack_from("<HBHBHHBHHHH", data, 11), (512, 2, 1, 2, 112, 1440, 0xF9, 5, 9, 2, 0))
        self.assertEqual((data[512:515], data[512 * 6:512 * 6 + 3]), (b"\xf9\xff\xff", b"\xf9\xff\xff"))
        self.assertNotEqual(sum(struct.unpack(">256H", data[:512])) & 0xFFFF, 0x1234)     # not a boot program
        self.assertFalse(os.access(paths["a_mounted"], os.W_OK))
        argv = emu.hatari_argv("/usr/bin/hatari", o, paths, run)
        self.assertEqual(argv[argv.index("--disk-a") + 1], paths["a_mounted"])
        emu.remove_ro_mounts(run)
        self.assertFalse(os.path.exists(paths["a_mounted"]))

    def test_hd_keeps_what_the_st_saved(self):
        run = os.path.join(self.tmp, "run")
        o = {"boot": "hd", "acc": os.path.join(self.tools, "REMOTE.ACC"), "monitor": "color", "mem": 1,
             "rom": "/r.img", "a": None, "b": None, "copy": False}
        emu.prepare_run(run, o)
        c, d = os.path.join(run, "hd", "C"), os.path.join(run, "hd", "D")
        # what the ST wrote through Hatari's GEMDOS drive in the first session, and the mailbox's leftovers
        for path, data in ((os.path.join(c, "SONG.ARR"), b"song"), (os.path.join(d, "MYFILE.TXT"), b"mine"),
                           (os.path.join(d, "WORK", "PART.SEQ"), b"part"), (os.path.join(c, "DESKTOP.INF"), b"saved"),
                           (os.path.join(c, "REMOTE.ACC"), b"old"), (os.path.join(d, "REMOTE", "ACK.TXT"), b"ack"),
                           (os.path.join(d, "REMOTE", "CMD.TXT"), b"cmd"), (os.path.join(d, "REMOTE", "SCREEN.PI"), b"pi")):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as f:
                f.write(data)
        emu.prepare_run(run, o)
        self.assertEqual(open(os.path.join(c, "SONG.ARR"), "rb").read(), b"song")
        self.assertEqual(open(os.path.join(d, "MYFILE.TXT"), "rb").read(), b"mine")
        self.assertEqual(open(os.path.join(d, "WORK", "PART.SEQ"), "rb").read(), b"part")
        # REMOTE.ACC and DESKTOP.INF are written again; the mailbox starts empty
        self.assertEqual(open(os.path.join(c, "REMOTE.ACC"), "rb").read(), b"ACC!")
        self.assertEqual(open(os.path.join(c, "DESKTOP.INF"), "rb").read(),
                         open(os.path.join(HERE, "..", "atari", "emu_desk.inf"), "rb").read())
        self.assertEqual(os.listdir(os.path.join(d, "REMOTE")), [])
        # a floppy boot leaves C: and D: alone too
        emu.prepare_run(run, {**o, "boot": "floppy", "acc": None, "a": self.img})
        self.assertEqual(open(os.path.join(c, "SONG.ARR"), "rb").read(), b"song")

    def test_copy_mount_never_loses_a_working_copy(self):
        run = os.path.join(self.tmp, "run")
        os.makedirs(run, mode=0o700)
        other = os.path.join(self.tmp, "other.st")
        with open(other, "wb") as f:
            f.write(b"\x01" * 737280)
        mount, kept = emu.mount_image(run, "a", self.img, True)
        self.assertEqual((os.path.basename(mount), kept), ("a-copy.st", []))
        with open(mount, "r+b") as f:
            f.write(b"SAVED WORK")
        # the working copy itself, mounted again with --copy: used as it is
        again, kept = emu.mount_image(run, "a", mount, True)
        self.assertEqual((again, kept), (mount, []))
        self.assertEqual(open(mount, "rb").read(10), b"SAVED WORK")
        self.assertTrue(os.access(mount, os.W_OK))
        # another image with --copy: the earlier working copy is kept under a new name, never overwritten
        mount2, kept = emu.mount_image(run, "a", other, True)
        self.assertEqual(mount2, mount)
        self.assertEqual(open(mount2, "rb").read(10), b"\x01" * 10)
        self.assertEqual(len(kept), 1)
        self.assertRegex(os.path.basename(kept[0]), r"^a-copy-\d{8}T\d{6}Z(-\d+)?\.st$")
        self.assertEqual(open(kept[0], "rb").read(10), b"SAVED WORK")
        with open(mount2, "r+b") as f:
            f.write(b"MORE WORK!")
        _, kept2 = emu.mount_image(run, "a", self.img, True)          # the same second: another name
        self.assertEqual(len(kept2), 1)
        self.assertNotEqual(kept2[0], kept[0])
        self.assertEqual(open(kept[0], "rb").read(10), b"SAVED WORK")
        self.assertEqual(open(kept2[0], "rb").read(10), b"MORE WORK!")
        # a protected mount leaves the working copy alone
        ro, kept = emu.mount_image(run, "a", other, False)
        self.assertEqual((os.path.basename(ro), kept), ("a-ro.st", []))
        self.assertTrue(os.path.exists(mount))
        # a copy that fails leaves the drive's working copy and the folder as they were
        before = sorted(os.listdir(run))
        real = shutil.copyfile

        def broken(src, dst, **kw):
            with open(dst, "wb") as f:
                f.write(b"half")
            raise OSError(28, "No space left on device")
        shutil.copyfile = broken
        try:
            with self.assertRaises(OSError):
                emu.mount_image(run, "a", other, True)
        finally:
            shutil.copyfile = real
        self.assertEqual(sorted(os.listdir(run)), before)
        self.assertEqual(open(mount, "rb").read(10), bytes(10))

    def test_floppy_copy(self):
        run = os.path.join(self.tmp, "run")
        o = {"boot": "floppy", "acc": None, "monitor": "mono", "mem": 4, "rom": "/r.img", "a": self.img,
             "b": None, "copy": True}
        paths = emu.prepare_run(run, o)
        self.assertFalse(os.path.exists(os.path.join(run, "hd")))
        mount = paths["a_mounted"]
        self.assertEqual(os.path.basename(mount), "a-copy.st")
        self.assertTrue(os.access(mount, os.W_OK))
        argv = emu.hatari_argv("/usr/bin/hatari", o, paths, run)
        self.assertNotIn("--harddrive", argv)
        self.assertNotIn("--trace-file", argv)
        self.assertEqual(argv[argv.index("--monitor") + 1], "mono")
        self.assertEqual(argv[argv.index("--memsize") + 1], "4")
        self.assertNotIn("--cartridge", argv)
        self.assertNotIn("--parse", argv)

    def test_cart_boots_from_a_with_the_cartridge_and_its_breakpoints(self):
        run = os.path.join(self.tmp, "run")
        o = {"boot": "floppy", "acc": None, "monitor": "color", "mem": 1, "rom": "/r.img", "a": None, "b": None,
             "copy": False, "cart": "devops"}
        paths = emu.prepare_run(run, o)
        self.assertTrue(paths["a_blank"])                     # no disk given: a blank one in A:, as for the hd boot
        argv = emu.hatari_argv("/usr/bin/hatari", o, paths, run)
        self.assertEqual(argv[argv.index("--cartridge") + 1], os.path.join(run, "cart.img"))
        self.assertEqual(argv[argv.index("--parse") + 1], os.path.join(run, "cart-bp.ini"))
        self.assertEqual(argv[argv.index("--fast-forward") + 1], "off")
        self.assertEqual(argv[argv.index("--memsize") + 1], "1")
        self.assertEqual(argv[argv.index("--disk-a") + 1], paths["a_mounted"])
        self.assertNotIn("--harddrive", argv)
        self.assertFalse(os.path.exists(os.path.join(run, "hd")))


# ---------------------------------------------------------------- serve against a fake Hatari

FAKE = r'''
import json, os, sys, time
args = sys.argv[1:]
def opt(n):
    return args[args.index(n) + 1] if n in args else None
fifo, logp, trace = opt("--cmd-fifo"), opt("--log-file"), opt("--trace-file")
ctl = os.environ["FAKE_DIR"]
mode = os.environ.get("FAKE_MODE", "")
rec = open(os.path.join(ctl, "events.log"), "a", buffering=1)
rec.write(json.dumps({"t": time.time(), "argv": args, "pid": os.getpid()}) + "\n")
if "slow" in mode:                       # a first start under load: no fifo for 6 s
    time.sleep(6)
if not os.path.exists(fifo):
    os.mkfifo(fifo, 0o600)
fd = os.open(fifo, os.O_RDONLY | os.O_NONBLOCK)
log = open(logp, "a", buffering=1)
for d in ("a", "b"):
    if opt("--disk-" + d):
        log.write("INFO : Inserted disk '%s' to drive %s:.\n" % (opt("--disk-" + d), d.upper()))
tr = open(trace, "w", buffering=1) if trace else None
t0, shots, buf, last_tr = time.time(), 0, b"", 0
def screen():
    try:
        with open(os.path.join(ctl, "screen.neo"), "rb") as f:
            return f.read()
    except FileNotFoundError:
        return bytes(4) + b"\x07\x77" + bytes(32122)
def handle(line):
    global shots
    rec.write(json.dumps({"t": time.time(), "line": line}) + "\n")
    w = line.split()
    if w[:2] == ["hatari-debug", "screenshot"]:
        shots += 1
        if "die" in mode and shots > 3:
            sys.exit(7)
        if "hang" in mode and shots > 3:
            return
        if "drop" in mode and shots == 4:       # one request lost, as around a cold reset
            return
        data = screen()
        with open(w[2], "wb") as f:          # in place, in two writes, like Hatari: never complete before the line
            f.write(data[:1000])
            f.flush()
            time.sleep(0.01)
            f.write(data[1000:])
        print("Screen dump to '%s' succeeded" % w[2], flush=True)
    elif w[:2] == ["hatari-debug", "m"]:
        print("000004BA: %08x                             ...." % int((time.time() - t0) * 200), flush=True)
    elif w[:2] == ["hatari-shortcut", "quit"]:
        sys.exit(0)
    elif w[:1] == ["hatari-option"] and w[1] in ("--disk-a", "--disk-b"):
        d = w[1][-1].upper()
        if w[2] == "none":
            log.write("INFO : Floppy %s: has been removed from drive.\n" % d)
        else:
            log.write("INFO : Inserted disk '%s' to drive %s:.\n" % (w[2], d))
def dump(pc, d):
    """Hatari 2.6.1's `r` output at a trace breakpoint (the cartridge's register dumps)"""
    r = ["%08X" % v for v in d]
    return "\n".join(["> r", "  D0 %s   D1 %s   D2 %s   D3 %s " % tuple(r[:4]),
                      "  D4 %s   D5 %s   D6 %s   D7 %s " % tuple(r[4:]),
                      "  A0 00FB8000   A1 00FA2804   A2 00FC2318   A3 00FC2356 ",
                      "  A4 00FC05C0   A5 00000000   A6 00FC00DC   A7 00004D1C ", "USP  00000000 ISP  00004D1C ",
                      "SR=2300 T=00 S=1 M=0 X=0 N=0 Z=0 V=0 C=0 IM=3 STP=0",
                      "Prefetch 7000 (MOVE) b491 (CMP) Chip latch 00000000",
                      "%08x 7000                     moveq #$00,d0" % (pc | 0x08000000), "Next PC: %08x" % (pc + 2)])
# the cartridge's commands: HELLO from the cartridge copy, then the G key from the main RAM copy twice (as when the
# first attempt goes unanswered and the ST sends again with the same token)
cart_plan = [(0.5, "hello-send", 0xFA03C2, [0x450, 12, 2, 0xF8000, 0x100000, 0x400, 5, 3]),
             (0.5, "hello-wait", 0xFA048A, [0x450, 16, 0xC48682A2, 0x8000000F, 0x10, 0x04000000, 5, 0xFFFF]),
             (1.5, "g1-send", 0xF7378, [1, 4, 0, 0x00220067, 0, 0, 0, 0]),
             (1.5, "g1-wait", 0xF7440, [1, 8, 0x5555, 0, 0, 0, 0, 0xFFFF]),
             (2.5, "g2-send", 0xF7378, [1, 4, 0, 0x00220067, 0, 0, 0, 0]),
             (2.5, "g2-wait", 0xF7440, [1, 8, 0x5555, 0, 0, 0, 0, 0xFFFF]),
             (3.0, "stray-wait", 0xF7440, [1, 8, 0x6666, 0, 0, 0, 0, 0xFFFF])] if "cart" in mode else []
while True:
    while cart_plan and time.time() - t0 >= cart_plan[0][0]:
        at, name, pc, regs = cart_plan.pop(0)
        print(dump(pc, regs), flush=True)
        rec.write(json.dumps({"t": time.time(), "printed": name}) + "\n")
        if name.endswith("-wait") and opt("--parse"):  # the wait file's `parse cart-hold`: blocked until released
            with open(os.path.join(os.path.dirname(opt("--parse")), "cart-hold")) as hold:
                rec.write(json.dumps({"t": time.time(), "held": name, "lines": hold.read().splitlines()}) + "\n")
    try:
        got = os.read(fd, 4096)
        if got:
            rec.write(json.dumps({"t": time.time(), "read": len(got)}) + "\n")
        buf += got
    except BlockingIOError:
        pass
    while b"\n" in buf:
        line, buf = buf.split(b"\n", 1)
        handle(line.decode())
    if tr and "acc" in mode and time.time() - last_tr > 0.2:
        tr.write('GEMDOS 0x3D Fopen("D:\\REMOTE\\CMD.TXT", read-only) at PC=0x1047C\n')
        last_tr = time.time()
    time.sleep(0.002)                    # fast polling: arrival times show the writer's pacing
'''


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


def wait_until(pred, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        v = pred()
        if v:
            return v
        time.sleep(0.02)
    return pred()


class FrameFolderTest(unittest.TestCase):
    """the picture folder sits in a shared directory (/dev/shm): never follow or reuse what someone else put there"""
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="emu-frames-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_new_folder_is_private(self):
        d = os.path.join(self.tmp, "frames")
        emu.make_frames_dir(d)
        st = os.lstat(d)
        self.assertTrue(stat.S_ISDIR(st.st_mode))
        self.assertEqual(st.st_mode & 0o777, 0o700)

    def test_symlink_in_its_place_is_refused_and_target_untouched(self):
        target = os.path.join(self.tmp, "elsewhere")
        os.mkdir(target)
        open(os.path.join(target, "keep.txt"), "w").close()
        d = os.path.join(self.tmp, "frames")
        os.symlink(target, d)
        with self.assertRaises(OSError):
            emu.make_frames_dir(d)
        emu.remove_frames_dir(d)
        self.assertTrue(os.path.exists(os.path.join(target, "keep.txt")))

    def test_open_folder_is_refused(self):
        d = os.path.join(self.tmp, "frames")
        os.mkdir(d, 0o700)
        os.chmod(d, 0o777)
        with self.assertRaises(OSError):
            emu.make_frames_dir(d)

    def test_own_private_folder_is_reused_and_removed(self):
        d = os.path.join(self.tmp, "frames")
        os.mkdir(d, 0o700)
        emu.make_frames_dir(d)
        open(os.path.join(d, "x"), "w").close()
        emu.remove_frames_dir(d)
        self.assertFalse(os.path.lexists(d))


class Serve:
    """emu.py serve as a child process, its stdout lines collected with arrival times"""

    def __init__(self, test, *args):
        self.lines = []
        self.p = subprocess.Popen([sys.executable, os.path.join(HERE, "emu.py"), "serve", *args],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=test.env)
        self.t = threading.Thread(target=self._read, daemon=True)
        self.t.start()
        test.addCleanup(self.kill)

    def _read(self):
        for raw in self.p.stdout:
            self.lines.append((time.monotonic(), json.loads(raw)))

    def events(self, ev=None, state=None):
        return [e for _, e in self.lines if (ev is None or e["ev"] == ev) and (state is None or e.get("state") == state)]

    def wait(self, ev, state=None, seconds=10, n=1):
        return wait_until(lambda: len(self.events(ev, state)) >= n and self.events(ev, state)[n - 1], seconds)

    def kill(self):
        if self.p.poll() is None:
            self.p.kill()
        self.p.wait()


class ServeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="emu-serve-")
        self.home = os.path.join(self.tmp, "home")
        self.fake = os.path.join(self.tmp, "fake")
        os.makedirs(os.path.join(self.home, "roms"))
        os.makedirs(os.path.join(self.home, "tools"))
        os.makedirs(self.fake)
        write_rom(os.path.join(self.home, "roms", "tos100.img"), 0x0100)
        with open(os.path.join(self.home, "tools", "REMOTE.ACC"), "wb") as f:
            f.write(b"ACC")
        exe = os.path.join(self.tmp, "fake_hatari.py")
        with open(exe, "w") as f:
            f.write(f"#!{sys.executable}\n" + FAKE)
        os.chmod(exe, 0o755)
        self.frames = os.path.join(self.tmp, "frames")
        self.env = dict(os.environ, ATARI_HOME=self.home, ATARI_EMU_FRAMES=self.frames, ATARI_HATARI=exe,
                        FAKE_DIR=self.fake, FAKE_MODE="acc")
        self.run_dir = os.path.join(self.home, "emu", "run")
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        for rec in self.fake_records():
            if "pid" in rec and alive(rec["pid"]):
                with contextlib.suppress(ProcessLookupError):      # it may end between the check and the kill
                    os.kill(rec["pid"], signal.SIGKILL)
        for root, dirs, files in os.walk(self.tmp):
            for n in files:
                with contextlib.suppress(OSError):
                    os.chmod(os.path.join(root, n), 0o600)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def fake_records(self):
        try:
            with open(os.path.join(self.fake, "events.log")) as f:
                return [json.loads(x) for x in f if x.strip()]
        except FileNotFoundError:
            return []

    def fake_pids(self):
        return [r["pid"] for r in self.fake_records() if "pid" in r]

    def set_screen(self, rez=0, pal=None, fill=0):
        data = neo(rez, pal or ([0x777] + [0] * 15), bytes([fill]) * 32000)
        tmp = os.path.join(self.fake, "screen.tmp")
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, os.path.join(self.fake, "screen.neo"))

    def short(self, *args):
        r = subprocess.run([sys.executable, os.path.join(HERE, "emu.py"), *args], capture_output=True, text=True,
                           env=self.env, timeout=60)
        return r.returncode, [json.loads(x) for x in r.stdout.splitlines() if x.strip()]

    def start(self, *args):
        s = Serve(self, *args)
        self.assertTrue(s.wait("emu", "running"), s.lines)
        return s

    def test_frames_only_on_change_complete_and_atomic(self):
        self.set_screen(fill=0)
        s = self.start("--fps", "15")
        first = s.wait("frame")
        self.assertTrue(first)
        self.assertEqual((first["n"], first["w"], first["h"], first["rez"], first["cols"], first["rows"],
                          first["style"]), (1, 320, 200, 0, 80, 30, "quad"))
        running = s.events("emu", "running")[0]
        self.assertEqual((running["a"], running["a_blank"]), (None, True))
        self.assertEqual(running["tos"], "1.00")
        self.assertEqual(running["boot"], "hd")
        self.assertTrue(os.path.samefile(running["frames"], self.frames))
        time.sleep(1.0)                               # 15 screenshots of a still screen: no new frame
        self.assertEqual(len(s.events("frame")), 1)
        inode = os.stat(first["rgb"]).st_ino
        seen = []
        for fill in (0x55, 0xAA, 0xFF):
            self.set_screen(fill=fill)
            ev = s.wait("frame", n=len(s.events("frame")) + 1)
            self.assertTrue(ev)
            with open(ev["rgb"], "rb") as f:          # read at once: both files are complete when the line comes
                rgb = f.read()
            with open(ev["cells"], "rb") as f:
                cells = f.read()
            self.assertEqual(len(rgb), 320 * 200 * 3)
            self.assertEqual(len(cells), 80 * 30 * 12)
            want = emu.screen_rgb(emu.decode_neo(neo(0, [0x777] + [0] * 15, bytes([fill]) * 32000)))
            self.assertEqual(rgb, want)
            seen.append((ev["n"], os.stat(ev["rgb"]).st_ino))
        self.assertEqual([n for n, _ in seen], [2, 3, 4])
        inodes = [inode] + [i for _, i in seen]        # replaced by rename (a new file each time), not rewritten
        self.assertTrue(all(x != y for x, y in zip(inodes, inodes[1:])), inodes)
        self.assertEqual(sorted(x for x in os.listdir(self.frames) if x.startswith(".")), [])
        times = [t for t, e in s.lines if e["ev"] == "frame"]
        self.assertTrue(all(b > a for a, b in zip(times, times[1:])))

    def test_rate_and_status(self):
        self.set_screen(fill=0)
        s = self.start("--fps", "5")
        st = s.wait("emu", "status")
        self.assertTrue(st)
        self.assertEqual(st["accessory"], "answering")
        stop = threading.Event()

        def churn():
            k = 0
            while not stop.is_set():
                self.set_screen(fill=k % 256)
                k += 1
                time.sleep(0.01)
        th = threading.Thread(target=churn)
        th.start()
        n0 = len(s.events("frame"))
        time.sleep(3)
        n1 = len(s.events("frame"))
        stop.set()
        th.join()
        self.assertLessEqual(n1 - n0, 5 * 3 + 2)       # never more than --fps a second
        self.assertGreaterEqual(n1 - n0, 3 * 3)
        sts = s.events("emu", "status")
        t = [tt for tt, e in s.lines if e.get("state") == "status"]
        self.assertTrue(all(b - a >= 1.9 for a, b in zip(t, t[1:])), t)
        self.assertTrue(any(e.get("fps", 0) > 0 for e in sts), sts)
        code, ev = self.short("status")
        self.assertEqual(code, 0)
        self.assertEqual((ev[-1]["ev"], ev[-1]["running"], ev[-1]["accessory"], ev[-1]["boot"]),
                         ("emu_status", True, "answering", "hd"))
        self.assertGreater(ev[-1]["speed"], 0.8)

    def test_keys_paced_while_frames_flow(self):
        self.set_screen(fill=0)
        s = self.start("--fps", "10")
        stop = threading.Event()

        def churn():
            k = 0
            while not stop.is_set():
                self.set_screen(fill=k % 256)
                k += 1
                time.sleep(0.02)
        th = threading.Thread(target=churn)
        th.start()
        n0 = len(s.events("frame"))
        t0 = time.monotonic()
        code, ev = self.short("type", "a" * 100)
        took = time.monotonic() - t0
        n1 = len(s.events("frame"))
        stop.set()
        th.join()
        self.assertEqual((code, ev[-1]), (0, {**ev[-1], "ev": "emu_key", "ok": True, "sent": 100}))
        self.assertGreaterEqual(took, 3.9)
        self.assertGreaterEqual(n1 - n0, 10)           # frames kept coming while 100 keys were paced out
        keys = [r for r in self.fake_records() if r.get("line", "").startswith("hatari-event")]
        self.assertEqual(len(keys), 100)
        self.assertTrue(all(r["line"] == "hatari-event keypress 0x1e" for r in keys))
        gaps = [b["t"] - a["t"] for a, b in zip(keys, keys[1:])]
        # 40 ms apart as written; the fake's own 10 ms screenshot writes delay some reads, so look at the bulk
        self.assertGreater(sorted(gaps)[len(gaps) // 10], 0.035, gaps)
        self.assertGreater(keys[-1]["t"] - keys[0]["t"], 99 * 0.039)
        # every write to the fifo (lines read together) is at least FIFO_GAP_S after the one before: screenshot and
        # clock requests ride along with a key group instead of coming between two
        reads = [r["t"] for r in self.fake_records() if "read" in r]     # the fake reads every 2 ms when idle
        wgaps = [b - a for a, b in zip(reads, reads[1:])]
        self.assertGreater(min(wgaps), 0.03, sorted(wgaps)[:5])
        code, ev = self.short("tap", "10", "--mods", "s")
        self.assertEqual(code, 0)
        code, ev = self.short("key", "2a", "u")
        self.assertEqual(code, 0)
        code, ev = self.short("type", "a€")
        self.assertEqual(code, 4)
        self.assertIn("'€'", ev[-1]["error"])
        lines = [r["line"] for r in self.fake_records() if r.get("line", "").startswith("hatari-event")][100:]
        self.assertEqual(lines, ["hatari-event keydown 0x2a", "hatari-event keypress 0x10", "hatari-event keyup 0x2a",
                                 "hatari-event keyup 0x2a"])
        # no empty line ever reaches the fifo (Hatari answers one with "unrecognized command" and its help text)
        self.assertEqual([r for r in self.fake_records() if "line" in r and not r["line"].strip()], [])

    def test_view_shot_insert_eject_reset_and_stop(self):
        self.set_screen(rez=2, pal=[0x777] + [0] * 15, fill=0x0F)
        s = self.start("--cols", "40", "--rows", "15", "--style", "half")
        ev = s.wait("frame")
        self.assertEqual((ev["w"], ev["h"], ev["rez"], ev["cols"], ev["rows"], ev["style"]), (640, 400, 2, 40, 15, "half"))
        n = len(s.events("frame"))
        code, out = self.short("view", "--cols", "100", "--rows", "37", "--style", "braille")
        self.assertEqual((code, out[-1]["ev"], out[-1]["cols"], out[-1]["rows"], out[-1]["style"]),
                         (0, "emu_view", 100, 37, "braille"))
        ev = s.wait("frame", n=n + 1)                 # the same picture, re-rendered for the new grid
        self.assertEqual((ev["cols"], ev["rows"], ev["style"]), (100, 37, "braille"))
        self.assertEqual(os.path.getsize(ev["cells"]), 100 * 37 * 12)
        # the socket op takes quad too, and the quad file holds only spaces and quadrant block elements
        n = len(s.events("frame"))
        code, out = self.short("view", "--style", "quad")
        self.assertEqual((code, out[-1]["style"], out[-1]["cols"], out[-1]["rows"]), (0, "quad", 100, 37))
        ev = s.wait("frame", n=n + 1)
        self.assertEqual((ev["cols"], ev["rows"], ev["style"]), (100, 37, "quad"))
        self.assertTrue(ev["cells"].endswith("cells-100x37-quad.bin"), ev["cells"])
        quad = triplets(open(ev["cells"], "rb").read())
        self.assertEqual(len(quad), 100 * 37)
        self.assertLessEqual({c[0] for c in quad}, set(CellsTest.QUAD_GLYPHS))
        out_png = os.path.join(self.tmp, "shot.png")
        code, out = self.short("shot", "--out", out_png)
        self.assertEqual((code, out[-1]["ev"], out[-1]["w"], out[-1]["h"], out[-1]["rez"], out[-1]["png"]),
                         (0, "emu_shot", 640, 400, 2, out_png))
        self.assertEqual(png_rgb(open(out_png, "rb").read()), open(ev["rgb"], "rb").read())
        code, out = self.short("shot")
        self.assertEqual(code, 0)
        self.assertTrue(out[-1]["png"].startswith(os.path.join(self.home, "emu", "shots", "shot-")))
        img = os.path.join(self.tmp, "my disk.st")
        with open(img, "wb") as f:
            f.write(bytes(737280))
        before = open(img, "rb").read()
        code, out = self.short("insert", img, "--drive", "b")
        self.assertEqual(code, 0, out)
        self.assertEqual((out[-1]["ev"], out[-1]["drive"], out[-1]["file"], out[-1]["copy"]), ("emu_insert", "b", img, False))
        mounted = out[-1]["mounted"]
        self.assertFalse(os.access(mounted, os.W_OK))
        st = s.wait("emu", "status", n=len(s.events("emu", "status")) + 1, seconds=5)
        self.assertEqual(st["b"], img)
        code, out = self.short("insert", img, "--drive", "a", "--copy")
        self.assertEqual(code, 0, out)
        self.assertTrue(out[-1]["mounted"].endswith("a-copy.st"))
        self.assertTrue(os.access(out[-1]["mounted"], os.W_OK))
        code, out = self.short("eject", "--drive", "b")
        self.assertEqual((code, out[-1]["ev"], out[-1]["drive"], out[-1]["file"]), (0, "emu_eject", "b", img))
        code, out = self.short("eject", "--drive", "b")
        self.assertEqual(code, 3)
        self.assertIn("empty", out[-1]["error"])
        code, out = self.short("reset", "--cold")
        self.assertEqual((code, out[-1]["ev"], out[-1]["cold"]), (0, "emu_reset", True))
        self.assertEqual(open(img, "rb").read(), before)
        lines = [r["line"] for r in self.fake_records() if "line" in r and not r["line"].startswith("hatari-debug")]
        self.assertIn("hatari-shortcut coldreset", lines)
        self.assertIn(f"hatari-option --disk-b {mounted}", lines)
        self.assertNotIn(img, " ".join(lines))        # Hatari only ever sees the copies in the run folder
        pid = self.fake_pids()[0]
        code, out = self.short("stop")
        self.assertEqual((code, out[-1]["ev"]), (0, "emu_stop"))
        s.p.wait(5)
        self.assertEqual(s.p.returncode, 0)
        stopped = s.events("emu", "stopped")
        self.assertEqual(len(stopped), 1)
        self.assertEqual(s.lines[-1][1], stopped[0])  # the last line
        self.assertEqual((stopped[0]["reason"], stopped[0]["code"]), ("stop", 0))
        self.assertFalse(alive(pid))
        self.assertFalse(os.path.exists(self.frames))
        self.assertFalse(os.path.exists(os.path.join(self.run_dir, "ctl.sock")))
        code, out = self.short("status")
        self.assertEqual((code, out[-1]["running"]), (0, False))

    def test_mouse_verbs_refused_with_words(self):
        self.env["FAKE_MODE"] = ""                     # no accessory heartbeat
        self.set_screen()
        self.start()
        code, out = self.short("click", "10", "20")
        self.assertEqual(code, 3)
        self.assertIn("REMOTE.ACC", out[-1]["error"])
        self.assertIn("not answering", out[-1]["error"])

    def test_floppy_boot_refuses_mouse(self):
        img = os.path.join(self.tmp, "boot.st")
        with open(img, "wb") as f:
            f.write(bytes(737280))
        self.set_screen()
        s = self.start("--boot", "floppy", "--image", img)
        st = s.wait("emu", "status")
        self.assertEqual(st["accessory"], "off")
        argv = self.fake_records()[0]["argv"]
        self.assertNotIn("--harddrive", argv)
        code, out = self.short("dclick", "10", "20")
        self.assertEqual(code, 3)
        self.assertIn("floppy", out[-1]["error"])

    def test_dead_hatari_ends_serve(self):
        self.env["FAKE_MODE"] = "acc die"
        self.set_screen()
        s = Serve(self)
        self.assertTrue(s.wait("emu", "stopped", seconds=10), s.lines)
        s.p.wait(5)
        st = s.events("emu", "stopped")[0]
        self.assertEqual((st["reason"], st["code"], s.p.returncode), ("hatari exited", 7, 3))
        self.assertEqual(s.lines[-1][1]["state"], "stopped")

    def test_lost_request_is_sent_again(self):
        self.env["FAKE_MODE"] = "acc drop"
        self.set_screen(fill=0)
        s = self.start("--fps", "10")
        time.sleep(2.5)
        self.set_screen(fill=0x33)
        self.assertTrue(s.wait("frame", n=2, seconds=5), s.lines)
        self.assertIsNone(s.p.poll())
        shots = [r for r in self.fake_records() if r.get("line", "").startswith("hatari-debug screenshot")]
        gaps = [b["t"] - a["t"] for a, b in zip(shots, shots[1:])]
        self.assertTrue(any(0.9 < g < 1.6 for g in gaps), gaps)       # the lost one was asked again after 1 s

    def test_silent_hatari_ends_serve(self):
        self.env["FAKE_MODE"] = "acc hang"
        self.set_screen()
        s = Serve(self)
        self.assertTrue(s.wait("emu", "running"))
        t0 = time.monotonic()
        self.assertTrue(s.wait("emu", "stopped", seconds=12), s.lines)
        self.assertGreater(time.monotonic() - t0, 3.5)
        s.p.wait(5)
        st = s.events("emu", "stopped")[0]
        self.assertIn("stopped answering", st["reason"])
        self.assertEqual(s.p.returncode, 3)
        self.assertFalse(any(alive(p) for p in self.fake_pids()))

    def test_slow_first_picture_is_waited_for(self):
        self.env["FAKE_MODE"] = "acc slow"
        self.set_screen()
        s = Serve(self)
        self.assertTrue(s.wait("emu", "running", seconds=20), s.lines)
        self.assertEqual(s.events("emu", "stopped"), [])
        self.assertEqual(s.events("error"), [])
        self.assertIsNone(s.p.poll())

    def test_screenshot_file_is_in_the_frame_folder(self):
        self.set_screen()
        s = self.start()
        self.assertTrue(s.wait("frame"))
        asked = [r["line"].split()[2] for r in self.fake_records() if r.get("line", "").startswith("hatari-debug screenshot")]
        self.assertTrue(asked)
        self.assertTrue(all(os.path.dirname(p) == self.frames for p in asked), asked)
        self.assertFalse(os.path.exists(os.path.join(self.run_dir, "frame.neo")))
        self.assertEqual(stat.S_IMODE(os.stat(self.frames).st_mode), 0o700)

    def test_keys_behind_another_type_are_refused_and_never_sent(self):
        self.env["FAKE_MODE"] = ""                     # no accessory: type maps with the US table at once
        self.set_screen()
        self.start()
        typing = subprocess.Popen([sys.executable, os.path.join(HERE, "emu.py"), "type", "a" * 60],
                                  stdout=subprocess.PIPE, text=True, env=self.env)
        self.addCleanup(lambda: typing.poll() is None and typing.kill())
        self.assertTrue(wait_until(lambda: any(r.get("line", "").startswith("hatari-event")
                                               for r in self.fake_records()), 10))
        code, ev = self.short("tap", "1c")
        self.assertEqual(code, 3, ev)
        self.assertIn("busy typing", ev[-1]["error"])
        self.assertIn("nothing was sent", ev[-1]["error"])
        out, _ = typing.communicate(timeout=30)
        self.assertEqual(typing.returncode, 0, out)
        self.assertEqual(json.loads(out.splitlines()[-1])["sent"], 60)
        lines = [r["line"] for r in self.fake_records() if r.get("line", "").startswith("hatari-event")]
        self.assertEqual(len(lines), 60)
        self.assertNotIn("hatari-event keypress 0x1c", lines)
        code, ev = self.short("tap", "1c")                 # the queue is free again
        self.assertEqual(code, 0, ev)

    def test_drive_copy_flags_and_kept_working_copies(self):
        img = os.path.join(self.tmp, "game.st")
        with open(img, "wb") as f:
            f.write(bytes(737280))
        self.set_screen()
        s = self.start("--image", img)
        running = s.events("emu", "running")[0]
        self.assertEqual((running["a_copy"], running["b_copy"], running.get("kept")), (False, None, None))
        code, out = self.short("insert", img, "--drive", "b", "--copy")
        self.assertEqual(code, 0, out)
        self.assertEqual((out[-1]["copy"], out[-1]["kept"]), (True, []))
        work = out[-1]["mounted"]
        st = s.wait("emu", "status", n=len(s.events("emu", "status")) + 1, seconds=5)
        self.assertEqual((st["a_copy"], st["b_copy"]), (False, True))
        with open(work, "r+b") as f:
            f.write(b"SAVED WORK")
        # the working copy itself, inserted again with --copy: kept as it is
        code, out = self.short("insert", work, "--drive", "b", "--copy")
        self.assertEqual(code, 0, out)
        self.assertEqual((out[-1]["mounted"], out[-1]["kept"]), (work, []))
        self.assertEqual(open(work, "rb").read(10), b"SAVED WORK")
        # another image with --copy: the earlier working copy is kept and named
        code, out = self.short("insert", img, "--drive", "b", "--copy")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out[-1]["kept"]), 1)
        self.assertEqual(open(out[-1]["kept"][0], "rb").read(10), b"SAVED WORK")
        code, st = self.short("status")
        self.assertEqual((st[-1]["a_copy"], st[-1]["b_copy"]), (False, True))
        # the next start with --copy keeps B:'s working copy too, and says so in its running event
        self.short("stop")
        s.p.wait(10)
        s = self.start("--image", img, "--image-b", img, "--copy")
        running = s.events("emu", "running")[-1]
        self.assertEqual((running["a_copy"], running["b_copy"]), (True, True))
        self.assertEqual(len(running["kept"]), 1)
        self.assertRegex(os.path.basename(running["kept"][0]), r"^b-copy-\d{8}T\d{6}Z(-\d+)?\.st$")

    def test_second_serve_refused(self):
        self.set_screen()
        s1 = self.start()
        s2 = Serve(self)
        s2.p.wait(10)
        self.assertEqual(s2.p.returncode, 2)
        self.assertEqual([e["ev"] for _, e in s2.lines], ["error"])
        self.assertIn("already running", s2.lines[0][1]["error"])
        self.assertEqual(len(self.fake_pids()), 1)
        self.assertIsNone(s1.p.poll())

    def test_signals_and_sigkill_end_hatari(self):
        self.set_screen()
        for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            s = self.start()
            pid = self.fake_pids()[-1]
            s.p.send_signal(sig)
            s.p.wait(10)
            self.assertEqual(s.p.returncode, 0, sig)
            self.assertEqual(s.events("emu", "stopped")[0]["reason"], "signal")
            self.assertFalse(alive(pid), sig)
        s = self.start()
        pid = self.fake_pids()[-1]
        s.p.kill()
        s.p.wait()
        self.assertTrue(wait_until(lambda: not alive(pid), 3), "the fake Hatari outlived a SIGKILLed serve")
        s = self.start()                               # the stale run folder is taken over
        self.assertIsNone(s.p.poll())

    def test_stdout_closed_ends_serve(self):
        self.set_screen()
        p = subprocess.Popen([sys.executable, os.path.join(HERE, "emu.py"), "serve"], stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, env=self.env)
        self.addCleanup(lambda: p.poll() is None and p.kill())
        line = p.stdout.readline()
        self.assertIn(b"starting", line)
        self.assertTrue(wait_until(lambda: self.fake_pids(), 10))
        pid = self.fake_pids()[0]
        p.stdout.close()
        self.assertEqual(p.wait(10), 0)
        self.assertFalse(alive(pid))

    def test_stale_hatari_is_ended(self):
        os.makedirs(self.run_dir, mode=0o700)
        fifo = os.path.join(self.run_dir, "fifo")
        os.mkfifo(fifo)
        stale = subprocess.Popen([self.env["ATARI_HATARI"], "--cmd-fifo", fifo, "--log-file",
                                  os.path.join(self.tmp, "stale.log")], env=self.env)
        self.addCleanup(lambda: stale.poll() is None and stale.kill())
        with open(os.path.join(self.run_dir, "state.json"), "w") as f:
            json.dump({"pid": stale.pid, "fifo": fifo}, f)
        innocent = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        self.addCleanup(lambda: innocent.poll() is None and innocent.kill())
        os.makedirs(self.frames)
        with open(os.path.join(self.frames, "screen-1x1.rgb"), "wb") as f:
            f.write(b"old")
        self.set_screen()
        self.start()
        self.assertEqual(stale.wait(5), stale.returncode)
        self.assertNotIn("screen-1x1.rgb", os.listdir(self.frames))
        # a pid in state.json that is not our Hatari is left alone
        code, out = self.short("stop")
        with open(os.path.join(self.run_dir, "state.json"), "w") as f:
            json.dump({"pid": innocent.pid, "fifo": fifo}, f)
        self.start()
        self.assertIsNone(innocent.poll())

    @unittest.skipUnless(REAL_CART, "$ATARI_HOME/cart/devops.rom is absent: the known cartridge build is not installed")
    def test_cart_answers_with_latency_and_mute(self):
        os.makedirs(os.path.join(self.home, "cart"))
        shutil.copyfile(REAL_CART, os.path.join(self.home, "cart", "devops.rom"))
        write_rom(os.path.join(self.home, "roms", "tos100.img"), 0x0100, font=True)
        self.env["FAKE_MODE"] = "cart"
        s = self.start("--cart", "devops", "--cart-latency", "200", "--cart-mute", "2")
        cart = s.events("emu", "running")[0]["cart"]
        self.assertEqual((cart["app"], cart["version"], cart["latency_ms"], cart["muted"]), ("devops", "1.1.0", 200, [2]))
        self.assertEqual(cart["card"], os.path.join(self.home, "emu", "card"))
        self.assertTrue(os.path.isdir(cart["card"]))
        self.assertIn("Booster", cart["not_emulated"])
        st = wait_until(lambda: [e for e in s.events("emu", "status") if e.get("cart", {}).get("mode") == "gemdrive"], 15)
        self.assertTrue(st, s.events("emu", "status"))
        self.assertEqual(st[0]["cart"]["commands"], 3)
        # the wait dump with no send dump before it is reported, and serve goes on
        bad = wait_until(lambda: s.events("cart", "error"), 5)
        self.assertTrue(bad)
        self.assertIn("without its send-entry dump", bad[0]["error"])
        self.assertIsNone(s.p.poll())
        code, stat_ev = self.short("status")
        self.assertEqual((code, stat_ev[-1]["cart"]["mode"], stat_ev[-1]["cart"]["commands"]), (0, "gemdrive", 3))
        recs = self.fake_records()
        argv = recs[0]["argv"]
        self.assertEqual(argv[argv.index("--cartridge") + 1], os.path.join(self.run_dir, "cart.img"))
        self.assertEqual(os.path.getsize(os.path.join(self.run_dir, "cart.img")), 131072)
        with open(argv[argv.index("--parse") + 1]) as f:
            self.assertIn("$fa03c2", f.read())
        printed = {r["printed"]: r["t"] for r in recs if "printed" in r}
        parses = [(r["t"], r["line"].split()[2]) for r in recs if r.get("line", "").startswith("hatari-debug parse ")]
        answers = []
        for t, ini in parses:
            with open(ini) as f:
                answers.append((t, f.read()))
        hello_ans = [t for t, text in answers if "w l $fa2838 $f4000" in text]
        g_ans = [t for t, text in answers if "w l $fa2800 $4\n" in text]
        self.assertEqual(len(hello_ans), 1, answers)
        self.assertEqual(len(g_ans), 1, answers)                         # the first G (command 2) was withheld
        self.assertGreaterEqual(hello_ans[0] - printed["hello-wait"], 0.2)  # --cart-latency 200
        self.assertGreater(g_ans[0], printed["g2-wait"])
        # every wait loop held the ST and was released at once, unanswered: the latency's answers go through the fifo
        held = [(r["held"], r["lines"]) for r in recs if "held" in r]
        self.assertEqual(held, [("hello-wait", []), ("g1-wait", []), ("g2-wait", []), ("stray-wait", [])])
        with open(os.path.join(self.run_dir, "cart.log")) as f:
            log = [json.loads(x) for x in f]
        self.assertEqual([(e["n"], e["cmd"], e["muted"]) for e in log], [(1, "0x0450", False), (2, "0x0001", True),
                                                                          (3, "0x0001", False)])
        self.assertEqual(self.short("stop")[0], 0)
        s.p.wait(10)

    def test_start_errors(self):
        code, ev = run_main("serve", "--tos", "1.04", env={"ATARI_HOME": self.home, "ATARI_EMU_FRAMES": self.frames})
        self.assertEqual(code, 5)
        self.assertIn("1.04", ev[-1]["error"])
        os.unlink(os.path.join(self.home, "tools", "REMOTE.ACC"))
        code, ev = run_main("serve", env={"ATARI_HOME": self.home, "ATARI_EMU_FRAMES": self.frames})
        self.assertEqual(code, 5)
        self.assertIn(os.path.join(self.home, "tools"), ev[-1]["error"])
        self.assertIn(os.path.join(self.home, "build", "remote", "tools"), ev[-1]["error"])
        self.assertIn("atari/build.sh", ev[-1]["error"])
        code, ev = run_main("serve", "--boot", "floppy", "--image", os.path.join(self.tmp, "absent.st"),
                            env={"ATARI_HOME": self.home, "ATARI_EMU_FRAMES": self.frames})
        self.assertEqual(code, 5)
        self.assertIn("absent.st", ev[-1]["error"])
        img = os.path.join(self.tmp, "ok.st")
        open(img, "wb").write(bytes(737280))
        code, ev = run_main("serve", "--boot", "floppy", "--image", img,
                            env={"ATARI_HOME": self.home, "ATARI_EMU_FRAMES": self.frames,
                                 "ATARI_HATARI": os.path.join(self.tmp, "no-hatari")})
        self.assertEqual(code, 5)
        self.assertIn("hatari", ev[-1]["error"])


class MidiPeerTest(unittest.TestCase):
    """--midi vs1680: the options, Hatari's MIDI arguments, and the peer serve starts before Hatari and ends after it,
    with a stand-in peer script in place of vstudio.py (scripts/test_vstudio.py tests the real peer verb)"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="emu-midi-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_options(self):
        o = emu.parse_serve(["--midi", "vs1680"])
        self.assertEqual((o["midi"], o["midi_sync"]), ("vs1680", "Clock"))
        self.assertEqual(emu.parse_serve(["--midi", "vs1680", "--midi-sync", "MTC"])["midi_sync"], "MTC")
        self.assertIsNone(emu.parse_serve([])["midi"])
        for bad in (["--midi", "mt32"], ["--midi-sync", "MTC"], ["--midi", "vs1680", "--midi-sync", "SMPTE"]):
            with self.assertRaises(emu.EmuError) as cm:
                emu.parse_serve(bad)
            self.assertEqual(cm.exception.code, emu.BAD_ARGS, bad)

    def test_hatari_gets_the_fifos_only_with_a_peer(self):
        o = emu.parse_serve(["--midi", "vs1680"])
        o.update(acc=None, rom="/r.img", rom_crc="0", tos="1.00", tools=None)
        paths = {"a_mounted": None, "b_mounted": None}
        self.assertNotIn("--midi-in", emu.hatari_argv("/usr/bin/hatari", dict(o), paths, self.tmp))
        o.update(midi_in="/run/vs1680/to-st", midi_out="/run/vs1680/from-st")
        argv = emu.hatari_argv("/usr/bin/hatari", o, paths, self.tmp)
        self.assertEqual(argv[argv.index("--midi-in") + 1], "/run/vs1680/to-st")
        self.assertEqual(argv[argv.index("--midi-out") + 1], "/run/vs1680/from-st")

    def serve(self, body, sync="Clock"):
        peer = os.path.join(self.tmp, "peer.py")
        with open(peer, "w") as f:
            f.write(body)
        o = emu.parse_serve(["--midi", "vs1680", "--midi-sync", sync])
        o.update(acc=None, rom="/r.img", rom_crc="0", tos="1.00", peer=peer)
        s = emu.Serve(o, None)
        s.run = self.tmp
        self.addCleanup(s.end_peer)
        return s

    def test_a_ready_peer_gets_both_fifos_and_hatari_its_ends(self):
        s = self.serve("import json, signal, sys, time\n"
                       "args = sys.argv[1:]\n"
                       "print(json.dumps({'ev': 'vs_peer', 'state': 'ready', 'device': 17, 'model': 'm.py', 'args': args}), flush=True)\n"
                       "time.sleep(60)\n", sync="MTC")
        s.start_peer()
        d = os.path.join(self.tmp, "vs1680")
        self.assertEqual(stat.S_IMODE(os.stat(d).st_mode), 0o700)
        for name in ("from-st", "to-st"):
            self.assertTrue(stat.S_ISFIFO(os.stat(os.path.join(d, name)).st_mode))
        self.assertEqual((s.o["midi_in"], s.o["midi_out"]), (os.path.join(d, "to-st"), os.path.join(d, "from-st")))
        info = s.midi_info()
        self.assertEqual((info["peer"], info["dir"], info["sync"], info["device"], info["alive"]), ("vs1680", d, "MTC", 17, True))
        self.assertEqual(s.public_options()["midi_sync"], "MTC")
        peer = s.peer
        s.end_peer()
        self.assertIsNotNone(peer.poll())
        self.assertFalse(s.midi_info()["alive"])

    def test_the_peer_argv_names_the_folder_and_the_sync(self):
        out = os.path.join(self.tmp, "argv.json")
        s = self.serve("import json, sys, time\n"
                       f"json.dump(sys.argv[1:], open({out!r}, 'w'))\n"
                       "print(json.dumps({'ev': 'vs_peer', 'state': 'ready'}), flush=True)\n"
                       "time.sleep(60)\n")
        s.start_peer()
        with open(out) as f:
            self.assertEqual(json.load(f), ["peer", "--dir", os.path.join(self.tmp, "vs1680"), "--sync", "Clock"])

    def test_a_peer_that_fails_is_no_start_with_its_words_and_is_gone(self):
        s = self.serve("import json, sys\n"
                       "print(json.dumps({'ev': 'error', 'error': 'no virtual_vs_midi.py in /x'}), flush=True)\n"
                       "sys.exit(2)\n")
        with self.assertRaises(emu.EmuError) as cm:
            s.start_peer()
        self.assertEqual(cm.exception.code, emu.NO_START)
        self.assertIn("no virtual_vs_midi.py in /x", str(cm.exception))
        self.assertIsNotNone(s.peer.poll())

    def test_a_peer_that_dies_silently_is_named_by_its_log(self):
        s = self.serve("import sys\nsys.stderr.write('Traceback: boom\\n')\nsys.exit(1)\n")
        with self.assertRaises(emu.EmuError) as cm:
            s.start_peer()
        self.assertIn("Traceback: boom", str(cm.exception))

    def test_a_peer_that_never_says_ready_is_given_up_on_and_killed(self):
        s = self.serve("import time\ntime.sleep(60)\n")
        old = emu.PEER_READY_S
        emu.PEER_READY_S = 0.5
        self.addCleanup(setattr, emu, "PEER_READY_S", old)
        with self.assertRaises(emu.EmuError) as cm:
            s.start_peer()
        self.assertIn("printed no ready line", str(cm.exception))
        self.assertIsNotNone(s.peer.poll())


if __name__ == "__main__":
    unittest.main()
