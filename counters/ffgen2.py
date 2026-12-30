#!/usr/bin/env python3
"""Put a counter on every ternary and every std::min / max / clamp.

usage: cx.sh ff2 ffgen2.py, then ff2show.py ff2      (cx.sh calls it with SRC_DIR)

  C ? a : b            ->  sf_tf<id>(C) ? a : b       counts: C false / C true
  std::min(a, b)       ->  sf_min<id>(a, b)           counts: a wins / b wins (max too)
  std::clamp(x, l, h)  ->  sf_clamp<id>(x, l, h)      counts: low bound binds / high bound binds,
                                                      id + 1: neither
"""
import json
import os
import re
import sys

SRC = sys.argv[1]
SITES = os.path.expanduser(os.environ.get("SF_LAB", "~/sf-lab")) + "/counters/sites.json"

HELPER = r'''
#include <algorithm>
#include <cstdio>
namespace Stockfish {
inline long sfc[8192][2];
inline bool sfcSeen[8192];
template<int Id> inline const bool sf_seen = (sfcSeen[Id] = true);
template<int Id> inline bool sf_tf(bool c) { (void) &sf_seen<Id>; ++sfc[Id][c]; return c; }
template<int Id, typename T> inline T sf_min(const T& a, const T& b) {
    (void) &sf_seen<Id>; ++sfc[Id][b < a]; return std::min(a, b);
}
template<int Id, typename T> inline T sf_max(const T& a, const T& b) {
    (void) &sf_seen<Id>; ++sfc[Id][a < b]; return std::max(a, b);
}
template<int Id, typename T> inline T sf_clamp(const T& x, const T& lo, const T& hi) {
    (void) &sf_seen<Id>;
    if (x < lo) ++sfc[Id][0]; else if (hi < x) ++sfc[Id][1]; else ++sfc[Id + 1][0];
    return std::clamp(x, lo, hi);
}
struct SfcPrinter {
    ~SfcPrinter() {
        for (int i = 0; i < 8192; ++i)
            if (sfcSeen[i] || sfc[i][0]) std::fprintf(stderr, "SFC %d %ld %ld\n", i, sfc[i][0], sfc[i][1]);
    }
};
inline SfcPrinter sfcPrinter;
}
'''

sites, n = {}, 0
for s in json.load(open(SITES)):
    sites.setdefault(s["file"], []).append(s)
for name, lst in sites.items():
    text = open(f"{SRC}/{name}").read()
    edits = []  # (from, to, new text)
    for s in lst:
        a, b, i, code = s["a"], s["b"], s["id"], text[s["a"]:s["b"]]
        if s["kind"] == "tern":
            if "search<" in code or re.match(r"(if|else|for|while)\b", code):
                continue  # template arguments, or a statement the scanner cut in the wrong place
            r = code.rfind("return ")
            if r >= 0:
                a += r + 7
            edits += [(a, a, "sf_tf<%d>(bool(" % i), (b, b, "))")]
        elif s["kind"] in ("min", "max", "clamp"):
            mo = re.match(r"std::\w+\s*\(", code)
            edits.append((a, a + mo.end(), "sf_%s<%d>(" % (s["kind"], i)))
        else:
            continue
        n += 1
    out, pos = [], 0
    for a, b, txt in sorted(edits, key=lambda e: e[:2]):
        assert a >= pos, f"{name}: two edits overlap at offset {a}"
        out += [text[pos:a], txt]
        pos = b
    open(f"{SRC}/{name}", "w").write("".join(out) + text[pos:])

text = open(f"{SRC}/misc.h").read()
k = text.rindex("#endif")
open(f"{SRC}/misc.h", "w").write(text[:k] + HELPER + text[k:])
print("instrumented", n, "sites")
