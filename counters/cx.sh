#!/usr/bin/env bash
# Exact counters for the conditions you pick.
# Usage: cx.sh NAME EDIT.py      (setup.sh first; EDIT.py: start from e_exact1.py)
#   Builds the base plus your edit in cnt/NAME with one job, runs the four position sets and
#   prints every counter as false/true with the "true" rate per million nodes.
# Exit: 3 if the edit changed the search.
set -euo pipefail
source "$(dirname "$0")/common.sh"

[[ $# -eq 2 ]] || die "usage: cx.sh NAME EDIT.py"
edit=$(realpath "$2")
[[ -f $edit ]] || die "edit script not found: $2"
tree "$1"
python3 -I "$edit" "$T/src" || die "edit failed, nothing built"
cd "$T/src"
build_or_die
for s in d13 d16 g500 games; do run $s; done
python3 -I - <<'PY'
import re
W = ["d13", "d16", "g500", "games"]
data, nodes = {}, {}
for w in W:
    for l in open(w + ".err"):
        if l.startswith("SFC"):
            _, i, a, b = l.split()
            data.setdefault(int(i), {})[w] = (int(a), int(b))
        mo = re.match(r"Nodes searched\s*:\s*(\d+)", l)
        if mo:
            nodes[w] = int(mo.group(1))
print("nodes", nodes)
print("  id | " + " | ".join("%-28s" % (w + " false/true (true per M)") for w in W))
for i in sorted(data):
    cells = []
    for w in W:
        f, t = data[i].get(w, (0, 0))
        cells.append("%9d/%-9d %8.2f" % (f, t, t * 1e6 / nodes[w]))
    print("%4d | " % i + " | ".join(cells))
PY
check_nodes d13 d16 g500 games
