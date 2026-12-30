#!/usr/bin/env python3
"""Stale term finder: conditions of the search that rarely decide, are old, and nobody tried to remove lately.

usage: stale.py [--top 30] [--json] [--since YYYY-MM-DD] [--until YYYY-MM-DD]

Puts four things next to each other that you would otherwise join by hand, for every && / ||
operand, if, ternary and std::min / max / clamp of search.cpp and movepick.cpp:

  rate      how often it decides, per million nodes, on each of the four position sets of counters/:
            bench, bench 16 1 16, 500 game positions (g500), 4784 game positions (games). For an if,
            a ternary and min / max / clamp it is the rarer side. "at most" marks an operand that
            is not the last of its chain: the rest of the chain may stop it anyway.
  line      the last commit that touched it: git blame -w with upstream's .git-blame-ignore-revs, so
            a re-indent or a formatting commit listed there does not count as a touch
  tests     Fishtest tests since --since that changed this line, the last one, and among them the
            removal attempts: small non-regression tests (at most 14 changed lines, like
            removals.py) whose diff takes the condition out. With the condition on an added line
            too it only moved, that is none. "More by names" are tests that changed another line
            with the same names at the same place, often another expression.
            A line that was only moved or re-indented whole does not count as changed, one that was
            wrapped differently does
            Never attached to a row, the footer counts them: tests without SPRT bounds, coarse diffs
            (over 400 lines, over 30 files, or cut at 20000 characters: merges, big tunes and
            rewrites) and numbers-only changes of over 10 lines
  sisters   near-copies elsewhere in the two files, from twins.py

First come the ones that say yes three times: decides under 100 times per million nodes on every
one of the four sets, line not touched since --since, no removal attempt since --since. Then two
times, and so on. Inside a group the smallest (d + 3) / n first, then the oldest line. n is how often
the condition was evaluated and d how often it took its rarer value, both added up over the four
sets first (the rate takes the rarer side of each set by itself). So an if evaluated twenty million
times that never took its other value comes before one evaluated 49 times. For a clamp d is the
rarer of its two bounds. For an operand of a chain d is how often it decided (false in an &&, true
in an ||), even where that is the usual case: an operand that decides every time is far down, look
at the row of the if around it. An operand is evaluated only if none before it in its chain
decided, and n is that number where the counters give it; "at most" means they only give the count
of the if or ternary around it. An operand without either is behind the others of its group. Code
the position sets never reached is at the end, its 0 means nothing.

The tests of a row are a guide to read, not a count to quote. They are found by place and text and can
be off both ways: a test on the line may have changed what stands next to the condition, one by names
may have changed the condition itself when it was worded differently, and one whose place has another
step name in the index is missed. The order takes only one thing from them: was a removal tried.

Needs the counters of the ref you ask about (the ref is the one setup.sh was given):

    export SF_REPO=~/Stockfish
    counters/setup.sh master && counters/ff.sh && counters/cx.sh ff2 counters/ffgen2.py

and for the tests fishtest/fishtest.py sync, removals_refresh.py --all and describe.py. No network
here. It stops with one line and exit code 1 if something is missing, cut off or out of date, or
the counts are not from the commit it reads the source of. With --until the same data gives the
same bytes every time (without it the window ends today).

  --top     rows to print (0 = all)
  --json    every row (--top is ignored) with its counts, tests and sisters as one JSON object. The
            keys are the same in every row, "schema" goes up when they change
  --since   first day of the history, and what counts as old (default: a year before --until)
  --until   last day of the history: only tests that had finished by then (default: today).
            With counters built on an old ref you get the list as it was on that day.

Limits: a term without a condition (r -= x * 3) has no counter, so it is not in here. The tests are
found by place and names, so a condition that was written differently back then can be missed. The
last commit on a line is often only a retune, git log -S finds the one that made it.
Code that moved to another function shows only the tests since the move.
A removal attempt in a diff of over 14 changed lines does not count as tried.
Short conditions get mixed up: a new if (rootNode) can pass for a change of if (!rootNode).
A condition renamed on the way (into a local with other words, say) counts as taken out, one that
was taken out here while an added line holds the same text for another place counts as moved.
"""
import argparse
import collections
import datetime as dt
import functools
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE + "/fishtest")  # python3 -I leaves this folder out
sys.dont_write_bytecode = True  # no __pycache__ in the repo
import describe as ds  # noqa: E402
import fishtest  # noqa: E402
from removals_refresh import diff_key, diff_of, is_nonreg, load_diffs  # noqa: E402


def day(text):
    return str(dt.date.fromisoformat(text))


ap = argparse.ArgumentParser(description=__doc__, usage=argparse.SUPPRESS,
                             formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("--top", type=int, default=30)
ap.add_argument("--json", action="store_true")
ap.add_argument("--since", type=day)
ap.add_argument("--until", type=day, default=str(dt.date.today()))
args = ap.parse_args()
SINCE = args.since or str(dt.date.fromisoformat(args.until) - dt.timedelta(days=365))
if args.top < 0 or SINCE > args.until:
    sys.exit("--top can't be negative and --since can't be after --until")
REPO = os.path.expanduser(os.environ.get("SF_REPO", "."))
C = os.path.expanduser(os.environ.get("SF_LAB", "~/sf-lab")) + "/counters"
FILES = ("search.cpp", "movepick.cpp")
SETS = {"d13": "bench", "d16": "bench 16 1 16", "g500": "g500", "games": "games"}
SCHEMA = 4        # of --json
RARE = 100        # per million nodes: 1 in 10,000, see "Reading a count" in counters/README.md
MAX_LINES = 14    # biggest diff that still counts as a removal of one thing, as in removals.py
SAME_LINE = 0.8   # how alike two lines are to be the same line, as in family.py
TELLING = 3.0     # least weight of the shared names when the line itself looks different, as in family.py
DAY = re.compile(r"\d{4}-\d\d-\d\d")
TOKEN = re.compile(r"(?<![\w.])\d[\w.']*|\w+|[^\w\s]")
END = r"(?!- >|[-+*/.\[(])"  # what may not follow a whole condition
NEEDED = ("id", "user", "branch", "date", "tc", "state", "games")  # fields of a cached test
RECORD = ("date", "where", "add", "del", "action", "size", "coarse")  # fields of an index record
BEHIND = 20       # tests that may lack an index record, as in places.py


def git(*a):
    p = subprocess.run(["git", "-C", REPO, *a], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if p.returncode:
        sys.exit(f"git {a[0]}: {p.stderr.strip()} (set SF_REPO to the clone the counters were built from)")
    return p.stdout


def read_json(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError) as e:
        sys.exit(f"can't read {path} ({e.__class__.__name__}): run counters/setup.sh, ff.sh and cx.sh ff2 ffgen2.py")


# ---- the counts

def counters(tree, known):
    """{site id: [(a, b) per position set]} of a counter build."""
    data, listed = {}, None
    for k, s in enumerate(SETS):
        path = f"{C}/cnt/{tree}/src/{s}.err"
        if not os.path.exists(path):
            sys.exit(f"no {path}: run counters/setup.sh, ff.sh and cx.sh ff2 ffgen2.py first")
        with open(path, errors="replace") as f:
            text = f.read()
        nodes = re.findall(r"^Nodes searched\s*:\s*(\d+)", text, re.M)
        if nodes[-1:] != [str(REF.get(s))]:
            sys.exit(f"{path} has {(nodes or ['no'])[-1]} nodes, the base {SHA} has {REF.get(s)}: these counts are "
                     "from another commit or a broken run, build them again")
        found = re.findall(r"^SFC (\d+) (\d+) (\d+)$", text, re.M)
        ids = {int(i) for i, _, _ in found} & known  # a clamp's second counter is only printed if it is not 0
        listed = listed or ids
        if ids != listed or not text.endswith("\n"):
            sys.exit(f"{path} is cut off or from another build than its neighbours: run counters/ff.sh and "
                     "cx.sh ff2 ffgen2.py again")
        for i, a, b in found:
            data.setdefault(int(i), [(0, 0)] * len(SETS))[k] = (int(a), int(b))
    return data


def reached(s, sites, checks, hits):
    """How often a condition was evaluated, and whether that is exact.

    An operand has no such counter. The first one of a chain is evaluated whenever the if, ternary or
    operand that starts with the chain is, and each next one unless an operand before it decided. If
    the chain stands anywhere else, all that is known is the count of the if or ternary around it, and
    outside of one (a return, a while) nothing.
    """
    if s["id"] in checks:
        return checks[s["id"]], True
    text, op = plain[s["file"]], {"and": "&&", "or": "||"}[s["kind"]]
    size = lambda o: o["b"] - o["a"]  # noqa: E731
    around = sorted((o for o in sites if o["kind"] in ("and", "or", "if", "tern") and o["a"] <= s["a"]
                     and s["b"] <= o["b"] and size(o) > size(s)), key=size)
    start, before = s["a"], 0
    while (left := text[:start].rstrip()).endswith(op):
        end = len(left[:-2].rstrip())
        previous = [o for o in sites if o["kind"] == s["kind"] and o["b"] == end]
        if not previous:
            break  # an operand without a counter
        start, before = previous[0]["a"], before + hits[previous[0]["id"]]
    if around and re.fullmatch(r"[\s(!]*", text[around[0]["a"]:start]):
        n, exact = reached(around[0], sites, checks, hits)
        if exact:
            return n - before, True
    return next(((checks[o["id"]], False) for o in around if o["kind"] in ("if", "tern")), (None, None))


def counted_rows():
    sites = read_json(f"{C}/sites.json")
    known = {s["id"] for s in sites}
    sites = [s for s in sites if s["file"] in FILES]
    if any(" ".join(sources[s["file"]][s["a"]:s["b"]].split()) != s["text"] for s in sites):
        sys.exit(f"{C}/sites.json is not from {SHA}: run counters/setup.sh, ff.sh and cx.sh ff2 ffgen2.py again")
    ff, ff2 = counters("ff", known), counters("ff2", known)
    rows, checks, hits, missing = [], {}, {}, 0
    for s in sites:
        data = ff if s["kind"] in ("and", "or", "if") else ff2
        if s["id"] not in data:
            missing += 1
            continue
        c = data[s["id"]]
        per_set = [x[0] if s["kind"] == "and" else x[1] if s["kind"] == "or" else min(x) for x in c]
        row = {"file": s["file"], "line": s["line"], "kind": s["kind"], "code": s["text"], "id": s["id"],
               "counts": dict(zip(SETS, c)), "inside": None,
               "per_million": {w: round(h * 1e6 / REF[w], 2) for w, h in zip(SETS, per_set)}}
        row["rate"] = max(row["per_million"].values())
        chain = {"and": "&&", "or": "||"}.get(s["kind"])
        row["exact"] = not (chain and re.match(r"(\s|//.*)*" + re.escape(chain), sources[s["file"]][s["b"]:]))
        sides = [sum(x) for x in zip(*c)]
        if s["kind"] not in ("and", "or"):
            checks[s["id"]] = sum(sides)
        row["decided"] = sides[0] if s["kind"] == "and" else sides[1] if s["kind"] == "or" else min(sides)
        hits[s["id"]] = row["decided"]
        if s["kind"] == "clamp":  # counts: low bound, high bound; the calls with neither are next door
            row["inside"] = dict(zip(SETS, [x[0] for x in data.get(s["id"] + 1, [(0, 0)] * len(SETS))]))
            checks[s["id"]] += sum(row["inside"].values())
        rows.append((s, row))
    decided = collections.Counter()  # statement -> how often any of its && / || operands decided
    for s, row in rows:
        text = sources[s["file"]]
        row["end"] = s["line"] + text[s["a"]:s["b"]].count("\n")
        s["stmt"] = s["file"], max(text.rfind(c, 0, s["a"]) for c in ";{}")
        decided[s["stmt"]] += row["rate"] * (s["kind"] in ("and", "or"))
    for s, row in rows:
        trials = reached(s, [o for o, _ in rows if o["file"] == s["file"]], checks, hits)
        row["checks"], row["checks_exact"] = trials
        row["ran"] = decided[s["stmt"]] > 0 if row["checks"] is None else row["checks"] > 0
    return [row for _, row in rows], missing


# ---- the lines

def blame(name):
    """(commit, date, subject) of each line."""
    ignore = REPO + "/.git-blame-ignore-revs"
    out, seen = [], {}
    for block in re.split(r"^(?=[0-9a-f]{40} \d+ \d+)", git(
            "blame", "-w", *(["--ignore-revs-file", os.path.abspath(ignore)] if os.path.exists(ignore) else []),
            "--line-porcelain", SHA, "--", f"src/{name}"), flags=re.M)[1:]:
        sha = block[:40]
        if sha not in seen:
            at, tz = re.search(r"^author-time (\d+)\nauthor-tz ([-+]\d{4})$", block, re.M).groups()
            zone = dt.timezone(dt.timedelta(hours=int(tz[:3]), minutes=int(tz[0] + tz[3:])))
            seen[sha] = (sha[:8], str(dt.datetime.fromtimestamp(int(at), zone).date()),
                         re.search(r"^summary (.*)$", block, re.M)[1])
        out.append(seen[sha])
    return out


def sister_sites(rows):
    p = subprocess.run([sys.executable, "-I", HERE + "/twins.py", SHA, "--json", "--files", ",".join(FILES)],
                       capture_output=True, text=True, env=os.environ | {"SF_REPO": REPO})
    if p.returncode:
        sys.exit("twins.py: " + p.stderr.strip())
    pairs = json.loads(p.stdout)
    for row in rows:
        row["sisters"] = [{"at": f'{b["file"]}:{b["line"]}', "func": b["func"], "text": b["text"], "sim": t["sim"],
                           "differs": t["kind"]} for t in pairs for a, b in ((t["a"], t["b"]), (t["b"], t["a"]))
                          if a["file"] == row["file"] and a["line"] <= row["line"] and row["end"] <= a["end"]]


# ---- the tests

def tokens(text):
    """The words and signs of a text, every number as 0."""
    return ["0" if t[0].isdigit() else t for t in TOKEN.findall(text)]


@functools.lru_cache(None)
def alike(a, b):
    """How alike two lines are, 0 to 1, and how much of the shorter one is in the other. Numbers don't count."""
    a, b = tokens(a), tokens(b)
    both = sum((collections.Counter(a) & collections.Counter(b)).values())
    return 2 * both / (len(a) + len(b)), both / min(len(a), len(b))


def length(r):
    """Threads, and STC, LTC or VLTC+ by thinking time per game times threads, as in family.py."""
    threads = r.get("threads") or (8 if r["tc"] in ("5+0.05", "20+0.2") else 1)
    clock, _, inc = r["tc"].partition("+")
    try:
        cost = (float(clock.split("/")[-1]) + 60 * float(inc or 0)) * threads / 16
    except ValueError:
        return threads, "other"
    return threads, "STC" if cost < 5 else "LTC" if cost < 17 else "VLTC+"


def verdict(r):
    return {"accepted": "passed", "rejected": "failed"}.get(r["state"], "stopped")


def added_text(files):
    """What a diff adds in all its source files, without the lines that only moved."""
    out = []
    for name, patch in files.items():
        if name.endswith((".cpp", ".h")):
            gone = {ds.code(l) for l in patch.split("\n") if l[:1] == "-"}
            out += [c for l in patch.split("\n") if l[:1] == "+" and (c := ds.code(l)) not in gone]
    return f' {" ".join(TOKEN.findall(" ".join(out)))} '


def file_patch(name, patch, base):
    """What a diff does to one file: its changed lines with their place, and the names left on each side."""
    lines = [(sign, code, func, step) for hunk in re.split(r"^(?=@@ )", patch, flags=re.M)
             for _, sign, code, func, step, _ in ds.changes({name: hunk}, base)]
    signs = collections.defaultdict(set)
    for sign, code, _, _ in lines:
        signs[code].add(sign)
    lines = [l for l in lines if len(signs[l[1]]) == 1]  # the rest only moved
    side = {s: [ds.code(l) for l in patch.split("\n") if l[:1] in (" ", s)] for s in "-+"}
    return {"lines": [(sign, code, f' {" ".join(tokens(code))} ', ds.idents(code), func, step)
                      for sign, code, func, step in lines],
            "text": {s: f' {" ".join(tokens(" ".join(ls)))} ' for s, ls in side.items()},
            "count": {s: collections.Counter(tokens(" ".join(ls))) for s, ls in side.items()},
            "open": {s: collections.Counter(tokens(" ".join(l for l in ls if not l.endswith(";"))))
                     for s, ls in side.items()}}


def taken_out(row, p, line):
    """Is the text there less often than before (numbers don't count), and each of its names too? A
    condition that was only rewritten keeps its names. The statement under an if often changes along, so
    a name in finished statements (they end with ;) only counts if it is new there: r += 5 * cutNode."""
    if len(row["rx"].findall(p["text"]["+"])) >= len(row["rx"].findall(p["text"]["-"])):
        return False
    if row["kind"] in ("min", "max", "clamp"):
        return p["count"]["+"][row["kind"]] < p["count"]["-"][row["kind"]]
    was, now, was_open, now_open = p["count"]["-"], p["count"]["+"], p["open"]["-"], p["open"]["+"]
    return all(now[n] < was[n] for n in row["names"]) or not line.endswith(";") and all(
        now_open[n] < was_open[n] and (now[n] == now_open[n] or was[n] > was_open[n]) for n in row["names"])


def moved(row, p, i):
    """Does an added line hold the condition as it stood on removed line i, numbers and all?"""
    old = [p["lines"][i][1]] if row["end"] == row["line"] else [l[1] for l in p["lines"] if l[0] == "-"]
    words = TOKEN.findall(" ".join(old))
    for m in row["rx"].finditer(f' {" ".join(tokens(" ".join(old)))} '):
        at = m.string.count(" ", 0, m.start())
        if re.search(row["start"] + re.escape(f' {" ".join(words[at:at + m[0].count(" ") - 1])} ') + END, p["added"]):
            return True
    return False


def effects(rows, p, places):
    """What a patch does to the rows of its file: [(row, found by, whether it takes the condition out)]."""
    found, was, best = {}, collections.defaultdict(dict), {}
    for i, (sign, code, text, names, func, step) in enumerate(p["lines"]):
        # a base commit the clone doesn't have: then only the index knows the steps, if anybody
        steps = {step} if step else {st for fn, st in places if fn == func}
        # steps get split and renamed, so a long removed line may also have been in another step
        long_gone = sign == "-" and len(tokens(code)) >= 10
        for row in rows:
            here = row["step"] in steps or "" in steps
            if row["func"] != func or not (here or long_gone):
                continue
            like, inside = map(max, zip(*(alike(code, l) for l in row["source"])))
            if here and like >= SAME_LINE:
                found[row["id"]] = "line"
            elif here and row["names"] <= names and row["weight"] >= TELLING:
                found.setdefault(row["id"], "names")
            if sign == "-" and (like >= SAME_LINE or here and (like >= 0.5 or inside >= SAME_LINE)) \
                    and (row["end"] > row["line"] or row["rx"].search(text)) and taken_out(row, p, code):
                # the same condition often stands at several places: a removed line is the one most like it
                was[row["id"]][i] = like + 0.1 * here
                best[i, row["rx"]] = max(was[row["id"]][i], best.get((i, row["rx"]), 0))
    out = set()
    for row in rows:
        gone = [i for i, like in was[row["id"]].items() if like == best[i, row["rx"]]]
        if gone and found.get(row["id"]) != "line":
            found[row["id"]] = "text"
        if gone and not any(moved(row, p, i) for i in gone):
            out.add(row["id"])
    return [(row, found[row["id"]], row["id"] in out) for row in rows if row["id"] in found]


def add_tests(rows):
    try:
        cache, index, diffs = fishtest.load_cache(), ds.load_index(), load_diffs()
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        sys.exit(f"a file in {os.path.dirname(fishtest.CACHE)} is damaged or being written right now: {e!r}")
    if cache and not index and os.path.exists(ds.INDEX) and os.path.getsize(ds.INDEX):
        sys.exit(f"the index {ds.INDEX} was made by another version of describe.py: run describe.py, it rebuilds it")
    if not (cache and index and diffs):
        sys.exit(f"no tests in {os.path.dirname(fishtest.CACHE)}: run fishtest.py sync, removals_refresh.py --all and "
                 "describe.py in fishtest/ first")
    n, window = collections.Counter(), []
    n["reach"] = args.until
    for r in cache:
        if not r or any(r.get(k) is None for k in NEEDED) or "bounds" not in r or not DAY.match(r["date"]):
            n["broken"] += 1
            continue
        end = r["done"] if DAY.match(r.get("done") or "") else r["date"]
        n["reach"] = min(n["reach"], end[:10])
        if r["date"] >= SINCE and end[:10] <= args.until:
            window.append(r)
    # no record of the code this test ran, and not because GitHub lost it
    behind = sum(diff_key(r) not in index and diffs.get(diff_key(r)) != {} for r in window)
    if behind > BEHIND:
        sys.exit(f"the index is behind the cache, {behind} of {len(window)} tests have no record: "
                 "run removals_refresh.py --all, then describe.py")
    n["window"], n["bad records"] = len(window), len(index)
    index = {k: d for k, d in index.items() if all(d.get(f) is not None for f in RECORD)}
    n["bad records"] -= len(index)
    index = {k: d for k, d in index.items() if d["date"] <= args.until}
    weight = ds.weights(index)
    for row in rows:
        row["names"] = ds.idents(row["code"])
        row["weight"] = sum(weight[w] for w in row["names"])
        # the condition as a whole: not as a part of !x, a->x, x - 5 or 3 * x
        row["start"] = "" if row["kind"] in ("min", "max", "clamp") else "(?:^|(?<=[(&|=,?:])|(?<=return))"
        row["rx"] = re.compile(("(?<=if [(])" if row["kind"] == "if" else row["start"])
                               + re.escape(f' {" ".join(tokens(row["code"]))} ') + END)
        row["tests"], row["tests_by_names"] = [], []
    tests = collections.defaultdict(list)
    for r in window:
        rec = index.get(diff_key(r)) or index.get(f'{r["user"]}/{r["branch"]}')
        if not rec or not diff_of(diffs, r):
            n["no diff"] += 1
        elif rec["coarse"]:
            n["coarse"] += 1  # it touches everything and says nothing
        elif rec["action"] == "constant change" and rec["size"] > 10:
            n["tunes"] += 1
        elif not r["bounds"]:
            n["no sprt"] += 1
        else:
            tests[rec["key"]].append((r, rec))
    for rs in tests.values():
        rec, files = rs[0][1], diff_of(diffs, rs[0][0])
        added = added_text(files)
        for name, patch in files.items():
            short = name.rsplit("/", 1)[-1]
            if short not in FILES:
                continue
            base = rs[0][0].get("base") or ""
            p = file_patch(name, patch, base) | {"added": added}
            n["patches"] += 1
            n["no base"] += not ds.base_places(base, name)
            places = {(fn, st) for f, fn, st in rec["where"] if f == short}
            for row, found, out in effects([row for row in rows if row["file"] == short], p, places):
                row["tests_by_names" if found == "names" else "tests"] += [
                    {"id": r["id"], "user": r["user"], "branch": r["branch"], "date": r["date"], "tc": r["tc"],
                     "threads": length(r)[0], "length": length(r)[1], "bounds": r["bounds"],
                     "verdict": verdict(r), "elo": fishtest.elo_text(r), "found_by": found, "takes_it_out": out,
                     "size": rec["size"], "attempt": out and is_nonreg(r) and rec["size"] <= MAX_LINES}
                    for r, _ in rs]
    for row in rows:
        for k in ("tests", "tests_by_names"):
            row[k].sort(key=lambda t: (t["date"], t["id"]), reverse=True)
        row["last_test"] = max((t["date"] for t in row["tests"]), default=None)
        row["tried"] = any(t["attempt"] for t in row["tests"])
        for k in ("names", "weight", "rx", "start"):
            del row[k]
    return n


REF = read_json(f"{C}/base/ref.json")
if not {"ref", "sha", *SETS} <= set(REF):
    sys.exit(f"{C}/base/ref.json is not complete: run counters/setup.sh again")
SHA = REF["sha"]
sources = {f: git("show", f"{SHA}:src/{f}") for f in FILES}
plain = {f: re.sub(r"//.*", lambda m: " " * len(m[0]), text) for f, text in sources.items()}  # no comments
rows, missing = counted_rows()
for name in FILES:
    lines, where, who = sources[name].split("\n"), ds.places(sources[name]), blame(name)
    for row in rows:
        if row["file"] == name:
            span = range(row["line"] - 1, row["end"])
            row["source"] = [c for i in span if (c := ds.code(" " + lines[i]))]
            func, row["step"] = where[row["line"] - 1]
            row["func"] = ds.FUNCS.get((name, func), func)
            row["commit"], row["date"], row["subject"] = max((who[i] for i in span), key=lambda w: w[1])
sister_sites(rows)
n = add_tests(rows)

for row in rows:
    row["source"] = [ds.raw(" " + l).strip() for l in sources[row["file"]].split("\n")[row["line"] - 1:row["end"]]]
    row["rare"], row["old"] = row["rate"] < RARE, row["date"] < SINCE
    row["yes"] = row["rare"] + row["old"] + (not row["tried"])
rows.sort(key=lambda r: (not r["ran"], -r["yes"], not r["checks"],
                         (r["decided"] + 3) / r["checks"] if r["checks"] else 0,
                         r["date"], r["file"], r["line"], r["id"]))
for i, row in enumerate(rows, 1):
    row["rank"] = i

ran = [r for r in rows if r["ran"]]
head = [f"{len(rows)} conditions of {' and '.join(FILES)} at {SHA}, tests from {SINCE} to {args.until}",
        f"  {sum(r['rare'] for r in ran)} decide under {RARE} times per million nodes, "
        f"{sum(r['old'] for r in ran)} sit on a line untouched since {SINCE}, "
        f"{sum(not r['tried'] for r in ran)} had no removal attempt since; all three: "
        f"{sum(r['yes'] == 3 for r in ran)}",
        f"  {len(rows) - len(ran)} more were never reached on the position sets (at the end); {missing} could not be "
        "counted (other CPU's code, or could not be wrapped)",
        "  order: more of the three first, then the ones checked most often per time they decided",
        f"  counts from {C}, built on {REF['ref']} = {SHA}: " + ", ".join(
            f"{label} {REF[w]} nodes" for w, label in SETS.items())]
foot = [f"Tests: {n['window']} finished in the window, {n['no diff']} of them without a diff and not searched, "
        f"{n['broken']} cache entries and "
        f"{n['bad records']} index records unreadable.",
        f"In no row: {n['coarse']} tests with a coarse diff (over 400 lines, over 30 files or cut off), "
        f"{n['tunes']} that change over 10 lines of numbers only, {n['no sprt']} without SPRT bounds.",
        f"{n['patches']} changes to these files compared, {n['no base']} of them placed by the diff alone (base commit "
        f"not in the clone). {sum(not r['func'] for r in rows)} conditions are in no known function and got no tests.",
        "Running tests are not in here, ask fishtest/family.py before you start.",
        "Rare is not harmless: a depth cap that blocks 0.01% of the prunes can still be what keeps mates short.",
        "Never true is not dead: legality checks, mate guards, tablebase code and safety clamps guard against things",
        "these positions never produce. For those you need a proof, not a count.",
        "\"In N checks\" is over all four sets; a condition checked a few dozen times had no chance to show its other",
        "side. A rate depends on the depth and on the positions, so look at all four, and look deeper before you call",
        "something rare. Rates that fade with depth were checked once, bench 13 to 24: 56 of 682 conditions decide 5",
        "times less often there, every one is structure (root, PV, first plies) or a guard, nothing to remove.",
        "The next step for a row is the referee (referee/) and the mate check (mate/), not a test."]
if n["reach"] > SINCE:
    foot.insert(0, f"WARNING: the test cache only goes back to {n['reach']}, removal attempts before that are not "
                   "known.")
if args.json:
    json.dump({"schema": SCHEMA, "ref": SHA, "counts": REF, "since": SINCE, "until": args.until, "summary": head,
               "notes": foot, "rows": rows}, sys.stdout, indent=1)
    sys.exit()


def short(n):
    return f"{n / 1e6:.1f}M" if n >= 1e6 else f"{n / 1e3:.1f}k" if n >= 1e3 else str(n)


def attempts(row):
    """One text per patch: who, when, how it went at each length."""
    patches = collections.defaultdict(list)
    for t in row["tests"]:
        if t["attempt"]:
            patches[t["user"], t["branch"]].append(t)
    return [f"{u}/{b} " + ", ".join(f'{t["length"]}{" %dth" % t["threads"] if t["threads"] > 1 else ""} {t["verdict"]} '
                                    f'{t["elo"]} {t["date"]} {t["id"][:8]}' for t in reversed(ts))
            for (u, b), ts in patches.items()]


print("\n".join(head))
for row in rows[:args.top or None]:
    place = f'{row["func"]}{" / " + row["step"] if row["step"] else ""}'
    print(f'\n{row["rank"]:3d}. {row["file"]}:{row["line"]} {place}  [{row["kind"]}]  {row["code"][:110]}')
    print("     per M " + ("" if row["exact"] else "at most ")
          + ", ".join(f'{label} {row["per_million"][w]:.2f}' for w, label in SETS.items())
          + ("  (never reached, as far as the counts can tell)" if not row["ran"] else "; checks not known"
             if row["checks"] is None else
             f'; {short(row["decided"])} in {"" if row["checks_exact"] else "at most "}{short(row["checks"])} checks'))
    print(f'     line {row["date"]} {row["commit"]} {row["subject"][:90]}')
    tried = attempts(row)
    print(f'     tests: {len(row["tests"])}' + (f', last {row["last_test"]}' if row["tests"] else "")
          + (f' (and {len(row["tests_by_names"])} more by names)' if row["tests_by_names"] else "")
          + f'; removal attempts: {len(tried) or "none"}')
    for t in tried[:4]:
        print("       " + t[:170])
    if row["sisters"]:
        print("     sisters: " + ", ".join(dict.fromkeys(f'{s["at"]} {s["func"]}' for s in row["sisters"][:4])))
print("\n" + "\n".join(foot))
