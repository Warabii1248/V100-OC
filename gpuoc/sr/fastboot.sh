#!/bin/bash
# 2026-12-09 (the fast form r3 made the default): no stage2-postboot; m5a with RBH=0 M5A_FAST=1.
# fastboot.sh (2026-12-02, root; ECC-off test form only):
#   systemd-run -p RuntimeMaxSec=1200 --unit=fastboot --collect bash /opt/gpuoc/sr/fastboot.sh
# On a fresh boot of the ECC-off series (stage2-ecc.sh off + v100-reboot.sh): stage2-postboot -> Sunshine / tune queue off -> sr-prep + S-R
# (the V100 re-POSTs with its devinit at 1107 MHz) -> ndiv 65, fans back to auto -> m5a HANDS=k6all with every wait 0 -> persistence on ->
# ndiv 97 (1309.5 MHz) -> v100-fan on -> stage3 verify-at sd 97.  It never starts llama-server (no model on the ECC-off V100) and never
# turns ECC on or off.  Refuses at once (nothing changed) when the V100's ECC is not Disabled (P96: no clock-raising runs with ECC on).
# Log $H/fastboot-<HHMMSS>.log, one line per step with the time; last line FB_DONE <s since boot> or FB_FAIL <step> <why>.
H=/opt/gpuoc; BDF=0000:23:00.0; UNLOCK=/usr/local/sbin/v100-unlock
L=$H/fastboot-$(date +%H%M%S).log
fb() { echo "$(date +%T.%3N) $*" >> "$L"; sync "$L"; }
since() { awk '{printf "%.1f", $1}' /proc/uptime; }
fail() { fb "FB_FAIL $1 $2 (uptime $(since) s)"; exit 1; }
if [ -n "${FB_RT_POLL:-}" ]; then [[ "$FB_RT_POLL" =~ ^(1|0\.[0-9]{1,3})$ ]] && awk -v p="$FB_RT_POLL" 'BEGIN { exit (p >= 0.05 && p <= 1) ? 0 : 1 }' || { echo "fastboot: bad FB_RT_POLL '$FB_RT_POLL' (0.05..1)" >&2; exit 2; }; fi
BOOT=$(cat /proc/sys/kernel/random/boot_id)   # 12-03 review important 2: the sr / m5a logs read below must be of this boot
POLLENV=(); [ -n "${FB_RT_POLL:-}" ] && POLLENV=(--setenv=SR_RT_POLL="$FB_RT_POLL" --setenv=M5A_RT_POLL="$FB_RT_POLL")   # 2026-12-03
fb "fastboot start boot=$(cat /proc/sys/kernel/random/boot_id) uptime=$(since) s rt_poll=${FB_RT_POLL:-default}"
ECCW=$(cat /etc/gpuoc/ecc 2>/dev/null | tr -d ' \r\n'); [ "$ECCW" = Enabled ] || ECCW=Disabled   # 2026-12-04: the declared ECC mode (as stage2.py ECC_EXPECT_PATH)
em=$(timeout 60 nvidia-smi -i "$BDF" --query-gpu=ecc.mode.current --format=csv,noheader 2>&1)
[ "$em" = "$ECCW" ] || fail precondition "the V100's ECC is '$em', not $ECCW (/etc/gpuoc/ecc)"
# 1. the post-boot checks of the ECC-off series
fb "postboot SKIPPED (fast form, 12-09)"
# 2. the user units that hold GPUs or start tune plans
U=$(id -u gpuoc)
timeout 60 sudo -u gpuoc env XDG_RUNTIME_DIR=/run/user/$U systemctl --user stop app-dev.lizardbyte.app.Sunshine.service v100-tune-queue.timer > /dev/null 2>&1
timeout 30 sudo -u gpuoc env XDG_RUNTIME_DIR=/run/user/$U systemctl --user reset-failed app-dev.lizardbyte.app.Sunshine.service v100-tune-queue.timer v100-tune-queue.service > /dev/null 2>&1   # m5a wants "inactive", a stopped Sunshine can read "failed" (12-02 08:51)
qt=$(timeout 30 sudo -u gpuoc env XDG_RUNTIME_DIR=/run/user/$U systemctl --user is-active v100-tune-queue.timer v100-tune-queue.service fn-chain app-dev.lizardbyte.app.Sunshine.service 2>/dev/null | tr '
' ' ')
[ "$qt" = "inactive inactive inactive inactive " ] || fail precondition "user units not inactive: '$qt'"
c=$(ps -u gpuoc -o args | grep -c "[h]ostdeck-agent"); [ "$c" = 0 ] || fail precondition "hostdeck-agent is running ($c)"
fb "user units stopped"
# 3. S-R
o=$(timeout 120 bash $H/sr/sr-prep.sh 2>&1 | tail -n 1); [ "$o" = PREP_DONE ] || fail sr-prep "$o"
timeout 1600 systemd-run --wait --collect --unit=sr -p RuntimeMaxSec=1500 -p TimeoutStopSec=300 -p KillMode=mixed "${POLLENV[@]}" bash $H/sr/sr.sh > /dev/null 2>&1
SRL=$(ls -t $H/sr-*.log | head -n 1); head -n 1 "$SRL" | grep -q "$BOOT" || fail sr "the newest sr log ${SRL##*/} is not of this boot (sr.sh did not start?)"
sl=$(grep -h -E '^[0-9:.]+ SR_' "$SRL" | tail -n 1)
case "$sl" in *SR_DONE*mclk=1107.0*) fb "sr: $sl" ;; *) fail sr "$sl" ;; esac
# 4. back to 877.5 (m5a's snapshot expects the boot clock) and the fans back to auto (m5a sets them)
timeout 120 $UNLOCK apply --ndiv 65 --card "$BDF" > /dev/null 2>&1
for ch in 5 1; do echo 5 > /sys/class/hwmon/hwmon0/pwm${ch}_enable; done
m=$(timeout 60 $UNLOCK status --card "$BDF" | tail -n 1); case "$m" in *"metered 877.5"*) fb "ndiv 65: $m" ;; *) fail ndiv65 "$m" ;; esac
# 5. m5a with the one-window hand and no waits
timeout 3700 systemd-run --wait --collect --unit=m5a -p RuntimeMaxSec=3600 -p TimeoutStopSec=900 -p KillMode=mixed \
  "${POLLENV[@]}" --setenv=HANDS=k6all --setenv=RBH=0 --setenv=M5A_FAST=1 --setenv=M5A_Q_FIRST=0 --setenv=M5A_Q_NEXT=0 --setenv=M5A_Q_UNLOCK=0 --setenv=M5A_Q_ENV=0 --setenv=M5A_PRAMIN_HOLD=0 \
  bash $H/k6pb/m5a.sh > /dev/null 2>&1
ML=$(ls -t $H/m5a-[0-9][0-9][0-9][0-9][0-9][0-9].log | head -n 1); head -n 1 "$ML" | grep -q "$BOOT" || fail m5a "the newest m5a log ${ML##*/} is not of this boot (m5a.sh did not start?)"
ma=$(grep -h -E 'M5A_DONE|M5A_STOPPED|ABORT|CARD_UNTRUSTED|HUNG' "$ML" | tail -n 1 | cut -c1-200)
case "$ma" in *M5A_DONE*state=k6*"xid=0->0"*) fb "m5a: $ma" ;; *) fail m5a "$ma" ;; esac
SNAP=${ML%.log}.snapshot.json; [ -r "$SNAP" ] || fail m5a "no snapshot $SNAP"
# 6. persistence, 97, the fan control, and the registers at 97
systemctl start nvidia-persistenced; timeout 60 nvidia-smi -i "$BDF" -pm 1 > /dev/null 2>&1 || fail pm1 "nvidia-smi -pm 1 failed"
ALLOW_KNOWN_FAIL=ecc-off-route-d-k6 timeout 120 $UNLOCK apply --ndiv 97 --card "$BDF" > /dev/null 2>&1
m=$(timeout 60 $UNLOCK status --card "$BDF" | tail -n 1); case "$m" in *"metered 1309.5"*) fb "ndiv 97: $m" ;; *) fail ndiv97 "$m" ;; esac
systemctl start v100-fan; fb "v100-fan $(systemctl is-active v100-fan)"
v=$(timeout 120 python3 -I -B $H/stage3.py --snap "$SNAP" verify-at sd 97 2>&1 | tail -n 1)
case "$v" in *"STAGE3_VERIFY sd 97 OK"*) fb "verify: $v" ;; *) fail verify "$v" ;; esac
x=$(journalctl -k -b -q --no-pager | grep -c "NVRM: Xid (PCI:0000:23:00")
fb "FB_DONE uptime=$(since) s xid=$x"
