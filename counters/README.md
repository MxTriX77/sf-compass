# counters

How often does a piece of the search actually decide anything? A count says how big the set is
that an idea touches. Takes minutes, no games.

Every job runs on one thread at lowest priority, so it can sit next to a match or a Fishtest worker.
Only fc.sh is different: it plays games, 4 at once by default, and waits for a running sandbox match.
Needs rsync on top of what the other scripts need.

    export SF_REPO=~/Stockfish
    ./setup.sh master          # once per base, a few minutes
    ./ff.sh                    # count everything
    python3 ffshow.py 50       # show what decides less than 50 times per million nodes

## What's in it

- setup.sh [REF] [JOBS] - exports the ref, builds it without LTO (rebuilds get about twice as fast,
  bench doesn't change), saves its node counts. Run it again when your base changes: it deletes the
  old base and all counter builds. To count on a branch, give the branch as REF.
- ff.sh, then ffshow.py [MAXRATE] [and|or|if] - one build that counts every && / || operand and
  every if of search.cpp and movepick.cpp: how often is it the part that decides?
  Exact for the last operand of a chain, an upper bound for the earlier ones.
- cx.sh ff2 ffgen2.py, then ff2show.py ff2 - the same for ternaries and std::min / max / clamp:
  which side wins, which bound binds.
- cx.sh NAME EDIT.py - exact counters for conditions you pick. Copy e_exact1.py and edit it.
- cnt.sh NAME EDIT.py [extra] - same with Stockfish's own dbg_hit_on / dbg_mean_of / ...
  Copy e_exact2.py.
- fc.sh NAME GAMES [SEED] - the counters of a cnt.sh build from whole games instead of positions.
  fastchess plays the build against itself with Fishtest's book, draw rule and time control and without
  a resign rule. For code that only matters late in a game, or only with a clock. Your edit has to print
  the counters after every move, the two lines for that are at the top of the script. Needs
  ../setup-lab.sh. SF_NODES, SF_MINUTES, SF_TC and SF_CONCURRENCY as in sandbox.sh.
- fcsum.py DIR... - adds up the counters of one or more fc.sh runs, also while they still play. Shows
  the range of every rate and how much of a count came from a single process.
- wtbench.sh REF|DIR [full] - node counts of a branch, or of a checkout with uncommitted changes,
  next to the base's. Same bench as a normal build, without using all cores for a PGO build.

Rates are per million nodes on four sets: bench, bench 16 1 16, 500 game positions at depth 11,
4784 game positions at depth 9. The positions in fens/ come from quick self-play games from
Fishtest's book, all phases, with extra weight on the last moves of a game.

cx.sh, cnt.sh and ff.sh compare the node counts with the base's. MISMATCH means your edit changed
the search and the numbers are worthless.

The edits look for exact lines of Stockfish code. When upstream changes one they stop with
"anchor found 0 times". Fix that line in your copy.

Trees are ~400 MB each and stay in $SF_LAB/counters/cnt so the next build is quick. Delete what you
don't need.

## Reading a count

- For a gainer the count is a ceiling. Under 1 changed decision in 10,000 nodes no test will see it.
  That is still a rule of thumb. The graded run (../grade) could not test it: it only has the
  referee's number, changed verdicts per 10,000 judged nodes, which is another quantity. There 7
  removals read under 1 and 5 of them still failed their test (3 of the 5 changed the same
  line). So a tiny count doesn't make a removal safe.
- For a removal rare is good, but rare is not harmless. A depth cap that blocks 0.01% of the prunes
  can still be what keeps mates short. Run ../mate on anything that touches pruning or depth.
- Never true is not the same as dead. Legality checks, mate guards, tablebase code and safety clamps
  guard against things these positions never produce. For those you need a proof, not a count.
- Before you call something rare, look deeper and with a full hash too. In the counter's tree:
  ./stockfish bench 16 1 19 and ./stockfish bench 1 1 16. Rates can grow with depth.
- Don't read size from the bench number. One changed decision can move it by 20%.
- Count endgame code in games without a resign rule (fc.sh). Fishtest has none, it plays won games to
  mate, and that is where the bare kings and blocked pawns are. To see how much it matters for your
  counter, add a resign rule and compare:
  ./fc.sh NAME 200 1 -resign movecount=3 score=600
- A rate belongs to its position set. The same condition can be many times rarer on bench than in games,
  or the other way round. Always write down the set, the depth or time control, and how the games ended.
