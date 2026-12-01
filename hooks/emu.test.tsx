// Tests of the emulator: the emu verbs, the serve child the mod holds outside the job slot, frames repainted by
// $.ui.blit with no state write, the pixels / cells choice and its demotion, the Emulator view on every surface.
//
// Gaps / not covered: scripts/emu.py does not run inside the kit (it has no processes); every worker line below was
// captured from the real worker run as the mod runs it, then replayed, so a later change to the worker's output is
// not seen here until the lines are captured again. The cell files read here are synthetic (the right size and
// encoding, not a captured picture). No Hatari, no real terminal: whether kitty or Ghostty paint the Image, or how a
// Raster looks, is the surface's and not shown. How the host kills a serve child at a reload or a session end is the
// engine's; here the fake child ends when told.
import type { On } from 'claude-code'
import { expect, mock, test } from 'claude-code/testing'
import type { Engine } from 'claude-code/testing'

const TYPED = { origin: { kind: 'composer' }, presentation: { isFullscreen: true, columns: 170 } } as const
const TOOL = 'mcp__atari-1040st__atari'
const START = { cwd: '/', surface: 'terminal', isInteractive: true } as const
const PANE = {
  plugin: 'atari-1040st',
  component: 'Pane',
  requestId: 'atari-1040st',
  props: { title: 'Atari 1040ST', isFocused: false, bodyColumns: 110, placement: 'dock', scroll: { offset: 0, bodyRows: 70 }, view: {} },
} as const

// ---------------------------------------------------------------- the worker's lines (captured from emu.py)

// Every line below was printed by the real scripts/emu.py (2026-11-28, Hatari 2.6.1, TOS 1.00), run with the argv and
// environment the mod builds (/data/retro/build/emu/integ/capture.py). Only the ATARI_HOME it ran under is rewritten
// to this test's HOME; field names, values, order, pids and times are as printed.
const HOME = '/home/user/atari-st'
const FRAMES = '/dev/shm/atari-emu-1000'
const GAME = `${HOME}/floppies/GAME.ST`

/** quad is serve's default cell style: recaptured 2026-11-29 (serve with no --style; /data/retro/build/emu/quad/cap/capture.py) */
const STARTING = "{\"state\": \"starting\", \"tos\": \"1.00\", \"rom\": \"/home/user/atari-st/roms/tos100-own-1040st-20261025.img\", \"monitor\": \"color\", \"mem\": 1, \"boot\": \"hd\", \"a\": \"/home/user/atari-st/floppies/GAME.ST\", \"b\": null, \"copy\": false, \"fps\": 10, \"cols\": 80, \"rows\": 30, \"style\": \"quad\", \"run\": \"/home/user/atari-st/emu/run\", \"frames\": \"/dev/shm/atari-emu-1000\", \"tools\": \"/home/user/atari-st/tools\", \"ev\": \"emu\", \"t\": 1795955831.449}"
const RUNNING = "{\"state\": \"running\", \"pid\": 12, \"tos\": \"1.00\", \"rom\": \"/home/user/atari-st/roms/tos100-own-1040st-20261025.img\", \"rom_crc\": \"d331af30\", \"monitor\": \"color\", \"mem\": 1, \"boot\": \"hd\", \"a\": \"/home/user/atari-st/floppies/GAME.ST\", \"b\": null, \"copy\": false, \"run\": \"/home/user/atari-st/emu/run\", \"frames\": \"/dev/shm/atari-emu-1000\", \"fps\": 10, \"a_mounted\": \"/home/user/atari-st/emu/run/a-ro.st\", \"b_mounted\": null, \"a_blank\": false, \"ev\": \"emu\", \"t\": 1795843178.984}"
/** serve's first frame and first status: printed with running, the accessory not polling yet */
const FRAME_1 = "{\"n\": 1, \"w\": 320, \"h\": 200, \"rez\": 0, \"rgb\": \"/dev/shm/atari-emu-1000/screen-320x200.rgb\", \"cols\": 80, \"rows\": 30, \"style\": \"quad\", \"cells\": \"/dev/shm/atari-emu-1000/cells-80x30-quad.bin\", \"ev\": \"frame\", \"t\": 1795955831.567}"  // recaptured 2026-11-29 with the quad default, as STARTING
const STATUS_FIRST = "{\"state\": \"status\", \"fps\": 0.5, \"accessory\": \"silent\", \"a\": \"/home/user/atari-st/floppies/GAME.ST\", \"b\": null, \"ev\": \"emu\", \"t\": 1795843178.984}"
const STATUS = "{\"state\": \"status\", \"fps\": 2.5, \"accessory\": \"answering\", \"a\": \"/home/user/atari-st/floppies/GAME.ST\", \"b\": null, \"speed\": 0.99, \"ev\": \"emu\", \"t\": 1795843187.037}"
const STOPPED = "{\"state\": \"stopped\", \"reason\": \"stop\", \"code\": 0, \"ev\": \"emu\", \"t\": 1795843198.877}"
/** Hatari killed under serve: its last frame and status, then stopped with Hatari's status; serve exits 3 */
const HATARI_DIED = ["{\"n\": 1, \"w\": 320, \"h\": 200, \"rez\": 0, \"rgb\": \"/dev/shm/atari-emu-1000/screen-320x200.rgb\", \"cols\": 80, \"rows\": 30, \"style\": \"braille\", \"cells\": \"/dev/shm/atari-emu-1000/cells-80x30-braille.bin\", \"ev\": \"frame\", \"t\": 1795843199.235}", "{\"state\": \"status\", \"fps\": 0.5, \"accessory\": \"silent\", \"a\": null, \"b\": null, \"ev\": \"emu\", \"t\": 1795843199.235}", "{\"state\": \"stopped\", \"reason\": \"hatari exited\", \"code\": -9, \"ev\": \"emu\", \"t\": 1795843199.238}"]
/** serve refused before it started anything: one error line, exit 5 */
const NO_ACC = "{\"error\": \"REMOTE.ACC is in neither /home/user/atari-st/tools nor /home/user/atari-st/build/remote/tools; the hd boot needs it. Build it with: bash atari/build.sh /home/user/atari-st/tools remote (or start with --boot floppy, without the mouse)\", \"ev\": \"error\", \"t\": 1795843178.771}"
/** a second serve while one runs: one error line, exit 2 */
const SECOND = "{\"error\": \"an emulator is already running (serve pid 10, run folder /home/user/atari-st/emu/run): stop it first (emu.py stop)\", \"ev\": \"error\", \"t\": 1795843189.641}"
/** each short verb's line and exit code, as the worker printed them (`emu.py VERB ...`) */
const VERBS = {
  status: { code: 0, line: "{\"running\": true, \"state\": \"running\", \"serve_pid\": 10, \"pid\": 12, \"tos\": \"1.00\", \"rom\": \"/home/user/atari-st/roms/tos100-own-1040st-20261025.img\", \"rom_crc\": \"d331af30\", \"monitor\": \"color\", \"mem\": 1, \"boot\": \"hd\", \"copy\": false, \"run\": \"/home/user/atari-st/emu/run\", \"frames\": \"/dev/shm/atari-emu-1000\", \"accessory\": \"answering\", \"fps\": 0.0, \"fps_max\": 10, \"n\": 7, \"cols\": 80, \"rows\": 30, \"style\": \"braille\", \"a\": \"/home/user/atari-st/floppies/GAME.ST\", \"a_mounted\": \"/home/user/atari-st/emu/run/a-ro.st\", \"b\": null, \"b_mounted\": null, \"a_blank\": false, \"w\": 320, \"h\": 200, \"rez\": 0, \"speed\": 1.001, \"speed_run\": 0.9459, \"speed_run_s\": 10.043, \"speed_run_emulated_s\": 9.5, \"render_ms\": {\"0\": 9.4}, \"resent\": 0, \"ev\": \"emu_status\", \"t\": 1795843189.751}" },  // emu.py status
  status_none: { code: 0, line: "{\"running\": false, \"ev\": \"emu_status\", \"t\": 1795843178.559}" },  // emu.py status
  status_after: { code: 0, line: "{\"running\": false, \"ev\": \"emu_status\", \"t\": 1795843199.004}" },  // emu.py status
  key: { code: 0, line: "{\"ok\": true, \"sent\": 1, \"ev\": \"emu_key\", \"t\": 1795843189.897}" },  // emu.py key 1E d
  key_up: { code: 0, line: "{\"ok\": true, \"sent\": 1, \"ev\": \"emu_key\", \"t\": 1795843190.01}" },  // emu.py key 1E u
  tap: { code: 0, line: "{\"ok\": true, \"sent\": 1, \"ev\": \"emu_key\", \"t\": 1795843190.136}" },  // emu.py tap 1C
  tap_mods: { code: 0, line: "{\"ok\": true, \"sent\": 1, \"ev\": \"emu_key\", \"t\": 1795843190.246}" },  // emu.py tap 1E --mods sc
  type_hello: { code: 0, line: "{\"ok\": true, \"sent\": 10, \"layout\": \"machine\", \"ev\": \"emu_key\", \"t\": 1795843190.971}" },  // emu.py type Hello  ST!
  type_dir: { code: 0, line: "{\"ok\": true, \"sent\": 7, \"layout\": \"machine\", \"ev\": \"emu_key\", \"t\": 1795843191.343}" },  // emu.py type dir *.*
  move: { code: 0, line: "{\"verb\": \"move\", \"ok\": true, \"x\": 83, \"y\": 106, \"rez\": 0, \"error\": null, \"ev\": \"emu_mouse\", \"t\": 1795843191.867}" },  // emu.py move 83 106
  move_off: { code: 3, line: "{\"verb\": \"move\", \"ok\": false, \"x\": 83, \"y\": 106, \"rez\": 0, \"error\": [1, \"range\"], \"ev\": \"emu_mouse\", \"t\": 1795843192.178}" },  // emu.py move 999 999
  click: { code: 0, line: "{\"verb\": \"click\", \"ok\": true, \"x\": 83, \"y\": 106, \"rez\": 0, \"error\": null, \"ev\": \"emu_mouse\", \"t\": 1795843192.69}" },  // emu.py click 83 106 --button left
  dclick: { code: 0, line: "{\"verb\": \"dclick\", \"ok\": true, \"x\": 83, \"y\": 106, \"rez\": 0, \"error\": null, \"ev\": \"emu_mouse\", \"t\": 1795843193.628}" },  // emu.py dclick 83 106
  drag: { code: 0, line: "{\"verb\": \"drag\", \"ok\": true, \"x\": 36, \"y\": 29, \"rez\": 0, \"error\": null, \"ev\": \"emu_mouse\", \"t\": 1795843195.147}" },  // emu.py drag 36 28 36 29
  shot: { code: 0, line: "{\"ok\": true, \"png\": \"/home/user/atari-st/emu/shots/shot-20261128T051955Z.png\", \"w\": 320, \"h\": 200, \"rez\": 0, \"ev\": \"emu_shot\", \"t\": 1795843195.304}" },  // emu.py shot
  insert_a: { code: 0, line: "{\"ok\": true, \"drive\": \"a\", \"file\": \"/home/user/atari-st/floppies/GAME.ST\", \"mounted\": \"/home/user/atari-st/emu/run/a-ro.st\", \"copy\": false, \"ev\": \"emu_insert\", \"t\": 1795843195.531}" },  // emu.py insert /home/user/atari-st/floppies/GAME.ST
  eject_a: { code: 0, line: "{\"ok\": true, \"drive\": \"a\", \"file\": \"/home/user/atari-st/floppies/GAME.ST\", \"ev\": \"emu_eject\", \"t\": 1795843195.689}" },  // emu.py eject
  eject_a_empty: { code: 3, line: "{\"error\": \"drive A: is empty\", \"ev\": \"error\", \"t\": 1795843195.828}" },  // emu.py eject
  insert_b: { code: 0, line: "{\"ok\": true, \"drive\": \"b\", \"file\": \"/home/user/atari-st/floppies/GAME.ST\", \"mounted\": \"/home/user/atari-st/emu/run/b-ro.st\", \"copy\": false, \"ev\": \"emu_insert\", \"t\": 1795843195.999}" },  // emu.py insert /home/user/atari-st/floppies/GAME.ST --drive b
  eject_b: { code: 0, line: "{\"ok\": true, \"drive\": \"b\", \"file\": \"/home/user/atari-st/floppies/GAME.ST\", \"ev\": \"emu_eject\", \"t\": 1795843196.201}" },  // emu.py eject --drive b
  reset: { code: 0, line: "{\"ok\": true, \"cold\": false, \"ev\": \"emu_reset\", \"t\": 1795843196.453}" },  // emu.py reset
  reset_cold: { code: 0, line: "{\"ok\": true, \"cold\": true, \"ev\": \"emu_reset\", \"t\": 1795843196.341}" },  // emu.py reset --cold
  view_108_40_braille: { code: 0, line: "{\"ok\": true, \"cols\": 108, \"rows\": 40, \"style\": \"braille\", \"ev\": \"emu_view\", \"t\": 1795843197.606}" },  // emu.py view --cols 108 --rows 40 --style braille
  view_108_40_quad: { code: 0, line: "{\"ok\": true, \"cols\": 108, \"rows\": 40, \"style\": \"quad\", \"ev\": \"emu_view\", \"t\": 1795955831.789}" },  // emu.py view --cols 108 --rows 40 --style quad (captured 2026-11-29)
  view_108_40_half: { code: 0, line: "{\"ok\": true, \"cols\": 108, \"rows\": 40, \"style\": \"half\", \"ev\": \"emu_view\", \"t\": 1795843198.228}" },  // emu.py view --cols 108 --rows 40 --style half
  stop: { code: 0, line: "{\"ok\": true, \"ev\": \"emu_stop\", \"t\": 1795843198.897}" },  // emu.py stop
  stop_none: { code: 2, line: "{\"error\": \"no emulator is running (start one with: emu.py serve, or /atari emu start)\", \"ev\": \"error\", \"t\": 1795843178.66}" },  // emu.py stop
  not_running_key: { code: 2, line: "{\"error\": \"no emulator is running (start one with: emu.py serve, or /atari emu start)\", \"ev\": \"error\", \"t\": 1795843178.459}" },  // emu.py key 1E d
  click_floppy: { code: 3, line: "{\"error\": \"the mouse verbs need REMOTE.ACC, which only the hd boot loads; this emulator booted from the floppy in A: (--boot floppy). Keys still work: emu.py key / tap / type\", \"ev\": \"error\", \"t\": 1795843199.55}" },  // emu.py click 83 106 --button left
} as const

// Per-drive copy flags and kept working copies: printed by the real scripts/emu.py (2026-11-28, Hatari 2.6.1,
// TOS 1.00; /data/retro/build/emu/fix/cap/capture.py), ATARI_HOME and the picture folder rewritten as above.
/** started with GAME.ST write-protected */
const RUNNING_PROTECTED = "{\"state\": \"running\", \"pid\": 8, \"tos\": \"1.00\", \"rom\": \"/home/user/atari-st/roms/tos100.img\", \"rom_crc\": \"d331af30\", \"monitor\": \"color\", \"mem\": 1, \"boot\": \"hd\", \"a\": \"/home/user/atari-st/floppies/GAME.ST\", \"b\": null, \"copy\": false, \"run\": \"/home/user/atari-st/emu/run\", \"frames\": \"/dev/shm/atari-emu-1000\", \"fps\": 10, \"a_mounted\": \"/home/user/atari-st/emu/run/a-ro.st\", \"b_mounted\": null, \"a_blank\": false, \"a_copy\": false, \"b_copy\": null, \"ev\": \"emu\", \"t\": 1795845969.337}"
/** after `emu.py insert DATA.ST --drive b --copy`: A: still write-protected, B: a working copy */
const STATUS_B_COPY = "{\"state\": \"status\", \"fps\": 0.0, \"accessory\": \"silent\", \"a\": \"/home/user/atari-st/floppies/GAME.ST\", \"b\": \"/home/user/atari-st/floppies/DATA.ST\", \"a_copy\": false, \"b_copy\": true, \"ev\": \"emu\", \"t\": 1795845971.364}"
const STATUS_MIXED = { code: 0, line: "{\"running\": true, \"state\": \"running\", \"serve_pid\": 6, \"pid\": 8, \"tos\": \"1.00\", \"rom\": \"/home/user/atari-st/roms/tos100.img\", \"rom_crc\": \"d331af30\", \"monitor\": \"color\", \"mem\": 1, \"boot\": \"hd\", \"copy\": false, \"run\": \"/home/user/atari-st/emu/run\", \"frames\": \"/dev/shm/atari-emu-1000\", \"accessory\": \"silent\", \"fps\": 0.0, \"fps_max\": 10, \"n\": 1, \"cols\": 80, \"rows\": 30, \"style\": \"braille\", \"a\": \"/home/user/atari-st/floppies/GAME.ST\", \"a_mounted\": \"/home/user/atari-st/emu/run/a-ro.st\", \"a_copy\": false, \"b\": \"/home/user/atari-st/floppies/DATA.ST\", \"b_mounted\": \"/home/user/atari-st/emu/run/b-copy.st\", \"b_copy\": true, \"a_blank\": false, \"w\": 320, \"h\": 200, \"rez\": 0, \"speed\": 0.734, \"speed_run\": 0.7342, \"speed_run_s\": 2.016, \"speed_run_emulated_s\": 1.48, \"render_ms\": {\"0\": 18.8}, \"resent\": 0, \"ev\": \"emu_status\", \"t\": 1795845971.47}" }  // emu.py status
/** `emu.py insert DATA.ST --copy` while A: held a working copy: the earlier one is kept under a new name */
const INSERT_KEPT = { code: 0, line: "{\"ok\": true, \"drive\": \"a\", \"file\": \"/home/user/atari-st/floppies/DATA.ST\", \"mounted\": \"/home/user/atari-st/emu/run/a-copy.st\", \"copy\": true, \"kept\": [\"/home/user/atari-st/emu/run/a-copy-20261128T060612Z.st\"], \"ev\": \"emu_insert\", \"t\": 1795845972.191}" }  // emu.py insert /home/user/atari-st/floppies/DATA.ST --copy
/** a start with --copy while an earlier working copy of A: was in the run folder */
const RUNNING_KEPT = "{\"state\": \"running\", \"pid\": 23, \"tos\": \"1.00\", \"rom\": \"/home/user/atari-st/roms/tos100.img\", \"rom_crc\": \"d331af30\", \"monitor\": \"color\", \"mem\": 1, \"boot\": \"hd\", \"a\": \"/home/user/atari-st/floppies/GAME.ST\", \"b\": null, \"copy\": true, \"run\": \"/home/user/atari-st/emu/run\", \"frames\": \"/dev/shm/atari-emu-1000\", \"fps\": 10, \"a_mounted\": \"/home/user/atari-st/emu/run/a-copy.st\", \"b_mounted\": null, \"a_blank\": false, \"a_copy\": true, \"b_copy\": null, \"kept\": [\"/home/user/atari-st/emu/run/a-copy-20261128T060612Z-2.st\"], \"ev\": \"emu\", \"t\": 1795845972.578}"

// The USB floppy forms. The job lines are floppylab.py's own fields (image_start / image_done / write_done as it
// emits them); the status line is STATUS_MIXED with A: made a working copy (the eject answer names no mounted file).
const RUN = `${HOME}/emu/run`
/** `emu.py status` with A: a working copy: STATUS_MIXED's fields, a_copy true and the run folder's a-copy.st mounted */
const STATUS_COPY = STATUS_MIXED.line.replace('"a_mounted": "/home/user/atari-st/emu/run/a-ro.st", "a_copy": false', `"a_mounted": "${RUN}/a-copy.st", "a_copy": true`)
const imageJob = (out: string, unread: number) => [
  JSON.stringify({ ev: 'image_start', dev: '/dev/sdc', out, cylinders: 80, heads: 2, spt: 18, bps: 512, total_sectors: 2880 }),
  JSON.stringify({ ev: 'image_done', out, bytes: 1474560, total_sectors: 2880, ok_sectors: 2880 - unread, unread_sectors: unread, elapsed: 91.2,
    sniff: { kind: 'fat12', detail: 'a FAT12 disk' }, listing: [], verdict: unread === 0 ? 'complete' : 'partial' }),
]
const writeJob = (image: string) => [
  JSON.stringify({ ev: 'write_start', dev: '/dev/sdc', image, cylinders: 80, heads: 2, spt: 9, bps: 512, total_sectors: 1440, verify: true, format: false, source: 'usb' }),
  JSON.stringify({ ev: 'write_done', dev: '/dev/sdc', image, bytes: 737280, ok_sectors: 1440, total_sectors: 1440, bad_tracks: [], verify: true, format: false, verdict: 'complete', elapsed: 70.1, source: 'usb', cache_flush_error: null }),
]
/** the file a `floppylab.py image OUT` argv reads to */
const imageOut = (argv: string[]): string => argv[argv.indexOf('image') + 1] ?? ''
const floppyJobs = (seen: Seen) => seen.spawned.filter(a => a.some(x => x.endsWith('/floppylab.py')))
const noteTexts = (seen: Seen) => seen.log.map(l => l.text)

const PID = JSON.parse(RUNNING).pid as number
const SHOT = JSON.parse(VERBS.shot.line).png as string
/** a frame line as serve prints it, at another number or cell grid */
const frame = (n: number, cols = 80, rows = 30, style = 'quad') => JSON.stringify({
  ...JSON.parse(FRAME_1), n, cols, rows, style, cells: `${FRAMES}/cells-${cols}x${rows}-${style}.bin`,
})

// ---------------------------------------------------------------- the engine beneath

const B64 = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/'
function base64(bytes: Uint8Array): string {
  let out = ''
  for (let i = 0; i < bytes.length; i += 3) {
    const a = bytes[i] ?? 0, b = bytes[i + 1], c = bytes[i + 2]
    const w = (a << 16) | ((b ?? 0) << 8) | (c ?? 0)
    out += B64.charAt((w >> 18) & 63) + B64.charAt((w >> 12) & 63) + (b === undefined ? '=' : B64.charAt((w >> 6) & 63)) + (c === undefined ? '=' : B64.charAt(w & 63))
  }
  return out
}
/** A cell picture file as serve writes it: columns * rows u32 triplets [glyph, fg, bg]. */
function cellsFile(cols: number, rows: number, glyph = 0x28ff): string {
  const w = new Uint32Array(cols * rows * 3)
  for (let i = 0; i < cols * rows; i++) { w[i * 3] = glyph; w[i * 3 + 1] = 0xffffff; w[i * 3 + 2] = 0x000000 }
  return base64(new Uint8Array(w.buffer))
}

/** A serve child the test feeds line by line, and ends when told. */
function fakeServe() {
  const items: ({ text: string } | { end: number })[] = []
  let wake: (() => void) | undefined
  const drains: (() => void)[] = []
  return {
    send(...lines: string[]) { items.push({ text: lines.join('\n') + '\n' }); wake?.() },
    end(code = 0) { items.push({ end: code }); wake?.() },
    /**
     * Send, then wait until the mod has handled it: it asks for more with nothing queued. Used in place of the
     * clock's settle, which waits about a second for serve's open stream each time; the kit's spawn hook ends
     * after 10 s of wall time, so a live test must finish well inside that.
     */
    async feed(...lines: string[]): Promise<void> {
      const done = new Promise<void>(resolve => { drains.push(resolve) })
      this.send(...lines)
      await done
    },
    async next(): Promise<{ text: string } | { end: number }> {
      while (items.length === 0) {
        for (const resolve of drains.splice(0)) resolve()
        await new Promise<void>(resolve => { wake = resolve })
      }
      return items.shift() as { text: string } | { end: number }
    },
  }
}
type Serve = ReturnType<typeof fakeServe>

type Rig = {
  env?: Record<string, string>
  serve: Serve
  /** what $.ui.blit answers */
  blit?: (e: Record<string, unknown>) => Record<string, unknown>
  /** exit code and lines of `emu.py VERB` */
  verb?: (argv: string[]) => { code: number; lines: string } | undefined
  /** the emulator value an earlier copy of the mod left in the store: answered until the mod writes its own */
  stale?: Record<string, unknown>
  /** what $.ui.open answers (the engine seats the pane, or says why it waits); seated when left out */
  open?: () => { isPlaced: true } | { isPlaced: false; reason: string }
  /** a USB disk job (floppylab.py) the test lets end: its lines and exit code; left out, the job never ends */
  job?: (argv: string[]) => { lines: string[]; code: number; hold?: Promise<void> } | undefined
  /** the USB probe at session start finds no drive: the view has nothing to report */
  noProbe?: boolean
  /** exit code and lines of any other worker (card.py, sidecart.py, ...) run as a process; left out, the defaults below */
  worker?: (argv: string[]) => { code: number; lines: string } | undefined
  /** the target an earlier copy of the mod left in the store: answered until the mod writes its own */
  staleTarget?: string
  /** asked at each read of the target: a value it returns is answered for that read in place of the stored one */
  targetRead?: () => string | undefined
}
type Seen = {
  ran: string[][]; spawned: string[][]; blits: Record<string, unknown>[]; sets: string[]; reads: string[]; opens: number; emulator?: Record<string, unknown>
  /** every value the pane's view atom was set to, in order, and the newest log lines */
  views: string[]; log: { text: string; level: string }[]
  /** emu.py eject calls and write-job spawns, in the order they happened */
  order: string[]
  /** every process run or spawned, with the environment the mod gave it, in order */
  calls: { argv: string[]; env: Record<string, string> }[]
  /** every value the target atom was set to, in order */
  targets: string[]
}

/** The captured line for `emu.py ARGS`: the one printed for those arguments, or for the same verb. */
function verbLine(args: string[]): { code: number; line: string } {
  const [verb, ...rest] = args
  const has = (x: string) => rest.includes(x)
  switch (verb) {
    case 'status': return VERBS.status
    case 'stop': return VERBS.stop
    case 'key': return has('u') ? VERBS.key_up : VERBS.key
    case 'tap': return has('--mods') ? VERBS.tap_mods : VERBS.tap
    case 'type': return rest[0] === 'dir *.*' ? VERBS.type_dir : VERBS.type_hello
    case 'move': return Number(rest[0]) > 319 ? VERBS.move_off : VERBS.move
    case 'click': return VERBS.click
    case 'dclick': return VERBS.dclick
    case 'drag': return VERBS.drag
    case 'shot': return VERBS.shot
    case 'insert': return has('b') ? VERBS.insert_b : VERBS.insert_a
    case 'eject': return has('b') ? VERBS.eject_b : VERBS.eject_a
    case 'reset': return has('--cold') ? VERBS.reset_cold : VERBS.reset
    case 'view': return has('half') ? VERBS.view_108_40_half : has('braille') ? VERBS.view_108_40_braille : VERBS.view_108_40_quad
    default: return { code: 4, line: JSON.stringify({ ev: 'error', error: `no captured line for emu.py ${args.join(' ')}` }) }
  }
}

function engine(on: On, rig: Rig): Seen {
  const seen: Seen = { ran: [], spawned: [], blits: [], sets: [], reads: [], opens: 0, views: [], log: [], order: [], calls: [], targets: [] }
  on('env.get', (_, e) => ({ value: e.name === 'HOME' ? '/home/user' : rig.env?.[e.name] }))
  on('fs.read', (_, e) => {
    seen.reads.push(e.path)
    const m = /cells-(\d+)x(\d+)-\w+\.bin$/.exec(e.path)
    if (m) return { value: { base64: cellsFile(Number(m[1]), Number(m[2])) } }
    return { deny: `no such file: ${e.path}` }
  })
  on('command.register', () => ({ value: { command: 'atari' } }))
  on('tool.register', () => ({ value: { tool: TOOL } }))
  on('ui.open', () => {
    seen.opens += 1
    return { value: rig.open?.() ?? { isPlaced: true } }
  })
  on('ui.status', () => ({ value: undefined }))
  on('ui.toast', () => ({ value: undefined }))
  on('ui.log', () => ({ value: undefined }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('session.end', (_, e) => ({ sessionId: e.sessionId }))
  on('ui.blit', (_, e) => {
    seen.blits.push(e as unknown as Record<string, unknown>)
    return { value: rig.blit?.(e as unknown as Record<string, unknown>) ?? {} }
  })
  let stale = rig.stale
  let staleTarget = rig.staleTarget
  on('state.set', ($, e, next) => {
    const key = (e as unknown as { key?: string }).key
    seen.sets.push(String(key))
    const stored = (e as unknown as { value?: { value?: unknown } }).value?.value
    if (key === 'view') seen.views.push(String(stored))
    if (key === 'target') {
      staleTarget = undefined
      seen.targets.push(String(stored))
    }
    if (key === 'log') seen.log = stored as Seen['log']
    if (key === 'emulator') {
      stale = undefined
      // an atom stores { shape, value }
      seen.emulator = (e as unknown as { value?: { value?: Record<string, unknown> } }).value?.value
    }
    return next(e)
  })
  on('state.get', async ($, e, next) => {
    const got = await next(e)
    // the hook answers { value: { value, version } }, an atom's value being { shape, value }
    if (stale && (e as unknown as { key?: string }).key === 'emulator') {
      const read = (got as { value?: { version?: number } }).value
      return { value: { ...read, value: { shape: 'emulator-1', value: stale } } } as unknown as typeof got
    }
    if (staleTarget && (e as unknown as { key?: string }).key === 'target') {
      const read = (got as { value?: { version?: number } }).value
      return { value: { ...read, value: { shape: 'target-1', value: staleTarget } } } as unknown as typeof got
    }
    const once = (e as unknown as { key?: string }).key === 'target' ? rig.targetRead?.() : undefined
    if (once) {
      const read = (got as { value?: { version?: number } }).value
      return { value: { ...read, value: { shape: 'target-1', value: once } } } as unknown as typeof got
    }
    return got
  })
  on('process.run', (_, e) => {
    const argv = [...(e as unknown as { argv: string[] }).argv]
    seen.ran.push(argv)
    seen.calls.push({ argv, env: { ...(e as unknown as { init?: { env?: Record<string, string> } }).init?.env } })
    let out = '', code = 0
    const own = argv.some(a => a.endsWith('/emu.py')) ? undefined : rig.worker?.(argv)
    if (own) {
      out = own.lines
      code = own.code
    } else if (argv.some(a => a.endsWith('/emu.py'))) {
      const verb = argv[argv.findIndex(a => a.endsWith('/emu.py')) + 1]
      if (verb === 'eject') seen.order.push('eject')
      const own = rig.verb?.(argv)
      const args = argv.slice(argv.findIndex(a => a.endsWith('/emu.py')) + 1)
      const got = own ? { code: own.code, line: own.lines } : verbLine(args)
      out = got.line
      code = got.code
      if (!own && verb === 'stop') { rig.serve.send(STOPPED); rig.serve.end(0) }
    } else if (argv.some(a => a.endsWith('/floppylab.py'))) {
      out = rig.noProbe ? '' : JSON.stringify({ ev: 'probe', ok: true, dev: '/dev/sdc', drive: { scsi_vendor: 'TEAC', scsi_model: 'USB UF000x' }, media: { media: 'formatted', label: '2HD 1440 KiB' }, rw_access: true })
    } else if (argv.some(a => a.endsWith('/card.py'))) {
      out = argv.includes('detect') ? JSON.stringify({ ev: 'cartridge', host: '192.0.2.10', mode: 'offline', version: null, detail: 'nothing answers' }) : ''
    }
    return { value: { exitCode: code, stdout: out ? out + '\n' : '', stderr: '', isStdoutTruncated: false, isStderrTruncated: false } }
  })
  on('process.spawn', async function* (_, e) {
    const argv = [...(e as unknown as { argv: string[] }).argv]
    seen.spawned.push(argv)
    seen.calls.push({ argv, env: { ...(e as unknown as { env?: Record<string, string> }).env } })
    if (argv.some(a => a.endsWith('/emu.py'))) {
      for (;;) {
        const item = await rig.serve.next()
        if ('end' in item) return { value: { code: item.end, signal: null } }
        yield { stream: 'stdout' as const, text: item.text }
      }
    }
    if (argv.includes('write')) seen.order.push('write job')
    // any other job (a USB disk read): ends when the test gives it lines, else never
    const job = rig.job?.(argv)
    if (job) {
      if (job.hold) await job.hold
      yield { stream: 'stdout' as const, text: job.lines.join('\n') + '\n' }
      return { value: { code: job.code, signal: null } }
    }
    await new Promise<void>(() => {})
    return { value: { code: 0, signal: null } }
  })
  return seen
}

const cmd = async ($: Engine, args: string) => (await $.command.run({ command: 'atari', args, ...TYPED })).text ?? ''
const tool = async ($: Engine, input: Record<string, unknown>) => String((await $.tool.call({ tool: TOOL, ...input } as never)).result)
const emuCalls = (seen: Seen) => seen.ran.filter(a => a.some(x => x.endsWith('/emu.py'))).map(a => a.slice(a.findIndex(x => x.endsWith('/emu.py')) + 1))
const lastEmu = (seen: Seen) => emuCalls(seen).pop() ?? []

/** Start the emulator with the fake serve answering at once. */
async function started($: Engine, serve: Serve, args = 'emu start GAME.ST'): Promise<string> {
  // as serve prints them: starting, then running with its first frame and status right behind
  serve.send(STARTING)
  serve.send(RUNNING, FRAME_1, STATUS_FIRST)
  return cmd($, args)
}

/**
 * A test that settles while serve's stream is still open: the kit's settle waits about a second for that open
 * stream each time (measured: 1.0 to 2.0 s a settle here), so these get more than the default 5 s.
 */
const LIVE = { timeoutMs: 20000 } as const

// ---------------------------------------------------------------- start, hold, stop

test('emu start spawns emu.py serve, replies once serve says running, and switches the pane to the Emulator view', LIVE, async ($, on) => {
  mock.clock(on)
  const serve = fakeServe()
  const seen = engine(on, { serve })
  await $.session.start(START)
  const text = await started($, serve, 'emu start GAME.ST --b /tmp/DATA.MSA --tos 1.04 --mono --mem 4 --floppy --copy --fps 5')
  expect(text).toMatch(new RegExp(`emulator running: Hatari pid ${PID}, TOS 1\\.00`))
  expect(text).toMatch(/A: \/home\/user\/atari-st\/floppies\/GAME\.ST/)
  const argv = seen.spawned.find(a => a.some(x => x.endsWith('/emu.py'))) ?? []
  expect(argv.slice(0, 3)).toEqual(['/usr/bin/python3', '-I', expect.stringMatching(/\/scripts\/emu\.py$/)])
  // a bare image name is looked for under floppies/; emu.py takes no --host
  expect(argv.slice(3)).toEqual(['serve', '--image', GAME, '--image-b', '/tmp/DATA.MSA', '--tos', '1.04', '--monitor', 'mono', '--mem', '4',
    '--boot', 'floppy', '--copy', '--fps', '5', '--cols', '80', '--rows', '30', '--style', 'quad'])
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /^Emulator$/ }))?.text).toBe('Emulator')
  expect((await ui.find({ type: 'Text', text: /Hatari/ }))?.text).toMatch(/running/)
  await ui.unmount()
})

test('the tool starts it with no disk and the same switches', async ($, on) => {
  mock.clock(on)
  const serve = fakeServe()
  const seen = engine(on, { serve })
  await $.session.start(START)
  serve.send(STARTING, RUNNING)
  expect(await tool($, { action: 'emu_start', tos: '/home/user/atari-st/roms/tos104.img', mono: false, mem: 2 })).toMatch(/emulator running/)
  const argv = seen.spawned.find(a => a.some(x => x.endsWith('/emu.py'))) ?? []
  expect(argv.slice(3)).toEqual(['serve', '--tos', '/home/user/atari-st/roms/tos104.img', '--mem', '2', '--cols', '80', '--rows', '30', '--style', 'quad'])
})

test('start refuses bad switches before any process starts', async ($, on) => {
  mock.clock(on)
  const seen = engine(on, { serve: fakeServe() })
  await $.session.start(START)
  for (const [input, message] of [
    [{ action: 'emu_start', mem: 3 }, /mem must be 1, 2 or 4/],
    [{ action: 'emu_start', fps: 20 }, /fps must be a whole number from 1 to 15/],
    [{ action: 'emu_start', image: '-x.st' }, /cannot start with '-'/],
  ] as const) {
    expect(await tool($, input)).toMatch(message)
  }
  expect(seen.spawned.length).toBe(0)
})

test('a serve that fails before running: the reply is its error, and no emulator is held', async ($, on) => {
  mock.clock(on)
  const serve = fakeServe()
  engine(on, { serve })
  await $.session.start(START)
  // serve refuses before it starts anything: its one error line, then exit 5
  serve.send(NO_ACC)
  serve.end(5)
  const text = await cmd($, 'emu start')
  expect(text).toMatch(/did not start/)
  expect(text).toMatch(/REMOTE\.ACC is in neither/)
  expect(text).toMatch(/exit 5/)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  await cmd($, 'view emulator')
  expect((await ui.find({ type: 'Text', text: /Hatari/ }))?.text).toMatch(/not running/)
  expect(await ui.find({ type: 'Text', text: /REMOTE\.ACC is in neither/ })).toBeDefined()
  await ui.unmount()
})

test('a start with no running event within the bound replies that it is still starting', LIVE, async ($, on) => {
  const clock = mock.clock(on)
  const serve = fakeServe()
  engine(on, { serve })
  await $.session.start(START)
  serve.send(STARTING)
  const reply = cmd($, 'emu start')
  await clock.settle()
  await clock.advance(45000)
  expect(await reply).toMatch(/still starting after 45 s/)
  // it keeps going: running arrives later and the pane says so
  serve.send(RUNNING)
  await clock.settle()
  expect(await cmd($, 'emu start')).toMatch(/already running/)
})

test('a serve left running by an earlier copy of the mod holds the lock: the start says so in the worker\'s words', async ($, on) => {
  mock.clock(on)
  const serve = fakeServe()
  engine(on, { serve })
  await $.session.start(START)
  serve.send(SECOND)
  serve.end(2)
  const text = await cmd($, 'emu start')
  expect(text).toMatch(/did not start: an emulator is already running \(serve pid \d+, run folder \/home\/user\/atari-st\/emu\/run\): stop it first/)
  expect(text).toMatch(/exit 2/)
  // no child is held, so stop asks the worker, which ends the one that runs
  expect(await cmd($, 'emu stop')).toMatch(/emulator stopped/)
})

test('the serve child is held outside the job slot: a disk job starts while the emulator runs, a second start is refused', async ($, on) => {
  mock.clock(on)
  const serve = fakeServe()
  const seen = engine(on, { serve })
  await $.session.start(START)
  await started($, serve)
  expect(await cmd($, 'usb image disk1.img')).toMatch(/usb image started/)
  expect(await cmd($, 'emu start')).toMatch(/already running.*\/atari emu stop/)
  expect(seen.spawned.filter(a => a.some(x => x.endsWith('/emu.py'))).length).toBe(1)
})

test('emu stop asks serve to end, and the pane then says not running', async ($, on) => {
  const clock = mock.clock(on)
  const serve = fakeServe()
  const seen = engine(on, { serve })
  await $.session.start(START)
  await started($, serve)
  const text = await cmd($, 'emu stop')
  expect(lastEmu(seen)).toEqual(['stop'])
  expect(text).toMatch(/emulator stopped/)
  await clock.settle()
  await cmd($, 'view emulator')
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /Hatari/ }))?.text).toMatch(/not running/)
  expect(await ui.find({ type: 'Image' })).toBeUndefined()
  expect(await ui.find({ type: 'Raster' })).toBeUndefined()
  await ui.unmount()
})

test('the general stop verb ends the emulator too', async ($, on) => {
  const clock = mock.clock(on)
  const serve = fakeServe()
  const seen = engine(on, { serve })
  await $.session.start(START)
  await started($, serve)
  const text = await cmd($, 'stop')
  expect(emuCalls(seen).some(a => a[0] === 'stop')).toBe(true)
  expect(text).toMatch(/emulator stopped/)
  await clock.settle()
  expect(await cmd($, 'stop')).toBe('nothing is running')
})

test('a serve that ends by itself leaves the view saying why', async ($, on) => {
  const clock = mock.clock(on)
  const serve = fakeServe()
  engine(on, { serve })
  await $.session.start(START)
  await started($, serve)
  serve.send(...HATARI_DIED)
  serve.end(3)
  await clock.settle()
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /Hatari/ }))?.text).toMatch(/not running: hatari exited/)
  // the stopped event's code is Hatari's own status (-9: killed), not serve's exit (3): the log says which
  expect((await ui.find({ type: 'Text', text: /emulator stopped: hatari exited/ }))?.text).toMatch(/Hatari exit status -9/)
  await ui.unmount()
})

test('session end ends the held emulator', async ($, on) => {
  const clock = mock.clock(on)
  const serve = fakeServe()
  const seen = engine(on, { serve })
  await $.session.start(START)
  await started($, serve)
  await $.session.end({ reason: 'prompt_input_exit', sessionId: 's1', resume: { id: 's1' } } as never)
  await clock.settle()
  expect(emuCalls(seen).some(a => a[0] === 'stop')).toBe(true)
})

test('after a reload the atom that still says running is set to stopped, and the pane never shows a dead emulator running', async ($, on) => {
  mock.clock(on)
  // what an earlier copy of the mod left behind: the store says running, and this copy holds no child
  const seen = engine(on, { serve: fakeServe(), stale: { state: 'running', pid: 77, tos: '1.00', display: 'auto', style: 'braille', at: 1 } })
  await $.session.start(START)
  expect(seen.emulator?.state).toBe('stopped')
  expect(seen.emulator?.reason).toBe('the mod reloaded')
  await cmd($, 'view emulator')
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /Hatari/ }))?.text).toMatch(/not running: the mod reloaded/)
  expect(await ui.find({ type: 'Raster' })).toBeUndefined()
  await ui.unmount()
})

// ---------------------------------------------------------------- frames

test('pixels: each frame is one blit of the file source with its generation, and no state is written', LIVE, async ($, on) => {
  const clock = mock.clock(on)
  const serve = fakeServe()
  const seen = engine(on, { serve, env: { KITTY_WINDOW_ID: '1' } })
  await $.session.start(START)
  await started($, serve)
  await serve.feed(frame(1))
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const image = await ui.find({ type: 'Image' })
  expect(image?.key).toBe('emu-screen')
  expect(image?.props.source).toEqual({ file: `${FRAMES}/screen-320x200.rgb`, format: 'rgb', width: 320, height: 200, generation: 1 })
  expect(image?.props.columns).toBe(108)
  expect(image?.props.rows).toBe(40)
  expect((await ui.find({ type: 'Text', text: /display/ }))?.text).toMatch(/pixels.*KITTY_WINDOW_ID/)

  const sets = seen.sets.length
  const blits = seen.blits.length
  await serve.feed(frame(2), frame(3))
  await serve.feed(frame(4))
  expect(seen.sets.length).toBe(sets)
  // two frames in one piece of output fold to the newer one
  expect(seen.blits.slice(blits)).toEqual([
    { requestId: 'atari-1040st', key: 'emu-screen', source: { file: `${FRAMES}/screen-320x200.rgb`, format: 'rgb', width: 320, height: 200, generation: 3 } },
    { requestId: 'atari-1040st', key: 'emu-screen', source: { file: `${FRAMES}/screen-320x200.rgb`, format: 'rgb', width: 320, height: 200, generation: 4 } },
  ])
  // no frame went to the log
  expect((await cmd($, 'status'))).not.toMatch(/frame/)
  await ui.unmount()
})

test('cells: the Raster shows the newest cell file, the wanted grid is sent once, and frames blit the cells read from the file', LIVE, async ($, on) => {
  const clock = mock.clock(on)
  const serve = fakeServe()
  const seen = engine(on, { serve })
  await $.session.start(START)
  await started($, serve)
  await serve.feed(frame(1))
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  let raster = await ui.find({ type: 'Raster' })
  // the grid serve renders now, until it renders the one the pane wants
  expect(raster?.key).toBe('emu-cells')
  expect(raster?.props.columns).toBe(80)
  expect(raster?.props.rows).toBe(30)
  expect(raster?.props.cells).toBe(cellsFile(80, 30))
  await clock.settle()
  expect(emuCalls(seen).filter(a => a[0] === 'view')).toEqual([['view', '--cols', '108', '--rows', '40', '--style', 'quad']])
  // a redraw that wants the same grid sends nothing more
  await ui.unmount()
  const again = await $.ui.mount({ ...PANE, surface: 'terminal' })
  await clock.settle()
  expect(emuCalls(seen).filter(a => a[0] === 'view').length).toBe(1)

  // serve now renders the wanted grid: the pane redraws at that size, then blits
  await serve.feed(frame(2, 108, 40))
  raster = await again.find({ type: 'Raster' })
  expect(raster?.props.columns).toBe(108)
  expect(raster?.props.rows).toBe(40)
  const sets = seen.sets.length
  const blits = seen.blits.length
  await serve.feed(frame(3, 108, 40))
  expect(seen.sets.length).toBe(sets)
  expect(seen.blits.slice(blits)).toEqual([{ requestId: 'atari-1040st', key: 'emu-cells', cells: cellsFile(108, 40) }])
  expect(seen.reads).toContain(`${FRAMES}/cells-108x40-quad.bin`)
  await again.unmount()
})

test('quad is the default cell style; emu cells quad, braille and half change what the pane asks serve for; a wrong word is refused', LIVE, async ($, on) => {
  const clock = mock.clock(on)
  const serve = fakeServe()
  const seen = engine(on, { serve })
  await $.session.start(START)
  await started($, serve)
  await serve.feed(frame(1))
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  await clock.settle()
  expect(lastEmu(seen)).toEqual(['view', '--cols', '108', '--rows', '40', '--style', 'quad'])
  await ui.unmount()
  for (const [word, says] of [['braille', /cell style: braille \(2 x 4 dots a cell.*dotted/], ['QUAD', /cell style: quad \(2 x 2 solid blocks a cell/], ['half', /cell style: half \(.*coarsest/]] as const) {
    expect(await cmd($, `emu cells ${word}`)).toMatch(says)
    expect(seen.emulator?.style).toBe(word.toLowerCase())
    expect(seen.emulator?.styleSet).toBe(true)
  }
  // the pane asks serve for the style chosen last
  const again = await $.ui.mount({ ...PANE, surface: 'terminal' })
  await clock.settle()
  expect(lastEmu(seen)).toEqual(['view', '--cols', '108', '--rows', '40', '--style', 'half'])
  await again.unmount()
  expect(await cmd($, 'emu cells quad')).toMatch(/cell style: quad/)
  const calls = emuCalls(seen).length
  for (const bad of ['round', 'sextant']) {
    expect(await cmd($, `emu cells ${bad}`)).toMatch(/the style is quad, braille or half/)
  }
  expect(await cmd($, 'emu cells')).toMatch(/needs style\. Usage: \/atari emu cells quad\|braille\|half/)
  expect(await tool($, { action: 'emu_cells', style: 'octant' })).toMatch(/the style is quad, braille or half/)
  expect(seen.emulator?.style).toBe('quad')
  expect(emuCalls(seen).length).toBe(calls)
})

// an emulator value an earlier copy of the mod left in the store: before quad, braille was the default it stored
for (const [stale, want, what] of [
  [{ state: 'stopped', display: 'auto', style: 'half', at: 1 }, 'half', 'half (only ever chosen) still holds'],
  [{ state: 'stopped', display: 'auto', style: 'braille', at: 1 }, 'quad', 'braille never chosen with emu cells becomes quad'],
  [{ state: 'stopped', display: 'auto', style: 'braille', styleSet: true, at: 1 }, 'braille', 'braille chosen with emu cells holds'],
] as const) {
  test(`an emulator value from before quad: ${what}`, LIVE, async ($, on) => {
    const clock = mock.clock(on)
    const serve = fakeServe()
    const seen = engine(on, { serve, stale })
    await $.session.start(START)
    serve.send(STARTING, RUNNING)
    expect(await tool($, { action: 'emu_start' })).toMatch(/emulator running/)
    const argv = seen.spawned.find(x => x.some(y => y.endsWith('/emu.py'))) ?? []
    expect(argv.slice(-2)).toEqual(['--style', want])
    // the pane asks serve for the same style it was started with
    await serve.feed(frame(1))
    const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
    await clock.settle()
    expect(lastEmu(seen)).toEqual(['view', '--cols', '108', '--rows', '40', '--style', want])
    await ui.unmount()
  })
}

test('a blit the Image draws as its alt demotes auto to cells for the session; a blit to nothing mounted changes nothing', LIVE, async ($, on) => {
  const clock = mock.clock(on)
  const serve = fakeServe()
  let deny = 'nothing of this plugin\'s is mounted there'
  const seen = engine(on, { serve, env: { TERM_PROGRAM: 'ghostty' }, blit: () => ({ deny }) })
  await $.session.start(START)
  await started($, serve)
  await serve.feed(frame(1))
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await ui.find({ type: 'Image' })).toBeDefined()
  await serve.feed(frame(2))
  expect(await ui.find({ type: 'Image' })).toBeDefined()
  expect(await ui.find({ type: 'Raster' })).toBeUndefined()

  deny = 'the Image draws its alt here: the terminal draws neither kitty placeholder images (no) nor iTerm2 inline images (no)'
  const sets = seen.sets.length
  await serve.feed(frame(3))
  // the demotion is a redraw, not a state write: no frame writes $.state
  expect(seen.sets.length).toBe(sets)
  expect(await ui.find({ type: 'Image' })).toBeUndefined()
  expect(await ui.find({ type: 'Raster' })).toBeDefined()
  expect((await ui.find({ type: 'Text', text: /display/ }))?.text).toMatch(/cells.*draws its alt/)
  // an explicit choice overrides it
  expect(await cmd($, 'emu display pixels')).toMatch(/display: pixels/)
  expect(await ui.find({ type: 'Image' })).toBeDefined()
  await ui.unmount()
})

test('tmux passthrough off: the documented code demotes too', LIVE, async ($, on) => {
  const clock = mock.clock(on)
  const serve = fakeServe()
  engine(on, { serve, env: { KITTY_WINDOW_ID: '3' }, blit: () => ({ deny: 'tmux holds images back', fix: 'tmux-passthrough' }) })
  await $.session.start(START)
  await started($, serve)
  await serve.feed(frame(1))
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  await serve.feed(frame(2))
  expect(await ui.find({ type: 'Raster' })).toBeDefined()
  expect((await ui.find({ type: 'Text', text: /display/ }))?.text).toMatch(/allow-passthrough/)
  await ui.unmount()
})

test('auto picks cells under tmux and in iTerm2, whose Image draws a file source as its alt', LIVE, async ($, on) => {
  mock.clock(on)
  const serve = fakeServe()
  engine(on, { serve, env: { KITTY_WINDOW_ID: '1', TMUX: '/tmp/tmux-1000/default,1,0', TERM_PROGRAM: 'iTerm.app' } })
  await $.session.start(START)
  await started($, serve)
  await cmd($, 'view emulator')
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /display/ }))?.text).toMatch(/cells.*tmux/)
  await ui.unmount()
})

// ---------------------------------------------------------------- drives: per-drive flags, kept working copies

test('each drive is labelled with its own copy flag, from the worker\'s running and status events', LIVE, async ($, on) => {
  mock.clock(on)
  const serve = fakeServe()
  engine(on, { serve })
  await $.session.start(START)
  serve.send(STARTING)
  serve.send(RUNNING_PROTECTED, FRAME_1, STATUS_FIRST)
  const reply = await cmd($, 'emu start GAME.ST')
  expect(reply).toMatch(/A: \/home\/user\/atari-st\/floppies\/GAME\.ST \(write-protected\), B: empty/)
  // emu insert DATA.ST --drive b --copy: serve's next status event says B: is a working copy, A: still protected
  await serve.feed(STATUS_B_COPY)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const drives = (await ui.findAll({ type: 'Text' })).map(t => t.text ?? '').find(t => /^A: /.test(t))
  expect(drives).toMatch(/^A: \/home\/user\/atari-st\/floppies\/GAME\.ST \(write-protected\)\s+B: \/home\/user\/atari-st\/floppies\/DATA\.ST \(working copy\)$/)
  await ui.unmount()
})

test('emu status names each drive\'s own flag', async ($, on) => {
  mock.clock(on)
  engine(on, { serve: fakeServe(), verb: argv => (argv.includes('status') ? { code: STATUS_MIXED.code, lines: STATUS_MIXED.line } : undefined) })
  await $.session.start(START)
  expect(await cmd($, 'emu status')).toMatch(/A: \/home\/user\/atari-st\/floppies\/GAME\.ST \(write-protected\), B: \/home\/user\/atari-st\/floppies\/DATA\.ST \(working copy\)/)
})

test('a working copy a new --copy would replace is kept, and the replies say where', async ($, on) => {
  mock.clock(on)
  const serve = fakeServe()
  engine(on, { serve, verb: argv => (argv.includes('insert') ? { code: INSERT_KEPT.code, lines: INSERT_KEPT.line } : undefined) })
  await $.session.start(START)
  serve.send(STARTING)
  serve.send(RUNNING_KEPT, FRAME_1, STATUS_FIRST)
  const kept = (JSON.parse(RUNNING_KEPT).kept as string[])[0] ?? ''
  expect(kept).toMatch(/\/emu\/run\/a-copy-\d{8}T\d{6}Z-2\.st$/)
  expect(await cmd($, 'emu start GAME.ST --copy')).toContain(`the earlier working copy was kept as ${kept}`)
  const insertKept = (JSON.parse(INSERT_KEPT.line).kept as string[])[0] ?? ''
  const text = await cmd($, 'emu insert DATA.ST --copy')
  expect(text).toMatch(/drive A: now holds \/home\/user\/atari-st\/floppies\/DATA\.ST \(a working copy, writable: \/home\/user\/atari-st\/emu\/run\/a-copy\.st\)/)
  expect(text).toContain(`the earlier working copy was kept as ${insertKept}`)
})

test('a failed emu.py view and a refused cells blit are shown in the status block, and go when the next one works', LIVE, async ($, on) => {
  const clock = mock.clock(on)
  const serve = fakeServe()
  let deny: string | undefined = 'the cells are not the mounted size'
  engine(on, {
    serve,
    blit: () => (deny ? { deny } : {}),
    // the worker's words when serve does not answer `view` (scripts/emu.py request(): exit 3)
    verb: argv => (argv.includes('view') ? { code: 3, lines: JSON.stringify({ error: 'the emulator did not answer view within 10 s', ev: 'error', t: 1795843197.606 }) } : undefined),
  })
  await $.session.start(START)
  await started($, serve)
  await serve.feed(frame(1))
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  await clock.settle()
  await serve.feed(frame(2))
  const texts = (await ui.findAll({ type: 'Text' })).map(t => t.text ?? '')
  expect(texts.find(t => /did not answer view/.test(t))).toMatch(/emu\.py view 108 x 40 quad.*did not answer view within 10 s/)
  expect(texts.find(t => /not the mounted size/.test(t))).toMatch(/picture not updated: the cells are not the mounted size/)
  deny = undefined
  await serve.feed(frame(3))
  expect(await ui.find({ type: 'Text', text: /not the mounted size/ })).toBeUndefined()
  await ui.unmount()
})

// ---------------------------------------------------------------- the view on every surface

/** The status block every surface shows for the running emulator, read from one findAll. */
async function statusBlock($: Engine, surface: 'terminal' | 'desktop' | 'vscode' | 'mobile') {
  const ui = await $.ui.mount({ ...PANE, surface })
  // one read of the drawing per surface: each find waits on serve's open stream
  const texts = (await ui.findAll({ type: 'Text' })).map(t => t.text ?? '')
  const first = (re: RegExp) => texts.find(t => re.test(t))
  expect(first(/Hatari/)).toMatch(new RegExp(`running \\(pid ${PID}\\)`))
  expect(first(/TOS 1\.00/)).toMatch(/colour monitor.*1 MB/)
  expect(first(/accessory/)).toMatch(/answering.*2\.5 pictures a second/)
  expect(first(/emu\/shots\/shot-/)).toContain(SHOT)
  return { texts, ui }
}

/** Start, one frame and a status event, one screenshot: what the two surface tests look at. */
async function runningWithShot($: Engine, on: On): Promise<void> {
  mock.clock(on)
  const serve = fakeServe()
  engine(on, { serve })
  await $.session.start(START)
  await started($, serve)
  await serve.feed(frame(1), STATUS)
  expect(await tool($, { action: 'emu_shot' })).toContain(SHOT)
}

test('the Emulator view on the terminal: the status block, the picture and the Input', LIVE, async ($, on) => {
  await runningWithShot($, on)
  const { ui } = await statusBlock($, 'terminal')
  expect(await ui.find({ type: 'Raster' })).toBeDefined()
  expect(await ui.find({ type: 'Input' })).toBeDefined()
  await ui.unmount()
})

test('the Emulator view elsewhere: the same status block and a sentence where the picture would be', LIVE, async ($, on) => {
  await runningWithShot($, on)
  for (const surface of ['desktop', 'vscode', 'mobile'] as const) {
    const { texts, ui } = await statusBlock($, surface)
    expect(texts.find(t => /live picture/.test(t))).toMatch(/needs the terminal/)
    await ui.unmount()
  }
})

test('not running: the view says how to start and draws no picture', async ($, on) => {
  mock.clock(on)
  engine(on, { serve: fakeServe() })
  await $.session.start(START)
  expect(await cmd($, 'view emulator')).toBe('pane view: emulator')
  for (const surface of ['terminal', 'desktop'] as const) {
    const ui = await $.ui.mount({ ...PANE, surface })
    expect((await ui.find({ type: 'Text', text: /Hatari/ }))?.text).toMatch(/not running/)
    expect(await ui.find({ type: 'Text', text: /\/atari emu start/ })).toBeDefined()
    expect(await ui.find({ type: 'Raster' })).toBeUndefined()
    expect(await ui.find({ type: 'Image' })).toBeUndefined()
    await ui.unmount()
  }
})

test('the view\'s Input types its text into the ST; the buttons reset and take a shot', LIVE, async ($, on) => {
  const clock = mock.clock(on)
  const serve = fakeServe()
  const seen = engine(on, { serve })
  await $.session.start(START)
  await started($, serve)
  await serve.feed(frame(1))
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Input' }))?.props.placeholder).toMatch(/40 ms a key/)
  await ui.input({ key: 'emu-type', text: 'dir *.*' })
  expect(lastEmu(seen)).toEqual(['type', 'dir *.*'])
  await ui.press({ key: 'emu-reset' })
  expect(lastEmu(seen)).toEqual(['reset'])
  await ui.press({ key: 'emu-shot' })
  expect(lastEmu(seen)).toEqual(['shot'])
  await ui.unmount()
})

// ---------------------------------------------------------------- the USB floppy drive in the emulator

/** a read job that ends with `unread` sectors unread, or one that is never told to end */
const readsDisk = (unread: number) => (argv: string[]) =>
  argv.includes('image') ? { lines: imageJob(imageOut(argv), unread), code: unread === 0 ? 0 : 1 } : undefined

test('emu insert usb: the disk is read, then inserted as a working copy, and the pane goes back to the Emulator view', LIVE, async ($, on) => {
  const clock = mock.clock(on)
  const serve = fakeServe()
  const seen = engine(on, { serve, job: readsDisk(0) })
  await $.session.start(START)
  await started($, serve)
  const reply = await cmd($, 'emu insert usb')
  expect(reply).toMatch(/usb image started/)
  expect(reply).toMatch(/goes into the drive once every sector is read/)
  await clock.settle()
  const file = imageOut(floppyJobs(seen)[0] ?? [])
  expect(file).toMatch(new RegExp(`^${HOME}/floppies/usb-[0-9-]+\\.st$`))
  expect(lastEmu(seen)).toEqual(['insert', file, '--drive', 'a', '--copy'])
  expect(noteTexts(seen).some(t => t.includes('emu insert') && /drive A: now holds/.test(t))).toBe(true)
  // the read put the pane on Floppies; the insert took it back
  expect(seen.views.slice(-2)).toEqual(['floppies', 'emulator'])
})

test('emu insert usb through the tool: any letter case, and the drive asked for', LIVE, async ($, on) => {
  const clock = mock.clock(on)
  const serve = fakeServe()
  const seen = engine(on, { serve, job: readsDisk(0) })
  await $.session.start(START)
  await started($, serve)
  expect(await tool($, { action: 'emu_insert', image: 'USB', drive: 'b' })).toMatch(/usb image started/)
  await clock.settle()
  expect(lastEmu(seen)).toEqual(['insert', imageOut(floppyJobs(seen)[0] ?? []), '--drive', 'b', '--copy'])
})

test('emu insert usb with unread sectors: nothing is inserted, and the note names the image file', LIVE, async ($, on) => {
  const clock = mock.clock(on)
  const serve = fakeServe()
  const seen = engine(on, { serve, job: readsDisk(14) })
  await $.session.start(START)
  await started($, serve)
  await cmd($, 'emu insert usb')
  await clock.settle()
  const file = imageOut(floppyJobs(seen)[0] ?? [])
  expect(emuCalls(seen).some(c => c[0] === 'insert')).toBe(false)
  const warn = seen.log.find(l => l.level === 'warn' && l.text.includes(file) && /nothing was inserted/.test(l.text))
  expect(warn?.text).toMatch(/put it in by hand with \/atari emu insert/)
  // the read put the pane on Floppies and nothing took it back
  expect(seen.views[seen.views.length - 1]).toBe('floppies')
})

test('emu insert usb with no emulator running: refused, no read starts, and the reply names emu start usb', async ($, on) => {
  mock.clock(on)
  const seen = engine(on, { serve: fakeServe(), job: readsDisk(0) })
  await $.session.start(START)
  expect(await cmd($, 'emu insert usb')).toMatch(/not running.*\/atari emu start usb/)
  expect(await tool($, { action: 'emu_insert', image: 'usb' })).toMatch(/not running.*\/atari emu start usb/)
  expect(floppyJobs(seen)).toEqual([])
  expect(emuCalls(seen)).toEqual([])
})

test('a file really named usb is reached as ./usb', async ($, on) => {
  mock.clock(on)
  const seen = engine(on, { serve: fakeServe() })
  await $.session.start(START)
  await cmd($, 'emu insert ./usb')
  expect(lastEmu(seen)).toEqual(['insert', './usb'])
  expect(floppyJobs(seen)).toEqual([])
})

test('emu start usb: the disk is read, then the emulator starts with that file in A: as a working copy', LIVE, async ($, on) => {
  const clock = mock.clock(on)
  const serve = fakeServe()
  const seen = engine(on, { serve, job: readsDisk(0) })
  await $.session.start(START)
  serve.send(STARTING)
  serve.send(RUNNING_KEPT, FRAME_1, STATUS_FIRST)
  const reply = await cmd($, 'emu start usb --mono')
  expect(reply).toMatch(/usb image started/)
  expect(seen.spawned.some(a => a.some(x => x.endsWith('/emu.py')))).toBe(false)
  await clock.settle()
  const file = imageOut(floppyJobs(seen)[0] ?? [])
  const serveArgv = seen.spawned.find(a => a.some(x => x.endsWith('/emu.py'))) ?? []
  expect(serveArgv).toContain('serve')
  expect(serveArgv.slice(serveArgv.indexOf('--image'), serveArgv.indexOf('--image') + 2)).toEqual(['--image', file])
  expect(serveArgv).toContain('--copy')
  expect(serveArgv.slice(serveArgv.indexOf('--monitor'), serveArgv.indexOf('--monitor') + 2)).toEqual(['--monitor', 'mono'])
  // the start's own answer is what the log keeps, as an info note, and nothing warns
  const answer = seen.log.find(l => l.text.startsWith('emu start usb: '))
  expect(answer?.level).toBe('info')
  expect(answer?.text).toMatch(/^emu start usb: emulator running: Hatari pid 23, TOS 1\.00/)
  expect(seen.log.some(l => l.level === 'warn' && /emu start usb/.test(l.text))).toBe(false)
})

test('emu start usb with an unfinished read starts nothing; with an emulator running it is the usual refusal', LIVE, async ($, on) => {
  const clock = mock.clock(on)
  const serve = fakeServe()
  const seen = engine(on, { serve, job: readsDisk(3) })
  await $.session.start(START)
  await cmd($, 'emu start usb')
  await clock.settle()
  expect(seen.spawned.some(a => a.some(x => x.endsWith('/emu.py')))).toBe(false)
  expect(seen.log.some(l => l.level === 'warn' && l.text.includes(imageOut(floppyJobs(seen)[0] ?? [])))).toBe(true)
  await started($, serve)
  const before = floppyJobs(seen).length
  expect(await cmd($, 'emu start usb')).toMatch(/already running.*\/atari emu stop/)
  expect(floppyJobs(seen).length).toBe(before)
})

test('emu eject --to-usb without confirm: refused by the gate, nothing is ejected or written', LIVE, async ($, on) => {
  mock.clock(on)
  const serve = fakeServe()
  const seen = engine(on, { serve })
  await $.session.start(START)
  serve.send(STARTING)
  serve.send(RUNNING_KEPT, FRAME_1, STATUS_FIRST)
  await cmd($, 'emu start GAME.ST --copy')
  const reply = await cmd($, 'emu eject --to-usb')
  expect(reply).toMatch(/replaces everything on the disk in the USB drive.*Nothing was done/)
  expect(await tool($, { action: 'emu_eject', tousb: true })).toMatch(/Nothing was done/)
  expect(emuCalls(seen).some(c => c[0] === 'eject')).toBe(false)
  expect(floppyJobs(seen)).toEqual([])
})

test('emu eject --to-usb --yes with a working copy: the disk is ejected, then the working copy is written to the USB disk', LIVE, async ($, on) => {
  const clock = mock.clock(on)
  const serve = fakeServe()
  const seen = engine(on, {
    serve, verb: argv => (argv.includes('status') ? { code: 0, lines: STATUS_COPY } : undefined),
    job: argv => (argv.includes('write') ? { lines: writeJob(argv[argv.indexOf('write') + 1] ?? ''), code: 0 } : undefined),
  })
  await $.session.start(START)
  serve.send(STARTING)
  serve.send(RUNNING_KEPT, FRAME_1, STATUS_FIRST)
  await cmd($, 'emu start GAME.ST --copy')
  const reply = await cmd($, 'emu eject --to-usb --yes')
  await clock.settle()
  expect(lastEmu(seen)).toEqual(['eject', '--drive', 'a'])
  const job = floppyJobs(seen)[0] ?? []
  expect(job.slice(job.indexOf('write'))).toEqual(['write', `${RUN}/a-copy.st`, '--yes'])
  // the eject was asked for before the write job was started
  expect(seen.order).toEqual(['eject', 'write job'])
  // the reply carries both answers, the eject first
  expect(reply).toMatch(/drive A: is empty/)
  expect(reply).toMatch(/usb write started: writing .*a-copy\.st to the disk in the USB drive/)
  expect(reply.indexOf('drive A: is empty')).toBeLessThan(reply.indexOf('usb write started'))
})

const gateOf = () => { let open = () => {}; const wait = new Promise<void>(r => { open = r }); return { wait, open } }

test('emu insert usb: a read that is stopped inserts nothing, and the warning names the file and the by-hand command', LIVE, async ($, on) => {
  const clock = mock.clock(on)
  const serve = fakeServe()
  const hold = gateOf()
  const seen = engine(on, { serve, job: argv => (argv.includes('image') ? { lines: [], code: 0, hold: hold.wait } : undefined) })
  await $.session.start(START)
  await started($, serve)
  await cmd($, 'emu insert usb')
  // the general stop ends the read, and the emulator with it; the read then ends as stopped
  expect(await cmd($, 'stop')).toMatch(/usb image: stop requested/)
  hold.open()
  await clock.settle()
  const file = imageOut(floppyJobs(seen)[0] ?? [])
  expect(seen.log.some(l => l.level === 'warn' && l.text.includes(file) && /was stopped.*nothing was inserted.*\/atari emu insert /.test(l.text))).toBe(true)
  expect(emuCalls(seen).some(c => c[0] === 'insert')).toBe(false)
})

test('emu insert usb: a read that ends with an error inserts nothing, and the warning names the file and the error', LIVE, async ($, on) => {
  const clock = mock.clock(on)
  const serve = fakeServe()
  const seen = engine(on, {
    serve, job: argv => (argv.includes('image')
      ? { lines: [JSON.stringify({ ev: 'image_error', out: imageOut(argv), reason: 'cannot write the image: disk full' })], code: 3 } : undefined),
  })
  await $.session.start(START)
  await started($, serve)
  await cmd($, 'emu insert usb')
  await clock.settle()
  const file = imageOut(floppyJobs(seen)[0] ?? [])
  expect(seen.log.some(l => l.level === 'warn' && l.text.includes(file) && /failed: cannot write the image: disk full.*nothing was inserted/.test(l.text))).toBe(true)
  expect(emuCalls(seen).some(c => c[0] === 'insert')).toBe(false)
})

test('emu insert usb: an insert that fails after the read is a warning naming the file and the by-hand command', LIVE, async ($, on) => {
  const clock = mock.clock(on)
  const serve = fakeServe()
  const seen = engine(on, { serve, job: readsDisk(0), verb: argv => (argv.includes('insert') ? { code: VERBS.not_running_key.code, lines: VERBS.not_running_key.line } : undefined) })
  await $.session.start(START)
  await started($, serve)
  await cmd($, 'emu insert usb')
  await clock.settle()
  const file = imageOut(floppyJobs(seen)[0] ?? [])
  const warn = seen.log.find(l => l.level === 'warn' && /the insert failed/.test(l.text))
  expect(warn?.text).toContain(`put it in by hand with /atari emu insert ${file}`)
  expect(warn?.text).toMatch(/no emulator is running/)
  expect(seen.views[seen.views.length - 1]).toBe('floppies')
})

test('emu start usb: a start that is refused after the read (an emulator started meanwhile) is a warning naming the file', LIVE, async ($, on) => {
  const clock = mock.clock(on)
  const serve = fakeServe()
  const hold = gateOf()
  const seen = engine(on, { serve, job: argv => (argv.includes('image') ? { lines: imageJob(imageOut(argv), 0), code: 0, hold: hold.wait } : undefined) })
  await $.session.start(START)
  expect(await cmd($, 'emu start usb')).toMatch(/usb image started/)
  await started($, serve)
  hold.open()
  await clock.settle()
  const file = imageOut(floppyJobs(seen)[0] ?? [])
  const warn = seen.log.find(l => l.level === 'warn' && /emu start usb/.test(l.text))
  expect(warn?.text).toMatch(/already running/)
  expect(warn?.text).toContain(`/atari emu start ${file} --copy`)
})

test('emu eject --to-usb --yes: an eject that fails starts no write job and the reply says so', LIVE, async ($, on) => {
  mock.clock(on)
  const serve = fakeServe()
  const seen = engine(on, {
    serve, verb: argv => (argv.includes('status') ? { code: 0, lines: STATUS_COPY } : argv.includes('eject') ? { code: VERBS.eject_a_empty.code, lines: VERBS.eject_a_empty.line } : undefined),
  })
  await $.session.start(START)
  await started($, serve)
  const reply = await cmd($, 'emu eject --to-usb --yes')
  expect(reply).toMatch(/drive A: is empty/)
  expect(reply).toMatch(/the eject failed: no write was started and nothing was written to the USB drive/)
  expect(seen.order).toEqual(['eject'])
  expect(floppyJobs(seen)).toEqual([])
})

test('emu eject --to-usb --yes: a status call that fails is not reported as a stopped emulator', LIVE, async ($, on) => {
  mock.clock(on)
  const serve = fakeServe()
  const seen = engine(on, { serve, verb: argv => (argv.includes('status') ? { code: 3, lines: JSON.stringify({ ev: 'error', error: 'serve did not answer within 30 s' }) } : undefined) })
  await $.session.start(START)
  await started($, serve)
  const reply = await cmd($, 'emu eject --to-usb --yes')
  expect(reply).toMatch(/the status call failed \(.*serve did not answer within 30 s\).*nothing was ejected/)
  expect(reply).not.toMatch(/is not running/)
  expect(seen.order).toEqual([])
})

test('emu eject --to-usb --yes: when the write cannot start, the reply says the disk was ejected, nothing was written, and where the working copy is', LIVE, async ($, on) => {
  mock.clock(on)
  const serve = fakeServe()
  const seen = engine(on, { serve, noProbe: true, verb: argv => (argv.includes('status') ? { code: 0, lines: STATUS_COPY } : undefined) })
  await $.session.start(START)
  await started($, serve)
  const reply = await cmd($, 'emu eject --to-usb --yes')
  expect(seen.order).toEqual(['eject'])
  expect(reply).toMatch(/drive A: is empty/)
  expect(reply).toMatch(/the disk was ejected, but nothing was written to the USB drive \(.*\)\. The working copy is kept at /)
  expect(reply).toContain(`${RUN}/a-copy.st`)
})

test('emu eject --to-usb --yes with a write-protected disk: refused, nothing is ejected and nothing is written', LIVE, async ($, on) => {
  mock.clock(on)
  const serve = fakeServe()
  const seen = engine(on, { serve, verb: argv => (argv.includes('status') ? { code: STATUS_MIXED.code, lines: STATUS_MIXED.line } : undefined) })
  await $.session.start(START)
  serve.send(STARTING)
  serve.send(RUNNING_PROTECTED, FRAME_1, STATUS_FIRST)
  await cmd($, 'emu start GAME.ST')
  const reply = await cmd($, 'emu eject --to-usb --yes')
  expect(reply).toMatch(/drive A: holds no writable working copy.*nothing was ejected/)
  expect(emuCalls(seen).some(c => c[0] === 'eject')).toBe(false)
  expect(floppyJobs(seen)).toEqual([])
})

test('emu eject --to-usb --yes while a disk job holds the slot: refused before anything is ejected', LIVE, async ($, on) => {
  mock.clock(on)
  const serve = fakeServe()
  const seen = engine(on, { serve })
  await $.session.start(START)
  serve.send(STARTING)
  serve.send(RUNNING_KEPT, FRAME_1, STATUS_FIRST)
  await cmd($, 'emu start GAME.ST --copy')
  expect(await cmd($, 'usb image disk1.img')).toMatch(/usb image started/)
  expect(await cmd($, 'emu eject --to-usb --yes')).toMatch(/is running; wait for it.*nothing was ejected/)
  expect(emuCalls(seen).some(c => c[0] === 'eject')).toBe(false)
})

test('plain emu eject never touches the USB drive', async ($, on) => {
  mock.clock(on)
  const seen = engine(on, { serve: fakeServe() })
  await $.session.start(START)
  await cmd($, 'emu eject --drive b')
  expect(lastEmu(seen)).toEqual(['eject', '--drive', 'b'])
  expect(floppyJobs(seen)).toEqual([])
})

test('the Emulator view with no USB report says it is not probed yet', LIVE, async ($, on) => {
  mock.clock(on)
  const serve = fakeServe()
  engine(on, { serve, noProbe: true })
  await $.session.start(START)
  await started($, serve)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /^USB drive/ }))?.text).toMatch(/not probed yet/)
  await ui.unmount()
})

test('the Emulator view shows the media report the session-start probe stored; its button reads the disk into the emulator', LIVE, async ($, on) => {
  const clock = mock.clock(on)
  const serve = fakeServe()
  const seen = engine(on, { serve, job: readsDisk(0) })
  await $.session.start(START)
  await started($, serve)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /^USB drive/ }))?.text).toMatch(/2HD 1440 KiB/)
  await ui.press({ key: 'emu-usb' })
  await clock.settle()
  expect(floppyJobs(seen).length).toBe(1)
  expect(lastEmu(seen)).toEqual(['insert', imageOut(floppyJobs(seen)[0] ?? []), '--drive', 'a', '--copy'])
  await ui.unmount()
})

// ---------------------------------------------------------------- the short verbs

test('every emu verb builds its worker argv; the command and the tool agree', async ($, on) => {
  mock.clock(on)
  const seen = engine(on, { serve: fakeServe() })
  await $.session.start(START)
  const calls: [string, Record<string, unknown>, string[]][] = [
    ['emu status', { action: 'emu_status' }, ['status']],
    ['emu', { action: 'emu_status' }, ['status']],
    ['emu shot', { action: 'emu_shot' }, ['shot']],
    ['emu shot --out /tmp/s.png', { action: 'emu_shot', out: '/tmp/s.png' }, ['shot', '--out', '/tmp/s.png']],
    ['emu key 1e down', { action: 'emu_key', scancode: '1e', edge: 'down' }, ['key', '1E', 'd']],
    ['emu key 2A up', { action: 'emu_key', scancode: '2A', edge: 'up' }, ['key', '2A', 'u']],
    ['emu tap 1C', { action: 'emu_tap', scancode: '1C' }, ['tap', '1C']],
    ['emu tap 1e sc', { action: 'emu_tap', scancode: '1e', mods: 'sc' }, ['tap', '1E', '--mods', 'sc']],
    ['emu type "Hello  ST!"', { action: 'emu_type', text: 'Hello  ST!' }, ['type', 'Hello  ST!']],
    ['emu move 10 20', { action: 'emu_move', x: 10, y: 20 }, ['move', '10', '20']],
    ['emu click 83 106', { action: 'emu_click', x: 83, y: 106 }, ['click', '83', '106', '--button', 'left']],
    ['emu click 1 2 --button right', { action: 'emu_click', x: 1, y: 2, button: 'right' }, ['click', '1', '2', '--button', 'right']],
    ['emu dclick 8 9', { action: 'emu_dclick', x: 8, y: 9 }, ['dclick', '8', '9']],
    ['emu drag 1 2 3 4', { action: 'emu_drag', x: 1, y: 2, x2: 3, y2: 4 }, ['drag', '1', '2', '3', '4']],
    ['emu insert GAME.ST', { action: 'emu_insert', image: 'GAME.ST' }, ['insert', GAME]],
    ['emu insert /tmp/B.MSA --drive b --copy', { action: 'emu_insert', image: '/tmp/B.MSA', drive: 'b', copy: true }, ['insert', '/tmp/B.MSA', '--drive', 'b', '--copy']],
    ['emu eject', { action: 'emu_eject' }, ['eject']],
    ['emu eject --drive b', { action: 'emu_eject', drive: 'b' }, ['eject', '--drive', 'b']],
    ['emu reset', { action: 'emu_reset' }, ['reset']],
    ['emu reset --cold', { action: 'emu_reset', cold: true }, ['reset', '--cold']],
  ]
  for (const [line, input, args] of calls) {
    await cmd($, line)
    expect(lastEmu(seen)).toEqual(args)
    await tool($, input)
    expect(lastEmu(seen)).toEqual(args)
  }
  // every call ran as emu.py with no --host, as a plain process run (no job slot)
  expect(seen.ran.filter(a => a.some(x => x.endsWith('/emu.py'))).every(a => !a.includes('--host'))).toBe(true)
  expect(seen.spawned.length).toBe(0)
})

test('the short verbs answer in words', async ($, on) => {
  mock.clock(on)
  engine(on, {
    serve: fakeServe(),
    // the click as a floppy-booted emulator answers it
    verb: argv => (argv.includes('click') ? { code: VERBS.click_floppy.code, lines: VERBS.click_floppy.line } : undefined),
  })
  await $.session.start(START)
  expect(await cmd($, 'emu status')).toMatch(new RegExp(`emulator running: Hatari pid ${PID}.*accessory answering`))
  expect(await cmd($, 'emu tap 1C')).toMatch(/sent 1 key event/)
  expect(await cmd($, 'emu move 83 106')).toMatch(/mouse at 83, 106/)
  expect(await cmd($, 'emu shot')).toContain(`screenshot PNG: ${SHOT} (320 x 200`)
  expect(await cmd($, 'emu insert GAME.ST')).toMatch(/drive A: now holds \/home\/user\/atari-st\/floppies\/GAME\.ST \(write-protected\)/)
  expect(await cmd($, 'emu eject')).toMatch(/drive A: is empty \(took out \/home\/user\/atari-st\/floppies\/GAME\.ST\)/)
  expect(await cmd($, 'emu click 1 2')).toMatch(/mouse verbs need REMOTE\.ACC/)
  // REMOTE.ACC refuses a point off the screen: its ACK names the command and the reason as [index, word]
  expect(await cmd($, 'emu move 999 999')).toMatch(/mouse refused: command 1: range/)
})

test('a short verb with no emulator says so, with the worker\'s words', async ($, on) => {
  mock.clock(on)
  engine(on, { serve: fakeServe(), verb: argv => (argv.includes('key') ? { code: VERBS.not_running_key.code, lines: VERBS.not_running_key.line } : undefined) })
  await $.session.start(START)
  expect(await cmd($, 'emu key 1e down')).toMatch(/no emulator is running/)
})

test('the emu tool rejects bad coordinates, keys, modifiers, buttons, drives and modes before any process', async ($, on) => {
  mock.clock(on)
  const seen = engine(on, { serve: fakeServe() })
  await $.session.start(START)
  const before = emuCalls(seen).length
  const invalid = [
    [{ action: 'emu_move', x: -1, y: 0 }, /non-negative integer/],
    [{ action: 'emu_drag', x: 0, y: 1, x2: 2, y2: 1.5 }, /non-negative integer/],
    [{ action: 'emu_key', scancode: '0x01', edge: 'down' }, /hex digits/],
    [{ action: 'emu_key', scancode: '1E', edge: 'hold' }, /down or up/],
    [{ action: 'emu_tap', scancode: '1E', mods: 'sx' }, /letters s, c and a/],
    [{ action: 'emu_click', x: 10, y: 20, button: 'middle' }, /left or right/],
    [{ action: 'emu_type', text: '' }, /needs text/],
    [{ action: 'emu_insert', image: 'GAME.ST', drive: 'c' }, /drive is a or b/],
    [{ action: 'emu_eject', drive: 'c' }, /drive is a or b/],
    [{ action: 'emu_display', display: 'sixel' }, /auto, pixels or cells/],
  ] as const
  for (const [input, message] of invalid) expect(await tool($, input)).toMatch(message)
  expect(emuCalls(seen).length).toBe(before)
})

// The engine's words for an unasked open under its floor (debug log of Claude Code 2.1.332, a 122-column terminal, 2026-11-29).
const WAITS = 'unasked below 144 columns (122 now): placed when the person opens it, or when the terminal is widened to 144 columns'

test('view and emu start open the pane; a pane the engine keeps off screen is named in the reply, with the way to open it', async ($, on) => {
  mock.clock(on)
  const serve = fakeServe()
  let placed = true
  const seen = engine(on, { serve, open: () => placed ? { isPlaced: true } : { isPlaced: false, reason: WAITS } })
  await $.session.start(START)
  const atStart = seen.opens
  // seated: the reply is the plain one
  expect(await cmd($, 'view emulator')).toBe('pane view: emulator')
  expect(seen.opens).toBe(atStart + 1)
  // kept off screen (the tool on a narrow terminal): the reply says so in the engine's words
  placed = false
  expect(await tool($, { action: 'view', view: 'studio' })).toBe(`pane view: studio\nThe Atari 1040ST pane is not on screen: ${WAITS}. /atari opens it.`)
  expect(seen.opens).toBe(atStart + 2)
  serve.send(STARTING, RUNNING)
  const text = await tool($, { action: 'emu_start' })
  expect(text).toMatch(/emulator running/)
  expect(text.endsWith(`\nThe Atari 1040ST pane is not on screen: ${WAITS}. /atari opens it.`)).toBe(true)
  expect(seen.opens).toBe(atStart + 3)
  // the bare command never claims an open the engine did not make
  const bare = await cmd($, '')
  expect(bare).toMatch(new RegExp(`^Atari 1040ST pane not on screen: ${WAITS.replace(/[()]/g, '\\$&')}\\.\\n`))
  expect(bare).not.toContain('pane opened')
  placed = true
  expect(await cmd($, '')).toMatch(/^Atari 1040ST pane opened\.\n/)
})

test('a start that fails says nothing about the pane, and a run with no surface gets no pane note', async ($, on) => {
  mock.clock(on)
  const serve = fakeServe()
  let reason = WAITS
  engine(on, { serve, open: () => ({ isPlaced: false, reason }) })
  await $.session.start(START)
  expect(await tool($, { action: 'emu_start', mem: 3 })).not.toContain('not on screen')
  // `no-surface` is the engine's word where nothing draws panes at all (claude -p): there is no screen to be on
  reason = 'no-surface: no page is attached'
  expect(await tool($, { action: 'view', view: 'rig' })).toBe('pane view: rig')
})

test('help and the view verb know the emulator', async ($, on) => {
  mock.clock(on)
  engine(on, { serve: fakeServe() })
  await $.session.start(START)
  const help = await cmd($, 'help emu')
  for (const verb of ['status', 'start', 'stop', 'shot', 'key', 'tap', 'type', 'move', 'click', 'dclick', 'drag', 'insert', 'eject', 'reset', 'display', 'cells']) {
    expect(help).toContain(`/atari emu ${verb}`)
  }
  expect(await cmd($, 'help emulator')).toContain('/atari emu start')
  // the worker paces keys 40 ms apart (Hatari 2.6.1 drops fifo writes closer than that)
  // where the working copies and C: / D: live, and that they are kept
  expect(help).toMatch(/emu\/run\/a-copy\.st.*kept after a stop/)
  expect(help).toMatch(/kept as a-copy-<UTC time>\.st/)
  expect(help).toMatch(/emu\/run\/hd\/C and hd\/D and keep what the ST saves/)
  expect(help).toContain('40 ms a key')
  expect(help).not.toContain('20 ms')
  expect(await cmd($, 'emulator')).toMatch(/emulator running/)
  expect(await cmd($, 'view nowhere')).toMatch(/view is one of studio, floppies, card, library, rig, emulator/)
})

// ---------------------------------------------------------------- the emulated cartridge and the target

// Printed by the real scripts/emu.py serve --cart devops, and by card.py against its HTTP interface (2026-11-30,
// Hatari 2.6.1, TOS 1.00, the DevOps v1.1.0 cartridge image; /data/retro/build/sidecart-emu/task6/capture.py, run with
// the argv and environment the mod builds, under an ATARI_HOME and picture folder of its own). ATARI_HOME and the
// picture folder are rewritten as above; the CART_* lines of one serve run share its address.
const CART_STARTING = "{\"state\": \"starting\", \"tos\": \"1.00\", \"rom\": \"/home/user/atari-st/roms/tos100-own-1040st-20261025.img\", \"monitor\": \"color\", \"mem\": 1, \"boot\": \"floppy\", \"a\": null, \"b\": null, \"copy\": false, \"fps\": 10, \"cols\": 80, \"rows\": 30, \"style\": \"quad\", \"run\": \"/home/user/atari-st/emu/run\", \"frames\": \"/dev/shm/atari-emu-1000\", \"tools\": null, \"ev\": \"emu\", \"t\": 1796075439.142}"
const CART_RUNNING = "{\"state\": \"running\", \"pid\": 13, \"tos\": \"1.00\", \"rom\": \"/home/user/atari-st/roms/tos100-own-1040st-20261025.img\", \"rom_crc\": \"d331af30\", \"monitor\": \"color\", \"mem\": 1, \"boot\": \"floppy\", \"a\": null, \"b\": null, \"copy\": false, \"run\": \"/home/user/atari-st/emu/run\", \"frames\": \"/dev/shm/atari-emu-1000\", \"fps\": 10, \"a_mounted\": \"/home/user/atari-st/emu/run/a-blank.st\", \"b_mounted\": null, \"a_blank\": true, \"a_copy\": null, \"b_copy\": null, \"cart\": {\"app\": \"devops\", \"version\": \"1.1.0\", \"mode\": \"setup\", \"card\": \"/home/user/atari-st/emu/card\", \"latency_ms\": 0, \"muted\": [], \"commands\": 0, \"not_emulated\": [\"Booster\", \"File Manager\", \"Drives Emulator\", \"debug window\", \"terminal (Esc)\", \"setup key o (GEMDRIVE folder)\", \"setup key d (drive letter)\", \"setup key r (reloc)\", \"setup key t (memtop)\"], \"api\": \"127.0.0.1:44575\"}, \"ev\": \"emu\", \"t\": 1796075439.381}"
const CART_FRAME = "{\"n\": 1, \"w\": 320, \"h\": 200, \"rez\": 0, \"rgb\": \"/dev/shm/atari-emu-1000/screen-320x200.rgb\", \"cols\": 80, \"rows\": 30, \"style\": \"quad\", \"cells\": \"/dev/shm/atari-emu-1000/cells-80x30-quad.bin\", \"ev\": \"frame\", \"t\": 1796075439.382}"
const CART_STATUS = "{\"state\": \"status\", \"fps\": 0.5, \"accessory\": \"off\", \"a\": null, \"b\": null, \"a_copy\": null, \"b_copy\": null, \"cart\": {\"app\": \"devops\", \"version\": \"1.1.0\", \"mode\": \"setup\", \"card\": \"/home/user/atari-st/emu/card\", \"latency_ms\": 0, \"muted\": [], \"commands\": 0, \"not_emulated\": [\"Booster\", \"File Manager\", \"Drives Emulator\", \"debug window\", \"terminal (Esc)\", \"setup key o (GEMDRIVE folder)\", \"setup key d (drive letter)\", \"setup key r (reloc)\", \"setup key t (memtop)\"], \"api\": \"127.0.0.1:44575\"}, \"fps_cap\": 8, \"why\": \"decoding and drawing one picture takes 57 ms for this screen and cell grid, so at most 8 pictures a second\", \"ev\": \"emu\", \"t\": 1796075439.382}"
/** `emu.py status` of that run, once the ST's HELLO was in */
const CART_STATUS_VERB = "{\"running\": true, \"state\": \"running\", \"serve_pid\": 10, \"pid\": 13, \"tos\": \"1.00\", \"rom\": \"/home/user/atari-st/roms/tos100-own-1040st-20261025.img\", \"rom_crc\": \"d331af30\", \"monitor\": \"color\", \"mem\": 1, \"boot\": \"floppy\", \"copy\": false, \"run\": \"/home/user/atari-st/emu/run\", \"frames\": \"/dev/shm/atari-emu-1000\", \"accessory\": \"off\", \"fps\": 1.0, \"fps_max\": 10, \"n\": 6, \"cols\": 80, \"rows\": 30, \"style\": \"quad\", \"a\": null, \"a_mounted\": \"/home/user/atari-st/emu/run/a-blank.st\", \"a_copy\": null, \"b\": null, \"b_mounted\": null, \"b_copy\": null, \"a_blank\": true, \"w\": 320, \"h\": 200, \"rez\": 0, \"speed\": 1.0, \"speed_run\": 0.8768, \"speed_run_s\": 4.094, \"speed_run_emulated_s\": 3.59, \"render_ms\": {\"0\": 25.9}, \"resent\": 0, \"cart\": {\"app\": \"devops\", \"version\": \"1.1.0\", \"mode\": \"setup\", \"card\": \"/home/user/atari-st/emu/card\", \"latency_ms\": 0, \"muted\": [], \"commands\": 1, \"not_emulated\": [\"Booster\", \"File Manager\", \"Drives Emulator\", \"debug window\", \"terminal (Esc)\", \"setup key o (GEMDRIVE folder)\", \"setup key d (drive letter)\", \"setup key r (reloc)\", \"setup key t (memtop)\"], \"api\": \"127.0.0.1:44575\"}, \"ev\": \"emu_status\", \"t\": 1796075443.599}"
/** sidecart.py status against that run's interface: the runner idle */
const CART_SIDECART = "{\"ok\": true, \"host\": \"127.0.0.1:44575\", \"ip\": null, \"version\": \"v1.1.0\", \"uptime_s\": 4, \"wifi\": null, \"heap_free\": null, \"crash_count\": null, \"volume\": {\"total_b\": 999450574848, \"free_b\": 281986019328, \"fs\": \"UNKNOWN\", \"error\": null}, \"runner\": {\"active\": false, \"busy\": false, \"cwd\": \"\", \"last_command\": null, \"last_path\": null, \"last_exit_code\": null}, \"debug\": {\"ring_used\": 0, \"bytes_dropped\": 0, \"usbcdc_attached\": false}, \"ev\": \"sidecart\", \"t\": 1796075444.097}"
/** another run: G pressed at the setup screen (emu.py tap 22) moves the cartridge's mode to gemdrive */
const CART_RUNNING_G = "{\"state\": \"running\", \"pid\": 51, \"tos\": \"1.00\", \"rom\": \"/home/user/atari-st/roms/tos100-own-1040st-20261025.img\", \"rom_crc\": \"d331af30\", \"monitor\": \"color\", \"mem\": 1, \"boot\": \"floppy\", \"a\": null, \"b\": null, \"copy\": false, \"run\": \"/home/user/atari-st/emu/run\", \"frames\": \"/dev/shm/atari-emu-1000\", \"fps\": 10, \"a_mounted\": \"/home/user/atari-st/emu/run/a-blank.st\", \"b_mounted\": null, \"a_blank\": true, \"a_copy\": null, \"b_copy\": null, \"cart\": {\"app\": \"devops\", \"version\": \"1.1.0\", \"mode\": \"setup\", \"card\": \"/home/user/atari-st/emu/card\", \"latency_ms\": 0, \"muted\": [], \"commands\": 0, \"not_emulated\": [\"Booster\", \"File Manager\", \"Drives Emulator\", \"debug window\", \"terminal (Esc)\", \"setup key o (GEMDRIVE folder)\", \"setup key d (drive letter)\", \"setup key r (reloc)\", \"setup key t (memtop)\"], \"api\": \"127.0.0.1:41619\"}, \"ev\": \"emu\", \"t\": 1796075451.123}"
const CART_STATUS_GEM = "{\"state\": \"status\", \"fps\": 0.5, \"accessory\": \"off\", \"a\": null, \"b\": null, \"a_copy\": null, \"b_copy\": null, \"cart\": {\"app\": \"devops\", \"version\": \"1.1.0\", \"mode\": \"gemdrive\", \"card\": \"/home/user/atari-st/emu/card\", \"latency_ms\": 0, \"muted\": [], \"commands\": 4, \"not_emulated\": [\"Booster\", \"File Manager\", \"Drives Emulator\", \"debug window\", \"terminal (Esc)\", \"setup key o (GEMDRIVE folder)\", \"setup key d (drive letter)\", \"setup key r (reloc)\", \"setup key t (memtop)\"], \"api\": \"127.0.0.1:41619\"}, \"speed\": 0.74, \"ev\": \"emu\", \"t\": 1796075455.181}"
/** card.py ls / against that run, the card folder holding a file and a folder */
const CART_LS = "{\"path\": \"/\", \"entries\": [{\"name\": \"README.TXT\", \"size\": 14, \"is_dir\": false}, {\"name\": \"TOOLS\", \"size\": 0, \"is_dir\": true}], \"mode\": \"devops\", \"ev\": \"listing\", \"t\": 1796075455.379}"
/** another run, started with --cart-latency 250 --cart-mute 40 */
const CART_RUNNING_LM = "{\"state\": \"running\", \"pid\": 32, \"tos\": \"1.00\", \"rom\": \"/home/user/atari-st/roms/tos100-own-1040st-20261025.img\", \"rom_crc\": \"d331af30\", \"monitor\": \"color\", \"mem\": 1, \"boot\": \"floppy\", \"a\": null, \"b\": null, \"copy\": false, \"run\": \"/home/user/atari-st/emu/run\", \"frames\": \"/dev/shm/atari-emu-1000\", \"fps\": 10, \"a_mounted\": \"/home/user/atari-st/emu/run/a-blank.st\", \"b_mounted\": null, \"a_blank\": true, \"a_copy\": null, \"b_copy\": null, \"cart\": {\"app\": \"devops\", \"version\": \"1.1.0\", \"mode\": \"setup\", \"card\": \"/home/user/atari-st/emu/card\", \"latency_ms\": 250, \"muted\": [40], \"commands\": 0, \"not_emulated\": [\"Booster\", \"File Manager\", \"Drives Emulator\", \"debug window\", \"terminal (Esc)\", \"setup key o (GEMDRIVE folder)\", \"setup key d (drive letter)\", \"setup key r (reloc)\", \"setup key t (memtop)\"], \"api\": \"127.0.0.1:35977\"}, \"ev\": \"emu\", \"t\": 1796075445.052}"
/** serve --cart devops with no cartridge image installed: one error line, exit 5 */
const NO_ROM = "{\"error\": \"cannot read the cartridge image /home/user/atari-st/cart/devops.rom: No such file or directory (install the cartridge image with: cartemu.py rom --from FILE)\", \"ev\": \"error\", \"t\": 1796075438.624}"


const API = '127.0.0.1:44575'
/** The cartridge address of the mod's configuration in these tests: its default. No test holds a real device's address. */
const REAL = 'sidecart.local'
const re = (text: string) => new RegExp(text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'))
// The test runner's own timer (the engine's clock is mocked, this one is not); the mod's d.ts declares no DOM or Node timers.
declare const setTimeout: (f: () => void, ms: number) => unknown
/** Wait on real time (the kit ends serve's stream after 10 s of wall time, and each settle costs about a second of it). */
async function waitFor(pred: () => boolean, ms = 3000): Promise<boolean> {
  for (let t = 0; t < ms; t += 10) {
    if (pred()) return true
    await new Promise<void>(r => setTimeout(r, 10))
  }
  return pred()
}
const ticks = async (k = 10) => { for (let i = 0; i < k; i++) await new Promise<void>(r => setTimeout(r, 5)) }

/** Start an emulator with the emulated cartridge, serve answering at once as it printed. */
async function startedCart($: Engine, serve: Serve, args = 'emu start --cart devops'): Promise<string> {
  serve.send(CART_STARTING)
  serve.send(CART_RUNNING, CART_FRAME, CART_STATUS)
  return cmd($, args)
}

type Hit = { script: string; host: string | undefined; env: string | undefined }
/** The networked workers run or spawned since `from`: script, --host and SIDECART_HOST. */
function hostsSince(seen: Seen, from: number): Hit[] {
  return seen.calls.slice(from).filter(c => c.argv.includes('--host')).map(c => ({
    script: (c.argv.find(a => a.endsWith('.py')) ?? '').split('/').pop() ?? '', host: c.argv[c.argv.indexOf('--host') + 1], env: c.env.SIDECART_HOST,
  }))
}
/** What went anywhere but `want` (an empty list passes), or that nothing networked ran at all. */
function offTarget(what: string, hosts: Hit[], want: string): string[] {
  if (hosts.length === 0) return [`${what}: no networked worker ran`]
  return hosts.filter(h => h.host !== want || h.env !== want).map(h => `${what}: ${h.script} --host ${String(h.host)}, SIDECART_HOST ${String(h.env)}`)
}

/** Each verb under the target: the worker calls it made that did not go to `want`. */
async function routes($: Engine, seen: Seen, verbs: string[], want: string, detached = false): Promise<string[]> {
  const wrong: string[] = []
  for (const verb of verbs) {
    const from = seen.calls.length
    const reply = await cmd($, verb)
    // a disk job goes on detached: wait for what it runs after its child (the runner's status)
    if (detached) await waitFor(() => hostsSince(seen, from).length >= 2)
    wrong.push(...offTarget(`${verb} (${reply.slice(0, 120)})`, hostsSince(seen, from), want))
  }
  return wrong
}

/** Session, an emulated cartridge, and the target on it. */
async function underEmu($: Engine, on: On, rig: Omit<Rig, 'serve'> = {}) {
  const clock = mock.clock(on)
  const serve = fakeServe()
  const seen = engine(on, { serve, ...rig })
  await $.session.start(START)
  await startedCart($, serve)
  const said = await cmd($, 'target emu')
  return { clock, serve, seen, said }
}

/** every job a test spawns ends at once with no lines */
const quick = () => ({ lines: [] as string[], code: 0 })

test('emu start --cart devops hands serve the cartridge options and never the hd boot; the tool takes cart, latency and mute', async ($, on) => {
  mock.clock(on)
  const serve = fakeServe()
  const seen = engine(on, { serve })
  await $.session.start(START)
  serve.send(CART_STARTING)
  serve.send(CART_RUNNING, CART_FRAME, CART_STATUS)
  const text = await cmd($, 'emu start --cart devops --cart-latency 250 --cart-mute 40')
  expect(text).toMatch(/emulator running: .*boots from A:/)
  expect(text).toMatch(re(`cartridge devops 1.1.0 (emulated): setup screen, card folder /home/user/atari-st/emu/card, HTTP ${API}`))
  expect(text).toMatch(/\/atari target emu sends cart, card, st and rc to it/)
  const serves = () => seen.spawned.filter(a => a.some(x => x.endsWith('/emu.py'))).map(a => a.slice(3))
  expect(serves()[0]).toEqual(['serve', '--cart', 'devops', '--cart-latency', '250', '--cart-mute', '40', '--cols', '80', '--rows', '30', '--style', 'quad'])
  expect(await cmd($, 'emu stop')).toMatch(/emulator stopped/)
  serve.send(CART_STARTING, CART_RUNNING)
  expect(await tool($, { action: 'emu_start', cart: 'devops', latency: 0, mute: 3, image: 'GAME.ST' })).toMatch(/emulator running/)
  expect(serves()[1]).toEqual(['serve', '--image', GAME, '--cart', 'devops', '--cart-latency', '0', '--cart-mute', '3', '--cols', '80', '--rows', '30', '--style', 'quad'])
  for (const argv of serves()) expect(argv.includes('--boot')).toBe(false)
})

test('start refuses bad cartridge options before any process starts', async ($, on) => {
  mock.clock(on)
  const seen = engine(on, { serve: fakeServe() })
  await $.session.start(START)
  for (const [input, message] of [
    [{ action: 'emu_start', cart: 'booster' }, /--cart takes devops/],
    [{ action: 'emu_start', latency: 100 }, /need --cart devops/],
    [{ action: 'emu_start', mute: 2 }, /need --cart devops/],
    [{ action: 'emu_start', cart: 'devops', latency: 10001 }, /whole number of ms from 0 to 10000/],
    [{ action: 'emu_start', cart: 'devops', latency: 2.5 }, /whole number of ms from 0 to 10000/],
    [{ action: 'emu_start', cart: 'devops', mute: 0 }, /counts commands from 1/],
    [{ action: 'emu_start', cart: 'devops', mem: 4 }, /1 MB only/],
  ] as const) {
    expect(await tool($, input)).toMatch(message)
  }
  expect(await cmd($, 'emu start --cart-latency 5')).toMatch(/need --cart devops/)
  // --cart with no word after it is read as the IMAGE, and refused as a path that starts with '-'
  expect(await cmd($, 'emu start --cart')).toMatch(/a path cannot start with '-'/)
  expect(seen.spawned.length).toBe(0)
})

test('a cartridge start with no cartridge image installed: the reply is serve\'s words, which say how to install it', async ($, on) => {
  mock.clock(on)
  const serve = fakeServe()
  engine(on, { serve })
  await $.session.start(START)
  serve.send(NO_ROM)
  serve.end(5)
  const text = await cmd($, 'emu start --cart devops')
  expect(text).toMatch(re('did not start: cannot read the cartridge image /home/user/atari-st/cart/devops.rom: No such file or directory (install the cartridge image with: cartemu.py rom --from FILE)'))
  expect(text).toMatch(/exit 5/)
})

test('the Emulator view shows the emulated cartridge: app, mode, card folder, address and what is not emulated; status events move the mode on', LIVE, async ($, on) => {
  mock.clock(on)
  const serve = fakeServe()
  engine(on, { serve })
  await $.session.start(START)
  serve.send(CART_STARTING)
  serve.send(CART_RUNNING_G, CART_FRAME)
  await cmd($, 'emu start --cart devops')
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const line = async () => (await ui.find({ type: 'Text', text: /^cartridge / }))?.text ?? ''
  expect(await line()).toMatch(re('cartridge devops 1.1.0 (emulated): setup screen, card folder /home/user/atari-st/emu/card, HTTP 127.0.0.1:41619'))
  const missing = (await ui.find({ type: 'Text', text: /^not emulated: / }))?.text ?? ''
  for (const x of ['Booster', 'File Manager', 'Drives Emulator', 'debug window', 'terminal (Esc)', 'setup key o (GEMDRIVE folder)', 'setup key t (memtop)']) expect(missing).toContain(x)
  // the workers' debug tail does not reach the emulated cartridge (sidecart.py's DebugTail: Task 5's known limit)
  expect(missing).toMatch(/st log/)
  await serve.feed(CART_STATUS_GEM)
  expect(await line()).toMatch(/^cartridge devops 1\.1\.0 \(emulated\): GEMDRIVE \(G\), card folder/)
  await ui.unmount()
  // a desktop surface shows the same lines
  const desk = await $.ui.mount({ ...PANE, surface: 'desktop' })
  expect((await desk.find({ type: 'Text', text: /^cartridge / }))?.text).toMatch(/GEMDRIVE \(G\)/)
  await desk.unmount()
})

test('a cartridge answering late and a muted command: the start reply, emu status and the view say so', LIVE, async ($, on) => {
  mock.clock(on)
  const serve = fakeServe()
  engine(on, { serve, verb: argv => (argv.includes('status') ? { code: 0, lines: CART_STATUS_VERB } : undefined) })
  await $.session.start(START)
  serve.send(CART_STARTING)
  serve.send(CART_RUNNING_LM, CART_FRAME)
  const text = await tool($, { action: 'emu_start', cart: 'devops', latency: 250, mute: 40 })
  expect(text).toMatch(/answers 250 ms after each command, command 40 gets no answer/)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /^cartridge / }))?.text).toMatch(/answers 250 ms after each command, command 40 gets no answer/)
  await ui.unmount()
  expect(await cmd($, 'emu status')).toMatch(re(`cartridge devops 1.1.0 (emulated): setup screen, card folder /home/user/atari-st/emu/card, HTTP ${API}, 1 command so far`))
})

test('the emulator view of a start without --cart has no cartridge line', LIVE, async ($, on) => {
  mock.clock(on)
  const serve = fakeServe()
  engine(on, { serve })
  await $.session.start(START)
  await started($, serve)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await ui.find({ type: 'Text', text: /^cartridge / })).toBeUndefined()
  expect(await ui.find({ type: 'Text', text: /^not emulated: / })).toBeUndefined()
  await ui.unmount()
})

test('target emu is refused with no emulated cartridge: none running, or one started without --cart', async ($, on) => {
  mock.clock(on)
  const serve = fakeServe()
  const seen = engine(on, { serve })
  await $.session.start(START)
  expect(await cmd($, 'target emu')).toMatch(/^target emu refused: no emulator is running\. Start one with \/atari emu start --cart devops/)
  expect(await tool($, { action: 'target', to: 'emu' })).toMatch(/^target emu refused/)
  expect(await cmd($, 'target moon')).toMatch(/the target is emu or st/)
  expect(await cmd($, 'target')).toMatch(/needs to/)
  await started($, serve)
  expect(await cmd($, 'target emu')).toMatch(/^target emu refused: this emulator was started without --cart devops/)
  expect(seen.targets).not.toContain('emu')
  const from = seen.calls.length
  await cmd($, 'card ls')
  expect(hostsSince(seen, from)).toEqual([{ script: 'card.py', host: REAL, env: REAL }])
})

test('target emu sends card ls to the emulated cartridge, address and environment both; target st sends it back to the configured one', async ($, on) => {
  const { seen, said } = await underEmu($, on, {
    worker: argv => (argv.some(x => x.endsWith('/card.py')) && argv.includes('ls') ? { code: 0, lines: CART_LS } : undefined),
  })
  expect(said).toMatch(re(`target emu: cart, card, st and rc now reach the emulated cartridge at ${API}`))
  expect(said).toMatch(/fm, usb, img, menu, studio, lib and probe still reach the real devices/)
  expect(seen.targets).toEqual(['st', 'emu'])
  let from = seen.calls.length
  expect(await cmd($, 'card ls')).toMatch(/README\.TXT/)
  const ls = seen.calls.slice(from).filter(c => c.argv.some(x => x.endsWith('/card.py')))
  expect(ls.map(c => c.argv.slice(3))).toEqual([['--host', API, 'ls', '/']])
  expect(ls[0]?.env.SIDECART_HOST).toBe(API)
  expect(await tool($, { action: 'target', to: 'st' })).toMatch(re(`target st: cart, card, st and rc reach the real cartridge at ${REAL} again`))
  from = seen.calls.length
  await tool($, { action: 'card_ls', remote: '/TOOLS' })
  const back = seen.calls.slice(from).filter(c => c.argv.some(x => x.endsWith('/card.py')))
  expect(back.map(c => c.argv.slice(3))).toEqual([['--host', REAL, 'ls', '/TOOLS']])
  expect(back[0]?.env.SIDECART_HOST).toBe(REAL)
})

test('under target emu every cart verb reaches the emulated cartridge', LIVE, async ($, on) => {
  const { seen } = await underEmu($, on, { job: quick })
  expect(await routes($, seen, ['cart status', 'cart catalog', 'cart install x', 'cart update x --yes', 'cart delete x --yes', 'cart info', 'cart wifi',
    'cart set HOSTNAME st --yes', 'cart reboot --yes', 'cart apps', 'cart launch devops', 'cart devops', 'cart back'], API)).toEqual([])
})

test('under target emu every card verb reaches the emulated cartridge', LIVE, async ($, on) => {
  const { seen } = await underEmu($, on, { job: quick })
  expect(await routes($, seen, ['card status', 'card ls', 'card tree', 'card get /A.TXT /tmp/a.txt', 'card put /tmp/a.txt /A.TXT', 'card mkdir /D',
    'card mv /A.TXT /B.TXT', 'card remove /B.TXT', 'card rm /B.TXT --yes', 'card rmdir /D --yes', 'card sync /tmp/d /D'], API)).toEqual([])
})

test('under target emu every st verb reaches the emulated cartridge, a failure\'s hint included', LIVE, async ($, on) => {
  const { seen } = await underEmu($, on, {
    job: quick,
    // a refused cd: its hint asks card.py which app answers, on the same cartridge
    worker: argv => (argv.some(x => x.endsWith('/sidecart.py')) && argv.includes('cd') ? { code: 2, lines: JSON.stringify({ ev: 'error', error: 'runner not active' }) } : undefined),
  })
  expect(await routes($, seen, ['st status', 'st run /TOOLS/NOP0.TOS', 'st log 2', 'st cd /TOOLS', 'st res low', 'st meminfo', 'st adv', 'st adv-meminfo',
    'st reset --yes', 'st jump 0x40000 --yes', 'st ramload /tmp/a.bin 0x40000 --yes'], API)).toEqual([])
  expect(seen.calls.filter(c => c.argv.some(x => x.endsWith('/card.py')) && c.argv.includes('detect')).pop()?.argv.slice(3, 5)).toEqual(['--host', API])
  // the disk jobs go on detached; what they run after the job (the runner's status) is the same cartridge's
  expect(await routes($, seen, ['st image', 'st write /tmp/x.st --yes'], API, true)).toEqual([])
})

test('under target emu every rc verb reaches the emulated cartridge', async ($, on) => {
  const { seen } = await underEmu($, on)
  expect(await routes($, seen, ['rc status', 'rc shot', 'rc key 1e down', 'rc tap 1c', 'rc type hi', 'rc move 1 2', 'rc click 1 2', 'rc dclick 1 2',
    'rc drag 1 2 3 4', 'rc batch S'], API)).toEqual([])
})

test('under target emu the other groups reach the configured cartridge, studio start included', LIVE, async ($, on) => {
  const { seen } = await underEmu($, on, { job: quick })
  expect(await routes($, seen, ['fm status', 'fm ls', 'menu push', 'menu show --card', 'lib verify', 'probe pull', 'studio build', 'studio start'], REAL)).toEqual([])
})

/** Press each button of a pane page and list the networked calls that did not go to `want`. */
async function pressAll($: Engine, seen: Seen, page: string, keys: string[], want: string): Promise<string[]> {
  expect(await cmd($, `view ${page}`)).toMatch(/pane view/)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const wrong: string[] = []
  for (const key of keys) {
    const from = seen.calls.length
    await ui.press({ key })
    await waitFor(() => hostsSince(seen, from).length > 0, 2000)
    await ticks()
    wrong.push(...offTarget(key, hostsSince(seen, from), want))
  }
  await ui.unmount()
  return wrong
}

// Each pane test stays well inside the 10 s the kit gives serve's stream: a mount and a press cost real time here.
test('under target emu the pane\'s cartridge buttons reach the emulated cartridge', LIVE, async ($, on) => {
  const { seen } = await underEmu($, on, { job: quick })
  expect(await pressAll($, seen, 'card', ['cart', 'devops', 'files', 'back'], API)).toEqual([])
  // still the same emulator and target: serve's stream did not end under the test
  expect(seen.targets[seen.targets.length - 1]).toBe('emu')
})

test('under target emu the Card and Floppies buttons of the card, cart and st groups reach the emulated cartridge', LIVE, async ($, on) => {
  const { seen } = await underEmu($, on, { job: quick })
  expect(await pressAll($, seen, 'card', ['ls-root', 'ls-tools', 'apps', 'info'], API)).toEqual([])
  expect(await pressAll($, seen, 'floppies', ['atari-image'], API)).toEqual([])
  expect(seen.targets[seen.targets.length - 1]).toBe('emu')
})

test('under target emu the pane\'s other buttons reach the configured cartridge, studio mode included', LIVE, async ($, on) => {
  const { seen } = await underEmu($, on, { job: quick })
  expect(await pressAll($, seen, 'card', ['ls-card', 'studio'], REAL)).toEqual([])
  expect(await pressAll($, seen, 'studio', ['menu', 'menu-push', 'build'], REAL)).toEqual([])
  expect(seen.targets[seen.targets.length - 1]).toBe('emu')
})

test('a stopped st run on the emulated cartridge: the stop ends the emulator too, and the slot is freed without asking any cartridge', LIVE, async ($, on) => {
  const gate = gateOf()
  const { seen } = await underEmu($, on, { job: argv => (argv.includes('exec') ? { ...quick(), hold: gate.wait } : undefined) })
  const reply = cmd($, 'st run /TOOLS/NOP0.TOS')
  expect(await waitFor(() => seen.spawned.some(a => a.includes('exec')))).toBe(true)
  const from = seen.calls.length
  const stopped = await cmd($, 'stop')
  expect(stopped).toMatch(/emulator stopped/)
  expect(stopped).toMatch(/atari run: stop requested/)
  gate.open()
  await reply
  expect(await waitFor(() => seen.log.some(l => /atari run stopped; the emulated ST ended with it/.test(l.text)))).toBe(true)
  expect(hostsSince(seen, from).filter(h => h.script !== 'emu.py')).toEqual([])
  expect(await cmd($, 'stop')).toBe('nothing is running')
})

test('a stopped probe run under target emu waits for the real runner, as on target st', LIVE, async ($, on) => {
  const gate = gateOf()
  const { seen } = await underEmu($, on, {
    job: argv => (argv.includes('run') && argv.some(x => x.endsWith('/stprobe.py')) ? { ...quick(), hold: gate.wait } : undefined),
    worker: argv => (argv.some(x => x.endsWith('/sidecart.py')) && argv.includes('status') ? { code: 0, lines: CART_SIDECART.replace(API, REAL) } : undefined),
  })
  const reply = cmd($, 'probe run')
  expect(await waitFor(() => seen.spawned.some(a => a.some(x => x.endsWith('/stprobe.py'))))).toBe(true)
  const from = seen.calls.length
  expect(await cmd($, 'stop')).toMatch(/probe run: stop requested/)
  gate.open()
  await reply
  expect(await waitFor(() => hostsSince(seen, from).some(h => h.script === 'sidecart.py'))).toBe(true)
  expect(hostsSince(seen, from).filter(h => h.script === 'sidecart.py')).toEqual([{ script: 'sidecart.py', host: REAL, env: REAL }])
})

test('the pane names the target on its first line while it is emu, on every surface, and not while it is st', LIVE, async ($, on) => {
  await underEmu($, on)
  const first = async (surface: 'terminal' | 'desktop') => {
    const ui = await $.ui.mount({ ...PANE, surface })
    const tree = (await ui.drawn()) as unknown as { children?: unknown[] }
    await ui.unmount()
    return JSON.stringify(tree.children?.[0] ?? null)
  }
  for (const surface of ['terminal', 'desktop'] as const) expect(await first(surface)).toMatch(re(`target emu: cart, card, st and rc go to the emulated cartridge ${API}`))
  await cmd($, 'target st')
  for (const surface of ['terminal', 'desktop'] as const) expect(await first(surface)).not.toMatch(/target/)
})

test('emu stop sets the target back to st, and its reply says so; a stop on target st says nothing of it', async ($, on) => {
  const { seen, serve } = await underEmu($, on)
  expect(await cmd($, 'emu stop')).toMatch(re(`emulator stopped (stopped as asked); the target is st again: cart, card, st and rc reach the real cartridge at ${REAL}`))
  expect(seen.targets[seen.targets.length - 1]).toBe('st')
  const from = seen.calls.length
  await cmd($, 'card ls')
  expect(hostsSince(seen, from)).toEqual([{ script: 'card.py', host: REAL, env: REAL }])
  await startedCart($, serve)
  expect(await cmd($, 'emu stop')).not.toMatch(/target/)
})

test('an emulator that ends by itself sets the target back to st, and the log says so; its first st verb is refused once', async ($, on) => {
  const { seen, serve, clock } = await underEmu($, on)
  serve.send(...HATARI_DIED)
  serve.end(3)
  await clock.settle()
  expect(seen.targets[seen.targets.length - 1]).toBe('st')
  expect(seen.log.some(l => l.level === 'warn' && re(`target is st again: the emulated cartridge ended; cart, card, st and rc reach the real cartridge at ${REAL}`).test(l.text))).toBe(true)
  let from = seen.calls.length
  // ruling 41: the first one after an unasked end is refused, and nothing is sent
  expect(await cmd($, 'st status')).toMatch(/^\/atari st status: nothing was sent\./)
  expect(seen.calls.length).toBe(from)
  from = seen.calls.length
  await cmd($, 'st status')
  expect(hostsSince(seen, from)).toEqual([{ script: 'sidecart.py', host: REAL, env: REAL }])
})

test('a new session starts on target st', async ($, on) => {
  const { seen } = await underEmu($, on)
  await $.session.start(START)
  expect(seen.targets[seen.targets.length - 1]).toBe('st')
  const from = seen.calls.length
  await cmd($, 'card ls')
  // the session start's own checks may land here too: everything goes to the configured cartridge
  expect(offTarget('card ls', hostsSince(seen, from).filter(h => h.script === 'card.py'), REAL)).toEqual([])
})

test('after a reload a target the store still holds as emu is set back to st before any worker runs, and its first card verb is refused once', async ($, on) => {
  mock.clock(on)
  // what an earlier copy of the mod left: the store says emu, and this copy holds no emulator; no session start here
  const seen = engine(on, { serve: fakeServe(), staleTarget: 'emu' })
  // the reload ended that emulator without emu stop: an unasked end (ruling 41)
  expect(await cmd($, 'card ls')).toMatch(/^\/atari card ls: nothing was sent\. The emulator ended at \d\d:\d\d:\d\d UTC \(the mod reloaded, and the emulator with it\)/)
  expect(seen.targets).toEqual(['st'])
  expect(hostsSince(seen, 0)).toEqual([])
  await cmd($, 'card ls')
  expect(hostsSince(seen, 0)).toEqual([{ script: 'card.py', host: REAL, env: REAL }])
})

test('the confirm gates hold under target emu: refused without a yes, and no worker started', async ($, on) => {
  const { seen } = await underEmu($, on)
  // the session start's own checks run detached: let them land first
  for (let last = -1; last !== seen.calls.length;) { last = seen.calls.length; await ticks(20) }
  const from = seen.calls.length
  for (const verb of ['card rm /A', 'card rmdir /D', 'st reset', 'st jump 0x40000', 'st ramload /tmp/a 0x40000', 'st write /tmp/x.st', 'st run /TOOLS/STWRITE.TOS',
    'cart reboot', 'cart update x', 'cart delete x', 'cart set HOSTNAME a']) {
    expect(await cmd($, verb)).toMatch(/Nothing was done\. Repeat it with --yes/)
  }
  expect(await tool($, { action: 'card_rm', remote: '/A' })).toMatch(/Nothing was done/)
  expect(await tool($, { action: 'st_reset' })).toMatch(/Nothing was done/)
  expect(seen.calls.length).toBe(from)
})

test('status names the target, and help lists the target verb', async ($, on) => {
  const { said } = await underEmu($, on)
  expect(said).toMatch(/^target emu/)
  expect(await cmd($, 'status')).toMatch(re(`target emu: cart, card, st and rc go to the emulated cartridge at ${API}; fm, usb, img, menu, studio, lib and probe reach the real devices`))
  await cmd($, 'target st')
  expect(await cmd($, 'status')).toMatch(re(`target st: every group reaches the real devices (cartridge ${REAL})`))
  expect(await cmd($, 'help')).toMatch(/\/atari target emu\|st/)
})

// ---------------------------------------------------------------- fix round 1: state of the other machine, the unasked end (ruling 41)

/** A synthetic listing of the real card's root (the fields card.py prints; no captured line of a real card is used here) */
const REAL_LS = JSON.stringify({ path: '/', entries: [{ name: 'REAL.TXT', size: 9, is_dir: false }], mode: 'devops', ev: 'listing', t: 1796075455.379 })
/** card.py ls and sidecart.py status answer as the cartridge they are given: the emulated one's captured lines, or the real one's */
const byHost = (argv: string[]): { code: number; lines: string } | undefined => {
  const host = argv[argv.indexOf('--host') + 1]
  if (argv.some(x => x.endsWith('/card.py')) && argv.includes('ls')) return { code: 0, lines: host === API ? CART_LS : REAL_LS }
  if (argv.some(x => x.endsWith('/sidecart.py')) && argv.includes('status')) return { code: 0, lines: host === API ? CART_SIDECART : CART_SIDECART.replace(API, REAL) }
  return undefined
}
/** Let the session start's detached calls land. */
async function quiet(seen: Seen): Promise<void> {
  for (let last = -1; last !== seen.calls.length;) { last = seen.calls.length; await ticks(20) }
}

test('a target change clears what the pane and the summary show of a cartridge, both ways; what comes after is labelled with its machine', LIVE, async ($, on) => {
  mock.clock(on)
  const serve = fakeServe()
  const seen = engine(on, { serve, worker: byHost })
  await $.session.start(START)
  await quiet(seen)
  await cmd($, 'card ls')
  await cmd($, 'st status')
  await cmd($, 'view card')
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const has = async (text: RegExp) => (await ui.find({ type: 'Text', text })) !== undefined
  // target st: the real card, labelled with the configured cartridge
  expect(await has(/REAL\.TXT/)).toBe(true)
  expect(await has(re(`from the cartridge ${REAL}`))).toBe(true)
  expect(await cmd($, 'status')).toMatch(re(`cartridge ${REAL}: devops`))
  await startedCart($, serve)
  await cmd($, 'target emu')
  await cmd($, 'view card')
  // st to emu: nothing of the real cartridge is left to be read as the emulated one's
  expect(await has(/REAL\.TXT/)).toBe(false)
  expect(await has(/no listing yet/)).toBe(true)
  expect(await has(/not checked yet/)).toBe(true)
  expect(await cmd($, 'status')).toMatch(re(`cartridge ${REAL}: not checked yet`))
  await cmd($, 'card ls')
  await cmd($, 'st status')
  expect(await has(/README\.TXT/)).toBe(true)
  expect(await has(re(`from the emulated cartridge ${API}`))).toBe(true)
  expect(await has(re(`${API} (emulated)`))).toBe(true)
  expect(await cmd($, 'status')).toMatch(re(`cartridge ${API} (emulated): devops`))
  await cmd($, 'target st')
  // emu to st: nothing of the emulated cartridge is left to be read as the real one's
  expect(await has(/README\.TXT/)).toBe(false)
  expect(await has(/no listing yet/)).toBe(true)
  expect(await has(/not checked yet/)).toBe(true)
  expect(await cmd($, 'status')).toMatch(re(`cartridge ${REAL}: not checked yet`))
  await ui.unmount()
})

test('after an unasked end under target emu: the state is cleared, the first card rm is refused once with the time and the cause, and the pane line stays until the next verb', async ($, on) => {
  const { seen, serve, clock } = await underEmu($, on, { worker: byHost })
  await cmd($, 'card ls')
  await cmd($, 'st status')
  expect(await cmd($, 'status')).toMatch(re(`cartridge ${API} (emulated)`))
  serve.send(...HATARI_DIED)
  serve.end(3)
  await clock.settle()
  expect(seen.targets[seen.targets.length - 1]).toBe('st')
  // the emulated cartridge's state went with it
  expect(await cmd($, 'status')).toMatch(re(`cartridge ${REAL}: not checked yet`))
  await cmd($, 'view card')
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await ui.find({ type: 'Text', text: /README\.TXT/ })).toBeUndefined()
  const line = async () => (await ui.find({ type: 'Text', text: /^The emulator ended at / }))?.text
  const said = /^The emulator ended at \d\d:\d\d:\d\d UTC \(hatari exited, serve exit 3\) while the target was emu, so the target is st again\./
  expect(await line()).toMatch(said)
  expect(await line()).toMatch(re(`The next cart, card, st or rc command is refused once; the call after it goes to the real cartridge at ${REAL}.`))
  await quiet(seen)
  let from = seen.calls.length
  const first = await cmd($, 'card rm /A.TXT --yes')
  expect(first).toMatch(/^\/atari card rm: nothing was sent\. The emulator ended at \d\d:\d\d:\d\d UTC \(hatari exited, serve exit 3\) while the target was emu/)
  expect(first).toMatch(re(`The next call goes to the real cartridge at ${REAL}: repeat it to send it there`))
  expect(seen.calls.length).toBe(from)
  expect(await line()).toMatch(re(`/atari card rm was refused once; repeated, it goes to the real cartridge at ${REAL}`))
  // the call after the refusal goes to the real cartridge, whatever it is, and takes the line away
  from = seen.calls.length
  await cmd($, 'card ls')
  expect(hostsSince(seen, from)).toEqual([{ script: 'card.py', host: REAL, env: REAL }])
  expect(await line()).toBeUndefined()
  expect(seen.log.some(l => l.level === 'info' && re(`/atari card ls: it goes to the real cartridge at ${REAL}`).test(l.text))).toBe(true)
  from = seen.calls.length
  expect(await cmd($, 'card rm /A.TXT --yes')).not.toMatch(/nothing was sent/)
  expect(offTarget('card rm', hostsSince(seen, from), REAL)).toEqual([])
  expect(hostsSince(seen, from)[0]?.script).toBe('card.py')
  await ui.unmount()
})

test('the tool and the pane meet the same one refusal; status names it', async ($, on) => {
  const { seen, serve, clock } = await underEmu($, on)
  serve.send(...HATARI_DIED)
  serve.end(3)
  await clock.settle()
  expect(await cmd($, 'status')).toMatch(/target st: every group reaches the real devices \(cartridge sidecart\.local\)\. The emulator ended at \d\d:\d\d:\d\d UTC \(hatari exited, serve exit 3\)/)
  await quiet(seen)
  const from = seen.calls.length
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  await ui.press({ key: 'cart' })
  expect(await waitFor(() => seen.log.some(l => /\/atari cart status refused once/.test(l.text)))).toBe(true)
  expect(seen.calls.length).toBe(from)
  expect(await ui.find({ type: 'Text', text: /cart status was refused once/ })).toBeDefined()
  expect(await tool($, { action: 'card_rm', remote: '/A.TXT', confirm: true })).not.toMatch(/nothing was sent/)
  expect(offTarget('card rm', hostsSince(seen, from), REAL)).toEqual([])
  // the refused one was cart status; the next call, through the tool and another verb, takes the line away
  expect(await ui.find({ type: 'Text', text: /^The emulator ended at / })).toBeUndefined()
  await ui.unmount()
})

test('emu stop and /atari stop arm no refusal: the next card rm goes to the real cartridge, and the pane has no line', async ($, on) => {
  const { seen, serve } = await underEmu($, on)
  await quiet(seen)
  expect(await cmd($, 'emu stop')).toMatch(/the target is st again/)
  let from = seen.calls.length
  expect(await cmd($, 'card rm /A.TXT --yes')).not.toMatch(/nothing was sent/)
  expect(offTarget('card rm', hostsSince(seen, from).filter(h => h.script !== 'emu.py'), REAL)).toEqual([])
  await startedCart($, serve)
  expect(await cmd($, 'target emu')).toMatch(/^target emu:/)
  expect(await cmd($, 'stop')).toMatch(/emulator stopped/)
  from = seen.calls.length
  expect(await cmd($, 'card rm /A.TXT --yes')).not.toMatch(/nothing was sent/)
  expect(offTarget('card rm', hostsSince(seen, from).filter(h => h.script !== 'emu.py'), REAL)).toEqual([])
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await ui.find({ type: 'Text', text: /^The emulator ended at / })).toBeUndefined()
  await ui.unmount()
})

test('an emulator start takes the line away, and nothing is refused after it', async ($, on) => {
  const { seen, serve, clock } = await underEmu($, on)
  serve.send(...HATARI_DIED)
  serve.end(3)
  await clock.settle()
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await ui.find({ type: 'Text', text: /^The emulator ended at / })).toBeDefined()
  await started($, serve)
  expect(await ui.find({ type: 'Text', text: /^The emulator ended at / })).toBeUndefined()
  await ui.unmount()
  await quiet(seen)
  const from = seen.calls.length
  expect(await cmd($, 'card ls')).not.toMatch(/nothing was sent/)
  expect(hostsSince(seen, from)).toEqual([{ script: 'card.py', host: REAL, env: REAL }])
})

// ---------------------------------------------------------------- final fix wave: a draw never spends the refusal

test('a pane draw in the crash window spends no refusal: the next card ls is still refused and nothing is sent', async ($, on) => {
  // The window (final review I1): the draw reads the target as emu just before serve's crash path sets it back to st
  // and arms the refusal, and its later reads see st. A target read that answers emu once, after the crash path has
  // run, puts the reads in that order.
  let early: string | undefined
  const { seen, serve, clock } = await underEmu($, on, { targetRead: () => { const t = early; early = undefined; return t } })
  serve.send(...HATARI_DIED)
  serve.end(3)
  await clock.settle()
  expect(seen.targets[seen.targets.length - 1]).toBe('st')
  await quiet(seen)
  early = 'emu'
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  // the draw took the early read (it saw emu once, then st) and was drawn, not skipped
  expect(early).toBeUndefined()
  expect(await ui.find({ type: 'Text', text: /ATARI 1040ST/ })).toBeDefined()
  await ui.unmount()
  expect(seen.log.filter(l => /^\/atari .* refused once:/.test(l.text)).map(l => l.text)).toEqual([])
  const from = seen.calls.length
  expect(await cmd($, 'card ls')).toMatch(/^\/atari card ls: nothing was sent\. The emulator ended at \d\d:\d\d:\d\d UTC \(hatari exited, serve exit 3\)/)
  expect(seen.calls.slice(from)).toEqual([])
})

test('an explicit target st after an unasked end takes the pane line away, before or after the refusal, and nothing is refused after it', async ($, on) => {
  const { seen, serve, clock } = await underEmu($, on)
  serve.send(...HATARI_DIED)
  serve.end(3)
  await clock.settle()
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const line = async () => (await ui.find({ type: 'Text', text: /^The emulator ended at / }))?.text
  expect(await line()).toMatch(/The next cart, card, st or rc command is refused once/)
  // before the refusal: the command
  expect(await cmd($, 'target st')).toMatch(re(`target st: cart, card, st and rc reach the real cartridge at ${REAL} again`))
  expect(await line()).toBeUndefined()
  expect(await cmd($, 'status')).not.toMatch(/The emulator ended at/)
  await quiet(seen)
  let from = seen.calls.length
  expect(await cmd($, 'card ls')).not.toMatch(/nothing was sent/)
  expect(hostsSince(seen, from)).toEqual([{ script: 'card.py', host: REAL, env: REAL }])
  // after the refusal: the tool
  await startedCart($, serve)
  expect(await cmd($, 'target emu')).toMatch(/^target emu:/)
  serve.send(...HATARI_DIED)
  serve.end(3)
  await clock.settle()
  await quiet(seen)
  from = seen.calls.length
  expect(await cmd($, 'st status')).toMatch(/^\/atari st status: nothing was sent\./)
  expect(seen.calls.length).toBe(from)
  expect(await line()).toMatch(/st status was refused once/)
  expect(await tool($, { action: 'target', to: 'st' })).toMatch(/^target st:/)
  expect(await line()).toBeUndefined()
  await ui.unmount()
})
