// Tests of the bench cameras: the cam verbs, the serve child the mod holds, frames repainted by $.ui.blit with no
// state write, the pixels / cells choice, the view the pane asks serve for, a camera another program holds.
//
// Gaps / not covered: scripts/cams.py does not run inside the kit (it has no processes and no cameras); every worker
// line in CAP was printed by the real worker on the bench (2026-12-06, two RealSense cameras, run with the argv and
// environment the mod builds, by a capture script) and is replayed here, so a later change to the
// worker's output is not seen until the lines are captured again. Only the folders it ran under are rewritten to this
// test's HOME; frame lines beyond the first of each kind are left out, and `again` renumbers one. The cell files read
// here are synthetic (the right size, not a picture). No real terminal: whether kitty paints the Image, or how a
// Raster looks, is the surface's. The terminal viewer's and the screen watcher's frame files are not replayed: the
// captures were made while neither ran, so "live from the viewer's frame" is covered only by scripts/test_cams.py.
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

// ---------------------------------------------------------------- the worker's lines (captured from cams.py)

const CAP = {
  stop_none: { argv: ["cams.py", "stop"], code: 0, lines: [
    "{\"state\": \"none\", \"ev\": \"cams\", \"t\": 1796575076.916}",
    "{\"text\": \"no camera feed is running\", \"ev\": \"log\", \"t\": 1796575076.916}",
  ] },
  view_none: { argv: ["cams.py", "view", "--cols", "108", "--rows", "32", "--mode", "cells", "--show", "both", "--zoom", "0"], code: 2, lines: [
    "{\"error\": \"no camera feed is running (cams.py serve, or /atari cam start)\", \"ev\": \"error\", \"t\": 1796575076.984}",
  ] },
  status_none: { argv: ["cams.py", "status"], code: 0, lines: [
    "{\"state\": \"none\", \"pid\": null, \"frames\": \"/dev/shm/atari-cams-1000\", \"ev\": \"cams\", \"t\": 1796575077.044}",
    "{\"text\": \"camera feed of the mod: not running (/atari cam start)\", \"ev\": \"log\", \"t\": 1796575077.044}",
    "{\"cam\": \"atari\", \"name\": \"Atari 1040ST\", \"device\": \"/dev/v4l/by-path/pci-0000:00:14.0-usb-0:1.1:1.0-video-index0\", \"present\": true, \"state\": \"free\", \"source\": null, \"frame\": null, \"age_s\": null, \"holder\": null, \"zoom\": [0.236, 0.31, 0.792, 0.995], \"ev\": \"cam\", \"t\": 1796575077.085}",
    "{\"text\": \"Atari 1040ST camera: free: nothing reads it now\", \"ev\": \"log\", \"t\": 1796575077.086}",
    "{\"cam\": \"roland\", \"name\": \"Roland VS-1680\", \"device\": \"/dev/v4l/by-path/pci-0000:00:14.0-usb-0:5.1:1.0-video-index0\", \"present\": true, \"state\": \"free\", \"source\": null, \"frame\": null, \"age_s\": null, \"holder\": null, \"zoom\": [0.47, 0.22, 0.735, 0.665], \"ev\": \"cam\", \"t\": 1796575077.123}",
    "{\"text\": \"Roland VS-1680 camera: free: nothing reads it now\", \"ev\": \"log\", \"t\": 1796575077.123}",
    "{\"text\": \"screen watcher: last health report 2026-12-06T15:28:59.583+00:00, camera receiving, newest event 1955\", \"ev\": \"log\", \"t\": 1796575077.124}",
  ] },
  shot_both: { argv: ["cams.py", "shot", "--cam", "both"], code: 0, lines: [
    "{\"cam\": \"atari\", \"ok\": true, \"jpg\": \"/home/user/atari-st/cams/shots/20261206T163757Z-atari.jpg\", \"w\": 1280, \"h\": 720, \"source\": \"one capture\", \"zoom\": false, \"ev\": \"cam_shot\", \"t\": 1796575082.387}",
    "{\"text\": \"Atari 1040ST camera: /home/user/atari-st/cams/shots/20261206T163757Z-atari.jpg (1280 x 720, from one capture)\", \"ev\": \"log\", \"t\": 1796575082.387}",
    "{\"cam\": \"roland\", \"ok\": true, \"jpg\": \"/home/user/atari-st/cams/shots/20261206T163757Z-roland.jpg\", \"w\": 1280, \"h\": 720, \"source\": \"one capture\", \"zoom\": false, \"ev\": \"cam_shot\", \"t\": 1796575082.392}",
    "{\"text\": \"Roland VS-1680 camera: /home/user/atari-st/cams/shots/20261206T163757Z-roland.jpg (1280 x 720, from one capture)\", \"ev\": \"log\", \"t\": 1796575082.392}",
  ] },
  shot_roland_zoom: { argv: ["cams.py", "shot", "--cam", "roland", "--zoom"], code: 0, lines: [
    "{\"cam\": \"roland\", \"ok\": true, \"jpg\": \"/home/user/atari-st/cams/shots/20261206T163802Z-roland-zoom.jpg\", \"w\": 339, \"h\": 320, \"source\": \"one capture\", \"zoom\": true, \"ev\": \"cam_shot\", \"t\": 1796575087.54}",
    "{\"text\": \"Roland VS-1680 camera: /home/user/atari-st/cams/shots/20261206T163802Z-roland-zoom.jpg (339 x 320, from one capture, zoomed)\", \"ev\": \"log\", \"t\": 1796575087.54}",
  ] },
  events_2: { argv: ["cams.py", "events", "--limit", "2"], code: 0, lines: [
    "{\"sequence\": 1958, \"event\": \"screen change\", \"time\": \"2026-12-06T15:29:02.174+00:00\", \"previous\": \"text or graphics\", \"observed\": \"text or graphics\", \"pictures\": [\"/home/user/.local/state/atari-camera/events/0000001958/before.jpg\", \"/home/user/.local/state/atari-camera/events/0000001958/after.jpg\"], \"ev\": \"cam_event\", \"t\": 1796575087.627}",
    "{\"text\": \"1958  2026-12-06T15:29:02.174+00:00  screen change: text or graphics -> text or graphics  /home/user/.local/state/atari-camera/events/0000001958/before.jpg /home/user/.local/state/atari-camera/events/0000001958/after.jpg\", \"ev\": \"log\", \"t\": 1796575087.627}",
    "{\"sequence\": 1959, \"event\": \"screen change\", \"time\": \"2026-12-06T15:29:02.725+00:00\", \"previous\": \"text or graphics\", \"observed\": \"text or graphics\", \"pictures\": [\"/home/user/.local/state/atari-camera/events/0000001959/before.jpg\", \"/home/user/.local/state/atari-camera/events/0000001959/after.jpg\"], \"ev\": \"cam_event\", \"t\": 1796575087.628}",
    "{\"text\": \"1959  2026-12-06T15:29:02.725+00:00  screen change: text or graphics -> text or graphics  /home/user/.local/state/atari-camera/events/0000001959/before.jpg /home/user/.local/state/atari-camera/events/0000001959/after.jpg\", \"ev\": \"log\", \"t\": 1796575087.628}",
    "{\"count\": 2, \"folder\": \"/home/user/.local/state/atari-camera/events\", \"ev\": \"cam_events\", \"t\": 1796575087.628}",
  ] },
  serve_second: { argv: ["cams.py", "serve", "--mode", "cells", "--cols", "80", "--rows", "24", "--show", "both"], code: 2, lines: [
    "{\"error\": \"the cameras are already being served (pid 1298192): cams.py stop first\", \"ev\": \"error\", \"t\": 1796575090.323}",
  ] },
  status_running: { argv: ["cams.py", "status"], code: 0, lines: [
    "{\"state\": \"running\", \"pid\": 1298192, \"frames\": \"/dev/shm/atari-cams-1000\", \"ev\": \"cams\", \"t\": 1796575090.394}",
    "{\"text\": \"camera feed of the mod: running (pid 1298192)\", \"ev\": \"log\", \"t\": 1796575090.394}",
    "{\"cam\": \"atari\", \"name\": \"Atari 1040ST\", \"device\": \"/dev/v4l/by-path/pci-0000:00:14.0-usb-0:1.1:1.0-video-index0\", \"present\": true, \"state\": \"live\", \"source\": \"own\", \"frame\": \"/dev/shm/atari-cams-1000/atari.jpg\", \"age_s\": 0.21, \"holder\": \"ffmpeg (pid 1298267), started by cams.py\", \"zoom\": [0.236, 0.31, 0.792, 0.995], \"ev\": \"cam\", \"t\": 1796575090.439}",
    "{\"text\": \"Atari 1040ST camera: live from the mod's own capture, last frame 0.21 s ago; device held by ffmpeg (pid 1298267), started by cams.py\", \"ev\": \"log\", \"t\": 1796575090.439}",
    "{\"cam\": \"roland\", \"name\": \"Roland VS-1680\", \"device\": \"/dev/v4l/by-path/pci-0000:00:14.0-usb-0:5.1:1.0-video-index0\", \"present\": true, \"state\": \"live\", \"source\": \"own\", \"frame\": \"/dev/shm/atari-cams-1000/roland.jpg\", \"age_s\": 0.1, \"holder\": \"ffmpeg (pid 1298271), started by cams.py\", \"zoom\": [0.47, 0.22, 0.735, 0.665], \"ev\": \"cam\", \"t\": 1796575090.473}",
    "{\"text\": \"Roland VS-1680 camera: live from the mod's own capture, last frame 0.1 s ago; device held by ffmpeg (pid 1298271), started by cams.py\", \"ev\": \"log\", \"t\": 1796575090.473}",
    "{\"text\": \"screen watcher: last health report 2026-12-06T15:28:59.583+00:00, camera receiving, newest event 1955\", \"ev\": \"log\", \"t\": 1796575090.473}",
  ] },
  view_pixels: { argv: ["cams.py", "view", "--cols", "108", "--rows", "32", "--mode", "pixels", "--show", "both", "--zoom", "0"], code: 0, lines: [
    "{\"ok\": true, \"cols\": 108, \"rows\": 32, \"mode\": \"pixels\", \"show\": \"both\", \"zoom\": false, \"ev\": \"cams_view\", \"t\": 1796575091.81}",
  ] },
  stop: { argv: ["cams.py", "stop"], code: 0, lines: [
    "{\"state\": \"stopped\", \"pid\": 1298192, \"ev\": \"cams\", \"t\": 1796575094.992}",
    "{\"text\": \"camera feed (pid 1298192) ended\", \"ev\": \"log\", \"t\": 1796575094.992}",
  ] },
  serve: { argv: ["cams.py", "serve", "--mode", "cells", "--cols", "80", "--rows", "24", "--show", "both"], code: 0, lines: [
    "{\"state\": \"running\", \"pid\": 1298192, \"frames\": \"/dev/shm/atari-cams-1000\", \"cols\": 80, \"rows\": 24, \"mode\": \"cells\", \"show\": \"both\", \"zoom\": false, \"ev\": \"cams\", \"t\": 1796575087.803}",
    "{\"cam\": \"atari\", \"name\": \"Atari 1040ST\", \"state\": \"waiting\", \"source\": \"own\", \"detail\": \"opening the camera\", \"ev\": \"cam\", \"t\": 1796575087.807}",
    "{\"cam\": \"roland\", \"name\": \"Roland VS-1680\", \"state\": \"waiting\", \"source\": \"own\", \"detail\": \"opening the camera\", \"ev\": \"cam\", \"t\": 1796575087.811}",
    "{\"cam\": \"roland\", \"name\": \"Roland VS-1680\", \"state\": \"live\", \"source\": \"own\", \"detail\": \"\", \"ev\": \"cam\", \"t\": 1796575088.373}",
    "{\"cam\": \"roland\", \"n\": 1, \"w\": 1280, \"h\": 720, \"rgb\": \"\", \"cols\": 80, \"rows\": 22, \"cells\": \"/dev/shm/atari-cams-1000/roland-cells-80x22.bin\", \"source\": \"own\", \"ev\": \"frame\", \"t\": 1796575088.373}",
    "{\"cam\": \"atari\", \"name\": \"Atari 1040ST\", \"state\": \"live\", \"source\": \"own\", \"detail\": \"\", \"ev\": \"cam\", \"t\": 1796575088.487}",
    "{\"cam\": \"atari\", \"n\": 1, \"w\": 1280, \"h\": 720, \"rgb\": \"\", \"cols\": 80, \"rows\": 22, \"cells\": \"/dev/shm/atari-cams-1000/atari-cells-80x22.bin\", \"source\": \"own\", \"ev\": \"frame\", \"t\": 1796575088.487}",
    "{\"cam\": \"atari\", \"n\": 10, \"w\": 1280, \"h\": 720, \"rgb\": \"\", \"cols\": 108, \"rows\": 30, \"cells\": \"/dev/shm/atari-cams-1000/atari-cells-108x30.bin\", \"source\": \"own\", \"ev\": \"frame\", \"t\": 1796575090.673}",
    "{\"cam\": \"roland\", \"n\": 10, \"w\": 1280, \"h\": 720, \"rgb\": \"\", \"cols\": 108, \"rows\": 30, \"cells\": \"/dev/shm/atari-cams-1000/roland-cells-108x30.bin\", \"source\": \"own\", \"ev\": \"frame\", \"t\": 1796575090.694}",
    "{\"cam\": \"atari\", \"n\": 16, \"w\": 960, \"h\": 540, \"rgb\": \"/dev/shm/atari-cams-1000/atari-960x540.rgb\", \"cols\": 0, \"rows\": 0, \"cells\": \"\", \"source\": \"own\", \"ev\": \"frame\", \"t\": 1796575091.84}",
    "{\"cam\": \"roland\", \"n\": 15, \"w\": 960, \"h\": 540, \"rgb\": \"/dev/shm/atari-cams-1000/roland-960x540.rgb\", \"cols\": 0, \"rows\": 0, \"cells\": \"\", \"source\": \"own\", \"ev\": \"frame\", \"t\": 1796575091.864}",
    "{\"cam\": \"atari\", \"n\": 22, \"w\": 711, \"h\": 493, \"rgb\": \"/dev/shm/atari-cams-1000/atari-711x493.rgb\", \"cols\": 0, \"rows\": 0, \"cells\": \"\", \"source\": \"own\", \"ev\": \"frame\", \"t\": 1796575093.118}",
    "{\"state\": \"stopped\", \"reason\": \"stop\", \"still_closing\": 0, \"ev\": \"cams\", \"t\": 1796575094.898}",
  ] },
  status_busy: { argv: ["cams.py", "status"], code: 0, lines: [
    "{\"state\": \"none\", \"pid\": null, \"frames\": \"/dev/shm/atari-cams-1000\", \"ev\": \"cams\", \"t\": 1796575096.571}",
    "{\"text\": \"camera feed of the mod: not running (/atari cam start)\", \"ev\": \"log\", \"t\": 1796575096.571}",
    "{\"cam\": \"atari\", \"name\": \"Atari 1040ST\", \"device\": \"/dev/v4l/by-path/pci-0000:00:14.0-usb-0:1.1:1.0-video-index0\", \"present\": true, \"state\": \"free\", \"source\": null, \"frame\": null, \"age_s\": null, \"holder\": null, \"zoom\": [0.236, 0.31, 0.792, 0.995], \"ev\": \"cam\", \"t\": 1796575096.63}",
    "{\"text\": \"Atari 1040ST camera: free: nothing reads it now\", \"ev\": \"log\", \"t\": 1796575096.63}",
    "{\"cam\": \"roland\", \"name\": \"Roland VS-1680\", \"device\": \"/dev/v4l/by-path/pci-0000:00:14.0-usb-0:5.1:1.0-video-index0\", \"present\": true, \"state\": \"busy\", \"source\": null, \"frame\": null, \"age_s\": null, \"holder\": \"ffmpeg (pid 1303125), started by capture.py\", \"zoom\": [0.47, 0.22, 0.735, 0.665], \"ev\": \"cam\", \"t\": 1796575096.672}",
    "{\"text\": \"Roland VS-1680 camera: held by ffmpeg (pid 1303125), started by capture.py, which shares no frame file this worker knows\", \"ev\": \"log\", \"t\": 1796575096.672}",
    "{\"text\": \"screen watcher: last health report 2026-12-06T15:28:59.583+00:00, camera receiving, newest event 1955\", \"ev\": \"log\", \"t\": 1796575096.672}",
  ] },
  shot_busy: { argv: ["cams.py", "shot", "--cam", "roland"], code: 2, lines: [
    "{\"cam\": \"roland\", \"ok\": false, \"error\": \"held by ffmpeg (pid 1303125), started by capture.py\", \"ev\": \"cam_shot\", \"t\": 1796575097.075}",
    "{\"text\": \"Roland VS-1680 camera: no picture: held by ffmpeg (pid 1303125), started by capture.py\", \"ev\": \"log\", \"t\": 1796575097.075}",
  ] },
  serve_busy: { argv: ["cams.py", "serve", "--mode", "cells", "--cols", "80", "--rows", "24", "--show", "both"], code: 0, lines: [
    "{\"state\": \"running\", \"pid\": 1304509, \"frames\": \"/dev/shm/atari-cams-1000\", \"cols\": 80, \"rows\": 24, \"mode\": \"cells\", \"show\": \"both\", \"zoom\": false, \"ev\": \"cams\", \"t\": 1796575097.24}",
    "{\"cam\": \"atari\", \"name\": \"Atari 1040ST\", \"state\": \"waiting\", \"source\": \"own\", \"detail\": \"opening the camera\", \"ev\": \"cam\", \"t\": 1796575097.246}",
    "{\"cam\": \"roland\", \"name\": \"Roland VS-1680\", \"state\": \"waiting\", \"source\": \"own\", \"detail\": \"opening the camera\", \"ev\": \"cam\", \"t\": 1796575097.252}",
    "{\"cam\": \"roland\", \"name\": \"Roland VS-1680\", \"state\": \"busy\", \"source\": null, \"detail\": \"held by ffmpeg (pid 1303125), started by capture.py\", \"ev\": \"cam\", \"t\": 1796575097.619}",
    "{\"cam\": \"atari\", \"name\": \"Atari 1040ST\", \"state\": \"live\", \"source\": \"own\", \"detail\": \"\", \"ev\": \"cam\", \"t\": 1796575097.979}",
    "{\"cam\": \"atari\", \"n\": 1, \"w\": 1280, \"h\": 720, \"rgb\": \"\", \"cols\": 80, \"rows\": 22, \"cells\": \"/dev/shm/atari-cams-1000/atari-cells-80x22.bin\", \"source\": \"own\", \"ev\": \"frame\", \"t\": 1796575097.979}",
    "{\"cam\": \"roland\", \"name\": \"Roland VS-1680\", \"state\": \"live\", \"source\": \"own\", \"detail\": \"\", \"ev\": \"cam\", \"t\": 1796575104.536}",
    "{\"cam\": \"roland\", \"n\": 1, \"w\": 1280, \"h\": 720, \"rgb\": \"\", \"cols\": 80, \"rows\": 22, \"cells\": \"/dev/shm/atari-cams-1000/roland-cells-80x22.bin\", \"source\": \"own\", \"ev\": \"frame\", \"t\": 1796575104.536}",
    "{\"state\": \"stopped\", \"reason\": \"stop\", \"still_closing\": 0, \"ev\": \"cams\", \"t\": 1796575107.386}",
  ] },
} as const

type Ev = Record<string, unknown>
const FRAMES = '/dev/shm/atari-cams-1000'
const text = (k: keyof typeof CAP) => CAP[k].lines.join('\n')
const logOf = (k: keyof typeof CAP) => CAP[k].lines.map(l => JSON.parse(l) as Ev).filter(e => e.ev === 'log').map(e => String(e.text))
/** the first line serve printed that fits */
function served(from: 'serve' | 'serve_busy', fits: (e: Ev) => boolean): string {
  const line = CAP[from].lines.find(l => fits(JSON.parse(l) as Ev))
  if (!line) throw new Error(`no captured ${from} line fits`)
  return line
}
const RUNNING = served('serve', e => e.ev === 'cams' && e.state === 'running')
const STOPPED = served('serve', e => e.ev === 'cams' && e.state === 'stopped')
const LIVE_LINE = { atari: served('serve', e => e.ev === 'cam' && e.cam === 'atari' && e.state === 'live'), roland: served('serve', e => e.ev === 'cam' && e.cam === 'roland' && e.state === 'live') }
const WAITING = [served('serve', e => e.ev === 'cam' && e.cam === 'atari' && e.state === 'waiting'), served('serve', e => e.ev === 'cam' && e.cam === 'roland' && e.state === 'waiting')]
/** serve's frame lines: cells at the grid it was started with and at the pane's, pixels whole and zoomed */
const frameOf = (cam: string, fits: (e: Ev) => boolean) => served('serve', e => e.ev === 'frame' && e.cam === cam && fits(e))
const CELLS_80 = { atari: frameOf('atari', e => e.cols === 80), roland: frameOf('roland', e => e.cols === 80) }
const CELLS_108 = { atari: frameOf('atari', e => e.cols === 108), roland: frameOf('roland', e => e.cols === 108) }
const PIXELS = { atari: frameOf('atari', e => e.w === 960), roland: frameOf('roland', e => e.w === 960) }
const ZOOMED = frameOf('atari', e => e.w === 711)
/** a captured frame line again, as serve prints the next picture: only its number moves */
const again = (line: string, n: number) => JSON.stringify({ ...(JSON.parse(line) as Ev), n })
const PID = (JSON.parse(RUNNING) as { pid: number }).pid
const SHOTS = CAP.shot_both.lines.map(l => JSON.parse(l) as Ev).filter(e => e.ev === 'cam_shot').map(e => String(e.jpg))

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
function cellsFile(cols: number, rows: number): string {
  const w = new Uint32Array(cols * rows * 3)
  for (let i = 0; i < cols * rows; i++) { w[i * 3] = 0x2580; w[i * 3 + 1] = 0xffffff; w[i * 3 + 2] = 0x000000 }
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
    /** Send, then wait until the mod has handled it: it asks for more with nothing queued. */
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
  blit?: (e: Record<string, unknown>) => Record<string, unknown>
  /** exit code and lines of `cams.py ARGS`, in place of the captured ones */
  verb?: (args: string[]) => { code: number; lines: string } | undefined
  /** the cameras value an earlier copy of the mod left in the store */
  stale?: Record<string, unknown>
}
type Seen = {
  ran: string[][]; spawned: string[][]; blits: Record<string, unknown>[]; sets: string[]; reads: string[]; views: string[]
  log: { text: string; level: string }[]; cameras?: Record<string, unknown>
}

/** `cams.py view` answers with the view it was given: the captured line, at those values */
function viewLine(args: string[]): string {
  const at = (flag: string) => args[args.indexOf(flag) + 1] ?? ''
  return JSON.stringify({ ...(JSON.parse(CAP.view_pixels.lines[0] ?? '{}') as Ev), cols: Number(at('--cols')), rows: Number(at('--rows')), mode: at('--mode'), show: at('--show'), zoom: at('--zoom') === '1' })
}

function engine(on: On, rig: Rig): Seen {
  const seen: Seen = { ran: [], spawned: [], blits: [], sets: [], reads: [], views: [], log: [] }
  let serving = false
  on('env.get', (_, e) => ({ value: e.name === 'HOME' ? '/home/user' : rig.env?.[e.name] }))
  on('fs.read', (_, e) => {
    seen.reads.push(e.path)
    const m = /(?:atari|roland)-cells-(\d+)x(\d+)\.bin$/.exec(e.path)
    if (m) return { value: { base64: cellsFile(Number(m[1]), Number(m[2])) } }
    return { deny: `no such file: ${e.path}` }
  })
  on('command.register', () => ({ value: { command: 'atari' } }))
  on('tool.register', () => ({ value: { tool: TOOL } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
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
  on('state.set', ($, e, next) => {
    const key = (e as unknown as { key?: string }).key
    seen.sets.push(String(key))
    const stored = (e as unknown as { value?: { value?: unknown } }).value?.value
    if (key === 'view') seen.views.push(String(stored))
    if (key === 'log') seen.log = stored as Seen['log']
    if (key === 'cameras') {
      stale = undefined
      seen.cameras = stored as Record<string, unknown>
    }
    return next(e)
  })
  on('state.get', async ($, e, next) => {
    const got = await next(e)
    if (stale && (e as unknown as { key?: string }).key === 'cameras') {
      const read = (got as { value?: { version?: number } }).value
      return { value: { ...read, value: { shape: 'cameras-1', value: stale } } } as unknown as typeof got
    }
    return got
  })
  on('process.run', (_, e) => {
    const argv = [...(e as unknown as { argv: string[] }).argv]
    seen.ran.push(argv)
    let out = '', code = 0
    const at = argv.findIndex(a => a.endsWith('/cams.py'))
    if (at >= 0) {
      const args = argv.slice(at + 1)
      const own = rig.verb?.(args)
      if (own) {
        out = own.lines
        code = own.code
      } else if (args[0] === 'view') {
        out = serving ? viewLine(args) : text('view_none')
        code = serving ? 0 : CAP.view_none.code
      } else if (args[0] === 'stop') {
        out = serving ? text('stop') : text('stop_none')
        if (serving) { serving = false; rig.serve.send(STOPPED); rig.serve.end(0) }
      } else {
        const k = args[0] === 'status' ? (serving ? 'status_running' : 'status_none') : args[0] === 'shot' ? (args.includes('--zoom') ? 'shot_roland_zoom' : 'shot_both') : 'events_2'
        out = text(k)
        code = CAP[k].code
      }
    } else if (argv.some(a => a.endsWith('/card.py')) && argv.includes('detect')) {
      out = JSON.stringify({ ev: 'cartridge', host: '192.0.2.10', mode: 'offline', version: null, detail: 'nothing answers' })
    }
    return { value: { exitCode: code, stdout: out ? out + '\n' : '', stderr: '', isStdoutTruncated: false, isStderrTruncated: false } }
  })
  on('process.spawn', async function* (_, e) {
    const argv = [...(e as unknown as { argv: string[] }).argv]
    seen.spawned.push(argv)
    if (argv.some(a => a.endsWith('/cams.py'))) {
      serving = true
      for (;;) {
        const item = await rig.serve.next()
        if ('end' in item) { serving = false; return { value: { code: item.end, signal: null } } }
        yield { stream: 'stdout' as const, text: item.text }
      }
    }
    await new Promise<void>(() => {})
    return { value: { code: 0, signal: null } }
  })
  return seen
}

const cmd = async ($: Engine, args: string) => (await $.command.run({ command: 'atari', args, ...TYPED })).text ?? ''
const tool = async ($: Engine, input: Record<string, unknown>) => String((await $.tool.call({ tool: TOOL, ...input } as never)).result)
const camCalls = (seen: Seen) => seen.ran.filter(a => a.some(x => x.endsWith('/cams.py'))).map(a => a.slice(a.findIndex(x => x.endsWith('/cams.py')) + 1))
const lastCam = (seen: Seen, verb: string) => camCalls(seen).filter(a => a[0] === verb).pop() ?? []
const serveArgv = (seen: Seen) => { const a = seen.spawned.find(x => x.some(y => y.endsWith('/cams.py'))) ?? []; return a.slice(a.findIndex(y => y.endsWith('/cams.py')) + 1) }
const texts = async (ui: { findAll: (q: { type: 'Text' }) => Promise<{ text?: string }[]> }) => (await ui.findAll({ type: 'Text' })).map(t => t.text ?? '')

/** Start the feed with the fake serve answering at once, as serve prints: running, then each camera opening. */
async function started($: Engine, serve: Serve, args = 'cam start'): Promise<string> {
  serve.send(RUNNING, ...WAITING)
  return cmd($, args)
}

/** A test that settles while serve's stream is still open (the kit's settle waits about a second for it each time). */
const LIVE = { timeoutMs: 20000 } as const

// ---------------------------------------------------------------- status, shot, events

test('cam status names each camera and who reads it, and the Cameras view shows it with no feed', async ($, on) => {
  const seen = engine(on, { serve: fakeServe() })
  await $.session.start(START)
  const reply = await cmd($, 'cam status')
  expect(reply.split('\n')).toEqual(logOf('status_none'))
  expect(reply).toMatch(/Atari 1040ST camera: free: nothing reads it now/)
  expect(lastCam(seen, 'status')).toEqual(['status'])
  await cmd($, 'view cameras')
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const all = await texts(ui)
  expect(all.some(t => /^No camera feed/.test(t))).toBe(true)
  expect(all.find(t => /^Atari 1040ST /.test(t))).toMatch(/free: nothing reads it/)
  expect(all.find(t => /^Roland VS-1680 /.test(t))).toMatch(/free: nothing reads it/)
  expect(await ui.find({ type: 'Raster' })).toBeUndefined()
  await ui.unmount()
})

test('cam shot returns the JPEG paths for Read and keeps them for the view; a wrong camera is refused before any worker runs', async ($, on) => {
  const seen = engine(on, { serve: fakeServe() })
  await $.session.start(START)
  const reply = await tool($, { action: 'cam_shot' })
  for (const jpg of SHOTS) expect(reply).toContain(jpg)
  expect(SHOTS.length).toBe(2)
  expect(reply).toMatch(/Read a JPEG to look at it\.$/)
  expect(lastCam(seen, 'shot')).toEqual(['shot', '--cam', 'both'])
  expect(seen.cameras?.shots).toEqual(SHOTS)
  await cmd($, 'cam shot roland --zoom --out /tmp/vs.jpg')
  expect(lastCam(seen, 'shot')).toEqual(['shot', '--cam', 'roland', '--zoom', '--out', '/tmp/vs.jpg'])
  const calls = camCalls(seen).length
  expect(await cmd($, 'cam shot juno')).toBe('/atari cam shot: the camera is both, atari or roland')
  expect(await tool($, { action: 'cam_shot', cam: 'roland', out: '-x.jpg' })).toMatch(/a path cannot start with '-'/)
  expect(camCalls(seen).length).toBe(calls)
})

test('a shot of a camera another program holds says who holds it, and claims no picture', async ($, on) => {
  const seen = engine(on, { serve: fakeServe(), verb: args => (args[0] === 'shot' ? { code: CAP.shot_busy.code, lines: text('shot_busy') } : undefined) })
  await $.session.start(START)
  const reply = await cmd($, 'cam shot roland')
  expect(reply).toMatch(/Roland VS-1680 camera: no picture: held by ffmpeg \(pid \d+\), started by capture\.py/)
  expect(reply).not.toMatch(/Read a JPEG/)
  expect(seen.cameras?.shots).toBeUndefined()
  expect(seen.log.some(l => l.level === 'warn' && /camera shot: .*no picture/.test(l.text))).toBe(true)
})

test('cam events asks the worker for that many of the watcher\'s events', async ($, on) => {
  const seen = engine(on, { serve: fakeServe() })
  await $.session.start(START)
  const reply = await cmd($, 'cam events 2')
  expect(lastCam(seen, 'events')).toEqual(['events', '--limit', '2'])
  expect(reply.split('\n')).toEqual(logOf('events_2'))
  await tool($, { action: 'cam_events' })
  expect(lastCam(seen, 'events')).toEqual(['events', '--limit', '12'])
})

// ---------------------------------------------------------------- start, hold, stop

test('cam start spawns cams.py serve, replies once serve says running, and switches the pane to the Cameras view', LIVE, async ($, on) => {
  mock.clock(on)
  const serve = fakeServe()
  const seen = engine(on, { serve })
  await $.session.start(START)
  const reply = await started($, serve)
  expect(reply).toMatch(/^camera feed running: both cameras, drawn as cells in the Cameras view \(7\)/)
  const argv = seen.spawned.find(a => a.some(x => x.endsWith('/cams.py'))) ?? []
  expect(argv.slice(0, 3)).toEqual(['/usr/bin/python3', '-I', expect.stringMatching(/\/scripts\/cams\.py$/)])
  expect(serveArgv(seen)).toEqual(CAP.serve.argv.slice(1))
  expect(seen.views.pop()).toBe('cameras')
  expect(seen.cameras?.state).toBe('running')
  expect(seen.cameras?.pid).toBe(PID)
  // a second start changes nothing
  expect(await cmd($, 'cam start')).toMatch(/already live in the Cameras view/)
  expect(seen.spawned.filter(a => a.some(x => x.endsWith('/cams.py'))).length).toBe(1)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await texts(ui)).some(t => t === `Camera feed running (pid ${PID})`)).toBe(true)
  await ui.unmount()
})

test('cam start takes the camera and the zoom, and refuses a wrong camera', LIVE, async ($, on) => {
  mock.clock(on)
  const serve = fakeServe()
  const seen = engine(on, { serve })
  await $.session.start(START)
  expect(await cmd($, 'cam start juno')).toBe('/atari cam start: the camera is both, atari or roland')
  expect(seen.spawned.length).toBe(0)
  serve.send(RUNNING)
  expect(await tool($, { action: 'cam_start', cam: 'roland', zoom: true })).toMatch(/camera feed running: the Roland VS-1680 camera, zoomed/)
  // one camera has the pane's height to itself
  expect(serveArgv(seen)).toEqual(['serve', '--mode', 'cells', '--cols', '80', '--rows', '51', '--show', 'roland', '--zoom'])
  expect(seen.cameras?.show).toBe('roland')
  expect(seen.cameras?.zoom).toBe(true)
})

test('a second serve is refused in the worker\'s words, and nothing is left held', LIVE, async ($, on) => {
  mock.clock(on)
  const serve = fakeServe()
  const seen = engine(on, { serve })
  await $.session.start(START)
  serve.send(text('serve_second'))
  serve.end(CAP.serve_second.code)
  expect(await cmd($, 'cam start')).toMatch(/^the camera feed did not start: the cameras are already being served \(pid \d+\): cams\.py stop first/)
  expect(seen.cameras?.state).toBe('stopped')
  // nothing held: a stop is the worker's own answer
  expect(await cmd($, 'cam stop')).toBe('no camera feed is running')
})

test('cam stop asks serve to end and says the cameras are free; with no feed it is the worker\'s answer', LIVE, async ($, on) => {
  mock.clock(on)
  const serve = fakeServe()
  const seen = engine(on, { serve })
  await $.session.start(START)
  expect(await cmd($, 'cam stop')).toBe('no camera feed is running')
  await started($, serve)
  await serve.feed(LIVE_LINE.atari, CELLS_80.atari)
  expect(await cmd($, 'cam stop')).toBe('camera feed stopped (stopped as asked); the cameras are free for the watcher and the viewer')
  expect(lastCam(seen, 'stop')).toEqual(['stop'])
  expect(seen.cameras?.state).toBe('stopped')
  expect(seen.cameras?.feeds).toEqual({})
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await texts(ui)).some(t => t === 'No camera feed: stopped as asked')).toBe(true)
  expect(await ui.find({ type: 'Raster' })).toBeUndefined()
  await ui.unmount()
})

test('session end ends the held feed, which frees the cameras', LIVE, async ($, on) => {
  mock.clock(on)
  const serve = fakeServe()
  const seen = engine(on, { serve })
  await $.session.start(START)
  await started($, serve)
  await $.session.end({ reason: 'prompt_input_exit', sessionId: 's1', resume: { id: 's1' } } as never)
  expect(lastCam(seen, 'stop')).toEqual(['stop'])
  expect(seen.cameras?.reason).toBe('the session ended')
})

test('a feed an earlier copy of the mod left running in the store is stopped at load', async ($, on) => {
  const seen = engine(on, { serve: fakeServe(), stale: { state: 'running', show: 'both', zoom: false, pid: 77, feeds: {}, at: 1 } })
  await $.session.start(START)
  expect(seen.cameras?.state).toBe('stopped')
  expect(seen.cameras?.reason).toBe('the mod reloaded')
})

// ---------------------------------------------------------------- pictures

test('cells: each camera is a Raster, a new frame is a blit with no state write, and the pane asks serve for its own grid once', LIVE, async ($, on) => {
  const clock = mock.clock(on)
  const serve = fakeServe()
  const seen = engine(on, { serve })
  await $.session.start(START)
  await started($, serve)
  await serve.feed(LIVE_LINE.roland, CELLS_80.roland, LIVE_LINE.atari, CELLS_80.atari)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  await clock.settle()
  const rasters = await ui.findAll({ type: 'Raster' })
  expect(rasters.map(r => [r.key, r.props.columns, r.props.rows])).toEqual([['camc-atari', 80, 22], ['camc-roland', 80, 22]])
  expect(rasters[0]?.props.cells).toBe(cellsFile(80, 22))
  expect((await texts(ui)).find(t => /^Atari 1040ST /.test(t))).toMatch(/live from the mod's own capture/)
  // the pane is 108 columns and 70 rows: two cameras get 32 rows each
  expect(camCalls(seen).filter(a => a[0] === 'view')).toEqual([['view', '--cols', '108', '--rows', '32', '--mode', 'cells', '--show', 'both', '--zoom', '0']])

  const sets = seen.sets.length
  const blits = seen.blits.length
  await serve.feed(again(CELLS_80.atari, 2))
  expect(seen.sets.length).toBe(sets)
  expect(seen.blits.slice(blits)).toEqual([{ requestId: 'atari-1040st', key: 'camc-atari', cells: cellsFile(80, 22) }])
  // serve's answer to the view: frames at the new grid are a redraw, then blits again
  await serve.feed(CELLS_108.atari, CELLS_108.roland)
  expect(seen.sets.length).toBe(sets)
  expect((await ui.findAll({ type: 'Raster' })).map(r => [r.key, r.props.columns, r.props.rows])).toEqual([['camc-atari', 108, 30], ['camc-roland', 108, 30]])
  const later = seen.blits.length
  await serve.feed(again(CELLS_108.roland, 99))
  expect(seen.blits.slice(later)).toEqual([{ requestId: 'atari-1040st', key: 'camc-roland', cells: cellsFile(108, 30) }])
  expect(camCalls(seen).filter(a => a[0] === 'view').length).toBe(1)
  expect((await cmd($, 'status'))).not.toMatch(/frame/)
  await ui.unmount()
})

test('pixels in kitty: each camera is an Image in a box of the picture\'s shape, repainted from serve\'s file', LIVE, async ($, on) => {
  const clock = mock.clock(on)
  const serve = fakeServe()
  const seen = engine(on, { serve, env: { KITTY_WINDOW_ID: '1' } })
  await $.session.start(START)
  expect(await started($, serve)).toMatch(/drawn as pixels/)
  expect(serveArgv(seen).slice(0, 3)).toEqual(['serve', '--mode', 'pixels'])
  await serve.feed(LIVE_LINE.atari, PIXELS.atari, LIVE_LINE.roland, PIXELS.roland)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  await clock.settle()
  const images = await ui.findAll({ type: 'Image' })
  expect(images.map(i => i.key)).toEqual(['cam-atari', 'cam-roland'])
  const n = (JSON.parse(PIXELS.atari) as { n: number }).n
  expect(images[0]?.props.source).toEqual({ file: `${FRAMES}/atari-960x540.rgb`, format: 'rgb', width: 960, height: 540, generation: n })
  // 960 x 540 in 108 columns: 30 rows of cells twice as tall as wide
  expect([images[0]?.props.columns, images[0]?.props.rows]).toEqual([108, 30])
  expect(await ui.find({ type: 'Raster' })).toBeUndefined()

  const sets = seen.sets.length
  const blits = seen.blits.length
  await serve.feed(again(PIXELS.atari, n + 1), again(PIXELS.atari, n + 2))
  expect(seen.sets.length).toBe(sets)
  // two frames in one piece of output fold to the newer one
  expect(seen.blits.slice(blits)).toEqual([{ requestId: 'atari-1040st', key: 'cam-atari', source: { file: `${FRAMES}/atari-960x540.rgb`, format: 'rgb', width: 960, height: 540, generation: n + 2 } }])
  // a zoomed picture has another shape: a redraw mounts it in its own box (711 x 493 fills 32 rows at 92 columns)
  await serve.feed(ZOOMED)
  const zoomed = await ui.find({ type: 'Image' })
  expect(zoomed?.props.source).toMatchObject({ file: `${FRAMES}/atari-711x493.rgb`, width: 711, height: 493 })
  expect([zoomed?.props.columns, zoomed?.props.rows]).toEqual([92, 32])
  await ui.unmount()
})

test('an Image the terminal draws as its alt sends the cameras to cells, and serve is asked for cells', LIVE, async ($, on) => {
  const clock = mock.clock(on)
  const serve = fakeServe()
  const seen = engine(on, { serve, env: { TERM_PROGRAM: 'ghostty' }, blit: () => ({ deny: 'the Image draws its alt here: the terminal draws neither kitty placeholder images (no) nor iTerm2 inline images (no)' }) })
  await $.session.start(START)
  await started($, serve)
  await serve.feed(LIVE_LINE.atari, PIXELS.atari)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  await clock.settle()
  expect(await ui.find({ type: 'Image' })).toBeDefined()
  const n = (JSON.parse(PIXELS.atari) as { n: number }).n
  await serve.feed(again(PIXELS.atari, n + 1))
  await clock.settle()
  expect(await ui.find({ type: 'Image' })).toBeUndefined()
  expect((await texts(ui)).find(t => /display: /.test(t))).toMatch(/display: cells.*draws its alt/)
  expect(lastCam(seen, 'view')).toEqual(['view', '--cols', '108', '--rows', '32', '--mode', 'cells', '--show', 'both', '--zoom', '0'])
  await serve.feed(CELLS_108.atari)
  expect((await ui.find({ type: 'Raster' }))?.key).toBe('camc-atari')
  await ui.unmount()
})

test('a surface that draws no pictures says so and still has the buttons', LIVE, async ($, on) => {
  mock.clock(on)
  const serve = fakeServe()
  engine(on, { serve })
  await $.session.start(START)
  await started($, serve)
  await serve.feed(LIVE_LINE.atari, CELLS_80.atari)
  const desk = await $.ui.mount({ ...PANE, surface: 'desktop' })
  expect((await desk.findAll({ type: 'Text' })).some(t => /the live pictures need the terminal/.test(t.text ?? ''))).toBe(true)
  expect(await desk.find({ type: 'Button', key: 'cam-shot' })).toBeDefined()
  await desk.unmount()
})

// ---------------------------------------------------------------- which camera, zoom

test('zoom and the camera choice reach a running feed as one view each; one camera gets the whole height', LIVE, async ($, on) => {
  const clock = mock.clock(on)
  const serve = fakeServe()
  const seen = engine(on, { serve })
  await $.session.start(START)
  // with no feed they are kept for the next start
  expect(await cmd($, 'cam zoom on')).toBe('cameras: both, zoomed to each camera\'s subject (no feed is running: /atari cam start)')
  expect(await cmd($, 'cam zoom')).toMatch(/the whole frame/)
  expect(await cmd($, 'cam zoom sideways')).toBe('/atari cam zoom: on, off, or nothing to switch')
  expect(await cmd($, 'cam show juno')).toBe('/atari cam show: both, atari or roland')
  expect(camCalls(seen).filter(a => a[0] === 'view').length).toBe(0)

  await started($, serve)
  await serve.feed(LIVE_LINE.atari, CELLS_80.atari)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  await clock.settle()
  expect(await tool($, { action: 'cam_zoom', value: 'on' })).toBe('cameras: both, zoomed to each camera\'s subject')
  await clock.settle()
  expect(lastCam(seen, 'view')).toEqual(['view', '--cols', '108', '--rows', '32', '--mode', 'cells', '--show', 'both', '--zoom', '1'])
  expect(await cmd($, 'cam show atari')).toBe('cameras: Atari 1040ST, zoomed to each camera\'s subject')
  await clock.settle()
  expect(lastCam(seen, 'view')).toEqual(['view', '--cols', '108', '--rows', '67', '--mode', 'cells', '--show', 'atari', '--zoom', '1'])
  expect((await ui.findAll({ type: 'Raster' })).map(r => r.key)).toEqual(['camc-atari'])
  // the buttons do the same
  await ui.press({ key: 'cam-zoom' })
  await clock.settle()
  expect(seen.cameras?.zoom).toBe(false)
  await ui.press({ key: 'cam-which' })
  await clock.settle()
  expect(seen.cameras?.show).toBe('roland')
  expect(lastCam(seen, 'view')).toEqual(['view', '--cols', '108', '--rows', '67', '--mode', 'cells', '--show', 'roland', '--zoom', '0'])
  await ui.unmount()
})

// ---------------------------------------------------------------- a camera another program holds

test('a camera another program holds is named busy with its holder while the other is live, and comes back when it is let go', LIVE, async ($, on) => {
  const clock = mock.clock(on)
  const serve = fakeServe()
  const seen = engine(on, { serve })
  await $.session.start(START)
  const busy = served('serve_busy', e => e.ev === 'cam' && e.cam === 'roland' && e.state === 'busy')
  serve.send(served('serve_busy', e => e.ev === 'cams' && e.state === 'running'))
  await cmd($, 'cam start')
  await serve.feed(busy, served('serve_busy', e => e.ev === 'cam' && e.cam === 'atari' && e.state === 'live'), served('serve_busy', e => e.ev === 'frame' && e.cam === 'atari'))
  expect(seen.log.some(l => l.level === 'warn' && /^Roland VS-1680 camera: held by ffmpeg \(pid \d+\), started by capture\.py$/.test(l.text))).toBe(true)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  await clock.settle()
  let all = await texts(ui)
  expect(all.find(t => /^Roland VS-1680 /.test(t))).toMatch(/busy: held by ffmpeg \(pid \d+\), started by capture\.py/)
  expect(all.some(t => /no picture: trying again every 3 s/.test(t))).toBe(true)
  expect((await ui.findAll({ type: 'Raster' })).map(r => r.key)).toEqual(['camc-atari'])
  // the holder ended: serve opened the camera at its next try
  await serve.feed(served('serve_busy', e => e.ev === 'cam' && e.cam === 'roland' && e.state === 'live'), served('serve_busy', e => e.ev === 'frame' && e.cam === 'roland'))
  all = await texts(ui)
  expect(all.find(t => /^Roland VS-1680 /.test(t))).toMatch(/live from the mod's own capture/)
  expect((await ui.findAll({ type: 'Raster' })).map(r => r.key)).toEqual(['camc-atari', 'camc-roland'])
  await ui.unmount()
})

test('cam status with a held camera folds who holds it into the view', async ($, on) => {
  engine(on, { serve: fakeServe(), verb: args => (args[0] === 'status' ? { code: 0, lines: text('status_busy') } : undefined) })
  await $.session.start(START)
  expect(await cmd($, 'cam status')).toMatch(/Roland VS-1680 camera: held by ffmpeg \(pid \d+\), started by capture\.py, which shares no frame file this worker knows/)
  await cmd($, 'view cameras')
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await texts(ui)).find(t => /^Roland VS-1680 /.test(t))).toMatch(/busy: held by ffmpeg \(pid \d+\), started by capture\.py/)
  await ui.unmount()
})

// ---------------------------------------------------------------- help, status

test('help lists the cam verbs, and /atari status has a line for the cameras', async ($, on) => {
  engine(on, { serve: fakeServe() })
  await $.session.start(START)
  const help = await cmd($, 'help cam')
  for (const verb of ['status', 'start', 'stop', 'show', 'zoom', 'shot', 'events']) expect(help).toMatch(new RegExp(`/atari cam ${verb}\\b`))
  expect(help).not.toContain('—')
  expect(await cmd($, 'status')).toMatch(/bench cameras: no feed \(\/atari cam start\); Atari not asked yet; VS-1680 not asked yet/)
  await cmd($, 'cam status')
  expect(await cmd($, 'status')).toMatch(/bench cameras: no feed \(\/atari cam start\); Atari free: nothing reads it; VS-1680 free: nothing reads it/)
})
