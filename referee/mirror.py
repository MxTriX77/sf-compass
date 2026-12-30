#!/usr/bin/env python3
"""A rule against its exact mirror image (same size, opposite sign): half the difference.

usage: mirror.py A B FILE.ref...      (A, B: the two rule numbers; rules 1 and 2 must be +-uniform)
env:   DLO / DHI  only nodes of this depth, TYPE  1 = cut nodes only, 0 = all nodes only

A rule that reshuffles the tree is judged by the normal rules (bias against it), on nodes picked for
being large under the normal rules (bias for it, through the cost). Both biases are the same for a
rule and its mirror, so they cancel here.
"""
import collections
import math
import os
import struct
import sys

HEAD = ["pos", "depth", "cut", "ttPv", "red", "alpha", "seek", "pieces", "vT", "nT"]  # probe.h, Rec
K_MAX = 10
REC = struct.Struct("<%di" % (len(HEAD) + 2 * (K_MAX + 1)))

if len(sys.argv) < 4:
    sys.exit(__doc__)
A, B = int(sys.argv[1]), int(sys.argv[2])
dlo, dhi = int(os.environ.get("DLO", 0)), int(os.environ.get("DHI", 99))
node_type = os.environ.get("TYPE")

# Per root position, for rules 1, 2, A, B: net right verdicts, log cost
pos = collections.defaultdict(lambda: [0.0] * 8)
judged = 0
for fi, name in enumerate(sys.argv[3:]):
    data = open(name, "rb").read()
    for r in REC.iter_unpack(data[:len(data) // REC.size * REC.size]):
        h = dict(zip(HEAD, r))
        v, n = r[len(HEAD):len(HEAD) + K_MAX + 1], r[len(HEAD) + K_MAX + 1:]
        if abs(h["alpha"]) > 600 or h["seek"] or not dlo <= h["depth"] <= dhi:
            continue
        if node_type is not None and h["cut"] != int(node_type):
            continue
        judged += 1
        c = pos[fi, h["pos"]]
        beta = h["alpha"] + 1
        for i, k in enumerate((1, 2, A, B)):
            if (v[k] >= beta) != (v[0] >= beta):
                c[2 * i] += 1 if (v[k] >= beta) == (h["vT"] >= beta) else -1
            c[2 * i + 1] += math.log((n[k] + 10) / (n[0] + 10))
if not judged:
    sys.exit("no records")


def est(f):
    """Mean of f per judged node, and its standard error over root positions."""
    s = [f(c) for c in pos.values()]
    m = sum(s) / len(s)
    return sum(s) / judged, math.sqrt(sum((x - m) ** 2 for x in s)) / judged


# Exchange rate from the uniform shifts: right verdicts per log cost, difference of the two signs
rate = (est(lambda c: c[2])[0] - est(lambda c: c[0])[0]) / (est(lambda c: c[3])[0] - est(lambda c: c[1])[0])
right, right_se = est(lambda c: (c[4] - c[6]) / 2)
cost, cost_se = est(lambda c: (c[5] - c[7]) / 2)
m, se = est(lambda c: ((c[4] - c[6]) - rate * (c[5] - c[7])) / 2)
bias_right = est(lambda c: (c[4] + c[6]) / 2)[0]
bias_cost = est(lambda c: (c[5] + c[7]) / 2)[0]
print("nodes judged %d, positions %d, exchange rate %.1f per 10k for +1%%" % (judged, len(pos), 1e4 * rate / 100))
print("half the difference: right %+.1f (%.1f) per 10k, log cost %+.2f%% (%.2f)" % (
    1e4 * right, 1e4 * right_se, 100 * cost, 100 * cost_se))
print("at equal cost %+.1f (%.1f) per 10k, z %+.1f, worth %+.2f%% (%.2f) of nodes" % (
    1e4 * m, 1e4 * se, m / se if se else 0, 100 * m / rate, 100 * se / abs(rate)))
print("shared bias: right %+.1f per 10k, log cost %+.2f%%, i.e. %+.2f%% of nodes for either sign" % (
    1e4 * bias_right, 100 * bias_cost, 100 * (bias_right / rate - bias_cost)))
