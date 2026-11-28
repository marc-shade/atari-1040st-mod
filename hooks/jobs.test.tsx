// Tests of the mod's job slot, its USB runner choice, launch and wrong-app reporting (gap audit 2026-11-24:
// G05, G08, G12, G23, G24, G27), against workers the test stands in for.
//
// Gaps / not covered: no test here reaches the cartridge, the ST or a floppy drive. A held child stands for a
// worker that has not ended yet; how a real child dies on `/atari stop` is the engine's, not shown here.
import type { On } from 'claude-code'
import { expect, mock, test } from 'claude-code/testing'
import type { Engine } from 'claude-code/testing'

const TYPED = { origin: { kind: 'composer' }, presentation: { isFullscreen: true, columns: 170 } } as const
const HOST = '192.0.2.10'
const TOOL = 'mcp__atari-1040st__atari'
const START = { cwd: '/', surface: 'terminal', isInteractive: true } as const

type Mode = 'devops' | 'files' | 'booster' | 'offline'

const probeLine = (rw?: boolean) => JSON.stringify({
  ev: 'probe', ok: true, dev: '/dev/sdc',
  drive: { scsi_vendor: 'TEAC', scsi_model: 'USB UF000x', vendor: '0644', product: '0000' },
  media: { media: 'formatted', label: '2HD 1440 KiB', density: 'HD', blocks: 2880, write_protect: false },
  kernel_blocks: 2880, ...(rw === undefined ? {} : { rw_access: rw }),
})
const cartridgeLine = (mode: Mode) => JSON.stringify({ ev: 'cartridge', host: HOST, mode, version: null, detail: `${mode} answers` })
const statusLine = (busy: boolean) => JSON.stringify({
  ev: 'sidecart', ok: true, host: HOST, version: 'v1.1.0', uptime_s: 60, wifi: { link_up: true },
  volume: { total_b: 1, free_b: 1, fs: 'EXFAT' }, runner: { active: true, busy, last_exit_code: null },
})

type Ran = { exitCode: number; stdout: string }
type Spawned = { lines?: string; code?: number; hold?: Promise<void> }
type Rig = {
  mode: Mode
  runnerBusy: boolean
  /** an answer for a process.run argv (JSON), or undefined for the default one */
  run?: (argv: string, first: string) => Ran | undefined
  /** what a spawned child prints, how it ends and what it waits for first */
  spawn?: (argv: string) => Spawned
  /** sees what the mod registers as its tool */
  tool?: (e: unknown) => void
}
type Seen = { ran: string[]; spawned: string[]; toasts: string[] }

function gate(): { wait: Promise<void>; open: () => void } {
  let open = () => {}
  const wait = new Promise<void>(resolve => { open = resolve })
  return { wait, open }
}

function engine(on: On, rig: Rig): Seen {
  const seen: Seen = { ran: [], spawned: [], toasts: [] }
  on('env.get', (_, e) => ({ value: e.name === 'HOME' ? '/home/user' : undefined }))
  on('fs.read', (_, e) => ({ deny: `no such file: ${e.path}` }))
  on('command.register', () => ({ value: { command: 'atari' } }))
  on('tool.register', (_, e) => { rig.tool?.(e); return { value: { tool: TOOL } } })
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('ui.status', () => ({ value: undefined }))
  on('ui.toast', (_, e) => { seen.toasts.push(JSON.stringify(e)); return { value: undefined } })
  on('ui.log', () => ({ value: undefined }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('process.run', (_, e) => {
    const argv = JSON.stringify(e)
    seen.ran.push(argv)
    const first = String((e as unknown as { argv: string[] }).argv[0])
    const own = rig.run?.(argv, first)
    let out = ''
    let code = 0
    if (own) { out = own.stdout; code = own.exitCode }
    else if (argv.includes('floppylab.py')) out = probeLine()
    else if (argv.includes('card.py')) out = argv.includes('"detect"') ? cartridgeLine(rig.mode) : JSON.stringify({ ev: 'listing', path: '/', entries: [] })
    else if (argv.includes('sidecart.py')) out = statusLine(rig.runnerBusy)
    else if (argv.includes('studio.py')) out = JSON.stringify({ ev: 'menu', file: '/x/STUDIO.INF', remote: '/STUDIO.INF', wait: 10, source: 'local', entries: [] })
    else if (argv.includes('library.py')) out = JSON.stringify({ ev: 'shelf', root: '/home/user/atari-st/software', titles: 0, files: 0, bytes: 0, categories: [], held: [] })
    else if (argv.includes('stdisk.py')) out = JSON.stringify({ ev: 'disk_shelf', folder: '/home/user/atari-st/floppies', count: 0, images: [] })
    return { value: { exitCode: code, stdout: out ? out + '\n' : '', stderr: '', isStdoutTruncated: false, isStderrTruncated: false } }
  })
  on('process.spawn', async function* (_, e) {
    const argv = JSON.stringify(e)
    seen.spawned.push(argv)
    const plan = rig.spawn?.(argv) ?? {}
    if (plan.hold) await plan.hold
    if (plan.lines) yield { stream: 'stdout' as const, text: plan.lines }
    return { value: { code: plan.code ?? 0, signal: null } }
  })
  return seen
}

const cmd = async ($: Engine, args: string) => (await $.command.run({ command: 'atari', args, ...TYPED })).text ?? ''
const count = (calls: string[], re: RegExp) => calls.filter(a => re.test(a)).length

// ---------------------------------------------------------------- G08: the one job slot

test('two disk jobs started together: one runs, the other is told the slot is taken', async ($, on) => {
  const held = gate()
  const seen = engine(on, { mode: 'devops', runnerBusy: false, spawn: argv => (argv.includes('"image"') ? { hold: held.wait } : {}) })
  await $.session.start(START)
  const [a, b] = await Promise.all([cmd($, 'usb image /home/user/atari-st/floppies/A.img'), cmd($, 'usb image /home/user/atari-st/floppies/B.img')])
  expect(count(seen.spawned, /floppylab\.py.*"image"/)).toBe(1)
  expect([a, b].filter(t => /is running; wait for it or \/atari stop first/.test(t)).length).toBe(1)
  held.open()
})

test('stop keeps the slot until the stopped child has ended; a second stop frees it at once', async ($, on) => {
  const first = gate()
  let n = 0
  const seen = engine(on, { mode: 'devops', runnerBusy: false, spawn: argv => (argv.includes('"image"') ? (n++ === 0 ? { hold: first.wait } : { hold: gate().wait }) : {}) })
  await $.session.start(START)
  expect(await cmd($, 'usb image /home/user/atari-st/floppies/A.img')).toMatch(/usb image started/)
  const stopped = await cmd($, 'stop')
  expect(stopped).toMatch(/usb image: stop requested/)
  // the child has not ended: the slot is still the stopped job's
  expect(await cmd($, 'usb image /home/user/atari-st/floppies/B.img')).toMatch(/usb image is running; wait for it/)
  expect(count(seen.spawned, /floppylab\.py.*"image"/)).toBe(1)
  // a second stop releases it without waiting
  expect(await cmd($, 'stop')).toMatch(/usb image: released without waiting/)
  expect(await cmd($, 'usb image /home/user/atari-st/floppies/C.img')).toMatch(/usb image started/)
  expect(count(seen.spawned, /floppylab\.py.*"image"/)).toBe(2)
  // the first child ends late: it must not free the job that replaced it, which has the same name
  first.open()
  expect(await cmd($, 'usb image /home/user/atari-st/floppies/D.img')).toMatch(/usb image is running; wait for it/)
  expect(count(seen.spawned, /floppylab\.py.*"image"/)).toBe(2)
  expect(await cmd($, 'status')).toMatch(/job: usb image: /)
})

test('a stopped Atari disk job holds the slot until the ST\'s runner is idle again', async ($, on) => {
  const clock = mock.clock(on)
  const child = gate()
  const rig: Rig = { mode: 'devops', runnerBusy: true, spawn: argv => (argv.includes('"image"') && argv.includes('"FIRST"') ? { hold: child.wait } : { hold: gate().wait }) }
  const seen = engine(on, rig)
  await $.session.start(START)
  expect(await cmd($, 'st image FIRST')).toMatch(/atari image started/)
  expect(await cmd($, 'stop')).toMatch(/atari image: stop requested.*runner/)
  child.open()
  await clock.settle()
  // the host side has ended, the ST still runs the program: nothing new may start on the cartridge
  expect(await cmd($, 'st image SECOND')).toMatch(/atari image.* is running; wait for it/)
  expect(await cmd($, 'menu push')).toMatch(/is running; wait for it/)
  expect(count(seen.ran, /studio\.py.*"push"/)).toBe(0)
  // the runner goes idle: the next poll frees the slot
  rig.runnerBusy = false
  await clock.advance(6000)
  expect(await cmd($, 'st image THIRD')).toMatch(/atari image started/)
  expect(count(seen.spawned, /sidecart\.py.*"image"/)).toBe(2)
})

test('menu verbs that reach the card wait for a cartridge job; edits on this host do not', async ($, on) => {
  const held = gate()
  const seen = engine(on, { mode: 'devops', runnerBusy: false, spawn: argv => (argv.includes('"image"') ? { hold: held.wait } : {}) })
  await $.session.start(START)
  expect(await cmd($, 'st image DISK')).toMatch(/atari image started/)
  for (const verb of ['menu push', 'menu pull', 'menu show --card']) expect(await cmd($, verb)).toMatch(/atari image is running; wait for it/)
  expect(count(seen.ran, /studio\.py.*("push"|"pull"|"--card")/)).toBe(0)
  await cmd($, 'menu wait 5')
  expect(count(seen.ran, /studio\.py.*"wait","5"/)).toBe(1)
  held.open()
})

// ---------------------------------------------------------------- G23 and G05: the USB worker

test('usb write moves to a runner that may open the drive read-write when reading works without one', async ($, on) => {
  const seen = engine(on, {
    mode: 'devops', runnerBusy: false,
    run: (argv, first) => (argv.includes('floppylab.py') ? { exitCode: 0, stdout: probeLine(first !== '/usr/bin/python3') } : undefined),
  })
  await $.session.start(START)
  await cmd($, 'usb probe')
  expect(await cmd($, 'usb verify /home/user/atari-st/floppies/STUDIO.ST')).toMatch(/usb verify started/)
  expect(seen.spawned.find(a => a.includes('"verify"'))).toMatch(/^\{"argv":\["\/usr\/bin\/python3"/)
  await cmd($, 'stop')
  expect(await cmd($, 'usb write /home/user/atari-st/floppies/STUDIO.ST --yes')).toMatch(/usb write started/)
  expect(seen.spawned.find(a => a.includes('"write"'))).toMatch(/^\{"argv":\["sudo","-n","\/usr\/bin\/python3"/)
})

test('usb write refuses when no runner may open the drive read-write', async ($, on) => {
  const seen = engine(on, {
    mode: 'devops', runnerBusy: false,
    run: argv => (argv.includes('floppylab.py') ? { exitCode: 0, stdout: probeLine(false) } : undefined),
  })
  await $.session.start(START)
  expect(await cmd($, 'usb write /home/user/atari-st/floppies/STUDIO.ST --yes')).toMatch(/read-write/)
  expect(count(seen.spawned, /"write"/)).toBe(0)
})

test('a write whose kernel cache was not dropped says so in the result', async ($, on) => {
  const clock = mock.clock(on)
  engine(on, {
    mode: 'devops', runnerBusy: false,
    run: argv => (argv.includes('floppylab.py') ? { exitCode: 0, stdout: probeLine(true) } : undefined),
    spawn: argv => (argv.includes('"write"') ? {
      lines: JSON.stringify({ ev: 'write_done', dev: '/dev/sdc', image: '/home/user/atari-st/floppies/A.img', ok_sectors: 2880, total_sectors: 2880,
        bad_tracks: [], verify: true, verdict: 'complete', elapsed: 90, source: 'usb', cache_flush_error: '[Errno 25] Inappropriate ioctl for device' }) + '\n',
    } : {}),
  })
  await $.session.start(START)
  await cmd($, 'usb write /home/user/atari-st/floppies/A.img --yes')
  await clock.settle()
  expect(await cmd($, 'status')).toMatch(/last disk job: write .*complete.*kernel cache of the disk was not dropped/)
})

test('usb image puts a bare file name under floppies/ in the data folder', async ($, on) => {
  const seen = engine(on, { mode: 'devops', runnerBusy: false })
  await $.session.start(START)
  expect(await cmd($, 'usb image disk1.img')).toMatch(/usb image started: reading the disk in the USB drive to \/home\/user\/atari-st\/floppies\/disk1\.img/)
  expect(seen.spawned.find(a => a.includes('"image"'))).toContain('"image","/home/user/atari-st/floppies/disk1.img"')
})

// ---------------------------------------------------------------- G12: launch

test('a launch Booster accepted but DevOps never answered is no success', async ($, on) => {
  const seen = engine(on, {
    mode: 'booster', runnerBusy: false,
    spawn: argv => (argv.includes('"launch"') ? {
      code: 6,
      lines: [JSON.stringify({ ev: 'launch', host: HOST, uuid: 'x', name: 'DevOps toolkit', status: 200 }),
        JSON.stringify({ ev: 'error', error: 'DevOps toolkit did not answer within 90 s of the launch' })].join('\n') + '\n',
    } : {}),
  })
  await $.session.start(START)
  const text = await cmd($, 'cart launch devops')
  expect(text).toMatch(/did not answer within 90 s/)
  expect(text).toMatch(/not confirmed/)
  expect(text).not.toMatch(/no network side/)
  expect(seen.toasts.some(t => /launched/.test(t))).toBe(false)
})

test('a launch the worker marks unconfirmed is told as requested, not confirmed, with no success toast', async ($, on) => {
  const seen = engine(on, {
    mode: 'booster', runnerBusy: false,
    spawn: argv => (argv.includes('"launch"') ? {
      code: 0,
      lines: [JSON.stringify({ ev: 'launch', host: HOST, uuid: 'x', name: 'Cubase Dongle Emulator', status: 200, confirmed: false }),
        JSON.stringify({ ev: 'cartridge', host: HOST, mode: 'offline', version: null, confirmed: false,
          detail: 'Cubase Dongle Emulator launched: Booster\'s page went away; a launch of an app without a network side cannot be confirmed from the network' })].join('\n') + '\n',
    } : {}),
  })
  await $.session.start(START)
  const text = await cmd($, 'cart launch dongle')
  expect(text).toMatch(/requested, not confirmed/)
  expect(seen.toasts.some(t => /launched/.test(t))).toBe(false)
  // a launch the worker confirms still says so
})

// ---------------------------------------------------------------- G24: wrong app, worker errors

test('a card verb that fails while the wrong app runs gets the hint whatever its exit code', async ($, on) => {
  const rig: Rig = {
    mode: 'booster', runnerBusy: false,
    run: argv => (argv.includes('card.py') && argv.includes('"ls"') ? { exitCode: 3, stdout: JSON.stringify({ ev: 'error', error: 'http 404 not_found' }) } : undefined),
  }
  engine(on, rig)
  await $.session.start(START)
  expect(await cmd($, 'card ls /')).toMatch(/A manage app must be running/)
  // the right app runs and the folder is missing: no hint
  rig.mode = 'devops'
  expect(await cmd($, 'card ls /')).not.toMatch(/must be running/)
})

test('an Atari disk job that fails while DevOps is not running says what has to run', async ($, on) => {
  const clock = mock.clock(on)
  engine(on, {
    mode: 'files', runnerBusy: false,
    spawn: argv => (argv.includes('"image"') ? { code: 3, lines: JSON.stringify({ ev: 'image_error', reason: 'http 404 from /api/v1/runner' }) + '\n' } : {}),
  })
  await $.session.start(START)
  await cmd($, 'st image DISK')
  await clock.settle()
  const status = await cmd($, 'status')
  expect(status).toMatch(/DevOps must be running/)
})

test('lib titles shows the library worker\'s error, not an empty search', async ($, on) => {
  engine(on, {
    mode: 'devops', runnerBusy: false,
    run: argv => (argv.includes('library.py') ? { exitCode: 2, stdout: JSON.stringify({ ev: 'error', error: 'no library at /home/user/atari-st/software' }) } : undefined),
  })
  await $.session.start(START)
  const text = await cmd($, 'lib titles juno')
  expect(text).toMatch(/no library at \/home\/user\/atari-st\/software/)
  expect(text).not.toMatch(/no title matches/)
})

// ---------------------------------------------------------------- G27: help that says no more than is true

test('help and the tool description claim no more than the workers do', async ($, on) => {
  let description = ''
  let fields: string[] = []
  engine(on, {
    mode: 'devops', runnerBusy: false,
    tool: e => {
      const t = e as { description: string; inputSchema: { properties: Record<string, unknown> } }
      description = t.description
      fields = Object.keys(t.inputSchema.properties)
    },
  })
  await $.session.start(START)
  expect(description).not.toMatch(/every control/)
  for (const f of ['other', 'report', 'source', 'all', 'level', 'rom', 'screenshot', 'image', 'out']) expect(fields).toContain(f)
  // the emulator's fields
  for (const f of ['imageb', 'tos', 'mono', 'mem', 'floppy', 'copy', 'fps', 'drive', 'cold', 'display', 'style']) expect(fields).toContain(f)
  expect(description).toMatch(/emu_\* \(status, start, stop, shot/)
  const st = await cmd($, 'help st')
  expect(st).toMatch(/st write .*\.MSA only from this host/)
  const fm = await cmd($, 'help fm')
  expect(fm).toMatch(/fm db .*first word's first letter/)
})
