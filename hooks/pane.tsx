// The Atari 1040ST pane: the cartridge and the running job on top, eight pages under them.
import { atom, read, update } from 'claude-code'
import type { RenderInput } from 'claude-code'

import type {
  AtariTarget, AtariView, CardListing, TargetFallback, CartridgeState, VsRecorder, VsStudio, DevopsState, DeviceInfo, DiskMap, DiskMedia, DiskResult, DiskRunner, DiskTrack,
  EmulatorState, ImageShelf, LibraryCheck, LibraryShelf, LogLine, MidiPorts, RemoteState, StudioMenu, TrackState, UsbDrive,
} from '../types'
import { CUBASE_LITE_VS, RIG } from './actions'
import { CAM_KEYS, CAM_NAMES, camBox, camHeld, camRows, camSet, camShot, camStart, camStatus, camStop, cams, readCamCells, syncCamView } from './cams'
import type { CamDrawn, CamKey } from './cams'
import {
  atariImage, boosterApps, cartBack, cartLaunch, cartStatus, imageShelf, libStatus, menuRun, midiPorts, stopRunning, usbImage,
  usbProbe, usbWatch,
} from './domain'
import { emuInsertUsb } from './emuusb'
import { cartLine, feedPhrase, notEmulatedLine, vsPhrase, vsStudioLine } from './describe'
import {
  cellStyle, emu, emuButton, emuHeld, emuStart, emuStop, emuType, fallbackLine, gridFor, liveCart, pictureMode, readCells, routeFor, syncView, terminalPictures,
} from './emu'
import { CAMS_IDLE, EMU_IDLE, IDLE, cfg, clock, failed, note, now, size, slot } from './state'
import type { Dollar, Route } from './state'

// The engine's scan wants each state value named in the file that reads or writes it: the same atoms as state.ts.
const view = atom({ plugin: 'atari-1040st', key: 'view' } as const, 'studio' as AtariView, { shape: 'view-1' })
const cartridge = atom({ plugin: 'atari-1040st', key: 'cartridge' } as const, null as CartridgeState, { shape: 'cartridge-1' })
const device = atom({ plugin: 'atari-1040st', key: 'device' } as const, null as DeviceInfo, { shape: 'device-1' })
const devops = atom({ plugin: 'atari-1040st', key: 'devops' } as const, null as DevopsState, { shape: 'devops-1' })
const listing = atom({ plugin: 'atari-1040st', key: 'listing' } as const, null as CardListing, { shape: 'listing-1' })
const menu = atom({ plugin: 'atari-1040st', key: 'menu' } as const, null as StudioMenu, { shape: 'menu-1' })
const library = atom({ plugin: 'atari-1040st', key: 'library' } as const, null as LibraryCheck, { shape: 'library-1' })
const shelf = atom({ plugin: 'atari-1040st', key: 'shelf' } as const, null as LibraryShelf, { shape: 'shelf-2' })
const images = atom({ plugin: 'atari-1040st', key: 'images' } as const, null as ImageShelf, { shape: 'images-1' })
const midi = atom({ plugin: 'atari-1040st', key: 'midi' } as const, null as MidiPorts, { shape: 'midi-1' })
const remote = atom({ plugin: 'atari-1040st', key: 'remote' } as const, null as RemoteState, { shape: 'remote-1' })
const drive = atom({ plugin: 'atari-1040st', key: 'drive' } as const, null as UsbDrive, { shape: 'drive-1' })
const media = atom({ plugin: 'atari-1040st', key: 'media' } as const, null as DiskMedia, { shape: 'media-1' })
const tracks = atom({ plugin: 'atari-1040st', key: 'tracks' } as const, [] as DiskTrack[], { shape: 'tracks-1' })
const map = atom({ plugin: 'atari-1040st', key: 'map' } as const, null as DiskMap, { shape: 'map-1' })
const job = atom({ plugin: 'atari-1040st', key: 'job' } as const, IDLE, { shape: 'job-1' })
const result = atom({ plugin: 'atari-1040st', key: 'result' } as const, null as DiskResult, { shape: 'result-1' })
const runner = atom({ plugin: 'atari-1040st', key: 'runner' } as const, 'unknown' as DiskRunner, { shape: 'runner-1' })
const log = atom({ plugin: 'atari-1040st', key: 'log' } as const, [] as LogLine[], { shape: 'log-1' })
const emulator = atom({ plugin: 'atari-1040st', key: 'emulator' } as const, EMU_IDLE, { shape: 'emulator-1' })
const target = atom({ plugin: 'atari-1040st', key: 'target' } as const, 'st' as AtariTarget, { shape: 'target-1' })
const fallback = atom({ plugin: 'atari-1040st', key: 'fallback' } as const, null as TargetFallback, { shape: 'fallback-1' })
const cameras = atom({ plugin: 'atari-1040st', key: 'cameras' } as const, CAMS_IDLE, { shape: 'cameras-1' })
const vstudio = atom({ plugin: 'atari-1040st', key: 'vstudio' } as const, null as VsStudio, { shape: 'vstudio-1' })
const vsrecorder = atom({ plugin: 'atari-1040st', key: 'vsrecorder' } as const, null as VsRecorder, { shape: 'vsrecorder-1' })
import { VS_SETTINGS, VS_START, vsBoot, vsBuild, vsEmbeddedStop, vsEmulator, vsInstall, vsModelRead, vsOpen, vsStage, vsStatus, vsTransport, vsWatch } from './vs'
import { long, run } from './work'

const VIEWS: readonly AtariView[] = ['studio', 'floppies', 'card', 'library', 'rig', 'emulator', 'cameras', 'vs']
const VIEW_TITLES: Record<AtariView, string> = { studio: 'Studio', floppies: 'Floppies', card: 'Card', library: 'Library', rig: 'Rig', emulator: 'Emulator', cameras: 'Cameras', vs: 'VS-1680' }

const LEVELS = '▁▂▃▄▅▆▇█'
/** A 0..127 MIDI value as one bar glyph. */
const levelBar = (v: number): string => LEVELS.charAt(Math.max(0, Math.min(7, Math.floor((Math.max(0, Math.min(127, v)) * 8) / 128))))
const counter = (seconds: number): string => {
  const t = Math.max(0, seconds)
  return `${String(Math.floor(t / 3600)).padStart(2, '0')}:${String(Math.floor(t / 60) % 60).padStart(2, '0')}:${(t % 60).toFixed(1).padStart(4, '0')}`
}

const COLORS = { ok: 0x3fb950, partial: 0xd29922, fail: 0xf85149, pending: 0x3a3f4b, active: 0x58a6ff, bgFail: 0x2a0f0f, none: 0x01000000 } as const
const GLYPH: Record<TrackState, number> = { ok: 0x2588, partial: 0x2593, fail: 0x00d7, pending: 0x00b7, active: 0x2588 }
const RANK: Record<TrackState, number> = { ok: 0, pending: 1, active: 2, partial: 3, fail: 4 }
const SPIN = ['◐', '◓', '◑', '◒']

const B64 = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/'
function base64(bytes: Uint8Array): string {
  let out = ''
  for (let i = 0; i < bytes.length; i += 3) {
    const a = bytes[i] ?? 0, b = bytes[i + 1], c = bytes[i + 2]
    const w = (a << 16) | ((b ?? 0) << 8) | (c ?? 0)
    out += B64.charAt((w >> 18) & 63) + B64.charAt((w >> 12) & 63) +
      (b === undefined ? '=' : B64.charAt((w >> 6) & 63)) + (c === undefined ? '=' : B64.charAt(w & 63))
  }
  return out
}

/** Bin the cylinders of one head into `columns` cells; the worst state in a bin wins. */
function headCells(list: DiskTrack[], heads: number, head: number, cyls: number, columns: number): { s: TrackState; frac: number }[] {
  const cells: { s: TrackState; frac: number }[] = []
  const per = Math.max(1, Math.ceil(cyls / columns))
  for (let c = 0; c < Math.min(columns, Math.ceil(cyls / per)); c++) {
    let worst: TrackState = 'ok'
    let ok = 0, total = 0, any = false
    for (let cyl = c * per; cyl < Math.min(cyls, (c + 1) * per); cyl++) {
      const t = list[cyl * heads + head]
      if (!t) continue
      any = true
      if (RANK[t.s] > RANK[worst]) worst = t.s
      ok += t.ok
      total += t.total
    }
    cells.push({ s: any ? worst : 'pending', frac: total ? ok / total : 0 })
  }
  return cells
}

function rasterFor(list: DiskTrack[], heads: number, cyls: number, columns: number, spin: number): { columns: number; rows: number; cells: string } {
  const words = new Uint32Array(columns * heads * 3)
  for (let h = 0; h < heads; h++) {
    const cells = headCells(list, heads, h, cyls, columns)
    for (let c = 0; c < columns; c++) {
      const cell = cells[c]
      const at = (h * columns + c) * 3
      if (!cell) { words[at] = 0x20; words[at + 1] = COLORS.none; words[at + 2] = COLORS.none; continue }
      let glyph = GLYPH[cell.s]
      let bg: number = COLORS.none
      if (cell.s === 'partial') glyph = cell.frac >= 0.66 ? 0x2593 : cell.frac >= 0.33 ? 0x2592 : 0x2591
      if (cell.s === 'active') glyph = [0x2588, 0x2593, 0x2592, 0x2591][spin % 4] ?? 0x2588
      if (cell.s === 'fail') bg = COLORS.bgFail
      words[at] = glyph; words[at + 1] = COLORS[cell.s]; words[at + 2] = bg
    }
  }
  return { columns, rows: heads, cells: base64(new Uint8Array(words.buffer)) }
}

function bar(frac: number, width: number): string {
  const full = Math.round(Math.max(0, Math.min(1, frac)) * width)
  return '█'.repeat(full) + '░'.repeat(Math.max(0, width - full))
}

const when = (at: number) => new Date(at).toISOString().slice(5, 16).replace('T', ' ')

export async function drawPane($: Dollar, e: RenderInput<'Pane'>) {
  {
    const { Box, Text, Button, Input } = $.ui.resolve(e)
    const width = Math.max(30, e.props.bodyColumns - 2)
    const v = await read($, view)
    const c = await read($, cartridge)
    const dv = await read($, devops)
    const j = await read($, job)
    const lines = await read($, log)
    const busy = j.kind !== 'idle'
    const spin = Math.floor(now() / 250) % 4
    const tg = await read($, target)
    // the box shows whichever cartridge answered last, with its address and (emulated) when it was the emulated
    // one; a button lights up only from its own machine's state: cart, card and st buttons from the target's,
    // the others (fm, studio, menu, lib) from the real cartridge's
    const mode = c?.mode ?? 'unknown'
    const realMode = c && !c.emu ? c.mode : 'unknown'
    const tgMode = tg === 'emu' ? (c?.emu ? c.mode : 'unknown') : realMode
    const atBooster = tgMode === 'booster'
    const manage = tgMode === 'devops' || tgMode === 'files'
    const realBooster = realMode === 'booster'
    const realManage = realMode === 'devops' || realMode === 'files'
    const frac = j.totalTracks ? j.doneTracks / j.totalTracks : 0
    const eta = j.disk && j.totalTracks && j.doneTracks && j.phase === 1 ? (j.elapsed / j.doneTracks) * (j.totalTracks - j.doneTracks) : 0
    const press = (what: string, f: () => Promise<unknown>) => () => { void f().catch(err => failed($, what, err)) }
    // a button of the cart, card or st group reaches the cartridge the target names, as its /atari verb does; a
    // refusal (target emu with no emulated cartridge answering) goes to the log, and nothing is sent
    const routed = (what: string, group: string, action: string, f: (route: Route) => Promise<unknown>) => press(what, async () => {
      const route = await routeFor($, group, action)
      if (typeof route === 'string') await note($, route, 'warn')
      else await f(route)
    })
    const ls = (via: 'card' | 'files', path: string) => via === 'files'
      ? press('listing', () => run($, 'files.py', ['ls', path], 30000))
      : routed('listing', 'card', 'card_ls', route => run($, 'card.py', ['ls', path], 30000, true, route))
    const fb = await read($, fallback)
    // the header's address is a lookup: a draw never calls routeFor, which may spend ruling 41's one refusal (a state
    // write, which the host also denies while drawing), so a draw never changes what the next verb does
    const emApi = tg === 'emu' ? liveCart(await read($, emulator)) : undefined
    const terminal = e.surface === 'terminal'
    // the room the picture may take: kept for emu start, so serve starts at the grid this pane wants
    if (terminal) {
      emu.paneWidth = width
      emu.paneRows = e.props.scroll.bodyRows
    }

    const emulatorPage = async () => {
      const em = await read($, emulator)
      const held = emu.held
      const live = emuHeld() && held !== null
      const running = live && em.state === 'running'
      const why = em.state === 'off' ? undefined : !live && (em.state === 'running' || em.state === 'starting') ? 'the mod reloaded' : em.reason ?? em.error
      const head = running ? `Hatari running (pid ${em.pid ?? '?'})` : live ? 'Hatari starting' : `Hatari not running${why ? `: ${why}` : ''}`
      const term = await terminalPictures($)
      const pick = pictureMode(em, term)
      let picture: unknown = null
      if (terminal) {
        const { Image, Raster } = $.ui.resolve({ ...e, surface: 'terminal' as const })
        const grid = gridFor(width, e.props.scroll.bodyRows, cellStyle(em))
        const f = held?.frame
        emu.want = running && pick.mode === 'cells' ? grid : null
        if (!running) {
          emu.drawn = null
        } else if (pick.mode === 'pixels' && f) {
          emu.drawn = { kind: 'pixels' }
          picture = <Image key="emu-screen" source={{ file: f.rgb, format: 'rgb', width: f.w, height: f.h, generation: f.n }}
            columns={Math.min(255, grid.cols)} rows={Math.min(255, grid.rows)}
            alt="the emulated ST's screen: this terminal draws no pictures here (/atari emu display cells)" />
        } else if (pick.mode === 'cells' && f) {
          const cells = await readCells($, f)
          emu.drawn = cells ? { kind: 'cells', cols: f.cols, rows: f.rows } : { kind: 'waiting' }
          if (cells) picture = <Raster key="emu-cells" columns={f.cols} rows={f.rows} cells={cells} />
        } else {
          emu.drawn = { kind: 'waiting' }
        }
        if (running && !picture) picture = <Text color="inactive">waiting for serve's first picture</Text>
        // the grid this pane wants goes to serve once per change, never per draw
        if (emu.want) void syncView($).catch(err => failed($, 'emulator view', err))
      }
      const boot = em.boot === 'floppy' ? 'boots from A: like a real ST (AUTO runs; no mouse verbs)' : 'boots from C: with REMOTE.ACC (mouse verbs; A:\\AUTO does not run)'
      const dr = await read($, drive)
      const md = await read($, media)
      const usbLine = `USB drive: ${md ? `${md.label}${md.media !== 'none' && md.writeProtect === true ? ', write protected' : ''}${md.media === 'none' ? ' (no disk)' : ''}` : dr ? `${dr.model}, media not probed yet` : 'not probed yet (/atari usb probe)'}`
      const disk = (x: string | null | undefined, copy: boolean | null | undefined) =>
        x ? `${x}${copy === true ? ' (working copy)' : copy === false ? ' (write-protected)' : ''}` : 'empty'
      return (
        <Box flexDirection="column" marginTop={1}>
          <Box flexDirection="column" borderStyle="round" borderColor={running ? 'success' : live ? 'suggestion' : 'subtle'} paddingX={1}>
            <Text wrap="wrap" color={running ? 'success' : live ? 'suggestion' : em.error ? 'error' : 'inactive'}>{head}</Text>
            {running && <Text wrap="truncate-end">TOS {em.tos ?? '?'}, {em.monitor === 'mono' ? 'mono' : 'colour'} monitor, {em.mem ?? '?'} MB, {boot}</Text>}
            {running && <Text wrap="truncate-end">A: {disk(em.a, em.aCopy)}   B: {disk(em.b, em.bCopy)}</Text>}
            <Text wrap="truncate-end" dimColor>{usbLine}</Text>
            {running && <Text wrap="truncate-end">accessory {em.accessory ?? 'not reported yet'}{typeof em.fps === 'number' ? `, ${em.fps} pictures a second` : ''}{typeof em.speed === 'number' ? `, speed ${em.speed}` : ''}</Text>}
            {running && em.cart && <Text wrap="wrap" color={tg === 'emu' ? 'warning' : 'text'}>{cartLine(em.cart)}</Text>}
            {running && em.cart && <Text wrap="wrap" dimColor>{notEmulatedLine(em.cart)}</Text>}
            {running && em.cart && <Text wrap="wrap" dimColor>{tg === 'emu' ? 'the target is emu: cart, card, st and rc reach this cartridge (/atari target st goes back)' : `the target is st: cart, card, st and rc reach the real cartridge at ${cfg.host} (/atari target emu sends them here)`}</Text>}
            {live && em.error && <Text wrap="wrap" color="error">last error: {em.error}</Text>}
            {live && emu.viewError && <Text wrap="wrap" color="warning">cell grid not changed: {emu.viewError}</Text>}
            {live && emu.lastDeny && <Text wrap="wrap" color="warning">picture not updated: {emu.lastDeny}</Text>}
            {!live && <Text wrap="wrap" color="inactive">/atari emu start [IMAGE] boots Hatari here (TOS 1.00, colour, 1 MB); --floppy boots from A: like a real ST</Text>}
            {terminal && <Text wrap="truncate-end" dimColor>display: {pick.mode} ({pick.why})</Text>}
            {em.shot && <Text wrap="wrap" dimColor>screenshot {em.shot}</Text>}
          </Box>
          {running && terminal && <Box marginTop={1}>{picture as never}</Box>}
          {running && !terminal && <Text color="inactive" wrap="wrap">the live picture needs the terminal: this surface draws no Raster or Image. /atari emu shot saves a PNG.</Text>}
          {live && (
            <Input key="emu-type" label="type into the ST" placeholder="text, Enter sends it (40 ms a key)"
              onSubmit={(value: string) => press('type', () => emuType($, value))()} />
          )}
          <Box flexDirection="row" flexWrap="wrap" gap={1} marginTop={1}>
            <Button key="emu-start" hotkey="u" dimColor={live} onPress={press('emulator start', () => emuStart($, {}))}>Start (no disk)</Button>
            <Button key="emu-stop" hotkey="x" dimColor={!live} onPress={press('emulator stop', () => emuStop($))}>Stop</Button>
            <Button key="emu-reset" hotkey="r" dimColor={!running} onPress={press('emulator reset', () => emuButton($, ['reset']))}>Reset</Button>
            <Button key="emu-shot" hotkey="o" dimColor={!running} onPress={press('emulator shot', () => emuButton($, ['shot']))}>Shot</Button>
            <Button key="emu-usb" hotkey="y" dimColor={!running} onPress={press('emulator usb disk', async () => {
              const reply = await emuInsertUsb($, ['--drive', 'a'])
              await note($, `emu insert usb: ${reply}`, /^usb image started/.test(reply) ? 'info' : 'warn')
            })}>Disk from USB</Button>
          </Box>
        </Box>
      )
    }

    const camerasPage = async () => {
      const cs = await read($, cameras)
      const live = camHeld()
      const running = live && cs.state === 'running'
      const why = cs.state === 'off' ? undefined : !live && (cs.state === 'running' || cs.state === 'starting') ? 'the mod reloaded' : cs.reason ?? cs.error
      const head = running ? `Camera feed running (pid ${cs.pid ?? '?'})` : live ? 'Camera feed starting' : `No camera feed${why ? `: ${why}` : ''}`
      const pick = pictureMode(await read($, emulator), await terminalPictures($))
      const shown: CamKey[] = cs.show === 'both' ? [...CAM_KEYS] : [cs.show]
      const rowsEach = camRows(e.props.scroll.bodyRows, shown.length)
      const cols = Math.min(255, width)
      const pictures: unknown[] = []
      if (terminal) {
        cams.paneWidth = width
        cams.paneRows = e.props.scroll.bodyRows
        const { Image, Raster } = $.ui.resolve({ ...e, surface: 'terminal' as const })
        cams.want = running ? { cols, rows: rowsEach, mode: pick.mode, show: cs.show, zoom: cs.zoom } : null
        const drawn: Partial<Record<CamKey, CamDrawn>> = {}
        for (const key of shown) {
          const f = running ? cams.frames[key] : undefined
          let picture: unknown = null
          if (f && pick.mode === 'pixels' && f.rgb) {
            const box = camBox(f.w, f.h, cols, rowsEach)
            drawn[key] = { kind: 'pixels', w: f.w, h: f.h }
            picture = <Image key={`cam-${key}`} source={{ file: f.rgb, format: 'rgb', width: f.w, height: f.h, generation: f.n }}
              columns={box.cols} rows={box.rows}
              alt={`the ${CAM_NAMES[key]} camera: this terminal draws no pictures here (/atari emu display cells)`} />
          } else if (f && pick.mode === 'cells' && f.cells) {
            const cells = await readCamCells($, f)
            drawn[key] = cells ? { kind: 'cells', cols: f.cols, rows: f.rows } : { kind: 'waiting' }
            if (cells) picture = <Raster key={`camc-${key}`} columns={f.cols} rows={f.rows} cells={cells} />
          } else if (running) {
            drawn[key] = { kind: 'waiting' }
          }
          if (running) pictures.push(
            <Box flexDirection="column" marginTop={1}>
              <Text wrap="truncate-end"><Text weight="bold">{CAM_NAMES[key]} </Text><Text dimColor>{feedPhrase(cs.feeds[key])}{cs.zoom ? ', zoomed' : ''}</Text></Text>
              {(picture ?? <Text color="inactive">  {cs.feeds[key]?.state === 'busy' || cs.feeds[key]?.state === 'absent' ? 'no picture: trying again every 3 s' : 'waiting for the first picture'}</Text>) as never}
            </Box>,
          )
        }
        cams.drawn = running ? drawn : null
        // what this pane wants goes to serve once per change, never per draw
        if (cams.want) void syncCamView($).catch(err => failed($, 'camera view', err))
      }
      const next = cs.show === 'both' ? 'atari' : cs.show === 'atari' ? 'roland' : 'both'
      return (
        <Box flexDirection="column" marginTop={1}>
          <Box flexDirection="column" borderStyle="round" borderColor={running ? 'success' : live ? 'suggestion' : 'subtle'} paddingX={1}>
            <Text wrap="wrap" color={running ? 'success' : live ? 'suggestion' : cs.error ? 'error' : 'inactive'}>{head}</Text>
            {!running && CAM_KEYS.map(key => (
              <Text wrap="wrap"><Text weight="bold">{CAM_NAMES[key]} </Text><Text dimColor>{feedPhrase(cs.feeds[key])}{cs.feeds[key]?.state === 'live' && cs.feeds[key]?.holder ? `; device held by ${cs.feeds[key]?.holder}` : ''}</Text></Text>
            ))}
            <Text wrap="truncate-end" dimColor>showing {cs.show === 'both' ? 'both cameras' : `the ${CAM_NAMES[cs.show]} camera`}, {cs.zoom ? 'zoomed to the subject' : 'the whole frame'}{terminal ? `; display: ${pick.mode} (${pick.why})` : ''}</Text>
            {live && cs.error && <Text wrap="wrap" color="error">last error: {cs.error}</Text>}
            {live && cams.viewError && <Text wrap="wrap" color="warning">view not changed: {cams.viewError}</Text>}
            {live && cams.lastDeny && <Text wrap="wrap" color="warning">picture not updated: {cams.lastDeny}</Text>}
            {cs.shots?.map(shot => <Text wrap="wrap" dimColor>shot {shot}</Text>)}
            {!live && <Text wrap="wrap" color="inactive">A camera streams to one program at a time: a feed here reads the frames of the terminal viewer (atari-cams) or the screen watcher while they hold a camera, and holds the camera itself otherwise. /atari cam shot gives Claude a JPEG to look at, feed or no feed.</Text>}
          </Box>
          {running && terminal && (pictures as never)}
          {running && !terminal && <Text color="inactive" wrap="wrap">the live pictures need the terminal: this surface draws no Raster or Image. /atari cam shot saves JPEGs.</Text>}
          <Box flexDirection="row" flexWrap="wrap" gap={1} marginTop={1}>
            <Button key="cam-start" hotkey="u" dimColor={live} onPress={press('camera feed', () => camStart($))}>Start</Button>
            <Button key="cam-stop" hotkey="x" dimColor={!live} onPress={press('camera stop', () => camStop($))}>Stop</Button>
            <Button key="cam-shot" hotkey="o" onPress={press('camera shot', () => camShot($, { show: cs.show, zoom: cs.zoom }))}>Shot</Button>
            <Button key="cam-zoom" hotkey="z" onPress={press('camera zoom', () => camSet($, { zoom: !cs.zoom }))}>{cs.zoom ? 'Whole frame' : 'Zoom'}</Button>
            <Button key="cam-which" hotkey="w" onPress={press('camera choice', () => camSet($, { show: next }))}>Show {next === 'both' ? 'both' : CAM_NAMES[next]}</Button>
            <Button key="cam-status" hotkey="i" onPress={press('camera status', () => camStatus($))}>Who holds them</Button>
          </Box>
        </Box>
      )
    }

    const vsPage = async () => {
      const vs = await read($, vstudio)
      const rec = await read($, vsrecorder)
      const emuOn = vs?.emulator === 'active' || vs?.emulator === 'activating'
      // the model wired to the mod's emulated ST (vs boot, emu start --vs1680), while that ST runs
      const embedded = rec?.source === 'embedded' && emuHeld()
      const live = emuOn || embedded
      // the recorder's state file is re-read once a second while this page is the one shown
      if (rec && live) vsWatch($)
      const built = (at: number) => new Date(at * 1000).toISOString().slice(0, 16).replace('T', ' ')
      const bank = (from: number) => {
        const row = rec?.tracks.slice(from, from + 8) ?? []
        if (!row.length) return null
        return (
          <Box flexDirection="column">
            <Text wrap="truncate-end"><Text dimColor>track  </Text>{row.map((_t, i) => String(from + i + 1).padStart(4)).join(' ')}</Text>
            <Text wrap="truncate-end"><Text dimColor>level  </Text>{row.map(t => `${levelBar(t.level)}${String(t.level).padStart(3)}`).join(' ')}</Text>
            <Text wrap="truncate-end"><Text dimColor>pan    </Text>{row.map(t => String(t.pan).padStart(4)).join(' ')}</Text>
            <Text wrap="truncate-end"><Text dimColor>status </Text>{row.map(t => t.status.slice(0, 4).padStart(4)).join(' ')}</Text>
          </Box>
        )
      }
      return (
        <Box flexDirection="column" marginTop={1}>
          <Box flexDirection="column" borderStyle="round" borderColor={vs?.prg ? (vs.stale.length ? 'warning' : 'success') : 'subtle'} paddingX={1}>
            <Text wrap="truncate-end">
              <Text weight="bold">VS Studio </Text>
              {!vs && <Text color="inactive">not asked yet (i)</Text>}
              {vs && !vs.found && <Text color="warning">no source folder at {vs.dir} (ATARI_VSTUDIO)</Text>}
              {vs?.found && !vs.prg && <Text color="warning">no build in {vs.dir} (b builds)</Text>}
              {vs?.prg && <Text dimColor>the VS-1680 controller for the ST, in {vs.dir}</Text>}
            </Text>
            {vs?.ref && <Text wrap="truncate-end" dimColor>  from {vs.ref.ref} at {vs.ref.sha.slice(0, 7)} ({vs.ref.date}: {vs.ref.subject})</Text>}
            {vs?.prg && <Text wrap="truncate-end">  VSTUDIO.PRG {vs.prg.bytes} bytes, built {built(vs.prg.mtime)} UTC, sha256 {vs.prg.sha256.slice(0, 16)}</Text>}
            {vs?.image && <Text wrap="truncate-end">  VSTUDIO.ST  {vs.image.bytes} bytes, built {built(vs.image.mtime)} UTC, sha256 {vs.image.sha256.slice(0, 16)}</Text>}
            {vs?.prg && <Text wrap="wrap" color={vs.stale.length ? 'warning' : undefined} dimColor={!vs.stale.length}>  sources: {vs.stale.length ? `${vs.stale.length} changed since that build (${vs.stale.slice(0, 5).join(', ')}${vs.stale.length > 5 ? ', ...' : ''}): b builds` : 'none changed since that build'}</Text>}
            {vs?.control && <Text wrap="truncate-end" dimColor>  VSCTRL.ST   {vs.control.bytes} bytes, sha256 {vs.control.sha256.slice(0, 16)}: the SidecarTridge control build (vs emulator start --control)</Text>}
            {vs?.found && <Text wrap="wrap" color={vs.stagedSame ? undefined : 'warning'} dimColor={vs.stagedSame}>  staged: {vs.stagedSame ? `${vs.staged?.path ?? ''} is this build${vs.releaseFiles ? `, ${vs.releaseFiles} files unpacked` : ''}` : vs.staged ? 'floppies/VSTUDIO.ST is an older build (g stages)' : 'not staged (g stages)'}</Text>}
            {vs?.found && <Text wrap="wrap" dimColor>  card: {vs.card ?? 'nothing uploaded in this session (n installs: /FLOPPIES/VSTUDIO.ST and /VSTUDIO, read back)'}</Text>}
            {vs && vs.missingTools.length > 0 && <Text wrap="wrap" color="warning">  the builder misses: {vs.missingTools.join(', ')}</Text>}
          </Box>
          <Box flexDirection="column" borderStyle="round" borderColor={live ? 'success' : 'subtle'} paddingX={1}>
            {embedded
              ? (
                <Text wrap="truncate-end">
                  <Text weight="bold">VS-1680 model </Text>
                  <Text color="success">on the mod's emulated ST</Text>
                  <Text dimColor>  VS Studio in the Emulator view (6), wired by MIDI to the virtual VS-1680</Text>
                </Text>
              )
              : (
                <Text wrap="truncate-end">
                  <Text weight="bold">VS-1680 emulator </Text>
                  <Text color={emuOn ? 'success' : 'inactive'}>{vs ? vs.emulator : 'not asked yet'}</Text>
                  <Text dimColor>  Hatari with VS Studio wired by MIDI to a virtual VS-1680, on this host's desktop</Text>
                </Text>
              )}
            {live && rec && (
              <Text wrap="truncate-end">
                <Text color={rec.mode === 'Stopped' ? 'text' : 'success'} weight="bold">{rec.mode}</Text>
                <Text>  {counter(rec.seconds)}</Text>
                <Text dimColor>  device ID {rec.device}, {rec.sync} sync, {rec.rx} bytes from the Atari, {rec.tx} to it</Text>
              </Text>
            )}
            {live && rec && bank(0)}
            {live && rec && bank(8)}
            {live && rec && rec.traffic.length > 0 && <Text dimColor>last MIDI (RX from the Atari, TX to it; r refreshes)</Text>}
            {live && rec && rec.traffic.slice(-5).map(p => <Text wrap="truncate-end">  {p.direction.padEnd(2)} {p.message}  <Text dimColor>{p.hex}</Text></Text>)}
            {emuOn && !rec && <Text wrap="wrap" color="inactive">running; the virtual recorder's state has not been read yet (r)</Text>}
            {!live && <Text wrap="wrap" color="inactive">u boots the Emulator view with VS Studio open and wired to the model; v starts the desktop bench instead (Clock sync; /atari vs emulator start --sync MTC for timecode), two windows on the desktop. Either way this box follows the virtual recorder's transport, tracks and MIDI.</Text>}
            {live && rec && <Text wrap="truncate-end" dimColor>run folder {rec.runDir}</Text>}
          </Box>
          <Text dimColor wrap="wrap">{VS_SETTINGS}</Text>
          <Text dimColor wrap="wrap">{VS_START}</Text>
          <Box flexDirection="row" flexWrap="wrap" gap={1} marginTop={1}>
            <Button key="vs-status" hotkey="i" onPress={press('vs status', () => vsStatus($))}>Status</Button>
            <Button key="vs-build" hotkey="b" dimColor={!vs?.found || busy} onPress={press('vs build', () => vsBuild($))}>Build</Button>
            <Button key="vs-stage" hotkey="g" dimColor={!vs?.image} onPress={press('vs stage', () => vsStage($))}>Stage</Button>
            <Button key="vs-install" hotkey="n" dimColor={!vs?.image || !realManage} onPress={press('vs install', async () => { await note($, (await vsInstall($, false)).split('\n').slice(-3)[0] ?? '', 'info') })}>Install on card</Button>
            <Button key="vs-emulator" hotkey="v" dimColor={emuOn || !vs?.image} onPress={press('VS-1680 emulator', () => vsEmulator($, 'start'))}>VS-1680 emulator</Button>
            {/* x and r act on the model the page shows: the embedded one while the emulated ST runs, else the desktop bench */}
            <Button key="vs-emulator-stop" hotkey="x" dimColor={!live} onPress={embedded ? press('emulated ST stop', () => vsEmbeddedStop($)) : press('VS-1680 emulator stop', () => vsEmulator($, 'stop'))}>{embedded ? 'Stop the emulated ST' : 'Stop it'}</Button>
            <Button key="vs-recorder" hotkey="r" dimColor={!live} onPress={embedded && rec ? press('VS-1680 model status', () => vsModelRead($)) : press('VS-1680 emulator status', () => vsEmulator($, 'status'))}>Recorder</Button>
            <Button key="vs-boot" hotkey="u" dimColor={!vs?.image || (emuHeld() && !embedded)} onPress={embedded ? press('vs open', () => vsOpen($)) : press('vs boot', () => vsBoot($))}>{embedded ? 'Open VS Studio again' : 'Open in Emulator view'}</Button>
          </Box>
          {embedded && (
            <Box flexDirection="row" flexWrap="wrap" gap={1}>
              <Text dimColor>VS Studio transport:</Text>
              <Button key="vs-zero" hotkey="z" onPress={press('vs zero', () => vsTransport($, 'zero'))}>Zero</Button>
              <Button key="vs-rew" hotkey="w" onPress={press('vs rew', () => vsTransport($, 'rew'))}>Rew</Button>
              <Button key="vs-fwd" hotkey="j" onPress={press('vs fwd', () => vsTransport($, 'fwd'))}>Fwd</Button>
              <Button key="vs-play" hotkey="p" onPress={press('vs play', () => vsTransport($, 'play'))}>Play</Button>
              <Button key="vs-stop" hotkey="t" onPress={press('vs stop', () => vsTransport($, 'stop'))}>Stop</Button>
              <Button key="vs-record" hotkey="l" onPress={press('vs record', () => vsTransport($, 'record'))}>Record</Button>
              <Button key="vs-out" hotkey="o" onPress={press('vs out', () => vsTransport($, 'out'))}>Out</Button>
            </Box>
          )}
        </Box>
      )
    }

    const studioPage = async () => {
      const mn = await read($, menu)
      const sh = await read($, shelf)
      return (
        <Box flexDirection="column" marginTop={1}>
          <Box flexDirection="column" borderStyle="round" borderColor={mn?.cardSame === false ? 'warning' : 'subtle'} paddingX={1}>
            <Text>
              <Text weight="bold">STUDIO menu </Text>
              {!mn && <Text color="inactive">not read yet (l)</Text>}
              {mn && <Text dimColor>{mn.entries.length} of 9 entries, entry 1 after {mn.wait} s, </Text>}
              {mn && mn.cardSame === true && <Text color="success">card copy identical</Text>}
              {mn && mn.cardSame === false && <Text color="warning">card copy differs: push it (m)</Text>}
              {mn && mn.cardSame === undefined && <Text dimColor>card copy not compared</Text>}
            </Text>
            {mn?.entries.map(en => (
              <Text wrap="truncate-end">
                <Text color="remember">  {en.n}  </Text>
                <Text>{en.label}</Text>
                <Text dimColor>  {en.path}</Text>
              </Text>
            ))}
            {mn && <Text dimColor>  S  SidecarTridge setup (X there: Booster)   Q  desktop</Text>}
          </Box>
          <Text dimColor wrap="wrap">{vsStudioLine(sh, mn ?? null, CUBASE_LITE_VS)}</Text>
          <Text dimColor wrap="wrap">Studio mode: the Drives Emulator boots /FLOPPIES/STUDIO.ST (TOS 1.04 into RAM, then this menu). Edit with /atari menu add | set | rm | wait, then push; the ST reads the list at its next boot or menu return.</Text>
          <Box flexDirection="row" flexWrap="wrap" gap={1} marginTop={1}>
            <Button key="menu" hotkey="l" onPress={press('menu', () => menuRun($, realManage ? ['show', '--card'] : ['show']))}>Menu</Button>
            <Button key="menu-push" hotkey="m" dimColor={!realManage} onPress={press('menu push', () => menuRun($, ['push'], 120000))}>Push menu</Button>
            <Button key="build" hotkey="b" dimColor={!realManage} onPress={press('studio build', () => long($, 'studio build', 'cart', 'studio.py', ['build']))}>Build boot disk</Button>
          </Box>
        </Box>
      )
    }

    const floppiesPage = async () => {
      const d = await read($, drive)
      const m = await read($, media)
      const list = await read($, tracks)
      const geo = await read($, map)
      const r = await read($, result)
      const how = await read($, runner)
      const im = await read($, images)
      const heads = geo?.heads || m?.heads || 2
      const cyls = geo?.cylinders || m?.cylinders || 80
      const columns = Math.max(10, Math.min(cyls, width - 4))
      const headRow = (h: number) => {
        const runs: { color: string; text: string }[] = []
        for (const cell of headCells(list, heads, h, cyls, columns)) {
          const color = cell.s === 'ok' ? 'success' : cell.s === 'fail' ? 'error' : cell.s === 'partial' ? 'warning' : cell.s === 'active' ? 'suggestion' : 'inactive'
          const ch = String.fromCodePoint(GLYPH[cell.s])
          const last = runs[runs.length - 1]
          if (last && last.color === color) last.text += ch
          else runs.push({ color, text: ch })
        }
        return runs
      }
      const what = geo ? `${geo.op === 'read' ? 'read' : geo.op === 'write' ? 'write' : 'compare'}, ${geo.source === 'atari' ? 'Atari drive A:' : 'USB drive'}` : 'no disk job yet'
      return (
        <Box flexDirection="column" marginTop={1}>
          <Box flexDirection="column" paddingLeft={1}>
            <Text wrap="truncate-end">
              <Text dimColor>usb drive </Text>
              {d ? <Text>{d.model} <Text dimColor>({d.dev}{d.usbId ? `, usb ${d.usbId}` : ''}, via {how})</Text></Text> : <Text color="inactive">not found yet (p)</Text>}
            </Text>
            <Text wrap="truncate-end">
              <Text dimColor>its media </Text>
              <Text color={!m ? 'inactive' : m.media === 'none' ? 'warning' : 'text'} weight="bold">{m ? m.label : 'unknown'}</Text>
              {m && m.media !== 'none' && <Text dimColor> {m.media}{m.writeProtect === true ? ', write protected' : m.writeProtect === false ? ', writable' : ''}</Text>}
            </Text>
            <Text wrap="truncate-end">
              <Text dimColor>atari A:  </Text>
              <Text color={tgMode === 'devops' ? 'success' : 'inactive'}>{tgMode === 'devops' ? 'reachable through the DevOps runner' : 'needs DevOps running on the cartridge'}</Text>
            </Text>
          </Box>
          <Box flexDirection="column" borderStyle="round" borderColor={j.disk ? 'suggestion' : 'subtle'} paddingX={1} marginTop={1}>
            <Text dimColor>track map  <Text color="text">{what}</Text>  {cyls} cyl x {heads} heads{geo?.spt ? `, ${geo.spt} sectors` : ''}{columns < cyls ? `  (${Math.ceil(cyls / columns)} cyl per cell)` : ''}</Text>
            {list.length === 0 && Array.from({ length: heads }, () => <Text color="inactive">{'·'.repeat(columns)}</Text>)}
            {list.length > 0 && terminal && (() => {
              const { Raster } = $.ui.resolve({ ...e, surface: 'terminal' as const })
              const ras = rasterFor(list, heads, cyls, columns, spin)
              return <Raster key="tracks" columns={ras.columns} rows={ras.rows} cells={ras.cells} />
            })()}
            {list.length > 0 && !terminal && Array.from({ length: heads }, (_, h) => (
              <Text>{headRow(h).map(seg => <Text color={seg.color}>{seg.text}</Text>)}</Text>
            ))}
            <Text dimColor>
              <Text color="success">{'█'}</Text> good  <Text color="warning">{'▓'}</Text> partial  <Text color="error">{'×'}</Text> failed  <Text color="suggestion">{'█'}</Text> working  <Text color="inactive">{'·'}</Text> pending
            </Text>
          </Box>
          {r && (
            <Box flexDirection="column" paddingLeft={1}>
              <Text wrap="truncate-end">
                <Text dimColor>last {r.op} </Text>
                <Text color={r.verdict === 'complete' || r.verdict === 'identical' ? 'success' : 'warning'} weight="bold">{r.verdict}</Text>
                <Text> {r.okSectors}/{r.totalSectors} sectors in {clock(r.elapsed)}, {r.source === 'atari' ? 'Atari drive A:' : 'USB drive'}</Text>
              </Text>
              <Text dimColor wrap="truncate-end">  {r.detail}</Text>
              <Text dimColor wrap="truncate-start">  {r.path}{r.remote ? `   card: ${r.remote}` : ''}</Text>
              {r.listing.slice(0, 8).map(line => <Text dimColor wrap="truncate-end">  {line}</Text>)}
            </Box>
          )}
          <Box flexDirection="column" paddingLeft={1} marginTop={1}>
            <Text dimColor>images on this host {im ? `(${im.count} in ${im.folder})` : '(h lists them)'}</Text>
            {im?.images.slice(0, 6).map(x => (
              <Text wrap="truncate-end">  {x.name.padEnd(28)} <Text dimColor>{size(x.bytes).padStart(8)}  {x.geometry ?? 'no geometry'}  {when(x.mtime * 1000)}</Text></Text>
            ))}
            {im && im.images.length > 6 && <Text dimColor>  +{im.images.length - 6} more: /atari img shelf</Text>}
          </Box>
          <Text dimColor wrap="wrap">Writing and comparing take an image: /atari st write IMAGE [--format], /atari usb write IMAGE, /atari usb verify IMAGE. Writes need --yes. 720 KB Atari disks go through drive A: (the USB drive reads every disk as HD and cannot format).</Text>
          <Box flexDirection="row" flexWrap="wrap" gap={1} marginTop={1}>
            <Button key="probe" hotkey="p" onPress={press('usb probe', () => usbProbe($))}>Probe USB</Button>
            <Button key="image" hotkey="i" onPress={press('usb image', () => usbImage($))}>Image USB disk</Button>
            <Button key="atari-image" hotkey="t" dimColor={tgMode !== 'devops'} onPress={routed('atari image', 'st', 'st_image', route => atariImage($, undefined, route))}>Image drive A:</Button>
            <Button key="watch" hotkey="w" onPress={press('usb watch', () => usbWatch($, 120))}>Watch sensor</Button>
            <Button key="shelf" hotkey="h" onPress={press('image shelf', () => imageShelf($))}>Images</Button>
          </Box>
        </Box>
      )
    }

    const cardPage = async () => {
      const rf = await read($, listing)
      const dev = await read($, device)
      return (
        <Box flexDirection="column" marginTop={1}>
          <Box flexDirection="column" borderStyle="round" borderColor={manage ? 'success' : 'subtle'} paddingX={1}>
            <Text wrap="truncate-end">
              <Text weight="bold">{rf ? rf.path : 'card'} </Text>
              {!rf && <Text color="inactive">no listing yet{manage ? ' (r)' : ': needs DevOps or the File Manager'}</Text>}
              {rf && <Text dimColor>{rf.via === 'files' ? 'whole card' : 'GEMDRIVE folder (D: on the ST)'}, {rf.entries.length} entries, {when(rf.at)}, </Text>}
              {rf && <Text color={rf.emu ? 'warning' : 'text'}>{rf.emu ? `from the emulated cartridge ${rf.host ?? '?'}` : `from the cartridge ${rf.host ?? cfg.host}`}</Text>}
            </Text>
            {rf?.entries.slice(0, 16).map(f => (
              <Text wrap="truncate-end">  {f.isDir ? `${f.name}/` : f.name.padEnd(30)}{f.isDir ? '' : <Text dimColor> {size(f.size).padStart(8)}</Text>}</Text>
            ))}
            {rf && rf.entries.length > 16 && <Text dimColor>  +{rf.entries.length - 16} more: /atari {rf.via === 'files' ? 'fm' : 'card'} ls {rf.path}</Text>}
          </Box>
          {c?.apps && c.apps.length > 0 && (
            <Box flexDirection="column" paddingLeft={1} marginTop={1}>
              <Text dimColor>apps on the card</Text>
              {c.apps.map(a => <Text wrap="truncate-end">  {a.name.padEnd(30)} <Text dimColor>{a.version ?? ''}</Text></Text>)}
            </Box>
          )}
          {dev && (
            <Box flexDirection="column" paddingLeft={1} marginTop={1}>
              <Text dimColor wrap="truncate-end">device ({when(dev.at)})  Booster {dev.version ?? '?'}, microSD {dev.sdCard ?? '?'}, signal {dev.signal ?? '?'}, hostname {dev.hostname ?? '?'}</Text>
              <Text dimColor wrap="truncate-end">  boot feature {dev.bootFeature ?? '?'}, microSD bus {dev.sdBaudKb ?? '?'} kHz, WiFi power {dev.wifiPower ?? '?'}, DHCP {dev.dhcp ?? '?'}, newer firmware offered: {dev.newerFirmware === null ? 'unknown' : String(dev.newerFirmware)}</Text>
            </Box>
          )}
          <Text dimColor wrap="wrap">Files: /atari card ls | get | put | mkdir | mv | remove | sync (D: on the ST, either manage app); /atari fm ... reaches the whole card, images on it and downloads (File Manager). Apps and settings: /atari cart apps | catalog | install | info | wifi | set.</Text>
          <Box flexDirection="row" flexWrap="wrap" gap={1} marginTop={1}>
            <Button key="ls-root" hotkey="r" dimColor={!manage} onPress={ls('card', '/')}>D: root</Button>
            <Button key="ls-floppies" hotkey="g" dimColor={!manage} onPress={ls('card', '/FLOPPIES')}>FLOPPIES</Button>
            <Button key="ls-software" hotkey="o" dimColor={!manage} onPress={ls('card', '/SOFTWARE')}>SOFTWARE</Button>
            <Button key="ls-tools" hotkey="t" dimColor={!manage} onPress={ls('card', '/TOOLS')}>TOOLS</Button>
            <Button key="ls-card" hotkey="w" dimColor={realMode !== 'files'} onPress={ls('files', '/')}>Whole card</Button>
            <Button key="apps" hotkey="a" dimColor={!atBooster} onPress={routed('apps', 'cart', 'cart_apps', route => boosterApps($, route))}>Apps</Button>
            <Button key="info" hotkey="n" dimColor={!atBooster} onPress={routed('device info', 'cart', 'cart_info', route => run($, 'booster.py', ['info'], 60000, true, route))}>Device info</Button>
          </Box>
        </Box>
      )
    }

    const libraryPage = async () => {
      const sh = await read($, shelf)
      const l = await read($, library)
      return (
        <Box flexDirection="column" marginTop={1}>
          <Box flexDirection="column" borderStyle="round" borderColor="subtle" paddingX={1}>
            <Text wrap="truncate-end">
              <Text weight="bold">Music software </Text>
              {!sh && <Text color="inactive">not read yet (h)</Text>}
              {sh && <Text dimColor>{sh.titles} titles, {sh.files} files, {size(sh.bytes)} in {sh.root}; {sh.held} held back</Text>}
            </Text>
            {sh && <Text dimColor>  {'category'.padEnd(26)} titles  rig  other  mono      size</Text>}
            {sh?.categories.map(cat => (
              <Text wrap="truncate-end">  {`${cat.category} ${cat.name}`.padEnd(26)} {String(cat.titles).padStart(6)} {String(cat.rig).padStart(4)} {String(cat.other).padStart(6)} {String(cat.mono).padStart(5)} <Text dimColor>{size(cat.bytes).padStart(9)}</Text></Text>
            ))}
          </Box>
          <Text wrap="truncate-end">
            <Text dimColor> on the card </Text>
            {!l && <Text color="inactive">not checked in this session (v)</Text>}
            {l && <Text color={l.complete ? 'success' : 'warning'}>{l.complete ? 'complete' : l.exit === 2 ? 'not reachable' : 'differences'}</Text>}
            {l && <Text dimColor>  {l.files} files, {l.titles} titles; missing {l.missing}, mismatched {l.mismatched}, extra {l.extra}  ({l.scope}, {when(l.at)})</Text>}
          </Text>
          <Text dimColor wrap="wrap">rig = suits the 1040ST with the D-20 or the Juno-60; other = for a synth that is not here; mono = needs the mono monitor. /atari lib titles [SEQ | TRACKER | CHIP | d20 | juno | shareware | ...], /atari lib programs TITLE gives the D: path for a menu entry, /atari lib verify --fix uploads what is missing.</Text>
          <Box flexDirection="row" flexWrap="wrap" gap={1} marginTop={1}>
            <Button key="lib-shelf" hotkey="h" onPress={press('library', () => libStatus($))}>Read library</Button>
            <Button key="lib-verify" hotkey="v" dimColor={!realManage} onPress={press('library verify', () => long($, 'library verify', 'cart', 'library.py', ['verify'], false))}>Verify on card</Button>
          </Box>
        </Box>
      )
    }

    const rigPage = async () => {
      const sh = await read($, shelf)
      const mp = await read($, midi)
      const cards = RIG.filter(x => x.key === 'st' || x.key === 'd20' || x.key === 'juno' || x.key === 'vs1680')
      return (
        <Box flexDirection="column" marginTop={1}>
          {cards.map(card => (
            <Box flexDirection="column" borderStyle="single" borderDimColor paddingX={1}>
              <Text weight="bold">{card.title}</Text>
              {card.lines.map(line => <Text dimColor wrap="wrap">{line}</Text>)}
              {card.key === 'd20' && sh && <Text wrap="wrap"><Text dimColor>in the library for it: </Text>{sh.d20.length ? sh.d20.join(', ') : 'nothing marked'}</Text>}
              {card.key === 'vs1680' && sh && <Text wrap="wrap"><Text dimColor>follow it in the library: </Text>{sh.vs.length ? sh.vs.join('; ') : 'nothing marked yet'}</Text>}
              {card.key === 'vs1680' && <Text wrap="wrap"><Text dimColor>Cubase Lite: </Text>{vsPhrase(CUBASE_LITE_VS.vs, CUBASE_LITE_VS.basis)}{CUBASE_LITE_VS.vs ? '' : ' (no check has been made)'}</Text>}
              {card.key === 'juno' && sh && <Text wrap="wrap"><Text dimColor>in the library for it: </Text>{sh.juno.length ? sh.juno.join(', ') : 'nothing marked'}</Text>}
            </Box>
          ))}
          <Text wrap="truncate-end">
            <Text dimColor> MIDI ports on this host </Text>
            {!mp && <Text color="inactive">not asked yet (m)</Text>}
            {mp && mp.error && <Text color="warning">{mp.error}</Text>}
            {mp && !mp.error && <Text>{mp.ports.length ? mp.ports.join('; ') : 'none: MIDI runs between the ST and the synths'}</Text>}
          </Text>
          <Box flexDirection="row" flexWrap="wrap" gap={1} marginTop={1}>
            <Button key="midi" hotkey="m" onPress={press('midi ports', () => midiPorts($))}>MIDI ports</Button>
            <Button key="rig-lib" hotkey="h" onPress={press('library', () => libStatus($))}>Read library</Button>
          </Box>
        </Box>
      )
    }

    // a pane on another page draws no picture: frames have nothing to repaint
    if (terminal && v !== 'emulator') {
      emu.drawn = null
      emu.want = null
    }
    if (terminal && v !== 'cameras') {
      cams.drawn = null
      cams.want = null
    }
    const page = v === 'studio' ? await studioPage() : v === 'floppies' ? await floppiesPage() : v === 'card' ? await cardPage()
      : v === 'library' ? await libraryPage() : v === 'emulator' ? await emulatorPage() : v === 'cameras' ? await camerasPage()
      : v === 'vs' ? await vsPage() : await rigPage()
    const rc = await read($, remote)

    return (
      <Box flexDirection="column" width={width}>
        <Box flexDirection="row" justifyContent="space-between">
          <Text weight="bold" color="claude">{busy ? SPIN[spin] : '◉'} ATARI 1040ST</Text>
          {tg === 'emu' && (
            <Text weight="bold" color="warning" wrap="truncate-end">
              {emApi ? `target emu: cart, card, st and rc go to the emulated cartridge ${emApi}` : 'target emu: no emulated cartridge answers, so cart, card, st and rc are refused'}
            </Text>
          )}
          <Text dimColor>{VIEW_TITLES[v]}</Text>
        </Box>
        {fb && <Text weight="bold" color="warning" wrap="wrap">{fallbackLine(fb)}</Text>}

        <Box flexDirection="column" borderStyle="round" borderColor={mode === 'devops' || mode === 'files' ? 'success' : mode === 'booster' ? 'suggestion' : 'subtle'} paddingX={1} marginTop={1}>
          <Text wrap="truncate-end">
            <Text weight="bold">SidecarTridge </Text>
            <Text dimColor={!c?.emu} color={c?.emu ? 'warning' : undefined}>{c?.host ?? cfg.host}{c?.emu ? ' (emulated)' : ''}  </Text>
            {!c && <Text color="inactive">not checked yet (c)</Text>}
            {mode === 'devops' && <Text color="success" weight="bold">DevOps {c?.version ?? ''}</Text>}
            {mode === 'devops' && <Text dimColor>  card folder + runner{dv?.ok ? `, up ${clock(dv.uptimeS ?? 0)}` : ''}; Booster needs X on the ST</Text>}
            {mode === 'files' && <Text color="success" weight="bold">File Manager {c?.version ?? ''}</Text>}
            {mode === 'files' && <Text dimColor>  whole card, images, downloads; k returns to Booster</Text>}
            {mode === 'booster' && <Text color="suggestion" weight="bold">Booster {c?.version ?? ''}</Text>}
            {mode === 'booster' && <Text dimColor>  no app running: d DevOps, f File Manager, e studio mode</Text>}
            {c && mode === 'offline' && <Text color="warning" weight="bold">offline</Text>}
            {c && mode === 'offline' && <Text dimColor>  studio mode, another app, or the ST is off; X on a setup screen reaches Booster</Text>}
            {c && mode === 'unknown' && <Text color="warning">{c.detail}</Text>}
          </Text>
          {mode === 'devops' && dv?.ok && (
            <Text dimColor wrap="truncate-end">
              card {dv.fs ?? '?'} {dv.freeB === undefined ? '?' : size(dv.freeB)} free of {dv.totalB === undefined ? '?' : size(dv.totalB)}   runner <Text color={dv.runnerActive ? 'success' : 'warning'}>{dv.runnerActive ? 'active' : 'inactive'}</Text>{dv.runnerBusy ? ' busy' : ''}{dv.lastCommand ? `   last ${dv.lastCommand} exit ${String(dv.lastExit)}` : ''}
            </Text>
          )}
        </Box>

        <Box flexDirection="column" paddingLeft={1}>
          {j.disk && j.totalTracks > 0 && (
            <Text>
              <Text color="suggestion">{bar(frac, Math.max(10, Math.min(40, width - 34)))}</Text>
              <Text> {Math.round(frac * 100)}%  </Text>
              <Text dimColor>{j.okSectors}/{j.totalSectors} sectors  {clock(j.elapsed)}{eta > 0 ? ` eta ${clock(eta)}` : ''}</Text>
            </Text>
          )}
          <Text wrap="truncate-end">
            <Text dimColor>status </Text>
            <Text color={j.error ? 'error' : busy ? 'suggestion' : 'text'}>{j.kind === 'idle' ? j.message : `${j.kind}: ${j.message}`}</Text>
          </Text>
        </Box>

        <Box flexDirection="row" flexWrap="wrap" gap={1} marginTop={1}>
          {VIEWS.map((name, i) => (
            <Button key={`view-${name}`} hotkey={String(i + 1)} variant={v === name ? 'primary' : undefined} dimColor={v !== name} onPress={press('view', () => update($, view, () => name))}>{VIEW_TITLES[name]}</Button>
          ))}
        </Box>
        <Box flexDirection="row" flexWrap="wrap" gap={1}>
          <Button key="cart" hotkey="c" onPress={routed('cartridge status', 'cart', 'cart_status', route => cartStatus($, route))}>Cartridge</Button>
          <Button key="devops" hotkey="d" dimColor={!atBooster} onPress={routed('launch devops', 'cart', 'cart_launch', route => cartLaunch($, 'devops', route))}>DevOps</Button>
          <Button key="files" hotkey="f" dimColor={!atBooster} onPress={routed('launch files', 'cart', 'cart_launch', route => cartLaunch($, 'files', route))}>File Manager</Button>
          {/* studio mode is the studio group's (/atari studio start): the real cartridge whatever the target */}
          <Button key="studio" hotkey="e" dimColor={!realBooster} onPress={press('launch studio', () => cartLaunch($, 'studio'))}>Studio mode</Button>
          <Button key="back" hotkey="k" dimColor={tgMode !== 'files'} onPress={routed('back to Booster', 'cart', 'cart_back', route => cartBack($, route))}>To Booster</Button>
          <Button key="stop" hotkey="s" dimColor={!slot.running && !emuHeld()} onPress={press('stop', () => stopRunning($))}>Stop</Button>
        </Box>

        {page}

        <Box flexDirection="column" marginTop={1}>
          <Text weight="bold">Remote</Text>
          {!rc && <Text color="inactive">  no ACK or screenshot yet</Text>}
          {rc?.ack && <Text wrap="truncate-end">  {rc.ack}</Text>}
          {rc?.png && <Text wrap="wrap">  screenshot {rc.png}</Text>}
        </Box>

        <Box flexDirection="column" marginTop={1}>
          <Text dimColor>log</Text>
          {lines.length === 0 && <Text color="inactive">  nothing yet</Text>}
          {lines.slice(-7).map(line => (
            <Text wrap="truncate-end" color={line.level === 'error' ? 'error' : line.level === 'warn' ? 'warning' : line.level === 'ok' ? 'success' : 'text'}>
              {'  '}{new Date(line.t).toTimeString().slice(0, 8)} {line.text}
            </Text>
          ))}
        </Box>
      </Box>
    )
  }
}
