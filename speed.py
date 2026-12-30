#!/usr/bin/env python3
"""Paired bench speed comparison of two Stockfish binaries: base vs patch.

usage: speed.py BASE_BIN PATCH_BIN [--pairs N] [--mode par|seq] [--cores A,B] [--bench "16 1 13"]

par (default): each pair runs base and patch at the same time, on the two halves of --cores,
               swapped every pair, so load from the rest of the PC hits both equally.
               --cores 0,2,4,6,8,10,12,14 runs 4 + 4 at once, closer to a busy Fishtest worker.
seq:           each pair runs base and patch one after the other on the first core.
Both binaries must search the same tree (same bench node count), or it stops.
Holds $SF_LAB/sandbox.lock while measuring, so no sandbox match runs meanwhile.
"""
import argparse
import fcntl
import math
import os
import random
import re
import statistics
import subprocess
import sys
import tempfile

ap = argparse.ArgumentParser()
ap.add_argument("base")
ap.add_argument("patch")
ap.add_argument("--pairs", type=int, default=20)
ap.add_argument("--mode", choices=["seq", "par"], default="par")
ap.add_argument("--cores", default="2,6")
ap.add_argument("--bench", default="16 1 13")
ap.add_argument("--out", default=None, help="write the per-pair numbers to this TSV file")
a = ap.parse_args()
if a.pairs < 2:
    ap.error("--pairs needs at least 2, an interval takes two differences")
cores = a.cores.split(",")
if a.mode == "par" and (len(cores) < 2 or len(cores) % 2):
    ap.error("--mode par needs an even number of --cores, half of them for each side")
for b in (a.base, a.patch):
    if not (os.path.isfile(b) and os.access(b, os.X_OK)):
        ap.error(f"{b} is not a program I can run")
if a.out and not os.path.isdir(os.path.dirname(os.path.abspath(a.out))):
    ap.error(f"the folder of {a.out} does not exist")

LAB = os.path.expanduser(os.environ.get("SF_LAB", "~/sf-lab"))
os.makedirs(LAB, exist_ok=True)
lock = open(f"{LAB}/sandbox.lock", "w")
try:
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    print("waiting for sandbox.lock (a match is running)", file=sys.stderr, flush=True)
    fcntl.flock(lock, fcntl.LOCK_EX)


def start(binary, core):
    # stderr goes to a file, not a pipe: a long bench fills a pipe, and the engine then waits with its clock running
    err = tempfile.TemporaryFile("w+")
    p = subprocess.Popen(["taskset", "-c", core, binary, "bench", *a.bench.split()],
                         stdout=subprocess.DEVNULL, stderr=err)
    return p, err, binary, core


def result(run):
    p, err, binary, core = run
    code = p.wait()
    err.seek(0)
    text = err.read()
    err.close()
    nodes = re.search(r"Nodes searched\s*:\s*(\d+)", text)
    nps = re.search(r"Nodes/second\s*:\s*(\d+)", text)
    if not nodes or not nps or not int(nps.group(1)):
        sys.exit(f"no bench result from {binary} on core {core} (exit code {code}): " + " ".join(text.split()[-12:]))
    return int(nodes.group(1)), int(nps.group(1))


rows, ratios = [], []
first = random.randrange(2)
for i in range(a.pairs):
    flip = (i + first) % 2 == 1  # strict alternation cancels per-core speed differences
    if a.mode == "seq":
        order = [("patch", a.patch), ("base", a.base)] if flip else [("base", a.base), ("patch", a.patch)]
        res = {name: result(start(b, cores[0])) for name, b in order}
    else:
        h = len(cores) // 2
        cb, cp = (cores[h:], cores[:h]) if flip else (cores[:h], cores[h:])
        procs = [(start(a.base, c), "base") for c in cb] + [(start(a.patch, c), "patch") for c in cp]
        out = {"base": [], "patch": []}
        for p, name in procs:
            out[name].append(result(p))
        res = {k: (v[0][0], sum(x[1] for x in v) // len(v)) for k, v in out.items()}
    (nb, sb), (np_, sp) = res["base"], res["patch"]
    if nb != np_:
        sys.exit(f"node counts differ: base {nb} patch {np_} -> functional change, stop")
    r = sp / sb - 1
    ratios.append(r)
    rows.append((i, sb, sp, r, flip))
    print(f"pair {i + 1:3d}/{a.pairs}: base {sb:8d} patch {sp:8d}  {r * 100:+6.2f}%", flush=True)

n = len(ratios)
m = statistics.mean(ratios)
sd = statistics.stdev(ratios)
se = sd / math.sqrt(n)
df = n - 1
# two-sided 95% Student t quantiles for 1 to 30 degrees of freedom, above that the next lower
# table entry, so the interval is never too narrow
T95 = [12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228, 2.201, 2.179, 2.160, 2.145, 2.131,
       2.120, 2.110, 2.101, 2.093, 2.086, 2.080, 2.074, 2.069, 2.064, 2.060, 2.056, 2.052, 2.048, 2.045, 2.042]
t = T95[df - 1] if df <= 30 else 2.042 if df < 40 else 2.021 if df < 60 else 2.000 if df < 120 else 1.980


def t_cdf(x, df):
    # Student t. With u = sqrt(df) * tan(angle) the density turns into cos(angle)^(df - 1),
    # smooth on a bounded range, so Simpson's rule is exact enough for any x
    c = math.exp(math.lgamma((df + 1) / 2) - math.lgamma(df / 2)) / math.sqrt(math.pi)
    k = 2000
    h = math.atan(abs(x) / math.sqrt(df)) / k
    area = h / 3 * sum((1 if i in (0, k) else 4 if i % 2 else 2) * math.cos(i * h) ** (df - 1) for i in range(k + 1))
    return 0.5 + math.copysign(c * area, x)


ci = t * se
pgt0 = t_cdf(m / se, df) if se else 0.5 + ((m > 0) - (m < 0)) / 2
print(f"\nResult of {n} pairs ({a.mode}, bench {a.bench}, cores {a.cores})")
print(f"base  nps mean {statistics.mean(x[1] for x in rows):10.0f}   patch nps mean {statistics.mean(x[2] for x in rows):10.0f}")
print(f"speedup = {m * 100:+.3f}% +/- {ci * 100:.3f}% (95% CI)   median {statistics.median(ratios) * 100:+.3f}%   "
      f"sd per pair {sd * 100:.2f}%")
print(f"P(speedup > 0) = {pgt0:.4f}")
if a.out:
    with open(a.out, "w") as f:
        f.write("pair\tbase_nps\tpatch_nps\tratio\tswapped\n")
        for r_ in rows:
            f.write("\t".join(map(str, r_)) + "\n")
