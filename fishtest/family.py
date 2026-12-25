#!/usr/bin/env python3
"""Count the whole family: every Fishtest test of an idea, by anyone, by time control and threads.

  family.py [REGEX ...] [--like-diff FILE|REF] [--touch IDENT ...] [--where PLACE]
            [--rate] [--show] [--json] [--top N] [--min SCORE] [--ids ID ...]
            [--since YYYY-MM-DD] [--user NAME] [--not REGEX] [--fetch N] [--base REF]

Two ways to find a test, use both:

by words     REGEX matches a branch name, commit message, Info text (tag: name) or a changed line of
             the diff, with its + or - (tag: code). Case doesn't matter.
by what the patch does (the semantic search; needs describe.py run once)
  --like-diff  your patch, as a diff file or a git ref in $SF_REPO: tests that change the same
               place and the same variables, rare variables counting more (tag: touches), and tests
               that change a near-copy of one of your lines somewhere else, from twins.py (tag: twin)
  --touch      the same by hand: tests whose diff has one of these identifiers on a changed line
  --where      only tests that change this place: a function, or a step of search like "LMR",
               "null move", "ProbCut" (describe.py has the list). Alone it lists all of them.
               Tests whose step is not known (old base commit not in your clone) come along, marked.

A test that ran the same code as a hit, or the same branch under the same message, comes along
(tag: same). The count comes first, then the tests, newest first.

  --rate    pass rates by kind of change (removal, added term, constant change, ...) for the hits
            at the place asked for, with the tests behind each rate
  --show    the changed lines of every hit: read them, the tags only say how it was found
  --json    everything as one JSON object, for a script or an agent
  --top     how many patches --like-diff and --touch may add, best first (default 40, 0 = all)
  --min     lowest overlap score --like-diff keeps (default 0.3)
  --ids     count exactly these tests (ids or their first 8 characters), nothing else: for the
            count of a family you sorted by hand
  --since   first day to count from (default: one year back)
  --user    only this author's tests
  --not     leave out author/branch names matching this, for strangers you found in the list
  --fetch   get up to N missing diffs from GitHub first (needs gh logged in), authors who
            already have a match first
  --base    what your patch was made on. For a ref the default is its merge base with master.
            For a diff file give it to get the steps of search and the twins.

It goes by place and identifiers and does not understand the idea. The same idea written with
other variables (a new table under a new name) or ported from another engine it won't connect, and
"reduce more" and "reduce less" on one line look the same to it. It lists wide on purpose: expect
cousins and strangers in the list and sort them yourself.

One pass means little when ten others failed, so look at the LTC count before you add another.
"2 of 9 STC passed" has all nine in it: failed, stopped and still running ones too.
Reads the local cache (fishtest.py sync first) and the running tests from Fishtest.
"""
import argparse
import collections
import datetime as dt
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python3 -I leaves this folder out
sys.dont_write_bytecode = True  # no __pycache__ in the repo
import describe as ds  # noqa: E402
import fishtest  # noqa: E402
from removals_refresh import (by_branch, changed_lines, diff_key, diff_of, fetch_diffs, is_nonreg,  # noqa: E402
                              load_diffs, source)

ap = argparse.ArgumentParser(description=__doc__, usage=argparse.SUPPRESS,
                             formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("regex", nargs="*")
ap.add_argument("--like-diff", metavar="FILE|REF")
ap.add_argument("--touch", nargs="+", default=[], metavar="IDENT")
ap.add_argument("--where", metavar="PLACE")
ap.add_argument("--rate", action="store_true")
ap.add_argument("--show", action="store_true")
ap.add_argument("--json", action="store_true")
ap.add_argument("--top", type=int, default=40, metavar="N")
ap.add_argument("--min", type=float, default=0.3, metavar="SCORE")
ap.add_argument("--ids", nargs="+", default=[], metavar="ID")
ap.add_argument("--since", type=lambda s: str(dt.date.fromisoformat(s)),
                default=str(dt.date.today() - dt.timedelta(days=365)))
ap.add_argument("--user")
ap.add_argument("--not", dest="leave_out", metavar="REGEX")
ap.add_argument("--fetch", type=int, default=0, metavar="N")
ap.add_argument("--base", metavar="REF")
args = ap.parse_args()
if not (args.regex or args.like_diff or args.touch or args.where or args.ids):
    sys.exit(__doc__)
rxs = [re.compile(x, re.I) for x in args.regex]
REPO = os.path.expanduser(os.environ.get("SF_REPO", "."))
TOKEN = re.compile(r"\w+|[^\w\s]")
AROUND = 0.3  # weight of an identifier next to the change against one on a changed line
INSIDE = 3.0  # least weight of shared identifiers for a patch that sits inside the query's lines


def git(*a):
    p = subprocess.run(["git", "-C", REPO, *a], capture_output=True, text=True, encoding="utf-8", errors="replace")
    return p.stdout if p.returncode == 0 else None


def length(r):
    """STC, LTC or VLTC+ by thinking time per game times threads, so 5+0.05 on 8 threads is an STC."""
    # Old cache entries have no thread count; these two TCs are the usual 8-thread ones.
    threads = r.get("threads") or (8 if r["tc"] in ("5+0.05", "20+0.2") else 1)
    clock, _, inc = r["tc"].partition("+")
    cost = (float(clock.split("/")[-1]) + 60 * float(inc or 0)) * threads / 16  # 10+0.1 is 1
    return threads, "STC" if cost < 5 else "LTC" if cost < 17 else "VLTC+"


def verdict(r):
    if r.get("active"):
        return "running" if r["games"] else "waiting"
    if r["state"] in ("accepted", "rejected"):
        return "passed" if r["state"] == "accepted" else "failed"
    return "tune" if r["state"] == "spsa" else "stopped" if r["bounds"] else "no SPRT"


def kind(r):
    return "-" if not r["bounds"] else "nonreg" if is_nonreg(r) else "gain"


def games(r):
    """Rows of an older cache hold the games handed out, not the games played: mark them."""
    return f'{r["games"]}{"" if "penta" in r else "?"}'


def text_match(r):
    for text in (r["branch"], r["msg"], r.get("info", "")):
        if any(rx.search(text) for rx in rxs):
            return "name"


def files_of(r):
    return diff_of(diffs, r)


def record(r):
    return index.get(diff_key(r)) or index.get(f'{r["user"]}/{r["branch"]}')


def code_match(r):
    lines = [l for patch in source(files_of(r)) for l in changed_lines(patch)]
    return "code" if any(rx.search(l) for rx in rxs for l in lines) else None


# ---- the query of the semantic search

def query_patch():
    """The patch to compare with as {file: patch}, and the commit it was made on ("" if unknown)."""
    q = args.like_diff
    if os.path.isfile(q):
        with open(q, encoding="utf-8", errors="replace") as f:
            return ds.split_patch(f.read()), (git("rev-parse", args.base) or "").strip() if args.base else ""
    base = (git("merge-base", args.base or "master", q) or "").strip()
    text = base and git("diff", base, q)
    if not text:
        sys.exit(f"{q}: not a file, and not a ref with changes against {args.base or 'master'} in {REPO} "
                 "(set SF_REPO)")
    return ds.split_patch(text), base


def twin_lines(files, base):
    """Near-copies of the query's changed lines elsewhere in the source: [(file, sister, own line, where)]."""
    sides = [(base, "-")] + ([(args.like_diff, "+")] if not os.path.isfile(args.like_diff) else [])
    out, note = {}, ""
    for ref, sign in sides:
        changed = collections.defaultdict(set)
        for name, patch in files.items():
            for line in patch.split("\n"):
                if line[:1] == sign and len(ds.code(line)) >= 15:
                    changed[name.rsplit("/", 1)[-1]].add(ds.code(line))
        if not changed:
            continue
        p = subprocess.run([sys.executable, "-I", os.path.dirname(os.path.abspath(__file__)) + "/../twins.py",
                            ref, "--json", "--files", ",".join(sorted(changed))],
                           capture_output=True, text=True, env=os.environ | {"SF_REPO": REPO})
        if p.returncode:
            note = "twins.py could not read the source: " + (p.stderr.strip().split("\n") or [""])[-1][:120]
            continue
        at = {}  # file -> line numbers of the changed lines in this version of the file
        for name in changed:
            hit = collections.defaultdict(list)
            for i, l in enumerate((git("show", f"{ref}:src/{name}") or "").split("\n"), 1):
                c = ds.code(" " + l)
                if c in changed[name]:
                    hit[c].append(i)
            at[name] = {i for ii in hit.values() if len(ii) <= 2 for i in ii}

        def touched(u):
            return any(u["line"] <= i <= u["end"] for i in at.get(u["file"], ()))

        for pair in json.loads(p.stdout):
            for own, sis in ((pair["a"], pair["b"]), (pair["b"], pair["a"])):
                if touched(own) and not touched(sis):
                    for s, o in ((sis["text"], own["text"]), (sis["guard"], own["guard"])):
                        if s and s != o:
                            out.setdefault((sis["file"], s), (o, f'{sis["file"]}:{sis["line"]} {sis["func"]}'))
    return [(f, s, o, w) for (f, s), (o, w) in out.items()], note


def fscore(a, b):
    """How alike two token bags are, 0 to 1."""
    both = sum((a & b).values())
    return 2 * both / (sum(a.values()) + sum(b.values())) if both else 0.0


def bag(text):
    return collections.Counter(TOKEN.findall(ds.NUMBER.sub("0", text)))


def real_changes(files):
    """(file name, token bag) of each changed line that is not just moved, re-indented or half a statement."""
    out = []
    for name, patch in files.items():
        lines = changed_lines(patch)
        signs = collections.defaultdict(set)
        for line in lines:
            signs[ds.code(line)].add(line[0])
        for c in signs:
            if len(signs[c]) == 1 and c.count("(") == c.count(")"):
                b = bag(c)
                if sum(b.values()) >= 6:
                    out.append((name.rsplit("/", 1)[-1], b))
    return out


def tune(rec):
    """A patch that only moves numbers in many places: it has a line like anybody's."""
    return rec["coarse"] or (rec["action"] == "constant change" and rec["size"] > 10)


def place_hit(rec):
    """Does the record change the place asked for? "maybe" if it is in search but its step is not known."""
    w = args.where.lower()
    if any(w in fn.lower() or w in st.lower() for _, fn, st in rec["where"]):
        return True
    return "maybe" if w_is_step and any(fn in ("search", "qsearch") and not st for _, fn, st in rec["where"]) else False


def near(qw, rec):
    """1 for the same place, 0.9 if one side doesn't know its step, 0.8 same function, 0.6 same file, else 0.4."""
    best = 0.4
    for f, fn, st in rec["where"]:
        for qf, qfn, qst in qw:
            if f == qf:
                best = max(best, 0.6 if fn != qfn else 1.0 if st == qst else 0.9 if not (st and qst) else 0.8)
    return best


# ---- the tests: cache plus what is on Fishtest right now
cache = fishtest.load_cache()
runs = {r["id"]: r for r in cache}
active_error = None
try:
    for run in fishtest.get("/active_runs").values():
        r = fishtest.slim(run)
        runs[r["id"]] = r | {"active": True}
except OSError as e:
    active_error = e
runs = [r for r in runs.values() if r["date"] >= args.since and args.user in (None, r["user"])]
runs.sort(key=lambda r: (r["date"], r["id"]))

diffs = load_diffs()
if args.fetch:
    authors = {r["user"] for r in runs if text_match(r)}
    missing = [r for r in reversed(runs) if diff_key(r) not in diffs and not files_of(r)]
    missing.sort(key=lambda r: r["user"] not in authors)
    keys = set(list(dict.fromkeys(diff_key(r) for r in missing))[:args.fetch])
    diffs = fetch_diffs([r for r in missing if diff_key(r) in keys])
index = ds.load_index()
semantic = bool(args.like_diff or args.touch or args.where)
w_is_step = bool(args.where) and any(args.where.lower() in st.lower() for d in index.values() for _, _, st in d["where"])
unplaced = set()  # diff keys that are in only because their step is not known

# ---- who is in
family = {}  # id -> test, with "tags" and maybe "score"


def add(r, tag, score=None):
    t = family.setdefault(r["id"], r | {"tags": []})
    if tag not in t["tags"]:
        t["tags"].append(tag)
    if score is not None:
        t["score"] = max(score, t.get("score", 0))


for r in runs:
    why = rxs and (text_match(r) or code_match(r))
    if why:
        add(r, why)
    if any(r["id"].startswith(i) for i in args.ids):
        add(r, "id")

q_where, q_idents, q_around, twins, twin_note, more = [], set(), set(), [], "", 0
if semantic:
    if args.like_diff:
        q_files, q_base = query_patch()
        q = ds.describe(q_files, q_base)
        q_where, q_idents = [tuple(w) for w in q["where"]], set(q["add"]) | set(q["del"])
        # the unchanged lines around the change count a little: a one-line patch often has its
        # telling name on the line above (the if it sits under)
        q_around = set().union(*(ds.idents(ds.code(l)) for p in q_files.values() for l in p.split("\n")
                                 if l[:1] == " ")) - q_idents
        if q_base:
            twins, twin_note = twin_lines(q_files, q_base)
        else:
            twin_note = "no twins looked for: a diff file needs --base REF for that"
    q_idents |= set(args.touch)
    idf = ds.weights(index)
    q_lines = real_changes(q_files) if args.like_diff else []
    total = sum(idf[w] for w in q_idents) + AROUND * sum(idf[w] for w in q_around)
    scores = {}
    for key, rec in index.items():
        hit = place_hit(rec) if args.where else True
        if not hit:
            continue
        if hit == "maybe":
            unplaced.add(key)
        s = 1.0
        mine = set(rec["add"]) | set(rec["del"])
        if args.touch and not args.like_diff:  # any of the names; more of them, and rarer ones, first
            s = sum(idf[w] for w in q_idents & mine) / (total or 1)
            if not s:
                continue
            scores[key] = s
            continue
        if q_idents:
            s = (sum(idf[w] for w in q_idents & mine) + AROUND * sum(idf[w] for w in q_around & mine)) / (total or 1)
            # a test that changes one of your own lines (other numbers don't count) goes to the top
            if q_lines and q_idents & mine and not tune(rec):
                same = max((fscore(b, qb) for f, b in real_changes(diffs.get(key, {})) for qf, qb in q_lines if f == qf),
                           default=0)
                if same >= 0.8:
                    s = max(s, 0.6 + 0.4 * same)
            # a patch far bigger than the query has every identifier by chance: count it for less
            s *= min(1, (len(q_idents) + 10) / (len(mine) + 10)) ** 0.5
            # the other way round: a small patch made only of names on or next to your lines (the if
            # above your line, say). Needs one telling name or a few plain ones.
            inside = sum(idf[w] for w in mine & (q_idents | q_around))
            if inside >= INSIDE:
                s = max(s, 0.7 * inside / sum(idf[w] for w in mine))
            s *= (near(q_where, rec) if q_where else 1) * (0.5 if rec["coarse"] else 1)
        if s >= args.min:
            scores[key] = s
    by_key = collections.defaultdict(list)
    for r in runs:
        rec = record(r)
        if rec:
            by_key[rec["key"]].append(r)
    keep = [k for k in sorted(scores, key=lambda k: -scores[k]) if k in by_key]  # patches with a test in the window
    if args.top and q_idents and len(keep) > args.top:  # a place alone has no best ones: all of them
        more, keep = len(keep) - args.top, keep[:args.top]
    for k in keep:
        for r in by_key[k]:
            add(r, "touches", round(scores[k], 2))
    # sister sites: a changed line that is nearer to the twin than to the query's own line
    sis = [(f, bag(s), bag(o)) for f, s, o, _ in twins]
    for key, rs in by_key.items() if sis else ():
        if tune(index[key]):
            continue
        if any(f == sf and fscore(b, sb) >= 0.8 and fscore(b, sb) > fscore(b, ob)
               for f, b in real_changes(files_of(rs[0])) for sf, sb, ob in sis):
            for r in rs:
                add(r, "twin")

# Resubmissions and LTCs of the same code, even when their text says nothing ("LTC", "take 2").
shas = {r["new"] for r in family.values() if r.get("new")}
names = {(r["user"], r["branch"], r["msg"]) for r in family.values()}
for r in runs:
    if r["id"] not in family and (r.get("new") in shas or (r["user"], r["branch"], r["msg"]) in names):
        add(r, "same")

left_out = {i: f'{r["user"]}/{r["branch"]}' for i, r in family.items()
            if args.leave_out and re.search(args.leave_out, f'{r["user"]}/{r["branch"]}', re.I)}
family = {i: r for i, r in family.items() if i not in left_out}

# ---- the count
out = []
tally = collections.Counter((length(r)[1], length(r)[0] > 1, kind(r), verdict(r)) for r in family.values())


def count(size=None, smp=None, bounds=None, result=None):
    return sum(n for (s, m, k, v), n in tally.items()
               if size in (None, s) and smp in (None, m) and (k in bounds if bounds else k != "-") and result in (None, v))


def passes(smp=None, bounds=None):
    sizes = [s for s in ("STC", "LTC", "VLTC+") if count(s, smp, bounds) or (s != "VLTC+" and smp is None)]
    return ", ".join(f"{count(s, smp, bounds, 'passed')} of {count(s, smp, bounds)} {s} passed" for s in sizes)


empty = sum(r["games"] == 0 and verdict(r) == "stopped" for r in family.values())
other = sum(n for (_, _, k, _), n in tally.items() if k == "-")
by_author = collections.Counter(r["user"] for r in family.values())
by_tag = collections.Counter(t for r in family.values() for t in r["tags"])
if not family:
    out.append(f"nothing close: no test since {args.since} matches"
               + (" by words" if rxs else "") + (" or" if rxs and semantic else "")
               + (" by place and identifiers" if semantic else "")
               + ". Read below how far this could look before you call it new.")
else:
    out.append(f"{len(family)} tests since {args.since}{f' by {args.user}' if args.user else ''}: {passes()}; "
               f"{len(by_author)} author{'s' * (len(by_author) != 1)}; {count(result='stopped')} stopped unfinished"
               f"{f' ({empty} without a game)' if empty else ''}, "
               f"{count(result='running') + count(result='waiting')} still active"
               f"{f', {other} tunes or fixed-length runs' if other else ''}")
    if count(smp=True) and count(smp=False):
        out.append(f"  1 thread: {passes(False)}\n  several threads: {passes(True)}")
    elif count(smp=True):
        out.append("  all of them with several threads")
    if count(bounds=("gain",)) and count(bounds=("nonreg",)):
        out.append(f"  gainer bounds: {passes(None, ('gain',))}\n  non-regression bounds: {passes(None, ('nonreg',))}")
    out.append("  found by: " + ", ".join(f"{t} {n}" for t, n in by_tag.most_common())
               + (f"; {more} more patches matched with a lower score, --top 0 lists them" if more else ""))
    out.append("  authors: " + ", ".join(f"{u} {n}" for u, n in by_author.most_common()))
if left_out:
    out.append(f"  left out by --not: {len(left_out)} tests of " + ", ".join(dict.fromkeys(left_out.values())))
if args.like_diff:
    out.append(f"  your patch: {q['action']}, {q['size']} lines, at " + "; ".join(map(ds.place, q_where[:6]))
               + (f" ... {len(q_where) - 6} more places" if len(q_where) > 6 else ""))
    for f, s, o, w in twins:
        out.append(f"  twin of a line of yours, at {w}: {s[:110]}")
    if twin_note:
        out.append(f"  {twin_note}")

# What this count can't see. Finished tests come in the order they finished, so that is what the cache reaches.
out.append("\nHow far this looked:")
new_style = [r for r in cache if "done" in r]
old_style = sorted(r["date"] for r in cache if "done" not in r)
if not cache:
    out.append("  WARNING: the cache is empty, finished tests are NOT counted. Run fishtest.py sync.")
else:
    # Entries of an older cache don't say when a test finished; the 1st percentile of the start dates is close.
    reach = old_style[len(old_style) // 100] if len(old_style) > 100 else min(r["done"] for r in new_style)[:10]
    last = max((r["done"] for r in new_style), default=old_style[-1] if old_style else "")
    if reach > args.since:
        out.append(f"  WARNING: the cache only goes back to {reach}. Tests that finished before that are NOT counted, "
                   f"so this can't say an idea was never tried since {args.since}.")
        out.append("  Older ones need a Fishtest token: fishtest.py sync --pages N (50 tests a page, see its help).")
    else:
        out.append(f"  finished tests: complete back to {'about ' if len(old_style) > 100 else ''}{reach}")
    for r in new_style:
        if r.get("hole_since", "") and r["done"] >= args.since:
            out.append(f"  WARNING: tests that finished between {r['hole_since']} and {r['done']} are missing from the cache")
    if fishtest.stamp(last) < dt.datetime.now(dt.timezone.utc).timestamp() - 86400:
        out.append(f"  WARNING: last synced {last}, what finished since is missing: run fishtest.py sync")
out.append(f"  running tests: {f'WARNING: not counted, {active_error}' if active_error else 'included'}")
no_info = sum("info" not in r for r in runs)
if no_info:
    out.append(f"  {no_info} of {len(runs)} tests were cached by an older version, without Info text and thread count: "
               "searched\n  by branch name and commit message only, 5+0.05 and 20+0.2 taken as 8 threads. Their game "
               "counts (marked ?) are\n  games handed out, not games played. fishtest.py sync --pages N reads them again.")
known = sum(bool(files_of(r)) for r in runs)
described = sum(bool(record(r)) for r in runs)
out.append(f"  code: diffs known for {known} of {len(runs)} tests; the other {len(runs) - known} have only a name and are "
           f"searched by words only\n  (--fetch N gets more)")
if semantic:
    live = sum(bool(r.get("active")) and not record(r) for r in runs)
    out.append(f"  by what the patch does: {described} of {len(runs)} tests have a record"
               + (f" ({known - described} with a diff are not described yet: run describe.py)" if known > described else "")
               + (f"; {live} running tests have none" if live else "")
               + ("\n  WARNING: no record at all. Run describe.py first." if not described else ""))

# ---- pass rates by kind of change
rated = []
if args.rate and family:
    here = [r for r in family.values() if record(r) and kind(r) != "-"
            and (not q_where or near(q_where, record(r)) >= 0.9) and (not args.where or place_hit(record(r)) is True)]
    spot = args.where or "; ".join(map(ds.place, q_where[:3])) or "any place"
    out.append(f"\nPass rates by kind of change, at {spot} ({len(here)} of the {len(family)} tests listed; "
               f"{sum(not record(r) for r in family.values())} have no diff and are in no class"
               + (f"; {more} more patches matched and are not counted, --top 0 counts them" if more else "") + "):")
    classes = collections.defaultdict(list)
    for r in here:
        classes[record(r)["action"], kind(r)].append(r)
        classes["any change", kind(r)].append(r)
    for (act, k), rs in sorted(classes.items(), key=lambda c: (c[0][1], c[0][0] == "any change", -len(c[1]))):
        parts = []
        for size in ("STC", "LTC", "VLTC+"):
            v = collections.Counter(verdict(r) for r in rs if length(r)[1] == size)
            if v:
                rest = ", ".join(f"{n} {w}" for w, n in v.most_common() if w != "passed")
                parts.append(f"{size} {v['passed']} passed of {sum(v.values())}" + (f" ({rest})" if rest else ""))
        ids = " ".join(r["id"][:8] for r in sorted(rs, key=lambda r: r["date"], reverse=True))
        out.append(f"  {act}, {'non-regression' if k == 'nonreg' else 'gainer'}: " + "; ".join(parts)
                   + (f"\n      {ids}" if act != "any change" else ""))
        rated.append({"action": act, "bounds": k, "tests": [r["id"] for r in rs]})


# ---- the tests, newest first
def shown_lines(r):
    """The changed lines of a test, the ones the query is about first."""
    lines = [" ".join(l.split()) for patch in source(files_of(r)) for l in changed_lines(patch)]
    return sorted(lines, key=lambda l: not (any(rx.search(l) for rx in rxs) or q_idents & ds.idents(ds.code(l))))


def note_of(r):
    return " ".join((r.get("info") or r["msg"]).split())


newest_first = sorted(family.values(), key=lambda r: (r["date"], r["id"]), reverse=True)
if args.json:
    tests = []
    for r in newest_first:
        rec = record(r) or {}
        threads, size = length(r)
        tests.append({"id": r["id"], "user": r["user"], "branch": r["branch"], "date": r["date"], "tc": r["tc"],
                      "threads": threads, "length": size, "bounds": kind(r), "verdict": verdict(r),
                      "games": r["games"], "games_exact": "penta" in r, "elo": fishtest.elo_text(r),
                      "tags": r["tags"], "score": r.get("score"), "note": note_of(r),
                      "where": [ds.place(w) for w in rec.get("where", [])], "action": rec.get("action"),
                      "size": rec.get("size"), "coarse": rec.get("coarse"), "has_diff": bool(files_of(r)),
                      "diff_by_branch_name": by_branch(diffs, r), "step_unknown": rec.get("key") in unplaced,
                      "lines": shown_lines(r) if args.show else None})
    json.dump({"summary": out, "rates": rated, "tests": tests}, sys.stdout, indent=1)
    sys.exit()

print("\n".join(out))
groups = collections.defaultdict(list)
for r in newest_first:
    groups[r["user"], r["branch"]].append(r)
if groups:
    print("\nThe tests, newest first:")
for (user, branch), tests in groups.items():
    rec = next(filter(None, map(record, tests)), None)
    tags = list(dict.fromkeys(t for r in tests for t in r["tags"]))
    score = max((r.get("score", 0) for r in tests), default=0)
    head = f"== {user}/{branch}  [{', '.join(tags)}{f' {score:.2f}' if score else ''}]"
    if rec:
        head += f"  {rec['action']}{', coarse' if rec['coarse'] else ''} at " \
            + "; ".join(map(ds.place, rec["where"][:3])) + (" ..." if len(rec["where"]) > 3 else "")
    elif not any(files_of(r) for r in tests):
        head += "  no diff, name only"
    if rec and rec["key"] in unplaced:
        head += "  (step not known, may be elsewhere in search)"
    if any(by_branch(diffs, r) for r in tests):
        head += "  (diff is the branch's last commit: an older test of a reused branch ran other code)"
    print(head)
    for r in tests:
        threads, size = length(r)
        print(f'  {r["date"]} {size:5} {threads}th {kind(r):6} {verdict(r):7} '
              f'{games(r):>7} games {"" if r["state"] == "spsa" else fishtest.elo_text(r):12} {r["id"][:8]} {note_of(r)[:90]}')
    if args.show:
        lines = next(filter(None, map(shown_lines, tests)), [])
        for l in lines[:14]:
            print("      " + l[:150])
        if len(lines) > 14:
            print(f"      ... {len(lines) - 14} more changed lines (--json has them all)")
