#!/bin/bash
# Build the Atari-side tools with Fedora's m68k cross toolchain.
#   build.sh [OUTDIR [PROGRAM...]]   default OUTDIR $ATARI_HOME/tools (ATARI_HOME defaults to ~/atari-st),
#                                    default programs stwrite runargs
# Builds STIMAGE.TOS (floppy A: -> image file), STWRITE.TOS (image file ->
# floppy A:) and RUNARGS.TOS (test helper: starts a program with a command line
# read from a file, since Hatari's --auto cannot pass one). Named explicitly it
# also builds STUDIO.PRG (studio), POSTMORT.TOS (postmort), BOARDPRB.TOS
# (boardprb), RESERVE.PRG (reserve), TOP4MB.PRG (top4mb) and STPROBE.TOS (stprobe).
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
# d2/a2 to survive a call, and the stubs in crt0.S do not save them. A program named here is compiled
# to treat d2/a2 as scratch. STPROBE needs it: TOS 1.00's Iorec loads a2, and the probe then jumped
# through the clobbered a2 (seen in Hatari, 2026-11-23). The older programs are left as built and
# proven; they carry the same latent risk.
trap_safe=" stprobe "

# A program named here starts by moving its supervisor stack into its own bss (crt0.S, OWN_SSTACK): TOS 1.00
# hands every program the top of its boot stack, which a caller inside TOS's boot (the DevOps runner) is still
# using. It links its own build of crt0; the other programs keep the plain one and stay byte-identical.
own_sstack=" stprobe "
$CC $CFLAGS -DOWN_SSTACK -c "$here/crt0.S" -o "$obj/own_sstack_crt0.o"

build_one() {
  local src=$1 name=$2 extra=() cflags=$CFLAGS crt0="$obj/crt0.o"
  [[ "$own_sstack" == *" $src "* ]] && crt0="$obj/own_sstack_crt0.o"
  [[ "$trap_safe" == *" $src "* ]] && cflags="$CFLAGS -fcall-used-d2 -fcall-used-a2"
  $CC $cflags -c "$here/$src.c" -o "$obj/$src.o"
  if $READELF -r "$obj/$src.o" | grep -q "R_68K_GOT"; then
    echo "$src.o needs a GOT; -mpcrel did not take" >&2
    exit 1
  fi
  # a program with its own stubs (<src>_sys.S) links them after crt0, so other programs stay byte-identical
  if [ -f "$here/${src}_sys.S" ]; then
    $CC $CFLAGS -c "$here/${src}_sys.S" -o "$obj/${src}_sys.o"
    extra=("$obj/${src}_sys.o")
  fi
  $LD -T "$here/stimage.ld" -o "$obj/$src.elf" "$crt0" "$obj/$src.o" "${extra[@]}"
  $LD -T "$here/stimage.ld" --defsym=_base=0x20000 -o "$obj/${src}2.elf" "$crt0" "$obj/$src.o" "${extra[@]}"
  $OBJCOPY -O binary "$obj/$src.elf" "$obj/$src.bin"
  $OBJCOPY -O binary "$obj/${src}2.elf" "$obj/${src}2.bin"
  if ! cmp -s "$obj/$src.bin" "$obj/${src}2.bin"; then
    echo "$src: binary differs between load addresses: not position independent" >&2
    cmp "$obj/$src.bin" "$obj/${src}2.bin" || true
    exit 1
  fi
  /usr/bin/python3 -I "$here/mkprg.py" "$obj/$src.elf" "$obj/$src.bin" "$out/$name" "$NM"
  base64 -w0 "$out/$name" > "$out/$name.b64"
  echo "ok: $out/$name ($(stat -c %s "$out/$name") bytes), position independent, no GOT"
}

# STIMAGE.TOS is only rebuilt when named: the copy on the card (3,280 bytes,
# built 2026-10-24) is the one proven on the real 1040ST, sidecart.py re-uploads
# the tool whenever its size differs, and a rebuild from today's crt0.S is a
# different (larger) binary that has only been tested in Hatari.
progs=("${@:2}")
[ ${#progs[@]} -eq 0 ] && progs=(stwrite runargs)
for p in "${progs[@]}"; do
  case "$p" in
    stimage) build_one stimage STIMAGE.TOS ;;
    stwrite) build_one stwrite STWRITE.TOS ;;
    runargs) build_one runargs RUNARGS.TOS ;;
    studio) build_one studio STUDIO.PRG ;;
    postmort) build_one postmort POSTMORT.TOS ;;
    boardprb) build_one boardprb BOARDPRB.TOS ;;
    reserve) build_one reserve RESERVE.PRG ;;
    top4mb) build_one top4mb TOP4MB.PRG ;;
    stprobe) build_one stprobe STPROBE.TOS ;;
    *) echo "unknown program $p (stimage, stwrite, runargs, studio, postmort, boardprb, reserve, top4mb, stprobe)" >&2; exit 2 ;;
  esac
done
