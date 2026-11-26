# Research: injecting keyboard and mouse input into Atari ST TOS from software, under remote control

You are researching for an engineer building "computer use" for a real Atari 1040ST: a remote agent on a Linux host must see the ST's screen and press keys / move and click the mouse so that TOS, the GEM desktop and ordinary applications react exactly as if a person had used the real keyboard and mouse. The user chose a software-only approach: no new hardware, no keyboard-port microcontroller, no video capture.

## The machine
- Atari 1040ST, ROM TOS 1.00 (1985, German/US ROM, CRC $D331AF30), 1 MB, monochrome or colour unknown, no hard disk.
- A SidecarTridge Multi-device cartridge (RP2040, Wi-Fi) on the ROM port, running the md-devops v1.1.0 firmware. What it offers the ST and the host:
  - ST -> host: a "debug window": every m68k read of $FBFF00+c appends byte c to a ring the host reads over HTTP (`GET /api/v1/debug/log`). Live in both modes below.
  - host -> ST, mode [G] "GEMDRIVE only": a folder on the card appears as drive D: through GEMDOS (Fopen/Fread on D: work from the foreground). No other host->ST channel in this mode. This mode is stable on this machine.
  - host -> ST, mode [U] "Runner": as above, plus a foreground command loop and an interrupt-context hook (on VBL or etv_timer) that can write host bytes into ST RAM (`adv/load`, VBL hook only) and jump. This mode has been crashing on this TOS 1.00 machine and should be avoided if possible.
- The resident ST-side code would be written in C (m68k-atari GCC, own crt0, no libc) and assembler, started by the user from D: or from an AUTO folder on a boot floppy.

## Questions (answer each; cite sources; mark what you verified vs inferred)
1. KEYBOARD: what are the reliable ways for resident software to make TOS 1.00 and applications see a key press? Compare at least: writing scancode/ASCII longs into the keyboard Iorec ring (Iorec(1)) directly; calling the IKBD interrupt path (the ACIA handler / the ikbdsys vector in Kbdvbase) with fabricated IKBD bytes; and anything else (e.g. AES appl_tplay / event playback). For each: which programs see it (GEM apps via evnt_keybd/evnt_multi, TOS programs via Bconin/Cconin, programs that read the IKBD hardware themselves), how shift/control/alternate state works (kbshift), key-release events, auto-repeat, and TOS 1.00 specific pitfalls (Kbdvbase layout in TOS 1.00, Iorec structure offsets, interrupt masking needed while updating the ring).
2. MOUSE: how to make GEM see mouse movement and button clicks: feeding relative mouse packets through Kbdvbase's mousevec, the VDI vectors (vex_motv, vex_butv, vex_curv) or Line-A variables (GCURX/GCURY/MOUSE_BT, CUR_FLAG), or AES. Which one gives correct behaviour for the desktop and GEM apps (clicks, double clicks, drags, menu bar), and how to move to an absolute position (the IKBD sends relative packets; acceleration/thresholds?).
3. SAFE CONTEXT: the host->ST channel in [G] mode is a file on D:. GEMDOS is not reentrant. How did resident ST programs (TSRs) safely do file I/O or other GEMDOS work at a later time, under TOS 1.00 specifically? (e.g. hooking trap #1/#2 and doing work only at a known-idle point such as when an app calls AES evnt_multi; tracking GEMDOS nesting; using etv_timer or VBL only for non-GEMDOS work). What fails if done from an interrupt.
4. SCREEN: reading the screen for the host: Logbase/Physbase, resolution (Getrez), 32,000 bytes per frame, palette; efficient change detection (dirty rows/tiles) given a channel of very roughly a few KB/s to tens of KB/s.
5. PRIOR ART: existing ST programs or projects that did remote control, macro playback, input injection or screen streaming (keyboard macro TSRs, remote desktop over serial/MIDI, accessibility tools, test automation, emulator-independent tools). Name them, how they injected input, and links.
6. Your recommended design for this exact setup (TOS 1.00, [G] mode, debug window out, file on D: in), with the biggest risks.

Keep the answer factual and specific (addresses, structure offsets, XBIOS/BIOS/AES function numbers, sources). Say plainly when something is uncertain or TOS-version dependent. Do not write the program.
