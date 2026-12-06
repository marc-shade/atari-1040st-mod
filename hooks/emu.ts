// The emulated ST: `scripts/emu.py serve` held as a child of this module (outside the job slot), its sparse events
// folded into the `emulator` atom and its frames repainted with $.ui.blit, never through $.state.
//
// Gaps / not covered: whether a deny of $.ui.blit means "the Image draws its alt" is read from the words the engine
// gives (`the Image draws its alt here`, seen in Claude Code 2.1.332) and from the documented `fix` code; the words
// are not a documented contract and may change. How the host ends a serve child (the signal) at a reload or a
// session end is the engine's: serve must take Hatari with it on any signal (its own contract).
import { atom, read, update } from 'claude-code'

import type {
  AtariTarget, AtariView, CardListing, CartridgeState, DeviceInfo, DevopsState, EmuDisplay, EmuStyle, EmulatorState, RemoteState, TargetFallback,
} from '../types'
import { asCart, describe, render } from './describe'
import { EMU_GROUPS, EMU_IDLE, PANE, cfg, imagesDir, n, note, now, optNum, optStr, paneNote, quietLog, realRoute, s, workerEnv } from './state'
import type { Dollar, Ev, Route } from './state'
import { parseLines, run, workerArgv } from './work'

// The engine's scan wants each state value named in the file that reads or writes it: the same atoms as state.ts.
const view = atom({ plugin: 'atari-1040st', key: 'view' } as const, 'studio' as AtariView, { shape: 'view-1' })
const emulator = atom({ plugin: 'atari-1040st', key: 'emulator' } as const, EMU_IDLE, { shape: 'emulator-1' })
const target = atom({ plugin: 'atari-1040st', key: 'target' } as const, 'st' as AtariTarget, { shape: 'target-1' })
const fallback = atom({ plugin: 'atari-1040st', key: 'fallback' } as const, null as TargetFallback, { shape: 'fallback-1' })
const cartridge = atom({ plugin: 'atari-1040st', key: 'cartridge' } as const, null as CartridgeState, { shape: 'cartridge-1' })
const device = atom({ plugin: 'atari-1040st', key: 'device' } as const, null as DeviceInfo, { shape: 'device-1' })
const devops = atom({ plugin: 'atari-1040st', key: 'devops' } as const, null as DevopsState, { shape: 'devops-1' })
const listing = atom({ plugin: 'atari-1040st', key: 'listing' } as const, null as CardListing, { shape: 'listing-1' })
const remote = atom({ plugin: 'atari-1040st', key: 'remote' } as const, null as RemoteState, { shape: 'remote-1' })

/** How long `emu start` waits for serve's running event before it answers anyway. */
export const START_WAIT_MS = 45000
/** How long `emu stop` waits for serve to end after asking it, before it ends the child itself. */
const STOP_WAIT_MS = 5000

export type Frame = { n: number; w: number; h: number; rez: number; rgb: string; cols: number; rows: number; style: string; cells: string }
export type Grid = { cols: number; rows: number; style: EmuStyle }
/** What the pane's last terminal draw put where the screen goes. */
export type Drawn = { kind: 'pixels' } | { kind: 'cells'; cols: number; rows: number } | { kind: 'waiting' }

type Outcome = { kind: 'running'; ev: Ev } | { kind: 'error'; error: string } | { kind: 'ended'; code: number | null; error?: string } | { kind: 'timeout' }

/** One serve child. Told apart by the object, as a job slot holder is. */
export type Held = {
  /** ends the child's loop, which kills serve */
  kill: () => void
  /** a stop was asked: the words the pane shows when serve does not say why itself */
  stopping?: string
  done: boolean
  ended: Promise<void>
  started?: (o: Outcome) => void
  /** the newest frame serve reported */
  frame?: Frame
  stderr: string
}

/**
 * Module state, lost on a reload exactly as the child is (the host kills it with the module). Frames live here and
 * not in $.state: a state write per frame would redraw the whole pane.
 */
export const emu: {
  held: Held | null
  drawn: Drawn | null
  /** the cell grid the pane's last cells draw wanted, and the one serve was last asked to render */
  want: Grid | null
  asked: Grid | null
  viewing: boolean
  paneWidth: number
  paneRows: number
  term?: Promise<{ pixels: boolean; why: string }>
  termNow?: { pixels: boolean; why: string }
  /** the last refused blit, in the engine's words (not "nothing mounted"); cleared by the next blit that lands */
  lastDeny?: string
  /** the last failed `emu.py view`, in the worker's words; cleared when a later one works */
  viewError?: string
  /** why auto fell back to cells: an Image blit this terminal draws as its alt */
  demoted?: string
  reconciled: boolean
} = { held: null, drawn: null, want: null, asked: null, viewing: false, paneWidth: 0, paneRows: 0, reconciled: false }

export const emuHeld = (): boolean => emu.held !== null && !emu.held.done

// ---------------------------------------------------------------- pictures: which kind, what size

/**
 * Whether the terminal the session runs in draws an Image from a file: kitty and Ghostty do; iTerm2 draws a file
 * source as its alt, and tmux passes only bytes on (ImageProps), so both get cells. Read once per load.
 */
export function terminalPictures($: Dollar): Promise<{ pixels: boolean; why: string }> {
  emu.term ??= (async () => {
    const get = async (p: Promise<string | undefined>) => p.catch(() => undefined)
    const kitty = await get($.env.get('KITTY_WINDOW_ID'))
    const term = await get($.env.get('TERM'))
    const program = await get($.env.get('TERM_PROGRAM'))
    const tmux = await get($.env.get('TMUX'))
    let t: { pixels: boolean; why: string }
    if (tmux) t = { pixels: false, why: 'auto: inside tmux, which passes no picture file on (TMUX is set)' }
    else if (program === 'iTerm.app') t = { pixels: false, why: 'auto: iTerm2 draws a picture file as its alt (TERM_PROGRAM=iTerm.app)' }
    else if (kitty) t = { pixels: true, why: 'auto: kitty (KITTY_WINDOW_ID is set)' }
    else if (term === 'xterm-kitty') t = { pixels: true, why: 'auto: kitty (TERM=xterm-kitty)' }
    else if (program === 'ghostty' || term === 'xterm-ghostty') t = { pixels: true, why: `auto: Ghostty (${program === 'ghostty' ? 'TERM_PROGRAM=ghostty' : 'TERM=xterm-ghostty'})` }
    else t = { pixels: false, why: `auto: no kitty or Ghostty named in the environment (TERM_PROGRAM ${program ?? 'unset'}, TERM ${term ?? 'unset'})` }
    emu.termNow = t
    return t
  })()
  return emu.term
}

/** Pixels or cells for this state, and why, in words the pane shows. */
export function pictureMode(em: EmulatorState, term: { pixels: boolean; why: string }): { mode: 'pixels' | 'cells'; why: string } {
  if (em.display === 'pixels') return { mode: 'pixels', why: 'set by /atari emu display pixels' }
  if (em.display === 'cells') return { mode: 'cells', why: 'set by /atari emu display cells' }
  if (emu.demoted) return { mode: 'cells', why: `auto, fell back for this session: ${emu.demoted}` }
  return { mode: term.pixels ? 'pixels' : 'cells', why: term.why }
}

/**
 * The cell grid for a pane `width` columns wide: the ST's 4:3 screen on cells twice as tall as wide is about
 * 0.375 rows a column; serve takes 20..256 columns and 8..128 rows. A pane too short for it gets a narrower picture.
 */
export function gridFor(width: number, bodyRows: number, style: EmuStyle): Grid {
  let cols = Math.max(20, Math.min(256, Math.floor(width)))
  let rows = Math.max(8, Math.floor((cols * 3) / 8))
  const most = Math.max(8, Math.min(128, Math.floor(bodyRows) - 2))
  if (rows > most) {
    rows = most
    cols = Math.max(20, Math.min(cols, Math.ceil((rows * 8) / 3)))
  }
  return { cols, rows, style }
}

/**
 * The cell style to draw with. A value stored before quad existed (no styleSet) holding braille holds that
 * version's default, not a choice, so it draws quad; half was only ever chosen and holds.
 */
export function cellStyle(em: EmulatorState): EmuStyle {
  if (em.style === 'half') return 'half'
  return em.style === 'braille' && em.styleSet === true ? 'braille' : 'quad'
}

const CELL_WORDS: Record<EmuStyle, string> = {
  quad: '2 x 2 solid blocks a cell in two colours: solid areas, the default',
  braille: '2 x 4 dots a cell in two colours: the finest detail, but dotted in most terminal fonts',
  half: 'two colours a cell, top and bottom: coarsest',
}

const sameGrid = (a: Grid | null, b: Grid | null): boolean => !!a && !!b && a.cols === b.cols && a.rows === b.rows && a.style === b.style
const base64Length = (bytes: number): number => 4 * Math.ceil(bytes / 3)

/** The base64 cells of a frame's cell file, or undefined when it is gone or not the size the frame says. */
export async function readCells($: Dollar, f: Frame): Promise<string | undefined> {
  const got = await $.fs.read(f.cells, { as: 'bytes' }).catch(() => undefined)
  if (!got || typeof got.base64 !== 'string') return undefined
  return got.base64.length === base64Length(f.cols * f.rows * 12) ? got.base64 : undefined
}

/**
 * Ask serve to render the cell grid the pane wants, once per change: never per draw, never twice for the same grid,
 * one call in flight. A failure is kept as words in the view; it is not retried until the wanted grid changes.
 */
export async function syncView($: Dollar): Promise<void> {
  const want = emu.want
  if (!want || !emuHeld() || emu.viewing || sameGrid(want, emu.asked)) return
  emu.viewing = true
  emu.asked = want
  try {
    const ran = await run($, 'emu.py', ['view', '--cols', String(want.cols), '--rows', String(want.rows), '--style', want.style], 15000, false)
    const error = ran.code !== 0 ? `emu.py view ${want.cols} x ${want.rows} ${want.style}: ${render(ran)}` : undefined
    if (error !== emu.viewError) {
      emu.viewError = error
      redraw($)
    }
  } finally {
    emu.viewing = false
  }
  if (!sameGrid(emu.want, emu.asked)) await syncView($)
}

function redraw($: Dollar): void {
  try { $.ui.invalidate('ui.render') } catch (err) { quietLog($, `emulator redraw: ${String(err)}`) }
}

function asFrame(ev: Ev): Frame | undefined {
  const f = {
    n: n(ev.n), w: n(ev.w), h: n(ev.h), rez: n(ev.rez), rgb: s(ev.rgb), cols: n(ev.cols), rows: n(ev.rows), style: s(ev.style), cells: s(ev.cells),
  }
  return f.w > 0 && f.h > 0 && f.rgb.startsWith('/') ? f : undefined
}

/** A blit refused because nothing of ours is mounted there (the pane is hidden or another view shows): nothing to say. */
const unmounted = (deny: string): boolean => /is mounted there|^no-surface/.test(deny)

/** The words of the last refused blit, shown in the view's status block; a redraw only when they change. */
function blitResult($: Dollar, deny: string | undefined): void {
  const words = deny && !unmounted(deny) ? deny : undefined
  if (deny && !words) return
  if (words !== emu.lastDeny) {
    emu.lastDeny = words
    redraw($)
  }
}

/**
 * A refused blit: an Image that draws its alt here demotes auto to cells until the mod reloads; any other refusal is
 * shown in the view. Kept in this module and shown by a redraw: a frame never writes $.state, not even this once.
 */
async function denied($: Dollar, deny: string, fix?: string): Promise<void> {
  const alt = fix === 'tmux-passthrough' || /^the Image draws its alt here/.test(deny)
  if (alt && !emu.demoted) {
    const em = await read($, emulator)
    if (em.display === 'auto') {
      emu.demoted = fix === 'tmux-passthrough' ? `tmux holds pictures back: turn on its allow-passthrough and focus-events (${deny})` : deny
      emu.lastDeny = undefined
      quietLog($, `emulator: this terminal does not draw the pixel picture, cells from now on (${emu.demoted})`)
      redraw($)
      return
    }
  }
  blitResult($, deny)
}

/** One frame: repaint what the pane drew, with no state write. */
async function onFrame($: Dollar, h: Held, f: Frame): Promise<void> {
  h.frame = f
  const d = emu.drawn
  if (!d || emu.held !== h) return
  if (d.kind === 'waiting') return redraw($)
  if (d.kind === 'pixels') {
    const r = await $.ui.blit({ requestId: PANE, key: 'emu-screen', source: { file: f.rgb, format: 'rgb', width: f.w, height: f.h, generation: f.n } })
      .catch(err => ({ deny: `blit failed: ${String(err)}` }) as { deny?: string; fix?: string })
    if (r.deny) await denied($, r.deny, r.fix)
    else blitResult($, undefined)
    return
  }
  // a grid other than the mounted one: a resize is a redraw, not a blit
  if (d.cols !== f.cols || d.rows !== f.rows) return redraw($)
  const cells = await readCells($, f)
  if (!cells) return
  const r = await $.ui.blit({ requestId: PANE, key: 'emu-cells', cells }).catch(err => ({ deny: `blit failed: ${String(err)}` }) as { deny?: string })
  blitResult($, r.deny)
  void syncView($).catch(err => quietLog($, `emulator view: ${String(err)}`))
}

function bool(v: unknown): boolean | undefined {
  return typeof v === 'boolean' ? v : undefined
}
function drivePath(v: unknown): string | null | undefined {
  return v === null ? null : optStr(v)
}
/** A drive's own copy flag from serve's a_copy / b_copy; a line without them: the start's --copy for a disk there. */
function driveCopy(ev: Ev, d: 'a' | 'b'): boolean | null {
  const k = `${d}_copy`
  if (k in ev) return bool(ev[k]) ?? null
  return drivePath(ev[d]) ? bool(ev.copy) ?? null : null
}

/** The sparse events: into the atom, and the start verb's waiter. */
async function onEmu($: Dollar, h: Held, ev: Ev): Promise<void> {
  const st = s(ev.state)
  if (st === 'starting') {
    await update($, emulator, (x): EmulatorState => ({
      ...x, state: 'starting', tos: optStr(ev.tos) ?? x.tos, monitor: optStr(ev.monitor) ?? x.monitor, mem: optNum(ev.mem) ?? x.mem,
      boot: optStr(ev.boot) ?? x.boot, copy: bool(ev.copy) ?? x.copy, at: now(),
    }))
  } else if (st === 'running') {
    await update($, emulator, (x): EmulatorState => ({
      ...x, state: 'running', reason: undefined, error: undefined, code: undefined, pid: optNum(ev.pid), tos: optStr(ev.tos), rom: optStr(ev.rom),
      romCrc: optStr(ev.rom_crc), monitor: optStr(ev.monitor), mem: optNum(ev.mem), boot: optStr(ev.boot), a: drivePath(ev.a) ?? null,
      b: drivePath(ev.b) ?? null, copy: bool(ev.copy), aCopy: driveCopy(ev, 'a'), bCopy: driveCopy(ev, 'b'), run: optStr(ev.run), frames: optStr(ev.frames),
      cart: asCart(ev.cart), at: now(),
    }))
    await note($, describe(ev).join(' '), 'ok')
    h.started?.({ kind: 'running', ev })
  } else if (st === 'status') {
    await update($, emulator, (x): EmulatorState => ({
      ...x, fps: optNum(ev.fps) ?? x.fps, speed: optNum(ev.speed) ?? x.speed, accessory: optStr(ev.accessory) ?? x.accessory,
      a: 'a' in ev ? drivePath(ev.a) ?? null : x.a, b: 'b' in ev ? drivePath(ev.b) ?? null : x.b,
      aCopy: 'a_copy' in ev ? bool(ev.a_copy) ?? null : x.aCopy, bCopy: 'b_copy' in ev ? bool(ev.b_copy) ?? null : x.bCopy,
      cart: 'cart' in ev ? asCart(ev.cart) : x.cart,
    }))
  } else if (st === 'stopped') {
    const reason = s(ev.reason, 'stopped')
    await update($, emulator, (x): EmulatorState => ({
      ...x, state: 'stopped', reason: reason === 'stop' ? h.stopping ?? 'stopped as asked' : reason, code: optNum(ev.code) ?? null, pid: undefined, at: now(),
    }))
    await note($, describe(ev).join(' '), reason === 'stop' ? 'info' : 'warn')
  }
}

/** One piece of serve's output: frames fold to the newest one in the piece. */
async function handle($: Dollar, h: Held, events: Ev[], errors: string[]): Promise<void> {
  let last = -1
  events.forEach((ev, i) => { if (ev.ev === 'frame') last = i })
  for (let i = 0; i < events.length; i++) {
    const ev = events[i] ?? {}
    if (ev.ev === 'frame') {
      if (i !== last) continue
      const f = asFrame(ev)
      if (f) await onFrame($, h, f)
    } else if (ev.ev === 'emu') {
      await onEmu($, h, ev)
    } else if (ev.ev === 'error') {
      const error = s(ev.error ?? ev.reason, 'unknown error')
      errors.push(error)
      await update($, emulator, (x): EmulatorState => ({ ...x, error }))
      await note($, `emulator: ${error}`, 'error')
      h.started?.({ kind: 'error', error })
    } else if (ev.ev === 'log') {
      await note($, `emulator: ${s(ev.text)}`, 'info')
    }
  }
}

/** The child's whole life: spawn serve, read it to its end, and say how it ended. */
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
    failed = `emu.py serve could not run: ${String(err)}`
  } finally {
    h.done = true
    if (emu.held === h) {
      emu.held = null
      emu.asked = null
    }
    const tail = h.stderr.trim().split('\n').slice(-3).join(' ').slice(-400)
    const why = failed ?? errors[errors.length - 1] ?? (tail ? `serve ended (exit ${String(code)}): ${tail}` : `serve ended (exit ${String(code)})`)
    try {
      await update($, emulator, (x): EmulatorState => {
        // serve said why it stopped: keep its words; otherwise ours
        const said = x.state === 'stopped' && x.reason
        return { ...x, state: 'stopped', reason: said ? x.reason : h.stopping ?? why, code, pid: undefined, fps: undefined, speed: undefined, accessory: undefined, cart: undefined, at: now() }
      })
      if (!h.stopping && code !== 0) await note($, `emulator: ${why}`, 'error')
    } catch (err) {
      quietLog($, `emulator end: ${String(err)}`)
    }
    // the emulated cartridge is gone with it, whatever ended it: its verbs go back to the real cartridge. An end
    // nobody asked for (a crash, serve's own end) also arms the one refusal (ruling 41); emu stop, /atari stop and
    // the session's end do not.
    try {
      const em = await read($, emulator)
      const cause = `${em.reason ?? why}, serve exit ${String(code)}`
      await targetBack($, h.stopping ? 'info' : 'warn', undefined, h.stopping ? undefined : cause)
    } catch (err) {
      quietLog($, `emulator end, target: ${String(err)}`)
    }
    h.started?.({ kind: 'ended', code, error: failed ?? errors[errors.length - 1] ?? (tail || undefined) })
    ended()
  }
}

/** Resolves true once `p` settles within `ms`, false when the time runs out first. */
function within($: Dollar, p: Promise<unknown>, ms: number): Promise<boolean> {
  return new Promise<boolean>(resolve => {
    const timer = $.clock.after(ms, () => resolve(false))
    void p.then(() => { timer.cancel(); resolve(true) })
  })
}

// ---------------------------------------------------------------- the verbs that are more than one worker call

export type StartInput = {
  image?: string; imageb?: string; tos?: string; mono?: boolean; mem?: number; floppy?: boolean; copy?: boolean; fps?: number
  /** the emulated cartridge (devops, the one serve has), how late it answers, and the one command it never answers */
  cart?: string; latency?: number; mute?: number
  /** the VS-1680 model on the ST's MIDI ports (serve --midi vs1680) and what it sends while its transport runs */
  vs1680?: boolean; sync?: string
  /** a DESKTOP.INF for C: in place of the mod's (serve --desk; TOS 1.04 reads C:'s, 1.00 under Hatari A:'s) */
  desk?: string
}

/** serve's own bounds for --cart-latency (CART_LATENCY_MAX_MS in scripts/emu.py) */
const CART_LATENCY_MAX_MS = 10000

/** A disk image a verb names: a bare file name is looked for in floppies/ under the data folder. */
export function imagePath(p: string): string {
  const t = p.trim()
  return t.includes('/') ? t : `${imagesDir()}/${t}`
}

export function startArgs(i: StartInput, grid: Grid): string[] | string {
  const word = (x: string | undefined) => (typeof x === 'string' && x.trim() ? x.trim() : undefined)
  for (const x of [i.image, i.imageb, i.tos]) {
    if (word(x)?.startsWith('-')) return `/atari emu start: a path cannot start with '-' (it would be read as an option)`
  }
  if (i.mem !== undefined && ![1, 2, 4].includes(i.mem)) return '/atari emu start: mem must be 1, 2 or 4 (MB)'
  if (i.fps !== undefined && !(Number.isInteger(i.fps) && i.fps >= 1 && i.fps <= 15)) return '/atari emu start: fps must be a whole number from 1 to 15'
  // the cartridge's options, checked as serve checks them, so a bad one starts no process
  const cart = i.cart === undefined ? undefined : String(i.cart).trim().toLowerCase()
  if (cart !== undefined && cart !== 'devops') return `/atari emu start: --cart takes devops (the cartridge app emulated), not "${String(i.cart)}"`
  if (!cart && (i.latency !== undefined || i.mute !== undefined)) return '/atari emu start: --cart-latency and --cart-mute need --cart devops (they act on the emulated cartridge)'
  if (i.latency !== undefined && !(Number.isInteger(i.latency) && i.latency >= 0 && i.latency <= CART_LATENCY_MAX_MS)) {
    return `/atari emu start: --cart-latency is a whole number of ms from 0 to ${CART_LATENCY_MAX_MS}`
  }
  if (i.mute !== undefined && !(Number.isInteger(i.mute) && i.mute >= 1)) return '/atari emu start: --cart-mute counts commands from 1 (that command gets no answer)'
  if (cart && i.mem !== undefined && i.mem !== 1) return '/atari emu start: --cart runs with 1 MB only (the cartridge code\'s breakpoint sites are known for a 1 MB ST); leave --mem out'
  const said = word(i.sync)
  if (said !== undefined && !i.vs1680) return '/atari emu start: --sync sets what the VS-1680 model sends: give --vs1680 with it'
  const sync = said === undefined ? undefined : ({ clock: 'Clock', mtc: 'MTC' } as Record<string, string>)[said.toLowerCase()]
  if (said !== undefined && !sync) return '/atari emu start: --sync is Clock or MTC'
  const a = word(i.image), b = word(i.imageb), tos = word(i.tos)
  // with --cart serve boots from A: (a blank disk when none is given); --boot hd is never passed
  return [
    'serve',
    ...(a ? ['--image', imagePath(a)] : []), ...(b ? ['--image-b', imagePath(b)] : []), ...(tos ? ['--tos', tos] : []),
    ...(i.mono ? ['--monitor', 'mono'] : []), ...(i.mem !== undefined ? ['--mem', String(i.mem)] : []), ...(i.floppy ? ['--boot', 'floppy'] : []),
    ...(i.copy ? ['--copy'] : []), ...(i.fps !== undefined ? ['--fps', String(i.fps)] : []),
    ...(cart ? ['--cart', cart] : []), ...(i.latency !== undefined ? ['--cart-latency', String(i.latency)] : []),
    ...(i.mute !== undefined ? ['--cart-mute', String(i.mute)] : []),
    ...(i.vs1680 ? ['--midi', 'vs1680', ...(sync ? ['--midi-sync', sync] : [])] : []),
    ...(i.desk && !i.floppy && !cart ? ['--desk', i.desk] : []),
    '--cols', String(grid.cols), '--rows', String(grid.rows), '--style', grid.style,
  ]
}

/**
 * Start serve and hold it outside the job slot. Answers when serve says running, or with its words when it fails
 * or ends first, or after START_WAIT_MS with the plain fact that it is still starting.
 */
export const EMU_ALREADY = 'the emulator is already running (one at a time): /atari emu stop first, or /atari emu insert to change its disk'

export async function emuStart($: Dollar, i: StartInput): Promise<string> {
  const already = EMU_ALREADY
  if (emuHeld()) return already
  // the grid the pane would want, when it has drawn once; serve's default otherwise
  const style = cellStyle(await read($, emulator))
  const grid = emu.paneWidth ? gridFor(emu.paneWidth, emu.paneRows || 40, style) : { cols: 80, rows: 30, style }
  const args = startArgs(i, grid)
  if (typeof args === 'string') return args
  // checked again and taken with no await between, so two starts at once cannot both pass
  if (emuHeld()) return already
  let ended = () => {}
  const h: Held = { kill: () => {}, done: false, stderr: '', ended: new Promise<void>(resolve => { ended = resolve }) }
  emu.held = h
  emu.asked = grid
  emu.lastDeny = emu.viewError = undefined
  const outcome = new Promise<Outcome>(resolve => { h.started = o => { h.started = undefined; resolve(o) } })
  try {
    // an emulator start ends the wait after an unasked end (ruling 41): the line goes, nothing is refused any more
    await update($, fallback, (): TargetFallback => null)
    await update($, emulator, (x): EmulatorState => ({
      ...x, state: 'starting', reason: undefined, error: undefined, code: undefined, pid: undefined, fps: undefined, speed: undefined, accessory: undefined, aCopy: undefined, bCopy: undefined, cart: undefined,
      a: args.includes('--image') ? args[args.indexOf('--image') + 1] ?? null : null, b: args.includes('--image-b') ? args[args.indexOf('--image-b') + 1] ?? null : null, at: now(),
    }))
    await update($, view, (): AtariView => 'emulator')
  } catch (err) {
    emu.held = null
    throw err
  }
  void serveLoop($, h, workerArgv('emu.py', args), ended).catch(err => quietLog($, `emulator: ${String(err)}`))
  const timer = $.clock.after(START_WAIT_MS, () => h.started?.({ kind: 'timeout' }))
  const o = await outcome
  timer.cancel()
  // every reply that points at the Emulator view asks for the pane, and says so when the engine keeps it off screen
  if (o.kind === 'running') {
    const withCart = asCart(o.ev.cart) ? `\n/atari target emu sends cart, card, st and rc to it; until then they reach the real cartridge at ${cfg.host}.` : ''
    return `${describe(o.ev).join('\n')}\nThe Emulator view (6) shows it live. /atari emu shot saves a PNG whose pixels are click coordinates; key, tap, type, click, dclick, drag, insert, eject, reset, stop.${withCart}${await paneNote($)}`
  }
  if (o.kind === 'timeout') return `the emulator is still starting after ${START_WAIT_MS / 1000} s: serve has not reported its first picture. It keeps going; the Emulator view shows when it runs, and /atari emu stop ends it.${await paneNote($)}`
  if (o.kind === 'error') {
    // serve exits after a refusal: wait briefly for its code
    await within($, h.ended, STOP_WAIT_MS)
    if (!h.done) return `serve reported an error while starting and is still running: ${o.error}. The Emulator view shows whether it comes up; /atari emu stop ends it.${await paneNote($)}`
    const em = await read($, emulator)
    return `the emulator did not start: ${o.error} (exit ${String(em.code)})`
  }
  return `the emulator did not start: ${o.error ?? 'serve ended without a word'} (exit ${String(o.code)})`
}

/**
 * Ask serve to end (it quits Hatari and frees its lock); when it has not ended after STOP_WAIT_MS, end the child.
 * With no child held, the worker's own answer: none running, or one started by hand ended.
 */
export async function emuStop($: Dollar, why = 'stopped as asked'): Promise<string> {
  const h = emuHeld() ? emu.held : null
  if (h) h.stopping = why
  const wasEmu = (await read($, target)) === 'emu'
  const ran = await run($, 'emu.py', ['stop'], 20000, false)
  if (!h) return render(ran)
  let forced = false
  if (!(await within($, h.ended, STOP_WAIT_MS))) {
    forced = true
    h.kill()
    await within($, h.ended, 3000)
  }
  // serve's end sets the target back; a child that has not reported its end yet must not leave it on emu either
  await targetBack($, 'info')
  const em = await read($, emulator)
  return `emulator stopped (${em.reason ?? why})` + (wasEmu ? `; the target is st again: ${REAL_AGAIN()}` : '') +
    (forced ? `; serve did not end when asked (${render(ran)}), so its process was ended` : '') +
    (h.done ? '' : '; its process has not reported its end yet')
}

/** Session end: ask serve to end, then end the child; the module unloading would kill it in any case. */
export async function emuSessionEnd($: Dollar): Promise<void> {
  const h = emuHeld() ? emu.held : null
  if (!h) return
  h.stopping = 'the session ended'
  await run($, 'emu.py', ['stop'], 3000, false).catch(() => undefined)
  if (!h.done) h.kill()
}

/**
 * Once per load: an atom an earlier copy of the mod left running, with no child here, is stopped, and a target it left
 * on emu goes back to st (that emulator, and its cartridge, ended with the earlier copy).
 */
export async function reconcile($: Dollar): Promise<void> {
  if (emu.reconciled) return
  emu.reconciled = true
  if (emuHeld()) return
  await update($, emulator, (x): EmulatorState => (!emuHeld() && (x.state === 'running' || x.state === 'starting')
    ? { ...x, state: 'stopped', reason: 'the mod reloaded', pid: undefined, fps: undefined, speed: undefined, accessory: undefined, cart: undefined, at: now() }
    : x))
  await targetBack($, 'warn', 'the mod reloaded, and the emulated cartridge with it', 'the mod reloaded, and the emulator with it')
}

// ---------------------------------------------------------------- the target: which cartridge cart, card, st and rc reach

const REAL_AGAIN = () => `cart, card, st and rc reach the real cartridge at ${cfg.host}`

/**
 * Set the target. When it moves, what the pane and the summary hold of a cartridge (which app runs, the DevOps
 * status, the card listing, Booster's device page, the accessory's last answer) described the other machine, so it
 * is cleared: nothing the emulated cartridge reported is shown as the real one's, or the other way round. Returns
 * whether it moved.
 */
async function moveTarget($: Dollar, to: AtariTarget): Promise<boolean> {
  const was = await read($, target)
  await update($, target, (): AtariTarget => to)
  if (was === to) return false
  await update($, cartridge, (): CartridgeState => null)
  await update($, devops, (): DevopsState => null)
  await update($, listing, (): CardListing => null)
  await update($, device, (): DeviceInfo => null)
  await update($, remote, (): RemoteState => null)
  return true
}

/**
 * Set the target back to st when it is emu: the note says why (by default, that the emulated cartridge ended).
 * `cause`, for an end nobody asked for, arms the one refusal (ruling 41). Returns whether it was emu.
 */
export async function targetBack($: Dollar, level: 'info' | 'warn', why = 'the emulated cartridge ended', cause?: string): Promise<boolean> {
  if ((await read($, target)) !== 'emu') return false
  await moveTarget($, 'st')
  if (cause) await update($, fallback, (): TargetFallback => ({ at: now(), cause }))
  await note($, `target is st again: ${why}; ${REAL_AGAIN()}` +
    (cause ? '. The next cart, card, st or rc command is refused once, so that it reaches the real cartridge only when repeated' : ''), level)
  return true
}

/** Session start: every session begins on the real cartridge. */
export async function targetAtStart($: Dollar): Promise<void> {
  await moveTarget($, 'st')
}

/** `card_rm` as the command line writes it: `card rm` */
const spoken = (action: string) => action.replace('_', ' ').replace(/_/g, '-')

/** The emulator's unasked end in one sentence: when the mod saw it, and why. */
export function fallbackText(f: NonNullable<TargetFallback>): string {
  return `The emulator ended at ${new Date(f.at).toISOString().slice(11, 19)} UTC (${f.cause}) while the target was emu, so the target is st again.`
}

/** The pane's line while the refusal is armed, and after it until the next cart, card, st or rc call. */
export function fallbackLine(f: NonNullable<TargetFallback>): string {
  return `${fallbackText(f)} ` + (f.refused
    ? `/atari ${spoken(f.refused)} was refused once; repeated, it goes to the real cartridge at ${cfg.host}, as every cart, card, st and rc command now does.`
    : `The next cart, card, st or rc command is refused once; the call after it goes to the real cartridge at ${cfg.host}.`)
}

/**
 * Target st after an unasked end: the first cart, card, st or rc action is refused once, naming the time and the
 * cause; the call after it, whatever it is, reaches the real cartridge and takes the line away. It writes state, so
 * only a verb or a button calls it (through routeFor), never a draw.
 */
async function afterUnaskedEnd($: Dollar, action: string): Promise<Route | string> {
  const f = await read($, fallback)
  if (!f) return realRoute()
  if (!f.refused) {
    await update($, fallback, (x): TargetFallback => x && { ...x, refused: action })
    await note($, `/atari ${spoken(action)} refused once: the emulator ended while the target was emu`, 'warn')
    return `/atari ${spoken(action)}: nothing was sent. ${fallbackText(f)} The next call goes to the real cartridge at ${cfg.host}: ` +
      `repeat it to send it there, or /atari emu start --cart devops and /atari target emu for the emulated one.`
  }
  await update($, fallback, (): TargetFallback => null)
  await note($, `/atari ${spoken(action)}${f.refused === action ? ' repeated' : ''}: it goes to the real cartridge at ${cfg.host}`, 'info')
  return realRoute()
}

/**
 * The emulated cartridge's address when one answers now (an emulator this module holds, running, with an interface).
 * A lookup with no write: what the pane's header uses in place of routeFor.
 */
export function liveCart(em: EmulatorState): string | undefined {
  return emuHeld() && em.state === 'running' ? em.cart?.api : undefined
}

/**
 * The cartridge a verb of `group` reaches: the configured one, unless the target is emu and the group is cart, card,
 * st or rc. Under emu with no emulated cartridge answering, a refusal in words: never the real cartridge instead.
 * After an unasked end of the emulator, the first `action` of those groups is refused once (afterUnaskedEnd).
 */
export async function routeFor($: Dollar, group: string, action: string = group): Promise<Route | string> {
  if (!EMU_GROUPS.has(group)) return realRoute()
  if ((await read($, target)) !== 'emu') return afterUnaskedEnd($, action)
  const h = emu.held
  const api = liveCart(await read($, emulator))
  if (!h || !api) {
    return `/atari ${group}: nothing was sent. The target is emu, but no emulated cartridge answers now; ` +
      `/atari target st sends ${group} to the real cartridge at ${cfg.host}, /atari emu start --cart devops starts one`
  }
  return { host: api, emu: true, alive: () => emu.held === h && !h.done }
}

/** `/atari target emu|st` */
export async function setTarget($: Dollar, to: string): Promise<string> {
  const want = to.trim().toLowerCase()
  if (want === 'st') {
    await moveTarget($, 'st')
    // asked for by name: the real cartridge is what the caller wants, so no refusal waits and the pane's line goes
    await update($, fallback, (): TargetFallback => null)
    await note($, `target st: ${REAL_AGAIN()}`, 'info')
    return `target st: ${REAL_AGAIN()} again`
  }
  if (want !== 'emu') return '/atari target: the target is emu or st'
  const em = await read($, emulator)
  if (!emuHeld()) return 'target emu refused: no emulator is running. Start one with /atari emu start --cart devops, then /atari target emu'
  if (em.state !== 'running') return 'target emu refused: the emulator is still starting; repeat it once /atari emu status says it runs'
  if (!em.cart) return 'target emu refused: this emulator was started without --cart devops, so it has no cartridge. /atari emu stop, then /atari emu start --cart devops'
  const api = liveCart(em)
  if (!api) return 'target emu refused: the emulated cartridge reported no HTTP interface (serve\'s cart.api is empty)'
  await moveTarget($, 'emu')
  await note($, `target emu: cart, card, st and rc go to the emulated cartridge ${api}`, 'warn')
  return `target emu: cart, card, st and rc now reach the emulated cartridge at ${api} (card folder ${em.cart.card}); ` +
    'fm, usb, img, menu, studio, lib and probe still reach the real devices. /atari target st goes back; the target is st again once the emulator ends.'
}

/** The target in one line, for /atari status. */
export async function targetLine($: Dollar): Promise<string> {
  if ((await read($, target)) !== 'emu') {
    const f = await read($, fallback)
    return `target st: every group reaches the real devices (cartridge ${cfg.host})${f ? `. ${fallbackLine(f)}` : ''}`
  }
  const api = liveCart(await read($, emulator))
  return api ? `target emu: cart, card, st and rc go to the emulated cartridge at ${api}; fm, usb, img, menu, studio, lib and probe reach the real devices`
    : 'target emu, but no emulated cartridge answers now: cart, card, st and rc are refused until /atari target st (or the emulator\'s end) sets it back'
}

export async function emuDisplay($: Dollar, mode: string): Promise<string> {
  const want = mode.trim().toLowerCase()
  if (want !== 'auto' && want !== 'pixels' && want !== 'cells') return '/atari emu display: the mode is auto, pixels or cells'
  const d: EmuDisplay = want
  emu.demoted = undefined
  await update($, emulator, (x): EmulatorState => ({ ...x, display: d }))
  const em = await read($, emulator)
  const term = await terminalPictures($)
  const pick = pictureMode(em, term)
  return `display: ${d} (the Emulator view draws ${pick.mode}: ${pick.why})` +
    (pick.mode === 'pixels' ? '. Pixels need kitty or Ghostty; elsewhere the view shows a line of text where the picture would be.' : '')
}

export async function emuCells($: Dollar, style: string): Promise<string> {
  const want = style.trim().toLowerCase()
  if (want !== 'quad' && want !== 'braille' && want !== 'half') return '/atari emu cells: the style is quad, braille or half'
  const st: EmuStyle = want
  await update($, emulator, (x): EmulatorState => ({ ...x, style: st, styleSet: true }))
  return `cell style: ${st} (${CELL_WORDS[st]}); the Emulator view asks serve for it at its next draw`
}

/** The pane's Input: type its text into the ST. */
export async function emuType($: Dollar, text: string): Promise<string> {
  if (!text) return '/atari emu type needs text'
  const ran = await run($, 'emu.py', ['type', text], 120000)
  const out = render(ran)
  await note($, `emulator type: ${out}`, ran.code === 0 ? 'ok' : 'error')
  return out
}

/** A pane button's short verb, its answer noted in the log. */
export async function emuButton($: Dollar, args: string[]): Promise<string> {
  const ran = await run($, 'emu.py', args, 60000)
  const out = render(ran)
  await note($, `emulator ${args[0] ?? ''}: ${out}`, ran.code === 0 ? 'ok' : 'error')
  return out
}
