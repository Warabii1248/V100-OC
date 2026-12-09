#!/bin/bash
# sr.sh (2026-12-02, S-R draft 1): root, run detached on the sub PC, for the V100 only (0000:23:00.0):
#   systemd-run --unit=sr -p RuntimeMaxSec=1500 -p TimeoutStopSec=300 -p KillMode=mixed bash <dir>/sr.sh [--dry-run]     (srbar.py is read from the same folder)
# S-R: make the V100's devinit (the RM's POST) run at 1107 MHz without changing the VBIOS: unbind the V100 from nvidia, secondary bus reset (back to
# pre-POST), 0x0015B4 <- 0x00015202 by BAR0 (the VBIOS devinit copies a non-zero 0x15B4 into the HBM PLL coefficient 0x98BC98 right after it wrote
# 0x00014102 = 877.5 MHz; results/ext/cprime-feasibility.md 0, 1.1), bind to nvidia again, `nvidia-smi -pm 1` (the RM's first open = the POST), read the result.
# S0 preconditions (any miss: nothing is changed, last line SR_REFUSED)  S1 release nvidia's hold + unbind  S2 reset  S3 BAR0 write
# S4 bind + persistence + nvidia_drm back (this is also the way back from any stop)  S5 read the result.
# Last line of the log: SR_DONE mclk=.. scratch=.. ninewords=.. xid=.. | SR_FAIL <stage> <why> REBOOT_NEEDED|REBOOT_NOT_NEEDED | SR_REFUSED <names> <detail>
# (--dry-run: S0 for real, read only; the commands of every other stage are only written to the log; last line SR_DRYRUN_DONE or SR_REFUSED).
# REBOOT_NEEDED = the V100 / nvidia is not back in the form it had at the start (a step reached its time limit = probably a D-state child, a bind or the RM
# init failed, ...).  This script never reboots by itself; the operator does.  Writes to the GPU: 0x0015B4 only (srbar.py guards it).
# Other writes: sysfs (nvidia unbind/bind, reset, reset_method, power/control, vtcon bind), rmmod / modprobe nvidia_drm, nvidia-smi -pm 0/1.
set -u
H=${SR_DIR:-/opt/gpuoc}
SRD=$(cd "$(dirname "$0")" && pwd)
BAR="python3 -I -B $SRD/srbar.py"
BDF=0000:23:00.0
PGBDF=0000:2d:00.0
BRIDGE=0000:21:01.0
SYSPCI=/sys/bus/pci/devices
MODDIR=/sys/module/nvidia_drm
VTDIR=/sys/class/vtconsole
NVPROC=/proc/driver/nvidia/gpus
UNLOCK=/usr/local/sbin/v100-unlock
MAINT=/var/lib/gpu-maint
VALUE=0x00015202
SIX="llama-server llama-server-fn llama-server-tp llama-server-pg v100-phase hbm-oc v100-tune v100-fan"   # none may be active (units of the test form; v100-fan opens the V100 by nvidia-smi)
# time limits in seconds (every one with kill -9 at the limit; a limit reached = HUNG = REBOOT_NEEDED)
L_SMI=60; L_PM=240; L_HOLD=30; L_VT=10; L_RMMOD=60; L_UNBIND=60; L_RESET=90; L_CFG=15; L_BAR=30; L_BIND=60; L_MODPROBE=120; L_XID=30; L_UNLOCK=60

DRY=0; [ "${1:-}" = "--dry-run" ] && DRY=1
STAMP=$(date +%H%M%S)
T0=$(date +%s)
mkdir -p "$H" 2>/dev/null
L=$H/sr-$STAMP.log
CUR=S0; FINISHED=; FINAL=; HUNG=; UNSAFE=; TOUCHED=; UNBOUND=; PM_WAS=; DRM_OFF=; DRM_MODESET=; DRM_FBDEV=; FBCON_OFF=; RESTORED=
PC_V100_OLD=; PC_BR_OLD=; RM_OLD=; RM_CHANGED=; FAIL_STAGE=; FAIL_WHY=; DONE_LINE=; XID0=-1; REF=; REFD=; OUT=

# The sub PC's timeout is uutils coreutils 0.10.0: without -k it waits for the child after its signal; so every timeout gets -k 10 (m5a.sh 55-57).
timeout() { command timeout -k 10 "$@"; }
RT_POLL=${SR_RT_POLL:-1}   # 2026-12-03 (o210 fast boot): run_timed's poll interval (s); unset = 1 as before; 0.05..1
[[ "$RT_POLL" =~ ^(1|0\.[0-9]{1,3})$ ]] && awk -v p="$RT_POLL" 'BEGIN { exit (p >= 0.05 && p <= 1) ? 0 : 1 }' || { echo "sr: bad SR_RT_POLL '$RT_POLL' (0.05..1)" >&2; exit 2; }
log() { echo "$(date +%T.%3N) $*" >> "$L"; sync "$L"; }              # one line per event, fsynced (stage2-run-hang-2126.md 26: a host hang lost the unsynced log)

# run_timed <limit s> <out file> cmd...: in the background, kill -0 once a second, at the limit kill -9 and give up (never waited for: a child in D state
# would block wait).  rc 124 = limit.  (m5a.sh 68-81)
run_timed() {
  local to=$1 out=$2 pid t0=$SECONDS; shift 2
  "$@" > "$out" 2>&1 &
  pid=$!
  while kill -0 "$pid" 2>/dev/null; do
    sleep "$RT_POLL"
    if [ $((SECONDS - t0)) -ge "$to" ]; then kill -9 "$pid" 2>/dev/null; log "LIMIT ${to}s reached, given up: $*"; return 124; fi
  done
  wait "$pid"
}
# act <label> <limit s> cmd...: run with a limit and log rc and the first 300 bytes of its output (OUT); --dry-run: only log the command.  A limit = HUNG.
act() {
  local label=$1 to=$2 rc; shift 2
  if [ "$DRY" = 1 ]; then log "DRYRUN $CUR $label (limit ${to}s): $*"; OUT=; return 0; fi
  run_timed "$to" "$H/sr-$STAMP.$label.out" "$@"; rc=$?
  OUT=$(head -c 300 "$H/sr-$STAMP.$label.out" 2>/dev/null | tr '\n' ' ')
  log "$CUR $label rc=$rc out='$OUT'"
  [ "$rc" = 124 ] && HUNG="${HUNG:+$HUNG,}$label"
  return $rc
}
klog() { { echo "[klog $1]"; timeout 30 journalctl -k -b --no-pager -q --since "@$T0" 2>/dev/null | grep -E 'NVRM|nvidia|Xid' | tail -n 40; } >> "$L"; sync "$L"; }
xid_count() { local d; d=$(timeout "$L_XID" journalctl -k -b --no-pager -q 2>/dev/null) || { echo -1; return; }; printf '%s\n' "$d" | grep -c "NVRM: Xid (PCI:0000:23:00"; }
rminit_fail_count() { timeout "$L_XID" journalctl -k -b --no-pager -q --since "@$T0" 2>/dev/null | grep -c "RmInitAdapter failed"; }
drv_of() { local d; d=$(readlink "$SYSPCI/$1/driver" 2>/dev/null) && echo "${d##*/}" || echo none; }
kmod() { [ -d "$MODDIR" ] && echo "loaded(refcnt $(cat "$MODDIR/refcnt" 2>/dev/null))" || echo unloaded; }
fbcons() { local v out=; for v in "$VTDIR"/vtcon*; do [ -e "$v" ] && out="$out ${v##*/}:$(tr ' ' '_' < "$v/name" 2>/dev/null):$(cat "$v/bind" 2>/dev/null)"; done; echo "${out# }"; }
metered() {   # the HBM clock v100-unlock status meters for 23:00.0 (resource0 only); empty when not exactly one line (m5a.sh 151-153)
  timeout "$L_UNLOCK" "$UNLOCK" status 2>&1 | awk 'index(tolower($0), "23:00.0") && match($0, /metered [0-9]+(\.[0-9]+)?/) { print substr($0, RSTART + 8, RLENGTH - 8); n++ } END { exit (n == 1) ? 0 : 1 }'
}
near() { awk -v a="$1" -v t="$2" 'BEGIN { d = a - t; exit (a != "" && d < 0.05 && d > -0.05) ? 0 : 1 }'; }
# holders: every process with an fd on /dev/nvidia0 or on the V100's DRM nodes, or a mapping of /dev/nvidia0 (m5a.sh 116-127); persistenced is told apart
DRMNODES=$(ls $SYSPCI/$BDF/drm/ 2>/dev/null | grep -E '^(card|renderD)[0-9]+$' | sed 's|^|/dev/dri/|' | tr '\n' ' ')
holders() {
  local out= f p n mf rc
  for n in /dev/nvidia0 $DRMNODES; do
    for f in $(find /proc/[0-9]*/fd -maxdepth 1 \( -lname "$n" -o -lname "$n (deleted)" \) 2>/dev/null); do p=${f#/proc/}; p=${p%%/*}; out="$out $p:$(cat /proc/$p/comm 2>/dev/null)@${n##*/}"; done
  done
  mf=$(timeout 20 grep -l -E ' /dev/nvidia0( \(deleted\))?$' /proc/[0-9]*/maps 2>/dev/null); rc=$?
  case "$rc" in 124|137) out="$out maps-read-limit:rc$rc" ;; esac
  for f in $mf; do p=${f#/proc/}; p=${p%%/*}; out="$out $p:$(cat /proc/$p/comm 2>/dev/null)@map"; done
  echo "${out# }"
}
holders_other() { local h; for h in $(holders); do case "$h" in *:nvidia-persiste@*) ;; *) echo "$h" ;; esac; done | tr '\n' ' '; }
drm_holders() {   # every process with an fd on any /dev/dri node (rmmod nvidia_drm needs it unused; m5a.sh 146-150)
  local out= f p
  for f in $(find /proc/[0-9]*/fd -maxdepth 1 -lname '/dev/dri/*' 2>/dev/null); do p=${f#/proc/}; p=${p%%/*}; out="$out $p:$(cat /proc/$p/comm 2>/dev/null)@$(readlink "$f" 2>/dev/null | sed 's|^/dev/dri/||')"; done
  echo "${out# }"
}
rw() { if [ -n "$UNSAFE" ] || [ -n "$HUNG" ]; then echo REBOOT_NEEDED; else echo REBOOT_NOT_NEEDED; fi; }

# fail <stage> <why> [unsafe]: record the verdict and leave; the EXIT trap runs the way back (restore) and writes the last line
fail() { FAIL_STAGE=$1; FAIL_WHY=$2; [ "${3:-}" = unsafe ] && UNSAFE=1; log "FAIL $1 $2"; exit 4; }
chk() { REF="$REF ${1}"; REFD="$REFD; $1: $2"; log "S0 REFUSE-CHECK $1: $2"; }

# ================================================================================================ S4: the way back (also after any stop)
restore() {
  [ -n "$RESTORED" ] && return 0
  RESTORED=1
  CUR=S4
  log "S4 restore start (unbound=${UNBOUND:-no} pm_was=${PM_WAS:-no} drm_off=${DRM_OFF:-no} fbcon_off='${FBCON_OFF# }' hung=${HUNG:-no} dry=$DRY)"
  if [ -n "$HUNG" ]; then UNSAFE=1; log "S4 restore skipped: a step is stuck at its limit ($HUNG); the card / nvidia is not touched again"; return 1; fi
  if [ -n "$UNBOUND" ]; then
    act bind "$L_BIND" sh -c "echo $BDF > /sys/bus/pci/drivers/nvidia/bind"
    if [ "$DRY" != 1 ] && [ "$(drv_of $BDF)" != nvidia ]; then UNSAFE=1; log "S4 the V100 is not bound to nvidia after the bind (driver $(drv_of $BDF))"; klog bind; return 1; fi
    UNBOUND=
  fi
  # the first open of the V100 after the bind = the RM init (= the POST when the card was reset).  persistence at once (PORTING-2026-09-08 409: without it the RM
  # cannot re-init after a teardown, RmInitAdapter 0x22:0x40:897).  nvidia_drm is still unloaded here, so the bind itself did not start the RM (m5-rm-hold-research 314).
  local rc
  act pm1 "$L_PM" nvidia-smi -i "$BDF" -pm 1; rc=$?
  klog pm1
  if [ "$rc" != 0 ] || [ "$(rminit_fail_count)" != 0 ]; then
    UNSAFE=1; log "S4 nvidia-smi -pm 1 rc=$rc, RmInitAdapter failures since the start: $(rminit_fail_count): the V100's RM is not up; nvidia_drm is NOT reloaded (m5-rm-hold-research 241: a stuck init hangs modprobe and blocks the other GPUs)"
    return 1
  fi
  if [ -n "$DRM_OFF" ]; then
    act modprobe "$L_MODPROBE" modprobe nvidia_drm modeset="$DRM_MODESET" ${DRM_FBDEV:+fbdev=$DRM_FBDEV}; rc=$?
    [ "$rc" = 0 ] || { UNSAFE=1; log "S4 modprobe nvidia_drm failed (rc=$rc)"; klog modprobe; return 1; }
    [ "$DRY" = 1 ] || log "S4 nvidia_drm $(kmod)"
    DRM_OFF=
  fi
  local v
  for v in $FBCON_OFF; do
    # after the nvidia_drm teardown + reload the framebuffer console can re-appear under a new vtcon index, so the one we unbound is gone; a vanished node is not a restore failure
    [ -e "$VTDIR/$v/bind" ] || { log "S4 vtcon $v is gone (nvidia_drm reload may re-create the console under a new index); not counted as a failure, consoles are logged at the end"; continue; }
    act "vtcon-$v" "$L_VT" sh -c "echo 1 > $VTDIR/$v/bind"; rc=$?
    [ "$rc" = 0 ] || { UNSAFE=1; log "S4 vtcon bind of $v failed (rc=$rc)"; return 1; }
  done
  FBCON_OFF=
  [ -n "$RM_CHANGED" ] && { act reset_method-back "$L_CFG" sh -c "echo '$RM_OLD' > $SYSPCI/$BDF/reset_method"; RM_CHANGED=; }
  [ -n "$PC_V100_OLD" ] && [ "$PC_V100_OLD" != on ] && act pc-v100-back "$L_CFG" sh -c "echo $PC_V100_OLD > $SYSPCI/$BDF/power/control"
  [ -n "$PC_BR_OLD" ] && [ "$PC_BR_OLD" != on ] && act pc-bridge-back "$L_CFG" sh -c "echo $PC_BR_OLD > $SYSPCI/$BRIDGE/power/control"
  log "S4 restore done: V100 driver $(drv_of $BDF), nvidia_drm $(kmod), consoles $(fbcons)"
  return 0
}

finish() {   # EXIT trap
  local rc=$?
  [ -n "$FINISHED" ] && return 0
  FINISHED=1
  trap ':' TERM INT HUP
  [ -n "$FINAL" ] && return 0
  if [ -z "$FAIL_STAGE" ] && [ -z "$DONE_LINE" ]; then FAIL_STAGE=$CUR; FAIL_WHY="exit-without-verdict(rc=$rc)"; fi
  [ -n "$TOUCHED" ] && restore
  if [ -n "$FAIL_STAGE" ]; then log "SR_FAIL $FAIL_STAGE $FAIL_WHY $(rw)"
  elif [ -n "$UNSAFE" ] || [ -n "$HUNG" ]; then log "SR_FAIL S4 not-back-in-the-start-form $(rw)"
  else log "$DONE_LINE"; fi
}
trap 'finish' EXIT
trap 'log "signal received"; exit 3' TERM INT HUP

# ================================================================================================ S0: preconditions (read only; every miss is listed, nothing is changed)
log "sr start dry=$DRY dir=$SRD boot $(cat /proc/sys/kernel/random/boot_id 2>/dev/null)"
log "S0 plan: V100 $BDF (PG500 $PGBDF is not touched), value $VALUE for 0x0015B4"
[ "$(id -u)" = 0 ] || chk NOT_ROOT "uid $(id -u)"
for f in "$SRD/srbar.py" "$UNLOCK"; do [ -e "$f" ] || chk MISSING_FILE "$f"; done
for c in python3 nvidia-smi journalctl modprobe rmmod flock; do command -v "$c" > /dev/null 2>&1 || chk MISSING_TOOL "$c"; done
if { exec 9> /run/sr-v100.lock; } 2>/dev/null; then flock -n 9 || chk SR_RUNNING "another sr.sh holds /run/sr-v100.lock"; else chk NO_LOCK "cannot open /run/sr-v100.lock"; fi
[ "$(cat $SYSPCI/$BDF/vendor 2>/dev/null):$(cat $SYSPCI/$BDF/device 2>/dev/null)" = "0x10de:0x1db6" ] || chk PCI_ID "$BDF is not 10de:1db6"
[ "$(drv_of $BDF)" = nvidia ] || chk V100_NOT_NVIDIA "driver of $BDF is $(drv_of $BDF)"
n=$(ls $SYSPCI | grep -c '^0000:23:'); [ "$n" = 1 ] || chk BUS_NOT_ALONE "$n function(s) on bus 23 (a bus reset needs the V100 alone)"
log "S0 reset_method of V100 '$(cat $SYSPCI/$BDF/reset_method 2>&1)', PG500 driver $(drv_of $PGBDF), power/control V100 $(cat $SYSPCI/$BDF/power/control 2>&1) bridge $(cat $SYSPCI/$BRIDGE/power/control 2>&1) power_state $(cat $SYSPCI/$BDF/power_state 2>&1)"
run_timed "$L_SMI" "$H/sr-$STAMP.s0smi" nvidia-smi -i "$BDF" --query-gpu=ecc.mode.current,persistence_mode,clocks.mem --format=csv,noheader; rc=$?
log "S0 nvidia-smi rc=$rc '$(tr '\n' ' ' < "$H/sr-$STAMP.s0smi")'"
em=$(awk -F', *' '{ print $1 }' "$H/sr-$STAMP.s0smi" | tr -d ' \r' | head -n 1); pmw=$(awk -F', *' '{ print $2 }' "$H/sr-$STAMP.s0smi" | tr -d ' \r' | head -n 1)
ECCW=$(cat /etc/gpuoc/ecc 2>/dev/null | tr -d ' \r\n'); [ "$ECCW" = Enabled ] || ECCW=Disabled   # 2026-12-04: the declared ECC mode (as stage2.py ECC_EXPECT_PATH)
[ "$rc" = 0 ] && [ "$em" = "$ECCW" ] || chk ECC_NOT_DISABLED "ecc.mode.current '$em' rc=$rc (expected $ECCW, /etc/gpuoc/ecc)"
PM_WAS=; [ "$pmw" = Enabled ] && PM_WAS=1
run_timed "$L_SMI" "$H/sr-$STAMP.s0apps" nvidia-smi -i "$BDF" --query-compute-apps=pid,process_name --format=csv,noheader; rc=$?
{ [ "$rc" = 0 ] && [ ! -s "$H/sr-$STAMP.s0apps" ]; } || chk CUDA_PROCESS "compute apps rc=$rc: $(tr '\n' ' ' < "$H/sr-$STAMP.s0apps" | cut -c1-120)"
[ -d "$MAINT" ] || chk NO_GPU_MAINT "$MAINT is missing"
ho=$(holders_other); [ -z "$ho" ] || chk V100_HOLDER "processes holding /dev/nvidia0 or the V100's DRM nodes (persistenced excepted): $ho"
hp=$(ps -u gpuoc -o pid=,args= 2>/dev/null | grep '[h]ostdeck-agent' | cut -c1-80 | tr '\n' ';'); [ -z "$hp" ] || chk HOSTDECK_AGENT_PRESENT "hostdeck-agent (the hostdeck screen / eNebula open all three GPUs by NVML and reconnect within 10 s; run-m5a.sh 17-19 counts it the same way): $hp"
if [ -d "$MODDIR" ]; then dh=$(drm_holders); [ -z "$dh" ] || chk DRM_HOLDER "processes on /dev/dri (gdm?): $dh"; fi
for u in $SIX; do a=$(timeout 20 systemctl is-active "$u" 2>/dev/null | head -n 1); case "$a" in active|activating|reloading) chk V100_UNIT_ACTIVE "$u is $a" ;; esac; done
XID0=$(xid_count); [ "$XID0" -ge 0 ] 2>/dev/null || chk XID_UNREADABLE "V100 Xid count '$XID0'"
o=$($BAR read15b4 "$BDF" 2>&1); rc=$?; log "S0 srbar read15b4 rc=$rc $o"
s15=$(echo "$o" | sed -n 's/.*s15b4=\([0-9a-f]*\).*/\1/p')
{ [ "$rc" = 0 ] && [ "$s15" = 00000000 ]; } || chk SCRATCH_NOT_ZERO "0x15B4 is '$s15' (srbar rc=$rc), not 0"
m=$(metered); log "S0 v100-unlock metered '$m'"; near "$m" 877.5 || chk CLOCK_NOT_877 "metered '$m', not 877.5"
log "S0 holders(all)=[$(holders)] XID0=$XID0 persistence_was=${PM_WAS:-no} nvidia_drm $(kmod) consoles $(fbcons)"
if [ -n "$REF" ]; then
  FINAL=1; log "SR_REFUSED $(echo $REF | tr ' ' ',') ${REFD#; }"; exit 2
fi
log "S0 OK"

# ================================================================================================ S1: release nvidia's hold on the V100, unbind
CUR=S1; TOUCHED=1
PC_V100_OLD=$(cat $SYSPCI/$BDF/power/control 2>/dev/null); PC_BR_OLD=$(cat $SYSPCI/$BRIDGE/power/control 2>/dev/null)
# a V100 without a driver may be put to D3 by runtime PM: BAR0 then reads 0xFFFFFFFF (m5-local-facts.md 20)
[ "$PC_V100_OLD" = on ] || act pc-v100 "$L_CFG" sh -c "echo on > $SYSPCI/$BDF/power/control"
[ "$PC_BR_OLD" = on ] || act pc-bridge "$L_CFG" sh -c "echo on > $SYSPCI/$BRIDGE/power/control"
if [ -n "$PM_WAS" ]; then
  act pm0 "$L_SMI" nvidia-smi -i "$BDF" -pm 0 || fail S1 "pm0-failed: $OUT"
fi
# every other holder must be gone: an unbind with a holder never returns (m5-research.md 7, 167: not even with a timeout)
t0=$SECONDS
while [ "$DRY" != 1 ]; do
  ho=$(holders_other); [ -z "$ho" ] && break
  [ $((SECONDS - t0)) -ge "$L_HOLD" ] && fail S1 "holders-left: $ho"
  sleep 2
done
if [ -d "$MODDIR" ]; then   # m5a's form R: nvidia_drm keeps a usage count on the V100 and its bind would start the RM (m5-rm-hold-research.md 37, 231, 314)
  DRM_MODESET=$(cat $MODDIR/parameters/modeset 2>/dev/null); DRM_FBDEV=$(cat $MODDIR/parameters/fbdev 2>/dev/null)
  log "S1 nvidia_drm $(kmod) modeset=$DRM_MODESET fbdev=${DRM_FBDEV:-none} consoles $(fbcons)"
  t0=$SECONDS
  while [ "$DRY" != 1 ]; do
    rf=$(cat "$MODDIR/refcnt" 2>/dev/null); dh=$(drm_holders)
    [ "$rf" = 0 ] && [ -z "$dh" ] && break
    [ $((SECONDS - t0)) -ge "$L_HOLD" ] && fail S1 "nvidia_drm-in-use: refcnt '$rf' /dev/dri holders [$dh]"
    sleep 2
  done
  for v in "$VTDIR"/vtcon*; do
    [ -e "$v" ] || continue
    [ "$(cat "$v/name" 2>/dev/null)" = "(M) frame buffer device" ] && [ "$(cat "$v/bind" 2>/dev/null)" = 1 ] || continue
    FBCON_OFF="$FBCON_OFF ${v##*/}"
    act "vtcon-off-${v##*/}" "$L_VT" sh -c "echo 0 > $v/bind" || fail S1 "vtcon-unbind-failed ${v##*/}: $OUT"   # m5a.sh 207-213
  done
  DRM_OFF=1
  act rmmod "$L_RMMOD" rmmod nvidia_drm || fail S1 "rmmod-nvidia_drm-failed: $OUT"
  [ "$DRY" = 1 ] || { [ -d "$MODDIR" ] && fail S1 "nvidia_drm-still-loaded"; }
fi
[ "$DRY" = 1 ] || log "S1 vbios field of the V100 now: '$(sed -n 's/^Video BIOS:[[:space:]]*//p' $NVPROC/$BDF/information 2>/dev/null)' holders_other=[$(holders_other)]"
UNBOUND=1
act unbind "$L_UNBIND" sh -c "echo $BDF > /sys/bus/pci/drivers/nvidia/unbind"; rc=$?
if [ "$rc" != 0 ]; then
  [ -z "$HUNG" ] && [ "$(drv_of $BDF)" = nvidia ] && UNBOUND=          # refused without a change: nothing to bind again
  fail S1 "unbind-failed rc=$rc: $OUT"
fi
if [ "$DRY" != 1 ]; then
  [ "$(drv_of $BDF)" = none ] || fail S1 "still-bound driver=$(drv_of $BDF)"
  klog unbind
  [ "$(drv_of $PGBDF)" = nvidia ] || fail S1 "pg500-lost: driver of $PGBDF is $(drv_of $PGBDF)" unsafe
  act pg500-smi "$L_SMI" nvidia-smi -i "$PGBDF" --query-gpu=name --format=csv,noheader || fail S1 "pg500-not-answering: $OUT" unsafe
fi
log "S1 done: V100 driver $(drv_of $BDF), PG500 driver $(drv_of $PGBDF)"

# ================================================================================================ S2: secondary bus reset
CUR=S2
RM_OLD=$(cat $SYSPCI/$BDF/reset_method 2>/dev/null); log "S2 reset_method of the V100: '$RM_OLD'"
case " $RM_OLD " in
  *" bus "*) ;;
  *) fail S2 "no-bus-reset (reset_method '$RM_OLD')" ;;
esac
if [ "$RM_OLD" != bus ]; then RM_CHANGED=1; act reset_method-bus "$L_CFG" sh -c "echo bus > $SYSPCI/$BDF/reset_method" || fail S2 "reset_method-write-failed: $OUT"; fi
act reset "$L_RESET" sh -c "echo 1 > $SYSPCI/$BDF/reset" || fail S2 "reset-failed rc=$?: $OUT" unsafe
if [ "$DRY" != 1 ]; then
  sleep 1
  o=$($BAR cfg "$BDF" 2>&1); rc=$?; log "S2 config after the reset rc=$rc $o"
  [ "$rc" = 0 ] || fail S2 "config-unreadable-after-reset: $o" unsafe
  case "$o" in *vendor=10de\ device=1db6*) ;; *) fail S2 "config-ids-wrong-after-reset: $o" unsafe ;; esac
  log "S2 power_state $(cat $SYSPCI/$BDF/power_state 2>&1)"
else
  log "DRYRUN S2 cfg (limit ${L_CFG}s): $BAR cfg $BDF   # vendor 10de device 1db6 must read after the reset"
fi

# ================================================================================================ S3: BAR0 before the POST
CUR=S3
act memen "$L_CFG" $BAR memen "$BDF" || fail S3 "memory-enable-failed: $OUT" unsafe          # COMMAND bit 1 only (CMP100-210 unlock_all.sh 85-88)
act pre "$L_BAR" $BAR pre "$BDF" || fail S3 "pre-read-failed: $OUT" unsafe                  # PMC_BOOT_0, 0x15B4, 0x200, 0x2240C: nothing else is read
log "S3 pre-POST state: $OUT   (PMC_ENABLE ~40000020 and 0x2240C bit 1 = 0 mean pre-POST; logged only)"
act write15b4 "$L_BAR" $BAR write15b4 "$BDF" "$VALUE"; rc=$?
case "$rc" in
  0) ;;
  12) fail S3 "15b4-not-writable: $OUT" ;;
  13) fail S3 "guard-refused: $OUT" ;;
  *) fail S3 "bar0-error rc=$rc: $OUT" unsafe ;;
esac
log "S3 done: $OUT"

# ================================================================================================ S4: bind, persistence, nvidia_drm back (restore does it, as it does after any stop)
CUR=S4
restore || fail S4 "restore-failed" unsafe
[ "$DRY" = 1 ] && { FINAL=1; log "DRYRUN S5 would read: v100-unlock status (metered), $BAR read15b4 $BDF, $BAR ninewords $BDF, Xid / RmInitAdapter counts, PG500 driver + nvidia-smi"; log "SR_DRYRUN_DONE"; exit 0; }

# ================================================================================================ S5: read the result
CUR=S5
m=$(metered); log "S5 metered '$m'"
o=$($BAR read15b4 "$BDF" 2>&1); rc=$?; log "S5 srbar read15b4 rc=$rc $o"
s15=$(echo "$o" | sed -n 's/.*s15b4=\([0-9a-f]*\).*/\1/p'); [ -n "$s15" ] || s15=unreadable
o=$($BAR ninewords "$BDF" 2>&1); rc=$?; log "S5 srbar ninewords rc=$rc $(echo "$o" | head -n 1)"; log "S5 $(echo "$o" | sed -n '2p')"
nw=$(echo "$o" | sed -n 's/^SRBAR_NINE n=72 mean=\([0-9.]*\).*/\1/p'); [ -n "$nw" ] || nw=unreadable
XID1=$(xid_count); if [ "$XID1" -ge 0 ] 2>/dev/null; then xid=$((XID1 - XID0)); else xid=unreadable; fi
ri=$(rminit_fail_count)
run_timed "$L_SMI" "$H/sr-$STAMP.s5smi" nvidia-smi -i "$BDF" --query-gpu=clocks.mem,persistence_mode,ecc.mode.current --format=csv,noheader; rc=$?
log "S5 nvidia-smi rc=$rc '$(tr '\n' ' ' < "$H/sr-$STAMP.s5smi")' (clocks.mem is the driver's value, not the measured one); RmInitAdapter failures since the start: $ri; PG500 driver $(drv_of $PGBDF)"
klog S5
[ "$ri" = 0 ] || fail S5 "RmInitAdapter-failed x$ri" unsafe
[ "$(drv_of $PGBDF)" = nvidia ] || fail S5 "pg500-lost" unsafe
DONE_LINE="SR_DONE mclk=${m:-unreadable} scratch=0x$s15 ninewords=$nw xid=$xid"
exit 0
