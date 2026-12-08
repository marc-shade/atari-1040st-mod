// Type contract of the atari-1040st mod: every value it keeps in $.state.

/**
 * Which app the cartridge runs, as far as the network can tell. `devops` answers the DevOps API
 * (card folder + the runner), `files` is the File and Download manager (whole card, image tools,
 * a network route back to Booster), `booster` is the app manager between apps, `offline` is
 * anything without network: the Drives Emulator in studio mode, another app, or the ST off.
 */
export type CartridgeMode = 'devops' | 'files' | 'booster' | 'offline' | 'unknown'

/** The page of the pane. */
export type AtariView = 'studio' | 'floppies' | 'card' | 'library' | 'rig' | 'emulator' | 'cameras' | 'vs'

/** How the host-side worker reaches the USB floppy's block device. */
export type DiskRunner = 'direct' | 'sudo' | 'ssh-loopback' | 'none' | 'unknown'

/** Which drive the track map shows: the USB drive on this host, or the Atari's own drive A:. */
export type DiskSource = 'usb' | 'atari'

/** What the track map is following. */
export type DiskOp = 'read' | 'write' | 'verify'

export type UsbDrive = {
  dev: string
  model: string
  usbId: string
  usbPath: string
  speedMbps: string
} | null

export type DiskMedia = {
  /** 'formatted' | 'unformatted' | 'none' | 'unknown' | 'error' as the drive reports it */
  media: string
  label: string
  density?: 'HD' | 'DD'
  blocks?: number
  writeProtect: boolean | null
  cylinders?: number
  heads?: number
  spt?: number
  at: number
} | null

export type TrackState = 'pending' | 'active' | 'ok' | 'partial' | 'fail'

export type DiskTrack = { s: TrackState; ok: number; total: number }

/** The geometry and the kind of job the track map was last filled by. */
export type DiskMap = {
  op: DiskOp
  source: DiskSource
  cylinders: number
  heads: number
  spt: number
} | null

export type AtariJob = {
  /** 'idle' or the name of the running job ('usb image', 'atari write', 'library verify', ...) */
  kind: string
  message: string
  error?: string
  /** true while the job fills the track map */
  disk: boolean
  phase: number
  doneTracks: number
  totalTracks: number
  okSectors: number
  totalSectors: number
  elapsed: number
  startedAt: number
}

/** The last finished disk job: an image read, a write or a compare. */
export type DiskResult = {
  op: DiskOp
  source: DiskSource
  /** 'complete' | 'partial' | 'identical' | 'different' */
  verdict: string
  okSectors: number
  totalSectors: number
  /** the image file on this host */
  path: string
  /** the image's path on the card, when the job put or read it there */
  remote?: string
  detail: string
  listing: string[]
  elapsed: number
  at: number
} | null

export type LogLine = { t: number; text: string; level: 'info' | 'warn' | 'error' | 'ok' }

/** What the DevOps API last reported (devops mode only). */
export type DevopsState = {
  host: string
  ok: boolean
  version?: string
  uptimeS?: number
  wifiUp?: boolean
  freeB?: number
  totalB?: number
  fs?: string
  runnerActive?: boolean
  runnerBusy?: boolean
  cwd?: string
  lastCommand?: string
  lastExit?: number | null
  error?: string
  /** true when the emulated cartridge (/atari target emu) reported it; the host is then its 127.0.0.1:PORT */
  emu?: boolean
  at: number
} | null

export type CardEntry = { name: string; size: number; isDir: boolean }

/** The last folder listing: `card` paths are the GEMDRIVE folder (D: on the ST), `files` paths the whole microSD card. */
export type CardListing = {
  path: string
  via: 'card' | 'files'
  entries: CardEntry[]
  /** the cartridge the listing came from (a worker's --host), and whether it is the emulated one */
  host?: string
  emu?: boolean
  at: number
} | null

export type CartridgeApp = { uuid: string; name: string; version?: string }

export type CartridgeState = {
  host: string
  mode: CartridgeMode
  version?: string
  detail: string
  /** the apps installed on the card, when Booster listed them */
  apps?: CartridgeApp[]
  /** true when the emulated cartridge (/atari target emu) reported it */
  emu?: boolean
  at: number
} | null

/** What Booster's pages said about the device (Booster only). */
export type DeviceInfo = {
  version?: string
  sdCard?: string
  signal?: string
  hostname?: string
  bootFeature?: string
  sdBaudKb?: string
  wifiPower?: string
  wifiCountry?: string
  dhcp?: string
  newerFirmware: boolean | null
  at: number
} | null

/** One line of the STUDIO boot menu: `Label=D:\DIR\PROG.PRG`. */
export type StudioEntry = { n: number; label: string; path: string }

export type StudioMenu = {
  /** the master list on this host */
  file: string
  /** the copy STUDIO.PRG reads at boot */
  remote: string
  /** seconds before entry 1 starts by itself (0 = no countdown) */
  wait: number
  entries: StudioEntry[]
  /** true when the card's copy has the same bytes, false when it differs, undefined when it was not fetched */
  cardSame?: boolean
  source: string
  at: number
} | null

/** The last check of the music library against the card (library.py verify). */
export type LibraryCheck = {
  files: number
  titles: number
  listed: number
  unlistable: number
  byDownload: number
  missing: number
  mismatched: number
  extra: number
  fixedOk?: number
  fixedFailed?: number
  complete: boolean
  fix: boolean
  exit: number
  scope: string
  report?: string
  at: number
} | null

export type ShelfCategory = {
  category: string
  name: string
  titles: number
  files: number
  bytes: number
  /** titles that suit the rig (1040ST, D-20, Juno-60) */
  rig: number
  /** titles for a synth that is not in the rig */
  other: number
  /** titles that need the mono monitor */
  mono: number
}

/** The library as it sits on this host (library.py status). */
export type LibraryShelf = {
  root: string
  titles: number
  files: number
  bytes: number
  held: number
  categories: ShelfCategory[]
  /** titles the table marks for the D-20, and for the Juno-60, as "Title (licence)" */
  d20: string[]
  juno: string[]
  /** titles that follow a Roland VS-1680's MIDI clock, as "Title: follows clock and song position (Hatari)" */
  vs: string[]
  /** the same titles by program (the D: path the title event carries), for matching STUDIO menu entries; vs is spp or clock */
  vsPrograms: { program: string; title: string; vs: string; basis: string }[]
  at: number
} | null

/** The floppy images on this host (stdisk.py shelf). */
export type ImageShelf = {
  folder: string
  count: number
  images: { name: string; bytes: number; mtime: number; geometry?: string }[]
  at: number
} | null

/** The MIDI ports ALSA shows on this host. */
export type MidiPorts = { ports: string[]; error?: string; at: number } | null

/** The last ACK from REMOTE.ACC and the last screenshot saved on this host. */
export type RemoteState = { ack?: string; png?: string } | null

/** How the Emulator view draws the screen: pixels (an Image, kitty or Ghostty), cells (a Raster, any terminal), or auto. */
export type EmuDisplay = 'auto' | 'pixels' | 'cells'

/**
 * The cell picture's glyphs, two colours a cell: quad (2 x 2 solid blocks, the default), braille (2 x 4 dots: finest,
 * but dotted in most terminal fonts) or half (U+2580, upper and lower half: coarsest).
 */
export type EmuStyle = 'quad' | 'braille' | 'half'

/**
 * The emulated ST (Hatari under scripts/emu.py serve), as its sparse events said it. Frames never pass through here:
 * the pane is repainted by $.ui.blit from the files serve writes. `state` is `running` only while the mod holds a
 * live serve child; the pane checks that too, so a reload never shows a dead emulator as running.
 */
/** Which bench camera the Cameras view shows. */
export type CamShow = 'both' | 'atari' | 'roland'

/** One bench camera as the camera worker last reported it. */
export type CameraFeed = {
  name: string
  /** live: frames arrive; waiting: opening; busy: another program holds the device; absent: no device; free: nothing reads it */
  state: 'live' | 'waiting' | 'busy' | 'absent' | 'error' | 'free'
  /** who the frames come from: 'own' (the worker's capture), 'watcher' (camera.sh) or 'viewer' (atari-cams) */
  source?: string
  /** why there is no picture, in the worker's words */
  detail?: string
  /** the program holding the device, when one was seen */
  holder?: string
  at: number
}

/** The bench cameras: the feed the mod holds, what it shows, and each camera's last reported state. */
export type CamerasState = {
  state: 'off' | 'starting' | 'running' | 'stopped'
  show: CamShow
  /** each picture cut to its camera's subject (the monitor's screen, the recorder's display) */
  zoom: boolean
  pid?: number
  reason?: string
  error?: string
  feeds: Record<string, CameraFeed>
  /** the JPEGs of the last `cam shot` */
  shots?: string[]
  at: number
}

/** A file of the VS Studio build. */
export type VsFile = { path: string; bytes: number; sha256: string; mtime: number }

/** VS Studio (the VS-1680 controller for the ST) as its source folder holds it; null until asked. */
export type VsStudio = {
  dir: string
  found: boolean
  /** the ref and commit of VS Studio's repository this build was exported from (vs build), absent for a folder built in place */
  ref?: { ref: string; sha: string; date: string; subject: string }
  /** the SidecarTridge control disk (VSCTRL.ST with GEMCTL.ACC) beside the build */
  control?: VsFile
  prg?: VsFile
  image?: VsFile
  /** source files changed after the program was built */
  stale: string[]
  missingTools: string[]
  /** the copy in floppies/ under the data folder, and whether it is this build */
  staged?: VsFile
  stagedSame: boolean
  release?: string
  releaseFiles: number
  /** the VS-1680 emulator (Hatari with VS Studio beside the virtual recorder): systemd's word for its unit */
  emulator: string
  manual?: string
  results?: string
  /** what the last install to the card did, in words */
  card?: string
  at: number
} | null

/** One track of the virtual VS-1680. */
export type VsTrack = { level: number; pan: number; status: string; take: number; meter?: number }

/** One MIDI packet the virtual VS-1680 logged; RX is from the Atari, TX to it. */
export type VsPacket = { seq: number; direction: string; message: string; hex: string }

/** The virtual VS-1680 of the running emulator, as it last wrote itself to its run folder; null with none running. */
export type VsRecorder = {
  runDir: string
  /** bench: the desktop VS-1680 emulator (a user unit); embedded: the model on the mod's emulated ST (emu start --vs1680) */
  source?: 'bench' | 'embedded'
  mode: string
  seconds: number
  device: number
  sync: string
  rx: number
  tx: number
  tracks: VsTrack[]
  traffic: VsPacket[]
  at: number
} | null

export type EmulatorState = {
  state: 'off' | 'starting' | 'running' | 'stopped'
  /** why it stopped, or why it did not start, in words */
  reason?: string
  /** the last error serve reported */
  error?: string
  /** serve's exit code, once it ended */
  code?: number | null
  /** Hatari's process id */
  pid?: number
  tos?: string
  rom?: string
  romCrc?: string
  /** 'color' | 'mono' */
  monitor?: string
  /** MB of RAM */
  mem?: number
  /** 'hd' (TOS boots from C:, REMOTE.ACC loads, mouse verbs work) | 'floppy' (boots from A: like a real ST) */
  boot?: string
  /** the image in A: and B: (a working copy's path under --copy), null for an empty drive */
  a?: string | null
  b?: string | null
  /** the start's --copy: true when the drives started with writable working copies */
  copy?: boolean
  /** each drive's own: true a writable working copy, false write-protected, null empty (from serve's events) */
  aCopy?: boolean | null
  bCopy?: boolean | null
  /** serve's run folder and frame folder */
  run?: string
  frames?: string
  /** pictures a second serve sent, emulated seconds per wall second, and whether REMOTE.ACC answers */
  fps?: number
  speed?: number
  accessory?: string
  display: EmuDisplay
  style: EmuStyle
  /**
   * true once `emu cells` chose `style`. A value stored before quad existed has none, and its braille was that
   * version's default, so it reads as quad (cellStyle in hooks/emu.ts); its half was always chosen and holds.
   */
  styleSet?: boolean
  /** the newest screenshot PNG on this host */
  shot?: string
  /** the emulated SidecarTridge of a start with --cart, as serve's running and status events report it; none without one */
  cart?: EmulatedCart
  at: number
}

/**
 * The emulated cartridge (scripts/cartemu.py inside serve): its app and build, the mode the setup screen left it in,
 * the host folder that is its card (drive D: on the emulated ST), the HTTP interface the workers reach it on, and what
 * the emulation leaves out.
 */
export type EmulatedCart = {
  app: string
  version?: string
  /** 'setup' (the setup screen) | 'gemdrive' (G pressed) | 'runner' (U pressed, or the countdown) */
  mode: string
  card: string
  /** 127.0.0.1:PORT; none while serve has no interface up */
  api?: string
  latencyMs: number
  /** the command numbers (from 1) that get no answer */
  muted: number[]
  /** commands the cartridge has seen, the muted ones included */
  commands?: number
  notEmulated: string[]
}

/**
 * Which machine the cart, card, st and rc verbs reach: `st`, the real cartridge at the configured address (the
 * default), or `emu`, the emulated cartridge of the running emulator. Every other group reaches the real devices
 * whatever the target. Set back to `st` when the emulator ends, for any reason, and at each session start.
 */
export type AtariTarget = 'st' | 'emu'

/**
 * The emulator ended while the target was emu, without /atari emu stop (a crash, serve's own end, a reload): when the
 * mod saw it and why. The first cart, card, st or rc action after it is refused once (`refused` names it); the pane
 * shows the line until that action is repeated or an emulator starts.
 */
export type TargetFallback = { at: number; cause: string; refused?: string } | null

declare module 'claude-code' {
  interface PluginState {
    'atari-1040st': {
      view: Shaped<AtariView>
      cartridge: Shaped<CartridgeState>
      device: Shaped<DeviceInfo>
      devops: Shaped<DevopsState>
      listing: Shaped<CardListing>
      menu: Shaped<StudioMenu>
      library: Shaped<LibraryCheck>
      shelf: Shaped<LibraryShelf>
      images: Shaped<ImageShelf>
      midi: Shaped<MidiPorts>
      remote: Shaped<RemoteState>
      drive: Shaped<UsbDrive>
      media: Shaped<DiskMedia>
      tracks: Shaped<DiskTrack[]>
      map: Shaped<DiskMap>
      job: Shaped<AtariJob>
      result: Shaped<DiskResult>
      runner: Shaped<DiskRunner>
      log: Shaped<LogLine[]>
      emulator: Shaped<EmulatorState>
      target: Shaped<AtariTarget>
      cameras: Shaped<CamerasState>
      vstudio: Shaped<VsStudio>
      vsrecorder: Shaped<VsRecorder>
      fallback: Shaped<TargetFallback>
    }
  }
}
