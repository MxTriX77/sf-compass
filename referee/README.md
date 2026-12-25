# referee

Judges a pruning, reduction or extension rule in minutes, without games.

A match on one PC sees about 6 Elo after 80 minutes. This sees a rule worth about 0.3% of nodes.
It's a filter for ideas, not a verdict.

How it works: during a normal bench run, at random non-PV nodes of depth 8 to 12, the node is
searched from the same state with the normal rules and with each of your rules. Every history and TT
write is logged and rolled back, so the real search never notices. Where the verdicts (fail high or
low) differ, a search 3 plies deeper with half a ply less reduction says who was right. Two uniform
shifts of the reduction give the price: how many right verdicts 1% more nodes buys.

## Run it

    export SF_REPO=~/Stockfish
    ../counters/setup.sh master                                 # once per base
    ./ref.sh example example.inc example-switches.py
    REF_SETS=fit ./ref.sh mytest my.inc my-switches.py          # first set only, half the time

4 threads. The example (8 rules, both sets) takes 5 minutes on an idle Ryzen 7 7735HS, a few times
that on a busy one. Load on the PC changes the time, not the result.

- my.inc (copy example.inc): first line //K 8 = number of rules, at most 10, and a //P n name line
  for each. Keep rules 1 and 2, the uniform +128 and -128, they set the price. A rule that changes
  the reduction r is a "case n :" block. It runs in step 18 right after "r += 696;" and can use r,
  move, moveCount, depth, newDepth, capture, givesCheck, priorCapture, priorReduction, cutNode,
  allNode, PvNode, ttData, eval, alpha, correctionValue, ss and pos (after the move). To switch a
  term off, undo it there. Put its average back if you want to know what it knows, not how big
  it is.
  The part after //CHILD replaces the hindsight depth step, so rules can live there too.
- my-switches.py (copy example-switches.py): for rules anywhere else. Pairs of old and new code, the
  new code tests Probe::pol == n. Not needed if all your rules are case blocks.

Each old piece of code must be found exactly once, so a line that changed upstream stops the build
with an "anchor found 0 times" error. The script also stops if the instrumented bench isn't the
base's bench: then a rule leaks into the normal search.

## Read it

Columns: node cost, log cost, changed verdicts that were right and wrong, net right per 10,000
judged nodes, the same at equal cost, and what that is worth in % of nodes.

1. Trust a rule that costs about nothing (within 0.5%) and wins verdicts by itself. The equal-cost
   column uses one straight price and flatters rules that save nodes: switching off extensions that
   are known to be good can read as a gain.
2. Two position sets: fit.fen (310) to explore, conf.fen (261) to confirm. Write your guess down
   first, and look at every rule you ran, not only the best one.
3. Put a rule with a known Fishtest result into every batch.
4. To cancel the referee's own bias, add the exact mirror image of your rule (same size, opposite
   sign) as another rule and run
   python3 mirror.py A B ~/sf-lab/referee/TAG/*.ref (A and B are the two rule numbers).
   Half the difference says if the direction is right, about 1.5 times as precisely as one rule.
   It is not the net gain.
5. Don't read a running job. The numbers swing a lot on the way.

## Calibration

Patches with a known Fishtest result. Worth is in % of nodes, both sets. First column: master of mid
December 2026, 323,019 judged nodes. Second: example.inc on 358d1948, 327,537 judged nodes. Run it
there and you should get the same numbers.

| change | Fishtest | worth | 358d1948 |
|---|---|---|---|
| depth cut after a near-miss null move, off | passed STC and LTC when added | -1.23 +- 0.17 | -1.24 +- 0.20 |
| alpha - eval in LMR, off | passed STC and LTC when added | -0.60 +- 0.25 | -0.27 +- 0.28 |
| razoring only at all nodes, off | passed STC and LTC when added | -0.06 +- 0.16, missed | -0.29 +- 0.18 |
| late-move limit halved at cut nodes | -2.0 +- 1.9 Elo | -2.30 +- 0.39 | -2.59 +- 0.43 |
| prior_red_curr_red_less_red, on | -0.1 +- 0.45 Elo | +0.02 +- 0.11 | +0.05 +- 0.13 |
| cut node reduction by prior reduction, on | passed STC, failed LTC | +1.27 +- 0.32 | +1.41 +- 0.36 |
| blending_node_type2, on | passed STC and LTC | +0.84 +- 0.28 (against its mirror) | |
| late-move pruning off | -7.3 +- 2.4 Elo | -8.9 +- 0.7 | |

Over 38 finished tests (33 of them removals) the best guess for a removal is -1.0 + 0.39 x worth
Elo: a term that reads zero still costs about 1 Elo on average.

A good reading earns a match, nothing more. The new rule it liked most (+2.8% +- 0.5%) then scored
-1.4 +- 2.8 Elo in 5,274 fixed-node games.

## What it can't judge

- The evaluation and its corrections, because the judge uses the same evaluation. Not reading one
  correction table looked like -8.7%.
- History learning: everything is rolled back after each judged node.
- What happens outside the judged subtree: return values, the ttPv flag, tests on stored TT depth.
  The depth test of the small ProbCut reads zero here, and without it Fishtest lost 23 Elo.
- The root, PV nodes, depth above ~13, speed, time management, long time controls.
