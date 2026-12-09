#!/usr/bin/env python3
"""pramin.py (2026-11-30, M5a draft 3; SCRIPT-SPEC-M5.md draft 4 §5): VRAM words of the V100 through the BAR0 PRAMIN window, only inside an
M5a window (the V100's RM down after `rmmod nvidia_drm`).

The window (nouveau, the same for GV100 = nv50_instmem: nvkm/subdev/instmem/nv50.c nv50_instobj_wr32_slow / rd32_slow and
nv50_instmem_set_bar0_window_addr): BAR0 0x001700 <- (VRAM address & ~0xFFFFF) >> 16, then the word is at BAR0 0x700000 + (address & 0xFFFFF).

  write   write pattern(a, salt) to every word of the test regions; nothing is read back here (a word read right after its write may
          come from the L2 and say nothing about the DRAM)
  evict   read one word every 128 bytes of the eviction region (64 MiB, about 10 x the GV100's 6 MiB L2 (the Volta whitepaper's value; not
          fetched), apart from the test regions): read only, so that a later `read` of the test regions comes from the DRAM.  Inferred, not
          sourced: that PRAMIN reads are given L2 lines like the written ones and push them out (the open RM evicts with an explicit L2
          operation instead, kmemsysSendL2InvalidateEvict).  An OK read shows the DRAM only under that inference; a DIFF shows a fault of
          the DRAM or of the way to it either way
  read    read every word of the test regions and compare it with pattern(a, salt)

Test regions: 3 x 4 KiB (1024 words each) at 8 GiB, 16 GiB and 24 GiB, each + 0x123000.  Eviction region: 4 GiB .. 4 GiB + 64 MiB.
pattern(a, salt) = 0x5A000000 | (((a >> 2) ^ (a >> 22) ^ 0xC3C3 ^ salt) & 0xFFFFFF): never 0xFFFFFFFF or 0xBAD..... (a bus error and a value
are told apart), and different for addresses 64 MiB apart (a window that drops its upper bits shows as DIFF).  salt = crc32("<boot_id>:<label>")
& 0xFFFFFF: each window of each boot writes other values, so a word left by an earlier window or boot does not pass for a write that never
arrived (write and read of one window use the same label).
Writes go only to 0x001700 and 0x700000..0x7FFFFF.  0x001700 is read first and written back at the end (also after a failure), then read.
Refuses (nothing written) unless: the V100 is bound to nvidia, information's Video BIOS is "??.??.??.??.??" (RM down) and nvidia_drm is
not loaded (the M5a window form R).
Every output line also goes to the progress file, flushed and fsynced line by line (a PRAMIN word that never returns stops the CPU on that
load; the last fsynced line is what is left).  Lines: `PRAMIN <label> <op> start ...`, `PRAMIN <label> <op> a=<hex> want=<hex>
got=<hex> DIFF|BUS` lines (read: the first 5 of each test region, 15 overall; evict: up to 16),
a read with DIFF words (BUS words are not counted) then adds, before the end line, `PRAMIN <label> read xor <x>=<n> ...` (the 8 most frequent
want ^ got values of the DIFF words, most frequent first, then `others=<n>` when there are more) and, one per test region,
`PRAMIN <label> read bytes r<i> inv=<b0>/<b1>/<b2>/<b3> part=<b0>/<b1>/<b2>/<b3>` (the DIFF words of the region whose want ^ got byte k is 0xFF /
neither 0 nor 0xFF),
`PRAMIN <label> <op> end words=<n> ok=<n> diff=<n> bus=<n> <seconds>s r0=<ok>/<diff>/<bus> r1=... r2=...`
(per test region; evict has r0 only), the window line, and the last line
PRAMIN_OK | PRAMIN_FAIL diff=<n> bus=<n> | PRAMIN_FAIL window | PRAMIN_REFUSED <why>.
rc 0 = all OK, 1 = a DIFF or BUS word (evict: a BUS word), 2 = refused (nothing written), 3 = 0x001700 did not take or keep its value.

usage (root): python3 -I -B pramin.py <label> write|evict|read --progress <file>
"""
import collections
import mmap
import os
import struct
import sys
import time
import zlib

BDF = "0000:23:00.0"
BOOT_ID = "/proc/sys/kernel/random/boot_id"
INFO = "/proc/driver/nvidia/gpus/%s/information" % BDF
DRIVER = "/sys/bus/pci/devices/%s/driver" % BDF
DRM_MODULE = "/sys/module/nvidia_drm"
RESOURCE0 = "/sys/bus/pci/devices/%s/resource0" % BDF
WINDOW_REG = 0x001700
PRAMIN = 0x700000
PRAMIN_END = 0x800000
PMC_BOOT_0 = 0x000000
GV100_BOOT_0 = 0x140000A1
RM_DOWN = "??.??.??.??.??"
GIB = 1 << 30
MIB = 1 << 20
TEST_REGIONS = ((8 * GIB + 0x123000, 4096), (16 * GIB + 0x123000, 4096), (24 * GIB + 0x123000, 4096))   # (start, bytes); one offset:
# a window that ignores address bits 33.. makes the three regions one place, and pattern() (a >> 22) then shows DIFF
EVICT_REGION = (4 * GIB, 64 * MIB)
EVICT_STRIDE = 128
DETAIL_MAX = 16                                                       # evict: the first 16 BUS words overall (as before)
DETAIL_REGION = 5                                                     # read: the first 5 DIFF / BUS words of each test region ...
DETAIL_READ_MAX = 15                                                  # ... and 15 words overall
XOR_TOP = 8                                                           # read xor line: the 8 most frequent want ^ got values, the rest as others=<n>


def pattern(a: int, salt: int = 0) -> int:
    return 0x5A000000 | (((a >> 2) ^ (a >> 22) ^ 0xC3C3 ^ salt) & 0xFFFFFF)


def salt_for(label: str, boot_id: str) -> int:
    return zlib.crc32(("%s:%s" % (boot_id.strip(), label)).encode()) & 0xFFFFFF


def bad(v: int) -> bool:
    return v == 0xFFFFFFFF or (v & 0xFFF00000) == 0xBAD00000


def test_words(regions=TEST_REGIONS):
    return [s + i for s, n in regions for i in range(0, n, 4)]


def test_words_r(regions=TEST_REGIONS):
    return [(s + i, r) for r, (s, n) in enumerate(regions) for i in range(0, n, 4)]


def evict_words(region=EVICT_REGION, stride=EVICT_STRIDE):
    s, n = region
    return list(range(s, s + n, stride))


def overlaps(regions, region) -> bool:
    s, n = region
    return any(a < s + n and s < a + m for a, m in regions)


class Bar:
    """BAR0 of the V100: mmap of resource0 (16 MiB covers 0x001700 and the PRAMIN window).  m can be any buffer (tests)."""

    def __init__(self, m=None):
        if m is None:
            fd = os.open(RESOURCE0, os.O_RDWR | os.O_SYNC)
            m = mmap.mmap(fd, 16 << 20, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE)
        self.m = m

    def rd(self, reg: int) -> int:
        return struct.unpack_from("<I", self.m, reg)[0]

    def wr(self, reg: int, val: int) -> None:
        if not (reg == WINDOW_REG or PRAMIN <= reg < PRAMIN_END):
            raise SystemExit("refusing to write %06x (only 0x001700 and the PRAMIN window)" % reg)
        if bad(self.rd(PMC_BOOT_0)):                                  # never write into a hung bus
            raise SystemExit("bus error before the write to %06x" % reg)
        struct.pack_into("<I", self.m, reg, val & 0xFFFFFFFF)


class Progress:
    """print + append to the progress file, flushed and fsynced per line."""

    def __init__(self, path, fsync=os.fsync):
        self.f = open(path, "a", encoding="utf-8")
        self.fsync = fsync

    def __call__(self, line: str) -> None:
        print(line, flush=True)
        self.f.write(line + "\n")
        self.f.flush()
        self.fsync(self.f.fileno())


def rm_down(info_path=INFO, driver_path=DRIVER, drm_path=DRM_MODULE, readlink=os.readlink) -> str:
    """'' when the V100 is in the M5a window form (bound to nvidia, RM down, nvidia_drm not loaded), else why not."""
    try:
        drv = os.path.basename(readlink(driver_path))
    except OSError:
        return "the V100 has no driver (unbound): not the M5a window form R"
    if drv != "nvidia":
        return "the V100's driver is %s, not nvidia" % drv
    if os.path.lexists(drm_path):
        return "nvidia_drm is loaded: not the M5a window form R"
    try:
        with open(info_path, encoding="utf-8", errors="replace") as f:
            for ln in f:
                if ln.startswith("Video BIOS:"):
                    v = ln.split(":", 1)[1].strip()
                    return "" if v == RM_DOWN else "the V100's RM is up (Video BIOS %s)" % v
    except OSError as e:
        return "information unreadable: %r" % e
    return "information has no Video BIOS line"


def run(bar: Bar, label: str, op: str, out=print, regions=TEST_REGIONS, evict=EVICT_REGION, clock=time.monotonic, salt: int = 0) -> int:
    if op not in ("write", "evict", "read"):
        out("PRAMIN_REFUSED unknown op %s" % op)
        return 2
    if overlaps(regions, evict):
        out("PRAMIN_REFUSED the eviction region overlaps a test region")
        return 2
    b0 = bar.rd(PMC_BOOT_0)
    if b0 != GV100_BOOT_0:
        out("PRAMIN_REFUSED PMC_BOOT_0 = %08x, not a GV100" % b0)
        return 2
    words = [(a, 0) for a in evict_words(evict)] if op == "evict" else test_words_r(regions)
    per = [[0, 0, 0] for _ in range(1 if op == "evict" else len(regions))]   # ok / diff / bus per test region (review d3 m-5)
    w0 = bar.rd(WINDOW_REG)
    t0 = clock()
    out("PRAMIN %s %s start %s words=%d window0=%08x salt=%06x" % (label, op, time.strftime("%T"), len(words), w0, salt))
    ok = diff = busn = shown = 0
    shown_r = [0] * len(per)                                           # detail lines shown per test region (read)
    xors = collections.Counter()                                       # read: want ^ got of the DIFF words -> count
    inv = [[0] * 4 for _ in per]                                       # read: per region, per byte k: DIFF words whose xor byte k is 0xFF
    part = [[0] * 4 for _ in per]                                      # ... and those whose xor byte k is neither 0 nor 0xFF
    rc_window = 0
    cur = None
    try:
        for a, ri in words:
            want_w = (a & ~0xFFFFF) >> 16
            if cur != want_w:
                bar.wr(WINDOW_REG, want_w)
                got_w = bar.rd(WINDOW_REG)
                if got_w != want_w:
                    out("PRAMIN %s window a=%09x want=%08x got=%08x" % (label, a, want_w, got_w))
                    rc_window = 3
                    break
                cur = want_w
            off = PRAMIN + (a & 0xFFFFF)
            if op == "write":
                bar.wr(off, pattern(a, salt))
                ok += 1
                per[ri][0] += 1
                continue
            got = bar.rd(off)
            if bad(got):
                word = "BUS"
            elif op == "evict" or got == pattern(a, salt):
                word = "OK"
            else:
                word = "DIFF"
            ok += word == "OK"
            busn += word == "BUS"
            diff += word == "DIFF"
            per[ri][("OK", "DIFF", "BUS").index(word)] += 1
            if op == "read" and word == "DIFF":
                x = pattern(a, salt) ^ got
                xors[x] += 1
                for k in range(4):
                    byte = (x >> (8 * k)) & 0xFF
                    inv[ri][k] += byte == 0xFF
                    part[ri][k] += byte not in (0, 0xFF)
            if word != "OK" and (shown < DETAIL_MAX if op == "evict" else shown < DETAIL_READ_MAX and shown_r[ri] < DETAIL_REGION):
                shown += 1
                shown_r[ri] += 1
                out("PRAMIN %s %s a=%09x want=%08x got=%08x %s" % (label, op, a, pattern(a, salt) if op == "read" else 0, got, word))
    finally:
        bar.wr(WINDOW_REG, w0)                                         # the window first: an output error below must not leave 0x001700 moved
        back = bar.rd(WINDOW_REG)
        if xors:                                                       # a read with DIFF words (BUS words are not counted): which bits flipped, in which bytes
            top = sorted(xors.items(), key=lambda kv: (-kv[1], kv[0]))
            rest = sum(n for _, n in top[XOR_TOP:])
            out("PRAMIN %s read xor %s%s" % (label, " ".join("%08x=%d" % kv for kv in top[:XOR_TOP]), " others=%d" % rest if rest else ""))
            for i in range(len(per)):
                out("PRAMIN %s read bytes r%d inv=%s part=%s" % (label, i, "/".join(map(str, inv[i])), "/".join(map(str, part[i]))))
        out("PRAMIN %s %s end words=%d ok=%d diff=%d bus=%d %.3fs %s" % (
            label, op, len(words), ok, diff, busn, clock() - t0, " ".join("r%d=%d/%d/%d" % (i, c[0], c[1], c[2]) for i, c in enumerate(per))))
        out("PRAMIN %s window written back %08x read %08x" % (label, w0, back))
        if back != w0:
            rc_window = 3
    if rc_window:
        out("PRAMIN_FAIL window")
        return 3
    if diff or busn:
        out("PRAMIN_FAIL diff=%d bus=%d" % (diff, busn))
        return 1
    out("PRAMIN_OK")
    return 0


def main(argv) -> int:
    if len(argv) != 5 or argv[2] not in ("write", "evict", "read") or argv[3] != "--progress" \
            or not argv[1].replace("-", "").replace("_", "").isalnum():
        print(__doc__.strip().splitlines()[-1], file=sys.stderr)
        return 2
    out = Progress(argv[4])
    why = rm_down()
    if why:
        out("PRAMIN_REFUSED %s (nothing written)" % why)
        return 2
    try:
        with open(BOOT_ID, encoding="utf-8") as f:
            boot = f.read().strip()
    except OSError as e:
        out("PRAMIN_REFUSED boot_id unreadable: %r (nothing written)" % e)
        return 2
    return run(Bar(), argv[1], argv[2], out, salt=salt_for(argv[1], boot))


if __name__ == "__main__":
    sys.exit(main(sys.argv))
