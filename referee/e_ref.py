#!/usr/bin/env python3
"""Turn a Stockfish source dir into the node referee.

usage: e_ref.py SRC_DIR RULES.inc      (ref.sh runs it)

At random non-PV nodes the node is searched from the same state with the normal rule (0) and with
every rule from RULES.inc. If a verdict differs, a deeper and less reduced search decides who was
right. Then everything is rolled back, so the real search never notices.
Each anchor must be found exactly once, so a line that changed upstream fails loudly: fix it here.
"""
import os
import sys

SRC, RULES = sys.argv[1], open(sys.argv[2]).read()
HERE = os.path.dirname(os.path.abspath(__file__))


def edit(name, pairs):
    p = os.path.join(SRC, name)
    t = open(p).read()
    for old, new in pairs:
        n = t.count(old)
        assert n == 1, f"{name}: anchor found {n} times: {old[:90]!r}"
        t = t.replace(old, new)
    open(p, "w").write(t)


# "case n :" blocks that change r, then the code that replaces the hindsight step
lmr, child = RULES.split("//CHILD\n")
rules = int(lmr.split("//K ")[1].split()[0])
assert 2 <= rules <= 10, "//K must be 2 to 10"

probe = open(os.path.join(HERE, "probe.h")).read()
assert probe.count("RULES = 0;") == 1
open(os.path.join(SRC, "probe.h"), "w").write(probe.replace("RULES = 0;", f"RULES = {rules};"))

# Log every write to a history or to the TT, so it can be undone.
edit("history.h", [
    ('#include "position.h"\n', '#include "position.h"\n#include "probe.h"\n'),
    ("        T   val          = *this;\n",
     "        T   val          = *this;\n        Probe::log16(&entry, val);\n"),
])
edit("tt.cpp", [
    ('#include "thread.h"\n', '#include "thread.h"\n#include "probe.h"\n'),
    ("    const int shift   = KeyBits * index;\n",
     "    Probe::log_cluster(cluster);\n    const int shift   = KeyBits * index;\n"),
    ("void TTWriter::penalize(int penalty) {\n",
     "void TTWriter::penalize(int penalty) {\n    Probe::log_cluster(cluster);\n"),
])

JUDGE = r'''
    if constexpr (!PvNode)
        if (Probe::enabled && !Probe::on && !ss->excludedMove && ss->ply > 0 && Probe::take(depth))
        {
            static Stack saved[MAX_PLY + 16];
            const int    cnt = MAX_PLY + 4 - ss->ply;  // ss - 1 .. end of the stack array
            const u64    n0  = nodes;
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
edit("search.cpp", [
    ('#include "uci.h"\n', '#include "uci.h"\n#include "probe.h"\n'),
    ("    lowPlyHistory.fill(105);\n", "    Probe::start_position();\n    lowPlyHistory.fill(105);\n"),
    ("    depth = std::min(depth, MAX_PLY - 1);\n", "    depth = std::min(depth, MAX_PLY - 1);\n" + JUDGE),
    # an extra search must not touch the clock or the node limit
    ("    // Check for the available remaining time\n    if (is_mainthread())\n",
     "    // Check for the available remaining time\n    if (is_mainthread() && !Probe::on)\n"),
    ("            r += 696;\n",
     "            r += 696;\n\n            r -= Probe::refLess;\n            if (Probe::pol)\n"
     "                switch (Probe::pol)\n                {\n" + lmr +
     "                default :\n                    break;\n                }\n"),
    ("    if (priorReduction >= 3 && !opponentWorsening)\n        depth++;\n"
     "    if (priorReduction >= 2 && depth >= 2 && staticEvalDiff > 166)\n        depth--;\n", child),
])
edit("uci.cpp", [
    ('#include "ucioption.h"\n', '#include "ucioption.h"\n#include "probe.h"\n'),
    ("    dbg_print();\n\n    std::cerr << \"\\n===========================\"",
     "    dbg_print();\n    Probe::finish();\n\n    std::cerr << \"\\n===========================\""),
])
print("referee built in, rules:", rules)
