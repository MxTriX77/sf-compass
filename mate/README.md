# mate

Does a patch still find mates, and are they as short as before? Upstream runs matetrack and doesn't
merge what breaks it. This is a quick local stand-in: run it before any match when you touch
pruning, reductions, extensions or depth conditions.

    export SF_REPO=~/Stockfish
    read -r base _ < <(../build.sh master)
    read -r patch _ < <(../build.sh my-branch)
    python3 matelite.py $base matecand.fen 100000 base.jsonl
    python3 matelite.py $patch matecand.fen 100000 patch.jsonl
    python3 matecmp.py base.jsonl patch.jsonl

About 2 minutes per build on one thread of an idle PC, 10 on a busy one. Runs can go side by side.
Every position starts from a cleared engine with a fixed number of nodes, so load on the PC doesn't
change the result.
Binaries from ../counters/wtbench.sh work too.

matecand.fen: 1374 positions from self-play games that had a mate score or 500+ centipawns at
depth 9.

## Reading it

matecmp.py prints the mates found and, against the base: gained, lost, shorter, longer.

- Noise: with a base that found 664, ten unrelated patches found 659 to 671, and each gained and
  lost 10 to 27 positions. Inside that band it says "no problem", never "better".
- A real problem looks like this: with the lmrDepth cap of the parent node futility pruning removed,
  lost was only 10, but longer was 49 against shorter 2. A lopsided "longer" is the signal.
- A clear loss ends the idea. A neutral result is not a matetrack pass.
