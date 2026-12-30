#!/usr/bin/env python3
"""Index the cached diffs by what they do, so family.py can find old tests without guessing names.

  describe.py [--rebuild] [--no-running]

For every diff in $SF_LAB/fishtest/diffs.jsonl it writes one record to describe.jsonl, from the
diff alone and by plain rules:

  files    source files touched
  where    function of each change, and for search.cpp the step ("LMR", "null move", ...), taken
           from the "// Step N." comments of the version the test was based on
  add/del  identifiers on the added and on the removed lines
  action   removal, added term, constant change, table index, moved state, or mixed
  size     changed lines; over 400 the record is marked coarse

Run fishtest.py sync and removals_refresh.py --all first. Re-running only does what is new. Diffs of
the tests running right now are fetched too (needs gh logged in; --no-running skips that).

The step needs the file as it was, so set SF_REPO to a Stockfish clone that has upstream's master.
Without it, or for a base commit the clone doesn't have, a change is placed by its function only,
unless a step comment is inside the diff. A place the step table below doesn't know keeps the
comment's own words, and code outside any step keeps the function name.

A test without a diff gets no record. Nothing here is guessed from a branch name.
"""
import collections
import json
import math
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python3 -I leaves this folder out
sys.dont_write_bytecode = True  # no __pycache__ in the repo
import fishtest  # noqa: E402
from removals_refresh import DIFFS, diff_key, fetch_diffs, load_diffs  # noqa: E402

INDEX = os.path.dirname(fishtest.CACHE) + "/describe.jsonl"
REPO = os.path.expanduser(os.environ.get("SF_REPO", "."))
VERSION = 2  # bump when the rules change: older records are redone
COARSE = 400

# Step comments change their wording and their numbers; the first match names the step.
STEPS = [
    (r"razor", "razoring"),
    (r"futility pruning", "futility"),
    (r"null move", "null move"),
    (r"internal iterative", "IIR"),
    (r"probcut", "ProbCut"),
    (r"singular|^extensions", "singular extension"),
    (r"late moves? reduction|\blmr\b", "LMR"),
    (r"full[- ]depth search", "full-depth search"),
    (r"full pv search", "PV search"),
    (r"pruning at shallow depth", "shallow pruning"),
    (r"early tt cutoff", "TT cutoff"),
    (r"transposition table lookup", "TT lookup"),
    (r"tablebase", "tablebases"),
    (r"static evaluation", "static eval"),
    (r"mate distance", "mate distance"),
    (r"new best move", "new best move"),
    (r"mate and stalemate", "after the moves"),
    (r"transposition table", "TT write"),
    (r"loop through", "move loop"),
    (r"undo move", "undo move"),
    (r"make and search the move", "make move"),
    (r"make the move", "LMR"),  # two lines today; until 2026 the reduction adjustments sat under this comment
    (r"aborted search|immediate draw", "draw check"),
    (r"initialize", "init"),
    (r"^pruning", "pruning"),
]
FUNCS = {("movepick.cpp", "score"): "movepick scoring", ("movepick.cpp", "next_move"): "movepick stages"}

STEP_RX = re.compile(r"^\s*//\s*Step\s+\d+[.,]\s*(.*)")
FUNC_RX = re.compile(r"^(?:[A-Za-z_][\w:<>,*&~ ]*?[\s*&])?((?:\w+::)*~?\w+)\s*\(")
TYPE_RX = re.compile(r"^(?:template\s*<.*>\s*)?(?:struct|class|union|enum(?:\s+class)?)\s+(\w+)")
WORD = re.compile(r"[A-Za-z_]\w*")
NUMBER = re.compile(r"(?<![\w.])\d[\w.']*")
JUNK = re.compile(r"//.*|\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])'")
DECL = re.compile(r"^(?!return\b)[\w:<>,*& ]+[\s*&>]\w+(\[[^\]]*\])*;$")
KEYWORDS = set("""alignas auto bool break case char class const constexpr continue default do double
    else enum explicit false float for friend if inline int long namespace noexcept nullptr operator
    private public return short signed sizeof static static_cast struct switch template this true
    typename union unsigned using void volatile while std size_t assert static_assert define""".split())


def step_name(comment):
    comment = comment.strip().rstrip(".")
    for rx, name in STEPS:
        if re.search(rx, comment, re.I):
            return name
    return " ".join(comment.split()[:5]).lower()


def marker(line):
    """The step a comment line opens, or None."""
    m = STEP_RX.match(line)
    if m:
        return step_name(m[1])
    if line.startswith("moves_loop:"):  # the label ends the steps before the loop
        return "move loop"
    # not numbered before 2026-07
    return "TT cutoff" if re.match(r"\s*// At non-PV nodes we check for an early TT cutoff", line) else None


def scope(line):
    """Name of the function or type that starts on this line, if one does. Only for lines at column 0."""
    if not line[:1].isalpha() and line[:1] != "_":
        return None
    if line.rstrip().endswith(";") or re.match(r"\w+:\s*(//.*)?$", line):  # a declaration, or a label
        return None
    m = TYPE_RX.match(line)
    if m:
        return m[1]
    m = FUNC_RX.match(line)
    if m and m[1] not in KEYWORDS:
        return m[1].split("::")[-1].lstrip("~")
    return None


def places(text):
    """For each line of a source file: (function, step)."""
    out, func, step = [], "", ""
    for line in text.split("\n"):
        name = scope(line)
        if name or line[:1] == "}":  # a body that closes at column 0 ends the function or type
            func, step = name or "", ""
        step = marker(line) or step
        out.append((func, step))
    return out


_files = {}


def base_places(sha, name):
    """places() of a file at a commit of the local clone, or None."""
    if (sha, name) not in _files:
        p = subprocess.run(["git", "-C", REPO, "show", f"{sha}:{name}"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace") if sha else None
        _files[sha, name] = places(p.stdout) if p and p.returncode == 0 else None
    return _files[sha, name]


def code(line):
    """A changed line without its sign, comments and strings; "" if nothing is left."""
    return " ".join(JUNK.sub(" ", line[1:]).split())


def raw(line):
    """The same with strings kept, to tell a new net name or message from no change at all."""
    return " ".join(re.sub(r"//.*", " ", line[1:]).split())


def idents(text):
    return {w for w in WORD.findall(text) if w not in KEYWORDS}


def changes(files, base=""):
    """Every changed line of a diff as (file, sign, code, function, step, code with its strings)."""
    out = []
    for name, patch in files.items():
        if not re.search(r"\.(cpp|h)$", name):
            continue
        short = name.rsplit("/", 1)[-1]
        known = None
        func = step = ""
        old = 0
        for line in patch.split("\n"):
            m = re.match(r"@@ -(\d+)(?:,\d+)? \+\d+(?:,\d+)? @@ ?(.*)", line)
            if m:
                old = int(m[1])
                func, step = scope(m[2]) or ("search" if m[2].startswith("moves_loop") else ""), ""
                if known is None:
                    known = base_places(base, name) or []
                # the line above the hunk, as the test's own base has it
                if known and 2 <= old <= len(known) + 1:
                    func, step = known[old - 2]
                continue
            if line[:1] not in (" ", "+", "-"):
                continue
            if line[:1] != "+":  # context and removed lines are the old file: follow it
                if known and old <= len(known):
                    func, step = known[old - 1]
                elif scope(line[1:]) or line[1:2] == "}":  # like places()
                    func, step = scope(line[1:]) or "", ""
                old += 1
            step = marker(line[1:]) or step
            if line[0] != " " and code(line):
                out.append((short, line[0], code(line), FUNCS.get((short, func), func), step, raw(line)))
    return out


def action(ch):
    dels = [c for _, s, c, _, _, _ in ch if s == "-"]
    adds = [c for _, s, c, _, _, _ in ch if s == "+"]
    if not dels or not adds:
        return "removal" if dels else "added term" if adds else "no code"
    was = {c: f for _, s, c, f, _, _ in ch if s == "-"}
    if any(s == "+" and DECL.match(c) and c in was and was[c] != f for _, s, c, f, _, _ in ch):
        return "moved state"  # a declaration left one struct or function for another
    tok = re.compile(r"\w+|\S")

    def bag(lines, numbers=True):
        return collections.Counter(t for c in lines for t in tok.findall(NUMBER.sub("0", c) if numbers else c))

    gone, new = bag(dels), bag(adds)
    if gone == new:  # the same words, however the lines are wrapped
        numbers = bag(dels, False) != bag(adds, False)
        strings = sorted(dels) == sorted(adds) and \
            sorted(r for _, s, _, _, _, r in ch if s == "-") != sorted(r for _, s, _, _, _, r in ch if s == "+")
        return "constant change" if numbers or strings else "reorder"
    if sorted(re.sub(r"\[[^\]]*\]", "[]", c) for c in dels) == sorted(re.sub(r"\[[^\]]*\]", "[]", c) for c in adds):
        return "table index"
    if not new - gone:
        return "removal"  # what is left is a part of what was there
    if not gone - new:
        return "added term"
    return "mixed"


def describe(files, base=""):
    """The record of one diff ({file name: patch}); base is the commit it was made against, if known."""
    ch = changes(files, base)
    where = list(dict.fromkeys((f, fn, st) for f, _, _, fn, st, _ in ch))
    size = len(ch)
    return {
        "v": VERSION,
        "files": sorted(files),
        "where": [list(w) for w in where],
        "add": sorted(set().union(*(idents(c) for _, s, c, _, _, _ in ch if s == "+"))),
        "del": sorted(set().union(*(idents(c) for _, s, c, _, _, _ in ch if s == "-"))),
        "action": action(ch),
        "size": size,
        # long patches are cut at 20000 characters, and a diff over many files is a merge or a rebase
        "coarse": size > COARSE or len(files) > 30 or any(len(p) >= 20000 for p in files.values()),
    }


def split_patch(text):
    """A unified diff (git diff, git show, a .patch file) as {file name: patch}, the way GitHub gives it."""
    files, name = {}, None
    for line in text.split("\n"):
        if line.startswith("diff --git") or line.startswith("--- "):
            name = None
        elif line.startswith("+++ "):
            name = re.sub(r"^b/", "", line[4:].split("\t")[0].strip())
            name = None if name == "/dev/null" else name
            if name:
                files[name] = []
        elif name and (line[:1] in (" ", "+", "-", "\\") or line.startswith("@@")):
            files[name].append(line)
    return {f: "\n".join(lines) for f, lines in files.items() if lines}


def load_index():
    """diff key -> record."""
    if not os.path.exists(INDEX):
        return {}
    with open(INDEX) as f:
        return {d["key"]: d for d in map(json.loads, f) if d.get("v") == VERSION}


def weights(index):
    """How much an identifier says: rare ones a lot, `ss` and `depth` nearly nothing."""
    df = collections.Counter(w for d in index.values() for w in set(d["add"]) | set(d["del"]))
    n = len(index) + 1
    return collections.defaultdict(lambda: math.log(n), {w: math.log(n / c) for w, c in df.items()})


def place(where):
    """A where entry as text: search.cpp search / LMR."""
    f, fn, st = where
    return f"{f} {fn}{' / ' + st if st else ''}".strip()


if __name__ == "__main__":
    if set(sys.argv[1:]) - {"--rebuild", "--no-running"}:
        sys.exit(__doc__)
    diffs = load_diffs()
    if not diffs:  # before the running tests are fetched: those few alone would replace the whole index
        sys.exit(f"no diffs in {DIFFS}: run removals_refresh.py --all. The index is left as it is")
    runs = fishtest.load_cache()
    if "--no-running" not in sys.argv:
        try:
            live = [fishtest.slim(r) for r in fishtest.get("/active_runs").values()]
            diffs = fetch_diffs(live)
            runs += live
        except (OSError, FileNotFoundError) as e:
            print(f"running tests not fetched: {e}", file=sys.stderr)
    tests = collections.defaultdict(list)
    for r in runs:
        tests[diff_key(r)].append(r)
        tests[f'{r["user"]}/{r["branch"]}'].append(r)  # diffs fetched for an older cache are filed like this
    done = {} if "--rebuild" in sys.argv else load_index()
    new = stepped = in_search = 0
    with open(INDEX + ".tmp", "w") as f:
        for key, files in diffs.items():
            d = done.get(key)
            if not d and files:
                rs = sorted(tests.get(key, []), key=lambda r: (r["date"], r["id"]))
                base = rs[0].get("base", "") if rs else key.split("...")[0] if "..." in key else ""
                d = {"key": key, "ids": [r["id"] for r in rs], "user": rs[0]["user"] if rs else "",
                     "branch": rs[0]["branch"] if rs else "", "date": rs[0]["date"] if rs else ""}
                d.update(describe(files, base))
                new += 1
            if d:
                f.write(json.dumps(d) + "\n")
                sc = [w for w in d["where"] if w[0] == "search.cpp" and w[1] in ("search", "qsearch")]
                in_search += len(sc)
                stepped += sum(bool(w[2]) for w in sc)
    os.replace(INDEX + ".tmp", INDEX)
    index = load_index()
    acts = collections.Counter(d["action"] for d in index.values())
    print(f"{len(index)} diffs described ({new} new), {sum(not f for f in diffs.values())} diffs are gone from GitHub")
    print(f"  step known for {stepped} of {in_search} places in search() and qsearch()"
          + ("" if stepped > in_search / 2 else " - set SF_REPO to a clone with upstream's master for the rest"))
    print("  " + ", ".join(f"{a} {n}" for a, n in acts.most_common())
          + f"; coarse {sum(d['coarse'] for d in index.values())}")
