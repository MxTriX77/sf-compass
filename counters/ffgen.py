#!/usr/bin/env python3
"""Put a counter on every && / || operand and every if of search.cpp and movepick.cpp.

usage: ffgen.py SRC_DIR [skipid,skipid,...]      (ff.sh runs it)

  and operand X  ->  (X || sf_ff<id>())      counts: X false, everything before it true
  or  operand X  ->  (X && sf_ft<id>())      counts: X true, everything before it false
  if (C)         ->  if (sf_tf<id>(C))       counts: C false / C true
It only watches, the search stays the same (ff.sh checks the node counts).
"""
import json
import os
import re
import sys

SRC = sys.argv[1]
skip = set(map(int, sys.argv[2].split(","))) if len(sys.argv) > 2 and sys.argv[2] else set()
SITES = os.path.expanduser(os.environ.get("SF_LAB", "~/sf-lab")) + "/counters/sites.json"

# sf_seen: which counters got compiled at all. A 0 on code for another CPU means nothing.
HELPER = r'''
#include <cstdio>
namespace Stockfish {
inline long sfc[8192][2];
inline bool sfcSeen[8192];
template<int Id> inline const bool sf_seen = (sfcSeen[Id] = true);
template<int Id> inline bool sf_ff() { (void) &sf_seen<Id>; ++sfc[Id][0]; return false; }
template<int Id> inline bool sf_ft() { (void) &sf_seen<Id>; ++sfc[Id][1]; return true; }
template<int Id> inline bool sf_tf(bool c) { (void) &sf_seen<Id>; ++sfc[Id][c]; return c; }
struct SfcPrinter {
    ~SfcPrinter() {
        for (int i = 0; i < 8192; ++i)
            if (sfcSeen[i]) std::fprintf(stderr, "SFC %d %ld %ld\n", i, sfc[i][0], sfc[i][1]);
    }
};
inline SfcPrinter sfcPrinter;
}
'''

ins, n = {}, 0
for s in json.load(open(SITES)):
    if s["file"] not in ("search.cpp", "movepick.cpp") or s["id"] in skip:
        continue
    if s["kind"] == "and":
        opener, closer = "(", " || sf_ff<%d>())" % s["id"]
    elif s["kind"] == "or":
        opener, closer = "(", " && sf_ft<%d>())" % s["id"]
    elif s["kind"] == "if":
        # if (Move move = ...) declares something, leave it alone
        if re.match(r"(const\s+)?[A-Za-z_][\w:<>]*\s+[A-Za-z_]\w*\s*=[^=]", s["text"]):
            continue
        opener, closer = "sf_tf<%d>(bool(" % s["id"], "))"
    else:
        continue
    a, b = s["a"], s["b"]
    # At the same spot: closers before openers, inner closers first, outer openers first.
    ins.setdefault(s["file"], []).extend([(a, 1, a - b, opener), (b, 0, b - a, closer)])
    n += 1

for name, lst in ins.items():
    text = open(f"{SRC}/{name}").read()
    out, pos = [], 0
    for at, _, _, txt in sorted(lst, key=lambda x: x[:3]):
        out += [text[pos:at], txt]
        pos = at
    open(f"{SRC}/{name}", "w").write("".join(out) + text[pos:])

text = open(f"{SRC}/misc.h").read()
k = text.rindex("#endif")
open(f"{SRC}/misc.h", "w").write(text[:k] + HELPER + text[k:])
print("instrumented", n, "sites")
