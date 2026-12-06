// The bench cameras (one on the Atari's monitor, one on the Roland VS-1680): `scripts/cams.py serve` held as a child
// of this module, its camera states folded into the `cameras` atom and its frames repainted with $.ui.blit, never
// through $.state; and the short verbs (status, shot, events) that are one worker call.
//
// Gaps / not covered: a V4L2 camera streams to one program at a time, so while the worker holds a camera the screen
// watcher (camera.sh) and the terminal viewer (atari-cams) cannot open it; the worker reads their frame files when
// they run first. Whether a refused Image blit means "this terminal draws no picture" is read from the engine's
// words, as in emu.ts. Nothing here looks at what a picture shows.
import { atom, read, update } from 'claude-code'

import type { AtariView, CamShow, CameraFeed, CamerasState } from '../types'
import { render } from './describe'
import type { Ran } from './describe'
import { emu, pictureMode, terminalPictures } from './emu'
import { CAMS_IDLE, EMU_IDLE, PANE, n, note, now, optNum, optStr, paneNote, quietLog, s, workerEnv } from './state'
import type { Dollar, Ev } from './state'
import { parseLines, run, workerArgv } from './work'

// The engine's scan wants each state value named in the file that reads or writes it: the same atoms as state.ts.
const view = atom({ plugin: 'atari-1040st', key: 'view' } as const, 'studio' as AtariView, { shape: 'view-1' })
const emulator = atom({ plugin: 'atari-1040st', key: 'emulator' } as const, EMU_IDLE, { shape: 'emulator-1' })
const cameras = atom({ plugin: 'atari-1040st', key: 'cameras' } as const, CAMS_IDLE, { shape: 'cameras-1' })

export const CAM_KEYS = ['atari', 'roland'] as const
export type CamKey = (typeof CAM_KEYS)[number]
export const CAM_NAMES: Record<CamKey, string> = { atari: 'Atari 1040ST', roland: 'Roland VS-1680' }
const SHOWS: readonly CamShow[] = ['both', 'atari', 'roland']

/** How long `cam start` waits for serve's first line before it answers anyway. */
const START_WAIT_MS = 10000
const STOP_WAIT_MS = 5000

export type CamFrame = { n: number; w: number; h: number; rgb: string; cols: number; rows: number; cells: string; source: string }
/** What the pane's last terminal draw put where a camera's picture goes. */
export type CamDrawn = { kind: 'pixels'; w: number; h: number } | { kind: 'cells'; cols: number; rows: number } | { kind: 'waiting' }
/** What serve is asked to render: the room a picture may take, its kind, which cameras, zoomed or not. */
export type CamView = { cols: number; rows: number; mode: 'pixels' | 'cells'; show: CamShow; zoom: boolean }

type Outcome = { kind: 'running' } | { kind: 'error'; error: string } | { kind: 'ended'; code: number | null; error?: string } | { kind: 'timeout' }
type Held = { kill: () => void; stopping?: string; done: boolean; ended: Promise<void>; started?: (o: Outcome) => void; stderr: string }

/** Module state, lost on a reload exactly as the child is. Frames live here and not in $.state. */
export const cams: {
  held: Held | null
  frames: Partial<Record<CamKey, CamFrame>>
  drawn: Partial<Record<CamKey, CamDrawn>> | null
  want: CamView | null
  asked: CamView | null
  viewing: boolean
  paneWidth: number
  paneRows: number
  lastDeny?: string
  viewError?: string
  reconciled: boolean
} = { held: null, frames: {}, drawn: null, want: null, asked: null, viewing: false, paneWidth: 0, paneRows: 0, reconciled: false }

export const camHeld = (): boolean => cams.held !== null && !cams.held.done

const isKey = (k: string): k is CamKey => k === 'atari' || k === 'roland'
const sameView = (a: CamView | null, b: CamView | null): boolean =>
  !!a && !!b && a.cols === b.cols && a.rows === b.rows && a.mode === b.mode && a.show === b.show && a.zoom === b.zoom

/**
 * The cell box of a w x h picture inside cols x rows, a cell twice as tall as wide (as scripts/cams.py fits its cell
 * grid): what an Image is mounted at, so the terminal's scaling keeps the picture's shape.
 */
export function camBox(w: number, h: number, cols: number, rows: number): { cols: number; rows: number } {
  let c = Math.max(1, Math.min(255, Math.floor(cols)))
  let r = Math.max(1, Math.round((c * h) / w / 2))
  if (r > rows) {
    r = Math.max(1, Math.floor(rows))
    c = Math.max(1, Math.min(c, Math.round((r * 2 * w) / h)))
  }
  return { cols: c, rows: Math.min(255, r) }
}

/** The rows one camera's picture may take in a pane `bodyRows` tall showing `count` cameras. */
export function camRows(bodyRows: number, count: number): number {
  return Math.max(8, Math.min(128, Math.floor(bodyRows / Math.max(1, count)) - 3))
}

const base64Length = (bytes: number): number => 4 * Math.ceil(bytes / 3)

/** The base64 cells of a frame's cell file, or undefined when it is gone or not the size the frame says. */
export async function readCamCells($: Dollar, f: CamFrame): Promise<string | undefined> {
  const got = await $.fs.read(f.cells, { as: 'bytes' }).catch(() => undefined)
  if (!got || typeof got.base64 !== 'string') return undefined
  return got.base64.length === base64Length(f.cols * f.rows * 12) ? got.base64 : undefined
}

function redraw($: Dollar): void {
  try { $.ui.invalidate('ui.render') } catch (err) { quietLog($, `cameras redraw: ${String(err)}`) }
}

/** The words of a worker's log and error lines: what cams.py says for a person. */
export function said(ran: Ran): string {
  const lines = ran.events.flatMap(ev => (ev.ev === 'log' ? [s(ev.text)] : ev.ev === 'error' ? [`ERROR: ${s(ev.error ?? ev.reason, 'unknown error')}`] : []))
  return lines.length ? lines.join('\n') : render(ran)
}

// ---------------------------------------------------------------- the view serve renders

/** Ask serve for the view the pane wants, once per change: never per draw, one call in flight. */
export async function syncCamView($: Dollar): Promise<void> {
  const want = cams.want
  if (!want || !camHeld() || cams.viewing || sameView(want, cams.asked)) return
  cams.viewing = true
  cams.asked = want
  try {
    const ran = await run($, 'cams.py', ['view', '--cols', String(want.cols), '--rows', String(want.rows), '--mode', want.mode, '--show', want.show, '--zoom', want.zoom ? '1' : '0'], 15000, false)
    const error = ran.code !== 0 ? `cams.py view: ${said(ran)}` : undefined
    if (error !== cams.viewError) {
      cams.viewError = error
      redraw($)
    }
  } finally {
    cams.viewing = false
  }
  if (!sameView(cams.want, cams.asked)) await syncCamView($)
}

// ---------------------------------------------------------------- frames

const unmounted = (deny: string): boolean => /is mounted there|^no-surface/.test(deny)

function blitResult($: Dollar, deny: string | undefined): void {
  const words = deny && !unmounted(deny) ? deny : undefined
  if (deny && !words) return
  if (words !== cams.lastDeny) {
    cams.lastDeny = words
    redraw($)
  }
}

/** An Image that draws its alt here sends the pictures to cells for this session, as the Emulator view does. */
async function denied($: Dollar, deny: string, fix?: string): Promise<void> {
  const alt = fix === 'tmux-passthrough' || /^the Image draws its alt here/.test(deny)
  if (alt && !emu.demoted && (await read($, emulator)).display === 'auto') {
    emu.demoted = fix === 'tmux-passthrough' ? `tmux holds pictures back: turn on its allow-passthrough and focus-events (${deny})` : deny
    cams.lastDeny = undefined
    quietLog($, `cameras: this terminal does not draw the pixel picture, cells from now on (${emu.demoted})`)
    return redraw($)
  }
  blitResult($, deny)
}

function asFrame(ev: Ev): { key: CamKey; f: CamFrame } | undefined {
  const key = s(ev.cam)
  const f = { n: n(ev.n), w: n(ev.w), h: n(ev.h), rgb: s(ev.rgb), cols: n(ev.cols), rows: n(ev.rows), cells: s(ev.cells), source: s(ev.source) }
  return isKey(key) && f.w > 0 && f.h > 0 && (f.rgb.startsWith('/') || f.cells.startsWith('/')) ? { key, f } : undefined
}

/** One frame: repaint what the pane drew for that camera, with no state write. */
async function onFrame($: Dollar, h: Held, key: CamKey, f: CamFrame): Promise<void> {
  cams.frames[key] = f
  const d = cams.drawn?.[key]
  if (!d || cams.held !== h) return
  if (d.kind === 'waiting') return redraw($)
  if (d.kind === 'pixels') {
    // another shape (zoom on or off) or a cell frame: a redraw, not a blit
    if (!f.rgb || d.w !== f.w || d.h !== f.h) return redraw($)
    const r = await $.ui.blit({ requestId: PANE, key: `cam-${key}`, source: { file: f.rgb, format: 'rgb', width: f.w, height: f.h, generation: f.n } })
      .catch(err => ({ deny: `blit failed: ${String(err)}` }) as { deny?: string; fix?: string })
    if (r.deny) await denied($, r.deny, r.fix)
    else blitResult($, undefined)
    return
  }
  if (!f.cells || d.cols !== f.cols || d.rows !== f.rows) return redraw($)
  const cells = await readCamCells($, f)
  if (!cells) return
  const r = await $.ui.blit({ requestId: PANE, key: `camc-${key}`, cells }).catch(err => ({ deny: `blit failed: ${String(err)}` }) as { deny?: string })
  blitResult($, r.deny)
}

const FEED_STATES: readonly CameraFeed['state'][] = ['live', 'waiting', 'busy', 'absent', 'error', 'free']

function asFeed(ev: Ev): CameraFeed {
  return {
    name: s(ev.name), state: FEED_STATES.find(x => x === ev.state) ?? 'error', source: optStr(ev.source), detail: optStr(ev.detail),
    holder: optStr(ev.holder), at: now(),
  }
}

async function handle($: Dollar, h: Held, events: Ev[], errors: string[]): Promise<void> {
  const last: Partial<Record<CamKey, number>> = {}
  events.forEach((ev, i) => { if (ev.ev === 'frame' && isKey(s(ev.cam))) last[s(ev.cam) as CamKey] = i })
  for (let i = 0; i < events.length; i++) {
    const ev = events[i] ?? {}
    if (ev.ev === 'frame') {
      const got = asFrame(ev)
      if (got && last[got.key] === i) await onFrame($, h, got.key, got.f)
    } else if (ev.ev === 'cam') {
      const key = s(ev.cam)
      if (!isKey(key)) continue
      const feed = asFeed(ev)
      await update($, cameras, (x): CamerasState => ({ ...x, feeds: { ...x.feeds, [key]: feed } }))
      if (feed.state === 'busy' || feed.state === 'absent' || feed.state === 'error') await note($, `${CAM_NAMES[key]} camera: ${feed.detail ?? feed.state}`, 'warn')
    } else if (ev.ev === 'cams' && ev.state === 'running') {
      await update($, cameras, (x): CamerasState => ({ ...x, state: 'running', pid: optNum(ev.pid), reason: undefined, error: undefined, at: now() }))
      h.started?.({ kind: 'running' })
    } else if (ev.ev === 'cams' && ev.state === 'stopped') {
      await update($, cameras, (x): CamerasState => ({ ...x, state: 'stopped', reason: h.stopping ?? s(ev.reason, 'stopped'), pid: undefined, at: now() }))
    } else if (ev.ev === 'error') {
      const error = s(ev.error ?? ev.reason, 'unknown error')
      errors.push(error)
      await update($, cameras, (x): CamerasState => ({ ...x, error }))
      await note($, `cameras: ${error}`, 'error')
      h.started?.({ kind: 'error', error })
    }
  }
}

async function serveLoop($: Dollar, h: Held, argv: string[], ended: () => void): Promise<void> {
  const errors: string[] = []
  let code: number | null = null
  let failed: string | undefined
  try {
    const child = $.process.spawn({ argv, env: workerEnv() })
    h.kill = () => { void child.return(undefined as never).catch(() => undefined) }
    let buffer = ''
    for await (const chunk of child) {
      if (chunk.stream !== 'stdout') {
        h.stderr = (h.stderr + chunk.text).slice(-4000)
        continue
      }
      buffer += chunk.text
      const lines = buffer.split('\n')
      buffer = lines.pop() ?? ''
      await handle($, h, parseLines(lines.join('\n')), errors)
    }
    await handle($, h, parseLines(buffer), errors)
    code = (await child.result.catch(() => ({ code: null }))).code
  } catch (err) {
    failed = `cams.py serve could not run: ${String(err)}`
  } finally {
    h.done = true
    if (cams.held === h) {
      cams.held = null
      cams.asked = null
      cams.frames = {}
    }
    const tail = h.stderr.trim().split('\n').slice(-3).join(' ').slice(-400)
    const why = failed ?? errors[errors.length - 1] ?? (tail ? `the camera feed ended (exit ${String(code)}): ${tail}` : `the camera feed ended (exit ${String(code)})`)
    try {
      await update($, cameras, (x): CamerasState => ({
        ...x, state: 'stopped', reason: h.stopping ?? (x.state === 'stopped' && x.reason && code === 0 ? x.reason : why), pid: undefined, feeds: {}, at: now(),
      }))
      if (!h.stopping && code !== 0) await note($, `cameras: ${why}`, 'error')
    } catch (err) {
      quietLog($, `cameras end: ${String(err)}`)
    }
    h.started?.({ kind: 'ended', code, error: failed ?? errors[errors.length - 1] ?? (tail || undefined) })
    ended()
  }
}

function within($: Dollar, p: Promise<unknown>, ms: number): Promise<boolean> {
  return new Promise<boolean>(resolve => {
    const timer = $.clock.after(ms, () => resolve(false))
    void p.then(() => { timer.cancel(); resolve(true) })
  })
}

// ---------------------------------------------------------------- the verbs

export function asShow(v: unknown): CamShow | undefined {
  const want = String(v ?? '').trim().toLowerCase()
  return SHOWS.find(x => x === want)
}

export const CAMS_ALREADY = 'the cameras are already live in the Cameras view: /atari cam stop ends the feed, /atari cam show | zoom change it'

/** Start serve and hold it. Answers when serve says it runs, with its words when it fails, or after START_WAIT_MS. */
export async function camStart($: Dollar, i: { show?: string; zoom?: boolean } = {}): Promise<string> {
  if (camHeld()) return CAMS_ALREADY
  if (i.show !== undefined && i.show !== '' && !asShow(i.show)) return '/atari cam start: the camera is both, atari or roland'
  const was = await read($, cameras)
  const show = asShow(i.show) ?? was.show
  const zoom = i.zoom ?? was.zoom
  const mode = pictureMode(await read($, emulator), await terminalPictures($)).mode
  const want: CamView = {
    cols: Math.max(10, Math.min(255, cams.paneWidth || 80)), rows: camRows(cams.paneRows || 54, show === 'both' ? 2 : 1), mode, show, zoom,
  }
  if (camHeld()) return CAMS_ALREADY
  let ended = () => {}
  const h: Held = { kill: () => {}, done: false, stderr: '', ended: new Promise<void>(resolve => { ended = resolve }) }
  cams.held = h
  cams.asked = want
  cams.frames = {}
  cams.lastDeny = cams.viewError = undefined
  const outcome = new Promise<Outcome>(resolve => { h.started = o => { h.started = undefined; resolve(o) } })
  try {
    await update($, cameras, (x): CamerasState => ({ ...x, state: 'starting', show, zoom, reason: undefined, error: undefined, pid: undefined, feeds: {}, at: now() }))
    await update($, view, (): AtariView => 'cameras')
  } catch (err) {
    cams.held = null
    throw err
  }
  const args = ['serve', '--mode', want.mode, '--cols', String(want.cols), '--rows', String(want.rows), '--show', show, ...(zoom ? ['--zoom'] : [])]
  void serveLoop($, h, workerArgv('cams.py', args), ended).catch(err => quietLog($, `cameras: ${String(err)}`))
  const timer = $.clock.after(START_WAIT_MS, () => h.started?.({ kind: 'timeout' }))
  const o = await outcome
  timer.cancel()
  const which = show === 'both' ? 'both cameras' : `the ${CAM_NAMES[show]} camera`
  if (o.kind === 'running') {
    return `camera feed running: ${which}${zoom ? ', zoomed' : ''}, drawn as ${mode} in the Cameras view (7). ` +
      `/atari cam shot saves a JPEG for Read; /atari cam stop frees the cameras for the watcher and the viewer.${await paneNote($)}`
  }
  if (o.kind === 'timeout') return `the camera feed has said nothing after ${START_WAIT_MS / 1000} s; it keeps going, and /atari cam stop ends it.${await paneNote($)}`
  if (o.kind === 'error') {
    await within($, h.ended, STOP_WAIT_MS)
    return `the camera feed did not start: ${o.error}`
  }
  return `the camera feed did not start: ${o.error ?? 'the worker ended without a word'} (exit ${String(o.code)})`
}

/** Ask serve to end; when it has not after STOP_WAIT_MS, end the child. With none held, the worker's own answer. */
export async function camStop($: Dollar, why = 'stopped as asked'): Promise<string> {
  const h = camHeld() ? cams.held : null
  if (h) h.stopping = why
  const ran = await run($, 'cams.py', ['stop'], 15000, false)
  if (!h) return said(ran)
  let forced = false
  if (!(await within($, h.ended, STOP_WAIT_MS))) {
    forced = true
    h.kill()
    await within($, h.ended, 3000)
  }
  return `camera feed stopped (${why}); the cameras are free for the watcher and the viewer` + (forced ? '; the worker did not end when asked, so its process was ended' : '')
}

export async function camSessionEnd($: Dollar): Promise<void> {
  const h = camHeld() ? cams.held : null
  if (!h) return
  h.stopping = 'the session ended'
  await run($, 'cams.py', ['stop'], 3000, false).catch(() => undefined)
  // serve ends its captures before it goes: wait for that, so the cameras are free when the session is gone
  if (!(await within($, h.ended, 2000))) h.kill()
}

/** Once per load: an atom an earlier copy of the mod left running, with no child here, is stopped. */
export async function camReconcile($: Dollar): Promise<void> {
  if (cams.reconciled) return
  cams.reconciled = true
  if (camHeld()) return
  await update($, cameras, (x): CamerasState => (!camHeld() && (x.state === 'running' || x.state === 'starting')
    ? { ...x, state: 'stopped', reason: 'the mod reloaded', pid: undefined, feeds: {}, at: now() } : x))
}

/** `/atari cam show both|atari|roland` and `/atari cam zoom on|off`: kept for the next start, sent to a running feed. */
export async function camSet($: Dollar, change: { show?: CamShow; zoom?: boolean }): Promise<string> {
  await update($, cameras, (x): CamerasState => ({ ...x, show: change.show ?? x.show, zoom: change.zoom ?? x.zoom }))
  const c = await read($, cameras)
  // a feed nobody draws (the pane hidden, another page) still gets the change
  if (camHeld() && cams.asked) {
    cams.want = { ...(cams.want ?? cams.asked), show: c.show, zoom: c.zoom }
    await syncCamView($)
  }
  return `cameras: ${c.show === 'both' ? 'both' : CAM_NAMES[c.show]}, ${c.zoom ? 'zoomed to each camera\'s subject' : 'the whole frame'}` +
    (camHeld() ? '' : ' (no feed is running: /atari cam start)')
}

export async function camZoom($: Dollar, word: string): Promise<string> {
  const w = word.trim().toLowerCase()
  const cur = (await read($, cameras)).zoom
  if (w !== '' && w !== 'on' && w !== 'off' && w !== 'toggle') return '/atari cam zoom: on, off, or nothing to switch'
  return camSet($, { zoom: w === 'on' ? true : w === 'off' ? false : !cur })
}

/** One JPEG a camera, for Read: the frame a running feed has, else one capture. */
export async function camShot($: Dollar, i: { show?: string; zoom?: boolean; out?: string }): Promise<string> {
  const cam = i.show === undefined || i.show === '' ? 'both' : asShow(i.show)
  if (!cam) return '/atari cam shot: the camera is both, atari or roland'
  if (i.out?.startsWith('-')) return `/atari cam shot: a path cannot start with '-' (it would be read as an option)`
  const ran = await run($, 'cams.py', ['shot', '--cam', cam, ...(i.zoom ? ['--zoom'] : []), ...(i.out ? ['--out', i.out] : [])], 40000, false)
  const shots = ran.events.flatMap(ev => (ev.ev === 'cam_shot' && ev.ok === true && optStr(ev.jpg) ? [s(ev.jpg)] : []))
  if (shots.length) await update($, cameras, (x): CamerasState => ({ ...x, shots }))
  const text = said(ran)
  await note($, `camera shot: ${shots.length ? shots.join(', ') : text.split('\n')[0] ?? 'nothing saved'}`, shots.length ? 'ok' : 'warn')
  return shots.length ? `${text}\nRead a JPEG to look at it.` : text
}

/** Each camera: there or not, who feeds it, who holds it. Kept for the Cameras view when no feed runs. */
export async function camStatus($: Dollar): Promise<string> {
  const ran = await run($, 'cams.py', ['status'], 20000, false)
  if (!camHeld()) {
    const feeds: Record<string, CameraFeed> = {}
    for (const ev of ran.events) if (ev.ev === 'cam' && isKey(s(ev.cam))) feeds[s(ev.cam)] = asFeed(ev)
    if (Object.keys(feeds).length) await update($, cameras, (x): CamerasState => ({ ...x, feeds, at: now() }))
  }
  return said(ran)
}

export async function camEvents($: Dollar, limit?: number): Promise<string> {
  const k = Math.max(1, Math.min(200, Math.round(limit ?? 12)))
  return said(await run($, 'cams.py', ['events', '--limit', String(k)], 20000, false))
}
