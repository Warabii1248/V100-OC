#!/bin/bash
# sr-prep.sh: the caller's preparation for sr.sh (same as m5a.sh 528-541, minus persistenced): v100-fan off, both fans 255 by hwmon, gdm off
HW=$(grep -l '^nct' /sys/class/hwmon/hwmon*/name 2>/dev/null | head -n 1 | xargs -r dirname)
CH2=$(sed -n 's/^FAN2_PWM=\([0-9][0-9]*\).*/\1/p' /etc/v100-fan.conf 2>/dev/null | tail -n 1)
[ -n "$HW" ] && [ -d "$HW" ] && [ -n "$CH2" ] && [ "$CH2" != 1 ] || { echo "PREP_ABORT hwmon '$HW' FAN2_PWM '$CH2'"; exit 2; }
timeout 30 systemctl stop v100-fan; echo "stop v100-fan rc=$? $(systemctl is-active v100-fan)"
for ch in "$CH2" 1; do echo 1 > "$HW/pwm${ch}_enable"; echo 255 > "$HW/pwm${ch}"; done
for ch in "$CH2" 1; do [ "$(cat $HW/pwm$ch)" = 255 ] && [ "$(cat $HW/pwm${ch}_enable)" = 1 ] || { echo "PREP_ABORT pwm$ch not 255"; exit 2; }; done
timeout 90 systemctl stop gdm; echo "stop gdm rc=$? $(systemctl is-active gdm)"
sleep 3
echo "dri holders: $(for f in $(find /proc/[0-9]*/fd -maxdepth 1 -lname '/dev/dri/*' 2>/dev/null); do p=${f#/proc/}; p=${p%%/*}; echo -n "$p:$(cat /proc/$p/comm) "; done)"
echo "nvidia_drm refcnt $(cat /sys/module/nvidia_drm/refcnt)"
echo PREP_DONE
