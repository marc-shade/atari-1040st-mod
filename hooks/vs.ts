// VS Studio, the Roland VS-1680 controller for the 1040ST (VSTUDIO.PRG): what its source folder holds, its builder,
// the staged release, the release on the card, the mod's emulated ST booted from its disk, and the VS-1680 emulator
// (Hatari with VS Studio wired by MIDI to a virtual recorder, on the desktop) with the recorder's state read live.
//
// Gaps / not covered: the program's source and its Hatari suites live in their own folder (ATARI_VSTUDIO) and are
// not part of this mod; `vs build` reports the builder's exit and runs no suite. `vs install` reads every upload
// back, but whether the ST then starts the program is not seen from here: on TOS 1.00 it was started from the
// Drives Emulator with VSTUDIO.ST in A: (the real rig, 2026-12-06), and opening it from the card folder through DevOps
// returned to the desktop. `vs boot` wires the mod's emulated ST to the same model with no window (serve --midi vs1680)
// and opens VSTUDIO.PRG by a double-click placed from the disk's DESKTOP.INF (TOS 1.00, medium resolution, measured
// under Hatari; TOS 1.04 reads C:'s DESKTOP.INF, so vs boot gives serve the disk's own with --desk). `vs transport`
// presses VS Studio's own transport buttons and waits until the model is in the mode that button sets. What the VS view shows of either is what the virtual recorder writes to its
// folder (state.json, read once a second while the VS view is the page): a model of the VS-1680, not the real one.
import { atom, read, update } from 'claude-code'

import type { AtariView, StudioMenu, VsFile, VsPacket, VsRecorder, VsStudio, VsTrack } from '../types'
import { said } from './cams'
import { render } from './describe'
import type { Ran } from './describe'
import { menuRun } from './domain'
import { emuHeld, emuStart, emuStop } from './emu'
import { arr, n, note, now, o, optStr, quietLog, realRoute, s, slot } from './state'
import type { Dollar, Ev } from './state'
import { busyText, long, run } from './work'

// The engine's scan wants each state value named in the file that reads or writes it: the same atoms as pane.tsx.
const vstudio = atom({ plugin: 'atari-1040st', key: 'vstudio' } as const, null as VsStudio, { shape: 'vstudio-1' })
const menu = atom({ plugin: 'atari-1040st', key: 'menu' } as const, null as StudioMenu, { shape: 'menu-1' })
const vsrecorder = atom({ plugin: 'atari-1040st', key: 'vsrecorder' } as const, null as VsRecorder, { shape: 'vsrecorder-1' })
const view = atom({ plugin: 'atari-1040st', key: 'view' } as const, 'studio' as AtariView, { shape: 'view-1' })

/** Where the release goes on the card (the GEMDRIVE folder: D: on the ST). */
export const VS_CARD_DIR = '/VSTUDIO'
export const VS_CARD_IMAGE = '/FLOPPIES/VSTUDIO.ST'
export const VS_MENU_ENTRY = 'VS Studio=D:\\VSTUDIO\\VSTUDIO.PRG'
const VS_MENU_PATH = 'D:\\VSTUDIO\\VSTUDIO.PRG'

/** What the recorder must be set to for VS Studio (its manual, STUDIO.TXT, START). */
export const VS_SETTINGS = 'On the VS-1680: MMC Slave, Device ID 17, MIDI Thru = Out, SysEx Rx and Tx on, Mixer Control Type = C.C. Atari MIDI OUT to VS IN, VS OUT to Atari IN.'
/** How it was started on the real 1040ST (vs1680/HATARI-RESULTS.md, 2026-12-06). */
export const VS_START = 'On the ST: medium resolution; in the Drives Emulator put /FLOPPIES/VSTUDIO.ST in drive A: and open A:\\VSTUDIO.PRG (how it was run on the real rig on 2026-12-06). ' +
  'Opened from the card folder through DevOps GEMDRIVE on TOS 1.00 it returned to the desktop.'

function asFile(v: unknown): VsFile | undefined {
  const f = o(v)
  return optStr(f.path) ? { path: s(f.path), bytes: n(f.bytes), sha256: s(f.sha256), mtime: n(f.mtime) } : undefined
}

function asVs(ev: Ev, card?: string): VsStudio {
  return {
    dir: s(ev.dir), found: ev.found === true, prg: asFile(ev.prg), image: asFile(ev.image), stale: arr(ev.stale).map(x => s(x)),
    missingTools: arr(ev.missing_tools).map(x => s(x)), staged: asFile(ev.staged), stagedSame: ev.staged_same === true,
    release: optStr(ev.release), releaseFiles: n(ev.release_files), emulator: s(ev.emulator, 'unknown'), manual: optStr(ev.manual),
    results: optStr(ev.results), card, at: now(),
  }
}

/** The recorder fields of a state.json (or of the worker's copy of one). */
function recorderFields(data: Record<string, unknown>): { mode: string; seconds: number; device: number; sync: string; rx: number; tx: number; tracks: VsTrack[] } {
  return {
    mode: s(data.mode, '?'), seconds: n(data.seconds), device: n(data.device), sync: s(data.sync, '?'), rx: n(data.rx_bytes), tx: n(data.tx_bytes),
    tracks: arr(data.tracks).slice(0, 16).map((t): VsTrack => {
      const x = o(t)
      return { level: n(x.level), pan: n(x.pan), status: s(x.status, '?'), take: n(x.take), ...(typeof x.meter === 'number' ? { meter: x.meter } : {}) }
    }),
  }
}

function asRecorder(ev: Ev): VsRecorder {
  const runDir = optStr(ev.run_dir)
  const data = o(ev.recorder)
  if (!runDir || !Array.isArray(data.tracks)) return null
  return {
    runDir, source: ev.state === 'embedded' ? 'embedded' : 'bench', ...recorderFields(data), at: now(),
    traffic: arr(ev.traffic).map((p): VsPacket => { const x = o(p); return { seq: n(x.seq), direction: s(x.direction), message: s(x.message), hex: s(x.hex) } }),
  }
}

/** Fold a worker run's `vstudio` and `vs_emulator` lines into the atoms; what the card holds is kept. */
async function absorbVs($: Dollar, ran: Ran): Promise<void> {
  const ev = ran.events.find(e => e.ev === 'vstudio')
  if (ev) await update($, vstudio, (x): VsStudio => {
    const got = asVs(ev, x?.card)
    // a report made without asking systemd keeps the word it had for the emulator
    return got && got.emulator === 'unknown' && x ? { ...got, emulator: x.emulator } : got
  })
  const em = ran.events.filter(e => e.ev === 'vs_emulator').pop()
  if (em?.state === 'embedded') {
    // the model on the mod's emulated ST: the desktop bench keeps its own word
    const got = asRecorder(em)
    if (got) await update($, vsrecorder, (): VsRecorder => got)
  } else if (em) {
    await update($, vstudio, (x): VsStudio => x && { ...x, emulator: s(em.state, 'unknown'), at: now() })
    // a stopped bench says nothing of the embedded model, which keeps its place
    await update($, vsrecorder, (x): VsRecorder => asRecorder(em) ?? (x?.source === 'embedded' ? x : null))
  }
}

// ---------------------------------------------------------------- the virtual recorder, read live

/** How often the VS view re-reads the recorder's state file, and how often it asks the worker for the whole picture. */
const LIVE_MS = 1000
const FULL_EVERY = 30

export const vsLive: { timer: { cancel: () => void } | null; reading: boolean; ticks: number; misses: number; last: string } =
  { timer: null, reading: false, ticks: 0, misses: 0, last: '' }

export function vsUnwatch(): void {
  vsLive.timer?.cancel()
  vsLive.timer = null
  vsLive.reading = false
}

/** The worker's full read of a recorder: the embedded model by its folder, the desktop bench through its unit. */
export function fullReadArgs(rec: NonNullable<VsRecorder>): string[] {
  return rec.source === 'embedded' ? ['emulator', 'status', '--dir', rec.runDir] : ['emulator', 'status']
}

async function vsTick($: Dollar): Promise<void> {
  if (vsLive.reading) return
  vsLive.reading = true
  try {
    const rec = await read($, vsrecorder)
    if ((await read($, view)) !== 'vs' || !rec) return vsUnwatch()
    // the embedded model ends with the emulated ST
    if (rec.source === 'embedded' && !emuHeld()) return vsUnwatch()
    if (++vsLive.ticks % FULL_EVERY === 0) {
      // the unit's own word (a stopped emulator ends the watch) or the embedded model's folder, and the last packets
      await absorbVs($, await run($, 'vstudio.py', fullReadArgs(rec), 60000, false))
      return
    }
    const text = await $.fs.read(`${rec.runDir}/state.json`).catch(() => undefined)
    if (typeof text !== 'string') {
      if (++vsLive.misses >= 5) vsUnwatch()
      return
    }
    vsLive.misses = 0
    if (text === vsLive.last) return
    vsLive.last = text
    let data: unknown
    try { data = JSON.parse(text) } catch { return }
    if (!Array.isArray(o(data).tracks)) return
    await update($, vsrecorder, (x): VsRecorder => x && { ...x, ...recorderFields(o(data)), at: now() })
  } finally {
    vsLive.reading = false
  }
}

/** Keep the recorder's state fresh while the VS view is the page; ends by itself on another page or with no recorder. */
export function vsWatch($: Dollar): void {
  if (vsLive.timer) return
  vsLive.misses = 0
  // a host with no timers leaves the page on what the last status read: the r button still refreshes it
  try {
    vsLive.timer = $.clock.every(LIVE_MS, () => { void vsTick($).catch(err => quietLog($, `vs recorder: ${String(err)}`)) })
  } catch (err) {
    quietLog($, `vs recorder watch: ${String(err)}`)
  }
}

export async function vsStatus($: Dollar): Promise<string> {
  const ran = await run($, 'vstudio.py', ['status'], 60000, false)
  await absorbVs($, ran)
  return said(ran)
}

/** The folder's own builder, as a job the pane follows; then the new build. */
export async function vsBuild($: Dollar): Promise<string> {
  const ran = await long($, 'vs build', 'host', 'vstudio.py', ['build'], false)
  await absorbVs($, ran)
  const text = said(ran)
  return ran.code === 0 ? `${text}\n/atari vs stage puts this build where emu, card and usb verbs find it; /atari vs install uploads it.` : text
}

export async function vsStage($: Dollar): Promise<{ text: string; ran: Ran }> {
  const ran = await run($, 'vstudio.py', ['stage'], 180000, false)
  if (ran.code === 0) await absorbVs($, await run($, 'vstudio.py', ['status'], 60000, false))
  return { text: said(ran), ran }
}

/**
 * Stage the build, then upload it to the card with every file read back: the disk image to /FLOPPIES (what the
 * Drives Emulator mounts) and the loose files to /VSTUDIO (D:\VSTUDIO on the ST). `withMenu` adds the STUDIO menu
 * entry when the list has none for it, and pushes the list.
 */
export async function vsInstall($: Dollar, withMenu: boolean): Promise<string> {
  if (slot.running?.device === 'cart') return busyText()
  const staged = await vsStage($)
  if (staged.ran.code !== 0) return staged.text
  const ev = staged.ran.events.find(e => e.ev === 'vs_staged')
  const image = optStr(ev?.image), release = optStr(ev?.release)
  const files = arr(ev?.files).map(x => s(x)).filter(Boolean)
  if (!image || !release || !files.length) return `${staged.text}\nthe staging step named no files: nothing was uploaded`
  const route = realRoute()
  const lines = [staged.text]
  const uploads: [string, string][] = [[image, VS_CARD_IMAGE], ...files.map((f): [string, string] => [`${release}/${f}`, `${VS_CARD_DIR}/${f}`])]
  let done = 0
  for (const [local, remote] of uploads) {
    const ran = await long($, `vs install ${done + 1}/${uploads.length}`, 'cart', 'card.py', ['put', local, remote, '--mkdirs', '--check'], false, undefined, route)
    if (ran.code !== 0) {
      const words = `${done} of ${uploads.length} files uploaded and read back; ${remote} failed`
      await update($, vstudio, (x): VsStudio => x && { ...x, card: `${words} (${new Date(now()).toISOString().slice(0, 16)}Z)` })
      return [...lines, `${words}: ${render(ran)}`, 'A manage app must be running on the cartridge (DevOps or the File Manager): /atari cart status.'].join('\n')
    }
    done++
  }
  const sha = s(ev?.sha256).slice(0, 12)
  const words = `build ${sha} on the card: ${VS_CARD_IMAGE} and ${files.length} files in ${VS_CARD_DIR}, each read back`
  await update($, vstudio, (x): VsStudio => x && { ...x, card: `${words} (${new Date(now()).toISOString().slice(0, 16)}Z)` })
  await note($, `vs install: ${words}`, 'ok')
  lines.push(words)
  if (withMenu) lines.push(await vsMenu($))
  lines.push(VS_START, VS_SETTINGS)
  return lines.join('\n')
}

/** The STUDIO menu entry for VS Studio: added when the list has none with its path, then the list is pushed. */
async function vsMenu($: Dollar): Promise<string> {
  await menuRun($, ['show'])
  const mn = await read($, menu)
  if (!mn) return 'STUDIO menu: the list could not be read, so no entry was added'
  const has = mn.entries.some(e => e.path.toUpperCase() === VS_MENU_PATH)
  if (!has && mn.entries.length >= 9) return `STUDIO menu: all 9 entries are taken, so none was added (/atari menu set N "${VS_MENU_ENTRY}" replaces one)`
  const added = has ? 'STUDIO menu: the list already has an entry for VS Studio' : await menuRun($, ['add', VS_MENU_ENTRY])
  const pushed = await menuRun($, ['push'], 120000)
  return `${added}\n${pushed}\nStarting VS Studio from the STUDIO menu (TOS 1.04 in RAM, D:) has not been tried on the ST.`
}

/** How long `vs boot` waits for the desktop, the double-click and VS Studio's first MIDI bytes. */
const OPEN_WAIT_S = 150

/**
 * The mod's emulated ST with the staged disk in A: and its MIDI ports on a VS-1680 model with no window; then
 * VSTUDIO.PRG opened, and the VS view on the model.
 */
export async function vsBoot($: Dollar, tos?: string, sync?: string): Promise<string> {
  if (emuHeld()) return 'the emulated ST is already running (one at a time): /atari emu stop first, then /atari vs boot'
  const want = sync === undefined || sync === '' ? undefined : ({ clock: 'Clock', mtc: 'MTC' } as Record<string, string>)[sync.toLowerCase()]
  if (sync && !want) return '/atari vs boot: --sync is Clock or MTC'
  const staged = await vsStage($)
  if (staged.ran.code !== 0) return staged.text
  const ev = staged.ran.events.find(e => e.ev === 'vs_staged')
  const image = optStr(ev?.image), release = optStr(ev?.release)
  if (!image) return `${staged.text}\nthe staging step named no image`
  // the disk's own desktop on C: as well: TOS 1.04 reads C:'s (medium resolution and the A: window come from it)
  const desk = release && arr(ev?.files).some(f => s(f).toUpperCase() === 'DESKTOP.INF') ? `${release}/DESKTOP.INF` : undefined
  const started = await emuStart($, { image, vs1680: true, ...(want ? { sync: want } : {}), ...(tos ? { tos } : {}), ...(desk ? { desk } : {}) })
  if (!/^emulator running/.test(started)) return started
  return `${started}\n${await vsOpen($)}`
}

/** Open VSTUDIO.PRG in the running emulated ST and wait for its first MIDI at the model; then the VS view follows it. */
export async function vsOpen($: Dollar): Promise<string> {
  const opened = await run($, 'vstudio.py', ['open', '--timeout', String(OPEN_WAIT_S)], (OPEN_WAIT_S + 30) * 1000, false)
  await absorbVs($, opened)
  const ev = opened.events.find(e => e.ev === 'vs_open')
  const ok = ev?.ok === true
  if (ok) {
    if (ev?.already !== true) await note($, 'VS Studio open in the Emulator view, talking to the VS-1680 model', 'ok')
    vsWatch($)
  }
  const tail = ok
    ? 'VS Studio is open in the Emulator view (6) and wired to the VS-1680 model; the VS view (8) follows the model live. ' +
      'Its disk is write-protected, so VS Studio keeps no settings. /atari vs transport play|stop|zero|rew|fwd|record|out presses its buttons; /atari emu click and dclick drive the rest.'
    : ev
      ? 'VS Studio did not answer: the Emulator view (6) shows where the ST is; a double-click on VSTUDIO.PRG there opens it, and the VS view still follows the model.'
      : ''
  return [said(opened), tail].filter(Boolean).join('\n')
}

export const VS_TRANSPORT = ['zero', 'rew', 'fwd', 'play', 'stop', 'record', 'out'] as const

/** Press one of VS Studio's transport buttons in the emulated ST and wait until the model is in that button's mode. */
export async function vsTransport($: Dollar, what: string): Promise<string> {
  const w = what.trim().toLowerCase()
  if (!(VS_TRANSPORT as readonly string[]).includes(w)) return `/atari vs transport: ${VS_TRANSPORT.join(', ')}`
  if (!emuHeld()) return 'no emulated ST is running: /atari vs boot starts one with VS Studio open and wired to the VS-1680 model'
  const ran = await run($, 'vstudio.py', ['transport', w], 30000, false)
  // the model's new word now, not at the next tick
  await vsModelRead($)
  const text = said(ran)
  await note($, `vs ${w}: ${text.split('\n').pop() ?? ''}`, ran.code === 0 ? 'ok' : 'error')
  return text
}

/** The worker's full read of the recorder the VS view shows (the embedded model by its folder), folded into the view. */
export async function vsModelRead($: Dollar): Promise<string> {
  const rec = await read($, vsrecorder)
  if (!rec) return 'no recorder has been read yet: /atari vs boot or /atari vs emulator start'
  const ran = await run($, 'vstudio.py', fullReadArgs(rec), 60000, false)
  await absorbVs($, ran)
  return said(ran)
}

/** The embedded emulated ST's end, from the VS view: the model ends with it. */
export async function vsEmbeddedStop($: Dollar): Promise<string> {
  vsUnwatch()
  return emuStop($)
}

/** The VS-1680 emulator: Hatari with VS Studio wired by MIDI to the virtual recorder, two windows on the desktop. */
export async function vsEmulator($: Dollar, what: string, sync?: string): Promise<string> {
  const w = what.trim().toLowerCase() || 'status'
  if (w !== 'start' && w !== 'stop' && w !== 'status') return '/atari vs emulator: start [--sync Clock|MTC], stop or status'
  const want = sync === undefined || sync === '' ? undefined : ['clock', 'mtc'].includes(sync.toLowerCase()) ? (sync.toLowerCase() === 'mtc' ? 'MTC' : 'Clock') : null
  if (want === null) return '/atari vs emulator start: --sync is Clock or MTC'
  const ran = await run($, 'vstudio.py', ['emulator', w, ...(w === 'start' && want ? ['--sync', want] : [])], 120000, false)
  // the emulator's word is kept with the build: read the build first when nothing has yet
  if (!(await read($, vstudio))) await absorbVs($, await run($, 'vstudio.py', ['status'], 60000, false))
  await absorbVs($, ran)
  const text = said(ran)
  if (w !== 'status') await note($, `VS-1680 emulator ${w}: ${ran.code === 0 ? (w === 'start' ? 'running on the desktop' : 'stopped') : text.split('\n').pop() ?? 'failed'}`, ran.code === 0 ? 'ok' : 'error')
  return text
}
