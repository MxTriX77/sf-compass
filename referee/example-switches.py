#!/usr/bin/env python3
"""Rules that sit outside step 18, for example.inc: known patches switched off (3-5) or on (6, 7).

usage: ref.sh TAG example.inc example-switches.py

Copy it, keep the top part, change the pairs. New code tests Probe::pol == n.
"""
import os
import subprocess
import sys

SRC, RULES = sys.argv[1], sys.argv[2]
HERE = os.environ.get("REF_HOME") or os.path.dirname(os.path.abspath(__file__))
subprocess.check_call([sys.executable, "-I", os.path.join(HERE, "e_ref.py"), SRC, RULES])


def edit(name, pairs):
    p = os.path.join(SRC, name)
    t = open(p).read()
    for old, new in pairs:
        n = t.count(old)
        assert n == 1, f"{name}: anchor found {n} times: {old[:90]!r}"
        t = t.replace(old, new)
    open(p, "w").write(t)


edit("search.cpp", [
    # 3: without 96b1f64e (depth cut after a near-miss null move), with the old null move margin
    ("        && ss->staticEval + 50 * ss->priorNMPFailHigh >= beta - 14 * depth - 46 * improving + 368\n",
     "        && ss->staticEval + 50 * ss->priorNMPFailHigh >= beta - (Probe::pol == 3 ? 13 : 14) * depth"
     " - 46 * improving + (Probe::pol == 3 ? 390 : 368)\n"),
    ("        else if (nullValue >= beta - 57 && depth >= 2)\n",
     "        else if (Probe::pol != 3 && nullValue >= beta - 57 && depth >= 2)\n"),
    # 4: without 9c11e231 (razoring at all nodes only): every non-PV node, with the old margin's size
    ("    if (allNode && eval < alpha - 339 * depth && !seekMate)\n",
     "    if ((Probe::pol == 4 ? !PvNode && eval < alpha - 478 * depth : allNode && eval < alpha - 339 * depth)"
     " && !seekMate)\n"),
    # 5: without 5f7348f0 (alpha - eval in LMR)
    # 7: prior_red_curr_red_less_red
    ("            if (!capture && !is_decisive(alpha))\n                r += 3 * std::clamp(alpha - eval, -64, 96);\n",
     "            if (!capture && !is_decisive(alpha) && Probe::pol != 5)\n"
     "                r += 3 * std::clamp(alpha - eval, -64, 96);\n"
     "            if (Probe::pol == 7 && priorReduction > 2 && r > 2048)\n                r -= 256;\n"),
    # 6: late-move limit halved at cut nodes
    ("            if (moveCount >= (3 + depth * depth) / (2 - improving))\n",
     "            if (moveCount * (1 + (Probe::pol == 6 && cutNode)) >= (3 + depth * depth) / (2 - improving))\n"),
])
print("example switches in")
