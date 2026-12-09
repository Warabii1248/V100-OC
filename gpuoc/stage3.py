#!/usr/bin/env python3
"""stage3.py (2026-11-28): read-only register check for the stage-3 clock ladder (stage2-plan.md, stage 3).  Root, on the sub PC, next to
stage2.py and hbmtiming.py (both imported, unchanged).  It never writes: the BAR0 is opened read-only and no write path exists here.

  stage3.py --snap <snapshot.json> verify-at <s0|s4|sd|k4|k5|kx|kya|kyb|kza|kzb|kzc|kzd|kze|kwa|kwb|kwc|kva|kvb|kvc|kvd|kve|kvf|kuc|kd5|kd3|kd6|kd7> <ndiv>
      Preconditions (each run): the card is 0000:23:00.0 = 10de:1db6, no compute or graphics process on it, the HBM clock metered at
      ndiv x 13.5 MHz (`v100-unlock status`; ndiv 65 = the boot clock 877.5, or 82..97 = 1107..1309.5), ECC mode current Disabled,
      the V100 units inactive, /var/lib/gpu-maint present (all of it in stage2.check_env).  Then CONFIG0..4, MR1..3 and TIMING*_GEN
      (broadcast + 16 unicast) must equal the state after <stage> - stage2.py's own verify (s0 = the snapshot's boot state, s4 = CL 25 /
      WR 18 / stage-1 timings, sd = the 13 registers `stage2.py apply sd` leaves: CONFIG0..4, the PG500 column 8 rows 0x9a0248 / 250 / 254 /
      394 / 3e4 and MR1..3 0x92 / 0xbf / 0xe7; k4 / k5 (2026-11-30, SCRIPT-SPEC-KB.md) = stage2.py's `verify k4|k5`: the 13 registers of
      the k4 / k5 state that m5a.sh's hands k4pb0 / k4pb0,k5pb0 leave, broadcast + 16 unicast, and TIMING*_GEN as its model; kx (SCRIPT-SPEC-KX.md) =
      `verify kx`: the state m5a.sh's hands k4pb0,kxpb leave, k4 with the six K6 rows (CONFIG0 / 2 / 3, 0x9a0248 / 250 / 394); CONFIG1 and the MRs stay k4's;
      kya / kyb (SCRIPT-SPEC-KY.md) = `verify kya` / `verify kyb`: the states m5a.sh's hands k4pb0,kyapb / k4pb0,kybpb leave, k4 with half of the six K6 rows each:
      kya = CONFIG2 / CONFIG3, kyb = CONFIG0 / 0x9a0248 / 250 / 394);
      kza .. kze (SCRIPT-SPEC-KZ.md) = `verify kza` .. `verify kze`: the states m5a.sh's hands k4pb0,kzapb .. k4pb0,kzepb leave, k4 with one part of kyb's four rows each:
      kza = CONFIG0, kzb = 0x9a0248 / 250 / 394, kzc = 0x9a0248, kzd = 0x9a0250, kze = 0x9a0394);
      kwa / kwb / kwc (SCRIPT-SPEC-KW.md) = `verify kwa` / `verify kwb` / `verify kwc`: the states m5a.sh's hands k4pb0,kwapb / k4pb0,kwbpb / k4pb0,kwcpb leave, k4 with 0x9a0394 alone at
      0x000020C8 (kwa) / 0x00002898 (kwb) / 0x000024B0 (kwc); kze has 0x000028C8 there).
      kva .. kvf (SCRIPT-SPEC-KV.md) = `verify kva` .. `verify kvf`: the states m5a.sh's hands k4pb0,kvapb .. k4pb0,kvfpb leave, k4 with 0x9a0394 alone at
      0x00002088 (kva) / 0x00002090 (kvb) / 0x000020A0 (kvc) / 0x000020A8 (kvd) / 0x000020B8 (kve) / 0x000020C0 (kvf); k4 has 0x00002098 there).
      kuc (SCRIPT-SPEC-KU.md) = `verify kuc`: the state m5a.sh's hand k4pb0,kucpb leaves, k4 with CONFIG0 at 0x114F9537 (kza's row) and 0x9a0394 at 0x000020A0 (kvc's row) only.
      kd5 / kd3 (SCRIPT-SPEC-KD2.md) = `verify kd5` / `verify kd3`: the states m5a.sh's hands k4pb0,kucpb,kd5pb / k4pb0,kucpb,kd3pb leave, kuc with MR1 at 0x001000B2 (kd5, OP7:5 = 5) / 0x00100072 (kd3, OP7:5 = 3); kuc has 0x00100092 there.
      kd6 / kd7 (SCRIPT-SPEC-KD3.md) = `verify kd6` / `verify kd7`: the states m5a.sh's hands k4pb0,kucpb,kd6pb / k4pb0,kucpb,kd7pb leave, kuc with MR1 at 0x001000D2 (kd6, OP7:5 = 6) / 0x001000F2 (kd7, OP7:5 = 7); kuc has 0x00100092 there.
      stage2.py verify does the same but only at the boot clock; this is the one difference.
  stage3.py --selftest

Environment STAGE3_LOOSEN (2026-11-30, stage sd only; empty or unset = exactly as before): e.g. `RC=85,RP=26,RAS=59`.  The card is then expected to hold
      the sd state with just those fields of CONFIG0..4 replaced (broadcast and the 16 unicast copies); every other register (the other fields,
      MR1..3, the column 8 rows, TIMING*_GEN) is still the sd value.  Fields: the hbmtiming.FIELDS that are not in the DRAM mode registers and not
      in NEVER (RC RFC RAS RP RD_RCD WR_RCD W2R_BUS R2W_BUS FAW RRD), decimal, each at most once, inside the field width and not below the sd value
      (hbmtiming.py `set` only loosens).  Anything else, or any other stage, is usage (exit 2).  A `NOTE loosen RC=85,RP=26` line (FIELDS order)
      is printed just before the last line.
Last line: `STAGE3_VERIFY <stage> <ndiv> OK` or `STAGE3_VERIFY <stage> <ndiv> FAIL <reason>`.
exit status: 0 ok, 1 failed (registers differ, unreadable, ...), 2 usage, 12 a precondition did not hold.
"""
import argparse
import contextlib
import io
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
for _d in (os.environ.get("STAGE2_DIR"), HERE):             # python -I does not put the script directory on sys.path
    if _d and _d not in sys.path:
        sys.path.insert(0, _d)
import stage2 as S2                                          # noqa: E402

STAGES = ("s0", "s4", "sd", "k4", "k5", "kx", "kya", "kyb", "kza", "kzb", "kzc", "kzd", "kze", "kwa", "kwb", "kwc", "kva", "kvb", "kvc", "kvd", "kve", "kvf", "kuc", "kd5", "kd3", "kd6", "kd7")
LOOSEN_ENV = "STAGE3_LOOSEN"
BOOT_NDIV = 65
NDIV_OK = (BOOT_NDIV,) + tuple(range(66, 105))               # 877.5, and 891 .. 1404 MHz (2026-12-02 73d5800e: was 82..97; margin test and the curve from the stock clock, ECC off)
MHZ_PER_NDIV = 13.5


def mhz(ndiv: int) -> float:
    return MHZ_PER_NDIV * ndiv


def check_env_at(env, ndiv: int) -> None:
    """stage2.check_env (no allowed PID) with the metered clock ndiv x 13.5 MHz instead of the boot clock 877.5."""
    S2.check_env(env, (), ndiv)


def loosen_names() -> tuple:
    """The fields STAGE3_LOOSEN may name: hbmtiming.FIELDS minus the ones that are also in the DRAM mode registers and minus NEVER (FIELDS order)."""
    return tuple(n for n, (_, _, _, mr_bound) in S2.HT.FIELDS.items() if not mr_bound and n not in S2.HT.NEVER)


def parse_loosen(text: str):
    """STAGE3_LOOSEN text -> ([(name, n), ...] in FIELDS order, "") or (None, why).  The text is non-empty here."""
    allowed = loosen_names()
    sd = S2.state_after("sd")
    got = {}
    for item in text.split(","):
        name, eq, val = item.partition("=")
        if not eq or name not in S2.HT.FIELDS:
            return None, "%r is not FIELD=N with a known field" % item
        if name not in allowed:
            return None, "%s cannot be loosened here (mode register field or burst floor)" % name
        if name in got:
            return None, "%s given twice" % name
        if not (val.isascii() and val.isdigit()):
            return None, "%s=%r is not a decimal integer" % (name, val)
        n = int(val)
        reg, _, width, _ = S2.HT.FIELDS[name]
        if not 0 < n < (1 << width):
            return None, "%s=%d does not fit %d bits" % (name, n, width)
        base = S2.HT.field(sd[reg], name)
        if n < base:
            return None, "%s=%d is below the sd value %d (loosen only)" % (name, n, base)
        got[name] = n
    return [(n, got[n]) for n in S2.HT.FIELDS if n in got], ""


def _loosen_cfg(cfg: dict, fields) -> dict:
    out = dict(cfg)
    for name, n in fields:
        reg = S2.HT.FIELDS[name][0]
        out[reg] = S2.HT.put(out[reg], name, n)
    return out


def loosened_model(orig, fields):
    """stage2.model with the named CONFIG fields replaced in the expected state, and TIMING*_GEN moved by stage2's own formula (gen_model):
    on the card GEN follows CONFIG (results/stage2-run-stream-2358.log:88, TIMING0_GEN moved right after S1 wrote RC/RFC/RAS)."""
    def model(sr, stage):
        out = orig(sr, stage)
        cfg_sd = {r: out[r] for r in S2.WRITABLE}
        cfg_l = _loosen_cfg(cfg_sd, fields)
        out.update(cfg_l)
        out.update(S2.gen_model({g: out[g] for g in S2.GEN}, cfg_sd, cfg_l))
        return out
    return model


def loosened_gen_literals(fields):
    """stage2's literal sd check (GEN_SD, GEN2_SD: the PG500's live TIMING*_GEN) moved by the same formula."""
    cfg_sd = {r: S2.state_after("sd")[r] for r in S2.WRITABLE}
    cfg_l = _loosen_cfg(cfg_sd, fields)
    g0, g1 = S2.GEN_SD
    m = S2.gen_model({S2.G0: g0, S2.G1: g1, S2.G2: S2.GEN2_SD[0]}, cfg_sd, cfg_l)
    gen2 = tuple(S2.gen_model({S2.G0: g0, S2.G1: g1, S2.G2: v}, cfg_sd, cfg_l)[S2.G2] for v in S2.GEN2_SD)
    return (m[S2.G0], m[S2.G1]), gen2


def done(stage, ndiv, rc: int, reason: object = "", note: str = "") -> int:
    reason = " ".join(str(reason).split())
    if note:                                                         # NOTE loosen ..., right before the last line
        print(note)
    print("STAGE3_VERIFY %s %s %s" % (stage, ndiv, "OK" if rc == 0 else "FAIL " + reason))
    sys.stdout.flush()
    return rc


def verify_at(bar_factory, env, snap_path: str, stage: str, ndiv, loosen: str = "") -> int:
    try:
        ndiv = int(ndiv)
    except (TypeError, ValueError):
        return 2
    if stage not in STAGES or ndiv not in NDIV_OK:
        return 2
    fields = []
    if loosen:                                                       # empty or None: nothing below differs from the version without STAGE3_LOOSEN
        if stage != "sd":
            print("%s is for stage sd only, not %s" % (LOOSEN_ENV, stage), file=sys.stderr)
            return 2
        fields, why = parse_loosen(loosen)
        if fields is None:
            print("%s: %s" % (LOOSEN_ENV, why), file=sys.stderr)
            return 2
    orig_model = S2.model
    orig_gen = (S2.GEN_SD, S2.GEN2_SD)
    note = ""
    if fields:
        S2.model = loosened_model(orig_model, fields)
        note = "NOTE loosen %s" % ",".join("%s=%d" % f for f in fields)
    try:
        if fields:
            S2.GEN_SD, S2.GEN2_SD = loosened_gen_literals(fields)
        check_env_at(env, ndiv)
        b = S2.Guarded(bar_factory(False))                           # read-only BAR0; Guarded has no write path used here
        snap = S2.load_snapshot(snap_path, env)                      # same boot (boot_id), boot-state values, PLL at the boot clock then
        S2.step_verify(b, snap, stage, False)
        return done(stage, ndiv, 0, note=note)
    except S2.Precondition as e:
        return done(stage, ndiv, S2.EXIT_PRECONDITION, "precondition: %s" % e, note)
    except (S2.Refused, S2.StepFail) as e:
        return done(stage, ndiv, 1, e, note)
    except SystemExit as e:
        return done(stage, ndiv, 1, e.code, note)
    except Exception as e:                                           # nothing here may end without the last line
        return done(stage, ndiv, 1, "%s: %s" % (type(e).__name__, e), note)
    finally:
        S2.model = orig_model
        S2.GEN_SD, S2.GEN2_SD = orig_gen


# ---------------------------------------------------------------------------------------------- selftest
def selftest() -> int:
    saved_ecc_path, S2.ECC_EXPECT_PATH = S2.ECC_EXPECT_PATH, "/nonexistent/gpuoc-ecc"   # 2026-12-04: the ECC-off series' self-test, whatever /etc/gpuoc/ecc says
    try:
        return selftest_body()
    finally:
        S2.ECC_EXPECT_PATH = saved_ecc_path


def selftest_body() -> int:
    res = {"n": 0, "bad": []}

    def check(desc, cond):
        res["n"] += 1
        if not cond:
            res["bad"].append(desc)

    orig_model_s2 = S2.model
    saved_hooks = list(S2.RT_HOOKS)
    saved_sync, saved_wait, saved_sig = list(S2.SYNC_HOOKS), list(S2.WAIT_HOOKS), list(S2.SIGMASK_HOOKS)
    S2.RT_HOOKS[:] = [lambda: None, lambda: None]
    tmp = tempfile.mkdtemp(prefix="stage3-selftest-")
    sp = os.path.join(tmp, "snap.json")
    asked = []

    def s2run(cmd, arg, fake, env):
        buf = io.StringIO()
        ctx = S2.Ctx(env, lambda w: fake, sp, False)
        with contextlib.redirect_stdout(buf):
            rc = S2.execute(cmd, arg, ctx)
        return rc, (buf.getvalue().strip().splitlines() or ["(none)"])[-1]

    def v(fake, env, stage, ndiv, snap=None):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = verify_at(lambda w: (asked.append(w), fake)[1], env, snap or sp, stage, ndiv)
        return rc, (buf.getvalue().strip().splitlines() or ["(none)"])[-1]

    def at(ndiv, **kw):
        return S2.FakeEnv(metered="%.1f" % mhz(ndiv), **kw)

    def poke(f, reg, val, uni=True):
        f.r[reg] = val
        if uni:
            for i in range(S2.NFBPA):
                f.r[S2.unicast(reg, i)] = val

    try:
        # a boot card, its snapshot (stage2.py, at the boot clock), then s1..s4 written by stage2.py on the fake
        f = S2.FakeBar0()
        rc, last = s2run("snapshot", sp, f, S2.FakeEnv())
        check("setup: stage2.py snapshot on the fake boot card", rc == 0)
        rc, last = v(f, S2.FakeEnv(), "s0", 65)
        check("boot card, boot clock, s0 -> OK (%s)" % last, rc == 0 and last == "STAGE3_VERIFY s0 65 OK")
        rc, last = v(f, at(86), "s0", 86)
        check("boot card metered 1161.0 with NDIV 86, s0 -> OK (the control run of stage 3)", rc == 0)
        rc, last = v(f, at(86), "s4", 86)
        check("boot card checked as s4 -> FAIL 1", rc == 1 and "FAIL" in last)
        for st in ("s1", "s2", "s3", "s4"):
            rc, last = s2run(st, None, f, S2.FakeEnv())
            check("setup: stage2.py %s on the fake" % st, rc == 0)
        f.log.clear()
        del asked[:]
        for n in (65, 82, 85, 86, 90, 97):
            rc, last = v(f, at(n), "s4", n)
            check("s4 card metered %.1f, NDIV %d -> OK (%s)" % (mhz(n), n, last), rc == 0 and last == "STAGE3_VERIFY s4 %d OK" % n)
        check("no write reached the card and the BAR0 was only asked for read-only", not f.log and asked and not any(asked))
        rc, last = v(f, at(82), "s0", 82)
        check("s4 card checked as s0 -> FAIL 1", rc == 1 and "FAIL" in last)
        rc, last = v(f, S2.FakeEnv(metered="1120.5"), "s4", 82)
        check("metered 1120.5 with NDIV 82 -> precondition 12", rc == 12 and "not 1107.0" in last)
        rc, last = v(f, S2.FakeEnv(metered="1107"), "s4", 82)
        check("metered '1107' (no decimals) with NDIV 82 -> OK (the number counts, not the text)", rc == 0)
        rc, last = v(f, S2.FakeEnv(metered="877.5"), "s4", 90)
        check("metered 877.5 with NDIV 90 (the clock did not move) -> precondition 12", rc == 12)
        rc, last = v(f, S2.FakeEnv(metered=None), "s4", 82)
        check("metered unreadable (None) -> precondition 12", rc == 12)
        for kw, why in (({"ecc": "Enabled"}, "ECC Enabled"), ({"pids": [4242]}, "a process on the V100"),
                        ({"units_active": ["hbm-oc"]}, "hbm-oc active"), ({"units_active": ["v100-tune"]}, "v100-tune active"),
                        ({"gpu_maint": False}, "flag missing"), ({"pci_id": "10de:1df0"}, "another device")):
            rc, last = v(f, at(86, **kw), "s4", 86)
            check("%s -> precondition 12, the registers were not read" % why, rc == 12)
        for stage, n, why in (("s3", 86, "stage s3"), ("s4", 60, "NDIV 60"), ("s4", 105, "NDIV 105"), ("s4", 64, "NDIV 64"),
                              ("s4", "x", "NDIV not a number"), ("s5b", 86, "stage s5b")):
            rc, last = v(f, at(86), stage, n)
            check("%s -> usage 2" % why, rc == 2)
        # a register moved (a P-state re-apply of the VBIOS timings would do this): every kind is caught
        for reg, val, uni, why in ((S2.MR2, 0x0020009E, True, "MR2 back to CL 21"), (S2.C1, 0x30C44395, True, "CONFIG1 back to CL 21"),
                                   (S2.C1, 0x30C44395, False, "CONFIG1 broadcast only"), (S2.C2, 0x850F0911, True, "CONFIG2 back")):
            g = S2.FakeBar0(dict(f.r))
            poke(g, reg, val, uni)
            rc, last = v(g, at(90), "s4", 90)
            check("%s at NDIV 90 -> FAIL 1 (%s)" % (why, last[:70]), rc == 1 and "FAIL" in last)
        g = S2.FakeBar0(dict(f.r))
        g.r[S2.unicast(S2.MR3, 7)] = 0x003000E0
        rc, last = v(g, at(90), "s4", 90)
        check("one unicast MR3 copy differs -> FAIL 1", rc == 1 and "unicast" in last)
        g = S2.FakeBar0(dict(f.r))
        poke(g, S2.G1, 0x17051118)
        rc, last = v(g, at(90), "s4", 90)
        check("TIMING1_GEN back to the boot value -> FAIL 1", rc == 1)
        rc, last = v(f, S2.FakeEnv(metered="1215.0", boot_id="another-boot"), "s4", 90)
        check("snapshot from another boot -> FAIL 1", rc == 1 and "another boot" in last)
        rc, last = v(f, at(90), "s4", 90, snap=os.path.join(tmp, "missing.json"))
        check("snapshot missing -> FAIL 1", rc == 1 and "unreadable" in last)
        g = S2.FakeBar0(dict(f.r))
        poke(g, 0, 0xFFFFFFFF, False)
        rc, last = v(g, at(90), "s4", 90)
        check("PMC_BOOT_0 reads 0xffffffff (bus gone) -> FAIL 1", rc == 1)
        # ---- stage sd: a fresh boot card with its snapshot, then `stage2.py apply sd --ndiv 82` on the fake (progress file, PG500 fake reader)
        S2.SYNC_HOOKS[:] = [lambda: None]
        S2.WAIT_HOOKS[:] = [lambda s_: None]
        S2.SIGMASK_HOOKS[:] = [lambda: None, lambda old: None]
        sp2 = os.path.join(tmp, "snap-sd.json")
        sdf = S2.FakeBar0()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc0 = S2.execute("snapshot", sp2, S2.Ctx(S2.FakeEnv(), lambda w: sdf, sp2, False))
            ctx = S2.Ctx(at(82), lambda w: sdf, sp2, False, ndiv=82, progress=os.path.join(tmp, "progress.log"), pg_bar=lambda: S2.FakeBar0(S2.pg_state()))
            rc1 = S2.execute("apply", "sd", ctx)
        check("setup: stage2.py snapshot, then apply sd --ndiv 82 on the fake (%s)" % (buf.getvalue().strip().splitlines() or ["(none)"])[-1],
              rc0 == 0 and rc1 == 0 and "STAGE2_STEP sd OK" in buf.getvalue())
        n_log = len(sdf.log)
        del asked[:]
        for n in (65, 82, 90, 97):
            rc, last = v(sdf, at(n), "sd", n, snap=sp2)
            check("sd card metered %.1f, NDIV %d -> OK (%s)" % (mhz(n), n, last), rc == 0 and last == "STAGE3_VERIFY sd %d OK" % n)
        check("sd verify: no write reached the card and the BAR0 was only asked for read-only", len(sdf.log) == n_log and asked and not any(asked))
        for st in ("s0", "s4"):
            rc, last = v(sdf, at(82), st, 82, snap=sp2)
            check("sd card checked as %s -> FAIL 1" % st, rc == 1 and "FAIL" in last)
        rc, last = v(f, at(82), "sd", 82)
        check("s4 card checked as sd -> FAIL 1", rc == 1 and "FAIL" in last)
        rc, last = v(S2.FakeBar0(), at(82), "sd", 82, snap=sp2)
        check("boot card checked as sd -> FAIL 1", rc == 1 and "FAIL" in last)
        for reg, val, uni, why in ((S2.MR2, 0x0020009E, True, "MR2 back to CL 21"), (S2.MR1, 0x0010008F, True, "MR1 back"), (S2.MR3, 0x003000E0, True, "MR3 back"),
                                   (S2.C1, 0x30A40395, True, "CONFIG1 back"), (0x9A0248, 0x0A1E7444, True, "0x9a0248 back to the V100 value"),
                                   (0x9A03E4, 0x00000004, True, "0x9a03e4 back"), (0x9A0394, 0x00002098, False, "0x9a0394 broadcast only")):
            g = S2.FakeBar0(dict(sdf.r))
            poke(g, reg, val, uni)
            rc, last = v(g, at(90), "sd", 90, snap=sp2)
            check("sd card, %s -> FAIL 1 (%s)" % (why, last[:70]), rc == 1 and "FAIL" in last)
        g = S2.FakeBar0(dict(sdf.r))
        g.r[S2.unicast(0x9A0250, 11)] = 0x0BB80081
        rc, last = v(g, at(90), "sd", 90, snap=sp2)
        check("sd card, one unicast 0x9a0250 copy at the V100 value -> FAIL 1", rc == 1 and "FAIL" in last)
        # k4 / k5 (2026-11-30, SCRIPT-SPEC-KB.md): fake cards in the k4 / k5 state (the 13 registers written through the fake, GEN by its model)
        def kcard(name):
            c = S2.FakeBar0()
            for reg_, val_ in sorted(S2.k_state_named(name).items()):
                if c.r.get(reg_) != val_:
                    c._store("wr", reg_, val_)
            c._apply_gen()
            return c
        k4f, k5f, kxf = kcard("k4"), kcard("k5"), kcard("kx")
        kyaf, kybf = kcard("kya"), kcard("kyb")
        KYA_RW = (S2.C2, S2.C3)
        KYB_RW = (S2.C0, 0x9A0248, 0x9A0250, 0x9A0394)
        check("setup: the kya fake card is k4 with the CONFIG2 / CONFIG3 rows of K6 (literal values), TIMING1_GEN 0x1a051218 by the model; it differs from k4, k5, kx, kyb, sd and boot",
              all(kyaf.r[r] == k4f.r[r] for r in S2.SD_REGS if r not in KYA_RW) and (kyaf.r[S2.C2], kyaf.r[S2.C3]) == (0x85120A11, 0x24002729)
              and kyaf.r[S2.G1] == 0x1A051218 and kyaf.r[S2.G0] == 0x28195038 and (kyaf.r[S2.G2] & 0xFFFFFF) == 0x060D12
              and all(any(kyaf.r[r] != c.r[r] for r in S2.SD_REGS) for c in (k4f, k5f, kxf, kybf, sdf, S2.FakeBar0())))
        check("setup: the kyb fake card is k4 with the CONFIG0 / 0x9a0248 / 0x9a0250 / 0x9a0394 rows of K6 (literal values), TIMING*_GEN the k4 values by the model; it differs from k4, k5, kx, kya, sd and boot",
              all(kybf.r[r] == k4f.r[r] for r in S2.SD_REGS if r not in KYB_RW) and (kybf.r[S2.C0], kybf.r[0x9A0248], kybf.r[0x9A0250], kybf.r[0x9A0394]) == (0x114F9537, 0x0A247444, 0x0BB80091, 0x000028C8)
              and (kybf.r[S2.G0], kybf.r[S2.G1], kybf.r[S2.G2]) == (k4f.r[S2.G0], k4f.r[S2.G1], k4f.r[S2.G2])
              and all(any(kybf.r[r] != c.r[r] for r in S2.SD_REGS) for c in (k4f, k5f, kxf, kyaf, sdf, S2.FakeBar0())))
        check("setup: the kx fake card is k4 with the six K6 rows (literal values), TIMING1_GEN 0x1a051218 by the model; CONFIG1 / MR2 / 0x9a03e4 / 0x9a0254 are k4's; it differs from k4, k5, sd and boot",
              all(kxf.r[r] == k4f.r[r] for r in S2.SD_REGS if r not in (S2.C0, S2.C2, S2.C3, 0x9A0248, 0x9A0250, 0x9A0394))
              and (kxf.r[S2.C0], kxf.r[S2.C2], kxf.r[S2.C3], kxf.r[0x9A0248], kxf.r[0x9A0250], kxf.r[0x9A0394]) == (0x114F9537, 0x85120A11, 0x24002729, 0x0A247444, 0x0BB80091, 0x000028C8)
              and kxf.r[S2.G1] == 0x1A051218 and kxf.r[S2.G0] == 0x28195038 and (kxf.r[S2.G2] & 0xFFFFFF) == 0x060D12
              and all(any(kxf.r[r] != c.r[r] for r in S2.SD_REGS) for c in (k4f, k5f, sdf, S2.FakeBar0())))
        check("setup: the k4 / k5 fake cards differ from boot, sd and each other",
              all(k4f.r[r] == S2.k_state_named("k4")[r] for r in S2.SD_REGS) and all(k5f.r[r] == S2.k_state_named("k5")[r] for r in S2.SD_REGS)
              and k4f.r[S2.MR1] == 0x00100092 and k4f.r[S2.MR2] == 0x0020009E and k5f.r[S2.MR2] == 0x002000BF and k5f.r[S2.C1] == 0x30C44419 and k4f.r[0x9A03E4] == 4)
        for st, fk in (("k4", k4f), ("k5", k5f), ("kx", kxf), ("kya", kyaf), ("kyb", kybf)):
            n_k = len(fk.log)
            del asked[:]
            for n in (65, 82, 88, 97):
                rc, last = v(fk, at(n), st, n, snap=sp2)
                check("%s card metered %.1f, NDIV %d -> OK (%s)" % (st, mhz(n), n, last), rc == 0 and last == "STAGE3_VERIFY %s %d OK" % (st, n))
            check("%s verify: no write reached the card and the BAR0 was only asked for read-only" % st, len(fk.log) == n_k and asked and not any(asked))
        for card, cname, st in ((k4f, "k4", "k5"), (k4f, "k4", "sd"), (k4f, "k4", "s0"), (k4f, "k4", "s4"), (k5f, "k5", "k4"), (k5f, "k5", "sd"),
                                (sdf, "sd", "k4"), (sdf, "sd", "k5"), (S2.FakeBar0(), "boot", "k4"), (S2.FakeBar0(), "boot", "k5"), (f, "s4", "k5"),
                                (kxf, "kx", "k4"), (kxf, "kx", "k5"), (kxf, "kx", "sd"), (kxf, "kx", "s0"), (kxf, "kx", "s4"), (k4f, "k4", "kx"), (k5f, "k5", "kx"),
                                (sdf, "sd", "kx"), (S2.FakeBar0(), "boot", "kx"), (f, "s4", "kx"),
                                (kyaf, "kya", "k4"), (kyaf, "kya", "k5"), (kyaf, "kya", "sd"), (kyaf, "kya", "s0"), (kyaf, "kya", "s4"), (kyaf, "kya", "kx"), (kyaf, "kya", "kyb"),
                                (kybf, "kyb", "k4"), (kybf, "kyb", "k5"), (kybf, "kyb", "sd"), (kybf, "kyb", "s0"), (kybf, "kyb", "s4"), (kybf, "kyb", "kx"), (kybf, "kyb", "kya"),
                                (k4f, "k4", "kya"), (k5f, "k5", "kya"), (kxf, "kx", "kya"), (sdf, "sd", "kya"), (S2.FakeBar0(), "boot", "kya"), (f, "s4", "kya"),
                                (k4f, "k4", "kyb"), (k5f, "k5", "kyb"), (kxf, "kx", "kyb"), (sdf, "sd", "kyb"), (S2.FakeBar0(), "boot", "kyb"), (f, "s4", "kyb")):
            rc, last = v(card, at(86), st, 86, snap=sp2)
            check("%s card checked as %s -> FAIL 1 (%s)" % (cname, st, last[:60]), rc == 1 and "FAIL" in last)
        for st, fk, reg, val, uni, why in (("k4", k4f, S2.MR1, 0x0010008F, True, "MR1 back"), ("k4", k4f, S2.C2, 0x850F0911, True, "CONFIG2 back"),
                                           ("k4", k4f, S2.MR3, 0x003000E0, False, "MR3 broadcast back"), ("k5", k5f, S2.MR2, 0x0020009E, True, "MR2 back to CL 21"),
                                           ("k5", k5f, 0x9A03E4, 0x00000004, True, "0x9a03e4 back"), ("k5", k5f, 0x9A0254, 0x0167574A, False, "0x9a0254 broadcast back"),
                                           ("kx", kxf, S2.C0, 0x144F9537, True, "CONFIG0 back to the k4 value (RP 20)"), ("kx", kxf, S2.C0, 0x144F9537, False, "CONFIG0 broadcast back"),
                                           ("kx", kxf, S2.C2, 0x85120911, True, "CONFIG2 back to the k4 value"), ("kx", kxf, S2.C3, 0x24002708, True, "CONFIG3 back to the k4 value"),
                                           ("kx", kxf, 0x9A0248, 0x0A1E7444, True, "0x9a0248 back"), ("kx", kxf, 0x9A0250, 0x0BB80081, False, "0x9a0250 broadcast back"),
                                           ("kx", kxf, 0x9A0394, 0x00002098, True, "0x9a0394 back"), ("kx", kxf, S2.C1, 0x30C44419, True, "CONFIG1 at the k5 value (CL 25)"),
                                           ("kx", kxf, S2.MR2, 0x002000BF, True, "MR2 at the k5 value"), ("kx", kxf, 0x9A03E4, 0x00000005, True, "0x9a03e4 at the k5 value"),
                                           ("kx", kxf, 0x9A0254, 0x01B09F4A, True, "0x9a0254 at the k5 value"), ("kx", kxf, S2.MR1, 0x0010008F, True, "MR1 back"),
                                           ("kya", kyaf, S2.C2, 0x85120911, True, "CONFIG2 back to the k4 value"), ("kya", kyaf, S2.C2, 0x85120911, False, "CONFIG2 broadcast back"),
                                           ("kya", kyaf, S2.C3, 0x24002708, True, "CONFIG3 back to the k4 value"), ("kya", kyaf, S2.C3, 0x24002708, False, "CONFIG3 broadcast back"),
                                           ("kya", kyaf, S2.C0, 0x114F9537, True, "CONFIG0 at the kyb value"), ("kya", kyaf, 0x9A0248, 0x0A247444, True, "0x9a0248 at the kyb value"),
                                           ("kya", kyaf, 0x9A0394, 0x000028C8, False, "0x9a0394 broadcast at the kyb value"), ("kya", kyaf, S2.C1, 0x30C44419, True, "CONFIG1 at the k5 value (CL 25)"),
                                           ("kya", kyaf, S2.MR2, 0x002000BF, True, "MR2 at the k5 value"), ("kya", kyaf, S2.MR1, 0x0010008F, True, "MR1 back"),
                                           ("kyb", kybf, S2.C0, 0x144F9537, True, "CONFIG0 back to the k4 value (RP 20)"), ("kyb", kybf, S2.C0, 0x144F9537, False, "CONFIG0 broadcast back"),
                                           ("kyb", kybf, 0x9A0248, 0x0A1E7444, True, "0x9a0248 back"), ("kyb", kybf, 0x9A0250, 0x0BB80081, False, "0x9a0250 broadcast back"),
                                           ("kyb", kybf, 0x9A0394, 0x00002098, True, "0x9a0394 back"), ("kyb", kybf, S2.C2, 0x85120A11, True, "CONFIG2 at the kya value"),
                                           ("kyb", kybf, S2.C3, 0x24002729, False, "CONFIG3 broadcast at the kya value"), ("kyb", kybf, S2.C1, 0x30C44419, True, "CONFIG1 at the k5 value (CL 25)"),
                                           ("kyb", kybf, 0x9A03E4, 0x00000005, True, "0x9a03e4 at the k5 value"), ("kyb", kybf, S2.MR1, 0x0010008F, True, "MR1 back"),
                                           ("kyb", kybf, S2.G1, 0x1A051218, True, "TIMING1_GEN at the kya value (the GEN model of kyb says the k4 value)")):
            g = S2.FakeBar0(dict(fk.r))
            poke(g, reg, val, uni)
            rc, last = v(g, at(88), st, 88, snap=sp2)
            check("%s card, %s -> FAIL 1 (%s)" % (st, why, last[:70]), rc == 1 and "FAIL" in last)
        g = S2.FakeBar0(dict(k4f.r))
        g.r[S2.unicast(S2.C0, 5)] = S2.K_BOOT[S2.C0]
        rc, last = v(g, at(88), "k4", 88, snap=sp2)
        check("k4 card, one unicast CONFIG0 copy at the boot value -> FAIL 1", rc == 1 and "FAIL" in last)
        rc, last = v(k4f, at(88), "k4", 87, snap=sp2)
        check("k4 card metered at 88, asked for 87 -> not OK (%s)" % last[:60], rc != 0 and "FAIL" in last)
        rc, last = v(k4f, at(88, ecc="Enabled"), "k4", 88, snap=sp2)
        check("k4 card with ECC on -> precondition 12 (%s)" % last[:60], rc == S2.EXIT_PRECONDITION and "FAIL precondition" in last)
        g = S2.FakeBar0(dict(kxf.r))
        poke(g, S2.G1, 0x1A051118)
        rc, last = v(g, at(88), "kx", 88, snap=sp2)
        check("kx card, TIMING1_GEN at the k4 value 0x1a051118 -> FAIL 1 (the GEN model of kx says 0x1a051218)", rc == 1 and "FAIL" in last)
        rc, last = v(kxf, at(88), "kx", 87, snap=sp2)
        check("kx card metered at 88, asked for 87 -> not OK (%s)" % last[:60], rc != 0 and "FAIL" in last)
        rc, last = v(kxf, at(88, ecc="Enabled"), "kx", 88, snap=sp2)
        check("kx card with ECC on -> precondition 12 (%s)" % last[:60], rc == S2.EXIT_PRECONDITION and "FAIL precondition" in last)
        g = S2.FakeBar0(dict(kyaf.r))
        poke(g, S2.G1, 0x1A051118)
        rc, last = v(g, at(88), "kya", 88, snap=sp2)
        check("kya card, TIMING1_GEN at the k4 value 0x1a051118 -> FAIL 1 (the GEN model of kya says 0x1a051218)", rc == 1 and "FAIL" in last)
        for st, fk in (("kya", kyaf), ("kyb", kybf)):
            rc, last = v(fk, at(88), st, 87, snap=sp2)
            check("%s card metered at 88, asked for 87 -> not OK (%s)" % (st, last[:60]), rc != 0 and "FAIL" in last)
            rc, last = v(fk, at(88, ecc="Enabled"), st, 88, snap=sp2)
            check("%s card with ECC on -> precondition 12 (%s)" % (st, last[:60]), rc == S2.EXIT_PRECONDITION and "FAIL precondition" in last)
            g = S2.FakeBar0(dict(fk.r))
            g.r[S2.unicast(S2.C2 if st == "kya" else S2.C0, 5)] = S2.K_BOOT[S2.C2 if st == "kya" else S2.C0]
            rc, last = v(g, at(88), st, 88, snap=sp2)
            check("%s card, one unicast %s copy at the boot value -> FAIL 1" % (st, "CONFIG2" if st == "kya" else "CONFIG0"), rc == 1 and "FAIL" in last)
        # kza .. kze (SCRIPT-SPEC-KZ.md): k4 with one part of the four kyb rows each; the literal values are written here
        KZ_NAMES = ("kza", "kzb", "kzc", "kzd", "kze")
        KZ_LITROWS = {"kza": ((S2.C0, 0x114F9537),), "kzb": ((0x9A0248, 0x0A247444), (0x9A0250, 0x0BB80091), (0x9A0394, 0x000028C8)),
                      "kzc": ((0x9A0248, 0x0A247444),), "kzd": ((0x9A0250, 0x0BB80091),), "kze": ((0x9A0394, 0x000028C8),)}
        KZ_K4VAL = {S2.C0: 0x144F9537, 0x9A0248: 0x0A1E7444, 0x9A0250: 0x0BB80081, 0x9A0394: 0x00002098}
        kzf = {n_: kcard(n_) for n_ in KZ_NAMES}
        check("setup: the kza .. kze fake cards are k4 with their rows of kyb only (literal values), TIMING*_GEN the k4 values by the model; each differs from k4, k5, kx, kya, kyb, sd, boot and the other four",
              all(all(kzf[n_].r[r] == k4f.r[r] for r in S2.SD_REGS if r not in dict(KZ_LITROWS[n_])) and all(kzf[n_].r[r_] == v_ for r_, v_ in KZ_LITROWS[n_])
                  and (kzf[n_].r[S2.G0], kzf[n_].r[S2.G1], kzf[n_].r[S2.G2]) == (k4f.r[S2.G0], k4f.r[S2.G1], k4f.r[S2.G2])
                  and all(any(kzf[n_].r[r] != c.r[r] for r in S2.SD_REGS) for c in (k4f, k5f, kxf, kyaf, kybf, sdf, S2.FakeBar0()) + tuple(kzf[m_] for m_ in KZ_NAMES if m_ != n_))
                  for n_ in KZ_NAMES))
        for st, fk in tuple((n_, kzf[n_]) for n_ in KZ_NAMES):
            n_k = len(fk.log)
            del asked[:]
            for n in (65, 82, 88, 97):
                rc, last = v(fk, at(n), st, n, snap=sp2)
                check("%s card metered %.1f, NDIV %d -> OK (%s)" % (st, mhz(n), n, last), rc == 0 and last == "STAGE3_VERIFY %s %d OK" % (st, n))
            check("%s verify: no write reached the card and the BAR0 was only asked for read-only" % st, len(fk.log) == n_k and asked and not any(asked))
        for n_ in KZ_NAMES:
            for cname, card in (("k4", k4f), ("k5", k5f), ("sd", sdf), ("boot", S2.FakeBar0()), ("s4", f), ("kx", kxf), ("kya", kyaf), ("kyb", kybf)):
                rc, last = v(card, at(86), n_, 86, snap=sp2)
                check("%s card checked as %s -> FAIL 1 (%s)" % (cname, n_, last[:60]), rc == 1 and "FAIL" in last)
            for st in ("k4", "k5", "sd", "s0", "s4", "kx", "kya", "kyb") + tuple(m_ for m_ in KZ_NAMES if m_ != n_):
                rc, last = v(kzf[n_], at(86), st, 86, snap=sp2)
                check("%s card checked as %s -> FAIL 1 (%s)" % (n_, st, last[:60]), rc == 1 and "FAIL" in last)
            for reg_, val_ in KZ_LITROWS[n_]:
                for uni_ in (True, False):
                    g = S2.FakeBar0(dict(kzf[n_].r))
                    poke(g, reg_, KZ_K4VAL[reg_], uni_)
                    rc, last = v(g, at(88), n_, 88, snap=sp2)
                    check("%s card, %06x back to the k4 value (%s) -> FAIL 1 (%s)" % (n_, reg_, "all 16 unicast copies and the broadcast" if uni_ else "broadcast only", last[:50]), rc == 1 and "FAIL" in last)
            for reg_, val_ in KZ_K4VAL.items():
                if reg_ in dict(KZ_LITROWS[n_]):
                    continue
                g = S2.FakeBar0(dict(kzf[n_].r))
                poke(g, reg_, {S2.C0: 0x114F9537, 0x9A0248: 0x0A247444, 0x9A0250: 0x0BB80091, 0x9A0394: 0x000028C8}[reg_], True)
                rc, last = v(g, at(88), n_, 88, snap=sp2)
                check("%s card, %06x at the K6 value (a row of another kz hand) -> FAIL 1 (%s)" % (n_, reg_, last[:50]), rc == 1 and "FAIL" in last)
            for reg_, val_, why_ in ((S2.C2, 0x85120A11, "CONFIG2 at the kya value"), (S2.C3, 0x24002729, "CONFIG3 at the kya value"), (S2.C1, 0x30C44419, "CONFIG1 at the k5 value (CL 25)"),
                                     (S2.MR2, 0x002000BF, "MR2 at the k5 value"), (0x9A03E4, 0x00000005, "0x9a03e4 at the k5 value"), (S2.MR1, 0x0010008F, "MR1 back")):
                g = S2.FakeBar0(dict(kzf[n_].r))
                poke(g, reg_, val_, True)
                rc, last = v(g, at(88), n_, 88, snap=sp2)
                check("%s card, %s -> FAIL 1 (%s)" % (n_, why_, last[:50]), rc == 1 and "FAIL" in last)
            g = S2.FakeBar0(dict(kzf[n_].r))
            poke(g, S2.G1, 0x1A051218)
            rc, last = v(g, at(88), n_, 88, snap=sp2)
            check("%s card, TIMING1_GEN at the kx value 0x1a051218 -> FAIL 1 (the GEN model of %s says the k4 value)" % (n_, n_), rc == 1 and "FAIL" in last)
            g = S2.FakeBar0(dict(kzf[n_].r))
            g.r[S2.unicast(KZ_LITROWS[n_][0][0], 5)] = S2.K_BOOT[KZ_LITROWS[n_][0][0]]
            rc, last = v(g, at(88), n_, 88, snap=sp2)
            check("%s card, one unicast %06x copy at the boot value -> FAIL 1" % (n_, KZ_LITROWS[n_][0][0]), rc == 1 and "FAIL" in last)
            rc, last = v(kzf[n_], at(88), n_, 87, snap=sp2)
            check("%s card metered at 88, asked for 87 -> not OK (%s)" % (n_, last[:60]), rc != 0 and "FAIL" in last)
            rc, last = v(kzf[n_], at(88, ecc="Enabled"), n_, 88, snap=sp2)
            check("%s card with ECC on -> precondition 12 (%s)" % (n_, last[:60]), rc == S2.EXIT_PRECONDITION and "FAIL precondition" in last)
        for bad in ("KZA", "kza ", "kzapb", "KZB", "kzb ", "kzbpb", "KZC", "kzcpb", "KZD", "kzdpb", "KZE", "kze ", "kzepb", "kzf", "kz", " kza", "kza,kzb"):
            rc, last = v(k4f, at(88), bad, 88, snap=sp2)
            check("stage %r -> usage 2" % bad, rc == 2)
        # kwa, kwb, kwc (SCRIPT-SPEC-KW.md): k4 with 0x9a0394 alone at a value of its own; the literal values are written here
        KW_NAMES = ("kwa", "kwb", "kwc")
        KW_LITROWS = {"kwa": ((0x9A0394, 0x000020C8),), "kwb": ((0x9A0394, 0x00002898),), "kwc": ((0x9A0394, 0x000024B0),)}
        KW_K4VAL = 0x00002098
        KW_ZVAL = 0x000028C8
        kwf = {n_: kcard(n_) for n_ in KW_NAMES}
        check("setup: the kwa, kwb, kwc fake cards are k4 with 0x9a0394 = 0x20c8 / 0x2898 / 0x24b0 only (literal values), TIMING*_GEN the k4 values by the model; each differs from k4, k5, kx, kya, kyb, kza .. kze, sd, boot and the other two",
              all(all(kwf[n_].r[r] == k4f.r[r] for r in S2.SD_REGS if r != 0x9A0394) and kwf[n_].r[0x9A0394] == KW_LITROWS[n_][0][1]
                  and (kwf[n_].r[S2.G0], kwf[n_].r[S2.G1], kwf[n_].r[S2.G2]) == (k4f.r[S2.G0], k4f.r[S2.G1], k4f.r[S2.G2])
                  and all(any(kwf[n_].r[r] != c.r[r] for r in S2.SD_REGS) for c in (k4f, k5f, kxf, kyaf, kybf, sdf, S2.FakeBar0()) + tuple(kzf[m_] for m_ in KZ_NAMES) + tuple(kwf[m_] for m_ in KW_NAMES if m_ != n_))
                  for n_ in KW_NAMES))
        for st, fk in tuple((n_, kwf[n_]) for n_ in KW_NAMES):
            n_k = len(fk.log)
            del asked[:]
            for n in (65, 82, 88, 97):
                rc, last = v(fk, at(n), st, n, snap=sp2)
                check("%s card metered %.1f, NDIV %d -> OK (%s)" % (st, mhz(n), n, last), rc == 0 and last == "STAGE3_VERIFY %s %d OK" % (st, n))
            check("%s verify: no write reached the card and the BAR0 was only asked for read-only" % st, len(fk.log) == n_k and asked and not any(asked))
        for n_ in KW_NAMES:
            for cname, card in (("k4", k4f), ("k5", k5f), ("sd", sdf), ("boot", S2.FakeBar0()), ("s4", f), ("kx", kxf), ("kya", kyaf), ("kyb", kybf)) + tuple((m_, kzf[m_]) for m_ in KZ_NAMES):
                rc, last = v(card, at(86), n_, 86, snap=sp2)
                check("%s card checked as %s -> FAIL 1 (%s)" % (cname, n_, last[:60]), rc == 1 and "FAIL" in last)
            for st in ("k4", "k5", "sd", "s0", "s4", "kx", "kya", "kyb") + KZ_NAMES + tuple(m_ for m_ in KW_NAMES if m_ != n_):
                rc, last = v(kwf[n_], at(86), st, 86, snap=sp2)
                check("%s card checked as %s -> FAIL 1 (%s)" % (n_, st, last[:60]), rc == 1 and "FAIL" in last)
            for uni_ in (True, False):
                g = S2.FakeBar0(dict(kwf[n_].r))
                poke(g, 0x9A0394, KW_K4VAL, uni_)
                rc, last = v(g, at(88), n_, 88, snap=sp2)
                check("%s card, 0x9a0394 back to the k4 value 0x2098 (%s) -> FAIL 1 (%s)" % (n_, "all 16 unicast copies and the broadcast" if uni_ else "broadcast only", last[:50]), rc == 1 and "FAIL" in last)
            for val_ in (KW_ZVAL,) + tuple(x_[0][1] for m_, x_ in KW_LITROWS.items() if m_ != n_):
                for uni_ in (True, False):
                    g = S2.FakeBar0(dict(kwf[n_].r))
                    poke(g, 0x9A0394, val_, uni_)
                    rc, last = v(g, at(88), n_, 88, snap=sp2)
                    check("%s card, 0x9a0394 at %08x (kze's K6 value or another kw hand's) (%s) -> FAIL 1 (%s)" % (n_, val_, "all 16 unicast copies and the broadcast" if uni_ else "broadcast only", last[:50]), rc == 1 and "FAIL" in last)
            for reg_, val_ in ((S2.C0, 0x114F9537), (0x9A0248, 0x0A247444), (0x9A0250, 0x0BB80091)):
                g = S2.FakeBar0(dict(kwf[n_].r))
                poke(g, reg_, val_, True)
                rc, last = v(g, at(88), n_, 88, snap=sp2)
                check("%s card, %06x at the K6 value (a row of a kz hand) -> FAIL 1 (%s)" % (n_, reg_, last[:50]), rc == 1 and "FAIL" in last)
            for reg_, val_, why_ in ((S2.C2, 0x85120A11, "CONFIG2 at the kya value"), (S2.C3, 0x24002729, "CONFIG3 at the kya value"), (S2.C1, 0x30C44419, "CONFIG1 at the k5 value (CL 25)"),
                                     (S2.MR2, 0x002000BF, "MR2 at the k5 value"), (0x9A03E4, 0x00000005, "0x9a03e4 at the k5 value"), (S2.MR1, 0x0010008F, "MR1 back")):
                g = S2.FakeBar0(dict(kwf[n_].r))
                poke(g, reg_, val_, True)
                rc, last = v(g, at(88), n_, 88, snap=sp2)
                check("%s card, %s -> FAIL 1 (%s)" % (n_, why_, last[:50]), rc == 1 and "FAIL" in last)
            g = S2.FakeBar0(dict(kwf[n_].r))
            poke(g, S2.G1, 0x1A051218)
            rc, last = v(g, at(88), n_, 88, snap=sp2)
            check("%s card, TIMING1_GEN at the kx value 0x1a051218 -> FAIL 1 (the GEN model of %s says the k4 value)" % (n_, n_), rc == 1 and "FAIL" in last)
            g = S2.FakeBar0(dict(kwf[n_].r))
            g.r[S2.unicast(0x9A0394, 5)] = S2.K_BOOT[0x9A0394]
            rc, last = v(g, at(88), n_, 88, snap=sp2)
            check("%s card, one unicast 9a0394 copy at the boot value -> FAIL 1" % n_, rc == 1 and "FAIL" in last)
            rc, last = v(kwf[n_], at(88), n_, 87, snap=sp2)
            check("%s card metered at 88, asked for 87 -> not OK (%s)" % (n_, last[:60]), rc != 0 and "FAIL" in last)
            rc, last = v(kwf[n_], at(88, ecc="Enabled"), n_, 88, snap=sp2)
            check("%s card with ECC on -> precondition 12 (%s)" % (n_, last[:60]), rc == S2.EXIT_PRECONDITION and "FAIL precondition" in last)
        for bad in ("KWA", "kwa ", "kwapb", "KWB", "kwb ", "kwbpb", "KWC", "kwcpb", "kwd", "kw", " kwa", "kwa,kwb", "kwab", "kzf"):
            rc, last = v(k4f, at(88), bad, 88, snap=sp2)
            check("stage %r -> usage 2" % bad, rc == 2)
        # kwa, kwb, kwc (SCRIPT-SPEC-KV.md): k4 with 0x9a0394 alone at a value of its own; the literal values are written here
        KV_NAMES = ("kva", "kvb", "kvc", "kvd", "kve", "kvf")
        KV_LITROWS = {"kva": ((0x9A0394, 0x00002088),), "kvb": ((0x9A0394, 0x00002090),), "kvc": ((0x9A0394, 0x000020A0),), "kvd": ((0x9A0394, 0x000020A8),), "kve": ((0x9A0394, 0x000020B8),), "kvf": ((0x9A0394, 0x000020C0),)}
        KV_K4VAL = 0x00002098
        KV_ZVAL = 0x000028C8
        kvf = {n_: kcard(n_) for n_ in KV_NAMES}
        check("setup: the kva .. kvf fake cards are k4 with 0x9a0394 = 0x2088 / 0x2090 / 0x20a0 / 0x20a8 / 0x20b8 / 0x20c0 only (literal values), TIMING*_GEN the k4 values by the model; each differs from k4, k5, kx, kya, kyb, kza .. kze, sd, boot kwa .. kwc and the other five",
              all(all(kvf[n_].r[r] == k4f.r[r] for r in S2.SD_REGS if r != 0x9A0394) and kvf[n_].r[0x9A0394] == KV_LITROWS[n_][0][1]
                  and (kvf[n_].r[S2.G0], kvf[n_].r[S2.G1], kvf[n_].r[S2.G2]) == (k4f.r[S2.G0], k4f.r[S2.G1], k4f.r[S2.G2])
                  and all(any(kvf[n_].r[r] != c.r[r] for r in S2.SD_REGS) for c in (k4f, k5f, kxf, kyaf, kybf, sdf, S2.FakeBar0()) + tuple(kzf[m_] for m_ in KZ_NAMES) + tuple(kwf[m_] for m_ in KW_NAMES) + tuple(kvf[m_] for m_ in KV_NAMES if m_ != n_))
                  for n_ in KV_NAMES))
        for st, fk in tuple((n_, kvf[n_]) for n_ in KV_NAMES):
            n_k = len(fk.log)
            del asked[:]
            for n in (65, 82, 88, 97):
                rc, last = v(fk, at(n), st, n, snap=sp2)
                check("%s card metered %.1f, NDIV %d -> OK (%s)" % (st, mhz(n), n, last), rc == 0 and last == "STAGE3_VERIFY %s %d OK" % (st, n))
            check("%s verify: no write reached the card and the BAR0 was only asked for read-only" % st, len(fk.log) == n_k and asked and not any(asked))
        for n_ in KV_NAMES:
            for cname, card in (("k4", k4f), ("k5", k5f), ("sd", sdf), ("boot", S2.FakeBar0()), ("s4", f), ("kx", kxf), ("kya", kyaf), ("kyb", kybf)) + tuple((m_, kzf[m_]) for m_ in KZ_NAMES) + tuple((m_, kwf[m_]) for m_ in KW_NAMES):
                rc, last = v(card, at(86), n_, 86, snap=sp2)
                check("%s card checked as %s -> FAIL 1 (%s)" % (cname, n_, last[:60]), rc == 1 and "FAIL" in last)
            for st in ("k4", "k5", "sd", "s0", "s4", "kx", "kya", "kyb") + KZ_NAMES + KW_NAMES + tuple(m_ for m_ in KV_NAMES if m_ != n_):
                rc, last = v(kvf[n_], at(86), st, 86, snap=sp2)
                check("%s card checked as %s -> FAIL 1 (%s)" % (n_, st, last[:60]), rc == 1 and "FAIL" in last)
            for uni_ in (True, False):
                g = S2.FakeBar0(dict(kvf[n_].r))
                poke(g, 0x9A0394, KV_K4VAL, uni_)
                rc, last = v(g, at(88), n_, 88, snap=sp2)
                check("%s card, 0x9a0394 back to the k4 value 0x2098 (%s) -> FAIL 1 (%s)" % (n_, "all 16 unicast copies and the broadcast" if uni_ else "broadcast only", last[:50]), rc == 1 and "FAIL" in last)
            for val_ in (KV_ZVAL,) + tuple(x_[0][1] for m_, x_ in KW_LITROWS.items()) + tuple(x_[0][1] for m_, x_ in KV_LITROWS.items() if m_ != n_):
                for uni_ in (True, False):
                    g = S2.FakeBar0(dict(kvf[n_].r))
                    poke(g, 0x9A0394, val_, uni_)
                    rc, last = v(g, at(88), n_, 88, snap=sp2)
                    check("%s card, 0x9a0394 at %08x (kze's K6 value, a kw hand's or another kv hand's) (%s) -> FAIL 1 (%s)" % (n_, val_, "all 16 unicast copies and the broadcast" if uni_ else "broadcast only", last[:50]), rc == 1 and "FAIL" in last)
            for reg_, val_ in ((S2.C0, 0x114F9537), (0x9A0248, 0x0A247444), (0x9A0250, 0x0BB80091)):
                g = S2.FakeBar0(dict(kvf[n_].r))
                poke(g, reg_, val_, True)
                rc, last = v(g, at(88), n_, 88, snap=sp2)
                check("%s card, %06x at the K6 value (a row of a kz hand) -> FAIL 1 (%s)" % (n_, reg_, last[:50]), rc == 1 and "FAIL" in last)
            for reg_, val_, why_ in ((S2.C2, 0x85120A11, "CONFIG2 at the kya value"), (S2.C3, 0x24002729, "CONFIG3 at the kya value"), (S2.C1, 0x30C44419, "CONFIG1 at the k5 value (CL 25)"),
                                     (S2.MR2, 0x002000BF, "MR2 at the k5 value"), (0x9A03E4, 0x00000005, "0x9a03e4 at the k5 value"), (S2.MR1, 0x0010008F, "MR1 back")):
                g = S2.FakeBar0(dict(kvf[n_].r))
                poke(g, reg_, val_, True)
                rc, last = v(g, at(88), n_, 88, snap=sp2)
                check("%s card, %s -> FAIL 1 (%s)" % (n_, why_, last[:50]), rc == 1 and "FAIL" in last)
            g = S2.FakeBar0(dict(kvf[n_].r))
            poke(g, S2.G1, 0x1A051218)
            rc, last = v(g, at(88), n_, 88, snap=sp2)
            check("%s card, TIMING1_GEN at the kx value 0x1a051218 -> FAIL 1 (the GEN model of %s says the k4 value)" % (n_, n_), rc == 1 and "FAIL" in last)
            g = S2.FakeBar0(dict(kvf[n_].r))
            g.r[S2.unicast(0x9A0394, 5)] = S2.K_BOOT[0x9A0394]
            rc, last = v(g, at(88), n_, 88, snap=sp2)
            check("%s card, one unicast 9a0394 copy at the boot value -> FAIL 1" % n_, rc == 1 and "FAIL" in last)
            rc, last = v(kvf[n_], at(88), n_, 87, snap=sp2)
            check("%s card metered at 88, asked for 87 -> not OK (%s)" % (n_, last[:60]), rc != 0 and "FAIL" in last)
            rc, last = v(kvf[n_], at(88, ecc="Enabled"), n_, 88, snap=sp2)
            check("%s card with ECC on -> precondition 12 (%s)" % (n_, last[:60]), rc == S2.EXIT_PRECONDITION and "FAIL precondition" in last)
        for n_ in KW_NAMES:
            for st in KV_NAMES:
                rc, last = v(kwf[n_], at(86), st, 86, snap=sp2)
                check("%s card checked as %s -> FAIL 1 (%s)" % (n_, st, last[:60]), rc == 1 and "FAIL" in last)
        for bad in ("KVA", "kva ", "kvapb", "KVB", "kvb ", "kvbpb", "KVC", "kvcpb", "KVD", "kvdpb", "KVE", "kvepb", "KVF", "kvf ", "kvfpb", "kvg", "kv", " kva", "kva,kvb", "kvab", "kwd"):
            rc, last = v(k4f, at(88), bad, 88, snap=sp2)
            check("stage %r -> usage 2" % bad, rc == 2)
        # kuc (SCRIPT-SPEC-KU.md): k4 with CONFIG0 = 0x114F9537 (kza's row) and 0x9a0394 = 0x000020A0 (kvc's row)
        KUC_C0, KUC_V394 = 0x114F9537, 0x000020A0
        KUC_NOT = ((S2.C0, 0x144F9537), (S2.C0, 0x124F9537), (S2.C0, 0x104F9537), (S2.C0, 0x114F9536), (S2.C0, 0x094F9537), (S2.C0, 0xFFFFFFFF), (S2.C0, 0))
        kucf = kcard("kuc")
        kuc_others = (k4f, k5f, kxf, kyaf, kybf, sdf, S2.FakeBar0()) + tuple(kzf[m_] for m_ in KZ_NAMES) + tuple(kwf[m_] for m_ in KW_NAMES) + tuple(kvf[m_] for m_ in KV_NAMES)
        check("setup: the kuc fake card is k4 with CONFIG0 = 0x114f9537 and 0x9a0394 = 0x20a0 only (literal values), TIMING*_GEN the k4 values by the model; it differs from k4, k5, kx, kya, kyb, sd, boot, kza .. kze, kwa .. kwc and kva .. kvf (kza has CONFIG0 only, kvc has 0x9a0394 only)",
              all(kucf.r[r] == k4f.r[r] for r in S2.SD_REGS if r not in (S2.C0, 0x9A0394)) and kucf.r[S2.C0] == KUC_C0 and kucf.r[0x9A0394] == KUC_V394
              and (kucf.r[S2.G0], kucf.r[S2.G1], kucf.r[S2.G2]) == (k4f.r[S2.G0], k4f.r[S2.G1], k4f.r[S2.G2])
              and all(any(kucf.r[r] != c.r[r] for r in S2.SD_REGS) for c in kuc_others)
              and sum(1 for r in S2.SD_REGS if kucf.r[r] != kzf["kza"].r[r]) == 1 and sum(1 for r in S2.SD_REGS if kucf.r[r] != kvf["kvc"].r[r]) == 1)
        n_k = len(kucf.log)
        del asked[:]
        for n in (65, 82, 88, 97):
            rc, last = v(kucf, at(n), "kuc", n, snap=sp2)
            check("kuc card metered %.1f, NDIV %d -> OK (%s)" % (mhz(n), n, last), rc == 0 and last == "STAGE3_VERIFY kuc %d OK" % n)
        check("kuc verify: no write reached the card and the BAR0 was only asked for read-only", len(kucf.log) == n_k and asked and not any(asked))
        for cname, card in (("k4", k4f), ("k5", k5f), ("sd", sdf), ("boot", S2.FakeBar0()), ("s4", f), ("kx", kxf), ("kya", kyaf), ("kyb", kybf)) + tuple((m_, kzf[m_]) for m_ in KZ_NAMES) + tuple((m_, kwf[m_]) for m_ in KW_NAMES) + tuple((m_, kvf[m_]) for m_ in KV_NAMES):
            rc, last = v(card, at(86), "kuc", 86, snap=sp2)
            check("%s card checked as kuc -> FAIL 1 (%s)" % (cname, last[:60]), rc == 1 and "FAIL" in last)
        for st in ("k4", "k5", "sd", "s0", "s4", "kx", "kya", "kyb") + KZ_NAMES + KW_NAMES + KV_NAMES:
            rc, last = v(kucf, at(86), st, 86, snap=sp2)
            check("kuc card checked as %s -> FAIL 1 (%s)" % (st, last[:60]), rc == 1 and "FAIL" in last)
        for uni_ in (True, False):
            g = S2.FakeBar0(dict(kucf.r))
            poke(g, S2.C0, 0x144F9537, uni_)
            rc, last = v(g, at(88), "kuc", 88, snap=sp2)
            check("kuc card, CONFIG0 back to the k4 value 0x144f9537 (the card is kvc) (%s) -> FAIL 1 (%s)" % ("all 16 unicast copies and the broadcast" if uni_ else "broadcast only", last[:50]), rc == 1 and "FAIL" in last)
            g = S2.FakeBar0(dict(kucf.r))
            poke(g, 0x9A0394, 0x00002098, uni_)
            rc, last = v(g, at(88), "kuc", 88, snap=sp2)
            check("kuc card, 0x9a0394 back to the k4 value 0x2098 (the card is kza) (%s) -> FAIL 1 (%s)" % ("all 16 unicast copies and the broadcast" if uni_ else "broadcast only", last[:50]), rc == 1 and "FAIL" in last)
        for reg_, val_ in KUC_NOT[1:]:
            for uni_ in (True, False):
                g = S2.FakeBar0(dict(kucf.r))
                poke(g, reg_, val_, uni_)
                rc, last = v(g, at(88), "kuc", 88, snap=sp2)
                check("kuc card, CONFIG0 at %08x (%s) -> FAIL 1 (%s)" % (val_, "all 16 unicast copies and the broadcast" if uni_ else "broadcast only", last[:50]), rc == 1 and "FAIL" in last)
        for val_ in (0x000028C8,) + tuple(x_[0][1] for m_, x_ in KW_LITROWS.items()) + tuple(x_[0][1] for m_, x_ in KV_LITROWS.items() if m_ != "kvc"):
            for uni_ in (True, False):
                g = S2.FakeBar0(dict(kucf.r))
                poke(g, 0x9A0394, val_, uni_)
                rc, last = v(g, at(88), "kuc", 88, snap=sp2)
                check("kuc card, 0x9a0394 at %08x (kze's K6 value, a kw hand's or a kv hand's other than kvc) (%s) -> FAIL 1 (%s)" % (val_, "all 16 unicast copies and the broadcast" if uni_ else "broadcast only", last[:50]), rc == 1 and "FAIL" in last)
        for reg_, val_ in ((0x9A0248, 0x0A247444), (0x9A0250, 0x0BB80091)):
            g = S2.FakeBar0(dict(kucf.r))
            poke(g, reg_, val_, True)
            rc, last = v(g, at(88), "kuc", 88, snap=sp2)
            check("kuc card, %06x at the K6 value (a row of a kz hand) -> FAIL 1 (%s)" % (reg_, last[:50]), rc == 1 and "FAIL" in last)
        for reg_, val_, why_ in ((S2.C2, 0x85120A11, "CONFIG2 at the kya value"), (S2.C3, 0x24002729, "CONFIG3 at the kya value"), (S2.C1, 0x30C44419, "CONFIG1 at the k5 value (CL 25)"),
                                 (S2.MR2, 0x002000BF, "MR2 at the k5 value"), (0x9A03E4, 0x00000005, "0x9a03e4 at the k5 value"), (S2.MR1, 0x0010008F, "MR1 back")):
            g = S2.FakeBar0(dict(kucf.r))
            poke(g, reg_, val_, True)
            rc, last = v(g, at(88), "kuc", 88, snap=sp2)
            check("kuc card, %s -> FAIL 1 (%s)" % (why_, last[:50]), rc == 1 and "FAIL" in last)
        g = S2.FakeBar0(dict(kucf.r))
        poke(g, S2.G1, 0x1A051218)
        rc, last = v(g, at(88), "kuc", 88, snap=sp2)
        check("kuc card, TIMING1_GEN at the kx value 0x1a051218 -> FAIL 1 (the GEN model of kuc says the k4 value)", rc == 1 and "FAIL" in last)
        for reg_ in (S2.C0, 0x9A0394):
            g = S2.FakeBar0(dict(kucf.r))
            g.r[S2.unicast(reg_, 5)] = S2.K_BOOT[reg_]
            rc, last = v(g, at(88), "kuc", 88, snap=sp2)
            check("kuc card, one unicast %06x copy at the boot value -> FAIL 1" % reg_, rc == 1 and "FAIL" in last)
        rc, last = v(kucf, at(88), "kuc", 87, snap=sp2)
        check("kuc card metered at 88, asked for 87 -> not OK (%s)" % last[:60], rc != 0 and "FAIL" in last)
        rc, last = v(kucf, at(88, ecc="Enabled"), "kuc", 88, snap=sp2)
        check("kuc card with ECC on -> precondition 12 (%s)" % last[:60], rc == S2.EXIT_PRECONDITION and "FAIL precondition" in last)
        for bad in ("KUC", "kuc ", "kucpb", "kud", "ku", " kuc", "kuc,kvc", "kucc", "kvc,kuc"):
            rc, last = v(k4f, at(88), bad, 88, snap=sp2)
            check("stage %r -> usage 2" % bad, rc == 2)
        # kd5 / kd3 (SCRIPT-SPEC-KD2.md), kd6 / kd7 (SCRIPT-SPEC-KD3.md): kuc with MR1 = 0x001000B2 (OP7:5 = 5) / 0x00100072 (3) / 0x001000D2 (6) / 0x001000F2 (7)
        KD_NAMES = ("kd5", "kd3", "kd6", "kd7")
        KD_MR1 = {"kd5": 0x001000B2, "kd3": 0x00100072, "kd6": 0x001000D2, "kd7": 0x001000F2}
        kdf = {n_: kcard(n_) for n_ in KD_NAMES}
        kd_others = (k4f, k5f, kxf, kyaf, kybf, sdf, S2.FakeBar0(), kucf) + tuple(kzf[m_] for m_ in KZ_NAMES) + tuple(kwf[m_] for m_ in KW_NAMES) + tuple(kvf[m_] for m_ in KV_NAMES)
        check("setup: the kd5 / kd3 / kd6 / kd7 fake cards are kuc with MR1 = 0x001000b2 / 0x00100072 / 0x001000d2 / 0x001000f2 only (literal values), TIMING*_GEN the k4 values by the model; each differs from k4, k5, kx, kya, kyb, sd, boot, kza .. kze, kwa .. kwc, kva .. kvf, kuc and from the other three in the MR1 word",
              all(all(kdf[n_].r[r] == kucf.r[r] for r in S2.SD_REGS if r != S2.MR1) and kdf[n_].r[S2.MR1] == KD_MR1[n_] and kucf.r[S2.MR1] == 0x00100092
                  and (kdf[n_].r[S2.G0], kdf[n_].r[S2.G1], kdf[n_].r[S2.G2]) == (k4f.r[S2.G0], k4f.r[S2.G1], k4f.r[S2.G2])
                  and all(any(kdf[n_].r[r] != c.r[r] for r in S2.SD_REGS) for c in kd_others + tuple(kdf[m_] for m_ in KD_NAMES if m_ != n_))
                  and sum(1 for r in S2.SD_REGS if kdf[n_].r[r] != kucf.r[r]) == 1 for n_ in KD_NAMES)
              and all(sum(1 for r in S2.SD_REGS if kdf[a_].r[r] != kdf[b_].r[r]) == 1 for a_ in KD_NAMES for b_ in KD_NAMES if a_ != b_))
        for n_ in KD_NAMES:
            n_k = len(kdf[n_].log)
            del asked[:]
            for n in (65, 82, 88, 97):
                rc, last = v(kdf[n_], at(n), n_, n, snap=sp2)
                check("%s card metered %.1f, NDIV %d -> OK (%s)" % (n_, mhz(n), n, last), rc == 0 and last == "STAGE3_VERIFY %s %d OK" % (n_, n))
            check("%s verify: no write reached the card and the BAR0 was only asked for read-only" % n_, len(kdf[n_].log) == n_k and asked and not any(asked))
            for cname, card in (("k4", k4f), ("k5", k5f), ("sd", sdf), ("boot", S2.FakeBar0()), ("s4", f), ("kx", kxf), ("kya", kyaf), ("kyb", kybf), ("kuc", kucf)) + tuple((m_, kzf[m_]) for m_ in KZ_NAMES) + tuple((m_, kwf[m_]) for m_ in KW_NAMES) + tuple((m_, kvf[m_]) for m_ in KV_NAMES) + tuple((m_, kdf[m_]) for m_ in KD_NAMES if m_ != n_):
                rc, last = v(card, at(86), n_, 86, snap=sp2)
                check("%s card checked as %s -> FAIL 1 (%s)" % (cname, n_, last[:60]), rc == 1 and "FAIL" in last)
            for st in ("k4", "k5", "sd", "s0", "s4", "kx", "kya", "kyb", "kuc") + KZ_NAMES + KW_NAMES + KV_NAMES + tuple(m_ for m_ in KD_NAMES if m_ != n_):
                rc, last = v(kdf[n_], at(86), st, 86, snap=sp2)
                check("%s card checked as %s -> FAIL 1 (%s)" % (n_, st, last[:60]), rc == 1 and "FAIL" in last)
            for uni_ in (True, False):
                for val_, why_ in ((0x00100092, "the k4 / kuc value 0x92 (the card is kuc)"), (0x0010008F, "the boot value 0x8f"), *tuple((KD_MR1[m_], "the kd value of %s" % m_) for m_ in KD_NAMES if m_ != n_),
                                   (KD_MR1[n_] ^ 1, "one bit off"), (KD_MR1[n_] ^ 0x100, "bit 8 off"), (0x00100052, "OP7:5 = 2"), (0x00100032, "OP7:5 = 1"), (0x00100012, "OP7:5 = 0"), (0, "0"), (0xFFFFFFFF, "all ones")):
                    g = S2.FakeBar0(dict(kdf[n_].r))
                    poke(g, S2.MR1, val_, uni_)
                    rc, last = v(g, at(88), n_, 88, snap=sp2)
                    check("%s card, MR1 at %08x (%s) (%s) -> FAIL 1 (%s)" % (n_, val_, why_, "all 16 unicast copies and the broadcast" if uni_ else "broadcast only", last[:50]), rc == 1 and "FAIL" in last)
            for uni_ in (True, False):
                g = S2.FakeBar0(dict(kdf[n_].r))
                poke(g, S2.C0, 0x144F9537, uni_)
                rc, last = v(g, at(88), n_, 88, snap=sp2)
                check("%s card, CONFIG0 back to the k4 value (%s) -> FAIL 1 (%s)" % (n_, "all 16 unicast copies and the broadcast" if uni_ else "broadcast only", last[:50]), rc == 1 and "FAIL" in last)
                g = S2.FakeBar0(dict(kdf[n_].r))
                poke(g, 0x9A0394, 0x00002098, uni_)
                rc, last = v(g, at(88), n_, 88, snap=sp2)
                check("%s card, 0x9a0394 back to the k4 value (%s) -> FAIL 1 (%s)" % (n_, "all 16 unicast copies and the broadcast" if uni_ else "broadcast only", last[:50]), rc == 1 and "FAIL" in last)
            for reg_, val_, why_ in ((S2.MR2, 0x002000BF, "MR2 at the k5 value"), (S2.MR3, 0x003000E0, "MR3 at the boot value"), (S2.C1, 0x30C44419, "CONFIG1 at the k5 value (CL 25)"), (0x9A03E4, 0x00000005, "0x9a03e4 at the k5 value"),
                                     (S2.C2, 0x85120A11, "CONFIG2 at the kya value"), (0x9A0248, 0x0A247444, "0x9a0248 at the K6 value")):
                g = S2.FakeBar0(dict(kdf[n_].r))
                poke(g, reg_, val_, True)
                rc, last = v(g, at(88), n_, 88, snap=sp2)
                check("%s card, %s -> FAIL 1 (%s)" % (n_, why_, last[:50]), rc == 1 and "FAIL" in last)
            g = S2.FakeBar0(dict(kdf[n_].r))
            poke(g, S2.G1, 0x1A051218)
            rc, last = v(g, at(88), n_, 88, snap=sp2)
            check("%s card, TIMING1_GEN at the kx value 0x1a051218 -> FAIL 1 (the GEN model of %s says the k4 value)" % (n_, n_), rc == 1 and "FAIL" in last)
            for val_ in (S2.K_BOOT[S2.MR1], 0x00100092):
                g = S2.FakeBar0(dict(kdf[n_].r))
                g.r[S2.unicast(S2.MR1, 5)] = val_
                rc, last = v(g, at(88), n_, 88, snap=sp2)
                check("%s card, one unicast MR1 copy at %08x -> FAIL 1" % (n_, val_), rc == 1 and "FAIL" in last)
            rc, last = v(kdf[n_], at(88), n_, 87, snap=sp2)
            check("%s card metered at 88, asked for 87 -> not OK (%s)" % (n_, last[:60]), rc != 0 and "FAIL" in last)
            rc, last = v(kdf[n_], at(88, ecc="Enabled"), n_, 88, snap=sp2)
            check("%s card with ECC on -> precondition 12 (%s)" % (n_, last[:60]), rc == S2.EXIT_PRECONDITION and "FAIL precondition" in last)
        for bad in ("KD5", "kd5 ", "kd5pb", "KD3", "kd3 ", "kd3pb", "kd", "kd4", "kd35", " kd5", "kd5,kd3", "kd3,kd5", "kd5,kuc", "kuc,kd5", "kdd", "kd53", "KD6", "kd6 ", "kd6pb", "KD7", "kd7 ", "kd7pb", "kd8", "kd67", " kd6", "kd6,kd7", "kd7,kd6", "kd6,kuc", "kuc,kd7", "kd5,kd6", "kd76"):
            rc, last = v(k4f, at(88), bad, 88, snap=sp2)
            check("stage %r -> usage 2" % bad, rc == 2)
        for bad in ("k6", "k4r", "k5x", "K4", "k4 ", "KX", "kx ", "kxpb", "k6x", "KYA", "kya ", "kyapb", "KYB", "kyb ", "kybpb", "kyc", "ky"):
            rc, last = v(k4f, at(88), bad, 88, snap=sp2)
            check("stage %r -> usage 2" % bad, rc == 2)
        g = S2.FakeBar0(dict(sdf.r))
        poke(g, S2.G1, 0x17051118)
        rc, last = v(g, at(90), "sd", 90, snap=sp2)
        check("sd card, TIMING1_GEN back to the boot value -> FAIL 1", rc == 1 and "FAIL" in last)
        rc, last = v(sdf, at(82, ecc="Enabled"), "sd", 82, snap=sp2)
        check("sd card with ECC Enabled -> precondition 12", rc == 12)
        # ---- STAGE3_LOOSEN (stage sd only): the sd state with some CONFIG fields replaced
        HT = S2.HT
        sd_state = S2.state_after("sd")

        def sdv(name):
            return HT.field(sd_state[HT.FIELDS[name][0]], name)

        def vf(fake, env, stage, ndiv, loosen, snap=sp2):
            """(rc, stdout lines, stderr text) of verify_at with a loosen text."""
            buf, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
                rc = verify_at(lambda w: (asked.append(w), fake)[1], env, snap, stage, ndiv, loosen)
            return rc, buf.getvalue().splitlines(), err.getvalue()

        def loose_card(pairs, uni=True, gen=True):
            """The card after `hbmtiming.py set`: the CONFIG fields, and TIMING*_GEN following them (gen=False: GEN left at the sd value)."""
            g = S2.FakeBar0(dict(sdf.r))
            cfg_sd = {r: g.r[r] for r in S2.WRITABLE}
            for name, n in pairs:
                reg = HT.FIELDS[name][0]
                poke(g, reg, HT.put(g.r[reg], name, n), uni)
            if gen:
                cfg_l = {r: g.r[r] for r in S2.WRITABLE}
                for reg, val in S2.gen_model({x: g.r[x] for x in S2.GEN}, cfg_sd, cfg_l).items():
                    poke(g, reg, val, True)
            return g

        def text(pairs):
            return ",".join("%s=%d" % p for p in pairs)

        LA = [("RC", 85), ("RFC", 511), ("RAS", 59), ("RP", 26), ("RD_RCD", 26), ("WR_RCD", 18), ("W2R_BUS", 8), ("R2W_BUS", 12), ("FAW", 29), ("RRD", 8)]
        HANDS = {"la": LA, "lr": [p for p in LA if p[0] in ("RC", "RAS", "RP", "RD_RCD", "WR_RCD")], "lb": [p for p in LA if p[0] in ("W2R_BUS", "R2W_BUS")],
                 "lf": [p for p in LA if p[0] in ("FAW", "RRD")], "lq": [("RFC", 511)]}
        check("loosen fields = FIELDS without the mode register fields and NEVER, in FIELDS order",
              loosen_names() == ("RC", "RFC", "RAS", "RP", "RD_RCD", "WR_RCD", "W2R_BUS", "R2W_BUS", "FAW", "RRD"))
        check("the sd values of those fields are the K6 values (RC 55 RFC 405 RAS 39 RP 17 RD_RCD 17 WR_RCD 12 W2R_BUS 5 R2W_BUS 8 FAW 19 RRD 5)",
              [sdv(n) for n in loosen_names()] == [55, 405, 39, 17, 17, 12, 5, 8, 19, 5])
        check("the hand table is above the sd values and inside the field widths",
              all(sdv(n) < v_ < (1 << HT.FIELDS[n][2]) for n, v_ in LA))
        n_log = len(sdf.log)
        del asked[:]
        for hand, pairs in HANDS.items():
            card = loose_card(pairs)
            for n in (65, 88, 97):
                rc, out, err = vf(card, at(n), "sd", n, text(pairs))
                check("loosened card (%s), LOOSEN the same, NDIV %d -> OK, NOTE line right before the last line (%s)" % (hand, n, out[-1:]),
                      rc == 0 and out[-1] == "STAGE3_VERIFY sd %d OK" % n and out[-2] == "NOTE loosen " + text(pairs) and not err)
            rc, out, err = vf(card, at(88), "sd", 88, "")
            check("loosened card (%s), no LOOSEN -> FAIL 1" % hand, rc == 1 and out[-1].startswith("STAGE3_VERIFY sd 88 FAIL") and not any(o.startswith("NOTE") for o in out))
            rc, out, err = vf(card, at(88), "sd", 88, None)
            check("loosened card (%s), LOOSEN unset (None) -> FAIL 1" % hand, rc == 1)
            rc, out, err = vf(sdf, at(88), "sd", 88, text(pairs))
            check("plain sd card, LOOSEN %s -> FAIL 1 (the card is not loosened)" % hand, rc == 1 and out[-2] == "NOTE loosen " + text(pairs) and "FAIL" in out[-1])
            rc, out, err = vf(loose_card(pairs, gen=False), at(88), "sd", 88, text(pairs))
            check("loosened card (%s) whose TIMING*_GEN did not follow CONFIG -> FAIL 1 (every hand has a GEN field)" % hand,
                  rc == 1 and "FAIL" in out[-1] and "GEN" in out[-1])
            check("GEN_SD / GEN2_SD are stage2's own again after the call (%s)" % hand,
                  S2.GEN_SD == (0x28195038, 0x1B05131B) and S2.GEN2_SD == (0x07060D12, 0x06060D12))
        check("loosen verify: no write reached the card and the BAR0 was only asked for read-only", len(sdf.log) == n_log and asked and not any(asked))
        card = loose_card(LA)
        for i, (name, n) in enumerate(LA):
            for d in (-1, 1):
                alt = LA[:i] + [(name, n + d)] + LA[i + 1:]
                rc, out, err = vf(card, at(90), "sd", 90, text(alt))
                if n + d >= (1 << HT.FIELDS[name][2]):
                    check("LOOSEN %s=%d (width exceeded) -> usage 2, nothing on stdout" % (name, n + d), rc == 2 and out == [])
                else:
                    check("card at %s=%d, LOOSEN %s=%d (1 off) -> FAIL 1" % (name, n, name, n + d), rc == 1 and "FAIL" in out[-1])
            rc, out, err = vf(card, at(90), "sd", 90, text(LA[:i] + LA[i + 1:]))
            check("card with all 10 loosened, LOOSEN without %s -> FAIL 1" % name, rc == 1 and "FAIL" in out[-1])
        rc, out, err = vf(loose_card(LA), at(90), "sd", 90, text(list(reversed(LA))))
        check("LOOSEN given in the reverse order -> OK, the NOTE is in FIELDS order", rc == 0 and out[-2] == "NOTE loosen " + text(LA))
        g = loose_card(LA)
        g.r[S2.unicast(HT.C0, 5)] ^= 1 << 8
        rc, out, err = vf(g, at(90), "sd", 90, text(LA))
        check("loosened card, one unicast CONFIG0 copy differs -> FAIL 1", rc == 1 and "unicast" in out[-1])
        g = loose_card(LA, uni=False)
        rc, out, err = vf(g, at(90), "sd", 90, text(LA))
        check("loosened card, the broadcast only (unicast still sd) -> FAIL 1", rc == 1 and "FAIL" in out[-1])
        g = loose_card(LA)
        poke(g, S2.MR2, 0x0020009E, True)
        rc, out, err = vf(g, at(90), "sd", 90, text(LA))
        check("loosened card, MR2 back to CL 21 -> FAIL 1 (the other registers are still the sd values)", rc == 1 and "FAIL" in out[-1])
        g = loose_card(LA)
        poke(g, 0x9A0248, 0x0A1E7444, True)
        rc, out, err = vf(g, at(90), "sd", 90, text(LA))
        check("loosened card, 0x9a0248 back to the V100 value -> FAIL 1", rc == 1 and "FAIL" in out[-1])
        rc, out, err = vf(sdf, at(90), "sd", 90, "RC=55,RFC=405")
        check("LOOSEN equal to the sd values on a plain sd card -> OK", rc == 0 and out[-2] == "NOTE loosen RC=55,RFC=405" and out[-1] == "STAGE3_VERIFY sd 90 OK")
        rc, out, err = vf(loose_card(LA), at(86, ecc="Enabled"), "sd", 86, text(LA))
        check("LOOSEN with a failed precondition -> 12, the NOTE is still right before the last line", rc == 12 and out[-2] == "NOTE loosen " + text(LA) and "FAIL precondition" in out[-1])
        for loosen, why in (("RC=54", "RC below the sd value 55 (tightening)"), ("RC=0", "RC=0"), ("RC=256", "RC does not fit 8 bits"), ("RFC=512", "RFC does not fit 9 bits"),
                            ("RP=128", "RP does not fit 7 bits"), ("W2R_BUS=16", "W2R_BUS does not fit 4 bits"), ("FAW=18", "FAW below the sd value 19"),
                            ("CL=25", "CL"), ("CL=26", "CL above sd"), ("WL=8", "WL"), ("WR=18", "WR"), ("WR=19", "WR above sd"), ("CCDL=4", "CCDL"), ("CCDS=4", "CCDS"),
                            ("CCDL=15", "CCDL above"), ("FOO=1", "an unknown name"), ("rc=60", "a lower case name"), ("RC=60,RC=61", "the same name twice"),
                            ("RC=60,RC=60", "the same name twice, same value"), ("RC=x", "not an integer"), ("RC=60.5", "a decimal fraction"), ("RC=", "no value"),
                            ("RC", "no ="), ("RC=0x40", "hex"), ("RC=+60", "a sign"), ("RC=-1", "negative"), ("RC=6 0", "a blank in the value"), (" RC=60", "a leading blank"),
                            ("RC=60,", "an empty item"), (",RC=60", "an empty item first"), (",", "only a comma"), (" ", "only a blank"), ("RC=60;RP=20", "a semicolon"),
                            ("RC=٦٠", "non-ASCII digits")):
            rc, out, err = vf(sdf, at(90), "sd", 90, loosen)
            check("LOOSEN %r (%s) -> usage 2, nothing on stdout, a reason on stderr" % (loosen, why), rc == 2 and out == [] and err.startswith(LOOSEN_ENV))
        for st in ("s0", "s4", "k4", "k5", "kx", "kya", "kyb", "kza", "kzb", "kzc", "kzd", "kze", "kwa", "kwb", "kwc", "kva", "kvb", "kvc", "kvd", "kve", "kvf", "kuc", "kd5", "kd3", "kd6", "kd7"):
            for loosen in ("RC=85", "RC=55", "CL=25"):
                rc, out, err = vf(f, at(86), st, 86, loosen)
                check("stage %s with LOOSEN %r -> usage 2" % (st, loosen), rc == 2 and out == [] and err.startswith(LOOSEN_ENV))
        for st, fk in (("s0", S2.FakeBar0()), ("s4", f), ("sd", sdf)):
            sn = sp2 if st == "sd" else sp
            nd = 65 if st == "s0" else 86
            r1 = vf(fk, at(nd), st, nd, "", snap=sn)
            r2 = vf(fk, at(nd), st, nd, None, snap=sn)
            check("%s: an empty LOOSEN, no LOOSEN: the same output" % st, r1 == r2 and not any(o.startswith("NOTE") for o in r1[1]))
        rc, out, err = vf(sdf, at(90), "sd", 90, "RC=60", snap=os.path.join(tmp, "missing.json"))
        check("LOOSEN with the snapshot missing -> FAIL 1, NOTE before the last line", rc == 1 and out[-2] == "NOTE loosen RC=60" and "unreadable" in out[-1])
        check("S2.model is the original again after every call", S2.model is orig_model_s2)
        # main(): the env var is read there; a usage error never reaches the BAR0
        saved_env = os.environ.get(LOOSEN_ENV)
        try:
            for st, loosen, want in (("s4", "RC=85", 2), ("sd", "CL=25", 2), ("sd", "RC=54", 2)):
                os.environ[LOOSEN_ENV] = loosen
                buf, err = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
                    rc = main(["--snap", os.path.join(tmp, "none.json"), "verify-at", st, "86"])
                check("main(): %s with STAGE3_LOOSEN=%s -> exit %d, the BAR0 not opened" % (st, loosen, want), rc == want and "\nSTAGE3_VERIFY " not in "\n" + buf.getvalue())
        finally:
            if saved_env is None:
                os.environ.pop(LOOSEN_ENV, None)
            else:
                os.environ[LOOSEN_ENV] = saved_env
        check("the module never defines a write helper", not any(k for k in globals() if k.startswith(("wr", "write", "raw"))))
    finally:
        S2.RT_HOOKS[:] = saved_hooks
        S2.SYNC_HOOKS[:], S2.WAIT_HOOKS[:], S2.SIGMASK_HOOKS[:] = saved_sync, saved_wait, saved_sig
    print("selftest: %d checks, %d failed" % (res["n"], len(res["bad"])))
    for d in res["bad"]:
        print("  FAILED: " + d)
    return 0 if not res["bad"] else 1


def main(argv) -> int:
    ap = argparse.ArgumentParser(description="stage 3: read-only register check at a raised HBM clock (see the module docstring)")
    ap.add_argument("--snap", default=os.path.join(HERE, "stage2-snapshot.json"))
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("cmd", nargs="?")
    ap.add_argument("stage", nargs="?")
    ap.add_argument("ndiv", nargs="?")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    if a.cmd != "verify-at" or a.stage is None or a.ndiv is None:
        print(__doc__)
        return 2
    rc = verify_at(lambda w: S2.RealBar0(S2.BDF, write=False), S2.RealEnv(), a.snap, a.stage, a.ndiv, os.environ.get(LOOSEN_ENV, ""))
    if rc == 2:
        print(__doc__)
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
