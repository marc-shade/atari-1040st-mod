#!/bin/bash
# Build STPROBE.TOS and run it in Hatari (a 1 MB ST) seven ways, then check every report (each must check out,
# start with P probe.format and have an even length):
#   emutos-args  EmuTOS, GEMDOS drive C:, started by RUNARGS.TOS with a full command line (level 2,
#                report file, screenshot, card read test), a pattern disk in drive A:
#   emutos-l1    the same at level 1: no guarded probes, no floppy read; MIDI input streams in from the probe's
#                start, and the listen must leave it in the OS buffer (which fills)
#   tos104       TOS 1.04, autostarted from C:\TOOLS with an empty command line (the studio-menu defaults): the
#                report must land in the drive's root, C:\STPROBE.TXT
#   tos100       this ST's own TOS 1.00 dump, from the AUTO folder of a boot floppy (Hatari refuses
#                GEMDOS drive + autostart below TOS 1.04), report written to the floppy
#   tos104-reset TOS 1.04 with R=1: the probe must write its report and then cold-reset the ST itself, and the ST
#                must boot again to the desktop and start the autostart program (and so the probe) once more
#   tos104-hostile TOS 1.04 with the 200 Hz timer stopped, the OS header pointer at $F00000 and a cookie jar cut at
#                the top of RAM, all planted at the probe's first system call: it must finish and say so
#   tos100-cart  this ST's TOS 1.00 again, the probe started the way the DevOps runner starts one: from a cartridge's
#                init routine, in supervisor mode on TOS's boot stack (supcart.S). TOS 1.00 gives the program that
#                same stack for its interrupts and system calls, so the caller's frames must come back unchanged
#   test_stprobe_hatari.sh [WORKDIR]      reports and logs stay in WORKDIR (default $ATARI_HOME/build/stprobe-test)
# Needs hatari, mtools (via scripts/stdisk.py) and the ROM images in $ATARI_HOME/roms.
#
# Gaps / not covered: Hatari has no SidecarTridge, so the debug channel (D=1), GEMDRIVE and the DevOps
# runner path are not exercised here; MIDI input is Hatari's file stream, not a synthesizer; the CPU, copy and
# card rates are Hatari's, not the ST's; a failing Fclose and a VBL queue that runs past the top of RAM are not
# planted.
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
root=$(dirname "$here")
home=${ATARI_HOME:-$HOME/atari-st}
work=${1:-$home/build/stprobe-test}
emutos=/usr/share/hatari/tos.img
tos104=${TOS104:-$home/roms/tos104us.img}
tos100=${TOS100:-$home/roms/tos100-own-1040st-20261025.img}
# WORKDIR is emptied before each run, so it must be new, empty, or one this script made (it holds the marker)
marker="$work/.stprobe-test-work"
if [ -e "$work" ] && [ ! -e "$marker" ] && [ -n "$(ls -A "$work" 2>/dev/null)" ]; then
  echo "FAIL $work is not empty and has no .stprobe-test-work marker: this test only clears a folder it made"
  exit 2
fi
rm -rf "$work"
mkdir -p "$work/home" "$work/tools"
: > "$marker"
bash "$here/build.sh" "$work/tools" stprobe runargs || { echo "FAIL build"; exit 2; }
probe="$work/tools/STPROBE.TOS"

# Each run stops through Hatari's debugger after 6000 VBLs instead of --run-vbls: that exit ejects the
# floppy, which is when Hatari writes a changed disk back to its image file (--run-vbls skips it, so the
# TOS 1.00 report never reached the image). Just before quitting it dumps both ROM windows from the
# emulated memory: Hatari patches a few bytes of TOS in memory (4 in each of TOS 1.00 and 1.04, seen
# 2026-11-23), so the probe's rom.crc32 is checked against what the emulated ST really holds.
# PLANT_AT=<vbl>: at that VBL, before the probe starts, write a made-up crash record into $380 (an address error
# at PC $F404C reading $F404A, as TOS would save it), so the crash.* keys are checked on a record, not only on none.
hatari_run() {   # NAME TOS [hatari args...]
  local name=$1 tos=$2
  shift 2
  printf 'b VBL > 6000 :once :file %s\n' "$work/$name-stop.ini" > "$work/$name.ini"
  if [ -n "${PLANT_AT:-}" ]; then
    printf 'b VBL > %s :once :file %s\n' "$PLANT_AT" "$work/$name-plant.ini" >> "$work/$name.ini"
    printf 'w $380 $12 $34 $56 $78\nw $3c4 $03 0 0 0\nw $3cc 0 $15 0 $0f $40 $4a $4a $79 $23 0 0 $0f $40 $4c\n' \
      > "$work/$name-plant.ini"
  fi
  printf 'savebin %s $fc0000 $30000\nsavebin %s $e00000 $40000\nsavebin %s $380 $6c\nquit 0\n' \
    "$work/$name-rom-fc0000.bin" "$work/$name-rom-e00000.bin" "$work/$name-crash.bin" > "$work/$name-stop.ini"
  if [ -n "${RESET_PC:-}" ]; then
    # RESET_PC=<address>: when the CPU reaches the ROM's reset entry after start-up, keep the two magic longs TOS
    # tests to tell a warm reset from a cold one (memvalid $420, memval2 $43a). Then let TOS boot again until the
    # desktop starts the autostart program and the probe makes its first system call (Super, from RAM; TOS's own
    # calls come from the ROM): keep the magic longs and the top of RAM TOS set up, and stop there
    printf 'b pc = %s && VBL > 45 :once :file %s\n' "$RESET_PC" "$work/$name-reset.ini" >> "$work/$name.ini"
    printf 'savebin %s $420 4\nsavebin %s $43a 4\nb GemdosOpcode = $20 && pc < $e00000 :once :file %s\n' \
      "$work/$name-reset-420.bin" "$work/$name-reset-43a.bin" "$work/$name-back.ini" > "$work/$name-reset.ini"
    printf 'savebin %s $420 4\nsavebin %s $43a 4\nsavebin %s $42e 4\n' \
      "$work/$name-back-420.bin" "$work/$name-back-43a.bin" "$work/$name-back-42e.bin" > "$work/$name-back.ini"
    cat "$work/$name-stop.ini" >> "$work/$name-back.ini"
  fi
  # EXTRA_INI=<file>: more debugger lines for this run (the cartridge case's two stops)
  [ -n "${EXTRA_INI:-}" ] && cat "$EXTRA_INI" >> "$work/$name.ini"
  # MIDI_IN=<file>: bytes for the ST's MIDI input, which Hatari reads at MIDI's own rate. They start when the probe
  # makes its first system call (Super, from RAM): a stream that is already running while TOS sets up its ACIAs
  # leaves the shared ACIA interrupt asserted and never serviced (seen 2026-11-24 under TOS 1.04 and EmuTOS: both
  # ACIAs read $83 and nothing reached the MIDI buffer). Hatari reads a FIFO; the debugger writes a go file at
  # that call, and a writer waiting for it then sends the bytes.
  local midi=() feeder=
  if [ -n "${MIDI_IN:-}" ]; then
    rm -f "$work/$name-midi.fifo" "$work/$name-midi-go.bin"
    mkfifo "$work/$name-midi.fifo"
    printf 'b GemdosOpcode = $20 && pc < $e00000 :once :file %s\n' "$work/$name-midi-go.ini" >> "$work/$name.ini"
    printf 'savebin %s 0 4\n' "$work/$name-midi-go.bin" > "$work/$name-midi-go.ini"
    timeout 300 /usr/bin/python3 -I -c '
import os, sys, time
fifo, go, data = sys.argv[1:4]
with open(fifo, "wb") as f:
    while not os.path.exists(go):
        time.sleep(0.01)
    f.write(open(data, "rb").read())' "$work/$name-midi.fifo" "$work/$name-midi-go.bin" "$MIDI_IN" &
    feeder=$!
    midi=(--midi-in "$work/$name-midi.fifo" --midi-out "$work/$name-midi-out.bin")
  fi
  HOME="$work/home" SDL_VIDEODRIVER=dummy SDL_AUDIODRIVER=dummy timeout 300 hatari \
    --tos "$tos" --machine st --memsize 1 --monitor rgb \
    --fast-forward on --fastfdc on --fast-boot on --sound off --statusbar off \
    --log-file "$work/$name.log" --log-level info --parse "$work/$name.ini" "${midi[@]}" "$@" \
    < /dev/null > "$work/$name.out" 2>&1
  echo "hatari $name rc=$?"
  if [ -n "$feeder" ]; then
    kill "$feeder" 2>/dev/null
    wait "$feeder" 2>/dev/null
  fi
}

hd_case() {      # NAME TOS CMDLINE [FOLDER]  (empty CMDLINE: autostart the probe itself, from C:\FOLDER when given)
  local name=$1 tos=$2 cmd=$3 dir=${4:-} hd="$work/hd-$1"
  mkdir -p "$hd${dir:+/$dir}"
  cp "$probe" "$hd${dir:+/$dir}/STPROBE.TOS"
  /usr/bin/python3 -I "$here/mkdisk.py" "$work/disk-$name.st" --pattern >/dev/null || exit 2
  if [ -n "$cmd" ]; then
    cp "$work/tools/RUNARGS.TOS" "$hd/RUNARGS.TOS"
    printf 'C:\\STPROBE.TOS\r\n%s\r\n' "$cmd" > "$hd/RUNARGS.TXT"
    hatari_run "$name" "$tos" --disk-a "$work/disk-$name.st" --harddrive "$hd" --auto 'C:\RUNARGS.TOS'
  else
    hatari_run "$name" "$tos" --disk-a "$work/disk-$name.st" --harddrive "$hd" --auto "C:\\${dir:+$dir\\}STPROBE.TOS"
  fi
}

hd_case emutos-args "$emutos" 'L=2 M=1 K=0 O=C:\REPORT.TXT S=C:\SHOT.SCR B=C:\STPROBE.TOS'
# MIDI input that never stops (active sensing, 64 KB: about 21 s at MIDI's rate): the level 1 listen must count
# it without taking it off the OS buffer, which then fills
/usr/bin/python3 -I -c 'import sys; open(sys.argv[1], "wb").write(b"\xfe" * 65536)' "$work/midi-in.bin"
MIDI_IN="$work/midi-in.bin" PLANT_AT=40 hd_case emutos-l1 "$emutos" 'L=1 M=1 K=0 O=C:\REPORT.TXT'
# started from a folder, as the STUDIO menu starts it: the default report still goes to the drive's root
hd_case tos104 "$tos104" '' TOOLS
# tos104-hostile: at the probe's first system call (Super, from RAM; TOS's own come from the ROM), stop the 200 Hz timer (Timer C's vector
# pointed at an RTE, so its in-service bit is never cleared), point the OS header pointer at $F00000 (no memory
# there) and plant a cookie jar whose second entry would lie past the top of RAM
printf 'b GemdosOpcode = $20 && pc < $e00000 :once :file %s\n' "$work/tos104-hostile-plant.ini" > "$work/tos104-hostile-extra.ini"
printf 'w $200 $4e $73\nw $114 0 0 2 0\nw $4f2 0 $f0 0 0\nw $5a0 0 $0f $ff $f8\nw $ffff8 $41 $42 $43 $44 $12 $34 $56 $78\n' \
  > "$work/tos104-hostile-plant.ini"
EXTRA_INI="$work/tos104-hostile-extra.ini" hd_case tos104-hostile "$tos104" 'L=2 M=1 K=3 O=C:\REPORT.TXT B=C:\STPROBE.TOS'
reset_pc=$(/usr/bin/python3 -I -c 'import sys; print("$%08X" % int.from_bytes(open(sys.argv[1], "rb").read()[4:8], "big"))' "$tos104")
RESET_PC=$reset_pc hd_case tos104-reset "$tos104" 'L=1 M=0 K=0 O=C:\REPORT.TXT R=1'

img="$work/disk-tos100.st"
py() { /usr/bin/python3 -I "$root/scripts/stdisk.py" "$@" >> "$work/stdisk.log" 2>&1 || { echo "FAIL stdisk $*"; exit 2; }; }
py new "$img" --kind 720 --label PROBE
py mkdir "$img" /AUTO
cp "$probe" "$work/tools/STPROBE.PRG"
py add "$img" "$work/tools/STPROBE.PRG" --to /AUTO
hatari_run tos100 "$tos100" --disk-a "$img"
py extract "$img" --out "$work/disk-tos100"

# tos100-cart: the probe inside a test cartridge, started from its init routine. At the Pexec that starts the
# probe and at the instruction after it, the run keeps the registers and the memory that holds TOS's boot stack.
cart="$work/supcart"
m68k-linux-gnu-gcc -m68000 "-DPRG=\"$probe\"" '-DCMDLINE="L=2 M=1 K=0 D=1 O="' -c "$here/supcart.S" -o "$cart.o" \
  && m68k-linux-gnu-ld -Ttext=0xFA0000 -e init -o "$cart.elf" "$cart.o" \
  && m68k-linux-gnu-objcopy -O binary "$cart.elf" "$cart.img" || { echo "FAIL build supcart"; exit 2; }
truncate -s 131072 "$cart.img"
: > "$work/tos100-cart-extra.ini"
for s in before_exec back; do
  addr=$(m68k-linux-gnu-nm "$cart.elf" | awk -v s="$s" '$3 == s { print substr($1, 3) }')
  # the 68000 ignores an address's top byte, and TOS jumps to the init routine with the header's flag byte in it
  printf 'b pc & $ffffff = $%s :trace :file %s\n' "$addr" "$work/tos100-cart-$s.ini" >> "$work/tos100-cart-extra.ini"
  printf 'r\nsavebin %s $4000 $1000\n' "$work/tos100-cart-$s.bin" > "$work/tos100-cart-$s.ini"
done
EXTRA_INI="$work/tos100-cart-extra.ini" hatari_run tos100-cart "$tos100" --cartridge "$cart.img"

/usr/bin/python3 -I - "$root/scripts" "$work" "$tos104" "$tos100" <<'EOF'
import binascii, os, struct, sys
sys.path.insert(0, sys.argv[1])
import stprobe
work, tos104, tos100 = sys.argv[2:5]

def find(top, name):
    for d, _, files in os.walk(top):
        for f in files:
            if f.upper() == name:
                return os.path.join(d, f)
    return None

def rom_version(path):
    data = open(path, "rb").read()
    return f"${struct.unpack('>H', data[2:4])[0]:04X}"

def emulated_rom_crc(name, base):
    """crc32 of the ROM window the run dumped from emulated memory, or None."""
    size = {"$00FC0000": 0x30000, "$00E00000": 0x40000}.get(base)
    path = os.path.join(work, f"{name}-rom-{base[3:].lower()}.bin")
    try:
        data = open(path, "rb").read()
    except OSError:
        return None
    return f"${binascii.crc32(data[:size]) & 0xFFFFFFFF:08X}" if size and len(data) >= size else None

cases = {
    "emutos-args": (os.path.join(work, "hd-emutos-args", "REPORT.TXT"), None, 2),
    "emutos-l1": (os.path.join(work, "hd-emutos-l1", "REPORT.TXT"), None, 1),
    "tos104": (os.path.join(work, "hd-tos104", "STPROBE.TXT"), tos104, 2),
    "tos104-reset": (os.path.join(work, "hd-tos104-reset", "REPORT.TXT"), tos104, 1),
    "tos100": (find(os.path.join(work, "disk-tos100"), "STPROBE.TXT"), tos100, 2),
}
fails = 0
for name, (path, rom, level) in cases.items():
    problems = []
    if not path or not os.path.exists(path):
        elsewhere = find(os.path.join(work, f"hd-{name}"), os.path.basename(path or "").upper()) if path else None
        print(f"FAIL {name}: no report written" + (f" at {path} (one is at {elsewhere})" if elsewhere else "")); fails += 1
        continue
    rep = stprobe.parse_report(open(path, encoding="latin-1").read())
    k = rep["keys"]
    def want(cond, what):
        if not cond:
            problems.append(what)
    want(rep["ok"], f"report not intact: {rep['problems']}")
    # GEMDRIVE v1.1.0 mishandles odd-sized transfers, so the probe writes even ones only
    want(os.path.getsize(path) % 2 == 0, f"report file has an odd length, {os.path.getsize(path)} bytes")
    want(k.get("probe.level") == str(level), f"probe.level {k.get('probe.level')}")
    want(k.get("mem.phystop") == "$00100000", f"mem.phystop {k.get('mem.phystop')}")
    want(int(k.get("speed.cpu_loops", "0")) > 0, "speed.cpu_loops")
    want(int(k.get("speed.copy_kbps", "0")) > 0, "speed.copy_kbps")
    want(45 <= int(k.get("video.vbl_per_s", "0")) <= 75, f"video.vbl_per_s {k.get('video.vbl_per_s')}")
    want("vec.trap1" in k and "vec.vbl" in k, "vec.trap1 / vec.vbl")
    # TOS 1.x keeps the exception number in a vector's top byte ($02FC0B0A); the 68000 ignores it
    want(k.get("vec.bus", "").endswith(" rom") and k.get("vec.addr", "").endswith(" rom"),
         f"vec.bus {k.get('vec.bus')} / vec.addr {k.get('vec.addr')} not classed rom")
    if name == "emutos-l1":
        # MIDI_IN never stops: a probe that takes bytes off the OS buffer counts them all (about 3,000 a second) and
        # the buffer never fills; one that only looks sees the buffer fill and counts at most what it holds
        held = int(k.get("midi.bytes", "0")) + int(k.get("midi.pending", "0"))
        want(k.get("midi.full") == "yes" and 0 < held <= 512,
             f"MIDI input was taken off the OS buffer: midi.bytes {k.get('midi.bytes')} pending {k.get('midi.pending')} "
             f"full {k.get('midi.full')}")
    else:
        want(k.get("midi.bytes") == "0", f"midi.bytes {k.get('midi.bytes')}")
    want(k.get("sys.nflops") in ("1", "2"), f"sys.nflops {k.get('sys.nflops')}")
    base = k.get("rom.base")
    crc = emulated_rom_crc(name, base)
    want(crc is not None and k.get("rom.crc32") == crc, f"rom.crc32 {k.get('rom.crc32')} != emulated ROM {crc} at {base}")
    if rom:
        want(base == "$00FC0000", f"rom.base {base}")
        ver = rom_version(rom)
        want(k.get("rom.version") == ver, f"rom.version {k.get('rom.version')} != {ver}")
        want(k.get("os.in_ram") == "no", f"os.in_ram {k.get('os.in_ram')}")
    if level == 2:
        want(k.get("cpu.type") == "68000", f"cpu.type {k.get('cpu.type')}")
        want(k.get("floppy.a.read") == "0", f"floppy.a.read {k.get('floppy.a.read')}")
        want(k.get("floppy.a.sectors") == "1440", f"floppy.a.sectors {k.get('floppy.a.sectors')}")
        want(k.get("hw.blitter") == "no" and k.get("hw.ste_sound") == "no", "hw.blitter / hw.ste_sound")
        want(k.get("video.ste_palette") == "no", f"video.ste_palette {k.get('video.ste_palette')}")
    else:
        want(not [x for x in k if x.startswith(("hw.", "floppy."))] and "cpu.type" not in k and "video.ste_palette" not in k,
             "level 1 ran a level 2 probe")
    if name == "emutos-l1":   # the planted record (PLANT_AT)
        want(k.get("crash.record") == "yes" and k.get("crash.exception") == "3", f"crash.record {k.get('crash.record')} exception {k.get('crash.exception')}")
        want(k.get("crash.stack", "").startswith("$0015000F $404A4A79 $2300000F $404C"), f"crash.stack {k.get('crash.stack')}")
        want("PC $000F404C (RAM)" in "\n".join(stprobe.summarize(rep | {"meta": {}})), "summary of the planted record")
    else:
        want(k.get("crash.record") == "no", f"crash.record {k.get('crash.record')} after a cold boot")
    # The report is written before the probe ends, so a crash on the way out would not show in it. TOS records a
    # crash at $380; the run dumps that record when it stops, long after the probe has ended.
    try:
        rec = open(os.path.join(work, f"{name}-crash.bin"), "rb").read()
    except OSError:
        rec = b""
    want(len(rec) == 0x6c, "no dump of the crash record at $380")
    if len(rec) == 0x6c:
        crashed = rec[:4] == b"\x12\x34\x56\x78"
        if name == "emutos-l1":   # the planted record must still be the planted one
            want(crashed and rec[0x44] == 3 and rec[0x4c:0x5a] == bytes.fromhex("0015000f404a4a792300000f404c"),
                 f"the planted crash record changed: exception {rec[0x44]}, stack {rec[0x4c:0x5a].hex()}")
        else:
            want(not crashed, f"TOS recorded a crash after the probe ran: exception {rec[0x44]}, stack {rec[0x4c:0x6c].hex()}")
    if name == "tos104-reset":
        # the run stops at the ROM's reset entry; without a reset it runs to the usual stop and leaves no such dump
        try:
            magic = [open(os.path.join(work, f"{name}-reset-{a}.bin"), "rb").read() for a in ("420", "43a")]
        except OSError:
            magic = None
        want(magic is not None, "the probe did not reset the ST after its report (R=1)")
        want(magic is None or magic == [bytes(4), bytes(4)],
             f"not a cold reset: memvalid/memval2 were {[m.hex() for m in magic or []]}")
        # and the ST came back: TOS booted again, set the magic longs and the top of RAM, and the desktop started
        # the autostart program, which started the probe again
        try:
            back = [open(os.path.join(work, f"{name}-back-{a}.bin"), "rb").read() for a in ("420", "43a", "42e")]
        except OSError:
            back = None
        want(back is not None, "the ST did not come back to the desktop and start a program after the reset")
        want(back is None or back == [bytes.fromhex("752019f3"), bytes.fromhex("237698aa"), bytes.fromhex("00100000")],
             f"TOS did not finish booting after the reset: memvalid/memval2/phystop {[b.hex() for b in back or []]}")
    if name != "tos100":
        want("drives.C" in k, "drives.C")
    if name == "emutos-args":
        want(int(k.get("speed.card_kbps", "0")) > 0, f"speed.card_kbps {k.get('speed.card_kbps')}")
        shot = os.path.join(work, "hd-emutos-args", "SHOT.SCR")
        try:
            png = stprobe.degas_to_png(open(shot, "rb").read())
            open(os.path.join(work, "emutos-args.png"), "wb").write(png)
        except (OSError, ValueError) as e:
            problems.append(f"screenshot: {e}")
    if problems:
        fails += 1
        print(f"FAIL {name} ({path}): " + "; ".join(problems))
    else:
        print(f"PASS {name}: {len(k)} keys, {len(rep['raw'])} lines, end line checks out")

# tos104-hostile: the planted state (see the shell part) must not hang or crash the probe, and the report says what
# it found: the stalled timer, an OS header it could not read, a cookie jar cut at the top of RAM
name, problems = "tos104-hostile", []
path = os.path.join(work, "hd-tos104-hostile", "REPORT.TXT")
if not os.path.exists(path):
    problems.append("no report written: the probe hung or crashed")
else:
    rep = stprobe.parse_report(open(path, encoding="latin-1").read())
    k = rep["keys"]
    if not rep["ok"]:
        problems.append(f"report not intact: {rep['problems']}")
    if os.path.getsize(path) % 2:
        problems.append(f"report file has an odd length, {os.path.getsize(path)} bytes")
    if "speed.hz_stalled" not in k:
        problems.append("no speed.hz_stalled with the 200 Hz timer stopped")
    if k.get("midi.listen_ms") != "0":
        problems.append(f"midi.listen_ms {k.get('midi.listen_ms')}: a listen timed by a stopped clock")
    if k.get("os.header") != "$00F00000" or "os.header_error" not in k or "os.version" in k:
        problems.append(f"os.header {k.get('os.header')}, os.header_error {k.get('os.header_error')}, os.version {k.get('os.version')}")
    if k.get("sys.cookies") != "1" or not k.get("sys.cookie.0", "").startswith("ABCD $12345678"):
        problems.append(f"sys.cookies {k.get('sys.cookies')}, sys.cookie.0 {k.get('sys.cookie.0')}")
cases[name] = None
if problems:
    fails += 1
    print(f"FAIL {name}: " + "; ".join(problems))
else:
    print(f"PASS {name}: {len(k)} keys; stalled timer, bad OS header and cut cookie jar reported, report intact")

# tos100-cart writes no report (no disk that early in TOS's boot); what counts is the caller's stack. The run kept
# memory $4000-$4FFF at the Pexec that starts the probe (before_exec) and at the instruction after it (back).
# TOS 1.00's boot stack tops out at $4DB8 and the cartridge's init routine runs on it. The caller's frames reach
# from its 16 bytes of Pexec arguments up to the top. The top 8 bytes are TOS's to reuse at every program start,
# whatever the program does: it starts programs with all interrupts allowed, so the first instruction takes a
# horizontal blank interrupt (a 6-byte frame), and TOS's handler for it saves one word (seen at $FC061E).
import re
name, problems = "tos100-cart", []
BOOT_STACK_TOP, DUMP_BASE = 0x4DB8, 0x4000
def dump(mark):
    try:
        return open(os.path.join(work, f"{name}-{mark}.bin"), "rb").read()
    except OSError:
        return None
before, back = dump("before_exec"), dump("back")
try:
    sps = re.findall(r"\bA7 ([0-9A-F]{8})", open(os.path.join(work, name + ".out"), errors="replace").read())
except OSError:
    sps = []
if before is None or not sps:
    problems.append("the cartridge never started the probe")
elif back is None:
    problems.append("the probe did not return to the cartridge")
else:
    lo, hi = int(sps[0], 16) + 16, BOOT_STACK_TOP - 8
    changed = [a for a in range(lo, hi) if before[a - DUMP_BASE] != back[a - DUMP_BASE]]
    if not (DUMP_BASE < lo < hi):
        problems.append(f"the cartridge's stack pointer ${sps[0]} is not on TOS 1.00's boot stack")
    elif changed:
        problems.append(f"{len(changed)} bytes of the caller's stack changed while the probe ran "
                        f"(${changed[0]:04X} to ${changed[-1]:04X}, watched ${lo:04X} to ${hi - 1:04X})")
try:
    rec = open(os.path.join(work, f"{name}-crash.bin"), "rb").read()
except OSError:
    rec = b""
if len(rec) != 0x6c:
    problems.append("no dump of the crash record at $380")
elif rec[:4] == b"\x12\x34\x56\x78":
    problems.append(f"TOS recorded a crash: exception {rec[0x44]}, stack {rec[0x4c:0x6c].hex()}")
if problems:
    fails += 1
    print(f"FAIL {name}: " + "; ".join(problems))
else:
    print(f"PASS {name}: the probe returned and the caller's stack (${lo:04X} to ${hi - 1:04X}) is unchanged")
total = len(cases) + 1
print(f"stprobe hatari tests: {total - fails} pass, {fails} fail")
sys.exit(1 if fails else 0)
EOF
