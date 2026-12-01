# Starting a program from D: on TOS 1.00 with DevOps 1.1.0 (task 7, measured in Hatari)

**For a 42-byte test program, yes: it failed in all 19 launches watched, and the cause is in DevOps 1.1.0's own
loader running on TOS 1.00.** When you double-click a program on D:, GEMDRIVE loads it itself and then asks TOS to
start it with Pexec mode 6. TOS 1.00 has no mode 6 and answers -32. So the program never runs. GEMDRIVE never gives
back the memory it took for the program, so the desktop is left owning every free byte (955,454 of them). The
desktop's next memory request gets nothing, and it writes through that empty pointer. The result is a bus error.
TOS shows that as two bombs. The bombs were never seen on screen; the count is inferred from the bus error vector
having run. What came next differed: GEM started again, back at the desktop, in 18 of the 19 launches, and the 68000
froze in 1.

Only the one 42-byte program was tried. A bigger program that GEMDRIVE still manages to load should meet the same
refusal, because TOS 1.00 refuses by the mode number alone. That is inferred from where TOS refuses it, not run. A
program too big for the free memory (the firmware review's missing size check) was not tested.

The runner path breaks the same way, here with the runner's 36-byte NOP0.TOS: `run` returns -32 and keeps the memory.
The next `load` then gets -39 ("no memory") from TOS. GEMDRIVE uses that error number as an address, which gives an
address error, and the machine froze in every such run (6 of 6).

The same boot on TOS 1.04 is the control, and it works: the program runs, exits with its code, and all memory comes
back. The difference between the two TOS versions is the one TOS 1.00 lacks, Pexec mode 6.

All of this was measured in Hatari 2.6.1. The emulator runs your TOS 1.00 dump and the real DevOps 1.1.0 ST code.
The cartridge's Raspberry Pi side is our emulation. Nothing here was run on the real ST.

## What this means for the ST

- **A double-click or the runner's `run` did not start a program on D: on TOS 1.00 with this firmware**, in any
  launch watched. The programs were a 42-byte one that only exits with code 7 (the desktop) and a 36-byte one that
  only exits (the runner). Other programs are expected to fail the same way (see above), but none was run.
- **The runner's `load` followed by `exec` does start a program on TOS 1.00** (NOP0.TOS, the suite's runner100
  case, in Hatari), as long as no failed `run` came before it. That is the start path for ST computer use on TOS
  1.00. Starting from A: has a problem of its own: a program TOS loads from A:\AUTO without the fastload bit clears
  the memory GEMDRIVE lives in (the earlier finding, lead ruling 15, the wipe100 case). A launch from an A: window on
  the desktop was not run.
- **The runner's -32 fits.** The real ST already returned -32 for `run` on 2026-11-23, which matches the first
  half of this path on hardware.
- **After one failed `run`, the next `load` crashes the machine** (it froze in 6 of 6 runs in Hatari). Reset before
  trying again.
- **On a real ST under TOS 1.00, a program load after a failed run will likely halt the ST.** The mod's code warns
  only in `scripts/sidecart.py` (usage lines 36-38, and a comment at line 247): `run` is "TOS 1.04+ only", and the
  loader "leaks the TPA, so the NEXT run bombs". That names the wrong consequence: in Hatari the next `load` halted
  the ST (6 of 6), and a `run` after a failed `run` was not tried here. sidecart.py is left unchanged on this branch
  (lead ruling 45); correcting its text is a follow-up for the owner. The README now carries the warning: after a
  failed `run`, switch the ST off and on before loading any program.
- On TOS 1.04 the D: launch above works. RAN7 has no fastload bit.
- **If the cartridge's Pi stops answering, the ST shows nothing at first.** There is no bomb and no message. Each
  GEMDRIVE command waits 15.5 s (6 tries of 2.58 s), and then the ST carries on as if it had worked. Opening D: that
  way on TOS 1.00 ended about 200 s later in a bus error. The ST restarted and then sat at "Starting DevOps
  Microfirmware...", with every disk call taking 31 s. On TOS 1.04 the D: window opened after about 5 minutes,
  showing one item with no name. This models a Pi that never comes back. The firmware review expects a Pi that stops
  for more than 8 s to be restarted by its watchdog, and that case was not run.

## What was run

Each run used its own emulator home, one emulator at a time, with debugger breakpoints. They recorded every Pexec
call at the trap and on its return, every Pexec's mode and result at TOS's common exit, and the bus and address error
vectors. At each call they took a full 1 MB RAM dump. Free memory comes from GEMDOS's own memory lists, read from the
dumps. The desktop was driven by the keyboard's mouse keys (Alternate + arrows, Alternate + Insert). The boot disk
carries the repository's `atari/remote_desk.inf`, which gives drive D: a desktop icon named CARD.

### Step 1: two launches from a D: window

The program is RAN7.TOS: `Pterm(7)` and nothing else.

| | TOS 1.00 (each launch, all runs alike) | TOS 1.04 (each launch) |
|---|---|---|
| Pexec(0) from the desktop | at PC $FE3616, returns **-32** | at PC $FDD2D8, returns **7** |
| What TOS saw underneath | mode 5 gives basepage $EBCE, then mode 6 gives -32 | mode 5 gives basepage $F096, the program runs |
| Free memory before / after | 955,454 / **0** bytes | 954,232 / 954,232 bytes |
| Who holds it afterwards | the desktop process ($A20E): blocks $EBCE (955,442 bytes) and $EBC2 (12) | nobody, it came back |
| Then | bus error writing $0 at PC $FECF48 (2 bombs by the vector, not seen on screen), GEM starts again (18 of 19, plus 1 run of 5 on 52413e6 with an address error first, below) | the desktop, no fault |
| GEMDRIVE's code at $F4000 | intact (4,149 non-zero bytes before and after) | intact |

The bus error comes from the desktop itself. Two frames after Pexec returns, the AES asks for 35,092 bytes (the
routine at $FEEB2C in your TOS 1.00 dump). With no free memory it gets 0, and it starts clearing 35,092 bytes from
address 0 without checking (the loop at $FECF46). The ST does not allow writes to address 0, hence the bus error.

What followed the bus error, over all TOS 1.00 desktop launches watched (19):

- **18:** TOS's bomb handler ended in a restart. The DevOps start-up text appeared, then the desktop, and the next
  launch behaved exactly like the first.
- **1:** the GEMDOS call the bomb handler makes ended in two address errors at its return instruction ($FC4D96),
  then a bus error writing $1FFC0A4A, and the 68000 halted. In Hatari that looks like a frozen screen.

- **Third outcome (2026-12-01, Hatari only, same program):** on tree 52413e6 the `dlaunch100` case ran 5 times: 4 PASS,
  1 FAIL. The failing run logged the two bus errors writing $0 at PC $FECF48, then an address error reading $61024E75
  at PC $FC583A (in ROM), and GEM started again after both launches (logs in `/data/tmp/t7g-main/dlaunch100/`). The
  case now accepts it: one address error, reading, in ROM, after the bus errors, with a restart after each launch.
  The count is 1 of 5 runs (2 launches in that run), kept apart from the 19 launches above; the other 4 runs' outcome
  split (restart or halt) was not recorded here.

Which of the outcomes happens was not explained.

Screens, TOS 1.00 (all under `/data/retro/build/sidecart-emu/task7/evidence/step1/plain-100-a/`):

- `pre-launch-1.png`: the D: window, pointer on RAN7.TOS.
- `burst-1-02.png`: the busy icon on RAN7.
- `burst-1-03.png`: a garbled screen.
- `burst-1-04.png`: "Starting DevOps Microfirmware...".
- `after-launch-1.png`: the desktop again.

The two bombs themselves were never caught on a shot, with shots 0.2 s apart. The TOS 1.04 screens are under
`.../step1/plain-104-a/`.

### Step 2: the cartridge stops answering once the desktop is up

The emulated cartridge got a new option for this (lead ruling 43). `--cart-mute 31 --cart-mute-count 1000` leaves
command 31 and the 999 frames after it unanswered. With `atari/remote_desk.inf` the desktop is up after 30 commands on
both TOS versions, and no command came during a 4 s check at the idle desktop. So command 31 is the first one after the
desktop: GEMDRIVE's LOCK when CARD is double-clicked to open D:. Every run ended long before the 1000 frames were used,
so the cartridge stayed silent to the end. Times below count from the double-click.

Runs: TOS 1.00 for 120, 540 and 240 s; TOS 1.04 for 240 and 540 s. A sixth run (TOS 1.00) restarted on its own before
the double-click, so its mute hit the restart instead; it is described under "Other finding" below.

What the ST does with a command that gets no answer, on both TOS versions:

- It sends the same command again every **2.58 s**: 154 to 156 frames at 60 Hz in the emulator.
- After **6 tries (15.5 s)** it gives up and goes on to the next command, as if the first had worked. All 124 commands
  in the runs got exactly 6 tries.
- So a GEMDOS call on D: takes 46.5 s: GEMDRIVE's LOCK, its UNLOCK and the call's own command, 15.5 s each. A call
  GEMDRIVE hands on to TOS still takes 31 s, for the LOCK and UNLOCK.
- The mouse pointer keeps moving (checked about 9 s in, every run). Nothing appears on screen: no bomb, no alert.

After that the two TOS versions part ways:

| | TOS 1.00 (2 runs past 200 s, the same both times) | TOS 1.04 (540 s run) |
|---|---|---|
| Calls the desktop made | Dsetpath, Fsetdta, Fsfirst, then two calls GEMDRIVE handed to TOS | Fsfirst, Dsetpath, Fsetdta, Fsfirst, then two calls handed to TOS |
| Screen | busy pointer from 48 s | busy pointer from 1 s, an arrow at 109 s, busy again at 156 s |
| At 202 s | **bus error** writing $FC074C at PC $FC7AAE, inside TOS's Fsnext; a garbled screen, then a white one | no fault |
| Then | the ST restarts and sits at "Starting DevOps Microfirmware..." from 219 s to the end | at 311 s the D: window opens: "0 bytes used in 1 items.", one file icon with no name. A Dsetpath then follows every 46.5 s to the end |

After the TOS 1.00 restart, the cartridge's start-up code got no answer to its HELLO (4 tries, 0.35 s apart), nor to
the two commands after it (6 tries each), and went on anyway. TOS's own start-up then crawled at 31 s per GEMDOS call.
The same sequence came in both runs, call for call.

Why TOS 1.00 crashes. This is measured from the RAM dump taken at the bus error, and from your ROM:

- GEMDRIVE's Fsfirst got no answer, and the desktop's DTA was left all zeros. The cartridge memory GEMDRIVE copies a
  DTA from held zeros too.
- GEMDRIVE recognises its own DTAs by the drive number in DTA bytes 12 to 15. Those were 0, not 3 (D:), so GEMDRIVE
  handed the desktop's next Fsnext to TOS.
- TOS 1.00's Fsnext takes its directory pointer from DTA bytes 17 to 20, which were 0. It then reads the long at
  address 20, which is the divide-by-zero vector, $FC0724. That is a ROM address, and Fsnext uses it as a file block.
  Clearing a word inside it writes to ROM at $FC074C, hence the bus error.
- The stack frames in the dump show the path: Fsnext ($FC6B3E) with a directory pointer of 0 and the DTA at $15328,
  then its directory search ($FC6386), then the routine that clears the word ($FC7A74).

TOS 1.04 got the same zeroed DTA and passed the same kind of call to TOS, without a fault. Why TOS 1.04 survives it
was not traced.

Screens (all under `/data/retro/build/sidecart-emu/task7/evidence/step2/`):

- TOS 1.00, `m2-100-d/`:
  - `obs-040.png`: the busy pointer.
  - `obs-169.png`: the garbled screen at 202 s.
  - `obs-170.png`: white.
  - `obs-171.png`: the cartridge's old setup screen, from the emulated cartridge's memory.
  - `obs-183.png`: "Starting DevOps Microfirmware..." from 219 s.
- TOS 1.04, `m2-104-b/`:
  - `obs-093.png`: the arrow at 109 s.
  - `obs-266.png`: the D: window at 311 s.
  - `obs-385.png`: the window with its one unnamed item at 451 s.

An earlier run lost one frame only (`--cart-mute 48`). There the ST sent again after 2.58 s, the second try was
answered, and the launch went on as in step 1.

**Other finding: the extra start, caught once.** In the sixth run, TOS 1.00 restarted while the pointer was being
moved to CARD, 4 s after the desktop had settled. This was before any frame was muted. It is the "one more start"
listed under Gaps, and this time the fault was recorded: an illegal instruction at address $20. The AES (at $FE4474)
called a function through a table entry at $8ACE that held 0. Address 0 reads the ROM's first word, a branch to $20,
and $20 holds an exception vector, not an instruction. Why the entry was 0 was not traced. Evidence:
`.../step2/m2-100-c/`.

### The runner: `run`, then `load` (lead ruling 26)

The program is the runner's NOP0.TOS (Pterm0).

| | TOS 1.00 | TOS 1.04 |
|---|---|---|
| `run` | GEMDRIVE's Pexec(5) gives $A106; mode 6 gets -32; exit code **-32** | exit code 0 |
| Free memory at the load's Pexec(5) | **0**: the run's block $A106 (974,586 bytes) is still allocated | 972,722, the same as before the run |
| `load` | Pexec(5) returns **-39**; address error writing **$FFFFFFE1** (-39 + 8) at PC $F4D4E; never answered; the 68000 halts | 200, basepage $AA52 (the run's, reused) |

The fault is in GEMDRIVE's loader. The instruction after its `trap #1` copies Pexec's result into a4 with no check,
and `move.l d7,8(a4)` then stores at -39 + 8. The freeze afterwards has a second cause. The process TOS then
terminates had its saved GEMDOS context on the supervisor stack, at $4CE8. The address error's own frame now sits
there, at $4D1C. The return path loads a stack pointer from it and faults again while stacking that fault. The
overlap is measured. That this is what halts the 68000 is inferred.

## The firmware review's predictions (section 4.6)

1. **Held.** The loader opens the file, reads the 28-byte header and gets a basepage from Pexec(5). The TPA was the
   whole free block. Only one free block existed, so "largest" could not be told apart from "all".
2. **Not tested.** The missing size check needs a program bigger than the free memory. RAN7 is 42 bytes.
3. **Held.** Mode 6 goes to TOS. TOS 1.00 returns -32 from its mode check at $FC7ED8, and the program never starts:
   RAN7's exit code 7 never comes back.
4. **Held, and measured.** The basepage is never freed, and the desktop process owns all free memory: 955,454 of
   955,454 bytes.
5. **Held, both halves, in different places.**
   - From the desktop, "running out of memory may already trip the desktop" is what happens. The bus error comes
     right after the first launch. GEM's restart frees everything, so the second launch starts clean and fails the
     same way.
   - From the runner, the first branch is exact: Pexec(5) fails, its error code is used as the basepage, and an
     address error follows. The "3 bombs" were not looked for on screen; the machine halted right after.
6. **Not tested.** This is whether a launch from A: goes through GEMDRIVE once D: is current. Every D: launch on TOS
   1.00 is followed by a GEM restart or a freeze, so D: being current afterwards was not established.

### What step 2 says about the review's other sections

- **2.1, the wait loop: held.** The review predicted 2.4 to 2.75 s per try and 6 tries for GEMDRIVE, and 0.34 to
  0.39 s and 4 tries for the start-up code. Measured: 2.58 s and 6 tries for all 124 GEMDRIVE commands, and 0.35 s and
  4 tries for HELLO after each restart (3 restarts). The source comment's "about 800 ms" does not match.
- **2.1, "a stall that long implies a Pi restart": not tested.** The emulated Pi never restarts.
- **1.2, HELLO, SAVE_VECTORS and VERIFY_MEMTOP are ignored on timeout: held.** After the restart, the start-up code
  went past all three with no answer.
- **2.4, the LOCK and UNLOCK are ignored: held.** Every call went on after both were lost. The case of a late LOCK and
  a lost UNLOCK was not made.
- **2.4, Dsetpath (stale status) and Fsetdta (harmless): consistent.** The desktop went on to its next call each
  time. The status values it got were not read.
- **2.4, Fsfirst and Fsnext use the stale "found" flag and DTA: held, with a result the review did not predict.** No
  DTA_RELEASE was sent, which by the protocol reference means GEMDRIVE took the stale "found" (0) as a hit and copied
  the stale DTA (zeros). On TOS 1.04 that is the unnamed item. On TOS 1.00 the zero drive number sends the next Fsnext
  to TOS, and TOS crashes on the zero DTA.

## Gaps / not covered

- Nothing was run on the real ST or the real cartridge. The Pi side is our emulation; the ST side, TOS and the AES
  are the real code. The step that decides the outcome is TOS 1.00 refusing mode 6, which is in the ROM, not the
  emulation. The real ST matching -32 for `run` (2026-11-23) is the only hardware cross-check.
- Restart versus freeze after a TOS 1.00 desktop launch varied (18 to 1), and the reason was not traced.
- The runner's freeze was the same in every run. Its mechanism is partly inferred.
- The bombs were not captured on screen. That they are two comes from the bus error vector having run, which is
  how TOS counts bombs.
- Step 2 models a Pi that never answers again. A Pi that restarts (its watchdog is 8 s by the review) and then
  answers was not modelled. A Pi that answers late, or loses only some frames, was not run beyond the one lost frame.
- Step 2's TOS 1.00 crash was seen in 2 of 2 runs past 200 s; TOS 1.04 was watched past 300 s once. Only the D:
  window case was run, not a launch or a file copy.
- In step 2 the bombs were again not caught on screen (shots 1 s apart).
- The setup screen shown after the TOS 1.00 restart is the emulated cartridge's memory. A real Pi that stopped
  answering may show something else there.
- The extra start was caught once, with its fault. Why the AES's table entry was 0 is not known, and whether it can
  happen with a real mouse was not tested.
- One program per path was run: RAN7.TOS (42 bytes) from the desktop, NOP0.TOS (36 bytes) through the runner. That
  other programs fail the same way is inferred from where TOS 1.00 refuses mode 6, not measured.
- Prediction 2 (no size check) and prediction 6 (A: launches after D:) were not tested.
- Launching from an A: window on the desktop was not run. The A: problem above is from the AUTO folder case (lead
  ruling 15) and is inferred to apply to the desktop too.
- Two unexplained things seen only with the emulator's keyboard mouse, neither part of the launch failure:
  - Keys sent soon after a desktop appeared were followed three times by one more start, with no fault logged:
    twice about 4 s after GEM's restart, once right after the first desktop. Six tries to make it happen again did
    not. Step 2 caught it a fourth time, with its fault (see "Other finding").
  - Keys sent during the restart once brought the desktop back without its CARD icon.

  The regression test waits for the cartridge traffic to stop first.
- On TOS 1.04, 2 of 9 floppy boots to the desktop took a bus error right after G (reading $FFFF8610 at PC $FC9558,
  while Hatari logged floppy DMA writes outside RAM), and TOS then started again normally. It happened before any
  launch and did not change the launches. The cause was not traced, and it may involve the emulation.
- Only 1 MB, the colour monitor and TOS 1.00 and 1.04 were run. Other TOS versions and memory sizes were not.
- TOS addresses (Pexec exit, memory lists, the AES's Malloc) come from disassembling your ROM dumps, not from a
  symbol table.
