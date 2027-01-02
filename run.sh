#!/usr/bin/env bash
# Run the fio HDD suite against a raw device. DESTRUCTIVE.
# Usage: ./run.sh /dev/sdX [suite|smr|sweep-read|sweep-write]   (default: suite)
set -euo pipefail

DEV=${1:?usage: $0 /dev/sdX [suite|smr|sweep-read|sweep-write]}
MODE=${2:-suite}
HERE=$(cd "$(dirname "$0")" && pwd)

command -v fio >/dev/null || { echo "fio not installed" >&2; exit 1; }
[[ -b $DEV ]] || { echo "$DEV is not a block device" >&2; exit 1; }
[[ $EUID -eq 0 ]] || { echo "run as root" >&2; exit 1; }

REAL=$(readlink -f "$DEV")
if lsblk -nr -o MOUNTPOINT "$REAL" | grep -q .; then
  echo "refusing: $REAL (or a partition) is mounted" >&2; exit 1
fi

# sudo's env_reset strips TMUX/STY, so also walk the parent process chain
# looking for a tmux or screen server.
in_multiplexer() {
  [[ -n ${TMUX:-} || -n ${STY:-} ]] && return 0
  local pid=$$ comm
  while [[ $pid -gt 1 ]]; do
    comm=$(<"/proc/$pid/comm") 2>/dev/null || return 1
    case $comm in
      tmux*|screen|SCREEN) return 0 ;;
    esac
    pid=$(awk '/^PPid:/ {print $2}' "/proc/$pid/status" 2>/dev/null)
    [[ -n $pid ]] || return 1
  done
  return 1
}

if ! in_multiplexer; then
  cat >&2 <<EOF
WARNING: not running inside tmux or screen.
If your SSH session drops, fio is killed mid-run (sweeps take 12-20 hours).
Suggested:
  tmux new -s fio
  sudo $0 $DEV $MODE
  # detach: Ctrl-b d    reattach: tmux attach -t fio
EOF
  read -r -p "Continue anyway? [y/N] " go
  [[ $go == [yY] ]] || { echo "aborted"; exit 1; }
fi

echo "Target:"; lsblk -o NAME,SIZE,MODEL,SERIAL,ROTA "$REAL"
echo "ALL DATA ON $REAL WILL BE DESTROYED."
read -r -p "Type the device path ($REAL) to continue: " ans
[[ $ans == "$REAL" ]] || { echo "aborted"; exit 1; }

OUT="$HERE/results/$(date +%Y%m%d-%H%M%S)-$(basename "$REAL")-$MODE"
mkdir -p "$OUT"
cd "$OUT"
export DEV=$REAL

smartctl -x "$REAL" > smart_before.txt || true
hdparm -I "$REAL" > hdparm.txt 2>&1 || true
echo "scheduler: $(cat /sys/block/$(basename "$REAL")/queue/scheduler)" > env.txt
uname -r >> env.txt; fio --version >> env.txt

case $MODE in
  suite)       fio "$HERE/hdd8tb.fio" --output-format=json+ --output=results.json ;;
  smr)         fio "$HERE/smr.fio"    --output-format=json+ --output=results.json ;;
  sweep-read)  fio --section=sweep-read  "$HERE/sweep.fio" --output-format=json+ --output=results.json ;;
  sweep-write) fio --section=sweep-write "$HERE/sweep.fio" --output-format=json+ --output=results.json ;;
  *) echo "unknown mode $MODE" >&2; exit 1 ;;
esac

smartctl -x "$REAL" > smart_after.txt || true
dmesg | grep -iE "$(basename "$REAL")|I/O error" > dmesg.txt || true

echo; echo "== SMART diff (non-volatile changes) =="
diff <(grep -vE 'Power_On|Temperature|Airflow|Hours|Current_Pending_Sector.*-$' smart_before.txt) \
     <(grep -vE 'Power_On|Temperature|Airflow|Hours|Current_Pending_Sector.*-$' smart_after.txt) || true
echo; echo "== kernel I/O errors =="; cat dmesg.txt
echo; echo "Results in $OUT"
