#!/bin/bash
# Run STIMAGE.TOS inside Hatari (EmuTOS, GEMDOS drive C: on a host folder)
# against generated .ST disks of several geometries and compare every dump
# with its source image byte for byte.
#   test_hatari.sh [WORKDIR] [STIMAGE.TOS]
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
work=${1:-${ATARI_HOME:-$HOME/atari-st}/build/hatari-test}
tos=${2:-${ATARI_HOME:-$HOME/atari-st}/tools/STIMAGE.TOS}
mkdir -p "$work/home"
pass=0
fail=0
for spec in "80 2 9" "82 2 10" "80 1 9"; do
  set -- $spec
  tag="${1}x${2}x${3}"
  hd="$work/hd-$tag"
  rm -rf "$hd"
  mkdir -p "$hd"
  cp "$tos" "$hd/STIMAGE.TOS"
  img="$work/disk-$tag.st"
  /usr/bin/python3 -I "$here/mkdisk.py" "$img" --cyls "$1" --sides "$2" --spt "$3" --pattern || exit 2
  HOME="$work/home" SDL_VIDEODRIVER=dummy SDL_AUDIODRIVER=dummy timeout 300 hatari \
    --tos /usr/share/hatari/tos.img --machine st --memsize 1 --monitor rgb --tos-res med \
    --disk-a "$img" --harddrive "$hd" --auto 'C:\STIMAGE.TOS' \
    --fast-forward on --fastfdc on --fast-boot on --sound off --statusbar off --run-vbls 4000 \
    --log-file "$work/hatari-$tag.log" --log-level info > "$work/hatari-$tag.out" 2>&1
  rc=$?
  if [ -f "$hd/STIMAGE.ST" ] && cmp -s "$img" "$hd/STIMAGE.ST"; then
    echo "PASS $tag: $(stat -c %s "$img") bytes identical (hatari rc=$rc)"
    pass=$((pass + 1))
  else
    echo "FAIL $tag (hatari rc=$rc)"
    ls -l "$hd" 2>/dev/null
    [ -f "$hd/STIMAGE.ST" ] && cmp "$img" "$hd/STIMAGE.ST" | head -3
    tail -5 "$work/hatari-$tag.out"
    fail=$((fail + 1))
  fi
done
echo "hatari tests: $pass pass, $fail fail"
[ "$fail" -eq 0 ]
