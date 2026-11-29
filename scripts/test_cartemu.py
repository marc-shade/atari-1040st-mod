"""Tests of scripts/cartemu.py: ROM lookup and parsing, the cartridge image with its preset cells (protocol reference
sections 1 and 2.4), the acknowledgement order, and the rom verb. Tests of the known build run where
$ATARI_HOME/cart/devops.rom exists and skip, with a reason, where it does not. The image is never embedded here."""
import contextlib
import hashlib
import io
import json
import os
import struct
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cartemu  # noqa: E402

KNOWN_SHA = "c3a2201fd034b105d228da067d5bca609da15a274f350ae6c3753386a1d5bddd"
# $ATARI_HOME/cart/devops.rom; on this machine ATARI_HOME is /data/retro even where the shell does not export it
REAL_ROM = next((p for p in (os.path.join(cartemu.atari_home(), "cart", "devops.rom"), "/data/retro/cart/devops.rom")
                 if os.path.isfile(p)), os.path.join(cartemu.atari_home(), "cart", "devops.rom"))
need_rom = unittest.skipUnless(os.path.isfile(REAL_ROM), f"{REAL_ROM} is absent: the known build is not installed")


def synthetic():
    rom = bytes([0xAB, 0xCD, 0xEF, 0x42]) + bytes(range(256)) * 4
    info = cartemu.RomInfo("test", hashlib.sha256(rom).hexdigest(), cartemu.KNOWN_ROMS[KNOWN_SHA].sites)
    return rom, info


def long_at(img, addr):
    return struct.unpack(">I", img[addr - 0xFA0000:addr - 0xFA0000 + 4])[0]


class RomTests(unittest.TestCase):
    def test_load_rom_refuses_unknown_hash(self):
        data = b"not a rom"
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x.rom")
            with open(p, "wb") as f:
                f.write(data)
            with self.assertRaises(cartemu.CartError) as cm:
                cartemu.load_rom(p)
        self.assertIn(hashlib.sha256(data).hexdigest(), str(cm.exception))

    def test_load_rom_refuses_a_missing_file(self):
        with self.assertRaises(cartemu.CartError):
            cartemu.load_rom("/nonexistent/devops.rom")

    @need_rom
    def test_load_rom_known_build(self):
        rom, info = cartemu.load_rom(REAL_ROM)
        self.assertEqual(len(rom), 10144)
        self.assertEqual(info.sha256, KNOWN_SHA)
        self.assertEqual(info.version, "1.1.0")
        self.assertEqual(rom[:4], bytes([0xAB, 0xCD, 0xEF, 0x42]))

    def test_rom_from_word_table_is_big_endian(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "rom.h")
            with open(p, "w") as f:
                f.write("/* the 0xDEAD in a comment is not data */\n"
                        "const unsigned short rom[] = {\n  0x1234, 0xABCD, // tail\n  0x0001 };\n")
            self.assertEqual(cartemu.rom_from(p), bytes([0x12, 0x34, 0xAB, 0xCD, 0x00, 0x01]))

    def test_words_from_header_refuses_a_word_over_16_bits_and_empty_tables(self):
        with self.assertRaises(cartemu.CartError):
            cartemu.words_from_header("{ 0x12345 }")
        with self.assertRaises(cartemu.CartError):
            cartemu.words_from_header("{ }")

    def test_rom_from_raw_image_is_returned_as_it_is(self):
        raw = bytes([0xAB, 0xCD, 0xEF, 0x42, 0x00, 0xFF])
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "rom.bin")
            with open(p, "wb") as f:
                f.write(raw)
            self.assertEqual(cartemu.rom_from(p), raw)


class ImageTests(unittest.TestCase):
    def test_image_is_128k_and_starts_with_rom(self):
        rom, info = synthetic()
        img = cartemu.Cartridge(rom, info, "/card").image()
        self.assertEqual(len(img), 131072)
        self.assertEqual(img[:len(rom)], rom)
        self.assertEqual(img[len(rom):0x2800], bytes(0x2800 - len(rom)))

    def test_oversize_rom_is_refused(self):
        rom, info = synthetic()
        with self.assertRaises(cartemu.CartError):
            cartemu.Cartridge(rom + bytes(0x2800), info, "/card")

    def test_image_presets_match_protocol(self):
        rom, info = synthetic()
        img = cartemu.Cartridge(rom, info, "/card").image()
        # P1.3 and P2.4: sentinel 0 (NOP); token and seed are two different values, the seed is the token ^ $DEADBEEF
        self.assertEqual(long_at(img, 0xFA2800), 0)
        token, seed = long_at(img, 0xFA2804), long_at(img, 0xFA2808)
        self.assertNotEqual(token, seed)
        self.assertEqual(seed, token ^ 0xDEADBEEF)
        # P1.1: $FA280C reserved, zero; P1.2: the 60 shared-variable slots start out zero
        self.assertEqual(long_at(img, 0xFA280C), 0)
        self.assertEqual(img[0x2810:0x2900], bytes(240))
        # P1.6: the high-resolution translation table, 256 words, every bit of b doubled
        for b in range(256):
            want = 0
            for k in range(8):
                if b >> k & 1:
                    want |= 3 << (2 * k)
            off = 0x2900 + 2 * b
            self.assertEqual(struct.unpack(">H", img[off:off + 2])[0], want, f"entry {b:#04x}")
        self.assertEqual(struct.unpack(">H", img[0x2900 + 2 * 0xFF:0x2900 + 2 * 0xFF + 2])[0], 0xFFFF)
        # everything between the table and the end of the image (results, runner area, framebuffer, ROM3) is zero
        self.assertEqual(img[0x2B00:], bytes(0x20000 - 0x2B00))


class CommandTests(unittest.TestCase):
    def cmd(self, token, write=False):
        return cartemu.Command("gemdrive-ram", write, 0x43E, 2, {"d3": 64}, None, token)

    def test_command_acknowledges_with_token_last(self):
        rom, info = synthetic()
        cart = cartemu.Cartridge(rom, info, "/card")
        token = long_at(cart.image(), 0xFA2808)
        writes = cart.command(self.cmd(token))
        self.assertEqual(writes[-1], (0xFA2804, struct.pack(">I", token)))
        self.assertEqual(writes[-2][0], 0xFA2808)
        fresh = struct.unpack(">I", writes[-2][1])[0]
        self.assertNotEqual(fresh, token)

    def test_next_token_chain_never_repeats_the_acknowledged_one(self):
        rom, info = synthetic()
        cart = cartemu.Cartridge(rom, info, "/card")
        token = long_at(cart.image(), 0xFA2808)
        for _ in range(50):
            writes = cart.command(self.cmd(token, write=True))
            nxt = struct.unpack(">I", writes[-2][1])[0]
            self.assertNotEqual(nxt, token)
            self.assertEqual(writes[-1][0], 0xFA2804)
            token = nxt

    def test_a_token_equal_to_the_fresh_candidate_is_skipped(self):
        rom, info = synthetic()
        cart = cartemu.Cartridge(rom, info, "/card")
        first = cart.command(self.cmd(long_at(cart.image(), 0xFA2808)))
        cart2 = cartemu.Cartridge(rom, info, "/card")
        candidate = struct.unpack(">I", first[-2][1])[0]
        writes = cart2.command(self.cmd(candidate))
        self.assertNotEqual(struct.unpack(">I", writes[-2][1])[0], candidate)

    def test_card_is_a_keyword_parameter(self):
        rom, info = synthetic()
        self.assertEqual(cartemu.Cartridge(rom=rom, info=info, card="/card").card, "/card")

    def test_poll_is_empty_in_this_task(self):
        rom, info = synthetic()
        self.assertEqual(cartemu.Cartridge(rom, info, "/card").poll(1.0), [])


class SiteTests(unittest.TestCase):
    def test_known_build_sites_follow_section_8(self):
        info = cartemu.KNOWN_ROMS[KNOWN_SHA]
        by = {s.copy: s for s in info.sites}
        self.assertEqual(len(by), 6)
        g = by["gemdrive-ram"]
        self.assertEqual((g.send, g.wsend, g.wait), (0xF519C, 0xF527A, (0xF5264, 0xF5388)))
        c = by["cart-main"]
        self.assertEqual((c.send, c.wsend, c.wait), (0xFA03C2, 0xFA04A0, (0xFA048A, 0xFA05AE)))
        r = by["runner-ram"]
        self.assertEqual((r.send, r.wsend, r.wait), (0xF603A, 0xF6118, (0xF6102, 0xF6226)))
        m = by["main-ram"]
        self.assertEqual((m.send, m.wsend, m.wait), (0xF7378, 0xF7456, (0xF7440, 0xF7564)))
        # the RAM copies sit at fixed offsets from the cartridge copy of the same code
        self.assertEqual(by["cart-gemdrive"].send, 0xFA199C)
        self.assertEqual(by["cart-runner"].wait, (0xFA2502, 0xFA2626))

    def test_every_site_address_is_distinct(self):
        info = cartemu.KNOWN_ROMS[KNOWN_SHA]
        addrs = [a for s in info.sites for a in (s.send, s.wsend, *s.wait)]
        self.assertEqual(len(addrs), len(set(addrs)))

    @need_rom
    def test_cartridge_copy_sites_hold_the_instructions_section_8_names(self):
        rom, info = cartemu.load_rom(REAL_ROM)
        for s in info.sites:
            if s.send < 0xFA0000:
                continue
            at = lambda a, n: rom[a - 0xFA0000:a - 0xFA0000 + n]
            self.assertEqual(at(s.send, 6), bytes.fromhex("243900FA2808"), s.copy)
            self.assertEqual(at(s.send + 6, 2), bytes.fromhex("5841"), s.copy)
            self.assertEqual(at(s.wsend, 6), bytes.fromhex("243900FA2808"), s.copy)
            self.assertEqual(at(s.wsend + 6, 6), bytes.fromhex("CCBC0000FFFF"), s.copy)
            self.assertEqual(at(s.wait[0], 2), bytes.fromhex("7000"), s.copy)
            self.assertEqual(at(s.wait[1], 2), bytes.fromhex("7000"), s.copy)


class RomVerbTests(unittest.TestCase):
    def run_rom(self, argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cartemu.main(["cartemu.py", *argv])
        lines = [json.loads(l) for l in out.getvalue().splitlines()]
        return code, lines

    @need_rom
    def test_rom_verb_from_a_header_writes_a_checked_image(self):
        rom, _ = cartemu.load_rom(REAL_ROM)
        words = ", ".join(f"0x{rom[i]:02X}{rom[i + 1]:02X}" for i in range(0, len(rom), 2))
        with tempfile.TemporaryDirectory() as d:
            src, dst = os.path.join(d, "rom.h"), os.path.join(d, "out", "devops.rom")
            with open(src, "w") as f:
                f.write(f"unsigned short rom[] = {{ {words} }};\n")
            code, lines = self.run_rom(["rom", "--from", src, "--out", dst])
            self.assertEqual(code, 0)
            self.assertEqual(lines[0]["ev"], "cart_rom")
            self.assertTrue(lines[0]["ok"])
            self.assertEqual(lines[0]["sha256"], KNOWN_SHA)
            self.assertEqual(lines[0]["version"], "1.1.0")
            self.assertEqual(lines[0]["file"], dst)
            with open(dst, "rb") as f:
                self.assertEqual(f.read(), rom)

    def test_rom_verb_refuses_an_unknown_image_and_writes_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            src, dst = os.path.join(d, "x.bin"), os.path.join(d, "devops.rom")
            with open(src, "wb") as f:
                f.write(bytes([0xAB, 0xCD, 0xEF, 0x42]))
            code, lines = self.run_rom(["rom", "--from", src, "--out", dst])
            self.assertEqual(code, 1)
            self.assertFalse(lines[0]["ok"])
            self.assertIn(hashlib.sha256(bytes([0xAB, 0xCD, 0xEF, 0x42])).hexdigest(), lines[0]["error"])
            self.assertFalse(os.path.exists(dst))

    def test_rom_verb_needs_from(self):
        with contextlib.redirect_stderr(io.StringIO()):
            code, _ = self.run_rom(["rom"])
        self.assertEqual(code, 4)


if __name__ == "__main__":
    unittest.main()
