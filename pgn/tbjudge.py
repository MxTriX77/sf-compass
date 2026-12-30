#!/usr/bin/env python3
"""Wins thrown away near the 50-move limit, judged by tablebase, in a match played by sandbox.sh.

  tbjudge.py PGN CLOCK ENGINE TBDIR [--men N] [--list]

Every position of the match with N men or fewer (default 5) and a 50-move clock of CLOCK or more
is put to ENGINE (a Stockfish binary) with the Syzygy tables in TBDIR. At the root Stockfish ranks
by DTZ with the real clock, so its score says win, draw or loss under the 50-move rule. A move is
an error if the mover's verdict drops: win to draw, or draw to loss.

Counted per engine, for all such moves and for the ones after the two games of the pair parted
(before that both engines played the same moves). --list prints every error.

The match itself can be played with or without tables. TBDIR needs WDL and DTZ files for N men.
Engines must be named "patch" and "base" (sandbox.sh does that).
"""
import collections
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python3 -I leaves this folder out
sys.dont_write_bytecode = True  # no __pycache__ in the repo
from diverge import board, clocks, load, parting, san  # noqa: E402

args = [x for x in sys.argv[1:] if not x.startswith("--")]
men = 5
if "--men" in sys.argv:
    men = int(sys.argv[sys.argv.index("--men") + 1])
    args.remove(str(men))
if len(args) != 4:
    sys.exit(__doc__)
pgn, cmin, engine, tbdir = args[0], int(args[1]), os.path.expanduser(args[2]), os.path.expanduser(args[3])
p = subprocess.Popen([engine], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)


def cmd(s):
    p.stdin.write(s + "\n")
    p.stdin.flush()


def until(word):
    out = []
    while True:
        line = p.stdout.readline()
        if not line:
            sys.exit("the engine died")
        out.append(line.strip())
        if line.startswith(word):
            return out


cmd(f"setoption name SyzygyPath value {tbdir}")
cmd("isready")
found = [l for l in until("readyok") if "Found" in l]
if not found or " 0 WDL" in found[0]:
    sys.exit(f"no tablebases found in {tbdir}")
print(found[0].replace("info string ", ""))


def verdict(fen, ucis):
    """1, 0 or -1 for the side to move."""
    cmd(f"position fen {fen}" + (f" moves {' '.join(ucis)}" if ucis else ""))
    cmd("go depth 1")
    kind = value = None
    for line in until("bestmove"):
        t = line.split()
        if "score" in t:
            kind, value = t[t.index("score") + 1], int(t[t.index("score") + 2])
    if kind == "mate":
        return 1 if value > 0 else -1  # mate 0: the side to move is mated
    return 1 if value >= 10000 else -1 if value <= -10000 else 0


count, errors = collections.Counter(), []
for rnd, pair in load(pgn).items():
    part = parting(pair[True][1], pair[False][1]) if len(pair) == 2 else None
    for patch_white, (h, moves) in pair.items():
        fen, ck, b = h["FEN"], clocks(h["FEN"], moves), board(h["FEN"])
        white, ucis, prev = fen.split()[1] == "w", [], None
        for i, (s, _) in enumerate(moves):
            hot = len(b) <= men and ck[i] >= cmin
            if hot:
                before = prev if prev is not None else verdict(fen, ucis)
            b, u = san(b, s, white)
            ucis.append(u)
            mover = "patch" if white == patch_white else "base"
            white = not white
            if not hot:
                prev = None
                continue
            prev = verdict(fen, ucis)  # for the other side now
            after = part is not None and i >= part
            for scope in ("all",) + (("after parting",) if after else ()):
                count[scope, mover, {1: "win", 0: "draw", -1: "loss"}[before]] += 1
                if -prev < before:
                    count[scope, mover, "error on " + {1: "win", 0: "draw"}[before]] += 1
            if -prev < before:
                errors.append(f"{mover} pair {rnd} ({'patch' if patch_white else 'base'} White) ply {i} clock {ck[i]} {s}: "
                              f"{before:+d} -> {-prev:+d}{', after the parting move' if after else ''}, game {h['Result']}")
cmd("quit")
print(f"{pgn}: moves at clock {cmin}+ with {men} men or fewer")
for scope in ("all", "after parting"):
    for who in ("patch", "base"):
        def n(k):
            return count[scope, who, k]
        print(f"  {scope:13} {who:5} moves {n('win') + n('draw') + n('loss'):5}: won on the board {n('win'):4}, thrown away "
              f"{n('error on win'):3} | drawn {n('draw'):5}, then lost {n('error on draw'):3} | lost already {n('loss'):4}")
if "--list" in sys.argv:
    print("\n".join("  " + e for e in errors))
