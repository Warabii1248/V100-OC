# v100-pg500-oc

Overclocking tools for the NVIDIA Tesla V100 PCIe 32GB and the Tesla PG500-216 (both GV100) on Linux:
a VBIOS override held in RAM (VF curve offset and raised XBAR/SYS clock caps), a live HBM2 memory clock change,
HBM2 timing changes, and a temperature / Xid / ECC guard that falls back to stock clocks.

> [!WARNING]
> These tools write GPU registers directly and load a modified VBIOS into the driver. They can hang the GPU,
> corrupt data in VRAM, and cause double-bit ECC errors. A double-bit error makes the card retire the VRAM page
> **permanently** in its InfoROM. Use them only on hardware you are prepared to damage. There is no warranty
> (see [LICENSE](LICENSE)).

## Status: a reference implementation, not a package

This is the exact tool set that runs one machine. It was tested only there, and it will not run elsewhere without
editing (see [What to change for your machine](#what-to-change-for-your-machine)). Read it as a worked example.

| | Tested with |
|---|---|
| Cards | Tesla V100-PCIE-32GB (VBIOS 88.00.7E.00.03), Tesla PG500-216 (VBIOS 88.00.9C.00.01) |
| OS | Ubuntu 26.04.1 LTS, kernel 7.0.0-44-generic |
| Driver | NVIDIA 580.196.07 (proprietary kernel module; the RM `vbios` registry override is used) |
| Toolchain | CUDA 12.4 (nvcc 12.4.131), Python 3.14, Rust 1.100 |

The form it applies on every boot (called **o150**):

| | Stock | o150 |
|---|---|---|
| VBIOS | as flashed | override in RAM: VF curve +150 MHz, XBAR/SYS/NVD caps raised (`*_o150_sec.bin`) |
| Max SM clock | 1380 MHz | 1590 MHz |
| HBM2 clock | 877.5 MHz (V100) / 1107 MHz (PG500) | NDIV 97 = 1309.5 MHz on both cards |
| HBM2 timings (V100) | VBIOS | the "k6" state: 13 timing registers (FBPA CONFIG rows and mode registers) written in steps k4 → k5 → k6 |
| ECC | on | on |

Nothing is written to the card's flash. The VBIOS override and the HBM settings live in RAM, so a reboot gives
stock clocks unless the boot chain applies them again.

## How it works

`gpuoc-boot.service` runs [gpuoc/sr/gpuocboot.sh](gpuoc/sr/gpuocboot.sh) on every boot while `/etc/gpuoc/always` exists:

1. [vbo.sh](gpuoc/sr/vbo.sh) `swap`: writes the V100 image to the driver's `vbios` registry key
   (`/proc/driver/nvidia/registry`) and re-initialises the card with it.
2. [fastboot.sh](gpuoc/sr/fastboot.sh):
   - "S-R" ([sr.sh](gpuoc/sr/sr.sh), [srbar.py](gpuoc/sr/srbar.py)): unbind the V100 from nvidia, secondary bus reset, write one
     scratch register (`0x0015B4`) over BAR0 so that the VBIOS devinit sets a higher HBM PLL coefficient, then bind again
     (the driver's first open runs the POST);
   - the k6 HBM timings ([k6pb/m5a.sh](gpuoc/k6pb/m5a.sh)) and V100 HBM NDIV 97 (`v100-unlock`);
   - [stage3.py](gpuoc/stage3.py) `verify-at sd 97` reads the timing registers and the HBM clock back and compares them with the expected state.
3. [vbo.sh](gpuoc/sr/vbo.sh) `pgswap`: the same override for the PG500.
4. PG500 HBM NDIV 97.
5. [hbmcheck](gpuoc/hbmcheck.cu) of both cards (3 whole-card pattern passes, in parallel; stopped on heat).
6. Serving: the LLM server units are started and `gpuoc-guard.service` ([tempguard.py](gpuoc/sr/tempguard.py)) watches
   temperatures, Xid lines and ECC counters. A trip throttles or stops the cards and writes `/var/lib/gpuoc/hold`.

Failure handling: each attempt is recorded under `/var/lib/gpuoc`. A failed or interrupted attempt makes the next boot
serve at stock clocks; two failures in a row, a pattern error or a guard trip write `hold`, and every boot then stays
at stock clocks until `hold` is moved away. `gpuoc-check.timer` runs [gpuoccheck.sh](gpuoc/sr/gpuoccheck.sh) once a day
while the servers are idle to repeat the pattern test.

[hbm-oc/](hbm-oc/hbm-oc) is an older, standalone service: it only raises the HBM clock with `v100-unlock` and puts a
card back to its boot clock on the first increase of its ECC counters.

## Layout

| Path | Installed as | What |
|---|---|---|
| [v100-unlock/](v100-unlock/Cargo.toml) | `/usr/local/sbin/v100-unlock` | HBM2 PLL (NDIV) change over BAR0, with read-back. MIT, from FBR RAM Downloader, with local changes |
| [gpuoc/](gpuoc/sr/gpuocboot.sh) | `/opt/gpuoc` (`$H` in the scripts) | the boot chain, the guard, the pattern tests |
| [gpuoc/vbios/build_xbar_payload.py](gpuoc/vbios/build_xbar_payload.py) | run offline | builds the override images from **your own** VBIOS dump (comments in Japanese) |
| [systemd/](systemd/gpuoc-boot.service) | `/etc/systemd/system/` | `gpuoc-boot`, `gpuoc-guard`, `gpuoc-check` units and drop-ins |
| [hbm-oc/](hbm-oc/hbm-oc) | `/usr/local/sbin/hbm-oc`, `/etc/hbm-oc.conf`, `/etc/hbm-known-fail.conf` | standalone HBM overclock with an ECC guard |
| [examples/etc/gpuoc/](examples/etc/gpuoc/images) | `/etc/gpuoc/` | which images to load, and the expected ECC mode |

Build:

```sh
(cd v100-unlock && cargo build --release)          # -> target/release/v100-unlock
nvcc -O2 -o gpuoc/hbmcheck gpuoc/hbmcheck.cu
nvcc -O2 -o gpuoc/cuprobe gpuoc/cuprobe.c -lcuda
```

## Not included

- **VBIOS images and dumps.** They are NVIDIA's copyrighted firmware. Dump your own card (`prom-<bus>.bin`, 1 MiB),
  build the images with `build_xbar_payload.py <dump> <out> 1597 <VF offset MHz> sec`, put them in `$H/vbios/`, and replace
  the sha256 list at the top of `vbo.sh` with your own; `vbo.sh` refuses any image not in that list.
- `hbmcheck-diag` and the LLM reference answers (`llm-n82a.jsonl`) used only by the test subcommands `vbo.sh pghbm` and
  `vbo.sh llm` / `pgllm`.
- The power and fan manager the chain calls (`v100-ctl`, `v100-phase`, `v100-tune`), its HBM "park" pieces
  (`hbm-raise`, called by the guard on a trip, and `/run/v100-park.hold`), and the LLM servers themselves.

## What to change for your machine

| What | Where | Value here |
|---|---|---|
| PCI addresses | `gpuocboot.sh`, `gpuoccheck.sh`, `vbo.sh`, `fastboot.sh`, `stage2*.py/sh`, `hbm-oc.conf` | V100 `0000:23:00.0`, PG500 `0000:2d:00.0`, display GPU `0000:25:00.0` |
| GPU UUIDs | `v100-postboot.sh` | placeholders (`nvidia-smi -L`) |
| Install dir and user | all scripts and units | `/opt/gpuoc`, user `gpuoc` (runs the CUDA tests unprivileged) |
| LLM server units started after the chain | `gpuocboot.sh` (`U4`), `tempguard*`, `stage2-ecc.sh` | `llama-server`, `llama-server-fn`, `llama-server-tp`, `llama-server-pg` |
| Maintenance flag read by the request router | `gpuocboot.sh`, `gpuoccheck.sh`, `stage2-ecc.sh` | `/var/lib/gpu-maint` |
| Other programs the chain stops or checks for | `fastboot.sh`, `vbo.sh`, `sr.sh` | `hostdeck-agent`, Sunshine, `v100-tune-queue` |
| Image names and their sha256 | `/etc/gpuoc/images`, `vbo.sh` | `*_x1597_o150_sec.bin` |
| Temperature limits | `gpuoc-guard.service`, `tempguard.py` (`TG_*`) | trip at 83 C; throttle (SM 900 MHz) at 80 C; trip after an hour at >= 75 C |
| Room temperature reference | `tempguard.py` | the idle display GPU (GTX 750 Ti at `0000:25:00.0`), else the board's SYSTIN sensor |
| Known-bad HBM clocks | `/etc/hbm-known-fail.conf` | per card, from your own tests |

The VBIOS offsets in `build_xbar_payload.py` and the register values in `k6pb/` and `stage2.py` were read from these two
VBIOS versions. The script asserts the original values and stops if your image differs; do the same for any value you reuse.

## License

MIT for this repository's own code ([LICENSE](LICENSE)). `v100-unlock/` keeps its own MIT license and notice.
Third-party work and references are listed in [NOTICE](NOTICE).
