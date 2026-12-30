#!/usr/bin/env python3
"""Twin drift finder: near-copies in Stockfish's search code, and what differs between them.

usage: twins.py [SRC] [--since REF] [--func REGEX] [--files search.cpp,movepick.cpp] [--top 30] [--min 0.72] [--json]

SRC is a source dir (the repo or its src/) or a git ref in $SF_REPO (default: master in the
current dir). Search has many blocks that are near-copies: search vs qsearch, capture vs quiet,
bonus vs malus, white vs black, the same history read in several places. When one twin gets
retuned or restructured and the other doesn't, the difference is worth a look. Four lists:

  twins     statements and conditions that are almost the same, best first, with what differs:
            cond   a condition term on one side only
            guard  the same action under two ifs that share a term but not all
            op     an operator differs          const  only numbers differ
            expr   an operand differs           name   only a local name differs
            order  same terms, other order
  tables    history lookups grouped by table (local aliases followed): indices and weights of
            every read and write side by side
  guards    a check like is_valid(x) that most comparisons of x have, and the ones without it
  repeated  a condition term that an enclosing if already checked

--since REF keeps only twins where a side was touched since REF (marked with *), and stops there.
--func 'search|update_' drops the UCI, tablebase and sorting code.
--json prints every twin pair as JSON (file, first and last line, function, text, the if above it) and stops.

Checked on the parents of old upstream fixes: 5bdfd3e1 (missing is_valid) is the one line in
guards, 713000c5 (white/black weights), 4931c71d (TT bound in qsearch) and a37ad9c8 (capture
history key) show up in twins or tables, around place 20 to 30 of ~140. c27c1747 and 632f1c21
it does not see.

Limits: it compares tokens, not meaning. Most of what it prints is different on purpose, so read
both places before you believe a line. It can't see a statement that is missing on one side,
twins shorter than 5 words, twins that share little text, or a condition that is implied by
another one.
"""
import json
import argparse
import difflib
import os
import re
import subprocess
import sys
from collections import defaultdict

ap = argparse.ArgumentParser(description=__doc__, usage=argparse.SUPPRESS,
                             formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("src", nargs="?", default="master")
ap.add_argument("--since", help="only twins where one side changed since this git ref")
ap.add_argument("--files", default="search.cpp,movepick.cpp")
ap.add_argument("--top", type=int, default=30, help="twins to print (0 = all)")
ap.add_argument("--min", type=float, default=0.72, help="lowest similarity to report")
ap.add_argument("--func", default="", help="only functions matching this regex, e.g. 'search|update_'")
ap.add_argument("--json", action="store_true", help="all twin pairs as JSON, for other scripts")
a = ap.parse_args()
REPO = os.path.expanduser(os.environ.get("SF_REPO", "."))
IS_DIR = os.path.isdir(a.src)
SRC = a.src + "/src" if os.path.isdir(a.src + "/src") else a.src

TOKEN = re.compile(r"\d[\w.']*|[A-Za-z_]\w*|->|::|<<=|>>=|[-+*/%&|^!=<>]=|&&|\|\||\+\+|--|<<|>>|\S")
JUNK = re.compile(r"//[^\n]*|/\*.*?\*/|\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])'|^[ \t]*#(?:\\\n|[^\n])*",
                  re.S | re.M)
OPEN, CLOSE = {"(", "[", "{"}, {")", "]", "}"}
REL = {"<", ">", "<=", ">="}
OPS = REL | {"==", "!=", "+", "-", "*", "/", "<<", ">>", "&", "|", "&&", "||"}


def git(*args):
    return subprocess.run(["git", "-C", SRC if IS_DIR else REPO, *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace")


def read(name):
    if IS_DIR:
        return open(f"{SRC}/{name}", encoding="utf-8", errors="replace").read()
    r = git("show", f"{a.src}:src/{name}")
    if r.returncode:
        sys.exit(f"{a.src}:src/{name}: {r.stderr.strip()} (set SF_REPO or pass a source dir)")
    return r.stdout


def changed_lines(name):
    """Lines of the new side touched since --since."""
    r = git("diff", "-U0", a.since, "--", name) if IS_DIR else \
        git("diff", "-U0", a.since, a.src, "--", f"src/{name}")
    if r.returncode:
        sys.exit(r.stderr.strip())
    out = set()
    for m in re.finditer(r"^@@ [^+]*\+(\d+)(?:,(\d+))?", r.stdout, re.M):
        out.update(range(int(m[1]), int(m[1]) + int(m[2] or 1)))
    return out


class Unit:
    """One statement, or the condition of one if/while."""

    def __init__(self, file, func, kind, toks, line, guards, end=0):
        self.file, self.func, self.kind, self.toks, self.line, self.guards = file, func, kind, toks, line, guards
        self.end = end or line
        self.terms = conjuncts(toks) if kind == "cond" else [undeclare(toks)]
        self.key = [x for t in sorted(map(norm, self.terms)) for x in t + ["&&"]]
        self.words = sum(word(t) or t[0].isdigit() for t in toks)
        self.changed = self.loop = False

    def where(self):
        return f"{self.file}:{self.line}{'*' if self.changed else ''} {self.func}"


def word(t):
    return t[0].isalpha() or t[0] == "_"


def undeclare(toks):
    """Drop the type in front of a declared name: 'const Square to = x' -> 'to = x'."""
    eq = toks.index("=") if "=" in toks else 0
    for i in range(eq - 1, 0, -1):
        if word(toks[i]) and (word(toks[i - 1]) or toks[i - 1] in ("*", "&")) and "(" not in toks[:i]:
            return toks[i:]
    return toks


def norm(toks):
    return ["0" if t[0].isdigit() else t for t in toks]


def strip_parens(toks):
    while len(toks) > 1 and toks[0] == "(" and toks[-1] == ")":
        d = 0
        for i, t in enumerate(toks):
            d += (t in OPEN) - (t in CLOSE)
            if d == 0 and i < len(toks) - 1:
                return toks
        toks = toks[1:-1]
    return toks


def conjuncts(toks):
    """Top-level && terms. A top-level || or ?: keeps the condition in one piece."""
    toks = strip_parens(toks)
    out, cur, d = [], [], 0
    for t in toks:
        d += (t in OPEN) - (t in CLOSE)
        if d == 0 and t in ("||", "?"):
            return [toks]
        if d == 0 and t == "&&":
            out.append(strip_parens(cur))
            cur = []
        else:
            cur.append(t)
    return out + [strip_parens(cur)]


def text(toks):
    s = " ".join(toks)
    s = re.sub(r" ?(->|::|\.) ?", r"\1", s)
    s = re.sub(r"([(\[!~]) ", r"\1", s)
    s = re.sub(r" ([)\],;])", r"\1", s)
    s = re.sub(r"([(,=] ?)([-*&]) (?=[\w(])", r"\1\2", s)  # unary - * &
    return re.sub(r"(\w) ([(\[])", r"\1\2", s)


def parse(file, src):
    src = JUNK.sub(lambda m: re.sub(r"[^\n]", " ", m[0]), src)
    T, L, line, pos = [], [], 1, 0
    for m in TOKEN.finditer(src):
        line += src.count("\n", pos, m.start())
        pos = m.start()
        T.append(m[0])
        L.append(line)
    close, stack = {}, []
    for i, t in enumerate(T):
        if t in OPEN:
            stack.append(i)
        elif t in CLOSE and stack:
            close[stack.pop()] = i
    for i in stack:
        close[i] = len(T) - 1
    units = []

    def add(kind, i, j, func, guards):
        if j > i:
            units.append(Unit(file, func, kind, T[i:j], L[i], guards, L[j - 1]))
            return units[-1]

    def block(i, end, func, guards):
        while i < end:
            i = stmt(i, end, func, guards)

    def stmt(i, end, func, guards):
        t = T[i]
        if t == "{":
            block(i + 1, close[i], func, guards)
            return close[i] + 1
        if t in ("if", "while", "for", "switch") and i + 2 < end:
            j = i + 2 if T[i + 1] == "constexpr" else i + 1
            if T[j] == "(":
                u = add("cond" if t in ("if", "while") else t, j + 1, close[j], func, guards)
                if u:
                    u.loop = t == "while"
                inner = guards + [u] if u and u.kind == "cond" else guards
                n = stmt(close[j] + 1, end, func, inner) if close[j] + 1 < end else end
                if t == "if" and n < end and T[n] == "else":  # the else branch is not under this if
                    n = stmt(n + 1, end, func, guards) if n + 1 < end else end
                return n
        if t in ("else", "do"):
            return stmt(i + 1, end, func, guards) if i + 1 < end else end
        if t in ("case", "default") or (i + 1 < end and T[i + 1] == ":"):
            while i < end and T[i] != ":":
                i += 1
            return i + 1
        j = i
        while j < end and T[j] != ";":
            j = close[j] + 1 if T[j] in OPEN else j + 1
        add("stmt", i, j, func, guards)
        return j + 1

    def top(i, end):
        while i < end:
            j = i
            while j < end and T[j] not in (";", "{"):
                j = close[j] + 1 if T[j] in OPEN else j + 1
            if j >= end:
                return
            if T[j] == "{":
                head = T[i:j]
                if "(" in head and head[-1] != "=" and "enum" not in head:
                    block(j + 1, close[j], head[head.index("(") - 1], [])
                elif {"namespace", "struct", "class", "union"} & set(head):
                    top(j + 1, close[j])
                j = close[j]
            i = j + 1

    top(0, len(T))
    return units


# ---- twins: near-copy statements and conditions

def tokdiff(x, y):
    """What differs between two token lists, as (kind, text) items."""
    out = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, x, y, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        p, q = x[i1:i2], y[j1:j2]
        num = all(t[0].isdigit() or t == "-" for t in p + q)
        local = len(p) == len(q) == 1 and word(p[0]) and word(q[0]) and not (p[0] + q[0]).isupper() \
            and not {p[0], q[0]} & {"true", "false", "nullptr"}
        term = not (p and q) and (p + q)[0] in ("&&", "||") or (p + q)[-1] in ("&&", "||")
        kind = "cond" if term else "const" if p and q and num else "op" if p and q and set(p + q) <= OPS \
            else "name" if local else "expr"
        out.append((kind, f"{text(p) or '(nothing)'}  |  {text(q) or '(nothing)'}"))
    return out


def describe(u, v):
    """Kind of the difference and the lines that show it. None for exact copies."""
    A, B = [tuple(t) for t in u.terms], [tuple(t) for t in v.terms]
    order = [t for t in A if t in B] != [t for t in B if t in A]
    for t in list(A):
        if t in B:
            A.remove(t)
            B.remove(t)
    items = []
    cand = sorted(((difflib.SequenceMatcher(None, norm(x), norm(y), autojunk=False).ratio(), x, y)
                   for x in A for y in B), reverse=True)
    for r, x, y in cand:
        if r >= 0.5 and x in A and y in B:
            A.remove(x)
            B.remove(y)
            items += tokdiff(list(x), list(y))
    items += [("cond", f"A only: {text(list(t))}") for t in A]
    items += [("cond", f"B only: {text(list(t))}") for t in B]
    gu, gv = (u.guards or [None])[-1], (v.guards or [None])[-1]
    if u.kind == "stmt" and gu and gv and gu is not gv:  # same action under two ifs that share a term
        ta, tb = {tuple(t) for t in gu.terms}, {tuple(t) for t in gv.terms}
        if ta & tb and ta != tb:
            items += [("guard", f"A under: if ({text(gu.toks)})"), ("guard", f"B under: if ({text(gv.toks)})")]
    if not items:
        return ("order", ["same terms, other order"]) if order else None
    kinds = [k for k, _ in items]
    kind = next(k for k in ("cond", "guard", "op", "expr", "const", "name") if k in kinds)
    return kind, [s for _, s in items]


WEIGHT = {"cond": 1.0, "guard": 1.0, "op": 1.0, "const": 0.9, "expr": 0.8, "order": 0.4, "name": 0.3}


def twins(units):
    units = [u for u in units if u.kind in ("cond", "stmt") and u.words >= 5]
    sm = difflib.SequenceMatcher(autojunk=False)
    out = []
    for i, u in enumerate(units):
        sm.set_seq2(u.key)
        for v in units[i + 1:]:
            if v.kind != u.kind or not 0.5 < len(u.key) / len(v.key) < 2:
                continue
            sm.set_seq1(v.key)
            if sm.quick_ratio() < a.min or (a.since and not (u.changed or v.changed)):
                continue
            sim = sm.ratio()
            d = sim >= a.min and describe(u, v)
            if d:
                # one-digit numbers are indices (ss - 2 vs ss - 4), and many numbers are a data table
                index = d[0] == "const" and (len(d[1]) > 4
                                             or re.search(r"(?<![\w.])\d(?![\w.])", " ".join(d[1])))
                out.append((sim * (0.3 if index else WEIGHT[d[0]]), sim, d[0], u, v, d[1]))
    return sorted(out, key=lambda x: -x[0])


# ---- tables: the same table read or written with different indices

HIST = re.compile(r"[Hh]ist|_entry")


def lookups(units):
    used = {(u.func, x) for u in units for w, x, y in zip(u.toks, u.toks[1:], u.toks[2:])
            if y == "[" or (w, y) == ("*", ")")}  # x[..] or (*x)
    alias, defs = {}, set()  # (function, local name) -> the table it points at: ch0 = continuationHistory[0]
    for u in units:
        t = u.terms[0]
        if u.kind == "stmt" and (t[1:2] == ["="] or t[1:4] == ["[", "]", "="]) and (u.func, t[0]) in used:
            names = [x for x in t[t.index("=") + 1:] if word(x) and HIST.search(x)]
            if names:
                alias[u.func, t[0]] = alias.get((u.func, names[-1]), names[-1])
                defs.add(u)
    fam = defaultdict(list)
    for u in units:
        T, i = u.toks, 1 if u not in defs else len(u.toks)
        while i < len(T):
            j, idx = i, []
            while j < len(T) and T[j] == "[":
                k, d = j + 1, 1
                while k < len(T) and d:
                    d += (T[k] == "[") - (T[k] == "]")
                    k += 1
                idx.append(text(T[j + 1:k - 1]))
                j = k
            if not idx or (j + 1 < len(T) and T[j] == ")" and T[j + 1] == "["):  # none, or the inner part of one
                i = max(j, i + 1)
                continue
            b = i - 1  # walk back over the table expression: x, a.x, (*x), f(pos), (ss - 1)->x
            while True:
                if T[b] == ")":
                    d = 1
                    while b > 0 and d:
                        b -= 1
                        d += (T[b] == ")") - (T[b] == "(")
                if b > 0 and (T[b - 1] in (".", "->", "::") or (T[b] == "(" and word(T[b - 1]))):
                    b -= 1 if T[b] == "(" else 2
                else:
                    break
            base = T[max(b, 0):i]
            names = [t for t in base if word(t)]
            name = next((t for t in reversed(names) if HIST.search(t)), names[-1] if names else "")
            name = alias.get((u.func, name), name)
            if name and (len(idx) > 1 or HIST.search(name)):
                w = f"{T[b - 2]} * " if b > 1 and T[b - 1] == "*" and T[b - 2][0].isdigit() else ""
                nxt = T[j:j + 2] + ["", ""]
                tail = f" {nxt[0]} {nxt[1]}" if nxt[0] in ("*", "/") and nxt[1][:1].isdigit() \
                    else " <<" if nxt[0] == "<<" else ""
                fam[name].append((w + text(base) + "".join(f"[{x}]" for x in idx) + tail, u))
            i = j
    return fam


# ---- guards: f(x) stands next to most comparisons of x

def lvalue(T, i):
    """End of the simple operand that starts at T[i]: x, x.y, x->y, (ss - 1)->y."""
    if T[i] == "(" and i + 5 < len(T) and T[i + 4] == ")" and T[i + 5] == "->":
        i += 6
    if i >= len(T) or not word(T[i]):
        return None
    while i + 2 < len(T) and T[i + 1] in (".", "->") and word(T[i + 2]):
        i += 2
    return i + 1


def guards(units):
    checks = set()  # (f, x) seen as f(x) inside a condition
    for u in units:
        T = u.toks
        for i in range(1, len(T) - 2 if u.kind == "cond" else 0):
            if T[i] == "(" and word(T[i - 1]) and (i < 2 or T[i - 2] not in (".", "->", "::")):
                e = lvalue(T, i + 1)
                if e and e < len(T) and T[e] == ")" and e - i > 2:
                    checks.add((T[i - 1], tuple(T[i + 1:e])))
    out = []
    for f, x in sorted(checks):
        n, call, yes, no = len(x), text([f, "(", *x, ")"]), [], []
        for u in units:
            T = u.toks
            for i in range(len(T) - n + 1):
                before, after = T[i - 1] if i else "", T[i + n] if i + n < len(T) else ""
                if tuple(T[i:i + n]) != x or before in (".", "->") or after in (".", "->"):
                    continue
                if before in REL or after in REL:
                    ctx = [u] + u.guards
                    (yes if any(call in text(g.toks) for g in ctx) else no).append(u)
        if len(yes) >= 2 and no and len(yes) >= 2 * len(no):
            out.append((len(no) / len(yes), call, len(yes), sorted(set(no), key=lambda u: (u.file, u.line))))
    return sorted(out, key=lambda t: t[0])


def repeated(units):
    """Condition terms that an enclosing if already checked."""
    for u in units:
        outer = {tuple(t): g for g in u.guards if not g.loop for t in g.terms}
        for t in u.terms if u.kind == "cond" else []:
            if tuple(t) in outer:
                yield u, outer[tuple(t)], text(t)


units = []
for name in a.files.split(","):
    us = parse(name, read(name))
    if a.since:
        ch = changed_lines(name)
        for u in us:
            u.changed = u.line in ch
    units += [u for u in us if re.search(a.func, u.func)]

tw = twins(units)
if a.json:
    def side(u):
        g = (u.guards or [None])[-1]
        return {"file": u.file, "line": u.line, "end": u.end, "func": u.func,
                "text": f"if ({text(u.toks)})" if u.kind == "cond" else text(u.toks),
                "guard": f"if ({text(g.toks)})" if g else "", "guard_line": g.line if g else 0}
    json.dump([{"sim": round(sim, 2), "kind": kind, "a": side(u), "b": side(v)} for _, sim, kind, u, v, _ in tw],
              sys.stdout)
    sys.exit()
print(f"{len(units)} statements in {a.files} of {a.src}; {len(tw)} twin pairs at similarity >= {a.min}"
      + (f" with a side changed since {a.since}" if a.since else ""))
seen, n, hidden = defaultdict(int), 0, 0
for _, sim, kind, u, v, lines in tw:
    if seen[u] >= 2 or seen[v] >= 2:  # one statement with many twins would fill the list
        hidden += 1
        continue
    seen[u] += 1
    seen[v] += 1
    n += 1
    if a.top and n > a.top:
        continue
    print(f"\n{n:3d}. {sim:.2f} {kind:5s} A {u.where()}  |  B {v.where()}")
    print(f"       {('if (' + text(u.toks) + ')' if u.kind == 'cond' else text(u.toks))[:150]}")
    for s in lines[:6]:
        print(f"       {s[:150]}")
    if len(lines) > 6:
        print(f"       ... {len(lines) - 6} more differences")
print(f"\n{n} twins after folding repeats ({hidden} more pairs of statements already listed twice)")
if a.since:
    sys.exit()

print("\n== tables: index forms per table (2+ forms only)")
for name, uses in sorted(lookups(units).items(), key=lambda kv: -len({f for f, _ in kv[1]})):
    forms = defaultdict(list)
    for f, u in uses:
        forms[f].append(f"{u.file}:{u.line}")
    if len(forms) < 2:
        continue
    print(f"\n{name}: {len(uses)} uses, {len(forms)} forms")
    for f, at in forms.items():
        print(f"   {f[:110]:110s}  {' '.join(at[:6])}")

print("\n== guards: comparisons without the check their siblings have")
for _, call, n, no in guards(units):
    print(f"{call}: next to {n} comparisons, missing at " + ", ".join(f"{u.file}:{u.line}" for u in no))

print("\n== repeated: a term the enclosing if already has (dead unless the value changed in between)")
for u, g, t in repeated(units):
    print(f"{u.file}:{u.line} {u.func}: {t}   (also at line {g.line})")
