#!/usr/bin/env python3
"""kcmp.py (2026-11-30, M5a draft 1; SCRIPT-SPEC-M5.md draft 3 §3.2 step 5): compare two `stage2.py kread` JSON files of the V100 (read only,
no GPU access).  Used inside an M5a window: the window's kread against the last kread taken while the RM was up (A, or the previous
window's H), so that a change the RM's stop made to the FB words shows before anything is written.

Every word present in both files must be equal, except the words that move on their own:
  0x9a0210 (REFCTRL): only bit 31 (auto refresh enabled) is compared; the low 16 bits (PUT / GET) move while the RM runs
  0x10a040 0x10a044 0x10a0d0 0x10a100 (PMU MAILBOX0 / MAILBOX1 / EXCI / CPUCTL): the PMU stops with the RM; not compared
A word in "errs" of either file, or a word present in only one file, counts as a difference.
Output: one line per difference `KCMP <reg> before=<hex> after=<hex>` (at most 20), then `KCMP_SAME <n> words` or `KCMP_DIFF <n> of <m>`.
rc 0 = same, 1 = differences, 2 = a file unreadable / not the same card.

usage: python3 -I -B kcmp.py <before.json> <after.json>
"""
import json
import sys

SKIP = {0x10A040, 0x10A044, 0x10A0D0, 0x10A100}
BIT31_ONLY = {0x9A0210}


def load(path):
    with open(path) as f:
        doc = json.load(f)
    regs = {int(k, 16): int(v, 16) for k, v in doc.get("regs", {}).items()}
    errs = {int(k, 16) for k in doc.get("errs", {})}
    return doc.get("bdf"), regs, errs


def compare(before, after, out=print) -> int:
    (b_bdf, b, b_err), (a_bdf, a, a_err) = before, after
    if b_bdf != a_bdf or not b or not a:
        out("KCMP_UNREADABLE bdf %s / %s, %d / %d words" % (b_bdf, a_bdf, len(b), len(a)))
        return 2
    keys = sorted((set(b) | set(a) | b_err | a_err) - SKIP)
    diffs = []
    for k in keys:
        if k in b_err or k in a_err or k not in b or k not in a:
            diffs.append((k, b.get(k), a.get(k)))
            continue
        x, y = b[k], a[k]
        if k in BIT31_ONLY:
            x, y = x >> 31, y >> 31
        if x != y:
            diffs.append((k, b[k], a[k]))
    for k, x, y in diffs[:20]:
        out("KCMP %06x before=%s after=%s" % (k, "-" if x is None else "%08x" % x, "-" if y is None else "%08x" % y))
    if diffs:
        out("KCMP_DIFF %d of %d" % (len(diffs), len(keys)))
        return 1
    out("KCMP_SAME %d words" % len(keys))
    return 0


def main(argv) -> int:
    if len(argv) != 3:
        print(__doc__.strip().splitlines()[-1], file=sys.stderr)
        return 2
    try:
        before, after = load(argv[1]), load(argv[2])
    except (OSError, ValueError, AttributeError) as e:
        print("KCMP_UNREADABLE %s" % e)
        return 2
    return compare(before, after)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
