#!/bin/bash
# tempguard.sh [limit] [hours]  v4 (2026-12-04 14:0x; root): the temperature / Xid / ECC guard of the gpuoc form.
# v1 2026-12-03, gpuoc-guard 2026-12-04, ECC 2026-12-04, after-trip record 12:08, v4 14:0x.
# The limits: GPU and HBM may not stay at >= 75 C for an hour; at 80 C the clocks go down at once; and a card that is
# hot for the season is abnormal, so there is also a line relative to the room.
# Launch (refuses outside tempguard.service / gpuoc-guard.service; the four llama units are stopped however it ends, by tempguard-stoppost.sh):
#   systemd-run --unit=tempguard --collect -p RuntimeMaxSec=<hours*3600+2000> -p TimeoutStopSec=1900 [-E TG_...=...] \
#     -p 'ExecStopPost=/bin/sh /opt/gpuoc/sr/tempguard-stoppost.sh' bash /opt/gpuoc/sr/tempguard.sh 83 3
#   gpuoc-guard.service: `tempguard.sh 83 0` (hours 0 = no end, only there; started by gpuocboot.sh before the routers).
# Every ~0.5 s one nvidia-smi read (background, 0.5 s budget; a read still running counts as failed) of both working cards' GPU / HBM
# temperatures and SM clocks.  The room reference AMB = the idle 750 Ti (25:00.0) temperature, read in the background every 10 s (not in
# the main read); outside 5..40 C or unreadable -> SYSTIN - 10; none -> the room line is off (each change of the source is logged + warning).
# V = the hottest of the four readings, VS = the median of the last 3 V (one-read sensor jumps do not decide: 12-04 13:39 the PG500 HBM read
# swung 54 <-> 60..62 C every 0.1-0.6 s and the old rate rule stopped a normal load).  Decisions on VS:
#   VS >= limit (default 83 = GPU Max Operating Temp, 50..85)                  -> trip why=limit (the fail-safe; the throttle failed)
#   VS >= TG_THROTTLE (80), or VS > AMB + TG_RISE (50; 12-04 soak max rise 43), or >= TG_HOT for TG_HOT_MAX_SEC/2,
#   or a rise of >= 2 C within ~1 s at >= TG_HOT                                -> throttle: `nvidia-smi -lgc CAP,CAP` (TG_CAP_MHZ 900) on
#      both cards in parallel + /run/v100-park.hold (content "tempguard <pid>"; v100-phase then never parks / unparks) + the marker
#      /run/tempguard.throttled.<pid> (one per guard).  While throttled, a card whose SM reads > CAP+15 on 2 reads in a row is re-locked
#      (after a failed -lgc too); after 5 re-locks in one throttle a crit line and then at most one re-lock per 10 s; VS >= TG_THROTTLE for
#      60 s more while the SM still reads high -> trip why=throttle.
#   released (-rgc on both, our park hold and our marker removed) after TG_RELEASE_SEC (60) s in a row at VS <= TG_RELEASE (72) and
#      <= AMB + RISE - 3; a failed -rgc keeps the throttle and is retried after 10 s.  While another live guard is throttled (its marker),
#      -rgc is not sent (it would undo that guard's lock); only our marker goes.
#   VS >= TG_HOT (75) for TG_HOT_MAX_SEC (3600) s, reset only after TG_HOT_RESET_SEC (60) s in a row below -> trip why=hot
#   VS > AMB + RISE for TG_ENV_SEC (300) s from the start of the excursion (throttled meanwhile; the timer resets only after
#      TG_HOT_RESET_SEC s at <= the line - 3, so time between the line - 3 and the line still counts;
#      one crit line per excursion)                                             -> trip why=env (abnormal for the room)
#   failed reads: a streak longer than (limit-2 - last good VS)/1.7 s (at most 20 s), or one when the last good VS was >= limit-2
#      -> trip why=read (12-08: was 3 in a row = about 1.5 s; it stopped the routers 3 times out of 32 runs, all false, at 27-49 C,
#      read stalls 1.3-6.6 s during model loads; the fastest rise on record is 17 C in 10 s)
#   any Xid line for the two cards (kernel log, every 10 s)                     -> trip why=xid
#   ECC on (/etc/gpuoc/ecc = Enabled): both cards 0,0,No at the start (else why=ecc-start), any change or 3 unreadable reads -> why=ecc
# Trip: SIGKILL the four llama units, stop and mask them --runtime, /run/tempguard.tripped, for gpuoc-guard at once /var/lib/gpuoc/hold;
#   60 s more of readings, then while compute apps outside the units stay (30 min at most) a record every 10 s (they are not killed).
# The clocks are released when the guard ends; a guard killed while throttled leaves /run/tempguard.throttled.<pid>, and
#   tempguard-stoppost.sh / the next start release it (-rgc only when no live guard is throttled; a park hold naming a dead guard goes).
#   A pid counts as a live guard only when its cmdline has tempguard.sh.  The TG_* are for tests.
# Readings go to ~/fbr-test/tempguard-<HHMMSS>.log.csv; a line per minute to the log.
# Last line: TEMPGUARD_END why=<limit|hot|env|throttle|read|xid|ecc|ecc-start|time|signal> max=<C> throttles=<n> relocks=<n> [peak_after=...]
LIM=${1:-83}; HRS=${2:-3}
[[ "$LIM" =~ ^[0-9]+$ ]] && [ "$LIM" -ge 50 ] && [ "$LIM" -le 85 ] && [[ "$HRS" =~ ^[0-9]+$ ]] && [ "$HRS" -le 8 ] \
  || { echo "TEMPGUARD_FAIL args '$LIM' '$HRS' (limit 50..85, hours 0..8; 0 = no end, only as gpuoc-guard.service)"; exit 2; }
THR=${TG_THROTTLE:-80}; HOT=${TG_HOT:-75}; HOTMAX=${TG_HOT_MAX_SEC:-3600}; HOTRST=${TG_HOT_RESET_SEC:-60}; CAP=${TG_CAP_MHZ:-900}
REL=${TG_RELEASE:-72}; RELSEC=${TG_RELEASE_SEC:-60}; RISE=${TG_RISE:-50}; ENVSEC=${TG_ENV_SEC:-300}
for v in "$THR" "$HOT" "$HOTMAX" "$HOTRST" "$CAP" "$REL" "$RELSEC" "$RISE" "$ENVSEC"; do [[ "$v" =~ ^[1-9][0-9]*$ ]] || { echo "TEMPGUARD_FAIL TG_* not plain positive integers"; exit 2; }; done
[ "$HOT" -ge 40 ] && [ "$HOT" -le "$THR" ] && [ "$THR" -lt "$LIM" ] && [ "$REL" -lt "$HOT" ] && [ "$REL" -le $((THR - 3)) ] \
  && [ "$CAP" -ge 300 ] && [ "$CAP" -le 1400 ] && [ "$HOTMAX" -ge 30 ] && [ "$HOTMAX" -le 7200 ] && [ "$HOTRST" -ge 5 ] && [ "$HOTRST" -le 600 ] \
  && [ "$RELSEC" -ge 5 ] && [ "$RELSEC" -le 600 ] && [ "$RISE" -ge 15 ] && [ "$RISE" -le 70 ] && [ "$ENVSEC" -ge 30 ] && [ "$ENVSEC" -le 3600 ] \
  || { echo "TEMPGUARD_FAIL TG_*: need 40 <= hot $HOT <= throttle $THR < limit $LIM, release $REL < hot and <= throttle-3, cap $CAP 300..1400, hot max $HOTMAX 30..7200, hot reset $HOTRST 5..600, release s $RELSEC 5..600, rise $RISE 15..70, env s $ENVSEC 30..3600"; exit 2; }
grep -qE '/(tempguard|gpuoc-guard)\.service$' /proc/self/cgroup || { echo "TEMPGUARD_FAIL not run as tempguard.service or gpuoc-guard.service (see the header)"; exit 2; }
[ "$HRS" = 0 ] && ! grep -q '/gpuoc-guard\.service$' /proc/self/cgroup && { echo "TEMPGUARD_FAIL hours 0 (no end) only as gpuoc-guard.service"; exit 2; }
systemctl is-active -q v100-fan || { echo "TEMPGUARD_FAIL v100-fan not active"; exit 2; }
for f in /run/v100-fan.mode /run/v100-fan2.mode; do [ -e $f ] && { echo "TEMPGUARD_FAIL $f exists (fans not on their curve)"; exit 2; }; done
[ -e /run/tempguard.tripped ] && mv -f /run/tempguard.tripped /run/tempguard.tripped.old
H=/opt/gpuoc; L=$H/tempguard-$(date +%H%M%S).log; C=$L.csv; R=$L.rd
log() { echo "$(date +%T.%2N) $*" >> "$L"; }
U4="llama-server llama-server-fn llama-server-tp llama-server-pg"
PH=/run/v100-park.hold; TMD=/run; TM=/run/tempguard.throttled.$$; BUSES="00000000:23:00.0 00000000:2D:00.0"
isguard() { [ -n "$1" ] && [ "$1" != "$$" ] && kill -0 "$1" 2>/dev/null && tr '\0' ' ' < /proc/$1/cmdline 2>/dev/null | grep -q 'tempguard\.sh'; }
otherthrottled() { local f; for f in $TMD/tempguard.throttled.*; do [ -e "$f" ] || continue; [ "$f" = "$TM" ] && continue; isguard "${f##*.}" && return 0; done; return 1; }
xidnew() {   # Xid lines for the two cards since epoch $1; prints the count, or "x" when the journal cannot be read
  local o; o=$(timeout -k 1 5 journalctl -k -q --no-pager --since "@$1" 2>/dev/null) || { echo x; return; }
  printf '%s\n' "$o" | grep -ciE "NVRM: Xid \(PCI:0000:(23|2d):00"
}
timeout -k 1 5 journalctl -k -q --no-pager -n 1 > /dev/null 2>&1 || { echo "TEMPGUARD_FAIL kernel journal unreadable"; exit 2; }
ECCW=$(cat /etc/gpuoc/ecc 2>/dev/null | tr -d ' \r\n'); [ "$ECCW" = Enabled ] || ECCW=Disabled
P=; RS=0; V=0; VS=0; V1=; V2=; V3=; MAX=0; LASTV=0; BAD=0; BADT0=0; WHY=; EXTRA=
TON=0; TN=0; RLK=0; RLKT=0; RLKAT=0; RLKSAID=; THS=; RLS=; RGCAT=0; SMBAD=0; HS=; HB=; ES=; EB2=; AMB=; AMBSRC=none; SMV=0; SMP=0; AJ=; AT=0; AF=
EB=; EJ=; ET=0; EBAD=0
eccread() {   # both cards' "bus,corrected,uncorrected,pending" rows on one line; empty when unreadable (not exactly two well-formed rows)
  local o; o=$(timeout -k 1 8 nvidia-smi --id=00000000:23:00.0,00000000:2D:00.0 --query-gpu=pci.bus_id,ecc.errors.corrected.volatile.total,ecc.errors.uncorrected.volatile.total,retired_pages.pending --format=csv,noheader,nounits 2>/dev/null | tr -d ' \r' | sort)
  [ "$(printf '%s\n' "$o" | grep -ciE ':(23|2D):00\.0,[0-9]+,[0-9]+,(No|Yes)$')" = 2 ] || return 0
  printf '%s\n' "$o" | tr '\n' ' '
}
systin() {   # the motherboard SYSTIN in C, empty when unreadable
  local h f; for h in /sys/class/hwmon/hwmon*; do [ "$(cat $h/name 2>/dev/null)" = nct6797 ] || continue
    for f in $h/temp*_label; do [ "$(cat $f 2>/dev/null)" = SYSTIN ] && { echo $(( $(cat ${f%_label}_input) / 1000 )); return; }; done; done
}
readt() {   # one read; returns 0 with V, VS, SMV, SMP set, 1 on a failed or slow read
  if [ -n "$P" ] && kill -0 "$P" 2>/dev/null; then echo "$(date +%T.%2N),stuck,,,,,,," >> "$C"; return 1; fi
  [ -n "$P" ] && wait "$P" 2>/dev/null
  : > "$R"; RS=$(date +%s%N)
  env -i PATH=/usr/bin:/bin nvidia-smi --id=00000000:23:00.0,00000000:2D:00.0 --query-gpu=pci.bus_id,temperature.gpu,temperature.memory,clocks.sm --format=csv,noheader,nounits > "$R" 2>/dev/null & P=$!
  local k; for k in 1 2 3 4 5 6 7 8 9 10; do kill -0 "$P" 2>/dev/null || break; sleep 0.05; done
  if kill -0 "$P" 2>/dev/null; then kill -9 "$P" 2>/dev/null; echo "$(date +%T.%2N),slow,,,,,,," >> "$C"; return 1; fi
  wait "$P" 2>/dev/null; P=
  local row; row=$(awk -F', *' '{ b = toupper($1) }
        b ~ /:23:00\.0$/ && $2 ~ /^[0-9]+$/ && $3 ~ /^[0-9]+$/ { v = $2 "," $3; vs = $4 }
        b ~ /:2D:00\.0$/ && $2 ~ /^[0-9]+$/ && $3 ~ /^[0-9]+$/ { p = $2 "," $3; ps = $4 }
        END { if (v == "" || p == "") exit 1; if (vs !~ /^[0-9]+$/) vs = 0; if (ps !~ /^[0-9]+$/) ps = 0; print v "," p "," vs "," ps }' "$R") \
    || { echo "$(date +%T.%2N),missing,,,,,,," >> "$C"; return 1; }
  IFS=, read -r t1 t2 t3 t4 SMV SMP <<< "$row"
  V=$(printf '%s\n' "$t1" "$t2" "$t3" "$t4" | sort -n | tail -n 1)
  V1=$V2; V2=$V3; V3=$V; VS=$(printf '%s\n' ${V1:-$V} ${V2:-$V} $V3 | sort -n | sed -n 2p)
  echo "$(date +%T.%2N),$t1,$t2,$t3,$t4,${AMB},$SMV,$SMP,$VS" >> "$C"
  return 0
}
ambread() {   # the room reference: "<C> <source>" (750 Ti 5..40 C, else SYSTIN - 10, else "- none")
  local a s; a=$(timeout -k 1 5 nvidia-smi -i 00000000:25:00.0 --query-gpu=temperature.gpu --format=csv,noheader,nounits 2>/dev/null | tr -d ' \r')
  if [[ "$a" =~ ^[0-9]+$ ]] && [ "$a" -ge 5 ] && [ "$a" -le 40 ]; then echo "$a 750ti"; return; fi
  s=$(systin); if [[ "$s" =~ ^[0-9]+$ ]]; then echo "$((s - 10)) systin-10(750ti:${a:-none})"; else echo "- none"; fi
}
ownph() { [ "$(cat "$PH" 2>/dev/null)" = "tempguard $$" ]; }
lockall() {   # $1 = "-lgc CAP,CAP" or "-rgc" on both cards in parallel (4 s each at most); returns 0 only when both worked
  local b r=0 pid; local -a ps=()
  for b in $BUSES; do timeout -k 1 4 nvidia-smi -i "$b" $1 > "$L.lock.${b:9:2}" 2>&1 & ps+=($!); done
  for pid in "${ps[@]}"; do wait "$pid" || r=1; done
  [ "$r" = 0 ] || log "clock $1 failed: $(cat "$L".lock.* 2>/dev/null | tr '\n' ' ' | cut -c1-300)"
  return $r
}
throttle() {   # $1 = why
  TON=1; RLS=; SMBAD=0
  [ -e "$PH" ] || echo "tempguard $$" > "$PH"
  echo "$$ $(date +%T) $1 (SM before ${SMV}/${SMP} MHz)" > "$TM"; THS=; RLKT=0; RLKSAID=
  TN=$((TN + 1))
  if lockall "-lgc $CAP,$CAP"; then log "THROTTLE on ($1): SM locked at ${CAP} MHz on both cards"; else log "THROTTLE on ($1): the lock failed, retried on the next read"; SMBAD=2; fi
  logger -t tempguard -p daemon.warning "throttle on ($1): SM ${CAP} MHz"
}
unthrottle() {   # $1 = why; returns 1 (throttle kept) when -rgc failed
  if otherthrottled; then log "THROTTLE release ($1): another guard is throttled, no -rgc (its lock stays)"
  elif ! lockall "-rgc"; then RGCAT=$(date +%s); log "THROTTLE release ($1) failed; kept, retried in 10 s"; return 1; fi
  ownph && ! otherthrottled && mv -f "$PH" "$PH.tempguard-$$"
  [ -e "$TM" ] && mv -f "$TM" "$TM.old"
  TON=0; RLS=; SMBAD=0
  log "THROTTLE off ($1): clocks reset"; logger -t tempguard -p daemon.notice "throttle off ($1)"
  return 0
}
cleanup_marker() {   # guards killed while throttled: release their lock (unless a live guard is throttled) and their park hold
  local f op n=0
  for f in $TMD/tempguard.throttled.*; do [ -e "$f" ] || continue; case "$f" in *.old) continue ;; esac
    op=${f##*.}; isguard "$op" && continue
    n=$((n + 1)); log "note: $f of a former guard (pid $op): $(cat "$f" 2>/dev/null)"; mv -f "$f" "$f.old"
  done
  if [ "$n" -gt 0 ]; then if otherthrottled; then log "note: a live guard is throttled, no -rgc after $n former marker(s)"; else lockall "-rgc" && log "note: clocks reset after $n former marker(s)"; fi; fi
  case "$(cat "$PH" 2>/dev/null)" in "tempguard "*) op=$(cut -d' ' -f2 "$PH"); isguard "$op" || { mv -f "$PH" "$PH.stale"; log "note: park hold of a gone guard $op moved away"; } ;; esac
}
trip() {
  trap '' TERM INT HUP
  local t0=$(date +%s%N) i pk=0 a
  timeout 2 /usr/local/sbin/hbm-raise 2>/dev/null   # 12-08 stopsafe: the parked HBM up before the kill frees the VRAM
  systemctl mask --runtime $U4 > /dev/null 2>&1; systemctl kill -s KILL $U4 2>/dev/null; systemctl stop $U4
  echo "$WHY $(date +%T) $1" > /run/tempguard.tripped; sync /run/tempguard.tripped
  # the hold at once (gpuoc-guard only): the watch below can last 30 min and a reboot in it would lose /run/tempguard.tripped
  grep -q '/gpuoc-guard\.service$' /proc/self/cgroup && { mkdir -p /var/lib/gpuoc; echo "$(date '+%F %T') gpuoc-guard tripped: $WHY $1" >> /var/lib/gpuoc/hold; sync /var/lib/gpuoc/hold; }
  log "TRIP $WHY: $1; llama units killed, stopped and masked --runtime in $(awk -v a=$t0 -v b=$(date +%s%N) 'BEGIN { printf "%.2f", (b - a) / 1e9 }') s"
  for i in $(seq 1 120); do readt && [ "$V" -gt "$pk" ] && pk=$V; sleep 0.5; done
  a=$(timeout -k 1 10 nvidia-smi --id=00000000:23:00.0,00000000:2D:00.0 --query-compute-apps=pid --format=csv,noheader 2>/dev/null | grep -c '[0-9]')
  EXTRA=" peak_after=${pk}C apps_after=${a:-?}"; log "after the trip: peak ${pk}C over 60 s, compute apps on the two cards: ${a:-unreadable}"
  # processes outside the four units are not stopped by a trip: while they stay (30 min at most) a record every 10 s, a crit line once
  local w=0 lst= said=
  while [ "${a:-0}" != 0 ] && [ "$w" -lt 180 ]; do
    lst=$(timeout -k 1 10 nvidia-smi --id=00000000:23:00.0,00000000:2D:00.0 --query-compute-apps=pid,process_name,used_memory --format=csv,noheader,nounits 2>/dev/null | tr -d ' ' | paste -sd' ')
    a=$(echo "$lst" | wc -w)
    [ -z "$said" ] && [ "$a" != 0 ] && { said=1; logger -t tempguard -p daemon.crit "tripped ($WHY) but compute apps outside the llama units are still on the cards: $lst"; }
    log "after the trip +$(( 60 + w * 10 )) s: apps $a [$lst], peak so far ${pk}C"
    for i in $(seq 1 20); do readt && [ "$V" -gt "$pk" ] && pk=$V; sleep 0.5; done
    w=$((w + 1))
  done
  EXTRA="$EXTRA peak_watch=${pk}C apps_end=${a:-?} watch_s=$(( w * 10 ))"
}
fin() { trap '' TERM INT HUP; [ -n "$WHY" ] || WHY=signal
  [ "$TON" = 1 ] && { unthrottle "the guard ends" || log "the lock stays (-rgc failed); $TM is left for the stop post"; }
  r="TEMPGUARD_END why=$WHY max=${MAX}C throttles=$TN relocks=$RLK$EXTRA"; log "$r"; sync "$L"; echo "$r"
  case "$WHY" in ecc-start) logger -t tempguard -p daemon.crit "$r (the guard did not start: ECC counts; the stop post stops the llama units)" ;; esac
  case "$WHY" in limit|hot|env|throttle|read|xid|ecc) logger -t tempguard -p daemon.crit "$r (llama units stopped and masked --runtime)" ;; esac; }
trap 'exit 143' TERM INT HUP; trap fin EXIT
echo "time,v_gpu,v_hbm,pg_gpu,pg_hbm,amb,v_sm,pg_sm,vs" > "$C"
EF=$L.ecc; AF=$L.amb
if [ "$ECCW" = Enabled ]; then   # the start needs both cards at 0,0,No (up to 3 reads); the start line (read by gpuocboot / gpuoccheck) only after it
  for i in 1 2 3; do EB=$(eccread); [ -n "$EB" ] && break; sleep 1; done
  case "$EB" in *":23:00.0,0,0,No "*":2D:00.0,0,0,No "|*":2D:00.0,0,0,No "*":23:00.0,0,0,No ") ;;
    *) WHY=ecc-start   # the stop post (gpuoc-guard-post.sh) puts gpuoc on hold when this file exists
      echo "ecc-start $(date +%T) ECC counts not 0,0,No on both cards at the start: '${EB:-unreadable}'" > /run/tempguard.tripped; sync /run/tempguard.tripped
      log "ECC on: counts at the start (bus,corrected,uncorrected,pending): '${EB:-unreadable}' -> not started"
      echo "TEMPGUARD_FAIL ECC counts not 0,0,No on both cards at the start: '${EB:-unreadable}'"; exit 2 ;; esac
fi
log "tempguard start limit=${LIM}C throttle=${THR}C cap=${CAP}MHz hot=${HOT}C/${HOTMAX}s(reset ${HOTRST}s) release=${REL}C/${RELSEC}s rise=${RISE}C/${ENVSEC}s hours=$HRS boot=$(cat /proc/sys/kernel/random/boot_id)"; sync "$L"
for u in $U4; do [ "$(systemctl is-enabled $u 2>/dev/null)" = masked-runtime ] && log "note: $u is masked-runtime (a previous trip)"; done
[ "$ECCW" = Enabled ] && log "ECC on: counts at the start (bus,corrected,uncorrected,pending): '$EB'"
cleanup_marker   # after the start line: gpuocboot.sh needs "tempguard start ... boot=" as the first line of the log
T0=$(date +%s); AT=$((T0 - 5)); END=$(( T0 + HRS * 3600 )); [ "$HRS" = 0 ] && END=$(( T0 + 100 * 365 * 86400 )); MM=0; MT=$(date +%M); XT=$T0; XJ=; XW=; XF=$L.xid; RT=; RV=
while :; do
  [ "$(date +%s)" -ge "$END" ] && { WHY=time; break; }
  if readt; then
    BAD=0; BADT0=0; LASTV=$VS; [ "$V" -gt "$LASTV" ] && LASTV=$V; [ "$V" -gt "$MAX" ] && MAX=$V; [ "$V" -gt "$MM" ] && MM=$V
    now=$(date +%s); ns=$(date +%s%N); ENVL=; [ -n "$AMB" ] && ENVL=$((AMB + RISE))
    [ "$VS" -ge "$LIM" ] && { WHY=limit; trip "${VS}C >= ${LIM}C ($(tail -n 1 "$C"))"; break; }
    # the hot timer (owner: not >= HOT for HOTMAX); reset only after HOTRST s in a row below
    if [ "$VS" -ge "$HOT" ]; then HB=; [ -z "$HS" ] && { HS=$now; log "at or above ${HOT}C from now (VS ${VS}C)"; }
      [ $((now - HS)) -ge "$HOTMAX" ] && { WHY=hot; trip ">= ${HOT}C for ${HOTMAX} s (VS ${VS}C, throttle $TON)"; break; }
    elif [ -n "$HS" ]; then [ -z "$HB" ] && HB=$now; [ $((now - HB)) -ge "$HOTRST" ] && { log "below ${HOT}C for ${HOTRST} s: the hot timer reset after $((now - HS)) s"; HS=; HB=; }
    fi
    # the room line: VS above AMB + RISE is abnormal for the season
    if [ -n "$ENVL" ] && [ "$VS" -gt "$ENVL" ]; then EB2=
      [ -z "$ES" ] && { ES=$now; log "above the room line ${ENVL}C (room ${AMB}C by $AMBSRC, VS ${VS}C)"; logger -t tempguard -p daemon.crit "abnormal for the room: ${VS}C > ${AMB}C + ${RISE}C ($AMBSRC)"; }
      [ $((now - ES)) -ge "$ENVSEC" ] && { WHY=env; trip "> room ${AMB}C + ${RISE}C for ${ENVSEC} s (VS ${VS}C, throttle $TON)"; break; }
    elif [ -n "$ES" ]; then   # reset only after HOTRST s in a row at <= the line - 3 (an alternating read must not restart it)
      if [ -z "$ENVL" ] || [ "$VS" -le $((ENVL - 3)) ]; then [ -z "$EB2" ] && EB2=$now; [ $((now - EB2)) -ge "$HOTRST" ] && { log "under the room line for ${HOTRST} s: the room timer reset after $((now - ES)) s"; ES=; EB2=; }
      else EB2=; fi
    fi
    # throttle triggers
    if [ "$TON" = 0 ]; then
      if [ "$VS" -ge "$THR" ]; then throttle "VS ${VS}C >= ${THR}C"
      elif [ -n "$ES" ]; then throttle "VS ${VS}C above the room line ${ENVL}C"
      elif [ -n "$HS" ] && [ $((now - HS)) -ge $((HOTMAX / 2)) ]; then throttle ">= ${HOT}C for $((now - HS)) s"
      elif [ -n "$RT" ] && [ "$VS" -ge "$HOT" ] && [ $((ns - RT)) -le 1100000000 ] && [ $((VS - RV)) -ge 2 ]; then throttle "VS ${RV}->${VS}C within ~1 s"; fi
    else   # throttled: keep the lock (re-lock when a card's SM reads above CAP+15 twice or the lock failed), release when cool
      if [ "$SMV" -gt $((CAP + 15)) ] || [ "$SMP" -gt $((CAP + 15)) ]; then SMBAD=$((SMBAD + 1)); else SMBAD=0; fi
      if [ "$SMBAD" -ge 2 ] && { [ "$RLKT" -lt 5 ] || [ $((now - RLKAT)) -ge 10 ]; }; then RLK=$((RLK + 1)); RLKT=$((RLKT + 1)); RLKAT=$now
        log "THROTTLE re-lock $RLKT (SM ${SMV}/${SMP} MHz > ${CAP}+15)"; lockall "-lgc $CAP,$CAP" && SMBAD=0 || SMBAD=1
        [ "$RLKT" = 5 ] && [ -z "$RLKSAID" ] && { RLKSAID=1; logger -t tempguard -p daemon.crit "throttle does not hold: 5 re-locks (SM ${SMV}/${SMP} MHz); one per 10 s from now"; }
      fi
      if [ "$VS" -ge "$THR" ] && [ "$SMBAD" -ge 1 ]; then [ -z "$THS" ] && THS=$now; [ $((now - THS)) -ge 60 ] && { WHY=throttle; trip "the throttle did not hold for 60 s at VS ${VS}C (SM ${SMV}/${SMP} MHz)"; break; }
      else THS=; fi
      if [ "$VS" -le "$REL" ] && { [ -z "$ENVL" ] || [ "$VS" -le $((ENVL - 3)) ]; } && [ -z "$HS" ]; then
        [ -z "$RLS" ] && RLS=$now
        [ $((now - RLS)) -ge "$RELSEC" ] && [ $((now - RGCAT)) -ge 10 ] && unthrottle "${RELSEC} s at <= ${REL}C"
      else RLS=; fi
    fi
    if [ -z "$RT" ] || [ $((ns - RT)) -ge 1000000000 ]; then RT=$ns; RV=$VS; fi
  else
    BAD=$((BAD + 1)); [ "$BAD" = 1 ] && BADT0=$(date +%s)
    BLIND=$(( (LIM - 2 - LASTV) * 10 / 17 )); [ "$BLIND" -gt 20 ] && BLIND=20; BLINDS=$(( $(date +%s) - BADT0 ))
    if [ "$LASTV" -ge $((LIM - 2)) ] || [ "$BLINDS" -ge "$BLIND" ]; then WHY=read; trip "$BAD failed read(s) over ${BLINDS} s (allowed ${BLIND} s), last good VS ${LASTV}C"; break; fi
  fi
  if [ "$(date +%M)" != "$MT" ]; then log "minute max ${MM}C room ${AMB:-?}C($AMBSRC)$([ "$TON" = 1 ] && echo " throttled")"; MM=0; MT=$(date +%M); fi
  now=$(date +%s)
  if [ -n "$XJ" ] && ! kill -0 "$XJ" 2>/dev/null; then   # the background Xid look has finished
    wait "$XJ" 2>/dev/null; XJ=; x=$(cat "$XF" 2>/dev/null)
    case "$x" in x|"") log "kernel journal unreadable (Xid not checked this time)" ;; 0) ;; *) WHY=xid; trip "$x Xid line(s) since the last look"; break ;; esac
  elif [ -n "$XJ" ] && [ $(( now - XT )) -ge 30 ] && [ -z "$XW" ]; then XW=1; log "Xid look running for 30 s (journal slow); temperatures still read"
  fi
  if [ -n "$AJ" ] && ! kill -0 "$AJ" 2>/dev/null; then   # the room reference look (background, every 10 s)
    wait "$AJ" 2>/dev/null; AJ=; read -r na ns2 < "$AF" 2>/dev/null
    ns2=${ns2%%(*}   # the source name only (the 750 Ti value in "systin-10(750ti:45)" must not count as a change)
    if [ "$ns2" != "$AMBSRC" ]; then log "room reference: ${na:--} by ${ns2:-none} (was ${AMB:--} by $AMBSRC)"; case "$ns2" in 750ti) ;; *) logger -t tempguard -p daemon.warning "room reference now ${ns2:-none} (${na:--})" ;; esac; fi
    case "$na" in [0-9]*) AMB=$na ;; *) AMB= ;; esac; AMBSRC=${ns2:-none}
  fi
  [ -z "$AJ" ] && [ $(( now - AT )) -ge 10 ] && { : > "$AF"; ( ambread > "$AF" ) & AJ=$!; AT=$now; }
  if [ "$ECCW" = Enabled ]; then   # the ECC look (background, every ~10 s): any change from the start trips; unreadable is logged
    if [ -n "$EJ" ] && ! kill -0 "$EJ" 2>/dev/null; then
      wait "$EJ" 2>/dev/null; EJ=; e=$(cat "$EF" 2>/dev/null)
      if [ -z "$e" ]; then EBAD=$((EBAD + 1)); log "ECC counts unreadable ($EBAD in a row)"; [ "$EBAD" -ge 3 ] && { WHY=ecc; trip "ECC counts unreadable 3 times in a row"; break; }
      elif [ "$e" != "$EB" ]; then WHY=ecc; trip "ECC counts changed: '$EB' -> '$e'"; break
      else EBAD=0; fi
    fi
    if [ -z "$EJ" ] && [ $(( now - ET )) -ge 10 ]; then : > "$EF"; ( eccread > "$EF" ) & EJ=$!; ET=$now; fi
  fi
  if [ -z "$XJ" ] && [ $(( now - XT )) -ge 10 ]; then   # look at the last ~20 s (10 s overlap), never before the start
    s=$(( XT - 10 )); [ "$s" -lt "$T0" ] && s=$T0
    : > "$XF"; ( xidnew $s > "$XF" ) & XJ=$!; XT=$now; XW=
  fi
  sleep 0.5
done
