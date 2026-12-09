#!/usr/bin/env python3
"""rmstate.py (2026-11-30, M5-1; M5-0's b5b8084c plus the RMTRAIN line): read-only.  Words of the V100 over BAR0, nothing else.

RMSTATE line (as M5-0): five words that tell whether RM / devinit touched the card.
  0x000000 PMC_BOOT_0       chip id (GV100 = 0x140000A1; hbmtiming.Bar0 refuses anything else)
  0x000200 PMC_ENABLE       engine enables (the CMP100-210 probe saw 0x40000020 before any devinit)
  0x02240C devinit flag     bit 1 is set by the VBIOS devinit and "flips back to 0 on suspend" (nouveau gf100_devinit_preinit)
  0x10A100 PMU CPUCTL       bit 4 = HALTED (stage2.py PMU_HALT_MASK), bit 5 = SLEEPING
  0x10A040 PMU MAILBOX0     nouveau gm200_devinit_post waits for bit 13 here after the devinit app
RMTRAIN line (new, an observation only): the FBPA words nouveau's Fermi / Kepler use after a mode register write
(results/timing-prior-art.md §6-§7 step 1; GF100/GK104 0x10F318 / 0x10F910 / 0x10F914 / 0x10F978 / 0x10F830 and the
per-partition 0x110974, moved to 0x9A0000 broadcast and 0x900000 + i*0x4000 unicast from GP100 on, open-gpu-doc):
  0x9A0318 0x9A0910 0x9A0914 0x9A0978 0x9A0830, and for i = 0..15: 0x900910 / 0x900914 / 0x900974 + i*0x4000.
  The V100's VBIOS never writes them; whether GV100 has them at all is the question.  An unreadable word prints ERR[...]
  and does not change the rc.

Open: hbmtiming.Bar0(bdf, write=False) = O_RDONLY + PROT_READ mmap of resource0 (no write is possible through it).
Each word is read on its own (an unreadable word prints ERR[...] and the others are still read).
Output: `RMSTATE <label> <time> ...`, `RMTRAIN <label> <time> ...`, then RMSTATE_OK when the five RMSTATE words were read.
rc 0, or rc 1 when an RMSTATE word or the open failed.

usage (root): python3 -I -B rmstate.py <label>
"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
# python -I does not put the script directory on sys.path.  Wanted order: HBMTIMING_DIR, this directory, ~/fbr-test (reversed for insert(0)).
for _d in reversed([d for d in (os.environ.get("HBMTIMING_DIR"), HERE, "/opt/gpuoc") if d]):
    if _d not in sys.path:
        sys.path.insert(0, _d)
import hbmtiming  # noqa: E402

BDF = "0000:23:00.0"
REGS = ((0x000000, "PMC_BOOT_0"), (0x000200, "PMC_ENABLE"), (0x02240C, "DEVINIT_FLAG"), (0x10A100, "PMU_CPUCTL"), (0x10A040, "PMU_MAILBOX0"))
TRAIN = tuple([(0x9A0318, "B318"), (0x9A0910, "B910"), (0x9A0914, "B914"), (0x9A0978, "B978"), (0x9A0830, "B830")]
              + [(0x900000 + i * 0x4000 + off, "P%d_%03x" % (i, off)) for i in range(16) for off in (0x910, 0x914, 0x974)])


def words(b, regs) -> tuple:
    out, bad = [], 0
    for reg, name in regs:   # one word at a time: with RM down some words may read 0xBAD..., the other words are still wanted
        try:
            out.append("%s(%06x)=%08x" % (name, reg, b.rd(reg)))
        except BaseException as e:  # hbmtiming raises SystemExit on 0xBAD... / 0xFFFFFFFF reads
            bad += 1
            out.append("%s(%06x)=ERR[%s]" % (name, reg, getattr(e, "code", e)))
    return out, bad


def main() -> int:
    if len(sys.argv) != 2 or not sys.argv[1].replace("-", "").replace("_", "").isalnum():
        print(__doc__.strip().splitlines()[-1], file=sys.stderr)
        return 2
    label = sys.argv[1]
    try:
        b = hbmtiming.Bar0(BDF, write=False)
    except BaseException as e:  # opening the BAR (PMC_BOOT_0 check) failed
        print("RMSTATE %s %s READ_FAILED open %r" % (label, time.strftime("%T"), e))
        return 1
    out, bad = words(b, REGS)
    print("RMSTATE %s %s %s" % (label, time.strftime("%T"), " ".join(out)), flush=True)
    tout, _tbad = words(b, TRAIN)
    print("RMTRAIN %s %s %s" % (label, time.strftime("%T"), " ".join(tout)), flush=True)
    if bad:
        return 1
    print("RMSTATE_OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
