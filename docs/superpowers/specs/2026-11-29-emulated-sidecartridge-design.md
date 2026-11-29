# Emulated SidecarTridge in the emulator (design)

Marc, 2026-11-29: "Hatari needs to be able to use an emulated SidecarTridge" and "debug the DevOps and
SidecarTridge software"; approach 1 below approved the same day ("proceed with everything"). Lines not marked
as Marc's are the agent's calls.

## Intent

The mod's emulator can boot with a SidecarTridge in the cartridge port that runs the real DevOps ST-side code
under Marc's own TOS 1.00, so that everything done on the real 1040ST through the cartridge can be rehearsed
and debugged on this host first: the setup screen, G and U, drive D:, the runner, REMOTE.ACC and the mod's own
cartridge verbs. The first use is finding out why the real ST bombs when DevOps starts.

## Goals

- `/atari emu start --cart devops` shows the DevOps setup screen in the Emulator view; G, U and V act as on
  the real cartridge; after G the desktop has a drive D: backed by a host folder.
- The mod's `cart`, `card`, `st` and `rc` verbs can be pointed at the emulated cartridge and behave as against
  the real one, through the same workers.
- The cartridge's answers can be delayed or withheld on purpose, to see what the ST-side code does when the
  cartridge is slow.
- Every part that is not the real thing is named in the status, so nobody mistakes a clean emulator run for
  proof about the hardware.

## Non-goals

- Booster, the File Manager and the Drives Emulator apps (X on the setup screen says so and stays there).
- A patched Hatari, or a host build of the firmware's RP2040 code.
- Reproducing RP2040-side defects, Wi-Fi, SD-card timing or the ST's memory hardware.

## Anti-goals

- Firmware code or its ROM image in this repository. The ROM image is read at run time from a file on Marc's
  machine; the cartridge logic is written from `docs/reference/md-devops-protocol.md`, never from the firmware
  source.
- A cartridge verb reaching the real ST when the user believes they are in the emulator, or the reverse.

## Approaches

1. **Stock Hatari, cartridge played through the debugger (chosen, Marc's pick).** Hatari maps the ST-side ROM
   image as the cartridge. Trace breakpoints at the firmware's send routines and wait loops print the CPU
   registers (and save the buffer a write command carries) without stopping the emulation; the worker reads
   them from Hatari's output, performs the command, and writes the result and the acknowledgement into the
   cartridge's memory through Hatari's command pipe. Proven by a spike on 2026-11-29
   (`/data/retro/build/sidecart-emu/spike`): 211 live acknowledgements, the firmware's full runner cycle, also
   with 100 ms added per answer. Costs: no Hatari build. Limits: the ST's "send" itself does nothing, so a fault
   in the send path cannot show; answers arrive at frame granularity (about 20 ms).
2. Patched Hatari with a cartridge-port device. Faithful bus timing; needs a fork that is built and kept up.
   Not chosen now; the cartridge model below does not depend on the transport, so it can move to this later.
3. Emulate only what the cartridge provides (Hatari's own hard-disk emulation as D:). Rejected: it runs none of
   the DevOps code, so it cannot be used to debug it.

## Parts

- **Cartridge model** (`scripts/cartemu.py`, new): builds the 128 KB cartridge image from the ROM file and the
  cells the RP2040 presets; decodes a command from a register dump; implements every GEMDRIVE command on a host
  folder, the runner's requests and frames, the advanced hook, the debug window and the setup screen; keeps the
  runner state. Pure functions over a folder and a memory-write list, so it is tested without Hatari.
- **Transport** (in `scripts/emu.py serve`): starts Hatari with the cartridge image and the breakpoint file,
  feeds register dumps to the model, sends the model's memory writes as one debugger script per answer (result
  first, acknowledgement last), applies the configured delay. Fast-forward is off while a cartridge is in,
  because the firmware's timeouts are loop counts.
- **HTTP interface** (in the same worker process, 127.0.0.1 only, port published in `emu status`): the
  endpoints the mod's own workers call (`sidecart.py`, `card.py`), with the real cartridge's shapes and status
  codes as the protocol document gives them.
- **Mod**: `emu_start` takes `cart: "devops"`; the Emulator view and `emu status` name the cartridge, its card
  folder, its address and what is not emulated; `/atari target emu|st` points the `cart`, `card`, `st` and `rc`
  verbs at the emulated or the real cartridge. The target is shown in the pane's first line, goes back to `st`
  when the emulator stops and at session start, and the confirm gates are unchanged.

## Decisions

- **ROM image**: `$ATARI_HOME/cart/devops.rom`, made by `cartemu.py rom --from FILE` from a raw image or from a
  firmware build's word table. Only images whose sha256 is in the model's table of known builds are accepted
  (the breakpoint addresses belong to a build); an unknown one is refused with its hash.
- **Card folder**: `$ATARI_HOME/emu/card` is D:. It is its own folder, never the real card's mirror; files get
  there through the emulated interface exactly as on the real card.
- **Boot**: with a cartridge the emulator boots from A: like the real ST (Hatari cannot combine a cartridge
  image with its own hard-disk emulation). REMOTE.ACC therefore loads from the floppy in A: and polls
  `D:\REMOTE\` through the real GEMDRIVE code, which is the real machine's arrangement.
- **Setup screen**: the 20 s countdown to the runner, G, U, V and X behave as the protocol document describes;
  X shows "Booster is not emulated".
- **Fault controls**: `--cart-latency MS` delays every answer; `--cart-mute N` withholds the Nth answer so the
  ST-side timeout path runs. Both are named in `emu status` while set.
- **Machine**: TOS 1.00 from Marc's ROM dump by default, 1 MB, as today; TOS 1.04 stays selectable.

## Acceptance

Run in Hatari, each checked on a screenshot or a file, under TOS 1.00 and repeated under TOS 1.04:

1. The setup screen appears; with no key the runner starts after the countdown; G gives a desktop with D:.
2. D: lists the card folder; a program started from D: runs; a file the ST writes to D: appears in the folder
   with the same bytes; a 100 KB file reads back identical.
3. `sidecart.py status`, `card.py ls / put / get / rm` and `sidecart.py run` of a small program work against the
   emulated interface unchanged.
4. RCCHECK.TOS passes the transport check; REMOTE.ACC on the A: floppy answers `rc status` and one click.
5. With `--cart-mute` on a GEMDRIVE command the ST-side timeout path runs and what the ST then does is recorded.

## Left to the builder

Module layout inside `cartemu.py`, the font used for the setup screen, how the transport pairs a send dump with
its wait dump, test names.

## Gaps / not covered

- The model is written from a description of the firmware, so a mistake in that description is a mistake in
  the model; the acceptance runs against the real ST-side code are the check.
- Timing: answers come at frame granularity and the send path is inert. A bug that needs the real bus timing
  or the real RP2040 main loop will not reproduce here.
- Nothing in this design explains or tests the ST's memory hardware.
