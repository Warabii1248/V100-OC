#!/bin/bash
# 2026-12-09 (the fast form r3 made the default): the marker is dated 2 s back instead of sleep 1.1.
# gpuocboot.sh (2026-12-03 one-shot form; 2026-12-04 "always" form, review 1 fixed; root):
# Goal: apply the o210 form on every boot as a production candidate, and reach serving automatically and fast after any reboot.
# Every boot while /etc/gpuoc/always exists (gpuoc-boot.service ConditionPathExists, RemainAfterExit), the reviewed fast chain of 12-03
# (steps 1-4 unchanged; step 5 now has a temperature watch):
#   1. vbo.sh swap override (V100 image)  2. fastboot.sh (postboot, S-R, m5a k6all, V100 97, verify-at sd 97)  3. vbo.sh pgswap (PG500 image)
#   4. PG500 97  5. hbmcheck of both cards at 97 (3 passes, whole card, in parallel, stopped at >= 62 C, a fast rise or unreadable temperatures; tried once more from cool cards)
# then serve: nvidia_drm + fb console back (pgswap leaves them out), v100-ctl boot (the module reload reset the power limits), the gpu-maint
# flag moved away (qwen-route sends nothing to the sub PC while /var/lib/gpu-maint exists), gpuoc-guard.service (tempguard.sh 67 C, no end),
# the four llama-server units and v100-phase, fn health 200, a background warm request, the guard checked again.
# The chain's tools (vbo / sr / m5a / stage2.py / stage2-postboot) refuse without /var/lib/gpu-maint: it is copied from the template
# /var/lib/gpuoc/gpu-maint (gpuocalways.sh on, from the units.before of stage2-ecc.sh off) at the start and moved to /run when serving.
# Failure handling (state in /var/lib/gpuoc):
#   - attempt = this boot's id, written before step 1, moved to /run only when the chain passed (after fails / last-ok are written).
#     A boot that finds an attempt of another boot counts it (fails) and serves in the stock clocks (no chain), so it never loops; the boot
#     after that tries gpuoc again.  fails >= 2 -> hold.  A person rebooting mid-chain also counts as a failure.
#   - any GPUOC_FAIL once the attempt is written: logged, then a reboot (the next boot serves in the stock clocks).  hbmcheck errors -> hold.
#     A TERM (the unit's 720 s) also reboots: the chain's own transient units (fastboot 1200 s, m5a) are cut by the shutdown, not waited for
#     (the one-shot form only logged); the cards come back with the reboot (the VBIOS key and the HBM settings live in RAM only).
#   - hold (also written by gpuoc-guard-post.sh when the guard trips): every boot serves in the stock clocks until it is moved away
#     (an operator may move it away after checking why it was written).
#   - the stock path checks the cards first (max SM 1380, no Xid of the two cards, hbmcheck 3 passes 0 errors); a miss -> no routers.
#   - ECC not Disabled on both cards: nothing done (the stock production form is being restored; GPUOC_SKIP).
#   - cards > 33 C at the start: waits up to 120 s, then serves in the stock clocks (no failure counted).
# gdm is masked (--runtime) while the script runs: vbo.sh's failure path starts gdm, which waits for this unit (drop-in) = a deadlock until
# the unit's time limit (review 1, important 1).  The EXIT trap unmasks it and queues its start.  The ssh / gdm drop-ins (after-gpuoc.conf) stay.
# Log $H/gpuocboot-<HHMMSS>.log, one line per step with uptime; last line GPUOC_DONE ... | GPUOC_STOCK_DONE <why> | GPUOC_FAIL <step> <why> | GPUOC_SKIP.
H=/opt/gpuoc; U=/usr/local/sbin/v100-unlock; V=0000:23:00.0; PG=0000:2d:00.0
VIMG=v100pcie_x1597_o210_sec.bin; PIMG=pg500_x1597_o210_sec.bin
# /etc/gpuoc/images (optional, one line "<V100 image> <PG500 image>"): the images to use instead (2026-12-04, VF offset test with ECC on).
# Only names of the form v100pcie_x1597_o<N>_sec.bin / pg500_x1597_o<N>_sec.bin; vbo.sh also refuses a name not in its sha256 list.
if [ -r /etc/gpuoc/images ]; then
  read -r vi pi _ < /etc/gpuoc/images
  [[ "$vi" =~ ^v100pcie_x1597_o[0-9]{1,3}_sec\.bin$ ]] && [[ "$pi" =~ ^pg500_x1597_o[0-9]{1,3}_sec\.bin$ ]] && { VIMG=$vi; PIMG=$pi; }
fi
ST=/var/lib/gpuoc; MAINT=/var/lib/gpu-maint
U4="llama-server llama-server-fn llama-server-tp llama-server-pg"
POLL=${GPUOC_RT_POLL:-0.05}
ECCW=$(cat /etc/gpuoc/ecc 2>/dev/null | tr -d ' \r\n'); [ "$ECCW" = Enabled ] || ECCW=Disabled   # 2026-12-04: the declared ECC mode (as stage2.py ECC_EXPECT_PATH)
BOOT=$(cat /proc/sys/kernel/random/boot_id)
L=$H/gpuocboot-$(date +%H%M%S).log
ATTEMPT=0; GDM_MASKED=0
timeout() { command timeout -k 10 "$@"; }
up() { awk '{printf "%.1f", $1}' /proc/uptime; }
ob() { echo "$(date +%T.%3N) up=$(up) $*" >> "$L"; sync "$L"; }
reboot_stock() {   # only after the attempt is on disk: the next boot finds it and serves in the stock clocks
  case "$(systemctl is-system-running 2>/dev/null)" in stopping) ob "system is stopping: no reboot issued"; return ;; esac
  ob "reboot: the next boot serves in the stock clocks ($ST/attempt of this boot is kept)"; logger -t gpuocboot -p daemon.crit "GPUOC chain failed, rebooting to the stock clocks: $*"
  systemctl reboot --no-block
}
fail() { ob "GPUOC_FAIL $1 $2"; [ "$ATTEMPT" = 1 ] && reboot_stock "$1 $2"; exit 1; }
xid() { local d; d=$(timeout 30 journalctl -k -b -q --no-pager 2>/dev/null) || { echo -1; return; }; printf '%s\n' "$d" | grep -c "NVRM: Xid (PCI:${1%.0}"; }
tmax() {   # the highest GPU / HBM temperature of the two cards; empty when unreadable
  command timeout -k 1 1 nvidia-smi --id=00000000:23:00.0,00000000:2D:00.0 --query-gpu=temperature.gpu,temperature.memory --format=csv,noheader,nounits 2>/dev/null \
    | tr ', ' '\n\n' | grep -E '^[0-9]+$' | sort -n | tail -n 1
}
newest_of_boot() {   # newest_of_boot <glob> <marker>: the newest log newer than the marker whose first line names this boot (empty if none)
  local f
  for f in $(ls -t $1 2>/dev/null); do
    [ "$f" -nt "$2" ] || break
    head -n 1 "$f" | grep -q "$BOOT" && { echo "$f"; return; }
  done
}
hbmpair() {   # hbmpair <tag>: hbmcheck on both cards (3 passes, whole card, in parallel); stopped at >= 62 C, >= 58 C rising 2 C in ~1 s, 2 unreadable reads, or 120 s.  Sets HP (0 ok), HPERR (mismatches), HPHOT (temperature stop), HPMSG
  local p1 p2 t0 t mx=0 r1 r2 e1 e2 g1 g2 bad=0 rt= rv= ns
  HP=1; HPERR=0; HPHOT=0; HPMSG=
  hk() { kill -9 $p1 $p2 2>/dev/null; wait $p1 $p2 2>/dev/null; }   # review 3, minor 1: the next run starts only after the VRAM is free
  env HOME=/home/gpuoc setpriv --reuid=gpuoc --regid=gpuoc --init-groups $H/hbmcheck $V 3 768 > $L.$1-v100 2>&1 9>&- & p1=$!    # setpriv execs: the PID is hbmcheck
  env HOME=/home/gpuoc setpriv --reuid=gpuoc --regid=gpuoc --init-groups $H/hbmcheck $PG 3 768 > $L.$1-pg500 2>&1 9>&- & p2=$!
  t0=$SECONDS
  while kill -0 $p1 2>/dev/null || kill -0 $p2 2>/dev/null; do
    [ $((SECONDS - t0)) -ge 120 ] && { hk; HP=1; HPMSG="still running at 120 s"; return; }
    t=$(tmax); ns=$(date +%s%N)   # every loop (review 2, important C): >= 62 C, >= 58 C rising 2 C within ~1 s, or 2 unreadable reads in a row
    if [ -z "$t" ]; then bad=$((bad + 1)); [ "$bad" -ge 2 ] && { hk; HPHOT=1; HPMSG="stopped: temperature unreadable twice (max ${mx} C)"; return; }
    else
      bad=0; [ "$t" -gt "$mx" ] && mx=$t
      [ "$t" -ge 62 ] && { hk; HPHOT=1; HPMSG="stopped at ${t} C (>= 62)"; return; }
      [ -n "$rt" ] && [ "$t" -ge 58 ] && [ $(( ns - rt )) -le 1100000000 ] && [ $(( t - rv )) -ge 2 ] && { hk; HPHOT=1; HPMSG="stopped: ${rv} -> ${t} C within ~1 s"; return; }
      { [ -z "$rt" ] || [ $(( ns - rt )) -ge 1000000000 ]; } && { rt=$ns; rv=$t; }
    fi
    sleep 0.05
  done
  wait $p1; r1=$?; wait $p2; r2=$?
  e1=$(sed -n 's/^RESULT errors=\([0-9]*\)$/\1/p' $L.$1-v100 | head -n 1); e2=$(sed -n 's/^RESULT errors=\([0-9]*\)$/\1/p' $L.$1-pg500 | head -n 1)
  g1=$(sed -n 's/^pattern test: \([0-9]*\) GiB.*/\1/p' $L.$1-v100 | head -n 1); g2=$(sed -n 's/^pattern test: \([0-9]*\) GiB.*/\1/p' $L.$1-pg500 | head -n 1)
  HPMSG="V100 rc=$r1 ${g1:-?} GiB errors=${e1:-?} | PG500 rc=$r2 ${g2:-?} GiB errors=${e2:-?} | max ${mx} C (read every loop)"
  HPERR=0; { [ "${e1:-0}" != 0 ] || [ "${e2:-0}" != 0 ]; } && HPERR=1
  [ "$r1" = 0 ] && [ "$r2" = 0 ] && [ "${e1:-x}" = 0 ] && [ "${e2:-x}" = 0 ] && [ "${g1:-0}" -ge 28 ] && [ "${g2:-0}" -ge 28 ] && HP=0 || HP=1
  if [ "$ECCW" = Enabled ]; then   # ECC on: the pattern test sees corrected data; the counts of both cards are the verdict (any count = errors)
    local ec; ec=$(command timeout -k 5 30 nvidia-smi --id=00000000:23:00.0,00000000:2D:00.0 --query-gpu=pci.bus_id,ecc.errors.corrected.volatile.total,ecc.errors.uncorrected.volatile.total,retired_pages.pending --format=csv,noheader,nounits 2>&1 | tr -d ' ' | tr '\n' ' ')
    HPMSG="$HPMSG | ECC $ec"
    echo "$ec" | grep -qi "23:00.0,0,0,No" && echo "$ec" | grep -qi "2D:00.0,0,0,No" || { HPERR=1; HP=1; }
  fi
}
coolwait() {   # coolwait: up to 120 s for both cards <= 33 C; sets T; rc 0 when cool.  Measured 12-04 00:10 (stock clocks, hbmtemp): the PG500's
  # HBM rises 26 -> 46 C within ~0.7 s of the pattern test and is back at 28 C ~2.5 s after it; idle at boot is 26-28 C
  local i; for i in $(seq 1 60); do T=$(tmax); [ -n "$T" ] && [ "$T" -le 33 ] && return 0; sleep 2; done; return 1
}
eccjudge() {   # ECC on: both cards' counts after a pattern test that stopped early (temperature); any count = errors (2026-12-04)
  [ "$ECCW" = Enabled ] || return 0
  local ec; ec=$(command timeout -k 5 30 nvidia-smi --id=00000000:23:00.0,00000000:2D:00.0 --query-gpu=pci.bus_id,ecc.errors.corrected.volatile.total,ecc.errors.uncorrected.volatile.total,retired_pages.pending --format=csv,noheader,nounits 2>&1 | tr -d ' ' | tr '\n' ' ')
  HPMSG="$HPMSG | ECC after the stop $ec"
  echo "$ec" | grep -qi "23:00.0,0,0,No" && echo "$ec" | grep -qi "2D:00.0,0,0,No" || { HPERR=1; HP=1; }
}
hbmpair_cool() {   # hbmpair_cool <tag>: hbmpair from cool cards; a temperature stop waits for cool cards and tries once more (review 2, important B)
  coolwait; ob "cards at ${T:-?} C before hbmcheck $1"
  hbmpair "$1"
  if [ "$HP" != 0 ] && [ "$HPHOT" = 1 ]; then ob "hbmcheck $1: $HPMSG; once more from cool cards"; coolwait; ob "cards at ${T:-?} C"; hbmpair "$1-2"; fi
  [ "$HP" != 0 ] && [ "$HPHOT" = 1 ] && eccjudge
}
serve() {   # serve <gpuoc|stock> <why>: the routers in whatever clocks the cards have now; never reboots
  local mode=$1 why=$2 v dl a i
  if [ "$mode" = stock ]; then   # review 1, important 4: the cards are checked before any load in the stock clocks
    a=$(timeout 30 nvidia-smi --query-gpu=pci.bus_id,clocks.max.sm --format=csv,noheader 2>&1 | tr '\n' ' ')
    echo "$a" | grep -qi "23:00.0, 1380 MHz" && echo "$a" | grep -qi "2D:00.0, 1380 MHz" || { ob "GPUOC_FAIL stock-check max SM not the stock 1380: $a"; logger -t gpuocboot -p daemon.crit "stock check failed (max SM), routers not started"; exit 1; }
    x1=$(xid $V); x2=$(xid $PG); [ "$x1" = 0 ] && [ "$x2" = 0 ] || { ob "GPUOC_FAIL stock-check Xid V100 $x1 PG500 $x2"; logger -t gpuocboot -p daemon.crit "stock check failed (Xid), routers not started"; exit 1; }
    hbmpair_cool stock; ob "hbmcheck stock: $HPMSG"
    [ "$HP" = 0 ] || { ob "GPUOC_FAIL stock-check hbmcheck: $HPMSG"; logger -t gpuocboot -p daemon.crit "stock check failed (hbmcheck), routers not started"; exit 1; }
  fi
  lsmod | grep -q '^nvidia_drm ' || { timeout 120 modprobe nvidia_drm >> "$L" 2>&1; ob "modprobe nvidia_drm rc=$?"; }
  for v in /sys/class/vtconsole/vtcon*; do [ "$(cat $v/name 2>/dev/null)" = "(M) frame buffer device" ] && [ "$(cat $v/bind)" = 0 ] && { echo 1 > $v/bind; ob "${v##*/} bound"; }; done
  timeout 60 /usr/local/sbin/v100-ctl boot > /dev/null 2>&1; ob "v100-ctl boot rc=$? pl=$(timeout 30 nvidia-smi --query-gpu=pci.bus_id,power.limit --format=csv,noheader 2>&1 | grep -iE '23:00|2D:00' | awk -F', ' '{print $2}' | paste -sd/)"
  if [ -d "$MAINT" ]; then mv -f "$MAINT" "/run/gpuoc-gpu-maint.away-$(date +%H%M%S)" || { ob "GPUOC_FAIL serve cannot move $MAINT away"; exit 1; }; ob "gpu-maint flag moved to /run"; fi
  systemctl start v100-fan; [ "$(systemctl is-active v100-fan)" = active ] || { ob "GPUOC_FAIL serve v100-fan is $(systemctl is-active v100-fan) (the guard needs it)"; exit 1; }
  [ -e /run/tempguard.tripped ] && mv -f /run/tempguard.tripped /run/tempguard.tripped.before-gpuoc-$(date +%H%M%S)   # review 2, minor 2
  # tempguard writes "tempguard start ... boot=<id>" only after its own checks (v100-fan, fan mode, the kernel journal in <= 5 s): wait for
  # that line (12-04 00:16: 0.06 s after the start) instead of a fixed 7 s (the 7 s made the time to health 119.7 s against the 120 s goal)
  g0=$(ls -t $H/tempguard-[0-9]*.log 2>/dev/null | head -n 1); systemctl start gpuoc-guard.service; gl=
  GW=160; [ "$ECCW" = Enabled ] && GW=600   # ECC on: the guard reads the ECC counts before its start line (up to ~26 s; review 3, minor 1)
  for i in $(seq 1 $GW); do
    gl=$(ls -t $H/tempguard-[0-9]*.log 2>/dev/null | head -n 1)
    [ -n "$gl" ] && [ "$gl" != "$g0" ] && head -n 1 "$gl" | grep -q "tempguard start.*boot=$BOOT" && break; gl=
    [ "$(systemctl is-active gpuoc-guard.service)" = active ] || [ "$(systemctl is-active gpuoc-guard.service)" = activating ] || break
    sleep 0.05
  done
  if [ -n "$gl" ]; then ob "gpuoc-guard: start line seen in ${gl##*/}, $(systemctl is-active gpuoc-guard.service)"; else ob "gpuoc-guard: start line not seen within $((GW / 20)) s, $(systemctl is-active gpuoc-guard.service)"; fi
  [ "$(systemctl is-active gpuoc-guard.service)" = active ] || { ob "GPUOC_FAIL serve gpuoc-guard is $(systemctl is-active gpuoc-guard.service): routers not started (no load without the guard)"; logger -t gpuocboot -p daemon.crit "gpuoc-guard not active, routers not started"; exit 1; }
  systemctl start $U4 v100-phase
  dl=$(( $(date +%s) + 60 ))
  until [ "$(curl -s -o /dev/null -m 1 -w %{http_code} http://127.0.0.1:18082/health)" = 200 ]; do
    [ "$(date +%s)" -ge "$dl" ] && { ob "GPUOC_FAIL serve fn 18082 not 200 after 60 s"; exit 1; }
    sleep 0.05
  done
  a=; for i in 18080 18084 18086; do a="$a $i=$(curl -s -o /dev/null -m 2 -w %{http_code} http://127.0.0.1:$i/health)"; done
  ob "fn health 200 (others:$a) phase=$(systemctl is-active v100-phase)"
  # the first request loads fn-256k (about 43 s); in the background so ssh / gdm do not wait for it
  systemd-run --no-block --collect --unit=gpuoc-warm -p RuntimeMaxSec=300 /usr/bin/curl -s -o /dev/null -m 280 http://127.0.0.1:18082/v1/chat/completions \
    -H 'Content-Type: application/json' -d '{"model":"fn-256k","messages":[{"role":"user","content":"Say OK."}],"max_tokens":8,"temperature":0}' > /dev/null 2>&1
  [ "$(systemctl is-active gpuoc-guard.service)" = active ] || { ob "GPUOC_FAIL serve gpuoc-guard ended after the routers started ($(systemctl is-active gpuoc-guard.service)); its stop post stopped them"; exit 1; }
  if [ "$mode" = gpuoc ]; then
    x1=$(xid $V); x2=$(xid $PG); a=$(timeout 30 nvidia-smi --query-gpu=pci.bus_id,clocks.max.sm,clocks.max.mem --format=csv,noheader 2>&1 | grep -iE '23:00|2D:00' | tr '\n' ' ')
    ob "GPUOC_DONE uptime=$(up) s xid=$x1/$x2 max=$a"
  else
    ob "GPUOC_STOCK_DONE uptime=$(up) s why=$why"; logger -t gpuocboot -p daemon.warning "served in the stock clocks: $why"
  fi
}
on_exit() { [ "$GDM_MASKED" = 1 ] && { systemctl unmask --runtime gdm.service > /dev/null 2>&1; systemctl reset-failed gdm.service > /dev/null 2>&1; systemctl start --no-block gdm.service; ob "gdm unmasked, start queued"; }; }
exec 9> /run/gpuocboot.lock
flock -n 9 || { echo "gpuocboot: another run holds /run/gpuocboot.lock" >&2; exit 3; }
[ -e /run/gpuocboot.ran ] && { echo "gpuocboot: already ran in this boot ($(cat /run/gpuocboot.ran)); reboot to run it again" >&2; exit 0; }   # review 1, important 2
echo "$BOOT $(date +%T)" > /run/gpuocboot.ran
trap on_exit EXIT
trap 'ob "GPUOC_FAIL killed (unit timeout or stop) at $SECONDS s"; [ "$ATTEMPT" = 1 ] && reboot_stock "killed at $SECONDS s"; exit 1' TERM
ob "gpuocboot start boot=$BOOT poll=$POLL mode=always images=$VIMG,$PIMG"
[ -e /etc/gpuoc/always ] || { ob "GPUOC_SKIP /etc/gpuoc/always missing"; exit 0; }
for i in 1 2 3; do q=$(timeout 60 nvidia-smi --query-gpu=pci.bus_id,ecc.mode.current --format=csv,noheader 2>&1) && break; sleep 3; done   # review 2, minor 1
ob "ECC expected $ECCW (/etc/gpuoc/ecc)"
{ echo "$q" | grep -qi "^00000000:23:00.0, $ECCW" && echo "$q" | grep -qi "^00000000:2D:00.0, $ECCW"; } || { ob "GPUOC_SKIP ECC is not $ECCW on both cards (nothing done): $(echo "$q" | tr '\n' ' ')"; logger -t gpuocboot -p daemon.crit "GPUOC_SKIP: ECC is not $ECCW on both cards, routers not started"; exit 0; }
systemctl mask --runtime gdm.service > /dev/null 2>&1 && GDM_MASKED=1; ob "gdm masked --runtime ($GDM_MASKED)"
mkdir -p "$ST"
FB=
FAILS=$(cat "$ST/fails" 2>/dev/null); [[ "$FAILS" =~ ^[0-9]+$ ]] || FAILS=0
if [ -e "$ST/attempt" ]; then
  prev=$(cat "$ST/attempt" 2>/dev/null)
  if [ "$prev" != "$BOOT" ]; then
    FAILS=$((FAILS + 1)); echo "$FAILS" > "$ST/fails"; mv -f "$ST/attempt" "$ST/attempt.unfinished-$(date +%m%d-%H%M%S)"
    FB="the attempt of boot $prev did not finish (fails in a row: $FAILS)"
    [ "$FAILS" -ge 2 ] && echo "$(date '+%F %T') $FAILS attempts in a row did not finish (last boot $prev)" >> "$ST/hold"
    sync -f "$ST"
  fi
fi
[ -z "$FB" ] && [ -e "$ST/hold" ] && FB="hold: $(tail -n 1 "$ST/hold")"
if [ -z "$FB" ]; then   # review 1, important 3: the chain's pattern tests start from cool cards
  coolwait; ob "cards at ${T:-?} C before the chain"
  { [ -n "$T" ] && [ "$T" -le 33 ]; } || FB="cards at ${T:-unreadable} C after 120 s (> 33)"
fi
[ -z "$FB" ] && ! [ -d "$MAINT" ] && ! cp -a "$ST/gpu-maint" "$MAINT" && FB="cannot copy the gpu-maint template $ST/gpu-maint"
if [ -n "$FB" ]; then ob "stock: $FB"; serve stock "$FB"; exit 0; fi
[[ "$POLL" =~ ^(1|0\.[0-9]{1,3})$ ]] && awk -v p="$POLL" 'BEGIN { exit (p >= 0.05 && p <= 1) ? 0 : 1 }' || { ob "stock: bad GPUOC_RT_POLL '$POLL'"; serve stock "bad GPUOC_RT_POLL"; exit 0; }
echo "$BOOT" > "$ST/attempt" && sync -f "$ST" || { ob "stock: cannot write $ST/attempt"; serve stock "cannot write the attempt"; exit 0; }
ATTEMPT=1
ob "attempt written ($ST/attempt), fails before=$FAILS, gpu-maint flag $(ls -d $MAINT 2>/dev/null)"
MK=/run/gpuocboot.marker; touch -d "@$(( $(date +%s) - 2 ))" "$MK"   # dated 2 s back instead of sleep 1.1 (fast form, 12-09)   # log files of this run are newer than the marker
# 1. the V100's image (the key is read at the V100's init; S-R in step 2 re-inits it with the key still in the table)
systemd-run --wait --collect --unit=gpuoc-swap -p RuntimeMaxSec=infinity bash $H/sr/vbo.sh swap override $VIMG > /dev/null 2>&1
f=$(newest_of_boot "$H/vbo-[0-9]*.log" "$MK"); o=$(tail -n 1 "$f" 2>/dev/null)
case "$o" in *"VBO_DONE swap override $VIMG"*) ;; *) fail swap "log '${f##*/}': $o" ;; esac
ms=$(timeout 60 nvidia-smi -i $V --query-gpu=clocks.max.sm --format=csv,noheader 2>&1); [ "$ms" = "1590 MHz" ] || fail swap "V100 max SM '$ms', not 1590 MHz"
ob "swap: $(echo "$o" | cut -c1-120)"
# 2. fastboot (S-R, m5a, 97); its poll interval for sr.sh / m5a.sh run_timed
timeout 1300 systemd-run --wait --collect --unit=fastboot -p RuntimeMaxSec=1200 --setenv=PG500_ECC=$ECCW --setenv=FB_RT_POLL=$POLL bash $H/sr/fastboot.sh > /dev/null 2>&1
f=$(newest_of_boot "$H/fastboot-*.log" "$MK"); r=$(tail -n 1 "$f" 2>/dev/null)
case "$r" in *FB_DONE*) ob "fastboot: $r" ;; *) fail fastboot "log '${f##*/}': $r" ;; esac
# 3. the PG500's image (after fastboot, never fastboot after it: the key is global).  Started only with >= 420 s of the unit's 720 s left, and
#    its own unit has no time limit (vbo.sh's inner limits apply): never cut between its key write and the write-back
[ "$SECONDS" -le 300 ] || fail pgswap "not started: $SECONDS s used of the 720 s (needs 420 s left)"   # review 2, important A: the cool wait (<= 120 s) comes first
systemd-run --wait --collect --unit=gpuoc-pgswap -p RuntimeMaxSec=infinity bash $H/sr/vbo.sh pgswap $PIMG $VIMG > /dev/null 2>&1
f=$(newest_of_boot "$H/vbo-[0-9]*.log" "$MK"); o=$(tail -n 1 "$f" 2>/dev/null)
case "$o" in *"VBO_DONE pgswap $PIMG"*) ob "pgswap: $(echo "$o" | cut -c1-120)" ;; *) fail pgswap "log '${f##*/}': $o" ;; esac
ps=$(timeout 60 nvidia-smi -i $PG --query-gpu=clocks.max.sm --format=csv,noheader 2>&1); [ "$ps" = "1590 MHz" ] || fail pgswap "PG500 max SM '$ps', not 1590 MHz"
# 4. the PG500 to 97
[ "$SECONDS" -le 520 ] || fail pg97 "not started: $SECONDS s used of the 720 s"
m=$(timeout 60 $U status --card $PG 2>&1 | tail -n 1)
case "$m" in *"metered 1309.5"*) ;; *) timeout 120 $U apply --ndiv 97 --card $PG > /dev/null 2>&1; m=$(timeout 60 $U status --card $PG 2>&1 | tail -n 1) ;; esac
case "$m" in *"metered 1309.5"*) ob "PG500 97: $m" ;; *) fail pg97 "$m" ;; esac
mv=$(timeout 60 $U status --card $V 2>&1 | tail -n 1); case "$mv" in *"metered 1309.5"*) ;; *) fail v97 "$mv" ;; esac
# 5. both cards at 97: whole-card pattern test, 3 passes each, in parallel (ECC off: every flipped bit counts)
hbmpair_cool hbm97; ob "hbmcheck 97: $HPMSG"
[ "${HPERR:-0}" = 1 ] && { echo "$(date '+%F %T') hbmcheck at 97 found errors: $HPMSG (log ${L##*/})" >> "$ST/hold"; sync -f "$ST"; }   # gpuoc stays off until the hold is moved away (see the header)
[ "$HP" = 0 ] || fail hbmcheck "$HPMSG"
x1=$(xid $V); x2=$(xid $PG); [ "$x1" = 0 ] && [ "$x2" = 0 ] || fail xid "V100 $x1 PG500 $x2"
sm=$(timeout 30 nvidia-smi --query-gpu=pci.bus_id,clocks.max.sm --format=csv,noheader 2>&1 | tr '\n' ' ')
echo "$sm" | grep -qi "23:00.0, 1590 MHz" && echo "$sm" | grep -qi "2D:00.0, 1590 MHz" || fail end "max_sm $sm"
# the chain passed: fails / last-ok first, the attempt last (review 1, minor 1); a failure in serve below never reboots
echo 0 > "$ST/fails" && echo "$BOOT $(date '+%F %T')" > "$ST/last-ok" && sync -f "$ST" && mv -f "$ST/attempt" /run/gpuoc-attempt.passed || fail state "cannot close the attempt in $ST"
ATTEMPT=0
serve gpuoc ""
