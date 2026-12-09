#!/bin/bash
# 2026-12-09 (the fast form r3 made the default): M5A_FAST (unset = 0 = as before).
# m5a.sh (2026-11-30, M5a / M5b, draft 3; SCRIPT-SPEC-M5.md draft 4 §3.2; built on m5-1.sh = M5-1): root, run detached
# (systemd-run --unit=m5a -p RuntimeMaxSec=3600 -p TimeoutStopSec=900 -p KillMode=mixed --setenv=HANDS=<list> [--setenv=RBH=<list>] bash .../k6pb/m5a.sh; its helpers rmstate.py, pramin.py, kcmp.py are read from the same k6pb/ folder).
# One boot of the ECC-off series: SCRIPT-SPEC-M5 §3.1 is done (units-before.sh, stage2-ecc.sh off, v100-reboot.sh, stage2-postboot.sh OK).
# HANDS (comma separated, 1..4): k2p k3p k3pb k0pb k3pb0 k4pb0 k5pb0 kxpb kyapb kybpb kzapb kzbpb kzcpb kzdpb kzepb kwapb kwbpb kwcpb kvapb kvbpb kvcpb kvdpb kvepb kvfpb kucpb kd5pb kd3pb kd6pb kd7pb k6pb k6all k3 k4p k5p, or none (a window with the PRAMIN control and readback only).
# RBH (SCRIPT-SPEC-M5e.md 4; 1 or 0 per hand, comma separated, as many as HANDS; unset = all 1): whether the window's readback runs W<n>h (the write
# after the hand, then its reads); 0 = W<n>h is skipped and logged as such.  Each hand gets its
# own window of this boot: window 1 = `rmmod nvidia_drm` (M5-1's form R); window n > 1 = the release of the holder (nvidia_drm stays
# unloaded, so the last close stops the RM again; M5-1's F).
# Per window: quiet time (kcycle-run.sh: v100-unlock + 120 s and last CUDA tool + 120 s for window 1, last CUDA tool + 60 s later) ->
# [window n > 1: verify <state>] -> envcheck -> open the window -> window checks (window-safe tools only: rmstate, kread, kcmp, the PG500
# kread, v100-unlock status) -> PRAMIN control (write, evict, read at once, evict, 30 s, read) -> kstep <hand> -> PRAMIN readback (evict,
# read; then, if that read is OK or DIFF, W<n>h: write, evict, read) -> reads ->
# the holder's open (the re-init) -> H -> cuprobe, hbmcheck 1 GiB and the whole card, Xid, ECC Disabled, verify <state after> -> E.
# Inside a window (the V100's RM down) nothing that opens the V100 runs: no nvidia-smi, verify, snapshot, envcheck, CUDA tool or v100-fan.
# Writes to the GPU: v100-unlock apply --ndiv 82 (as hbm-oc at every boot), stage2.py kstep <hand>, pramin.py (0x001700 and the PRAMIN
# window only, into the VRAM test regions).  Kernel interfaces: the frame buffer console's vtcon bind, `rmmod nvidia_drm`.
# No return to the production form at the end (P26).  Way to a reboot (HUNG = a step still running at its limit; CARD_UNTRUSTED = the V100
# failed after a hand or a re-init, or something opened it inside a window; REBOOT_NEEDED = kstep says so; CHILD_AT_FINISH): logged with
# the kernel log, `shutdown -r +1` (else `systemctl reboot --no-block`, else REBOOT_FAILED).  The V100 units stay disabled (ECC-off
# series), so the next boot is the test form.
# Last lines: M5A_DONE (every hand passed) | M5A_STOPPED window=<n> hand=<h> why=<...> checks=ok (stopped without writing more, card
# checked; also when the re-init after a hand that leaves k4 / k5 / kx / kya / kyb / kza / kzb / kzc / kzd / kze / kwa / kwb / kwc / kva / kvb / kvc / kvd / kve / kvf / kuc / kd5 / kd3 / kd6 / kd7 verifies as boot: INIT_WROTE_BOOT) | the reboot word | ABORT (before the
# first window, nothing written but the clock).
set -u
H=/opt/gpuoc
P=$H/k6pb
BDF=0000:23:00.0
PGBDF=0000:2d:00.0
BRIDGE=0000:21:01.0
CARDS="0000:23:00.0 0000:25:00.0 0000:2d:00.0"
SYSPCI=/sys/bus/pci/devices
MODDIR=/sys/module/nvidia_drm
VTDIR=/sys/class/vtconsole
NVPROC=/proc/driver/nvidia/gpus
UNLOCK=/usr/local/sbin/v100-unlock
FANCONF=/etc/v100-fan.conf
MAINT=/var/lib/gpu-maint
TRIP=/var/lib/hbm-oc/$BDF.tripped
HANDS=${HANDS:-k2p,k3p}
RM_DOWN="??.??.??.??.??"                                                 # information's Video BIOS while the RM is down (rm_get_vbios_version, open RM source)
STAMP=$(date +%H%M%S)
T0=$(date +%s)
L=$H/m5a-$STAMP.log
SNAP=$H/m5a-$STAMP.snapshot.json
ENVF=$H/m5a-$STAMP.envcheck.json
PRP=$H/m5a-$STAMP.pramin.progress
PY2="python3 -I -B $H/stage2.py --snap $SNAP"
SIX="llama-server llama-server-fn llama-server-tp llama-server-pg v100-phase hbm-oc"   # disabled by stage2-ecc.sh off
USER_ENV="XDG_RUNTIME_DIR=/run/user/1000"                                  # for `systemctl --user` of gpuoc (linger is on)
Q_FIRST=${M5A_Q_FIRST:-120}; Q_NEXT=${M5A_Q_NEXT:-60}; Q_UNLOCK=${M5A_Q_UNLOCK:-120}; Q_ENV=${M5A_Q_ENV:-60}; ENV_MAX=280; PRAMIN_HOLD=${M5A_PRAMIN_HOLD:-30}   # kcycle-run.sh 44; kstep takes an envcheck file at most 300 s old
# 2026-12-02 (73d5800e, fast-boot trial): the waits above can be set by M5A_Q_FIRST / M5A_Q_NEXT / M5A_Q_UNLOCK / M5A_Q_ENV / M5A_PRAMIN_HOLD (0..600 s); unset = as before
FAST=${M5A_FAST:-0}; [[ "$FAST" =~ ^[01]$ ]] || { echo "m5a: bad M5A_FAST '$FAST' (0 or 1)" >&2; exit 2; }   # 12-09 fast form
RT_POLL=${M5A_RT_POLL:-1}   # 2026-12-03 (o210 fast boot): run_timed's poll interval (s); unset = 1 as before; 0.05..1
[[ "$RT_POLL" =~ ^(1|0\.[0-9]{1,3})$ ]] && awk -v p="$RT_POLL" 'BEGIN { exit (p >= 0.05 && p <= 1) ? 0 : 1 }' || { echo "m5a: bad M5A_RT_POLL '$RT_POLL' (0.05..1)" >&2; exit 2; }
for _q in "$Q_FIRST" "$Q_NEXT" "$Q_UNLOCK" "$Q_ENV" "$PRAMIN_HOLD"; do [[ "$_q" =~ ^[0-9]{1,3}$ ]] && [ "$_q" -le 600 ] || { echo "m5a: bad wait value '$_q' (0..600)" >&2; exit 2; }; done
FINISHED=; REBOOTING=; BG=; HOLD=; POST_INIT=; IN_HAND=; DONE=; WFORM=; FBCON_OFF=; WIN=0; HAND=-; STATE=boot; PASSED=; INIT_BOOT=; VLAST=
CUP_RC=-; INIT_S=-; OPEN_S=-; XID0=-; XID1=-; VB_W=-; VB_F=-; T_UNLOCK=; T_CUDA=; T_ENV=; WHY=; PREV_JSON=

# The sub PC's timeout is uutils coreutils 0.10.0: it does not reset an ignored SIGTERM in the child and, without -k, waits for the
# child after its signal.  So every timeout here gets -k 10, and finish / reboot_path use a handler (trap ':'), not an ignore (trap '').
timeout() { command timeout -k 10 "$@"; }
log() { echo "$(date +%T.%3N) $*" >> "$L"; sync "$L"; }
klog() {   # klog <label>: kernel lines of NVRM / nvidia since the start
  { echo "[klog $1]"; timeout 30 journalctl -k -b --no-pager -q --since "@$T0" 2>/dev/null | grep -E 'NVRM|nvidia' | tail -n 50; } >> "$L"; sync "$L"
}
xid_count() { local d; d=$(timeout 30 journalctl -k -b --no-pager -q 2>/dev/null) || { echo -1; return; }; printf '%s\n' "$d" | grep -c "NVRM: Xid (PCI:0000:23:00"; }
xid_gate() {   # xid_gate <label>: a new V100 Xid since the start (or an unreadable count) = CARD_UNTRUSTED; never call it inside $( )
  XID1=$(xid_count); log "V100 Xid count after $1: $XID1 (start $XID0)"
  [ "$XID1" -ge 0 ] 2>/dev/null && [ "$XID1" -le "$XID0" ] || { reboot_path CARD_UNTRUSTED "V100 Xid $XID0 -> $XID1 after $1"; exit 4; }
}

# run_timed <limit s> <out file> cmd...: in the background, kill -0 once a second, at the limit kill -9 and give up (never waited for:
# a child in D state would block wait).  rc 124 = limit.  BG holds the running child for finish.
run_timed() {
  local to=$1 out=$2 pid t0=$SECONDS; shift 2
  "$@" > "$out" 2>&1 &
  pid=$!; BG=$pid
  while kill -0 "$pid" 2>/dev/null; do
    sleep "$RT_POLL"
    if [ $((SECONDS - t0)) -ge "$to" ]; then kill -9 "$pid" 2>/dev/null; log "LIMIT ${to}s reached, given up: $*"; return 124; fi
  done
  wait "$pid"; local rc=$?
  BG=
  return $rc
}

reboot_path() {   # reboot_path <word> <why>: the V100 units stay disabled (ECC-off series: the next boot is the test form)
  [ -n "$REBOOTING" ] && return 0
  trap ':' TERM INT HUP                                             # a signal from here on must not skip the reboot request
  REBOOTING=1
  log "$1: $2 -> reboot (window $WIN, hand $HAND; the V100 units stay disabled)"
  klog "$1"
  if timeout 30 shutdown -r +1 >> "$L" 2>&1; then log "shutdown -r +1 scheduled"
  elif timeout 30 systemctl reboot --no-block >> "$L" 2>&1; then log "systemctl reboot --no-block requested"
  else log "REBOOT_FAILED: neither shutdown -r +1 nor systemctl reboot worked"; fi
}

reads() {   # reads <label>: rmstate (5 words + the RMTRAIN words) and stage2.py kread (325 words) of the V100; window-safe (BAR0 reads only)
  local o=$H/m5a-$STAMP.$1 rc
  run_timed 30 "$o.rmstate.txt" python3 -I -B "$P/rmstate.py" "$1"; rc=$?
  log "rmstate $1 rc=$rc $(grep -h '^RMSTATE ' "$o.rmstate.txt" | head -n 1)"
  log "rmtrain $1 $(grep -h '^RMTRAIN ' "$o.rmstate.txt" | head -n 1 | cut -c1-200)"
  [ "$rc" = 124 ] && return 124
  run_timed 60 "$o.kread.log" python3 -I -B "$H/stage2.py" kread "$o.kread.json"; rc=$?
  log "kread $1 rc=$rc $(tail -n 1 "$o.kread.log") refctrl=$(refctrl "$o.kread.json")"
  [ "$rc" = 124 ] && return 124
  return 0
}
refctrl() { sed -n 's/.*"9a0210": *"\([0-9a-f]*\)".*/\1/p' "$1" 2>/dev/null | head -n 1; }

info() {   # info <label>: /proc/driver/nvidia/gpus/<bdf>/information of the three cards (does not open /dev/nvidia*)
  local c f
  for c in $CARDS; do
    f=$NVPROC/$c/information
    log "info $1 $c vbios=$(sed -n 's/^Video BIOS:[[:space:]]*//p' "$f" 2>/dev/null)"
  done
}
pm() { log "pm $1 V100 power_state=$(cat $SYSPCI/$BDF/power_state 2>&1) runtime=$(cat $SYSPCI/$BDF/power/runtime_status 2>&1) bridge runtime=$(cat $SYSPCI/$BRIDGE/power/runtime_status 2>&1)"; }

# holders: every process with an fd on /dev/nvidia0 or on the V100's DRM nodes, or a mapping of /dev/nvidia0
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
others() { local n out= f p; for n in /dev/nvidiactl /dev/nvidia-uvm /dev/nvidia1 /dev/nvidia2; do for f in $(find /proc/[0-9]*/fd -maxdepth 1 -lname "$n" 2>/dev/null); do p=${f#/proc/}; p=${p%%/*}; out="$out $p:$(cat /proc/$p/comm 2>/dev/null)@${n##*/}"; done; done; echo "${out# }"; }

ECCW=$(cat /etc/gpuoc/ecc 2>/dev/null | tr -d ' \r\n'); [ "$ECCW" = Enabled ] || ECCW=Disabled   # 2026-12-04: the declared ECC mode (as stage2.py ECC_EXPECT_PATH)
ecc_ok() {   # ecc_ok <label>: with ECC on, the V100's "<corrected>,<uncorrected>,<pending>" (volatile, device memory) must be 0,0,No, else
  # hold (gpuoc off until a person looks) and CARD_UNTRUSTED; with ECC off nothing
  [ "$ECCW" = Enabled ] || return 0
  local ec rc
  run_timed 60 "$L.ecccnt" nvidia-smi -i "$BDF" --query-gpu=ecc.errors.corrected.volatile.total,ecc.errors.uncorrected.volatile.total,retired_pages.pending --format=csv,noheader,nounits; rc=$?
  [ "$rc" = 124 ] && { reboot_path HUNG "nvidia-smi ECC counts $1"; exit 4; }
  ec=$(tr -d ' \r' < "$L.ecccnt" | head -n 1); log "ECC counts $1 (corrected,uncorrected,pending): '$ec' rc=$rc"
  [ "$rc" = 0 ] && [ "$ec" = "0,0,No" ] || { [ -d /var/lib/gpuoc ] && { echo "$(date '+%F %T') m5a ECC counts $1 $ec rc=$rc" >> /var/lib/gpuoc/hold; timeout 10 sync -f /var/lib/gpuoc; }; reboot_path CARD_UNTRUSTED "ECC counts $1 '$ec' rc=$rc (want 0,0,No)"; exit 4; }
}
unhealthy() {   # unhealthy <nvidia-smi -q file>: as hbm-oc's unhealthy() (empty = healthy)
  local q; q=$(tr -s ' ' < "$1")
  case "$q" in *"GPU 0000"*) ;; *) echo "nvidia-smi -q unreadable"; return ;; esac
  case "$q" in *"Pending Page Blacklist : Yes"*) echo "page retirement pending"; return ;; esac
  case "$q" in *"GPU Recovery Action : "*) case "$q" in *"GPU Recovery Action : None"*) ;; *) echo "GPU recovery action is not None"; return ;; esac ;; esac
}
smi_summary() { grep -E "Persistence Mode|ECC Mode|Current *:|Memory *: [0-9]+ MHz|Retired|Single Bit|Double Bit|Pending|Recovery Action" "$1" | head -n 40 | sed "s/^/[smi $2] /" >> "$L"; sync "$L"; }

kmod() { [ -d "$MODDIR" ] && echo "loaded(refcnt $(cat "$MODDIR/refcnt" 2>/dev/null))" || echo unloaded; }
drv() { local d; d=$(readlink "$SYSPCI/$BDF/driver" 2>/dev/null) && echo "${d##*/}" || echo none; }
vbios() {   # the V100's Video BIOS field of information ("??.??.??.??.??" = RM down; "none" = no entry)
  local f=$NVPROC/$BDF/information
  [ -e "$f" ] || { echo none; return; }
  sed -n 's/^Video BIOS:[[:space:]]*//p' "$f" 2>/dev/null
}
fbcons() { local v out=; for v in "$VTDIR"/vtcon*; do out="$out ${v##*/}:$(cat "$v/name" 2>/dev/null | tr ' ' '_'):$(cat "$v/bind" 2>/dev/null)"; done; echo "${out# }"; }
drm_holders() {   # every process with an fd on any /dev/dri node (any card: rmmod needs nvidia_drm unused)
  local out= f p
  for f in $(find /proc/[0-9]*/fd -maxdepth 1 -lname '/dev/dri/*' 2>/dev/null); do p=${f#/proc/}; p=${p%%/*}; out="$out $p:$(cat /proc/$p/comm 2>/dev/null)@$(readlink "$f" 2>/dev/null | sed 's|^/dev/dri/||')"; done
  echo "${out# }"
}
metered() {   # the HBM clock v100-unlock status meters for 23:00.0 (resource0 only; window-safe); empty when not exactly one line
  timeout 60 "$UNLOCK" status 2>&1 | awk 'index(tolower($0), "23:00.0") && match($0, /metered [0-9]+(\.[0-9]+)?/) { print substr($0, RSTART + 8, RLENGTH - 8); n++ } END { exit (n == 1) ? 0 : 1 }'
}
at_1107() { awk -v a="$1" 'BEGIN { d = a - 1107.0; exit (a != "" && d < 0.05 && d > -0.05) ? 0 : 1 }'; }
state_after() {   # state_after <hand> <state before> (kcycle-run.sh 101-110)
  case "$1" in k2p|k3p|k3pb|k0pb|k3pb0|k3|none) echo "$2" ;; k4p|k4pb0) echo k4 ;; k5p|k5pb0) echo k5 ;; kxpb) echo kx ;; kyapb) echo kya ;; kybpb) echo kyb ;; kzapb) echo kza ;; kzbpb) echo kzb ;; kzcpb) echo kzc ;; kzdpb) echo kzd ;; kzepb) echo kze ;; kwapb) echo kwa ;; kwbpb) echo kwb ;; kwcpb) echo kwc ;; kvapb) echo kva ;; kvbpb) echo kvb ;; kvcpb) echo kvc ;; kvdpb) echo kvd ;; kvepb) echo kve ;; kvfpb) echo kvf ;; kucpb) echo kuc ;; kd5pb) echo kd5 ;; kd3pb) echo kd3 ;; kd6pb) echo kd6 ;; kd7pb) echo kd7 ;; k6pb) echo k6 ;; k6all) echo k6 ;; esac
}
verify_name() { case "$1" in boot) echo s0 ;; *) echo "$1" ;; esac; }
check_hands() {   # check_hands <list>: "ok", or why not (known hands, 1..4, each accepted by the state the ones before it leave: K_P_BEFORE / K_BEFORE)
  local st=boot nh=0 h
  for h in ${1//,/ }; do
    nh=$((nh + 1))
    case "$h:$st" in
      k2p:*|none:*|k3p:boot|k3pb:boot|k0pb:boot|k3pb0:boot|k3:boot|k4p:boot|k5p:k4|k4pb0:boot|k5pb0:k4|kxpb:k4|kyapb:k4|kybpb:k4|kzapb:k4|kzbpb:k4|kzcpb:k4|kzdpb:k4|kzepb:k4|kwapb:k4|kwbpb:k4|kwcpb:k4|kvapb:k4|kvbpb:k4|kvcpb:k4|kvdpb:k4|kvepb:k4|kvfpb:k4|kucpb:k4|kd5pb:kuc|kd3pb:kuc|kd6pb:kuc|kd7pb:kuc|k6pb:k5|k6all:boot) ;;
      *) echo "hand '$h' is unknown or not accepted after state '$st'"; return ;;
    esac
    st=$(state_after "$h" "$st")
  done
  [ "$nh" -ge 1 ] && [ "$nh" -le 4 ] || { echo "1..4 hands, not $nh"; return; }
  echo ok
}
check_rbh() {   # check_rbh <list> <number of hands>: "ok", or why not (1 or 0 per hand, comma separated, no empty element, as many as hands)
  local rest=$1 e c=0 more=1
  while [ "$more" = 1 ]; do
    case "$rest" in *,*) e=${rest%%,*}; rest=${rest#*,} ;; *) e=$rest; more=0 ;; esac
    case "$e" in 0|1) ;; *) echo "element $((c + 1)) is '$e', not 0 or 1"; return ;; esac
    c=$((c + 1))
  done
  [ "$c" = "$2" ] || { echo "$c element(s) for $2 hand(s)"; return; }
  echo ok
}
rbh_of() {   # rbh_of <window n>: 1 or 0 for that window's hand (RBH unset = 1; RBH was checked at the start)
  if [ -z "${RBH+x}" ]; then echo 1; else echo "${RBHA[$(($1 - 1))]}"; fi
}
route_kstep() {   # route_kstep <rc> <last line> <REBOOT word or empty> <window opened: 1 or empty> <hand>: go | hung | reboot | reverted | nothing
  if [ "$1" = 124 ]; then echo hung                                   # still running at the limit
  elif [ "$1" = 0 ] && [ "$2" = "STAGE2_STEP kstep-$5 OK" ]; then echo go
  elif [ "$3" = REBOOT_NEEDED ] || { [ -z "$3" ] && [ -n "$4" ]; }; then echo reboot   # kstep says so, or its window opened without a word
  elif [ "$3" = REBOOT_NOT_NEEDED ]; then echo reverted               # the window opened, kstep stopped before an MR, rows at their values
  else echo nothing; fi                                               # rc 12 (precondition) or a failure before the window: nothing written
}
wait_until() {   # wait_until <epoch s> <label>: by the clock
  local rem
  while :; do rem=$(( $1 - $(date +%s) )); [ "$rem" -gt 0 ] || return 0; log "waiting $rem s ($2)"; sleep "$rem"; done
}

form_r() {   # 0 = nvidia_drm removed (window); 1 = R did not start, or the module is still loaded after rmmod; exits on a limit
  local t0=$SECONDS rf dh v rc
  [ -d "$MODDIR" ] || { log "R: nvidia_drm is not loaded at the start of R"; return 1; }
  while :; do
    rf=$(cat "$MODDIR/refcnt" 2>/dev/null); dh=$(drm_holders)
    [ "$rf" = 0 ] && [ -z "$dh" ] && break
    [ $((SECONDS - t0)) -ge 30 ] && { log "R: cannot start after 30 s: nvidia_drm refcnt '$rf', /dev/dri holders [$dh]"; return 1; }
    sleep 2
  done
  log "R: nvidia_drm refcnt 0 and no /dev/dri holder after $((SECONDS - t0)) s; consoles: $(fbcons)"
  for v in "$VTDIR"/vtcon*; do
    [ "$(cat "$v/name" 2>/dev/null)" = "(M) frame buffer device" ] && [ "$(cat "$v/bind" 2>/dev/null)" = 1 ] || continue
    run_timed 10 "$L.vtcon" sh -c "echo 0 > $v/bind"; rc=$?   # run_timed: a child in D state (console_lock) does not hold the bash (M5-1 review m-1)
    log "R: ${v##*/} (frame buffer console) unbind rc=$rc bind=$(cat "$v/bind" 2>/dev/null)"
    [ "$rc" = 124 ] && { reboot_path HUNG "vtcon unbind of ${v##*/} (limit)"; exit 4; }
    FBCON_OFF="$FBCON_OFF ${v##*/}"
  done
  run_timed 60 "$L.rmmod" rmmod nvidia_drm; rc=$?
  log "R: rmmod nvidia_drm rc=$rc out='$(tr '\n' ' ' < "$L.rmmod" 2>/dev/null | cut -c1-160)' nvidia_drm $(kmod)"
  klog rmmod
  [ "$rc" = 124 ] && { reboot_path HUNG "rmmod nvidia_drm still running at 60 s"; exit 4; }
  [ -d "$MODDIR" ] && { log "R: nvidia_drm still loaded after rmmod (rc=$rc)"; return 1; }
  return 0
}

window_check() {   # window_check <label>: a holder inside the window, or the RM up again without one, = an unknown re-init at 1107 MHz
  local v h o
  v=$(vbios); h=$(holders); o=$(others)
  log "window $1 V100 vbios='$v' driver=$(drv) nvidia_drm $(kmod) holders=[$h] others=[$o]"
  [ -z "$h" ] || { reboot_path CARD_UNTRUSTED "a holder opened the V100 inside the window: $h"; exit 4; }
  [ -z "$o" ] || { reboot_path CARD_UNTRUSTED "nvidiactl / nvidia-uvm / another card held inside the window (a GPU may be attached without an fd on nvidia0): $o"; exit 4; }
  case "$VB_W:$v" in                                                # once "??", the field must stay "??" until our own open
    "$RM_DOWN":"$RM_DOWN"|-:*) ;;
    *) reboot_path CARD_UNTRUSTED "the V100's RM came up inside the window without a holder (vbios '$v')"; exit 4 ;;
  esac
  VB_W=$v
}

window_checks() {   # window_checks <n>: window-safe tools only; WHY gets what failed (empty = all good)
  local n=$1 o=$H/m5a-$STAMP.W$1 dv ps m r
  WHY=
  reads "W$n" || { reboot_path HUNG "reads W$n"; exit 4; }
  dv=$(grep -h '^RMSTATE ' "$o.rmstate.txt" 2>/dev/null | sed -n 's/.*DEVINIT_FLAG(02240c)=\([0-9a-f]*\).*/\1/p')
  { [ -n "$dv" ] && [ $(( 0x$dv & 2 )) = 2 ]; } || WHY="$WHY devinit-flag='$dv'"
  ps=$(cat "$SYSPCI/$BDF/power_state" 2>&1); [ "$ps" = D0 ] || WHY="$WHY power_state=$ps"
  run_timed 30 "$o.kcmp.txt" python3 -I -B "$P/kcmp.py" "$PREV_JSON" "$o.kread.json"; r=$?
  sed "s/^/[kcmp W$n] /" "$o.kcmp.txt" >> "$L"; sync "$L"
  [ "$r" = 0 ] || WHY="$WHY kcmp-rc$r"
  run_timed 60 "$o.pg.kread.log" python3 -I -B "$H/stage2.py" --bdf "$PGBDF" kread "$o.pg.kread.json"; r=$?
  log "PG500 kread W$n rc=$r $(tail -n 1 "$o.pg.kread.log")"
  [ "$r" = 124 ] && { reboot_path HUNG "PG500 kread W$n"; exit 4; }
  m=$(metered); at_1107 "$m" || WHY="$WHY metered='$m'"
  log "window checks W$n: devinit=$dv power_state=$ps kcmp against ${PREV_JSON##*/} metered=$m -> ${WHY:-OK}"
}

pramin_op() {   # pramin_op <label> <op>: pramin.py with a limit; every line of it is fsynced into $PRP first (a PRAMIN load that never returns stops the CPU)
  local o=$H/m5a-$STAMP.$1.pramin-$2.txt rc
  log "pramin $1 $2 start"
  run_timed 60 "$o" python3 -I -B "$P/pramin.py" "$1" "$2" --progress "$PRP"; rc=$?
  grep -E '^PRAMIN' "$o" | tail -n 40 | sed "s/^/[pramin] /" >> "$L"; sync "$L"
  log "pramin $1 $2 rc=$rc last=$(tail -n 1 "$o" 2>/dev/null)"
  [ "$rc" = 124 ] && { reboot_path HUNG "pramin $1 $2 still running at 60 s"; exit 4; }
  return $rc
}

readback() {   # readback <n>: evict, then read the test regions (before the RM wakes); then (old OK or DIFF only, and RBH of the window not 0) write after the hand (W<n>h: write; at once read; window check; evict; read); rc of the failing op (old first)
  local old new=- a=- w e r
  window_check "W$1r"
  pramin_op "W$1" evict; old=$?; [ "$old" = 0 ] || return $old
  pramin_op "W$1" read; old=$?
  if [ "$(rbh_of "$1")" = 0 ]; then                                 # RBH=0 for this window: none of the five steps of W<n>h runs
    log "readback W$1: W${1}h skipped (RBH=0)"
  elif [ "$old" = 0 ] || [ "$old" = 1 ]; then                       # the write after the hand: does the DRAM take a write now (new = the first of the write, the evict and the later read that was not 0)
    pramin_op "W${1}h" write; w=$?; new=$w
    if [ "$w" = 0 ]; then
      pramin_op "W${1}h" read; a=$?                                  # at once: may come from the L2, so a rc of it is no verdict on the DRAM (it is the return value only when old = 0 and new = 0)
      window_check "W${1}h"
      pramin_op "W${1}h" evict; e=$?; new=$e
      if [ "$e" = 0 ]; then
        pramin_op "W${1}h" read; r=$?; new=$r
      fi
    fi
  fi
  log "readback W$1: old=$old new=$new at_once=$a"
  reads "W${1}x" || { reboot_path HUNG "reads W${1}x"; exit 4; }
  log "metered W${1}x '$(metered)'"
  if [ "$old" = 0 ]; then
    [ "$new" != 0 ] && [ "$new" != - ] && return $new
    [ "$a" != 0 ] && [ "$a" != - ] && return $a
    return 0
  fi
  return $old
}

open_holder() {   # open_holder <label>: the first open with the RM down = rm_init_adapter (limit 120 s); from here until post_checks ends a stop = the way to a reboot
  local ts
  ts=$(date +%s.%N)
  POST_INIT=1
  sleep 7200 2>> "$L" <> /dev/nvidia0 &                             # read-write open (as CUDA does); a failed open is written into the log
  HOLD=$!
  log "holder $HOLD started (open of /dev/nvidia0, $1)"
  while :; do
    if [ "$(readlink /proc/$HOLD/fd/0 2>/dev/null)" = /dev/nvidia0 ] && [ "$(cat /proc/$HOLD/comm 2>/dev/null)" = sleep ]; then break; fi
    kill -0 "$HOLD" 2>/dev/null || { klog open-failed; reboot_path CARD_UNTRUSTED "the open of /dev/nvidia0 failed (holder exited, $1)"; exit 4; }
    awk -v a="$ts" -v b="$(date +%s.%N)" 'BEGIN { exit (b - a >= 120) ? 0 : 1 }' && { reboot_path HUNG "open of /dev/nvidia0 (rm_init_adapter) still running at 120 s ($1)"; exit 4; }
    sleep 0.05
  done
  OPEN_S=$(awk -v a="$ts" -v b="$(date +%s.%N)" 'BEGIN { printf "%.2f", b - a }')
  log "holder $HOLD has /dev/nvidia0 open after $OPEN_S s ($1)"
  klog "open-$1"
}

release_holder() {   # release_holder <label>: the holder's close (nvidia_drm unloaded: the RM goes down); up to 60 s for it to end (M5-1 review m-1)
  local t0=$SECONDS
  kill "$HOLD" 2>/dev/null
  while kill -0 "$HOLD" 2>/dev/null; do
    [ $((SECONDS - t0)) -ge 60 ] && { reboot_path CHILD_AT_FINISH "the holder $HOLD still alive 60 s after its release ($1; close stuck)"; exit 4; }
    sleep 0.2
  done
  log "holder $HOLD released ($1) after $((SECONDS - t0)) s"
  HOLD=
}

hbmcheck_run() {   # hbmcheck_run <label> <passes> <short|full> <limit s> (kcycle-run.sh 400-421): ECC is off, every flipped bit counts
  local o=$H/m5a-$STAMP.hbm-$1.txt free res rc gib err need
  run_timed 60 "$o.free" nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits -i "$BDF"; rc=$?
  [ "$rc" = 124 ] && { reboot_path HUNG "nvidia-smi free ($1)"; exit 4; }
  free=$(tr -d ' \r' < "$o.free" | grep -E '^[0-9]+$' | tail -n 1)
  [ "$rc" = 0 ] && [ -n "$free" ] && [ "$free" -ge 4096 ] || { reboot_path CARD_UNTRUSTED "free memory rc=$rc '$free' ($1)"; exit 4; }
  if [ "$3" = short ]; then res=$((free - 1024 - 768)); else res=768; fi
  log "hbmcheck $1 start ($2 pass(es), free $free MiB, reserve $res MiB)"
  run_timed "$4" "$o" sudo -u gpuoc "$H/hbmcheck" "$BDF" "$2" "$res"; rc=$?
  T_CUDA=$(date +%s)
  grep -E "^device|copy bandwidth|pattern test|mismatched|RESULT|CUDA error" "$o" | sed "s/^/[hbmcheck $1] /" >> "$L"; sync "$L"
  [ "$rc" = 124 ] && { reboot_path HUNG "hbmcheck $1"; exit 4; }
  gib=$(sed -n 's/^pattern test: \([0-9][0-9]*\) GiB.*/\1/p' "$o" | head -n 1)
  err=$(sed -n 's/^RESULT errors=\([0-9][0-9]*\)$/\1/p' "$o" | head -n 1)
  need=1; [ "$3" = full ] && need=$(( (free - 3072) / 1024 ))         # the whole card: as kcycle-run.sh 422-423 and stage2-postboot.sh 101
  log "hbmcheck $1 rc=$rc tested ${gib:-?} GiB (need $need) errors=${err:-?}"
  [ "$rc" = 0 ] && [ "${err:-x}" = 0 ] && [ "${gib:-0}" -ge "$need" ] || { reboot_path CARD_UNTRUSTED "hbmcheck $1 rc=$rc errors=${err:-?} gib=${gib:-?} (need $need)"; exit 4; }
  ecc_ok "after hbmcheck $1"   # with ECC on the pattern test sees corrected data: the counts are the verdict
}

verify_try() {   # verify_try <label> <state>: stage2.py verify while the RM is up (nvidia-smi inside); 0 = the card is in that state; VLAST = why not
  local o=$H/m5a-$STAMP.$1.verify.txt st rc last
  st=$(verify_name "$2")
  run_timed 150 "$o" $PY2 --ndiv 82 verify "$st"; rc=$?
  last=$(tail -n 1 "$o" 2>/dev/null)
  tail -n 12 "$o" | sed "s/^/[verify $1] /" >> "$L"; sync "$L"
  log "verify $1 $st rc=$rc last='$last'"
  [ "$rc" = 124 ] && { reboot_path HUNG "verify $1 (nvidia-smi inside)"; exit 4; }
  VLAST="$st rc=$rc: $last"
  [ "$rc" = 0 ] && [ "$last" = "STAGE2_STEP verify-$st OK" ]
}
verify_state() {   # verify_state <label> <state> <fail word>: verify_try, and on a failure ABORT (exit 2) or CARD_UNTRUSTED (the way to a reboot)
  verify_try "$1" "$2" && return 0
  [ "$3" = ABORT ] && { log "ABORT: verify $1 $VLAST (before the first window)"; exit 2; }
  reboot_path CARD_UNTRUSTED "verify $1 $VLAST"; exit 4
}

post_checks() {   # post_checks <label> <state>: the card after a re-init, the RM up through the holder
  local CL=$H/m5a-$STAMP.$1.cuprobe.log rc u ecc
  info "H$1"; pm "H$1"
  reads "H$1" || { reboot_path HUNG "reads H$1"; exit 4; }
  ecc_ok "H$1 (right after the re-init, before cuprobe)"   # ECC on: a lost MR4 in the window would show here first (review 1, important 3)
  if [ "$FAST" = 1 ]; then log "post_checks $1: cuprobe, hbmcheck 1107 (1 GiB, 30 GiB), nvidia-smi -q, ECC mode, ECC counts at verify SKIPPED (fast form; verify $2 below stays, gpuocboot checks both cards at 97 later)"; else   # 12-09 fast form
  UUID=$(sed -n 's/^GPU UUID:[[:space:]]*//p' $NVPROC/$BDF/information 2>/dev/null)
  log "cuprobe $1 start (CUDA_VISIBLE_DEVICES=$UUID)"
  run_timed 120 "$CL.out" sudo -u gpuoc env CUDA_VISIBLE_DEVICES="$UUID" "$H/cuprobe" "$BDF" "$CL"; CUP_RC=$?
  T_CUDA=$(date +%s)
  log "cuprobe $1 rc=$CUP_RC last=$(tail -n 1 "$CL" 2>/dev/null)"
  sed "s/^/[cuprobe $1] /" "$CL" >> "$L" 2>/dev/null; sync "$L"
  [ "$CUP_RC" = 124 ] && { reboot_path HUNG "cuprobe $1 ($(tail -n 1 "$CL" 2>/dev/null))"; exit 4; }
  [ "$CUP_RC" = 0 ] && [ "$(tail -n 1 "$CL" 2>/dev/null)" = "CUPROBE OK" ] || { reboot_path CARD_UNTRUSTED "cuprobe $1 rc=$CUP_RC"; exit 4; }
  xid_gate "cuprobe $1"
  hbmcheck_run "$1-1gib" 1 short 180
  hbmcheck_run "$1-full" 10 full 900
  xid_gate "hbmcheck $1"
  run_timed 60 "$L.smi-$1" nvidia-smi -q -i "$BDF"; rc=$?
  [ "$rc" = 124 ] && { reboot_path HUNG "nvidia-smi -q $1"; exit 4; }
  smi_summary "$L.smi-$1" "$1"
  u=$(unhealthy "$L.smi-$1"); [ "$rc" = 0 ] && [ -z "$u" ] || { reboot_path CARD_UNTRUSTED "nvidia-smi -q $1 rc=$rc $u"; exit 4; }
  run_timed 60 "$L.ecc-$1" nvidia-smi --query-gpu=ecc.mode.current --format=csv,noheader -i "$BDF"; rc=$?
  [ "$rc" = 124 ] && { reboot_path HUNG "nvidia-smi ECC $1"; exit 4; }
  ecc=$(tr -d ' \r' < "$L.ecc-$1" | grep -m1 -E '^(Enabled|Disabled)$')
  log "ECC $1 rc=$rc mode '$ecc'"
  [ "$rc" = 0 ] && [ "$ecc" = "$ECCW" ] || { reboot_path CARD_UNTRUSTED "ECC mode after $1 is '$ecc' (rc=$rc), not $ECCW"; exit 4; }
  ecc_ok "at verify $1"   # ECC on: once more after the pattern tests
  fi   # 12-09 fast form
  # the state after the hand (review d3 m-1): a hand that leaves k4 / k5 / kx / kya / kyb / kza / kzb / kzc / kzd / kze / kwa / kwb / kwc / kva / kvb / kvc / kvd / kve / kvf / kuc / kd5 / kd3 / kd6 / kd7 whose re-init verifies as boot = the re-init wrote the boot
  # values (an answer of M5b, not a fault: the card passed cuprobe and hbmcheck); neither = CARD_UNTRUSTED
  if [ "$2" = boot ]; then verify_state "E$1" boot CARD_UNTRUSTED
  elif ! verify_try "E$1" "$2"; then
    verify_try "E${1}b" boot || { reboot_path CARD_UNTRUSTED "verify E$1: the card is neither $2 nor boot after the re-init ($VLAST)"; exit 4; }
    INIT_BOOT=1
    log "INIT_WROTE_BOOT window $1: after the re-init the card verifies as boot, not $2"
  fi
  reads "E$1" || { reboot_path HUNG "reads E$1"; exit 4; }
  xid_gate "E$1"
  PREV_JSON=$H/m5a-$STAMP.E$1.kread.json                             # the last kread with the RM up: the next window is compared with it
  POST_INIT=; IN_HAND=
}

end_no_write() {   # end_no_write <why>: nothing (more) is written in this window; the V100 is opened and checked, then the run ends
  log "NO_WRITE window $WIN ($HAND): $1"
  [ -n "$HOLD" ] || open_holder "after-$WIN"
  post_checks "$WIN" "$STATE"
  release_holder F; info F; VB_F=$(vbios)
  reads F || { reboot_path HUNG "reads F"; exit 4; }
  xid_gate F
  DONE=1
  log "M5A_STOPPED window=$WIN hand=$HAND why=$1 passed=[${PASSED# }] state=$STATE vbios_f=$VB_F checks=ok"
  exit 0
}

stop_between() {   # stop_between <why>: between two windows (the RM up through the holder, the last window's checks passed): release and end
  log "STOP before window $WIN ($HAND): $1"
  release_holder F; info F; VB_F=$(vbios)
  reads F || { reboot_path HUNG "reads F"; exit 4; }
  xid_gate F
  DONE=1
  log "M5A_STOPPED window=$WIN hand=$HAND why=$1 passed=[${PASSED# }] state=$STATE vbios_f=$VB_F checks=ok"
  exit 0
}

finish() {   # EXIT trap: no return to the production form (P26)
  [ -n "$FINISHED" ] && return 0
  FINISHED=1
  trap ':' TERM INT HUP
  log "finish start (rebooting=${REBOOTING:-no} bg=${BG:-none} hold=${HOLD:-none} window=$WIN hand=$HAND post_init=${POST_INIT:-no} in_hand=${IN_HAND:-no})"
  if [ -n "$BG" ] && kill -0 "$BG" 2>/dev/null; then
    reboot_path CHILD_AT_FINISH "pid $BG still running"
    log "pid $BG was: $(timeout 5 cat /proc/$BG/cmdline 2>/dev/null | tr '\0' ' ' | cut -c1-80)"
  fi
  if [ -n "$HOLD" ] && kill -0 "$HOLD" 2>/dev/null && [ "$(readlink /proc/$HOLD/fd/0 2>/dev/null)" != /dev/nvidia0 ]; then
    reboot_path CHILD_AT_FINISH "the holder $HOLD is still inside its open of /dev/nvidia0, or exiting with its close stuck"
  fi
  if [ -n "$IN_HAND" ]; then reboot_path CARD_UNTRUSTED "stopped after a hand ran in window $WIN, before the re-init and its checks ended"; fi
  if [ -n "$POST_INIT" ]; then reboot_path CARD_UNTRUSTED "stopped after a re-init began, before its checks ended"; fi
  [ -n "$REBOOTING" ] && { log "finish skipped: a reboot is on its way (the holder is left to systemd)"; return 0; }
  if [ -n "$HOLD" ] && kill -0 "$HOLD" 2>/dev/null; then
    kill "$HOLD" 2>/dev/null
    local t0=$SECONDS
    while kill -0 "$HOLD" 2>/dev/null && [ $((SECONDS - t0)) -lt 60 ]; do sleep 0.2; done
    if kill -0 "$HOLD" 2>/dev/null; then reboot_path CHILD_AT_FINISH "the holder $HOLD is still alive 60 s after its release (close stuck)"; log "finish skipped: a reboot is on its way"; return 0; fi
    log "holder $HOLD released at finish after $((SECONDS - t0)) s"
    HOLD=
  fi
  [ "$WFORM" = R ] && [ -z "$HOLD" ] && log "the V100's RM is left down and nvidia_drm is unloaded: the next open of the V100 is a re-init at 1107 MHz without the checks after it"
  log "finish done: test form kept (P26): nvidia-persistenced/gdm/v100-fan $(timeout 10 systemctl is-active nvidia-persistenced gdm v100-fan 2>/dev/null | tr '\n' '/'), nvidia_drm $(kmod), V100 driver $(drv), consoles $(fbcons)"
}
trap 'finish' EXIT
trap 'log "signal received"; exit 3' TERM INT HUP

# ---- the hand list (before anything): known hands, each accepted by the state the ones before it leave (kstep's K_P_BEFORE / K_BEFORE)
log "m5a start FAST=$FAST HANDS=$HANDS RBH=${RBH-default}, boot $(cat /proc/sys/kernel/random/boot_id), V100 DRM nodes: $DRMNODES"
log "waits: Q_FIRST=$Q_FIRST Q_NEXT=$Q_NEXT Q_UNLOCK=$Q_UNLOCK Q_ENV=$Q_ENV PRAMIN_HOLD=$PRAMIN_HOLD RT_POLL=$RT_POLL"
ch=$(check_hands "$HANDS"); [ "$ch" = ok ] || { log "ABORT: HANDS=$HANDS: $ch"; exit 2; }
if [ -n "${RBH+x}" ]; then                                           # RBH set (an empty value too): one 1 or 0 per hand, else ABORT before the clock
  read -ra HA <<< "${HANDS//,/ }"
  cr=$(check_rbh "$RBH" "${#HA[@]}"); [ "$cr" = ok ] || { log "ABORT: RBH=$RBH: $cr"; exit 2; }
  IFS=, read -ra RBHA <<< "$RBH"
fi

# ---- the start: a fresh boot of the ECC-off series (nvidia_drm loaded, the RM up, the units disabled, the flag and tripped in place)
log "nvidia_drm $(kmod) consoles $(fbcons) V100 driver $(drv) vbios '$(vbios)'"
[ "$(drv)" = nvidia ] || { log "ABORT: the V100 is not bound to nvidia at the start"; exit 2; }
[ -d "$MODDIR" ] || { log "ABORT: nvidia_drm is not loaded at the start (a window of an earlier run?); start from a fresh boot"; exit 2; }
case "$(vbios)" in "$RM_DOWN"|none|"") log "ABORT: the V100's RM is not up at the start (vbios '$(vbios)')"; exit 2 ;; esac
[ "$(cat $SYSPCI/$BDF/vendor 2>/dev/null):$(cat $SYSPCI/$BDF/device 2>/dev/null)" = "0x10de:0x1db6" ] || { log "ABORT: $BDF is not 10de:1db6"; exit 2; }
for f in "$P/rmstate.py" "$P/pramin.py" "$P/kcmp.py" "$H/stage2.py" "$H/hbmtiming.py" "$H/cuprobe" "$H/hbmcheck" "$UNLOCK"; do [ -e "$f" ] || { log "ABORT: missing $f"; exit 2; }; done
md5sum "$0" "$P/rmstate.py" "$P/pramin.py" "$P/kcmp.py" "$H/stage2.py" "$H/hbmtiming.py" "$H/cuprobe" "$H/hbmcheck" "$UNLOCK" >> "$L" 2>&1; sync "$L"
chrt -f 50 true > /dev/null 2>&1 || { log "ABORT: chrt -f 50 true failed (stage2.py kstep needs SCHED_FIFO 50)"; exit 2; }
[ -d "$MAINT" ] || { log "ABORT: $MAINT is missing (stage2-ecc.sh off makes it; kstep's check_env needs it)"; exit 2; }
[ -e "$TRIP" ] || { log "ABORT: $TRIP is missing (stage2-ecc.sh off puts it: hbm-oc must not overclock in the series)"; exit 2; }
for u in $SIX; do
  e=$(timeout 20 systemctl is-enabled "$u" 2>/dev/null | head -n 1); a=$(timeout 20 systemctl is-active "$u" 2>/dev/null | head -n 1)
  [ "$e" != enabled ] && [ "$a" != active ] && [ "$a" != activating ] || { log "ABORT: $u is enabled=$e active=$a (the ECC-off series has it disabled and stopped)"; exit 2; }
done
case "$(systemctl is-active v100-tune 2>/dev/null)" in active|activating|reloading) log "ABORT: v100-tune is running"; exit 2 ;; esac
qt=$(timeout 30 sudo -u gpuoc env "$USER_ENV" systemctl --user is-active v100-tune-queue.timer v100-tune-queue.service fn-chain app-dev.lizardbyte.app.Sunshine.service 2>/dev/null | tr '\n' ' ')
log "user units (v100-tune-queue.timer v100-tune-queue.service fn-chain Sunshine): '$qt'"
[ "$qt" = "inactive inactive inactive inactive " ] || { log "ABORT: the tune queue timer / service, fn-chain or Sunshine is not inactive, or unreadable (the plan stops them first)"; exit 2; }
log "modeset=$(cat $MODDIR/parameters/modeset 2>&1) power/control V100=$(cat $SYSPCI/$BDF/power/control) bridge=$(cat $SYSPCI/$BRIDGE/power/control)"
XID0=$(xid_count); log "V100 Xid count at start: $XID0"
[ "$XID0" -ge 0 ] 2>/dev/null || { log "ABORT: the V100 Xid count is unreadable ('$XID0')"; exit 2; }
run_timed 60 "$L.smi-b0" nvidia-smi -q -i "$BDF"; rc=$?
[ "$rc" = 124 ] && { reboot_path HUNG "nvidia-smi B0"; exit 4; }
[ "$rc" = 0 ] || { log "ABORT: nvidia-smi -q B0 rc=$rc"; exit 2; }
smi_summary "$L.smi-b0" B0
u=$(unhealthy "$L.smi-b0"); [ -z "$u" ] || { log "ABORT: the V100 is not healthy at B0 ($u)"; exit 2; }
run_timed 60 "$L.smi-pl" nvidia-smi --query-gpu=pci.bus_id,persistence_mode,power.limit,clocks.mem,ecc.mode.current --format=csv,noheader; rc=$?
[ "$rc" = 124 ] && { reboot_path HUNG "nvidia-smi power B0"; exit 4; }
sed 's/^/[B0 cards] /' "$L.smi-pl" >> "$L"; sync "$L"
em=$(grep -i '^00000000:23:00.0,' "$L.smi-pl" | awk -F', *' '{ print $5 }' | tr -d ' \r')
[ "$em" = "$ECCW" ] || { log "ABORT: the V100's ECC mode is '$em', not $ECCW (/etc/gpuoc/ecc; ECC on only with Enabled there)"; exit 2; }
# the retired pages (DBE 2 on this V100): none within 2 MiB of a PRAMIN test region (an address read both as bytes and as a 4 KiB page number)
run_timed 60 "$L.retired" nvidia-smi -i "$BDF" --query-retired-pages=retired_pages.address,retired_pages.cause --format=csv,noheader; rc=$?
[ "$rc" = 124 ] && { reboot_path HUNG "nvidia-smi retired pages"; exit 4; }
sed 's/^/[retired pages] /' "$L.retired" >> "$L"; sync "$L"
[ "$rc" = 0 ] || { log "ABORT: nvidia-smi --query-retired-pages rc=$rc"; exit 2; }
# every retired page must be read as an address (review d3 m-3): the count of B0's Retired Pages (single + double bit) = the addresses read
rp=$(awk '/^ *Retired Pages *$/ { f = 1; next } f && /Single Bit ECC/ { s = $NF } f && /Double Bit ECC/ { print s, $NF; exit }' "$L.smi-b0")
rs=${rp% *}; rd=${rp#* }; na=$(grep -cE '^0x[0-9a-fA-F]+' "$L.retired")
case "$rs:$rd" in *[!0-9:]*|:*|*:) log "ABORT: the retired page counts of B0 are unreadable ('$rp')"; exit 2 ;; esac
[ "$na" = $((rs + rd)) ] || { log "ABORT: $na retired page address(es) read, B0 counts $rs + $rd"; exit 2; }
near=$(grep -oE '^0x[0-9a-fA-F]+' "$L.retired" | while read -r a; do
  for v in $((a)) $((a << 12)); do for s in $((8 << 30)) $((16 << 30)) $((24 << 30)); do
    r=$((s + 0x123000)); [ "$v" -ge $((r - (2 << 20))) ] && [ "$v" -lt $((r + 4096 + (2 << 20))) ] && echo "$a"
  done; done
done)
[ -z "$near" ] || { log "ABORT: retired page(s) near a PRAMIN test region: $near"; exit 2; }
info B0; pm B0
reads B0 || { reboot_path HUNG "reads B0"; exit 4; }
ecc_ok B0   # ECC on: the card since the S-R re-init, before any window (review 1, important 2)
run_timed 60 "$L.apps" nvidia-smi --query-compute-apps=pid,process_name --format=csv,noheader -i "$BDF"; rc=$?
[ "$rc" = 124 ] && { reboot_path HUNG "nvidia-smi compute apps"; exit 4; }
[ "$rc" = 0 ] || { log "ABORT: nvidia-smi compute apps rc=$rc"; exit 2; }
[ -s "$L.apps" ] && { log "ABORT: compute apps on the V100: $(tr '\n' ' ' < "$L.apps")"; exit 2; }
m=$(metered); log "v100-unlock metered at the start '$m' (the boot clock 877.5 expected)"

# ---- snapshot and the PG500 column at the boot clock, then the V100 to NDIV 82 (kcycle-run.sh 571-585)
run_timed 150 "$L.snapshot" $PY2 snapshot "$SNAP"; rc=$?
tail -n 12 "$L.snapshot" | sed 's/^/[snapshot] /' >> "$L"; sync "$L"
[ "$rc" = 124 ] && { reboot_path HUNG "snapshot"; exit 4; }
[ "$rc" = 0 ] && [ "$(tail -n 1 "$L.snapshot")" = "STAGE2_STEP snapshot OK" ] || { log "ABORT: snapshot rc=$rc"; exit 2; }
run_timed 150 "$L.pgcheck" $PY2 pgcheck; rc=$?
tail -n 6 "$L.pgcheck" | sed 's/^/[pgcheck] /' >> "$L"; sync "$L"
[ "$rc" = 124 ] && { reboot_path HUNG "pgcheck"; exit 4; }
[ "$rc" = 0 ] && [ "$(tail -n 1 "$L.pgcheck")" = "STAGE2_STEP pgcheck OK" ] || { log "ABORT: pgcheck rc=$rc"; exit 2; }
timeout 120 "$UNLOCK" apply --ndiv 82 --card "$BDF" >> "$L" 2>&1; rc=$?
T_UNLOCK=$(date +%s)
m=$(metered); log "v100-unlock apply --ndiv 82 $BDF rc=$rc, metered now '$m'"
[ "$rc" = 0 ] && at_1107 "$m" || { log "ABORT: the clock apply failed or the V100 does not meter 1107.0"; exit 2; }
verify_state B1 boot ABORT
reads B1 || { reboot_path HUNG "reads B1"; exit 4; }
info B1; pm B1

# ---- fans: v100-fan calls nvidia-smi, so it is stopped; both fans to 255 through hwmon (kcycle-run.sh fan_locate / fan_max)
HW=$(grep -l '^nct' /sys/class/hwmon/hwmon*/name 2>/dev/null | head -n 1 | xargs -r dirname)
CH2=$(sed -n 's/^FAN2_PWM=\([0-9][0-9]*\).*/\1/p' "$FANCONF" 2>/dev/null | tail -n 1)
[ -n "$HW" ] && [ -d "$HW" ] && [ -n "$CH2" ] && [ "$CH2" != 1 ] || { log "ABORT: hwmon '$HW' / FAN2_PWM '$CH2' unknown"; exit 2; }
timeout 30 systemctl stop v100-fan; log "stop v100-fan rc=$?"
for ch in "$CH2" 1; do echo 1 > "$HW/pwm${ch}_enable"; echo 255 > "$HW/pwm${ch}"; done
for ch in "$CH2" 1; do
  [ "$(cat "$HW/pwm$ch")" = 255 ] && case "$(cat "$HW/pwm${ch}_enable")" in 0|1) true;; *) false;; esac || { log "ABORT: pwm$ch did not read back 255"; exit 2; }   # nct6797 reads enable 0 (full speed) or 1 at pwm 255: both full speed
done
log "fans: pwm$CH2 (V100) and pwm1 (PG500) at 255"

# ---- every holder of /dev/nvidia0 and of the V100's DRM nodes closed
ecc_ok "before the window (the RM goes down)"   # volatile counts are lost with the RM (review 1, important 2)
timeout 60 systemctl stop nvidia-persistenced; log "stop nvidia-persistenced rc=$? $(systemctl is-active nvidia-persistenced)"
timeout 90 systemctl stop gdm; log "stop gdm rc=$? $(systemctl is-active gdm)"
t0=$SECONDS
while :; do
  h0=$(holders)
  [ -z "$h0" ] && break
  [ $((SECONDS - t0)) -ge 60 ] && { log "HOLDERS_LEFT after 60 s: $h0"; exit 2; }
  sleep 2
done
o0=$(others)
log "no holder of /dev/nvidia0 / $DRMNODES after $((SECONDS - t0)) s; others: [$o0]"
[ -z "$o0" ] || { log "ABORT: nvidiactl / nvidia-uvm / another card held before the window: $o0 (window_check would stop the run inside it)"; exit 2; }
if [ "$FAST" = 1 ]; then log "sleep 5 SKIPPED (fast form)"; else sleep 5; fi
info A; pm A
reads A || { reboot_path HUNG "reads A"; exit 4; }
PREV_JSON=$H/m5a-$STAMP.A.kread.json

# ---- the windows
for h in ${HANDS//,/ }; do
  WIN=$((WIN + 1)); HAND=$h
  log "== window $WIN: hand $h (state before: $STATE)"
  if [ "$WIN" = 1 ]; then
    wait_until $((T_UNLOCK + Q_UNLOCK)) "v100-unlock + $Q_UNLOCK s"
    [ -n "$T_CUDA" ] && wait_until $((T_CUDA + Q_FIRST)) "last CUDA tool + $Q_FIRST s"
  else
    wait_until $((T_CUDA + Q_NEXT)) "last CUDA tool + $Q_NEXT s"
    verify_state "V$WIN" "$STATE" CARD_UNTRUSTED                     # the RM up through the holder: the state the last window left
  fi
  run_timed 120 "$H/m5a-$STAMP.W$WIN.envcheck.txt" $PY2 envcheck "$ENVF"; rc=$?
  T_ENV=$(date +%s)
  log "envcheck W$WIN rc=$rc $(tail -n 1 "$H/m5a-$STAMP.W$WIN.envcheck.txt")"
  [ "$rc" = 124 ] && { reboot_path HUNG "envcheck W$WIN (nvidia-smi)"; exit 4; }
  [ "$rc" = 23 ] && { reboot_path HUNG "envcheck W$WIN: RM_HUNG"; exit 4; }
  if [ "$rc" != 0 ]; then
    [ "$WIN" = 1 ] && { log "ABORT: envcheck W1 rc=$rc (nothing written but the clock)"; exit 2; }
    stop_between "envcheck rc=$rc"
  fi
  # open the window
  VB_W=-
  if [ "$WIN" = 1 ]; then
    form_r || { log "ABORT: R did not open the window (nothing written but the clock)"; exit 2; }
    WFORM=R
  else
    release_holder "window $WIN"
    t5=$SECONDS                                                     # the close stops the RM (M5-1's F: 40 ms); up to 5 s (review d3 m-8)
    while [ "$(vbios)" != "$RM_DOWN" ] && [ $((SECONDS - t5)) -lt 5 ]; do sleep 0.1; done
    log "window $WIN: vbios '$(vbios)' $((SECONDS - t5)) s after the release"
  fi
  info "W$WIN"; pm "W$WIN"
  window_check "W$WIN"
  [ "$VB_W" = "$RM_DOWN" ] || end_no_write "the RM is not down in window $WIN (vbios '$VB_W')"
  window_checks "$WIN"
  [ -z "$WHY" ] || end_no_write "window checks:$WHY"
  # the PRAMIN control: write, evict, read at once (the way to the DRAM and back), evict, hold, read again (kept in the window: refresh)
  window_check "W${WIN}p"
  pramin_op "W$WIN" write; rc=$?; [ "$rc" = 0 ] || end_no_write "PRAMIN write rc=$rc"
  pramin_op "W$WIN" evict; rc=$?; [ "$rc" = 0 ] || end_no_write "PRAMIN evict rc=$rc"
  pramin_op "W$WIN" read; rc=$?
  [ "$rc" = 0 ] || end_no_write "PRAMIN control at once rc=$rc: the way to the DRAM and back (no hand written)"
  pramin_op "W$WIN" evict; rc=$?; [ "$rc" = 0 ] || end_no_write "PRAMIN evict rc=$rc"
  log "PRAMIN hold $PRAMIN_HOLD s"; sleep "$PRAMIN_HOLD"
  window_check "W${WIN}q"
  pramin_op "W$WIN" read; rc=$?
  reads "W${WIN}c" || { reboot_path HUNG "reads W${WIN}c"; exit 4; }
  [ "$rc" = 0 ] || end_no_write "PRAMIN control after $PRAMIN_HOLD s rc=$rc: the DRAM did not keep the words in the window (refresh?) (no hand written)"
  # the hand
  if [ "$h" != none ]; then
    window_check "W${WIN}k"
    [ $(( $(date +%s) - T_ENV )) -ge "$Q_ENV" ] || wait_until $((T_ENV + Q_ENV)) "envcheck + $Q_ENV s"
    [ $(( $(date +%s) - T_ENV )) -le "$ENV_MAX" ] || end_no_write "the envcheck file is older than $ENV_MAX s (no hand written)"
    KP=$H/m5a-$STAMP.W$WIN.$h.kprogress
    KO=$H/m5a-$STAMP.W$WIN.$h.kstep.txt
    IN_HAND=1
    log "kstep $h start (window $WIN)"
    run_timed 180 "$KO" taskset -c 2 $PY2 --ndiv 82 --progress "$KP" --envcheck "$ENVF" kstep "$h"; KRC=$?
    sed "s/^/[kstep-progress] /" "$KP" >> "$L" 2>/dev/null; tail -n 20 "$KO" | sed 's/^/[kstep] /' >> "$L"; sync "$L"
    last=$(tail -n 1 "$KO" 2>/dev/null)
    word=$(grep -E '^(SD_REFUSED|STEP_FAIL kstep-[^ ]+) .* REBOOT_(NOT_)?NEEDED$' "$KO" 2>/dev/null | tail -n 1 | awk '{ print $NF }')
    opened=; grep -qs '^KSTEP .* w window opens' "$KP" && opened=1
    route=$(route_kstep "$KRC" "$last" "$word" "$opened" "$h")
    log "kstep $h rc=$KRC last='$last' word=${word:-none} window_opened=${opened:-no} -> $route"
    case "$route" in
      go) ;;
      hung) reboot_path HUNG "kstep $h still running at 180 s"; exit 4 ;;
      reboot) readback "$WIN"; log "PRAMIN readback after kstep $h rc=$? (recorded only)"
              reboot_path REBOOT_NEEDED "kstep $h rc=$KRC: $last"; exit 4 ;;
      reverted) readback "$WIN"; log "PRAMIN readback after kstep $h rc=$?"
                end_no_write "kstep $h stopped before its MR (REBOOT_NOT_NEEDED, rc=$KRC): $last" ;;
      *) readback "$WIN"; log "PRAMIN readback (kstep wrote nothing) rc=$?"
         end_no_write "kstep $h wrote nothing (rc=$KRC): $last" ;;
    esac
  fi
  # the PRAMIN readback (after the hand, before the RM wakes)
  readback "$WIN"; rc=$?
  [ "$rc" = 0 ] || { reboot_path CARD_UNTRUSTED "PRAMIN readback after $h rc=$rc (the control before it was OK)"; exit 4; }
  # the re-init and the checks
  open_holder "W$WIN"
  EXP=$(state_after "$h" "$STATE")
  post_checks "$WIN" "$EXP"
  if [ -n "$INIT_BOOT" ]; then                                      # the re-init wrote the boot values: the card is checked, no next hand
    STATE=boot; PASSED="$PASSED $h"
    stop_between "INIT_WROTE_BOOT: the re-init after $h verifies as boot, not $EXP"
  fi
  STATE=$EXP
  PASSED="$PASSED $h"
  log "window $WIN ($h) passed: state $STATE"
done

# ---- the end: the holder released (the RM goes down again)
release_holder F
info F; VB_F=$(vbios)
reads F || { reboot_path HUNG "reads F"; exit 4; }
xid_gate F
DONE=1
log "M5A_DONE hands=$HANDS passed=[${PASSED# }] state=$STATE init=${OPEN_S}s vbios_f=$VB_F xid=$XID0->$XID1"
exit 0
