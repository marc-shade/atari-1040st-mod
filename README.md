# Atari 1040ST

A Claude Code mod that puts the controls a Linux host has over an Atari 1040ST music workstation in one place:
the SidecarTridge Multi-device cartridge and its apps, the microSD card, the DevOps runner (programs on the ST and
its drive A:), a USB floppy drive on the host, floppy image files, a STUDIO boot menu and a music software library.
It also runs an emulated ST (Hatari on the host) live in its pane, driven with the same verbs as the real one,
shows two bench cameras live, and builds, installs and runs VS Studio, a controller for the Roland VS-1680, with a
VS-1680 emulator beside it.

It was built on one rig: an Atari 1040ST (TOS 1.00 ROM, 1 MB, colour monitor, one double-density drive), a Roland
D-20, a Roland Juno-60 behind a MIDI adapter, a Roland VS-1680 multitrack recorder, and a SidecarTridge Multi-device on the LAN. The Rig view and some
help texts describe that rig.

It adds three things:

- a pane, **Atari 1040ST**, with eight views: Studio, Floppies, Card, Library, Rig, Emulator, Cameras, VS-1680
- a slash command, `/atari`
- a tool for the model, `atari` (`mcp__atari-1040st__atari`), with the same verbs as actions

## Install

At the prompt of a terminal session:

```
/plugin install atari-1040st --marketplace marc-shade/atari-1040st-mod
```

Answer `y` to add the marketplace, then pick a scope. From a shell:

```
claude plugin install atari-1040st --marketplace marc-shade/atari-1040st-mod
```

In the desktop app, where `/plugin` does not run: click + next to the prompt box, then Plugins, Add marketplace
with `marc-shade/atari-1040st-mod`, then Add plugin.

## What it needs

- Linux with `/usr/bin/python3`. The workers use the standard library only (run here on Python 3.15), except
  `cams.py`, which needs Pillow.
- `mtools` for the `img` verbs, `lsblk` for the USB drive, `7z` for library intake.
- A SidecarTridge Multi-device on the LAN. Run against Booster v2.4.2, the DevOps toolkit v1.1.0 and the File and
  Download manager v2.1.1.
- For `usb`: a USB floppy drive, and root for its block device. The mod tries the device directly, then
  `sudo -n`, then `ssh localhost sudo -n`.
- For `st image` and `st write`: STIMAGE.TOS and STWRITE.TOS in `tools/` of the data folder. No binaries are
  shipped; build them with `bash atari/build.sh ~/atari-st/tools stimage stwrite` (Fedora: `gcc-m68k-linux-gnu`,
  `binutils-m68k-linux-gnu`). Without program names the script builds only `stwrite` and `runargs`.
- For `st image` and `st write` on an ST still running a ROM TOS such as 1.00: the RAM build of EmuTOS on the card
  as `/TOOLS/EMUTOS.PRG` (used here: `emu256us.prg` from EmuTOS 1.4, not shipped). Both verbs start it first,
  because programs the DevOps runner starts under that ROM crashed here.
- For `cam`: V4L2 cameras, `ffmpeg`, and Pillow for `/usr/bin/python3`.
- For `vs`: VS Studio's git repository (not shipped; `ATARI_VSTUDIO_GIT`, default `~/Projects/vs-studio`). `vs build`
  needs `git` and what its builder needs (here the m68k cross toolchain and `mtools`); `vs stage` needs `mcopy`;
  `vs emulator` needs Hatari, a desktop session and the user's systemd.
- For `gem`, `vs link` and `vs ctl`: VS Studio's control branch checked out (`ATARI_VSCONTROL`, default
  `~/Projects/vs-studio-control`; its `sidecart/` clients are run as they are), Pillow for `/usr/bin/python3`, and on
  the real ST its SidecarTridge control firmware and a relay started by the operator (`/atari vs guide`).
- For `studio build`: STUDIO.PRG in `tools/` (`bash atari/build.sh ~/atari-st/tools studio`) and your own boot
  disk recipe at `build/mkstudio.sh` in the data folder. It is called with the image path to write.
- For `lib`: your own software library folder. No software is shipped. Its `titles.tsv` has the columns category, dir, title,
  program, licence, rig, screen, note, vs, vs_basis. `vs` says whether a sequencer follows a Roland VS-1680's MIDI clock:
  `spp` (clock and song position), `clock` (clock only; it starts from the top after a locate), `no`, or empty (not known).
  `vs_basis` says how that is known: `hatari` or `docs`. A file with only the first eight columns still loads, with both empty.
  `/atari lib titles vs` lists the titles that follow the VS-1680; `spp` and `clock` pick the kind. These three words match the
  `vs` column only, never title names. A follower needs a `program` value in titles.tsv to appear on the Studio line, which
  matches menu entries by that program's D: path.
- The Rig view shows a Roland VS-1680 card (wiring, the settings to make on the VS, the library titles that follow it) and the
  Studio view has one line naming the STUDIO menu entries that follow it. Both say what they rest on; neither claims the real
  VS-1680 was tested.

## Settings

Each value is the option set in the plugin's config menu when there is one, else the line in the per-machine
settings file, else the default. `/atari status` prints what was chosen and from where.

| Option | Settings file line | Default | What it is |
| --- | --- | --- | --- |
| `host` | `SIDECART_HOST` | `sidecart.local` | the cartridge's name or IP address |
| `home` | `ATARI_HOME` | `~/atari-st` | the data folder on this host |
| `library` | `ATARI_LIBRARY` | `software/` in the data folder | the software library |
| `workers` | `ATARI_WORKERS` | `scripts/` of the installed mod | the Python workers |
| | `ATARI_VSTUDIO_GIT` | `~/Projects/vs-studio` | VS Studio's git repository; `vs build` exports a ref of it |
| | `ATARI_VSTUDIO_REF` | `main` | the ref `vs build` takes when `--ref` is not given |
| | `ATARI_VSTUDIO` | not set | a folder to build in place instead (the old behaviour; `~/atari-st/vs1680` is used when nothing was built yet) |
| | `ATARI_VSCONTROL` | `~/Projects/vs-studio-control` | the checkout whose `sidecart/control.py` and `gem_control.py` `vs ctl` and `gem` run |
| | `ATARI_VS_LINK` | not set | the relay folder `vs ctl` and `gem` use; else the one live relay of `~/vs-studio-link`, `~/vs-wifi-link` and a `vs emulator start --control` |

The settings file is `~/.config/atari-1040st/settings.env`, one `KEY=VALUE` per line:

```
SIDECART_HOST=192.0.2.10
ATARI_HOME=/srv/atari
```

The workers read the same names from the environment, so the file also serves a shell:
`set -a; . ~/.config/atari-1040st/settings.env; set +a`.

The data folder holds `floppies/` (image files), `from-card/` (other files fetched from the card),
`card-backups/` (every file `card remove` deletes is copied here first), `tools/` (the built ST programs) and
`build/` (`build/studio/STUDIO.INF` is the menu's master list).

## The command

`/atari` alone opens the pane and prints a summary. Otherwise `/atari GROUP VERB ...`:

Claude Code seats a pane nobody asked for only on a terminal at least 144 columns wide, so on a narrower one the
pane the mod opens at session start waits unseen. `/atari`, `/atari view PAGE` and `/atari emu start` typed by
you seat it at any width; when the tool does the same on a narrow terminal, its reply says the pane is not on
screen and why.

| Group | What it reaches | Verbs |
| --- | --- | --- |
| `cart` | the cartridge and Booster, its app manager | status, launch, back, apps, catalog, install, update, delete, info, wifi, set, reboot |
| `card` | the folder that is D: on the ST (DevOps or the File Manager) | status, ls, tree, get, put, mkdir, mv, remove, rm, rmdir, sync |
| `fm` | the whole card through the File Manager | status, ls, tree, get, put, mkdir, rm, ren, attr, copy, move, imgls, imgget, imgput, imgrm, imgren, mkst, convert, stx, unzip, fetch, db, dbget |
| `st` | the Atari through the DevOps runner | status, run, log, cd, res, meminfo, adv, adv-meminfo, reset, jump, ramload, image, write |
| `probe` | STPROBE: what the ST reports about itself, kept on this host | run, list, show, diff, import, pull |
| `rc` | screenshots, keyboard and mouse through REMOTE.ACC | status, shot, key, tap, type, move, click, dclick, drag, batch |
| `emu` (alias `emulator`) | an emulated ST: Hatari on this host, with an emulated cartridge when started with `--cart devops` | status, start, stop, shot, key, tap, type, move, click, dclick, drag, insert, eject, reset, display, cells |
| `usb` | the USB floppy drive on this host | probe, image, watch, verify, write |
| `img` | image files on this host | shelf, info, ls, new, add, extract, rm, mkdir, msa2st, st2msa, compare |
| `menu` | the STUDIO menu list | show, add, set, rm, wait, push, pull |
| `studio` | the boot disk and studio mode | build, start |
| `lib` | the music software library | status, titles, programs, verify |
| `midi` | raw MIDI ports of this host | ports |

Top level: `status`, `stop` (the running job, and the emulator), `view NAME`, `rig`, `help [GROUP]`, `target emu|st`
(which cartridge `cart`, `card`, `st` and `rc` reach: see [The emulated cartridge](#the-emulated-cartridge)).

These refuse without `--yes` (the tool: `confirm: true`), and the pane has no button for them: deleting on the
card or inside an image without a backup, writing a floppy (`st write`, and `st run` of STWRITE), writing the ST's
RAM or jumping into it, replacing or removing a cartridge app, changing a cartridge setting, resetting the ST
(`st reset`, and `probe run --rom`, whose STPROBE restarts the ST) or rebooting the cartridge. `st run` of any other
program is not gated: the mod cannot tell what a program it did not build does (a renamed copy of STWRITE gets
past the name check). The gates are the same under `/atari target emu`: a verb that needs `--yes` on the real
cartridge needs it on the emulated one. The workers in `scripts/` refuse the same actions without `--yes` of their own when run by
hand: deleting on the card or in an image, `cart update`, `delete`, `set` and `reboot`, `st reset`, and starting
STWRITE (`--yes` before the path).

A default `probe run` copies the previous run's report and screenshot from the card to `probes/card-previous/` on
this host before removing them, and removes nothing when a copy fails.

Not gated:

- `card remove`, which copies every file to this host before it deletes it on the card
- `cart launch` and `cart back`, which switch the cartridge's app and restart the ST as part of the switch
- writes that can replace a file of the same name: uploads to the card (`card put`, `card sync`, `fm put`,
  `menu push`, `studio build`, `lib verify --fix`) and files written on this host

The cartridge runs one app at a time, so each group works only while its app runs: `cart` needs Booster, `st` needs
DevOps, `fm` needs the File Manager, `card` either of the two. `probe run` needs DevOps, `probe pull` either
manage app; `probe list`, `show`, `diff` and `import` read this host only. A verb called under the wrong app says which one it
needs. Booster can start any app and the File Manager can return to Booster; leaving DevOps or the Drives Emulator
takes a key on the ST (X on the app's setup screen).

`probe run` has two modes. By default it starts EmuTOS when the ST runs its ROM TOS, lets STPROBE write its report
(and a screenshot, if asked) to the card and return to DevOps. `probe run --rom` probes the ROM TOS that is running:
no EmuTOS, no file on the card, the report over the cartridge's debug stream alone, and STPROBE restarts the ST
when it is done, because on the 1040ST this was built for a program that returned to DevOps under TOS 1.00
crashed (Gaps has the cause and STPROBE's fix, which has not run on that ST yet). The worker then waits until the runner is idle and the ST answers again; on that 1040ST it did not
(see Gaps), and the run ends with exit code 6 and the report saved. Every `probe run` keeps a log
under `probes/logs` in the data folder: each call to the cartridge with its timing, every line the ST sent, and the
traceback if the worker failed. A run also records which interrupt DevOps's hook sits on (`vbl` or `etv_timer`), and
when it loses the ST it asks once through that hook, so the error says whether the ST still runs interrupts or
answers nothing at all. A report holds what TOS left of an earlier crash (`crash.*`), and after its end
line STPROBE marks each step of its way out, so a run that dies names the last step it reached.

## ST computer use

`REMOTE.ACC` is a desk accessory for taking screenshots and sending keyboard and mouse input to the ST.
The mod's `remote.py` worker exchanges files with the accessory through the cartridge in `D:\REMOTE\`.

With the cartridge's DevOps app or File Manager running, build and upload the install kit from the repository root.

```sh
bash atari/build.sh "${ATARI_HOME:-$HOME/atari-st}/tools" remote rccheck
python3 scripts/remote.py install
```

The worker creates `/REMOTE/` on the card and uploads `REMOTE.ACC`, `RCCHECK.TOS` and `DESKTOP.INF`
(from `atari/remote_desk.inf`). If you build into a different directory, pass `install --tools DIR`.
A later install replaces the three kit files, reuses their temporary names, and leaves everything else in `/REMOTE/` alone.

1. Format a double-sided 720 KB floppy on the ST.
2. Boot the cartridge's DevOps app in `[G]` GEMDRIVE-only mode with GEMDRIVE as D:.
3. Copy `REMOTE.ACC`, `DESKTOP.INF` and `RCCHECK.TOS` from `D:\REMOTE\` to the root of `A:\`.
4. Reboot with the floppy in drive A: so TOS loads the accessory.

**On DevOps v1.1.0 these steps do not give working ST computer use, on the real ST or under `/atari target emu`.**
REMOTE.ACC publishes `ACK.TXT` and `SCREEN.PI` by renaming a file on D:, and this firmware hands a rename of a D:
path to TOS when D: is not the current drive (seen in Hatari with the program started from A:; section 10 and
Gaps item 3 of [the protocol reference](docs/reference/md-devops-protocol.md)), so neither file reaches the card; a
follow-up will make REMOTE.ACC write them in place, as `RCCHECK.TOS` already does.

Start programs from A:, never from D:. On TOS 1.00 the DevOps v1.1.0 GEMDRIVE cannot start a program from D:. It
asks TOS for Pexec mode 6, which TOS 1.04 introduced, and TOS 1.00 answers -32. Measured in Hatari with the real
TOS 1.00 and the real DevOps ST code, for one 42-byte program launched from the desktop and one 36-byte program
started by the runner ([report](docs/reports/2026-11-29-devops-tos100-launch.md)): each launch from a D: window
(19 watched) never started the program and left all free memory taken, then the desktop took a bus error, after
which GEM started again (18 of 19), or the 68000 halted (1 of 19); one later run of 5 also took an address error in ROM before GEM started again. After a failed runner `run`, the next `load`
halted the ST (6 of 6). **After a failed `run`, switch the ST off and on before loading any program.** None of
this was run on the real ST, apart from the -32 a real 1040ST returned for `run`, and a launch from an A: window
was not run either. The transport check `RCCHECK.TOS` is therefore run from the floppy.

Use `/atari help rc` for the arguments. The `atari` tool exposes the same verbs as `rc_*` actions.

| `/atari rc` verb | What it does |
| --- | --- |
| `status` | Ask the accessory for its version, mouse position and resolution. |
| `shot [--out PNG]` | Take one screenshot and return the host PNG path for the agent's Read tool. |
| `key SCANCODE down\|up` | Press or release a key. The tool calls the direction field `edge`. |
| `tap SCANCODE [MODS]` | Press and release a key with optional `s` (Shift), `c` (Control), or `a` (Alternate), such as `sc`. Both key verbs accept one or two hex digits. |
| `type TEXT` | Type non-empty text. Run `status` once first to cache the ST keyboard layout. Quote the text to preserve spaces. |
| `move X Y` | Move the pointer to a screen coordinate. |
| `click X Y [--button left\|right]` | Click at a coordinate. The default is left. |
| `dclick X Y` | Double-click at a coordinate. |
| `drag X Y X2 Y2` | Drag from the first point to the second. |
| `batch CMD...` | Send one batch of raw protocol commands. Quote each command containing spaces, or pass each command as a separate string in the tool's `commands` array. |

Coordinates are non-negative integers. Each PNG pixel is a click coordinate at the ST's native resolution
(320 × 200, 640 × 200, or 640 × 400). The pane's **Remote** section keeps the latest ACK and the last
saved screenshot path. The accessory runs when GEM programs wait for events. Plain `.TOS` programs
and games block it. Each screenshot needs a separate request. Keyboard input uses a ROM-specific
path for the matching TOS 1.00 ROM and falls back to the BIOS keyboard buffer on other ROMs when available.
ST computer use has been exercised in Hatari only.

## Emulator

`/atari emu start [IMAGE]` boots Hatari headless on this host and the pane's **Emulator** view (hotkey 6) shows
its screen live. It needs no cartridge and runs beside any disk job; `--cart devops` gives it an emulated one (see
[The emulated cartridge](#the-emulated-cartridge)). One emulator runs at a time; it lives until
`/atari emu stop`, `/atari stop` or the end of the session. The `atari` tool has the same verbs as `emu_*` actions.

| `/atari emu` verb | What it does |
| --- | --- |
| `start [IMAGE\|usb] [--b IMAGE] [--tos 1.00\|1.04\|ROM] [--mono] [--mem 1\|2\|4] [--floppy] [--copy] [--fps N] [--cart devops [--cart-latency MS] [--cart-mute N]] [--vs1680 [--sync Clock\|MTC]]` | Boot it. IMAGE goes in A: (a bare name is looked for in `floppies/` in the data folder). Defaults: TOS 1.00, colour, 1 MB, 10 pictures a second. `start usb` reads the disk in the USB drive first (as `usb image`), then boots with that file in A: as a working copy; a read with unread sectors starts nothing. `--cart devops` adds the emulated cartridge (the tool: `cart: "devops"`, `latency`, `mute`). `--vs1680` wires the ST's MIDI ports to the VS-1680 model of VS Studio's source folder, run with no window (`emu/run/vs1680/` in the data folder holds its state; the VS view follows it; the tool: `vs1680: true`, `sync`). |
| `stop` | End Hatari and the worker holding it. |
| `status` | What runs: TOS, monitor, memory, boot, disks, the accessory, pictures a second. |
| `shot [--out PNG]` | A PNG of the screen at its own resolution; its pixels are click coordinates. |
| `key`, `tap`, `type`, `move`, `click`, `dclick`, `drag` | As the `rc` verbs above. |
| `insert IMAGE [--drive a\|b] [--copy]`, `eject [--drive a\|b]` | Change a disk while it runs. |
| `insert usb [--drive a\|b]` | Read the disk in the USB drive into `floppies/usb-<time>.st`, then insert that file as a working copy and show the Emulator view. A read with unread sectors inserts nothing; the log names the file. A file really named `usb` is `./usb`. |
| `eject [--drive a\|b] --to-usb --yes` | Eject the drive's working copy, then write that file to the disk in the USB drive (`usb write`: every track read back; the whole disk is replaced). A write-protected or empty drive is refused and nothing is ejected. Plain `eject` and `stop` never touch the real disk. |
| `reset [--cold]` | Warm reset, or cold (memory cleared). |
| `display auto\|pixels\|cells` | How the view draws the screen. |
| `cells quad\|braille\|half` | The glyphs of the cell picture. |

Two boot arrangements:

- The default boots from C:, a folder holding REMOTE.ACC, so the mouse verbs work. C: and D: are the folders
  `emu/run/hd/C` and `emu/run/hd/D` in the data folder, and they keep what the ST saves there from one start to
  the next (only REMOTE.ACC, DESKTOP.INF and the mailbox `D:\REMOTE\` are written again). The disk in A: is read
  but its `AUTO` folder does not run, and on TOS 1.00 a `DESKTOP.INF` on that disk is read instead of C:'s.
  It needs REMOTE.ACC built: `bash atari/build.sh "${ATARI_HOME:-$HOME/atari-st}/tools" remote`.
- `--floppy` boots from A: like a real ST: `AUTO` programs and boot sectors run. No accessory, so the mouse verbs
  are refused; keys and text still work. It needs an image in A:.

Images are mounted write-protected; `--copy` mounts working copies the ST may write, and the originals stay as
they were. A working copy is `emu/run/a-copy.st` (or `b-copy.st`, `.msa` for an MSA image) in the data folder, and
it is kept: what the ST saved stays there after the emulator stops. To go on with it, start or insert that file
with `--copy`; it is used as it is. A `--copy` of another image into the same drive keeps the earlier working copy
under a new name, `a-copy-<UTC time>.st`, and the reply says which. Nothing copies a working copy back to its
original image; kept copies stay until you remove them. TOS ROM images are looked for in `roms/` in the data folder.

The Emulator view's status block has a line with the USB drive's last media report ("not probed yet" until one arrives) and a **Disk from USB** button (hotkey y) that does `emu insert usb` for A:. Reading the disk takes minutes; the Floppies view follows it.

Pictures: **pixels** (an Image) draw in kitty and Ghostty. **Cells** (a Raster of block or braille characters,
two colours a cell) draw in any terminal, in one of three styles: `quad` (the default) draws 2 x 2 solid blocks a
cell; `braille` has the finest detail, 2 x 4 dots a cell, but most terminal fonts draw each dot as a small round dot,
so solid areas look dotted; `half` (upper and lower half) is the coarsest. `auto` picks pixels when the environment names kitty or
Ghostty, and cells under tmux and in iTerm2, whose Image shows a picture file as its text. When a pixel picture is
refused because the terminal draws its text instead, `auto` falls back to cells until the mod reloads. The
desktop app, VS Code and the mobile app show the status block and the newest screenshot path, not the live picture.

Files: the run folder is `emu/run/` in the data folder (Hatari's log, C: and D:, the working copies), screenshots go to
`emu/shots/`, and the live pictures are files in `/dev/shm/atari-emu-<uid>/`, removed when the emulator ends.

### The emulated cartridge

`/atari emu start --cart devops` starts the emulator with an emulated SidecarTridge running DevOps v1.1.0: its
setup screen, GEMDRIVE (drive D:) and the runner, answered on this host by `scripts/emu.py serve` (the cartridge
side is `scripts/cartemu.py`). It has its own card, the folder `emu/card/` in the data folder, which is D: on the
emulated ST, and its own HTTP interface on `127.0.0.1` at a port serve picks; the workers reach it there as they
reach the real cartridge on the LAN.

- It boots from A: like a real ST (a blank disk when no IMAGE is given) and runs with 1 MB only; the mod refuses
  `--mem 2` or `4` with it, and never passes the C: boot.
- `--cart-latency MS` (0 to 10000) makes the cartridge answer each command that much later; `--cart-mute N`
  leaves the Nth command (counted from 1) unanswered, so the ST's timeout path runs. Both need `--cart devops`.
- It keeps its state across `/atari emu reset`, `--cold` included: the cartridge side runs on in serve, and what it
  wrote into its window is loaded again with a cold reset, as for a cartridge powered from its own USB port. Only
  `/atari emu stop` (then a new start) gives a fresh one. The reference does not say how the real cartridge is
  powered, so a cold reset here does not model a cartridge that loses power with the ST.
- The Emulator view shows a cartridge line (app, build, the mode the setup screen left it in, the card folder,
  the HTTP address, latency and mute) and the list of what is not emulated. `/atari emu status` says the same.

It needs the cartridge's ST-side image at `cart/devops.rom` in the data folder. The image is not part of this
repository. Install it once from a file holding the DevOps v1.1.0 cartridge image, either the raw image or a C
header that holds it as a table of 16-bit words:

```sh
python3 scripts/cartemu.py rom --from FILE
```

It accepts only a known build (the sha256 table `KNOWN_ROMS` in `scripts/cartemu.py`), writes
`$ATARI_HOME/cart/devops.rom` (`--out FILE` for another place) and writes nothing for any other image. Without
the file, `emu start --cart devops` fails with serve's words, which name this command.

Which machine a verb reaches is the **target**:

- `/atari target st` (the default): every group reaches the real devices. `cart`, `card`, `st` and `rc` go to the
  cartridge at the configured address (Settings).
- `/atari target emu`: `cart`, `card`, `st` and `rc` go to the emulated cartridge, both as the workers' `--host`
  and as their `SIDECART_HOST`, and so do the pane's buttons of those groups. It is refused unless an emulator
  started with `--cart devops` is running.
- Under either target, `fm`, `usb`, `img`, `menu`, `studio`, `lib` and `probe` reach the real devices: the File
  Manager, the USB drive, the card through `menu push` and `studio build`, `probe run` on the real ST, and
  `studio start`, which is Booster on the real cartridge. So does the pane's **Studio mode** button.
- While the target is emu, the pane's first line says so and names the emulated cartridge's address, and
  `/atari status` names the target.
- The target goes back to st when the emulator ends, however it ends (`emu stop`, `/atari stop`, a crash, its
  own quit), after a reload of the mod (before its first command runs) and at every session start. The reply of
  `emu stop` says so, and so does the log.
- An end nobody asked for (a crash, serve's own end, a reload of the mod while the target was emu) is not silent:
  the first `cart`, `card`, `st` or `rc` command after it, typed, called through the tool or pressed in the pane,
  is refused once and sends nothing. The refusal names the time the mod saw the end and its cause, and says the
  next call goes to the real cartridge. A line under the pane's first row says the same; it stays until the
  next `cart`, `card`, `st` or `rc` command after the refusal (any one, not only the refused one), `/atari target
  st` or an emulator start, and `/atari status` shows it too. `/atari target st` before the refusal also takes it
  away: nothing is refused after it. `emu stop`, `/atari stop` and the end of the session refuse nothing. Drawing
  the pane never spends the refusal.
- When the target moves, either way, what the pane and `/atari status` showed of a cartridge (which app runs,
  the DevOps status, the card listing, Booster's device page, the accessory's last answer) is cleared. What
  arrives after is labelled with its machine: the SidecarTridge box and the status line add `(emulated)` to the
  emulated cartridge's address, and the Card view's listing says which cartridge it came from. Buttons light up
  from their own machine's state: `cart`, `card` and `st` buttons from the target's, the others from the real
  cartridge's.
- A job keeps the cartridge it started on to its end: a `st run` started on the emulated cartridge never asks the
  real one for its runner.
- The `--yes` gates are the same under either target.

Not emulated:

- Booster, so `cart launch`, `back`, `apps`, `install` and the other Booster verbs reach the emulated cartridge,
  which serves no Booster page (how each one fails there has not been run);
- the File Manager and the Drives Emulator;
- the debug window and the terminal (Esc);
- the setup keys o (GEMDRIVE folder), d (drive letter), r (reloc) and t (memtop);
- `st log`, `st image` and `st write`. sidecart.py's debug tail looks up the whole address, `127.0.0.1:PORT`, as
  a host name for port 80, so it never connects. `st log` ends at once with "Name or service not known" (run
  against serve, 2026-11-30) and a hint that DevOps must run, which does not apply here. `st image` and `st write`
  stop the same way before they start the ST program, and `st run` goes on without the ST's debug lines (both read
  from sidecart.py, not run). sidecart.py is not changed for the emulator.

## Cameras

`/atari cam start` shows two bench cameras live in the pane's **Cameras** view (hotkey 7): one pointed at the
Atari's monitor, one at the Roland VS-1680. They are V4L2 cameras on this host (here two RealSense cameras, picked by
USB port). The feed lives until `/atari cam stop` or the end of the session; `/atari stop` leaves it alone. The
`atari` tool has the same verbs as `cam_*` actions.

| `/atari cam` verb | What it does |
| --- | --- |
| `status` | Each camera: there or not, live from which program, held by which. |
| `start [both\|atari\|roland] [--zoom]` | Start the live feed and switch the pane to the Cameras view. |
| `stop` | End the feed. The cameras are then free for other programs. |
| `show both\|atari\|roland` | Which camera the view shows. One camera gets the pane's whole height. |
| `zoom [on\|off]` | Cut each picture to its camera's subject (the monitor's screen, the recorder's display). |
| `shot [both\|atari\|roland] [--zoom] [--out FILE.jpg]` | A JPEG of what a camera sees now, for Read. It is the frame a running feed has, else one capture of about five seconds (the camera's exposure needs that long). Shots go to `cams/shots/` in the data folder; the newest 60 are kept. |
| `events [N]` | The screen watcher's last N kept events with their before and after JPEGs. |

Pictures are drawn like the Emulator view's: pixels in kitty and Ghostty, cells elsewhere (`/atari emu display`
sets it for both views). The desktop app, VS Code and the mobile app show the status lines and the buttons, not the
live pictures.

A V4L2 camera streams to one program at a time. For each camera the worker reads the first live frame it finds: its
own capture, the frame file a screen watcher keeps (`full.jpg` beside the folder its `snapshots` link names), the
frame file a terminal viewer keeps (`atari-cams-*/<USB port>.jpg` in the temp folder), and only then opens the
device with ffmpeg. A camera another program holds without sharing a frame is shown as busy with that program's
name and pid, and tried again every 3 seconds; the other camera stays live. While the mod's feed holds a camera,
no other program can open it: stop the feed first.

Settings, in the settings file or the environment:

| Line | Default | What it is |
| --- | --- | --- |
| `ATARI_CAMERA_DEVICE` | `/dev/v4l/by-path/pci-0000:00:14.0-usb-0:1.1:1.0-video-index0` | the camera on the Atari's monitor |
| `ROLAND_CAMERA_DEVICE` | the same with port `5.1` | the camera on the VS-1680 |
| `ATARI_CAMERA_ZOOM`, `ROLAND_CAMERA_ZOOM` | `0.236,0.31,0.792,0.995` and `0.47,0.22,0.735,0.665` | the zoom box as fractions of the frame: `x0,y0,x1,y1` |
| `ATARI_CAMERA_WATCHER` | `~/atari-st/camera` | the screen watcher's folder (its `snapshots` link) |
| `ATARI_CAMERA_STATE` | `~/.local/state/atari-camera` | where the watcher keeps its events |

The defaults are this rig's USB ports and camera positions. The watcher and the terminal viewer are separate
programs that are not part of this repository; the mod only reads the files they write.

## VS Studio and the VS-1680 emulator

VS Studio (`VSTUDIO.PRG`) is a program for the ST that controls a Roland VS-1680 over MIDI: transport by MMC, the
mixer by control changes and SysEx. Its sources, its builder and its virtual VS-1680 live in their own git repository
(`ATARI_VSTUDIO_GIT`, default `~/Projects/vs-studio`; GitHub marc-shade/vs-studio), not in this repository. `vs build`
exports a ref of it to `vstudio/src/` in the data folder and builds there, so no checkout anyone works in is written;
the mod reports that build, stages it, puts it on the card and runs it.
The pane's **VS-1680** view (hotkey 8) shows the build and, while the VS-1680 emulator runs, its recorder live.
The `atari` tool has the same verbs as `vs_*` actions.

| `/atari vs` verb | What it does |
| --- | --- |
| `status` | The build: the ref and commit it came from and whether that ref has moved on, program, disk image and control disk with size, time and sha256, the staged copy, the builder's tools, whether the VS-1680 emulator runs. |
| `build [--ref REF]` | Export REF (default `main`) and run its `build_studio.py` there as a job. A ref with `sidecart/` (the control branch, `feature/sidecart-control`) also gets `VSCTRL.ST`: `build_studio.py --sidecart-control C` with this mod's `GEMCTL.ACC` added. Each build goes to its own folder under `vstudio/builds/` and `vstudio/src` is switched to it in one rename once it is complete (the control disk included); a failed build, or a second build while one runs, leaves the previous one in place. It runs none of the repository's Hatari suites. |
| `stage` | Copy `VSTUDIO.ST` to `floppies/` in the data folder and unpack its files to `vstudio/release/` there, so `emu start VSTUDIO.ST`, `usb write` and the card verbs find this build. Refused when the program on the image is not the program beside it. |
| `install [--menu]` | Stage, then upload with every file read back: `/FLOPPIES/VSTUDIO.ST` for the Drives Emulator and the loose files to `/VSTUDIO` (D:\VSTUDIO on the ST). Needs a manage app on the cartridge. `--menu` also adds a "VS Studio" entry to the STUDIO menu when the list has none, and pushes the list. |
| `emulator start [--sync Clock\|MTC] [--tos 1.00\|1.04\|ROM] [--control]`, `emulator stop`, `emulator status` | The VS-1680 emulator: Hatari running VS Studio, wired by MIDI to a virtual VS-1680, as two windows on this host's desktop (the build's `virtual_vs.py`, started as the user unit `atari-vs-virtual-bench`). `--control` boots `VSCTRL.ST` with VS Studio's emulated SidecarTridge and its relay (`studio.link` in the session folder, its debug log beside it), so `gem` and `vs ctl` drive it as they drive the real ST; while that relay is live, `gem` and `vs ctl` refuse a command that names no `--link`, so nothing meant for the emulator reaches the real ST. The TOS image is found as `emu start` finds it (`roms/` in the data folder). `status` gives the virtual recorder's transport, its 16 tracks and its last MIDI packets. |
| `boot [--tos 1.00\|1.04\|ROM] [--sync Clock\|MTC]` | Stage, boot the mod's own emulated ST (the Emulator view) with `VSTUDIO.ST` in A: and its MIDI wired to the VS-1680 model (no window), double-click `VSTUDIO.PRG`, and wait for VS Studio's first MIDI bytes. C: gets the disk's own DESKTOP.INF too, so TOS 1.04 opens it as 1.00 does. The VS view follows the model live, with Stop the emulated ST (x), Recorder (r), Open VS Studio again (u) and the transport row below. |
| `open` | In the running emulated ST with the model: double-click `VSTUDIO.PRG` and wait for its MIDI; nothing is clicked when VS Studio already talks to the model. |
| `transport zero\|rew\|fwd\|play\|stop\|record\|out` | Press that button of VS Studio's transport row (record also answers its question with Yes) and wait until the model is in that button's mode (zero: Stopped at 0 s). In the VS view: z Zero, w Rew, j Fwd, p Play, t Stop, l Record, o Out. |
| `guide` | What the VS-1680 must be set to, how the program is started and controlled on the real ST, the SidecarTridge control firmware and its state, where its manual is. |
| `link` | The SidecarTridge link to the real ST: the clients' checkout, the relays live now, the cartridge's USB port (`cafe:4001` is the control port, `cafe:4002` the setup identity with none), the Wi-Fi settings (never the key), the relay's last logged event, and how the operator starts a relay. |
| `ctl ACTION ...` | Drive the running VS Studio through the link (VS Studio's `sidecart/control.py`): `info`, `page tracks\|arrange\|editor\|session\|takes\|audio\|joystick`, `desk tracks-1-8\|tracks-9-16\|inputs\|eq-aux\|effects\|routing`, `transport zero\|rewind\|forward\|play\|stop\|record\|punch-out`, `click X Y`, `drag X Y X2 Y2`, `hold`/`move`/`release X Y`, `key K` (a character, `enter`, `escape`, `f1`-`f10`, `shift-f1`-`f6`), `joy up\|down\|left\|right\|fire ...`, `confirm yes\|no PROMPT`, `screen [--out PNG]` (640 x 200, pixels are click coordinates). `--link DIR` picks the relay. An answer acknowledges the input; read `info` or a screen for its effect. |

### The GEM desktop through the SidecarTridge link

`/atari gem` drives the real ST's GEM desktop (or the `--control` emulator's) through VS Studio's
`sidecart/gem_control.py`, which speaks this mod's RC1 protocol to `GEMCTL.ACC` (`bash atari/build.sh OUT gemctl`:
REMOTE.ACC with its mailbox on `C:\REMOTE\`) on the ST's boot drive. The firmware is the Booster app "Drives + GEM
Remote" over Pico USB, or "Drives + GEM Wi-Fi"; the relay is started by the operator. Each verb takes `--link DIR`.

| `/atari gem` verb | What it does |
| --- | --- |
| `status` | GEMCTL.ACC's protocol, the TOS ROM it found, the pointer and the resolution. |
| `shot [--out PNG]` | The desktop as a native-resolution PNG (`stlink/shots/` in the data folder, the newest 60 kept); its pixels are click coordinates. |
| `crash` | The TOS 1.00 crash record (108 bytes, not cleared): exception, PC, SR, and the access address of a bus or address error. Read it before a launch and after a failure. |
| `move`, `click`, `dclick X Y`; `drag X Y X2 Y2` | The pointer. On the real ST with the 2026-12-08 firmware a double-click on the HARD DISK icon (34,120) opens C:. A pointer left on the menu bar drops that menu, and a `shot` while a menu is dropped parks GEMCTL.ACC in `wind_update` until the real mouse leaves the menu, so after a move onto the bar `shot` is refused until a click, double-click or press closes it, unless GEMCTL.ACC reports `shot=live` (its live capture, built since 2026-12-08, takes no AES lock). On TOS 1.00 moving off a menu leaves it open: close it with a click. Pick menu items with `move` then `click`, or in one `batch`. |
| `tap SCANCODE [MODS]`, `type "TEXT"` | Keys by scancode (with s, c, a), or text through the ST's own keyboard layout (quote it; a word starting with `--` is read as a flag). |
| `launch X Y` | Double-click VSTUDIO.PRG's icon and wait for VS Studio to answer. If its first answer is late (Studio ignores a request present at its own start), only read-only state queries are repeated, never the double-click. |
| `batch CMD...` | Raw RC1 commands in one batch, such as `"move 84 4" "down l" "wait 130" "up l"`. |

While the VS-1680 view is on screen and the emulator runs, the mod reads the virtual recorder's `state.json` from
its run folder (`~/.local/state/atari-vs1680/session.*`) once a second and redraws when it changed: transport and
time, level, pan and status of the 16 tracks, and the last five MIDI packets as the recorder logged them.

On the VS-1680: MMC Slave, Device ID 17, MIDI Thru = Out, SysEx Rx and Tx on, Mixer Control Type = C.C. Atari MIDI
OUT to VS IN, VS OUT to Atari IN. On the ST: medium resolution; in the Drives Emulator put `/FLOPPIES/VSTUDIO.ST`
in drive A: and open `A:\VSTUDIO.PRG`. That is how it was run on the real rig on 2026-12-06, where an Atari fader
moved the VS's channel 1 level. Opened from the card folder through DevOps GEMDRIVE on TOS 1.00 it returned to the
desktop.

## What is in this repository

- `hooks/`, `types/`: the mod. It is a front end; it runs the workers and draws what they report.
- `scripts/`: the workers, one JSON line per event, each usable by hand (`/usr/bin/python3 -I scripts/NAME.py`
  prints its usage): `card.py`, `booster.py`, `files.py`, `sidecart.py`, `studio.py`, `library.py`, `stdisk.py`,
  `floppylab.py`, `stprobe.py`, `remote.py`, `emu.py`, `cams.py`, `vstudio.py`.
- `atari/`: sources of the programs that run on the ST, `build.sh` (targets `stimage`, `stwrite`, `runargs`,
  `studio`, `postmort`, `boardprb`, `reserve`, `top4mb`, `stprobe`, `rccheck`, `remote`, `gdshim`, `keytest`) and the
  Hatari tests of STIMAGE, STWRITE and STPROBE. `probe.S` has no build target.
- `docs/superpowers/specs/2026-11-23-stprobe-design.md`: the STPROBE design and its report format.

The cartridge's interfaces (HTTP routes, command words, addresses) were read from the SidecarTridge project's
public documentation and sources. The code here is an independent implementation of them.

## Tests

`claude plugin test .` runs the mod tests against recorded worker output. `atari/test_hatari.sh`,
`atari/test_write_hatari.py` and `atari/test_stprobe_hatari.sh` run the ST programs under Hatari (STPROBE six
ways: EmuTOS at levels 1 and 2, TOS 1.04 autostarted, TOS 1.04 ending with its own reset, TOS 1.00 from an AUTO
folder, and TOS 1.00 started from a test cartridge the way the DevOps runner starts a program, where the caller's
stack must come back unchanged; each run also checks that the probe left no crash record).
`atari/test_sstack_hatari.sh` starts every other program from that test cartridge and checks the caller's stack the
same way. `atari/test_studio_hatari.py` drives the STUDIO menu with key presses (fallback from an empty
D:\STUDIO.INF, rereading the list, starting a program in its folder, putting the drive and folder back). What they
need, none of it shipped: Hatari, the m68k cross toolchain `atari/build.sh` uses, and the tools built with
`build.sh` into the folder the STIMAGE, STWRITE and STUDIO tests are given (those run on Hatari's own EmuTOS); the
STPROBE and stack tests build their own tools and also need ROM images of TOS 1.00 and TOS 1.04 in
`$ATARI_HOME/roms`. `cd scripts && python3
-m unittest discover -p 'test_*.py'` runs 603 tests, among them: the camera worker with no camera (frame sharing, shots, a whole
`serve` over a stand-in frame writer), the VS Studio worker with a made-up source folder and a stand-in systemd, report parsing, loss check, diff rules, screenshots, the store, the crash record, run
logs, and a whole probe run in both modes against a scripted cartridge.

## Gaps / not covered

- `gem`, `vs link` and `vs ctl` were run on 2026-12-08 against VS Studio's own Hatari bench (TOS 1.00, its emulated
  cartridge and relay; through the branch mod in headless Claude Code): gem status, shot, crash and launch, Studio
  info, page, transport play and stop (the virtual VS-1680 followed), screen. Not against the real ST: its control
  firmware was not running (the cartridge showed its setup identity, `cafe:4002`) and the Atari was being kept off.
  `vs emulator start --control` was run as the same command by hand, not from the mod (another bench held the unit).
  On 2026-12-08 `atari/test_stlink_hatari.py` drove stlink.py over all four transports against one Hatari ST behind
  VS Studio's bench dispatcher: USB through a relay and with `--tty`, Wi-Fi (TLS-PSK) through a relay and with
  `--wifi`, including launching Studio, page, transport and screens over both relays, a refused wrong key, and no key
  in any output. Its TLS endpoint is Python's, not the firmware's, and no physical radio or ST was involved.

- The Cameras and VS-1680 views have not been looked at in a real terminal: their drawing is covered by the mod
  tests only (which replay what the workers printed on the bench, 2026-12-06). The workers themselves were run by
  hand against the two cameras and the running VS-1680 emulator that day.
- `vs install` has uploaded nothing to a real card, and the STUDIO menu entry it can add has not started VS
  Studio on the ST. `vs emulator start` and `stop` have not been run for real from the mod (an emulator was already
  running; `start` reported that, `stop` was not sent). `vs build` ran on a copy of the source folder. `vs boot`'s
  pieces (serve with `--midi vs1680`, `vstudio.py open`) were run against Hatari on 2026-12-06: VS Studio read the
  model's levels and Play reached it; `vs transport` moved the model through all seven buttons (TOS 1.00), and with
  `--desk` TOS 1.04 opened VS Studio too (worker level, 2026-12-06). The transport reads the model, not a real
  VS-1680, and the pane's transport buttons were tested in the kit, not pressed in a real terminal.
- Reading a camera through the screen watcher's or the terminal viewer's frame file was seen in `cam status` and
  `cam shot`; in the live feed it is covered by `scripts/test_cams.py` with a stand-in writer, not by those
  programs. The camera defaults (USB ports, zoom boxes) are one bench's.
- VS Studio on the real VS-1680 (as VS Studio's README records it, 2026-12-06): Play and Stop, mixer changes in
  both directions, playback meters, and mouse and joystick control after a physical fader move; the recorder
  identified itself as a VS-1680, device 17, with a 25 ms round trip. A full record, punch-out, save and reopen
  session and a sustained hardware run were not done. The VS-1680 emulator is a model written from the manuals, not
  the recorder.
- Run on one machine against one cartridge. No other Linux host, cartridge firmware or app version has been tried.
- The default address `sidecart.local` was never used on the machine this was built on (it has no mDNS); every
  run there used an IP address.
- `st write` has passed under Hatari only, never on a real drive A:, and only without `--format`: Hatari cannot
  format a raw .ST image, so `--format` has not run anywhere (the test checks only that it fails cleanly there).
- STWRITE reads its image without Fseek and in chunks of at most 4,096 bytes, the reads DevOps GEMDRIVE v1.1.0
  serves correctly, and reads the whole image once before it writes the first track. Under Hatari it passes with
  the calls GEMDRIVE gets wrong refused (`atari/gdbugs_sys.S`); it has not run against the real GEMDRIVE.
- `usb write` and `usb verify` were proven on a kernel `scsi_debug` test disk only, never on a real floppy.
- MSA conversion was checked against its own output, not third-party archives.
- Booster install, update, delete and reboot have not been run against a device; launch and set have.
- The mod's tests use recorded worker output, not a cartridge, an ST or a floppy drive.
- The emulator view's tests replay lines captured from the real `emu.py` (run with the mod's own arguments); the
  test kit starts no process, so the mod and `emu.py` have not yet run together inside a live Claude Code session.
  No test shows a real terminal painting the picture.
- In Hatari, a drag that started on the empty desktop left REMOTE.ACC silent (3 of 3 tries; GEM's rubber-band
  selection is the likely cause, not proven), so the mouse verbs stop answering; `/atari emu reset` brought it
  back (1 of 1). A drag that starts on an icon works.
- The emulated cartridge and the target: the mod's tests replay lines captured from the real `emu.py serve --cart
  devops` and from `card.py` and `sidecart.py` against its interface, and check every worker's `--host` and
  `SIDECART_HOST`. The mod has not driven a live serve with a cartridge inside a Claude Code session.
- Under target emu the one job slot is shared: a job on the emulated cartridge holds off cartridge verbs of the
  real one (fm, menu push, studio build, lib verify) until it ends, and the other way round.
- `st ramload` under target emu goes 8 KiB a chunk, and each chunk after the first took 11 to 14 ms in the Hatari
  cases (workers100 and workers104, 2026-11-30), so a large load takes seconds: about 6 to 7 s for 4 MiB at that
  rate (a load that large was not run). The real cartridge's rate was not measured.
- The pane's SidecarTridge box, the Card view's listing and `/atari status`'s cartridge line show whichever
  cartridge answered last, labelled with its machine. Under target emu, an `fm` command (always the real
  cartridge) can put the real cartridge's state there; the label says so. A job started on one machine that
  goes on after the target moves writes its machine's state, labelled the same way.
- After the one refusal that follows an unasked end, the next `cart`, `card`, `st` or `rc` command goes to the real
  cartridge whatever it is, not only a repeat of the refused one. The time the refusal names is when the mod saw the
  end, which for a reload is the first command after it.
- `/atari stop` ends the emulator with the job, so a stopped job of the emulated cartridge frees its slot at once
  (no runner is left); waiting for the emulated runner after a stop is never exercised.
- Whether looking up `127.0.0.1:PORT` as a host name (sidecart.py's debug tail, above) sends a DNS query to the
  resolver is not known.
- Which terminal draws pixels is read from the environment (`KITTY_WINDOW_ID`, `TERM`, `TERM_PROGRAM`, `TMUX`).
  The fallback to cells keys on the words Claude Code gives when an Image draws its text, which are not a stable
  interface, and on the documented tmux code.
- No ST program binaries, no boot disk recipe, no TOS image and no software are included.
- Factory reset and firmware upgrade of the cartridge are not offered; Booster's own page has them.
- The cartridge's pages have no login. Keep it on a trusted LAN.
- The Juno-60's MIDI adapter is not identified, so the Rig view says only what is known about it.
- The VS-1680 card rests on Roland's Owner's Manual and Appendices (pages cited on the card); nothing was tried on the real
  VS-1680. How the D-20 and Juno-60 reach the ST's single MIDI IN now that the VS's OUT is wired to it is not recorded.
- Which titles follow the VS-1680 is only as good as the `vs` column. Until a title has a value, the pane says "not known", not
  "does not follow". Cubase Lite is outside titles.tsv; its value is one constant in the mod (`CUBASE_LITE_VS`), empty so far.
- STPROBE on the real 1040ST (TOS 1.00, DevOps v1.1.0, 2026-11-23): three runs under ROM TOS, started by hand
  with the EmuTOS step switched off, each delivered an intact report over the debug stream (the ROM checksum
  equals the ROM dump, the card read rate was measured). None of them returned to DevOps. With a report file, the
  operating system call after the card-file write crashed (10 bombs seen). With no file, the return to DevOps
  crashed (9 bombs seen).
- The cause of those crashes, found under Hatari with that ST's ROM dump and a test cartridge (`atari/supcart.S`):
  TOS 1.00 starts every program with its supervisor stack at $4DB8, the top of the stack TOS's own boot code runs
  on. A caller that starts a program from inside the boot, as a cartridge's init routine does, has its own frames
  just below, and the program's interrupts and system calls overwrite them (86 bytes changed in the test; TOS 1.04
  did the same at $378A, EmuTOS did not). STPROBE now moves its supervisor stack into its own memory as its first
  step, and the test passes. Not shown yet: that build on the real ST, and that the fix also ends the crash after
  a card-file write. The test cartridge is not the DevOps firmware. The first instructions of the program, up to
  its first system call, still run on the shared stack.
- Every program built from `atari/` now starts that way (`atari/test_sstack_hatari.sh` starts each one from the test
  cartridge under TOS 1.00 and checks the caller's stack). Those builds have run under Hatari only; the STIMAGE.TOS
  proven on the real ST is the older one, and `build.sh` rebuilds it only when named.
- `probe run --rom` ran once on the real ST (2026-11-23, from a fresh power-on): the report arrived intact and
  STPROBE reached its reset, but the ST did not answer the runner again within 180 s, while the cartridge kept
  reporting the runner as active. So this mode gets the report and still leaves the ST needing its power switch.
  What the ST's screen showed was not recorded. The same reset passes under Hatari on TOS 1.04, where no
  cartridge is modelled.
- The default `probe run` (EmuTOS first) failed on the real ST in every attempt that day: EmuTOS's load or start
  never returned. None of those attempts began on a freshly powered ST, so this is undecided. The same step
  worked for `st image` on 2026-10-24.
- After such a crash the runner can report idle and answer, yet the next program load hangs. `st reset` and the
  reset button often did not recover the ST; switching it off and on did.
- No screenshot under ROM TOS: it is a card file the ST writes.
- STPROBE has not run from the STUDIO menu on the real ST, so `probe pull`'s default path is untested.
- A probe describes the OS that is running: EmuTOS under the default `probe run`, RAM TOS 1.04 in studio mode,
  the ST's own TOS under `probe run --rom` or from a boot floppy with STPROBE in its AUTO folder.
- Every C program is built without assuming that an OS call keeps registers d2 and a2 (TOS does not promise it,
  and TOS 1.00 broke STPROBE that way under Hatari).

## License

MIT. See `LICENSE`.
