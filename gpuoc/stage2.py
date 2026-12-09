#!/usr/bin/env python3
"""stage2.py (2026-11-28, draft 2): stage 2 of the V100 HBM2 timing experiment - raise CL/WL/WR (controller CONFIG + DRAM mode
registers MR1/MR2/MR3) on the live Tesla V100 (0000:23:00.0) over BAR0.  Root, on the sub PC, next to hbmtiming.py
(Bar0 / unicast / write_checked / agree / field / put are imported from it).  Plan: stage2-plan.md (draft 2) section 4.

  stage2.py snapshot <out.json>        read the S0 registers and check the expected values (ECC-off boot state)
  stage2.py s1                         stage-1 command timings (CONFIG0/1/3/4)
  stage2.py s2 [--repeat N]            same-value rewrite MR3, MR1, MR2 (N rounds, N <= 100; --interval-ms between rounds)
  stage2.py s3                         CONFIG2 0x85120a11 (tW2P must read 26) -> MR1 0x92 -> MR3 0xe7
  stage2.py s4                         CONFIG1 0x30c44419, GEN re-read (at most 5 reads in all, no pause; tR2W must change), MR2 0xbf
                                       (dedicated path; SCHED_FIFO 50 only around these two writes, none -> nothing written)
  stage2.py s5b | s5b-back             CONFIG1 CL 25 -> 21 (0x30c44415) / back to 0x30c44419  (MRS-arrival check)
  stage2.py verify <s0|s1|s2|s3|s4|s5b>  read back everything (broadcast + 16 unicast) and compare with the stage's state (s0 = snapshot)
  stage2.py verify-boot                read only (V100, no ECC / unit / flag precondition): CONFIG0..4, MR1..3 (broadcast + 16 unicast)
                                       and TIMING1_GEN at their boot values?  exit 0 equal, 1 differences (address, expected, actual), 2 unreadable
  stage2.py phyread [--bdf B] <out.json>   read-only PHY/DDLL words of a V100 or PG500 (no other precondition)
  stage2.py phydiff <a.json> <b.json>      compare two phyread files
  stage2.py pgcheck                    read only: the 13 `sd` registers of the PG500-216 (0000:2d:00.0, broadcast + 16 unicast) must be its column 8
  stage2.py fbparead [--bdf B] <out.json>   read only: the 13 sd registers + 0x9a0590, 0x9a031c, 0x9a0210 (broadcast + 16 unicast) and the 16 PLL
                                       CFG / COEFF words of a V100 or PG500 (no other precondition; unreadable words are listed in "errs" and fail the command)
  stage2.py auditread [--bdf B] <out.json>  read only (SCRIPT-SPEC-AR.md): the words the PG500 / V100 audit can take by reading alone - 56 FBPA words and the 71 PHY_1000 words (broadcast + 16
                                       unicast each), 19 single words + the 16 PLL CFG / COEFF words, then 0x9a0210 (broadcast + 16 unicast) 10 times 3 s apart ("series"), of a V100 or PG500
                                       (no other precondition, production may run; unreadable words are listed in "errs" and fail the command, the file is written anyway)
  stage2.py ddllread [--bdf B] <out.json>  read only (SCRIPT-SPEC-DC.md 1.1): the DDLL words of a V100 (0000:23:00.0, default) or PG500 (0000:2d:00.0) - 0x9a11dc
                                       (broadcast + 16 unicast), 0x9a1010, 0x90bc10 / 0x91bc10 / 0x92bc10 / 0x93bc10, 0x9a0674 / 0x9a0678 (broadcast + 16 unicast each),
                                       PMC_BOOT_0 (no other precondition; unreadable words are listed in "errs" and fail the command; any other BDF = usage, exit 2)
  stage2.py ddllcal --ndiv N --progress <file> --out <json> [--dry-run]   (SCRIPT-SPEC-DC.md 1.2, DDLL-T) re-calibrate the DDLL of the V100 at the clock it runs at
                                       (N = 65 or 82..97, metered N x 13.5 MHz): preconditions (environment, the 13 registers = `verify k6`, 0x9a11dc = 0x88 on the
                                       broadcast and all 16 unicast, 0x9a1010 = 0x7ffff, bit 31 of the four 0x9xbc10 set (their low 24 bits are only recorded), PMC_BOOT_0 = GV100; any difference = `STAGE2_STEP
                                       ddllcal N REFUSED <why>`, exit 13, nothing written) -> T1 0x9a11dc <- 0xc8 -> T2 read at once -> T3 poll every 100 us for 10..100 ms
                                       (bit31 of the four 0x9xbc10, 0x9a0674 / 0x9a0678, PMC_BOOT_0) -> T4 after 3 us read bit 6 -> T5 0x9a11dc <- 0x88 -> T6 after 2 ms read
                                       everything and check.  The only two writes are those two values of 0x9a11dc, accepted by the guard only inside dc_window().  Any stop
                                       after T1: 0x88 is written again, 2 ms later everything is read (REBOOT_NOT_NEEDED only when 0x9a11dc is 0x88 on all 17, PMC_BOOT_0 is the GV100's, bit 31 of the
                                       four 0x9xbc10 is set and 0x9a1010 is 0x7ffff; else REBOOT_NEEDED, also when T6 finds the 13 registers changed).  SIGTERM / SIGINT / SIGHUP
                                       stay blocked from before T1 until the last line is printed.  A mark (a 0 in bit 31) at T2 or in a T3 read before 10 ms from T1 makes T3 wait up
                                       to 100 ms for all four to be 1 again; no mark = T3 ends at 10 ms.  The progress file
                                       gets one fsynced line before T1 and the rest after T6; `DC summary ...`, `STEP_FAIL ddllcal N <stage>: ... REBOOT_...` and the last line
                                       `STAGE2_STEP ddllcal N OK|FAIL ...` on stdout; --out = JSON (before, after, poll).  --dry-run: preconditions and the reads only (DRYRUN).
  stage2.py phywbase <out.json>        read only (SCRIPT-SPEC-PW.md 1.2): the 9 PHY words that show per partition only (0x9a1144 / 48 / 4c / 50 / 54, 0x9a12c4 / c8 / cc / d0) at the boot clock:
                                       72 words of the even partitions (each 0x80..0x1ff), the 9 broadcast words and the 72 words of the odd partitions (all 0), PMC_BOOT_0; the environment
                                       of ndiv 65 (a difference = exit 12, no file); any other difference = `STAGE2_STEP phywbase FAIL <why>` (exit 1, the file is written, "ok": false)
  stage2.py phyw --ndiv N --base <base.json> --progress <file> --out <json> [--back] [--dry-run]   (SCRIPT-SPEC-PW.md 1.3) write the 72 words of the even partitions to
                                       round(base x 65 / N) (N = 82..97; --back: to base itself), `base` = the phywbase file of this boot.  Preconditions (environment of N, the base file, the 13 registers
                                       = one of boot k6 kvc kuc kd5, the 72 words all at ONE level - base or round(base x 65 / M), the 81 check words 0, PMC_BOOT_0, the targets 0x40..0x1ff; any difference =
                                       `STAGE2_STEP phyw N REFUSED <why>`, exit 13, nothing written; all 72 already at the target = `OK nothing-to-write`) -> W0 one fsynced progress line -> W1 72 posted writes
                                       in table order -> W2 after 1 ms read everything: all 72 at the target = OK, all 72 unchanged = NOTWRITABLE (exit 15), anything else (also an exception, an unreadable
                                       word, a changed check word, PMC_BOOT_0 or one of the 13 registers) = the way out: the 72 words are written back to their old values, 1 ms, read: REBOOT_NOT_NEEDED only when
                                       the 72 are back, the 81 are 0, PMC_BOOT_0 is the GV100's and the 13 registers are as before.  The only writes are the 72 (word, target) pairs and the 72 (word, old) pairs,
                                       accepted by the guard only inside pw_window().  `--back` names its last line `STAGE2_STEP phyw-back N ...`.  --dry-run: preconditions and the 72 rows (DRYRUN).
  stage2.py apply sd --ndiv 82 --progress <file>   (oneshot-1309-plan.md 5.1 and oneshot-review-d1.md) the window: a. preconditions (environment, snapshot =
                                       card, SELF_REF 0, ALERT idle, PG500 column, PIDS report empty, nobody with /dev/nvidia-uvm open, sync) -> SCHED_FIFO,
                                       SIGTERM / SIGINT / SIGHUP blocked -> b. ALERT on -> c. self-refresh -> d. the 10 controller rows (PG500 column 8)
                                       -> e. GEN check -> f. self-refresh exit, 20 us busy wait -> g. MR2, MR1, MR3 posted back to back, read back after
                                       the last -> h. ALERT off.  Root, V100 idle at the held clock 1107 MHz (metered 1107.0).  Lines `SD <letter> <what>`
                                       are appended to the progress file: a..e each with an fsync right before the step; f, g, h, `SD pll-cfg` (the 16
                                       PLL CFG words compared with step a: any change = STEP_FAIL sd pll-cfg, REBOOT_NEEDED) and `SD result <OK | REFUSED
                                       <why> <flag> | FAIL <letter> <flag>>` after h (or after the way out), each with [+N us], in one fsync (none between f
                                       and h).  A failure in c, d or e (GEN not following the CONFIG writes, canary, readback, unicast disagreement, guard,
                                       other error): the 10 rows go back to the V100 values (reverse order), SELF_REF 0 (one retry on bit 0), ALERT idle,
                                       GEN and SELF_REF / ALERT read once more (record), no MR; the lines `SD_REFUSED <why> <letter>: <detail> REBOOT_NEEDED|
                                       REBOOT_NOT_NEEDED` and `STAGE2_STEP sd REFUSED <why>`, exit 13.  A failure after f began (rows_back no longer applies):
                                       only SELF_REF 0 and ALERT idle - raw posted writes, none depends on a read, each tried even when one raised - then
                                       `STEP_FAIL sd <letter>: ... REBOOT_NEEDED|REBOOT_NOT_NEEDED` and `STAGE2_STEP sd FAIL ...`, exit 1.
  stage2.py kstep <hand> --ndiv <65|82> --progress <file> --envcheck <file>   (SCRIPT-SPEC-K.md draft 2; hands k1 k2 k2n k3 k4 k4r k4m k5 k5a k5x k6, or
                                       krw:<hand>,<hand>,... = a rewrite window; SCRIPT-SPEC-Q.md draft 2: the enclosure hands k2q k2qr k3q k3q2 k4q k5q, NDIV 82 only, never inside krw:;
                                       the pb hand k6all: from the boot state only, one enclosure window (PRECH / REFRESH by hand) writes the 10 CONFIG rows of the sd table (K6ALL_ROWS, each register once) and then the MR group MR2 MR1 MR3 MR0 (K6ALL_POST), leaves the k6 state, verify k6)
                                       one ALERT / self-refresh window built from the fixed tables (k_plan, K_DEF, K_QPOST).  No nvidia-smi:
                                       the NVML checks are the `envcheck` file (same boot_id, at most 300 s old, OK).  The card's 13 registers + MR1..3 (broadcast + 16
                                       unicast) must be exactly one known state (boot k4r k4 k5 k5x k6 k6x kx kya kyb kza kzb kzc kzd kze kwa kwb kwc kva kvb kvc kvd kve kvf kuc kd5 kd3 kd6 kd7) and one the hand accepts before (K_BEFORE; NDIV 65: k1 k2 k2n at boot).
                                       Times inside the window are kept in memory and written after it (no fsync inside); the guard (K_ACTIVE) takes only the window's own
                                       pairs.  A failure before the exit -> rows back, SELF_REF 0, ALERT idle, `SD_REFUSED ...` + `STAGE2_STEP kstep-<hand> REFUSED <why>` (rc 13);
                                       later, before any MR: rows back as well (STEP_FAIL, rc 1); after an MR: no write back, but after MR2 the controller rows still to come are
                                       written out once each, then ALERT idle, REBOOT_NEEDED.  `STEP_FAIL kstep-<hand> ... REBOOT_NEEDED|REBOOT_NOT_NEEDED`.
                                       The q hands (k2q k2qr k3q k3q2 k4q k5q) put the window (and, for k2qr k3q k3q2 k4q k5q, the auto refresh REFR 0x9a0210 bit 31 off, with the MR group of k3q
                                       k3q2 k4q k5q posted inside it and the only reads REFR once and PMC_BOOT_0 once) inside the VBIOS enclosure: ENCL 0x9a0280 <- 0xffffffff (read with rd_any),
                                       FBCTL 0x9a0200 <- 0x07901000 ... ENCL <- 0, FBCTL <- 0x07901800, REFR <- v, posted one after the other (k_plan_q).  Before a q hand (broadcast and 16 unicast):
                                       ENCL 0, 0x9a0284 0, FBCTL 0x07901800, REFR high 16 bits 0x8000 (v is read once), 0x9a0218 0xc0000001; 0x9a0218 / 0x9a0310 / 0x9a0314 are never written (the guard
                                       refuses them first).  The way out undoes the nesting backwards: REFR <- v, rows back, SELF_REF 0, ENCL <- 0, FBCTL <- 0x07901800, ALERT idle (after an MR:
                                       the rest of the group, REFR, ENCL / FBCTL, ALERT, then REFR / ENCL / FBCTL are read and recorded).
                                       `KSTEP <hand> refresh-off <N> us, reads <R>` (` over 31 us`, or `refresh-off not restored`) is written after the window.  gc is off for the window.
  stage2.py envcheck <out.json>        the nvidia-smi checks (ECC Disabled, no compute app, `-q -d PIDS`; each with a 60 s limit) before a window; writes ok / boot_id / time;
                                       `ENVCHECK RM_HUNG` rc 23 when nvidia-smi does not return
  stage2.py verify <k4|k4r|k5|k5x|k6|k6x|kx|kya|kyb|kza|kzb|kzc|kzd|kze|kwa|kwb|kwc|kva|kvb|kvc|kvd|kve|kvf|kuc|kd5|kd3|kd6|kd7>  the 13 registers after that state (read only; k6 = sd)
  stage2.py kread <out.json>           read only: the fixed table of kread (13 registers + GEN broadcast + 16 unicast, DDLL / refresh / enclosure words, 16 PLL CFG / COEFF,
                                       PMU CPUCTL / EXCI / MAILBOX0 / MAILBOX1; unreadable words in "errs", the file is written, then the command fails)
  stage2.py kwatch --seconds N --out <file> [--baseline]   read only: CPUCTL once a second; HALTED (bit 4 only; bit 5 is recorded) -> EXCI / MAILBOX0/1 / CPUCTL, `KWATCH HALTED ...`,
                                       rc 20; unreadable CPUCTL rc 21; else `KWATCH OK`.  --baseline: 45 reads, HALTED or unreadable once -> rc 22.  Every line fsynced.
  options: --dry-run  --back  --base <phywbase.json>  --fake <state.json> (fake BAR0, created if missing)  --snap <file>  --allow-pid N (the resident
           hbmres process, may be repeated)  --repeat N  --interval-ms MS  --selftest
           --ndiv N (65 or 82, default 65; snapshot / verify / apply sd): the environment check expects the HBM clock metered N x 13.5 MHz;
           at 82 the snapshot compares the 16 unicast PLL COEFF NDIV fields (= 82) and PLL_LOCK instead of the boot COEFF
           --progress <file> (apply sd)

Hard rules, enforced in code:
  * every write is a row of the fixed table ROWS (register, 32-bit value before, 32-bit value written); nothing is derived
    from a read; if the current value is not the row's "before" nothing is written;
  * a stage starts only from the state the previous stage left (CONFIG0..4, MR1..3, TIMING*_GEN), checked before any write;
  * the only accepted (register, value) pairs are the 13 pairs of the table (Guarded.wr / Guarded.raw_wr, on entry): CONFIG0..4
    and MR1 0x9a0330 / MR2 0x9a0334 / MR3 0x9a0338 only; an MR value is 0x00N000VV with N = its own number;
  * 0x988000..0x98bfff is never read (hbmtiming.NO_READ); phyread reads only the addresses of PHY_READ;
  * each run re-checks: the card is 0000:23:00.0 = 10de:1db6, no compute or graphics process on it (except --allow-pid), HBM at
    the boot clock (v100-unlock status: metered 877.5; metered N x 13.5 with --ndiv N), ECC mode current Disabled, the V100 units inactive,
    /var/lib/gpu-maint present.
  * the `sd` writes (ROWS_SD, 0x9a031c in {1, 0}, 0x9a0590 in {0x80000d07, 0x00000d07}, the V100 values of the 10 controller rows for the abort
    path) are accepted by the guard only inside `apply sd` (sd_window); outside it exactly the 13 pairs above stay writable.
  * (0x9a11dc, 0xc8) and (0x9a11dc, 0x88) are accepted by the guard only inside `ddllcal` (dc_window), and nothing else is accepted inside it; outside it
    exactly the 13 pairs above stay writable.
  * the 72 (word, target) pairs and the 72 (word, old value) pairs of `phyw` (the 9 PHY words of the 8 even partitions) are accepted by the guard only inside `phyw` (pw_window), and
    nothing else is accepted inside it (not another value of those words, not the broadcast words, not an odd partition, not 0x9a11dc); outside it exactly the 13 pairs above stay writable.
Nothing is ever written back by this tool except the s5b-back row, the sd abort path, the 0x88 write that ends ddllcal and, inside pw_window(), the 72 old values of the `phyw` way out and of `phyw --back`: otherwise the way back is a reboot.  The last output line is
`STAGE2_STEP <name> OK` or `STAGE2_STEP <name> FAIL <reason>`.
exit status: 0 ok, 1 failed, 2 usage, 12 a precondition did not hold (nothing was written), 13 `apply sd` refused in step c, d or e (the rows
are back at the V100 values, no MR was written; the last line says why), or `ddllcal` / `phyw` refused (nothing was written), 15 `phyw` wrote and the 72 words did not change (NOTWRITABLE).
"""
import argparse
import contextlib
import gc
import io
import json
import os
import re
import signal
import struct
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
for _d in (os.environ.get("HBMTIMING_DIR"), HERE):          # python -I does not put the script directory on sys.path
    if _d and _d not in sys.path:
        sys.path.insert(0, _d)
import hbmtiming as HT                                       # noqa: E402
from hbmtiming import (BCAST, C0, C1, C2, C3, C4, GEN, NFBPA, NO_READ, UNI_STRIDE,   # noqa: E402
                       WRITABLE, agree, field, put, unicast, write_checked)

BDF = "0000:23:00.0"
PG_BDF = "0000:2d:00.0"
PCI_ID = "10de:1db6"                 # V100-PCIE-32GB
PCI_IDS_PHY = {"10de:1db6", "10de:1df0"}   # V100 and PG500 (phyread)
BOOT0 = 0x140000A1
MR0, MR1, MR2, MR3, MR4, MR15 = 0x9A0300, 0x9A0330, 0x9A0334, 0x9A0338, 0x9A033C, 0x9A034C
ECC_REG1, ECC_REG2 = 0x9A0470, 0x9A1004
# 2026-12-04: the ECC mode the chain expects is declared in
# ECC_EXPECT_PATH ("Enabled" or "Disabled"; a missing file = Disabled, the ECC-off series as before).  With Enabled the checks want the ECC-on
# values the VBIOS writes (MR4 0x00400003, 0x9a0470 0x41; results/ar2-20261201.md U9).  Nothing here writes MR4 or an ECC word.
ECC_EXPECT_PATH = "/etc/gpuoc/ecc"
ECC_ON_MR4, ECC_ON_REG1 = 0x00400003, 0x41


def ecc_expect() -> str:
    try:
        with open(ECC_EXPECT_PATH, encoding="ascii") as f:
            return "Enabled" if f.read().strip() == "Enabled" else "Disabled"
    except OSError:
        return "Disabled"
MR_NUM = {MR1: 1, MR2: 2, MR3: 3}
MR_ALLOWED = {MR1: {0x8F, 0x92}, MR2: {0x9E, 0xBF}, MR3: {0xE0, 0xE7}}
MR_ALLOWED_PB = {MR1: {0xB2, 0x72, 0xD2, 0xF2}}   # MR1 OP7:5 = 5 / 3 / 6 / 7 (kd5pb / kd3pb, SCRIPT-SPEC-KD2.md 2; kd6pb / kd7pb, SCRIPT-SPEC-KD3.md 2): taken by the form layer only inside a pb window (check_k_write) and only as a pair of that window's own table; MR_ALLOWED stays as it was
WRITE_OK = frozenset(WRITABLE) | frozenset(MR_NUM)
STATE_REGS = WRITABLE + (MR1, MR2, MR3)
MODEL_REGS = STATE_REGS + GEN
G0, G1, G2 = GEN
EXIT_PRECONDITION = 12
MAX_REPEAT = 100
RT_PRIO = 50                          # SCHED_FIFO priority around the two S4 writes only (spec 3, minor-9)
S4_GEN_READS = 5                      # TIMING1_GEN reads after the CONFIG1 write of S4, the first one included, no pause in between
# v100-tune is a transient unit (systemd-run): only "not active" is checked for it, never "disabled".  night-tune.timer is not on the
# sub PC (final review, important-1); the tune queue is closed by the guard line in /usr/local/sbin/v100-tune (stage2-tune-guard.sh).
UNITS = ("llama-server", "llama-server-fn", "llama-server-tp", "llama-server-pg", "hbm-oc", "v100-phase", "v100-tune")
FLAG = "/var/lib/gpu-maint"
PLL_COEFF_BOOT = 0x00014102
PLL_LOCK = 0x20
BOOT_NDIV = 65
MHZ_PER_NDIV = 13.5
NDIV_CHOICES = (65, 82)
PG_PCI_ID = "10de:1df0"              # V100-PG500-216 (the reference card of the sd stage)
SELF_REF, ALERT = 0x9A031C, 0x9A0590  # SELF_REF (1 = self-refresh), MEMCLK_CHANGE_ALERT (bit 31)
ALERT_IDLE, ALERT_SET = 0x00000D07, 0x80000D07
EXIT_REFUSED_GEN = 13
SD_GEN_READS = 5                      # TIMING0..2_GEN read rounds in step e of apply sd (back to back, no pause)
SD_SR_SLEEP = 0.005                   # step c: after the self-refresh entry
SD_TXS_WAIT = 20e-6                   # step f: busy wait after the self-refresh exit, before the first MRS (tXS is ~0.37 us at 1107 MHz / RFC 405; the refreshes right after the exit take a few us more)
SD_MR_ORDER = (0x9A0334, 0x9A0330, 0x9A0338)   # MR2, MR1, MR3: the write order of step g (MR2 first: it ends the RL/WL mismatch between controller and DRAM)
GEN_SD = (0x28195038, 0x1B05131B)     # TIMING0_GEN, TIMING1_GEN expected after the sd rows (PG500 live values)
GEN2_SD = (0x07060D12, 0x06060D12)    # TIMING2_GEN: top byte 0x07 (PG500) or 0x06 (GEN_FLEX idea)

# ---------------------------------------------------------------------------------------------- kstep (SCRIPT-SPEC-K.md draft 2): the hands K1..K6 and krw:
K_NDIV_CHOICES = (65, 82)            # kstep runs at 877.5 (boot clock; k1 k2 k2n at boot only) or 1107.0 MHz (the held production clock)
K_SR_SLEEP = 0.005                   # kstep: after the self-refresh entry
K_EXIT_WAIT = 20e-6                  # kstep: busy wait after the self-refresh exit, before the first write (the stage-1 value)
K_EXIT_WAIT_SHORT = 2e-6             # k5a only (tXS is ~0.37 us)
K_ALERT_HOLD = 0.001                 # k1: ALERT stays on for 1 ms
K_GEN_READS = 5                      # TIMING0..2_GEN read rounds of a GEN follow check (back to back, no pause)
K_ENVCHECK_MAX_AGE = 300             # kstep: the envcheck file must be at most this many seconds old
K_NSMI_LIMIT = 60.0                  # nvidia-smi limit (seconds); the poll interval is 0.5 s
K_DEV_ALLOW = ("gnome-shell", "Xwayland", "mutter-x11-fram", "ibus-x11", "nvidia-persiste")   # /proc/<pid>/comm of the holders of the V100's /dev/nvidia<minor> kstep lets pass
K_BASELINE_READS = 45                # kwatch --baseline
EXIT_KWATCH_HALTED = 20              # kwatch: the PMU is HALTED (CPUCTL bit 4)
EXIT_KWATCH_UNREADABLE = 21          # kwatch: CPUCTL cannot be read
EXIT_KWATCH_BASELINE = 22            # kwatch --baseline: HALTED or an unreadable word
EXIT_RM_HUNG = 23                    # envcheck: nvidia-smi did not return
PMU_CPUCTL, PMU_EXCI, PMU_MAILBOX0, PMU_MAILBOX1 = 0x10A100, 0x10A0D0, 0x10A040, 0x10A044
PMU_HALT_MASK = 0x10                 # CPUCTL bit 4 = HALTED (bit 5 is SLEEPING on a healthy PMU: recorded, not a verdict)
PMU_BIT5 = 0x20
K_BASE_GEN = {GEN[0]: 0x2114D02E, GEN[1]: 0x17051118, GEN[2]: 0x06050B11}      # TIMING0..2_GEN at boot (boot_state())
# the fixed tables of the hands (register, value written).  Before values: K_BOOT (the ROWS_SD "before" column) and the states the hands leave.
K3_MR = ((MR2, 0x0020009E), (MR1, 0x0010008F), (MR3, 0x003000E0))    # k3: the MRs written with the value they hold (MR2, MR1, MR3 as in sd)
K0_MR = ((MR0, 0x00000003),)                                         # k0pb / k3pb0: MR0 with the value it holds (devinit writes 9a0300 <- 3 at every boot; the only MR0 value there is, SCRIPT-SPEC-M5d.md 2.1)
MRS_OUT = frozenset(MR_NUM) | {MR0}                                  # the registers whose write issues a mode register set inside a window (MR0 only in a pb window, check_k_write)


def k_reg_label(reg: int) -> str:
    return "MR%d" % MR_NUM[reg] if reg in MR_NUM else "MR0" if reg == MR0 else "%06x" % reg


def k_crow_label(reg: int) -> str:
    """The name of a CONFIG row in the `crows` progress line: C0..C4, else the address."""
    return "C%d" % (C0, C1, C2, C3, C4).index(reg) if reg in (C0, C1, C2, C3, C4) else "%06x" % reg
K4_CTRL = ((C0, 0x144F9537), (C1, 0x30C44395), (C2, 0x85120911), (C3, 0x24002708), (C4, 0x46C28068))   # k4 rows, written in self-refresh
K4_MR = ((MR1, 0x00100092), (MR3, 0x003000E7))                       # k4 mode registers, after the exit
K5_MR2 = (MR2, 0x002000BF)
K5_C1 = (C1, 0x30C44419)
K5_REST = ((0x9A03E4, 0x00000005), (0x9A0254, 0x01B09F4A))
K5_POST = (K5_MR2, K5_C1) + K5_REST                                  # k5: after the exit, 4 posted writes, no read in between
K5A_SR = (K5_C1,) + K5_REST                                          # k5a: the CL group in self-refresh, MR2 after the exit
K5X_POST = (K5_MR2, K5_C1)                                           # k5x: MR2 then CONFIG1; 0x9A03E4 / 0x9A0254 are not written
K6_ROWS = ((C0, 0x114F9537), (C2, 0x85120A11), (C3, 0x24002729), (0x9A0248, 0x0A247444), (0x9A0250, 0x0BB80091), (0x9A0394, 0x000028C8))
K6PB_ROWS = K6_ROWS                                                                              # k6pb: the CONFIG rows written in the enclosure (no MR): K6_ROWS (SCRIPT-SPEC-K6pb.md 3.1)
KYAPB_ROWS = ((C2, 0x85120A11), (C3, 0x24002729))                                               # kyapb: K6_ROWS' CONFIG2 / CONFIG3 rows (CDLR 9 -> 10, PDEX / PDEN2PDEX 8 -> 9), written on the k4 state (SCRIPT-SPEC-KY.md 1)
KYBPB_ROWS = ((C0, 0x114F9537), (0x9A0248, 0x0A247444), (0x9A0250, 0x0BB80091), (0x9A0394, 0x000028C8))   # kybpb: K6_ROWS' other four rows (RP 20 -> 17 and three unnamed words), written on the k4 state (SCRIPT-SPEC-KY.md 1)
KZAPB_ROWS = ((C0, 0x114F9537),)                                                                 # kzapb: K6_ROWS' CONFIG0 row only (RP 20 -> 17), written on the k4 state (SCRIPT-SPEC-KZ.md 1)
KZBPB_ROWS = ((0x9A0248, 0x0A247444), (0x9A0250, 0x0BB80091), (0x9A0394, 0x000028C8))             # kzbpb: K6_ROWS' three unnamed words, written on the k4 state (SCRIPT-SPEC-KZ.md 1)
KZCPB_ROWS = ((0x9A0248, 0x0A247444),)                                                           # kzcpb: the 0x9A0248 row only (SCRIPT-SPEC-KZ.md 1)
KZDPB_ROWS = ((0x9A0250, 0x0BB80091),)                                                           # kzdpb: the 0x9A0250 row only (SCRIPT-SPEC-KZ.md 1)
KZEPB_ROWS = ((0x9A0394, 0x000028C8),)                                                           # kzepb: the 0x9A0394 row only (SCRIPT-SPEC-KZ.md 1)
KWAPB_ROWS = ((0x9A0394, 0x000020C8),)                                                           # kwapb: the 0x9A0394 word with the low 8 bits of K6 only (0x98 -> 0xC8; 8392), written on the k4 state (SCRIPT-SPEC-KW.md 1)
KWBPB_ROWS = ((0x9A0394, 0x00002898),)                                                           # kwbpb: the 0x9A0394 word with bit 11 of K6 only (10392), written on the k4 state (SCRIPT-SPEC-KW.md 1)
KWCPB_ROWS = ((0x9A0394, 0x000024B0),)                                                           # kwcpb: the 0x9A0394 word as a number in the middle of k4 (8344) and K6 (10440): 9392, written on the k4 state (SCRIPT-SPEC-KW.md 1)
KVAPB_ROWS = ((0x9A0394, 0x00002088),)                                                           # kvapb: the 0x9A0394 word with bits 7:3 at 17 (2 below k4's 19), bits 2:0 clear, upper side k4's 0x20 (8328), written on the k4 state (SCRIPT-SPEC-KV.md 1)
KVBPB_ROWS = ((0x9A0394, 0x00002090),)                                                           # kvbpb: the 0x9A0394 word with bits 7:3 at 18 (1 below), bits 2:0 clear, upper side k4's 0x20 (8336), written on the k4 state (SCRIPT-SPEC-KV.md 1)
KVCPB_ROWS = ((0x9A0394, 0x000020A0),)                                                           # kvcpb: the 0x9A0394 word with bits 7:3 at 20 (1 above), bits 2:0 clear, upper side k4's 0x20 (8352), written on the k4 state (SCRIPT-SPEC-KV.md 1)
KVDPB_ROWS = ((0x9A0394, 0x000020A8),)                                                           # kvdpb: the 0x9A0394 word with bits 7:3 at 21 (2 above), bits 2:0 clear, upper side k4's 0x20 (8360), written on the k4 state (SCRIPT-SPEC-KV.md 1)
KVEPB_ROWS = ((0x9A0394, 0x000020B8),)                                                           # kvepb: the 0x9A0394 word with bits 7:3 at 23 (4 above), bits 2:0 clear, upper side k4's 0x20 (8376), written on the k4 state (SCRIPT-SPEC-KV.md 1)
KVFPB_ROWS = ((0x9A0394, 0x000020C0),)                                                           # kvfpb: the 0x9A0394 word with bits 7:3 at 24 (5 above), bits 2:0 clear, upper side k4's 0x20 (8384), written on the k4 state (SCRIPT-SPEC-KV.md 1)
KUCPB_ROWS = ((C0, 0x114F9537), (0x9A0394, 0x000020A0))                                          # kucpb: kza's CONFIG0 row (K6's value, RP 20 -> 17) and kvc's 0x9A0394 row (bits 7:3 at 20), in the order of K6_ROWS (CONFIG0 first), written on the k4 state (SCRIPT-SPEC-KU.md 1)
KXPB_ROWS = K6_ROWS                                                                              # kxpb: the same six rows as k6pb, written on the k4 state (CL 21 / WL 7 stay; SCRIPT-SPEC-KX.md 3.1)
K4PB0_POST = ((MR2, 0x0020009E), (MR1, 0x00100092), (MR3, 0x003000E7), (MR0, 0x00000003))   # k4pb0: the MR group, the order of k3pb0; MR1 / MR3 are K4_MR's values, MR2 and MR0 are re-issued with the value they hold (SCRIPT-SPEC-M5e.md 3.1)
K5PB0_ROWS = (K5_C1,) + K5_REST                                                              # k5pb0: the CONFIG rows written in the enclosure (CONFIG1, 0x9A03E4, 0x9A0254)
K5PB0_POST = ((MR2, 0x002000BF), (MR1, 0x00100092), (MR3, 0x003000E7), (MR0, 0x00000003))   # k5pb0: MR2 is K5_MR2's value, MR1 / MR3 are re-issued with the k4 values
KD5PB_POST = ((MR2, 0x0020009E), (MR1, 0x001000B2), (MR3, 0x003000E7), (MR0, 0x00000003))   # kd5pb (SCRIPT-SPEC-KD2.md 2): the MR group of k4pb0 with MR1 OP7:5 = 5 (0xB2, nWR 18 as in k4); MR2 is kuc's value (0x9E), MR3 0xE7, MR0 3
KD3PB_POST = ((MR2, 0x0020009E), (MR1, 0x00100072), (MR3, 0x003000E7), (MR0, 0x00000003))   # kd3pb: the same with MR1 OP7:5 = 3 (0x72)
KD6PB_POST = ((MR2, 0x0020009E), (MR1, 0x001000D2), (MR3, 0x003000E7), (MR0, 0x00000003))   # kd6pb (SCRIPT-SPEC-KD3.md 2): the same with MR1 OP7:5 = 6 (0xD2, nWR 18)
KD7PB_POST = ((MR2, 0x0020009E), (MR1, 0x001000F2), (MR3, 0x003000E7), (MR0, 0x00000003))   # kd7pb: the same with MR1 OP7:5 = 7 (0xF2, nWR 18)
K6ALL_ROWS = ((C0, 0x114F9537), (C1, 0x30C44419), (C2, 0x85120A11), (C3, 0x24002729), (C4, 0x46C28068), (0x9A03E4, 0x00000005), (0x9A0254, 0x01B09F4A), (0x9A0248, 0x0A247444), (0x9A0250, 0x0BB80091), (0x9A0394, 0x000028C8))   # k6all: the ten CONFIG rows of the sd table (the final k4 / k5 / k6 values, each register once), written in one enclosure window from the boot state
K6ALL_POST = ((MR2, 0x002000BF), (MR1, 0x00100092), (MR3, 0x003000E7), (MR0, 0x00000003))   # k6all: the MR group of k5pb0 (MR2 0xBF, MR1 0x92, MR3 0xE7, MR0 3)
K_HANDS = ("k1", "k2", "k2n", "k3", "k4", "k4r", "k4m", "k5", "k5a", "k5x", "k6")
# hand -> (rows written in self-refresh, wait after the exit, groups written after the exit: each group posted, read back after the last write of the group)
K_DEF = {
    "k2": ((), K_EXIT_WAIT, ()), "k2n": ((), K_EXIT_WAIT, ()),
    "k3": ((), K_EXIT_WAIT, (K3_MR,)),
    "k4": (K4_CTRL, K_EXIT_WAIT, (K4_MR,)), "k4r": (K4_CTRL, K_EXIT_WAIT, ()), "k4m": ((), K_EXIT_WAIT, (K4_MR,)),
    "k5": ((), K_EXIT_WAIT, (K5_POST,)), "k5a": (K5A_SR, K_EXIT_WAIT_SHORT, ((K5_MR2,),)), "k5x": ((), K_EXIT_WAIT, (K5X_POST,)),
    "k6": (K6_ROWS, K_EXIT_WAIT, ()),
}
K_STATE_NAMES = ("boot", "k4r", "k4", "k5", "k5x", "k6", "k6x", "kx", "kya", "kyb", "kza", "kzb", "kzc", "kzd", "kze", "kwa", "kwb", "kwc", "kva", "kvb", "kvc", "kvd", "kve", "kvf", "kuc", "kd5", "kd3", "kd6", "kd7")
_K_ANY = K_STATE_NAMES
# the states a hand accepts before it writes; the first name is the default of k_state_after
K_BEFORE = {"k1": _K_ANY, "k2": _K_ANY, "k2n": _K_ANY, "k3": ("boot",), "k4": ("boot",), "k4r": ("boot",), "k4m": ("k4r",),
            "k5": ("k4",), "k5a": ("k4",), "k5x": ("k4",), "k6": ("k5", "k5x")}
K_AFTER_NAME = {("k3", "boot"): "boot", ("k4", "boot"): "k4", ("k4r", "boot"): "k4r", ("k4m", "k4r"): "k4", ("k5", "k4"): "k5", ("k5a", "k4"): "k5",
                ("k5x", "k4"): "k5x", ("k6", "k5"): "k6", ("k6", "k5x"): "k6x", ("k6pb", "k5"): "k6", ("k6all", "boot"): "k6"}      # k6pb from k5 = the k6 state (SCRIPT-SPEC-K6pb.md 3.1); k6all from boot = the k6 state; the other pb hands are not in this table
K_RW_FIRST = (("k4",), ("k4r", "k4m"))                               # krw:<first>[,k5|k5a|k5x][,k6]
K_RW_SECOND = ("k5", "k5a", "k5x")
K_VERIFY_STAGES = ("k4", "k4r", "k5", "k5x", "k6x", "kx", "kya", "kyb", "kza", "kzb", "kzc", "kzd", "kze", "kwa", "kwb", "kwc", "kva", "kvb", "kvc", "kvd", "kve", "kvf", "kuc", "kd5", "kd3", "kd6", "kd7")            # `verify <stage>` states besides s0..s5b / sd (k6 = sd)

# ---- the enclosure hands (SCRIPT-SPEC-Q.md draft 2): the window (and the MR group) inside VBIOS's enclosure ENCL / FBCTL, the auto refresh REFR bit 31 off around the MRs
K_Q_WAIT = 1e-6                      # q hands: busy wait after refr_off and before encl_off (around the deferred MR group)
K_REFRESH_LIMIT_US = 31              # 8 x tREFI (research estimate): a longer refresh-off time is recorded as `over 31 us` (a record, not a verdict)
Q_ENCL, Q_0284, Q_FBCTL, Q_REFR, Q_0218 = 0x9A0280, 0x9A0284, 0x9A0200, 0x9A0210, 0x9A0218   # 0x9a0284 and 0x9a0218 are read only; 0x9a0310 / 0x9a0314 are never touched
Q_REGS = (Q_ENCL, Q_0284, Q_FBCTL, Q_REFR, Q_0218)
Q_ENCL_ON, Q_ENCL_OFF = 0xFFFFFFFF, 0x00000000
Q_FBCTL_ON, Q_FBCTL_OFF = 0x07901000, 0x07901800                     # bit 11 clear inside the enclosure
Q_0218_VAL = 0xC0000001
Q_REFR_BIT31 = 0x80000000            # REFR bit 31 = automatic refresh enabled; its low 16 bits are rewritten by others while running (v is read once, in step a)
Q_REFR_HI_MASK, Q_REFR_HI_VAL = 0xFFFF0000, 0x80000000   # step a: v & 0xffff0000 == 0x80000000 (and the same for the 16 unicast copies); the low 16 bits may differ and are recorded
Q_GUARD_NEVER = (Q_0218,)                                              # the guard refuses this first, whatever the pair (0x9a0310 / 0x9a0314: see P_GUARD_KIND)
K_QHANDS = ("k2q", "k2qr", "k3q", "k3q2", "k4q", "k5q")
K_QPOST = {"k3q": K3_MR, "k3q2": K3_MR, "k4q": K4_MR, "k5q": K5_POST}   # the MR group each q hand writes deferred (the same tables as k3 / k4 / k5)
K_Q_BEFORE = {"k2q": _K_ANY, "k2qr": _K_ANY, "k3q": ("boot",), "k3q2": ("boot",), "k4q": ("boot",), "k5q": ("k4",)}   # like K_BEFORE: the states a q hand accepts before

# ---- the nouveau-order hands (SCRIPT-SPEC-P.md draft 2): inside the q enclosure, PRECHARGE (0x9a0314 <- 1) and REFRESH (0x9a0310 <- 1) by hand, then the auto refresh on, then the MRs
Q_PRECH, Q_REFC = 0x9A0314, 0x9A0310           # envytools ramchip_cfg (PRECHARGE, REFRESH) moved to the Pascal FBPA; written with 1 only, never read back (a trigger), only by a p hand
P_CMD_ON = 0x87901000                          # FBCTL with bit 31 set (bit 11 clear): nouveau sets bit 31 around its manual commands; written by the pb hands only
P_GUARD_KIND = (Q_REFC, Q_PRECH)               # the registers the guard lets through only for a p / pb window, with the value 1, when the hand's pair set holds them
K_PHANDS = ("k2p", "k3p", "k2pb", "k3pb", "k4p", "k5p", "k0pb", "k3pb0", "k4pb0", "k5pb0", "kxpb", "kyapb", "kybpb", "kzapb", "kzbpb", "kzcpb", "kzdpb", "kzepb", "kwapb", "kwbpb", "kwcpb", "kvapb", "kvbpb", "kvcpb", "kvdpb", "kvepb", "kvfpb", "kucpb", "kd5pb", "kd3pb", "kd6pb", "kd7pb", "k6pb", "k6all")
K_PPOST = {"k3p": K3_MR, "k3pb": K3_MR, "k4p": K4_MR, "k5p": K5_POST, "k0pb": K0_MR, "k3pb0": K3_MR + K0_MR, "k4pb0": K4PB0_POST, "k5pb0": K5PB0_POST, "k6pb": (), "kxpb": (), "kyapb": (), "kybpb": (), "kzapb": (), "kzbpb": (), "kzcpb": (), "kzdpb": (), "kzepb": (), "kwapb": (), "kwbpb": (), "kwcpb": (), "kvapb": (), "kvbpb": (), "kvcpb": (), "kvdpb": (), "kvepb": (), "kvfpb": (), "kucpb": (), "kd5pb": KD5PB_POST, "kd3pb": KD3PB_POST, "kd6pb": KD6PB_POST, "kd7pb": KD7PB_POST, "k6all": K6ALL_POST}   # the MR group each p hand writes deferred (the tables of k3 / k4 / k5; k0pb: MR0 only; k3pb0: k3's MRs, then MR0; k4pb0 / k5pb0: SCRIPT-SPEC-M5e.md 3.1)
K_P_BEFORE = {"k2p": _K_ANY, "k3p": ("boot",), "k2pb": _K_ANY, "k3pb": ("boot",), "k4p": ("boot",), "k5p": ("k4",), "k0pb": ("boot",), "k3pb0": ("boot",), "k4pb0": ("boot",), "k5pb0": ("k4",), "k6pb": ("k5",), "kxpb": ("k4",), "kyapb": ("k4",), "kybpb": ("k4",), "kzapb": ("k4",), "kzbpb": ("k4",), "kzcpb": ("k4",), "kzdpb": ("k4",), "kzepb": ("k4",), "kwapb": ("k4",), "kwbpb": ("k4",), "kwcpb": ("k4",), "kvapb": ("k4",), "kvbpb": ("k4",), "kvcpb": ("k4",), "kvdpb": ("k4",), "kvepb": ("k4",), "kvfpb": ("k4",), "kucpb": ("k4",), "kd5pb": ("kuc",), "kd3pb": ("kuc",), "kd6pb": ("kuc",), "kd7pb": ("kuc",), "k6all": ("boot",)}
K_KINDS = {**{h: "q" for h in K_QHANDS}, "k2p": "p", "k3p": "p", "k4p": "p", "k5p": "p", "k2pb": "pb", "k3pb": "pb", "k0pb": "pb", "k3pb0": "pb", "k4pb0": "pb", "k5pb0": "pb", "k6pb": "pb", "kxpb": "pb", "kyapb": "pb", "kybpb": "pb", "kzapb": "pb", "kzbpb": "pb", "kzcpb": "pb", "kzdpb": "pb", "kzepb": "pb", "kwapb": "pb", "kwbpb": "pb", "kwcpb": "pb", "kvapb": "pb", "kvbpb": "pb", "kvcpb": "pb", "kvdpb": "pb", "kvepb": "pb", "kvfpb": "pb", "kucpb": "pb", "kd5pb": "pb", "kd3pb": "pb", "kd6pb": "pb", "kd7pb": "pb", "k6all": "pb"}   # the kind of a hand: the guard looks at the kind of the open window


def k_kind(hand: str) -> str:
    return K_KINDS.get(hand, "")

# ---------------------------------------------------------------------------------------------- the fixed write table
# stage -> rows (register, value before, value written), in write order.  S1 = timing-sweep.sh:35 (PG500 column-8 command timings,
# loosening only); S3 CONFIG2 0x85120a11 = WR 18 and tWTR 10 (draft 2, rev1 7); S4 CONFIG1 CL 25 / WL 8; S5b CL back to 21 (WL 8).
ROWS = {
    "s1": ((C0, 0x14414D2D, 0x144F9537), (C1, 0x30A40395, 0x30C44395), (C3, 0x24002108, 0x24002708), (C4, 0x46C20068, 0x46C28068)),
    "s2": ((MR3, 0x003000E0, 0x003000E0), (MR1, 0x0010008F, 0x0010008F), (MR2, 0x0020009E, 0x0020009E)),
    "s3": ((C2, 0x850F0911, 0x85120A11), (MR1, 0x0010008F, 0x00100092), (MR3, 0x003000E0, 0x003000E7)),
    "s4": ((C1, 0x30C44395, 0x30C44419), (MR2, 0x0020009E, 0x002000BF)),
    "s5b": ((C1, 0x30C44419, 0x30C44415),),
    "s5b-back": ((C1, 0x30C44415, 0x30C44419),),
}
ORDER = ("s1", "s2", "s3", "s4", "s5b", "s5b-back")
PREV = {"s1": "s0", "s2": "s1", "s3": "s2", "s4": "s3", "s5b": "s4", "s5b-back": "s5b", "sd": "s0"}      # stage that must be complete
BOOT_STATE = {C0: 0x14414D2D, C1: 0x30A40395, C2: 0x850F0911, C3: 0x24002108, C4: 0x46C20068,
              MR1: 0x0010008F, MR2: 0x0020009E, MR3: 0x003000E0}
ALLOWED_PAIRS = frozenset((reg, after) for rows in ROWS.values() for reg, _, after in rows)
CONFIG_ALLOWED = {r: {v for (rr, v) in ALLOWED_PAIRS if rr == r} for r in WRITABLE}
# Stage `sd` (oneshot-1309-plan.md 3 / 5.1): column 8 of the PG500-216 ROM written into the V100 inside one self-refresh window.  The first 10 rows are
# controller registers (written while SELF_REF = 1, ALERT set), the last 3 the DRAM mode registers (after the self-refresh exit, ALERT still set).
# Fixed literals (register, V100 value before, PG500 value after); not part of ROWS / ORDER / ALLOWED_PAIRS (those serve s1..s5b).
ROWS_SD = (
    (C0, 0x14414D2D, 0x114F9537), (C3, 0x24002108, 0x24002729), (C4, 0x46C20068, 0x46C28068), (C2, 0x850F0911, 0x85120A11),
    (C1, 0x30A40395, 0x30C44419), (0x9A0248, 0x0A1E7444, 0x0A247444), (0x9A0250, 0x0BB80081, 0x0BB80091),
    (0x9A0254, 0x0167574A, 0x01B09F4A), (0x9A0394, 0x00002098, 0x000028C8), (0x9A03E4, 0x00000004, 0x00000005),
    (MR3, 0x003000E0, 0x003000E7), (MR1, 0x0010008F, 0x00100092), (MR2, 0x0020009E, 0x002000BF),
)
SD_CTRL, SD_MR = ROWS_SD[:10], ROWS_SD[10:]
SD_CTRL_REGS = tuple(r for r, _, _ in SD_CTRL)
SD_REGS = tuple(r for r, _, _ in ROWS_SD)
K_BOOT = {reg: before for reg, before, _ in ROWS_SD}                 # the 13 registers at boot ("s0" of the sd table = "boot" of the kstep tables)
# what the guard accepts inside `apply sd` besides SELF_REF 1 / 0 and ALERT ALERT_SET / ALERT_IDLE: the sd values (after) of all 13 rows and the V100
# values (before) of the 10 controller rows (the abort path writes them back).  Built once, from the table above.
SD_WINDOW_PAIRS = frozenset([(r, b) for r, b, _ in SD_CTRL] + [(r, a) for r, _, a in ROWS_SD])
SD_ACTIVE = [False]                  # True only while sd_window() is open
GEN1_AFTER_S4 = 0x1B05131B
TW2P_AFTER_S3 = 26
GEN2_TOP_PG500 = 0x07000000      # TIMING2_GEN[31:24] on the PG500 (V100 0x06); cause unknown (see GEN_FLEX)
BOOT_GEN1 = 0x17051118           # TIMING1_GEN at boot (dump-both-1713.txt: 9a02b4 = 17051118); verify-boot compares it exactly


def state_after(stage: str) -> dict:
    """CONFIG0..4 + MR1..3 after `stage` (s0 = boot; sd = all 13 registers of ROWS_SD).  Built from the table; selftest compares it with literal values."""
    st = dict(BOOT_STATE)
    if stage == "sd":                       # the 13 registers of the sd table (the 8 above plus 0x9a0248/250/254, 0x9a0394, 0x9a03e4)
        for reg, _, after in ROWS_SD:
            st[reg] = after
        return st
    for s in ORDER[:ORDER.index(stage) + 1] if stage != "s0" else ():
        for reg, _, after in ROWS[s]:
            st[reg] = after
    return st


# S0 registers (stage2-plan.md 4 S0 / mr-procedure.md 4.2 S0): read on the broadcast; unicast only for UNI_REGS.
S0_REGS = tuple(sorted(set(
    [0x9A0290 + 4 * i for i in range(8)] + [0x9A02CC, 0x9A02E8, 0x9A02F4] + list(GEN) +
    [MR0, MR1, MR2, MR3, MR4, MR15] +
    [0x9A0200, 0x9A0210, 0x9A0218, 0x9A021C, 0x9A0280, 0x9A0284, 0x9A031C, 0x9A0390, 0x9A0394, 0x9A03E4] +
    [0x9A0248 + 4 * i for i in range(5)] +
    [0x9A0590, 0x9A11DC, 0x9A1010, 0x9A0674, 0x9A0678, 0x9A08FC, ECC_REG1, ECC_REG2])))
UNI_REGS = tuple(sorted(set(STATE_REGS + GEN + (MR0, MR4, MR15, 0x9A02F4) + SD_REGS)))
PLL_CFG = tuple(0x903C90 + i * UNI_STRIDE for i in range(NFBPA))
PLL_COEFF = tuple(0x903C98 + i * UNI_STRIDE for i in range(NFBPA))
UNI_MUST_AGREE = WRITABLE + (MR1, MR2, MR3)

# PHY/DDLL words for phyread: the 0x9a1000..0x9a12ff registers the VBIOS writes (walk-23.txt: ZM_REG / ZM_REG_SEQ / NV_REG), 0x9a0594
# (walk-23.txt 08a41), 0x9a0674, 0x9a0678, 0x90bc10 / 0x91bc10 / 0x92bc10 / 0x93bc10, 0x15b4.
PHY_1000 = (0x9A1004, 0x9A1010, 0x9A1014, 0x9A1018, 0x9A1020, 0x9A1024) + \
    tuple(range(0x9A10A8, 0x9A10C4 + 1, 4)) + tuple(range(0x9A10D8, 0x9A1154 + 1, 4)) + tuple(range(0x9A1160, 0x9A11A4 + 1, 4)) + \
    (0x9A11DC, 0x9A1224, 0x9A1228, 0x9A12C4, 0x9A12C8, 0x9A12CC, 0x9A12D0)
PHY_READ = PHY_1000 + (0x9A0594, 0x9A0674, 0x9A0678, 0x90BC10, 0x91BC10, 0x92BC10, 0x93BC10, 0x15B4)
PHY_READ_OK = frozenset(PHY_READ)
# fbparead: the 13 sd registers + ALERT, SELF_REF and 0x9a0210 (auto refresh) on the broadcast and all 16 unicast copies, and the 16 PLL CFG / COEFF words.
FBPA_REGS = SD_REGS + (ALERT, SELF_REF, 0x9A0210)
FBPA_READ = tuple(a for r in FBPA_REGS for a in (r,) + tuple(unicast(r, i) for i in range(NFBPA))) + PLL_CFG + PLL_COEFF
FBPA_READ_OK = frozenset(FBPA_READ)
# auditread (SCRIPT-SPEC-AR.md 3): the words of the PG500 / V100 audit that can be taken by reading alone; AUDIT_READ is the fixed table of reads (the order is fixed too).
# Not in it: 0x988000..0x98bfff (NO_READ), 0x9a3c90 / 0x9a3c98, 0x9a0090 / 0x9a0094, 0x409658, 0x101000, the falcon IMEM / DMEM ports 0x10a180..0x10a1ff.
AUDIT_FBPA = (0x9A0000, 0x9A0084, 0x9A0200, 0x9A0204, 0x9A0210, 0x9A0218, 0x9A021C, 0x9A0220, 0x9A022C, 0x9A0248, 0x9A0258, 0x9A0280, 0x9A0290, 0x9A02AC,
              0x9A02CC, 0x9A02E8, 0x9A02F4, 0x9A0300, 0x9A0310, 0x9A0314, 0x9A0318, 0x9A031C, 0x9A0330, 0x9A0334, 0x9A0338, 0x9A033C, 0x9A034C, 0x9A0350,
              0x9A038C, 0x9A0390, 0x9A0394, 0x9A039C, 0x9A03A0, 0x9A03A4, 0x9A03E4, 0x9A0400, 0x9A0410, 0x9A0420, 0x9A0430, 0x9A0440, 0x9A0444, 0x9A0448,
              0x9A0450, 0x9A0454, 0x9A0460, 0x9A0464, 0x9A0468, 0x9A0470, 0x9A04B0, 0x9A04B4, 0x9A04C0, 0x9A0500, 0x9A0590, 0x9A0594, 0x9A0674, 0x9A0678)
AUDIT_A_REGS = AUDIT_FBPA + PHY_1000                      # 56 + 71 = 127 registers, each as the broadcast word and its 16 unicast copies (2159 words)
AUDIT_A = tuple(a for r in AUDIT_A_REGS for a in (r,) + tuple(unicast(r, i) for i in range(NFBPA)))
AUDIT_B1 = (0x90BC10, 0x91BC10, 0x92BC10, 0x93BC10, 0x90BC90, 0x91BC90, 0x92BC90, 0x93BC90, 0x17E21C, 0x17E248, 0x17E298, 0x17E318,
            0x0205E4, 0x001584, 0x0015B4, 0x021C18, 0x10F200, 0x132180, 0x132194)
AUDIT_B = AUDIT_B1 + PLL_CFG + PLL_COEFF                  # 19 + 32 = 51 single reads (0x90bc90 / 0x91bc90 / 0x92bc90 / 0x93bc90 are PLL_CFG[2 / 6 / 10 / 14] too: read twice)
AUDIT_READ = AUDIT_A + AUDIT_B
AUDIT_READ_OK = frozenset(AUDIT_READ)
AUDIT_SERIES_REG = 0x9A0210                               # U10: auto refresh, broadcast + 16 unicast, AUDIT_SERIES_N times, AUDIT_SERIES_GAP seconds apart
AUDIT_SERIES = (AUDIT_SERIES_REG,) + tuple(unicast(AUDIT_SERIES_REG, i) for i in range(NFBPA))
AUDIT_SERIES_N, AUDIT_SERIES_GAP = 10, 3
AUDIT_SLEEP = [lambda s_: time.sleep(s_)]                  # the selftest and --fake replace this hook
AUDIT_CLOCK = [time.monotonic]
# ddllread / ddllcal (SCRIPT-SPEC-DC.md): DDLL_READ is the fixed table of reads (the order is fixed too); 0x988000..0x98bfff, 0x98bc6c and 0x101000 are not in it.
DDLL = 0x9A11DC                       # DDLL control (broadcast; the unicast copies are 0x9011dc + i * 0x4000)
DDLL_T0, DDLL_CAL = 0x00000088, 0x000000C8        # the value it holds / the value with bit 6 set for the calibration (T1 ... T5)
DDLL_PHY = 0x9A1010                   # 0x0007ffff at T0; never written
DDLL_PHY_T0 = 0x0007FFFF
BC10 = (0x90BC10, 0x91BC10, 0x92BC10, 0x93BC10)   # FBPA 2, 6, 10, 14: bit 31 = the VBIOS calibration-done mark
BC10_T0 = 0x80242424
DDLL_ST = (0x9A0674, 0x9A0678)        # broadcast; the unicast copies are 0x900674 / 0x900678 + i * 0x4000
DDLL_UNI = tuple(unicast(DDLL, i) for i in range(NFBPA))
DDLL_READ = ((DDLL,) + DDLL_UNI + (DDLL_PHY,) + BC10 + DDLL_ST + tuple(unicast(DDLL_ST[0], i) for i in range(NFBPA))
             + tuple(unicast(DDLL_ST[1], i) for i in range(NFBPA)) + (0,))      # the last word is PMC_BOOT_0
DDLL_READ_OK = frozenset(DDLL_READ)
DC_NDIVS = (BOOT_NDIV,) + tuple(range(82, 98))     # ddllcal --ndiv: the boot clock or 1107.0 .. 1309.5 MHz
DC_PAIRS = frozenset(((DDLL, DDLL_CAL), (DDLL, DDLL_T0)))   # the only two writes of ddllcal, accepted only inside dc_window()
DC_MIN_US, DC_MAX_US, DC_POLL_US, DC_T4_US, DC_T6_US = 10000, 100000, 100, 3, 2000   # T3 shortest / longest, T3 poll interval, T4 wait, T6 wait
DC_POLL_KEEP = 1000                   # the JSON "poll" keeps this many records (the rest is counted)
DC_ACTIVE = [False]                   # True only while dc_window() is open
DC_CLOCK = [time.perf_counter_ns]     # the clock of ddllcal (and of the fake DDLL model); the selftest replaces it with a virtual one
# phywbase / phyw (SCRIPT-SPEC-PW.md): the 9 PHY words that show per partition only (the even partitions hold 0xb7..0x102 taken at the boot clock; the odd ones and the broadcast read 0)
PW_BCAST = (0x9A1144, 0x9A1148, 0x9A114C, 0x9A1150, 0x9A1154, 0x9A12C4, 0x9A12C8, 0x9A12CC, 0x9A12D0)      # the order is fixed
PW_ROWS_ADDR = tuple(unicast(r, i) for i in range(0, NFBPA, 2) for r in PW_BCAST)      # the 72 words phyw writes: partition 0's 9 words, partition 2's 9 words, ...
PW_ODD_ADDR = tuple(unicast(r, i) for i in range(1, NFBPA, 2) for r in PW_BCAST)       # the 72 words of the odd partitions: only checked (0)
PW_ZERO_ADDR = PW_BCAST + PW_ODD_ADDR                                                    # the 81 words that are only checked: all 0
PW_READ = PW_ROWS_ADDR + PW_ZERO_ADDR + (0,)                                             # the fixed table of reads (72 + 9 + 72, then PMC_BOOT_0)
PW_READ_OK = frozenset(PW_READ)
PW_ROW_SET = frozenset(PW_ROWS_ADDR)
PW_R13_READ = tuple(a for r in SD_REGS for a in (r,) + tuple(unicast(r, i) for i in range(NFBPA)))   # the 13 registers, broadcast + 16 unicast: compared before / after the writes
PW_R13_OK = frozenset(PW_R13_READ)
PW_NDIVS = tuple(range(82, 98))       # phyw --ndiv: 1107.0 .. 1309.5 MHz
PW_BASE_LO, PW_BASE_HI = 0x80, 0x1FF  # phywbase: every one of the 72 words
PW_T_LO, PW_T_HI = 0x40, 0x1FF        # phyw: every target value
PW_STATES = (("boot", "s0"), ("k6", "k6"), ("kvc", "kvc"), ("kuc", "kuc"), ("kd5", "kd5"))   # the known states of the 13 registers (name, the `verify` stage that checks it)
PW_WAIT_S = 0.001                     # W2 / the way out: wait before the reads
PW_ACTIVE = [None]                    # the frozenset of (word, value) pairs while pw_window() is open, else None
EXIT_NOTWRITABLE = 15                 # phyw: the 72 words did not change
PW_FAKE_WORDS = (                     # the 72 words of the V100 as the fake sees them: results/ar2/ar2-a0.json (12-01 16:21), the 9 words of each even partition in the order of PW_BCAST
    (0xFD, 0xFF, 0x101, 0x101, 0x100, 0x100, 0xFF, 0x100, 0x102),
    (0xFB, 0xFB, 0xFD, 0xFB, 0xFD, 0xFC, 0xFA, 0xFE, 0xFC),
    (0xEE, 0xF0, 0xF0, 0xF1, 0xF0, 0xEF, 0xF0, 0xF1, 0xF1),
    (0xED, 0xEA, 0xEC, 0xED, 0xEA, 0xEB, 0xE9, 0xEB, 0xEF),
    (0xEB, 0xE9, 0xEB, 0xE9, 0xEB, 0xEA, 0xEB, 0xEB, 0xEA),
    (0xEF, 0xEF, 0xF0, 0xEB, 0xED, 0xF1, 0xEE, 0xED, 0xED),
    (0xF4, 0xF6, 0xF4, 0xF1, 0xF4, 0xF4, 0xF2, 0xF4, 0xF5),
    (0xF7, 0xF7, 0xF7, 0xF5, 0xF7, 0xF7, 0xF7, 0xF6, 0xF4),
)


class Precondition(Exception):
    pass


class Refused(Exception):
    pass


class StepFail(Exception):
    pass


def hx(v) -> str:
    return "--------" if v is None else "%08x" % v


# ---------------------------------------------------------------------------------------------- write guard
def check_pair(reg: int, val: int) -> None:
    """Second layer: the (register, value) must be a pair of the fixed table."""
    if (reg, val) not in ALLOWED_PAIRS:
        raise Refused("write %06x <- %08x refused: not a row of the fixed table" % (reg, val))


def check_form(reg: int, val: int, extra=None) -> None:
    """First layer: address, MR number / form, CONFIG target values.  `extra` = MR values taken besides MR_ALLOWED (only check_k_write gives it, only for a pb window)."""
    if reg not in WRITE_OK:
        raise Refused("write to %06x refused: not CONFIG0..4 / MR1 / MR2 / MR3" % reg)
    if not 0 <= val <= 0xFFFFFFFF:
        raise Refused("value %x does not fit 32 bits" % val)
    if reg in MR_NUM:
        n = MR_NUM[reg]
        ok_vv = MR_ALLOWED[reg] | (extra or {}).get(reg, set())
        if val >> 24 or (val >> 20) & 0xF != n or (val >> 8) & 0xFFF or (val & 0xFF) not in ok_vv:
            raise Refused("MR%d write %06x <- %08x refused: the form is 0x00%x000VV with VV in %s"
                          % (n, reg, val, n, sorted("%02x" % v for v in ok_vv)))
    elif val not in CONFIG_ALLOWED[reg]:
        raise Refused("CONFIG write %06x <- %08x refused: not a step target" % (reg, val))


def check_sd_write(reg: int, val: int) -> None:
    """The guard inside `apply sd` (sd_window open): SELF_REF 1 / 0, ALERT with only bit 31 changed, the pairs of SD_WINDOW_PAIRS; the MR form
    check stays.  Nothing else - not even the s1..s5b pairs - is accepted inside the window."""
    if not 0 <= val <= 0xFFFFFFFF:
        raise Refused("value %x does not fit 32 bits" % val)
    if reg == SELF_REF:
        if val not in (0, 1):
            raise Refused("write %06x <- %08x refused: SELF_REF takes 1 or 0 only" % (reg, val))
        return
    if reg == ALERT:
        if val not in (ALERT_IDLE, ALERT_SET):
            raise Refused("write %06x <- %08x refused: only 0x%08x and 0x%08x (bit 31 of 0x%08x)" % (reg, val, ALERT_SET, ALERT_IDLE, ALERT_IDLE))
        return
    if (reg, val) not in SD_WINDOW_PAIRS:
        raise Refused("write %06x <- %08x refused: not a row of the sd table" % (reg, val))
    if reg in MR_NUM:
        check_form(reg, val)


def check_dc_write(reg: int, val: int) -> None:
    """The guard inside `ddllcal` (dc_window open): exactly (0x9a11dc, 0xc8) and (0x9a11dc, 0x88).  Nothing else - not even the 13 pairs - is accepted inside the window."""
    if (reg, val) not in DC_PAIRS:
        raise Refused("write %06x <- %08x refused: ddllcal writes 0x%06x <- 0x%08x / 0x%08x only" % (reg, val, DDLL, DDLL_CAL, DDLL_T0))


def check_pw_write(reg: int, val: int) -> None:
    """The guard inside `phyw` (pw_window open): exactly the (word, target) and (word, old value) pairs of the window's 72 rows.  Nothing else - not another value of those words,
    not the broadcast words, not an odd partition, not 0x9a11dc, not the 13 pairs - is accepted inside the window."""
    if reg not in PW_ROW_SET or (reg, val) not in PW_ACTIVE[0]:
        raise Refused("write %06x <- %08x refused: not one of the 72 rows of this phyw run" % (reg, val))


K_ACTIVE = [None]                   # the set of (register, value) pairs of the running hand while k_window() is open, else None
K_KIND = [None]                     # the kind of the running hand ("q" | "p" | "pb" | "") while k_window() is open, else None


def check_k_write(reg: int, val: int) -> None:
    """The guard inside a `kstep` window: SELF_REF 1 / 0, ALERT with only bit 31 changed, and the (register, value) pairs of that hand's table (the values it
    writes and the values the abort path writes back); the MR form check stays.  Nothing else is accepted.  0x9a0218 is refused first,
    whatever the pair set holds; 0x9a0310 / 0x9a0314 only in the window of a p / pb hand, with the value 1, when the hand's pair set holds them; (FBCTL, 0x87901000)
    only in the window of a pb hand."""
    if reg in Q_GUARD_NEVER:
        raise Refused("write %06x <- %08x refused: this register is never written by kstep" % (reg, val))
    if reg == MR0:                                                    # MR0 is in no table of the form layer: only a pb window, only the value it holds, only when the hand's pairs hold it
        if K_KIND[0] != "pb" or val != K0_MR[0][1] or (reg, val) not in K_ACTIVE[0]:
            raise Refused("write %06x <- %08x refused: MR0 is written only in the window of a pb hand, and only with 0x%08x" % (reg, val, K0_MR[0][1]))
        return
    if reg in P_GUARD_KIND and (K_KIND[0] not in ("p", "pb") or val != 1 or (reg, val) not in K_ACTIVE[0]):
        raise Refused("write %06x <- %08x refused: only the value 1, only in the window of a p hand" % (reg, val))
    if (reg, val) == (Q_FBCTL, P_CMD_ON) and K_KIND[0] != "pb":
        raise Refused("write %06x <- %08x refused: FBCTL bit 31 only in the window of a pb hand" % (reg, val))
    if not 0 <= val <= 0xFFFFFFFF:
        raise Refused("value %x does not fit 32 bits" % val)
    if reg == SELF_REF:
        if val not in (0, 1):
            raise Refused("write %06x <- %08x refused: SELF_REF takes 1 or 0 only" % (reg, val))
        return
    if reg == ALERT:
        if val not in (ALERT_IDLE, ALERT_SET):
            raise Refused("write %06x <- %08x refused: only 0x%08x and 0x%08x (bit 31 of 0x%08x)" % (reg, val, ALERT_SET, ALERT_IDLE, ALERT_IDLE))
        return
    if (reg, val) not in K_ACTIVE[0]:
        raise Refused("write %06x <- %08x refused: not a row of this kstep hand" % (reg, val))
    if reg in MR_NUM:
        check_form(reg, val, MR_ALLOWED_PB if K_KIND[0] == "pb" else None)


def check_write(reg: int, val: int) -> None:
    if K_ACTIVE[0] is not None:
        check_k_write(reg, val)
        return
    if SD_ACTIVE[0]:
        check_sd_write(reg, val)
        return
    if DC_ACTIVE[0]:
        check_dc_write(reg, val)
        return
    if PW_ACTIVE[0] is not None:
        check_pw_write(reg, val)
        return
    check_form(reg, val)
    check_pair(reg, val)


@contextlib.contextmanager
def sd_window():
    """The sd writes are legal only while this is open (apply sd)."""
    SD_ACTIVE[0] = True
    try:
        yield
    finally:
        SD_ACTIVE[0] = False


@contextlib.contextmanager
def dc_window():
    """The ddllcal writes are legal only while this is open (ddllcal)."""
    DC_ACTIVE[0] = True
    try:
        yield
    finally:
        DC_ACTIVE[0] = False


@contextlib.contextmanager
def pw_window(rows):
    """The phyw writes are legal only while this is open (phyw).  `rows` = ((word, value before, target), ...) in the order of PW_ROWS_ADDR (72 rows, targets 0x40..0x1ff):
    the guard then takes the 72 (word, target) and the 72 (word, value before) pairs and nothing else."""
    rows = tuple(rows)
    if [r[0] for r in rows] != list(PW_ROWS_ADDR):
        raise Refused("pw_window: the rows are not the 72 words of PW_ROWS_ADDR in its order")
    for reg, before, target in rows:
        if not PW_T_LO <= target <= PW_T_HI or not PW_T_LO <= before <= PW_T_HI:
            raise Refused("pw_window: row %06x %08x -> %08x is outside the allowed values" % (reg, before, target))
    PW_ACTIVE[0] = frozenset([(reg, before) for reg, before, _ in rows] + [(reg, target) for reg, _, target in rows])
    try:
        yield
    finally:
        PW_ACTIVE[0] = None


@contextlib.contextmanager
def k_window(pairs, kind=""):
    """The writes of one kstep hand are legal only while this is open: `pairs` = k_pairs(hand, before), `kind` = k_kind(hand) (the guard looks at it)."""
    K_ACTIVE[0] = frozenset(pairs)
    K_KIND[0] = kind
    try:
        yield
    finally:
        K_ACTIVE[0] = None
        K_KIND[0] = None


class Guarded:
    """The only object steps write through: every write checks the address and the value on entry."""

    def __init__(self, inner):
        self.inner = inner

    def rd(self, reg):
        return self.inner.rd(reg)

    def rd_any(self, reg):
        return self.inner.rd_any(reg)

    def wr(self, reg, val):
        check_write(reg, val)
        self.inner.wr(reg, val)

    def raw_wr(self, reg, val):
        check_write(reg, val)
        self.inner.raw_wr(reg, val)


class RealBar0(HT.Bar0):
    def rd_any(self, reg):                      # a read that does not take 0xffffffff / 0xbadxxxxx for a bus error (ENCL only: every bit may exist); the caller checks PMC_BOOT_0 next
        if NO_READ[0] <= reg < NO_READ[1]:
            raise SystemExit("refusing to read %06x (multicast window)" % reg)
        return struct.unpack_from("<I", self.m, reg)[0]

    def raw_wr(self, reg, val):                 # one posted write, no PMC_BOOT_0 read around it (S4, the windows, ddllcal)
        if not (BCAST <= reg < BCAST + 0x1000 or reg == DDLL or reg in PW_ROW_SET):
            raise SystemExit("refusing to write %06x (outside the FBPA broadcast timing block)" % reg)
        check_write(reg, val)
        struct.pack_into("<I", self.m, reg, val)


# ---------------------------------------------------------------------------------------------- TIMING*_GEN model
GEN_KNOWN = {G0: 0x1FF | (0x7FF << 12) | (0xFF << 24), G1: 0xFF | (0x7F << 8) | (0x7F << 24), G2: 0xFF | (0xFF << 8) | (0x7F << 16)}
# TIMING2_GEN[31:24]: V100 0x06, PG500 0x07 and no formula.  After S1 (RRD 4->5, RCD 17/12, FAW 19, RC/RFC/RAS) timing-sweep.log
# (15:10:49 "GEN after: ... 9a02b8=06060d12") shows it stayed 0x06, so it does not follow those fields.  It may still follow WL /
# tWTR (S3, S4), so after S3 / S4 / S5b it may be the baseline or 0x07; any other change - and any change after S1 / S2 - fails.
GEN_FLEX = {G2: (0xFF000000, GEN2_TOP_PG500, ("s3", "s4", "s5b", "sd"))}


def gen_model(base_gen: dict, cfg0: dict, cfgk: dict) -> dict:
    """TIMING*_GEN known fields: base field + (formula(cfgk) - formula(cfg0)).  Returns the expected value of the known bits
    (other bits as in base).  Formulas (mr-procedure.md 2.3, estimated): tR2W = CL-WL+R2W_BUS+2, tW2R = WL+tWTR+1, tW2P = WL+WR+1."""
    def f(c, n):
        return field(c[HT.FIELDS[n][0]], n)

    def twtr(c):
        return (c[C2] >> 8) & 0xFF
    specs = {
        G0: [(0, 9, lambda c: f(c, "RC") + 1), (12, 11, lambda c: f(c, "RFC")), (24, 8, lambda c: f(c, "RAS") + 1)],
        G1: [(0, 8, lambda c: f(c, "CL") - f(c, "WL") + f(c, "R2W_BUS") + 2),
             (8, 7, lambda c: f(c, "WL") + twtr(c) + 1),
             (24, 7, lambda c: f(c, "WL") + f(c, "WR") + 1)],
        G2: [(0, 8, lambda c: f(c, "RD_RCD") + 1), (8, 8, lambda c: f(c, "WR_RCD") + 1), (16, 7, lambda c: f(c, "RRD") + 1)],
    }
    out = {}
    for g, fl in specs.items():
        v = base_gen[g]
        for lo, w, fn in fl:
            mask = (1 << w) - 1
            n = ((v >> lo) & mask) + fn(cfgk) - fn(cfg0)
            if not 0 <= n <= mask:
                raise StepFail("model: %06x field at bit %d would be %d" % (g, lo, n))
            v = (v & ~(mask << lo)) | (n << lo)
        out[g] = v
    return out


def model(sr: dict, stage: str) -> dict:
    """Expected CONFIG0..4, MR1..3 (the literal state after `stage`; "s0" = the snapshot) and TIMING*_GEN (known fields)."""
    cfg0 = {r: sr[r] for r in WRITABLE}
    st = {r: sr[r] for r in STATE_REGS} if stage == "s0" else state_after(stage)
    out = dict(st)
    out.update(gen_model({g: sr[g] for g in GEN}, cfg0, {r: st[r] for r in WRITABLE}))
    return out


def gen_problems(actual: dict, base: dict, exp: dict, stage: str):
    """Compare the 3 GEN registers: known fields with the model, all other bits with the baseline (the snapshot) - bits no formula
    explains must not have moved.  Returns (problems, notes)."""
    bad, notes = [], []
    for g in GEN:
        known = GEN_KNOWN[g]
        if (actual[g] ^ exp[g]) & known:
            bad.append("%06x known fields %08x, expected %08x" % (g, actual[g] & known, exp[g] & known))
        diff = (actual[g] ^ base[g]) & ~known & 0xFFFFFFFF
        if not diff:
            continue
        flex = GEN_FLEX.get(g)
        if flex and stage in flex[2] and diff & ~flex[0] == 0 and (actual[g] & flex[0]) in (base[g] & flex[0], flex[1]):
            notes.append("NOTE unknown field %06x[31:24] %02x -> %02x" % (g, (base[g] >> 24) & 0xFF, (actual[g] >> 24) & 0xFF))
        else:
            bad.append("%06x unknown bits changed: %08x -> %08x (mask %08x)" % (g, base[g], actual[g], diff))
    return bad, notes


# ---------------------------------------------------------------------------------------------- fake BAR0 / env
def boot_state() -> dict:
    r = {0: BOOT0}
    r.update(BOOT_STATE)
    r.update({0x9A02A4: 0, 0x9A02A8: 0, 0x9A02AC: 0, 0x9A02CC: 0, 0x9A02E8: 0, 0x9A02F4: 0x10,
              G0: 0x2114D02E, G1: 0x17051118, G2: 0x06050B11,
              MR0: 3, MR4: 0x00400000, MR15: 0x00F00000, 0x9A031C: 0, 0x9A11DC: 0x88, 0x9A1010: 0x7FFFF, ECC_REG1: 0, ECC_REG2: 0,
              0x9A0390: 0x0180052D, 0x9A0394: 0x2098, 0x9A03E4: 4, 0x9A08FC: 0xFF, 0x9A0594: 0x101,
              0x9A0248: 0x0A1E7444, 0x9A0250: 0x0BB80081, 0x9A0254: 0x0167574A, ALERT: ALERT_IDLE})
    for i, a in enumerate(PHY_1000):
        r.setdefault(a, 0x1000 + i)
    return r


def pg_state() -> dict:
    """The PG500-216 as the fake sees it: the boot-state dictionary with the 13 registers of the sd table at their PG500 column 8 values
    (dump-both-1713.txt) and its TIMING*_GEN."""
    r = boot_state()
    for reg, _, after in ROWS_SD:
        r[reg] = after
    r.update({G0: 0x28195038, G1: 0x1B05131B, G2: 0x07060D12})
    return r


def pw_fake_regs(regs=None) -> dict:
    """The fake V100 for phywbase / phyw: `regs` (boot_state() by default) with the 9 PHY words as the real card shows them - the 72 words of the even partitions at the values of
    PW_FAKE_WORDS, the 9 broadcast words and the 72 words of the odd partitions 0."""
    r = dict(boot_state() if regs is None else regs)
    for a in PW_ZERO_ADDR:
        r[a] = 0
    for i, row in enumerate(PW_FAKE_WORDS):
        for reg, v in zip(PW_BCAST, row):
            r[unicast(reg, 2 * i)] = v
    return r


class FakeBar0:
    """A dictionary standing in for BAR0.  A write to a broadcast register reaches the 16 unicast copies (except those in
    skip_uni) and refreshes the TIMING*_GEN copies (unless freeze_gen).  `log` records every write as
    (kind, reg, value, registers read since the previous write).  If `path` is set, every write is saved.
    The sd model (only with strict = True, set by the sd selftest cases): SELF_REF = r[0x9a031c] == 1, ALERT = bit 31 of r[0x9a0590]; a write of a
    controller row of ROWS_SD while SELF_REF = 0, an MR write while SELF_REF = 1 or ALERT = 0, SELF_REF <- 1 without ALERT, ALERT cleared while
    SELF_REF = 1 are recorded in `violations`.  fail_writes = {n, ...}: the n-th write attempt (1-based, counted from _attempts = 0) raises
    RuntimeError before anything is stored.  gen2_top: TIMING2_GEN[31:24] after a CONFIG write (the model keeps the baseline 0x06).
    gen_stale_rounds = k: while SELF_REF = 1 the first k rounds of TIMING0..2_GEN reads (a round starts with a TIMING0_GEN read) return the baseline."""

    def __init__(self, regs=None, path=None):
        self.path = path
        self.r = dict(regs if regs is not None else boot_state())
        for reg in [k for k in self.r if BCAST <= k < BCAST + 0x1000]:
            for i in range(NFBPA):
                self.r.setdefault(unicast(reg, i), self.r[reg])
        for i in range(NFBPA):
            self.r.setdefault(PLL_CFG[i], PLL_LOCK)
            self.r.setdefault(PLL_COEFF[i], PLL_COEFF_BOOT)
        self.skip_uni = set()
        self.skip_uni_regs = set()             # registers whose 16 unicast copies do not follow a write (the broadcast does)
        self.freeze_gen = False
        self.gen_lag = 0                       # the TIMING*_GEN refresh shows only after this many reads of TIMING1_GEN
        self.strict = False
        self.violations = []
        self.fail_writes = set()
        self.pll_flip = False                  # the write that clears ALERT (step h) flips one bit of a PLL CFG word
        self.fail_exit = set()                 # like fail_writes, but SystemExit (what the real Bar0 raises on a bus error)
        self.drop_regs = set()
        self.drop_once = set()
        self.wmask = {}                        # register -> the bits that exist (a write stores value & mask; the log keeps the written value)
        self.drop_pairs = set()                # (register, value) pairs whose write is logged but never takes (drop_once, every time)
        self.fail_reads = set()                # the n-th read (1-based, rd and rd_any together) raises RuntimeError
        self.fail_read_exit = set()            # ... SystemExit
        self._nreads = 0
        self.fail_w = None                     # the number of writes logged when an injected read failure hit
        self.pll_flip_pairs = set()            # (register, value) pairs whose write flips one bit of a PLL CFG word (after the write took)
        self.boot0_after_any = None            # the next read of PMC_BOOT_0 after an rd_any returns this value once (an abnormal PMC_BOOT_0)
        self.boot0_skip = 0                    # ... but only after this many rd_any calls (the 17 of the precondition)
        self._boot0_once = None
        self.q_mode = False                    # strict: the enclosure rules of the q hands (an MR only with ENCL set, FBCTL bit 11 clear and REFR bit 31 clear; ENCL <- 0 and REFR off never in self-refresh)
        self.p_mode = False                    # strict: the rules of the p hands (an MR only with ENCL set, FBCTL bit 11 clear, REFR bit 31 set, right after PRECH then REFC and a REFR <- v; PRECH / REFC only with REFR bit 31 clear; FBCTL bit 31 only inside the enclosure with REFR bit 31 clear, one PRECH and no read while it is set; ENCL <- 0 and REFR off never in self-refresh)
        self._cmds = []                        # p_mode: the DRAM commands (PRECH / REFC writes) since the last write of anything else
        self._cmd_ready = False                # p_mode: REFR <- v was written right after PRECH, REFC (the MRs that follow are allowed until something else is written)
        self._c31 = None                       # p_mode: None, or the number of PRECH writes since FBCTL bit 31 was set
        self.sr_extra = 0                      # bits that read as set in 0x9a031c while its bit 0 is 1 (only bit 0 is meaningful)
        self._attempts = 0
        self.gen2_top = None
        self.gen_stale_rounds = 0
        self._rounds = 0
        self._gen_pending = None               # [reads left, {gen register: value}]
        self.ddll = {}                         # the DDLL model of ddllcal (all off by default): "drop" True = a write of 0xc8 to 0x9a11dc clears bit 31 of the four 0x9xbc10; "return_us" = the
                                               # time after which bit 31 is back (absent = never); "selfclear_us" = the time after which bit 6 of 0x9a11dc has cleared itself (absent = never);
                                               # "boot0_bad" = what PMC_BOOT_0 reads from the 0xc8 write to the 0x88 write.  Times are on DC_CLOCK.
        self._ddll_t0 = None                   # DC_CLOCK at the 0xc8 write while that window is open
        self.pw = {}                           # the model of the 72 phyw words (all off by default): "mode" "accept" (a write takes) / "ignore" (no write takes, a read gives the old value) /
                                               # "partial" (a write takes only when its word is in "accept" (a list of addresses) and fewer than "max_writes" (absent = no limit) writes took before)
        self._pw_taken = 0                     # the number of phyw writes that took
        self._ddll_dropped = False
        self.log = []
        self._reads = []
        self.base_cfg = {r: self.r[r] for r in WRITABLE}
        self.base_gen = {g: self.r[g] for g in GEN}

    def _apply_gen(self):
        if self._gen_pending:
            for g, v in self._gen_pending[1].items():
                self.r[g] = v
                for i in range(NFBPA):
                    self.r[unicast(g, i)] = v
            self._gen_pending = None

    def rd(self, reg):
        return self._rd(reg, True)

    def rd_any(self, reg):
        """Like rd, but 0xffffffff and 0xbadxxxxx are values, not bus errors (the real RealBar0.rd_any)."""
        v = self._rd(reg, False)
        if self.boot0_after_any is not None:
            if self.boot0_skip > 0:
                self.boot0_skip -= 1
            else:
                self._boot0_once, self.boot0_after_any = self.boot0_after_any, None
        return v

    def _ddll_tick(self):
        """The DDLL model: what time does to the four 0x9xbc10 words and to bit 6 of 0x9a11dc after a write of 0xc8 (only while self.ddll has something and the window is open)."""
        el = (DC_CLOCK[0]() - self._ddll_t0) // 1000
        ru, su, da = self.ddll.get("return_us"), self.ddll.get("selfclear_us"), self.ddll.get("drop_at_us")
        if da is not None and el >= da and not self._ddll_dropped:           # a late drop: bit 31 is still set when the window opens and goes down da us later
            self._ddll_dropped = True
            for a in BC10:
                self.r[a] &= 0x7FFFFFFF
        if ru is not None and el >= ru and (da is None or self._ddll_dropped):
            for a in BC10:
                self.r[a] |= 0x80000000
        if su is not None and el >= su:
            for a in (DDLL,) + DDLL_UNI:
                self.r[a] &= ~0x40

    def _pw_takes(self, reg) -> bool:
        mode = self.pw.get("mode", "accept")
        if mode == "ignore":
            return False
        if mode == "partial" and (reg not in self.pw.get("accept", ()) or (self.pw.get("max_writes") is not None and self._pw_taken >= self.pw["max_writes"])):
            return False
        self._pw_taken += 1
        return True

    def _rd(self, reg, bus_check):
        if NO_READ[0] <= reg < NO_READ[1]:
            raise SystemExit("refusing to read %06x (multicast window)" % reg)
        if self._ddll_t0 is not None and self.ddll:
            self._ddll_tick()
        self._nreads += 1
        if self.strict and self.p_mode and self._c31 is not None:
            self.violations.append("read of %06x between FBCTL bit 31 on and off" % reg)
        if self._nreads in self.fail_reads:
            self.fail_w = len(self.log)
            raise RuntimeError("injected read failure #%d (%06x)" % (self._nreads, reg))
        if self._nreads in self.fail_read_exit:
            self.fail_w = len(self.log)
            raise SystemExit("bus error reading %06x (test, read #%d)" % (reg, self._nreads))
        if reg == 0 and self._boot0_once is not None:
            v, self._boot0_once = self._boot0_once, None
            self._reads.append(reg)
            return v
        if self._gen_pending and reg not in (0, G1):         # any other access after the write: the refresh has long happened
            self._apply_gen()
        elif self._gen_pending and reg == G1:
            if self._gen_pending[0] > 0:
                self._gen_pending[0] -= 1                    # a stale read
            else:
                self._apply_gen()
        self._reads.append(reg)
        if self.gen_stale_rounds and reg in GEN and self.r.get(SELF_REF, 0) == 1:
            if reg == G0:
                self._rounds += 1
            if self._rounds <= self.gen_stale_rounds:
                return self.base_gen[reg]
        v = self.r.get(reg, 0)
        if reg == 0 and self._ddll_t0 is not None and self.ddll.get("boot0_bad") is not None:
            v = self.ddll["boot0_bad"]
        if reg == SELF_REF and v & 1:
            v |= self.sr_extra
        if bus_check and (v == 0xFFFFFFFF or v & 0xFFF00000 == 0xBAD00000):
            raise SystemExit("bus error reading %06x: %08x" % (reg, v))
        return v

    def _store(self, kind, reg, val):
        if not (BCAST <= reg < BCAST + 0x1000 or ((reg == DDLL or reg in PW_ROW_SET) and kind == "raw")):     # 0x9a11dc and the 72 phyw words: only the posted write (the real Bar0.wr refuses them)
            raise SystemExit("refusing to write %06x (outside the FBPA broadcast timing block)" % reg)
        self._attempts += 1
        if self._attempts in self.fail_writes:
            raise RuntimeError("injected write failure #%d (%06x <- %08x)" % (self._attempts, reg, val))
        if self._attempts in self.fail_exit:
            raise SystemExit("bus error writing %06x (test, write attempt #%d)" % (reg, self._attempts))
        self._apply_gen()
        if kind == "raw" and reg in PW_ROW_SET:      # a phyw word: its own copy only (no broadcast, no unicast copies)
            self.log.append((kind, reg, val, list(self._reads)))
            self._reads = []
            if self._pw_takes(reg):
                self.r[reg] = val
            self.save()
            return
        if self.strict:
            sr = self.r.get(SELF_REF, 0) == 1
            alert = bool(self.r.get(ALERT, 0) & 0x80000000)
            if reg in SD_CTRL_REGS and not sr:
                self.violations.append("controller row %06x <- %08x while SELF_REF = 0" % (reg, val))
            elif reg in MRS_OUT and (sr or not alert):
                self.violations.append("MR write %06x <- %08x while SELF_REF = %d, ALERT = %d" % (reg, val, sr, alert))
            elif reg == SELF_REF and val == 1 and not alert:
                self.violations.append("SELF_REF <- 1 with ALERT = 0")
            elif reg == ALERT and not val & 0x80000000 and sr:
                self.violations.append("ALERT cleared while SELF_REF = 1")
            if self.q_mode:
                if reg in MRS_OUT and not (self.r.get(Q_ENCL, 0) != 0 and not self.r.get(Q_FBCTL, 0) & 0x800 and not self.r.get(Q_REFR, 0) & Q_REFR_BIT31):
                    self.violations.append("MR write %06x <- %08x outside the enclosure (ENCL %08x FBCTL %08x REFR %08x)"
                                           % (reg, val, self.r.get(Q_ENCL, 0), self.r.get(Q_FBCTL, 0), self.r.get(Q_REFR, 0)))
                if sr and ((reg == Q_ENCL and val == 0) or (reg == Q_REFR and not val & Q_REFR_BIT31)):
                    self.violations.append("%s while SELF_REF = 1" % ("ENCL <- 0" if reg == Q_ENCL else "REFR off"))
            if self.p_mode:
                enc, fb, rf = self.r.get(Q_ENCL, 0) != 0, self.r.get(Q_FBCTL, 0), self.r.get(Q_REFR, 0)
                if reg in MRS_OUT:
                    if not (enc and not fb & 0x800 and rf & Q_REFR_BIT31 and self._cmd_ready):
                        self.violations.append("MR write %06x <- %08x outside the p window (ENCL %08x FBCTL %08x REFR %08x, commands %s, ready %s)"
                                               % (reg, val, self.r.get(Q_ENCL, 0), fb, rf, self._cmds, self._cmd_ready))
                elif reg in (Q_PRECH, Q_REFC):
                    if rf & Q_REFR_BIT31:
                        self.violations.append("%s while the auto refresh is on" % ("PRECH" if reg == Q_PRECH else "REFC"))
                    self._cmds.append("prech" if reg == Q_PRECH else "refc")
                    self._cmd_ready = False
                    if self._c31 is not None and reg == Q_PRECH:
                        self._c31 += 1
                    elif self._c31 is not None:
                        self.violations.append("REFC while FBCTL bit 31 is set")
                elif reg == Q_REFR:
                    self._cmd_ready = self._cmds[-2:] == ["prech", "refc"] and bool(val & Q_REFR_BIT31)
                elif reg == Q_FBCTL and val & 0x80000000:
                    if not (enc and not val & 0x800 and not rf & Q_REFR_BIT31):
                        self.violations.append("FBCTL bit 31 on outside the enclosure or with the auto refresh on (ENCL %08x REFR %08x)" % (self.r.get(Q_ENCL, 0), rf))
                    self._c31 = 0
                    self._cmd_ready = False
                elif reg not in MRS_OUT and (reg, val) not in ((SELF_REF, 1), (SELF_REF, 0)):
                    self._cmd_ready = self._cmd_ready and reg in (0x9A0294, 0x9A03E4, 0x9A0254)      # the writes of the K5 group after MR2 keep the MR window
                if reg == Q_FBCTL and not val & 0x80000000 and self._c31 is not None:
                    if self._c31 != 1:
                        self.violations.append("%d PRECH writes between FBCTL bit 31 on and off (one expected)" % self._c31)
                    self._c31 = None
                elif self._c31 is not None and reg not in (Q_PRECH, Q_FBCTL):
                    self.violations.append("write %06x between FBCTL bit 31 on and off" % reg)
                if reg in (Q_ENCL, Q_FBCTL) or (reg == Q_REFR and not val & Q_REFR_BIT31):
                    self._cmds = []                  # a new enclosure / a new refresh-off: the command list starts again
                if sr and ((reg == Q_ENCL and val == 0) or (reg == Q_REFR and not val & Q_REFR_BIT31)):
                    self.violations.append("%s while SELF_REF = 1" % ("ENCL <- 0" if reg == Q_ENCL else "REFR off"))
        self.log.append((kind, reg, val, list(self._reads)))
        self._reads = []
        if reg in self.drop_regs:                  # the write is logged but does not take (a register that ignores its write)
            return
        if (reg, val) in self.drop_once:           # ... only the first time of this (register, value)
            self.drop_once.discard((reg, val))
            return
        if (reg, val) in self.drop_pairs:
            return
        if reg in self.wmask:
            val &= self.wmask[reg]
        self.r[reg] = val
        for i in range(NFBPA):
            if i not in self.skip_uni and reg not in self.skip_uni_regs:
                self.r[unicast(reg, i)] = val
        if reg == DDLL:                            # the DDLL model: bit 6 set opens the calibration window, bit 6 clear closes it
            if val & 0x40:
                self._ddll_t0 = DC_CLOCK[0]()
                self._ddll_dropped = False
                if self.ddll.get("drop"):
                    for a in BC10:
                        self.r[a] &= 0x7FFFFFFF
            else:
                self._ddll_t0 = None
                if "return_us" in self.ddll:                              # the calibration that was started finishes by itself once bit 6 is down again
                    for a in BC10:
                        self.r[a] |= 0x80000000
        if self.pll_flip and reg == ALERT and not val & 0x80000000:
            self.r[PLL_CFG[3]] ^= 1
        if (reg, val) in self.pll_flip_pairs:
            self.r[PLL_CFG[3]] ^= 1
        if reg in WRITABLE and not self.freeze_gen:
            cfg = {x: self.r[x] for x in WRITABLE}
            new = gen_model(self.base_gen, self.base_cfg, cfg)
            if self.gen2_top is not None:
                new[G2] = (new[G2] & 0x00FFFFFF) | (self.gen2_top << 24)
            if self.gen_lag > 0:
                self._gen_pending = [self.gen_lag, new]
            else:
                self._gen_pending = [0, new]
                self._apply_gen()
        self.save()

    def wr(self, reg, val):
        self.rd(0)
        self._store("wr", reg, val)
        self.rd(0)

    def raw_wr(self, reg, val):
        self._store("raw", reg, val)

    def save(self, env=None):
        if self.path:
            doc = {"regs": {"%06x" % k: "%08x" % v for k, v in sorted(self.r.items())}}
            old_env = env
            if old_env is None and os.path.exists(self.path):
                try:
                    old_env = json.load(open(self.path)).get("env")
                except Exception:
                    old_env = None
            if old_env is not None:
                doc["env"] = old_env
            if self.ddll:
                doc["ddll"] = self.ddll
            if self.pw:
                doc["pw"] = self.pw
            with open(self.path, "w") as fh:
                json.dump(doc, fh, indent=1)


FAKE_ENV_DEFAULT = {"pci_id": PCI_ID, "pids": [], "metered": "877.5", "ecc": "Disabled", "units_active": [], "gpu_maint": True,
                    "boot_id": "fake-boot"}


class FakeEnv:
    def __init__(self, **kw):
        self.d = dict(FAKE_ENV_DEFAULT)
        self.d.update(kw)

    def pci_id(self, bdf=BDF):
        return self.d["pci_id"] if bdf == BDF else self.d.get("pg_pci_id", "10de:1df0")

    def pids(self):
        return list(self.d["pids"])

    def metered(self):
        return self.d["metered"]

    def uvm_openers(self):
        """Pids with /dev/nvidia-uvm open (a per-test override in d["uvm"]; d["uvm_unreadable"] = the /proc scan cannot be trusted)."""
        if self.d.get("uvm_unreadable"):
            raise Refused("cannot read /proc to look for users of %s (test)" % UVM_DEV)
        return list(self.d.get("uvm", []))

    def dev_openers(self):
        """(device, pid, comm) of the holders of /dev/nvidia-uvm and of the V100's /dev/nvidia<n> (per-test overrides: d["uvm"] and d["nv"] are pids whose comm is
        unknown (None); d["holders"] is a list of (device, pid, comm); d["uvm_unreadable"] = the /proc scan cannot be trusted)."""
        return ([(UVM_DEV, p, None) for p in self.uvm_openers()] + [("/dev/nvidia0", p, None) for p in self.d.get("nv", [])]
                + [tuple(h) for h in self.d.get("holders", [])])

    def pids_report(self):
        """The text of `nvidia-smi -q -i <bdf> -d PIDS` (a per-test override in d["pids_report"])."""
        if "pids_report" in self.d:
            return self.d["pids_report"]
        if not self.d["pids"]:
            return REAL_PIDS_NONE
        return "GPU 00000000:23:00.0\n    Processes\n" + "".join(
            "        Process ID                         : %d\n            Type                   : C\n" % p for p in self.d["pids"])

    def ecc_mode(self):
        return self.d["ecc"]

    def units_active(self):
        return list(self.d["units_active"])

    def gpu_maint(self):
        return self.d["gpu_maint"]

    def boot_id(self):
        return self.d["boot_id"]

    def clock_of(self, bdf):
        return self.d.get("clock")


def sh(cmd, timeout=30):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 127, "%s: %s" % (cmd[0], e)
    return p.returncode, p.stdout.strip()


def parse_metered(text: str, bdf: str = BDF):
    """The clock `v100-unlock status` reports as metered for this card: the line carries "23:00.0" and "metered 877.5"
    (e.g. `23:00.0 · V100-PCIE-32GB · 877.5 MHz · unchanged · metered 877.5`).  None when there is not exactly one such line."""
    short = bdf[5:].lower()
    vals = [m.group(1) for ln in text.splitlines() if short in ln.lower() for m in [re.search(r"metered (\d+(?:\.\d+)?)", ln)] if m]
    return vals[0] if len(vals) == 1 else None


def parse_pids_q(text: str):
    """Process ids from `nvidia-smi -q -i <bdf> -d PIDS` (compute and graphics entries); None when the report has no Processes line."""
    if not re.search(r"^\s*Processes\b", text, re.M):
        return None
    return [int(x) for x in re.findall(r"Process ID\s*:\s*(\d+)", text)]


def parse_pids_csv(text: str):
    out = []
    for ln in text.splitlines():
        ln = ln.strip()
        if ln:
            if not re.fullmatch(r"\d+(\s*,.*)?", ln):
                return None
            out.append(int(ln.split(",")[0]))
    return out


class RealEnv:
    def pci_id(self, bdf=BDF):
        d = "/sys/bus/pci/devices/" + bdf
        return "%s:%s" % (open(d + "/vendor").read().strip()[2:], open(d + "/device").read().strip()[2:])

    def pids(self):
        rc, out = run_nsmi(["nvidia-smi", "--id=" + BDF, "--query-compute-apps=pid", "--format=csv,noheader"])
        c = parse_pids_csv(out) if rc == 0 else None
        rc2, out2 = run_nsmi(["nvidia-smi", "-q", "-i", BDF, "-d", "PIDS"])
        g = parse_pids_q(out2) if rc2 == 0 else None
        if c is None or g is None:
            raise Precondition("the process list of the V100 is unreadable (compute rc=%d: %s; -q rc=%d)" % (rc, out[:60], rc2))
        return sorted(set(c) | set(g))

    def uvm_openers(self):
        return scan_uvm()

    def dev_openers(self):
        """(device, pid, comm) of the holders of /dev/nvidia-uvm and of the V100's /dev/nvidia<minor> (the minor from /proc/driver/nvidia/gpus/<bdf>/information;
        unreadable -> Refused; comm None when /proc/<pid>/comm cannot be read)."""
        return [(dev, pid, read_comm(pid)) for dev, pid in scan_dev_holders((UVM_DEV, "/dev/nvidia%d" % v100_minor()))]

    def pids_report(self):
        rc, out = run_nsmi(["nvidia-smi", "-q", "-i", BDF, "-d", "PIDS"])
        if rc != 0:
            raise Precondition("nvidia-smi -q -d PIDS failed (rc=%d): %s" % (rc, out[:60]))
        return out

    def metered(self):
        rc, out = sh(["/usr/local/sbin/v100-unlock", "status", "--card", BDF], 60)   # --card: only this card's row (the other card's row can be garbled: `metered 129041.8` made rc 1 now and then)
        m = parse_metered(out) if rc == 0 else None
        if m is None:
            raise Precondition("v100-unlock status unreadable or no single metered line for %s (rc=%d): %s" % (BDF, rc, out[:80]))
        return m

    def ecc_mode(self):
        rc, out = run_nsmi(["nvidia-smi", "--id=" + BDF, "--query-gpu=ecc.mode.current", "--format=csv,noheader"])
        return out if rc == 0 else "unreadable(%s)" % out[:40]

    def units_active(self):
        return [u for u in UNITS if sh(["systemctl", "is-active", u])[1] not in ("inactive", "failed")]

    def gpu_maint(self):
        return os.path.exists(FLAG)

    def boot_id(self):
        return open("/proc/sys/kernel/random/boot_id").read().strip()

    def clock_of(self, bdf):
        rc, text = sh(["/usr/local/sbin/v100-unlock", "status", "--card", bdf], 60)   # --card: only this card's row (each caller wants the clock of its own bdf only)
        return parse_metered(text, bdf) if rc == 0 else None


def mhz(ndiv: int) -> float:
    return MHZ_PER_NDIV * ndiv


def check_env(env, allow_pids=(), ndiv: int = BOOT_NDIV, smi: bool = True) -> None:
    """The preconditions of every run.  The HBM clock must be metered ndiv x 13.5 MHz (65 = the boot clock 877.5, 82 = 1107.0); stage3.py's
    check_env_at calls this with the clock it expects.  smi=False (kstep): the checks that need nvidia-smi (processes, ECC) are the `envcheck` file's."""
    bad = []
    try:
        if env.pci_id() != PCI_ID:
            bad.append("device %s is %s, not %s" % (BDF, env.pci_id(), PCI_ID))
        extra = [p for p in env.pids() if p not in allow_pids] if smi else []
        if extra:
            bad.append("process(es) on the V100 (compute or graphics): %s" % " ".join(map(str, extra))[:80])
        mt = env.metered()
        try:
            ok = abs(float(mt) - mhz(ndiv)) < 0.05
        except (TypeError, ValueError):
            ok = False
        if not ok:
            bad.append("HBM clock is metered %s, not the boot clock 877.5" % mt if ndiv == BOOT_NDIV
                       else "HBM clock is metered %s, not %.1f (NDIV %d)" % (mt, mhz(ndiv), ndiv))
        if smi and env.ecc_mode() != ecc_expect():
            bad.append("ECC mode current is %s, not %s (%s)" % (env.ecc_mode(), ecc_expect(), ECC_EXPECT_PATH))
        act = env.units_active()
        if act:
            bad.append("V100 units active: %s" % " ".join(act))
        if not env.gpu_maint():
            bad.append("%s is missing (stage2-ecc.sh off creates it)" % FLAG)
    except Precondition:
        raise
    except Exception as e:                                           # an unreadable condition is not a passed one
        bad.append("check failed: %s" % e)
    if bad:
        raise Precondition("; ".join(bad))


# ---------------------------------------------------------------------------------------------- snapshot
def ndiv_field(coeff):
    """NDIV of a PLL COEFF register (bits 15:8: 0x00014102 -> 65, 0x00015202 -> 82); None for an unreadable one."""
    return None if coeff is None else (coeff >> 8) & 0xFF


def snapshot_problems(regs: dict, uni: dict, pci: str, pll_cfg=None, pll_coeff=None, errs=None, ndiv: int = BOOT_NDIV) -> list:
    bad = []
    if pci != PCI_ID:
        bad.append("PCI %s is %s, not %s" % (BDF, pci, PCI_ID))
    cur = {r: regs.get(r) for r in STATE_REGS}
    if cur != BOOT_STATE and cur != state_after("s1"):
        bad.append("CONFIG0..4 / MR1..3 are neither the boot state nor the stage-1 state: %s" % " ".join("%06x=%s" % (r, hx(v)) for r, v in cur.items()))
    on = ecc_expect() == "Enabled"
    for r, want in ((0x9A031C, 0), (0x9A11DC, 0x88), (0x9A1010, 0x7FFFF), (MR4, ECC_ON_MR4 if on else 0x00400000), (ECC_REG1, ECC_ON_REG1 if on else 0)):
        if regs.get(r) != want:
            bad.append("%06x = %s, expected %08x%s" % (r, hx(regs.get(r)), want, (" (ECC on)" if on else " (ECC off)") if r in (MR4, ECC_REG1) else ""))
    for r in UNI_MUST_AGREE:
        if r in regs and any(u != regs[r] for u in uni.get(r, [None])):
            bad.append("%06x: unicast copies differ from the broadcast %08x: %s" % (r, regs[r], " ".join(hx(u) for u in uni[r])))
    if pll_coeff is not None and ndiv == BOOT_NDIV:
        wrong = [i for i, a in enumerate(PLL_COEFF) if pll_coeff.get(a) != PLL_COEFF_BOOT]
        if wrong:
            bad.append("PLL COEFF is not 0x%08x on partitions %s (HBM not at the boot clock?)" % (PLL_COEFF_BOOT, wrong))
    elif pll_coeff is not None:                  # v100-unlock changed the PLL: every unicast COEFF must carry this NDIV
        wrong = [i for i, a in enumerate(PLL_COEFF) if ndiv_field(pll_coeff.get(a)) != ndiv]
        if wrong:
            bad.append("PLL COEFF NDIV field is not %d on partitions %s (HBM not at %.1f MHz?)" % (ndiv, wrong, mhz(ndiv)))
    if pll_cfg is not None:
        unlocked = [i for i, a in enumerate(PLL_CFG) if not (pll_cfg.get(a, 0) & PLL_LOCK)]
        if unlocked:
            bad.append("PLL_LOCK is not set on partitions %s" % unlocked)
    if errs:
        bad.append("unreadable registers: %s" % " ".join("%06x" % a for a in sorted(errs)))
    return bad


def read_snapshot(b, env) -> dict:
    regs, uni, errs = {}, {}, {}
    for reg in S0_REGS:
        try:
            regs[reg] = b.rd(reg)
        except SystemExit as e:
            errs[reg] = str(e.code)
            continue
        if reg in UNI_REGS:
            row = []
            for i in range(NFBPA):
                try:
                    row.append(b.rd(unicast(reg, i)))
                except SystemExit:
                    row.append(None)
            uni[reg] = row
    pll = {}
    for reg in PLL_CFG + PLL_COEFF:
        try:
            pll[reg] = b.rd(reg)
        except SystemExit as e:
            errs[reg] = str(e.code)
    if b.rd(0) != BOOT0:
        raise StepFail("PMC_BOOT_0 changed during the snapshot")
    return {"regs": regs, "uni": uni, "pll": pll, "errs": errs, "pci": env.pci_id(), "boot_id": env.boot_id()}


def dump_json(doc: dict, path: str) -> None:
    if os.path.exists(path):                                          # never overwrite a baseline: move it aside
        os.replace(path, "%s.prev-%s" % (path, time.strftime("%H%M%S")))
    with open(path, "w") as fh:
        json.dump(doc, fh, indent=1)


def dump_snapshot(s: dict, path: str, ndiv: int = BOOT_NDIV) -> None:
    dump_json({"bdf": BDF, "time": time.strftime("%F %T"), "pci": s["pci"], "boot_id": s["boot_id"], "ndiv": ndiv,
               "regs": {"%06x" % k: "%08x" % v for k, v in s["regs"].items()},
               "uni": {"%06x" % k: [hx(u) for u in v] for k, v in s["uni"].items()},
               "pll": {"%06x" % k: "%08x" % v for k, v in s["pll"].items()},
               "errs": {"%06x" % k: v for k, v in s["errs"].items()}}, path)


def load_snapshot(path: str, env) -> dict:
    try:
        doc = json.load(open(path))
    except (OSError, ValueError) as e:
        raise StepFail("snapshot %s unreadable: %s" % (path, e))
    if doc.get("bdf") != BDF:
        raise StepFail("snapshot is for %s, not %s" % (doc.get("bdf"), BDF))
    if doc.get("boot_id") != env.boot_id():
        raise StepFail("snapshot %s is from another boot (%s): take a new one" % (path, doc.get("boot_id")))
    regs = {int(k, 16): int(v, 16) for k, v in doc["regs"].items()}
    uni = {int(k, 16): [None if u.startswith("-") else int(u, 16) for u in v] for k, v in doc["uni"].items()}
    pll = {int(k, 16): int(v, 16) for k, v in doc.get("pll", {}).items()}
    bad = snapshot_problems(regs, uni, doc.get("pci"), {a: pll.get(a) for a in PLL_CFG}, {a: pll.get(a) for a in PLL_COEFF}, doc.get("errs"),
                            doc.get("ndiv", BOOT_NDIV))
    for r in MODEL_REGS:
        if r not in regs:
            bad.append("%06x missing" % r)
    if bad:
        raise StepFail("snapshot %s does not hold the expected values: %s" % (path, "; ".join(bad[:3])))
    return {"regs": regs, "uni": uni}


# ---------------------------------------------------------------------------------------------- steps
def need_boot0(b) -> None:
    v = b.rd(0)
    if v != BOOT0:
        raise StepFail("PMC_BOOT_0 = %08x after the write" % v)


def need_agree(b, regs) -> None:
    for r in regs:
        off = agree(b, r)
        if off:
            raise StepFail("%06x: unicast copies differ from the broadcast: %s" % (r, off))


def verify_problems(b, snap, stage):
    """(problems, notes, lines): CONFIG0..4, MR1..3 and TIMING*_GEN on the broadcast and the 16 unicast copies against `stage`."""
    sr = snap["regs"]
    exp = model(sr, stage)
    gen_uni_ok = all(snap["uni"].get(g) and all(u == sr[g] for u in snap["uni"][g]) for g in GEN)
    bad, lines, act = [], [], {}
    state_regs = SD_REGS if stage == "sd" else STATE_REGS             # sd: the 13 registers of ROWS_SD
    for reg in state_regs + GEN:
        bc = b.rd(reg)
        act[reg] = bc
        row = [b.rd(unicast(reg, i)) for i in range(NFBPA)]
        exact = reg in state_regs
        flag = "  <-- expected %08x" % exp[reg] if exact and bc != exp[reg] else ""
        lines.append("  %06x = %08x%s" % (reg, bc, flag))
        if exact and bc != exp[reg]:
            bad.append("%06x is %08x, expected %08x" % (reg, bc, exp[reg]))
        if any(u != bc for u in row) and (reg not in GEN or gen_uni_ok):
            bad.append("%06x unicast differ from broadcast %08x: %s" % (reg, bc, " ".join(hx(u) for u in row)))
    gb, notes = gen_problems(act, {g: sr[g] for g in GEN}, exp, stage)
    bad += gb
    if stage == "s4" and act[G1] != GEN1_AFTER_S4:
        bad.append("TIMING1_GEN is %08x, expected %08x" % (act[G1], GEN1_AFTER_S4))
    if stage == "sd":                                                 # the PG500's live TIMING*_GEN (oneshot-1309-plan.md 3)
        if (act[G0], act[G1]) != GEN_SD:
            bad.append("TIMING0/1_GEN are %08x/%08x, expected %08x/%08x" % (act[G0], act[G1], GEN_SD[0], GEN_SD[1]))
        if act[G2] not in GEN2_SD:
            bad.append("TIMING2_GEN is %08x, expected %08x or %08x" % (act[G2], GEN2_SD[0], GEN2_SD[1]))
    return bad, notes, lines


def need_prev(b, snap, stage) -> None:
    prev = PREV[stage]
    bad, _, _ = verify_problems(b, snap, prev)
    if bad:
        raise StepFail("the state is not the one after %s, nothing written: %s" % (prev, "; ".join(bad[:3])))


def need_value(b, reg, want, what) -> int:
    cur = b.rd(reg)
    if cur != want:
        raise StepFail("%06x is %08x, expected %08x (%s)" % (reg, cur, want, what))
    return cur


def write_row(b, row, dry) -> None:
    reg, before, after = row
    cur = need_value(b, reg, before, "the row's value before the write")
    if dry:
        print("  (dry run) %06x %08x -> %08x" % (reg, cur, after))
        return
    write_checked(b, reg, after)             # writes once (through the guard), reads PMC_BOOT_0, broadcast + 16 unicast back
    need_boot0(b)


def gen_line(b) -> str:
    return " ".join("%06x=%08x" % (g, b.rd(g)) for g in GEN)


def step_s1(b, snap, dry, **kw):
    need_prev(b, snap, "s1")
    for row in ROWS["s1"]:
        write_row(b, row, dry)
    print("GEN after: " + gen_line(b))


def step_s2(b, snap, dry, repeat=1, interval_ms=0, **kw):
    if not 1 <= repeat <= MAX_REPEAT:
        raise StepFail("--repeat %d is outside 1..%d" % (repeat, MAX_REPEAT))
    need_prev(b, snap, "s2")
    for n in range(repeat):
        for row in ROWS["s2"]:
            write_row(b, row, dry)
        if interval_ms and n + 1 < repeat and not dry:
            time.sleep(interval_ms / 1000.0)
    print("s2: %d round(s) of MR3, MR1, MR2 written" % repeat)
    print("GEN after: " + gen_line(b))


def step_s3(b, snap, dry, **kw):
    need_prev(b, snap, "s3")
    (c2, mr1, mr3) = ROWS["s3"]
    write_row(b, c2, dry)
    if not dry:
        g = b.rd(G1)
        tw2p = (g >> 24) & 0x7F
        print("TIMING1_GEN after CONFIG2: %08x (tW2P %d, expected %d)" % (g, tw2p, TW2P_AFTER_S3))
        if tw2p != TW2P_AFTER_S3:
            raise StepFail("tW2P is %d after CONFIG2, expected %d: MR1 and MR3 not written" % (tw2p, TW2P_AFTER_S3))
    write_row(b, mr1, dry)
    write_row(b, mr3, dry)
    print("GEN after: " + gen_line(b))


def rt_enter() -> None:
    """SCHED_FIFO RT_PRIO for this process, only around the two S4 writes (the rest of the run, and every helper process, stays normal)."""
    try:
        os.sched_setscheduler(0, os.SCHED_FIFO, os.sched_param(RT_PRIO))
    except (AttributeError, OSError) as e:
        raise StepFail("cannot set SCHED_FIFO %d (%s): nothing written" % (RT_PRIO, e))


def rt_leave() -> None:
    try:
        os.sched_setscheduler(0, os.SCHED_OTHER, os.sched_param(0))
    except (AttributeError, OSError) as e:
        print("WARNING: could not go back to SCHED_OTHER: %s" % e)


RT_HOOKS = [rt_enter, rt_leave]                  # [enter, leave]; the selftest and --fake replace them


def step_s4(b, snap, dry, **kw):
    need_prev(b, snap, "s4")
    (c1, mr2) = ROWS["s4"]
    for reg, _, after in (c1, mr2):                                   # both values vetted before the first write
        check_write(reg, after)
    need_value(b, c1[0], c1[1], "CONFIG1 before s4")
    need_value(b, mr2[0], mr2[1], "MR2 before s4")
    need_agree(b, (c1[0], mr2[0]))
    g_old = b.rd(G1)
    if dry:
        print("  (dry run) %06x %08x -> %08x, GEN read once, then %06x %08x -> %08x" % (c1[0], c1[1], c1[2], mr2[0], mr2[1], mr2[2]))
        return
    need_boot0(b)
    RT_HOOKS[0]()                                                     # real-time priority for the two writes only; cannot -> nothing written
    try:
        b.raw_wr(c1[0], c1[2])
        g_new = b.rd(G1)                                              # the only reads between the two writes: TIMING1_GEN, at most S4_GEN_READS
        reads = 1
        while (g_new & 0xFF) == (g_old & 0xFF) and reads < S4_GEN_READS:
            g_new = b.rd(G1)
            reads += 1
        if (g_new & 0xFF) == (g_old & 0xFF):
            raise StepFail("tR2W did not change after CONFIG1 (%08x -> %08x, %d reads): MR2 NOT written, CONFIG1 is now CL 25 with MR2 RL 21"
                           % (g_old, g_new, reads))
        b.raw_wr(mr2[0], mr2[2])
    finally:
        RT_HOOKS[1]()                                                 # back to SCHED_OTHER, also after an exception
    need_boot0(b)
    g1, g2 = b.rd(c1[0]), b.rd(mr2[0])
    off = agree(b, c1[0]) + agree(b, mr2[0])
    print("  %06x %08x -> %08x (read back %08x)   %06x %08x -> %08x (read back %08x)%s"
          % (c1[0], c1[1], c1[2], g1, mr2[0], mr2[1], mr2[2], g2, "  UNICAST DIFFER %s" % off if off else ""))
    if g1 != c1[2] or g2 != mr2[2] or off:
        raise StepFail("S4 pair did not take on every partition (CONFIG1 %08x MR2 %08x)" % (g1, g2))
    print("GEN after: " + gen_line(b))


def step_s5b(b, snap, dry, **kw):
    need_prev(b, snap, "s5b")
    write_row(b, ROWS["s5b"][0], dry)
    print("GEN after: " + gen_line(b))


def step_s5b_back(b, snap, dry, **kw):
    need_prev(b, snap, "s5b-back")
    write_row(b, ROWS["s5b-back"][0], dry)
    print("GEN after: " + gen_line(b))


# ---------------------------------------------------------------------------------------------- pgcheck / apply sd (oneshot-1309-plan.md 5.1)
def pg_problems(b) -> list:
    """The 13 registers of ROWS_SD on the PG500-216 (broadcast and the 16 unicast copies) must be the sd values (its column 8)."""
    bad = []
    for reg, _, want in ROWS_SD:
        try:
            bc = b.rd(reg)
            row = [b.rd(unicast(reg, i)) for i in range(NFBPA)]
        except SystemExit as e:
            bad.append("%06x unreadable on the PG500: %s" % (reg, e.code))
            continue
        if bc != want:
            bad.append("%06x is %08x on the PG500, expected %08x" % (reg, bc, want))
        if any(u != bc for u in row):
            bad.append("%06x: PG500 unicast copies differ from the broadcast %08x: %s" % (reg, bc, " ".join(hx(u) for u in row)))
    try:
        if b.rd(0) != BOOT0:
            bad.append("PMC_BOOT_0 of the PG500 is not a GV100")
    except SystemExit as e:
        bad.append("PMC_BOOT_0 of the PG500 unreadable: %s" % e.code)
    return bad


def cmd_pgcheck(ctx) -> None:
    pci = ctx.env.pci_id(PG_BDF)
    if pci != PG_PCI_ID:
        raise Precondition("%s is %s, not the PG500-216 %s" % (PG_BDF, pci, PG_PCI_ID))
    if ctx.pg_bar is None:
        raise Precondition("no PG500 reader")
    bad = pg_problems(ctx.pg_bar())
    if bad:
        raise StepFail("; ".join(bad[:3]) + ("; ... %d problems" % len(bad) if len(bad) > 3 else ""))
    print("pgcheck: the 13 sd registers of %s are the PG500-216 column 8 (broadcast and 16 unicast)" % PG_BDF)


def pids_strict(text: str):
    """The PIDS report for apply sd: [] only for `Processes : None` without any `Process ID` line, the ids when there are some, None for anything
    else (unknown output is not an empty list)."""
    ids = re.findall(r"Process ID\s*:\s*(\d+)", text)
    if ids:
        return [int(x) for x in ids]
    if re.search(r"^\s*Processes\s*:\s*None\s*$", text, re.M) and "Process ID" not in text:
        return []
    return None


UVM_DEV = "/dev/nvidia-uvm"


def v100_minor(read=lambda p: open(p).read()) -> int:
    """The device minor of the V100 (BDF) from /proc/driver/nvidia/gpus/<bdf>/information ("Device Minor: n"); no NVML needed.  Unreadable -> Refused."""
    path = "/proc/driver/nvidia/gpus/%s/information" % BDF.lower()
    try:
        m = re.search(r"Device Minor:\s*(\d+)", read(path))
    except OSError as e:
        raise Refused("cannot read %s to find the V100's /dev/nvidia<n>: %s" % (path, e))
    if not m:
        raise Refused("no 'Device Minor' in %s" % path)
    return int(m.group(1))


def scan_uvm(listdir=os.listdir, readlink=os.readlink) -> list:
    return scan_devs((UVM_DEV,), listdir, readlink)


def scan_devs(devs, listdir=os.listdir, readlink=os.readlink) -> list:
    """Pids that hold one of `devs` open (each pid once)."""
    out = []
    for _, pid in scan_dev_holders(devs, listdir, readlink):
        if pid not in out:
            out.append(pid)
    return out


def read_comm(pid, read=lambda p: open(p, encoding="utf-8", errors="replace").read()):
    """/proc/<pid>/comm without the newline; None when it cannot be read (the process is gone, or no permission)."""
    try:
        return read("/proc/%d/comm" % pid).rstrip("\n")
    except OSError:
        return None


def scan_dev_holders(devs, listdir=os.listdir, readlink=os.readlink) -> list:
    """(device, pid) of every process that holds one of `devs` open (every /proc/<pid>/fd link; a pair once).  An unreadable /proc or fd table of a live process is
    a Refused (unknown is not 'nobody'); a process or fd that vanishes while it is scanned is not a hit."""
    try:
        pids = [p for p in listdir("/proc") if p.isdigit()]
    except OSError as e:
        raise Refused("cannot list /proc to look for users of %s: %s" % (UVM_DEV, e))
    hits = []
    for p in pids:
        d = "/proc/%s/fd" % p
        try:
            fds = listdir(d)
        except (FileNotFoundError, ProcessLookupError):
            continue
        except OSError as e:
            raise Refused("cannot read %s to look for users of %s: %s" % (d, UVM_DEV, e))
        for fd in fds:
            try:
                target = readlink("%s/%s" % (d, fd))
            except (FileNotFoundError, ProcessLookupError):
                continue
            except OSError as e:
                raise Refused("cannot read %s/%s to look for users of %s: %s" % (d, fd, UVM_DEV, e))
            if target in devs and (target, int(p)) not in hits:
                hits.append((target, int(p)))
    return hits


def progress_lines(path, texts) -> None:
    """Append lines to the progress file with one flush and one fsync: a host hang must leave the step that was about to run on disk."""
    if not path:
        return
    with open(path, "a") as fh:
        fh.write("".join(t + "\n" for t in texts))
        fh.flush()
        os.fsync(fh.fileno())


def progress_line(path, text: str) -> None:
    progress_lines(path, [text])


def do_sync() -> None:
    os.sync()


def busy_wait(seconds: float) -> None:
    """Wait at least `seconds` on time.perf_counter (a sleep's granularity is far above 20 us)."""
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        pass


def block_signals():
    return signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGTERM, signal.SIGINT, signal.SIGHUP})


def restore_signals(old) -> None:
    signal.pthread_sigmask(signal.SIG_SETMASK, old)


SYNC_HOOKS = [do_sync]                     # the selftest and --fake replace these hooks
WAIT_HOOKS = [busy_wait]
SIGMASK_HOOKS = [block_signals, restore_signals]       # [block -> old mask, restore(old)]


def wr_rb(b, reg: int, val: int, note, mask: int = 0xFFFFFFFF) -> None:
    """One guarded write of the sd window (the guard checks it on entry; PMC_BOOT_0 is read around it by the bar), read back from the broadcast
    (only the bits of `mask` are compared: bit 0 for SELF_REF).  `note` collects the output; nothing is printed inside the window."""
    b.wr(reg, val)
    got = b.rd(reg)
    note("  %06x <- %08x (read back %08x)" % (reg, val, got))
    if (got ^ val) & mask:
        raise StepFail("%06x read back %08x after writing %08x" % (reg, got, val))


def sd_gen_ok(g0: int, g1: int, g2: int) -> bool:
    return (g0, g1) == GEN_SD and g2 in GEN2_SD


def pll_cfg_words(b) -> tuple:
    """The 16 unicast PLL CFG words (0x903c90 + i * 0x4000): recorded in step a, compared after step h (the Xid-62 condition of the third-party tool)."""
    return tuple(b.rd(a) for a in PLL_CFG)


def sd_preconditions(ctx, b, snap, pg) -> tuple:
    """Step a, after check_env: the snapshot and the card agree on the 13 registers (and they are the V100 values), 0x9a031c bit 0 = 0, 0x9a0590 =
    0x00000d07, the PG500 column, no process in the PIDS report and none with /dev/nvidia-uvm open (C2); the 16 PLL CFG words are recorded (and returned);
    then sync (C3)."""
    for reg, before, _ in ROWS_SD:
        cur = need_value(b, reg, before, "the V100 value of the sd table")
        if snap["regs"].get(reg) != cur:
            raise StepFail("%06x: the snapshot has %s but the card %08x" % (reg, hx(snap["regs"].get(reg)), cur))
    need_agree(b, SD_REGS)
    need_prev(b, snap, "sd")                                          # CONFIG0..4, MR1..3 and TIMING*_GEN as the snapshot (s0)
    sr = b.rd(SELF_REF)
    if sr & 1:
        raise StepFail("%06x is %08x: SELF_REF bit 0 must be 0" % (SELF_REF, sr))
    need_value(b, ALERT, ALERT_IDLE, "ALERT register must be idle")
    if pg is None:
        raise Precondition("no PG500 reader")
    if ctx.env.pci_id(PG_BDF) != PG_PCI_ID:
        raise Precondition("%s is %s, not the PG500-216 %s" % (PG_BDF, ctx.env.pci_id(PG_BDF), PG_PCI_ID))
    bad = pg_problems(pg())
    if bad:
        raise StepFail("PG500 check: " + "; ".join(bad[:3]))
    ids = pids_strict(ctx.env.pids_report())
    if ids is None:
        raise Refused("the PIDS report of the V100 is not understood: nothing written")
    if ids:
        raise Refused("process(es) in the PIDS report of the V100: %s" % " ".join(map(str, ids))[:80])
    holders = ctx.env.uvm_openers()
    if holders:
        raise Refused("process(es) with %s open: %s" % (UVM_DEV, " ".join(map(str, holders))[:80]))
    pll = pll_cfg_words(b)
    SYNC_HOOKS[0]()
    return pll


def sd_recover(b, note, rows_back: bool, sr: bool = True) -> list:
    """The way out of the window after a failure: with rows_back (SELF_REF may still be 1) the 10 controller rows go back to the V100 values in
    reverse order; then, when SELF_REF <- 1 was written (sr), SELF_REF <- 0 (read back once, bit 0; written once more when it is not 0); then ALERT
    idle.  Every write is one posted write through the guard, nothing is read before it, and each is tried even when an earlier one raised.
    Returns the list of failures."""
    errs = []

    def raw(reg, val):
        try:
            b.raw_wr(reg, val)
        except BaseException as e:                                    # a dead bus (SystemExit) must not stop the next write
            errs.append("%06x <- %08x failed: %s: %s" % (reg, val, type(e).__name__, e))
            return False
        return True

    def back(reg):
        try:
            return b.rd(reg)
        except BaseException as e:
            errs.append("%06x read back failed: %s: %s" % (reg, type(e).__name__, e))
            return None
    if rows_back:
        for reg, before, _ in reversed(SD_CTRL):
            raw(reg, before)
    if sr:
        raw(SELF_REF, 0)
        got = back(SELF_REF)
        note("RECOVERY %06x <- 00000000, read back %s" % (SELF_REF, hx(got)))
        if got is None or got & 1:
            raw(SELF_REF, 0)
            note("RECOVERY %06x <- 00000000 again, read back %s" % (SELF_REF, hx(back(SELF_REF))))
    raw(ALERT, ALERT_IDLE)
    note("RECOVERY %06x <- %08x, read back %s" % (ALERT, ALERT_IDLE, hx(back(ALERT))))
    return errs


class GenMismatch(Exception):
    pass


class SdRefused(Exception):
    """A failure in step c, d or e: the abort path was taken (rows back, SELF_REF 0, ALERT idle, no MR).  why = gen | canary | readback | unicast |
    guard | error; flag = REBOOT_NOT_NEEDED only when the 10 rows read back as the V100 values and every recovery write went through."""

    def __init__(self, why, flag, detail, letter):
        Exception.__init__(self, "%s %s" % (why, detail))
        self.why, self.flag, self.detail, self.letter = why, flag, detail, letter


def refuse_why(e) -> str:
    text = str(e)
    if isinstance(e, GenMismatch):
        return "gen"
    if isinstance(e, Refused):
        return "guard"
    if "PMC_BOOT_0" in text:
        return "canary"
    if "read back" in text:
        return "readback"
    if "unicast" in text:
        return "unicast"
    return "error"


def sd_abort(b, note, late, st: dict, e) -> tuple:
    """The abort path for a failure in c..e: the recovery of sd_recover, then the 10 rows and TIMING*_GEN are read (record); REBOOT_NOT_NEEDED only if
    all 10 rows read back as the V100 values.  Afterwards the generic recovery of cmd_apply_sd must not run again (st["h"])."""
    errs = sd_recover(b, note, st["d"], st["c"])
    st["h"] = True
    for line in errs:
        note("RECOVERY FAILED " + line)
    if st["c"]:
        late("f", "self-refresh exit (abort): 0x9a031c <- 0", False)
    late("h", "ALERT off (abort): 0x9a0590 <- 0x00000d07, no MR written", False)
    same = True
    for reg, before, _ in SD_CTRL:
        try:
            got = b.rd(reg)
        except BaseException:
            got = None
        if got != before:
            same = False
            note("ABORT row %06x reads %s, the V100 value is %08x" % (reg, hx(got), before))
    note("ABORT the 10 controller rows read back as the V100 values: %s" % ("yes" if same else "NO"))
    for reg, ok_ in ((SELF_REF, lambda v: not v & 1), (ALERT, lambda v: v == ALERT_IDLE)):
        try:
            got = b.rd(reg)
        except BaseException:
            got = None
        if got is None or not ok_(got):
            same = False
            note("ABORT %06x reads %s after the way out" % (reg, hx(got)))
    try:
        note("ABORT TIMING0..2_GEN: " + " ".join("%08x" % b.rd(g) for g in GEN))
    except BaseException as x:                                        # record only
        note("ABORT GEN read failed: %s: %s" % (type(x).__name__, x))
    return refuse_why(e), "REBOOT_NOT_NEEDED" if same and not errs else "REBOOT_NEEDED"


def sd_window_steps(b, prog, late, note, st: dict) -> None:
    """Steps b..h.  prog(letter, what) appends and fsyncs the progress line right before the step (b..e); late(letter, what) keeps f, g and h with a
    time stamp and writes them after h (no fsync between f and h); st records what started.  A failure in c, d or e takes the abort path (SdRefused)."""
    prog("b", "ALERT on: 0x9a0590 <- 0x80000d07")
    st["b"] = True                                                    # from here on an exception runs sd_recover
    cur = b.rd(ALERT)
    if cur != ALERT_IDLE:
        raise StepFail("%06x is %08x, expected %08x" % (ALERT, cur, ALERT_IDLE))
    wr_rb(b, ALERT, cur | 0x80000000, note)
    letter = "c"
    try:
        prog("c", "self-refresh entry: 0x9a031c <- 1, 5 ms, PMC_BOOT_0")
        st["c"] = True                                                # SELF_REF <- 1 is about to be written: the way out writes SELF_REF <- 0
        wr_rb(b, SELF_REF, 1, note, 1)
        time.sleep(SD_SR_SLEEP)
        need_boot0(b)
        letter = "d"
        prog("d", "the 10 controller rows (broadcast, then 16 unicast agree)")
        st["d"] = st["dg"] = True                                     # step d, e, f or g started: the card needs a reboot after a failure
        for reg, _, after in SD_CTRL:
            wr_rb(b, reg, after, note)
        need_agree(b, SD_CTRL_REGS)
        letter = "e"
        prog("e", "TIMING0..2_GEN must follow (up to %d rounds)" % SD_GEN_READS)
        seen = None
        for _ in range(SD_GEN_READS):
            seen = tuple(b.rd(g) for g in GEN)
            if sd_gen_ok(*seen):
                break
        else:
            raise GenMismatch("GEN did not follow the CONFIG writes: %s (expected %08x %08x %08x or %08x)"
                              % (" ".join("%08x" % v for v in seen), GEN_SD[0], GEN_SD[1], GEN2_SD[0], GEN2_SD[1]))
    except BaseException as e:
        why, flag = sd_abort(b, note, late, st, e)
        raise SdRefused(why, flag, "%s: %s" % (type(e).__name__, " ".join(str(e).split())), letter)
    note("GEN after the rows: " + " ".join("%08x" % v for v in seen))
    late("f", "self-refresh exit 0x9a031c <- 0, then a %d us busy wait" % round(SD_TXS_WAIT * 1e6))
    wr_rb(b, SELF_REF, 0, note, 1)
    st["f_done"] = True
    WAIT_HOOKS[0](SD_TXS_WAIT)                                        # tXS and the refreshes right after the exit
    late("g", "MR2, MR1, MR3: three posted writes, read back after the last")
    mr = [row for reg in SD_MR_ORDER for row in SD_MR if row[0] == reg]
    st["g"] = True
    for reg, _, after in mr:
        b.raw_wr(reg, after)                                          # no read between the MRS writes
    need_boot0(b)
    for reg, _, after in mr:
        got = b.rd(reg)
        note("  %06x <- %08x (read back %08x)" % (reg, after, got))
        if got != after:
            raise StepFail("%06x read back %08x after writing %08x" % (reg, got, after))
    need_agree(b, [reg for reg, _, _ in mr])
    late("h", "ALERT off: 0x9a0590 <- 0x00000d07")
    wr_rb(b, ALERT, ALERT_IDLE, note)
    st["h"] = True


def cmd_apply_sd(ctx) -> tuple:
    """apply sd.  Returns ("ok", None), or ("refused", why) when the abort path was taken (a failure in c..e: the rows are back at the V100 values when
    REBOOT_NOT_NEEDED is printed, no MR was written); any other failure raises."""
    if ctx.allow_pids:
        raise Refused("apply sd takes no --allow-pid: no process may be on the V100 (plan 2b C2)")
    if ctx.ndiv != 82:
        raise Refused("apply sd runs at the held clock only: --ndiv 82 (metered 1107.0)")
    if not ctx.dry and not ctx.progress:
        raise Refused("apply sd needs --progress <file> (the log a hang leaves behind)")
    state = {"letter": "a"}

    def prog(letter, what):
        state["letter"] = letter
        if not ctx.dry:
            progress_line(ctx.progress, "SD %s %s" % (letter, what))
    prog("a", "preconditions: environment, snapshot = card (13 registers), SELF_REF 0, ALERT idle, PG500 column, PIDS, no /dev/nvidia-uvm user, PLL CFG, sync")
    check_env(ctx.env, (), ctx.ndiv)
    b = open_bar(ctx, not ctx.dry)
    snap = load_snapshot(ctx.snap_path, ctx.env)
    pll0 = sd_preconditions(ctx, b, snap, ctx.pg_bar)
    with sd_window():                                                 # every value of the window vetted before the first write
        for reg, val in [(SELF_REF, 1), (SELF_REF, 0), (ALERT, ALERT_SET), (ALERT, ALERT_IDLE)] + \
                [(r, a) for r, _, a in ROWS_SD] + [(r, bf) for r, bf, _ in SD_CTRL]:
            check_write(reg, val)
    if ctx.dry:
        for reg, before, after in ROWS_SD:
            print("  (dry run) %06x %08x -> %08x" % (reg, before, after))
        return ("ok", None)
    st = {"b": False, "c": False, "d": False, "dg": False, "f_done": False, "g": False, "h": False, "late": [], "out": []}

    def note(text):
        st["out"].append(text)

    def late(letter, what, track=True):
        if track:
            state["letter"] = letter
        st["late"].append((letter, what, time.perf_counter()))

    def flush_out():
        out, st["out"][:] = list(st["out"]), []
        for ln in out:
            print(ln)

    def flush_late():
        if not st["late"]:
            return
        t0 = st["late"][0][2]
        lines = ["SD %s %s [+%d us]" % (lt, what, round((t - t0) * 1e6)) for lt, what, t in st["late"]]
        st["late"][:] = []
        try:
            progress_lines(ctx.progress, lines)
        except OSError as e:                                          # the card is already out of the window: a warning, not a verdict
            print("WARNING: the progress lines after step h could not be written: %s" % e)
    RT_HOOKS[0]()                                                     # SCHED_FIFO from b to h; cannot -> nothing written
    try:
        old_mask = SIGMASK_HOOKS[0]()                                 # SIGTERM / SIGINT / SIGHUP wait until the window is closed
        try:
            with sd_window():
                try:
                    sd_window_steps(b, prog, late, note, st)
                    state["letter"] = "pll-cfg"
                    now = pll_cfg_words(b)                            # unchanged: no second PLL switch is implied (the Xid-62 condition of the third-party tool)
                    if now != pll0:
                        raise StepFail("the PLL CFG words changed during the window: %s -> %s" % (" ".join(hx(v) for v in pll0), " ".join(hx(v) for v in now)))
                    late("pll-cfg", "the 16 PLL CFG words are unchanged")
                    late("result", "OK")
                    return ("ok", None)
                except SdRefused as r:
                    late("result", "REFUSED %s %s" % (r.why, r.flag), False)
                    flush_out()
                    print("SD_REFUSED %s %s: %s %s" % (r.why, r.letter, r.detail, r.flag))
                    return ("refused", r.why)
                except BaseException as e:
                    reboot = "REBOOT_NEEDED" if st["dg"] else "REBOOT_NOT_NEEDED"
                    if st["b"] and not st["h"]:
                        rows_back = st["d"] and not st["f_done"]      # SELF_REF may still be 1 (a failure in f): the rows go back first
                        for line in sd_recover(b, note, rows_back, st["c"] and not st["f_done"]):
                            note("RECOVERY FAILED " + line)
                    late("result", "FAIL %s %s" % (state["letter"], reboot), False)
                    flush_out()
                    print("STEP_FAIL sd %s: %s: %s %s" % (state["letter"], type(e).__name__, " ".join(str(e).split()), reboot))
                    raise
        finally:
            flush_out()
            flush_late()
            SIGMASK_HOOKS[1](old_mask)
    finally:
        RT_HOOKS[1]()


# ---------------------------------------------------------------------------------------------- kstep (SCRIPT-SPEC-K.md draft 2)
class RmHung(Exception):
    """nvidia-smi did not return within its limit (a process in D state cannot be killed: it is never waited for)."""


def run_nsmi(cmd, limit: float = K_NSMI_LIMIT, poll: float = 0.5, popen=None, clock=time.monotonic, sleep=time.sleep):
    """Run nvidia-smi (or another command) with a limit: Popen, poll() every `poll` s, at the limit send kill and raise RmHung WITHOUT wait() (a process in D
    state does not die; waiting for it would hang this process as well).  Output goes to a temporary file (no pipe to fill).  Returns (rc, stripped output)."""
    import tempfile
    popen = popen or subprocess.Popen
    with tempfile.TemporaryFile("w+") as fh:
        try:
            p = popen(cmd, stdout=fh, stderr=subprocess.STDOUT, text=True)
        except OSError as e:
            return 127, "%s: %s" % (cmd[0], e)
        end = clock() + limit
        while True:
            rc = p.poll()
            if rc is not None:
                break
            if clock() >= end:
                try:
                    p.kill()
                except OSError:
                    pass
                raise RmHung("%s did not return within %g s (kill sent, not waited for)" % (cmd[0], limit))
            sleep(poll)
        fh.seek(0)
        return rc, fh.read().strip()


def k_variants(hand: str) -> tuple:
    """The hands a window is built from: (hand,) or the variants of `krw:<variant>,<variant>,...`.  Anything else is a usage error (SystemExit("usage")).
    krw takes: k4 | k4r,k4m first; then one of k5 / k5a / k5x (optional); then k6 (optional, only after one of them).  The q and p hands are single hands: never in a krw."""
    if hand in K_HANDS or hand in K_QHANDS or hand in K_PHANDS:
        return (hand,)
    if not hand.startswith("krw:"):
        raise SystemExit("usage")
    vs = tuple(hand[4:].split(","))
    first = [f for f in K_RW_FIRST if vs[:len(f)] == f]
    if not first:
        raise SystemExit("usage")
    rest = vs[len(first[0]):]
    second = bool(rest) and rest[0] in K_RW_SECOND
    if second:
        rest = rest[1:]
    if rest and not (second and rest == ("k6",)):
        raise SystemExit("usage")
    return vs


def k_before_names(hand: str) -> tuple:
    return ("boot",) if hand.startswith("krw:") else K_Q_BEFORE[hand] if hand in K_QHANDS else K_P_BEFORE[hand] if hand in K_PHANDS else K_BEFORE[hand]


def k_plan_q(hand: str) -> list:
    """The ops of a q hand (SCRIPT-SPEC-Q.md section 4), built from the tables of k3 / k4 / k5 (K3_MR, K4_CTRL, K4_MR, K5_POST).  New ops: ("encl_on",) ("refr_off",)
    ("encl_off",) ("post", rows, "defer") (the posted writes, PMC_BOOT_0, no read back and no agree) ("check", rows) (the read back and agree of that group, after
    encl_off).  Nothing that reads many words sits between refr_off and the REFR write of encl_off."""
    T, t = ("wait", K_EXIT_WAIT), ("wait", K_Q_WAIT)
    on, off = ("alert_on",), ("alert_off",)
    encl_on, encl_off, refr_off = ("encl_on",), ("encl_off",), ("refr_off",)
    sr_in, sr_out = ("sr_enter",), ("sr_exit",)
    if hand == "k2q":
        return [on, encl_on, sr_in, sr_out, T, encl_off, off]
    if hand == "k2qr":                                                # k3q without the MR group: the same waits, no post, no check
        return [on, encl_on, sr_in, sr_out, T, refr_off, t, t, encl_off, off]
    post, check = ("post", K_QPOST[hand], "defer"), ("check", K_QPOST[hand])
    if hand == "k3q2":
        return [encl_on, refr_off, t, post, t, encl_off, check]
    mid = [refr_off, t, post, t, encl_off, check]
    if hand == "k3q":
        return [on, encl_on, sr_in, sr_out, T] + mid + [off]
    if hand == "k4q":
        return [on, encl_on, sr_in, ("rows", K4_CTRL), ("gen",), sr_out, T] + mid + [off]
    return [on, encl_on, sr_in, sr_out, T] + mid + [("gen",), off]                    # k5q


def k_plan_p(hand: str) -> list:
    """The ops of a p hand (SCRIPT-SPEC-P.md section 4.3): the q enclosure with PRECHARGE and REFRESH by hand (and the auto refresh back on) right before the MR group.  New
    ops: ("prech",) (0x9a0314 <- 1) ("refc",) (0x9a0310 <- 1) ("refr_on",) (REFR <- v, then one read of REFR) ("cmd31_on",) (FBCTL <- 0x87901000) ("cmd31_off",)
    (FBCTL <- 0x07901000).  No wait between prech, refc and refr_on, none after refr_off (its read back takes longer than tRFC)."""
    T, t = ("wait", K_EXIT_WAIT), ("wait", K_Q_WAIT)
    on, off = ("alert_on",), ("alert_off",)
    encl_on, encl_off, refr_off, refr_on = ("encl_on",), ("encl_off",), ("refr_off",), ("refr_on",)
    sr_in, sr_out = ("sr_enter",), ("sr_exit",)
    prech, refc, c31on, c31off = ("prech",), ("refc",), ("cmd31_on",), ("cmd31_off",)
    if hand == "k2p":
        return [encl_on, refr_off, prech, refc, refr_on, t, encl_off]
    if hand == "k2pb":
        return [encl_on, refr_off, t, refc, t, c31on, prech, c31off, prech, refc, refr_on, t, encl_off]
    post, check = ("post", K_PPOST[hand], "defer"), ("check", K_PPOST[hand])
    if hand == "k3p":
        return [encl_on, refr_off, prech, refc, refr_on, post, t, encl_off, check]
    if hand in ("k3pb", "k0pb", "k3pb0"):                             # k0pb / k3pb0: the same sequence as k3pb, the MR group is K0_MR / K3_MR + K0_MR (K_PPOST)
        return [encl_on, refr_off, t, refc, t, c31on, prech, c31off, prech, refc, refr_on, post, t, encl_off, check]
    if hand in ("kd5pb", "kd3pb", "kd6pb", "kd7pb"):                                    # the plan of k3pb0 (the MR group in the enclosure, the group written deferred) with the GEN check after the check, as k4pb0 has it; no CONFIG row (SCRIPT-SPEC-KD2.md 2); the group is K_PPOST
        return [encl_on, refr_off, t, refc, t, c31on, prech, c31off, prech, refc, refr_on, post, t, encl_off, check, ("gen",)]
    if hand in ("k6pb", "kxpb", "kyapb", "kybpb", "kzapb", "kzbpb", "kzcpb", "kzdpb", "kzepb", "kwapb", "kwbpb", "kwcpb", "kvapb", "kvbpb", "kvcpb", "kvdpb", "kvepb", "kvfpb", "kucpb"):                                      # k4pb0 without the MR group: the CONFIG rows of K6 (crows), the check of the rows only, then the GEN check (SCRIPT-SPEC-K6pb.md 3.2; kxpb: the same plan, rows KXPB_ROWS, SCRIPT-SPEC-KX.md 3.4; kyapb / kybpb: the same plan, rows KYAPB_ROWS / KYBPB_ROWS, SCRIPT-SPEC-KY.md 2; kzapb .. kzepb: the same plan, rows KZAPB_ROWS .. KZEPB_ROWS, SCRIPT-SPEC-KZ.md 1; kwapb / kwbpb / kwcpb: the same plan, rows KWAPB_ROWS / KWBPB_ROWS / KWCPB_ROWS, SCRIPT-SPEC-KW.md 2; kvapb .. kvfpb: the same plan, rows KVAPB_ROWS .. KVFPB_ROWS, SCRIPT-SPEC-KV.md 2; kucpb: the same plan, rows KUCPB_ROWS, SCRIPT-SPEC-KU.md 2)
        rows = {"k6pb": K6PB_ROWS, "kxpb": KXPB_ROWS, "kyapb": KYAPB_ROWS, "kybpb": KYBPB_ROWS, "kzapb": KZAPB_ROWS, "kzbpb": KZBPB_ROWS, "kzcpb": KZCPB_ROWS, "kzdpb": KZDPB_ROWS, "kzepb": KZEPB_ROWS, "kwapb": KWAPB_ROWS, "kwbpb": KWBPB_ROWS, "kwcpb": KWCPB_ROWS, "kvapb": KVAPB_ROWS, "kvbpb": KVBPB_ROWS, "kvcpb": KVCPB_ROWS, "kvdpb": KVDPB_ROWS, "kvepb": KVEPB_ROWS, "kvfpb": KVFPB_ROWS, "kucpb": KUCPB_ROWS}[hand]
        return [encl_on, refr_off, t, refc, t, c31on, prech, c31off, ("crows", rows), prech, refc, refr_on, t, encl_off, ("check", rows), ("gen",)]
    if hand in ("k4pb0", "k5pb0"):                                    # k3pb0 with the CONFIG rows (crows) between FBCTL bit 31 off and the second PRECH, and the GEN check after the check
        rows = K4_CTRL if hand == "k4pb0" else K5PB0_ROWS
        return [encl_on, refr_off, t, refc, t, c31on, prech, c31off, ("crows", rows), prech, refc, refr_on, post, t, encl_off, ("check", rows + K_PPOST[hand]), ("gen",)]
    if hand == "k6all":                                               # the plan of k4pb0 with all ten CONFIG rows (K6ALL_ROWS) and the MR group K6ALL_POST: boot -> the k6 state in one window
        return [encl_on, refr_off, t, refc, t, c31on, prech, c31off, ("crows", K6ALL_ROWS), prech, refc, refr_on, post, t, encl_off, ("check", K6ALL_ROWS + K_PPOST[hand]), ("gen",)]
    mid =[refr_off, prech, refc, refr_on, post, t, encl_off, check]
    if hand == "k4p":
        return [on, encl_on, sr_in, ("rows", K4_CTRL), ("gen",), sr_out, T] + mid + [off]
    return [on, encl_on, sr_in, sr_out, T] + mid + [("gen",), off]                    # k5p


def k_plan(hand: str) -> list:
    """The ops of a window, in order, built only from the fixed tables (K_DEF).  ("alert_on",) ("hold",) ("sr_enter",) ("rows", rows) ("gen",) ("sr_exit",)
    ("wait", seconds) ("post", rows) ("alert_off",).  Rows are (register, value).  A krw window sums the rows in self-refresh of its variants (in order), waits
    2 us when k5a is among them (else 20 us), and then writes the post-exit group of each variant in order (each group posted, read back after the group);
    TIMING*_GEN is checked after the rows in self-refresh and, when a post group holds CONFIG1, once at the end.  The q hands: k_plan_q."""
    vs = k_variants(hand)
    if hand in K_QHANDS:
        return k_plan_q(hand)
    if hand in K_PHANDS:
        return k_plan_p(hand)
    on, off = ("alert_on",), ("alert_off",)
    if vs == ("k1",):
        return [on, ("hold",), off]
    rows = tuple(r for v in vs for r in K_DEF[v][0])
    wait = min(K_DEF[v][1] for v in vs)                              # 2 us when k5a is among them, else 20 us
    groups = [g for v in vs for g in K_DEF[v][2]]
    ops = [] if vs == ("k2n",) else [on]
    ops.append(("sr_enter",))
    if rows:
        ops += [("rows", rows), ("gen",)]
    ops += [("sr_exit",), ("wait", wait)]
    ops += [("post", g) for g in groups]
    if any(reg == C1 for g in groups for reg, _ in g):
        ops.append(("gen",))
    if vs != ("k2n",):
        ops.append(off)
    return ops


def k_apply_op(state: dict, op) -> None:
    """Update `state` (the 13 registers) with what the op writes."""
    if op[0] in ("rows", "crows", "post"):
        for reg, val in op[1]:
            if reg != MR0:                                           # MR0 is not one of the 13 registers: the state does not change
                state[reg] = val


def k_state_named(name: str) -> dict:
    """The 13 registers in one of the known states (K_STATE_NAMES), built from the plans of the hands that lead there (spec 2.3)."""
    if name == "boot":
        return dict(K_BOOT)
    hand, prev = {"k4r": ("k4r", "boot"), "k4": ("k4", "boot"), "k5": ("k5", "k4"), "k5x": ("k5x", "k4"), "k6": ("k6", "k5"), "k6x": ("k6", "k5x"), "kx": ("kxpb", "k4"), "kya": ("kyapb", "k4"), "kyb": ("kybpb", "k4"), "kza": ("kzapb", "k4"), "kzb": ("kzbpb", "k4"), "kzc": ("kzcpb", "k4"), "kzd": ("kzdpb", "k4"), "kze": ("kzepb", "k4"), "kwa": ("kwapb", "k4"), "kwb": ("kwbpb", "k4"), "kwc": ("kwcpb", "k4"), "kva": ("kvapb", "k4"), "kvb": ("kvbpb", "k4"), "kvc": ("kvcpb", "k4"), "kvd": ("kvdpb", "k4"), "kve": ("kvepb", "k4"), "kvf": ("kvfpb", "k4"), "kuc": ("kucpb", "k4"), "kd5": ("kd5pb", "kuc"), "kd3": ("kd3pb", "kuc"), "kd6": ("kd6pb", "kuc"), "kd7": ("kd7pb", "kuc")}[name]
    return k_state_after(hand, k_state_named(prev))


def k_state_after(hand: str, before=None) -> dict:
    """The 13 registers (SD_REGS) after `hand` (or a krw window), built from its plan like state_after builds from ROWS; `before` defaults to the first accepted state."""
    st = dict(before) if before is not None else (dict(K_BOOT) if hand.startswith("krw:") or hand in ("k1", "k2", "k2n") else k_state_named(k_before_names(hand)[0]))
    for op in k_plan(hand):
        k_apply_op(st, op)
    return st


def k_pairs(hand: str, before=None, refr=None) -> frozenset:
    """The (register, value) pairs the guard accepts inside the window of `hand` (besides SELF_REF 1 / 0 and the two ALERT values): every value the plan
    writes, and, for the rows written in self-refresh, the value the register holds just before (the abort path writes it back).  A q hand adds
    (ENCL, 0xffffffff), (ENCL, 0), (FBCTL, 0x07901000), (FBCTL, 0x07901800) and, when its plan switches the auto refresh off, (REFR, v & 0x7fffffff) and (REFR, v)
    where v = `refr` (the value read in step a; without it the REFR pairs are not there and the writes are refused).  Nothing else of the enclosure
    registers: 0x9a0218 is never accepted; a p hand adds (0x9a0314, 1) and (0x9a0310, 1), a pb hand also (FBCTL, 0x87901000)."""
    st = dict(before) if before is not None else (dict(K_BOOT) if hand.startswith("krw:") or hand in ("k1", "k2", "k2n") else k_state_named(k_before_names(hand)[0]))
    out = set()
    plan = k_plan(hand)
    for op in plan:
        if op[0] in ("rows", "crows"):                                # crows: the value before is a pair too (the abort path writes it back)
            for reg, val in op[1]:
                out.add((reg, st[reg]))
                out.add((reg, val))
                st[reg] = val
        elif op[0] == "post":
            out.update((reg, val) for reg, val in op[1])
            k_apply_op(st, op)
    if hand in K_QHANDS or hand in K_PHANDS:
        out.update(((Q_ENCL, Q_ENCL_ON), (Q_ENCL, Q_ENCL_OFF), (Q_FBCTL, Q_FBCTL_ON), (Q_FBCTL, Q_FBCTL_OFF)))
        if refr is not None and ("refr_off",) in plan:
            out.update(((Q_REFR, refr & 0x7FFFFFFF), (Q_REFR, refr)))
    if hand in K_PHANDS:                                              # a p hand: PRECHARGE and REFRESH with 1; a pb hand also FBCTL with bit 31
        out.update(((Q_PRECH, 1), (Q_REFC, 1)))
        if k_kind(hand) == "pb":
            out.add((Q_FBCTL, P_CMD_ON))
    return frozenset(out)


def k_gen_expect(state: dict, base_gen=None) -> dict:
    """TIMING0..2_GEN expected for `state` (the 13 registers), from the gen_model of the CONFIG values (mr-procedure.md 2.3)."""
    return gen_model(dict(base_gen or K_BASE_GEN), {r: K_BOOT[r] for r in WRITABLE}, {r: state[r] for r in WRITABLE})


def k_gen_ok(state: dict, seen, base_gen=None) -> bool:
    """TIMING0/1_GEN as the model says, TIMING2_GEN as the model says in the low 24 bits and 0x06 or 0x07 in the top byte (what it follows is not known: both
    are accepted in every hand and the value is recorded)."""
    exp = k_gen_expect(state, base_gen)
    g0, g1, g2 = seen
    return g0 == exp[G0] and g1 == exp[G1] and (g2 & 0xFFFFFF) == (exp[G2] & 0xFFFFFF) and (g2 >> 24) in (0x06, 0x07)


def k_verify_problems(b, snap, stage: str):
    """(problems, notes, lines) for `verify k4|k4r|k5|k5x|k6x`: the 13 registers (broadcast + 16 unicast) exactly as the known state, TIMING*_GEN as the model."""
    st = k_state_named(stage)
    bad, lines, act = [], [], {}
    for reg in SD_REGS + GEN:
        bc = b.rd(reg)
        act[reg] = bc
        row = [b.rd(unicast(reg, i)) for i in range(NFBPA)]
        exact = reg in st
        lines.append("  %06x = %08x%s" % (reg, bc, "  <-- expected %08x" % st[reg] if exact and bc != st[reg] else ""))
        if exact and bc != st[reg]:
            bad.append("%06x is %08x, expected %08x" % (reg, bc, st[reg]))
        if any(u != bc for u in row):
            bad.append("%06x unicast differ from broadcast %08x: %s" % (reg, bc, " ".join(hx(u) for u in row)))
    if not k_gen_ok(st, tuple(act[g] for g in GEN), {g: snap["regs"][g] for g in GEN}):
        bad.append("TIMING0..2_GEN are %s, expected the model of %s" % ("/".join("%08x" % act[g] for g in GEN), stage))
    return bad, [], lines


def k_check_envcheck(ctx) -> None:
    """The nvidia-smi checks were made by `envcheck` before the quiet time: its file must be OK, of this boot and at most K_ENVCHECK_MAX_AGE seconds old."""
    path = getattr(ctx, "envcheck", None)
    if not path:
        raise Precondition("kstep needs --envcheck <file> (written by `stage2.py envcheck` before the quiet time)")
    try:
        doc = json.load(open(path))
        t = float(doc["time"])
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise Precondition("the envcheck file %s is unreadable: %s" % (path, e))
    if doc.get("ok") is not True:
        raise Precondition("the envcheck file says not OK: %s" % " ".join(map(str, doc.get("problems", [])))[:100])
    if doc.get("boot_id") != ctx.env.boot_id():
        raise Precondition("the envcheck file is of another boot (%s)" % doc.get("boot_id"))
    age = time.time() - t
    if age > K_ENVCHECK_MAX_AGE or age < -5:
        raise Precondition("the envcheck file is %d s old (limit %d s)" % (age, K_ENVCHECK_MAX_AGE))


def k_preconditions(ctx, b, snap, pg, hand: str) -> tuple:
    """Step a of kstep, after check_env (no nvidia-smi) and the envcheck file: the 13 registers (broadcast and the 16 unicast copies) are exactly one known state
    (K_STATE_NAMES) and one the hand accepts before (NDIV 65: boot only); the snapshot holds the boot values; TIMING*_GEN follow the state; SELF_REF bit 0 = 0,
    ALERT = 0x00000d07, the PG500 column; nobody has /dev/nvidia-uvm or the V100's /dev/nvidia<n> open; the 16 PLL CFG words are recorded; sync.  Returns
    (name of the state before, the state, the PLL CFG words)."""
    for reg in SD_REGS:
        if snap["regs"].get(reg) != K_BOOT[reg]:
            raise StepFail("%06x: the snapshot has %s, not the boot value %08x" % (reg, hx(snap["regs"].get(reg)), K_BOOT[reg]))
    card = {reg: b.rd(reg) for reg in SD_REGS}
    uni = {reg: [b.rd(unicast(reg, i)) for i in range(NFBPA)] for reg in SD_REGS}
    hits, bc_hits = [], []
    for n in K_STATE_NAMES:
        st_n = k_state_named(n)
        if all(card[r] == v for r, v in st_n.items()):
            bc_hits.append(n)
            if all(u == v for r, v in st_n.items() for u in uni[r]):
                hits.append(n)
    if len(hits) != 1:
        if len(bc_hits) == 1:
            off = [(r, i, u) for r, v in k_state_named(bc_hits[0]).items() for i, u in enumerate(uni[r]) if u != v]
            raise Precondition("the unicast copies differ from the state after %s: %s" % (bc_hits[0], " ".join("%06x[%d]=%08x" % o for o in off[:4])))
        raise Precondition("the 13 registers are not exactly one known state (%s; matches: %s), nothing written: %s"
                           % (" ".join(K_STATE_NAMES), " ".join(hits) or "none",
                              " ".join("%06x=%08x" % (r, v) for r, v in card.items() if v != K_BOOT[r])[:100] or "= boot"))
    name = hits[0]
    allowed = ("boot",) if ctx.ndiv == 65 else k_before_names(hand)
    if name not in allowed:
        raise Precondition("the card is in the state %s; %s accepts before: %s (NDIV %d), nothing written" % (name, hand, " ".join(allowed), ctx.ndiv))
    st = k_state_named(name)
    if name == "boot":
        need_prev(b, snap, "sd")                                      # CONFIG0..4, MR1..3 and TIMING*_GEN as the snapshot (s0)
    elif not k_gen_ok(st, tuple(b.rd(g) for g in GEN), {g: snap["regs"][g] for g in GEN}):
        raise StepFail("TIMING0..2_GEN do not follow the state after %s, nothing written" % name)
    sr = b.rd(SELF_REF)
    if sr & 1:
        raise StepFail("%06x is %08x: SELF_REF bit 0 must be 0" % (SELF_REF, sr))
    need_value(b, ALERT, ALERT_IDLE, "ALERT register must be idle")
    if pg is None:
        raise Precondition("no PG500 reader")
    if ctx.env.pci_id(PG_BDF) != PG_PCI_ID:
        raise Precondition("%s is %s, not the PG500-216 %s" % (PG_BDF, ctx.env.pci_id(PG_BDF), PG_PCI_ID))
    bad = pg_problems(pg())
    if bad:
        raise StepFail("PG500 check: " + "; ".join(bad[:3]))
    holders = ctx.env.dev_openers()
    bad_h = [h for h in holders if h[0] == UVM_DEV or h[2] not in K_DEV_ALLOW]            # uvm: nobody, whatever the name; the V100's node: the allow list only
    if bad_h:
        raise Refused("process(es) with %s or the V100's /dev/nvidia<n> open (not on the allow list): %s"
                      % (UVM_DEV, " ".join("%d(%s)" % (h[1], h[2]) for h in bad_h)[:100]))
    if holders:                                                       # all on the allow list: said in the output and in the progress file before the window
        said = "; ".join("%s %d %s" % (h[0], h[1], h[2]) for h in holders)
        print("  dev holders passed (allow list %s): %s" % (" ".join(K_DEV_ALLOW), said))
        if not ctx.dry:
            progress_line(ctx.progress, "KSTEP %s a dev-holders-passed %s" % (hand, said))
    qv = k_q_preconditions(b, hand in K_PHANDS) if hand in K_QHANDS or hand in K_PHANDS else None   # a q / p hand: the five enclosure words (the only reads of them before the window); a p hand also PRECH and REFC
    k_mr0_preconditions(ctx, b, hand)
    pll = pll_cfg_words(b)
    SYNC_HOOKS[0]()
    return name, st, pll, qv


def k_mr0_preconditions(ctx, b, hand: str) -> None:
    """A hand whose post group holds MR0 (k0pb, k3pb0; SCRIPT-SPEC-M5d.md 2.4): MR0 on the broadcast and on the 16 unicast copies (the addresses of need_agree) must all read
    K0_MR's value (0x00000003), else a Precondition (nothing is written).  The values read are printed and go to the progress file, before the window."""
    if not any(reg == MR0 for reg, _ in K_PPOST.get(hand, ())):
        return
    want = K0_MR[0][1]
    bc = b.rd(MR0)
    uni = [b.rd(unicast(MR0, i)) for i in range(NFBPA)]
    text = "MR0 before: %06x=%08x (unicast %s)" % (MR0, bc, "same" if all(u == bc for u in uni) else " ".join("%08x" % u for u in uni))
    print("  " + text)
    if not ctx.dry and ctx.progress:
        progress_line(ctx.progress, "KSTEP %s a %s" % (hand, text))
    off = [i for i, u in enumerate(uni) if u != want]
    if bc != want or off:
        raise Precondition("MR0 %06x is not %08x on the broadcast and the 16 unicast copies, nothing written: %s" % (MR0, want, text))


def k_q_text(v: dict) -> str:
    s = "enclosure before: 9a0280=%08x 9a0284=%08x 9a0200=%08x 9a0210=%08x (unicast low: %s) 9a0218=%08x" % (
        v[Q_ENCL], v[Q_0284], v[Q_FBCTL], v[Q_REFR], " ".join("%04x" % x for x in v["uni_low"]), v[Q_0218])
    if "prech" in v:                                                  # a p hand: REFC and PRECH as read (the unicast copies: "same" or the 16 values)
        def uni(name):
            return "same" if all(u == v[name] for u in v["uni_" + name]) else " ".join("%08x" % u for u in v["uni_" + name])
        s += " 9a0310=%08x 9a0314=%08x (unicast 9a0310 %s, 9a0314 %s)" % (v["refc"], v["prech"], uni("refc"), uni("prech"))
    return s


def k_q_preconditions(b, p: bool = False) -> dict:
    """The q hands' extra precondition (SCRIPT-SPEC-Q.md section 3), on the broadcast and on the 16 unicast copies: ENCL = 0, 0x9a0284 = 0, FBCTL = 0x07901800,
    0x9a0218 = 0xc0000001 (all exactly), REFR: v & 0xffff0000 == 0x80000000 (the same for the 16 unicast copies; their low 16 bits may differ and are recorded).  Any other
    value is a Precondition (nothing is written).  Returns the five broadcast words by address (REFR is v, the value written back after the window) and
    "uni_low", the low 16 bits of the 16 unicast copies of REFR.  ENCL is read with rd_any (a leftover 0xffffffff is a value to report, not a bus error).
    p = a p hand (SCRIPT-SPEC-P.md section 3): REFC (0x9a0310) and PRECH (0x9a0314) are read as well, on the broadcast and the 16 unicast copies, with rd_any (b.rd would end
    in SystemExit = rc 1, not a Precondition); one with the high 12 bits 0xbad or 0xffffffff is a Precondition (the address looks unimplemented: nothing is written).
    Their values are returned as "refc" / "prech" (+ "uni_refc" / "uni_prech")."""
    def rd(reg, encl):
        return b.rd_any(reg) if encl else b.rd(reg)
    v = {r: rd(r, r == Q_ENCL) for r in Q_REGS}
    uni = {r: [rd(unicast(r, i), r == Q_ENCL) for i in range(NFBPA)] for r in Q_REGS}
    bad = []
    for reg, name, want in ((Q_ENCL, "ENCL", Q_ENCL_OFF), (Q_0284, "", 0), (Q_FBCTL, "FBCTL", Q_FBCTL_OFF), (Q_0218, "", Q_0218_VAL)):
        if v[reg] != want:
            bad.append("%s %06x is %08x, expected %08x" % (name, reg, v[reg], want))
        off = [i for i, u in enumerate(uni[reg]) if u != want]
        if off:
            bad.append("%s %06x unicast copies differ from %08x: %s" % (name, reg, want, " ".join("[%d]=%08x" % (i, uni[reg][i]) for i in off[:4])))
    if v[Q_REFR] & Q_REFR_HI_MASK != Q_REFR_HI_VAL:
        bad.append("REFR %06x is %08x: the high 16 bits must be 0x8000" % (Q_REFR, v[Q_REFR]))
    off = [i for i, u in enumerate(uni[Q_REFR]) if u & Q_REFR_HI_MASK != Q_REFR_HI_VAL]
    if off:
        bad.append("REFR %06x unicast copies with high 16 bits not 0x8000: %s" % (Q_REFR, " ".join("[%d]=%08x" % (i, uni[Q_REFR][i]) for i in off[:4])))
    v["uni_low"] = [u & 0xFFFF for u in uni[Q_REFR]]
    if p:
        for name, reg in (("refc", Q_REFC), ("prech", Q_PRECH)):
            v[name] = b.rd_any(reg)
            v["uni_" + name] = [b.rd_any(unicast(reg, i)) for i in range(NFBPA)]
            for what, x in [("", v[name])] + [("unicast [%d] " % i, u) for i, u in enumerate(v["uni_" + name])]:
                if x == 0xFFFFFFFF or x & 0xFFF00000 == 0xBAD00000:
                    bad.append("%s%06x reads %08x: not an implemented register" % (what, reg, x))
    if bad:
        raise Precondition("the enclosure registers are not as a q hand needs them, nothing written: %s (%s)" % ("; ".join(bad), k_q_text(v)))
    return v


def k_recover(b, note, rows: list, rows_back: bool, sr: bool, alert: bool, q=None) -> list:
    """The way out of a kstep window after a failure (the order of sd_recover): the rows written in self-refresh go back to the value they replaced, in reverse
    order (rows_back); SELF_REF <- 0 (read back once, bit 0; once more when it is not 0) when SELF_REF <- 1 was started and the exit is not done (sr); ALERT idle
    (alert).  MRs are never written back.  Every write is one posted write through the guard, each tried even when an earlier one raised.  Returns the failures.
    q = the st dict of a q / p hand (SCRIPT-SPEC-Q.md section 6, SCRIPT-SPEC-P.md section 6): FBCTL <- 0x07901000 when st["cmd31"] (bit 31 is on), the nesting is undone backwards, so REFR <- v comes first (when st["refr"]), then the rows and the
    self-refresh exit as above, then ENCL <- 0 and FBCTL <- 0x07901800 (when st["encl"]), each read back and noted, and ALERT idle last."""
    errs = []

    def raw(reg, val):
        try:
            b.raw_wr(reg, val)
        except BaseException as e:                                    # a dead bus (SystemExit) must not stop the next write
            errs.append("%06x <- %08x failed: %s: %s" % (reg, val, type(e).__name__, e))
            return False
        return True

    def back(reg):
        try:
            return b.rd_any(reg) if reg == Q_ENCL else b.rd(reg)      # ENCL may read 0xffffffff: that is a value (the way out only records it)
        except BaseException as e:
            errs.append("%06x read back failed: %s: %s" % (reg, type(e).__name__, e))
            return None
    if q is not None and q.get("cmd31"):                              # a pb hand with FBCTL bit 31 set: off first (PRECH / REFC are triggers: there is nothing to write back)
        raw(Q_FBCTL, Q_FBCTL_ON)
        note("RECOVERY %06x <- %08x (bit 31 off)" % (Q_FBCTL, Q_FBCTL_ON))
    if q is not None and q["refr"]:                                   # the auto refresh first: nothing else waits for it
        if raw(Q_REFR, q["refr_v"]) and q["refr_t1"] is None:
            q["refr_t1"] = time.perf_counter()                        # t_on: right after the write (the first REFR <- v that went through)
        note("RECOVERY %06x <- %08x, read back %s" % (Q_REFR, q["refr_v"], hx(back(Q_REFR))))
    if rows_back:
        for reg, prev in reversed(rows):
            raw(reg, prev)
    if sr:
        raw(SELF_REF, 0)
        got = back(SELF_REF)
        note("RECOVERY %06x <- 00000000, read back %s" % (SELF_REF, hx(got)))
        if got is None or got & 1:
            raw(SELF_REF, 0)
            note("RECOVERY %06x <- 00000000 again, read back %s" % (SELF_REF, hx(back(SELF_REF))))
    if q is not None and q["encl"]:                                   # then the enclosure, in the order of VBIOS (ENCL, then FBCTL)
        raw(Q_ENCL, Q_ENCL_OFF)
        note("RECOVERY %06x <- %08x, read back %s" % (Q_ENCL, Q_ENCL_OFF, hx(back(Q_ENCL))))
        raw(Q_FBCTL, Q_FBCTL_OFF)
        note("RECOVERY %06x <- %08x, read back %s" % (Q_FBCTL, Q_FBCTL_OFF, hx(back(Q_FBCTL))))
    if alert:
        raw(ALERT, ALERT_IDLE)
        note("RECOVERY %06x <- %08x, read back %s" % (ALERT, ALERT_IDLE, hx(back(ALERT))))
    return errs


def k_abort(b, note, late, st: dict, e, state0: dict) -> tuple:
    """A failure before the first MR (in self-refresh, or after the exit began): k_recover (rows back in reverse order, SELF_REF 0 when the exit is not done, ALERT
    idle), then the rows and SELF_REF / ALERT / TIMING*_GEN are read (record); REBOOT_NOT_NEEDED only when every row reads as before the window and SELF_REF /
    ALERT are idle and every recovery write went through.  A q hand: its REFR / ENCL / FBCTL are undone as well (k_recover), and the word REBOOT_NOT_NEEDED also needs
    ENCL = 0, FBCTL = 0x07901800 and REFR bit 31 = 1 read back."""
    errs = k_recover(b, note, st["rows"], True, st["sr"] and not st["exit_done"], st["alert"], st if st.get("q") else None)
    st["h"] = True
    for line in errs:
        note("RECOVERY FAILED " + line)
    late("abort", "way out: rows back, SELF_REF 0, ALERT idle; no MR written", False)
    same = True
    for reg in dict.fromkeys(r for r, _ in st["rows"]):
        try:
            got = b.rd(reg)
        except BaseException:
            got = None
        if got != state0[reg]:
            same = False
            note("ABORT row %06x reads %s, the value before is %08x" % (reg, hx(got), state0[reg]))
    q_ok = ((Q_ENCL, lambda v: v == Q_ENCL_OFF), (Q_FBCTL, lambda v: v == Q_FBCTL_OFF), (Q_REFR, lambda v: bool(v & Q_REFR_BIT31))) if st.get("q") else ()
    for reg, ok_ in ((SELF_REF, lambda v: not v & 1), (ALERT, lambda v: v == ALERT_IDLE)) + q_ok:
        try:
            got = b.rd_any(reg) if reg == Q_ENCL else b.rd(reg)       # ENCL: a value, whatever it is (0 is the only good one)
        except BaseException:
            got = None
        if got is None or not ok_(got):
            same = False
            note("ABORT %06x reads %s after the way out" % (reg, hx(got)))
    try:
        note("ABORT TIMING0..2_GEN: " + " ".join("%08x" % b.rd(g) for g in GEN))
    except BaseException as x:                                        # record only
        note("ABORT GEN read failed: %s: %s" % (type(x).__name__, x))
    return refuse_why(e), "REBOOT_NOT_NEEDED" if same and not errs else "REBOOT_NEEDED"


def k_finish_after_mr(b, note, st: dict) -> list:
    """A failure after an MR was issued: MRs are never written again and rows are not written back.  But once MR2 is out, the controller rows of the post-exit
    groups that are still to come (CONFIG1, 0x9A03E4, 0x9A0254 not done yet) are written out once each, without reading back (the guard passes them: they are
    table values of the window), so controller and DRAM end as a matched set; then (a q hand) REFR <- v when its auto refresh is still off and ENCL <- 0, FBCTL <-
    0x07901800 when its enclosure is still on; then ALERT idle.  Returns the failures."""
    errs = []
    if st["mr2"]:
        for reg, val in list(st["pending"]):
            try:
                b.raw_wr(reg, val)
                note("WRITE-OUT %06x <- %08x (the rest of the group after MR2)" % (reg, val))
            except BaseException as x:
                errs.append("%06x <- %08x failed: %s: %s" % (reg, val, type(x).__name__, x))
        st["pending"][:] = []
    errs += k_recover(b, note, [], False, False, st["alert"] and not st["h"], st if st.get("q") else None)
    if st.get("q"):                                                   # the state of the enclosure words after the way out, recorded (the verdict stays REBOOT_NEEDED)
        seen = []
        for reg in (Q_REFR, Q_ENCL, Q_FBCTL):
            try:
                seen.append("%06x=%s" % (reg, hx(b.rd_any(reg) if reg == Q_ENCL else b.rd(reg))))
            except BaseException as x:
                seen.append("%06x=unreadable(%s)" % (reg, type(x).__name__))
        note("AFTER-MR way out: " + " ".join(seen))
    return errs


def k_readback(b, rows, note) -> None:
    """The read back of a group of posted writes (each row must read as written) and the unicast agreement of its registers: the second half of a `post` hand, and
    the `check` op of a q hand (after its enclosure is closed)."""
    for reg, val in rows:
        got = b.rd(reg)
        note("  %06x <- %08x (read back %08x)" % (reg, val, got))
        if got != val:
            raise StepFail("%06x read back %08x after writing %08x" % (reg, got, val))
    need_agree(b, [r for r, _ in rows])


def q_wr(b, reg: int, val: int, note, wt: list) -> int:
    """One guarded write of a q hand (the bar reads PMC_BOOT_0 around it), read back from the broadcast and noted; returns the value read (the caller judges it)."""
    t = time.perf_counter()
    b.wr(reg, val)
    got = b.rd(reg)
    note("  %06x <- %08x (read back %08x)" % (reg, val, got))
    wt.append((reg, val, t))
    return got


def k_window_steps(b, plan: list, late, note, st: dict, state: dict, base_gen: dict) -> None:
    """Run the ops of the plan (k_window_ops) with the garbage collector off for the whole window (SCRIPT-SPEC-Q.md 4.3): a collection inside the window would be a
    pause of unknown length while the auto refresh may be off."""
    gc_was = gc.isenabled()
    gc.disable()
    try:
        k_window_ops(b, plan, late, note, st, state, base_gen)
    finally:
        if gc_was:
            gc.enable()


def k_window_ops(b, plan: list, late, note, st: dict, state: dict, base_gen: dict) -> None:
    """Run the ops of the plan.  late(op, what) keeps a time stamp (written after the window); st records what started; `state` is the 13 registers as the
    plan has written them so far (table values, never derived from a read).  The q ops (SCRIPT-SPEC-Q.md section 4): encl_on, refr_off, encl_off and the deferred
    `post` / `check`; st["encl"] / st["refr"] say what is on, st["refr_v"] is v (REFR before the window), st["refr_t0"] / st["refr_t1"] the times of REFR off / on
    (t_off before the REFR write, t_on right after the REFR <- v write), st["off_reads"] the reads made while the refresh was off (REFR once, PMC_BOOT_0 of the post)."""
    wait_s = next((o[1] for o in plan if o[0] == "wait"), 0)
    st["pending"] = [(reg, val) for o in plan if o[0] == "post" for reg, val in o[1] if reg not in MRS_OUT]
    wt = st.setdefault("wt", [])
    for op in plan:
        kind = op[0]
        if kind == "alert_on":
            late("alert-on", "ALERT on: 0x9a0590 <- 0x80000d07")
            st["alert"] = True
            cur = b.rd(ALERT)
            if cur != ALERT_IDLE:
                raise StepFail("%06x is %08x, expected %08x" % (ALERT, cur, ALERT_IDLE))
            wr_rb(b, ALERT, cur | 0x80000000, note)
        elif kind == "hold":
            late("hold", "ALERT held %d ms" % round(K_ALERT_HOLD * 1000))
            time.sleep(K_ALERT_HOLD)
            need_boot0(b)
        elif kind == "sr_enter":
            late("sr-enter", "self-refresh entry: 0x9a031c <- 1, %d ms, PMC_BOOT_0" % round(K_SR_SLEEP * 1000))
            st["sr"] = True                                           # SELF_REF <- 1 is about to be written: the way out writes SELF_REF <- 0
            wr_rb(b, SELF_REF, 1, note, 1)
            time.sleep(K_SR_SLEEP)
            need_boot0(b)
        elif kind == "rows":
            late("rows", "%d rows in self-refresh (broadcast, then 16 unicast agree)" % len(op[1]))
            for reg, val in op[1]:
                st["rows"].append((reg, state[reg]))                  # the value it replaces; recorded before the write
                wr_rb(b, reg, val, note)
                wt.append((reg, val, time.perf_counter()))
                state[reg] = val
            need_agree(b, [r for r, _ in op[1]])
        elif kind == "crows":                                         # k4pb0 / k5pb0 (SCRIPT-SPEC-M5e.md 3.2): CONFIG rows posted inside the enclosure, the auto refresh off
            late("crows", "crows: %s: posted writes in the enclosure, read back by the check op after the enclosure is closed" % ", ".join(k_crow_label(r) for r, _ in op[1]))
            for reg, val in op[1]:
                st["rows"].append((reg, state[reg]))                  # the value it replaces; recorded before the write (the abort path writes it back)
                b.raw_wr(reg, val)                                    # no read back here: the check op reads and agrees after the enclosure is closed
                wt.append((reg, val, time.perf_counter()))
                state[reg] = val
            if st["refr"] and st["refr_t1"] is None:
                st["off_reads"] += 1                                  # the PMC_BOOT_0 read below is made while the auto refresh is off
            need_boot0(b)
        elif kind == "gen":
            late("gen", "TIMING0..2_GEN must follow (up to %d rounds)" % K_GEN_READS)
            seen = None
            for _ in range(K_GEN_READS):
                seen = tuple(b.rd(g) for g in GEN)
                if k_gen_ok(state, seen, base_gen):
                    break
            else:
                exp = k_gen_expect(state, base_gen)
                raise GenMismatch("GEN did not follow the CONFIG writes: %s (expected %08x %08x %08x)"
                                  % (" ".join("%08x" % v for v in seen), exp[G0], exp[G1], exp[G2]))
            note("GEN: %s (TIMING2_GEN top byte 0x%02x)" % (" ".join("%08x" % v for v in seen), seen[2] >> 24))
        elif kind == "sr_exit":
            st["late"] = True                                         # from here a failure is no refusal any more
            late("sr-exit", "self-refresh exit 0x9a031c <- 0, then a %d us busy wait" % round(wait_s * 1e6))
            wr_rb(b, SELF_REF, 0, note, 1)
            st["exit_done"] = True
        elif kind == "wait":
            WAIT_HOOKS[0](op[1])                                      # tXS and the refreshes right after the exit
        elif kind == "post":
            defer = len(op) > 2 and op[2] == "defer"                  # a q hand: no read back and no agree here (the `check` op does them after encl_off)
            late("post", "%s: posted writes, %s" % (", ".join(k_reg_label(r) for r, _ in op[1]),
                                                    "read back by the check op after the enclosure is closed" if defer else "read back after the last"))
            for reg, val in op[1]:
                if reg in MRS_OUT:
                    st["late"] = True                                 # the first MR write starts here: from here on a failure is no refusal (a hand without self-refresh: k3q2)
                if reg in MRS_OUT:
                    st["mr"] = True                                   # an MRS may be out from here on: no row is written back any more
                # MR2 counts as out once its write starts (a write that raises may still have reached the card): the controller rows are then written out,
                # which leaves the controller's CL / WL at or above the DRAM's, the side on which read and write data cannot meet on the bus
                if reg == MR2:
                    st["mr2"] = True
                b.raw_wr(reg, val)                                    # no read between the posted writes
                wt.append((reg, val, time.perf_counter()))
                if reg != MR0:
                    state[reg] = val
                if reg not in MRS_OUT and st["pending"] and st["pending"][0] == (reg, val):
                    st["pending"].pop(0)
            if st["refr"] and st["refr_t1"] is None:
                st["off_reads"] += 1                                  # the PMC_BOOT_0 read below is one of the two reads allowed while the auto refresh is off
            need_boot0(b)
            if not defer:
                k_readback(b, op[1], note)
        elif kind == "check":
            late("check", "read back and unicast agreement of %s" % ", ".join(k_reg_label(r) for r, _ in op[1]))
            k_readback(b, op[1], note)
            if ("alert_off",) not in plan:                            # a hand without ALERT (k3q2): the check is its last op, the window is closed from here
                st["h"] = True
        elif kind == "encl_on":
            late("encl-on", "enclosure on: 0x9a0280 <- 0xffffffff (any bit may read back), 0x9a0200 <- 0x07901000")
            st["encl"] = True                                         # ENCL <- 0xffffffff is about to be written: the way out writes ENCL <- 0 and FBCTL <- 0x07901800
            t = time.perf_counter()
            b.wr(Q_ENCL, Q_ENCL_ON)                                   # PMC_BOOT_0 before and after
            got = b.rd_any(Q_ENCL)                                    # 0xffffffff is a value here, not a bus error (RealBar0.rd_any)
            note("  %06x <- %08x (read back %08x)" % (Q_ENCL, Q_ENCL_ON, got))
            wt.append((Q_ENCL, Q_ENCL_ON, t))
            need_boot0(b)                                             # condition 3: PMC_BOOT_0 is right after the ENCL read
            if got == 0:                                              # condition 1: which bits exist is not known, but not even one took
                raise StepFail("%06x read back %08x after writing %08x: no bit of ENCL took" % (Q_ENCL, got, Q_ENCL_ON))
            if got & 0xFFF00000 == 0xBAD00000:                        # condition 2: 0xbadxxxxx is the bus error pattern
                raise StepFail("%06x read back %08x after writing %08x: 0xbadxxxxx is a bus error" % (Q_ENCL, got, Q_ENCL_ON))
            wr_rb(b, Q_FBCTL, Q_FBCTL_ON, note)                       # the read back must be exactly 0x07901000
            wt.append((Q_FBCTL, Q_FBCTL_ON, time.perf_counter()))
        elif kind == "refr_off":
            late("refr-off", "auto refresh off: 0x9a0210 <- v & 0x7fffffff (posted, one read of REFR after it: bit 31 must read 0)")
            v = st["refr_v"]
            st["refr"] = True                                         # REFR is about to be written: the way out writes REFR <- v
            st["refr_t0"] = t0 = time.perf_counter()                  # t_off
            b.raw_wr(Q_REFR, v & 0x7FFFFFFF)                          # posted: nothing is read around it
            wt.append((Q_REFR, v & 0x7FFFFFFF, t0))
            st["off_reads"] += 1
            got = b.rd(Q_REFR)
            st["low_off"] = got & 0xFFFF                              # PUT / GET of the auto refresh (a p hand records it: did the manual REFRESH count?)
            note(("  %06x <- %08x (read back %08x)", (Q_REFR, v & 0x7FFFFFFF, got)))      # formatted when the output is printed (the refresh is off here)
            if got & Q_REFR_BIT31:                                    # the low 16 bits are only recorded
                raise StepFail("%06x read back %08x after writing %08x: bit 31 is still set" % (Q_REFR, got, v & 0x7FFFFFFF))
        elif kind == "prech":
            late("prech", "PRECHARGE: 0x9a0314 <- 1 (posted, nothing read around it)")      # a constant string: the refresh may be off
            st["late"] = True                                         # a command to the DRAM is about to go out: from here a failure is no refusal any more
            t = time.perf_counter()
            b.raw_wr(Q_PRECH, 1)
            wt.append((Q_PRECH, 1, t))
        elif kind == "refc":
            late("refc", "REFRESH: 0x9a0310 <- 1 (posted, nothing read around it)")
            st["late"] = True
            t = time.perf_counter()
            b.raw_wr(Q_REFC, 1)
            wt.append((Q_REFC, 1, t))
        elif kind == "cmd31_on":
            late("cmd31-on", "FBCTL bit 31 on: 0x9a0200 <- 0x87901000 (posted)")
            st["cmd31"] = True                                        # FBCTL <- 0x87901000 is about to be written: the way out writes FBCTL <- 0x07901000 first
            t = time.perf_counter()
            b.raw_wr(Q_FBCTL, P_CMD_ON)
            wt.append((Q_FBCTL, P_CMD_ON, t))
        elif kind == "cmd31_off":
            late("cmd31-off", "FBCTL bit 31 off: 0x9a0200 <- 0x07901000 (posted)")
            t = time.perf_counter()
            b.raw_wr(Q_FBCTL, Q_FBCTL_ON)
            st["cmd31"] = False
            wt.append((Q_FBCTL, Q_FBCTL_ON, t))
        elif kind == "refr_on":
            late("refr-on", "auto refresh on: 0x9a0210 <- v (posted), then one read of REFR: bit 31 must read 1")
            v = st["refr_v"]
            b.raw_wr(Q_REFR, v)                                       # posted: nothing is read before it
            st["refr_t1"] = t1 = time.perf_counter()                  # t_on: right after the REFR <- v write
            wt.append((Q_REFR, v, t1))
            got = b.rd(Q_REFR)
            st["refr_t2"] = time.perf_counter()                       # t_on2: the read back has returned (the posted writes before it are done)
            st["low_on"] = got & 0xFFFF
            note(("  %06x <- %08x (read back %08x)", (Q_REFR, v, got)))
            if not got & Q_REFR_BIT31:                                # the low 16 bits are only recorded
                raise StepFail("%06x read back %08x after writing %08x: bit 31 is not set" % (Q_REFR, got, v))
            st["refr"] = False                                        # the refresh is on again: the way out has no REFR <- v to write
        elif kind == "encl_off":
            late("encl-off", "enclosure off: 0x9a0280 <- 0, 0x9a0200 <- 0x07901800%s (posted, one after the other), then PMC_BOOT_0 and the read back of each"
                 % (", 0x9a0210 <- v" if st["refr"] else ""))
            b.raw_wr(Q_ENCL, Q_ENCL_OFF)                              # the order of VBIOS (0x9671): ENCL, FBCTL, then the auto refresh; nothing is read in between
            wt.append((Q_ENCL, Q_ENCL_OFF, time.perf_counter()))
            b.raw_wr(Q_FBCTL, Q_FBCTL_OFF)
            wt.append((Q_FBCTL, Q_FBCTL_OFF, time.perf_counter()))
            if st["refr"]:
                b.raw_wr(Q_REFR, st["refr_v"])
                st["refr_t1"] = t1 = time.perf_counter()              # t_on: right after the REFR <- v write
                wt.append((Q_REFR, st["refr_v"], t1))
            need_boot0(b)
            got = b.rd_any(Q_ENCL)
            note("  %06x <- %08x (read back %08x)" % (Q_ENCL, Q_ENCL_OFF, got))
            if got != Q_ENCL_OFF:
                raise StepFail("%06x read back %08x after writing %08x" % (Q_ENCL, got, Q_ENCL_OFF))
            got = b.rd(Q_FBCTL)
            note("  %06x <- %08x (read back %08x)" % (Q_FBCTL, Q_FBCTL_OFF, got))
            if got != Q_FBCTL_OFF:
                raise StepFail("%06x read back %08x after writing %08x" % (Q_FBCTL, got, Q_FBCTL_OFF))
            if st["refr"]:
                got = b.rd(Q_REFR)
                note("  %06x <- %08x (read back %08x)" % (Q_REFR, st["refr_v"], got))
                if not got & Q_REFR_BIT31:                            # the low 16 bits are only recorded
                    raise StepFail("%06x read back %08x after writing %08x: bit 31 is not set" % (Q_REFR, got, st["refr_v"]))
            st["encl"] = st["refr"] = False
            if st.get("p") and ("alert_off",) not in plan and not any(o[0] == "check" for o in plan):
                st["h"] = True                                        # k2p / k2pb: no ALERT, no check: the read back of encl_off closes the window
        elif kind == "alert_off":
            if not st["sr"]:
                st["late"] = True                                     # a hand without self-refresh (k1): the alert-off is its late part
            late("alert-off", "ALERT off: 0x9a0590 <- 0x00000d07")
            wr_rb(b, ALERT, ALERT_IDLE, note)
            st["h"] = True
        else:
            raise StepFail("unknown op %r" % (op,))
    if st.get("p"):                                                   # a p hand: REFC and PRECH read once after the window (rd_any, a record: a strange value is not a verdict)
        seen = []
        for reg in (Q_REFC, Q_PRECH):
            try:
                seen.append(b.rd_any(reg))
            except BaseException:
                seen.append(None)
        st["cmd_after"] = tuple(seen)


def cmd_kstep(ctx, hand: str) -> tuple:
    """kstep <hand | krw:...>.  Returns ("ok", None), or ("refused", why) when the abort path was taken (a failure before the self-refresh exit began: the rows
    are back at the values before the window when REBOOT_NOT_NEEDED is printed, no MR was written); any other failure raises after its STEP_FAIL line."""
    vs = k_variants(hand)
    if ctx.allow_pids:
        raise Refused("kstep takes no --allow-pid: no process may be on the V100")
    if not ctx.dry and not ctx.progress:
        raise Refused("kstep needs --progress <file> (the log a hang leaves behind)")
    if ctx.ndiv == 65 and vs not in (("k1",), ("k2",), ("k2n",)):
        raise Refused("kstep at NDIV 65 (877.5 MHz) takes k1, k2 and k2n only, nothing is written at that clock")
    state = {"letter": "a"}
    tag = "KSTEP %s" % hand

    def prog(letter, what):
        state["letter"] = letter
        if not ctx.dry:
            progress_line(ctx.progress, "%s %s %s" % (tag, letter, what))
    prog("a", "preconditions: environment (no nvidia-smi), envcheck file, snapshot = card (13 registers, one known state), SELF_REF 0, ALERT idle, PG500 column, "
              "no /dev/nvidia-uvm or /dev/nvidia<n> user, PLL CFG, sync")
    check_env(ctx.env, (), ctx.ndiv, smi=False)
    k_check_envcheck(ctx)
    b = open_bar(ctx, not ctx.dry)
    snap = load_snapshot(ctx.snap_path, ctx.env)
    bname, state0, pll0, qv = k_preconditions(ctx, b, snap, ctx.pg_bar, hand)
    if qv is not None:                                                # a q hand: the five enclosure words, in the output and in the progress file (step a)
        print("  " + k_q_text(qv))
        prog("a", k_q_text(qv))
    base_gen = {g: snap["regs"][g] for g in GEN}
    plan = k_plan(hand)
    pairs = k_pairs(hand, state0, qv[Q_REFR] if qv is not None else None)
    kind = k_kind(hand)
    with k_window(pairs, kind):                                       # every value of the window vetted before the first write
        for reg, val in [(SELF_REF, 1), (SELF_REF, 0), (ALERT, ALERT_SET), (ALERT, ALERT_IDLE)] + sorted(pairs):
            check_write(reg, val)
    if ctx.dry:
        print("  (dry run) %s, state before: %s" % (hand, bname))
        p_vals = {"prech": (Q_PRECH, 1), "refc": (Q_REFC, 1), "cmd31_on": (Q_FBCTL, P_CMD_ON), "cmd31_off": (Q_FBCTL, Q_FBCTL_ON),
                  "refr_on": (Q_REFR, qv[Q_REFR] if qv is not None else 0)}
        for op in plan:
            print("  (dry run) %s" % op[0] + ("".join(" %06x<-%08x" % rv for rv in op[1]) if op[0] in ("rows", "crows", "post") else " %06x<-%08x" % p_vals[op[0]] if op[0] in p_vals else ""))
        return ("ok", None)
    st = {"alert": False, "sr": False, "rows": [], "late": False, "exit_done": False, "mr": False, "mr2": False, "pending": [], "h": False, "wt": [],
          "late_lines": [], "out": [], "q": qv is not None, "encl": False, "refr": False, "refr_v": qv[Q_REFR] if qv is not None else None, "refr_t0": None, "refr_t1": None, "off_reads": 0,
          "p": hand in K_PHANDS, "cmd31": False, "refr_t2": None, "low_off": None, "low_on": None, "cmd_after": None}
    prog("w", "window opens, ops: %s; PLL CFG before: %s; the lines after it carry the times" % (" ".join(op[0] for op in plan), " ".join(hx(v) for v in pll0)))

    def note(text):
        st["out"].append(text)

    def late(letter, what, track=True):
        if track:
            state["letter"] = letter                                  # the step a STEP_FAIL / SD_REFUSED line names
        st["late_lines"].append((letter, what, time.perf_counter()))

    def flush_out():
        out, st["out"][:] = list(st["out"]), []
        for ln in out:
            print(ln if isinstance(ln, str) else ln[0] % ln[1])     # a (format, arguments) pair: made while the refresh was off, formatted here

    def flush_late():
        if not st["late_lines"]:
            return
        t0 = st["late_lines"][0][2]
        head = [x for x in st["late_lines"] if x[0] not in ("abort", "pll-cfg", "result")]
        tail = [x for x in st["late_lines"] if x[0] in ("abort", "pll-cfg", "result")]
        lines = ["%s %s %s [+%d us]" % (tag, lt, what, round((t - t0) * 1e6)) for lt, what, t in head]
        lines += ["%s wr %06x <- %08x [+%d us]" % (tag, reg, val, round((t - t0) * 1e6)) for reg, val, t in st["wt"]]   # the time of each write
        if st["refr_t0"] is not None:                                 # a q hand that switched the auto refresh off: how long it was off and how many reads were made (a record, not a verdict)
            if st["refr_t1"] is None:                                 # REFR <- v was never written (the way out could not): the refresh may still be off
                lines.append("%s refresh-off not restored, reads %d" % (tag, st["off_reads"]))
            else:
                off_us = (st["refr_t1"] - st["refr_t0"]) * 1e6
                over = " over %d us" % K_REFRESH_LIMIT_US if off_us > K_REFRESH_LIMIT_US else ""
                if st["p"] and st["refr_t2"] is not None:             # a p hand: N = t_on - t_off (CPU side, after the write), M = t_on2 - t_off (the read back has returned); the posted writes end between
                    lines.append("%s refresh-off %d..%d us, reads %d%s" % (tag, round(off_us), round((st["refr_t2"] - st["refr_t0"]) * 1e6), st["off_reads"], over))
                else:
                    lines.append("%s refresh-off %d us, reads %d%s" % (tag, round(off_us), st["off_reads"], over))
        if st["p"] and (st["low_off"] is not None or st["low_on"] is not None):      # PUT / GET of REFR at the two read backs (did the manual REFRESH count?)
            lines.append("%s refr low: off=%s on=%s" % (tag, "----" if st["low_off"] is None else "%04x" % st["low_off"], "----" if st["low_on"] is None else "%04x" % st["low_on"]))
        if st["cmd_after"] is not None:
            lines.append("%s cmd regs after: 9a0310=%s 9a0314=%s" % (tag, hx(st["cmd_after"][0]), hx(st["cmd_after"][1])))
        lines += ["%s %s %s [+%d us]" % (tag, lt, what, round((t - t0) * 1e6)) for lt, what, t in tail]
        st["late_lines"][:] = []
        st["wt"][:] = []
        try:
            progress_lines(ctx.progress, lines)
        except OSError as e:                                          # the card is already out of the window: a warning, not a verdict
            print("WARNING: the progress lines after the window could not be written: %s" % e)
    RT_HOOKS[0]()                                                     # SCHED_FIFO for the window; cannot -> nothing written
    try:
        old_mask = SIGMASK_HOOKS[0]()                                 # SIGTERM / SIGINT / SIGHUP wait until the window is closed
        try:
            with k_window(pairs, kind):
                try:
                    try:
                        k_window_steps(b, plan, late, note, st, dict(state0), base_gen)
                    except BaseException as e:
                        if st["late"]:
                            raise
                        why, flag = k_abort(b, note, late, st, e, state0)         # before the exit began: the way out, then the refusal
                        raise SdRefused(why, flag, "%s: %s" % (type(e).__name__, " ".join(str(e).split())), state["letter"])
                    state["letter"] = "pll-cfg"
                    now = pll_cfg_words(b)                            # unchanged: no second PLL switch is implied
                    if now != pll0:
                        st["pll_changed"] = True
                        raise StepFail("the PLL CFG words changed during the window: %s -> %s" % (" ".join(hx(v) for v in pll0), " ".join(hx(v) for v in now)))
                    late("pll-cfg", "the 16 PLL CFG words are unchanged: %s" % " ".join(hx(v) for v in now))
                    late("result", "OK", False)
                    return ("ok", None)
                except SdRefused as r:
                    late("result", "REFUSED %s %s" % (r.why, r.flag), False)
                    flush_out()
                    print("SD_REFUSED %s %s: %s %s" % (r.why, r.letter, r.detail, r.flag))
                    return ("refused", r.why)
                except BaseException as e:
                    if st["h"]:                                       # the window is closed (the PLL check after it failed)
                        reboot = "REBOOT_NEEDED" if (st["rows"] or st["mr"] or st.get("pll_changed")) else "REBOOT_NOT_NEEDED"
                    elif st["mr"]:                                    # an MRS may be out: no write back; the group after MR2 is written out
                        errs = k_finish_after_mr(b, note, st)
                        for line in errs:
                            note("RECOVERY FAILED " + line)
                        reboot = "REBOOT_NEEDED"
                    else:                                             # after the exit began, before any MR: the way out of an early failure
                        _why, reboot = k_abort(b, note, late, st, e, state0)
                    late("result", "FAIL %s %s" % (state["letter"], reboot), False)
                    flush_out()
                    print("STEP_FAIL kstep-%s %s: %s: %s %s" % (hand, state["letter"], type(e).__name__, " ".join(str(e).split()), reboot))
                    raise
        finally:
            flush_out()
            flush_late()
            SIGMASK_HOOKS[1](old_mask)
    finally:
        RT_HOOKS[1]()


# ---------------------------------------------------------------------------------------------- kread / kwatch / envcheck (read only)
KREAD_UNI = SD_REGS + GEN                                             # broadcast + 16 unicast copies (MR1..3 are in SD_REGS)
KREAD_ONE = (0x9A0390, ALERT, SELF_REF, 0x9A11DC, 0x9A0674, 0x9A0678, 0x9A1010, 0x90BC10, 0x91BC10, 0x92BC10, 0x93BC10,
             0x9A0280, 0x9A0284, 0x9A0200, 0x9A0218, 0x9A021C, 0x9A0210)
KREAD_PMU = (PMU_CPUCTL, PMU_EXCI, PMU_MAILBOX0, PMU_MAILBOX1)
KREAD = tuple(a for r in KREAD_UNI for a in (r,) + tuple(unicast(r, i) for i in range(NFBPA))) + KREAD_ONE + PLL_CFG + PLL_COEFF + KREAD_PMU
KREAD_OK = frozenset(KREAD)
WATCH_SLEEP = [time.sleep]                                            # the selftest and --fake replace this hook


def kread_rd(b, reg: int) -> int:
    if reg not in KREAD_OK:
        raise Refused("read of %06x refused: not in the kread table" % reg)
    return b.rd(reg)


def cmd_kread(bar, env, bdf: str, out: str) -> None:
    """Read only: the fixed table KREAD (the 13 registers incl. MR1..3 and TIMING0..2_GEN on the broadcast and 16 unicast copies, 0x9a0390, ALERT, SELF_REF, the
    DDLL / refresh words, the enclosure words, the 16 PLL CFG / COEFF words and the PMU's CPUCTL / EXCI / MAILBOX0 / MAILBOX1) into a JSON file (unreadable words
    go to "errs"; the file is written, then the command fails).  No other precondition."""
    pci = env.pci_id(bdf)
    if pci not in PCI_IDS_PHY:
        raise Precondition("%s is %s, not a V100 / PG500 (%s)" % (bdf, pci, "/".join(sorted(PCI_IDS_PHY))))
    regs, errs = {}, {}
    for reg in KREAD:
        try:
            regs[reg] = kread_rd(bar, reg)
        except SystemExit as e:
            errs[reg] = str(e.code)
    try:
        if bar.rd(0) != BOOT0:
            errs[0] = "PMC_BOOT_0 changed during kread"
    except SystemExit as e:
        errs[0] = str(e.code)
    dump_json({"bdf": bdf, "pci": pci, "time": time.strftime("%F %T"),
               "regs": {"%06x" % k: "%08x" % v for k, v in regs.items()}, "errs": {"%06x" % k: v for k, v in errs.items()}}, out)
    print("kread %s (%s): %d registers read, %d unreadable -> %s" % (bdf, pci, len(regs), len(errs), out))
    if errs:
        raise StepFail("unreadable: %s" % " ".join("%06x" % a for a in sorted(errs)[:8]))


def kwatch_unreadable(out: str, i, why, baseline: bool = False) -> int:
    line = "KWATCH %s t=%s CPUCTL unreadable: %s" % ("BASELINE-BAD" if baseline else "UNREADABLE", i, why)
    progress_line(out, line)
    print(line)
    return EXIT_KWATCH_BASELINE if baseline else EXIT_KWATCH_UNREADABLE


def cmd_kwatch(bar, seconds: int, out: str, baseline: bool = False) -> int:
    """Read only: once a second for `seconds` seconds the PMU's CPUCTL.  HALTED = bit 4 only (bit 5 is SLEEPING on a healthy PMU: written into every line, never
    a verdict): at once EXCI, MAILBOX0/1 and CPUCTL are recorded and `KWATCH HALTED ...` ends the run (rc 20).  An unreadable CPUCTL ends it with `KWATCH
    UNREADABLE ...` (rc 21): CPUCTL alone decides.  --baseline (K0): K_BASELINE_READS reads of CPUCTL / EXCI / MAILBOX0/1; HALTED once or CPUCTL unreadable once -> rc 22
    `KWATCH BASELINE-BAD` (the run is read to its end for the record); EXCI / MAILBOX0/1 unreadable is only counted (others_unreadable=N, no verdict); the number of
    reads with bit 5 set is recorded.  Every line of the file is fsynced.  No nvidia-smi."""
    n = K_BASELINE_READS if baseline else seconds + 1
    progress_line(out, "KWATCH start %s" % ("baseline, %d reads" % n if baseline else "%d s" % seconds))
    halted = unread = bit5 = other_unread = 0
    for i in range(n):
        try:
            cpuctl = bar.rd(PMU_CPUCTL)
            if baseline:                                              # recorded only: these three addresses were never read on this GPU
                for r_ in (PMU_EXCI, PMU_MAILBOX0, PMU_MAILBOX1):
                    try:
                        bar.rd(r_)
                    except SystemExit:
                        other_unread += 1
        except SystemExit as e:
            if not baseline:
                return kwatch_unreadable(out, i, e.code)
            unread += 1
            progress_line(out, "KWATCH t=%d unreadable: %s" % (i, e.code))
            if i < n - 1:
                WATCH_SLEEP[0](1)
            continue
        if cpuctl & PMU_BIT5:
            bit5 += 1
        if cpuctl & PMU_HALT_MASK:
            if baseline:
                halted += 1
                progress_line(out, "KWATCH t=%d cpuctl=%08x HALTED" % (i, cpuctl))
            else:
                vals = {}
                for name, reg in (("exci", PMU_EXCI), ("mailbox0", PMU_MAILBOX0), ("mailbox1", PMU_MAILBOX1), ("cpuctl", PMU_CPUCTL)):
                    try:
                        vals[name] = "%08x" % bar.rd(reg)
                    except SystemExit as e:
                        vals[name] = "unreadable(%s)" % e.code
                line = "KWATCH HALTED t=%d cpuctl_first=%08x %s" % (i, cpuctl, " ".join("%s=%s" % kv for kv in vals.items()))
                progress_line(out, line)
                print(line)
                return EXIT_KWATCH_HALTED
        else:
            progress_line(out, "KWATCH t=%d cpuctl=%08x bit5=%d" % (i, cpuctl, 1 if cpuctl & PMU_BIT5 else 0))
        if i < n - 1:
            WATCH_SLEEP[0](1)
    if baseline:
        line = "KWATCH %s reads=%d halted=%d unreadable=%d others_unreadable=%d bit5=%d" % ("BASELINE-BAD" if halted or unread else "BASELINE-OK", n, halted, unread,
                                                                                        other_unread, bit5)
        progress_line(out, line)
        print(line)
        return EXIT_KWATCH_BASELINE if halted or unread else 0
    progress_line(out, "KWATCH OK bit5=%d" % bit5)
    print("KWATCH OK")
    return 0


def cmd_envcheck(env, out: str) -> int:
    """The checks that use nvidia-smi (ECC Disabled, no compute app on the V100, `-q -d PIDS` without a process), each with a limit (run_nsmi), written with the
    boot_id and the time into `out` before the quiet time of a window.  rc 0 = OK, 12 = not OK, 23 = nvidia-smi did not return (`ENVCHECK RM_HUNG`)."""
    doc = {"ok": False, "boot_id": None, "time": time.time(), "problems": []}
    rc = EXIT_PRECONDITION
    try:
        doc["boot_id"] = env.boot_id()
        ecc = env.ecc_mode()
        if ecc != ecc_expect():
            doc["problems"].append("ECC mode current is %s, not %s (%s)" % (ecc, ecc_expect(), ECC_EXPECT_PATH))
        pids = env.pids()
        if pids:
            doc["problems"].append("process(es) on the V100: %s" % " ".join(map(str, pids))[:80])
        ids = pids_strict(env.pids_report())
        if ids is None:
            doc["problems"].append("the PIDS report of the V100 is not understood")
        elif ids:
            doc["problems"].append("process(es) in the PIDS report of the V100: %s" % " ".join(map(str, ids))[:80])
        doc["ok"] = not doc["problems"]
        rc = 0 if doc["ok"] else EXIT_PRECONDITION
    except RmHung as e:
        doc["problems"].append("RM_HUNG: %s" % e)
        rc = EXIT_RM_HUNG
        print("ENVCHECK RM_HUNG: %s" % e)
    except Precondition as e:
        doc["problems"].append(str(e))
    except Exception as e:
        doc["problems"].append("%s: %s" % (type(e).__name__, e))
    doc["time"] = time.time()
    dump_json(doc, out)
    if rc == 0:
        print("ENVCHECK OK")
    return rc


def step_verify(b, snap, stage, dry, **kw):
    if stage == "k6":                                                 # the state after k6 is the sd state (selftest compares them)
        stage = "sd"
    if stage in K_VERIFY_STAGES:
        bad, notes, lines = k_verify_problems(b, snap, stage)
    else:
        bad, notes, lines = verify_problems(b, snap, stage)
    print("\n".join(lines))
    for n in notes:
        print(n)
    need_boot0(b)
    if bad:
        raise StepFail("; ".join(bad[:4]) + ("; ... %d problems" % len(bad) if len(bad) > 4 else ""))


# ---------------------------------------------------------------------------------------------- verify-boot (read only)
def cmd_verify_boot(b, env) -> int:
    """After the ECC-on reboot (stage2-ecc.sh verify-on): are CONFIG0..4 and MR1..3 (broadcast and the 16 unicast copies) and the
    broadcast TIMING1_GEN back at their boot values (BOOT_STATE / BOOT_GEN1)?  Reads only; no precondition on ECC, units or the flag
    (the card is in production state then).  Exit 0 = all equal, 1 = differences (listed: address, expected, actual), 2 = unreadable."""
    diffs, errs = [], []
    try:
        pci = env.pci_id()
        if pci != PCI_ID:
            return finish("verify-boot", 2, "%s is %s, not %s: cannot read" % (BDF, pci, PCI_ID))
        if b.rd(0) != BOOT0:
            return finish("verify-boot", 2, "PMC_BOOT_0 is not a GV100: cannot read")
    except Exception as e:                                           # an unreadable card is not an equal one
        return finish("verify-boot", 2, "cannot read the card: %s" % e)
    for reg in STATE_REGS:
        want = BOOT_STATE[reg]
        for what, addr in [("broadcast", reg)] + [("unicast %d" % i, unicast(reg, i)) for i in range(NFBPA)]:
            try:
                got = b.rd(addr)
            except SystemExit as e:
                errs.append("%06x (%s): %s" % (addr, what, e.code))
                continue
            if got != want:
                diffs.append("%06x (%s) expected %08x actual %08x" % (addr, what, want, got))
    try:
        got = b.rd(G1)
        if got != BOOT_GEN1:
            diffs.append("%06x (TIMING1_GEN broadcast) expected %08x actual %08x" % (G1, BOOT_GEN1, got))
        if b.rd(0) != BOOT0:
            errs.append("PMC_BOOT_0 changed during verify-boot")
    except SystemExit as e:
        errs.append("%06x: %s" % (G1, e.code))
    for d in diffs:
        print("  DIFF " + d)
    if errs:
        return finish("verify-boot", 2, "unreadable: %s" % "; ".join(errs[:3]))
    if diffs:
        return finish("verify-boot", 1, "%d register(s) are not at the boot value, first: %s" % (len(diffs), diffs[0]))
    print("verify-boot: CONFIG0..4, MR1..3 (broadcast + 16 unicast) and TIMING1_GEN are at their boot values")
    return finish("verify-boot", 0)


# ---------------------------------------------------------------------------------------------- phyread / phydiff (read only)
def phy_rd(b, reg: int) -> int:
    if reg not in PHY_READ_OK:
        raise Refused("read of %06x refused: not in the phyread table" % reg)
    return b.rd(reg)


def cmd_phyread(bar, env, bdf: str, out: str) -> None:
    pci = env.pci_id(bdf)
    if pci not in PCI_IDS_PHY:
        raise Precondition("%s is %s, not a V100 / PG500 (%s)" % (bdf, pci, "/".join(sorted(PCI_IDS_PHY))))
    regs, errs = {}, {}
    for reg in PHY_READ:
        try:
            regs[reg] = phy_rd(bar, reg)
        except SystemExit as e:
            errs[reg] = str(e.code)
    if bar.rd(0) != BOOT0:
        raise StepFail("PMC_BOOT_0 changed during phyread")
    try:
        clock = env.clock_of(bdf)
    except Exception:
        clock = None
    dump_json({"bdf": bdf, "pci": pci, "time": time.strftime("%F %T"), "metered_mhz": clock,
               "regs": {"%06x" % k: "%08x" % v for k, v in regs.items()}, "errs": {"%06x" % k: v for k, v in errs.items()}}, out)
    print("phyread %s (%s, metered %s MHz): %d registers read, %d unreadable -> %s" % (bdf, pci, clock, len(regs), len(errs), out))
    if errs:
        raise StepFail("unreadable: %s" % " ".join("%06x" % a for a in sorted(errs)))


def fbpa_rd(b, reg: int) -> int:
    if reg not in FBPA_READ_OK:
        raise Refused("read of %06x refused: not in the fbparead table" % reg)
    return b.rd(reg)


def cmd_fbparead(bar, env, bdf: str, out: str) -> None:
    """Read only: the 13 sd registers, 0x9a0590, 0x9a031c, 0x9a0210 (broadcast + 16 unicast each) and the 16 PLL CFG / COEFF words of a V100 or PG500
    into a JSON file (an unreadable word is recorded in "errs" and fails the command, the file is written anyway).  No other precondition."""
    pci = env.pci_id(bdf)
    if pci not in PCI_IDS_PHY:
        raise Precondition("%s is %s, not a V100 / PG500 (%s)" % (bdf, pci, "/".join(sorted(PCI_IDS_PHY))))
    regs, errs = {}, {}
    for reg in FBPA_READ:
        try:
            regs[reg] = fbpa_rd(bar, reg)
        except SystemExit as e:
            errs[reg] = str(e.code)
    if bar.rd(0) != BOOT0:
        raise StepFail("PMC_BOOT_0 changed during fbparead")
    try:
        clock = env.clock_of(bdf)
    except Exception:
        clock = None
    dump_json({"bdf": bdf, "pci": pci, "time": time.strftime("%F %T"), "metered_mhz": clock,
               "regs": {"%06x" % k: "%08x" % v for k, v in regs.items()}, "errs": {"%06x" % k: v for k, v in errs.items()}}, out)
    print("fbparead %s (%s, metered %s MHz): %d registers read, %d unreadable -> %s" % (bdf, pci, clock, len(regs), len(errs), out))
    if errs:
        raise StepFail("unreadable: %s" % " ".join("%06x" % a for a in sorted(errs)[:8]))


def audit_rd(b, reg: int) -> int:
    if reg not in AUDIT_READ_OK:
        raise Refused("read of %06x refused: not in the auditread table" % reg)
    return b.rd(reg)


def cmd_auditread(bar, env, bdf: str, out: str) -> None:
    """Read only (SCRIPT-SPEC-AR.md): the table AUDIT_READ (A: 127 registers x broadcast + 16 unicast, B: 19 single words + 16 PLL CFG + 16 PLL COEFF), then 0x9a0210 (broadcast + 16 unicast)
    AUDIT_SERIES_N times AUDIT_SERIES_GAP seconds apart (the "series"), of a V100 or PG500 into a JSON file (an unreadable word is recorded in "errs" and fails the command, the file is
    written anyway).  No other precondition (production may run).  Every read goes through audit_rd; nothing is written."""
    pci = env.pci_id(bdf)
    if pci not in PCI_IDS_PHY:
        raise Precondition("%s is %s, not a V100 / PG500 (%s)" % (bdf, pci, "/".join(sorted(PCI_IDS_PHY))))
    regs, errs = {}, {}
    for reg in AUDIT_READ:
        try:
            regs[reg] = audit_rd(bar, reg)
        except SystemExit as e:
            errs[reg] = str(e.code)
    series, t0 = [], AUDIT_CLOCK[0]()
    for k in range(AUDIT_SERIES_N):
        if k:
            AUDIT_SLEEP[0](AUDIT_SERIES_GAP)
        t_s, vals = round(AUDIT_CLOCK[0]() - t0, 1), {}
        for reg in AUDIT_SERIES:
            try:
                vals["%06x" % reg] = "%08x" % audit_rd(bar, reg)
            except SystemExit as e:
                errs[reg] = str(e.code)
        series.append([t_s, vals])
    if bar.rd(0) != BOOT0:
        raise StepFail("PMC_BOOT_0 changed during auditread")
    try:
        clock = env.clock_of(bdf)
    except Exception:
        clock = None
    dump_json({"bdf": bdf, "pci": pci, "time": time.strftime("%F %T"), "metered_mhz": clock,
               "regs": {"%06x" % k: "%08x" % v for k, v in regs.items()}, "errs": {"%06x" % k: v for k, v in errs.items()},
               "series": {"%06x" % AUDIT_SERIES_REG: series}}, out)
    print("auditread %s (%s, metered %s MHz): %d registers read, %d unreadable, series %d x %d -> %s"
          % (bdf, pci, clock, len(regs), len(errs), len(series), len(AUDIT_SERIES), out))
    if errs:
        raise StepFail("unreadable: %s" % " ".join("%06x" % a for a in sorted(errs)[:8]))


# ---------------------------------------------------------------------------------------------- ddllread (read only) / ddllcal (SCRIPT-SPEC-DC.md)
def ddll_rd(b, reg: int) -> int:
    if reg not in DDLL_READ_OK:
        raise Refused("read of %06x refused: not in the ddllread table" % reg)
    return b.rd(reg)


def ddll_read_all(b) -> tuple:
    """(regs, errs): every word of DDLL_READ in its order; a word that cannot be read (a bus error) is in errs, never a 0."""
    regs, errs = {}, {}
    for reg in DDLL_READ:
        try:
            regs[reg] = ddll_rd(b, reg)
        except SystemExit as e:
            errs[reg] = str(e.code)
    return regs, errs


def ddll_hex(d: dict) -> dict:
    return {"%06x" % k: "%08x" % v for k, v in d.items()}


def cmd_ddllread(bar, env, bdf: str, out: str) -> None:
    """Read only: the words of DDLL_READ of a V100 or PG500 into a JSON file (an unreadable word is recorded in "errs" and fails the command, the file is written
    anyway).  No other precondition than the card's PCI id (like phyread)."""
    pci = env.pci_id(bdf)
    if pci not in PCI_IDS_PHY:
        raise Precondition("%s is %s, not a V100 / PG500 (%s)" % (bdf, pci, "/".join(sorted(PCI_IDS_PHY))))
    regs, errs = ddll_read_all(bar)
    try:
        clock = env.clock_of(bdf)
    except Exception:
        clock = None
    dump_json({"bdf": bdf, "pci": pci, "time": time.strftime("%F %T"), "metered_mhz": clock,
               "regs": ddll_hex(regs), "errs": {"%06x" % k: v for k, v in errs.items()}}, out)
    print("ddllread %s (%s, metered %s MHz): %d registers read, %d unreadable -> %s" % (bdf, pci, clock, len(regs), len(errs), out))
    if errs:
        raise StepFail("unreadable: %s" % " ".join("%06x" % a for a in sorted(errs)[:8]))
    if regs[0] != BOOT0:
        raise StepFail("PMC_BOOT_0 is %08x, not a GV100" % regs[0])


def dc_t0_problems(regs: dict) -> list:
    """The T0 values (SCRIPT-SPEC-DC.md 1.2, review H3): 0x9a11dc = 0x88 on the broadcast and all 16 unicast, 0x9a1010 = 0x7ffff, bit 31 of the four 0x9xbc10 set (their
    low 24 bits are the calibration's own result: recorded, not a precondition), PMC_BOOT_0 = GV100."""
    bad = ["%06x is %08x, expected %08x" % (a, regs[a], DDLL_T0) for a in (DDLL,) + DDLL_UNI if regs[a] != DDLL_T0]
    if regs[DDLL_PHY] != DDLL_PHY_T0:
        bad.append("%06x is %08x, expected %08x" % (DDLL_PHY, regs[DDLL_PHY], DDLL_PHY_T0))
    bad += ["%06x is %08x, bit 31 not set" % (a, regs[a]) for a in BC10 if not regs[a] >> 31]
    if regs[0] != BOOT0:
        bad.append("PMC_BOOT_0 is %08x, expected %08x" % (regs[0], BOOT0))
    return bad


def dc_after_problems(regs: dict) -> list:
    """T6: 0x9a11dc = 0x88 on all 17, bit 31 of the four 0x9xbc10 set, 0x9a1010 = 0x7ffff, PMC_BOOT_0 = GV100."""
    bad = ["%06x is %08x, expected %08x" % (a, regs[a], DDLL_T0) for a in (DDLL,) + DDLL_UNI if regs[a] != DDLL_T0]
    bad += ["%06x is %08x, bit 31 not set" % (a, regs[a]) for a in BC10 if not regs[a] >> 31]
    if regs[DDLL_PHY] != DDLL_PHY_T0:
        bad.append("%06x is %08x, expected %08x" % (DDLL_PHY, regs[DDLL_PHY], DDLL_PHY_T0))
    if regs[0] != BOOT0:
        bad.append("PMC_BOOT_0 is %08x, expected %08x" % (regs[0], BOOT0))
    return bad


def dc_sd_problem(b, snap):
    """None when the 13 registers are the `sd` state (the check of `verify k6`, step_verify, its listing swallowed), else the reason."""
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            step_verify(b, snap, "k6", False)
    except (StepFail, Refused, SystemExit) as e:
        return "the 13 registers are not the sd state (verify k6): %s" % " ".join(str(e.code if isinstance(e, SystemExit) else e).split())[:200]
    return None


def dc_spin(until_ns: int) -> None:
    while DC_CLOCK[0]() < until_ns:
        pass


def dc_recover(b, r: dict) -> None:
    """The way out after a stop past T1 (review H1): 0x9a11dc <- 0x88, wait 2 ms, read everything back.  REBOOT_NOT_NEEDED only when all 17 words of 0x9a11dc are 0x88,
    PMC_BOOT_0 is the GV100's, bit 31 of the four 0x9xbc10 is set and 0x9a1010 is 0x7ffff again (dc_after_problems, the check of T6) and nothing forced the other word
    (`force_needed`: T6 found the 13 registers changed, which this tool never writes).  Anything else, or a word that cannot be read, is REBOOT_NEEDED."""
    if not r["maybe_written"]:                                        # the guard refused the first write: nothing reached the card
        r["flag"], r["recover"] = "REBOOT_NOT_NEEDED", "nothing was written"
        return
    notes, ok = [], False
    t_w = DC_CLOCK[0]()
    try:
        b.raw_wr(DDLL, DDLL_T0)
    except BaseException as e:
        notes.append("write %s: %s" % (type(e).__name__, " ".join(str(e).split())[:80]))
    try:
        dc_spin(DC_CLOCK[0]() + DC_T6_US * 1000)
        r["recover_wait_us"] = (DC_CLOCK[0]() - t_w) // 1000
        regs, errs = ddll_read_all(b)
        if errs:
            notes.append("unreadable: %s" % " ".join("%06x" % a for a in sorted(errs)[:8]))
        else:
            r["recover_read"] = (["%08x" % regs[a] for a in (DDLL,) + DDLL_UNI] + ["boot0 %08x" % regs[0], "9a1010 %08x" % regs[DDLL_PHY]] + ["bc10 %08x" % regs[a] for a in BC10])
            bad = dc_after_problems(regs)
            if bad:
                notes.append("read back after 2 ms: " + "; ".join(bad[:4]))
            ok = not bad
    except BaseException as e:
        notes.append("read %s: %s" % (type(e).__name__, " ".join(str(e).split())[:80]))
    if ok and r.get("force_needed"):
        ok = False
        notes.append(r["force_needed"])
    r["flag"] = "REBOOT_NOT_NEEDED" if ok else "REBOOT_NEEDED"
    r["recover"] = "; ".join(notes) or "0x88 written, after 2 ms 0x9a11dc is 0x88 on all 17, PMC_BOOT_0, bit 31 of the 0x9xbc10 and 0x9a1010 are as they should be"


def dc_steps(b, snap, r: dict) -> None:
    """T1 .. T6 of DDLL-T (inside dc_window, signals blocked, gc off).  Fills `r`; any stop past T1 ends in dc_recover; nothing is raised."""
    now = DC_CLOCK[0]

    def us(t):
        return (t - r["t1"]) // 1000

    def rd(label, reg):
        v = ddll_rd(b, reg)
        r["ev"].append((label, reg, v, us(now())))
        return v
    try:
        r["stage"] = "t1"
        r["t1"] = now()
        r["maybe_written"] = True
        try:
            b.raw_wr(DDLL, DDLL_CAL)
        except Refused:
            r["maybe_written"] = False
            raise
        r["stage"] = "t2"
        r["t2"] = {a: rd("t2", a) for a in (DDLL,) + BC10 + DDLL_ST}
        r["t2_dropped"] = [not (r["t2"][a] >> 31) & 1 for a in BC10]
        mark = any(r["t2_dropped"])                                   # review L3: a 0 seen at T2 or in a T3 read before 10 ms (from T1) is a mark too
        r["mark_seen_us"] = [e[3] for e in r["ev"] if e[0] == "t2"][-1] if mark else None
        r["stage"] = "t3"
        done_us, next_t = None, now()
        while True:
            dc_spin(next_t)
            vals = [ddll_rd(b, a) for a in BC10]
            st = [ddll_rd(b, a) for a in DDLL_ST]
            b0 = ddll_rd(b, 0)
            te = us(now())
            if len(r["poll"]) < DC_POLL_KEEP:
                r["poll"].append((te, [v >> 31 for v in vals], st[0], st[1], b0))
            else:
                r["poll_over"] += 1
            r["t3_end_us"] = te
            if b0 != BOOT0:
                raise StepFail("PMC_BOOT_0 is %08x at %d us, expected %08x" % (b0, te, BOOT0))
            if not mark and te < DC_MIN_US and not all(v >> 31 for v in vals):
                mark, r["mark_seen_us"] = True, te
            if mark:
                if done_us is None and te < DC_MAX_US and all(v >> 31 for v in vals):
                    done_us = te
                if done_us is not None and te >= DC_MIN_US:
                    r["mark"], r["t3_us"] = "done", done_us
                    break
                if te >= DC_MAX_US:
                    r["mark"], r["t3_us"] = "timeout", te
                    raise StepFail("bit 31 of the four 0x9xbc10 did not come back in %d ms (words %s)" % (DC_MAX_US // 1000, " ".join("%08x" % v for v in vals)))
            elif te >= DC_MIN_US:
                r["mark"], r["t3_us"] = "no-mark", te
                break
            next_t += DC_POLL_US * 1000
        r["stage"] = "t4"
        dc_spin(now() + DC_T4_US * 1000)
        r["bit6"] = (rd("t4", DDLL) >> 6) & 1
        r["stage"] = "t5"
        r["ev"].append(("t5", DDLL, DDLL_T0, us(now())))               # the time the write is issued
        b.raw_wr(DDLL, DDLL_T0)
        r["t5_wrote"] = True
        r["stage"] = "t6"
        dc_spin(now() + DC_T6_US * 1000)
        after, aerrs = {}, {}
        for reg in DDLL_READ:
            try:
                after[reg] = rd("t6", reg)
            except SystemExit as e:
                aerrs[reg] = str(e.code)
        r["after"], r["after_errs"] = after, aerrs
        bad = ["unreadable: %s" % " ".join("%06x" % a for a in sorted(aerrs)[:8])] if aerrs else dc_after_problems(after)
        sd_bad = dc_sd_problem(b, snap)
        if sd_bad:
            bad.append(sd_bad)
            r["force_needed"] = "the 13 registers changed (this tool never writes them): REBOOT_NEEDED whatever 0x9a11dc reads"
        if bad:
            raise StepFail("; ".join(bad[:4]) + ("; ... %d problems" % len(bad) if len(bad) > 4 else ""))
        r["ok"] = True
    except BaseException as e:
        r["ok"] = False
        r["err"] = " ".join((str(e) if isinstance(e, (StepFail, Refused)) else "%s: %s" % (type(e).__name__, e)).split())
        dc_recover(b, r)


def dc_summary(r: dict, before: dict) -> str:
    after = r["after"] or {}
    src = after if all(a in after for a in BC10) else before
    st0 = "%s/%s" % tuple(hx(before.get(a)) for a in DDLL_ST)
    st1 = "%s/%s" % tuple(hx(after.get(a)) for a in DDLL_ST)
    return "DC summary mark=%s t3_us=%s bit6_self_clear=%s bc10=%s st=%s->%s" % (
        r["mark"] or "none", "-" if r["t3_us"] is None else r["t3_us"], "-" if r["bit6"] is None else 1 - r["bit6"],
        ",".join("%06x" % (src[a] & 0xFFFFFF) for a in BC10), st0, st1)


def dc_after_lines(r: dict) -> list:
    """The progress lines written after the window (everything past the first fsynced line)."""
    t2 = r["t2"]
    lines = []
    if t2:
        lines.append("DC t2 bit31_dropped=%s 9a11dc=%08x 9a0674/78=%08x/%08x [+%d us]"
                     % ("".join("1" if d else "0" for d in r["t2_dropped"]), t2[DDLL], t2[DDLL_ST[0]], t2[DDLL_ST[1]], [e for e in r["ev"] if e[0] == "t2"][-1][3]))
    if r["mark"]:
        lines.append("DC t3 %s %d" % (r["mark"], r["t3_us"]))
    if r["bit6"] is not None:
        lines.append("DC t4 bit6=%d" % r["bit6"])
    if r["t5_wrote"]:
        lines.append("DC t5 wrote 0x88")
    if r["after"] is not None:
        lines.append("DC t6 ddll=%s bc10=%s 9a1010=%s boot0=%s" % (
            ",".join(sorted({hx(r["after"].get(a)) for a in (DDLL,) + DDLL_UNI})), ",".join(hx(r["after"].get(a)) for a in BC10), hx(r["after"].get(DDLL_PHY)), hx(r["after"].get(0))))
    if r["ok"]:
        lines.append("DC result OK")
    else:
        lines.append("DC recover %s" % r["recover"])
        lines.append("DC result FAIL %s %s" % (r["stage"], r["flag"]))
    return lines


def cmd_ddllcal(ctx) -> tuple:
    """ddllcal (SCRIPT-SPEC-DC.md 1.2).  Returns ("ok", None), ("dry", None) or ("refused", why) (a precondition did not hold, nothing was written); a failure past
    T1 prints its STEP_FAIL / DC summary lines and raises StepFail (the 0x88 write back has been tried)."""
    n = ctx.ndiv
    tag = "ddllcal %d" % n
    check_env(ctx.env, (), n)                                         # Precondition -> exit 12
    b = open_bar(ctx, not ctx.dry)
    bad = []
    before, errs = ddll_read_all(b)
    if errs:
        bad.append("unreadable: %s" % " ".join("%06x" % a for a in sorted(errs)[:8]))
    else:
        bad += dc_t0_problems(before)
    snap = None
    try:
        snap = load_snapshot(ctx.snap_path, ctx.env)
    except StepFail as e:
        bad.append("the 13 registers cannot be compared with the snapshot: %s" % e)
    if snap is not None:
        sd_bad = dc_sd_problem(b, snap)
        if sd_bad:
            bad.append(sd_bad)
    doc = {"ndiv": n, "bdf": BDF, "time": time.strftime("%F %T"), "dry_run": bool(ctx.dry), "before": ddll_hex(before), "before_errs": {"%06x" % k: v for k, v in errs.items()}}
    if bad:
        doc.update(result="REFUSED", why=bad)
        dump_json(doc, ctx.out)
        return ("refused", " ".join("; ".join(bad[:3]).split()))
    with dc_window():                                                 # both values of the window vetted before the first write
        for reg, val in sorted(DC_PAIRS):
            check_write(reg, val)
    if ctx.dry:
        doc["result"] = "DRYRUN"
        dump_json(doc, ctx.out)
        print("  (dry run) %06x <- %08x (T1), then %06x <- %08x (T5); preconditions hold, nothing is written" % (DDLL, DDLL_CAL, DDLL, DDLL_T0))
        return ("dry", None)
    dump_json(doc, ctx.out)                                           # the T0 reads are on disk before the window opens (rewritten after it)
    progress_line(ctx.progress, "DC t1 about to write 0x9a11dc <- 0xc8")
    r = {"stage": "t0", "maybe_written": False, "ok": False, "err": None, "flag": None, "recover": None, "recover_read": None, "ev": [], "poll": [], "poll_over": 0,
         "mark": None, "mark_seen_us": None, "force_needed": None, "t3_us": None, "t3_end_us": None, "bit6": None, "t1": None, "t2": {}, "t2_dropped": [], "t5_wrote": False, "after": None, "after_errs": None}
    gc_was = gc.isenabled()
    gc.disable()
    ctx.dc_mask = (SIGMASK_HOOKS[0](),)                               # review L1: SIGTERM / SIGINT / SIGHUP stay blocked through the window, its way out, the records and the last line;
    try:                                                              # execute() lets them through after the last line (a pending one then takes effect)
        with dc_window():
            dc_steps(b, snap, r)
    finally:
        if gc_was:
            gc.enable()
    doc.update(result="OK" if r["ok"] else "FAIL", stage=r["stage"], flag=r["flag"], error=r["err"], mark=r["mark"], mark_seen_us=r["mark_seen_us"], t3_us=r["t3_us"], t3_end_us=r["t3_end_us"],
               bit6=r["bit6"], bit6_self_clear=None if r["bit6"] is None else 1 - r["bit6"], t2_bit31_dropped=r["t2_dropped"],
               after=ddll_hex(r["after"] or {}), after_errs={"%06x" % k: v for k, v in (r["after_errs"] or {}).items()}, recover=r["recover"], recover_read=r["recover_read"], recover_wait_us=r.get("recover_wait_us"),
               poll=[[t, bits, "%08x" % s0, "%08x" % s1, "%08x" % b0] for t, bits, s0, s1, b0 in r["poll"]], poll_over=r["poll_over"],
               events=[[lab, "%06x" % reg, "%08x" % v, t] for lab, reg, v, t in r["ev"]])

    def write_json():
        with open(ctx.out, "w") as fh:
            json.dump(doc, fh, indent=1)
    for what, fn in (("the JSON file", write_json), ("the progress lines", lambda: progress_lines(ctx.progress, dc_after_lines(r)))):
        try:
            fn()
        except OSError as e:                                          # the card is already out of the window: a warning, not a verdict
            print("WARNING: %s could not be written: %s" % (what, e))
    if r["ok"]:
        print(dc_summary(r, before))
        return ("ok", None)
    print("STEP_FAIL %s %s: %s %s" % (tag, r["stage"], r["err"], r["flag"]))
    print(dc_summary(r, before))
    raise StepFail("%s %s" % (r["stage"], r["flag"]))


# ---------------------------------------------------------------------------------------------- phywbase (read only) / phyw (SCRIPT-SPEC-PW.md)
def pw_rd(b, reg: int) -> int:
    if reg not in PW_READ_OK and reg not in PW_R13_OK:
        raise Refused("read of %06x refused: not in the phyw table" % reg)
    return b.rd(reg)


def pw_read(b, addrs) -> tuple:
    """(values, errs): the words of `addrs` in their order; a word that cannot be read (a bus error) is in errs, never a 0."""
    vals, errs = {}, {}
    for reg in addrs:
        try:
            vals[reg] = pw_rd(b, reg)
        except SystemExit as e:
            errs[reg] = str(e.code)
    return vals, errs


def pw_target(base: int, n: int) -> int:
    """base times 65 over N, rounded half up, integers only (877.5 MHz is 65 x 13.5 MHz, so 877.5 over N x 13.5 MHz is 65 over N)."""
    return (base * 65 + n // 2) // n


def pw_level_words(base: dict, level) -> dict:
    """The 72 words at `level`: "base" (the boot values) or M (82..97, round(base x 65 / M))."""
    return {a: base[a] if level == "base" else pw_target(base[a], level) for a in PW_ROWS_ADDR}


def pw_levels(base: dict, cur: dict) -> list:
    """The levels all 72 current words fit (base first, then M = 82..97): phyw goes on only when it is exactly one."""
    return [lv for lv in ("base",) + PW_NDIVS if all(cur.get(a) == v for a, v in pw_level_words(base, lv).items())]


def pw_zero_problems(regs: dict) -> list:
    """The 81 check words are 0 and PMC_BOOT_0 is the GV100's (a word that was not read is not judged here)."""
    bad = ["%06x is %08x, expected 0" % (a, regs[a]) for a in PW_ZERO_ADDR if regs.get(a, 0) != 0]
    if 0 in regs and regs[0] != BOOT0:
        bad.append("PMC_BOOT_0 is %08x, expected %08x" % (regs[0], BOOT0))
    return bad


def pw_base_problems(regs: dict) -> list:
    """phywbase: each of the 72 words 0x80..0x1ff (the upper 16 bits 0), the 81 check words 0, PMC_BOOT_0 = GV100."""
    bad = ["%06x is %08x, expected 0x%04x..0x%04x" % (a, regs[a], PW_BASE_LO, PW_BASE_HI) for a in PW_ROWS_ADDR if a in regs and not PW_BASE_LO <= regs[a] <= PW_BASE_HI]
    return bad + pw_zero_problems(regs)


def pw_words_doc(regs: dict) -> dict:
    return {"%06x" % a: "%08x" % regs[a] for a in PW_ROWS_ADDR if a in regs}


def pw_zeros_doc(regs: dict) -> dict:
    return {"%06x" % a: "%08x" % regs[a] for a in PW_ZERO_ADDR if a in regs}


def pw_short(items, n=3) -> str:
    return "; ".join(items[:n]) + ("; ... %d problems" % len(items) if len(items) > n else "")


def cmd_phywbase(bar, env, out: str) -> None:
    """Read only (SCRIPT-SPEC-PW.md 1.2): the 72 + 9 + 72 words of PW_READ and PMC_BOOT_0 into a JSON file.  The environment of the boot clock (check_env: a Precondition = exit 12, no file);
    a word that is wrong or cannot be read makes "ok" false and the command fail (the file is written anyway)."""
    check_env(env, (), BOOT_NDIV)
    regs, errs = pw_read(bar, PW_READ)
    bad = ["unreadable: %s" % " ".join("%06x" % a for a in sorted(errs)[:8])] if errs else []
    bad += pw_base_problems(regs)
    dump_json({"boot_id": env.boot_id(), "time": time.strftime("%F %T"), "metered_mhz": float(env.metered()), "ok": not bad,
               "words": pw_words_doc(regs), "zeros": pw_zeros_doc(regs), "boot0": hx(regs.get(0)), "errs": ["%06x: %s" % (a, v) for a, v in sorted(errs.items())], "why": bad}, out)
    print("phywbase: %d words read, %d unreadable, ok=%s -> %s" % (len(regs), len(errs), not bad, out))
    if bad:
        raise StepFail(pw_short(bad))


def pw_load_base(path, env) -> tuple:
    """(words, why): the 72 words of the phywbase file `path` (address -> value), or (None, why) when it is unreadable, not ok, of another boot or lacks a word."""
    try:
        with open(path) as fh:
            doc = json.load(fh)
    except (OSError, ValueError, TypeError) as e:
        return None, "the base file %s cannot be read: %s" % (path, e)
    if not isinstance(doc, dict) or doc.get("ok") is not True:
        return None, "the base file %s is not ok (\"ok\" is not true)" % path
    if doc.get("boot_id") != env.boot_id():
        return None, "the base file %s is of another boot (%s)" % (path, doc.get("boot_id"))
    words, ws = {}, doc.get("words")
    for a in PW_ROWS_ADDR:
        s = ws.get("%06x" % a) if isinstance(ws, dict) else None
        if not isinstance(s, str) or re.fullmatch(r"[0-9a-fA-F]{8}", s) is None:
            return None, "the base file %s has no valid word %06x" % (path, a)
        words[a] = int(s, 16)
        if not PW_BASE_LO <= words[a] <= PW_BASE_HI:
            return None, "the base file %s has word %06x = %08x, outside 0x%x..0x%x (phywbase takes only these)" % (path, a, words[a], PW_BASE_LO, PW_BASE_HI)
    return words, None


def pw_range_problems(tgt: dict) -> list:
    """The targets (address -> value) that are outside 0x40..0x1ff: phyw writes nothing then."""
    outside = [a for a in PW_ROWS_ADDR if not PW_T_LO <= tgt[a] <= PW_T_HI]
    return ["%d targets are outside 0x%x..0x%x, first %06x -> 0x%x" % (len(outside), PW_T_LO, PW_T_HI, outside[0], tgt[outside[0]])] if outside else []


def pw_state_name(b, snap) -> tuple:
    """(name, why): the first of the known states (PW_STATES) the 13 registers are in, checked by `verify` (step_verify, its listing swallowed); else (None, why)."""
    whys = []
    for name, stage in PW_STATES:
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                step_verify(b, snap, stage, False)
            return name, None
        except (StepFail, Refused, SystemExit) as e:
            whys.append("%s: %s" % (name, " ".join(str(e.code if isinstance(e, SystemExit) else e).split())[:60]))
    return None, "the 13 registers are in none of the known states (%s): %s" % (" ".join(n for n, _ in PW_STATES), whys[0] if whys else "")


def pw_observe(b) -> dict:
    """Everything phyw looks at, in one read: the 72 + 9 + 72 words and PMC_BOOT_0 (PW_READ), the 13 registers (PW_R13_READ)."""
    regs, errs = pw_read(b, PW_READ)
    r13, errs13 = pw_read(b, PW_R13_READ)
    errs.update(errs13)
    return {"regs": regs, "r13": r13, "errs": errs}


def pw_other_problems(obs: dict, r13_before: dict) -> list:
    """What must hold whatever the 72 words did: nothing unreadable, the 81 check words 0, PMC_BOOT_0 the GV100's, the 13 registers as before."""
    bad = ["unreadable: %s" % " ".join("%06x" % a for a in sorted(obs["errs"])[:8])] if obs["errs"] else []
    bad += pw_zero_problems(obs["regs"])
    moved = [a for a in PW_R13_READ if obs["r13"].get(a) != r13_before.get(a)]
    if moved:
        bad.append("%d of the 13 registers changed, first %06x %s -> %s" % (len(moved), moved[0], hx(r13_before.get(moved[0])), hx(obs["r13"].get(moved[0]))))
    return bad


def pw_counts(obs: dict, rows) -> tuple:
    """(at the target, at the old value, other) of the 72 rows."""
    t = sum(1 for a, _, tg in rows if obs["regs"].get(a) == tg)
    p = sum(1 for a, pv, _ in rows if obs["regs"].get(a) == pv)
    return t, p, sum(1 for a, pv, tg in rows if obs["regs"].get(a) not in (pv, tg))


def pw_obs_doc(obs) -> dict:
    if obs is None:
        return None
    return {"words": pw_words_doc(obs["regs"]), "zeros": pw_zeros_doc(obs["regs"]), "boot0": hx(obs["regs"].get(0)),
            "r13": {"%06x" % a: hx(v) for a, v in obs["r13"].items()}, "errs": {"%06x" % a: v for a, v in obs["errs"].items()}}


def pw_write_judge(b, rows, before: dict, r: dict) -> None:
    """W1 and W2 (inside pw_window): the 72 posted writes in table order, 1 ms, the reads.  Sets r["result"] to OK / NOTWRITABLE; anything else raises StepFail (-> the way out)."""
    r["stage"] = "w1"
    for a, prev, tgt in rows:
        r["maybe_written"] = True
        try:
            b.raw_wr(a, tgt)
        except Refused:
            if r["n_written"] == 0:                                   # the guard refused the first write: nothing reached the card
                r["maybe_written"] = False
            raise
        r["n_written"] += 1
    r["stage"] = "w2"
    WAIT_HOOKS[0](PW_WAIT_S)
    obs = pw_observe(b)
    r["after"] = obs
    others = pw_other_problems(obs, before["r13"])
    n_t, n_p, n_o = pw_counts(obs, rows)
    if not others and n_t == len(rows):
        r["result"] = "OK"
    elif not others and n_p == len(rows):
        r["result"] = "NOTWRITABLE"
    else:
        raise StepFail("%d of %d words at the target, %d at the old value, %d other%s" % (n_t, len(rows), n_p, n_o, "; " + pw_short(others) if others else ""))


def pw_recover(b, rows, before: dict, r: dict) -> None:
    """The way out after a stop past the first write: the 72 old values written back (each tried, also when one raised), 1 ms, read.  REBOOT_NOT_NEEDED only when the 72 words are back
    at their old values, the 81 check words are 0, PMC_BOOT_0 is the GV100's and the 13 registers are as before; anything else, or a word that cannot be read, is REBOOT_NEEDED."""
    if not r["maybe_written"]:
        r["flag"], r["recover"] = "REBOOT_NOT_NEEDED", "nothing was written"
        return
    notes, ok, failed = [], False, 0
    for a, prev, _ in rows:
        try:
            b.raw_wr(a, prev)
        except BaseException as e:
            failed += 1
            if len(notes) < 3:
                notes.append("write %06x %s: %s" % (a, type(e).__name__, " ".join(str(e).split())[:60]))
    if failed:
        notes.append("%d of %d writes failed" % (failed, len(rows)))
    try:
        WAIT_HOOKS[0](PW_WAIT_S)
        obs = pw_observe(b)
        r["recover_obs"] = obs
        bad = pw_other_problems(obs, before["r13"])
        n_t, n_p, n_o = pw_counts(obs, rows)
        if n_p != len(rows):
            bad.append("%d of %d words are not back at their old value" % (len(rows) - n_p, len(rows)))
        if bad:
            notes.append("read back after 1 ms: " + pw_short(bad, 4))
        ok = not bad
    except BaseException as e:
        notes.append("read %s: %s" % (type(e).__name__, " ".join(str(e).split())[:80]))
    r["flag"] = "REBOOT_NOT_NEEDED" if ok else "REBOOT_NEEDED"
    r["recover"] = "; ".join(notes) or "the 72 old values written, after 1 ms the 72 words, the 81 check words, PMC_BOOT_0 and the 13 registers are as before"


def pw_steps(b, ctx, rows, level, tlevel, before: dict, r: dict) -> None:
    """W0 .. W2 and the way out (signals blocked, gc off).  Fills `r`; nothing is raised."""
    try:
        r["stage"] = "w0"
        progress_line(ctx.progress, "PW w1 about to write %d words level=%s -> %s" % (len(rows), level, tlevel))
        with pw_window(rows):
            try:
                pw_write_judge(b, rows, before, r)
            except BaseException as e:
                r["result"] = "FAIL"
                r["err"] = " ".join((str(e) if isinstance(e, (StepFail, Refused)) else "%s: %s" % (type(e).__name__, e)).split())
                pw_recover(b, rows, before, r)
    except BaseException as e:                                        # before the first write: the progress line, or the window itself
        if r["result"] is None:
            r["result"] = "FAIL"
            r["err"] = " ".join((str(e) if isinstance(e, (StepFail, Refused)) else "%s: %s" % (type(e).__name__, e)).split())
            r["flag"], r["recover"] = "REBOOT_NOT_NEEDED", "nothing was written"


def pw_summary(level, tlevel, rows) -> str:
    ratios = [tg / pv for _, pv, tg in rows if pv]
    return "PW summary level=%s->%s changed=%d min_ratio=%.4f max_ratio=%.4f" % (level, tlevel, sum(1 for _, pv, tg in rows if pv != tg), min(ratios), max(ratios))


def pw_after_lines(r: dict, rows, before: dict) -> list:
    """The progress lines written after the writes (everything past the first fsynced line)."""
    lines = []
    if r["after"] is not None:
        n_t, n_p, n_o = pw_counts(r["after"], rows)
        lines.append("PW w2 at_target=%d at_before=%d other=%d problems=%d" % (n_t, n_p, n_o, len(pw_other_problems(r["after"], before["r13"]))))
    if r["recover"] is not None:
        lines.append("PW recover %s" % r["recover"])
    lines.append("PW result OK" if r["result"] == "OK" else "PW result NOTWRITABLE" if r["result"] == "NOTWRITABLE" else "PW result FAIL %s %s" % (r["stage"], r["flag"]))
    return lines


def cmd_phyw(ctx) -> tuple:
    """phyw (SCRIPT-SPEC-PW.md 1.3).  Returns ("ok" | "notwritable" | "nothing" | "dry", None) or ("refused", why) (a precondition did not hold, nothing was written); a failure past the first
    write prints its STEP_FAIL / PW summary lines and raises StepFail (the old values have been written back, REBOOT_NEEDED | REBOOT_NOT_NEEDED)."""
    n, back = ctx.ndiv, bool(ctx.back)
    tag = "phyw %d" % n
    check_env(ctx.env, (), n)                                         # Precondition -> exit 12
    b = open_bar(ctx, not ctx.dry)
    bad = []
    base, why = pw_load_base(ctx.base, ctx.env)
    if why:
        bad.append(why)
    regs, errs = pw_read(b, PW_READ)
    r13, errs13 = pw_read(b, PW_R13_READ)
    errs.update(errs13)
    if errs:
        bad.append("unreadable: %s" % " ".join("%06x" % a for a in sorted(errs)[:8]))
    else:
        bad += pw_zero_problems(regs)
    snap, state = None, None
    try:
        snap = load_snapshot(ctx.snap_path, ctx.env)
    except StepFail as e:
        bad.append("the 13 registers cannot be compared with the snapshot: %s" % e)
    if snap is not None:
        state, why = pw_state_name(b, snap)
        if why:
            bad.append(why)
    level, tlevel, tgt = None, "base" if back else n, None
    if base is not None and not errs:
        lvs = pw_levels(base, {a: regs[a] for a in PW_ROWS_ADDR})
        if len(lvs) == 1:
            level = lvs[0]
        else:
            bad.append("the 72 words are at no level of the base file (base, or round(base x 65 / M) for M = 82..97): some have changed since the base was read" if not lvs
                       else "the 72 words fit %d levels of the base file (%s): the level is not clear" % (len(lvs), " ".join(map(str, lvs))))
    if base is not None:
        tgt = pw_level_words(base, tlevel)
        bad += pw_range_problems(tgt)
    before = {"regs": regs, "r13": r13, "errs": errs}
    doc = {"ndiv": n, "back": back, "bdf": BDF, "time": time.strftime("%F %T"), "boot_id": ctx.env.boot_id(), "dry_run": bool(ctx.dry), "base_file": ctx.base,
           "state": state, "level": None if level is None else str(level), "target_level": str(tlevel), "before": pw_obs_doc(before)}
    if bad:
        doc.update(result="REFUSED", why=bad)
        dump_json(doc, ctx.out)
        return ("refused", " ".join("; ".join(bad[:3]).split()))
    rows = tuple((a, regs[a], tgt[a]) for a in PW_ROWS_ADDR)
    with pw_window(rows):                                             # all 144 pairs of the window vetted before the first write
        for a, prev, t in rows:
            check_write(a, t)
            check_write(a, prev)
    doc["rows"] = [["%06x" % a, "%08x" % prev, "%08x" % t] for a, prev, t in rows]
    if all(prev == t for _, prev, t in rows):
        doc["result"] = "NOTHING_TO_WRITE"
        dump_json(doc, ctx.out)
        print(pw_summary(level, tlevel, rows))
        return ("nothing", None)
    if ctx.dry:
        doc["result"] = "DRYRUN"
        dump_json(doc, ctx.out)
        for a, prev, t in rows:
            print("  (dry run) %06x %08x -> %08x" % (a, prev, t))
        print(pw_summary(level, tlevel, rows))
        return ("dry", None)
    dump_json(doc, ctx.out)                                           # the reads are on disk before the first write (rewritten after the window)
    r = {"stage": "w0", "maybe_written": False, "n_written": 0, "result": None, "err": None, "flag": None, "recover": None, "after": None, "recover_obs": None}
    gc_was = gc.isenabled()
    gc.disable()
    ctx.dc_mask = (SIGMASK_HOOKS[0](),)                               # SIGTERM / SIGINT / SIGHUP stay blocked from before the first write until the last line is printed (execute() lets them through then)
    try:
        pw_steps(b, ctx, rows, level, tlevel, before, r)
    finally:
        if gc_was:
            gc.enable()
    doc.update(result=r["result"], stage=r["stage"], flag=r["flag"], error=r["err"], n_written=r["n_written"], after=pw_obs_doc(r["after"]), recover=r["recover"], recover_after=pw_obs_doc(r["recover_obs"]))

    def write_json():
        with open(ctx.out, "w") as fh:
            json.dump(doc, fh, indent=1)
    for what, fn in (("the JSON file", write_json), ("the progress lines", lambda: progress_lines(ctx.progress, pw_after_lines(r, rows, before)))):
        try:
            fn()
        except OSError as e:                                          # the card is already out of the window: a warning, not a verdict
            print("WARNING: %s could not be written: %s" % (what, e))
    if r["result"] == "FAIL":
        print("STEP_FAIL %s %s: %s %s" % (tag, r["stage"], r["err"], r["flag"]))
        print(pw_summary(level, tlevel, rows))
        raise StepFail("%s %s" % (r["stage"], r["flag"]))
    print(pw_summary(level, tlevel, rows))
    return ("ok" if r["result"] == "OK" else "notwritable", None)


def cmd_phydiff(pa: str, pb: str) -> None:
    try:
        a, b = json.load(open(pa)), json.load(open(pb))
    except (OSError, ValueError) as e:
        raise StepFail("cannot read the phyread files: %s" % e)
    ra, rb = a["regs"], b["regs"]
    keys = sorted(set(ra) | set(rb))
    diff = 0
    print("A = %s %s metered %s   B = %s %s metered %s" % (a.get("bdf"), a.get("pci"), a.get("metered_mhz"), b.get("bdf"), b.get("pci"), b.get("metered_mhz")))
    for k in keys:
        va, vb = ra.get(k), rb.get(k)
        if va != vb:
            diff += 1
            print("  %s  A %s  B %s  DIFF" % (k, va or "(none)", vb or "(none)"))
    print("%d registers compared, %d differ, %d equal" % (len(keys), diff, len(keys) - diff))


# ---------------------------------------------------------------------------------------------- driver
class Ctx:
    def __init__(self, env, bar, snap_path, dry, repeat=1, interval_ms=0, allow_pids=(), bdf=BDF, arg2=None, ndiv=BOOT_NDIV, progress=None,
                 pg_bar=None, seconds=None, out=None, baseline=False, envcheck=None, base=None, back=False):
        self.base, self.back = base, back                                  # phyw --base <phywbase file> [--back]
        self.seconds, self.out, self.baseline = seconds, out, baseline     # kwatch --seconds N --out <file> [--baseline]
        self.envcheck = envcheck                                           # kstep --envcheck <file> (written by the envcheck command)
        self.env, self.bar, self.snap_path, self.dry = env, bar, snap_path, dry
        self.repeat, self.interval_ms, self.allow_pids, self.bdf, self.arg2 = repeat, interval_ms, tuple(allow_pids), bdf, arg2
        self.ndiv, self.progress, self.pg_bar = ndiv, progress, pg_bar     # pg_bar: factory of a read-only reader of the PG500 (pgcheck, apply sd)


def finish(name: str, rc: int, reason: str = "", note: str = "") -> int:
    reason = " ".join(str(reason).split())
    print("STAGE2_STEP %s %s" % (name, ("OK" + (" " + note if note else "")) if rc == 0 else "FAIL " + reason))
    sys.stdout.flush()
    return rc


def finish_refused(name: str, what: str) -> int:
    print("STAGE2_STEP %s REFUSED %s" % (name, what))
    sys.stdout.flush()
    return EXIT_REFUSED_GEN


STEPS = {"s1": step_s1, "s2": step_s2, "s3": step_s3, "s4": step_s4, "s5b": step_s5b, "s5b-back": step_s5b_back}


def open_bar(ctx: Ctx, writes: bool):
    return Guarded(ctx.bar(writes))


def execute(cmd: str, arg, ctx: Ctx) -> int:
    try:
        return execute_cmd(cmd, arg, ctx)
    finally:
        held = getattr(ctx, "dc_mask", None)                          # ddllcal blocks the signals before its window and keeps them blocked until its last line is printed
        if held is not None:
            ctx.dc_mask = None
            SIGMASK_HOOKS[1](held[0])


def execute_cmd(cmd: str, arg, ctx: Ctx) -> int:
    name = cmd if cmd != "verify" else "verify-" + str(arg)
    if cmd == "apply":
        name = str(arg)
    if cmd == "kstep":
        name = "kstep-%s" % arg
    if cmd == "ddllcal":
        name = "ddllcal %d" % ctx.ndiv
    if cmd == "phyw":
        name = "%s %d" % ("phyw-back" if ctx.back else "phyw", ctx.ndiv)
    try:
        if cmd == "ddllread":                                        # read only, no other precondition than the card's id (like phyread)
            if not arg or ctx.bdf not in (BDF, PG_BDF) or ctx.ndiv != BOOT_NDIV:
                return 2
            cmd_ddllread(ctx.bar(False), ctx.env, ctx.bdf, arg)
            return finish(name, 0)
        if cmd == "ddllcal":                                         # SCRIPT-SPEC-DC.md 1.2: the only writer of 0x9a11dc
            if arg or ctx.arg2 or ctx.bdf != BDF or ctx.allow_pids or ctx.ndiv not in DC_NDIVS or not ctx.out or (not ctx.dry and not ctx.progress):
                return 2
            res, why = cmd_ddllcal(ctx)
            if res == "refused":
                return finish_refused(name, why)
            if res == "dry":
                print("STAGE2_STEP %s DRYRUN" % name)
                sys.stdout.flush()
                return 0
            return finish(name, 0)
        if cmd == "phywbase":                                        # read only (SCRIPT-SPEC-PW.md 1.2): the environment of the boot clock, then the 72 + 9 + 72 words
            if not arg or ctx.arg2 or ctx.bdf != BDF or ctx.allow_pids or ctx.ndiv != BOOT_NDIV:
                return 2
            cmd_phywbase(ctx.bar(False), ctx.env, arg)
            return finish(name, 0)
        if cmd == "phyw":                                            # SCRIPT-SPEC-PW.md 1.3: the only writer of the 72 PHY words
            if arg or ctx.arg2 or ctx.bdf != BDF or ctx.allow_pids or ctx.ndiv not in PW_NDIVS or not ctx.out or not ctx.base or (not ctx.dry and not ctx.progress):
                return 2
            res, why = cmd_phyw(ctx)
            if res == "refused":
                return finish_refused(name, why)
            if res == "dry":
                print("STAGE2_STEP %s DRYRUN" % name)
                sys.stdout.flush()
                return 0
            if res == "notwritable":
                print("STAGE2_STEP %s NOTWRITABLE" % name)
                sys.stdout.flush()
                return EXIT_NOTWRITABLE
            return finish(name, 0, note="nothing-to-write" if res == "nothing" else "")
        if cmd == "kwatch":                                          # read only, no precondition; its last line is KWATCH OK / HALTED / FAIL
            if not ctx.out or (not ctx.baseline and (not ctx.seconds or not 1 <= ctx.seconds <= 3600)):
                return 2
            try:
                bar = open_bar(ctx, False)
            except SystemExit as e:                                  # PMC_BOOT_0 unreadable when the BAR is opened
                if e.code == "usage":
                    return 2
                return kwatch_unreadable(ctx.out, "open", e.code, ctx.baseline)
            return cmd_kwatch(bar, ctx.seconds, ctx.out, ctx.baseline)
        if cmd == "envcheck":                                        # the nvidia-smi checks, with limits, before the quiet time of a window
            if not arg:
                return 2
            rc = cmd_envcheck(ctx.env, arg)
            return finish(name, 0) if rc == 0 else finish(name, rc, "RM_HUNG" if rc == EXIT_RM_HUNG else "not OK: see %s" % arg)
        if cmd == "verify-boot":                                     # read only, no ECC / unit / flag precondition (see cmd_verify_boot)
            return cmd_verify_boot(open_bar(ctx, False), ctx.env)
        if cmd == "pgcheck":                                         # read only: the PG500's 13 sd registers
            cmd_pgcheck(ctx)
            return finish("pgcheck", 0)
        ok = (cmd in STEPS or (cmd == "snapshot" and arg) or (cmd == "verify" and arg in ("s0", "s1", "s2", "s3", "s4", "s5b", "sd"))
              or (cmd == "phyread" and arg) or (cmd == "fbparead" and arg) or (cmd == "auditread" and arg) or (cmd == "phydiff" and arg and ctx.arg2) or (cmd == "apply" and arg == "sd")
              or (cmd == "verify" and arg in K_VERIFY_STAGES + ("k6",)) or (cmd == "kstep" and arg and (arg in K_HANDS or arg in K_QHANDS or arg in K_PHANDS or arg.startswith("krw:"))) or (cmd == "kread" and arg))
        if ctx.ndiv != BOOT_NDIV and not (cmd in ("snapshot", "verify", "kstep") or (cmd == "apply" and arg == "sd")):
            ok = False                                               # --ndiv belongs to snapshot / verify / apply sd / kstep only
        if not ok:
            raise SystemExit("usage")
        if cmd == "apply":
            res, why = cmd_apply_sd(ctx)
            if res == "refused":
                return finish_refused(name, why)
            return finish(name, 0, note="dry-run" if ctx.dry else "")
        if cmd == "kstep":
            res, why = cmd_kstep(ctx, arg)
            if res == "refused":
                return finish_refused(name, why)
            return finish(name, 0, note="dry-run" if ctx.dry else "")
        if cmd == "kread":                                           # read only, like fbparead
            cmd_kread(ctx.bar(False), ctx.env, ctx.bdf, arg)
            return finish(name, 0)
        if cmd == "phydiff":
            cmd_phydiff(arg, ctx.arg2)
            return finish(name, 0)
        if cmd == "phyread":
            cmd_phyread(ctx.bar(False), ctx.env, ctx.bdf, arg)
            return finish(name, 0)
        if cmd == "fbparead":                                        # read only, like phyread
            cmd_fbparead(ctx.bar(False), ctx.env, ctx.bdf, arg)
            return finish(name, 0)
        if cmd == "auditread":                                       # read only, like fbparead
            cmd_auditread(ctx.bar(False), ctx.env, ctx.bdf, arg)
            return finish(name, 0)
        check_env(ctx.env, ctx.allow_pids, ctx.ndiv)
        writes = cmd in STEPS and not ctx.dry
        b = open_bar(ctx, writes)
        if cmd == "snapshot":
            s = read_snapshot(b, ctx.env)
            bad = snapshot_problems(s["regs"], s["uni"], s["pci"], s["pll"], s["pll"], s["errs"], ctx.ndiv)
            if bad:
                dump_snapshot(s, arg + ".rejected", ctx.ndiv)
                raise StepFail("snapshot differs from the expected values (saved as %s.rejected): %s" % (arg, "; ".join(bad[:3])))
            dump_snapshot(s, arg, ctx.ndiv)
            print("saved %d registers (+16 unicast for %d of them, PLL x16) to %s" % (len(s["regs"]), len(s["uni"]), arg))
        else:
            snap = load_snapshot(ctx.snap_path, ctx.env)
            if cmd == "verify":
                step_verify(b, snap, arg, ctx.dry)
            else:
                STEPS[cmd](b, snap, ctx.dry, repeat=ctx.repeat, interval_ms=ctx.interval_ms)
        return finish(name, 0, note="dry-run" if ctx.dry and cmd in STEPS else "")
    except Precondition as e:
        return finish(name, EXIT_PRECONDITION, "precondition: %s" % e)
    except (Refused, StepFail) as e:
        return finish(name, 1, e)
    except SystemExit as e:
        if e.code == "usage":
            return 2
        return finish(name, 1, e.code)
    except Exception as e:                                           # nothing here may end without the last line
        return finish(name, 1, "%s: %s" % (type(e).__name__, e))


# ---------------------------------------------------------------------------------------------- selftest
LITERAL_ROWS = {
    "s1": [(0x9A0290, 0x14414D2D, 0x144F9537), (0x9A0294, 0x30A40395, 0x30C44395), (0x9A029C, 0x24002108, 0x24002708), (0x9A02A0, 0x46C20068, 0x46C28068)],
    "s2": [(0x9A0338, 0x003000E0, 0x003000E0), (0x9A0330, 0x0010008F, 0x0010008F), (0x9A0334, 0x0020009E, 0x0020009E)],
    "s3": [(0x9A0298, 0x850F0911, 0x85120A11), (0x9A0330, 0x0010008F, 0x00100092), (0x9A0338, 0x003000E0, 0x003000E7)],
    "s4": [(0x9A0294, 0x30C44395, 0x30C44419), (0x9A0334, 0x0020009E, 0x002000BF)],
    "s5b": [(0x9A0294, 0x30C44419, 0x30C44415)],
    "s5b-back": [(0x9A0294, 0x30C44415, 0x30C44419)],
}
LITERAL_STATE = {   # CONFIG0..4 + MR1..3 after each stage: C0 C1 C2 C3 C4 MR1 MR2 MR3
    "s0": (0x14414D2D, 0x30A40395, 0x850F0911, 0x24002108, 0x46C20068, 0x0010008F, 0x0020009E, 0x003000E0),
    "s1": (0x144F9537, 0x30C44395, 0x850F0911, 0x24002708, 0x46C28068, 0x0010008F, 0x0020009E, 0x003000E0),
    "s2": (0x144F9537, 0x30C44395, 0x850F0911, 0x24002708, 0x46C28068, 0x0010008F, 0x0020009E, 0x003000E0),
    "s3": (0x144F9537, 0x30C44395, 0x85120A11, 0x24002708, 0x46C28068, 0x00100092, 0x0020009E, 0x003000E7),
    "s4": (0x144F9537, 0x30C44419, 0x85120A11, 0x24002708, 0x46C28068, 0x00100092, 0x002000BF, 0x003000E7),
    "s5b": (0x144F9537, 0x30C44415, 0x85120A11, 0x24002708, 0x46C28068, 0x00100092, 0x002000BF, 0x003000E7),
    "s5b-back": (0x144F9537, 0x30C44419, 0x85120A11, 0x24002708, 0x46C28068, 0x00100092, 0x002000BF, 0x003000E7),
}
LITERAL_PAIRS = {(0x9A0290, 0x144F9537), (0x9A0294, 0x30C44395), (0x9A0294, 0x30C44419), (0x9A0294, 0x30C44415), (0x9A0298, 0x85120A11),
                 (0x9A029C, 0x24002708), (0x9A02A0, 0x46C28068), (0x9A0330, 0x0010008F), (0x9A0330, 0x00100092), (0x9A0334, 0x0020009E),
                 (0x9A0334, 0x002000BF), (0x9A0338, 0x003000E0), (0x9A0338, 0x003000E7)}
# real output copies (sub PC, 2026-11-28) for the parsers
REAL_STATUS = ("found V100-PCIE-32GB\n23:00.0 · V100-PCIE-32GB · 877.5 MHz · unchanged · metered 877.5\n"
               "2d:00.0 · V100-PG500-216 · 1107.0 MHz (NDIV 82) · metered 1107.0\n")
REAL_PIDS_NONE = "\n==============NVSMI LOG==============\n\nGPU 00000000:23:00.0\n    Processes                                          : None\n"
REAL_PIDS_SOME = ("GPU 00000000:23:00.0\n    Processes\n        Process ID                         : 4242\n            Type                   : C\n"
                  "            Name                   : ./hbmres\n        Process ID                         : 777\n            Type                   : G\n")


def _refuses(fn, *args) -> bool:
    """True only when the guard itself refused (Refused); any other outcome - accepted, or a lower layer stopping - is False."""
    try:
        fn(*args)
    except Refused:
        return True
    except SystemExit:
        return False
    return False


def _raises(fn, exc) -> bool:
    try:
        fn()
    except exc:
        return True
    except BaseException:
        return False
    return False


def selftest() -> int:
    global ECC_EXPECT_PATH
    saved_ecc_path, ECC_EXPECT_PATH = ECC_EXPECT_PATH, "/nonexistent/gpuoc-ecc"   # the self-test is of the ECC-off series; the ECC-on checks are below
    try:
        return selftest_body()
    finally:
        ECC_EXPECT_PATH = saved_ecc_path


def selftest_ecc_expect() -> list:
    """The ECC-on additions (2026-12-04): a missing file = Disabled; Enabled wants MR4 0x00400003 and 0x9a0470 0x41; check_env / envcheck compare with it."""
    global ECC_EXPECT_PATH
    import tempfile
    bad, saved = [], ECC_EXPECT_PATH
    try:
        ECC_EXPECT_PATH = "/nonexistent/gpuoc-ecc"
        if ecc_expect() != "Disabled":
            bad.append("a missing file is not Disabled")
        with tempfile.NamedTemporaryFile("w", delete=False, suffix=".ecc") as f:
            f.write("Enabled\n")
        ECC_EXPECT_PATH = f.name
        if ecc_expect() != "Enabled":
            bad.append("Enabled is not read")
        with open(f.name, "w") as g:
            g.write("enabled\n")
        if ecc_expect() != "Disabled":
            bad.append("anything but Enabled must be Disabled")
        os.unlink(f.name)
    finally:
        ECC_EXPECT_PATH = saved
    return bad


def selftest_body() -> int:
    res = {"n": 0, "bad": []}

    def check(desc, cond):
        res["n"] += 1
        if not cond:
            res["bad"].append(desc)

    wlog = []                                  # the `writes` argument of every bar() the driver asked for
    rt_ev = []                                    # ("on" | "off", number of writes done so far) from the real-time hooks
    cur = [None]
    saved_hooks = list(RT_HOOKS)
    RT_HOOKS[:] = [lambda: rt_ev.append(("on", len(cur[0].log))), lambda: rt_ev.append(("off", len(cur[0].log)))]
    sync_ev = []                                  # number of writes done so far, at each sync before the sd window
    saved_sync = list(SYNC_HOOKS)
    SYNC_HOOKS[:] = [lambda: sync_ev.append(len(cur[0].log))]
    sig_ev, wait_ev = [], []                      # ("block", writes) / ("unblock", writes, mask) and (seconds, writes) of the sd window
    saved_sig, saved_wait = list(SIGMASK_HOOKS), list(WAIT_HOOKS)
    SIGMASK_HOOKS[:] = [lambda: (sig_ev.append(("block", len(cur[0].log))), "oldmask")[1], lambda old: sig_ev.append(("unblock", len(cur[0].log), old))]
    WAIT_HOOKS[:] = [lambda s_: wait_ev.append((s_, len(cur[0].log)))]

    def run(cmd, arg, fake, env=None, snap="", dry=False, **kw):
        buf = io.StringIO()
        cur[0] = fake
        ctx = Ctx(env or FakeEnv(), lambda w: (wlog.append(w), fake)[1], snap, dry, **kw)
        with contextlib.redirect_stdout(buf):
            rc = execute(cmd, arg, ctx)
        return rc, (buf.getvalue().strip().splitlines() or ["(no output)"])[-1]

    def run_full(cmd, arg, fake, env=None, snap="", **kw):
        buf = io.StringIO()
        cur[0] = fake
        ctx = Ctx(env or FakeEnv(), lambda w: (wlog.append(w), fake)[1], snap, False, **kw)
        with contextlib.redirect_stdout(buf):
            rc = execute(cmd, arg, ctx)
        return rc, buf.getvalue()

    import tempfile
    tmp = tempfile.mkdtemp(prefix="stage2-selftest-")
    sp = os.path.join(tmp, "snap.json")
    SEQ = ("s1", "s2", "s3", "s4")

    def fresh(mut=None, upto=(), repeat=1):
        f = FakeBar0()
        run("snapshot", sp, f)
        for st in upto:
            rc, last = run(st, None, f, snap=sp, repeat=repeat)
            assert rc == 0, (st, last)
        f.log.clear()
        if mut:
            mut(f)
        return f

    def poke(f, reg, val):
        f.r[reg] = val
        for i in range(NFBPA):
            f.r[unicast(reg, i)] = val

    # ---- the tables, against literal values (not against each other)
    check("ROWS equal the literal rows", {k: [tuple(r) for r in v] for k, v in ROWS.items()} == LITERAL_ROWS)
    check("ORDER is s1..s5b-back", ORDER == ("s1", "s2", "s3", "s4", "s5b", "s5b-back"))
    for st, lit in LITERAL_STATE.items():
        check("state after %s equals the literal state" % st, tuple(state_after(st)[r] for r in STATE_REGS) == lit)
    check("MR_ALLOWED literal", MR_ALLOWED == {0x9A0330: {0x8F, 0x92}, 0x9A0334: {0x9E, 0xBF}, 0x9A0338: {0xE0, 0xE7}})
    check("WRITE_OK literal (CONFIG0..4, MR1..3)", WRITE_OK == {0x9A0290, 0x9A0294, 0x9A0298, 0x9A029C, 0x9A02A0, 0x9A0330, 0x9A0334, 0x9A0338})
    check("ALLOWED_PAIRS literal (13 pairs)", set(ALLOWED_PAIRS) == LITERAL_PAIRS and len(ALLOWED_PAIRS) == 13)
    cands = {v for s in CONFIG_ALLOWED.values() for v in s} | {v for _, v in LITERAL_PAIRS} | {0x30A40419, 0x85120911, 0x14414D2D}
    for n in range(16):
        for p in range(256):
            cands |= {(n << 20) | p, (n << 20) | p | 0x100, (n << 20) | p | 0x1000000}
    for layer, fn in (("both layers", check_write), ("form layer alone", check_form)):
        acc = set()
        for r in list(range(0x9A0000, 0x9A1000, 4)) + [0x988000, 0x900330, 0x930334, 0x15B4]:
            for v in cands:
                try:
                    fn(r, v)
                    acc.add((r, v))
                except Refused:
                    pass
        check("brute force: %s accept exactly the 13 pairs (%d)" % (layer, len(acc)), acc == LITERAL_PAIRS)
    acc = {(r, v) for r in sorted(WRITE_OK) + [MR0, MR4] for v in cands if (r, v) in ALLOWED_PAIRS}
    check("pair layer alone accepts exactly the 13 pairs", acc == LITERAL_PAIRS and all(
        _refuses(check_pair, r, v) for r in (MR0, MR4, 0x988000) for v in (0x00100092, 0x144F9537)))
    check("the 0x30a40419 path is gone", (0x9A0294, 0x30A40419) not in ALLOWED_PAIRS)
    check("no read address is in 0x988000..0x98bfff",
          not any(NO_READ[0] <= a < NO_READ[1] for a in list(S0_REGS) + list(PLL_CFG) + list(PLL_COEFF) + list(PHY_READ)
                  + [unicast(r, i) for r in UNI_REGS for i in range(NFBPA)]))
    check("S0 includes 0x9a0470 and 0x9a1004", ECC_REG1 in S0_REGS and ECC_REG2 in S0_REGS)
    check("UNITS literal: the 4 llama-server units, hbm-oc, v100-phase and the transient v100-tune (no night-tune.timer)",
          UNITS == ("llama-server", "llama-server-fn", "llama-server-tp", "llama-server-pg", "hbm-oc", "v100-phase", "v100-tune"))
    check("S4 limits literal: SCHED_FIFO 50, 5 TIMING1_GEN reads", RT_PRIO == 50 and S4_GEN_READS == 5)
    check("BOOT_GEN1 literal 0x17051118 and the model's GEN1 at boot", BOOT_GEN1 == 0x17051118 and boot_state()[G1] == BOOT_GEN1)
    check("phyread table: 71 words of 0x9a1000..0x9a12ff + 8 others", len(PHY_READ) == 79 and len(set(PHY_READ)) == 79
          and all(0x9A1000 <= a <= 0x9A12FF for a in PHY_1000) and len(PHY_1000) == 71)

    # ---- GEN model (literal values)
    base = {G0: 0x2114D02E, G1: 0x17051118, G2: 0x06050B11}
    sr0 = dict(BOOT_STATE)
    sr0.update(base)
    for st, g in (("s1", (0x28195038, 0x17051118, 0x06060D12)), ("s2", (0x28195038, 0x17051118, 0x06060D12)),
                  ("s3", (0x28195038, 0x1A051218, 0x06060D12)), ("s4", (0x28195038, 0x1B05131B, 0x06060D12)),
                  ("s5b", (0x28195038, 0x1B051317, 0x06060D12))):
        m = model(sr0, st)
        check("model %s TIMING0/1/2_GEN known fields" % st, tuple(m[x] for x in GEN) == g)
    check("gen_model reproduces the PG500 GEN1 0x1b05131b from the PG500 CONFIG values",
          gen_model(base, {r: BOOT_STATE[r] for r in WRITABLE}, {C0: 0x114F9537, C1: 0x30C44419, C2: 0x85120A11, C3: 0x24002729, C4: 0x46C28068})[G1] == 0x1B05131B)

    # ---- the guard, on entry
    inner = FakeBar0()
    g = Guarded(inner)
    for reg in (MR0, MR4, MR15, 0x9A0340, 0x9A02B4, 0x9A02F4, 0x9A02A4, 0x9A031C, 0x9A0310, 0x9A11DC, 0x988000, 0x9A0000, 0x15B4):
        check("guard refuses address %06x" % reg, _refuses(g.wr, reg, 0x00100092))
    for reg, val, why in ((MR2, 0x001000BF, "MR2 with number 1"), (MR2, 0x003000BF, "MR2 with number 3"), (MR3, 0x007000E7, "MR7 form"),
                          (MR1, 0x00000092, "MR1 without number"), (MR2, 0x002000BC, "MR2 value not allowed"),
                          (MR3, 0x003000E1, "MR3 value not allowed"), (MR1, 0x00100090, "MR1 value not allowed"),
                          (MR2, 0x002010BF, "MR2 bits 19:8 set"), (MR2, 0x012000BF, "MR2 bits 31:24 set"),
                          (MR1, 0x002000BF, "MR1 address with MR2 value"), (MR1, 0x00100080, "MR1 payload 0x80"),
                          (MR2, 0x00200080, "MR2 payload 0x80"), (MR3, 0x00300080, "MR3 payload 0x80"),
                          (MR1, 0x0010009E, "MR1 with an MR2 payload")):
        check("guard refuses " + why, _refuses(g.wr, reg, val))
    for reg, val in ((C0, 0x14414D2C), (C2, 0x850F0911), (C2, 0x85120911), (C1, 0x30A40396), (C1, 0x30A40419), (C0, 0x14414D2D)):
        check("guard refuses CONFIG %06x <- %08x" % (reg, val), _refuses(g.wr, reg, val))
    check("the refused writes changed nothing and logged nothing", all(inner.r[r] == BOOT_STATE[r] for r in BOOT_STATE) and not inner.log)
    check("guard refuses raw_wr with a wrong MR number", _refuses(g.raw_wr, MR2, 0x001000BF))
    check("guard refuses raw_wr to an address outside the table", _refuses(g.raw_wr, MR4, 0x00400003))
    try:
        inner.rd(0x988000)
        check("fake BAR0 refuses to read 0x988000", False)
    except SystemExit:
        check("fake BAR0 refuses to read 0x988000", True)
    check("phyread refuses a register outside its table", _refuses(phy_rd, inner, 0x9A0290))
    check("phyread refuses 0x988000", _refuses(phy_rd, inner, 0x988000))

    # ---- normal path: exact write log, every write through the guard, nothing between the S4 writes but one GEN read
    orig_cw = globals()["check_write"]
    calls = []

    def spy(reg, val):
        calls.append((reg, val))
        return orig_cw(reg, val)
    globals()["check_write"] = spy
    try:
        fk = FakeBar0()
        del rt_ev[:]
        rc, last = run("snapshot", sp, fk)
        check("snapshot OK", rc == 0 and last == "STAGE2_STEP snapshot OK")
        for st in ("s1", "verify s1", "s2", "verify s2", "s3", "verify s3", "s4", "verify s4", "s5b", "verify s5b", "s5b-back", "verify s4"):
            cmd, _, arg = st.partition(" ")
            rc, last = run(cmd, arg or None, fk, snap=sp, repeat=2 if cmd == "s2" else 1)
            check("normal path %s -> %s" % (st, last), rc == 0 and last == "STAGE2_STEP %s OK" % (cmd if not arg else "verify-" + arg))
    finally:
        globals()["check_write"] = orig_cw
    seq = [(k, r, v) for k, r, v, _ in fk.log]
    want = [("wr", C0, 0x144F9537), ("wr", C1, 0x30C44395), ("wr", C3, 0x24002708), ("wr", C4, 0x46C28068)]
    want += [("wr", MR3, 0x003000E0), ("wr", MR1, 0x0010008F), ("wr", MR2, 0x0020009E)] * 2
    want += [("wr", C2, 0x85120A11), ("wr", MR1, 0x00100092), ("wr", MR3, 0x003000E7), ("raw", C1, 0x30C44419), ("raw", MR2, 0x002000BF),
             ("wr", C1, 0x30C44415), ("wr", C1, 0x30C44419)]
    check("exact write sequence (order, kind, values)", seq == want)
    raw_idx = [i for i, e in enumerate(fk.log) if e[0] == "raw"]
    check("the S4 pair: MR2 follows CONFIG1 directly", len(raw_idx) == 2 and raw_idx[1] == raw_idx[0] + 1)
    check("between the S4 writes exactly one read: TIMING1_GEN (it changed at once)", len(raw_idx) == 2 and fk.log[raw_idx[1]][3] == [G1])
    check("real-time hooks: on right before the S4 CONFIG1 write, off right after the MR2 write, nowhere else",
          len(raw_idx) == 2 and rt_ev == [("on", raw_idx[0]), ("off", raw_idx[1] + 1)])
    check("every write went through check_write (%d calls = %d writes + the 2 vetting calls of s4)" % (len(calls), len(want)),
          len(calls) == len(want) + 2 and set(calls) == {(r, v) for _, r, v in want})
    check("final CONFIG/MR values as specified",
          (fk.r[C1], fk.r[C2], fk.r[MR1], fk.r[MR2], fk.r[MR3], fk.r[G1]) == (0x30C44419, 0x85120A11, 0x00100092, 0x002000BF, 0x003000E7, 0x1B05131B))
    check("fake unicast copies follow", all(fk.r[unicast(C1, i)] == 0x30C44419 for i in range(NFBPA)))
    rc, last = run("verify", "s3", fk, snap=sp)
    check("verify s3 on the s4 state is FAIL", rc == 1 and "FAIL" in last)

    # ---- order enforcement: a stage writes nothing unless the previous stage is complete
    def nothing_written(f, rc):
        return rc == 1 and not f.log
    f = fresh(upto=("s1",))
    rc, _ = run("s1", None, f, snap=sp)
    check("s1 twice is refused", nothing_written(f, rc))
    f = fresh()
    for st in ("s2", "s3", "s4", "s5b", "s5b-back"):
        rc, _ = run(st, None, f, snap=sp)
        check("%s on the boot state is refused, nothing written" % st, nothing_written(f, rc))
    for st in ("s4", "s5b", "s5b-back"):
        f = fresh(upto=("s1",))
        rc, _ = run(st, None, f, snap=sp)
        check("%s right after s1 is refused" % st, nothing_written(f, rc))
    f = fresh(upto=("s1", "s3"))
    rc, _ = run("s2", None, f, snap=sp)
    check("s2 after s3 is refused", nothing_written(f, rc))
    f = fresh(upto=("s1", "s2"))
    rc, _ = run("s4", None, f, snap=sp)
    check("s4 without s3 is refused (the case the review found)", nothing_written(f, rc))
    f = fresh()
    rc, _ = run("s4", None, f, snap=sp)
    check("s4 on the boot state is refused", nothing_written(f, rc))
    f = fresh(upto=("s1", "s2", "s3", "s4"))
    for st in ("s4", "s3", "s5b-back"):
        rc, _ = run(st, None, f, snap=sp)
        check("%s after s4 is refused" % st, nothing_written(f, rc))
    f = fresh(upto=("s1", "s2", "s3"))
    rc, _ = run("s5b", None, f, snap=sp)
    check("s5b before s4 is refused", nothing_written(f, rc))
    for mreg, mval, st in ((C0, 0x14414D2D, "s2"), (C2, 0x850F0912, "s3"), (MR1, 0x00100092, "s2"), (MR3, 0x003000E7, "s2")):
        f = fresh(lambda f, a=mreg, v=mval: poke(f, a, v), ("s1",))
        rc, _ = run(st, None, f, snap=sp)
        check("%s refused when %06x is %08x (differs from the previous stage's state)" % (st, mreg, mval), nothing_written(f, rc))
    for mreg, mval in ((C1, 0x30C44396), (MR2, 0x002000BF), (C2, 0x85120911), (MR1, 0x0010008F), (MR3, 0x003000E0), (C0, 0x144F9536)):
        f = fresh(lambda f, a=mreg, v=mval: poke(f, a, v), ("s1", "s2", "s3"))
        rc, _ = run("s4", None, f, snap=sp)
        check("s4 refused when %06x is %08x" % (mreg, mval), nothing_written(f, rc))
    f = fresh(lambda f: poke(f, 0x9A02B4, 0x1A051118), ("s1", "s2", "s3"))
    rc, _ = run("s4", None, f, snap=sp)
    check("s4 refused when TIMING1_GEN is not the s3 value", nothing_written(f, rc))
    f = fresh()
    rc, _ = run("s1", None, f, snap=sp, dry=True)
    check("dry-run s1 OK and writes nothing", rc == 0 and not f.log and f.r[C0] == BOOT_STATE[C0])
    for st in ("s2", "s3", "s4"):
        f = fresh()
        rc, _ = run(st, None, f, snap=sp, dry=True)
        check("dry-run %s on the wrong state is refused" % st, rc == 1)
    f = fresh(upto=("s1", "s2", "s3"))
    rc, last = run("s4", None, f, snap=sp, dry=True)
    check("dry-run s4 OK, nothing written", rc == 0 and not f.log and "dry-run" in last)

    # ---- one row at a time: the 'before' value
    for stage in ORDER:
        for row in ROWS[stage]:
            f = FakeBar0()
            poke(f, row[0], row[1] ^ 0x1)
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    write_row(Guarded(f), row, False)
                check("write_row refuses %s %06x when the value is not 'before'" % (stage, row[0]), False)
            except StepFail:
                check("write_row refuses %s %06x when the value is not 'before'" % (stage, row[0]), not f.log)
    # ---- S2 repeat
    f = fresh(upto=("s1",))
    rc, _ = run("s2", None, f, snap=sp, repeat=3)
    check("s2 --repeat 3 writes 9 rows in the order MR3, MR1, MR2", rc == 0 and [(e[1]) for e in f.log] == [MR3, MR1, MR2] * 3)
    f = fresh(upto=("s1",))
    rc, _ = run("s2", None, f, snap=sp, repeat=100)
    check("s2 --repeat 100 is allowed (300 writes)", rc == 0 and len(f.log) == 300)
    f = fresh(upto=("s1",))
    rc, _ = run("s2", None, f, snap=sp, repeat=101)
    check("s2 --repeat 101 is refused", nothing_written(f, rc))
    rc, _ = run("s2", None, fresh(upto=("s1",)), snap=sp, repeat=0)
    check("s2 --repeat 0 is refused", rc == 1)

    # ---- S3 / S4 internal checks
    f = fresh(upto=("s1", "s2"))
    f.freeze_gen = True
    rc, last = run("s3", None, f, snap=sp)
    check("s3 stops after CONFIG2 when tW2P is not 26, MR1/MR3 not written", rc == 1 and [e[1] for e in f.log] == [C2] and "tW2P" in last)
    f = fresh(upto=("s1", "s2", "s3"))
    f.freeze_gen = True
    del rt_ev[:]
    rc, last = run("s4", None, f, snap=sp)
    check("s4 stops after CONFIG1 when tR2W did not change, MR2 not written", rc == 1 and [(e[0], e[1]) for e in f.log] == [("raw", C1)] and "MR2 NOT written" in last)
    check("s4 tR2W never changes: TIMING1_GEN was read %d times (no pause), nothing else" % S4_GEN_READS, f._reads == [G1] * 5 and "5 reads" in last)
    check("s4 tR2W failure: real-time priority was given back (also after the exception)", rt_ev == [("on", 0), ("off", 1)])
    # the GEN refresh arrives late: the re-reads wait for it; after 5 reads without a change MR2 stays unwritten
    for lag, ok_, why in ((0, True, "at once"), (1, True, "after 1 stale read"), (2, True, "after 2 stale reads"), (4, True, "on the 5th read"),
                          (5, False, "after 5 stale reads (never within 5 reads)")):
        f = fresh(upto=("s1", "s2", "s3"))
        f.gen_lag = lag
        del rt_ev[:]
        rc, last = run("s4", None, f, snap=sp)
        if ok_:
            check("s4 with the TIMING1_GEN refresh %s: both writes, %d reads in between" % (why, lag + 1),
                  rc == 0 and [(e[0], e[1]) for e in f.log] == [("raw", C1), ("raw", MR2)] and f.log[1][3] == [G1] * (lag + 1)
                  and rt_ev == [("on", 0), ("off", 2)])
        else:
            check("s4 with the TIMING1_GEN refresh %s: MR2 not written" % why,
                  rc == 1 and [(e[0], e[1]) for e in f.log] == [("raw", C1)] and f._reads == [G1] * 5 and "MR2 NOT written" in last)
    # real-time priority cannot be set: nothing is written at all, and nothing is given back
    f = fresh(upto=("s1", "s2", "s3"))
    del rt_ev[:]

    def _no_rt():
        raise StepFail("cannot set SCHED_FIFO 50 (test): nothing written")
    saved_on = RT_HOOKS[0]
    RT_HOOKS[0] = _no_rt
    try:
        rc, last = run("s4", None, f, snap=sp)
    finally:
        RT_HOOKS[0] = saved_on
    check("s4 stops before the first write when SCHED_FIFO cannot be set", rc == 1 and not f.log and "SCHED_FIFO" in last and rt_ev == [])
    f = fresh(upto=("s1", "s2", "s3"))
    del rt_ev[:]
    rc, last = run("s4", None, f, snap=sp, dry=True)
    check("dry-run s4 does not touch the scheduler", rc == 0 and rt_ev == [] and not f.log)
    # the real hooks, with a stand-in for os.sched_setscheduler
    _keys = ("sched_setscheduler", "SCHED_FIFO", "SCHED_OTHER", "sched_param")
    _saved = {k: getattr(os, k, None) for k in _keys}
    _rec = []
    try:
        os.sched_setscheduler = lambda pid, pol, prm: _rec.append((pid, pol, prm))
        os.SCHED_FIFO, os.SCHED_OTHER = 1, 0
        os.sched_param = lambda p: ("param", p)
        rt_enter()
        rt_leave()
        check("rt_enter / rt_leave: SCHED_FIFO 50 for this process, then SCHED_OTHER", _rec == [(0, 1, ("param", 50)), (0, 0, ("param", 0))])

        def _deny(pid, pol, prm):
            raise PermissionError("denied")
        os.sched_setscheduler = _deny
        try:
            rt_enter()
            check("rt_enter refuses (StepFail) when the scheduler call is denied", False)
        except StepFail:
            check("rt_enter refuses (StepFail) when the scheduler call is denied", True)
        _w = io.StringIO()
        with contextlib.redirect_stdout(_w):
            rt_leave()                                               # a failure here is only a warning
        check("rt_leave only warns when the scheduler call is denied", "WARNING" in _w.getvalue())
    finally:
        for _k, _v in _saved.items():
            if _v is None:
                if hasattr(os, _k):
                    delattr(os, _k)
            else:
                setattr(os, _k, _v)
    f = fresh(upto=("s1", "s2", "s3"))
    f.skip_uni = {3}
    rc, last = run("s4", None, f, snap=sp)
    check("s4 FAIL when partition 3 does not take the pair", rc == 1 and "partition" in last)
    f = fresh(upto=("s1", "s2"))
    f.skip_uni = {7}
    rc, last = run("s3", None, f, snap=sp)
    check("s3 FAIL when partition 7 does not take CONFIG2 (stops at the first write)", rc == 1 and "every partition" in last and [e[1] for e in f.log] == [C2])
    f = fresh()
    f.skip_uni = {7}
    rc, last = run("s1", None, f, snap=sp)
    check("s1 FAIL when partition 7 does not take the write", rc == 1 and "every partition" in last)

    # ---- verify: known fields, unknown bits, unicast
    f = fresh(upto=("s1",))
    f.r[unicast(C0, 9)] ^= 1
    rc, last = run("verify", "s1", f, snap=sp)
    check("verify s1 FAIL on a unicast mismatch", rc == 1)
    f = fresh()
    f.freeze_gen = True
    run("s1", None, f, snap=sp)
    rc, last = run("verify", "s1", f, snap=sp)
    check("verify s1 FAIL when TIMING0_GEN did not follow (known fields)", rc == 1)
    f = fresh(upto=("s1", "s2", "s3"))
    poke(f, G1, 0x17051118)
    rc, _ = run("verify", "s3", f, snap=sp)
    check("verify s3 FAIL when tW2P stays 23", rc == 1)
    f = fresh(upto=("s1", "s2", "s3", "s4"))
    poke(f, G1, 0x1B05121B)
    rc, _ = run("verify", "s4", f, snap=sp)
    check("verify s4 FAIL when TIMING1_GEN is not 0x1b05131b", rc == 1)
    # the literal GEN1 check on its own (the model made to agree with anything): the formula is only an estimate
    f = fresh(upto=("s1", "s2", "s3", "s4"))
    poke(f, G1, 0x1B05121B)
    orig_gm = globals()["gen_model"]
    globals()["gen_model"] = lambda base_gen, cfg0, cfgk, _f=f: {g: _f.r[g] for g in GEN}
    try:
        rc, _ = run("verify", "s4", f, snap=sp)
    finally:
        globals()["gen_model"] = orig_gm
    check("verify s4: the literal TIMING1_GEN 0x1b05131b is checked even when the model agrees", rc == 1)
    # layer isolation: with need_prev made a no-op, s4's own 'before' checks (both rows, before the first write) must still stop it
    orig_np = globals()["need_prev"]
    globals()["need_prev"] = lambda b, snap, stage: None
    try:
        for mreg, mval in ((MR2, 0x002000BF), (C1, 0x30C44396)):
            f = fresh(lambda f, a=mreg, v=mval: poke(f, a, v), ("s1", "s2", "s3"))
            rc, _ = run("s4", None, f, snap=sp)
            check("s4's own before-check refuses when %06x is %08x (need_prev disabled), nothing written" % (mreg, mval), rc == 1 and not f.log)
    finally:
        globals()["need_prev"] = orig_np
    f = fresh(upto=("s1",))
    poke(f, G0, f.r[G0] | 0x200)
    rc, _ = run("verify", "s1", f, snap=sp)
    check("verify s1 FAIL when an unexplained bit (GEN0 bit 9) moved", rc == 1)
    f = fresh(upto=("s1",))
    poke(f, G2, (f.r[G2] & 0x00FFFFFF) | 0x07000000)
    rc, _ = run("verify", "s1", f, snap=sp)
    check("verify s1 FAIL when TIMING2_GEN[31:24] changed after s1 (the log shows it stays 0x06)", rc == 1)
    for st in ("s3", "s4"):
        f = fresh(upto=("s1", "s2", "s3") + (("s4",) if st == "s4" else ()))
        poke(f, G2, (f.r[G2] & 0x00FFFFFF) | 0x07000000)
        rc, last = run("verify", st, f, snap=sp)
        check("verify %s accepts TIMING2_GEN[31:24] = 0x07 (PG500 value) and notes it" % st, rc == 0)
        poke(f, G2, (f.r[G2] & 0x00FFFFFF) | 0x09000000)
        rc, _ = run("verify", st, f, snap=sp)
        check("verify %s FAIL when TIMING2_GEN[31:24] = 0x09" % st, rc == 1)

    # ---- snapshot expectations
    for what, mut in (("MR3 is not 0xe0", lambda f: poke(f, MR3, 0x003000E7)), ("0x9a031c != 0", lambda f: poke(f, 0x9A031C, 1)),
                      ("0x9a11dc != 0x88", lambda f: poke(f, 0x9A11DC, 0x48)), ("0x9a1010 != 0x7ffff", lambda f: poke(f, 0x9A1010, 0x7FFFE)),
                      ("MR4 is the ECC-on value", lambda f: poke(f, MR4, 0x00400003)), ("0x9a0470 != 0", lambda f: poke(f, ECC_REG1, 1)),
                      ("CONFIG3 unexpected", lambda f: poke(f, C3, 0x24002109)),
                      ("a PLL COEFF is not 0x14102", lambda f: f.r.__setitem__(PLL_COEFF[5], 0x14103)),
                      ("a PLL is not locked", lambda f: f.r.__setitem__(PLL_CFG[2], 0)),
                      ("CONFIG0 unicast 5 differs", lambda f: f.r.__setitem__(unicast(C0, 5), 0x14414D2C)),
                      ("MR2 unicast 11 differs", lambda f: f.r.__setitem__(unicast(MR2, 11), 0x002000BF)),
                      ("MR1 unicast 0 differs", lambda f: f.r.__setitem__(unicast(MR1, 0), 0x00100092)),
                      ("a register reads as a bus error", lambda f: f.r.__setitem__(0x9A0390, 0xBAD00000))):
        f = FakeBar0()
        mut(f)
        out = sp + ".t"
        rc, last = run("snapshot", out, f)
        check("snapshot FAIL when %s" % what, rc == 1 and "FAIL" in last and not os.path.exists(out))
    rc, last = run("snapshot", sp + ".t2", FakeBar0(), env=FakeEnv(pci_id="10de:20b0"))
    check("snapshot refuses another device (12)", rc == 12)
    f = fresh(upto=("s1",))
    rc, last = run("snapshot", sp + ".s1", f)
    check("a stage-1 state is accepted by the snapshot (and s1 on it is refused)", rc == 0 and run("s1", None, f, snap=sp + ".s1")[0] == 1 and not f.log)
    # a snapshot of another boot is refused
    f = fresh()
    rc, _ = run("s1", None, f, env=FakeEnv(boot_id="other"), snap=sp)
    check("a snapshot from another boot is refused", nothing_written(f, rc))
    doc = json.load(open(sp))
    doc["regs"]["9a0330"] = "00100092"
    json.dump(doc, open(sp + ".bad", "w"))
    rc, _ = run("s2", None, fresh(upto=("s1",)), snap=sp + ".bad")
    check("a snapshot with MR1 != 0x8f is rejected", rc == 1)
    rc, _ = run("s2", None, fresh(upto=("s1",)), snap=os.path.join(tmp, "missing.json"))
    check("a missing snapshot is FAIL", rc == 1)

    # ---- preconditions (exit 12, nothing written)
    for what, env in (("a compute/graphics process on the V100", FakeEnv(pids=[1234])),
                      ("the clock is not the boot clock", FakeEnv(metered="1107.0")),
                      ("ECC mode Enabled", FakeEnv(ecc="Enabled")),
                      ("v100-phase active", FakeEnv(units_active=["v100-phase"])),
                      ("hbm-oc active", FakeEnv(units_active=["hbm-oc"])),
                      ("llama-server-pg active", FakeEnv(units_active=["llama-server-pg"])),
                      ("v100-tune (the tune queue's transient unit) active", FakeEnv(units_active=["v100-tune"])),
                      ("the gpu-maint flag missing", FakeEnv(gpu_maint=False)),
                      ("wrong PCI id", FakeEnv(pci_id="10de:1db4"))):
        f = fresh()
        rc, last = run("s1", None, f, env=env, snap=sp)
        check("precondition: %s -> 12, no write" % what, rc == 12 and not f.log and "FAIL" in last)
    rc, _ = run("verify", "s1", fresh(), env=FakeEnv(ecc="Enabled"), snap=sp)
    check("verify also checks the preconditions", rc == 12)
    f = fresh()
    rc, _ = run("s1", None, f, env=FakeEnv(pids=[4242]), snap=sp, allow_pids=(4242,))
    check("--allow-pid lets the resident process through", rc == 0)
    f = fresh()
    rc, _ = run("s1", None, f, env=FakeEnv(pids=[4242, 5]), snap=sp, allow_pids=(4242,))
    check("--allow-pid does not let another process through", rc == 12 and not f.log)

    # ---- the real readers' parsers on copies of real output
    check("parse_metered: the V100 line of a two-card status", parse_metered(REAL_STATUS) == "877.5")
    check("parse_metered: the PG500 line", parse_metered(REAL_STATUS, PG_BDF) == "1107.0")
    check("parse_metered: no line -> None", parse_metered("found V100\n") is None)
    check("parse_metered: two lines for the card -> None", parse_metered(REAL_STATUS + REAL_STATUS.splitlines()[1] + "\n") is None)
    check("parse_metered: an error text -> None", parse_metered("v100-unlock: needs root to reach the GPU registers") is None)
    # ---- RealEnv.metered / clock_of ask `v100-unlock status --card <bdf>` (the status of both cards fails with rc 1 now and then: the PG500 row is garbled); a fake sh stands in for the command
    vu_seen_ = []
    vu_rows_ = {"23:00.0": "23:00.0 \u00b7 V100-PCIE-32GB \u00b7 877.5 MHz \u00b7 unchanged \u00b7 metered 877.5",
                "2d:00.0": "2d:00.0 \u00b7 V100-PG500-216 \u00b7 1107.0 MHz (NDIV 82) \u00b7 metered 1107.0"}

    def fake_vu_(cmd, timeout=30):
        vu_seen_.append(list(cmd))
        if "--card" not in cmd:                           # both cards: rc 1, the second row carries a garbled value
            return 1, "found V100-PCIE-32GB\n" + vu_rows_["23:00.0"] + "\n2d:00.0 \u00b7 V100-PG500-216 \u00b7 1107.0 MHz (NDIV 82) \u00b7 metered 129041.8"
        return 0, "found V100-PCIE-32GB\n" + vu_rows_[cmd[cmd.index("--card") + 1][5:]]
    sh_sv_ = globals()["sh"]
    globals()["sh"] = fake_vu_
    try:
        got_m_ = RealEnv().metered()
        seen_m_ = list(vu_seen_)
        del vu_seen_[:]
        got_c_ = (RealEnv().clock_of(BDF), RealEnv().clock_of(PG_BDF))
        seen_c_ = list(vu_seen_)
        del vu_seen_[:]
        globals()["sh"] = lambda cmd, timeout=30: (1, "v100-unlock: needs root")
        raised_m_ = _raises(RealEnv().metered, Precondition)
        none_c_ = RealEnv().clock_of(BDF)
    finally:
        globals()["sh"] = sh_sv_
    check("RealEnv.metered asks `v100-unlock status --card 0000:23:00.0` (the V100's row only): the garbled PG500 row of the plain call does not matter, the result is 877.5, one call",
          got_m_ == "877.5" and seen_m_ == [["/usr/local/sbin/v100-unlock", "status", "--card", "0000:23:00.0"]] and BDF == "0000:23:00.0")
    check("RealEnv.clock_of(bdf) asks `v100-unlock status --card <bdf>` with its own bdf: the V100 gives 877.5, the PG500 (0000:2d:00.0) gives 1107.0, one call each",
          got_c_ == ("877.5", "1107.0") and seen_c_ == [["/usr/local/sbin/v100-unlock", "status", "--card", "0000:23:00.0"], ["/usr/local/sbin/v100-unlock", "status", "--card", "0000:2d:00.0"]] and PG_BDF == "0000:2d:00.0")
    check("RealEnv.metered raises Precondition and RealEnv.clock_of gives None when the command fails (rc 1)", raised_m_ and none_c_ is None)
    check("parse_pids_q: Processes : None", parse_pids_q(REAL_PIDS_NONE) == [])
    check("parse_pids_q: compute and graphics entries", parse_pids_q(REAL_PIDS_SOME) == [4242, 777])
    check("parse_pids_q: an error text -> None", parse_pids_q("Unable to determine the device handle") is None)
    check("parse_pids_csv: empty / pids / error text", parse_pids_csv("") == [] and parse_pids_csv("12, python\n34, x\n") == [12, 34]
          and parse_pids_csv("No devices were found") is None)

    # ---- phyread / phydiff
    pa, pb = os.path.join(tmp, "pa.json"), os.path.join(tmp, "pb.json")
    f = FakeBar0()
    rc, last = run("phyread", pa, f)
    check("phyread V100 OK", rc == 0 and last == "STAGE2_STEP phyread OK" and len(json.load(open(pa))["regs"]) == 79)
    poke(f, 0x9A1010, 0x7FBFF)
    f.r[0x15B4] = 0x55
    rc, _ = run("phyread", pb, f, bdf=PG_BDF)
    check("phyread PG500 OK", rc == 0)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = execute("phydiff", pa, Ctx(FakeEnv(), None, "", False, arg2=pb))
    check("phydiff finds the 2 differing registers", rc == 0 and "2 differ" in buf.getvalue())
    rc, last = run("phyread", pb + "x", f, env=FakeEnv(pci_id="10de:1db4"))
    check("phyread refuses a card that is neither V100 nor PG500 (12)", rc == 12)
    rc, _ = run("phyread", pb + "y", f, env=FakeEnv(ecc="Enabled", pids=[1], units_active=["hbm-oc"], metered="1107.0"))
    check("phyread needs no other precondition (production running)", rc == 0)
    f2 = FakeBar0()
    f2.r[0x9A10A8] = 0xBAD00000
    rc, last = run("phyread", pb + "z", f2)
    check("phyread with an unreadable word is FAIL (not a 0)", rc == 1)

    # ---- verify s0 (stage2-run.sh checks the two CUDA tools before s1; s0 = the snapshot itself)
    f = fresh()
    rc, last = run("verify", "s0", f, snap=sp)
    check("verify s0 on the boot state is OK", rc == 0 and last == "STAGE2_STEP verify-s0 OK")
    f = fresh(upto=("s1",))
    rc, _ = run("verify", "s0", f, snap=sp)
    check("verify s0 FAIL once s1 was written", rc == 1)

    # ---- verify-boot (read only: after the ECC-on reboot, are CONFIG0..4 / MR1..3 / TIMING1_GEN back at the boot values?)
    n0 = len(wlog)
    f = FakeBar0()
    rc, out = run_full("verify-boot", None, f)
    check("verify-boot OK on the boot state: exit 0, last line OK, nothing written, the bar opened read-only",
          rc == 0 and out.strip().splitlines()[-1] == "STAGE2_STEP verify-boot OK" and not f.log and wlog[n0:] == [False])
    rc, _ = run("verify-boot", None, FakeBar0(), env=FakeEnv(ecc="Enabled", gpu_maint=False, units_active=["hbm-oc", "llama-server"],
                                                            metered="1107.0", pids=[1]))
    check("verify-boot has no ECC / unit / flag / clock precondition (production state)", rc == 0)
    f = fresh(upto=("s1",))
    rc, out = run_full("verify-boot", None, f)
    check("verify-boot after s1 (CONFIG0 0x144f9537 ...): exit 1, FAIL line, address / expected / actual listed, nothing written",
          rc == 1 and out.strip().splitlines()[-1].startswith("STAGE2_STEP verify-boot FAIL") and "DIFF 9a0290 (broadcast) expected 14414d2d actual 144f9537" in out
          and "DIFF 900290 (unicast 0) expected 14414d2d actual 144f9537" in out and not f.log)
    for st in ("s3", "s4"):
        f = fresh(upto=("s1", "s2", "s3", "s4") if st == "s4" else ("s1", "s2", "s3"))
        rc, _ = run("verify-boot", None, f)
        check("verify-boot FAIL on the state left by %s" % st, rc == 1 and not f.log)
    for reg in STATE_REGS:
        f = FakeBar0()
        f.r[reg] ^= 1
        rc, out = run_full("verify-boot", None, f)
        check("verify-boot FAIL (1) when the broadcast %06x differs" % reg, rc == 1 and "DIFF %06x (broadcast)" % reg in out)
        f = FakeBar0()
        f.r[unicast(reg, 9)] ^= 1
        rc, out = run_full("verify-boot", None, f)
        check("verify-boot FAIL (1) when only unicast copy 9 of %06x differs" % reg, rc == 1 and "DIFF %06x (unicast 9)" % unicast(reg, 9) in out)
    f = FakeBar0()
    f.r[G1] ^= 0x100
    rc, out = run_full("verify-boot", None, f)
    check("verify-boot FAIL (1) when TIMING1_GEN differs", rc == 1 and "DIFF 9a02b4 (TIMING1_GEN broadcast) expected 17051118" in out)
    for what, mut in (("a CONFIG0 broadcast read is a bus error", lambda f: f.r.__setitem__(C0, 0xBAD00000)),
                      ("a MR2 unicast read is a bus error", lambda f: f.r.__setitem__(unicast(MR2, 4), 0xBAD00000)),
                      ("TIMING1_GEN reads as a bus error", lambda f: f.r.__setitem__(G1, 0xFFFFFFFF)),
                      ("PMC_BOOT_0 is not a GV100", lambda f: f.r.__setitem__(0, 0x12345678))):
        f = FakeBar0()
        mut(f)
        rc, out = run_full("verify-boot", None, f)
        check("verify-boot exit 2 (unreadable, not equal) when %s" % what, rc == 2 and out.strip().splitlines()[-1].startswith("STAGE2_STEP verify-boot FAIL"))
    f = FakeBar0()
    f.r[C1] ^= 1
    f.r[unicast(C3, 2)] = 0xBAD00000
    rc, _ = run("verify-boot", None, f)
    check("verify-boot: a difference together with an unreadable word is 2, not 1", rc == 2)
    rc, last = run("verify-boot", None, FakeBar0(), env=FakeEnv(pci_id="10de:1db4"))
    check("verify-boot exit 2 on another PCI id", rc == 2 and "FAIL" in last)

    # ======================================================================================== stage sd (oneshot-1309-plan.md 5.1)
    LIT_SD = [(0x9A0290, 0x14414D2D, 0x114F9537), (0x9A029C, 0x24002108, 0x24002729), (0x9A02A0, 0x46C20068, 0x46C28068),
              (0x9A0298, 0x850F0911, 0x85120A11), (0x9A0294, 0x30A40395, 0x30C44419), (0x9A0248, 0x0A1E7444, 0x0A247444),
              (0x9A0250, 0x0BB80081, 0x0BB80091), (0x9A0254, 0x0167574A, 0x01B09F4A), (0x9A0394, 0x00002098, 0x000028C8),
              (0x9A03E4, 0x00000004, 0x00000005), (0x9A0338, 0x003000E0, 0x003000E7), (0x9A0330, 0x0010008F, 0x00100092),
              (0x9A0334, 0x0020009E, 0x002000BF)]
    LIT_SD_AFTER = {r: a for r, _, a in LIT_SD}
    LIT_SD_BEFORE = {r: b_ for r, b_, _ in LIT_SD}
    LIT_WINDOW = ({(r, b_) for r, b_, _ in LIT_SD[:10]} | {(r, a) for r, _, a in LIT_SD}
                  | {(0x9A031C, 0), (0x9A031C, 1), (0x9A0590, 0x80000D07), (0x9A0590, 0x00000D07)})
    check("ROWS_SD equals the 13 literal rows, in order (10 controller rows, then MR3, MR1, MR2)", [tuple(r) for r in ROWS_SD] == LIT_SD)
    check("SD_CTRL / SD_MR / SD_REGS are the 10 + 3 rows", [tuple(r) for r in SD_CTRL] == LIT_SD[:10] and [tuple(r) for r in SD_MR] == LIT_SD[10:]
          and SD_REGS == tuple(r for r, _, _ in LIT_SD))
    check("state_after(sd) is the PG500 column of all 13 registers", state_after("sd") == LIT_SD_AFTER and len(state_after("sd")) == 13)
    check("PREV[sd] is s0, ORDER and ROWS are untouched by sd", PREV["sd"] == "s0" and "sd" not in ORDER and "sd" not in ROWS)
    check("sd constants literal: ALERT 0x9a0590 / SELF_REF 0x9a031c, 0x80000d07 / 0x00000d07, 5 GEN rounds, exit 13, NDIV 65 / 82",
          (ALERT, SELF_REF, ALERT_SET, ALERT_IDLE, SD_GEN_READS, EXIT_REFUSED_GEN, NDIV_CHOICES) == (0x9A0590, 0x9A031C, 0x80000D07, 0x00000D07, 5, 13, (65, 82))
          and GEN_SD == (0x28195038, 0x1B05131B) and GEN2_SD == (0x07060D12, 0x06060D12) and PG_PCI_ID == "10de:1df0")
    check("SD_WINDOW_PAIRS literal (10 before + 13 after)", set(SD_WINDOW_PAIRS) == {p_ for p_ in LIT_WINDOW if p_[0] not in (0x9A031C, 0x9A0590)}
          and len(SD_WINDOW_PAIRS) == 23)
    # the guard: outside apply sd exactly the 13 old pairs, inside exactly the window set; every other address and value refused
    sdvals = {v for _, b_, a in LIT_SD for v in (b_, a)} | {0, 1, 2, 0x80000D07, 0x00000D07, 0x80000D06, 0x00000D08, 0x80000D87, 0x10000D07, 0x80000D17,
                                                              0xFFFFFFFF, 0x00000D0F} | {v for _, v in LITERAL_PAIRS}
    for n_ in range(4):
        for p_ in range(256):
            sdvals |= {(n_ << 20) | p_}
    wacc, oacc = set(), set()
    for r in list(range(0x9A0000, 0x9A1000, 4)) + [0x988000, 0x900330, 0x930334, 0x15B4, 0x9B0590, 0x9A1590]:
        for v in sdvals:
            try:
                check_write(r, v)
                oacc.add((r, v))
            except Refused:
                pass
            SD_ACTIVE[0] = True
            try:
                check_write(r, v)
                wacc.add((r, v))
            except Refused:
                pass
            finally:
                SD_ACTIVE[0] = False
    check("brute force outside apply sd: exactly the 13 old pairs (no sd value, no 0x9a031c, no 0x9a0590)", oacc == LITERAL_PAIRS)
    check("brute force inside the sd window: exactly the window pairs (%d)" % len(wacc), wacc == LIT_WINDOW)
    check("sd_window() opens and closes the guard, also after an exception", SD_ACTIVE[0] is False)
    try:
        with sd_window():
            check("sd_window() is open inside", SD_ACTIVE[0] is True)
            raise KeyError("x")
    except KeyError:
        pass
    check("... and closed again after the exception", SD_ACTIVE[0] is False)
    inner = FakeBar0()
    g = Guarded(inner)
    for reg, val in [(r, a) for r, _, a in LIT_SD[:10]] + [(SELF_REF, 1), (SELF_REF, 0), (ALERT, ALERT_SET), (ALERT, ALERT_IDLE)]:
        if (reg, val) not in LITERAL_PAIRS:
            check("sd write %06x <- %08x refused outside apply sd (Guarded.wr and raw_wr)" % (reg, val), _refuses(g.wr, reg, val) and _refuses(g.raw_wr, reg, val))
    check("outside apply sd the refused sd writes changed and logged nothing", not inner.log and inner.r[ALERT] == ALERT_IDLE and inner.r[SELF_REF] == 0)
    with sd_window():
        for reg, val in sorted(LIT_WINDOW):
            g.wr(reg, val)
        check("inside the window all %d window writes pass the guard" % len(LIT_WINDOW), len(inner.log) == len(LIT_WINDOW))
        n_ = len(inner.log)
        for reg, val, why in ((C0, 0x114F9536, "CONFIG0 one bit off"), (C1, 0x30C44395, "an s1 CONFIG1 value (old table)"), (C1, 0x30C44415, "the s5b CL 21 value"),
                              (0x9A0248, 0x0A247445, "0x9a0248 one bit off"), (0x9A0394, 0x00000000, "0x9a0394 zero"), (0x9A03E4, 6, "0x9a03e4 = 6"),
                              (SELF_REF, 2, "SELF_REF 2"), (SELF_REF, 0x80000000, "SELF_REF bit 31"), (ALERT, 0x80000D06, "ALERT low bits changed"),
                              (ALERT, 0x00000D08, "ALERT idle with another low bit"), (ALERT, 0x80000D87, "ALERT bit 7 added"), (ALERT, 0, "ALERT 0"),
                              (MR1, 0x0010008F, "MR1 V100 value (no MR before value in the window)"), (MR2, 0x0020009E, "MR2 V100 value"),
                              (MR3, 0x003000E0, "MR3 V100 value"), (MR2, 0x002000BE, "MR2 form ok, value not in the table"),
                              (MR1, 0x002000BF, "MR1 address with the MR2 value"), (MR0, 0x00000003, "MR0"), (MR4, 0x00400000, "MR4"), (MR15, 0x00F00000, "MR15"),
                              (0x9A02A4, 0, "0x9a02a4"), (0x9A0258, 0, "0x9a0258"), (0x9A0594, 0x101, "0x9a0594"), (0x9A02F4, 0x10, "0x9a02f4"),
                              (0x9A0310, 1, "0x9a0310"), (0x9A0320, 1, "0x9a0320"), (0x988000, 0x114F9537, "the multicast window"),
                              (0x9B0590, 0x80000D07, "0x9b0590"), (0x15B4, 0, "0x15b4")):
            check("inside the window: %s is refused" % why, _refuses(g.wr, reg, val))
        check("... and none of them reached the card", len(inner.log) == n_)
        saved_wp = globals()["SD_WINDOW_PAIRS"]
        globals()["SD_WINDOW_PAIRS"] = saved_wp | {(MR2, 0x001000BF), (MR3, 0x007000E7), (MR1, 0x00000092), (MR2, 0x002000BC)}
        try:
            for reg, val in ((MR2, 0x001000BF), (MR3, 0x007000E7), (MR1, 0x00000092), (MR2, 0x002000BC)):
                check("inside the window the MR form check still refuses %06x <- %08x even if the pair set held it" % (reg, val), _refuses(g.wr, reg, val))
        finally:
            globals()["SD_WINDOW_PAIRS"] = saved_wp
    # ---- helpers of the apply sd cases
    pcount = [0]
    sd_spy = {"progress": [], "fsync": 0, "fsync_at": [], "calls": []}
    real_progress_lines = globals()["progress_lines"]
    real_fsync = os.fsync

    def spy_fsync(fd):
        sd_spy["fsync"] += 1
        sd_spy["fsync_at"].append(len(cur[0].log))
        return real_fsync(fd)

    def spy_progress(path, texts):
        sd_spy["progress"].append((tuple(t.split()[1] for t in texts), len(cur[0].log)))
        return real_progress_lines(path, texts)

    def sd_env(**kw):
        d = {"metered": "1107.0"}
        d.update(kw)
        return FakeEnv(**d)

    def sd_world(pg=None):
        f = fresh()
        f.strict = True
        f._attempts = 0
        pcount[0] += 1
        return f, (pg if pg is not None else FakeBar0(pg_state())), os.path.join(tmp, "progress-%d.log" % pcount[0])

    def apply_sd(f, pg, pp, env=None, snapfile=None, **kw):
        del rt_ev[:]
        del sync_ev[:]
        sd_spy["progress"] = []
        sd_spy["fsync"] = 0
        sd_spy["fsync_at"] = []
        kw.setdefault("ndiv", 82)
        del sig_ev[:]
        del wait_ev[:]
        globals()["progress_lines"] = spy_progress
        os.fsync = spy_fsync
        try:
            return run_full("apply", "sd", f, env=env or sd_env(), snap=snapfile or sp, progress=pp, pg_bar=lambda: pg, **kw)
        finally:
            globals()["progress_lines"] = real_progress_lines
            os.fsync = real_fsync

    def lastline(out):
        return (out.strip().splitlines() or ["(no output)"])[-1]

    def seq_of(f):
        return [(r, v) for _, r, v, _ in f.log]

    def letters(pp):
        return [ln.split()[1] for ln in open(pp).read().splitlines()]

    def sd_untouched(f):
        return not f.log and not f.violations
    W_ROWS = [(C0, 0x114F9537), (C3, 0x24002729), (C4, 0x46C28068), (C2, 0x85120A11), (C1, 0x30C44419), (0x9A0248, 0x0A247444), (0x9A0250, 0x0BB80091),
              (0x9A0254, 0x01B09F4A), (0x9A0394, 0x000028C8), (0x9A03E4, 0x00000005)]
    W_BACK = [(0x9A03E4, 0x00000004), (0x9A0394, 0x00002098), (0x9A0254, 0x0167574A), (0x9A0250, 0x0BB80081), (0x9A0248, 0x0A1E7444), (C1, 0x30A40395),
              (C2, 0x850F0911), (C4, 0x46C20068), (C3, 0x24002108), (C0, 0x14414D2D)]
    W_MRS = [(MR2, 0x002000BF), (MR1, 0x00100092), (MR3, 0x003000E7)]
    W_OK = [(ALERT, 0x80000D07), (SELF_REF, 1)] + W_ROWS + [(SELF_REF, 0)] + W_MRS + [(ALERT, 0x00000D07)]
    W_ABORT = [(ALERT, 0x80000D07), (SELF_REF, 1)] + W_ROWS + W_BACK + [(SELF_REF, 0), (ALERT, 0x00000D07)]
    TAIL = [(SELF_REF, 0), (ALERT, 0x00000D07)]

    def gen_reads(entry):
        return len([r for r in entry[3] if r in GEN])

    # ---- the happy path
    f, pg, pp = sd_world()
    calls = []
    orig_cw2 = globals()["check_write"]

    def spy2(reg, val):
        calls.append((reg, val, SD_ACTIVE[0]))
        return orig_cw2(reg, val)
    globals()["check_write"] = spy2
    n_w = len(wlog)
    sleeps = []
    real_sleep = time.sleep
    time.sleep = lambda s_: sleeps.append((s_, len(cur[0].log)))
    try:
        rc, out = apply_sd(f, pg, pp)
    finally:
        globals()["check_write"] = orig_cw2
        time.sleep = real_sleep
    check("apply sd: one sleep of 5 ms, right after the self-refresh entry (2 writes done) and before the first row", sleeps == [(0.005, 2)])
    check("apply sd: rc 0, last line 'STAGE2_STEP sd OK' (%s)" % lastline(out), rc == 0 and lastline(out) == "STAGE2_STEP sd OK")
    check("apply sd: exact write order b, c, the 10 rows, f, MR2, MR1, MR3, h (17 writes)", seq_of(f) == W_OK)
    check("apply sd: the three MRS are posted writes (raw), the other 14 go through the bar's write with its PMC_BOOT_0 reads",
          [k for k, _, _, _ in f.log] == ["wr"] * 13 + ["raw"] * 3 + ["wr"])
    check("apply sd: nothing is read between the MRS writes, and after the self-refresh exit only the PMC_BOOT_0 read of the bar and the read back of 0x9a031c",
          [e[3] for e in f.log[13:16]] == [[0, SELF_REF], [], []])
    check("apply sd: a 20 us busy wait right after the self-refresh exit (13 writes done), before the first MRS", wait_ev == [(20e-6, 13)] and SD_TXS_WAIT == 20e-6)
    check("apply sd: SIGTERM / SIGINT / SIGHUP blocked before step b (0 writes) and released after step h (17 writes) with the old mask",
          sig_ev == [("block", 0), ("unblock", 17, "oldmask")])
    check("apply sd: the fake saw no violation (rows only in self-refresh, MRs only after the exit with ALERT set)", f.violations == [])
    check("apply sd: final state = the PG500 column on the broadcast and all 16 unicast copies, SELF_REF 0, ALERT idle",
          all(f.r[r] == a and all(f.r[unicast(r, i)] == a for i in range(NFBPA)) for r, a in LIT_SD_AFTER.items()) and f.r[SELF_REF] == 0 and f.r[ALERT] == ALERT_IDLE)
    check("apply sd: TIMING0..2_GEN follow (0x28195038 / 0x1b05131b / 0x06060d12 on the fake)", (f.r[G0], f.r[G1], f.r[G2]) == (0x28195038, 0x1B05131B, 0x06060D12))
    check("apply sd: the lines a..e each written (and fsynced) right before their step (writes done so far 0,0,1,2,12); f, g, h, pll-cfg and result together after h (17)",
          sd_spy["progress"] == [(("a",), 0), (("b",), 0), (("c",), 1), (("d",), 2), (("e",), 12), (("f", "g", "h", "pll-cfg", "result"), 17)]
          and letters(pp) == list("abcdefgh") + ["pll-cfg", "result"] and open(pp).read().count("\n") == 10)
    check("apply sd: 6 fsyncs - one per line a..e before the step (0,0,1,2,12 writes done) and one after h (17); none between the first write of f (13) and h (16)",
          sd_spy["fsync"] == 6 and sd_spy["fsync_at"] == [0, 0, 1, 2, 12, 17] and not any(13 <= x <= 16 for x in sd_spy["fsync_at"]))
    check("apply sd: the late lines carry a time stamp '[+N us]', the first one (f) +0", [ln for ln in open(pp).read().splitlines() if ln.startswith("SD f")][0].endswith("[+0 us]")
          and all(re.search(r"\[\+\d+ us\]$", ln) for ln in open(pp).read().splitlines() if ln.split()[1] in ("f", "g", "h", "pll-cfg", "result")))
    check("apply sd: the last progress line is 'SD result OK'", open(pp).read().splitlines()[-1].startswith("SD result OK"))
    check("apply sd: every progress line has the form 'SD <letter> <what>'", all(re.match(r"^SD (?:[a-h]|pll-cfg|result) \S", ln) for ln in open(pp).read().splitlines()))
    check("apply sd: SCHED_FIFO on right before step b and off right after step h, sync once before the first write",
          rt_ev == [("on", 0), ("off", 17)] and sync_ev == [0])
    check("apply sd: the bar was opened for writing", wlog[n_w:] and wlog[-1] is True)
    check("apply sd: every write went through check_write inside the window (the 17 writes and the vetting calls)",
          set((r, v) for r, v, _ in calls) >= set(W_OK) and all(a for _, _, a in calls) and len(calls) >= 17 + 17)
    gi = f.log[12]
    check("apply sd: step e read TIMING0..2_GEN once each (3 reads) before the self-refresh exit", gi[:3] == ("wr", SELF_REF, 0) and gen_reads(gi) == 3)
    check("apply sd: the window flag is closed afterwards", SD_ACTIVE[0] is False)
    rc, last = run("verify", "sd", f, env=sd_env(), snap=sp, ndiv=82)
    check("verify sd --ndiv 82 after apply sd: OK", rc == 0 and last == "STAGE2_STEP verify-sd OK")
    rc, last = run("verify", "sd", f, snap=sp)
    check("verify sd at the boot clock (--ndiv 65 default) with the clock metered 877.5 is OK as well (registers only)", rc == 0)
    rc, last = run("verify", "sd", f, env=sd_env(), snap=sp)
    check("verify sd with metered 1107.0 but no --ndiv 82 -> precondition 12", rc == 12)
    rc, last = run("verify", "sd", f, env=FakeEnv(metered="877.5"), snap=sp, ndiv=82)
    check("verify sd --ndiv 82 with the clock metered 877.5 -> precondition 12", rc == 12)
    rc, last = run("verify", "s0", f, env=sd_env(), snap=sp, ndiv=82)
    check("verify s0 after apply sd is FAIL (the 8 registers moved)", rc == 1)
    # the GEN top byte of the PG500 (0x07) is accepted, the sd verify has the literal TIMING values
    for top, ok_ in ((0x07, True), (0x06, True), (0x09, False), (0x05, False)):
        g2 = FakeBar0(dict(f.r))
        poke(g2, G2, (g2.r[G2] & 0x00FFFFFF) | (top << 24))
        rc, last = run("verify", "sd", g2, env=sd_env(), snap=sp, ndiv=82)
        check("verify sd with TIMING2_GEN[31:24] = 0x%02x -> %s" % (top, "OK" if ok_ else "FAIL"), (rc == 0) == ok_)
    for reg, val, why in ((G0, 0x28195039, "TIMING0_GEN bit 0"), (G1, 0x1B05121B, "TIMING1_GEN"), (G0, 0x28195038 | 0x200, "TIMING0_GEN unknown bit 9"),
                          (G2, 0x07060D13, "TIMING2_GEN low byte")):
        g2 = FakeBar0(dict(f.r))
        poke(g2, reg, val)
        rc, last = run("verify", "sd", g2, env=sd_env(), snap=sp, ndiv=82)
        check("verify sd FAIL when %s differs" % why, rc == 1)
    # the literal TIMING values of the sd verify, on their own (the model made to agree with anything): the formula is only an estimate
    for reg, val, why in ((G1, 0x1B05121B, "TIMING1_GEN"), (G0, 0x28195039, "TIMING0_GEN"), (G2, 0x08060D12, "TIMING2_GEN top byte 0x08")):
        g2 = FakeBar0(dict(f.r))
        poke(g2, reg, val)
        orig_gm2 = globals()["gen_model"]
        orig_gp2 = globals()["gen_problems"]
        globals()["gen_model"] = lambda base_gen, cfg0, cfgk, _f=g2: {gg: _f.r[gg] for gg in GEN}
        globals()["gen_problems"] = lambda actual, base, exp, stage: ([], [])
        try:
            rc, _ = run("verify", "sd", g2, env=sd_env(), snap=sp, ndiv=82)
        finally:
            globals()["gen_model"], globals()["gen_problems"] = orig_gm2, orig_gp2
        check("verify sd: the literal %s is checked even when the model and the field check agree with anything" % why, rc == 1)
    for reg, a in LIT_SD_AFTER.items():
        g2 = FakeBar0(dict(f.r))
        poke(g2, reg, a ^ 0x1)
        rc, last = run("verify", "sd", g2, env=sd_env(), snap=sp, ndiv=82)
        check("verify sd FAIL when %06x is not the PG500 value (broadcast and unicast)" % reg, rc == 1)
        g2 = FakeBar0(dict(f.r))
        g2.r[unicast(reg, 11)] ^= 1
        rc, last = run("verify", "sd", g2, env=sd_env(), snap=sp, ndiv=82)
        check("verify sd FAIL when only unicast copy 11 of %06x differs" % reg, rc == 1 and "unicast" in last)
    f0 = fresh()
    rc, last = run("verify", "sd", f0, env=sd_env(), snap=sp, ndiv=82)
    check("verify sd on the V100 boot state is FAIL", rc == 1)
    # TIMING2_GEN top 0x07 variant of the whole window
    f, pg, pp = sd_world()
    f.gen2_top = 0x07
    rc, out = apply_sd(f, pg, pp)
    check("apply sd with TIMING2_GEN top byte 0x07: OK, GEN2 0x07060d12", rc == 0 and f.r[G2] == 0x07060D12 and seq_of(f) == W_OK)
    # ---- GEN does not follow: the abort path
    for how, setup_ in (("frozen GEN", lambda f_: setattr(f_, "freeze_gen", True)), ("TIMING2_GEN top 0x09", lambda f_: setattr(f_, "gen2_top", 0x09)),
                        ("TIMING2_GEN top 0x05", lambda f_: setattr(f_, "gen2_top", 0x05)), ("GEN stale for 5 rounds", lambda f_: setattr(f_, "gen_stale_rounds", 5))):
        f, pg, pp = sd_world()
        setup_(f)
        rc, out = apply_sd(f, pg, pp)
        check("abort (%s): rc 13 and the last line 'STAGE2_STEP sd REFUSED gen' (%s)" % (how, lastline(out)), rc == 13 and lastline(out) == "STAGE2_STEP sd REFUSED gen")
        check("abort (%s): writes b, c, the 10 rows, the 10 V100 rows in reverse order, f, h - no MR" % how, seq_of(f) == W_ABORT and not any(r in MR_NUM for r, _ in seq_of(f)))
        check("abort (%s): no violation, SELF_REF 0, ALERT idle, the 13 registers back at the V100 values" % how,
              f.violations == [] and f.r[SELF_REF] == 0 and f.r[ALERT] == ALERT_IDLE
              and all(f.r[r] == b_ and all(f.r[unicast(r, i)] == b_ for i in range(NFBPA)) for r, b_ in LIT_SD_BEFORE.items()))
        check("abort (%s): progress a..e before the steps, f, h and result after the abort; 5 rounds of GEN reads (15)" % how,
              letters(pp) == list("abcdefh") + ["result"] and gen_reads(f.log[12]) == 15 and open(pp).read().splitlines()[-1].startswith("SD result REFUSED gen REBOOT_NOT_NEEDED"))
        check("abort (%s): SD_REFUSED line with REBOOT_NOT_NEEDED (the 10 rows read back as the V100 values), the rows and GEN read after the abort" % how,
              re.search(r"^SD_REFUSED gen e: .* REBOOT_NOT_NEEDED$", out, re.M) and "ABORT the 10 controller rows read back as the V100 values: yes" in out
              and "ABORT TIMING0..2_GEN" in out and [r for r in f._reads if r in GEN] == list(GEN) and all(r in f._reads for r in SD_CTRL_REGS))
        check("abort (%s): real-time priority on before b, off after h" % how, rt_ev == [("on", 0), ("off", 24)])
        rc, last = run("verify", "s0", f, env=sd_env(), snap=sp, ndiv=82)
        if how in ("frozen GEN", "GEN stale for 5 rounds"):
            check("abort (%s): verify s0 --ndiv 82 afterwards OK (the V100 state is back)" % how, rc == 0)
        check("abort (%s): the STEP_FAIL line is not printed, the guard flag is closed" % how, "STEP_FAIL" not in out and SD_ACTIVE[0] is False)
    for k in range(5):
        f, pg, pp = sd_world()
        f.gen_stale_rounds = k
        rc, out = apply_sd(f, pg, pp)
        check("GEN stale for %d round(s): the window goes on after %d rounds of reads, %d GEN reads" % (k, k + 1, 3 * (k + 1)),
              rc == 0 and seq_of(f) == W_OK and gen_reads(f.log[12]) == 3 * (k + 1))
    # ---- exceptions after b (a write attempt raises): the finally order is SELF_REF <- 0, then ALERT idle
    B_C = [(ALERT, 0x80000D07), (SELF_REF, 1)]
    ALERT_ONLY = [(ALERT, 0x00000D07)]
    for n_att, why, kind, flag, want_seq, n_rec, rows_back in (
            (1, "at b (the ALERT write)", "fail", "REBOOT_NOT_NEEDED", ALERT_ONLY, 1, False),
            (2, "after b (the self-refresh write)", "refused", "REBOOT_NOT_NEEDED", [(ALERT, 0x80000D07)] + TAIL, 2, False),
            (7, "in the middle of d", "refused", "REBOOT_NOT_NEEDED", B_C + W_ROWS[:4] + W_BACK + TAIL, 12, True),
            (12, "at the last controller row", "refused", "REBOOT_NOT_NEEDED", B_C + W_ROWS[:9] + W_BACK + TAIL, 12, True),
            (13, "after d (the self-refresh exit)", "fail", "REBOOT_NEEDED", B_C + W_ROWS + W_BACK + TAIL, 12, True),
            (14, "after f (the first MR)", "fail", "REBOOT_NEEDED", B_C + W_ROWS + [(SELF_REF, 0)] + ALERT_ONLY, 1, False),
            (16, "at the last MR", "fail", "REBOOT_NEEDED", B_C + W_ROWS + [(SELF_REF, 0)] + W_MRS[:2] + ALERT_ONLY, 1, False),
            (17, "at h (ALERT off)", "fail", "REBOOT_NEEDED", B_C + W_ROWS + [(SELF_REF, 0)] + W_MRS + ALERT_ONLY, 1, False)):
        f, pg, pp = sd_world()
        f.fail_writes = {n_att}
        rc, out = apply_sd(f, pg, pp)
        if kind == "refused":
            check("exception %s (c..e): the abort path: rc 13, 'STAGE2_STEP sd REFUSED error', SD_REFUSED line with %s" % (why, flag),
                  rc == 13 and lastline(out) == "STAGE2_STEP sd REFUSED error" and re.search(r"^SD_REFUSED error [cde]: .*injected write failure.* %s$" % flag, out, re.M)
                  and "STEP_FAIL" not in out)
        else:
            check("exception %s: rc 1, 'STAGE2_STEP sd FAIL', STEP_FAIL line with %s" % (why, flag),
                  rc == 1 and lastline(out).startswith("STAGE2_STEP sd FAIL") and re.search(r"^STEP_FAIL sd [b-h]: .*injected write failure.* %s$" % flag, out, re.M))
        check("exception %s: the exact write sequence (%s the 10 rows go back before SELF_REF 0; SELF_REF 0 only after SELF_REF 1 was attempted)"
              % (why, "with" if rows_back else "without"), seq_of(f) == want_seq)
        check("exception %s: SELF_REF 0, ALERT idle, no violation%s" % (why, ", the 10 rows at the V100 values" if rows_back else ""),
              f.r[SELF_REF] == 0 and f.r[ALERT] == ALERT_IDLE and f.violations == []
              and (not rows_back or all(f.r[r] == b_ and all(f.r[unicast(r, i)] == b_ for i in range(NFBPA)) for r, b_ in LIT_SD_BEFORE.items() if r in SD_CTRL_REGS)))
        check("exception %s: real-time priority given back, signals released after the recovery, window flag closed" % why,
              len(rt_ev) == 2 and rt_ev[1][0] == "off" and SD_ACTIVE[0] is False and sig_ev == [("block", 0), ("unblock", len(f.log), "oldmask")])
        rec = f.log[-n_rec:]
        check("exception %s: every recovery write is a posted write (raw), and no read sits between the rows of the recovery" % why,
              all(k == "raw" for k, _, _, _ in rec) and (not rows_back or [e[3] for e in rec[1:10]] == [[]] * 9))
        check("exception %s: the progress file ends with 'SD result ...' and %s" % (why, flag), open(pp).read().splitlines()[-1].startswith("SD result ") and flag in open(pp).read().splitlines()[-1])
    f, pg, pp = sd_world()
    f.fail_writes = {2, 3}
    rc, out = apply_sd(f, pg, pp)
    check("the first recovery write fails too: ALERT idle is still written, the failure is reported, the flag is REBOOT_NEEDED (a recovery write failed)",
          rc == 13 and seq_of(f) == [(ALERT, 0x80000D07), (ALERT, 0x00000D07)] and f.r[ALERT] == ALERT_IDLE and "RECOVERY FAILED" in out
          and re.search(r"^SD_REFUSED error c: .* REBOOT_NEEDED$", out, re.M))
    f, pg, pp = sd_world()
    f.fail_writes = {13, 14}
    rc, out = apply_sd(f, pg, pp)
    check("the first row of the recovery fails: the other 9 rows, SELF_REF 0 and ALERT idle are still written",
          rc == 1 and seq_of(f) == B_C + W_ROWS + W_BACK[1:] + TAIL and f.r[ALERT] == ALERT_IDLE and f.r[SELF_REF] == 0 and "RECOVERY FAILED" in out)
    f, pg, pp = sd_world()
    f.fail_exit = {13, 14, 20}
    rc, out = apply_sd(f, pg, pp)
    check("bus errors (SystemExit) at f and in the recovery (first row, a middle row): every other recovery write is still done, rc 1",
          rc == 1 and seq_of(f) == B_C + W_ROWS + W_BACK[1:6] + W_BACK[7:] + TAIL and f.r[ALERT] == ALERT_IDLE and f.r[SELF_REF] == 0
          and out.count("RECOVERY FAILED") == 2 and "SystemExit" in out)
    f, pg, pp = sd_world()
    f.fail_writes = {7}
    f.drop_once = {(SELF_REF, 0)}
    rc, out = apply_sd(f, pg, pp)
    check("the recovery's SELF_REF <- 0 does not take (reads back 1): it is written once more, then ALERT idle; the abort ends REBOOT_NOT_NEEDED",
          rc == 13 and seq_of(f) == B_C + W_ROWS[:4] + W_BACK + [(SELF_REF, 0), (SELF_REF, 0), (ALERT, 0x00000D07)] and f.r[SELF_REF] == 0 and "REBOOT_NOT_NEEDED" in out)

    class StuckSR(FakeBar0):
        """SELF_REF <- 0 never takes."""
        def _store(self, kind, reg, val):
            if reg == SELF_REF and val == 0:
                self.drop_regs = {SELF_REF}
            FakeBar0._store(self, kind, reg, val)
    f0 = fresh()
    f = StuckSR(dict(f0.r))
    f.strict = True
    f.fail_writes = {7}
    rc, out = apply_sd(f, FakeBar0(pg_state()), os.path.join(tmp, "progress-stuck.log"))
    check("a SELF_REF that never reads 0: written once more only (no loop), ALERT idle still written, the abort ends REBOOT_NEEDED (SELF_REF still set)",
          rc == 13 and seq_of(f)[-3:] == [(SELF_REF, 0), (SELF_REF, 0), (ALERT, 0x00000D07)] and seq_of(f).count((SELF_REF, 0)) == 2 and re.search(r"^SD_REFUSED .* REBOOT_NEEDED$", out, re.M))
    f, pg, pp = sd_world()
    f.sr_extra = 0x80
    rc, out = apply_sd(f, pg, pp)
    check("0x9a031c is compared on bit 0 only: a read back 0x00000081 after writing 1 is fine", rc == 0 and seq_of(f) == W_OK)
    # the abort path reads the GEN once more after the exit (record only)
    f, pg, pp = sd_world()
    f.freeze_gen = True
    rc, out = apply_sd(f, pg, pp)
    check("abort: after SELF_REF 0 and ALERT idle the 10 rows, SELF_REF, ALERT and TIMING0..2_GEN are read (record) - after the last write",
          rc == 13 and "ABORT TIMING0..2_GEN" in out and f._reads[-3:] == list(GEN) and f.log[-1][1] == ALERT)
    for drop, why in (((ALERT, ALERT_IDLE), "ALERT idle"), ((0x9A0394, 0x00002098), "the row 0x9a0394 back to the V100 value")):
        f, pg, pp = sd_world()
        f.freeze_gen = True
        f.drop_once = {drop}
        rc, out = apply_sd(f, pg, pp)
        check("abort (GEN refused) where the recovery write of %s does not take: the card is not back as before, REBOOT_NEEDED (not NOT_NEEDED), still rc 13" % why,
              rc == 13 and "REBOOT_NEEDED" in out and "REBOOT_NOT_NEEDED" not in out and lastline(out) == "STAGE2_STEP sd REFUSED gen")
    f, pg, pp = sd_world()
    rc, out = apply_sd(f, pg, pp)
    check("a successful window does not print the recovery lines", "RECOVERY" not in out)
    # ---- the PLL CFG words are compared after step h (the Xid-62 condition of the third-party tool)
    f, pg, pp = sd_world()
    f.pll_flip = True
    rc, out = apply_sd(f, pg, pp)
    check("a PLL CFG word that changed during the window: STEP_FAIL sd pll-cfg with REBOOT_NEEDED, rc 1, FAIL line; all 17 writes were done and not repeated",
          rc == 1 and lastline(out).startswith("STAGE2_STEP sd FAIL the PLL CFG words changed") and re.search(r"^STEP_FAIL sd pll-cfg: .* REBOOT_NEEDED$", out, re.M)
          and seq_of(f) == W_OK)
    check("... the progress file says so: f, g, h, then 'SD result FAIL pll-cfg REBOOT_NEEDED'", letters(pp) == list("abcdefgh") + ["result"]
          and open(pp).read().splitlines()[-1].startswith("SD result FAIL pll-cfg REBOOT_NEEDED"))
    f, pg, pp = sd_world()
    rc, out = apply_sd(f, pg, pp)
    check("PLL CFG unchanged: the line 'SD pll-cfg the 16 PLL CFG words are unchanged' is in the progress file", rc == 0
          and any(ln.startswith("SD pll-cfg the 16 PLL CFG words are unchanged") for ln in open(pp).read().splitlines()))
    f, pg, pp = sd_world()
    f.fail_writes = {14}
    rc, out = apply_sd(f, pg, pp)
    check("a failure after f: the lines f and g exist (written after the recovery with their time stamps), no h line, then 'SD result FAIL g REBOOT_NEEDED'",
          letters(pp) == list("abcde") + ["f", "g", "result"] and open(pp).read().splitlines()[-1].startswith("SD result FAIL g REBOOT_NEEDED"))
    f, pg, pp = sd_world()
    f.fail_writes = {5}
    rc, out = apply_sd(f, pg, pp)
    check("a failure in d: the lines a..d before, then f and h of the abort and the result line; no e, g line", letters(pp) == list("abcd") + ["f", "h", "result"])
    # a card whose snapshot agrees with it but whose sd registers are not the V100 values: nothing is written (the table rows are compared with the card,
    # not only with the snapshot, which does not check these five registers)
    for reg_ in (0x9A0248, 0x9A0250, 0x9A0254, 0x9A0394, 0x9A03E4):
        f, pg, pp = sd_world()
        poke(f, reg_, 0x00000007)
        sp_odd = os.path.join(tmp, "snap-odd-%x.json" % reg_)
        run("snapshot", sp_odd, f)
        f.log.clear()
        rc, out = apply_sd(f, pg, pp, snapfile=sp_odd)
        check("%06x not at the V100 value (the snapshot agrees with the card): nothing written, rc != 0, 'V100 value' in the message" % reg_,
              rc != 0 and not f.log and "the V100 value of the sd table" in out)
    # the 16 PLL CFG words are read in step a (the preconditions) and again after h
    f, pg, pp = sd_world()
    rc, out = apply_sd(f, pg, pp)
    n_cfg = len([r for e in f.log for r in e[3] if r in PLL_CFG]) + len([r for r in f._reads if r in PLL_CFG])
    check("the 16 PLL CFG words are read three times (the environment check, step a, after step h): 48 reads", rc == 0 and n_cfg == 48)

    class DeadBus(FakeBar0):
        """TIMING0_GEN reads as a bus error while in self-refresh (SystemExit, as the real Bar0 raises)."""
        def rd(self, reg):
            if reg == G0 and self.r.get(SELF_REF, 0) == 1:
                raise SystemExit("bus error reading %06x (test)" % reg)
            return FakeBar0.rd(self, reg)
    f0 = fresh()
    f = DeadBus(dict(f0.r))
    f.strict = True
    pg = FakeBar0(pg_state())
    rc, out = apply_sd(f, pg, os.path.join(tmp, "progress-dead.log"))
    check("a SystemExit (bus error) at step e: the abort path still runs (rows back, SELF_REF 0, ALERT idle), rc 13, REBOOT_NOT_NEEDED (the rows read back as the V100 values)",
          rc == 13 and seq_of(f)[-12:] == W_BACK + TAIL and f.r[ALERT] == ALERT_IDLE and "REBOOT_NOT_NEEDED" in out and "SystemExit" in out and lastline(out) == "STAGE2_STEP sd REFUSED error")
    f, pg, pp = sd_world()
    f.skip_uni = {3}
    rc, out = apply_sd(f, pg, pp)
    check("partition 3 does not take the rows: step d REFUSED unicast, the rows back, SELF_REF 0, ALERT idle, REBOOT_NOT_NEEDED",
          rc == 13 and lastline(out) == "STAGE2_STEP sd REFUSED unicast" and seq_of(f)[-12:] == W_BACK + TAIL and "REBOOT_NOT_NEEDED" in out)
    for reg_ in (MR2, MR1, MR3):
        f, pg, pp = sd_world()
        f.skip_uni_regs = {reg_}
        rc, out = apply_sd(f, pg, pp)
        check("%06x: the unicast copies do not follow the MRS write: STEP_FAIL sd g, unicast named, REBOOT_NEEDED, rc 1, the 16 writes up to the last MR, then the way out (SELF_REF 0, ALERT idle)" % reg_,
              rc == 1 and re.search(r"^STEP_FAIL sd g: .*%06x: unicast copies differ.* REBOOT_NEEDED$" % reg_, out, re.M) and seq_of(f) == W_OK[:16] + ALERT_ONLY and f.r[ALERT] == ALERT_IDLE)
    for reg_, why, kind in ((ALERT, "step b (ALERT)", "fail"), (SELF_REF, "step c (SELF_REF)", "refused"), (0x9A0394, "a controller row", "refused"), (MR1, "an MR", "fail")):
        f, pg, pp = sd_world()
        f.drop_regs = {reg_}
        rc, out = apply_sd(f, pg, pp)
        if kind == "refused":
            check("a register that ignores its write (%s): read-back mismatch in c..e -> REFUSED readback, rc 13, recovery attempted" % why,
                  rc == 13 and lastline(out) == "STAGE2_STEP sd REFUSED readback" and seq_of(f)[-1] == (ALERT, ALERT_IDLE) and "SD_REFUSED readback" in out)
        else:
            check("a register that ignores its write (%s): read-back mismatch after c..e -> FAIL, rc 1, recovery attempted" % why,
                  rc == 1 and "read back" in lastline(out) and seq_of(f)[-1] == (ALERT, ALERT_IDLE) and "STEP_FAIL sd" in out)

    class BootGone(FakeBar0):
        """PMC_BOOT_0 reads wrong while in self-refresh."""
        def rd(self, reg):
            if reg == 0 and self.r.get(SELF_REF, 0) == 1:
                return 0x12345678
            return FakeBar0.rd(self, reg)
    f0 = fresh()
    f = BootGone(dict(f0.r))
    f.strict = True
    rc, out = apply_sd(f, FakeBar0(pg_state()), os.path.join(tmp, "progress-boot.log"))
    check("PMC_BOOT_0 wrong right after the self-refresh entry: REFUSED canary, stop before the first row, SELF_REF 0, ALERT idle, REBOOT_NOT_NEEDED",
          rc == 13 and seq_of(f) == [(ALERT, 0x80000D07), (SELF_REF, 1), (SELF_REF, 0), (ALERT, 0x00000D07)] and "REBOOT_NOT_NEEDED" in out
          and lastline(out) == "STAGE2_STEP sd REFUSED canary")
    # ---- the tables are the guard's: a value outside them is refused
    saved_rows, saved_ctrl, saved_mr = ROWS_SD, SD_CTRL, SD_MR
    try:
        for idx, new_after, why in ((0, 0x114F9536, "CONFIG0 after"), (4, 0x30C44415, "CONFIG1 after (the s5b CL 21 value)"), (5, 0x0A247445, "0x9a0248 after"),
                                    (10, 0x003000E1, "MR3 after")):
            tam = tuple(((r, b_, new_after) if i == idx else (r, b_, a)) for i, (r, b_, a) in enumerate(saved_rows))
            globals()["ROWS_SD"] = tam
            f, pg, pp = sd_world()
            rc, out = apply_sd(f, pg, pp)
            check("table tampered (%s): vetted before the first write, rc 1, nothing written" % why, rc == 1 and sd_untouched(f) and "refused" in lastline(out))
        globals()["ROWS_SD"] = saved_rows
        for which, idx, new_after, why in (("ctrl", 0, 0x114F9536, "the first row"), ("ctrl", 9, 0x00000006, "the last controller row"), ("mr", 1, 0x00100093, "MR1")):
            tam = tuple(((r, b_, new_after) if i == idx else (r, b_, a)) for i, (r, b_, a) in enumerate(saved_ctrl if which == "ctrl" else saved_mr))
            globals()["SD_CTRL" if which == "ctrl" else "SD_MR"] = tam
            f, pg, pp = sd_world()
            rc, out = apply_sd(f, pg, pp)
            check("write table tampered (%s, guard layer): the guard refuses it (%s), recovery, flag" % (why, "REFUSED guard, rc 13" if which == "ctrl" else "FAIL, rc 1"),
                  ((rc == 13 and lastline(out) == "STAGE2_STEP sd REFUSED guard") if which == "ctrl" else (rc == 1 and "refused" in lastline(out)))
                  and seq_of(f)[-2:] == (TAIL if which == "ctrl" else [W_MRS[0], (ALERT, 0x00000D07)]) and f.r[SELF_REF] == 0 and f.r[ALERT] == ALERT_IDLE and f.violations == [])
            if which == "ctrl":
                check("write table tampered (%s): no row after the refused one reached the card" % why,
                      all(v != a for r, v in seq_of(f) for rr, _, a in saved_ctrl[idx + 1:] if rr == r))
            globals()["SD_CTRL"], globals()["SD_MR"] = saved_ctrl, saved_mr
    finally:
        globals()["ROWS_SD"], globals()["SD_CTRL"], globals()["SD_MR"] = saved_rows, saved_ctrl, saved_mr
    # ---- refusals: nothing is written
    for what, mut in (("0x9a0590 is 0x80000d07 (ALERT already set)", lambda f_: poke(f_, ALERT, 0x80000D07)),
                      ("0x9a0590 is 0x00000d06", lambda f_: poke(f_, ALERT, 0x00000D06)), ("0x9a0590 is 0x00000d0f", lambda f_: poke(f_, ALERT, 0x00000D0F)),
                      ("0x9a031c is 1 (self-refresh already on)", lambda f_: poke(f_, SELF_REF, 1)), ("0x9a031c is 3 (bit 0 set)", lambda f_: poke(f_, SELF_REF, 3)),
                      ("TIMING1_GEN is not the snapshot's", lambda f_: poke(f_, G1, 0x17051119))):
        f, pg, pp = sd_world()
        mut(f)
        rc, out = apply_sd(f, pg, pp)
        check("apply sd refused when %s: rc 1, nothing written, no real-time priority" % what,
              rc == 1 and lastline(out).startswith("STAGE2_STEP sd FAIL") and sd_untouched(f) and rt_ev == [])
    for what, rep_ in (("a process in the PIDS report", REAL_PIDS_SOME),
                       ("a compute process listed with Process ID", "GPU 00000000:23:00.0\n    Processes\n        Process ID : 1\n"),
                       ("an unparseable report (error text)", "Unable to determine the device handle for GPU 0000:23:00.0: Unknown Error"),
                       ("an empty report", ""), ("'Processes : N/A'", "GPU 00000000:23:00.0\n    Processes                                          : N/A\n"),
                       ("'Processes' with nothing after it", "GPU 00000000:23:00.0\n    Processes\n"), ("'Processes : None' plus a Process ID line",
                                                                                                     REAL_PIDS_NONE + "        Process ID : 7\n"),
                       ("no Processes line", "GPU 00000000:23:00.0\n    Product Name : Tesla V100\n")):
        f, pg, pp = sd_world()
        rc, out = apply_sd(f, pg, pp, env=sd_env(pids_report=rep_))
        check("apply sd refused on %s: rc 1, nothing written, sync not called yet" % what, rc == 1 and sd_untouched(f) and rt_ev == [] and sync_ev == [])
    f, pg, pp = sd_world()
    rc, out = apply_sd(f, pg, pp, env=sd_env(pids_report=REAL_PIDS_NONE))
    check("apply sd with 'Processes : None' (the real idle report) goes through", rc == 0)
    check("pids_strict: the real idle report, a process report, garbage",
          pids_strict(REAL_PIDS_NONE) == [] and pids_strict(REAL_PIDS_SOME) == [4242, 777] and pids_strict("junk") is None and pids_strict("") is None)
    for reg in LIT_SD_AFTER:
        pgx = FakeBar0(pg_state())
        poke(pgx, reg, LIT_SD_AFTER[reg] ^ 0x10)
        f, pg, pp = sd_world(pgx)
        rc, out = apply_sd(f, pg, pp)
        check("apply sd refused when the PG500 value of %06x is wrong: rc 1, nothing written" % reg, rc == 1 and sd_untouched(f) and "PG500" in lastline(out))
        pgx = FakeBar0(pg_state())
        pgx.r[unicast(reg, 6)] ^= 1
        f, pg, pp = sd_world(pgx)
        rc, out = apply_sd(f, pg, pp)
        check("apply sd refused when only PG500 unicast copy 6 of %06x differs" % reg, rc == 1 and sd_untouched(f) and "PG500" in lastline(out))
    f, pg, pp = sd_world(FakeBar0())
    rc, out = apply_sd(f, pg, pp)
    check("apply sd refused when the PG500 reader shows the V100 values", rc == 1 and sd_untouched(f))
    f, pg, pp = sd_world()
    rc, out = apply_sd(f, pg, pp, env=sd_env(pg_pci_id="10de:1db6"))
    check("apply sd: the PG500 slot holding another device -> precondition 12, nothing written", rc == 12 and sd_untouched(f))
    f, pg, pp = sd_world()
    rc, out = run_full("apply", "sd", f, env=sd_env(), snap=sp, ndiv=82, progress=pp)
    check("apply sd without a PG500 reader -> precondition 12, nothing written", rc == 12 and sd_untouched(f))
    for reg in LIT_SD_AFTER:
        for how, mut in (("the broadcast", lambda f_, r=reg: poke(f_, r, LIT_SD_BEFORE[r] ^ 1)),
                         ("one unicast copy", lambda f_, r=reg: f_.r.__setitem__(unicast(r, 3), LIT_SD_BEFORE[r] ^ 1))):
            f, pg, pp = sd_world()
            mut(f)
            rc, out = apply_sd(f, pg, pp)
            check("apply sd refused when %s of %06x is not the V100 value: rc 1, nothing written" % (how, reg), rc == 1 and sd_untouched(f) and rt_ev == [])
        doc = json.load(open(sp))
        doc["regs"]["%06x" % reg] = "%08x" % (LIT_SD_BEFORE[reg] ^ 0x100)
        json.dump(doc, open(sp + ".sdbad", "w"))
        f, pg, pp = sd_world()
        rc, out = apply_sd(f, pg, pp, snapfile=sp + ".sdbad")
        check("apply sd refused when the snapshot differs from the card in %06x: rc 1, nothing written" % reg, rc == 1 and sd_untouched(f) and "snapshot" in lastline(out))
    f, pg, pp = sd_world()
    rc, out = apply_sd(f, pg, pp, env=sd_env(boot_id="other"))
    check("apply sd refused with a snapshot of another boot", rc == 1 and sd_untouched(f))
    f, pg, pp = sd_world()
    rc, out = apply_sd(f, pg, pp, snapfile=os.path.join(tmp, "missing.json"))
    check("apply sd refused with a missing snapshot", rc == 1 and sd_untouched(f))
    for what, env in (("the clock metered 877.5 (not 1107.0)", FakeEnv(metered="877.5")), ("the clock metered 1120.5", FakeEnv(metered="1120.5")),
                      ("a compute/graphics process", sd_env(pids=[1234])), ("ECC Enabled", sd_env(ecc="Enabled")), ("hbm-oc active", sd_env(units_active=["hbm-oc"])),
                      ("the gpu-maint flag missing", sd_env(gpu_maint=False)), ("another PCI id", sd_env(pci_id="10de:1db4")), ("metered unreadable", sd_env(metered=None))):
        f, pg, pp = sd_world()
        rc, out = apply_sd(f, pg, pp, env=env)
        check("apply sd: %s -> precondition 12, nothing written" % what, rc == 12 and sd_untouched(f) and "FAIL" in lastline(out))
    f, pg, pp = sd_world()
    rc, out = apply_sd(f, pg, pp, env=FakeEnv(metered="1107"))
    check("apply sd: metered '1107' (no decimals) counts as 1107.0", rc == 0)
    f, pg, pp = sd_world()
    rc, out = apply_sd(f, pg, pp, ndiv=65, env=FakeEnv())
    check("apply sd --ndiv 65 (the boot clock) is refused, nothing written", rc == 1 and sd_untouched(f) and "ndiv 82" in lastline(out))
    f, pg, pp = sd_world()
    rc, out = apply_sd(f, pg, pp, allow_pids=(4242,), env=sd_env(pids=[4242]))
    check("apply sd takes no --allow-pid: refused, nothing written", rc == 1 and sd_untouched(f) and "allow-pid" in lastline(out))
    f, pg, pp = sd_world()
    rc, out = run_full("apply", "sd", f, env=sd_env(), snap=sp, ndiv=82, pg_bar=lambda: pg)
    check("apply sd without --progress is refused, nothing written", rc == 1 and sd_untouched(f) and "--progress" in lastline(out))
    f, pg, pp = sd_world()
    rc, out = apply_sd(f, pg, tmp)
    check("apply sd with an unwritable progress file (a directory): FAIL before the first write", rc == 1 and sd_untouched(f))
    f, pg, pp = sd_world()
    rc, out = run_full("apply", "x", f, env=sd_env(), snap=sp, ndiv=82, progress=pp, pg_bar=lambda: pg)
    check("apply with another stage -> usage 2", rc == 2 and sd_untouched(f))
    rc, out = run_full("apply", None, f, env=sd_env(), snap=sp, ndiv=82, progress=pp, pg_bar=lambda: pg)
    check("apply without a stage -> usage 2", rc == 2)
    f, pg, pp = sd_world()
    del rt_ev[:]

    def _no_rt2():
        raise StepFail("cannot set SCHED_FIFO 50 (test): nothing written")
    saved_on = RT_HOOKS[0]
    RT_HOOKS[0] = _no_rt2
    try:
        rc, out = apply_sd(f, pg, pp)
    finally:
        RT_HOOKS[0] = saved_on
    check("apply sd stops before step b when SCHED_FIFO cannot be set: nothing written, nothing given back", rc == 1 and sd_untouched(f) and "SCHED_FIFO" in lastline(out) and rt_ev == []
          and letters(pp) == ["a"])
    f, pg, pp = sd_world()
    del rt_ev[:]
    rc, last = run("apply", "sd", f, env=sd_env(), snap=sp, dry=True, ndiv=82, progress=pp, pg_bar=lambda: pg)
    check("apply sd --dry-run: rc 0, the preconditions ran, nothing written, no progress file, no scheduler change", rc == 0 and "dry-run" in last and sd_untouched(f)
          and rt_ev == [] and not os.path.exists(pp))
    f, pg, pp = sd_world()
    poke(f, ALERT, 0x80000D07)
    rc, last = run("apply", "sd", f, env=sd_env(), snap=sp, dry=True, ndiv=82, progress=pp, pg_bar=lambda: pg)
    check("apply sd --dry-run on a wrong state is refused as well", rc == 1)
    for st_ in ("s1", "s2", "s3", "s4", "s5b", "s5b-back"):
        f = fresh()
        rc, _ = run(st_, None, f, snap=sp, ndiv=82)
        check("%s with --ndiv 82 -> usage 2, nothing written (--ndiv is for snapshot / verify / apply sd)" % st_, rc == 2 and not f.log)
    check("the multicast window is never read by the sd stage (the fake refuses it with SystemExit; the happy path above passed)",
          not any(NO_READ[0] <= a < NO_READ[1] for a in SD_REGS + (SELF_REF, ALERT)))
    # ---- /dev/nvidia-uvm users (plan 2b C2, review 4)
    for what, env in (("a process with /dev/nvidia-uvm open", sd_env(uvm=[4711])), ("two such processes", sd_env(uvm=[4711, 4712])),
                      ("the /proc scan unreadable", sd_env(uvm_unreadable=True))):
        f, pg, pp = sd_world()
        rc, out = apply_sd(f, pg, pp, env=env)
        check("apply sd refused with %s: rc 1, nothing written, sync not called, no real-time priority" % what,
              rc == 1 and lastline(out).startswith("STAGE2_STEP sd FAIL") and sd_untouched(f) and rt_ev == [] and sync_ev == [] and "nvidia-uvm" in lastline(out))
    tree = {"/proc": ["1", "2", "self", "3", "4"], "/proc/1/fd": ["0", "1"], "/proc/2/fd": ["0", "7"], "/proc/3/fd": ["4"], "/proc/4/fd": []}
    links = {"/proc/1/fd/0": "/dev/null", "/proc/1/fd/1": "pipe:[1]", "/proc/2/fd/0": "/dev/nvidia0", "/proc/2/fd/7": "/dev/nvidia-uvm",
             "/proc/3/fd/4": "/dev/nvidia-uvm-tools"}

    def ld(p_, tr=tree):
        if p_ not in tr:
            raise FileNotFoundError(p_)
        return tr[p_]

    def rl(p_, lk=links):
        return lk[p_]
    check("scan_uvm: finds exactly the process holding /dev/nvidia-uvm (not -tools, not nvidia0)", scan_uvm(ld, rl) == [2])
    check("scan_uvm: nobody -> []", scan_uvm(lambda p_: ld(p_, dict(tree, **{"/proc/2/fd": ["0"]})), rl) == [])

    def ld_perm(p_):
        if p_ == "/proc/3/fd":
            raise PermissionError(p_)
        return ld(p_)

    def rl_perm(p_):
        if p_ == "/proc/1/fd/1":
            raise PermissionError(p_)
        return rl(p_)

    def ld_root(p_):
        if p_ == "/proc":
            raise OSError("no /proc")
        return ld(p_)
    for why, a_, b_ in (("an fd table that cannot be read", ld_perm, rl), ("a link that cannot be read", ld, rl_perm), ("/proc itself unreadable", ld_root, rl)):
        try:
            scan_uvm(a_, b_)
            check("scan_uvm refuses (Refused) on %s" % why, False)
        except Refused:
            check("scan_uvm refuses (Refused) on %s" % why, True)

    def ld_gone(p_):
        if p_ == "/proc/3/fd":
            raise FileNotFoundError(p_)
        return ld(p_)

    def rl_gone(p_):
        if p_ == "/proc/1/fd/1":
            raise FileNotFoundError(p_)
        return rl(p_)
    check("scan_uvm: a process or fd that vanishes during the scan is not a hit and not an error", scan_uvm(ld_gone, rl_gone) == [2])
    check("scan_uvm: the holder is found even when it is the last process listed", scan_uvm(lambda p_: ld(p_, dict(tree, **{"/proc": ["4", "3", "2"]})), rl) == [2])
    # ---- the window's signal mask and the busy wait (the real functions, with stand-ins for the signal module on this machine)
    _skeys = ("pthread_sigmask", "SIG_BLOCK", "SIG_SETMASK", "SIGHUP", "SIGTERM", "SIGINT")
    _ssaved = {k_: getattr(signal, k_, None) for k_ in _skeys}
    _srec = []
    try:
        signal.pthread_sigmask = lambda how, mask: (_srec.append((how, set(mask))), {"old"})[1]
        signal.SIG_BLOCK, signal.SIG_SETMASK, signal.SIGHUP, signal.SIGTERM, signal.SIGINT = 0, 2, 1, 15, 2
        old_ = block_signals()
        restore_signals(old_)
        check("block_signals blocks SIGTERM, SIGINT and SIGHUP and returns the old mask; restore_signals sets it back", _srec == [(0, {15, 2, 1}), (2, {"old"})] and old_ == {"old"})
    finally:
        for k_, v_ in _ssaved.items():
            if v_ is None:
                if hasattr(signal, k_):
                    delattr(signal, k_)
            else:
                setattr(signal, k_, v_)
    t0_ = time.perf_counter()
    busy_wait(0.002)
    check("busy_wait(0.002) waits at least 2 ms", time.perf_counter() - t0_ >= 0.002)
    f, pg, pp = sd_world()
    del rt_ev[:]
    saved_blk = SIGMASK_HOOKS[0]

    def _no_blk():
        raise StepFail("cannot block signals (test): nothing written")
    SIGMASK_HOOKS[0] = _no_blk
    try:
        rc, out = apply_sd(f, pg, pp)
    finally:
        SIGMASK_HOOKS[0] = saved_blk
    check("apply sd stops before step b when the signals cannot be blocked: nothing written, real-time priority given back, no progress line b",
          rc == 1 and sd_untouched(f) and "cannot block" in lastline(out) and rt_ev == [("on", 0), ("off", 0)] and letters(pp) == ["a"])
    check("sd constants literal: 20 us wait, MR write order MR2, MR1, MR3", SD_TXS_WAIT == 20e-6 and SD_MR_ORDER == (0x9A0334, 0x9A0330, 0x9A0338))
    # ---- fbparead (read only)
    fa, fb = os.path.join(tmp, "fba.json"), os.path.join(tmp, "fbb.json")
    n_ = len(wlog)
    rc, out = run_full("fbparead", fa, FakeBar0())
    d_ = json.load(open(fa))
    check("fbparead V100: rc 0, last line OK, 16 registers x 17 addresses + 32 PLL words = 304 words, no error, the bar opened read-only",
          rc == 0 and lastline(out) == "STAGE2_STEP fbparead OK" and len(d_["regs"]) == 16 * 17 + 32 and d_["errs"] == {} and wlog[n_:] == [False] and len(FBPA_READ) == 304)
    check("fbparead: the file holds 0x9a0590 = 00000d07, 0x9a031c = 0, the PLL COEFF of all 16 partitions and the unicast copies",
          d_["regs"]["9a0590"] == "00000d07" and d_["regs"]["9a031c"] == "00000000" and d_["regs"]["%06x" % PLL_COEFF[0]] == "00014102" and d_["regs"]["%06x" % PLL_COEFF[15]] == "00014102"
          and all("%06x" % a_ in d_["regs"] for a_ in (0x9A0210, unicast(0x9A0248, 0), unicast(MR2, 15), unicast(ALERT, 15), PLL_CFG[15])))
    check("fbparead reads no address in the multicast window and the table is the 13 sd registers + 3", not any(NO_READ[0] <= a_ < NO_READ[1] for a_ in FBPA_READ)
          and FBPA_REGS == SD_REGS + (ALERT, SELF_REF, 0x9A0210))
    rc, out = run_full("fbparead", fb, FakeBar0(pg_state()), bdf=PG_BDF)
    check("fbparead PG500 (--bdf): rc 0 and the PG500 column in the file", rc == 0 and json.load(open(fb))["regs"]["9a0334"] == "002000bf")
    rc, out = run_full("fbparead", fb + "x", FakeBar0(), env=FakeEnv(pci_id="10de:1db4"))
    check("fbparead refuses a card that is neither V100 nor PG500 (12), no file", rc == 12 and not os.path.exists(fb + "x"))
    rc, out = run_full("fbparead", fb + "y", FakeBar0(), env=FakeEnv(ecc="Enabled", pids=[1], units_active=["hbm-oc"], metered="1107.0"))
    check("fbparead needs no other precondition (production running)", rc == 0)
    f2 = FakeBar0()
    f2.r[unicast(ALERT, 5)] = 0xBAD00000
    f2.r[0x9A0394] = 0xFFFFFFFF
    rc, out = run_full("fbparead", fb + "z", f2)
    dz = json.load(open(fb + "z"))
    check("fbparead with unreadable words: FAIL (not a 0), the file is written with them in errs and without them in regs",
          rc == 1 and lastline(out).startswith("STAGE2_STEP fbparead FAIL") and "9a0394" in dz["errs"] and "9a0394" not in dz["regs"] and "%06x" % unicast(ALERT, 5) in dz["errs"])
    check("fbparead: a read outside its table is refused", _refuses(fbpa_rd, FakeBar0(), 0x9A02A4) and _refuses(fbpa_rd, FakeBar0(), 0x988000))
    rc, out = run_full("fbparead", None, FakeBar0())
    check("fbparead without an output file -> usage 2", rc == 2)
    f2 = FakeBar0()
    f2.r[0] = 0x12345678
    rc, out = run_full("fbparead", fb + "w", f2)
    check("fbparead FAIL when PMC_BOOT_0 is not a GV100", rc == 1)
    # ---- auditread (read only, SCRIPT-SPEC-AR.md)
    class AuditBar(FakeBar0):
        """FakeBar0 that records every read; flip_at = n: PMC_BOOT_0 reads another value from the n-th logged read on."""
        flip_at = None

        def rd(self, reg):
            if not hasattr(self, "rlog"):
                self.rlog = []
            self.rlog.append(reg)
            if self.flip_at is not None and len(self.rlog) >= self.flip_at:
                self.r[0] = 0x12345678
            return FakeBar0.rd(self, reg)

    au_sleeps, au_now = [], [0.0]
    saved_au_hooks = (list(AUDIT_SLEEP), list(AUDIT_CLOCK))
    AUDIT_SLEEP[:] = [lambda s_: (au_sleeps.append(s_), au_now.__setitem__(0, au_now[0] + s_))]      # no real wait: the clock moves by what was asked for
    AUDIT_CLOCK[:] = [lambda: au_now[0]]
    aa, ab = os.path.join(tmp, "aua.json"), os.path.join(tmp, "aub.json")
    n_ = len(wlog)
    fa_ = AuditBar()
    rc, out = run_full("auditread", aa, fa_)
    d_ = json.load(open(aa))
    ser_ = d_["series"]["9a0210"]
    check("auditread V100: rc 0, last line OK, 127 registers x 17 = 2159 words (A) + 19 + 32 = 51 reads (B) + 10 x 17 series words, no error, the bar opened read-only, nothing written",
          rc == 0 and lastline(out) == "STAGE2_STEP auditread OK" and d_["errs"] == {} and wlog[n_:] == [False] and fa_.log == [] and len(AUDIT_A) == 127 * 17 == 2159
          and len(AUDIT_B) == 19 + 32 == 51 and len(AUDIT_READ) == 2159 + 51 and len(AUDIT_SERIES) == 17 and len(ser_) == 10 and all(len(e_[1]) == 17 for e_ in ser_)
          and set(d_) == {"bdf", "pci", "time", "metered_mhz", "regs", "errs", "series"} and list(d_["series"]) == ["9a0210"])
    check("auditread: the 4 words 0x90bc90 / 0x91bc90 / 0x92bc90 / 0x93bc90 are in the 16 PLL CFG words too (read twice, 4 keys fewer in the file than reads)",
          sorted(set(AUDIT_B1) & set(PLL_CFG)) == [0x90BC90, 0x91BC90, 0x92BC90, 0x93BC90] and len(d_["regs"]) == len(set(AUDIT_READ)) == 2159 + 51 - 4 and len(AUDIT_A) == len(set(AUDIT_A)))
    check("auditread reads exactly the table in its order (A, B), then the series 10 times, then PMC_BOOT_0 once; PMC_BOOT_0 is not in the table",
          fa_.rlog == list(AUDIT_READ) + list(AUDIT_SERIES) * 10 + [0] and 0 not in AUDIT_READ_OK)
    check("auditread: A is 56 FBPA words then the 71 PHY_1000 words, each as the broadcast word and its 16 unicast copies (the same layout as fbparead)",
          len(AUDIT_FBPA) == 56 and len(PHY_1000) == 71 and AUDIT_A_REGS == AUDIT_FBPA + PHY_1000 and AUDIT_A[:17] == (0x9A0000,) + tuple(unicast(0x9A0000, i) for i in range(16))
          and AUDIT_A[17:34] == (0x9A0084,) + tuple(unicast(0x9A0084, i) for i in range(16)) and AUDIT_A[-17:] == (PHY_1000[-1],) + tuple(unicast(PHY_1000[-1], i) for i in range(16))
          and AUDIT_FBPA[0] == 0x9A0000 and AUDIT_FBPA[-1] == 0x9A0678 and AUDIT_FBPA[4] == 0x9A0210 and AUDIT_FBPA[21] == 0x9A031C and 0x9A0590 in AUDIT_FBPA and 0x9A0594 in AUDIT_FBPA)
    check("auditread: B is the 19 single words, then PLL_CFG, then PLL_COEFF (literal)",
          AUDIT_B1 == (0x90BC10, 0x91BC10, 0x92BC10, 0x93BC10, 0x90BC90, 0x91BC90, 0x92BC90, 0x93BC90, 0x17E21C, 0x17E248, 0x17E298, 0x17E318, 0x0205E4, 0x001584, 0x0015B4, 0x021C18,
                       0x10F200, 0x132180, 0x132194) and AUDIT_B == AUDIT_B1 + PLL_CFG + PLL_COEFF and AUDIT_READ == AUDIT_A + AUDIT_B)
    check("auditread: the series is 10 samples, the first at 0.0 s, 3 s apart (9 waits of 3 s, none after the last), each a 1-decimal number; 0x9a0210 broadcast + 16 unicast per sample",
          au_sleeps == [3] * 9 and [e_[0] for e_ in ser_] == [0.0, 3.0, 6.0, 9.0, 12.0, 15.0, 18.0, 21.0, 24.0, 27.0] and AUDIT_SERIES_N == 10 and AUDIT_SERIES_GAP == 3
          and sorted(ser_[4][1]) == sorted(["%06x" % a_ for a_ in AUDIT_SERIES]) and "%06x" % unicast(0x9A0210, 15) in ser_[9][1] and all(isinstance(v_, str) and len(v_) == 8 for v_ in ser_[0][1].values()))
    check("auditread: the file holds the PHY words (0x9a1004 on the broadcast and unicast 15) and the four 0x9xbc10 words",
          "9a1004" in d_["regs"] and "%06x" % unicast(0x9A1004, 15) in d_["regs"] and all("%06x" % a_ in d_["regs"] for a_ in (0x90BC10, 0x93BC10, 0x17E21C, 0x132194, 0x001584))
          and d_["regs"]["9a0590"] == "00000d07")
    au_bad = (0x988000, 0x98BFFF, 0x98BC6C, 0x9A3C90, 0x9A3C98, 0x9A0090, 0x9A0094, 0x409658, 0x101000, 0x10A180, 0x10A1FC, 0x10A1FF, 0x9A0004, 0x9A0208, 0x0)
    check("auditread: none of the left-out words is in the table (0x988000..0x98bfff, 0x9a3c90 / 0x9a3c98, 0x9a0090 / 0x9a0094 and their unicast copies (0x9a3c90 / 0x9a3c98 only on the broadcast: the unicast ones are PLL CFG / COEFF), 0x409658, 0x101000, the falcon ports 0x10a180..0x10a1ff)",
          not any(a_ in AUDIT_READ_OK for a_ in au_bad) and not any(NO_READ[0] <= a_ < NO_READ[1] for a_ in AUDIT_READ)
          and not any(0x10A180 <= a_ <= 0x10A1FF for a_ in AUDIT_READ) and not any(a_ in AUDIT_READ_OK for a_ in [unicast(r_, i_) for r_ in (0x9A0090, 0x9A0094) for i_ in range(16)])
          and not any(a_ in AUDIT_READ_OK for a_ in range(0x10A180, 0x10A200, 4)))
    check("auditread: audit_rd refuses every word outside its table (0x988000, 0x9a3c90, 0x9a0094, 0x409658, 0x101000, 0x10a180, ...) and accepts the table's words",
          all(_refuses(audit_rd, FakeBar0(), a_) for a_ in au_bad) and not any(_refuses(audit_rd, FakeBar0(), a_) for a_ in (0x9A0210, 0x90BC10, 0x132194, PLL_COEFF[15], unicast(0x9A0210, 15))))
    check("auditread: audit_rd reads an in-table word and returns its value", audit_rd(FakeBar0(), 0x9A0590) == 0xD07)
    au_calls, real_audit_rd = [], audit_rd
    globals()["audit_rd"] = lambda b_, r_: (au_calls.append(r_), real_audit_rd(b_, r_))[1]
    try:
        rc, out = run_full("auditread", ab + "g", FakeBar0())
    finally:
        globals()["audit_rd"] = real_audit_rd
    check("auditread: every read (A, B and the series) goes through audit_rd, and nothing else is read through it", rc == 0 and au_calls == list(AUDIT_READ) + list(AUDIT_SERIES) * 10)
    au_n = len(au_sleeps)
    fb_ = AuditBar(pg_state())
    rc, out = run_full("auditread", ab, fb_, bdf=PG_BDF)
    db_ = json.load(open(ab))
    check("auditread PG500 (--bdf): rc 0, the PG500 column in the file, the same reads in the same order, the series 10 x 17, nothing written",
          rc == 0 and db_["regs"]["9a0334"] == "002000bf" and db_["bdf"] == PG_BDF and fb_.rlog == list(AUDIT_READ) + list(AUDIT_SERIES) * 10 + [0] and fb_.log == []
          and len(db_["series"]["9a0210"]) == 10 and len(au_sleeps) - au_n == 9 and db_["errs"] == {})
    rc, out = run_full("auditread", ab + "x", FakeBar0(), env=FakeEnv(pci_id="10de:1db4"))
    check("auditread refuses a card that is neither V100 nor PG500 (12), no file", rc == 12 and not os.path.exists(ab + "x"))
    rc, out = run_full("auditread", ab + "y", FakeBar0(), env=FakeEnv(ecc="Enabled", pids=[1], units_active=["hbm-oc"], metered="1107.0", clock=1107.0))
    check("auditread needs no other precondition (ECC enabled, a process on the card, hbm-oc active): rc 0, the clock is recorded", rc == 0 and json.load(open(ab + "y"))["metered_mhz"] == 1107.0)
    f2 = AuditBar()
    f2.r[0x9A0394] = 0xFFFFFFFF
    f2.r[0x132180] = 0xBAD00001
    rc, out = run_full("auditread", ab + "z", f2)
    dz = json.load(open(ab + "z"))
    check("auditread with unreadable words (one in A, one in B): FAIL (not a 0), the file is written with both in errs and without them in regs, the series is complete",
          rc == 1 and lastline(out).startswith("STAGE2_STEP auditread FAIL") and sorted(dz["errs"]) == ["132180", "9a0394"] and "9a0394" not in dz["regs"] and "132180" not in dz["regs"]
          and len(dz["series"]["9a0210"]) == 10 and len(dz["regs"]) == 2206 - 2)
    f2 = AuditBar()
    f2.fail_read_exit = {len(AUDIT_READ) + 17 * 2 + 5}                   # the 5th word of the 3rd series sample: a bus error
    rc, out = run_full("auditread", ab + "s", f2)
    dz = json.load(open(ab + "s"))
    check("auditread with an unreadable series word: FAIL, the word is in errs and missing from that sample only (16 words), the other samples hold 17",
          rc == 1 and sorted(dz["errs"]) == ["%06x" % AUDIT_SERIES[4]] and [len(e_[1]) for e_ in dz["series"]["9a0210"]] == [17, 17, 16] + [17] * 7
          and "%06x" % AUDIT_SERIES[4] not in dz["series"]["9a0210"][2][1])
    f2 = AuditBar()
    f2.flip_at = len(AUDIT_READ) + 17 * 5
    rc, out = run_full("auditread", ab + "b", f2)
    check("auditread FAIL when PMC_BOOT_0 changes during the reads (like fbparead: no file)", rc == 1 and lastline(out).startswith("STAGE2_STEP auditread FAIL PMC_BOOT_0 changed") and not os.path.exists(ab + "b"))
    f2 = AuditBar()
    f2.r[0] = 0x12345678
    rc, out = run_full("auditread", ab + "w", f2)
    check("auditread FAIL when PMC_BOOT_0 is not a GV100", rc == 1)
    rc, out = run_full("auditread", None, FakeBar0())
    check("auditread without an output file -> usage 2", rc == 2)
    check("auditread is in the usage text", "stage2.py auditread [--bdf B] <out.json>" in __doc__)
    AUDIT_SLEEP[:], AUDIT_CLOCK[:] = saved_au_hooks
    # ---- pgcheck
    pgf = FakeBar0(pg_state())
    rc, out = run_full("pgcheck", None, FakeBar0(), pg_bar=lambda: pgf)
    check("pgcheck: the PG500 column -> rc 0, last line 'STAGE2_STEP pgcheck OK', nothing written", rc == 0 and lastline(out) == "STAGE2_STEP pgcheck OK" and not pgf.log)
    rc, out = run_full("pgcheck", None, FakeBar0(), env=FakeEnv(ecc="Enabled", pids=[1], metered="1107.0", gpu_maint=False, units_active=["hbm-oc"]), pg_bar=lambda: pgf)
    check("pgcheck needs no V100 precondition (read only)", rc == 0)
    for reg in LIT_SD_AFTER:
        pgx = FakeBar0(pg_state())
        poke(pgx, reg, LIT_SD_AFTER[reg] ^ 4)
        rc, out = run_full("pgcheck", None, FakeBar0(), pg_bar=lambda: pgx)
        check("pgcheck FAIL when %06x is wrong on the PG500" % reg, rc == 1 and lastline(out).startswith("STAGE2_STEP pgcheck FAIL"))
        pgx = FakeBar0(pg_state())
        pgx.r[unicast(reg, 15)] ^= 1
        rc, out = run_full("pgcheck", None, FakeBar0(), pg_bar=lambda: pgx)
        check("pgcheck FAIL when unicast copy 15 of %06x differs" % reg, rc == 1)
    rc, out = run_full("pgcheck", None, FakeBar0(), pg_bar=lambda: FakeBar0())
    check("pgcheck FAIL on the V100 values", rc == 1)
    pgx = FakeBar0(pg_state())
    pgx.r[0x9A0394] = 0xBAD00000
    rc, out = run_full("pgcheck", None, FakeBar0(), pg_bar=lambda: pgx)
    check("pgcheck FAIL when a register reads as a bus error (not a 0)", rc == 1 and "unreadable" in out)
    pgx = FakeBar0(pg_state())
    pgx.r[0] = 0x12345678
    rc, out = run_full("pgcheck", None, FakeBar0(), pg_bar=lambda: pgx)
    check("pgcheck FAIL when PMC_BOOT_0 is not a GV100", rc == 1)
    rc, out = run_full("pgcheck", None, FakeBar0(), env=FakeEnv(pg_pci_id="10de:1db6"), pg_bar=lambda: pgf)
    check("pgcheck: another device in the PG500 slot -> precondition 12", rc == 12)
    rc, out = run_full("pgcheck", None, FakeBar0())
    check("pgcheck without a reader -> precondition 12", rc == 12)
    # ---- --ndiv 82: environment and PLL
    for mt, want_rc, why in (("1107.0", 0, "metered 1107.0"), ("1107", 0, "metered 1107"), ("877.5", 12, "metered 877.5"), ("1120.5", 12, "metered 1120.5"),
                             ("1161.0", 12, "metered 1161.0 (NDIV 86)"), (None, 12, "metered unreadable")):
        f = FakeBar0()
        for i in range(NFBPA):
            f.r[PLL_COEFF[i]] = 0x00015202
        rc, last = run("snapshot", sp + ".n82", f, env=FakeEnv(metered=mt), ndiv=82)
        check("snapshot --ndiv 82, %s -> %d" % (why, want_rc), rc == want_rc)
    f = FakeBar0()
    rc, last = run("snapshot", sp + ".n82b", f, env=FakeEnv(metered="877.5"), ndiv=65)
    check("snapshot --ndiv 65 with metered 877.5 still OK (default behaviour)", rc == 0)
    rc, last = run("snapshot", sp + ".n82c", f, env=FakeEnv(metered="1107.0"))
    check("snapshot at the default NDIV 65 with metered 1107.0 -> 12", rc == 12)
    f = FakeBar0()
    for i in range(NFBPA):
        f.r[PLL_COEFF[i]] = 0x00015202
    rc, last = run("snapshot", sp + ".n82d", f, env=FakeEnv(metered="1107.0"), ndiv=82)
    check("snapshot --ndiv 82: the 16 unicast COEFF with NDIV 82 and PLL_LOCK -> OK, the file records ndiv 82", rc == 0 and json.load(open(sp + ".n82d"))["ndiv"] == 82)
    rc, last = run("verify", "s0", f, env=FakeEnv(metered="1107.0"), snap=sp + ".n82d", ndiv=82)
    check("a snapshot taken at NDIV 82 loads again (its own ndiv decides the PLL check): verify s0 --ndiv 82 OK", rc == 0)
    rc, last = run("snapshot", sp + ".n82e", f, env=FakeEnv(), ndiv=65)
    check("snapshot --ndiv 65 on a card with the 82 PLL is refused (the boot COEFF is required)", rc == 1)
    for what, mut in (("one COEFF has NDIV 81", lambda f_: f_.r.__setitem__(PLL_COEFF[7], 0x00015102)),
                      ("one COEFF has NDIV 83", lambda f_: f_.r.__setitem__(PLL_COEFF[0], 0x00015302)),
                      ("one COEFF is the boot value 0x14102", lambda f_: f_.r.__setitem__(PLL_COEFF[15], PLL_COEFF_BOOT)),
                      ("one COEFF is 0", lambda f_: f_.r.__setitem__(PLL_COEFF[3], 0)),
                      ("a PLL is not locked", lambda f_: f_.r.__setitem__(PLL_CFG[9], 0)),
                      ("a COEFF reads as a bus error", lambda f_: f_.r.__setitem__(PLL_COEFF[4], 0xBAD00000))):
        f = FakeBar0()
        for i in range(NFBPA):
            f.r[PLL_COEFF[i]] = 0x00015202
        mut(f)
        out = sp + ".n82f"
        rc, last = run("snapshot", out, f, env=FakeEnv(metered="1107.0"), ndiv=82)
        check("snapshot --ndiv 82 FAIL when %s, no snapshot file" % what, rc == 1 and not os.path.exists(out))
    f = FakeBar0()
    for i in range(NFBPA):
        f.r[PLL_COEFF[i]] = 0x00015202 | (1 << 24)
    rc, last = run("snapshot", sp + ".n82g", f, env=FakeEnv(metered="1107.0"), ndiv=82)
    check("snapshot --ndiv 82: only the NDIV field (bits 15:8) is compared (another field may differ)", rc == 0)
    check("ndiv_field: 0x14102 -> 65, 0x15202 -> 82, None -> None", ndiv_field(0x00014102) == 65 and ndiv_field(0x00015202) == 82 and ndiv_field(None) is None)
    # check_env at the other clock, directly
    for mt, nd, ok_ in (("877.5", 65, True), ("877.50", 65, True), ("1107.0", 65, False), ("1107.0", 82, True), ("877.5", 82, False), ("1107.04", 82, True),
                        ("1107.2", 82, False), ("1215.0", 90, True), ("x", 82, False)):
        try:
            check_env(FakeEnv(metered=mt), (), nd)
            got = True
        except Precondition:
            got = False
        check("check_env metered %s at NDIV %d -> %s" % (mt, nd, "accepted" if ok_ else "refused"), got == ok_)
    check("mhz(65) = 877.5, mhz(82) = 1107.0", mhz(65) == 877.5 and mhz(82) == 1107.0)
    with contextlib.redirect_stderr(io.StringIO()):
        try:
            main(["--ndiv", "70", "snapshot", os.path.join(tmp, "x.json")])
            check("--ndiv 70 is rejected by the option parser", False)
        except SystemExit as e:
            check("--ndiv 70 is rejected by the option parser", e.code == 2)
    # ---- the command line, fake mode (argument order, the pg reader, the sync / scheduler hooks)
    spath, ssnap, sprog = (os.path.join(tmp, n_) for n_ in ("sdstate.json", "sdsnap.json", "sdprog.log"))
    FakeBar0(path=spath).save(env=dict(FAKE_ENV_DEFAULT))
    outb = io.StringIO()
    saved_hooks_cli = (list(RT_HOOKS), list(SYNC_HOOKS))
    with contextlib.redirect_stdout(outb):
        rc1 = main(["--fake", spath, "--snap", ssnap, "snapshot", ssnap])
    doc = json.load(open(spath))
    doc["env"]["metered"] = "1107.0"
    json.dump(doc, open(spath, "w"))
    with contextlib.redirect_stdout(outb):
        rc2 = main(["--fake", spath, "--snap", ssnap, "--ndiv", "82", "--progress", sprog, "apply", "sd"])
        rc3 = main(["--fake", spath, "--snap", ssnap, "--ndiv", "82", "verify", "sd"])
        rc4 = main(["--fake", spath, "pgcheck"])
    RT_HOOKS[:], SYNC_HOOKS[:] = saved_hooks_cli[0], saved_hooks_cli[1]
    check("CLI --fake: snapshot, 'apply sd --ndiv 82 --progress', verify sd, pgcheck all rc 0 (%d %d %d %d)" % (rc1, rc2, rc3, rc4), (rc1, rc2, rc3, rc4) == (0, 0, 0, 0)
          and "STAGE2_STEP sd OK" in outb.getvalue() and "STAGE2_STEP pgcheck OK" in outb.getvalue() and letters(sprog) == list("abcdefgh") + ["pll-cfg", "result"])
    check("CLI --fake: the state file holds the PG500 column afterwards", int(json.load(open(spath))["regs"]["9a0334"], 16) == 0x002000BF)

    # ---- file-backed fake (CLI --fake) keeps its state between runs
    path = os.path.join(tmp, "state.json")
    for st in ("snapshot", "s1", "s2", "s3", "s4"):
        fk2 = FakeBar0(path=path) if not os.path.exists(path) else FakeBar0(
            regs={int(k, 16): int(v, 16) for k, v in json.load(open(path))["regs"].items()}, path=path)
        rc, last = run(st, sp + ".cli" if st == "snapshot" else None, fk2, snap=sp + ".cli")
        check("file-backed fake: %s" % st, rc == 0)
    check("file-backed fake saved the final state", int(json.load(open(path))["regs"]["9a0334"], 16) == 0x002000BF)

    # ======================================================================================== kstep / kread / kwatch (SCRIPT-SPEC-K.md)
    # the CLI case above (main --fake) replaced the hooks with no-ops: put the recording hooks of the selftest back
    RT_HOOKS[:] = [lambda: rt_ev.append(("on", len(cur[0].log))), lambda: rt_ev.append(("off", len(cur[0].log)))]
    SYNC_HOOKS[:] = [lambda: sync_ev.append(len(cur[0].log))]
    SIGMASK_HOOKS[:] = [lambda: (sig_ev.append(("block", len(cur[0].log))), "oldmask")[1], lambda old: sig_ev.append(("unblock", len(cur[0].log), old))]
    WAIT_HOOKS[:] = [lambda s_: wait_ev.append((s_, len(cur[0].log)))]
    saved_sleep_k, saved_watch = time.sleep, list(WATCH_SLEEP)
    k_sleeps = []
    time.sleep = lambda s_: k_sleeps.append((s_, len(cur[0].log)))
    K_ON, K_OFF, K_SRE, K_SRX = (ALERT, 0x80000D07), (ALERT, 0x00000D07), (SELF_REF, 1), (SELF_REF, 0)
    A3E4, A254, A248, A250, A394 = 0x9A03E4, 0x9A0254, 0x9A0248, 0x9A0250, 0x9A0394
    L_K4ROWS = [(C0, 0x144F9537), (C1, 0x30C44395), (C2, 0x85120911), (C3, 0x24002708), (C4, 0x46C28068)]
    L_K4MR = [(MR1, 0x00100092), (MR3, 0x003000E7)]
    L_K5POST = [(MR2, 0x002000BF), (C1, 0x30C44419), (A3E4, 0x00000005), (A254, 0x01B09F4A)]
    L_K5ASR = [(C1, 0x30C44419), (A3E4, 0x00000005), (A254, 0x01B09F4A)]
    L_K5XPOST = [(MR2, 0x002000BF), (C1, 0x30C44419)]
    L_K5A_MR = [(MR2, 0x002000BF)]
    L_K6 = [(C0, 0x114F9537), (C2, 0x85120A11), (C3, 0x24002729), (A248, 0x0A247444), (A250, 0x0BB80091), (A394, 0x000028C8)]
    L_K3MR = [(MR2, 0x0020009E), (MR1, 0x0010008F), (MR3, 0x003000E0)]
    # the literal write sequence of every hand and of the krw windows (spec 2.2 / 2.2.1, draft 2), in order
    RW_LIST = ["krw:k4", "krw:k4,k5", "krw:k4,k5a", "krw:k4,k5x", "krw:k4r,k4m", "krw:k4r,k4m,k5x,k6", "krw:k4,k5,k6", "krw:k4,k5a,k6"]
    LK_W = {
        "k1": [K_ON, K_OFF],
        "k2": [K_ON, K_SRE, K_SRX, K_OFF],
        "k2n": [K_SRE, K_SRX],
        "k3": [K_ON, K_SRE, K_SRX] + L_K3MR + [K_OFF],
        "k4": [K_ON, K_SRE] + L_K4ROWS + [K_SRX] + L_K4MR + [K_OFF],
        "k4r": [K_ON, K_SRE] + L_K4ROWS + [K_SRX, K_OFF],
        "k4m": [K_ON, K_SRE, K_SRX] + L_K4MR + [K_OFF],
        "k5": [K_ON, K_SRE, K_SRX] + L_K5POST + [K_OFF],
        "k5a": [K_ON, K_SRE] + L_K5ASR + [K_SRX] + L_K5A_MR + [K_OFF],
        "k5x": [K_ON, K_SRE, K_SRX] + L_K5XPOST + [K_OFF],
        "k6": [K_ON, K_SRE] + L_K6 + [K_SRX, K_OFF],
        "krw:k4": [K_ON, K_SRE] + L_K4ROWS + [K_SRX] + L_K4MR + [K_OFF],
        "krw:k4,k5": [K_ON, K_SRE] + L_K4ROWS + [K_SRX] + L_K4MR + L_K5POST + [K_OFF],
        "krw:k4,k5a": [K_ON, K_SRE] + L_K4ROWS + L_K5ASR + [K_SRX] + L_K4MR + L_K5A_MR + [K_OFF],
        "krw:k4,k5x": [K_ON, K_SRE] + L_K4ROWS + [K_SRX] + L_K4MR + L_K5XPOST + [K_OFF],
        "krw:k4r,k4m": [K_ON, K_SRE] + L_K4ROWS + [K_SRX] + L_K4MR + [K_OFF],
        "krw:k4r,k4m,k5x,k6": [K_ON, K_SRE] + L_K4ROWS + L_K6 + [K_SRX] + L_K4MR + L_K5XPOST + [K_OFF],
        "krw:k4,k5,k6": [K_ON, K_SRE] + L_K4ROWS + L_K6 + [K_SRX] + L_K4MR + L_K5POST + [K_OFF],
        "krw:k4,k5a,k6": [K_ON, K_SRE] + L_K4ROWS + L_K5ASR + L_K6 + [K_SRX] + L_K4MR + L_K5A_MR + [K_OFF],
    }
    ALL_K = list(K_HANDS) + RW_LIST
    LK_OPS = {      # the ops (letters of the time-stamped progress lines after the window; "wait" has none)
        "k1": ["alert-on", "hold", "alert-off"], "k2": ["alert-on", "sr-enter", "sr-exit", "alert-off"], "k2n": ["sr-enter", "sr-exit"],
        "k3": ["alert-on", "sr-enter", "sr-exit", "post", "alert-off"],
        "k4": ["alert-on", "sr-enter", "rows", "gen", "sr-exit", "post", "alert-off"],
        "k4r": ["alert-on", "sr-enter", "rows", "gen", "sr-exit", "alert-off"], "k4m": ["alert-on", "sr-enter", "sr-exit", "post", "alert-off"],
        "k5": ["alert-on", "sr-enter", "sr-exit", "post", "gen", "alert-off"],
        "k5a": ["alert-on", "sr-enter", "rows", "gen", "sr-exit", "post", "alert-off"],
        "k5x": ["alert-on", "sr-enter", "sr-exit", "post", "gen", "alert-off"],
        "k6": ["alert-on", "sr-enter", "rows", "gen", "sr-exit", "alert-off"],
    }
    LK_OPS["krw:k4"] = LK_OPS["k4"]
    LK_OPS["krw:k4r,k4m"] = ["alert-on", "sr-enter", "rows", "gen", "sr-exit", "post", "alert-off"]
    LK_OPS["krw:k4,k5"] = ["alert-on", "sr-enter", "rows", "gen", "sr-exit", "post", "post", "gen", "alert-off"]
    LK_OPS["krw:k4,k5x"] = LK_OPS["krw:k4,k5"]
    LK_OPS["krw:k4,k5a"] = ["alert-on", "sr-enter", "rows", "gen", "sr-exit", "post", "post", "alert-off"]
    LK_OPS["krw:k4r,k4m,k5x,k6"] = LK_OPS["krw:k4,k5"]
    LK_OPS["krw:k4,k5,k6"] = LK_OPS["krw:k4,k5"]
    LK_OPS["krw:k4,k5a,k6"] = LK_OPS["krw:k4,k5a"]
    LK_LETTERS = {h_: [x for x in LK_OPS[h_]] + ["wr"] * len([1 for r_, _ in LK_W[h_] if r_ not in (SELF_REF, ALERT)]) for h_ in ALL_K}
    S_BOOT = dict(LIT_SD_BEFORE)

    def upd(base, *rowsets):
        d_ = dict(base)
        for rs_ in rowsets:
            d_.update(dict(rs_))
        return d_
    S_K4R = upd(S_BOOT, L_K4ROWS)
    S_K4 = upd(S_K4R, L_K4MR)
    S_K5 = upd(S_K4, L_K5POST)
    S_K5X = upd(S_K4, L_K5XPOST)
    S_K6 = dict(LIT_SD_AFTER)
    S_K6X = upd(S_K5X, L_K6)
    S_KX = upd(S_K4, [(C0, 0x114F9537), (C2, 0x85120A11), (C3, 0x24002729), (A248, 0x0A247444), (A250, 0x0BB80091), (A394, 0x000028C8)])   # kx (SCRIPT-SPEC-KX.md 2): k4's 13 words with the six K6 rows; CONFIG1 / MR2 / 0x9a03e4 / 0x9a0254 stay k4's
    S_KYA = upd(S_K4, [(C2, 0x85120A11), (C3, 0x24002729)])   # kya (SCRIPT-SPEC-KY.md 1): k4's 13 words with the CONFIG2 / CONFIG3 rows of K6
    S_KYB = upd(S_K4, [(C0, 0x114F9537), (A248, 0x0A247444), (A250, 0x0BB80091), (A394, 0x000028C8)])   # kyb (SCRIPT-SPEC-KY.md 1): k4's 13 words with the other four rows of K6
    S_KZA = upd(S_K4, [(C0, 0x114F9537)])   # kza (SCRIPT-SPEC-KZ.md 1): k4's 13 words with the CONFIG0 row of K6 only
    S_KZB = upd(S_K4, [(A248, 0x0A247444), (A250, 0x0BB80091), (A394, 0x000028C8)])   # kzb: k4's 13 words with the three unnamed rows of K6
    S_KZC = upd(S_K4, [(A248, 0x0A247444)])   # kzc: k4's 13 words with the 0x9a0248 row of K6 only
    S_KZD = upd(S_K4, [(A250, 0x0BB80091)])   # kzd: k4's 13 words with the 0x9a0250 row of K6 only
    S_KZE = upd(S_K4, [(A394, 0x000028C8)])   # kze: k4's 13 words with the 0x9a0394 row of K6 only
    S_KWA = upd(S_K4, [(A394, 0x000020C8)])   # kwa (SCRIPT-SPEC-KW.md 1): k4's 13 words with 0x9a0394 = 0x000020C8 (the low 8 bits of K6's value, 8392) only
    S_KWB = upd(S_K4, [(A394, 0x00002898)])   # kwb: k4's 13 words with 0x9a0394 = 0x00002898 (bit 11 of K6's value only, 10392) only
    S_KWC = upd(S_K4, [(A394, 0x000024B0)])   # kwc: k4's 13 words with 0x9a0394 = 0x000024B0 (the middle of k4's 8344 and K6's 10440, 9392) only
    S_KVA = upd(S_K4, [(A394, 0x00002088)])   # kva (SCRIPT-SPEC-KV.md 1): k4's 13 words with 0x9a0394 = 0x00002088 (bits 7:3 = 17) only
    S_KVB = upd(S_K4, [(A394, 0x00002090)])   # kvb: k4's 13 words with 0x9a0394 = 0x00002090 (bits 7:3 = 18) only
    S_KVC = upd(S_K4, [(A394, 0x000020A0)])   # kvc: k4's 13 words with 0x9a0394 = 0x000020A0 (bits 7:3 = 20) only
    S_KVD = upd(S_K4, [(A394, 0x000020A8)])   # kvd: k4's 13 words with 0x9a0394 = 0x000020A8 (bits 7:3 = 21) only
    S_KVE = upd(S_K4, [(A394, 0x000020B8)])   # kve: k4's 13 words with 0x9a0394 = 0x000020B8 (bits 7:3 = 23) only
    S_KVF = upd(S_K4, [(A394, 0x000020C0)])   # kvf: k4's 13 words with 0x9a0394 = 0x000020C0 (bits 7:3 = 24) only
    S_KUC = upd(S_K4, [(C0, 0x114F9537), (A394, 0x000020A0)])   # kuc (SCRIPT-SPEC-KU.md 1): k4's 13 words with CONFIG0 = 0x114F9537 (kza's row) and 0x9a0394 = 0x000020A0 (kvc's row) only
    S_KD5 = upd(S_KUC, [(MR1, 0x001000B2)])   # kd5 (SCRIPT-SPEC-KD2.md 2): kuc's 13 words with MR1 = 0x001000B2 (OP7:5 = 5, nWR 18 as in k4) only
    S_KD3 = upd(S_KUC, [(MR1, 0x00100072)])   # kd3: kuc's 13 words with MR1 = 0x00100072 (OP7:5 = 3) only
    S_KD6 = upd(S_KUC, [(MR1, 0x001000D2)])   # kd6 (SCRIPT-SPEC-KD3.md 2): kuc's 13 words with MR1 = 0x001000D2 (OP7:5 = 6, nWR 18) only
    S_KD7 = upd(S_KUC, [(MR1, 0x001000F2)])   # kd7: kuc's 13 words with MR1 = 0x001000F2 (OP7:5 = 7, nWR 18) only
    LK_AFTER = {"k1": S_BOOT, "k2": S_BOOT, "k2n": S_BOOT, "k3": S_BOOT, "k4": S_K4, "k4r": S_K4R, "k4m": S_K4, "k5": S_K5, "k5a": S_K5, "k5x": S_K5X, "k6": S_K6,
                "krw:k4": S_K4, "krw:k4,k5": S_K5, "krw:k4,k5a": S_K5, "krw:k4,k5x": S_K5X, "krw:k4r,k4m": S_K4, "krw:k4r,k4m,k5x,k6": S_K6X,
                "krw:k4,k5,k6": S_K6, "krw:k4,k5a,k6": S_K6}
    LK_PRE = {"k4m": ["k4r"], "k5": ["k4"], "k5a": ["k4"], "k5x": ["k4"], "k6": ["k4", "k5"]}           # hands run first to bring a fake to the state the hand needs
    LK_BEFORE_STATE = {"k4m": S_K4R, "k5": S_K4, "k5a": S_K4, "k5x": S_K4, "k6": S_K5}
    GEN_BOOT_LIT = (0x2114D02E, 0x17051118, 0x06050B11)
    GEN_K4_LIT, GEN_K5_LIT, GEN_K6_LIT = (0x28195038, 0x1A051118, 0x06060D12), (0x28195038, 0x1B05121B, 0x06060D12), (0x28195038, 0x1B05131B, 0x06060D12)
    GEN_KX_LIT = (0x28195038, 0x1A051218, 0x06060D12)                  # kx: k4's GEN with the K6 rows: TIMING1_GEN tW2R (bits 8..14) 0x11 -> 0x12 (+1); TIMING0 / TIMING2 and the other bits as k4 (the model's value, written here as literals)
    GEN_KYA_LIT = (0x28195038, 0x1A051218, 0x06060D12)                 # kya: CONFIG2 / CONFIG3 move tW2R (bits 8..14) 0x11 -> 0x12 like kx; TIMING0 / TIMING2 as k4 (the model's value, written here as literals)
    GEN_KYB_LIT = (0x28195038, 0x1A051118, 0x06060D12)                 # kyb: the same as k4: CONFIG0 / 0x9a0248 / 0x9a0250 / 0x9a0394 do not move TIMING*_GEN in the model (written here as literals)
    GEN_KZA_LIT = (0x28195038, 0x1A051118, 0x06060D12)                 # kza .. kze: the same as k4 in the model (CONFIG0 / 0x9a0248 / 0x9a0250 / 0x9a0394 move no TIMING*_GEN field); the values k_gen_expect(k_state_named(...)) gave in WSL, written here as literals
    GEN_KZB_LIT = (0x28195038, 0x1A051118, 0x06060D12)
    GEN_KZC_LIT = (0x28195038, 0x1A051118, 0x06060D12)
    GEN_KZD_LIT = (0x28195038, 0x1A051118, 0x06060D12)
    GEN_KZE_LIT = (0x28195038, 0x1A051118, 0x06060D12)
    GEN_KWA_LIT = (0x28195038, 0x1A051118, 0x06060D12)                 # kwa .. kwc: the same as k4 in the model (0x9a0394 moves no TIMING*_GEN field, as in kze); the values k_gen_expect(k_state_named(...)) gave in WSL, written here as literals
    GEN_KWB_LIT = (0x28195038, 0x1A051118, 0x06060D12)
    GEN_KWC_LIT = (0x28195038, 0x1A051118, 0x06060D12)
    GEN_KVA_LIT = (0x28195038, 0x1A051118, 0x06060D12)                 # kva .. kvf: the same as k4 in the model (0x9a0394 moves no TIMING*_GEN field); the values k_gen_expect(k_state_named(...)) gave in WSL, written here as literals
    GEN_KVB_LIT = (0x28195038, 0x1A051118, 0x06060D12)
    GEN_KVC_LIT = (0x28195038, 0x1A051118, 0x06060D12)
    GEN_KVD_LIT = (0x28195038, 0x1A051118, 0x06060D12)
    GEN_KVE_LIT = (0x28195038, 0x1A051118, 0x06060D12)
    GEN_KVF_LIT = (0x28195038, 0x1A051118, 0x06060D12)
    GEN_KUC_LIT = (0x28195038, 0x1A051118, 0x06060D12)                 # kuc: the same as k4 in the model (neither CONFIG0 nor 0x9a0394 moves a TIMING*_GEN field); the value k_gen_expect(k_state_named('kuc')) gave in WSL, written here as a literal
    GEN_KD5_LIT = (0x28195038, 0x1A051118, 0x06060D12)                 # kd5 / kd3: the same as kuc and k4 in the model (MR1 is no CONFIG word: no TIMING*_GEN field moves); the value k_gen_expect(k_state_named('kd5')) gave in WSL, written here as a literal
    GEN_KD3_LIT = (0x28195038, 0x1A051118, 0x06060D12)
    GEN_KD6_LIT = (0x28195038, 0x1A051118, 0x06060D12)                 # kd6 / kd7: the same as kd5, kd3, kuc and k4 (SCRIPT-SPEC-KD3.md 2; k_gen_expect of both states in WSL gave this)
    GEN_KD7_LIT = (0x28195038, 0x1A051118, 0x06060D12)
    LK_GEN = {"k4": GEN_K4_LIT, "k4r": GEN_K4_LIT, "k4m": GEN_K4_LIT, "k5": GEN_K5_LIT, "k5a": GEN_K5_LIT, "k5x": GEN_K5_LIT, "k6": GEN_K6_LIT,
              "krw:k4": GEN_K4_LIT, "krw:k4,k5": GEN_K5_LIT, "krw:k4,k5a": GEN_K5_LIT, "krw:k4,k5x": GEN_K5_LIT, "krw:k4r,k4m": GEN_K4_LIT,
              "krw:k4r,k4m,k5x,k6": GEN_K6_LIT, "krw:k4,k5,k6": GEN_K6_LIT, "krw:k4,k5a,k6": GEN_K6_LIT}
    LK_POSTED_GROUPS = {"k3": [3], "k4": [2], "k4m": [2], "k5": [4], "k5a": [1], "k5x": [2], "krw:k4": [2], "krw:k4,k5": [2, 4], "krw:k4,k5a": [2, 1],
                        "krw:k4,k5x": [2, 2], "krw:k4r,k4m": [2], "krw:k4r,k4m,k5x,k6": [2, 2], "krw:k4,k5,k6": [2, 4], "krw:k4,k5a,k6": [2, 1]}      # sizes of the groups of posted writes
    LK_WAIT = {h_: (2e-6 if "k5a" in h_ else 20e-6) for h_ in ALL_K}                                   # the busy wait after the exit
    LK_VIOL = {}
    for h_ in ALL_K:
        W_ = LK_W[h_]
        post_ = W_[W_.index(K_SRX) + 1:] if K_SRX in W_ else []
        LK_VIOL[h_] = ["controller row %06x <- %08x while SELF_REF = 0" % (r_, v_) for r_, v_ in post_ if r_ in SD_CTRL_REGS]       # CONFIG rows after the exit, by design
        if h_ == "k2n":
            LK_VIOL[h_] = ["SELF_REF <- 1 with ALERT = 0"]

    def raw_idx(h_):
        W_ = LK_W[h_]
        return [i_ for i_, (r_, v_) in enumerate(W_) if K_SRX in W_ and i_ > W_.index(K_SRX) and r_ not in (SELF_REF, ALERT)]

    # ---- the tables and states, against literal values
    check("K_HANDS literal (no k45 / k456 / k9)", K_HANDS == ("k1", "k2", "k2n", "k3", "k4", "k4r", "k4m", "k5", "k5a", "k5x", "k6"))
    check("K constants literal: SR 5 ms, exit wait 20 us (k5a 2 us), ALERT hold 1 ms, 5 GEN rounds, rc 20 / 21 / 22 / 23, PMU registers, halt mask bit 4 only, NDIV 65 / 82",
          (K_SR_SLEEP, K_EXIT_WAIT, K_EXIT_WAIT_SHORT, K_ALERT_HOLD, K_GEN_READS, EXIT_KWATCH_HALTED, EXIT_KWATCH_UNREADABLE, EXIT_KWATCH_BASELINE, EXIT_RM_HUNG,
           PMU_CPUCTL, PMU_EXCI, PMU_MAILBOX0, PMU_MAILBOX1, PMU_HALT_MASK, K_NDIV_CHOICES, K_ENVCHECK_MAX_AGE, K_NSMI_LIMIT, K_BASELINE_READS)
          == (0.005, 20e-6, 2e-6, 0.001, 5, 20, 21, 22, 23, 0x10A100, 0x10A0D0, 0x10A040, 0x10A044, 0x10, (65, 82), 300, 60.0, 45))
    check("K tables literal", list(K4_CTRL) == L_K4ROWS and list(K4_MR) == L_K4MR and list(K5_POST) == L_K5POST and list(K5A_SR) == L_K5ASR and list(K5X_POST) == L_K5XPOST
          and list(K6_ROWS) == L_K6 and list(K3_MR) == L_K3MR and K5_MR2 == (MR2, 0x002000BF))
    check("K_BOOT is the V100 boot value of the 13 registers", K_BOOT == S_BOOT and len(K_BOOT) == 13 and tuple(K_BOOT) == SD_REGS)
    check("K_BEFORE literal (k4m only after k4r; k6 after k5 / k5x; k1 / k2 / k2n any known state)",
          K_BEFORE == {"k1": K_STATE_NAMES, "k2": K_STATE_NAMES, "k2n": K_STATE_NAMES, "k3": ("boot",), "k4": ("boot",), "k4r": ("boot",), "k4m": ("k4r",),
                       "k5": ("k4",), "k5a": ("k4",), "k5x": ("k4",), "k6": ("k5", "k5x")} and K_STATE_NAMES == ("boot", "k4r", "k4", "k5", "k5x", "k6", "k6x", "kx", "kya", "kyb", "kza", "kzb", "kzc", "kzd", "kze", "kwa", "kwb", "kwc", "kva", "kvb", "kvc", "kvd", "kve", "kvf", "kuc", "kd5", "kd3", "kd6", "kd7"))
    LIT_STATES = {"boot": S_BOOT, "k4r": S_K4R, "k4": S_K4, "k5": S_K5, "k5x": S_K5X, "k6": S_K6, "k6x": S_K6X, "kx": S_KX, "kya": S_KYA, "kyb": S_KYB, "kza": S_KZA, "kzb": S_KZB, "kzc": S_KZC, "kzd": S_KZD, "kze": S_KZE, "kwa": S_KWA, "kwb": S_KWB, "kwc": S_KWC, "kva": S_KVA, "kvb": S_KVB, "kvc": S_KVC, "kvd": S_KVD, "kve": S_KVE, "kvf": S_KVF, "kuc": S_KUC, "kd5": S_KD5, "kd3": S_KD3, "kd6": S_KD6, "kd7": S_KD7}
    for n_, st_ in LIT_STATES.items():
        check("k_state_named(%s) equals the literal state of the spec table (13 registers)" % n_, k_state_named(n_) == st_ and len(st_) == 13)
    check("the 29 known states are pairwise different (the 13 words of kx, kya, kyb, kza..kze, kwa..kwc, kva..kvf, kuc, kd5, kd3, kd6 and kd7 each match none of the others)", len({tuple(sorted(s_.items())) for s_ in LIT_STATES.values()}) == 29)
    check("kx is k4 with exactly six words changed (CONFIG0 0x114F9537, CONFIG2 0x85120A11, CONFIG3 0x24002729, 0x9a0248 0x0A247444, 0x9a0250 0x0BB80091, 0x9a0394 0x000028C8); CONFIG1 (CL 21 / WL 7), MR1..3, 0x9a03e4 and 0x9a0254 are k4's; kx differs from k6 in CONFIG1, MR2, 0x9a03e4, 0x9a0254",
          {r_ for r_ in SD_REGS if S_KX[r_] != S_K4[r_]} == {C0, C2, C3, A248, A250, A394} and S_KX[C1] == 0x30C44395 == S_K4[C1] and S_KX[MR2] == 0x0020009E and S_KX[A3E4] == 4 and S_KX[A254] == 0x0167574A
          and {r_ for r_ in SD_REGS if S_KX[r_] != S_K6[r_]} == {C1, A3E4, A254, MR2} and k_state_named("kx") == S_KX and len(S_KX) == 13
          and all(sum(1 for r_ in SD_REGS if S_KX[r_] != LIT_STATES[n_][r_]) >= 1 for n_ in LIT_STATES if n_ != "kx"))
    check("kya is k4 with exactly two words changed (CONFIG2 0x85120A11, CONFIG3 0x24002729); kyb is k4 with exactly four words changed (CONFIG0 0x114F9537, 0x9a0248 0x0A247444, 0x9a0250 0x0BB80091, 0x9a0394 0x000028C8); kya and kyb together are kx; each differs from k6 and from the other",
          {r_ for r_ in SD_REGS if S_KYA[r_] != S_K4[r_]} == {C2, C3} and {r_ for r_ in SD_REGS if S_KYB[r_] != S_K4[r_]} == {C0, A248, A250, A394}
          and (S_KYA[C2], S_KYA[C3]) == (0x85120A11, 0x24002729) and (S_KYB[C0], S_KYB[A248], S_KYB[A250], S_KYB[A394]) == (0x114F9537, 0x0A247444, 0x0BB80091, 0x000028C8)
          and S_KYA[C1] == 0x30C44395 == S_KYB[C1] and S_KYA[MR2] == 0x0020009E == S_KYB[MR2] and S_KYA[A3E4] == 4 == S_KYB[A3E4] and S_KYA[A254] == 0x0167574A == S_KYB[A254]
          and upd(S_KYA, [(r_, S_KYB[r_]) for r_ in (C0, A248, A250, A394)]) == S_KX and {r_ for r_ in SD_REGS if S_KYA[r_] != S_KYB[r_]} == {C0, C2, C3, A248, A250, A394}
          and k_state_named("kya") == S_KYA and k_state_named("kyb") == S_KYB and len(S_KYA) == 13 == len(S_KYB)
          and all(sum(1 for r_ in SD_REGS if S_KYA[r_] != LIT_STATES[n_][r_]) >= 1 for n_ in LIT_STATES if n_ != "kya") and all(sum(1 for r_ in SD_REGS if S_KYB[r_] != LIT_STATES[n_][r_]) >= 1 for n_ in LIT_STATES if n_ != "kyb"))
    KZ_ROWSETS = {"kza": {C0}, "kzb": {A248, A250, A394}, "kzc": {A248}, "kzd": {A250}, "kze": {A394}}
    KZ_STS = {"kza": S_KZA, "kzb": S_KZB, "kzc": S_KZC, "kzd": S_KZD, "kze": S_KZE}
    check("kza..kze are k4 with exactly the words of their rows changed (kza CONFIG0 0x114F9537; kzb 0x9a0248 0x0A247444, 0x9a0250 0x0BB80091, 0x9a0394 0x000028C8; kzc 0x9a0248 only; kzd 0x9a0250 only; kze 0x9a0394 only); CONFIG1, CONFIG2, CONFIG3, CONFIG4, MR1..3, 0x9a03e4 and 0x9a0254 are k4's",
          all({r_ for r_ in SD_REGS if st_[r_] != S_K4[r_]} == KZ_ROWSETS[n_] and len(st_) == 13 and k_state_named(n_) == st_ for n_, st_ in KZ_STS.items())
          and (S_KZA[C0], S_KZB[A248], S_KZB[A250], S_KZB[A394], S_KZC[A248], S_KZD[A250], S_KZE[A394]) == (0x114F9537, 0x0A247444, 0x0BB80091, 0x000028C8, 0x0A247444, 0x0BB80091, 0x000028C8)
          and all(st_[r_] == S_K4[r_] for st_ in KZ_STS.values() for r_ in (C1, C2, C3, MR1, MR2, MR3, A3E4, A254))
          and upd(S_KZA, [(r_, S_KZB[r_]) for r_ in (A248, A250, A394)]) == S_KYB and upd(S_KZC, [(A250, S_KZD[A250]), (A394, S_KZE[A394])]) == S_KZB and upd(upd(S_KYB, [(C2, 0x85120A11), (C3, 0x24002729)]), []) == S_KX
          and all(sum(1 for r_ in SD_REGS if st_[r_] != LIT_STATES[m_][r_]) >= 1 for n_, st_ in KZ_STS.items() for m_ in LIT_STATES if m_ != n_))
    KW_STS = {"kwa": (S_KWA, 0x000020C8), "kwb": (S_KWB, 0x00002898), "kwc": (S_KWC, 0x000024B0)}
    check("kwa, kwb, kwc are k4 with exactly 0x9a0394 changed (kwa 0x000020C8, kwb 0x00002898, kwc 0x000024B0; k4 0x00002098, K6 and kze 0x000028C8); every other register (CONFIG0..4, 0x9a0248, 0x9a0250, 0x9a0254, 0x9a03e4, MR1..3) is k4's",
          all({r_ for r_ in SD_REGS if st_[r_] != S_K4[r_]} == {A394} and st_[A394] == v_ and len(st_) == 13 and k_state_named(n_) == st_ for n_, (st_, v_) in KW_STS.items())
          and S_K4[A394] == 0x00002098 == 8344 and S_KZE[A394] == 0x000028C8 == 10440 == S_KYB[A394] and (S_KWA[A394], S_KWB[A394], S_KWC[A394]) == (8392, 10392, 9392)
          and all(st_[r_] == S_K4[r_] for st_, _ in KW_STS.values() for r_ in SD_REGS if r_ != A394)
          and len({S_K4[A394], S_KWA[A394], S_KWB[A394], S_KWC[A394], S_KZE[A394]}) == 5 and upd(S_KWA, [(A394, S_KZE[A394])]) == S_KZE == upd(S_KWB, [(A394, S_KZE[A394])]) == upd(S_KWC, [(A394, S_KZE[A394])])
          and all(sum(1 for r_ in SD_REGS if st_[r_] != LIT_STATES[m_][r_]) >= 1 for n_, (st_, _) in KW_STS.items() for m_ in LIT_STATES if m_ != n_))
    check("0x9a0394 of kwa = the low 8 bits of K6's value on k4's other bits ((k4 & ~0xff) | (K6 & 0xff)); of kwb = bit 11 of K6's value on k4's low 8 bits ((k4 & 0xff) | (K6 & ~0xff)); of kwc = the number in the middle of k4's and K6's ((8344 + 10440) / 2 = 9392); none of the three is a value of K6_ROWS",
          S_KWA[A394] == (S_K4[A394] & ~0xFF) | (S_KZE[A394] & 0xFF) and S_KWB[A394] == (S_K4[A394] & 0xFF) | (S_KZE[A394] & ~0xFF) and S_KWC[A394] * 2 == S_K4[A394] + S_KZE[A394]
          and (S_K4[A394] ^ S_KZE[A394]) == 0x0850 and (S_K4[A394] ^ S_KWA[A394]) == 0x0050 and (S_K4[A394] ^ S_KWB[A394]) == 0x0800 and all(v_ not in {x_ for _, x_ in K6_ROWS if _ == A394} for v_ in (S_KWA[A394], S_KWB[A394], S_KWC[A394])))
    KV_STS = {"kva": (S_KVA, 0x00002088), "kvb": (S_KVB, 0x00002090), "kvc": (S_KVC, 0x000020A0), "kvd": (S_KVD, 0x000020A8), "kve": (S_KVE, 0x000020B8), "kvf": (S_KVF, 0x000020C0)}
    KV_FLD = {"kva": 17, "kvb": 18, "kvc": 20, "kvd": 21, "kve": 23, "kvf": 24}                  # the field bits 7:3 of 0x9a0394 (k4 19, K6 / kze / kwa 25)
    KV_SV = tuple(st_[A394] for st_, _ in KV_STS.values())
    check("kva .. kvf are k4 with exactly 0x9a0394 changed (0x00002088, 0x00002090, 0x000020A0, 0x000020A8, 0x000020B8, 0x000020C0; k4 0x00002098); every other register (CONFIG0..4, 0x9a0248, 0x9a0250, 0x9a0254, 0x9a03e4, MR1..3) is k4's",
          all({r_ for r_ in SD_REGS if st_[r_] != S_K4[r_]} == {A394} and st_[A394] == v_ and len(st_) == 13 and k_state_named(n_) == st_ for n_, (st_, v_) in KV_STS.items())
          and KV_SV == (8328, 8336, 8352, 8360, 8376, 8384) and all(st_[r_] == S_K4[r_] for st_, _ in KV_STS.values() for r_ in SD_REGS if r_ != A394)
          and len({S_K4[A394], S_KWA[A394], S_KWB[A394], S_KWC[A394], S_KZE[A394]} | set(KV_SV)) == 11
          and all(sum(1 for r_ in SD_REGS if st_[r_] != LIT_STATES[m_][r_]) >= 1 for n_, (st_, _) in KV_STS.items() for m_ in LIT_STATES if m_ != n_))
    check("0x9a0394 of kva .. kvf: k4's upper 24 bits and bits 2:0 clear, the field bits 7:3 = 17 / 18 / 20 / 21 / 23 / 24 (k4 19, kwa 25, K6 25: k4 -2 / -1 / +1 / +2 / +4 / +5); none is a value of K6_ROWS, of k4, of kwa .. kwc or of kze's 0x28c8",
          (S_K4[A394] >> 3) & 0x1F == 19 and (S_KWA[A394] >> 3) & 0x1F == 25 and (S_KZE[A394] >> 3) & 0x1F == 25
          and all(((st_[A394] >> 3) & 0x1F) == KV_FLD[n_] and (st_[A394] & 7) == 0 and (st_[A394] >> 8) == (S_K4[A394] >> 8) for n_, (st_, _) in KV_STS.items())
          and tuple(KV_FLD[n_] - 19 for n_ in KV_STS) == (-2, -1, 1, 2, 4, 5)
          and all(v_ not in {x_ for _, x_ in K6_ROWS if _ == A394} | {S_K4[A394], S_KWA[A394], S_KWB[A394], S_KWC[A394], S_KZE[A394]} for v_ in KV_SV))
    check("kuc is k4 with exactly CONFIG0 (0x114F9537) and 0x9a0394 (0x000020A0) changed; every other register (CONFIG1..4, 0x9a0248, 0x9a0250, 0x9a0254, 0x9a03e4, MR1..3) is k4's; kuc = kza's CONFIG0 + kvc's 0x9a0394 (13 words); no other known state is kuc",
          {r_ for r_ in SD_REGS if S_KUC[r_] != S_K4[r_]} == {C0, A394} and S_KUC[C0] == 0x114F9537 and S_KUC[A394] == 0x000020A0 and len(S_KUC) == 13 and k_state_named("kuc") == S_KUC
          and all(S_KUC[r_] == S_K4[r_] for r_ in SD_REGS if r_ not in (C0, A394))
          and S_KUC == upd(S_KZA, [(A394, S_KVC[A394])]) == upd(S_KVC, [(C0, S_KZA[C0])]) and S_KUC[C0] == S_KZA[C0] == dict(K6_ROWS)[C0] and S_KUC[A394] == S_KVC[A394] != dict(K6_ROWS)[A394]
          and len({tuple(sorted(S_KUC.items())), tuple(sorted(S_KZA.items())), tuple(sorted(S_KVC.items())), tuple(sorted(S_K4.items()))}) == 4
          and all(sum(1 for r_ in SD_REGS if S_KUC[r_] != LIT_STATES[m_][r_]) >= 1 for m_ in LIT_STATES if m_ != "kuc"))
    check("k6 state = ROWS_SD after column, all 13 registers", S_K6 == state_after("sd") == k_state_named("k6") == LIT_SD_AFTER)
    check("k6x is the k5x state plus the k6 rows: 0x9a03e4 / 0x9a0254 stay at boot", S_K6X[A3E4] == S_BOOT[A3E4] and S_K6X[A254] == S_BOOT[A254] and S_K6X[C1] == 0x30C44419)
    for h_ in ALL_K:
        check("k_state_after(%s) equals the literal state" % h_, k_state_after(h_, LK_BEFORE_STATE.get(h_, S_BOOT)) == LK_AFTER[h_])
    for h_, bef_, aft_ in (("k4m", "k4r", "k4"), ("k5", "k4", "k5"), ("k5a", "k4", "k5"), ("k5x", "k4", "k5x"), ("k6", "k5", "k6"), ("k6", "k5x", "k6x"), ("k3", "boot", "boot"),
                           ("k4", "boot", "k4"), ("k4r", "boot", "k4r")):
        check("K_AFTER_NAME and k_state_after: %s from %s leaves %s" % (h_, bef_, aft_), K_AFTER_NAME[(h_, bef_)] == aft_ and k_state_after(h_, LIT_STATES[bef_]) == LIT_STATES[aft_])
    check("K_AFTER_NAME has exactly the 9 entries of the spec table of the old hands, plus (k6pb, k5) -> k6 (SCRIPT-SPEC-K6pb.md 3.1) and (k6all, boot) -> k6",
          len(K_AFTER_NAME) == 11 and K_AFTER_NAME[("k6pb", "k5")] == "k6" and k_state_after("k6pb", LIT_STATES["k5"]) == LIT_STATES["k6"] and K_AFTER_NAME[("k6all", "boot")] == "k6" and k_state_after("k6all", LIT_STATES["boot"]) == LIT_STATES["k6"] and not any(h_[0] in ("k2pb", "k3pb", "k0pb", "k3pb0", "k4pb0", "k5pb0", "kxpb", "kyapb", "kybpb", "kzapb", "kzbpb", "kzcpb", "kzdpb", "kzepb", "kwapb", "kwbpb", "kwcpb", "kvapb", "kvbpb", "kvcpb", "kvdpb", "kvepb", "kvfpb", "kucpb", "kd5pb", "kd3pb", "kd6pb", "kd7pb") for h_ in K_AFTER_NAME))
    for h_ in ALL_K:
        w_ = [x for x in LK_W[h_] if x[0] not in (SELF_REF, ALERT)]
        flat = []
        for op_ in k_plan(h_):
            if op_[0] in ("rows", "post"):
                flat += [tuple(x) for x in op_[1]]
        # SR rows first, then the post groups: the literal list keeps the SR rows first as well
        check("k_plan(%s) writes exactly the literal values in the literal order (SELF_REF / ALERT aside)" % h_, flat == w_)
        pl_ = k_plan(h_)
        check("k_plan(%s): ALERT on first / off last (not k2n), SR exit after SR entry, a wait of %g us right after the exit (not k1)" % (h_, LK_WAIT[h_] * 1e6),
              (pl_[0] == ("alert_on",) and pl_[-1] == ("alert_off",) if h_ != "k2n" else pl_[0] == ("sr_enter",) and ("alert_on",) not in pl_ and ("alert_off",) not in pl_)
              and (h_ == "k1" or (pl_.index(("sr_exit",)) > pl_.index(("sr_enter",)) and pl_[pl_.index(("sr_exit",)) + 1] == ("wait", LK_WAIT[h_]))))
    check("k5 / k5a / k5x write order: k5 = MR2, C1, 0x9a03e4, 0x9a0254 after the exit; k5x = MR2, C1; k5a = C1, 0x9a03e4, 0x9a0254 in SR then MR2",
          [r_ for r_, _ in LK_W["k5"][3:7]] == [MR2, C1, A3E4, A254] and [r_ for r_, _ in LK_W["k5x"][3:5]] == [MR2, C1] and [r_ for r_, _ in LK_W["k5a"][2:5]] == [C1, A3E4, A254]
          and [o_[0] for o_ in k_plan("k5")].count("rows") == 0 and [o_[0] for o_ in k_plan("k5a")].count("rows") == 1)
    # k_variants: the accepted krw sequences and the refused ones
    for seq_, ok_ in (("krw:k4", True), ("krw:k4,k5", True), ("krw:k4,k5a", True), ("krw:k4,k5x", True), ("krw:k4r,k4m", True), ("krw:k4r,k4m,k5x,k6", True),
                      ("krw:k4,k5,k6", True), ("krw:k4,k5a,k6", True), ("krw:k4r", False), ("krw:k4m", False), ("krw:k5", False), ("krw:k4,k6", False), ("krw:k4r,k5", False),
                      ("krw:k4,k5,k5a", False), ("krw:k4,k5,k6,k6", False), ("krw:k4,k4r", False), ("krw:", False), ("krw:k4,k7", False), ("krw:k1", False), ("krw:k4,k5,k4", False),
                      ("krw:k4r,k4m,k6", False), ("k7", False), ("k45", False), ("k9", False), ("krw:k4,,k5", False)):
        try:
            k_variants(seq_)
            got_ = True
        except SystemExit as e_:
            got_ = e_.code != "usage"
        check("k_variants(%r) is %s" % (seq_, "accepted" if ok_ else "refused (usage)"), got_ == ok_)
    # TIMING*_GEN: the model of the CONFIG values against the literal values of the spec (2.4); a difference stops the work
    for st_name, lit in (("k4", GEN_K4_LIT), ("k4r", GEN_K4_LIT), ("k5", GEN_K5_LIT), ("k5x", GEN_K5_LIT), ("k6", GEN_K6_LIT), ("k6x", GEN_K6_LIT), ("kx", GEN_KX_LIT), ("kya", GEN_KYA_LIT), ("kyb", GEN_KYB_LIT), ("kza", GEN_KZA_LIT), ("kzb", GEN_KZB_LIT), ("kzc", GEN_KZC_LIT), ("kzd", GEN_KZD_LIT), ("kze", GEN_KZE_LIT), ("kwa", GEN_KWA_LIT), ("kwb", GEN_KWB_LIT), ("kwc", GEN_KWC_LIT), ("kva", GEN_KVA_LIT), ("kvb", GEN_KVB_LIT), ("kvc", GEN_KVC_LIT), ("kvd", GEN_KVD_LIT), ("kve", GEN_KVE_LIT), ("kvf", GEN_KVF_LIT), ("kuc", GEN_KUC_LIT), ("kd5", GEN_KD5_LIT), ("kd3", GEN_KD3_LIT), ("kd6", GEN_KD6_LIT), ("kd7", GEN_KD7_LIT)):
        e_ = k_gen_expect(k_state_named(st_name))
        check("GEN model after state %s: %08x %08x %08x equals the spec's literal" % ((st_name,) + lit), (e_[G0], e_[G1], e_[G2]) == lit)
    check("GEN of kx against k4: only TIMING1_GEN tW2R (bits 8..14) +1 (0x11 -> 0x12); TIMING0 / TIMING2 and every other bit as k4; against k6: tR2W (bits 0..7) 0x1b -> 0x18, tW2R 0x13 -> 0x12, tW2P (bits 24..30) 0x1b -> 0x1a",
          GEN_KX_LIT[0] == GEN_K4_LIT[0] and GEN_KX_LIT[2] == GEN_K4_LIT[2] and GEN_KX_LIT[1] == GEN_K4_LIT[1] + 0x100 and ((GEN_KX_LIT[1] >> 8) & 0x7F) == 0x12 and ((GEN_K4_LIT[1] >> 8) & 0x7F) == 0x11
          and (GEN_KX_LIT[1] & 0xFF) == 0x18 and (GEN_K6_LIT[1] & 0xFF) == 0x1B and ((GEN_K6_LIT[1] >> 8) & 0x7F) == 0x13 and ((GEN_KX_LIT[1] >> 24) & 0x7F) == 0x1A and ((GEN_K6_LIT[1] >> 24) & 0x7F) == 0x1B)
    check("GEN of kya: the same as kx (tW2R 0x12, the rest as k4); GEN of kyb: exactly k4's (the four rows move no TIMING*_GEN field); kya differs from kyb",
          GEN_KYA_LIT == GEN_KX_LIT and GEN_KYB_LIT == GEN_K4_LIT and GEN_KYA_LIT != GEN_KYB_LIT and ((GEN_KYA_LIT[1] >> 8) & 0x7F) == 0x12 and ((GEN_KYB_LIT[1] >> 8) & 0x7F) == 0x11)
    check("GEN of kza..kze: each exactly k4's (the CONFIG0 row and the three unnamed rows, alone or together, move no TIMING*_GEN field in the model)",
          GEN_KZA_LIT == GEN_KZB_LIT == GEN_KZC_LIT == GEN_KZD_LIT == GEN_KZE_LIT == GEN_K4_LIT == GEN_KYB_LIT != GEN_KX_LIT)
    check("GEN of kwa, kwb, kwc: each exactly k4's (0x9a0394 at 0x20c8 / 0x2898 / 0x24b0 moves no TIMING*_GEN field in the model, as at 0x28c8 in kze)",
          GEN_KWA_LIT == GEN_KWB_LIT == GEN_KWC_LIT == GEN_K4_LIT == GEN_KZE_LIT != GEN_KX_LIT)
    check("GEN of kva .. kvf: each exactly k4's (0x9a0394 at 0x2088 / 0x2090 / 0x20a0 / 0x20a8 / 0x20b8 / 0x20c0 moves no TIMING*_GEN field in the model, as at 0x20c8 in kwa and 0x28c8 in kze)",
          GEN_KVA_LIT == GEN_KVB_LIT == GEN_KVC_LIT == GEN_KVD_LIT == GEN_KVE_LIT == GEN_KVF_LIT == GEN_K4_LIT == GEN_KWA_LIT == GEN_KZE_LIT != GEN_KX_LIT)
    check("GEN of kuc: exactly k4's (CONFIG0 at 0x114f9537 and 0x9a0394 at 0x20a0 move no TIMING*_GEN field in the model, as in kza and kvc)",
          GEN_KUC_LIT == GEN_KVC_LIT == GEN_KZA_LIT == GEN_K4_LIT != GEN_KX_LIT)
    e_ = k_gen_expect(S_BOOT)
    check("GEN model at boot is the boot GEN", (e_[G0], e_[G1], e_[G2]) == GEN_BOOT_LIT)
    for seen_, ok_ in ((GEN_K4_LIT, True), ((0x28195038, 0x1A051118, 0x07060D12), True), ((0x28195038, 0x1A051118, 0x08060D12), False),
                       ((0x28195038, 0x1A051119, 0x06060D12), False), ((0x28195039, 0x1A051118, 0x06060D12), False), ((0x28195038, 0x1A051118, 0x06060D13), False),
                       (GEN_K5_LIT, False)):
        check("k_gen_ok(k4 state, %08x %08x %08x) = %s" % (seen_ + (ok_,)), k_gen_ok(S_K4, seen_) == ok_)
    for st_, lit_ in ((S_K4, GEN_K4_LIT), (S_K5, GEN_K5_LIT), (S_K5X, GEN_K5_LIT), (S_K6, GEN_K6_LIT), (S_K6X, GEN_K6_LIT), (S_KX, GEN_KX_LIT), (S_KYA, GEN_KYA_LIT), (S_KYB, GEN_KYB_LIT), (S_KZA, GEN_KZA_LIT), (S_KZB, GEN_KZB_LIT), (S_KZC, GEN_KZC_LIT), (S_KZD, GEN_KZD_LIT), (S_KZE, GEN_KZE_LIT), (S_KWA, GEN_KWA_LIT), (S_KWB, GEN_KWB_LIT), (S_KWC, GEN_KWC_LIT), (S_KVA, GEN_KVA_LIT), (S_KVB, GEN_KVB_LIT), (S_KVC, GEN_KVC_LIT), (S_KVD, GEN_KVD_LIT), (S_KVE, GEN_KVE_LIT), (S_KVF, GEN_KVF_LIT), (S_KUC, GEN_KUC_LIT), (S_KD5, GEN_KD5_LIT), (S_KD3, GEN_KD3_LIT), (S_KD6, GEN_KD6_LIT), (S_KD7, GEN_KD7_LIT)):
        check("k_gen_ok: TIMING2_GEN top byte 0x06 and 0x07 both accepted in the state with G1 %08x" % lit_[1], k_gen_ok(st_, lit_) and k_gen_ok(st_, (lit_[0], lit_[1], 0x07000000 | (lit_[2] & 0xFFFFFF))))

    # ---- the guard of the window: exactly the pairs of the hand
    def lit_pairs(h_):
        """The pairs of the literal sequence, and the value each SR row replaces (walking the literal state)."""
        st_ = dict(LK_BEFORE_STATE.get(h_, S_BOOT))
        W_ = LK_W[h_]
        out_ = set()
        if K_SRE in W_:
            i_exit = W_.index(K_SRX)
        else:
            i_exit = -1
        for i_, (reg_, val_) in enumerate(W_):
            if reg_ in (SELF_REF, ALERT):
                continue
            if i_ < i_exit:
                out_.add((reg_, st_[reg_]))
            out_.add((reg_, val_))
            st_[reg_] = val_
        return out_
    cand_k = {v for _, v in LITERAL_PAIRS} | {v for h_ in ALL_K for _, v in LK_W[h_]} | {v for r_ in S_BOOT for v in (S_BOOT[r_], S_K4R[r_], S_K4[r_], S_K5[r_], S_K5X[r_], S_K6[r_], S_K6X[r_])} | {
        0, 1, 2, 0x80000D07, 0x00000D07, 0x80000D06, 0x00000D08, 0x80000D87, 0x10000D07, 0xFFFFFFFF, 0x30C44415, 0x85120911, 0x144F9536}
    for n_ in range(4):
        for p_ in range(256):
            cand_k.add((n_ << 20) | p_)
    regs_k = list(range(0x9A0000, 0x9A1000, 4)) + [0x988000, 0x900330, 0x930334, 0x15B4, 0x9B0590, 0x9A1590, PMU_CPUCTL]
    for h_ in ALL_K:
        want_ = lit_pairs(h_) | {(SELF_REF, 0), (SELF_REF, 1), (ALERT, 0x80000D07), (ALERT, 0x00000D07)}
        acc_ = set()
        with k_window(k_pairs(h_, LK_BEFORE_STATE.get(h_, S_BOOT))):
            for r_ in regs_k:
                for v_ in cand_k:
                    try:
                        check_write(r_, v_)
                        acc_.add((r_, v_))
                    except Refused:
                        pass
        check("guard brute force inside the %s window: exactly the hand's pairs plus SELF_REF / ALERT (%d)" % (h_, len(acc_)), acc_ == want_)
        check("k_pairs(%s) equals the literal pairs" % h_, set(k_pairs(h_, LK_BEFORE_STATE.get(h_, S_BOOT))) == lit_pairs(h_))
    check("K_ACTIVE is closed after the windows", K_ACTIVE[0] is None)
    oacc = set()
    for r_ in regs_k:
        for v_ in cand_k:
            try:
                check_write(r_, v_)
                oacc.add((r_, v_))
            except Refused:
                pass
    check("outside a window exactly the 13 old pairs are still accepted (no kstep value, no SELF_REF, no ALERT)", oacc == LITERAL_PAIRS)
    try:
        with k_window(k_pairs("k4")):
            check("k_window sets K_ACTIVE", K_ACTIVE[0] is not None)
            raise KeyError("x")
    except KeyError:
        pass
    check("k_window closes K_ACTIVE after an exception", K_ACTIVE[0] is None)
    inner_k = FakeBar0()
    g_k = Guarded(inner_k)
    with k_window(k_pairs("k1")):
        for reg_, val_, why_ in ((C0, 0x144F9537, "a k4 row in the k1 window"), (MR1, 0x00100092, "a k4 MR in the k1 window"), (MR1, 0x0010008F, "even the MR value it holds"),
                                 (A3E4, 5, "a k5 row in the k1 window"), (SELF_REF, 2, "SELF_REF 2"), (ALERT, 0, "ALERT 0"), (MR0, 3, "MR0"), (0x988000, 0, "the multicast window")):
            check("k1 window refuses %s" % why_, _refuses(g_k.wr, reg_, val_) and _refuses(g_k.raw_wr, reg_, val_))
    with k_window(k_pairs("k3")):
        for reg_, val_, why_ in ((MR1, 0x00100092, "the k4 MR1 value"), (MR2, 0x002000BF, "the k5 MR2 value"), (MR3, 0x003000E7, "the k4 MR3 value"), (C1, 0x30C44419, "CONFIG1")):
            check("k3 window refuses %s" % why_, _refuses(g_k.wr, reg_, val_))
        for reg_, val_ in L_K3MR:
            g_k.wr(reg_, val_)
        check("k3 window accepts its three same-value MRs", len(inner_k.log) == 3)
    check("... and the refused writes reached nothing", len(inner_k.log) == 3)
    with k_window(k_pairs("k4") | {(MR2, 0x001000BF), (MR3, 0x007000E7), (MR1, 0x00000092), (MR2, 0x002000BC)}):
        for reg_, val_ in ((MR2, 0x001000BF), (MR3, 0x007000E7), (MR1, 0x00000092), (MR2, 0x002000BC)):
            check("inside a kstep window the MR form check still refuses %06x <- %08x even if the pair set held it" % (reg_, val_), _refuses(g_k.wr, reg_, val_))
    with k_window(k_pairs("k4")):
        for h_ in ALL_K:
            for reg_, val_ in LK_W[h_]:
                if reg_ in (SELF_REF, ALERT) or (reg_, val_) in lit_pairs("k4"):
                    continue
                check("k4 window refuses %06x <- %08x of the %s table" % (reg_, val_, h_), _refuses(g_k.wr, reg_, val_))

    # ---- helpers of the kstep cases
    def spy_progress_k(path, texts):
        sd_spy["progress"].append((tuple(t.split()[2] for t in texts), len(cur[0].log)))
        return real_progress_lines(path, texts)

    def mk_envcheck(env, age=0.0, ok=True, boot=None, name="envcheck.json"):
        path_ = os.path.join(tmp, name)
        json.dump({"ok": ok, "boot_id": boot if boot is not None else env.boot_id(), "time": time.time() - age, "problems": [] if ok else ["test"]}, open(path_, "w"))
        return path_

    def kstep_run(f, pg, pp, hand, env=None, snapfile=None, **kw):
        del rt_ev[:], sync_ev[:], sig_ev[:], wait_ev[:], k_sleeps[:]
        sd_spy["progress"], sd_spy["fsync"], sd_spy["fsync_at"] = [], 0, []
        kw.setdefault("ndiv", 82)
        env = env or sd_env()
        if "envcheck" not in kw:
            kw["envcheck"] = mk_envcheck(env)
        globals()["progress_lines"] = spy_progress_k
        os.fsync = spy_fsync
        try:
            return run_full("kstep", hand, f, env=env, snap=snapfile or sp, progress=pp, pg_bar=lambda: pg, **kw)
        finally:
            globals()["progress_lines"] = real_progress_lines
            os.fsync = real_fsync

    def k_world(pre=(), pg=None, hand_env=None):
        f, pg_, pp_ = sd_world(pg)
        for h_ in pre:
            rc_, out_ = kstep_run(f, pg_, pp_, h_, env=hand_env)
            assert rc_ == 0, (h_, out_[-300:])
        f.log.clear()
        f._attempts = 0
        f.violations = []
        return f, pg_, pp_

    def state13(f):
        return {r_: f.r[r_] for r_ in SD_REGS}

    def uni13_ok(f, st_):
        return all(f.r[unicast(r_, i)] == v_ for r_, v_ in st_.items() for i in range(NFBPA))

    def kletters(pp):
        return [ln.split()[2] for ln in open(pp).read().splitlines()]

    # ---- the happy path of every hand and of the krw windows
    for h_ in ALL_K:
        f, pg, pp = k_world(LK_PRE.get(h_, ()))
        pp += ".run"                                                      # a progress file of this run only (the pre hands wrote to the other one)
        calls_k = []
        orig_cw_k = globals()["check_write"]

        def spy_k(reg, val, _c=calls_k, _o=orig_cw_k):
            _c.append((reg, val, K_ACTIVE[0] is not None))
            return _o(reg, val)
        globals()["check_write"] = spy_k
        try:
            rc, out = kstep_run(f, pg, pp, h_)
        finally:
            globals()["check_write"] = orig_cw_k
        W_ = LK_W[h_]
        N_ = len(W_)
        check("%s: rc 0, last line 'STAGE2_STEP kstep-%s OK' (%s)" % (h_, h_, lastline(out)), rc == 0 and lastline(out) == "STAGE2_STEP kstep-%s OK" % h_)
        check("%s: exact write order (%d writes)" % (h_, N_), seq_of(f) == W_)
        check("%s: the MRS (and the post-exit CONFIG1 of k5) are posted raw writes, the others go through the bar's write" % h_,
              [k_ for k_, _, _, _ in f.log] == ["raw" if i_ in raw_idx(h_) else "wr" for i_ in range(N_)])
        ri = raw_idx(h_)
        grp_sizes, pos_, nr_ = LK_POSTED_GROUPS.get(h_, []), 0, []
        for sz_ in grp_sizes:
            nr_ += ri[pos_ + 1:pos_ + sz_]                                    # 2nd, 3rd ... member of a group of posted writes
            pos_ += sz_
        check("%s: the posted groups are %s and nothing is read between the writes of one group" % (h_, grp_sizes),
              sum(grp_sizes) == len(ri) and all(i_ < len(f.log) and f.log[i_][3] == [] for i_ in nr_))
        if ri:
            check("%s: right after the self-refresh exit only the PMC_BOOT_0 read of the bar and the read back of 0x9a031c precede the first posted write" % h_,
                  ri[0] < len(f.log) and f.log[ri[0]][3] == [0, SELF_REF])
        check("%s: violations are %s" % (h_, LK_VIOL.get(h_, [])), f.violations == LK_VIOL.get(h_, []))
        check("%s: final state = the literal state after the hand (broadcast and 16 unicast), SELF_REF 0, ALERT idle" % h_,
              state13(f) == LK_AFTER[h_] and uni13_ok(f, LK_AFTER[h_]) and f.r[SELF_REF] == 0 and f.r[ALERT] == ALERT_IDLE)
        g_lit = LK_GEN.get(h_, GEN_BOOT_LIT)
        check("%s: TIMING0..2_GEN on the fake follow: %08x %08x %08x" % ((h_,) + g_lit), (f.r[G0], f.r[G1], f.r[G2]) == g_lit)
        exp_sleeps = ([(K_ALERT_HOLD, 1)] if h_ == "k1" else [(0.005, W_.index(K_SRE) + 1)])
        check("%s: sleeps %s (the 5 ms after the self-refresh entry, the 1 ms ALERT hold of k1)" % (h_, exp_sleeps), k_sleeps == exp_sleeps)
        check("%s: the busy wait of %g us right after the self-refresh exit (every hand with an exit; k1 has none)" % (h_, LK_WAIT[h_] * 1e6),
              wait_ev == ([] if h_ == "k1" else [(LK_WAIT[h_], W_.index(K_SRX) + 1)]))
        check("%s: signals blocked before the first write and released after the last with the old mask; SCHED_FIFO on / off around the window; sync once before"
              % h_, sig_ev == [("block", 0), ("unblock", N_, "oldmask")] and rt_ev == [("on", 0), ("off", N_)] and sync_ev == [0])
        check("%s: progress lines a and w fsynced before the first write, the timed lines and the result together after the window (one fsync, %d writes done)" % (h_, N_),
              sd_spy["progress"][0] == (("a",), 0) and sd_spy["progress"][1] == (("w",), 0) and len(sd_spy["progress"]) == 3
              and sd_spy["progress"][2] == (tuple(LK_LETTERS[h_] + ["pll-cfg", "result"]), N_) and sd_spy["fsync"] == 3 and sd_spy["fsync_at"] == [0, 0, N_])
        pl_ = open(pp).read().splitlines()
        check("%s: the progress file: a, w, the timed lines, result OK last; timed lines end with [+N us], the first one +0" % h_,
              kletters(pp) == ["a", "w"] + LK_LETTERS[h_] + ["pll-cfg", "result"] and pl_[-1].startswith("KSTEP %s result OK" % h_)
              and all(re.search(r"\[\+\d+ us\]$", ln) for ln in pl_[2:]) and pl_[2].endswith("[+0 us]") and all(ln.startswith("KSTEP %s " % h_) for ln in pl_))
        check("%s: the pll-cfg line carries the 16 CFG words" % h_, any(ln.split()[2] == "pll-cfg" and len(ln.split("unchanged:")[1].split("[")[0].split()) == 16 for ln in pl_))
        check("%s: the bar was opened for writing, every write went through check_write inside the window" % h_,
              wlog[-1] is True and set((r_, v_) for r_, v_, _ in calls_k) >= set(W_) and all(a_ for _, _, a_ in calls_k) and len(calls_k) >= 2 * N_)
        check("%s: both flags closed afterwards" % h_, K_ACTIVE[0] is None and SD_ACTIVE[0] is False)
    # chains: the states hand over to each other, and verify (read only) knows them
    f, pg, pp = k_world()
    for h_, vstage in (("k1", None), ("k2", None), ("k3", None), ("k4", "k4"), ("k5", "k5"), ("k6", "sd")):
        rc, out = kstep_run(f, pg, pp, h_)
        check("chain k1 .. k6: %s OK" % h_, rc == 0)
        if vstage:
            rc, last = run("verify", vstage, f, env=sd_env(), snap=sp, ndiv=82)
            check("verify %s --ndiv 82 after %s: OK" % (vstage, h_), rc == 0 and last == "STAGE2_STEP verify-%s OK" % vstage)
    rc, last = run("verify", "k6", f, env=sd_env(), snap=sp, ndiv=82)
    check("verify k6 is the sd state: OK", rc == 0)
    rc, last = run("verify", "k5", f, env=sd_env(), snap=sp, ndiv=82)
    check("verify k5 after k6 is FAIL (the registers moved)", rc == 1)
    for h_ in ("k1", "k2", "k2n"):
        f.log.clear()
        rc, out = kstep_run(f, pg, pp, h_)
        check("%s in the k6 state (any known state is accepted by the hands that write nothing): OK" % h_, rc == 0 and state13(f) == S_K6)
    f, pg, pp = k_world()
    for h_, vstage in (("k2n", None), ("k4r", "k4r"), ("k4m", "k4"), ("k5a", "k5"), ("k6", "sd")):
        rc, out = kstep_run(f, pg, pp, h_)
        check("chain k2n, k4r, k4m, k5a, k6: %s OK" % h_, rc == 0)
        if vstage:
            rc, last = run("verify", vstage, f, env=sd_env(), snap=sp, ndiv=82)
            check("verify %s after %s: OK (k4r then k4m is the k4 state)" % (vstage, h_), rc == 0)
    check("chain k2n, k4r, k4m, k5a, k6 ends in the sd state", state13(f) == S_K6)
    f, pg, pp = k_world(("k4",))
    rc, out = kstep_run(f, pg, pp, "k5x")
    rc2, last = run("verify", "k5x", f, env=sd_env(), snap=sp, ndiv=82)
    check("k5x after k4: OK, verify k5x OK", rc == 0 and rc2 == 0 and state13(f) == S_K5X)
    rc, last = run("verify", "k5", f, env=sd_env(), snap=sp, ndiv=82)
    check("verify k5 after k5x is FAIL (0x9a03e4 / 0x9a0254 are at their boot values)", rc == 1)
    f.log.clear()
    rc, out = kstep_run(f, pg, pp, "k6")
    rc2, last = run("verify", "k6x", f, env=sd_env(), snap=sp, ndiv=82)
    check("k6 after k5x: OK (state k6x: 0x9a03e4 / 0x9a0254 stay at boot), verify k6x OK", rc == 0 and rc2 == 0 and state13(f) == S_K6X and (f.r[G0], f.r[G1], f.r[G2]) == GEN_K6_LIT)
    rc, last = run("verify", "sd", f, env=sd_env(), snap=sp, ndiv=82)
    check("verify sd after k6x is FAIL (not the full sd state)", rc == 1)
    f, pg, pp = k_world(("k4r",))
    rc, out = kstep_run(f, pg, pp, "k4m")
    check("k4m after k4r: OK, state = k4", rc == 0 and state13(f) == S_K4 and (f.r[G0], f.r[G1], f.r[G2]) == GEN_K4_LIT)
    f, pg, pp = k_world()
    rc, out = kstep_run(f, pg, pp, "k4m")
    check("k4m from boot is refused: precondition 12, nothing written", rc == 12 and not f.log and "k4m" in lastline(out))
    f, pg, pp = k_world(("k4",))
    rc, out = kstep_run(f, pg, pp, "k4m")
    check("k4m after k4 is refused (precondition 12: only after k4r), nothing written", rc == 12 and not f.log)
    for hand_, pre_ in (("k5", ("k4r",)), ("k5x", ("k4r",)), ("k6", ("k4",)), ("k3", ("k4r",)), ("k4r", ("k4",)), ("krw:k4", ("k4",)), ("krw:k4,k5", ("k4r",))):
        f, pg, pp = k_world(pre_)
        rc, out = kstep_run(f, pg, pp, hand_)
        check("%s after %s is refused (precondition 12), nothing written" % (hand_, pre_[0]), rc == 12 and not f.log and f.violations == [])
    # a krw window leaves the card exactly where the variants run one after the other leave it (13 registers, GEN, MRs; broadcast and unicast)
    for seq_ in ("krw:k4", "krw:k4,k5", "krw:k4,k5a", "krw:k4,k5x", "krw:k4r,k4m", "krw:k4r,k4m,k5x,k6", "krw:k4,k5,k6", "krw:k4,k5a,k6"):
        f1, pg, pp = k_world()
        for v_ in k_variants(seq_):
            rc, out = kstep_run(f1, pg, pp, v_)
            assert rc == 0, (seq_, v_, out[-300:])
        f2, pg, pp = k_world()
        rc, out = kstep_run(f2, pg, pp, seq_)
        check("%s: the card after the one window equals the card after the variants run one by one (rc %d)" % (seq_, rc),
              rc == 0 and {a_: f1.r[a_] for a_ in SD_REGS + GEN} == {a_: f2.r[a_] for a_ in SD_REGS + GEN} and uni13_ok(f2, state13(f1)) and state13(f2) == LK_AFTER[seq_]
              and f2.r[SELF_REF] == 0 and f2.r[ALERT] == ALERT_IDLE)
    # NDIV 65: k1 / k2 / k2n at the boot state only
    for h_ in ("k1", "k2", "k2n"):
        f, pg, pp = k_world()
        rc, out = kstep_run(f, pg, pp, h_, env=FakeEnv(metered="877.5"), ndiv=65)
        check("kstep %s --ndiv 65 at the boot clock: OK (START_NDIV=65)" % h_, rc == 0 and seq_of(f) == LK_W[h_])
    for h_ in ("k3", "k4", "k4r", "k4m", "k5", "k5a", "k5x", "k6", "krw:k4", "krw:k4,k5"):
        f, pg, pp = k_world()
        rc, out = kstep_run(f, pg, pp, h_, env=FakeEnv(metered="877.5"), ndiv=65)
        check("kstep %s --ndiv 65 is refused (only k1, k2, k2n): rc 1, nothing written, no scheduler change" % h_, rc == 1 and not f.log and rt_ev == [] and "NDIV 65" in lastline(out))
    f, pg, pp = k_world(("k4",))
    rc, out = kstep_run(f, pg, pp, "k2", env=FakeEnv(metered="877.5"), ndiv=65)
    check("kstep k2 --ndiv 65 when the card is not at the boot state (k4): precondition 12, nothing written", rc == 12 and not f.log)
    f, pg, pp = k_world()
    rc, out = kstep_run(f, pg, pp, "k2", env=sd_env(metered="1107.0"), ndiv=65)
    check("kstep k2 --ndiv 65 with the clock metered 1107.0 -> precondition 12, nothing written", rc == 12 and not f.log)
    with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
        try:
            main(["--ndiv", "97", "kstep", "k2"])
            rc_97 = 0
        except SystemExit as e_:
            rc_97 = e_.code
    check("--ndiv 97 is rejected by the option parser (2): the 1309.5 MHz hand is gone", rc_97 == 2)
    for hand_ in ("k7", "k9", "k45", "k456", "krw:k5", "krw:", None):
        rc, last = run("kstep", hand_, FakeBar0(), env=sd_env(), snap=sp, ndiv=82)
        check("kstep with %r -> usage 2" % (hand_,), rc == 2)

    # ---- failures: an exception at every write of every hand and of the krw windows
    #   before the exit: refusal (rc 13); after the exit but before any MR: rows back, STEP_FAIL, NOT_NEEDED when everything went back; after an MR: no write back,
    #   but once MR2 is out the controller rows still to come are written out once each; then ALERT idle, NEEDED.
    for h_ in ALL_K:
        W_ = LK_W[h_]
        N_ = len(W_)
        pre_state = LK_BEFORE_STATE.get(h_, S_BOOT)
        has_sr = K_SRE in W_
        i_exit = (W_.index(K_SRX) if has_sr else W_.index(K_OFF)) + 1                # 1-based attempt number of the exit write (k1: the alert-off)
        sre_i = W_.index(K_SRE) + 1 if has_sr else None
        on_i = W_.index(K_ON) + 1 if K_ON in W_ else None
        ri_ = raw_idx(h_)
        mr_i = [i_ + 1 for i_ in ri_ if W_[i_][0] in MR_NUM]
        first_mr = min(mr_i or [10 ** 6])
        mr2_i = min([i_ + 1 for i_ in ri_ if W_[i_][0] == MR2] or [10 ** 6])
        ctrl_post = [(i_ + 1, W_[i_]) for i_ in ri_ if W_[i_][0] not in MR_NUM]
        rows_l = []
        stw = dict(pre_state)
        for i_, (r_, v_) in enumerate(W_, 1):
            if r_ not in (SELF_REF, ALERT) and i_ < i_exit:
                rows_l.append((i_, r_, stw[r_]))
            if r_ not in (SELF_REF, ALERT):
                stw[r_] = v_
        for n_ in range(1, N_ + 1):
            f, pg, pp = k_world(LK_PRE.get(h_, ()))
            f.fail_writes = {n_}
            rc, out = kstep_run(f, pg, pp, h_)
            refusal = n_ < i_exit
            post_mr = n_ >= first_mr
            exp_seq = []
            exp_state = dict(pre_state)
            if post_mr:
                if mr2_i <= n_:                                                      # MR2 is out (or its own write raised): the rest of the controller rows is written out, once each
                    exp_seq += [rv_ for i_, rv_ in ctrl_post if i_ >= n_]
                exp_seq.append(K_OFF)
                for r_, v_ in W_[:n_ - 1]:
                    if r_ not in (SELF_REF, ALERT):
                        exp_state[r_] = v_
                for r_, v_ in exp_seq:
                    if r_ not in (SELF_REF, ALERT):
                        exp_state[r_] = v_
            else:
                exp_seq += [(r_, v_) for i_, r_, v_ in reversed(rows_l) if i_ <= n_]
                if sre_i and sre_i <= n_ and n_ <= i_exit:
                    exp_seq.append(K_SRX)
                if on_i and on_i <= n_:
                    exp_seq.append(K_OFF)
            got_seq = [(r_, v_) for _, r_, v_, _ in f.log[n_ - 1:]]
            flag = "REBOOT_NEEDED" if post_mr else "REBOOT_NOT_NEEDED"
            tag_ = "%s write #%d of %d" % (h_, n_, N_)
            if refusal:
                check("%s fails: refusal path, rc 13, SD_REFUSED ... %s, last line REFUSED error" % (tag_, flag),
                      rc == 13 and re.search(r"^SD_REFUSED error \S+: .* %s$" % flag, out, re.M) and lastline(out) == "STAGE2_STEP kstep-%s REFUSED error" % h_)
            else:
                check("%s fails: STEP_FAIL kstep-%s ... %s, rc 1, last line FAIL" % (tag_, h_, flag),
                      rc == 1 and re.search(r"^STEP_FAIL kstep-%s \S+: RuntimeError: .* %s$" % (re.escape(h_), flag), out, re.M)
                      and lastline(out).startswith("STAGE2_STEP kstep-%s FAIL" % h_))
            check("%s fails: the way out writes exactly %s" % (tag_, exp_seq), got_seq == exp_seq)
            check("%s fails: the card ends %s with SELF_REF 0 and ALERT idle" % (tag_, "as written (+ the written-out rows)" if post_mr else "at the state before"),
                  state13(f) == exp_state and uni13_ok(f, exp_state) and f.r[SELF_REF] == 0 and f.r[ALERT] == ALERT_IDLE)
            check("%s fails: the progress file ends with the result line carrying %s" % (tag_, flag),
                  flag in open(pp).read().splitlines()[-1] and open(pp).read().splitlines()[-1].split()[2] == "result")
            check("%s fails: signals released, SCHED_FIFO off, flags closed" % tag_,
                  bool(sig_ev) and bool(rt_ev) and sig_ev[-1][0] == "unblock" and rt_ev[-1][0] == "off" and K_ACTIVE[0] is None)
    # the cases of the spec by name (k5: attempts 1 ALERT on, 2 SR in, 3 SR out, 4 MR2, 5 CONFIG1, 6 0x9a03e4, 7 0x9a0254, 8 ALERT off)
    for n_, want_, why_ in ((4, [(C1, 0x30C44419), (A3E4, 5), (A254, 0x01B09F4A), K_OFF], "MR2 itself raises: it may be out, CONFIG1, 0x9a03e4, 0x9a0254 written out"),
                            (5, [(C1, 0x30C44419), (A3E4, 5), (A254, 0x01B09F4A), K_OFF], "between MR2 and CONFIG1: CONFIG1, 0x9a03e4, 0x9a0254 written out"),
                            (6, [(A3E4, 5), (A254, 0x01B09F4A), K_OFF], "between CONFIG1 and 0x9a03e4: 0x9a03e4 and 0x9a0254 written out"),
                            (7, [(A254, 0x01B09F4A), K_OFF], "at 0x9a0254: it is written out"), (8, [K_OFF], "at the ALERT off: it is written again")):
        f, pg, pp = k_world(("k4",))
        f.fail_writes = {n_}
        rc, out = kstep_run(f, pg, pp, "k5")
        check("k5 fails at write #%d (%s)" % (n_, why_), rc == 1 and [(r_, v_) for _, r_, v_, _ in f.log[n_ - 1:]] == want_ and "REBOOT_NEEDED" in lastline(out) + out)
        check("k5 fails at write #%d: the written-out rows are posted raw writes without a read, MRs are not written again" % n_,
              all(k_ == "raw" for k_, r_, _, _ in f.log[n_ - 1:-1]) and not any(r_ in MR_NUM for _, r_, _, _ in f.log[n_ - 1:]))
    for n_, want_ in ((4, [(C1, 0x30C44419), K_OFF]), (5, [(C1, 0x30C44419), K_OFF]), (6, [K_OFF])):
        f, pg, pp = k_world(("k4",))
        f.fail_writes = {n_}
        rc, out = kstep_run(f, pg, pp, "k5x")
        check("k5x fails at write #%d: %s written out" % (n_, want_), [(r_, v_) for _, r_, v_, _ in f.log[n_ - 1:]] == want_)
    f, pg, pp = k_world()
    f.fail_writes = {8}                                                                # krw:k4,k5: 1 ON, 2 SRE, 3..7 rows, 8 SRX, 9 MR1, 10 MR3, 11 MR2, 12 C1, 13 3E4, 14 254, 15 OFF
    rc, out = kstep_run(f, pg, pp, "krw:k4,k5")
    check("krw:k4,k5 fails at the self-refresh exit (write #8): refusal-free late path, the 5 rows go back, NOT_NEEDED", rc == 1 and state13(f) == S_BOOT and "REBOOT_NOT_NEEDED" in out)
    for n_, want_ in ((11, [(C1, 0x30C44419), (A3E4, 5), (A254, 0x01B09F4A), K_OFF]), (12, [(C1, 0x30C44419), (A3E4, 5), (A254, 0x01B09F4A), K_OFF]), (13, [(A3E4, 5), (A254, 0x01B09F4A), K_OFF])):
        f, pg, pp = k_world()
        f.fail_writes = {n_}
        rc, out = kstep_run(f, pg, pp, "krw:k4,k5")
        check("krw:k4,k5 fails at write #%d: after MR1 / MR3 (done), %s" % (n_, want_), rc == 1 and [(r_, v_) for _, r_, v_, _ in f.log[n_ - 1:]] == want_)
    for n_ in (9, 10):                                                                  # MR1 / MR3 of the k4 group: MR2 is not out: no write-out, rows of the k5 group not written
        f, pg, pp = k_world()
        f.fail_writes = {n_}
        rc, out = kstep_run(f, pg, pp, "krw:k4,k5")
        check("krw:k4,k5 fails at write #%d (k4's MR group, before MR2): only ALERT idle, the k5 rows are not written out" % n_,
              rc == 1 and [(r_, v_) for _, r_, v_, _ in f.log[n_ - 1:]] == [K_OFF])
    # a failure after the exit and before any MR (the wait): the rows go back outside self-refresh
    saved_wait_k = list(WAIT_HOOKS)

    def bad_wait(s_):
        raise RuntimeError("injected wait failure")
    for h_ in ("k5a", "k4", "k4r", "k6", "k5", "k5x", "k2", "k3", "krw:k4,k5a", "krw:k4,k5"):
        f, pg, pp = k_world(LK_PRE.get(h_, ()))
        WAIT_HOOKS[:] = [bad_wait]
        try:
            rc, out = kstep_run(f, pg, pp, h_)
        finally:
            WAIT_HOOKS[:] = saved_wait_k
        W_ = LK_W[h_]
        srows = [(r_, v_) for r_, v_ in W_[W_.index(K_SRE) + 1:W_.index(K_SRX)]]
        stw = dict(LK_BEFORE_STATE.get(h_, S_BOOT))
        back_ = []
        for r_, v_ in srows:
            back_.append((r_, stw[r_]))
            stw[r_] = v_
        want_ = list(reversed(back_)) + [K_OFF]
        check("%s: a failure in the wait after the exit: STEP_FAIL, the rows go back (reverse order) outside self-refresh, no SELF_REF write, ALERT idle, NOT_NEEDED" % h_,
              rc == 1 and re.search(r"^STEP_FAIL kstep-%s \S+: RuntimeError: .* REBOOT_NOT_NEEDED$" % re.escape(h_), out, re.M)
              and [(r_, v_) for _, r_, v_, _ in f.log[W_.index(K_SRX) + 1:]] == want_ and state13(f) == LK_BEFORE_STATE.get(h_, S_BOOT) and f.r[ALERT] == ALERT_IDLE)
    # SystemExit (what the real bar raises on a bus error) and a failing recovery
    for h_, ns_ in (("k4", (1, 2, 3, 8, 9, 10)), ("k5", (3, 4, 5, 6, 7, 8)), ("krw:k4r,k4m,k5x,k6", (9, 12, 14, 15, 16))):
        for n_ in ns_:
            f, pg, pp = k_world()
            if h_ == "k5":
                f, pg, pp = k_world(("k4",))
            f.fail_exit = {n_}
            rc, out = kstep_run(f, pg, pp, h_)
            check("%s SystemExit at write #%d: handled like an exception, SELF_REF 0, ALERT idle, rc 13 or 1" % (h_, n_),
                  rc in (13, 1) and f.r[SELF_REF] == 0 and f.r[ALERT] == ALERT_IDLE and lastline(out).startswith("STAGE2_STEP kstep-%s" % h_))
    f, pg, pp = k_world()
    f.fail_writes = {5, 6}
    rc, out = kstep_run(f, pg, pp, "k4")
    check("k4: a failing row and a failing first recovery write: REBOOT_NEEDED, 'RECOVERY FAILED' in the output", rc == 13 and "RECOVERY FAILED" in out
          and re.search(r"^SD_REFUSED .* REBOOT_NEEDED$", out, re.M))
    f, pg, pp = k_world()
    f.fail_writes = {5}
    f.drop_once = {(SELF_REF, 0)}
    rc, out = kstep_run(f, pg, pp, "k4")
    check("k4: the recovery's SELF_REF <- 0 does not take (reads back 1): it is written once more, then ALERT idle; the refusal ends REBOOT_NOT_NEEDED",
          rc == 13 and seq_of(f) == [K_ON, K_SRE, L_K4ROWS[0], L_K4ROWS[1], (C2, S_BOOT[C2]), (C1, S_BOOT[C1]), (C0, S_BOOT[C0]), K_SRX, K_SRX, K_OFF]
          and f.r[SELF_REF] == 0 and re.search(r"^SD_REFUSED .* REBOOT_NOT_NEEDED$", out, re.M) and "again" in out)
    f, pg, pp = k_world()
    f.fail_writes = {5}
    f.fail_exit = {7}
    rc, out = kstep_run(f, pg, pp, "k4")
    check("k4: a bus error (SystemExit) on the second recovery write: the other recovery writes are still done, 'RECOVERY FAILED', REBOOT_NEEDED, ALERT idle",
          rc == 13 and seq_of(f) == [K_ON, K_SRE, L_K4ROWS[0], L_K4ROWS[1], (C2, S_BOOT[C2]), (C0, S_BOOT[C0]), K_SRX, K_OFF] and "RECOVERY FAILED" in out and "SystemExit" in out
          and re.search(r"^SD_REFUSED .* REBOOT_NEEDED$", out, re.M) and f.r[ALERT] == ALERT_IDLE and f.r[SELF_REF] == 0)
    f, pg, pp = k_world(("k4",))
    f.fail_writes = {5, 6}
    rc, out = kstep_run(f, pg, pp, "k5")
    check("k5: CONFIG1 fails and its write-out fails as well: every remaining row is still tried, 'RECOVERY FAILED', ALERT idle, NEEDED",
          rc == 1 and "RECOVERY FAILED" in out and f.r[ALERT] == ALERT_IDLE and f.r[A3E4] == 5 and f.r[A254] == 0x01B09F4A and "REBOOT_NEEDED" in out)
    # TIMING*_GEN does not follow
    for h_ in ("k4", "k4r", "k6", "k5a", "krw:k4", "krw:k4,k5", "krw:k4,k5a"):
        f, pg, pp = k_world(LK_PRE.get(h_, ()))
        f.freeze_gen = True
        rc, out = kstep_run(f, pg, pp, h_)
        before_ = LK_BEFORE_STATE.get(h_, S_BOOT)
        check("%s with a frozen GEN: refused (gen) in self-refresh, rows back, SELF_REF 0, ALERT idle, no MR, REBOOT_NOT_NEEDED" % h_,
              rc == 13 and re.search(r"^SD_REFUSED gen \S+: .* REBOOT_NOT_NEEDED$", out, re.M) and state13(f) == before_ and f.r[SELF_REF] == 0 and f.r[ALERT] == ALERT_IDLE
              and not any(r_ in (MR1, MR2, MR3) for r_, _ in seq_of(f)) and "ABORT TIMING0..2_GEN" in out)
    f, pg, pp = k_world()
    f.freeze_gen = True
    f.drop_once = {(ALERT, ALERT_IDLE)}
    rc, out = kstep_run(f, pg, pp, "k4")
    check("k4 abort (GEN refused) where the recovery write of ALERT idle does not take: REBOOT_NEEDED (not NOT_NEEDED), still rc 13",
          rc == 13 and "REBOOT_NEEDED" in out and "REBOOT_NOT_NEEDED" not in out and lastline(out) == "STAGE2_STEP kstep-k4 REFUSED gen")
    f0_k = k_world()[0]
    f = StuckSR(dict(f0_k.r))
    f.strict = True
    f.fail_writes = {5}
    rc, out = kstep_run(f, FakeBar0(pg_state()), os.path.join(tmp, "progress-kstuck.log"), "k4")
    check("k4: a SELF_REF that never reads 0 after the recovery: written once more only (no loop), ALERT idle still written, REBOOT_NEEDED (SELF_REF still set)",
          rc == 13 and seq_of(f)[-3:] == [K_SRX, K_SRX, K_OFF] and seq_of(f).count(K_SRX) == 2 and re.search(r"^SD_REFUSED .* REBOOT_NEEDED$", out, re.M))
    f, pg, pp = k_world()
    f.sr_extra = 0x80
    rc, out = kstep_run(f, pg, pp, "k2")
    check("kstep: 0x9a031c is compared on bit 0 only: a read back 0x00000081 after writing 1 is fine", rc == 0 and seq_of(f) == LK_W["k2"])
    for h_ in ("k5", "k5x"):
        f, pg, pp = k_world(("k4",))
        f.freeze_gen = True
        rc, out = kstep_run(f, pg, pp, h_)
        check("%s with a frozen GEN (the check comes after the MR2 / CONFIG1 writes): STEP_FAIL, REBOOT_NEEDED, nothing written back, SELF_REF 0, ALERT idle" % h_,
              rc == 1 and re.search(r"^STEP_FAIL kstep-%s gen: GenMismatch: .* REBOOT_NEEDED$" % h_, out, re.M) and state13(f)[MR2] == 0x002000BF and f.r[C1] == 0x30C44419
              and f.r[SELF_REF] == 0 and f.r[ALERT] == ALERT_IDLE)
    for top, ok_ in ((0x07, True), (0x06, True), (0x09, False), (0x05, False)):
        f, pg, pp = k_world()
        f.gen2_top = top
        rc, out = kstep_run(f, pg, pp, "k4")
        check("k4 with TIMING2_GEN top byte 0x%02x: %s" % (top, "OK" if ok_ else "refused (gen)"), (rc == 0) if ok_ else (rc == 13 and "SD_REFUSED gen" in out))
        if ok_:
            check("k4 with TIMING2_GEN top byte 0x%02x: the byte is recorded in the output" % top, "top byte 0x%02x" % top in out)
    for top in (0x07, 0x06):
        for h_ in ("k5", "k6"):
            f, pg, pp = k_world(LK_PRE.get(h_, ()))
            f.gen2_top = top
            rc, out = kstep_run(f, pg, pp, h_)
            check("%s with TIMING2_GEN top byte 0x%02x: both accepted (draft 2: every hand)" % (h_, top), rc == 0)
    for k_, ok_ in ((4, True), (5, False)):
        f, pg, pp = k_world()
        f.gen_stale_rounds = k_
        rc, out = kstep_run(f, pg, pp, "k4")
        check("k4 with GEN stale for %d rounds (5 are read): %s" % (k_, "OK" if ok_ else "refused (gen)"), (rc == 0) if ok_ else (rc == 13 and "SD_REFUSED gen" in out))
    f, pg, pp = k_world()
    f.drop_regs = {C2}
    rc, out = kstep_run(f, pg, pp, "k4")
    check("k4: a CONFIG2 write that does not take: refused (readback), rows back, rc 13", rc == 13 and "SD_REFUSED readback" in out and state13(f) == S_BOOT)
    f, pg, pp = k_world()
    f.skip_uni = {7}
    rc, out = kstep_run(f, pg, pp, "k4")
    check("k4: unicast copy 7 does not follow: refused (unicast), rows back", rc == 13 and "SD_REFUSED unicast" in out and f.r[C0] == S_BOOT[C0])
    f, pg, pp = k_world(("k4",))
    f.drop_regs = {MR2}
    rc, out = kstep_run(f, pg, pp, "k5")
    check("k5: MR2 that does not take: STEP_FAIL (read back), REBOOT_NEEDED, CONFIG1 / rows not written back", rc == 1 and re.search(r"^STEP_FAIL kstep-k5 \S+: .* read back .* REBOOT_NEEDED$", out, re.M)
          and f.r[A3E4] == 5)
    f, pg, pp = k_world(("k4",))
    f.drop_regs = {C1}
    rc, out = kstep_run(f, pg, pp, "k5")
    check("k5: CONFIG1 that does not take (read back differs after all 4 posted writes): NEEDED, nothing is written out twice, only ALERT idle follows",
          rc == 1 and "REBOOT_NEEDED" in out and seq_of(f) == LK_W["k5"])
    f, pg, pp = k_world()
    f.pll_flip = True
    rc, out = kstep_run(f, pg, pp, "k2")
    check("k2: a PLL CFG word that changed during the window: STEP_FAIL pll-cfg, REBOOT_NEEDED, rc 1, nothing repeated", rc == 1
          and re.search(r"^STEP_FAIL kstep-k2 pll-cfg: .* REBOOT_NEEDED$", out, re.M) and seq_of(f) == LK_W["k2"])
    check("... the progress file says so", open(pp).read().splitlines()[-1].startswith("KSTEP k2 result FAIL pll-cfg REBOOT_NEEDED"))

    # ---- preconditions: nothing is written, no scheduler change
    def k_untouched(f):
        return not f.log and not f.violations and rt_ev == [] and sync_ev in ([], [0])
    for what_, kw_ in (("a V100 unit active", {"units_active": ["hbm-oc"]}),
                       ("the gpu-maint flag missing", {"gpu_maint": False}), ("the clock metered 877.5 at --ndiv 82", {"metered": "877.5"}), ("another PCI id", {"pci_id": "10de:1db4"})):
        f, pg, pp = k_world()
        rc, out = kstep_run(f, pg, pp, "k2", env=sd_env(**kw_))
        check("kstep refused when %s: precondition 12, nothing written" % what_, rc == 12 and k_untouched(f) and "FAIL" in lastline(out))
    # nvidia-smi is not used by kstep: ECC / processes are the envcheck file's business, and a bad environment that only nvidia-smi sees does not stop kstep
    for what_, kw_ in (("ECC enabled", {"ecc": "Enabled"}), ("a process on the V100", {"pids": [4242]}), ("a garbled PIDS report", {"pids_report": "garbled"})):
        f, pg, pp = k_world()
        env_ = sd_env(**kw_)
        rc, out = kstep_run(f, pg, pp, "k2", env=env_, envcheck=mk_envcheck(sd_env()))
        check("kstep does not call nvidia-smi: with %s and an OK envcheck file it still runs (rc 0)" % what_, rc == 0)
        rc, out = run_full("envcheck", os.path.join(tmp, "ec-%s.json" % abs(hash(what_))), FakeBar0(), env=env_)
        doc_ = json.load(open(os.path.join(tmp, "ec-%s.json" % abs(hash(what_)))))
        check("envcheck with %s: not OK, rc 12, last line FAIL, the problem is in the file" % what_, rc == 12 and doc_["ok"] is False and doc_["problems"] and "FAIL" in lastline(out))
    f, pg, pp = k_world()
    ec_ok = os.path.join(tmp, "ec-ok.json")
    rc, out = run_full("envcheck", ec_ok, FakeBar0(), env=sd_env())
    doc_ = json.load(open(ec_ok))
    check("envcheck on a clean environment: rc 0, 'ENVCHECK OK', last line OK, boot_id and time in the file", rc == 0 and "ENVCHECK OK" in out and lastline(out) == "STAGE2_STEP envcheck OK"
          and doc_["ok"] is True and doc_["boot_id"] == "fake-boot" and abs(doc_["time"] - time.time()) < 60)
    rc, out = kstep_run(f, pg, pp, "k2", envcheck=ec_ok)
    check("kstep accepts the file envcheck wrote", rc == 0)
    for what_, ec_ in (("not OK", mk_envcheck(sd_env(), ok=False, name="ec1.json")), ("of another boot", mk_envcheck(sd_env(), boot="other", name="ec2.json")),
                       ("301 s old", mk_envcheck(sd_env(), age=301, name="ec3.json")), ("from the future", mk_envcheck(sd_env(), age=-60, name="ec4.json")),
                       ("missing", os.path.join(tmp, "no-such-envcheck.json")), (None, None)):
        f, pg, pp = k_world()
        rc, out = kstep_run(f, pg, pp, "k2", envcheck=ec_) if ec_ else kstep_run(f, pg, pp, "k2", envcheck="")
        check("kstep refused when the envcheck file is %s: precondition 12, nothing written" % (what_ or "not given"),
              rc == 12 and k_untouched(f) and (what_ is not None or "needs --envcheck" in lastline(out)))
    f, pg, pp = k_world()
    rc, out = kstep_run(f, pg, pp, "k2", envcheck=mk_envcheck(sd_env(), age=299, name="ec5.json"))
    check("kstep accepts an envcheck file 299 s old", rc == 0)
    bad_ec = os.path.join(tmp, "ec-garbled.json")
    open(bad_ec, "w").write("{not json")
    f, pg, pp = k_world()
    rc, out = kstep_run(f, pg, pp, "k2", envcheck=bad_ec)
    check("kstep refused when the envcheck file is not JSON: precondition 12", rc == 12 and k_untouched(f))
    rc, out = run_full("envcheck", None, FakeBar0(), env=sd_env())
    check("envcheck without a file name -> usage 2", rc == 2)
    f, pg, pp = k_world()
    rc, out = kstep_run(f, pg, pp, "k2", env=sd_env(uvm=[1234]))
    check("kstep refused when a process holds /dev/nvidia-uvm open: rc 1, nothing written", rc == 1 and k_untouched(f) and "nvidia-uvm" in lastline(out))
    f, pg, pp = k_world()
    rc, out = kstep_run(f, pg, pp, "k2", env=sd_env(nv=[777]))
    check("kstep refused when a process holds the V100's /dev/nvidia<n> open: rc 1, nothing written", rc == 1 and k_untouched(f) and "777" in lastline(out))
    N0_ = "/dev/nvidia0"
    allow5_ = [(N0_, 2729 + i_, c_) for i_, c_ in enumerate(K_DEV_ALLOW)]
    check("K_DEV_ALLOW is the five comm names of the desktop and nvidia-persistenced", K_DEV_ALLOW == ("gnome-shell", "Xwayland", "mutter-x11-fram", "ibus-x11", "nvidia-persiste"))
    f, pg, pp = k_world()
    rc, out = kstep_run(f, pg, pp, "k2", env=sd_env(holders=allow5_))
    ptxt_ = open(pp).read()
    check("kstep passes holders of /dev/nvidia0 whose comm is on the allow list (all five): rc 0, the window ran", rc == 0 and not k_untouched(f))
    check("... one output line names the device, pid and comm of every passed holder",
          sum(1 for ln_ in out.splitlines() if "dev holders passed" in ln_) == 1
          and all(("%s %d %s" % h_) in out for h_ in allow5_))
    check("... one progress line (before the window line 'w') names them too",
          len([ln_ for ln_ in ptxt_.splitlines() if "a dev-holders-passed" in ln_]) == 1 and all(("%s %d %s" % h_) in ptxt_ for h_ in allow5_)
          and ptxt_.index("dev-holders-passed") < ptxt_.index("KSTEP k2 w "))
    for nm_ in K_DEV_ALLOW:
        f, pg, pp = k_world()
        rc, out = kstep_run(f, pg, pp, "k2", env=sd_env(holders=[(N0_, 77, nm_)]))
        check("kstep passes a single holder %s on /dev/nvidia0" % nm_, rc == 0 and not k_untouched(f))
    f, pg, pp = k_world()
    rc, out = kstep_run(f, pg, pp, "k2", env=sd_env(holders=[(N0_, 2729, "gnome-shell"), (N0_, 4000, "Xwayland")]))
    check("two allowed holders: rc 0, one line with both", rc == 0 and sum(1 for ln_ in out.splitlines() if "dev holders passed" in ln_) == 1)
    for nm_ in K_DEV_ALLOW:
        f, pg, pp = k_world()
        rc, out = kstep_run(f, pg, pp, "k2", env=sd_env(holders=[(UVM_DEV, 4321, nm_)]))
        check("kstep refuses a holder of /dev/nvidia-uvm even when its comm is %s: rc 1, nothing written" % nm_,
              rc == 1 and k_untouched(f) and "4321" in lastline(out))
    for nm_ in ("nvidia-smi", "python3", "sunshine", "llama-server", "gnome-shell2", "gnome-shel", "xwayland", ""):
        f, pg, pp = k_world()
        rc, out = kstep_run(f, pg, pp, "k2", env=sd_env(holders=[(N0_, 2729, "gnome-shell"), (N0_, 5150, nm_)]))
        check("kstep refuses the holder %r of /dev/nvidia0 (not on the allow list, exact match only) next to an allowed one: rc 1, nothing written" % nm_,
              rc == 1 and k_untouched(f) and "5150" in lastline(out) and "dev holders passed" not in out)
    f, pg, pp = k_world()
    rc, out = kstep_run(f, pg, pp, "k2", env=sd_env(holders=[(N0_, 5151, None)]))
    check("kstep refuses a holder of /dev/nvidia0 whose comm cannot be read: rc 1, nothing written", rc == 1 and k_untouched(f) and "5151" in lastline(out))
    f, pg, pp = k_world()
    rc, out = kstep_run(f, pg, pp, "k2", env=sd_env(holders=[(N0_, 2729, "gnome-shell"), (UVM_DEV, 2729, "gnome-shell")]))
    check("the same pid on /dev/nvidia0 and on /dev/nvidia-uvm: refused", rc == 1 and k_untouched(f))
    tbl2_ = {"/proc": ["1", "2", "3", "x"], "/proc/1/fd": ["0", "1"], "/proc/2/fd": ["0", "3", "4"], "/proc/3/fd": ["5"]}
    tgt2_ = {"/proc/1/fd/0": "/dev/nvidia0", "/proc/1/fd/1": "/dev/nvidia0", "/proc/2/fd/0": "/dev/nvidia0", "/proc/2/fd/3": "/dev/nvidia-uvm",
             "/proc/2/fd/4": "/dev/null", "/proc/3/fd/5": "/dev/nvidia1"}
    check("scan_dev_holders gives (device, pid) once per pair, and a pid with two devices shows both",
          scan_dev_holders(("/dev/nvidia0", "/dev/nvidia-uvm"), lambda d_: tbl2_[d_], lambda p_: tgt2_[p_]) == [("/dev/nvidia0", 1), ("/dev/nvidia0", 2), ("/dev/nvidia-uvm", 2)])
    check("read_comm strips the newline; an unreadable comm is None",
          read_comm(7, lambda p_: "gnome-shell\n" if p_ == "/proc/7/comm" else "") == "gnome-shell" and read_comm(8, lambda p_: (_ for _ in ()).throw(FileNotFoundError("gone"))) is None)
    sv_ = {k_: globals()[k_] for k_ in ("scan_dev_holders", "v100_minor", "read_comm")}
    seen_ = []
    globals()["v100_minor"] = lambda: 0
    globals()["scan_dev_holders"] = lambda devs_: seen_.append(devs_) or [("/dev/nvidia0", 5), ("/dev/nvidia-uvm", 6)]
    globals()["read_comm"] = lambda pid_: {5: "gnome-shell", 6: None}[pid_]
    try:
        got_ = RealEnv.dev_openers(None)
    finally:
        globals().update(sv_)
    check("RealEnv.dev_openers asks for /dev/nvidia-uvm and /dev/nvidia<minor> and adds the comm of every holder",
          seen_ == [("/dev/nvidia-uvm", "/dev/nvidia0")] and got_ == [("/dev/nvidia0", 5, "gnome-shell"), ("/dev/nvidia-uvm", 6, None)])
    f, pg, pp = k_world()
    rc, out = kstep_run(f, pg, pp, "k2", env=sd_env(uvm_unreadable=True))
    check("kstep refused when /proc cannot be scanned: rc 1, nothing written", rc == 1 and k_untouched(f))
    for h_, pre_, why_ in (("k5", (), "k5 on the boot state"), ("k6", (), "k6 on the boot state"), ("k6", ("k4",), "k6 after k4 only"), ("k4", ("k4",), "k4 after k4"),
                           ("k3", ("k4",), "k3 after k4"), ("k5", ("k4", "k5"), "k5 after k5"), ("k4m", ("k4r", "k4m"), "k4m after k4m"), ("k4m", (), "k4m from boot"),
                           ("krw:k4", ("k4",), "krw:k4 after k4"), ("k4r", ("k4r",), "k4r after k4r")):
        f, pg, pp = k_world(pre_)
        rc, out = kstep_run(f, pg, pp, h_)
        check("kstep refused: %s (not a state the hand accepts before): precondition 12, nothing written" % why_, rc == 12 and k_untouched(f) and "accepts before" in lastline(out))
    for reg_ in SD_REGS:
        f, pg, pp = k_world()
        f.r[reg_] ^= 0x10
        rc, out = kstep_run(f, pg, pp, "k2")
        check("kstep refused when the card is not one known state, %06x differs (broadcast): precondition 12" % reg_, rc == 12 and k_untouched(f) and "known state" in lastline(out))
        f, pg, pp = k_world()
        f.r[unicast(reg_, 9)] ^= 0x10
        rc, out = kstep_run(f, pg, pp, "k2")
        check("kstep refused when only unicast copy 9 of %06x differs: precondition 12" % reg_, rc == 12 and k_untouched(f) and "unicast" in lastline(out))
    # exactly one known state: every state is recognised, and a card matching two states (a corrupted table) is refused
    for n_, st_ in LIT_STATES.items():
        f, pg, pp = k_world()
        for r_, v_ in st_.items():
            f.r[r_] = v_
            for i_ in range(NFBPA):
                f.r[unicast(r_, i_)] = v_
        gen_ = k_gen_expect(st_)
        for g_ in GEN:
            poke(f, g_, gen_[g_])
        rc, out = kstep_run(f, pg, pp, "k2")
        check("kstep k2 recognises the card in the state %s (any known state)" % n_, rc == 0 and state13(f) == st_)
    saved_names = K_STATE_NAMES
    k_state_named_real = k_state_named
    try:
        globals()["k_state_named"] = lambda n_: k_state_named_real("boot" if n_ == "k4r" else n_)       # k4r = boot: the card matches two states
        f, pg, pp = k_world()
        rc, out = kstep_run(f, pg, pp, "k2")
        check("kstep refused when the card matches two known states: precondition 12, nothing written", rc == 12 and k_untouched(f) and "matches: boot k4r" in lastline(out))
    finally:
        globals()["k_state_named"] = k_state_named_real
    f, pg, pp = k_world(("k4",))
    f.r[unicast(A254, 3)] ^= 1
    rc, out = kstep_run(f, pg, pp, "k5")
    check("kstep k5 refused when unicast copy 3 of 0x9a0254 differs from the k4 state: precondition 12", rc == 12 and k_untouched(f))
    f, pg, pp = k_world(("k4",))
    poke(f, G1, 0x1B05121B)
    rc, out = kstep_run(f, pg, pp, "k5")
    check("kstep k5 refused when TIMING1_GEN does not follow the k4 state", rc == 1 and k_untouched(f) and "TIMING0..2_GEN" in lastline(out))
    f, pg, pp = k_world()
    poke(f, G1, 0x1A051118)
    rc, out = kstep_run(f, pg, pp, "k2")
    check("kstep k2 refused when TIMING1_GEN differs from the snapshot (boot state)", rc == 1 and k_untouched(f))
    f, pg, pp = k_world()
    f.r[SELF_REF] = 1
    rc, out = kstep_run(f, pg, pp, "k2")
    check("kstep refused when SELF_REF bit 0 is 1", rc == 1 and k_untouched(f) and "SELF_REF" in lastline(out))
    f, pg, pp = k_world()
    f.r[ALERT] = ALERT_SET
    rc, out = kstep_run(f, pg, pp, "k2")
    check("kstep refused when ALERT is not 0x00000d07", rc == 1 and k_untouched(f))
    f, pg, pp = k_world()
    f.r[ALERT] = 0x00000D0F
    rc, out = kstep_run(f, pg, pp, "k1")
    check("kstep refused when ALERT carries another low bit", rc == 1 and k_untouched(f))
    pgb = FakeBar0(pg_state())
    pgb.r[C0] ^= 1
    f, pg, pp = k_world(pg=pgb)
    rc, out = kstep_run(f, pg, pp, "k2")
    check("kstep refused when the PG500 value of CONFIG0 is wrong", rc == 1 and k_untouched(f) and "PG500" in lastline(out))
    f, pg, pp = k_world(pg=FakeBar0(boot_state()))
    rc, out = kstep_run(f, pg, pp, "k2")
    check("kstep refused when the PG500 reader shows the V100 values", rc == 1 and k_untouched(f))
    f, pg, pp = k_world()
    rc, out = kstep_run(f, pg, pp, "k2", env=sd_env(pg_pci_id="10de:1db6"))
    check("kstep: the PG500 slot holding another device -> precondition 12, nothing written", rc == 12 and k_untouched(f))
    f, pg, pp = k_world()
    cur[0] = f
    ctx_k = Ctx(sd_env(), lambda w: f, sp, False, ndiv=82, progress=pp, pg_bar=None)
    with contextlib.redirect_stdout(io.StringIO()):
        rc = execute("kstep", "k2", ctx_k)
    check("kstep without a PG500 reader -> precondition 12, nothing written", rc == 12 and not f.log)
    f, pg, pp = k_world()
    rc, out = kstep_run(f, pg, pp, "k2", snapfile=os.path.join(tmp, "missing-snap.json"))
    check("kstep refused with a missing snapshot", rc == 1 and k_untouched(f))
    f, pg, pp = k_world()
    rc, out = kstep_run(f, pg, pp, "k2", env=sd_env(boot_id="another-boot"))
    check("kstep refused with a snapshot of another boot", rc == 1 and k_untouched(f))
    f, pg, pp = k_world()
    doc_ = json.load(open(sp))
    doc_["regs"]["9a0334"] = "002000bf"
    sp_bad = os.path.join(tmp, "snap-k-bad.json")
    json.dump(doc_, open(sp_bad, "w"))
    rc, out = kstep_run(f, pg, pp, "k2", snapfile=sp_bad)
    check("kstep refused when the snapshot is not the boot state (MR2)", rc == 1 and k_untouched(f))
    f, pg, pp = k_world()
    rc, out = kstep_run(f, pg, pp, "k2", allow_pids=[4242])
    check("kstep takes no --allow-pid: refused, nothing written", rc == 1 and k_untouched(f) and "allow-pid" in lastline(out))
    f, pg, pp = k_world()
    rc, out = kstep_run(f, pg, None, "k2")
    check("kstep without --progress is refused, nothing written", rc == 1 and k_untouched(f) and "--progress" in lastline(out))
    f, pg, pp = k_world()
    rc, out = kstep_run(f, pg, os.path.join(tmp), "k2")
    check("kstep with an unwritable progress file (a directory): FAIL before the first write", rc == 1 and k_untouched(f))
    f, pg, pp = k_world()
    saved_rt_k = list(RT_HOOKS)

    def bad_rt():
        raise StepFail("cannot set SCHED_FIFO 50 (test): nothing written")
    RT_HOOKS[:] = [bad_rt, saved_rt_k[1]]
    try:
        rc, out = kstep_run(f, pg, pp, "k2")
    finally:
        RT_HOOKS[:] = saved_rt_k
    check("kstep stops before the window when SCHED_FIFO cannot be set: nothing written", rc == 1 and not f.log and "SCHED_FIFO" in lastline(out))
    f, pg, pp = k_world()
    saved_sig_k = list(SIGMASK_HOOKS)

    def bad_block():
        raise OSError("cannot block signals (test)")
    SIGMASK_HOOKS[:] = [bad_block, saved_sig_k[1]]
    rt_ev.clear()
    try:
        rc, out = kstep_run(f, pg, pp, "k2")
    finally:
        SIGMASK_HOOKS[:] = saved_sig_k
    check("kstep stops before the window when the signals cannot be blocked: nothing written, SCHED_FIFO given back", rc == 1 and not f.log and rt_ev[-1][0] == "off")
    f, pg, pp = k_world()
    del rt_ev[:], sig_ev[:]
    rc, last = run("kstep", "k4", f, env=sd_env(), snap=sp, dry=True, ndiv=82, progress=pp, pg_bar=lambda: pg, envcheck=mk_envcheck(sd_env()))
    check("kstep --dry-run: rc 0, preconditions ran, nothing written, no progress file, no scheduler change", rc == 0 and "dry-run" in last and not f.log
          and rt_ev == [] and not os.path.exists(pp) and sig_ev == [])
    f, pg, pp = k_world()
    rc, last = run("kstep", "k5", f, env=sd_env(), snap=sp, dry=True, ndiv=82, progress=pp, pg_bar=lambda: pg, envcheck=mk_envcheck(sd_env()))
    check("kstep --dry-run on a wrong state is refused as well (precondition 12)", rc == 12 and not f.log)

    # ---- kread: read only
    f = FakeBar0()
    f.r[PMU_CPUCTL], f.r[PMU_EXCI], f.r[PMU_MAILBOX0], f.r[PMU_MAILBOX1] = 0x00000000, 0x00A07E3C, 0x11111111, 0x22222222
    kout = os.path.join(tmp, "kread.json")
    n_wl = len(wlog)
    rc, out = run_full("kread", kout, f, env=FakeEnv(), snap=sp)
    doc_ = json.load(open(kout))
    check("kread: rc 0, last line 'STAGE2_STEP kread OK'", rc == 0 and lastline(out) == "STAGE2_STEP kread OK")
    check("kread table: 16 registers x 17 + 17 single + 16 CFG + 16 COEFF + 4 PMU = 325 distinct addresses", len(KREAD) == 325 == len(set(KREAD)) == len(doc_["regs"]))
    check("kread table: the draft-2 additions are in the table and in the file (0x9a1010, 0x90bc10 .. 0x93bc10, 0x9a0284, MR1..3 on broadcast and unicast)",
          all(a_ in KREAD_OK and ("%06x" % a_) in doc_["regs"] for a_ in (0x9A1010, 0x90BC10, 0x91BC10, 0x92BC10, 0x93BC10, 0x9A0284, MR1, MR2, MR3) + tuple(unicast(m_, i_) for m_ in (MR1, MR2, MR3) for i_ in range(NFBPA))))
    check("kread: the PMU words, ALERT, SELF_REF and the DDLL words are in the file",
          doc_["regs"]["10a0d0"] == "00a07e3c" and doc_["regs"]["10a100"] == "00000000" and doc_["regs"]["10a040"] == "11111111" and doc_["regs"]["10a044"] == "22222222"
          and all(("%06x" % a) in doc_["regs"] for a in (0x9A0590, 0x9A031C, 0x9A11DC, 0x9A0674, 0x9A0678, 0x9A0280, 0x9A0200, 0x9A0218, 0x9A021C, 0x9A0210, 0x9A0390)))
    check("kread table: nothing in the multicast window 0x988000..0x98bfff and no falcon IMEM / DMEM port (0x10a180..0x10a1ff)",
          not any(0x988000 <= a_ < 0x98C000 or 0x10A180 <= a_ < 0x10A200 for a_ in KREAD))
    check("kread: the 13 registers and the 3 GEN registers on the broadcast and all 16 unicast copies, 16 PLL CFG and 16 COEFF words",
          all(("%06x" % unicast(r_, i)) in doc_["regs"] for r_ in SD_REGS + GEN for i in range(NFBPA)) and all(("%06x" % a) in doc_["regs"] for a in PLL_CFG + PLL_COEFF)
          and doc_["errs"] == {})
    check("kread opened the BAR read-only and wrote nothing", wlog[n_wl:] == [False] and not f.log)
    check("kread: no address in 0x988000..0x98bfff, only the table is readable",
          not any(NO_READ[0] <= a < NO_READ[1] for a in KREAD) and _refuses(kread_rd, f, 0x9A0300) and _refuses(kread_rd, f, 0x988000) and _refuses(kread_rd, f, 0x10A104))
    f = FakeBar0()
    f.r[PMU_EXCI] = 0xBAD00000
    f.r[unicast(C3, 5)] = 0xFFFFFFFF
    kout2 = os.path.join(tmp, "kread2.json")
    rc, out = run_full("kread", kout2, f, env=FakeEnv(), snap=sp)
    doc_ = json.load(open(kout2))
    check("kread with unreadable words: the file is written, they are in errs, the command fails (rc 1)", rc == 1 and sorted(doc_["errs"]) == sorted(["10a0d0", "%06x" % unicast(C3, 5)])
          and lastline(out).startswith("STAGE2_STEP kread FAIL unreadable") and "10a100" in doc_["regs"])
    rc, out = run_full("kread", os.path.join(tmp, "kread3.json"), FakeBar0(), env=FakeEnv(pci_id="10de:1db4"), snap=sp)
    check("kread on another PCI id -> precondition 12, no file", rc == 12 and not os.path.exists(os.path.join(tmp, "kread3.json")))
    rc, out = run_full("kread", None, FakeBar0(), env=FakeEnv(), snap=sp)
    check("kread without a file name -> usage 2", rc == 2)
    rc, out = run_full("kread", os.path.join(tmp, "kread4.json"), FakeBar0(), env=FakeEnv(ecc="Enabled", units_active=["hbm-oc"], pids=[1]), snap=sp)
    check("kread has no precondition on ECC, units or processes (like fbparead)", rc == 0)

    # ---- kwatch: read only, rc 20 on HALTED / STOPPED
    kw_fsync = []
    real_fsync_w = os.fsync

    def kw_spy(fd):
        kw_fsync.append(1)
        return real_fsync_w(fd)
    for tag_, bits, ok_ in (("running", 0x00000000, True), ("bits 3 / 6 / 7 only", 0x000000C8, True), ("HALTED (bit 4)", 0x10, False), ("bit 5 only (SLEEPING: not a stop)", 0x20, True),
                            ("both bits", 0x30, False), ("HALTED with other bits", 0x00000013, False)):
        f = FakeBar0()
        f.r[PMU_CPUCTL] = bits
        f.r[PMU_EXCI], f.r[PMU_MAILBOX0], f.r[PMU_MAILBOX1] = 0x00A07E3C, 0xAAAA0001, 0xBBBB0002
        kwo = os.path.join(tmp, "kwatch-%d.txt" % abs(hash(tag_)))
        sl_ = []
        WATCH_SLEEP[:] = [lambda s_, _l=sl_: _l.append(s_)]
        del kw_fsync[:]
        os.fsync = kw_spy
        n_wl = len(wlog)
        try:
            rc, out = run_full("kwatch", None, f, env=FakeEnv(), snap=sp, seconds=3, out=kwo)
        finally:
            os.fsync = real_fsync_w
        lines_ = open(kwo).read().splitlines()
        if ok_:
            check("kwatch %s for 3 s: rc 0, last line 'KWATCH OK', 3 sleeps of 1 s, 4 reads, bit 5 recorded in every line" % tag_,
                  rc == 0 and lastline(out) == "KWATCH OK" and sl_ == [1, 1, 1] and lines_[-1].startswith("KWATCH OK bit5=%d" % (4 if bits & 0x20 else 0))
                  and all(("bit5=%d" % (1 if bits & 0x20 else 0)) in ln_ for ln_ in lines_[1:-1]) and len(lines_) == 6)
        else:
            check("kwatch %s: rc 20, 'KWATCH HALTED' with EXCI / MAILBOX0 / MAILBOX1 / CPUCTL, no sleep" % tag_, rc == 20 and lastline(out).startswith("KWATCH HALTED")
                  and "exci=00a07e3c" in lastline(out) and "mailbox0=aaaa0001" in lastline(out) and "mailbox1=bbbb0002" in lastline(out) and "cpuctl=%08x" % bits in lastline(out)
                  and sl_ == [] and lines_[-1] == lastline(out))
        check("kwatch %s: every line of the file is fsynced (%d lines)" % (tag_, len(lines_)), len(kw_fsync) == len(lines_))
        check("kwatch %s: the BAR was opened read-only, nothing written, no writes in the fake" % tag_, wlog[n_wl:] == [False] and not f.log)
    f = FakeBar0()
    sl_ = []
    kwo = os.path.join(tmp, "kwatch-late.txt")

    def halt_after_two(s_):
        sl_.append(s_)
        if len(sl_) == 2:
            f.r[PMU_CPUCTL] = 0x10
    WATCH_SLEEP[:] = [halt_after_two]
    rc, out = run_full("kwatch", None, f, env=FakeEnv(), snap=sp, seconds=10, out=kwo)
    check("kwatch: the PMU halts at t = 2 s of 10: rc 20 right then (t=2 in the line, 2 sleeps)", rc == 20 and "t=2 " in lastline(out) and sl_ == [1, 1])
    f = FakeBar0()
    f.r[PMU_CPUCTL] = 0xBAD00000
    WATCH_SLEEP[:] = [lambda s_: None]
    rc, out = run_full("kwatch", None, f, env=FakeEnv(), snap=sp, seconds=3, out=os.path.join(tmp, "kwatch-bad.txt"))
    check("kwatch with an unreadable CPUCTL: rc 21, 'KWATCH UNREADABLE'", rc == 21 and lastline(out).startswith("KWATCH UNREADABLE") and "t=0" in lastline(out))
    f = FakeBar0()
    sl_ = []
    WATCH_SLEEP[:] = [lambda s_, _l=sl_: (_l.append(s_), f.r.__setitem__(PMU_CPUCTL, 0xFFFFFFFF) if len(_l) == 2 else None)[0]]
    rc, out = run_full("kwatch", None, f, env=FakeEnv(), snap=sp, seconds=10, out=os.path.join(tmp, "kwatch-bad2.txt"))
    check("kwatch: CPUCTL becomes unreadable at t = 2: rc 21 right then", rc == 21 and "t=2" in lastline(out) and sl_ == [1, 1])
    f = FakeBar0()
    sl_ = []
    WATCH_SLEEP[:] = [lambda s_, _l=sl_: _l.append(s_)]
    rc, out = run_full("kwatch", None, f, env=FakeEnv(), snap=sp, seconds=2, out=os.path.join(tmp, "kwatch-open.txt"))
    check("kwatch with a clean BAR: rc 0", rc == 0)
    cur[0] = FakeBar0()
    ctx_ko = Ctx(FakeEnv(), lambda w: (_ for _ in ()).throw(SystemExit("PMC_BOOT_0 is 0xffffffff (test)")), sp, False, seconds=3, out=os.path.join(tmp, "kwatch-open2.txt"))
    buf_ko = io.StringIO()
    with contextlib.redirect_stdout(buf_ko):
        rc = execute("kwatch", None, ctx_ko)
    check("kwatch when the BAR cannot be opened (PMC_BOOT_0 unreadable): rc 21, 'KWATCH UNREADABLE'", rc == 21 and "KWATCH UNREADABLE" in buf_ko.getvalue())
    # --baseline: 45 reads; HALTED once or one unreadable word -> 22; bit 5 is counted
    for tag_, setup_, want_rc_, want_txt_ in (
            ("clean", lambda f_, l_: None, 0, "BASELINE-OK reads=45 halted=0 unreadable=0 others_unreadable=0 bit5=0"),
            ("bit 5 set from the second read on", lambda f_, l_: f_.r.__setitem__(PMU_CPUCTL, 0x20), 0, "BASELINE-OK reads=45 halted=0 unreadable=0 others_unreadable=0 bit5=44"),
            ("HALTED once (at the 10th read)", lambda f_, l_: f_.r.__setitem__(PMU_CPUCTL, 0x10) if len(l_) == 9 else f_.r.__setitem__(PMU_CPUCTL, 0), 22, "BASELINE-BAD reads=45 halted=1 unreadable=0"),
            ("one unreadable EXCI is only counted", lambda f_, l_: f_.r.__setitem__(PMU_EXCI, 0xBAD00000) if len(l_) == 20 else f_.r.__setitem__(PMU_EXCI, 0x00A07E3C), 0,
             "BASELINE-OK reads=45 halted=0 unreadable=0 others_unreadable=1 bit5=0"),
            ("one unreadable CPUCTL", lambda f_, l_: f_.r.__setitem__(PMU_CPUCTL, 0xFFFFFFFF) if len(l_) == 20 else f_.r.__setitem__(PMU_CPUCTL, 0), 22,
             "BASELINE-BAD reads=45 halted=0 unreadable=1 others_unreadable=0"),
            ("one unreadable CPUCTL and an unreadable EXCI on the same read", lambda f_, l_: (f_.r.__setitem__(PMU_CPUCTL, 0xFFFFFFFF), f_.r.__setitem__(PMU_EXCI, 0xBAD00000))
             if len(l_) == 20 else (f_.r.__setitem__(PMU_CPUCTL, 0), f_.r.__setitem__(PMU_EXCI, 0x00A07E3C)), 22, "BASELINE-BAD reads=45 halted=0 unreadable=1 others_unreadable=0"),
            ("HALTED with an unreadable MAILBOX0 on the same read", lambda f_, l_: (f_.r.__setitem__(PMU_CPUCTL, 0x10), f_.r.__setitem__(PMU_MAILBOX0, 0xFFFFFFFF))
             if len(l_) == 9 else (f_.r.__setitem__(PMU_CPUCTL, 0), f_.r.__setitem__(PMU_MAILBOX0, 0x1)), 22, "BASELINE-BAD reads=45 halted=1 unreadable=0 others_unreadable=1")):
        f = FakeBar0()
        f.r[PMU_EXCI] = 0x00A07E3C
        sl_ = []
        WATCH_SLEEP[:] = [lambda s_, _l=sl_, _f=f, _s=setup_: (_l.append(s_), _s(_f, _l))[0]]
        kwb = os.path.join(tmp, "kwatch-base-%d.txt" % abs(hash(tag_)))
        n_wl = len(wlog)
        rc, out = run_full("kwatch", None, f, env=FakeEnv(), snap=sp, out=kwb, baseline=True)
        check("kwatch --baseline %s: rc %d, '%s', 44 sleeps of 1 s, the BAR read-only" % (tag_, want_rc_, want_txt_), rc == want_rc_ and want_txt_ in lastline(out) and len(sl_) == 44
              and wlog[n_wl:] == [False] and not f.log)
    f = FakeBar0()
    f.r[PMU_MAILBOX1] = 0xFFFFFFFF
    WATCH_SLEEP[:] = [lambda s_: None]
    rc, out = run_full("kwatch", None, f, env=FakeEnv(), snap=sp, out=os.path.join(tmp, "kwatch-base-mb.txt"), baseline=True)
    check("kwatch --baseline with an unreadable MAILBOX1 on every read: rc 0 (only CPUCTL decides), 'others_unreadable=45' recorded",
          rc == 0 and "BASELINE-OK" in lastline(out) and "unreadable=0 others_unreadable=45" in lastline(out))
    f = FakeBar0()
    for r_ in (PMU_EXCI, PMU_MAILBOX0, PMU_MAILBOX1):
        f.r[r_] = 0xBAD00000
    rc, out = run_full("kwatch", None, f, env=FakeEnv(), snap=sp, seconds=3, out=os.path.join(tmp, "kwatch-plain-others.txt"))
    check("kwatch (not the baseline) with EXCI / MAILBOX0 / MAILBOX1 unreadable and CPUCTL fine: rc 0 'KWATCH OK' (only CPUCTL decides UNREADABLE)", rc == 0 and "KWATCH OK" in lastline(out))
    f = FakeBar0()
    f.r[PMU_CPUCTL] = 0x10
    for r_ in (PMU_EXCI, PMU_MAILBOX0, PMU_MAILBOX1):
        f.r[r_] = 0xBAD00000
    rc, out = run_full("kwatch", None, f, env=FakeEnv(), snap=sp, seconds=3, out=os.path.join(tmp, "kwatch-plain-halt.txt"))
    check("kwatch HALTED with the three other words unreadable: rc 20, they are written as unreadable(...)", rc == 20 and lastline(out).count("unreadable(") == 3)
    for kw_ in ({"seconds": 0, "out": "x"}, {"seconds": 3600 + 1, "out": "x"}, {"seconds": 3, "out": None}, {"seconds": None, "out": "x"}):
        rc, out = run_full("kwatch", None, FakeBar0(), env=FakeEnv(), snap=sp, **kw_)
        check("kwatch with %s -> usage 2" % kw_, rc == 2)
    WATCH_SLEEP[:] = saved_watch

    # ---- nvidia-smi with a limit (run_nsmi), envcheck on a hung nvidia-smi, the /proc scan for the V100's device nodes
    class FakeProc:
        def __init__(self):
            self.killed, self.polls = 0, 0

        def poll(self):
            self.polls += 1
            return None

        def kill(self):
            self.killed += 1

        def wait(self, *a, **k):
            raise AssertionError("wait() was called on a process that may sit in D state")
    tclock, procs = [0.0], []

    def fake_popen(cmd, **kw):
        procs.append(FakeProc())
        return procs[-1]
    try:
        run_nsmi(["nvidia-smi"], limit=60, poll=0.5, popen=fake_popen, clock=lambda: tclock[0], sleep=lambda s_: tclock.__setitem__(0, tclock[0] + s_))
        raised_ = False
    except RmHung:
        raised_ = True
    check("run_nsmi: a process that never returns -> RmHung at the 60 s limit, kill sent exactly once, wait() never called, polled every 0.5 s (121 polls)",
          raised_ and procs[0].killed == 1 and tclock[0] == 60.0 and procs[0].polls == 121)
    check("K_NSMI_LIMIT is the default limit (60 s) and the poll interval is 0.5 s", run_nsmi.__defaults__[:2] == (K_NSMI_LIMIT, 0.5) and K_NSMI_LIMIT == 60.0)
    check("run_nsmi on a command that returns: (rc, output)", run_nsmi([sys.executable, "-I", "-c", "print('hello'); raise SystemExit(3)"], limit=30, poll=0.05) == (3, "hello"))
    check("run_nsmi on a command that does not exist: rc 127", run_nsmi(["no-such-command-stage2-test"])[0] == 127)
    t_start = time.monotonic()
    try:
        run_nsmi([sys.executable, "-I", "-c", "import time; time.sleep(60)"], limit=1.0, poll=0.1)
        raised_ = False
    except RmHung:
        raised_ = True
    check("run_nsmi on a real process that does not return: RmHung after the limit (< 20 s, did not wait for the process)", raised_ and time.monotonic() - t_start < 20)
    saved_nsmi = globals()["run_nsmi"]

    def hung_nsmi(*a, **k):
        raise RmHung("nvidia-smi did not return within 60 s (test)")
    globals()["run_nsmi"] = hung_nsmi
    try:
        for what_, fn_ in (("ecc_mode", RealEnv().ecc_mode), ("pids", RealEnv().pids), ("pids_report", RealEnv().pids_report)):
            check("RealEnv.%s goes through the limited nvidia-smi: RmHung comes out (no 'timeout 30' wrapper that could hang)" % what_, _raises(fn_, RmHung))
    finally:
        globals()["run_nsmi"] = saved_nsmi

    class HungEnv(FakeEnv):
        def ecc_mode(self):
            raise RmHung("nvidia-smi did not return within 60 s (test)")
    ec_h = os.path.join(tmp, "ec-hung.json")
    rc, out = run_full("envcheck", ec_h, FakeBar0(), env=HungEnv())
    doc_ = json.load(open(ec_h))
    check("envcheck with a hung nvidia-smi: rc 23, 'ENVCHECK RM_HUNG', last line FAIL RM_HUNG, the file says not OK", rc == 23 and "ENVCHECK RM_HUNG" in out and lastline(out) == "STAGE2_STEP envcheck FAIL RM_HUNG"
          and doc_["ok"] is False)

    class NoSmiEnv(FakeEnv):
        def _no(self, *a):
            raise AssertionError("kstep used nvidia-smi")
        pids = ecc_mode = pids_report = _no
    f, pg, pp = k_world()
    rc, out = kstep_run(f, pg, pp, "k2", env=NoSmiEnv(**dict(sd_env().d)), envcheck=mk_envcheck(sd_env()))
    check("kstep makes no nvidia-smi call at all (pids, ecc_mode, pids_report would raise): rc 0", rc == 0 and seq_of(f) == LK_W["k2"])
    tbl_ = {"/proc": ["10", "11", "12", "13", "self"], "/proc/10/fd": ["0", "1"], "/proc/11/fd": ["0"], "/proc/12/fd": ["3"], "/proc/13/fd": []}
    tgt_ = {"/proc/10/fd/0": "/dev/null", "/proc/10/fd/1": "/dev/nvidia1", "/proc/11/fd/0": "/dev/nvidia0", "/proc/12/fd/3": "/dev/nvidia-uvm"}
    check("scan_devs finds the users of /dev/nvidia-uvm and of the V100's /dev/nvidia1 only (not /dev/nvidia0), scan_uvm only the first",
          scan_devs(("/dev/nvidia-uvm", "/dev/nvidia1"), lambda d_: tbl_[d_], lambda p_: tgt_[p_]) == [10, 12] and scan_uvm(lambda d_: tbl_[d_], lambda p_: tgt_[p_]) == [12])
    check("v100_minor reads 'Device Minor' of the V100's /proc entry", v100_minor(lambda p_: "Model:\t\tTesla V100\nDevice Minor: \t1\n" if p_.endswith("%s/information" % BDF.lower()) else "") == 1)
    check("v100_minor: an unreadable or garbled information file is a Refused (unknown is not 'nobody')",
          _raises(lambda: v100_minor(lambda p_: (_ for _ in ()).throw(OSError("no such file"))), Refused) and _raises(lambda: v100_minor(lambda p_: "nothing here"), Refused))

    # ======================================================================================== the enclosure hands (SCRIPT-SPEC-Q.md draft 2)
    Q_V = 0x8000A3C7                                                      # REFR before the window: high 16 bits 0x8000, the low bits are whatever the running card has
    Q_VOFF = 0x0000A3C7                                                   # v & 0x7fffffff, as a literal
    QE_ON = [(0x9A0280, 0xFFFFFFFF), (0x9A0200, 0x07901000)]
    QE_OFF = [(0x9A0280, 0x00000000), (0x9A0200, 0x07901800)]
    QR_OFF, QR_ON = (0x9A0210, Q_VOFF), (0x9A0210, Q_V)
    LQ_W = {      # the literal write sequence of every q hand (SCRIPT-SPEC-Q.md section 4)
        "k2q": [K_ON] + QE_ON + [K_SRE, K_SRX] + QE_OFF + [K_OFF],
        "k2qr": [K_ON] + QE_ON + [K_SRE, K_SRX, QR_OFF] + QE_OFF + [QR_ON, K_OFF],
        "k3q": [K_ON] + QE_ON + [K_SRE, K_SRX, QR_OFF] + L_K3MR + QE_OFF + [QR_ON, K_OFF],
        "k3q2": QE_ON + [QR_OFF] + L_K3MR + QE_OFF + [QR_ON],
        "k4q": [K_ON] + QE_ON + [K_SRE] + L_K4ROWS + [K_SRX, QR_OFF] + L_K4MR + QE_OFF + [QR_ON, K_OFF],
        "k5q": [K_ON] + QE_ON + [K_SRE, K_SRX, QR_OFF] + L_K5POST + QE_OFF + [QR_ON, K_OFF],
    }
    LQ_GROUP = {"k3q": L_K3MR, "k3q2": L_K3MR, "k4q": L_K4MR, "k5q": L_K5POST}           # the deferred (posted) group of each hand
    LQ_PLAN = {      # the literal op list of every q hand (T = 20 us, t = 1 us)
        "k2q": [("alert_on",), ("encl_on",), ("sr_enter",), ("sr_exit",), ("wait", 20e-6), ("encl_off",), ("alert_off",)],
        "k2qr": [("alert_on",), ("encl_on",), ("sr_enter",), ("sr_exit",), ("wait", 20e-6), ("refr_off",), ("wait", 1e-6), ("wait", 1e-6), ("encl_off",), ("alert_off",)],
        "k3q": [("alert_on",), ("encl_on",), ("sr_enter",), ("sr_exit",), ("wait", 20e-6), ("refr_off",), ("wait", 1e-6), ("post", tuple(L_K3MR), "defer"), ("wait", 1e-6),
                ("encl_off",), ("check", tuple(L_K3MR)), ("alert_off",)],
        "k3q2": [("encl_on",), ("refr_off",), ("wait", 1e-6), ("post", tuple(L_K3MR), "defer"), ("wait", 1e-6), ("encl_off",), ("check", tuple(L_K3MR))],
        "k4q": [("alert_on",), ("encl_on",), ("sr_enter",), ("rows", tuple(L_K4ROWS)), ("gen",), ("sr_exit",), ("wait", 20e-6), ("refr_off",), ("wait", 1e-6),
                ("post", tuple(L_K4MR), "defer"), ("wait", 1e-6), ("encl_off",), ("check", tuple(L_K4MR)), ("alert_off",)],
        "k5q": [("alert_on",), ("encl_on",), ("sr_enter",), ("sr_exit",), ("wait", 20e-6), ("refr_off",), ("wait", 1e-6), ("post", tuple(L_K5POST), "defer"), ("wait", 1e-6),
                ("encl_off",), ("check", tuple(L_K5POST)), ("gen",), ("alert_off",)],
    }
    LQ_OPS = {      # the letters of the time-stamped progress lines after the window
        "k2q": ["alert-on", "encl-on", "sr-enter", "sr-exit", "encl-off", "alert-off"],
        "k2qr": ["alert-on", "encl-on", "sr-enter", "sr-exit", "refr-off", "encl-off", "alert-off"],
        "k3q": ["alert-on", "encl-on", "sr-enter", "sr-exit", "refr-off", "post", "encl-off", "check", "alert-off"],
        "k3q2": ["encl-on", "refr-off", "post", "encl-off", "check"],
        "k4q": ["alert-on", "encl-on", "sr-enter", "rows", "gen", "sr-exit", "refr-off", "post", "encl-off", "check", "alert-off"],
        "k5q": ["alert-on", "encl-on", "sr-enter", "sr-exit", "refr-off", "post", "encl-off", "check", "gen", "alert-off"],
    }
    LQ_PRE = {"k5q": ("k4",)}
    LQ_BEFORE = {"k5q": S_K4}
    LQ_AFTER = {"k2q": S_BOOT, "k2qr": S_BOOT, "k3q": S_BOOT, "k3q2": S_BOOT, "k4q": S_K4, "k5q": S_K5}
    LQ_GEN = {"k2q": GEN_BOOT_LIT, "k2qr": GEN_BOOT_LIT, "k3q": GEN_BOOT_LIT, "k3q2": GEN_BOOT_LIT, "k4q": GEN_K4_LIT, "k5q": GEN_K5_LIT}
    LQ_VIOL = {"k3q2": ["MR write 9a0334 <- 0020009e while SELF_REF = 0, ALERT = 0", "MR write 9a0330 <- 0010008f while SELF_REF = 0, ALERT = 0",
                        "MR write 9a0338 <- 003000e0 while SELF_REF = 0, ALERT = 0"],      # by design: k3q2 has no ALERT (the one place the strict model of the sd window is not kept)
               "k5q": ["controller row 9a0294 <- 30c44419 while SELF_REF = 0", "controller row 9a03e4 <- 00000005 while SELF_REF = 0",
                       "controller row 9a0254 <- 01b09f4a while SELF_REF = 0"]}
    Q_NEVER = (0x9A0218, 0x9A0310, 0x9A0314)                              # never written
    Q_EXPECT_LINE = "enclosure before: 9a0280=00000000 9a0284=00000000 9a0200=07901800 9a0210=8000a3c7 (unicast low: %s) 9a0218=c0000001" % " ".join(["a3c7"] * 16)
    LQ_OLD_HASH = {      # md5 (first 16 hex digits) of repr(k_plan(hand)) and repr(sorted(k_pairs(hand))) taken from the tool 3717bc3a (before the q hands), written down here
        "k1": ("5a726d62c2072ac8", "d751713988987e93"), "k2": ("0e9f2556d5ff1cbf", "d751713988987e93"), "k2n": ("662c9c5d412e3315", "d751713988987e93"),
        "k3": ("35a8c75d4e457e17", "71184a66769b6648"), "k4": ("0e5b94ce28e942e3", "8725973139ad11ab"), "k4r": ("1668c273cec2ca1d", "ed54dbefd204c4d1"),
        "k4m": ("48b4a8ed92914460", "3725eac347d03a30"), "k5": ("0feaed5d97d6451b", "f4eb16991cf521c9"), "k5a": ("c3fdb4a75640e35f", "debb19bd34994bf1"),
        "k5x": ("ad4645edc2d95539", "ce60480fc8da6086"), "k6": ("05220e5fd1c7cc4c", "2d39d91abfd2b7b4"),
        "krw:k4": ("0e5b94ce28e942e3", "8725973139ad11ab"), "krw:k4,k5": ("bf565455e2f7cb19", "a21682e745c85396"), "krw:k4,k5a": ("8136d9de68878ec6", "57d57e95a753e456"),
        "krw:k4,k5x": ("09540e554032dc12", "99a0eed6e0110002"), "krw:k4r,k4m": ("0e5b94ce28e942e3", "8725973139ad11ab"),
        "krw:k4r,k4m,k5x,k6": ("7e018fcbb01babcb", "a80a8beaba364f38"), "krw:k4,k5,k6": ("6d9f47e645f4fe30", "0ed768fe06cbb467"), "krw:k4,k5a,k6": ("41da5525e96dd9fa", "24d38d0f885244ad"),
    }

    def q_world(pre=(), refr=Q_V, over=None, uni=None):
        """A fake at the state after `pre` with the five enclosure words as a q hand needs them (broadcast and the 16 unicast copies); over = {register: value} for
        all copies, uni = {(register, FBPA): value} for single copies; ENCL implements only some bits; the strict model of the q hands is on."""
        f, pg_, pp_ = k_world(pre)
        vals_ = {0x9A0280: 0, 0x9A0284: 0, 0x9A0200: 0x07901800, 0x9A0210: refr, 0x9A0218: 0xC0000001}
        vals_.update(over or {})
        for r_, v_ in vals_.items():
            poke(f, r_, v_)
        for (r_, i_), v_ in (uni or {}).items():
            f.r[unicast(r_, i_)] = v_
        f.wmask = {0x9A0280: 0x000F0F0F}                                  # ENCL: only some bits exist (which ones is not known); 0xffffffff reads back as this
        f.q_mode = True
        return f, pg_, pp_

    def q_pos(h_, items):
        """The 0-based position of the list `items` inside the literal sequence of h_."""
        W_ = LQ_W[h_]
        return next(i_ for i_ in range(len(W_)) if W_[i_:i_ + len(items)] == items)

    def lq_raw_idx(h_):
        """The 0-based positions of the posted (raw) writes of a q hand: REFR off, the MR group, the three writes of encl_off."""
        W_ = LQ_W[h_]
        idx_ = {W_.index(QE_OFF[0]), W_.index(QE_OFF[1])}
        if QR_OFF in W_:
            idx_ |= {W_.index(QR_OFF), W_.index(QR_ON)}
        if h_ in LQ_GROUP:
            idx_ |= set(range(q_pos(h_, LQ_GROUP[h_]), q_pos(h_, LQ_GROUP[h_]) + len(LQ_GROUP[h_])))
        return idx_

    import hashlib
    # ---- the tables, the plans and the guard pairs against literal values
    check("K_QHANDS literal; K_HANDS is still the 11 old hands", K_QHANDS == ("k2q", "k2qr", "k3q", "k3q2", "k4q", "k5q") and len(K_HANDS) == 11 and not set(K_HANDS) & set(K_QHANDS))
    check("Q constants literal: K_Q_WAIT 1 us, the refresh limit 31 us, the five words, the ENCL / FBCTL values, 0x9a0218 = 0xc0000001, the REFR high 16 bits, the never-written register 0x9a0218 (0x9a0310 / 0x9a0314 are left to the p kind of the guard)",
          (K_Q_WAIT, K_REFRESH_LIMIT_US, Q_REGS, Q_ENCL_ON, Q_ENCL_OFF, Q_FBCTL_ON, Q_FBCTL_OFF, Q_0218_VAL, Q_REFR_BIT31, Q_REFR_HI_MASK, Q_REFR_HI_VAL, Q_GUARD_NEVER)
          == (1e-6, 31, (0x9A0280, 0x9A0284, 0x9A0200, 0x9A0210, 0x9A0218), 0xFFFFFFFF, 0, 0x07901000, 0x07901800, 0xC0000001, 0x80000000, 0xFFFF0000, 0x80000000, (0x9A0218,)))
    check("K_QPOST is the table of k3 (K3_MR) / k3q2 (K3_MR) / k4q (K4_MR) / k5q (K5_POST); k2q and k2qr have no group",
          K_QPOST == {"k3q": K3_MR, "k3q2": K3_MR, "k4q": K4_MR, "k5q": K5_POST} and list(K_QPOST["k5q"]) == L_K5POST and list(K_QPOST["k4q"]) == L_K4MR)
    check("K_Q_BEFORE literal (k2q k2qr any state; k3q k3q2 k4q boot only; k5q after k4 only); K_BEFORE unchanged",
          K_Q_BEFORE == {"k2q": K_STATE_NAMES, "k2qr": K_STATE_NAMES, "k3q": ("boot",), "k3q2": ("boot",), "k4q": ("boot",), "k5q": ("k4",)}
          and all(k_before_names(h_) == K_Q_BEFORE[h_] for h_ in K_QHANDS) and K_BEFORE == {"k1": K_STATE_NAMES, "k2": K_STATE_NAMES, "k2n": K_STATE_NAMES, "k3": ("boot",),
              "k4": ("boot",), "k4r": ("boot",), "k4m": ("k4r",), "k5": ("k4",), "k5a": ("k4",), "k5x": ("k4",), "k6": ("k5", "k5x")})
    for h_ in K_QHANDS:
        check("k_plan(%s) is the literal op list of SCRIPT-SPEC-Q section 4.3" % h_, k_plan(h_) == LQ_PLAN[h_])
        check("k_variants(%s) = (%s,); the waits are 20 us (after the exit) and 1 us (around refr_off / the MR group)" % (h_, h_), k_variants(h_) == (h_,)
              and all(o_[1] in (20e-6, 1e-6) for o_ in k_plan(h_) if o_[0] == "wait"))
    check("k2qr is k3q without its post and check ops (the ops of k3q minus those two are the ops of k2qr, wait for wait)",
          [o_ for o_ in k_plan("k3q") if o_[0] not in ("post", "check")] == k_plan("k2qr"))
    check("k2q has no refr_off, the other q hands all have one", ("refr_off",) not in k_plan("k2q") and all(("refr_off",) in k_plan(h_) for h_ in K_QHANDS if h_ != "k2q"))
    old_ops = {"alert_on", "hold", "sr_enter", "rows", "gen", "sr_exit", "wait", "post", "alert_off"}
    check("the 11 old hands and the krw windows use none of the new ops; their post ops have 2 members (no defer); no check op",
          all({o_[0] for o_ in k_plan(h_)} <= old_ops and all(len(o_) == 2 for o_ in k_plan(h_) if o_[0] == "post") for h_ in ALL_K))
    for h_ in ALL_K:
        pre_b = LK_BEFORE_STATE.get(h_, S_BOOT)
        hp_ = hashlib.md5(repr(k_plan(h_)).encode()).hexdigest()[:16]
        hq_ = hashlib.md5(repr(sorted(k_pairs(h_, pre_b))).encode()).hexdigest()[:16]
        check("k_plan(%s) and k_pairs(%s) (an old hand / krw window) are those of the tool 3717bc3a (written-down md5s %s %s)" % (h_, h_, hp_, hq_), (hp_, hq_) == LQ_OLD_HASH[h_])
        check("k_pairs(%s) (an old hand) is the literal pairs, and the same with a REFR value given: no ENCL / FBCTL / REFR / 0x9a0218 pair ever" % h_,
              set(k_pairs(h_, pre_b)) == lit_pairs(h_) and k_pairs(h_, pre_b, Q_V) == k_pairs(h_, pre_b)
              and not any(r_ in (0x9A0280, 0x9A0200, 0x9A0210, 0x9A0218, 0x9A0284, 0x9A0310, 0x9A0314) for r_, _ in k_pairs(h_, pre_b, Q_V)))

    def lit_pairs_q(h_, refr=Q_V):
        W_ = LQ_W[h_]
        st_ = dict(LQ_BEFORE.get(h_, S_BOOT))
        i_exit = W_.index(K_SRX) if K_SRE in W_ else -1
        out_ = set()
        for i_, (reg_, val_) in enumerate(W_):
            if reg_ in (SELF_REF, ALERT):
                continue
            if reg_ in st_ and i_ < i_exit:
                out_.add((reg_, st_[reg_]))
            out_.add((reg_, val_))
            if reg_ in st_:
                st_[reg_] = val_
        return out_ | {(0x9A0280, 0xFFFFFFFF), (0x9A0280, 0), (0x9A0200, 0x07901000), (0x9A0200, 0x07901800)}
    for h_ in K_QHANDS:
        want_ = lit_pairs_q(h_)
        check("k_pairs(%s) = the pairs of its literal sequence, the 4 enclosure pairs, and (REFR, v), (REFR, v & 0x7fffffff) when the refresh is switched off" % h_,
              set(k_pairs(h_, LQ_BEFORE.get(h_, S_BOOT), Q_V)) == want_ and ((0x9A0210, Q_V) in want_) == (h_ != "k2q"))
        check("k_pairs(%s) without v has no REFR pair at all (the REFR writes are refused)" % h_, not any(r_ == 0x9A0210 for r_, _ in k_pairs(h_, LQ_BEFORE.get(h_, S_BOOT))))
    regs_q = [0x9A0280, 0x9A0284, 0x9A0200, 0x9A0204, 0x9A0210, 0x9A0214, 0x9A0218, 0x9A021C, 0x9A0310, 0x9A0314, 0x9A0318, 0x9A0300, SELF_REF, ALERT,
              MR1, MR2, MR3, C0, C1, C2, C3, C4, A3E4, A254, A248, A250, A394, 0x9A0590, 0x988000, 0x900210, 0x910280]
    cand_q = {0, 1, 2, 0xFFFFFFFF, 0xFFFFFFFE, 0x07901000, 0x07901800, 0x07901801, 0x07900800, 0x07901C00, 0x7FFFFFFF, 0x80000000, 0xC0000001, 0xC0000000, 0x80000D07, 0x00000D07,
              Q_V, Q_VOFF, Q_V ^ 1, Q_V ^ 0x8000, Q_VOFF | 0x80000000, Q_V & 0xFFFF0000, 0x00000005, 0x30C44415} | {v_ for h_ in K_QHANDS for _, v_ in LQ_W[h_]} | {
        S_[r_] for S_ in (S_BOOT, S_K4, S_K5) for r_ in S_}
    for h_ in K_QHANDS:
        want_ = lit_pairs_q(h_) | {(SELF_REF, 0), (SELF_REF, 1), (ALERT, 0x80000D07), (ALERT, 0x00000D07)}
        acc_ = set()
        with k_window(k_pairs(h_, LQ_BEFORE.get(h_, S_BOOT), Q_V)):
            for r_ in regs_q:
                for v_ in cand_q:
                    try:
                        check_write(r_, v_)
                        acc_.add((r_, v_))
                    except Refused:
                        pass
        check("guard brute force inside the %s window: exactly its pairs plus SELF_REF / ALERT (%d); REFR takes only v and v & 0x7fffffff; ENCL / FBCTL only their 4 values" % (h_, len(acc_)),
              acc_ == want_)
        check("%s window: 0x9a0218, 0x9a0310, 0x9a0314 are refused for every candidate value (also 0xc0000001)" % h_, not any(r_ in Q_NEVER for r_, _ in acc_))
        with k_window(k_pairs(h_, LQ_BEFORE.get(h_, S_BOOT), Q_V) | {(r_, v_) for r_ in Q_NEVER for v_ in (0xC0000001, 0, 0xFFFFFFFF)}):
            check("%s window: 0x9a0218 / 0x9a0310 / 0x9a0314 are refused by the guard even when the pair set holds them (wr and raw_wr, any value)" % h_,
                  all(_refuses(Guarded(FakeBar0()).wr, r_, v_) and _refuses(Guarded(FakeBar0()).raw_wr, r_, v_) for r_ in Q_NEVER for v_ in (0xC0000001, 0, 0xFFFFFFFF)))
    with k_window({(0x9A0218, 5), (0x9A0310, 0), (0x9A0314, 7), (0x9A0290, 0x144F9537)}):
        check("K_ACTIVE with (0x9A0218, x), (0x9A0310, x), (0x9A0314, x) mixed in: the three are refused, the other pair is not",
              all(_refuses(check_write, r_, v_) for r_, v_ in ((0x9A0218, 5), (0x9A0310, 0), (0x9A0314, 7))) and _raises(lambda: check_write(0x9A0290, 0x144F9537), Refused) is False)
    check("K_ACTIVE is closed after the q guard tests", K_ACTIVE[0] is None)
    for h_ in K_QHANDS:
        check("k_state_after(%s) equals the literal state (k2q k2qr k3q k3q2 leave the state, k4q = k4, k5q = k5)" % h_, k_state_after(h_, LQ_BEFORE.get(h_, S_BOOT)) == LQ_AFTER[h_])
    check("k4q from boot is the k4 state, k5q from k4 is the k5 state, k2q and k2qr from every state are that state",
          k_state_after("k4q", S_BOOT) == S_K4 and k_state_after("k5q", S_K4) == S_K5
          and all(k_state_after(h2_, k_state_named(n_)) == k_state_named(n_) for n_ in K_STATE_NAMES for h2_ in ("k2q", "k2qr")))
    # rd_any: 0xffffffff and 0xbadxxxxx are values, the ordinary read keeps taking them for a bus error
    rb_ = RealBar0.__new__(RealBar0)
    rb_.m = bytearray(0x1000000)
    struct.pack_into("<I", rb_.m, 0x9A0280, 0xFFFFFFFF)
    struct.pack_into("<I", rb_.m, 0x9A0284, 0xBAD0F00D)
    check("RealBar0.rd_any returns 0xffffffff and 0xbadxxxxx; rd refuses both (bus error); rd_any still refuses the multicast window",
          rb_.rd_any(0x9A0280) == 0xFFFFFFFF and rb_.rd_any(0x9A0284) == 0xBAD0F00D and _raises(lambda: rb_.rd(0x9A0280), SystemExit) and _raises(lambda: rb_.rd(0x9A0284), SystemExit)
          and _raises(lambda: rb_.rd_any(0x988C6C), SystemExit))
    fk_ = FakeBar0()
    poke(fk_, 0x9A0280, 0xFFFFFFFF)
    check("FakeBar0.rd_any returns 0xffffffff, FakeBar0.rd raises; Guarded passes rd_any through", fk_.rd_any(0x9A0280) == 0xFFFFFFFF and _raises(lambda: fk_.rd(0x9A0280), SystemExit)
          and Guarded(fk_).rd_any(0x9A0280) == 0xFFFFFFFF)
    fk_ = FakeBar0()
    fk_.strict = fk_.q_mode = True
    fk_.raw_wr(MR1, 0x0010008F)
    fk_.raw_wr(0x9A0210, 0x00001234)
    check("the strict q model of the fake: an MR outside the enclosure is recorded", any("outside the enclosure" in v_ for v_ in fk_.violations))
    fk_ = FakeBar0()
    fk_.strict = fk_.q_mode = True
    fk_.r[SELF_REF] = 1
    fk_.raw_wr(0x9A0280, 0)
    fk_.raw_wr(0x9A0210, 0x00001234)
    check("the strict q model of the fake: ENCL <- 0 and REFR off while SELF_REF = 1 are recorded", "ENCL <- 0 while SELF_REF = 1" in fk_.violations and "REFR off while SELF_REF = 1" in fk_.violations)

    # ---- the happy path of every q hand
    for h_ in K_QHANDS:
        f, pg, pp = q_world(LQ_PRE.get(h_, ()))
        pp += ".run"
        rc, out = kstep_run(f, pg, pp, h_)
        W_ = LQ_W[h_]
        N_ = len(W_)
        check("%s: rc 0, last line 'STAGE2_STEP kstep-%s OK' (%s)" % (h_, h_, lastline(out)), rc == 0 and lastline(out) == "STAGE2_STEP kstep-%s OK" % h_)
        check("%s: exact write order (%d writes)" % (h_, N_), seq_of(f) == W_)
        if seq_of(f) != W_:
            continue                                                      # the details below index the log: the failed check above says it
        grp_ = LQ_GROUP.get(h_)
        gi_ = q_pos(h_, grp_) if grp_ else None
        raw_ = lq_raw_idx(h_)
        check("%s: REFR off, the MR group and the three writes of encl_off are posted (raw) writes; everything else goes through the bar's write" % h_,
              [k_ for k_, _, _, _ in f.log] == ["raw" if i_ in raw_ else "wr" for i_ in range(N_)])
        if grp_:
            check("%s: nothing is read between the posted writes of the group" % h_, all(f.log[i_][3] == [] for i_ in range(gi_ + 1, gi_ + len(grp_))))
        if QR_OFF in W_:
            i_off, i_on = W_.index(QR_OFF), W_.index(QR_ON)
            win_reads = [r_ for k_ in range(i_off + 1, i_on + 1) for r_ in f.log[k_][3]]
            exp_win = [0x9A0210, 0] if grp_ else [0x9A0210]
            check("%s: the reads while the auto refresh is off (REFR off write .. REFR <- v write) are exactly %s (REFR once%s)" % (h_, exp_win, ", PMC_BOOT_0 once" if grp_ else ""), win_reads == exp_win)
            i_last = i_on
            check("%s: the three writes of encl_off (ENCL, FBCTL, REFR) follow each other with nothing read between them; REFR off and the first MR / encl_off write too" % h_,
                  f.log[W_.index(QE_OFF[0]) + 1][3] == [] and f.log[i_on][3] == [])
        else:
            i_last = W_.index(QE_OFF[1])
            check("%s: ENCL and FBCTL of encl_off are written one after the other with nothing read between them" % h_, f.log[i_last][3] == [])
        after_ = f.log[i_last + 1][3] if i_last + 1 < N_ else f._reads
        pre_ = [0, 0x9A0280, 0x9A0200] + ([0x9A0210] if QR_OFF in W_ else [])
        check("%s: after the last encl_off write: PMC_BOOT_0, then ENCL, FBCTL%s are read back, then the rest" % (h_, ", REFR" if QR_OFF in W_ else ""), after_[:len(pre_)] == pre_)
        if grp_:
            check("%s: the read back and agree of the group come after that (every group register and its 16 unicast copies read)" % h_,
                  all(r_ in after_[len(pre_):] and all(unicast(r_, i2_) in after_[len(pre_):] for i2_ in range(NFBPA)) for r_, _ in grp_))
        if QR_OFF in W_:
            check("%s: REFR off write is v & 0x7fffffff, REFR on write is v, in that order%s" % (h_, ", around the MR group" if grp_ else ""),
                  [x_ for x_ in seq_of(f) if x_[0] == 0x9A0210] == [QR_OFF, QR_ON] and (not grp_ or W_.index(QR_OFF) < gi_ < W_.index(QR_ON)))
        check("%s: no write to 0x9a0218, 0x9a0310 or 0x9a0314" % h_, not any(r_ in Q_NEVER for r_, _ in seq_of(f)))
        check("%s: violations are %s" % (h_, LQ_VIOL.get(h_, [])), f.violations == LQ_VIOL.get(h_, []))
        check("%s: final state = the literal state, SELF_REF 0, ALERT idle, ENCL 0, 0x9a0284 0, FBCTL 0x07901800, REFR v (bit 31 set), 0x9a0218 untouched" % h_,
              state13(f) == LQ_AFTER[h_] and uni13_ok(f, LQ_AFTER[h_]) and f.r[SELF_REF] == 0 and f.r[ALERT] == ALERT_IDLE and f.r[0x9A0280] == 0 and f.r[0x9A0284] == 0
              and f.r[0x9A0200] == 0x07901800 and f.r[0x9A0210] == Q_V and f.r[0x9A0218] == 0xC0000001)
        g_lit = LQ_GEN[h_]
        check("%s: TIMING0..2_GEN follow: %08x %08x %08x" % ((h_,) + g_lit), (f.r[G0], f.r[G1], f.r[G2]) == g_lit)
        check("%s: sleeps %s" % (h_, [(0.005, W_.index(K_SRE) + 1)] if K_SRE in W_ else []), k_sleeps == ([(0.005, W_.index(K_SRE) + 1)] if K_SRE in W_ else []))
        exp_waits = []
        if K_SRX in W_:
            exp_waits.append((20e-6, W_.index(K_SRX) + 1))
        if QR_OFF in W_:
            exp_waits += [(1e-6, W_.index(QR_OFF) + 1), (1e-6, gi_ + len(grp_) if grp_ else W_.index(QR_OFF) + 1)]
        check("%s: the busy waits: %s" % (h_, exp_waits), wait_ev == exp_waits)
        check("%s: signals blocked before the first write and released after the last; SCHED_FIFO on / off around the window; sync once before" % h_,
              sig_ev == [("block", 0), ("unblock", N_, "oldmask")] and rt_ev == [("on", 0), ("off", N_)] and sync_ev == [0])
        pl_ = open(pp).read().splitlines()
        nwr_ = len([1 for r_, _ in W_ if r_ not in (SELF_REF, ALERT)])
        exp_letters = ["a", "a", "w"] + LQ_OPS[h_] + ["wr"] * nwr_ + (["refresh-off"] if QR_OFF in W_ else []) + ["pll-cfg", "result"]
        check("%s: the progress file: a (preconditions), a (the enclosure words), w, the ops, one wr line per write, refresh-off, pll-cfg, result OK last" % h_,
              kletters(pp) == exp_letters and pl_[-1].startswith("KSTEP %s result OK" % h_) and pl_[2].split()[2] == "w")
        check("%s: four progress writes (a, a, w before the first write, the timed lines after the window), 4 fsyncs" % h_,
              sd_spy["progress"][0] == (("a",), 0) and sd_spy["progress"][1] == (("a",), 0) and sd_spy["progress"][2] == (("w",), 0) and len(sd_spy["progress"]) == 4
              and sd_spy["fsync"] == 4 and sd_spy["fsync_at"] == [0, 0, 0, N_])
        check("%s: the enclosure line (the five words, REFR with the low 16 bits of its 16 unicast copies) is in the output and in the progress file, with the literal values" % h_,
              ("  " + Q_EXPECT_LINE) in out.splitlines() and any(ln_.startswith("KSTEP %s a %s" % (h_, Q_EXPECT_LINE)) for ln_ in pl_))
        rl_ = [ln_ for ln_ in pl_ if " refresh-off " in ln_]
        n_reads_exp = 2 if grp_ else 1
        check("%s: %s in the progress file" % (h_, "one `KSTEP %s refresh-off <N> us, reads %d`" % (h_, n_reads_exp) if QR_OFF in W_ else "no refresh-off line"),
              (len(rl_) == 1 and re.match(r"^KSTEP %s refresh-off \d+ us, reads %d( over 31 us)?$" % (h_, n_reads_exp), rl_[0]) is not None) if QR_OFF in W_ else rl_ == [])
        check("%s: both flags closed afterwards" % h_, K_ACTIVE[0] is None and SD_ACTIVE[0] is False)

    def with_clock(step_s, fn):
        t_ = [0.0]

        def pc():
            t_[0] += step_s
            return t_[0]
        saved_pc = time.perf_counter
        time.perf_counter = pc
        try:
            return fn()
        finally:
            time.perf_counter = saved_pc
    for step_s, over_ in ((1e-9, False), (1e-3, True)):
        for h_ in ("k2qr", "k3q", "k3q2", "k4q", "k5q"):
            f, pg, pp = q_world(LQ_PRE.get(h_, ()))
            pp += ".clk"
            rc, out = with_clock(step_s, lambda: kstep_run(f, pg, pp, h_))
            rl_ = [ln_ for ln_ in open(pp).read().splitlines() if " refresh-off " in ln_]
            check("%s with a clock that advances %g s per call: the refresh-off line %s `over 31 us`" % (h_, step_s, "has" if over_ else "has no"),
                  rc == 0 and len(rl_) == 1 and (rl_[0].endswith(" over 31 us") == over_) and re.match(r"^KSTEP %s refresh-off \d+ us, reads \d" % h_, rl_[0]) is not None)
    # a slow wait (40 us each, real time): the refresh stays off for more than 31 us and the line says so
    saved_wait_slow = list(WAIT_HOOKS)

    def slow_wait(s_):
        end_ = time.perf_counter() + 40e-6
        while time.perf_counter() < end_:
            pass
    for h_ in ("k2qr", "k3q", "k5q"):
        f, pg, pp = q_world(LQ_PRE.get(h_, ()))
        pp += ".slow"
        WAIT_HOOKS[:] = [slow_wait]
        try:
            rc, out = kstep_run(f, pg, pp, h_)
        finally:
            WAIT_HOOKS[:] = saved_wait_slow
        rl_ = [ln_ for ln_ in open(pp).read().splitlines() if " refresh-off " in ln_]
        check("%s with waits of 40 us: rc 0 and the line says `over 31 us` (%s)" % (h_, rl_), rc == 0 and len(rl_) == 1 and rl_[0].endswith(" over 31 us"))
    f, pg, pp = q_world()
    rc, out = with_clock(1e-3, lambda: kstep_run(f, pg, pp, "k2q"))
    check("k2q never switches the refresh off: no refresh-off line even with a slow clock", rc == 0 and not any(" refresh-off " in ln_ for ln_ in open(pp).read().splitlines()))
    # gc is off for the window and back as it was
    gc_ev = []
    saved_wait_gc = list(WAIT_HOOKS)
    WAIT_HOOKS[:] = [lambda s_: gc_ev.append(gc.isenabled())]
    try:
        gc.enable()
        f, pg, pp = q_world()
        rc, out = kstep_run(f, pg, pp, "k3q")
        after_on = gc.isenabled()
        gc.disable()
        f, pg, pp = q_world()
        rc2, out2 = kstep_run(f, pg, pp, "k3q")
        after_off = gc.isenabled()
        gc.enable()
        f, pg, pp = q_world()
        f.fail_writes = {LQ_W["k3q"].index(QR_OFF) + 1}
        rc3, out3 = kstep_run(f, pg, pp, "k3q")
        after_fail = gc.isenabled()
    finally:
        WAIT_HOOKS[:] = saved_wait_gc
        gc.enable()
    check("the garbage collector is off inside the window (every wait of three k3q runs saw it off), on again after it when it was on, still off when it was off, on after a failed window",
          rc == 0 and rc2 == 0 and rc3 == 1 and gc_ev and not any(gc_ev) and after_on and not after_off and after_fail)

    # ---- the preconditions: the five words on the broadcast and the 16 unicast copies; any one different -> Precondition (rc 12), nothing written
    cases_pre = [("ENCL not 0", {0x9A0280: 1}, None), ("ENCL 0xffffffff left over", {0x9A0280: 0xFFFFFFFF}, None), ("0x9a0284 not 0", {0x9A0284: 1}, None),
                 ("FBCTL 0x07901000", {0x9A0200: 0x07901000}, None), ("FBCTL 0x07901801", {0x9A0200: 0x07901801}, None),
                 ("REFR bit 31 = 0", {0x9A0210: 0x0000A3C7}, None), ("REFR high 16 bits 0x8001", {0x9A0210: 0x8001A3C7}, None), ("REFR high 16 bits 0xc000", {0x9A0210: 0xC000A3C7}, None),
                 ("0x9a0218 = 0xc0000000", {0x9A0218: 0xC0000000}, None), ("0x9a0218 = 0", {0x9A0218: 0}, None),
                 ("one ENCL unicast copy not 0", None, {(0x9A0280, 5): 1}), ("one 0x9a0284 unicast copy not 0", None, {(0x9A0284, 11): 2}),
                 ("one FBCTL unicast copy 0x07901000", None, {(0x9A0200, 0): 0x07901000}), ("one 0x9a0218 unicast copy not 0xc0000001", None, {(0x9A0218, 15): 0}),
                 ("one REFR unicast copy with high 16 bits 0x0000", None, {(0x9A0210, 7): 0x0000A3C7}), ("one REFR unicast copy with high 16 bits 0x8001", None, {(0x9A0210, 2): 0x8001A3C7})]
    for h_ in K_QHANDS:
        for what_, over_, uni_ in cases_pre:
            f, pg, pp = q_world(LQ_PRE.get(h_, ()), over=over_, uni=uni_)
            f.log.clear()
            rc, out = kstep_run(f, pg, pp, h_)
            check("%s with %s: precondition rc 12, nothing written, no scheduler change, the words in the last line" % (h_, what_),
                  rc == 12 and k_untouched(f) and "FAIL precondition" in lastline(out) and "enclosure before: 9a0280=" in lastline(out) and "nothing written" in lastline(out))
    for h_ in K_QHANDS:
        for what_, val_ in (("high 16 bits 0x8001", 0x8001A3C7), ("bit 31 = 0", 0x0000A3C7), ("high 16 bits 0xc000", 0xC000A3C7)):
            f, pg, pp = q_world(LQ_PRE.get(h_, ()))
            f.r[0x9A0210] = val_                                          # the broadcast word only: the 16 unicast copies still hold v
            f.log.clear()
            rc, out = kstep_run(f, pg, pp, h_)
            check("%s with the broadcast REFR %08x (%s) and the 16 unicast copies fine: precondition rc 12, nothing written" % (h_, val_, what_),
                  rc == 12 and k_untouched(f) and "FAIL precondition" in lastline(out) and "nothing written" in lastline(out))
    f, pg, pp = q_world(uni={(0x9A0210, 3): 0x80005555, (0x9A0210, 9): 0x80000001})
    rc, out = kstep_run(f, pg, pp, "k3q")
    check("k3q with the low 16 bits of two REFR unicast copies different (high 16 bits 0x8000): runs (rc 0) and the differing low halves are recorded in the line",
          rc == 0 and "(unicast low: a3c7 a3c7 a3c7 5555 a3c7 a3c7 a3c7 a3c7 a3c7 0001 a3c7 a3c7 a3c7 a3c7 a3c7 a3c7)" in out
          and any("unicast low: a3c7 a3c7 a3c7 5555" in ln_ for ln_ in open(pp).read().splitlines()))

    class DriftRefr(FakeBar0):
        """REFR reads with other low 16 bits every time (something else rewrites them while it runs)."""
        def rd(self, reg):
            v_ = FakeBar0.rd(self, reg)
            if reg == 0x9A0210 or reg in [unicast(0x9A0210, i2_) for i2_ in range(NFBPA)]:
                self._dn = getattr(self, "_dn", 0) + 1
                return (v_ & 0xFFFF0000) | ((0x1111 * self._dn) & 0xFFFF)
            return v_
    f0 = q_world()[0]
    f = DriftRefr(dict(f0.r))
    f.strict = f.q_mode = True
    f.wmask = dict(f0.wmask)
    rc, out = kstep_run(f, FakeBar0(pg_state()), os.path.join(tmp, "progress-drift.log"), "k3q")
    v0_ = 0x80001111                                                      # the first read of REFR (the broadcast one in step a) is the v the guard and the writes use
    check("k3q with a REFR whose low 16 bits change at every read: still runs (rc 0), the writes are v & 0x7fffffff and v of the first read (%08x), the guard passes them" % v0_,
          rc == 0 and [x_ for x_ in seq_of(f) if x_[0] == 0x9A0210] == [(0x9A0210, v0_ & 0x7FFFFFFF), (0x9A0210, v0_)])
    for what_, over_ in (("ENCL not 0", {0x9A0280: 1}), ("REFR bit 31 = 0", {0x9A0210: 0}), ("FBCTL other", {0x9A0200: 0}), ("0x9a0218 other", {0x9A0218: 7}), ("0x9a0284 other", {0x9A0284: 5})):
        for h_ in ("k2", "k3", "k4"):
            f, pg, pp = q_world(over=over_)
            fb_, pgb_, ppb_ = k_world()
            kstep_run(fb_, pgb_, ppb_, h_)
            rc, out = kstep_run(f, pg, pp, h_)
            check("%s (an old hand) with %s: still runs (rc 0), no enclosure line in the output or the progress file" % (h_, what_),
                  rc == 0 and "enclosure before" not in out and "enclosure" not in open(pp).read())
            check("%s (an old hand) with %s: none of the enclosure words written, and the same writes and reads as on a card without the enclosure words (the old tool's reads only)" % (h_, what_),
                  not any(r_ in (0x9A0280, 0x9A0200, 0x9A0210, 0x9A0218) for _, r_, _, _ in f.log) and f.log == fb_.log and f._reads == fb_._reads)
            check("%s (an old hand) with %s: the five words stay as they were" % (h_, what_),
                  f.r[0x9A0210] == over_.get(0x9A0210, Q_V) and f.r[0x9A0280] == over_.get(0x9A0280, 0))
    for h_, pre_ in (("k5q", ()), ("k5q", ("k4r",)), ("k4q", ("k4",)), ("k3q", ("k4r",)), ("k3q2", ("k4",)), ("k4q", ("k4r",)), ("k5q", ("k4", "k5"))):
        f, pg, pp = q_world(pre_)
        rc, out = kstep_run(f, pg, pp, h_)
        check("%s after %s is refused (precondition 12: %s accepts before %s), nothing written" % (h_, pre_[-1] if pre_ else "boot", h_, K_Q_BEFORE[h_]),
              rc == 12 and k_untouched(f) and "nothing written" in lastline(out))
    for pre_ in (("k4",), ("k4r",), ("k4", "k5"), ("k4", "k5", "k6")):
        for h_ in ("k2q", "k2qr"):
            f, pg, pp = q_world(pre_)
            st_before = state13(f)
            rc, out = kstep_run(f, pg, pp, h_)
            check("%s after %s: accepted (any known state), the 13 registers stay" % (h_, pre_[-1]), rc == 0 and state13(f) == st_before and seq_of(f) == LQ_W[h_])
    # chains: the states hand over
    f, pg, pp = q_world()
    for h_, vstage in (("k2q", None), ("k2qr", None), ("k3q", None), ("k3q2", None), ("k4q", "k4"), ("k2q", "k4"), ("k2qr", "k4"), ("k5q", "k5"), ("k6", "sd")):
        rc, out = kstep_run(f, pg, pp, h_)
        check("chain k2q k2qr k3q k3q2 k4q k2q k2qr k5q k6: %s OK" % h_, rc == 0)
        if vstage:
            rc, last = run("verify", vstage, f, env=sd_env(), snap=sp, ndiv=82)
            check("verify %s after %s: OK" % (vstage, h_), rc == 0)
    check("the chain ends in the sd state (k6 after k5q), the enclosure words are as they were", state13(f) == S_K6 and f.r[0x9A0280] == 0 and f.r[0x9A0200] == 0x07901800 and f.r[0x9A0210] == Q_V)
    f, pg, pp = q_world(("k4",))
    rc, out = kstep_run(f, pg, pp, "k3q")
    check("k3q after k4 is refused (boot only)", rc == 12)
    # the old hands never touch the enclosure words
    for h_ in ALL_K:
        f, pg, pp = k_world(LK_PRE.get(h_, ()))
        rc, out = kstep_run(f, pg, pp, h_)
        check("%s (an old hand) writes none of ENCL / FBCTL / REFR / 0x9a0218 / 0x9a0284 / 0x9a0310 / 0x9a0314 (rc %d)" % (h_, rc),
              rc == 0 and not any(r_ in (0x9A0280, 0x9A0200, 0x9A0210, 0x9A0218, 0x9A0284, 0x9A0310, 0x9A0314) for _, r_, _, _ in f.log))
    # NDIV 65: every q hand is refused (it writes), like the old writing hands
    for h_ in K_QHANDS:
        f, pg, pp = q_world()
        rc, out = kstep_run(f, pg, pp, h_, env=FakeEnv(metered="877.5"), ndiv=65)
        check("kstep %s --ndiv 65 is refused (only k1, k2, k2n): rc 1, nothing written, no scheduler change" % h_, rc == 1 and not f.log and rt_ev == [] and "NDIV 65" in lastline(out))
    # krw: a q hand is a usage error, inside a krw as well; and nothing else new is accepted
    for hand_ in ("krw:k2q", "krw:k2qr", "krw:k3q", "krw:k3q2", "krw:k4q", "krw:k5q", "krw:k4,k5q", "krw:k4q,k5", "krw:k4r,k4q", "krw:k4,k5,k5q", "k2q2", "k2qrr", "k3q3", "k5qq", "k6q",
                  "k4mq", "q", "krw:k4,k3q", "krw:k4,k2qr"):
        rc, last = run("kstep", hand_, FakeBar0(), env=sd_env(), snap=sp, ndiv=82)
        check("kstep %r -> usage 2" % hand_, rc == 2)
    for hand_ in ("krw:k2q", "krw:k4,k5q", "krw:k3q2", "krw:k2qr"):
        check("k_variants(%r) is a usage error (SystemExit usage)" % hand_, _raises(lambda: k_variants(hand_), SystemExit))
        try:
            k_variants(hand_)
        except SystemExit as e_:
            check("k_variants(%r): the exit code is 'usage'" % hand_, e_.code == "usage")
    # a dry run builds the window (guard pairs checked) and writes nothing
    f, pg, pp = q_world()
    rc, last = run("kstep", "k3q", f, env=sd_env(), snap=sp, dry=True, ndiv=82, progress=pp, pg_bar=lambda: pg, envcheck=mk_envcheck(sd_env()))
    check("kstep k3q --dry-run: rc 0, nothing written", rc == 0 and not f.log)

    # ---- ENCL read back, four ways (rd_any: 0xffffffff is a value; 0 is a failure; 0xbadxxxxx and a wrong PMC_BOOT_0 stop the window)
    for what_, attrs_, want_rc, want_text in (
            ("every bit of ENCL exists (reads back 0xffffffff)", {"wmask": {}}, 0, "(read back ffffffff)"),
            ("a few bits of ENCL exist (reads back 0x000000ff)", {"wmask": {0x9A0280: 0xFF}}, 0, "(read back 000000ff)"),
            ("ENCL stays 0 (no bit took)", {"drop_regs": {0x9A0280}}, 13, "no bit of ENCL took"),
            ("ENCL reads back 0xbadxxxxx", {"wmask": {0x9A0280: 0xBAD0FFFF}}, 13, "0xbadxxxxx is a bus error"),
            ("ENCL reads back 0xffffffff and PMC_BOOT_0 is wrong right after", {"wmask": {}, "boot0_after_any": 0x12345678, "boot0_skip": 17}, 13, "PMC_BOOT_0 = 12345678")):
        f, pg, pp = q_world()
        for k_, v_ in attrs_.items():
            setattr(f, k_, v_)
        rc, out = kstep_run(f, pg, pp, "k3q")
        if want_rc == 0:
            check("k3q: %s -> the window runs (rc 0), the read back is recorded: %s" % (what_, want_text), rc == 0 and want_text in out and seq_of(f) == LQ_W["k3q"] and f.r[0x9A0280] == 0)
        else:
            check("k3q: %s -> refused (rc 13), the way out ENCL 0, FBCTL 0x07901800, ALERT idle, REBOOT_NOT_NEEDED, '%s'" % (what_, want_text),
                  rc == 13 and want_text in out and seq_of(f) == [K_ON, QE_ON[0], QE_OFF[0], QE_OFF[1], K_OFF] and "REBOOT_NOT_NEEDED" in out and f.r[0x9A0280] == 0)

    # ---- failures: an exception at every write of every q hand
    def q_expect(h_, n_):
        """(refusal, after_mr, the writes of the way out, the 13 registers afterwards) for an exception at the n-th write of the literal sequence of q hand h_."""
        W_ = LQ_W[h_]
        grp_ = LQ_GROUP.get(h_)
        gi_ = q_pos(h_, grp_) if grp_ else None
        has_refr = QR_OFF in W_
        at = lambda x_: W_.index(x_) + 1                                     # 1-based number of the (unique) write
        on_i = at(K_ON) if K_ON in W_ else None
        sre_i, srx_i = (at(K_SRE), at(K_SRX)) if K_SRE in W_ else (None, None)
        encl_i, encl_done = at(QE_ON[0]), (at(QR_ON) if has_refr else at(QE_OFF[1]))
        mr_pos = [gi_ + j_ + 1 for j_, (r_, _) in enumerate(grp_ or []) if r_ in MR_NUM]
        first_mr = min(mr_pos or [10 ** 6])
        mr2_i = min([gi_ + j_ + 1 for j_, (r_, _) in enumerate(grp_ or []) if r_ == MR2] or [10 ** 6])
        late_i = srx_i if srx_i else first_mr
        refr_act = has_refr and at(QR_OFF) <= n_ <= at(QR_ON)
        encl_act = encl_i <= n_ <= encl_done
        refusal, after_mr = n_ < late_i, n_ >= first_mr
        seq = []
        if after_mr:
            if mr2_i <= n_:
                seq += [(r_, v_) for j_, (r_, v_) in enumerate(grp_) if r_ not in MR_NUM and gi_ + j_ + 1 >= n_]
            if refr_act:
                seq.append(QR_ON)
            if encl_act:
                seq += QE_OFF
            if on_i:
                seq.append(K_OFF)
        else:
            if refr_act:
                seq.append(QR_ON)
            stw_ = dict(LQ_BEFORE.get(h_, S_BOOT))
            back_ = []
            if K_SRE in W_:
                for i_ in range(sre_i, srx_i - 1):
                    r_, v_ = W_[i_]
                    if i_ + 1 <= n_:
                        back_.append((r_, stw_[r_]))
                    stw_[r_] = v_
            seq += list(reversed(back_))
            if sre_i and sre_i <= n_ <= srx_i:
                seq.append(K_SRX)
            if encl_act:
                seq += QE_OFF
            if on_i and on_i <= n_:
                seq.append(K_OFF)
        st_ = dict(LQ_BEFORE.get(h_, S_BOOT))
        for r_, v_ in W_[:n_ - 1] + seq:
            if r_ in st_:
                st_[r_] = v_
        return refusal, after_mr, seq, st_

    def q_no_bad_violation(f):
        return not any("outside the enclosure" in v_ or v_.startswith("ENCL <- 0 while") or v_.startswith("REFR off while") for v_ in f.violations)
    for h_ in K_QHANDS:
        W_ = LQ_W[h_]
        N_ = len(W_)
        for n_ in range(1, N_ + 1):
            for kind_ in ("fail_writes", "fail_exit"):
                f, pg, pp = q_world(LQ_PRE.get(h_, ()))
                setattr(f, kind_, {n_})
                rc, out = kstep_run(f, pg, pp, h_)
                refusal, after_mr, exp_seq, exp_state = q_expect(h_, n_)
                flag = "REBOOT_NEEDED" if after_mr else "REBOOT_NOT_NEEDED"
                tag_ = "%s write #%d of %d (%s)" % (h_, n_, N_, "RuntimeError" if kind_ == "fail_writes" else "SystemExit")
                what_ = "RuntimeError" if kind_ == "fail_writes" else "SystemExit"
                if refusal:
                    check("%s fails: refusal path, rc 13, SD_REFUSED ... %s, last line REFUSED" % (tag_, flag),
                          rc == 13 and re.search(r"^SD_REFUSED \S+ \S+: %s: .* %s$" % (what_, flag), out, re.M) and lastline(out).startswith("STAGE2_STEP kstep-%s REFUSED" % h_))
                else:
                    check("%s fails: STEP_FAIL kstep-%s ... %s, rc 1, last line FAIL" % (tag_, h_, flag),
                          rc == 1 and re.search(r"^STEP_FAIL kstep-%s \S+: %s: .* %s$" % (re.escape(h_), what_, flag), out, re.M) and lastline(out).startswith("STAGE2_STEP kstep-%s FAIL" % h_))
                got_seq = [(r_, v_) for _, r_, v_, _ in f.log[n_ - 1:]] if kind_ == "fail_writes" else [(r_, v_) for _, r_, v_, _ in f.log[n_ - 1:]]
                check("%s fails: the way out writes exactly %s (REFR first, rows, SELF_REF, ENCL / FBCTL, ALERT last; after an MR: the rest of the group, REFR, ENCL / FBCTL, ALERT)"
                      % (tag_, exp_seq), got_seq == exp_seq)
                check("%s fails: the 13 registers end as %s, SELF_REF 0, ALERT idle, ENCL 0, FBCTL 0x07901800, REFR v, 0x9a0218 untouched, nothing of 0x9a0218 / 0x9a0310 / 0x9a0314 written, no enclosure rule broken"
                      % (tag_, "written + written out" if after_mr else "before"),
                      state13(f) == exp_state and f.r[SELF_REF] == 0 and f.r[ALERT] == ALERT_IDLE and f.r[0x9A0280] == 0 and f.r[0x9A0200] == 0x07901800 and f.r[0x9A0210] == Q_V
                      and f.r[0x9A0218] == 0xC0000001 and not any(r_ in Q_NEVER for _, r_, _, _ in f.log) and q_no_bad_violation(f))
                pl_ = open(pp).read().splitlines()
                rl_ = [ln_ for ln_ in pl_ if " refresh-off " in ln_]
                has_refr_ = QR_OFF in W_ and n_ >= W_.index(QR_OFF) + 1
                check("%s fails: the progress file ends with the result line carrying %s; a refresh-off line %s; signals released, SCHED_FIFO off, flags closed"
                      % (tag_, flag, "is there (REFR was switched off and written back)" if has_refr_ else "is not there"),
                      flag in pl_[-1] and pl_[-1].split()[2] == "result" and bool(sig_ev) and bool(rt_ev) and sig_ev[-1][0] == "unblock" and rt_ev[-1][0] == "off" and K_ACTIVE[0] is None
                      and (len(rl_) == 1 and re.match(r"^KSTEP %s refresh-off \d+ us, reads \d" % h_, rl_[0]) is not None if has_refr_ else rl_ == []))
    # the way out when every write of it raises SystemExit: every one is still tried (REFR, rows, SELF_REF twice, ENCL, FBCTL, ALERT)
    for h_ in K_QHANDS:
        for n_ in range(1, len(LQ_W[h_]) + 1):
            f, pg, pp = q_world(LQ_PRE.get(h_, ()))
            f.fail_exit = set(range(n_, n_ + 60))
            rc, out = kstep_run(f, pg, pp, h_)
            refusal, after_mr, exp_seq, exp_state = q_expect(h_, n_)
            want_attempts = n_ + len(exp_seq) + (1 if K_SRX in exp_seq and n_ > W_.index(K_SRE) + 1 else 0)      # SELF_REF <- 0 once more when SELF_REF reads 1 (SELF_REF <- 1 took)
            refr_unrestored = QR_ON in exp_seq                            # the way out tries REFR <- v and it raises too
            check("%s: every write from #%d on raises SystemExit: the way out still tries all of its %d writes (%d attempts in all) and says RECOVERY FAILED, REBOOT_NEEDED%s"
                  % (h_, n_, len(exp_seq), want_attempts, ", `refresh-off not restored`" if refr_unrestored else ""),
                  rc in (1, 13) and f._attempts == want_attempts and "RECOVERY FAILED" in out and re.search(r"REBOOT_NEEDED$", out, re.M) is not None
                  and (any("refresh-off not restored" in ln_ for ln_ in open(pp).read().splitlines()) == refr_unrestored))
    # an exception or a bus error at every read from the start of the window: the state is always put back (REFR v, ENCL 0, FBCTL, SELF_REF, ALERT) and the word is right
    saved_rt_q = list(RT_HOOKS)
    for h_ in K_QHANDS:
        f, pg, pp = q_world(LQ_PRE.get(h_, ()))
        marks_ = []
        RT_HOOKS[:] = [lambda: marks_.append(cur[0]._nreads), lambda: None]
        try:
            rc, out = kstep_run(f, pg, pp, h_)
        finally:
            RT_HOOKS[:] = saved_rt_q
        check("%s: the run that counts the reads of the window (the read-failure loop below) is OK" % h_, rc == 0 and len(marks_) == 1)
        if rc != 0 or len(marks_) != 1:
            continue
        r0_, r1_ = marks_[0], f._nreads
        W_ = LQ_W[h_]
        grp_ = LQ_GROUP.get(h_)
        gi_ = q_pos(h_, grp_) if grp_ else None
        srx_ = W_.index(K_SRX) + 1 if K_SRX in W_ else None
        n_read_runs = 0
        for n_ in range(r0_ + 1, r1_ + 1):
            for kind_ in ("fail_reads", "fail_read_exit"):
                f, pg, pp = q_world(LQ_PRE.get(h_, ()))
                setattr(f, kind_, {n_})
                rc, out = kstep_run(f, pg, pp, h_)
                n_read_runs += 1
                w_ = f.fail_w
                mr_started = grp_ is not None and w_ is not None and w_ >= gi_ + 1
                mop_ = re.search(r"^(?:SD_REFUSED \S+|STEP_FAIL kstep-\S+) (\S+):", out, re.M)      # the op the failure is in: late from the exit (k3q2: the MR group) on
                ops_ = LQ_OPS[h_]
                late_ = bool(mop_) and (mop_.group(1) not in ops_ or ops_.index(mop_.group(1)) >= ops_.index("sr-exit" if "sr-exit" in ops_ else "post"))      # pll-cfg is after the window
                flag = "REBOOT_NEEDED" if mr_started else "REBOOT_NOT_NEEDED"
                ok_ = (w_ is not None and rc == (1 if late_ else 13) and flag in out and lastline(out).startswith("STAGE2_STEP kstep-%s %s" % (h_, "FAIL" if late_ else "REFUSED"))
                       and f.r[0x9A0280] == 0 and f.r[0x9A0200] == 0x07901800 and f.r[0x9A0210] == Q_V and f.r[SELF_REF] == 0 and f.r[ALERT] == ALERT_IDLE
                       and not any(r_ in Q_NEVER for _, r_, _, _ in f.log) and q_no_bad_violation(f))
                if not ok_:
                    check("%s: %s at read #%d of the run (window read %d, %s writes done): rc %s, %s, the state is put back (w=%s rc=%s)" % (h_, kind_, n_, n_ - r0_, w_, rc, flag, w_, rc), False)
        check("%s: an exception and a bus error at each of the %d reads from the start of the window on: rc, the word (%s only once an MR was started), REFR v / ENCL 0 / FBCTL 0x07901800 / SELF_REF 0 / ALERT idle"
              % (h_, r1_ - r0_, "REBOOT_NEEDED"), n_read_runs == 2 * (r1_ - r0_) and r1_ > r0_)

    # the cases of the spec by name
    f, pg, pp = q_world()
    f.fail_writes = {LQ_W["k3q"].index(QE_ON[1]) + 1}
    rc, out = kstep_run(f, pg, pp, "k3q")
    check("k3q: the FBCTL write raises: refused (rc 13), the way out is ENCL 0, FBCTL 0x07901800, ALERT idle, in that order",
          rc == 13 and seq_of(f) == [K_ON, QE_ON[0], QE_OFF[0], QE_OFF[1], K_OFF] and "REBOOT_NOT_NEEDED" in out)
    # a failing way out: every write of it is still tried
    f, pg, pp = q_world()
    n_roff = LQ_W["k3q"].index(QR_OFF) + 1
    f.fail_writes = {n_roff, n_roff + 1}
    rc, out = kstep_run(f, pg, pp, "k3q")
    check("k3q: REFR off write raises and the recovery's REFR <- v raises too: ENCL 0, FBCTL 0x07901800 and ALERT idle are still written, 'RECOVERY FAILED', REBOOT_NEEDED, `refresh-off not restored`",
          rc == 1 and seq_of(f) == LQ_W["k3q"][:n_roff - 1] + [QE_OFF[0], QE_OFF[1], K_OFF] and "RECOVERY FAILED" in out and re.search(r"^STEP_FAIL kstep-k3q .* REBOOT_NEEDED$", out, re.M)
          and f.r[0x9A0210] == Q_V and any("refresh-off not restored, reads 0" in ln_ for ln_ in open(pp).read().splitlines()))
    f, pg, pp = q_world()
    n_on = LQ_W["k3q"].index(QR_ON) + 1
    f.fail_exit = {n_on, n_on + 1}
    rc, out = kstep_run(f, pg, pp, "k3q")
    check("k3q: REFR <- v (encl_off) raises SystemExit and so does the way out's REFR <- v: the refresh stays off: `refresh-off not restored, reads 2`, REBOOT_NEEDED, ENCL / FBCTL / ALERT still written",
          rc == 1 and any("refresh-off not restored, reads 2" in ln_ for ln_ in open(pp).read().splitlines()) and "REBOOT_NEEDED" in out and f.r[0x9A0210] == Q_VOFF
          and seq_of(f)[-3:] == [QE_OFF[0], QE_OFF[1], K_OFF])
    f, pg, pp = q_world()
    n_e0 = LQ_W["k2q"].index(QE_OFF[0]) + 1
    f.fail_writes = {n_e0, n_e0 + 1}
    rc, out = kstep_run(f, pg, pp, "k2q")
    check("k2q: ENCL <- 0 raises and the recovery's ENCL <- 0 raises too: FBCTL 0x07901800 and ALERT idle are still written, ENCL still reads set, 'RECOVERY FAILED', REBOOT_NEEDED",
          rc == 1 and seq_of(f) == LQ_W["k2q"][:n_e0 - 1] + [QE_OFF[1], K_OFF] and f.r[0x9A0280] == 0x000F0F0F and "RECOVERY FAILED" in out
          and re.search(r"^STEP_FAIL kstep-k2q .* REBOOT_NEEDED$", out, re.M) and f.r[ALERT] == ALERT_IDLE)
    # ENCL that reads 0xffffffff where a value is expected (rd_any in encl_off, in the way out, in the abort verdict and in the after-MR record: 0xffffffff is a value, not a bus error)
    f, pg, pp = q_world()
    f.wmask = {}
    f.drop_once = {QE_OFF[0]}
    rc, out = kstep_run(f, pg, pp, "k3q")
    check("k3q: ENCL <- 0 of encl_off does not take and ENCL reads 0xffffffff: the read is a value, the failure is the StepFail `read back ffffffff` (not a bus error), REBOOT_NEEDED",
          rc == 1 and "STEP_FAIL kstep-k3q encl-off: StepFail: 9a0280 read back ffffffff after writing 00000000" in out and "REBOOT_NEEDED" in out)
    f, pg, pp = q_world()
    f.wmask = {}
    f.drop_pairs = {QE_OFF[0]}
    f.fail_writes = {LQ_W["k3q"].index(K_SRE) + 1}
    rc, out = kstep_run(f, pg, pp, "k3q")
    check("k3q: a failure before the MRs and a way out whose ENCL <- 0 never takes (ENCL reads 0xffffffff): the way out records `read back ffffffff` and the abort `ABORT 9a0280 reads ffffffff`, REBOOT_NEEDED",
          rc == 13 and "RECOVERY 9a0280 <- 00000000, read back ffffffff" in out and "ABORT 9a0280 reads ffffffff after the way out" in out and re.search(r"^SD_REFUSED .* REBOOT_NEEDED$", out, re.M) is not None
          and "read back failed" not in out)
    f, pg, pp = q_world()
    f.wmask = {}
    f.drop_pairs = {QE_OFF[0]}
    f.fail_writes = {LQ_W["k3q"].index(L_K3MR[0]) + 1}
    rc, out = kstep_run(f, pg, pp, "k3q")
    check("k3q: a failure at the first MR and a way out whose ENCL <- 0 never takes: `AFTER-MR way out: 9a0210=8000a3c7 9a0280=ffffffff 9a0200=07901800` (rd_any), REBOOT_NEEDED",
          rc == 1 and "AFTER-MR way out: 9a0210=8000a3c7 9a0280=ffffffff 9a0200=07901800" in out and "read back failed" not in out and "unreadable" not in out)
    # read backs that differ (a register that ignores its write)
    qcases = [
        ("k3q", "FBCTL does not take its enclosure value", {"drop_regs": {0x9A0200}}, [K_ON, QE_ON[0], QE_ON[1], QE_OFF[0], QE_OFF[1], K_OFF], 13, "REBOOT_NOT_NEEDED", "SD_REFUSED readback"),
        ("k3q", "REFR bit 31 stays 1", {"drop_regs": {0x9A0210}}, LQ_W["k3q"][:LQ_W["k3q"].index(QR_OFF) + 1] + [QR_ON, QE_OFF[0], QE_OFF[1], K_OFF], 1, "REBOOT_NOT_NEEDED", "bit 31 is still set"),
        ("k2qr", "REFR bit 31 stays 1", {"drop_regs": {0x9A0210}}, LQ_W["k2qr"][:LQ_W["k2qr"].index(QR_OFF) + 1] + [QR_ON, QE_OFF[0], QE_OFF[1], K_OFF], 1, "REBOOT_NOT_NEEDED", "bit 31 is still set"),
        ("k3q2", "REFR bit 31 stays 1 (before the first MR: refused)", {"drop_regs": {0x9A0210}}, LQ_W["k3q2"][:LQ_W["k3q2"].index(QR_OFF) + 1] + [QR_ON, QE_OFF[0], QE_OFF[1]], 13,
         "REBOOT_NOT_NEEDED", "bit 31 is still set"),
        ("k3q2", "ENCL stays 0 (no ALERT, no SELF_REF in the way out)", {"drop_regs": {0x9A0280}}, [QE_ON[0], QE_OFF[0], QE_OFF[1]], 13, "REBOOT_NOT_NEEDED", "no bit of ENCL took"),
        ("k2q", "ENCL <- 0 does not take once", {"drop_once": {(0x9A0280, 0)}}, LQ_W["k2q"][:-3] + [QE_OFF[0], QE_OFF[1], QE_OFF[0], QE_OFF[1], K_OFF], 1, "REBOOT_NOT_NEEDED",
         "STEP_FAIL kstep-k2q encl-off"),
        ("k3q", "ENCL <- 0 does not take once (after the MRs)", {"drop_once": {(0x9A0280, 0)}}, LQ_W["k3q"][:-1] + [QR_ON, QE_OFF[0], QE_OFF[1], K_OFF], 1, "REBOOT_NEEDED",
         "STEP_FAIL kstep-k3q encl-off"),
        ("k4q", "FBCTL <- 0x07901800 does not take once", {"drop_once": {(0x9A0200, 0x07901800)}}, LQ_W["k4q"][:-1] + [QR_ON, QE_OFF[0], QE_OFF[1], K_OFF], 1, "REBOOT_NEEDED",
         "STEP_FAIL kstep-k4q encl-off"),
        ("k5q", "REFR <- v does not take once", {"drop_once": {QR_ON}}, LQ_W["k5q"][:-1] + [QR_ON, QE_OFF[0], QE_OFF[1], K_OFF], 1, "REBOOT_NEEDED", "bit 31 is not set"),
        ("k4q", "MR3 does not take (the check after encl_off sees it)", {"drop_regs": {MR3}}, LQ_W["k4q"], 1, "REBOOT_NEEDED", "STEP_FAIL kstep-k4q check"),
        ("k5q", "CONFIG1 does not take (the check after encl_off sees it)", {"drop_regs": {C1}}, LQ_W["k5q"], 1, "REBOOT_NEEDED", "STEP_FAIL kstep-k5q check"),
        ("k4q", "the unicast copies of MR1 do not follow (agree in the check)", {"skip_uni_regs": {MR1}}, LQ_W["k4q"], 1, "REBOOT_NEEDED", "unicast copies differ"),
        ("k4q", "GEN does not follow (the check of the rows in self-refresh): refused, rows back, SELF_REF 0, ENCL / FBCTL, ALERT",
         {"freeze_gen": True}, LQ_W["k4q"][:4 + 5] + [(C4, S_BOOT[C4]), (C3, S_BOOT[C3]), (C2, S_BOOT[C2]), (C1, S_BOOT[C1]), (C0, S_BOOT[C0]), K_SRX, QE_OFF[0], QE_OFF[1], K_OFF], 13,
         "REBOOT_NOT_NEEDED", "SD_REFUSED gen"),
        ("k5q", "GEN does not follow (after the MRs): STEP_FAIL, only ALERT is left to write", {"freeze_gen": True}, LQ_W["k5q"], 1, "REBOOT_NEEDED", "STEP_FAIL kstep-k5q gen"),
    ]
    for h_, what_, attrs_, want_seq, want_rc, want_word, want_text in qcases:
        f, pg, pp = q_world(LQ_PRE.get(h_, ()))
        for k_, v_ in attrs_.items():
            setattr(f, k_, v_)
        rc, out = kstep_run(f, pg, pp, h_)
        check("%s: %s -> rc %d, %s, the writes are exactly %s" % (h_, what_, want_rc, want_word, want_seq), rc == want_rc and seq_of(f) == want_seq and want_word in out and want_text in out)
        check("%s: %s -> the enclosure is closed afterwards (ENCL 0, FBCTL 0x07901800, REFR v), SELF_REF 0, ALERT idle" % (h_, what_),
              f.r[0x9A0280] == 0 and f.r[0x9A0200] == 0x07901800 and f.r[0x9A0210] == Q_V and f.r[SELF_REF] == 0 and f.r[ALERT] == ALERT_IDLE)
    # a failure in a busy wait: before / between / after the MR group
    saved_wait_q = list(WAIT_HOOKS)
    for h_, nth_, want_seq, want_rc, want_word in (
            ("k3q", 1, LQ_W["k3q"][:5] + [QE_OFF[0], QE_OFF[1], K_OFF], 1, "REBOOT_NOT_NEEDED"),
            ("k3q", 2, LQ_W["k3q"][:6] + [QR_ON, QE_OFF[0], QE_OFF[1], K_OFF], 1, "REBOOT_NOT_NEEDED"),
            ("k3q", 3, LQ_W["k3q"][:9] + [QR_ON, QE_OFF[0], QE_OFF[1], K_OFF], 1, "REBOOT_NEEDED"),
            ("k2qr", 2, LQ_W["k2qr"][:6] + [QR_ON, QE_OFF[0], QE_OFF[1], K_OFF], 1, "REBOOT_NOT_NEEDED"),
            ("k2qr", 3, LQ_W["k2qr"][:6] + [QR_ON, QE_OFF[0], QE_OFF[1], K_OFF], 1, "REBOOT_NOT_NEEDED"),
            ("k3q2", 1, LQ_W["k3q2"][:3] + [QR_ON, QE_OFF[0], QE_OFF[1]], 13, "REBOOT_NOT_NEEDED"),
            ("k3q2", 2, LQ_W["k3q2"][:6] + [QR_ON, QE_OFF[0], QE_OFF[1]], 1, "REBOOT_NEEDED"),
            ("k5q", 2, LQ_W["k5q"][:6] + [QR_ON, QE_OFF[0], QE_OFF[1], K_OFF], 1, "REBOOT_NOT_NEEDED"),
            ("k4q", 3, LQ_W["k4q"][:13] + [QR_ON, QE_OFF[0], QE_OFF[1], K_OFF], 1, "REBOOT_NEEDED")):
        calls_w = [0]

        def bad_wait_q(s_, _c=calls_w, _n=nth_):
            _c[0] += 1
            if _c[0] == _n:
                raise RuntimeError("injected wait failure")
        f, pg, pp = q_world(LQ_PRE.get(h_, ()))
        WAIT_HOOKS[:] = [bad_wait_q]
        try:
            rc, out = kstep_run(f, pg, pp, h_)
        finally:
            WAIT_HOOKS[:] = saved_wait_q
        check("%s: the %d. busy wait fails: rc %d, %s, the writes are exactly %s" % (h_, nth_, want_rc, want_word, want_seq),
              rc == want_rc and seq_of(f) == want_seq and want_word in out and f.r[0x9A0210] == Q_V and f.r[0x9A0280] == 0 and f.r[0x9A0200] == 0x07901800)
    # a way out whose writes do not take (no exception): REBOOT_NOT_NEEDED needs ENCL 0, FBCTL 0x07901800 and REFR bit 31 read back
    for what_, pair_, nth_, want_text in (("REFR <- v", QR_ON, 2, "ABORT 9a0210 reads"), ("ENCL <- 0", QE_OFF[0], 1, "ABORT 9a0280 reads"), ("FBCTL <- 0x07901800", QE_OFF[1], 1, "ABORT 9a0200 reads")):
        calls_w = [0]

        def bad_wait_r(s_, _c=calls_w, _n=nth_):
            _c[0] += 1
            if _c[0] == _n:
                raise RuntimeError("injected wait failure")
        f, pg, pp = q_world()
        f.drop_pairs = {pair_}
        WAIT_HOOKS[:] = [bad_wait_r]
        try:
            rc, out = kstep_run(f, pg, pp, "k3q")
        finally:
            WAIT_HOOKS[:] = saved_wait_q
        check("k3q: a failure before the MRs and a way out whose %s write does not take (no exception): rc 1, REBOOT_NEEDED (not NOT_NEEDED), '%s' in the output" % (what_, want_text),
              rc == 1 and "REBOOT_NEEDED" in out and want_text in out and re.search(r"^STEP_FAIL kstep-k3q .* REBOOT_NEEDED$", out, re.M) is not None)
    # after an MR the way out records REFR, ENCL and FBCTL once each (the verdict stays REBOOT_NEEDED); before an MR it is the abort path's own reads
    f, pg, pp = q_world()
    f.fail_writes = {LQ_W["k3q"].index(L_K3MR[1]) + 1}
    rc, out = kstep_run(f, pg, pp, "k3q")
    check("k3q: a failure after MR2: the way out ends with one line `AFTER-MR way out: REFR ENCL FBCTL` (read once each, ENCL with rd_any), REBOOT_NEEDED",
          rc == 1 and "AFTER-MR way out: 9a0210=8000a3c7 9a0280=00000000 9a0200=07901800" in out and "REBOOT_NEEDED" in out)
    f, pg, pp = q_world()
    f.fail_writes = {LQ_W["k3q"].index(QR_OFF) + 1}
    rc, out = kstep_run(f, pg, pp, "k3q")
    check("k3q: a failure before the MRs has no `AFTER-MR` line; an old hand after an MR has none either", rc == 1 and "AFTER-MR" not in out)
    f, pg, pp = k_world(("k4",))
    f.fail_writes = {5}
    rc, out = kstep_run(f, pg, pp, "k5")
    check("k5 (an old hand): a failure after MR2 has no `AFTER-MR` line and reads none of the enclosure words", rc == 1 and "AFTER-MR" not in out and not any(r_ in Q_REGS for e_ in f.log for r_ in e_[3]))
    # k3q2: no ALERT, no SELF_REF, and the first MR decides refused / FAIL
    f, pg, pp = q_world()
    rc, out = kstep_run(f, pg, pp, "k3q2")
    check("k3q2: neither ALERT nor SELF_REF is written (no K_ON, no self-refresh), the progress file has no alert / sr line",
          rc == 0 and not any(r_ in (SELF_REF, ALERT) for r_, _ in seq_of(f)) and "alert-on" not in open(pp).read() and "sr-enter" not in open(pp).read())
    n_mr1 = LQ_W["k3q2"].index(L_K3MR[0]) + 1
    f, pg, pp = q_world()
    f.fail_writes = {n_mr1}
    rc, out = kstep_run(f, pg, pp, "k3q2")
    check("k3q2: the first MR write itself raises: no refusal (the late part has begun): rc 1, STEP_FAIL ... REBOOT_NEEDED, the group is not written again, REFR <- v, ENCL 0, FBCTL 0x07901800",
          rc == 1 and re.search(r"^STEP_FAIL kstep-k3q2 \S+: RuntimeError: .* REBOOT_NEEDED$", out, re.M)
          and seq_of(f) == LQ_W["k3q2"][:n_mr1 - 1] + [QR_ON, QE_OFF[0], QE_OFF[1]] and not any(r_ in MR_NUM for r_, _ in seq_of(f)[n_mr1 - 1:]))
    f, pg, pp = q_world()
    saved_cw_q = globals()["check_write"]
    seen_mr = [0]

    def refuse_first_mr(reg_, val_):
        if (reg_, val_) == L_K3MR[0] and K_ACTIVE[0] is not None:
            seen_mr[0] += 1
            if seen_mr[0] >= 2:                                           # the first look is the vetting of the window before the first write; the second is the write itself
                raise Refused("write %06x <- %08x refused (test: the guard says no to the first MR)" % (reg_, val_))
        return saved_cw_q(reg_, val_)
    globals()["check_write"] = refuse_first_mr
    try:
        rc, out = kstep_run(f, pg, pp, "k3q2")
    finally:
        globals()["check_write"] = saved_cw_q
    check("k3q2: the guard refuses the first MR (Refused): a FAIL, not a refusal (rc 1, STEP_FAIL ... REBOOT_NEEDED), REFR <- v, ENCL 0, FBCTL 0x07901800 written, nothing else",
          rc == 1 and re.search(r"^STEP_FAIL kstep-k3q2 \S+: Refused: .* REBOOT_NEEDED$", out, re.M) and seq_of(f) == LQ_W["k3q2"][:n_mr1 - 1] + [QR_ON, QE_OFF[0], QE_OFF[1]])
    for n_ in range(1, n_mr1):
        f, pg, pp = q_world()
        f.fail_writes = {n_}
        rc, out = kstep_run(f, pg, pp, "k3q2")
        check("k3q2: a failure at write #%d (before the first MR) is a refusal: rc 13, REBOOT_NOT_NEEDED, last line REFUSED" % n_,
              rc == 13 and "REBOOT_NOT_NEEDED" in out and lastline(out).startswith("STAGE2_STEP kstep-k3q2 REFUSED"))
    f, pg, pp = q_world()
    f.drop_regs = {0x9A0210}
    rc, out = kstep_run(f, pg, pp, "k3q2")
    check("k3q2: REFR bit 31 stays 1 (refr_off): refused (rc 13); REBOOT_NOT_NEEDED because REFR reads bit 31 = 1", rc == 13 and "REBOOT_NOT_NEEDED" in out)
    f, pg, pp = q_world()
    f.drop_pairs = {QR_ON}
    f.fail_writes = {LQ_W["k3q2"].index(QR_OFF) + 1}
    rc, out = kstep_run(f, pg, pp, "k3q2")
    f2, pg2, pp2 = q_world()
    f2.drop_pairs = {QR_ON}
    f2.drop_regs = set()
    f2.pll_flip_pairs = set()
    check("k3q2: refr_off raises and the way out's REFR <- v does not take (REFR reads bit 31 = 0): REBOOT_NEEDED, not NOT_NEEDED only if REFR bit 31 is back (here it is: the write never happened)",
          rc == 13 and "REBOOT_NOT_NEEDED" in out)
    # the window is closed after the check (st["h"]): a PLL CFG change found afterwards is the late STEP_FAIL, with no second way out
    f, pg, pp = q_world()
    f.pll_flip_pairs = {QR_ON}
    rc, out = kstep_run(f, pg, pp, "k3q2")
    check("k3q2: a PLL CFG word that changed during the window (found after the check): STEP_FAIL pll-cfg, REBOOT_NEEDED, nothing else written (the window was closed by the check: no way out runs)",
          rc == 1 and re.search(r"^STEP_FAIL kstep-k3q2 pll-cfg: .* REBOOT_NEEDED$", out, re.M) and seq_of(f) == LQ_W["k3q2"] and "AFTER-MR" not in out)
    # q hand where the PLL changes after alert_off: the same late failure, nothing repeated
    f, pg, pp = q_world()
    f.pll_flip_pairs = {QR_ON}
    rc, out = kstep_run(f, pg, pp, "k3q")
    check("k3q: a PLL CFG word that changed in the window: STEP_FAIL pll-cfg, REBOOT_NEEDED, nothing repeated", rc == 1 and re.search(r"^STEP_FAIL kstep-k3q pll-cfg: .* REBOOT_NEEDED$", out, re.M) and seq_of(f) == LQ_W["k3q"])

    # ======================================================================================== the nouveau-order hands (SCRIPT-SPEC-P.md draft 2)
    PC, RC = (0x9A0314, 1), (0x9A0310, 1)                                 # PRECH <- 1, REFC <- 1
    C31ON, C31OFF = (0x9A0200, 0x87901000), (0x9A0200, 0x07901000)         # FBCTL with bit 31 set / back (C31OFF is also the FBCTL value of encl_on)
    P_NEVER = (0x9A0218,)                                                 # never written
    PH = ("k2p", "k3p", "k2pb", "k3pb", "k4p", "k5p")

    def sg(pairs, raw=False):
        return [(p_, raw) for p_ in pairs]
    CMDS = [QR_OFF, PC, RC, QR_ON]
    CMDS_B = [QR_OFF, RC, C31ON, PC, C31OFF, PC, RC, QR_ON]
    LP_SEQ = {      # the literal write sequence of every p hand (SCRIPT-SPEC-P.md section 4.3), each write with its kind: raw = posted (raw_wr), the others go through the bar's write
        "k2p": sg(QE_ON) + sg(CMDS, True) + sg(QE_OFF, True),
        "k3p": sg(QE_ON) + sg(CMDS, True) + sg(L_K3MR, True) + sg(QE_OFF, True),
        "k2pb": sg(QE_ON) + sg(CMDS_B, True) + sg(QE_OFF, True),
        "k3pb": sg(QE_ON) + sg(CMDS_B, True) + sg(L_K3MR, True) + sg(QE_OFF, True),
        "k4p": sg([K_ON]) + sg(QE_ON) + sg([K_SRE]) + sg(L_K4ROWS) + sg([K_SRX]) + sg(CMDS, True) + sg(L_K4MR, True) + sg(QE_OFF, True) + sg([K_OFF]),
        "k5p": sg([K_ON]) + sg(QE_ON) + sg([K_SRE, K_SRX]) + sg(CMDS, True) + sg(L_K5POST, True) + sg(QE_OFF, True) + sg([K_OFF]),
    }
    LP_W = {h_: [p_ for p_, _ in LP_SEQ[h_]] for h_ in PH}
    LP_RAW = {h_: [i_ for i_, (_, r_) in enumerate(LP_SEQ[h_]) if r_] for h_ in PH}
    LP_GROUP = {"k3p": L_K3MR, "k3pb": L_K3MR, "k4p": L_K4MR, "k5p": L_K5POST}
    T20, T1 = ("wait", 20e-6), ("wait", 1e-6)
    LP_PLAN = {      # the literal op list of every p hand (SCRIPT-SPEC-P.md section 4.3)
        "k2p": [("encl_on",), ("refr_off",), ("prech",), ("refc",), ("refr_on",), T1, ("encl_off",)],
        "k3p": [("encl_on",), ("refr_off",), ("prech",), ("refc",), ("refr_on",), ("post", tuple(L_K3MR), "defer"), T1, ("encl_off",), ("check", tuple(L_K3MR))],
        "k2pb": [("encl_on",), ("refr_off",), T1, ("refc",), T1, ("cmd31_on",), ("prech",), ("cmd31_off",), ("prech",), ("refc",), ("refr_on",), T1, ("encl_off",)],
        "k3pb": [("encl_on",), ("refr_off",), T1, ("refc",), T1, ("cmd31_on",), ("prech",), ("cmd31_off",), ("prech",), ("refc",), ("refr_on",),
                 ("post", tuple(L_K3MR), "defer"), T1, ("encl_off",), ("check", tuple(L_K3MR))],
        "k4p": [("alert_on",), ("encl_on",), ("sr_enter",), ("rows", tuple(L_K4ROWS)), ("gen",), ("sr_exit",), T20, ("refr_off",), ("prech",), ("refc",), ("refr_on",),
                ("post", tuple(L_K4MR), "defer"), T1, ("encl_off",), ("check", tuple(L_K4MR)), ("alert_off",)],
        "k5p": [("alert_on",), ("encl_on",), ("sr_enter",), ("sr_exit",), T20, ("refr_off",), ("prech",), ("refc",), ("refr_on",), ("post", tuple(L_K5POST), "defer"), T1,
                ("encl_off",), ("check", tuple(L_K5POST)), ("gen",), ("alert_off",)],
    }
    LP_OPS = {      # the letters of the time-stamped progress lines after the window
        "k2p": ["encl-on", "refr-off", "prech", "refc", "refr-on", "encl-off"],
        "k3p": ["encl-on", "refr-off", "prech", "refc", "refr-on", "post", "encl-off", "check"],
        "k2pb": ["encl-on", "refr-off", "refc", "cmd31-on", "prech", "cmd31-off", "prech", "refc", "refr-on", "encl-off"],
        "k3pb": ["encl-on", "refr-off", "refc", "cmd31-on", "prech", "cmd31-off", "prech", "refc", "refr-on", "post", "encl-off", "check"],
        "k4p": ["alert-on", "encl-on", "sr-enter", "rows", "gen", "sr-exit", "refr-off", "prech", "refc", "refr-on", "post", "encl-off", "check", "alert-off"],
        "k5p": ["alert-on", "encl-on", "sr-enter", "sr-exit", "refr-off", "prech", "refc", "refr-on", "post", "encl-off", "check", "gen", "alert-off"],
    }
    LP_WEIGHT = {   # refr_off .. refr_on (the auto refresh is off): (ops, writes, waits, reads); the only read is the REFR read back of refr_off
        "k2p": (4, 4, 0, 1), "k3p": (4, 4, 0, 1), "k4p": (4, 4, 0, 1), "k5p": (4, 4, 0, 1), "k2pb": (10, 8, 2, 1), "k3pb": (10, 8, 2, 1)}
    LP_WAITS = {"k2p": [1e-6], "k3p": [1e-6], "k2pb": [1e-6] * 3, "k3pb": [1e-6] * 3, "k4p": [20e-6, 1e-6], "k5p": [20e-6, 1e-6]}
    LP_PRE = {"k5p": ("k4",)}
    LP_BEFORE = {"k5p": S_K4}
    LP_AFTER = {"k2p": S_BOOT, "k3p": S_BOOT, "k2pb": S_BOOT, "k3pb": S_BOOT, "k4p": S_K4, "k5p": S_K5}
    LP_GEN = {"k2p": GEN_BOOT_LIT, "k3p": GEN_BOOT_LIT, "k2pb": GEN_BOOT_LIT, "k3pb": GEN_BOOT_LIT, "k4p": GEN_K4_LIT, "k5p": GEN_K5_LIT}
    LP_KIND = {"k2p": "p", "k3p": "p", "k4p": "p", "k5p": "p", "k2pb": "pb", "k3pb": "pb"}
    LP_VIOL = {"k3p": LQ_VIOL["k3q2"], "k3pb": LQ_VIOL["k3q2"], "k5p": LQ_VIOL["k5q"]}      # by design (k3q2 / k5q have the same ones)
    P_EXPECT_LINE = Q_EXPECT_LINE + " 9a0310=00000000 9a0314=00000000 (unicast 9a0310 same, 9a0314 same)"
    LP_Q_HASH = {   # md5 (first 16 hex digits) of repr(k_plan(hand)) and of repr(sorted(k_pairs(hand, state before, Q_V))) of the q hands, taken from the tool 7e2789d0 (before the p hands)
        "k2q": ("ca0b9e29f7c78d7f", "261190e9dd18c9e1"), "k2qr": ("889e759f8988c996", "a756c8cc9b85740e"), "k3q": ("1aae544d8fb85197", "080061beb16e63e1"),
        "k3q2": ("bec1b2c7015ca28e", "080061beb16e63e1"), "k4q": ("cd3d0a1335a1ab93", "3f41d14e34d6f9e2"), "k5q": ("f1cd71e32f404c88", "940961a5e0299a99"),
    }

    def p_world(pre=(), refr=Q_V, over=None, uni=None):
        """q_world with the strict model of the p hands instead of that of the q hands."""
        n_old = next((i_ for i_, h_ in enumerate(pre) if h_ in K_PHANDS), len(pre))      # the old hands first (the plain world), then the p hands (the strict model of the p hands is on, the enclosure words are there): kd5pb / kd3pb / kd6pb / kd7pb need kucpb run before
        f, pg_, pp_ = q_world(pre[:n_old], refr, over, uni)
        f.q_mode = False
        f.p_mode = True
        for h_ in pre[n_old:]:
            rc_, out_ = kstep_run(f, pg_, pp_, h_)
            assert rc_ == 0, (h_, out_[-300:])
        if pre[n_old:]:
            f.log.clear()
            f._attempts = 0
            f.violations = []
            open(pp_, "w").close()                                     # the progress lines of the p hands run first are not those of the hand under test (refresh-off lines)
        return f, pg_, pp_

    def p_pos(h_, items):
        W_ = LP_W[h_]
        return next(i_ for i_ in range(len(W_)) if W_[i_:i_ + len(items)] == items)

    # ---- the tables, the plans and the guard pairs against literal values
    check("K_PHANDS literal (the six p hands, then k0pb, k3pb0, k4pb0, k5pb0, kxpb, kyapb, kybpb, kzapb .. kzepb, kwapb, kwbpb, kwcpb, kvapb .. kvfpb, kucpb, kd5pb, kd3pb, kd6pb, kd7pb, k6pb and k6all); disjoint from K_HANDS and K_QHANDS",
          K_PHANDS == PH + ("k0pb", "k3pb0", "k4pb0", "k5pb0", "kxpb", "kyapb", "kybpb", "kzapb", "kzbpb", "kzcpb", "kzdpb", "kzepb", "kwapb", "kwbpb", "kwcpb", "kvapb", "kvbpb", "kvcpb", "kvdpb", "kvepb", "kvfpb", "kucpb", "kd5pb", "kd3pb", "kd6pb", "kd7pb", "k6pb", "k6all") and not set(K_PHANDS) & (set(K_HANDS) | set(K_QHANDS)))
    check("p constants literal: PRECH 0x9a0314, REFC 0x9a0310, FBCTL with bit 31 0x87901000, the guard-kind registers; Q_GUARD_NEVER is 0x9a0218 only",
          (Q_PRECH, Q_REFC, P_CMD_ON, P_GUARD_KIND, Q_GUARD_NEVER) == (0x9A0314, 0x9A0310, 0x87901000, (0x9A0310, 0x9A0314), (0x9A0218,)))
    check("K_PPOST is the table of k3 (k3p, k3pb) / k4 (k4p) / k5 (k5p) / MR0 (k0pb) / k3 then MR0 (k3pb0) / the k4pb0, k5pb0 and k6all groups; k2p and k2pb have no group",
          K_PPOST == {"k3p": K3_MR, "k3pb": K3_MR, "k4p": K4_MR, "k5p": K5_POST, "k0pb": ((0x9A0300, 3),), "k3pb0": K3_MR + ((0x9A0300, 3),),
                      "k4pb0": ((MR2, 0x0020009E), (MR1, 0x00100092), (MR3, 0x003000E7), (0x9A0300, 3)), "k5pb0": ((MR2, 0x002000BF), (MR1, 0x00100092), (MR3, 0x003000E7), (0x9A0300, 3)), "k6pb": (), "kxpb": (), "kyapb": (), "kybpb": (), "kzapb": (), "kzbpb": (), "kzcpb": (), "kzdpb": (), "kzepb": (), "kwapb": (), "kwbpb": (), "kwcpb": (), "kvapb": (), "kvbpb": (), "kvcpb": (), "kvdpb": (), "kvepb": (), "kvfpb": (), "kucpb": (),
                      "kd5pb": ((MR2, 0x0020009E), (MR1, 0x001000B2), (MR3, 0x003000E7), (0x9A0300, 3)), "kd3pb": ((MR2, 0x0020009E), (MR1, 0x00100072), (MR3, 0x003000E7), (0x9A0300, 3)),
                      "kd6pb": ((MR2, 0x0020009E), (MR1, 0x001000D2), (MR3, 0x003000E7), (0x9A0300, 3)), "kd7pb": ((MR2, 0x0020009E), (MR1, 0x001000F2), (MR3, 0x003000E7), (0x9A0300, 3)),
                      "k6all": ((MR2, 0x002000BF), (MR1, 0x00100092), (MR3, 0x003000E7), (0x9A0300, 3))}
          and list(K_PPOST["k5p"]) == L_K5POST and list(K_PPOST["k4p"]) == L_K4MR and list(K_PPOST["k3p"]) == L_K3MR
          and list(K_PPOST["k0pb"]) == [(0x9A0300, 3)] and list(K_PPOST["k3pb0"]) == L_K3MR + [(0x9A0300, 3)])
    check("K_P_BEFORE literal (k2p k2pb any state; k3p k3pb k4p k0pb k3pb0 k4pb0 k6all boot only; k5p k5pb0 after k4 only); k_before_names takes it",
          K_P_BEFORE == {"k2p": K_STATE_NAMES, "k2pb": K_STATE_NAMES, "k3p": ("boot",), "k3pb": ("boot",), "k4p": ("boot",), "k5p": ("k4",), "k0pb": ("boot",), "k3pb0": ("boot",),
                         "k4pb0": ("boot",), "k5pb0": ("k4",), "k6pb": ("k5",), "kxpb": ("k4",), "kyapb": ("k4",), "kybpb": ("k4",), "kzapb": ("k4",), "kzbpb": ("k4",), "kzcpb": ("k4",), "kzdpb": ("k4",), "kzepb": ("k4",), "kwapb": ("k4",), "kwbpb": ("k4",), "kwcpb": ("k4",), "kvapb": ("k4",), "kvbpb": ("k4",), "kvcpb": ("k4",), "kvdpb": ("k4",), "kvepb": ("k4",), "kvfpb": ("k4",), "kucpb": ("k4",), "kd5pb": ("kuc",), "kd3pb": ("kuc",), "kd6pb": ("kuc",), "kd7pb": ("kuc",), "k6all": ("boot",)}
          and all(k_before_names(h_) == K_P_BEFORE[h_] for h_ in K_PHANDS))
    check("K_KINDS: k0pb and k3pb0 are pb; K0_MR is (MR0, 3) only; MRS_OUT is MR0..MR3; MR0 is in none of WRITE_OK, MR_NUM, MR_ALLOWED",
          K_KINDS["k0pb"] == "pb" and K_KINDS["k3pb0"] == "pb" and k_kind("k0pb") == "pb" and k_kind("k3pb0") == "pb" and K0_MR == ((0x9A0300, 3),)
          and MRS_OUT == {0x9A0300, 0x9A0330, 0x9A0334, 0x9A0338} and 0x9A0300 not in WRITE_OK and 0x9A0300 not in MR_NUM and 0x9A0300 not in MR_ALLOWED)
    check("k_kind: the q hands are q, k2p k3p k4p k5p are p, k2pb k3pb are pb, the 11 old hands and the krw windows are ''",
          all(k_kind(h_) == "q" for h_ in K_QHANDS) and [k_kind(h_) for h_ in PH] == ["p", "p", "pb", "pb", "p", "p"] and all(k_kind(h_) == "" for h_ in K_HANDS) and k_kind("krw:k4,k5") == "")
    for h_ in PH:
        check("k_plan(%s) is the literal op list of SCRIPT-SPEC-P section 4.3" % h_, k_plan(h_) == LP_PLAN[h_])
        check("k_variants(%s) = (%s,); the waits are 20 us (after the exit) and 1 us" % (h_, h_), k_variants(h_) == (h_,) and all(o_[1] in (20e-6, 1e-6) for o_ in k_plan(h_) if o_[0] == "wait"))
        pl_ = k_plan(h_)
        a_, b_ = pl_.index(("refr_off",)), pl_.index(("refr_on",))
        seg_ = pl_[a_:b_ + 1]
        w_plan = (len(seg_), sum(1 for o_ in seg_ if o_[0] in ("refr_off", "prech", "refc", "refr_on", "cmd31_on", "cmd31_off")), sum(1 for o_ in seg_ if o_[0] == "wait"),
                  sum(1 for o_ in seg_ if o_[0] == "refr_off"))                  # the only op of the interval that reads is refr_off (REFR once)
        check("%s: the ops from refr_off to refr_on (the auto refresh is off) are %s (ops, writes, waits, reads), literally" % (h_, LP_WEIGHT[h_]), w_plan == LP_WEIGHT[h_])
        check("%s: no wait between prech, refc and refr_on and none right after refr_off (a pb hand: none from cmd31_on to refr_on, its two waits are before)" % h_,
              all(o_[0] != "wait" for o_ in seg_) if k_kind(h_) == "p" else all(o_[0] != "wait" for o_ in seg_[seg_.index(("cmd31_on",)):]))
        check("%s: refr_off .. refr_on holds no post / check / gen / rows op (nothing that reads or writes more than the table)" % h_, not any(o_[0] in ("post", "check", "gen", "rows") for o_ in seg_))
    check("k3p differs from k2p by the MR group only; k3pb from k2pb too (post and check removed, the waits are the same)",
          [o_ for o_ in k_plan("k3p") if o_[0] not in ("post", "check")] == k_plan("k2p") and [o_ for o_ in k_plan("k3pb") if o_[0] not in ("post", "check")] == k_plan("k2pb"))

    def no_cmds(pl_):
        return [o_ for i_, o_ in enumerate(pl_) if o_[0] not in ("prech", "refc", "refr_on") and not (o_[0] == "wait" and i_ and pl_[i_ - 1] == ("refr_off",))]
    check("k3p, k4p and k5p are k3q2, k4q and k5q plus prech, refc, refr_on right before the MR group (and no wait right after refr_off): the rows, the MRs and their order are the same",
          all(no_cmds(k_plan(p_)) == no_cmds(k_plan(q_)) for p_, q_ in (("k3p", "k3q2"), ("k4p", "k4q"), ("k5p", "k5q"))))
    old_ops_p = {"alert_on", "hold", "sr_enter", "rows", "gen", "sr_exit", "wait", "post", "alert_off", "encl_on", "refr_off", "encl_off", "check"}
    check("the q hands use none of the new ops (prech refc refr_on cmd31_on cmd31_off); the 11 old hands neither",
          all({o_[0] for o_ in k_plan(h_)} <= old_ops_p for h_ in list(K_QHANDS) + list(K_HANDS)))
    for h_ in K_QHANDS:
        hp_ = hashlib.md5(repr(k_plan(h_)).encode()).hexdigest()[:16]
        hq_ = hashlib.md5(repr(sorted(k_pairs(h_, LQ_BEFORE.get(h_, S_BOOT), Q_V))).encode()).hexdigest()[:16]
        check("k_plan(%s) and k_pairs(%s, v) are those of the tool 7e2789d0 (written-down md5s %s %s): a q hand is not changed by the p hands" % (h_, h_, hp_, hq_), (hp_, hq_) == LP_Q_HASH[h_])

    def lit_pairs_p(h_):
        W_ = LP_W[h_]
        st_ = dict(LP_BEFORE.get(h_, S_BOOT))
        i_exit = W_.index(K_SRX) if K_SRE in W_ else -1
        out_ = set()
        for i_, (reg_, val_) in enumerate(W_):
            if reg_ in (SELF_REF, ALERT):
                continue
            if reg_ in st_ and i_ < i_exit:
                out_.add((reg_, st_[reg_]))
            out_.add((reg_, val_))
            if reg_ in st_:
                st_[reg_] = val_
        return out_ | {(0x9A0280, 0xFFFFFFFF), (0x9A0280, 0), (0x9A0200, 0x07901000), (0x9A0200, 0x07901800)}
    cand_p = cand_q | {0x87901000, 0x87901800, 0x07901000, 0x07901800, 1, 2, 0xFFFFFFFF}
    for h_ in PH:
        want_ = lit_pairs_p(h_)
        check("k_pairs(%s) = the pairs of its literal sequence, the 4 enclosure pairs, (PRECH, 1), (REFC, 1)%s, and (REFR, v), (REFR, v & 0x7fffffff)" % (h_, ", (FBCTL, 0x87901000)" if LP_KIND[h_] == "pb" else ""),
              set(k_pairs(h_, LP_BEFORE.get(h_, S_BOOT), Q_V)) == want_ and ((0x9A0200, 0x87901000) in want_) == (LP_KIND[h_] == "pb") and (PC in want_) and (RC in want_))
        check("k_pairs(%s) without v has no REFR pair at all (the REFR writes are refused)" % h_, not any(r_ == 0x9A0210 for r_, _ in k_pairs(h_, LP_BEFORE.get(h_, S_BOOT))))
        want2_ = want_ | {(SELF_REF, 0), (SELF_REF, 1), (ALERT, 0x80000D07), (ALERT, 0x00000D07)}
        acc_ = set()
        with k_window(k_pairs(h_, LP_BEFORE.get(h_, S_BOOT), Q_V), k_kind(h_)):
            for r_ in regs_q:
                for v_ in cand_p:
                    try:
                        check_write(r_, v_)
                        acc_.add((r_, v_))
                    except Refused:
                        pass
        check("guard brute force inside the %s window: exactly its pairs plus SELF_REF / ALERT (%d); 0x9a0310 / 0x9a0314 take only 1; FBCTL takes 0x87901000 %s" % (h_, len(acc_), "(pb)" if LP_KIND[h_] == "pb" else "never"),
              acc_ == want2_ and not any(r_ in P_NEVER for r_, _ in acc_))
    for h_ in PH:
        check("k_state_after(%s) equals the literal state (k2p k3p k2pb k3pb leave the state, k4p = k4, k5p = k5)" % h_, k_state_after(h_, LP_BEFORE.get(h_, S_BOOT)) == LP_AFTER[h_])
    check("k4p from boot is the k4 state, k5p from k4 is the k5 state, k2p and k2pb from every state are that state",
          k_state_after("k4p", S_BOOT) == S_K4 and k_state_after("k5p", S_K4) == S_K5
          and all(k_state_after(h2_, k_state_named(n_)) == k_state_named(n_) for n_ in K_STATE_NAMES for h2_ in ("k2p", "k2pb")))

    # ---- the guard: the kind of the open window decides (SCRIPT-SPEC-P.md section 5, review T3)
    def accepted(r_, v_):
        try:
            check_write(r_, v_)
        except Refused:
            return False
        return True
    PCMD = {(0x9A0314, 1), (0x9A0310, 1), (0x9A0200, 0x87901000), (0x9A0200, 0x07901000)}
    for kind_ in ("", "q"):
        with k_window(PCMD | {(0x9A0290, 0x144F9537)}, kind_):
            check("a window of kind %r (a q hand / an old hand) with (0x9a0314, 1), (0x9a0310, 1), (FBCTL, 0x87901000) in K_ACTIVE: the three are refused, the other pairs are not" % kind_,
                  not accepted(0x9A0314, 1) and not accepted(0x9A0310, 1) and not accepted(0x9A0200, 0x87901000) and accepted(0x9A0200, 0x07901000) and accepted(0x9A0290, 0x144F9537))
    with k_window(PCMD | {(0x9A0314, 0), (0x9A0310, 2), (0x9A0314, 0xFFFFFFFF), (0x9A0218, 1), (0x9A0218, 0xC0000001)}, "p"):
        check("a window of kind p: (0x9a0314, 1) and (0x9a0310, 1) pass; any other value is refused although the pair is in K_ACTIVE; 0x9a0218 is refused; (FBCTL, 0x87901000) is refused (not a pb window)",
              accepted(0x9A0314, 1) and accepted(0x9A0310, 1) and not accepted(0x9A0314, 0) and not accepted(0x9A0310, 2) and not accepted(0x9A0314, 0xFFFFFFFF)
              and not accepted(0x9A0218, 1) and not accepted(0x9A0218, 0xC0000001) and not accepted(0x9A0200, 0x87901000))
    with k_window({(0x9A0290, 0x144F9537)}, "p"):
        check("a window of kind p whose pairs do not hold (0x9a0314, 1) / (0x9a0310, 1): both are refused", not accepted(0x9A0314, 1) and not accepted(0x9A0310, 1))
    with k_window(PCMD | {(0x9A0218, 1)}, "pb"):
        check("a window of kind pb: (FBCTL, 0x87901000), (0x9a0314, 1), (0x9a0310, 1) pass, 0x9a0218 is refused", accepted(0x9A0200, 0x87901000) and accepted(0x9A0314, 1) and accepted(0x9A0310, 1) and not accepted(0x9A0218, 1))
    with k_window(PCMD, "pb"):
        gk_ = Guarded(FakeBar0())
        check("a pb window: the guard also refuses through Guarded.wr and raw_wr what is not allowed (0x9a0314 <- 5, 0x9a0218 <- 1)",
              _refuses(gk_.wr, 0x9A0314, 5) and _refuses(gk_.raw_wr, 0x9A0314, 5) and _refuses(gk_.raw_wr, 0x9A0218, 1))
    with k_window({(0x9A0314, 1)}, None):
        check("a window of kind None (an old-style call without a kind): (0x9a0314, 1) is refused", not accepted(0x9A0314, 1))
    check("the guard is closed after the p guard tests (K_ACTIVE and K_KIND)", K_ACTIVE[0] is None and K_KIND[0] is None)
    check("outside a window 0x9a0314 / 0x9a0310 / FBCTL 0x87901000 are refused by the form layer", all(_refuses(check_write, r_, v_) for r_, v_ in ((0x9A0314, 1), (0x9A0310, 1), (0x9A0200, 0x87901000))))

    # ---- the strict model of the fake for the p hands (review T9)
    fk_ = FakeBar0()
    fk_.strict = fk_.p_mode = True
    fk_.r[0x9A0210] = 0x8000A3C7
    fk_.raw_wr(0x9A0314, 1)
    check("the p model of the fake: PRECH with the auto refresh on is recorded", "PRECH while the auto refresh is on" in fk_.violations)
    fk_ = FakeBar0()
    fk_.strict = fk_.p_mode = True
    fk_.raw_wr(MR1, 0x0010008F)
    check("the p model of the fake: an MR outside the p window is recorded", any("outside the p window" in v_ for v_ in fk_.violations))
    fk_ = FakeBar0()
    fk_.strict = fk_.p_mode = True
    fk_.raw_wr(0x9A0200, 0x87901000)
    check("the p model of the fake: FBCTL bit 31 outside the enclosure is recorded", any("FBCTL bit 31 on outside" in v_ for v_ in fk_.violations))
    fk_ = FakeBar0()
    fk_.strict = fk_.p_mode = True
    fk_.r[0x9A0280], fk_.r[0x9A0210] = 0xF, 0x00001234
    fk_.raw_wr(0x9A0200, 0x87901000)
    fk_.raw_wr(0x9A0314, 1)
    fk_.rd(0x9A0210)
    check("the p model of the fake: a read between FBCTL bit 31 on and off is recorded, a first PRECH there is not", any("read of 9a0210 between" in v_ for v_ in fk_.violations) and len(fk_.violations) == 1)
    fk_.raw_wr(0x9A0314, 1)
    fk_.raw_wr(0x9A0200, 0x07901000)
    check("the p model of the fake: a second PRECH between FBCTL bit 31 on and off is recorded", any("2 PRECH writes between" in v_ for v_ in fk_.violations))
    fk_ = FakeBar0()
    fk_.strict = fk_.p_mode = True
    fk_.r[0x9A0280], fk_.r[0x9A0210] = 0xF, 0x00001234
    fk_.raw_wr(0x9A0314, 1)
    fk_.raw_wr(0x9A0310, 1)
    fk_.raw_wr(0x9A0210, 0x8000A3C7)
    fk_.raw_wr(MR1, 0x0010008F)
    check("the p model of the fake: an MR right after PRECH, REFC, REFR <- v with ENCL set, FBCTL bit 11 clear and the refresh on is fine", not any("outside the p window" in v_ for v_ in fk_.violations))
    fk_.raw_wr(0x9A0210, 0x0000A3C7)
    fk_.raw_wr(MR1, 0x0010008F)
    check("the p model of the fake: an MR with the auto refresh off is recorded", any("outside the p window" in v_ for v_ in fk_.violations))

    # ---- the happy path of every p hand
    for h_ in PH:
        f, pg, pp = p_world(LP_PRE.get(h_, ()))
        pp += ".run"
        rc, out = kstep_run(f, pg, pp, h_)
        W_ = LP_W[h_]
        N_ = len(W_)
        check("%s: rc 0, last line 'STAGE2_STEP kstep-%s OK' (%s)" % (h_, h_, lastline(out)), rc == 0 and lastline(out) == "STAGE2_STEP kstep-%s OK" % h_)
        check("%s: exact write order (%d writes)" % (h_, N_), seq_of(f) == W_)
        if seq_of(f) != W_:
            continue
        check("%s: the posted writes (REFR off / on, PRECH, REFC, FBCTL bit 31 on / off, the MR group, the writes of encl_off) are raw writes; everything else goes through the bar's write" % h_,
              [k_ for k_, _, _, _ in f.log] == ["raw" if i_ in LP_RAW[h_] else "wr" for i_ in range(N_)])
        i_off, i_on = W_.index(QR_OFF), W_.index(QR_ON)
        win_reads = [r_ for k_ in range(i_off + 1, i_on + 1) for r_ in f.log[k_][3]]
        waits_in = [(s_, n2_) for s_, n2_ in wait_ev if i_off + 1 <= n2_ <= i_on]
        check("%s: from the refr_off write to the refr_on write: %d writes, %d waits, reads %s = literally %s" % (h_, i_on - i_off + 1, len(waits_in), win_reads, LP_WEIGHT[h_]),
              (i_on - i_off + 1, len(waits_in), len(win_reads)) == (LP_WEIGHT[h_][1], LP_WEIGHT[h_][2], LP_WEIGHT[h_][3]) and win_reads == [0x9A0210])
        check("%s: the read of REFR is the read back of refr_off (before the first command); nothing is read between the other writes up to refr_on" % h_,
              f.log[i_off + 1][3] == [0x9A0210] and all(f.log[k_][3] == [] for k_ in range(i_off + 2, i_on + 1)))
        if k_kind(h_) == "p":
            check("%s: PRECH, REFC and REFR <- v follow refr_off directly (no wait, no read between)" % h_, W_[i_off + 1:i_on + 1] == [PC, RC, QR_ON])
        else:
            check("%s: the nouveau GDDR5 front half: refr_off, REFC, bit 31 on, PRECH, bit 31 off, PRECH, REFC, refr_on; two waits of 1 us (before the first REFC and before bit 31)" % h_,
                  W_[i_off:i_on + 1] == CMDS_B and [s_ for s_, _ in waits_in] == [1e-6, 1e-6])
        grp_ = LP_GROUP.get(h_)
        if grp_:
            gi_ = p_pos(h_, grp_)
            check("%s: nothing is read between the posted writes of the MR group; the group follows refr_on, the read back of REFR is the first read before it" % h_,
                  all(f.log[k_][3] == [] for k_ in range(gi_ + 1, gi_ + len(grp_))) and f.log[gi_][3] == [0x9A0210] and gi_ == i_on + 1)
        check("%s: no write to 0x9a0218; PRECH and REFC are written %d times each with the value 1" % (h_, W_.count(PC)),
              not any(r_ in P_NEVER for _, r_, _, _ in f.log) and [v_ for _, r_, v_, _ in f.log if r_ == 0x9A0314] == [1] * W_.count(PC)
              and [v_ for _, r_, v_, _ in f.log if r_ == 0x9A0310] == [1] * W_.count(RC) and W_.count(PC) == W_.count(RC))
        check("%s: violations are %s" % (h_, LP_VIOL.get(h_, [])), f.violations == LP_VIOL.get(h_, []))
        check("%s: final state = the literal state, SELF_REF 0, ALERT idle, ENCL 0, FBCTL 0x07901800 (bit 31 off), REFR v (bit 31 set), 0x9a0218 untouched" % h_,
              state13(f) == LP_AFTER[h_] and uni13_ok(f, LP_AFTER[h_]) and f.r[SELF_REF] == 0 and f.r[ALERT] == ALERT_IDLE and f.r[0x9A0280] == 0 and f.r[0x9A0284] == 0
              and f.r[0x9A0200] == 0x07901800 and f.r[0x9A0210] == Q_V and f.r[0x9A0218] == 0xC0000001)
        g_lit = LP_GEN[h_]
        check("%s: TIMING0..2_GEN follow: %08x %08x %08x" % ((h_,) + g_lit), (f.r[G0], f.r[G1], f.r[G2]) == g_lit)
        check("%s: sleeps %s" % (h_, [(0.005, W_.index(K_SRE) + 1)] if K_SRE in W_ else []), k_sleeps == ([(0.005, W_.index(K_SRE) + 1)] if K_SRE in W_ else []))
        check("%s: the busy waits (seconds): %s" % (h_, LP_WAITS[h_]), [s_ for s_, _ in wait_ev] == LP_WAITS[h_])
        check("%s: signals blocked before the first write and released after the last; SCHED_FIFO on / off around the window; sync once before" % h_,
              sig_ev == [("block", 0), ("unblock", N_, "oldmask")] and rt_ev == [("on", 0), ("off", N_)] and sync_ev == [0])
        pl_ = open(pp).read().splitlines()
        nwr_ = len([1 for r_, _ in W_ if r_ not in (SELF_REF, ALERT)])
        exp_letters = ["a", "a", "w"] + LP_OPS[h_] + ["wr"] * nwr_ + ["refresh-off", "refr", "cmd", "pll-cfg", "result"]
        check("%s: the progress file: a, a (the enclosure words and PRECH / REFC), w, the ops, one wr line per write, refresh-off, refr low, cmd regs after, pll-cfg, result OK last" % h_,
              kletters(pp) == exp_letters and pl_[-1].startswith("KSTEP %s result OK" % h_) and pl_[2].split()[2] == "w")
        check("%s: four progress writes (a, a, w before the first write, the timed lines after the window), 4 fsyncs" % h_,
              sd_spy["progress"][0] == (("a",), 0) and sd_spy["progress"][1] == (("a",), 0) and sd_spy["progress"][2] == (("w",), 0) and len(sd_spy["progress"]) == 4
              and sd_spy["fsync"] == 4 and sd_spy["fsync_at"] == [0, 0, 0, N_])
        check("%s: the enclosure line with REFC / PRECH (the unicast copies 'same') is in the output and in the progress file, with the literal values" % h_,
              ("  " + P_EXPECT_LINE) in out.splitlines() and any(ln_.startswith("KSTEP %s a %s" % (h_, P_EXPECT_LINE)) for ln_ in pl_))
        rl_ = [ln_ for ln_ in pl_ if " refresh-off " in ln_]
        check("%s: one `KSTEP %s refresh-off <N>..<M> us, reads 1` (N = t_on - t_off, M = t_on2 - t_off, M >= N) in the progress file" % (h_, h_),
              len(rl_) == 1 and re.match(r"^KSTEP %s refresh-off \d+\.\.\d+ us, reads 1( over 31 us)?$" % h_, rl_[0]) is not None
              and int(rl_[0].split()[3].split("..")[1]) >= int(rl_[0].split()[3].split("..")[0]))
        check("%s: `KSTEP %s refr low: off=a3c7 on=a3c7` and `KSTEP %s cmd regs after: 9a0310=00000001 9a0314=00000001` are in the progress file" % (h_, h_, h_),
              "KSTEP %s refr low: off=a3c7 on=a3c7" % h_ in pl_ and "KSTEP %s cmd regs after: 9a0310=00000001 9a0314=00000001" % h_ in pl_)
        check("%s: both flags closed afterwards" % h_, K_ACTIVE[0] is None and K_KIND[0] is None and SD_ACTIVE[0] is False)
    for step_s, over_ in ((1e-9, False), (1e-3, True)):
        for h_ in PH:
            f, pg, pp = p_world(LP_PRE.get(h_, ()))
            pp += ".clk"
            rc, out = with_clock(step_s, lambda: kstep_run(f, pg, pp, h_))
            rl_ = [ln_ for ln_ in open(pp).read().splitlines() if " refresh-off " in ln_]
            check("%s with a clock that advances %g s per call: the refresh-off line %s `over 31 us` (judged by N)" % (h_, step_s, "has" if over_ else "has no"),
                  rc == 0 and len(rl_) == 1 and (rl_[0].endswith(" over 31 us") == over_) and re.match(r"^KSTEP %s refresh-off \d+\.\.\d+ us, reads 1" % h_, rl_[0]) is not None)
            if over_ and len(rl_) == 1:
                nm_ = re.match(r"^KSTEP \S+ refresh-off (\d+)\.\.(\d+) us", rl_[0])
                check("%s with a clock that advances 1 ms per call: M (t_on2 - t_off, the read back has returned) is larger than N (t_on - t_off, right after the write)" % h_,
                      nm_ is not None and int(nm_.group(2)) > int(nm_.group(1)))
    # a way out that writes REFR <- v (no refr_on): the refresh-off line has the old form (one value)
    f, pg, pp = p_world()
    f.fail_writes = {LP_W["k3p"].index(PC) + 1}
    rc, out = kstep_run(f, pg, pp, "k3p")
    rl_ = [ln_ for ln_ in open(pp).read().splitlines() if " refresh-off " in ln_]
    check("k3p with PRECH raising: the refresh-off line has one value (the way out wrote REFR <- v: `refresh-off N us, reads 1`)", len(rl_) == 1 and re.match(r"^KSTEP k3p refresh-off \d+ us, reads 1( over 31 us)?$", rl_[0]) is not None)

    # ---- the preconditions: PRECH and REFC on the broadcast and the 16 unicast copies, read with rd_any; 0xffffffff and 0xbadxxxxx -> Precondition (rc 12), nothing written
    for h_ in PH:
        for what_, over_, uni_ in (("PRECH 0xffffffff", {0x9A0314: 0xFFFFFFFF}, None), ("PRECH 0xbad00000", {0x9A0314: 0xBAD00000}, None), ("PRECH 0xbadfffff", {0x9A0314: 0xBADFFFFF}, None),
                                   ("REFC 0xffffffff", {0x9A0310: 0xFFFFFFFF}, None), ("REFC 0xbad00000", {0x9A0310: 0xBAD00000}, None),
                                   ("one PRECH unicast copy 0xffffffff", None, {(0x9A0314, 3): 0xFFFFFFFF}), ("one PRECH unicast copy 0xbad0f00d", None, {(0x9A0314, 15): 0xBAD0F00D}),
                                   ("one REFC unicast copy 0xffffffff", None, {(0x9A0310, 0): 0xFFFFFFFF}), ("one REFC unicast copy 0xbad00000", None, {(0x9A0310, 9): 0xBAD00000}),
                                   ("ENCL not 0 (a q word)", {0x9A0280: 1}, None), ("FBCTL 0x07901000 (a q word)", {0x9A0200: 0x07901000}, None), ("REFR bit 31 = 0 (a q word)", {0x9A0210: 0x0000A3C7}, None),
                                   ("0x9a0218 other (a q word)", {0x9A0218: 0}, None), ("one 0x9a0284 unicast copy not 0 (a q word)", None, {(0x9A0284, 11): 2})):
            f, pg, pp = p_world(LP_PRE.get(h_, ()), over=over_, uni=uni_)
            f.log.clear()
            rc, out = kstep_run(f, pg, pp, h_)
            check("%s with %s: precondition rc 12 (not rc 1: a bus-error pattern is a value to judge), nothing written, no scheduler change, 'nothing written' in the last line" % (h_, what_),
                  rc == 12 and k_untouched(f) and "FAIL precondition" in lastline(out) and "nothing written" in lastline(out) and "enclosure before: 9a0280=" in lastline(out))
            if "PRECH" in what_ or "REFC" in what_:
                check("%s with %s: the last line carries 9a0310= / 9a0314= (the words as read)" % (h_, what_), "9a0310=" in lastline(out) and "9a0314=" in lastline(out))
    f, pg, pp = p_world(over={0x9A0314: 0x00000005, 0x9A0310: 0x12345678})
    rc, out = kstep_run(f, pg, pp, "k3p")
    check("k3p with PRECH 5 and REFC 0x12345678 (not a bus-error pattern): runs, the line records them (unicast 'same')",
          rc == 0 and "  " + Q_EXPECT_LINE + " 9a0310=12345678 9a0314=00000005 (unicast 9a0310 same, 9a0314 same)" in out.splitlines())
    f, pg, pp = p_world(uni={(0x9A0314, 2): 0x00000007})
    rc, out = kstep_run(f, pg, pp, "k2p")
    check("k2p with one PRECH unicast copy 7: runs, the line lists the 16 copies of PRECH (and says 'same' for REFC)", rc == 0 and "(unicast 9a0310 same, 9a0314 00000000 00000000 00000007" in out)

    class BadAfter(FakeBar0):
        """PRECH / REFC read as 0xbad00000 once a write of either has been logged (the cmd regs after window read); rd (bus_check) raises on it like a bus error."""
        def _rd(self, reg, bus_check):
            if reg in (0x9A0310, 0x9A0314) and any(e_[1] in (0x9A0310, 0x9A0314) for e_ in self.log):
                if bus_check:
                    raise SystemExit("bus error reading %06x: bad00000" % reg)
                return 0xBAD00000
            return FakeBar0._rd(self, reg, bus_check)
    for h_ in ("k2p", "k3p", "k3pb", "k5p"):
        f0 = p_world(LP_PRE.get(h_, ()))[0]
        f = BadAfter(dict(f0.r))
        f.strict = f.p_mode = True
        f.wmask = dict(f0.wmask)
        pp = os.path.join(tmp, "progress-badafter-%s.log" % h_)
        rc, out = kstep_run(f, FakeBar0(pg_state()), pp, h_)
        check("%s: PRECH / REFC read as 0xbad00000 after the window (cmd regs after): the hand is still OK (rc 0), the line says bad00000 (read with rd_any), no verdict" % h_,
              rc == 0 and lastline(out) == "STAGE2_STEP kstep-%s OK" % h_ and "KSTEP %s cmd regs after: 9a0310=bad00000 9a0314=bad00000" % h_ in open(pp).read().splitlines())

    # ---- the old hands and the q hands never write PRECH / REFC / FBCTL bit 31, and read nothing more than before
    for h_ in K_QHANDS:
        f, pg, pp = q_world(LQ_PRE.get(h_, ()))
        rc, out = kstep_run(f, pg, pp, h_)
        check("%s (a q hand): no write to 0x9a0310 / 0x9a0314 / 0x9a0218, no FBCTL bit 31, the progress file has no refr low / cmd regs after / refr-on line, no 9a0310 in the enclosure line" % h_,
              rc == 0 and not any(r_ in (0x9A0310, 0x9A0314, 0x9A0218) or (r_ == 0x9A0200 and v_ & 0x80000000) for _, r_, v_, _ in f.log) and not any(r_ in (0x9A0310, 0x9A0314) for e_ in f.log for r_ in e_[3])
              and f._reads.count(0x9A0310) == 0 and "9a0310" not in out and "refr low" not in open(pp).read() and "cmd regs after" not in open(pp).read() and "refr-on" not in open(pp).read())
    for h_ in ALL_K:
        f, pg, pp = k_world(LK_PRE.get(h_, ()))
        rc, out = kstep_run(f, pg, pp, h_)
        check("%s (an old hand): no write and no read of 0x9a0310 / 0x9a0314 (rc %d)" % (h_, rc), rc == 0 and not any(r_ in (0x9A0310, 0x9A0314) for _, r_, _, rd_ in f.log for r_ in [r_] + rd_))

    # ---- usage, NDIV 65, a dry run, the chains
    for h_ in PH:
        f, pg, pp = p_world(LP_PRE.get(h_, ()))
        rc, out = kstep_run(f, pg, pp, h_, env=FakeEnv(metered="877.5"), ndiv=65)
        check("kstep %s --ndiv 65 is refused (only k1, k2, k2n): rc 1, nothing written, no scheduler change" % h_, rc == 1 and not f.log and rt_ev == [] and "NDIV 65" in lastline(out))
    for hand_ in ("krw:k2p", "krw:k3p", "krw:k3pb", "krw:k4,k5p", "krw:k4p", "krw:k4r,k5p", "k2pp", "k3pc", "k6p", "k4mp", "p", "krw:k4,k3p"):
        rc, last = run("kstep", hand_, FakeBar0(), env=sd_env(), snap=sp, ndiv=82)
        check("kstep %r -> usage 2 (a p hand is never part of a krw)" % hand_, rc == 2)
    for hand_ in ("krw:k2p", "krw:k4,k5p"):
        check("k_variants(%r) is a usage error" % hand_, _raises(lambda: k_variants(hand_), SystemExit))
    f, pg, pp = p_world()
    buf_dry = io.StringIO()
    cur[0] = f
    ctx_dry = Ctx(sd_env(), lambda w: f, sp, True, ndiv=82, progress=pp, pg_bar=lambda: pg, envcheck=mk_envcheck(sd_env()))
    with contextlib.redirect_stdout(buf_dry):
        rc = execute("kstep", "k3pb", ctx_dry)
    out = buf_dry.getvalue()
    check("kstep k3pb --dry-run: rc 0, nothing written; the dry run names the new ops with their values",
          rc == 0 and not f.log and "(dry run) prech 9a0314<-00000001" in out and "(dry run) refc 9a0310<-00000001" in out and "(dry run) cmd31_on 9a0200<-87901000" in out
          and "(dry run) cmd31_off 9a0200<-07901000" in out and "(dry run) refr_on 9a0210<-8000a3c7" in out)
    f, pg, pp = p_world()
    for h_, vstage in (("k2p", None), ("k2pb", None), ("k3p", None), ("k3pb", None), ("k4p", "k4"), ("k2p", "k4"), ("k2pb", "k4"), ("k5p", "k5"), ("k6", "sd")):
        rc, out = kstep_run(f, pg, pp, h_)
        check("chain k2p k2pb k3p k3pb k4p k2p k2pb k5p k6: %s OK" % h_, rc == 0)
        if vstage:
            rc, last = run("verify", vstage, f, env=sd_env(), snap=sp, ndiv=82)
            check("verify %s after %s: OK" % (vstage, h_), rc == 0)
    check("the chain ends in the sd state (k6 after k5p), the enclosure words are as they were", state13(f) == S_K6 and f.r[0x9A0280] == 0 and f.r[0x9A0200] == 0x07901800 and f.r[0x9A0210] == Q_V)
    for h_, pre_ in (("k5p", ()), ("k5p", ("k4r",)), ("k4p", ("k4",)), ("k3p", ("k4r",)), ("k3pb", ("k4",)), ("k4p", ("k4r",)), ("k5p", ("k4", "k5"))):
        f, pg, pp = p_world(pre_)
        rc, out = kstep_run(f, pg, pp, h_)
        check("%s after %s is refused (precondition 12: %s accepts before %s), nothing written" % (h_, pre_[-1] if pre_ else "boot", h_, K_P_BEFORE[h_]),
              rc == 12 and k_untouched(f) and "nothing written" in lastline(out))

    # ---- failures: an exception at every write of every p hand
    def p_expect(h_, n_):
        """(refusal, after_mr, the writes of the way out, the 13 registers afterwards) for an exception at the n-th write of the literal sequence of p hand h_."""
        W_ = LP_W[h_]
        grp_ = LP_GROUP.get(h_)
        gi_ = p_pos(h_, grp_) if grp_ else None
        at = lambda x_: W_.index(x_) + 1
        on_i = at(K_ON) if K_ON in W_ else None
        sre_i, srx_i = (at(K_SRE), at(K_SRX)) if K_SRE in W_ else (None, None)
        encl_i, encl_done = at(QE_ON[0]), at(QE_OFF[1])
        refr_i, refr_done = at(QR_OFF), at(QR_ON)
        c31_i, c31_done = (at(C31ON), W_.index(C31OFF, W_.index(C31ON)) + 1) if C31ON in W_ else (10 ** 6, 10 ** 6)
        mr_pos = [gi_ + j_ + 1 for j_, (r_, _) in enumerate(grp_ or []) if r_ in MRS_OUT]      # MR0 counts as an MRS too (k0pb, k3pb0, k4pb0, k5pb0)
        first_mr = min(mr_pos or [10 ** 6])
        mr2_i = min([gi_ + j_ + 1 for j_, (r_, _) in enumerate(grp_ or []) if r_ == MR2] or [10 ** 6])
        late_i = srx_i if srx_i else min(at(PC), at(RC))
        refr_act = refr_i <= n_ <= refr_done
        c31_act = c31_i <= n_ <= c31_done
        encl_act = encl_i <= n_ <= encl_done
        refusal, after_mr = n_ < late_i, n_ >= first_mr
        seq = []
        if after_mr:
            if mr2_i <= n_:
                seq += [(r_, v_) for j_, (r_, v_) in enumerate(grp_) if r_ not in MRS_OUT and gi_ + j_ + 1 >= n_]
            if c31_act:
                seq.append(C31OFF)
            if refr_act:
                seq.append(QR_ON)
            if encl_act:
                seq += QE_OFF
            if on_i:
                seq.append(K_OFF)
        else:
            if c31_act:
                seq.append(C31OFF)
            if refr_act:
                seq.append(QR_ON)
            stw_ = dict(LP_BEFORE.get(h_, S_BOOT))
            back_ = []
            if K_SRE in W_:
                for i_ in range(sre_i, srx_i - 1):
                    r_, v_ = W_[i_]
                    if i_ + 1 <= n_:
                        back_.append((r_, stw_[r_]))
                    stw_[r_] = v_
            if h_ in LP_CROWS:                                        # the CONFIG rows of the enclosure: each row is recorded just before its write (the failing one too) and goes back in reverse order
                c0_ = W_.index(C31OFF, W_.index(C31ON)) + 1
                for j_, (r_, v_) in enumerate(LP_CROWS[h_]):
                    if c0_ + j_ + 1 <= n_:
                        back_.append((r_, stw_[r_]))
                    stw_[r_] = v_
            seq += list(reversed(back_))
            if sre_i and sre_i <= n_ <= srx_i:
                seq.append(K_SRX)
            if encl_act:
                seq += QE_OFF
            if on_i and on_i <= n_:
                seq.append(K_OFF)
        st_ = dict(LP_BEFORE.get(h_, S_BOOT))
        for r_, v_ in W_[:n_ - 1] + seq:
            if r_ in st_:
                st_[r_] = v_
        return refusal, after_mr, seq, st_

    def p_no_bad_violation(f):
        return not any("outside the enclosure" in v_ or "outside the p window" in v_ or v_.startswith("ENCL <- 0 while") or v_.startswith("REFR off while")
                       or "while the auto refresh is on" in v_ or "FBCTL bit 31 on outside" in v_ or "REFC while FBCTL" in v_ or ("between FBCTL bit 31" in v_ and "PRECH writes" not in v_)
                       for v_ in f.violations)
    # ---- the MR0 hands k0pb and k3pb0 (SCRIPT-SPEC-M5d.md section 2)
    K0 = (0x9A0300, 0x00000003)
    M0_HANDS = ("k0pb", "k3pb0")
    M0_GROUP = {"k0pb": [K0], "k3pb0": L_K3MR + [K0]}
    M0_NAMES = {"k0pb": "MR0", "k3pb0": "MR2, MR1, MR3, MR0"}
    M0_W = {}
    for h_ in M0_HANDS:
        i_ = p_pos("k3pb", L_K3MR)
        M0_W[h_] = LP_W["k3pb"][:i_] + M0_GROUP[h_] + LP_W["k3pb"][i_ + len(L_K3MR):]
    for h_ in M0_HANDS:
        exp_plan_ = [("post", tuple(M0_GROUP[h_]), "defer") if o_[0] == "post" else ("check", tuple(M0_GROUP[h_])) if o_[0] == "check" else o_ for o_ in LP_PLAN["k3pb"]]
        check("k_plan(%s) is the plan of k3pb with the post and check groups %s (the same waits and commands)" % (h_, M0_GROUP[h_]), k_plan(h_) == exp_plan_ and k_variants(h_) == (h_,))
        check("k_plan(%s) without post and check is the plan of k2pb" % h_, [o_ for o_ in k_plan(h_) if o_[0] not in ("post", "check")] == k_plan("k2pb"))
        pairs_ = set(k_pairs(h_, S_BOOT, Q_V))
        want_ = set(k_pairs("k2pb", S_BOOT, Q_V)) | set(M0_GROUP[h_])
        check("k_pairs(%s) = the pairs of k2pb plus its group; the only MR0 pair is (MR0, 3) (the value before and after are both 3)" % h_,
              pairs_ == want_ and {p_ for p_ in pairs_ if p_[0] == 0x9A0300} == {K0})
        check("k_state_after(%s, boot) is the boot state: MR0 is not one of the 13 registers and no key is added" % h_, k_state_after(h_, S_BOOT) == S_BOOT and 0x9A0300 not in k_state_after(h_, S_BOOT))
    st0_ = dict(S_BOOT)
    k_apply_op(st0_, ("post", ((0x9A0300, 3),)))
    check("k_apply_op with an MR0 row does not fall over and does not change the state", st0_ == S_BOOT)
    # the guard
    for h_ in M0_HANDS:
        with k_window(k_pairs(h_, S_BOOT, Q_V), k_kind(h_)):
            check("%s window: MR0 <- 3 passes the guard" % h_, accepted(0x9A0300, 3))
            check("%s window: MR0 <- 0, 0x83, 1, 0x13, 2, 0x80000003, 0xffffffff are refused (the pair is not in K_ACTIVE)" % h_,
                  not any(accepted(0x9A0300, v_) for v_ in (0, 0x83, 1, 0x13, 2, 0x80000003, 0xFFFFFFFF)))
            acc_ = {(0x9A0300, v_) for v_ in cand_p | {0, 3, 0x83, 0x13, 1} if accepted(0x9A0300, v_)}
            check("%s window: of all candidate values only (MR0, 3) passes for MR0" % h_, acc_ == {K0})
            gk_ = Guarded(FakeBar0())
            check("%s window: through Guarded.wr and raw_wr too, MR0 <- 0 and 0x83 are refused" % h_,
                  all(_refuses(gk_.wr, 0x9A0300, v_) and _refuses(gk_.raw_wr, 0x9A0300, v_) for v_ in (0, 0x83)))
        with k_window(k_pairs(h_, S_BOOT, Q_V) | {(0x9A0300, 0), (0x9A0300, 0x83), (0x9A0300, 1), (0x9A0300, 0x13)}, k_kind(h_)):
            check("%s window with (MR0, 0), (MR0, 0x83), (MR0, 1), (MR0, 0x13) put into K_ACTIVE: still refused (the value test), (MR0, 3) passes" % h_,
                  not any(accepted(0x9A0300, v_) for v_ in (0, 0x83, 1, 0x13)) and accepted(0x9A0300, 3))
    for h_ in ("k3pb", "k3p", "k3q"):
        with k_window(k_pairs(h_, S_BOOT, Q_V), k_kind(h_)):
            check("%s window (kind %r, no MR0 in its group): MR0 <- 3 is refused" % (h_, k_kind(h_)), not accepted(0x9A0300, 3))
    for kind_ in ("p", "q", "", None):
        with k_window({K0}, kind_):
            check("a window of kind %r with (MR0, 3) in K_ACTIVE: MR0 <- 3 is refused (only a pb window)" % (kind_,), not accepted(0x9A0300, 3))
    with k_window({K0}, "pb"):
        check("a pb window whose K_ACTIVE holds (MR0, 3): passes; (MR1, 0x0010008f) not in K_ACTIVE is refused", accepted(0x9A0300, 3) and not accepted(0x9A0330, 0x0010008F))
    with k_window({(0x9A0330, 0x0010008F)}, "pb"):
        check("a pb window whose K_ACTIVE does not hold (MR0, 3): refused", not accepted(0x9A0300, 3))
    check("outside a window (K_ACTIVE None): MR0 <- 3 is refused by the form layer (check_write)", K_ACTIVE[0] is None and _refuses(check_write, 0x9A0300, 3) and _refuses(check_form, 0x9A0300, 3))
    with sd_window():
        check("inside the sd window MR0 <- 3 is refused too (not a row of the sd table)", _refuses(check_write, 0x9A0300, 3))
    check("the guard is closed after the MR0 guard tests", K_ACTIVE[0] is None and K_KIND[0] is None and SD_ACTIVE[0] is False)
    # the fake
    check("the fake BAR0 holds MR0 = 3 on the broadcast and on the 16 unicast copies",
          all(FakeBar0().r[unicast(0x9A0300, i_)] == 3 for i_ in range(NFBPA)) and FakeBar0().r[0x9A0300] == 3 and pg_state()[0x9A0300] == 3)
    # a pb hand through the fake: the happy path
    f, pg, pp = p_world()
    rc, out = kstep_run(f, pg, pp, "k3pb")
    k3pb_first_, k3pb_last_ = list(f.log[0][3]), list(f._reads)                # the reads of k3pb (no MR0 in its group): the base the MR0 hands are compared with
    for h_ in M0_HANDS:
        f, pg, pp = p_world()
        pp += ".m0"
        rc, out = kstep_run(f, pg, pp, h_)
        W_ = M0_W[h_]
        check("%s: rc 0, last line 'STAGE2_STEP kstep-%s OK' (%s)" % (h_, h_, lastline(out)), rc == 0 and lastline(out) == "STAGE2_STEP kstep-%s OK" % h_)
        check("%s: the written rows are the sequence of k3pb with the group %s" % (h_, M0_NAMES[h_]), seq_of(f) == W_)
        gi_ = p_pos("k3pb", L_K3MR)
        check("%s: the MR group is written as posted writes (raw), nothing is read between them" % h_,
              [k_ for k_, _, _, _ in f.log][gi_:gi_ + len(M0_GROUP[h_])] == ["raw"] * len(M0_GROUP[h_]) and all(f.log[k_][3] == [] for k_ in range(gi_ + 1, gi_ + len(M0_GROUP[h_]))))
        check("%s: MR0 is 3 on the broadcast and all 16 unicast copies after the hand, the 13 registers are the boot state, no write to 0x9a0218" % h_,
              f.r[0x9A0300] == 3 and all(f.r[unicast(0x9A0300, i_)] == 3 for i_ in range(NFBPA)) and state13(f) == S_BOOT and uni13_ok(f, S_BOOT) and not any(r_ == 0x9A0218 for _, r_, _, _ in f.log))
        by_design_ = (LP_VIOL["k3pb"] if h_ == "k3pb0" else []) + ["MR write 9a0300 <- 00000003 while SELF_REF = 0, ALERT = 0"]
        check("%s: violations are those of k3pb (no ALERT in a pb hand, by design) plus the MR0 write itself; none of the enclosure or p-window rules" % h_,
              f.violations == by_design_)
        cnt_ = lambda reads_, r_: reads_.count(r_)
        check("%s: the step-a reads hold one more read of MR0 on the broadcast and of each of the 16 unicast copies than those of k3pb (before the first write)" % h_,
              cnt_(f.log[0][3], 0x9A0300) == cnt_(k3pb_first_, 0x9A0300) + 1 and all(cnt_(f.log[0][3], unicast(0x9A0300, i_)) == cnt_(k3pb_first_, unicast(0x9A0300, i_)) + 1 for i_ in range(NFBPA)))
        check("%s: the check op after the window reads MR0 back (the read back and the agreement: 2 reads of the broadcast) and each of the 16 unicast copies once more than k3pb's reads after its last write" % h_,
              cnt_(f._reads, 0x9A0300) == cnt_(k3pb_last_, 0x9A0300) + 2 and all(cnt_(f._reads, unicast(0x9A0300, i_)) == cnt_(k3pb_last_, unicast(0x9A0300, i_)) + 1 for i_ in range(NFBPA)))
        pl_ = open(pp).read().splitlines()
        check("%s: the progress file and the output carry the MR0 line 'MR0 before: 9a0300=00000003 (unicast same)'" % h_,
              "KSTEP %s a MR0 before: 9a0300=00000003 (unicast same)" % h_ in pl_ and "  MR0 before: 9a0300=00000003 (unicast same)" in out.splitlines())
        check("%s: the post line and the check line name %s" % (h_, M0_NAMES[h_]),
              any(ln_.startswith("KSTEP %s post %s: posted writes" % (h_, M0_NAMES[h_])) for ln_ in pl_)
              and any(ln_.startswith("KSTEP %s check read back and unicast agreement of %s" % (h_, M0_NAMES[h_])) for ln_ in pl_))
        check("%s: both flags closed afterwards" % h_, K_ACTIVE[0] is None and K_KIND[0] is None and SD_ACTIVE[0] is False)
    f, pg, pp = p_world()
    for h_ in ("k0pb", "k3pb0", "k3pb"):
        f.log.clear()
        f._attempts = 0
        rc, out = kstep_run(f, pg, pp, h_)
        check("chain k0pb k3pb0 k3pb on one card: %s OK, MR0 stays 3 and the state stays boot" % h_, rc == 0 and f.r[0x9A0300] == 3 and state13(f) == S_BOOT)
    # the dry run
    f, pg, pp = p_world()
    buf_dry = io.StringIO()
    cur[0] = f
    ctx_dry = Ctx(sd_env(), lambda w: f, sp, True, ndiv=82, progress=pp, pg_bar=lambda: pg, envcheck=mk_envcheck(sd_env()))
    with contextlib.redirect_stdout(buf_dry):
        rc = execute("kstep", "k3pb0", ctx_dry)
    check("kstep k3pb0 --dry-run: rc 0, nothing written, the post op names MR2 MR1 MR3 MR0 with their values",
          rc == 0 and not f.log and "(dry run) post 9a0334<-0020009e 9a0330<-0010008f 9a0338<-003000e0 9a0300<-00000003" in buf_dry.getvalue())
    # the step-a check of MR0
    for h_ in M0_HANDS:
        for what_, edit_ in (("one unicast copy 2", lambda f_: f_.r.__setitem__(unicast(0x9A0300, 5), 2)), ("the broadcast 2 (the copies 3)", lambda f_: f_.r.__setitem__(0x9A0300, 2)),
                             ("the broadcast and the copies 0", lambda f_: poke(f_, 0x9A0300, 0)), ("the broadcast and the copies 0x83", lambda f_: poke(f_, 0x9A0300, 0x83)),
                             ("one unicast copy 0x80000003", lambda f_: f_.r.__setitem__(unicast(0x9A0300, 15), 0x80000003))):
            f, pg, pp = p_world()
            edit_(f)
            rc, out = kstep_run(f, pg, pp, h_)
            check("%s with MR0 %s: refused before the window, rc 12, nothing written, no scheduler change, the line says MR0 before: ..." % (h_, what_),
                  rc == 12 and k_untouched(f) and "nothing written" in lastline(out) and "MR0 before: 9a0300=" in out and "FAIL precondition" in lastline(out))
    f, pg, pp = p_world()
    f.r[unicast(0x9A0300, 5)] = 2
    rc, out = kstep_run(f, pg, pp, "k3pb")
    check("k3pb (no MR0 in its group) with one MR0 unicast copy 2: runs, no MR0 line, the step-a reads are those of k3pb", rc == 0 and "MR0 before" not in out and f.log[0][3] == k3pb_first_)
    # a failure at a write of the MR group of the MR0 hands: an MRS may be out (REBOOT_NEEDED), the way out writes ENCL <- 0 and FBCTL back, no MR again
    for h_ in M0_HANDS:
        W_ = M0_W[h_]
        gi_ = p_pos("k3pb", L_K3MR)
        for n_ in range(gi_ + 1, gi_ + len(M0_GROUP[h_]) + 1):
            f, pg, pp = p_world()
            f.fail_writes = {n_}
            rc, out = kstep_run(f, pg, pp, h_)
            check("%s: an exception at write %d (%s): rc 1, REBOOT_NEEDED (an MRS may be out), the way out is ENCL <- 0 and FBCTL back only (no MR written again, no row written back)" % (h_, n_, k_reg_label(W_[n_ - 1][0])),
                  rc == 1 and "REBOOT_NEEDED" in out and "REBOOT_NOT_NEEDED" not in out and seq_of(f) == W_[:n_ - 1] + QE_OFF)
    check("the guard is closed after the MR0 hand failures", K_ACTIVE[0] is None and K_KIND[0] is None)

    # ---- the crows hands k4pb0 and k5pb0 (SCRIPT-SPEC-M5e.md section 3): k3pb0 with CONFIG rows in the enclosure and a GEN check after the check
    L_K4PB0_POST = [(MR2, 0x0020009E), (MR1, 0x00100092), (MR3, 0x003000E7), K0]
    L_K5PB0_ROWS = [(C1, 0x30C44419), (A3E4, 0x00000005), (A254, 0x01B09F4A)]
    L_K5PB0_POST = [(MR2, 0x002000BF), (MR1, 0x00100092), (MR3, 0x003000E7), K0]
    L_K6ALL_ROWS = [(C0, 0x114F9537), (C1, 0x30C44419), (C2, 0x85120A11), (C3, 0x24002729), (C4, 0x46C28068), (A3E4, 0x00000005), (A254, 0x01B09F4A), (A248, 0x0A247444), (A250, 0x0BB80091), (A394, 0x000028C8)]
    CR_HANDS = ("k4pb0", "k5pb0", "k6all")                                # k6all (boot -> the k6 state in one window, all ten rows and the MR group of k5pb0) runs through every crows test of k4pb0 / k5pb0
    CR_ROWS = {"k4pb0": L_K4ROWS, "k5pb0": L_K5PB0_ROWS, "k6all": L_K6ALL_ROWS}
    CR_POST = {"k4pb0": L_K4PB0_POST, "k5pb0": L_K5PB0_POST, "k6all": L_K5PB0_POST}
    CR_PRE = {"k4pb0": (), "k5pb0": ("k4",), "k6all": ()}
    CR_BEFORE = {"k4pb0": S_BOOT, "k5pb0": S_K4, "k6all": S_BOOT}
    CR_AFTER = {"k4pb0": S_K4, "k5pb0": S_K5, "k6all": S_K6}
    CR_GEN = {"k4pb0": GEN_K4_LIT, "k5pb0": GEN_K5_LIT, "k6all": GEN_K6_LIT}
    CR_W = {h_: QE_ON + [QR_OFF, RC, C31ON, PC, C31OFF] + CR_ROWS[h_] + [PC, RC, QR_ON] + CR_POST[h_] + QE_OFF for h_ in CR_HANDS}      # the literal write sequence
    CR_LABELS = {"k4pb0": "C0, C1, C2, C3, C4", "k5pb0": "C1, 9a03e4, 9a0254", "k6all": "C0, C1, C2, C3, C4, 9a03e4, 9a0254, 9a0248, 9a0250, 9a0394"}
    CR_PLAN = {h_: [("encl_on",), ("refr_off",), T1, ("refc",), T1, ("cmd31_on",), ("prech",), ("cmd31_off",), ("crows", tuple(CR_ROWS[h_])), ("prech",), ("refc",), ("refr_on",),
                    ("post", tuple(CR_POST[h_]), "defer"), T1, ("encl_off",), ("check", tuple(CR_ROWS[h_] + CR_POST[h_])), ("gen",)] for h_ in CR_HANDS}
    CR_OPS = ["encl-on", "refr-off", "refc", "cmd31-on", "prech", "cmd31-off", "crows", "prech", "refc", "refr-on", "post", "encl-off", "check", "gen"]
    LP_CROWS = {h_: CR_ROWS[h_] for h_ in CR_HANDS}
    for h_ in ("k0pb", "k3pb0"):                                          # the failure loop below runs over all of K_PHANDS: the tables of the MR0 hands and of the crows hands join those of the first six
        LP_W[h_], LP_GROUP[h_] = M0_W[h_], M0_GROUP[h_]
    for h_ in CR_HANDS:
        LP_W[h_], LP_GROUP[h_], LP_PRE[h_], LP_BEFORE[h_] = CR_W[h_], CR_POST[h_], CR_PRE[h_], CR_BEFORE[h_]
    LP_KIND.update({h_: "pb" for h_ in ("k0pb", "k3pb0") + CR_HANDS})
    check("K_KINDS / k_kind: k4pb0 and k5pb0 are pb; the tables K4PB0_POST, K5PB0_ROWS, K5PB0_POST are the literal ones (K5PB0_ROWS is K5A_SR; the MR1 / MR3 of k4pb0 are K4_MR)",
          all(K_KINDS[h_] == "pb" and k_kind(h_) == "pb" for h_ in CR_HANDS) and K4PB0_POST == tuple(L_K4PB0_POST) and K5PB0_ROWS == tuple(L_K5PB0_ROWS) and K5PB0_POST == tuple(L_K5PB0_POST)
          and K5PB0_ROWS == K5A_SR and K4PB0_POST[1:3] == K4_MR and K5PB0_POST[0] == K5_MR2 and K_PPOST["k4pb0"] == K4PB0_POST and K_PPOST["k5pb0"] == K5PB0_POST)
    check("only k4pb0, k5pb0, kxpb, kyapb, kybpb, kzapb .. kzepb, kwapb, kwbpb, kwcpb, k6pb and k6all have a crows op (and, with kd5pb .. kd7pb, a gen op after a check); the q hands and the old hands have none",
          [h_ for h_ in K_PHANDS if any(o_[0] == "crows" for o_ in k_plan(h_))] == list(CR_HANDS[:2]) + ["kxpb", "kyapb", "kybpb", "kzapb", "kzbpb", "kzcpb", "kzdpb", "kzepb", "kwapb", "kwbpb", "kwcpb", "kvapb", "kvbpb", "kvcpb", "kvdpb", "kvepb", "kvfpb", "kucpb", "k6pb", "k6all"] and not any(o_[0] == "crows" for h_ in list(K_QHANDS) + list(K_HANDS) for o_ in k_plan(h_))
          and [h_ for h_ in K_PHANDS if k_plan(h_)[-2][0] == "check" and k_plan(h_)[-1] == ("gen",)] == list(CR_HANDS[:2]) + ["kxpb", "kyapb", "kybpb", "kzapb", "kzbpb", "kzcpb", "kzdpb", "kzepb", "kwapb", "kwbpb", "kwcpb", "kvapb", "kvbpb", "kvcpb", "kvdpb", "kvepb", "kvfpb", "kucpb", "kd5pb", "kd3pb", "kd6pb", "kd7pb", "k6pb", "k6all"])
    for h_ in CR_HANDS:
        pl_ = k_plan(h_)
        check("k_plan(%s) is the literal op list (the plan of k3pb0, crows between cmd31_off and the second prech, gen after the check)" % h_, pl_ == CR_PLAN[h_] and k_variants(h_) == (h_,))
        check("k_plan(%s) without crows and gen is the plan of k3pb0 with this hand's MR group; the check op names the rows and then the group" % h_,
              [o_ for o_ in pl_ if o_[0] not in ("crows", "gen", "post", "check")] == [o_ for o_ in k_plan("k3pb0") if o_[0] not in ("post", "check")]
              and [o_ for o_ in pl_ if o_[0] == "post"] == [("post", tuple(CR_POST[h_]), "defer")] and [o_ for o_ in pl_ if o_[0] == "check"] == [("check", tuple(CR_ROWS[h_] + CR_POST[h_]))])
        ci_ = [o_[0] for o_ in pl_].index("crows")
        check("%s: the crows op sits between cmd31_off and the second prech, while the auto refresh is off (after refr_off, before refr_on); the MR group is after refr_on" % h_,
              pl_[ci_ - 1] == ("cmd31_off",) and pl_[ci_ + 1] == ("prech",) and [o_[0] for o_ in pl_].index("refr_off") < ci_ < [o_[0] for o_ in pl_].index("refr_on") < [o_[0] for o_ in pl_].index("post"))
        want_ = set(k_pairs("k2pb", CR_BEFORE[h_], Q_V)) | set(CR_POST[h_])
        stp_ = dict(CR_BEFORE[h_])
        for r_, v_ in CR_ROWS[h_]:
            want_ |= {(r_, stp_[r_]), (r_, v_)}
            stp_[r_] = v_
        check("k_pairs(%s) = the pairs of k2pb + the MR group + each CONFIG row with the value written and the value before (the abort path writes it back)" % h_, set(k_pairs(h_, CR_BEFORE[h_], Q_V)) == want_)
        check("k_state_after(%s) is the literal state (k4pb0 from boot = k4, k5pb0 from k4 = k5); without a state given the first accepted one is taken" % h_,
              k_state_after(h_, CR_BEFORE[h_]) == CR_AFTER[h_] and k_state_after(h_) == CR_AFTER[h_])
        want2_ = want_ | {(SELF_REF, 0), (SELF_REF, 1), (ALERT, 0x80000D07), (ALERT, 0x00000D07)}
        cand_c = cand_p | {3, 0x83, 0x00100093, 0x0010008F, 0x003000E0, 0x0020009E, 0x002000BF, 0x00100092, 0x003000E7, 0x144F9537 ^ 1} | {v_ for w_ in CR_W.values() for _, v_ in w_}
        acc_ = set()
        with k_window(k_pairs(h_, CR_BEFORE[h_], Q_V), "pb"):
            for r_ in regs_q:
                for v_ in cand_c:
                    if accepted(r_, v_):
                        acc_.add((r_, v_))
        check("guard brute force inside the %s window (%d candidate values, %d registers): exactly its pairs plus SELF_REF / ALERT (%d); every other value of every register is refused" % (h_, len(cand_c), len(regs_q), len(acc_)),
              acc_ == want2_)
        with k_window(k_pairs(h_, CR_BEFORE[h_], Q_V), "pb"):
            check("%s window: each CONFIG row passes with its value and with the value before (the abort path writes it back), and with no other (xor 1, 0x100, 0x80000000, 0, 0xffffffff)" % h_,
                  all(accepted(r_, v_) and accepted(r_, CR_BEFORE[h_][r_]) and not any(accepted(r_, x_) for x_ in (v_ ^ 1, v_ ^ 0x100, v_ ^ 0x80000000, 0, 0xFFFFFFFF) if x_ != CR_BEFORE[h_][r_])
                      for r_, v_ in CR_ROWS[h_]))
            check("%s window: MR1 passes with 0x00100092 only (0x8f, 0x93 refused), MR3 with 0x003000e7 only (0xe0 refused), MR2 with 0x%08x only (the other of 0x9e / 0xbf refused), MR0 with 3 only"
                  % (h_, dict(CR_POST[h_])[MR2]),
                  accepted(MR1, 0x00100092) and not accepted(MR1, 0x0010008F) and not accepted(MR1, 0x00100093) and accepted(MR3, 0x003000E7) and not accepted(MR3, 0x003000E0)
                  and accepted(MR2, dict(CR_POST[h_])[MR2]) and not accepted(MR2, 0x0020009E ^ 0x002000BF ^ dict(CR_POST[h_])[MR2]) and accepted(0x9A0300, 3) and not accepted(0x9A0300, 0x83))
            gk_ = Guarded(FakeBar0())
            check("%s window: through Guarded.raw_wr too, a CONFIG row with another value and MR1 0x8f are refused" % h_,
                  _refuses(gk_.raw_wr, CR_ROWS[h_][0][0], CR_ROWS[h_][0][1] ^ 1) and _refuses(gk_.raw_wr, MR1, 0x0010008F))
    for w_ in ("k0pb", "k3pb", "k3pb0", "k2pb"):
        with k_window(k_pairs(w_, S_BOOT, Q_V), "pb"):
            check("%s window: no CONFIG row of k4pb0 / k5pb0, MR1 0x92, MR3 0xe7 and MR2 0xbf passes (the pairs are not in this window)" % w_,
                  not any(accepted(r_, v_) for r_, v_ in L_K4ROWS + L_K5PB0_ROWS + [(MR1, 0x00100092), (MR3, 0x003000E7), (MR2, 0x002000BF)]))
    check("outside a window the k4pb0 / k5pb0 values that are in no table of the form layer are refused (CONFIG2 0x85120911, 0x9a03e4, 0x9a0254, MR0 3)",
          K_ACTIVE[0] is None and all(_refuses(check_write, r_, v_) for r_, v_ in ((C2, 0x85120911), (A3E4, 5), (A254, 0x01B09F4A), (0x9A0300, 3))))
    with sd_window():
        check("inside the sd window the CONFIG0 / 2 / 3 values of K4_CTRL are refused (not rows of the sd table), MR0 3 too", all(_refuses(check_write, r_, v_) for r_, v_ in ((C0, 0x144F9537), (C2, 0x85120911), (C3, 0x24002708), (0x9A0300, 3))))
    check("the guard is closed after the crows guard tests", K_ACTIVE[0] is None and K_KIND[0] is None and SD_ACTIVE[0] is False)
    st0_ = dict(S_BOOT)
    k_apply_op(st0_, ("crows", tuple(L_K4ROWS)))
    check("k_apply_op with a crows op puts its rows into the state", st0_ == S_K4R)
    # the happy path
    for h_ in CR_HANDS:
        f, pg, pp = p_world(CR_PRE[h_])
        pp += ".cr"
        rc, out = kstep_run(f, pg, pp, h_)
        W_ = CR_W[h_]
        N_ = len(W_)
        check("%s: rc 0, last line 'STAGE2_STEP kstep-%s OK' (%s)" % (h_, h_, lastline(out)), rc == 0 and lastline(out) == "STAGE2_STEP kstep-%s OK" % h_)
        check("%s: exact write order (%d writes): the CONFIG rows between FBCTL bit 31 off and the second PRECH, the MR group right after refr_on" % (h_, N_), seq_of(f) == W_)
        if seq_of(f) != W_:
            continue
        nr_ = len(CR_ROWS[h_])
        ci_ = W_.index(C31OFF, W_.index(C31ON)) + 1
        gi_ = N_ - 2 - len(CR_POST[h_])
        check("%s: only the two writes of encl_on go through the bar's write, all others (rows, MRs, commands) are posted raw writes" % h_, [k_ for k_, _, _, _ in f.log] == ["wr"] * 2 + ["raw"] * (N_ - 2))
        check("%s: nothing is read between the CONFIG rows; exactly one read of PMC_BOOT_0 follows the last row (before the second PRECH); the first read after the posted MR group starts is REFR's read back (before it)" % h_,
              all(f.log[k_][3] == [] for k_ in range(ci_, ci_ + nr_)) and f.log[ci_ + nr_][3] == [0] and f.log[gi_][3] == [0x9A0210]
              and all(f.log[k_][3] == [] for k_ in range(gi_ + 1, gi_ + len(CR_POST[h_]))))
        i_off, i_on = W_.index(QR_OFF), W_.index(QR_ON)
        win_reads = [r_ for k_ in range(i_off + 1, i_on + 1) for r_ in f.log[k_][3]]
        check("%s: the reads while the auto refresh is off (refr_off .. refr_on) are REFR's read back and PMC_BOOT_0 after the rows: %s" % (h_, win_reads), win_reads == [0x9A0210, 0])
        check("%s: PRECH / REFC are written 2 / 2 times with 1; no write to 0x9a0218; the busy waits are 3 x 1 us (two before the commands, one before encl_off)" % h_,
              [v_ for _, r_, v_, _ in f.log if r_ == 0x9A0314] == [1, 1] and [v_ for _, r_, v_, _ in f.log if r_ == 0x9A0310] == [1, 1] and not any(r_ == 0x9A0218 for _, r_, _, _ in f.log)
              and [s_ for s_, _ in wait_ev] == [1e-6] * 3)
        check("%s: final state = the literal state, MR0 3 (broadcast and 16 unicast copies), SELF_REF 0, ALERT idle, ENCL 0, FBCTL 0x07901800, REFR v" % h_,
              state13(f) == CR_AFTER[h_] and uni13_ok(f, CR_AFTER[h_]) and f.r[0x9A0300] == 3 and all(f.r[unicast(0x9A0300, i_)] == 3 for i_ in range(NFBPA))
              and f.r[SELF_REF] == 0 and f.r[ALERT] == ALERT_IDLE and f.r[0x9A0280] == 0 and f.r[0x9A0200] == 0x07901800 and f.r[0x9A0210] == Q_V)
        check("%s: TIMING0..2_GEN follow: %08x %08x %08x" % ((h_,) + CR_GEN[h_]), (f.r[G0], f.r[G1], f.r[G2]) == CR_GEN[h_])
        by_design_ = ["controller row %06x <- %08x while SELF_REF = 0" % rv_ for rv_ in CR_ROWS[h_]] + ["MR write %06x <- %08x while SELF_REF = 0, ALERT = 0" % rv_ for rv_ in CR_POST[h_]]
        check("%s: violations of the fake's model are those by design (the CONFIG rows are written outside the self-refresh, the MRs with no ALERT: a pb hand has neither): %d" % (h_, len(by_design_)),
              f.violations == by_design_)
        check("%s: the reads after the last write: each row and MR register once read back and once on the broadcast of the agreement (2), each unicast copy once; TIMING*_GEN read" % h_,
              all(f._reads.count(r_) == 2 and all(f._reads.count(unicast(r_, i_)) == 1 for i_ in range(NFBPA)) for r_, _ in CR_ROWS[h_] + CR_POST[h_]) and f._reads.count(G0) >= 1)
        check("%s: signals blocked before the first write and released after the last; SCHED_FIFO on / off around the window; sync once before; no sleep" % h_,
              sig_ev == [("block", 0), ("unblock", N_, "oldmask")] and rt_ev == [("on", 0), ("off", N_)] and sync_ev == [0] and k_sleeps == [])
        pl_ = open(pp).read().splitlines()
        check("%s: the progress file: a, a (enclosure), a (MR0), w, the ops (crows between cmd31-off and the second prech, gen last), one wr line per write, refresh-off, refr, cmd, pll-cfg, result" % h_,
              kletters(pp) == ["a", "a", "a", "w"] + CR_OPS + ["wr"] * N_ + ["refresh-off", "refr", "cmd", "pll-cfg", "result"] and pl_[-1].startswith("KSTEP %s result OK" % h_))
        check("%s: the crows line names %s and says the rows are read back by the check op after the enclosure is closed; the post line names MR2, MR1, MR3, MR0; the check line names the rows and the group" % (h_, CR_LABELS[h_]),
              any(ln_.startswith("KSTEP %s crows crows: %s: posted writes in the enclosure, read back by the check op after the enclosure is closed [+" % (h_, CR_LABELS[h_])) for ln_ in pl_)
              and any(ln_.startswith("KSTEP %s post MR2, MR1, MR3, MR0: posted writes" % h_) for ln_ in pl_)
              and any(ln_.startswith("KSTEP %s check read back and unicast agreement of %s, MR2, MR1, MR3, MR0" % (h_, ", ".join("%06x" % r_ for r_, _ in CR_ROWS[h_]))) for ln_ in pl_)
              and "KSTEP %s a MR0 before: 9a0300=00000003 (unicast same)" % h_ in pl_)
        rl_ = [ln_ for ln_ in pl_ if " refresh-off " in ln_]
        check("%s: the refresh-off line counts 2 reads made while the auto refresh was off (REFR's read back, PMC_BOOT_0 after the rows); SCRIPT-SPEC-M5e.md 3.2 says 3 (the PMC_BOOT_0 read of the post is made after refr_on)" % h_,
              len(rl_) == 1 and re.match(r"^KSTEP %s refresh-off \d+\.\.\d+ us, reads 2( over 31 us)?$" % h_, rl_[0]) is not None)
        check("%s: both flags closed afterwards" % h_, K_ACTIVE[0] is None and K_KIND[0] is None and SD_ACTIVE[0] is False)
    # the chain on one card: k3pb0, k4pb0 (verify k4), k5pb0 (verify k5)
    f, pg, pp = p_world()
    for h_, vstage in (("k3pb0", None), ("k4pb0", "k4"), ("k5pb0", "k5")):
        f.log.clear()
        f._attempts = 0
        rc, out = kstep_run(f, pg, pp, h_)
        check("chain k3pb0 k4pb0 k5pb0 on one card: %s OK" % h_, rc == 0)
        if vstage:
            rc, last = run("verify", vstage, f, env=sd_env(), snap=sp, ndiv=82)
            check("verify %s after %s: OK" % (vstage, h_), rc == 0)
    check("the chain ends in the k5 state, MR0 stays 3", state13(f) == S_K5 and f.r[0x9A0300] == 3)
    # ---- k6all (boot -> the k6 state in one window): the tables against the existing ones, the write order, the end state, the verify, the states it refuses
    KA = "k6all"
    sd_after_ = {r_: a_ for r_, _, a_ in ROWS_SD}
    check("K6ALL_ROWS: the ten CONFIG rows in the literal order, each register once, the values of the sd table (ROWS_SD after column) and of the existing tables (K4_CTRL C4, K5_C1, K5_REST, K6_ROWS)",
          K6ALL_ROWS == tuple(L_K6ALL_ROWS) and [r_ for r_, _ in K6ALL_ROWS] == [C0, C1, C2, C3, C4, A3E4, A254, A248, A250, A394] and len({r_ for r_, _ in K6ALL_ROWS}) == 10
          and dict(K6ALL_ROWS) == {r_: sd_after_[r_] for r_ in SD_CTRL_REGS} == {r_: LIT_SD_AFTER[r_] for r_ in SD_CTRL_REGS}
          and dict(K6_ROWS).items() <= dict(K6ALL_ROWS).items() and K5_C1 in K6ALL_ROWS and all(rv_ in K6ALL_ROWS for rv_ in K5_REST) and (C4, dict(K4_CTRL)[C4]) in K6ALL_ROWS)
    check("K6ALL_POST is K5PB0_POST: MR2 0x002000BF, MR1 0x00100092, MR3 0x003000E7, MR0 3 (the order MR2, MR1, MR3, MR0); K_PPOST / K_P_BEFORE / K_KINDS / K_AFTER_NAME of k6all; k6all is the last of K_PHANDS, once, not an old or q hand",
          K6ALL_POST == K5PB0_POST == tuple(L_K5PB0_POST) and [r_ for r_, _ in K6ALL_POST] == [MR2, MR1, MR3, 0x9A0300] and K_PPOST[KA] == K6ALL_POST and K_P_BEFORE[KA] == ("boot",) and k_before_names(KA) == ("boot",)
          and K_KINDS[KA] == "pb" and k_kind(KA) == "pb" and K_AFTER_NAME[(KA, "boot")] == "k6" and K_PHANDS[-1] == KA and K_PHANDS.count(KA) == 1 and not {KA} & (set(K_HANDS) | set(K_QHANDS)))
    check("k_state_after(k6all) from boot is the k6 state (= the sd state, all 13 registers); k_gen_ok accepts the k6 GEN for it; k_plan(k6all) is the literal plan of k4pb0 with the ten rows and the k5pb0 group",
          k_state_after(KA, S_BOOT) == S_K6 == LIT_SD_AFTER == k_state_named("k6") and k_state_after(KA) == S_K6 and k_gen_ok(S_K6, GEN_K6_LIT)
          and k_plan(KA) == CR_PLAN[KA] and ("crows", tuple(L_K6ALL_ROWS)) in k_plan(KA) and ("check", tuple(L_K6ALL_ROWS + L_K5PB0_POST)) in k_plan(KA))
    f, pg, pp = p_world()
    rc, out = kstep_run(f, pg, pp, KA)
    check("k6all from the boot state: rc 0, STAGE2_STEP kstep-k6all OK", rc == 0 and lastline(out) == "STAGE2_STEP kstep-k6all OK")
    sq_ = seq_of(f)
    mrs_ = [r_ for r_, _ in sq_ if r_ in MRS_OUT]
    check("k6all: the MR order is MR2, MR1, MR3, MR0, all after refr_on and before encl_off; the ten rows are written once each in the order of K6ALL_ROWS, before the second PRECH",
          [r_ for r_, _ in CR_POST[KA]] == [MR2, MR1, MR3, 0x9A0300] and mrs_ == [MR2, MR1, MR3, 0x9A0300] and seq_of(f) == CR_W[KA]
          and sq_[CR_W[KA].index(C31OFF, CR_W[KA].index(C31ON)) + 1:CR_W[KA].index(C31OFF, CR_W[KA].index(C31ON)) + 11] == L_K6ALL_ROWS and max(i_ for i_, (r_, _) in enumerate(sq_) if r_ in (C0, C1, C2, C3, C4, A3E4, A254, A248, A250, A394)) < min(i_ for i_, (r_, _) in enumerate(sq_) if r_ in MRS_OUT))
    check("k6all: the 13 registers at the end (broadcast and 16 unicast) are exactly ROWS_SD after column (the k6 state), TIMING*_GEN as the literal k6 GEN, MR0 3",
          state13(f) == {r_: a_ for r_, _, a_ in LIT_SD} and uni13_ok(f, S_K6) and (f.r[G0], f.r[G1], f.r[G2]) == GEN_K6_LIT and f.r[0x9A0300] == 3)
    rc, last = run("verify", "k6", f, env=sd_env(), snap=sp, ndiv=82)
    check("verify k6 after k6all: OK", rc == 0)
    for vs_ in ("k4", "k5", "k5x", "k6x", "k4r", "kx"):
        rc, last = run("verify", vs_, f, env=sd_env(), snap=sp, ndiv=82)
        check("verify %s on the k6all card is FAIL" % vs_, rc == 1)
    for pre_ in (("k4",), ("k4", "k5"), ("k4", "k5", "k6"), ("k4r",)):
        f, pg, pp = p_world(pre_)
        rc, out = kstep_run(f, pg, pp, KA)
        check("k6all after %s is refused (the state is not boot): rc 12, nothing written" % "+".join(pre_), rc == 12 and k_untouched(f) and "nothing written" in lastline(out))
    f, pg, pp = p_world()
    rc, out = kstep_run(f, pg, pp, KA)
    rc2, out2 = kstep_run(f, pg, pp, KA)
    check("k6all twice: the second run (state k6) is refused, rc 12", rc == 0 and rc2 == 12)
    # the dry run
    f, pg, pp = p_world()
    buf_dry = io.StringIO()
    cur[0] = f
    ctx_dry = Ctx(sd_env(), lambda w: f, sp, True, ndiv=82, progress=pp, pg_bar=lambda: pg, envcheck=mk_envcheck(sd_env()))
    with contextlib.redirect_stdout(buf_dry):
        rc = execute("kstep", "k4pb0", ctx_dry)
    check("kstep k4pb0 --dry-run: rc 0, nothing written; the crows op names its 5 rows, the post op MR2 MR1 MR3 MR0 with their values, and the gen op is there",
          rc == 0 and not f.log and "(dry run) crows" + "".join(" %06x<-%08x" % rv_ for rv_ in L_K4ROWS) in buf_dry.getvalue()
          and "(dry run) post 9a0334<-0020009e 9a0330<-00100092 9a0338<-003000e7 9a0300<-00000003" in buf_dry.getvalue() and "(dry run) gen" in buf_dry.getvalue())
    # the step-a checks: the state before, MR0
    for h_, pre_ in (("k4pb0", ("k4",)), ("k4pb0", ("k4r",)), ("k5pb0", ()), ("k5pb0", ("k4r",)), ("k5pb0", ("k4", "k5")), ("k6all", ("k4",)), ("k6all", ("k4r",)), ("k6all", ("k4", "k5")), ("k6all", ("k4", "k5", "k6"))):
        f, pg, pp = p_world(pre_)
        rc, out = kstep_run(f, pg, pp, h_)
        check("%s after %s is refused (precondition 12: it accepts before %s), nothing written" % (h_, pre_[-1] if pre_ else "boot", K_P_BEFORE[h_]), rc == 12 and k_untouched(f) and "nothing written" in lastline(out))
    for h_ in CR_HANDS:
        for what_, edit_ in (("one unicast copy 2", lambda f_: f_.r.__setitem__(unicast(0x9A0300, 5), 2)), ("the broadcast 2 (the copies 3)", lambda f_: f_.r.__setitem__(0x9A0300, 2)),
                             ("the broadcast and the copies 0", lambda f_: poke(f_, 0x9A0300, 0)), ("the broadcast and the copies 0x83", lambda f_: poke(f_, 0x9A0300, 0x83))):
            f, pg, pp = p_world(CR_PRE[h_])
            edit_(f)
            rc, out = kstep_run(f, pg, pp, h_)
            check("%s with MR0 %s: refused before the window, rc 12, nothing written, the line says MR0 before: ..." % (h_, what_),
                  rc == 12 and k_untouched(f) and "nothing written" in lastline(out) and "MR0 before: 9a0300=" in out and "FAIL precondition" in lastline(out))
    # failures at the CONFIG rows: before the first MR, so the rows go back (reverse order), the refresh and the enclosure are closed, no MR was written: REBOOT_NOT_NEEDED
    for h_ in CR_HANDS:
        W_ = CR_W[h_]
        nr_ = len(CR_ROWS[h_])
        ci_ = W_.index(C31OFF, W_.index(C31ON)) + 1
        for kind_ in ("fail_writes", "fail_exit"):
            for j_ in range(nr_):
                n_ = ci_ + j_ + 1
                f, pg, pp = p_world(CR_PRE[h_])
                setattr(f, kind_, {n_})
                rc, out = kstep_run(f, pg, pp, h_)
                back_ = [(r_, CR_BEFORE[h_][r_]) for r_, _ in reversed(CR_ROWS[h_][:j_ + 1])]
                check("%s: %s at CONFIG row %d (write #%d): rc 1, REBOOT_NOT_NEEDED; no MR written; the way out is REFR <- v, the rows back in reverse order %s, ENCL <- 0, FBCTL back; the 13 registers are as before"
                      % (h_, kind_, j_ + 1, n_, [r_ for r_, _ in back_]),
                      rc == 1 and "REBOOT_NOT_NEEDED" in out and seq_of(f) == W_[:n_ - 1] + [QR_ON] + back_ + QE_OFF and not any(r_ in MRS_OUT for r_, _ in seq_of(f))
                      and state13(f) == CR_BEFORE[h_] and f.r[0x9A0210] == Q_V and f.r[0x9A0280] == 0 and f.r[0x9A0200] == 0x07901800)

    class FailAfterRows(FakeBar0):
        """The first read of PMC_BOOT_0 once `n_logged` writes are logged raises `exc` (the read after the last CONFIG row)."""
        n_logged = 10 ** 9
        exc = RuntimeError
        fired = False

        def _rd(self, reg, bus_check):
            if reg == 0 and len(self.log) >= self.n_logged and not self.fired:
                self.fired = True
                self.fail_w = len(self.log)
                raise self.exc("injected PMC_BOOT_0 failure after the CONFIG rows")
            return FakeBar0._rd(self, reg, bus_check)
    for h_ in CR_HANDS:
        W_ = CR_W[h_]
        ci_ = W_.index(C31OFF, W_.index(C31ON)) + 1
        for exc_ in (RuntimeError, SystemExit):
            f, pg, pp = p_world(CR_PRE[h_])
            f.__class__ = FailAfterRows
            f.n_logged, f.exc = ci_ + len(CR_ROWS[h_]), exc_
            rc, out = kstep_run(f, pg, pp, h_)
            back_ = [(r_, CR_BEFORE[h_][r_]) for r_, _ in reversed(CR_ROWS[h_])]
            check("%s: the PMC_BOOT_0 read after the CONFIG rows raises %s: rc 1, REBOOT_NOT_NEEDED, all rows back in reverse order, no MR written" % (h_, exc_.__name__),
                  f.fired and rc == 1 and "REBOOT_NOT_NEEDED" in out and seq_of(f) == W_[:ci_ + len(CR_ROWS[h_])] + [QR_ON] + back_ + QE_OFF and state13(f) == CR_BEFORE[h_]
                  and not any(r_ in MRS_OUT for r_, _ in seq_of(f)))
    # failures at the MR group: an MRS may be out (REBOOT_NEEDED), the CONFIG rows are not written back, no MR again
    for h_ in CR_HANDS:
        W_ = CR_W[h_]
        gi_ = len(W_) - 2 - len(CR_POST[h_])
        for n_ in range(gi_ + 1, gi_ + len(CR_POST[h_]) + 1):
            f, pg, pp = p_world(CR_PRE[h_])
            f.fail_writes = {n_}
            rc, out = kstep_run(f, pg, pp, h_)
            check("%s: an exception at MR write #%d (%s): rc 1, REBOOT_NEEDED; the way out is ENCL <- 0 and FBCTL back only (no CONFIG row written back, no MR written again); the rows stay"
                  % (h_, n_, k_reg_label(W_[n_ - 1][0])),
                  rc == 1 and "REBOOT_NEEDED" in out and "REBOOT_NOT_NEEDED" not in out and seq_of(f) == W_[:n_ - 1] + QE_OFF and all(f.r[r_] == v_ for r_, v_ in CR_ROWS[h_]))
    # the check op: a row or an MR that reads other than written, a unicast copy that differs (the write is posted: only the check sees it) -> REBOOT_NEEDED, nothing written afterwards
    for h_ in CR_HANDS:
        for r_, v_ in CR_ROWS[h_] + CR_POST[h_]:
            f, pg, pp = p_world(CR_PRE[h_])
            f.wmask = dict(f.wmask)
            f.wmask[r_] = 0xFFFFFFFF ^ (v_ & -v_)                      # the lowest set bit of the value does not exist: it reads back different
            rc, out = kstep_run(f, pg, pp, h_)
            check("%s: %s reads back %08x instead of %08x: the check op fails (STEP_FAIL ... check ... REBOOT_NEEDED), rc 1, no write after the window"
                  % (h_, k_reg_label(r_), f.r[r_], v_), rc == 1 and re.search(r"^STEP_FAIL kstep-%s check: .* REBOOT_NEEDED$" % h_, out, re.M) and seq_of(f) == CR_W[h_])
            if v_ != CR_BEFORE[h_].get(r_) and r_ != 0x9A0300:
                f, pg, pp = p_world(CR_PRE[h_])
                f.skip_uni_regs = {r_}
                rc, out = kstep_run(f, pg, pp, h_)
                check("%s: the 16 unicast copies of %s do not follow the write: the check op fails (the agreement), REBOOT_NEEDED, rc 1" % (h_, k_reg_label(r_)),
                      rc == 1 and re.search(r"^STEP_FAIL kstep-%s check: .* REBOOT_NEEDED$" % h_, out, re.M) and seq_of(f) == CR_W[h_])
    # gen: TIMING0..2_GEN do not follow the CONFIG rows (read after the check, the window is closed) -> REBOOT_NEEDED, nothing repeated
    for h_ in CR_HANDS:
        f, pg, pp = p_world(CR_PRE[h_])
        f.freeze_gen = True
        rc, out = kstep_run(f, pg, pp, h_)
        check("%s: TIMING0..2_GEN do not follow the rows: STEP_FAIL ... gen: GenMismatch ... REBOOT_NEEDED, rc 1, nothing written after the window, the rows stay" % h_,
              rc == 1 and re.search(r"^STEP_FAIL kstep-%s gen: GenMismatch: .* REBOOT_NEEDED$" % h_, out, re.M) and seq_of(f) == CR_W[h_] and state13(f) == CR_AFTER[h_])
    check("the guard is closed after the crows hand failures", K_ACTIVE[0] is None and K_KIND[0] is None)

    # ---- the k6pb hand (SCRIPT-SPEC-K6pb.md section 3): the six CONFIG rows of K6 in the enclosure, no MR group; the expected values are literals written here, not read from the tables under test
    L_K6ROWS = [(C0, 0x114F9537), (C2, 0x85120A11), (C3, 0x24002729), (0x9A0248, 0x0A247444), (0x9A0250, 0x0BB80091), (0x9A0394, 0x000028C8)]
    K6H = "k6pb"
    K6_PRE, K6_BEFORE = ("k4", "k5"), S_K5
    K6_W = QE_ON + [QR_OFF, RC, C31ON, PC, C31OFF] + L_K6ROWS + [PC, RC, QR_ON] + QE_OFF            # the literal write sequence: no MR word in it
    K6_PLAN = [("encl_on",), ("refr_off",), T1, ("refc",), T1, ("cmd31_on",), ("prech",), ("cmd31_off",), ("crows", tuple(L_K6ROWS)), ("prech",), ("refc",), ("refr_on",), T1, ("encl_off",),
               ("check", tuple(L_K6ROWS)), ("gen",)]
    K6_OPS = ["encl-on", "refr-off", "refc", "cmd31-on", "prech", "cmd31-off", "crows", "prech", "refc", "refr-on", "encl-off", "check", "gen"]
    LP_W[K6H], LP_PRE[K6H], LP_BEFORE[K6H], LP_CROWS[K6H], LP_KIND[K6H] = K6_W, K6_PRE, K6_BEFORE, tuple(L_K6ROWS), "pb"                 # the failure loop below runs over all of K_PHANDS
    K6_ALL_MR = (MR1, MR2, MR3, 0x9A0300)
    check("K6PB_ROWS is the literal six rows of the K6 column and K6_ROWS (nothing new); K_PPOST['k6pb'] is empty; K_P_BEFORE['k6pb'] is ('k5',); k6pb is a pb hand and the last of K_PHANDS but k6all",
          K6PB_ROWS == tuple(L_K6ROWS) == K6_ROWS and K_PPOST[K6H] == () and K_P_BEFORE[K6H] == ("k5",) and k_before_names(K6H) == ("k5",) and K_KINDS[K6H] == "pb" and k_kind(K6H) == "pb"
          and K_PHANDS[-2:] == (K6H, "k6all") and K_PHANDS.count(K6H) == 1 and not {K6H} & (set(K_HANDS) | set(K_QHANDS)))
    pl6_ = k_plan(K6H)
    check("k_plan(k6pb) is the literal op list (the plan of k4pb0 without the MR group: crows of the six rows, check of the six rows only, gen last)", pl6_ == K6_PLAN and k_variants(K6H) == (K6H,))
    check("k_plan(k6pb) without crows / check / gen is the plan of k2pb; the plan of k4pb0 without post / crows / check / gen is the same",
          [o_ for o_ in pl6_ if o_[0] not in ("crows", "check", "gen")] == k_plan("k2pb") == [o_ for o_ in k_plan("k4pb0") if o_[0] not in ("crows", "check", "gen", "post")]
          and not any(o_[0] == "post" for o_ in pl6_))
    ci6_ = [o_[0] for o_ in pl6_].index("crows")
    check("k6pb: crows sits between cmd31_off and the second prech, while the auto refresh is off; check is after encl_off and gen is the last op; no MR word in any op",
          pl6_[ci6_ - 1] == ("cmd31_off",) and pl6_[ci6_ + 1] == ("prech",) and [o_[0] for o_ in pl6_].index("refr_off") < ci6_ < [o_[0] for o_ in pl6_].index("refr_on")
          and [o_[0] for o_ in pl6_].index("encl_off") < [o_[0] for o_ in pl6_].index("check") and pl6_[-1] == ("gen",)
          and not any(r_ in MRS_OUT for o_ in pl6_ if o_[0] in ("crows", "check", "post") for r_, _ in o_[1]))
    want6_ = set(k_pairs("k2pb", K6_BEFORE, Q_V))
    st6_ = dict(K6_BEFORE)
    for r_, v_ in L_K6ROWS:
        want6_ |= {(r_, st6_[r_]), (r_, v_)}
        st6_[r_] = v_
    check("k_pairs(k6pb, k5) = the pairs of k2pb + each of the six rows with the value written and the value before (the k5 state); no MR word, no other value",
          set(k_pairs(K6H, K6_BEFORE, Q_V)) == want6_ and not any(r_ in K6_ALL_MR for r_, _ in want6_)
          and {(r_, v_) for r_, v_ in want6_ if r_ in dict(L_K6ROWS)} == {(C0, 0x114F9537), (C0, 0x144F9537), (C2, 0x85120A11), (C2, 0x85120911), (C3, 0x24002729), (C3, 0x24002708), (A248, 0x0A247444), (A248, 0x0A1E7444),
                                                                              (A250, 0x0BB80091), (A250, 0x0BB80081), (A394, 0x000028C8), (A394, 0x00002098)})
    check("k_state_after(k6pb, k5) is the k6 state (13 registers = LIT_SD_AFTER = S_K6); without a state given the first accepted one (k5) is taken; from the other known states it is also computed from the plan",
          k_state_after(K6H, S_K5) == S_K6 == LIT_SD_AFTER and k_state_after(K6H) == S_K6 and k_state_named("k6") == S_K6 and len(k_state_after(K6H)) == 13 and K_AFTER_NAME[(K6H, "k5")] == "k6")
    cand_6 = cand_p | {3, 0x83, 0x92, 0x00100092, 0xBF, 0x002000BF, 0xE7, 0x003000E7, 0x0010008F, 0x003000E0, 0x0020009E} | {v_ for _, v_ in K6_W} | {S_K6[r_] for r_ in S_K6} | {v_ ^ 1 for _, v_ in L_K6ROWS}
    want62_ = want6_ | {(SELF_REF, 0), (SELF_REF, 1), (ALERT, 0x80000D07), (ALERT, 0x00000D07)}
    acc6_ = set()
    with k_window(k_pairs(K6H, K6_BEFORE, Q_V), "pb"):
        for r_ in regs_q:
            for v_ in cand_6:
                if accepted(r_, v_):
                    acc6_.add((r_, v_))
    check("guard brute force inside the k6pb window (%d candidate values, %d registers): exactly its pairs plus SELF_REF / ALERT (%d); every other value of every register is refused" % (len(cand_6), len(regs_q), len(acc6_)),
          acc6_ == want62_)
    with k_window(k_pairs(K6H, K6_BEFORE, Q_V), "pb"):
        check("k6pb window: MR0 3, MR1 0x92, MR2 0xbf, MR3 0xe7 and every other value of MR0..MR3 are refused (no MR word in this window)",
              not any(accepted(r_, v_) for r_ in K6_ALL_MR for v_ in cand_6 | {0, 3, 0x83, 0x92, 0xBF, 0xE7}))
        check("k6pb window: each of the six rows passes with its value and with the value before, and with no other (xor 1, 0x100, 0x80000000, 0, 0xffffffff); the K6 RP row (CONFIG0) passes 0x114f9537 only",
              all(accepted(r_, v_) and accepted(r_, K6_BEFORE[r_] if r_ in K6_BEFORE else S_BOOT[r_])
                  and not any(accepted(r_, x_) for x_ in (v_ ^ 1, v_ ^ 0x100, v_ ^ 0x80000000, 0, 0xFFFFFFFF) if x_ != (K6_BEFORE.get(r_, S_BOOT.get(r_)))) for r_, v_ in L_K6ROWS)
              and accepted(C0, 0x114F9537) and not accepted(C0, 0x124F9537) and not accepted(C0, 0x104F9537) and not accepted(C0, 0x134F9537))
        gk6_ = Guarded(FakeBar0())
        check("k6pb window: through Guarded.raw_wr too, a CONFIG0 row with another value and MR1 0x92 are refused", _refuses(gk6_.raw_wr, C0, 0x124F9537) and _refuses(gk6_.raw_wr, MR1, 0x00100092))
    for w_, wb_ in (("k4pb0", S_BOOT), ("k5pb0", S_K4), ("k3pb0", S_BOOT), ("k0pb", S_BOOT), ("k3pb", S_BOOT), ("k2pb", S_K5)):
        with k_window(k_pairs(w_, wb_, Q_V), "pb"):
            check("%s window: no value of the K6 rows passes (CONFIG0 0x114f9537, CONFIG2 0x85120a11, CONFIG3 0x24002729, 0x9a0248, 0x9a0250, 0x9a0394 are not pairs of this window)" % w_,
                  not any(accepted(r_, v_) for r_, v_ in L_K6ROWS))
    check("outside a window and inside the sd window the rules are as before: the K6 values of 0x9a0248 / 0x9a0250 / 0x9a0394 are refused outside, and inside the sd window CONFIG0 0x144f9537 is refused",
          K_ACTIVE[0] is None and all(_refuses(check_write, r_, v_) for r_, v_ in L_K6ROWS[3:]))
    with sd_window():
        check("inside the sd window the K6 rows pass (they are the sd table's values) and MR0 3 is refused", all(not _refuses(check_write, r_, v_) for r_, v_ in L_K6ROWS) and _refuses(check_write, 0x9A0300, 3))
    check("the guard is closed after the k6pb guard tests", K_ACTIVE[0] is None and K_KIND[0] is None and SD_ACTIVE[0] is False)
    st0_ = dict(S_K5)
    k_apply_op(st0_, ("crows", tuple(L_K6ROWS)))
    check("k_apply_op with the K6 crows op puts the six rows into the k5 state: the k6 state", st0_ == S_K6)
    # the happy path
    f, pg, pp = p_world(K6_PRE)
    pp += ".k6"
    rc, out = kstep_run(f, pg, pp, K6H)
    N6_ = len(K6_W)
    check("k6pb: rc 0, last line 'STAGE2_STEP kstep-k6pb OK' (%s)" % lastline(out), rc == 0 and lastline(out) == "STAGE2_STEP kstep-k6pb OK")
    check("k6pb: exact write order (%d writes): the six rows between FBCTL bit 31 off and the second PRECH; no MR word is written" % N6_, seq_of(f) == K6_W and not any(r_ in K6_ALL_MR for r_, _ in seq_of(f)))
    ci6_ = K6_W.index(C31OFF, K6_W.index(C31ON)) + 1
    check("k6pb: only the two writes of encl_on go through the bar's write, all others (rows, commands) are posted raw writes", [k_ for k_, _, _, _ in f.log] == ["wr"] * 2 + ["raw"] * (N6_ - 2))
    check("k6pb: nothing is read between the six rows; exactly one read of PMC_BOOT_0 follows the last row (before the second PRECH)",
          all(f.log[k_][3] == [] for k_ in range(ci6_, ci6_ + 6)) and f.log[ci6_ + 6][3] == [0])
    i_off6, i_on6 = K6_W.index(QR_OFF), K6_W.index(QR_ON)
    win6_ = [r_ for k_ in range(i_off6 + 1, i_on6 + 1) for r_ in f.log[k_][3]]
    check("k6pb: the reads while the auto refresh is off (refr_off .. refr_on) are REFR's read back and PMC_BOOT_0 after the rows: %s" % win6_, win6_ == [0x9A0210, 0])
    check("k6pb: PRECH / REFC are written 2 / 2 times with 1; no write to 0x9a0218; the busy waits are 3 x 1 us",
          [v_ for _, r_, v_, _ in f.log if r_ == 0x9A0314] == [1, 1] and [v_ for _, r_, v_, _ in f.log if r_ == 0x9A0310] == [1, 1] and not any(r_ == 0x9A0218 for _, r_, _, _ in f.log)
          and [s_ for s_, _ in wait_ev] == [1e-6] * 3)
    check("k6pb: final state = the k6 state (13 registers = PG500's column 8, broadcast and 16 unicast copies), MR0 3 and MR1..3 as in k5, SELF_REF 0, ALERT idle, ENCL 0, FBCTL 0x07901800, REFR v",
          state13(f) == S_K6 == LIT_SD_AFTER and uni13_ok(f, S_K6) and f.r[0x9A0300] == 3 and f.r[SELF_REF] == 0 and f.r[ALERT] == ALERT_IDLE and f.r[0x9A0280] == 0 and f.r[0x9A0200] == 0x07901800
          and f.r[0x9A0210] == Q_V and (f.r[MR1], f.r[MR2], f.r[MR3]) == (0x00100092, 0x002000BF, 0x003000E7))
    check("k6pb: TIMING0..2_GEN follow: %08x %08x %08x" % GEN_K6_LIT, (f.r[G0], f.r[G1], f.r[G2]) == GEN_K6_LIT)
    check("k6pb: violations of the fake's model are those by design (the six CONFIG rows are written outside the self-refresh: a pb hand has none): %d" % 6,
          f.violations == ["controller row %06x <- %08x while SELF_REF = 0" % rv_ for rv_ in L_K6ROWS])
    check("k6pb: the reads after the last write: each of the six registers once read back and once on the broadcast of the agreement (2), each unicast copy once; TIMING*_GEN read",
          all(f._reads.count(r_) == 2 and all(f._reads.count(unicast(r_, i_)) == 1 for i_ in range(NFBPA)) for r_, _ in L_K6ROWS) and f._reads.count(G0) >= 1)
    check("k6pb: signals blocked before the first write and released after the last; SCHED_FIFO on / off around the window; sync once before; no sleep",
          sig_ev == [("block", 0), ("unblock", N6_, "oldmask")] and rt_ev == [("on", 0), ("off", N6_)] and sync_ev == [0] and k_sleeps == [])
    pl6f_ = open(pp).read().splitlines()
    check("k6pb: the progress file: a, a (enclosure), w, the ops (crows between cmd31-off and the second prech, check, gen last), one wr line per write, refresh-off, refr, cmd, pll-cfg, result; no MR0 line",
          kletters(pp) == ["a", "a", "w"] + K6_OPS + ["wr"] * N6_ + ["refresh-off", "refr", "cmd", "pll-cfg", "result"] and pl6f_[-1].startswith("KSTEP k6pb result OK") and not any("MR0 before" in ln_ for ln_ in pl6f_))
    check("k6pb: the crows line names C0, C2, C3, 9a0248, 9a0250, 9a0394 and says the rows are read back by the check op; the check line names the six rows; there is no post line",
          any(ln_.startswith("KSTEP k6pb crows crows: C0, C2, C3, 9a0248, 9a0250, 9a0394: posted writes in the enclosure, read back by the check op after the enclosure is closed [+") for ln_ in pl6f_)
          and any(ln_.startswith("KSTEP k6pb check read back and unicast agreement of 9a0290, 9a0298, 9a029c, 9a0248, 9a0250, 9a0394") for ln_ in pl6f_) and not any(" post " in ln_ for ln_ in pl6f_))
    rl6_ = [ln_ for ln_ in pl6f_ if " refresh-off " in ln_]
    check("k6pb: the refresh-off line counts 2 reads made while the auto refresh was off (REFR's read back, PMC_BOOT_0 after the rows)",
          len(rl6_) == 1 and re.match(r"^KSTEP k6pb refresh-off \d+\.\.\d+ us, reads 2( over 31 us)?$", rl6_[0]) is not None)
    check("k6pb: both flags closed afterwards", K_ACTIVE[0] is None and K_KIND[0] is None and SD_ACTIVE[0] is False)
    # the chain on one card: k4pb0 (verify k4), k5pb0 (verify k5), k6pb (verify k6): the names of the tool's verify and the states after the hands
    f, pg, pp = p_world()
    for h_, vstage in (("k4pb0", "k4"), ("k5pb0", "k5"), ("k6pb", "k6")):
        f.log.clear()
        f._attempts = 0
        rc, out = kstep_run(f, pg, pp, h_)
        check("chain k4pb0 k5pb0 k6pb on one card: %s OK" % h_, rc == 0)
        rc, last = run("verify", vstage, f, env=sd_env(), snap=sp, ndiv=82)
        check("verify %s after %s: OK (the state after %s is %s)" % (vstage, h_, h_, vstage), rc == 0)
    check("the chain ends in the k6 state (sd): the 13 registers are PG500's column 8, MR0 stays 3", state13(f) == S_K6 and f.r[0x9A0300] == 3)
    # the dry run
    f, pg, pp = p_world(K6_PRE)
    buf_dry = io.StringIO()
    cur[0] = f
    ctx_dry = Ctx(sd_env(), lambda w: f, sp, True, ndiv=82, progress=pp, pg_bar=lambda: pg, envcheck=mk_envcheck(sd_env()))
    with contextlib.redirect_stdout(buf_dry):
        rc = execute("kstep", K6H, ctx_dry)
    check("kstep k6pb --dry-run: rc 0, nothing written; the crows op names its six rows with their values, there is no post op, the gen op is there",
          rc == 0 and not f.log and "(dry run) crows" + "".join(" %06x<-%08x" % rv_ for rv_ in L_K6ROWS) in buf_dry.getvalue() and "(dry run) post" not in buf_dry.getvalue() and "(dry run) gen" in buf_dry.getvalue())
    # the step-a check: the state before
    for pre_ in ((), ("k4",), ("k4r",), ("k4", "k5x"), ("k4", "k5", "k6")):
        f, pg, pp = p_world(pre_)
        rc, out = kstep_run(f, pg, pp, K6H)
        check("k6pb after %s is refused (precondition 12: it accepts before ('k5',)), nothing written" % (pre_[-1] if pre_ else "boot"), rc == 12 and k_untouched(f) and "nothing written" in lastline(out))
    # failures: no MR is written, so every failure up to the check goes through the way out of k_abort (the rows back in reverse order, the refresh and the enclosure closed): REBOOT_NOT_NEEDED
    for kind_ in ("fail_writes", "fail_exit"):
        for j_ in range(6):
            n_ = ci6_ + j_ + 1
            f, pg, pp = p_world(K6_PRE)
            setattr(f, kind_, {n_})
            rc, out = kstep_run(f, pg, pp, K6H)
            back_ = [(r_, S_K5[r_]) for r_, _ in reversed(L_K6ROWS[:j_ + 1])]
            check("k6pb: %s at CONFIG row %d (write #%d): rc 1, REBOOT_NOT_NEEDED (k_abort, not k_finish_after_mr); the way out is REFR <- v, the rows back in reverse order %s, ENCL <- 0, FBCTL back; the 13 registers are the k5 state"
                  % (kind_, j_ + 1, n_, ["%06x" % r_ for r_, _ in back_]),
                  rc == 1 and "REBOOT_NOT_NEEDED" in out and "AFTER-MR" not in out and seq_of(f) == K6_W[:n_ - 1] + [QR_ON] + back_ + QE_OFF and not any(r_ in K6_ALL_MR for r_, _ in seq_of(f))
                  and state13(f) == S_K5 and f.r[0x9A0210] == Q_V and f.r[0x9A0280] == 0 and f.r[0x9A0200] == 0x07901800 and f.r[SELF_REF] == 0 and f.r[ALERT] == ALERT_IDLE)
    for exc_ in (RuntimeError, SystemExit):
        f, pg, pp = p_world(K6_PRE)
        f.__class__ = FailAfterRows
        f.n_logged, f.exc = ci6_ + 6, exc_
        rc, out = kstep_run(f, pg, pp, K6H)
        back_ = [(r_, S_K5[r_]) for r_, _ in reversed(L_K6ROWS)]
        check("k6pb: the PMC_BOOT_0 read after the six rows raises %s: rc 1, REBOOT_NOT_NEEDED, all six rows back in reverse order, no MR written" % exc_.__name__,
              f.fired and rc == 1 and "REBOOT_NOT_NEEDED" in out and seq_of(f) == K6_W[:ci6_ + 6] + [QR_ON] + back_ + QE_OFF and state13(f) == S_K5 and not any(r_ in K6_ALL_MR for r_, _ in seq_of(f)))
    # the check op: a row that reads other than written (the highest bit the row gains over the k5 state does not exist), a unicast copy that differs -> no MR, the rows go back (k_abort), REBOOT_NOT_NEEDED
    for r_, v_ in L_K6ROWS:
        f, pg, pp = p_world(K6_PRE)
        gained_ = v_ & ~S_K5[r_]
        f.wmask = dict(f.wmask)
        f.wmask[r_] = 0xFFFFFFFF ^ (1 << (gained_.bit_length() - 1))
        rc, out = kstep_run(f, pg, pp, K6H)
        back_ = [(rr_, S_K5[rr_]) for rr_, _ in reversed(L_K6ROWS)]
        check("k6pb: %s reads back different from what was written (a bit it gains does not exist): STEP_FAIL check, rc 1, no MR written, the rows go back in reverse order, REBOOT_NOT_NEEDED"
              % k_reg_label(r_), rc == 1 and re.search(r"^STEP_FAIL kstep-k6pb check: .* REBOOT_NOT_NEEDED$", out, re.M) and seq_of(f) == K6_W + back_ and state13(f) == S_K5)
        f, pg, pp = p_world(K6_PRE)
        f.skip_uni_regs = {r_}
        rc, out = kstep_run(f, pg, pp, K6H)
        check("k6pb: the 16 unicast copies of %s do not follow the write: the check op fails (the agreement), rc 1, no MR written, REBOOT_NOT_NEEDED (the rows go back on the broadcast; the copies never moved)" % k_reg_label(r_),
              rc == 1 and re.search(r"^STEP_FAIL kstep-k6pb check: .* REBOOT_NOT_NEEDED$", out, re.M) and seq_of(f)[:N6_] == K6_W and not any(rr_ in K6_ALL_MR for rr_, _ in seq_of(f)))
    # gen: TIMING0..2_GEN do not follow the rows (read after the check, the check has passed: nothing is written back) -> REBOOT_NEEDED
    f, pg, pp = p_world(K6_PRE)
    f.freeze_gen = True
    rc, out = kstep_run(f, pg, pp, K6H)
    check("k6pb: TIMING0..2_GEN do not follow the rows: STEP_FAIL ... gen: GenMismatch ... REBOOT_NEEDED, rc 1, nothing written after the window, the rows stay (the k6 state)",
          rc == 1 and re.search(r"^STEP_FAIL kstep-k6pb gen: GenMismatch: .* REBOOT_NEEDED$", out, re.M) and seq_of(f) == K6_W and state13(f) == S_K6)
    check("the guard is closed after the k6pb failures", K_ACTIVE[0] is None and K_KIND[0] is None)

    # ---- the kxpb hand (SCRIPT-SPEC-KX.md section 3): k4 plus the six CONFIG rows of K6 in the enclosure, no MR group, CL 21 / WL 7 stay; the expected values are literals written here
    KXH = "kxpb"
    KX_PRE, KX_BEFORE = ("k4",), S_K4
    KX_W = QE_ON + [QR_OFF, RC, C31ON, PC, C31OFF] + L_K6ROWS + [PC, RC, QR_ON] + QE_OFF            # the literal write sequence: the same as k6pb's, no MR word in it
    KX_ALL_MR = (MR1, MR2, MR3, 0x9A0300)
    LP_W[KXH], LP_PRE[KXH], LP_BEFORE[KXH], LP_CROWS[KXH], LP_KIND[KXH] = KX_W, KX_PRE, KX_BEFORE, tuple(L_K6ROWS), "pb"                 # the failure loop below runs over all of K_PHANDS
    check("KXPB_ROWS is the literal six rows of the K6 column and K6_ROWS (same values, same order); K_PPOST['kxpb'] is empty; K_P_BEFORE['kxpb'] is ('k4',); kxpb is a pb hand, in K_PHANDS once and twenty-two places before k6pb (kyapb, kybpb, kzapb .. kzepb, kwapb, kwbpb, kwcpb, kvapb .. kvfpb, kucpb, kd5pb, kd3pb, kd6pb, kd7pb between)",
          KXPB_ROWS == tuple(L_K6ROWS) == K6_ROWS and K_PPOST[KXH] == () and K_P_BEFORE[KXH] == ("k4",) and k_before_names(KXH) == ("k4",) and K_KINDS[KXH] == "pb" and k_kind(KXH) == "pb"
          and K_PHANDS.count(KXH) == 1 and K_PHANDS.index(KXH) == K_PHANDS.index("k6pb") - 22 and not {KXH} & (set(K_HANDS) | set(K_QHANDS)) and KXH not in {h_[0] for h_ in K_AFTER_NAME}
          and "kx" in K_STATE_NAMES and "kx" in K_VERIFY_STAGES)
    plx_ = k_plan(KXH)
    check("k_plan(kxpb) is the plan of k6pb (the literal op list with the six rows); k_variants is (kxpb,)", plx_ == K6_PLAN == k_plan("k6pb") and k_variants(KXH) == (KXH,))
    wantx_ = set(k_pairs("k2pb", KX_BEFORE, Q_V))
    stx_ = dict(KX_BEFORE)
    for r_, v_ in L_K6ROWS:
        wantx_ |= {(r_, stx_[r_]), (r_, v_)}
        stx_[r_] = v_
    check("k_pairs(kxpb, k4) = the pairs of k2pb + each of the six rows with the value written and the value before (the k4 state); no MR word, no CONFIG1, no 0x9a03e4 / 0x9a0254, no other value",
          set(k_pairs(KXH, KX_BEFORE, Q_V)) == wantx_ and set(k_pairs(KXH, None, Q_V)) == wantx_ and not any(r_ in KX_ALL_MR + (C1, 0x9A03E4, 0x9A0254) for r_, _ in wantx_)
          and {(r_, v_) for r_, v_ in wantx_ if r_ in dict(L_K6ROWS)} == {(C0, 0x114F9537), (C0, 0x144F9537), (C2, 0x85120A11), (C2, 0x85120911), (C3, 0x24002729), (C3, 0x24002708), (A248, 0x0A247444), (A248, 0x0A1E7444),
                                                                          (A250, 0x0BB80091), (A250, 0x0BB80081), (A394, 0x000028C8), (A394, 0x00002098)})
    check("k_state_after(kxpb, k4) is the kx state (13 registers); without a state given the first accepted one (k4) is taken; k_state_named('kx') is the same",
          k_state_after(KXH, S_K4) == S_KX and k_state_after(KXH) == S_KX and k_state_named("kx") == S_KX and len(S_KX) == 13)
    cand_x = cand_p | {3, 0x83, 0x92, 0x00100092, 0xBF, 0x002000BF, 0xE7, 0x003000E7, 0x0010008F, 0x003000E0, 0x0020009E, 0x0020009F, 0x30C44419, 0x30C44415, 0x30C44395, 0x01B09F4A, 0x0167574A, 5, 4} | {v_ for _, v_ in KX_W} | {S_KX[r_] for r_ in S_KX} | {v_ ^ 1 for _, v_ in L_K6ROWS}
    wantx2_ = wantx_ | {(SELF_REF, 0), (SELF_REF, 1), (ALERT, 0x80000D07), (ALERT, 0x00000D07)}
    accx_ = set()
    with k_window(k_pairs(KXH, KX_BEFORE, Q_V), "pb"):
        for r_ in regs_q:
            for v_ in cand_x:
                if accepted(r_, v_):
                    accx_.add((r_, v_))
    check("guard brute force inside the kxpb window (%d candidate values, %d registers): exactly its pairs plus SELF_REF / ALERT (%d); every other value of every register is refused" % (len(cand_x), len(regs_q), len(accx_)),
          accx_ == wantx2_)
    with k_window(k_pairs(KXH, KX_BEFORE, Q_V), "pb"):
        check("kxpb window: MR0 3, MR1 0x92, MR2 0x9e / 0xbf, MR3 0xe7 and every other value of MR0..MR3 are refused (no MR word in this window)",
              not any(accepted(r_, v_) for r_ in KX_ALL_MR for v_ in cand_x | {0, 3, 0x83, 0x92, 0xBF, 0xE7}))
        check("kxpb window: CONFIG1, 0x9a03e4 and 0x9a0254 are not written by this hand: every value of them (the k4 value, the k5 values, others) is refused",
              not any(accepted(r_, v_) for r_ in (C1, 0x9A03E4, 0x9A0254) for v_ in cand_x | {0, 4, 5, 6, 0x30C44415, 0x30C44419, 0x30C44395, 0x01B09F4A, 0x0167574A, 0xFFFFFFFF}))
        check("kxpb window: each of the six rows passes with its value and with the k4 value before, and with no other (xor 1, 0x100, 0x80000000, 0, 0xffffffff); CONFIG0 passes 0x114f9537 and 0x144f9537 only",
              all(accepted(r_, v_) and accepted(r_, KX_BEFORE[r_])
                  and not any(accepted(r_, x_) for x_ in (v_ ^ 1, v_ ^ 0x100, v_ ^ 0x80000000, 0, 0xFFFFFFFF) if x_ != KX_BEFORE[r_]) for r_, v_ in L_K6ROWS)
              and accepted(C0, 0x114F9537) and accepted(C0, 0x144F9537) and not accepted(C0, 0x124F9537) and not accepted(C0, 0x104F9537) and not accepted(C0, 0x134F9537))
        gkx_ = Guarded(FakeBar0())
        check("kxpb window: through Guarded.raw_wr too, a CONFIG0 row with another value, MR1 0x92 and CONFIG1 0x30C44419 are refused",
              _refuses(gkx_.raw_wr, C0, 0x124F9537) and _refuses(gkx_.raw_wr, MR1, 0x00100092) and _refuses(gkx_.raw_wr, C1, 0x30C44419))
    for w_, wb_ in (("k4pb0", S_BOOT), ("k5pb0", S_K4), ("k3pb0", S_BOOT), ("k0pb", S_BOOT), ("k3pb", S_BOOT), ("k2pb", S_K4)):
        with k_window(k_pairs(w_, wb_, Q_V), "pb"):
            check("%s window: no value of the K6 rows passes (they are pairs of the kxpb / k6pb windows only)" % w_, not any(accepted(r_, v_) for r_, v_ in L_K6ROWS))
    with k_window(k_pairs("k6pb", S_K5, Q_V), "pb"):
        check("k6pb window is unchanged by kxpb: the six rows pass with the K6 values and with the values before (k5 leaves them as k4: CONFIG0 0x144f9537 passes), the k4 CONFIG1 0x30C44395 and MR2 0x9e are refused",
              all(accepted(r_, v_) for r_, v_ in L_K6ROWS) and accepted(C0, 0x144F9537) and not accepted(C1, 0x30C44395) and not accepted(MR2, 0x0020009E))
    check("outside a window and inside the sd window the rules are as before: the K6 values of 0x9a0248 / 0x9a0250 / 0x9a0394 are refused outside; CONFIG0 0x114f9537 outside is refused",
          K_ACTIVE[0] is None and all(_refuses(check_write, r_, v_) for r_, v_ in L_K6ROWS[3:]))
    check("the guard is closed after the kxpb guard tests", K_ACTIVE[0] is None and K_KIND[0] is None and SD_ACTIVE[0] is False)
    stx0_ = dict(S_K4)
    k_apply_op(stx0_, ("crows", tuple(L_K6ROWS)))
    check("k_apply_op with the K6 crows op puts the six rows into the k4 state: the kx state", stx0_ == S_KX)
    # the happy path
    f, pg, pp = p_world(KX_PRE)
    pp += ".kx"
    rc, out = kstep_run(f, pg, pp, KXH)
    NX_ = len(KX_W)
    check("kxpb: rc 0, last line 'STAGE2_STEP kstep-kxpb OK' (%s)" % lastline(out), rc == 0 and lastline(out) == "STAGE2_STEP kstep-kxpb OK")
    check("kxpb: exact write order (%d writes): the six rows between FBCTL bit 31 off and the second PRECH; no MR word, no CONFIG1 is written" % NX_,
          seq_of(f) == KX_W and not any(r_ in KX_ALL_MR + (C1, 0x9A03E4, 0x9A0254) for r_, _ in seq_of(f)))
    cix_ = KX_W.index(C31OFF, KX_W.index(C31ON)) + 1
    check("kxpb: only the two writes of encl_on go through the bar's write, all others (rows, commands) are posted raw writes", [k_ for k_, _, _, _ in f.log] == ["wr"] * 2 + ["raw"] * (NX_ - 2))
    check("kxpb: nothing is read between the six rows; exactly one read of PMC_BOOT_0 follows the last row (before the second PRECH)",
          all(f.log[k_][3] == [] for k_ in range(cix_, cix_ + 6)) and f.log[cix_ + 6][3] == [0])
    i_offx, i_onx = KX_W.index(QR_OFF), KX_W.index(QR_ON)
    winx_ = [r_ for k_ in range(i_offx + 1, i_onx + 1) for r_ in f.log[k_][3]]
    check("kxpb: the reads while the auto refresh is off (refr_off .. refr_on) are REFR's read back and PMC_BOOT_0 after the rows: %s" % winx_, winx_ == [0x9A0210, 0])
    check("kxpb: PRECH / REFC are written 2 / 2 times with 1; no write to 0x9a0218; the busy waits are 3 x 1 us",
          [v_ for _, r_, v_, _ in f.log if r_ == 0x9A0314] == [1, 1] and [v_ for _, r_, v_, _ in f.log if r_ == 0x9A0310] == [1, 1] and not any(r_ == 0x9A0218 for _, r_, _, _ in f.log)
          and [s_ for s_, _ in wait_ev] == [1e-6] * 3)
    check("kxpb: final state = the kx state (13 registers, broadcast and 16 unicast copies), MR0 3, CONFIG1 0x30C44395, MR1..3 as in k4 (MR2 0x9e), SELF_REF 0, ALERT idle, ENCL 0, FBCTL 0x07901800, REFR v",
          state13(f) == S_KX and uni13_ok(f, S_KX) and f.r[0x9A0300] == 3 and f.r[SELF_REF] == 0 and f.r[ALERT] == ALERT_IDLE and f.r[0x9A0280] == 0 and f.r[0x9A0200] == 0x07901800
          and f.r[0x9A0210] == Q_V and (f.r[MR1], f.r[MR2], f.r[MR3]) == (0x00100092, 0x0020009E, 0x003000E7) and f.r[C1] == 0x30C44395)
    check("kxpb: TIMING0..2_GEN follow: %08x %08x %08x" % GEN_KX_LIT, (f.r[G0], f.r[G1], f.r[G2]) == GEN_KX_LIT)
    check("kxpb: violations of the fake's model are those by design (the six CONFIG rows are written outside the self-refresh: a pb hand has none): %d" % 6,
          f.violations == ["controller row %06x <- %08x while SELF_REF = 0" % rv_ for rv_ in L_K6ROWS])
    check("kxpb: the reads after the last write: each of the six registers once read back and once on the broadcast of the agreement (2), each unicast copy once; TIMING*_GEN read",
          all(f._reads.count(r_) == 2 and all(f._reads.count(unicast(r_, i_)) == 1 for i_ in range(NFBPA)) for r_, _ in L_K6ROWS) and f._reads.count(G0) >= 1)
    check("kxpb: signals blocked before the first write and released after the last; SCHED_FIFO on / off around the window; sync once before; no sleep",
          sig_ev == [("block", 0), ("unblock", NX_, "oldmask")] and rt_ev == [("on", 0), ("off", NX_)] and sync_ev == [0] and k_sleeps == [])
    plxf_ = open(pp).read().splitlines()
    check("kxpb: the progress file: a, a (enclosure), w, the ops (crows between cmd31-off and the second prech, check, gen last), one wr line per write, refresh-off, refr, cmd, pll-cfg, result; no MR0 line",
          kletters(pp) == ["a", "a", "w"] + K6_OPS + ["wr"] * NX_ + ["refresh-off", "refr", "cmd", "pll-cfg", "result"] and plxf_[-1].startswith("KSTEP kxpb result OK") and not any("MR0 before" in ln_ for ln_ in plxf_))
    check("kxpb: the crows line names C0, C2, C3, 9a0248, 9a0250, 9a0394; the check line names the six rows; there is no post line",
          any(ln_.startswith("KSTEP kxpb crows crows: C0, C2, C3, 9a0248, 9a0250, 9a0394: posted writes in the enclosure, read back by the check op after the enclosure is closed [+") for ln_ in plxf_)
          and any(ln_.startswith("KSTEP kxpb check read back and unicast agreement of 9a0290, 9a0298, 9a029c, 9a0248, 9a0250, 9a0394") for ln_ in plxf_) and not any(" post " in ln_ for ln_ in plxf_))
    rlx_ = [ln_ for ln_ in plxf_ if " refresh-off " in ln_]
    check("kxpb: the refresh-off line counts 2 reads made while the auto refresh was off (REFR's read back, PMC_BOOT_0 after the rows)",
          len(rlx_) == 1 and re.match(r"^KSTEP kxpb refresh-off \d+\.\.\d+ us, reads 2( over 31 us)?$", rlx_[0]) is not None)
    check("kxpb: both flags closed afterwards", K_ACTIVE[0] is None and K_KIND[0] is None and SD_ACTIVE[0] is False)
    # the chain on one card: k4pb0 (verify k4), kxpb (verify kx): the fake BAR0 reaches the kx state; verify k4 / k5 / k6 after it are FAIL
    f, pg, pp = p_world()
    for h_, vstage in (("k4pb0", "k4"), (KXH, "kx")):
        f.log.clear()
        f._attempts = 0
        rc, out = kstep_run(f, pg, pp, h_)
        check("chain k4pb0 kxpb on one card: %s OK" % h_, rc == 0 and lastline(out) == "STAGE2_STEP kstep-%s OK" % h_)
        rc, last = run("verify", vstage, f, env=sd_env(), snap=sp, ndiv=82)
        check("verify %s after %s: OK (the state after %s is %s)" % (vstage, h_, h_, vstage), rc == 0)
    check("the kx chain ends in the kx state (13 words, 16 unicast copies each), TIMING*_GEN as the literal kx GEN, MR0 stays 3",
          state13(f) == S_KX and uni13_ok(f, S_KX) and (f.r[G0], f.r[G1], f.r[G2]) == GEN_KX_LIT and f.r[0x9A0300] == 3)
    for vs_ in ("k4", "k5", "k6", "k6x", "k4r", "k5x"):
        rc, last = run("verify", vs_, f, env=sd_env(), snap=sp, ndiv=82)
        check("verify %s on the kx card is FAIL" % vs_, rc == 1)
    # kx accepts a card only in the k4 state; k6pb accepts the kx card? no: k6pb accepts before ('k5',) only
    f, pg, pp = p_world(KX_PRE)
    for r_, v_ in S_KX.items():
        poke(f, r_, v_)
    f.r[G1] = GEN_KX_LIT[1]
    rc, out = kstep_run(f, pg, pp, KXH)
    check("kxpb on a card in the kx state is refused: precondition 12 (it accepts before k4 only), nothing written", rc == 12 and k_untouched(f) and "nothing written" in lastline(out))
    f, pg, pp = p_world(KX_PRE)
    for r_, v_ in S_KX.items():
        poke(f, r_, v_)
    f.r[G1] = GEN_KX_LIT[1]
    rc, out = kstep_run(f, pg, pp, "k6pb")
    check("k6pb on a card in the kx state is refused: precondition 12 (it accepts before k5 only), nothing written", rc == 12 and k_untouched(f) and "nothing written" in lastline(out))
    for pre_ in ((), ("k4r",), ("k4", "k5"), ("k4", "k5", "k6"), ("k4", "k5x")):
        f, pg, pp = p_world(pre_)
        rc, out = kstep_run(f, pg, pp, KXH)
        check("kxpb after %s is refused (precondition 12: it accepts before ('k4',)), nothing written" % (pre_[-1] if pre_ else "boot"), rc == 12 and k_untouched(f) and "nothing written" in lastline(out))
    f, pg, pp = p_world(("k4", "k5"))
    rc, out = kstep_run(f, pg, pp, "k6pb")
    check("k6pb after k4, k5 still passes (the k5 card; the kx state is not in its way)", rc == 0 and state13(f) == S_K6)
    # the dry run
    f, pg, pp = p_world(KX_PRE)
    buf_dry = io.StringIO()
    cur[0] = f
    ctx_dry = Ctx(sd_env(), lambda w: f, sp, True, ndiv=82, progress=pp, pg_bar=lambda: pg, envcheck=mk_envcheck(sd_env()))
    with contextlib.redirect_stdout(buf_dry):
        rc = execute("kstep", KXH, ctx_dry)
    check("kstep kxpb --dry-run: rc 0, nothing written; the crows op names its six rows with their values, there is no post op, the gen op is there",
          rc == 0 and not f.log and "(dry run) crows" + "".join(" %06x<-%08x" % rv_ for rv_ in L_K6ROWS) in buf_dry.getvalue() and "(dry run) post" not in buf_dry.getvalue() and "(dry run) gen" in buf_dry.getvalue())
    # failures: no MR is written, so every failure up to the check goes through the way out of k_abort (the rows back in reverse order to the k4 values): REBOOT_NOT_NEEDED
    for kind_ in ("fail_writes", "fail_exit"):
        for j_ in range(6):
            n_ = cix_ + j_ + 1
            f, pg, pp = p_world(KX_PRE)
            setattr(f, kind_, {n_})
            rc, out = kstep_run(f, pg, pp, KXH)
            back_ = [(r_, S_K4[r_]) for r_, _ in reversed(L_K6ROWS[:j_ + 1])]
            check("kxpb: %s at CONFIG row %d (write #%d): rc 1, REBOOT_NOT_NEEDED; the way out is REFR <- v, the rows back in reverse order %s, ENCL <- 0, FBCTL back; the 13 registers are the k4 state"
                  % (kind_, j_ + 1, n_, ["%06x" % r_ for r_, _ in back_]),
                  rc == 1 and "REBOOT_NOT_NEEDED" in out and "AFTER-MR" not in out and seq_of(f) == KX_W[:n_ - 1] + [QR_ON] + back_ + QE_OFF and not any(r_ in KX_ALL_MR for r_, _ in seq_of(f))
                  and state13(f) == S_K4 and f.r[0x9A0210] == Q_V and f.r[0x9A0280] == 0 and f.r[0x9A0200] == 0x07901800 and f.r[SELF_REF] == 0 and f.r[ALERT] == ALERT_IDLE)
    for exc_ in (RuntimeError, SystemExit):
        f, pg, pp = p_world(KX_PRE)
        f.__class__ = FailAfterRows
        f.n_logged, f.exc = cix_ + 6, exc_
        rc, out = kstep_run(f, pg, pp, KXH)
        back_ = [(r_, S_K4[r_]) for r_, _ in reversed(L_K6ROWS)]
        check("kxpb: the PMC_BOOT_0 read after the six rows raises %s: rc 1, REBOOT_NOT_NEEDED, all six rows back in reverse order, no MR written" % exc_.__name__,
              f.fired and rc == 1 and "REBOOT_NOT_NEEDED" in out and seq_of(f) == KX_W[:cix_ + 6] + [QR_ON] + back_ + QE_OFF and state13(f) == S_K4 and not any(r_ in KX_ALL_MR for r_, _ in seq_of(f)))
    for r_, v_ in L_K6ROWS:
        f, pg, pp = p_world(KX_PRE)
        gained_ = v_ & ~S_K4[r_]
        f.wmask = dict(f.wmask)
        f.wmask[r_] = 0xFFFFFFFF ^ (1 << (gained_.bit_length() - 1))
        rc, out = kstep_run(f, pg, pp, KXH)
        back_ = [(rr_, S_K4[rr_]) for rr_, _ in reversed(L_K6ROWS)]
        check("kxpb: %s reads back different from what was written (a bit it gains does not exist): STEP_FAIL check, rc 1, no MR written, the rows go back in reverse order, REBOOT_NOT_NEEDED"
              % k_reg_label(r_), rc == 1 and re.search(r"^STEP_FAIL kstep-kxpb check: .* REBOOT_NOT_NEEDED$", out, re.M) and seq_of(f) == KX_W + back_ and state13(f) == S_K4)
        f, pg, pp = p_world(KX_PRE)
        f.skip_uni_regs = {r_}
        rc, out = kstep_run(f, pg, pp, KXH)
        check("kxpb: the 16 unicast copies of %s do not follow the write: the check op fails (the agreement), rc 1, no MR written, REBOOT_NOT_NEEDED" % k_reg_label(r_),
              rc == 1 and re.search(r"^STEP_FAIL kstep-kxpb check: .* REBOOT_NOT_NEEDED$", out, re.M) and seq_of(f)[:NX_] == KX_W and not any(rr_ in KX_ALL_MR for rr_, _ in seq_of(f)))
    f, pg, pp = p_world(KX_PRE)
    f.freeze_gen = True
    rc, out = kstep_run(f, pg, pp, KXH)
    check("kxpb: TIMING0..2_GEN do not follow the rows: STEP_FAIL ... gen: GenMismatch ... REBOOT_NEEDED, rc 1, nothing written after the window, the rows stay (the kx state)",
          rc == 1 and re.search(r"^STEP_FAIL kstep-kxpb gen: GenMismatch: .* REBOOT_NEEDED$", out, re.M) and seq_of(f) == KX_W and state13(f) == S_KX)
    check("the guard is closed after the kxpb failures", K_ACTIVE[0] is None and K_KIND[0] is None)

    # ---- the kyapb and kybpb hands (SCRIPT-SPEC-KY.md): the six CONFIG rows of K6 split in two, each written alone on the k4 state in the enclosure, no MR group; the expected values are literals written here
    L_KYAROWS = [(C2, 0x85120A11), (C3, 0x24002729)]
    L_KYBROWS = [(C0, 0x114F9537), (A248, 0x0A247444), (A250, 0x0BB80091), (A394, 0x000028C8)]
    check("KYAPB_ROWS and KYBPB_ROWS are the literal rows (CONFIG2 / CONFIG3; CONFIG0 / 0x9a0248 / 0x9a0250 / 0x9a0394); together, in the order of K6_ROWS, they are K6_ROWS; no row is in both",
          KYAPB_ROWS == tuple(L_KYAROWS) and KYBPB_ROWS == tuple(L_KYBROWS) and tuple(r_ for r_ in K6_ROWS if r_ in KYAPB_ROWS or r_ in KYBPB_ROWS) == K6_ROWS
          and len(KYAPB_ROWS) + len(KYBPB_ROWS) == len(K6_ROWS) and not set(KYAPB_ROWS) & set(KYBPB_ROWS) and not {r_ for r_, _ in KYAPB_ROWS} & {r_ for r_, _ in KYBPB_ROWS})
    # ---- the kzapb .. kzepb hands (SCRIPT-SPEC-KZ.md): the four rows of kybpb split further (CONFIG0 alone; the three unnamed words together; each of the three alone), each written alone on the k4 state in the enclosure; literals written here
    L_KZAROWS = [(C0, 0x114F9537)]
    L_KZBROWS = [(A248, 0x0A247444), (A250, 0x0BB80091), (A394, 0x000028C8)]
    L_KZCROWS = [(A248, 0x0A247444)]
    L_KZDROWS = [(A250, 0x0BB80091)]
    L_KZEROWS = [(A394, 0x000028C8)]
    L_KZ_ALL = (L_KZAROWS, L_KZBROWS, L_KZCROWS, L_KZDROWS, L_KZEROWS)
    check("KZAPB_ROWS .. KZEPB_ROWS are the literal rows (CONFIG0; 0x9a0248 / 0x9a0250 / 0x9a0394; 0x9a0248; 0x9a0250; 0x9a0394); each is a subset of K6_ROWS in the order of K6_ROWS",
          (KZAPB_ROWS, KZBPB_ROWS, KZCPB_ROWS, KZDPB_ROWS, KZEPB_ROWS) == tuple(tuple(l_) for l_ in L_KZ_ALL) and all(tuple(r_ for r_ in K6_ROWS if r_ in rows_) == rows_ for rows_ in (KZAPB_ROWS, KZBPB_ROWS, KZCPB_ROWS, KZDPB_ROWS, KZEPB_ROWS)))
    check("kza + kzb rows are the rows of kybpb (in the order of K6_ROWS); kzc + kzd + kze rows are the rows of kzb; kzc, kzd, kze have one row each, no row is in two of kza, kzc, kzd, kze",
          tuple(r_ for r_ in K6_ROWS if r_ in KZAPB_ROWS or r_ in KZBPB_ROWS) == KYBPB_ROWS and tuple(r_ for r_ in K6_ROWS if r_ in KZCPB_ROWS or r_ in KZDPB_ROWS or r_ in KZEPB_ROWS) == KZBPB_ROWS
          and len(KZCPB_ROWS) == len(KZDPB_ROWS) == len(KZEPB_ROWS) == 1 and len(KZAPB_ROWS) + len(KZCPB_ROWS) + len(KZDPB_ROWS) + len(KZEPB_ROWS) == len(KYBPB_ROWS)
          and len({r_ for rows_ in (KZAPB_ROWS, KZCPB_ROWS, KZDPB_ROWS, KZEPB_ROWS) for r_, _ in rows_}) == 4)
    # ---- the kwapb / kwbpb / kwcpb hands (SCRIPT-SPEC-KW.md): 0x9a0394 alone, at a value that is not in K6_ROWS (0x28c8 is kze's), each written alone on the k4 state in the enclosure; literals written here
    L_KWAROWS = [(A394, 0x000020C8)]
    L_KWBROWS = [(A394, 0x00002898)]
    L_KWCROWS = [(A394, 0x000024B0)]
    L_KW_ALL = (L_KWAROWS, L_KWBROWS, L_KWCROWS)
    KW_VALS = (0x000020C8, 0x00002898, 0x000024B0)
    check("KWAPB_ROWS, KWBPB_ROWS, KWCPB_ROWS are the literal one-row tuples (0x9a0394 = 0x000020C8; 0x00002898; 0x000024B0); none of the three values is a value of K6_ROWS or of the k4 state; the three differ from each other and from kze's 0x000028C8",
          (KWAPB_ROWS, KWBPB_ROWS, KWCPB_ROWS) == tuple(tuple(l_) for l_ in L_KW_ALL) and not any(r_ in K6_ROWS for rows_ in (KWAPB_ROWS, KWBPB_ROWS, KWCPB_ROWS) for r_ in rows_)
          and not any(v_ == S_K4[A394] for rows_ in (KWAPB_ROWS, KWBPB_ROWS, KWCPB_ROWS) for _, v_ in rows_) and len({v_ for rows_ in (KWAPB_ROWS, KWBPB_ROWS, KWCPB_ROWS, KZEPB_ROWS) for _, v_ in rows_}) == 4
          and all(len(rows_) == 1 and rows_[0][0] == 0x9A0394 for rows_ in (KWAPB_ROWS, KWBPB_ROWS, KWCPB_ROWS)))
    # ---- the kvapb .. kvfpb hands (SCRIPT-SPEC-KV.md): 0x9a0394 alone, bits 7:3 stepped by one from k4's 19 down to 17 and up to 24 (kwa has 25, K6 has 25), each written alone on the k4 state in the enclosure; literals written here
    L_KVAROWS = [(A394, 0x00002088)]
    L_KVBROWS = [(A394, 0x00002090)]
    L_KVCROWS = [(A394, 0x000020A0)]
    L_KVDROWS = [(A394, 0x000020A8)]
    L_KVEROWS = [(A394, 0x000020B8)]
    L_KVFROWS = [(A394, 0x000020C0)]
    L_KV_ALL = (L_KVAROWS, L_KVBROWS, L_KVCROWS, L_KVDROWS, L_KVEROWS, L_KVFROWS,)
    KV_VALS = (0x00002088, 0x00002090, 0x000020A0, 0x000020A8, 0x000020B8, 0x000020C0)
    KV_RS = (KVAPB_ROWS, KVBPB_ROWS, KVCPB_ROWS, KVDPB_ROWS, KVEPB_ROWS, KVFPB_ROWS)
    check("KVAPB_ROWS .. KVFPB_ROWS are the literal one-row tuples (0x9a0394 = 0x00002088; 0x00002090; 0x000020A0; 0x000020A8; 0x000020B8; 0x000020C0); none of the six values is a value of K6_ROWS or of the k4 state; the six differ from each other, from kwa .. kwc and from kze's 0x000028C8",
          KV_RS == tuple(tuple(l_) for l_ in L_KV_ALL) and not any(r_ in K6_ROWS for rows_ in KV_RS for r_ in rows_)
          and not any(v_ == S_K4[A394] for rows_ in KV_RS for _, v_ in rows_) and len({v_ for rows_ in KV_RS + (KWAPB_ROWS, KWBPB_ROWS, KWCPB_ROWS, KZEPB_ROWS) for _, v_ in rows_}) == 10
          and tuple(rows_[0][1] for rows_ in KV_RS) == KV_VALS and all(len(rows_) == 1 and rows_[0][0] == 0x9A0394 for rows_ in KV_RS))
    # ---- the kucpb hand (SCRIPT-SPEC-KU.md): kza's CONFIG0 row and kvc's 0x9a0394 row together (CONFIG0 first, the order of K6_ROWS), written on the k4 state in the enclosure; literals written here
    L_KUCROWS = [(C0, 0x114F9537), (A394, 0x000020A0)]
    check("KUCPB_ROWS is the literal two rows (CONFIG0 = 0x114F9537, then 0x9a0394 = 0x000020A0): KZAPB_ROWS + KVCPB_ROWS; the registers are in the order of K6_ROWS; the CONFIG0 value is K6's, the 0x9a0394 value is kvc's (not K6's 0x28c8, not k4's, not another kv / kw value)",
          KUCPB_ROWS == tuple(L_KUCROWS) == KZAPB_ROWS + KVCPB_ROWS and [r_ for r_, _ in KUCPB_ROWS] == [r_ for r_, _ in K6_ROWS if r_ in (C0, A394)] and KUCPB_ROWS[0] in K6_ROWS and KUCPB_ROWS[1] not in K6_ROWS
          and KUCPB_ROWS[1][1] == KV_VALS[2] and KUCPB_ROWS[1][1] != S_K4[A394] and KUCPB_ROWS[1][1] not in (KV_VALS[:2] + KV_VALS[3:] + KW_VALS + (0x000028C8,)) and KUCPB_ROWS[0][1] != S_K4[C0] and len(KUCPB_ROWS) == 2)
    check("K_PHANDS: kxpb, kyapb, kybpb, kzapb, kzbpb, kzcpb, kzdpb, kzepb, kwapb, kwbpb, kwcpb, kvapb .. kvfpb, kucpb, kd5pb, kd3pb, kd6pb, kd7pb, k6pb are the twenty-three before k6all (the last), in this order",
          K_PHANDS[-24:-1] == ("kxpb", "kyapb", "kybpb", "kzapb", "kzbpb", "kzcpb", "kzdpb", "kzepb", "kwapb", "kwbpb", "kwcpb", "kvapb", "kvbpb", "kvcpb", "kvdpb", "kvepb", "kvfpb", "kucpb", "kd5pb", "kd3pb", "kd6pb", "kd7pb", "k6pb") and K_PHANDS[-2] == "k6pb" and K_PHANDS[-1] == "k6all" and all(K_PHANDS.count(h_) == 1 for h_ in ("kyapb", "kybpb", "kzapb", "kzbpb", "kzcpb", "kzdpb", "kzepb", "kwapb", "kwbpb", "kwcpb", "kvapb", "kvbpb", "kvcpb", "kvdpb", "kvepb", "kvfpb", "kucpb")))
    KY_FAM_H = ("kxpb", "kyapb", "kybpb", "kzapb", "kzbpb", "kzcpb", "kzdpb", "kzepb", "kwapb", "kwbpb", "kwcpb", "kvapb", "kvbpb", "kvcpb", "kvdpb", "kvepb", "kvfpb", "kucpb")          # the pb hands from k4 that write rows of K6 (kw*, kv*: 0x9a0394 at a value of its own; kuc: CONFIG0 of K6 and 0x9a0394 of kvc)
    KY_FAM_N = ("kx", "kya", "kyb", "kza", "kzb", "kzc", "kzd", "kze", "kwa", "kwb", "kwc", "kva", "kvb", "kvc", "kvd", "kve", "kvf", "kuc")                          # the states they lead to
    KY_FAM_ROWS = {"kxpb": L_K6ROWS, "kyapb": L_KYAROWS, "kybpb": L_KYBROWS, "kzapb": L_KZAROWS, "kzbpb": L_KZBROWS, "kzcpb": L_KZCROWS, "kzdpb": L_KZDROWS, "kzepb": L_KZEROWS, "kwapb": L_KWAROWS, "kwbpb": L_KWBROWS, "kwcpb": L_KWCROWS, "kvapb": L_KVAROWS, "kvbpb": L_KVBROWS, "kvcpb": L_KVCROWS, "kvdpb": L_KVDROWS, "kvepb": L_KVEROWS, "kvfpb": L_KVFROWS, "kucpb": L_KUCROWS}
    KY_SPECS = (("kyapb", "kya", L_KYAROWS, S_KYA, GEN_KYA_LIT, L_KYBROWS, "the other hand kybpb", "C2, C3", "9a0298, 9a029c",
                 {(C2, 0x85120A11), (C2, 0x85120911), (C3, 0x24002729), (C3, 0x24002708)}),
                ("kybpb", "kyb", L_KYBROWS, S_KYB, GEN_KYB_LIT, L_KYAROWS, "the other hand kyapb", "C0, 9a0248, 9a0250, 9a0394", "9a0290, 9a0248, 9a0250, 9a0394",
                 {(C0, 0x114F9537), (C0, 0x144F9537), (A248, 0x0A247444), (A248, 0x0A1E7444), (A250, 0x0BB80091), (A250, 0x0BB80081), (A394, 0x000028C8), (A394, 0x00002098)}),
                ("kzapb", "kza", L_KZAROWS, S_KZA, GEN_KZA_LIT, [r_ for r_ in L_K6ROWS if r_ not in L_KZAROWS], "the K6 rows it does not write", "C0", "9a0290",
                 {(C0, 0x114F9537), (C0, 0x144F9537)}),
                ("kzbpb", "kzb", L_KZBROWS, S_KZB, GEN_KZB_LIT, [r_ for r_ in L_K6ROWS if r_ not in L_KZBROWS], "the K6 rows it does not write", "9a0248, 9a0250, 9a0394", "9a0248, 9a0250, 9a0394",
                 {(A248, 0x0A247444), (A248, 0x0A1E7444), (A250, 0x0BB80091), (A250, 0x0BB80081), (A394, 0x000028C8), (A394, 0x00002098)}),
                ("kzcpb", "kzc", L_KZCROWS, S_KZC, GEN_KZC_LIT, [r_ for r_ in L_K6ROWS if r_ not in L_KZCROWS], "the K6 rows it does not write", "9a0248", "9a0248",
                 {(A248, 0x0A247444), (A248, 0x0A1E7444)}),
                ("kzdpb", "kzd", L_KZDROWS, S_KZD, GEN_KZD_LIT, [r_ for r_ in L_K6ROWS if r_ not in L_KZDROWS], "the K6 rows it does not write", "9a0250", "9a0250",
                 {(A250, 0x0BB80091), (A250, 0x0BB80081)}),
                ("kzepb", "kze", L_KZEROWS, S_KZE, GEN_KZE_LIT, [r_ for r_ in L_K6ROWS if r_ not in L_KZEROWS], "the K6 rows it does not write", "9a0394", "9a0394",
                 {(A394, 0x000028C8), (A394, 0x00002098)}),
                ("kwapb", "kwa", L_KWAROWS, S_KWA, GEN_KWA_LIT, [r_ for r_ in L_K6ROWS if r_[0] != A394], "the K6 rows other than 0x9a0394", "9a0394", "9a0394",
                 {(A394, 0x000020C8), (A394, 0x00002098)}),
                ("kwbpb", "kwb", L_KWBROWS, S_KWB, GEN_KWB_LIT, [r_ for r_ in L_K6ROWS if r_[0] != A394], "the K6 rows other than 0x9a0394", "9a0394", "9a0394",
                 {(A394, 0x00002898), (A394, 0x00002098)}),
                ("kwcpb", "kwc", L_KWCROWS, S_KWC, GEN_KWC_LIT, [r_ for r_ in L_K6ROWS if r_[0] != A394], "the K6 rows other than 0x9a0394", "9a0394", "9a0394",
                 {(A394, 0x000024B0), (A394, 0x00002098)}),
                ("kvapb", "kva", L_KVAROWS, S_KVA, GEN_KVA_LIT, [r_ for r_ in L_K6ROWS if r_[0] != A394], "the K6 rows other than 0x9a0394", "9a0394", "9a0394",
                 {(A394, 0x00002088), (A394, 0x00002098)}),
                ("kvbpb", "kvb", L_KVBROWS, S_KVB, GEN_KVB_LIT, [r_ for r_ in L_K6ROWS if r_[0] != A394], "the K6 rows other than 0x9a0394", "9a0394", "9a0394",
                 {(A394, 0x00002090), (A394, 0x00002098)}),
                ("kvcpb", "kvc", L_KVCROWS, S_KVC, GEN_KVC_LIT, [r_ for r_ in L_K6ROWS if r_[0] != A394], "the K6 rows other than 0x9a0394", "9a0394", "9a0394",
                 {(A394, 0x000020A0), (A394, 0x00002098)}),
                ("kvdpb", "kvd", L_KVDROWS, S_KVD, GEN_KVD_LIT, [r_ for r_ in L_K6ROWS if r_[0] != A394], "the K6 rows other than 0x9a0394", "9a0394", "9a0394",
                 {(A394, 0x000020A8), (A394, 0x00002098)}),
                ("kvepb", "kve", L_KVEROWS, S_KVE, GEN_KVE_LIT, [r_ for r_ in L_K6ROWS if r_[0] != A394], "the K6 rows other than 0x9a0394", "9a0394", "9a0394",
                 {(A394, 0x000020B8), (A394, 0x00002098)}),
                ("kvfpb", "kvf", L_KVFROWS, S_KVF, GEN_KVF_LIT, [r_ for r_ in L_K6ROWS if r_[0] != A394], "the K6 rows other than 0x9a0394", "9a0394", "9a0394",
                 {(A394, 0x000020C0), (A394, 0x00002098)}),
                ("kucpb", "kuc", L_KUCROWS, S_KUC, GEN_KUC_LIT, [r_ for r_ in L_K6ROWS if r_[0] not in (C0, A394)], "the K6 rows other than CONFIG0 and 0x9a0394", "C0, 9a0394", "9a0290, 9a0394",
                 {(C0, 0x114F9537), (C0, 0x144F9537), (A394, 0x000020A0), (A394, 0x00002098)}))
    for KYH, KYN, L_KY, KY_ST, KY_GEN, L_OTH, OTH_TXT, KY_CROWS, KY_CHK, KY_LITPAIRS in KY_SPECS:
        NR_ = len(L_KY)
        KY_PRE, KY_BEFORE = ("k4",), S_K4
        KY_W = QE_ON + [QR_OFF, RC, C31ON, PC, C31OFF] + L_KY + [PC, RC, QR_ON] + QE_OFF            # the literal write sequence: the same as kxpb's with this hand's rows only, no MR word in it
        KY_ALL_MR = (MR1, MR2, MR3, 0x9A0300)
        LP_W[KYH], LP_PRE[KYH], LP_BEFORE[KYH], LP_CROWS[KYH], LP_KIND[KYH] = KY_W, KY_PRE, KY_BEFORE, tuple(L_KY), "pb"                 # the failure loop below runs over all of K_PHANDS
        KY_NOT = [r_ for r_, _ in L_OTH]                                # the registers of the K6 rows this hand does not write
        check("%s: K_PPOST is empty; K_P_BEFORE is ('k4',); a pb hand, in K_PHANDS once, after kxpb and before k6pb; not in K_AFTER_NAME; %s is a state name and a verify stage" % (KYH, KYN),
              K_PPOST[KYH] == () and K_P_BEFORE[KYH] == ("k4",) and k_before_names(KYH) == ("k4",) and K_KINDS[KYH] == "pb" and k_kind(KYH) == "pb"
              and K_PHANDS.count(KYH) == 1 and K_PHANDS.index("kxpb") < K_PHANDS.index(KYH) < K_PHANDS.index("k6pb") and not {KYH} & (set(K_HANDS) | set(K_QHANDS)) and KYH not in {h_[0] for h_ in K_AFTER_NAME}
              and KYN in K_STATE_NAMES and KYN in K_VERIFY_STAGES)
        ply_ = k_plan(KYH)
        ply_lit_ = [("encl_on",), ("refr_off",), T1, ("refc",), T1, ("cmd31_on",), ("prech",), ("cmd31_off",), ("crows", tuple(L_KY)), ("prech",), ("refc",), ("refr_on",), T1, ("encl_off",), ("check", tuple(L_KY)), ("gen",)]
        check("k_plan(%s) is the literal op list (the plan of k6pb with this hand's %d rows in crows and check); k_variants is (%s,)" % (KYH, NR_, KYH), ply_ == ply_lit_ and k_variants(KYH) == (KYH,))
        wanty_ = set(k_pairs("k2pb", KY_BEFORE, Q_V))
        sty_ = dict(KY_BEFORE)
        for r_, v_ in L_KY:
            wanty_ |= {(r_, sty_[r_]), (r_, v_)}
            sty_[r_] = v_
        check("k_pairs(%s, k4) = the pairs of k2pb + each of its %d rows with the value written and the value before (the k4 state); no MR word, no CONFIG1, no 0x9a03e4 / 0x9a0254, none of the other K6 rows" % (KYH, NR_),
              set(k_pairs(KYH, KY_BEFORE, Q_V)) == wanty_ and set(k_pairs(KYH, None, Q_V)) == wanty_ and not any(r_ in KY_ALL_MR + (C1, 0x9A03E4, 0x9A0254) + tuple(KY_NOT) for r_, _ in wanty_)
              and {(r_, v_) for r_, v_ in wanty_ if r_ in dict(L_KY)} == KY_LITPAIRS)
        check("k_state_after(%s, k4) is the %s state (13 registers); without a state given the first accepted one (k4) is taken; k_state_named('%s') is the same" % (KYH, KYN, KYN),
              k_state_after(KYH, S_K4) == KY_ST and k_state_after(KYH) == KY_ST and k_state_named(KYN) == KY_ST and len(KY_ST) == 13)
        cand_y = cand_p | {3, 0x83, 0x92, 0x00100092, 0xBF, 0x002000BF, 0xE7, 0x003000E7, 0x0010008F, 0x003000E0, 0x0020009E, 0x0020009F, 0x30C44419, 0x30C44415, 0x30C44395, 0x01B09F4A, 0x0167574A, 5, 4} | {v_ for _, v_ in KY_W} | {KY_ST[r_] for r_ in KY_ST} | {v_ for _, v_ in L_K6ROWS} | {v_ ^ 1 for _, v_ in L_K6ROWS} | set(KW_VALS) | {v_ ^ 1 for v_ in KW_VALS} | set(KV_VALS) | {v_ ^ 1 for v_ in KV_VALS}
        wanty2_ = wanty_ | {(SELF_REF, 0), (SELF_REF, 1), (ALERT, 0x80000D07), (ALERT, 0x00000D07)}
        accy_ = set()
        with k_window(k_pairs(KYH, KY_BEFORE, Q_V), "pb"):
            for r_ in regs_q:
                for v_ in cand_y:
                    if accepted(r_, v_):
                        accy_.add((r_, v_))
        check("guard brute force inside the %s window (%d candidate values, %d registers): exactly its pairs plus SELF_REF / ALERT (%d); every other value of every register is refused" % (KYH, len(cand_y), len(regs_q), len(accy_)),
              accy_ == wanty2_)
        with k_window(k_pairs(KYH, KY_BEFORE, Q_V), "pb"):
            check("%s window: MR0 3, MR1 0x92, MR2 0x9e / 0xbf, MR3 0xe7 and every other value of MR0..MR3 are refused (no MR word in this window)" % KYH,
                  not any(accepted(r_, v_) for r_ in KY_ALL_MR for v_ in cand_y | {0, 3, 0x83, 0x92, 0xBF, 0xE7}))
            check("%s window: CONFIG1, 0x9a03e4 and 0x9a0254 are not written by this hand: every value of them (the k4 value, the k5 values, others) is refused" % KYH,
                  not any(accepted(r_, v_) for r_ in (C1, 0x9A03E4, 0x9A0254) for v_ in cand_y | {0, 4, 5, 6, 0x30C44415, 0x30C44419, 0x30C44395, 0x01B09F4A, 0x0167574A, 0xFFFFFFFF}))
            check("%s window: each of its %d rows passes with its value and with the k4 value before, and with no other (xor 1, 0x100, 0x80000000, 0, 0xffffffff)" % (KYH, NR_),
                  all(accepted(r_, v_) and accepted(r_, KY_BEFORE[r_])
                      and not any(accepted(r_, x_) for x_ in (v_ ^ 1, v_ ^ 0x100, v_ ^ 0x80000000, 0, 0xFFFFFFFF) if x_ != KY_BEFORE[r_]) for r_, v_ in L_KY))
            check("%s window: the K6 rows of %s (%s) are refused with their K6 value and with the k4 value, with xor 1 / 0x100 / 0x80000000 / 0 / 0xffffffff of the K6 value, and with every candidate value"
                  % (KYH, OTH_TXT, ", ".join("%06x" % r_ for r_, _ in L_OTH)),
                  not any(accepted(r_, x_) for r_, v_ in L_OTH for x_ in {v_, KY_BEFORE[r_], v_ ^ 1, v_ ^ 0x100, v_ ^ 0x80000000, 0, 0xFFFFFFFF} | cand_y))
            if C0 not in dict(L_KY):
                check("%s window: CONFIG0 refuses 0x114f9537 (the K6 value) and 0x144f9537 (the k4 value): CONFIG0 is not written by this hand" % KYH, not accepted(C0, 0x114F9537) and not accepted(C0, 0x144F9537))
            else:
                check("%s window: CONFIG0 passes 0x114f9537 and 0x144f9537 only; CONFIG2 refuses 0x85120a11 (K6) and 0x85120911 (k4); CONFIG3 refuses 0x24002729 (K6) and 0x24002708 (k4)" % KYH,
                      accepted(C0, 0x114F9537) and accepted(C0, 0x144F9537) and not accepted(C0, 0x124F9537) and not accepted(C0, 0x104F9537) and not accepted(C0, 0x134F9537)
                      and not any(accepted(r_, v_) for r_, v_ in ((C2, 0x85120A11), (C2, 0x85120911), (C3, 0x24002729), (C3, 0x24002708))))
            if KYH.startswith(("kw", "kv", "ku")):
                KW_OTH_V = (set(KW_VALS) | set(KV_VALS)) - {dict(L_KY)[A394]}
                check("%s window: 0x9a0394 refuses the other kw / kv values (8 of the 9) and kze's / K6's 0x000028C8 (%s), their xor 1 / 0x100 / 0x80000000, 0, 0xffffffff and the values of every other candidate; it passes only %08x (written) and %08x (the k4 value before)"
                      % (KYH, ", ".join("%08x" % x_ for x_ in sorted(KW_OTH_V | {0x28C8})), dict(L_KY)[A394], KY_BEFORE[A394]),
                      not any(accepted(A394, x_) for v_ in KW_OTH_V | {0x28C8} for x_ in {v_, v_ ^ 1, v_ ^ 0x100, v_ ^ 0x80000000})
                      and {x_ for x_ in cand_y | {0, 0xFFFFFFFF, 0x28C8, 0x2898, 0x20C8, 0x24B0} | set(KV_VALS) if accepted(A394, x_)} == {dict(L_KY)[A394], KY_BEFORE[A394]})
            gky_ = Guarded(FakeBar0())
            check("%s window: through Guarded.raw_wr too, the first row of %s, MR1 0x92 and CONFIG1 0x30C44419 are refused" % (KYH, OTH_TXT),
                  _refuses(gky_.raw_wr, L_OTH[0][0], L_OTH[0][1]) and _refuses(gky_.raw_wr, MR1, 0x00100092) and _refuses(gky_.raw_wr, C1, 0x30C44419))
        for w_, wb_ in (("k4pb0", S_BOOT), ("k5pb0", S_K4), ("k3pb0", S_BOOT), ("k0pb", S_BOOT), ("k3pb", S_BOOT), ("k2pb", S_K4), ("k6pb", S_K5)) + tuple((h_, S_K4) for h_ in KY_FAM_H if h_ != KYH):
            with k_window(k_pairs(w_, wb_, Q_V), "pb"):
                if w_ == "k6pb" and all(rv_ in K6_ROWS for rv_ in L_KY):
                    check("k6pb window: the rows of %s pass with their K6 values (the window of k6pb holds all six rows; unchanged by %s)" % (KYH, KYH), all(accepted(r_, v_) for r_, v_ in L_KY))
                elif w_ == "k6pb" and any(rv_ in K6_ROWS for rv_ in L_KY):
                    check("k6pb window: of the rows of %s exactly the ones that are K6 rows pass (with their K6 values), the others are refused" % KYH, all(accepted(r_, v_) == ((r_, v_) in K6_ROWS) for r_, v_ in L_KY))
                elif w_ in KY_FAM_ROWS and any(rv_ in KY_FAM_ROWS[w_] for rv_ in L_KY):
                    check("%s window: of the K6 rows of %s exactly the ones this hand writes too pass (with their K6 values), the others are refused" % (w_, KYH),
                          all(accepted(r_, v_) == ((r_, v_) in KY_FAM_ROWS[w_]) for r_, v_ in L_KY))
                else:
                    check("%s window: no value of the rows of %s passes (they are pairs of the %s window, and of the kxpb / k6pb windows for the K6 values only)" % (w_, KYH, KYH), not any(accepted(r_, v_) for r_, v_ in L_KY))
        KY_NC = [(r_, v_) for r_, v_ in L_KY if r_ in (A248, A250, A394)]
        if KY_NC:
            check("outside a window the K6 values of %s are refused (%s's rows)" % (", ".join("0x%06x" % r_ for r_, _ in KY_NC), KYH), K_ACTIVE[0] is None and all(_refuses(check_write, r_, v_) for r_, v_ in KY_NC))
        check("the guard is closed after the %s guard tests" % KYH, K_ACTIVE[0] is None and K_KIND[0] is None and SD_ACTIVE[0] is False)
        sty0_ = dict(S_K4)
        k_apply_op(sty0_, ("crows", tuple(L_KY)))
        check("k_apply_op with the %s crows op puts its %d rows into the k4 state: the %s state" % (KYH, NR_, KYN), sty0_ == KY_ST)
        # the happy path
        f, pg, pp = p_world(KY_PRE)
        pp += "." + KYN
        rc, out = kstep_run(f, pg, pp, KYH)
        NY_ = len(KY_W)
        check("%s: rc 0, last line 'STAGE2_STEP kstep-%s OK' (%s)" % (KYH, KYH, lastline(out)), rc == 0 and lastline(out) == "STAGE2_STEP kstep-%s OK" % KYH)
        check("%s: exact write order (%d writes): its %d rows between FBCTL bit 31 off and the second PRECH; no MR word, no CONFIG1 is written, none of the other K6 rows" % (KYH, NY_, NR_),
              seq_of(f) == KY_W and not any(r_ in KY_ALL_MR + (C1, 0x9A03E4, 0x9A0254) + tuple(KY_NOT) for r_, _ in seq_of(f)))
        ciy_ = KY_W.index(C31OFF, KY_W.index(C31ON)) + 1
        check("%s: only the two writes of encl_on go through the bar's write, all others (rows, commands) are posted raw writes" % KYH, [k_ for k_, _, _, _ in f.log] == ["wr"] * 2 + ["raw"] * (NY_ - 2))
        check("%s: nothing is read between the %d rows; exactly one read of PMC_BOOT_0 follows the last row (before the second PRECH)" % (KYH, NR_),
              all(f.log[k_][3] == [] for k_ in range(ciy_, ciy_ + NR_)) and f.log[ciy_ + NR_][3] == [0])
        i_offy, i_ony = KY_W.index(QR_OFF), KY_W.index(QR_ON)
        winy_ = [r_ for k_ in range(i_offy + 1, i_ony + 1) for r_ in f.log[k_][3]]
        check("%s: the reads while the auto refresh is off (refr_off .. refr_on) are REFR's read back and PMC_BOOT_0 after the rows: %s" % (KYH, winy_), winy_ == [0x9A0210, 0])
        check("%s: PRECH / REFC are written 2 / 2 times with 1; no write to 0x9a0218; the busy waits are 3 x 1 us" % KYH,
              [v_ for _, r_, v_, _ in f.log if r_ == 0x9A0314] == [1, 1] and [v_ for _, r_, v_, _ in f.log if r_ == 0x9A0310] == [1, 1] and not any(r_ == 0x9A0218 for _, r_, _, _ in f.log)
              and [s_ for s_, _ in wait_ev] == [1e-6] * 3)
        check("%s: final state = the %s state (13 registers, broadcast and 16 unicast copies), MR0 3, CONFIG1 0x30C44395, MR1..3 as in k4 (MR2 0x9e), SELF_REF 0, ALERT idle, ENCL 0, FBCTL 0x07901800, REFR v" % (KYH, KYN),
              state13(f) == KY_ST and uni13_ok(f, KY_ST) and f.r[0x9A0300] == 3 and f.r[SELF_REF] == 0 and f.r[ALERT] == ALERT_IDLE and f.r[0x9A0280] == 0 and f.r[0x9A0200] == 0x07901800
              and f.r[0x9A0210] == Q_V and (f.r[MR1], f.r[MR2], f.r[MR3]) == (0x00100092, 0x0020009E, 0x003000E7) and f.r[C1] == 0x30C44395)
        check("%s: TIMING0..2_GEN follow: %08x %08x %08x" % ((KYH,) + KY_GEN), (f.r[G0], f.r[G1], f.r[G2]) == KY_GEN)
        check("%s: violations of the fake's model are those by design (the %d CONFIG rows are written outside the self-refresh: a pb hand has none)" % (KYH, NR_),
              f.violations == ["controller row %06x <- %08x while SELF_REF = 0" % rv_ for rv_ in L_KY])
        check("%s: the reads after the last write: each of its %d registers once read back and once on the broadcast of the agreement (2), each unicast copy once; TIMING*_GEN read" % (KYH, NR_),
              all(f._reads.count(r_) == 2 and all(f._reads.count(unicast(r_, i_)) == 1 for i_ in range(NFBPA)) for r_, _ in L_KY) and f._reads.count(G0) >= 1)
        check("%s: signals blocked before the first write and released after the last; SCHED_FIFO on / off around the window; sync once before; no sleep" % KYH,
              sig_ev == [("block", 0), ("unblock", NY_, "oldmask")] and rt_ev == [("on", 0), ("off", NY_)] and sync_ev == [0] and k_sleeps == [])
        plyf_ = open(pp).read().splitlines()
        check("%s: the progress file: a, a (enclosure), w, the ops (crows between cmd31-off and the second prech, check, gen last), one wr line per write, refresh-off, refr, cmd, pll-cfg, result; no MR0 line" % KYH,
              kletters(pp) == ["a", "a", "w"] + K6_OPS + ["wr"] * NY_ + ["refresh-off", "refr", "cmd", "pll-cfg", "result"] and plyf_[-1].startswith("KSTEP %s result OK" % KYH) and not any("MR0 before" in ln_ for ln_ in plyf_))
        check("%s: the crows line names %s; the check line names %s; there is no post line" % (KYH, KY_CROWS, KY_CHK),
              any(ln_.startswith("KSTEP %s crows crows: %s: posted writes in the enclosure, read back by the check op after the enclosure is closed [+" % (KYH, KY_CROWS)) for ln_ in plyf_)
              and any(ln_.startswith("KSTEP %s check read back and unicast agreement of %s" % (KYH, KY_CHK)) for ln_ in plyf_) and not any(" post " in ln_ for ln_ in plyf_))
        rly_ = [ln_ for ln_ in plyf_ if " refresh-off " in ln_]
        check("%s: the refresh-off line counts 2 reads made while the auto refresh was off (REFR's read back, PMC_BOOT_0 after the rows)" % KYH,
              len(rly_) == 1 and re.match(r"^KSTEP %s refresh-off \d+\.\.\d+ us, reads 2( over 31 us)?$" % KYH, rly_[0]) is not None)
        check("%s: both flags closed afterwards" % KYH, K_ACTIVE[0] is None and K_KIND[0] is None and SD_ACTIVE[0] is False)
        # the chain on one card: k4pb0 (verify k4), then this hand (verify of its state): the fake BAR0 reaches the state; the verify of every other state after it is FAIL
        f, pg, pp = p_world()
        for h_, vstage in (("k4pb0", "k4"), (KYH, KYN)):
            f.log.clear()
            f._attempts = 0
            rc, out = kstep_run(f, pg, pp, h_)
            check("chain k4pb0 %s on one card: %s OK" % (KYH, h_), rc == 0 and lastline(out) == "STAGE2_STEP kstep-%s OK" % h_)
            rc, last = run("verify", vstage, f, env=sd_env(), snap=sp, ndiv=82)
            check("verify %s after %s: OK (the state after %s is %s)" % (vstage, h_, h_, vstage), rc == 0)
        check("the %s chain ends in the %s state (13 words, 16 unicast copies each), TIMING*_GEN as the literal GEN, MR0 stays 3" % (KYH, KYN),
              state13(f) == KY_ST and uni13_ok(f, KY_ST) and (f.r[G0], f.r[G1], f.r[G2]) == KY_GEN and f.r[0x9A0300] == 3)
        for vs_ in ("k4", "k5", "k6", "k6x", "k4r", "k5x") + tuple(n_ for n_ in KY_FAM_N if n_ != KYN):
            rc, last = run("verify", vs_, f, env=sd_env(), snap=sp, ndiv=82)
            check("verify %s on the %s card is FAIL" % (vs_, KYN), rc == 1)
        # a hand of this family accepts a card only in the k4 state
        for refused_ in (KYH,) + tuple(h_ for h_ in KY_FAM_H if h_ != KYH) + ("k6pb",):
            f, pg, pp = p_world(KY_PRE)
            for r_, v_ in KY_ST.items():
                poke(f, r_, v_)
            f.r[G1] = KY_GEN[1]
            rc, out = kstep_run(f, pg, pp, refused_)
            check("%s on a card in the %s state is refused: precondition 12 (it accepts before %s only), nothing written" % (refused_, KYN, K_P_BEFORE[refused_][0]),
                  rc == 12 and k_untouched(f) and "nothing written" in lastline(out))
        for pre_ in ((), ("k4r",), ("k4", "k5"), ("k4", "k5", "k6"), ("k4", "k5x")):
            f, pg, pp = p_world(pre_)
            rc, out = kstep_run(f, pg, pp, KYH)
            check("%s after %s is refused (precondition 12: it accepts before ('k4',)), nothing written" % (KYH, pre_[-1] if pre_ else "boot"), rc == 12 and k_untouched(f) and "nothing written" in lastline(out))
        f, pg, pp = p_world(("k4", "k5"))
        rc, out = kstep_run(f, pg, pp, "k6pb")
        check("k6pb after k4, k5 still passes (the k5 card; the %s state is not in its way)" % KYN, rc == 0 and state13(f) == S_K6)
        # the dry run
        f, pg, pp = p_world(KY_PRE)
        buf_dry = io.StringIO()
        cur[0] = f
        ctx_dry = Ctx(sd_env(), lambda w: f, sp, True, ndiv=82, progress=pp, pg_bar=lambda: pg, envcheck=mk_envcheck(sd_env()))
        with contextlib.redirect_stdout(buf_dry):
            rc = execute("kstep", KYH, ctx_dry)
        check("kstep %s --dry-run: rc 0, nothing written; the crows op names its %d rows with their values, there is no post op, the gen op is there" % (KYH, NR_),
              rc == 0 and not f.log and "(dry run) crows" + "".join(" %06x<-%08x" % rv_ for rv_ in L_KY) in buf_dry.getvalue() and "(dry run) post" not in buf_dry.getvalue() and "(dry run) gen" in buf_dry.getvalue())
        # failures: no MR is written, so every failure up to the check goes through the way out of k_abort (the rows back in reverse order to the k4 values): REBOOT_NOT_NEEDED
        for kind_ in ("fail_writes", "fail_exit"):
            for j_ in range(NR_):
                n_ = ciy_ + j_ + 1
                f, pg, pp = p_world(KY_PRE)
                setattr(f, kind_, {n_})
                rc, out = kstep_run(f, pg, pp, KYH)
                back_ = [(r_, S_K4[r_]) for r_, _ in reversed(L_KY[:j_ + 1])]
                check("%s: %s at CONFIG row %d (write #%d): rc 1, REBOOT_NOT_NEEDED; the way out is REFR <- v, the rows back in reverse order %s, ENCL <- 0, FBCTL back; the 13 registers are the k4 state"
                      % (KYH, kind_, j_ + 1, n_, ["%06x" % r_ for r_, _ in back_]),
                      rc == 1 and "REBOOT_NOT_NEEDED" in out and "AFTER-MR" not in out and seq_of(f) == KY_W[:n_ - 1] + [QR_ON] + back_ + QE_OFF and not any(r_ in KY_ALL_MR for r_, _ in seq_of(f))
                      and state13(f) == S_K4 and f.r[0x9A0210] == Q_V and f.r[0x9A0280] == 0 and f.r[0x9A0200] == 0x07901800 and f.r[SELF_REF] == 0 and f.r[ALERT] == ALERT_IDLE)
        for exc_ in (RuntimeError, SystemExit):
            f, pg, pp = p_world(KY_PRE)
            f.__class__ = FailAfterRows
            f.n_logged, f.exc = ciy_ + NR_, exc_
            rc, out = kstep_run(f, pg, pp, KYH)
            back_ = [(r_, S_K4[r_]) for r_, _ in reversed(L_KY)]
            check("%s: the PMC_BOOT_0 read after the %d rows raises %s: rc 1, REBOOT_NOT_NEEDED, all rows back in reverse order, no MR written" % (KYH, NR_, exc_.__name__),
                  f.fired and rc == 1 and "REBOOT_NOT_NEEDED" in out and seq_of(f) == KY_W[:ciy_ + NR_] + [QR_ON] + back_ + QE_OFF and state13(f) == S_K4 and not any(r_ in KY_ALL_MR for r_, _ in seq_of(f)))
        for r_, v_ in L_KY:
            f, pg, pp = p_world(KY_PRE)
            gained_ = v_ & ~S_K4[r_]
            f.wmask = dict(f.wmask)
            if gained_:
                mbit_, mstate_, rbn_ = 1 << (gained_.bit_length() - 1), S_K4, "REBOOT_NOT_NEEDED"
            else:                                                                   # kva / kvb: the value gains no bit over k4's, so the lowest set bit of the value is the one that does not exist; the way back then cannot restore k4's value (the row reads k4's value without that bit): the abort says REBOOT_NEEDED (IMPL-NOTES, open point)
                mbit_ = v_ & -v_
                mstate_ = dict(S_K4)
                mstate_[r_] = S_K4[r_] & ~mbit_
                rbn_ = "REBOOT_NEEDED"
            f.wmask[r_] = 0xFFFFFFFF ^ mbit_
            rc, out = kstep_run(f, pg, pp, KYH)
            back_ = [(rr_, S_K4[rr_]) for rr_, _ in reversed(L_KY)]
            check("%s: %s reads back different from what was written (a bit it gains does not exist): STEP_FAIL check, rc 1, no MR written, the rows go back in reverse order, REBOOT_NOT_NEEDED"
                  % (KYH, k_reg_label(r_)), rc == 1 and re.search(r"^STEP_FAIL kstep-%s check: .* %s$" % (KYH, rbn_), out, re.M) and seq_of(f) == KY_W + back_ and state13(f) == mstate_)
            f, pg, pp = p_world(KY_PRE)
            f.skip_uni_regs = {r_}
            rc, out = kstep_run(f, pg, pp, KYH)
            check("%s: the 16 unicast copies of %s do not follow the write: the check op fails (the agreement), rc 1, no MR written, REBOOT_NOT_NEEDED" % (KYH, k_reg_label(r_)),
                  rc == 1 and re.search(r"^STEP_FAIL kstep-%s check: .* REBOOT_NOT_NEEDED$" % KYH, out, re.M) and seq_of(f)[:NY_] == KY_W and not any(rr_ in KY_ALL_MR for rr_, _ in seq_of(f)))
        f, pg, pp = p_world(KY_PRE)
        f.freeze_gen = True
        rc, out = kstep_run(f, pg, pp, KYH)
        if KY_GEN != GEN_K4_LIT:
            check("%s: TIMING0..2_GEN do not follow the rows: STEP_FAIL ... gen: GenMismatch ... REBOOT_NEEDED, rc 1, nothing written after the window, the rows stay (the %s state)" % (KYH, KYN),
                  rc == 1 and re.search(r"^STEP_FAIL kstep-%s gen: GenMismatch: .* REBOOT_NEEDED$" % KYH, out, re.M) and seq_of(f) == KY_W and state13(f) == KY_ST)
        else:
            check("%s: its GEN is k4's GEN (the rows do not move TIMING*_GEN), so a frozen GEN is not a mismatch: rc 0, the %s state, the GEN check cannot tell here" % (KYH, KYN),
                  rc == 0 and seq_of(f) == KY_W and state13(f) == KY_ST and (f.r[G0], f.r[G1], f.r[G2]) == GEN_K4_LIT)
        check("the guard is closed after the %s failures" % KYH, K_ACTIVE[0] is None and K_KIND[0] is None)

    # ---- the kd5pb, kd3pb, kd6pb and kd7pb hands (SCRIPT-SPEC-KD2.md, SCRIPT-SPEC-KD3.md): the MR group of k4pb0 on the kuc state with MR1 OP7:5 = 5 (0xB2) / 3 (0x72) / 6 (0xD2) / 7 (0xF2); no CONFIG row; the GEN check after the check; literals written here
    L_KD5_POST = [(MR2, 0x0020009E), (MR1, 0x001000B2), (MR3, 0x003000E7), K0]
    L_KD3_POST = [(MR2, 0x0020009E), (MR1, 0x00100072), (MR3, 0x003000E7), K0]
    L_KD6_POST = [(MR2, 0x0020009E), (MR1, 0x001000D2), (MR3, 0x003000E7), K0]
    L_KD7_POST = [(MR2, 0x0020009E), (MR1, 0x001000F2), (MR3, 0x003000E7), K0]
    KD_PRE, KD_BEFORE = ("k4", "kucpb"), S_KUC
    KD_ALL = (("kd5pb", "kd5", L_KD5_POST, S_KD5, GEN_KD5_LIT, 0x001000B2), ("kd3pb", "kd3", L_KD3_POST, S_KD3, GEN_KD3_LIT, 0x00100072),
              ("kd6pb", "kd6", L_KD6_POST, S_KD6, GEN_KD6_LIT, 0x001000D2), ("kd7pb", "kd7", L_KD7_POST, S_KD7, GEN_KD7_LIT, 0x001000F2))
    KD_SPECS = tuple(e_ + (tuple(o_[5] for o_ in KD_ALL if o_ is not e_), tuple(o_[0] for o_ in KD_ALL if o_ is not e_)) for e_ in KD_ALL)       # + the MR1 words and the names of the three other hands
    KD_HANDS = tuple(e_[0] for e_ in KD_ALL)
    KD_STATES = tuple(e_[3] for e_ in KD_ALL)
    KD_MR1S = tuple(e_[5] for e_ in KD_ALL)
    KD_POSTS = (KD5PB_POST, KD3PB_POST, KD6PB_POST, KD7PB_POST)
    KD_MR23 = ((MR2, 0x002000B2), (MR3, 0x003000B2), (MR3, 0x00300072), (MR2, 0x00200072), (MR2, 0x002000D2), (MR3, 0x003000D2), (MR3, 0x003000F2), (MR2, 0x002000F2))   # MR2 / MR3 words carrying the MR1 bytes of the kd hands
    KD_CFG_REGS = (C0, C1, C2, C3, C4, A3E4, A254, A248, A250, A394)
    check("MR_ALLOWED_PB is the literal MR1 {0xb2, 0x72, 0xd2, 0xf2} only; MR_ALLOWED, WRITE_OK, MR_NUM are as before; the four MR1 words are in no table of the form / pair layers (ALLOWED_PAIRS, CONFIG_ALLOWED)",
          MR_ALLOWED_PB == {0x9A0330: {0xB2, 0x72, 0xD2, 0xF2}} and MR_ALLOWED == {0x9A0330: {0x8F, 0x92}, 0x9A0334: {0x9E, 0xBF}, 0x9A0338: {0xE0, 0xE7}}
          and not any((MR1, v_) in ALLOWED_PAIRS for v_ in KD_MR1S) and all(v_ not in w_ for v_ in KD_MR1S for w_ in CONFIG_ALLOWED.values()))
    check("KD5PB_POST / KD3PB_POST / KD6PB_POST / KD7PB_POST are the literal groups; MR1 differs from K4_MR's only in OP7:5 (5 / 3 / 6 / 7 against 4: the bits 7:5), nWR (the bits 4:0 = 0x12) is k4's; MR2 is kuc's 0x9e, MR3 is K4_MR's, MR0 3",
          KD5PB_POST == tuple(L_KD5_POST) and KD3PB_POST == tuple(L_KD3_POST) and KD6PB_POST == tuple(L_KD6_POST) and KD7PB_POST == tuple(L_KD7_POST)
          and all(K_PPOST[h_] == g_ for h_, g_ in zip(KD_HANDS, KD_POSTS))
          and [dict(g_)[MR1] >> 5 & 7 for g_ in KD_POSTS] == [5, 3, 6, 7] and dict(K4_MR)[MR1] >> 5 & 7 == 4
          and all(dict(g_)[MR1] & 0x1F == dict(K4_MR)[MR1] & 0x1F == 0x12 and dict(g_)[MR1] >> 8 == dict(K4_MR)[MR1] >> 8 for g_ in KD_POSTS)
          and all(dict(g_)[MR2] == S_KUC[MR2] == 0x0020009E and dict(g_)[MR3] == dict(K4_MR)[MR3] == S_KUC[MR3] and g_[3] == K0 and len(g_) == 4 for g_ in KD_POSTS))
    check("kd5, kd3, kd6, kd7 are kuc with exactly MR1 = 0x001000b2 / 0x00100072 / 0x001000d2 / 0x001000f2 changed; the 13 words of the four and kuc are five different states; k_state_named gives them; each differs from every other known state",
          all({r_ for r_ in SD_REGS if st_[r_] != S_KUC[r_]} == {MR1} and st_[MR1] == v_ and len(st_) == 13 for st_, v_ in zip(KD_STATES, KD_MR1S))
          and len({tuple(sorted(s_.items())) for s_ in KD_STATES + (S_KUC,)}) == 5 and all(k_state_named(n_) == st_ for n_, st_ in zip(("kd5", "kd3", "kd6", "kd7"), KD_STATES))
          and all(any(st_[r_] != LIT_STATES[m_][r_] for r_ in SD_REGS) for st_ in KD_STATES for m_ in LIT_STATES if m_ not in ("kd5", "kd3", "kd6", "kd7")))
    check("GEN of kd5, kd3, kd6 and kd7: exactly kuc's and k4's (MR1 is no CONFIG word: no TIMING*_GEN field moves in the model); the literal agrees with k_gen_expect",
          GEN_KD5_LIT == GEN_KD3_LIT == GEN_KD6_LIT == GEN_KD7_LIT == GEN_KUC_LIT == GEN_K4_LIT != GEN_KX_LIT and all(tuple(k_gen_expect(s_)[g_] for g_ in GEN) == GEN_KD5_LIT for s_ in KD_STATES))
    check("K_PHANDS: kucpb, kd5pb, kd3pb, kd6pb, kd7pb, k6pb, k6all in this order at the end; each kd hand once in K_PHANDS, a pb hand, K_P_BEFORE is ('kuc',), not in K_AFTER_NAME, not an old or q hand; kd5, kd3, kd6 and kd7 are state names and verify stages",
          K_PHANDS[-7:] == ("kucpb", "kd5pb", "kd3pb", "kd6pb", "kd7pb", "k6pb", "k6all") and all(K_PHANDS.count(h_) == 1 and K_KINDS[h_] == "pb" and k_kind(h_) == "pb" and K_P_BEFORE[h_] == ("kuc",) and k_before_names(h_) == ("kuc",)
                                                                       and h_ not in {x_[0] for x_ in K_AFTER_NAME} and h_ not in set(K_HANDS) | set(K_QHANDS) for h_ in KD_HANDS)
          and all(n_ in K_STATE_NAMES and n_ in K_VERIFY_STAGES for n_ in ("kd5", "kd3", "kd6", "kd7")) and K_STATE_NAMES[-5:] == ("kuc", "kd5", "kd3", "kd6", "kd7") and K_VERIFY_STAGES[-5:] == ("kuc", "kd5", "kd3", "kd6", "kd7"))
    check("no kd hand has a crows op or a rows op; kucpb still has the crows op and no post op",
          not any(o_[0] in ("crows", "rows") for h_ in KD_HANDS for o_ in k_plan(h_)) and any(o_[0] == "crows" for o_ in k_plan("kucpb")) and not any(o_[0] == "post" for o_ in k_plan("kucpb")))
    for KDH, KDN, L_KD, KD_ST, KD_GEN, KD_MR1, KD_OTH_MR1S, KD_OTHS in KD_SPECS:
        KD_W = QE_ON + [QR_OFF, RC, C31ON, PC, C31OFF, PC, RC, QR_ON] + L_KD + QE_OFF               # the literal write sequence: the plan of k3pb0 with this hand's group, no CONFIG row
        LP_W[KDH], LP_GROUP[KDH], LP_PRE[KDH], LP_BEFORE[KDH], LP_KIND[KDH] = KD_W, L_KD, KD_PRE, KD_BEFORE, "pb"                 # the failure loop below runs over all of K_PHANDS
        KD_OPS = ["encl-on", "refr-off", "refc", "cmd31-on", "prech", "cmd31-off", "prech", "refc", "refr-on", "post", "encl-off", "check", "gen"]
        plk_ = k_plan(KDH)
        plk_lit_ = [("encl_on",), ("refr_off",), T1, ("refc",), T1, ("cmd31_on",), ("prech",), ("cmd31_off",), ("prech",), ("refc",), ("refr_on",), ("post", tuple(L_KD), "defer"), T1, ("encl_off",), ("check", tuple(L_KD)), ("gen",)]
        check("k_plan(%s) is the literal op list (the plan of k3pb0 with the group MR2, MR1 0x%02x, MR3, MR0, and the gen op after the check); without post, check and gen it is the plan of k2pb; k_variants is (%s,)" % (KDH, KD_MR1 & 0xFF, KDH),
              plk_ == plk_lit_ and k_variants(KDH) == (KDH,) and [o_ for o_ in plk_ if o_[0] not in ("post", "check", "gen")] == k_plan("k2pb"))
        wantk_ = set(k_pairs("k2pb", KD_BEFORE, Q_V)) | set(L_KD)
        check("k_pairs(%s, kuc) = the pairs of k2pb + its four MR pairs; the same for the default state; no CONFIG pair (CONFIG0..4, 0x9a0248, 0x9a0250, 0x9a0254, 0x9a0394, 0x9a03e4); MR1 only 0x%08x" % (KDH, KD_MR1),
              set(k_pairs(KDH, KD_BEFORE, Q_V)) == wantk_ and set(k_pairs(KDH, None, Q_V)) == wantk_ and {p_ for p_ in wantk_ if p_[0] == MR1} == {(MR1, KD_MR1)}
              and not any(r_ in KD_CFG_REGS for r_, _ in wantk_))
        check("k_state_after(%s, kuc) is the %s state (13 registers); without a state given the first accepted one (kuc) is taken; k_state_named('%s') is the same; MR0 is not one of the 13 registers" % (KDH, KDN, KDN),
              k_state_after(KDH, S_KUC) == KD_ST and k_state_after(KDH) == KD_ST and k_state_named(KDN) == KD_ST and 0x9A0300 not in KD_ST)
        cand_k = (cand_p | {3, 0x83, 0x92, 0x00100092, 0xBF, 0x002000BF, 0xE7, 0x003000E7, 0x0010008F, 0x003000E0, 0x0020009E, 0x0020009F, 0x30C44419, 0x30C44395, 0x01B09F4A, 0x0167574A, 5, 4}
                  | {v_ for _, v_ in KD_W} | {KD_ST[r_] for r_ in KD_ST} | {0x00100012 | (n_ << 5) for n_ in range(8)} | {v_ ^ (1 << b_) for v_ in KD_MR1S for b_ in range(32)}
                  | {0x00200000 | (n_ << 5) | 0x1E for n_ in range(8)} | {0x00300000 | (n_ << 5) | 7 for n_ in range(8)})
        want2k_ = wantk_ | {(SELF_REF, 0), (SELF_REF, 1), (ALERT, 0x80000D07), (ALERT, 0x00000D07)}
        acck_ = set()
        with k_window(k_pairs(KDH, KD_BEFORE, Q_V), "pb"):
            for r_ in regs_q:
                for v_ in cand_k:
                    if accepted(r_, v_):
                        acck_.add((r_, v_))
        check("guard brute force inside the %s window (%d candidate values, %d registers): exactly its pairs plus SELF_REF / ALERT (%d); every other value of every register is refused" % (KDH, len(cand_k), len(regs_q), len(acck_)),
              acck_ == want2k_)
        with k_window(k_pairs(KDH, KD_BEFORE, Q_V), "pb"):
            check("%s window: MR1 passes with 0x%08x only: the k4 value 0x92, kuc's 0x8f, the other three hands' %s, every other OP7:5 (0..7) and every one-bit change of 0x%08x are refused; MR2 passes 0x9e only (0xbf refused), MR3 0xe7 only (0xe0 refused), MR0 3 only"
                  % (KDH, KD_MR1, "/".join("0x%02x" % (v_ & 0xFF) for v_ in KD_OTH_MR1S), KD_MR1),
                  accepted(MR1, KD_MR1) and not accepted(MR1, 0x00100092) and not accepted(MR1, 0x0010008F) and not any(accepted(MR1, v_) for v_ in KD_OTH_MR1S)
                  and not any(accepted(MR1, 0x00100012 | (n_ << 5)) for n_ in range(8) if (0x00100012 | (n_ << 5)) != KD_MR1) and not any(accepted(MR1, KD_MR1 ^ (1 << b_)) for b_ in range(32))
                  and accepted(MR2, 0x0020009E) and not accepted(MR2, 0x002000BF) and accepted(MR3, 0x003000E7) and not accepted(MR3, 0x003000E0) and accepted(0x9A0300, 3) and not accepted(0x9A0300, 0x83))
            check("%s window: no CONFIG word of any known state (CONFIG0..4, 0x9a0248, 0x9a0250, 0x9a0254, 0x9a0394, 0x9a03e4 of k4, k5, kuc, K6 and the kx / kz / kw / kv states) passes, nor any candidate value: this hand writes no CONFIG row" % KDH,
                  not any(accepted(r_, st_[r_]) for st_ in LIT_STATES.values() for r_ in KD_CFG_REGS) and not any(accepted(r_, v_) for r_ in KD_CFG_REGS for v_ in cand_k | {0xFFFFFFFF}))
            gkd_ = Guarded(FakeBar0())
            check("%s window: through Guarded.wr and raw_wr too, the other three hands' MR1 values, MR1 0x92 and a CONFIG0 row are refused; its own MR1 passes the guard" % KDH,
                  all(_refuses(gkd_.raw_wr, MR1, v_) and _refuses(gkd_.wr, MR1, v_) for v_ in KD_OTH_MR1S) and _refuses(gkd_.raw_wr, MR1, 0x00100092) and _refuses(gkd_.raw_wr, C0, 0x114F9537) and not _refuses(gkd_.raw_wr, MR1, KD_MR1))
        # the MR1 value of this hand passes the form layer only inside a window of kind pb whose own pairs hold it
        for kind_ in ("", "q", "p", None):
            with k_window({(MR1, KD_MR1)}, kind_):
                check("a window of kind %r whose K_ACTIVE holds (MR1, 0x%08x): MR1 is refused (the form layer takes the kd values only in a pb window)" % (kind_, KD_MR1), not accepted(MR1, KD_MR1))
        with k_window({(MR1, KD_MR1)}, "pb"):
            check("a pb window whose K_ACTIVE holds (MR1, 0x%08x): passes; the other three hands' MR1 words, not in K_ACTIVE, are refused" % KD_MR1, accepted(MR1, KD_MR1) and not any(accepted(MR1, v_) for v_ in KD_OTH_MR1S))
        for oth_ in KD_OTH_MR1S:
            with k_window({(MR1, oth_)}, "pb"):
                check("a pb window whose K_ACTIVE holds only another hand's (MR1, 0x%08x): this hand's MR1 is refused" % oth_, not accepted(MR1, KD_MR1))
        check("outside a window (K_ACTIVE None) MR1 0x%08x is refused by check_write and by the form layer alone; the form layer given the extra table takes it, but not other bytes, other bits, MR2 / MR3 (with any of the four kd MR1 bytes)" % KD_MR1,
              K_ACTIVE[0] is None and _refuses(check_write, MR1, KD_MR1) and _refuses(check_form, MR1, KD_MR1) and not _refuses(check_form, MR1, KD_MR1, MR_ALLOWED_PB)
              and _refuses(check_form, MR1, 0x00100052, MR_ALLOWED_PB) and _refuses(check_form, MR1, KD_MR1 | 0x100, MR_ALLOWED_PB)
              and all(_refuses(check_form, r_, v_, MR_ALLOWED_PB) for r_, v_ in KD_MR23))
        with sd_window():
            check("inside the sd window MR1 0x%08x is refused (not a row of the sd table)" % KD_MR1, _refuses(check_write, MR1, KD_MR1))
        with k_window({(MR1, v_) for v_ in range(0x00100000, 0x00100100)} | set(KD_MR23), "pb"):
            check("a pb window whose K_ACTIVE holds every MR1 word 0x001000vv and MR2 / MR3 with the bytes 0xb2 / 0x72: MR1 passes the form layer for vv in {0x8f, 0x92, 0xb2, 0x72, 0xd2, 0xf2} only; MR2 / MR3 with 0xb2 / 0x72 / 0xd2 / 0xf2 are refused",
                  {v_ & 0xFF for v_ in range(0x00100000, 0x00100100) if accepted(MR1, v_)} == {0x8F, 0x92, 0xB2, 0x72, 0xD2, 0xF2} and not any(accepted(r_, v_) for r_, v_ in KD_MR23))
        with k_window({(MR1, v_) for v_ in range(0x00100000, 0x00100100)}, "p"):
            check("a p window (not pb) whose K_ACTIVE holds every MR1 word 0x001000vv: MR1 passes the form layer for vv in {0x8f, 0x92} only (the extra table is not used)",
                  {v_ & 0xFF for v_ in range(0x00100000, 0x00100100) if accepted(MR1, v_)} == {0x8F, 0x92})
        for w_ in [h_ for h_ in K_PHANDS if h_ != KDH]:
            with k_window(k_pairs(w_, None, Q_V), "pb"):
                check("%s window: MR1 0x%08x of %s is refused (a pair of the %s window only)" % (w_, KD_MR1, KDH, KDH), not accepted(MR1, KD_MR1))
        for w_ in ("k4pb0", "k5pb0", "k3pb0", "k0pb", "k3pb", "k2pb", "k6pb", "kucpb") + tuple(h_ for h_ in KD_HANDS if h_ != KDH):
            with k_window(k_pairs(w_, None, Q_V), "pb"):
                check("%s window: MR2 0x9e, MR3 0xe7 and MR0 3 pass exactly when they are pairs of that window's own group (%s)" % (w_, ", ".join("%06x" % r_ for r_, _ in K_PPOST.get(w_, ())) or "no group"),
                      all(accepted(r_, v_) == ((r_, v_) in set(K_PPOST.get(w_, ()))) for r_, v_ in ((MR2, 0x0020009E), (MR3, 0x003000E7), (0x9A0300, 3))))
        with k_window(k_pairs("kucpb", None, Q_V), "pb"):
            check("kucpb window: its own rows pass (CONFIG0 0x114f9537, 0x9a0394 0x20a0), no MR word of %s passes (not even MR2 0x9e)" % KDH, accepted(C0, 0x114F9537) and accepted(A394, 0x000020A0) and not any(accepted(r_, v_) for r_, v_ in L_KD))
        check("the guard is closed after the %s guard tests" % KDH, K_ACTIVE[0] is None and K_KIND[0] is None and SD_ACTIVE[0] is False)
        stk0_ = dict(S_KUC)
        k_apply_op(stk0_, ("post", tuple(L_KD), "defer"))
        check("k_apply_op with the %s post op puts MR1 into the kuc state: the %s state (MR0 changes nothing)" % (KDH, KDN), stk0_ == KD_ST)
        # the happy path
        f, pg, pp = p_world(KD_PRE)
        pp += "." + KDN
        rc, out = kstep_run(f, pg, pp, KDH)
        NK_ = len(KD_W)
        gik_ = NK_ - 2 - len(L_KD)
        check("%s: rc 0, last line 'STAGE2_STEP kstep-%s OK' (%s)" % (KDH, KDH, lastline(out)), rc == 0 and lastline(out) == "STAGE2_STEP kstep-%s OK" % KDH)
        check("%s: exact write order (%d writes): the sequence of k3pb0 with the group MR2, MR1 0x%02x, MR3, MR0; no CONFIG row, no CONFIG1, none of the K6 rows" % (KDH, NK_, KD_MR1 & 0xFF),
              seq_of(f) == KD_W and not any(r_ in KD_CFG_REGS for r_, _ in seq_of(f)))
        if seq_of(f) == KD_W:
            check("%s: only the two writes of encl_on go through the bar's write, all others (commands, MRs) are posted raw writes; the first read after the refr_on write is REFR's read back (before the first MR); nothing is read between the MR writes" % KDH,
                  [k_ for k_, _, _, _ in f.log] == ["wr"] * 2 + ["raw"] * (NK_ - 2) and f.log[gik_][3] == [0x9A0210] and all(f.log[k_][3] == [] for k_ in range(gik_ + 1, gik_ + len(L_KD))))
            i_offk, i_onk = KD_W.index(QR_OFF), KD_W.index(QR_ON)
            wink_ = [r_ for k_ in range(i_offk + 1, i_onk + 1) for r_ in f.log[k_][3]]
            check("%s: the only read while the auto refresh is off (refr_off .. refr_on) is REFR's read back: %s" % (KDH, wink_), wink_ == [0x9A0210])
            check("%s: PRECH / REFC are written 2 / 2 times with 1; no write to 0x9a0218; the busy waits are 3 x 1 us" % KDH,
                  [v_ for _, r_, v_, _ in f.log if r_ == 0x9A0314] == [1, 1] and [v_ for _, r_, v_, _ in f.log if r_ == 0x9A0310] == [1, 1] and not any(r_ == 0x9A0218 for _, r_, _, _ in f.log)
                  and [s_ for s_, _ in wait_ev] == [1e-6] * 3)
            check("%s: final state = the %s state (13 registers, broadcast and 16 unicast copies), MR1 0x%08x, MR0 3 (broadcast and 16 unicast copies), CONFIG0 0x114f9537 and 0x9a0394 0x20a0 as in kuc, SELF_REF 0, ALERT idle, ENCL 0, FBCTL 0x07901800, REFR v" % (KDH, KDN, KD_MR1),
                  state13(f) == KD_ST and uni13_ok(f, KD_ST) and f.r[MR1] == KD_MR1 and f.r[0x9A0300] == 3 and all(f.r[unicast(0x9A0300, i_)] == 3 for i_ in range(NFBPA)) and f.r[C0] == 0x114F9537 and f.r[A394] == 0x000020A0
                  and f.r[SELF_REF] == 0 and f.r[ALERT] == ALERT_IDLE and f.r[0x9A0280] == 0 and f.r[0x9A0200] == 0x07901800 and f.r[0x9A0210] == Q_V)
            check("%s: TIMING0..2_GEN follow: %08x %08x %08x" % ((KDH,) + KD_GEN), (f.r[G0], f.r[G1], f.r[G2]) == KD_GEN)
            check("%s: violations of the fake's model are those by design (the MRs with no ALERT: a pb hand has none): %d" % (KDH, len(L_KD)),
                  f.violations == ["MR write %06x <- %08x while SELF_REF = 0, ALERT = 0" % rv_ for rv_ in L_KD])
            check("%s: the reads after the last write: each of MR2 MR1 MR3 MR0 once read back and once on the broadcast of the agreement (2), each unicast copy once; TIMING*_GEN read" % KDH,
                  all(f._reads.count(r_) == 2 and all(f._reads.count(unicast(r_, i_)) == 1 for i_ in range(NFBPA)) for r_, _ in L_KD) and f._reads.count(G0) >= 1)
            check("%s: signals blocked before the first write and released after the last; SCHED_FIFO on / off around the window; sync once before; no sleep" % KDH,
                  sig_ev == [("block", 0), ("unblock", NK_, "oldmask")] and rt_ev == [("on", 0), ("off", NK_)] and sync_ev == [0] and k_sleeps == [])
            plk2_ = open(pp).read().splitlines()
            check("%s: the progress file: a, a (enclosure), a (MR0), w, the ops (post, check, gen last; no crows), one wr line per write, refresh-off, refr, cmd, pll-cfg, result" % KDH,
                  kletters(pp) == ["a", "a", "a", "w"] + KD_OPS + ["wr"] * NK_ + ["refresh-off", "refr", "cmd", "pll-cfg", "result"] and plk2_[-1].startswith("KSTEP %s result OK" % KDH))
            check("%s: the post line names MR2, MR1, MR3, MR0; the check line names the same four registers; there is no crows line; the MR0 line is there" % KDH,
                  any(ln_.startswith("KSTEP %s post MR2, MR1, MR3, MR0: posted writes" % KDH) for ln_ in plk2_) and any(ln_.startswith("KSTEP %s check read back and unicast agreement of MR2, MR1, MR3, MR0" % KDH) for ln_ in plk2_)
                  and not any(" crows " in ln_ for ln_ in plk2_) and "KSTEP %s a MR0 before: 9a0300=00000003 (unicast same)" % KDH in plk2_)
            rlk_ = [ln_ for ln_ in plk2_ if " refresh-off " in ln_]
            check("%s: the refresh-off line counts 1 read made while the auto refresh was off (REFR's read back; the PMC_BOOT_0 read of the post is made after refr_on)" % KDH,
                  len(rlk_) == 1 and re.match(r"^KSTEP %s refresh-off \d+\.\.\d+ us, reads 1( over 31 us)?$" % KDH, rlk_[0]) is not None)
        check("%s: both flags closed afterwards" % KDH, K_ACTIVE[0] is None and K_KIND[0] is None and SD_ACTIVE[0] is False)
        # the chain on one card: k4pb0 (verify k4), kucpb (verify kuc), this hand (verify of its state); the verify of every other state after it is FAIL
        f, pg, pp = p_world()
        for h_, vstage in (("k4pb0", "k4"), ("kucpb", "kuc"), (KDH, KDN)):
            f.log.clear()
            f._attempts = 0
            rc, out = kstep_run(f, pg, pp, h_)
            check("chain k4pb0 kucpb %s on one card: %s OK" % (KDH, h_), rc == 0 and lastline(out) == "STAGE2_STEP kstep-%s OK" % h_)
            rc, last = run("verify", vstage, f, env=sd_env(), snap=sp, ndiv=82)
            check("verify %s after %s: OK (the state after %s is %s)" % (vstage, h_, h_, vstage), rc == 0)
        check("the %s chain ends in the %s state (13 words, 16 unicast copies each), TIMING*_GEN as the literal GEN, MR0 stays 3" % (KDH, KDN),
              state13(f) == KD_ST and uni13_ok(f, KD_ST) and (f.r[G0], f.r[G1], f.r[G2]) == KD_GEN and f.r[0x9A0300] == 3)
        for vs_ in tuple(n_ for n_ in K_VERIFY_STAGES if n_ != KDN) + ("k6",):
            rc, last = run("verify", vs_, f, env=sd_env(), snap=sp, ndiv=82)
            check("verify %s on the %s card is FAIL" % (vs_, KDN), rc == 1)
        # a kd hand accepts a card only in the kuc state
        for n_, st_ in LIT_STATES.items():
            if n_ == "kuc":
                continue
            f, pg, pp = p_world(KD_PRE)
            for r_, v_ in st_.items():
                poke(f, r_, v_)
            for g_, gv_ in k_gen_expect(st_).items():
                poke(f, g_, gv_)
            rc, out = kstep_run(f, pg, pp, KDH)
            check("%s on a card in the %s state is refused: precondition 12 (it accepts before ('kuc',) only), nothing written" % (KDH, n_), rc == 12 and k_untouched(f) and "nothing written" in lastline(out))
        for pre_ in ((), ("k4r",), ("k4",), ("k4", "k5"), ("k4", "k5", "k6"), ("k4", "k5x"), ("k4", "kzapb"), ("k4", "kvcpb"), ("k4", "kucpb", KDH)) + tuple(("k4", "kucpb", o_) for o_ in KD_OTHS):
            f, pg, pp = p_world(pre_)
            rc, out = kstep_run(f, pg, pp, KDH)
            check("%s after %s is refused (precondition 12: it accepts before ('kuc',)), nothing written" % (KDH, pre_[-1] if pre_ else "boot"), rc == 12 and k_untouched(f) and "nothing written" in lastline(out))
        for h_ in ("kucpb", "k6pb", "k4pb0", "k5pb0") + tuple(h_ for h_ in KY_FAM_H if h_ != "kucpb"):
            f, pg, pp = p_world(KD_PRE + (KDH,))
            rc, out = kstep_run(f, pg, pp, h_)
            check("%s on a card in the %s state is refused: precondition 12 (it accepts before %s only), nothing written" % (h_, KDN, "".join(K_P_BEFORE[h_])), rc == 12 and k_untouched(f) and "nothing written" in lastline(out))
        # the step-a check of MR0
        for what_, edit_ in (("one unicast copy 2", lambda f_: f_.r.__setitem__(unicast(0x9A0300, 5), 2)), ("the broadcast 2 (the copies 3)", lambda f_: f_.r.__setitem__(0x9A0300, 2)),
                             ("the broadcast and the copies 0", lambda f_: poke(f_, 0x9A0300, 0)), ("the broadcast and the copies 0x83", lambda f_: poke(f_, 0x9A0300, 0x83))):
            f, pg, pp = p_world(KD_PRE)
            edit_(f)
            rc, out = kstep_run(f, pg, pp, KDH)
            check("%s with MR0 %s: refused before the window, rc 12, nothing written, the line says MR0 before: ..." % (KDH, what_),
                  rc == 12 and k_untouched(f) and "nothing written" in lastline(out) and "MR0 before: 9a0300=" in out and "FAIL precondition" in lastline(out))
        # the dry run
        f, pg, pp = p_world(KD_PRE)
        buf_dry = io.StringIO()
        cur[0] = f
        ctx_dry = Ctx(sd_env(), lambda w: f, sp, True, ndiv=82, progress=pp, pg_bar=lambda: pg, envcheck=mk_envcheck(sd_env()))
        with contextlib.redirect_stdout(buf_dry):
            rc = execute("kstep", KDH, ctx_dry)
        check("kstep %s --dry-run: rc 0, nothing written; the post op names MR2 MR1 MR3 MR0 with their values, there is no crows op, the gen op is there" % KDH,
              rc == 0 and not f.log and ("(dry run) post 9a0334<-0020009e 9a0330<-%08x 9a0338<-003000e7 9a0300<-00000003" % KD_MR1) in buf_dry.getvalue() and "(dry run) crows" not in buf_dry.getvalue() and "(dry run) gen" in buf_dry.getvalue())
        # failures at the MR group: an MRS may be out (REBOOT_NEEDED), no CONFIG row to write back, no MR again (the way out writes ENCL <- 0 and FBCTL back only)
        for n_ in range(gik_ + 1, gik_ + len(L_KD) + 1):
            for kind_ in ("fail_writes", "fail_exit"):
                f, pg, pp = p_world(KD_PRE)
                setattr(f, kind_, {n_})
                rc, out = kstep_run(f, pg, pp, KDH)
                check("%s: %s at MR write #%d (%s): rc 1, REBOOT_NEEDED; the way out is ENCL <- 0 and FBCTL back only (no MR written again)" % (KDH, kind_, n_, k_reg_label(KD_W[n_ - 1][0])),
                      rc == 1 and "REBOOT_NEEDED" in out and "REBOOT_NOT_NEEDED" not in out and seq_of(f) == KD_W[:n_ - 1] + QE_OFF)
        for exc_ in (RuntimeError, SystemExit):
            f, pg, pp = p_world(KD_PRE)
            f.__class__ = FailAfterRows
            f.n_logged, f.exc = gik_ + len(L_KD), exc_
            rc, out = kstep_run(f, pg, pp, KDH)
            check("%s: the PMC_BOOT_0 read after the MR group raises %s: rc 1, REBOOT_NEEDED (the MRs are out), the way out is ENCL <- 0 and FBCTL back only" % (KDH, exc_.__name__),
                  f.fired and rc == 1 and "REBOOT_NEEDED" in out and "REBOOT_NOT_NEEDED" not in out and seq_of(f) == KD_W[:gik_ + len(L_KD)] + QE_OFF)
        # the check op: an MR that reads other than written, a unicast copy that differs (the write is posted: only the check sees it) -> REBOOT_NEEDED, nothing written afterwards
        for r_, v_ in L_KD:
            f, pg, pp = p_world(KD_PRE)
            f.wmask = dict(f.wmask)
            f.wmask[r_] = 0xFFFFFFFF ^ (v_ & -v_)                      # the lowest set bit of the value does not exist: it reads back different
            rc, out = kstep_run(f, pg, pp, KDH)
            check("%s: %s reads back %08x instead of %08x: the check op fails (STEP_FAIL ... check ... REBOOT_NEEDED), rc 1, no write after the window" % (KDH, k_reg_label(r_), f.r[r_], v_),
                  rc == 1 and re.search(r"^STEP_FAIL kstep-%s check: .* REBOOT_NEEDED$" % KDH, out, re.M) and seq_of(f) == KD_W)
            if v_ != KD_BEFORE.get(r_) and r_ != 0x9A0300:
                f, pg, pp = p_world(KD_PRE)
                f.skip_uni_regs = {r_}
                rc, out = kstep_run(f, pg, pp, KDH)
                check("%s: the 16 unicast copies of %s do not follow the write: the check op fails (the agreement), REBOOT_NEEDED, rc 1" % (KDH, k_reg_label(r_)),
                      rc == 1 and re.search(r"^STEP_FAIL kstep-%s check: .* REBOOT_NEEDED$" % KDH, out, re.M) and seq_of(f) == KD_W)
        f, pg, pp = p_world(KD_PRE)
        f.freeze_gen = True
        rc, out = kstep_run(f, pg, pp, KDH)
        check("%s: its GEN is kuc's GEN (the MR group moves no TIMING*_GEN field), so a frozen GEN is not a mismatch: rc 0, the %s state, the GEN check cannot tell here" % (KDH, KDN),
              rc == 0 and seq_of(f) == KD_W and state13(f) == KD_ST and (f.r[G0], f.r[G1], f.r[G2]) == GEN_K4_LIT)
        f, pg, pp = p_world(KD_PRE)
        poke(f, G1, GEN_KX_LIT[1])
        rc, out = kstep_run(f, pg, pp, KDH)
        check("%s: a card in the kuc state whose TIMING1_GEN is kx's (not the kuc value) is refused in step a (STEP_FAIL, rc 1: TIMING0..2_GEN do not follow the state after kuc), nothing written" % KDH,
              rc == 1 and k_untouched(f) and "TIMING0..2_GEN do not follow the state after kuc, nothing written" in out)
        check("the guard is closed after the %s failures" % KDH, K_ACTIVE[0] is None and K_KIND[0] is None)

    for h_ in K_PHANDS:                                                # every p hand, k0pb / k3pb0 / k4pb0 / k5pb0 included (review m-8)
        W_ = LP_W[h_]
        N_ = len(W_)
        for n_ in range(1, N_ + 1):
            for kind_ in ("fail_writes", "fail_exit"):
                f, pg, pp = p_world(LP_PRE.get(h_, ()))
                setattr(f, kind_, {n_})
                rc, out = kstep_run(f, pg, pp, h_)
                refusal, after_mr, exp_seq, exp_state = p_expect(h_, n_)
                flag = "REBOOT_NEEDED" if after_mr else "REBOOT_NOT_NEEDED"
                what_ = "RuntimeError" if kind_ == "fail_writes" else "SystemExit"
                tag_ = "%s write #%d of %d (%s)" % (h_, n_, N_, what_)
                if refusal:
                    check("%s fails: refusal path (before the first DRAM command), rc 13, SD_REFUSED ... %s, last line REFUSED" % (tag_, flag),
                          rc == 13 and re.search(r"^SD_REFUSED \S+ \S+: %s: .* %s$" % (what_, flag), out, re.M) and lastline(out).startswith("STAGE2_STEP kstep-%s REFUSED" % h_)
                          and "STEP_FAIL" not in out)
                else:
                    check("%s fails: STEP_FAIL kstep-%s ... %s, rc 1, last line FAIL (a DRAM command may be out: no SD_REFUSED)" % (tag_, h_, flag),
                          rc == 1 and re.search(r"^STEP_FAIL kstep-%s \S+: %s: .* %s$" % (re.escape(h_), what_, flag), out, re.M) and lastline(out).startswith("STAGE2_STEP kstep-%s FAIL" % h_)
                          and "SD_REFUSED" not in out)
                got_seq = [(r_, v_) for _, r_, v_, _ in f.log[n_ - 1:]]
                check("%s fails: the way out writes exactly %s (FBCTL bit 31 off first, REFR, rows, SELF_REF, ENCL / FBCTL, ALERT last; after an MR: the rest of the group, ENCL / FBCTL, ALERT)"
                      % (tag_, exp_seq), got_seq == exp_seq)
                check("%s fails: the 13 registers end as %s, SELF_REF 0, ALERT idle, ENCL 0, FBCTL 0x07901800 (no bit 31 left), REFR v, 0x9a0218 untouched, no enclosure rule broken"
                      % (tag_, "written + written out" if after_mr else "before"),
                      state13(f) == exp_state and f.r[SELF_REF] == 0 and f.r[ALERT] == ALERT_IDLE and f.r[0x9A0280] == 0 and f.r[0x9A0200] == 0x07901800 and f.r[0x9A0210] == Q_V
                      and f.r[0x9A0218] == 0xC0000001 and not any(r_ in P_NEVER for _, r_, _, _ in f.log) and p_no_bad_violation(f))
                pl_ = open(pp).read().splitlines()
                rl_ = [ln_ for ln_ in pl_ if " refresh-off " in ln_]
                has_refr_ = n_ >= W_.index(QR_OFF) + 1
                two_ = n_ > W_.index(QR_ON) + 1
                check("%s fails: the progress file ends with the result line carrying %s; a refresh-off line %s; signals released, SCHED_FIFO off, flags closed"
                      % (tag_, flag, ("with two values (refr_on read back)" if two_ else "with one value (the way out wrote REFR <- v)") if has_refr_ else "is not there"),
                      flag in pl_[-1] and pl_[-1].split()[2] == "result" and bool(sig_ev) and bool(rt_ev) and sig_ev[-1][0] == "unblock" and rt_ev[-1][0] == "off" and K_ACTIVE[0] is None
                      and (len(rl_) == 1 and re.match(r"^KSTEP %s refresh-off \d+%s us, reads \d" % (h_, r"\.\.\d+" if two_ else ""), rl_[0]) is not None if has_refr_ else rl_ == []))
        if LP_KIND[h_] == "pb":
            n31 = W_.index(C31ON) + 1
            f, pg, pp = p_world(LP_PRE.get(h_, ()))
            f.fail_writes = {n31 + 1}
            rc, out = kstep_run(f, pg, pp, h_)
            check("%s: the PRECH write between FBCTL bit 31 on and off raises: the first write of the way out is FBCTL <- 0x07901000, then REFR <- v, ENCL <- 0, FBCTL <- 0x07901800 (rc 1, REBOOT_NOT_NEEDED)" % h_,
                  rc == 1 and [x_ for x_ in seq_of(f)[n31:]] == [C31OFF, QR_ON] + QE_OFF and "REBOOT_NOT_NEEDED" in out and f.r[0x9A0200] == 0x07901800)
            f, pg, pp = p_world(LP_PRE.get(h_, ()))
            f.fail_writes = {n31 + 2}
            rc, out = kstep_run(f, pg, pp, h_)
            check("%s: the FBCTL <- 0x07901000 write (bit 31 off) raises: the way out writes it again first (the flag is still set), then REFR <- v, ENCL <- 0, FBCTL <- 0x07901800" % h_,
                  rc == 1 and seq_of(f)[n31 + 1:] == [C31OFF, QR_ON] + QE_OFF and f.r[0x9A0200] == 0x07901800 and "REBOOT_NOT_NEEDED" in out)
    # refr_on: the write raises and the way out's REFR <- v raises too; the read back of refr_on shows bit 31 = 0; REFR <- v does not take
    n_ron = LP_W["k3p"].index(QR_ON) + 1
    f, pg, pp = p_world()
    f.fail_exit = {n_ron, n_ron + 1}
    rc, out = kstep_run(f, pg, pp, "k3p")
    check("k3p: the refr_on write raises SystemExit and so does the way out's REFR <- v: `refresh-off not restored, reads 1`, RECOVERY FAILED, REBOOT_NOT_NEEDED is NOT said (REFR bit 31 reads 0)",
          rc == 1 and any("refresh-off not restored, reads 1" in ln_ for ln_ in open(pp).read().splitlines()) and "RECOVERY FAILED" in out and f.r[0x9A0210] == Q_VOFF and "REBOOT_NEEDED" in out
          and "REBOOT_NOT_NEEDED" not in out)
    f, pg, pp = p_world()
    f.drop_pairs = {QR_ON}
    rc, out = kstep_run(f, pg, pp, "k3p")
    check("k3p: REFR <- v never takes (bit 31 reads 0 after refr_on): StepFail `bit 31 is not set` in refr-on, the way out writes REFR <- v again (st[refr] is still set), rc 1, word REBOOT_NEEDED (REFR stays off)",
          rc == 1 and re.search(r"^STEP_FAIL kstep-k3p refr-on: StepFail: .*bit 31 is not set", out, re.M) and seq_of(f)[LP_W["k3p"].index(QR_ON):][:2] == [QR_ON, QR_ON] and re.search(r"REBOOT_NEEDED$", out, re.M) is not None)
    f, pg, pp = p_world()
    f.drop_regs = {0x9A0210}
    rc, out = kstep_run(f, pg, pp, "k3p")
    check("k3p: REFR bit 31 stays 1 after refr_off (the register ignores its write): refused (rc 13, before the first command), REBOOT_NOT_NEEDED, no PRECH / REFC written",
          rc == 13 and "REBOOT_NOT_NEEDED" in out and not any(r_ in (0x9A0314, 0x9A0310) for r_, _ in seq_of(f)))
    # the window is closed after the last op of a p hand (st["h"]): a PLL CFG word that changed during it is found afterwards, the late STEP_FAIL, with no second way out
    for h_ in PH:
        f, pg, pp = p_world(LP_PRE.get(h_, ()))
        f.pll_flip_pairs = {QR_ON}
        rc, out = kstep_run(f, pg, pp, h_)
        check("%s: a PLL CFG word that changed in the window: STEP_FAIL pll-cfg, REBOOT_NEEDED, nothing repeated (the window was closed: no way out runs, the writes are the literal sequence)" % h_,
              rc == 1 and re.search(r"^STEP_FAIL kstep-%s pll-cfg: .* REBOOT_NEEDED$" % h_, out, re.M) and seq_of(f) == LP_W[h_] and "AFTER-MR" not in out)
    f, pg, pp = p_world()
    f.drop_pairs = {PC}
    rc, out = kstep_run(f, pg, pp, "k2p")
    check("k2p: the PRECH write is lost (no exception): the hand is OK (rc 0; nothing reads PRECH back before the end), the line after the window records it", rc == 0)
    # a failure in a busy wait: before / after the commands; the late flag says refused or FAIL
    saved_wait_p = list(WAIT_HOOKS)
    for h_, nth_ in (("k2p", 1), ("k3p", 1), ("k2pb", 1), ("k2pb", 2), ("k2pb", 3), ("k3pb", 3), ("k4p", 1), ("k4p", 2), ("k5p", 2), ("k6pb", 1), ("k6pb", 2), ("k6pb", 3)):
        calls_w = [0]

        def bad_wait_p(s_, _c=calls_w, _n=nth_):
            _c[0] += 1
            if _c[0] == _n:
                raise RuntimeError("injected wait failure")
        f, pg, pp = p_world(LP_PRE.get(h_, ()))
        WAIT_HOOKS[:] = [bad_wait_p]
        try:
            rc, out = kstep_run(f, pg, pp, h_)
        finally:
            WAIT_HOOKS[:] = saved_wait_p
        pl2_ = k_plan(h_)
        wait_i = [i_ for i_, o_ in enumerate(pl2_) if o_[0] == "wait"][nth_ - 1]
        late_op_i = pl2_.index(("sr_exit",)) if ("sr_exit",) in pl2_ else min(pl2_.index(("prech",)), pl2_.index(("refc",)))
        refused_ = wait_i < late_op_i
        word_ = "REBOOT_NEEDED" if any(o_[0] == "post" for o_ in pl2_[:wait_i]) else "REBOOT_NOT_NEEDED"      # a wait after the MR group: the MRs are out
        check("%s: the %d. busy wait fails: %s, %s, the enclosure, REFR and FBCTL are back" % (h_, nth_, "refused (rc 13)" if refused_ else "FAIL (rc 1)", word_),
              rc == (13 if refused_ else 1) and re.search(r"%s$" % word_, out, re.M) is not None and f.r[0x9A0210] == Q_V and f.r[0x9A0280] == 0 and f.r[0x9A0200] == 0x07901800
              and f.r[SELF_REF] == 0 and f.r[ALERT] == ALERT_IDLE)
    # the way out when every write of it raises SystemExit: every one is still tried
    for h_ in PH:
        for n_ in range(1, len(LP_W[h_]) + 1):
            f, pg, pp = p_world(LP_PRE.get(h_, ()))
            f.fail_exit = set(range(n_, n_ + 60))
            rc, out = kstep_run(f, pg, pp, h_)
            refusal, after_mr, exp_seq, exp_state = p_expect(h_, n_)
            want_attempts = n_ + len(exp_seq) + (1 if K_SRX in exp_seq and n_ > LP_W[h_].index(K_SRE) + 1 else 0)
            refr_unrestored = QR_ON in exp_seq
            check("%s: every write from #%d on raises SystemExit: the way out still tries all of its %d writes (%d attempts in all), RECOVERY FAILED, REBOOT_NEEDED%s"
                  % (h_, n_, len(exp_seq), want_attempts, ", `refresh-off not restored`" if refr_unrestored else ""),
                  rc in (1, 13) and f._attempts == want_attempts and "RECOVERY FAILED" in out and re.search(r"REBOOT_NEEDED$", out, re.M) is not None
                  and (any("refresh-off not restored" in ln_ for ln_ in open(pp).read().splitlines()) == refr_unrestored))
    # an exception or a bus error at every read from the start of the window: the state is always put back and the word is right
    class RecRead(FakeBar0):
        def _rd(self, reg, bus_check):
            self.rlog.append(reg)
            return FakeBar0._rd(self, reg, bus_check)
    saved_rt_p = list(RT_HOOKS)
    for h_ in PH:
        f, pg, pp = p_world(LP_PRE.get(h_, ()))
        f.__class__ = RecRead
        f.rlog = [None] * f._nreads
        marks_ = []
        RT_HOOKS[:] = [lambda: marks_.append(cur[0]._nreads), lambda: None]
        try:
            rc, out = kstep_run(f, pg, pp, h_)
        finally:
            RT_HOOKS[:] = saved_rt_p
        check("%s: the run that counts the reads of the window (the read-failure loop below) is OK" % h_, rc == 0 and len(marks_) == 1)
        if rc != 0 or len(marks_) != 1:
            continue
        r0_, r1_ = marks_[0], f._nreads
        cmd_reads = {max(i_ for i_, r_ in enumerate(f.rlog) if r_ == 0x9A0310) + 1, max(i_ for i_, r_ in enumerate(f.rlog) if r_ == 0x9A0314) + 1}      # the two reads of cmd regs after
        W_ = LP_W[h_]
        grp_ = LP_GROUP.get(h_)
        gi_ = p_pos(h_, grp_) if grp_ else None
        n_read_runs = 0
        ops_ = LP_OPS[h_]
        first_late_i = ops_.index("sr-exit") if "sr-exit" in ops_ else min(ops_.index(x_) for x_ in ("prech", "refc") if x_ in ops_)
        for n_ in range(r0_ + 1, r1_ + 1):
            for kind_ in ("fail_reads", "fail_read_exit"):
                f, pg, pp = p_world(LP_PRE.get(h_, ()))
                setattr(f, kind_, {n_})
                rc, out = kstep_run(f, pg, pp, h_)
                n_read_runs += 1
                w_ = f.fail_w
                mr_started = grp_ is not None and w_ is not None and w_ >= gi_ + 1
                mop_ = re.search(r"^(?:SD_REFUSED \S+|STEP_FAIL kstep-\S+) (\S+):", out, re.M)
                late_ = bool(mop_) and (mop_.group(1) not in ops_ or ops_.index(mop_.group(1)) >= first_late_i)
                flag = "REBOOT_NEEDED" if mr_started else "REBOOT_NOT_NEEDED"
                if n_ in cmd_reads:                                       # the read of cmd regs after the window: a record, never a verdict
                    ok_ = w_ is not None and rc == 0 and lastline(out) == "STAGE2_STEP kstep-%s OK" % h_ and "--------" in "\n".join(open(pp).read().splitlines())
                else:
                    ok_ = (w_ is not None and rc == (1 if late_ else 13) and flag in out and lastline(out).startswith("STAGE2_STEP kstep-%s %s" % (h_, "FAIL" if late_ else "REFUSED"))
                           and f.r[0x9A0280] == 0 and f.r[0x9A0200] == 0x07901800 and f.r[0x9A0210] == Q_V and f.r[SELF_REF] == 0 and f.r[ALERT] == ALERT_IDLE
                           and not any(r_ in P_NEVER for _, r_, _, _ in f.log) and p_no_bad_violation(f))
                if not ok_:
                    check("%s: %s at read #%d of the run (window read %d, %s writes done): rc %s, %s, the state is put back (w=%s rc=%s)" % (h_, kind_, n_, n_ - r0_, w_, rc, flag, w_, rc), False)
        check("%s: an exception and a bus error at each of the %d reads from the start of the window on (the two reads of cmd regs after are records, the others a verdict): rc, the word, REFR v / ENCL 0 / FBCTL 0x07901800 / SELF_REF 0 / ALERT idle"
              % (h_, r1_ - r0_), n_read_runs == 2 * (r1_ - r0_) and r1_ > r0_ and len(cmd_reads) == 2)

    # ---- the command line, fake mode
    kstate, ksnap, kprog =(os.path.join(tmp, n_) for n_ in ("kstate.json", "ksnap.json", "kprog.log"))
    FakeBar0(path=kstate).save(env=dict(FAKE_ENV_DEFAULT))
    outb = io.StringIO()
    saved_cli_k = (list(RT_HOOKS), list(SYNC_HOOKS), list(WAIT_HOOKS), list(SIGMASK_HOOKS), list(WATCH_SLEEP))
    with contextlib.redirect_stdout(outb):
        rc1 = main(["--fake", kstate, "--snap", ksnap, "snapshot", ksnap])
    doc_ = json.load(open(kstate))
    doc_["env"]["metered"] = "1107.0"
    json.dump(doc_, open(kstate, "w"))
    kjson, kwf = os.path.join(tmp, "kcli.json"), os.path.join(tmp, "kcli-watch.txt")
    kenv_f = os.path.join(tmp, "kcli-env.json")
    with contextlib.redirect_stdout(outb):
        rc0 = main(["--fake", kstate, "--snap", ksnap, "envcheck", kenv_f])
        rc2 = main(["--fake", kstate, "--snap", ksnap, "--ndiv", "82", "--progress", kprog, "--envcheck", kenv_f, "kstep", "k2"])
        rc3 = main(["--fake", kstate, "--snap", ksnap, "--ndiv", "82", "--progress", kprog, "--envcheck", kenv_f, "kstep", "k4"])
        rc4 = main(["--fake", kstate, "--snap", ksnap, "--ndiv", "82", "verify", "k4"])
        rc5 = main(["--fake", kstate, "kread", kjson])
        rc6 = main(["--fake", kstate, "kwatch", "--seconds", "2", "--out", kwf])
        rc7 = main(["--fake", kstate, "--snap", ksnap, "--ndiv", "82", "--progress", kprog, "--envcheck", kenv_f, "kstep", "krw:k4,k5"])
        rc7b = main(["--fake", kstate, "--snap", ksnap, "--ndiv", "82", "--progress", kprog, "--envcheck", kenv_f, "kstep", "k5"])
        kwb_f = os.path.join(tmp, "kcli-base.txt")
        rc9 = main(["--fake", kstate, "kwatch", "--baseline", "--out", kwb_f])
    RT_HOOKS[:], SYNC_HOOKS[:], WAIT_HOOKS[:], SIGMASK_HOOKS[:], WATCH_SLEEP[:] = saved_cli_k
    check("CLI --fake: snapshot, envcheck, kstep k2, kstep k4, verify k4, kread, kwatch, kwatch --baseline rc 0; krw:k4,k5 after k4 refused (12); k5 after k4 OK (%d %d %d %d %d %d %d %d %d)"
          % (rc1, rc0, rc2, rc3, rc4, rc5, rc6, rc9, rc7),
          (rc1, rc0, rc2, rc3, rc4, rc5, rc6, rc9, rc7, rc7b) == (0, 0, 0, 0, 0, 0, 0, 0, 12, 0) and "STAGE2_STEP kstep-k4 OK" in outb.getvalue() and "STAGE2_STEP envcheck OK" in outb.getvalue()
          and "KWATCH OK" in outb.getvalue() and "BASELINE-OK" in outb.getvalue() and os.path.exists(kjson) and open(kwf).read().splitlines()[-1].startswith("KWATCH OK"))
    check("CLI --fake: the state file holds the k5 state afterwards", int(json.load(open(kstate))["regs"]["9a0334"], 16) == 0x002000BF
          and int(json.load(open(kstate))["regs"]["9a0290"], 16) == 0x144F9537 and int(json.load(open(kstate))["regs"]["9a03e4"], 16) == 5)
    with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
        try:
            main(["--ndiv", "90", "kstep", "k2"])
            rc8 = 0
        except SystemExit as e:
            rc8 = e.code
    check("CLI: --ndiv 90 is rejected by the option parser (2)", rc8 == 2)
    time.sleep = saved_sleep_k

    # ---------------------------------------------------------------------------------------------- ddllread / ddllcal (SCRIPT-SPEC-DC.md)
    # A virtual clock replaces DC_CLOCK (every call advances 1 us: a 100 ms wait is 100000 calls and no real time); the fake DDLL model and ddllcal read the same clock.
    class VClock:
        def __init__(self, step=1000):
            self.t, self.step = 10 ** 9, step

        def __call__(self):
            self.t += self.step
            return self.t
    saved_clock_dc = DC_CLOCK[0]
    DC_CLOCK[0] = VClock()
    import gc as _gc
    _gc.enable()

    LIT_DDLL_READ = ([0x9A11DC] + [0x9011DC + i * 0x4000 for i in range(16)] + [0x9A1010, 0x90BC10, 0x91BC10, 0x92BC10, 0x93BC10, 0x9A0674, 0x9A0678]
                     + [0x900674 + i * 0x4000 for i in range(16)] + [0x900678 + i * 0x4000 for i in range(16)] + [0])
    check("DDLL_READ is the literal table: 57 words, in this order (PMC_BOOT_0 last)", list(DDLL_READ) == LIT_DDLL_READ and len(DDLL_READ) == 57 and len(set(DDLL_READ)) == 57)
    check("DDLL_READ holds nothing of 0x988000..0x98bfff, not 0x98bc6c, not 0x101000", not any(NO_READ[0] <= a < NO_READ[1] or a in (0x98BC6C, 0x101000) for a in DDLL_READ))
    check("DC_PAIRS is exactly (0x9a11dc, 0xc8) and (0x9a11dc, 0x88)", set(DC_PAIRS) == {(0x9A11DC, 0xC8), (0x9A11DC, 0x88)} and DDLL == 0x9A11DC and len(DC_PAIRS) == 2)
    check("the DDLL constants are the literal ones", BC10 == (0x90BC10, 0x91BC10, 0x92BC10, 0x93BC10) and (DDLL_T0, DDLL_CAL, DDLL_PHY, DDLL_PHY_T0, BC10_T0) == (0x88, 0xC8, 0x9A1010, 0x7FFFF, 0x80242424)
          and DDLL_ST == (0x9A0674, 0x9A0678) and DC_NDIVS == (65,) + tuple(range(82, 98)))
    check("the T3 / T4 / T6 constants are the literal ones", (DC_MIN_US, DC_MAX_US, DC_POLL_US, DC_T4_US, DC_T6_US, DC_POLL_KEEP) == (10000, 100000, 100, 3, 2000, 1000))

    def dc_world(**ddll):
        """The V100 as ddllcal expects it (the `sd` state of the 13 registers, PG500 GEN, DDLL words at their T0 values) with the DDLL model `ddll` (see FakeBar0.ddll)."""
        r_ = pg_state()
        r_.update({DDLL: 0x88, DDLL_PHY: 0x7FFFF, 0x9A0674: 0, 0x9A0678: 0, BC10[0]: BC10_T0, BC10[1]: BC10_T0, BC10[2]: BC10_T0, BC10[3]: BC10_T0})
        for i_ in range(NFBPA):
            for reg_ in (DDLL, 0x9A0674, 0x9A0678):
                r_[unicast(reg_, i_)] = r_[reg_]
        fk_ = FakeBar0(r_)
        fk_.ddll = dict(ddll)
        return fk_

    class DcRec(FakeBar0):
        def _rd(self, reg, bus_check):
            self.rlog.append(reg)
            return FakeBar0._rd(self, reg, bus_check)

    def dc_rec(fk_):
        fk_.__class__ = DcRec
        fk_.rlog = []
        return fk_
    dsnap = os.path.join(tmp, "dc-snap.json")
    rc, _ = run("snapshot", dsnap, FakeBar0())
    check("ddllcal: the boot snapshot of the cases is taken", rc == 0)
    rc, last = run("verify", "k6", dc_world(), snap=dsnap)
    check("the fake V100 of the ddllcal cases passes `verify k6` (the 13 registers are the sd state)", rc == 0)
    dc_n = [0]

    def dcx(fk_, ndiv=65, dry=False, env=None, snap=None, progress=True, out=True, **kw):
        dc_n[0] += 1
        pp_, oj_ = os.path.join(tmp, "dc-%d-prog.txt" % dc_n[0]), os.path.join(tmp, "dc-%d.json" % dc_n[0])
        cur[0] = fk_
        buf_ = io.StringIO()
        ctx_ = Ctx(env or FakeEnv(metered="%.1f" % (13.5 * ndiv)), lambda w: (wlog.append(w), fk_)[1], snap or dsnap, dry, ndiv=ndiv, progress=pp_ if progress else None,
                   out=oj_ if out else None, **kw)
        with contextlib.redirect_stdout(buf_):
            rc_ = execute("ddllcal", None, ctx_)
        return rc_, buf_.getvalue().splitlines(), pp_, oj_

    def writes_of(fk_):
        return [(reg_, val_) for _, reg_, val_, _ in fk_.log]
    DCW = [(DDLL, 0xC8), (DDLL, 0x88)]

    # ---- the guard
    g_ = Guarded(FakeBar0())
    for reg_, val_ in DCW:
        check("outside ddllcal: %06x <- %02x is refused (raw_wr and wr), nothing logged" % (reg_, val_), _refuses(g_.raw_wr, reg_, val_) and _refuses(g_.wr, reg_, val_) and not g_.inner.log)
    acc_out = set()
    for a_ in (DDLL, DDLL_PHY, 0x98BC6C, 0x9A1004):
        for v_ in range(0x200):
            try:
                check_write(a_, v_)
                acc_out.add((a_, v_))
            except Refused:
                pass
    check("outside ddllcal: no value 0..0x1ff of 0x9a11dc, 0x9a1010, 0x98bc6c, 0x9a1004 passes the guard", acc_out == set())
    with dc_window():
        check("dc_window() is open inside (DC_ACTIVE)", DC_ACTIVE[0] is True)
        g_ = Guarded(FakeBar0())
        for reg_, val_ in DCW:
            g_.raw_wr(reg_, val_)
        check("inside dc_window both 0x9a11dc <- 0xc8 and <- 0x88 pass (two posted writes, in this order)", writes_of(g_.inner) == DCW and all(k_ == "raw" for k_, *_ in g_.inner.log))
        n_ = len(g_.inner.log)
        for reg_, val_, why_ in ((DDLL, 0x48, "0x9a11dc <- 0x48 (the VBIOS form)"), (DDLL, 0x08, "0x9a11dc <- 0x08"), (DDLL, 0xC9, "0x9a11dc <- 0xc9"), (DDLL, 0x88 << 1, "0x9a11dc <- 0x110"),
                                 (DDLL, 0xC8 | 1 << 31, "0x9a11dc <- 0x800000c8"), (DDLL_PHY, 0x7FBFF, "0x9a1010 <- 0x7fbff"), (DDLL_PHY, 0x7FFFF, "0x9a1010 <- 0x7ffff (its own value)"),
                                 (0x98BC6C, 0x21, "0x98bc6c"), (0x9A0290, 0x144F9537, "CONFIG0 (one of the 13 pairs)"), (MR2, 0x002000BF, "MR2 (one of the 13 pairs)"),
                                 (SELF_REF, 1, "SELF_REF"), (ALERT, ALERT_SET, "ALERT"), (unicast(DDLL, 3), 0xC8, "a unicast copy of 0x9a11dc"), (0x9A11E0, 0xC8, "0x9a11e0"),
                                 (BC10[0], 0, "0x90bc10")):
            check("inside dc_window: %s is refused (Guarded.wr and raw_wr)" % why_, _refuses(g_.raw_wr, reg_, val_) and _refuses(g_.wr, reg_, val_))
        check("... and none of them reached the card", len(g_.inner.log) == n_)
        acc_in = set()
        for a_ in (DDLL, DDLL_PHY, 0x98BC6C, 0x9A1004, C0, C1, MR1, MR2, SELF_REF, ALERT):
            for v_ in list(range(0x200)) + [0x114F9537, 0x30C44419, 0x80000D07, 0x00000D07, 0x002000BF, 0x00100092]:
                try:
                    check_write(a_, v_)
                    acc_in.add((a_, v_))
                except Refused:
                    pass
        check("brute force inside dc_window: exactly the two pairs pass (%d)" % len(acc_in), acc_in == {(0x9A11DC, 0xC8), (0x9A11DC, 0x88)})
    check("dc_window() closed again (DC_ACTIVE)", DC_ACTIVE[0] is False)
    try:
        with dc_window():
            raise KeyError("x")
    except KeyError:
        pass
    check("dc_window() is closed after an exception too", DC_ACTIVE[0] is False)
    with dc_window():
        g_.raw_wr(DDLL, 0xC8)
    check("after the window the guard refuses 0x9a11dc <- 0xc8 again", _refuses(g_.raw_wr, DDLL, 0xC8))
    acc_old = set()
    for a_ in sorted(WRITE_OK) + [MR0, MR4]:
        for v_ in {v for (rr_, v) in LITERAL_PAIRS if rr_ == a_} | {0x114F9537, 0x30C44419, 0x002000BF, 0x00100092}:
            try:
                check_write(a_, v_)
                acc_old.add((a_, v_))
            except Refused:
                pass
    check("outside ddllcal exactly the 13 old pairs are still writable", acc_old == LITERAL_PAIRS)
    sd_ok = SD_ACTIVE[0]
    with dc_window():
        check("inside dc_window the sd window is not open and the 13 old pairs are refused", SD_ACTIVE[0] is False and all(_refuses(check_write, a_, v_) for a_, v_ in LITERAL_PAIRS))
    check("0x9a11dc is not in the table of the old writers (WRITE_OK, ALLOWED_PAIRS, SD_WINDOW_PAIRS)", DDLL not in WRITE_OK and not any(a_ == DDLL for a_, _ in ALLOWED_PAIRS)
          and not any(a_ == DDLL for a_, _ in SD_WINDOW_PAIRS) and sd_ok is False)

    # ---- the fake DDLL model itself
    fk = dc_world(drop=True, return_us=500)
    fk.raw_wr(DDLL, 0xC8)
    check("fake DDLL model: a write of 0xc8 clears bit 31 of the four 0x9xbc10 at once, the broadcast and 16 unicast copies of 0x9a11dc follow",
          all(fk.r[a_] == 0x00242424 for a_ in BC10) and all(fk.r[a_] == 0xC8 for a_ in (DDLL,) + DDLL_UNI))
    n_ = 0
    while fk.rd(BC10[0]) >> 31 == 0 and n_ < 2000:
        n_ += 1
    check("fake DDLL model: bit 31 is back 500 us (on DC_CLOCK) after the write", 400 <= n_ <= 600 and all(fk.r[a_] == BC10_T0 for a_ in BC10))
    fk = dc_world()
    fk.raw_wr(DDLL, 0xC8)
    check("fake DDLL model: with no \"drop\" the 0x9xbc10 words do not move", all(fk.r[a_] == BC10_T0 for a_ in BC10))
    fk = dc_world(boot0_bad=0x140000A2)
    check("fake DDLL model: PMC_BOOT_0 is the bad value only between the 0xc8 and the 0x88 write", fk.rd(0) == BOOT0 and (fk.raw_wr(DDLL, 0xC8), fk.rd(0))[1] == 0x140000A2
          and (fk.raw_wr(DDLL, 0x88), fk.rd(0))[1] == BOOT0)
    fk = FakeBar0()
    check("the fake still refuses 0x9a11dc through wr (the real Bar0.wr does) and 0x9a1010 through raw_wr", _raises(lambda: fk.wr(DDLL, 0xC8), SystemExit) and _raises(lambda: fk.raw_wr(0x9A1010, 1), SystemExit) and not fk.log)

    # ---- ddllcal, the three bit31 behaviours
    fk = dc_rec(dc_world(drop=True, return_us=2000))
    n_sig, fs_at, gc_seen = len(sig_ev), [], []
    real_fs = os.fsync
    os.fsync = lambda fd: (fs_at.append(len(fk.log)), real_fs(fd))[1]

    class GcSpy(DcRec):
        def _store(self, kind, reg, val):
            gc_seen.append(_gc.isenabled())
            return FakeBar0._store(self, kind, reg, val)
    fk.__class__ = GcSpy
    try:
        rc, lines, pp, oj = dcx(fk)
    finally:
        os.fsync = real_fs
    doc = json.load(open(oj))
    prog_ = open(pp).read().splitlines()
    check("ddllcal 65, bit31 drops and comes back: rc 0, last line STAGE2_STEP ddllcal 65 OK", rc == 0 and lines[-1] == "STAGE2_STEP ddllcal 65 OK")
    check("... the writes are 0x9a11dc <- 0xc8, then <- 0x88, in this order, nothing else, both posted (raw)", writes_of(fk) == DCW and [k_ for k_, *_ in fk.log] == ["raw", "raw"])
    check("... the line before the last is DC summary mark=done with the 4 low 24-bit words and the 0x9a0674/78 before -> after",
          re.fullmatch(r"DC summary mark=done t3_us=2\d\d\d bit6_self_clear=0 bc10=242424,242424,242424,242424 st=00000000/00000000->00000000/00000000", lines[-2]) is not None)
    check("... JSON: result OK, mark done, t3_us 2000..2300 (when bit31 was seen back), t3_end_us 10000..10300 (the shortest T3 is kept), bit6 still set at T4", doc["result"] == "OK" and doc["mark"] == "done"
          and 2000 <= doc["t3_us"] <= 2300 and 10000 <= doc["t3_end_us"] <= 10300 and doc["bit6"] == 1 and doc["bit6_self_clear"] == 0 and doc["t2_bit31_dropped"] == [True] * 4)
    check("... JSON: before holds all 57 words (0x9a11dc 0x88, 0x9xbc10 0x80242424), after the same words at T0 values, after_errs empty", len(doc["before"]) == 57 and len(doc["after"]) == 57
          and doc["before"] == doc["after"] and doc["before"]["9a11dc"] == "00000088" and doc["after"]["92bc10"] == "80242424" and doc["after_errs"] == {})
    pl_ = doc["poll"]
    check("... JSON poll: one record per 100 us, each [us, 4 bit31, 0x9a0674, 0x9a0678, PMC_BOOT_0], bit31 0 first and 1 after about 2 ms", len(pl_) >= 100 and all(len(p_) == 5 for p_ in pl_)
          and all(99 <= b_ - a_ <= 101 for a_, b_ in zip([p_[0] for p_ in pl_], [p_[0] for p_ in pl_][1:])) and pl_[0][1] == [0, 0, 0, 0] and pl_[-1][1] == [1, 1, 1, 1] and doc["poll_over"] == 0)
    ev_ = doc["events"]
    t5_ = [e_ for e_ in ev_ if e_[0] == "t5"]
    t6_ = [e_ for e_ in ev_ if e_[0] == "t6"]
    t4_ = [e_ for e_ in ev_ if e_[0] == "t4"]
    check("... every read and the write of T5 carries the time since T1: T4 read 3 us or more after the last poll, T6 first read 2 ms or more after the T5 write, 57 reads in T6",
          len(t5_) == 1 and len(t6_) == 57 and t6_[0][3] - t5_[0][3] >= 2000 and len(t4_) == 1 and t4_[0][3] - pl_[-1][0] >= 3 and all(e_[3] >= 0 for e_ in ev_))
    check("... progress file: the T1 line first, then DC t2 / t3 / t4 / t5 / t6 / result OK", prog_[0] == "DC t1 about to write 0x9a11dc <- 0xc8"
          and [p_.split(" ")[1] for p_ in prog_] == ["t1", "t2", "t3", "t4", "t5", "t6", "result"] and prog_[2].startswith("DC t3 done 2") and prog_[3] == "DC t4 bit6=1"
          and prog_[4] == "DC t5 wrote 0x88" and prog_[-1] == "DC result OK" and prog_[1].startswith("DC t2 bit31_dropped=1111 9a11dc=000000c8 "))
    check("... fsync: the T1 line alone before the first write, all the other lines in one fsync after the last write", fs_at == [0, 2])
    check("... SIGTERM / SIGINT / SIGHUP blocked before the first write and let through only after the last", sig_ev[n_sig:] == [("block", 0), ("unblock", 2, "oldmask")])
    check("... gc is off at both writes and on again afterwards", gc_seen == [False, False] and _gc.isenabled())
    check("... no read of 0x988000..0x98bfff, 0x98bc6c or 0x101000 (read log of the fake)", fk.rlog and not any(NO_READ[0] <= a_ < NO_READ[1] or a_ in (0x98BC6C, 0x101000) for a_ in fk.rlog))
    check("... the card is left as it was: 0x9a11dc 0x88 on all 17, 0x9xbc10 0x80242424", all(fk.r[a_] == 0x88 for a_ in (DDLL,) + DDLL_UNI) and all(fk.r[a_] == BC10_T0 for a_ in BC10) and wlog[-1] is True)

    fk = dc_world()
    rc, lines, pp, oj = dcx(fk)
    doc = json.load(open(oj))
    check("ddllcal 65, bit31 never drops: rc 0 after the shortest T3 (no-mark), STAGE2_STEP ddllcal 65 OK", rc == 0 and lines[-1] == "STAGE2_STEP ddllcal 65 OK" and writes_of(fk) == DCW)
    check("... mark no-mark, t3_us = t3_end_us in 10000..10300, summary says mark=no-mark, the progress line is DC t3 no-mark",
          doc["mark"] == "no-mark" and doc["t3_us"] == doc["t3_end_us"] and 10000 <= doc["t3_us"] <= 10300 and doc["t2_bit31_dropped"] == [False] * 4
          and lines[-2].startswith("DC summary mark=no-mark t3_us=1") and any(p_.startswith("DC t3 no-mark 1") for p_ in open(pp).read().splitlines()))

    fk = dc_world(drop=True)
    rc, lines, pp, oj = dcx(fk)
    doc = json.load(open(oj))
    check("ddllcal 65, bit31 drops and stays down: rc 1, last line STAGE2_STEP ddllcal 65 FAIL t3 REBOOT_NEEDED (review H1: the calibration did not finish)", rc == 1 and lines[-1] == "STAGE2_STEP ddllcal 65 FAIL t3 REBOOT_NEEDED")
    check("... STEP_FAIL ddllcal 65 t3: ... REBOOT_NEEDED, then the DC summary line, then the last line", re.fullmatch(r"STEP_FAIL ddllcal 65 t3: .*did not come back in 100 ms.* REBOOT_NEEDED", lines[-3]) is not None
          and lines[-2].startswith("DC summary mark=timeout t3_us=1000"))
    check("... after 100 ms (T3 longest), 0x88 written again (2 writes: 0xc8, 0x88), 17 words 0x88 but bit 31 still 0 after 2 ms: REBOOT_NEEDED, the read back is in the JSON", writes_of(fk) == DCW and 100000 <= doc["t3_end_us"] <= 100300
          and doc["result"] == "FAIL" and doc["stage"] == "t3" and doc["flag"] == "REBOOT_NEEDED" and doc["recover_read"][:17] == ["00000088"] * 17 and doc["recover_read"][17] == "boot0 %08x" % BOOT0
          and doc["recover_read"][18:] == ["9a1010 0007ffff"] + ["bc10 00242424"] * 4 and "bit 31 not set" in doc["recover"] and all(fk.r[a_] == 0x88 for a_ in (DDLL,) + DDLL_UNI)
          and 2000 <= doc["recover_wait_us"] <= 2100)
    check("... JSON poll keeps 1000 records and counts the rest (1001 polls in 100 ms), the progress file ends DC result FAIL t3 REBOOT_NEEDED", len(doc["poll"]) == 1000 and doc["poll_over"] == 1
          and open(pp).read().splitlines()[-1] == "DC result FAIL t3 REBOOT_NEEDED" and "DC recover" in open(pp).read())
    saved_keep = DC_POLL_KEEP
    globals()["DC_POLL_KEEP"] = 7
    try:
        rc, lines, pp, oj = dcx(dc_world(drop=True, return_us=2000))
    finally:
        globals()["DC_POLL_KEEP"] = saved_keep
    doc = json.load(open(oj))
    check("with DC_POLL_KEEP 7 the JSON keeps 7 records and counts the others", rc == 0 and len(doc["poll"]) == 7 and doc["poll_over"] > 90)

    rc, lines, pp, oj = dcx(dc_world(drop=True, return_us=100000))
    check("bit31 back only at 100 ms is a timeout (the wait ends at 100 ms and not before), rc 1", rc == 1 and lines[-1].endswith("FAIL t3 REBOOT_NOT_NEEDED") and json.load(open(oj))["mark"] == "timeout")
    rc, lines, pp, oj = dcx(dc_world(drop=True, return_us=99000))
    doc = json.load(open(oj))
    check("bit31 back at 99 ms is still in time: rc 0, mark done, t3_us 99000..99300", rc == 0 and doc["mark"] == "done" and 99000 <= doc["t3_us"] <= 99300)
    rc, lines, pp, oj = dcx(dc_world(drop=True, return_us=11000))
    doc = json.load(open(oj))
    check("bit31 back at 11 ms: done, t3_us 11000..11300 (the wait runs on until then)", rc == 0 and doc["mark"] == "done" and 11000 <= doc["t3_us"] <= 11300 and doc["t3_end_us"] == doc["t3_us"])
    class TwoDrop(FakeBar0):                                           # only 2 of the 4 words drop: that is a mark, and the wait is for all four
        def _store(self, kind, reg, val):
            FakeBar0._store(self, kind, reg, val)
            if reg == DDLL and val == 0xC8:
                self.r[BC10[1]] &= 0x7FFFFFFF
                self.r[BC10[3]] &= 0x7FFFFFFF
    f_part = dc_world(return_us=4000)
    f_part.__class__ = TwoDrop
    rc, lines, pp, oj = dcx(f_part)
    doc = json.load(open(oj))
    check("only 2 of the 4 words drop: that is a mark; done when all 4 are back (4 ms)", rc == 0 and doc["mark"] == "done" and doc["t2_bit31_dropped"] == [False, True, False, True] and 4000 <= doc["t3_us"] <= 4300)

    fk = dc_world(drop=True, return_us=2000, selfclear_us=5000)
    rc, lines, pp, oj = dcx(fk)
    doc = json.load(open(oj))
    check("bit 6 clears itself before T4: rc 0, bit6_self_clear 1 in the JSON, the summary and the progress line DC t4 bit6=0",
          rc == 0 and doc["bit6"] == 0 and doc["bit6_self_clear"] == 1 and "bit6_self_clear=1" in lines[-2] and "DC t4 bit6=0" in open(pp).read().splitlines() and writes_of(fk) == DCW)

    # ---- a stop past T1: the way out
    fk = dc_world(drop=True, return_us=2000, boot0_bad=0x140000A2)
    rc, lines, pp, oj = dcx(fk)
    doc = json.load(open(oj))
    check("PMC_BOOT_0 different during T3: rc 1, STEP_FAIL ddllcal 65 t3: PMC_BOOT_0 ..., 0x88 written back and read back, REBOOT_NOT_NEEDED",
          rc == 1 and re.fullmatch(r"STEP_FAIL ddllcal 65 t3: PMC_BOOT_0 is 140000a2 at \d+ us, expected 140000a1 REBOOT_NOT_NEEDED", lines[-3]) is not None and lines[-1].endswith("FAIL t3 REBOOT_NOT_NEEDED")
          and writes_of(fk) == DCW and all(fk.r[a_] == 0x88 for a_ in (DDLL,) + DDLL_UNI) and doc["t3_end_us"] < 300)
    fk = dc_world(drop=True, return_us=2000, boot0_bad=0x140000A2)
    fk.drop_pairs = {(DDLL, 0x88)}
    rc, lines, pp, oj = dcx(fk)
    check("PMC_BOOT_0 different and the 0x88 write ignored: REBOOT_NEEDED (0x9a11dc still 0xc8 on read back)", rc == 1 and lines[-1].endswith("FAIL t3 REBOOT_NEEDED") and writes_of(fk) == DCW
          and re.fullmatch(r"STEP_FAIL ddllcal 65 t3: .* REBOOT_NEEDED", lines[-3]) is not None and all(fk.r[a_] == 0xC8 for a_ in (DDLL,) + DDLL_UNI))
    fk = dc_world(drop=True, return_us=2000)
    fk.drop_pairs = {(DDLL, 0x88)}
    rc, lines, pp, oj = dcx(fk)
    doc = json.load(open(oj))
    check("the T5 write is ignored (0x9a11dc stays 0xc8): rc 1, STEP_FAIL ddllcal 65 t6 ... REBOOT_NEEDED, the way out writes 0x88 once more (3 writes in all)",
          rc == 1 and lines[-1] == "STAGE2_STEP ddllcal 65 FAIL t6 REBOOT_NEEDED" and re.fullmatch(r"STEP_FAIL ddllcal 65 t6: .*9a11dc is 000000c8, expected 00000088.* REBOOT_NEEDED", lines[-3]) is not None
          and writes_of(fk) == DCW + [(DDLL, 0x88)] and doc["flag"] == "REBOOT_NEEDED" and open(pp).read().splitlines()[-1] == "DC result FAIL t6 REBOOT_NEEDED")

    class After88(FakeBar0):                                           # what the card shows after a 0x88 write goes wrong (T6 and the way out must see it)
        what, only_first, boot0_from, n88 = None, False, None, 0

        def _store(self, kind, reg, val):
            FakeBar0._store(self, kind, reg, val)
            if reg != DDLL or val != 0x88:
                return
            self.n88 += 1
            if not (self.only_first and self.n88 > 1):
                if self.what == "bit31":
                    self.r[BC10[2]] &= 0x7FFFFFFF
                elif self.what == "phy":
                    self.r[DDLL_PHY] = 0x7FBFF
                elif self.what == "uni":
                    self.r[unicast(DDLL, 5)] = 0x48
                elif self.what == "sd":
                    self.r[0x9A0248] = 0x0A1E7444
                    for i_ in range(NFBPA):
                        self.r[unicast(0x9A0248, i_)] = 0x0A1E7444
            if self.boot0_from is not None and self.n88 >= self.boot0_from:
                self.r[0] = 0x140000A2
    # (what, only_first, boot0_from, wanted text in the STEP_FAIL line, flag, wanted text in the way-out note)
    for what_, first_, b0_, want_, flag_, note_ in (
            ("bit31", False, None, "bit 31 not set", "REBOOT_NEEDED", "bit 31 not set"), ("phy", False, None, "9a1010 is 0007fbff", "REBOOT_NEEDED", "9a1010 is 0007fbff"),
            ("uni", False, None, "%06x is 00000048" % unicast(DDLL, 5), "REBOOT_NEEDED", "%06x is 00000048" % unicast(DDLL, 5)),
            ("sd", False, None, "the 13 registers are not the sd state", "REBOOT_NEEDED", "the 13 registers changed"),
            (None, False, 1, "PMC_BOOT_0 is 140000a2, expected 140000a1", "REBOOT_NEEDED", "PMC_BOOT_0 is 140000a2"),
            ("bit31", True, None, "bit 31 not set", "REBOOT_NOT_NEEDED", "0x88 written"),
            ("bit31", True, 2, "bit 31 not set", "REBOOT_NEEDED", "PMC_BOOT_0 is 140000a2")):
        fk = dc_world(drop=True, return_us=2000)
        fk.__class__ = After88
        fk.what, fk.only_first, fk.boot0_from = what_, first_, b0_
        rc, lines, pp, oj = dcx(fk)
        doc = json.load(open(oj))
        check("T6 sees the card wrong after the 0x88 write (%s, only the first write %s, PMC_BOOT_0 bad from write %s): rc 1, STEP_FAIL ddllcal 65 t6 naming it, the way out writes 0x88 again (3 writes), %s"
              % (what_, first_, b0_, flag_),
              rc == 1 and re.fullmatch(r"STEP_FAIL ddllcal 65 t6: .*%s.* %s" % (re.escape(want_), flag_), lines[-3]) is not None and writes_of(fk) == DCW + [(DDLL, 0x88)]
              and lines[-1] == "STAGE2_STEP ddllcal 65 FAIL t6 %s" % flag_ and doc["flag"] == flag_ and note_ in doc["recover"])
    fk2 = dc_world(drop=True, return_us=2000)

    class BusErr(FakeBar0):
        def _rd(self, reg, bus_check):
            if reg == BC10[1] and self._ddll_t0 is not None:
                raise SystemExit("bus error reading %06x (test)" % reg)
            return FakeBar0._rd(self, reg, bus_check)
    fk2.__class__ = BusErr
    rc, lines, pp, oj = dcx(fk2)
    check("a bus error in T2: rc 1, STEP_FAIL ddllcal 65 t2, the way out writes 0x88, REBOOT_NOT_NEEDED once all 17 words read 0x88 again",
          rc == 1 and re.fullmatch(r"STEP_FAIL ddllcal 65 t2: SystemExit: bus error reading 91bc10 \(test\) REBOOT_NOT_NEEDED", lines[-3]) is not None
          and lines[-1] == "STAGE2_STEP ddllcal 65 FAIL t2 REBOOT_NOT_NEEDED" and writes_of(fk2) == DCW)

    class WrFail(FakeBar0):
        def _store(self, kind, reg, val):
            if val == 0x88 and reg == DDLL:
                raise SystemExit("bus error writing %06x (test)" % reg)
            return FakeBar0._store(self, kind, reg, val)
    fk = dc_world(drop=True, return_us=2000)
    fk.__class__ = WrFail
    rc, lines, pp, oj = dcx(fk)
    check("both 0x88 writes raise a bus error: rc 1, both tried, 0x9a11dc still 0xc8 -> REBOOT_NEEDED, the last line still comes", rc == 1 and lines[-1] == "STAGE2_STEP ddllcal 65 FAIL t5 REBOOT_NEEDED"
          and re.fullmatch(r"STEP_FAIL ddllcal 65 t5: .* REBOOT_NEEDED", lines[-3]) is not None and all(fk.r[a_] == 0xC8 for a_ in (DDLL,) + DDLL_UNI))
    fk = dc_world(drop=True, return_us=2000)
    fk.fail_writes = {1}
    rc, lines, pp, oj = dcx(fk)
    check("the first write (0xc8) raises an exception: it may have reached the card, so the way out writes 0x88: rc 1 at t1, REBOOT_NOT_NEEDED once 0x88 reads back, writes 0xc8 attempted then 0x88",
          rc == 1 and lines[-1] == "STAGE2_STEP ddllcal 65 FAIL t1 REBOOT_NOT_NEEDED" and writes_of(fk) == [(DDLL, 0x88)] and fk._attempts == 2)

    # ---- the preconditions: each one different -> REFUSED (13) and no write; the environment -> 12
    def mut_uni(k_):
        return lambda fk_: fk_.r.__setitem__(unicast(DDLL, k_), 0x48)

    def mut_set(reg_, val_):
        return lambda fk_: fk_.r.__setitem__(reg_, val_)

    def mut_poke(reg_, val_):
        return lambda fk_: poke(fk_, reg_, val_)
    PRE = [("one unicast copy of 0x9a11dc (copy 5) is 0x48", mut_uni(5)), ("the broadcast 0x9a11dc is 0xc8", mut_set(DDLL, 0xC8)), ("the last unicast copy (15) is 0x08", lambda fk_: fk_.r.__setitem__(unicast(DDLL, 15), 0x08)),
           ("0x9a1010 is 0x7fbff", mut_set(DDLL_PHY, 0x7FBFF)), ("0x90bc10 has bit 31 clear (low bits as usual)", mut_set(BC10[0], 0x00242424)), ("0x93bc10 has bit 31 clear", mut_set(BC10[3], 0x00242424)),
           ("0x92bc10 is 0", mut_set(BC10[2], 0)), ("PMC_BOOT_0 is not a GV100", mut_set(0, 0x140000A2)), ("CONFIG0 broadcast is not the sd value", mut_poke(C0, 0x144F9537)),
           ("one unicast CONFIG0 copy differs", lambda fk_: fk_.r.__setitem__(unicast(C0, 3), fk_.r[C0] ^ 1)), ("0x9a0248 is not the sd value", mut_poke(0x9A0248, 0x0A1E7444)),
           ("MR2 is the V100 value", mut_poke(MR2, 0x0020009E)), ("0x9a0394 is not the sd value", mut_poke(0x9A0394, 0x2098)), ("TIMING1_GEN is not the sd value", mut_poke(0x9A02B4, 0x17051118)),
           ("0x9a1010 cannot be read (bus error)", mut_set(DDLL_PHY, 0xFFFFFFFF)), ("0x91bc10 cannot be read (0xbad)", mut_set(BC10[1], 0xBAD00001)),
           ("a unicast 0x9a0674 copy cannot be read", lambda fk_: fk_.r.__setitem__(unicast(0x9A0674, 7), 0xFFFFFFFF))]
    for why_, mut_ in PRE:
        fk = dc_world(drop=True, return_us=2000)
        mut_(fk)
        rc, lines, pp, oj = dcx(fk)
        check("ddllcal refused (13), no write, no progress file, JSON REFUSED: %s" % why_, rc == 13 and lines[-1].startswith("STAGE2_STEP ddllcal 65 REFUSED ") and not fk.log
              and json.load(open(oj))["result"] == "REFUSED" and not os.path.exists(pp) and len(lines) == 1)
    rc, lines, pp, oj = dcx(dc_world(drop=True, return_us=2000), snap=os.path.join(tmp, "dc-nosnap.json"))
    check("ddllcal with no snapshot: REFUSED (13), nothing written", rc == 13 and lines[-1].startswith("STAGE2_STEP ddllcal 65 REFUSED "))
    for what_, env_ in (("a process on the V100", FakeEnv(pids=[7])), ("ECC Enabled", FakeEnv(ecc="Enabled")), ("the HBM clock is not 877.5", FakeEnv(metered="1107.0")),
                        ("hbm-oc active", FakeEnv(units_active=["hbm-oc"])), ("the gpu-maint flag missing", FakeEnv(gpu_maint=False)), ("wrong PCI id", FakeEnv(pci_id="10de:1db4"))):
        fk = dc_world(drop=True, return_us=2000)
        rc, lines, pp, oj = dcx(fk, env=env_)
        check("ddllcal environment: %s -> 12, no write" % what_, rc == 12 and not fk.log and lines[-1].startswith("STAGE2_STEP ddllcal 65 FAIL precondition: "))
    fk = dc_world(drop=True, return_us=2000)
    rc, lines, pp, oj = dcx(fk, ndiv=88, env=FakeEnv(metered="877.5"))
    check("ddllcal --ndiv 88 with the clock metered 877.5: 12, no write (the clock is N x 13.5)", rc == 12 and not fk.log and "1188.0" in lines[-1])
    fk = dc_world(drop=True, return_us=2000)
    rc, lines, pp, oj = dcx(fk, ndiv=88, env=FakeEnv(metered="1188.0"))
    doc = json.load(open(oj))
    check("ddllcal --ndiv 88 with the clock metered 1188.0: rc 0, STAGE2_STEP ddllcal 88 OK, the same two writes", rc == 0 and lines[-1] == "STAGE2_STEP ddllcal 88 OK" and writes_of(fk) == DCW and doc["ndiv"] == 88)

    # ---- review H3: the low 24 bits of the 0x9xbc10 are the calibration's result, not a precondition
    fk = dc_world(drop=True, return_us=2000)
    for a_, low_ in zip(BC10, (0x242425, 0x000001, 0xFFFFFF, 0x242424)):
        fk.r[a_] = 0x80000000 | low_
    rc, lines, pp, oj = dcx(fk)
    doc = json.load(open(oj))
    check("T0 with other low 24 bits in the 0x9xbc10 (bit 31 set): not refused, rc 0, the values are in the JSON before and after and in the summary", rc == 0 and writes_of(fk) == DCW
          and [doc["before"]["%06x" % a_] for a_ in BC10] == ["80242425", "80000001", "80ffffff", "80242424"] and [doc["after"]["%06x" % a_] for a_ in BC10] == ["80242425", "80000001", "80ffffff", "80242424"]
          and "bc10=242425,000001,ffffff,242424" in lines[-2])

    # ---- review L3: a mark seen after T2 (a late 0) counts too, while T3 is within 10 ms of T1
    fk = dc_world(drop_at_us=3000, return_us=5000)
    rc, lines, pp, oj = dcx(fk)
    doc = json.load(open(oj))
    check("bit31 is still 1 at T2 and drops 3 ms after the write, back at 5 ms: a mark (done), t3_us 5000..5300, mark seen at 3000..3300, rc 0, T3 still lasts the 10 ms",
          rc == 0 and doc["t2_bit31_dropped"] == [False] * 4 and doc["mark"] == "done" and 5000 <= doc["t3_us"] <= 5300 and 3000 <= doc["mark_seen_us"] <= 3300 and doc["t3_end_us"] >= 10000
          and "mark=done" in lines[-2] and writes_of(fk) == DCW)
    fk = dc_world(drop_at_us=3000, return_us=104000)
    rc, lines, pp, oj = dcx(fk)
    check("... the late mark waits for the return up to 100 ms (back only at 104 ms: timeout, rc 1)", rc == 1 and json.load(open(oj))["mark"] == "timeout" and json.load(open(oj))["t3_end_us"] >= 100000)
    fk = dc_world(drop_at_us=20000, return_us=25000)
    rc, lines, pp, oj = dcx(fk)
    doc = json.load(open(oj))
    check("a 0 that would come only after the 10 ms is no mark: no-mark, rc 0, t3_us about 10 ms", rc == 0 and doc["mark"] == "no-mark" and doc["mark_seen_us"] is None and 10000 <= doc["t3_us"] <= 10300)
    fk = dc_world(drop_at_us=9950, return_us=12000)
    rc, lines, pp, oj = dcx(fk)
    doc = json.load(open(oj))
    check("a 0 first read after the 10 ms from T1 (the drop 9.95 ms after the write is seen by the poll at 10.02 ms) is no mark: no-mark, rc 0, T3 ends at 10 ms", rc == 0 and doc["mark"] == "no-mark" and doc["mark_seen_us"] is None and 10000 <= doc["t3_end_us"] <= 10300)
    fk = dc_world(drop=True, return_us=2000)
    rc, lines, pp, oj = dcx(fk)
    check("the mark seen at T2 is recorded as seen at T2 (a few us)", json.load(open(oj))["mark_seen_us"] is not None and json.load(open(oj))["mark_seen_us"] < 100)

    # ---- review L1: a SIGTERM / SIGINT that arrives inside the window must not cost the records (real signal mask, a child process)
    if hasattr(os, "fork"):
        for sig_ in (signal.SIGTERM, signal.SIGINT):
            class SigProbe(FakeBar0):
                def _store(self, kind, reg, val):
                    FakeBar0._store(self, kind, reg, val)
                    if reg == DDLL and val == 0xC8:
                        os.kill(os.getpid(), sig_)                     # arrives while the mask blocks it
            fk = dc_world(drop=True, return_us=2000)
            fk.__class__ = SigProbe
            pp, oj, so = (os.path.join(tmp, "dc-sig%d-%s" % (sig_, n_)) for n_ in ("prog.txt", "out.json", "stdout.txt"))
            sys.stdout.flush()
            pid = os.fork()
            if pid == 0:
                try:
                    SIGMASK_HOOKS[:] = [block_signals, restore_signals]
                    sys.stdout = open(so, "w")
                    rc_child = execute("ddllcal", None, Ctx(FakeEnv(), lambda w: fk, dsnap, False, ndiv=65, progress=pp, out=oj))
                    sys.stdout.flush()
                    os._exit(rc_child)
                except BaseException:
                    os._exit(97)
            _, st_ = os.waitpid(pid, 0)
            out_lines = open(so).read().splitlines() if os.path.exists(so) else []
            doc = json.load(open(oj)) if os.path.exists(oj) else {}
            prog_ = open(pp).read().splitlines() if os.path.exists(pp) else []
            check("a %s inside the window: the card is back at 0x88 (writes 0xc8, 0x88), JSON result OK with after, progress lines t2..result OK, DC summary and the last line STAGE2_STEP ddllcal 65 OK are all written"
                  % signal.Signals(sig_).name, doc.get("result") == "OK" and len(doc.get("after", {})) == 57 and [p_.split(" ")[1] for p_ in prog_] == ["t1", "t2", "t3", "t4", "t5", "t6", "result"]
                  and out_lines[-1:] == ["STAGE2_STEP ddllcal 65 OK"] and len(out_lines) == 2 and out_lines[0].startswith("DC summary mark=done") and doc.get("after", {}).get("9a11dc") == "00000088"
                  and [e_[:2] for e_ in doc.get("events", []) if e_[0] == "t5"] == [["t5", "9a11dc"]])
            check("... and the signal still takes effect afterwards (SIGTERM: the child is killed by it; SIGINT: KeyboardInterrupt after the last line)",
                  (os.WIFSIGNALED(st_) and os.WTERMSIG(st_) == sig_) if sig_ == signal.SIGTERM else (os.WIFEXITED(st_) and os.WEXITSTATUS(st_) == 97))

    # ---- --dry-run, usage
    fk = dc_rec(dc_world(drop=True, return_us=2000))
    rc, lines, pp, oj = dcx(fk, dry=True, progress=False)
    doc = json.load(open(oj))
    check("ddllcal --dry-run: rc 0, last line STAGE2_STEP ddllcal 65 DRYRUN, no write, BAR0 opened read-only, JSON before with 57 words, the two words shown, no progress file",
          rc == 0 and lines[-1] == "STAGE2_STEP ddllcal 65 DRYRUN" and not fk.log and wlog[-1] is False and len(doc["before"]) == 57 and doc["result"] == "DRYRUN"
          and any("9a11dc <- 000000c8" in ln_ and "9a11dc <- 00000088" in ln_ for ln_ in lines) and not os.path.exists(pp)
          and not any(NO_READ[0] <= a_ < NO_READ[1] or a_ in (0x98BC6C, 0x101000) for a_ in fk.rlog))
    fk = dc_world(drop=True, return_us=2000)
    mut_set(DDLL_PHY, 0x7FBFF)(fk)
    rc, lines, pp, oj = dcx(fk, dry=True, progress=False)
    check("ddllcal --dry-run with a precondition off: REFUSED (13), no write", rc == 13 and not fk.log)
    for ndiv_ in DC_NDIVS:
        fk = dc_world(drop=True, return_us=2000)
        rc, lines, pp, oj = dcx(fk, ndiv=ndiv_, dry=True, progress=False)
        if rc != 0 or lines[-1] != "STAGE2_STEP ddllcal %d DRYRUN" % ndiv_ or fk.log:
            check("ddllcal --ndiv %d dry run" % ndiv_, False)
    check("ddllcal --ndiv 65 and 82..97 are all usable (17 dry runs)", True)
    for why_, kw_ in (("--ndiv 66", dict(ndiv=66)), ("--ndiv 81", dict(ndiv=81)), ("--ndiv 98", dict(ndiv=98)), ("--ndiv 0", dict(ndiv=0)), ("no --progress", dict(progress=False)), ("no --out", dict(out=False)),
                      ("--bdf the PG500", dict(bdf=PG_BDF)), ("--allow-pid", dict(allow_pids=(1,)))):
        fk = dc_world(drop=True, return_us=2000)
        rc, lines, pp, oj = dcx(fk, env=FakeEnv(metered="%.1f" % (13.5 * kw_.get("ndiv", 65))), **kw_)
        check("ddllcal usage: %s -> 2, nothing written" % why_, rc == 2 and not fk.log)
    fk = dc_world(drop=True, return_us=2000)
    buf = io.StringIO()
    ctx = Ctx(FakeEnv(), lambda w: fk, dsnap, False, ndiv=65, progress=os.path.join(tmp, "dc-x.txt"), out=os.path.join(tmp, "dc-x.json"))
    with contextlib.redirect_stdout(buf):
        rc1 = execute("ddllcal", "extra", ctx)
        ctx.arg2, rc2 = "x", None
        rc2 = execute("ddllcal", None, ctx)
    check("ddllcal usage: a positional argument -> 2, nothing written", (rc1, rc2) == (2, 2) and not fk.log)
    fk = dc_world(drop=True, return_us=2000)
    rc, lines, pp, oj = dcx(fk, dry=True, progress=False, ndiv=82, env=FakeEnv(metered="1107.0"))
    check("ddllcal --dry-run needs no --progress (82 is usable)", rc == 0)

    # ---- ddllread
    for bdf_, pci_ in ((BDF, "V100"), (PG_BDF, "PG500")):
        fk = dc_rec(dc_world())
        f_out = os.path.join(tmp, "ddllread-%s.json" % pci_)
        rc, last = run("ddllread", f_out, fk, bdf=bdf_)
        d_ = json.load(open(f_out))
        check("ddllread %s: rc 0, STAGE2_STEP ddllread OK, 57 words and no error in the JSON, the reads are exactly the table in its order, no write, BAR0 read-only" % pci_,
              rc == 0 and last == "STAGE2_STEP ddllread OK" and len(d_["regs"]) == 57 and d_["errs"] == {} and d_["bdf"] == bdf_ and fk.rlog[-57:] == LIT_DDLL_READ
              and not fk.log and wlog[-1] is False and d_["regs"]["9a11dc"] == "00000088" and d_["regs"]["000000"] == "140000a1")
    for bdf_ in ("0000:23:00.1", "0000:2d:00.1", "0000:00:00.0", "", "23:00.0"):
        fk = dc_world()
        rc, last = run("ddllread", os.path.join(tmp, "ddllread-x.json"), fk, bdf=bdf_)
        check("ddllread --bdf '%s' is usage (2), nothing read" % bdf_, rc == 2 and not fk.log and not os.path.exists(os.path.join(tmp, "ddllread-x.json")))
    rc, last = run("ddllread", None, dc_world())
    check("ddllread without an output file is usage (2)", rc == 2)
    fk = dc_world()
    fk.r[unicast(0x9A0678, 9)] = 0xBAD00000
    fk.r[BC10[2]] = 0xFFFFFFFF
    f_out = os.path.join(tmp, "ddllread-err.json")
    rc, last = run("ddllread", f_out, fk)
    d_ = json.load(open(f_out))
    check("ddllread with 2 unreadable words: rc 1, the file is written, both words in errs (not in regs, not 0), the other 55 in regs",
          rc == 1 and last.startswith("STAGE2_STEP ddllread FAIL unreadable: ") and sorted(d_["errs"]) == sorted(["%06x" % unicast(0x9A0678, 9), "%06x" % BC10[2]]) and len(d_["regs"]) == 55
          and "%06x" % BC10[2] not in d_["regs"])
    fk = dc_world()
    fk.r[0] = 0x140000A2
    rc, last = run("ddllread", os.path.join(tmp, "ddllread-b0.json"), fk)
    check("ddllread with another PMC_BOOT_0: rc 1 (the file is written)", rc == 1 and os.path.exists(os.path.join(tmp, "ddllread-b0.json")))
    rc, last = run("ddllread", os.path.join(tmp, "ddllread-pci.json"), dc_world(), env=FakeEnv(pci_id="10de:1db4"))
    check("ddllread of a card that is neither V100 nor PG500: 12", rc == 12)
    rc, last = run("ddllread", os.path.join(tmp, "ddllread-prod.json"), dc_world(), env=FakeEnv(ecc="Enabled", pids=[1], units_active=["hbm-oc"], metered="1107.0"))
    check("ddllread needs no other precondition (production running): rc 0", rc == 0)
    fk = dc_world()
    rc, last = run("ddllread", os.path.join(tmp, "ddllread-n.json"), fk, ndiv=82)
    check("ddllread with --ndiv 82 is usage (2)", rc == 2 and not fk.log)
    check("ddll_rd refuses a word outside the table (0x988000, 0x98bc6c, 0x101000, 0x9a1004)", all(_refuses(ddll_rd, FakeBar0(), a_) for a_ in (0x988000, 0x98BC6C, 0x101000, 0x9A1004)))

    # ---- the command line (--fake) with the real clock (the fake DDLL model comes from the "ddll" key of the state file)
    DC_CLOCK[0] = time.perf_counter_ns
    dstate, dprog, dout = (os.path.join(tmp, n_) for n_ in ("dc-state.json", "dc-cli-prog.txt", "dc-cli.json"))
    fk = dc_world(drop=True, return_us=2000)
    fk.path = dstate
    fk.save(env=dict(FAKE_ENV_DEFAULT))
    saved_cli_dc = (list(RT_HOOKS), list(SYNC_HOOKS), list(WAIT_HOOKS), list(SIGMASK_HOOKS), list(WATCH_SLEEP))
    outb = io.StringIO()
    with contextlib.redirect_stdout(outb):
        rcd0 = main(["--fake", dstate, "--snap", dsnap, "--ndiv", "65", "--progress", dprog, "--out", dout, "--dry-run", "ddllcal"])
        st_dry = json.load(open(dstate))["regs"]["9a11dc"]
        rcd1 = main(["--fake", dstate, "--snap", dsnap, "--ndiv", "65", "--progress", dprog, "--out", dout, "ddllcal"])
        rcd2 = main(["--fake", dstate, "ddllread", os.path.join(tmp, "dc-cli-read.json")])
        rcd3 = main(["--fake", dstate, "--bdf", PG_BDF, "ddllread", os.path.join(tmp, "dc-cli-read2.json")])
        rcd4 = main(["--fake", dstate, "--bdf", "0000:99:00.0", "ddllread", os.path.join(tmp, "dc-cli-read3.json")])
    RT_HOOKS[:], SYNC_HOOKS[:], WAIT_HOOKS[:], SIGMASK_HOOKS[:], WATCH_SLEEP[:] = saved_cli_dc
    st_doc = json.load(open(dstate))
    check("CLI --fake: ddllcal --dry-run, ddllcal, ddllread (V100, PG500) rc 0; another BDF rc 2 (%d %d %d %d %d)" % (rcd0, rcd1, rcd2, rcd3, rcd4), (rcd0, rcd1, rcd2, rcd3, rcd4) == (0, 0, 0, 0, 2)
          and "STAGE2_STEP ddllcal 65 DRYRUN" in outb.getvalue() and "STAGE2_STEP ddllcal 65 OK" in outb.getvalue() and "STAGE2_STEP ddllread OK" in outb.getvalue())
    check("CLI --fake: nothing written by the dry run, the state file holds 0x9a11dc = 0x88 afterwards and keeps the \"ddll\" model", st_dry == "00000088" and st_doc["regs"]["9a11dc"] == "00000088"
          and st_doc["ddll"] == {"drop": True, "return_us": 2000} and json.load(open(dout))["mark"] == "done" and json.load(open(dout))["t3_us"] >= 2000)
    for argv_, why_ in ((["--ndiv", "70", "ddllcal"], "--ndiv 70"), (["ddllcal"], "no --ndiv"), (["--ndiv", "88", "kstep", "k2"], "--ndiv 88 with kstep"), (["--ndiv", "66", "verify", "k6"], "--ndiv 66 with verify"),
                        (["--ndiv", "65", "ddllcal", "extra"], "a positional argument")):
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            try:
                rcx = main(["--fake", dstate, "--snap", dsnap, "--progress", dprog, "--out", dout] + argv_)
            except SystemExit as e_:
                rcx = e_.code
        check("CLI: %s is rejected (2)" % why_, rcx == 2)
    with contextlib.redirect_stdout(io.StringIO()):
        rcx = main(["--fake", dstate, "--snap", dsnap, "--ndiv", "82", "verify", "k6"])
    check("CLI: --ndiv 82 verify k6 still parses (its own result is the card's: any rc but 2)", rcx != 2)
    DC_CLOCK[0] = saved_clock_dc
    saved_cli_au = (list(RT_HOOKS), list(SYNC_HOOKS), list(WAIT_HOOKS), list(SIGMASK_HOOKS), list(WATCH_SLEEP), list(AUDIT_SLEEP))
    au_cli = os.path.join(tmp, "au-cli.json")
    t_au = time.monotonic()
    with contextlib.redirect_stdout(io.StringIO()) as au_out:
        rca1 = main(["--fake", dstate, "auditread", au_cli])
        rca3 = main(["--fake", dstate, "auditread"])
    t_au = time.monotonic() - t_au
    RT_HOOKS[:], SYNC_HOOKS[:], WAIT_HOOKS[:], SIGMASK_HOOKS[:], WATCH_SLEEP[:], AUDIT_SLEEP[:] = saved_cli_au
    check("CLI --fake: auditread rc 0 (no real wait of 27 s: %.1f s), the file has the series; no output file is usage (2)" % t_au,
          rca1 == 0 and t_au < 20 and len(json.load(open(au_cli))["series"]["9a0210"]) == 10 and "STAGE2_STEP auditread OK" in au_out.getvalue() and rca3 == 2)

    # ---------------------------------------------------------------------------------------------- phywbase / phyw (SCRIPT-SPEC-PW.md)
    sig_pw, pw_wait = [], []                  # the last output line seen at each unblock; (seconds, writes so far, reads so far) of each wait
    SIGMASK_HOOKS[:] = [lambda: (sig_ev.append(("block", len(cur[0].log))), "oldmask")[1],
                        lambda old: (sig_ev.append(("unblock", len(cur[0].log), old)), sig_pw.append(sys.stdout.getvalue().splitlines()[-1:] if hasattr(sys.stdout, "getvalue") else None))]      # the recorders of this selftest again (an earlier CLI case replaced them)
    WAIT_HOOKS[:] = [lambda s_: (wait_ev.append((s_, len(cur[0].log))), pw_wait.append((s_, len(cur[0].log), len(getattr(cur[0], "rlog", [])))))]
    from fractions import Fraction
    import inspect
    import math
    import struct as _struct
    PWV = [v for row_ in PW_FAKE_WORDS for v in row_]

    def pw_at(lst_, i_):
        return lst_[i_] if -len(lst_) <= i_ < len(lst_) else ""
    LIT_PWB = [0x9A1144, 0x9A1148, 0x9A114C, 0x9A1150, 0x9A1154, 0x9A12C4, 0x9A12C8, 0x9A12CC, 0x9A12D0]
    LIT_PWROWS = [0x900000 + i_ * 0x4000 + (r_ - 0x9A0000) for i_ in range(0, 16, 2) for r_ in LIT_PWB]
    LIT_PWODD = [0x900000 + i_ * 0x4000 + (r_ - 0x9A0000) for i_ in range(1, 16, 2) for r_ in LIT_PWB]
    check("PW_BCAST is the literal order of the 9 words", list(PW_BCAST) == LIT_PWB)
    check("PW_ROWS_ADDR: 72 words, the 9 words of partition 0, then partition 2, ... 14 (literal addresses, no duplicate)", list(PW_ROWS_ADDR) == LIT_PWROWS and len(set(PW_ROWS_ADDR)) == 72
          and LIT_PWROWS[:2] == [0x901144, 0x901148] and LIT_PWROWS[9] == 0x909144 and LIT_PWROWS[-1] == 0x9392D0)
    check("PW_ODD_ADDR: the 72 words of the odd partitions (literal), PW_ZERO_ADDR = the 9 broadcast words then those 72 (81 words)", list(PW_ODD_ADDR) == LIT_PWODD and len(set(PW_ODD_ADDR)) == 72
          and list(PW_ZERO_ADDR) == LIT_PWB + LIT_PWODD and len(PW_ZERO_ADDR) == 81 and not set(PW_ROWS_ADDR) & set(PW_ZERO_ADDR))
    check("PW_READ is the 72, the 9 broadcast, the 72 odd words, then PMC_BOOT_0 (154 words, no duplicate), nothing of 0x988000..0x98bfff, 0x101000, 0x9a11dc",
          list(PW_READ) == LIT_PWROWS + LIT_PWB + LIT_PWODD + [0] and len(set(PW_READ)) == 154 and not any(NO_READ[0] <= a_ < NO_READ[1] or a_ in (0x101000, DDLL) for a_ in PW_READ))
    check("PW_R13_READ: the 13 registers of ROWS_SD, broadcast + 16 unicast (221 words), not in PW_READ, not in 0x988000..0x98bfff",
          len(PW_R13_READ) == 221 and len(set(PW_R13_READ)) == 221 and not set(PW_R13_READ) & set(PW_READ) and not any(NO_READ[0] <= a_ < NO_READ[1] for a_ in PW_R13_READ) and PW_R13_READ[0] == C0)
    check("the PW constants are the literal ones", (PW_NDIVS, PW_BASE_LO, PW_BASE_HI, PW_T_LO, PW_T_HI, EXIT_NOTWRITABLE, PW_WAIT_S) == (tuple(range(82, 98)), 0x80, 0x1FF, 0x40, 0x1FF, 15, 0.001)
          and PW_STATES == (("boot", "s0"), ("k6", "k6"), ("kvc", "kvc"), ("kuc", "kuc"), ("kd5", "kd5")))
    check("PW_FAKE_WORDS: 8 rows of 9 (the values of results/ar2/ar2-a0.json: sum 17513, 0xe9..0x102), pw_fake_regs puts them on the even partitions and 0 on the broadcast and the odd ones",
          len(PW_FAKE_WORDS) == 8 and all(len(r_) == 9 for r_ in PW_FAKE_WORDS) and sum(PWV) == 17513 and (min(PWV), max(PWV)) == (0xE9, 0x102)
          and all(pw_fake_regs()[a_] == v_ for a_, v_ in zip(PW_ROWS_ADDR, PWV)) and all(pw_fake_regs()[a_] == 0 for a_ in PW_ZERO_ADDR) and pw_fake_regs()[PW_ROWS_ADDR[0]] == 0xFD)

    # ---- the target value: integers only, round half up, 0x40..0x1ff for every N 82..97 and base 0x80..0x1ff (brute force against an exact fraction)
    bad_t = [(b_, n_) for n_ in range(82, 98) for b_ in range(0x80, 0x200)
             if pw_target(b_, n_) != math.floor(Fraction(b_ * 65, n_) + Fraction(1, 2)) or pw_target(b_, n_) != (b_ * 65 + n_ // 2) // n_ or not 0x40 <= pw_target(b_, n_) <= 0x1FF]
    check("pw_target: all %d pairs N 82..97 x base 0x80..0x1ff are round-half-up of base x 65 / N and inside 0x40..0x1ff" % (16 * 384), not bad_t)
    check("pw_target(205, 82) is 163 (162.5 rounds up; Python's round() would give 162)", pw_target(205, 82) == 163 and pw_target(0x80, 82) == 101 and pw_target(0x1FF, 97) == 342)
    src_t = inspect.getsource(pw_target)
    check("pw_target is integer arithmetic only: no float, no round(), no single /", "float" not in src_t and "round(" not in src_t and re.search(r"(?<!/)/(?!/)", src_t) is None)
    check("the extreme targets: base 0x80 at N 97 is 0x56, base 0x1ff at N 82 is 0x195 (inside 0x40..0x1ff)", pw_target(0x80, 97) == 0x56 and pw_target(0x1FF, 82) == 0x195)

    # ---- the fake world of phyw
    class PwHk(FakeBar0):
        """FakeBar0 that records every read and the gc state at every phyw write; hooks = {writes logged so far: f(self)} runs after that write; rd_fail(self, reg) -> True makes a read a bus error."""
        def __init__(self, *a_, **k_):
            FakeBar0.__init__(self, *a_, **k_)
            self.hooks, self.rlog, self.gcs, self.rd_fail = {}, [], [], None

        def _rd(self, reg, bus_check):
            self.rlog.append(reg)
            if self.rd_fail is not None and self.rd_fail(self, reg):
                raise SystemExit("bus error reading %06x (test)" % reg)
            return FakeBar0._rd(self, reg, bus_check)

        def _store(self, kind, reg, val):
            if reg in PW_ROW_SET:
                self.gcs.append(gc.isenabled())
            FakeBar0._store(self, kind, reg, val)
            h_ = self.hooks.get(len(self.log))
            if h_ is not None:
                h_(self)

    def pw_world(state="kuc", words=None, pw=None):
        """The V100 as phyw expects it: the 13 registers in the known state `state` (boot k6 kvc kuc kd5), the 72 words at the real values (PW_FAKE_WORDS), the 81 check words 0."""
        if state == "boot":
            r_ = boot_state()
        elif state == "k6":
            r_ = pg_state()
        else:
            st_ = k_state_named(state)
            r_ = boot_state()
            r_.update(st_)
            r_.update(k_gen_expect(st_, K_BASE_GEN))
        r_ = pw_fake_regs(r_)
        r_.update(words or {})
        fk_ = PwHk(r_)
        fk_.pw = dict(pw or {})
        return fk_

    pw_n = [0]
    BASE_WORDS = dict(zip(PW_ROWS_ADDR, PWV))

    def pw_base_file(words=None, text=None, **over):
        pw_n[0] += 1
        path_ = os.path.join(tmp, "pw-base-%d.json" % pw_n[0])
        w_ = BASE_WORDS if words is None else words
        doc_ = {"boot_id": "fake-boot", "time": "t", "metered_mhz": 877.5, "ok": True, "words": {"%06x" % a_: "%08x" % v_ for a_, v_ in w_.items()}, "zeros": {}, "errs": []}
        doc_.update(over)
        with open(path_, "w") as fh_:
            fh_.write(text if text is not None else json.dumps(doc_))
        return path_
    PWBASE = pw_base_file()

    def pwx(fk_, ndiv=89, back=False, dry=False, base="default", env=None, snap=None, progress=True, out=True, arg=None, **kw):
        pw_n[0] += 1
        pp_ = progress if isinstance(progress, str) else os.path.join(tmp, "pw-%d-prog.txt" % pw_n[0])
        oj_ = os.path.join(tmp, "pw-%d.json" % pw_n[0])
        cur[0] = fk_
        buf_ = io.StringIO()
        ctx_ = Ctx(env or FakeEnv(metered="%.1f" % (13.5 * ndiv)), lambda w: (wlog.append(w), fk_)[1], snap or dsnap, dry, ndiv=ndiv, progress=pp_ if progress else None, out=oj_ if out else None,
                   base=PWBASE if base == "default" else base, back=back, **kw)
        with contextlib.redirect_stdout(buf_):
            rc_ = execute("phyw", arg, ctx_)
        return rc_, buf_.getvalue().splitlines(), pp_, oj_

    def pw_exp(n):
        return [v if n == "base" else math.floor(Fraction(v * 65, n) + Fraction(1, 2)) for v in PWV]
    PW89, PW85 = pw_exp(89), pw_exp(85)
    check("the oracle: base x 65 / 89 rounded half up for the first words (0xfd -> 185, 0x102 -> 188)", PW89[0] == 185 and PW89[8] == 188 and PW85[0] == 193 and pw_exp("base") == PWV)
    EXP89 = list(zip(PW_ROWS_ADDR, PW89))

    for st_, stg_ in (("boot", "s0"), ("k6", "k6"), ("kvc", "kvc"), ("kuc", "kuc"), ("kd5", "kd5")):
        rc, last = run("verify", stg_, pw_world(st_), snap=dsnap)
        check("the fake V100 of the phyw cases in state %s passes `verify %s`" % (st_, stg_), rc == 0)

    # ---- the guard
    pw_rows89 = tuple((a_, v_, pw_target(v_, 89)) for a_, v_ in zip(PW_ROWS_ADDR, PWV))
    pw_g = Guarded(FakeBar0())
    check("outside phyw: no word of the 72 / 81 / 0x9a11dc / 0x9a1010 takes a value 0..0x1ff through the guard (brute force)",
          not any(_refuses(check_write, a_, v_) is False for a_ in list(PW_ROWS_ADDR) + list(PW_ZERO_ADDR) + [DDLL, DDLL_PHY] for v_ in list(range(0x200)) + [0xC8, 0x88, 0xFFFFFFFF]))
    check("outside phyw: raw_wr and wr of a row are refused and nothing is logged", all(_refuses(pw_g.raw_wr, PW_ROWS_ADDR[0], v_) and _refuses(pw_g.wr, PW_ROWS_ADDR[0], v_) for v_ in (0x80, 182, 0x100)) and not pw_g.inner.log and PW_ACTIVE[0] is None)
    with pw_window(pw_rows89):
        check("pw_window() is open inside (PW_ACTIVE holds 144 pairs), no other window is open", PW_ACTIVE[0] is not None and len(PW_ACTIVE[0]) == 144 and DC_ACTIVE[0] is False and SD_ACTIVE[0] is False and K_ACTIVE[0] is None)
        want_in = {(a_, v_) for a_, v_, _ in pw_rows89} | {(a_, t_) for a_, _, t_ in pw_rows89}
        acc_pw = set()
        for a_ in list(PW_ROWS_ADDR) + list(PW_ZERO_ADDR) + [DDLL, DDLL_PHY, 0x98BC6C, 0x9A1004, C0, MR1, SELF_REF, ALERT, 0x9A0210]:
            for v_ in list(range(0x200)) + [0xC8, 0x88, 0x114F9537, 0x30C44419, 0x80000D07, 0x00000D07, 0x002000BF, 0x00100092, 0xFFFFFFFF]:
                try:
                    check_write(a_, v_)
                    acc_pw.add((a_, v_))
                except Refused:
                    pass
        check("brute force inside pw_window: exactly the 72 (word, target) and the 72 (word, old value) pairs pass (%d)" % len(acc_pw), acc_pw == want_in and len(acc_pw) == 144)
        pg_ = Guarded(FakeBar0())
        pg_.raw_wr(PW_ROWS_ADDR[0], pw_rows89[0][2])
        pg_.raw_wr(PW_ROWS_ADDR[0], pw_rows89[0][1])
        check("inside pw_window the target and the old value of a row pass as posted writes (two raw writes, in this order)", writes_of(pg_.inner) == [(PW_ROWS_ADDR[0], pw_rows89[0][2]), (PW_ROWS_ADDR[0], pw_rows89[0][1])]
              and all(k_ == "raw" for k_, *_ in pg_.inner.log))
        n_pg = len(pg_.inner.log)
        for reg_, val_, why_ in ((PW_ROWS_ADDR[0], pw_rows89[0][2] + 1, "another value of a word of the 9"), (PW_ROWS_ADDR[0], pw_rows89[1][2] if pw_rows89[1][2] != pw_rows89[0][2] else 1, "the target of another row"),
                                 (0x9A1144, pw_rows89[0][2], "the broadcast word 0x9a1144 with a target value"), (0x9A1144, pw_rows89[0][1], "the broadcast word 0x9a1144 with an old value"),
                                 (PW_BCAST[5], 0x100, "the broadcast word 0x9a12c4"), (PW_ODD_ADDR[0], pw_rows89[0][2], "a word of an odd partition"), (PW_ODD_ADDR[0], 0, "a word of an odd partition with 0"),
                                 (DDLL, 0xC8, "0x9a11dc <- 0xc8"), (DDLL, 0x88, "0x9a11dc <- 0x88"), (C0, 0x144F9537, "CONFIG0 (one of the 13 pairs)"), (MR2, 0x002000BF, "MR2 (one of the 13 pairs)"),
                                 (PW_ROWS_ADDR[1], 0x1FF + 1, "0x200"), (PW_ROWS_ADDR[1], pw_rows89[1][2] | 1 << 31, "a target with bit 31")):
            check("inside pw_window: %s is refused (raw_wr and wr), nothing reached the card" % why_, _refuses(pg_.raw_wr, reg_, val_) and _refuses(pg_.wr, reg_, val_))
        check("... and the refused writes left no entry in the log", len(pg_.inner.log) == n_pg)
        pg_.inner.fail_writes = set()
        check("inside pw_window Guarded.wr of an allowed pair still stops at the lower layer (the fake / real Bar0.wr refuse these words), nothing stored", _raises(lambda: pg_.wr(PW_ROWS_ADDR[0], pw_rows89[0][2]), SystemExit)
              and len(pg_.inner.log) == n_pg)
        check("inside pw_window the 13 old pairs and the two DDLL values are refused", all(_refuses(check_write, a_, v_) for a_, v_ in LITERAL_PAIRS) and all(_refuses(check_write, a_, v_) for a_, v_ in DC_PAIRS))
    check("pw_window() is closed again (PW_ACTIVE None)", PW_ACTIVE[0] is None)
    try:
        with pw_window(pw_rows89):
            raise KeyError("x")
    except KeyError:
        pass
    check("pw_window() is closed after an exception too", PW_ACTIVE[0] is None and _refuses(pw_g.raw_wr, PW_ROWS_ADDR[0], pw_rows89[0][2]))
    for why_, rows_ in (("rows in the wrong order", tuple(reversed(pw_rows89))), ("71 rows", pw_rows89[:-1]), ("an odd-partition word in a row", ((PW_ODD_ADDR[0], 0x100, 0x90),) + pw_rows89[1:]),
                        ("a target of 0x3f", ((PW_ROWS_ADDR[0], 0xFD, 0x3F),) + pw_rows89[1:]), ("a target of 0x200", ((PW_ROWS_ADDR[0], 0xFD, 0x200),) + pw_rows89[1:]), ("no rows", ())):
        def open_bad_(rows_=rows_):
            with pw_window(rows_):
                pass
        check("pw_window refuses %s, and is not left open" % why_, _raises(open_bad_, Refused) and PW_ACTIVE[0] is None)
    with dc_window():
        check("inside dc_window a phyw pair is refused and pw is not open", _refuses(check_write, PW_ROWS_ADDR[0], pw_rows89[0][2]) and PW_ACTIVE[0] is None)
    acc_old2 = set()
    for a_ in sorted(WRITE_OK) + [MR0, MR4] + list(PW_ROWS_ADDR[:10]) + list(PW_BCAST):
        for v_ in {v for (rr_, v) in LITERAL_PAIRS if rr_ == a_} | {0x114F9537, 0x30C44419, 0x002000BF, 0x00100092} | set(range(0x200)):
            try:
                check_write(a_, v_)
                acc_old2.add((a_, v_))
            except Refused:
                pass
    check("outside phyw exactly the 13 old pairs are still writable", acc_old2 == LITERAL_PAIRS and PW_ACTIVE[0] is None)
    check("the 72 words are in no table of the old writers (WRITE_OK, ALLOWED_PAIRS, SD_WINDOW_PAIRS, DC_PAIRS)", not PW_ROW_SET & (set(WRITE_OK) | {a_ for a_, _ in ALLOWED_PAIRS} | {a_ for a_, _ in SD_WINDOW_PAIRS} | {a_ for a_, _ in DC_PAIRS}))
    fk = FakeBar0()
    check("the fake refuses a word through wr, a broadcast word / an odd word through raw_wr, and stores a phyw word at its own address only",
          _raises(lambda: fk.wr(PW_ROWS_ADDR[0], 0x100), SystemExit) and _raises(lambda: fk.raw_wr(0x9A1144, 0x100), SystemExit) and _raises(lambda: fk.raw_wr(PW_ODD_ADDR[0], 0x100), SystemExit) and not fk.log
          and (fk.raw_wr(PW_ROWS_ADDR[0], 0x100), fk.r[PW_ROWS_ADDR[0]], fk.r.get(unicast(PW_ROWS_ADDR[0], 1)), fk.r.get(0x9A1144))[1:] == (0x100, None, 0x1000 + PHY_1000.index(0x9A1144)) and len(fk.log) == 1)

    class RB(RealBar0):
        def __init__(self):
            self.m = bytearray(16 << 20)
    rb_ = RB()
    peek_ = lambda a_: _struct.unpack_from("<I", rb_.m, a_)[0]
    check("RealBar0.raw_wr: a phyw word outside pw_window is refused by the guard, nothing stored", _refuses(rb_.raw_wr, PW_ROWS_ADDR[0], pw_rows89[0][2]) and peek_(PW_ROWS_ADDR[0]) == 0)
    with pw_window(pw_rows89):
        rb_.raw_wr(PW_ROWS_ADDR[0], pw_rows89[0][2])
        check("RealBar0.raw_wr: inside pw_window a row's target is stored", peek_(PW_ROWS_ADDR[0]) == pw_rows89[0][2])
        check("RealBar0.raw_wr: the broadcast word and an odd word are refused (address check), another value of a row is refused (guard), nothing stored",
              _raises(lambda: rb_.raw_wr(0x9A1144, pw_rows89[0][2]), SystemExit) and _raises(lambda: rb_.raw_wr(PW_ODD_ADDR[0], pw_rows89[0][2]), SystemExit)
              and _refuses(rb_.raw_wr, PW_ROWS_ADDR[0], pw_rows89[0][2] + 1) and peek_(0x9A1144) == 0 and peek_(PW_ODD_ADDR[0]) == 0 and peek_(PW_ROWS_ADDR[0]) == pw_rows89[0][2])
    check("pw_rd refuses a word outside its tables (0x988000, 0x98bc6c, 0x101000, 0x9a11dc, 0x9a1004, 0x9a1158)", all(_refuses(pw_rd, FakeBar0(), a_) for a_ in (0x988000, 0x98BC6C, 0x101000, DDLL, 0x9A1004, 0x9A1158)))

    # ---- phywbase
    def pwb(fk_, env=None, arg="default", **kw):
        pw_n[0] += 1
        oj_ = os.path.join(tmp, "pwb-%d.json" % pw_n[0])
        rc_, out_ = run_full("phywbase", oj_ if arg == "default" else arg, fk_, env=env, **kw)
        return rc_, out_.splitlines(), oj_
    fk = pw_world("boot")
    rc, lines, oj = pwb(fk)
    doc = json.load(open(oj))
    check("phywbase on the fake V100: rc 0, the last line is STAGE2_STEP phywbase OK", rc == 0 and lines[-1] == "STAGE2_STEP phywbase OK")
    check("... the file has boot_id, time, metered_mhz, ok, words, zeros, errs; ok true, boot_id fake-boot, 877.5", {"boot_id", "time", "metered_mhz", "ok", "words", "zeros", "errs"} <= set(doc)
          and doc["ok"] is True and doc["boot_id"] == "fake-boot" and doc["metered_mhz"] == 877.5 and doc["errs"] == [])
    check("... words: the 72 words (literal addresses, 8 hex digits) with the real values; zeros: the 81 words, all 00000000", doc["words"] == {"%06x" % a_: "%08x" % v_ for a_, v_ in zip(LIT_PWROWS, PWV)}
          and list(doc["words"]) == ["%06x" % a_ for a_ in LIT_PWROWS] and doc["zeros"] == {"%06x" % a_: "00000000" for a_ in LIT_PWB + LIT_PWODD})
    check("... nothing written, the BAR was opened read-only, every word of PW_READ read once, nothing of 0x988000..0x98bfff / 0x101000 read", not fk.log and wlog[-1] is False
          and sorted(fk.rlog) == sorted(PW_READ) and not any(NO_READ[0] <= a_ < NO_READ[1] or a_ == 0x101000 for a_ in fk.rlog))
    pw_bad_cases = (("an upper 16 bit set (0x00010100)", lambda f_: f_.r.__setitem__(PW_ROWS_ADDR[3], 0x10100)), ("a word below the floor (0x7f)", lambda f_: f_.r.__setitem__(PW_ROWS_ADDR[10], 0x7F)),
                    ("a word above 0x1ff (0x200)", lambda f_: f_.r.__setitem__(PW_ROWS_ADDR[71], 0x200)), ("a word 0", lambda f_: f_.r.__setitem__(PW_ROWS_ADDR[0], 0)),
                    ("an odd-partition word not 0", lambda f_: f_.r.__setitem__(PW_ODD_ADDR[5], 1)), ("a broadcast word not 0", lambda f_: f_.r.__setitem__(PW_BCAST[8], 0x100)),
                    ("PMC_BOOT_0 not a GV100", lambda f_: f_.r.__setitem__(0, 0x140000A2)))
    for why_, mut_ in pw_bad_cases:
        fk = pw_world("boot")
        mut_(fk)
        rc, lines, oj = pwb(fk)
        doc = json.load(open(oj))
        check("phywbase with %s: rc 1, STAGE2_STEP phywbase FAIL <why>, the file is written with \"ok\": false, nothing written" % why_,
              rc == 1 and lines[-1].startswith("STAGE2_STEP phywbase FAIL ") and doc["ok"] is False and len(doc["words"]) == 72 and not fk.log)
    fk = pw_world("boot")
    fk.fail_read_exit = {5}
    rc, lines, oj = pwb(fk)
    doc = json.load(open(oj))
    check("phywbase with an unreadable word: rc 1, the word is in errs and not in words (no 0), ok false", rc == 1 and lines[-1].startswith("STAGE2_STEP phywbase FAIL unreadable: ") and len(doc["errs"]) == 1
          and len(doc["words"]) == 71 and doc["ok"] is False)
    for why_, env_ in (("877.5 not metered (1107.0)", FakeEnv(metered="1107.0")), ("ECC enabled", FakeEnv(ecc="Enabled")), ("a process on the V100", FakeEnv(pids=[7])), ("a V100 unit active", FakeEnv(units_active=["hbm-oc"])),
                       ("no /var/lib/gpu-maint", FakeEnv(gpu_maint=False)), ("another card", FakeEnv(pci_id="10de:1db4"))):
        fk = pw_world("boot")
        rc, lines, oj = pwb(fk, env=env_)
        check("phywbase with %s: rc 12, no file, nothing written" % why_, rc == 12 and lines[-1].startswith("STAGE2_STEP phywbase FAIL precondition: ") and not os.path.exists(oj) and not fk.log)
    rc, lines, oj = pwb(pw_world("boot"), arg=None)
    check("phywbase without an output file is usage (2)", rc == 2)
    rc, lines, oj = pwb(pw_world("boot"), ndiv=82)
    check("phywbase --ndiv 82 is usage (2)", rc == 2)

    # ---- phyw --ndiv 89 from every known state of the 13 registers
    for st_ in ("boot", "k6", "kvc", "kuc", "kd5"):
        fk = pw_world(st_)
        before_ = {k_: v_ for k_, v_ in fk.r.items() if k_ not in PW_ROW_SET}
        rc, lines, pp, oj = pwx(fk)
        doc = json.load(open(oj))
        check("phyw --ndiv 89 in state %s: rc 0, STAGE2_STEP phyw 89 OK, exactly the 72 writes (word, (base x 65 + 44) // 89) in the order of PW_ROWS_ADDR, all posted" % st_,
              rc == 0 and lines[-1] == "STAGE2_STEP phyw 89 OK" and writes_of(fk) == EXP89 and [k_ for k_, *_ in fk.log] == ["raw"] * 72 and doc["state"] == st_)
        check("... the card holds the 72 targets and nothing else changed (the 81 words, the 13 registers, every other word)", all(fk.r[a_] == t_ for a_, t_ in EXP89) and {k_: v_ for k_, v_ in fk.r.items() if k_ not in PW_ROW_SET} == before_)
    fk = pw_world("kuc")
    pw_pre = {k_: v_ for k_, v_ in fk.r.items()}
    fs_at, n_sig, n_wait, real_fs = [], len(sig_ev), len(wait_ev), os.fsync
    os.fsync = lambda fd: (fs_at.append(len(fk.log)), real_fs(fd))[1]
    try:
        rc, lines, pp, oj = pwx(fk)
    finally:
        os.fsync = real_fs
    doc = json.load(open(oj))
    prog_ = (open(pp).read().splitlines() if os.path.exists(pp) else [])
    m_ = re.fullmatch(r"PW summary level=base->89 changed=72 min_ratio=(0\.\d+) max_ratio=(0\.\d+)", lines[-2])
    check("phyw 89: the line before the last is PW summary level=base->89 changed=72 with min_ratio / max_ratio around 65/89 (0.7303)", m_ is not None and 0.72 < float(m_.group(1)) <= float(m_.group(2)) < 0.74)
    check("... JSON: result OK, ndiv 89, back false, level base, target_level 89, 72 rows (address, old, new), before holds the 72 + 81 words, PMC_BOOT_0 and the 221 words of the 13 registers, after the targets",
          doc["result"] == "OK" and doc["ndiv"] == 89 and doc["back"] is False and doc["level"] == "base" and doc["target_level"] == "89" and len(doc["rows"]) == 72
          and doc["rows"][0] == ["901144", "000000fd", "%08x" % PW89[0]] and doc["before"]["words"] == {"%06x" % a_: "%08x" % v_ for a_, v_ in zip(PW_ROWS_ADDR, PWV)} and len(doc["before"]["zeros"]) == 81
          and doc["before"]["boot0"] == "140000a1" and len(doc["before"]["r13"]) == 221 and doc["after"]["words"] == {"%06x" % a_: "%08x" % v_ for a_, v_ in EXP89} and doc["n_written"] == 72 and doc["boot_id"] == "fake-boot")
    check("... progress file: PW w1 about to write 72 words level=base -> 89, then PW w2 (72 at the target), then PW result OK", pw_at(prog_, 0) == "PW w1 about to write 72 words level=base -> 89" and len(prog_) == 3
          and pw_at(prog_, 1) == "PW w2 at_target=72 at_before=0 other=0 problems=0" and pw_at(prog_, 2) == "PW result OK")
    check("... fsync: the first line alone before the first write, the others in one fsync after the 72nd write", fs_at == [0, 72])
    check("... SIGTERM / SIGINT / SIGHUP blocked before the first write and let through only after the last line", sig_ev[n_sig:] == [("block", 0), ("unblock", 72, "oldmask")])
    check("... gc is off at all 72 writes and on again afterwards", fk.gcs == [False] * 72 and gc.isenabled())
    check("... the 72 writes follow each other with no read in between; one 1 ms wait after the 72nd write and no other wait", all(not e_[3] for e_ in fk.log[1:]) and wait_ev[n_wait:] == [(0.001, 72)])
    check("... no read of 0x988000..0x98bfff or 0x101000, no write to the broadcast words, the odd partitions or 0x9a11dc, the BAR was opened for writing, pw_window is closed",
          not any(NO_READ[0] <= a_ < NO_READ[1] or a_ == 0x101000 for a_ in fk.rlog) and all(r_ in PW_ROW_SET for _, r_, _, _ in fk.log) and wlog[-1] is True and PW_ACTIVE[0] is None)

    # ---- dry run
    fk = pw_world("kuc")
    rc, lines, pp, oj = pwx(fk, dry=True)
    doc = json.load(open(oj))
    check("phyw --dry-run: rc 0, last line STAGE2_STEP phyw 89 DRYRUN, no write, BAR0 read-only, no progress file, JSON result DRYRUN with the 72 rows, the 72 rows are printed",
          rc == 0 and lines[-1] == "STAGE2_STEP phyw 89 DRYRUN" and not fk.log and wlog[-1] is False and not os.path.exists(pp) and doc["result"] == "DRYRUN" and len(doc["rows"]) == 72
          and len([l_ for l_ in lines if l_.startswith("  (dry run) ")]) == 72 and lines[0] == "  (dry run) 901144 000000fd -> %08x" % PW89[0])
    rc, lines, pp, oj = pwx(fk, dry=True, progress=False)
    check("phyw --dry-run needs no --progress", rc == 0 and lines[-1] == "STAGE2_STEP phyw 89 DRYRUN")
    fk = pw_world("kuc")
    fk.r[0x9A1148] = 1
    rc, lines, pp, oj = pwx(fk, dry=True)
    check("phyw --dry-run with a precondition off: REFUSED (13), no write", rc == 13 and lines[-1].startswith("STAGE2_STEP phyw 89 REFUSED ") and not fk.log)

    # ---- the levels: base -> 85 -> 89 -> back, nothing-to-write
    fk = pw_world("kuc")
    rc, lines, pp, oj = pwx(fk, ndiv=85)
    prog_ = (open(pp).read().splitlines() if os.path.exists(pp) else [])
    check("phyw 85 from base: OK, 72 writes of the 85 values, summary and progress say level base -> 85", rc == 0 and lines[-1] == "STAGE2_STEP phyw 85 OK" and writes_of(fk) == list(zip(PW_ROWS_ADDR, PW85))
          and lines[-2].startswith("PW summary level=base->85 changed=72 ") and pw_at(prog_, 0) == "PW w1 about to write 72 words level=base -> 85" and all(fk.r[a_] == t_ for a_, t_ in zip(PW_ROWS_ADDR, PW85)))
    fk.log.clear()
    rc, lines, pp, oj = pwx(fk, ndiv=85)
    doc = json.load(open(oj))
    check("phyw 85 again while at level 85: rc 0, STAGE2_STEP phyw 85 OK nothing-to-write, no write, no progress file, JSON NOTHING_TO_WRITE (level 85)",
          rc == 0 and lines[-1] == "STAGE2_STEP phyw 85 OK nothing-to-write" and not fk.log and not os.path.exists(pp) and doc["result"] == "NOTHING_TO_WRITE" and doc["level"] == "85" and lines[-2].startswith("PW summary level=85->85 changed=0 "))
    rc, lines, pp, oj = pwx(fk, ndiv=89)
    prog_ = (open(pp).read().splitlines() if os.path.exists(pp) else [])
    check("phyw 89 from level 85: the targets come from the base file (not from the 85 values): 72 writes of the 89 values, level 85 -> 89", rc == 0 and lines[-1] == "STAGE2_STEP phyw 89 OK" and writes_of(fk) == EXP89
          and lines[-2].startswith("PW summary level=85->89 changed=72 ") and pw_at(prog_, 0) == "PW w1 about to write 72 words level=85 -> 89" and all(fk.r[a_] == t_ for a_, t_ in EXP89))
    fk.log.clear()
    rc, lines, pp, oj = pwx(fk, ndiv=89, back=True)
    doc = json.load(open(oj))
    prog_ = (open(pp).read().splitlines() if os.path.exists(pp) else [])
    m_ = re.fullmatch(r"PW summary level=89->base changed=72 min_ratio=(1\.\d+) max_ratio=(1\.\d+)", lines[-2])
    check("phyw --back (N 89) from level 89: STAGE2_STEP phyw-back 89 OK, 72 writes of the base values in table order, the card is back at base, level 89 -> base",
          rc == 0 and lines[-1] == "STAGE2_STEP phyw-back 89 OK" and writes_of(fk) == list(zip(PW_ROWS_ADDR, PWV)) and all(fk.r[a_] == v_ for a_, v_ in zip(PW_ROWS_ADDR, PWV)) and m_ is not None
          and pw_at(prog_, 0) == "PW w1 about to write 72 words level=89 -> base" and doc["back"] is True and doc["target_level"] == "base" and doc["level"] == "89")
    fk.log.clear()
    rc, lines, pp, oj = pwx(fk, ndiv=89, back=True)
    check("phyw --back at base: STAGE2_STEP phyw-back 89 OK nothing-to-write, no write", rc == 0 and lines[-1] == "STAGE2_STEP phyw-back 89 OK nothing-to-write" and not fk.log and not os.path.exists(pp))
    rc, lines, pp, oj = pwx(fk, ndiv=82)
    check("phyw 82 from base: OK, the 82 values (the lowest N)", rc == 0 and writes_of(fk) == list(zip(PW_ROWS_ADDR, pw_exp(82))) and lines[-1] == "STAGE2_STEP phyw 82 OK")
    fk.log.clear()
    rc, lines, pp, oj = pwx(fk, ndiv=97)
    check("phyw 97 from level 82 (going up and across): OK, the 97 values (the highest N), level 82 -> 97", rc == 0 and writes_of(fk) == list(zip(PW_ROWS_ADDR, pw_exp(97))) and lines[-2].startswith("PW summary level=82->97 "))
    fk.log.clear()
    rc, lines, pp, oj = pwx(fk, ndiv=90, back=True)
    check("phyw --back with N 90 from level 97: back at base (N only names the clock), phyw-back 90 OK", rc == 0 and lines[-1] == "STAGE2_STEP phyw-back 90 OK" and writes_of(fk) == list(zip(PW_ROWS_ADDR, PWV)))
    levels_syn = {a_: 1 for a_ in PW_ROWS_ADDR}
    check("pw_levels: at the base the level is exactly base; when words are all 1 the base and 16 more levels fit (not exactly one)", pw_levels(BASE_WORDS, BASE_WORDS) == ["base"] and len(pw_levels(levels_syn, levels_syn)) == 17
          and pw_levels(BASE_WORDS, dict(zip(PW_ROWS_ADDR, PW85))) == [85] and pw_levels(BASE_WORDS, {**BASE_WORDS, PW_ROWS_ADDR[7]: BASE_WORDS[PW_ROWS_ADDR[7]] + 1}) == [])

    # ---- preconditions: REFUSED (13), nothing written, JSON REFUSED, no progress file
    def pw_refused(desc, fk_=None, **kw):
        fk_ = fk_ or pw_world("kuc")
        rc_, lines_, pp_, oj_ = pwx(fk_, **kw)
        j_ = json.load(open(oj_)) if os.path.exists(oj_) else {}
        check("phyw refused (13), no write, no progress file, JSON REFUSED: %s" % desc, rc_ == 13 and re.fullmatch(r"STAGE2_STEP phyw(-back)? \d+ REFUSED .+", lines_[-1]) is not None and not fk_.log
              and not os.path.exists(pp_) and j_.get("result") == "REFUSED" and j_.get("why"))
        return lines_
    pw_refused("the base file is of another boot", base=pw_base_file(boot_id="another-boot"))
    pw_refused("the base file says ok false", base=pw_base_file(ok=False))
    pw_refused("the base file has no \"ok\"", base=pw_base_file(text=json.dumps({"boot_id": "fake-boot", "words": {"%06x" % a_: "%08x" % v_ for a_, v_ in BASE_WORDS.items()}})))
    pw_refused("the base file lacks one of the 72 words", base=pw_base_file(words={a_: v_ for a_, v_ in BASE_WORDS.items() if a_ != PW_ROWS_ADDR[40]}))
    pw_refused("a word of the base file is malformed", base=pw_base_file(text=json.dumps({"boot_id": "fake-boot", "ok": True, "words": {**{"%06x" % a_: "%08x" % v_ for a_, v_ in BASE_WORDS.items()}, "%06x" % PW_ROWS_ADDR[3]: "xyz"}})))
    pw_refused("the base file is not JSON", base=pw_base_file(text="not json {"))
    pw_refused("the base file does not exist", base=os.path.join(tmp, "no-such-base.json"))
    fk = pw_world("kuc")
    poke(fk, C0, 0x12345678)
    pw_refused("the 13 registers are in no known state (CONFIG0 changed)", fk)
    fk = pw_world("kuc")
    fk.r[PW_ROWS_ADDR[20]] += 1
    pw_refused("one of the 72 words is another value (the words fit no level)", fk)
    fk = pw_world("kuc", words={a_: v_ + 1 for a_, v_ in BASE_WORDS.items()})
    pw_refused("all 72 words are 1 above the base (no level)", fk)
    fk = pw_world("kuc", words=dict(zip(PW_ROWS_ADDR, PW89)))
    for i_ in (0, 36):
        fk.r[PW_ROWS_ADDR[i_]] = BASE_WORDS[PW_ROWS_ADDR[i_]]
    pw_refused("most words are at level 89, two are at the base (DDLL-T-like: a part changed)", fk)
    fk = pw_world("kuc")
    fk.r[PW_BCAST[2]] = 1
    pw_refused("a broadcast word is not 0", fk)
    fk = pw_world("kuc")
    fk.r[PW_ODD_ADDR[40]] = 1
    pw_refused("a word of an odd partition is not 0", fk)
    fk = pw_world("kuc")
    fk.r[0] = 0x140000A2
    pw_refused("PMC_BOOT_0 is not a GV100", fk)
    fk = pw_world("kuc")
    fk.fail_read_exit = {3}
    pw_refused("a word cannot be read", fk)
    low_w = {**BASE_WORDS, PW_ROWS_ADDR[0]: 0x45}
    pw_refused("a base word below 0x80 (0x45; its target at N 89 would be 0x32)", pw_world("kuc", words=low_w), base=pw_base_file(words=low_w))
    high_w = {**BASE_WORDS, PW_ROWS_ADDR[0]: 0x300}
    pw_refused("a base word above 0x1ff (0x300; its target at N 89 would be 0x23f)", pw_world("kuc", words=high_w), base=pw_base_file(words=high_w))
    pw_refused("--back with a base word above 0x1ff", pw_world("kuc", words=high_w), base=pw_base_file(words=high_w), back=True)
    pw_refused("the snapshot file does not exist", snap=os.path.join(tmp, "no-such-snapshot.json"))
    fk = pw_world("kuc")
    rc, lines, pp, oj = pwx(fk, base=None)
    check("phyw without --base is usage (2), nothing written", rc == 2 and not fk.log)
    for why_, kw_ in (("--ndiv 81", dict(ndiv=81)), ("--ndiv 98", dict(ndiv=98)), ("--ndiv 65", dict(ndiv=65)), ("no --out", dict(out=False)), ("no --progress", dict(progress=False)), ("a positional argument", dict(arg="x"))):
        fk = pw_world("kuc")
        rc, lines, pp, oj = pwx(fk, **kw_)
        check("phyw usage: %s -> 2, nothing written" % why_, rc == 2 and not fk.log)
    for why_, env_ in (("the clock metered 877.5 (not N x 13.5)", FakeEnv(metered="877.5")), ("the clock metered for N 88", FakeEnv(metered="1188.0")), ("ECC enabled", FakeEnv(ecc="Enabled")), ("a process on the V100", FakeEnv(pids=[7])),
                       ("a V100 unit active", FakeEnv(units_active=["llama-server"])), ("no /var/lib/gpu-maint", FakeEnv(gpu_maint=False)), ("another card", FakeEnv(pci_id="10de:1db4"))):
        fk = pw_world("kuc")
        rc, lines, pp, oj = pwx(fk, env=env_)
        check("phyw environment: %s -> 12, nothing written, no file" % why_, rc == 12 and lines[-1].startswith("STAGE2_STEP phyw 89 FAIL precondition: ") and not fk.log and not os.path.exists(oj) and not os.path.exists(pp))

    # ---- the card does not take the writes / takes some / something else moves
    def exp_pairs(vals_):
        return list(zip(PW_ROWS_ADDR, vals_))
    fk = pw_world("kuc", pw={"mode": "ignore"})
    rc, lines, pp, oj = pwx(fk)
    doc = json.load(open(oj))
    prog_ = (open(pp).read().splitlines() if os.path.exists(pp) else [])
    check("the card ignores the writes (b): rc 15, STAGE2_STEP phyw 89 NOTWRITABLE, exactly the 72 writes (no way out), PW summary before the last line, the card unchanged",
          rc == 15 and lines[-1] == "STAGE2_STEP phyw 89 NOTWRITABLE" and lines[-2].startswith("PW summary level=base->89 ") and writes_of(fk) == EXP89 and all(fk.r[a_] == v_ for a_, v_ in zip(PW_ROWS_ADDR, PWV))
          and not any(l_.startswith("STEP_FAIL") for l_ in lines))
    check("... JSON result NOTWRITABLE, progress ends PW result NOTWRITABLE and has no PW recover line", doc["result"] == "NOTWRITABLE" and doc["flag"] is None and pw_at(prog_, -1) == "PW result NOTWRITABLE" and not any("recover" in l_ for l_ in prog_))
    acc_some = list(PW_ROWS_ADDR[:5]) + [PW_ROWS_ADDR[40]]
    fk = pw_world("kuc", pw={"mode": "partial", "accept": acc_some})
    rc, lines, pp, oj = pwx(fk)
    doc = json.load(open(oj))
    prog_ = (open(pp).read().splitlines() if os.path.exists(pp) else [])
    n_sig = len(sig_ev)
    check("the card takes 6 of the 72 writes (c), takes the way out: rc 1, the 72 writes, then the 72 old values in table order (144 writes), all 72 back, REBOOT_NOT_NEEDED",
          rc == 1 and writes_of(fk) == EXP89 + list(zip(PW_ROWS_ADDR, PWV)) and all(fk.r[a_] == v_ for a_, v_ in zip(PW_ROWS_ADDR, PWV)) and lines[-1] == "STAGE2_STEP phyw 89 FAIL w2 REBOOT_NOT_NEEDED"
          and re.fullmatch(r"STEP_FAIL phyw 89 w2: 6 of 72 words at the target, 66 at the old value, 0 other REBOOT_NOT_NEEDED", lines[-3]) is not None and lines[-2].startswith("PW summary level=base->89 "))
    check("... JSON result FAIL, stage w2, flag REBOOT_NOT_NEEDED, 144 writes counted by the fake; progress: w1 line, PW w2 6 at the target, PW recover, PW result FAIL w2 REBOOT_NOT_NEEDED", doc["result"] == "FAIL" and doc["stage"] == "w2"
          and doc["flag"] == "REBOOT_NOT_NEEDED" and len(fk.log) == 144 and pw_at(prog_, 1) == "PW w2 at_target=6 at_before=66 other=0 problems=0" and pw_at(prog_, 2).startswith("PW recover ") and pw_at(prog_, -1) == "PW result FAIL w2 REBOOT_NOT_NEEDED")
    fk = pw_world("kuc", pw={"mode": "partial", "accept": list(PW_ROWS_ADDR[:10]), "max_writes": 10})
    rc, lines, pp, oj = pwx(fk)
    check("the card takes 10 writes and then no more (the way out is not taken): rc 1, 144 writes, FAIL w2 REBOOT_NEEDED, the 10 words stay at the target",
          rc == 1 and len(fk.log) == 144 and lines[-1] == "STAGE2_STEP phyw 89 FAIL w2 REBOOT_NEEDED" and re.fullmatch(r"STEP_FAIL phyw 89 w2: .* REBOOT_NEEDED", lines[-3]) is not None
          and all(fk.r[a_] == t_ for a_, t_ in EXP89[:10]) and json.load(open(oj))["flag"] == "REBOOT_NEEDED")

    def pw_change_c0(f_):
        poke(f_, C0, f_.r[C0] ^ 1)

    def pw_restore_c0(f_):
        poke(f_, C0, f_.r[C0] ^ 1)
    for why_, h1_, h2_, flag_, mid_ in (
            ("one of the 13 registers changed (stays changed)", {72: pw_change_c0}, None, "REBOOT_NEEDED", "13 registers changed"),
            ("one of the 13 registers changed and the way out brings it back", {72: pw_change_c0, 144: pw_restore_c0}, None, "REBOOT_NOT_NEEDED", "13 registers changed"),
            ("a broadcast check word became 5 (stays)", {72: lambda f_: f_.r.__setitem__(0x9A1144, 5)}, None, "REBOOT_NEEDED", "9a1144 is 00000005"),
            ("an odd-partition check word became 5 and goes back to 0 in the way out", {72: lambda f_: f_.r.__setitem__(PW_ODD_ADDR[4], 5), 144: lambda f_: f_.r.__setitem__(PW_ODD_ADDR[4], 0)}, None, "REBOOT_NOT_NEEDED", "is 00000005"),
            ("PMC_BOOT_0 reads another value (stays)", {72: lambda f_: f_.r.__setitem__(0, 0x140000A2)}, None, "REBOOT_NEEDED", "PMC_BOOT_0 is 140000a2"),
            ("PMC_BOOT_0 reads another value until the way out", {72: lambda f_: f_.r.__setitem__(0, 0x140000A2), 144: lambda f_: f_.r.__setitem__(0, BOOT0)}, None, "REBOOT_NOT_NEEDED", "PMC_BOOT_0 is 140000a2")):
        fk = pw_world("kuc")
        fk.hooks = dict(h1_)
        rc, lines, pp, oj = pwx(fk)
        check("W2 finds %s: the way out (the 72 old values written, 144 writes), rc 1, FAIL w2 %s" % (why_, flag_), rc == 1 and len(fk.log) == 144 and writes_of(fk)[72:] == list(zip(PW_ROWS_ADDR, PWV)) and lines[-1] == "STAGE2_STEP phyw 89 FAIL w2 %s" % flag_
              and re.fullmatch(r"STEP_FAIL phyw 89 w2: .*%s.* %s" % (re.escape(mid_), flag_), lines[-3]) is not None)
    for why_, kw_, nfail_ in (("a RuntimeError at the 10th write", {"fail_writes": {10}}, "RuntimeError"), ("a bus error (SystemExit) at the 10th write", {"fail_exit": {10}}, "SystemExit")):
        fk = pw_world("kuc")
        for k_, v_ in kw_.items():
            setattr(fk, k_, v_)
        rc, lines, pp, oj = pwx(fk)
        doc = json.load(open(oj))
        check("%s: the way out writes all 72 old values (9 + 72 writes logged), rc 1, STEP_FAIL phyw 89 w1 ... REBOOT_NOT_NEEDED, the card is back at base" % why_,
              rc == 1 and len(fk.log) == 81 and writes_of(fk)[:9] == EXP89[:9] and writes_of(fk)[9:] == list(zip(PW_ROWS_ADDR, PWV)) and all(fk.r[a_] == v_ for a_, v_ in zip(PW_ROWS_ADDR, PWV))
              and re.fullmatch(r"STEP_FAIL phyw 89 w1: %s: .* REBOOT_NOT_NEEDED" % nfail_, lines[-3]) is not None and lines[-1] == "STAGE2_STEP phyw 89 FAIL w1 REBOOT_NOT_NEEDED" and doc["n_written"] == 9)
    fk = pw_world("kuc")
    fk.fail_writes = {10, 12}
    rc, lines, pp, oj = pwx(fk)
    check("a write fails at the 10th attempt and one of the way out's writes fails too (the 12th): every other old value is still written (9 + 71), that word stays at the target: FAIL w1 REBOOT_NEEDED",
          rc == 1 and len(fk.log) == 80 and lines[-1] == "STAGE2_STEP phyw 89 FAIL w1 REBOOT_NEEDED" and fk.r[PW_ROWS_ADDR[1]] == PW89[1] and sum(1 for a_, v_ in zip(PW_ROWS_ADDR, PWV) if fk.r[a_] != v_) == 1)
    orig_cpw = globals()["check_pw_write"]
    pw_calls = [0]

    def deny_nth(reg, val):
        pw_calls[0] += 1
        if pw_calls[0] == deny_at[0]:
            raise Refused("test: refused")
        return orig_cpw(reg, val)
    globals()["check_pw_write"] = deny_nth
    try:
        for why_, at_, nwr_ in (("the first write", 145, 72), ("the 5th write", 149, 76)):
            fk = pw_world("kuc")
            pw_calls[0], deny_at = 0, [at_]
            rc, lines, pp, oj = pwx(fk)
            check("the guard refuses %s (after the 144 pairs were vetted): the way out, rc 1, STEP_FAIL w1 ... REBOOT_NOT_NEEDED, %d writes logged, the card at base" % (why_, nwr_ if at_ != 145 else 0),
                  rc == 1 and re.fullmatch(r"STEP_FAIL phyw 89 w1: test: refused REBOOT_NOT_NEEDED", lines[-3]) is not None and len(fk.log) == (72 if at_ != 145 else 0) + (at_ - 145)
                  and all(fk.r[a_] == v_ for a_, v_ in zip(PW_ROWS_ADDR, PWV)))
    finally:
        globals()["check_pw_write"] = orig_cpw
    fk = pw_world("kuc")
    fk.rd_fail = lambda f_, reg_: len(f_.log) == 72 and reg_ == PW_ROWS_ADDR[7] and not f_.__dict__.setdefault("fired", False) and f_.__dict__.update(fired=True) is None
    rc, lines, pp, oj = pwx(fk)
    check("a word cannot be read in W2 (once): the way out, 144 writes, the read after it is fine: rc 1, FAIL w2 REBOOT_NOT_NEEDED, 'unreadable' in the STEP_FAIL line",
          rc == 1 and len(fk.log) == 144 and lines[-1] == "STAGE2_STEP phyw 89 FAIL w2 REBOOT_NOT_NEEDED" and "unreadable: %06x" % PW_ROWS_ADDR[7] in lines[-3])
    fk = pw_world("kuc")
    fk.rd_fail = lambda f_, reg_: len(f_.log) >= 72 and reg_ == PW_ROWS_ADDR[7]
    rc, lines, pp, oj = pwx(fk)
    check("a word cannot be read in W2 and after the way out either: 144 writes, FAIL w2 REBOOT_NEEDED", rc == 1 and len(fk.log) == 144 and lines[-1] == "STAGE2_STEP phyw 89 FAIL w2 REBOOT_NEEDED")
    fk = pw_world("kuc")
    rc, lines, pp, oj = pwx(fk, progress=os.path.join(tmp, "no-dir", "prog.txt"))
    check("the progress line cannot be written (W0): nothing is written, rc 1, STEP_FAIL w0 REBOOT_NOT_NEEDED, the last line FAIL w0 REBOOT_NOT_NEEDED, pw_window never opened",
          rc == 1 and not fk.log and lines[-1] == "STAGE2_STEP phyw 89 FAIL w0 REBOOT_NOT_NEEDED" and re.fullmatch(r"STEP_FAIL phyw 89 w0: .* REBOOT_NOT_NEEDED", lines[-3]) is not None and PW_ACTIVE[0] is None)
    # ---- review additions (review-pw.md I1, I2, M1, M2, M3, M4, M6)
    # I1: the card ignores the writes AND something else moved after the 72nd write: not NOTWRITABLE; the way out, rc 1, REBOOT_NEEDED (NOT_NEEDED only when everything is back)
    for why_, hook_, flag_, mid_ in (
            ("one of the 13 registers changed", {72: pw_change_c0}, "REBOOT_NEEDED", "13 registers changed"),
            ("only a unicast copy of CONFIG0 changed", {72: lambda f_: f_.r.__setitem__(unicast(C0, 3), f_.r[unicast(C0, 3)] ^ 1)}, "REBOOT_NEEDED", "13 registers changed"),
            ("a broadcast check word became 5", {72: lambda f_: f_.r.__setitem__(0x9A1144, 5)}, "REBOOT_NEEDED", "9a1144 is 00000005"),
            ("an odd-partition check word became 5", {72: lambda f_: f_.r.__setitem__(PW_ODD_ADDR[4], 5)}, "REBOOT_NEEDED", "is 00000005"),
            ("PMC_BOOT_0 reads another value", {72: lambda f_: f_.r.__setitem__(0, 0x140000A2)}, "REBOOT_NEEDED", "PMC_BOOT_0 is 140000a2"),
            ("one of the 13 registers changed and the way out brings it back", {72: pw_change_c0, 144: pw_restore_c0}, "REBOOT_NOT_NEEDED", "13 registers changed")):
        fk = pw_world("kuc", pw={"mode": "ignore"})
        fk.hooks = dict(hook_)
        rc, lines, pp, oj = pwx(fk)
        check("the card ignores the writes (b) and %s after the 72nd write: not NOTWRITABLE; the way out (144 writes), rc 1, FAIL w2 %s" % (why_, flag_), rc == 1 and len(fk.log) == 144
              and lines[-1] == "STAGE2_STEP phyw 89 FAIL w2 %s" % flag_ and not any("NOTWRITABLE" in l_ for l_ in lines) and re.fullmatch(r"STEP_FAIL phyw 89 w2: .*%s.* %s" % (re.escape(mid_), flag_), lines[-3]) is not None)
    # M3: a change in one unicast copy of one of the 13 registers is seen (not only the broadcast word)
    fk = pw_world("kuc")
    fk.hooks = {72: lambda f_: f_.r.__setitem__(unicast(C0, 3), f_.r[unicast(C0, 3)] ^ 1)}
    rc, lines, pp, oj = pwx(fk)
    check("W2 finds one unicast copy of CONFIG0 changed (the broadcast word is as before): the way out (144 writes), rc 1, FAIL w2 REBOOT_NEEDED", rc == 1 and len(fk.log) == 144 and lines[-1] == "STAGE2_STEP phyw 89 FAIL w2 REBOOT_NEEDED")
    # I2: the preconditions of --back (the unattended path of ladder3's finish): the card at level 89, N 89
    words89 = dict(zip(PW_ROWS_ADDR, PW89))
    fk = pw_world("kuc", words=words89)
    rc, lines, pp, oj = pwx(fk, back=True)
    check("--back sanity: the card at level 89, rc 0, phyw-back 89 OK, the 72 base values written", rc == 0 and lines[-1] == "STAGE2_STEP phyw-back 89 OK" and writes_of(fk) == list(zip(PW_ROWS_ADDR, PWV)))
    for why_, env_ in (("the clock metered for another N (88)", FakeEnv(metered="1188.0")), ("the clock metered 877.5", FakeEnv(metered="877.5")), ("ECC enabled", FakeEnv(ecc="Enabled")),
                       ("a process on the V100", FakeEnv(pids=[7])), ("a V100 unit active", FakeEnv(units_active=["hbm-oc"])), ("no /var/lib/gpu-maint", FakeEnv(gpu_maint=False)), ("another card", FakeEnv(pci_id="10de:1db4"))):
        fk = pw_world("kuc", words=words89)
        rc, lines, pp, oj = pwx(fk, back=True, env=env_)
        check("phyw --back environment: %s -> 12, nothing written, no file" % why_, rc == 12 and lines[-1].startswith("STAGE2_STEP phyw-back 89 FAIL precondition: ") and not fk.log and not os.path.exists(oj) and not os.path.exists(pp))
    pw_refused("--back: the base file is of another boot", pw_world("kuc", words=words89), back=True, base=pw_base_file(boot_id="another-boot"))
    pw_refused("--back: the base file says ok false", pw_world("kuc", words=words89), back=True, base=pw_base_file(ok=False))
    pw_refused("--back: the base file does not exist", pw_world("kuc", words=words89), back=True, base=os.path.join(tmp, "no-such-base.json"))
    fk = pw_world("kuc", words=words89)
    poke(fk, C0, 0x12345678)
    pw_refused("--back: the 13 registers are in no known state", fk, back=True)
    fk = pw_world("kuc", words=words89)
    fk.r[PW_ROWS_ADDR[20]] += 1
    pw_refused("--back: one word is off the level (DDLL-T-like)", fk, back=True)
    fk = pw_world("kuc", words=words89)
    fk.r[PW_BCAST[2]] = 1
    pw_refused("--back: a broadcast check word is not 0", fk, back=True)
    fk = pw_world("kuc", words=words89)
    fk.r[PW_ODD_ADDR[40]] = 1
    pw_refused("--back: a word of an odd partition is not 0", fk, back=True)
    fk = pw_world("kuc", words=words89)
    fk.r[0] = 0x140000A2
    pw_refused("--back: PMC_BOOT_0 is not a GV100", fk, back=True)
    fk = pw_world("kuc", words=words89)
    fk.fail_read_exit = {3}
    pw_refused("--back: a word cannot be read", fk, back=True)
    pw_refused("--back: the snapshot file does not exist", pw_world("kuc", words=words89), back=True, snap=os.path.join(tmp, "no-such-snapshot.json"))
    fk = pw_world("kuc", words=words89)
    rc, lines, pp, oj = pwx(fk, back=True, base=None)
    check("phyw --back without --base is usage (2), nothing written", rc == 2 and not fk.log)
    # M1: the 1 ms wait comes after the 72nd write and BEFORE any read (W2 and the way out)
    fk = pw_world("kuc")
    pw_marks = []
    fk.hooks = {72: lambda f_: pw_marks.append(len(f_.rlog))}
    n_pw = len(pw_wait)
    rc, lines, pp, oj = pwx(fk)
    check("W2: the one 1 ms wait is after the 72nd write with no read between the write and the wait; the reads come after it", rc == 0 and pw_wait[n_pw:] == [(0.001, 72, pw_marks[0])] and len(fk.rlog) > pw_marks[0])
    fk = pw_world("kuc", pw={"mode": "partial", "accept": acc_some})
    pw_marks = []
    fk.hooks = {72: lambda f_: pw_marks.append(len(f_.rlog)), 144: lambda f_: pw_marks.append(len(f_.rlog))}
    n_pw = len(pw_wait)
    rc, lines, pp, oj = pwx(fk)
    check("the way out: a second 1 ms wait after the 144th write with no read between (the reads of W2 are before the 72 write-backs)", rc == 1 and len(pw_marks) == 2 and pw_wait[n_pw:] == [(0.001, 72, pw_marks[0]), (0.001, 144, pw_marks[1])]
          and pw_marks[1] > pw_marks[0])
    # M2: the signals are let through only after the last line is printed (the unblock sees the last line already in the output)
    n_spw = len(sig_pw)
    fk = pw_world("kuc")
    rc, lines, pp, oj = pwx(fk)
    check("the unblock of the signals happens once and only after the last line STAGE2_STEP phyw 89 OK is in the output", rc == 0 and sig_pw[n_spw:] == [["STAGE2_STEP phyw 89 OK"]])
    # M4: a row whose old value equals its target is written too (72 writes always): from level 93 to 94 the base value 0x80 gives the same word
    BASE2 = {**BASE_WORDS, **{a_: 0x80 for a_ in PW_ROWS_ADDR[:5]}}
    t93, t94 = [pw_target(BASE2[a_], 93) for a_ in PW_ROWS_ADDR], [pw_target(BASE2[a_], 94) for a_ in PW_ROWS_ADDR]
    n_diff = sum(1 for x_, y_ in zip(t93, t94) if x_ != y_)
    fk = pw_world("kuc", words=dict(zip(PW_ROWS_ADDR, t93)))
    rc, lines, pp, oj = pwx(fk, ndiv=94, base=pw_base_file(words=BASE2))
    check("rows with the same old value and target (5 of 72): still 72 writes in table order, changed=%d in the summary, the card at level 94" % n_diff, 0 < n_diff < 72 and 0 < 72 - n_diff and rc == 0 and writes_of(fk) == list(zip(PW_ROWS_ADDR, t94))
          and re.match(r"PW summary level=93->94 changed=%d " % n_diff, lines[-2]) is not None)
    fk = pw_world("kuc", words=dict(zip(PW_ROWS_ADDR, t93)), pw={"mode": "ignore"})
    rc, lines, pp, oj = pwx(fk, ndiv=94, base=pw_base_file(words=BASE2))
    check("the same card ignoring the writes: NOTWRITABLE with 72 writes (the equal rows are not skipped)", rc == 15 and len(fk.log) == 72)
    # M6: the ranges of the base words, the old values and the targets
    check("pw_range_problems: none for the 89 targets; one problem for a target 0x3f and for 0x200", pw_range_problems(dict(zip(PW_ROWS_ADDR, PW89))) == [] and len(pw_range_problems({**dict(zip(PW_ROWS_ADDR, PW89)), PW_ROWS_ADDR[3]: 0x3F})) == 1
          and len(pw_range_problems({**dict(zip(PW_ROWS_ADDR, PW89)), PW_ROWS_ADDR[3]: 0x200})) == 1 and pw_range_problems({**dict(zip(PW_ROWS_ADDR, PW89)), PW_ROWS_ADDR[3]: 0x40, PW_ROWS_ADDR[4]: 0x1FF}) == [])
    for why_, rows_ in (("an old value of 0x3f", ((PW_ROWS_ADDR[0], 0x3F, 0x90),) + pw_rows89[1:]), ("an old value of 0x200", ((PW_ROWS_ADDR[0], 0x200, 0x90),) + pw_rows89[1:]),
                        ("an old value with bit 31", ((PW_ROWS_ADDR[0], 0x80000100, 0x90),) + pw_rows89[1:])):
        def open_bad2_(rows_=rows_):
            with pw_window(rows_):
                pass
        check("pw_window refuses %s, and is not left open" % why_, _raises(open_bad2_, Refused) and PW_ACTIVE[0] is None)
    for why_, w_ in (("0x7f (below 0x80)", 0x7F), ("0x200 (above 0x1ff)", 0x200), ("0x10100 (upper 16 bits)", 0x10100)):
        bw_ = {**BASE_WORDS, PW_ROWS_ADDR[9]: w_}
        pw_refused("a word of the base file is %s" % why_, pw_world("kuc", words=bw_), base=pw_base_file(words=bw_))
    check("pw_load_base: the real base words are taken, a word 0x80 and a word 0x1ff are taken, 0x7f and 0x200 are not", pw_load_base(PWBASE, FakeEnv())[0] == BASE_WORDS
          and pw_load_base(pw_base_file(words={**BASE_WORDS, PW_ROWS_ADDR[0]: 0x80, PW_ROWS_ADDR[1]: 0x1FF}), FakeEnv())[0] is not None
          and pw_load_base(pw_base_file(words={**BASE_WORDS, PW_ROWS_ADDR[0]: 0x7F}), FakeEnv())[0] is None and pw_load_base(pw_base_file(words={**BASE_WORDS, PW_ROWS_ADDR[0]: 0x200}), FakeEnv())[0] is None)
    check("after all these runs pw_window is closed and the signals / gc are back (gc on)", PW_ACTIVE[0] is None and gc.isenabled())

    # ---- the command line (--fake): the state file carries the fake card, the write behaviour of the 72 words ("pw") and the environment
    saved_cli_pw = (list(RT_HOOKS), list(SYNC_HOOKS), list(WAIT_HOOKS), list(SIGMASK_HOOKS), list(WATCH_SLEEP))
    pst_new, pbase_cli, pprog, pout = (os.path.join(tmp, n_) for n_ in ("pw-new-state.json", "pw-cli-base.json", "pw-cli-prog.txt", "pw-cli.json"))
    outb = io.StringIO()
    with contextlib.redirect_stdout(outb):
        rcp0 = main(["--fake", pst_new, "phywbase", pbase_cli])
    new_doc = json.load(open(pst_new))
    base_cli = json.load(open(pbase_cli))
    check("CLI --fake with a new state file: phywbase rc 0, the new fake card has the real values on the 72 words (PW_FAKE_WORDS) and 0 on the others",
          rcp0 == 0 and "STAGE2_STEP phywbase OK" in outb.getvalue() and base_cli["ok"] is True and base_cli["words"] == {"%06x" % a_: "%08x" % v_ for a_, v_ in zip(PW_ROWS_ADDR, PWV)}
          and new_doc["regs"]["%06x" % PW_BCAST[0]] == "00000000" and new_doc["regs"]["%06x" % PW_ODD_ADDR[0]] == "00000000")
    pst = os.path.join(tmp, "pw-state.json")
    fk = pw_world("kuc")
    fk.path = pst
    fk.save(env=dict(FAKE_ENV_DEFAULT, metered="1201.5"))
    outb = io.StringIO()
    with contextlib.redirect_stdout(outb):
        rcp1 = main(["--fake", pst, "--snap", dsnap, "--ndiv", "89", "--base", pbase_cli, "--progress", pprog, "--out", pout, "--dry-run", "phyw"])
        st_dry = json.load(open(pst))["regs"]["%06x" % PW_ROWS_ADDR[0]]
        rcp2 = main(["--fake", pst, "--snap", dsnap, "--ndiv", "89", "--base", pbase_cli, "--progress", pprog, "--out", pout, "phyw"])
        st_w = json.load(open(pst))["regs"]
        rcp3 = main(["--fake", pst, "--snap", dsnap, "--ndiv", "89", "--base", pbase_cli, "--progress", pprog, "--out", pout, "--back", "phyw"])
        st_b = json.load(open(pst))["regs"]
        rcp4 = main(["--fake", pst, "--snap", dsnap, "--ndiv", "89", "--base", pbase_cli, "--progress", pprog, "--out", pout, "--back", "phyw"])
    check("CLI --fake: phyw --dry-run, phyw, phyw --back rc 0, the last lines DRYRUN / OK / phyw-back OK; a second --back is nothing-to-write; the state file follows (base, 89 values, base)",
          (rcp1, rcp2, rcp3, rcp4) == (0, 0, 0, 0) and "STAGE2_STEP phyw 89 DRYRUN" in outb.getvalue() and "STAGE2_STEP phyw 89 OK" in outb.getvalue() and "STAGE2_STEP phyw-back 89 OK\n" in outb.getvalue()
          and outb.getvalue().rstrip().splitlines()[-1] == "STAGE2_STEP phyw-back 89 OK nothing-to-write" and st_dry == "%08x" % PWV[0] and st_w["%06x" % PW_ROWS_ADDR[0]] == "%08x" % PW89[0]
          and all(st_w["%06x" % a_] == "%08x" % v_ for a_, v_ in EXP89) and all(st_b["%06x" % a_] == "%08x" % v_ for a_, v_ in zip(PW_ROWS_ADDR, PWV)))
    fk = pw_world("kuc", pw={"mode": "ignore"})
    fk.path = pst
    fk.save(env=dict(FAKE_ENV_DEFAULT, metered="1201.5"))
    outb = io.StringIO()
    with contextlib.redirect_stdout(outb):
        rcp5 = main(["--fake", pst, "--snap", dsnap, "--ndiv", "89", "--base", pbase_cli, "--progress", pprog, "--out", pout, "phyw"])
    check("CLI --fake: the \"pw\" key of the state file (mode ignore) makes phyw NOTWRITABLE (rc 15) and is kept in the file", rcp5 == 15 and outb.getvalue().rstrip().splitlines()[-1] == "STAGE2_STEP phyw 89 NOTWRITABLE"
          and json.load(open(pst))["pw"] == {"mode": "ignore"})
    RT_HOOKS[:], SYNC_HOOKS[:], WAIT_HOOKS[:], SIGMASK_HOOKS[:], WATCH_SLEEP[:] = saved_cli_pw
    for argv_, why_ in ((["--ndiv", "81", "--base", pbase_cli, "phyw"], "--ndiv 81"), (["--ndiv", "98", "--base", pbase_cli, "phyw"], "--ndiv 98"), (["--base", pbase_cli, "phyw"], "no --ndiv"),
                        (["--ndiv", "89", "phyw"], "no --base"), (["--ndiv", "89", "--base", pbase_cli, "phyw", "extra"], "a positional argument"), (["--ndiv", "82", "phywbase", pbase_cli], "phywbase with --ndiv 82")):
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            try:
                rcx = main(["--fake", pst, "--snap", dsnap, "--progress", pprog, "--out", pout] + argv_)
            except SystemExit as e_:
                rcx = e_.code
        check("CLI: %s is rejected (2)" % why_, rcx == 2)
    RT_HOOKS[:], SYNC_HOOKS[:], WAIT_HOOKS[:], SIGMASK_HOOKS[:], WATCH_SLEEP[:] = saved_cli_pw

    RT_HOOKS[:] = saved_hooks
    SYNC_HOOKS[:] = saved_sync
    SIGMASK_HOOKS[:], WAIT_HOOKS[:] = saved_sig, saved_wait
    import shutil
    shutil.rmtree(tmp, ignore_errors=True)
    # 2026-12-04: the ECC-on expectations (ECC_EXPECT_PATH)
    eb = selftest_ecc_expect()
    check("ecc_expect: missing = Disabled, Enabled read, anything else Disabled (%s)" % "; ".join(eb), not eb)
    global ECC_EXPECT_PATH
    import tempfile
    saved_p = ECC_EXPECT_PATH
    with tempfile.NamedTemporaryFile("w", delete=False, suffix=".ecc") as f_:
        f_.write("Enabled\n")
    try:
        def eccbad(regs_):
            return [x_ for x_ in snapshot_problems(regs_, {r_: [v_] * NFBPA for r_, v_ in regs_.items()}, PCI_ID) if x_.startswith(("9a033c", "9a0470"))]
        ECC_EXPECT_PATH = "/nonexistent/gpuoc-ecc"
        check("snapshot, ECC off expected: the boot state has no ECC problem", eccbad(boot_state()) == [])
        on_ = boot_state(); on_[MR4], on_[ECC_REG1] = ECC_ON_MR4, ECC_ON_REG1
        check("snapshot, ECC off expected: the ECC-on words are two problems", len(eccbad(on_)) == 2)
        ECC_EXPECT_PATH = f_.name
        check("snapshot, ECC on expected: the ECC-on words have no ECC problem", eccbad(on_) == [])
        check("snapshot, ECC on expected: the ECC-off words are two problems marked (ECC on)",
              len(eccbad(boot_state())) == 2 and all("(ECC on)" in x_ for x_ in eccbad(boot_state())))
    finally:
        ECC_EXPECT_PATH = saved_p
        os.unlink(f_.name)
    print("selftest: %d checks, %d failed" % (res["n"], len(res["bad"])))
    for d in res["bad"]:
        print("  FAILED: " + d)
    return finish("selftest", 0 if not res["bad"] else 1, "; ".join(res["bad"][:3]))


def main(argv) -> int:
    ap = argparse.ArgumentParser(description="stage 2 V100 HBM2 timing steps (see the module docstring)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--fake", metavar="STATE.json")
    ap.add_argument("--snap", default=os.path.join(HERE, "stage2-snapshot.json"))
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--allow-pid", type=int, action="append", default=[])
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--interval-ms", type=int, default=0)
    ap.add_argument("--bdf", default=BDF)
    ap.add_argument("--ndiv", type=int, default=None)                # 65 or 82 (ddllcal: 65 or 82..97); checked below
    ap.add_argument("--progress", default=None)
    ap.add_argument("--seconds", type=int, default=None)
    ap.add_argument("--out", default=None)
    ap.add_argument("--baseline", action="store_true")
    ap.add_argument("--envcheck", default=None)
    ap.add_argument("--base", default=None)                           # phyw: the phywbase file of this boot
    ap.add_argument("--back", action="store_true")                    # phyw: the 72 words back to the base file's values
    ap.add_argument("cmd", nargs="?")
    ap.add_argument("arg", nargs="?")
    ap.add_argument("arg2", nargs="?")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    if not a.cmd:
        print(__doc__)
        return 2
    if a.cmd == "ddllcal":
        if a.ndiv not in DC_NDIVS:
            ap.error("ddllcal needs --ndiv N with N = 65 or 82..97")
    elif a.cmd == "phyw":
        if a.ndiv not in PW_NDIVS:
            ap.error("phyw needs --ndiv N with N = 82..97")
    elif a.ndiv is None:
        a.ndiv = BOOT_NDIV
    elif a.ndiv not in K_NDIV_CHOICES:
        ap.error("argument --ndiv: invalid choice: %d (choose from %s)" % (a.ndiv, ", ".join(map(str, K_NDIV_CHOICES))))
    kw = dict(repeat=a.repeat, interval_ms=a.interval_ms, allow_pids=a.allow_pid, bdf=a.bdf, arg2=a.arg2, ndiv=a.ndiv, progress=a.progress, seconds=a.seconds, out=a.out,
              baseline=a.baseline, envcheck=a.envcheck, base=a.base, back=a.back)
    if a.fake:
        if os.path.exists(a.fake):
            doc = json.load(open(a.fake))
            fk = FakeBar0({int(k, 16): int(v, 16) for k, v in doc["regs"].items()}, a.fake)
            fk.ddll = dict(doc.get("ddll", {}))
            fk.pw = dict(doc.get("pw", {}))
            env = FakeEnv(**doc.get("env", {}))
        else:
            fk = FakeBar0(pw_fake_regs(), a.fake)
            fk.save(env=dict(FAKE_ENV_DEFAULT))
            env = FakeEnv()
        fk.strict = True
        ctx = Ctx(env, lambda w: fk, a.snap, a.dry_run, pg_bar=lambda: FakeBar0(pg_state()), **kw)
        RT_HOOKS[:] = [lambda: None, lambda: None]                    # a fake run never touches the scheduler
        SYNC_HOOKS[:] = [lambda: None]
        WAIT_HOOKS[:] = [lambda s_: None]
        SIGMASK_HOOKS[:] = [lambda: None, lambda old: None]
        WATCH_SLEEP[:] = [lambda s_: None]
        AUDIT_SLEEP[:] = [lambda s_: None]
    else:
        ctx = Ctx(RealEnv(), lambda w: RealBar0(a.bdf if a.cmd in ("phyread", "fbparead", "auditread", "kread", "ddllread") else BDF, write=w), a.snap, a.dry_run,
                  pg_bar=lambda: RealBar0(PG_BDF, write=False), **kw)
    rc = execute(a.cmd, a.arg, ctx)
    if rc == 2 and a.cmd != "verify-boot":                           # verify-boot's 2 = unreadable, not a usage error
        print(__doc__)
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
