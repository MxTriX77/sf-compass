#!/usr/bin/env python3
"""List every condition in some Stockfish source files, with its exact position.

usage: sites.py SRC_DIR OUT.json file1 [file2 ...]      (setup.sh runs it)

kinds: and / or          one operand of an && or || chain
       if                a whole if condition
       tern              the condition of a ternary
       min / max / clamp a std::min, std::max or std::clamp call
A small text scanner, not a C++ parser. It knows Stockfish's formatting and nothing else.
"""
import json
import re
import sys

OPEN, CLOSE = "([{", ")]}"


def mask(text):
    """Blank out comments, strings, char literals and preprocessor lines, keeping offsets."""
    out = list(text)
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if text.startswith("//", i) or c == "#":
            j = text.find("\n", i)
            j = n if j < 0 else j
            for k in range(i, j):
                out[k] = " "
            i = j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            for k in range(i, j):
                if out[k] != "\n":
                    out[k] = " "
            i = j
        elif c == '"' or (c == "'" and not (i > 0 and text[i - 1].isalnum())):
            j = i + 1
            while j < n and text[j] != c:
                j += 2 if text[j] == "\\" else 1
            for k in range(i + 1, min(j, n)):
                out[k] = " "
            i = j + 1
        else:
            i += 1
    return "".join(out)


def tokens(m, a, b):
    """Yield (pos, token) for && || , ? : ; = at nesting depth 0 inside m[a:b]."""
    depth = 0
    i = a
    while i < b:
        c = m[i]
        if c in OPEN:
            depth += 1
        elif c in CLOSE:
            depth -= 1
        elif depth == 0:
            two = m[i:i + 2]
            if two in ("&&", "||"):
                # the operator has a space before it (clang-format), "auto&&" has none
                if i > a and m[i - 1] == " ":
                    yield i, two
                i += 2
                continue
            if two in ("::", "==", "!=", "<=", ">=", "->"):
                i += 2
                continue
            if two in ("|=", "&=", "+=", "-=", "*=", "/=", "^="):
                yield i + 1, "="
                i += 2
                continue
            if c in ",?:;=":
                yield i, c
        i += 1


def strip(m, a, b):
    while a < b and m[a].isspace():
        a += 1
    while b > a and m[b - 1].isspace():
        b -= 1
    return a, b


def match_paren(m, i):
    depth = 0
    for j in range(i, len(m)):
        if m[j] in OPEN:
            depth += 1
        elif m[j] in CLOSE:
            depth -= 1
            if depth == 0:
                return j
    return -1


def split_ops(m, a, b, ops, tok):
    start = a
    for p in [p for p, t in ops if t == tok] + [b]:
        yield strip(m, start, p)
        start = p + 2


def logic(m, a, b, add):
    """Operands of the && / || chains directly inside m[a:b]."""
    cuts, ops_all = [a], []
    for pos, tok in tokens(m, a, b):
        if tok in ("&&", "||"):
            ops_all.append((pos, tok))
        else:
            cuts.append(pos + 1)
    for s0, s1 in zip(cuts, cuts[1:] + [b]):
        s0, s1 = strip(m, s0, s1)
        if m.startswith("return ", s0):
            s0 += 7
        while s1 > s0 and m[s1 - 1] in ",?:;=|&+-*/^":
            s1 -= 1
        ops = [(p, t) for p, t in ops_all if s0 <= p < s1]
        if not ops:
            continue
        if any(t == "||" for _, t in ops):
            for oa, ob in split_ops(m, s0, s1, ops, "||"):
                add(oa, ob, "or")
                inner = [(p, t) for p, t in ops if t == "&&" and oa <= p < ob]
                if inner:
                    for xa, xb in split_ops(m, oa, ob, inner, "&&"):
                        add(xa, xb, "and")
        else:
            for xa, xb in split_ops(m, s0, s1, ops, "&&"):
                add(xa, xb, "and")


def ternaries(m, a, b, add):
    start = a
    for pos, tok in tokens(m, a, b):
        if tok == "?":
            ca, cb = strip(m, start, pos)
            if m.startswith("return ", ca):
                ca += 7
            add(ca, cb, "tern")
        if tok not in ("&&", "||"):
            start = pos + 1


def scan(text):
    m = mask(text)
    for mo in re.finditer(r"\b(static_)?assert\s*\(", m):  # no asserts in normal builds
        j = match_paren(m, mo.end() - 1)
        m = m[:mo.end()] + " " * (j - mo.end()) + m[j:]
    found = set()

    def add(a, b, kind):
        if b > a and text[a:b] not in ("true", "false"):
            found.add((a, b, kind))

    # everything inside parentheses
    stack = []
    for i, c in enumerate(m):
        if c == "(":
            stack.append(i)
        elif c == ")" and stack:
            a = stack.pop() + 1
            logic(m, a, i, add)
            ternaries(m, a, i, add)
    # statements outside parentheses
    depth, start = 0, 0
    for i, c in enumerate(m):
        if c in "([":
            depth += 1
        elif c in ")]":
            depth -= 1
        elif depth == 0 and c in ";{}":
            logic(m, start, i, add)
            ternaries(m, start, i, add)
            start = i + 1
    for mo in re.finditer(r"[^A-Za-z0-9_]if\s*\(", m):
        add(*strip(m, mo.end(), match_paren(m, mo.end() - 1)), "if")
    for mo in re.finditer(r"std::(min|max|clamp)\s*\(", m):
        j = match_paren(m, mo.end() - 1)
        commas = sum(tok == "," for _, tok in tokens(m, mo.end(), j))
        if commas == (2 if mo.group(1) == "clamp" else 1):
            add(mo.start(), j + 1, mo.group(1))
    return sorted(found)


src, out, files = sys.argv[1], sys.argv[2], sys.argv[3:]
sites, n = [], 0
for name in files:
    text = open(f"{src}/{name}").read()
    for a, b, kind in scan(text):
        lines = text[text.rfind("\n", 0, a) + 1:text.find("\n", b)]
        if "constexpr" in lines or "static_assert" in lines:
            continue
        sites.append(dict(id=n, file=name, line=text.count("\n", 0, a) + 1, kind=kind, a=a, b=b,
                          text=" ".join(text[a:b].split())))
        n += 2 if kind == "clamp" else 1  # a clamp needs two counters: bounds, inside
assert n <= 8192, "more sites than counters: raise the 8192 here and in ffgen*.py"
json.dump(sites, open(out, "w"), indent=0)
print(len(sites), "conditions listed")
