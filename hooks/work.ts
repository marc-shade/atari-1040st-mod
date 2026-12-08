// Running the Python workers and folding what they report into the pane's state.
import { atom, read, update } from 'claude-code'

import type {
  AtariJob, CardListing, CartridgeApp, CartridgeMode, CartridgeState, DevopsState, DeviceInfo, DiskMedia, DiskRunner,
  EmulatorState, ImageShelf, LibraryCheck, RemoteState, StudioMenu, UsbDrive,
} from '../types'
import { remoteAck } from './describe'
import type { Ran } from './describe'
import { EMU_IDLE, IDLE, arr, cfg, claim, failed, n, note, now, o, optNum, optStr, realRoute, release, s, shellQuote, slot, workerEnv } from './state'
import type { Device, Dollar, Ev, Route, Running } from './state'

// The engine's scan wants each state value named in the file that reads or writes it: the same atoms as state.ts.
const cartridge = atom({ plugin: 'atari-1040st', key: 'cartridge' } as const, null as CartridgeState, { shape: 'cartridge-1' })
const device = atom({ plugin: 'atari-1040st', key: 'device' } as const, null as DeviceInfo, { shape: 'device-1' })
const devops = atom({ plugin: 'atari-1040st', key: 'devops' } as const, null as DevopsState, { shape: 'devops-1' })
const listing = atom({ plugin: 'atari-1040st', key: 'listing' } as const, null as CardListing, { shape: 'listing-1' })
const menu = atom({ plugin: 'atari-1040st', key: 'menu' } as const, null as StudioMenu, { shape: 'menu-1' })
const library = atom({ plugin: 'atari-1040st', key: 'library' } as const, null as LibraryCheck, { shape: 'library-1' })
const images = atom({ plugin: 'atari-1040st', key: 'images' } as const, null as ImageShelf, { shape: 'images-1' })
const remote = atom({ plugin: 'atari-1040st', key: 'remote' } as const, null as RemoteState, { shape: 'remote-1' })
const job = atom({ plugin: 'atari-1040st', key: 'job' } as const, IDLE, { shape: 'job-1' })
const emulator = atom({ plugin: 'atari-1040st', key: 'emulator' } as const, EMU_IDLE, { shape: 'emulator-1' })

export type Script = 'card.py' | 'booster.py' | 'files.py' | 'sidecart.py' | 'studio.py' | 'library.py' | 'stdisk.py' | 'floppylab.py' | 'stprobe.py' | 'remote.py' | 'emu.py' | 'cams.py' | 'vstudio.py' | 'stlink.py'

/** The workers that talk to the cartridge: each takes --host first. emu.py (Hatari), cams.py (the bench cameras) and vstudio.py (the VS Studio build) run on this host. */
const NETWORKED: ReadonlySet<Script> = new Set<Script>(['card.py', 'booster.py', 'files.py', 'sidecart.py', 'studio.py', 'library.py', 'stprobe.py', 'remote.py'])

export function isNetworked(script: Script): boolean {
  return NETWORKED.has(script)
}

/** A worker's argv: a networked one gets the route's cartridge as --host (the configured one unless given another). */
export function workerArgv(script: Script, args: readonly string[], route: Route = realRoute()): string[] {
  const head = ['/usr/bin/python3', '-I', `${cfg.workers}/${script}`]
  return NETWORKED.has(script) ? [...head, '--host', route.host, ...args] : [...head, ...args]
}

/** The USB worker needs the block device: plain, under sudo -n, or over an ssh loopback where the hooks host cannot sudo. */
export function floppyArgv(how: DiskRunner, args: readonly string[]): string[] {
  const py = ['/usr/bin/python3', '-I', `${cfg.workers}/floppylab.py`, ...args]
  if (how === 'sudo') return ['sudo', '-n', ...py]
  if (how === 'ssh-loopback') {
    return ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', 'localhost', ['sudo', '-n', ...py].map(shellQuote).join(' ')]
  }
  return py
}

export function parseLines(text: string): Ev[] {
  const out: Ev[] = []
  for (const line of text.split('\n')) {
    const t = line.trim()
    if (!t.startsWith('{')) continue
    try { out.push(JSON.parse(t) as Ev) } catch { /* a partial line; skip */ }
  }
  return out
}

// ---------------------------------------------------------------- events into state

const MODES: readonly CartridgeMode[] = ['devops', 'files', 'booster', 'offline']

export function asCartridge(ev: Ev, apps?: CartridgeApp[]): CartridgeState {
  return {
    host: s(ev.host, cfg.host), mode: MODES.find(m => m === ev.mode) ?? 'unknown', version: optStr(ev.version),
    detail: s(ev.detail), apps, at: now(),
  }
}

export function asDevops(ev: Ev): DevopsState {
  const vol = o(ev.volume), run = o(ev.runner), wifi = o(ev.wifi)
  return {
    host: s(ev.host, cfg.host), ok: ev.ok === true, version: optStr(ev.version), uptimeS: optNum(ev.uptime_s),
    wifiUp: wifi.link_up === true, freeB: optNum(vol.free_b), totalB: optNum(vol.total_b), fs: optStr(vol.fs),
    runnerActive: run.active === true, runnerBusy: run.busy === true, cwd: optStr(run.cwd),
    lastCommand: optStr(run.last_command), lastExit: optNum(run.last_exit_code) ?? null, error: optStr(ev.error), at: now(),
  }
}

function asListing(ev: Ev, via: 'card' | 'files', route: Route): CardListing {
  return {
    path: s(ev.path, '/'), via, at: now(), host: route.host, ...mark(route),
    entries: arr(ev.entries).map(o).map(e => ({ name: s(e.name), size: n(e.size), isDir: e.is_dir === true })),
  }
}

export function asMenu(ev: Ev): StudioMenu {
  return {
    file: s(ev.file), remote: s(ev.remote, '/STUDIO.INF'), wait: n(ev.wait), source: s(ev.source, 'local'), at: now(),
    entries: arr(ev.entries).map(o).map(e => ({ n: n(e.n), label: s(e.label), path: s(e.path) })),
    cardSame: typeof ev.card_same === 'boolean' ? ev.card_same : undefined,
  }
}

function asLibrary(ev: Ev): LibraryCheck {
  return {
    files: n(ev.files), titles: n(ev.titles), listed: n(ev.listed), unlistable: n(ev.unlistable), byDownload: n(ev.by_download),
    missing: n(ev.missing), mismatched: n(ev.mismatched), extra: n(ev.extra), fixedOk: optNum(ev.fixed_ok), fixedFailed: optNum(ev.fixed_failed),
    complete: ev.complete === true, fix: ev.fix === true, exit: n(ev.exit), scope: s(ev.scope, 'all'), report: optStr(ev.report), at: now(),
  }
}

function asDevice(ev: Ev): DeviceInfo {
  const d = o(ev.deviceconf), w = o(ev.wificonf), t = o(ev.tcpipconf)
  return {
    version: optStr(ev.version), sdCard: optStr(ev.sd_card), signal: optStr(ev.signal_strength), hostname: optStr(w.HOSTNAME),
    bootFeature: optStr(d.BOOT_FEATURE), sdBaudKb: optStr(d.SD_BAUD_RATE_KB), wifiPower: optStr(w.WIFI_POWER), wifiCountry: optStr(w.WIFI_COUNTRY),
    dhcp: optStr(t.WIFI_DHCP), newerFirmware: typeof ev.newer_firmware_offered === 'boolean' ? ev.newer_firmware_offered : null, at: now(),
  }
}

function asImages(ev: Ev): ImageShelf {
  return {
    folder: s(ev.folder), count: n(ev.count), at: now(),
    images: arr(ev.images).map(o).map(x => ({ name: s(x.name), bytes: n(x.bytes), mtime: n(x.mtime), geometry: optStr(x.geometry) })),
  }
}

export function asDrive(ev: Ev): UsbDrive {
  const d = o(ev.drive)
  if (!ev.dev) return null
  return {
    dev: s(ev.dev),
    model: d.scsi_model ? `${s(d.scsi_vendor)} ${s(d.scsi_model)}`.trim() : s(d.model, 'unknown model'),
    usbId: d.vendor && d.product ? `${s(d.vendor)}:${s(d.product)}` : '',
    usbPath: s(d.usb_path), speedMbps: s(d.usb_speed),
  }
}

export function asMedia(m: Ev): DiskMedia {
  const geo = o(m.geometry)
  return {
    media: s(m.media, 'unknown'), label: s(m.label), density: m.density === 'HD' || m.density === 'DD' ? m.density : undefined,
    blocks: optNum(m.blocks), writeProtect: typeof m.write_protect === 'boolean' ? m.write_protect : null,
    cylinders: optNum(geo.cylinders), heads: optNum(geo.heads), spt: optNum(geo.spt), at: now(),
  }
}

/** `emu: true` on what the emulated cartridge reported; nothing on what the configured one did. */
const mark = (route: Route): { emu?: true } => (route.emu ? { emu: true } : {})
/** Whether `c` was reported by the machine `route` reaches (the apps Booster listed stay with their own cartridge). */
export const sameMachine = (c: { emu?: boolean } | null | undefined, route: Route): boolean => (c?.emu === true) === route.emu

/**
 * Fold one worker event into the state the pane draws. `listings: false` keeps a tree walk from replacing the shown
 * folder. `route` is the cartridge the worker reached: what the emulated one reports is marked so (`emu`), so the
 * pane and the summary never show it as the real cartridge's.
 */
export async function absorb($: Dollar, script: Script, ev: Ev, listings = true, route: Route = realRoute()): Promise<void> {
  // the emulator's short verbs: only a new screenshot is kept (serve's own events never come through here)
  if (script === 'emu.py') {
    const png = ev.ev === 'emu_shot' && ev.ok === true ? optStr(ev.png) : undefined
    if (png) await update($, emulator, (x): EmulatorState => ({ ...x, shot: png }))
    return
  }
  if (script === 'remote.py') {
    const ack = remoteAck(ev) ?? remoteAck(o(ev.last))
    const png = ev.ev === 'shot' && ev.ok === true ? optStr(ev.png) : undefined
    if (ack || png) await update($, remote, r => ({ ack: ack ?? r?.ack, png: png ?? r?.png }))
    return
  }
  switch (ev.ev) {
    case 'cartridge':
      await update($, cartridge, (c): CartridgeState => {
        const got = asCartridge(ev, sameMachine(c, route) ? c?.apps : undefined)
        return got && { ...got, ...mark(route) }
      })
      break
    case 'sidecart': {
      const d = asDevops(ev)
      await update($, devops, (): DevopsState => d && { ...d, ...mark(route) })
      if (d?.ok) {
        await update($, cartridge, (c): CartridgeState => ({
          host: d.host, mode: 'devops', version: d.version, detail: 'DevOps toolkit: the card folder and the runner', apps: sameMachine(c, route) ? c?.apps : undefined,
          ...mark(route), at: now(),
        }))
      }
      break
    }
    case 'files':
      await update($, cartridge, (c): CartridgeState => ({
        host: s(ev.host, cfg.host), mode: 'files', version: optStr(ev.version), detail: 'File and Download manager: the whole card', apps: sameMachine(c, route) ? c?.apps : undefined,
        ...mark(route), at: now(),
      }))
      break
    case 'listing':
      if (listings && (script === 'card.py' || script === 'files.py')) await update($, listing, () => asListing(ev, script === 'files.py' ? 'files' : 'card', route))
      break
    case 'menu': await update($, menu, () => asMenu(ev)); break
    case 'library': await update($, library, () => asLibrary(ev)); break
    case 'device': await update($, device, () => asDevice(ev)); break
    case 'disk_shelf': await update($, images, () => asImages(ev)); break
    default: break
  }
}

// ---------------------------------------------------------------- running

/**
 * Run a worker to its end and fold its events into the state. A worker that cannot start reads as one error event.
 * `route` is the cartridge a networked worker reaches: the configured one unless given another.
 */
export async function run($: Dollar, script: Script, args: readonly string[], timeoutMs = 60000, listings = true, route: Route = realRoute()): Promise<Ran> {
  try {
    const r = await $.process.run(workerArgv(script, args, route), { timeoutMs, env: workerEnv(route) })
    const events = parseLines(r.stdout)
    for (const ev of events) await absorb($, script, ev, listings, route)
    return { events, code: r.exitCode, stderr: r.stderr }
  } catch (err) {
    return { events: [{ ev: 'error', error: `${script} could not run: ${String(err)}` }], code: null, stderr: '' }
  }
}

/**
 * Run a child as a stream for the job `r` holds the slot for, and hand each JSON event to `onEvent`. The caller
 * claimed the slot and frees it; a stop asked before the child started means it never starts. The child's
 * SIDECART_HOST is the job's route.
 */
export async function stream($: Dollar, r: Running, argv: string[],
  onEvent: (ev: Ev) => Promise<void>): Promise<{ code: number | null; stderr: string }> {
  if (r.stopping) return { code: null, stderr: '' }
  const child = $.process.spawn({ argv, env: workerEnv(r.route) })
  r.stop = () => { r.stopping = true; void child.return(undefined as never) }
  let buffer = ''
  let stderr = ''
  for await (const chunk of child) {
    if (chunk.stream !== 'stdout') {
      stderr = (stderr + chunk.text).slice(-20000)   // the end holds a traceback's exception
      if (chunk.text.trim()) await note($, chunk.text.trim().slice(0, 200), 'warn')
      continue
    }
    buffer += chunk.text
    const lines = buffer.split('\n')
    buffer = lines.pop() ?? ''
    for (const ev of parseLines(lines.join('\n'))) await onEvent(ev)
    if (r.stopping) break
  }
  for (const ev of parseLines(buffer)) await onEvent(ev)
  // the child's end, not the end of its output, is when the job is over
  const end = await child.result.catch(() => ({ code: null, signal: null }))
  return { code: end.code, stderr }
}

export function busyText(): string {
  return `${slot.running?.kind ?? 'a job'} is running; wait for it or /atari stop first`
}

/** A worker verb that starts a program on the ST through the DevOps runner, which a stop on this host does not end. */
export function startsOnSt(script: Script, args: readonly string[]): boolean {
  return (script === 'sidecart.py' && ['exec', 'run', 'image', 'write'].includes(args[0] ?? '')) || (script === 'stprobe.py' && args[0] === 'run')
}

/** How long a stopped job's slot waits for the ST's runner to go idle, and how often it asks. */
const RUNNER_WAIT_MS = 10 * 60 * 1000
const RUNNER_POLL_MS = 5000

/**
 * A job stopped on this host whose program may still run on the ST: keep its slot until the DevOps runner reports
 * itself idle (or RUNNER_WAIT_MS pass, or a second stop releases it), so nothing else starts on the cartridge. The
 * runner asked is the job's own cartridge (its route): a job of the emulated cartridge never asks the real one, and
 * once that emulator has ended there is no runner left to wait for.
 */
export async function holdUntilRunnerIdle($: Dollar, r: Running): Promise<void> {
  if (slot.running !== r) return
  const route = r.route ?? realRoute()
  const gone = () => route.alive !== undefined && !route.alive()
  let ended = gone()
  if (!ended) {
    await update($, job, (j): AtariJob => ({ ...j, message: `${r.kind} stopped on this host; waiting for the ST's runner to go idle` }))
    await note($, `${r.kind}: stopped on this host; the slot is held until the ST's runner is idle (/atari stop again frees it)`, 'warn')
  }
  const until = now() + RUNNER_WAIT_MS
  let idle = false
  try {
    while (slot.running === r && !ended) {
      const st = await run($, 'sidecart.py', ['status'], 40000, true, route)
      const ev = st.events.find(e => e.ev === 'sidecart')
      if (ev?.ok === true && o(ev.runner).busy !== true) { idle = true; break }
      if (now() >= until) break
      await $.clock.sleep(RUNNER_POLL_MS)
      ended = gone()
    }
  } finally {
    if (slot.running === r) {
      release(r)
      const text = ended ? `${r.kind} stopped; the emulated ST ended with it, so no runner is left to wait for`
        : idle ? `${r.kind} stopped; the ST's runner is idle` : `${r.kind} stopped; the ST's runner was not seen idle within ${RUNNER_WAIT_MS / 60000} min`
      await note($, text, idle || ended ? 'info' : 'warn').catch(() => undefined)
      await update($, job, (j): AtariJob => ({ ...j, kind: 'idle', disk: false, message: text })).catch(() => undefined)
    }
  }
}

/** The apps that serve a worker's verb. */
function serves(script: Script, args: readonly string[]): readonly CartridgeMode[] {
  switch (script) {
    case 'files.py': return ['files']
    case 'sidecart.py': case 'remote.py': return ['devops']
    case 'booster.py': return ['booster']
    case 'stprobe.py': return args[0] === 'pull' ? ['devops', 'files'] : ['devops']
    default: return ['devops', 'files']
  }
}

/** What has to run on the cartridge for each networked worker. */
export const NEEDS: Partial<Record<Script, string>> = {
  'files.py': 'The File Manager must be running: at Booster, /atari cart launch files.',
  'sidecart.py': 'DevOps must be running: at Booster, /atari cart launch devops (then [U] or 20 s on the ST starts its runner).',
  'card.py': 'A manage app must be running (DevOps or the File Manager): at Booster, /atari cart launch devops | files.',
  'studio.py': 'A manage app must be running (DevOps or the File Manager): at Booster, /atari cart launch devops | files.',
  'library.py': 'A manage app must be running (DevOps or the File Manager): at Booster, /atari cart launch devops | files.',
  'stprobe.py': 'probe run needs DevOps with its runner active: at Booster, /atari cart launch devops; probe pull needs DevOps or the File Manager.',
  'remote.py': 'ST computer use needs REMOTE.ACC with DevOps in [G] GEMDRIVE-only mode.',
  'booster.py': 'Booster must be up: from the File Manager /atari cart back; from DevOps or studio mode press X on the ST\'s setup screen.',
}

/**
 * After a networked worker failed, whatever its exit code: ask which app answers and return what has to run when
 * that app does not serve the verb. `always` (exit 2, the workers' "wrong app") returns the hint in any case. The
 * cartridge asked is the failed verb's own (`route`).
 */
export async function wrongAppHint($: Dollar, script: Script, args: readonly string[], always = false, route: Route = realRoute()): Promise<string | undefined> {
  const hint = NEEDS[script]
  if (!hint) return undefined
  const found = await run($, 'card.py', ['detect'], 25000, true, route)
  const mode = MODES.find(m => m === found.events.find(e => e.ev === 'cartridge')?.mode)
  return always || !mode || !serves(script, args).includes(mode) ? hint : undefined
}

/**
 * A worker that takes a while: shown as the pane's job, its log lines noted as they come, stoppable.
 * Refused while another job holds the slot. `route` is the cartridge it reaches, kept by the job to its end.
 */
export async function long($: Dollar, kind: string, dev: Device, script: Script, args: readonly string[], listings = true,
  onEvent?: (ev: Ev) => Promise<void>, route: Route = realRoute()): Promise<Ran> {
  const r = claim(kind, dev, route)
  if (!r) return { events: [{ ev: 'error', error: busyText() }], code: 4, stderr: '' }
  r.onSt = startsOnSt(script, args)
  const events: Ev[] = []
  let code: number | null = null
  let stderr = ''
  let error: string | undefined
  let held = false
  try {
    await update($, job, (): AtariJob => ({ ...IDLE, kind, message: 'starting', startedAt: now() }))
    $.ui.status(`atari: ${kind}`)
    const argv = script === 'floppylab.py' ? floppyArgv('direct', args) : workerArgv(script, args, route)
    const ended = await stream($, r, argv, async ev => {
      events.push(ev)
      await absorb($, script, ev, listings, route)
      if (ev.ev === 'log') {
        const text = s(ev.text)
        await note($, text, text.startsWith('FAILED') ? 'error' : 'info')
        await update($, job, (j): AtariJob => ({ ...j, message: text.slice(0, 90) }))
      } else if (ev.ev === 'debug') {
        await note($, `ST: ${s(ev.text)}`, 'info')
      } else if (ev.ev === 'error') {
        error = s(ev.error ?? ev.reason)
        await note($, error, 'error')
      } else if (ev.ev === 'install_progress') {
        await update($, job, (j): AtariJob => ({ ...j, message: `${s(ev.phase, 'downloading')} ${s(ev.pct, '?')}%` }))
      } else if (ev.ev === 'progress_card') {
        await update($, job, (j): AtariJob => ({ ...j, message: `${s(ev.operation, s(ev.status, 'working'))} ${s(ev.percent, '')}${ev.percent === undefined || ev.percent === null ? '' : '%'}` }))
      } else if (ev.ev === 'backup' || ev.ev === 'removed' || ev.ev === 'transfer') {
        await update($, job, (j): AtariJob => ({ ...j, message: `${s(ev.ev)} ${s(ev.remote)}`.slice(0, 90) }))
      }
      if (onEvent) await onEvent(ev)
    })
    code = ended.code
    stderr = ended.stderr
  } catch (err) {
    error = `${script} could not run: ${String(err)}`
    events.push({ ev: 'error', error })
  } finally {
    // A stopped job whose program may still run on the ST keeps the slot, detached, until the runner is idle.
    held = r.stopping && r.onSt === true && slot.running === r
    if (held) void holdUntilRunnerIdle($, r).catch(err => failed($, kind, err, r))
    else if (slot.running === r || slot.running === null) {
      release(r)
      await update($, job, (j): AtariJob => ({ ...j, kind: 'idle', message: error ? `${kind} failed` : `${kind} ${r.stopping ? 'stopped' : 'ended'}${code ? ` (exit ${code})` : ''}`, error })).catch(() => undefined)
      try { $.ui.status(undefined) } catch { /* host gone */ }
    }
  }
  return { events, code, stderr }
}

export async function currentMode($: Dollar): Promise<CartridgeMode> {
  return (await read($, cartridge))?.mode ?? 'unknown'
}
