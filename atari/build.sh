#!/bin/bash
# Build the Atari-side tools with Fedora's m68k cross toolchain.
#   build.sh [OUTDIR [PROGRAM...]]   default OUTDIR $ATARI_HOME/tools (ATARI_HOME defaults to ~/atari-st),
#                                    default programs stwrite runargs gdbugs
# Builds STIMAGE.TOS (floppy A: -> image file), STWRITE.TOS (image file ->
# floppy A:), RUNARGS.TOS (test helper: starts a program with a command line
# read from a file, since Hatari's --auto cannot pass one) and GDBUGS.TOS (test
# helper: starts a program with the GEMDOS calls DevOps GEMDRIVE v1.1.0 gets wrong
# refused). Named explicitly it also builds STUDIO.PRG (studio), POSTMORT.TOS
# (postmort), BOARDPRB.TOS (boardprb), RESERVE.PRG (reserve), TOP4MB.PRG (top4mb),
# STPROBE.TOS (stprobe), RCCHECK.TOS (rccheck), REMOTE.ACC (remote: the ST computer-use desk accessory, own start
# code acc_crt0.S and AES stubs aes.S), GEMCTL.ACC (gemctl: the C: mailbox variant for Drives + GEM Control),
# and GDSHIM.PRG (gdshim: test helper, GDBUGS's refusals kept resident from
# an AUTO folder) and KEYTEST.PRG (keytest: test helper, a GEM program that logs keys and
# clicks to D:\KEYTEST.TXT; Hatari only, never installed on the card) and DLIST.TOS (dlist: test helper of the
# emulated cartridge, lists D:\*.* and makes more GEMDRIVE calls into D:\LIST.TXT; Hatari only, never on the card).
# Needs: dnf install gcc-m68k-linux-gnu binutils-m68k-linux-gnu
# Proves position independence by linking each program at two bases and
# comparing the binaries, and refuses a build that needs a GOT.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
out=${1:-${ATARI_HOME:-$HOME/atari-st}/tools}
obj="$out/obj"
mkdir -p "$obj"

CC=m68k-linux-gnu-gcc
LD=m68k-linux-gnu-ld
OBJCOPY=m68k-linux-gnu-objcopy
NM=m68k-linux-gnu-nm
READELF=m68k-linux-gnu-readelf
for t in $CC $LD $OBJCOPY $NM $READELF; do
  command -v "$t" >/dev/null || { echo "missing $t: dnf install gcc-m68k-linux-gnu binutils-m68k-linux-gnu" >&2; exit 1; }
done

CFLAGS="-m68000 -mpcrel -Os -ffreestanding -fno-builtin -fno-common -fno-tree-loop-distribute-patterns \
  -fomit-frame-pointer -fno-asynchronous-unwind-tables -fno-stack-protector -Wall -Wextra"

$CC $CFLAGS -c "$here/crt0.S" -o "$obj/crt0.o"

# TOS traps may change d0-d2/a0-a2 (the Atari calling convention), but GCC's m68k convention expects
# d2/a2 to survive a call, and the stubs in crt0.S do not save them. Every program is compiled to treat
# d2/a2 as scratch (TOS 1.00's Iorec loads a2, and STPROBE then jumped through the clobbered a2, seen in
# Hatari 2026-11-23).
TRAP_SAFE="-fcall-used-d2 -fcall-used-a2"
# Every program also starts by moving its supervisor stack into its own bss (crt0.S): TOS 1.00 hands each
# program the top of its boot stack, which a caller inside TOS's boot (the DevOps runner) is still using.
# test_sstack_hatari.sh checks that for each program, test_stprobe_hatari.sh for STPROBE.

# build_one SRC NAME [START [STUBS]]: SRC.c linked after the start code START.S (default crt0, which stimage.ld
# puts first: any name ending in crt0) and before the stub file STUBS.S (default SRC_sys, linked when it exists).
build_one() {
  local src=$1 name=$2 start=${3:-crt0} stubs=${4:-${1}_sys} extra=() cflags="$CFLAGS $TRAP_SAFE"
  # REMOTE.ACC and GEMCTL.ACC compile remote.c with different options.
  local artifact
  artifact="$obj/$(printf '%s' "${name%%.*}" | tr 'A-Z' 'a-z')"
  local crt0="$obj/$start.o"
  [ "$start" = crt0 ] || $CC $CFLAGS -c "$here/$start.S" -o "$crt0"
  $CC $cflags "${@:5}" -c "$here/$src.c" -o "$artifact.o"
  if $READELF -r "$artifact.o" | grep -q "R_68K_GOT"; then
    echo "$artifact.o needs a GOT; -mpcrel did not take" >&2
    exit 1
  fi
  # a program with its own stubs links them after its C code
  if [ -f "$here/$stubs.S" ]; then
    $CC $CFLAGS -c "$here/$stubs.S" -o "$obj/$stubs.o"
    extra=("$obj/$stubs.o")
  fi
  $LD -T "$here/stimage.ld" -o "$artifact.elf" "$crt0" "$artifact.o" "${extra[@]}"
  $LD -T "$here/stimage.ld" --defsym=_base=0x20000 -o "${artifact}2.elf" "$crt0" "$artifact.o" "${extra[@]}"
  $OBJCOPY -O binary "$artifact.elf" "$artifact.bin"
  $OBJCOPY -O binary "${artifact}2.elf" "${artifact}2.bin"
  if ! cmp -s "$artifact.bin" "${artifact}2.bin"; then
    echo "$src: binary differs between load addresses: not position independent" >&2
    cmp "$artifact.bin" "${artifact}2.bin" || true
    exit 1
  fi
  /usr/bin/python3 -I "$here/mkprg.py" "$artifact.elf" "$artifact.bin" "$out/$name" "$NM"
  base64 -w0 "$out/$name" > "$out/$name.b64"
  echo "ok: $out/$name ($(stat -c %s "$out/$name") bytes), position independent, no GOT"
}

# STIMAGE.TOS is only rebuilt when named: the copy on the card (3,280 bytes,
# built 2026-10-24) is the one proven on the real 1040ST, sidecart.py re-uploads
# the tool whenever its size differs, and a rebuild from today's sources (own
# supervisor stack, output written to a temporary name and renamed) is a different
# binary that has only been tested in Hatari.
progs=("${@:2}")
[ ${#progs[@]} -eq 0 ] && progs=(stwrite runargs gdbugs)
for p in "${progs[@]}"; do
  case "$p" in
    stimage) build_one stimage STIMAGE.TOS ;;
    stwrite) build_one stwrite STWRITE.TOS ;;
    runargs) build_one runargs RUNARGS.TOS ;;
    gdbugs) build_one gdbugs GDBUGS.TOS ;;
    studio) build_one studio STUDIO.PRG ;;
    postmort) build_one postmort POSTMORT.TOS ;;
    boardprb) build_one boardprb BOARDPRB.TOS ;;
    reserve) build_one reserve RESERVE.PRG ;;
    top4mb) build_one top4mb TOP4MB.PRG ;;
    stprobe) build_one stprobe STPROBE.TOS ;;
    rccheck) build_one rccheck RCCHECK.TOS ;;
    remote) build_one remote REMOTE.ACC acc_crt0 aes ;;
    gemctl) build_one remote GEMCTL.ACC acc_crt0 aes '-DREMOTE_ROOT="C:\\REMOTE\\"' -DREMOTE_LIVE_SCREEN ;;
    gdshim) build_one gdshim GDSHIM.PRG crt0 gdbugs_sys ;;
    keytest) build_one keytest KEYTEST.PRG ;;
    dlist) build_one dlist DLIST.TOS ;;
    *) echo "unknown program $p (stimage, stwrite, runargs, gdbugs, studio, postmort, boardprb, reserve, top4mb, stprobe, rccheck, remote, gemctl, gdshim, keytest, dlist)" >&2; exit 2 ;;
  esac
done
