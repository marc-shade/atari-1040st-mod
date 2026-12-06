// What the mod does beyond passing a verb to a worker: the cartridge's modes, the disk jobs, the summaries.
import { atom, read, update } from 'claude-code'

import type {
  AtariJob, AtariView, CartridgeApp, CartridgeState, DevopsState, DiskMap, DiskMedia, DiskOp, DiskResult, DiskRunner, DiskSource,
  DiskTrack, ImageShelf, LibraryCheck, LibraryShelf, MidiPorts, StudioMenu, TrackState, UsbDrive, VsStudio,
} from '../types'
import { camerasLine, describe, render, vsLine, vsPhrase } from './describe'
import type { Ran } from './describe'
import { emuHeld, emuStop, targetLine } from './emu'
import { CAMS_IDLE, IDLE, arr, cfg, claim, clock, failed, imagesDir, n, name83, note, now, o, optStr, realRoute, release, s, size, slot, stamp } from './state'
import type { Device, Dollar, Ev, Route, Running } from './state'

// The engine's scan wants each state value named in the file that reads or writes it: the same atoms as state.ts.
const view = atom({ plugin: 'atari-1040st', key: 'view' } as const, 'studio' as AtariView, { shape: 'view-1' })
const cartridge = atom({ plugin: 'atari-1040st', key: 'cartridge' } as const, null as CartridgeState, { shape: 'cartridge-1' })
const devops = atom({ plugin: 'atari-1040st', key: 'devops' } as const, null as DevopsState, { shape: 'devops-1' })
const menu = atom({ plugin: 'atari-1040st', key: 'menu' } as const, null as StudioMenu, { shape: 'menu-1' })
const library = atom({ plugin: 'atari-1040st', key: 'library' } as const, null as LibraryCheck, { shape: 'library-1' })
const shelf = atom({ plugin: 'atari-1040st', key: 'shelf' } as const, null as LibraryShelf, { shape: 'shelf-2' })
const images = atom({ plugin: 'atari-1040st', key: 'images' } as const, null as ImageShelf, { shape: 'images-1' })
const midi = atom({ plugin: 'atari-1040st', key: 'midi' } as const, null as MidiPorts, { shape: 'midi-1' })
const drive = atom({ plugin: 'atari-1040st', key: 'drive' } as const, null as UsbDrive, { shape: 'drive-1' })
const media = atom({ plugin: 'atari-1040st', key: 'media' } as const, null as DiskMedia, { shape: 'media-1' })
const tracks = atom({ plugin: 'atari-1040st', key: 'tracks' } as const, [] as DiskTrack[], { shape: 'tracks-1' })
const map = atom({ plugin: 'atari-1040st', key: 'map' } as const, null as DiskMap, { shape: 'map-1' })
const job = atom({ plugin: 'atari-1040st', key: 'job' } as const, IDLE, { shape: 'job-1' })
const result = atom({ plugin: 'atari-1040st', key: 'result' } as const, null as DiskResult, { shape: 'result-1' })
const runner = atom({ plugin: 'atari-1040st', key: 'runner' } as const, 'unknown' as DiskRunner, { shape: 'runner-1' })
const vstudio = atom({ plugin: 'atari-1040st', key: 'vstudio' } as const, null as VsStudio, { shape: 'vstudio-1' })
const cameras = atom({ plugin: 'atari-1040st', key: 'cameras' } as const, CAMS_IDLE, { shape: 'cameras-1' })
import { asDrive, asMedia, busyText, floppyArgv, holdUntilRunnerIdle, long, parseLines, run, sameMachine, stream, workerArgv, wrongAppHint } from './work'

// ---------------------------------------------------------------- the cartridge: which app, Booster

/** Short names booster.py accepts, as the pane and the replies call them. */
export const APP_LABELS: Record<string, string> = {
  devops: 'DevOps (card folder + runner)',
  files: 'File Manager (whole card)',
  browser: 'File Manager (whole card)',
  studio: 'Drives Emulator (studio mode)',
  drives: 'Drives Emulator (studio mode)',
  emulator: 'Drives Emulator (studio mode)',
  dongle: 'Cubase Dongle Emulator',
  rom: 'ROM Emulator',
  debug: 'Debug Cart',
  mdnet: 'MD/Net',
}

const REACH_BOOSTER = 'To reach Booster: from the File Manager `/atari cart back`; from DevOps or studio mode press X on the ' +
  'ST (on the app\'s setup screen after a power-cycle, or S at the STUDIO menu and then X).'

function cartBusy(): string | null {
  return slot.running?.device === 'cart' ? busyText() : null
}

// Each cartridge verb below takes the route its group resolved to (hooks/emu.ts routeFor): the configured cartridge,
// or under /atari target emu the emulated one. Every worker it runs reaches that one cartridge.

/** The apps installed on the card, from Booster. */
export async function boosterApps($: Dollar, route: Route = realRoute()): Promise<string> {
  const ran = await run($, 'booster.py', ['apps'], 60000, true, route)
  if (ran.events.some(e => e.ev === 'apps')) {
    const apps: CartridgeApp[] = ran.events.filter(e => e.ev === 'app').map(e => ({ uuid: s(e.uuid), name: s(e.name), version: optStr(e.version) }))
    // the apps go with the cartridge that listed them, never onto the other machine's state
    await update($, cartridge, c => (c && sameMachine(c, route) ? { ...c, apps } : c))
  }
  return render(ran)
}

/** Which app answers on the cartridge, and what that app says about itself. */
export async function cartStatus($: Dollar, route: Route = realRoute()): Promise<string> {
  const busy = cartBusy()
  if (busy) return busy
  const found = await run($, 'card.py', ['detect'], 25000, true, route)
  const ev = found.events.find(e => e.ev === 'cartridge')
  if (!ev) {
    const text = `cartridge status: ${render(found)}`
    await note($, text, 'error')
    return text
  }
  const lines = describe(ev)
  if (ev.mode === 'devops') {
    lines.push(render(await run($, 'sidecart.py', ['status'], 40000, true, route)))
    await run($, 'card.py', ['ls', '/'], 30000, true, route)
    lines.push('Card files: /atari card ...   Programs on the ST and drive A: /atari st ...   Booster needs X on the ST\'s setup screen.')
  } else if (ev.mode === 'files') {
    await run($, 'card.py', ['ls', '/'], 30000, true, route)
    lines.push('Card files: /atari card ... (D: on the ST) or /atari fm ... (the whole card).   Back to Booster: /atari cart back')
  } else if (ev.mode === 'booster') {
    lines.push(await boosterApps($, route))
    lines.push('Launch: /atari cart launch devops | files | studio | dongle | rom | debug | mdnet')
  } else {
    lines.push(REACH_BOOSTER)
  }
  await note($, lines[0] ?? 'cartridge checked', ev.mode === 'offline' ? 'warn' : 'ok')
  return lines.join('\n')
}

/** Ask Booster to start an app and wait: a manage app until it answers, any other until Booster's page is gone. */
export async function cartLaunch($: Dollar, app: string, route: Route = realRoute()): Promise<string> {
  const which = app.trim().toLowerCase()
  const label = APP_LABELS[which] ?? which
  const ran = await long($, `launch ${which}`, 'cart', 'booster.py', ['launch', which, '--wait'], true, undefined, route)
  const launched = ran.events.some(e => e.ev === 'launch')
  const after = ran.events.filter(e => e.ev === 'cartridge').pop()
  let text = render(ran)
  if (!launched) {
    if (ran.code === 2) text += `\n${REACH_BOOSTER}`
    await note($, `launch of ${label} did not happen`, 'error')
    return text
  }
  if (ran.code !== 0) {
    // Booster took the request, but the app was not seen coming up: not a success, whatever the reason.
    text += `\nThe launch of ${label} is not confirmed: Booster accepted it, then the wait for the app ended without it (exit ${String(ran.code)}). /atari cart status says what answers now.`
    await note($, `${label}: launch accepted, not confirmed`, 'warn')
    $.ui.toast(`${label}: launch not confirmed`)
    return text
  }
  if (after?.mode === 'devops') {
    await run($, 'sidecart.py', ['status'], 40000, true, route)
    await run($, 'card.py', ['ls', '/'], 30000, true, route)
  } else if (after?.mode === 'files') {
    await run($, 'card.py', ['ls', '/'], 30000, true, route)
  } else if (which === 'studio' || which === 'drives' || which === 'emulator') {
    text += '\nStudio mode: power-cycle the ST and press E at the setup screen; the STUDIO menu starts entry 1 after its countdown.'
  } else {
    text += '\nThis app has no network side: the cartridge shows as offline until Booster is reached again.'
  }
  // the worker says `confirmed: false` when it could not see the app itself come up (an app without a network side)
  const confirmed = after?.confirmed ?? ran.events.find(e => e.ev === 'launch')?.confirmed
  if (confirmed === false) {
    text += `\n${label}: requested, not confirmed (nothing on the network can show this app is up).`
    await note($, `${label}: launch requested, not confirmed`, 'info')
    return text
  }
  await note($, `${label} launched`, 'ok')
  $.ui.toast(`${label} launched`)
  return text
}

/** File Manager -> Booster, the one switch back that needs no key on the ST. */
export async function cartBack($: Dollar, route: Route = realRoute()): Promise<string> {
  const ran = await long($, 'back to Booster', 'cart', 'booster.py', ['back', '--wait'], true, undefined, route)
  if (ran.code === 0) await boosterApps($, route).catch(() => undefined)
  return render(ran) + (ran.code === 0 ? '' : `\n${REACH_BOOSTER}`)
}

// ---------------------------------------------------------------- USB floppy drive

const RUNNERS = ['direct', 'sudo', 'ssh-loopback'] as const

/** What the worker's probe says under one runner: reachable at all, and whether the drive opens read-write there. */
async function tryRunner($: Dollar, how: DiskRunner): Promise<{ works: boolean; writable: boolean }> {
  try {
    const r = await $.process.run(floppyArgv(how, ['probe']), { timeoutMs: 20000 })
    const ev = parseLines(r.stdout).find(e => e.ev === 'probe')
    // exit 2 = no drive enumerated: the runner itself works, so keep it
    const works = ev?.ok === true || (r.exitCode === 2 && ev !== undefined)
    // a worker that does not say is taken at its word that it can; the write itself still checks
    return { works, writable: works && ev?.rw_access !== false }
  } catch {
    return { works: false, writable: false }   // the command could not start under this runner
  }
}

/**
 * Find a way to the block device: plain, sudo -n, or an ssh loopback where the hooks host cannot sudo. `write`
 * wants one under which the drive also opens read-write: reading often works without root while writing does not.
 */
async function detectRunner($: Dollar, write: boolean, from: DiskRunner = 'direct'): Promise<DiskRunner> {
  for (const how of RUNNERS.slice(Math.max(0, RUNNERS.indexOf(from as typeof RUNNERS[number])))) {
    const got = await tryRunner($, how)
    if (write ? got.writable : got.works) return how
  }
  return 'none'
}

async function ensureRunner($: Dollar, write = false): Promise<DiskRunner> {
  let how = await read($, runner)
  if (how === 'unknown' || how === 'none') how = await detectRunner($, false)
  if (write && how !== 'none' && !(await tryRunner($, how)).writable) how = await detectRunner($, true, how)
  await update($, runner, () => how)
  return how
}

const NO_RUNNER = 'no way to reach the USB drive: the probe failed directly, under sudo -n and over ssh localhost'
const NO_WRITE_RUNNER = 'no way to open the USB drive read-write: the probe found no read-write access directly, under sudo -n or over ssh localhost'

export async function usbProbe($: Dollar): Promise<string> {
  if (slot.running?.device === 'usb') return busyText()
  const how = await ensureRunner($)
  if (how === 'none') {
    await note($, NO_RUNNER, 'error')
    return NO_RUNNER
  }
  let text: string
  try {
    const r = await $.process.run(floppyArgv(how, ['probe']), { timeoutMs: 30000 })
    const ev = parseLines(r.stdout).find(e => e.ev === 'probe')
    if (!ev) {
      text = `USB probe returned nothing usable (exit ${r.exitCode}): ${r.stderr.slice(0, 200)}`
      await note($, text, 'error')
    } else {
      const d = asDrive(ev)
      await update($, drive, () => d)
      if (ev.ok === true) await update($, media, () => asMedia(o(ev.media)))
      text = describe(ev).join('\n')
      await note($, text, ev.ok === true ? 'ok' : 'warn')
    }
  } catch (err) {
    text = `USB probe could not run: ${String(err)}`
    await note($, text, 'error')
  }
  return text
}

export async function usbWatch($: Dollar, seconds: number): Promise<string> {
  const r = claim('usb watch', 'usb')
  if (!r) return busyText()
  const how = await ensureRunner($).catch(() => 'none' as const)
  if (how === 'none') {
    release(r)
    return NO_RUNNER
  }
  const secs = Math.max(5, Math.min(1800, Math.round(seconds || 120)))
  await update($, job, (): AtariJob => ({ ...IDLE, kind: 'usb watch', message: `watching the media report for ${secs} s`, startedAt: now() }))
  await note($, `sensor watch for ${secs} s: eject, reinsert, press the density sensor; every change is logged`, 'info')
  void (async () => {
    await stream($, r, floppyArgv(how, ['watch', String(secs)]), async ev => {
      if (ev.ev === 'media') {
        const m = asMedia(o(ev.media))
        await update($, media, () => m)
        await note($, `drive now reports: ${m?.label ?? '?'} (${m?.media ?? '?'})${m?.writeProtect ? ', write protected' : ''}`, m?.density === 'DD' ? 'ok' : 'info')
        $.ui.status(`atari usb watch: ${m?.label ?? '?'}`)
      } else if (ev.ev === 'watch_end') {
        await note($, 'sensor watch ended', 'info')
      }
    })
    if (slot.running !== r && slot.running !== null) return   // released by a second stop and replaced
    release(r)
    await update($, job, (j): AtariJob => ({ ...j, kind: 'idle', message: 'usb watch ended' }))
    $.ui.status(undefined)
  })().catch(err => failed($, 'usb watch', err, r))
  return `watching the USB drive for ${secs} s; every change of its media report shows in the pane log`
}

// ---------------------------------------------------------------- disk jobs: one track map for reads, writes and compares

/** How a disk job ended, as the caller that asked to be told sees it: the result the job recorded (null when it recorded none or was replaced). */
export type DiskEnd = { result: DiskResult | null; code: number | null; stopped: boolean; error?: string }
/** `route`: the cartridge an Atari disk job reaches (its own worker, the hint after a failure, the runner's status after it) */
type DiskJob = { kind: string; op: DiskOp; source: DiskSource; device: Device; argv: string[]; route?: Route; done?: (end: DiskEnd) => Promise<void> }

const OP_WORD: Record<DiskOp, string> = { read: 'reading', write: 'writing', verify: 'comparing' }

async function diskEvent($: Dollar, ev: Ev, d: DiskJob): Promise<void> {
  switch (ev.ev) {
    case 'media': {
      if (d.source === 'usb') {
        await update($, media, () => asMedia(o(ev.media)))
        const dr = asDrive(ev)
        if (dr) await update($, drive, () => dr)
      }
      break
    }
    case 'image_start': case 'write_start': case 'verify_start': {
      const cyls = n(ev.cylinders), heads = n(ev.heads), spt = n(ev.spt)
      const blank: DiskTrack[] = Array.from({ length: cyls * heads }, (): DiskTrack => ({ s: 'pending', ok: 0, total: spt }))
      const first = blank[0]
      if (first) blank[0] = { ...first, s: 'active' }
      await update($, tracks, () => blank)
      await update($, map, () => ({ op: d.op, source: d.source, cylinders: cyls, heads, spt }))
      await update($, job, (j): AtariJob => ({
        ...j, totalTracks: cyls * heads, totalSectors: n(ev.total_sectors), phase: 1,
        message: `${OP_WORD[d.op]} ${cyls} x ${heads} tracks, ${spt} sectors each${ev.format === true ? ', formatting first' : ''}${d.source === 'atari' ? ', on the Atari' : ''}`,
      }))
      break
    }
    case 'track': {
      const heads = (await read($, map))?.heads || 2
      const i = n(ev.cyl) * heads + n(ev.head)
      const st: TrackState = ev.status === 'ok' ? 'ok' : ev.status === 'fail' ? 'fail' : 'partial'
      await update($, tracks, list => {
        const next = list.slice()
        if (next[i]) next[i] = { s: st, ok: n(ev.ok), total: n(ev.total) }
        const after = next[i + 1]
        if (ev.phase !== 2 && after?.s === 'pending') next[i + 1] = { ...after, s: 'active' }
        return next
      })
      if (st !== 'ok' && ev.error) await update($, job, (j): AtariJob => ({ ...j, message: `cyl ${n(ev.cyl)} head ${n(ev.head)}: ${s(ev.error)}` }))
      break
    }
    case 'progress': {
      await update($, job, (j): AtariJob => ({
        ...j, doneTracks: n(ev.done_tracks), okSectors: n(ev.ok_sectors), elapsed: n(ev.elapsed), phase: n(ev.phase, 1),
        message: ev.phase === 2 ? `retrying failed tracks, ${s(ev.retry_tracks_left, '?')} left` : j.message,
      }))
      const pct = Math.round(100 * n(ev.done_tracks) / Math.max(1, n(ev.total_tracks)))
      $.ui.status(`atari ${d.kind}: ${ev.phase === 2 ? 'retry pass' : `${pct}%`}`)
      break
    }
    case 'image_done': case 'write_done': case 'verify_done': {
      const sniff = o(ev.sniff)
      const res: DiskResult = {
        op: d.op, source: d.source, verdict: s(ev.verdict, 'unknown'), at: now(), elapsed: n(ev.elapsed),
        okSectors: n(ev.ev === 'verify_done' ? ev.same_sectors : ev.ok_sectors), totalSectors: n(ev.total_sectors),
        path: s(ev.ev === 'image_done' ? ev.out : ev.image), remote: optStr(ev.remote),
        detail: ev.ev === 'image_done' ? `${s(sniff.kind, 'unknown')}${sniff.detail ? `: ${s(sniff.detail)}` : ''}`
          : ev.ev === 'write_done' ? `${arr(ev.bad_tracks).length} bad tracks${ev.format ? ', formatted first' : ''}${ev.verify === false ? ', not read back' : ', every track read back'}` +
            (ev.cache_flush_error ? `; the kernel cache of the disk was not dropped (${s(ev.cache_flush_error)}): eject and reinsert it before reading it here` : '')
            : `${n(ev.differing_sectors)} differing sectors, ${n(ev.unread_sectors)} unread`,
        listing: arr(ev.listing).map(x => s(x)).slice(0, 60),
      }
      await update($, result, () => res)
      const good = (res.verdict === 'complete' || res.verdict === 'identical') && !ev.cache_flush_error
      const line = describe(ev).join(' ')
      await note($, line, good ? 'ok' : 'warn')
      $.ui.toast(`${d.kind} ${res.verdict}: ${res.okSectors}/${res.totalSectors} sectors`)
      break
    }
    case 'image_error': case 'write_error': case 'verify_error': case 'error': {
      const why = s(ev.reason ?? ev.error, 'unknown error')
      await note($, `${d.kind}: ${why}`, 'error')
      await update($, job, (j): AtariJob => ({ ...j, error: why }))
      break
    }
    case 'tool': case 'runner_load': case 'runner_exec': case 'runner_run': case 'log':
      await note($, describe(ev).join(' '), 'info')
      if (ev.ev === 'runner_exec' || ev.ev === 'runner_run') await update($, job, (j): AtariJob => ({ ...j, message: 'waiting for the Atari to start' }))
      break
    case 'debug':
      if (ev.text) await note($, `ST: ${s(ev.text)}`, 'info')
      break
    default: break
  }
}

/**
 * Start a disk job detached: the pane's track map follows it, `/atari status` reports how it ended. `r` is the slot
 * the caller claimed before its first await; a disk job claims its own when given none.
 */
async function startDisk($: Dollar, d: DiskJob, begin: string, held?: Running): Promise<string> {
  const r = held ?? claim(d.kind, d.device, d.route)
  if (!r) return busyText()
  r.onSt = d.source === 'atari'
  try {
    await update($, tracks, () => [])
    await update($, result, () => null)
    await update($, map, () => ({ op: d.op, source: d.source, cylinders: 0, heads: 0, spt: 0 }))
    await update($, job, (): AtariJob => ({ ...IDLE, kind: d.kind, disk: true, message: begin, startedAt: now() }))
    await update($, view, (): AtariView => 'floppies')
    await note($, `${d.kind}: ${begin}`, 'info')
  } catch (err) {
    release(r)
    throw err
  }
  void (async () => {
    const { code } = await stream($, r, d.argv, ev => diskEvent($, ev, d))
    const mine = () => slot.running === r || slot.running === null
    if (!mine()) {   // released by a second stop and replaced: the pane is the new job's
      await d.done?.({ result: null, code, stopped: true })
      return
    }
    const end: DiskEnd = { result: await read($, result), code, stopped: r.stopping, error: (await read($, job)).error }
    // a job of the ST's own drive that failed: which app answers, and what has to run when it is not DevOps
    const hint = d.source === 'atari' && code !== 0 && !r.stopping ? await wrongAppHint($, 'sidecart.py', ['image'], false, d.route).catch(() => undefined) : undefined
    if (hint) await note($, hint, 'warn')
    if (!mine()) {
      await d.done?.({ ...end, result: null })
      return
    }
    if (r.stopping && r.onSt) {
      await holdUntilRunnerIdle($, r)
    } else {
      release(r)
      await update($, job, (j): AtariJob => ({
        ...j, kind: 'idle', disk: false,
        message: `${j.error ? `${d.kind} failed: ${j.error}` : `${d.kind} ${r.stopping ? 'stopped' : 'ended'} (exit ${String(code)})`}${hint ? `. ${hint}` : ''}`,
      }))
      $.ui.status(undefined)
      if (d.source === 'atari' && !hint) await run($, 'sidecart.py', ['status'], 40000, true, d.route).catch(() => undefined)
    }
    await run($, 'stdisk.py', ['shelf', imagesDir()], 30000).catch(() => undefined)
    await d.done?.(end)
  })().catch(err => failed($, d.kind, err, r))
  return `${d.kind} started: ${begin}. The Floppies view of the pane follows it; /atari status reports how it ended.`
}

async function usbJob($: Dollar, kind: string, op: DiskOp, args: string[], begin: string, done?: (end: DiskEnd) => Promise<void>): Promise<string> {
  // the slot is taken before the runner is looked for, which takes several process runs
  const r = claim(kind, 'usb')
  if (!r) return busyText()
  let how: DiskRunner
  try {
    how = await ensureRunner($, op === 'write')
  } catch (err) {
    release(r)
    throw err
  }
  if (how === 'none' || r.stopping) {
    release(r)
    return r.stopping ? `${kind} stopped before it started` : op === 'write' ? NO_WRITE_RUNNER : NO_RUNNER
  }
  return startDisk($, { kind, op, source: 'usb', device: 'usb', argv: floppyArgv(how, args), done }, begin, r)
}

/** The image file a USB read writes: a bare or relative name lands in floppies/ under the data folder. */
function usbOut(outArg?: string): string {
  const out = outArg?.trim()
  if (!out) return `${imagesDir()}/usb-${stamp()}.img`
  return out.startsWith('/') ? out : `${imagesDir()}/${out}`
}

/** `done`, when given, is told how the read ended (after the slot is free), so a caller can go on with the file. */
export function usbImage($: Dollar, outArg?: string, done?: (end: DiskEnd) => Promise<void>): Promise<string> {
  const out = usbOut(outArg)
  return usbJob($, 'usb image', 'read', ['image', out, '--track-tries', '2', '--sector-tries', '1'], `reading the disk in the USB drive to ${out}`, done)
}

export function usbVerify($: Dollar, image: string): Promise<string> {
  return usbJob($, 'usb verify', 'verify', ['verify', image], `comparing the disk in the USB drive with ${image} (read-only)`)
}

export function usbWrite($: Dollar, image: string, noverify: boolean): Promise<string> {
  return usbJob($, 'usb write', 'write', ['write', image, '--yes', ...(noverify ? ['--no-verify'] : [])],
    `writing ${image} to the disk in the USB drive; everything on that disk is replaced`)
}

/** Image the disk in the Atari's own drive A: STIMAGE.TOS runs on the ST through the DevOps runner. */
export function atariImage($: Dollar, nameArg?: string, route: Route = realRoute()): Promise<string> {
  const d = new Date()
  const pad = (x: number) => String(x).padStart(2, '0')
  const name = nameArg?.trim() ? name83(nameArg.trim()) : `ST${pad(d.getDate())}${pad(d.getHours())}${pad(d.getMinutes())}`
  const out = `${imagesDir()}/${name}.ST`
  return startDisk($, { kind: 'atari image', op: 'read', source: 'atari', device: 'cart', argv: workerArgv('sidecart.py', ['image', name, '--out', out], route), route },
    `reading the disk in the Atari's drive A: to ${out} (also /FLOPPIES/${name}.ST on the card)`)
}

/** Write an image to the floppy in the Atari's drive A: STWRITE.TOS runs on the ST through the DevOps runner. */
export function atariWrite($: Dollar, image: string, format: boolean, noverify: boolean, route: Route = realRoute()): Promise<string> {
  const args = ['write', image, '--yes', ...(format ? ['--format'] : []), ...(noverify ? ['--noverify'] : [])]
  return startDisk($, { kind: 'atari write', op: 'write', source: 'atari', device: 'cart', argv: workerArgv('sidecart.py', args, route), route },
    `writing ${image} to the floppy in the Atari's drive A:${format ? ', formatting each track first' : ''}; everything on that disk is replaced`)
}

/**
 * The first stop ends the job's child; its slot stays held until the child has ended, and for a program on the ST
 * until the runner is idle. A second stop releases the slot at once, whatever still runs.
 */
export async function stopRunning($: Dollar): Promise<string> {
  // the emulator is held outside the slot: stop ends it too, and says so
  const emulated = emuHeld() ? await emuStop($) : undefined
  const words = await stopJob($)
  if (!emulated) return words
  return words === 'nothing is running' ? emulated : `${emulated}\n${words}`
}

async function stopJob($: Dollar): Promise<string> {
  const r = slot.running
  if (!r) return 'nothing is running'
  const onSt = r.onSt === true
  if (r.stopping) {
    release(r)
    await update($, job, (j): AtariJob => ({ ...j, kind: 'idle', disk: false, message: `${r.kind} released without waiting for it to end` }))
    await note($, `${r.kind} released by a second stop`, 'warn')
    $.ui.status(undefined)
    return `${r.kind}: released without waiting for it to end` + (onSt ? '; a program on the ST may still be running' : '')
  }
  r.stop()
  r.stopping = true
  await update($, job, (j): AtariJob => ({ ...j, message: `${r.kind}: stopping` }))
  await note($, `${r.kind} stop requested`, 'warn')
  return `${r.kind}: stop requested; the slot frees once it has ended` +
    (onSt ? ' and the ST\'s runner is idle (a program already started on the ST runs to its end)' : '') + '. /atari stop again frees it at once.'
}

// ---------------------------------------------------------------- studio menu, library, images, MIDI

export async function menuRun($: Dollar, args: string[], timeoutMs = 60000): Promise<string> {
  // push, pull and show --card reach the card; the other verbs edit the master list on this host
  if (['push', 'pull'].includes(args[0] ?? '') || args.includes('--card')) {
    const busy = cartBusy()
    if (busy) return busy
  }
  const ran = await run($, 'studio.py', ['menu', ...args], timeoutMs)
  const edited = args[0] !== undefined && !['show', 'push', 'pull'].includes(args[0])
  if (edited && ran.code === 0) await note($, `menu ${args.join(' ')}: push it to the card when done`, 'ok')
  const moved = ran.events.find(e => e.ev === 'transfer')
  if (moved) await note($, describe(moved).join(' '), moved.verified === false ? 'error' : 'ok')
  return render(ran)
}

function asShelf(ran: Ran): LibraryShelf {
  const ev = ran.events.find(e => e.ev === 'shelf')
  if (!ev) return null
  const titles = ran.events.filter(e => e.ev === 'title')
  const followers = titles.filter(t => t.vs === 'spp' || t.vs === 'clock')
  const named = (rig: string) => titles.filter(t => t.rig === rig).map(t => `${s(t.title)}${t.licence && t.licence !== 'free' ? ` (${s(t.licence)})` : ''}`)
  return {
    root: s(ev.root), titles: n(ev.titles), files: n(ev.files), bytes: n(ev.bytes), held: arr(ev.held).length, at: now(),
    categories: arr(ev.categories).map(o).map(c => ({
      category: s(c.category), name: s(c.name), titles: n(c.titles), files: n(c.files), bytes: n(c.bytes), rig: n(c.rig), other: n(c.other), mono: n(c.mono),
    })),
    d20: named('d20'), juno: named('juno'),
    vs: followers.map(t => `${s(t.title)}: ${vsPhrase(s(t.vs), s(t.vs_basis))}`),
    vsPrograms: followers.filter(t => s(t.program)).map(t => ({ program: s(t.program), title: s(t.title), vs: s(t.vs), basis: s(t.vs_basis) })),
  }
}

/** The library on this host: the shelf by category, or its titles filtered by a category, a rig fit, a licence or a screen. */
export async function libStatus($: Dollar, filter?: string): Promise<string> {
  const ran = await run($, 'library.py', ['status'], 60000)
  const sh = asShelf(ran)
  if (sh) await update($, shelf, () => sh)
  if (!filter) return render({ ...ran, events: ran.events.filter(e => e.ev !== 'title') })
  // a worker that failed is not an empty search: show what it said
  if (!sh || ran.code !== 0) return `the library could not be read: ${render(ran)}`
  const f = filter.toLowerCase()
  // vs, spp and clock ask about the VS-1680 column only: a title that merely has "clock" in its name is not a follower
  const vsAsk = f === 'vs' || f === 'spp' || f === 'clock'
  const hit = ran.events.filter(e => e.ev === 'title' && (vsAsk ? (f === 'vs' ? e.vs === 'spp' || e.vs === 'clock' : e.vs === f) : f === 'all' ||
    [e.category, e.rig, e.licence, e.screen, e.dir].some(x => s(x).toLowerCase() === f) || s(e.title).toLowerCase().includes(f)))
  if (hit.length === 0) return `no title matches "${filter}" (a category such as SEQ, a rig fit any | d20 | juno | other, a licence, a screen such as mono, part of a title, vs | spp | clock for the titles that follow a VS-1680, or all)`
  return [`${hit.length} titles for "${filter}":   CATEGORY/DIR, title, licence, rig, screen, program on D:`, ...hit.flatMap(describe)].join('\n')
}

export async function imageShelf($: Dollar, folder?: string): Promise<string> {
  return render(await run($, 'stdisk.py', ['shelf', folder?.trim() || imagesDir()], 30000))
}

/** The raw MIDI ports ALSA shows on this host. The synths hang off the ST, so none is the expected answer here. */
export async function midiPorts($: Dollar): Promise<string> {
  let ports: string[] = []
  let error: string | undefined
  try {
    const r = await $.process.run(['/usr/bin/amidi', '-l'], { timeoutMs: 10000 })
    ports = r.stdout.split('\n').map(l => l.trim()).filter(l => l && !/^Dir\s+Device/.test(l))
    if (r.exitCode !== 0) error = r.stderr.trim().slice(0, 200) || `amidi exit ${r.exitCode}`
  } catch (err) {
    error = String(err)
  }
  await update($, midi, () => ({ ports, error, at: now() }))
  if (error) return `host MIDI: amidi -l failed: ${error}`
  if (ports.length === 0) return 'host MIDI: amidi -l lists no raw MIDI port on this host. MIDI runs between the ST and the synths; this host reaches the ST through the cartridge only.'
  return [`host MIDI: ${ports.length} raw port(s)`, ...ports.map(p => `  ${p}`)].join('\n')
}

// ---------------------------------------------------------------- the summary

export async function summary($: Dollar): Promise<string> {
  const c = await read($, cartridge)
  const dv = await read($, devops)
  const mn = await read($, menu)
  const lib = await read($, library)
  const sh = await read($, shelf)
  const d = await read($, drive)
  const m = await read($, media)
  const j = await read($, job)
  const r = await read($, result)
  const im = await read($, images)
  const lines = [
    c ? `cartridge ${c.host}${c.emu ? ' (emulated)' : ''}: ${c.mode}${c.version ? ` ${c.version}` : ''} (${c.detail})` : `cartridge ${cfg.host}: not checked yet`,
    ...(c?.mode === 'devops' && dv?.ok ? [`  DevOps: card ${dv.fs ?? '?'} ${dv.freeB === undefined ? '?' : size(dv.freeB)} free, runner ${dv.runnerActive ? 'active' : 'inactive'}${dv.runnerBusy ? ' (busy)' : ''}`] : []),
    mn ? `STUDIO menu: ${mn.entries.length} of 9 entries, entry 1 after ${mn.wait} s, ${mn.cardSame === true ? 'card copy identical' : mn.cardSame === false ? 'card copy DIFFERS' : 'card copy not compared'}` : 'STUDIO menu: not read yet',
    sh ? `library on this host: ${sh.titles} titles, ${sh.files} files, ${size(sh.bytes)}; ${sh.held} held back` : 'library on this host: not read yet',
    lib ? `library on the card (${new Date(lib.at).toISOString().slice(0, 16).replace('T', ' ')} UTC, ${lib.scope}): ${lib.complete ? 'complete' : `missing ${lib.missing}, mismatched ${lib.mismatched}, exit ${lib.exit}`}, ${lib.files} files in ${lib.titles} titles`
      : 'library on the card: not checked in this session',
    d ? `USB drive: ${d.model} on ${d.dev}; media ${m ? `${m.label} (${m.media}${m.writeProtect ? ', write protected' : ''})` : 'unknown'}` : 'USB drive: not probed',
    im ? `images on this host: ${im.count} in ${im.folder}` : 'images on this host: not listed yet',
    vsLine(await read($, vstudio)),
    camerasLine(await read($, cameras)),
    `settings (${cfg.from}): cartridge ${cfg.host}, data folder ${cfg.home}, library ${cfg.library}, workers ${cfg.workers}`,
    await targetLine($),
    `job: ${j.kind === 'idle' ? j.message : `${j.kind}: ${j.message}`}${j.disk && j.totalTracks ? ` (${j.doneTracks}/${j.totalTracks} tracks, ${clock(j.elapsed)})` : ''}${j.error ? `; error: ${j.error}` : ''}`,
  ]
  if (r) lines.push(`last disk job: ${r.op} on the ${r.source === 'atari' ? 'Atari drive A:' : 'USB drive'}: ${r.verdict}, ${r.okSectors}/${r.totalSectors} sectors; ${r.detail}`, `  ${r.path}${r.remote ? `   card: ${r.remote}` : ''}`)
  return lines.join('\n')
}
