#!/bin/bash
# gpuocalways.sh on|off|status (2026-12-04; root).
# on : after stage2-ecc.sh off (it makes /var/lib/gpu-maint with units.before): keeps a copy of /var/lib/gpu-maint as the template
#      /var/lib/gpuoc/gpu-maint (gpuocboot.sh copies it back for the chain), installs gpuoc-boot.service / gpuoc-guard.service and the ssh / gdm
#      drop-ins (After=gpuoc-boot.service) from this folder, enables gpuoc-boot, writes /etc/gpuoc/always.  Never reboots, never touches ECC.
# off: /etc/gpuoc/always -> always.off-<time>, gpuoc-boot disabled, the drop-ins moved to /var/lib/gpuoc/dropins.off-<time>.  Leaves ECC, the
#      units and the template as they are, and prints the way back to the stock production form.
# status: the files and units.  Last line GPUOCALWAYS_<ON|OFF>_DONE, GPUOCALWAYS_FAIL <why> or the status lines.
set -u
D=/opt/gpuoc/sr; ST=/var/lib/gpuoc; MAINT=/var/lib/gpu-maint; T=$(date +%Y%m%d-%H%M%S)
die() { echo "GPUOCALWAYS_FAIL $*"; exit 1; }
case "${1:-}" in
on)
  [ -e $MAINT/units.before ] || [ -e $ST/gpu-maint/units.before ] || die "no units.before in $MAINT or $ST/gpu-maint (run stage2-ecc.sh off first)"
  for f in gpuocboot.sh gpuoc-boot.service gpuoc-guard.service gpuoc-guard-post.sh gpuoccheck.sh gpuoc-check.service gpuoc-check.timer tempguard.sh tempguard.py tempguard-stoppost.sh; do [ -r $D/$f ] || die "$D/$f missing"; done
  # 2026-12-08: gpuoc-guard.service runs tempguard.py v6; tempguard.sh v4 is kept for the way back
  bash -n $D/gpuocboot.sh && bash -n $D/gpuoccheck.sh && bash -n $D/tempguard.sh && sh -n $D/gpuoc-guard-post.sh \
    && /usr/bin/python3 -I -c 'import ast, sys; ast.parse(open(sys.argv[1]).read())' $D/tempguard.py || die "syntax"
  # review 1, minor 2: what m5a / stage2-postboot need, checked here and not at the next boot
  [ -e /var/lib/hbm-oc/0000:23:00.0.tripped ] || die "/var/lib/hbm-oc/0000:23:00.0.tripped missing (m5a refuses; stage2-ecc.sh off puts it)"
  for u in llama-server llama-server-fn llama-server-tp llama-server-pg v100-phase hbm-oc; do
    [ "$(systemctl is-enabled $u 2>/dev/null)" != enabled ] || die "$u is enabled (stage2-ecc.sh off disables it; stage2-postboot / m5a refuse)"; done
  ECCW=$(cat /etc/gpuoc/ecc 2>/dev/null | tr -d ' \r\n'); [ "$ECCW" = Enabled ] || ECCW=Disabled   # 2026-12-04: the declared ECC mode (as stage2.py ECC_EXPECT_PATH)
  p=$(timeout 30 nvidia-smi --query-gpu=pci.bus_id,ecc.mode.pending --format=csv,noheader 2>&1)
  echo "$p" | grep -qi "^00000000:23:00.0, $ECCW" && echo "$p" | grep -qi "^00000000:2D:00.0, $ECCW" || die "ECC pending is not $ECCW (/etc/gpuoc/ecc) on both cards: $(echo "$p" | tr '
' ' ')"
  mkdir -p $ST /etc/gpuoc || die "mkdir"
  for f in attempt fails hold; do [ -e $ST/$f ] && { mkdir -p $ST/old-$T; mv -f $ST/$f $ST/old-$T/$f; echo "left from before: $ST/$f -> $ST/old-$T/"; }; done
  if [ -e $MAINT/units.before ]; then   # review 1, minor 3: the template follows the newest stage2-ecc.sh off (its retired-page counts)
    [ -e $ST/gpu-maint ] && mv -f $ST/gpu-maint $ST/gpu-maint.bak-$T
    cp -a $MAINT $ST/gpu-maint || die "template copy"; echo "template: $ST/gpu-maint from $MAINT ($(grep -m1 '^# retired_pages' $ST/gpu-maint/units.before))"
  else echo "template kept: $ST/gpu-maint ($(grep -m1 '^# retired_pages' $ST/gpu-maint/units.before))"; fi
  for u in gpuoc-boot.service gpuoc-guard.service gpuoc-check.service gpuoc-check.timer; do
    [ -e /etc/systemd/system/$u ] && cp -a /etc/systemd/system/$u $ST/$u.bak-$T
    install -m 0644 $D/$u /etc/systemd/system/$u || die "install $u"
  done
  for d in ssh gdm; do
    mkdir -p /etc/systemd/system/$d.service.d || die "mkdir $d.service.d"
    printf '%s\n' "# gpuocalways.sh $T: wait for gpuoc-boot (no GPU holder while its chain runs). gpuocalways.sh off moves this away" '[Unit]' 'After=gpuoc-boot.service' \
      > /etc/systemd/system/$d.service.d/after-gpuoc.conf || die "drop-in $d"
  done
  systemctl daemon-reload
  systemctl enable gpuoc-boot.service || die "enable gpuoc-boot"
  systemctl enable --now gpuoc-check.timer || die "enable gpuoc-check.timer"
  echo "on $T" > /etc/gpuoc/always || die "/etc/gpuoc/always"
  sync
  echo "gpuoc-boot=$(systemctl is-enabled gpuoc-boot) check.timer=$(systemctl is-enabled gpuoc-check.timer) always=$(cat /etc/gpuoc/always)"
  echo "GPUOCALWAYS_ON_DONE (takes effect at the next boot; needs ECC Disabled on both cards, else that boot serves as it is)" ;;
off)
  [ -e /etc/gpuoc/always ] && mv -f /etc/gpuoc/always /etc/gpuoc/always.off-$T
  systemctl disable gpuoc-boot.service 2>/dev/null; systemctl disable --now gpuoc-check.timer 2>/dev/null
  mkdir -p $ST/dropins.off-$T
  for d in ssh gdm; do [ -e /etc/systemd/system/$d.service.d/after-gpuoc.conf ] && mv -f /etc/systemd/system/$d.service.d/after-gpuoc.conf $ST/dropins.off-$T/$d.after-gpuoc.conf; done
  systemctl daemon-reload; sync
  echo "gpuoc-boot=$(systemctl is-enabled gpuoc-boot 2>&1) always=$(ls /etc/gpuoc/always 2>&1)"
  echo "back to the stock production form (review 1, minor 4): reboot once first (after a gpuoc boot, vbo.sh pgecc on refuses), then"
  echo "  [ -d $MAINT ] || cp -a $ST/gpu-maint $MAINT; stage2-ecc.sh on; ECC_PURPOSE=production-restore vbo.sh pgecc on;"
  echo "  v100-reboot.sh; stage2-ecc.sh verify-on; v100-postboot.sh; stage2-restore-units.sh (as on 12-03 15:22, restore-20261203.md)"
  [ -d $MAINT ] && echo "note: $MAINT exists now (a chain was cut?): qwen-route sends nothing to the sub PC while it is there"
  echo "GPUOCALWAYS_OFF_DONE" ;;
status)
  echo "always: $(cat /etc/gpuoc/always 2>&1)"; echo "gpuoc-boot: $(systemctl is-enabled gpuoc-boot 2>&1) guard: $(systemctl is-active gpuoc-guard 2>&1)"
  for f in attempt fails hold last-ok; do echo "$ST/$f: $(head -n 1 $ST/$f 2>&1)"; done
  echo "check.timer: $(systemctl is-enabled gpuoc-check.timer 2>&1) next $(systemctl show -p NextElapseUSecRealtime --value gpuoc-check.timer 2>&1); last: $(tail -n 1 $ST/check.log 2>&1)"
  echo "gpu-maint flag: $(ls -d $MAINT 2>&1)"; echo "drop-ins: $(ls /etc/systemd/system/{ssh,gdm}.service.d/after-gpuoc.conf 2>&1 | tr '\n' ' ')" ;;
*) echo "usage: gpuocalways.sh on|off|status"; exit 2 ;;
esac
