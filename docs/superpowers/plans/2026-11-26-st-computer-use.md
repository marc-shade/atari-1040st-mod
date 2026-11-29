# ST Computer Use Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A desk accessory `REMOTE.ACC` plus a host worker and mod verbs let an agent take screenshots of the real 1040ST and press its keys and mouse, with the cartridge in DevOps [G] mode.

**Architecture:** The ST side is one freestanding m68k accessory (own start code, own AES trap stubs) that polls `D:\REMOTE\CMD.TXT` on an AES timer, runs each batch once, injects keys through the TOS 1.00 ROM scancode routine and mouse packets through `mousevec`, and writes `ACK.TXT`, `SCREEN.PI` and `KEYTBL.BIN`. The host side, `scripts/remote.py`, writes batches through `card.py` (temporary name, then rename), waits for the matching ACK and converts screenshots with `stprobe.degas_to_png`. The mod maps `rc_*` tool actions and `/atari rc ...` onto that worker.

**Tech Stack:** m68k-linux-gnu-gcc (`atari/build.sh`), Hatari 2.6.1 with Marc's TOS 1.00 dump, Python 3 (unittest/pytest), the mod's TypeScript (`hooks/`, `claude plugin test`).

**Spec:** `docs/superpowers/specs/2026-11-26-st-computer-use-design.md` (approved by Marc 2026-11-26).

## Global Constraints

- Clean-room code only; md-devops, KEYB_INJ and aVNCServ are research input, never copied.
- ST code: `-m68000 -mpcrel`, no GOT, position independent (build.sh's two-base check), d2/a2 scratch around traps (`TRAP_SAFE`).
- Private ROM addresses (`$FC29AA` scancode routine, `Iorec(1)` at `$0DB0`) are used only after the ROM CRC-32 equals `$D331AF30`; any other ROM gets the documented fallback or a refusal in `ACK.TXT`.
- GEMDRIVE v1.1.0 rules: `Fopen`/`Fcreate`/`Frename`/`Fdelete` paths live in a 256-byte zero-padded buffer; no `Fseek`; reads and writes at most 4,000 bytes and even-sized; the `Fclose` result counts.
- Never call GEMDOS, AES or VDI from an interrupt; injection calls happen in accessory context with the SR raised to IPL 6 around each call.
- No key or button stays held after a batch ends or fails.
- A batch is never run twice; a batch already present when the accessory starts is never run.
- The accessory writes only `D:\REMOTE\ACK.TXT`, `ACK.TMP`, `SCREEN.PI`, `SCREEN.TMP`, `KEYTBL.BIN`.
- Runner mode [U] is not used anywhere in this feature.
- Signed agent commits (`Phoenix Agent (ai-lab)`); the agent never pushes.
- No em dashes in README text or anything Marc sends.

## Protocol (fixed by this plan; every task uses it)

`CMD.TXT`, ASCII, lines end `\r\n`:

```
RC1 <session:8 hex> <seq:decimal> <count:decimal> <sum:4 hex>
<command>
...
```

`sum` is the 16-bit sum of every byte after the header line's `\r\n`. Commands (coordinates in screen pixels, scancodes 2 hex digits):

| Command | Meaning |
|---|---|
| `hello` | rewrite `KEYTBL.BIN` (3 x 128 bytes: unshifted, shifted, Caps Lock from `Keytbl`), report version and ROM check |
| `shot` | write `SCREEN.PI` |
| `key <sc> d\|u` | one key edge |
| `tap <sc> [s][c][a]` | press modifiers (left Shift `2A`, Control `1D`, Alternate `38`), the key, release in reverse |
| `move <x> <y>` | pointer to an absolute position |
| `down l\|r`, `up l\|r` | one button edge at the current position |
| `click <x> <y> l\|r` | move, press, release |
| `dclick <x> <y>` | move, two left clicks inside one batch |
| `drag <x1> <y1> <x2> <y2>` | move, left down, move with the button held, left up |
| `wait <ms>` | AES timer wait, 1 to 5000 |

`ACK.TXT` (written as `ACK.TMP`, then renamed):

```
RC1 <session> <seq> ok|err <mouse x> <mouse y> <rez>
[E <command index, 1-based> <reason word>]
[V REMOTE <version> rom=<8 hex crc> inject=rom|ring|none menu=<id>]   (after hello)
```

`SCREEN.PI`: resolution word, 16 palette words, 32,000 screen bytes (the STPROBE format).

## Review Focus

- A batch file that is mid-rename or truncated when the accessory opens it: must be refused by count/sum, not half run.
- The accessory restarted (ST reset) with the last `CMD.TXT` still on the card: must not rerun it (covered in Task 3).
- A GEM program that holds `wind_update` (menu dropped down by the user, a modal dialog): `shot` waits for the screen (TOS 1.00 has no non-blocking `wind_update`), so the host must report `timeout` with the last ACK, never a stale screenshot as new (covered in Task 4).
- Coordinates outside the screen for the current resolution: refused with `E <i> range`, nothing pressed (covered in Task 5).
- The host's ACK wait across a cartridge that stops answering mid-batch: `remote.py` reports a timeout with the last ACK it saw, never a success (covered in Task 3).

---

### Task 1: Transport check on the real ST (RCCHECK.TOS, `remote.py check`)

Proves the spec's first risk before anything else: the ST in [G] mode sees a file the host just wrote, and writing 32 KB through GEMDRIVE is fast enough.

**Files:**
- Create: `atari/rccheck.c`, `scripts/remote.py` (transport layer and `check` verb only), `scripts/test_remote.py`
- Modify: `atari/build.sh` (target `rccheck` → `RCCHECK.TOS`)

**Interfaces:**
- Produces: `remote.Transport(card)` with `write_batch(name_tmp, name_final, data: bytes)`, `read(name) -> bytes | None`, `wait_for(name, pred, timeout_s) -> bytes | None`; `remote.py check` emits `{"ev":"check","seen":bool,"write_ms":int,"read_ms":int,"api_ms":int}`.
- RCCHECK.TOS: reads `D:\REMOTE\CHECK.IN` (host writes 64 bytes of a known pattern), writes `D:\REMOTE\CHECK.OUT` with `seen=<0|1> write_ms=<n> read_ms=<n>` after timing a 32,000-byte write and read-back of `D:\REMOTE\CHECK.BIG` with the 200 Hz counter (`$4BA`, read via `Supexec`), then waits for a key.

- [ ] **Step 1:** Write `test_remote.py::TransportTest::test_write_batch_puts_tmp_then_renames` against a fake card (pattern: `scripts/test_card.py` `FakeCard`) asserting the call order `put(tmp)`, `mv(tmp, final)` and that a failing `mv` raises and leaves no `final`. Run `cd scripts && python3 -m pytest -q test_remote.py`; expect FAIL (no module).
- [ ] **Step 2:** Implement `Transport` in `scripts/remote.py` over `card.open_card(host)`; JSON Lines out with `emit` like `card.py`; module docstring ends in `Gaps / not covered`. Run the test; expect PASS.
- [ ] **Step 3:** Write `rccheck.c`; add the `rccheck` case to `build.sh`. Run `atari/build.sh ~/atari-st/tools rccheck`; expect `ok: ... RCCHECK.TOS ... position independent, no GOT`.
- [ ] **Step 4:** Hatari check: `atari/test_remote_hatari.py check` runs RCCHECK.TOS under GDBUGS.TOS (EmuTOS, `--harddrive`, pattern from `test_studio_hatari.py:60-95`) with `CHECK.IN` pre-written, expects `CHECK.OUT` with `seen=1`. Run it; expect `PASS check`.
- [ ] **Step 5:** Commit (`feat(remote): RCCHECK transport check and remote.py transport`).
- [ ] **Step 6 (needs Marc at the ST):** `remote.py check --upload` puts RCCHECK.TOS and CHECK.IN in `/REMOTE/`. Marc boots [G] mode, copies `RCCHECK.TOS` to the floppy in A: and double-clicks it there (corrected 2026-11-29: DevOps v1.1.0 cannot start a program from D: on TOS 1.00, see the spec's Boot floppy note). `remote.py check` reads `CHECK.OUT`. Expected: `seen=1`, `write_ms` + `read_ms` under 5,000. On `seen=0` or no API answer: stop the plan and report to Marc (spec: no fallback to [U]). Record the numbers in the ledger and the spec's Gaps.

Tasks 2 to 9 touch only this host and Hatari, so they may proceed while Step 6 waits for Marc; if Step 6 fails, they stop.

### Task 2: Accessory skeleton: start code, AES stubs, Desk menu entry, `hello`

**Files:**
- Create: `atari/acc_crt0.S`, `atari/aes.S`, `atari/remote.c`, `atari/test_remote_hatari.py` (harness), `atari/remote_desk.inf` (the test and release `DESKTOP.INF`: D: icon, A: window layout)
- Modify: `atari/build.sh` (`build_one` takes the start file as an optional third argument; target `remote` → `REMOTE.ACC` with `acc_crt0`)

**Interfaces:**
- `acc_crt0.S`: entry with the basepage in `a0` (accessories get no stack): set `sp` to a stack in bss, clear nothing TOS already cleared, `bsr main`, and never return (main loops forever).
- `aes.S`: `long aes(int opcode, ...)` style is the builder's choice; must provide `appl_init`, `menu_register`, `evnt_multi`, `evnt_timer`, `graf_mkstate`, `wind_update`, `graf_handle`; and the GEMDOS/XBIOS stubs reused from `crt0.S` (`Fopen`, `Fcreate`, `Fread`, `Fwrite`, `Fclose`, `Frename`, `Fdelete`, `Supexec`, `Keytbl`, `Kbdvbase`, `Iorec`, `Getrez`, `Physbase`, `Setcolor`, `Vsync`).
- `remote.c`: `main` registers `"  Remote"`, loops on `evnt_multi(MU_TIMER|MU_MESAG, 200 ms)`; at start computes the ROM CRC-32 once (`$FC0000`, 192 KB) and sets `inject = rom` when it is `$D331AF30`, else `ring` when `Iorec(1)` returns a sane record, else `none`.
- Harness: `test_remote_hatari.py CASE...` boots Hatari (`--tos` Marc's TOS 1.00 dump, path from `$TOS100` as in `test_stprobe_hatari.sh:33`; `--machine st --memsize 1 --monitor rgb --tos-res low`; floppy A: an image built with `stdisk.py` holding `REMOTE.ACC`, `DESKTOP.INF`, `AUTO\GDSHIM.PRG`; `--harddrive <work>/d --gemdos-drive d`), writes batches into `<work>/d/REMOTE/` with `remote.Transport` over a local-folder card stand-in, and reads ACKs. `GDSHIM.PRG` (new, `atari/gdshim.c` + `gdbugs_sys.S`) installs the GDBUGS refusals and stays resident with `Ptermres`.

- [ ] **Step 1:** Harness case `hello`: send `hello`, expect `ACK.TXT` `RC1 <s> 1 ok ...`, a `V REMOTE 1 rom=d331af30 inject=rom menu=<n>` (n 0 to 5) line and a 384-byte `KEYTBL.BIN`. Run it; expect FAIL (no REMOTE.ACC).
- [ ] **Step 2:** Implement start code, stubs, `gdshim.c`, the loop and `hello` (ACK written as `ACK.TMP` then `Frename`; delete an old `ACK.TXT` first, since GEMDOS rename refuses an existing target). Build `remote gdshim`; expect two `ok:` lines.
- [ ] **Step 3:** Run case `hello`; expect PASS. Also run `atari/test_sstack_hatari.sh` and `atari/test_hatari.sh` (existing programs still build and pass with the changed `build_one`).
- [ ] **Step 4:** Commit (`feat(remote): REMOTE.ACC skeleton, AES stubs, Hatari harness`).

### Task 3: Batches: header check, run once, never on start, host `send`

**Files:**
- Modify: `atari/remote.c`, `scripts/remote.py`, `scripts/test_remote.py`, `atari/test_remote_hatari.py`

**Interfaces:**
- Host: `remote.encode(session: str, seq: int, cmds: list[str]) -> bytes`; `remote.parse_ack(data: bytes) -> dict` (`session, seq, ok, x, y, rez, error, version`); `remote.Remote(transport, state_path)` with `send(cmds, timeout_s=20) -> dict`; session is 8 random hex digits made when the state file (`~/.local/state/atari-remote.json`, `$ATARI_REMOTE_STATE` overrides) is created; `seq` increments per send and is saved before the write.
- `remote.py send CMD...` and `remote.py status` (a `hello` batch).

- [ ] **Step 1:** Python tests: `test_encode_header_sum` (the header's sum equals `sum(body) & 0xFFFF` computed in the test from the body bytes; a one-byte change in the body changes it), `test_parse_ack_ok_and_err`, `test_send_times_out_with_the_last_ack_seen` (fake transport never returns the seq; result `{"ok": False, "error": "timeout", "last": ...}`), `test_seq_saved_before_write`. Run; expect FAIL.
- [ ] **Step 2:** Implement; run; expect PASS.
- [ ] **Step 3:** Hatari cases: `once` (the same file content written twice: second gets no new ACK within 3 s); `badsum` (wrong sum: `err`, `E 0 sum`, no command run); `count` (fewer lines than `count`: `E 0 count`); `onstart` (a valid `CMD.TXT` with seq 9 present before boot: no ACK for 9 after boot; a later seq 10 runs). Run; expect FAIL, implement in `remote.c`, run; expect PASS.
- [ ] **Step 4:** Commit (`feat(remote): batch protocol, run once, host send/status`).

### Task 4: Screenshots

**Files:** Modify `atari/remote.c`, `scripts/remote.py`, `scripts/test_remote.py`, `atari/test_remote_hatari.py`

**Interfaces:**
- ST: `shot` = `wind_update(BEG_UPDATE)` (blocks while another program holds the screen; TOS 1.00 has no check-and-return mode), `Vsync`, copy palette (`Setcolor(i,-1)`) and 32,000 bytes from `Physbase` into bss, `wind_update(END_UPDATE)`, write `SCREEN.TMP` in 4,000-byte chunks, rename to `SCREEN.PI`.
- Host: `remote.py shot [--out PNG]` sends `shot`, fetches `/REMOTE/SCREEN.PI`, writes the PNG (default `~/atari-st/remote/shot-<UTC stamp>.png`) via `stprobe.degas_to_png`, emits `{"ev":"shot","png":path,"rez":n,"x":..,"y":..}`.

- [ ] **Step 1:** Hatari case `shot`: take a shot and, through the fifo, a Hatari screenshot (`hatari-shortcut screenshot` with `--screenshot-dir <work>`); compare pixels outside the 16 x 16 box around the reported mouse position; expect identical. Python tests `test_shot_writes_png_from_screen_pi` and `test_shot_on_timeout_returns_no_png` (an old `SCREEN.PI` on the card is never reported as the new shot). Run both; expect FAIL.
- [ ] **Step 2:** Implement; run; expect PASS.
- [ ] **Step 3:** Commit (`feat(remote): screenshots`).

### Task 5: Mouse

**Files:** Modify `atari/remote.c`, `atari/test_remote_hatari.py`, `atari/remote_desk.inf`; Create `atari/keytest.c` (`KEYTEST.PRG`, a GEM test app, Hatari only, never installed)

**Interfaces:**
- ST: one packet = `Supexec`-run routine that raises SR to IPL 6, calls `*(Kbdvbase()+0x10)` with `a0` and the stacked pointer both at the 3-byte packet, restores SR. `move` reads the position with `graf_mkstate`, sends deltas of at most ±100 per packet with a 20 ms `evnt_timer` between packets, reads back, corrects up to 3 rounds; still off by more than 1 pixel: `E <i> move`. Coordinates outside the current resolution: `E <i> range`, nothing sent. Button edges keep the held bits during motion; at batch end and on any error, held buttons are released.
- KEYTEST.PRG: `appl_init`, opens no window, `evnt_multi(MU_KEYBD|MU_BUTTON|MU_TIMER)`; keeps its events in memory and rewrites `D:\KEYTEST.TXT` whole after each one (no `Fseek` under the GEMDRIVE refusals), one line per event: `K <hex word>` or `B <x> <y> <buttons> <clicks>`; first line `START`.

- [ ] **Step 1:** Hatari cases: `range` (`click 999 999 l`: `E 1 range`); `dclick` (double-click the A: icon at its `DESKTOP.INF` position, then double-click KEYTEST.PRG's icon in the opened window, located on the ACC's own screenshot by the builder's method: `KEYTEST.TXT` must start with `START`); `click` (`click 100 120 l` while KEYTEST runs: a `B 100 120 1 1` line); `menu` (with KEYTEST closed, `click` on the "File" title: screenshot rows under the title change, then `click` off the menu closes it again); `drag` (drag the A: window's title bar by +40,+20: the window frame moves by that amount on the screenshot); `release` (`down l` alone in a batch: after the ACK, `graf_mkstate` in a `hello` reports no button held). Run; expect FAIL.
- [ ] **Step 2:** Implement; run; expect PASS.
- [ ] **Step 3:** Commit (`feat(remote): mouse moves, clicks, double-clicks, drags`).

### Task 6: Keyboard

**Files:** Modify `atari/remote.c`, `scripts/remote.py`, `scripts/test_remote.py`, `atari/test_remote_hatari.py`

**Interfaces:**
- ST: `inject = rom`: `Supexec` routine, IPL 6, `move.b sc,d0; lea Iorec1,a0; suba.l a5,a5; jsr $FC29AA`, registers saved and restored around it. `inject = ring`: insert `$00KK00AA` translated from `KEYTBL` into the `Iorec(1)` ring at IPL 7 (new-tail ordering from the spec research), key-up edges ignored. `inject = none`: `E <i> nokbd`. Pressed keys are tracked and released at batch end and on errors.
- Host: `remote.keymap(keytbl: bytes) -> dict[str, tuple[int, str]]` (character to scancode and modifier flags, built from unshifted then shifted tables; `\n` maps to Return `1C`); `remote.py type TEXT` turns text into `tap` commands (a character with no key: refused before anything is sent); `remote.py key SC [d|u]`, `tap SC [MODS]`. The keymap is cached in the state file, refreshed by `status`.

- [ ] **Step 1:** Python tests: `test_keymap_from_us_table` (a 384-byte table built in the test from the US layout: `'A' -> (0x1E, 's')`, `'a' -> (0x1E, '')`, `'!' -> (0x02, 's')`), `test_type_refuses_unmapped_before_sending`. Hatari case `type`: KEYTEST running, `type "Hello, ST!\n"`: `KEYTEST.TXT` key words equal the ones TOS 1.00 produces for those keys (`H` = `0x2348`, ..., Return `0x1C0D`); case `held`: `key 2A d` alone: after the ACK `Kbshift(-1)` (reported by `hello`) shows no Shift. Run; expect FAIL.
- [ ] **Step 2:** Implement; run; expect PASS.
- [ ] **Step 3:** Commit (`feat(remote): keyboard through the ROM scancode routine`).

### Task 7: Other ROMs refuse safely

**Files:** Modify `atari/test_remote_hatari.py`

- [ ] **Step 1:** Case `tos104` boots `/data/retro/roms/tos104us.img`: `hello` reports `rom=<not d331af30> inject=ring`; `tap 1E` appears in KEYTEST as `0x1E61`; `key 2A d` reports ok with no effect; mouse `click` still works (mousevec is public). Run; fix anything that fails; expect PASS.
- [ ] **Step 2:** Commit (`test(remote): TOS 1.04 uses the public paths only`).

### Task 8: Mod verbs and pane

**Files:** Modify `hooks/actions.ts` (group `rc`), `hooks/register.tsx` (actions `rc_status`, `rc_shot`, `rc_key`, `rc_tap`, `rc_type`, `rc_move`, `rc_click`, `rc_dclick`, `rc_drag`, `rc_batch`; argument fields `x`, `y`, `x2`, `y2`, `text`, `scancode`, `mods`, `button`, `commands`), `hooks/pane.tsx` (the latest screenshot path and ACK line under a "Remote" heading), `hooks/pane.test.tsx`, `README.md` (an "ST computer use" section: boot floppy, verbs, limits)

**Interfaces:** each verb plans `remote.py <verb> ...` the way `probe` verbs plan `stprobe.py` (`hooks/actions.ts:296-308`); `rc_shot` returns the PNG path so an agent can Read it.

- [ ] **Step 1:** Tests in `pane.test.tsx` with recorded worker output: `rc_click` plans `remote.py click 10 20 --button left`; `rc_type` refuses an empty text; `rc_shot` result names the PNG; the pane shows the last ACK. Run `claude plugin test .`; expect the new tests to FAIL.
- [ ] **Step 2:** Implement; run `claude plugin test .`, `claude plugin validate .`, `npx tsc -p .`; expect all pass and validate clean.
- [ ] **Step 3:** Commit (`feat(mod): rc verbs and the Remote pane`).

### Task 9: Install kit

**Files:** Modify `scripts/remote.py` (`install` verb), `scripts/test_remote.py`, `README.md`

**Interfaces:** `remote.py install` creates `/REMOTE/` on the card and uploads `REMOTE.ACC`, `DESKTOP.INF` (from `atari/remote_desk.inf`), `RCCHECK.TOS`; it never deletes anything. README tells Marc: format a double-sided disk on the ST, boot [G], copy `REMOTE.ACC` and `DESKTOP.INF` from `D:\REMOTE\` to A:\, reboot.

- [ ] **Step 1:** Test `test_install_uploads_three_files_and_deletes_nothing` (fake card records calls). Run; FAIL; implement; PASS. Full suite: `cd scripts && python3 -m pytest -q`; expect all pass.
- [ ] **Step 2:** Commit (`feat(remote): install kit`).

### Task 10: Acceptance on the real 1040ST (needs Marc)

- [ ] **Step 1:** `remote.py install`; Marc builds the boot floppy per the README and boots [G] mode.
- [ ] **Step 2:** Run the spec's acceptance list against the real ST through `remote.py`, each checked on its screenshot: Desk menu shows "Remote"; a menu opens on click; a double-click on A: opens its window; a drag moves it; a repeated batch does nothing; a held key and a held button are released. Typing is checked in a desktop dialog that echoes text (the builder picks one on TOS 1.00, e.g. Install Application's argument field) since KEYTEST is Hatari only.
- [ ] **Step 3:** Record results (pass/fail per item, screenshot paths, timings) in `docs/reports/2026-11-<dd>-st-computer-use-acceptance.md` ending in `Gaps / not covered`; commit; update memory `atari-1040st-sidecartridge` / `atari-st-music-library-studio` with the working state.
