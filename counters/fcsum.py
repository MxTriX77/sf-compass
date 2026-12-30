#!/usr/bin/env python3
"""Add up the counters of fc.sh runs. fc.sh calls this at the end; call it yourself to watch a run or to pool several.

usage: fcsum.py DIR...      (the folders in $SF_LAB/counters/fc)

One line per dbg_hit_on / dbg_mean_of slot: the total over all engine processes (each is one side of
one game), then for hits
  95%        range of the rate when the processes are redrawn. Moves of one game are not independent, so
             the plain +- of a rate is far too narrow. Which two processes shared a game is not known, so
             only half as many are drawn: right if both sides always see the same, else a bit wide
  per M      hits per million nodes, if slot 31 is dbg_mean_of(nodes)
  sides      in how many processes it hit at all
  top        share of the hits that came from the process with the most. Near 100%: you counted one game
"""
import collections
import glob
import os
import random
import re
import sys

NODES = 31
LINE = re.compile(r"(Hit|Mean) #(\d+): Total (\d+) (?:Hits (\d+) Hit Rate \(%\) \S+|Mean (\S+))\n")

dirs = sys.argv[1:]
if not dirs or not all(os.path.isdir(d + "/cnt") for d in dirs):
    sys.exit(__doc__)
once = list(dict.fromkeys(os.path.realpath(d) for d in dirs))
if len(once) < len(dirs):
    print("the same folder was given twice, counted once", file=sys.stderr)

procs = []  # per process: {(kind, slot): (total, hits or sum)}
ends = collections.Counter()
silent = other = 0
for d in once:
    if not os.path.exists(d + "/fastchess.log"):  # fc.sh still waits for the lock
        print(f"nothing played yet in {d}", file=sys.stderr)
        continue
    for f in sorted(glob.glob(d + "/cnt/*")):
        c = {}
        for line in open(f, errors="replace"):
            m = LINE.fullmatch(line)  # counters are cumulative: the last whole line wins
            if m:
                n = int(m[3])
                c[m[1], int(m[2])] = (n, int(m[4]) if m[1] == "Hit" else n * float(m[5]))
            elif re.match(r"(Stdev|Extremity|Correl\.) #", line):
                other += 1
        silent += not c
        procs.append(c)
    log = open(d + "/fastchess.log", errors="replace").read()
    ends.update(re.findall(r"^Finished game .*?\{(.*?)\}", log, re.M))

if not procs:
    sys.exit("no games to count")
print(f"{sum(ends.values())} finished games, {len(procs)} engine processes")
for why, n in ends.most_common():
    print(f"  {n:6d}  {why}")
if silent:
    print(f"{silent} processes printed no counter at all")
if other:
    print("Stdev, Extremity and Correl. lines can't be added up, look in cnt/")
keys = sorted({k for c in procs for k in c})
if not keys:
    sys.exit("no counters: is dbg_print(); in front of bestmove?")


def total(cs, key):
    v = [c[key] for c in cs if key in c]
    return sum(n for n, _ in v), sum(x for _, x in v)


searches, nodes = total(procs, ("Mean", NODES))
if nodes:
    print(f"{searches} searches, {nodes / 1e6:.1f}M nodes, {nodes / searches:.0f} per search")
random.seed(1)
draws = [random.choices(range(len(procs)), k=(len(procs) + 1) // 2) for _ in range(1000)]
print("slot        total         hits     rate            95%     per M   sides   top")
for key in keys:
    n, x = total(procs, key)
    if key[0] == "Mean":
        print(f"{key[1]:4d} {n:12d}   mean {x / n:.6g}")
        continue
    per = [c.get(key, (0, 0)) for c in procs]
    rates = []
    for d in draws:
        a = sum(per[i][0] for i in d)
        if a:
            rates.append(100 * sum(per[i][1] for i in d) / a)
    rates = sorted(rates) or [100 * x / n]
    lo, hi = (rates[int(q * (len(rates) - 1))] for q in (0.025, 0.975))
    hits = [h for _, h in per]
    print(f"{key[1]:4d} {n:12d} {x:12d} {100 * x / n:7.3f}% {lo:7.3f}..{hi:.3f}% "
          + (f"{x * 1e6 / nodes:9.3f}" if nodes else "        -")
          + f" {sum(h > 0 for h in hits):7d} {100 * max(hits) / x if x else 0:4.0f}%")
