#!/usr/bin/env python3
"""Read-only helper for Fishtest's public API (tests.stockfishchess.org).

  fishtest.py sync [--pages N]   cache finished tests locally
                                 (no flag: what finished since the last sync; --pages N: the last
                                 N pages of 50, to reach further back or to fill a hole)
  fishtest.py search REGEX       search cached tests by branch name and description
  fishtest.py run ID             status of one test (yours or anyone's)

Without a login Fishtest only shows the last 30 days. For older tests make a read token on your
Fishtest user page and put it in FISHTEST_TOKEN. Sync at least once a month and you never have a hole.

Cache: $SF_LAB/fishtest/runs.jsonl (SF_LAB defaults to ~/sf-lab). The other scripts here read it.
"""
import datetime as dt
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.request

API = "https://tests.stockfishchess.org/api"
CACHE = os.path.expanduser(os.environ.get("SF_LAB", "~/sf-lab")) + "/fishtest/runs.jsonl"
TOKEN = os.environ.get("FISHTEST_TOKEN", "")
OPEN_DAYS = 30  # how far back Fishtest answers without a login
NT = 800 / math.log(10)  # nElo per unit t-value


def get(path):
    req = urllib.request.Request(API + path, headers={"User-Agent": "sf-compass"})
    if TOKEN:
        req.add_unredirected_header("Authorization", f"Bearer {TOKEN}")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        if e.code == 401:
            e.msg += " (Fishtest wants a login for tests older than 30 days, see FISHTEST_TOKEN in fishtest.py)"
        raise


def slim(run):
    a, res = run["args"], run.get("results") or {}
    sprt = a.get("sprt") or {}
    return {
        "id": str(run["_id"]),
        "date": str(run.get("start_time", ""))[:10],
        "done": str(run.get("last_updated", ""))[:16],
        "user": a.get("username", ""),
        "branch": a.get("new_tag", ""),
        "msg": a.get("msg_new", ""),
        "info": a.get("info", ""),
        "tc": a.get("tc", ""),
        "threads": a.get("threads", 1),
        "bounds": [sprt.get("elo0"), sprt.get("elo1")] if sprt else None,
        "state": sprt.get("state") or ("spsa" if a.get("spsa") else ""),
        # not total_games: that one also counts games handed out but never played
        "games": sum(res.get(k, 0) for k in ("wins", "losses", "draws")),
        "green": bool(run.get("is_green")),
        "penta": res.get("pentanomial"),
        "base": a.get("resolved_base", ""),
        "new": a.get("resolved_new", ""),
        "repo": a.get("tests_repo", ""),
    }


def load_cache():
    if not os.path.exists(CACHE):
        return []
    with open(CACHE) as f:
        return [json.loads(line) for line in f]


def save_cache(runs):
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    with open(CACHE + ".tmp", "w") as f:
        f.writelines(json.dumps(r) + "\n" for r in runs)
    os.replace(CACHE + ".tmp", CACHE)


def stamp(text):
    """Unix time of a "YYYY-MM-DD[ HH:MM]" UTC string."""
    return dt.datetime.fromisoformat(text).replace(tzinfo=dt.timezone.utc).timestamp()


def sync(pages):
    """No `pages`: everything that finished since the newest cached test. Else the last `pages` pages."""
    runs = {r["id"]: r for r in load_cache()}
    before = len(runs)
    newest = max((r.get("done") or r["date"] for r in runs.values()), default="")
    feed = pages is None and bool(newest or not TOKEN)
    query = ""
    if feed:
        start = stamp(newest) - 7200 if newest else 0  # two hours of overlap
        if not TOKEN:
            start = max(start, time.time() - OPEN_DAYS * 86400 + 3600)
        query = f"&timestamp={start:.0f}"
    got, error, page = [], None, 0
    while feed or page < (pages or 200):
        page += 1
        try:
            batch = [slim(r) for r in get(f"/finished_runs?page={page}{query}").values()]
        except (OSError, KeyboardInterrupt) as e:
            error = f"stopped at page {page}: {e or 'interrupted'}"
            break
        got += batch
        if len(batch) < 50:
            break
        time.sleep(1)  # shared community server: stay polite
    # Pages come newest first, so half a refresh would hide a hole from the next one: drop it.
    if error and (feed or not got):
        sys.exit(f"{error}\nnothing saved")
    runs.update((r["id"], r) for r in got)
    if newest and got:
        oldest = min(got, key=lambda r: r["done"])
        if (start if feed else stamp(oldest["done"])) > stamp(newest):
            runs[oldest["id"]]["hole_since"] = newest
            print(f"tests that finished between {newest} and {oldest['done']} are missing: sync --pages N with a token")
    save_cache(runs.values())
    print(f"added {len(runs) - before} tests; cache has {len(runs)}")
    if error:
        sys.exit(error)


def elo_text(r):
    """Elo with its 95% error, or a rough "~" value worked back from the SPRT result, or ""."""
    p = r.get("penta")
    if p and sum(p):
        n = sum(p)
        mu = sum(c * i / 4 for i, c in enumerate(p)) / n
        se = math.sqrt(sum(c * (i / 4 - mu) ** 2 for i, c in enumerate(p)) / n / n)
        lo, mid, hi = (-400 * math.log10(1 / min(max(x, 1e-3), 1 - 1e-3) - 1)
                       for x in (mu - 1.96 * se, mu, mu + 1.96 * se))
        return f"{mid:+.1f}+-{(hi - lo) / 2:.1f}"
    if r["bounds"] and r["games"] > 1000 and r["state"] in ("accepted", "rejected"):
        lo, hi = r["bounds"]
        llr = 2.94 if r["state"] == "accepted" else -2.94
        nelo = (lo + hi) / 2 + llr * NT * NT / 2 / (r["games"] / 2 * (hi - lo))
        return f"~{nelo / 2:+.1f}"  # 1 nElo is about half an Elo with Fishtest's book
    return ""


def search(pattern):
    rx = re.compile(pattern, re.I)
    hits = [r for r in load_cache() if rx.search(r["branch"]) or rx.search(r["msg"])]
    for r in sorted(hits, key=lambda r: r["date"], reverse=True):
        verdict = "PASSED" if r["green"] else r["state"] or "?"
        print(f'{r["date"]}  {verdict:8}  {r["tc"]:8} {r["bounds"]}  {r["games"]:>7} games  '
              f'{r["user"]}/{r["branch"]}: {r["msg"][:80]}  https://tests.stockfishchess.org/tests/view/{r["id"]}')
    print(f"{len(hits)} matches")


def run(run_id):
    r = get(f"/get_run/{run_id}")
    a, res = r["args"], r["results"]
    sprt = a.get("sprt") or {}
    print(f'{a.get("username")}/{a.get("new_tag")} vs {a.get("base_tag")}  tc {a.get("tc")}  {a.get("msg_new", "")}')
    print(f'finished: {r.get("finished")}  state: {sprt.get("state") or "running"}  '
          f'bounds [{sprt.get("elo0")}, {sprt.get("elo1")}]  '
          f'LLR {sprt.get("llr", 0):.2f} ({sprt.get("lower_bound", 0):.2f}, {sprt.get("upper_bound", 0):.2f})')
    print(f'W {res.get("wins")} L {res.get("losses")} D {res.get("draws")}  '
          f'pentanomial {res.get("pentanomial")}  crashes {res.get("crashes")}  time losses {res.get("time_losses")}')


if __name__ == "__main__":
    args = sys.argv[1:]
    if args == ["sync"]:
        sync(None)
    elif args[:2] == ["sync", "--pages"] and len(args) == 3:
        sync(int(args[2]))
    elif args[:1] == ["search"] and len(args) == 2:
        search(args[1])
    elif args[:1] == ["run"] and len(args) == 2:
        run(args[1])
    else:
        sys.exit(__doc__)
