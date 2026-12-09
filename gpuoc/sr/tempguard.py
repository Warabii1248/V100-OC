#!/usr/bin/env python3
"""tempguard.py [limit] [hours]  v6 (2026-12-08 19:4x; root): tempguard.sh v4 as one resident Python process, the same decisions.

Why: v4 cost the CPU package +6.2 W at idle: every ~0.5 s it spawned nvidia-smi and about ten
small processes (date, awk, sort, sed, tail, env; about 1,600 per minute). The cost was the spawning, not the GPU queries
(spawning nvidia-smi every 0.5 s +1.4 W, one long-lived reader +0.2 W). v5 (one `nvidia-smi -lms 500` + bash) still cost +3.3 W.
v6 spawns nothing while it watches:
  - temperatures, SM clocks, ECC counts and the 750 Ti come from NVML (libnvidia-ml.so.1 by ctypes, as v100-phase and hostdeck do);
  - Xid lines come from /dev/kmsg, read by a thread that blocks until the kernel writes a line (v4: journalctl every 10 s); when /dev/kmsg
    cannot be read, or lost lines (EPIPE), v4's journalctl look is used;
  - the CSV rows are written in batches (every TG_CSV_SEC = 30 s), and at once while hot (VS >= TG_HOT), throttled, after a failed read,
    and before a trip.
Processes are still spawned for the rare acts: the clock lock (nvidia-smi -lgc / -rgc), the trip (hbm-raise, systemctl, compute apps),
the start checks.

The decisions are v4's, line by line (tempguard.sh v4). These lines are for the tuning (and the trial of o210), not the everyday limit.
  V = the hottest of both cards' GPU and HBM, VS = the median of the last 3 V.
  VS >= limit (83)                                                     -> trip why=limit
  VS >= TG_THROTTLE (80), or VS > AMB + TG_RISE (50), or >= TG_HOT (75) for TG_HOT_MAX_SEC/2, or a rise of >= 2 C within ~1 s at >= TG_HOT
                                                                       -> throttle: SM locked at TG_CAP_MHZ (900) on both cards,
     /run/v100-park.hold ("tempguard <pid>"), /run/tempguard.throttled.<pid>; re-lock when a card's SM reads > CAP+15 twice;
     VS >= TG_THROTTLE for 60 s more while the SM reads high -> trip why=throttle
  release after TG_RELEASE_SEC (60) s at VS <= TG_RELEASE (72) and <= AMB + RISE - 3 (not while the hot timer runs)
  VS >= TG_HOT for TG_HOT_MAX_SEC (3600) s, reset after TG_HOT_RESET_SEC (60) s below  -> trip why=hot
  VS > AMB + RISE for TG_ENV_SEC (300) s                                 -> trip why=env
  failed reads for (limit-2 - last good VS)/1.7 s (at most 20 s), or one at >= limit-2  -> trip why=read
     (a read is failed when NVML errors, when it has not answered in 0.5 s ("slow"; v4's budget) or when the previous read still runs
     ("stuck"; a call stuck in the driver cannot be killed, as v4's nvidia-smi in D state))
  any Xid line for the two cards                                         -> trip why=xid
  ECC on (/etc/gpuoc/ecc = Enabled): both cards 0,0,No at the start (else why=ecc-start), a change or 3 unreadable looks -> why=ecc
  Room reference AMB: the idle 750 Ti (25:00.0) 5..40 C, else SYSTIN - 10, else none (the room line off).
Trip: hbm-raise, SIGKILL / stop / mask --runtime the four llama units, /run/tempguard.tripped, for gpuoc-guard at once /var/lib/gpuoc/hold;
  60 s more of readings, then while compute apps stay on the cards (30 min at most) a record every 10 s.
Outside contract kept from v4 (gpuocboot.sh, gpuoccheck.sh, tempguard-stoppost.sh, gpuoc-guard-post.sh read it): the log
  ~/fbr-test/tempguard-<HHMMSS>.log whose first line is "tempguard start ... boot=<boot_id>", the CSV <log>.csv, /run/tempguard.tripped,
  /run/tempguard.throttled.<pid>, the park hold "tempguard <pid>", stdout lines TEMPGUARD_FAIL / TEMPGUARD_END, exit 2 on a refused
  start. A live guard = a pid whose cmdline has tempguard.sh or tempguard.py (tempguard-stoppost.sh is changed to the same rule).
Launch: as v4 (only inside tempguard.service or gpuoc-guard.service; hours 0 = no end, only as gpuoc-guard.service):
  ExecStart=/usr/bin/python3 -I /opt/gpuoc/sr/tempguard.py 83 0
Known differences from v4 (reviews 12-08 20:1x and 20:34; all on the safe side unless said):
  - the rise line: v6 does what the line says, a rise of >= 2 C against the reading of ~1 s before. v4 moved its reference (RT) once a
    second and skipped readings more than 1.1 s after it, so at its ~0.58 s period it compared every other reading with the one ~0.6 s
    before. v6 throttles earlier on a slower climb (only at >= TG_HOT); in the v4/v6 replay (v46fake, 9 cases) the same decisions, v6
    2.0 / 2.8 s earlier on the two rising cases (out3b).
  - VS (the median of the last 3 reads) spans ~1.0 s instead of v4's ~1.2 s: a short spike over two reads shows in VS sooner.
  - Xid: from /dev/kmsg, counted from its opening (just before T0) and acted on in the same round (v4: the journal from T0, up to ~20 s
    late). Lost kernel log lines (EPIPE): the journal is read back from 10 s before the last line read (at least 30 s), and again every
    10 s from the same start until a look works; a loss during such a look is read after it from before that look. If journald lost
    the same lines ("Missed N kernel messages"), neither v4 nor v6 sees them.
  - an ECC look not answered in 9 s counts as unreadable (3 in a row trip); v4 waited on an nvidia-smi stuck past its timeout.
  - a hung 750 Ti read is not stacked: while it runs, SYSTIN - 10 stands in (v4: nvidia-smi timeout 5, then the same fallback).
  - SIGTERM: the round under way is finished (it may throttle or trip); v4 ended at its next command.
  - NOT the safe side: an internal error ends the guard with why=error, exit 1 (no v4 counterpart). The stop post stops the llama
    units, but they are not masked and gpuoc is not put on hold (as a killed v4). The acts and writes in the loop, the trip and the end are guarded against that.
  - (inferred) an NVML call stuck in the driver (D state) stays in this process: after the END line the process may not exit, so the
    unit stays active and its stop post waits for systemd's stop timeout. v4's stuck nvidia-smi was a child; bash itself could end.
  - smaller: an Xid trip's text holds the kernel line (longer tripped / hold lines); hours "00" is "no end" in gpuoc-guard and refused
    elsewhere (v4 ended at once with why=time); CSV rows that could not be written are kept (2000 at most; v4 dropped them).
"""
import ctypes
import glob
import os
import re
import signal
import subprocess
import sys
import syslog
import threading
import time

VERSION = "v6"
NV_BUSES = ("00000000:23:00.0", "00000000:2D:00.0")     # V100, PG500: the CSV order (v_*, pg_*)
AMB_BUS = "00000000:25:00.0"                             # the idle 750 Ti
XID_RE = re.compile(r"NVRM: Xid \(PCI:0000:(23|2d):00", re.I)
GUARD_RE = re.compile(r"tempguard\.(sh|py)")
U4 = ["llama-server", "llama-server-fn", "llama-server-tp", "llama-server-pg"]
NVML_FI_DEV_MEMORY_TEMP = 82


def tod(t=None):
    t = time.time() if t is None else t
    return time.strftime("%H:%M:%S", time.localtime(t)) + ".%02d" % int((t % 1) * 100)


def bdiv(a, b):
    """bash's integer division (truncates toward zero)."""
    q = abs(a) // abs(b)
    return q if (a >= 0) == (b > 0) else -q


class NvmlError(Exception):
    pass


class _Value(ctypes.Union):
    _fields_ = [("d", ctypes.c_double), ("ui", ctypes.c_uint), ("ul", ctypes.c_ulong), ("ull", ctypes.c_ulonglong),
                ("sll", ctypes.c_longlong), ("si", ctypes.c_int), ("us", ctypes.c_ushort)]


class _FieldValue(ctypes.Structure):
    _fields_ = [("fieldId", ctypes.c_uint), ("scopeId", ctypes.c_uint), ("timestamp", ctypes.c_longlong),
                ("latencyUsec", ctypes.c_longlong), ("valueType", ctypes.c_int), ("nvmlReturn", ctypes.c_int), ("value", _Value)]


class Nvml:
    """The few NVML calls v4's nvidia-smi reads made. NVML is thread-safe; every call raises NvmlError on a non-zero return."""

    def __init__(self):
        self.lib = ctypes.CDLL("libnvidia-ml.so.1")
        r = self.lib.nvmlInit_v2()
        if r:
            raise NvmlError("nvmlInit_v2 returned %d" % r)
        self.h = {}
        self.hlock = threading.Lock()
        for b in NV_BUSES:                  # resolved here (review minor 3: no lock held over an NVML call later); the 750 Ti at its
            try:                            # first read (review r1 minor 1: the idle card must not hold up the two that are watched)
                self.handle(b)
            except NvmlError:
                pass                        # retried at the first read of that card

    def handle(self, bus):
        h = self.h.get(bus)
        if h is None:
            h = ctypes.c_void_p()
            r = self.lib.nvmlDeviceGetHandleByPciBusId_v2(bus.encode(), ctypes.byref(h))
            if r:
                raise NvmlError("handle %s: %d" % (bus, r))
            with self.hlock:
                h = self.h.setdefault(bus, h)
        return h

    def _u(self, name, h, *a):
        v = ctypes.c_uint()
        r = getattr(self.lib, name)(h, *a, ctypes.byref(v))
        if r:
            raise NvmlError("%s: %d" % (name, r))
        return v.value

    def gpu_temp(self, bus):
        return self._u("nvmlDeviceGetTemperature", self.handle(bus), 0)

    def hbm_temp(self, bus):
        fv = (_FieldValue * 1)()
        fv[0].fieldId = NVML_FI_DEV_MEMORY_TEMP
        r = self.lib.nvmlDeviceGetFieldValues(self.handle(bus), 1, fv)
        if r or fv[0].nvmlReturn:
            raise NvmlError("memory temperature %s: %d/%d" % (bus, r, fv[0].nvmlReturn))
        t = fv[0].valueType
        v = {0: fv[0].value.d, 1: fv[0].value.ui, 2: fv[0].value.ul, 3: fv[0].value.ull, 4: fv[0].value.sll,
             5: fv[0].value.si, 6: fv[0].value.us}.get(t)
        if v is None:
            raise NvmlError("memory temperature %s: value type %d" % (bus, t))
        return int(v)

    def sm_clock(self, bus):
        return self._u("nvmlDeviceGetClockInfo", self.handle(bus), 1)

    def ecc_row(self, bus):
        """-> 'bus,corrected,uncorrected,No|Yes' (v4's nvidia-smi row, the same text)."""
        h = self.handle(bus)
        out = []
        for kind in (0, 1):                     # corrected, uncorrected; volatile counter
            v = ctypes.c_ulonglong()
            r = self.lib.nvmlDeviceGetTotalEccErrors(h, kind, 0, ctypes.byref(v))
            if r:
                raise NvmlError("ecc %s: %d" % (bus, r))
            out.append(v.value)
        p = ctypes.c_int()
        r = self.lib.nvmlDeviceGetRetiredPagesPendingStatus(h, ctypes.byref(p))
        if r:
            raise NvmlError("pending %s: %d" % (bus, r))
        return "%s,%d,%d,%s" % (bus, out[0], out[1], "Yes" if p.value else "No")


class Job:
    """One call in its own thread. The main loop waits on it only as long as it chooses; a call stuck in the driver cannot be killed,
    so a job that does not end stays 'running' (v4's nvidia-smi in D state)."""

    def __init__(self, fn):
        self.t0 = time.monotonic()
        self.ev = threading.Event()
        self.res = self.err = None
        try:
            threading.Thread(target=self._run, args=(fn,), daemon=True).start()
        except RuntimeError as e:   # review r1 minor 3: no thread (no memory / too many) = a failed call, not the end of the guard
            self.err = e
            self.ev.set()

    def _run(self, fn):
        try:
            self.res = fn()
        except Exception as e:      # noqa: BLE001 - a failed read is a value here
            self.err = e
        finally:
            self.ev.set()

    def done(self):
        return self.ev.is_set()

    def wait(self, s):
        return self.ev.wait(s)

    def age(self):
        return time.monotonic() - self.t0


class KmsgXid:
    """Xid lines from /dev/kmsg, read by a thread that sleeps in read() until the kernel logs something (no wake-ups while quiet).
    Opened at the end of the buffer (lines from before the guard are not counted, as v4's looks start at its start)."""

    def __init__(self, path="/dev/kmsg"):
        self.fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        os.lseek(self.fd, 0, os.SEEK_END)
        os.set_blocking(self.fd, True)
        self.lock = threading.Lock()
        self.hits, self.lines, self.notes, self.alive, self.lost = 0, [], [], True, False
        self.last_ok = time.time()          # review r1 important 1: lines lost at an EPIPE are after the last read that worked
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        why = "ended"
        try:
            while True:
                try:
                    rec = os.read(self.fd, 8192)
                except BrokenPipeError:             # EPIPE: lines were overwritten before this read
                    with self.lock:
                        self.lost = True
                        self.notes.append("kernel log: lines lost before they were read (EPIPE); a journal look covers them")
                    continue
                if not rec:
                    continue
                self.last_ok = time.time()
                msg = rec.decode("utf-8", "replace").split(";", 1)[-1].split("\n", 1)[0]
                if XID_RE.search(msg):
                    with self.lock:
                        self.hits += 1
                        self.lines.append(msg.strip()[:200])
        except BaseException as e:      # noqa: BLE001 - review minor 5: whatever ends this thread, the main loop must know
            why = "%s: %s" % (type(e).__name__, e)
        finally:
            with self.lock:
                self.alive = False
                self.notes.append("kernel log read stopped (%s); Xid by journal looks every 10 s from now" % why)

    def take(self):
        """-> (hits, lines, notes, alive, lost) since the last take."""
        with self.lock:
            r = (self.hits, self.lines, self.notes, self.alive, self.lost)
            self.hits, self.lines, self.notes, self.lost = 0, [], [], False
            return r


class Guard:
    """Paths and the acts on the system are attributes / methods, so a test harness can point them at a scratch dir (tgfake.py)."""

    def __init__(self, argv, env):
        self.LIM = argv[1] if len(argv) > 1 else "83"
        self.HRS = argv[2] if len(argv) > 2 else "3"
        self.env = env
        self.H = "/opt/gpuoc"
        self.PH = "/run/v100-park.hold"
        self.TMD = "/run"
        self.TRIPPED = "/run/tempguard.tripped"
        self.GPUOCHOLD = "/var/lib/gpuoc/hold"
        self.HBM_RAISE = "/usr/local/sbin/hbm-raise"
        self.ECCFILE = "/etc/gpuoc/ecc"
        self.FANMODE = ("/run/v100-fan.mode", "/run/v100-fan2.mode")
        self.KMSG = "/dev/kmsg"
        self.U4 = list(U4)
        self.pid = os.getpid()
        self.sig = False
        self.nv = None
        self.kx = None
        self.logf = self.csvf = None
        self.csvbuf, self.csv_at, self.last_row = [], 0.0, ""

    # -- output ------------------------------------------------------------------------------------------------------------------------
    # review important 3: a failed write (disk full, I/O error) or a file someone else moved first does not end the guard (v4's echo >> /
    # mv -f fail and the script goes on)
    def log(self, s):
        try:
            if self.logf is None:
                self.logf = open(self.L, "a", buffering=1)
            self.logf.write("%s %s\n" % (tod(), s))
        except OSError:
            pass

    def sync_log(self):
        try:
            if self.logf is not None:
                self.logf.flush()
                os.fsync(self.logf.fileno())
        except OSError:
            pass

    def mvf(self, a, b):
        """mv -f: True when moved; a missing source or a failed move is not an error."""
        try:
            os.replace(a, b)
            return True
        except OSError:
            return False

    def wfile(self, path, text, mode="w", sync=False):
        try:
            with open(path, mode) as f:
                f.write(text)
                if sync:
                    f.flush()
                    os.fsync(f.fileno())
            return True
        except OSError as e:
            self.log("write %s failed: %s" % (path, e))
            return False

    def logger(self, prio, msg):
        syslog.syslog(prio, msg)

    def csv(self, row, now_flush=False):
        self.last_row = row
        self.csvbuf.append(row + "\n")
        if now_flush or time.monotonic() - self.csv_at >= self.CSVSEC:
            self.csv_flush()

    def csv_flush(self):
        if self.csvbuf:
            try:
                if self.csvf is None:
                    self.csvf = open(self.C, "a")
                self.csvf.write("".join(self.csvbuf))
                self.csvf.flush()
                self.csvbuf = []
            except OSError:
                self.csvbuf = self.csvbuf[-2000:]   # kept for the next try, bounded
        self.csv_at = time.monotonic()

    # -- the system ---------------------------------------------------------------------------------------------------------------------
    def in_unit(self, pat):
        try:
            return re.search(pat, open("/proc/self/cgroup").read(), re.M) is not None
        except OSError:
            return False

    def unit_checks(self):
        """-> None, or the TEMPGUARD_FAIL text."""
        if not self.in_unit(r"/(tempguard|gpuoc-guard)\.service$"):
            return "not run as tempguard.service or gpuoc-guard.service (see the header)"
        if self.HRSi == 0 and not self.in_unit(r"/gpuoc-guard\.service$"):     # review minor 1: "00" is 0 too
            return "hours 0 (no end) only as gpuoc-guard.service"
        return None

    def fan_check(self):
        if subprocess.run(["systemctl", "is-active", "-q", "v100-fan"]).returncode != 0:
            return "v100-fan not active"
        for f in self.FANMODE:
            if os.path.exists(f):
                return "%s exists (fans not on their curve)" % f
        return None

    def nvml_open(self):
        self.nv = Nvml()

    # review critical 1: NVML is started in a job (nvjob), never in the main thread, and every read waits for it inside its own job. An
    # nvmlInit that does not return makes the reads 'stuck' (-> trip why=read, as v4's nvidia-smi that does not return) and the start's
    # ECC looks unreadable (-> ecc-start, as v4's eccread under timeout 8); a failed start makes them 'missing' / unreadable.
    def need_nv(self):
        self.nvjob.ev.wait()
        if self.nvjob.err is not None or self.nv is None:
            raise NvmlError("NVML unavailable: %s" % self.nvjob.err)
        return self.nv

    def read_fn(self):
        """-> [(gpu C, hbm C, sm MHz), (...)] for NV_BUSES; raises when a card's temperatures cannot be read (v4: 'missing').
        An unreadable SM clock is 0, as in v4."""
        nv = self.need_nv()
        out = []
        for b in NV_BUSES:
            g, m = nv.gpu_temp(b), nv.hbm_temp(b)
            try:
                s = nv.sm_clock(b)
            except NvmlError:
                s = 0
            out.append((g, m, s))
        return out

    def eccread_fn(self):
        """-> both cards' rows on one line ('' when unreadable), sorted by bus as v4's."""
        try:
            nv = self.need_nv()
            return " ".join(sorted(nv.ecc_row(b) for b in NV_BUSES)) + " "
        except NvmlError:
            return ""

    def systin(self):
        for h in glob.glob("/sys/class/hwmon/hwmon*"):
            try:
                if open(h + "/name").read().strip() != "nct6797":
                    continue
                for f in glob.glob(h + "/temp*_label"):
                    if open(f).read().strip() == "SYSTIN":
                        return int(open(f[:-len("_label")] + "_input").read()) // 1000
            except (OSError, ValueError):
                continue
        return None

    def amb_fallback(self, a):
        s = self.systin()
        if s is not None:
            return "%d" % (s - 10), "systin-10(750ti:%s)" % (a if a is not None else "none")
        return "-", "none"

    def amb_set(self, na, ns2):
        """Take a room reading (C as text or '-', source) as v4 does, and say when the source changes."""
        ns2 = (ns2 or "").split("(", 1)[0]
        if ns2 != self.AMBSRC:
            self.log("room reference: %s by %s (was %s by %s)" % (na or "-", ns2 or "none",
                                                                  self.AMB if self.AMB is not None else "-", self.AMBSRC))
            if ns2 != "750ti":
                self.logger(syslog.LOG_WARNING, "room reference now %s (%s)" % (ns2 or "none", na or "-"))
        if re.fullmatch(r"[0-9]+", na or ""):
            self.AMB, self.AMB_i = na, int(na)
        else:
            self.AMB = None
        self.AMBSRC = ns2 or "none"

    def ambread_fn(self):
        """-> (C as text or '-', source) as v4's ambread (750 Ti 5..40 C, else SYSTIN - 10, else none)."""
        try:
            a = self.need_nv().gpu_temp(AMB_BUS)
        except NvmlError:
            a = None
        if a is not None and 5 <= a <= 40:
            return "%d" % a, "750ti"
        return self.amb_fallback(a)

    def xid_open(self):
        """-> None when the kernel log can be watched, else the TEMPGUARD_FAIL text. v4's check is kept in every case (review minor 6:
        the journal is the way back when /dev/kmsg fails or loses lines): the kernel journal must answer in 5 s."""
        try:
            r = subprocess.run(["timeout", "-k", "1", "5", "journalctl", "-k", "-q", "--no-pager", "-n", "1"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            return "kernel journal unreadable"
        if r.returncode != 0:
            return "kernel journal unreadable"
        try:
            self.kx = KmsgXid(self.KMSG)
        except (OSError, RuntimeError) as e:    # r2 check: no thread for the reader = the journal looks, not a traceback
            self.kx = None
            self.kx_note = "kernel log %s unreadable (%s); Xid by journal looks every 10 s" % (self.KMSG, e)
        return None

    def xidnew_fn(self, since):
        """v4's look: Xid lines for the two cards since epoch since -> count as text, or 'x' when the journal cannot be read."""
        try:
            r = subprocess.run(["timeout", "-k", "1", "5", "journalctl", "-k", "-q", "--no-pager", "--since", "@%d" % since],
                               capture_output=True, text=True, errors="replace")
        except OSError:
            return "x"
        if r.returncode != 0:
            return "x"
        return "%d" % sum(1 for l in r.stdout.splitlines() if XID_RE.search(l))

    def lockall(self, arg):
        """arg = ['-lgc', 'CAP,CAP'] or ['-rgc'] on both cards in parallel (4 s each at most); True only when both worked."""
        ps, ok = [], True
        for b in NV_BUSES:
            try:
                f = open("%s.lock.%s" % (self.L, b[9:11]), "w")
            except OSError:
                f = subprocess.DEVNULL
            try:
                ps.append((subprocess.Popen(["timeout", "-k", "1", "4", "nvidia-smi", "-i", b] + arg, stdout=f, stderr=subprocess.STDOUT), f))
            except OSError as e:            # review important 3: a failed fork is a failed lock, not the end of the guard
                ok = False
                self.log("clock %s on %s: cannot start nvidia-smi: %s" % (" ".join(arg), b, e))
                if f is not subprocess.DEVNULL:
                    f.close()
        for p, f in ps:
            ok = (p.wait() == 0) and ok
            if f is not subprocess.DEVNULL:
                f.close()
        if not ok:
            txt = ""
            for b in NV_BUSES:
                try:
                    txt += open("%s.lock.%s" % (self.L, b[9:11])).read()
                except OSError:
                    pass
            self.log("clock %s failed: %s" % (" ".join(arg), txt.replace("\n", " ")[:300]))
        return ok

    def hbm_raise(self):
        subprocess.run(["timeout", "2", self.HBM_RAISE], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def kill_units(self):
        """v4's three commands, each on its own (review r1 minor 2: a failed fork for one does not skip the next)."""
        for a, out, err in ((["systemctl", "mask", "--runtime"], subprocess.DEVNULL, subprocess.DEVNULL),
                            (["systemctl", "kill", "-s", "KILL"], None, subprocess.DEVNULL), (["systemctl", "stop"], None, None)):
            try:
                subprocess.run(a + self.U4, stdout=out, stderr=err)
            except OSError as e:
                self.log("trip: %s could not start: %s" % (" ".join(a[:2]), e))

    def apps_count(self):
        try:
            r = subprocess.run(["timeout", "-k", "1", "10", "nvidia-smi", "--id=%s" % ",".join(NV_BUSES), "--query-compute-apps=pid",
                                "--format=csv,noheader"], capture_output=True, text=True)
        except OSError:
            return 0
        return sum(1 for l in r.stdout.splitlines() if re.search(r"[0-9]", l))

    def apps_list(self):
        try:
            r = subprocess.run(["timeout", "-k", "1", "10", "nvidia-smi", "--id=%s" % ",".join(NV_BUSES),
                                "--query-compute-apps=pid,process_name,used_memory", "--format=csv,noheader,nounits"],
                               capture_output=True, text=True)
        except OSError:
            return ""
        return " ".join(l.replace(" ", "") for l in r.stdout.splitlines() if l.strip())

    def masked_notes(self):
        for u in self.U4:
            try:
                r = subprocess.run(["systemctl", "is-enabled", u], capture_output=True, text=True)
            except OSError as e:            # review r1 minor 3: only the note is lost
                self.log("note: systemctl is-enabled %s could not start: %s" % (u, e))
                continue
            if r.stdout.strip() == "masked-runtime":
                self.log("note: %s is masked-runtime (a previous trip)" % u)

    def boot_id(self):
        try:
            return open("/proc/sys/kernel/random/boot_id").read().strip()
        except OSError:
            return "?"

    # -- guards and markers (v4's isguard / otherthrottled / ownph / cleanup_marker) ------------------------------------------------------
    def isguard(self, pid):
        if not pid or pid == str(self.pid) or not pid.isdigit():
            return False
        try:
            os.kill(int(pid), 0)
            cmd = open("/proc/%s/cmdline" % pid, "rb").read().replace(b"\0", b" ").decode("utf-8", "replace")
        except (OSError, ValueError):
            return False
        return GUARD_RE.search(cmd) is not None

    def markers(self):
        return sorted(glob.glob(os.path.join(self.TMD, "tempguard.throttled.*")))

    def otherthrottled(self):
        for f in self.markers():
            if f == self.TM:
                continue
            if self.isguard(f.rsplit(".", 1)[1]):
                return True
        return False

    def ownph(self):
        try:
            return open(self.PH).read().rstrip("\n") == "tempguard %d" % self.pid
        except OSError:
            return False

    def cleanup_marker(self):
        n = 0
        for f in self.markers():
            if f.endswith(".old"):
                continue
            op = f.rsplit(".", 1)[1]
            if self.isguard(op):
                continue
            n += 1
            try:
                txt = open(f).read().rstrip("\n")
            except OSError:
                txt = ""
            self.log("note: %s of a former guard (pid %s): %s" % (f, op, txt))
            self.mvf(f, f + ".old")
        if n > 0:
            if self.otherthrottled():
                self.log("note: a live guard is throttled, no -rgc after %d former marker(s)" % n)
            elif self.lockall(["-rgc"]):
                self.log("note: clocks reset after %d former marker(s)" % n)
        try:
            ph = open(self.PH).read().rstrip("\n")
        except OSError:
            ph = ""
        if ph.startswith("tempguard "):
            op = ph.split(" ")[1] if len(ph.split(" ")) > 1 else ""
            if not self.isguard(op):
                self.mvf(self.PH, self.PH + ".stale")
                self.log("note: park hold of a gone guard %s moved away" % op)

    # -- throttle -------------------------------------------------------------------------------------------------------------------------
    def throttle(self, why):
        self.TON, self.RLS, self.SMBAD = 1, None, 0
        if not os.path.exists(self.PH):
            self.wfile(self.PH, "tempguard %d\n" % self.pid)
        self.wfile(self.TM, "%d %s %s (SM before %s/%s MHz)\n" % (self.pid, time.strftime("%H:%M:%S"), why, self.SMV, self.SMP))
        self.THS, self.RLKT, self.RLKSAID = None, 0, False
        self.TN += 1
        if self.lockall(["-lgc", "%d,%d" % (self.CAP, self.CAP)]):
            self.log("THROTTLE on (%s): SM locked at %d MHz on both cards" % (why, self.CAP))
        else:
            self.log("THROTTLE on (%s): the lock failed, retried on the next read" % why)
            self.SMBAD = 2
        self.logger(syslog.LOG_WARNING, "throttle on (%s): SM %d MHz" % (why, self.CAP))
        self.csv_flush()

    def unthrottle(self, why):
        """-> False (throttle kept) when -rgc failed."""
        if self.otherthrottled():
            self.log("THROTTLE release (%s): another guard is throttled, no -rgc (its lock stays)" % why)
        elif not self.lockall(["-rgc"]):
            self.RGCAT = int(time.time())
            self.log("THROTTLE release (%s) failed; kept, retried in 10 s" % why)
            return False
        if self.ownph() and not self.otherthrottled():
            self.mvf(self.PH, "%s.tempguard-%d" % (self.PH, self.pid))
        if os.path.exists(self.TM):
            self.mvf(self.TM, self.TM + ".old")
        self.TON, self.RLS, self.SMBAD = 0, None, 0
        self.log("THROTTLE off (%s): clocks reset" % why)
        self.logger(syslog.LOG_NOTICE, "throttle off (%s)" % why)
        return True

    # -- one read (v4's readt) ------------------------------------------------------------------------------------------------------------
    def readt(self):
        """-> True with V, VS, SMV, SMP set; False on a failed, slow or stuck read (a CSV row says which)."""
        if self.rjob is not None and not self.rjob.done():
            self.csv("%s,stuck,,,,,,," % tod(), True)
            return False
        self.rjob = Job(self.read_fn)
        if not self.rjob.wait(0.5):
            self.csv("%s,slow,,,,,,," % tod(), True)    # left running: the next read is 'stuck' while it does
            return False
        j, self.rjob = self.rjob, None
        if j.err is not None or not j.res or len(j.res) != 2:
            self.csv("%s,missing,,,,,,," % tod(), True)
            return False
        (t1, t2, s1), (t3, t4, s2) = j.res
        self.SMV, self.SMP = s1, s2
        V = max(t1, t2, t3, t4)
        self.V1, self.V2, self.V3 = self.V2, self.V3, V
        self.V = V
        self.VS = sorted([self.V1 if self.V1 is not None else V, self.V2 if self.V2 is not None else V, self.V3])[1]
        hot = self.VS >= self.HOT or self.TON == 1
        self.csv("%s,%d,%d,%d,%d,%s,%d,%d,%d" % (tod(), t1, t2, t3, t4, self.AMB if self.AMB is not None else "", s1, s2, self.VS), hot)
        return True

    # -- trip and end ---------------------------------------------------------------------------------------------------------------------
    def nosig(self):
        for s in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            signal.signal(s, signal.SIG_IGN)

    def tripstep(self, name, fn, *a):
        """review important 2: each act of a trip on its own, as v4's separate commands (one failing does not skip the next)."""
        try:
            fn(*a)
        except Exception as e:      # noqa: BLE001
            self.log("trip: %s failed: %s" % (name, e))

    def trip(self, msg):
        self.nosig()
        t0 = time.time_ns()
        self.tripstep("hbm-raise", self.hbm_raise)     # 12-08 stopsafe: the parked HBM up before the kill frees the VRAM
        self.tripstep("the llama units", self.kill_units)
        self.tripstep("the tripped file", self.wfile, self.TRIPPED, "%s %s %s\n" % (self.WHY, time.strftime("%H:%M:%S"), msg), "w", True)
        if self.in_unit(r"/gpuoc-guard\.service$"):   # the hold at once: the watch below can last 30 min
            self.tripstep("the gpuoc hold dir", os.makedirs, os.path.dirname(self.GPUOCHOLD), 0o755, True)
            self.tripstep("the gpuoc hold", self.wfile, self.GPUOCHOLD,
                          "%s gpuoc-guard tripped: %s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), self.WHY, msg), "a", True)
        self.log("TRIP %s: %s; llama units killed, stopped and masked --runtime in %.2f s" % (self.WHY, msg, (time.time_ns() - t0) / 1e9))
        self.tripstep("the csv", self.csv_flush)
        pk = 0
        for _ in range(120):
            if self.readt() and self.V > pk:
                pk = self.V
            time.sleep(0.5)
        a = self.apps_count()
        self.EXTRA = " peak_after=%dC apps_after=%d" % (pk, a)
        self.log("after the trip: peak %dC over 60 s, compute apps on the two cards: %d" % (pk, a))
        w, said = 0, False
        while a != 0 and w < 180:           # processes outside the four units are not stopped: a record every 10 s, a crit line once
            lst = self.apps_list()
            a = len(lst.split())
            if not said and a != 0:
                said = True
                self.logger(syslog.LOG_CRIT, "tripped (%s) but compute apps outside the llama units are still on the cards: %s" % (self.WHY, lst))
            self.log("after the trip +%d s: apps %d [%s], peak so far %dC" % (60 + w * 10, a, lst, pk))
            for _ in range(20):
                if self.readt() and self.V > pk:
                    pk = self.V
                time.sleep(0.5)
            w += 1
        self.EXTRA += " peak_watch=%dC apps_end=%d watch_s=%d" % (pk, a, w * 10)
        self.csv_flush()

    def fin(self):
        """review important 3: every step on its own; the syslog line before stdout (a closed stdout must not cost the crit line)."""
        self.nosig()
        if not self.WHY:
            self.WHY = "signal"
        try:
            if self.TON == 1 and not self.unthrottle("the guard ends"):
                self.log("the lock stays (-rgc failed); %s is left for the stop post" % self.TM)
        except Exception as e:      # noqa: BLE001
            self.log("fin: the release failed: %s; %s is left for the stop post" % (e, self.TM))
        self.tripstep("the csv", self.csv_flush)
        r = "TEMPGUARD_END why=%s max=%dC throttles=%d relocks=%d%s" % (self.WHY, self.MAX, self.TN, self.RLK, self.EXTRA)
        self.log(r)
        self.sync_log()
        try:
            if self.WHY == "ecc-start":
                self.logger(syslog.LOG_CRIT, "%s (the guard did not start: ECC counts; the stop post stops the llama units)" % r)
            if self.WHY in ("limit", "hot", "env", "throttle", "read", "xid", "ecc"):
                self.logger(syslog.LOG_CRIT, "%s (llama units stopped and masked --runtime)" % r)
            if self.WHY == "error":         # no v4 counterpart: the guard itself broke; as a killed v4, no hold
                self.logger(syslog.LOG_CRIT, "%s (the guard ended by an internal error, see its log; the stop post stops the llama units, "
                                             "they are not masked and gpuoc is not put on hold)" % r)
        except Exception:                   # noqa: BLE001
            pass
        try:
            print(r, flush=True)
        except Exception:                   # noqa: BLE001
            pass

    # -- start ----------------------------------------------------------------------------------------------------------------------------
    def fail(self, s):
        print("TEMPGUARD_FAIL %s" % s, flush=True)
        return 2

    def params(self):
        """v4's argument and TG_* checks. -> None or the fail text."""
        L, HR = self.LIM, self.HRS
        if not (re.fullmatch(r"[0-9]+", L) and 50 <= int(L) <= 85 and re.fullmatch(r"[0-9]+", HR) and int(HR) <= 8):
            return "args '%s' '%s' (limit 50..85, hours 0..8; 0 = no end, only as gpuoc-guard.service)" % (L, HR)
        self.LIMi, self.HRSi = int(L), int(HR)
        g = lambda k, d: self.env.get(k) or d       # review minor 2: empty = the default, as v4's ${TG_X:-80}
        raw = [g("TG_THROTTLE", "80"), g("TG_HOT", "75"), g("TG_HOT_MAX_SEC", "3600"), g("TG_HOT_RESET_SEC", "60"), g("TG_CAP_MHZ", "900"),
               g("TG_RELEASE", "72"), g("TG_RELEASE_SEC", "60"), g("TG_RISE", "50"), g("TG_ENV_SEC", "300")]
        if not all(re.fullmatch(r"[1-9][0-9]*", v) for v in raw):
            return "TG_* not plain positive integers"
        (self.THR, self.HOT, self.HOTMAX, self.HOTRST, self.CAP, self.REL, self.RELSEC, self.RISE, self.ENVSEC) = map(int, raw)
        c = self.env.get("TG_CSV_SEC", "30")
        if not (re.fullmatch(r"[1-9][0-9]*", c) and int(c) <= 300):
            return "TG_CSV_SEC must be 1..300"
        self.CSVSEC = int(c)
        # TG_TAG (tests): the log name <tag>-HHMMSS.log and the syslog tag; a test unit beside gpuoc-guard uses another tag, so nothing that
        # looks for the production guard's tempguard-[0-9]*.log (gpuocboot.sh, gpuoccheck.sh) picks the test's log (v5test did the same)
        self.TAG = self.env.get("TG_TAG", "tempguard")
        if not re.fullmatch(r"tempguard[0-9a-z]*", self.TAG):
            return "TG_TAG must be tempguard[0-9a-z]*"
        if self.TAG != "tempguard" and self.in_unit(r"/gpuoc-guard\.service$"):
            return "TG_TAG is for tests, not in gpuoc-guard.service"
        if not (40 <= self.HOT <= self.THR < self.LIMi and self.REL < self.HOT and self.REL <= self.THR - 3
                and 300 <= self.CAP <= 1400 and 30 <= self.HOTMAX <= 7200 and 5 <= self.HOTRST <= 600
                and 5 <= self.RELSEC <= 600 and 15 <= self.RISE <= 70 and 30 <= self.ENVSEC <= 3600):
            return ("TG_*: need 40 <= hot %d <= throttle %d < limit %d, release %d < hot and <= throttle-3, cap %d 300..1400, hot max %d "
                    "30..7200, hot reset %d 5..600, release s %d 5..600, rise %d 15..70, env s %d 30..3600"
                    % (self.HOT, self.THR, self.LIMi, self.REL, self.CAP, self.HOTMAX, self.HOTRST, self.RELSEC, self.RISE, self.ENVSEC))
        return None

    def run(self):
        e = self.params() or self.unit_checks() or self.fan_check()
        if e:
            return self.fail(e)
        if os.path.exists(self.TRIPPED):        # v4's order: before the kernel log check
            self.mvf(self.TRIPPED, self.TRIPPED + ".old")
        self.kx_note = None
        e = self.xid_open()
        if e:
            return self.fail(e)
        self.nvjob = Job(self.nvml_open)       # review critical 1: never waited on in the main thread (need_nv)
        self.nvsaid = self.nvslowsaid = False
        syslog.openlog(self.TAG, 0, syslog.LOG_DAEMON)
        self.L = os.path.join(self.H, "%s-%s.log" % (self.TAG, time.strftime("%H%M%S")))
        self.C = self.L + ".csv"
        self.TM = os.path.join(self.TMD, "tempguard.throttled.%d" % self.pid)
        try:
            eccw = open(self.ECCFILE).read().replace(" ", "").replace("\r", "").replace("\n", "")
        except OSError:
            eccw = ""
        self.ECCW = "Enabled" if eccw == "Enabled" else "Disabled"
        self.rjob = None
        self.V = self.VS = 0
        self.V1 = self.V2 = self.V3 = None
        self.MAX = self.LASTV = self.BAD = self.BADT0 = 0
        self.WHY, self.EXTRA = "", ""
        self.TON = self.TN = self.RLK = self.RLKT = self.RLKAT = 0
        self.RLKSAID, self.THS, self.RLS, self.RGCAT, self.SMBAD = False, None, None, 0, 0
        self.HS = self.HB = self.ES = self.EB2 = None
        self.AMB, self.AMBSRC, self.SMV, self.SMP = None, "none", 0, 0
        self.EB, self.EBAD = "", 0
        signal.signal(signal.SIGTERM, self._sig)
        signal.signal(signal.SIGINT, self._sig)
        signal.signal(signal.SIGHUP, self._sig)
        code = 0
        try:
            code = self.main()
        except BaseException as ex:         # noqa: BLE001 - whatever breaks, fin() runs (clocks back, END line)
            if not self.WHY:
                self.WHY = "error"
            import traceback
            try:
                self.log("guard error: %s" % traceback.format_exc().replace("\n", " | ")[:1500])
            except Exception:               # noqa: BLE001
                pass
            code = 1
        finally:
            self.fin()
        if self.WHY == "signal":
            return 143
        return code

    def _sig(self, signum, frame):
        self.sig = True

    def main(self):
        hdr_err = None
        try:
            with open(self.C, "w") as f:
                f.write("time,v_gpu,v_hbm,pg_gpu,pg_hbm,amb,v_sm,pg_sm,vs\n")
        except OSError as e:                # review r1 minor 3: as v4, the guard watches on without its CSV header; said after the
            hdr_err = e                     # start line (r2 check: the start line must stay the log's first line for gpuocboot)
        if self.ECCW == "Enabled":          # both cards at 0,0,No (up to 3 reads); the start line only after it
            for i in range(3):              # each read in a job, given 9 s (v4: timeout -k 1 8), as an NVML start may not return
                j = Job(self.eccread_fn)
                self.EB = j.res if j.wait(9) and j.err is None and j.res else ""
                if self.EB:
                    break
                time.sleep(1)
            if self.EB != "00000000:23:00.0,0,0,No 00000000:2D:00.0,0,0,No ":
                self.WHY = "ecc-start"
                self.wfile(self.TRIPPED, "ecc-start %s ECC counts not 0,0,No on both cards at the start: '%s'\n"
                           % (time.strftime("%H:%M:%S"), self.EB or "unreadable"), "w", True)
                self.log("ECC on: counts at the start (bus,corrected,uncorrected,pending): '%s' -> not started%s"
                         % (self.EB or "unreadable", "" if self.nvjob.done() else " (NVML start not answered: the looks waited on it)"))
                try:
                    print("TEMPGUARD_FAIL ECC counts not 0,0,No on both cards at the start: '%s'" % (self.EB or "unreadable"), flush=True)
                except Exception:           # noqa: BLE001 - review r1 minor 3: exit 2 even when stdout is gone
                    pass
                return 2
        self.log("tempguard start limit=%dC throttle=%dC cap=%dMHz hot=%dC/%ds(reset %ds) release=%dC/%ds rise=%dC/%ds hours=%d boot=%s"
                 % (self.LIMi, self.THR, self.CAP, self.HOT, self.HOTMAX, self.HOTRST, self.REL, self.RELSEC, self.RISE, self.ENVSEC,
                    self.HRSi, self.boot_id()))
        self.sync_log()
        if hdr_err is not None:
            self.log("CSV %s: header not written: %s" % (self.C, hdr_err))
        self.log("note: tempguard.py %s (NVML in-process; Xid from %s; CSV every %d s, at once when hot or throttled)"
                 % (VERSION, "the journal every 10 s" if self.kx is None else self.KMSG, self.CSVSEC))
        if self.kx_note:
            self.log("note: " + self.kx_note)
        self.masked_notes()
        if self.ECCW == "Enabled":
            self.log("ECC on: counts at the start (bus,corrected,uncorrected,pending): '%s'" % self.EB)
        self.cleanup_marker()
        T0 = int(time.time())
        AT, END = T0 - 5, (T0 + self.HRSi * 3600 if self.HRSi else T0 + 100 * 365 * 86400)
        MM, MT, XT, RT, RV = 0, time.strftime("%M"), T0, None, None
        xjob = ajob = ejob = aold = xpend = xnext = None
        ET, XPT, XJT0, xjobpend, xsaidslow = 0, 0, 0, False, False
        LIM = self.LIMi
        while True:
            if self.sig:
                break
            if int(time.time()) >= END:
                self.WHY = "time"
                break
            if self.readt():
                self.BAD = self.BADT0 = 0
                self.LASTV = max(self.VS, self.V)
                self.MAX = max(self.MAX, self.V)
                MM = max(MM, self.V)
                now, ns = int(time.time()), time.time_ns()
                VS = self.VS
                ENVL = self.AMB_i + self.RISE if self.AMB is not None else None
                if VS >= LIM:
                    self.WHY = "limit"
                    self.trip("%dC >= %dC (%s)" % (VS, LIM, self.last_row))
                    break
                # the hot timer (owner: not >= HOT for HOTMAX); reset only after HOTRST s in a row below
                if VS >= self.HOT:
                    self.HB = None
                    if self.HS is None:
                        self.HS = now
                        self.log("at or above %dC from now (VS %dC)" % (self.HOT, VS))
                    if now - self.HS >= self.HOTMAX:
                        self.WHY = "hot"
                        self.trip(">= %dC for %d s (VS %dC, throttle %d)" % (self.HOT, self.HOTMAX, VS, self.TON))
                        break
                elif self.HS is not None:
                    if self.HB is None:
                        self.HB = now
                    if now - self.HB >= self.HOTRST:
                        self.log("below %dC for %d s: the hot timer reset after %d s" % (self.HOT, self.HOTRST, now - self.HS))
                        self.HS = self.HB = None
                # the room line: VS above AMB + RISE is abnormal for the season
                if ENVL is not None and VS > ENVL:
                    self.EB2 = None
                    if self.ES is None:
                        self.ES = now
                        self.log("above the room line %dC (room %sC by %s, VS %dC)" % (ENVL, self.AMB, self.AMBSRC, VS))
                        self.logger(syslog.LOG_CRIT, "abnormal for the room: %dC > %sC + %dC (%s)" % (VS, self.AMB, self.RISE, self.AMBSRC))
                    if now - self.ES >= self.ENVSEC:
                        self.WHY = "env"
                        self.trip("> room %sC + %dC for %d s (VS %dC, throttle %d)" % (self.AMB, self.RISE, self.ENVSEC, VS, self.TON))
                        break
                elif self.ES is not None:   # reset only after HOTRST s in a row at <= the line - 3
                    if ENVL is None or VS <= ENVL - 3:
                        if self.EB2 is None:
                            self.EB2 = now
                        if now - self.EB2 >= self.HOTRST:
                            self.log("under the room line for %d s: the room timer reset after %d s" % (self.HOTRST, now - self.ES))
                            self.ES = self.EB2 = None
                    else:
                        self.EB2 = None
                # throttle triggers
                if self.TON == 0:
                    if VS >= self.THR:
                        self.throttle("VS %dC >= %dC" % (VS, self.THR))
                    elif self.ES is not None:
                        self.throttle("VS %dC above the room line %sC" % (VS, ENVL if ENVL is not None else ""))
                    elif self.HS is not None and now - self.HS >= self.HOTMAX // 2:
                        self.throttle(">= %dC for %d s" % (self.HOT, now - self.HS))
                    elif RT is not None and VS >= self.HOT and ns - RT <= 1100000000 and VS - RV >= 2:
                        self.throttle("VS %d->%dC within ~1 s" % (RV, VS))
                else:   # throttled: keep the lock (re-lock when a card's SM reads above CAP+15 twice or the lock failed), release when cool
                    if self.SMV > self.CAP + 15 or self.SMP > self.CAP + 15:
                        self.SMBAD += 1
                    else:
                        self.SMBAD = 0
                    if self.SMBAD >= 2 and (self.RLKT < 5 or now - self.RLKAT >= 10):
                        self.RLK += 1
                        self.RLKT += 1
                        self.RLKAT = now
                        self.log("THROTTLE re-lock %d (SM %d/%d MHz > %d+15)" % (self.RLKT, self.SMV, self.SMP, self.CAP))
                        self.SMBAD = 0 if self.lockall(["-lgc", "%d,%d" % (self.CAP, self.CAP)]) else 1
                        if self.RLKT == 5 and not self.RLKSAID:
                            self.RLKSAID = True
                            self.logger(syslog.LOG_CRIT, "throttle does not hold: 5 re-locks (SM %d/%d MHz); one per 10 s from now" % (self.SMV, self.SMP))
                    if VS >= self.THR and self.SMBAD >= 1:
                        if self.THS is None:
                            self.THS = now
                        if now - self.THS >= 60:
                            self.WHY = "throttle"
                            self.trip("the throttle did not hold for 60 s at VS %dC (SM %d/%d MHz)" % (VS, self.SMV, self.SMP))
                            break
                    else:
                        self.THS = None
                    if VS <= self.REL and (ENVL is None or VS <= ENVL - 3) and self.HS is None:
                        if self.RLS is None:
                            self.RLS = now
                        if now - self.RLS >= self.RELSEC and now - self.RGCAT >= 10:
                            self.unthrottle("%d s at <= %dC" % (self.RELSEC, self.REL))
                    else:
                        self.RLS = None
                if RT is None or ns - RT >= 1000000000:
                    RT, RV = ns, VS
            else:
                self.BAD += 1
                if self.BAD == 1:
                    self.BADT0 = int(time.time())
                BLIND = min(bdiv((LIM - 2 - self.LASTV) * 10, 17), 20)
                BLINDS = int(time.time()) - self.BADT0
                if self.LASTV >= LIM - 2 or BLINDS >= BLIND:
                    self.WHY = "read"
                    self.trip("%d failed read(s) over %d s (allowed %d s), last good VS %dC" % (self.BAD, BLINDS, BLIND, self.LASTV))
                    break
            if time.strftime("%M") != MT:
                self.log("minute max %dC room %sC(%s)%s" % (MM, self.AMB if self.AMB is not None else "?", self.AMBSRC,
                                                           " throttled" if self.TON == 1 else ""))
                MM, MT = 0, time.strftime("%M")
            now = int(time.time())
            if not self.nvsaid and self.nvjob.done() and self.nvjob.err is not None:
                self.nvsaid = True                  # review: say once why every NVML read fails (the reads themselves count as bad)
                self.log("NVML unavailable: %s" % self.nvjob.err)
                self.logger(syslog.LOG_ERR, "NVML unavailable: %s" % self.nvjob.err)
            elif not self.nvslowsaid and not self.nvjob.done() and self.nvjob.age() >= 5:
                self.nvslowsaid = True              # review r1 minor 4: the cause of the slow / stuck reads, when NVML does not answer
                self.log("NVML start not answered after 5 s (the reads wait for it: slow / stuck, then trip read as v4's hung nvidia-smi)")
            # Xid: the kernel log thread (at once), or v4's journal look every 10 s when it is not there / lost lines
            if self.kx is not None:
                hits, lines, notes, alive, lost = self.kx.take()
                for n in notes:
                    self.log(n)
                if hits:
                    self.WHY = "xid"
                    self.trip("%d Xid line(s) since the last look (%s)" % (hits, " | ".join(lines)[:300]))
                    break
                if lost:
                    # review important 1: lines were lost (EPIPE): read the journal back from before the last line read (and at least
                    # 30 s), and keep at it every 10 s until one look works (the window start stays, so nothing in between goes unread).
                    # review r1 important 1: a loss while such a look runs is kept (xnext) and read after it, from before that look
                    s0 = max(min(int(self.kx.last_ok) - 10, now - 30), T0)
                    if xjob is not None and xjobpend:
                        xnext = s0 if xnext is None else min(xnext, s0)
                    else:
                        xpend = s0 if xpend is None else min(xpend, s0)
                if not alive:
                    self.kx = None
                    XT = now - 10                   # from here v4's look every 10 s, from 20 s back
            if xjob is not None and xjob.done():
                x = xjob.res if xjob.err is None else "x"
                xjob = None
                if x in ("x", "", None):
                    if xjobpend and xnext is not None:
                        xpend, xnext = min(xpend, xnext), None  # the retry from xpend covers the later loss too
                    self.log("kernel journal unreadable (Xid not checked this time%s)"
                             % (", again in 10 s from %s" % time.strftime("%H:%M:%S", time.localtime(xpend)) if xjobpend else ""))
                elif x != "0":
                    self.WHY = "xid"
                    self.trip("%s Xid line(s) since the last look" % x)
                    break
                elif xjobpend:
                    if xnext is None:
                        xpend = None                # the lost window is read
                    else:                           # lines lost while it ran: again from before it (and the loss's own start)
                        xpend, xnext = max(min(XJT0 - 10, xnext), T0), None
            elif xjob is not None and xjob.age() >= 30 and not xsaidslow:
                xsaidslow = True
                self.log("Xid look running for 30 s (journal slow); temperatures still read")
            if xjob is None:
                if xpend is not None and now - XPT >= 10:
                    s = xpend
                    xjob = Job(lambda s=s: self.xidnew_fn(s))
                    xjobpend, xsaidslow, XPT, XT, XJT0 = True, False, now, now, now
                elif xpend is None and self.kx is None and now - XT >= 10:
                    s = max(XT - 10, T0)
                    xjob = Job(lambda s=s: self.xidnew_fn(s))
                    xjobpend, xsaidslow, XT = False, False, now
            # the room reference look (every 10 s)
            if ajob is not None and (ajob.done() or ajob.age() >= 6):
                if ajob.done() and ajob.err is None and ajob.res:
                    self.amb_set(*ajob.res)
                else:
                    if not ajob.done():
                        aold = ajob                 # the 750 Ti read hung (v4: nvidia-smi timeout 5); left to end on its own
                    self.amb_set(*self.amb_fallback(None))
                ajob = None
            if ajob is None and now - AT >= 10:
                if aold is not None and not aold.done():
                    # review important 2: the hung read still runs: do not start another one on top of it; SYSTIN stands in
                    self.amb_set(*self.amb_fallback(None))
                else:
                    aold = None
                    ajob = Job(self.ambread_fn)
                AT = now
            if self.ECCW == "Enabled":  # the ECC look (every ~10 s): any change from the start trips; unreadable 3 times trips
                if ejob is not None and (ejob.done() or ejob.age() >= 9):
                    e = ejob.res if ejob.done() and ejob.err is None else ""
                    ejob = None
                    if not e:
                        self.EBAD += 1
                        self.log("ECC counts unreadable (%d in a row)" % self.EBAD)
                        if self.EBAD >= 3:
                            self.WHY = "ecc"
                            self.trip("ECC counts unreadable 3 times in a row")
                            break
                    elif e != self.EB:
                        self.WHY = "ecc"
                        self.trip("ECC counts changed: '%s' -> '%s'" % (self.EB, e))
                        break
                    else:
                        self.EBAD = 0
                if ejob is None and now - ET >= 10:
                    ejob = Job(self.eccread_fn)
                    ET = now
            if self.sig:
                break
            time.sleep(0.5)
        return 0


def main(argv):
    return Guard(argv, dict(os.environ)).run()


if __name__ == "__main__":
    sys.exit(main(sys.argv))
