// State, settings and small helpers shared by the mod's modules.
import { atom, update } from 'claude-code'
import type { EngineInterface } from 'claude-code'

import type { AtariJob, CamerasState, EmulatorState, LogLine } from '../types'

export type Dollar = EngineInterface
/** One JSON line of a worker. */
export type Ev = Record<string, unknown>

export const PLUGIN = 'atari-1040st'
export const PANE = 'atari-1040st'
export const TITLE = 'Atari 1040ST'
export const TOOL = 'atari'
export const COMMAND = 'atari'
/** The per-machine settings file, under the home folder: KEY=VALUE lines (SIDECART_HOST, ATARI_HOME, ATARI_LIBRARY, ATARI_WORKERS). */
export const SETTINGS_FILE = '.config/atari-1040st/settings.env'

/**
 * Where things are, worked out once per load by settle(): each value is the manifest option when one is set, else the
 * settings file's line, else the default. `from` names which of those gave a value.
 */
export const cfg = { host: 'sidecart.local', home: 'atari-st', library: 'atari-st/software', workers: 'scripts', from: 'defaults' }

/** Floppy images on this host. */
export const imagesDir = (): string => `${cfg.home}/floppies`
/** Other files fetched from the card. */
export const downloadsDir = (): string => `${cfg.home}/from-card`
/** Where `card remove` parks a copy of every file before it deletes it on the card. */
export const backupsDir = (): string => `${cfg.home}/card-backups`
/**
 * Where a worker's cartridge is: the configured one, or the emulated cartridge of the running emulator (`emu`, with
 * `alive` saying whether that emulator still runs). A job keeps the route it started with to its end.
 */
export type Route = { host: string; emu: boolean; alive?: () => boolean }
/** The configured cartridge, as every group but cart, card, st and rc reaches it whatever the target. */
export const realRoute = (): Route => ({ host: cfg.host, emu: false })
/** The groups `/atari target emu` sends to the emulated cartridge. */
export const EMU_GROUPS: ReadonlySet<string> = new Set(['cart', 'card', 'st', 'rc'])

/**
 * What every worker is started with, over the host's own environment: the workers read their defaults from these.
 * SIDECART_HOST is the route's cartridge (the configured one unless given another).
 */
export const workerEnv = (route: Route = realRoute()): Record<string, string> => ({ SIDECART_HOST: route.host, ATARI_HOME: cfg.home, ATARI_LIBRARY: cfg.library })

export type Device = 'cart' | 'usb' | 'host'
/**
 * One holder of the job slot. A job is told apart by the object itself, never by its name: a stopped job that ends
 * late must not free the job that replaced it. `stopping` is set by the first stop; the slot stays held until the
 * job has ended (and, for a job with `onSt`, a program on the ST, until the runner is idle), unless a second stop
 * releases it.
 */
export type Running = { kind: string; device: Device; stop: () => void; stopping: boolean; onSt?: boolean; route?: Route }
/** The one job at a time; a module value, lost on reload, which also ends the child. */
export const slot: { running: Running | null } = { running: null }

/** Take the slot now, before any await, so two jobs started together cannot both pass the check. Null when taken. */
export function claim(kind: string, device: Device, route?: Route): Running | null {
  if (slot.running) return null
  const r: Running = { kind, device, route, stopping: false, stop: () => { r.stopping = true } }
  slot.running = r
  return r
}

/** Free the slot if `r` still holds it; a job released by a second stop frees nothing when it ends. */
export function release(r: Running | null | undefined): void {
  if (r && slot.running === r) slot.running = null
}

export const IDLE: AtariJob = {
  kind: 'idle', message: 'idle', disk: false, phase: 0, doneTracks: 0, totalTracks: 0, okSectors: 0, totalSectors: 0,
  elapsed: 0, startedAt: 0,
}

/** The emulator atom's initial value: nothing started, pictures chosen by the terminal, quad cells. */
export const EMU_IDLE: EmulatorState = { state: 'off', display: 'auto', style: 'quad', at: 0 }

/** The cameras atom's initial value: no feed, both cameras, the whole frame. */
export const CAMS_IDLE: CamerasState = { state: 'off', show: 'both', zoom: false, feeds: {}, at: 0 }

// The engine's scan reads a state value only where its atom is named in the same file, so every module that reads
// or writes one declares it again with the same key, initial value and shape. These two are the ones used here.
const job = atom({ plugin: 'atari-1040st', key: 'job' } as const, IDLE, { shape: 'job-1' })
const log = atom({ plugin: 'atari-1040st', key: 'log' } as const, [] as LogLine[], { shape: 'log-1' })

// ---------------------------------------------------------------- helpers

export const now = () => Date.now()
export const s = (v: unknown, d = ''): string => (v === undefined || v === null ? d : String(v))
export const n = (v: unknown, d = 0): number => (typeof v === 'number' && Number.isFinite(v) ? v : d)
export const o = (v: unknown): Ev => (v !== null && typeof v === 'object' && !Array.isArray(v) ? (v as Ev) : {})
export const arr = (v: unknown): unknown[] => (Array.isArray(v) ? v : [])
export const optStr = (v: unknown): string | undefined => (typeof v === 'string' && v ? v : undefined)
export const optNum = (v: unknown): number | undefined => (typeof v === 'number' && Number.isFinite(v) ? v : undefined)

export function size(b: number): string {
  if (b < 1024) return `${b} B`
  if (b < 1024 * 1024) return `${Math.round(b / 1024)} KB`
  if (b < 1e9) return `${(b / 1048576).toFixed(1)} MB`
  return `${(b / 1e9).toFixed(1)} GB`
}

export function clock(seconds: number): string {
  const t = Math.max(0, Math.round(seconds))
  if (t >= 3600) return `${Math.floor(t / 3600)}h${String(Math.floor((t % 3600) / 60)).padStart(2, '0')}`
  return `${Math.floor(t / 60)}:${String(t % 60).padStart(2, '0')}`
}

export function stamp(): string {
  return new Date().toISOString().replace(/[:T]/g, '-').slice(0, 19)
}

/** The last component of a card or host path. */
export function base(path: string): string {
  return path.split(/[\\/]/).filter(Boolean).pop() ?? ''
}

/** The folder a card path sits in ('/' for a top-level name). */
export function parent(path: string): string {
  const p = path.replace(/\/+$/, '')
  const i = p.lastIndexOf('/')
  return i <= 0 ? '/' : p.slice(0, i)
}

/** A FAT 8.3 stem from any file name: upper case, letters digits and underscore, 8 at most. */
export function name83(text: string): string {
  const stem = base(text).replace(/\.[^.]*$/, '')
  return stem.toUpperCase().replace(/[^A-Z0-9_]/g, '').slice(0, 8) || 'DISK'
}

export function shellQuote(text: string): string {
  return `'${text.replace(/'/g, `'\\''`)}'`
}

/** The KEY=VALUE lines of a settings file; blank lines and # comments are skipped, quotes around a value dropped. */
export function parseSettings(text: string): Record<string, string> {
  const out: Record<string, string> = {}
  for (const raw of text.split('\n')) {
    const line = raw.trim()
    const eq = line.indexOf('=')
    if (!line || line.startsWith('#') || eq < 1) continue
    out[line.slice(0, eq).trim()] = line.slice(eq + 1).trim().replace(/^(['"])(.*)\1$/, '$2')
  }
  return out
}

async function resolveSettings($: Dollar, options: Readonly<Record<string, unknown>>): Promise<void> {
  const home = (await $.env.get('HOME').catch(() => undefined)) ?? ''
  // No settings file is the normal case on a fresh machine: the defaults stand.
  const text = home ? await $.fs.read(`${home}/${SETTINGS_FILE}`).catch(() => '') : ''
  const file = parseSettings(typeof text === 'string' ? text : '')
  const used = new Set<string>()
  const pick = (option: unknown, key: string, fallback: string): string => {
    if (typeof option === 'string' && option.trim()) { used.add('options'); return option.trim() }
    const line = file[key]
    if (line) { used.add('settings file'); return line }
    return fallback
  }
  const dir = (path: string): string => path.replace(/\/+$/, '') || '/'
  cfg.host = pick(options.host, 'SIDECART_HOST', 'sidecart.local')
  cfg.home = dir(pick(options.home, 'ATARI_HOME', home ? `${home}/atari-st` : 'atari-st'))
  cfg.library = dir(pick(options.library, 'ATARI_LIBRARY', `${cfg.home}/software`))
  cfg.workers = dir(pick(options.workers, 'ATARI_WORKERS', `${$.plugin.root}/scripts`))
  cfg.from = used.size ? [...used].sort().join(' and ') : 'defaults'
}

let settling: Promise<void> | undefined
/** Work out cfg, once per load of the module; every hook waits for it before it reads cfg. */
export function settle($: Dollar, options: Readonly<Record<string, unknown>>): Promise<void> {
  settling ??= resolveSettings($, options)
  return settling
}

/** A line for the debug log from work that may outlive its dispatch; the host itself may be gone by then. */
export function quietLog($: Dollar, text: string) {
  try { $.ui.log(`${PLUGIN}: ${text}`, { to: 'debug' }) } catch { /* no host to log to any more */ }
}

/**
 * Ask the engine for the pane, and report what it answered. An open with the person's own command behind it is
 * seated at any width; one behind a tool call or the session start waits undrawn on a terminal under the engine's
 * floor (144 columns), and then nothing of this mod is on screen.
 */
export async function openPane($: Dollar): Promise<{ isPlaced: true } | { isPlaced: false; reason: string }> {
  return $.ui.open({ id: PANE, title: TITLE }).catch((err: unknown) => ({ isPlaced: false as const, reason: String(err) }))
}

/**
 * The same open, as words to end a reply with: empty when the pane is seated, else that it is not on screen, why (the
 * engine's words) and what opens it. Empty too where no surface draws panes at all (`no-surface`: a `claude -p` run).
 */
export async function paneNote($: Dollar): Promise<string> {
  const opened = await openPane($)
  if (opened.isPlaced || opened.reason.startsWith('no-surface')) return ''
  return `\nThe ${TITLE} pane is not on screen: ${opened.reason}. /${COMMAND} opens it.`
}

export async function note($: Dollar, text: string, level: LogLine['level'] = 'info') {
  await update($, log, lines => [...lines, { t: now(), text: text.slice(0, 400), level }].slice(-60))
}

/**
 * A detached task or a pane button that threw: note it in the pane. With `r`, the job that threw: its slot is freed
 * and the pane's job line shows the failure. Without one, or when another job holds the slot, that job is left alone.
 */
export function failed($: Dollar, what: string, err: unknown, r?: Running) {
  const mine = r ? slot.running === r || slot.running === null : slot.running === null
  release(r)
  quietLog($, `${what} failed: ${String(err)}`)
  void note($, `${what} failed: ${String(err)}`, 'error').catch(() => undefined)
  if (!mine) return
  void update($, job, (j): AtariJob => ({ ...j, kind: 'idle', disk: false, message: `${what} failed`, error: String(err) })).catch(() => undefined)
  try { $.ui.status(undefined) } catch { /* host gone */ }
}
