#!/usr/bin/env python3
"""Search every position with a fixed node budget from a cleared engine and keep the final score.

usage: matelite.py BINARY FENS NODES OUT.jsonl      (then matecmp.py on two of these)
"""
import json
import subprocess
import sys

if len(sys.argv) != 5:
    sys.exit(__doc__)
binary, fens, nodes, out = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4]
p = subprocess.Popen(["nice", "-n", "19", binary], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                     text=True, bufsize=1)


def send(s):
    p.stdin.write(s + "\n")
    p.stdin.flush()


def read():
    line = p.stdout.readline()
    if not line:
        sys.exit("engine died")
    return line


send("uci")
while "uciok" not in read():
    pass
send("setoption name Hash value 16")
with open(out, "w") as f:
    for i, fen in enumerate(l.strip() for l in open(fens) if l.strip()):
        send("ucinewgame")
        send("isready")
        while "readyok" not in read():
            pass
        send("position fen " + fen)
        send(f"go nodes {nodes}")
        kind = val = depth = None
        while True:
            t = read().split()
            if t[:1] == ["info"] and "score" in t and "multipv" in t:  # no multipv: already mated
                kind, val = t[t.index("score") + 1], int(t[t.index("score") + 2])
                depth = int(t[t.index("depth") + 1])
            elif t[:1] == ["bestmove"]:
                f.write(json.dumps(dict(i=i, kind=kind, val=val, depth=depth, best=t[1])) + "\n")
                break
send("quit")
p.wait()
