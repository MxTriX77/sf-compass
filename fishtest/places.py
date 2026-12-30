#!/usr/bin/env python3
"""Where do gains still come from: Fishtest pass rates per place in the engine and kind of change.

  places.py [SINCE] [--kind gainer|nonreg] [--place NAME [-v]] [--json]

  SINCE     YYYY-MM-DD, only tests started since then (default: the whole cache)
  --kind    only the table of gainer bounds, or only the one of non-regression bounds
  --place   only places with this in their name: LMR, "null move", update_all_stats, evaluate.h
  -v        with --place: the tests behind every row
  --json    every row, few or not, with the ids of its STC and LTC tests and of those that passed;
            "total" is true for the sums (any change at a place, all places, all of search)

A place is a step of search ("LMR", "null move", ...), or a file and function outside of it. The
kind of change is removal, added term, constant change and so on. Both come from describe.py.
Lines of search() and qsearch() above the first step comment have no step. They share a row with the
few places whose step is not known ("before step 1, or not known").

It counts patches, not tests: all tests of one author under one branch name (rebase and ltc
suffixes stripped, like ledger.py) with this kind of change that touch this place are one patch.
A name that was used again for other code is still one patch, and people do that a lot.
The kind is that of the whole patch, not of its lines at this place: a patch that adds a term in LMR
and only removes a line in null move is "mixed" or "added term" at both.

  tried      patches with a test at 10+0.1 or 60+0.6, 1 thread, failed and stopped ones too
             (a test stopped before its first game doesn't count)
  STC        of those, passed STC
  at LTC     have an LTC, finished or not. It does not say they passed STC: some go to LTC after a
             failed or stopped STC, some passed STC under another branch name (then the two names
             count as two patches). The last lines say how many
  LTC ok     passed LTC
  rate       LTC ok / tried, with its 95% interval (Wilson)
  LTC nElo   all LTC games of the row added up, +- is 95%. Mostly patches that passed STC get
             there, so it says what those are worth, not what an average try is worth
  last pass  start date of the last LTC that passed
  only here  patches that touch no other place

The four counts on the right are the same for the last 90 days of the cache. A patch that touches
several places counts at each of them (-v marks it), so don't add rows up. Under 8 patches there is
no rate, just "few". Other time controls and thread counts get their own line under the place.
Left out and counted at the end: tunes (over 10 lines of constant changes) and huge diffs (over 400
changed lines, over 30 files, or a file's patch cut at 20,000 characters, which can be under 400 lines).

Reads the local cache only. Run fishtest.py sync, removals_refresh.py --all and describe.py first.
If the cache or the index is missing, more than 20 tests of the window have no index record yet, or
--place matches nothing, it says so in one line and exits with 1. Same cache, same output: nothing
here looks at the clock.
"""
import argparse
import collections
import datetime as dt
import json
import math
import os
import re
import signal
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python3 -I leaves this folder out
sys.dont_write_bytecode = True  # no __pycache__ in the repo
import describe as ds  # noqa: E402
import fishtest  # noqa: E402
from removals_refresh import by_branch, day, diff_key, is_nonreg, load_diffs  # noqa: E402

FEW = 8
BEHIND = 20  # tests without an index record that are fine: what a sync brought in since describe.py ran
# rows of an older cache lack some fields
BLANK = {"id": "", "date": "", "user": "", "branch": "", "tc": "", "threads": 1, "bounds": None, "state": "", "games": 0}
ANY = "any change"
ALL, SEARCH = "ALL PLACES", "ALL OF search() AND qsearch()"
TITLES = {"gainer": "Gainer bounds", "nonreg": "Non-regression bounds"}
CLASSES = ("counted", "other controls", "no SPRT", "other bounds", "no games", "no diff", "no code", "tune", "huge diff")
COUNTS = ("tried", "passed_stc", "reached_ltc", "passed_ltc")

ap = argparse.ArgumentParser(description=__doc__, usage=argparse.SUPPRESS,
                             formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("since", nargs="?", metavar="SINCE", type=day)
ap.add_argument("--kind", choices=list(TITLES))
ap.add_argument("--place", metavar="NAME")
ap.add_argument("-v", action="store_true")
ap.add_argument("--json", action="store_true")
args = ap.parse_args()
if args.v and not args.place:
    ap.error("-v needs --place")
since = args.since or ""
signal.signal(signal.SIGPIPE, signal.SIG_DFL)  # places.py | head ends quietly


# name() and nelo() are ledger.py's, which can't be imported without running it
def name(branch):
    branch = branch.lower()
    for _ in range(4):
        branch = re.sub(r"[-_ /]?(v?v?ltc\d*|stc|reb(ased?)?\d*|pr)$", "", branch)
    return branch


def nelo(p):
    """nElo of a pentanomial and its 95% error."""
    n = sum(p)
    mean = sum(i / 4 * x for i, x in enumerate(p)) / n
    var = sum((i / 4 - mean) ** 2 * x for i, x in enumerate(p)) / n
    if var <= 0:
        return 0.0, 99.0
    return fishtest.NT * (mean - 0.5) / math.sqrt(2 * var), 1.96 * fishtest.NT / math.sqrt(2 * n)


def wilson(k, n, z=1.96):
    mid, half = k / n + z * z / 2 / n, z * math.sqrt(k / n * (1 - k / n) / n + z * z / 4 / n / n)
    return max(0.0, (mid - half) / (1 + z * z / n)), min(1.0, (mid + half) / (1 + z * z / n))


def in_search(w):
    return w[0] == "search.cpp" and w[1] in ("search", "qsearch")


def place(w):
    return ds.place(w) + (" / before step 1, or not known" if in_search(w) and not w[2] else "")


def is_ltc(r):
    return r["tc"] == "60+0.6"


def patches(tests):
    """Tests by patch: (author, branch name without suffixes) -> tests."""
    out = collections.defaultdict(list)
    for r in tests:
        out[r["user"], name(r["branch"])].append(r)
    return out


def count(tests):
    ps = patches(tests).values()
    return dict(zip(COUNTS, (len(ps), sum(any(not is_ltc(r) and r["state"] == "accepted" for r in p) for p in ps),
                             sum(any(map(is_ltc, p)) for p in ps),
                             sum(any(is_ltc(r) and r["state"] == "accepted" for r in p) for p in ps))))


def readable(r):
    try:
        return bool(r["id"] and dt.date.fromisoformat(r["date"]))
    except ValueError:
        return False


# ---- sort the tests into rows
try:
    runs = [BLANK | {k: v for k, v in (r or {}).items() if v is not None} for r in fishtest.load_cache()]
    # a record without one of these is no record
    index = {k: d for k, d in ds.load_index().items()
             if None not in (d.get("where"), d.get("action"), d.get("size"), d.get("coarse"))}
    diffs = load_diffs()
except (ValueError, KeyError, TypeError, AttributeError) as e:
    sys.exit(f"can't read the files in {os.path.dirname(fishtest.CACHE)}, one has a broken line: {e!r}")
unreadable = sum(not readable(r) for r in runs)
runs = sorted(filter(readable, runs), key=lambda r: (r["date"], r["id"]))
if not runs:
    sys.exit(f"no tests in {fishtest.CACHE}: run fishtest.py sync")
if not index and os.path.exists(ds.INDEX) and os.path.getsize(ds.INDEX):
    sys.exit(f"the index {ds.INDEX} was made by another version of describe.py: run describe.py, it rebuilds it")
if not index:
    sys.exit(f"no index in {ds.INDEX}: run removals_refresh.py --all, then describe.py")
until = runs[-1]["date"]
recent = max(since, str(dt.date.fromisoformat(until) - dt.timedelta(days=90)))
runs = [r for r in runs if r["date"] >= since]
# no record of the code this test ran, and not because GitHub lost it
behind = sum(diff_key(r) not in index and diffs.get(diff_key(r)) != {} for r in runs)
if behind > BEHIND:
    sys.exit(f"the index is behind the cache, {behind} of {len(runs)} tests have no record: "
             "run removals_refresh.py --all, then describe.py")

rows = collections.defaultdict(list)   # (kind of bounds, place, change) -> tests
other = collections.defaultdict(list)  # (kind of bounds, place) -> tests at other time controls or thread counts
seen = collections.Counter()           # every test of the window lands in exactly one class
spots = {}                             # test id -> its places
left_passed = by_name = steps = no_step = 0
for r in runs:
    rec = index.get(diff_key(r)) or index.get(f'{r["user"]}/{r["branch"]}')
    kind = "nonreg" if is_nonreg(r) else "gainer"
    if not r["bounds"]:
        seen["no SPRT"] += 1
    elif args.kind not in (None, kind):
        seen["other bounds"] += 1
    elif not r["games"]:
        seen["no games"] += 1
    elif not rec:
        seen["no diff"] += 1
    elif not rec["where"]:
        seen["no code"] += 1
    elif rec["coarse"] or (rec["action"] == "constant change" and rec["size"] > 10):  # as family.py has it
        seen["huge diff" if rec["coarse"] else "tune"] += 1
        left_passed += is_ltc(r) and r["state"] == "accepted"
    else:
        spots[r["id"]] = here = sorted(set(map(place, rec["where"])))
        by_name += by_branch(diffs, r)
        steps += sum(map(in_search, rec["where"]))
        no_step += sum(in_search(w) and not w[2] for w in rec["where"])
        standard = r["tc"] in ("10+0.1", "60+0.6") and r["threads"] == 1
        seen["counted" if standard else "other controls"] += 1
        for p in here + [ALL] + [SEARCH] * any(map(in_search, rec["where"])):
            if standard:
                rows[kind, p, rec["action"]].append(r)
                rows[kind, p, ANY].append(r)
            else:
                other[kind, p].append(r)

table = []
for (kind, p, change), tests in rows.items():
    c = count(tests)
    ltc = [r for r in tests if is_ltc(r)]
    penta = [sum(x) for x in zip(*(r["penta"] for r in ltc if len(r.get("penta") or []) == 5))]
    lo, hi = wilson(c["passed_ltc"], c["tried"])
    value, err = nelo(penta) if sum(penta) else (None, None)
    stc = [r for r in tests if not is_ltc(r)]
    table.append({"bounds": kind, "place": p, "change": change, "total": change == ANY or p in (ALL, SEARCH), **c,
                  "few": c["tried"] < FEW,
                  "rate": c["passed_ltc"] / c["tried"], "rate_low": lo, "rate_high": hi,
                  "ltc_nelo": value, "ltc_nelo_err": err, "ltc_games": 2 * sum(penta),
                  "last_ltc_pass": max((r["date"] for r in ltc if r["state"] == "accepted"), default=None),
                  "authors": len({r["user"] for r in tests}),
                  "only_here": sum(all(len(spots[r["id"]]) == 1 for r in t) for t in patches(tests).values()),
                  "last_90_days": count([r for r in tests if r["date"] >= recent]),
                  "stc_tests": [r["id"] for r in stc], "ltc_tests": [r["id"] for r in ltc],
                  "stc_passes": [r["id"] for r in stc if r["state"] == "accepted"],
                  "ltc_passes": [r["id"] for r in ltc if r["state"] == "accepted"]})
if args.place:
    table = [t for t in table if args.place.lower() in t["place"].lower() and t["place"] not in (ALL, SEARCH)]
    if not table and not any(args.place.lower() in p.lower() and p not in (ALL, SEARCH) for _, p in other):
        sys.exit(f"no test counted at a place with {args.place!r} in its name{f' since {since}' if since else ''}")
tried = {(t["bounds"], t["place"]): t["tried"] for t in table if t["change"] == ANY}
# totals first, then the places with the most patches; inside a place its total, then the kinds of change
table.sort(key=lambda t: (t["bounds"], t["place"] != ALL, t["place"] != SEARCH, -tried[t["bounds"], t["place"]],
                          t["place"], t["change"] != ANY, -t["tried"], t["change"]))


def controls(kind, p):
    """Patches passed and tried per other time control and thread count, the usual ones first."""
    by_tc = collections.defaultdict(list)
    for r in other[kind, p]:
        by_tc[f'{r["tc"]} {r["threads"]}th'].append(r)
    out = [(tc, sum(any(r["state"] == "accepted" for r in t) for t in patches(rs).values()), len(patches(rs)))
           for tc, rs in by_tc.items()]
    return sorted(out, key=lambda x: (-x[2], x[0]))


# ---- what the rows can't see
at_ltc = [t for (_, p, change), rs in rows.items() if p == ALL and change == ANY
          for t in patches(rs).values() if any(map(is_ltc, t))]
no_pass = sum(not any(r["state"] == "accepted" and not is_ltc(r) for r in t) for t in at_ltc)
footer = [
    f"{len(runs)} finished tests started {min((r['date'] for r in runs), default='-')} to {until}; running ones are not in it",
    f"  counted above: {seen['counted']} at 10+0.1 and 60+0.6 with 1 thread, {seen['other controls']} at other controls",
    f"  without a diff, so in no row: {seen['no diff']}",
    f"  no index record yet: {behind} (removals_refresh.py --all, then describe.py)",
    f"  left out: {seen['tune']} tunes and {seen['huge diff']} huge diffs ({left_passed} of them passed LTC), "
    f"{seen['no SPRT']} without SPRT bounds, {seen['no games']} stopped before the first game, "
    f"{seen['no code']} that change no C++ line, {unreadable} without an id or a date"
    + (f", {seen['other bounds']} with the other bounds" if args.kind else ""),
    f"  at LTC: {no_pass} of the {len(at_ltc)} patches with an LTC have no STC pass under their branch name in this window "
    "with this kind of bounds",
    f"  {no_step} of {steps} places in search() and qsearch() ({100 * no_step / max(steps, 1):.0f}%) are above the first "
    "step comment, or their step is not known",
    f"  {by_name} of the counted tests go by the last commit of their branch, their own diff is not there (marked ~ "
    "by -v): may be other code",
    "A patch that touches several places counts at each, and its kind of change is that of the whole patch, not of "
    "its lines there.",
    "Many attempts at a place say where people look, not where gains are.",
]

if args.json:
    json.dump({"schema": 1, "since": since, "until": until, "last_90_days_since": recent, "rows": table,
               "other_controls": [{"bounds": k, "place": p, "tests": [r["id"] for r in rs],
                                   "controls": [dict(zip(("control", "passed", "tried"), x)) for x in controls(k, p)]}
                                  for (k, p), rs in sorted(other.items())
                                  if not args.place or args.place.lower() in p.lower() and p not in (ALL, SEARCH)],
               "counts": {"tests": len(runs), "no_index_record_yet": behind, "by_branch_name": by_name,
                          "left_out_that_passed_ltc": left_passed, "patches_at_ltc": len(at_ltc),
                          "patches_at_ltc_without_stc_pass": no_pass, "search_places": steps,
                          "search_places_without_step": no_step, "without_id_or_date": unreadable,
                          **{k.replace(" ", "_"): seen[k] for k in CLASSES}},
               "footer": footer}, sys.stdout, indent=1)
    sys.exit()


# ---- print
def other_line(kind, p):
    cs = controls(kind, p)
    return ("other controls, passed of tried: " + ", ".join(f"{tc} {k} of {n}" for tc, k, n in cs[:5])
            + (f", and {len(cs) - 5} more" if len(cs) > 5 else ""))


def show_tests(tests):
    for t in sorted(patches(tests).values(), key=lambda t: max(r["date"] for r in t), reverse=True):
        for r in sorted(t, key=lambda r: (r["date"], r["id"])):
            result = {"accepted": "passed", "rejected": "failed"}.get(r["state"], "stopped")
            more = len(spots[r["id"]]) - 1
            print(f'      {r["date"]} {"LTC" if is_ltc(r) else "STC"} {result:7} {r["games"]:>7} games '
                  f'{fishtest.elo_text(r):12} {r["id"]} {"~" if by_branch(diffs, r) else " "}'
                  f'{r["user"]}/{r["branch"]}{f"  (+{more} more places)" if more else ""}')


def line(label, t):
    text = f'{label[:56]:56} {t["tried"]:5} {t["passed_stc"]:4} {t["reached_ltc"]:6} {t["passed_ltc"]:6}  '
    if t["few"]:
        return text + "few"
    value = f'{t["ltc_nelo"]:+5.2f} +- {t["ltc_nelo_err"]:.2f}' if t["ltc_nelo"] is not None else "-"
    return text + (f'{100 * t["rate"]:4.1f}% ({100 * t["rate_low"]:4.1f} to {100 * t["rate_high"]:4.1f})  {value:14} '
                   f'{t["last_ltc_pass"] or "-":10} {t["authors"]:7} {t["only_here"]:9}  |'
                   + "".join(f'{t["last_90_days"][c]:{w}}' for c, w in zip(COUNTS, (6, 5, 7, 7))))


for kind, title in TITLES.items():
    mine = [t for t in table if t["bounds"] == kind]
    rest = sorted(p for k, p in other if k == kind and p not in (ALL, SEARCH) and (k, p) not in tried
                  and (args.place or "").lower() in p.lower())
    if not mine and not rest:
        continue
    print(f"{title}, patches per place and kind of change{f', since {since}' if since else ''} "
          f"(right: the last 90 days, since {recent})")
    print(f'{"":56} {"tried":>5} {"STC":>4} {"at LTC":>6} {"LTC ok":>6}  {"rate (95%)":20}  {"LTC nElo":14} {"last pass":10} '
          f'{"authors":>7} {"only here":>9}  |{"tried":>6}{"STC":>5}{"at LTC":>7}{"LTC ok":>7}')
    small = 0
    for t in mine:
        total = t["change"] == ANY
        if t["few"] and total and not args.place:
            small += 1
        if tried[kind, t["place"]] < FEW and not args.place:
            continue
        print(line(t["place"] if total else "  " + t["change"], t))
        if total and other[kind, t["place"]]:
            print("    " + other_line(kind, t["place"]))
        if args.v and not total:
            show_tests(rows[kind, t["place"], t["change"]])
    if args.place:
        for p in rest:
            print(f"{p}: only {other_line(kind, p)}")
    else:
        print(f"few: {small} more places with under {FEW} patches, and {len(rest)} with other controls only "
              "(--place NAME or --json shows them)")
    print()
if not table:
    print(f"no test at 10+0.1 or 60+0.6 with 1 thread{' at a place like that' if args.place else ''}\n")
print("\n".join(footer))
