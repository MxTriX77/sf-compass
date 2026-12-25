#!/usr/bin/env python3
"""Show the ternary / min / max / clamp counters, rarest side first.

usage: ff2show.py NAME      (after cx.sh NAME ffgen2.py)

tern: false/true, min and max: first wins/second wins, clamp: low bound binds/high bound binds.
One pair per position set: bench, bench 16 1 16, 500 positions depth 11, 4784 positions depth 9.
"""
import json
import os
import re
import sys

C = os.path.expanduser(os.environ.get("SF_LAB", "~/sf-lab")) + "/counters"
if len(sys.argv) != 2:
    sys.exit(__doc__)
W = ["d13", "d16", "g500", "games"]
data, nodes = {}, {}
for w in W:
    for l in open(f"{C}/cnt/{sys.argv[1]}/src/{w}.err"):
        if l.startswith("SFC"):
            _, i, a, b = l.split()
            data.setdefault(int(i), {})[w] = (int(a), int(b))
        mo = re.match(r"Nodes searched\s*:\s*(\d+)", l)
        if mo:
            nodes[w] = int(mo.group(1))
print("nodes", nodes)
rows = []
for s in json.load(open(f"{C}/sites.json")):
    if s["kind"] not in ("tern", "min", "max", "clamp") or s["id"] not in data:
        continue
    c = [data[s["id"]].get(w, (0, 0)) for w in W]
    txt = " ".join("%d/%d" % x for x in c)
    if s["kind"] == "clamp":
        txt += "  inside " + " ".join(str(data.get(s["id"] + 1, {}).get(w, (0, 0))[0]) for w in W)
    rows.append((max(min(x) * 1e6 / nodes[w] for x, w in zip(c, W)), s["file"], s["line"], s["kind"], txt, s["text"]))
rows.sort(key=lambda r: r[:3])
for rate, name, line, kind, txt, code in rows:
    print("%-11s:%-4d %-5s rarer side per-M %9.2f | %s | %s" % (name, line, kind, rate, txt, code[:90]))
