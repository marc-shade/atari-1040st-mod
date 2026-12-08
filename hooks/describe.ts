// What a worker's JSON lines say, as text for the command's reply and the tool's result.
import type { CameraFeed, CamerasState, EmulatedCart, LibraryShelf, StudioMenu, VsStudio } from '../types'
import { arr, cfg, clock, n, o, optNum, optStr, s, size } from './state'
import type { Ev } from './state'

// ---------------------------------------------------------------- the emulated cartridge

/** serve's "cart" object (running and status events, the status verb) as the emulator state keeps it; none without one */
export function asCart(v: unknown): EmulatedCart | undefined {
  const c = o(v)
  if (!optStr(c.app)) return undefined
  return {
    app: s(c.app), version: optStr(c.version), mode: s(c.mode, 'unknown'), card: s(c.card), api: optStr(c.api),
    latencyMs: n(c.latency_ms), muted: arr(c.muted).filter((x): x is number => typeof x === 'number'), commands: optNum(c.commands),
    notEmulated: arr(c.not_emulated).map(x => s(x)).filter(Boolean),
  }
}

const CART_MODES: Record<string, string> = { setup: 'setup screen', gemdrive: 'GEMDRIVE (G)', runner: 'runner (U)' }

/** The emulated cartridge in one line: app, build, mode, card folder, HTTP address, commands so far, latency and mute. */
export function cartLine(c: EmulatedCart): string {
  const k = c.commands ?? 0
  return `cartridge ${c.app} ${c.version ?? '?'} (emulated): ${CART_MODES[c.mode] ?? c.mode}, card folder ${c.card || '?'}, HTTP ${c.api ?? 'not up yet'}` +
    (k > 0 ? `, ${k} command${k === 1 ? '' : 's'} so far` : '') +
    (c.latencyMs > 0 ? `, answers ${c.latencyMs} ms after each command` : '') +
    (c.muted.length ? `, command${c.muted.length === 1 ? '' : 's'} ${c.muted.join(', ')} get${c.muted.length === 1 ? 's' : ''} no answer` : '')
}

/**
 * What the workers cannot do with the emulated cartridge, beyond what serve lists: sidecart.py's debug tail looks up
 * the whole address, `127.0.0.1:PORT`, as a host name for port 80, so it never connects (sidecart.py is left
 * unchanged). `st log` was seen failing so against serve; st image, st write and st run's lost debug lines are read
 * from sidecart.py.
 */
export const WORKER_GAPS = 'st log, st image and st write (sidecart.py\'s debug tail does not reach the emulated cartridge; st run goes on without the ST\'s debug lines)'

/** Everything the emulated cartridge leaves out: serve's list, then the workers' own. */
export function notEmulatedLine(c: EmulatedCart): string {
  return `not emulated: ${[...c.notEmulated, WORKER_GAPS].join(', ')}`
}

function entryLine(e: Ev): string {
  return e.is_dir ? `  ${s(e.name)}/` : `  ${s(e.name).padEnd(30)} ${n(e.size)}`
}

/** Any event this module has no sentence for: its fields, compact. */
function compact(ev: Ev): string {
  const rest: Ev = {}
  for (const [k, v] of Object.entries(ev)) if (k !== 'ev' && k !== 't' && v !== null && v !== undefined) rest[k] = v
  const text = JSON.stringify(rest)
  return `${s(ev.ev, 'event')}: ${text.length > 400 ? `${text.slice(0, 400)}...` : text}`
}

function geo(ev: Ev): string {
  return `${n(ev.cylinders)} x ${n(ev.heads)} x ${n(ev.spt)}`
}

/** The accessory's ACK, when the worker received one for this batch. */
export function remoteAck(ev: Ev): string | undefined {
  const session = optStr(ev.session), seq = optNum(ev.seq)
  const x = optNum(ev.x), y = optNum(ev.y), rez = optNum(ev.rez)
  if (!session || seq === undefined || x === undefined || y === undefined || rez === undefined) return undefined
  const status = ev.status === 'ok' || ev.status === 'err' ? ev.status : ev.ok === true ? 'ok' : 'err'
  const error = Array.isArray(ev.error) ? `command ${s(ev.error[0])}: ${s(ev.error[1])}` : s(ev.error)
  return `ACK ${session} ${seq} ${status}, mouse ${x}, ${y}, rez ${rez}` + (status === 'err' && error ? ` (${error})` : '')
}

const drive = (v: unknown, copy: unknown): string => (typeof v === 'string' && v ? `${v}${copy === true ? ' (working copy)' : copy === false ? ' (write-protected)' : ''}` : 'empty')
/** A drive's own flag (a_copy / b_copy); a line from before the worker printed those carries one flag for both. */
const driveCopy = (ev: Ev, d: 'a' | 'b'): unknown => (`${d}_copy` in ev ? ev[`${d}_copy`] : ev.copy)
/** Where serve kept earlier working copies instead of replacing them (the run's or the insert's "kept"). */
export function keptWords(ev: Ev): string {
  const kept = Array.isArray(ev.kept) ? ev.kept.filter((x): x is string => typeof x === 'string' && x !== '') : []
  if (!kept.length) return ''
  return kept.length === 1 ? `; the earlier working copy was kept as ${kept[0]}` : `; the earlier working copies were kept as ${kept.join(', ')}`
}

/** What an emulator runs: Hatari's pid, the TOS, the monitor, the memory, how it boots, the drives. */
export function emuWhat(ev: Ev): string {
  const boot = ev.boot === 'floppy' ? 'boots from A: (AUTO runs; no mouse verbs)' : ev.boot === 'hd' ? 'boots from C: (REMOTE.ACC: mouse verbs)' : `boot ${s(ev.boot, '?')}`
  return `Hatari pid ${s(ev.pid, '?')}, TOS ${s(ev.tos, '?')}${ev.rom ? ` (${s(ev.rom)}${ev.rom_crc ? `, crc ${s(ev.rom_crc)}` : ''})` : ''}, ` +
    `${ev.monitor === 'mono' ? 'mono' : 'colour'} monitor, ${s(ev.mem, '?')} MB, ${boot}; A: ${drive(ev.a, driveCopy(ev, 'a'))}, B: ${drive(ev.b, driveCopy(ev, 'b'))}`
}

function emuLine(ev: Ev): string[] {
  switch (ev.state) {
    case 'starting': return [`emulator starting: TOS ${s(ev.tos, '?')}, ${s(ev.monitor, 'color')} monitor, ${s(ev.mem, '?')} MB, ${s(ev.boot, 'hd')} boot`]
    case 'running': {
      const cart = asCart(ev.cart)
      const midi = o(ev.midi)
      const peer = optStr(midi.dir)
        ? [`MIDI: a VS-1680 model with no window (${s(midi.sync, 'Clock')} sync, device ID ${s(midi.device, '17')}) on the ST's MIDI ports; it writes ${s(midi.dir)}/state.json`]
        : []
      return [`emulator running: ${emuWhat(ev)}${ev.run ? `; run folder ${s(ev.run)}` : ''}${keptWords(ev)}`, ...(cart ? [cartLine(cart), notEmulatedLine(cart)] : []), ...peer]
    }
    case 'status': return [`emulator: ${typeof ev.fps === 'number' ? `${ev.fps} pictures a second` : 'status'}${typeof ev.speed === 'number' ? `, speed ${ev.speed}` : ''}${ev.accessory ? `, accessory ${s(ev.accessory)}` : ''}`]
    // code is Hatari's own exit status (negative: the signal that ended it), not serve's exit
    case 'stopped': return [`emulator stopped: ${s(ev.reason, 'no reason given')}${ev.code === undefined || ev.code === null ? '' : ` (Hatari exit status ${s(ev.code)})`}`]
    default: return [compact(ev)]
  }
}

/** One event as zero or more lines. Progress ticks say nothing here: the pane follows them. */
export function describe(ev: Ev): string[] {
  switch (ev.ev) {
    case 'error': return [`ERROR: ${s(ev.error ?? ev.reason, 'unknown error')}`]
    case 'log': return [s(ev.text)]
    // stlink.py: its log lines carry the words; these two are the data the tool's caller can read
    case 'link': case 'link_reply': return []
    case 'debug': return [`ST: ${s(ev.text)}`]
    case 'track': case 'progress': case 'progress_card': case 'install_progress': case 'debug_open': case 'runner_unload':
    case 'watch_start': return []

    // ---- the cartridge and Booster
    case 'cartridge': return [`cartridge ${s(ev.host, cfg.host)}: ${s(ev.mode)}${ev.version ? ` ${s(ev.version)}` : ''}: ${s(ev.detail)}`]
    case 'app': return [`  ${s(ev.name).padEnd(28)} ${s(ev.version).padEnd(12)} ${s(ev.uuid)}${ev.description ? `  ${s(ev.description).slice(0, 90)}` : ''}`]
    case 'apps': return [`${n(ev.count)} apps (${s(ev.host)})`]
    case 'launch': return [`Booster accepted the launch of ${s(ev.name)} (http ${s(ev.status)})`]
    case 'back': case 'booster': return [s(ev.text, 'the File Manager is handing over to Booster; the ST resets')]
    case 'install': return [`${ev.update ? 'update' : 'install'} of ${s(ev.name)} ${s(ev.version)} started`]
    case 'installed': return [`installed ${s(ev.name)} ${s(ev.version)} on the card`]
    case 'deleted': return [`deleted the app ${s(ev.name)} from the card (http ${s(ev.status)})`]
    case 'device': {
      const d = o(ev.deviceconf), w = o(ev.wificonf), t = o(ev.tcpipconf)
      return [
        `Booster ${s(ev.version)} at ${s(ev.host)}: microSD ${s(ev.sd_card, '?')}, apps in ${s(ev.apps_folder, '?')}, signal ${s(ev.signal_strength, '?')}, MAC ${s(ev.mac_address, '?')}`,
        `  boot feature ${s(d.BOOT_FEATURE, '?')}, microSD bus ${s(d.SD_BAUD_RATE_KB, '?')} kHz, catalog ${s(d.APPS_CATALOG_URL, '?')}`,
        `  hostname ${s(w.HOSTNAME, '?')}, country ${s(w.WIFI_COUNTRY, '?')}, WiFi power ${s(w.WIFI_POWER, '?')}, signal in list ${s(w.WIFI_RSSI, '?')}, DHCP ${s(t.WIFI_DHCP, '?')}`,
        `  newer firmware offered: ${ev.newer_firmware_offered === null || ev.newer_firmware_offered === undefined ? 'unknown' : s(ev.newer_firmware_offered)}`,
        `  settable from here: ${Object.entries(o(ev.settable)).map(([k, v]) => `${k} (${s(v)})`).join('; ')}`,
      ]
    }
    case 'network': return [`  ${s(ev.ssid).padEnd(32)} ${s(ev.rssi).padEnd(6)} auth ${s(ev.auth)}  ${s(ev.bssid)}`]
    case 'networks': return [`${n(ev.count)} WiFi networks in the cartridge's last scan`]
    case 'setting': return [`${s(ev.key)}: ${s(ev.before)} -> ${s(ev.after)} (${ev.ok ? 'saved' : `NOT saved: ${s(ev.message)}`}); ${s(ev.note)}`]
    case 'reboot': return [s(ev.text, 'the cartridge reboots')]

    // ---- card files
    case 'card': {
      const v = o(ev.volume)
      return [`card through ${s(ev.mode)} ${s(ev.version)}: ${s(ev.root)} on the card is D: on the ST` +
        (typeof v.free_b === 'number' ? `; ${size(n(v.free_b))} free of ${size(n(v.total_b))} (${s(v.fs_type ?? v.fs, '?')})` : '') +
        (typeof ev.max_put === 'number' ? `; ${size(ev.max_put)} per upload` : '')]
    }
    case 'files': return [`File Manager ${s(ev.version)} is answering at ${s(ev.host, cfg.host)}: the whole card is reachable`]
    case 'listing': {
      const es = arr(ev.entries).map(o)
      return [`${s(ev.path)}: ${es.length} entries${ev.truncated ? ' (cut by the device)' : ''}`, ...es.map(entryLine)]
    }
    case 'tree': {
      const un = arr(ev.unlistable)
      return [`${s(ev.path)}: ${n(ev.files)} files in ${n(ev.folders)} folders, ${size(n(ev.bytes))}` +
        (un.length ? `; ${un.length} folder(s) the device would not list: ${un.map(x => s(x)).join(', ')}` : '')]
    }
    case 'unlistable': return [`cannot list ${s(ev.path)}: ${s(ev.error)}`]
    case 'transfer': {
      if (ev.direction !== 'put') return [`downloaded ${s(ev.remote)} to ${s(ev.local)} (${n(ev.bytes)} bytes)`]
      const bySize = ev.checked === 'size' || ev.listed_size !== undefined
      const proof = ev.verified === false ? ', CHECK FAILED' : ev.verified === true ? (bySize ? ', size confirmed in the listing' : ', read back identical') : ''
      return [`uploaded ${s(ev.local)} to ${s(ev.remote)} (${n(ev.bytes)} bytes${ev.created === false ? ', replaced' : ''}${proof})`]
    }
    case 'created': return [`created ${s(ev.remote)}${ev.kind === 'image' ? ` (blank image, ${n(ev.bytes)} bytes)` : ''}`]
    case 'removed': return [`deleted ${ev.image ? `${s(ev.remote)} inside ${s(ev.image)}` : s(ev.remote)}${ev.kind === 'folder' ? ' (folder)' : ''}`]
    case 'moved': return [`moved ${ev.image ? `${s(ev.remote)} inside ${s(ev.image)}` : s(ev.remote)} to ${s(ev.to)}`]
    case 'copied': return [ev.image && ev.to ? `copied ${s(ev.remote)} out of ${s(ev.image)} to ${s(ev.to)} (${s(ev.status)})`
      : ev.image ? `copied ${s(ev.remote)} into ${s(ev.image)} (${s(ev.status)})` : `copied ${s(ev.remote)} to ${s(ev.to)} (${s(ev.status)})`]
    case 'attr': return [`attributes of ${s(ev.remote)}: hidden ${s(ev.hidden, 'unchanged')}, read-only ${s(ev.readonly, 'unchanged')}`]
    case 'backup': return [`backed up ${s(ev.remote)} to ${s(ev.local)} (${n(ev.bytes)} bytes)`]
    case 'remove': return [`removed ${s(ev.remote)}: ${n(ev.files)} file(s), ${n(ev.folders)} folder(s); copies in ${s(ev.backup)}`]
    case 'sync': return [`${ev.dry ? 'dry run: would upload' : 'uploaded'} ${n(ev.uploaded)}, skipped ${n(ev.skipped)} already there, failed ${n(ev.failed)} (${s(ev.local)} -> ${s(ev.remote)})`]

    // ---- File Manager extras
    case 'image_listing': {
      const es = arr(ev.entries).map(o)
      const meta = JSON.stringify(o(ev.meta))
      return [`${s(ev.image)} ${s(ev.path)}: ${es.length} entries${meta === '{}' ? '' : `  ${meta}`}`, ...es.map(entryLine)]
    }
    case 'converted': return [`converted ${s(ev.remote)}${ev.file ? ` -> ${s(ev.file)}` : ''} (${s(ev.conversion)}${ev.status ? `, ${s(ev.status)}` : ''})`]
    case 'stx_preflight': return [`STX ${s(ev.remote)}: ${s(ev.verdict)}; ${n(ev.cylinders)} cyl, ${n(ev.sides)} sides, ${n(ev.sectors)} sectors; lossless ${s(ev.lossless)}, data loss ${s(ev.dataloss)}`]
    case 'unzipped': return [`unpacked ${s(ev.remote)} into ${s(ev.to)} (${s(ev.status)}, ${s(ev.entries, '?')} entries)`]
    case 'fetched': return [`the card downloaded ${s(ev.url)} into ${s(ev.folder)} (${s(ev.status)})`]
    case 'db_hit': return [`  ${s(ev.name).padEnd(44)} ${s(ev.label).padEnd(14)} ${s(ev.path)}`]
    case 'db': return [`${n(ev.count)} hits in the public floppy database for ${arr(ev.words).map(x => s(x)).join(' ')} (${s(ev.source)}); fetch one with: fm dbget PATH FOLDER`]

    // ---- DevOps and the runner
    case 'sidecart': {
      if (ev.ok !== true) return [`DevOps is not answering at ${s(ev.host, cfg.host)}: ${s(ev.error, 'no answer')}`]
      const v = o(ev.volume), r = o(ev.runner)
      return [`DevOps ${s(ev.version, '?')} at ${s(ev.host)}, up ${clock(n(ev.uptime_s))}; card ${s(v.fs, '?')} ${size(n(v.free_b))} free of ${size(n(v.total_b))}; ` +
        `runner ${r.active ? 'active' : 'inactive'}${r.busy ? ' (busy)' : ''}${r.cwd ? `, cwd ${s(r.cwd)}` : ''}` +
        (r.last_command ? `, last ${s(r.last_command)} ${s(r.last_path)} exit ${s(r.last_exit_code, '?')}` : '') +
        `; heap ${n(ev.heap_free)} free, ${n(ev.crash_count)} crashes`]
    }
    case 'runner_load': return [`the ST loaded ${s(ev.path)}${ev.cmdline ? ` ${s(ev.cmdline)}` : ''} (basepage ${s(ev.basepage, '?')})`]
    case 'runner_exec': case 'runner_run': return [`the ST started ${s(ev.path)}`]
    case 'runner_exit': return [`${s(ev.path)} exited ${s(ev.exit_code, '?')} after ${s(ev.elapsed)} s`]
    case 'runner_cd': return [`runner folder: ${s(ev.path)} (http ${s(ev.status)})`]
    case 'runner_res': return [`resolution change to ${s(ev.rez)} sent (http ${s(ev.status)})`]
    case 'reset': return [`cold reset sent to the Atari (http ${s(ev.status)})`]
    case 'adv_jump': return [`the ST was told to continue at ${s(ev.hex)} (http ${s(ev.status)})`]
    case 'adv_load': return [`${n(ev.sent)} bytes of ${s(ev.file)} loaded into the ST's RAM at ${s(ev.hex)} (http ${s(ev.status)})`]
    case 'tool': return [`${s(ev.remote)} ${ev.uploaded ? 'uploaded to' : 'already on'} the card (${n(ev.bytes)} bytes)`]

    // ---- studio menu, boot disk, library
    case 'menu': {
      const es = arr(ev.entries).map(o)
      const card = ev.card_same === true ? 'card copy identical' : ev.card_same === false ? 'card copy DIFFERS (push it)'
        : ev.card_error ? `card copy not compared (${s(ev.card_error)})` : 'card copy not compared'
      return [`STUDIO menu (${s(ev.file)} -> ${s(ev.remote)}): ${es.length} of 9 entries, entry 1 starts after ${n(ev.wait)} s; ${card}`,
        ...es.map(e => `  ${n(e.n)}  ${s(e.label).padEnd(34)} ${s(e.path)}`)]
    }
    case 'build': return [`${s(ev.image)} built and on the card at ${s(ev.remote)}${ev.verified ? ', every file read back identical' : ' (A READ-BACK DIFFERED)'}`]
    case 'title': return [`  ${`${s(ev.category)}/${s(ev.dir)}`.padEnd(18)} ${s(ev.title).padEnd(40)} ${s(ev.licence, '?').padEnd(14)} ${s(ev.rig, '?').padEnd(6)} ${s(ev.screen).padEnd(11)} ${s(ev.program)}${s(ev.vs) ? `   VS-1680: ${vsPhrase(s(ev.vs), s(ev.vs_basis))}` : ''}`]
    case 'shelf': {
      const cats = arr(ev.categories).map(o)
      return [`library ${s(ev.root)}: ${n(ev.titles)} titles, ${n(ev.files)} files, ${size(n(ev.bytes))}; ${arr(ev.held).length} more held back (not on the card)`,
        ...cats.map(c => `  ${s(c.category).padEnd(8)} ${s(c.name).padEnd(24)} ${String(n(c.titles)).padStart(3)} titles  ${String(n(c.rig)).padStart(3)} for the rig  ${String(n(c.other)).padStart(3)} other synths  ${String(n(c.mono)).padStart(2)} mono only  ${size(n(c.bytes))}`)]
    }
    case 'programs': return [`${s(ev.category)}/${s(ev.dir)} ${s(ev.title)}${ev.main ? `; main program ${s(ev.main)}` : ''}`, ...arr(ev.programs).map(p => `  ${s(p)}`)]
    case 'library': return [`library on the card (${s(ev.scope, 'all')}): ${n(ev.files)} files in ${n(ev.titles)} titles; ${n(ev.listed)} listed + ${n(ev.by_download)} checked by download; ` +
      `missing ${n(ev.missing)}, mismatched ${n(ev.mismatched)}, extra ${n(ev.extra)}` +
      (typeof ev.fixed_ok === 'number' && ev.fix ? `; uploaded ${ev.fixed_ok}, ${n(ev.fixed_failed)} failed` : '') +
      `; ${ev.complete ? 'COMPLETE' : `exit ${n(ev.exit)}${ev.exit === 2 ? ' (no manage app answering)' : ''}`}${ev.report ? `; report ${s(ev.report)}` : ''}`]

    // ---- image files on this host
    case 'disk': {
      const g = o(ev.geometry), sn = o(ev.sniff)
      return [`${s(ev.path)}: ${s(ev.container)} image, ${n(ev.raw_bytes)} bytes raw` +
        (ev.geometry ? `, ${n(g.cylinders)} x ${n(g.heads)} x ${n(g.spt)} (${s(g.src)}), ${s(ev.density)}${ev.fits_1040st_drive === false ? ', NOT for the 1040ST drive' : ''}` : ', no floppy geometry') +
        `; ${s(sn.kind, 'unknown')}${sn.detail ? `: ${s(sn.detail)}` : ''}` +
        (typeof ev.free_bytes === 'number' ? `; ${size(ev.free_bytes)} free` : '') + (ev.label ? `; label ${s(ev.label)}` : ''),
        `  sha256 ${s(ev.sha256)}`]
    }
    case 'disk_listing': return [`${s(ev.path)}${typeof ev.free_bytes === 'number' ? ` (${size(ev.free_bytes)} free)` : ''}`, ...arr(ev.lines).map(l => `  ${s(l)}`)]
    case 'disk_new': return [`new blank disk ${s(ev.path)}: ${geo(ev)}, ${n(ev.bytes)} bytes${ev.label ? `, label ${s(ev.label)}` : ''}`]
    case 'disk_added': return [`added ${arr(ev.added).map(x => s(x)).join(', ')} to ${s(ev.path)}${typeof ev.free_bytes === 'number' ? ` (${size(ev.free_bytes)} free now)` : ''}`]
    case 'disk_extracted': return [`${n(ev.files)} files (${size(n(ev.bytes))}) copied from ${s(ev.path)} to ${s(ev.out)}`]
    case 'disk_removed': return [`deleted ${s(ev.target)} on ${s(ev.path)}`]
    case 'disk_mkdir': return [`made folder ${s(ev.target)} on ${s(ev.path)}`]
    case 'disk_converted': return [`${s(ev.src)} -> ${s(ev.out)} (${s(ev.to)}, ${n(ev.out_bytes)} bytes${ev.round_trip_checked ? ', decoded back identical' : ''})`]
    case 'disk_compare': {
      if (ev.same) return [`identical: ${s(ev.a)} and ${s(ev.b)} (${n(ev.bytes)} bytes)`]
      const f = o(ev.first)
      return [`DIFFERENT: ${s(ev.a)} (${n(ev.a_bytes)} bytes) and ${s(ev.b)} (${n(ev.b_bytes)} bytes); ${n(ev.differing_sectors)} differing sectors, the first at ` +
        (typeof f.cyl === 'number' ? `cyl ${f.cyl} head ${n(f.head)} sector ${n(f.sec)}` : `offset ${n(f.offset)}`)]
    }
    case 'disk_shelf': {
      const im = arr(ev.images).map(o)
      return [`${s(ev.folder)}: ${n(ev.count)} images, ${size(n(ev.bytes))}`,
        ...im.map(x => `  ${s(x.name).padEnd(34)} ${String(n(x.bytes)).padStart(8)}  ${s(x.geometry, 'no geometry').padEnd(10)} ${new Date(n(x.mtime) * 1000).toISOString().slice(0, 16).replace('T', ' ')}`)]
    }

    // ---- floppy drives
    case 'probe': {
      if (ev.ok !== true) return [`USB drive probe failed: ${s(ev.reason)}`]
      const d = o(ev.drive), m = o(ev.media)
      return [`USB drive ${`${s(d.scsi_vendor)} ${s(d.scsi_model, s(d.model, 'unknown model'))}`.trim()} on ${s(ev.dev)}: ${s(m.label, 'no media report')}` +
        (m.write_protect === true ? ', write protected' : '') + (m.media === 'none' ? '' : `, kernel sees ${s(ev.kernel_blocks)} blocks`)]
    }
    case 'media': return [`drive reports: ${s(o(ev.media).label, '?')} (${s(o(ev.media).media, '?')})`]
    case 'watch_end': return ['sensor watch ended']
    case 'image_start': return [`reading ${geo(ev)} to ${s(ev.out)}`]
    case 'write_start': return [`writing ${s(ev.image)}: ${geo(ev)}${ev.format ? ', formatting each track first' : ''}${ev.verify === false ? ', no read-back' : ', with read-back'}`]
    case 'verify_start': return [`comparing the disk with ${s(ev.image)}: ${geo(ev)}`]
    case 'image_done': return [`image ${s(ev.verdict)}: ${n(ev.ok_sectors)}/${n(ev.total_sectors)} sectors in ${clock(n(ev.elapsed))}; ${s(o(ev.sniff).kind, 'unknown')}; ${s(ev.out)}${ev.remote ? ` (card: ${s(ev.remote)})` : ''}`]
    case 'write_done': return [`write ${s(ev.verdict)}: ${n(ev.ok_sectors)}/${n(ev.total_sectors)} sectors in ${clock(n(ev.elapsed))}; ${arr(ev.bad_tracks).length} bad tracks; ${s(ev.image)}` +
      (ev.cache_flush_error ? `; WARNING: the kernel cache of the disk was not dropped (${s(ev.cache_flush_error)})` : '')]
    case 'verify_done': return [`disk and image are ${s(ev.verdict)}: ${n(ev.same_sectors)}/${n(ev.total_sectors)} sectors the same, ${n(ev.differing_sectors)} differing, ${n(ev.unread_sectors)} unread (${clock(n(ev.elapsed))})`]
    // ---- STPROBE reports
    case 'probe_step': return []
    case 'probe_log': return [`run log: ${s(ev.path)}`]
    case 'probe_reset': return [ev.back === true
      ? `the ST restarted and answers again after ${n(ev.seconds)} s (OS header $${n(o(ev.meminfo).basepage).toString(16).toUpperCase()})`
      : 'the ST restarted and has not answered since']
    case 'probe_trace': return [`the ST after its report: ${arr(ev.lines).map(x => s(x)).join(', ')}`]
    case 'probe_saved': return [`report stored: ${s(ev.path)} (${n(ev.keys)} keys from ${s(ev.source, '?')} via ${s(ev.transport, '?')})` +
      (ev.ok === true ? '' : `; DAMAGED: ${arr(ev.problems).map(x => s(x)).join('; ')}${ev.last_step ? `; last step reached: ${s(ev.last_step)}` : ''}`)]
    case 'probe_report': case 'probe_diff': return arr(ev.lines).map(x => s(x))
    case 'probe_entry': return [ev.error ? `  ${s(ev.path)}: unreadable: ${s(ev.error)}`
      : `  ${s(ev.stamp, '?').padEnd(16)} ${s(ev.source, '?').padEnd(20)} ${ev.ok === true ? 'intact ' : 'DAMAGED'}  ROM ${s(ev.rom, '?')}  OS ${s(ev.os, '?')}  top of RAM ${s(ev.phystop, '?')}  ${n(ev.keys)} keys`]
    case 'probe_list': return [`${n(ev.count)} report(s) in ${s(ev.store)}`]

    // ---- ST computer use
    case 'send': case 'shot': case 'key': case 'tap': case 'type':
    case 'move': case 'click': case 'dclick': case 'drag': case 'down': case 'up': {
      const lines: string[] = []
      const ack = remoteAck(ev)
      const png = ev.ev === 'shot' && ev.ok === true ? optStr(ev.png) : undefined
      if (png) lines.push(`screenshot PNG: ${png}`)
      if (ack) lines.push(ack)
      if (ev.ok === false && (!ack || ev.status === 'ok')) {
        lines.push(`remote ${ev.ev} failed: ${s(ev.error, 'unknown error')}${ev.detail ? ` (${s(ev.detail)})` : ''}`)
      }
      if (ev.ok === false && ev.error === 'timeout') {
        const last = remoteAck(o(ev.last))
        if (last) lines.push(`last seen: ${last}`)
      }
      const { version, ...fields } = o(ev.version)
      if (version) lines.push([`REMOTE ${s(version)}`, ...Object.entries(fields).map(([key, value]) => `${key}=${s(value)}`)].join(' '))
      return lines
    }
    case 'image_error': case 'write_error': case 'verify_error': return [`ERROR: ${s(ev.reason ?? ev.error)}`]

    // ---- the emulator (emu.py)
    case 'frame': return []
    case 'emu': return emuLine(ev)
    case 'emu_status': {
      if (ev.running !== true) return ['no emulator is running']
      const cart = asCart(ev.cart)
      return [`emulator running: ${emuWhat(ev)}${ev.accessory ? `, accessory ${s(ev.accessory)}` : ''}${typeof ev.fps === 'number' ? `, ${ev.fps} pictures a second` : ''}`,
        ...(cart ? [cartLine(cart)] : [])]
    }
    case 'emu_key': return [ev.ok === false ? `keys refused: ${s(ev.error, 'unknown error')}` : `sent ${n(ev.sent)} key events`]
    // REMOTE.ACC's ACK names a refused command as [index, word], as remoteAck reads it
    case 'emu_mouse': return [ev.ok === true ? `mouse at ${s(ev.x)}, ${s(ev.y)} (rez ${s(ev.rez, '?')})`
      : `mouse refused: ${Array.isArray(ev.error) ? `command ${s(ev.error[0])}: ${s(ev.error[1])}` : s(ev.error, 'unknown error')}`]
    case 'emu_shot': return [ev.ok === true ? `screenshot PNG: ${s(ev.png)} (${s(ev.w)} x ${s(ev.h)}, rez ${s(ev.rez, '?')}); its pixels are click coordinates`
      : `screenshot failed: ${s(ev.error, 'unknown error')}`]
    case 'emu_insert': return [ev.ok === false ? `drive ${s(ev.drive, 'a').toUpperCase()}: refused: ${s(ev.error, 'unknown error')}`
      : `drive ${s(ev.drive, 'a').toUpperCase()}: now holds ${s(ev.file)}${ev.copy === true ? ` (a working copy, writable: ${s(ev.mounted)})` : ev.copy === false ? ' (write-protected)' : ''}${keptWords(ev)}`]
    case 'emu_eject': return [ev.ok === false ? `drive ${s(ev.drive, 'a').toUpperCase()}: refused: ${s(ev.error, 'unknown error')}`
      : `drive ${s(ev.drive, 'a').toUpperCase()}: is empty${ev.file ? ` (took out ${s(ev.file)})` : ''}`]
    case 'emu_reset': return [ev.ok === false ? `reset refused: ${s(ev.error, 'unknown error')}` : `${ev.cold === true ? 'cold' : 'warm'} reset sent to the emulated ST`]
    case 'emu_view': return [ev.ok === false ? `cell grid refused: ${s(ev.error, 'unknown error')}` : `cell picture now ${s(ev.cols)} x ${s(ev.rows)}, ${s(ev.style)}`]
    case 'emu_stop': return ['emulator stopped']
    default: return [compact(ev)]
  }
}

export type Ran = { events: Ev[]; code: number | null; stderr: string }

/** Everything a worker said, as text; `cap` lines at most. */
export function render(ran: Ran, cap = 300): string {
  const lines = ran.events.flatMap(describe).filter(l => l.length > 0)
  const failedQuietly = ran.code !== 0 && ran.code !== null && !ran.events.some(e => String(e.ev).endsWith('error'))
  // A traceback ends with the exception, so a worker that died is shown by the end of what it wrote to stderr.
  if (failedQuietly && ran.stderr.trim()) lines.push(`exit ${ran.code}: ${ran.stderr.trim().split('\n').slice(-8).join('\n').slice(-800)}`)
  if (lines.length === 0) {
    lines.push(ran.code === 0 ? 'done (the worker reported nothing)' : ran.code === 4 ? 'the worker refused these arguments (exit 4)' : `the worker ended with exit ${String(ran.code)}`)
  }
  return lines.length > cap ? [...lines.slice(0, cap), `... ${lines.length - cap} more lines`].join('\n') : lines.join('\n')
}

// ---------------------------------------------------------------- the Roland VS-1680

/** What titles.tsv's vs column means to a person: spp, clock, no, or empty (not known). */
export function vsMeaning(vs: string): string {
  return vs === 'spp' ? 'follows clock and song position' : vs === 'clock' ? 'follows clock (starts from the top after a locate)'
    : vs === 'no' ? 'does not follow' : 'not known'
}

/** How the vs value is known: hatari, docs, or neither. The real VS-1680 is never one of them. */
export function vsBasisWord(basis: string): string {
  return basis === 'hatari' ? 'Hatari' : basis === 'docs' ? 'docs' : ''
}

/** "follows clock and song position (Hatari)": the meaning and, when known, its basis. */
export function vsPhrase(vs: string, basis: string): string {
  const word = vsBasisWord(basis)
  return `${vsMeaning(vs)}${word ? ` (${word})` : ''}`
}

/** The Studio view's one line: which STUDIO menu entries follow the VS-1680. A program the library does not hold simply never matches. */
export function vsStudioLine(sh: LibraryShelf, menu: StudioMenu | null, cubase: { program: string; vs: string; basis: string }): string {
  if (!sh) return 'read the library (h in Library) to see which entries follow the VS-1680'
  if (!menu) return 'STUDIO menu not read yet (l in Studio): it says which entries follow the VS-1680'
  const known = [...sh.vsPrograms, ...(cubase.vs === 'spp' || cubase.vs === 'clock' ? [{ program: cubase.program, title: 'Cubase Lite', vs: cubase.vs, basis: cubase.basis }] : [])]
  const hits = (menu?.entries ?? []).flatMap(en => {
    const f = known.find(k => k.program.toLowerCase() === en.path.toLowerCase())
    return f ? [`${en.n} ${en.label} (${f.vs === 'spp' ? 'song position' : 'clock only'})`] : []
  })
  return hits.length ? `follow the VS-1680: ${hits.join(', ')}` : 'no menu entry is marked to follow the VS-1680'
}

const CAM_SOURCES: Record<string, string> = { own: 'the mod\'s own capture', watcher: 'the screen watcher\'s frame', viewer: 'the terminal viewer\'s frame' }

/** One bench camera in words, for the Cameras view and /atari status. */
export function feedPhrase(feed: CameraFeed | undefined): string {
  if (!feed) return 'not asked yet'
  const from = feed.source ? ` from ${CAM_SOURCES[feed.source] ?? feed.source}` : ''
  if (feed.state === 'live') return `live${from}`
  if (feed.state === 'free') return 'free: nothing reads it'
  if (feed.state === 'busy') return `busy: ${feed.detail || (feed.holder ? `held by ${feed.holder}` : 'another program holds it')}`
  if (feed.state === 'absent') return `absent: ${feed.detail || 'no device'}`
  return `${feed.state}${feed.detail ? `: ${feed.detail}` : ''}`
}

/** The bench cameras in one line, for /atari status. */
export function camerasLine(c: CamerasState): string {
  const feed = c.state === 'running' ? 'feed running' : c.state === 'starting' ? 'feed starting' : 'no feed (/atari cam start)'
  const each = (['atari', 'roland'] as const).map(k => `${k === 'atari' ? 'Atari' : 'VS-1680'} ${feedPhrase(c.feeds[k])}`)
  return `bench cameras: ${feed}; ${each.join('; ')}`
}

/** VS Studio and the VS-1680 emulator in one line, for /atari status. */
export function vsLine(v: VsStudio): string {
  if (!v) return 'VS Studio: not asked yet (/atari vs status)'
  if (!v.found || !v.prg) return `VS Studio: no build in ${v.dir}`
  return `VS Studio: build ${v.prg.sha256.slice(0, 12)} of ${new Date(v.prg.mtime * 1000).toISOString().slice(0, 16).replace('T', ' ')} UTC` +
    `${v.stale.length ? `, ${v.stale.length} sources changed since` : ''}, ${v.stagedSame ? 'staged' : 'not staged'}; VS-1680 emulator ${v.emulator}${v.card ? `; ${v.card}` : ''}`
}
