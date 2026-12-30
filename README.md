# sf-compass

Scripts I use to test Stockfish ideas on my own machine (a shitty Ryzen 7 laptop) before I burn
Fishtest time on them. Fishtest decides, this tool just tells me what areas better to look at coz
I'm not super familiar with stockfish codebase, and also it helps LLM agents navigate their
reasoning more effectively (what changes are worth and what are bullshit, whether it collides
with other people's work etcetc.), hence the name - "compass".

Made it for myself. If it helps you too, cool.

## What it does

Finding leads, no games
- counts how often every condition in search.cpp and movepick.cpp actually decides anything (counters/)
- same for one condition I picked, ~10 min (count.sh)
- lists near-copies in the search and what differs between them (twins.py)
- conditions that get checked millions of times and never decide, how old the line is and who
  already tried to take it out (stale.py)

Judging an idea, no games
- is a pruning, reduction or extension rule right more often than the old one, ~15 min (referee/)
- does it still find mates, and are they as short (mate/)
- how much of a result could be just speed, at STC, LTC and VVLTC (speedshare.py)

Playing it
- patch vs base the way Fishtest does it: same book, paired games, pentanomial, nElo SPRT (sandbox.sh)
- quick run ~80 min, --deep overnight, --direction for two values of one constant
- fixed nodes, a time cap, or pick up a match that died (SF_NODES, SF_MINUTES, SF_RESUME)
- another book or Syzygy tables for both sides (SF_BOOK, SF_TB)
- every result says how many game pairs were the same game twice. at 98% the match never
  tested the patch, ask me how I know
- where the two games of a pair part, what the 50-move clock did, wins thrown away by tablebase (pgn/)
- nps of two builds side by side, +-0.3% in 5 min (speed.py)
- counters from real games with clocks and threads (selfplay.py). One process per side, --seed to get
  the same openings again, --nodes to get the same games again
- the same from games that end like Fishtest's, played by fastchess (counters/fc.sh)

Was it tried already (fishtest/)
- local copy of finished tests, searched in seconds (fishtest.py sync / search)
- every test of an idea by anyone, by time control and threads, running ones too (family.py REGEX)
- semantic search: finds old tests by what the patch does, not what the branch was called.
  It matches where the change is, which variables it touches and what kind of change it is
  (describe.py once, then family.py --like-diff my-branch). Plain rules, no AI model inside.
- pass rates of one kind of change at one place, like removals in LMR (family.py --rate)
- pass rates per place and kind of change: how many patches tried, how many passed LTC, the last
  90 days next to it (places.py)
- was this line already removed once (removals.py)
- what STC passes keep at LTC, by kind of patch (ledger.py)
- any test's Elo, pentanomial and diff (runinfo.py), by worker build (by_worker.py)
- what passed, failed, nearly passed, or passed and never got merged (recent.py, nearmiss.py, unmerged.py)

Checking the compass itself (grade/)
- draws finished Fishtest patches blind (sample.py), takes four quick local readings of each
  (signals.py), and says if the readings tell passes from fails (grade.py)

I ran it once on 143 small search patches with a known Fishtest verdict. Nothing was shown: no
reading told passes from fails (referee worth: AUC 0.59 on gainers, 0.53 on removals, 0.5 is a coin
toss). The sample could only have shown a strong signal, so read that as "not shown", not as
"useless". Numbers: referee/README.md, "Graded blind".

Also in here: build.sh (cached builds + bench), penta_llr.py, calib.py (my local results vs Fishtest).

## Setup

Linux or WSL, a C++ compiler, git, python3. rsync for counters/ and referee/, gh for diffs.

    ./setup-lab.sh
    SF_REPO=~/Stockfish ./sandbox.sh master my-branch

Without a login Fishtest only shows the last 30 days. For older tests make a read token on
your Fishtest user page and put it in FISHTEST_TOKEN.

## Reading a speed number

Two things speed.py can't see, and more pairs don't fix them:

- Don't time a binary while something else runs the same file. Processes started from one file share the
  net in memory, so the other job keeps it in the cache for that side and it looks faster. Time copies
  nobody else uses (cp both to new names).
- Two files are never timed quite the same, even with identical code in them. Try it: cp one binary twice
  and time the copies against each other. So I don't believe anything under 0.3% from one pair of files.
  For a small speedup build both sides a second time and see if it comes back.

## What it can't do

- See small gains. +1 to +3 Elo is way below what a laptop resolves. A SEND means
  "worth a Fishtest test" and that's it.
- The referee can't judge eval, history learning, the root or long time controls.
- Semantic search goes by place and variables. Same idea under new variable names, it won't connect.
- Tests whose diff was never fetched or whose branch got deleted have no code to search, only a name.
  It tells you how many.
- None of the quick readings tells you if a patch will pass Fishtest. I graded them blind (grade/)
  and none beat a coin toss by a margin 143 patches could show. They find bugs and show what a change
  touches. For the odds use fishtest/places.py.
- stale.py finds tests that are always true where they stand, not terms that are worth nothing.
  I checked it against what upstream removed later: of 26 conditions removed in the three months
  after 2026-09-29, 3 stood in its first 20 rows that day (all three were always-true tests) and 5 in
  the first 100 of 720. Nothing that needed a non-regression test was ever near the top, in two tries.
  Most of the first rows are guards the test positions can't trigger (threads, time, MultiPV,
  tablebases), you skip those by eye.
- places.py counts a patch at every place it touches and files it under the kind of the whole patch.
  Many tries at a place say where people look, not where the gains are.
- A test's diff starts at the last commit its two versions share, but the place of a change is looked
  up in the test's base commit. If the base has commits the branch lacks, a change can be filed under a
  neighbouring function. git merge-base BASE NEW tells you: if the answer is not BASE, read the diff
  before you trust the place.

Numbers are from that laptop (Ryzen 7 7735HS): ~3000 games/h at 5+0.05, +-5.6 Elo at
4000 games. More in counters/, referee/ and mate/.

GPLv3
