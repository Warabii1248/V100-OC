#!/bin/bash
# v100-postboot.sh (2026-11-28, root, after the boot by v100-reboot.sh; run detached:
#   systemd-run --unit v100-postboot --collect bash /opt/gpuoc/v100-postboot.sh)
# Checks the V100 after the reboot, runs a stock pattern test while nothing else uses it, then brings back the overclock
# and the routers. Whatever happens, the EXIT trap enables and starts hbm-oc and llama-server again (production first);
# if the V100 is not healthy its hbm-oc tripped file stays (or is written) so only the PG500 is overclocked.
LOG=/opt/gpuoc/v100-postboot-$(date +%H%M%S).log
U=GPU-00000000-0000-0000-0000-000000000000          # V100 0000:23:00.0
PGU=GPU-00000000-0000-0000-0000-000000000000        # PG500 0000:2d:00.0
BDF=0000:23:00.0
TRIP=/var/lib/hbm-oc/$BDF.tripped
log() { echo "$(date +%T) $*" >> "$LOG"; }
ecc() { nvidia-smi --id="$1" --query-gpu=ecc.errors.corrected.volatile.device_memory,ecc.errors.uncorrected.volatile.device_memory --format=csv,noheader,nounits 2>&1 | tr -d ' '; }
health() { nvidia-smi -q -i "$U" 2>&1 | grep -E "GPU Recovery Action|Pending Page Blacklist|Double Bit ECC|Single Bit ECC" | tr -s ' ' | tr '\n' ';'; }
keep_v100_stock() {
  echo "$(date '+%F %T') v100-postboot: $1 (remove this file only after the V100 is healthy)" > "$TRIP"
  log "V100 kept at stock ($TRIP): $1"
}
bring_up() {
  log "== bring up (OC for V100: $([ -e "$TRIP" ] && echo no || echo yes))"
  systemctl enable --now hbm-oc >> "$LOG" 2>&1; sleep 6; log "hbm-oc $(systemctl is-enabled hbm-oc) $(systemctl is-active hbm-oc)"
  /usr/local/sbin/hbm-oc status 2>&1 | grep -E "metered|tripped|v100-" >> "$LOG"
  journalctl -b -u hbm-oc --no-pager -o cat 2>/dev/null | grep -E "baseline|skipped|failed|unreadable" >> "$LOG"
  systemctl enable --now llama-server >> "$LOG" 2>&1; sleep 3
  for u in nvidia-persistenced v100-power hbm-oc llama-server llama-server-fn llama-server-tp llama-server-pg v100-phase v100-fan llm-ctx-rescue; do
    log "unit $u $(systemctl is-active $u)"
  done
  log "PM/PL: $(nvidia-smi --query-gpu=pci.bus_id,persistence_mode,power.limit --format=csv,noheader 2>&1 | tr '\n' ';')"
  log "xid this boot: $(dmesg | grep -c 'NVRM: Xid')"
  log "POSTBOOT_DONE"; chown gpuoc: "$LOG"
}
: > "$LOG"; chown gpuoc: "$LOG"
trap bring_up EXIT
B0=$(cat /var/lib/hbm-oc/boot_id.before 2>/dev/null); B1=$(cat /proc/sys/kernel/random/boot_id)
log "boot_id before=$B0 now=$B1 uptime=$(uptime -p)"
[ -n "$B0" ] && [ "$B0" != "$B1" ] || { log "CHECK_FAIL not a new boot"; exit 0; }
log "failed units: $(systemctl --failed --no-legend | awk '{print $2}' | tr '\n' ' ')"
log "enabled: hbm-oc=$(systemctl is-enabled hbm-oc) llama-server=$(systemctl is-enabled llama-server) active: hbm-oc=$(systemctl is-active hbm-oc) llama-server=$(systemctl is-active llama-server)"
H=$(health); E=$(ecc $U); EP=$(ecc $PGU)
log "V100: $H"; log "ecc v100=$E pg500=$EP xid this boot=$(dmesg | grep -c 'NVRM: Xid')"
log "PM/PL: $(nvidia-smi --query-gpu=pci.bus_id,persistence_mode,power.limit --format=csv,noheader 2>&1 | tr '\n' ';')"
case "$H" in *"GPU Recovery Action : None"*) ;; *) keep_v100_stock "after boot: recovery action not None"; exit 0;; esac
case "$H" in *"Pending Page Blacklist : No"*) ;; *) keep_v100_stock "after boot: page retirement still pending"; exit 0;; esac
case "$H" in *"Double Bit ECC : 0;"*) ;; *"Double Bit ECC : 2;"*) ;; *) keep_v100_stock "after boot: retired DBE pages neither 0 nor 2"; exit 0;; esac
[ "$E" = "0,0" ] || { keep_v100_stock "after boot: volatile ECC $E"; exit 0; }
[ "$(dmesg | grep -c 'NVRM: Xid (PCI:0000:23:00)')" = 0 ] || { keep_v100_stock "V100 Xid in this boot"; exit 0; }   # other GPUs' Xids do not count

log "== stock pattern test (3 passes, ECC polled every 2 s)"
O=/opt/gpuoc/v100-postboot-hbm.txt
setsid sudo -u gpuoc bash -c "/opt/gpuoc/hbmcheck $BDF 3 > $O 2>&1" &
WP=$!; T=0
while kill -0 "$WP" 2>/dev/null; do
  e=$(ecc $U)
  if [ "$e" != "0,0" ]; then kill -TERM -- "-$WP" 2>/dev/null; keep_v100_stock "ECC moved at stock during the pattern test: $e"; exit 0; fi
  T=$((T+2)); [ "$T" -ge 300 ] && { kill -TERM -- "-$WP" 2>/dev/null; keep_v100_stock "pattern test over 300 s"; exit 0; }
  sleep 2
done
wait "$WP"
grep -E "copy bandwidth|RESULT|CUDA error" "$O" | sed 's/^/[hbm] /' >> "$LOG"
grep -q "RESULT errors=0" "$O" || { keep_v100_stock "pattern test failed at stock"; exit 0; }
E=$(ecc $U); [ "$E" = "0,0" ] || { keep_v100_stock "ECC after the pattern test $E"; exit 0; }
if [ -e "$TRIP" ]; then mv "$TRIP" "$TRIP.cleared-$(date +%H%M%S)"; log "CHECKS_OK: tripped file moved aside -> V100 overclocked again"; fi
exit 0
