#!/usr/bin/env python3
# Template for cnt.sh: watch the search with Stockfish's own dbg_* counters (slots 0-31).
#   0-7   how big is the correction added to the static eval?
#   8-11  child node futility pruning: how often, and at what depth?
# Each anchor must be found exactly once, so a line that changed upstream fails loudly: fix it here.
import sys

SRC = sys.argv[1]


def patch(path, old, new):
    p = f"{SRC}/{path}"
    s = open(p).read()
    n = s.count(old)
    assert n == 1, f"{path}: anchor found {n} times: {old[:70]!r}"
    open(p, "w").write(s.replace(old, new))


patch("search.cpp",
"""    const auto correctionValue = correction_value(*this, pos, ss);

    // Step 4. Transposition table lookup""",
"""    const auto correctionValue = correction_value(*this, pos, ss);
    if (!ss->inCheck)
    {
        const int cv = correctionValue / 131072;  // in eval units, as added to the eval
        dbg_extremes_of(correctionValue, 0);      // raw
        dbg_extremes_of(cv, 1);
        dbg_mean_of(std::abs(cv), 2);
        dbg_stdev_of(cv, 3);
        dbg_hit_on(std::abs(cv) >= 16, 4);
        dbg_hit_on(std::abs(cv) >= 32, 5);
        dbg_hit_on(std::abs(cv) >= 64, 6);
        dbg_hit_on(std::abs(cv) >= 128, 7);
    }

    // Step 4. Transposition table lookup""")

patch("search.cpp",
"""        if (eval - futilityMargin >= beta)
            return (702 * beta + 322 * eval) / 1024;""",
"""        dbg_hit_on(eval - futilityMargin >= beta, 8);
        if (eval - futilityMargin >= beta)
        {
            dbg_hit_on(depth >= 6, 9);
            dbg_hit_on(depth >= 10, 10);
            dbg_mean_of(depth, 11);
            return (702 * beta + 322 * eval) / 1024;
        }""")
