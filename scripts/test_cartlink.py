"""Tests of scripts/cartlink.py: the breakpoint script, and turning Hatari 2.6.1 register dumps into commands and
answers into debugger files. The dumps are in the format of a real Hatari 2.6.1 run (the `r` command output)."""
import os
import stat
import struct
import sys
import tempfile
import threading
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cartemu  # noqa: E402
import cartlink  # noqa: E402

KNOWN_SHA = "c3a2201fd034b105d228da067d5bca609da15a274f350ae6c3753386a1d5bddd"
INFO = cartemu.KNOWN_ROMS[KNOWN_SHA]
SITE = {s.copy: s for s in INFO.sites}


def dump(pc, d, a4=0xFC05C0, disasm="moveq #$00,d0"):
    """The lines Hatari prints for `r` at a breakpoint hit. d: eight data register values, a4 the address register."""
    regs = [f"{v:08X}" for v in d]
    return [
        "> r",
        f"  D0 {regs[0]}   D1 {regs[1]}   D2 {regs[2]}   D3 {regs[3]} ",
        f"  D4 {regs[4]}   D5 {regs[5]}   D6 {regs[6]}   D7 {regs[7]} ",
        "  A0 00FB8000   A1 00FA2804   A2 000F7578   A3 000F7000 ",
        f"  A4 {a4:08X}   A5 00000000   A6 000F8000   A7 00004D14 ",
        "USP  00000000 ISP  00004D14 ",
        "SR=2300 T=00 S=1 M=0 X=0 N=0 Z=0 V=0 C=0 IM=3 STP=0",
        "Prefetch 7000 (MOVE) b491 (CMP) Chip latch 00000000",
        f"{pc:08x} 7000                     {disasm}",
        f"Next PC: {pc + 2:08x}",
        "Virtual registers:",
        "  V0 00000000  V1 00000000  V2 00000000  V3 00000000",
        "  V4 00000000  V5 00000000  V6 00000000  V7 12340000",
    ]


def feed_all(link, lines):
    got = []
    for ln in lines:
        c = link.feed(ln)
        if c is not None:
            got.append(c)
    return got


class LinkTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.run_dir = self._tmp.name
        self.link = cartlink.Link(INFO, self.run_dir)

    def tearDown(self):
        self._tmp.cleanup()


class FeedTests(LinkTestCase):
    def test_feed_pairs_send_and_wait_dump(self):
        s = SITE["gemdrive-ram"]
        send = dump(s.send, [0x43E, 4, 0x0, 64, 0, 0x100000, 5, 0xFFFF], disasm="move.l $00fa2808 [12340004],d2")
        wait = dump(s.wait[0], [0x0, 0x0, 0x12340002, 0xEC, 0, 0, 5, 0x6FFFF])
        self.assertEqual(feed_all(self.link, send), [])      # nothing until the wait loop is reached
        got = feed_all(self.link, wait)
        self.assertEqual(len(got), 1)
        c = got[0]
        self.assertEqual((c.site, c.write, c.cmd, c.token), ("gemdrive-ram", False, 0x43E, 0x12340002))
        self.assertEqual(c.size, 4)                          # the payload byte count d1, token excluded
        self.assertIsNone(c.buffer)
        self.assertEqual(c.regs["d3"], 64)                   # the send-entry values, not the swapped wait ones
        self.assertEqual(c.regs["d0"], 0x43E)

    def test_real_hatari_output_pairs_up(self):
        # register block shapes copied from the spike's real Hatari 2.6.1 output: D0 may carry stray high bits and the
        # disassembly address is printed with its 24-bit bus bits ("08fa048a")
        s = SITE["cart-main"]
        send = dump(s.send | 0x08000000, [0x00FC0450, 0x10, 0x12340000, 0x8000000F, 0x10, 0x04000000, 5, 0xFFFF])
        wait = dump(s.wait[0] | 0x08000000, [0, 0, 0x12340000, 0, 0, 0, 5, 0xFFFF])
        got = feed_all(self.link, send + wait)
        self.assertEqual([(c.site, c.cmd, c.token, c.size) for c in got], [("cart-main", 0x450, 0x12340000, 0x10)])
        self.assertEqual(got[0].regs["d5"], 0x04000000)

    def test_feed_reads_buffer_for_write_command(self):
        s = SITE["gemdrive-ram"]
        payload = b"\\A\\B.TXT\x00" + bytes(9)
        with open(os.path.join(self.run_dir, "cart-buf-gemdrive-ram.bin"), "wb") as f:
            f.write(payload + b"stale tail")
        send = dump(s.wsend, [0x43D, 0xFFFF, 0, 0xEC, 0, 0x100000, len(payload) | 0xA0000, 5],
                    a4=0xF625C, disasm="move.l $00fa2808 [12340004],d2")
        wait = dump(s.wait[1], [0, 0, 0x12340004, 0, 0, 0, 0x6FFFF, 5])
        got = feed_all(self.link, send + wait)
        self.assertEqual(len(got), 1)
        c = got[0]
        self.assertTrue(c.write)
        self.assertEqual((c.cmd, c.size, c.token), (0x43D, len(payload), 0x12340004))
        self.assertEqual(c.buffer, payload)                  # exactly the count, the file's stale tail cut off
        self.assertEqual(c.regs["a4"], 0xF625C)

    def test_a_second_write_command_without_a_saved_buffer_does_not_get_the_first_ones_bytes(self):
        s = SITE["gemdrive-ram"]
        with open(os.path.join(self.run_dir, "cart-buf-gemdrive-ram.bin"), "wb") as f:
            f.write(b"FIRST-BUFFER")
        first = feed_all(self.link, dump(s.wsend, [0x43D, 0, 0, 0, 0, 0, 12, 0]) + dump(s.wait[1], [0, 0, 1, 0, 0, 0, 0, 0]))
        self.assertEqual(first[0].buffer, b"FIRST-BUFFER")
        with self.assertRaises(cartemu.CartError):   # the savebin of the second never happened
            feed_all(self.link, dump(s.wsend, [0x43D, 0, 0, 0, 0, 0, 12, 0]) + dump(s.wait[1], [0, 0, 2, 0, 0, 0, 0, 0]))

    def test_a_buffer_file_left_by_an_earlier_run_is_not_used(self):
        s = SITE["gemdrive-ram"]
        path = os.path.join(self.run_dir, "cart-buf-gemdrive-ram.bin")
        with open(path, "wb") as f:
            f.write(b"OLD-RUN-BYTES")
        link = cartlink.Link(INFO, self.run_dir)
        with self.assertRaises(cartemu.CartError):
            feed_all(link, dump(s.wsend, [0x43D, 0, 0, 0, 0, 0, 13, 0]) + dump(s.wait[1], [0, 0, 1, 0, 0, 0, 0, 0]))

    def test_write_command_with_a_short_buffer_file_is_an_error(self):
        s = SITE["gemdrive-ram"]
        with open(os.path.join(self.run_dir, "cart-buf-gemdrive-ram.bin"), "wb") as f:
            f.write(b"abc")
        send = dump(s.wsend, [0x43D, 0, 0, 0, 0, 0, 16, 0])
        wait = dump(s.wait[1], [0, 0, 1, 0, 0, 0, 0, 0])
        with self.assertRaises(cartemu.CartError):
            feed_all(self.link, send + wait)

    def test_feed_keeps_interleaved_copies_apart(self):
        # the runner's ISR sends while the GEMDRIVE copy waits for its answer: two commands pending at once
        g, r = SITE["gemdrive-ram"], SITE["runner-ram"]
        g_send = dump(g.send, [0x442, 12, 0, 0x11, 0x22, 0x33, 0, 0])
        r_send = dump(r.send, [0x586, 4, 0, 0x99, 0, 0, 0, 0])
        r_wait = dump(r.wait[0], [0, 0, 0xAAAA0001, 0, 0, 0, 0, 0])
        g_wait = dump(g.wait[0], [0, 0, 0xBBBB0002, 0, 0, 0, 0, 0])
        got = feed_all(self.link, g_send + r_send + r_wait + g_wait)
        self.assertEqual([(c.site, c.cmd, c.token) for c in got],
                         [("runner-ram", 0x586, 0xAAAA0001), ("gemdrive-ram", 0x442, 0xBBBB0002)])
        self.assertEqual(got[1].regs["d3"], 0x11)
        self.assertEqual(got[0].regs["d3"], 0x99)

    def test_interleaved_write_commands_each_get_their_own_buffer(self):
        g, r = SITE["gemdrive-ram"], SITE["runner-ram"]
        for copy, data in (("gemdrive-ram", b"GEMDRIVE-BYTES"), ("runner-ram", b"RUNNER")):
            with open(os.path.join(self.run_dir, f"cart-buf-{copy}.bin"), "wb") as f:
                f.write(data)
        g_send = dump(g.wsend, [0x43D, 0, 0, 0, 0, 0, 14, 0])
        r_send = dump(r.wsend, [0x586, 0, 0, 0, 0, 0, 6, 0])
        r_wait = dump(r.wait[1], [0, 0, 0x11, 0, 0, 0, 0, 0])
        g_wait = dump(g.wait[1], [0, 0, 0x22, 0, 0, 0, 0, 0])
        got = feed_all(self.link, g_send + r_send + r_wait + g_wait)
        self.assertEqual([(c.site, c.buffer) for c in got],
                         [("runner-ram", b"RUNNER"), ("gemdrive-ram", b"GEMDRIVE-BYTES")])

    def test_the_hook_interrupting_a_runner_send_in_the_same_copy(self):
        """Review focus (b): the runner's DONE frames and its interrupt hook's frames come from the same code copy
        (P 8.2, runner-ram). With adv/meminfo posted while a foreground command finishes (P 7.2: no busy check), the
        VBL hook can send $0586 between the foreground's send dump and its wait dump. The two nest: each command is
        paired with its own send and answered with its own token (the wait dump's d2)."""
        r = SITE["runner-ram"]
        fg_send = dump(r.send, [0x585, 4, 0, 0xFFFFFFFE, 0, 0, 0, 0])               # DONE_RES, d3 = -2
        with open(os.path.join(self.run_dir, "cart-buf-runner-ram.bin"), "wb") as f:
            f.write(b"I" * 24)                                                  # the hook's savebin
        isr_send = dump(r.wsend, [0x586, 0, 0, 0, 0, 0, 24, 0])
        isr_wait = dump(r.wait[1], [0, 0, 0xAAAA0001, 0, 0, 0, 0x6FFFF, 0])
        fg_wait = dump(r.wait[0], [0, 0, 0xBBBB0002, 0, 0, 0, 0, 0x6FFFF])
        got = feed_all(self.link, fg_send + isr_send + isr_wait + fg_wait)
        self.assertEqual([(c.site, c.cmd, c.token, c.write) for c in got],
                         [("runner-ram", 0x586, 0xAAAA0001, True), ("runner-ram", 0x585, 0xBBBB0002, False)])
        self.assertEqual(got[0].buffer, b"I" * 24)
        self.assertEqual(got[1].regs["d3"], 0xFFFFFFFE)

    def test_a_repeated_write_send_takes_the_new_buffer_and_leaves_no_dead_entry(self):
        """the same write command sent again from its copy before its wait dump is a retry (P 2.5), not a nested
        frame: it replaces the first send, buffer included (each saved at its own send entry), and one wait dump
        completes it; a second wait dump has no send left to pair with"""
        r = SITE["runner-ram"]
        buf = os.path.join(self.run_dir, "cart-buf-runner-ram.bin")
        with open(buf, "wb") as f:
            f.write(b"O" * 24)
        got = feed_all(self.link, dump(r.wsend, [0x586, 0, 0, 0, 0, 0, 24, 0]))
        with open(buf, "wb") as f:
            f.write(b"I" * 24)
        got += feed_all(self.link, dump(r.wsend, [0x586, 0, 0, 0, 0, 0, 24, 0]) +
                        dump(r.wait[1], [0, 0, 0x11, 0, 0, 0, 0, 0]))
        self.assertEqual([(c.token, c.buffer) for c in got], [(0x11, b"I" * 24)])
        with self.assertRaises(cartemu.CartError):
            feed_all(self.link, dump(r.wait[1], [0, 0, 0x22, 0, 0, 0, 0, 0]))

    def test_wsend_files_save_the_buffer_before_the_register_dump(self):
        """so the buffer file is complete when the link sees the dump (the nested case above relies on it)"""
        for s in INFO.sites:
            with open(os.path.join(self.run_dir, cartlink.wsend_file(s.copy))) as f:
                body = f.read().splitlines()
            self.assertTrue(body[0].startswith("savebin "), s.copy)
            self.assertEqual(body[1], "r", s.copy)

    def test_a_retry_replaces_the_pending_send_of_its_copy(self):
        g = SITE["gemdrive-ram"]
        first = dump(g.send, [0x43E, 2, 0, 7, 0, 0, 0, 0])
        retry = dump(g.send, [0x43E, 2, 0, 8, 0, 0, 0, 0])
        wait = dump(g.wait[0], [0, 0, 5, 0, 0, 0, 0, 0])
        got = feed_all(self.link, first + retry + wait)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].regs["d3"], 8)
        with self.assertRaises(cartemu.CartError):          # the first send is gone, not buried under the retry
            feed_all(self.link, wait)

    def test_a_hello_drops_every_send_from_before_the_reset(self):
        """an ST reset between a send dump and its wait dump: the HELLO the reset ends in (P 3.4, cmd $0450 from the
        cartridge's main copy) clears every copy's open sends, so a later wait dump cannot pair with a dead send"""
        g, r, m = SITE["gemdrive-ram"], SITE["runner-ram"], SITE["cart-main"]
        feed_all(self.link, dump(g.send, [0x43E, 2, 0, 7, 0, 0, 0, 0]) + dump(r.send, [0x582, 4, 0, 0, 0, 0, 0, 0]))
        got = feed_all(self.link, dump(m.send, [0x450, 16, 0, 0xF8000, 0x100000, 1024, 0, 0]) +
                       dump(m.wait[0], [0, 0, 0x33, 0, 0, 0, 0, 0]))
        self.assertEqual([(c.site, c.cmd, c.token) for c in got], [("cart-main", 0x450, 0x33)])
        for copy, wait in (("gemdrive-ram", g.wait[0]), ("runner-ram", r.wait[0])):
            with self.assertRaises(cartemu.CartError, msg=copy):
                feed_all(self.link, dump(wait, [0, 0, 0x44, 0, 0, 0, 0, 0]))

    def test_more_open_sends_than_nest_max_is_an_error_and_keeps_none(self):
        """a third open send in one copy is nothing the ST does (a foreground frame and one hook frame at most):
        an error, never a silent drop, and the copy's open sends are cleared so no wait dump pairs with them"""
        r = SITE["runner-ram"]
        feed_all(self.link, dump(r.send, [0x582, 4, 0, 0, 0, 0, 0, 0]) + dump(r.send, [0x680, 0, 0, 0, 0, 0, 0, 0]))
        with self.assertRaises(cartemu.CartError):
            feed_all(self.link, dump(r.send, [0x681, 0, 0, 0, 0, 0, 0, 0]))
        with self.assertRaises(cartemu.CartError):
            feed_all(self.link, dump(r.wait[0], [0, 0, 0x55, 0, 0, 0, 0, 0]))

    def test_a_wait_dump_with_no_send_is_an_error(self):
        g = SITE["gemdrive-ram"]
        with self.assertRaises(cartemu.CartError):
            feed_all(self.link, dump(g.wait[0], [0, 0, 5, 0, 0, 0, 0, 0]))

    def test_register_dumps_of_other_places_and_other_lines_are_ignored(self):
        other = dump(0x00FC1234, [1, 2, 3, 4, 5, 6, 7, 8], disasm="nop")
        got = feed_all(self.link, ["Reading debugger commands from 'x.ini'...", "", *other, "random log line"])
        self.assertEqual(got, [])


class AnswerTests(LinkTestCase):
    def read(self, line):
        self.assertTrue(line.startswith("hatari-debug parse "))
        path = line[len("hatari-debug parse "):]
        self.assertEqual(os.path.dirname(path), self.run_dir)
        with open(path) as f:
            return path, [l for l in f.read().splitlines() if l]

    def test_answer_orders_ack_last(self):
        token = struct.pack(">I", 0x12340002)
        writes = [(0xFA2804, token), (0xFA2B94, struct.pack(">I", 64)), (0xFA2808, struct.pack(">I", 0x9999))]
        _, lines = self.read(self.link.answer(writes))
        self.assertEqual(lines[-1], "w l $fa2804 $12340002")
        self.assertEqual(lines[:-1], ["w l $fa2b94 $40", "w l $fa2808 $9999"])

    def test_answer_numbers_files_and_uses_loadbin_for_blocks(self):
        block = bytes(range(10))
        path1, _ = self.read(self.link.answer([(0xFA2BA4, block), (0xFA2804, struct.pack(">I", 1))]))
        path2, _ = self.read(self.link.answer([(0xFA2804, struct.pack(">I", 2))]))
        self.assertEqual(os.path.basename(path1), "cart-ans-1.ini")
        self.assertEqual(os.path.basename(path2), "cart-ans-2.ini")
        with open(path1) as f:
            text = f.read().splitlines()
        load = text[0].split()
        self.assertEqual(load[0], "loadbin")
        self.assertEqual(load[2], "$fa2ba4")
        with open(load[1], "rb") as f:
            self.assertEqual(f.read(), block)

    def test_answer_widths_and_odd_addresses(self):
        writes = [(0xFA3BA4, b"\x00\x07"), (0xFA2847, b"\x43"), (0xFA3BA9, b"\x01\x02"), (0xFA2804, b"\x00\x00\x00\x01")]
        _, lines = self.read(self.link.answer(writes))
        self.assertEqual(lines[0], "w w $fa3ba4 $7")
        self.assertEqual(lines[1], "w b $fa2847 $43")
        self.assertTrue(lines[2].startswith("loadbin "))     # an odd address cannot take a word write
        self.assertEqual(lines[3], "w l $fa2804 $1")


class ScriptTests(LinkTestCase):
    def test_debugger_script_has_a_breakpoint_per_site(self):
        script = cartlink.debugger_script(INFO, self.run_dir)
        bps = [l for l in script.splitlines() if l.startswith("b ")]
        self.assertEqual(len(bps), 4 * len(INFO.sites))      # send, write-send, two wait loops per copy
        for s in INFO.sites:
            for addr in (s.send, s.wsend, *s.wait):
                hits = [l for l in bps if f"pc & $ffffff = ${addr:x} " in l + " "]
                self.assertEqual(len(hits), 1, f"{s.copy} {addr:x}")
                self.assertIn(":trace :file " + self.run_dir, hits[0])

    def test_every_referenced_file_exists_after_link_init_and_prints_registers(self):
        script = cartlink.debugger_script(INFO, self.run_dir)
        files = {l.split(":file ", 1)[1] for l in script.splitlines() if l.startswith("b ")}
        self.assertTrue(files)
        for path in files:
            with open(path) as f:
                body = f.read().splitlines()
            self.assertIn("r", body, path)
            if os.path.basename(path).startswith("cart-wsend-"):
                self.assertTrue(any(l.startswith("savebin ") and "cart-buf-" in l and '"a4"' in l for l in body), path)
            else:
                self.assertFalse(any(l.startswith("savebin") for l in body), path)


class Reader(threading.Thread):
    """Hatari's side of the hold fifo: open it for reading (blocking, as Hatari's parse does) and read to EOF"""

    def __init__(self, path):
        super().__init__(daemon=True)
        self.path, self.data = path, None
        self.start()

    def run(self):
        with open(self.path, "rb") as f:
            self.data = f.read()


class HoldTests(LinkTestCase):
    """The ST is held at each wait loop while the host works out the answer: emulated time must not pass then, or the
    ST's interrupts run on the caller's stack inside GEMDRIVE's wait loop for tens of milliseconds (task 3b)."""

    def test_wait_sites_hold_the_st_on_the_hold_fifo_and_send_sites_do_not(self):
        script = cartlink.debugger_script(INFO, self.run_dir)
        hold = os.path.join(self.run_dir, cartlink.HOLD)
        self.assertTrue(stat.S_ISFIFO(os.stat(hold).st_mode), "the hold is a fifo Hatari's parse blocks on")
        for s in INFO.sites:
            for addr, waits in ((s.send, False), (s.wsend, False), (s.wait[0], True), (s.wait[1], True)):
                line = [l for l in script.splitlines() if f"pc & $ffffff = ${addr:x} " in l + " "][0]
                with open(line.split(":file ", 1)[1]) as f:
                    body = f.read().splitlines()
                self.assertIn("r", body, line)
                if waits:                                             # the dump comes out before Hatari blocks
                    self.assertEqual(body[0], "r", line)
                self.assertEqual(f"parse {hold}" in body, waits, line)
                if waits:
                    self.assertEqual(body[-1], f"parse {hold}", "nothing runs after the release")

    def test_feed_marks_one_hold_per_wait_dump(self):
        g = SITE["gemdrive-ram"]
        send = dump(g.send, [0x403, 0, 0, 0x3774, 0, 0, 0, 0xFFFF], disasm="move.l $00fa2808 [12340004],d2")
        feed_all(self.link, send)
        self.assertFalse(self.link.take_hold(), "a send entry does not hold the ST")
        self.assertEqual(len(feed_all(self.link, dump(g.wait[0], [0, 0, 0x12340004, 0, 0, 0, 0, 0x6FFFF]))), 1)
        self.assertTrue(self.link.take_hold())
        self.assertFalse(self.link.take_hold(), "taken once")
        with self.assertRaises(cartemu.CartError):                 # a wait dump the link cannot pair still holds
            feed_all(self.link, dump(g.wait[0], [0, 0, 5, 0, 0, 0, 0, 0]))
        self.assertTrue(self.link.take_hold())
        feed_all(self.link, dump(0x00FC1234, [1, 2, 3, 4, 5, 6, 7, 8], disasm="nop"))
        self.assertFalse(self.link.take_hold(), "a dump elsewhere does not")

    def test_release_hands_the_lines_to_the_waiting_reader(self):
        r = Reader(os.path.join(self.run_dir, cartlink.HOLD))
        self.link.release(["parse /x/cart-ans-1.ini", "parse /x/cart-ans-2.ini"])
        r.join(5)
        self.assertEqual(r.data, b"parse /x/cart-ans-1.ini\nparse /x/cart-ans-2.ini\n")
        r = Reader(os.path.join(self.run_dir, cartlink.HOLD))
        self.link.release([])                                      # an empty release lets the ST run on, unanswered
        r.join(5)
        self.assertEqual(r.data, b"")

    def test_release_with_no_reader_is_an_error(self):
        with self.assertRaises(cartemu.CartError):
            self.link.release(["parse /x/cart-ans-1.ini"], timeout=0.2)


if __name__ == "__main__":
    unittest.main()
