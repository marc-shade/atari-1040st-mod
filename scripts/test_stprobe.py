"""Tests for stprobe.py: report parsing and its loss check, picking the intact copy, diff rules,
Degas screenshots to PNG, and the report store.  Run: cd scripts && python3 -m unittest test_stprobe -v"""
import contextlib
import io
import json
import os
import struct
import tempfile
import threading
import unittest
import zlib
from unittest import mock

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

    def test_a_footer_alone_is_not_a_report(self):
        # an end line that counts zero lines checks out by itself; without the format line it is no report
        r = stprobe.parse_report(finish([]))
        self.assertFalse(r["ok"])
        self.assertIn("probe.format", " ".join(r["problems"]))

    def test_the_format_line_comes_first(self):
        r = stprobe.parse_report(finish(["P video.screenshot C:\\SHOT.SCR"] + SAMPLE))
        self.assertFalse(r["ok"])
        self.assertIn("first line", " ".join(r["problems"]))
        self.assertEqual(r["keys"]["rom.version"], "$0100")          # the data is kept all the same

    def test_an_unknown_format_is_refused(self):
        r = stprobe.parse_report(finish(["P probe.format 2"] + SAMPLE[1:]))
        self.assertFalse(r["ok"])
        self.assertIn("format 2", " ".join(r["problems"]))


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

    def test_new_keys_are_decoded_not_left_raw(self):
        doc = {"ok": True, "meta": {}, "keys": {
            "speed.hz_stalled": "speed", "midi.listen_ms": "1000", "midi.bytes": "0", "midi.pending": "127",
            "midi.full": "yes", "os.header": "$00F00000", "os.in_ram": "no", "os.header_error": "not in RAM or the ROM: not read"}}
        text = "\n".join(stprobe.summarize(doc))
        self.assertIn("200 Hz clock stopped (found at speed)", text)
        self.assertIn("127 waiting before the listen", text)
        self.assertIn("buffer full", text)
        self.assertIn("OS header not readable", text)
        self.assertNotIn("Other keys", text)

    def test_midi_traffic_keys_do_not_count_as_changes(self):
        a = {"midi.pending": "0", "midi.full": "no"}
        b = {"midi.pending": "40", "midi.full": "yes"}
        self.assertEqual(stprobe.diff_keys(a, b), [])

    def test_supervisor_stack_at_start_is_named(self):
        # TOS 1.00 starts programs on the top of its boot stack ($4DB8); STPROBE reports that and where it moved to
        doc = {"ok": True, "keys": {"sys.nflops": "1", "sys.ssp_start": "$00004DB8", "sys.ssp_own": "$0000F9DA"}, "meta": {}}
        text = "\n".join(stprobe.summarize(doc))
        self.assertIn("supervisor stack at start $00004DB8, moved to its own at $0000F9DA", text)
        self.assertNotIn("Other keys", text)


class CrashRecordTest(unittest.TestCase):
    """TOS's record of its last crash at $380, as STPROBE reports it, decoded by summarize."""

    def summary(self, keys):
        return "\n".join(stprobe.summarize({"ok": True, "keys": keys, "meta": {}}))

    def test_an_address_error_record_is_decoded(self):
        # a 68000 bus/address error frame: function code, access address, instruction register, SR, PC
        text = self.summary({"crash.record": "yes", "crash.exception": "3", "crash.usp": "$000F3F00",
                             "crash.regs": " ".join(f"${i:08X}" for i in range(16)),
                             "crash.stack": "$0015000F $404A4A79 $2300000F $404C0000 $00000000 $00000000 $00000000 $00000000"})
        self.assertIn("exception 3 (address error)", text)
        self.assertIn("PC $000F404C (RAM)", text)
        self.assertIn("access address $000F404A", text)
        self.assertIn("instruction $4A79", text)
        self.assertIn("SR $2300", text)
        self.assertIn("a7=$0000000F", text)
        self.assertIn("USP $000F3F00", text)

    def test_other_exceptions_have_the_short_frame(self):
        text = self.summary({"crash.record": "yes", "crash.exception": "4",
                             "crash.stack": "$270000FC $12340000 $00000000 $00000000 $00000000 $00000000 $00000000 $00000000"})
        self.assertIn("exception 4 (illegal instruction)", text)
        self.assertIn("PC $00FC1234 (ROM)", text)
        self.assertIn("SR $2700", text)
        self.assertNotIn("access address", text)

    def test_no_record(self):
        self.assertIn("crash record at $380: none", self.summary({"crash.record": "no"}))

    def test_a_stack_at_the_top_of_ram_is_not_read_as_a_frame(self):
        # the record the real ST held on 2026-11-23: the supervisor stack 8 bytes below the top of 1 MB, so most
        # of the 16 saved words were read from beyond RAM
        text = self.summary({"mem.phystop": "$00100000", "crash.record": "yes", "crash.exception": "2", "crash.usp": "$00004D60",
                             "crash.regs": "$000F8000 $00000009 $0006FFFF $88FB0800 $00FA2804 $0000FFFF $0000FFFF $00000000 "
                                           "$000FC880 $00FC0CE4 $000FC880 $000F7000 $00004D58 $00000000 $000F8002 $000FFFF8",
                             "crash.stack": "$4E7600E0 $00E04E75 $4E754E75 $4E754E75 $4E754E75 $4E754E75 $4E754E75 $4E754E75"})
        self.assertIn("exception 2 (bus error)", text)
        self.assertNotIn("PC $4E754E75", text)
        self.assertIn("supervisor stack at $000FFFF8, 8 bytes below the top of RAM: the saved stack is not a whole exception frame", text)


class TraceTest(unittest.TestCase):
    """After its end line STPROBE marks each step to its exit as a T line on the debug channel."""

    def test_trace_lines_are_the_t_lines(self):
        lines = ["P step floppy", "P end lines=3 sum=$1", "T file.start 3037", "T file.done 3037", "junk", "T mfree 0"]
        self.assertEqual(stprobe.trace_lines(lines), ["file.start 3037", "file.done 3037", "mfree 0"])

    def test_t_lines_after_the_end_line_do_not_damage_the_report(self):
        rep = stprobe.parse_report(finish(SAMPLE) + "T file.start 3037\nT exit 0\n")
        self.assertTrue(rep["ok"], rep["problems"])

    def test_a_lost_program_names_the_last_trace_marker(self):
        import sidecart
        self.assertEqual(stprobe.exit_lost(["file.start 3371", "file.done 0"]),
                         sidecart.LOST + '; the ST\'s last trace marker was "file.done 0"; what arrived is saved')
        self.assertEqual(stprobe.exit_lost([]), sidecart.LOST + "; no trace marker after the report; what arrived is saved")

    def test_a_missing_exit_names_the_last_trace_marker(self):
        self.assertEqual(stprobe.exit_missing(120, ["file.start 3037"]),
                         'no exit code from the Atari within 120 s; the ST\'s last trace marker was "file.start 3037"; what arrived is saved')
        self.assertEqual(stprobe.exit_missing(120, []),
                         "no exit code from the Atari within 120 s, and no trace marker after the report; what arrived is saved")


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

    def test_two_saves_in_one_second_keep_both_reports_in_order(self):
        with tempfile.TemporaryDirectory() as d:
            rep = stprobe.parse_report(finish(SAMPLE))
            first = stprobe.save(d, rep, {"source": "import", "n": 1}, stamp="20261123-120000")
            second = stprobe.save(d, rep, {"source": "import", "n": 2}, stamp="20261123-120000")
            self.assertNotEqual(first, second)
            self.assertEqual(stprobe.load(first)["meta"]["n"], 1)
            self.assertEqual(stprobe.load(second)["meta"]["n"], 2)
            self.assertEqual(stprobe.resolve(d, "latest"), second)
            self.assertEqual(stprobe.resolve(d, "-2"), first)
            self.assertEqual(stprobe.resolve(d, "import"), second)      # still found by its source
            self.assertEqual(stprobe.load(second)["meta"]["stamp"], os.path.basename(second)[:15])

    def test_two_runs_in_one_second_keep_two_logs(self):
        fixed = stprobe.time.gmtime(1795000000)
        with tempfile.TemporaryDirectory() as d, mock.patch.object(stprobe.time, "gmtime", lambda *a: fixed):
            paths = []
            for _ in range(2):
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    stprobe.cmd_run("192.0.2.10", 2, 2, False, "C", 30, store=d,
                                    client=FakeClient({"runner": {"active": False, "busy": False}}))
                paths += [json.loads(x)["path"] for x in out.getvalue().splitlines() if '"probe_log"' in x]
            self.assertEqual(len(set(paths)), 2, paths)
            for p in paths:
                self.assertEqual(sum(1 for r in read_log(p) if r["log"] == "start"), 1)

    def test_source_name_is_made_safe(self):
        with tempfile.TemporaryDirectory() as d:
            p = stprobe.save(d, stprobe.parse_report(finish(SAMPLE)), {"source": "../x y"}, stamp="20261123-120000")
            self.assertEqual(os.path.dirname(p), d)
            self.assertEqual(os.path.basename(p), "20261123-120000-x-y.json")


class FakeClient:
    """Stands in for sidecart.Client: answers from a table, raises what the table holds."""
    host = "192.0.2.10"

    def __init__(self, answers):
        self.answers = answers

    def __getattr__(self, name):
        if name not in self.answers:
            raise AttributeError(name)
        def call(*args, **kw):
            a = self.answers[name]
            if isinstance(a, Exception):
                raise a
            return a
        return call


def read_log(path):
    with open(path) as f:
        return [json.loads(line) for line in f]


class RunLogTest(unittest.TestCase):
    def test_calls_are_logged_with_args_time_and_result_or_error(self):
        import sidecart
        with tempfile.TemporaryDirectory() as d:
            log = stprobe.RunLog(os.path.join(d, "logs", "x-run.jsonl"))
            c = stprobe.LoggedClient(FakeClient({"meminfo": {"basepage": 0xFC0000},
                                                 "load": sidecart.ApiError(504, "gateway_timeout", "Runner did not respond within 10 s")}), log)
            self.assertEqual(c.meminfo(), {"basepage": 0xFC0000})
            with self.assertRaises(sidecart.ApiError):
                c.load("/TOOLS/EMUTOS.PRG", "")
            self.assertEqual(c.host, "192.0.2.10")
            log.close()
            calls = [r for r in read_log(log.path) if r["log"] == "call"]
            self.assertEqual([r["method"] for r in calls], ["meminfo", "load"])
            self.assertEqual(calls[0]["result"], {"basepage": 0xFC0000})
            self.assertIn("ms", calls[0])
            self.assertEqual(calls[1]["args"], ["/TOOLS/EMUTOS.PRG", ""])
            self.assertEqual((calls[1]["status"], calls[1]["code"]), (504, "gateway_timeout"))
            self.assertIn("Runner did not respond", calls[1]["error"])

    def test_bytes_are_summarized_not_dumped(self):
        self.assertEqual(stprobe.brief(b"\x00" * 5000), "<5000 bytes>")
        self.assertEqual(stprobe.brief((200, {"data": b"ab"})), [200, {"data": "<2 bytes>"}])

    def test_a_worker_crash_returns_7_and_keeps_the_traceback(self):
        with tempfile.TemporaryDirectory() as d:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = stprobe.cmd_run("192.0.2.10", 2, 2, False, "C", 30, store=d,
                                     client=FakeClient({"runner": TypeError("'<' not supported between instances of 'NoneType' and 'int'")}))
            self.assertEqual(rc, 7)
            events = [json.loads(line) for line in out.getvalue().splitlines()]
            err = [e for e in events if e["ev"] == "error"][-1]
            self.assertIn("TypeError", err["error"])
            logs = [e for e in events if e["ev"] == "probe_log"]
            self.assertEqual(len(logs), 1)
            recs = read_log(logs[0]["path"])
            tb = [r for r in recs if r["log"] == "traceback"]
            self.assertEqual(len(tb), 1)
            self.assertIn("TypeError", tb[0]["text"])
            self.assertIn("error", [r["event"]["ev"] for r in recs if r["log"] == "event"])   # the printed events are in the log too

    def test_a_refused_run_is_logged_too(self):
        with tempfile.TemporaryDirectory() as d:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = stprobe.cmd_run("192.0.2.10", 2, 2, False, "C", 30, store=d,
                                     client=FakeClient({"runner": {"active": False, "busy": False}}))
            self.assertEqual(rc, 3)
            path = [json.loads(line) for line in out.getvalue().splitlines() if '"probe_log"' in line][0]["path"]
            recs = read_log(path)
            self.assertEqual([r["method"] for r in recs if r["log"] == "call"], ["runner"])
            self.assertTrue(any(r["log"] == "event" and r["event"]["ev"] == "error" for r in recs))


class ScriptClient:
    """Stands in for sidecart.Client for a whole run: each method answers from its list in turn (the last answer
    repeats), an Exception in the list is raised, and the calls are kept. A method the script does not name is
    one the run must not call: the AttributeError ends the run with 7."""
    host = "192.0.2.10"

    def __init__(self, script):
        self.script = {k: list(v) if isinstance(v, list) else [v] for k, v in script.items()}
        self.calls = []

    def __getattr__(self, name):
        if name in ("script", "calls") or name not in self.script:
            raise AttributeError(name)
        def call(*args, **kw):
            self.calls.append((name, args))
            seq = self.script[name]
            a = seq.pop(0) if len(seq) > 1 else seq[0]
            if isinstance(a, Exception):
                raise a
            return a
        return call

    def named(self, name):
        return [args for n, args in self.calls if n == name]


class FakeTail:
    """Stands in for sidecart.DebugTail: hands out the batches of debug lines, one per take()."""
    feed = []

    def __init__(self, host):
        self.opened = threading.Event()
        self.opened.set()
        self.error = None
        self.batches = [list(b) for b in FakeTail.feed]

    def start(self):
        pass

    def stop(self):
        pass

    def take(self):
        return self.batches.pop(0) if self.batches else []


IDLE = {"active": True, "busy": False, "last_command": None, "last_exit_code": None, "last_finished_at_ms": None}
LOADED = {"active": True, "busy": False, "last_command": "PEXEC_LOAD", "last_exit_code": None, "last_finished_at_ms": 500}
BUSY = {"active": True, "busy": True, "last_command": "PEXEC_EXEC", "last_exit_code": None, "last_finished_at_ms": None}
GONE = {"active": True, "busy": False, "last_command": "PEXEC_EXEC", "last_exit_code": None, "last_finished_at_ms": None}
DONE = {"active": True, "busy": False, "last_command": "PEXEC_EXEC", "last_exit_code": 0, "last_finished_at_ms": 900}
ROM = {"basepage": 0xFC0000, "membottom": 0xA000}
HOOK = {"ok": True, "active": True, "installed": True, "hook_vector": "vbl"}


def sidecart_error(status, code, message):
    import sidecart
    return sidecart.ApiError(status, code, message)
REPORT = finish(SAMPLE).splitlines()


class RunModeTest(unittest.TestCase):
    """cmd_run end to end against a scripted cartridge: which command line the ST gets and what is expected back."""

    def run_probe(self, script, feed, shot=False, timeout=30, **kw):
        import sidecart
        self.client = ScriptClient(script)
        FakeTail.feed = feed
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as d:
            tool = os.path.join(d, "STPROBE.TOS")
            with open(tool, "wb") as f:
                f.write(b"x" * 100)
            with mock.patch.object(sidecart, "DebugTail", FakeTail), mock.patch.object(sidecart.time, "sleep", lambda s: None), \
                    contextlib.redirect_stdout(out):
                rc = stprobe.cmd_run("192.0.2.10", 2, 2, shot, "C", timeout, store=os.path.join(d, "store"), tool_local=tool,
                                     client=self.client, **kw)
            events = [json.loads(line) for line in out.getvalue().splitlines()]
            saved = [e for e in events if e["ev"] == "probe_saved"]
            doc = stprobe.load(saved[0]["path"]) if saved else None
            prev = os.path.join(d, "store", "card-previous")
            self.previous = {}
            for name in (sorted(os.listdir(prev)) if os.path.isdir(prev) else []):
                with open(os.path.join(prev, name), "rb") as f:
                    self.previous[name] = f.read()
        return rc, events, doc

    def script(self, runner, **more):
        base = {"runner": runner, "ls": {"entries": [{"name": "STPROBE.TOS", "size": 100, "is_dir": False}]},
                "load": (200, {"basepage": 0x1A000}), "exec_": (202, {}), "meminfo": ROM, "req": (200, {}),
                "adv": HOOK, "adv_meminfo": sidecart_error(504, "timeout", "the Atari did not answer")}
        return {**base, **more}

    def test_rom_mode_asks_for_no_file_and_a_reset_and_waits_for_the_st_to_return(self):
        # no get, rm or unload in the script: a report file fetched, or a basepage freed on a restarted ST, ends in 7
        rc, events, doc = self.run_probe(self.script([IDLE, LOADED, BUSY, BUSY, BUSY, GONE]),
                                         [REPORT + ["T report.done 0", "T exit 0", "T reset 0"]], rom=True)
        self.assertEqual(rc, 0, events)
        loads = self.client.named("load")
        self.assertEqual([a[0] for a in loads], ["/TOOLS/STPROBE.TOS"])          # EmuTOS was not started
        words = loads[0][1].split(" ")
        self.assertIn("R=1", words)
        self.assertIn("O=", words)                                                # no report file on the card
        self.assertIn("D=1", words)
        self.assertFalse([w for w in words if w.startswith("S=")])
        self.assertEqual(doc["meta"]["mode"], "rom")
        self.assertEqual(doc["meta"]["transport"], "debug")
        self.assertTrue(doc["ok"])
        self.assertEqual(doc["meta"]["reset"]["meminfo"], ROM)
        self.assertIsNotNone(doc["meta"]["reset"]["back_s"])
        back = [e for e in events if e["ev"] == "probe_reset"]
        self.assertEqual(len(back), 1)
        self.assertTrue(back[0]["back"])
        self.assertFalse([e for e in events if e["ev"] == "error"])
        self.assertEqual(self.client.named("adv_meminfo"), [])                    # asked only when the ST is lost
        self.assertIsNone(doc["meta"]["alive"])

    def test_the_hook_vector_is_kept_with_the_report(self):
        # DevOps's interrupt hook sits on vbl or etv_timer (a key at its setup menu flips it): each run records which
        hook = dict(HOOK, hook_vector="etv_timer")
        rc, events, doc = self.run_probe(self.script([IDLE, LOADED, BUSY, BUSY, BUSY, GONE], adv=hook),
                                         [REPORT + ["T report.done 0", "T exit 0", "T reset 0"]], rom=True)
        self.assertEqual(rc, 0, events)
        self.assertEqual(doc["meta"]["hook"], hook)

    def test_a_run_goes_on_when_the_hook_state_cannot_be_read(self):
        rc, events, doc = self.run_probe(
            self.script([IDLE, LOADED, BUSY, BUSY, BUSY, GONE], adv=sidecart_error(404, "not_found", "no such route")),
            [REPORT + ["T report.done 0", "T exit 0", "T reset 0"]], rom=True)
        self.assertEqual(rc, 0, events)
        self.assertIn("no such route", doc["meta"]["hook"]["error"])

    def test_a_lost_program_says_when_the_st_still_answers_from_its_interrupt_hook(self):
        rc, events, doc = self.run_probe(
            self.script([IDLE, LOADED, BUSY, GONE], unload=(200, {"basepage": None}), adv_meminfo=ROM),
            [REPORT + ["T exit 0"]], rom=True)
        self.assertEqual(rc, 6)
        err = [e for e in events if e["ev"] == "error"][-1]
        self.assertIn("still answers from DevOps's interrupt hook", err["error"])
        self.assertEqual(doc["meta"]["alive"], {"hook": True, "detail": ROM})

    def test_rom_mode_says_so_when_the_st_does_not_return(self):
        rc, events, doc = self.run_probe(self.script([IDLE, LOADED, BUSY]),
                                         [REPORT + ["T exit 0", "T reset 0"]], rom=True, back_wait=0.02)
        self.assertEqual(rc, 6)
        self.assertTrue(doc["ok"])                                                # the report is kept all the same
        self.assertIsNone(doc["meta"]["reset"]["back_s"])
        err = [e for e in events if e["ev"] == "error"][-1]
        self.assertEqual(err["where"], "reset")
        self.assertIn("did not come back", err["error"])
        self.assertIn("power", err["error"])
        self.assertIn("does not answer from DevOps's interrupt hook either", err["error"])
        self.assertEqual(doc["meta"]["alive"]["hook"], False)
        self.assertIn("did not answer", doc["meta"]["alive"]["detail"])

    def test_rom_mode_without_the_reset_marker_is_a_lost_program(self):
        # a crash, not the reset that was asked for: handled like any lost program
        rc, events, doc = self.run_probe(self.script([IDLE, LOADED, BUSY, GONE], unload=(200, {"basepage": None})),
                                         [REPORT + ["T exit 0"]], rom=True)
        self.assertEqual(rc, 6)
        self.assertEqual(self.client.named("unload"), [])     # the ST may have restarted: no basepage to free
        err = [e for e in events if e["ev"] == "error"][-1]
        self.assertEqual(err["where"], "exec")
        self.assertIn('last trace marker was "exit 0"', err["error"])
        self.assertFalse([e for e in events if e["ev"] == "probe_reset"])

    def test_a_run_that_times_out_does_not_free_the_basepage(self):
        # the program may still be running: freeing its memory under it is unsafe
        ram_os = {"basepage": 0x1C000, "membottom": 0x60000}
        rc, events, doc = self.run_probe(
            self.script([IDLE, LOADED, BUSY], meminfo=ram_os, unload=(200, {"basepage": None}),
                        get=[sidecart_error(404, "not_found", "no such file")]),
            [REPORT], timeout=0.05)
        self.assertEqual(rc, 6, events)
        self.assertEqual(self.client.named("unload"), [])
        self.assertEqual([e for e in events if e["ev"] == "error"][-1]["where"], "exec")

    def test_a_program_loaded_but_not_started_is_freed(self):
        ram_os = {"basepage": 0x1C000, "membottom": 0x60000}
        rc, events, doc = self.run_probe(
            self.script([IDLE, LOADED, LOADED], meminfo=ram_os, unload=(200, {"basepage": None}),
                        exec_=sidecart_error(500, "exec_failed", "the Atari refused the exec"),
                        get=[sidecart_error(404, "not_found", "no such file")]),
            [])
        self.assertEqual(rc, 5, events)
        self.assertEqual(len(self.client.named("unload")), 1)

    def test_a_program_that_never_loaded_is_not_unloaded(self):
        ram_os = {"basepage": 0x1C000, "membottom": 0x60000}
        rc, events, doc = self.run_probe(
            self.script([IDLE], meminfo=ram_os, unload=(200, {"basepage": None}),
                        load=sidecart_error(400, "bad_request", "no such program"),
                        get=[sidecart_error(404, "not_found", "no such file")]),
            [])
        self.assertEqual(rc, 5, events)
        self.assertEqual(self.client.named("unload"), [])

    def test_rom_mode_refuses_a_screenshot(self):
        rc, events, doc = self.run_probe(self.script([IDLE]), [], shot=True, rom=True)
        self.assertEqual(rc, 4)
        self.assertIn("screenshot", [e for e in events if e["ev"] == "error"][-1]["error"])
        self.assertEqual(self.client.named("load"), [])

    def test_the_default_run_asks_for_the_report_file_and_returns_normally(self):
        ram_os = {"basepage": 0x1C000, "membottom": 0x60000}
        rc, events, doc = self.run_probe(
            self.script([IDLE, LOADED, BUSY, DONE], meminfo=ram_os, rm=(200, {}), unload=(200, {"basepage": None}),
                        get=finish(SAMPLE).encode("latin-1")),
            [REPORT + ["T exit 0"]])
        self.assertEqual(rc, 0, events)
        words = self.client.named("load")[0][1].split(" ")
        self.assertIn("O=C:\\TOOLS\\STPROBE.TXT", words)
        self.assertNotIn("R=1", words)
        self.assertEqual(doc["meta"]["transport"], "file")
        self.assertEqual(doc["meta"]["mode"], "emutos")
        self.assertEqual(len(self.client.named("unload")), 1)

    def test_the_default_run_keeps_the_previous_card_files_on_this_host_before_removing_them(self):
        ram_os = {"basepage": 0x1C000, "membottom": 0x60000}
        rc, events, doc = self.run_probe(
            self.script([IDLE, LOADED, BUSY, DONE], meminfo=ram_os, rm=(200, {}), unload=(200, {"basepage": None}),
                        get=[b"OLD REPORT", sidecart_error(404, "not_found", "no such file"), finish(SAMPLE).encode("latin-1")]),
            [REPORT + ["T exit 0"]])
        self.assertEqual(rc, 0, events)
        # the old report is on this host; the screenshot that was not there is not invented
        self.assertEqual(list(self.previous.values()), [b"OLD REPORT"])
        self.assertTrue(next(iter(self.previous)).endswith("STPROBE.TXT"))
        # the report is fetched before it is removed; the absent screenshot is looked for and left alone
        order = [n for n, a in self.client.calls if n in ("get", "rm", "load")]
        self.assertEqual(order[:4], ["get", "rm", "get", "load"])

    def test_the_default_run_stops_when_the_old_report_cannot_be_removed(self):
        # an old report left on the card would be fetched after the run and taken for the new one
        ram_os = {"basepage": 0x1C000, "membottom": 0x60000}
        rc, events, doc = self.run_probe(
            self.script([IDLE, LOADED, BUSY, DONE], meminfo=ram_os, unload=(200, {"basepage": None}),
                        rm=sidecart_error(500, "io_error", "card busy"),
                        get=[b"OLD REPORT", sidecart_error(404, "not_found", "no such file")]),
            [REPORT + ["T exit 0"]])
        self.assertEqual(rc, 3, events)
        self.assertEqual(self.client.named("load"), [])
        self.assertEqual(list(self.previous.values()), [b"OLD REPORT"])      # kept on this host all the same
        err = [e for e in events if e["ev"] == "error"][-1]
        self.assertIn("/TOOLS/STPROBE.TXT", err["error"])
        self.assertIn("card busy", err["error"])

    def test_a_requested_screenshot_that_cannot_be_fetched_fails_the_run(self):
        ram_os = {"basepage": 0x1C000, "membottom": 0x60000}
        gone = sidecart_error(404, "not_found", "no such file")
        rc, events, doc = self.run_probe(
            self.script([IDLE, LOADED, BUSY, DONE], meminfo=ram_os, unload=(200, {"basepage": None}),
                        get=[gone, gone, finish(SAMPLE).encode("latin-1"), gone]),
            [REPORT + ["T exit 0"]], shot=True)
        self.assertEqual(rc, 1, events)
        self.assertTrue(doc["ok"])                                             # the report itself is intact
        self.assertIn("no such file", doc["meta"]["screenshot_error"])
        err = [e for e in events if e["ev"] == "error"][-1]
        self.assertEqual(err["where"], "screenshot")

    def test_a_screenshot_is_stored_beside_its_report(self):
        ram_os = {"basepage": 0x1C000, "membottom": 0x60000}
        gone = sidecart_error(404, "not_found", "no such file")
        pic = degas(0, [0] * 16, bytes(32000))
        rc, events, doc = self.run_probe(
            self.script([IDLE, LOADED, BUSY, DONE], meminfo=ram_os, unload=(200, {"basepage": None}),
                        get=[gone, gone, finish(SAMPLE).encode("latin-1"), pic]),
            [REPORT + ["T exit 0"]], shot=True)
        self.assertEqual(rc, 0, events)
        saved = [e for e in events if e["ev"] == "probe_saved"][0]["path"]
        self.assertEqual(os.path.basename(doc["meta"]["screenshot"])[:-4], os.path.basename(saved)[:-5])

    def test_rom_mode_that_returns_instead_of_resetting_is_a_failure(self):
        # R=1 asks for a restart; an exit code means it did not happen (an older STPROBE on the card ignores R=1)
        rc, events, doc = self.run_probe(self.script([IDLE, LOADED, BUSY, DONE], unload=(200, {"basepage": None})),
                                         [REPORT + ["T exit 0"]], rom=True)
        self.assertEqual(rc, 5, events)
        self.assertTrue(doc["ok"])                                             # the report is kept
        err = [e for e in events if e["ev"] == "error"][-1]
        self.assertEqual(err["where"], "reset")
        self.assertIn("R=1", err["error"])

    def test_the_default_run_removes_nothing_when_the_previous_report_cannot_be_saved(self):
        ram_os = {"basepage": 0x1C000, "membottom": 0x60000}
        rc, events, doc = self.run_probe(
            self.script([IDLE, LOADED, BUSY, DONE], meminfo=ram_os, rm=(200, {}), unload=(200, {"basepage": None}),
                        get=sidecart_error(500, "io_error", "card read failed")),
            [REPORT + ["T exit 0"]])
        self.assertEqual(rc, 3, events)
        self.assertEqual(self.client.named("rm"), [])
        self.assertEqual(self.client.named("load"), [])
        err = [e for e in events if e["ev"] == "error"][-1]
        self.assertIn("/TOOLS/STPROBE.TXT", err["error"])
        self.assertIn("card read failed", err["error"])


if __name__ == "__main__":
    unittest.main()
