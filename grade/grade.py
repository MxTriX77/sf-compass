#!/usr/bin/env python3
"""Do local readings tell Fishtest passes from fails? Grades them against the key of sample.py.

  grade.py KEY.jsonl READINGS... [--clusters FILE] [--headline whole|confirm] [--json]
  grade.py KEY.jsonl READINGS... --shuffle N     how often do shuffled labels come out as "shown"?
  grade.py KEY.jsonl --make-up AUC DIR           only write made-up readings with that true AUC into DIR,
                                                 then run grade.py on them like on real ones

READINGS: the signals.json files, and the folder with one CASE.json per referee case. Fields used there:
  status (read, rejected, failed), reason_class, reason, R1, net, net_se, cost_pct, cost_nodes_pct, R2,
  rule1, base_used (own, fixed), reversed, partial, known_rule.ok (false: the reading does not count)
--clusters: JSON, case -> cluster, for near copies of one patch. A cluster counts once in the bootstrap
  intervals and in the minimum of 6. Everywhere else, the AUC itself included, every copy counts.
--made-up-key: for tests. Allows cases without a line and says MADE-UP KEY on every table.

Every case of the key must have its line, read or not, or nothing is graded. A case without a reading
has no score and is listed, never set to 0.

The tests are eight: R1, R2, A1 and A2, each on gainers (good against all bad) and removals (free against
all costly). Score and direction were fixed before, so the headline is the whole sample; the first rule
read the confirm half only and is printed next to it (--headline confirm swaps the two). For R1 "whole
sample" means the cases read on their own base, the others are printed apart.
  AUC      1 = every pass scores above every fail, 0.5 = a coin flip, ties count half
  shown    the bootstrap 95% interval of the AUC lies above 0.5. Everything outside the eight can only
           be a "lead". Fewer than 6 cases on a side: no AUC.
  A1       on removals it must also beat minus moves_differ, which just counts the changed moves
  a yes    a score at or above the cut that splits the explore half best: the largest share of yes among
           passes minus share of yes among fails, ties to the lower cut. Read on the confirm half.
  rho      Spearman against Fishtest nElo (all games of the patch at that time control added up), p by
           permutation. SPRT stops make passes look too good and fails too bad, so over a whole pair it
           mostly repeats the label. Look inside one class. The p takes every case as its own look, so
           with several patches to one line it is too small.
The same files give the same output, always. No network.
"""
import argparse
import collections
import datetime as dt
import glob
import json
import math
import os
import random
import re
import statistics
import sys
from bisect import bisect_left, bisect_right

SEED = "20261229"
RESAMPLES = 10000
SHUFFLE_RESAMPLES = 1000
MIN_CLASS = 6
RECENT = "2026-06-01"  # passes were also drawn from before this day, fails were not
HALVES = ("explore", "confirm")
KINDS = {"gainers": ("good", ("bad-stc", "bad-ltc")), "removals": ("free", ("costly-stc", "costly-ltc"))}

# signal -> sign for gainers, sign for removals: +1 if a higher value should mean a pass
TESTS = {"R1": (1, 1), "R2": (1, -1), "A1": (1, 1), "A2": (1, 1)}
OTHERS = {"A1, minus moves changed": (1, 1), "A3": (1, 1), "A4": (-1, -1)}
SIGN = {**TESTS, **OTHERS}
REFEREE, AUTOMATIC = ("R1", "R2"), ("A1", "A2", "A3", "A4")

LINE = (-1.0, 0.39)  # Elo of a removal = a + b * R1, from ../referee
CONSTANTS = (0.0, -1.4, -1.0)  # guesses that need no referee. The last one is the line without its reading
CACHE_MIX = {"free": 100, "costly": 331}  # labelled removals in the whole cache

clusters, tag, resamples = {}, "", RESAMPLES


# ---------------------------------------------------------------- statistics

def rng(label):
    return random.Random(f"{SEED}:{label}")


def auc(good, bad):
    bad = sorted(bad)
    return sum(bisect_left(bad, g) + bisect_right(bad, g) for g in good) / (2 * len(good) * len(bad))


def groups(items):
    """[(case, x)] -> the x of each cluster. A case without a cluster is one of its own."""
    out = collections.defaultdict(list)
    for case, x in items:
        out[clusters.get(case, (case,))].append(x)
    return list(out.values())


def bootstrap(classes, f):
    """f(class, class, ...) on resamples, sorted. Clusters are drawn with replacement within each class."""
    r, grouped = rng("p2-boot"), [groups(c) for c in classes]
    return sorted(f(*([x for g in r.choices(c, k=len(c)) for x in g] for c in grouped)) for _ in range(resamples))


def interval(values, level=0.95):
    cut = round((1 - level) / 2 * len(values))
    return values[cut], values[-1 - cut]


def needed(n, m):
    """The smallest true AUC that n against m independent cases show about 4 times out of 5 (Hanley and
    McNeil's error). Call it with clusters: ten patches to one line are not ten looks."""
    for i in range(500, 1000):
        a = i / 1000
        q, w = a / (2 - a), 2 * a * a / (1 + a)
        var = (a * (1 - a) + (n - 1) * (q - a * a) + (m - 1) * (w - a * a)) / (n * m)
        if a - 0.5 >= (1.96 + 0.84) * math.sqrt(var):
            return a
    return 1.0


def ranks(x):
    s = sorted(x)
    return [(bisect_left(s, v) + bisect_right(s, v) + 1) / 2 for v in x]


def spearman(pairs):
    """(rho, two-sided permutation p, n), or None if there is nothing to rank."""
    x, y = [a for a, b in pairs if b is not None], [b for _, b in pairs if b is not None]
    if len(x) < MIN_CLASS or len(set(x)) < 2 or len(set(y)) < 2:
        return None
    mean = (len(x) + 1) / 2
    a, b = [v - mean for v in ranks(x)], [v - mean for v in ranks(y)]
    norm = math.sqrt(sum(v * v for v in a) * sum(v * v for v in b))
    rho = sum(map(float.__mul__, a, b)) / norm
    r, hits = rng("p2-perm"), 0
    for _ in range(RESAMPLES):
        r.shuffle(b)
        hits += abs(sum(map(float.__mul__, a, b))) / norm >= abs(rho) - 1e-12
    return rho, (hits + 1) / (RESAMPLES + 1), len(x)


def binomial(k, n):
    """Exact (Clopper-Pearson) 95% interval of a share."""
    def tail(p, ks):
        return sum(math.comb(n, i) * p**i * (1 - p)**(n - i) for i in ks)

    def solve(go_up):
        lo, hi = 0.0, 1.0
        for _ in range(50):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if go_up(mid) else (lo, mid)
        return lo
    return (solve(lambda p: tail(p, range(k, n + 1)) < 0.025) if k else 0.0,
            solve(lambda p: tail(p, range(k + 1)) > 0.025) if k < n else 1.0)


def fisher_less(a, n, b, m):
    """One-sided: chance of a or fewer hits among n if hits fall on n and m alike."""
    ways = sum(math.comb(n, i) * math.comb(m, a + b - i) for i in range(max(0, a + b - m), a + 1))
    return ways / math.comb(n + m, a + b)


# ---------------------------------------------------------------- reading the files

def stop(text):
    sys.exit(f"{text}; nothing graded")


def read(path):
    try:
        with open(path) as f:
            return f.read()
    except (OSError, UnicodeDecodeError) as e:
        stop(f"{path}: can't read it, {getattr(e, 'strerror', None) or 'not a text file'}")


def rows_of(path):
    """(where, row) of every line of a JSON lines file. Every row has a case."""
    lines = read(path).rstrip("\n").split("\n")
    if lines == [""]:
        stop(f"{path}: empty")
    for n, line in enumerate(lines, 1):
        yield f"{path}, line {n}", parse(line, f"{path}, line {n}")


def parse(text, where):
    try:
        row = json.loads(text)
    except ValueError:
        stop(f"{where}: broken or cut-off JSON")
    if not isinstance(row, dict) or not isinstance(row.get("case"), str):
        stop(f"{where}: no case in it")
    return row


def number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def yes_no(x):
    return isinstance(x, bool)


def one_of(*values):
    return lambda x: isinstance(x, (str, bool)) and x in values


def day(x):
    try:
        return dt.date.fromisoformat(x).isoformat() == x
    except (TypeError, ValueError):
        return False


def check(row, where, fields, optional=()):
    """Stop at the first field that isn't what it should be. An optional field may be missing, not null."""
    for name, fine in fields.items():
        if name not in row and name in optional:
            continue
        if not fine(row.get(name)):
            stop(f"{where}, case {row['case']}: {name} is {json.dumps(row[name]) if name in row else 'missing'}")


def load_key(path):
    key = {}
    known = [label for win, fails in KINDS.values() for label in (win, *fails)]
    size = dict.fromkeys(("stc_nelo", "stc_elo", "ltc_nelo", "ltc_elo"), lambda x: x is None or number(x))
    for where, k in rows_of(path):
        check(k, where, dict(size, label=one_of(*known), half=one_of(*HALVES), base_date=day, referee=yes_no,
                             fitted_related=yes_no), optional=["fitted_related"])
        if k["case"] in key:
            stop(f"{where}: case {k['case']} is there twice")
        key[k["case"]] = k
    return key


def load_referee(folder, out):
    paths = sorted(glob.glob(glob.escape(folder) + "/*.json"))
    if not paths:
        stop(f"{folder}: no CASE.json in it")
    for path in paths:
        row = parse(read(path), path)
        case = row["case"]
        if case != os.path.basename(path)[:-5]:
            stop(f"{path}: the file says it is case {case}")
        if case in out:
            stop(f"{path}: case {case} is there twice")
        check(row, path, dict(status=one_of("read", "rejected", "failed")))
        if row["status"] == "read":
            numbers = dict.fromkeys(("R1", "R2", "net", "net_se", "cost_pct", "cost_nodes_pct"), number)
            check(row, path, dict(numbers, rule1=one_of("yes", "no", True, False), base_used=one_of("own", "fixed"),
                                  known_rule=lambda x: isinstance(x, dict) and yes_no(x.get("ok")),
                                  reversed=yes_no, partial=yes_no), optional=["reversed", "partial"])
        out[case] = dict(row, file=path)


def load_signals(path, out):
    for where, row in rows_of(path):
        check(row, where, dict(signal=one_of(*AUTOMATIC)))
        case, signal = row["case"], row["signal"]
        if signal in out[case]:
            stop(f"{where}: {signal} of case {case} is there twice")
        if "value" not in row or row["value"] is not None:  # null: no reading, see lost()
            check(row, where, dict(value=number, **({"moves_differ": number} if signal == "A1" else {})))
        out[case][signal] = row


def load_clusters(path, key):
    try:
        found = json.loads(read(path))
    except ValueError:
        stop(f"{path}: broken or cut-off JSON")
    if not isinstance(found, dict):
        stop(f"{path}: not a JSON object of case -> cluster")
    for case, cluster in found.items():
        if case not in key:
            stop(f"{path}: case {case} is not in the key")
        if not isinstance(cluster, (str, int)) or isinstance(cluster, bool):
            stop(f"{path}: the cluster of case {case} is {json.dumps(cluster)}, not a name or number")
    clusters.update(found)


def missing(key, auto, referee):
    out = {s: [c for c in key if s not in auto.get(c, {})] for s in AUTOMATIC}
    out["referee"] = [c for c, k in key.items() if k.get("referee") and c not in referee]
    return {s: sorted(cases) for s, cases in out.items() if cases}


def lost(key, auto, referee):
    """{source: {case: reason}} for the cases that have a line and no reading."""
    out = {"automatic": {}, "referee": {}}
    for case in sorted(key):
        for row in auto.get(case, {}).values():
            if row["value"] is None:
                out["automatic"][case] = "failed: " + str(row.get("reason", "no reason given")).split(":")[0]
        row = referee.get(case)
        if row and row["status"] != "read":
            why = row.get("reason_class") or row.get("reason") or "no reason given"
            out["referee"][case] = f"{row['status']}: {why}"
        elif row and row["known_rule"]["ok"] is not True:
            out["referee"][case] = "not counted: known rule off"
    return out


def score_table(key, auto, referee, gone):
    """signal -> {case: value}, only cases with a reading."""
    out = {s: {} for s in SIGN}
    for case in sorted(key):
        rows = auto.get(case, {})
        for signal in AUTOMATIC:
            if signal in rows and case not in gone["automatic"]:
                out[signal][case] = rows[signal]["value"]
        if case in out["A1"]:
            out["A1, minus moves changed"][case] = -rows["A1"]["moves_differ"]
        if case in referee and case not in gone["referee"]:
            for signal in REFEREE:
                out[signal][case] = referee[case][signal]
    return out


# ---------------------------------------------------------------- one row, one table

def split(key, kind, sign, values, keep=lambda case: True, fails=None):
    """The scores of the passes and of the fails of a kind, each [(case, score)]."""
    win, all_fails = KINDS[kind]
    items = [(c, sign * v) for c, v in values.items() if keep(c)]
    return [[x for x in items if key[x[0]]["label"] in labels] for labels in ((win,), fails or all_fails)]


def area(good, bad, level=0.95):
    out = dict(n_pass=len(good), n_fail=len(bad), clusters_pass=len(groups(good)), clusters_fail=len(groups(bad)))
    if min(out["clusters_pass"], out["clusters_fail"]) >= MIN_CLASS:
        out["auc"] = auc([v for _, v in good], [v for _, v in bad])
        out["lo"], out["hi"] = interval(bootstrap((good, bad), auc), level)
    return out


def both_windows(key, good, bad):
    """The AUC, and a second time for the cases both classes were drawn from."""
    def recent(items):
        return [x for x in items if key[x[0]]["base_date"] >= RECENT]
    return dict(area(good, bad), recent=area(recent(good), recent(bad)))


def verdict(row, rival=None):
    if "auc" not in row:
        return f"no verdict, fewer than {MIN_CLASS} cases on a side"
    if row["hi"] < 0.5:
        return "not shown: it points the other way"
    if row["lo"] <= 0.5:
        return ("not shown: too few cases to tell (a true AUC of about "
                f"{needed(row['clusters_pass'], row['clusters_fail']):.2f} would show 4 times out of 5)")
    if rival is not None and row["auc"] <= rival:
        return "not shown: counting the changed moves does as well"
    return "shown"


def rival_of(key, signal, kind, scores, keep):
    """What A1 has to beat on removals."""
    if (signal, kind) != ("A1", "removals"):
        return None
    good, bad = split(key, kind, 1, scores["A1, minus moves changed"], keep)
    return auc([v for _, v in good], [v for _, v in bad]) if good and bad else None


def likelihood(explore, confirm):
    """The cut that splits explore best, and how much a yes moves the odds of a pass on confirm."""
    good, bad = ([v for _, v in c] for c in explore)
    values = sorted({*good, *bad})
    if not good or not bad or len(values) < 2 or not all(confirm):
        return None
    cut = max(((a + b) / 2 for a, b in zip(values, values[1:])),  # max takes the first, so the lower one on ties
              key=lambda c: sum(g >= c for g in good) * len(bad) - sum(b >= c for b in bad) * len(good))
    good, bad = ([v >= cut for _, v in c] for c in confirm)
    a, b, n, m = sum(good), sum(bad), len(good), len(bad)
    # half a case added everywhere, so an empty cell gives a wide interval instead of infinity
    ratio = (a + 0.5) / (n + 1) / ((b + 0.5) / (m + 1))
    err = 1.96 * math.sqrt(1 / (a + 0.5) - 1 / (n + 1) + 1 / (b + 0.5) - 1 / (m + 1))
    return dict(cut=cut, yes_pass=a, n_pass=n, yes_fail=b, n_fail=m,
                ratio=ratio, lo=ratio * math.exp(-err), hi=ratio * math.exp(err))


def table(key, signal, kind, scores, headline, keep, subgroups):
    """Everything about one signal on one kind of patch. subgroups: [(name, keep)]"""
    sign, values = SIGN[signal][list(KINDS).index(kind)], scores[signal]
    win, all_fails = KINDS[kind]

    def in_half(half):
        return lambda c: keep(c) and key[c]["half"] == half

    whole = split(key, kind, sign, values, keep)
    halves = {h: split(key, kind, sign, values, in_half(h)) for h in HALVES}
    rows = [dict(what="whole sample", **both_windows(key, *whole))]
    rows += [dict(what=h + " half", **both_windows(key, *halves[h])) for h in HALVES]
    rows += [dict(what=f"{win} against {label}", **both_windows(key, *split(key, kind, sign, values, keep, (label,))))
             for label in all_fails]
    rows += [dict(what=name, **both_windows(key, *split(key, kind, sign, values, f))) for name, f in subgroups]
    for row in rows:
        row["verdict"] = "lead" if row.get("lo", 0) > 0.5 else "-"
    out = dict(signal=signal, kind=kind, rows=rows)
    if signal in TESTS:
        for name, row, f, plain in (("whole", rows[0], keep, "the whole sample"),
                                    ("confirm", rows[2], in_half("confirm"), "the first rule (confirm half)")):
            word = verdict(row, rival_of(key, signal, kind, scores, f))
            row["verdict"] = f"{'HEADLINE' if name == headline else plain}: {word}"
            if name == headline and word == "shown":
                out["yes"] = likelihood(halves["explore"], halves["confirm"])
    if all("auc" in r for r in rows[1:3]) and (rows[1]["auc"] - 0.5) * (rows[2]["auc"] - 0.5) < 0:
        out["note"] = "The two halves point in opposite directions."

    def rho(items, tc):
        return spearman([(v, key[c].get(tc + "_nelo")) for c, v in items])
    good, bad = whole
    out["rho"] = {"STC, whole pair": rho(good + bad, "stc"), "STC, inside the passes": rho(good, "stc"),
                  "STC, inside the fails": rho(bad, "stc"), "LTC, whole pair": rho(good + bad, "ltc")}
    return out


# ---------------------------------------------------------------- the referee's own claims

def rule_one(key, referee, cases):
    out = []
    for label in ("good", "bad-stc", "bad-ltc"):
        sel = [referee[c] for c in cases if key[c]["label"] == label]
        for r in sel:
            yes = (abs(r["cost_pct"]) <= 0.5 and abs(r["cost_nodes_pct"]) <= 0.5
                   and r["net"] > 0 and r["net"] >= 2 * r["net_se"])
            if yes != (r["rule1"] in ("yes", True)):
                stop(f"{r['file']}, case {r['case']}: rule1 does not follow from cost_pct, cost_nodes_pct, net, net_se")
        k = sum(r["rule1"] in ("yes", True) for r in sel)
        out.append(dict(label=label, k=k, n=len(sel), interval=binomial(k, len(sel)) if sel else None))
    return out


def removal_line(key, values, cases):
    """-1.0 + 0.39 x R1 against constants, on removals without near forms of the fitted tests."""
    guesses = [lambda x: LINE[0] + LINE[1] * x] + [lambda x, c=c: c for c in CONSTANTS]
    names = ["%+.1f %+.2f x R1" % LINE] + ["always %+.1f" % c for c in CONSTANTS]

    def errors(free, costly):  # mean absolute error of each guess, the two classes weighted as in the cache
        parts = [[sum(abs(g(x) - elo) for x, elo in c) / len(c) for g in guesses] for c in (free, costly)]
        a, b = CACHE_MIX.values()
        return [(a * f + b * c) / (a + b) for f, c in zip(*parts)]

    def ahead(free, costly):
        e = errors(free, costly)
        return e[0] - e[-1]

    def slope(free, costly):
        w = [(CACHE_MIX[name] / len(c), *p) for name, c in (("free", free), ("costly", costly)) for p in c]
        total = sum(t for t, _, _ in w)
        mx, my = sum(t * x for t, x, _ in w) / total, sum(t * y for t, _, y in w) / total
        sxx = sum(t * (x - mx) ** 2 for t, x, _ in w)
        return sum(t * (x - mx) * (y - my) for t, x, y in w) / sxx if sxx else 0.0

    out = []
    for tc, half in (("stc", "all"), ("stc", "explore"), ("stc", "confirm"), ("ltc", "all")):
        sel = [(c, (values[c], key[c].get(tc + "_elo"))) for c in cases if half in ("all", key[c]["half"])
               and key[c].get(tc + "_elo") is not None and not key[c].get("fitted_related")]
        free = [x for x in sel if key[x[0]]["label"] == "free"]
        costly = [x for x in sel if key[x[0]]["label"].startswith("costly")]
        row, tested = dict(tc=tc, half=half, n_free=len(free), n_costly=len(costly)), (tc, half) == ("stc", "all")
        if min(len(groups(free)), len(groups(costly))) >= MIN_CLASS:
            plain = [[x for _, x in c] for c in (free, costly)]
            e = errors(*plain)
            row["errors"] = dict(zip(names, e))
            if tested:
                lo, hi = interval(bootstrap((free, costly), ahead))
                row["difference"] = dict(value=ahead(*plain), lo=lo, hi=hi)
                row["verdict"] = "holds" if e[0] < min(e[1:]) and hi < 0 else "fails" if lo > 0 else "undecided"
                lo, hi = interval(bootstrap((free, costly), slope))
                row["slope"] = dict(value=slope(*plain), lo=lo, hi=hi)
        elif tested:
            row["verdict"] = f"no verdict, fewer than {MIN_CLASS} cases on a side"
        out.append(row)
    return out


def rare(key, values):
    """A patch with R2 < 1 behaves on Fishtest like no change: gainers fail and removals pass."""
    out = []
    for kind, seen in (("gainers", ("good",)), ("removals", KINDS["removals"][1])):
        labels = (KINDS[kind][0], *KINDS[kind][1])
        mine = [c for c in values if key[c]["label"] in labels]
        under, over = ([key[c]["label"] in seen for c in mine if (values[c] < 1) == low] for low in (True, False))
        a, n, b, m = sum(under), len(under), sum(over), len(over)
        row = dict(kind=kind, seen=seen, under=(a, n), over=(b, m))
        if len(groups((c, 0) for c in mine if values[c] < 1)) < MIN_CLASS or not m:
            row["claim"] = "cannot be tested here"
        else:
            row["p"], row["interval"] = fisher_less(a, n, b, m), binomial(a, n)
            row["claim"] = ("supported" if row["p"] <= 0.05 else
                            "contradicted" if a / n > b / m and row["interval"][0] > b / m else "open")
        out.append(row)
    return out


# ---------------------------------------------------------------- all of it

def losses(key, auto, referee, gone):
    out = []
    for source, lines in (("automatic", auto), ("referee", referee)):
        for kind, (win, fails) in KINDS.items():
            by = {}
            for label in (win, *fails):
                mine = [c for c in sorted(key) if c in lines and key[c]["label"] == label]
                why = collections.Counter(gone[source][c] for c in mine if c in gone[source])
                by[label] = dict(cases=len(mine), lost=sum(why.values()), reasons=dict(sorted(why.items())))
            n, m = by[win]["cases"], sum(by[f]["cases"] for f in fails)
            gap = 100 * abs(by[win]["lost"] / n - sum(by[f]["lost"] for f in fails) / m) if n and m else 0
            out.append(dict(source=source, kind=kind, classes=by, gap=gap))
    return out


def grade(key, auto, referee, headline):
    gone = lost(key, auto, referee)
    scores = score_table(key, auto, referee, gone)
    out = dict(losses=losses(key, auto, referee, gone), tables=[], facts=[])

    def fixed(c):
        return referee[c]["base_used"] == "fixed"

    def own(c):
        return not fixed(c)

    def anything(c):
        return True

    for signal in SIGN:
        if not scores[signal]:
            continue
        keep, extra = own if signal == "R1" else anything, []  # on another base R1 has a bias of unknown size
        if signal in REFEREE:
            def partial(c):
                return bool(referee[c].get("partial"))

            def related(c):
                return bool(key[c].get("fitted_related"))

            for name, f, only_if in (
                    ("without partial", lambda c, k=keep: k(c) and not partial(c), partial),
                    ("without fitted_related", lambda c, k=keep: k(c) and not related(c), related),
                    ("fixed base only", fixed, fixed),
                    ("fixed base, forward only", lambda c: fixed(c) and not referee[c].get("reversed"), fixed)):
                if any(only_if(c) for c in scores[signal]):
                    extra.append((name, f))
        for kind in KINDS:
            t = table(key, signal, kind, scores, headline, keep, extra)
            source = "referee" if signal in REFEREE else "automatic"
            gap = next(x["gap"] for x in out["losses"] if (x["source"], x["kind"]) == (source, kind))
            if gap > 25:
                t["gap"] = f"The two classes lost shares of their cases that are {gap:.0f} points apart."
            if signal == "A4":
                row = area(*split(key, kind, SIGN["A4"][0], scores["A4"]), 0.99)
                alarm = "auc" in row and not row["lo"] <= 0.5 <= row["hi"]
                t["rows"][0]["verdict"] = "no reading" if "auc" not in row else "%s: 99%% interval %.2f to %.2f" % (
                    "ALARM, the control is off chance" if alarm else "control at chance", row["lo"], row["hi"])
            out["tables"].append(t)

    if scores["R1"]:
        mine = [c for c in scores["R1"] if own(c)]
        out["rule1"], out["line"] = rule_one(key, referee, mine), removal_line(key, scores["R1"], mine)
        out["rare"] = rare(key, scores["R2"])
    days = {c: dt.date.fromisoformat(k["base_date"]).toordinal() for c, k in key.items()}
    for name, values in (("a newer base, automatic cases", {c: days[c] for c in scores["A4"]}),
                         ("a newer base, referee cases", {c: days[c] for c in scores["R2"]}),
                         ("read on its own base", {c: own(c) for c in scores["R2"]}),
                         ("read forward, not reversed", {c: not referee[c].get("reversed") for c in scores["R2"]})):
        for kind in KINDS:
            out["facts"].append(dict(what=name, kind=kind, **area(*split(key, kind, 1, values))))
    return out


def shuffled(key, auto, referee, headline, n):
    """Share of label shuffles, within gainers and within removals, in which each of the eight comes out as shown."""
    scores = score_table(key, auto, referee, lost(key, auto, referee))
    r, hits = rng("p2-shuffle"), collections.Counter()

    def keep(signal):
        return lambda c: ((signal != "R1" or referee[c]["base_used"] != "fixed")
                          and (headline == "whole" or key[c]["half"] == "confirm"))

    for _ in range(n):
        fake = {c: dict(k) for c, k in key.items()}
        for win, fails in KINDS.values():
            cases = [c for c in sorted(key) if key[c]["label"] in (win, *fails)]
            labels = [key[c]["label"] for c in cases]
            r.shuffle(labels)
            for c, label in zip(cases, labels):
                fake[c]["label"] = label
        for signal, signs in TESTS.items():
            for kind, sign in zip(KINDS, signs):
                row = area(*split(fake, kind, sign, scores[signal], keep(signal)))
                if "auc" in row:
                    hits[signal, kind, "read"] += 1
                    hits[signal, kind] += verdict(row, rival_of(fake, signal, kind, scores, keep(signal))) == "shown"
    return [dict(signal=s, kind=k, shuffles=hits[s, k, "read"], shown=hits[s, k]) for s in TESTS for k in KINDS]


def make_up(key, true_auc, folder):
    """Readings in the real file formats, with a planted signal in the eight tests and none in A3 and A4."""
    if os.path.exists(folder):
        stop(f"{folder} is there already")
    os.makedirs(folder + "/referee")
    r = rng("p2-make-up")
    shift = math.sqrt(2) * statistics.NormalDist().inv_cdf(true_auc)
    with open(folder + "/signals.json", "w") as f:
        for case, k in sorted(key.items()):
            kind = next(i for i, (win, fails) in enumerate(KINDS.values()) if k["label"] in (win, *fails))
            x = {s: SIGN[s][kind] * (r.gauss(0, 1) + shift * (k["label"] in ("good", "free"))) for s in TESTS}
            noise = [r.gauss(0, 1) for _ in range(3)]
            for signal, fields in (("A1", dict(value=x["A1"], moves_differ=abs(noise[0]))), ("A2", dict(value=x["A2"])),
                                   ("A3", dict(value=noise[1])), ("A4", dict(value=noise[2]))):
                f.write(json.dumps(dict(case=case, signal=signal, **fields, made_up=True)) + "\n")
            if k.get("referee"):
                row = dict(case=case, status="read", R1=x["R1"], net=x["R1"], net_se=0.4, cost_pct=0.0,
                           cost_nodes_pct=0.0, rule1="yes" if x["R1"] >= 0.8 else "no", R2=math.exp(x["R2"]),
                           base_used="own", reversed=False, partial=False, known_rule=dict(ok=True), made_up=True)
                with open(f"{folder}/referee/{case}.json", "w") as g:
                    g.write(json.dumps(row) + "\n")
    print(f"made-up readings with a true AUC of {true_auc}, now grade {folder}/signals.json {folder}/referee")


# ---------------------------------------------------------------- printing

def title(text):
    print(f"\n{tag}{text}")


def cell(a):
    n = f"{a['n_pass']}/{a['n_fail']}"
    if (a["clusters_pass"], a["clusters_fail"]) != (a["n_pass"], a["n_fail"]):
        n += f" ({a['clusters_pass']}/{a['clusters_fail']})"
    return f"{n:14} " + (f"{a['auc']:.2f} ({a['lo']:.2f} to {a['hi']:.2f})" if "auc" in a else "too few").ljust(20)


def show_table(t):
    title(f"{t['signal']}, {t['kind']}")
    print(f"  {'':25} {'pass/fail':14} {'AUC (95%)':20} | {'base ' + RECENT + ' or later':35} |")
    for r in t["rows"]:
        print(f"  {r['what']:25} {cell(r)} | {cell(r['recent'])} | {r['verdict']}")
    for note in (t.get("note"), t.get("gap")):
        if note:
            print("  " + note)
    if t["signal"] == "A3":
        print("  Direction unknown: with the other sign every AUC is 1 minus this one.")
    if y := t.get("yes"):
        print(f"  A yes (score {y['cut']:.4g} or more, cut from explore), on confirm: {y['yes_pass']}/{y['n_pass']} "
              f"passes, {y['yes_fail']}/{y['n_fail']} fails.\n  It multiplies the odds of a pass by {y['ratio']:.1f} "
              f"({y['lo']:.1f} to {y['hi']:.1f}).")
    print("  rho with nElo: " + "; ".join(
        f"{name} " + (f"{x[0]:+.2f} (p {x[1]:.3f}, n {x[2]})" if x else "-") for name, x in t["rho"].items()))


def show_claims(out):
    title("R1, reading rule 1 for gainers: both costs within 0.5%, net right verdicts 2 errors above zero")
    for r in out["rule1"]:
        share = " (95%% %.0f to %.0f%%)" % tuple(100 * x for x in r["interval"]) if r["n"] else ""
        print(f"  {r['label']:8} yes {r['k']}/{r['n']}{share}")
    title("R1, the line for removals: mean absolute error in Elo, free to costly weighted "
          "%d to %d" % tuple(CACHE_MIX.values()))
    for r in out["line"]:
        print(f"  {r['tc'].upper()} Elo, {r['half']:8} {r['n_free']}/{r['n_costly']}  "
              + (", ".join(f"{name}: {e:.2f}" for name, e in r["errors"].items()) if "errors" in r else "too few"))
        if "slope" in r:
            d, s = r["difference"], r["slope"]
            print(f"    line minus always {CONSTANTS[-1]:+.1f}: "
                  f"{d['value']:+.2f} (95% {d['lo']:+.2f} to {d['hi']:+.2f}). "
                  f"Fitted slope {s['value']:+.2f} ({s['lo']:+.2f} to {s['hi']:+.2f}), "
                  f"{'holds' if s['lo'] <= LINE[1] <= s['hi'] else 'excludes'} {LINE[1]}, "
                  f"{'holds' if s['lo'] <= 0 <= s['hi'] else 'excludes'} 0")
        if "verdict" in r:
            print(f"    the line: {r['verdict']}")
    title("R2 under 1 changed verdict per 10,000 judged nodes: does Fishtest see no change?")
    for r in out["rare"]:
        (a, n), (b, m) = r["under"], r["over"]
        extra = "" if "p" not in r else ", one-sided Fisher p %.3f, 95%% under 1: %.0f to %.0f%%" % (
            r["p"], 100 * r["interval"][0], 100 * r["interval"][1])
        print(f"  {r['kind']:9} {'+'.join(r['seen'])}: {a}/{n} under 1, {b}/{m} at 1 and more{extra}. "
              f"Claim: {r['claim']}")
    print("  This says nothing about the sentence in ../counters: that one counts decisions per node, not verdicts.")


def show(out):
    title("Cases without a reading")
    for x in out["losses"]:
        for label, c in x["classes"].items():
            why = "".join(f"; {n} {reason}" for reason, n in c["reasons"].items())
            print(f"  {x['source']:10} {label:11} {c['lost']:3} of {c['cases']:3} lost{why}")
        if x["gap"] > 25:
            print(f"  {x['source']:10} {x['kind']}: the two classes lost shares that are {x['gap']:.0f} points apart")
    for t in out["tables"]:
        show_table(t)
    title("AUC of plain facts about the cases. Near 0 or 1: the classes differ in this, whatever the signals say")
    for a in out["facts"]:
        print(f"  {a['what']:32} {a['kind']:9} {cell(a)}")
    if "rule1" in out:
        show_claims(out)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                                 usage=argparse.SUPPRESS, allow_abbrev=False)
    ap.add_argument("key")
    ap.add_argument("readings", nargs="*")
    ap.add_argument("--clusters")
    ap.add_argument("--headline", choices=("whole", "confirm"), default="whole")
    ap.add_argument("--shuffle", type=int)
    ap.add_argument("--make-up", nargs=2, metavar=("AUC", "DIR"))
    ap.add_argument("--made-up-key", action="store_true")
    ap.add_argument("--json", action="store_true")
    o = ap.parse_args()
    if o.shuffle is not None and o.shuffle < 1:
        stop(f"--shuffle {o.shuffle}: at least 1")
    key = load_key(o.key)
    if o.make_up:
        if not re.fullmatch(r"0\.\d*[1-9]\d*", o.make_up[0]):
            stop(f"--make-up {o.make_up[0]}: the AUC is a number between 0 and 1")
        try:
            make_up(key, float(o.make_up[0]), o.make_up[1])
        except OSError as e:
            stop(f"{o.make_up[1]}: can't write there, {e.strerror}")
        sys.exit()
    if not o.readings:
        stop("no readings given")
    auto, referee = collections.defaultdict(dict), {}
    for path in o.readings:
        if os.path.isdir(path):
            load_referee(path, referee)
        else:
            load_signals(path, auto)
    if o.clusters:
        load_clusters(o.clusters, key)
    if extra := sorted(set(auto) - set(key)):
        stop(f"{o.key}: is it cut off? There are automatic readings of cases it doesn't have: {' '.join(extra)}")
    strangers = sorted(set(referee) - set(key))
    referee = {c: r for c, r in referee.items() if c in key}
    gaps = missing(key, auto, referee)
    for signal, cases in gaps.items():
        print(f"{signal}: {len(cases)} cases without a line: {' '.join(cases)}", file=sys.stderr)
    if gaps and not o.made_up_key:
        stop("cases are missing, run them first")
    fakes = {bool(r.get("made_up")) for rows in (*auto.values(), referee) for r in rows.values()}
    if len(fakes) > 1:
        stop("made-up and real readings together")
    tag = "MADE-UP KEY. " * o.made_up_key + "MADE-UP READINGS. " * (True in fakes)
    if o.shuffle:
        resamples = SHUFFLE_RESAMPLES
        rows = shuffled(key, auto, referee, o.headline, o.shuffle)
        title(f"Labels shuffled {o.shuffle} times, {o.headline} sample: how often is a test shown? (2.5% is right)")
        rows.append(dict(signal="all", kind="", **{x: sum(r[x] for r in rows) for x in ("shown", "shuffles")}))
        for r in rows:
            print(f"  {r['signal']:3} {r['kind']:9} " + (f"{r['shown']:5} of {r['shuffles']:6}  "
                  f"{100 * r['shown'] / r['shuffles']:.1f}%" if r["shuffles"] else "too few cases"))
        sys.exit()
    out = grade(key, auto, referee, o.headline)
    if o.json:
        print(json.dumps(dict(tag=tag.strip(), headline=o.headline, missing=gaps, not_in_key=strangers, **out),
                         indent=1))
        sys.exit()
    show(out)
    print("\nEight tests, so luck alone shows 0.2 of them. Not shown means too few cases to tell, not that it "
          "doesn't work.")
    if strangers:
        print(f"Referee cases skipped, not in the key: {' '.join(strangers)}")
