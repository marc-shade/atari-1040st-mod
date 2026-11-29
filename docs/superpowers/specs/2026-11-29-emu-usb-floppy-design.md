# The emulator uses the USB floppy drive (short design)

Marc, 2026-11-29: "hatari should be able to see and use the usb floppy drive". Design calls below are the
agent's unless marked as Marc's.

## Intent

A real 3.5" disk in this host's USB floppy drive can be put into the emulated ST, and what the emulated ST
wrote can be put back on a real disk. The emulator view says what the drive last reported.

## Approaches

1. **Read the disk into an image, mount a working copy, write back on request (chosen).** The existing
   `usb image` job reads track by track with retries; the emulator mounts a writable working copy; an explicit,
   confirmed verb writes the working copy back with every track read back.
2. Hand Hatari the block device. Rejected: the device needs root, Hatari reads a whole image at insert with no
   retries (this drive needs them), and Hatari would write the real disk at eject with no confirmation.
3. A live sector bridge. Rejected: Hatari has no hook for it without a patched build.

## Behaviour

- `/atari emu insert usb [--drive a|b]` (tool: `emu_insert`, `image: "usb"`, any letter case):
  - emulator not running: refuse, nothing started; the reply names `/atari emu start usb`.
  - otherwise start the same background job as `/atari usb image`, writing `floppies/usb-<stamp>.st`. The reply
    says the disk goes into the drive once every sector is read.
  - job ended with every sector read: `emu.py insert <file> --drive <d> --copy`, a note with the worker's
    answer, and the pane goes back to the Emulator view.
  - any other end (unread sectors, error, stopped): nothing is inserted; a warning note says why and names the
    image file so it can be inserted by hand.
- `/atari emu start usb [the other start options]` (tool: `emu_start`, `image: "usb"`): emulator already
  running: the usual refusal. Otherwise the same read, then the usual start with that file in A: as a working
  copy (`copy` forced on); the start's answer goes to a note. A read that is not complete starts nothing.
- `/atari emu eject [--drive a|b] --to-usb --yes` (tool: `emu_eject`, `tousb: true`, `confirm: true`):
  - without confirm: refused by the existing gate ("replaces everything on the disk in the USB drive").
  - the drive holds no writable working copy: refuse, nothing ejected (a write-protected disk cannot have
    changed).
  - otherwise eject, then start the `usb write` job for the working copy file (read-back on). The reply carries
    both answers.
- The Emulator view shows one line with the USB drive's last known media report (from the existing drive and
  media atoms; "not probed yet" when empty) and a button that does `emu insert usb` for A:.
- Help text, the tool's field descriptions and the README name the new forms. A file really named `usb` is
  reached as `./usb`.

## Non-goals

Formatting a disk; writing back without being asked (stop and plain eject never touch the real disk); B: as the
default; any change to the workers' device access.

## Constraints

- Anything that overwrites a real disk needs `confirm: true` (existing rule).
- The image read from the disk is never modified: the emulator gets a copy.
- No new privilege: the existing runner choice for the USB worker is used as it is.

## Left to the builder

Names of helpers, how a disk job reports its end to the caller, where the working copy's path comes from (the
emulator state or the eject answer), the wording of notes.

## Gaps / not covered

- Whether Hatari has flushed the ST's writes into the working copy file by the time eject answers is assumed
  from emu.py's notes; the builder checks it against a real Hatari run.
- No check on real hardware is possible while the USB drive misreads the disk's density (2026-11-29).
