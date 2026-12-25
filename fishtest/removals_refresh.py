#!/usr/bin/env python3
"""Fetch the diffs of cached Fishtest tests, so removals.py and family.py can search the code itself.

  removals_refresh.py [SINCE]     non-regression tests since SINCE (YYYY-MM-DD, default: the whole cache)

Run fishtest.py sync first. Needs the GitHub CLI logged in (gh auth login): one read-only request
per diff, 5000 an hour allowed. Diffs land in $SF_LAB/fishtest/diffs.jsonl and are fetched once.

A test is looked up by its commit ids. Tests cached without them fall back to the last commit of
their branch, which only works while the branch exists and shows only that one commit.
"""
import concurrent.futures as cf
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


def diff_key(r):
    if r.get("base") and r.get("new"):
        return f'{r["base"][:12]}...{r["new"][:12]}'
    return f'{r["user"]}/{r["branch"]}'


def load_diffs():
    """key -> {file name: patch}; a diff GitHub no longer has is an empty dict."""
    if not os.path.exists(DIFFS):
        return {}
    with open(DIFFS) as f:
        return {d["key"]: d.get("files", {}) for d in map(json.loads, f)}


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
    p = subprocess.run(["gh", "api", url, "--jq", '[.files[]? | {(.filename): (.patch // "")}] | add // {}'],
                       capture_output=True, text=True)
    if p.returncode:
        err = (p.stderr or p.stdout).strip()
        # deleted branch, rewritten history, or two commits with nothing in common: this one will never come
        gone = re.search(r"HTTP (404|409|422)|No common ancestor", err)
        return {"key": diff_key(r), "err" if gone else "stop": err[:100]}
    return {"key": diff_key(r), "files": {f: patch[:20000] for f, patch in json.loads(p.stdout).items()}}


def fetch_diffs(runs):
    """Fetch what is not cached yet for these tests and return all cached diffs."""
    diffs = load_diffs()
    # Fishtest names and GitHub names can differ; any test of the same user with a repository tells.
    repos = {r["user"]: r["repo"].split("github.com/")[1].strip("/")
             for r in fishtest.load_cache() if "github.com/" in r.get("repo", "")}
    todo = {diff_key(r): r for r in runs if diff_key(r) not in diffs and not diff_of(diffs, r)}
    if not todo:
        return diffs
    print(f"fetching {len(todo)} diffs from GitHub ...", file=sys.stderr)
    os.makedirs(os.path.dirname(DIFFS), exist_ok=True)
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
    if len(sys.argv) > 2 or sys.argv[1:2] in (["-h"], ["--help"]):
        sys.exit(__doc__)
    since = sys.argv[1] if len(sys.argv) == 2 else ""
    runs = [r for r in fishtest.load_cache() if is_nonreg(r) and r["date"] >= since]
    diffs = fetch_diffs(sorted(runs, key=lambda r: r["date"], reverse=True))
    patches = {diff_key(r): r for r in runs}
    have = sum(bool(diff_of(diffs, r)) for r in patches.values())
    gone = sum(diffs.get(k) == {} and not diff_of(diffs, r) for k, r in patches.items())
    print(f"non-regression patches: {len(patches)}, with a diff: {have}, not found on GitHub: {gone}, "
          f"not fetched yet: {len(patches) - have - gone}")
