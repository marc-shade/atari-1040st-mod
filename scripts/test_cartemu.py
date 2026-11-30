"""Tests of scripts/cartemu.py: ROM lookup and parsing, the cartridge image with its preset cells (protocol reference
sections 1 and 2.4), the acknowledgement order, and the rom verb. Tests of the known build run where
$ATARI_HOME/cart/devops.rom exists and skip, with a reason, where it does not. The image is never embedded here."""
import contextlib
import hashlib
import io
import itertools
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


# A made-up 8x8 font, not any real one: glyph c is seven rows of the byte c and an empty eighth row, so every glyph
# (and every inverted glyph, whose eighth row is $FF) can be read back from the framebuffer unambiguously.
FONT = b"".join(bytes([c] * 7 + [0]) for c in range(256))
FB = 0xFAE0C0                       # P 1.1 / 1.6: the 320 x 200 framebuffer, 40 bytes a row
SLOT = lambda i: 0xFA2810 + 4 * i   # P 1.2
TOS100 = "/data/retro/roms/tos100-own-1040st-20261025.img"
TOS104 = "/data/retro/roms/tos104us.img"


def apply(img, writes):
    img = bytearray(img)
    for addr, data in writes:
        img[addr - 0xFA0000:addr - 0xFA0000 + len(data)] = data
    return img


def natural_fb(img):
    """the framebuffer as the ST shows it: P 1.6 says the ST byte-rotates each word, so the image holds pairs swapped"""
    raw = img[FB - 0xFA0000:FB - 0xFA0000 + 8000]
    return bytes(raw[i ^ 1] for i in range(8000))


def text_row(img, row):
    """(text, reverse flags) of character row 0..24 (24 is the information strip at y 192..199), read with FONT"""
    fb = natural_fb(img)
    chars, rev = [], []
    for col in range(40):
        cell = bytes(fb[(row * 8 + r) * 40 + col] for r in range(8))
        if cell[7] == 0 and cell[:7] == bytes([cell[0]] * 7):
            chars.append(chr(cell[0]))
            rev.append(False)
        elif cell[7] == 0xFF and cell[:7] == bytes([cell[0]] * 7):
            chars.append(chr(cell[0] ^ 0xFF))
            rev.append(True)
        else:
            raise AssertionError(f"row {row} column {col} holds no glyph of the test font: {cell.hex()}")
    return "".join(chars), rev


def screen_text(img):
    return [text_row(img, r)[0] for r in range(25)]


TOKENS = itertools.count(0x11110000)


def key(ascii_code, scan=0, shift=0, token=None):
    """a KEYSTROKE command (P 3.1 step 6): d3 = the Cnecin long, ASCII in bits 0-7, scan code 16-23, shift 24-31.
    Each call is a new request with its own token (the seed the last answer left), unless token is given."""
    d3 = (shift << 24) | (scan << 16) | ascii_code
    return cartemu.Command("main-ram", False, 0x0001, 4, {"d0": 1, "d1": 4, "d3": d3, "d4": 0, "d5": 0, "d6": 0,
                                                         "a4": 0}, None, next(TOKENS) if token is None else token)


def hello(phystop=0x100000, kb=1024, screen=0xF8000, token=0xC48682A2):
    """GEMDRIVE HELLO (P 3.1 step 2): d3 Physbase, d4 phystop, d5 RAM in KB"""
    return cartemu.Command("cart-main", False, 0x0450, 12, {"d0": 0x450, "d1": 12, "d3": screen, "d4": phystop,
                                                            "d5": kb, "d6": 0, "a4": 0}, None, token)


def sentinel_writes(writes):
    return [struct.unpack(">I", d)[0] for a, d in writes if a == 0xFA2800]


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

    def test_poll_writes_nothing_while_the_countdown_shows_the_same_second(self):
        rom, info = synthetic()
        cart = cartemu.Cartridge(rom, info, "/card", clock=lambda: 50.0, font=FONT)
        self.assertEqual(cart.poll(50.0), [])
        self.assertEqual(cart.poll(50.9), [])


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


class SetupScreenTests(unittest.TestCase):
    """P 3.2 to 3.4: the RP draws the menu into the framebuffer; keys reach it as KEYSTROKE; the countdown"""

    def cart(self, t=0.0):
        rom, info = synthetic()
        self.now = t
        return cartemu.Cartridge(rom, info, "/host/card", clock=lambda: self.now, font=FONT)

    def booted(self, t=0.0):
        """a cartridge after the ST's HELLO, with its image as the ST sees it"""
        cart = self.cart(t)
        img = apply(cart.image(), cart.command(hello()))
        return cart, img

    def message(self, img):
        return screen_text(img)[20].strip()

    def test_setup_screen_written_at_boot(self):
        cart = self.cart()
        img = cart.image()
        rows = screen_text(img)
        self.assertEqual(cart.mode, "setup")
        # P 3.2: the two prompt rows, verbatim
        self.assertEqual(rows[22].rstrip(), "[G]EMDRIVE r[U]nner [X] Booster")
        self.assertEqual(rows[23].rstrip(), "Select an option:")
        self.assertTrue(rows[23].startswith("Select an option: "))
        # row 0: the title in reverse video, the whole row
        title, rev = text_row(img, 0)
        self.assertTrue(all(rev), "row 0 is reverse video")
        self.assertIn("DevOps", title)
        # row 2 GEMDRIVE / card status, then the settings rows: the folder and drive D:
        self.assertIn("GEMDRIVE", rows[2])
        self.assertTrue(any("/host/card" in r for r in rows[3:20]), rows)
        self.assertTrue(any("D:" in r for r in rows[3:20]), rows)
        # the information strip (y 192..199) shows the countdown, 20 s at power-on
        self.assertIn("20", rows[24])
        # P 1.6: the RP writes raw bytes, so the ST sees each pair swapped: column 0's glyph sits at the odd byte
        raw = img[FB - 0xFA0000:]
        self.assertEqual(raw[22 * 8 * 40 + 1], ord("["))
        self.assertEqual(raw[22 * 8 * 40 + 0], ord("G"))

    def test_without_a_font_the_framebuffer_stays_empty(self):
        rom, info = synthetic()
        img = cartemu.Cartridge(rom, info, "/card").image()
        self.assertEqual(img[FB - 0xFA0000:FB - 0xFA0000 + 8000], bytes(8000))

    def test_hello_writes_the_slots_of_section_3_4_and_redraws(self):
        cart = self.cart()
        writes = cart.command(hello())
        img = apply(cart.image(), writes)
        self.assertEqual(writes[-1], (0xFA2804, struct.pack(">I", 0xC48682A2)))           # the token last
        self.assertEqual(long_at(img, SLOT(10)), 0xF4000)       # reloc = screen - $4000
        self.assertEqual(long_at(img, SLOT(11)), 0xF4000)       # memtop = reloc
        self.assertEqual(long_at(img, SLOT(12)), 3)             # drive D: (ruling: fixed D)
        self.assertEqual(long_at(img, SLOT(13)), 0x44)          # its letter in the low byte
        self.assertEqual(long_at(img, SLOT(14)), 0)             # reentry lock free
        self.assertEqual(long_at(img, SLOT(15)), 64)            # first handle
        self.assertEqual(long_at(img, SLOT(16)), 0x70)          # hook vector: vbl, the default
        text = "\n".join(screen_text(img))
        self.assertIn("$F4000", text)
        self.assertIn("$100000", text)
        self.assertNotIn("(!)", text)
        # P 3.4 step 1: phystop that is not d5 KB is flagged
        cart2 = self.cart()
        img2 = apply(cart2.image(), cart2.command(hello(kb=512)))
        self.assertIn("(!)", "\n".join(screen_text(img2)))

    def test_reloc_is_rounded_down_to_a_multiple_of_4(self):
        cart = self.cart()
        img = apply(cart.image(), cart.command(hello(screen=0xF8003)))
        self.assertEqual(long_at(img, SLOT(10)), 0xF4000)

    def test_key_g_selects_gemdrive(self):
        cart, img = self.booted()
        writes = cart.command(key(ord("g"), 0x22))
        self.assertEqual(sentinel_writes(writes), [4])
        self.assertLess([a for a, _ in writes].index(0xFA2800), [a for a, _ in writes].index(0xFA2804))
        self.assertEqual(writes[-1][0], 0xFA2804)
        self.assertEqual(cart.mode, "gemdrive")
        # shifted G as well (P 3.3: shift only changes the case)
        cart2, _ = self.booted()
        self.assertEqual(sentinel_writes(cart2.command(key(ord("G"), 0x22, shift=1))), [4])
        self.assertEqual(cart2.mode, "gemdrive")

    def test_key_g_before_hello_is_refused(self):
        cart = self.cart()                                       # P 3.3 launch gate: no HELLO yet
        writes = cart.command(key(ord("g"), 0x22))
        self.assertEqual(sentinel_writes(writes), [])
        self.assertEqual(cart.mode, "setup")
        self.assertIn("HELLO", self.message(apply(cart.image(), writes)))

    def test_key_u_starts_runner(self):
        cart, _ = self.booted()
        writes = cart.command(key(ord("u"), 0x16))
        self.assertEqual(sentinel_writes(writes), [5])
        self.assertEqual(writes[-1][0], 0xFA2804)
        self.assertEqual(cart.mode, "runner")

    def hook_row(self, img):
        return next(r for r in screen_text(img) if r.startswith("Hook:"))

    def test_key_v_toggles_hook_vector(self):
        """P 3.3: v toggles the setting (the menu shows it at once); P 3.4 / 1.2: only HELLO writes slot 16"""
        cart, img = self.booted()
        self.assertEqual(long_at(img, SLOT(16)), 0x70)
        writes = cart.command(key(ord("v"), 0x2F))
        self.assertNotIn(SLOT(16), [a for a, _ in writes])
        img = apply(img, writes)
        self.assertEqual(long_at(img, SLOT(16)), 0x70)
        self.assertIn("etv_timer ($400)", self.hook_row(img))
        self.assertEqual(self.message(img), "Hook: etv_timer from the next reset")
        self.assertEqual(sentinel_writes(writes), [])
        self.assertEqual(cart.mode, "setup")
        img = apply(img, cart.command(key(ord("V"), 0x2F, shift=2)))
        self.assertIn("vbl ($70)", self.hook_row(img))
        self.assertEqual(long_at(img, SLOT(16)), 0x70)
        # the next HELLO (an ST reset) writes the setting
        img = apply(img, cart.command(key(ord("v"), 0x2F)))
        self.assertEqual(long_at(img, SLOT(16)), 0x70)
        img = apply(img, cart.command(hello(token=0x22220000)))
        self.assertEqual(long_at(img, SLOT(16)), 0x400)

    def test_v_repeated_with_the_same_token_toggles_once(self):
        """P 2.5 / P 9 item 8: retries of an unanswered frame carry its token and are dropped, not applied again"""
        cart, img = self.booted()
        v = key(ord("v"), 0x2F, token=0x33330000)
        first = cart.command(v)
        self.assertEqual(first[-1], (0xFA2804, struct.pack(">I", 0x33330000)))   # one acknowledgement, token last
        self.assertTrue(cart.repeat(v))
        self.assertIsNone(cart.command(v))
        self.assertIsNone(cart.command(key(ord("v"), 0x2F, token=0x33330000)))
        img = apply(img, first)
        self.assertIn("etv_timer", self.hook_row(img))
        # a new press carries a new token (the seed the answer left): it toggles back
        img = apply(img, cart.command(key(ord("v"), 0x2F, token=struct.unpack(">I", first[-2][1])[0])))
        self.assertIn("vbl", self.hook_row(img))
        # the same token with another payload, or from another code copy, is another request
        self.assertFalse(cart.repeat(key(ord("o"), 0x18, token=0x33330000)))
        other = cartemu.Command("gemdrive-ram", False, 0x0001, 4, dict(v.regs), None, 0x33330000)
        self.assertFalse(cart.repeat(other))

    def power_on_image(self):
        """the cartridge memory as Hatari reloads it from the power-on image file on a cold reset"""
        return self.cart().image()

    def assert_full_menu(self, writes, img, cart):
        blocks = [d for a, d in writes if a == FB]
        self.assertEqual([len(d) for d in blocks], [8000], "HELLO redraws the whole framebuffer (P 3.4 step 7)")
        rows = screen_text(img)
        self.assertIn("$F4000", next(r for r in rows if r.startswith("Reloc:")))
        self.assertEqual(rows[22].rstrip(), "[G]EMDRIVE r[U]nner [X] Booster")

    def test_second_hello_in_setup_redraws_the_menu_and_keys_still_launch(self):
        cart, img = self.booted()
        cart.command(key(ord("o"), 0x18))                       # stops the countdown, says o is not emulated
        writes = cart.command(hello(token=0x44440000))           # a cold reset: memory back to the power-on image
        img = apply(self.power_on_image(), writes)
        self.assert_full_menu(writes, img, cart)
        self.assertEqual(sentinel_writes(writes), [])
        self.assertEqual(screen_text(img)[24].strip(), "Countdown stopped")
        self.assertEqual(cart.mode, "setup")
        self.assertEqual(sentinel_writes(cart.command(key(ord("g"), 0x22))), [4])
        self.assertEqual(cart.mode, "gemdrive")

    def test_second_hello_after_g_keeps_gemdrive(self):
        """the RP keeps sentinel 4 in its memory across an ST reset (nothing in P 3.4 or 9 clears it), so the ST
        installs GEMDRIVE again at check_commands (P 3.1 step 5); HELLO writes the slots and redraws the menu"""
        cart, img = self.booted()
        img = apply(img, cart.command(key(ord("g"), 0x22)))
        writes = cart.command(hello(token=0x55550000))
        self.assertEqual(sentinel_writes(writes), [])
        self.assertEqual(long_at(apply(img, writes), 0xFA2800), 4)          # a warm reset keeps the memory
        img = apply(self.power_on_image(), writes)
        self.assert_full_menu(writes, img, cart)
        self.assertEqual(long_at(img, SLOT(10)), 0xF4000)
        self.assertEqual(cart.mode, "gemdrive")
        self.assertEqual(sentinel_writes(cart.command(key(ord("u"), 0x16))), [])  # the menu is over

    def test_second_hello_in_runner_mode_keeps_runner(self):
        cart, img = self.booted()
        img = apply(img, cart.command(key(ord("u"), 0x16)))
        writes = cart.command(hello(token=0x66660000))
        self.assertEqual(sentinel_writes(writes), [])
        self.assertEqual(long_at(apply(img, writes), 0xFA2800), 5)
        self.assert_full_menu(writes, apply(self.power_on_image(), writes), cart)
        self.assertEqual(cart.mode, "runner")

    def test_key_x_says_not_emulated(self):
        cart, img = self.booted()
        writes = cart.command(key(ord("x"), 0x2D))
        img = apply(img, writes)
        self.assertEqual(sentinel_writes(writes), [])            # no RESET: the setup screen stays up
        self.assertEqual(cart.mode, "setup")
        self.assertEqual(self.message(img), "Booster is not emulated")
        self.assertIn("Booster", cart.not_emulated)

    def test_keys_o_d_r_t_print_a_line_and_are_listed(self):
        for ch in "odrt":
            cart, img = self.booted()
            writes = cart.command(key(ord(ch)))
            img = apply(img, writes)
            self.assertEqual(sentinel_writes(writes), [], ch)
            self.assertIn("not emulated", self.message(img), ch)
        for name in ("Booster", "File Manager", "Drives Emulator", "debug window"):
            self.assertIn(name, cartemu.Cartridge.not_emulated)
        self.assertEqual(sum(1 for n in cartemu.Cartridge.not_emulated if n.startswith("setup key")), 4)

    def test_terminal_start_is_not_emulated(self):
        cart, img = self.booted()
        c = cartemu.Command("main-ram", False, 0x0000, 0, {"d0": 0, "d1": 0, "d3": 0, "d4": 0, "d5": 0, "d6": 0,
                                                           "a4": 0}, None, 0x2222)
        writes = cart.command(c)
        self.assertEqual(sentinel_writes(writes), [])
        self.assertIn("not emulated", self.message(apply(img, writes)))
        self.assertEqual(writes[-1], (0xFA2804, struct.pack(">I", 0x2222)))

    def test_countdown_starts_runner_after_20_s(self):
        cart, img = self.booted(t=100.0)
        img = apply(img, cart.poll(105.0))
        self.assertIn("15", screen_text(img)[24])
        img = apply(img, cart.poll(119.9))
        self.assertIn(" 1 ", screen_text(img)[24] + " ")
        self.assertEqual(cart.mode, "setup")
        writes = cart.poll(120.0)
        self.assertEqual(sentinel_writes(writes), [5])           # P 3.3: at 0 the RP does the same as U
        self.assertNotIn(0xFA2804, [a for a, _ in writes])       # no acknowledgement: nothing was asked
        self.assertEqual(cart.mode, "runner")
        self.assertEqual(sentinel_writes(cart.poll(125.0)), [])

    def test_any_key_stops_the_countdown(self):
        cart, img = self.booted(t=0.0)
        img = apply(img, cart.command(key(ord("z"), 0x2C)))
        img = apply(img, cart.poll(30.0))
        self.assertEqual(cart.mode, "setup")
        self.assertNotIn("20", screen_text(img)[24])

    def test_keys_after_the_setup_screen_change_nothing(self):
        cart, _ = self.booted()
        cart.command(key(ord("g")))
        writes = cart.command(key(ord("u")))
        self.assertEqual(sentinel_writes(writes), [])
        self.assertEqual(cart.mode, "gemdrive")

    def test_reentry_lock_and_unlock_set_slot_14(self):
        cart, img = self.booted()
        mk = lambda n: cartemu.Command("gemdrive-ram", False, n, 0, {"d0": n, "d1": 0, "d3": 0, "d4": 0, "d5": 0,
                                                                     "d6": 0, "a4": 0}, None, 0x3333 + n)
        writes = cart.command(mk(0x403))                        # P 4.1: LOCK sets slot 14 to 1, before the token
        self.assertEqual(long_at(apply(img, writes), SLOT(14)), 1)
        self.assertEqual(writes[-1][0], 0xFA2804)
        img = apply(img, writes)
        self.assertEqual(long_at(apply(img, cart.command(mk(0x404))), SLOT(14)), 0)


class FontTests(unittest.TestCase):
    def fake_tos(self, base=0xFC0000, name=b"8x8 system font", width=256, height=8, dat=0x2000):
        rom = bytearray(0x30000)
        struct.pack_into(">I", rom, 8, base)                   # os_beg, where the ROM is mapped
        h = 0x1000
        struct.pack_into(">hh", rom, h, 1, 9)
        rom[h + 4:h + 4 + len(name)] = name
        struct.pack_into(">hh", rom, h + 36, 0, 255)            # first and last character
        struct.pack_into(">IIIhh", rom, h + 68, 0, 0, base + dat, width, height)
        for c in range(256):                                    # row-major: row r of character c at dat + r*256 + c
            for r in range(8):
                rom[0x2000 + r * 256 + c] = (c + r) & 0xFF
        return rom

    def write(self, data):
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        p = os.path.join(d, "tos.img")
        with open(p, "wb") as f:
            f.write(data)
        return p

    def test_font_is_glyph_major(self):
        font = cartemu.tos_font(self.write(self.fake_tos()))
        self.assertEqual(len(font), 2048)
        for c in (0, 0x41, 255):
            self.assertEqual(font[c * 8:c * 8 + 8], bytes((c + r) & 0xFF for r in range(8)))

    def test_font_refused_with_reasons(self):
        for data, words in ((bytes(0x30000), "8x8 system font"),
                            (self.fake_tos(width=192), "8 rows of 256"),
                            (self.fake_tos(dat=0x2F900), "outside"), (self.fake_tos(dat=-0x10), "outside")):
            with self.assertRaises(cartemu.CartError) as cm:
                cartemu.tos_font(self.write(data))
            self.assertIn(words, str(cm.exception))
        with self.assertRaises(cartemu.CartError):
            cartemu.tos_font("/nonexistent/tos.img")

    @unittest.skipUnless(os.path.isfile(TOS100) and os.path.isfile(TOS104), "the TOS 1.00 and 1.04 images are absent")
    def test_real_tos_fonts(self):
        for p in (TOS100, TOS104):
            font = cartemu.tos_font(p)
            self.assertEqual(len(font), 2048, p)
            self.assertEqual(font[0x20 * 8:0x21 * 8], bytes(8), p)                 # space is empty
            under = font[ord("_") * 8:ord("_") * 8 + 8]
            self.assertEqual(under[:5], bytes(5), p)                               # underscore: ink low only
            self.assertTrue(any(under[5:]), p)
            glyphs = {font[c * 8:c * 8 + 8] for c in range(0x21, 0x7F)}
            self.assertEqual(len(glyphs), 0x7F - 0x21, p)                          # printable ASCII all distinct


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


# P 1.5 and 5: the runner area, its sentinels, its frames. Written here from the reference, not taken from the model.
RUN_PATH, RUN_CMDLINE, RUN_REZ, RUN_BASEPAGE, ADV_BUF = 0xFA4300, 0xFA4380, 0xFA4490, 0xFA4494, 0xFA6B00
(S_EXECUTE, S_CD, S_RES, S_MEMINFO, S_LOAD, S_EXEC, S_UNLOAD) = range(0x0502, 0x0509)
S_ADV_RESET, S_ADV_MEMINFO, S_ADV_JUMP, S_ADV_LOAD = 0x0601, 0x0603, 0x0604, 0x0605
(DONE_EXECUTE, DONE_CD, DONE_HELLO, DONE_RES, DONE_MEMINFO, DONE_LOAD, DONE_EXEC, DONE_UNLOAD) = range(0x0582, 0x058A)
ADV_JUMP_DONE, ADV_CHUNK_DONE = 0x0680, 0x0681
RUN_TOKENS = itertools.count(0x22220000)


def frame(cmd, d3=0, buf=None, token=None, site="runner-ram"):
    """a frame from the runner's RAM copy (P 8.2: DONE frames and ISR frames both come from it)"""
    regs = {"d0": cmd, "d1": 4, "d3": d3 & 0xFFFFFFFF, "d4": 0, "d5": 0, "d6": 0, "a4": 0}
    return cartemu.Command(site, buf is not None, cmd, len(buf) if buf is not None else 4, regs,
                           None if buf is None else bytes(buf), next(RUN_TOKENS) if token is None else token)


def at(writes, addr):
    """the data of every write at addr, in order"""
    return [d for a, d in writes if a == addr]


def meminfo_struct(membot=0x0A000, memtop=0xF4000, phystop=0x100000, screen=0xF8000, run=0x9F00, b0=512, b1=512):
    """P 5.2: the 24-byte MEMINFO struct, big-endian"""
    return struct.pack(">IIIIIHH", membot, memtop, phystop, screen, run, b0, b1)


class RunnerTests(unittest.TestCase):
    """P 5 and 7.3: the runner requests (runner_post), the frames that answer them, the state records of P 5.3 and its
    rendering (P 7.3.1), the waits (P 7.3.4), the relaunch ticker (P 5.4), the advanced hook (P 5.5, 7.3.5, 7.3.6) and
    the debug window that is not emulated (P 6)"""

    def setUp(self):
        self.now = 1000.0
        self.card = tempfile.mkdtemp(prefix="cartrun-card-")
        self.addCleanup(__import__("shutil").rmtree, self.card, True)
        os.makedirs(os.path.join(self.card, "TOOLS"))
        with open(os.path.join(self.card, "TOOLS", "NOP0.TOS"), "wb") as f:
            f.write(b"\x60\x1a" + bytes(34))
        rom, info = synthetic()
        self.cart = cartemu.Cartridge(rom, info, self.card, clock=lambda: self.now)

    def ms(self):
        return int((self.now - 1000.0) * 1000)

    def runner(self, hook=0):
        """HELLO, U, then the runner's DONE_HELLO (P 5.1 step 3.4): installed, vector id hook (0 VBL, 1 etv_timer)"""
        self.cart.command(hello())
        self.assertEqual(sentinel_writes(self.cart.command(key(ord("u"), 0x16))), [5])
        self.answer(frame(DONE_HELLO, 1 | hook << 8))
        self.now += 1.0                                                # times in ms are non-zero from here

    def answer(self, c):
        """the writes ahead of the acknowledgement, which is checked: the seed, then the token, last (P 2.4)"""
        w = self.cart.command(c)
        self.assertEqual(w[-1], (0xFA2804, struct.pack(">I", c.token)))
        self.assertEqual(w[-2][0], 0xFA2808)
        return w[:-2]

    def post(self, request, **args):
        """runner_post, then the writes it leaves for the ST (poll drains them)"""
        r = self.cart.runner_post(request, **args)
        return r, self.cart.poll(self.now)

    def result(self, r):
        return self.cart.runner_result(r["ticket"])

    def state(self, *keys):
        st = self.cart.runner_state()
        return tuple(st[k] for k in keys) if keys else st

    def assert_done_resets_sentinel(self, writes):
        """P 5.2: the RP sets the sentinel back to 0 before it acknowledges"""
        self.assertEqual(sentinel_writes(writes), [0])

    def assert_refused(self, r, w, status, code, what=None):
        self.assertEqual((r["status"], r["body"]["ok"], r["body"]["code"], w), (status, False, code, []), what)

    def test_load_then_exec_reports_exit_code(self):
        self.runner()
        r, w = self.post("load", path="/tools/nop0.tos")
        self.assertTrue(r["pending"])
        self.assertEqual(at(w, RUN_PATH), [b"\\tools\\nop0.tos".ljust(128, b"\0")])   # P 7.3.2: as typed, / as \
        self.assertEqual(at(w, RUN_CMDLINE), [bytes(128)])                            # length byte 0
        self.assertEqual(sentinel_writes(w), [S_LOAD])
        self.assertEqual(self.state("busy", "last_command", "last_path", "last_started_at_ms", "last_finished_at_ms"),
                         (True, "PEXEC_LOAD", "/TOOLS/NOP0.TOS", 1000, None))         # P 5.3 submit, P 7.3.1
        self.assertIsNone(self.result(r))                                             # still waiting
        self.now += 0.25
        self.assert_done_resets_sentinel(self.answer(frame(DONE_LOAD, 0x7A000)))
        self.assertEqual(self.result(r),
                         {"status": 200, "body": {"ok": True, "loaded": True, "basepage": 0x7A000}, "headers": {}})
        self.assertEqual(self.state("busy", "loaded_basepage", "last_finished_at_ms"), (False, 0x7A000, 1250))
        r, w = self.post("exec")
        self.assertEqual((r["status"], r["body"]), (202, {"ok": True, "accepted": True}))
        self.assertEqual(at(w, RUN_BASEPAGE), [struct.pack(">I", 0x7A000)])
        self.assertEqual(sentinel_writes(w), [S_EXEC])
        self.assertEqual(self.state("busy", "last_command", "last_path", "last_exit_code"),
                         (True, "PEXEC_EXEC", "/TOOLS/NOP0.TOS", None))   # P 5.3: path left, exit code cleared
        self.assert_done_resets_sentinel(self.answer(frame(DONE_EXEC, 7)))
        self.assertEqual(self.state("busy", "last_exit_code", "loaded_basepage"), (False, 7, 0x7A000))
        self.post("exec")
        self.answer(frame(DONE_EXEC, -32))
        self.assertEqual(self.state("last_exit_code"), (-32,))                       # a signed 32-bit exit code

    def test_load_failures_and_the_load_wait_expiry(self):
        self.runner()
        r, _ = self.post("load", path="/TOOLS/NOP0.TOS")
        self.answer(frame(DONE_LOAD, -33))
        res = self.result(r)
        self.assertEqual((res["status"], res["body"]["code"], res["body"]["gemdos_errno"]), (422, "pexec_failed", -33))
        self.assertIsNone(self.result(r), "a result is handed over once")
        self.assertEqual(self.state("last_load_errno", "loaded_basepage", "busy"), (-33, None, False))
        r, _ = self.post("load", path="/TOOLS/NOP0.TOS")
        self.answer(frame(DONE_LOAD, 0))                               # P 5.3: a d3 of 0 is stored as errno 0
        self.assertEqual(self.result(r)["body"]["gemdos_errno"], 0)
        r, _ = self.post("load", path="/TOOLS/NOP0.TOS")
        self.now += 10.5                                               # P 7.3.4: load waits up to 10 s
        w = self.cart.poll(self.now)
        self.assert_refused(self.result(r), [], 504, "gateway_timeout")
        self.assertEqual(sentinel_writes(w), [], "an expiry leaves the sentinel as the handler set it")
        self.assertEqual(self.state("busy", "loaded_basepage", "last_load_errno", "last_finished_at_ms"),
                         (False, None, 0, self.ms()))                  # P 5.3: the made-up LOAD done with 0
        self.answer(frame(DONE_LOAD, 0x7A000))                         # late: stored all the same
        r, w = self.post("load", path="/TOOLS/NOP0.TOS")
        self.assert_refused(r, w, 409, "program_already_loaded")

    def test_unload(self):
        self.runner()
        for req in ("unload", "exec"):
            r, w = self.post(req)
            self.assert_refused(r, w, 409, "no_program_loaded", req)
        self.post("load", path="/TOOLS/NOP0.TOS")
        self.answer(frame(DONE_LOAD, 0x7A000))
        r, w = self.post("unload")
        self.assertEqual(at(w, RUN_BASEPAGE), [struct.pack(">I", 0x7A000)])
        self.assertEqual(sentinel_writes(w), [S_UNLOAD])
        self.assertEqual(self.state("last_command", "last_path"), ("PEXEC_UNLOAD", "/TOOLS/NOP0.TOS"))
        self.assert_done_resets_sentinel(self.answer(frame(DONE_UNLOAD, -40)))
        res = self.result(r)
        self.assertEqual((res["status"], res["body"]["code"], res["body"]["gemdos_errno"]), (422, "mfree_failed", -40))
        self.assertEqual(self.state("loaded_basepage", "last_load_errno"), (0x7A000, -40))
        r, _ = self.post("unload")
        self.answer(frame(DONE_UNLOAD, 0))
        self.assertEqual(self.result(r),
                         {"status": 200, "body": {"ok": True, "unloaded": True, "basepage": 0x7A000}, "headers": {}})
        self.assertEqual(self.state("loaded_basepage", "last_load_errno"), (None, None))
        self.post("load", path="/TOOLS/NOP0.TOS")
        self.answer(frame(DONE_LOAD, 0x7B000))
        r, _ = self.post("unload")
        self.now += 5.5                                                # P 7.3.4: unload waits up to 5 s
        self.assertEqual(sentinel_writes(self.cart.poll(self.now)), [])
        self.assert_refused(self.result(r), [], 504, "gateway_timeout")
        self.assertEqual(self.state("busy", "loaded_basepage", "last_load_errno"), (False, 0x7B000, -1))

    def test_run_posts_the_run_request(self):
        self.runner()
        self.post("res", rez="low")
        self.answer(frame(DONE_RES, 0))
        r, w = self.post("run", path="/TOOLS/NOP0.TOS", cmdline="A B")
        self.assertEqual((r["status"], r["body"]), (202, {"ok": True, "accepted": True}))
        self.assertEqual(at(w, RUN_PATH), [b"\\TOOLS\\NOP0.TOS".ljust(128, b"\0")])
        self.assertEqual(at(w, RUN_CMDLINE), [b"\x03A B".ljust(128, b"\0")])   # TOS form: the length byte first
        self.assertEqual(sentinel_writes(w), [S_EXECUTE])
        self.assertEqual(w[-1][0], 0xFA2800, "the cells first, the sentinel last")
        self.assertEqual(self.state("busy", "last_command", "last_path", "last_exit_code", "last_res_errno"),
                         (True, "EXECUTE", "/TOOLS/NOP0.TOS", None, 0))
        self.assert_done_resets_sentinel(self.answer(frame(DONE_EXECUTE, -32)))
        self.assertEqual(self.state("busy", "last_exit_code"), (False, -32))
        self.assertIsNotNone(self.state("last_finished_at_ms")[0])

    def test_run_checks_the_path_against_the_card(self):
        """P 7.3.2 and 7.3.3: the scanner's limits (422), the join to the cwd, the normalisation, the card"""
        os.makedirs(os.path.join(self.card, "D" * 60))
        with open(os.path.join(self.card, "D" * 60, "F" * 65), "wb") as f:
            f.write(b"\x60\x1a" + bytes(34))
        self.runner()
        for args, want in (({"path": "/TOOLS/NONE.TOS"}, (404, "not_found")),
                           ({"path": "/TOOLS"}, (404, "is_directory")),
                           ({"path": "/"}, (400, "bad_path")),
                           ({"path": ""}, (400, "bad_path")),                  # the cwd itself: "/" here
                           ({"path": "C:\\X.TOS"}, (404, "not_found")),         # no drive letters: a name like any
                           ({"path": "/" + "A" * 127}, (422, "bad_json")),      # 128 bytes: the scanner's buffer
                           ({"path": "A" * 127}, (400, "name_too_long")),       # joined to "/": 128 + terminator
                           ({"path": "/../X.TOS"}, (400, "bad_path")),
                           ({"path": "/TOOLS/%zz"}, (400, "bad_path")),
                           ({"path": "/TOOLS/%00"}, (400, "bad_path")),
                           ({"path": "/TOOLS/\x01"}, (400, "bad_path")),
                           ({"path": "/TOOLS/\u00e9"}, (400, "bad_path")),
                           ({"path": "/TOOLS/NOP0.TOS", "cmdline": "x" * 128}, (422, "bad_json")),
                           ({}, (422, "unprocessable")),
                           ({"path": 5}, (422, "unprocessable"))):
            r, w = self.post("run", **args)
            self.assert_refused(r, w, *want, args)
        self.assertEqual(self.state("busy", "last_command"), (False, None))
        for args, st_path, norm in (({"path": "/TOOLS/NOP0.TOS", "cmdline": "x" * 127}, b"\\TOOLS\\NOP0.TOS",
                                     "/TOOLS/NOP0.TOS"),
                                    ({"path": "/tools//./NOP0%2ETOS"}, b"\\tools\\\\.\\NOP0%2ETOS", "/TOOLS/NOP0.TOS"),
                                    ({"path": "/" + "D" * 60 + "/" + "f" * 65},          # 127 bytes: cut to 126
                                     (b"\\" + b"D" * 60 + b"\\" + b"f" * 65)[:126], "/" + "D" * 60 + "/" + "F" * 65)):
            r, w = self.post("run", **args)
            self.assertEqual(r["status"], 202, args)
            self.assertEqual(at(w, RUN_PATH), [st_path.ljust(128, b"\0")], args)
            self.assertEqual(self.state("last_path"), (norm,), args)
            if "cmdline" in args:
                self.assertEqual(at(w, RUN_CMDLINE), [b"\x7f" + b"x" * 127])
            self.answer(frame(DONE_EXECUTE, 0))

    def test_cd_then_relative_run(self):
        self.runner()
        self.assertEqual(self.state("cwd"), ("",))                    # P 7.3.1: never set, the empty string
        self.post("run", path="/TOOLS/NOP0.TOS")
        self.answer(frame(DONE_EXECUTE, 3))
        r, w = self.post("cd", path="/tools")
        self.assertEqual(r["status"], 202)
        self.assertEqual(at(w, RUN_PATH), [b"\\tools".ljust(128, b"\0")])
        self.assertEqual(sentinel_writes(w), [S_CD])
        self.assertEqual(self.state("cwd", "last_command", "last_path", "last_exit_code", "last_cd_errno"),
                         ("/TOOLS", "CD", "/TOOLS", 3, None))           # at once; the exit code left as it was
        self.assert_done_resets_sentinel(self.answer(frame(DONE_CD, 0)))
        self.assertEqual(self.state("last_cd_errno"), (0,))
        r, w = self.post("run", path="nop0.tos")                       # checked against the cwd, written as given
        self.assertEqual(r["status"], 202)
        self.assertEqual(at(w, RUN_PATH), [b"nop0.tos".ljust(128, b"\0")])
        self.assertEqual(self.state("last_path"), ("/TOOLS/NOP0.TOS",))
        self.answer(frame(DONE_EXECUTE, 0))
        for args, want in (({"path": "/NONE"}, (404, "not_found")),
                           ({"path": "/TOOLS/NOP0.TOS"}, (400, "bad_path")),   # P 7.3.3: a file is not a folder
                           ({"path": "A" * 121}, (400, "name_too_long"))):     # "/TOOLS/" + 121 + NUL: 129
            r, w = self.post("cd", **args)
            self.assert_refused(r, w, *want, args)
        self.post("cd", path="/")
        self.assertEqual(self.state("cwd"), ("/",))
        self.answer(frame(DONE_CD, -34))                               # P 5.3: reverted on a non-zero result
        self.assertEqual(self.state("cwd", "last_cd_errno"), ("/TOOLS", -34))

    def test_res(self):
        self.runner()
        self.post("run", path="/TOOLS/NOP0.TOS")
        self.answer(frame(DONE_EXECUTE, 3))
        r, w = self.post("res", rez="med")
        self.assertEqual(r["status"], 202)
        self.assertEqual(at(w, RUN_REZ), [struct.pack(">HH", 1, 0)])
        self.assertEqual(sentinel_writes(w), [S_RES])
        self.assertEqual(self.state("last_command", "last_path", "last_exit_code"), ("RES", None, 3))
        self.assert_done_resets_sentinel(self.answer(frame(DONE_RES, -1)))
        self.assertEqual(self.state("last_res_errno"), (-1,))
        self.post("res", rez="low")
        self.answer(frame(DONE_RES, 0))
        for args, want in (({"rez": "high"}, (400, "bad_request")), ({"rez": "lowlowlo"}, (422, "bad_json")),
                           ({}, (422, "unprocessable"))):
            r, w = self.post("res", **args)
            self.assert_refused(r, w, *want, args)

    def test_meminfo_roundtrip(self):
        self.runner()
        self.post("run", path="/TOOLS/NOP0.TOS")
        self.answer(frame(DONE_EXECUTE, 0))
        r, w = self.post("meminfo")
        self.assertTrue(r["pending"])
        self.assertEqual(sentinel_writes(w), [S_MEMINFO])
        self.assertEqual(self.state("busy", "last_command", "last_path"), (True, "MEMINFO", None))
        self.assert_done_resets_sentinel(self.answer(frame(DONE_MEMINFO, buf=meminfo_struct())))
        self.assertEqual(self.result(r),
                         {"status": 200, "headers": {},
                          "body": {"ok": True, "membottom": 0x0A000, "memtop": 0xF4000, "phystop": 0x100000,
                                   "screenmem": 0xF8000, "basepage": 0x9F00, "bank0_kb": 512, "bank1_kb": 512,
                                   "decoded": True}})
        self.assertEqual(self.state("busy")[0], False)
        self.assertEqual(self.state("meminfo")[0]["phystop"], 0x100000)
        r, _ = self.post("meminfo")
        self.now += 1.1                                                # P 7.3.4: waits up to 1 s
        self.assertEqual(sentinel_writes(self.cart.poll(self.now)), [])
        self.assert_refused(self.result(r), [], 504, "gateway_timeout")
        self.assertEqual(self.state("busy", "meminfo"),                # P 5.3: an all-zero struct, counted as present
                         (False, {"membottom": 0, "memtop": 0, "phystop": 0, "screenmem": 0, "basepage": 0,
                                  "bank0_kb": 0, "bank1_kb": 0, "decoded": False}))
        r, w = self.post("adv/meminfo")                                # P 7.3.5: a full MEMINFO submit, sentinel $0603
        self.assertEqual(sentinel_writes(w), [S_ADV_MEMINFO])
        self.assertEqual(self.state("busy", "last_command"), (True, "MEMINFO"))
        self.answer(frame(DONE_MEMINFO, buf=meminfo_struct(b0=0, b1=0)))
        self.assertFalse(self.result(r)["body"]["decoded"])
        self.assertEqual(self.state("busy"), (False,))

    def test_hello_resets_session(self):
        """Review focus (a): a HELLO mid-session (the ST reset, or Hatari restarted) closes the GEMDRIVE handles; with
        the runner active it clears busy, cwd and the cd errno and arms the relaunch at +200 ms (P 5.3, 5.4); the
        runner's DONE_HELLO then clears the rest of the session and cancels the ticker, and leaves the last command,
        its path, the exit code and the times"""
        self.runner()
        gem = cartemu.Command("gemdrive-ram", True, 0x043D, 18, {"d0": 0x43D, "d3": 0}, b"D:\\TOOLS\\NOP0.TOS\0",
                              next(RUN_TOKENS))
        handle = struct.unpack(">i", at(self.answer(gem), 0xFA2B94)[0])[0]
        self.assertEqual(handle, 64)
        self.post("cd", path="/TOOLS")
        self.answer(frame(DONE_CD, 0))
        self.post("res", rez="low")
        self.answer(frame(DONE_RES, -1))
        self.post("load", path="NOP0.TOS")
        self.answer(frame(DONE_LOAD, 0x7A000))
        self.post("exec")
        self.answer(frame(DONE_EXEC, 9))
        self.post("meminfo")
        self.answer(frame(DONE_MEMINFO, buf=meminfo_struct()))
        self.post("cd", path="/")
        self.assertEqual(self.state("busy"), (True,))
        before = self.state("last_command", "last_path", "last_exit_code", "last_started_at_ms")
        self.assertEqual(sentinel_writes(self.answer(hello(token=0x31313131))), [])
        self.assertEqual(self.state("active", "busy", "cwd", "last_cd_errno", "last_res_errno", "loaded_basepage"),
                         (True, False, "", None, -1, 0x7A000), "P 5.3: GEMDRIVE HELLO leaves res errno and basepage")
        self.assertIsNotNone(self.state("meminfo")[0])
        close = cartemu.Command("gemdrive-ram", False, 0x043E, 2, {"d0": 0x43E, "d3": handle}, None, next(RUN_TOKENS))
        self.assertEqual(at(self.answer(close), 0xFA2B98), [struct.pack(">i", -37)], "the handle was closed")
        self.now += 0.1
        self.assertEqual(sentinel_writes(self.cart.poll(self.now)), [])
        self.now += 0.15                                               # past +200 ms: sentinel 5 (P 5.4)
        self.assertEqual(sentinel_writes(self.cart.poll(self.now)), [5])
        self.now += 0.3
        self.assertEqual(sentinel_writes(self.cart.poll(self.now)), [])
        self.now += 0.25                                               # re-armed for 500 ms later
        self.assertEqual(sentinel_writes(self.cart.poll(self.now)), [5])
        self.assert_done_resets_sentinel(self.answer(frame(DONE_HELLO, 1)))
        self.assertEqual(self.state("busy", "cwd", "last_cd_errno", "last_res_errno", "loaded_basepage",
                                    "last_load_errno", "meminfo", "adv_installed", "hook_vector"),
                         (False, "", None, None, None, None, None, True, "vbl"))
        self.assertEqual(self.state("last_command", "last_path", "last_exit_code", "last_started_at_ms"), before)
        self.now += 5
        self.assertEqual(sentinel_writes(self.cart.poll(self.now)), [], "DONE_HELLO cancelled the ticker")

    def test_a_wait_across_an_st_reset_is_never_answered_by_the_next_session(self):
        """Review finding 1. The load and unload waits poll busy and the meminfo wait polls meminfo pending (P 7.3.4);
        a GEMDRIVE HELLO with the runner active clears busy (P 5.3), so the reset itself ends a load or unload wait:
        load answers 200 with basepage 0 (the LOAD submit cleared the load errno), unload 200 with the basepage it
        remembered. A meminfo wait is not ended by the GEMDRIVE HELLO and expires (504, the zero snapshot). A request
        posted after the reset gets its own frame's answer; the earlier one is never rewritten."""
        self.runner()
        first, _ = self.post("load", path="/TOOLS/NOP0.TOS")
        self.answer(hello(token=0x41414141))
        self.assertEqual(self.result(first),
                         {"status": 200, "body": {"ok": True, "loaded": True, "basepage": 0}, "headers": {}})
        self.answer(frame(DONE_HELLO, 1))
        second, _ = self.post("load", path="/TOOLS/NOP0.TOS")
        self.answer(frame(DONE_LOAD, 0x7A000))
        self.assertEqual(self.result(second)["body"]["basepage"], 0x7A000)
        self.assertIsNone(self.result(first))
        r, _ = self.post("unload")
        self.answer(hello(token=0x42424242))
        self.assertEqual(self.result(r)["body"], {"ok": True, "unloaded": True, "basepage": 0x7A000})
        self.answer(frame(DONE_UNLOAD, 0))                             # a late frame: state only, nobody answered
        self.answer(frame(DONE_HELLO, 1))
        r, _ = self.post("meminfo")
        self.answer(hello(token=0x43434343))
        self.assertIsNone(self.result(r))
        self.now += 1.1
        self.cart.poll(self.now)
        self.assertEqual(self.result(r)["body"]["code"], "gateway_timeout")
        self.answer(frame(DONE_HELLO, 1))
        self.assertIsNone(self.state("meminfo")[0], "DONE_HELLO clears the snapshot")
        r, _ = self.post("meminfo")                                    # DONE_HELLO inside the 1 s: no snapshot left
        self.answer(frame(DONE_HELLO, 1))
        self.assert_refused(self.result(r), [], 500, "no_snapshot")

    def test_one_handler_at_a_time_requests_queue_behind_a_wait(self):
        """P 7.3.4: nothing else runs in the RP's HTTP server while a handler waits, so a request posted meanwhile is
        served once the wait is over, in order; one frame never answers two requests"""
        self.runner()
        r1, w = self.post("load", path="/TOOLS/NOP0.TOS")
        r2, w2 = self.post("load", path="/TOOLS/NOP0.TOS")
        r3, w3 = self.post("state")
        self.assertEqual((r2["pending"], r3["pending"], w2, w3), (True, True, [], []))
        self.assertEqual(len({r1["ticket"], r2["ticket"], r3["ticket"]}), 3)
        self.answer(frame(DONE_LOAD, 0x7A000))
        self.assertEqual(self.result(r1)["body"]["basepage"], 0x7A000)
        self.assert_refused(self.result(r2), [], 409, "program_already_loaded")
        st = self.result(r3)
        self.assertEqual((st["status"], st["body"]["busy"], st["body"]["loaded_basepage"]), (200, False, 0x7A000))
        r4, _ = self.post("adv/meminfo")
        r5, w5 = self.post("exec")
        self.assertEqual(w5, [])
        self.answer(frame(DONE_MEMINFO, buf=meminfo_struct()))
        self.assertEqual(self.result(r4)["status"], 200)
        self.assertEqual(self.result(r5)["status"], 202)
        self.assertEqual(sentinel_writes(self.cart.poll(self.now)), [S_EXEC], "the queued exec went out after it")

    def test_any_frame_that_clears_busy_ends_a_load_wait(self):
        """QUIRKS wait_ends_on_any_busy_clear (P 7.3.4): a $0586 arriving during a load ends the load wait, which
        answers 200 with basepage 0; the done record leaves last_command as it was (P 5.3)"""
        self.runner()
        r, _ = self.post("load", path="/TOOLS/NOP0.TOS")
        self.answer(frame(DONE_MEMINFO, buf=meminfo_struct()))
        self.assertEqual(self.result(r)["body"], {"ok": True, "loaded": True, "basepage": 0})
        self.assertEqual(self.state("busy", "last_command"), (False, "PEXEC_LOAD"))

    def test_hello_before_the_runner_does_not_arm_the_ticker(self):
        self.cart.command(hello())
        self.now += 5
        self.assertEqual(self.cart.poll(self.now), [])
        self.assertEqual(self.state("active"), (False,))

    def test_inactive_runner_refuses(self):
        self.cart.command(hello())
        for req, args in (("run", {"path": "/TOOLS/NOP0.TOS"}), ("load", {"path": "/TOOLS/NOP0.TOS"}), ("exec", {}),
                          ("unload", {}), ("cd", {"path": "/"}), ("res", {"rez": "low"}), ("meminfo", {}),
                          ("reset", {}), ("adv/meminfo", {}), ("adv/jump", {"address": "0x1000"}),
                          ("adv/load", {"address": "0x1000", "data": b"ab"})):
            r, w = self.post(req, **args)
            self.assert_refused(r, w, 409, "runner_inactive", req)
        r, _ = self.post("state")
        self.assertEqual((r["status"], r["body"]["active"], r["body"]["busy"], r["body"]["cwd"]), (200, False, False, ""))
        r, _ = self.post("adv")
        self.assertEqual(r["body"], {"ok": True, "active": False, "installed": False, "hook_vector": "unknown"})

    def test_state_body_follows_section_7_3_1(self):
        self.runner()
        r, _ = self.post("state")
        self.assertEqual(r["status"], 200)
        self.assertEqual(list(r["body"]), ["ok", "active", "busy", "cwd", "last_command", "last_path",
                                           "last_exit_code", "last_cd_errno", "last_res_errno", "loaded_basepage",
                                           "last_load_errno", "last_started_at_ms", "last_finished_at_ms"])
        self.assertEqual(r["body"]["cwd"], "")
        self.assertEqual([k for k, v in r["body"].items() if v is None],
                         ["last_command", "last_path", "last_exit_code", "last_cd_errno", "last_res_errno",
                          "loaded_basepage", "last_load_errno", "last_started_at_ms", "last_finished_at_ms"])
        r, _ = self.post("adv")
        self.assertEqual(r["body"], {"ok": True, "active": True, "installed": True, "hook_vector": "vbl"})
        r, w = self.post("nonsense")
        self.assert_refused(r, w, 404, "not_found")

    def test_reset_request(self):
        self.runner()
        self.post("res", rez="low")
        self.answer(frame(DONE_RES, -1))
        self.post("run", path="/TOOLS/NOP0.TOS")
        self.answer(frame(DONE_EXECUTE, 3))
        self.post("cd", path="/TOOLS")                                 # busy, no DONE_CD
        self.now += 0.5
        r, w = self.post("reset")                                      # P 7.3.5: no busy check
        self.assertEqual((r["status"], r["body"]), (202, {"ok": True, "accepted": True}))
        self.assertEqual(sentinel_writes(w), [S_ADV_RESET])
        self.assertEqual(self.state("busy", "cwd", "last_command", "last_path", "last_exit_code", "last_cd_errno",
                                    "last_res_errno", "last_started_at_ms", "last_finished_at_ms"),
                         (False, "", "RESET", None, None, None, -1, self.ms(), self.ms()))
        self.now += 2.9
        self.assertEqual(sentinel_writes(self.cart.poll(self.now)), [])
        self.now += 0.2                                                # P 5.4: relaunch at +3 s
        self.assertEqual(sentinel_writes(self.cart.poll(self.now)), [5])

    def test_busy_while_command_outstanding(self):
        self.runner()
        self.post("run", path="/TOOLS/NOP0.TOS")
        for req, args in (("run", {"path": "/TOOLS/NOP0.TOS"}), ("load", {"path": "/TOOLS/NOP0.TOS"}), ("exec", {}),
                          ("unload", {}), ("cd", {"path": "/"}), ("res", {"rez": "low"}), ("meminfo", {})):
            r, w = self.post(req, **args)
            self.assertEqual((r["status"], r["body"], r["headers"], w), (503, None, {"Retry-After": "1"}, []), req)
        # QUIRKS adv_meminfo_full_submit and done_clears_busy_unchecked (P 7.3.5, 5.5): no busy check, yet a full
        # MEMINFO submit; its $0586 clears the busy flag the running program's EXECUTE set
        r, w = self.post("adv/meminfo")
        self.assertTrue(r["pending"])
        self.assertEqual(sentinel_writes(w), [S_ADV_MEMINFO])
        self.assertEqual(self.state("busy", "last_command", "last_path"), (True, "MEMINFO", None))
        self.answer(frame(DONE_MEMINFO, buf=meminfo_struct()))
        self.assertEqual(self.state("busy"), (False,))
        self.answer(frame(DONE_EXECUTE, 5))                            # stored under last_command MEMINFO
        self.assertEqual(self.state("last_command", "last_exit_code"), ("MEMINFO", 5))
        r, _ = self.post("run", path="/TOOLS/NOP0.TOS")
        self.assertEqual(r["status"], 202)

    def test_adv_load_needs_vbl_hook(self):
        """P 5.5 / 7.3.3: adv/jump and adv/load are refused unless DONE_HELLO reported the VBL vector (id 0)"""
        self.cart.command(hello())
        self.cart.command(key(ord("u"), 0x16))                         # active, no DONE_HELLO yet: "unknown"
        for req, args in (("adv/jump", {"address": "0x1000"}), ("adv/load", {"address": "0x1000", "data": b"ab"})):
            r, w = self.post(req, **args)
            self.assert_refused(r, w, 409, "wrong_hook", req)
        self.answer(frame(DONE_HELLO, 1 | 1 << 8))                     # etv_timer
        self.assertEqual(self.post("adv")[0]["body"]["hook_vector"], "etv_timer")
        r, w = self.post("adv/load", address="0x1000", data=b"ab")
        self.assert_refused(r, w, 409, "wrong_hook")
        self.answer(frame(DONE_HELLO, 0))                              # not installed: unknown
        self.assertEqual(self.post("adv")[0]["body"], {"ok": True, "active": True, "installed": False,
                                                       "hook_vector": "unknown"})
        r, w = self.post("adv/jump", address="0x1000")
        self.assert_refused(r, w, 409, "wrong_hook")
        self.answer(frame(DONE_HELLO, 1))                              # VBL
        self.now += 1.0
        r, w = self.post("adv/jump", address="0x7A01C")
        self.assertEqual(r["status"], 202)
        self.assertEqual(w, [(0xFA2854, struct.pack(">I", 0x7A01C)), (0xFA2800, struct.pack(">I", S_ADV_JUMP))])
        self.assertEqual(self.state("busy", "last_command", "last_started_at_ms", "last_finished_at_ms"),
                         (False, "JUMP", self.ms(), self.ms()))         # P 5.3: the JUMP record, busy untouched
        self.assert_done_resets_sentinel(self.answer(frame(ADV_JUMP_DONE)))
        for bad in ("0x7A01D", "0x1000000", "nope", "-2", "$1000", "", "0x", "12z"):
            r, w = self.post("adv/jump", address=bad)
            self.assert_refused(r, w, 400, "bad_request", bad)
        for args, want in (({}, (422, "unprocessable")), ({"address": "1" * 24}, (422, "bad_json"))):
            r, w = self.post("adv/jump", **args)
            self.assert_refused(r, w, *want, args)
        for text, value in (("4096", 4096), ("010000", 0o10000), ("0X1F0", 0x1F0), ("0", 0)):
            r, w = self.post("adv/jump", address=text)
            self.assertEqual((r["status"], at(w, 0xFA2854)), (202, [struct.pack(">I", value)]), text)

    def test_adv_load_streams_chunks(self):
        self.runner()
        data = bytes(range(256)) * 64 + b"xyz"                         # 16387 bytes: chunks of 8192, 8192, 3
        r, w = self.post("adv/load", address="0x20000", data=data)
        self.assertTrue(r["pending"])
        self.assertEqual(sentinel_writes(w), [S_ADV_MEMINFO], "no snapshot yet: a fresh one first")
        self.assertEqual(self.state("busy", "last_command"), (True, "MEMINFO"))   # P 7.3.5: a MEMINFO submit
        self.assert_done_resets_sentinel(self.answer(frame(DONE_MEMINFO, buf=meminfo_struct())))
        w = self.cart.poll(self.now)
        targets = []
        while sentinel_writes(w) == [S_ADV_LOAD]:
            chunk, target, n = at(w, ADV_BUF)[0], at(w, 0xFA2858)[0], at(w, 0xFA285C)[0]
            targets.append((struct.unpack(">I", target)[0], struct.unpack(">I", n)[0], chunk))
            self.assert_done_resets_sentinel(self.answer(frame(ADV_CHUNK_DONE)))
            w = self.cart.poll(self.now)
        self.assertEqual([(t, n) for t, n, _ in targets], [(0x20000, 8192), (0x22000, 8192), (0x24000, 3)])
        self.assertEqual(b"".join(c[:n] for _, n, c in targets), data)
        self.assertEqual(self.result(r),
                         {"status": 200, "body": {"ok": True, "loaded": True, "address": 0x20000, "bytes": len(data)},
                          "headers": {}})
        self.assertEqual(self.state("busy", "last_command", "last_started_at_ms", "last_finished_at_ms"),
                         (False, "LOAD", self.ms(), self.ms()))
        r, w = self.post("adv/load", address="0xFFFF0", data=b"0123456789abcdefg", size="16")  # ends at phystop
        self.assertEqual(sentinel_writes(w), [S_ADV_LOAD], "the stored snapshot is used")
        self.assertEqual(at(w, 0xFA285C), [struct.pack(">I", 16)])
        self.answer(frame(ADV_CHUNK_DONE))
        self.assertEqual(self.result(r)["body"]["bytes"], 16)
        for args, want in (({"address": "0xFFFF0", "data": b"0123456789abcdefg"}, (400, "ram_overflow")),
                           ({"address": "0x9000", "data": b"ab"}, (400, "ram_overflow")),
                           ({"address": "0x20000", "data": b""}, (411, "length_required")),
                           ({"address": "0x20000"}, (411, "length_required")),
                           ({"address": "0x20000", "data": bytes(4 * 1024 * 1024 + 1)}, (413, "payload_too_large")),
                           ({"data": b"ab"}, (400, "bad_request")),
                           ({"address": "", "data": b"ab"}, (400, "bad_request")),
                           ({"address": "0x" + "0" * 20 + "20000", "data": b"ab"}, (400, "bad_request")),
                           ({"address": "0x20001", "data": b"ab"}, (400, "bad_request")),
                           ({"address": "0x20000", "data": b"ab", "size": "0"}, (400, "bad_request")),
                           ({"address": "0x20000", "data": b"ab", "size": "x"}, (400, "bad_request"))):
            r, w = self.post("adv/load", **args)
            self.assert_refused(r, w, *want, args)
        r, w = self.post("adv/load", address="0x20000", data=b"abcd", size="")      # an empty size: not given
        self.assertEqual(at(w, 0xFA285C), [struct.pack(">I", 4)])

    def test_adv_load_chunk_timeout(self):
        self.runner()
        self.post("adv/meminfo")
        self.answer(frame(DONE_MEMINFO, buf=meminfo_struct()))
        before = self.state()
        r, w = self.post("adv/load", address="0x20000", data=b"ab")
        self.assertEqual(sentinel_writes(w), [S_ADV_LOAD])
        self.now += 1.1                                                # P 7.3.4: up to 1 s for $0681
        self.assertEqual(sentinel_writes(self.cart.poll(self.now)), [])
        self.assert_refused(self.result(r), [], 504, "gateway_timeout")
        self.assertEqual(self.state(), before, "P 5.3: a chunk expiry changes no state")

    def test_a_meminfo_timeout_leaves_a_zero_snapshot_that_adv_load_never_refetches(self):
        """QUIRKS meminfo_timeout_zero_snapshot (P 5.3, 7.3.6): after it every adv/load is ram_overflow until a
        DONE_HELLO resets the session; adv/load's own snapshot fetch expires the same way"""
        self.runner()
        r, _ = self.post("adv/load", address="0x20000", data=b"ab")
        self.now += 1.1
        self.cart.poll(self.now)
        self.assert_refused(self.result(r), [], 504, "gateway_timeout")
        r, w = self.post("adv/load", address="0x20000", data=b"ab")
        self.assert_refused(r, w, 400, "ram_overflow")
        self.answer(frame(DONE_HELLO, 1))
        r, w = self.post("adv/load", address="0x20000", data=b"ab")
        self.assertEqual(sentinel_writes(w), [S_ADV_MEMINFO])

    def test_debug_window_listed_as_not_emulated(self):
        """P 6: the ST emits a byte by reading $FBFF00 + c, which stock Hatari cannot watch; the P 7.2 debug endpoints
        answer with zero counters and an empty stream"""
        self.assertIn("debug window", self.cart.not_emulated)
        self.assertEqual(self.cart.debug_info(),
                         {"ok": True, "firmware_mode": False, "ring_used": 0, "ring_capacity": 8192,
                          "bytes_dropped": 0, "usbcdc_attached": False, "usbcdc_dropped": 0})
        self.runner()
        self.assertTrue(self.cart.debug_info()["firmware_mode"])
        self.assertEqual(self.cart.debug_log(), b"")


if __name__ == "__main__":
    unittest.main()
