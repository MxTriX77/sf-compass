#!/usr/bin/env python3
"""What the 50-move clock did in a patch-vs-base match played by sandbox.sh.

  clocks.py PGN [--list]

For a patch that touches draws, shuffling, the 50-move rule or TT cutoffs near it: how many games
got to a clock of 60, 70, 80, 90 and 96, who was to move there, how those games ended, and who
stood better when the clock got to 80 and 96 and whether that side still won. Then the same for the
pairs whose two games differ, the only ones that say anything about the patch.

  --list   the pairs with a game at 96+, one per line

The clock is replayed from the moves (pawn move or capture = 0, else +1), starting from the
counter in the opening FEN. Evals are the ones fastchess writes into the PGN.
Engines must be named "patch" and "base" (sandbox.sh does that).
"""
import collections
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python3 -I leaves this folder out
sys.dont_write_bytecode = True  # no __pycache__ in the repo
from diverge import VALUE, clocks, load, parting  # noqa: E402

LIMITS = (60, 70, 80, 90, 96)
EVAL = re.compile(r"^([+-]?)(M?)(\d+(?:\.\d+)?)/")

args = [x for x in sys.argv[1:] if not x.startswith("--")]
if len(args) != 1 or set(sys.argv[1:]) - set(args) - {"--list"}:
    sys.exit(__doc__)


def why(g):
    m = re.search(r", ([A-Z][A-Za-z0-9 \-]*)", g["moves"][-1][1]) if g["moves"] else None
    return m[1] if m else g["h"].get("Termination", "?")


def white_eval(comment, white_moved):
    """The mover's eval in pawns, seen from White; a mate counts as 100."""
    m = EVAL.match(comment)
    if not m:
        return None
    v = (100.0 if m[2] else float(m[3])) * (-1 if m[1] == "-" else 1)
    return v if white_moved else -v


games = []
pairs = load(args[0])
for rnd, pair in pairs.items():
    for patch_white, (h, moves) in pair.items():
        first_white = h["FEN"].split()[1] == "w"
        res = VALUE[h["Result"]]
        games.append({"h": h, "moves": moves, "round": rnd, "pw": patch_white, "first_white": first_white,
                      "clocks": clocks(h["FEN"], moves), "patch": res if patch_white else 1 - res,
                      "evals": [white_eval(c, (i % 2 == 0) == first_white) for i, (_, c) in enumerate(moves)]})


def wld(gs):
    c = collections.Counter(g["patch"] for g in gs)
    return f"patch W {c[1]} L {c[0]} D {c[0.5]}"


def better(gs, lim):
    """Who stood better when the clock first got to lim, and what that side scored."""
    t = collections.Counter()
    for g in gs:
        i = next((i for i, c in enumerate(g["clocks"]) if c >= lim), None)  # may be after the last move
        if i is None:
            continue
        e = [x for x in g["evals"][max(0, i - 1):i + 1] if x is not None]
        e = sum(e) / len(e) if e else 0.0
        if abs(e) < 0.5:
            t["level", g["patch"]] += 1
        else:
            strong_patch = (e > 0) == g["pw"]
            t["patch better" if strong_patch else "base better", g["patch"] if strong_patch else 1 - g["patch"]] += 1
    return "; ".join(f"{k}: won {t[k, 1]} drew {t[k, 0.5]} lost {t[k, 0]}" for k in ("patch better", "base better", "level"))


print(f"games {len(games)}, {wld(games)}")
print("endings:", dict(collections.Counter(why(g) for g in games).most_common()))
plies = sum(len(g["moves"]) for g in games)
for lim in LIMITS:
    hit = [g for g in games if max(g["clocks"]) >= lim]
    who = collections.Counter()
    for g in games:
        for i, c in enumerate(g["clocks"][:-1]):
            if c >= lim:
                who["patch" if ((i % 2 == 0) == g["first_white"]) == g["pw"] else "base"] += 1
    print(f"clock {lim}+: games {len(hit)} ({100 * len(hit) / max(len(games), 1):.2f}%), {wld(hit)}; moves made there "
          f"{sum(who.values())} ({100 * sum(who.values()) / max(plies, 1):.4f}%; patch {who['patch']}, base {who['base']}); "
          f"ended {dict(collections.Counter(why(g) for g in hit).most_common())}")
for lim in (80, 96):
    print(f"at clock {lim}: {better(games, lim)}")

# pairs: are the two games the same game with colours swapped?
full = [p for p in pairs.values() if len(p) == 2]
part = {id(p): parting(p[True][1], p[False][1]) for p in full}
diff = [p for p in full if part[id(p)] is not None]
print(f"\npairs {len(full)} (+{len(pairs) - len(full)} half pairs): identical move for move {len(full) - len(diff)} "
      f"({100 * (len(full) - len(diff)) / max(len(full), 1):.1f}%), different {len(diff)}")
by_round = collections.defaultdict(dict)
for g in games:
    by_round[g["round"]][g["pw"]] = g
diff_games = [g for p in by_round.values() if len(p) == 2 and parting(p[True]["moves"], p[False]["moves"]) is not None
              for g in p.values()]
score = collections.Counter(p[True]["patch"] + p[False]["patch"] for p in by_round.values()
                            if len(p) == 2 and parting(p[True]["moves"], p[False]["moves"]) is not None)
print("score of the patch in the different pairs: " + ", ".join(f"{x}: {score[x]}" for x in (2, 1.5, 1, 0.5, 0)))
where = collections.Counter()
for p in by_round.values():
    if len(p) == 2:
        i = parting(p[True]["moves"], p[False]["moves"])
        if i is not None:
            where[p[True]["clocks"][i] // 10 * 10] += 1
print("clock at the first different move: " + ", ".join(f"{k}-{k + 9}: {v}" for k, v in sorted(where.items())))
for lim in (80, 96):
    hit = [g for g in diff_games if max(g["clocks"]) >= lim]
    print(f"different pairs, games at {lim}+: {len(hit)}, {wld(hit)}; {better(hit, lim)}")
if "--list" in sys.argv:
    for rnd, p in sorted(by_round.items(), key=lambda kv: int(kv[0]) if kv[0].isdigit() else 0):
        if len(p) == 2 and any(max(g["clocks"]) >= 96 for g in p.values()):
            print(rnd, p[True]["h"]["FEN"], "| patch White:", p[True]["h"]["Result"], why(p[True]), max(p[True]["clocks"]),
                  "| base White:", p[False]["h"]["Result"], why(p[False]), max(p[False]["clocks"]))
