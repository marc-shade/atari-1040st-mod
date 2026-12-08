// Atari 1040ST: the mod's entry. It registers the /atari command and the atari tool, opens the pane, and hands
// every action to the table in actions.ts. The work itself is done by the Python workers under cfg.workers.
//
// Gaps / not covered: nothing here proves a worker's claim; the workers' own docstrings say what each one checks.
// The pane has no button for anything that deletes, overwrites a disk or restarts a device: those need --yes on
// the command or confirm: true on the tool. Factory reset and firmware upgrade of the cartridge are not offered.
import type { Register } from 'claude-code'

import { ACTIONS, GROUPS, act, command, findSpec, helpText } from './actions'
import type { Input } from './actions'
import { camReconcile, camSessionEnd, camStatus } from './cams'
import { cartStatus, imageShelf, libStatus, menuRun, summary, usbProbe } from './domain'
import { emuSessionEnd, reconcile, targetAtStart, terminalPictures } from './emu'
import { drawPane } from './pane'
import { COMMAND, PANE, TITLE, TOOL, openPane, quietLog, settle } from './state'
import { vsStatus, vsUnwatch } from './vs'

const TOOL_DESCRIPTION =
  'Atari 1040ST: the controls this Linux host has over an Atari 1040ST music workstation (Roland D-20 and Juno-60 on MIDI, a Roland VS-1680 recorder) and its ' +
  'SidecarTridge Multi-device cartridge. The cartridge runs one app at a time: Booster (app manager; launches the others), DevOps ' +
  '(the card folder that is D: on the ST, plus the runner: programs on the ST, drive A:), the File Manager (the whole microSD card, ' +
  'floppy images on it, downloads; it can return to Booster by itself), the Drives Emulator (studio mode: boots STUDIO.ST into the STUDIO ' +
  'menu; no network, so it reads as offline). From DevOps or studio mode Booster needs a key on the ST (X on a setup screen). ' +
  'Actions are GROUP_VERB: cart_* (status, launch, back, apps, catalog, install, update, delete, info, wifi, set, reboot), card_* (status, ls, ' +
  'tree, get, put, mkdir, mv, remove, rm, rmdir, sync), fm_* (status, ls, tree, get, put, mkdir, rm, ren, attr, copy, move, imgls, imgget, ' +
  'imgput, imgrm, imgren, mkst, convert, stx, unzip, fetch, db, dbget), st_* (status, run, log, cd, res, meminfo, adv, adv_meminfo, reset, ' +
  'jump, ramload, image, write), usb_* (probe, image, watch, verify, write), img_* (shelf, info, ls, new, add, extract, rm, mkdir, msa2st, ' +
  'st2msa, compare), menu_* (show, add, set, rm, wait, push, pull), studio_build, studio_start, lib_* (status, titles, programs, verify), ' +
  'probe_* (run, list, show, diff, import, pull: STPROBE, what the ST reports about itself, stored on this host), ' +
  'rc_* (status, shot, key, tap, type, move, click, dclick, drag, batch: ST computer use through REMOTE.ACC; shot returns a PNG path for Read), ' +
  'emu_* (status, start, stop, shot, key, tap, type, move, click, dclick, drag, insert, eject, reset, display, cells: Hatari on this host, ' +
  'an emulated ST shown live in the pane\'s Emulator view and driven like rc_*; one at a time; emu_shot returns a PNG path for Read whose pixels are click coordinates; ' +
  'stop ends it too; emu_start with cart: devops gives it an emulated SidecarTridge running DevOps), ' +
  'cam_* (status, start, stop, show, zoom, shot, events: the two bench cameras on this host, one pointed at the real Atari\'s monitor and one at the VS-1680; ' +
  'cam_shot returns JPEG paths for Read, the way to see what the real ST\'s screen and the recorder\'s display show now; cam_start shows both live in the pane\'s Cameras view; ' +
  'a camera streams to one program at a time, so a busy one is read from the frame file of the program holding it, or reported busy), ' +
  'vs_* (status, build, stage, install, emulator, boot, guide: VS Studio, the program that controls the VS-1680 from the ST (VSTUDIO.PRG), built in its own source folder; ' +
  'vs_emulator (value: start, stop or status) is the VS-1680 emulator: Hatari with VS Studio wired by MIDI to a virtual VS-1680, two windows on this host\'s desktop, its transport, ' +
  '16 tracks and last MIDI packets reported by status and followed live in the pane\'s VS view; vs_install uploads the release to the card and reads it back; ' +
  'vs_boot boots the Emulator view\'s ST from the VS Studio disk), midi_ports, and status, stop, view, rig, help, target. ' +
  'target (to: emu or st) picks the machine cart_*, card_*, st_* and rc_* reach: emu, the emulated cartridge (refused unless an emulator started with cart: devops runs), ' +
  'or st, the real cartridge (the default; set again when the emulator ends, for any reason, and at each session start; after an end nobody asked for, a crash or a reload, ' +
  'the first cart_*, card_*, st_* or rc_* call is refused once and sends nothing, and the call after it reaches the real cartridge); every other group reaches the real devices whatever the target. ' +
  'Call help (optionally with group) for each verb\'s arguments. ' +
  'Disk jobs (st_image, st_write, usb_image, usb_write, usb_verify) start in the background: the pane follows them and status reports ' +
  'the result. Anything that deletes without a backup, overwrites a disk or the ST\'s RAM, replaces or removes an app, changes a ' +
  'cartridge setting or resets a device (st_run of STWRITE and probe_run with rom included) refuses without confirm: true, on the emulated cartridge as on the real one; pass it only when the user has asked for that exact action. ' +
  'Not gated: card_remove (it copies every file to this host first), cart_launch / cart_back (switching the cartridge\'s app ' +
  'restarts the ST as part of the switch), and uploads that replace a file of the same name on the card.'

const FIELD_DOCS: Record<string, { type: string; description: string; items?: { type: string } }> = {
  app: { type: 'string', description: 'cart_launch / install / update / delete: devops, files, studio, dongle, rom, debug, mdnet, or a uuid' },
  key: { type: 'string', description: 'cart_set: HOSTNAME, SD_BAUD_RATE_KB, WIFI_COUNTRY, WIFI_POWER or WIFI_RSSI' },
  value: { type: 'string', description: 'cart_set: the new value; cam_zoom: on or off (nothing switches it); vs_emulator: start, stop or status; vs_ctl: the Studio action (info, page, desk, transport, click, drag, hold, move, release, key, joy, confirm, screen)' },
  confirm: { type: 'boolean', description: 'true to go ahead with an action that deletes, overwrites, replaces an app, changes a cartridge setting or resets a device' },
  remote: { type: 'string', description: 'a path on the card: for card_* inside the GEMDRIVE folder (/FLOPPIES/X.ST is D:\\FLOPPIES\\X.ST), for fm_* on the whole card (/devops/FLOPPIES/X.ST); probe_pull: the report (default /STPROBE.TXT)' },
  to: { type: 'string', description: 'a destination: card_mv the new path; fm_copy / move / imgget / unzip the destination folder; img_add the folder inside the image; target: emu or st' },
  local: { type: 'string', description: 'a file or folder on this host' },
  name: { type: 'string', description: 'st_image: 8.3 stem of the image; fm_ren / fm_imgren: the new name; fm_mkst: the image\'s name' },
  recursive: { type: 'boolean', description: 'fm_rm / fm_imgrm: a folder with everything in it' },
  hidden: { type: 'boolean', description: 'fm_attr: set or clear the hidden attribute' },
  readonly: { type: 'boolean', description: 'fm_attr: set or clear the read-only attribute' },
  dry: { type: 'boolean', description: 'card_sync: only say what would be uploaded' },
  image: { type: 'string', description: 'a floppy image: on this host for usb_* / st_write / img_* (st_write also takes a raw .ST on the card; an .MSA only from this host), on the card for fm_img*; emu_start / emu_insert: an .st or .msa on this host (a bare name is looked for in floppies/ under the data folder), or usb (any letter case) to read the disk in the USB drive first (emu_insert inserts it as a working copy once every sector is read; emu_start starts with it in A: as a working copy); a file named usb is ./usb' },
  imageb: { type: 'string', description: 'emu_start: the image for drive B:' },
  tos: { type: 'string', description: 'emu_start / vs_boot: 1.00 (the default), 1.04, or the path of a TOS ROM image on this host' },
  mono: { type: 'boolean', description: 'emu_start: the mono monitor (640 x 400) instead of colour' },
  mem: { type: 'number', description: 'emu_start: MB of RAM, 1 (the default), 2 or 4' },
  floppy: { type: 'boolean', description: 'emu_start: boot from A: like a real ST (A:\\AUTO runs; no REMOTE.ACC, so no mouse verbs) instead of from C: with REMOTE.ACC' },
  copy: { type: 'boolean', description: 'emu_start / emu_insert: mount working copies the ST may write, instead of the image write-protected' },
  fps: { type: 'number', description: 'emu_start: pictures a second sent to the pane, 1 to 15 (default 10)' },
  cart: { type: 'string', description: 'emu_start: devops gives the emulator an emulated SidecarTridge running DevOps (boots from A:, 1 MB only; its card is emu/card under the data folder; needs cart/devops.rom there)' },
  latency: { type: 'number', description: 'emu_start with cart: ms the emulated cartridge waits before each answer, 0 to 10000' },
  mute: { type: 'number', description: 'emu_start with cart: the Nth command (from 1) gets no answer, so the ST\'s timeout path runs' },
  drive: { type: 'string', description: 'emu_insert / emu_eject: a (the default) or b' },
  tousb: { type: 'boolean', description: 'emu_eject: after the eject, write the drive\'s working copy to the disk in the USB drive with every track read back (replaces that disk, so it needs confirm: true; a write-protected or empty drive is refused and nothing is ejected)' },
  cold: { type: 'boolean', description: 'emu_reset: a cold reset (memory cleared, as at power on) instead of warm' },
  display: { type: 'string', description: 'emu_display: auto (the default: the terminal decides), pixels (kitty, Ghostty) or cells (any terminal)' },
  style: { type: 'string', description: 'emu_cells: quad (the default: 2 x 2 solid blocks a cell), braille (2 x 4 dots: finest, but dotted in most terminal fonts) or half (top and bottom halves: coarsest)' },
  inner: { type: 'string', description: 'a path inside an image' },
  other: { type: 'string', description: 'img_compare: the second image; probe_diff: the second report (default latest)' },
  folder: { type: 'string', description: 'fm_mkst / fm_fetch / fm_dbget: the folder on the card; img_shelf: a folder on this host' },
  kind: { type: 'string', description: 'fm_mkst: 360KB, 720KB, 1.44MB or 2.88MB; img_new: 720, 360, 800, 400, 820 or 410' },
  label: { type: 'string', description: 'fm_mkst / img_new: the volume label' },
  rw: { type: 'boolean', description: 'fm_mkst: make a .st.rw image the Drives Emulator can write to' },
  url: { type: 'string', description: 'fm_fetch: an http URL the cartridge downloads' },
  words: { type: 'string', description: 'fm_db: words every hit\'s name must hold; only the database file of the first word\'s first letter is searched' },
  dbpath: { type: 'string', description: 'fm_dbget: the path of a fm_db hit' },
  path: { type: 'string', description: 'st_run: the program on the card, such as /TOOLS/STIMAGE.TOS; st_cd: a folder' },
  cmdline: { type: 'string', description: 'st_run: the program\'s command line' },
  seconds: { type: 'number', description: 'st_log / usb_watch: how long; menu_wait: the countdown before entry 1 starts; probe_run: how long to listen on MIDI in (default 2, 0 to 60)' },
  rez: { type: 'string', description: 'st_res: low or med' },
  address: { type: 'string', description: 'st_jump / st_ramload: an address in the ST\'s RAM, such as 0x40000' },
  size: { type: 'number', description: 'st_ramload: bytes to load when not the whole file' },
  out: { type: 'string', description: 'usb_image / img_new / img_msa2st / img_st2msa: the file to write; img_extract: the folder to fill; rc_shot / emu_shot / gem_shot / vs_ctl screen: optional host PNG path; cam_shot: optional host JPEG path (one camera)' },
  format: { type: 'boolean', description: 'st_write: format each track before writing it (9 or 10 sectors per track)' },
  noverify: { type: 'boolean', description: 'st_write / usb_write: skip the read-back of each track' },
  files: { type: 'array', items: { type: 'string' }, description: 'img_add: host files to copy onto the image' },
  entry: { type: 'string', description: 'menu_add / menu_set: "Label=D:\\DIR\\PROG.PRG"' },
  index: { type: 'number', description: 'menu_set / menu_rm: the entry number, 1 to 9' },
  card: { type: 'boolean', description: 'menu_show: also fetch the card\'s copy and compare' },
  fix: { type: 'boolean', description: 'lib_verify: upload what is missing or differs' },
  category: { type: 'string', description: 'lib_verify: one category, such as SEQ' },
  title: { type: 'string', description: 'lib_programs / lib_verify: one title, as DIR or CAT/DIR' },
  filter: { type: 'string', description: 'lib_titles: a category, any | d20 | juno | other, mono, shareware, part of a title, or all' },
  view: { type: 'string', description: 'view: studio, floppies, card, library, rig, emulator, cameras or vs' },
  cam: { type: 'string', description: 'cam_start / cam_show / cam_shot: both (the default), atari (the camera on the Atari\'s monitor) or roland (the one on the VS-1680)' },
  zoom: { type: 'boolean', description: 'cam_start / cam_shot: cut the picture to the camera\'s subject (the monitor\'s screen, the recorder\'s display)' },
  limit: { type: 'number', description: 'cam_events: how many of the screen watcher\'s last events, 1 to 200 (default 12)' },
  menu: { type: 'boolean', description: 'vs_install: also add "VS Studio" to the STUDIO menu when it has no such entry, and push the list to the card' },
  sync: { type: 'string', description: 'vs_emulator start, vs_boot, emu_start with vs1680: Clock (the default) or MTC, what the virtual VS-1680 sends' },
  vs1680: { type: 'boolean', description: 'emu_start: wire the ST\'s MIDI ports to a VS-1680 model with no window (VS Studio\'s virtual recorder); the VS view follows it' },
  level: { type: 'number', description: 'probe_run: 1 (ROM, OS, memory, vectors, speed, video, ports, drives, MIDI) or 2 (the default: also guarded hardware reads, the CPU type, drive A:\'s boot sector)' },
  screenshot: { type: 'boolean', description: 'probe_run: also keep the ST\'s screen as a PNG beside the report' },
  rom: { type: 'boolean', description: 'probe_run: probe the ROM TOS that is running instead of starting EmuTOS: no file on the card, no screenshot, and STPROBE restarts the ST when it is done' },
  report: { type: 'string', description: 'probe_show / probe_diff: a stored report: latest, -2, a source name such as hatari-tos100, a stored name, or a file' },
  all: { type: 'boolean', description: 'probe_diff: also compare timers, clocks and measured rates' },
  source: { type: 'string', description: 'probe_import / probe_pull: the name the report is stored under, such as studio or hatari-tos100' },
  x: { type: 'integer', description: 'rc_* / emu_* / gem_* move, click, dclick, drag, gem_launch, vs_ctl click/drag: horizontal pixel coordinate from the rc_shot / emu_shot PNG, at least 0' },
  y: { type: 'integer', description: 'rc_* / emu_* / gem_* move, click, dclick, drag, gem_launch, vs_ctl click/drag: vertical pixel coordinate from the rc_shot / emu_shot PNG, at least 0' },
  x2: { type: 'integer', description: 'rc_drag / emu_drag: destination horizontal pixel coordinate, at least 0' },
  y2: { type: 'integer', description: 'rc_drag / emu_drag: destination vertical pixel coordinate, at least 0' },
  text: { type: 'string', description: 'rc_type / emu_type / gem_type: non-empty text to type; vs_ctl: the page, desk, transport or key name, the joystick inputs or "yes record" for confirm' },
  scancode: { type: 'string', description: 'rc_key / rc_tap / emu_key / emu_tap / gem_tap: Atari key scancode, one or two hex digits' },
  edge: { type: 'string', description: 'rc_key / emu_key: down (press) or up (release)' },
  mods: { type: 'string', description: 'rc_tap / emu_tap: optional modifier letters s (Shift), c (Control), a (Alternate), e.g. sc' },
  button: { type: 'string', description: 'rc_click / emu_click: left (default) or right' },
  link: { type: 'string', description: 'gem_* / vs_ctl: the relay folder to use (default ATARI_VS_LINK, else the one live relay of ~/vs-studio-link, ~/vs-wifi-link and a vs emulator started with control)' },
  ref: { type: 'string', description: 'vs_build: the branch, tag or commit of VS Studio\'s repository to build (default main)' },
  control: { type: 'boolean', description: 'vs_emulator start: boot the SidecarTridge control build (VSCTRL.ST) with an emulated cartridge and its relay, for gem_* and vs_ctl' },
  commands: { type: 'array', items: { type: 'string' }, description: 'rc_batch / gem_batch: raw protocol commands, one non-empty line per string; vs_ctl: the words after its action (page arrange, click 112 5, joy up fire)' },
  group: { type: 'string', description: `help: one of ${GROUPS.map(g => g.key).join(', ')}` },
}

export const register: Register = (on, options) => {
  // Where the cartridge, the data folder, the library and the workers are: settle() works it out once, from these
  // options, the per-machine settings file and the defaults. Every hook waits for it before any worker runs.
  on('session.start', async ($, e, next) => {
    await settle($, options)
    await $.command.register({
      name: COMMAND,
      description: 'Atari 1040ST: the cartridge and its apps, the card, the DevOps runner, ST computer use, an emulated ST (Hatari), floppies (drive A:, USB, images), the STUDIO menu, the music library, the bench cameras, VS Studio and the VS-1680 emulator',
      argumentHint: 'status | cart | card | fm | st | probe | rc | emu | cam | vs | gem | usb | img | menu | studio | lib | midi | rig | view | target emu|st | stop | help [group]',
    })
    await $.tool.register({
      name: TOOL,
      description: TOOL_DESCRIPTION,
      inputSchema: { type: 'object', properties: { action: { type: 'string', enum: [...ACTIONS] }, ...FIELD_DOCS }, required: ['action'] },
      isDeferred: false,
    })
    const started = await next(e)
    // which picture this terminal takes, read once; an atom an earlier copy of the mod left running is stopped
    void terminalPictures($).catch(err => quietLog($, `emulator terminal: ${String(err)}`))
    await reconcile($).catch(err => quietLog($, `emulator reconcile: ${String(err)}`))
    await camReconcile($).catch(err => quietLog($, `cameras reconcile: ${String(err)}`))
    // every session begins on the real cartridge (a target left on emu would otherwise only be refused)
    await targetAtStart($).catch(err => quietLog($, `target at session start: ${String(err)}`))
    // Fire and forget: the pane waits undrawn on a narrow terminal; these fill it. Each can outlive the session
    // (a test's teardown, a reload); a late failure goes to the debug log.
    void $.ui.open({ id: PANE, title: TITLE }).catch(err => quietLog($, `ui.open: ${String(err)}`))
    void cartStatus($).catch(err => quietLog($, `startup cartridge status: ${String(err)}`))
    void menuRun($, ['show']).catch(err => quietLog($, `startup menu: ${String(err)}`))
    void libStatus($).catch(err => quietLog($, `startup library: ${String(err)}`))
    void imageShelf($).catch(err => quietLog($, `startup image shelf: ${String(err)}`))
    void usbProbe($).catch(err => quietLog($, `startup usb probe: ${String(err)}`))
    void camStatus($).catch(err => quietLog($, `startup cameras: ${String(err)}`))
    void vsStatus($).catch(err => quietLog($, `startup vs studio: ${String(err)}`))
    return started
  })

  // The matchers are literals so the engine's scan can read them: COMMAND, the tool's full name, PANE.
  on('command.run', { command: 'atari' }, async ($, e) => {
    await settle($, options)
    await reconcile($).catch(err => quietLog($, `emulator reconcile: ${String(err)}`))
    await camReconcile($).catch(err => quietLog($, `cameras reconcile: ${String(err)}`))
    const text = await command($, e.args).catch(err => `/atari failed: ${String(err)}`)
    if (text !== undefined) return { text }
    // the person's own command is behind this open, so the engine seats the pane at any width; where it still
    // does not (no surface draws panes), the reply says that instead of claiming an open
    const opened = await openPane($)
    const head = opened.isPlaced ? `${TITLE} pane opened.` : `${TITLE} pane not on screen: ${opened.reason}.`
    return { text: `${head}\n${await summary($).catch(err => `summary failed: ${String(err)}`)}` }
  })

  on('tool.call', { tool: 'mcp__atari-1040st__atari' }, async ($, e) => {
    await settle($, options)
    await reconcile($).catch(err => quietLog($, `emulator reconcile: ${String(err)}`))
    await camReconcile($).catch(err => quietLog($, `cameras reconcile: ${String(err)}`))
    const input = e as unknown as Input
    const sp = findSpec(String(input.action ?? ''))
    // The engine wants text (or content blocks) back from a plugin tool, not an object.
    if (!sp) return { result: `unknown action "${String(input.action)}".\n\n${helpText()}` }
    return { result: await act($, sp, input).catch(err => `${String(input.action)} failed: ${String(err)}`) }
  })

  // The emulator child outlives turns, not the session: ask serve to end (it takes Hatari with it), then end the child.
  // The camera feed likewise, which frees the cameras. The VS-1680 emulator is a desktop unit of the user's: it stays.
  on('session.end', async ($, e, next) => {
    await emuSessionEnd($).catch(err => quietLog($, `emulator at session end: ${String(err)}`))
    await camSessionEnd($).catch(err => quietLog($, `cameras at session end: ${String(err)}`))
    vsUnwatch()
    return next(e)
  })

  on('ui.render', { component: 'Pane', requestId: 'atari-1040st' }, async ($, e) => {
    await settle($, options)
    return drawPane($, e)
  })
}
