// Tests of the Atari 1040ST mod against recorded worker output.
//
// Gaps / not covered: no test here reaches the cartridge, the ST or a floppy drive; the worker lines below were
// captured from the real workers (dates on each) and trimmed. Disk jobs (track map, write, compare) are not driven.
import type { On } from 'claude-code'
import { expect, test } from 'claude-code/testing'

import { vsStudioLine } from './describe'

const PANE = {
  plugin: 'atari-1040st',
  component: 'Pane',
  requestId: 'atari-1040st',
  props: { title: 'Atari 1040ST', isFocused: false, bodyColumns: 110, placement: 'dock', scroll: { offset: 0, bodyRows: 70 }, view: {} },
} as const

const TYPED = { origin: { kind: 'composer' }, presentation: { isFullscreen: true, columns: 170 } } as const
// The recorded lines carry a documentation address and a neutral home folder in place of the machine they came from.
const HOST = '192.0.2.10'
const TOOL = 'mcp__atari-1040st__atari'
// The test runner's own timer; the mod's d.ts declares no DOM or Node timers.
declare const setTimeout: (f: () => void, ms: number) => unknown

// floppylab.py probe: the TEAC drive with a 2HD disk in it (captured 2026-10-24, same shape on 2026-11-10).
const PROBE_LINE = JSON.stringify({
  ev: 'probe', ok: true, dev: '/dev/sdc',
  drive: { scsi_vendor: 'TEAC', scsi_model: 'USB UF000x', vendor: '0644', product: '0000', usb_path: '3-1', usb_speed: '12' },
  media: { media: 'formatted', label: '2HD 1440 KiB', density: 'HD', blocks: 2880, write_protect: false,
    geometry: { cylinders: 80, heads: 2, spt: 18, bps: 512 } },
  kernel_blocks: 2880,
})

// sidecart.py status against md-devops v1.1.0 (captured 2026-10-24).
const SIDECART_LINE = JSON.stringify({
  ev: 'sidecart', ok: true, host: HOST, ip: HOST, version: 'v1.1.0', uptime_s: 1847,
  wifi: { link_up: true, power_save: 16, rejoins: 0, unreachable: 0 }, heap_free: 40984, crash_count: 0,
  volume: { total_b: 62501421056, free_b: 62213193728, fs: 'EXFAT', error: null },
  runner: { active: true, busy: false, cwd: '', last_command: null, last_path: null, last_exit_code: null },
})

const LISTING_LINE = JSON.stringify({
  ev: 'listing', path: '/', mode: 'devops',
  entries: [{ name: 'FLOPPIES', size: 0, is_dir: true }, { name: 'SOFTWARE', size: 0, is_dir: true }, { name: 'STUDIO.INF', size: 843, is_dir: false }],
})

type Mode = 'devops' | 'files' | 'booster' | 'offline'

// card.py detect: the four states, with the worker's own DETAIL sentences (read from card.py 2026-11-10).
const DETAIL: Record<Mode, string> = {
  devops: 'DevOps toolkit: manage mode (card files, runner: programs on the ST)',
  files: 'File and Download manager: manage mode (whole card, images, downloads; can return to Booster by itself)',
  booster: 'Booster: no app running; launch one (devops, files, studio, ...)',
  offline: 'no network app answering: studio mode (Drives Emulator), another app without network, or the ST is off (timed out)',
}
const VERSION: Record<Mode, string | null> = { devops: 'v1.1.0', files: null, booster: 'v2.4.2', offline: null }
const cartridgeLine = (mode: Mode) =>
  JSON.stringify({ ev: 'cartridge', host: HOST, mode, version: VERSION[mode], detail: DETAIL[mode], uptime_s: mode === 'devops' ? 1847 : null })

const APPS_LINES = [
  JSON.stringify({ ev: 'app', uuid: '5a7827c7-6b1a-4d4a-bc96-99d08e81aaac', name: 'DevOps toolkit', version: 'v1.1.0', installed: true }),
  JSON.stringify({ ev: 'app', uuid: '1805c20c-5b83-4ea1-9264-6fe13da448a0', name: 'Multidrive emulator', version: 'v1.2.0', installed: true }),
  JSON.stringify({ ev: 'apps', host: HOST, count: 2 }),
].join('\n')

const LAUNCH_LINES = [
  JSON.stringify({ ev: 'launch', host: HOST, uuid: '5a7827c7-6b1a-4d4a-bc96-99d08e81aaac', name: 'DevOps toolkit', status: 200 }),
  cartridgeLine('devops'),
].join('\n') + '\n'

// studio.py menu show: three of the nine entries of the master list (captured 2026-11-10).
const MENU_LINE = JSON.stringify({
  ev: 'menu', file: '/home/user/atari-st/build/studio/STUDIO.INF', remote: '/STUDIO.INF', wait: 10, source: 'local',
  entries: [
    { n: 1, label: 'Cubase Lite', path: 'D:\\CUBLITE\\CB_LITE.PRG' },
    { n: 2, label: 'D-20 Editor (Caged Artist)', path: 'D:\\SOFTWARE\\EDIT\\D110\\D10_EDIT.PRG' },
    { n: 6, label: 'maxYMiser (chip tracker)', path: 'D:\\SOFTWARE\\CHIP\\MAXYMSR\\MYM_1MB.PRG' },
  ],
  card_same: null, card_error: null,
})

// library.py status: the totals and two of the nine categories, then the titles marked for the D-20 and the Juno-60
// (captured 2026-11-10, fields the mod does not read left out).
const title = (category: string, dir: string, name: string, licence: string, rig: string, program: string) =>
  JSON.stringify({ ev: 'title', category, dir, title: name, licence, rig, screen: '', program })
const LIBRARY_LINES = [
  JSON.stringify({
    ev: 'shelf', root: '/home/user/atari-st/software', titles: 72, files: 2733, bytes: 36489350,
    categories: [
      { category: 'SEQ', name: 'sequencers', titles: 13, files: 397, bytes: 7149680, rig: 13, other: 0, mono: 0 },
      { category: 'EDIT', name: 'synth editors and librarians', titles: 20, files: 963, bytes: 13238321, rig: 4, other: 16, mono: 0 },
    ],
    held: [{ dir: 'MSTRKEY' }, { dir: 'ROLD10' }, { dir: 'GENPATCH' }],
  }),
  title('SEQ', 'COWARP', 'MIDI Arpeggiator 3.0 (Electronic Cow)', 'free', 'juno', 'D:\\SOFTWARE\\SEQ\\COWARP\\ARP.PRG'),
  title('SEQ', 'PULSAR', 'Pulsar 2.15', 'free', 'juno', 'D:\\SOFTWARE\\SEQ\\PULSAR\\PULSAR.PRG'),
  title('EDIT', 'D110', 'Caged Artist D-10/D-20 editor', 'free', 'd20', 'D:\\SOFTWARE\\EDIT\\D110\\D10_EDIT.PRG'),
  title('EDIT', 'EXPLOR32', 'Explorer 32 v2.04', 'shareware', 'd20', 'D:\\SOFTWARE\\EDIT\\EXPLOR32\\EXPLORER.PRG'),
  title('UTIL', 'DUMPIT', 'Dump It!', 'free', 'd20', 'D:\\SOFTWARE\\UTIL\\DUMPIT\\DUMP_IT.PRG'),
].join('\n')

// stdisk.py shelf: two of the fourteen images (captured 2026-11-10).
const SHELF_LINE = JSON.stringify({
  ev: 'disk_shelf', folder: '/home/user/atari-st/floppies', count: 2, bytes: 1474560,
  images: [
    { name: 'STUDIO.ST', bytes: 737280, mtime: 1794364399, geometry: '80x2x9', kind: 'st', density: 'DD' },
    { name: 'RAMTOS14.ST', bytes: 737280, mtime: 1792926839, geometry: '80x2x9', kind: 'st', density: 'DD' },
  ],
})

// stprobe.py list, show and diff over the Hatari reference reports, and the end of a run (captured 2026-11-23,
// lines trimmed, the store moved to the neutral home folder).
const STORE = '/home/user/atari-st/probes'
const PROBE_LIST_LINES = [
  JSON.stringify({ ev: 'probe_entry', path: `${STORE}/20261123-130013-hatari-tos100.json`, stamp: '20261123-130013', source: 'hatari-tos100', ok: true, keys: 129, rom: '$0100', os: '$0100', phystop: '$00100000' }),
  JSON.stringify({ ev: 'probe_entry', path: `${STORE}/20261123-130013-hatari-tos104.json`, stamp: '20261123-130013', source: 'hatari-tos104', ok: true, keys: 131, rom: '$0104', os: '$0104', phystop: '$00100000' }),
  JSON.stringify({ ev: 'probe_list', count: 2, store: STORE }),
].join('\n')
const PROBE_SHOW_LINE = JSON.stringify({ ev: 'probe_report', path: `${STORE}/20261123-130013-hatari-tos100.json`, lines: [
  'STPROBE report 20261123-130013 from hatari-tos100 (format 1, level 2, intact)', 'ROM',
  '  TOS 1.00 of 1985-11-20, USA, NTSC 60 Hz; at $00FC0000, 192 KB', '  crc32 $8197042E (no ROM image on this host matches)'] })
const PROBE_DIFF_LINE = JSON.stringify({ ev: 'probe_diff', lines: [
  '20261123-130013-hatari-tos104.json -> 20261123-130013-hatari-tos100.json: 43 difference(s) (volatile keys skipped, measured values within 5% ignored)',
  '  - drives.C total=268435456 free=268435456 cluster=1024', '  drives.current: C -> A'] })
const PROBE_RUN_LINES = [
  JSON.stringify({ ev: 'probe_step', step: 'rom' }),
  JSON.stringify({ ev: 'probe_saved', path: `${STORE}/20261123-140000-runner.json`, ok: true, problems: [], last_step: 'end', keys: 144, source: 'runner', transport: 'file' }),
  JSON.stringify({ ev: 'probe_report', path: `${STORE}/20261123-140000-runner.json`, lines: ['STPROBE report 20261123-140000 from runner (format 1, level 1, intact)'] }),
  JSON.stringify({ ev: 'probe_trace', lines: ['report.done 3037', 'file.start 3037', 'file.done 3037'] }),
].join('\n') + '\n'

// stprobe.py run --rom: the report comes over the debug stream, STPROBE restarts the ST, the worker waits for it
// (the event shapes of scripts/stprobe.py; no real ST has produced the probe_reset line yet).
const PROBE_ROM_LINES = [
  JSON.stringify({ ev: 'probe_reset', back: true, seconds: 34.5, meminfo: { basepage: 16515072, membottom: 40960 } }),
  JSON.stringify({ ev: 'probe_saved', path: `${STORE}/20261123-150000-runner.json`, ok: true, problems: [], last_step: 'end', keys: 123, source: 'runner', transport: 'debug' }),
  JSON.stringify({ ev: 'probe_trace', lines: ['report.done 3037', 'exit 0', 'reset 0'] }),
].join('\n') + '\n'
const PROBE_ROM_GONE_LINES = [
  JSON.stringify({ ev: 'probe_reset', back: false, seconds: null, meminfo: null }),
  JSON.stringify({ ev: 'error', where: 'reset', error: 'STPROBE restarted the ST as asked, but the ST did not come back within 120 s' }),
].join('\n') + '\n'

// A worker that dies: its run log is named on stdout, its traceback is on stderr, the exception on the last line.
const PROBE_CRASH_OUT = JSON.stringify({ ev: 'probe_log', path: `${STORE}/logs/20261123-140000-run.jsonl` }) + '\n'
const PROBE_CRASH_ERR = ['Traceback (most recent call last):',
  ...Array.from({ length: 6 }, (_, i) => `  File "/data/projects/atari-1040st/scripts/sidecart.py", line ${300 + i}, in launch\n    status, d = c.load(path, cmdline)`),
  'sidecart.ApiError: 504 gateway_timeout: Runner did not respond within 10 s', ''].join('\n')

// remote.py send and shot, captured with the Python tests' LocalCard and scripted ST replies.
// The temporary output path is replaced with a path under the test home.
const REMOTE_PNG = '/home/user/atari-st/remote/shot.png'
const REMOTE_ACK = { session: '0000abcd', seq: 7, status: 'ok', ok: true, x: 10, y: 20, rez: 0, error: null, version: null }
const REMOTE_SEND_LINE = JSON.stringify({ ...REMOTE_ACK, ev: 'send' })
const REMOTE_SHOT_LINE = JSON.stringify({ ...REMOTE_ACK, ev: 'shot', seq: 8, png: REMOTE_PNG })
const REMOTE_CLICK_LINE = JSON.stringify({ ...REMOTE_ACK, ev: 'click', seq: 10, x: 83, y: 106, t: 1 })
const REMOTE_CLICK_TIMEOUT = JSON.stringify({ ev: 'click', session: REMOTE_ACK.session, seq: 10,
  ok: false, error: 'timeout', last: REMOTE_ACK, t: 1 })
const REMOTE_STATUS_LINE = JSON.stringify({ ...REMOTE_ACK, ev: 'send', seq: 9,
  version: { version: '1', rom: 'd331af30', inject: 'rom', menu: '0', shift: '00', buttons: '0' },
})

type Seen = { ran: string[]; spawned: string[] }

// Nothing sits beneath the plugin in a test: these hooks stand for the engine, and answer by the worker in the argv.
const SETTINGS_PATH = '/home/user/.config/atari-1040st/settings.env'

function engine(on: On, mode: Mode = 'devops', settings?: string, clickTimeout = false, lines?: { menu?: string; library?: string }): Seen {
  const seen: Seen = { ran: [], spawned: [] }
  // The home folder, and the per-machine settings file: missing unless a test hands one in.
  on('env.get', (_, e) => ({ value: e.name === 'HOME' ? '/home/user' : undefined }))
  on('fs.read', (_, e) => {
    if (settings !== undefined && e.path === SETTINGS_PATH) return { value: settings }
    return { deny: `no such file: ${e.path}` }
  })
  on('command.register', () => ({ value: { command: 'atari' } }))
  on('tool.register', () => ({ value: { tool: TOOL } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('ui.status', () => ({ value: undefined }))
  on('ui.toast', () => ({ value: undefined }))
  on('ui.log', () => ({ value: undefined }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('process.run', (_, e) => {
    const argv = JSON.stringify(e)
    seen.ran.push(argv)
    let out = ''
    if (argv.includes('floppylab.py')) out = PROBE_LINE
    else if (argv.includes('card.py')) out = argv.includes('"detect"') ? cartridgeLine(mode) : LISTING_LINE
    else if (argv.includes('booster.py')) out = APPS_LINES
    else if (argv.includes('studio.py')) out = lines?.menu ?? MENU_LINE
    else if (argv.includes('sidecart.py')) out = SIDECART_LINE
    else if (argv.includes('library.py')) out = lines?.library ?? LIBRARY_LINES
    else if (argv.includes('stdisk.py')) out = SHELF_LINE
    else if (argv.includes('stprobe.py')) out = argv.includes('"list"') ? PROBE_LIST_LINES : argv.includes('"show"') ? PROBE_SHOW_LINE : PROBE_DIFF_LINE
    else if (argv.includes('remote.py')) out = argv.includes('"shot"') ? REMOTE_SHOT_LINE : argv.includes('"status"') ? REMOTE_STATUS_LINE
      : argv.includes('"click"') ? clickTimeout ? REMOTE_CLICK_TIMEOUT : REMOTE_CLICK_LINE : REMOTE_SEND_LINE
    return { value: { exitCode: out === REMOTE_CLICK_TIMEOUT ? 3 : 0, stdout: out ? out + '\n' : '', stderr: '', isStdoutTruncated: false, isStderrTruncated: false } }
  })
  on('process.spawn', async function* (_, e) {
    const argv = JSON.stringify(e)
    seen.spawned.push(argv)
    if (argv.includes('booster.py') && argv.includes('"launch"')) yield { stream: 'stdout' as const, text: LAUNCH_LINES }
    if (argv.includes('stprobe.py') && argv.includes('"run"') && argv.includes('"--midi","9"')) {
      yield { stream: 'stdout' as const, text: PROBE_CRASH_OUT }
      yield { stream: 'stderr' as const, text: PROBE_CRASH_ERR }
      return { value: { code: 1, signal: null } }
    }
    if (argv.includes('stprobe.py') && argv.includes('"run"') && argv.includes('"--rom"')) {
      const gone = argv.includes('"--midi","7"')
      yield { stream: 'stdout' as const, text: gone ? PROBE_ROM_GONE_LINES : PROBE_ROM_LINES }
      return { value: { code: gone ? 6 : 0, signal: null } }
    }
    if (argv.includes('stprobe.py') && argv.includes('"run"')) yield { stream: 'stdout' as const, text: PROBE_RUN_LINES }
    return { value: { code: 0, signal: null } }
  })
  return seen
}

const START = { cwd: '/', surface: 'terminal', isInteractive: true } as const

test('the Floppies view shows the drive, its media and the images the workers reported', async ($, on) => {
  engine(on)
  await $.session.start(START)
  const ran = await $.command.run({ command: 'atari', args: 'usb probe', ...TYPED })
  expect(ran.text).toMatch(/USB drive TEAC USB UF000x on \/dev\/sdc: 2HD 1440 KiB/)
  expect((await $.command.run({ command: 'atari', args: 'img shelf', ...TYPED })).text).toMatch(/\/home\/user\/atari-st\/floppies: 2 images/)
  expect((await $.command.run({ command: 'atari', args: 'view floppies', ...TYPED })).text).toBe('pane view: floppies')

  for (const surface of ['terminal', 'desktop'] as const) {
    const ui = await $.ui.mount({ ...PANE, surface })
    expect((await ui.find({ type: 'Text', text: /USB UF000x/ }))?.text).toMatch(/TEAC USB UF000x/)
    expect((await ui.find({ type: 'Text', text: /2HD 1440 KiB/ }))?.text).toMatch(/2HD 1440 KiB.*formatted, writable/)
    expect((await ui.find({ type: 'Text', text: /RAMTOS14\.ST/ }))?.text).toMatch(/80x2x9/)
    expect(await ui.find({ type: 'Text', text: /reachable through the DevOps runner/ })).toBeDefined()
    await ui.unmount()
  }
})

test('with DevOps running, cart status reports it and the Card view lists D:', async ($, on) => {
  engine(on, 'devops')
  await $.session.start(START)
  const ran = await $.command.run({ command: 'atari', args: 'cart status', ...TYPED })
  expect(ran.text).toMatch(/cartridge 192\.0\.2\.10: devops v1\.1\.0/)
  expect(ran.text).toMatch(/DevOps v1\.1\.0 at 192\.0\.2\.10, up 30:47; card EXFAT .* runner active/)
  await $.command.run({ command: 'atari', args: 'view card', ...TYPED })

  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /DevOps v1\.1\.0/ }))?.text).toMatch(/card folder \+ runner/)
  expect((await ui.find({ type: 'Text', text: /GEMDRIVE folder/ }))?.text).toMatch(/3 entries/)
  expect(await ui.find({ type: 'Text', text: /STUDIO\.INF/ })).toBeDefined()
  await ui.unmount()
})

test('with the File Manager running, cart status names the way back to Booster', async ($, on) => {
  engine(on, 'files')
  await $.session.start(START)
  const ran = await $.command.run({ command: 'atari', args: 'cart', ...TYPED })
  expect(ran.text).toMatch(/cartridge 192\.0\.2\.10: files: File and Download manager/)
  expect(ran.text).toMatch(/Back to Booster: \/atari cart back/)

  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })
  expect((await ui.find({ type: 'Text', text: /File Manager/ }))?.text).toMatch(/k returns to Booster/)
  await ui.unmount()
})

test('at Booster, cart status lists the apps, and cart devops launches DevOps', async ($, on) => {
  const seen = engine(on, 'booster')
  await $.session.start(START)
  const ran = await $.command.run({ command: 'atari', args: 'cart status', ...TYPED })
  expect(ran.text).toMatch(/cartridge 192\.0\.2\.10: booster v2\.4\.2/)
  expect(ran.text).toMatch(/Multidrive emulator +v1\.2\.0/)
  expect(ran.text).toMatch(/Launch: \/atari cart launch devops \| files \| studio/)

  let ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /Booster v2\.4\.2/ }))?.text).toMatch(/no app running: d DevOps, f File Manager, e studio mode/)
  await ui.unmount()

  const launched = await $.command.run({ command: 'atari', args: 'cart devops', ...TYPED })
  expect(launched.text).toMatch(/Booster accepted the launch of DevOps toolkit \(http 200\)/)
  expect(seen.spawned.length).toBe(1)
  expect(seen.spawned[0]).toMatch(/booster\.py.*--host.*sidecart\.local.*launch.*devops.*--wait/)

  ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /DevOps v1\.1\.0/ }))?.text).toMatch(/card folder \+ runner/)
  await ui.unmount()
})

test('with nothing answering, cart status says offline and how Booster is reached', async ($, on) => {
  engine(on, 'offline')
  await $.session.start(START)
  const ran = await $.command.run({ command: 'atari', args: 'cart status', ...TYPED })
  expect(ran.text).toMatch(/cartridge 192\.0\.2\.10: offline: no network app answering/)
  expect(ran.text).toMatch(/press X on the ST/)

  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await ui.find({ type: 'Text', text: /X on a setup screen reaches Booster/ })).toBeDefined()
  await ui.unmount()
})

test('menu show lists the STUDIO entries and the Studio view shows them', async ($, on) => {
  engine(on)
  await $.session.start(START)
  const ran = await $.command.run({ command: 'atari', args: 'menu show', ...TYPED })
  expect(ran.text).toMatch(/STUDIO menu .*3 of 9 entries, entry 1 starts after 10 s; card copy not compared/)
  expect(ran.text).toMatch(/1 {2}Cubase Lite +D:\\CUBLITE\\CB_LITE\.PRG/)

  for (const surface of ['terminal', 'desktop'] as const) {
    const ui = await $.ui.mount({ ...PANE, surface })
    expect(await ui.find({ type: 'Text', text: /3 of 9 entries/ })).toBeDefined()
    expect((await ui.find({ type: 'Text', text: /D-20 Editor/ }))?.text).toMatch(/D10_EDIT\.PRG/)
    await ui.unmount()
  }
})

test('nothing destructive runs without a yes: the command and the tool both refuse and start no process', async ($, on) => {
  const seen = engine(on)
  await $.session.start(START)
  await $.command.run({ command: 'atari', args: 'status', ...TYPED })
  const before = seen.ran.length

  const usb = await $.command.run({ command: 'atari', args: 'usb write /home/user/atari-st/floppies/STUDIO.ST', ...TYPED })
  expect(usb.text).toMatch(/replaces everything on the disk in the USB drive\. Nothing was done/)
  const st = await $.command.run({ command: 'atari', args: 'st write /home/user/atari-st/floppies/STUDIO.ST --format', ...TYPED })
  expect(st.text).toMatch(/replaces everything on the floppy in the Atari's drive A:\. Nothing was done/)
  const gated = [
    { action: 'st_reset' }, { action: 'cart_reboot' }, { action: 'card_rm', remote: '/STUDIO.INF' }, { action: 'usb_write', image: '/x.img' },
    { action: 'cart_update', app: 'devops' }, { action: 'cart_delete', app: 'devops' }, { action: 'img_rm', image: '/x.st', inner: '/A.PRG' },
  ]
  for (const input of gated) {
    const res = await $.tool.call({ tool: TOOL, ...input })
    expect(String(res.result)).toMatch(/Nothing was done\. Repeat it with --yes/)
  }
  const missing = await $.tool.call({ tool: TOOL, action: 'st_write', confirm: true })
  expect(String(missing.result)).toMatch(/\/atari st write needs image/)

  expect(seen.spawned.length).toBe(0)
  expect(seen.ran.slice(before).filter(a => /"write"|"reset"|"reboot"|"rm"|"update"|"delete"/.test(a)).length).toBe(0)
})

test('a confirmed card rm, card rmdir or st reset hands the yes to the worker, which refuses without it', async ($, on) => {
  const seen = engine(on)
  await $.session.start(START)
  await $.command.run({ command: 'atari', args: 'status', ...TYPED })
  for (const [input, words] of [
    [{ action: 'card_rm', remote: '/STUDIO.INF' }, '"rm","/STUDIO.INF","--yes"'],
    [{ action: 'card_rmdir', remote: '/OLD' }, '"rmdir","/OLD","--yes"'],
    [{ action: 'st_reset' }, '"reset","--yes"'],
  ] as const) {
    await $.tool.call({ tool: TOOL, ...input, confirm: true })
    expect(seen.ran.some(a => a.includes(words))).toBe(true)
  }
})

test('st run refuses a path that starts with "-", so a path value is never read as the yes or another option', async ($, on) => {
  const seen = engine(on)
  await $.session.start(START)
  await $.command.run({ command: 'atari', args: 'status', ...TYPED })
  const before = seen.spawned.length
  for (const path of ['--yes', ' --timeout', '-x']) {
    const res = await $.tool.call({ tool: TOOL, action: 'st_run', path, cmdline: '/TOOLS/STWRITE.TOS' })
    expect(String(res.result)).toMatch(/cannot start with '-'/)
  }
  expect(seen.spawned.slice(before).filter(a => a.includes('sidecart.py')).length).toBe(0)
})

test('a confirmed delete or update hands its yes to the worker, which refuses without one', async ($, on) => {
  const seen = engine(on)
  await $.session.start(START)
  await $.command.run({ command: 'atari', args: 'status', ...TYPED })
  const ran = seen.ran.length, spawned = seen.spawned.length
  await $.tool.call({ tool: TOOL, action: 'fm_rm', remote: '/devops/OLD', recursive: true, confirm: true })
  await $.tool.call({ tool: TOOL, action: 'fm_imgrm', image: '/devops/W.st.rw', inner: '/A.PRG', confirm: true })
  await $.tool.call({ tool: TOOL, action: 'cart_update', app: 'devops', confirm: true })
  const argvs = [...seen.ran.slice(ran), ...seen.spawned.slice(spawned)]
  expect(argvs.some(a => a.includes('files.py') && a.includes('"rm","/devops/OLD","--recursive","--yes"'))).toBe(true)
  expect(argvs.some(a => a.includes('files.py') && a.includes('"imgrm","/devops/W.st.rw","/A.PRG","--yes"'))).toBe(true)
  expect(argvs.some(a => a.includes('booster.py') && a.includes('"update","devops","--yes"'))).toBe(true)
})

test('st run of the floppy writer and probe run --rom need a yes as well, and run once given one', async ($, on) => {
  const seen = engine(on)
  await $.session.start(START)
  await $.command.run({ command: 'atari', args: 'status', ...TYPED })
  const before = seen.spawned.length

  // every spelling the runner normalises to STWRITE (sidecart.norm_path drops empty and '.' segments)
  for (const path of ['/TOOLS/STWRITE.TOS', '\\tools\\stwrite.tos', 'D:\\TOOLS\\StWrite.Tos', '/TOOLS/STWRITE.TOS/', 'TOOLS/./STWRITE.TOS/.', ' D:\\TOOLS\\STWRITE.TOS\\ ']) {
    const res = await $.tool.call({ tool: TOOL, action: 'st_run', path, cmdline: 'A:\\X.ST' })
    expect(String(res.result)).toMatch(/writes over the floppy in the Atari's drive A:\. Nothing was done\. Repeat it with --yes/)
  }
  const typed = (await $.command.run({ command: 'atari', args: 'st run /TOOLS/STWRITE.TOS X.ST', ...TYPED })).text ?? ''
  expect(typed).toMatch(/Nothing was done/)
  const rom = await $.tool.call({ tool: TOOL, action: 'probe_run', rom: true })
  expect(String(rom.result)).toMatch(/restarts the ST when STPROBE is done.*Nothing was done/)
  const romTyped = (await $.command.run({ command: 'atari', args: 'probe run --rom', ...TYPED })).text ?? ''
  expect(romTyped).toMatch(/Nothing was done/)
  expect(seen.spawned.length).toBe(before)

  // other programs and the default probe stay ungated
  await $.tool.call({ tool: TOOL, action: 'st_run', path: '/TOOLS/BOARDPRB.TOS' })
  expect(seen.spawned.slice(before).some(a => a.includes('"exec","/TOOLS/BOARDPRB.TOS"'))).toBe(true)
  // with a yes, the writer runs
  await $.tool.call({ tool: TOOL, action: 'st_run', path: '/TOOLS/STWRITE.TOS', cmdline: 'A:\\X.ST', confirm: true })
  // the yes reaches the worker, which checks the name again on the path the runner gets
  expect(seen.spawned.slice(before).some(a => a.includes('"exec","--yes","/TOOLS/STWRITE.TOS"'))).toBe(true)
})

test('img rm and img add hand the yes to stdisk.py, which checks it again; add without one passes none', async ($, on) => {
  const seen = engine(on)
  await $.session.start(START)
  const stdisk = () => seen.ran.filter(a => a.includes('stdisk.py'))
  await $.tool.call({ tool: TOOL, action: 'img_rm', image: '/x.st', inner: '/A.PRG', confirm: true })
  expect(stdisk().pop()).toMatch(/"rm","\/x\.st","\/A\.PRG","--yes"\]/)
  await $.command.run({ command: 'atari', args: 'img add /x.st /tmp/A.PRG /tmp/B.PRG --to /AUTO', ...TYPED })
  expect(stdisk().pop()).toMatch(/"add","\/x\.st","\/tmp\/A\.PRG","\/tmp\/B\.PRG","--to","\/AUTO"\]/)
  await $.command.run({ command: 'atari', args: 'img add /x.st /tmp/A.PRG --yes', ...TYPED })
  expect(stdisk().pop()).toMatch(/"add","\/x\.st","\/tmp\/A\.PRG","--yes"\]/)
})

test('help covers every group, and neither help nor the rig card names a synth that is not here', async ($, on) => {
  engine(on)
  await $.session.start(START)
  const help = (await $.command.run({ command: 'atari', args: 'help', ...TYPED })).text ?? ''
  for (const verb of ['cart launch', 'card sync', 'fm mkst', 'st write', 'st image', 'usb verify', 'img st2msa', 'menu push', 'studio build', 'lib titles', 'midi ports', 'emu start', 'emu display']) {
    expect(help).toContain(`/atari ${verb}`)
  }
  const rig = (await $.command.run({ command: 'atari', args: 'rig', ...TYPED })).text ?? ''
  expect(rig).toContain('Roland D-20')
  expect(rig).toContain('Roland Juno-60 (MIDI adapter)')
  for (const text of [help, rig]) {
    expect(text).not.toContain('D-110')
    expect(text).not.toContain('MT-32')
  }
  const usb = await $.tool.call({ tool: TOOL, action: 'help', group: 'usb' })
  expect(String(usb.result)).toContain('/atari usb probe')
  expect(String(usb.result)).not.toContain('/atari cart launch')
})

test('the Rig view names what the library holds for the D-20 and the Juno-60; a view button switches the page', async ($, on) => {
  engine(on)
  await $.session.start(START)
  const lib = await $.command.run({ command: 'atari', args: 'lib status', ...TYPED })
  expect(lib.text).toMatch(/library \/home\/user\/atari-st\/software: 72 titles, 2733 files, 34\.8 MB; 3 more held back/)
  const juno = await $.command.run({ command: 'atari', args: 'lib titles juno', ...TYPED })
  expect(juno.text).toMatch(/2 titles for "juno"/)
  expect((await $.command.run({ command: 'atari', args: 'view rig', ...TYPED })).text).toBe('pane view: rig')

  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await ui.find({ type: 'Text', text: /Roland Juno-60 \(MIDI adapter\)/ })).toBeDefined()
  expect((await ui.find({ type: 'Text', text: /Pulsar 2\.15/ }))?.text).toMatch(/in the library for it: MIDI Arpeggiator 3\.0 \(Electronic Cow\), Pulsar 2\.15/)
  expect((await ui.find({ type: 'Text', text: /Explorer 32/ }))?.text).toMatch(/Caged Artist D-10\/D-20 editor, Explorer 32 v2\.04 \(shareware\), Dump It!/)
  await ui.press({ key: 'view-library' })
  expect((await ui.find({ type: 'Text', text: /Music software/ }))?.text).toMatch(/72 titles, 2733 files, 34\.8 MB/)
  await ui.unmount()
})

test('with no option and no settings file, the defaults stand: sidecart.local, ~/atari-st, the workers shipped with the mod', async ($, on) => {
  const seen = engine(on, 'booster')
  await $.session.start(START)
  const status = await $.command.run({ command: 'atari', args: 'status', ...TYPED })
  expect(status.text).toMatch(/settings \(defaults\): cartridge sidecart\.local, data folder \/home\/user\/atari-st, library \/home\/user\/atari-st\/software, workers \/\S+\/scripts$/m)
  await $.command.run({ command: 'atari', args: 'img shelf', ...TYPED })
  const shelf = seen.ran.filter(a => a.includes('stdisk.py')).pop() ?? ''
  expect(shelf).toContain('/home/user/atari-st/floppies')
  expect(shelf).toContain('"ATARI_HOME":"/home/user/atari-st"')
  const detect = seen.ran.find(a => a.includes('card.py') && a.includes('"detect"')) ?? ''
  expect(detect).toContain('"--host","sidecart.local"')
})

test('an option wins over the settings file, and the settings file over the defaults', { options: { host: '192.0.2.77' } }, async ($, on) => {
  const file = '# this machine\nSIDECART_HOST=192.0.2.99\nATARI_HOME=/srv/atari/\nATARI_WORKERS="/opt/atari/scripts"\n\nnot a setting\n'
  const seen = engine(on, 'booster', file)
  await $.session.start(START)
  const status = await $.command.run({ command: 'atari', args: 'status', ...TYPED })
  expect(status.text).toMatch(/settings \(options and settings file\): cartridge 192\.0\.2\.77, data folder \/srv\/atari, library \/srv\/atari\/software, workers \/opt\/atari\/scripts$/m)
  await $.command.run({ command: 'atari', args: 'img shelf', ...TYPED })
  const shelf = seen.ran.filter(a => a.includes('stdisk.py')).pop() ?? ''
  expect(shelf).toContain('/opt/atari/scripts/stdisk.py')
  expect(shelf).toContain('/srv/atari/floppies')
  expect(shelf).toContain('"ATARI_HOME":"/srv/atari"')
  expect(shelf).toContain('"ATARI_LIBRARY":"/srv/atari/software"')
  const detect = seen.ran.find(a => a.includes('card.py') && a.includes('"detect"')) ?? ''
  expect(detect).toContain('"--host","192.0.2.77"')
  expect(detect).toContain('"SIDECART_HOST":"192.0.2.77"')
})

test('probe list, show and diff read the stored reports; probe run is a job whose flags reach the worker', async ($, on) => {
  const seen = engine(on)
  // the startup's own workers run in the background, so look for the last stprobe.py call, not the last call
  const lastProbe = (calls: string[]) => [...calls].reverse().find(a => a.includes('stprobe.py')) ?? ''
  await $.session.start(START)
  const list = (await $.command.run({ command: 'atari', args: 'probe', ...TYPED })).text ?? ''
  expect(list).toMatch(/20261123-130013\s+hatari-tos100\s+intact\s+ROM \$0100\s+OS \$0100\s+top of RAM \$00100000\s+129 keys/)
  expect(list).toMatch(/2 report\(s\) in \/home\/user\/atari-st\/probes/)
  expect((await $.command.run({ command: 'atari', args: 'probe show hatari-tos100', ...TYPED })).text).toMatch(/TOS 1\.00 of 1985-11-20/)
  expect(lastProbe(seen.ran)).toMatch(/stprobe\.py","--host","[^"]+","show","hatari-tos100"\]/)
  expect((await $.command.run({ command: 'atari', args: 'probe diff hatari-tos104 hatari-tos100 --all', ...TYPED })).text).toMatch(/43 difference\(s\)/)
  expect(lastProbe(seen.ran)).toMatch(/"diff","hatari-tos104","hatari-tos100","--all"\]/)
  // the tool with only the second report: the first defaults to the one before the latest
  await $.tool.call({ tool: TOOL, action: 'probe_diff', other: 'hatari-tos100' })
  expect(lastProbe(seen.ran)).toMatch(/"diff","-2","hatari-tos100"\]/)

  const run = (await $.command.run({ command: 'atari', args: 'probe run --level 1 --midi 5 --screenshot', ...TYPED })).text ?? ''
  expect(lastProbe(seen.spawned)).toMatch(/stprobe\.py","--host","[^"]+","run","--level","1","--midi","5","--screenshot"\]/)
  expect(run).toMatch(/report stored: \/home\/user\/atari-st\/probes\/20261123-140000-runner\.json \(144 keys from runner via file\)/)
  expect(run).toMatch(/from runner \(format 1, level 1, intact\)/)
  expect(run).toContain('the ST after its report: report.done 3037, file.start 3037, file.done 3037')
})

test('probe run --rom reaches the worker, and the ST\'s restart is told in words', async ($, on) => {
  const seen = engine(on)
  const lastProbe = (calls: string[]) => [...calls].reverse().find(a => a.includes('stprobe.py')) ?? ''
  await $.session.start(START)
  const run = (await $.command.run({ command: 'atari', args: 'probe run --rom --level 1 --yes', ...TYPED })).text ?? ''
  expect(lastProbe(seen.spawned)).toMatch(/stprobe\.py","--host","[^"]+","run","--level","1","--midi","2","--rom"\]/)
  expect(run).toContain('the ST restarted and answers again after 34.5 s (OS header $FC0000)')
  expect(run).toContain('123 keys from runner via debug')
  // the tool takes the same switch
  await $.tool.call({ tool: TOOL, action: 'probe_run', rom: true, seconds: 7, confirm: true })
  expect(lastProbe(seen.spawned)).toMatch(/"run","--level","2","--midi","7","--rom"\]/)
  const gone = (await $.command.run({ command: 'atari', args: 'probe run --rom --midi 7 --yes', ...TYPED })).text ?? ''
  expect(gone).toContain('the ST restarted and has not answered since')
  expect(gone).toContain('did not come back within 120 s')
})

test('a job whose worker dies names its run log and ends with the exception, not the head of the traceback', async ($, on) => {
  engine(on)
  await $.session.start(START)
  const out = (await $.command.run({ command: 'atari', args: 'probe run --midi 9', ...TYPED })).text ?? ''
  expect(out).toContain('run log: /home/user/atari-st/probes/logs/20261123-140000-run.jsonl')
  expect(out).toMatch(/exit 1: [^]*sidecart\.ApiError: 504 gateway_timeout: Runner did not respond within 10 s/)
})

test('rc_click and /atari rc click pass coordinates and the button to remote.py', async ($, on) => {
  const seen = engine(on)
  await $.session.start(START)
  await $.tool.call({ tool: TOOL, action: 'rc_click', x: 10, y: 20, button: 'left' })
  const remoteCalls = () => seen.ran.filter(a => a.includes('remote.py'))
  expect(remoteCalls().pop()).toMatch(/remote\.py","--host","sidecart\.local","click","10","20","--button","left"\]/)
  await $.command.run({ command: 'atari', args: 'rc click 0 20 --button right', ...TYPED })
  expect(remoteCalls().pop()).toMatch(/"click","0","20","--button","right"\]/)
})

test('rc_type refuses empty text before calling remote.py', async ($, on) => {
  const seen = engine(on)
  await $.session.start(START)
  const result = await $.tool.call({ tool: TOOL, action: 'rc_type', text: '' })
  expect(String(result.result)).toMatch(/\/atari rc type needs text/)
  expect(seen.ran.some(a => a.includes('remote.py'))).toBe(false)
})

test('the remote tool rejects invalid coordinates, keys, modifiers, buttons and batches', async ($, on) => {
  const seen = engine(on)
  await $.session.start(START)
  const invalid = [
    [{ action: 'rc_move', x: -1, y: 0 }, /non-negative integer/],
    [{ action: 'rc_drag', x: 0, y: 1, x2: 2, y2: 1.5 }, /non-negative integer/],
    [{ action: 'rc_key', scancode: '0x01', edge: 'down' }, /hex digits/],
    [{ action: 'rc_key', scancode: '1E', edge: 'hold' }, /down or up/],
    [{ action: 'rc_tap', scancode: '1E', mods: 'sx' }, /letters s, c and a/],
    [{ action: 'rc_click', x: 10, y: 20, button: 'middle' }, /left or right/],
    [{ action: 'rc_batch', commands: [] }, /needs commands/],
    [{ action: 'rc_batch', commands: ['hello\nshot'] }, /one non-empty line/],
  ] as const
  for (const [input, message] of invalid) {
    expect(String((await $.tool.call({ tool: TOOL, ...input })).result)).toMatch(message)
  }
  expect(seen.ran.some(a => a.includes('remote.py'))).toBe(false)
})

test('remote keys, text, mouse and batch arguments reach the worker as separate words', async ($, on) => {
  const seen = engine(on)
  await $.session.start(START)
  const calls = [
    [{ action: 'rc_key', scancode: 'e', edge: 'down' }, ['key', '0E', 'd']],
    [{ action: 'rc_key', scancode: '1E', edge: 'up' }, ['key', '1E', 'u']],
    [{ action: 'rc_tap', scancode: '1e', mods: 'sc' }, ['tap', '1E', 'sc']],
    [{ action: 'rc_type', text: 'Hello  ST!' }, ['type', 'Hello  ST!']],
    [{ action: 'rc_move', x: 0, y: 3 }, ['move', '0', '3']],
    [{ action: 'rc_dclick', x: 8, y: 9 }, ['dclick', '8', '9']],
    [{ action: 'rc_drag', x: 1, y: 2, x2: 3, y2: 4 }, ['drag', '1', '2', '3', '4']],
    [{ action: 'rc_batch', commands: ['hello', 'tap 1E'] }, ['send', 'hello', 'tap 1E']],
  ] as const
  const lastRemote = () => seen.ran.filter(a => a.includes('remote.py')).pop()
  for (const [input, args] of calls) {
    await $.tool.call({ tool: TOOL, ...input })
    expect(lastRemote()).toContain(JSON.stringify(args).slice(1))
  }
  await $.command.run({ command: 'atari', args: 'rc batch hello "tap 1E"', ...TYPED })
  expect(lastRemote()).toContain('"send","hello","tap 1E"]')
})

test('rc_shot returns the PNG path from remote.py', async ($, on) => {
  const seen = engine(on)
  await $.session.start(START)
  const result = await $.tool.call({ tool: TOOL, action: 'rc_shot', out: REMOTE_PNG })
  expect(String(result.result)).toContain(REMOTE_PNG)
  expect(seen.ran.some(a => a.includes(`"shot","--out","${REMOTE_PNG}"`))).toBe(true)
})

test('the Remote pane shows the latest ACK and keeps the last screenshot path', async ($, on) => {
  const seen = engine(on)
  await $.session.start(START)
  await $.tool.call({ tool: TOOL, action: 'rc_shot' })
  const status = await $.command.run({ command: 'atari', args: 'rc status', ...TYPED })
  expect(seen.ran.some(a => a.includes('remote.py') && a.includes('"status"]'))).toBe(true)
  expect(status.text).toContain('REMOTE 1 rom=d331af30 inject=rom')

  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /^Remote$/ }))?.text).toBe('Remote')
  expect((await ui.find({ type: 'Text', text: /ACK/ }))?.text).toMatch(/ACK 0000abcd 9 ok.*10, 20.*rez 0/)
  expect((await ui.find({ type: 'Text', text: /shot\.png/ }))?.text).toContain(REMOTE_PNG)
  await ui.unmount()
})

test('the Remote pane replaces the previous ACK with the click coordinates', async ($, on) => {
  engine(on)
  await $.session.start(START)
  await $.tool.call({ tool: TOOL, action: 'rc_shot' })
  await $.tool.call({ tool: TOOL, action: 'rc_click', x: 83, y: 106 })
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /ACK/ }))?.text).toMatch(/ACK 0000abcd 10 ok.*83, 106.*rez 0/)
  await ui.unmount()
})

test('a remote click timeout describes the last ACK without reporting success', async ($, on) => {
  engine(on, 'devops', undefined, true)
  await $.session.start(START)
  const result = await $.command.run({ command: 'atari', args: 'rc click 83 106', ...TYPED })
  expect(result.text).toContain('remote click failed: timeout')
  expect(result.text).toContain('last seen: ACK 0000abcd 7 ok, mouse 10, 20, rez 0')
})

test('on target st, the default, the first line names no target and the cartridge buttons reach the configured cartridge; target emu needs an emulated one', { options: { host: '192.0.2.77' } }, async ($, on) => {
  const seen = engine(on, 'devops')
  await $.session.start(START)
  expect((await $.command.run({ command: 'atari', args: 'target emu', ...TYPED })).text).toMatch(/^target emu refused: no emulator is running/)
  expect((await $.command.run({ command: 'atari', args: 'target st', ...TYPED })).text).toMatch(/^target st: cart, card, st and rc reach the real cartridge at 192\.0\.2\.77/)
  await $.command.run({ command: 'atari', args: 'view card', ...TYPED })
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const tree = (await ui.drawn()) as unknown as { children?: unknown[] }
  expect(JSON.stringify(tree.children?.[0] ?? null)).toMatch(/ATARI 1040ST/)
  expect(JSON.stringify(tree.children?.[0] ?? null)).not.toMatch(/target/)
  const from = seen.ran.length
  for (const key of ['cart', 'ls-root', 'apps']) await ui.press({ key })
  const done = () => seen.ran.slice(from).filter(a => a.includes('"--host"'))
  for (let t = 0; t < 300 && !(done().some(a => a.includes('"ls"')) && done().some(a => a.includes('"apps"'))); t++) await new Promise<void>(r => setTimeout(r, 10))
  await ui.unmount()
  expect(done().length).toBeGreaterThan(2)
  for (const a of done()) {
    expect(a).toContain('"--host","192.0.2.77"')
    expect(a).toContain('"SIDECART_HOST":"192.0.2.77"')
  }
})

// Roland VS-1680: a library whose titles say whether they follow its clock (library.py status title events: vs, vs_basis),
// and a STUDIO menu over them: one that follows with song position, one clock only, one that does not, one not in the library
// (Cubase Lite, whose result is a constant), and one on A:.
const vsTitle = (dir: string, name: string, program: string, vs: string, basis: string) =>
  JSON.stringify({ ev: 'title', category: 'SEQ', dir, title: name, licence: 'free', rig: 'any', screen: '', program, vs, vs_basis: basis })
const VS_LIBRARY = [
  JSON.stringify({ ev: 'shelf', root: '/home/user/atari-st/software', titles: 4, files: 40, bytes: 4000, categories: [], held: [] }),
  vsTitle('MTPRO', 'Master Tracks Pro 3.6', 'D:\\SOFTWARE\\SEQ\\MTPRO\\MTPRO.PRG', 'spp', 'hatari'),
  vsTitle('SWEET16', 'Sweet Sixteen', 'D:\\SOFTWARE\\SEQ\\SWEET16\\SWEET16.PRG', 'clock', 'docs'),
  vsTitle('CHAOS', 'Chaos Seq', 'D:\\SOFTWARE\\SEQ\\CHAOS\\CHAOS.PRG', 'no', 'docs'),
  vsTitle('UNSURE', 'Unsure Seq', 'D:\\SOFTWARE\\SEQ\\UNSURE\\UNSURE.PRG', '', ''),
].join('\n')
const VS_MENU = JSON.stringify({
  ev: 'menu', file: '/x/STUDIO.INF', remote: '/STUDIO.INF', wait: 10, source: 'local',
  entries: [
    { n: 1, label: 'Cubase Lite', path: 'D:\\CUBLITE\\CB_LITE.PRG' },
    { n: 2, label: 'Master Tracks', path: 'D:\\SOFTWARE\\SEQ\\MTPRO\\mtpro.prg' },
    { n: 3, label: 'Sweet 16', path: 'D:\\SOFTWARE\\SEQ\\SWEET16\\SWEET16.PRG' },
    { n: 4, label: 'Chaos', path: 'D:\\SOFTWARE\\SEQ\\CHAOS\\CHAOS.PRG' },
    { n: 5, label: 'MIDI Spy', path: 'A:\\SPY.PRG' },
  ],
  card_same: null, card_error: null,
})
const VS_LINES = { library: VS_LIBRARY, menu: VS_MENU }

test('the VS-1680 is a rig card with its wiring, settings and what was not tried', async ($, on) => {
  engine(on)
  await $.session.start(START)
  const rig = (await $.command.run({ command: 'atari', args: 'rig', ...TYPED })).text ?? ''
  expect(rig).toContain('Roland VS-1680')
  expect(rig).toContain('VS OUT to ST IN, ST OUT to VS IN')
  expect(rig).toContain('MIDI Thru = Out')
  expect(rig).toContain('Song Position Pointer')
  expect(rig).toMatch(/No sequencer of the library was tried against the real VS-1680/)
  // what VS Studio did on the real rig, and what was not tried there
  expect(rig).toMatch(/VS Studio \(VSTUDIO\.PRG, the VS view\) controls it from the ST over MMC, CCs and SysEx/)
  expect(rig).toMatch(/Not tried there yet: recording a take, tracks 9-16 and inputs, a long session/)
  expect(rig).not.toContain('\u2014')
  expect(rig.indexOf('Roland VS-1680')).toBeGreaterThan(rig.indexOf('Juno-60'))
})

test('the Rig view lists the titles that follow the VS-1680 with their basis, and says what Cubase Lite is known to do', async ($, on) => {
  engine(on, 'devops', undefined, false, VS_LINES)
  await $.session.start(START)
  await $.command.run({ command: 'atari', args: 'lib status', ...TYPED })
  await $.command.run({ command: 'atari', args: 'view rig', ...TYPED })
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const card = (await ui.find({ type: 'Text', text: /follow it in the library/ }))?.text ?? ''
  expect(card).toContain('Master Tracks Pro 3.6: follows clock and song position (Hatari)')
  expect(card).toContain('Sweet Sixteen: follows clock (starts from the top after a locate) (docs)')
  expect(card).not.toContain('Chaos Seq')
  expect(card).not.toContain('Unsure Seq')
  expect((await ui.find({ type: 'Text', text: /Cubase Lite: not known/ }))?.text).toMatch(/not known \(no check has been made\)/)
  await ui.unmount()
})

test('the Rig view says nothing is marked when no title follows the VS-1680', async ($, on) => {
  engine(on)
  await $.session.start(START)
  await $.command.run({ command: 'atari', args: 'lib status', ...TYPED })
  await $.command.run({ command: 'atari', args: 'view rig', ...TYPED })
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /follow it in the library/ }))?.text).toMatch(/follow it in the library: nothing marked yet/)
  await ui.unmount()
})

test('the Studio line names the menu entries that follow the VS-1680 and ignores entries outside the library (Cubase Lite, A:)', async ($, on) => {
  engine(on, 'devops', undefined, false, VS_LINES)
  await $.session.start(START)
  await $.command.run({ command: 'atari', args: 'menu show', ...TYPED })
  await $.command.run({ command: 'atari', args: 'lib status', ...TYPED })
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const line = (await ui.find({ type: 'Text', text: /VS-1680/ }))?.text ?? ''
  expect(line).toContain('2 Master Tracks (song position)')
  expect(line).toContain('3 Sweet 16 (clock only)')
  for (const not of ['Cubase Lite', 'Chaos', 'MIDI Spy']) expect(line).not.toContain(not)
  await ui.unmount()
})

test('while the shelf is unread the Studio line says how to read it and never that none follow', async ($, on) => {
  // a library worker that answers nothing leaves the shelf unread
  engine(on, 'devops', undefined, false, { menu: VS_MENU, library: '' })
  await $.session.start(START)
  await $.command.run({ command: 'atari', args: 'menu show', ...TYPED })
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const line = (await ui.find({ type: 'Text', text: /VS-1680/ }))?.text ?? ''
  expect(line).toMatch(/read the library \(h in Library\) to see which entries follow the VS-1680/)
  expect(line).not.toMatch(/no menu entry/)
  await ui.unmount()
})

test('the Studio line says no entry follows the VS-1680 when the shelf is read and none matches', async ($, on) => {
  engine(on)
  await $.session.start(START)
  await $.command.run({ command: 'atari', args: 'menu show', ...TYPED })
  await $.command.run({ command: 'atari', args: 'lib status', ...TYPED })
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /VS-1680/ }))?.text).toMatch(/no menu entry is marked to follow the VS-1680/)
  await ui.unmount()
})

test('lib titles vs lists the titles that follow the VS-1680; spp and clock pick the kind; no and empty never match', async ($, on) => {
  engine(on, 'devops', undefined, false, VS_LINES)
  await $.session.start(START)
  const vs = (await $.command.run({ command: 'atari', args: 'lib titles vs', ...TYPED })).text ?? ''
  expect(vs).toMatch(/2 titles for "vs"/)
  expect(vs).toContain('Master Tracks Pro 3.6')
  expect(vs).toContain('Sweet Sixteen')
  expect(vs).not.toContain('Chaos Seq')
  expect(vs).not.toContain('Unsure Seq')
  const spp = (await $.command.run({ command: 'atari', args: 'lib titles spp', ...TYPED })).text ?? ''
  expect(spp).toMatch(/1 titles for "spp"/)
  expect(spp).toContain('Master Tracks Pro 3.6')
  expect(spp).not.toContain('Sweet Sixteen')
  const clock = (await $.command.run({ command: 'atari', args: 'lib titles clock', ...TYPED })).text ?? ''
  expect(clock).toContain('Sweet Sixteen')
  expect(clock).not.toContain('Master Tracks')
  expect(vs).toMatch(/Master Tracks Pro 3\.6.*song position \(Hatari\)/)
})

test('a library with no vs column at all reads as not known: no follower, no crash', async ($, on) => {
  engine(on)
  await $.session.start(START)
  expect((await $.command.run({ command: 'atari', args: 'lib titles vs', ...TYPED })).text).toMatch(/no title matches "vs"/)
})

test('Cubase Lite is named on the Studio line once its constant says it follows, and only then', () => {
  const sh = { root: '/r', titles: 0, files: 0, bytes: 0, held: 0, categories: [], d20: [], juno: [], vs: [], vsPrograms: [], at: 0 }
  const menu = { entries: [{ n: 1, label: 'Cubase Lite', path: 'D:\\CUBLITE\\CB_LITE.PRG' }] } as never
  const cub = { program: 'D:\\CUBLITE\\CB_LITE.PRG' as const, vs: '', basis: '' }
  expect(vsStudioLine(sh, menu, cub)).toBe('no menu entry is marked to follow the VS-1680')
  expect(vsStudioLine(sh, menu, { ...cub, vs: 'clock', basis: 'hatari' })).toBe('follow the VS-1680: 1 Cubase Lite (clock only)')
  expect(vsStudioLine(sh, menu, { ...cub, vs: 'no', basis: 'hatari' })).toBe('no menu entry is marked to follow the VS-1680')
  expect(vsStudioLine(null, menu, cub)).toMatch(/^read the library/)
})

test('with the shelf read but the STUDIO menu not, the Studio line says the menu is unread, never that no entry follows', async ($, on) => {
  engine(on, 'devops', undefined, false, { menu: '', library: VS_LIBRARY })
  await $.session.start(START)
  await $.command.run({ command: 'atari', args: 'lib status', ...TYPED })
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const line = (await ui.find({ type: 'Text', text: /VS-1680/ }))?.text ?? ''
  expect(line).toMatch(/STUDIO menu not read yet \(l in Studio\)/)
  expect(line).not.toMatch(/no menu entry/)
  await ui.unmount()
  const sh = { root: '/r', titles: 0, files: 0, bytes: 0, held: 0, categories: [], d20: [], juno: [], vs: [], vsPrograms: [], at: 0 }
  expect(vsStudioLine(sh, null, { program: 'D:\\CUBLITE\\CB_LITE.PRG', vs: '', basis: '' })).toMatch(/not read yet/)
})
