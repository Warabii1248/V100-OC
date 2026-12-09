#!/usr/bin/env python3
"""hbmtiming.py (2026-11-28): read / loosen the live HBM2 command timings of one GV100 card over BAR0.

Purpose: give the V100 (VBIOS column 8, CL 21) the
PG500's looser column-8 command timings, then step the memory clock up.

Layout: FBPA broadcast CONFIG0..4 at 0x9a0290..0x9a02a0 (same as GA100, 170tune fbpa_regs.c; checked on GV100: CONFIG1
CL/WL = 21/7 on the V100 and 25/8 on the PG500, matching their MR2). Only command/row timings are written:
CL / WL / WR are also in the DRAM's mode registers (MR1/MR2 at 0x9a0330..0x9a0338); changing them on the controller
alone desynchronises the read pointer, so this tool refuses them. It also refuses to tighten anything unless
--allow-tighten (a too-tight row timing wedges the memory controller until reboot - 170tune docs).
Every write is a read-modify-write of one 32-bit broadcast register, read back from the broadcast and all 16
unicast copies. Nothing persists past a reboot or a driver reload.

usage (root):
  hbmtiming.py dump  <bdf>                       registers, decoded fields, unicast agreement
  hbmtiming.py save  <bdf> <file>                snapshot of every register this tool can write
  hbmtiming.py set   <bdf> FIELD=N ...           change fields (loosen only)  [--allow-tighten] [--dry-run]
  hbmtiming.py load  <bdf> <file>                write a snapshot back (any direction: it is the card's own state)
"""
import json
import mmap
import os
import struct
import sys
import time

BCAST = 0x9A0000
UNI_BASE, UNI_STRIDE, NFBPA = 0x900000, 0x4000, 16
NO_READ = (0x988000, 0x98C000)            # multicast PLL window: reading it hangs the PRI ring (v100-unlock)
C0, C1, C2, C3, C4, C10 = 0x9A0290, 0x9A0294, 0x9A0298, 0x9A029C, 0x9A02A0, 0x9A02F4
GEN = (0x9A02B0, 0x9A02B4, 0x9A02B8)
MR = (0x9A0300, 0x9A0330, 0x9A0334, 0x9A0338, 0x9A034C)
WRITABLE = (C0, C1, C2, C3, C4)
# name: (reg, lo, width, mode-register bound)
FIELDS = {
    "RC": (C0, 0, 8, False), "RFC": (C0, 8, 9, False), "RAS": (C0, 17, 7, False), "RP": (C0, 24, 7, False),
    "CL": (C1, 0, 7, True), "WL": (C1, 7, 7, True), "RD_RCD": (C1, 14, 6, False), "WR_RCD": (C1, 20, 6, False),
    "WR": (C2, 16, 7, True), "W2R_BUS": (C2, 24, 4, False), "R2W_BUS": (C2, 28, 4, False),
    "FAW": (C3, 9, 8, False), "CCDL": (C3, 24, 4, False), "CCDS": (C3, 28, 4, False),
    "RRD": (C4, 15, 6, False),
}
# RAS is also in MR3 bits 5:0 (11-28: V100 0xe0 = 32, PG500 0xe7 = 39): the DRAM uses its own copy for auto-precharge.
# Loosening only the controller's copy is allowed (it only makes the controller wait longer) but leaves the DRAM's at the
# old value - a sweep on top of it does not test a looser tRAS.
NEVER = {"CCDL", "CCDS"}                  # burst floor: tightening hangs the controller, loosening buys nothing (170tune)
# REFRESH (tREFI) is a maximum, not a minimum: "looser" is smaller there, so it is not offered at all.


class Bar0:
    def __init__(self, bdf: str, write: bool):
        self.fd = os.open("/sys/bus/pci/devices/%s/resource0" % bdf, (os.O_RDWR if write else os.O_RDONLY) | os.O_SYNC)
        prot = mmap.PROT_READ | (mmap.PROT_WRITE if write else 0)
        self.m = mmap.mmap(self.fd, 16 << 20, mmap.MAP_SHARED, prot)
        boot0 = self.rd(0)
        if boot0 != 0x140000A1:
            raise SystemExit("PMC_BOOT_0 = %08x, not a GV100: refusing" % boot0)

    def rd(self, reg: int) -> int:
        if NO_READ[0] <= reg < NO_READ[1]:
            raise SystemExit("refusing to read %06x (multicast window)" % reg)
        v = struct.unpack_from("<I", self.m, reg)[0]
        if v == 0xFFFFFFFF or v & 0xFFF00000 == 0xBAD00000:
            raise SystemExit("bus error reading %06x: %08x" % (reg, v))
        return v

    def wr(self, reg: int, val: int) -> None:
        if not (BCAST <= reg < BCAST + 0x1000):
            raise SystemExit("refusing to write %06x (outside the FBPA broadcast timing block)" % reg)
        self.rd(0)                                   # never write into a hung bus
        struct.pack_into("<I", self.m, reg, val)
        self.rd(0)


def unicast(reg: int, i: int) -> int:
    return UNI_BASE + i * UNI_STRIDE + (reg - BCAST)


def field(v: int, name: str) -> int:
    reg, lo, w, _ = FIELDS[name]
    return (v >> lo) & ((1 << w) - 1)


def put(v: int, name: str, n: int) -> int:
    reg, lo, w, _ = FIELDS[name]
    if not 0 < n < (1 << w):
        raise SystemExit("%s=%d does not fit %d bits (0 is a broken register, not a tight timing)" % (name, n, w))
    return (v & ~(((1 << w) - 1) << lo)) | (n << lo)


def regs_of(b: Bar0) -> dict:
    return {r: b.rd(r) for r in WRITABLE + (C10,) + GEN + MR}


def agree(b: Bar0, reg: int) -> list:
    """Unicast copies of a broadcast register that differ from the broadcast value."""
    want = b.rd(reg)
    return [(i, b.rd(unicast(reg, i))) for i in range(NFBPA) if b.rd(unicast(reg, i)) != want]


def cmd_dump(b: Bar0) -> int:
    r = regs_of(b)
    for reg in WRITABLE + (C10,) + GEN + MR:
        print("%06x = %08x" % (reg, r[reg]))
    print(" ".join("%s=%d" % (n, field(r[FIELDS[n][0]], n)) for n in FIELDS))
    print("MR2 RL code %d WL code %d (RL = code + 2: %d)" % ((r[0x9A0334] >> 3) & 0x1F, r[0x9A0334] & 7,
                                                          ((r[0x9A0334] >> 3) & 0x1F) + 2))
    bad = {"%06x" % reg: agree(b, reg) for reg in WRITABLE}
    bad = {k: v for k, v in bad.items() if v}
    print("unicast agreement:", "all 16 partitions match the broadcast" if not bad else bad)
    return 0 if not bad else 1


def write_checked(b: Bar0, reg: int, val: int) -> None:
    old = b.rd(reg)
    b.wr(reg, val)
    got = b.rd(reg)
    off = agree(b, reg)
    print("  %06x %08x -> %08x (read back %08x)%s" % (reg, old, val, got, "" if not off else "  UNICAST DIFFER %s" % off))
    if got != val or off:
        raise SystemExit("write to %06x did not take on every partition: stop (old %08x)" % (reg, old))


def cmd_set(b: Bar0, args: list, allow_tighten: bool, dry: bool) -> int:
    want = {}
    for a in args:
        n, _, v = a.partition("=")
        n = n.upper()
        if n not in FIELDS:
            raise SystemExit("unknown field %s (have %s)" % (n, ",".join(FIELDS)))
        if FIELDS[n][3]:
            raise SystemExit("%s is also in the DRAM mode registers; changing it here alone breaks reads: refused" % n)
        if n in NEVER:
            raise SystemExit("%s is the burst floor: refused" % n)
        want[n] = int(v, 0)
    cur = {reg: b.rd(reg) for reg in WRITABLE}
    new = dict(cur)
    for n, v in want.items():
        old = field(cur[FIELDS[n][0]], n)
        if v < old and not allow_tighten:
            raise SystemExit("%s %d -> %d tightens: refused (--allow-tighten)" % (n, old, v))
        new[FIELDS[n][0]] = put(new[FIELDS[n][0]], n, v)
        print("%s %d -> %d" % (n, old, v))
    for reg in WRITABLE:
        if new[reg] != cur[reg]:
            if dry:
                print("  (dry run) %06x %08x -> %08x" % (reg, cur[reg], new[reg]))
            else:
                write_checked(b, reg, new[reg])
    if not dry:
        print("GEN after:", " ".join("%06x=%08x" % (g, b.rd(g)) for g in GEN))
    return 0


def main(argv) -> int:
    if len(argv) < 2 or argv[0] not in ("dump", "save", "set", "load"):
        print(__doc__)
        return 2
    cmd, bdf, rest = argv[0], argv[1], argv[2:]
    flags = {a for a in rest if a.startswith("--")}
    rest = [a for a in rest if not a.startswith("--")]
    b = Bar0(bdf, write=cmd in ("set", "load") and "--dry-run" not in flags)
    if cmd == "dump":
        return cmd_dump(b)
    if cmd == "save":
        r = regs_of(b)
        with open(rest[0], "w") as fh:
            json.dump({"bdf": bdf, "time": time.strftime("%F %T"), "regs": {"%06x" % k: "%08x" % v for k, v in r.items()}},
                      fh, indent=1)
        print("saved %d registers to %s" % (len(r), rest[0]))
        return 0
    if cmd == "set":
        return cmd_set(b, rest, "--allow-tighten" in flags, "--dry-run" in flags)
    if cmd == "load":
        snap = json.load(open(rest[0]))
        if snap["bdf"] != bdf:
            raise SystemExit("snapshot is for %s, not %s" % (snap["bdf"], bdf))
        for reg in WRITABLE:
            v = int(snap["regs"]["%06x" % reg], 16)
            if b.rd(reg) != v:
                write_checked(b, reg, v)
        print("loaded %s" % rest[0])
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
