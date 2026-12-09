#!/bin/bash
# stage2-ecc.sh off|on|verify-on|cancel (2026-11-28, draft 3 = SCRIPT-SPEC3 2; root; in /opt/gpuoc).  Never reboots (use the reviewed
# v100-reboot.sh after it).  The flag /var/lib/gpu-maint (what qwen-route and the guard line of /usr/local/sbin/v100-tune look at) is NEVER
# removed here: stage2-restore-units.sh removes it at the very end, after verify-on (final review, important-2).
#
# off  (before the stage-2 experiment; no ECC during the trials, so a wrong CL/RL pairing shows up as pattern
#      mismatches and never as permanently retired pages).  Checked FIRST, any miss -> nothing changed, STAGE2_ECC off FAIL:
#        - `systemctl is-active v100-tune` must be inactive/failed (a running tune plan is never stopped here)
#        - the guard line must be in /usr/local/sbin/v100-tune (run stage2-tune-guard.sh install first): it is what keeps a plan that
#          somebody queues from starting on the ECC-less card
#        - (not a failure, only logged and written as comment lines into units.before: the *.txt plans in the tune queue, and the state
#          of the gpuoc user's user units v100-tune-queue.timer and fn-chain; the guard stops them)
#      then 1. records "<unit> enabled=<is-enabled> active=<is-active>" per unit in /var/lib/gpu-maint/units.before (never overwritten,
#      so a second run cannot record the already-disabled state) and, in the same first write only, the comment line
#      "# retired_pages single_bit=<n> double_bit=<m>" (V100 counts now; stage2-postboot.sh requires the later counts to be <= these;
#      unreadable counts -> off fails before anything is changed), 2. puts the hbm-oc "tripped" file in place, 3. systemctl disable --now:
#      the 4 llama-server units, v100-phase, hbm-oc (units that do not exist on this machine are skipped; v100-tune is transient: recorded
#      only), 4. waits until the V100 has no process, 5. nvidia-smi -i 00000000:23:00.0 -e 0 and checks the pending mode; the PG500 must not change.
#      A second run (e.g. after v100-reboot.sh answered REBOOT_REFUSED and enabled hbm-oc / llama-server again) disables them again.
# on   (back to production; the V100 must be empty): refused, nothing changed, when /var/lib/gpu-maint is missing.  It works right after
#      a stage2-run.sh that ended REBOOT_NEEDED (no needs-reboot file).
#      -e 1 and the pending mode checked, then the current boot_id goes to /var/lib/gpu-maint/boot_id.on.
# verify-on (read only; after the ECC-on reboot, BEFORE v100-postboot.sh): all of boot_id.on exists and differs from the current boot_id,
#      the V100 ecc.mode.current is Enabled, `stage2.py verify-boot` exits 0, /var/lib/gpu-maint still exists.  Then
#      /var/lib/gpu-maint/verify-on.ok gets the boot_id and the last line is STAGE2_ECC_ON_VERIFIED (exit 0); otherwise
#      STAGE2_ECC_ON_FAIL <reasons> (exit 1; a verify-on.ok left by an earlier run is moved to verify-on.ok.prev-<time>).
# cancel (stop BEFORE the reboot that switches ECC off, e.g. stage P says "fixed at the boot value"): needs the boot_id in units.before to
#      be the current one (no reboot since off), ecc.mode.current Enabled and pending Disabled.  -e 1, pending must read Enabled,
#      verify-on.ok gets "cancel <boot_id>" (stage2-restore-units.sh accepts it), last line STAGE2_ECC_CANCELLED.
# Last line: STAGE2_ECC <off|on> OK | FAIL <reason>, STAGE2_ECC_ON_VERIFIED | STAGE2_ECC_ON_FAIL <reasons>, STAGE2_ECC_CANCELLED | STAGE2_ECC cancel FAIL <reason>.
# Environment overrides (tests only): GPU_MAINT TRIPDIR SYSFS SYSTEMCTL NVSMI LOGDIR QUEUE_DIR BOOT_ID_FILE TUNE_GUARD_SH VERIFY_BOOT_CMD V100_TUNE.
H=${LOGDIR:-/opt/gpuoc}
HERE=$(cd "$(dirname "$0")" && pwd)
LOG=$H/stage2-ecc.log
MAINT=${GPU_MAINT:-/var/lib/gpu-maint}
TRIPDIR=${TRIPDIR:-/var/lib/hbm-oc}
SYSFS=${SYSFS:-/sys/bus/pci/devices}
SC=${SYSTEMCTL:-systemctl}
NV=${NVSMI:-nvidia-smi}
QUEUE_DIR=${QUEUE_DIR:-/opt/gpuoc/queue}
BOOT_ID_FILE=${BOOT_ID_FILE:-/proc/sys/kernel/random/boot_id}
TUNE_GUARD_SH=${TUNE_GUARD_SH:-$HERE/stage2-tune-guard.sh}
VERIFY_BOOT_CMD=${VERIFY_BOOT_CMD:-python3 -I -B $HERE/stage2.py verify-boot}
SYSBDF=0000:23:00.0
BUS=00000000:23:00.0
PGBUS=00000000:2d:00.0
TRIP=$TRIPDIR/$SYSBDF.tripped
UNITS="llama-server llama-server-fn llama-server-tp llama-server-pg v100-phase hbm-oc v100-tune"     # v100-tune: transient, recorded only
DISABLE_UNITS="llama-server llama-server-fn llama-server-tp llama-server-pg v100-phase hbm-oc"
log() { echo "$(date +%T) $*" >> "$LOG"; echo "$*"; }
case "$1" in
  off)       MODE=0; WANT=Disabled ;;
  on)        MODE=1; WANT=Enabled ;;
  verify-on) MODE=; WANT=Enabled ;;
  cancel)    MODE=1; WANT=Enabled ;;
  *)         echo "usage: stage2-ecc.sh off|on|verify-on|cancel"; exit 2 ;;
esac
done_fail() { log "STAGE2_ECC $1 FAIL $2"; chown gpuoc: "$LOG" 2>/dev/null; exit 1; }
trap 'chown gpuoc: "$LOG" 2>/dev/null' EXIT
ecc() { timeout 30 $NV -i "$1" --query-gpu="$2" --format=csv,noheader 2>&1 | tr -d ' '; }
now_boot_id() { tr -d ' \n' < "$BOOT_ID_FILE" 2>/dev/null; }
v100_pids() {                         # pids (compute + graphics) on the V100; rc 1 when unreadable
  local c q
  c=$(timeout 30 $NV --id="$BUS" --query-compute-apps=pid --format=csv,noheader 2>&1) || return 1
  q=$(timeout 30 $NV -q -i "$BUS" -d PIDS 2>&1) || return 1
  case "$q" in *Processes*) ;; *) return 1 ;; esac
  printf '%s\n%s\n' "$c" "$(printf '%s\n' "$q" | sed -n 's/.*Process ID *: *\([0-9][0-9]*\).*/\1/p')" | grep -E '^[0-9]+' | sort -u
  return 0
}
wait_empty() {
  local i p
  for i in $(seq 1 "${WAIT_N:-30}"); do p=$(v100_pids) && [ -z "$p" ] && return 0; sleep "${WAIT_SLEEP:-2}"; done
  return 1
}
queue_info() {                        # "N plan(s) (*.txt) in <dir>: names" - the queue the guard line keeps closed
  local f n=0 names=
  for f in "$QUEUE_DIR"/*.txt; do [ -e "$f" ] || continue; n=$((n+1)); names="$names $(basename "$f")"; done
  echo "$n plan(s) (*.txt) in $QUEUE_DIR:${names:- (none)}"
}
user_unit() {                         # state of one of the gpuoc user's user units (read only)
  echo "enabled=$(timeout 20 $SC --user -M gpuoc@.host is-enabled "$1" 2>/dev/null | head -n 1) active=$(timeout 20 $SC --user -M gpuoc@.host is-active "$1" 2>/dev/null | head -n 1)"
}
# -e $MODE on the V100, then the pending mode must read $WANT and the PG500's pending mode must be as before ($PG0)
set_pending() {
  local out rc P PG1 pgm
  out=$(timeout 60 $NV -i "$BUS" -e "$MODE" 2>&1); rc=$?
  log "nvidia-smi -i $BUS -e $MODE rc=$rc: $(echo "$out" | paste -sd' ')"
  [ "$rc" = 0 ] || done_fail "$1" "nvidia-smi -e $MODE failed rc=$rc"
  P=$(ecc $BUS ecc.mode.pending)
  [ "$P" = "$WANT" ] || done_fail "$1" "pending ECC mode reads '$P', wanted $WANT"
  PG1=$(ecc $PGBUS ecc.mode.pending)
  if [ "$PG1" != "$PG0" ]; then
    case "$PG0" in Enabled) pgm=1 ;; Disabled) pgm=0 ;; *) pgm= ;; esac
    [ -n "$pgm" ] && { timeout 60 $NV -i "$PGBUS" -e "$pgm" >> "$LOG" 2>&1; log "the PG500 pending mode had changed to '$PG1': set back to '$PG0' -> $(ecc $PGBUS ecc.mode.pending)"; }
    done_fail "$1" "the PG500 pending ECC mode changed ($PG0 -> $PG1); put back, do not reboot before checking"
  fi
  log "after: V100 current=$(ecc $BUS ecc.mode.current) pending=$P (takes effect at the next reboot); PG500 pending=$PG1 (unchanged)"
}

log "== stage2-ecc.sh $1 (wanted pending ECC mode: $WANT)"
[ "$(cat $SYSFS/$SYSBDF/vendor 2>/dev/null):$(cat $SYSFS/$SYSBDF/device 2>/dev/null)" = "0x10de:0x1db6" ] \
  || done_fail "$1" "$SYSBDF is not a 10de:1db6 (V100)"
name=$(timeout 30 $NV -i "$BUS" --query-gpu=name --format=csv,noheader 2>&1)
case "$name" in *V100*) ;; *) done_fail "$1" "$BUS is '$name', not a V100" ;; esac
PG0=$(ecc $PGBUS ecc.mode.pending)
log "before: V100 current=$(ecc $BUS ecc.mode.current) pending=$(ecc $BUS ecc.mode.pending); PG500 current=$(ecc $PGBUS ecc.mode.current) pending=$PG0"
B1=$(now_boot_id)

if [ "$1" = off ]; then
  # 0. everything is checked before anything is changed
  case "$(timeout 20 $SC is-active v100-tune 2>/dev/null)" in
    inactive|failed) ;;
    *) done_fail off "v100-tune is $(timeout 20 $SC is-active v100-tune 2>/dev/null | head -n 1): a tune plan is running (not stopped here); wait for it or stop it yourself, nothing changed" ;;
  esac
  G=$(V100_TUNE=${V100_TUNE:-/usr/local/sbin/v100-tune} bash "$TUNE_GUARD_SH" check 2>&1 | tail -n 1)
  [ "$G" = TUNE_GUARD_PRESENT ] || done_fail off "the guard line is not in /usr/local/sbin/v100-tune (check says '$G'): run stage2-tune-guard.sh install first, nothing changed"
  QI=$(queue_info); UQ=$(user_unit v100-tune-queue.timer); UF=$(user_unit fn-chain.service)
  log "tune guard: present; queue: $QI"
  log "gpuoc user units: v100-tune-queue.timer $UQ; fn-chain.service $UF (not stopped: the guard line refuses their v100-tune start)"
  # 1. the record (never over an existing one)
  if [ -e "$MAINT/units.before" ]; then
    log "units.before already exists: kept as it is ($(wc -l < "$MAINT/units.before") lines)"
  else
    RSB=$(ecc $BUS retired_pages.single_bit_ecc.count); RDB=$(ecc $BUS retired_pages.double_bit.count)
    log "V100 retired pages now: single bit '$RSB', double bit '$RDB' (recorded for stage2-postboot.sh)"
    [[ "$RSB" =~ ^[0-9]+$ ]] && [[ "$RDB" =~ ^[0-9]+$ ]] \
      || done_fail off "the V100 retired-page counts are unreadable (single bit '$RSB', double bit '$RDB'): nothing changed"
    mkdir -p "$MAINT" || done_fail off "cannot create $MAINT"
    {
      echo "# stage2-ecc.sh off $(date '+%F %T') boot_id=$B1"
      echo "# retired_pages single_bit=$RSB double_bit=$RDB"
      echo "# tune queue: $QI"
      echo "# gpuoc user unit v100-tune-queue.timer: $UQ"
      echo "# gpuoc user unit fn-chain.service: $UF"
      echo "# v100-tune guard line: present"
      for u in $UNITS; do
        e=$($SC is-enabled "$u" 2>/dev/null); a=$($SC is-active "$u" 2>/dev/null)
        echo "$u enabled=${e:-unknown} active=${a:-unknown}"
      done
    } > "$MAINT/units.before.tmp" && mv "$MAINT/units.before.tmp" "$MAINT/units.before" || done_fail off "cannot write $MAINT/units.before"
    log "recorded $MAINT/units.before:"; sed 's/^/    /' "$MAINT/units.before" | while read -r l; do log "$l"; done
  fi
  # 2. tripped
  mkdir -p "$TRIPDIR"
  if [ -e "$TRIP" ]; then
    log "tripped file already there: $TRIP ($(head -n 1 "$TRIP"))"
  else
    echo "$(date '+%F %T') stage2-ecc.sh off: V100 ECC off for the stage-2 timing experiment, stays at its stock clock (v100-postboot.sh moves it aside once ECC is back on)" > "$TRIP" \
      || done_fail off "could not write $TRIP"
    log "tripped file written: $TRIP"
  fi
  # 3. the units (again on a second run: v100-reboot.sh enables hbm-oc and llama-server when its reboot is refused)
  for u in $DISABLE_UNITS; do
    e=$($SC is-enabled "$u" 2>/dev/null)
    case "$e" in ""|not-found) log "unit $u: not on this machine, skipped"; continue ;; esac
    $SC disable --now "$u" >> "$LOG" 2>&1
    e=$($SC is-enabled "$u" 2>/dev/null); a=$($SC is-active "$u" 2>/dev/null)
    log "unit $u: enabled=$e active=$a"
    [ "$e" != enabled ] && [ "$a" != active ] && [ "$a" != activating ] \
      || done_fail off "unit $u is still enabled/active after disable --now (units already changed are listed above; restore with: stage2-ecc.sh cancel or on, then stage2-restore-units.sh)"
  done
  # the V100 must be empty (after the units stopped, models need a moment to unload)
  wait_empty || done_fail off "the V100 is not empty (or its process list is unreadable): $(v100_pids | paste -sd' ')"
  set_pending off
  log "next: v100-reboot.sh, then stage2-postboot.sh (no reboot was started here).  REBOOT_REFUSED or a cancelled reboot: run stage2-ecc.sh off again at once (units.before is kept)"
  log "STAGE2_ECC off OK"
fi

if [ "$1" = on ]; then
  [ -e "$MAINT" ] || done_fail on "$MAINT is missing (stage2-ecc.sh off was not run, or the restore already finished): nothing changed"
  [ -n "$B1" ] || done_fail on "the current boot_id is unreadable ($BOOT_ID_FILE): nothing changed"
  wait_empty || done_fail on "the V100 is not empty (or its process list is unreadable): $(v100_pids | paste -sd' ')"
  set_pending on
  echo "$B1" > "$MAINT/boot_id.on" || done_fail on "cannot write $MAINT/boot_id.on (pending mode is already Enabled)"
  log "wrote $MAINT/boot_id.on ($B1); the flag $MAINT stays (stage2-restore-units.sh removes it at the very end)"
  log "tripped file left as it is ($([ -e "$TRIP" ] && echo present || echo absent)); v100-postboot.sh handles it"
  log "next: v100-reboot.sh, then stage2-ecc.sh verify-on, then v100-postboot.sh, then stage2-restore-units.sh (no reboot was started here)"
  log "STAGE2_ECC on OK"
fi

if [ "$1" = verify-on ]; then
  BAD=
  fail_on() { BAD="$BAD; $1"; log "CHECK_FAIL $1"; }
  [ -n "$B1" ] || fail_on "the current boot_id is unreadable ($BOOT_ID_FILE)"
  # a verify-on.ok of an earlier run is moved aside first: it counts only when this run passes
  if [ -e "$MAINT/verify-on.ok" ]; then mv "$MAINT/verify-on.ok" "$MAINT/verify-on.ok.prev-$(date +%H%M%S)" || fail_on "cannot move the old verify-on.ok aside"; fi
  [ -e "$MAINT" ] || fail_on "$MAINT is missing"
  B0=$(tr -d ' \n' < "$MAINT/boot_id.on" 2>/dev/null)
  if [ -z "$B0" ]; then fail_on "$MAINT/boot_id.on is missing or empty (stage2-ecc.sh on was not run)"
  elif [ "$B0" = "$B1" ]; then fail_on "boot_id.on equals the current boot_id ($B1): not rebooted since stage2-ecc.sh on"; fi
  E=$(ecc $BUS ecc.mode.current)
  log "V100 ecc.mode.current: '$E'"
  [ "$E" = Enabled ] || fail_on "V100 ECC mode current is '$E', not Enabled"
  VB=$(timeout 120 $VERIFY_BOOT_CMD 2>&1); VRC=$?
  log "verify-boot rc=$VRC: $(printf '%s\n' "$VB" | tail -n 8 | paste -sd'|' | cut -c1-600)"
  [ "$VRC" = 0 ] || fail_on "stage2.py verify-boot rc=$VRC (0 = CONFIG0..4, MR1..3, TIMING1_GEN at the boot values): $(printf '%s\n' "$VB" | tail -n 1 | cut -c1-200)"
  if [ -z "$BAD" ]; then
    echo "$B1" > "$MAINT/verify-on.ok" || { log "STAGE2_ECC_ON_FAIL cannot write $MAINT/verify-on.ok"; exit 1; }
    log "wrote $MAINT/verify-on.ok ($B1)"
    log "STAGE2_ECC_ON_VERIFIED"
    exit 0
  fi
  log "STAGE2_ECC_ON_FAIL${BAD}"
  exit 1
fi

if [ "$1" = cancel ]; then
  [ -n "$B1" ] || done_fail cancel "the current boot_id is unreadable ($BOOT_ID_FILE): nothing changed"
  [ -e "$MAINT/units.before" ] || done_fail cancel "no $MAINT/units.before (stage2-ecc.sh off was not run): nothing changed"
  BU=$(sed -n '1,3s/.*boot_id=\([0-9A-Za-z-]*\).*/\1/p' "$MAINT/units.before" | head -n 1)
  [ -n "$BU" ] && [ "$BU" = "$B1" ] || done_fail cancel "units.before was written in boot '$BU', this is boot '$B1': the machine was rebooted since off, so cancel does not apply (use on); nothing changed"
  CE=$(ecc $BUS ecc.mode.current); CP=$(ecc $BUS ecc.mode.pending)
  [ "$CE" = Enabled ] || done_fail cancel "V100 ECC mode current is '$CE', not Enabled: nothing changed"
  [ "$CP" = Disabled ] || done_fail cancel "V100 ECC mode pending is '$CP', not Disabled (nothing to cancel): nothing changed"
  set_pending cancel
  echo "cancel $B1" > "$MAINT/verify-on.ok" || done_fail cancel "cannot write $MAINT/verify-on.ok (pending mode is already Enabled)"
  log "wrote $MAINT/verify-on.ok (cancel $B1); next: stage2-restore-units.sh (units and, by hand, the tripped file)"
  log "STAGE2_ECC_CANCELLED"
fi
