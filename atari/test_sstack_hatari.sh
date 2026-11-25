#!/bin/bash
# Start each shipped ST program the way the DevOps runner starts one and check that it leaves its caller's stack
# alone: from a test cartridge's init routine (supcart.S), in supervisor mode on TOS 1.00's boot stack, under this
# ST's own TOS 1.00 dump in Hatari (a 1 MB ST, no disk, no GEMDOS drive). TOS 1.00 gives every program that same
# stack ($4DB8) for its interrupts and system calls, so a program that does not move its supervisor stack first
# (crt0.S) overwrites the caller's frames. Each program gets a command line that makes it end on its own: no disk
# in drive A:, no file it can open or create.
#   test_sstack_hatari.sh [WORKDIR [PROGRAM...]]   default WORKDIR $ATARI_HOME/build/sstack-test; default programs
#                                                  stimage stwrite runargs postmort boardprb reserve top4mb
# WORKDIR is emptied first, so it must be new, empty, or one this script made (it holds a marker file).
# Needs: hatari, the m68k cross toolchain build.sh uses, and $ATARI_HOME/roms/tos100-own-1040st-20261025.img
# (or TOS100=<a TOS 1.00 image>).
#
# Gaps / not covered: STUDIO.PRG waits for a key when it finds no STUDIO.INF, so it is not started here
# (test_studio_hatari.py runs it); STPROBE has its own case in test_stprobe_hatari.sh. This is not the DevOps
# firmware: GEMDRIVE's trap hook and the runner's own stack depth are not modelled. The first trap a program makes
# (Super(0) in crt0.S) still runs on the shared stack; that cannot be avoided from the program's side.
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
home=${ATARI_HOME:-$HOME/atari-st}
work=${1:-$home/build/sstack-test}
shift || true
progs=("$@")
[ ${#progs[@]} -eq 0 ] && progs=(stimage stwrite runargs postmort boardprb reserve top4mb)
tos100=${TOS100:-$home/roms/tos100-own-1040st-20261025.img}
for t in hatari m68k-linux-gnu-gcc m68k-linux-gnu-ld m68k-linux-gnu-objcopy m68k-linux-gnu-nm; do
  command -v "$t" >/dev/null || { echo "FAIL missing $t"; exit 2; }
done
[ -f "$tos100" ] || { echo "FAIL no TOS 1.00 image at $tos100 (set TOS100 or ATARI_HOME)"; exit 2; }
marker="$work/.sstack-test-work"
if [ -e "$work" ] && [ ! -e "$marker" ] && [ -n "$(ls -A "$work" 2>/dev/null)" ]; then
  echo "FAIL $work is not empty and has no .sstack-test-work marker: this test only clears a folder it made"
  exit 2
fi
rm -rf "$work"
mkdir -p "$work/home" "$work/tools"
: > "$marker"
bash "$here/build.sh" "$work/tools" "${progs[@]}" > "$work/build.log" 2>&1 || { echo "FAIL build (see $work/build.log)"; exit 2; }

declare -A FILE=([stimage]=STIMAGE.TOS [stwrite]=STWRITE.TOS [runargs]=RUNARGS.TOS [postmort]=POSTMORT.TOS
  [boardprb]=BOARDPRB.TOS [reserve]=RESERVE.PRG [top4mb]=TOP4MB.PRG)
declare -A CMD=([stimage]='C:\NONE\OUT.ST quiet' [stwrite]='C:\NONE\IN.ST quiet' [runargs]='' [postmort]='C:\NONE\PM.TXT quiet'
  [boardprb]='C:\NONE\ROM.IMG' [reserve]='' [top4mb]='')

pass=0
fail=0
for p in "${progs[@]}"; do
  name=${FILE[$p]:-}
  [ -n "$name" ] || { echo "FAIL $p: not a program this test knows"; fail=$((fail + 1)); continue; }
  cart="$work/cart-$p"
  m68k-linux-gnu-gcc -m68000 "-DPRG=\"$work/tools/$name\"" "-DCMDLINE=\"${CMD[$p]//\\/\\\\}\"" -c "$here/supcart.S" -o "$cart.o" \
    && m68k-linux-gnu-ld -Ttext=0xFA0000 -e init -o "$cart.elf" "$cart.o" \
    && m68k-linux-gnu-objcopy -O binary "$cart.elf" "$cart.img" || { echo "FAIL $p: cannot build the test cartridge"; fail=$((fail + 1)); continue; }
  truncate -s 131072 "$cart.img"
  ini="$work/$p.ini"
  printf 'b VBL > 6000 :once :file %s\n' "$work/$p-stop.ini" > "$ini"
  printf 'savebin %s $380 $6c\nquit 0\n' "$work/$p-crash.bin" > "$work/$p-stop.ini"
  for s in before_exec back; do
    addr=$(m68k-linux-gnu-nm "$cart.elf" | awk -v s="$s" '$3 == s { print substr($1, 3) }')
    # the 68000 ignores an address's top byte, and TOS jumps to the init routine with the header's flag byte in it
    printf 'b pc & $ffffff = $%s :trace :file %s\n' "$addr" "$work/$p-$s.ini" >> "$ini"
    printf 'r\nsavebin %s $4000 $1000\n' "$work/$p-$s.bin" > "$work/$p-$s.ini"
  done
  HOME="$work/home" SDL_VIDEODRIVER=dummy SDL_AUDIODRIVER=dummy timeout 300 hatari \
    --tos "$tos100" --machine st --memsize 1 --monitor rgb --cartridge "$cart.img" \
    --fast-forward on --fastfdc on --fast-boot on --sound off --statusbar off \
    --log-file "$work/$p.log" --log-level info --parse "$ini" < /dev/null > "$work/$p.out" 2>&1
  rc=$?
  if /usr/bin/python3 -I - "$work" "$p" "$rc" <<'EOF'
import os, re, sys
work, p, rc = sys.argv[1], sys.argv[2], int(sys.argv[3])
BOOT_STACK_TOP, DUMP_BASE = 0x4DB8, 0x4000
def read(name):
    try:
        return open(os.path.join(work, name), "rb").read()
    except OSError:
        return None
before, back, rec = read(f"{p}-before_exec.bin"), read(f"{p}-back.bin"), read(f"{p}-crash.bin") or b""
sps = re.findall(r"\bA7 ([0-9A-F]{8})", (read(f"{p}.out") or b"").decode("latin-1"))
problems = []
if rc != 0:
    problems.append(f"hatari exited {rc}")
if before is None or not sps:
    problems.append("the cartridge never started the program")
elif back is None:
    problems.append("the program did not return to the cartridge")
else:
    # the caller's frames: from its 16 bytes of Pexec arguments up to the top, less the top 8 bytes that TOS
    # itself reuses at every program start (the first instruction's interrupt frame and one saved word)
    lo, hi = int(sps[0], 16) + 16, BOOT_STACK_TOP - 8
    changed = [a for a in range(lo, hi) if before[a - DUMP_BASE] != back[a - DUMP_BASE]]
    if not DUMP_BASE < lo < hi:
        problems.append(f"the cartridge's stack pointer ${sps[0]} is not on TOS 1.00's boot stack")
    elif changed:
        problems.append(f"{len(changed)} bytes of the caller's stack changed (${changed[0]:04X} to ${changed[-1]:04X}, "
                        f"watched ${lo:04X} to ${hi - 1:04X})")
if len(rec) != 0x6c:
    problems.append("no dump of the crash record at $380")
elif rec[:4] == b"\x12\x34\x56\x78":
    problems.append(f"TOS recorded a crash: exception {rec[0x44]}")
print(f"FAIL {p}: " + "; ".join(problems) if problems else f"PASS {p}: returned, caller's stack unchanged, no crash record")
sys.exit(1 if problems else 0)
EOF
  then pass=$((pass + 1)); else fail=$((fail + 1)); fi
done
echo "sstack hatari tests: $pass pass, $fail fail"
[ "$fail" -eq 0 ]
