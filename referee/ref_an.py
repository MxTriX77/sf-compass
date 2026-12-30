#!/usr/bin/env python3
"""Referee results per rule.

usage: ref_an.py RULES.inc FILE.ref...      (ref.sh runs it)
env:   MAXA  skip nodes with |alpha| above this (600), TYPE  1 = cut nodes only, 0 = all nodes only
"""
import collections
import math
import os
import re
import struct
import sys

HEAD = ["pos", "depth", "cut", "ttPv", "red", "alpha", "seek", "pieces", "vT", "nT"]  # probe.h, Rec
K_MAX = 10
REC = struct.Struct("<%di" % (len(HEAD) + 2 * (K_MAX + 1)))
VALUE_NONE = 32002

inc = open(sys.argv[1]).read()
K = int(inc.split("//K ")[1].split()[0])
names = {int(a): b.strip() for a, b in re.findall(r"//P (\d+) (.*)", inc)}
maxa = int(os.environ.get("MAXA", 600))
node_type = os.environ.get("TYPE")

# Sums per root position (nodes of one position are not independent), per rule:
# net right verdicts, log cost
pos = collections.defaultdict(lambda: [[0.0, 0.0] for _ in range(K + 1)])
judged = refereed = 0
nodes = [0] * (K + 1)
right, wrong = [0] * (K + 1), [0] * (K + 1)
for fi, name in enumerate(sys.argv[2:]):
    data = open(name, "rb").read()
    for r in REC.iter_unpack(data[:len(data) // REC.size * REC.size]):
        h = dict(zip(HEAD, r))
        v, n = r[len(HEAD):len(HEAD) + K_MAX + 1], r[len(HEAD) + K_MAX + 1:]
        if abs(h["alpha"]) > maxa or h["seek"]:
            continue
        if node_type is not None and h["cut"] != int(node_type):
            continue
        beta = h["alpha"] + 1
        judged += 1
        refereed += h["vT"] != VALUE_NONE
        for k in range(K + 1):
            c = pos[fi, h["pos"]][k]
            nodes[k] += n[k]
            # log cost per node, so one huge subtree can't decide it
            c[1] += math.log((n[k] + 10) / (n[0] + 10))
            if (v[k] >= beta) != (v[0] >= beta):
                if (v[k] >= beta) == (h["vT"] >= beta):
                    c[0] += 1
                    right[k] += 1
                else:
                    c[0] -= 1
                    wrong[k] += 1
if not judged:
    sys.exit("no records")


def stat(f):
    """Sum of f over the root positions, and its standard error."""
    s = [f(c) for c in pos.values()]
    m = sum(s) / len(s)
    return sum(s), math.sqrt(sum((x - m) ** 2 for x in s))


print("nodes judged %d, root positions %d, refereed %d, mean size %.0f" % (
    judged, len(pos), refereed, nodes[0] / judged))
net, net_se, cost = [0.0] * (K + 1), [0.0] * (K + 1), [0.0] * (K + 1)
for k in range(1, K + 1):
    w, se = stat(lambda c: c[k][0])
    net[k], net_se[k] = 1e4 * w / judged, 1e4 * se / judged
    cost[k] = 100 * stat(lambda c: c[k][1])[0] / judged
# Exchange rate from the uniform shifts: net right verdicts per 10,000 judged nodes for +1% log cost
u = [k for k in names if names[k].startswith("uniform")]
den = sum(cost[k] ** 2 for k in u)
if not den:
    sys.exit("no uniform rules, no exchange rate: keep rules 1 and 2")
rate = sum(net[k] * cost[k] for k in u) / den
rate_se = math.sqrt(sum((net_se[k] * cost[k]) ** 2 for k in u)) / den
print("exchange rate: %.3f (%.3f) net right verdicts per 10,000 for +1%% cost" % (rate, rate_se))
print("%-46s %8s %8s | %7s %7s %6s | net right /10k (se) | at equal cost (se) z | worth in %% nodes" % (
    "rule", "nodes", "logcost", "right", "wrong", "share"))
control = None
for k in range(1, K + 1):
    m, se = stat(lambda c: 1e4 / judged * c[k][0] - rate * 100 / judged * c[k][1])
    print("%-46s %+7.2f%% %+7.2f%% | %7d %7d %5.1f%% | %+7.2f (%.2f) | %+7.2f (%.2f) %+5.1f | %+6.2f (%.2f)" % (
        names.get(k, "?"), 100 * (nodes[k] / nodes[0] - 1), cost[k], right[k], wrong[k],
        100 * right[k] / max(1, right[k] + wrong[k]), net[k], net_se[k], m, se, m / se if se else 0,
        m / rate if rate else 0, se / abs(rate) if rate else 0))
    if names.get(k) == "known: OFF late-move pruning" and rate:
        control = m / rate < -4 and m / rate <= -5 * se / abs(rate)
if control is not None:
    print("control: " + ("OK" if control else "NOT MET, don't trust this run") +
          " (late-move pruning off must read below -4% of nodes and at least 5 standard errors below zero)")
