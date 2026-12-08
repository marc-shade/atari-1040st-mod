// Tests of VS Studio and the VS-1680 emulator: the vs verbs, the build as the VS view shows it, the release on the
// card, the STUDIO menu entry, the emulated ST booted from the disk, and the virtual recorder followed live.
//
// Gaps / not covered: scripts/vstudio.py does not run inside the kit; every vstudio.py line in CAP was printed by the
// real worker (2026-12-06, by a capture script that runs it with the argv and environment the mod builds):
// status, stage and emulator status against the real source folder with the VS-1680 emulator running; build against a
// copy of that folder and against an empty one. Only the folders are rewritten to this test's HOME. NOT captured,
// written from the workers' own emit calls: the answer to `emulator stop` (the running emulator was the user's and
// was left alone), card.py's `transfer` line for an upload (no upload was made to the real card), and the recorder
// state the live read returns (the captured one with the transport moved). emu.py's refusal is the line
// hooks/emu.test.tsx captured. Whether the ST starts the uploaded program is not seen from any test.
import type { On } from 'claude-code'
import { expect, mock, test } from 'claude-code/testing'
import type { Engine } from 'claude-code/testing'

import { fullReadArgs } from './vs'

const TYPED = { origin: { kind: 'composer' }, presentation: { isFullscreen: true, columns: 170 } } as const
const TOOL = 'mcp__atari-1040st__atari'
const START = { cwd: '/', surface: 'terminal', isInteractive: true } as const
const PANE = {
  plugin: 'atari-1040st',
  component: 'Pane',
  requestId: 'atari-1040st',
  props: { title: 'Atari 1040ST', isFocused: false, bodyColumns: 110, placement: 'dock', scroll: { offset: 0, bodyRows: 70 }, view: {} },
} as const

// ---------------------------------------------------------------- the workers' lines

const CAP = {
  vs_status: { argv: ["vstudio.py", "status"], code: 0, lines: [
    "{\"dir\": \"/home/user/atari-st/vs1680\", \"found\": true, \"prg\": {\"path\": \"/home/user/atari-st/vs1680/VSTUDIO.PRG\", \"bytes\": 51017, \"sha256\": \"d73841363c1978842a3539d203983ebcbfd5eec04f59b5de1f2a89377266ac9b\", \"mtime\": 1796568011}, \"image\": {\"path\": \"/home/user/atari-st/vs1680/VSTUDIO.ST\", \"bytes\": 737280, \"sha256\": \"8e6bc064aef8d8b348cbfe32d315a54d4ea8a69ba0cd6b6766cecae08b5c9197\", \"mtime\": 1796568011}, \"stale\": [], \"missing_tools\": [], \"builder\": true, \"staged\": {\"path\": \"/home/user/atari-st/floppies/VSTUDIO.ST\", \"bytes\": 737280, \"sha256\": \"8e6bc064aef8d8b348cbfe32d315a54d4ea8a69ba0cd6b6766cecae08b5c9197\", \"mtime\": 1796574942}, \"staged_same\": true, \"release\": \"/home/user/atari-st/vstudio/release\", \"release_files\": 15, \"emulator\": \"active\", \"manual\": \"/home/user/atari-st/vs1680/STUDIO.TXT\", \"results\": \"/home/user/atari-st/vs1680/HATARI-RESULTS.md\", \"ev\": \"vstudio\", \"t\": 1796575109.769}",
    "{\"text\": \"VS Studio in /home/user/atari-st/vs1680\", \"ev\": \"log\", \"t\": 1796575109.769}",
    "{\"text\": \"  VSTUDIO.PRG  51017 bytes, built 2026-12-06 09:40, sha256 d73841363c1978842a3539d203983ebcbfd5eec04f59b5de1f2a89377266ac9b\", \"ev\": \"log\", \"t\": 1796575109.769}",
    "{\"text\": \"  VSTUDIO.ST   737280 bytes, built 2026-12-06 09:40, sha256 8e6bc064aef8d8b348cbfe32d315a54d4ea8a69ba0cd6b6766cecae08b5c9197\", \"ev\": \"log\", \"t\": 1796575109.769}",
    "{\"text\": \"  sources: none changed since that build\", \"ev\": \"log\", \"t\": 1796575109.769}",
    "{\"text\": \"  staged: /home/user/atari-st/floppies/VSTUDIO.ST is this build; its 15 files are in /home/user/atari-st/vstudio/release\", \"ev\": \"log\", \"t\": 1796575109.769}",
    "{\"text\": \"  builder tools: all found\", \"ev\": \"log\", \"t\": 1796575109.77}",
    "{\"text\": \"  VS-1680 emulator: active (/atari vs emulator status shows the recorder)\", \"ev\": \"log\", \"t\": 1796575109.77}",
  ] },
  vs_stage: { argv: ["vstudio.py", "stage"], code: 0, lines: [
    "{\"image\": \"/home/user/atari-st/floppies/VSTUDIO.ST\", \"sha256\": \"8e6bc064aef8d8b348cbfe32d315a54d4ea8a69ba0cd6b6766cecae08b5c9197\", \"release\": \"/home/user/atari-st/vstudio/release\", \"files\": [\"DESKTOP.INF\", \"MT_PRO/ABOUTMTP.TXT\", \"MT_PRO/DEFAULT.MTS\", \"MT_PRO/DEMOSONG.MTS\", \"MT_PRO/MTPREFS.MTP\", \"MT_PRO/MTPRO.RSC\", \"MT_PRO/MTPRO.TXT\", \"MT_PRO/MTPRO36.PRG\", \"MT_PRO/ROUNDS.MTS\", \"MT_PRO/SKY.MTS\", \"START.TXT\", \"STUDIO.TXT\", \"VSREMOTE.TOS\", \"VSTUDIO.PRG\", \"VSTUDIO.RSC\"], \"ev\": \"vs_staged\", \"t\": 1796575109.838}",
    "{\"text\": \"staged /home/user/atari-st/floppies/VSTUDIO.ST (sha256 8e6bc064aef8d8b348cbfe32d315a54d4ea8a69ba0cd6b6766cecae08b5c9197) and its 15 files in /home/user/atari-st/vstudio/release\", \"ev\": \"log\", \"t\": 1796575109.841}",
  ] },
  vs_emulator_status: { argv: ["vstudio.py", "emulator", "status"], code: 0, lines: [
    "{\"state\": \"active\", \"unit\": \"atari-vs-virtual-bench\", \"run_dir\": \"/home/user/.local/state/atari-vs1680/session.8p4qoo9x\", \"recorder\": {\"mode\": \"Stopped\", \"seconds\": 0, \"device\": 17, \"rx_bytes\": 378, \"tx_bytes\": 657, \"sync\": \"Clock\", \"clock_pulses\": 0, \"mtc_pieces\": 0, \"locators\": [null, null, null, null, null, null, null, null], \"tracks\": [{\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1}], \"written\": 1796523394.817}, \"traffic\": [{\"seq\": 47, \"direction\": \"RX\", \"message\": \"Read 1 at 02 10 3f\", \"hex\": \"f0 41 10 00 0e 11 02 10 3f 00 00 01 2e f7\", \"time\": 1796523394.7560158}, {\"seq\": 48, \"direction\": \"TX\", \"message\": \"Parameter reply\", \"hex\": \"f0 41 10 00 0e 12 02 10 3f 64 4b f7\", \"time\": 1796523394.7561014}, {\"seq\": 49, \"direction\": \"RX\", \"message\": \"Read 1 at 02 10 55\", \"hex\": \"f0 41 10 00 0e 11 02 10 55 00 00 01 18 f7\", \"time\": 1796523394.7768292}, {\"seq\": 50, \"direction\": \"TX\", \"message\": \"Parameter reply\", \"hex\": \"f0 41 10 00 0e 12 02 10 55 64 35 f7\", \"time\": 1796523394.776903}, {\"seq\": 51, \"direction\": \"RX\", \"message\": \"Read 1 at 02 10 6b\", \"hex\": \"f0 41 10 00 0e 11 02 10 6b 00 00 01 02 f7\", \"time\": 1796523394.7924614}, {\"seq\": 52, \"direction\": \"TX\", \"message\": \"Parameter reply\", \"hex\": \"f0 41 10 00 0e 12 02 10 6b 64 1f f7\", \"time\": 1796523394.7925518}, {\"seq\": 53, \"direction\": \"RX\", \"message\": \"Read 1 at 02 11 01\", \"hex\": \"f0 41 10 00 0e 11 02 11 01 00 00 01 6b f7\", \"time\": 1796523394.8081832}, {\"seq\": 54, \"direction\": \"TX\", \"message\": \"Parameter reply\", \"hex\": \"f0 41 10 00 0e 12 02 11 01 64 08 f7\", \"time\": 1796523394.808288}], \"ev\": \"vs_emulator\", \"t\": 1796575109.923}",
    "{\"text\": \"VS-1680 emulator (atari-vs-virtual-bench: Hatari with VS Studio beside the virtual recorder): active\", \"ev\": \"log\", \"t\": 1796575109.923}",
    "{\"text\": \"  recorder: Stopped at 0.0 s, device ID 17, Clock sync, 378 bytes from the Atari, 657 to it\", \"ev\": \"log\", \"t\": 1796575109.923}",
    "{\"text\": \"  tracks  1-8  level 100 100 100 100 100 100 100 100   Play Play Play Play Play Play Play Play\", \"ev\": \"log\", \"t\": 1796575109.923}",
    "{\"text\": \"  tracks  9-16 level 100 100 100 100 100 100 100 100   Play Play Play Play Play Play Play Play\", \"ev\": \"log\", \"t\": 1796575109.923}",
    "{\"text\": \"  TX Parameter reply  [f0 41 10 00 0e 12 02 10 55 64 35 f7]\", \"ev\": \"log\", \"t\": 1796575109.923}",
    "{\"text\": \"  RX Read 1 at 02 10 6b  [f0 41 10 00 0e 11 02 10 6b 00 00 01 02 f7]\", \"ev\": \"log\", \"t\": 1796575109.923}",
    "{\"text\": \"  TX Parameter reply  [f0 41 10 00 0e 12 02 10 6b 64 1f f7]\", \"ev\": \"log\", \"t\": 1796575109.923}",
    "{\"text\": \"  RX Read 1 at 02 11 01  [f0 41 10 00 0e 11 02 11 01 00 00 01 6b f7]\", \"ev\": \"log\", \"t\": 1796575109.923}",
    "{\"text\": \"  TX Parameter reply  [f0 41 10 00 0e 12 02 11 01 64 08 f7]\", \"ev\": \"log\", \"t\": 1796575109.923}",
    "{\"text\": \"  run folder /home/user/.local/state/atari-vs1680/session.8p4qoo9x (state.json, traffic.jsonl, hatari.log, gemdos.log)\", \"ev\": \"log\", \"t\": 1796575109.923}",
  ] },
  vs_emulator_start_running: { argv: ["vstudio.py", "emulator", "start"], code: 0, lines: [
    "{\"state\": \"active\", \"unit\": \"atari-vs-virtual-bench\", \"run_dir\": \"/home/user/.local/state/atari-vs1680/session.8p4qoo9x\", \"recorder\": {\"mode\": \"Stopped\", \"seconds\": 0, \"device\": 17, \"rx_bytes\": 378, \"tx_bytes\": 657, \"sync\": \"Clock\", \"clock_pulses\": 0, \"mtc_pieces\": 0, \"locators\": [null, null, null, null, null, null, null, null], \"tracks\": [{\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1}], \"written\": 1796523394.817}, \"traffic\": [{\"seq\": 47, \"direction\": \"RX\", \"message\": \"Read 1 at 02 10 3f\", \"hex\": \"f0 41 10 00 0e 11 02 10 3f 00 00 01 2e f7\", \"time\": 1796523394.7560158}, {\"seq\": 48, \"direction\": \"TX\", \"message\": \"Parameter reply\", \"hex\": \"f0 41 10 00 0e 12 02 10 3f 64 4b f7\", \"time\": 1796523394.7561014}, {\"seq\": 49, \"direction\": \"RX\", \"message\": \"Read 1 at 02 10 55\", \"hex\": \"f0 41 10 00 0e 11 02 10 55 00 00 01 18 f7\", \"time\": 1796523394.7768292}, {\"seq\": 50, \"direction\": \"TX\", \"message\": \"Parameter reply\", \"hex\": \"f0 41 10 00 0e 12 02 10 55 64 35 f7\", \"time\": 1796523394.776903}, {\"seq\": 51, \"direction\": \"RX\", \"message\": \"Read 1 at 02 10 6b\", \"hex\": \"f0 41 10 00 0e 11 02 10 6b 00 00 01 02 f7\", \"time\": 1796523394.7924614}, {\"seq\": 52, \"direction\": \"TX\", \"message\": \"Parameter reply\", \"hex\": \"f0 41 10 00 0e 12 02 10 6b 64 1f f7\", \"time\": 1796523394.7925518}, {\"seq\": 53, \"direction\": \"RX\", \"message\": \"Read 1 at 02 11 01\", \"hex\": \"f0 41 10 00 0e 11 02 11 01 00 00 01 6b f7\", \"time\": 1796523394.8081832}, {\"seq\": 54, \"direction\": \"TX\", \"message\": \"Parameter reply\", \"hex\": \"f0 41 10 00 0e 12 02 11 01 64 08 f7\", \"time\": 1796523394.808288}], \"ev\": \"vs_emulator\", \"t\": 1796575110.023}",
    "{\"text\": \"VS-1680 emulator (atari-vs-virtual-bench: Hatari with VS Studio beside the virtual recorder): active\", \"ev\": \"log\", \"t\": 1796575110.023}",
    "{\"text\": \"  recorder: Stopped at 0.0 s, device ID 17, Clock sync, 378 bytes from the Atari, 657 to it\", \"ev\": \"log\", \"t\": 1796575110.023}",
    "{\"text\": \"  tracks  1-8  level 100 100 100 100 100 100 100 100   Play Play Play Play Play Play Play Play\", \"ev\": \"log\", \"t\": 1796575110.024}",
    "{\"text\": \"  tracks  9-16 level 100 100 100 100 100 100 100 100   Play Play Play Play Play Play Play Play\", \"ev\": \"log\", \"t\": 1796575110.024}",
    "{\"text\": \"  TX Parameter reply  [f0 41 10 00 0e 12 02 10 55 64 35 f7]\", \"ev\": \"log\", \"t\": 1796575110.024}",
    "{\"text\": \"  RX Read 1 at 02 10 6b  [f0 41 10 00 0e 11 02 10 6b 00 00 01 02 f7]\", \"ev\": \"log\", \"t\": 1796575110.024}",
    "{\"text\": \"  TX Parameter reply  [f0 41 10 00 0e 12 02 10 6b 64 1f f7]\", \"ev\": \"log\", \"t\": 1796575110.024}",
    "{\"text\": \"  RX Read 1 at 02 11 01  [f0 41 10 00 0e 11 02 11 01 00 00 01 6b f7]\", \"ev\": \"log\", \"t\": 1796575110.024}",
    "{\"text\": \"  TX Parameter reply  [f0 41 10 00 0e 12 02 11 01 64 08 f7]\", \"ev\": \"log\", \"t\": 1796575110.024}",
    "{\"text\": \"  run folder /home/user/.local/state/atari-vs1680/session.8p4qoo9x (state.json, traffic.jsonl, hatari.log, gemdos.log)\", \"ev\": \"log\", \"t\": 1796575110.024}",
    "{\"text\": \"already running: /atari vs emulator stop ends it\", \"ev\": \"log\", \"t\": 1796575110.024}",
  ] },
  vs_build_copy: { argv: ["vstudio.py", "build"], code: 0, lines: [
    "{\"text\": \"running /home/user/atari-st/vs1680/build_studio.py\", \"ev\": \"log\", \"t\": 1796575107.484}",
    "{\"text\": \"  /home/user/atari-st/vs1680/tmpggzuv5ly/VSTUDIO.PRG: text 48822 data 204 bss 21958 bytes, 49058 on disk\", \"ev\": \"log\", \"t\": 1796575109.504}",
    "{\"text\": \"  /usr/bin/m68k-linux-gnu-ld: warning: /home/user/atari-st/vs1680/tmpggzuv5ly/check.o: missing .note.GNU-stack section implies executable stack\", \"ev\": \"log\", \"t\": 1796575109.504}",
    "{\"text\": \"  /usr/bin/m68k-linux-gnu-ld: NOTE: This behaviour is deprecated and will be removed in a future version of the linker\", \"ev\": \"log\", \"t\": 1796575109.504}",
    "{\"text\": \"  /usr/bin/m68k-linux-gnu-ld: warning: /home/user/atari-st/vs1680/tmpggzuv5ly/studio.elf has a LOAD segment with RWX permissions\", \"ev\": \"log\", \"t\": 1796575109.504}",
    "{\"text\": \"  /usr/bin/m68k-linux-gnu-ld: warning: /home/user/atari-st/vs1680/tmpggzuv5ly/check.o: missing .note.GNU-stack section implies executable stack\", \"ev\": \"log\", \"t\": 1796575109.504}",
    "{\"text\": \"  /usr/bin/m68k-linux-gnu-ld: NOTE: This behaviour is deprecated and will be removed in a future version of the linker\", \"ev\": \"log\", \"t\": 1796575109.504}",
    "{\"text\": \"  /usr/bin/m68k-linux-gnu-ld: warning: /home/user/atari-st/vs1680/tmpggzuv5ly/studio.elf has a LOAD segment with RWX permissions\", \"ev\": \"log\", \"t\": 1796575109.504}",
    "{\"text\": \"the builder ended with exit 0 (it compares the program on the image with the one it linked; it runs no Hatari suite)\", \"ev\": \"log\", \"t\": 1796575109.504}",
    "{\"dir\": \"/home/user/atari-st/vs1680\", \"found\": true, \"prg\": {\"path\": \"/home/user/atari-st/vs1680/VSTUDIO.PRG\", \"bytes\": 51017, \"sha256\": \"d73841363c1978842a3539d203983ebcbfd5eec04f59b5de1f2a89377266ac9b\", \"mtime\": 1796575109}, \"image\": {\"path\": \"/home/user/atari-st/vs1680/VSTUDIO.ST\", \"bytes\": 737280, \"sha256\": \"e40a16aa74bc42cc015e5dcbb73f91af619f07341b80cf7ef07c09472d93584c\", \"mtime\": 1796575109}, \"stale\": [], \"missing_tools\": [], \"builder\": true, \"staged\": null, \"staged_same\": false, \"release\": null, \"release_files\": 0, \"emulator\": \"unknown\", \"manual\": \"/home/user/atari-st/vs1680/STUDIO.TXT\", \"results\": \"/home/user/atari-st/vs1680/HATARI-RESULTS.md\", \"ev\": \"vstudio\", \"t\": 1796575109.507}",
    "{\"text\": \"VS Studio in /home/user/atari-st/vs1680\", \"ev\": \"log\", \"t\": 1796575109.507}",
    "{\"text\": \"  VSTUDIO.PRG  51017 bytes, built 2026-12-06 11:38, sha256 d73841363c1978842a3539d203983ebcbfd5eec04f59b5de1f2a89377266ac9b\", \"ev\": \"log\", \"t\": 1796575109.507}",
    "{\"text\": \"  VSTUDIO.ST   737280 bytes, built 2026-12-06 11:38, sha256 e40a16aa74bc42cc015e5dcbb73f91af619f07341b80cf7ef07c09472d93584c\", \"ev\": \"log\", \"t\": 1796575109.507}",
    "{\"text\": \"  sources: none changed since that build\", \"ev\": \"log\", \"t\": 1796575109.507}",
    "{\"text\": \"  staged: nothing is in /home/user/atari-st/floppies/VSTUDIO.ST: /atari vs stage\", \"ev\": \"log\", \"t\": 1796575109.507}",
    "{\"text\": \"  builder tools: all found\", \"ev\": \"log\", \"t\": 1796575109.507}",
  ] },
  vs_build_empty: { argv: ["vstudio.py", "build"], code: 2, lines: [
    "{\"error\": \"no build_studio.py in /home/user/empty/vs1680\", \"ev\": \"error\", \"t\": 1796575109.628}",
  ] },
  vs_status_empty: { argv: ["vstudio.py", "status"], code: 2, lines: [
    "{\"dir\": \"/home/user/empty/vs1680\", \"found\": true, \"prg\": null, \"image\": null, \"stale\": [], \"missing_tools\": [], \"builder\": false, \"staged\": null, \"staged_same\": false, \"release\": null, \"release_files\": 0, \"emulator\": \"active\", \"manual\": null, \"results\": null, \"ev\": \"vstudio\", \"t\": 1796575109.687}",
    "{\"text\": \"VS Studio: /home/user/empty/vs1680 holds no build yet (VSTUDIO.PRG missing, VSTUDIO.ST missing): /atari vs build\", \"ev\": \"log\", \"t\": 1796575109.687}",
  ] },
  // a real run on 2026-12-06: serve --midi vs1680 --midi-sync MTC with VSTUDIO.ST, then vstudio.py open and emulator status --dir
  emu_running_vs: { argv: ["emu.py", "serve"], code: 0, lines: [
    "{\"state\": \"starting\", \"midi\": \"vs1680\", \"midi_sync\": \"MTC\", \"tos\": \"1.00\", \"rom\": \"/home/user/atari-st/roms/tos100-own-1040st-20261025.img\", \"monitor\": \"color\", \"mem\": 1, \"boot\": \"hd\", \"a\": \"/home/user/atari-st/floppies/VSTUDIO.ST\", \"b\": null, \"copy\": false, \"fps\": 5, \"cols\": 80, \"rows\": 30, \"style\": \"quad\", \"run\": \"/home/user/atari-st/emu/run\", \"frames\": \"/dev/shm/atari-emu-1000\", \"tools\": \"/home/user/atari-st/build/remote/tools\", \"ev\": \"emu\", \"t\": 1796580321.037}",
    "{\"state\": \"running\", \"pid\": 10, \"tos\": \"1.00\", \"rom\": \"/home/user/atari-st/roms/tos100-own-1040st-20261025.img\", \"rom_crc\": \"d331af30\", \"monitor\": \"color\", \"mem\": 1, \"boot\": \"hd\", \"a\": \"/home/user/atari-st/floppies/VSTUDIO.ST\", \"b\": null, \"copy\": false, \"run\": \"/home/user/atari-st/emu/run\", \"frames\": \"/dev/shm/atari-emu-1000\", \"fps\": 5, \"a_mounted\": \"/home/user/atari-st/emu/run/a-ro.st\", \"b_mounted\": null, \"a_blank\": false, \"a_copy\": false, \"b_copy\": null, \"midi\": {\"peer\": \"vs1680\", \"dir\": \"/home/user/atari-st/emu/run/vs1680\", \"pid\": 9, \"sync\": \"MTC\", \"device\": 17, \"model\": \"/home/user/atari-st/vs1680/virtual_vs_midi.py\", \"alive\": true}, \"ev\": \"emu\", \"t\": 1796580321.258}",
  ] },
  vs_open: { argv: ["vstudio.py", "open"], code: 0, lines: [
    "{\"text\": \"double-clicked VSTUDIO.PRG at (463, 58) in the A: window\", \"ev\": \"log\", \"t\": 1796580334.022}",
    "{\"ok\": true, \"x\": 463, \"y\": 58, \"rx\": 14, \"waited_s\": 27.3, \"ev\": \"vs_open\", \"t\": 1796580349.026}",
    "{\"text\": \"VS Studio is running: the VS-1680 model has had 14 bytes from it\", \"ev\": \"log\", \"t\": 1796580349.027}",
    "{\"state\": \"embedded\", \"unit\": null, \"run_dir\": \"/home/user/atari-st/emu/run/vs1680\", \"recorder\": {\"mode\": \"Stopped\", \"seconds\": 0, \"device\": 17, \"rx_bytes\": 14, \"tx_bytes\": 12, \"sync\": \"MTC\", \"clock_pulses\": 0, \"mtc_pieces\": 0, \"meters_enabled\": false, \"locators\": [null, null, null, null, null, null, null, null], \"peer\": \"embedded\", \"tracks\": [{\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1, \"meter\": 0}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1, \"meter\": 0}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1, \"meter\": 0}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1, \"meter\": 0}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1, \"meter\": 0}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1, \"meter\": 0}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1, \"meter\": 0}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1, \"meter\": 0}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1, \"meter\": 0}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1, \"meter\": 0}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1, \"meter\": 0}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1, \"meter\": 0}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1, \"meter\": 0}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1, \"meter\": 0}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1, \"meter\": 0}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1, \"meter\": 0}], \"written\": 1796580348.998}, \"traffic\": [{\"seq\": 1, \"direction\": \"RX\", \"message\": \"Read 1 at 00 06 55\", \"hex\": \"f0 41 10 00 0e 11 00 06 55 00 00 01 24 f7\", \"time\": 1796580348.9616525}, {\"seq\": 2, \"direction\": \"TX\", \"message\": \"Parameter reply\", \"hex\": \"f0 41 10 00 0e 12 00 06 55 00 25 f7\", \"time\": 1796580348.9617562}], \"ev\": \"vs_emulator\", \"t\": 1796580349.027}",
    "{\"text\": \"VS-1680 model wired to the mod's emulated ST\", \"ev\": \"log\", \"t\": 1796580349.027}",
    "{\"text\": \"  recorder: Stopped at 0.0 s, device ID 17, MTC sync, 14 bytes from the Atari, 12 to it\", \"ev\": \"log\", \"t\": 1796580349.027}",
    "{\"text\": \"  tracks  1-8  level 100 100 100 100 100 100 100 100   Play Play Play Play Play Play Play Play\", \"ev\": \"log\", \"t\": 1796580349.027}",
    "{\"text\": \"  tracks  9-16 level 100 100 100 100 100 100 100 100   Play Play Play Play Play Play Play Play\", \"ev\": \"log\", \"t\": 1796580349.027}",
    "{\"text\": \"  RX Read 1 at 00 06 55  [f0 41 10 00 0e 11 00 06 55 00 00 01 24 f7]\", \"ev\": \"log\", \"t\": 1796580349.027}",
    "{\"text\": \"  TX Parameter reply  [f0 41 10 00 0e 12 00 06 55 00 25 f7]\", \"ev\": \"log\", \"t\": 1796580349.027}",
    "{\"text\": \"  run folder /home/user/atari-st/emu/run/vs1680\", \"ev\": \"log\", \"t\": 1796580349.027}",
  ] },
  vs_status_dir: { argv: ["vstudio.py", "emulator", "status", "--dir", "/home/user/atari-st/emu/run/vs1680"], code: 0, lines: [
    "{\"state\": \"embedded\", \"unit\": null, \"run_dir\": \"/home/user/atari-st/emu/run/vs1680\", \"recorder\": {\"mode\": \"Stopped\", \"seconds\": 0, \"device\": 17, \"rx_bytes\": 28, \"tx_bytes\": 39, \"sync\": \"MTC\", \"clock_pulses\": 0, \"mtc_pieces\": 0, \"meters_enabled\": false, \"locators\": [null, null, null, null, null, null, null, null], \"peer\": \"embedded\", \"tracks\": [{\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1, \"meter\": 0}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1, \"meter\": 0}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1, \"meter\": 0}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1, \"meter\": 0}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1, \"meter\": 0}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1, \"meter\": 0}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1, \"meter\": 0}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1, \"meter\": 0}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1, \"meter\": 0}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1, \"meter\": 0}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1, \"meter\": 0}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1, \"meter\": 0}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1, \"meter\": 0}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1, \"meter\": 0}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1, \"meter\": 0}, {\"level\": 100, \"pan\": 64, \"status\": \"Play\", \"take\": 1, \"meter\": 0}], \"written\": 1796580349.1}, \"traffic\": [{\"seq\": 1, \"direction\": \"RX\", \"message\": \"Read 1 at 00 06 55\", \"hex\": \"f0 41 10 00 0e 11 00 06 55 00 00 01 24 f7\", \"time\": 1796580348.9616525}, {\"seq\": 2, \"direction\": \"TX\", \"message\": \"Parameter reply\", \"hex\": \"f0 41 10 00 0e 12 00 06 55 00 25 f7\", \"time\": 1796580348.9617562}, {\"seq\": 3, \"direction\": \"RX\", \"message\": \"Read 16 at 02 00 00\", \"hex\": \"f0 41 10 00 0e 11 02 00 00 00 00 10 6e f7\", \"time\": 1796580349.0593102}, {\"seq\": 4, \"direction\": \"TX\", \"message\": \"Parameter reply\", \"hex\": \"f0 41 10 00 0e 12 02 00 00 01 01 01 01 01 01 01 01 01 01 01 01 01 01 01 01 6e f7\", \"time\": 1796580349.0593877}], \"ev\": \"vs_emulator\", \"t\": 1796580349.103}",
    "{\"text\": \"VS-1680 model wired to the mod's emulated ST\", \"ev\": \"log\", \"t\": 1796580349.103}",
    "{\"text\": \"  recorder: Stopped at 0.0 s, device ID 17, MTC sync, 28 bytes from the Atari, 39 to it\", \"ev\": \"log\", \"t\": 1796580349.103}",
    "{\"text\": \"  tracks  1-8  level 100 100 100 100 100 100 100 100   Play Play Play Play Play Play Play Play\", \"ev\": \"log\", \"t\": 1796580349.103}",
    "{\"text\": \"  tracks  9-16 level 100 100 100 100 100 100 100 100   Play Play Play Play Play Play Play Play\", \"ev\": \"log\", \"t\": 1796580349.103}",
    "{\"text\": \"  RX Read 1 at 00 06 55  [f0 41 10 00 0e 11 00 06 55 00 00 01 24 f7]\", \"ev\": \"log\", \"t\": 1796580349.103}",
    "{\"text\": \"  TX Parameter reply  [f0 41 10 00 0e 12 00 06 55 00 25 f7]\", \"ev\": \"log\", \"t\": 1796580349.103}",
    "{\"text\": \"  RX Read 16 at 02 00 00  [f0 41 10 00 0e 11 02 00 00 00 00 10 6e f7]\", \"ev\": \"log\", \"t\": 1796580349.103}",
    "{\"text\": \"  TX Parameter reply  [f0 41 10 00 0e 12 02 00 00 01 01 01 01 01 01 01 01 01 01 01 01 01 01 01 01 6e f7]\", \"ev\": \"log\", \"t\": 1796580349.103}",
    "{\"text\": \"  run folder /home/user/atari-st/emu/run/vs1680\", \"ev\": \"log\", \"t\": 1796580349.103}",
  ] },
  // vstudio.py transport play in the run of 2026-12-06 (TOS 1.00, serve --midi vs1680 --desk)
  vs_transport_play: { argv: ["vstudio.py", "transport", "play"], code: 0, lines: [
    "{\"ok\": true, \"what\": \"play\", \"want\": \"Playing\", \"mode\": \"Playing\", \"seconds\": 0.33, \"waited_s\": 1.4, \"ev\": \"vs_transport\", \"t\": 1796586266.667}",
    "{\"text\": \"play: the VS-1680 model is Playing at 0.3 s\", \"ev\": \"log\", \"t\": 1796586266.667}",
  ] },
  emu_second: { argv: ["emu.py", "serve"], code: 2, lines: [
    "{\"error\": \"an emulator is already running (serve pid 10, run folder /home/user/atari-st/emu/run): stop it first (emu.py stop)\", \"ev\": \"error\", \"t\": 1795843189.641}",
  ] },
} as const

type Ev = Record<string, unknown>
const text = (k: keyof typeof CAP) => CAP[k].lines.join('\n')
const logOf = (k: keyof typeof CAP) => CAP[k].lines.map(l => JSON.parse(l) as Ev).filter(e => e.ev === 'log').map(e => String(e.text))
const event = (k: keyof typeof CAP, ev: string) => CAP[k].lines.map(l => JSON.parse(l) as Ev).find(e => e.ev === ev) ?? {}
const BUILD = event('vs_status', 'vstudio') as { prg: { sha256: string }; image: { sha256: string } }
const STAGED = event('vs_stage', 'vs_staged') as { image: string; release: string; files: string[]; sha256: string }
const EMULATOR = event('vs_emulator_status', 'vs_emulator') as { run_dir: string; recorder: Record<string, unknown> & { tracks: Record<string, unknown>[] } }
const STATE_FILE = `${EMULATOR.run_dir}/state.json`
/** written from vstudio.py's `emulator stop` (not captured: the running emulator was the user's) */
const EMULATOR_STOPPED = [
  JSON.stringify({ state: 'inactive', unit: 'atari-vs-virtual-bench', run_dir: null, recorder: null, traffic: [], ev: 'vs_emulator', t: 1796575200.0 }),
  JSON.stringify({ text: 'VS-1680 emulator: inactive', ev: 'log', t: 1796575200.0 }),
].join('\n')

type Mode = 'devops' | 'offline'
const cartridgeLine = (mode: Mode) => JSON.stringify({
  ev: 'cartridge', host: '192.0.2.10', mode, version: mode === 'devops' ? 'v1.1.0' : null,
  detail: mode === 'devops' ? 'DevOps toolkit: manage mode (card files, runner: programs on the ST)' : 'no network app answering: studio mode (Drives Emulator), another app without network, or the ST is off (timed out)',
  uptime_s: mode === 'devops' ? 1847 : null,
})
// studio.py menu show: entries of the master list (the shape captured for hooks/pane.test.tsx, 2026-11-10)
const menuLine = (entries: { n: number; label: string; path: string }[]) => JSON.stringify({
  ev: 'menu', file: '/home/user/atari-st/build/studio/STUDIO.INF', remote: '/STUDIO.INF', wait: 10, source: 'local', entries, card_same: null, card_error: null,
})
const MENU = [{ n: 1, label: 'Cubase Lite', path: 'D:\\CUBLITE\\CB_LITE.PRG' }, { n: 2, label: 'D-20 Editor (Caged Artist)', path: 'D:\\SOFTWARE\\EDIT\\D110\\D10_EDIT.PRG' }]
const VS_ENTRY = { n: 3, label: 'VS Studio', path: 'D:\\VSTUDIO\\VSTUDIO.PRG' }

// ---------------------------------------------------------------- the engine beneath

type Rig = {
  mode?: Mode
  /** exit code and lines of `vstudio.py ARGS`, in place of the captured ones */
  vs?: (args: string[]) => { code: number; lines: string } | undefined
  /** the exit code of `card.py put ... REMOTE`; 0 when left out */
  put?: (remote: string) => number
  /** the STUDIO menu's entries before any add */
  menu?: { n: number; label: string; path: string }[]
  /** what a read of a file answers; a file not named here is missing */
  file?: (path: string) => string | undefined
  /** the lines and exit code of `vstudio.py build` */
  build?: { code: number; lines: string }
  /** what serve prints before it waits (it then runs until stopped); the second-serve refusal when left out */
  serve?: string
}
type Seen = {
  ran: string[][]; spawned: string[][]; sets: string[]; reads: string[]; views: string[]; log: { text: string; level: string }[]
  vstudio?: Record<string, unknown> | null; recorder?: Record<string, unknown> | null
  clock: ReturnType<typeof mock.clock>
}

function engine(on: On, rig: Rig = {}): Seen {
  // the VS view starts a timer when the emulator runs: every test has the kit's clock beneath it
  const seen: Seen = { ran: [], spawned: [], sets: [], reads: [], views: [], log: [], clock: mock.clock(on) }
  let menu = [...(rig.menu ?? MENU)]
  on('env.get', (_, e) => ({ value: e.name === 'HOME' ? '/home/user' : undefined }))
  on('fs.read', (_, e) => {
    seen.reads.push(e.path)
    const got = rig.file?.(e.path)
    return got === undefined ? { deny: `no such file: ${e.path}` } : { value: got }
  })
  on('command.register', () => ({ value: { command: 'atari' } }))
  on('tool.register', () => ({ value: { tool: TOOL } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('ui.status', () => ({ value: undefined }))
  on('ui.toast', () => ({ value: undefined }))
  on('ui.log', () => ({ value: undefined }))
  on('ui.blit', () => ({ value: {} }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('session.end', (_, e) => ({ sessionId: e.sessionId }))
  on('state.set', ($, e, next) => {
    const key = (e as unknown as { key?: string }).key
    seen.sets.push(String(key))
    const stored = (e as unknown as { value?: { value?: unknown } }).value?.value
    if (key === 'view') seen.views.push(String(stored))
    if (key === 'log') seen.log = stored as Seen['log']
    if (key === 'vstudio') seen.vstudio = stored as Record<string, unknown> | null
    if (key === 'vsrecorder') seen.recorder = stored as Record<string, unknown> | null
    return next(e)
  })
  on('process.run', (_, e) => {
    const argv = [...(e as unknown as { argv: string[] }).argv]
    seen.ran.push(argv)
    let out = '', code = 0
    const at = argv.findIndex(a => a.endsWith('/vstudio.py'))
    if (at >= 0) {
      const args = argv.slice(at + 1)
      const own = rig.vs?.(args)
      const k = args[0] === 'status' ? 'vs_status' : args[0] === 'stage' ? 'vs_stage' : args[0] === 'open' ? 'vs_open' : args[0] === 'transport' ? 'vs_transport_play'
        : args[1] === 'start' ? 'vs_emulator_start_running' : args[2] === '--dir' ? 'vs_status_dir' : 'vs_emulator_status'
      out = own ? own.lines : args[1] === 'stop' ? EMULATOR_STOPPED : text(k)
      code = own ? own.code : args[1] === 'stop' ? 0 : CAP[k].code
    } else if (argv.some(a => a.endsWith('/stlink.py'))) {
      const args = argv.slice(argv.findIndex(a => a.endsWith('/stlink.py')) + 1)
      out = args[0] === 'status'
        ? JSON.stringify({ ev: 'log', text: 'no live relay: the operator starts one in a host terminal' })
        : [JSON.stringify({ ev: 'link_reply', channel: args[0], action: args[args[1] === '--link' ? 3 : 1], result: 'ok', exit: 0, reply: { page: 'Arrange' } }),
          JSON.stringify({ ev: 'log', text: `${args[0]} ${args.join(' ')}: ok` })].join('\n')
    } else if (argv.some(a => a.endsWith('/card.py')) && argv.includes('detect')) {
      out = cartridgeLine(rig.mode ?? 'offline')
    } else if (argv.some(a => a.endsWith('/studio.py'))) {
      const args = argv.slice(argv.indexOf('menu') + 1)
      if (args[0] === 'add') {
        const [label, path] = (args[1] ?? '=').split('=')
        menu = [...menu, { n: menu.length + 1, label: label ?? '', path: path ?? '' }]
      }
      out = menuLine(menu)
    }
    return { value: { exitCode: code, stdout: out ? out + '\n' : '', stderr: '', isStdoutTruncated: false, isStderrTruncated: false } }
  })
  on('process.spawn', async function* (_, e) {
    const argv = [...(e as unknown as { argv: string[] }).argv]
    seen.spawned.push(argv)
    if (argv.some(a => a.endsWith('/vstudio.py'))) {
      const build = rig.build ?? { code: CAP.vs_build_copy.code, lines: text('vs_build_copy') }
      yield { stream: 'stdout' as const, text: build.lines + '\n' }
      return { value: { code: build.code, signal: null } }
    }
    if (argv.some(a => a.endsWith('/card.py')) && argv.includes('put')) {
      const [local, remote] = argv.slice(argv.indexOf('put') + 1)
      const code = rig.put?.(remote ?? '') ?? 0
      // card.py's own line for an upload (card.py: emit("transfer", direction="put", ...)); not captured
      yield { stream: 'stdout' as const, text: JSON.stringify({ ev: 'transfer', direction: 'put', local, remote, bytes: 512, created: true, verified: code === 0, checked: 'bytes', mode: 'devops' }) + '\n' }
      return { value: { code, signal: null } }
    }
    if (argv.some(a => a.endsWith('/emu.py')) && rig.serve) {
      yield { stream: 'stdout' as const, text: rig.serve + '\n' }
      await new Promise<void>(() => {})
    }
    if (argv.some(a => a.endsWith('/emu.py'))) {
      yield { stream: 'stdout' as const, text: text('emu_second') + '\n' }
      return { value: { code: CAP.emu_second.code, signal: null } }
    }
    await new Promise<void>(() => {})
    return { value: { code: 0, signal: null } }
  })
  return seen
}

const cmd = async ($: Engine, args: string) => (await $.command.run({ command: 'atari', args, ...TYPED })).text ?? ''
const tool = async ($: Engine, input: Record<string, unknown>) => String((await $.tool.call({ tool: TOOL, ...input } as never)).result)
const linkCalls = (seen: Seen) => seen.ran.filter(a => a.some(x => x.endsWith('/stlink.py'))).map(a => a.slice(a.findIndex(x => x.endsWith('/stlink.py')) + 1))
const vsCalls = (seen: Seen) => seen.ran.filter(a => a.some(x => x.endsWith('/vstudio.py'))).map(a => a.slice(a.findIndex(x => x.endsWith('/vstudio.py')) + 1))
const puts = (seen: Seen) => seen.spawned.filter(a => a.includes('put')).map(a => a.slice(a.indexOf('put')))
const menuCalls = (seen: Seen) => seen.ran.filter(a => a.some(x => x.endsWith('/studio.py'))).map(a => a.slice(a.indexOf('menu') + 1))
const texts = async (ui: { findAll: (q: { type: 'Text' }) => Promise<{ text?: string }[]> }) => (await ui.findAll({ type: 'Text' })).map(t => t.text ?? '')

// ---------------------------------------------------------------- the build

test('vs status reports the build, and the VS view shows it: program, image, sources, the staged copy', async ($, on) => {
  const seen = engine(on)
  await $.session.start(START)
  const reply = await cmd($, 'vs status')
  expect(reply.split('\n')).toEqual(logOf('vs_status'))
  expect(reply).toContain(`sha256 ${BUILD.prg.sha256}`)
  expect(seen.vstudio?.emulator).toBe('active')
  expect(seen.vstudio?.stagedSame).toBe(true)
  await cmd($, 'view vs')
  expect(seen.views.pop()).toBe('vs')
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const all = await texts(ui)
  expect(all.find(t => /VSTUDIO\.PRG /.test(t))).toMatch(new RegExp(`VSTUDIO\\.PRG 51017 bytes, built 2026-12-06 \\d\\d:\\d\\d UTC, sha256 ${BUILD.prg.sha256.slice(0, 16)}$`))
  expect(all.find(t => /VSTUDIO\.ST /.test(t))).toContain(BUILD.image.sha256.slice(0, 16))
  expect(all.some(t => /sources: none changed since that build/.test(t))).toBe(true)
  expect(all.find(t => /staged: /.test(t))).toMatch(/\/home\/user\/atari-st\/floppies\/VSTUDIO\.ST is this build, 15 files unpacked/)
  expect(all.find(t => /^VS-1680 emulator /.test(t))).toMatch(/^VS-1680 emulator active/)
  // the settings the recorder needs and how the program was started on the real ST are on the page
  expect(all.some(t => /MMC Slave, Device ID 17, MIDI Thru = Out/.test(t))).toBe(true)
  expect(all.some(t => /Drives Emulator put \/FLOPPIES\/VSTUDIO\.ST in drive A:/.test(t))).toBe(true)
  await ui.unmount()
})

test('a folder with no build says so, in the reply and on the page', async ($, on) => {
  engine(on, { vs: args => (args[0] === 'status' ? { code: CAP.vs_status_empty.code, lines: text('vs_status_empty') } : undefined) })
  await $.session.start(START)
  expect(await cmd($, 'vs status')).toMatch(/holds no build yet \(VSTUDIO\.PRG missing, VSTUDIO\.ST missing\): \/atari vs build/)
  await cmd($, 'view vs')
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await texts(ui)).some(t => /no build in \/home\/user\/empty\/vs1680 \(b builds\)/.test(t))).toBe(true)
  await ui.unmount()
  expect(await cmd($, 'status')).toMatch(/VS Studio: no build in \/home\/user\/empty\/vs1680/)
})

test('vs build runs the folder\'s builder as a job and reports the new build; a failed build is the worker\'s error', async ($, on) => {
  const seen = engine(on)
  await $.session.start(START)
  const reply = await cmd($, 'vs build')
  const argv = seen.spawned.find(a => a.some(x => x.endsWith('/vstudio.py'))) ?? []
  expect(argv.slice(0, 2)).toEqual(['/usr/bin/python3', '-I'])
  expect(argv.slice(-1)).toEqual(['build'])
  expect(reply).toMatch(/the builder ended with exit 0 \(it compares the program on the image with the one it linked; it runs no Hatari suite\)/)
  expect(reply).toContain(`sha256 ${BUILD.prg.sha256}`)
  expect(reply).toMatch(/\/atari vs stage puts this build where emu, card and usb verbs find it; \/atari vs install uploads it\.$/)
  expect((seen.vstudio?.prg as { sha256?: string } | undefined)?.sha256).toBe(BUILD.prg.sha256)
})

test('a build that cannot run is told as the worker tells it, with no next step offered', async ($, on) => {
  engine(on, { build: { code: CAP.vs_build_empty.code, lines: text('vs_build_empty') } })
  await $.session.start(START)
  const reply = await cmd($, 'vs build')
  expect(reply).toBe('ERROR: no build_studio.py in /home/user/empty/vs1680')
})

// ---------------------------------------------------------------- the card

test('vs install stages, then uploads the image and every file with a read-back, and says how the program was started', async ($, on) => {
  const seen = engine(on, { mode: 'devops' })
  await $.session.start(START)
  const reply = await tool($, { action: 'vs_install' })
  expect(vsCalls(seen).some(a => a[0] === 'stage')).toBe(true)
  expect(STAGED.files.length).toBe(15)
  expect(puts(seen)).toEqual([
    ['put', STAGED.image, '/FLOPPIES/VSTUDIO.ST', '--mkdirs', '--check'],
    ...STAGED.files.map(f => ['put', `${STAGED.release}/${f}`, `/VSTUDIO/${f}`, '--mkdirs', '--check']),
  ])
  expect(reply).toContain(`build ${STAGED.sha256.slice(0, 12)} on the card: /FLOPPIES/VSTUDIO.ST and 15 files in /VSTUDIO, each read back`)
  expect(reply).toMatch(/Drives Emulator put \/FLOPPIES\/VSTUDIO\.ST in drive A: and open A:\\VSTUDIO\.PRG/)
  expect(reply).toMatch(/DevOps GEMDRIVE on TOS 1\.00 it returned to the desktop/)
  expect(String(seen.vstudio?.card)).toMatch(/^build .* each read back \(2\d{3}-/)
  // no menu entry unless asked
  expect(menuCalls(seen).some(a => a[0] === 'add')).toBe(false)
  expect(await cmd($, 'status')).toMatch(/VS Studio: build .*staged; VS-1680 emulator active; build .* on the card/)
})

test('an upload that fails stops the install and says how far it got', async ($, on) => {
  const failing = `/VSTUDIO/${STAGED.files[1]}`
  const seen = engine(on, { mode: 'devops', put: remote => (remote === failing ? 3 : 0) })
  await $.session.start(START)
  const reply = await cmd($, 'vs install')
  expect(puts(seen).length).toBe(3)
  expect(reply).toContain(`2 of 16 files uploaded and read back; ${failing} failed`)
  expect(reply).not.toMatch(/on the card: \/FLOPPIES/)
  expect(String(seen.vstudio?.card)).toMatch(/^2 of 16 files uploaded and read back/)
})

test('vs install --menu adds the STUDIO menu entry when the list has none for it, and pushes the list', async ($, on) => {
  const seen = engine(on, { mode: 'devops' })
  await $.session.start(START)
  const reply = await cmd($, 'vs install --menu')
  const calls = menuCalls(seen)
  expect(calls).toContainEqual(['add', 'VS Studio=D:\\VSTUDIO\\VSTUDIO.PRG'])
  expect(calls.findIndex(a => a[0] === 'push')).toBeGreaterThan(calls.findIndex(a => a[0] === 'add'))
  expect(reply).toMatch(/Starting VS Studio from the STUDIO menu \(TOS 1\.04 in RAM, D:\) has not been tried on the ST\./)
})

test('vs install --menu adds nothing when the list already has the entry', async ($, on) => {
  const seen = engine(on, { mode: 'devops', menu: [...MENU, VS_ENTRY] })
  await $.session.start(START)
  const reply = await tool($, { action: 'vs_install', menu: true })
  expect(menuCalls(seen).some(a => a[0] === 'add')).toBe(false)
  expect(menuCalls(seen).some(a => a[0] === 'push')).toBe(true)
  expect(reply).toMatch(/STUDIO menu: the list already has an entry for VS Studio/)
})

// ---------------------------------------------------------------- the emulated ST

/** a test whose serve stream stays open: the kit's settle waits about a second for it each time (hooks/emu.test.tsx) */
const LIVE = { timeoutMs: 30000 } as const

test('vs boot wires the emulated ST to the VS-1680 model, opens VS Studio, and the VS view follows the model', LIVE, async ($, on) => {
  const seen = engine(on, { serve: text('emu_running_vs') })
  await $.session.start(START)
  const reply = await cmd($, 'vs boot --tos 1.04 --sync mtc')
  const argv = seen.spawned.find(a => a.some(x => x.endsWith('/emu.py'))) ?? []
  expect(argv.slice(argv.indexOf('--image'), argv.indexOf('--image') + 2)).toEqual(['--image', STAGED.image])
  expect(argv.slice(argv.indexOf('--midi'), argv.indexOf('--midi') + 4)).toEqual(['--midi', 'vs1680', '--midi-sync', 'MTC'])
  expect(argv.slice(argv.indexOf('--tos'), argv.indexOf('--tos') + 2)).toEqual(['--tos', '1.04'])
  // the hd boot: REMOTE.ACC gives the mouse that opens the program; C: gets the disk's own desktop (TOS 1.04 reads C:'s)
  expect(argv).not.toContain('--boot')
  expect(argv.slice(argv.indexOf('--desk'), argv.indexOf('--desk') + 2)).toEqual(['--desk', `${STAGED.release}/DESKTOP.INF`])
  expect(vsCalls(seen)).toContainEqual(['open', '--timeout', '150'])
  expect(reply).toMatch(/^emulator running: /)
  expect(reply).toMatch(/\nMIDI: a VS-1680 model with no window \(MTC sync, device ID 17\) on the ST's MIDI ports; it writes \/home\/user\/atari-st\/emu\/run\/vs1680\/state\.json\n/)
  expect(reply).toMatch(/\ndouble-clicked VSTUDIO\.PRG at \(463, 58\) in the A: window\n/)
  expect(reply).toMatch(/VS Studio is running: the VS-1680 model has had 14 bytes from it/)
  expect(reply).toMatch(/VS Studio is open in the Emulator view \(6\) and wired to the VS-1680 model; the VS view \(8\) follows the model live\./)
  expect(seen.recorder?.source).toBe('embedded')
  expect(seen.recorder?.runDir).toBe('/home/user/atari-st/emu/run/vs1680')
  expect(seen.recorder?.sync).toBe('MTC')
  // the desktop bench keeps its own word
  expect(seen.vstudio?.emulator).not.toBe('embedded')
  await cmd($, 'view vs')
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const all = await texts(ui)
  expect(all.some(t => /^VS-1680 model on the mod's emulated ST {2}VS Studio in the Emulator view \(6\)/.test(t))).toBe(true)
  expect(all.find(t => /^Stopped/.test(t))).toMatch(/^Stopped {2}00:00:00\.0 {2}device ID 17, MTC sync, 14 bytes from the Atari, 12 to it$/)
  expect(all.some(t => /^run folder \/home\/user\/atari-st\/emu\/run\/vs1680$/.test(t))).toBe(true)
  await ui.unmount()
  expect(vsCalls(seen).filter(c => c[0] === 'emulator')).toEqual([])
})

test('the full read every 30 s asks for the embedded model by its folder and for the desktop bench through its unit', () => {
  // the tick loop itself is driven in the recorder test below; 30 settles do not fit the kit's 10 s with serve's stream open
  const base = { runDir: '/home/user/atari-st/emu/run/vs1680', mode: 'Stopped', seconds: 0, device: 17, sync: 'Clock', rx: 0, tx: 0, tracks: [], traffic: [], at: 0 }
  expect(fullReadArgs({ ...base, source: 'embedded' })).toEqual(['emulator', 'status', '--dir', '/home/user/atari-st/emu/run/vs1680'])
  expect(fullReadArgs({ ...base, source: 'bench' })).toEqual(['emulator', 'status'])
  // a recorder kept by an earlier version has no source: it was the bench's
  expect(fullReadArgs(base)).toEqual(['emulator', 'status'])
})

test('vs boot: a refused start opens nothing and adds no advice; a wrong sync runs nothing', async ($, on) => {
  const seen = engine(on)
  await $.session.start(START)
  expect(await cmd($, 'vs boot --sync SMPTE')).toBe('/atari vs boot: --sync is Clock or MTC')
  // (the session's own start reads vs status; nothing is staged or opened)
  expect(vsCalls(seen).filter(c => c[0] !== 'status')).toEqual([])
  expect(seen.spawned.filter(a => a.some(x => x.endsWith('/emu.py')))).toEqual([])
  const reply = await cmd($, 'vs boot')
  expect(reply).toMatch(/^the emulator did not start: an emulator is already running/)
  expect(reply).not.toMatch(/VS Studio/)
  expect(vsCalls(seen).filter(c => c[0] === 'open')).toEqual([])
})

test('vs boot says so when VS Studio does not answer, and still names the way to open it', LIVE, async ($, on) => {
  const failed = [
    JSON.stringify({ text: 'double-clicked VSTUDIO.PRG at (463, 58) in the A: window', ev: 'log', t: 1796580334.0 }),
    JSON.stringify({ ok: false, x: 463, y: 58, rx: 0, waited_s: 150.0, ev: 'vs_open', t: 1796580484.0 }),
    JSON.stringify({ error: 'VS Studio sent the VS-1680 model nothing in 150 s after the double-click: the Emulator view shows what the ST did (a second double-click there opens it if the first missed)', ev: 'error', t: 1796580484.0 }),
  ].join('\n')
  const seen = engine(on, { serve: text('emu_running_vs'), vs: args => (args[0] === 'open' ? { code: 3, lines: failed } : undefined) })
  await $.session.start(START)
  const reply = await cmd($, 'vs boot')
  expect(reply).toMatch(/VS Studio sent the VS-1680 model nothing in 150 s/)
  expect(reply).toMatch(/VS Studio did not answer: the Emulator view \(6\) shows where the ST is; a double-click on VSTUDIO\.PRG there opens it/)
  expect(seen.log.some(l => /VS Studio open in the Emulator view/.test(l.text))).toBe(false)
})

test('emu start --vs1680 passes the model to serve; --sync needs it and is Clock or MTC', async ($, on) => {
  const seen = engine(on)
  await $.session.start(START)
  const before = seen.spawned.length
  expect(await cmd($, 'emu start VSTUDIO.ST --sync MTC')).toBe('/atari emu start: --sync sets what the VS-1680 model sends: give --vs1680 with it')
  expect(await cmd($, 'emu start VSTUDIO.ST --vs1680 --sync smpte')).toBe('/atari emu start: --sync is Clock or MTC')
  expect(seen.spawned.length).toBe(before)
  await cmd($, 'emu start VSTUDIO.ST --vs1680')
  const argv = seen.spawned.find(a => a.some(x => x.endsWith('/emu.py'))) ?? []
  expect(argv.slice(argv.indexOf('--midi'), argv.indexOf('--midi') + 2)).toEqual(['--midi', 'vs1680'])
  expect(argv).not.toContain('--midi-sync')
  await tool($, { action: 'emu_start', image: 'VSTUDIO.ST', vs1680: true, sync: 'clock' })
  const again = seen.spawned.filter(a => a.some(x => x.endsWith('/emu.py'))).pop() ?? []
  expect(again.slice(again.indexOf('--midi'), again.indexOf('--midi') + 4)).toEqual(['--midi', 'vs1680', '--midi-sync', 'Clock'])
})

test('vs transport presses VS Studio\'s button through the worker and the VS view has the model\'s new word; the VS view shows the transport row', LIVE, async ($, on) => {
  const seen = engine(on, { serve: text('emu_running_vs') })
  await $.session.start(START)
  await cmd($, 'vs boot')
  const reply = await cmd($, 'vs transport PLAY')
  expect(vsCalls(seen)).toContainEqual(['transport', 'play'])
  expect(reply).toBe('play: the VS-1680 model is Playing at 0.3 s')
  // the model's folder is read again at once, never the desktop unit
  const reads = vsCalls(seen).filter(c => c[0] === 'emulator')
  expect(reads).toEqual([['emulator', 'status', '--dir', '/home/user/atari-st/emu/run/vs1680']])
  expect(seen.log.some(l => l.text === 'vs play: play: the VS-1680 model is Playing at 0.3 s' && l.level === 'ok')).toBe(true)
  await cmd($, 'view vs')
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const all = await texts(ui)
  expect(all).toContain('VS Studio transport:')
  for (const label of ['Zero', 'Rew', 'Fwd', 'Play', 'Stop', 'Record', 'Out', 'Stop the emulated ST', 'Open VS Studio again']) {
    expect(await ui.find({ type: 'Button', text: label })).toBeTruthy()
  }
  await ui.unmount()
})

test('vs transport: a wrong word or no emulated ST runs nothing', async ($, on) => {
  const idle = engine(on)
  await $.session.start(START)
  expect(await cmd($, 'vs transport pause')).toBe('/atari vs transport: zero, rew, fwd, play, stop, record, out')
  expect(await cmd($, 'vs transport play')).toMatch(/^no emulated ST is running: \/atari vs boot/)
  expect(vsCalls(idle).filter(c => c[0] === 'transport')).toEqual([])
})

test('vs transport: a model that does not follow the button is the worker\'s error, logged as one', LIVE, async ($, on) => {
  const stuck = [
    JSON.stringify({ ok: false, what: 'fwd', want: 'Forward', mode: 'Stopped', seconds: 12.0, waited_s: 8.0, ev: 'vs_transport', t: 1796586300.0 }),
    JSON.stringify({ error: 'fwd: the VS-1680 model is Stopped at 12.0 s after 8 s, not Forward: VS Studio may be asking a question or on a page that swallows the click (the Emulator view shows it)', ev: 'error', t: 1796586300.0 }),
  ].join('\n')
  const seen = engine(on, { serve: text('emu_running_vs'), vs: args => (args[0] === 'transport' ? { code: 3, lines: stuck } : undefined) })
  await $.session.start(START)
  await cmd($, 'vs boot')
  const reply = await cmd($, 'vs transport fwd')
  expect(reply).toMatch(/fwd: the VS-1680 model is Stopped at 12\.0 s after 8 s, not Forward/)
  expect(seen.log.some(l => l.level === 'error' && /^vs fwd: /.test(l.text))).toBe(true)
})

// ---------------------------------------------------------------- the VS-1680 emulator

test('vs emulator status gives the virtual recorder: transport, sixteen tracks, the last MIDI packets, and the VS view shows them', async ($, on) => {
  const seen = engine(on)
  await $.session.start(START)
  const reply = await tool($, { action: 'vs_emulator', value: 'status' })
  expect(reply.split('\n')).toEqual(logOf('vs_emulator_status'))
  expect(reply).toMatch(/recorder: Stopped at 0\.0 s, device ID 17, Clock sync, 378 bytes from the Atari, 657 to it/)
  expect((seen.recorder?.tracks as unknown[]).length).toBe(16)
  expect(seen.recorder?.runDir).toBe(EMULATOR.run_dir)
  await cmd($, 'view vs')
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const all = await texts(ui)
  expect(all.find(t => /^Stopped/.test(t))).toMatch(/^Stopped {2}00:00:00\.0 {2}device ID 17, Clock sync, 378 bytes from the Atari, 657 to it$/)
  expect(all.filter(t => /^track +\d/.test(t)).map(t => t.replace(/\s+/g, ' '))).toEqual(['track 1 2 3 4 5 6 7 8', 'track 9 10 11 12 13 14 15 16'])
  expect(all.find(t => /^level /.test(t))).toMatch(/^level {2}▇100 ▇100/)
  expect(all.find(t => /^status +Play/.test(t))).toMatch(/^status +Play Play Play Play Play Play Play Play$/)
  expect(all.filter(t => /^ {2}(RX|TX) /.test(t)).length).toBe(5)
  expect(all.some(t => /^ {2}RX Read 1 at 02 11 01 {2}f0 41 10 00 0e 11 02 11 01 00 00 01 6b f7$/.test(t))).toBe(true)
  await ui.unmount()
})

test('vs emulator start and stop reach the worker; a wrong word or sync is refused before it runs', async ($, on) => {
  const seen = engine(on)
  await $.session.start(START)
  await cmd($, 'vs status')
  expect(await cmd($, 'vs emulator start --sync mtc')).toMatch(/already running: \/atari vs emulator stop ends it/)
  expect(vsCalls(seen).pop()).toEqual(['emulator', 'start', '--sync', 'MTC'])
  await tool($, { action: 'vs_emulator', value: 'start' })
  expect(vsCalls(seen).pop()).toEqual(['emulator', 'start'])
  const calls = vsCalls(seen).length
  expect(await cmd($, 'vs emulator start --sync SMPTE')).toBe('/atari vs emulator start: --sync is Clock or MTC')
  expect(await cmd($, 'vs emulator dance')).toBe('/atari vs emulator: start [--sync Clock|MTC] [--control], stop or status')
  expect(vsCalls(seen).length).toBe(calls)
  expect(await cmd($, 'vs emulator stop')).toBe('VS-1680 emulator: inactive')
  expect(vsCalls(seen).pop()).toEqual(['emulator', 'stop'])
  expect(seen.vstudio?.emulator).toBe('inactive')
  expect(seen.recorder).toBeNull()
  expect(seen.log.some(l => l.level === 'ok' && l.text === 'VS-1680 emulator stop: stopped')).toBe(true)
  await cmd($, 'view vs')
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const all = await texts(ui)
  expect(all.find(t => /^VS-1680 emulator /.test(t))).toMatch(/^VS-1680 emulator inactive/)
  expect(all.some(t => /^Stopped/.test(t))).toBe(false)
  await ui.unmount()
})

test('while the VS view is the page the recorder\'s state file is read once a second: a change redraws, no change writes nothing, another page ends it', { timeoutMs: 20000 }, async ($, on) => {
  let state = JSON.stringify(EMULATOR.recorder)
  const seen = engine(on, { file: path => (path === STATE_FILE ? state : undefined) })
  const clock = seen.clock
  await $.session.start(START)
  await clock.settle()
  await cmd($, 'vs emulator status')
  await cmd($, 'view vs')
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await texts(ui)).some(t => /^Stopped/.test(t))).toBe(true)
  const reads = () => seen.reads.filter(p => p === STATE_FILE).length
  await clock.advance(1000)
  expect(reads()).toBe(1)

  // the recorder plays, and track 1's fader moved
  state = JSON.stringify({ ...EMULATOR.recorder, mode: 'Playing', seconds: 72.5, tracks: EMULATOR.recorder.tracks.map((t, i) => (i === 0 ? { ...t, level: 64 } : t)) })
  await clock.advance(1000)
  const all = await texts(ui)
  expect(all.find(t => /^Playing/.test(t))).toMatch(/^Playing {2}00:01:12\.5 /)
  expect(all.find(t => /^level /.test(t))).toMatch(/^level {2}▅ 64 ▇100/)
  expect((seen.recorder?.tracks as { level: number }[])[0]?.level).toBe(64)
  // the same file again: read, and nothing written
  const sets = seen.sets.length
  await clock.advance(1000)
  expect(reads()).toBe(3)
  expect(seen.sets.length).toBe(sets)
  // every thirtieth second the worker is asked for the unit's own word and the last packets
  const asked = vsCalls(seen).filter(a => a[0] === 'emulator' && a[1] === 'status').length
  await clock.advance(27000)
  expect(vsCalls(seen).filter(a => a[0] === 'emulator' && a[1] === 'status').length).toBe(asked + 1)
  // another page: the watch ends at its next tick, and reads no more
  await cmd($, 'view rig')
  await clock.advance(1000)
  const after = reads()
  await clock.advance(5000)
  expect(reads()).toBe(after)
  await ui.unmount()
})

test('the VS view\'s buttons ask the worker: status, the recorder, the emulator', async ($, on) => {
  const seen = engine(on)
  await $.session.start(START)
  await cmd($, 'vs status')
  await cmd($, 'view vs')
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  await ui.press({ key: 'vs-recorder' })
  expect(vsCalls(seen).pop()).toEqual(['emulator', 'status'])
  expect((await texts(ui)).some(t => /^Stopped/.test(t))).toBe(true)
  await ui.press({ key: 'vs-emulator-stop' })
  expect(vsCalls(seen).pop()).toEqual(['emulator', 'stop'])
  await ui.press({ key: 'vs-emulator' })
  expect(vsCalls(seen).pop()).toEqual(['emulator', 'start'])
  await ui.press({ key: 'vs-stage' })
  expect(vsCalls(seen).some(a => a[0] === 'stage')).toBe(true)
  await ui.unmount()
})

// ---------------------------------------------------------------- help, guide, the rig card

test('help lists the vs verbs; the guide gives the recorder\'s settings and how the program was started', async ($, on) => {
  engine(on)
  await $.session.start(START)
  const help = await cmd($, 'help vs')
  for (const verb of ['status', 'build', 'stage', 'install', 'emulator', 'boot', 'guide', 'link', 'ctl']) expect(help).toMatch(new RegExp(`/atari vs ${verb}\\b`))
  expect(help).not.toContain('\u2014')
  const guide = await tool($, { action: 'vs_guide' })
  expect(guide).toMatch(/MMC Slave, Device ID 17, MIDI Thru = Out, SysEx Rx and Tx on, Mixer Control Type = C\.C\./)
  expect(guide).toMatch(/open A:\\VSTUDIO\.PRG with VSTUDIO\.RSC beside it \(how it ran on the real rig on 2026-12-06\)/)
  expect(guide).toMatch(/"Drives \+ Studio Controls" \(v1\.2\.0-vsctl2/)
  expect(guide).toMatch(/vs emulator start --control/)
  expect(guide).not.toContain('\u2014')
  const gem = await cmd($, 'help gem')
  for (const verb of ['status', 'shot', 'crash', 'click', 'dclick', 'drag', 'tap', 'type', 'launch', 'batch']) expect(gem).toMatch(new RegExp(`/atari gem ${verb}\\b`))
  // vs1680 and vstudio name the same group
  expect(await cmd($, 'vs1680 guide')).toBe(guide)
})

// ---------------------------------------------------------------- the SidecarTridge link (stlink.py)

test('vs link, vs ctl and gem reach stlink.py with their words; a bad coordinate, scancode or action runs nothing', async ($, on) => {
  const seen = engine(on)
  await $.session.start(START)
  expect(await cmd($, 'vs link')).toMatch(/no live relay/)
  expect(linkCalls(seen).pop()).toEqual(['status'])
  await cmd($, 'vs ctl page arrange')
  expect(linkCalls(seen).pop()).toEqual(['studio', 'page', 'arrange'])
  await cmd($, 'vs ctl click 112 5 --link /home/user/vs-studio-link')
  expect(linkCalls(seen).pop()).toEqual(['studio', '--link', '/home/user/vs-studio-link', 'click', '112', '5'])
  await tool($, { action: 'vs_ctl', value: 'drag', x: 30, y: 150, x2: 30, y2: 90 })
  expect(linkCalls(seen).pop()).toEqual(['studio', 'drag', '30', '150', '30', '90'])
  await tool($, { action: 'vs_ctl', value: 'transport', text: 'play' })
  expect(linkCalls(seen).pop()).toEqual(['studio', 'transport', 'play'])
  await tool($, { action: 'vs_ctl', value: 'joy', text: 'up fire' })
  expect(linkCalls(seen).pop()).toEqual(['studio', 'joy', 'up', 'fire'])
  await tool($, { action: 'vs_ctl', value: 'screen', out: '/tmp/s.png' })
  expect(linkCalls(seen).pop()).toEqual(['studio', 'screen', '/tmp/s.png'])
  await cmd($, 'gem status')
  expect(linkCalls(seen).pop()).toEqual(['gem', 'status'])
  await cmd($, 'gem shot --out /tmp/g.png')
  expect(linkCalls(seen).pop()).toEqual(['gem', 'screen', '/tmp/g.png'])
  await tool($, { action: 'gem_launch', x: 470, y: 58, link: '/home/user/l' })
  expect(linkCalls(seen).pop()).toEqual(['gem', '--link', '/home/user/l', 'launch-studio', '470', '58'])
  await cmd($, 'gem tap 1c s')
  expect(linkCalls(seen).pop()).toEqual(['gem', 'tap', '1C', 's'])
  await cmd($, 'gem type "A:\\VSTUDIO.PRG"')
  expect(linkCalls(seen).pop()).toEqual(['gem', 'type', 'A:\\VSTUDIO.PRG'])
  await cmd($, 'gem type "ABC" --link /home/user/l')
  expect(linkCalls(seen).pop()).toEqual(['gem', '--link', '/home/user/l', 'type', 'ABC'])
  await cmd($, 'gem batch "move 84 4" "down l" --link /home/user/l')
  expect(linkCalls(seen).pop()).toEqual(['gem', '--link', '/home/user/l', 'batch', 'move 84 4', 'down l'])
  const before = linkCalls(seen).length
  expect(await tool($, { action: 'gem_click', x: -1, y: 4 })).toMatch(/non-negative integer/)
  expect(await cmd($, 'gem tap zz')).toMatch(/hex digits/)
  expect(await tool($, { action: 'vs_ctl', value: 'click', x: 1.5, y: 2 })).toMatch(/non-negative integer/)
  expect(await cmd($, 'vs ctl')).toMatch(/needs value/)
  expect(await cmd($, 'vs ctl dance')).toMatch(/the action is one of info/)
  expect(await tool($, { action: 'vs_ctl', value: 'key', text: '--timeout' })).toMatch(/may not start with '-'/)
  expect(await tool($, { action: 'vs_ctl', value: 'page', commands: ['arrange', '--tty', '/dev/ttyS0'] })).toMatch(/may not start with '-'/)
  expect(linkCalls(seen).length).toBe(before)
})

test('vs build --ref and vs emulator start --control pass their words to the worker', async ($, on) => {
  const seen = engine(on)
  await $.session.start(START)
  await cmd($, 'vs status')
  await cmd($, 'vs build --ref feature/sidecart-control')
  const argv = seen.spawned.filter(a => a.some(x => x.endsWith('/vstudio.py'))).pop() ?? []
  expect(argv.slice(argv.findIndex(x => x.endsWith('/vstudio.py')) + 1)).toEqual(['build', '--ref', 'feature/sidecart-control'])
  expect(await tool($, { action: 'vs_build', ref: '--upload-pack=x' })).toMatch(/names a branch, tag or commit/)
  await cmd($, 'vs emulator start --control')
  expect(vsCalls(seen).pop()).toEqual(['emulator', 'start', '--control'])
  await tool($, { action: 'vs_emulator', value: 'start', sync: 'MTC', control: true })
  expect(vsCalls(seen).pop()).toEqual(['emulator', 'start', '--sync', 'MTC', '--control'])
})

test('the VS view names the ref and commit the build came from, and the control disk beside it', async ($, on) => {
  const status = [
    JSON.stringify({ ev: 'vstudio', dir: '/home/user/atari-st/vstudio/src', found: true, stale: [], missing_tools: [],
      prg: { path: '/x/VSTUDIO.PRG', bytes: 62210, sha256: 'f35399477b3feb2e4681d7f63d8ab071d8cad32495507c6bdb9de45b1fe65c04', mtime: 1796750000 },
      image: { path: '/x/VSTUDIO.ST', bytes: 737280, sha256: 'd148664bea8aea045182706d33e4fdbcc76eeba0eda09b006d36cebcb9241324', mtime: 1796750000 },
      control: { path: '/x/VSCTRL.ST', bytes: 737280, sha256: 'f3393c15b2655f64aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa', mtime: 1796750000 },
      ref: { repo: '/home/user/Projects/vs-studio', ref: 'feature/sidecart-control', sha: '6d8e1b8aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa', date: '2026-12-08', subject: 'Test a Wi-Fi-only GEM cold boot' },
      emulator: 'inactive' }),
    JSON.stringify({ ev: 'log', text: 'VS Studio in /home/user/atari-st/vstudio/src' }),
  ].join('\n')
  const seen = engine(on, { vs: args => (args[0] === 'status' ? { lines: status, code: 0 } : undefined) })
  await $.session.start(START)
  await cmd($, 'vs status')
  expect(seen.vstudio?.ref).toEqual({ ref: 'feature/sidecart-control', sha: '6d8e1b8aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa', date: '2026-12-08', subject: 'Test a Wi-Fi-only GEM cold boot' })
  await cmd($, 'view vs')
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const all = await texts(ui)
  expect(all.some(t => t.includes('from feature/sidecart-control at 6d8e1b8 (2026-12-08: Test a Wi-Fi-only GEM cold boot)'))).toBe(true)
  expect(all.some(t => t.includes('VSCTRL.ST') && t.includes('f3393c15b2655f64'))).toBe(true)
  await ui.unmount()
})
