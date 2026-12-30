#!/usr/bin/env python3
"""Turn a Stockfish source dir into the node referee.

usage: e_ref.py SRC_DIR RULES.inc      (ref.sh runs it)

At random non-PV nodes the node is searched from the same state with the normal rule (0) and with
every rule from RULES.inc. If a verdict differs, a deeper and less reduced search decides who was
right. Then everything is rolled back, so the real search never notices.
Each anchor must be found exactly once, so a line that changed upstream fails loudly: fix it here.

Works on masters back to October 2025: an anchor with several spellings is a list of (old, new), exactly one
of them must be found. Numbers that only drifted are matched as numbers. If the part after //CHILD is empty,
the base keeps its own hindsight step.
"""
import os
import re
import sys

SRC, RULES = sys.argv[1], open(sys.argv[2]).read()
HERE = os.path.dirname(os.path.abspath(__file__))


def check(ok, message):
    if not ok:
        sys.exit(message + ", nothing built")


def edit(name, pairs):
    p = os.path.join(SRC, name)
    t = open(p).read()
    for spellings in pairs:
        if isinstance(spellings, tuple):
            spellings = [spellings]
        found = [(t.count(old), old, new) for old, new in spellings if t.count(old)]
        check(len(found) <= 1, f"{name}: two spellings of one anchor found: {spellings[0][0][:90]!r}")
        n, old, new = found[0] if found else (0, spellings[0][0], "")
        check(n == 1, f"{name}: anchor found {n} times: {old[:90]!r}")
        t = t.replace(old, new)
    open(p, "w").write(t)


# "case n :" blocks that change r, then the code that replaces the hindsight step
check(RULES.count("//CHILD\n") == 1, "the rules file needs one //CHILD line")
lmr, child = RULES.split("//CHILD\n")
k = re.search(r"//K (\d+)", lmr)
check(k and 2 <= int(k[1]) <= 10, "//K must be 2 to 10")
rules = int(k[1])


def read(name):
    return open(os.path.join(SRC, name)).read()


def drifted(name, pattern, usual):
    """The one line that matches the pattern (a number in it drifted), else the usual one, which then fails."""
    m = re.findall(pattern, read(name), re.M)
    return m[0] if len(m) == 1 else usual


probe = open(os.path.join(HERE, "probe.h")).read()
assert probe.count("RULES = 0;") == 1
open(os.path.join(SRC, "probe.h"), "w").write(probe.replace("RULES = 0;", f"RULES = {rules};"))

# Log every write to a history or to the TT, so it can be undone.
edit("history.h", [
    ('#include "position.h"\n', '#include "position.h"\n#include "probe.h"\n'),
    [("        T   val          = *this;\n",
      "        T   val          = *this;\n        Probe::log16(&entry, val);\n"),
     ("        entry += clampedBonus - entry * std::abs(clampedBonus) / D;\n",  # 2025
      "        Probe::log16(&entry, entry);\n"
      "        entry += clampedBonus - entry * std::abs(clampedBonus) / D;\n")],
])
# Until the end of June 2026 the writer knows only the entry. A cluster is 32 bytes and 32-byte aligned
# (the table comes from aligned_large_pages_alloc), so the entry's address gives the cluster.
tt = read("tt.cpp")
new_tt = "KeyBits * index" in tt
if not new_tt:
    check(tt.count("static_assert(sizeof(Cluster) == 32") == 1 and tt.count("TTEntry entry[ClusterSize];") == 1,
          "tt.cpp: anchor not found, unknown cluster layout")
CLUSTER = "cluster" if new_tt else "reinterpret_cast<void*>(reinterpret_cast<uintptr_t>(entry) & ~uintptr_t(31))"
tt_edits = [
    ('#include "thread.h"\n', '#include "thread.h"\n#include "probe.h"\n'),
    [("    const int shift   = KeyBits * index;\n",
      "    Probe::log_cluster(cluster);\n    const int shift   = KeyBits * index;\n"),
     ("    const auto key21 = keys >> KeyBits * index & MASK21;\n",  # end of October 2026
      "    Probe::log_cluster(cluster);\n    const auto key21 = keys >> KeyBits * index & MASK21;\n"),
     ("    entry->save(k, v, pv, b, d, m, ev, ",
      f"    Probe::log_cluster({CLUSTER});\n    entry->save(k, v, pv, b, d, m, ev, ")],
]
if new_tt or "penalize" in tt + read("tt.h") + read("search.cpp"):  # did not exist before June 2026
    HEAD = "void TTWriter::penalize(int penalty) {"
    tt_edits.append([(HEAD + "\n", f"{HEAD}\n    Probe::log_cluster({CLUSTER});\n"),
                     (HEAD + " entry->depth8 -= penalty; }", f"{HEAD}\n    Probe::log_cluster({CLUSTER});\n    entry->depth8 -= penalty;\n}}")])
edit("tt.cpp", tt_edits)

JUDGE = r'''
    if constexpr (!PvNode)
        if (Probe::enabled && !Probe::on && !ss->excludedMove && ss->ply > 0 && Probe::take(depth))
        {
            static Stack saved[MAX_PLY + 16];
            const int    cnt = MAX_PLY + 4 - ss->ply;  // ss - 1 .. end of the stack array
            const uint64_t n0 = nodes;
            Probe::Rec   R;
            std::memset(&R, 0, sizeof(R));
            std::memcpy(static_cast<void*>(saved), ss - 1, cnt * sizeof(Stack));
            auto run = [&](int pol, int less, Depth d, int32_t& v, int32_t& n) {
                Probe::on      = true;
                Probe::pol     = pol;
                Probe::refLess = less;
                v              = search<NonPV>(pos, ss, alpha, beta, d, cutNode);
                n              = int32_t(nodes - n0);
                Probe::on      = false;
                Probe::pol = Probe::refLess = 0;
                R.ttPv                      = ss->ttPv;
                Probe::rollback();
                std::memcpy(static_cast<void*>(ss - 1), saved, cnt * sizeof(Stack));
                nodes = n0;
                Probe::extraNodes += n;
            };
            run(0, 0, depth, R.v[0], R.n[0]);
            if (R.n[0] >= 30)
            {
                bool differ = false;
                for (int k = 1; k <= Probe::RULES; ++k)
                {
                    run(k, 0, depth, R.v[k], R.n[k]);
                    differ |= (R.v[k] >= beta) != (R.v[0] >= beta);
                }
                R.vT = VALUE_NONE;
                if (differ)
                    run(0, 512, depth + 3, R.vT, R.nT);
                R.pos    = Probe::posIdx;
                R.depth  = depth;
                R.cut    = cutNode;
                R.red    = (ss - 1)->reduction;
                R.alpha  = alpha;
                R.seek   = seekMate;
                R.pieces = pos.count<ALL_PIECES>();
                std::fwrite(&R, sizeof(R), 1, Probe::out);
                ++Probe::samples;
            }
        }
'''
if "seekMate" not in read("search.h"):  # came in autumn 2026
    JUDGE = JUDGE.replace("R.seek   = seekMate;", "R.seek   = 0;")
fill = drifted("search.cpp", r"^    lowPlyHistory\.fill\(\d+\);\n", "    lowPlyHistory.fill(105);\n")
# the base reduction offset is the line right before "r -= moveCount * ..."
offset = drifted("search.cpp", r"^ +r \+= \d+;[^\n]*\n(?=\n? +r -= moveCount \* )", "            r += 696;\n")
HINDSIGHT = ("    if (priorReduction >= 3 && !opponentWorsening)\n        depth++;\n"
             "    if (priorReduction >= 2 && depth >= 2 && staticEvalDiff > 166)\n        depth--;\n")
edit("search.cpp", [
    ('#include "uci.h"\n', '#include "uci.h"\n#include "probe.h"\n'),
    (fill, "    Probe::start_position();\n" + fill),
    ("    depth = std::min(depth, MAX_PLY - 1);\n", "    depth = std::min(depth, MAX_PLY - 1);\n" + JUDGE),
    # an extra search must not touch the clock or the node limit
    ("    // Check for the available remaining time\n    if (is_mainthread())\n",
     "    // Check for the available remaining time\n    if (is_mainthread() && !Probe::on)\n"),
    (offset, offset + "\n            r -= Probe::refLess;\n            if (Probe::pol)\n"
     "                switch (Probe::pol)\n                {\n" + lmr +
     "                default :\n                    break;\n                }\n"),
] + ([(HINDSIGHT, child)] if child.strip() else []))
edit("uci.cpp", [
    ('#include "ucioption.h"\n', '#include "ucioption.h"\n#include "probe.h"\n'),
    ("    dbg_print();\n\n    std::cerr << \"\\n===========================\"",
     "    dbg_print();\n    Probe::finish();\n\n    std::cerr << \"\\n===========================\""),
])
print("referee built in, rules:", rules)
