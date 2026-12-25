#!/usr/bin/env python3
"""Where the two games of a pair part, in a patch-vs-base match played by sandbox.sh.

  diverge.py PGN [--decided] [--count]

Each opening is played twice with colours swapped. Until the first move that differs both games
are the same game, so at that move patch and base stood in front of the same position with the
same history: that is the one place where the patch decided something else.

Prints, for every pair whose games differ: the ply and 50-move clock where they part, the position,
what each engine played there (with its eval), and how both games ended.

  --decided   only pairs that did not end 1-1
  --count     one line: how many pairs are identical move for move. A match where nearly all pairs
              are identical never exercised the patch, whatever its Elo says.

Engines must be named "patch" and "base" (sandbox.sh does that). No chess library needed.
"""
import re
import sys

SAN = re.compile(r"^([KQRBN]?)([a-h]?)([1-8]?)(x?)([a-h][1-8])(?:=([QRBN]))?[+#]?$")
MOVE = re.compile(r"([KQRBNa-hO][^\s{}]*)\s+\{([^}]*)\}")
VALUE = {"1-0": 1, "0-1": 0, "1/2-1/2": 0.5}


def board(fen):
    """{(file, rank): piece letter} from a FEN."""
    b = {}
    for r, row in enumerate(fen.split()[0].split("/")):
        f = 0
        for c in row:
            if c.isdigit():
                f += int(c)
            else:
                b[f, 7 - r] = c
                f += 1
    return b


def placement(b):
    rows = []
    for r in range(7, -1, -1):
        s, empty = "", 0
        for f in range(8):
            c = b.get((f, r))
            if c is None:
                empty += 1
            else:
                s += (str(empty) if empty else "") + c
                empty = 0
        rows.append(s + (str(empty) if empty else ""))
    return "/".join(rows)


def clear(b, a, t):
    dx, dy = t[0] - a[0], t[1] - a[1]
    n = max(abs(dx), abs(dy))
    sx, sy = (dx > 0) - (dx < 0), (dy > 0) - (dy < 0)
    return all((a[0] + sx * i, a[1] + sy * i) not in b for i in range(1, n))


def reach(b, p, a, t):
    dx, dy = abs(t[0] - a[0]), abs(t[1] - a[1])
    if (dx, dy) == (0, 0):
        return False
    if p == "N":
        return {dx, dy} == {1, 2}
    if p == "K":
        return max(dx, dy) == 1
    return ((p in "BQ" and dx == dy) or (p in "RQ" and 0 in (dx, dy))) and clear(b, a, t)


def attacked(b, k, white):
    """Is square k attacked by the side `white`?"""
    for a, c in b.items():
        if c.isupper() != white:
            continue
        if c.upper() == "P":
            if abs(a[0] - k[0]) == 1 and k[1] - a[1] == (1 if white else -1):
                return True
        elif reach(b, c.upper(), a, k):
            return True
    return False


def play(b, a, t, promo, white):
    n = dict(b)
    c = n.pop(a)
    if c in "Pp" and a[0] != t[0] and t not in n:  # en passant
        n.pop((t[0], a[1]))
    n[t] = (promo if white else promo.lower()) if promo else c
    return n


def san(b, s, white):
    """Play a SAN move: the new board and the move in UCI form."""
    if s.startswith("O-O"):
        r, long = 0 if white else 7, s.startswith("O-O-O")
        n = play(b, (4, r), (2 if long else 6, r), None, white)
        n[3 if long else 5, r] = n.pop((0 if long else 7, r))
        return n, f"e{r + 1}{'c' if long else 'g'}{r + 1}"
    p, df, dr, x, to, promo = SAN.match(s).groups()
    p = p or "P"
    t = (ord(to[0]) - 97, int(to[1]) - 1)
    cand = []
    for a, c in b.items():
        if c != (p if white else p.lower()) or (df and a[0] != ord(df) - 97) or (dr and a[1] != int(dr) - 1):
            continue
        if p == "P":
            dy = (t[1] - a[1]) * (1 if white else -1)
            if x:
                ok = abs(a[0] - t[0]) == 1 and dy == 1
            else:
                ok = a[0] == t[0] and (dy == 1 or (dy == 2 and a[1] == (1 if white else 6))) \
                    and clear(b, a, t) and t not in b
        else:
            ok = reach(b, p, a, t)
        if ok:
            cand.append(a)
    if len(cand) > 1:  # SAN leaves out what a pin already rules out
        def safe(a):
            n = play(b, a, t, promo, white)
            return not attacked(n, next(q for q, c in n.items() if c == ("K" if white else "k")), not white)
        cand = [a for a in cand if safe(a)]
    if len(cand) != 1:
        raise ValueError(f"can't play {s}: {len(cand)} pieces fit")
    a = cand[0]
    return play(b, a, t, promo, white), f"{chr(97 + a[0])}{a[1] + 1}{to}{(promo or '').lower()}"


def load(path):
    """{round: {patch is White: (headers, [(san, comment)])}}. A game written twice (resumed match) counts once."""
    h, body, out = {}, [], {}

    def put():
        if "FEN" in h and h.get("Result", "*") != "*" and {h.get("White"), h.get("Black")} == {"patch", "base"}:
            out.setdefault(h["Round"], {})[h["White"] == "patch"] = (dict(h), MOVE.findall("".join(body)))

    with open(path, errors="replace") as f:
        for line in f:
            if line.startswith("["):
                if body:
                    put()
                    h, body = {}, []
                m = re.match(r'^\[(\w+) "(.*)"\]', line)
                if m:
                    h[m[1]] = m[2]
            elif line.strip():
                body.append(line)
    put()
    return out


def clocks(fen, moves):
    """The 50-move clock before each move and after the last one."""
    c = int((fen.split() + ["0"] * 5)[4])
    out = [c]
    for s, _ in moves:
        c = 0 if s[0] in "abcdefgh" or "x" in s else c + 1
        out.append(c)
    return out


def parting(a, b):
    """Index of the first move that differs, or None for identical games."""
    i = next((i for i, (x, y) in enumerate(zip(a, b)) if x[0] != y[0]), None)
    return min(len(a), len(b)) if i is None and len(a) != len(b) else i


if __name__ == "__main__":
    args = [x for x in sys.argv[1:] if not x.startswith("--")]
    if len(args) != 1 or set(sys.argv[1:]) - set(args) - {"--decided", "--count"}:
        sys.exit(__doc__)
    pairs = {r: p for r, p in load(args[0]).items() if len(p) == 2}
    if "--count" in sys.argv:
        same = sum(parting(p[True][1], p[False][1]) is None for p in pairs.values())
        print(f"pairs {len(pairs)}: identical move for move {same} ({100 * same / max(len(pairs), 1):.0f}%), "
              f"different {len(pairs) - same}")
        sys.exit()
    shown = 0
    for r in sorted(pairs, key=lambda r: int(r) if r.isdigit() else 0):
        (ha, a), (hb, b) = pairs[r][True], pairs[r][False]  # a: patch is White, b: base is White
        i = parting(a, b)
        score = VALUE[ha["Result"]] + 1 - VALUE[hb["Result"]]
        if i is None or ("--decided" in sys.argv and score == 1):
            continue
        shown += 1
        bd, white = board(ha["FEN"]), ha["FEN"].split()[1] == "w"
        for s, _ in a[:i]:
            bd, _ = san(bd, s, white)
            white = not white
        ca, cb = clocks(ha["FEN"], a), clocks(hb["FEN"], b)
        pm, bm = (a, b) if white else (b, a)  # who plays the patch's move at the parting ply

        def end(h, moves):
            why = re.search(r", ([A-Z][^,]*)$", moves[-1][1]) if moves else None
            return f'{h["Result"]} {why[1] if why else h.get("Termination", "")}'

        print(f"pair {r} score {score:.1f} | parts at ply {i} clock {ca[i]}, {len(bd)} men: "
              f"{placement(bd)} {'w' if white else 'b'}")
        print(f"    patch {' '.join(pm[i]) if i < len(pm) else '-'} | base {' '.join(bm[i]) if i < len(bm) else '-'}")
        print(f"    patch White: {end(ha, a)} (max clock {max(ca)}, {len(a)} plies) | "
              f"base White: {end(hb, b)} (max clock {max(cb)}, {len(b)} plies)")
    print("pairs shown", shown)
