#!/usr/bin/env python3
"""How much Elo is a speedup worth by itself at STC, LTC and VVLTC?

usage: speedshare.py SPEEDUP_PERCENT [CI_PERCENT]      numbers from speed.py, e.g. speedshare.py 1.85 0.3

For a patch that removes code and is also faster: a non-regression pass can be the speed and
nothing else. This prints what the speed alone is worth and how that fades at long time controls.

Model: Elo = K * ln(1 + speedup), i.e. x% more speed counts as x% more time. K (low .. high):

  STC   10+0.1       163 (150 .. 175)   1.6 Elo per 1%
      20% time odds, 12+0.12 vs 10+0.1, 1 thread, 16MB, UHO_Lichess_4852_v1 (Fishtest's book),
      SF 16, 16.1, 17 and 17.1 together: 29.8 +- 1.9 Elo, 59.2 +- 3.8 nElo.
      Stockfish wiki, "Useful data", "Elo gain with time odds".
  LTC   60+0.6        85 (80 .. 111)    0.85 Elo per 1%
      SF14 at 40+0.4, 60+0.6 and 80+0.8 against SF17 at 10+0.1, same book, 71680 games per point:
      85.5 +- 2.7 Elo per e-fold of time. Stockfish discussion #3402, the 2024 tables.
      Not a self-play match at 60+0.6, so the high end is the STC rate x 0.68, the LTC/STC ratio
      of the wiki's 2020 fit.
  VVLTC 60+0.6 8th    60 (45 .. 75)     0.6 Elo per 1%
      Extrapolated, I found no time odds match at VVLTC. 8 threads give 82% of the Elo of 8x the
      time (wiki, "Threading efficiency"), about 5.5x, so ~330+3.3 on one thread. SF14 at 240+2.4
      to 480+4.8 against SF17 at 60+0.6: 60 +- 2.4 Elo per e-fold (#3402). +-25% on top for the guess.

nElo = Elo x 2.05 / 2.15 / 2.4 at STC / LTC / VVLTC: median over the pentanomials in master's
commit messages since June 2026 (173, 79 and 8 tests). Fishtest's SPRT bounds are nElo.

The numbers people usually quote, 2.10 Elo per 1% at STC and 1.43 at LTC, are the wiki's
"Elo from speedups" fit from 2020, before NNUE and the UHO book. Today's matches give less.

Limits:
- a few matches, not a fit over many tests. LTC and VVLTC lean on SF14, not on current master.
- the % from your PC is not the % the workers get. The two biggest merged speedups that came
  with a local number: "up to" 9.9% scored +10.0 +- 3.5 Elo at STC (38e61663), 5.4% scored
  +4.3 +- 2.2 (3ae76847). That is around 0.6x of the table. Read the output as "up to".
- it says what the speed is worth, not what the removed code was worth. Only a test at fixed
  nodes (or a longer time control) separates the two.
"""
import math
import sys

#       name     tc                 K    low  high  nElo per Elo
RATES = [("STC", "10+0.1", 163, 150, 175, 2.05),
         ("LTC", "60+0.6", 85, 80, 111, 2.15),
         ("VVLTC", "60+0.6 8th", 60, 45, 75, 2.4)]

try:
    s = float(sys.argv[1].rstrip("%"))
    ci = abs(float(sys.argv[2].rstrip("%"))) if len(sys.argv) > 2 else 0.0
    assert len(sys.argv) <= 3 and s - ci > -100
except (IndexError, ValueError, AssertionError):
    sys.exit(__doc__)


def elo(k, pct):
    return k * math.log(1 + pct / 100)


print(f"speedup {s:+.2f}%" + (f" +- {ci:.2f}%" if ci else "") + ": what the speed alone is worth\n")
print(f"{'':19s}{'Elo':24s}{'nElo':24s}Elo per 1%")
mid = []
for name, tc, k, lo, hi, n in RATES:
    ends = [elo(kk, p) for kk in (lo, hi) for p in (s - ci, s + ci)]
    e, a, b = elo(k, s), min(ends), max(ends)
    mid.append((name, e * n))
    print(f"{name:6s}{tc:13s}{f'{e:+.1f} ({a:+.1f} .. {b:+.1f})':24s}"
          f"{f'{e * n:+.1f} ({a * n:+.1f} .. {b * n:+.1f})':24s}{k * math.log(1.01):.2f}"
          + ("   extrapolated" if name == "VVLTC" else ""))
print("\nA non-regression SPRT <-1.75,0.25> (nElo) passes about half the time at -0.75 nElo.")
if s > 0:
    print("With this speedup the patch can lose this much in play and still get there:")
    print("  " + ", ".join(f"{name} {v + 0.75:.1f} nElo" for name, v in mid))
print("Sources and limits are at the top of this file. The % is from your PC: read it as \"up to\".")
