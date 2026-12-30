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
    ./force.sh mytest 4 my.diff                                 # is rule 4 really my patch?

4 threads. The example (9 rules, both sets) takes 5 to 10 minutes on a Ryzen 7 7735HS, more on a
busy one. Load on the PC changes the time, not the result. Killed it? Run the same line again, it
starts over.

- my.inc (copy example.inc): first line //K 8 = number of rules, at most 10, and a //P n name line
  for each. Keep rules 1 and 2, the uniform +128 and -128, they set the price. A rule that changes
  the reduction r is a "case n :" block. It runs in step 18 right after "r += 696;" and can use r,
  move, moveCount, depth, newDepth, capture, givesCheck, priorCapture, priorReduction, cutNode,
  allNode, PvNode, ttData, eval, alpha, correctionValue, ss and pos (after the move). To switch a
  term off, undo it there. Put its average back if you want to know what it knows, not how big
  it is.
  The part after //CHILD replaces the hindsight depth step, so rules can live there too. Leave it
  empty and the base keeps its own.
- my-switches.py (copy example-switches.py): for rules anywhere else. Pairs of old and new code, the
  new code tests Probe::pol == n. Not needed if all your rules are case blocks.

Each old piece of code must be found exactly once. If a line changed upstream, the build stops with
one line that names it: "search.cpp: anchor found 0 times: ...". The script also stops if the
instrumented bench isn't the base's bench: then a rule leaks into the normal search.

## On an older base

A patch is best judged on the master it was written for. The referee builds on masters from October
2025 to the end of December 2026:

    ../counters/setup.sh 5d03b6e5
    ./ref.sh old my.inc my-switches.py

The referee finds its own lines there, also where they were spelled differently. Your lines are up
to you: copy the old code from that base, not from today's master. The rules of the example are
December 2026 code, so for an older base start from a copy without rules 3 to 8. Keep 1, 2 and the
control, and number them without gaps (the control's number is in both files).

setup.sh deletes the last base. For two bases at once give each its own SF_LAB.

## Is my rule really my patch?

A rule is your patch written a second time, and that's easy to get wrong. So after ref.sh:

    ./force.sh mytest 4 my.diff

It takes the program that was just judged, switches rule 4 on everywhere and runs a plain bench. Next
to it: the base with my.diff applied. Same node count, same patch.

- SAME: the rule does what the patch does.
- DIFFERENT: it doesn't. Fix the rule, the reading is about something else.
- SAME-NOBITE: equal, but the patch doesn't change the bench at all, not even bench 16 1 16. That
  proves nothing, compare the code by eye.

Write the whole patch into the rule, the PV part too. The referee never sees it (it only judges
non-PV nodes), but without it the check says DIFFERENT.

Exit code: 0 for SAME and SAME-NOBITE, 1 for DIFFERENT, 2 if it couldn't check. A ready binary works
in place of the diff.

## Read it

Columns: node cost, log cost, changed verdicts that were right and wrong, net right per 10,000
judged nodes, the same at equal cost, and what that is worth in % of nodes.

1. Trust a rule that costs about nothing (within 0.5%) and wins verdicts by itself. The equal-cost
   column uses one straight price and flatters rules that save nodes: switching off extensions that
   are known to be good can read as a gain.
2. Two position sets: fit.fen (310) to explore, conf.fen (261) to confirm. Write your guess down
   first, and look at every rule you ran, not only the best one.
3. Put a rule with a known Fishtest result into every batch. The example has one for any base:
   "known: OFF late-move pruning". It must read below -4% of nodes and at least 5 standard errors
   below zero. The line under each table says "control: OK" or "control: NOT MET". If it's not met
   on both sets together, throw the run away. Keep the name exactly like that, the check looks for it.
   With REF_NODES turned down it can miss just for lack of nodes.
4. To cancel the referee's own bias, add the exact mirror image of your rule (same size, opposite
   sign) as another rule and run
   python3 mirror.py A B ~/sf-lab/referee/TAG/*.ref (A and B are the two rule numbers).
   Half the difference says if the direction is right, about 1.5 times as precisely as one rule.
   It is not the net gain.
5. Don't read a running job. The numbers swing a lot on the way.

## Calibration

Patches with a known Fishtest result. Worth is in % of nodes, both sets. First column: master of mid
December 2026, 323,019 judged nodes. Second: example.inc on 358d1948, 327,537 judged nodes. Third:
example.inc on 2d917461, 326,697 judged nodes. Run it there and you should get the same numbers.

| change | Fishtest | worth | 358d1948 | 2d917461 |
|---|---|---|---|---|
| depth cut after a near-miss null move, off | passed STC and LTC when added | -1.23 +- 0.17 | -1.24 +- 0.20 | -1.28 +- 0.17 |
| alpha - eval in LMR, off | passed STC and LTC when added | -0.60 +- 0.25 | -0.27 +- 0.28 | -0.27 +- 0.26 |
| razoring only at all nodes, off | passed STC and LTC when added | -0.06 +- 0.16, missed | -0.29 +- 0.18 | -0.25 +- 0.16 |
| late-move limit halved at cut nodes | -2.0 +- 1.9 Elo | -2.30 +- 0.39 | -2.59 +- 0.43 | -1.62 +- 0.36 |
| prior_red_curr_red_less_red, on | -0.1 +- 0.45 Elo | +0.02 +- 0.11 | +0.05 +- 0.13 | +0.13 +- 0.11 |
| cut node reduction by prior reduction, on | passed STC, failed LTC | +1.27 +- 0.32 | +1.41 +- 0.36 | +1.28 +- 0.30 |
| blending_node_type2, on | passed STC and LTC | +0.84 +- 0.28 (against its mirror) | | |
| late-move pruning off (the control) | -7.3 +- 2.4 Elo | -8.9 +- 0.7 | -7.68 +- 0.57 | -7.51 +- 0.51 |

The control on older bases: -5.79 +- 0.48 on 75edbee0 (October 2025), -8.15 +- 0.46 on e4a63548 and
-8.80 +- 0.52 on 9d2ba2be (June 2026), -6.94 +- 0.50 on 5d03b6e5 (November 2026).

Over 38 finished tests (33 of them removals) the best guess for a removal is -1.0 + 0.39 x worth
Elo: a term that reads zero still costs about 1 Elo on average.

A good reading earns a match, nothing more. The new rule it liked most (+2.8% +- 0.5%) then scored
-1.4 +- 2.8 Elo in 5,274 fixed-node games.

## Graded blind

The table above is patches I picked. For a fair test I drew 80 finished Fishtest patches blind
(../grade/sample.py): small search patches tested between October 2025 and December 2026, gainers
that passed STC and LTC against gainers that failed, removals that passed against removals that
failed. Each one was written as a rule on the master it was tested on, every rule was checked with
force.sh, and everything was graded once at the end.

- 23 of the 80 were things the referee can't judge (history bonus sizes, time management, root or PV
  only). 57 were read: all 57 rules SAME in force.sh, the control OK in every run.
- Worth did not tell passes from fails. AUC 0.59 (0.37 to 0.80) for gainers, 14 passed against 14
  failed, and 0.53 (0.28 to 0.74) for removals, 11 against 18. Changed verdicts: 0.57 and 0.55. 0.5 is
  a coin toss. With this few patches only an AUC of about 0.76 or more could have shown, so this is
  "not shown", not "it doesn't work".
- Reading rule 1 (cost-neutral and wins verdicts by itself) said yes to 1 of the 14 gainers that
  passed and to none of the 14 that failed. Right when it speaks, but it stays silent on nearly
  everything. Don't drop an idea because of that.
- The line for removals (-1.0 + 0.39 x worth) was off by 3.8 Elo on average on 29 removals it had not
  seen. "Always -1.4 Elo" did just as well. Don't use it as a forecast.
- Among the removals that failed, the ones that changed more verdicts lost more Elo (rank correlation
  +0.67, 18 patches). That is about size: a removal that changes little loses little. It still doesn't
  say which ones pass: 5 of the 7 removals under 1 changed verdict in 10,000 judged nodes failed.
- One removal of a stored-depth test read +5.3% of nodes and failed STC. That's the limit named
  below, with a number.

So use the referee to see what a rule does at the nodes it touches and to compare forms of one rule.
It was not shown to predict Fishtest.

## What it can't judge

- The evaluation and its corrections, because the judge uses the same evaluation. Not reading one
  correction table looked like -8.7%.
- History learning: everything is rolled back after each judged node.
- What happens outside the judged subtree: return values, the ttPv flag, tests on stored TT depth.
  The depth test of the small ProbCut reads zero here, and without it Fishtest lost 23 Elo.
- The root, PV nodes, depth above ~13, speed, time management, long time controls.
