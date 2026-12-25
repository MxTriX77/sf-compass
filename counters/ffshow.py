#!/usr/bin/env python3
"""Show what ff.sh counted, rarest first.

usage: ffshow.py [MAXRATE] [and|or|if]      (default: everything under 50 per million nodes)

and: how often this operand is the one that stops the chain (false, everything before it true)
or:  how often this operand is the one that lets it through (true, everything before it false)
if:  the rarer side, F/T = false / true counts
Columns: bench, bench 16 1 16, 500 game positions depth 11, 4784 game positions depth 9.
"""
import json
import os
import re
import sys

C = os.path.expanduser(os.environ.get("SF_LAB", "~/sf-lab")) + "/counters"
maxrate = float(sys.argv[1]) if len(sys.argv) > 1 else 50
only = sys.argv[2] if len(sys.argv) > 2 else ""
if only not in ("", "and", "or", "if"):
    sys.exit(__doc__)
W = ["d13", "d16", "g500", "games"]
data, nodes = {}, {}
for w in W:
    for l in open(f"{C}/cnt/ff/src/{w}.err"):
        if l.startswith("SFC"):
            _, i, a, b = l.split()
            data.setdefault(int(i), {})[w] = (int(a), int(b))
        mo = re.match(r"Nodes searched\s*:\s*(\d+)", l)
        if mo:
            nodes[w] = int(mo.group(1))
print("nodes", nodes)
rows, missing = [], 0
for s in json.load(open(f"{C}/sites.json")):
    if s["file"] not in ("search.cpp", "movepick.cpp") or s["kind"] not in ("and", "or", "if"):
        continue
    if only and s["kind"] != only:
        continue
    if s["id"] not in data:
        missing += 1
        continue
    c = [data[s["id"]].get(w, (0, 0)) for w in W]
    if s["kind"] == "if":
        hits = [min(x) for x in c]
        txt = "F/T " + " ".join("%d/%d" % x for x in c)
    else:
        hits = [x[0 if s["kind"] == "and" else 1] for x in c]
        txt = "hits " + " ".join(map(str, hits))
    rate = [h * 1e6 / nodes[w] for h, w in zip(hits, W)]
    rows.append((max(rate), s["file"], s["line"], s, rate, txt))
rows.sort(key=lambda r: r[:3])
for mr, _, _, s, rate, txt in rows:
    if mr > maxrate:
        break
    print("%s:%-4d %-3s per-M %7.2f %7.2f %7.2f %7.2f | %-34s | %s  [id %d]" % (
        s["file"][:6], s["line"], s["kind"], *rate, txt, s["text"][:80], s["id"]))
print("%d conditions counted, %d not (other CPU's code, or could not be wrapped)" % (len(rows), missing))
