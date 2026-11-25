#!/bin/bash
# Run STIMAGE.TOS inside Hatari (its bundled EmuTOS, GEMDOS drive C: on a host folder) against generated .ST disks
# and check every dump. RUNARGS.TOS starts STIMAGE with an output path and leaves STIMAGE's exit code in RUNARGS.RC;
# the test then quits Hatari through its command fifo.
#   test_hatari.sh [WORKDIR] [STIMAGE.TOS]   default WORKDIR $ATARI_HOME/build/hatari-test,
#                                            STIMAGE.TOS $ATARI_HOME/tools/STIMAGE.TOS
# Needs: hatari and /usr/share/hatari/tos.img (Hatari's EmuTOS), STIMAGE.TOS and RUNARGS.TOS in one folder
# (atari/build.sh DIR stimage runargs builds both; nothing here builds them). No ROM image of a real TOS is needed.
#
# Cases: three geometries (80x2x9, 82x2x10, 80x1x9, the last over an earlier STIMAGE.ST): STIMAGE must exit 0,
# Hatari must end when told to (not by its timeout or a crash), the dump must equal the disk, and no temporary
# file may be left. abort: an earlier
# STIMAGE.ST is on C:, ESC is pressed while the disk is read; STIMAGE must exit 5 and leave the earlier file
# exactly as it was, with no temporary file left.
#
# Gaps / not covered: Hatari's floppy model reads every sector it is asked for, so bad media, retries and a real
# WD1772 are not exercised; GEMDRIVE (DevOps's card drive) is not modelled, Hatari's GEMDOS drive stands in.
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
work=${1:-${ATARI_HOME:-$HOME/atari-st}/build/hatari-test}
tos=${2:-${ATARI_HOME:-$HOME/atari-st}/tools/STIMAGE.TOS}
runargs="$(dirname "$tos")/RUNARGS.TOS"
emutos=/usr/share/hatari/tos.img
for f in "$tos" "$runargs" "$emutos"; do
  [ -f "$f" ] || { echo "FAIL missing $f (atari/build.sh $(dirname "$tos") stimage runargs builds the tools)"; exit 2; }
done
command -v hatari >/dev/null || { echo "FAIL hatari is not installed"; exit 2; }
mkdir -p "$work/home"
pass=0
fail=0

# hatari_case TAG IMAGE ABORT: start STIMAGE through RUNARGS, press ESC once the dump has begun when ABORT is 1,
# quit Hatari once RUNARGS.RC is written. Sets rc (STIMAGE's exit code or "none") and ended (how Hatari ended).
hatari_case() {
  local tag=$1 img=$2 abort=$3 hd="$work/hd-$1" fifo="$work/fifo-$$-$1" pid t0 sent=0
  cp "$tos" "$hd/STIMAGE.TOS"
  cp "$runargs" "$hd/RUNARGS.TOS"
  printf 'C:\\STIMAGE.TOS\r\nC:\\STIMAGE.ST\r\n' > "$hd/RUNARGS.TXT"
  rm -f "$fifo"
  HOME="$work/home" SDL_VIDEODRIVER=dummy SDL_AUDIODRIVER=dummy timeout 300 hatari \
    --tos "$emutos" --machine st --memsize 1 --monitor rgb --tos-res med \
    --disk-a "$img" --harddrive "$hd" --auto 'C:\RUNARGS.TOS' \
    --fast-forward on --fastfdc on --fast-boot on --sound off --statusbar off --confirm-quit off --cmd-fifo "$fifo" \
    --log-file "$work/hatari-$tag.log" --log-level info > "$work/hatari-$tag.out" 2>&1 &
  pid=$!
  t0=$SECONDS
  while kill -0 "$pid" 2>/dev/null && [ $((SECONDS - t0)) -lt 240 ] && [ ! -s "$hd/RUNARGS.RC" ]; do
    if [ "$abort" = 1 ] && [ "$sent" = 0 ] && { [ -e "$hd/STIMAGE.TMP" ] || ! cmp -s "$hd/STIMAGE.ST" "$work/old-$tag.st"; }; then
      timeout 5 bash -c 'printf "hatari-event keypress 0x01\n" > "$1"' _ "$fifo" && sent=1   # ST scancode 1: ESC
    fi
    sleep 0.1
  done
  sleep 0.5
  if kill -0 "$pid" 2>/dev/null; then
    timeout 5 bash -c 'printf "hatari-shortcut quit\n" > "$1"' _ "$fifo"
    for _ in $(seq 1 100); do kill -0 "$pid" 2>/dev/null || break; sleep 0.2; done
    if kill -0 "$pid" 2>/dev/null; then kill "$pid"; ended="killed after quit did not work"; else ended="quit"; fi
  else
    ended="ended by itself before the quit"
  fi
  wait "$pid"
  hrc=$?
  [ "$ended" = quit ] && [ "$hrc" -ne 0 ] && ended="quit, exit $hrc"
  rm -f "$fifo"
  rc=$(tr -dc '0-9-' < "$hd/RUNARGS.RC" 2>/dev/null)
  rc=${rc:-none}
}

for spec in "80 2 9" "82 2 10" "80 1 9"; do
  set -- $spec
  tag="${1}x${2}x${3}"
  hd="$work/hd-$tag"
  rm -rf "$hd"
  mkdir -p "$hd"
  img="$work/disk-$tag.st"
  /usr/bin/python3 -I "$here/mkdisk.py" "$img" --cyls "$1" --sides "$2" --spt "$3" --pattern || exit 2
  # one case replaces an earlier dump of the same name, as re-imaging a disk does
  [ "$tag" = 80x1x9 ] && printf 'an earlier dump
' > "$hd/STIMAGE.ST"
  hatari_case "$tag" "$img" 0
  problems=()
  [ "$ended" = quit ] || problems+=("hatari $ended")
  [ "$rc" = 0 ] || problems+=("STIMAGE exit $rc")
  [ -f "$hd/STIMAGE.ST" ] && cmp -s "$img" "$hd/STIMAGE.ST" || problems+=("dump differs from the disk")
  [ -e "$hd/STIMAGE.TMP" ] && problems+=("temporary STIMAGE.TMP left")
  if [ ${#problems[@]} -eq 0 ]; then
    echo "PASS $tag: $(stat -c %s "$img") bytes identical, STIMAGE exit 0"
    pass=$((pass + 1))
  else
    echo "FAIL $tag: $(IFS=';'; echo "${problems[*]}")"
    ls -l "$hd" 2>/dev/null
    tail -5 "$work/hatari-$tag.out"
    fail=$((fail + 1))
  fi
done

tag=abort
hd="$work/hd-$tag"
rm -rf "$hd"
mkdir -p "$hd"
img="$work/disk-$tag.st"
/usr/bin/python3 -I "$here/mkdisk.py" "$img" --cyls 80 --sides 2 --spt 9 --pattern >/dev/null || exit 2
printf 'an earlier image that must survive an aborted dump\n' > "$work/old-$tag.st"
cp "$work/old-$tag.st" "$hd/STIMAGE.ST"
hatari_case "$tag" "$img" 1
problems=()
[ "$ended" = quit ] || problems+=("hatari $ended")
[ "$rc" = 5 ] || problems+=("STIMAGE exit $rc, want 5 (aborted)")
cmp -s "$work/old-$tag.st" "$hd/STIMAGE.ST" || problems+=("the earlier STIMAGE.ST was changed ($(stat -c %s "$hd/STIMAGE.ST" 2>/dev/null || echo no) bytes now)")
[ -e "$hd/STIMAGE.TMP" ] && problems+=("temporary STIMAGE.TMP left")
if [ ${#problems[@]} -eq 0 ]; then
  echo "PASS $tag: ESC during the dump, exit 5, the earlier STIMAGE.ST unchanged"
  pass=$((pass + 1))
else
  echo "FAIL $tag: $(IFS=';'; echo "${problems[*]}")"
  fail=$((fail + 1))
fi
echo "hatari tests: $pass pass, $fail fail"
[ "$fail" -eq 0 ]
