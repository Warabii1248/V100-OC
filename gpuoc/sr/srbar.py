#!/usr/bin/env python3
"""srbar.py - the small BAR0 / config-space helper of sr.sh (the S-R procedure).  Run as `python3 -I -B srbar.py <cmd> ...` (root, on the sub PC).

Write guard: the only BAR0 write this tool can make is 0x0015B4 <- 0x00015202 (NV_PBUS_SW_SCRATCH(109), the register the V100 VBIOS devinit copies into
the HBM PLL coefficient 0x98BC98 when it is not 0).  Any other register or value is refused (exit 13) before anything is written.
Read guard: only the words in READ_ALLOW can be read, and 0x98BC98, 0x988000..0x98BFFF (the multicast PLL window: a read hangs the PRI ring) and 0x101000
are refused even before that list is looked at.
The only config-space write is the Memory Space Enable bit (bit 1) of COMMAND (offset 4), and only to set it.
Nothing here touches the InfoROM, the VBIOS, the flash or ECC.

The Bar0 class is the one of hbmtiming.py (lines 50-72: resource0 mmap, PMC_BOOT_0 check, 0xFFFFFFFF / 0xBADxxxxx = bus error, rd(0) around a write),
with an injectable backend so that `selftest` can run it against a fake BAR0.

  srbar.py cfg <bdf>                  PCI vendor / device / command from the config file (no BAR0)
  srbar.py memen <bdf>                set COMMAND bit 1 (memory decode) if clear, read back
  srbar.py read15b4 <bdf>             PMC_BOOT_0 and 0x15B4 (read only; for a running card)
  srbar.py pre <bdf>                  PMC_BOOT_0, 0x15B4, PMC_ENABLE (0x200), 0x2240C (the last two are soft: logged, never fatal)
  srbar.py write15b4 <bdf> <value>    0x15B4 <- value (only 0x00015202), read back; exit 12 when the readback differs
  srbar.py ninewords <bdf>            the 72 PHY words (9 words x the even partitions), read only; prints the mean
  srbar.py selftest                   the guard checks against a fake BAR0
Exit: 0 ok, 2 usage, 11 bus error / not a GV100, 12 not writable (readback differs), 13 refused by the guard.
"""
import os
import struct
import sys
import tempfile

BOOT0 = 0x140000A1
SCRATCH = 0x0015B4
PMC_ENABLE = 0x000200
DEVINIT_FLAG = 0x02240C
ALLOWED_WRITES = {SCRATCH: frozenset([0x00015202])}        # the only (register, value) pair that can be written
BLOCKED_READ = ((0x98BC98, 0x98BC9C), (0x988000, 0x98C000), (0x101000, 0x101004))
UNI_BASE, UNI_STRIDE, NFBPA = 0x900000, 0x4000, 16
BCAST = 0x9A0000
PW_BCAST = (0x9A1144, 0x9A1148, 0x9A114C, 0x9A1150, 0x9A1154, 0x9A12C4, 0x9A12C8, 0x9A12CC, 0x9A12D0)
PW72 = tuple(UNI_BASE + i * UNI_STRIDE + (r - BCAST) for i in range(0, NFBPA, 2) for r in PW_BCAST)    # stage2.py PW_ROWS_ADDR
READ_ALLOW = frozenset((0, SCRATCH, PMC_ENABLE, DEVINIT_FLAG) + PW72)
MEM_BIT = 0x0002
PW_SPLIT = 0xD8        # between the PG500-like words (0xB0..0xCF) and the 877.5 MHz words (0xE0..0x102)

EXIT_OK, EXIT_USAGE, EXIT_BUS, EXIT_NOTWRITABLE, EXIT_REFUSED = 0, 2, 11, 12, 13


class Refused(Exception):
    pass


class BusError(Exception):
    pass


def check_read(reg: int) -> None:
    for lo, hi in BLOCKED_READ:
        if lo <= reg < hi:
            raise Refused("read of %06x refused (blocked range %06x..%06x)" % (reg, lo, hi - 1))
    if reg not in READ_ALLOW:
        raise Refused("read of %06x refused: not in the sr table" % reg)


def check_write(reg: int, val: int) -> None:
    if reg not in ALLOWED_WRITES:
        raise Refused("write %06x <- %08x refused: only 0x%06x can be written" % (reg, val, SCRATCH))
    if val not in ALLOWED_WRITES[reg]:
        raise Refused("write %06x <- %08x refused: only %s" % (reg, val, " ".join("0x%08x" % v for v in sorted(ALLOWED_WRITES[reg]))))


class MmapBackend:
    def __init__(self, bdf: str, write: bool):
        import mmap
        self.fd = os.open("/sys/bus/pci/devices/%s/resource0" % bdf, (os.O_RDWR if write else os.O_RDONLY) | getattr(os, "O_SYNC", 0))
        prot = mmap.PROT_READ | (mmap.PROT_WRITE if write else 0)
        self.m = mmap.mmap(self.fd, 16 << 20, mmap.MAP_SHARED, prot)

    def rd32(self, reg: int) -> int:
        return struct.unpack_from("<I", self.m, reg)[0]

    def wr32(self, reg: int, val: int) -> None:
        struct.pack_into("<I", self.m, reg, val)


class Bar0:
    def __init__(self, bdf: str, write: bool, backend=None):
        self.write_ok = write
        self.b = backend if backend is not None else MmapBackend(bdf, write)
        boot0 = self.b.rd32(0)
        if boot0 != BOOT0:
            raise BusError("PMC_BOOT_0 = %08x, not a GV100 (%08x): refusing" % (boot0, BOOT0))

    def rd_raw(self, reg: int) -> int:
        check_read(reg)
        return self.b.rd32(reg)

    def rd(self, reg: int) -> int:
        v = self.rd_raw(reg)
        if v == 0xFFFFFFFF or v & 0xFFF00000 == 0xBAD00000:
            raise BusError("bus error reading %06x: %08x" % (reg, v))
        return v

    def rd_soft(self, reg: int) -> str:
        """The word as 8 hex digits, or 'ERR(<raw>)' when it looks like a bus error (logged, never fatal)."""
        v = self.rd_raw(reg)
        return "ERR(%08x)" % v if v == 0xFFFFFFFF or v & 0xFFF00000 == 0xBAD00000 else "%08x" % v

    def wr(self, reg: int, val: int) -> None:
        check_write(reg, val)                       # first: a refused write never reaches the backend
        if not self.write_ok:
            raise Refused("write %06x refused: opened read-only" % reg)
        self.rd(0)                                  # never write into a hung bus
        self.b.wr32(reg, val)
        self.rd(0)


# ---------------------------------------------------------------------------------------------- config space (COMMAND memory enable only)
def cfg_open(bdf: str, mode: str):
    return open("/sys/bus/pci/devices/%s/config" % bdf, mode, buffering=0)


def cfg_read(fh, off: int, n: int) -> int:
    fh.seek(off)
    return int.from_bytes(fh.read(n), "little")


def cfg_set_mem(fh) -> tuple:
    """(command before, command after): sets bit 1 of COMMAND (offset 4) if it is clear; the other bits are written back as they were."""
    before = cfg_read(fh, 4, 2)
    if before & MEM_BIT:
        return before, before
    new = before | MEM_BIT
    if new ^ before != MEM_BIT:
        raise Refused("config write refused: more than the memory bit changes")
    fh.seek(4)
    fh.write(new.to_bytes(2, "little"))
    return before, cfg_read(fh, 4, 2)


# ---------------------------------------------------------------------------------------------- commands
def cmd_cfg(bdf, cfg_factory=cfg_open):
    with cfg_factory(bdf, "rb") as fh:
        ven, dev, cmd = cfg_read(fh, 0, 2), cfg_read(fh, 2, 2), cfg_read(fh, 4, 2)
    print("SRBAR_CFG vendor=%04x device=%04x command=%04x" % (ven, dev, cmd))
    if ven in (0xFFFF, 0):
        raise BusError("config space unreadable: vendor %04x" % ven)


def cmd_memen(bdf, cfg_factory=cfg_open):
    with cfg_factory(bdf, "r+b") as fh:
        before, after = cfg_set_mem(fh)
    print("SRBAR_MEMEN command_before=%04x command_after=%04x" % (before, after))
    if not after & MEM_BIT:
        raise BusError("COMMAND memory bit did not stick")


def cmd_read15b4(bdf, backend=None):
    b = Bar0(bdf, False, backend)
    print("SRBAR_S15B4 boot0=%08x s15b4=%08x" % (b.rd(0), b.rd(SCRATCH)))


def cmd_pre(bdf, backend=None):
    b = Bar0(bdf, False, backend)
    boot0, s = b.rd(0), b.rd(SCRATCH)
    print("SRBAR_PRE boot0=%08x s15b4=%08x pmc_enable=%s f2240c=%s" % (boot0, s, b.rd_soft(PMC_ENABLE), b.rd_soft(DEVINIT_FLAG)))


def cmd_write15b4(bdf, value, backend=None):
    b = Bar0(bdf, True, backend)
    before = b.rd(SCRATCH)
    b.wr(SCRATCH, value)
    after = b.rd(SCRATCH)
    print("SRBAR_W15B4 before=%08x wrote=%08x readback=%08x" % (before, value, after))
    if after != value:
        raise NotWritable("0x15B4 reads back %08x after writing %08x (not writable, or cleared at once)" % (after, value))


def cmd_ninewords(bdf, backend=None):
    b = Bar0(bdf, False, backend)
    words = [b.rd(a) for a in PW72]
    mean = sum(words) / len(words)
    print("SRBAR_NINE n=%d mean=%.1f mean_hex=0x%X min=0x%X max=0x%X class=%s" % (
        len(words), mean, int(round(mean)), min(words), max(words), "low(pg500-like)" if mean < PW_SPLIT else "high(877.5-like)"))
    print("SRBAR_NINE_WORDS " + " ".join("%x" % w for w in words))


class NotWritable(Exception):
    pass


def main(argv, backend=None, cfg_factory=cfg_open) -> int:
    try:
        cmd = argv[0]
        if cmd == "cfg":
            cmd_cfg(argv[1], cfg_factory)
        elif cmd == "memen":
            cmd_memen(argv[1], cfg_factory)
        elif cmd == "read15b4":
            cmd_read15b4(argv[1], backend)
        elif cmd == "pre":
            cmd_pre(argv[1], backend)
        elif cmd == "write15b4":
            cmd_write15b4(argv[1], int(argv[2], 0), backend)
        elif cmd == "ninewords":
            cmd_ninewords(argv[1], backend)
        else:
            raise IndexError
    except (IndexError, ValueError):
        print("usage: srbar.py cfg|memen|read15b4|pre|ninewords <bdf> | write15b4 <bdf> <value> | selftest", file=sys.stderr)
        return EXIT_USAGE
    except Refused as e:
        print("SRBAR_REFUSED %s" % e)
        return EXIT_REFUSED
    except NotWritable as e:
        print("SRBAR_NOTWRITABLE %s" % e)
        return EXIT_NOTWRITABLE
    except (BusError, OSError) as e:
        print("SRBAR_BUSERROR %s" % e)
        return EXIT_BUS
    return EXIT_OK


# ---------------------------------------------------------------------------------------------- selftest (fake BAR0)
class FakeBackend:
    """A fake BAR0: a dict of words; every read and write is recorded.  writable=False drops writes (a register behind a PLM)."""

    def __init__(self, regs=None, writable=True):
        self.r = {0: BOOT0, SCRATCH: 0, PMC_ENABLE: 0x40000020, DEVINIT_FLAG: 0}
        for i, a in enumerate(PW72):
            self.r[a] = 0xB0 + (i % 16)
        self.r.update(regs or {})
        self.reads, self.writes, self.writable = [], [], writable

    def rd32(self, reg):
        self.reads.append(reg)
        return self.r.get(reg, 0xBAD00000)

    def wr32(self, reg, val):
        self.writes.append((reg, val))
        if self.writable:
            self.r[reg] = val


def selftest() -> int:
    fails, total = [], [0]

    def check(name, ok):
        total[0] += 1
        print("%s %s" % ("ok  " if ok else "FAIL", name))
        if not ok:
            fails.append(name)

    def quiet(fn, *a, **kw):
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = fn(*a, **kw)
        return rc, buf.getvalue()

    # 1. writes: only 0x15B4 <- 0x00015202
    for reg in (0x0, 0x200, 0x15B0, 0x15B8, 0x98BC98, 0x988000, 0x9A0300, 0x101000, 0x2240C, 0xFFFFC):
        fb = FakeBackend()
        b = Bar0("fake", True, fb)
        try:
            b.wr(reg, 0x00015202)
            ok = False
        except Refused:
            ok = True
        check("write %06x <- 00015202 refused, no backend write" % reg, ok and fb.writes == [])
    for val in (0, 0x00014102, 0x00015203, 0x00005202, 0x00015201, 0xFFFFFFFF, 0x00025202):
        fb = FakeBackend()
        b = Bar0("fake", True, fb)
        try:
            b.wr(SCRATCH, val)
            ok = False
        except Refused:
            ok = True
        check("write 0015b4 <- %08x refused, no backend write" % val, ok and fb.writes == [])
    fb = FakeBackend()
    b = Bar0("fake", True, fb)
    b.wr(SCRATCH, 0x00015202)
    check("write 0015b4 <- 00015202 passes: exactly one backend write, to 0x15B4", fb.writes == [(SCRATCH, 0x00015202)] and fb.r[SCRATCH] == 0x00015202)
    fb = FakeBackend()
    try:
        Bar0("fake", False, fb).wr(SCRATCH, 0x00015202)
        ok = False
    except Refused:
        ok = True
    check("a read-only Bar0 refuses even the allowed write", ok and fb.writes == [])

    # 2. reads: the blocked words and everything outside the list
    for reg in (0x98BC98, 0x988000, 0x98BC9C, 0x98BFFC, 0x989000, 0x101000):
        fb = FakeBackend({reg: 0x1234})
        b = Bar0("fake", False, fb)
        n = len(fb.reads)
        try:
            b.rd(reg)
            ok = False
        except Refused:
            ok = True
        check("read %06x refused, never reaches the backend" % reg, ok and len(fb.reads) == n)
    for reg in (0x9A0300, 0x101004, 0x98C000, 0x1584, 0x10A100):
        fb = FakeBackend({reg: 0x1234})
        b = Bar0("fake", False, fb)
        try:
            b.rd(reg)
            ok = False
        except Refused:
            ok = True
        check("read %06x refused (not in the table)" % reg, ok)
    fb = FakeBackend()
    b = Bar0("fake", False, fb)
    check("the allowed reads work (PMC_BOOT_0, 0x15B4, 0x200, 0x2240C, the 72 words)",
          b.rd(0) == BOOT0 and b.rd(SCRATCH) == 0 and b.rd(PMC_ENABLE) == 0x40000020 and b.rd(DEVINIT_FLAG) == 0 and all(b.rd(a) for a in PW72) and len(PW72) == 72)
    check("the 72 words are the even partitions' (first 0x901144, last 0x9392D0), none inside the blocked ranges",
          PW72[0] == 0x901144 and PW72[-1] == 0x9392D0 and not any(lo <= a < hi for a in PW72 for lo, hi in BLOCKED_READ))

    # 3. bus errors
    try:
        Bar0("fake", False, FakeBackend({0: 0xFFFFFFFF}))
        ok = False
    except BusError:
        ok = True
    check("PMC_BOOT_0 = ffffffff refuses to open", ok)
    try:
        Bar0("fake", False, FakeBackend({0: 0x140000A2}))
        ok = False
    except BusError:
        ok = True
    check("PMC_BOOT_0 of another chip refuses to open", ok)
    try:
        Bar0("fake", False, FakeBackend({SCRATCH: 0xBADF3000})).rd(SCRATCH)
        ok = False
    except BusError:
        ok = True
    check("0x15B4 = badf3000 is a bus error", ok)
    rc, out = quiet(cmd_pre_ret, FakeBackend({PMC_ENABLE: 0xBADF3000}))
    check("pre: a bus error in the soft words (0x200) is logged, not fatal", rc == 0 and "pmc_enable=ERR(badf3000)" in out)

    # 4. the commands through main()
    fb = FakeBackend()
    rc, out = quiet(main, ["write15b4", "x", "0x00015202"], fb)
    check("main write15b4 0x00015202: rc 0, readback line", rc == 0 and "SRBAR_W15B4 before=00000000 wrote=00015202 readback=00015202" in out and fb.writes == [(SCRATCH, 0x15202)])
    for v in ("0x00014102", "0", "0xffffffff"):
        fb = FakeBackend()
        rc, out = quiet(main, ["write15b4", "x", v], fb)
        check("main write15b4 %s: rc 13 (refused), no backend write" % v, rc == EXIT_REFUSED and fb.writes == [] and "SRBAR_REFUSED" in out)
    fb = FakeBackend(writable=False)
    rc, out = quiet(main, ["write15b4", "x", "0x00015202"], fb)
    check("main write15b4 on a register that drops the write: rc 12 (not writable)", rc == EXIT_NOTWRITABLE and "SRBAR_NOTWRITABLE" in out)
    rc, out = quiet(main, ["write15b4", "x"], FakeBackend())
    check("main write15b4 without a value: rc 2 (usage)", rc == EXIT_USAGE)
    fb = FakeBackend({0: 0})
    rc, out = quiet(main, ["read15b4", "x"], fb)
    check("main read15b4 on a dead bus: rc 11", rc == EXIT_BUS and fb.writes == [])
    fb = FakeBackend()
    rc, out = quiet(main, ["ninewords", "x"], fb)
    check("main ninewords: rc 0, 72 words, mean 183.1 -> low(pg500-like), no write", rc == 0 and "n=72 mean=183.1" in out and "low(pg500-like)" in out and fb.writes == [])
    fb = FakeBackend({a: 0xF0 for a in PW72})
    rc, out = quiet(main, ["ninewords", "x"], fb)
    check("main ninewords with 0xF0 words: high(877.5-like)", rc == 0 and "high(877.5-like)" in out)
    for cmd in ("read15b4", "pre", "ninewords"):
        fb = FakeBackend()
        quiet(main, [cmd, "x"], fb)
        check("main %s: only allowed words read, none blocked, no write" % cmd,
              fb.writes == [] and all(r in READ_ALLOW for r in fb.reads) and not any(lo <= r < hi for r in fb.reads for lo, hi in BLOCKED_READ))

    # 5. config space: only the memory bit, only set
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "config")

        def mk(cmdval):
            with open(path, "wb") as f:
                f.write(bytes([0xDE, 0x10, 0xB6, 0x1D]) + cmdval.to_bytes(2, "little") + bytes(58))

        def fac(bdf, mode):
            return open(path, mode, buffering=0)

        mk(0x0004)
        rc, out = quiet(main, ["memen", "x"], None, fac)
        check("memen: COMMAND 0004 -> 0006 (only bit 1 set)", rc == 0 and "command_before=0004 command_after=0006" in out and open(path, "rb").read()[4:6] == b"\x06\x00")
        mk(0x0007)
        rc, out = quiet(main, ["memen", "x"], None, fac)
        check("memen: already set -> no write, rc 0", rc == 0 and "command_before=0007 command_after=0007" in out)
        mk(0x0006)
        rc, out = quiet(main, ["cfg", "x"], None, fac)
        check("cfg: vendor 10de device 1db6", rc == 0 and "vendor=10de device=1db6 command=0006" in out)
        with open(path, "wb") as f:
            f.write(b"\xff" * 64)
        rc, out = quiet(main, ["cfg", "x"], None, fac)
        check("cfg: vendor ffff -> rc 11", rc == EXIT_BUS)
    print("SRBAR_SELFTEST checks=%d fails=%d" % (total[0], len(fails)))
    return 1 if fails else 0


def cmd_pre_ret(backend):
    return main(["pre", "x"], backend)


if __name__ == "__main__":
    if sys.argv[1:2] == ["selftest"]:
        sys.exit(selftest())
    sys.exit(main(sys.argv[1:]))
