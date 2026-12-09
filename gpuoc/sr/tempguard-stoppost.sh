#!/bin/sh
# tempguard-stoppost.sh (2026-12-03; root; ExecStopPost of tempguard.service, review 1 important 3):
# however tempguard ends (time, signal, SIGKILL, a trip), the four llama units are stopped, so no load goes on without the guard.
# They are not masked here (only a trip masks them); start them again by hand when a new guard runs, or restore the stock form.
U4="llama-server llama-server-fn llama-server-tp llama-server-pg"
timeout 4 /usr/local/sbin/hbm-raise 2>/dev/null   # 12-08 stopsafe: the parked HBM up before the kill frees the VRAM
systemctl kill -s KILL $U4 2>/dev/null; systemctl stop $U4
# 2026-12-04 v4 (reviews of v3 important 2 and v4 important 1): guards killed while throttled leave
# /run/tempguard.throttled.<pid>.  Release both cards' SM locks once those guards are gone, unless a live guard is throttled; move away
# a park hold that names a gone guard ("tempguard <pid>").  A pid is a live guard only when its cmdline has tempguard.sh, or (2026-12-08,
# for the guard v6) tempguard.py.
live() { [ -n "$1" ] && kill -0 "$1" 2>/dev/null && tr '\0' ' ' < /proc/$1/cmdline 2>/dev/null | grep -qE 'tempguard\.(sh|py)'; }
n=0; busy=0
for f in /run/tempguard.throttled.*; do [ -e "$f" ] || continue; case "$f" in *.old) continue ;; esac
  if live "${f##*.}"; then busy=1; else n=$((n + 1)); mv -f "$f" "$f.old"; fi
done
if [ "$n" -gt 0 ] && [ "$busy" = 0 ]; then
  for b in 00000000:23:00.0 00000000:2D:00.0; do timeout -k 1 5 nvidia-smi -i $b -rgc > /dev/null 2>&1 || logger -t tempguard-stoppost -p daemon.crit -- "nvidia-smi -rgc failed on $b (a throttle lock may stay)"; done
  logger -t tempguard-stoppost -- "released the throttle of $n gone guard(s)"
elif [ "$n" -gt 0 ]; then logger -t tempguard-stoppost -- "$n gone guard marker(s); a live guard is throttled, no -rgc"; fi
ph=$(cat /run/v100-park.hold 2>/dev/null)
case "$ph" in "tempguard "*) live "${ph#tempguard }" || mv -f /run/v100-park.hold /run/v100-park.hold.stale ;; esac
logger -t tempguard-stoppost "llama units stopped (result=$SERVICE_RESULT exit=$EXIT_CODE/$EXIT_STATUS tripped=$(cat /run/tempguard.tripped 2>/dev/null))"
exit 0
