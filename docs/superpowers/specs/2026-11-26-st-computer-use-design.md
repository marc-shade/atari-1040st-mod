# ST computer use: the host sees the 1040ST's screen and drives its keyboard and mouse

Status: DRAFT for Marc's approval (2026-11-26). Not approved yet; nothing is built.

## Why

Marc, 2026-11-25: "we need 'computer use' on the Atari 1040ST to be a feature of our code". Today an agent
only learns what the ST shows when Marc describes it, and can only act on the ST by asking Marc to press
keys. Computer use closes that loop: the agent takes a screenshot, decides, presses keys or clicks, and
checks the result, the same way it drives a Linux desktop. It also turns Marc's manual reports during ST
debugging (bombs, dialogs, which key was pressed) into something the agent observes itself.

## Decided by Marc

- Software only (Marc chose option 1 on 2026-11-25): no keyboard-port microcontroller, no video capture,
  no new hardware.
- Booting with a floppy in drive A: is fine (2026-11-25), as long as it does not conflict with the
  SidecarTridge. It does not: in GEMDRIVE-only mode the cartridge's drive is D: and A: stays the boot
  drive (memory: never GEMDRIVE as C:).
- The research and the "how" were handed to the agent ("you need to figure out how to send signals to
  TOS"). The calls below marked "my call" are the agent's.

## Goals

1. A desk accessory `REMOTE.ACC` on a boot floppy that, while the cartridge runs DevOps in mode [G]
   (GEMDRIVE only), takes commands from a file on D: and:
   - presses and releases keys as if typed on the real keyboard (modifiers, Return, arrows, function keys);
   - moves the mouse to an absolute screen position, presses and releases buttons, clicks, double-clicks
     and drags;
   - writes a screenshot (resolution, palette, 32,000-byte frame) to a file on D:;
   - reports its own state (version, ROM check, resolution, mouse position, last command done).
2. A host worker `scripts/remote.py` that writes commands, waits for the acknowledgment, fetches
   screenshots and converts them to PNG.
3. Mod verbs (`/atari rc ...` and tool actions `rc_*`) so an agent session can look at the ST and act on
   it in one call each.
4. A boot floppy layout Marc can build on the ST himself: `REMOTE.ACC` in A:\ plus a `DESKTOP.INF` that
   shows the D: icon.

## Non-goals

- Programs that are not GEM programs (plain `.TOS` programs, games, anything that takes over the
  keyboard). A desk accessory only runs while a GEM program waits for events; outside GEM, commands
  queue until GEM is back. Stated, not worked around, in v1.
- Live video. One screenshot per request; a later version may stream changes through the debug window.
- Runner mode [U]. It crashed this machine on 2026-11-25; this feature must not depend on it.
- Anything on the cartridge firmware.

## Anti-goals (failure even if it works)

- An accessory that can crash or hang TOS, or that leaves a key or mouse button held down when commands
  stop arriving.
- A click or key sent twice because a retry repeated a command that had already run.
- A screenshot that is silently wrong (torn, wrong palette, wrong resolution) and looks fine.
- Writing anywhere on the ST except its own files in `D:\REMOTE\`.

## Constraints

- Clean-room code only (no code from KEYB_INJ, aVNCServ or md-devops; their documented behavior is
  research input). md-devops GPL source stays read-only.
- Built with the repo toolchain (`atari/build.sh`: Fedora m68k gcc, `-mpcrel`, own `crt0.S`, no libc),
  position independent, d2/a2 treated as scratch around traps.
- Targets this ROM: TOS 1.00, CRC `$D331AF30`. The accessory checks the ROM before using any private ROM
  address and refuses the private paths on any other ROM (reports it, does nothing harmful).
- GEMDRIVE v1.1.0 limits from the STPROBE work apply: give `Fopen` a 256-byte readable zero-padded path
  buffer, read and write in chunks of at most 4,000 bytes, check the `Fclose` result.
- Never call GEMDOS, AES or VDI from an interrupt.
- Agent never pushes; Marc pushes.

## Approaches considered

**Where the ST-side code runs.** (a) Desk accessory polling on an AES timer (picked). AES schedules it
whenever the GEM program waits for events, which is the only time it is safe to do GEMDOS file I/O.
(b) Resident `.PRG` that hooks trap #1/#2 and polls when the foreground program enters the AES. Works
only when the program makes calls, needs GEMDOS nesting tracking (Pexec, termination), and is much harder
to get right on TOS 1.00. (c) Runner [U] mode writing commands into RAM from the VBL hook: no file I/O on
the ST at all, but that mode crashed this machine. My call: (a).

**Keyboard path.** (a) Call the ROM's own scancode routine (`$FC29AA`, `D0.B` = scancode, `A0` =
`Iorec(1)`, `A5` = 0, supervisor mode). It updates Shift/Control/Alternate state and translates with the
machine's own tables, exactly like a real key; Hatari showed Shift+A arriving as `$001E0041` (picked).
(b) Write translated longs straight into the `Iorec(1)` ring: simpler, but no modifier state and no key
release. Kept as the fallback for a ROM that fails the check. (c) AES `appl_tplay`: broken on TOS 1.00
without a patch. My call: (a), with (b) as fallback.

**Mouse path.** Call the live `mousevec` (`Kbdvbase()+$10`) with relative IKBD packets
`[$F8|buttons, dx, dy]`, the same path real mouse data takes, so GEM sees normal clicks, drags and menu
tracking. Absolute positioning: read the current position with `graf_mkstate`, send deltas of at most
±127 per packet, read back and correct before pressing. Writing the Line-A mouse variables directly was
rejected: it skips GEM's button-transition bookkeeping.

**Screen path.** (a) The accessory writes the screen to `D:\REMOTE\SCREEN.PI` on request, in the format
STPROBE already writes and `scripts/stprobe.py` already converts (`degas_to_png`): 34-byte header
(resolution word, 16 palette words) plus 32,000 bytes (picked). (b) Stream changed tiles through the
debug window: faster, but the ring is 8,192 bytes, overwrites when the reader is slow, and is untestable
in Hatari. Left for a later version if (a) is too slow. My call: (a).

**Acknowledgment path.** (a) A small file `D:\REMOTE\ACK.TXT` written by the accessory after each batch
(picked): the same path in Hatari and on the real machine, so the tests prove what runs on the ST.
(b) Bytes through the debug window: no file write, but not testable in Hatari. My call: (a); revisit only
if the extra write per batch is measurably slow.

## Design

**Files on D: (the card's GEMDRIVE folder `/REMOTE/`).**
- `CMD.TXT`: one batch. The host writes it as `CMD.TMP` and renames it, so the ST never reads a half
  written batch. First line: `RC1 <session> <seq> <count> <checksum>`; then one command per line.
- `ACK.TXT`: written by the accessory: `RC1 <session> <seq> <status> <mouse x> <mouse y> <rez>` plus an
  error line when a command failed. The host waits for its `seq`.
- `SCREEN.PI`: the latest screenshot.
- `KEYTBL.BIN`: the machine's keyboard tables (`Keytbl`, unshifted / shifted / Caps Lock, 128 bytes each),
  written once at start. The host builds its character-to-scancode map from the machine's own tables
  instead of assuming a US or German layout (my call; the ROM's country is not established).

**The accessory loop.** `appl_init`, `menu_register` (shows "Remote" in the Desk menu, my call: a way to
see it is loaded and its state), then `evnt_multi` with `MU_TIMER` (positive delay, my call 200 ms; TOS
1.00 mishandles a zero delay) and `MU_MESAG`. On each timer: open `CMD.TXT`; if absent, or its
`session/seq` is the one already done, close and wait again. Otherwise validate the header and
checksum, run the commands in order, write `ACK.TXT`, remember the `seq`. A batch is never run twice.

**Commands (v1).**
- `key <scancode> down|up`, `tap <scancode> [mods]` (press with Shift/Control/Alternate, release in reverse).
- `type <text>`: the host turns text into `tap` commands with `KEYTBL.BIN`; the accessory only sees scancodes.
- `move <x> <y>`, `down left|right`, `up left|right`, `click <x> <y> [left|right]`, `dclick <x> <y>`,
  `drag <x1> <y1> <x2> <y2>`.
- `wait <ms>`: AES timer wait inside a batch (lets GEM react between steps; double-click timing is kept
  inside one batch so cartridge latency cannot split it).
- `shot`: write `SCREEN.PI`.
- `hello`: rewrite `KEYTBL.BIN`, report version and ROM check.

**Input timing.** Each key or button edge is a separate call from accessory context with interrupts
raised to IPL 6 around the call (so the real IKBD interrupt cannot interleave with a half-sent packet),
then a short timer wait so GEM sees each transition. Every key or button the accessory pressed is
tracked; at the end of each batch, and on any error, anything still held is released.

**Boot floppy.** Marc formats a double-sided 720 KB disk on the ST (the USB drive cannot write DD), boots
[G] mode, and copies `REMOTE.ACC` and `DESKTOP.INF` from `D:\REMOTE\` to A:\. TOS 1.00 loads accessories
only from the boot drive root, which is A:.

Correction, 2026-11-29: `RCCHECK.TOS` goes on the floppy too and is started from A:. DevOps v1.1.0's GEMDRIVE
cannot start a program from D: on TOS 1.00 (firmware review,
`/data/retro/build/devops-debug/firmware-review-20261129.md` section 4.6), so the plan's "double-click
`D:\REMOTE\RCCHECK.TOS`" step is wrong for this machine.

**Host side.** `scripts/remote.py` (Python, clean-room, uses `card.py` for the cartridge API):
`send`, `shot` (returns a PNG path), `status`, `type`, `click` ... each one batch, waiting for the
matching ACK with a timeout, then reporting the ACK line. Mod: tool actions `rc_status`, `rc_shot`,
`rc_key`, `rc_type`, `rc_move`, `rc_click`, `rc_drag`, `rc_batch`; the pane shows the latest screenshot.

## Testing

- Hatari 2.6.1 with Marc's TOS 1.00 dump, a floppy image carrying `REMOTE.ACC` as A:, and a host folder
  as GEMDOS drive D: (`--harddrive <dir> --gemdos-drive d`). The host test writes batches into that
  folder exactly as `remote.py` does over the cartridge.
- Acceptance in Hatari, each checked on the returned screenshot: the Desk menu shows "Remote"; a click
  on a menu title opens that menu; a double-click on the A: icon opens its window; a drag moves a window;
  typed text appears in a desktop dialog field; a batch re-sent with the same `seq` does nothing; a key
  held at the end of a batch is released.
- Then the same acceptance list on the real 1040ST in [G] mode.

## Calls settled after the builder check (all mine, for Marc to check)

- **Transport first, stop on failure.** The first task measures, on the real ST in [G] mode: the
  cartridge's file API answering, a host-written file visible on D:, and the time to write 32 KB through
  GEMDRIVE. If the ST cannot see host files in [G] mode, the work stops and comes back to Marc; there is
  no fallback to [U]. If it works, a screenshot within 5 s end to end is good enough for v1; slower makes
  debug-window streaming the next item rather than a later one.
- **Hatari stands in for GEMDRIVE's limits.** A plain Hatari folder has none of GEMDRIVE v1.1.0's bugs,
  so the Hatari test floppy also carries a small AUTO-folder program that stays resident and refuses the
  calls GEMDRIVE gets wrong (the existing `gdbugs_sys.S` refusals: `Fseek`, reads over 4,096 bytes, odd
  reads). The accessory must pass acceptance with those refusals active.
- **Done means both.** Hatari acceptance gates each build; the feature is done only after the same
  acceptance list passes on the real ST, which needs Marc at the machine (format the disk, pick [G],
  boot). A failure on the real ST is debugged as our code first (Marc, 2026-11-25: the ST runs TOS and
  software fine; the earlier RAM-fault reading was over-stated).
- **Scope is all four goals**, including the mod verbs and the pane showing the latest screenshot.
- **Consistent screenshots.** The accessory takes the shot inside `wind_update(BEG_UPDATE)` (no GEM
  redraw can run), waits for a vertical blank, copies the 32,000 bytes and the palette into its own
  buffer, ends the update, then writes the file. The mouse pointer appears as a person sees it; its
  position is also in `ACK.TXT`.
- **Other ROMs.** One Hatari test boots TOS 1.04 (`/data/retro/roms/tos104us.img`) and checks that the
  accessory refuses its private ROM paths, says so in `ACK.TXT`, and does not crash.

## Builder's call (left open on purpose)

C versus assembler split inside the accessory, the exact checksum, the ACK timeout values, the test
harness layout, and the pane's look.

## Risks

- Whether the accessory gets time inside every GEM program Marc uses (Cubase Lite in particular, and
  modal dialogs). Measured per program in the acceptance runs, not assumed.
- That the cartridge's HTTP file API answers while the ST runs in [G] mode, and how fast a 32 KB
  screenshot write is through GEMDRIVE. Both are measured first, before the rest is built.
- A GEM program that replaces `mousevec` or the keyboard vectors.
- The private ROM addresses are right only for CRC `$D331AF30`.

## Gaps / not covered

- Not run on the real ST: the HTTP API in [G] mode, GEMDRIVE write speed for 32 KB, accessory scheduling
  under Cubase Lite.
- Desktop double-click, drag and menu selection were never exercised, even in Hatari (the research runs
  stopped at BIOS keyboard and VDI mouse state).
- The ROM's keyboard country is not established; the design avoids depending on it.
- Monitor: the 2026-11-24 runner probe reported a colour monitor in low resolution
  (`/data/retro/probes/20261124-003106-runner.json`); the design still handles all three modes.
- The repo has no AES bindings yet (`appl_init`, `evnt_multi` ...), and an accessory needs its own start
  code (no `Mshrink`); both are new work.
