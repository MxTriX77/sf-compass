#!/usr/bin/env python3
"""Was this code already removed once? Searches the code of old non-regression tests, not their names.

  removals.py REGEX [MAXLINES]     tests whose search.cpp diff removes a line matching REGEX
                                   (diffs of at most MAXLINES changed lines, default 14)

Names miss most removals (test1588, simp5a, ...), the diff doesn't. Prints each branch with its
tests (date, result, TC, games, Elo; "~" is a rough value from the SPRT result) and the changed
lines. Run fishtest.py sync and removals_refresh.py first.
"""
import collections
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python3 -I leaves this folder out
sys.dont_write_bytecode = True  # no __pycache__ in the repo
from fishtest import elo_text, load_cache  # noqa: E402
from removals_refresh import changed_lines, diff_key, diff_of, is_nonreg, load_diffs  # noqa: E402

if len(sys.argv) not in (2, 3):
    sys.exit(__doc__)
rx = re.compile(sys.argv[1])
max_lines = int(sys.argv[2]) if len(sys.argv) == 3 else 14

diffs = load_diffs()
branches = collections.defaultdict(list)
for r in load_cache():
    if is_nonreg(r):
        branches[r["user"], r["branch"]].append(r)


def matching_change(tests):
    """Changed lines of the newest version of the branch that removes a matching line."""
    for r in {diff_key(r): r for r in reversed(tests)}.values():
        patch = "\n".join(p for f, p in diff_of(diffs, r).items() if f.endswith("search.cpp"))
        lines = changed_lines(patch)
        if len(lines) <= max_lines and any(l[0] == "-" and rx.search(l) for l in lines):
            return lines


def result(r):
    verdict = "PASS" if r["green"] else (r["state"] or "stop")[:4]
    return f'{r["date"][2:]} {verdict} {r["tc"].split("+")[0]} {r["games"]} {elo_text(r)}'.strip()


matches = searched = 0
for (user, branch), tests in sorted(branches.items(), key=lambda b: b[1][-1]["date"], reverse=True):
    tests.sort(key=lambda r: r["date"])
    searched += any(diff_of(diffs, r) for r in tests)
    lines = matching_change(tests)
    if lines:
        matches += 1
        print(f"## {user}/{branch} | " + "; ".join(result(r) for r in tests))
        for l in lines[:8]:
            print("   " + re.sub(r"\s+", " ", l)[:150])
print(f"{matches} matches (diffs known for {searched} of {len(branches)} non-regression branches in the cache)")
