# Emulated SidecarTridge Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The mod's emulator boots with a SidecarTridge that runs the real DevOps ST-side ROM, answered by a host program, so the setup screen, GEMDRIVE D:, the runner and the mod's cartridge verbs work in Hatari.

**Architecture:** Hatari maps the ROM image as its cartridge. Trace breakpoints print CPU registers at the firmware's send routines and wait loops; `emu.py serve` hands them to a link layer that builds a command, a cartridge model performs it and returns memory writes, and the link sends them as one debugger script through Hatari's command fifo. An HTTP server in the same process gives the mod's workers the real cartridge's interface on 127.0.0.1.

**Tech Stack:** Python 3 standard library only (as the other workers), Hatari 2.6.1, pytest, the mod's TypeScript hooks with `claude plugin test`.

**Spec:** `docs/superpowers/specs/2026-11-29-emulated-sidecartridge-design.md`. Protocol reference (binding for every command, address and layout): `docs/reference/md-devops-protocol.md`, cited below as P§n.

## Global Constraints

- Clean room: never open `/data/atari-st/tools/md-devops` or any firmware source. Work from the protocol reference. If it does not answer a question, stop with NEEDS_CONTEXT naming the question; do not guess and do not go to the source.
- The ROM image is never added to the repository. Tests that need it read `$ATARI_HOME/cart/devops.rom` and skip with a clear reason when it is absent.
- Every listener binds 127.0.0.1. No `shell=True`. JSON only. No stubs, no silent `except`.
- Never contact the real cartridge (its `SIDECART_HOST`, such as 192.0.2.10), the USB drive (`/dev/sdc`), sudo or ssh.
- An emulator runs in the owner's session: every Hatari run of a test uses its own `ATARI_HOME` and `ATARI_EMU_FRAMES`, as `atari/test_emu_hatari.py` does. Never stop the owner's.
- The workers in `scripts/` are live for the owner's session: existing verbs keep working at every commit.
- No fast-forward while a cartridge is in (the firmware's timeouts are loop counts).
- TOS 1.00 is `/data/retro/roms/tos100-own-1040st-20261025.img`; TOS 1.04 is `/data/retro/roms/tos104us.img`.
- Gates: `cd scripts && python3 -m pytest -q`; `claude plugin test .`; `bash /data/retro/build/emu/integ/tsc.sh`; `claude plugin validate` on a copy without `.mcp.json`. The lead commits; implementers run no git command that writes.
- Where the protocol reference records a probable firmware defect on the RP side (its Gaps item 3), the model behaves as the firmware does, and names each such case in one table `QUIRKS` in `cartemu.py` with its P§ number.
- Every report and document ends with a `Gaps / not covered` section.

## Review Focus

1. A path from the ST or from an HTTP client that tries to leave the card folder (`..`, a second drive letter, an absolute host path, a symlink inside the folder): refused with the error the protocol gives, nothing outside the folder read or written.
2. Host files whose names are not 8.3 or differ only in case: listed and opened the way P§4 says, never two entries with one name.
3. A command from the interrupt hook arriving between a foreground command's send dump and its wait dump: each is answered with its own token.
4. The ST resets or Hatari ends in the middle of a command or with files open: the next hello starts a clean session, handles are closed, the runner state says so.
5. An HTTP request arriving while an ST command is being answered, and two HTTP clients at once: no torn state, no deadlock, the ST's answer is not delayed past one frame by an HTTP file transfer.

---

### Task 1: ROM file, cartridge image, link layer

**Files:**
- Create: `scripts/cartemu.py`, `scripts/cartlink.py`, `scripts/test_cartemu.py`, `scripts/test_cartlink.py`

**Interfaces:**
- Produces, `cartemu.py`:
  - `class CartError(Exception)`
  - `@dataclass(frozen=True) class Site: copy: str; send: int; wsend: int; wait: tuple[int, ...]` (one per code copy, P§8)
  - `@dataclass(frozen=True) class RomInfo: version: str; sha256: str; sites: tuple[Site, ...]`
  - `KNOWN_ROMS: dict[str, RomInfo]` keyed by sha256, holding the build in P§8
  - `load_rom(path: str) -> tuple[bytes, RomInfo]`; unknown hash raises `CartError` naming the hash
  - `rom_from(source: str) -> bytes`: a raw image as it is, or a C header's 16-bit word table as big-endian bytes
  - `@dataclass class Command: site: str; write: bool; cmd: int; size: int; regs: dict[str, int]; buffer: bytes | None; token: int`
  - `Write = tuple[int, bytes]` (address, bytes)
  - `class Cartridge: __init__(self, rom: bytes, info: RomInfo, card: str, *, mem_kb: int = 1024, clock=time.monotonic)`; `image(self) -> bytes` (131,072 bytes: the ROM, then every cell P§1 says the RP presets); `command(self, c: Command) -> list[Write]` (this task: the acknowledgement only, P§2, for any command); `poll(self, now: float) -> list[Write]` (this task: empty)
  - CLI: `cartemu.py rom --from FILE [--out FILE]` writes `$ATARI_HOME/cart/devops.rom` and prints `{"ev":"cart_rom","ok":true,"sha256","version","file"}`
- Produces, `cartlink.py`:
  - `debugger_script(info: RomInfo, run: str) -> str`: one trace breakpoint per send entry, write-send entry and wait loop, each running a file under `run` that prints the registers (write-send entries also save the buffer the command carries to `run/cart-buf-<copy>.bin`, one file per code copy)
  - `class Link: __init__(self, info: RomInfo, run: str)`; `feed(self, line: str) -> Command | None` (Hatari output lines in, a complete command out when its wait-loop dump has arrived); `answer(self, writes: list[Write]) -> str` (writes `run/cart-ans-<n>.ini` plus any data files, result first and the acknowledgement last, and returns the fifo line `hatari-debug parse <file>`)

- [ ] **Step 1:** Tests in `test_cartemu.py`: `test_load_rom_refuses_unknown_hash`, `test_rom_from_word_table_is_big_endian` (`0x1234, 0xABCD` gives `12 34 AB CD`), `test_image_is_128k_and_starts_with_rom`, `test_image_presets_match_protocol` (each preset cell of P§1 by address and value), `test_command_acknowledges_with_token_last` (the last write is the token cell holding `c.token`).
- [ ] **Step 2:** Tests in `test_cartlink.py`, fed with register dumps in Hatari 2.6.1's format (sample: `/data/retro/build/sidecart-emu/spike/dyn/out.txt`): `test_feed_pairs_send_and_wait_dump`, `test_feed_reads_buffer_for_write_command`, `test_feed_keeps_interleaved_copies_apart` (Review Focus 3), `test_answer_orders_ack_last`, `test_debugger_script_has_a_breakpoint_per_site`.
- [ ] **Step 3:** Run both files; expect failures for the missing modules.
- [ ] **Step 4:** Implement `cartemu.py` and `cartlink.py`.
- [ ] **Step 5:** Run `cd scripts && python3 -m pytest -q test_cartemu.py test_cartlink.py`, then the whole suite; all pass.

### Task 2: Transport in `emu.py`, setup screen

**Files:**
- Modify: `scripts/emu.py` (`hatari_argv`, option parsing of `serve`, `take_output`, the status and running events, the header comment)
- Modify: `scripts/cartemu.py` (setup screen, keys, countdown)
- Create: `atari/test_cart_hatari.py`
- Test: `scripts/test_cartemu.py`, `scripts/test_emu.py` (existing argument tests)

**Interfaces:**
- Consumes: Task 1.
- Produces: `emu.py serve --cart devops [--cart-latency MS] [--cart-mute N]`. With `--cart`: the boot is from A: (`--boot hd` is refused with a reason), memory is 1 MB (`--mem 2` or `4` is refused with a reason: the breakpoint sites of the RAM copies are known for 1 MB only, P§8.2), Hatari gets `--cartridge <run>/cart.img --parse <run>/cart-bp.ini`, every line of Hatari's output goes through `Link.feed`, and each command's answer is sent ahead of any queued screenshot request, after `--cart-latency` ms; the Nth command (`--cart-mute N`, counted from 1) gets no answer. The `running` and `status` events gain `"cart": {"app":"devops","version","mode": "setup"|"gemdrive"|"runner","card": <folder>,"latency_ms","muted": [n...],"commands": <count>,"not_emulated": [...]}`.
- Produces, `Cartridge`: the setup screen per P§3 (text, countdown, and for each key what P§3 says the RP writes; X leaves the screen up with the line "Booster is not emulated"); `mode` property.

- [ ] **Step 1:** Unit tests: `test_setup_screen_written_at_boot`, `test_key_g_selects_gemdrive`, `test_key_u_starts_runner`, `test_key_v_toggles_hook_vector`, `test_key_x_says_not_emulated`, `test_countdown_starts_runner_after_20_s` (injected clock), `test_serve_refuses_cart_with_hd_boot`, `test_serve_refuses_cart_with_more_than_1_mb`.
- [ ] **Step 2:** Hatari test `atari/test_cart_hatari.py::test_setup_then_g_reaches_desktop` for TOS 1.00 and 1.04: start `serve --cart devops --boot floppy`, wait for `cart.mode == "setup"`, take a screenshot and assert it is not blank and differs from the plain TOS boot screen, send the G key, wait for `cart.mode == "gemdrive"` and for the desktop's menu bar row in a screenshot.
- [ ] **Step 3:** See them fail; implement; run the unit suite and the Hatari test; all pass.
- [ ] **Step 4:** Run the existing `atari/test_emu_hatari.py`; it still passes (no cartridge: nothing changes).

### Task 3: GEMDRIVE on a host folder

**Files:**
- Modify: `scripts/cartemu.py`
- Create: `scripts/cartfs.py` (names, paths, DTA records, handles), `scripts/test_cartfs.py`
- Modify: `atari/test_cart_hatari.py`

**Interfaces:**
- Consumes: Tasks 1 and 2.
- Produces: every command of P§4 in `Cartridge.command`, with P§4's result layouts and GEMDOS error numbers. `cartfs.py`: `resolve(card: str, st_path: str, cwd: str) -> str` (raises `CartError` for anything outside the card folder), `dta_record(entry) -> bytes` (P§4 layout), `class Handles` (first handle number from P§4).

- [ ] **Step 1:** One unit test per P§4 command on a temp folder, named `test_<command>`, each asserting the exact bytes written and the error number for the missing-file case; plus `test_resolve_refuses_escape` (`..\..\X`, `C:\X`, a symlink out), `test_names_not_8_3_follow_protocol`, `test_read_chunks_reassemble_100k_file`, `test_reset_closes_handles` (Review Focus 1, 2, 4).
- [ ] **Step 2:** Hatari test `test_rccheck_from_a_passes` (TOS 1.00 and 1.04): an A: image holding `RCCHECK.TOS` (from `/data/retro/build/remote/tools`), `CHECK.IN` in `<card>/REMOTE/`, start RCCHECK from A: with the keyboard or the existing auto-start helper of the test suite, then assert `CHECK.OUT` in the card folder parses with `seen=1` and `big=ok` (`remote.py`'s `parse_check_out`).
- [ ] **Step 3:** Hatari test `test_d_lists_card_folder`: a test program on A: (built with `atari/build.sh`, source in `atari/`) writes the names Fsfirst/Fsnext return for `D:\*.*` to `D:\LIST.TXT`; the test compares with the folder.
- [ ] **Step 4:** See them fail; implement; all pass, whole pytest suite included.

### Task 4: Runner, advanced hook, debug window

**Files:**
- Modify: `scripts/cartemu.py`, `scripts/test_cartemu.py`, `atari/test_cart_hatari.py`

**Interfaces:**
- Consumes: Tasks 1 to 3.
- Produces, `Cartridge`: `runner_state(self) -> dict` (the fields of P§5); `runner_post(self, request: str, **args) -> dict` for each request of P§5 (returns the body and status the real interface gives, including 409 `wrong_hook`); the frames of P§5 update the state; the relaunch ticker. The debug window (P§6) is not emulated: the ST emits a byte by reading an address, which stock Hatari cannot watch; `"debug window"` is in the cartridge's `not_emulated` list and the debug endpoints of P§7 answer with zero counters and an empty stream.

- [ ] **Step 1:** Unit tests per P§5 request and frame: `test_load_then_exec_reports_exit_code`, `test_run_posts_the_run_request`, `test_meminfo_roundtrip`, `test_hello_resets_session`, `test_adv_load_needs_vbl_hook`, `test_busy_while_command_outstanding`, `test_debug_window_listed_as_not_emulated`.
- [ ] **Step 2:** Hatari test `test_runner_load_exec` (TOS 1.00 and 1.04): U at the setup screen, post load and exec of `/TOOLS/NOP0.TOS` (from `/data/retro/build/nop`) placed in the card folder, assert the exit code and the idle state after.
- [ ] **Step 3:** Hatari test `test_runner_run_on_tos100_reports_minus_32`: `run` of the same program under TOS 1.00 ends with `last_exit_code == -32`, under TOS 1.04 with the program's own exit code (the real ST measured -32 on 2026-11-23; this is the fidelity check).
- [ ] **Step 4:** See them fail; implement; all pass.

### Task 5: HTTP interface

**Files:**
- Create: `scripts/cartapi.py`, `scripts/test_cartapi.py`
- Modify: `scripts/emu.py` (start and stop the server with a cartridge; `"cart": {..., "api": "127.0.0.1:<port>"}`)

**Interfaces:**
- Consumes: Tasks 1 to 4.
- Produces: `serve(cart: Cartridge, lock: threading.Lock, port: int = 0) -> tuple[ThreadingHTTPServer, int]` bound to 127.0.0.1; every endpoint of P§7 that `scripts/sidecart.py` and `scripts/card.py` call (list them from those two files), with P§7's status codes and JSON shapes. `status` answers with `"version"` from the ROM and an added `"emulated": true`.

- [ ] **Step 1:** Tests over a real loopback socket with a `Cartridge` on a temp folder and no Hatari: one per endpoint (`test_status_shape`, `test_ls`, `test_put_get_roundtrip`, `test_mkdir_mv_rm`, `test_runner_endpoints`, `test_unknown_path_404`, `test_path_escape_refused`), `test_two_clients_at_once`, `test_binds_loopback_only`.
- [ ] **Step 2:** Compatibility tests that run the real workers as subprocesses with `SIDECART_HOST=127.0.0.1:<port>`: `sidecart.py status`, `card.py ls /`, `card.py put` then `get` (same bytes), `card.py rm --yes`.
- [ ] **Step 3:** Hatari test `test_workers_drive_emulated_runner`: with the emulator in runner mode, `sidecart.py exec`-style load and exec of NOP0 through the workers; assert the worker's own exit code and output.
- [ ] **Step 4:** See them fail; implement; all pass.

### Task 6: The mod

**Files:**
- Modify: `hooks/actions.ts`, `hooks/emu.ts`, `hooks/state.ts`, `hooks/pane.tsx`, `hooks/register.tsx`, `hooks/describe.ts`, `hooks/work.ts`, `types/index.d.ts`, `README.md`
- Test: `hooks/emu.test.tsx`, `hooks/pane.test.tsx`

**Interfaces:**
- Consumes: the `cart` field of serve's events (Tasks 2 and 5).
- Produces: `emu_start` input `cart: "devops"`, `latency: number`, and the verb form `--cart devops [--cart-latency MS] [--cart-mute N]`; emulator state `cart?: { app, version, mode, card, api, latencyMs, muted, notEmulated }`; a new action `target` (`/atari target emu|st`, tool `action: "target"`, field `to`) and an atom `target: 'st' | 'emu'`; `workerEnv()` gives the `cart`, `card`, `st` and `rc` groups' workers `SIDECART_HOST=<cart.api>` while the target is `emu`.

- [ ] **Step 1:** Tests: `emu start --cart devops` passes `--cart devops` and omits the hd boot; the Emulator view shows the cartridge line (app, mode, card folder, what is not emulated); `target emu` without an emulated cartridge is refused; with one, a `card ls` worker is spawned with the emulated address; the pane's first line names the target while it is `emu`; emulator stop and session start set it back to `st`; the confirm gates are unchanged under `emu` (a `card rm` without confirm is still refused).
- [ ] **Step 2:** See them fail; implement; `claude plugin test .`, the tsc script and validate pass.
- [ ] **Step 3:** README: the new start options, `/atari target`, the list of what is not emulated, how to make `devops.rom`.

### Task 7: Reproduce the TOS 1.00 launch failure and report

**Files:**
- Create: `atari/test_cart_hatari.py::test_launch_from_d_on_tos100` (kept as a regression of the firmware's behaviour), `docs/reports/2026-11-29-devops-tos100-launch.md`

- [ ] **Step 1:** Hatari run under TOS 1.00, G at the setup screen, a small program in the card folder: start it from D: twice (the desktop through the keyboard, or a launcher program on A: that calls Pexec(0) with a `D:` path after `Dsetdrv(D)`); record for each launch the Pexec return value, free memory before and after, and whether the ST bombs. The same under TOS 1.04 as the control.
- [ ] **Step 2:** The same boot with `--cart-mute` on the first GEMDRIVE command after the desktop is up: record what the ST does when the answer never comes.
- [ ] **Step 3:** Write the report: what was run, the numbers, screenshots by path, which of the firmware review's predictions held (`/data/retro/build/devops-debug/firmware-review-20261129.md` section 4.6), what this says and does not say about the real ST, ending with `Gaps / not covered`.
