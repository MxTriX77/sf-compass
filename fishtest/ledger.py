#!/usr/bin/env python3
"""What STC passes keep at LTC, by kind of patch. From the local Fishtest cache.

  ledger.py [SINCE] [-v]      SINCE is YYYY-MM-DD (default: the whole cache)

Takes every patch that passed STC (10+0.1, 1 thread, [0, 2]) and has an LTC (60+0.6, 1 thread,
[0.5, 2.5], finished or 20k+ games) by the same author under the same branch name (rebase and
ltc suffixes stripped), and prints per kind of patch: the STC nElo, the LTC nElo of all LTC games
added up, the mean over patches, and how many passed LTC. -v lists the patches.

Use it to check a hunch like "reductions don't scale" against what happened, before you say it.

Kinds come from keywords in branch name, commit message and Info, so they are rough and a patch
can be in several. The STC value is biased up (only passes are in), so read the LTC columns as
"what is left", not as a drop from a true STC value. nElo from the pentanomial, +- is 95%.
Run fishtest.py sync first.
"""
import math
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python3 -I leaves this folder out
sys.dont_write_bytecode = True  # no __pycache__ in the repo
import fishtest  # noqa: E402

args = [a for a in sys.argv[1:] if a != "-v"]
if len(args) > 1 or (args and not re.fullmatch(r"\d{4}-\d\d-\d\d", args[0])):
    sys.exit(__doc__)
since, verbose = (args or [""])[0], "-v" in sys.argv

KINDS = [
    ("net / eval", r"\bnets?\b|nnue|nn-[0-9a-f]{6}|nettest|\bl1\b|recipe|epoch|sfnn|trainer|training"),
    ("time management", r"\btime|\btm\b|timeman|clock|optimum|nodestm"),
    ("speed", r"speed|faster|prefetch|simd|avx|vector|inline|optimi[sz]"),
    ("null move", r"nmp|null|nearnull"),
    ("reduction (LMR, IIR, depth cuts)", r"lmr|reduc|\biir\b|depth--|shallower|hindsight"),
    ("pruning (futility, razoring, ProbCut, SEE, move count)",
     r"prun|futil|razor|probcut|\bsee\b|lmp|movecount|move count|\brfp\b"),
    ("extension (singular)", r"extens|singular|\bse[-_ ]|double|triple|multicut"),
    ("history / move ordering", r"hist|order|movepick|bonus|malus|\bmp[-_]"),
    ("correction history", r"corr"),
    ("TT", r"\btt\b|ttmove|ttpv|transpos|hash"),
]
OUTSIDE = ("net / eval", "time management", "speed")  # not search heuristics
DEPTH = ("null move", "reduction (LMR, IIR, depth cuts)")


def name(branch):
    branch = branch.lower()
    for _ in range(4):
        branch = re.sub(r"[-_ /]?(v?v?ltc\d*|stc|reb(ased?)?\d*|pr)$", "", branch)
    return branch


def nelo(p):
    """nElo of a pentanomial and its 95% error."""
    n = sum(p)
    mean = sum(i / 4 * x for i, x in enumerate(p)) / n
    var = sum((i / 4 - mean) ** 2 * x for i, x in enumerate(p)) / n
    if var <= 0:
        return 0.0, 99.0
    return fishtest.NT * (mean - 0.5) / math.sqrt(2 * var), 1.96 * fishtest.NT / math.sqrt(2 * n)


runs = [r for r in fishtest.load_cache() if r["date"] >= since and r.get("bounds")
        and len(r.get("penta") or []) == 5 and sum(r["penta"])]
stc, ltc = {}, {}
for r in runs:
    key = r["user"], name(r["branch"])
    if r["tc"] == "10+0.1" and r["threads"] == 1 and r["bounds"] == [0.0, 2.0] and r["state"] == "accepted":
        if key not in stc or r["date"] < stc[key]["date"]:
            stc[key] = r
    if r["tc"] == "60+0.6" and r["threads"] == 1 and r["bounds"] == [0.5, 2.5] \
            and (r["state"] in ("accepted", "rejected") or r["games"] >= 20000):
        ltc.setdefault(key, []).append(r)

rows = []  # (STC test, LTC pentanomial, kinds, passed LTC)
for key, s in stc.items():
    later = [l for l in ltc.get(key, []) if l["date"] >= s["date"]]
    if later:
        text = " ".join([s["branch"], s["msg"], s.get("info", "")]).lower()
        rows.append((s, [sum(l["penta"][i] for l in later) for i in range(5)],
                     [k for k, rx in KINDS if re.search(rx, text)], any(l["state"] == "accepted" for l in later)))


def line(label, sel):
    if not sel:
        return
    s_all = nelo([sum(r[0]["penta"][i] for r in sel) for i in range(5)])[0]
    l_penta = [sum(r[1][i] for r in sel) for i in range(5)]
    l_all, l_err = nelo(l_penta)
    each = [nelo(r[1])[0] for r in sel]
    mean = sum(each) / len(each)
    err = 1.96 * math.sqrt(sum((x - mean) ** 2 for x in each) / max(1, len(each) - 1) / len(each))
    passed = sum(r[3] for r in sel)
    print(f"{label:55} {len(sel):4} | STC {s_all:+5.2f} | LTC all games {l_all:+5.2f} +- {l_err:.2f} | "
          f"LTC mean of patches {mean:+5.2f} +- {err:.2f} | passed LTC {passed:3} ({100 * passed / len(sel):2.0f}%) | "
          f"LTC games {2 * sum(l_penta)}")


print(f"patches that passed STC [0, 2] and have an LTC [0.5, 2.5]{f' since {since}' if since else ''}: {len(rows)}  (nElo)")
line("all", rows)
search = [r for r in rows if not set(r[2]) & set(OUTSIDE)]
line("search (all but net / eval, time, speed)", search)
line("  search: null move or reduction", [r for r in search if set(r[2]) & set(DEPTH)])
line("  search: everything else", [r for r in search if not set(r[2]) & set(DEPTH)])
print()
for kind, _ in KINDS:
    line(kind, [r for r in rows if kind in r[2]])
line("no keyword", [r for r in rows if not r[2]])
if verbose:
    print()
    for s, penta, kinds, passed in sorted(rows, key=lambda r: r[0]["date"]):
        print(f'  {s["date"]} {s["user"][:16]:16} {s["branch"][:36]:36} STC {nelo(s["penta"])[0]:+5.2f} '
              f'LTC {nelo(penta)[0]:+5.2f} +- {nelo(penta)[1]:.2f} {"PASS" if passed else "fail"} | '
              f'{",".join(k.split()[0] for k in kinds)} | {" ".join(s.get("info", "").split())[:70]}')
