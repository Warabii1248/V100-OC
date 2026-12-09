#!/bin/bash
# gpuoccheck.sh (2026-12-04; root; run by gpuoc-check.timer): the daily pattern test of the gpuoc always form while it runs.
# Why: ECC is off, so a flipped bit in operation is never noticed; the boot test is the only other check (a periodic
# hbmcheck is the monitor).  Once a day, in 04:00-06:45 (every 15 min until it ran), when the routers are idle:
#   the gpu-maint flag on (qwen-route sends nothing) -> the four llama units stopped -> both cards empty -> cards <= 33 C ->
#   hbmcheck of both cards (3 passes, whole card, as gpuocboot.sh hbmpair: stopped at >= 62 C, >= 58 C rising 2 C in ~1 s, 2 unreadable reads;
#   a temperature stop waits for cool cards and tries once more) -> the flag off, the units started, fn health, a background warm request.
# Mismatches -> /var/lib/gpuoc/hold + logger crit + reboot (the next boot serves in the stock clocks and checks the cards first).
# A second temperature stop -> no verdict that day (logged), the routers back.
# Skips (nothing touched) unless: /etc/gpuoc/always, this boot passed the gpuoc chain (/run/gpuoc-attempt.passed), gpuoc-guard active and not
# tripped, v100-tune not running, no TCP connection on the router ports 18080-18090, both cards at 0 % for 5 reads, no llama log line in
# the last 10 min, and today's check not done yet (/var/lib/gpuoc/check-<date>).
# Log: one line per run appended to /var/lib/gpuoc/check.log; detail in $H/gpuoccheck-<date>-<HHMMSS>.log.  Last line GPUOCCHECK_<DONE|SKIP|FAIL|NOVERDICT>.
H=/opt/gpuoc; V=0000:23:00.0; PG=0000:2d:00.0; ST=/var/lib/gpuoc; MAINT=/var/lib/gpu-maint
ECCW=$(cat /etc/gpuoc/ecc 2>/dev/null | tr -d ' \r\n'); [ "$ECCW" = Enabled ] || ECCW=Disabled   # 2026-12-04: the declared ECC mode (as stage2.py ECC_EXPECT_PATH)
U4="llama-server llama-server-fn llama-server-tp llama-server-pg"
D=$(date +%Y%m%d); L=$H/gpuoccheck-$D-$(date +%H%M%S).log
STOPPED=0; REBOOTING=0; WAS=; FLAG=0
ob() { echo "$(date +%T.%3N) $*" >> "$L"; }
sum() { echo "$(date '+%F %T') $*" >> "$ST/check.log"; sync -f "$ST"; }
skip() {   # skips go to one small file, not a log per 15 min; the last window of the day without a check goes to the journal (review 4, minor)
  echo "$(date +%T) GPUOCCHECK_SKIP $*" >> $H/gpuoccheck-skips.log
  [ "$(date +%H%M)" -ge 0640 ] && [ ! -e "$ST/check-$D" ] && logger -t gpuoccheck -p daemon.warning "no pattern test today ($D): last skip: $*"
  exit 0; }
tmax() { command timeout -k 1 1 nvidia-smi --id=00000000:23:00.0,00000000:2D:00.0 --query-gpu=temperature.gpu,temperature.memory --format=csv,noheader,nounits 2>/dev/null \
    | tr ', ' '\n\n' | grep -E '^[0-9]+$' | sort -n | tail -n 1; }
coolwait() { local i; for i in $(seq 1 60); do T=$(tmax); [ -n "$T" ] && [ "$T" -le 33 ] && return 0; sleep 2; done; return 1; }
hbmpair() {   # the same as gpuocboot.sh hbmpair (keep the two alike)
  local p1 p2 t0 t mx=0 r1 r2 e1 e2 g1 g2 bad=0 rt= rv= ns
  HP=1; HPERR=0; HPHOT=0; HPMSG=
  hk() { kill -9 $p1 $p2 2>/dev/null; wait $p1 $p2 2>/dev/null; }
  env HOME=/home/gpuoc setpriv --reuid=gpuoc --regid=gpuoc --init-groups $H/hbmcheck $V 3 768 > $L.$1-v100 2>&1 9>&- & p1=$!
  env HOME=/home/gpuoc setpriv --reuid=gpuoc --regid=gpuoc --init-groups $H/hbmcheck $PG 3 768 > $L.$1-pg500 2>&1 9>&- & p2=$!
  t0=$SECONDS
  while kill -0 $p1 2>/dev/null || kill -0 $p2 2>/dev/null; do
    [ $((SECONDS - t0)) -ge 120 ] && { hk; HP=1; HPMSG="still running at 120 s"; return; }
    t=$(tmax); ns=$(date +%s%N)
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
  HPMSG="V100 rc=$r1 ${g1:-?} GiB errors=${e1:-?} | PG500 rc=$r2 ${g2:-?} GiB errors=${e2:-?} | max ${mx} C"
  { [ "${e1:-0}" != 0 ] || [ "${e2:-0}" != 0 ]; } && HPERR=1
  [ "$r1" = 0 ] && [ "$r2" = 0 ] && [ "${e1:-x}" = 0 ] && [ "${e2:-x}" = 0 ] && [ "${g1:-0}" -ge 28 ] && [ "${g2:-0}" -ge 28 ] && HP=0 || HP=1
  if [ "$ECCW" = Enabled ]; then   # ECC on: the pattern test sees corrected data; the counts of both cards are the verdict (any count = errors)
    local ec; ec=$(command timeout -k 5 30 nvidia-smi --id=00000000:23:00.0,00000000:2D:00.0 --query-gpu=pci.bus_id,ecc.errors.corrected.volatile.total,ecc.errors.uncorrected.volatile.total,retired_pages.pending --format=csv,noheader,nounits 2>&1 | tr -d ' ' | tr '\n' ' ')
    HPMSG="$HPMSG | ECC $ec"
    echo "$ec" | grep -qi "23:00.0,0,0,No" && echo "$ec" | grep -qi "2D:00.0,0,0,No" || { HPERR=1; HP=1; }
  fi
}
eccjudge() {   # ECC on: both cards' counts after a pattern test that stopped early (temperature); any count = errors (2026-12-04)
  [ "$ECCW" = Enabled ] || return 0
  local ec; ec=$(command timeout -k 5 30 nvidia-smi --id=00000000:23:00.0,00000000:2D:00.0 --query-gpu=pci.bus_id,ecc.errors.corrected.volatile.total,ecc.errors.uncorrected.volatile.total,retired_pages.pending --format=csv,noheader,nounits 2>&1 | tr -d ' ' | tr '\n' ' ')
  HPMSG="$HPMSG | ECC after the stop $ec"
  echo "$ec" | grep -qi "23:00.0,0,0,No" && echo "$ec" | grep -qi "2D:00.0,0,0,No" || { HPERR=1; HP=1; }
}
back() {   # the routers back (EXIT trap): gpuoc-guard first, then the units that ran before (WAS), the flag off, fn health, the warm request
  [ "$REBOOTING" = 0 ] || return
  if [ "$STOPPED" = 0 ]; then [ "$FLAG" = 1 ] && [ -d "$MAINT" ] && mv -f "$MAINT" "/run/gpuoc-gpu-maint.away-check-$(date +%H%M%S)"; return; fi
  [ -e /run/tempguard.tripped ] && mv -f /run/tempguard.tripped /run/tempguard.tripped.before-check-$(date +%H%M%S)
  systemctl start gpuoc-guard.service; local i
  for i in $(seq 1 80); do [ "$(systemctl is-active gpuoc-guard.service)" = active ] && grep -q "tempguard start" "$(ls -t $H/tempguard-[0-9]*.log | head -n 1)" 2>/dev/null && break; sleep 0.1; done
  [ "$(systemctl is-active gpuoc-guard.service)" = active ] || { ob "gpuoc-guard is not active: routers not started"; sum "routers NOT started (guard not active)"; logger -t gpuoccheck -p daemon.crit "gpuoc-guard not active after the check, routers not started"; return; }
  systemctl start $WAS
  [ -d "$MAINT" ] && mv -f "$MAINT" "/run/gpuoc-gpu-maint.away-check-$(date +%H%M%S)"
  local dl=$(( $(date +%s) + 60 ))
  until [ "$(curl -s -o /dev/null -m 1 -w %{http_code} http://127.0.0.1:18082/health)" = 200 ]; do [ "$(date +%s)" -ge "$dl" ] && { ob "fn not 200 after 60 s"; sum "fn not 200 after the check"; return; }; sleep 0.2; done
  systemd-run --no-block --collect --unit=gpuoc-warm-check -p RuntimeMaxSec=300 /usr/bin/curl -s -o /dev/null -m 280 http://127.0.0.1:18082/v1/chat/completions \
    -H 'Content-Type: application/json' -d '{"model":"fn-256k","messages":[{"role":"user","content":"Say OK."}],"max_tokens":8,"temperature":0}' > /dev/null 2>&1
  ob "routers back, fn health 200"
}
exec 9> /run/gpuoccheck.lock; flock -n 9 || skip "another check runs"
[ -e "$ST/check-$D" ] && exit 0
[ -e /etc/gpuoc/always ] || skip "/etc/gpuoc/always missing"
[ -e /run/gpuoc-attempt.passed ] || skip "this boot did not pass the gpuoc chain (stock clocks or not run)"
[ "$(systemctl is-active gpuoc-guard.service)" = active ] && [ ! -e /run/tempguard.tripped ] || skip "gpuoc-guard not active or tripped"
[ -d "$MAINT" ] && skip "$MAINT exists (another maintenance holds the cards)"   # review 4, important 1
for u in $U4; do [ "$(systemctl is-active $u)" = active ] && WAS="$WAS $u"; done
case "$WAS" in *llama-server-fn*) ;; *) skip "llama-server-fn is not active (units active:${WAS:- none})" ;; esac
systemctl is-active -q v100-tune && skip "v100-tune runs"
flock -n /run/gpuocboot.lock true || skip "gpuocboot runs"
c=$(ss -Htn state established '( sport >= :18080 and sport <= :18090 )' 2>/dev/null | wc -l); [ "$c" = 0 ] || skip "$c connection(s) on the router ports"
n=$(journalctl -u llama-server -u llama-server-fn -u llama-server-tp -u llama-server-pg --since -10min -q --no-pager 2>/dev/null | wc -l); [ "$n" = 0 ] || skip "$n llama log line(s) in the last 10 min"
for i in 1 2 3 4 5; do u=$(timeout 10 nvidia-smi --id=00000000:23:00.0,00000000:2D:00.0 --query-gpu=utilization.gpu --format=csv,noheader,nounits 2>/dev/null | tr -d ' ' | paste -sd+); [ "$u" = "0+0" ] || skip "GPU utilization '$u'"; sleep 1; done
ob "gpuoccheck start boot=$(cat /proc/sys/kernel/random/boot_id)"
trap back EXIT
trap 'ob "GPUOCCHECK_FAIL killed"; sum "killed"; exit 1' TERM
[ -d "$MAINT" ] || { cp -a "$ST/gpu-maint" "$MAINT" && FLAG=1; } || { ob "GPUOCCHECK_FAIL cannot put the gpu-maint flag"; sum "FAIL flag"; exit 1; }
c=$(ss -Htn state established '( sport >= :18080 and sport <= :18090 )' 2>/dev/null | wc -l)   # again, with the flag on (review 4, minor)
[ "$c" = 0 ] || { mv -f "$MAINT" "/run/gpuoc-gpu-maint.away-check-$(date +%H%M%S)"; trap - EXIT; ob "GPUOCCHECK_SKIP $c connection(s) after the flag"; skip "$c connection(s) after the flag"; }
touch "$ST/check-$D"; sync -f "$ST"   # one try a day, whatever happens below
# gpuoc-guard off during the test (review 4, important 2: its reads and the test's reads overlap; a trip would hold gpuoc and mask the routers).
# hbmpair stops at 62 C itself.  Its ExecStopPost stops the llama units too (tempguard-stoppost.sh); back() starts the guard first.
STOPPED=1; systemctl stop gpuoc-guard.service; systemctl stop $U4
for i in $(seq 1 30); do a=$(timeout 10 nvidia-smi --id=00000000:23:00.0,00000000:2D:00.0 --query-compute-apps=pid --format=csv,noheader 2>/dev/null | grep -c '[0-9]'); [ "$a" = 0 ] && break; sleep 1; done
[ "$a" = 0 ] || { ob "GPUOCCHECK_FAIL $a compute process(es) left after 30 s"; sum "FAIL processes left"; exit 1; }
coolwait; ob "cards at ${T:-?} C"
hbmpair chk; ob "hbmcheck: $HPMSG"
if [ "$HP" != 0 ] && [ "$HPHOT" = 1 ]; then coolwait; ob "once more from ${T:-?} C"; hbmpair chk2; ob "hbmcheck: $HPMSG"; fi
[ "$HP" != 0 ] && [ "$HPHOT" = 1 ] && { eccjudge; ob "hbmcheck after two temperature stops: $HPMSG"; }
x=$(journalctl -k -b -q --no-pager 2>/dev/null | grep -cE "NVRM: Xid \(PCI:0000:(23|2d):00")
if [ "$HPERR" = 1 ] || [ "$x" != 0 ]; then
  echo "$(date '+%F %T') gpuoccheck: $HPMSG xid=$x (log ${L##*/})" >> "$ST/hold"; sync -f "$ST"
  ob "GPUOCCHECK_FAIL errors or Xid: hold written, rebooting to the stock clocks"; sum "FAIL $HPMSG xid=$x -> hold, reboot"
  logger -t gpuoccheck -p daemon.crit "pattern test errors or Xid in operation: $HPMSG xid=$x; gpuoc on hold, rebooting"
  REBOOTING=1; systemctl reboot --no-block; exit 1
fi
if [ "$HP" != 0 ]; then ob "GPUOCCHECK_NOVERDICT $HPMSG"; sum "NOVERDICT $HPMSG"; exit 0; fi
ob "GPUOCCHECK_DONE $HPMSG xid=$x"; sum "DONE $HPMSG xid=$x"
