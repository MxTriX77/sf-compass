#!/usr/bin/env python3
"""Draw a blind sample of small finished patches from the local Fishtest cache.

  sample.py LEAVE_OUT KEYDIR CASESDIR

Writes CASESDIR/001/{base,patch.diff} and so on, and KEYDIR/key.jsonl with the labels, halves, test ids
and Fishtest nElo. Both folders must be new or empty. Don't look at the key until every case has its
readings.

A case doesn't say how its test ended, but its base can give it away: passes (good, free) are drawn from
bases since 2025-09-15, everything else only since 2026-06-01. So a base from before June 2026 is a pass.
Whoever reads the cases must not look up the date of a base. If you can't be sure of that, set WIDE = {}
below: one window for all, but fewer passes.

LEAVE_OUT: tests that must not be in the sample, say the ones a tool was tuned on. JSON lines, each
with "tests": [{"id": "..."}]. A patch with the same changed lines is left out too. Tests in an optional
"related" list stay in, marked fitted_related in the key. /dev/null for none.

A patch = one author's tests under one branch name (rebase and ltc suffixes stripped) with the same
changed lines as the first STC test (by day, then by when it finished). Labels:
  gainers     good (passed both), bad-stc (no STC passed), bad-ltc (STC passed, LTC didn't)
  simplifiers free (passed both), costly-stc, costly-ltc

What counts: tests that ended with a pass or a fail, 1 thread, 10+0.1 with bounds [0, 2] or [-1.75, 0.25],
60+0.6 with [0.5, 2.5] or [-1.75, 0.25]. A patch is dropped if
- it has no such STC, an STC pass without an LTC, an LTC without an STC pass, or both kinds of bounds
- one of the branch's tests has no diff, or only one found by the branch name
- the branch also had a tuning run
- it touches anything but search.cpp, movepick.cpp and history.h, changes more than 12 lines, or is a
  constant change of more than 10
- describe.py doesn't know it, has only a coarse record, or can't name the step of a place in search()
  or qsearch()
- its base is not a commit of official/master or is too old (see above), or the diff doesn't apply to it
- another branch has the same changed lines: the earliest stays, none if they ended differently

Same cache, same seed, same sample. Run fishtest.py sync and describe.py first. No network.
"""
import collections
import json
import math
import os
import random
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))) + "/fishtest")
sys.dont_write_bytecode = True  # no __pycache__ in the repo
import fishtest  # noqa: E402
from removals_refresh import by_branch, changed_lines, diff_of, load_diffs  # noqa: E402

SEED = "20261229"
SINCE = "2026-06-01"  # day of the base commit
WIDE = {"good": "2025-09-15", "free": "2025-09-15"}  # too few of these, so they start earlier
MAX_LINES = 12
FILES = {"src/search.cpp", "src/movepick.cpp", "src/history.h"}
STRATA = {  # stratum -> [(label, cases, of these for the referee)]; the referee takes search.cpp only
    "gainer-good": [("good", 40, 20)],
    "gainer-bad": [("bad-stc", 20, 10), ("bad-ltc", 20, 10)],
    "removal-free": [("free", 40, 20)],
    "removal-costly": [("costly-stc", 20, 10), ("costly-ltc", 20, 10)],
}
SLOTS = {  # (tc, bounds) -> (kind, length)
    ("10+0.1", (0.0, 2.0)): ("gain", "stc"), ("60+0.6", (0.5, 2.5)): ("gain", "ltc"),
    ("10+0.1", (-1.75, 0.25)): ("nonreg", "stc"), ("60+0.6", (-1.75, 0.25)): ("nonreg", "ltc"),
}
REPO = os.path.expanduser(os.environ.get("SF_REPO", "~/Stockfish"))


def name(branch):  # same as in ledger.py
    branch = branch.lower()
    for _ in range(4):
        branch = re.sub(r"[-_ /]?(v?v?ltc\d*|stc|reb(ased?)?\d*|pr)$", "", branch)
    return branch


def slot(r):
    if r.get("threads") != 1 or not r.get("bounds"):
        return None
    return SLOTS.get((r["tc"], tuple(r["bounds"])))


def sizes(tests):
    """nElo, Elo and games of some tests added up."""
    p = [sum(r["penta"][i] for r in tests if r.get("penta")) for i in range(5)]
    n = sum(p)
    if not n:
        return None, None, 0
    mean = sum(i / 4 * x for i, x in enumerate(p)) / n
    var = sum((i / 4 - mean) ** 2 * x for i, x in enumerate(p)) / n
    nelo = fishtest.NT * (mean - 0.5) / math.sqrt(2 * var) if var > 0 else 0.0
    mean = min(max(mean, 1e-6), 1 - 1e-6)
    return round(nelo, 2), round(-400 * math.log10(1 / mean - 1), 2), 2 * n


def code(diffs, r):
    """The changed lines of a test's diff, or None if they are not known for sure."""
    files = diff_of(diffs, r)
    if not files or by_branch(diffs, r):
        return None
    return tuple(f"{fn} {l[0]}{' '.join(l[1:].split())}" for fn, patch in sorted(files.items())
                 if not re.search(r"\.(md|ya?ml|txt|json|epd|pgn|nnue)$", fn) for l in changed_lines(patch)) or None


def patch_text(files):
    """A patch git can apply, from the hunks GitHub gave."""
    return "".join(f"diff --git a/{fn} b/{fn}\n--- a/{fn}\n+++ b/{fn}\n{p.rstrip(chr(10))}\n"
                   for fn, p in sorted(files.items()) if p)


def applies(base, patch):
    with tempfile.TemporaryDirectory() as tmp:
        os.mkdir(tmp + "/src")
        for fn in re.findall(r"^diff --git a/(\S+)", patch, re.M):
            p = subprocess.run(["git", "-C", REPO, "show", f"{base}:{fn}"], capture_output=True)
            if p.returncode:
                return False
            with open(f"{tmp}/{fn}", "wb") as f:
                f.write(p.stdout)
        return not subprocess.run(["git", "apply", "--check", "-"], cwd=tmp, input=patch.encode(),
                                  capture_output=True).returncode


def label_of(kind, stc, ltc):
    stc_passed = any(r["state"] == "accepted" for r in stc)
    ltc_passed = any(r["state"] == "accepted" for r in ltc)
    if stc_passed and ltc_passed:
        return "good" if kind == "gain" else "free"
    bad = "bad" if kind == "gain" else "costly"
    if not stc_passed and not ltc:
        return bad + "-stc"
    if stc_passed and ltc:
        return bad + "-ltc"
    return None  # STC pass that never got an LTC, or an LTC without an STC pass


def small(rec, base_day, label):
    """Is it a small search patch of known place on a recent enough base?"""
    return (set(rec["files"]) <= FILES and rec["size"] <= MAX_LINES and not rec["coarse"]
            and not (rec["action"] == "constant change" and rec["size"] > 10)  # family.py's rule for tunes
            and all(step for _, fn, step in rec["where"] if fn in ("search", "qsearch"))
            and base_day is not None and base_day >= WIDE.get(label, SINCE))


def load(what, f, *args):
    """f(*args), or one line and out if the file is missing, cut off or something else."""
    try:
        out = f(*args)
    except OSError as e:
        sys.exit(f"{what}: can't read it, {e.strerror}; nothing written")
    except (ValueError, KeyError, TypeError, AttributeError):
        sys.exit(f"{what}: cut off or not what it should be; nothing written")
    return out


def whole(path):
    """Is the last line complete? load_diffs() goes on without a cut-off one, but that would change the draw."""
    last = b""
    with open(path, "rb") as f:
        for last in f:
            pass
    if not last.endswith(b"\n"):
        raise ValueError
    json.loads(last)


def load_leave_out(path):
    """The test ids to leave out, and the related ones."""
    with open(path) as f:
        rows = [json.loads(l) for l in f if l.strip()]
    return {t["id"] for row in rows for t in row["tests"]}, {t["id"] for row in rows for t in row.get("related") or []}


def load_index(path):
    with open(path) as f:
        return {i: rec for rec in map(json.loads, f) for i in rec["ids"]}


def load_master():
    """commit -> day"""
    p = subprocess.run(["git", "-C", REPO, "log", "official/master", "--since=2025-08-01", "--format=%H %cs"],
                       capture_output=True, text=True)
    if p.returncode or not p.stdout:
        sys.exit(f"{REPO}: no Stockfish repository with a recent official/master (SF_REPO); nothing written")
    return dict(l.split() for l in p.stdout.splitlines())


def eligible(runs, index, master, diffs):
    """Every labelled patch that fits, sorted by the id of its first STC test."""
    families, tuned = collections.defaultdict(list), set()
    for r in runs:
        if r["state"] == "spsa":
            tuned.add((r["user"], name(r["branch"])))
        if slot(r) and r["state"] in ("accepted", "rejected") and not r.get("active"):
            families[r["user"], name(r["branch"])].append(r)
    same_code = collections.defaultdict(list)
    for (user, family), tests in families.items():
        tests.sort(key=lambda r: (r["date"], r.get("done", ""), r["id"]))
        first = next((r for r in tests if slot(r)[1] == "stc"), None)
        codes = {r["id"]: code(diffs, r) for r in tests}
        if first is None or None in codes.values() or (user, family) in tuned:
            continue
        mine = [r for r in tests if codes[r["id"]] == codes[first["id"]]]
        if len({slot(r)[0] for r in mine}) > 1:
            continue
        kind = slot(first)[0]
        stc, ltc = ([r for r in mine if slot(r)[1] == length] for length in ("stc", "ltc"))
        label, rec = label_of(kind, stc, ltc), index.get(first["id"])
        if not label or not rec or not small(rec, master.get(first["base"]), label):
            continue
        patch = patch_text(diff_of(diffs, first))
        if not applies(first["base"], patch):
            continue
        p = {"user": user, "family": family, "kind": kind, "label": label, "test": first["id"],
             "base": first["base"], "base_date": master[first["base"]],
             "stc_ids": [r["id"] for r in stc], "ltc_ids": [r["id"] for r in ltc]}
        p["stc_nelo"], p["stc_elo"], p["stc_games"] = sizes(stc)
        p["ltc_nelo"], p["ltc_elo"], p["ltc_games"] = sizes(ltc)
        p.update(files=sorted(rec["files"]), size=rec["size"], action=rec["action"], where=rec["where"],
                 search_only=set(rec["files"]) == {"src/search.cpp"}, sig=list(codes[first["id"]]), patch=patch)
        same_code[codes[first["id"]]].append(p)
    # The same lines under two names: keep the earliest, or none if they ended differently.
    return sorted((min(same, key=lambda p: p["test"]) for same in same_code.values()
                   if len({p["label"] for p in same}) == 1), key=lambda p: p["test"])


def fill(want, have):
    """Where one kind of a stratum is short, take all of it and more of the other."""
    want = list(want)
    if len(want) == 2:
        for a, b in ((0, 1), (1, 0)):
            if have[a] < want[a]:
                want[a], want[b] = have[a], want[b] + want[a] - have[a]
    return want


def draw(pool):
    sample = []
    for stratum, parts in STRATA.items():
        labels = [label for label, _, _ in parts]
        order = [p for p in pool if p["label"] in labels]
        random.Random(f"{SEED}:p2-{stratum}").shuffle(order)
        by = [[p for p in order if p["label"] == label] for label in labels]
        want = fill([n for _, n, _ in parts], [len(b) for b in by])
        got = [b[:n] for b, n in zip(by, want)]
        referee = fill([n for _, _, n in parts], [sum(p["search_only"] for p in g) for g in got])
        for label, cases, n, all_of_it in zip(labels, got, referee, by):
            for i, p in enumerate(cases):
                p.update(stratum=stratum, half="confirm" if i % 2 else "explore", referee=p["search_only"] and n > 0)
                n -= p["referee"]
            sample += cases
            print(f"{stratum:15} {label:11} eligible {len(all_of_it):4}  drawn {len(cases):3}  "
                  f"for the referee {sum(p['referee'] for p in cases):3}")
    sample.sort(key=lambda p: p["test"])
    random.Random(f"{SEED}:p2-numbers").shuffle(sample)
    return sample


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    leave_out, keydir, casesdir = sys.argv[1:]
    for folder in (keydir, casesdir):
        if os.path.exists(folder) and (not os.path.isdir(folder) or os.listdir(folder)):
            sys.exit(f"{folder}: is there and not an empty folder; nothing written")
    lab = os.path.dirname(fishtest.CACHE)
    out_ids, related = load(leave_out, load_leave_out, leave_out)
    for path in (fishtest.CACHE, lab + "/diffs.jsonl", lab + "/describe.jsonl"):
        load(path, whole, path)
    runs, diffs = load(fishtest.CACHE, fishtest.load_cache), load(lab + "/diffs.jsonl", load_diffs)
    index = load(lab + "/describe.jsonl", load_index, lab + "/describe.jsonl")
    out_code = {code(diffs, r) for r in runs if r["id"] in out_ids} - {None}
    pool = eligible(runs, index, load_master(), diffs)
    for p in pool:
        p["fitted_related"] = bool(related & {*p["stc_ids"], *p["ltc_ids"]})
    left = [p for p in pool if not out_ids & {*p["stc_ids"], *p["ltc_ids"]} and tuple(p["sig"]) not in out_code]
    print(f"eligible patches {len(pool)}, left out by {leave_out}: {len(pool) - len(left)}")
    if not left:
        sys.exit("no patch to draw from; nothing written")
    sample = draw(left)
    os.makedirs(keydir, exist_ok=True)
    with open(keydir + "/key.jsonl", "w") as key:
        for n, p in enumerate(sample, 1):
            p["case"] = f"{n:03d}"
            folder = f"{casesdir}/{p['case']}"
            os.makedirs(folder, exist_ok=True)
            with open(folder + "/base", "w") as f:
                f.write(p["base"] + "\n")
            with open(folder + "/patch.diff", "w") as f:
                f.write(p.pop("patch"))
            key.write(json.dumps(p) + "\n")
    print(f"{len(sample)} cases in {casesdir}, key in {keydir}/key.jsonl")
