#!/bin/bash
# vbo.sh (2026-12-02; root; ECC-off test form only: the RM `vbios` registry override on the real card).
#   swap stock|override : stop what holds the NVIDIA devices -> rmmod the whole stack -> take the V100 off the PCI bus -> modprobe nvidia ->
#                         bring the PG500 and the GTX 750 Ti up first (persistence on, VBIOS versions checked) -> [override: write the
#                         payload to the global `vbios` key] -> PCI rescan (only the V100 comes back and reads the key at its adapter init) ->
#                         persistence on the V100 -> the other modules back -> v100-fan on.  gdm / Sunshine stay off (restore-prod reboots).
#   llm <pl> <tag> [soak_s] : HBM ndiv 82 (1107, production value; refused -> boot clock, logged), power limit, llama-server (v100-96k),
#                         llmcheck 2 rounds (or --until soak), answers compared with llm-n82a.jsonl, SM / power / throttle sampled each second.
#   end                 : llama-server stopped, power limit 170.
# Checked before anything moves: V100 ECC Disabled (P96), the payload sha256, pl 170..250, soak <= 1800 s, the other GPUs' VBIOS versions.
# The flash is never written: the key lives in the module's table and goes away with rmmod or a reboot.
# Log $H/vbo-<HHMMSS>.log; last line VBO_DONE ... or VBO_FAIL <step> <why>.
H=/opt/gpuoc; V=0000:23:00.0; PG=0000:2d:00.0; GT=0000:25:00.0; U=/usr/local/sbin/v100-unlock
# swap override [name]: the payloads this script accepts (build_xbar_payload.py: XBAR/SYS 1597, VF offset +0/30/60/90/120 MHz; 14:2x +150/180/210/240)
declare -A SHA=([v100pcie_xbar1597_payload.bin]=9c506465b126ee5a6ce811554ba1d15c3e91e84aaaf2bb5ea6da04f379182f98
  [v100pcie_x1597_o30.bin]=bf03f64e9e7f0789dcc16fef54a7bfb0917ceca1a8351bc0ee6592475f382305
  [v100pcie_x1597_o60.bin]=8466ffec16ddca8d150da0177a0d68c7173b5a3005f1c65cd8ce027be854fdb0
  [v100pcie_x1597_o90.bin]=e224de73a192f7bf1f3520f35570044adaaca712802b67ce42e6ff38cdc93b7e
  [v100pcie_x1597_o120.bin]=308cf61de7036448cf3304899a6bee89adc63223dc4b4d61e8126846694a3451
  [v100pcie_x1597_o150.bin]=ac232cb47b32e58b9613b60896cf483613af8492104a025a6eb0fb0b2bf1a31b
  [v100pcie_x1597_o180.bin]=9d642117a091db9cf9c29ab32a1e9b7c78718b1771e60af1a4ade54d3a5d2fc9
  [v100pcie_x1597_o210.bin]=fa2e68a66e30d3a44bb68c10d867328d329c896d7bdc1640226fb301324e60e5
  [v100pcie_x1597_o240.bin]=3649d92899b6b5548318afe41d840f6e46b0a72ff4fa97b694a6595086fcf9fd
  [v100pcie_x1597_o0_sec.bin]=06de667c699519d8f96df7d39b463c817855838dc699b51ec24f5116d35ff9f8
  [v100pcie_x1597_o210_sec.bin]=a9d1da9ef1e30a78729515b1b40e140324f95d6999c58d74295c842b83847e30   # 16:1x: + the XBAR/SYS/NVD caps of P-state 3 (379/371/359)
  # 2026-12-04: lower VF offsets with the same caps, `build_xbar_payload.py prom-23.bin <out> 1597 <N> sec` (the rebuilt +210 matched)
  [v100pcie_x1597_o150_sec.bin]=10b4600a746e13b212d27e113bb235dd1cd7f8ee16cee0ea6d6653e5180d1ab2
  [v100pcie_x1597_o120_sec.bin]=5534d64ebbd697a02b4ce4710b28482350a7ef574aeea6df0125a53878e5a21c
  [v100pcie_x1597_o90_sec.bin]=3a18d256105f043edcca14cb311a17e9fd96d7f9e6772d02ac012c98c23a16dc
  # 16:4x: the PG500-216 images (prom-2d.bin, Image 3 at +0xA00, 344,064 B), XBAR caps raised + VF offset
  [pg500_x1597_o0_sec.bin]=12b7b89844e1545792fb1631905b5858e1d5a4c182bc7bc980cf6c1127892bbe
  [pg500_x1597_o90_sec.bin]=1cf7dc92ed561fe4db261b5fd219d0d1f6b353f6a93d43b26be011fc0c8538f3
  [pg500_x1597_o150_sec.bin]=6f9719860d578289261c33cb0046d4a586832f8484cebef3e41b642a4522942b
  [pg500_x1597_o210_sec.bin]=9f4346e0868d81a50852b87ddb444a0334841dead90beb0927d80237a27b79d1)
# pgswap <pg image> <v100 image>  (16:4x): the PG500 alone gets <pg image> while the V100 stays up: llama units, gdm, v100-fan stopped, nvidia_drm out,
#   PG500 persistence off, no holder on its /dev/nvidiaN, unbind the PG500 (the module stays loaded, as sr.sh S1 does for the V100), write the PG500 key,
#   bind, persistence on (= its RM init reads the key), then the key is written back to <v100 image> (the one already on the V100): the key is global, and
#   sr.sh / m5a re-init the V100 later; they must read the V100's own image.  Run it only after fastboot (S-R) and never run fastboot after it.
# pgecc off|on : the PG500's pending ECC mode (takes effect at the next reboot); the V100's pending mode must not change.  P96: no clock test with ECC on.
# pghbm <passes> : hbmcheck-diag over the PG500.   pgllm <pl> <tag> [ref tag] : pg-96k (18086, PG500 alone) llmcheck 2 rounds at <pl> on the PG500.
VB_V=88.00.7E.00.03; VB_PG=88.00.9C.00.01; VB_GT=82.07.84.00.22
L=$H/vbo-$(date +%H%M%S).log
log() { echo "$(date +%T) $*" >> "$L"; sync "$L"; }
fail() { log "VBO_FAIL $1 $2"; echo "VBO_FAIL $1 $2"; exit 1; }
smi() { timeout 120 nvidia-smi "$@"; }
xid() { journalctl -k -b -q --no-pager | grep -c "NVRM: Xid (PCI:${1%.0}"; }   # the kernel writes 0000:23:00 without .0 (15:1x fix: every xid= before this read 0)
rminit() { journalctl -k -b -q --no-pager | grep -c "RmInitAdapter failed"; }
UID_M=$(id -u gpuoc)
uctl() { timeout 60 sudo -u gpuoc env XDG_RUNTIME_DIR=/run/user/$UID_M systemctl --user "$@"; }
ECCW=$(cat /etc/gpuoc/ecc 2>/dev/null | tr -d ' \r\n'); [ "$ECCW" = Enabled ] || ECCW=Disabled   # 2026-12-04: the declared ECC mode (as stage2.py ECC_EXPECT_PATH)
em=$(smi -i $V --query-gpu=ecc.mode.current --format=csv,noheader 2>&1)
[ "$em" = "$ECCW" ] || fail precondition "V100 ECC is '$em', not $ECCW (/etc/gpuoc/ecc)"
log "vbo $* boot=$(cat /proc/sys/kernel/random/boot_id) rminit_fail=$(rminit)"

holders() { for p in /proc/[0-9]*; do ls -l $p/fd 2>/dev/null | grep -qE '/dev/(nvidia|dri/)' && echo -n "$(basename $p):$(cat $p/comm) "; done; }
others_ok() {   # both other GPUs present, persistent, unchanged VBIOS
  local q; q=$(smi --query-gpu=pci.bus_id,vbios_version,persistence_mode --format=csv,noheader 2>&1)
  echo "$q" | grep -qi "00000000:2D:00.0, $VB_PG, Enabled" && echo "$q" | grep -qi "00000000:25:00.0, $VB_GT, Enabled"
}

case "$1" in
swap)
  M=$2; case "$M" in stock|override) ;; *) fail args "mode '$M'";; esac
  if [ "$M" = override ]; then
    N=${3:-v100pcie_xbar1597_payload.bin}; [ -n "${SHA[$N]:-}" ] || fail args "payload '$N' not in the list"; PAY=$H/vbios/$N
    s=$(sha256sum "$PAY" | cut -d' ' -f1); [ "$s" = "${SHA[$N]}" ] || fail precondition "payload sha $s"
    [ "$(stat -c %s "$PAY")" = 335872 ] || fail precondition "payload size"
  fi
  c=$(ps -u gpuoc -o args | grep -c "[h]ostdeck-agent"); [ "$c" = 0 ] || fail precondition "hostdeck-agent is running ($c)"
  systemctl is-active --quiet v100-tune && fail precondition "v100-tune is running (never stopped here)"
  [ -d /var/lib/gpu-maint ] || fail precondition "/var/lib/gpu-maint missing: not the ECC-off test form"
  # 1. everything that holds the devices
  systemctl stop llama-server llama-server-fn llama-server-tp llama-server-pg v100-phase hbm-oc 2>/dev/null
  uctl stop app-dev.lizardbyte.app.Sunshine.service v100-tune-queue.timer > /dev/null 2>&1
  # udev starts nvidia-persistenced again at `modprobe nvidia` (15:24), before the V100 is back, and a daemon started then never takes the V100:
  # keep it masked (runtime only, gone at a reboot) until the V100 is back; the trap unmasks it on any exit
  trap 'systemctl unmask --runtime nvidia-persistenced > /dev/null 2>&1' EXIT
  systemctl mask --runtime nvidia-persistenced > /dev/null 2>&1
  systemctl stop gdm; systemctl stop v100-fan nvidia-persistenced
  for ch in 5 1; do echo 5 > /sys/class/hwmon/hwmon0/pwm${ch}_enable; done   # fans to auto while v100-fan is off (as fastboot.sh)
  for i in $(seq 1 30); do h=$(holders); [ -z "$h" ] && break; sleep 2; done
  if [ -n "$h" ]; then systemctl start nvidia-persistenced v100-fan gdm; fail holders "still open after 60 s: $h (gdm, fan, persistenced started again)"; fi
  log "holders none"
  # the framebuffer console keeps nvidia_drm in use (sr.sh 217-222): unbind it, bind the new one after nvidia_drm is back
  for v in /sys/class/vtconsole/vtcon*; do
    [ "$(cat $v/name 2>/dev/null)" = "(M) frame buffer device" ] && [ "$(cat $v/bind)" = 1 ] && { echo 0 > $v/bind || fail vtcon "unbind $v"; log "vtcon ${v##*/} unbound"; }
  done
  # 2. the stack out, the V100 off the bus, nvidia back for the other two
  rmmod nvidia_drm nvidia_modeset nvidia_uvm nvidia >> "$L" 2>&1 || { modprobe nvidia_drm; for v in /sys/class/vtconsole/vtcon*; do [ "$(cat $v/name)" = "(M) frame buffer device" ] && echo 1 > $v/bind; done; systemctl start nvidia-persistenced v100-fan gdm; fail rmmod "$(lsmod | grep ^nvidia | tr '\n' ' ')"; }
  log "rmmod ok"
  echo 1 > /sys/bus/pci/devices/$V/remove; sleep 1
  [ -e /sys/bus/pci/devices/$V ] && fail remove "V100 still on the bus"
  timeout 120 modprobe nvidia >> "$L" 2>&1 || fail modprobe "rc=$?"
  # persistence by the legacy -pm 1 while the daemon is stopped (15:2x: a daemon started before the rescan never took the V100, and restarting
  # it later would drop the PG500's persistence and re-init it while the key is still in the table)
  smi -i $PG -pm 1 >> "$L" 2>&1; smi -i $GT -pm 1 >> "$L" 2>&1
  others_ok || fail others "$(smi --query-gpu=pci.bus_id,vbios_version,persistence_mode --format=csv,noheader 2>&1 | tr '\n' ' ')"
  log "others up: $(smi --query-gpu=pci.bus_id,vbios_version,persistence_mode --format=csv,noheader | tr '\n' ' ')"
  # 3. the key (override only), then the V100 back
  if [ "$M" = override ]; then
    { printf 'vbios='; cat "$PAY"; } > /proc/driver/nvidia/registry || fail key "write rc=$?"
    log "key written $N ($(stat -c %s "$PAY") B)"
  fi
  r0=$(rminit)
  echo 1 > /sys/bus/pci/rescan
  for i in $(seq 1 30); do [ "$(basename "$(readlink /sys/bus/pci/devices/$V/driver 2>/dev/null)")" = nvidia ] && break; sleep 1; done
  [ "$(basename "$(readlink /sys/bus/pci/devices/$V/driver 2>/dev/null)")" = nvidia ] || fail rescan "V100 not bound to nvidia"
  smi -i $V -pm 1 >> "$L" 2>&1 || fail pm1 "V100 -pm 1 failed, RmInitAdapter failures +$(( $(rminit) - r0 ))"
  q=$(smi -i $V --query-gpu=vbios_version,ecc.mode.current,clocks.max.sm,clocks.max.mem,power.max_limit,power.default_limit --format=csv,noheader 2>&1)
  log "V100 back: $q rminit+$(( $(rminit) - r0 ))"
  others_ok || fail others-after "$(smi --query-gpu=pci.bus_id,vbios_version,persistence_mode --format=csv,noheader 2>&1 | tr '\n' ' ')"
  timeout 120 modprobe nvidia_uvm >> "$L" 2>&1; timeout 120 modprobe nvidia_drm >> "$L" 2>&1
  for v in /sys/class/vtconsole/vtcon*; do [ "$(cat $v/name 2>/dev/null)" = "(M) frame buffer device" ] && [ "$(cat $v/bind)" = 0 ] && echo 1 > $v/bind; done
  systemctl unmask --runtime nvidia-persistenced > /dev/null 2>&1; systemctl start nvidia-persistenced; sleep 2
  pv=$(smi -i $V --query-gpu=persistence_mode --format=csv,noheader 2>&1); [ "$pv" = Enabled ] || fail persistence "V100 persistence '$pv'"
  others_ok || fail others-daemon "$(smi --query-gpu=pci.bus_id,vbios_version,persistence_mode --format=csv,noheader 2>&1 | tr '\n' ' ')"
  systemctl start v100-fan
  echo "$q" | grep -q "^$VB_V, $ECCW" || fail v100 "$q"
  log "VBO_DONE swap $M ${N:-} max=$(echo "$q" | cut -d, -f3) mods=$(lsmod | grep -c ^nvidia) fan=$(systemctl is-active v100-fan) xid=$(xid $V)"
  echo "VBO_DONE swap $M ${N:-} $q" ;;
llm)
  PL=$2; T=$3; SOAK=${4:-0}
  [[ "$PL" =~ ^[0-9]+$ ]] && [ "$PL" -ge 170 ] && [ "$PL" -le 250 ] || fail args "pl $PL"
  [[ "$T" =~ ^[a-z0-9-]+$ ]] || fail args "tag $T"
  [[ "$SOAK" =~ ^[0-9]+$ ]] && [ "$SOAK" -le 1800 ] || fail args "soak $SOAK"
  systemctl stop llama-server llm-ctx-rescue; sleep 2   # llm-ctx-rescue: outside clients (fn-256k via the rescue proxy) made the router unload the test model (14:31)
  timeout 120 $U apply --ndiv 82 --card $V >> "$L" 2>&1; m=$(timeout 60 $U status --card $V | tail -n 1 | sed 's/.*metered/metered/')
  smi -i $V -pl $PL > /dev/null 2>&1; pl=$(smi -i $V --query-gpu=power.limit --format=csv,noheader)
  systemctl start llama-server
  for i in $(seq 1 60); do [ "$(curl -s -o /dev/null -w %{http_code} http://127.0.0.1:18080/health)" = 200 ] && break; sleep 2; done
  (while sleep 1; do smi -i $V --query-gpu=clocks.sm,power.draw,utilization.gpu,temperature.gpu,clocks_throttle_reasons.active --format=csv,noheader,nounits; done) > $H/vbo-$T-smi.txt & W=$!
  if [ "$SOAK" -gt 0 ]; then A="--rounds 1 --until $(( $(date +%s) + SOAK ))"; else A="--rounds 2"; fi
  sudo -u gpuoc bash -c "cd $H && timeout $(( SOAK + 900 )) python3 -I -B sr/llmcheck.py --model v100-96k --tag llm-vbo-$T $A > /dev/null 2> llm-vbo-$T.err"; rc=$?
  kill $W
  s=$(python3 -I -B - "$H/llm-vbo-$T.jsonl" "$H/llm-n82a.jsonl" "$H/vbo-$T-smi.txt" <<'PY'
import json, sys, collections, statistics as st
ref = {json.loads(l)["q"]: json.loads(l)["sha"] for l in open(sys.argv[2])}
rs = [json.loads(l) for l in open(sys.argv[1]) if l.startswith("{") and '"sha"' in l]
tp = collections.defaultdict(list)
for r in rs: tp[r["q"]].append(r["tps"])
rows = []
for l in open(sys.argv[3]):
    p = [x.strip() for x in l.split(",")]
    try: rows.append((float(p[0]), float(p[1]), float(p[2]), float(p[3]), p[4]))
    except (ValueError, IndexError): pass
b = [r for r in rows if r[2] >= 90]
c = collections.Counter(r[4] for r in b).most_common(2)
print("answers=%d same=%d/%d tps=%s busy=%d sm_med=%s sm_max=%s pw_med=%s temp_max=%s thr=%s" % (len(rs), sum(r["sha"] == ref.get(r["q"]) for r in rs), len(rs),
      [round(sum(v)/len(v), 2) for q, v in sorted(tp.items())], len(b), b and st.median(r[0] for r in b), b and max(r[0] for r in b),
      b and round(st.median(r[1] for r in b), 1), rows and max(r[3] for r in rows), c))
PY
)
  log "VBO_DONE llm $T pl=$pl $m rc=$rc $s xid=$(xid $V)"; echo "VBO_DONE llm $T pl=$pl $m rc=$rc $s xid=$(xid $V)" ;;
pgecc)
  W=$2; case "$W" in off) MD=0; WANT=Disabled;; on) MD=1; WANT=Enabled;; *) fail args "pgecc '$W'";; esac
  # 16:4x: the same purpose rule as the ECC hook on the command line (P96): off only for the ECC-off test form, on only to go back to production
  case "$W:${ECC_PURPOSE:-}" in off:oc-test|on:production-restore|on:ecc-on-test) ;; *) fail precondition "pgecc $W needs ECC_PURPOSE (off: oc-test, on: production-restore or ecc-on-test), got '${ECC_PURPOSE:-}'";; esac
  log "pgecc $W ECC_PURPOSE=$ECC_PURPOSE"
  # 17:2x: the PG500's ECC switch reaches the InfoROM only at the driver teardown of the shutdown (EEN read 1 cleared bit right after -e 0 and 2
  # after the reboot).  After a swap / pgswap in this boot (16:41) the teardown never wrote it: refuse in such a boot.
  b=$(cat /proc/sys/kernel/random/boot_id); grep -l "boot=$b" $H/vbo-[0-9]*.log 2>/dev/null | xargs -r grep -hE "^[0-9:]+ vbo (swap|pgswap)" | grep -q . && fail precondition "this boot had a vbo swap/pgswap: the PG500 ECC switch is not written at the shutdown then (16:41); reboot first"
  systemctl stop llama-server-pg llama-server-fn llama-server-tp 2>/dev/null; sleep 2
  n=$(smi -i $PG --query-compute-apps=pid --format=csv,noheader 2>&1 | grep -c '[0-9]'); [ "$n" = 0 ] || fail pgecc "PG500 has $n compute processes"
  v0=$(smi -i $V --query-gpu=ecc.mode.pending --format=csv,noheader 2>&1)
  # 17:0x: never send -e when the pending mode already reads $WANT.  The InfoROM keeps the setting as a run of bits cleared one per -e (EEN +8,
  # odd = on, pg500-ecc-persist-20261202.md); the second `-e 0` at 16:41:39 most likely cleared one more bit and stored "on" again (an inference)
  p0=$(smi -i $PG --query-gpu=ecc.mode.pending --format=csv,noheader 2>&1)
  if [ "$p0" = "$WANT" ]; then log "VBO_DONE pgecc $W already pending=$p0 (no -e sent) xid=$(xid $PG)"; echo "VBO_DONE pgecc $W already pending=$p0 (no -e sent) xid=$(xid $PG)"; exit 0; fi
  out=$(smi -i $PG -e $MD 2>&1); log "nvidia-smi -i $PG -e $MD: $(echo "$out" | paste -sd' ')"
  p=$(smi -i $PG --query-gpu=ecc.mode.pending --format=csv,noheader 2>&1); v1=$(smi -i $V --query-gpu=ecc.mode.pending --format=csv,noheader 2>&1)
  [ "$v1" = "$v0" ] || fail pgecc "the V100 pending mode changed ($v0 -> $v1): do not reboot before checking"
  [ "$p" = "$WANT" ] || fail pgecc "PG500 pending '$p', wanted $WANT"
  log "VBO_DONE pgecc $W pg_pending=$p v100_pending=$v1 xid=$(xid $PG)"; echo "VBO_DONE pgecc $W pg_pending=$p v100_pending=$v1 xid=$(xid $PG)" ;;
pgswap)
  N=$2; VN=$3
  case "$N" in pg500_*) ;; *) fail args "pg image '$N'";; esac; case "$VN" in v100pcie_*) ;; *) fail args "v100 image '$VN'";; esac
  for f in "$N" "$VN"; do [ -n "${SHA[$f]:-}" ] || fail args "'$f' not in the list"
    s=$(sha256sum "$H/vbios/$f" | cut -d' ' -f1); [ "$s" = "${SHA[$f]}" ] || fail precondition "sha of $f: $s"; done
  [ "$(stat -c %s $H/vbios/$N)" = 344064 ] && [ "$(stat -c %s $H/vbios/$VN)" = 335872 ] || fail precondition "payload sizes"
  pe=$(smi -i $PG --query-gpu=ecc.mode.current --format=csv,noheader 2>&1); [ "$pe" = "$ECCW" ] || fail precondition "PG500 ECC is '$pe', not $ECCW (/etc/gpuoc/ecc)"
  vm=$(smi -i $V --query-gpu=clocks.max.sm,persistence_mode --format=csv,noheader 2>&1); [ "$vm" = "1590 MHz, Enabled" ] || fail precondition "V100 is '$vm' (the V100 override must be on and persistent)"
  c=$(ps -u gpuoc -o args | grep -c "[h]ostdeck-agent"); [ "$c" = 0 ] || fail precondition "hostdeck-agent is running ($c)"
  systemctl is-active --quiet v100-tune && fail precondition "v100-tune is running (never stopped here)"
  [ -d /var/lib/gpu-maint ] || fail precondition "/var/lib/gpu-maint missing: not the ECC-off test form"
  MIN=$(awk '/Device Minor/ {print $3}' /proc/driver/nvidia/gpus/$PG/information); [[ "$MIN" =~ ^[0-9]+$ ]] || fail precondition "PG500 minor '$MIN'"
  systemctl stop llama-server llama-server-fn llama-server-tp llama-server-pg v100-phase hbm-oc 2>/dev/null
  uctl stop app-dev.lizardbyte.app.Sunshine.service v100-tune-queue.timer > /dev/null 2>&1
  systemctl stop gdm v100-fan; for ch in 5 1; do echo 5 > /sys/class/hwmon/hwmon0/pwm${ch}_enable; done
  for v in /sys/class/vtconsole/vtcon*; do
    [ "$(cat $v/name 2>/dev/null)" = "(M) frame buffer device" ] && [ "$(cat $v/bind)" = 1 ] && { echo 0 > $v/bind || fail vtcon "unbind $v"; log "vtcon ${v##*/} unbound"; }
  done
  lsmod | grep -q '^nvidia_drm ' && { rmmod nvidia_drm >> "$L" 2>&1 || { systemctl start v100-fan; fail rmmod "nvidia_drm in use"; }; }
  smi -i $PG -pm 0 >> "$L" 2>&1
  pgh() { for p in /proc/[0-9]*; do ls -l $p/fd 2>/dev/null | grep -qE "/dev/nvidia$MIN\$" && echo -n "$(basename $p):$(cat $p/comm) "; done; }
  for i in $(seq 1 30); do h=$(pgh); [ -z "$h" ] && break; sleep 2; done
  if [ -n "$h" ]; then smi -i $PG -pm 1 >> "$L" 2>&1; systemctl start v100-fan; fail holders "/dev/nvidia$MIN still open after 60 s: $h (PG500 persistence on again)"; fi
  log "PG500 (minor $MIN) no holder"
  r0=$(rminit)
  timeout 90 sh -c "echo $PG > /sys/bus/pci/drivers/nvidia/unbind"; rc=$?
  [ "$rc" = 0 ] || fail unbind "rc=$rc REBOOT_NEEDED (driver $(basename "$(readlink /sys/bus/pci/devices/$PG/driver 2>/dev/null)"))"
  { printf 'vbios='; cat "$H/vbios/$N"; } > /proc/driver/nvidia/registry || fail key "PG500 key write rc=$? (PG500 unbound: REBOOT_NEEDED)"
  log "PG500 unbound, key written $N"
  timeout 90 sh -c "echo $PG > /sys/bus/pci/drivers/nvidia/bind"; rc=$?
  [ "$(basename "$(readlink /sys/bus/pci/devices/$PG/driver 2>/dev/null)")" = nvidia ] || fail bind "rc=$rc PG500 not bound REBOOT_NEEDED"
  smi -i $PG -pm 1 >> "$L" 2>&1; rc=$?
  # the key back to the V100's own image whatever happened to the PG500
  { printf 'vbios='; cat "$H/vbios/$VN"; } > /proc/driver/nvidia/registry || fail key "V100 key write-back rc=$? (the global key is the PG500's: do not re-init the V100; REBOOT_NEEDED)"
  log "key written back $VN"
  [ "$rc" = 0 ] || fail pm1 "PG500 -pm 1 rc=$rc, RmInitAdapter failures +$(( $(rminit) - r0 )) REBOOT_NEEDED"
  q=$(smi -i $PG --query-gpu=vbios_version,ecc.mode.current,clocks.max.sm,clocks.max.mem,persistence_mode --format=csv,noheader 2>&1)
  vq=$(smi -i $V --query-gpu=vbios_version,clocks.max.sm,persistence_mode --format=csv,noheader 2>&1)
  log "PG500 back: $q | V100: $vq rminit+$(( $(rminit) - r0 ))"
  systemctl start v100-fan
  echo "$q" | grep -q "^$VB_PG, $ECCW" || fail pg500 "$q"
  [ "$vq" = "$VB_V, 1590 MHz, Enabled" ] || fail v100-after "$vq"
  log "VBO_DONE pgswap $N max=$(echo "$q" | cut -d, -f3) fan=$(systemctl is-active v100-fan) xid=$(xid $PG)/$(xid $V)"
  echo "VBO_DONE pgswap $N $q xid=$(xid $PG)/$(xid $V)" ;;
pghbm)
  P2=$2; [[ "$P2" =~ ^[1-9][0-9]{0,2}$ ]] || fail args "passes $P2"
  systemctl stop llama-server-pg llama-server-fn llama-server-tp 2>/dev/null; sleep 2
  m=$(timeout 60 $U status --card $PG 2>&1 | tail -n 1 | sed 's/.*metered/metered/')
  O=$H/vbo-pghbm-$(date +%H%M%S).txt
  timeout 1200 $H/hbmcheck-diag $PG "$P2" > "$O" 2>&1; rc=$?
  r=$(grep -h "^RESULT" "$O" | tail -n 1); bw=$(grep -h "copy bandwidth after" "$O" | sed 's/.*: //')
  log "VBO_DONE pghbm $P2 $m rc=$rc $r bw=$bw out=$O xid=$(xid $PG)"; echo "VBO_DONE pghbm $P2 $m rc=$rc $r bw=$bw xid=$(xid $PG)" ;;
pgllm)
  PL=$2; T=$3; RT=${4:-}
  [[ "$PL" =~ ^[0-9]+$ ]] && [ "$PL" -ge 100 ] && [ "$PL" -le 250 ] || fail args "pl $PL"
  [[ "$T" =~ ^[a-z0-9-]+$ ]] || fail args "tag $T"
  systemctl stop llama-server-fn llama-server-tp llm-ctx-rescue 2>/dev/null
  smi -i $PG -pl $PL > /dev/null 2>&1; pl=$(smi -i $PG --query-gpu=power.limit --format=csv,noheader)
  m=$(timeout 60 $U status --card $PG 2>&1 | tail -n 1 | sed 's/.*metered/metered/')
  systemctl start llama-server-pg
  for i in $(seq 1 60); do [ "$(curl -s -o /dev/null -w %{http_code} http://127.0.0.1:18086/health)" = 200 ] && break; sleep 2; done
  (while sleep 1; do smi -i $PG --query-gpu=clocks.sm,power.draw,utilization.gpu,temperature.gpu,clocks_throttle_reasons.active --format=csv,noheader,nounits; done) > $H/vbo-$T-smi.txt & W=$!
  sudo -u gpuoc bash -c "cd $H && timeout 1500 python3 -I -B sr/llmcheck.py --model pg-96k --port 18086 --tag llm-vbo-$T --rounds 2 > /dev/null 2> llm-vbo-$T.err"; rc=$?
  kill $W
  curl -s -m 60 -X POST http://127.0.0.1:18086/models/unload -H "Content-Type: application/json" -d '{"model":"pg-96k"}' > /dev/null
  REF=$H/llm-vbo-$T.jsonl; [ -n "$RT" ] && REF=$H/llm-vbo-$RT.jsonl
  s=$(python3 -I -B - "$H/llm-vbo-$T.jsonl" "$REF" "$H/vbo-$T-smi.txt" <<'PY'
import json, sys, collections, statistics as st
rs = [json.loads(l) for l in open(sys.argv[1]) if l.startswith("{") and '"sha"' in l]
refs = collections.defaultdict(set)
for l in open(sys.argv[2]):
    if l.startswith("{") and '"sha"' in l:
        r = json.loads(l); refs[r["q"]].add(r["sha"])
tp = collections.defaultdict(list)
for r in rs: tp[r["q"]].append(r["tps"])
rows = []
for l in open(sys.argv[3]):
    p = [x.strip() for x in l.split(",")]
    try: rows.append((float(p[0]), float(p[1]), float(p[2]), float(p[3]), p[4]))
    except (ValueError, IndexError): pass
b = [r for r in rows if r[2] >= 90]
c = collections.Counter(r[4] for r in b).most_common(2)
kinds = {q: len(s) for q, s in refs.items()}
print("answers=%d same=%d/%d refkinds=%s tps=%s busy=%d sm_med=%s sm_max=%s pw_med=%s temp_max=%s thr=%s" % (len(rs), sum(r["sha"] in refs.get(r["q"], ()) for r in rs), len(rs),
      sorted(kinds.values()), [round(sum(v)/len(v), 2) for q, v in sorted(tp.items())], len(b), b and st.median(r[0] for r in b), b and max(r[0] for r in b),
      b and round(st.median(r[1] for r in b), 1), rows and max(r[3] for r in rows), c))
PY
)
  log "VBO_DONE pgllm $T pl=$pl $m rc=$rc $s xid=$(xid $PG)"; echo "VBO_DONE pgllm $T pl=$pl $m rc=$rc $s xid=$(xid $PG)" ;;
end)
  systemctl stop llama-server; smi -i $V -pl 170 > /dev/null 2>&1; systemctl start llm-ctx-rescue
  log "VBO_DONE end pl=$(smi -i $V --query-gpu=power.limit --format=csv,noheader) xid=$(xid $V)"; echo "VBO_DONE end xid=$(xid $V)" ;;
*) fail args "usage" ;;
esac
