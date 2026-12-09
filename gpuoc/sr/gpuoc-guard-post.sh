#!/bin/sh
# gpuoc-guard-post.sh (2026-12-04; root; second ExecStopPost of gpuoc-guard.service, review 1 important 5):
# when the guard tripped (tempguard writes /run/tempguard.tripped), gpuoc is put on hold: the next boots serve in the stock clocks until
# /var/lib/gpuoc/hold is moved away (an operator may move it away after checking why it was written).  The trip itself already stopped and masked (--runtime) the four llama units.
[ -e /run/tempguard.tripped ] || exit 0
mkdir -p /var/lib/gpuoc
echo "$(date '+%F %T') gpuoc-guard tripped: $(cat /run/tempguard.tripped)" >> /var/lib/gpuoc/hold
sync
logger -t gpuoc-guard -p daemon.crit "tripped, gpuoc on hold: $(cat /run/tempguard.tripped)"
exit 0
