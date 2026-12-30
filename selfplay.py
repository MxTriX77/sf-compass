#!/usr/bin/env python3
"""Counters in real games: play an instrumented Stockfish build against itself with real clocks.

usage: selfplay.py BIN [--threads 1] [--tc 10+0.1] [--games 20] [--hash 16] [--seed N] [--nodes N]

bench never stops a search early and never uses time management or more than one thread, so
count.sh can't see code that only runs there (time management, stopped searches, helper
threads). This plays BIN against itself from random openings of Fishtest's book, with real
clocks, and prints the dbg_hit_on / dbg_mean_of counters after every game. Each side is its own
process, as in a match: a search inherits the hash table of its own last search, not the opponent's.

BIN needs your counters, and preferably `dbg_print();` right before the `bestmove` line in
search.cpp, so the counters are printed after every move (otherwise only once a second).
Counters run on over all games. [+] is the sum of all processes, for Hit and Mean. The other kinds
can't be summed and are printed per process: [W] White, [B] Black.

  --seed N    same openings again. Without it a random seed is taken and printed.
  --nodes N   N nodes per move instead of a clock. With one thread and the same seed the games repeat.

Games end at mate, stalemate, a lost clock or 200 plies (no draw or resign adjudication).
An engine that dies or hangs, or a broken opening line, ends only that game: the reason is printed,
a new process takes over and its counters are added to the old ones.
Exit: 1 if that happened in any game.
Python adds a little latency per move, so short time controls lose some games on time:
fine for counting, not for measuring Elo.
"""
import argparse
import collections
import os
import random
import re
import subprocess
import sys
import threading
import time

PATIENCE = 60  # seconds without an answer, on top of the time the engine may use: then it hangs


def tc(s):
    base, inc = (float(x) for x in s.split("+"))
    if not (0 < base < 1e6 and 0 <= inc < 1e6):  # false for nan too
        raise ValueError
    return base * 1000, inc * 1000


def positive(s):
    if int(s) < 1:
        raise ValueError
    return int(s)


ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("bin")
ap.add_argument("--threads", type=positive, default=1)
ap.add_argument("--tc", type=tc, default="10+0.1", help="base+increment in seconds")
ap.add_argument("--games", type=positive, default=20)
ap.add_argument("--hash", type=positive, default=16)
ap.add_argument("--seed", type=int, default=random.randrange(10**6))
ap.add_argument("--nodes", type=positive, default=0, help="fixed nodes per move, no clock")
a = ap.parse_args()
base, inc = a.tc

BOOK = os.path.expanduser(os.environ.get("SF_LAB", "~/sf-lab")) + "/books/UHO_Lichess_4852_v1.epd"
try:
    book = [l.split(";")[0].strip() for l in open(BOOK) if l.strip()]
except OSError as e:
    sys.exit(f"no book, run setup-lab.sh first: {e}")
if not book:
    sys.exit(f"no openings in {BOOK}")


class Broken(Exception):
    """Ends one game, not the run."""


class Engine:
    def __init__(self, side):
        self.side = side
        self.counters = {}  # "Hit #0" -> its latest line
        self.said = ""  # the last line that looks like an error message
        self.hung = False
        try:
            self.p = subprocess.Popen([a.bin], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=subprocess.STDOUT, text=True, bufsize=1)  # dbg_print writes to stderr
            self.send("uci")
            self.wait_for("uciok")
            self.send(f"setoption name Threads value {a.threads}")
            self.send(f"setoption name Hash value {a.hash}")
            self.send("isready")
            self.wait_for("readyok")
        except (OSError, Broken) as e:
            sys.exit(f"can't start {a.bin}: {e}")
        self.said = ""

    def send(self, s):
        try:
            self.p.stdin.write(s + "\n")
            self.p.stdin.flush()
        except OSError:
            self.wait_for("\0")  # it is gone: read its last lines and raise

    def hang(self):
        self.hung = True
        self.p.kill()

    def wait_for(self, prefix, seconds=0):
        timer = threading.Timer(seconds + PATIENCE, self.hang)
        timer.daemon = True
        timer.start()
        try:
            for line in iter(self.p.stdout.readline, ""):
                m = re.match(r"([\w.]+ #\d+): .*\n", line)
                if "ERROR" in line:  # first: it can stick to half a counter line
                    self.said = line.strip()
                elif m:
                    self.counters[m.group(1)] = line.strip()
                elif line.startswith(prefix):
                    return line
                elif line.strip() and not line.startswith("info") and "ERROR" not in self.said:
                    self.said = line.strip()
            code = self.p.wait()
        finally:
            timer.cancel()
        why = "gave no answer, killed" if self.hung else f"died (exit code {code})"
        raise Broken(f"{self.side}'s engine {why}" + (f": {self.said[:300]}" if self.said else ""))


def summed(key, lines):
    """One line with the sum of all processes for Hit and Mean counters, else None."""
    if key.startswith("Hit"):
        n, h = (sum(x) for x in zip(*(map(int, re.search(r"Total (\d+) Hits (\d+)", l).groups()) for l in lines)))
        return f"{key}: Total {n} Hits {h} Hit Rate (%) {100 * h / n:.6g}"
    if key.startswith("Mean"):
        nm = [re.search(r"Total (\d+) Mean (\S+)", l).groups() for l in lines]
        n = sum(int(t) for t, _ in nm)
        return f"{key}: Total {n} Mean {sum(int(t) * float(m) for t, m in nm) / n:.6g}"
    return None


def play(fen, moves):
    """Play one game, adding to moves. Returns why it ended."""
    fields = fen.split()
    if len(fields) < 4 or fields[1] not in ("w", "b"):
        raise Broken("bad opening line")
    for e in engines:
        e.send("ucinewgame")
        e.send("isready")
        e.wait_for("readyok")
    first = fields[1] == "b"  # Black moves first: ply 0 is on Black's clock
    clock = [base, base]  # White, Black
    for ply in range(200):
        side = (ply + first) % 2
        e = engines[side]
        e.send("position fen " + fen + (" moves " + " ".join(moves) if moves else ""))
        t0 = time.monotonic()  # the wall clock can jump
        if a.nodes:
            e.send(f"go nodes {a.nodes}")
            best = e.wait_for("bestmove", a.nodes / 10000).split()[1]
        else:
            w, b = (max(1, int(c)) for c in clock)
            e.send(f"go wtime {w} btime {b} winc {int(inc)} binc {int(inc)}")
            best = e.wait_for("bestmove", clock[side] / 1000).split()[1]
            clock[side] -= (time.monotonic() - t0) * 1000
        if best == "(none)":
            return "mate or stalemate"
        if clock[side] < 0:
            return f"{e.side} lost on time"
        clock[side] += inc
        moves.append(best)
    return "200 plies"


print(f"seed {a.seed}", flush=True)
random.seed(a.seed)
engines = [Engine("White"), Engine("Black")]
gone = []  # engines that died, kept for their counters
ends = collections.Counter()
moves_total = 0
for g in range(a.games):
    fen = random.choice(book)
    moves = []
    try:
        why = play(fen, moves)
        ends[why] += 1
    except Broken as e:
        why = f"{e}, opening: {fen[:100]}"
        ends["broken"] += 1
        for i, x in enumerate(engines):
            if x.p.poll() is not None:
                gone.append(x)
                engines[i] = Engine(x.side)
    moves_total += len(moves)
    print(f"game {g + 1}/{a.games}: {len(moves)} plies, {why}, {moves_total} moves played so far")
    procs = engines + gone
    for k in sorted({k for e in procs for k in e.counters}):
        have = [e for e in procs if k in e.counters]
        total = summed(k, [e.counters[k] for e in have])
        for line in [f"[+] {total}"] if total else [f"[{e.side[0]}] {e.counters[k]}" for e in have]:
            print("  " + line)
    sys.stdout.flush()
print("ends: " + ", ".join(f"{why}: {n}" for why, n in ends.most_common()))
for e in engines:
    try:
        e.send("quit")
    except Broken:
        pass
sys.exit(ends["broken"] > 0)
