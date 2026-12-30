#!/usr/bin/env python3
"""Fetch the diffs of cached Fishtest tests, so removals.py and family.py can search the code itself.

  removals_refresh.py [--all] [SINCE]     non-regression tests since SINCE (YYYY-MM-DD, default: the whole cache)
                                          --all: every test, what describe.py and places.py want

Run fishtest.py sync first. Needs the GitHub CLI logged in (gh auth login): one read-only request
per diff, 5000 an hour allowed (when it stops there, run it again later). Diffs land in
$SF_LAB/fishtest/diffs.jsonl and are fetched once.

A test is looked up by its commit ids. Tests cached without them fall back to the last commit of
their branch, which only works while the branch exists and shows only that one commit. That is often
not what the test ran, so once a sync --pages N has brought the commit ids such a test is fetched
again: removals_refresh.py --all, then describe.py, repairs an old cache.

Exits with 1 if anything is left to fetch: the rate limit, no login, no network. Run it again then.
"""
import concurrent.futures as cf
import datetime as dt
import json
import os
import re
import subprocess
import sys
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python3 -I leaves this folder out
sys.dont_write_bytecode = True  # no __pycache__ in the repo
import fishtest  # noqa: E402

DIFFS = os.path.dirname(fishtest.CACHE) + "/diffs.jsonl"


def day(text):
    """A date from the command line, checked."""
    try:
        return str(dt.date.fromisoformat(text))
    except ValueError:
        sys.exit(f"{text} is not a date, it should be YYYY-MM-DD")


def diff_key(r):
    if r.get("base") and r.get("new"):
        return f'{r["base"][:12]}...{r["new"][:12]}'
    return f'{r["user"]}/{r["branch"]}'


def load_diffs():
    """key -> {file name: patch}; a diff GitHub no longer has is an empty dict."""
    if not os.path.exists(DIFFS):
        return {}
    diffs = {}
    with open(DIFFS, errors="replace") as f:
        for n, line in enumerate(f, 1):
            try:
                d = json.loads(line)
                diffs[d["key"]] = d.get("files", {})
            except (ValueError, KeyError, TypeError):
                if next(f, None) is not None:
                    sys.exit(f"{DIFFS}: line {n} is broken. Delete that line, then run removals_refresh.py --all")
                print(f"{DIFFS}: the last line is cut off, going on without it", file=sys.stderr)
    return diffs


def mend_diffs():
    """Take a cut-off last line out of the file, or what is appended next would end up behind it."""
    if not os.path.exists(DIFFS):
        return
    with open(DIFFS, "rb+") as f:
        start = end = 0
        line = b"\n"
        for line in f:
            start, end = end, end + len(line)
        try:
            json.loads(line)["key"]
        except (ValueError, KeyError, TypeError):
            f.truncate(start)
        else:
            if not line.endswith(b"\n"):
                f.seek(end)
                f.write(b"\n")


def diff_of(diffs, r):
    """The diff of a test as {file name: patch}, {} if there is none.

    Diffs fetched for tests of an older cache are filed under user/branch (the branch's last commit).
    """
    return diffs.get(diff_key(r)) or diffs.get(f'{r["user"]}/{r["branch"]}') or {}


def by_branch(diffs, r):
    """True if diff_of() had to go by the branch name: the code may be a later commit of a reused branch."""
    return not diffs.get(diff_key(r)) and bool(diff_of(diffs, r)) and diff_key(r) != f'{r["user"]}/{r["branch"]}'


def source(files):
    """The patches of a diff without docs, CI files and data: a regex on code should not read those."""
    return [p for f, p in files.items() if not re.search(r"\.(md|ya?ml|txt|json|epd|pgn|nnue)$", f)]


def changed_lines(patch):
    """The +/- lines of a patch, without blank and comment-only ones."""
    return [l for l in patch.split("\n")
            if l[:1] in ("+", "-") and l[1:].strip() and not re.match(r"[-+]\s*(//|\*|/\*)", l)]


def fetch_one(r, repos):
    repo = repos.get(r["user"], r["user"] + "/Stockfish")
    if "github.com/" in r.get("repo", ""):
        repo = r["repo"].split("github.com/")[1].strip("/")
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
        return {"key": diff_key(r), "err": "no GitHub repository"}
    if r.get("base") and r.get("new"):
        url = f'repos/{repo}/compare/{r["base"]}...{r["new"]}'
    else:
        url = f"repos/{repo}/commits/{urllib.parse.quote(r['branch'], safe='^~')}"
    try:
        p = subprocess.run(["gh", "api", url, "--jq", '[.files[]? | {(.filename): (.patch // "")}] | add // {}'],
                           capture_output=True, text=True)
    except OSError as e:
        return {"key": diff_key(r), "stop": f"can't run gh: {e}"}
    if p.returncode:
        err = (p.stderr or p.stdout).strip()
        # deleted branch, rewritten history, or two commits with nothing in common: this one will never come
        gone = re.search(r"HTTP (404|409|422)|No common ancestor", err)
        return {"key": diff_key(r), "err" if gone else "stop": err[:100]}
    try:
        return {"key": diff_key(r), "files": {f: patch[:20000] for f, patch in json.loads(p.stdout).items()}}
    except (ValueError, AttributeError):
        return {"key": diff_key(r), "stop": f"gh gave no JSON but {p.stdout[:80]!r}"}


def fetch_diffs(runs):
    """Fetch what is not cached yet for these tests and return all cached diffs."""
    diffs = load_diffs()
    # Fishtest names and GitHub names can differ; any test of the same user with a repository tells.
    repos = {r["user"]: r["repo"].split("github.com/")[1].strip("/")
             for r in fishtest.load_cache() if "github.com/" in r.get("repo", "")}
    # a diff filed under the branch name doesn't count as known: 15 of 40 were not the code the test ran
    todo = {diff_key(r): r for r in runs if diff_key(r) not in diffs}
    if not todo:
        return diffs
    print(f"fetching {len(todo)} diffs from GitHub ...", file=sys.stderr)
    os.makedirs(os.path.dirname(DIFFS), exist_ok=True)
    mend_diffs()
    with open(DIFFS, "a") as f, cf.ThreadPoolExecutor(4) as pool:
        for d in pool.map(lambda r: fetch_one(r, repos), todo.values()):
            if "stop" in d:  # not logged in, rate limit, network: try again later
                pool.shutdown(wait=False, cancel_futures=True)
                print(f"stopped fetching: {d['stop']}", file=sys.stderr)
                break
            f.write(json.dumps(d) + "\n")
            diffs[d["key"]] = d.get("files", {})
    return diffs


def is_nonreg(r):
    return bool(r["bounds"]) and r["bounds"][0] is not None and r["bounds"][0] < 0


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--all"]
    if len(args) > 1 or args[:1] in (["-h"], ["--help"]):
        sys.exit(__doc__)
    since, every = day(args[0]) if args else "", "--all" in sys.argv
    cache = fishtest.load_cache()
    if not cache:
        sys.exit(f"no tests in {fishtest.CACHE}: run fishtest.py sync")
    runs = [r for r in cache if (every or is_nonreg(r)) and r["date"] >= since]
    diffs = fetch_diffs(sorted(runs, key=lambda r: r["date"], reverse=True))
    patches = {diff_key(r): r for r in runs}
    have = sum(bool(diffs.get(k)) for k in patches)
    left = sum(k not in diffs for k in patches)
    print(f"{'' if every else 'non-regression '}patches: {len(patches)}, with a diff: {have}, "
          f"not found on GitHub: {len(patches) - have - left}, not fetched yet: {left}")
    if left:
        sys.exit(f"stopped early, {left} diffs left to fetch: run it again later")
