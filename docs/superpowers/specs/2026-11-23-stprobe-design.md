# STPROBE: a system probe for the 1040ST

Approved by Marc 2026-11-23 ("yes, write it up and build the first version") from the design given in
the session that day. This document writes that design down and fixes the first version's scope.

## Why

Today what we know about the ST comes from one-off programs (BOARDPRB, POSTMORT) and from Marc reporting
what he sees. A single probe that collects everything software can see, stores each run on Linux and
compares runs gives three things:

- a baseline of the machine as it is now;
- a precise answer to "what changed?" after a TOS board, a Booster update or new firmware;
- the automatic check for later SidecarTridge work (the "Ultimate for the ST" project), replacing manual
  reports.

## Goals

- One ST program, `STPROBE.TOS`, that reports system, memory, CPU, video, floppy, MIDI, ports, drives,
  clocks, installed hooks and speed, in a line format a host can parse and check for loss.
- One host worker, `scripts/stprobe.py`, that runs the probe through the DevOps runner, imports reports
  written elsewhere (studio mode, Hatari), stores them as JSON and shows and compares them.
- `/atari probe ...` verbs in the mod.
- Reference reports from Hatari with Marc's own TOS 1.00 dump, TOS 1.04 and EmuTOS.

## Non-goals

- Anything software cannot see: board revision, chip versions, ROM chip count, voltages.
- Rewriting what upstream already ships (the Multidevice Test app checks the cartridge port lines).
- Firmware changes on the cartridge.

## Anti-goals (failure even if it works)

- A probe that can hang or crash the ST in its default mode.
- A probe that writes anything except its own report files.
- A report that silently lost lines over the debug channel and looks complete.

## Constraints

- Clean-room code only; built with the repo's own toolchain (`atari/build.sh`, Fedora m68k gcc, `-mpcrel`,
  position independent, no libc).
- Must run on a 1 MB ST under TOS 1.00, TOS 1.04 (RAM, studio mode) and EmuTOS.
- Under the DevOps runner on ROM TOS 1.00, programs crash on their way back (seen 2026-10-24; cause found
  2026-11-23, see Gaps: TOS 1.00 starts a program on its caller's supervisor stack), so the
  runner path loads EmuTOS first, as `st image` already does. The ROM header is still read, so the report
  shows both the ROM TOS and the running OS.
- md-devops v1.1.0 GEMDRIVE bugs: Fread over 4,096 bytes overruns the buffer (#22), odd-sized reads go
  wrong (#21), Fseek fails (#19). The probe reads and writes in even chunks of at most 4,096 bytes and
  never seeks.
- In studio mode the Drives Emulator owns the ROM3 command range, so the probe emits debug bytes only when
  asked (`D=1`, which the runner path passes).
- Floppy and hard disk drives are never written. Dfree is never called on A: or B: (an empty drive raises
  a critical error, which the desktop turns into an alert that waits for a click).

## Safety levels

| Level | What it may do | First version |
|---|---|---|
| 1 read-only | read RAM, system variables, the ROM and registers every ST has; OS calls that only report; timing loops; a passive MIDI listen (bytes are counted where the OS buffers them and never taken off its buffer) | yes |
| 2 register probing | bus-error guarded reads of optional addresses; guarded instructions for the CPU type; a palette write read back and restored; one boot sector read from drive A: | yes, the default |
| 3 active | RAM pattern test, full floppy read, rotation speed, MIDI send, keyboard controller queries | no |

Level 1 sections run before level 2, and a `P step <name>` line precedes each section, so a crash
leaves the earlier data and names the step that crashed.

## Approaches considered

1. **One ST program plus a host worker** (chosen): the ST program sees everything software can see; the
   host adds what only it sees (cartridge firmware, health counters) and keeps the history.
2. **Extend BOARDPRB**: smaller start, but BOARDPRB writes a ROM dump and fixed paths; mixing the two
   jobs makes both harder to run in studio mode.
3. **Read the ST's memory from the host only** (`adv_meminfo`, VBL hook): no program needed, but it sees
   only what the runner exposes and nothing works in studio mode.

## Report format (version 1)

ASCII lines `P <key> <value>`, the key `section.name`, the value the rest of the line. Hex values carry a
`$` prefix. The first line is `P probe.format 1`; the last is `P end lines=<n> sum=<hex>`, where n counts
every `P` line before it (the `P step` lines too) and sum is the 32-bit sum of their bytes including each
line's `\n` (a file's CR is not counted). A host that receives a different count or sum, or a first line
that is not `P probe.format` with a format it reads, marks the report damaged. `P step <name>` lines are
progress markers, not report data. A screenshot is taken before the first line (so it shows the screen the
probe started on), but its `video.screenshot` key follows the `probe.*` lines. A report file of odd length
gets one extra line end after the end line, so every write is even (GEMDRIVE v1.1.0, #21).

Options on the command line, space separated: `L=1|2` level (2), `M=<s>` MIDI listen seconds (2; 0 skips),
`O=<path>` report file, `S=<path>` screenshot as a Degas file, `B=<path>` file to read for the card
speed test, `D=1` emit on the debug channel, `K=<s>` pause after the screen summary (0 = none), `R=1` end
with a cold reset of the ST instead of returning to the caller. An empty command line (studio menu,
desktop, AUTO folder) means `L=2 M=2 O=\STPROBE.TXT K=3`: the root of the current drive, wherever the
program was started from (the STUDIO menu sets the program's folder as the current one). An empty `O=`
writes no file.

Added after the first runs on the real ST (2026-11-23):

Added after the 2026-11-24 gap audit:

- Every wait on `_hz_200` gives up when the clock stops moving (about a second of polls without a tick on an
  8 MHz ST; the asm loops also cap their count): `speed.hz_stalled <step>` names the step that found it, the
  timed figures after it are left out, and the MIDI listen, the card read test and the end pause are skipped.
- The MIDI listen follows the buffer's tail and never moves its head: `midi.pending` (bytes waiting before the
  listen, not counted) and `midi.full` (the buffer filled, so the count is a lower bound).
- The OS header is read only when `_sysbase` points into RAM or the ROM window (`os.header_error` otherwise);
  cookie jar entries and the VBL queue are read only where they lie wholly below `phystop`; a failing Fclose
  fails the file write.

- `crash.*` keys report what TOS's exception handler left at $380 from an earlier crash (the magic, the
  exception number, the registers, the user stack pointer and 16 stack words).
- After the end line STPROBE sends `T <step> <value>` lines on the debug channel only (`report.done`,
  `file.start`, `file.done`, `screen.done`, `mfree`, `mfree.done`, `exit`, and `reset` with `R=1`). They
  are not report data; they tell the host how far the program got on its way out.

Sections: `probe`, `rom`, `os`, `mem`, `sys` (system variables, cookies), `vec` and `vblq` (where the
exception, trap, interrupt and system vectors point, with any XBRA chain), `cpu`, `video`, `ports`
(MFP, PSG port A, printer and serial lines, ACIA status), `midi`, `clock`, `drives`, `floppy`, `hw`
(guarded optional addresses), `speed`.

## Host worker

`scripts/stprobe.py` (stdlib only), JSON Lines out like the other workers:

- `run [--level N] [--midi S] [--screenshot] [--drive C]`: needs DevOps with its runner; loads EmuTOS when
  the ST runs ROM TOS; uploads `STPROBE.TOS` when its size differs; opens the debug stream; runs the probe
  (load, exec, wait, unload); prefers the report file when its count and sum check out, else the debug
  copy, marked damaged if neither checks out; adds the cartridge's own status; stores the result. It stops
  before running (3) when an old report or screenshot on the card cannot be removed, and returns 1 when a
  requested screenshot does not arrive. It frees the basepage only after a clean exit or a load that was
  never started: after a timeout the program may still run, after a lost program the ST may have restarted.
- `run --rom [--back S]`: probes the ROM TOS that is running. No EmuTOS, `O=` empty, no screenshot,
  `R=1`; the report is the debug copy; the `reset` trace line is the expected end, not an exit code; the
  worker then waits (120 s by default) until the runner is active and idle and the ST answers `meminfo`,
  and returns 6 if it does not. A probe that returns an exit code instead of restarting is an error (5).
  "No file" means STPROBE writes none; the worker still uploads `STPROBE.TOS` through the cartridge when
  the card's copy differs.
- Every `run` writes a log, `$ATARI_HOME/probes/logs/<UTC stamp>-run.jsonl`: the start parameters, each
  call to the cartridge with arguments, time and result or error, every event, every debug line, and
  the traceback of a worker error (exit code 7). A runner that is idle again with no exit code after
  the exec is reported at once as a lost program, with the last trace line.
- `import FILE [--source NAME]`: a report written in studio mode, by hand or in Hatari.
- `pull [REMOTE]`: fetch a report from the card through a manage app and import it (default
  `/STPROBE.TXT`, where studio mode's D: writes it).
- `list`, `show [REF]`, `diff [A] [B]`: REF is a file or `latest`, `-2`, ...; diff skips volatile keys
  (timers, counters) and flags speed changes over 5%.

Store: `$ATARI_HOME/probes/<UTC stamp>-<source>.json`, holding the raw lines, the parsed keys, and
`meta` (source, time, transport, damaged, last step, exit code, cartridge status). Screenshots go next to
it as PNG. A stored report, screenshot or run log is never replaced: a name already taken in the same
second moves the stamp on by a second (`meta.taken_utc` keeps the time).

- Every run stores DevOps's hook state (`GET /runner/adv`: installed, `vbl` or `etv_timer`) in the report's
  `meta.hook`. A run that loses the ST (no exit code, a lost program, no return after `R=1`) or cannot start
  EmuTOS asks once through `POST /runner/adv/meminfo`, which the ST answers from inside that interrupt; the
  answer goes into `meta.alive` and the error text. Not known: whether the hook is still in its vector after a
  given crash, so "no answer" does not prove the ST is dead.

## Tests

- `scripts/test_stprobe.py` (unittest): parsing, the end-line check, damage detection, diff rules,
  Degas to PNG, the crash record, trace lines, run logs, and a whole run in both modes against a
  scripted cartridge. `scripts/test_sidecart.py`: the waits on the runner against recorded states.
- `atari/test_stprobe_hatari.sh`: builds the probe and runs it in Hatari under EmuTOS and TOS 1.04
  (GEMDOS drive, autostart) and under Marc's TOS 1.00 dump (AUTO folder on a floppy image), then checks
  each report's end line and known facts (1 MB, 68000, the ROM version and CRC of the image used).
  A sixth case, `tos100-cart`, starts the probe from a test cartridge (`atari/supcart.S`) the way the DevOps
  runner does (supervisor mode, inside TOS's boot, Pexec 5 then Pexec 4) and requires the caller's stack,
  from its Pexec arguments up to 8 bytes below the boot stack's top, to be unchanged when the probe returns.
  Since 2026-11-24: every report must start with `P probe.format` and have an even length; the TOS 1.04
  case starts from `C:\TOOLS` and must write `C:\STPROBE.TXT`; the level 1 case gets MIDI input from the
  probe's start and must leave it in the OS buffer; the reset case must boot again to the desktop and start
  the autostart program once more; a seventh case, `tos104-hostile`, stops Timer C, points `_sysbase` at
  $F00000 and plants a cookie jar cut at the top of RAM at the probe's first system call, and the probe must
  finish and report each.

## Left to the builder

Exact key names inside each section, the summary layout on the ST's screen, the `show` layout, and
which vectors are listed.

## Gaps / not covered

- Real hardware runs come after the Hatari tests and need DevOps running on the ST; Hatari does not
  model the cartridge, so the debug channel and GEMDRIVE are only tested on the real machine.
- No builder check by a second reader was run on this document; Marc approved the design in
  conversation and the same session builds it.
- Found while building (2026-11-23): Hatari patches 4 bytes of TOS 1.00 and of TOS 1.04 in memory, so
  under Hatari `rom.crc32` matches the emulated ROM, not the image file; on the real ST it should match
  the ROM dump, which no run has shown yet. The 68000 ignores a vector's top byte, where TOS 1.x keeps
  the exception number, so `vec.*` classes the low 24 bits. A plain ST's palette has 3 bits per colour
  and the 4th read back differently between two Hatari runs, so `diff` compares 3 bits unless a report
  shows the STE palette.
- Real ST, 2026-11-23 (TOS 1.00 in ROM, 1 MB, md-devops v1.1.0): three runs under the ROM TOS runner
  delivered intact reports over the debug channel, and none returned to DevOps: the GEMDOS call after a
  card-file write crashed (10 bombs seen), and with no file the return to DevOps crashed (9 bombs seen). The first fault's program
  counter is lost: TOS's handler faulted again and overwrote the record at $380.
- Cause, found 2026-11-23 in Hatari with the ST's ROM dump: TOS 1.00 sets every new program's supervisor
  stack to $4DB8 (`move.l #$4DB8,(a0)` at $FC82C6), the top of its own boot stack (`lea $4DB8,sp` at $FC0280
  and $FC0C0C). The DevOps runner is a cartridge init routine that loops on that boot stack and calls Pexec
  from it, so a program's interrupts, traps and Supexec calls push over the runner's frames and over the
  context GEMDOS saved for it. Measured with the test cartridge and the unfixed probe: 86 bytes of the
  caller's stack changed and its saved registers came back wrong. The same test on TOS 1.04 changed 14 bytes
  of the saved registers (programs start at $378A there); EmuTOS changed none (programs start at $7FE0,
  the caller ran at $EA2).
- Fix, in `crt0.S` behind `OWN_SSTACK` and linked into STPROBE only (`build.sh`, `own_sstack`): the first
  instructions call `Super(0)` and then `Super(top of a 4 KB stack in bss)`, which leaves the program in user
  mode with a supervisor stack of its own. The report carries `sys.ssp_start` and `sys.ssp_own`. With it
  the test shows no change below the top 8 bytes, which TOS itself reuses at every program start (the
  6-byte start frame, and one word saved by its horizontal blank handler at $FC061E). Not covered: the
  instructions before the first `Super` returns still run on the shared stack; the build has not run on
  the real ST; the test cartridge has no GEMDRIVE hook, so the crash after a card-file write is not
  reproduced and its cure by this fix is expected, not shown.
- `run --rom` and `R=1` follow from that. `R=1` passes in Hatari on TOS 1.04; `run --rom` passes against
  a scripted cartridge. One run on the real ST (2026-11-23 14:44 EST, from a fresh power-on, log
  `20261123-194414-run.jsonl`): intact report, every trace line through `reset 0` at 17.9 s, the runner
  shown idle at that same poll, then `meminfo` unanswered (504) for 180 s while the cartridge reported
  `active: true`. The screen was not recorded, so it is not known whether the ST hung in the reset, sat
  at DevOps's setup menu, or reached the desktop without the runner. An ST-only reset is therefore not a
  way back to a working runner on this machine; only a power-cycle is known to be.
- Seen in that report and not explained: DevOps's hook ($F5D58) sat in `etv_timer` with `vec.vbl` in ROM,
  where the morning's report had it in `vec.vbl`.
- The default run (EmuTOS first) did not complete on the real ST that day; no attempt began on a freshly
  powered ST, so it is undecided. The anti-goal "a probe that can hang or crash the ST in its default
  mode" is therefore not met yet on this machine.
- A screenshot needs a card file, so there is none under ROM TOS.
- 2026-11-24 changes are tested in Hatari and against a scripted cartridge only. Not planted: a failing
  Fclose, a VBL queue running past the top of RAM, a clock that stops in the middle of a timing loop (the
  test stops it before the first). By cycle count (not measured), the extra compare in the CPU and copy loops adds about 2% to each pass, so
  `speed.*` figures from older builds read slightly higher. Hatari showed that MIDI input already streaming
  while TOS sets up its ACIAs leaves the shared ACIA interrupt unserviced (TOS 1.04 and EmuTOS alike); whether
  a real ST does the same was not checked.
