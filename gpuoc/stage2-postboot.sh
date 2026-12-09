#!/bin/bash
# stage2-postboot.sh (2026-11-28, draft 2; root; run detached after the reboot made by v100-reboot.sh, once stage2-ecc.sh off ran):
#   systemd-run -p RuntimeMaxSec=1800 --unit stage2-postboot --collect bash /opt/gpuoc/stage2-postboot.sh
# Checks the boot state for the ECC-off experiment (stage2-plan.md draft 2 section 4, "Post-boot check").  It STARTS NOTHING and stops
# nothing.  Every check is evaluated; one that fails makes the exit status 1 (no warning-only checks).  The list:
#   new boot (boot_id differs from /var/lib/hbm-oc/boot_id.before) | V100 ECC current Disabled, PG500 Enabled | V100 retired pages:
#   single-bit and double-bit counts each <= the counts stage2-ecc.sh off recorded in /var/lib/gpu-maint/units.before ("# retired_pages
#   single_bit=<n> double_bit=<m>"; lower is fine, higher / unreadable / no record fails), none pending | GPU Recovery Action None | V100 Xid 0 this boot | 16 PLL COEFF = 0x00014102 and the other
#   expectations of `stage2.py snapshot` (boot clock, MR1..3, ECC-off markers MR4 0x00400000 / 0x9a0470 = 0, ...) | V100 memory used at
#   the idle value (4 MiB; <= 16 accepted) | no compute or graphics process on the V100 | persistence mode on | the V100 units are
#   disabled and inactive (v100-tune, a transient unit: only "not active"), /var/lib/gpu-maint exists | stock hbmcheck (3 passes, whole
#   card): 0 mismatches and no V100 Xid after it (the second Xid read fails the check when the kernel log is unreadable).
# Last line of the log: STAGE2_POSTBOOT_OK or STAGE2_POSTBOOT_FAIL <list of failed checks>.  Environment overrides (tests only): STAGE2_H HBM_BEFORE GPU_MAINT BOOT_ID_FILE.
H=${STAGE2_H:-/opt/gpuoc}
LOG=$H/stage2-postboot-$(date +%H%M%S).log
BDF=0000:23:00.0
BUS=00000000:23:00.0
PGBUS=00000000:2d:00.0
BEFORE=${HBM_BEFORE:-/var/lib/hbm-oc/boot_id.before}
MAINT=${GPU_MAINT:-/var/lib/gpu-maint}
BOOT_ID_FILE=${BOOT_ID_FILE:-/proc/sys/kernel/random/boot_id}
O=$H/stage2-postboot-hbm.txt
UNITS="llama-server llama-server-fn llama-server-tp llama-server-pg v100-phase hbm-oc v100-tune"     # v100-tune is transient: only "not active" counts
log() { echo "$(date +%T) $*" >> "$LOG"; }
: > "$LOG"; chown gpuoc: "$LOG" 2>/dev/null
trap 'chown gpuoc: "$LOG" "$O" 2>/dev/null' EXIT
BAD=
bad() { BAD="$BAD; $1"; log "CHECK_FAIL $1"; }
qg() { timeout 30 nvidia-smi --id="$1" --query-gpu="$2" --format=csv,noheader,nounits 2>&1 | tr -d ' '; }

B0=$(cat "$BEFORE" 2>/dev/null); B1=$(cat "$BOOT_ID_FILE")
log "boot_id before=$B0 now=$B1 uptime=$(uptime -p)"
{ [ -n "$B0" ] && [ "$B0" != "$B1" ]; } || bad "not a new boot (boot_id.before '$B0')"
log "failed units: $(systemctl --failed --no-legend | awk '{print $2}' | tr '\n' ' ')"

V=$(qg $BUS ecc.mode.current); P=$(qg $PGBUS ecc.mode.current)
log "ECC mode current: V100=$V PG500=$P"
ECCW=$(cat /etc/gpuoc/ecc 2>/dev/null | tr -d ' \r\n'); [ "$ECCW" = Enabled ] || ECCW=Disabled   # 2026-12-04: the declared ECC mode (as stage2.py ECC_EXPECT_PATH)
[ "$V" = "$ECCW" ] || bad "V100 ECC mode current is '$V', not $ECCW (/etc/gpuoc/ecc)"
PGW=${PG500_ECC:-Enabled}   # 2026-12-02 17:3x (PG500 test): the PG500 ECC-off form only when asked by PG500_ECC=Disabled
case "$PGW" in Enabled|Disabled) ;; *) bad "PG500_ECC must be Enabled or Disabled, got '$PGW'"; PGW=Enabled;; esac
[ "$PGW" = Enabled ] || log "PG500 ECC expected Disabled (PG500_ECC=Disabled)"
[ "$P" = "$PGW" ] || bad "PG500 ECC mode current is '$P', not $PGW"

DB=$(qg $BUS retired_pages.double_bit.count); SB=$(qg $BUS retired_pages.single_bit_ecc.count); PEND=$(qg $BUS retired_pages.pending)
REC=$(grep -m1 '^# retired_pages ' "$MAINT/units.before" 2>/dev/null)
RSB=$(printf '%s\n' "$REC" | sed -n 's/.*single_bit=\([0-9][0-9]*\).*/\1/p'); RDB=$(printf '%s\n' "$REC" | sed -n 's/.*double_bit=\([0-9][0-9]*\).*/\1/p')
log "V100 retired pages: single bit '$SB' double bit '$DB' pending '$PEND'; recorded by stage2-ecc.sh off: '$REC'"
if ! { [[ "$RSB" =~ ^[0-9]+$ ]] && [[ "$RDB" =~ ^[0-9]+$ ]]; }; then
  bad "no usable retired-page record in $MAINT/units.before ('$REC')"
elif ! { [[ "$SB" =~ ^[0-9]+$ ]] && [[ "$DB" =~ ^[0-9]+$ ]]; }; then
  bad "V100 retired-page counts are unreadable (single bit '$SB', double bit '$DB')"
else                                                       # a lower count is fine (the list may have been cleared); a higher one is not
  [ "$DB" -le "$RDB" ] || bad "V100 retired pages (double bit) are $DB, more than the recorded $RDB"
  [ "$SB" -le "$RSB" ] || bad "V100 retired pages (single bit) are $SB, more than the recorded $RSB"
fi
[ "$PEND" = No ] || bad "V100 retired pages pending is '$PEND', not No"

R=$(timeout 30 nvidia-smi -q -i "$BUS" 2>&1 | tr -s ' ' | grep "GPU Recovery Action")
log "V100: $R"
case "$R" in *"GPU Recovery Action : None"*) ;; *) bad "V100 GPU Recovery Action is not None ('$R')" ;; esac

D=$(timeout 30 journalctl -k -b --no-pager -q 2>/dev/null) || D=$(timeout 30 dmesg 2>/dev/null) || D=UNREADABLE
if [ "$D" = UNREADABLE ]; then
  bad "the kernel log is unreadable (Xid count unknown)"
else
  XV=$(printf '%s\n' "$D" | grep -c "NVRM: Xid (PCI:0000:23:00")        # other GPUs' Xids do not count
  log "Xid this boot: V100=$XV all=$(printf '%s\n' "$D" | grep -c 'NVRM: Xid')"
  [ "$XV" = 0 ] || bad "V100 Xid in this boot: $XV"
fi

PERS=$(qg $BUS persistence_mode); log "persistence mode: $PERS"
[ "$PERS" = Enabled ] || bad "persistence mode is '$PERS', not Enabled"
MU=$(qg $BUS memory.used); log "V100 memory used: '$MU' MiB"
{ [[ "$MU" =~ ^[0-9]+$ ]] && [ "$MU" -le 16 ]; } || bad "V100 memory used is '$MU' MiB, not the idle value (4)"
C=$(timeout 30 nvidia-smi --id="$BUS" --query-compute-apps=pid,process_name --format=csv,noheader 2>&1); RC=$?
Q=$(timeout 30 nvidia-smi -q -i "$BUS" -d PIDS 2>&1)
log "V100 processes: compute='$C' -q: $(printf '%s\n' "$Q" | grep -E 'Processes|Process ID' | tr -s ' ' | paste -sd' ')"
{ [ "$RC" = 0 ] && [ -z "$C" ] && printf '%s\n' "$Q" | grep -q "Processes" && ! printf '%s\n' "$Q" | grep -q "Process ID"; } \
  || bad "a process is on the V100 (compute or graphics), or the list is unreadable"

for u in $UNITS; do
  e=$(systemctl is-enabled "$u" 2>/dev/null); a=$(systemctl is-active "$u" 2>/dev/null)
  log "unit $u: enabled=${e:-unknown} active=${a:-unknown}"
  { [ "$e" != enabled ] && { [ "$a" = inactive ] || [ "$a" = failed ]; }; } || bad "unit $u is enabled or active (enabled=$e active=$a)"
done
[ -e "$MAINT" ] || bad "$MAINT is missing"

# the registers: the snapshot of stage2.py checks the PLL COEFF (16 x 0x00014102), PLL_LOCK, boot clock, MR1..3, ECC-off markers
if [ -e "$H/stage2.py" ]; then
  S=$(python3 -I -B "$H/stage2.py" snapshot "$H/stage2-postboot-snapshot.json" 2>&1); SRC=$?
  log "stage2.py snapshot rc=$SRC: $(printf '%s\n' "$S" | tail -n 1)"
  [ "$SRC" = 0 ] && [ "$(printf '%s\n' "$S" | tail -n 1)" = "STAGE2_STEP snapshot OK" ] || bad "stage2.py snapshot failed (rc=$SRC): $(printf '%s\n' "$S" | tail -n 1)"
else
  bad "$H/stage2.py is missing"
fi

if [ -z "$BAD" ]; then
  log "== stock pattern test (hbmcheck, 3 passes, whole card; ECC off: the mismatch count is the verdict)"
  FREE=$(qg $BUS memory.free)
  timeout -k 10 900 sudo -u gpuoc "$H/hbmcheck" "$BDF" 3 > "$O" 2>&1; rc=$?
  grep -E "^device|copy bandwidth|pattern test|mismatched|RESULT|CUDA error" "$O" | sed 's/^/[hbmcheck] /' >> "$LOG"
  gib=$(sed -n 's/^pattern test: \([0-9][0-9]*\) GiB.*/\1/p' "$O" | head -n 1)
  { [ "$rc" = 0 ] && grep -q "^RESULT errors=0$" "$O"; } || bad "stock pattern test failed (rc=$rc): $(grep -E 'RESULT|CUDA error' "$O" | head -n 2 | tr '\n' ' ')"
  { [[ "$FREE" =~ ^[0-9]+$ ]] && [ -n "$gib" ] && [ "$gib" -ge $(( (FREE - 3072) / 1024 )) ]; } || bad "the pattern test covered only '${gib:-?}' GiB of about '$FREE' MiB free"
  if [ "$ECCW" = Enabled ]; then   # ECC on: the pattern test sees corrected data, the counts are the verdict
    EC="$(qg $BUS ecc.errors.corrected.volatile.total),$(qg $BUS ecc.errors.uncorrected.volatile.total),$(qg $BUS retired_pages.pending)"
    log "V100 ECC counts after the pattern test (corrected,uncorrected,pending): '$EC'"
    [ "$EC" = "0,0,No" ] || { bad "V100 ECC counts after the pattern test '$EC' (want 0,0,No)"; [ -d /var/lib/gpuoc ] && { echo "$(date '+%F %T') stage2-postboot ECC counts $EC" >> /var/lib/gpuoc/hold; timeout 10 sync -f /var/lib/gpuoc; }; }
  fi
  D2=$(timeout 30 journalctl -k -b --no-pager -q 2>/dev/null) || D2=$(timeout 30 dmesg 2>/dev/null) || D2=UNREADABLE     # unreadable is a failure, never 0 Xids
  if [ "$D2" = UNREADABLE ]; then
    bad "the kernel log is unreadable after the pattern test (Xid count unknown)"
  else
    XV2=$(printf '%s\n' "$D2" | grep -c "NVRM: Xid (PCI:0000:23:00")
    log "Xid after the pattern test: V100=$XV2"
    [ "$XV2" = 0 ] || bad "V100 Xid after the pattern test: $XV2"
  fi
else
  log "the stock pattern test is skipped (an earlier check failed)"
fi

if [ -z "$BAD" ]; then
  log "CHECKS_OK: nothing was started or stopped; next: stage2-run.sh"
  log "STAGE2_POSTBOOT_OK"
  exit 0
fi
log "nothing was started or stopped"
log "STAGE2_POSTBOOT_FAIL${BAD}"
exit 1
