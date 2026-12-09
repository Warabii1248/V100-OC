#!/bin/bash
# v100-reboot.sh (2026-11-28, root, no terminal): plan B for the V100 stuck in "Recovery Action: Reset"
# (nvidia-smi -r refused 15:54: gnome-shell / Xwayland / sunshine hold /dev/nvidia0). Reviewed plan: v100-reboot-plan.md.
# Before the reboot: hbm-oc ordered after v100-power (PM + 170 W first; the PLL write must not precede GPU init), and
# hbm-oc + llama-server disabled for this one boot so the stock check after the boot runs before any OC and before any
# client can load a model on the V100 (fn/tp/pg are WantedBy=llama-server). v100-postboot.sh enables both again.
LOG=/opt/gpuoc/v100-reboot-$(date +%H%M%S).log
log() { echo "$(date +%T) $*" | tee -a "$LOG"; }
D=/etc/systemd/system/hbm-oc.service.d
mkdir -p "$D"
printf '%s\n' "# 2026-11-28 v100-reboot.sh: PM and the power limit (v100-ctl boot) before the overclock" \
  "[Unit]" "After=v100-power.service" "Wants=v100-power.service" > "$D/after-power.conf"
systemctl daemon-reload
log "hbm-oc After: $(systemctl show -p After hbm-oc | tr ' ' '\n' | grep -c v100-power) (1 = ordered after v100-power)"
systemctl disable hbm-oc llama-server >> "$LOG" 2>&1
log "enabled now: hbm-oc=$(systemctl is-enabled hbm-oc) llama-server=$(systemctl is-enabled llama-server) (both still running until the reboot)"
cat /proc/sys/kernel/random/boot_id > /var/lib/hbm-oc/boot_id.before
log "boot_id before: $(cat /var/lib/hbm-oc/boot_id.before)"
/usr/local/sbin/hostdeck-ctl power reboot >> "$LOG" 2>&1; rc=$?
if [ "$rc" != 0 ]; then
  systemctl enable hbm-oc llama-server >> "$LOG" 2>&1
  log "REBOOT_REFUSED rc=$rc -> hbm-oc and llama-server enabled again; nothing else changed (the drop-in stays: ordering only)"
  chown gpuoc: "$LOG"; exit "$rc"
fi
log "REBOOT_SCHEDULED rc=0 (shutdown -r +1; cancel: hostdeck-ctl power cancel, then systemctl enable hbm-oc llama-server)"
chown gpuoc: "$LOG"
