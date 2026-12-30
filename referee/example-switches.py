#!/usr/bin/env python3
"""Rules that sit outside step 18, for example.inc: known patches switched off (3-5) or on (6, 7)
and the control (9). On an older base drop the pairs it does not find, but keep 9.

usage: ref.sh TAG example.inc example-switches.py

Copy it, keep the top part, change the pairs. New code tests Probe::pol == n.
"""
import os
import subprocess
import sys

SRC, RULES = sys.argv[1], sys.argv[2]
HERE = os.environ.get("REF_HOME") or os.path.dirname(os.path.abspath(__file__))
if subprocess.call([sys.executable, "-I", os.path.join(HERE, "e_ref.py"), SRC, RULES]):
    sys.exit(1)


def edit(name, pairs):
    p = os.path.join(SRC, name)
    t = open(p).read()
    for old, new in pairs:
        n = t.count(old)
        if n != 1:
            sys.exit(f"{name}: anchor found {n} times: {old[:90]!r}, nothing built")
        t = t.replace(old, new)
    open(p, "w").write(t)


# this line of rule 5 got one more test after 358d1948
quiet = "            if (!capture && alpha != -VALUE_INFINITE && !is_decisive(alpha)"
if quiet not in open(os.path.join(SRC, "search.cpp")).read():
    quiet = "            if (!capture && !is_decisive(alpha)"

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
    (quiet + ")\n                r += 3 * std::clamp(alpha - eval, -64, 96);\n",
     quiet + " && Probe::pol != 5)\n"
     "                r += 3 * std::clamp(alpha - eval, -64, 96);\n"
     "            if (Probe::pol == 7 && priorReduction > 2 && r > 2048)\n                r -= 256;\n"),
    # 6: late-move limit halved at cut nodes
    ("            if (moveCount >= (3 + depth * depth) / (2 - improving))\n",
     "            if (moveCount * (1 + (Probe::pol == 6 && cutNode)) >= (3 + depth * depth) / (2 - improving))\n"),
    # 9: the control, late-move pruning off
    ("                mp.skip_quiet_moves();\n",
     "            {\n                if (Probe::pol != 9)\n                    mp.skip_quiet_moves();\n            }\n"),
])
print("example switches in")
