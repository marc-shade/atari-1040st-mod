# SidecarTridge md-devops v1.1.0: ST to RP2040 protocol

A clean-room functional specification of how the Atari ST side (the 68000 code in the cartridge image) and the RP2040 side of the md-devops v1.1.0 firmware talk to each other. It is written so that a host program can play the RP2040 for an unmodified copy of the ST code running inside Hatari, without anyone opening the firmware source.

Everything here is in my own words. Tables, layouts, constants and addresses are facts taken from the source and from `rom.bin`.

## 0. Conventions

### 0.1 Tags

Every statement carries one tag:

- **[READ X:n]** means I read it in file X at line n (or the range n-m).
- **[READ ROM]** means I checked it by disassembling `rom.bin`.
- **[INFERRED]** means I reasoned it out from code I read; it was not run or observed.

A row in a table takes the tag in its Src column. Nothing in this document was run on hardware or in Hatari.

File abbreviations. Paths are relative to `/data/atari-st/tools/md-devops/` unless they are absolute.

| Abbrev | File |
|---|---|
| M | target/atarist/src/main.s |
| G | target/atarist/src/gemdrive.s |
| RN | target/atarist/src/runner.s |
| SF | target/atarist/src/inc/sidecart_functions.s |
| SM | target/atarist/src/inc/sidecart_macros.s |
| CH | rp/src/chandler.c |
| CHH | rp/src/include/chandler.h |
| TP | rp/src/include/tprotocol.h |
| MF | rp/src/include/memfunc.h |
| GC | rp/src/gemdrive.c |
| GH | rp/src/include/gemdrive.h |
| RC | rp/src/runner.c |
| RH | rp/src/include/runner.h |
| EM | rp/src/emul.c |
| TM | rp/src/term.c |
| DS / DH | rp/src/display.c / rp/src/include/display.h |
| DC | rp/src/include/debugcap.h |
| HS | rp/src/http_server.c |
| API | docs/api.md |
| ROM | /data/retro/build/peek/rom.bin, disassembled with `m68k-linux-gnu-objdump -b binary -m m68k:68000 --adjust-vma=0xFA0000` |

### 0.2 Addresses and byte order

All addresses are as the ST sees them.

ROM4 ($FA0000-$FAFFFF) is a 64 KB window onto RP RAM. When the ST reads a word at $FA0000+X, it gets the RP's little-endian uint16 stored at RP offset X [READ CHH:24-52; INFERRED from the PIO/DMA design noted in the summary of romemul]. As a result:

| How the RP writes | What the ST sees |
|---|---|
| a uint16 at offset X | that value as the word at $FA0000+X (natural) |
| a byte at offset k | that byte at $FA0000+(k XOR 1) |
| a native uint32 store | the two words swapped |
| through the long-swapping helpers (`SET_SHARED_VAR`, "write and swap longword") | the natural big-endian long |

[READ MF:110-116; INFERRED from the uint16 rule]

**Emulator rule [INFERRED].** In Hatari the image is plain big-endian memory. The host writes every value as the ST should see it. Wherever the firmware writes something that ends up byte-swapped from the ST's point of view, this document says so, because such cases are bugs the ST code has to live with.

## 1. Memory map

### 1.1 Overall layout

| Range | Size | Content | Writer | Src |
|---|---|---|---|---|
| $FA0000-$FA27FF | 10 KB max | Cartridge image (header, main code, GEMDRIVE blob, Runner blob). `rom.bin` is 10144 bytes ($27A0). | RP, once at boot | READ CHH:54; READ ROM |
| $FA0000 | 4 | Cartridge magic $ABCDEF42 | image | READ M:250 |
| $FA0008 | 4 | CA_INIT: bit 27 set ($08000000) plus the address of pre_auto | image | READ M:254 |
| $FA0000-$FA07FF | 2 KB | main.s (header, pre_auto, print loop, send functions, handshake, install) | image | READ devops.ld via summary; READ ROM |
| $FA0800-$FA1BFF | $1400 | GEMDRIVE blob. Entry table: +0 is a branch to install_entry ($FA0808), +4 is a branch to diagnostic_entry ($FA0878). | image | READ ROM ($FA0800, $FA0804); READ G:265-266 |
| $FA1C00-$FA27FF | $C00 | Runner blob. Its entry relocates itself (section 8). | image | READ ROM ($FA1C00-$FA1C2C) |
| $FA2800 | 4 | Command sentinel | RP | READ CHH:56 |
| $FA2804 | 4 | Token (the acknowledgement) | RP | READ CHH:57 |
| $FA2808 | 4 | Token seed (the ST reads its next token from here) | RP | READ CHH:58 |
| $FA280C | 4 | Reserved; zeroed at boot | RP | READ CHH:61; READ CH:106-108 |
| $FA2810-$FA28FF | 240 | 60 shared-variable slots of 4 bytes (slot i at $FA2810+4i) | RP | READ CHH:62-63 |
| $FA2900-$FA2AFF | 512 | High-res translation table (256 words) | RP | READ CHH:64-71 |
| $FA2B00-$FAE0BF | about 46 KB | APP_FREE: GEMDRIVE results, Runner area, adv-load buffer | RP | READ CHH:72-74 |
| $FAE0C0-$FAFFFF | 8000 | Framebuffer, 320x200 mono | RP | READ CHH:75-76 |
| $FB0000-$FBFFFF | 64 KB | ROM3 command channel. The ST only ever reads here; each read's address is captured by the RP. | ST | READ SF:120-216; READ CH:202-232 |
| $FBFF00-$FBFFFF | 256 | Debug-byte window, a subset of ROM3 | ST | READ DC:8-23 |

Note: main.s's equate comment gives the framebuffer as "$FAE040". The arithmetic in the same line ($FA0000 + $10000 - 8000) gives $FAE0C0, which matches chandler.h [READ M:46; READ CHH:75-76].

### 1.2 Shared-variable slots

Slot i is at $FA2810 + 4i. The RP writes every slot through the long-swapping helper, so the ST reads a natural long [READ GC:397-407; READ MF:113-116].

| Slot | Address | Meaning | Writer, when | ST reads | Src |
|---|---|---|---|---|---|
| 0 | $FA2810 | HARDWARE_TYPE | never written in practice: the ST routine that would send it is dead code | none | READ CHH:80; READ SF (detect_hw/get_tos_version never called) |
| 1 | $FA2814 | SVERSION (TOS version) | same: dead code | none | READ CHH:81; READ SF:60-90 |
| 2 | $FA2818 | BUFFER_TYPE | not seen written | none | READ CHH:82 |
| 10 | $FA2838 | GEMDRIVE relocation address | RP, on GEMDRIVE HELLO | long, in gemdrive_install and in the Runner relocation | READ GC:1530; READ ROM $FA0650, $FA1C00 |
| 11 | $FA283C | memtop to install | RP, on HELLO | long, in gemdrive_install, which writes it to $436 | READ GC:1532; READ ROM $FA0656, $FA068A |
| 12 | $FA2840 | Emulated drive number (0=A, 2=C, ...) | RP, on HELLO | long | READ GC:1547-1551, 397-407; READ G:222-235 |
| 13 | $FA2844 | Drive letter in the low byte, e.g. $00000043 | RP, on HELLO | byte at $FA2847 | READ GC:401-402; READ G:239-250 |
| 14 | $FA2848 | Reentry lock: 0 = free, 1 = locked | RP: 0 on HELLO; 1/0 on REENTRY_LOCK/UNLOCK | long, tested at trap entry | READ GC:403-404, 449-; READ G:385 |
| 15 | $FA284C | First file handle number (64) | RP, on HELLO | word at $FA284E | READ GC:405-406; READ G:255-258 |
| 16 | $FA2850 | Advanced hook vector address: $70 (VBL, the default) or $400 (etv_timer) | RP, on HELLO | long, at Runner start; 0 falls back to a build-time default | READ GC:1540-1545; READ RN:291-297 |
| 17 | $FA2854 | adv jump target | RP, before sentinel $0604 | long, in the VBL ISR | READ HS:2296-2300; READ RN adv_jump_isr |
| 18 | $FA2858 | adv load chunk target | RP, before sentinel $0605 | long, in the ISR | READ HS:2398 |
| 19 | $FA285C | adv load chunk length | RP, before sentinel $0605 | long, in the ISR | READ HS:2400 |

### 1.3 Sentinel and token cells

| Cell | Values | Src |
|---|---|---|
| $FA2800 sentinel (long) | 0 NOP, 1 RESET, 2 BOOT_GEM (continue boot), 3 TERMINAL, 4 START (GEMDRIVE), 5 START_RUNNER. Runner foreground commands are $0502-$0508; advanced commands are $0601, $0603, $0604, $0605. | READ M:92-97; READ DH:74-80; READ RH:56-80 |
| $FA2804 token | The RP sets it to the token the ST sent | READ CH:286-294 |
| $FA2808 seed | The ST's next token. The RP sets it to a value different from the current token. | READ CH:97-104, 291-294; READ SF:98-99, 226-231 |

### 1.4 GEMDRIVE result area

Each address below is APP_FREE ($FA2B00) plus the offset in GH.

| Address | Size | Field | RP writes as | ST reads as | Src |
|---|---|---|---|---|---|
| $FA2B00 | 128 | Default path string (Dgetpath result) | raw bytes, so the ST sees them pair-swapped (see 4.5) | bytes | READ GH:75; READ GC:978-985 |
| $FA2B80 | 4 | Dfree status | long | long | READ GH:77; READ GC Dfree |
| $FA2B84 | 16 | Dfree DISKINFO: free clusters, total clusters, bytes per sector, sectors per cluster | 4 longs | 4 longs | READ GH:78; READ G:522-560 |
| $FA2B90 | 4 | Dsetpath status | long | **word at +0** | READ GC:547,559; READ G:769 |
| $FA2B94 | 4 | Fopen handle or error | long | long | READ GH:82; READ G:788 |
| $FA2B98 | 4 | Fclose status | long | **word at +0** | READ GC:1069-1075; READ G:802 |
| $FA2B9C | 4 | Fseek new position or error | long | long | READ G:817 |
| $FA2BA0 | 4 | Read byte count or error | long | long | READ GC:1125-1145 |
| $FA2BA4 | 4096 | Read buffer | file bytes in natural order (an odd tail byte excepted, see 4.6) | bytes | READ GC:1133-1145 |
| $FA3BA4 | 4 | DTA "found" code | word at +0 | word | READ GC:388-391 |
| $FA3BA8 | 44 | DTA transfer image | see 4.4 | 44 bytes copied | READ GC:362-387 |
| $FA3BD8 | 4 | Dcreate status | word at +0 | word | READ GC:670; READ G:594 |
| $FA3BDC | 4 | Ddelete status | word | word | READ GC:696; READ G:603 |
| $FA3BE0 | 4 | Fcreate handle or error | word | word | READ GC:711-742; READ G:613 |
| $FA3BE4 | 4 | Fdelete status | long | **word at +0** | READ GC:768; READ G:622 |
| $FA3BE8 | 4 | Fattrib result | long | long | READ G:634 |
| $FA3BEC | 4 | Frename status | long | long | READ G:691 |
| $FA3BF0 | 4 | Write byte count | long | long | READ G:742 |
| $FA3BF4 | 1024 | Write buffer (declared; the ST never reads it) | none | none | READ GH:102 |
| $FA3FF4 | 4 | Pexec mode | word at +0 | word at +0 | READ GC:620; READ G:930 |
| $FA3FF8 | 4 | Pexec args-frame address | long | long | READ GC:621 |
| $FA3FFC | 4 | Pexec fname pointer | long | long | READ GC:623 |
| $FA4000 | 4 | Pexec cmdline pointer | long | long | READ GC:624 |
| $FA4004 | 4 | Pexec envstr pointer | long | long | READ GC:626 |
| $FA400C | 32 | Saved PRG header (28 bytes used) | as the ST sent it | words and longs | READ GC:633-642 |
| $FA402C | 4 | DTA_EXIST result | long | not read by this ST build | READ GC:591-595 |
| $FA4030 | 4 | DTA_RELEASE (declared) | none | none | READ GH:131 |
| $FA4034 | 256 | Saved basepage | as the ST sent it | longs at +0, +8, +24, +28 | READ GC:644-652; READ G:972-1043 |
| $FA4120 | 4 | Fdatime date slot | word at +0 | **bytes +2,+3** | READ GC:871-874; READ G:654-661 |
| $FA4124 | 4 | Fdatime time slot | word at +0 | **bytes +2,+3** | same |
| $FA4128 | 4 | Fdatime status | long | long | same |

The Fdatime slots ($FA4120-$FA412B) lie inside the 256-byte saved-basepage block ($FA4034-$FA4133) [INFERRED from GH:132-135].

### 1.5 Runner area

The base is $FA4300 (APP_FREE+$1800) [READ RH:19-39].

| Address | Size | Field | RP writes | Src |
|---|---|---|---|---|
| $FA4300 | 128 | Path, NUL-terminated, backslash form | bytes as the ST should see them (the firmware pre-swaps) | READ HS:1533-1542 |
| $FA4380 | 128 | Command line, TOS form: length byte, then up to 127 bytes | same pre-swap | READ HS:1547-1559 |
| $FA4400 | 4 | LAST_STATUS (declared) | none seen | READ RH:25 |
| $FA4404 | 4 | DONE_FLAG (declared) | none seen | READ RH:26 |
| $FA4408 | 128 | CWD (declared) | none seen | READ RH:27 |
| $FA4488 | 4 | HELLO magic 'RNV1' (declared) | none seen | READ RH:29,45 |
| $FA448C | 4 | Protocol version $00010001 (declared) | none seen | READ RH:30,48 |
| $FA4490 | 4 | Target resolution: word at +0 (0 low, 1 medium), word at +2 = 0 | natural | READ HS:2131-2140 |
| $FA4494 | 4 | Basepage for EXEC | natural long | READ HS:2115-2126, 1905-1906 |
| $FA6B00 | 8192 | Adv-load chunk buffer (APP_FREE+$4000) | file bytes in natural order | READ HS:2342-2348, 2369; READ RN:150 |

### 1.6 Framebuffer and translation table

- **Framebuffer** [READ CHH:75-76; READ M:300-372].
  - $FAE0C0, 8000 bytes, 1 bit per pixel, 320x200.
  - 40 bytes per row. The most significant bit is the leftmost pixel. 1 means ink.
  - The RP writes it raw, so the ST sees each byte pair swapped. The ST undoes this with a byte rotate of each word before drawing (DISPLAY_BYPASS_FRAMEBUFFER=1).
  - **Emulator:** write the framebuffer with each byte pair swapped, so that the ST's rotate restores natural order [INFERRED].
- **Translation table** at $FA2900, 256 words [READ DS:173-191 via summary; READ M:345-357].
  - The entry for byte b holds b's bits each doubled: bit k of b goes to bits 2k and 2k+1.
  - It is used only in high resolution.
  - The RP writes the entries so the ST reads them as natural words.

## 2. Wire format of an ST command

### 2.1 Encoding one word

The ST sends a 16-bit word w by executing a byte read at $FB8000 + sign-extended w. Register a0 holds $FB8000 and the instruction is a byte test with a0 and the data register as index [READ SF:131-136; READ ROM $FA03D0-$FA03E0].

The RP captures the low 16 address bits and XORs them with $8000 to get w back [READ CH:228; READ CHH:22].

In Hatari these reads do nothing. The host reconstructs the frame from registers instead (2.5).

### 2.2 Frame layout (send_sync)

Inputs at entry [READ SF:88-97]:

| Register | Meaning |
|---|---|
| d0.w | command id |
| d1.w | payload byte count, excluding the token: 0, 2, 4, ... 16 |
| d3-d6 | payload longs |

The words go out in this order [READ SF:120-216; READ ROM $FA03C2-$FA047E]:

1. $ABCD
2. the command id
3. the size word, equal to d1+4
4. token low word, then token high word
5. d3 low, d3 high, d4 low, d4 high, d5 low, d5 high, d6 low, d6 high, stopping as soon as size bytes have been sent
6. the checksum: the 16-bit sum of the command, size and every payload word, with the $ABCD header excluded

The RP rebuilds each long as (high word << 16) | low word, which gives the register's natural value [READ TP:73-74].

The RP's limits [READ TP:186-266 via summary]:

- payload sizes up to 2112 bytes;
- the parser resets after 50 ms of silence;
- only one pending frame: a second frame arriving while one is unanswered is dropped [READ CH:155-171];
- a frame with command 0, size 0 and checksum 0 is discarded [READ CH:263-268].

Callbacks get the payload pointer positioned after the token [READ CH:271-276].

### 2.3 Write variant (send_sync_write)

Inputs at entry [READ SF:246-260; READ ROM $FA04A0-$FA05A4]:

| Register | Meaning |
|---|---|
| d0.w | command |
| d3, d4, d5 | longs |
| d6 | byte count, masked to 16 bits |
| a4 | buffer address |

The frame:

- The size word is ((16 + count + 1) with bit 0 cleared), so the token and d3-d5 are always present.
- Payload: token, d3, d4, d5 (low word first each time), then the buffer as big-endian words.
- An odd count sends its last byte as a word with the byte in the high half and zero in the low half.
- An odd a4 is handled by assembling words from bytes.
- The checksum covers everything after $ABCD, as before.

On the RP side, a buffer handler skips three longs (d3-d5) and reads the buffer words. A string comes out in natural order after the RP byte-swaps it into a C buffer [READ GC:992-1003].

### 2.4 Token and acknowledgement

**The ST side** [READ SF:98-99, 150-160, 221-242; READ ROM]:

1. The first instruction of each send function loads the long at $FA2808 into d2. That value is the token S.
2. S is sent as the first payload long.
3. The wait code then swaps d2 back so d2 = S, loads the timeout into d7 (d6 for the write variant) and clears d0.
4. The loop repeats until both of these hold: (long at $FA2804) == S and (long at $FA2808) != S.
5. On success d0 = 0. On timeout d0 = -1.

Because both conditions must hold, the order in which the two cells are written does not matter [INFERRED from SF:226-231].

**The RP side** [READ CH:260-294]:

- After all callbacks have run, the RP does one 64-bit store.
- The ST then sees $FA2804 = S and $FA2808 = a word-swapped running command counter.
- So the counter value that appears at $FA2808 is the next command's token.

**At boot** [READ CH:93-108]:

- The RP seeds $FA2804 and $FA2808 with two different values derived from its microsecond clock; the second is the first XOR $DEADBEEF.
- It zeroes $FA280C.

**Emulator rule** [INFERRED]:

- Before the first send, put any S0 at $FA2808 and anything different at $FA2804.
- To acknowledge a command whose token is S:
  1. write every result the command needs;
  2. write any sentinel change;
  3. write $FA2808 = a fresh value N that is not S;
  4. write $FA2804 = S.
- Never change $FA2808 between a send function's entry and its wait loop: the ST reads its token from there at entry.

### 2.5 Timeouts and retries

| Code copy | Loop count | Retries (dbf) | Attempts | Src |
|---|---|---|---|---|
| main.s (cartridge and $F7000 copy) | $0000FFFF = 65535 iterations | 3 | 4 | READ M:127-134; READ ROM $FA0484 |
| gemdrive.s | $0006FFFF = 458751 | 5 | 6 | READ G:40-48; READ ROM $FA1A5E |
| runner.s | $0006FFFF = 458751 | 5 | 6 | READ RN:92-96; READ ROM $FA24FC |

- Each iteration is two long compares and a decrement. On a stock 8 MHz ST, 458751 iterations is roughly 0.7 to 0.9 s [INFERRED; not timed].
- The `send_sync` and `send_write_sync` macros save and restore d1-d7 (d1-d6 and a4 for the write macro) around each attempt, then retry while d0 is non-zero [READ SM:8-38].
- A failed attempt re-sends the whole frame with a fresh token read from $FA2808 [INFERRED from SF:98].
- Fwrite has its own retry loop with 5 retries [READ G:728-740].
- **Emulator:** a slow host only costs retries. Each retry produces another send-entry breakpoint hit, so the host must treat a repeated (command, payload) with a new token as the same request, and must not apply a non-idempotent command twice (see the Fwrite sequence number, 4.6) [INFERRED].

### 2.6 What the host needs at each breakpoint

**At send entry**, the first instruction (2.4 step 1) has not yet run [INFERRED]. Capture:

- d0 (low word), d1 (low word), d3, d4, d5, d6, a4;
- for the write variant, the bytes [a4, a4 + (d6 & $FFFF)).

**At the wait breakpoint**:

- d2 holds S, if the breakpoint is placed at the "clear d0" instruction (section 8).
- The registers d3-d6 are no longer reliable there, because they have been swapped during the send.
- Do the command here and then acknowledge as in 2.4.

## 3. Boot and setup

### 3.1 ST side, from cartridge init

Each item was read in the source cited at its end.

1. TOS calls pre_auto through CA_INIT (bit 27) [READ M:262-288].
2. pre_auto calls gemdrive_handshake. That runs from the cartridge and uses the cartridge copy of send_sync ($FA03C2) [READ ROM $FA0636]. It sends **GEMDRIVE HELLO $0450** with d1=12 [READ M:448-504]:
   - **d3** = the XBIOS function 2 result (the code comment says Logbase; function 2 is Physbase) [READ M:451-457].
   - **d4** = phystop ($42E).
   - **d5** = total RAM in KB, decoded from the low nibble of $FFFF8001:

     | Nibble | KB |
     |---|---|
     | 0000 | 256 |
     | 0100 | 640 |
     | 0101 | 1024 |
     | 1000 | 2176 |
     | 1010 | 4096 |
     | anything else | 0 |
3. pre_auto copies start_rom_code..end_rom_code from $FA004A (1402 bytes declared) to Physbase - 4096 and jumps there [READ M:273-288; READ ROM $FA0026-$FA0048].
   - The copy moves 350 longs (1400 bytes), so the last word ($FA05C2, the final rts of the main copy's write-wait code) is not copied [READ ROM: move count 1402 shifted right by 2].
   - That routine is never called from the RAM copy [INFERRED: main sends only keystroke and terminal-start through send_sync].
4. The print loop runs at Physbase-4096 [READ M:290-372]:
   - it sets bit 3 of conterm ($484), so keyboard reads return shift state;
   - it reads Getrez;
   - each frame it waits for vsync, copies the framebuffer to the screen, then runs check_commands.
5. check_commands reads the sentinel long at $FA2800 [READ M:214-240]:

   | Value | Action |
   |---|---|
   | 3 | Check keys only |
   | 1 | Reset: count down $FFFFF, clear $420, $43A and $51A, jump through ($4) [READ M:375-383, 85] |
   | 2 | Return from CA_INIT, so TOS continues booting |
   | 4 | Call gemdrive_install, then jump to $FA0804 (the diagnostic entry, run from the cartridge copy). It returns to the CA_INIT caller and boot continues [READ M:395-397; READ ROM $FA0304]. |
   | 5 | Call gemdrive_install, then jump to $FA1C00, the Runner [READ M:405-407; READ ROM $FA0310] |
   | anything else, including 0 | Check keys |

6. Key check [READ M:192-212]:
   - Cconis, then Cnecin if a key is waiting.
   - ESC (27) sends **$0000 TERMINAL_START**, size 0.
   - Any other key sends **$0001 KEYSTROKE**, size 4, with d3 = the full Cnecin long: ASCII in bits 0-7, scan code in bits 16-23, shift state in bits 24-31.
   - These sends run from the RAM copy of send_sync at Physbase-4096+$378 [READ ROM $FA00C6 and others: PC-relative branches].
7. gemdrive_install, from the cartridge [READ M:524-603; READ ROM $FA0650-$FA0690]:
   1. Reads slot 10 (reloc) and slot 11 (memtop).
   2. Aborts with "Reloc/stack overlap." and halts if reloc <= SP < reloc+$4000.
   3. Copies $1400 bytes from $FA0800 to reloc.
   4. Writes memtop to $436.
   5. Calls reloc+0, which is install_entry.
8. install_entry, in RAM [READ G:271-313]:
   - Hooks the GEMDOS trap through Setexc, keeping the previous vector in an XBRA 'SDGD' cell.
   - Sends **SAVE_VECTORS $0401**, size 8: d3 = old vector, d4 = address of the cell.
   - If _nflops is 0, sets _drvbits=1 and _nflops=1.
   - Sets bit (slot 12) in _drvbits. If the drive is 2, it also sets _bootdev=2.
9. diagnostic_entry, run from the cartridge on [G] [READ G:318-333]:
   - Prints "ESC E Starting DevOps Microfirmware...".
   - Sends **VERIFY_MEMTOP $0452**, size 4, with d3 = ($436). This uses the GEMDRIVE cartridge copy of send ($FA199C).
   - Returns.

The ST never sends hardware type or TOS version to the RP. The routines that would do so exist in every copy but nothing calls them. Command id 1 (the old SET_SHARED_VAR) is handled by the RP as a keystroke [READ SF:60-90; READ M:141-142; READ TM:690-751].

### 3.2 How the setup screen is produced

Rendering:

- The RP draws everything. The ST only copies the framebuffer each vsync [READ M:300-372].
- The RP uses u8g2 into the 320x200 1-bit buffer [READ via summary: display.c, display_term.c].
- Text cells are 8x8 (font amstrad_cpc_extended_8f), 40 columns by 24 rows. The glyph baseline for row r is y = (r+1)*8.
- The bottom strip (y 192-199) is an information line in a smaller font [READ display_term via summary].

The menu, drawn by the RP [READ EM:1315-1513]:

| Row | Content |
|---|---|
| 0 | Title in reverse video |
| 2 | GEMDRIVE and SD status |
| next rows | Folder, drive, reloc ("auto (screen-16KB)" or hex), memtop ("auto (matches reloc)" or hex), phystop (from HELLO, with " (!)" on a mismatch), screen memory, adv hook vector, API URL and IP, USB CDC lines |
| 22 | "[G]EMDRIVE r[U]nner [X] Booster" |
| 23 | "Select an option: " |

The ST also handles a VT52 subset in the RP terminal: ESC A, B, C, D, E, H, J, K, Y (row and column with a $20 bias), p, q [READ TM:309-397].

How the ST draws the buffer [READ M:300-372]:

- **Low resolution:** each framebuffer word goes to all 4 planes of one 16-pixel group, so ink shows as colour 15.
- **High resolution (Getrez 2):** each byte becomes a word through the translation table, so each pixel is doubled horizontally, and each row is written twice.
- **Medium resolution:** it uses the low-resolution path, so each 16-pixel group shows twice side by side [INFERRED].

### 3.3 How keys reach the RP and what the RP does with them

- **Keystroke handling** [READ TM:690-751]:
  - The key is taken from the low byte of the payload long, shift from bits 24-31 and scan code from bits 16-23.
  - Arrow scan codes 72, 80, 75 and 77 become 16, 14, 2 and 6.
  - In single-key menus, shift uppercases and no shift lowercases.
- **Countdown:** any keystroke stops the boot countdown [READ EM:2274-2281].
- **TERMINAL_START** [READ TM:690-751]: the RP restarts the terminal display (translation table, sentinel 0, clear), then sets **sentinel 3**.
- **Menu keys** [READ EM:1560-1612 and handlers]:

  | Key | Effect |
  |---|---|
  | G | If launch is allowed: firmware mode on, **sentinel 4** |
  | U | If launch is allowed: runnerActive true, firmware mode on, **sentinel 5** |
  | X | Prints a message and ends the menu loop. The RP then writes **sentinel 1** (RESET) and restarts itself into Booster, or resets [READ EM:2327-2343]. |
  | o | Folder picker |
  | d | Drive letter C-Z |
  | r | reloc (hex or decimal; 0 means auto) |
  | t | memtop (same input rules) |
  | v | Toggle vbl / etv_timer |

  The settings behind o, d, r, t and v are saved to flash [READ EM:1615-1810].
- **Launch gate:** a launch is refused when there is no SD card, or when no GEMDRIVE HELLO has arrived since the RP booted [READ EM:1536-1558].
- **Countdown:** 20 s, decremented once per second while the menu is shown and not halted. At 0 the RP does the same as U [READ EM:543, 2292-2310].

### 3.4 Memory size, TOS version, relocation, memtop

The only memory information the RP receives is HELLO's d3, d4 and d5 [READ GC:1492-1512]. TOS version is never sent (3.1).

On HELLO the RP [READ GC:1514-1551]:

1. Stores phystop and screen base for the menu. It flags a mismatch when d5 is non-zero and phystop != d5*1024.
2. Stops here if GEMDRIVE is disabled in its settings.
3. Computes:
   - **reloc** = the user override if non-zero, otherwise screen base - $4000;
   - **memtop** = the memtop override if non-zero, otherwise reloc;
   - both rounded down to a multiple of 4.
4. Writes slot 10 = reloc, slot 11 = memtop and slot 16 = $70 (setting "vbl", the default) or $400 ("etv_timer").
5. Takes the drive letter from settings: default C, valid A-P, otherwise C [READ GC:113-].
6. Writes slots 12, 13, 14 (=0) and 15 (=64).
7. Calls the HELLO hook, which redraws the menu, lifts the launch block and, if Runner mode is active, schedules a relaunch (5.4) [READ EM:481-512].

A 1 MB ST with the screen at $F8000 gives reloc = memtop = $F4000 [INFERRED; matches the gen.py assumption].

## 4. GEMDRIVE commands

### 4.1 Trap entry and drive tests

**Trap entry** [READ G:381-421]:

- If slot 14 is non-zero, the trap goes straight to the previous handler.
- Otherwise the handler finds the argument frame:
  - from SSP if the call came from supervisor mode;
  - otherwise from USP minus 6;
  - plus 2 if _longframe is set.
- The function number is at frame+6. Above $57, or not in the table, the call is chained to the previous handler.

**Tests** each handler uses to decide whether the call is for the emulated drive [READ G:222-258]:

- **Current drive.** Sends **REENTRY_LOCK $0403** (size 0), calls Dgetdrv, sends **REENTRY_UNLOCK $0404** (size 0), then compares with slot 12.
  - The host must actually set slot 14 to 1 on LOCK and to 0 on UNLOCK. Otherwise the nested Dgetdrv recurses into this handler [INFERRED from G:385 and G:212-217].
- **Path letter.** If the byte at path+1 is ':', the byte at path+0 must equal the byte at $FA2847 (case-sensitive). Otherwise the current-drive test is used.
- **Handle.** The handle word must be at least the word at $FA284E (64).

The send copy used by all of the following is the GEMDRIVE RAM copy (section 8) [READ G:183-189].

### 4.2 Command table

- Ids are $0400 + n.
- "w" means the write variant with the given buffer length taken from a4.
- In the result column, "w@" means the ST reads a word and sign-extends it; "l@" means it reads a long.

| Id | Name | ST registers (payload) | Result the ST reads | Src |
|---|---|---|---|---|
| $0401 | SAVE_VECTORS | d3 old trap vector, d4 cell address (size 8) | none | READ G:291; READ GC:409-424 |
| $0403 | REENTRY_LOCK | none (size 0) | slot 14 = 1 | READ G:213; READ GC:449 |
| $0404 | REENTRY_UNLOCK | none | slot 14 = 0 | READ G:217 |
| $0400 | RESET_GEM | never sent by this ST build | none (the RP would close all files and DTAs and set the path to "\\") | READ GC handleResetGem |
| $041A | FSETDTA | d3 DTA address (size 4); sent only when the current drive is ours, then the call is chained | none (the RP registers the address) | READ G:900-907; READ GC:569-589 |
| $0436 | DFREE | d3 = 0-based drive (size 2) | l@$FA2B80; if 0, 16 bytes from $FA2B84 copied to the caller | READ G:522-560 |
| $0439 | DCREATE | w 256 bytes of path | w@$FA3BD8 | READ G:590-594 |
| $043A | DDELETE | w 256 path | w@$FA3BDC | READ G:599-603 |
| $043B | DSETPATH | w 256 path | w@$FA2B90 | READ G:762-769 |
| $043C | FCREATE | d3 = attributes; w 256 path | w@$FA3BE0 | READ G:608-613 |
| $043D | FOPEN | d3 = mode (word, upper half undefined); w 256 path | l@$FA2B94 | READ G:780-788 |
| $043E | FCLOSE | d3 = handle (size 2) | w@$FA2B98 | READ G:794-802 |
| $0441 | FDELETE | w 256 path | w@$FA3BE4 | READ G:618-622 |
| $0442 | FSEEK | d4 offset, d3 handle, d5 mode (size 12) | l@$FA2B9C | READ G:808-817 |
| $0443 | FATTRIB | d3 flag, d4 attributes; w 128 bytes of path | l@$FA3BE8 | READ G:628-634 |
| $0447 | DGETPATH | d3 drive (size 2) | bytes from $FA2B00 copied to the caller until NUL (max 128); d0 = 0 | READ G:564-585 |
| $044B | PEXEC | d3 = args-frame address; w 32 bytes from the frame | w at $FA3FF4 and others (4.7) | READ G:922-1069 |
| $044E | FSFIRST | d3 DTA, d4 attributes, d5 pattern address; w 192 bytes from the pattern | w@$FA3BA4, DTA at $FA3BA8 | READ G:1080-1112 |
| $044F | FSNEXT | d3 DTA (size 4) | same | READ G:1113-1144 |
| $0450 | HELLO | d3, d4, d5 (3.1) | slots 10-16 | READ GC:1486-1574 |
| $0452 | VERIFY_MEMTOP | d3 = ($436) | none (logged only) | READ GC:1479-1485 |
| $0456 | FRENAME | w 256 bytes: source path (128) then destination path (128) | l@$FA3BEC | READ G:668-691 |
| $0457 | FDATETIME | d3 flag, d4 handle, d5 = struct long, d6 = the following long (size 16) | 4.8 | READ G:640-662 |
| $0481 | READ_BUFF | d3 handle, d4 = bytes requested, d5 = bytes still wanted (size 12) | l@$FA2BA0, data at $FA2BA4 | READ G:845-873 |
| $0483 | SAVE_BASEPAGE | w 256 bytes | none (stored at $FA4034) | READ G:991 |
| $0484 | SAVE_EXEC_HEADER | w 28 bytes | none (stored at $FA400C) | READ G:956 |
| $0488 | WRITE_BUFF | d3 handle, d4 bytes left, d5 sequence; w chunk (<= 1024) | l@$FA3BF0 | READ G:702-753 |
| $048A | DTA_EXIST | not sent by this ST build | l@$FA402C | READ GC:591-595 |
| $048B | DTA_RELEASE | d3 DTA (size 4) | none (the RP frees the slot) | READ G:1177; READ GC:1383-1386 |

**GEMDOS error codes in use** [READ GC; G equates]:

| Code | Name |
|---|---|
| -1 | generic |
| -33 | file not found |
| -34 | path not found |
| -35 | no handles |
| -36 | access denied |
| -37 | bad handle |
| -39 | out of memory |
| -64 | range |
| -65 | internal |
| -92 | write I/O, ST-generated |
| -93 | read I/O, ST-generated |

### 4.3 Paths, handles and DTA slots

**Path translation** [READ GC:176-226]:

| Form | Becomes |
|---|---|
| "X:rest" | folder + "/" + rest |
| "\\rest" | folder + "/" + rest |
| relative "rest" | folder + "/" + current path (any drive prefix stripped) + "/" + rest |

- The folder is the settings value GEMDRIVE_FOLDER, default /devops.
- Backslashes then become slashes and repeated slashes collapse into one.
- The current path is RP state: "\\" after RESET_GEM, changed by DSETPATH.

**DSETPATH** [READ GC:492-560]:

1. Drops a leading "X:".
2. An absolute path replaces the current path; a relative one is appended after "\\".
3. The result must exist as a directory under the folder. If not, the status is -34 and nothing changes.
4. On success the path is normalised and the status is 0.

**Handles** [READ GH; READ GC:273-, 1005-1063]:

- Handle = 64 + slot. There are 8 slots.
- **FOPEN:** mode 0 opens read-only, 1 write, 2 read/write. Results: handle, -35 when no slot is free, -33 when the open fails.
- **FCREATE:** opens with create-always, read/write. It then applies the read-only, hidden, system and archive attribute bits from d3 [READ GC:699-742]. Results:
  - the handle;
  - -35 when no slot is free;
  - -35 or -34 when the open fails;
  - -36 when the attributes cannot be set.
- **FCLOSE:** 0, or -37.
- **FSEEK:** mode 0 from the start, 1 from the current position, 2 from the end. It returns the new absolute position, or -64 for a bad mode or a failed seek, or -37 [READ GC:1079-1113].

**DTA slots** [READ GC:306-, 569-589]:

- There are 16 slots keyed by DTA address, with least-recently-used reuse.
- FSETDTA registers an address. When the table is full it does so silently.

### 4.4 Fsfirst / Fsnext and the DTA image

**Fsfirst on the RP** [READ GC:1290-1356]:

1. Splits the spec at its last "\\" or "/" into a directory and a pattern.
2. The pattern defaults to "*.*" and is uppercased. A trailing ".*" is removed, so names without an extension and folders still match.
3. The directory is translated as in 4.3, with trailing slashes trimmed.
4. Allocates a DTA slot. If the table is full, the found-code is $FFFF (-1).
5. Searches with case-insensitive * and ? matching [READ GC:234-254]. Entries starting with "." are skipped, as are entries whose attributes do not match.
   - **Attribute match:** the requested mask, with the archive bit added unless the volume-label bit was requested, is ANDed with the entry's read-only, hidden, system, directory and archive bits. The entry matches when the result is non-zero [READ GC:1209-1219].
6. If nothing matches, it releases the slot and sets the found-code:

   | Cause | Code |
   |---|---|
   | lock table full | -35 |
   | missing path | -34 |
   | anything else | -33 |

**Fsnext on the RP** [READ GC:1358-1381]: continues the search. Both an unknown DTA and the end of the listing give -33. Real TOS returns -49 at the end of a listing [INFERRED].

**DTA image** at $FA3BA8, as the ST sees it [READ GC:362-387]:

| DTA offset | Content |
|---|---|
| 0-11 | not written (stale) |
| 12-15 | drive number (long). Fsnext on the ST uses it to recognise the DTA as ours. |
| 16-20 | not written |
| 21 | attribute byte (FAT read-only, hidden, system, directory, archive bits) |
| 22-23 | DOS time |
| 24-25 | DOS date |
| 26-29 | size, as a big-endian long |
| 30-43 | 8.3 name, NUL-padded, uppercase |

The found-code at $FA3BA4 is 0 for a hit.

**Short-name rule** [READ GC:1237-1288]:

1. Keep only letters, digits and the characters `_!@#$%^&()+=-~` and backtick, and `;'<,>.|[]{}`, uppercased, and at most 13 characters.
2. Split at the last ".".
3. A base longer than 8 characters becomes its first 6 characters plus "~1".
4. The extension is at most 3 characters.
5. The name is taken from the FAT short name when there is one.

**ST side** [READ G:1080-1190]:

- **Fsfirst:**
  1. Fgetdta with the lock held.
  2. Write-sends 192 bytes from the pattern.
  3. Then populate_fsdta: if the found-code word is 0, copy 44 bytes into the caller's DTA, Dsetdrv(ours) with the lock held, and return 0.
  4. Otherwise zero the DTA, send DTA_RELEASE, Dsetdrv, and return the found-code sign-extended.
- **Fsnext:** first checks that the long at DTA+12 equals slot 12; if not, the call is chained.

### 4.5 Directory commands and their results

- **DCREATE** [READ GC:655-672]: word 0, -39, -34 or -36.
- **DDELETE** [READ GC:673-698]: word 0, -36, -34, -39 or -65.
- **FDELETE** [READ GC:745-770]: long 0 (also when the file is missing), -36, -34, -39 or -65. The ST reads only the high word, so every error appears as -1 [INFERRED from G:622].
- **DSETPATH** errors also appear as -1 to the ST: the RP writes a long and the ST reads a word [INFERRED].
- **FCLOSE** errors likewise appear as -1 [INFERRED].
- **FATTRIB** [READ GC:771-806]: if the stat fails, -33. With a non-zero flag it sets the read-only, hidden and system bits and returns the new attributes, or -36. With flag 0 it returns the current attributes.
- **FRENAME** [READ GC:807-846]: long 0, -33, -36, -39 or -65.
- **DFREE** [READ GC handleDfreeCall]:
  - status 0, or -1 on failure;
  - free clusters;
  - total clusters = FAT entries - 2;
  - bytes per sector (512 unless built for variable sector size);
  - sectors per cluster.
  - The ST copies the struct only when the status is 0. For drive 0 it asks Dgetdrv under the lock [READ G:522-560].
- **DGETPATH** [READ GC:978-985; READ G:564-585]:
  - The RP writes the current path and a NUL as raw bytes, so the ST sees each pair swapped. A path of "\\" reaches the ST as an empty string; "\\FOO" reaches it as "F\\OO" followed by a stale byte [INFERRED].
  - The ST copies until the first NUL.
  - With drive 0 the ST answers from GEMDRIVE whatever the current drive is [READ G:568-574].
  - **Emulator:** decide whether to reproduce the swap or write the natural string (see Gaps).

### 4.6 Read and write chunking

**Fread** [READ G:829-873; READ GC:1116-1146]:

- The ST loops on READ_BUFF with d3 = handle, d4 = the original request (never decremented) and d5 = bytes still wanted.
- The RP reads min(d4, 4096) bytes and writes the count long, or -37 for a bad handle, or -93 on a read error. The data goes to $FA2BA4 in natural byte order, except that an odd final byte is not swapped, so with an odd count the ST's last byte is stale [INFERRED from GC:1144].
- The ST:
  - copies count bytes;
  - stops on a negative count (an error), on 0 (end of file), or on any count other than 4096;
  - otherwise continues while bytes are still wanted;
  - returns -93 if the send itself fails.
- Because d4 is not decremented, a request that is not a multiple of 4096, on a file with more data than requested, receives a whole final 4096-byte chunk. That chunk overruns the caller's buffer and the returned count exceeds the request [INFERRED].

**Fwrite** [READ G:702-753; READ GC:907-976]:

- The ST sends chunks of at most 1024 bytes.
- For each chunk it increments a sequence counter kept in the blob and sends d3 = handle, d4 = bytes left, d5 = sequence.
- The RP:
  - writes min(d4, 1024) bytes;
  - reports 0 for an unknown handle;
  - if the sequence is non-zero and equal to the previous one, answers with the previous count and does not write again, which covers retries;
  - reports 0 on a write error, otherwise the count.
- The ST treats a count <= 0 as an error (-92) and otherwise advances.

**Payload ceiling:** the largest frame used is 1024 + 16 bytes, under the 2112 limit [INFERRED].

### 4.7 Pexec

**PEXEC on the RP** [READ GC:603-631]:

- It stores the mode word (frame+8) at $FA3FF4, the frame address (d3) at $FA3FF8, the fname pointer (frame+10) at $FA3FFC, the cmdline pointer (frame+14) at $FA4000 and the envstr pointer (frame+18) at $FA4004, all as natural values.
- The header comment's "mode word at +2" does not match: both sides use +0.

**On the ST** [READ G:922-1069], only modes 0 and 3 are handled; any other mode is chained to TOS. The steps:

1. FOPEN of the fname pointer's string (the 256 bytes starting there), mode 0.
2. Read 28 bytes and check for $601A.
3. SAVE_EXEC_HEADER.
4. Pexec mode 5 under the lock, with the stored cmdline and envstr, to get a basepage.
5. Set the text, data and bss pointers and lengths in the basepage.
6. SAVE_BASEPAGE (256 bytes).
7. Read text + data + symbols + $FFFF bytes into the text segment. In practice this reads to end of file.
8. FCLOSE.
9. Apply the standard PRG relocation.
10. Zero the bss.
11. Mode 3 returns the basepage. Mode 0 rewrites the caller's frame to mode 6 (go and free) with the basepage and chains to TOS.

Mode 6 does not exist before TOS 1.04; the source says it assumes TOS 1.04 or later [READ G:910-914].

**Emulator:** to run programs through GEMDRIVE Pexec(0) under Hatari, use TOS 1.04 or later [INFERRED].

### 4.8 Fdatime

- The ST sends flag d3, handle d4, d5 = the first long of the caller's struct (time word, then date word) and d6 = the next long, which lies past the struct [READ G:640-662].
- The RP:
  - returns -37 for an unknown handle;
  - otherwise writes the low word of d5 as a word at $FA4124+0, the low word of d6 at $FA4120+0, and status 0;
  - neither gets nor sets real file times [READ GC:847-876].
- The ST copies bytes +2,+3 of $FA4124 into struct bytes 0-1 and bytes +2,+3 of $FA4120 into struct bytes 2-3. Those bytes are ones the RP did not write.
- In effect, a "get" returns whatever was left there [INFERRED].

## 5. Runner

### 5.1 Start-up

1. Sentinel 5 makes main.s call gemdrive_install, then jump to $FA1C00 [READ M:405-407].
2. The Runner entry, from the cartridge [READ ROM $FA1C00-$FA1C2C; READ RN:222-262]:
   1. Reads slot 10.
   2. Adds $1800.
   3. Copies $C00 bytes from $FA1C00 there.
   4. Jumps to that address + $2E (runner_post_reloc).
3. runner_post_reloc [READ RN:263-353]:
   1. Dsetdrv(slot 12), then Dsetpath("\\"). Both go through the GEMDRIVE trap, so the host sees DSETPATH.
   2. Reads slot 16; if it is 0, uses the build default ($70) [READ RN:133].
   3. With interrupts masked, saves the old vector in the XBRA 'SDRA' cell and installs adv_hook_handler.
   4. Sends **DONE_HELLO $0584**, size 4. d3 bit 0 = 1 (installed); bits 8-15 = 0 for $70, 1 for $400, $FF otherwise.
   5. Prints the banner (ESC E "DevOps Runner" and so on).
   6. Enters the poll loop.
4. The poll loop [READ RN:354-375]:
   - Reads the sentinel long.
   - Jumps on $0502 EXECUTE, $0503 CD, $0504 RES, $0505 MEMINFO, $0506 LOAD, $0507 EXEC and $0508 UNLOAD.
   - Anything else (0, 5, $06xx, ...) loops.
   - The loop does not yield; it is a tight read loop.

### 5.2 Foreground commands (RP to ST, through the sentinel)

**Rule for every foreground command** [READ RC:19-123]: the RP sets the sentinel back to 0 inside the DONE callback, before it acknowledges.

**Emulator:** write sentinel 0 before the token. Otherwise EXECUTE, CD, RES and MEMINFO are run again as soon as the poll loop resumes [INFERRED from RN:454-455, 699].

| Sentinel | Cells the RP fills first | What the ST does | Frame back | Src |
|---|---|---|---|---|
| $0502 EXECUTE | path $FA4300, cmdline $FA4380 | prints the path; Dsetdrv(slot 12); Pexec(0, path, cmdline, NULL); prints the exit code | **$0582** d3 = exit code (i32), size 4 | READ RN:383-455; READ HS:1570-1695 |
| $0503 CD | path | prints; Dsetdrv; Dsetpath(path) | **$0583** d3 = Dsetpath result | READ RN:668-704 |
| $0504 RES | rez word $FA4490 | if Getrez == 2, result -1; else if rez > 1, -2; else Setscreen(-1,-1,rez), Vsync, default palette, banner, 0 | **$0585** d3 = result | READ RN:706-806; READ API:848-856 |
| $0505 MEMINFO | none | builds a 24-byte struct | **$0586**, write variant, 24 bytes (d3-d5 are scratch) | READ RN:808-; READ RC:97-123 |
| $0506 LOAD | path, cmdline | Dsetdrv; Pexec(3, path, cmdline, NULL) | **$0587** d3 = basepage (>0) or an error (<0); then spins until the sentinel is no longer $0506 | READ RN:463-532 |
| $0507 EXEC | basepage $FA4494 | Pexec(4, NULL, basepage, NULL) | **$0588** d3 = exit code; spins until the sentinel is no longer $0507 | READ RN:540-607 |
| $0508 UNLOAD | basepage | Mfree(basepage) | **$0589** d3 = result; spins until the sentinel is no longer $0508 | READ RN:615-660 |

**MEMINFO struct**, in big-endian order [READ RN:808-; READ RC:106-116]:

| Offset | Field |
|---|---|
| +0 | membot ($432) |
| +4 | memtop ($436) |
| +8 | phystop ($42E) |
| +12 | screen ($44E) |
| +16 | _run ($4F2) |
| +20 | bank0 KB (word) |
| +22 | bank1 KB (word) |

Bank decode from the $FFFF8001 nibble (bank0/bank1 KB, anything else 0/0) [READ RN adv_meminfo_isr]:

| Nibble | bank0 | bank1 |
|---|---|---|
| 0000 | 128 | 128 |
| 0100 | 512 | 128 |
| 0101 | 512 | 512 |
| 1000 | 2048 | 128 |
| 1010 | 2048 | 2048 |

The Pexec calls in EXECUTE and LOAD go through the GEMDRIVE trap (4.7) when the path is on the emulated drive. One EXECUTE therefore produces, at the host:

1. PEXEC
2. FOPEN
3. READ_BUFF (one or more)
4. SAVE_EXEC_HEADER
5. REENTRY_LOCK/UNLOCK pairs
6. SAVE_BASEPAGE
7. READ_BUFF (one or more)
8. FCLOSE
9. DONE_EXECUTE once the program exits

[INFERRED from RN:383-455 and G:922-1069]

### 5.3 RP runner state

Each submit record sets busy (except the RESET, JUMP and adv LOAD records, below) and records the command and the start time; each DONE frame that carries a result clears busy and stores that result, whichever command was in flight, because the DONE handlers never look at the last command or at whether busy was set. The exceptions are the hook frames $0680 and $0681 (they touch no state) and DONE_HELLO (it resets the session). The exact effect of every record is in the two tables after the field table [READ EM:196-479; READ RC:19-173].

| Field | Meaning |
|---|---|
| active | Set by U or by the countdown; never cleared in this build |
| busy | Set by a submit, cleared by its DONE |
| cwd | The resolved path from the last CD submit; reverted when DONE_CD carries a non-zero result |
| last_command | The most recent command |
| last_path | The path used by the most recent command |
| last_exit_code | From EXECUTE or EXEC |
| last_cd_errno, last_res_errno | From the last CD or RES |
| loaded basepage | Set when DONE_LOAD carries a value >0; cleared when DONE_UNLOAD carries 0 |
| load/unload errno | From the last failed LOAD or UNLOAD |
| meminfo snapshot | The last MEMINFO struct |
| advanced installed, hook vector id | From DONE_HELLO |
| started, finished times | Milliseconds since the RP booted, as an unsigned 32-bit count; a submit sets finished to 0, which the state endpoint shows as null (7.3.1) [READ EM:196-433; READ HS:1363-1464] |
| meminfo pending | Set by a MEMINFO submit, cleared by $0586 or by a MEMINFO timeout; it is the flag the meminfo waits poll [READ EM:411-431] |
| chunk acknowledgement | Set by $0681; cleared by the adv/load streamer before each chunk (5.5) [READ EM:477-479; READ RC:134-141] |

**Submit records** (a record function the HTTP handler calls just before it writes the sentinel). "Exit code" is the has-exit-code flag together with its value [READ EM:196-433]:

| Record (called by) | last_command | Times | Exit code | last_path | Other effects | busy |
|---|---|---|---|---|---|---|
| EXECUTE submit (run) | EXECUTE | started = now, finished = 0 | cleared | the normalised path (7.3.2) | none | set |
| LOAD submit (load) | PEXEC_LOAD | started = now, finished = 0 | cleared | the normalised path | clears the load errno; leaves the basepage alone | set |
| EXEC submit (exec) | PEXEC_EXEC | started = now, finished = 0 | cleared | left as it was | none | set |
| UNLOAD submit (unload) | PEXEC_UNLOAD | started = now, finished = 0 | cleared | left as it was | clears the load errno; leaves the basepage alone | set |
| CD submit (cd) | CD | started = now, finished = 0 | left as it was | the normalised path | clears the cd errno; copies cwd to the saved previous cwd, then sets cwd to the normalised path at once | set |
| RES submit (res) | RES | started = now, finished = 0 | left as it was | cleared | clears the res errno | set |
| MEMINFO submit (meminfo, adv/meminfo, and the snapshot fetch inside adv/load) | MEMINFO | started = now, finished = 0 | left as it was | cleared | sets meminfo pending; the stored snapshot stays until $0586 replaces it | set |
| generic command record, RESET (reset) | RESET | started = finished = now | cleared | cleared | clears the cd errno and cwd and the saved previous cwd; leaves the res errno, load errno, basepage, snapshot and advanced fields alone | **cleared** |
| generic command record, JUMP (adv/jump) | JUMP | started = finished = now | cleared | cleared | none | left as it was |
| generic command record, LOAD (adv/load, on success only) | LOAD | started = finished = now | cleared | cleared | none | left as it was |

**Done records** (called from the frame callback; every one also writes sentinel 0, 5.2) [READ RC:19-141; READ EM:235-429]:

| Frame | What the RP stores | busy | finished |
|---|---|---|---|
| $0582 DONE_EXECUTE | exit code = d3, flag set | cleared | now |
| $0583 DONE_CD | cd errno = d3, flag set; when d3 is non-zero, cwd goes back to the saved previous cwd | cleared | now |
| $0585 DONE_RES | res errno = d3, flag set | cleared | now |
| $0586 DONE_MEMINFO | the 24-byte struct becomes the snapshot (snapshot present); meminfo pending cleared. Identical whether the request was the foreground $0505 or the hook $0603 | cleared | now |
| $0587 DONE_LOAD | d3 > 0: basepage = d3, load errno cleared. d3 <= 0: basepage = 0, load errno = d3 (flag set, so a d3 of 0 is stored as errno 0) | cleared | now |
| $0588 DONE_EXEC | exit code = d3, flag set; the basepage is kept | cleared | now |
| $0589 DONE_UNLOAD | d3 = 0: basepage = 0, load errno cleared. d3 != 0: load errno = d3 (flag set), basepage kept | cleared | now |
| $0680 DONE_JUMP | nothing | not touched | not touched |
| $0681 DONE_LOAD_CHUNK | sets the chunk acknowledgement | not touched | not touched |
| $0584 DONE_HELLO | session reset, below | cleared | not touched |

No done record changes last_command, last_path or the start time. A frame that arrives with nothing in flight is applied all the same; for example a late $0587 after a load timeout stores a basepage [INFERRED from the handlers storing unconditionally].

**Records the RP makes itself when a wait expires** (the HTTP handler calls the done function with a made-up value) [READ HS:1830-1842, 1959-1971, 2523-2536, 2594-2606, 2820-2832]:

| Wait | Made-up record | Resulting state |
|---|---|---|
| load, 10 s | LOAD done with result 0 | busy cleared, finished = now, basepage = 0, load errno = 0 with its flag set (the state endpoint shows last_load_errno 0), exit code untouched |
| unload, 5 s | UNLOAD done with result -1 | busy cleared, finished = now, basepage kept, load errno = -1 |
| meminfo, adv/meminfo, adv/load's snapshot fetch, 1 s | MEMINFO done with an all-zero struct | busy cleared, finished = now, pending cleared, **the snapshot is replaced by all zeros and counted as present** |
| adv/load chunk, 1 s | none | no state change at all; the sentinel stays $0605 and the chunk acknowledgement stays clear |

On every expiry the RP leaves the sentinel as the handler set it; it does not write 0 [READ HS:1830-1842, 1959-1971, 2523-2536, 2594-2606, 2820-2832, 2393-2420].

What resets the state:

- **DONE_HELLO** [READ RC:143-169]:
  - clears busy, cwd and the saved previous cwd, the cd errno, the res errno, the load errno, the basepage, meminfo pending, the snapshot (none present afterwards) and the advanced fields [READ EM:440-461];
  - leaves last_command, last_path, the exit code and the start and finish times alone [READ EM:440-461];
  - then records advanced = bit 0 and vector = bits 8-15 ($FF if bit 0 is clear);
  - cancels the relaunch ticker and sets the sentinel to 0.
- **GEMDRIVE HELLO with active set** [READ EM:481-512]: clears busy, cwd and the saved previous cwd and the cd errno, and arms the relaunch at now + 200 ms. It leaves the res errno, the load errno, the basepage, the snapshot and the advanced fields alone, so the basepage survives until the Runner's own DONE_HELLO [READ EM:481-512].

### 5.4 Relaunch ticker

- While the relaunch time is non-zero and Runner mode is active, the RP main loop (about every 10 ms) checks the time. When it has passed, the RP writes **sentinel 5** and re-arms for 500 ms later [READ EM:2258-2272].
- The ticker is armed:
  - by GEMDRIVE HELLO when Runner mode is active (200 ms);
  - by the reset endpoint (3000 ms) [READ HS:2887].
- DONE_HELLO cancels it.
- The effect is that after any ST reset the Runner comes back without a key press, through 3.1 step 5 [INFERRED].

### 5.5 Advanced hook

**Hook placement** [READ RN:288-353, 911-]:

- The handler is installed at the vector named by slot 16.
- On each interrupt it reads the sentinel. If (value AND $FFFFFF00) != $0600, it chains to the old handler.

| Sentinel | Action | Frame back | Src |
|---|---|---|---|
| $0601 RESET | Clears $420, $43A and $51A, jumps through ($4). No frame. | none | READ RN adv_force_reset |
| $0603 MEMINFO | Builds the 24-byte struct inside the ISR | **$0586** (write variant, 24); then chains | READ RN adv_meminfo_isr |
| $0604 JUMP | Only if the installed vector is $70 (otherwise chains). Overwrites the saved PC in the exception frame (SP+54 after its saves) with slot 17, then executes RTE. | **$0680**, size 0 | READ RN adv_jump_isr |
| $0605 LOAD_CHUNK | Copies slot 19 bytes from $FA6B00 to slot 18 (words, plus a final byte if the count is odd), then chains | **$0681**, size 0 | READ RN adv_load_chunk_isr |

The RP's response to each frame [READ RC:97-142]:

- $0680 sets the sentinel to 0.
- $0681 sets the sentinel to 0 and sets the chunk acknowledgement.
- $0586 records the snapshot, clears meminfo pending, sets finished to now, **clears busy** and sets the sentinel to 0 [READ RC:97-123; READ EM:420-429]. It does this for any $0586 frame, whether the foreground $0505 or the hook $0603 caused it, and whether or not busy was set by a MEMINFO submit. So a hook meminfo taken while a Pexec'd program runs clears the busy flag that the program's EXECUTE or EXEC submit set (Gaps item 3, 7.3.5).
- $0680 and $0681 change no runner state beyond what is stated above (sentinel 0, and the chunk acknowledgement for $0681) [READ RC:125-141].

**409 wrong_hook rule** [READ HS:2246-2252, 2452-2457]: adv/jump and adv/load are refused when the vector id reported in DONE_HELLO is not 0 (VBL). That includes "unknown" (no HELLO yet, or advanced not installed).

**adv/load streaming** [READ HS:2339-2438]:

- Chunks are 8192 bytes, staged at $FA6B00 so the ST reads natural words.
- For each chunk the RP writes slot 18 = target and slot 19 = length, then sentinel $0605, then waits up to 1 s for $0681.
- The target advances by the chunk length.
- The last chunk may be partial and of odd length.

## 6. Debug window

- **Emitting:** the ST emits byte c by reading any byte at $FBFF00 + c [READ DC:8-13].
- **Capture:** the RP takes every captured ROM3 sample whose high byte is $FF, i.e. a read at $FBFF00-$FBFFFF, and adds its low byte to an 8 KB ring, but only once firmware mode is on (G, U or the countdown) [READ CH:211-225; READ DC:49; READ EM:1569, 1592].
- **Frame words:** the same samples also go to the frame parser [READ CH:227-231]. Frame words in $7F00-$7FFF therefore also produce debug bytes while firmware mode is on [INFERRED].
- **Exposure:**
  - HTTP GET /api/v1/debug/log streams chunked raw bytes from the moment of connection [READ API:1162-1176; HS route table 4310].
  - The USB CDC port carries the same bytes [READ API:1187-1201].
  - GET /api/v1/debug reports the counters [READ HS:2682-2700].
  - Each consumer has its own cursor. A consumer that falls more than 8192 bytes behind skips ahead and counts the drop [READ DC:25-30].
- **Emulator:** Hatari does nothing on these reads either. Capturing them needs a memory-read watch on $FBFF00-$FBFFFF, or a breakpoint on the emitting code [INFERRED; Hatari capability not checked].

## 7. HTTP API

### 7.1 Source key and general behaviour

Source key:

- **H** = I read the handler code in HS.
- **R** = only the route-table entry was read (HS:4304-4571); the details come from API.
- **D** = documentation only.

General behaviour [READ HS:4359-4712]:

- Every response carries `Connection: close` and `Server: md-devops/<version>`.
- Errors are `{"ok":false,"code":...,"message":...}`.
- A 405 carries `Allow:`.
- Paths under /api/v1/gemdrive, /api/v1/runner/load and /api/v1/runner/run return 503 `no_sd_card` when no card is mounted. The streaming PUT of a file is dispatched before the router and so skips this test; with no card it fails later in the file system layer (7.4.5).
- Unknown paths return 404 `not_found`.
- HEAD is treated as GET with the body suppressed.

### 7.2 Endpoints

| Method, path | Parameters | Success | Errors | Src |
|---|---|---|---|---|
| GET /api/v1/ping | none | 200 `{ok,version,uptime_s}`; exact types in 7.4.1 | none | H HS:1284-1294 |
| GET /api/v1/system/health | none | 200, keys and sources in 7.4.2 | 500 internal (only if the body does not fit; not reachable in practice) | H HS:2922-3027 |
| GET /api/v1/gemdrive/volume | none | 200 `{ok,total_b,free_b,fs_type}` (7.4.3) | 503 no_sd_card, 503 insufficient_memory, 503 too_many_open_files, 500 disk_error | H HS:1306-1330 |
| GET /api/v1/gemdrive/files?path= | path (default /) | 200 chunked `{ok,path,entries[{name,size,is_dir,mtime}],truncated}`, at most 1000 entries (7.4.4) | 400 bad_path, 404 not_found, 422 is_file; a normalised path of 48 bytes or more drops the connection with no answer (7.4.4) | H HS:3176-3392 |
| GET/HEAD /api/v1/gemdrive/files/<rel> | Range | 200/206 raw bytes (7.4.6) | 400 bad_path/name_too_long, 404 not_found, 404 is_directory, 416 range_invalid, 503 busy (with a JSON body and Retry-After: 1) | H HS:3698-3893 |
| PUT /api/v1/gemdrive/files/<rel>?overwrite=0\|1 | body (needs Content-Length; at most 4 MiB) | 201 with Location (new file) or 200 (overwrite); `{ok,path,size}` (7.4.5) | 400 bad_path/name_too_long/bad_query, 404 not_found, 409 conflict/is_directory, 411 length_required, 413 payload_too_large, 503 busy/no_sd_card/..., 500 disk_error | H HS:837-856, 3921-4108 |
| DELETE /api/v1/gemdrive/files/<rel> | none | 204, no body | 400 bad_path/name_too_long, 404 not_found, 404 is_directory, 409 conflict | H HS:4112-4158 |
| POST /api/v1/gemdrive/files/<rel>/rename | JSON {"to"} | 200 `{ok,from,to}` (7.4.7) | 400 bad_path/name_too_long, 404 not_found/is_directory, 409 conflict, 411, 415, 422 bad_json/unprocessable | H HS:4160-4278 |
| POST /api/v1/gemdrive/folders/<rel> | none | 201 `{ok,path}` with Location (7.4.8) | 400 bad_path/name_too_long, 404 not_found, 409 conflict | H HS:3395-3458 |
| DELETE /api/v1/gemdrive/folders/<rel> | none | 204, no body | 400, 404 not_found, 404 is_file, 409 conflict | H HS:3460-3503 |
| POST /api/v1/gemdrive/folders/<rel>/rename | JSON {"to"} | 200 `{ok,from,to}` | as file rename, plus 422 unprocessable when moving into itself; the target's parent must exist (404 not_found) (7.4.7) | H HS:3505-3696 |
| GET /api/v1/runner | none | 200: `ok`, `active`, `busy`, `cwd`; then `last_command`, `last_path`, `last_exit_code`, `last_cd_errno`, `last_res_errno`, `loaded_basepage`, `last_load_errno`, `last_started_at_ms`, `last_finished_at_ms`, each `null` when unset; exact rendering in 7.3.1 | none | H HS:1363-1464 |
| POST /api/v1/runner/reset | none | 202 `{ok,accepted}`; sentinel $0601; relaunch at +3 s; records RESET (clears busy and cwd; full effect in 5.3 and 7.3.5). No busy check, no hook check, no wait | 409 runner_inactive | H HS:2872-2893 |
| POST /api/v1/runner/run | JSON {"path", "cmdline" (optional)}; path at most 127 bytes and cmdline at most 127 bytes after JSON unescaping, one more gives 422 bad_json (7.3.2) | 202; the path is resolved against cwd for checking, but written as given with / changed to \\; last_path becomes the normalised path; no wait. Checks in order: 7.3.3 | 409 runner_inactive, 503 busy (empty body, Retry-After: 1), 411 length_required, 415 unsupported_media, 422 bad_json/unprocessable, 400 name_too_long/bad_path, 404 not_found/is_directory, 503 no_sd_card, 413 payload_too_large | H HS:1570-1695 |
| POST /api/v1/runner/load | same JSON | 200 `{ok,loaded,basepage}`; waits up to 10 s (7.3.4) | as run, plus 409 program_already_loaded, 422 pexec_failed `{gemdos_errno}`, 504 gateway_timeout | H HS:1712-1865 |
| POST /api/v1/runner/exec | none | 202 | 409 inactive, 503 busy, 409 no_program_loaded | H HS:1878-1917 |
| POST /api/v1/runner/unload | none | 200 `{ok,unloaded,basepage}`; waits up to 5 s | 409 runner_inactive, 409 no_program_loaded, 503 busy, 422 mfree_failed `{gemdos_errno}`, 504 gateway_timeout (7.3.4) | H HS:1931-1991 |
| POST /api/v1/runner/cd | JSON {"path"} | 202; cwd updated at once to the normalised path, reverted on a non-zero DONE_CD | 409 runner_inactive, 503 busy, 411, 415, 422 bad_json/unprocessable, 400 name_too_long/bad_path (also for a path that is a file), 404 not_found; "/" is accepted without a file system check (7.3.3) | H HS:2004-2107 |
| POST /api/v1/runner/res | JSON {"rez":"low"\|"med"} | 202; rez word 0 for low, 1 for med, then sentinel $0504 | 409 runner_inactive, 503 busy, 411, 415, 422 bad_json/unprocessable (a rez value of 8 bytes or more is bad_json), 400 bad_request (any other value) | H HS:2149-2209 |
| GET /api/v1/runner/meminfo | none | 200 `{ok,membottom,memtop,phystop,screenmem,basepage,bank0_kb,bank1_kb,decoded}`; sentinel $0505; waits up to 1 s (7.3.4) | 409 runner_inactive, 503 busy, 504 gateway_timeout; 500 no_snapshot is written but cannot be reached | H HS:2782-2856 |
| GET /api/v1/runner/adv | none | 200 `{ok,active,installed,hook_vector:"vbl"\|"etv_timer"\|"unknown"}` | none | H HS:2639-2659 |
| POST /api/v1/runner/adv/meminfo | none | as meminfo; sentinel $0603; no busy check and no hook check, but it records a MEMINFO submit, so it sets busy, sets last_command MEMINFO and clears last_path, and its $0586 clears busy (5.3, 7.3.5) | 409 runner_inactive, 504 gateway_timeout; 500 no_snapshot cannot be reached | H HS:2583-2630 |
| POST /api/v1/runner/adv/jump | JSON {"address": "decimal or 0x string"} | 202; slot 17, then sentinel $0604; records JUMP (busy untouched); no wait, no RAM range check (7.3.5) | 409 runner_inactive, 409 wrong_hook, 411, 415, 422 bad_json/unprocessable (an address string of 24 bytes or more is bad_json), 400 bad_request (parse failure, above $FFFFFF, odd) | H HS:2240-2311 |
| POST /api/v1/runner/adv/load?address=&size= | raw body (needs Content-Length; at most 4 MB); size caps the bytes used | 200 `{ok,loaded,address,bytes}` | 409 runner_inactive, 409 wrong_hook, 411 length_required, 413 payload_too_large, 400 bad_request, 400 ram_overflow (address below membot, or address plus byte count above phystop, of the cached or fresh snapshot; ending exactly at phystop is allowed), 504 gateway_timeout; 500 no_snapshot cannot be reached. Order and the snapshot rule: 7.3.6 | H HS:2339-2569 (streaming special case HS:858-875) |
| GET /api/v1/debug | none | 200 `{ok,firmware_mode,ring_used,ring_capacity,bytes_dropped,usbcdc_attached,usbcdc_dropped}` (7.4.9) | none | H HS:2682-2715 |
| GET /api/v1/debug/log | none | 200 chunked octet stream that stays open (7.4.9) | none | H HS:2723-2797 |
| POST /api/v1/debug/test/{panic,hardfault,hang,stall,stack-overflow,http-hang} | none | debug builds only; 202 `{ok,test}` (http-hang never answers) | none | H HS:3029-3060, 4312-4319 |

Notes on the 503 busy responses:

- The documentation gives them a JSON body.
- The handler passes a body length of 0, so the body actually sent is empty [READ HS:1577-1581 and the same pattern in each busy check].

### 7.3 Runner endpoints in detail

This section answers, per endpoint, what the RP checks and records. 5.3 holds the state records and 5.5 the hook frames.

#### 7.3.0 Before any runner handler

- Request-level checks run first and do not depend on the runner being active [READ HS:812-830, 882-888]:
  - no Host header: 400 bad_request;
  - a chunked transfer encoding: 411 length_required;
  - a POST or PUT with a Content-Length above 256: 413 payload_too_large. This applies to run, load, cd, res, adv/jump, and also to reset, exec, unload and adv/meminfo if a client sends such a body. The streaming adv/load is exempt (7.3.6).
- Then the router. A missing SD card gives 503 no_sd_card for any path that starts with /api/v1/runner/load or /api/v1/runner/run, before the handler (so before the 409 runner_inactive check) [READ HS:4359-4376].
- A wrong method on a known runner action gives 405 with `Allow:` (POST for all except meminfo and adv, which allow GET). An unknown action under /api/v1/runner/ gives 404 not_found [READ HS:4466-4571].
- Every response goes through the same writer: status line, then the headers in this order: `Server: md-devops/<version>`, `Connection: close`, any extra header, `Content-Type: application/json`, `Content-Length`. The only extra header any runner endpoint sets is `Retry-After: 1` on the 503 busy answer (which has Content-Length 0 and no body). No runner response sets Location or Allow except the 405 [READ HS:4609-4660].
- Every JSON body, success or error, ends with a line feed; the 503 busy answer has no body. The 202 body is exactly `{"ok":true,"accepted":true}` plus that line feed on run, exec, cd, res, reset and adv/jump [READ HS:1685-1692, 1907-1914, 2098-2105, 2200-2207, 2302-2309, 2884-2891].
- Errors are `{"ok":false,"code":"<code>","message":"<text>"}`. The exceptions that carry an extra key are 422 pexec_failed and 422 mfree_failed (`gemdos_errno`, a signed integer) [READ HS:1846-1860, 1979-1988].

#### 7.3.1 State endpoint (GET /api/v1/runner)

No checks and no wait; it answers 200 even when the runner is inactive [READ HS:1363-1464]. HEAD gives the same headers with no body.

| Key | JSON type and rendering | Source value |
|---|---|---|
| `ok` | true | none |
| `active` | boolean | the active flag (5.3) |
| `busy` | boolean | busy |
| `cwd` | **always a string**, never null; the empty string `""` when cwd was never set or was cleared (reset, HELLO); otherwise the normalised form of the last cd target: leading slash, no trailing slash, ASCII letters upper-cased (for example `/TOOLS`, `/`). The text is not escaped | cwd |
| `last_command` | string or null. null before any command. Otherwise exactly one of `RESET`, `EXECUTE`, `CD`, `RES`, `MEMINFO`, `JUMP`, `LOAD`, `PEXEC_LOAD`, `PEXEC_EXEC`, `PEXEC_UNLOAD`, in capitals | see below |
| `last_path` | string or null; null when the stored path is empty | last_path |
| `last_exit_code` | signed integer or null; null when the flag is clear | exit code |
| `last_cd_errno` | signed integer or null | cd errno |
| `last_res_errno` | signed integer or null | res errno |
| `loaded_basepage` | signed integer, or null when the basepage is 0 | basepage |
| `last_load_errno` | signed integer or null; null only when the load-errno flag is clear, so 0 is a value | load errno |
| `last_started_at_ms` | unsigned integer, or null when last_command is null | started time |
| `last_finished_at_ms` | unsigned integer, or null when last_command is null or the stored finish time is 0 | finished time |

The keys appear in the order above [READ HS:1436-1460]. The mapping from request to last_command is: run EXECUTE; load PEXEC_LOAD; exec PEXEC_EXEC; unload PEXEC_UNLOAD; cd CD; res RES; meminfo, adv/meminfo and the snapshot fetch inside adv/load MEMINFO; reset RESET; adv/jump JUMP; adv/load LOAD (written only when the load succeeds) [READ HS:1334-1347; READ EM:196-433]. There is no way to see the state of the hook, the snapshot or the saved previous cwd through this endpoint; adv status is separate (7.3.5).

The times are ms since the RP booted (the RP's own uptime clock), truncated to 32 bits [READ HS:1686; READ EM:196-433]. A submit leaves finished at 0, so a command in flight shows `last_finished_at_ms` null [READ HS:1380-1395].

#### 7.3.2 Argument rules

- **JSON body.** The handlers read one flat string key from the body with a small scanner [READ HS:1159-1260]:
  - the body must start with `{` (after white space); anything else, or a body that ends before the key's value is complete, is 422 bad_json;
  - the sought key's value must be a string. A value of another type, or a missing key, is "missing"; for `path`, `rez` and `address` that is 422 unprocessable, for `cmdline` it means "empty";
  - the escapes `\"`, `\\`, `\/`, `\n`, `\t`, `\r` are decoded; any other escape (including `\u`) anywhere in a string value the scanner passes over is 422 bad_json;
  - the scanner stops at the first match; text after the matched value is not checked;
  - the decoded value must fit the key's buffer with room for a terminator: **path 127 bytes at most, cmdline 127, rez 7, address 23.** One byte more is 422 bad_json, not a length error code [READ HS:1159-1260, 1595-1612, 2174-2176, 2264-2266].
- **cmdline.** At most 127 bytes in effect; the later length test that would answer 400 bad_request is dead code, because the scanner has already refused a longer value [READ HS:1619-1625]. It is written to the ST as a length byte followed by the text, the form of a Pexec command tail [READ HS:1547-1565].
- **path, in this order** (run, load and cd) [READ HS:1483-1531, 1614-1641, 3366-3390, 991-1050]:
  1. Relative paths are joined to cwd into a 128-byte buffer: a path starting with `/` is used as it is; otherwise it is appended to cwd with one `/` between them, or to a lone `/` when cwd is empty or `/`. If the joined text with its terminator needs more than 128 bytes the answer is 400 name_too_long. A 127-byte relative path with an empty cwd therefore gives name_too_long; a 127-byte absolute path does not.
  2. The text is percent-decoded again; an invalid escape or `%00` is 400 bad_path; `+` stays a plus sign.
  3. It is normalised: a leading `/` is implied; repeated slashes and `.` segments vanish; any `..` segment is 400 bad_path; any byte below $20 or above $7F is 400 bad_path; ASCII letters are upper-cased; trailing slash dropped. The result is `/` or `/SEG/SEG`. A result longer than the 192-byte buffer is 400 name_too_long, which the 128-byte limit above makes unreachable [INFERRED from the two buffer sizes].
  4. The normalised path is placed under the jail folder (default `/devops`, an aconfig setting) to make the card path. No 8.3 name check is made for runner paths, unlike the gemdrive file routes [READ HS:1053-1075; the 8.3 check appears only in the file and folder handlers].
  5. An empty `path` string is legal: it resolves to the cwd itself (or `/`).
- **What goes to the ST.** The ST path is the user's `path` as typed, with each `/` turned into `\`, not upper-cased and not joined to cwd, at most 126 bytes (a 127-byte path is cut to 126). The RP's `last_path` and cwd use the normalised form instead [READ HS:1533-1545, 1668-1683, 2085-2096].
- **rez.** The strings `low` (word 0) and `med` (word 1); anything else 400 bad_request [READ HS:2174-2192].
- **address (adv/jump, adv/load).** Read as text and parsed with the C rules for base detection: decimal, `0x` hex, or a leading `0` for octal. `$`-prefixed text and an empty string do not parse. Any non-numeric remainder is 400 bad_request; a value above $FFFFFF is 400 bad_request (a leading minus wraps and so lands here); an odd value is 400 bad_request. Zero is accepted [READ HS:2264-2290, 2480-2497].

#### 7.3.3 Checks in order, per endpoint

Each list is the order in which the handler tests; the first failure answers. "busy" is 503 with `Retry-After: 1` and an empty body. All 409, 411, 413, 415, 422, 400 and 404 answers are JSON errors with the code shown.

| Endpoint | Checks | Success | Waits |
|---|---|---|---|
| run | 409 runner_inactive; 503 busy; 411 length_required (Content-Length 0); 415 unsupported_media (Content-Type does not start with application/json, any case); 422 bad_json or unprocessable (path); 422 bad_json (cmdline); 400 name_too_long (join); 400 name_too_long or bad_path (normalise); 400 bad_path when the result is `/`; stat of the card path: 404 not_found (no file or no folder), else a file system error (503 no_sd_card, 503 insufficient_memory, 503 too_many_open_files, or 500 disk_error), else 404 is_directory | writes the ST path and cmdline, EXECUTE submit (5.3) with the normalised path, sentinel $0502, 202 | none |
| load | 409 runner_inactive; 503 busy; **409 program_already_loaded (basepage non-zero)**; then the same as run | writes path and cmdline, LOAD submit, sentinel $0506, waits (7.3.4), then 200 | 10 s |
| exec | 409 runner_inactive; 503 busy; 409 no_program_loaded (basepage zero). No body is read | writes the cached basepage to the ST's basepage cell, EXEC submit, sentinel $0507, 202 | none |
| unload | 409 runner_inactive; 503 busy; 409 no_program_loaded. No body is read | remembers the basepage, UNLOAD submit, sentinel $0508, waits, then 200 or 422 | 5 s |
| cd | 409 runner_inactive; 503 busy; 411; 415; 422 bad_json or unprocessable; 400 name_too_long; 400 name_too_long or bad_path; then, unless the normalised path is `/`, stat: 404 not_found, file system error as for run, 400 bad_path when it is not a folder | writes the ST path, CD submit with the normalised path (cwd changes now), sentinel $0503, 202 | none |
| res | 409 runner_inactive; 503 busy; 411; 415; 422 bad_json or unprocessable (rez); 400 bad_request | writes the rez word, RES submit, sentinel $0504, 202 | none |
| meminfo | 409 runner_inactive; 503 busy | MEMINFO submit, sentinel $0505, waits, then 200 | 1 s |
| adv (GET) | none | 200 | none |
| adv/meminfo | 409 runner_inactive only | MEMINFO submit, sentinel $0603, waits, then 200 | 1 s |
| adv/jump | 409 runner_inactive; 409 wrong_hook; 411; 415; 422 bad_json or unprocessable (address); 400 bad_request (parse, range, odd) | slot 17 = address, JUMP record, sentinel $0604, 202 | none |
| adv/load | 7.3.6 | 7.3.6 | per chunk, 1 s |
| reset | 409 runner_inactive only | RESET record, sentinel $0601, relaunch at now + 3000 ms, 202 | none |

[READ HS:1570-1695, 1712-1865, 1878-1917, 1931-1991, 2004-2107, 2149-2209, 2240-2311, 2583-2630, 2639-2659, 2800-2856, 2872-2893]. The cached basepage written for exec is the one stored by the last successful load; the unload 200 body reports the basepage that was loaded before the unload [READ HS:1899-1904, 1952-1953, 1989-1991].

The "busy" and "program_already_loaded" tests read the RP's flags only; they never ask the ST. The wrong_hook test reads the vector id recorded from DONE_HELLO: it is satisfied only by id 0 (VBL), so an unknown id (no HELLO since the last session reset, or advanced not installed) fails it [READ HS:2246-2252, 2452-2457; READ RC:143-169].

adv status: `installed` is true only when the runner is active and DONE_HELLO reported advanced installed; `hook_vector` is `vbl` for id 0, `etv_timer` for id 1 and `unknown` for anything else, and is `unknown` whenever `installed` is false [READ HS:2639-2659].

#### 7.3.4 Waits and their expiry

- A wait is a loop in the HTTP handler that pumps the cartridge ring (so ST frames are processed) until its flag changes or its time runs out. Nothing else runs in the RP's HTTP server meanwhile [READ HS:364-372, 1824-1842].
- **load** waits for busy to clear, up to 10,000,000 microseconds. **unload** waits for busy to clear, up to 5,000,000. **meminfo, adv/meminfo and adv/load's snapshot fetch** wait for meminfo pending to clear, up to 1,000,000. **adv/load** waits per chunk for the chunk acknowledgement, up to 1,000,000 [READ HS:1711, 1930, 2216, 2339-2340].
- Because the load and unload waits are on busy, any frame that clears busy ends them, not only their own DONE: for example a hook $0586 arriving during a load ends the load wait early, the handler then finds no load errno and answers 200 `{"ok":true,"loaded":true,"basepage":0}` [INFERRED from READ HS:1829-1873 and READ EM:420-429].
- Expiry answers are **504 with code `gateway_timeout`** for all four waits; there is no code `timeout`. The state the RP is left in is the table "Records the RP makes itself when a wait expires" in 5.3. The sentinel is not cleared, so the ST may still act on the command and its late DONE frame is applied normally [READ HS:1837-1840, 1965-1968, 2528-2535, 2599-2606, 2825-2832, 2405-2413].
- After a wait ends in time:
  - load: when the load errno flag is set (a failed Pexec, or a d3 of 0), 422 pexec_failed with `gemdos_errno` = that value; otherwise 200 `{"ok":true,"loaded":true,"basepage":<n>}` [READ HS:1844-1873];
  - unload: when the load errno flag is set, 422 mfree_failed with `gemdos_errno`; otherwise 200 `{"ok":true,"unloaded":true,"basepage":<n>}` where n is the basepage before the unload [READ HS:1976-1991];
  - meminfo and adv/meminfo: 200 with `ok`, `membottom`, `memtop`, `phystop`, `screenmem`, `basepage`, `bank0_kb`, `bank1_kb` as unsigned integers, then `decoded`, true when either bank value is non-zero. The struct fields map as in 5.2 (`basepage` is the `_run` field) [READ HS:2837-2856, 2610-2630; READ RC:97-123].

#### 7.3.5 Busy, reset, jump and the hook endpoints

- adv/meminfo makes **a full MEMINFO submit** although it has no busy check: busy becomes true and last_command MEMINFO. Its $0586 clears busy again, so against a running program it ends with busy false while the program still runs. adv/load's own snapshot fetch behaves identically, and only runs when it has no usable cached snapshot (7.3.6) [READ HS:2583-2630, 2516-2541; READ EM:411-429].
- adv/jump and adv/load records (JUMP and LOAD) set both times to now and leave busy as it was. adv/jump records before the ST has acted, adv/load records after its last chunk is acknowledged, so a failed adv/load leaves the state unchanged [READ HS:2306-2308, 2422-2431; READ EM:196-216].
- reset: the RESET record sets last_command RESET, started = finished = now, clears the exit code, last_path, the cd errno, cwd and the saved previous cwd, and **forces busy false**. It does not clear the res errno, load errno, basepage, snapshot, adv fields or meminfo pending. It then writes sentinel $0601 and arms the relaunch for now + 3000 ms. It does not require the hook vector to be VBL, nor that advanced is installed; the active flag is the only check [READ HS:2872-2893; READ EM:196-216].
- A DONE_HELLO later clears most of what reset left (5.3).

#### 7.3.6 adv/load

The handler is the streaming special case; every check that fails answers before any chunk is sent. Order [READ HS:2445-2556]:

1. 409 runner_inactive; 409 wrong_hook.
2. 411 length_required when there is no Content-Length or it is 0; 413 payload_too_large when it is above 4,194,304 (exactly 4 MiB is allowed).
3. Query `address`: absent, empty, or longer than 23 bytes after percent-decoding is 400 bad_request (all "missing"); then the parse, 24-bit and even rules of 7.3.2 (400 bad_request).
4. Query `size`, if present and non-empty: unparsable is 400 bad_request; 0 is 400 bad_request; otherwise the byte count is the smaller of `size` and Content-Length. Surplus body bytes are read and thrown away.
5. Snapshot: a MEMINFO fetch (submit, sentinel $0603, 1 s wait) is made only when meminfo is pending or no snapshot has ever been stored since the last session reset; any stored snapshot is used as it is, however old, and the all-zero struct from an earlier timeout counts as stored. A timeout here is 504 gateway_timeout (and stores the zero struct, 5.3).
6. 400 ram_overflow when address < snapshot membot, or address + byte count wraps, or address + byte count > snapshot phystop. With a stored all-zero snapshot every request fails here.
7. Chunks: 8192 bytes each, the last one shorter; the target address advances by each chunk's length. A chunk timeout is 504 gateway_timeout and ends the transfer; bytes of earlier chunks are already in ST RAM.
8. Success: 200 `{"ok":true,"loaded":true,"address":<start, decimal>,"bytes":<byte count used>}` after the last chunk is acknowledged, followed by the LOAD record (5.3). `address` and `bytes` are unsigned decimal integers.

[READ HS:2339-2440, 2445-2556]

### 7.4 File, volume, health and debug endpoints in detail

#### 7.4.0 Common to these routes

- Same writers, headers, trailing line feed and error envelope as 7.3.0. Two differences from the runner: the 503 busy answer of the file routes **has** a JSON body (`{"ok":false,"code":"busy",...}`) besides `Retry-After: 1`, and the router-level checks of 7.3.0 (Host, chunked, 256-byte body cap for POST) apply to the folder and rename routes in the same way [READ HS:3698-3711, 4609-4660].
- The server holds at most **2 connections** at once and listens on **port 80**; a third connection is aborted at accept. A debug-log tail therefore uses one of the two [READ HS:http_server.h HTTP_SERVER_PORT, HTTP_SERVER_MAX_CONNECTIONS; HS:352-368].
- Routing [READ HS:4359-4460]:
  - exact routes: ping, system/health, gemdrive/volume, gemdrive/files (listing), runner, debug, debug/log accept GET and HEAD; a wrong method gives 405 with `Allow: GET, HEAD`;
  - /api/v1/gemdrive/files/<rel>: GET and HEAD download, DELETE deletes, anything else 405 with `Allow: GET, HEAD, DELETE`; an empty <rel> is 404 not_found; PUT is intercepted before the router (7.4.5); a PUT whose path ends in `/rename` is 405 with `Allow: POST`;
  - /api/v1/gemdrive/files/<rel>/rename: POST only (else 405 `Allow: POST`);
  - /api/v1/gemdrive/folders/<rel>: POST creates, DELETE deletes, else 405 `Allow: POST, DELETE`; <rel>/rename: POST only; an empty <rel> is 404 not_found.
- **When a connection slot is released** [READ HS:315-329, 425-446, 469-490, 584-608, 610-662, 3650-3690]. A slot is free again at the moment the server's own close routine runs, which marks it free in the same step as it asks lwIP to close the socket. The peer's FIN, the peer's acknowledgement of the FIN, and lwIP's later closing states do not matter to the count. What triggers the server's close:
  - **Ordinary answer** (any buffered answer, JSON or error, including a 204): the answer is queued when the handler returns, but the slot stays held. It is released in the sent callback that sees the **last byte of the answer acknowledged by the peer**, which is a later callback than the one that queued it. If the peer closes first (a receive with no data) the slot is released at once. If the queue is full the poll callback (every 4 s) retries the send [READ HS:584-593, 618-636].
  - **HEAD of a file download or of a listing:** the headers are queued and the slot is released immediately, without waiting for any acknowledgement [READ HS:3868-3880, 3326-3333].
  - **Empty download body** (Content-Length 0) and **listing end:** released in the sent callback after the headers, respectively the closing chunk, are acknowledged [READ HS:3882-3890, 3213-3245, 603-607].
  - **Download with a body:** released in the first sent callback after the last body byte has been queued with the socket (at that point the last chunk need not be acknowledged yet; the socket close still sends what is queued). A read error mid-body releases it at once [READ HS:3650-3690, 595-598].
  - **Upload and adv/load body:** held until the final response has been acknowledged (success) or until the error response has been acknowledged; a body still arriving after an early error answer is discarded while the slot waits [READ HS:565-583].
  - **/api/v1/debug/log:** held until the client closes, a write fails, or lwIP reports the socket dead. The idle sweeper skips it, so a quiet stream is never timed out [READ HS:612-624].
  - **Client that disappears without closing:** a connection with no traffic in either direction for **20 seconds** is closed by the sweeper, which runs every 4 seconds, so the slot returns between 20 and 24 seconds after the last traffic. Keep-alive probing is compiled out, so nothing else detects a silent peer [READ HS:86-89, 640-649; READ lwipopts.h:100]. For a connection with data in flight, lwIP's own retransmission give-up reports an error that frees the slot too; its timing was not read (not determined). A silent debug-log client holds its slot until that error, and with an idle ring no data is sent, so it may never be released [INFERRED].
  - **One step frees the slot, the body flag and the FIN:** the close routine first releases the connection's resources, which clears the shared body flag (7.4.5, 7.4.6) when this connection holds it, then asks lwIP to close (the FIN), then frees the slot, all inside one callback; lwIP runs single-threaded, so no accept or request is handled between these [READ HS:385-410, 425-446]. Consequences: the body flag is never busy for a connection whose slot is free, and a client sees end-of-stream (the FIN) only after its slot and the body flag are free again [INFERRED from the order above]. A client that reads each answer to end-of-stream before connecting again never meets its own earlier connections in the count; a client that stops reading at Content-Length and connects at once may, as the next bullet says.
  - **A client's close is handled before its next connection:** lwIP is built in polled mode and driven from the firmware's main loop, one event at a time [READ CMakeLists.txt:173 (pico_cyw43_arch_lwip_poll); READ network.c:629-631]. On a peer close the receive callback calls the close routine at once [READ HS:482-488], so when a client closes (FIN or RST) and then connects, the close is handled and the slot freed before the new connection is counted [INFERRED: one client's segments reach the device and are handled in the order sent]. Releasing a held connection (/debug/log, an unacknowledged answer) and connecting again therefore never meets that connection in the count.
  - **Sequential client:** the server never keeps a connection open after an answer (`Connection: close`), so a client that reads one whole answer and then connects again meets the 2-slot limit only if both of its previous connections are still counted. The previous connection is released when its last byte is acknowledged, which the peer's stack normally does before or as it hands the data to the program; a peer that delays its final acknowledgement could still be counted for a moment, and two such in a row are needed to hit the limit [INFERRED]. A third connection is refused at accept by aborting it, with no HTTP answer [READ HS:448-466]. A client that opens a connection and sends nothing holds a slot for 20 to 24 seconds.
- The request path is cut to 191 bytes before routing without any error (a longer path is silently truncated) [READ HS:714-717 with the buffer size HS:56].
- **write_fs_error**, used wherever a file system call fails unexpectedly [READ HS:4674-4695]: the result is first reported to the card layer; then, if the card is no longer mounted, 503 no_sd_card; else not-enough-core gives 503 insufficient_memory; too many open files gives 503 too_many_open_files (the ST holds its share of the shared lock table); every other failure gives 500 disk_error. None of these carries Retry-After.
- **Path pipeline for <rel> routes** (download, delete, folder create and delete, both renames' source, PUT): the URL path text is percent-decoded once (bad escape or %00 gives 400 bad_path; `+` stays a plus), normalised as in 7.3.2 (leading slash, repeated slashes and `.` removed, `..` and bytes below $20 or above $7F give 400 bad_path, letters upper-cased, and a result that does not fit the 192-byte buffer gives 400 name_too_long), then placed under the jail folder [READ HS:919-940, 991-1075, 3366-3392]. The listing takes its path from the query (decoded by the query parser) and normalises it without a second decode (7.4.4). A rename `to` is normalised without any decode (7.4.7).
- **Name rule** (8.3), applied by `validate_8_3_last` to the **last path component only**, and only by PUT, folder create, and the target of both renames. Earlier components, and every component of download, delete, listing, folder delete and the rename source, get only the generic normaliser checks above. Rules for the last component (after upper-casing) [READ HS:1081-1155]:
  - empty (cannot happen after normalising a non-root path) or starting with `.` or a space, or ending with `.` or a space: 400 bad_path;
  - more than one dot: 400 bad_path;
  - any byte below $20 or at or above $80, or one of `" * / : < > ? \ | + , ; = [ ]`: 400 bad_path (`$7F`, space inside the name and `~ ! @ # $ % ^ & ( ) - _ ' { } `` are accepted);
  - empty stem (a name that is only an extension): 400 bad_path;
  - stem longer than 8, or extension longer than 3: 400 name_too_long.
  The name is stored exactly as the upper-cased text; the file system is not asked to make a short name [INFERRED: the handlers call the file system with the normalised text and do no short-name handling; long names are not accepted by this rule anyway].

#### 7.4.1 ping

GET or HEAD, no checks. 200 `{"ok":true,"version":"<RELEASE_VERSION>","uptime_s":<n>}`; `uptime_s` is whole seconds since the HTTP server's boot reference, as an unsigned integer. The version text is whatever the build was given (a build with no release version says `v0.0.1dev`); a v1.1.0 build says its own tag [READ HS:1284-1294; READ CMakeLists.txt:204-228]. Observed on Marc's cartridge (DevOps v1.1.0) on 2026-11-23: `{"ok": true, "version": "v1.1.0", "uptime_s": 154}`, and system/health on the same run began `{"ok": true, "version": "v1.1.0", "build": "1b5788d-dirty.e5985d1", "debug": false, ...` [OBSERVED /data/retro/probes/logs/20261123-140628-run.jsonl].

#### 7.4.2 system/health

GET or HEAD, no checks (no SD card needed). 200; keys in this order [READ HS:2922-3027; READ health.c:493-538]:

| Key | Type | Source | Hardware-bound? |
|---|---|---|---|
| `ok` | true | | no |
| `version`, `build` | strings | build constants | no |
| `debug` | boolean | true only in a debug build | no |
| `uptime_s` | unsigned integer | RP uptime in seconds | no |
| `heap` | object `total`, `free`, `min_free`, `sbrk_high_water` (unsigned integers, bytes) | RP heap measurements | yes |
| `stack` | object `reserved`, `high_water`, `painted` (unsigned integers), `overflow` (boolean) | RP core-0 stack measurements | yes |
| `code_in_ram` | unsigned integer | bytes of code copied to RAM | yes |
| `reset` | object `reason` (string: `power_on`, `reset`, `panic`, `hardfault`, `hang`, `reboot`, `unknown`), `phase` (string or null), `pc`, `lr`, `sp` (strings of the form `0x` plus 8 lower-case hex digits, or null), `crash_count` (unsigned integer), `crash_loop` (boolean) | why the RP last rebooted | yes |
| `watchdog` | boolean | whether the watchdog is running | yes |
| `rom3_overruns` | unsigned integer | overruns of the cartridge-bus capture ring | yes |
| `debugcap_dropped` | unsigned integer | the debug ring's `bytes_dropped` (7.4.9) | yes |
| `usbcdc_dropped` | unsigned integer | bytes lost on the USB serial port | yes |
| `wifi` | object `link_up` (boolean), `power_save` (unsigned integer, or null when the radio will not say), `rejoins`, `unreachable` (unsigned integers) | Wi-Fi supervision | yes |

- `reset.phase` is a string (`boot`, `main_loop`, `wifi_connect`, `http_request`, `http_wait`, `gemdrive`, `flash_write`, or `unknown`) only when reason is `hang`, else null. `pc` and `sp` are strings only for reasons `panic` and `hardfault`; `lr` only for `hardfault`; all others null.
- A build with the network statistics option adds an `lwip` object of five `[used,max,err]` arrays after `wifi`; the comment says this is for debug builds, so a normal build has no `lwip` key [READ HS:2999-3016, 2955-2960].
- Nothing here can be derived from the ST side; an emulator has to invent plausible values for every hardware-bound key.

#### 7.4.3 volume

GET or HEAD; no card gives 503 no_sd_card at the router. 200 `{"ok":true,"total_b":<n>,"free_b":<n>,"fs_type":"<s>"}` [READ HS:1306-1330]:
- `fs_type` is one of `FAT12`, `FAT16`, `FAT32`, `EXFAT`, `UNKNOWN`;
- `total_b` is (cluster count - 2 reserved entries) times the cluster size in bytes; `free_b` is the free-cluster count times the cluster size; both unsigned 64-bit integers, for the **whole card volume**, not the jail folder. They come from the file system's own free-space query;
- a failure of that query goes through write_fs_error (7.4.0).

#### 7.4.4 Listing (GET or HEAD /api/v1/gemdrive/files)

Checks in order [READ HS:3247-3392]:
1. No card: 503 no_sd_card (router).
2. Query `path`: absent or empty means `/`. If the key appears in the query but its value cannot be read (a decoded value of 192 bytes or more, or a bad percent escape), 400 bad_path.
3. Normalise and jail (no second decode; the 8.3 rule is not applied): bad bytes or `..` is 400 bad_path; a too-long result is **400 bad_path** here (not name_too_long).
4. Stat: no such entry is 404 not_found, except for the root (`/` or empty), which proceeds; other failures go through write_fs_error; a file gives 422 is_file.
5. Open the folder (failure through write_fs_error).
6. The status line and headers are queued: `HTTP/1.1 200 OK`, `Server`, `Connection: close`, `Content-Type: application/json`, `Transfer-Encoding: chunked`, no Content-Length. HEAD then gets the headers and the end-of-stream marker `0\r\n\r\n` with no entries.
7. **A normalised path of 48 bytes or more ends the request here with no answer.** The opening text of the body (`{"ok":true,"path":"` + the normalised path + `","entries":[`) is built in an 80-byte buffer; it is 32 bytes plus the path, and when it does not fit below 80 the handler closes the connection without sending a chunk. The path counted is the normalised one (leading slash, upper case), not the jail prefix. The headers of step 6 are already queued but not flushed with the close; whether a client sees them depends on how lwIP flushes on close, which I did not trace. This is a fixed buffer, and it matches the owner's measured 48 [READ HS:3336-3345; INFERRED for the flush].
8. Body: chunked encoding, each chunk `<hex size>\r\n<bytes>\r\n`, ended by `0\r\n\r\n`. The JSON is `{"ok":true,"path":"<normalised>","entries":[ ... ],"truncated":<bool>}` plus a line feed, split across chunks wherever the 1,024-byte staging buffer fills (about 640 bytes of entries per chunk) [READ HS:3092-3245].
9. Each entry: `{"name":"<NAME>","size":<n>,"is_dir":<bool>,"mtime":<"..."|null>}` separated by commas, keys in that order. `name` is the stored name with ASCII letters upper-cased (not JSON-escaped); `size` is an unsigned integer, 0 for folders; `mtime` is `YYYY-MM-DDTHH:MM:SS` in the card's own FAT timestamp (no zone, seconds in steps of 2, year 1980 to 2107) or null when the FAT date field is zero [READ HS:1262-1280, 3105-3156].
10. Order is the order the file system returns entries (directory order on the card), not sorted; `.` and `..` do not appear; hidden and system entries are not filtered by the handler [READ HS:3180-3190; INFERRED for the file system's own omissions].
11. `truncated` is true when the handler stopped at its limit of 1,000 entries. The limit is tested before the next entry is read, so **a folder holding exactly 1,000 entries also reports true** [READ HS:3165-3175].

#### 7.4.5 PUT /api/v1/gemdrive/files/<rel>[?overwrite=0|1]

A PUT whose path starts with the files prefix is handled before the router, so the router's no-card test and its 256-byte body cap do not apply [READ HS:837-856]. Checks in order [READ HS:3964-4108]:
1. 503 busy (JSON body, `Retry-After: 1`) when another download, upload or adv/load body is in flight (one shared flag).
2. A path ending in `/rename`: 405 `Allow: POST`; an empty <rel>: 404 not_found.
3. 411 length_required when there is no Content-Length (a chunked request was already refused with 411 earlier).
4. 413 payload_too_large when Content-Length is above 4,194,304 (exactly 4 MiB is accepted).
5. Path pipeline of 7.4.0: 400 bad_path or name_too_long. The root: **409 conflict**. 8.3 rule on the last component: 400 bad_path or name_too_long.
6. `overwrite`: absent means 0; the value 0 or 1; any other value is 400 bad_query. A value that cannot be decoded into 8 bytes counts as absent.
7. Stat: an existing **folder** is 409 is_directory (whatever `overwrite` says); an existing file with overwrite 0 is 409 conflict; any other stat failure besides "no file" or "no path" goes through write_fs_error. A missing parent folder gives "no path" here, which falls through to step 8.
8. Open for writing with create-or-truncate, **in place** (no temporary name). A missing parent gives **404 not_found**; other failures go through write_fs_error. With no card the request fails at step 7 or here, through write_fs_error (503 no_sd_card) [INFERRED].
9. The shared body flag is taken; the bytes that arrived with the headers are written; the rest are written as they arrive, in pieces of at most 1,024 bytes. A write error answers through write_fs_error (500 disk_error unless it maps otherwise).
10. When Content-Length bytes have been written the file is closed. A close failure gives 500 disk_error and the file is deleted. Otherwise: **201 Created** with `Location: /api/v1/gemdrive/files<normalised path>` (for example `/api/v1/gemdrive/files/GAMES/A.TOS`) when the file did not exist, or **200** with no Location when it did; body `{"ok":true,"path":"<normalised>","size":<n>}` where `size` is the number of bytes received [READ HS:3921-3962].
- **Partial uploads.** If the connection ends before the body is complete (peer abort, error, or 20 seconds with no traffic in either direction), the half-written file is closed and **deleted**, whether or not it replaced an older file; with overwrite 1 the original is already gone because the open truncated it [READ HS:379-409, 612-660, 3921-3935].
- Content-Length 0 creates an empty file at once.

#### 7.4.6 Download (GET or HEAD /api/v1/gemdrive/files/<rel>)

Checks in order [READ HS:3698-3893]:
1. No card: 503 no_sd_card (router).
2. Another body transfer in flight: 503 busy with a JSON body and `Retry-After: 1`.
3. Path pipeline: 400 bad_path or name_too_long. No 8.3 check. The root: 404 not_found.
4. Stat: 404 not_found; a folder 404 is_directory; other failures through write_fs_error.
5. Range, when the header is present. Accepted forms: `bytes=A-B`, `bytes=A-` and `bytes=-N` (one range; a comma, a missing `bytes=` prefix or no dash is invalid). Numbers are read with a plain integer conversion. Any failure is **416** with code `range_invalid`, header `Content-Range: bytes */<size>` (headers in the order Server, Connection, Content-Range, Content-Type, Content-Length) and a JSON body. 416 is given for: an invalid form; a suffix of 0; any range on an empty file; a start at or beyond the size; a start after the end. An end beyond the last byte is clamped to the last byte; a suffix longer than the file gives the whole file [READ HS:760-800, 3739-3796].
6. Success. A request is answered 206 only when it is a true sub-range (start not 0, or end short of the last byte). **A range covering the whole file (`bytes=0-`) gets 200 with no Content-Range.** Headers, in order: `Server`, `Connection: close`, `Accept-Ranges: bytes`, `Content-Range: bytes <start>-<end>/<size>` (206 only), `Content-Type: application/octet-stream`, `Content-Length: <bytes sent>`. The body is the raw bytes. HEAD gives the same headers and no body (the 503 flag is released at once). An empty file gives 200 with Content-Length 0 [READ HS:3798-3893].
- The body flag is held for the whole transfer. A read error mid-body closes the connection with the answer already half sent.

#### 7.4.7 Rename (files and folders)

Both are POST with a JSON body {"to": "..."} [READ HS:4160-4278, 3505-3680]. Checks in order:
1. 411 length_required (Content-Length 0); 415 unsupported_media (not application/json); the router's 413 for a body over 256 bytes.
2. Read `to`: malformed JSON or a value of 192 bytes or more is 422 bad_json; a missing or non-string `to` is 422 unprocessable. The JSON scanner is the one of 7.3.2.
3. Source path pipeline (7.4.0): 400 bad_path or name_too_long.
4. Source is the root: **404 not_found for files, 409 conflict for folders**.
5. Target: `to` is **not** percent-decoded and is always read **from the jail root** (leading slash implied), never relative to the source's folder; so `"to":"NEW.TXT"` moves the item to the root. It is normalised (400 bad_path for `..` or bad bytes, 400 name_too_long if too long), then the 8.3 rule applies to its last component (400 bad_path or name_too_long). A target that is the root is 409 conflict.
6. Files: source stat: 404 not_found; a folder 404 is_directory. A target equal to the source answers 200 at once. A target that exists (file or folder) is 409 conflict; the target is never overwritten.
7. Folders, instead of step 6: a target equal to the source answers **200 before the source is checked, so it succeeds for a source that does not exist**; a target below the source is 422 unprocessable (the code is not `cycle`); source stat: 404 not_found, or 404 is_file for a file; an existing target is 409 conflict.
8. The rename call: a missing parent folder of the target gives 404 not_found; "exists" gives 409 conflict; other failures through write_fs_error. Renames may cross folders; the file system moves the entry.
9. Success 200 `{"ok":true,"from":"<normalised source>","to":"<normalised target>"}` plus a line feed.
- Every cause of a 422 here: `bad_json`, `unprocessable` (missing or non-string `to`; folder moved into its own subtree).

#### 7.4.8 Folder create and delete, file delete

- **POST folders/<rel>** [READ HS:3395-3458]: path pipeline (400); root is 409 conflict; 8.3 rule on the last component (400 name_too_long or bad_path); stat says the path exists (a folder **or a file**): 409 conflict; the make-folder call: missing parent 404 not_found, "exists" 409 conflict, other failures through write_fs_error. Success **201 Created**, `Location: /api/v1/gemdrive/folders<normalised path>`, body `{"ok":true,"path":"<normalised>"}`. The parent is never created for you.
- **DELETE folders/<rel>** [READ HS:3460-3503]: path pipeline; root is 409 conflict; stat: 404 not_found; a file is **404 is_file**; unlink "denied" is **409 conflict**, which covers a non-empty folder, a folder the ST holds open, and a read-only attribute; success **204** with Content-Length 0 and no body.
- **DELETE files/<rel>** [READ HS:4112-4158]: path pipeline; the root is **404 not_found**; stat: 404 not_found; a folder is **404 is_directory**; unlink "denied" (open on the ST side, or read-only) is 409 conflict; success 204 with no body.
- 204 answers still carry `Content-Type: application/json` and `Content-Length: 0`.

#### 7.4.9 Debug status and log

- **GET /api/v1/debug** [READ HS:2682-2715]: 200 `{"ok":true,"firmware_mode":<bool>,"ring_used":<n>,"ring_capacity":<n>,"bytes_dropped":<n>,"usbcdc_attached":<bool>,"usbcdc_dropped":<n>}` plus a line feed; numbers are unsigned. `firmware_mode` is the one-way flag set when G, U or the countdown commits firmware mode (6). `ring_capacity` is the debug ring size (8192, 6). `bytes_dropped` is "always 0" per the handler's own description of the producer-side count.
- **GET /api/v1/debug/log** [READ HS:2723-2797, 612-640]: 200 with headers `Server`, `Connection: close`, `Content-Type: application/octet-stream`, `Transfer-Encoding: chunked`. The connection stays open until the client leaves; each chunk is whatever the ring holds for that connection (up to 1,024 bytes), sent when new bytes appear; no empty chunk is ever sent, so the stream never ends from the server side. The reader starts at the present position, so only bytes emitted after the request arrive. HEAD gets the headers and the end marker. The idle sweeper skips this connection. It is served on the same port 80 as everything else, and it occupies one of the two connection slots.

## 8. Breakpoint sites

### 8.1 rom.bin

`rom.bin` sha256 is `c3a2201fd034b105d228da067d5bca609da15a274f350ae6c3753386a1d5bddd` and its size is 10144 bytes [READ: sha256sum, ls].

Each site below was found by searching for the instruction bytes and confirmed by disassembly [READ ROM]:

| Site | Instruction | Bytes |
|---|---|---|
| Send entry | load $FA2808 into d2 | `2439 00FA 2808` |
| Send entry, next instruction | add 4 to d1 | `5841` |
| Write-send entry | load $FA2808 into d2 | `2439 00FA 2808` |
| Write-send entry, next instruction | mask d6 to 16 bits | `CCBC 0000 FFFF` |
| Wait start | swap d2 | `4842` |
| Wait start, next | load timeout into d7 (d6 for the write variant) | `2E3C` / `2C3C` |
| Wait start, then | clear d0 | `7000` |
| Loop head | compare (a1) with d2 | `B491` |

**Recommended wait breakpoint:** the "clear d0" instruction. It runs once per attempt and d2 already equals the token there [INFERRED from SF:221-224].

### 8.2 Addresses per copy

| Copy | Runs at | Send entry | Write-send entry | Wait (clear d0) | Write-wait (clear d0) |
|---|---|---|---|---|---|
| Cartridge, main.s (HELLO) | $FA0000 | $FA03C2 | $FA04A0 | $FA048A | $FA05AE |
| Cartridge, gemdrive.s (diagnostic VERIFY_MEMTOP on [G]) | $FA0800 | $FA199C | $FA1A7A | $FA1A64 | $FA1B88 |
| Cartridge, runner.s (not executed in place) | $FA1C00 | $FA243A | $FA2518 | $FA2502 | $FA2626 |
| main.s RAM copy (keys, ESC) | B = Physbase - $1000 | B+$378 | B+$456 (dead) | B+$440 | B+$564 |
| GEMDRIVE RAM copy (all GEMDOS traffic) | R = slot 10 | R+$119C | R+$127A | R+$1264 | R+$1388 |
| Runner RAM copy (DONE frames, ISR frames) | R+$1800 | R+$203A | R+$2118 | R+$2102 | R+$2226 |

How the RAM addresses are derived:

- main copy: RAM = B + (cartridge address - $FA004A) [READ ROM $FA0032-$FA0048].
- GEMDRIVE copy: RAM = R + (cartridge address - $FA0800) [READ ROM $FA0674-$FA0690].
- Runner copy: RAM = R + $1800 + (cartridge address - $FA1C00) [READ ROM $FA1C00-$FA1C2C].

Every call into a send function is a PC-relative branch, so each RAM copy calls its own copy [READ ROM bsr targets at $FA00C6 ... $FA03AE; READ G:183-189].

With a 1 MB ST, Physbase $F8000 and auto reloc [INFERRED; the send addresses agree with /data/retro/build/emu-runner/gen.py:55-59, which was derived separately]:

| Copy | Send | Write-send | Wait | Write-wait |
|---|---|---|---|---|
| main | $F7378 | $F7456 | $F7440 | $F7564 |
| GEMDRIVE | $F519C | $F527A | $F5264 | $F5388 |
| Runner | $F603A | $F6118 | $F6102 | $F6226 |

Other entry points:

| Address | Entry |
|---|---|
| $FA0808 | install_entry, cartridge |
| R+8 | install_entry, RAM; called by gemdrive_install |
| $FA0878 | diagnostic_entry |
| $FA1C2E | runner_post_reloc, cartridge |
| R+$182E | runner_post_reloc, RAM |

[READ ROM]

### 8.3 Gotcha

The main copy's write-wait ends at $FA05C2 with an rts that the copy loop does not move into RAM (3.1 step 3). Never place a breakpoint expecting that rts at B+$578 [READ ROM].

## 9. What the RP does on its own

Things the ST depends on that the RP does without being asked:

1. **At power-up:**
   - copies the cartridge image to $FA0000 after clearing the 64 KB [READ EM:1948];
   - seeds $FA2804 and $FA2808 (different values) and zeroes $FA280C [READ CH:93-108];
   - writes the translation table and sentinel 0 [READ DS/DH via summary];
   - draws the menu into the framebuffer.
   - The callbacks are registered in this order: terminal, GEMDRIVE, Runner [READ EM:1989-2002].
2. **After every command:**
   - one 64-bit store (2.4); the command counter goes up by one each time [READ CH:291-294];
   - for Runner DONE frames, sentinel 0 is written before that store [READ RC:31-167; READ CH:274-294].
3. **On GEMDRIVE HELLO:** slots 10-16; menu redraw; relaunch scheduling (3.4, 5.4).
4. **Menu:**
   - repaints the framebuffer on key presses;
   - updates the countdown once a second, the USB line, the phystop line and the screen line [READ EM:2292-2316].
   - The ST picks all of this up through the per-vsync copy.
5. **Countdown:** expiry writes sentinel 5 after 20 s with no key [READ EM:2296-2310].
6. **Relaunch ticker:** sentinel 5 every 500 ms until DONE_HELLO (5.4).
7. **Booster (X):** sentinel 1, then the RP resets or restarts into Booster [READ EM:2327-2343]. An emulator should write sentinel 1 and then end the session [INFERRED].
8. **Duplicate frames:** a second frame arriving before the first is answered is dropped [READ CH:159-167]. The ST simply retries.

## 10. Observed in Hatari 2.6.1 (added 2026-11-29)

Sections 0 to 9 were written by reading; this section records what running the ROM image in Hatari with the
emulated cartridge has shown since (commits f464752 and 41cbdf5, then the GEMDRIVE runs of tasks 3, 3b and 3c,
`atari/test_cart_hatari.py`, TOS 1.00 and 1.04, 1 MB, colour monitor). Tag: [RUN], measured in Hatari with the real
ROM image; [INFERRED] inside this section marks what is reasoned from those runs and was not seen.

- **1.6 framebuffer byte order holds** [RUN]: written without the pair swap, the title reads pair-swapped on the
  ST; with it, rows 0, 22 and 23 match their texts pixel for pixel.
- **3.4 HELLO slots are required** [RUN]: with HELLO acknowledged but the slots left zero, the ST copies GEMDRIVE
  to address 0 and halts. HELLO on a 1 MB ST carries d3 = $F8000, d4 = $100000, d5 = $400 under both TOS;
  reloc = memtop = $F4000.
- **8.2 site addresses for 1 MB** [RUN]: the cartridge main ($FA03C2), main RAM ($F7378), cartridge GEMDRIVE
  ($FA199C) and GEMDRIVE RAM ($F519C) send sites are all hit. The Runner's copies have not been reached yet.
- **Traffic from power-on to the idle desktop after G** [RUN]: 30 frames, none a write frame: HELLO, KEYSTROKE,
  SAVE_VECTORS, VERIFY_MEMTOP, then 13 REENTRY_LOCK / UNLOCK pairs. First HELLO token: $C48682A2 (2.4).
- **4.1 slot 14** [RUN]: leaving slot 14 unset on LOCK / UNLOCK made no visible difference up to the idle desktop,
  so the recursion 4.1 warns of is neither confirmed nor refuted.
- **Hatari and resets** [RUN]: a warm reset keeps the cartridge window's memory; a cold reset reloads the
  cartridge image from its file. Debugger `w b`, `w w`, `w l`, `loadbin` and `savebin` with an expression length
  all work on the cartridge window.
- **GEMDRIVE in GEMDOS's free memory: TOS clears it when it loads an AUTO program** (task 3 report finding 1,
  task 3c runs; `atari/test_cart_hatari.py` cases wipe100 and wipe104; DLIST.PRG in A:\AUTO, 1 MB):
  - [RUN] The AUTO program's basepage gets a TPA that ends at $F8000, the screen: $A956-$F8000 under TOS 1.04
    (text at $AA56), $A204-$F8000 under TOS 1.00 (text at $A304). GEMDRIVE's relocated code, $F4000-$F5400, lies
    inside it.
  - [RUN] Read from Hatari's memory with debugger breakpoints: at TOS's Pexec(0) of the program, $F4000-$F5400 holds
    4149 non-zero bytes; at the program's first instruction it is all zero. The program's first GEMDOS trap then
    runs the cleared handler on into the screen, and the ST takes a bus error writing at address $0, PC $F8016
    (Hatari's report and the 68000 exception frame agree); the program's work is not done.
  - [RUN] TOS 1.00 clears the range whether or not the PRG fastload bit (bit 0 of the header's flags) is set. TOS
    1.04 clears it only without the bit: with the bit set GEMDRIVE stayed intact and DLIST.PRG and RCCHECK.PRG ran to
    their end. RCCHECK.TOS and DLIST.TOS as built have flags 0.
  - [INFERRED] Why: 3.1 step 7 writes memtop ($436) = reloc = $F4000 during the cartridge's install, after GEMDOS
    had built its free memory up to the old memtop ($F8000, from the measured TPA end), so the pool still covers
    GEMDRIVE. A real ST with this firmware should do the same, since it follows from TOS's Pexec and this order; not
    run on hardware. A program started from the desktop rather than from A:\AUTO was not run.
  - The emulator reproduces this and does not protect the range.
- **The ST never sends FRENAME ($0456)** [RUN]: RCCHECK.TOS (as it was before 2026-11-29, which wrote CHECK.TMP and
  renamed it to CHECK.OUT) from A:\AUTO under TOS 1.04: 53 GEMDRIVE commands came (Fopen, Fread, Fclose, Fcreate,
  Fwrite, Fdelete), none of them $0456, and CHECK.TMP was left on the card (task 3 runs rc1 and rc2, rerun in task
  3c). TOS itself got the D: path: in one run it took a bus error writing at address $FFFFFFFF, PC $FC60E0; in
  another the call failed and RCCHECK waited for its key (task 3c's rerun showed no bus error). This matches the
  drive test that Gaps 3 records (Frename's test reads a4, which Frename never sets). A program cannot rename a file
  on D: with this firmware; RCCHECK now writes CHECK.OUT in place and the host waits for its line end.
- **TOS 1.04's AUTO runner and the emulator's answer time** (task 3b report):
  - [RUN] The AUTO runner is a process TOS makes with Pexec(5) at $FC0C2C and shrinks to its 256-byte basepage
    ($A852, Mshrink at $FC0C7A). Its GEMDOS traps run with a7 between $A93C and $A946, inside that basepage.
    GEMDRIVE's handler adds about 80 bytes before its wait loop (a7 $A8E4 to $A8F4 there). The runner's p_defdrv
    (basepage +$37, $A889) lies below.
  - [RUN] When a wait in GEMDRIVE's handler spanned a 50 Hz tick, the timer C interrupt (its `movem.l` at $FC4250)
    saved the waiting registers over p_defdrv (writer PC $FC4254, SR $2608). Fsfirst("\AUTO\*.PRG") then returned
    -34 (runs in which Pexec(0) returned without starting the program were also seen; a garbage p_defdrv explains
    them [INFERRED]).
  - [RUN] The emulator holds the ST at each wait loop until the host's answer is in (Hatari blocks inside the
    wait-loop breakpoint on `cart-hold`), so the host's work no longer spans a tick: the TOS 1.04 AUTO program
    started in 20 of 20 runs, and with the old timing restored (`--cart-latency 40`) it failed in 3 of 3.
  - [INFERRED] On real hardware the same overlap exists whenever the RP's answer takes long enough for a tick to
    fall inside the wait. How often that happens on a real ST is not known: the RP's answer time was not measured.
- **TOS 1.04's AUTO start fault: an interrupt inside GEMDRIVE's trap handler** (task 3d report; the real firmware and
  the real TOS 1.04 with no answer latency; `atari/test_cart_hatari.py` treats it as a known fault, see below):
  - [RUN] The AUTO runner's supervisor stack lies inside its own basepage: the basepage is the 256 bytes from $A852
    to $A951, and the stack runs near its top. Without an interrupt, GEMDRIVE's handler, and the nested GEMDOS call
    it makes for its drive test, take that stack down to $A8D2 (run p1, every
    instruction with a7 below $A930 recorded). From a LOCK send to the UNLOCK send of each of the runner's GEMDOS
    calls is about 2,300 CPU cycles (621 of 628 one-frame stretches in 214 runs are exactly 2,324 cycles; the other 7
    are 2,492 or 3,304 with a timer C handler inside; 14 more cross a frame boundary).
  - [RUN] An interrupt in that window pushes its frame and saved registers below $A8D2: the VBL (IPL 4) or timer C
    (IPL 6; this code runs at IPL 3), and a timer C nested in a VBL goes further, down to $A826. Basepage cells it
    overwrote in the runs: p_dta (+$20), p_env (+$2C), p_defdrv (+$37, $A889), the A: current-directory index
    (+$40, $A892), and the GEMDOS saved-context pointer at +$7C ($A8CE). Watched runs: 74 of 714 (10 %) had a stack
    below $A8C8, 5 of them down to $A889 or lower; most changed nothing that matters (TOS re-validated the index).
  - [RUN] The caught failure, run k285, step by step: the runner's Pexec(0) LOCK wait ended; the next frame's VBL
    came inside TOS's GEMDOS entry for GEMDRIVE's nested drive-test call, after `move.l sp,$7C(a6)` at $FC933A had
    stored the context pointer $A8D2 at $A8CE and before `movea.l #$1810,sp` at $FC9342. The VBL's exception frame put
    its return PC $00FC933E over that pointer (its handler at $FC06D0, timer C nested at $FC4250, also wrote p_defdrv
    ($A889) := $FC, the A: index ($A892) := $23, p_env ($A87E) := $16360005 and p_dta := 0). On the call's return GEMDOS restored registers and the stack
    pointer from ROM at $FC933E, pushed into ROM, and took "Bus Error writing at address $fc936e, PC=$fc9378"; with the
    stack pointer in ROM the bus error's own frame cannot be pushed, the 68000 halts, and Hatari's halt dialog stops its
    main loop (it stops answering screenshot requests). cart.log ends at that LOCK (13 lines); no GEMDRIVE file
    command came.
  - [RUN] The injection that reproduces it: a debugger breakpoint `pc = $fc933e && a7 = $a8d2` that writes
    `w l $a8ce $fc933e` once, with no interrupt, gives the same bus error, the same stop and a cart.log ending at the
    LOCK, line for line. With $00FC9342 instead (the frame of an interrupt one instruction later) the bus error writes
    at $2E7BFFFE.
  - [RUN] The other landing, the task 3c lead run: cart.log ends at the Pexec(0) UNLOCK (n=14, d3 $A936); the drive
    test passed, then TOS's path code at $FC6050 took p_defdrv, and at $FC60D8 `move.b $5e90,-1(a4)` with a4 = 0 took
    "Bus Error writing at address $ffffffff, PC=$fc60e0"; Hatari then stopped answering within about 35 ms. The cell
    and value an interrupt left there are not known, and the injections (p_defdrv with 25 values, the index, the pair
    k285 wrote) did not reproduce this variant. It is the same mechanism [INFERRED]. p_defdrv $03 sends the call to
    GEMDRIVE as D: instead; $04, $06 and $10 passed in a sweep; the other values gave "never ran" without a bus error.
  - [RUN] Rate: 2 whole-case failures in 855 counted dlist104 runs (about 0.23 %; with two events the true rate could
    be several times lower or higher), the lead's and k285. Runs were 5 or 6 at a time on a shared 8-core host.
    No cart error event (the hold's fallback) in any of the runs.
  - [RUN] Why it is not our code: the hold was taken and released at every wait (no emulated time inside, the
    excursions start in the ST's own code after the wait), so the real firmware plus TOS 1.04 produce it with zero
    answer latency. [INFERRED] On a real cartridge the same code runs with the same stack plus the RP's answer time in
    every wait loop (the exposure of the previous item), so a real ST is at least as exposed. Not run on hardware.
  - The emulator does not hide it (no interrupt masking, no stack move). The Hatari suite redoes a TOS 1.04 AUTO boot
    once, and counts and prints it, when the boot gave no result, cart.log holds no GEMDRIVE file command but a LOCK
    from GEMDRIVE's RAM copy, and serve reported no cart error; more than one such fault in one suite run fails the
    run (the hold is then the first thing to check).
- **Still silent**, with the emulator's choice: menu keys are accepted in both cases; V only records the choice
  and the next HELLO writes slot 16; the countdown runs from the cartridge's start; the sentinel stays 4 or 5
  across an ST reset because nothing in sections 3 or 9 clears it (whether a real cartridge shows the setup
  screen again after a reset has not been observed).

## Gaps / not covered

1. **Nothing was run on hardware.**
   - Sections 0 to 9 were written without any run. Section 10 records the Hatari runs since (TOS 1.00 and 1.04, 1 MB,
     colour); nothing was run on a real ST or a real cartridge. The AUTO start fault of section 10 (interrupt inside
     GEMDRIVE's trap handler) was found and measured in Hatari only; whether, and how often, a real ST with a real
     cartridge hits it is not known.
   - Plain TOS 1.04 without the cartridge was not measured; that its saved context stays clear of +$7C is reasoning
     from the stack depths (runner traps at a7 $A93C to $A946), not a run.
   - The $FC60E0 landing of that fault was not caught under a watch or reproduced by injection; only the $FC9378
     landing was. Interrupt sources other than the VBL and timer C (ACIA, FDC) were not seen in the windows and not
     ruled out. The double fault after the bus error was not traced (the halt step rests on Hatari's message and the
     stack pointer being in ROM).
   - Every RAM breakpoint address for a running system is computed, not observed. They depend on Physbase and slot 10.
   - The 1 MB figures assume Physbase = $F8000.
2. **Byte order of RP writes comes from reading the code.** The rule that RP byte k appears at ST byte k XOR 1 comes from chandler.h's layout comments and the firmware's own pre-swap comments (HS:1519-1523, GC:153-159). I did not re-read the PIO/DMA code in this pass.
3. **Probable firmware bugs.** I recorded these as the code reads; an emulator must choose between replicating the bug and correcting it:
   - Dgetpath reaches the ST pair-swapped (4.5).
   - Fread does not decrement the requested count, so it can overrun the caller's buffer (4.6).
   - An odd-length Fread tail byte is stale (4.6).
   - Fdatime "get" reads bytes the RP never writes (4.8).
   - Dsetpath, Fclose and Fdelete errors appear as -1 (4.5).
   - Fsnext ends with -33, not -49 (4.4).
   - The Fdatime slots overlap the saved basepage (1.4).
   - Frename's drive-letter test inspects a4, which Frename never sets [READ G:668-672]. Now also seen in Hatari: the
     ST never sends FRENAME (section 10).
   - Fdatime's test treats the time pointer as a path.
   - Dgetpath with drive 0 does not check the current drive.
   - Runner state and HTTP, added in the runner pass (the emulator can copy each and should name it):
     - Every done record clears busy and stores its value without checking what is in flight. A hook meminfo ($0603) taken during a running program clears the busy flag that run or exec set, and the program's later DONE_EXECUTE or DONE_EXEC is then stored under last_command MEMINFO (5.5, 7.3.5).
     - adv/meminfo, and adv/load's snapshot fetch, have no busy check yet make a full MEMINFO submit: busy is set, last_command becomes MEMINFO, last_path is cleared; a concurrently running command's busy is therefore also cleared by their $0586 (5.3, 7.3.5).
     - A meminfo wait that expires stores an all-zero struct as a present snapshot. adv/load never refetches once any snapshot is stored, so after such a timeout every adv/load answers 400 ram_overflow until a DONE_HELLO resets the session; a stale snapshot is likewise used indefinitely (5.3, 7.3.6).
     - A load wait that expires clears busy and the basepage and stores load errno 0, though the ST may still be loading; its late DONE_LOAD then stores a basepage nobody asked about. No expiry clears the sentinel, so the ST may still act on the command (5.3, 7.3.4).
     - The load and unload waits end on any frame that clears busy, not only their own, so a load can answer 200 with basepage 0 (7.3.4).
     - The cmdline length test (400 bad_request) is dead code: the JSON scanner refuses a 128-byte cmdline first with 422 bad_json. A 127-byte path is cut to 126 bytes when staged for the ST (7.3.2).
     - The 500 no_snapshot answers of meminfo, adv/meminfo and adv/load cannot be reached (7.3.3, 7.3.6).
     - The state endpoint writes cwd and last_path into the JSON without escaping (7.3.1).
   - File and listing routes, added in the second pass:
     - A listing whose normalised path is 48 bytes or longer closes the connection with no answer, because of an 80-byte buffer for the opening text (7.4.4).
     - A folder with exactly 1,000 entries reports `truncated: true` (7.4.4).
     - A failed or interrupted PUT with overwrite 1 has already truncated the old file and then deletes the partial one, so the original is lost (7.4.5).
     - Folder rename to itself answers 200 for a source that does not exist (7.4.7). A rename `to` is read from the jail root, not from the source's folder, and is not percent-decoded (7.4.7).
     - A download of the whole file as `bytes=0-` answers 200, not 206 (7.4.6).
     - The 8.3 rule is applied to the last component only, so deeper components are not checked; listing a too-long path says bad_path while every other route says name_too_long (7.4.0, 7.4.4).
     - A request path longer than 191 bytes is truncated without error (7.4.0).
4. **Timing.** The loop-count-to-seconds figures are estimates. In Hatari the emulator now holds the ST inside the wait-loop breakpoint while the host works (section 10); before that, each wait ran for one to three frames of emulated time, which let TOS 1.04's timer C overwrite the AUTO runner's basepage. How long a real RP takes to answer, and so how often that overwrite happens on a real ST, is not measured.
5. **Hatari capabilities not checked.**
   - Whether Hatari's debugger can break on data reads in $FBFF00-$FBFFFF (needed for the debug window).
   - Whether Hatari's own cartridge use (its GEMDOS-drive helper) conflicts with an image at $FA0000.
6. **Not read in full.**
   - The menu text and pixel layout (only summarised).
   - term.c's input editing levels.
   - The SD and folder picker.
   - http_server.c handlers for ping, health, volume, listing, download, upload, delete, rename and folders. Section 7 marks those rows R or D.
   - aconfig defaults beyond those named.
   - The tprotocol parser states and the 50 ms reset. These come from an earlier reading that is only summarised here.
7. **Line numbers.** Citations to EM, TM, DS and display_term were taken from my notes of an earlier reading pass. The rest were re-read in this pass.
8. **Resolutions.** Medium-resolution rendering of the setup screen is inferred, not checked. The runner's RES result codes (-1 mono, -2 bad rez) come from runner.s and api.md together.
9. **TOS version.** GEMDRIVE Pexec(0) relies on Pexec mode 6 (TOS 1.04 or later). Behaviour on TOS 1.00/1.02 under this firmware is not analysed beyond section 10: there TOS clears GEMDRIVE when it loads any AUTO program, so no D: call from an AUTO program was seen on TOS 1.00. TOS 1.02 was not run.
10. **Sentinel during Pexec.** The sentinel keeps $0502 for the whole program run. The adv hook ignores it ($05xx is masked out). Programs that read $FA2800 themselves are not considered.
11. **Runner pass: not determined or not read.**
   - Nothing in 5.3, 5.5 and 7.3 was run; it is all from reading emul.c, runner.c and http_server.c. The wait results (7.3.4) and the interleaving cases marked [INFERRED] were not exercised against a real RP or ST.
   - Whether two HTTP requests can really overlap a spin-wait. The firmware says the server is single-threaded and the waits pump only the cartridge ring [READ HS:51-56, 364-372]; I did not read the lwIP service path to confirm that no second handler can start.
   - How a late $0586, $0587, $0589 or hook frame is ordered against an HTTP handler that is mid-wait; the RP applies each frame as it is pumped, so the order is that of arrival, but arrival timing was not measured.
   - Header-level parsing beyond what 7.3.0 lists: Content-Length is read with a plain integer conversion, so a negative or malformed value was not analysed. The idle-connection sweeper and a client that sends fewer body bytes than it promised (adv/load) were not read.
   - The adv/load per-segment drain code was read only for its chunk accounting; a request whose body arrives in many small segments was not traced for off-by-one at chunk boundaries.
   - The jail folder name comes from an aconfig setting (default `/devops`); the setting's other values and its validation were not read.
   - How the ST reacts to a sentinel the RP leaves set after a timeout was not read in this pass beyond 5.2 and 5.5.
12. **Second pass: not determined or not read.**
   - Whether a client sees the queued headers when the listing handler closes on a path of 48 bytes or more (7.4.4): it depends on lwIP's close behaviour, not traced.
   - The file system's own behaviour behind the calls (what the stat, open-for-create, make-folder and rename calls return for a name that matches an existing entry only by case or by a long name; what the directory reader omits; the maximum long-name length setting). The handlers were read, the file system library was not.
   - `RELEASE_VERSION` and `RELEASE_BUILD_ID` values of the v1.1.0 image, the aconfig `GEMDRIVE_FOLDER` value on the owner's card, and the debug ring size beyond the 8192 stated in section 6.
   - How soon lwIP gives up on a peer that stops acknowledging queued data (the retransmission limit) and so when the error callback frees the slot; the lwIP options for it were not read. Whether a peer's delayed final acknowledgement can in practice keep a finished connection counted long enough for a fast sequential client to see an abort (7.4.0).
   - Behaviour of the debug-log connection when a second client connects (the pool has two slots; not exercised).
   - The wait on the card layer (`sdcard_noteResult`, `sdcard_isMounted`) was not read, so the exact conditions for the unmounted answer are as stated by the handler comments only.
   - The Wi-Fi supervision counters and the health values were read as sources only; no value was observed.
