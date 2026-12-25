# counters

How often does a piece of the search actually decide anything? A count says how big the set is
that an idea touches. Takes minutes, no games.

Every job runs on one thread at lowest priority, so it can sit next to a match or a Fishtest worker.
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
- For a removal rare is good, but rare is not harmless. A depth cap that blocks 0.01% of the prunes
  can still be what keeps mates short. Run ../mate on anything that touches pruning or depth.
- Never true is not the same as dead. Legality checks, mate guards, tablebase code and safety clamps
  guard against things these positions never produce. For those you need a proof, not a count.
- Before you call something rare, look deeper and with a full hash too. In the counter's tree:
  ./stockfish bench 16 1 19 and ./stockfish bench 1 1 16. Rates can grow with depth.
- Don't read size from the bench number. One changed decision can move it by 20%.
