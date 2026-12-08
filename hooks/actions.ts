// Every control the mod offers, in one table: it drives the /atari command, the atari tool, and the help.
import { atom, update } from 'claude-code'

import type { AtariView } from '../types'
import { render } from './describe'
import {
  APP_LABELS, atariImage, atariWrite, boosterApps, cartBack, cartLaunch, cartStatus, imageShelf, libStatus, menuRun, midiPorts,
  stopRunning, summary, usbImage, usbProbe, usbVerify, usbWatch, usbWrite,
} from './domain'
import { camEvents, camSet, camShot, camStart, camStatus, camStop, camZoom, asShow } from './cams'
import { emuCells, emuDisplay, emuStart, emuStop, imagePath, routeFor, setTarget } from './emu'
import { emuEjectToUsb, emuInsertUsb, emuStartUsb, isUsb } from './emuusb'
import { backupsDir, base, downloadsDir, imagesDir, name83, note, paneNote, parent, realRoute, slot, stamp } from './state'
import type { Dollar, Route } from './state'
import { VS_LINK, VS_SETTINGS, VS_START, vsBoot, vsBuild, vsEmulator, vsInstall, vsOpen, vsStage, vsStatus, vsTransport } from './vs'

// The engine's scan wants each state value named in the file that writes it: the same atom as state.ts.
const view = atom({ plugin: 'atari-1040st', key: 'view' } as const, 'studio' as AtariView, { shape: 'view-1' })
import { busyText, isNetworked, long, run, wrongAppHint } from './work'
import type { Script } from './work'

export type Input = {
  action?: string
  app?: string; key?: string; value?: string; confirm?: boolean
  remote?: string; to?: string; local?: string; name?: string; recursive?: boolean; hidden?: boolean; readonly?: boolean; dry?: boolean
  image?: string; inner?: string; folder?: string; kind?: string; label?: string; rw?: boolean; url?: string; words?: string; dbpath?: string
  path?: string; cmdline?: string; seconds?: number; rez?: string; address?: string; size?: number
  out?: string; format?: boolean; noverify?: boolean; files?: string[]; other?: string
  entry?: string; index?: number; card?: boolean
  fix?: boolean; category?: string; title?: string; filter?: string
  level?: number; screenshot?: boolean; rom?: boolean; report?: string; all?: boolean; source?: string
  x?: number; y?: number; x2?: number; y2?: number
  text?: string; scancode?: string; edge?: string; mods?: string; button?: string; commands?: string[]
  view?: string; group?: string
  imageb?: string; tos?: string; mono?: boolean; mem?: number; floppy?: boolean; copy?: boolean; fps?: number
  cart?: string; latency?: number; mute?: number
  drive?: string; cold?: boolean; display?: string; style?: string; tousb?: boolean
  cam?: string; zoom?: boolean; limit?: number; menu?: boolean; sync?: string; vs1680?: boolean
  link?: string; ref?: string; control?: boolean
}
type Field = Exclude<keyof Input, 'action'>

type Spec = {
  group: string
  verb: string
  /** the arguments, as the help shows them after the verb */
  usage: string
  help: string
  /** the command's positional words, in order */
  pos?: readonly Field[]
  /** the field that takes every further word */
  rest?: Field
  /** `rest` keeps flags as text (a program's command line, a menu label) */
  raw?: boolean
  need?: readonly Field[]
  /** set on anything destructive: what it does; the action then needs confirm (--yes). A function gates only the
   * inputs it names (it returns what they do, or undefined for an input that is not destructive). */
  confirm?: string | ((i: Input) => string | undefined)
  /** a verb that is one worker call: its arguments as data (or a sentence saying what is missing). Without it, `perform` has a case for the action. */
  plan?: (i: Input) => Plan | string
}

/** The file a runner path names, read the way sidecart.norm_path reads it (backslashes as slashes, a drive
 * prefix, empty and '.' segments dropped), so a gate on a program's name sees what the runner will start. */
export function programName(p: unknown): string {
  const parts = String(p ?? '').replace(/\\/g, '/').trim().replace(/^[A-Za-z]:/, '').split('/').map(x => x.trim()).filter(x => x !== '' && x !== '.')
  return parts[parts.length - 1] ?? ''
}

// ---------------------------------------------------------------- the rig

export const RIG: { key: string; title: string; lines: string[] }[] = [
  { key: 'st', title: 'Atari 1040ST', lines: [
    'TOS 1.00 in ROM (six socketed chips), 1 MB of RAM (the 4 MB kit will not be fitted), one internal 3.5" double-density drive, colour monitor only:',
    'titles that need the mono monitor cannot run here (the library marks them).',
    'Drive A: 720 KB = 80 cylinders x 2 heads x 9 sectors, MFM, FAT12. A raw sector dump of such a disk is a .ST image.',
    'Studio mode boots /FLOPPIES/STUDIO.ST from the cartridge: TOS 1.04 is loaded into RAM, then the STUDIO menu starts',
    '(9 entries from D:\\STUDIO.INF; S = SidecarTridge setup screen, Q = desktop). GEMDRIVE must be D: (as C: the ST boots from the card).',
    'MIDI runs between the ST and the synths. This host reaches the ST through the cartridge only (the MIDI button shows its own ports).',
  ] },
  { key: 'd20', title: 'Roland D-20', lines: [
    'MIDI IN and OUT with SysEx. D-20 OUT to ST IN is proven (Cubase Lite showed the notes); ST OUT to D-20 IN is not tested yet.',
    'Its floppies are not PC or Atari disks: 3.5" 2DD, Brother-style GCR, 78 tracks, 1 side, 12 x 256-byte sectors (FluxEngine',
    'rolandd20 profile, read 2026-10-25). Neither the USB drive nor the ST\'s drive decodes them; only a flux reader can, and none is attached.',
    'So D-20 sounds and songs move over MIDI (SysEx dumps), not as disk images.',
  ] },
  { key: 'juno', title: 'Roland Juno-60 (MIDI adapter)', lines: [
    'No MIDI of its own: the Juno-60 speaks DCB. This one has a MIDI adapter whose model is not recorded here, so what the Juno',
    'answers to (which channel, notes only or more) is not known. Until the adapter is identified, treat the Juno as a note receiver:',
    'sequencers, arpeggiators and trackers with MIDI out can play it.',
  ] },
  { key: 'vs1680', title: 'Roland VS-1680', lines: [
    'MIDI both ways (Marc, 2026-12-01): VS OUT to ST IN, ST OUT to VS IN. How the D-20 and Juno-60 reach the ST\'s one MIDI IN now is not recorded.',
    'The VS is the master: it cannot follow MIDI Clock, only MTC. The ST sequencer follows the VS\'s clock and song position.',
    'On the VS: SHIFT+F5 SYSTEM, F4 MIDI, MIDI Thru = Out. SHIFT+EXT SYNC: Sync Source INT, Sync Gen MIDIclk (tempo map) or SyncTr (sync track).',
    'It then sends Clock, Start, Continue, Stop and Song Position Pointer, the pointer before it runs and after a locate (Owner\'s Manual p.128-131, Appendices p.35).',
    'On the ST: set the sequencer to external MIDI clock. No sequencer of the library was tried against the real VS-1680.',
    'VS Studio (VSTUDIO.PRG, the VS view) controls it from the ST over MMC, CCs and SysEx. On the real rig (2026-12-06): an Atari fader moved the VS\'s channel 1 level,',
    'and keyboard, mouse and joystick still answered after a physical fader move. Not tried there yet: recording a take, tracks 9-16 and inputs, a long session.',
  ] },
  { key: 'cart', title: 'SidecarTridge Multi-device', lines: [
    'One app runs at a time. Booster (the app manager) launches them: DevOps (the card folder and the runner: the only app that runs',
    'programs on the ST), File Manager (the whole card, image tools, downloads), Drives Emulator (studio mode: no network), and the rest.',
    'Without a key press: Booster to any app, File Manager back to Booster. From DevOps or studio mode Booster needs a key on the ST:',
    'X on the app\'s setup screen (a power-cycle shows it), or S at the STUDIO menu and then X.',
    'No login on any of its pages: keep it on the LAN. Factory reset and firmware upgrade are left to Booster\'s own page on purpose.',
  ] },
  { key: 'disks', title: 'Floppy paths', lines: [
    'The ST\'s drive A: (the right drive for Atari disks): `st image` reads a disk into a .ST, `st write` writes one (DevOps running).',
    'USB drive on this host: reads and writes 1.44 MB disks. The TEAC unit this mod was built with reported HD for every disk',
    '(2026-10-24), so 720 KB disks failed there, and it cannot format: Atari disks go through drive A:.',
    'Emulated drives: the Drives Emulator mounts images from the card; put them in /FLOPPIES and pick them on its setup screen.',
    'Image files on this host: floppies/ under the data folder, which `/atari status` names (`img` verbs make, fill, list, convert and compare them).',
  ] },
]

/** Cubase Lite sits outside titles.tsv (CUBLITE), so what is known of it against the VS-1680 is kept here. vs is spp | clock | no, or '' until a Hatari check says. */
export const CUBASE_LITE_VS: { program: 'D:\\CUBLITE\\CB_LITE.PRG'; vs: string; basis: string } = { program: 'D:\\CUBLITE\\CB_LITE.PRG', vs: '', basis: '' }

export function rigText(): string {
  return RIG.map(c => [c.title, ...c.lines.map(l => `  ${l}`)].join('\n')).join('\n\n')
}

// ---------------------------------------------------------------- running a worker verb

type Plan = {
  script: Script
  args: string[]
  /** set for a worker that takes a while: the job name the pane shows */
  slow?: string
  timeoutMs?: number
  /** the folder to list again once the verb worked */
  relist?: { via: 'card' | 'files'; path: string }
  /** false keeps a tree walk from replacing the folder the pane shows */
  listings?: boolean
  /** the verb reads this host only, so a running cartridge job does not block it */
  local?: boolean
}

/**
 * One worker call, with the checks around it: the job slot, the listing to refresh, the hint when the wrong app runs.
 * `route` is the cartridge the verb's group reaches (the target decides it for cart, card, st and rc).
 */
async function runPlan($: Dollar, p: Plan, route: Route = realRoute()): Promise<string> {
  const net = isNetworked(p.script) && !p.local
  if (net && slot.running?.device === 'cart') return busyText()
  const ran = p.slow
    ? await long($, p.slow, net ? 'cart' : 'host', p.script, p.args, p.listings ?? true, undefined, route)
    : await run($, p.script, p.args, p.timeoutMs ?? 60000, p.listings ?? true, route)
  if (ran.code === 0 && p.relist) await run($, p.relist.via === 'files' ? 'files.py' : 'card.py', ['ls', p.relist.path || '/'], 30000, true, route).catch(() => undefined)
  let text = render(ran)
  // whatever the exit code: when the app that answers does not serve this worker, say what has to run
  if (net && ran.code !== 0 && ran.code !== null) {
    const hint = await wrongAppHint($, p.script, p.args, ran.code === 2, route).catch(() => undefined)
    if (hint) text += `\n${hint}`
  }
  return text
}

const v = (x: string | undefined, d = ''): string => (x === undefined || x === '' ? d : x)
const flag = (on: boolean | undefined, name: string): string[] => (on ? [name] : [])
const isImage = (path: string) => /\.(st|msa|img|rw)$/i.test(path)
const localFor = (remote: string) => `${isImage(remote) ? imagesDir() : downloadsDir()}/${base(remote) || 'FILE'}`

const remotePlan = (...args: string[]): Plan => ({ script: 'remote.py', args })

/** stlink.py: this host only (its link is not the cartridge's Wi-Fi API), no job slot; a screen is 250 exchanges. */
const linkPlan = (args: string[], long = false): Plan => ({ script: 'stlink.py', args, local: true, timeoutMs: long ? 330000 : 120000 })

const STUDIO_ONE_WORD = new Set(['page', 'desk', 'transport', 'key'])
/** `vs ctl`: the words after the action, else the tool's fields (x y x2 y2 for the pointer, text for a name). */
const STUDIO_ACTIONS = new Set(['info', 'state', 'page', 'desk', 'transport', 'click', 'drag', 'hold', 'move', 'release', 'key', 'joy', 'confirm', 'screen'])
function studioPlan(i: Input): Plan | string {
  const action = v(i.value).toLowerCase()
  if (!STUDIO_ACTIONS.has(action)) return `/atari vs ctl: the action is one of ${[...STUDIO_ACTIONS].join(', ')}`
  const words = Array.isArray(i.commands) ? i.commands.map(String) : []
  let args: string[]
  if (words.length) args = words
  else if (['click', 'hold', 'move', 'release'].includes(action) || action === 'drag') {
    const coords = action === 'drag' ? [i.x, i.y, i.x2, i.y2] : [i.x, i.y]
    if (!coords.every((x): x is number => typeof x === 'number' && Number.isInteger(x) && x >= 0)) return `/atari vs ctl ${action}: each coordinate must be a non-negative integer`
    args = coords.map(x => String(x))
  } else if (STUDIO_ONE_WORD.has(action)) args = i.text ? [i.text] : []
  else if (action === 'joy' || action === 'confirm') args = (i.text ?? '').split(/\s+/).filter(Boolean)
  else if (action === 'screen') args = i.out ? [i.out] : []
  else args = []
  // the client parses these with argparse: an option-like word would be read as an option ("-" is the minus key)
  if (args.some(a => a.startsWith('-') && a !== '-')) return `/atari vs ctl ${action}: an argument may not start with '-'`
  return linkPlan(['studio', ...(i.link ? ['--link', i.link] : []), action, ...args], action === 'screen')
}

function remoteScancode(scancode?: string): string | undefined {
  if (typeof scancode === 'string' && /^[0-9a-f]{1,2}$/i.test(scancode)) return scancode.toUpperCase().padStart(2, '0')
}

function remoteMouse(verb: string, coords: (number | undefined)[], ...args: string[]): Plan | string {
  return mousePlan('rc', remotePlan, verb, coords, ...args)
}

function mousePlan(group: string, plan: (...args: string[]) => Plan, verb: string, coords: (number | undefined)[], ...args: string[]): Plan | string {
  if (!coords.every((x): x is number => typeof x === 'number' && Number.isInteger(x) && x >= 0)) {
    return `/atari ${group}: each coordinate must be a non-negative integer`
  }
  return plan(verb, ...coords.map(x => BigInt(x).toString()), ...args)
}

/** emu.py's short verbs: this host only, no --host, no job slot. */
const emuPlan = (...args: string[]): Plan => ({ script: 'emu.py', args, local: true })

function emuDrive(drive: string | undefined): string[] | string {
  if (drive === undefined || drive === '') return []
  const d = drive.trim().toLowerCase()
  return d === 'a' || d === 'b' ? ['--drive', d] : '/atari emu: drive is a or b'
}

async function emuInsert($: Dollar, i: Input): Promise<string> {
  const drive = emuDrive(i.drive)
  if (typeof drive === 'string') return drive
  const image = v(i.image).trim()
  if (isUsb(image)) return emuInsertUsb($, drive)
  if (image.startsWith('-')) return `/atari emu insert: a path cannot start with '-' (it would be read as an option)`
  return runPlan($, emuPlan('insert', imagePath(image), ...drive, ...flag(i.copy, '--copy')))
}

async function emuEject($: Dollar, i: Input): Promise<string> {
  const drive = emuDrive(i.drive)
  if (typeof drive === 'string') return drive
  if (i.tousb === true) return emuEjectToUsb($, drive[1] === 'b' ? 'b' : 'a')
  return runPlan($, emuPlan('eject', ...drive))
}

async function setView($: Dollar, i: Input): Promise<string> {
  const names: AtariView[] = ['studio', 'floppies', 'card', 'library', 'rig', 'emulator', 'cameras', 'vs']
  const want = names.find(x => x === v(i.view).toLowerCase())
  if (!want) return `view is one of ${names.join(', ')}`
  await update($, view, () => want)
  // a page nobody sees is no answer: ask for the pane, and say so when the engine keeps it off screen
  return `pane view: ${want}${await paneNote($)}`
}

// ---------------------------------------------------------------- the table

export const GROUPS: { key: string; title: string; first: string }[] = [
  { key: 'cart', title: 'Cartridge and Booster (one app runs at a time)', first: 'status' },
  { key: 'card', title: 'Card files: the GEMDRIVE folder, D: on the ST (DevOps or the File Manager running)', first: 'ls' },
  { key: 'fm', title: 'File Manager: the whole card, floppy images on the card, downloads (File Manager running)', first: 'ls' },
  { key: 'st', title: 'The Atari through the DevOps runner, and its drive A: (DevOps running)', first: 'status' },
  { key: 'probe', title: 'STPROBE: what the ST reports about itself (run needs DevOps; list, show, diff and import read this host)', first: 'list' },
  { key: 'rc', title: 'ST computer use through REMOTE.ACC (DevOps in GEMDRIVE-only mode)', first: 'status' },
  { key: 'emu', title: 'Hatari on this host: an emulated ST, live in the Emulator view, driven like the real one (one at a time; --cart devops gives it an emulated SidecarTridge)', first: 'status' },
  { key: 'usb', title: 'USB floppy drive on this host', first: 'probe' },
  { key: 'img', title: 'Floppy image files on this host', first: 'shelf' },
  { key: 'menu', title: 'STUDIO boot menu (the master list is on this host; push and pull need a manage app)', first: 'show' },
  { key: 'studio', title: 'Studio mode', first: '' },
  { key: 'lib', title: 'Music software library', first: 'status' },
  { key: 'midi', title: 'MIDI on this host', first: 'ports' },
  { key: 'cam', title: 'Bench cameras on this host: one on the Atari\'s monitor, one on the Roland VS-1680 (live in the Cameras view; a camera streams to one program at a time)', first: 'status' },
  { key: 'vs', title: 'VS Studio: the VS-1680 controller for the ST (VSTUDIO.PRG), built from its own git repository; vs ctl drives it on the real ST through the SidecarTridge link', first: 'status' },
  { key: 'gem', title: 'The real ST\'s GEM desktop through the SidecarTridge link (Drives + GEM Remote over Pico USB, or Drives + GEM Wi-Fi; GEMCTL.ACC on the boot drive; a relay the operator starts)', first: 'status' },
]

export const SPECS: Spec[] = [
  // ---- top level
  { group: 'top', verb: 'status', usage: '', help: 'summary: cartridge mode, menu, library, drives, the running job, the last disk job' },
  { group: 'top', verb: 'stop', usage: '', help: 'stop the running job (a program already started on the ST runs to its end) and the emulator' },
  { group: 'top', verb: 'view', usage: 'studio|floppies|card|library|rig|emulator|cameras|vs', help: 'switch the pane\'s page', pos: ['view'], need: ['view'] },
  { group: 'top', verb: 'rig', usage: '', help: 'the rig cards: 1040ST, D-20, Juno-60, VS-1680, the cartridge, the floppy paths' },
  { group: 'top', verb: 'help', usage: '[GROUP]', help: 'this list, or one group of it', pos: ['group'] },
  { group: 'top', verb: 'target', usage: 'emu|st', pos: ['to'], need: ['to'],
    help: 'which cartridge cart, card, st and rc reach: emu, the emulated cartridge of an emulator started with --cart devops, or st, the real one (the default; ' +
      'set again when the emulator ends and at each session start; after an end nobody asked for, the first cart, card, st or rc command is refused once and sends nothing). ' +
      'fm, usb, img, menu, studio, lib and probe always reach the real devices; the pane\'s first line names the target while it is emu' },
  { group: 'midi', verb: 'ports', usage: '', help: 'the raw MIDI ports ALSA shows on this host (amidi -l)' },

  // ---- the cartridge and Booster
  { group: 'cart', verb: 'status', usage: '', help: 'which app answers (devops | files | booster | offline) and what it reports' },
  { group: 'cart', verb: 'launch', usage: 'APP', help: `Booster starts an app and the mod waits for it: ${Object.keys(APP_LABELS).join(' | ')} | a uuid`, pos: ['app'], need: ['app'] },
  { group: 'cart', verb: 'back', usage: '', help: 'File Manager back to Booster without a key press (the ST resets)' },
  { group: 'cart', verb: 'apps', usage: '', help: 'the apps installed on the card (Booster)' },
  { group: 'cart', verb: 'catalog', usage: '', help: 'the app catalog the cartridge installs from (its own setting, else the public one; a fallback is said)', plan: (() => ({ script: 'booster.py', args: ['catalog'], local: true })) },
  { group: 'cart', verb: 'install', usage: 'APP', help: 'install an app from the catalog, then read Booster\'s app list back (Booster; an installed app needs update)', pos: ['app'], need: ['app'],
    plan: (i => ({ script: 'booster.py', args: ['install', v(i.app)], slow: `install ${v(i.app)}` })) },
  { group: 'cart', verb: 'update', usage: 'APP --yes', help: 'replace an installed app with the catalog\'s version (Booster)', pos: ['app'], need: ['app'],
    confirm: 'replaces that installed app with the catalog\'s version',
    plan: (i => ({ script: 'booster.py', args: ['update', v(i.app), '--yes'], slow: `update ${v(i.app)}` })) },
  { group: 'cart', verb: 'delete', usage: 'APP --yes', help: 'remove an installed app from the card (Booster)', pos: ['app'], need: ['app'],
    confirm: 'removes that app from the card', plan: (i => ({ script: 'booster.py', args: ['delete', v(i.app), '--yes'] })) },
  { group: 'cart', verb: 'info', usage: '', help: 'the device as Booster shows it: firmware, microSD, signal, saved settings, newer firmware offered or not',
    plan: (() => ({ script: 'booster.py', args: ['info'] })) },
  { group: 'cart', verb: 'wifi', usage: '', help: 'the WiFi networks of the cartridge\'s last scan (Booster)', plan: (() => ({ script: 'booster.py', args: ['wifi'] })) },
  { group: 'cart', verb: 'set', usage: 'KEY VALUE --yes', help: 'change a saved setting: HOSTNAME, SD_BAUD_RATE_KB, WIFI_COUNTRY, WIFI_POWER, WIFI_RSSI (Booster; after a reboot)',
    pos: ['key', 'value'], need: ['key', 'value'], confirm: 'changes a setting the cartridge keeps',
    plan: (i => ({ script: 'booster.py', args: ['set', v(i.key), v(i.value), '--yes'] })) },
  { group: 'cart', verb: 'reboot', usage: '--yes', help: 'restart the cartridge (Booster); it comes back at Booster', confirm: 'restarts the cartridge and with it whatever the ST runs',
    plan: (() => ({ script: 'booster.py', args: ['reboot', '--yes'] })) },

  // ---- card files (GEMDRIVE folder)
  { group: 'card', verb: 'status', usage: '', help: 'which manage app serves the card, free space, upload limit', plan: (() => ({ script: 'card.py', args: ['status'] })) },
  { group: 'card', verb: 'ls', usage: '[PATH]', help: 'list a folder (default /)', pos: ['remote'], plan: (i => ({ script: 'card.py', args: ['ls', v(i.remote, '/')] })) },
  { group: 'card', verb: 'tree', usage: '[PATH]', help: 'every file under a folder, with a count and size', pos: ['remote'],
    plan: (i => ({ script: 'card.py', args: ['tree', v(i.remote, '/')], slow: 'card tree', listings: false })) },
  { group: 'card', verb: 'get', usage: 'REMOTE [LOCAL]', help: 'download a file (images land in floppies/, other files in from-card/, both under the data folder)', pos: ['remote', 'local'], need: ['remote'],
    plan: (i => ({ script: 'card.py', args: ['get', v(i.remote), v(i.local, localFor(v(i.remote)))], slow: 'card download' })) },
  { group: 'card', verb: 'put', usage: 'LOCAL [REMOTE]', help: 'upload a file, read it back and compare (an image defaults to /FLOPPIES/NAME.ST)', pos: ['local', 'remote'], need: ['local'],
    plan: i => {
      const local = v(i.local)
      const remote = v(i.remote, isImage(local) ? `/FLOPPIES/${name83(local)}.ST` : '')
      if (!remote) return 'card put needs REMOTE for a file that is not a floppy image'
      return { script: 'card.py', args: ['put', local, remote, '--mkdirs', '--check'], slow: 'card upload', relist: { via: 'card', path: parent(remote) } }
    } },
  { group: 'card', verb: 'mkdir', usage: 'PATH', help: 'make a folder', pos: ['remote'], need: ['remote'],
    plan: (i => ({ script: 'card.py', args: ['mkdir', v(i.remote)], relist: { via: 'card', path: parent(v(i.remote)) } })) },
  { group: 'card', verb: 'mv', usage: 'FROM TO', help: 'move or rename a file or folder', pos: ['remote', 'to'], need: ['remote', 'to'],
    plan: (i => ({ script: 'card.py', args: ['mv', v(i.remote), v(i.to)], relist: { via: 'card', path: parent(v(i.to)) } })) },
  { group: 'card', verb: 'remove', usage: 'PATH', help: 'delete a file or folder the careful way: every file is first copied to card-backups/ under the data folder and size-checked', pos: ['remote'], need: ['remote'],
    plan: (i => ({ script: 'card.py', args: ['remove', v(i.remote), '--backup', `${backupsDir()}/${stamp()}`], slow: 'card remove', listings: false, relist: { via: 'card', path: parent(v(i.remote)) } })) },
  { group: 'card', verb: 'rm', usage: 'PATH --yes', help: 'delete one file with no backup', pos: ['remote'], need: ['remote'], confirm: 'deletes that file on the card with no backup',
    plan: (i => ({ script: 'card.py', args: ['rm', v(i.remote), '--yes'], relist: { via: 'card', path: parent(v(i.remote)) } })) },
  { group: 'card', verb: 'rmdir', usage: 'PATH --yes', help: 'delete an empty folder', pos: ['remote'], need: ['remote'], confirm: 'deletes that folder on the card',
    plan: (i => ({ script: 'card.py', args: ['rmdir', v(i.remote), '--yes'], relist: { via: 'card', path: parent(v(i.remote)) } })) },
  { group: 'card', verb: 'sync', usage: 'LOCALDIR REMOTEDIR [--dry]', help: 'upload a host folder (names mapped to 8.3), skipping files already there with the same size', pos: ['local', 'remote'], need: ['local', 'remote'],
    plan: (i => ({ script: 'card.py', args: ['sync', v(i.local), v(i.remote), ...flag(i.dry, '--dry')], slow: 'card sync', listings: false })) },

  // ---- File Manager (whole card)
  { group: 'fm', verb: 'status', usage: '', help: 'is the File Manager answering, and its version', plan: (() => ({ script: 'files.py', args: ['status'] })) },
  { group: 'fm', verb: 'ls', usage: '[PATH]', help: 'list a folder of the whole card (default /; long names allowed)', pos: ['remote'],
    plan: (i => ({ script: 'files.py', args: ['ls', v(i.remote, '/')] })) },
  { group: 'fm', verb: 'tree', usage: '[PATH]', help: 'every file under a folder of the card', pos: ['remote'],
    plan: (i => ({ script: 'files.py', args: ['tree', v(i.remote, '/')], slow: 'card tree', listings: false })) },
  { group: 'fm', verb: 'get', usage: 'REMOTE [LOCAL]', help: 'download a file (about 20 KB/s)', pos: ['remote', 'local'], need: ['remote'],
    plan: (i => ({ script: 'files.py', args: ['get', v(i.remote), v(i.local, localFor(v(i.remote)))], slow: 'card download' })) },
  { group: 'fm', verb: 'put', usage: 'LOCAL REMOTE', help: 'upload a file; its size is then confirmed in a listing', pos: ['local', 'remote'], need: ['local', 'remote'],
    plan: (i => ({ script: 'files.py', args: ['put', v(i.local), v(i.remote), '--mkdirs'], slow: 'card upload', relist: { via: 'files', path: parent(v(i.remote)) } })) },
  { group: 'fm', verb: 'mkdir', usage: 'PATH', help: 'make a folder (and its parents)', pos: ['remote'], need: ['remote'],
    plan: (i => ({ script: 'files.py', args: ['mkdir', v(i.remote)], relist: { via: 'files', path: parent(v(i.remote)) } })) },
  { group: 'fm', verb: 'rm', usage: 'PATH [--recursive] --yes', help: 'delete a file, or a folder with everything in it; no backup', pos: ['remote'], need: ['remote'],
    confirm: 'deletes on the card with no backup (anywhere on the card, the apps folder included)',
    plan: (i => ({ script: 'files.py', args: ['rm', v(i.remote), ...flag(i.recursive, '--recursive'), '--yes'], relist: { via: 'files', path: parent(v(i.remote)) } })) },
  { group: 'fm', verb: 'ren', usage: 'PATH NEWNAME', help: 'rename in place (NEWNAME is one name, no / or \\)', pos: ['remote', 'name'], need: ['remote', 'name'],
    plan: (i => ({ script: 'files.py', args: ['ren', v(i.remote), v(i.name)], relist: { via: 'files', path: parent(v(i.remote)) } })) },
  { group: 'fm', verb: 'attr', usage: 'PATH [--hidden 0|1] [--readonly 0|1]', help: 'set or clear the hidden and read-only attributes', pos: ['remote'], need: ['remote'],
    plan: (i => ({ script: 'files.py', args: ['attr', v(i.remote), ...(i.hidden === undefined ? [] : ['--hidden', i.hidden ? '1' : '0']), ...(i.readonly === undefined ? [] : ['--readonly', i.readonly ? '1' : '0'])] })) },
  { group: 'fm', verb: 'copy', usage: 'SRC DSTFOLDER', help: 'copy a file or folder on the card', pos: ['remote', 'to'], need: ['remote', 'to'],
    plan: (i => ({ script: 'files.py', args: ['copy', v(i.remote), v(i.to)], slow: 'card copy', relist: { via: 'files', path: v(i.to) } })) },
  { group: 'fm', verb: 'move', usage: 'SRC DSTFOLDER', help: 'move a file or folder on the card', pos: ['remote', 'to'], need: ['remote', 'to'],
    plan: (i => ({ script: 'files.py', args: ['move', v(i.remote), v(i.to)], slow: 'card move', relist: { via: 'files', path: v(i.to) } })) },
  { group: 'fm', verb: 'imgls', usage: 'IMAGE [INNER]', help: 'look inside a .st or .st.rw image on the card: entries, geometry, free space', pos: ['image', 'inner'], need: ['image'],
    plan: (i => ({ script: 'files.py', args: ['imgls', v(i.image), ...(i.inner ? [i.inner] : [])] })) },
  { group: 'fm', verb: 'imgget', usage: 'IMAGE INNER DSTFOLDER', help: 'copy a file or folder out of an image to the card', pos: ['image', 'inner', 'to'], need: ['image', 'inner', 'to'],
    plan: (i => ({ script: 'files.py', args: ['imgget', v(i.image), v(i.inner), v(i.to)], slow: 'image copy', relist: { via: 'files', path: v(i.to) } })) },
  { group: 'fm', verb: 'imgput', usage: 'SRC IMAGE [INNER]', help: 'copy a card file into a .st.rw image', pos: ['remote', 'image', 'inner'], need: ['remote', 'image'],
    plan: (i => ({ script: 'files.py', args: ['imgput', v(i.remote), v(i.image), ...(i.inner ? [i.inner] : [])], slow: 'image copy' })) },
  { group: 'fm', verb: 'imgrm', usage: 'IMAGE INNER [--recursive] --yes', help: 'delete inside a .st.rw image', pos: ['image', 'inner'], need: ['image', 'inner'],
    confirm: 'deletes inside that image with no backup',
    plan: (i => ({ script: 'files.py', args: ['imgrm', v(i.image), v(i.inner), ...flag(i.recursive, '--recursive'), '--yes'] })) },
  { group: 'fm', verb: 'imgren', usage: 'IMAGE INNER NEWNAME', help: 'rename inside a .st.rw image', pos: ['image', 'inner', 'name'], need: ['image', 'inner', 'name'],
    plan: (i => ({ script: 'files.py', args: ['imgren', v(i.image), v(i.inner), v(i.name)] })) },
  { group: 'fm', verb: 'mkst', usage: 'FOLDER NAME [360KB|720KB|1.44MB|2.88MB] [--label L] [--rw]', help: 'a blank image on the card (--rw: a .st.rw the Drives Emulator can write to)',
    pos: ['folder', 'name', 'kind'], need: ['folder', 'name'],
    plan: (i => ({ script: 'files.py', args: ['mkst', v(i.folder), v(i.name), v(i.kind, '720KB'), ...(i.label ? ['--label', i.label] : []), ...flag(i.rw, '--rw')], relist: { via: 'files', path: v(i.folder) } })) },
  { group: 'fm', verb: 'convert', usage: 'PATH', help: '.msa to .st, or .st / .st.rw to .msa, next to the source', pos: ['remote'], need: ['remote'],
    plan: (i => ({ script: 'files.py', args: ['convert', v(i.remote)], slow: 'image convert', relist: { via: 'files', path: parent(v(i.remote)) } })) },
  { group: 'fm', verb: 'stx', usage: 'PATH', help: 'a Pasti .stx: the preflight verdict, then .st when it can be converted', pos: ['remote'], need: ['remote'],
    plan: (i => ({ script: 'files.py', args: ['stx', v(i.remote)], slow: 'stx convert', relist: { via: 'files', path: parent(v(i.remote)) } })) },
  { group: 'fm', verb: 'unzip', usage: 'PATH DESTFOLDER', help: 'unpack a .zip on the card', pos: ['remote', 'to'], need: ['remote', 'to'],
    plan: (i => ({ script: 'files.py', args: ['unzip', v(i.remote), v(i.to)], slow: 'card unzip', relist: { via: 'files', path: v(i.to) } })) },
  { group: 'fm', verb: 'fetch', usage: 'URL FOLDER', help: 'the cartridge downloads an http:// URL into a folder of the card (the reply leaves out its query and credentials)', pos: ['url', 'folder'], need: ['url', 'folder'],
    plan: (i => ({ script: 'files.py', args: ['fetch', v(i.url), v(i.folder)], slow: 'card fetch', relist: { via: 'files', path: v(i.folder) } })) },
  { group: 'fm', verb: 'db', usage: 'WORDS...', help: 'search the Atari ST public floppy database by name (this host asks it); hits hold every word, searched only in the database file of the first word\'s first letter', rest: 'words', need: ['words'],
    plan: (i => ({ script: 'files.py', args: ['db', ...v(i.words).split(/\s+/).filter(Boolean)], local: true })) },
  { group: 'fm', verb: 'dbget', usage: 'DBPATH FOLDER', help: 'the cartridge downloads one database image (DBPATH from a db hit)', pos: ['dbpath', 'folder'], need: ['dbpath', 'folder'],
    plan: (i => ({ script: 'files.py', args: ['dbget', v(i.dbpath), v(i.folder)], slow: 'card fetch', relist: { via: 'files', path: v(i.folder) } })) },

  // ---- the Atari through DevOps
  { group: 'st', verb: 'status', usage: '', help: 'DevOps: uptime, card space, the runner (active, busy, last program and exit code)', plan: (() => ({ script: 'sidecart.py', args: ['status'], timeoutMs: 40000 })) },
  { group: 'st', verb: 'run', usage: 'PATH [COMMAND LINE] [--yes]', help: 'run a program from the card on the ST and wait for its exit code (under whatever TOS is up: only `st image` and `st write` start EmuTOS first); STWRITE needs --yes, as `st write` does', pos: ['path'], rest: 'cmdline', raw: true, need: ['path'],
    confirm: (i => /^STWRITE\.(TOS|TTP|PRG)$/i.test(programName(i.path)) ? 'starts STWRITE, which writes over the floppy in the Atari\'s drive A:' : undefined),
    plan: (i => /^[\s\u0085]*-/.test(v(i.path)) ? `st run: a program path cannot start with '-' (it would be read as an option)`
      : ({ script: 'sidecart.py', args: ['exec', ...(i.confirm === true ? ['--yes'] : []), v(i.path), '--timeout', '240', ...(i.cmdline ? [i.cmdline] : [])], slow: 'atari run' })) },
  { group: 'st', verb: 'log', usage: '[SECONDS]', help: 'follow the ST\'s debug output (default 30 s)', pos: ['seconds'],
    plan: (i => ({ script: 'sidecart.py', args: ['log', String(Math.max(2, Math.min(600, Math.round(i.seconds ?? 30))))], slow: 'atari log' })) },
  { group: 'st', verb: 'cd', usage: 'PATH', help: 'the folder the runner starts programs in', pos: ['path'], need: ['path'], plan: (i => ({ script: 'sidecart.py', args: ['cd', v(i.path)] })) },
  { group: 'st', verb: 'res', usage: 'low|med', help: 'switch the ST\'s screen resolution', pos: ['rez'], need: ['rez'], plan: (i => ({ script: 'sidecart.py', args: ['res', v(i.rez)] })) },
  { group: 'st', verb: 'meminfo', usage: '', help: 'the ST\'s memory as the runner reports it', plan: (() => ({ script: 'sidecart.py', args: ['meminfo'] })) },
  { group: 'st', verb: 'adv', usage: '', help: 'state of the runner\'s advanced (VBL hook) mode', plan: (() => ({ script: 'sidecart.py', args: ['adv'] })) },
  { group: 'st', verb: 'adv-meminfo', usage: '', help: 'the ST\'s memory through the VBL hook', plan: (() => ({ script: 'sidecart.py', args: ['adv-meminfo'] })) },
  { group: 'st', verb: 'reset', usage: '--yes', help: 'cold reset the Atari', confirm: 'cold-resets the Atari: whatever runs on it is lost',
    plan: (() => ({ script: 'sidecart.py', args: ['reset', '--yes'], timeoutMs: 30000 })) },
  { group: 'st', verb: 'jump', usage: 'ADDRESS --yes', help: 'make the ST continue at an address (VBL hook)', pos: ['address'], need: ['address'],
    confirm: 'makes the ST continue at that address; it crashes when no code is there', plan: (i => ({ script: 'sidecart.py', args: ['jump', v(i.address), '--yes'] })) },
  { group: 'st', verb: 'ramload', usage: 'LOCALFILE ADDRESS [--size N] --yes', help: 'copy a host file into the ST\'s RAM (VBL hook, 4 MB at most)', pos: ['local', 'address'], need: ['local', 'address'],
    confirm: 'overwrites the ST\'s RAM at that address',
    plan: (i => ({ script: 'sidecart.py', args: ['ramload', v(i.local), v(i.address), ...(i.size === undefined ? [] : ['--size', String(Math.round(i.size))]), '--yes'] })) },
  { group: 'st', verb: 'image', usage: '[NAME]', help: 'read the floppy in drive A: into floppies/NAME.ST under the data folder (and /FLOPPIES/NAME.ST on the card)', pos: ['name'] },
  { group: 'st', verb: 'write', usage: 'IMAGE [--format] [--noverify] --yes', help: 'write a .ST (a host file or a card path; an .MSA only from this host) to the floppy in drive A:, each track read back; --format formats first (9 or 10 sectors)',
    pos: ['image'], need: ['image'], confirm: 'replaces everything on the floppy in the Atari\'s drive A:' },

  // ---- STPROBE
  { group: 'probe', verb: 'run', usage: '[--level 1|2] [--midi SECONDS] [--screenshot] [--rom --yes]',
    confirm: (i => i.rom ? 'with --rom restarts the ST when STPROBE is done: whatever runs on it is lost' : undefined),
    help: 'run STPROBE.TOS through the DevOps runner (EmuTOS is started first when ROM TOS is up, as for st image), store the report on this host and show it; level 2 (the default) adds guarded hardware reads, the CPU type and drive A:\'s boot sector; --rom probes the ROM TOS that is running: no EmuTOS, STPROBE writes no file to the card (STPROBE.TOS itself is still uploaded when the card\'s copy differs), no screenshot, and STPROBE restarts the ST when it is done',
    plan: (i => ({ script: 'stprobe.py', args: ['run', '--level', String(i.level ?? 2), '--midi', String(Math.round(i.seconds ?? 2)), ...flag(i.screenshot, '--screenshot'), ...flag(i.rom, '--rom')], slow: 'probe run' })) },
  { group: 'probe', verb: 'list', usage: '', help: 'the stored reports, oldest first: source, ROM and OS versions, top of RAM', plan: (() => ({ script: 'stprobe.py', args: ['list'], local: true })) },
  { group: 'probe', verb: 'show', usage: '[REPORT]', help: 'one report decoded section by section (REPORT: latest, -2, a source such as hatari-tos100, a stored name, or a file)', pos: ['report'],
    plan: (i => ({ script: 'stprobe.py', args: ['show', ...(i.report ? [i.report] : [])], local: true })) },
  { group: 'probe', verb: 'diff', usage: '[A] [B] [--all]', help: 'what changed from A (default -2) to B (default latest); timers, clocks and rates within 5% are skipped unless --all', pos: ['report', 'other'],
    plan: (i => ({ script: 'stprobe.py', args: ['diff', ...(i.report || i.other ? [v(i.report, '-2')] : []), ...(i.other ? [i.other] : []), ...flag(i.all, '--all')], local: true })) },
  { group: 'probe', verb: 'import', usage: 'FILE [--source NAME]', help: 'store a report file from this host (one a studio-mode run wrote, copied off, or one from Hatari)', pos: ['local'], need: ['local'],
    plan: (i => ({ script: 'stprobe.py', args: ['import', v(i.local), '--source', v(i.source, 'import')], local: true })) },
  { group: 'probe', verb: 'pull', usage: '[REMOTE] [--source NAME]', help: 'fetch a report from the card (default /STPROBE.TXT, where a run from the STUDIO menu writes it) and store it', pos: ['remote'],
    plan: (i => ({ script: 'stprobe.py', args: ['pull', ...(i.remote ? [i.remote] : []), '--source', v(i.source, 'studio')] })) },

  // ---- ST computer use
  { group: 'rc', verb: 'status', usage: '', help: 'ask REMOTE.ACC for its version, mouse position and screen resolution',
    plan: () => remotePlan('status') },
  { group: 'rc', verb: 'shot', usage: '[--out PNG]', help: 'return a native-resolution PNG path. Picture pixels are click coordinates',
    plan: i => remotePlan('shot', ...(i.out ? ['--out', i.out] : [])) },
  { group: 'rc', verb: 'key', usage: 'SCANCODE down|up', help: 'press or release a key (one or two hex digits)', pos: ['scancode', 'edge'], need: ['scancode', 'edge'],
    plan: i => {
      const sc = remoteScancode(i.scancode)
      if (!sc) return '/atari rc key: scancode must be one or two hex digits'
      if (i.edge !== 'down' && i.edge !== 'up') return '/atari rc key: edge must be down or up'
      return remotePlan('key', sc, i.edge === 'down' ? 'd' : 'u')
    } },
  { group: 'rc', verb: 'tap', usage: 'SCANCODE [MODS]', help: 'press and release a key, with optional s (Shift), c (Control), a (Alternate)', pos: ['scancode', 'mods'], need: ['scancode'],
    plan: i => {
      const sc = remoteScancode(i.scancode)
      if (!sc) return '/atari rc tap: scancode must be one or two hex digits'
      const mods = i.mods === undefined ? '' : i.mods
      if (typeof mods !== 'string' || !/^[sca]*$/.test(mods)) return '/atari rc tap: mods can use only the letters s, c and a'
      return remotePlan('tap', sc, ...(mods ? [mods] : []))
    } },
  { group: 'rc', verb: 'type', usage: 'TEXT', help: 'type literal text after running rc status once (quote it to keep spaces)', rest: 'text', raw: true, need: ['text'],
    plan: i => typeof i.text === 'string' ? remotePlan('type', i.text) : '/atari rc type needs text' },
  { group: 'rc', verb: 'move', usage: 'X Y', help: 'move the pointer to screen coordinates', pos: ['x', 'y'], need: ['x', 'y'],
    plan: i => remoteMouse('move', [i.x, i.y]) },
  { group: 'rc', verb: 'click', usage: 'X Y [--button left|right]', help: 'click at screen coordinates (left by default)', pos: ['x', 'y'], need: ['x', 'y'],
    plan: i => {
      const button = i.button === undefined ? 'left' : i.button
      if (button !== 'left' && button !== 'right') return '/atari rc click: button must be left or right'
      return remoteMouse('click', [i.x, i.y], '--button', button)
    } },
  { group: 'rc', verb: 'dclick', usage: 'X Y', help: 'double-click at screen coordinates', pos: ['x', 'y'], need: ['x', 'y'],
    plan: i => remoteMouse('dclick', [i.x, i.y]) },
  { group: 'rc', verb: 'drag', usage: 'X Y X2 Y2', help: 'drag from X Y to X2 Y2', pos: ['x', 'y', 'x2', 'y2'], need: ['x', 'y', 'x2', 'y2'],
    plan: i => remoteMouse('drag', [i.x, i.y, i.x2, i.y2]) },
  { group: 'rc', verb: 'batch', usage: 'CMD...', help: 'send raw protocol commands in a single batch (quote each command that contains spaces)', rest: 'commands', raw: true, need: ['commands'],
    plan: i => {
      const commands = i.commands
      if (!Array.isArray(commands) || commands.some(cmd => typeof cmd !== 'string' || !cmd.trim() || /[\r\n\u2028\u2029]/.test(cmd))) {
        return '/atari rc batch: each command must be one non-empty line'
      }
      return remotePlan('send', ...commands)
    } },

  // ---- the emulated ST (Hatari on this host)
  { group: 'emu', verb: 'status', usage: '', help: 'whether an emulator runs, and what: TOS, monitor, disks, the accessory, pictures a second',
    plan: () => emuPlan('status') },
  { group: 'emu', verb: 'start', usage: '[IMAGE|usb] [--b IMAGE] [--tos 1.00|1.04|ROM] [--mono] [--mem 1|2|4] [--floppy] [--copy] [--fps N] [--cart devops [--cart-latency MS] [--cart-mute N]] [--vs1680 [--sync Clock|MTC]]',
    help: 'boot Hatari headless and show it live in the Emulator view; IMAGE (.st or .msa; a bare name is looked for in floppies/ under the data folder) goes in A:, ' +
      'write-protected unless --copy mounts working copies (emu/run/a-copy.st and b-copy.st under the data folder; they are kept after a stop, a working copy given as IMAGE is used as it is, and one a new --copy would replace is kept as a-copy-<UTC time>.st); ' +
      'it boots from C: with REMOTE.ACC (mouse verbs work, A:\\AUTO does not run; C: and D: are emu/run/hd/C and hd/D and keep what the ST saves), --floppy boots from A: like a real ST (AUTO runs, no mouse); TOS 1.00, colour, 1 MB, 10 pictures a second unless told. ' +
      'IMAGE usb (any letter case; a file named usb is ./usb) first reads the disk in the USB drive into floppies/usb-<time>.st as `usb image` does, then starts with that file in A: as a working copy (--copy forced); a read with unread sectors starts nothing. ' +
      '--cart devops adds an emulated SidecarTridge running DevOps (its image: cart/devops.rom under the data folder, made by scripts/cartemu.py rom --from FILE; its card: emu/card under the data folder, D: on the ST): it boots from A: (a blank disk when no IMAGE), 1 MB only, ' +
      'and answers HTTP on 127.0.0.1 for /atari target emu; --cart-latency MS (0 to 10000) delays each answer, --cart-mute N leaves the Nth command (from 1) unanswered. ' +
      '--vs1680 wires the ST\'s MIDI ports to a VS-1680 model with no window (the virtual recorder of VS Studio\'s source folder; Clock sync unless --sync MTC): it writes emu/run/vs1680/state.json under the data folder and the VS view follows it',
    pos: ['image'] },
  { group: 'emu', verb: 'stop', usage: '', help: 'end the emulator: Hatari and the worker that holds it' },
  { group: 'emu', verb: 'shot', usage: '[--out PNG]', help: 'a PNG of the screen at its own resolution (320 x 200, 640 x 200 or 640 x 400): its pixels are click coordinates',
    plan: i => emuPlan('shot', ...(i.out ? ['--out', i.out] : [])) },
  { group: 'emu', verb: 'key', usage: 'SCANCODE down|up', help: 'press or release a key (one or two hex digits)', pos: ['scancode', 'edge'], need: ['scancode', 'edge'],
    plan: i => {
      const sc = remoteScancode(i.scancode)
      if (!sc) return '/atari emu key: scancode must be one or two hex digits'
      if (i.edge !== 'down' && i.edge !== 'up') return '/atari emu key: edge must be down or up'
      return emuPlan('key', sc, i.edge === 'down' ? 'd' : 'u')
    } },
  { group: 'emu', verb: 'tap', usage: 'SCANCODE [MODS]', help: 'press and release a key, with optional s (Shift), c (Control), a (Alternate)', pos: ['scancode', 'mods'], need: ['scancode'],
    plan: i => {
      const sc = remoteScancode(i.scancode)
      if (!sc) return '/atari emu tap: scancode must be one or two hex digits'
      const mods = i.mods === undefined ? '' : i.mods
      if (typeof mods !== 'string' || !/^[sca]*$/.test(mods)) return '/atari emu tap: mods can use only the letters s, c and a'
      return emuPlan('tap', sc, ...(mods ? ['--mods', mods] : []))
    } },
  { group: 'emu', verb: 'type', usage: 'TEXT', help: 'type literal text, 40 ms a key (quote it to keep spaces; a character with no key on the ST refuses the whole text)', rest: 'text', raw: true, need: ['text'],
    plan: i => typeof i.text === 'string' ? { ...emuPlan('type', i.text), timeoutMs: 180000 } : '/atari emu type needs text' },
  { group: 'emu', verb: 'move', usage: 'X Y', help: 'move the pointer to screen coordinates (REMOTE.ACC: boot from C:)', pos: ['x', 'y'], need: ['x', 'y'],
    plan: i => mousePlan('emu', emuPlan, 'move', [i.x, i.y]) },
  { group: 'emu', verb: 'click', usage: 'X Y [--button left|right]', help: 'click at screen coordinates (left by default)', pos: ['x', 'y'], need: ['x', 'y'],
    plan: i => {
      const button = i.button === undefined ? 'left' : i.button
      if (button !== 'left' && button !== 'right') return '/atari emu click: button must be left or right'
      return mousePlan('emu', emuPlan, 'click', [i.x, i.y], '--button', button)
    } },
  { group: 'emu', verb: 'dclick', usage: 'X Y', help: 'double-click at screen coordinates', pos: ['x', 'y'], need: ['x', 'y'],
    plan: i => mousePlan('emu', emuPlan, 'dclick', [i.x, i.y]) },
  { group: 'emu', verb: 'drag', usage: 'X Y X2 Y2', help: 'drag from X Y to X2 Y2', pos: ['x', 'y', 'x2', 'y2'], need: ['x', 'y', 'x2', 'y2'],
    plan: i => mousePlan('emu', emuPlan, 'drag', [i.x, i.y, i.x2, i.y2]) },
  { group: 'emu', verb: 'insert', usage: 'IMAGE|usb [--drive a|b] [--copy]', help: 'put an image in a drive of the running emulator (A: by default; write-protected unless --copy, which mounts a working copy, emu/run/a-copy.st or b-copy.st under the data folder: the drive\'s working copy given as IMAGE is used as it is, an earlier one is kept as a-copy-<UTC time>.st and the reply names it); ' +
      'usb (any letter case; a file named usb is ./usb) reads the disk in the USB drive into floppies/usb-<time>.st as `usb image` does and, once every sector is read, inserts that file with --copy and shows the Emulator view; a read with unread sectors inserts nothing and the log names the file',
    pos: ['image'], need: ['image'] },
  { group: 'emu', verb: 'eject', usage: '[--drive a|b] [--to-usb --yes]', help: 'take the disk out of a drive (A: by default); --to-usb then writes the drive\'s working copy to the disk in the USB drive, every track read back (the disk and everything on it is replaced, so it needs --yes; a write-protected or empty drive is refused and nothing is ejected)',
    confirm: i => (i.tousb === true ? 'replaces everything on the disk in the USB drive' : undefined) },
  { group: 'emu', verb: 'reset', usage: '[--cold]', help: 'reset the emulated ST (warm; --cold clears its memory as a power cycle does)', plan: i => emuPlan('reset', ...flag(i.cold, '--cold')) },
  { group: 'emu', verb: 'display', usage: 'auto|pixels|cells', help: 'how the Emulator view draws the screen: pixels (kitty, Ghostty), cells (any terminal), or auto (the terminal decides; the default)',
    pos: ['display'], need: ['display'] },
  { group: 'emu', verb: 'cells', usage: 'quad|braille|half', help: 'the cell picture\'s glyphs: quad (2 x 2 solid blocks a cell, the default), braille (2 x 4 dots: finest, but dotted in most terminal fonts) or half (top and bottom: coarsest)',
    pos: ['style'], need: ['style'] },

  // ---- USB floppy drive
  { group: 'usb', verb: 'probe', usage: '', help: 'the drive\'s identity and what it says about the disk in it' },
  { group: 'usb', verb: 'image', usage: '[OUT.img]', help: 'read the disk track by track with retries into a raw image', pos: ['out'] },
  { group: 'usb', verb: 'watch', usage: '[SECONDS]', help: 'log every change of the media report (density sensor test; default 120 s)', pos: ['seconds'] },
  { group: 'usb', verb: 'verify', usage: 'IMAGE', help: 'read the disk and compare it with an image, track by track (read-only)', pos: ['image'], need: ['image'] },
  { group: 'usb', verb: 'write', usage: 'IMAGE [--noverify] --yes', help: 'write an image to the disk in the drive and read each track back (cannot format; the image must be exactly as big as the disk)',
    pos: ['image'], need: ['image'], confirm: 'replaces everything on the disk in the USB drive' },

  // ---- image files on this host
  { group: 'img', verb: 'shelf', usage: '[FOLDER]', help: 'the images in a folder, newest first (default: floppies/ under the data folder)', pos: ['folder'] },
  { group: 'img', verb: 'info', usage: 'IMAGE', help: 'geometry, filesystem, free space, label, sha256; says whether the 1040ST\'s drive can take it', pos: ['image'], need: ['image'],
    plan: (i => ({ script: 'stdisk.py', args: ['info', v(i.image)] })) },
  { group: 'img', verb: 'ls', usage: 'IMAGE', help: 'every file on the image', pos: ['image'], need: ['image'], plan: (i => ({ script: 'stdisk.py', args: ['ls', v(i.image)] })) },
  { group: 'img', verb: 'new', usage: 'OUT.ST [--kind 720|360|800|400|820|410] [--label NAME]', help: 'a blank Atari disk image (never overwrites)', pos: ['out'], need: ['out'],
    plan: (i => ({ script: 'stdisk.py', args: ['new', v(i.out), '--kind', v(i.kind, '720'), ...(i.label ? ['--label', i.label] : [])] })) },
  { group: 'img', verb: 'add', usage: 'IMAGE FILE... [--to /DIR] [--yes]', help: 'copy host files onto an image (8.3 names); a name already there is replaced only with --yes, and the old image is kept as a .bak beside it', pos: ['image'], rest: 'files', need: ['image', 'files'],
    plan: (i => ({ script: 'stdisk.py', args: ['add', v(i.image), ...(i.files ?? []), ...(i.to ? ['--to', i.to] : []), ...(i.confirm === true ? ['--yes'] : [])] })) },
  { group: 'img', verb: 'extract', usage: 'IMAGE OUTDIR', help: 'copy every file off an image into a new or empty folder', pos: ['image', 'out'], need: ['image', 'out'],
    plan: (i => ({ script: 'stdisk.py', args: ['extract', v(i.image), '--out', v(i.out)] })) },
  { group: 'img', verb: 'rm', usage: 'IMAGE /PATH --yes', help: 'delete one file on an image', pos: ['image', 'inner'], need: ['image', 'inner'],
    confirm: 'deletes that file inside the image with no backup', plan: (i => ({ script: 'stdisk.py', args: ['rm', v(i.image), v(i.inner), '--yes'] })) },
  { group: 'img', verb: 'mkdir', usage: 'IMAGE /DIR', help: 'make a folder on an image', pos: ['image', 'inner'], need: ['image', 'inner'], plan: (i => ({ script: 'stdisk.py', args: ['mkdir', v(i.image), v(i.inner)] })) },
  { group: 'img', verb: 'msa2st', usage: 'IN.MSA OUT.ST', help: 'decode an MSA archive to a raw image', pos: ['image', 'out'], need: ['image', 'out'], plan: (i => ({ script: 'stdisk.py', args: ['msa2st', v(i.image), v(i.out)] })) },
  { group: 'img', verb: 'st2msa', usage: 'IN.ST OUT.MSA', help: 'pack a raw image as MSA (decoded back and compared before it is kept)', pos: ['image', 'out'], need: ['image', 'out'], plan: (i => ({ script: 'stdisk.py', args: ['st2msa', v(i.image), v(i.out)] })) },
  { group: 'img', verb: 'compare', usage: 'A B', help: 'byte compare two images; names the first differing track', pos: ['image', 'other'], need: ['image', 'other'], plan: (i => ({ script: 'stdisk.py', args: ['compare', v(i.image), v(i.other)] })) },

  // ---- STUDIO menu and boot disk
  { group: 'menu', verb: 'show', usage: '[--card]', help: 'the menu list; --card also fetches the card\'s copy and compares' },
  { group: 'menu', verb: 'add', usage: 'Label=D:\\DIR\\PROG.PRG', help: 'append an entry (9 at most; label up to 39 characters, path up to 63, any drive but C:)', rest: 'entry', raw: true, need: ['entry'] },
  { group: 'menu', verb: 'set', usage: 'N Label=D:\\DIR\\PROG.PRG', help: 'replace entry N', pos: ['index'], rest: 'entry', raw: true, need: ['index', 'entry'] },
  { group: 'menu', verb: 'rm', usage: 'N', help: 'remove entry N', pos: ['index'], need: ['index'] },
  { group: 'menu', verb: 'wait', usage: 'SECONDS', help: 'the countdown before entry 1 starts by itself (0 = none)', pos: ['seconds'], need: ['seconds'] },
  { group: 'menu', verb: 'push', usage: '', help: 'upload the list to /STUDIO.INF and read it back (the ST reads it at the next boot or menu return)' },
  { group: 'menu', verb: 'pull', usage: '', help: 'replace the list on this host with the card\'s copy (the old one is kept as .bak)' },
  { group: 'studio', verb: 'build', usage: '', help: 'rebuild STUDIO.ST (mkstudio.sh) and push STUDIO.ST, STUDIO.PRG and STUDIO.INF: each is uploaded beside the live file and read back, and only then are all three put in place', plan: (() => ({ script: 'studio.py', args: ['build'], slow: 'studio build' })) },
  { group: 'studio', verb: 'start', usage: '', help: 'studio mode: Booster launches the Drives Emulator (then power-cycle the ST)' },

  // ---- the library
  { group: 'lib', verb: 'status', usage: '', help: 'the library on this host by category: titles, how many suit the rig, how many need mono' },
  { group: 'lib', verb: 'titles', usage: '[FILTER]', help: 'titles with licence, rig fit, screen and program: a category (SEQ, TRACKER, CHIP, ...), any | d20 | juno | other, mono, shareware, part of a title, vs (follows a VS-1680) | spp (clock and song position) | clock (clock only), or all', pos: ['filter'] },
  { group: 'lib', verb: 'programs', usage: '[CAT/]DIR', help: 'the programs of one title as D: paths, ready for a menu entry', pos: ['title'], need: ['title'],
    plan: (i => ({ script: 'library.py', args: ['programs', v(i.title)], local: true })) },
  { group: 'lib', verb: 'verify', usage: '[--fix] [--cat C] [--title DIR]', help: 'compare the library with the card; --fix uploads what is missing or differs',
    plan: (i => ({ script: 'library.py', args: ['verify', ...flag(i.fix, '--fix'), ...(i.category ? ['--cat', i.category] : []), ...(i.title ? ['--title', i.title] : [])], slow: i.fix ? 'library verify + fix' : 'library verify', listings: false })) },
]

// ---- the bench cameras and VS Studio (kept apart from the table above so each reads in one piece)
SPECS.push(
  { group: 'cam', verb: 'status', usage: '', help: 'each camera: there or not, live from which program (the mod\'s own capture, the screen watcher, the terminal viewer), held by which' },
  { group: 'cam', verb: 'start', usage: '[both|atari|roland] [--zoom]', help: 'show the cameras live in the Cameras view (pixels in kitty and Ghostty, cells elsewhere: /atari emu display sets it); a camera another program holds is read from that program\'s frame file when it writes one, else reported busy and tried again', pos: ['cam'] },
  { group: 'cam', verb: 'stop', usage: '', help: 'end the live feed and free the cameras for the watcher and the viewer' },
  { group: 'cam', verb: 'show', usage: 'both|atari|roland', help: 'which camera the Cameras view shows', pos: ['cam'], need: ['cam'] },
  { group: 'cam', verb: 'zoom', usage: '[on|off]', help: 'cut each picture to its camera\'s subject (the monitor\'s screen, the recorder\'s display: ATARI_CAMERA_ZOOM, ROLAND_CAMERA_ZOOM); nothing switches it', pos: ['value'] },
  { group: 'cam', verb: 'shot', usage: '[both|atari|roland] [--zoom] [--out FILE.jpg]', help: 'a JPEG of what a camera sees now, for Read: the frame a running feed has, else one capture (cams/shots under the data folder, the newest 60 kept)', pos: ['cam'] },
  { group: 'cam', verb: 'events', usage: '[N]', help: 'the screen watcher\'s last N kept events (default 12) with their before and after JPEGs; the watcher itself is started per session by its own camera.sh', pos: ['limit'] },
  { group: 'vs', verb: 'status', usage: '', help: 'the build: which ref and commit of VS Studio\'s repository (ATARI_VSTUDIO_GIT, default ~/Projects/vs-studio) it came from and whether that ref moved on, program, disk image and control disk with sha256, the staged copy, the builder\'s tools, whether the VS-1680 emulator runs (ATARI_VSTUDIO instead names a folder built in place)' },
  { group: 'vs', verb: 'build', usage: '[--ref REF]', help: 'export a ref of VS Studio\'s repository (default main, or ATARI_VSTUDIO_REF) to vstudio/src under the data folder and run its build_studio.py there, so no checkout anyone works in is written; a ref with sidecart/ (feature/sidecart-control) also gets VSCTRL.ST, its SidecarTridge control build with GEMCTL.ACC on it. Runs none of its Hatari suites', pos: ['ref'] },
  { group: 'vs', verb: 'stage', usage: '', help: 'copy VSTUDIO.ST to floppies/ under the data folder and unpack its files to vstudio/release/ there, so emu start VSTUDIO.ST, usb write and card verbs find this build' },
  { group: 'vs', verb: 'install', usage: '[--menu]', help: 'stage, then upload to the card with every file read back: /FLOPPIES/VSTUDIO.ST (for the Drives Emulator) and the loose files in /VSTUDIO (a manage app running); --menu also adds "VS Studio" to the STUDIO menu when it has no such entry, and pushes the list' },
  { group: 'vs', verb: 'emulator', usage: 'start|stop|status [--sync Clock|MTC] [--control]', help: 'the VS-1680 emulator: Hatari with VS Studio wired by MIDI to a virtual VS-1680, two windows on this host\'s desktop (a user unit; Clock sync unless told); --control boots VSCTRL.ST with an emulated SidecarTridge and its relay, so gem and vs ctl drive it as they drive the real ST; status gives the virtual recorder\'s transport, its 16 tracks and its last MIDI packets, and the VS view follows them live', pos: ['value'] },
  { group: 'vs', verb: 'boot', usage: '[--tos 1.00|1.04|ROM] [--sync Clock|MTC]', help: 'stage, boot the mod\'s emulated ST (the Emulator view) with VSTUDIO.ST in A: and its MIDI wired to a VS-1680 model with no window (Clock sync unless --sync MTC), then open VSTUDIO.PRG and wait for its first MIDI; the VS view follows the model live' },
  { group: 'vs', verb: 'open', usage: '', help: 'in the running emulated ST (started by vs boot or emu start --vs1680): double-click VSTUDIO.PRG and wait for its first MIDI at the VS-1680 model; nothing is clicked when VS Studio already talks to it' },
  { group: 'vs', verb: 'transport', usage: 'zero|rew|fwd|play|stop|record|out', help: 'press that button of VS Studio\'s transport row in the emulated ST (record also answers its question with Yes) and wait until the VS-1680 model is in the mode it sets: zero Stopped at 0 s, rew Rewind, fwd Forward, play Playing, stop Stopped, record Recording, out Playing', pos: ['value'] },
  { group: 'vs', verb: 'guide', usage: '', help: 'what the VS-1680 must be set to, how VS Studio is started and controlled on the real ST, the SidecarTridge control firmware, and where its manual is' },
  { group: 'vs', verb: 'link', usage: '', help: 'the SidecarTridge link to the real ST: VS Studio\'s clients (ATARI_VSCONTROL, default ~/Projects/vs-studio-control), the relays live now, the cartridge\'s USB port (cafe:4001 control, cafe:4002 setup), the Wi-Fi settings (never the key), and how the operator starts a relay',
    plan: () => linkPlan(['status']) },
  { group: 'vs', verb: 'ctl', usage: 'info|page NAME|desk NAME|transport NAME|click X Y|drag X Y X2 Y2|hold X Y|move X Y|release X Y|key K|joy IN...|confirm yes|no PROMPT|screen [--out PNG] [--link DIR]',
    help: 'drive the running VS Studio through the link (real ST or vs emulator start --control): pages tracks, arrange, editor, session, takes, audio, joystick; desks tracks-1-8, tracks-9-16, inputs, eq-aux, effects, routing; transport zero, rewind, forward, play, stop, record, punch-out; key is one character or enter, escape, backspace, space, delete, f1-f10, shift-f1..f6; screen returns a 640 x 200 PNG path whose pixels are click coordinates. An answer acknowledges the input; read info or screen for its effect',
    pos: ['value'], rest: 'commands', need: ['value'], plan: i => studioPlan(i) },
)

// ---- the GEM desktop through the SidecarTridge link (stlink.py gem: VS Studio's gem_control.py with this mod's RC1 codec)
const gemPlan = (i: Input, ...args: string[]): Plan => linkPlan(['gem', ...(i.link ? ['--link', i.link] : []), ...args], args[0] === 'screen' || args[0] === 'type' || args[0] === 'launch-studio' || args[0] === 'batch')
const gemMouse = (i: Input, verb: string, coords: (number | undefined)[]): Plan | string => mousePlan('gem', (...a: string[]) => gemPlan(i, ...a), verb, coords)
SPECS.push(
  { group: 'gem', verb: 'status', usage: '[--link DIR]', help: 'ask GEMCTL.ACC for its protocol, the pointer and the screen resolution', plan: i => gemPlan(i, 'status') },
  { group: 'gem', verb: 'shot', usage: '[--out PNG] [--link DIR]', help: 'the desktop as a native-resolution PNG path (stlink/shots under the data folder); its pixels are click coordinates. After a move onto the menu bar (until a click closes the menu) it is allowed only when GEMCTL.ACC reports shot=live (built since 2026-12-08); an older one would wait in the AES lock until the menu closes on the ST itself', plan: i => gemPlan(i, 'screen', ...(i.out ? [i.out] : [])) },
  { group: 'gem', verb: 'crash', usage: '', help: 'the TOS 1.00 crash record (the 108 saved bytes, not cleared): exception, PC, SR and, for bus and address errors, the access address; read it at GEM before a launch and again after a failure', plan: i => gemPlan(i, 'crash') },
  { group: 'gem', verb: 'move', usage: 'X Y', help: 'move the pointer (onto the menu bar it drops that menu: click an item or the desktop next)', pos: ['x', 'y'], need: ['x', 'y'], plan: i => gemMouse(i, 'move', [i.x, i.y]) },
  { group: 'gem', verb: 'click', usage: 'X Y', help: 'left click', pos: ['x', 'y'], need: ['x', 'y'], plan: i => gemMouse(i, 'click', [i.x, i.y]) },
  { group: 'gem', verb: 'dclick', usage: 'X Y', help: 'double-click (on the real TOS 1.00 desktop a double-click on drive C: was seen to leave it closed: select, then File > Open)', pos: ['x', 'y'], need: ['x', 'y'], plan: i => gemMouse(i, 'dclick', [i.x, i.y]) },
  { group: 'gem', verb: 'drag', usage: 'X Y X2 Y2', help: 'drag from X Y to X2 Y2', pos: ['x', 'y', 'x2', 'y2'], need: ['x', 'y', 'x2', 'y2'], plan: i => gemMouse(i, 'drag', [i.x, i.y, i.x2, i.y2]) },
  { group: 'gem', verb: 'tap', usage: 'SCANCODE [MODS]', help: 'press and release a key (hex scancode), with optional s, c, a', pos: ['scancode', 'mods'], need: ['scancode'],
    plan: i => {
      const sc = remoteScancode(i.scancode)
      if (!sc) return '/atari gem tap: scancode must be one or two hex digits'
      if (i.mods !== undefined && !/^[sca]*$/.test(i.mods)) return '/atari gem tap: mods can use only the letters s, c and a'
      return gemPlan(i, 'tap', sc, ...(i.mods ? [i.mods] : []))
    } },
  { group: 'gem', verb: 'type', usage: '"TEXT" [--link DIR]', help: 'type text with the ST\'s own keyboard layout (quote it; a word starting with -- is read as a flag)', rest: 'text', need: ['text'],
    plan: i => typeof i.text === 'string' && i.text ? gemPlan(i, 'type', i.text) : '/atari gem type needs text' },
  { group: 'gem', verb: 'launch', usage: 'X Y', help: 'double-click VSTUDIO.PRG\'s icon at X Y and wait for VS Studio to answer (only read-only state queries are repeated, never the double-click)', pos: ['x', 'y'], need: ['x', 'y'],
    plan: i => gemMouse(i, 'launch-studio', [i.x, i.y]) },
  { group: 'gem', verb: 'batch', usage: 'CMD... [--link DIR]', help: 'raw RC1 commands in one batch, such as "move 84 4" "down l" "wait 130" "up l" (quote each)', rest: 'commands', need: ['commands'],
    plan: i => Array.isArray(i.commands) && i.commands.every(c => typeof c === 'string' && c.trim() && !/[\r\n]/.test(c)) ? gemPlan(i, 'batch', ...i.commands) : '/atari gem batch: each command must be one non-empty line' },
)

export const actionName = (sp: Spec): string => (sp.group === 'top' ? sp.verb : `${sp.group}_${sp.verb}`).replace(/-/g, '_')
export const ACTIONS: string[] = SPECS.map(actionName)

// ---------------------------------------------------------------- help

export function helpText(group?: string): string {
  const g = aliasOf((group ?? '').toLowerCase())
  const line = (sp: Spec) => `/atari ${sp.group === 'top' ? '' : `${sp.group} `}${sp.verb}${sp.usage ? ` ${sp.usage}` : ''}   ${sp.help}`
  const top = ['/atari   open the Atari 1040ST pane', ...SPECS.filter(sp => sp.group === 'top').map(line)]
  const blocks = GROUPS.filter(x => !g || x.key === g).map(x => [x.title, ...SPECS.filter(sp => sp.group === x.key).map(sp => `  ${line(sp)}`)].join('\n'))
  const tail = 'Anything that deletes, overwrites a disk or restarts a device needs --yes (the tool: confirm: true), on the emulated cartridge as on the real one; the pane has no button for those. ' +
    'Paths with spaces go in quotes. The tool takes the same verbs as actions: cart_status, st_write, img_new, ...'
  return (g ? blocks : [top.join('\n'), ...blocks]).concat(tail).join('\n\n')
}

// ---------------------------------------------------------------- the /atari command line

const GROUP_ALIASES: Record<string, string> = {
  cart: 'cart', cartridge: 'cart', booster: 'cart', app: 'cart', apps: 'cart', card: 'card', fm: 'fm', files: 'fm', st: 'st', devops: 'st',
  runner: 'st', usb: 'usb', floppy: 'usb', img: 'img', image: 'img', disk: 'img', menu: 'menu', studio: 'studio', lib: 'lib', library: 'lib', midi: 'midi',
  probe: 'probe', stprobe: 'probe', rc: 'rc', emu: 'emu', emulator: 'emu', hatari: 'emu',
  cam: 'cam', cams: 'cam', camera: 'cam', cameras: 'cam', vs: 'vs', vstudio: 'vs', vs1680: 'vs', gem: 'gem', desktop: 'gem',
}
function aliasOf(word: string): string {
  return GROUP_ALIASES[word] ?? ''
}

const BOOL_FLAGS: Record<string, Field> = {
  yes: 'confirm', confirm: 'confirm', fix: 'fix', card: 'card', format: 'format', noverify: 'noverify', dry: 'dry', recursive: 'recursive', rw: 'rw',
  screenshot: 'screenshot', all: 'all', rom: 'rom', mono: 'mono', floppy: 'floppy', copy: 'copy', cold: 'cold', 'to-usb': 'tousb', zoom: 'zoom', menu: 'menu', vs1680: 'vs1680', control: 'control',
}
const VALUE_FLAGS: Record<string, Field> = {
  label: 'label', kind: 'kind', to: 'to', out: 'out', size: 'size', cat: 'category', category: 'category', title: 'title', hidden: 'hidden', readonly: 'readonly',
  level: 'level', midi: 'seconds', source: 'source', button: 'button', b: 'imageb', tos: 'tos', mem: 'mem', fps: 'fps', drive: 'drive',
  cart: 'cart', 'cart-latency': 'latency', 'cart-mute': 'mute', cam: 'cam', limit: 'limit', sync: 'sync', link: 'link', ref: 'ref',
}
const NUMBERS: ReadonlySet<Field> = new Set<Field>(['seconds', 'index', 'size', 'level', 'mem', 'fps', 'latency', 'mute', 'limit'])
const COORDINATES: ReadonlySet<Field> = new Set<Field>(['x', 'y', 'x2', 'y2'])
const BOOLEANS: ReadonlySet<Field> = new Set<Field>(['hidden', 'readonly'])

function tokenize(line: string): string[] {
  const out: string[] = []
  const re = /"([^"]*)"|'([^']*)'|(\S+)/g
  let m = re.exec(line)
  while (m !== null) {
    out.push(m[1] ?? m[2] ?? m[3] ?? '')
    m = re.exec(line)
  }
  return out
}

function put(input: Record<string, unknown>, field: Field, text: string) {
  if (COORDINATES.has(field)) input[field] = text.trim() ? Number(text) : NaN
  else if (NUMBERS.has(field)) input[field] = Number(text)
  else if (BOOLEANS.has(field)) input[field] = text === '1' || text.toLowerCase() === 'true' || text.toLowerCase() === 'yes'
  else input[field] = text
}

/** The words after a verb as the fields its spec names. */
function parseArgs(sp: Spec, words: string[]): Input {
  const input: Record<string, unknown> = {}
  const pos = sp.pos ?? []
  const rest: string[] = []
  let at = 0
  for (let k = 0; k < words.length; k++) {
    const w = words[k] ?? ''
    const inRest = at >= pos.length && sp.rest !== undefined
    if (w.startsWith('--') && !(inRest && sp.raw)) {
      const name = w.slice(2).toLowerCase()
      const b = BOOL_FLAGS[name]
      const val = VALUE_FLAGS[name]
      if (b) { input[b] = true; continue }
      if (val && k + 1 < words.length) { put(input, val, words[k + 1] ?? ''); k++; continue }
    }
    const field = pos[at]
    if (field !== undefined) { put(input, field, w); at++ } else if (sp.rest !== undefined) rest.push(w)
  }
  if (sp.rest !== undefined && rest.length) input[sp.rest] = sp.rest === 'files' || sp.rest === 'commands' ? rest : rest.join(' ')
  return input as Input
}

function missing(sp: Spec, i: Input): Field[] {
  return (sp.need ?? []).filter(f => {
    const x = i[f]
    return x === undefined || x === '' || (typeof x === 'number' && Number.isNaN(x)) || (Array.isArray(x) && x.length === 0)
  })
}

/** Run one action with its checks: the fields it needs, and a spoken yes for anything destructive. */
export async function act($: Dollar, sp: Spec, i: Input): Promise<string> {
  const name = `/atari ${sp.group === 'top' ? '' : `${sp.group} `}${sp.verb}`
  const lacking = missing(sp, i)
  if (lacking.length) return `${name} needs ${lacking.join(', ')}. Usage: ${name} ${sp.usage}`
  const why = typeof sp.confirm === 'function' ? sp.confirm(i) : sp.confirm
  if (why && i.confirm !== true) {
    return `${name} ${why}. Nothing was done. Repeat it with --yes (the tool: confirm: true) once the user has asked for exactly that.`
  }
  // the cartridge this group reaches (the target decides it for cart, card, st and rc): asked after the yes, so the
  // gates above are the same whichever machine is the target
  const route = await routeFor($, sp.group, actionName(sp))
  if (typeof route === 'string') return route
  if (why) await note($, `${name.slice(7)}: confirmed, running${route.emu ? ` on the emulated cartridge ${route.host}` : ''}`, 'warn')
  if (sp.plan) {
    const p = sp.plan(i)
    return typeof p === 'string' ? p : runPlan($, p, route)
  }
  return perform($, actionName(sp), i, route)
}

/** The actions that are more than one worker call. */
async function perform($: Dollar, action: string, i: Input, route: Route): Promise<string> {
  switch (action) {
    case 'status': return summary($)
    case 'stop': return stopRunning($)
    case 'view': return setView($, i)
    case 'rig': return rigText()
    case 'help': return helpText(i.group)
    case 'target': return setTarget($, v(i.to))
    case 'emu_start': return isUsb(i.image) ? emuStartUsb($, i) : emuStart($, i)
    case 'emu_insert': return emuInsert($, i)
    case 'emu_eject': return emuEject($, i)
    case 'emu_stop': return emuStop($)
    case 'emu_display': return emuDisplay($, v(i.display))
    case 'emu_cells': return emuCells($, v(i.style))
    case 'midi_ports': return midiPorts($)
    case 'cart_status': return cartStatus($, route)
    case 'cart_launch': return cartLaunch($, v(i.app), route)
    case 'cart_back': return cartBack($, route)
    case 'cart_apps': return boosterApps($, route)
    case 'st_image': return atariImage($, i.name, route)
    case 'st_write': return atariWrite($, v(i.image), i.format === true, i.noverify === true, route)
    case 'usb_probe': return usbProbe($)
    case 'usb_image': return usbImage($, i.out)
    case 'usb_watch': return usbWatch($, i.seconds ?? 120)
    case 'usb_verify': return usbVerify($, v(i.image))
    case 'usb_write': return usbWrite($, v(i.image), i.noverify === true)
    case 'img_shelf': return imageShelf($, i.folder)
    case 'menu_show': return menuRun($, i.card ? ['show', '--card'] : ['show'])
    case 'menu_add': return menuRun($, ['add', v(i.entry)])
    case 'menu_set': return menuRun($, ['set', String(i.index), v(i.entry)])
    case 'menu_rm': return menuRun($, ['rm', String(i.index)])
    case 'menu_wait': return menuRun($, ['wait', String(Math.round(i.seconds ?? 0))])
    case 'menu_push': return menuRun($, ['push'], 120000)
    case 'menu_pull': return menuRun($, ['pull'], 120000)
    case 'studio_start': return cartLaunch($, 'studio')
    case 'lib_status': return libStatus($)
    case 'lib_titles': return libStatus($, v(i.filter, 'all'))
    case 'cam_status': return camStatus($)
    case 'cam_start': return camStart($, { show: i.cam, zoom: i.zoom })
    case 'cam_stop': return camStop($)
    case 'cam_show': { const show = asShow(i.cam); return show ? camSet($, { show }) : '/atari cam show: both, atari or roland' }
    case 'cam_zoom': return camZoom($, v(i.value))
    case 'cam_shot': return camShot($, { show: i.cam, zoom: i.zoom, out: i.out })
    case 'cam_events': return camEvents($, i.limit)
    case 'vs_status': return vsStatus($)
    case 'vs_build': return vsBuild($, i.ref)
    case 'vs_stage': return (await vsStage($)).text
    case 'vs_install': return vsInstall($, i.menu === true)
    case 'vs_boot': return vsBoot($, i.tos, i.sync)
    case 'vs_emulator': return vsEmulator($, v(i.value, 'status'), i.sync, i.control === true)
    case 'vs_open': return vsOpen($)
    case 'vs_transport': return vsTransport($, v(i.value))
    case 'vs_guide': return `${VS_SETTINGS}\n${VS_START}\n${VS_LINK}\nThe manual is STUDIO.TXT on the disk and in the source folder (/atari vs status names it); the control commands are in sidecart/README.md and CONTROL-COVERAGE.md of the control branch.`
    default: return `the action ${action} has no handler (a fault in the mod's table)`
  }
}

export function findSpec(action: string): Spec | undefined {
  const want = action.replace(/-/g, '_')
  return SPECS.find(sp => actionName(sp) === want)
}

/** `/atari WORDS`: a top-level verb, or a group and one of its verbs. Returns undefined for the bare command. */
export async function command($: Dollar, line: string): Promise<string | undefined> {
  const words = tokenize(line.trim())
  const head = (words[0] ?? '').toLowerCase()
  if (!head) return undefined
  const top = SPECS.find(sp => sp.group === 'top' && sp.verb === head)
  if (top) return act($, top, parseArgs(top, words.slice(1)))
  const group = aliasOf(head)
  if (!group) return `unknown word "${head}".\n\n${helpText()}`
  const first = GROUPS.find(g => g.key === group)?.first ?? ''
  const verb = (words[1] ?? first).toLowerCase()
  if (!verb) return helpText(group)
  // `/atari cart devops` reads as `cart launch devops`
  if (group === 'cart' && (APP_LABELS[verb] || /^[0-9a-f]{8}-[0-9a-f-]{27}$/.test(verb))) {
    const route = await routeFor($, 'cart', 'cart_launch')
    return typeof route === 'string' ? route : cartLaunch($, verb, route)
  }
  const sp = SPECS.find(x => x.group === group && x.verb === verb)
  if (!sp) return `unknown ${group} verb "${verb}".\n\n${helpText(group)}`
  return act($, sp, parseArgs(sp, words.slice(2)))
}
