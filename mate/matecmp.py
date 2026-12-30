#!/usr/bin/env python3
"""Compare matelite.py runs.

usage: matecmp.py BASE.jsonl PATCH.jsonl [PATCH2.jsonl ...]

gained / lost: mate scores only the patch / only the base has. shorter / longer: both have one.
"""
import json
import sys


def load(name):
    return [json.loads(l) for l in open(name)]


def summary(name, run):
    mates = [x["val"] for x in run if x["kind"] == "mate"]
    return "%-28s positions %d, mate scores %d (winning %d, losing %d)" % (
        name.split("/")[-1], len(run), len(mates), sum(v > 0 for v in mates), sum(v < 0 for v in mates))


if len(sys.argv) < 2:
    sys.exit(__doc__)
base = load(sys.argv[1])
print(summary(sys.argv[1], base))
for name in sys.argv[2:]:
    patch = load(name)
    if len(patch) != len(base):
        sys.exit(f"{name}: {len(patch)} positions, base has {len(base)}. Same list for both, please.")
    gained = lost = shorter = longer = same = 0
    for a, b in zip(base, patch):
        am, bm = a["kind"] == "mate", b["kind"] == "mate"
        if am and bm:
            same_side = (a["val"] > 0) == (b["val"] > 0)
            if same_side and abs(b["val"]) < abs(a["val"]):
                shorter += 1
            elif same_side and abs(b["val"]) > abs(a["val"]):
                longer += 1
            else:
                same += 1
        else:
            gained += bm
            lost += am
    print(summary(name, patch) + " | vs base: gained %d, lost %d, shorter %d, longer %d, same %d" % (
        gained, lost, shorter, longer, same))
