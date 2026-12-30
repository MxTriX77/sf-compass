#!/usr/bin/env python3
"""Four quick readings of a patch against its base, no games.

  signals.py CASE... [--jobs N]

CASE is a folder with two files: base (a commit id of SF_REPO) and patch.diff. Builds both sides
without PGO and LTO, searches the same positions with each, and writes CASE/signals.json, one JSON
line per reading (grade.py reads them as they are). The screen only shows progress and times.
  A1  deep agreement: how much more often the patch's move is the move of a longer base search,
      and moves_differ, the number of positions where patch and base chose different moves
  A2  mates found, patch minus base, on the positions of ../mate
  A3  tree size: mean log of nodes patch / nodes base at equal depth
  A4  log of bench nodes patch / bench nodes base, and same_binary, if the patch changed nothing at all

One search thread and a cleared engine per position, node and depth limits only, so load on the PC and
the number of workers (--jobs, default 4) change the time and nothing else.

Made to be left alone for a day. Run it again after it was stopped and it goes on: finished cases are
skipped, unless their files or the numbers below changed. A case that can't be done gets its readings as
null with the reason, the others go on, and the next run tries it again. To stop: Ctrl-C or kill PID.

The base's build and searches are kept in $SF_LAB/grade/bin/COMMIT, ~270 MB each. Delete what you don't
need. The nets of the base must be in $SF_LAB/nets, nothing is ever downloaded.
"""
import concurrent.futures as cf
import contextlib
import fcntl
import filecmp
import glob
import hashlib
import json
import math
import os
import random
import re
import resource
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time

A1_POSITIONS = 4000
A1_NODES = 12500  # per move, for both sides
A1_JUDGE = 8      # the judge is the base with this many times the nodes
A1_WARM = 20000   # nodes the judge spends on another position first, see agreement()
A2_NODES = 100000
A3_DEPTH = 11
HASH = 16
SEED = "20261229:a1-positions"
SIGNALS = ["A1", "A2", "A3", "A4"]
PATIENCE = 1800      # seconds until an engine that says nothing counts as hanging
MEMORY = 6 << 30     # no process gets more
ENGINE = ["prlimit", f"--as={3 << 30}", "nice", "-n", "19"]

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO = os.path.expanduser(os.environ.get("SF_REPO", "~/Stockfish"))
LAB = os.path.expanduser(os.environ.get("SF_LAB", "~/sf-lab"))
BIN, WT = LAB + "/grade/bin", LAB + "/grade/wt"


class Failed(Exception):
    """This case can't be done. The others can."""


@contextlib.contextmanager
def lock(name):
    # The kernel drops it when the process ends, however it ends. The empty file stays and means nothing.
    with open(f"{LAB}/grade/{name}.lock", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


@contextlib.contextmanager
def scratch():
    """A folder that goes away with the run. One left by a run that was killed goes away here."""
    with lock("scratch"):
        for old in glob.glob(WT + "/signals-*"):
            with open(old + "/lock", "w") as f, contextlib.suppress(BlockingIOError):
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                shutil.rmtree(old)
        tmp = tempfile.mkdtemp(prefix="signals-", dir=WT)
        mine = open(tmp + "/lock", "w")
        fcntl.flock(mine, fcntl.LOCK_EX)
    try:
        yield tmp
    finally:
        with lock("scratch"):
            shutil.rmtree(tmp, ignore_errors=True)
        mine.close()


def write(path, text):
    """All of the file or none of it, even if the power goes."""
    with open(path + ".tmp", "w") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(path + ".tmp", path)


def build(tree):
    env = dict(os.environ, SOURCE_DATE_EPOCH="0")  # the build date is in the binary, see same_binary
    with lock("build"), open(tree + "/make.log", "w+") as log:  # one build at a time
        p = subprocess.run(["nice", "-n", "19", "make", f"-j{jobs}", "build", "ARCH=native"],
                           cwd=tree + "/src", env=env, stdout=log, stderr=subprocess.STDOUT)
        if p.returncode:
            log.seek(0)
            raise Failed("build failed: " + " | ".join([l.strip() for l in log if "rror" in l][:5]))


def link_nets(src):
    """Point the tree at the nets we have."""
    with open(src + "/evaluate.h") as f:
        nets = sorted(set(re.findall(r"nn-[0-9a-f]{12}\.nnue", f.read())))
    if not nets:
        raise Failed("no net name in evaluate.h")
    for net in nets:
        path = f"{LAB}/nets/{net}"
        if not os.path.exists(path):
            raise Failed(f"net {net} is not in {LAB}/nets")
        with open(path, "rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest()[:12] != net[3:15]:
                raise Failed(f"{path} is broken: its checksum is not its name")
        os.symlink(path, f"{src}/{net}")


def build_base(sha, home):
    with scratch() as tmp:
        tree = tmp + "/tree"
        os.mkdir(tree)
        archive = subprocess.run(["git", "-C", REPO, "archive", sha, "src", "scripts"], check=True, capture_output=True)
        subprocess.run(["tar", "-x", "-C", tree], input=archive.stdout, check=True)
        link_nets(tree + "/src")
        with open(tree + "/scripts/net.sh", "w") as f:  # make's download step
            f.write("exit 0\n")
        with open(tree + "/src/Makefile") as f:
            makefile = f.read()
        with open(tree + "/src/Makefile", "w") as f:
            f.write(re.sub(r"-flto-partition=[a-z]+|-flto(=[a-z]+)?|-fwhole-program-vtables", "", makefile))
        build(tree)
        os.sync()  # what is in bin/ is complete, always
        os.rename(tree, home)


def build_patch(home, tree, patch):
    subprocess.run(["cp", "-a", home, tree], check=True)  # make only rebuilds what the patch touches
    # Inside a git repository git apply would skip the files without a word, so don't let it find one.
    env = dict(os.environ, GIT_CEILING_DIRECTORIES=os.path.dirname(tree))
    p = subprocess.run(["git", "apply", patch], cwd=tree, env=env, capture_output=True, text=True)
    if p.returncode:
        raise Failed("the patch does not apply: " + " | ".join(p.stderr.splitlines()[:3]))
    build(tree)


class Engine:
    def __init__(self, binary):
        self.p = subprocess.Popen([*ENGINE, binary], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                                  bufsize=1)
        self.ask("uci", "uciok")
        self.p.stdin.write(f"setoption name Hash value {HASH}\n")

    def ask(self, command, answer):
        """Send a command and return the lines up to the answer, split into words."""
        watchdog = threading.Timer(PATIENCE, self.p.kill)
        watchdog.start()
        try:
            self.p.stdin.write(command + "\n")
            lines = []
            while not lines or lines[-1][:1] != [answer]:
                line = self.p.stdout.readline()
                if not line:
                    raise BrokenPipeError
                lines.append(line.split())
            return lines
        except BrokenPipeError:
            raise Failed("engine died or hung on: " + " ".join(command.split())) from None
        finally:
            watchdog.cancel()

    def search(self, fen, go, warm):
        """[best move, score kind, score, nodes]. warm: a position to search first, or None."""
        self.ask("ucinewgame\nisready", "readyok")
        if warm:
            self.ask(f"position fen {warm}\ngo nodes {A1_WARM}", "bestmove")
        kind = score = nodes = None
        lines = self.ask(f"position fen {fen}\ngo {go}", "bestmove")
        for t in lines:
            if t[:1] == ["info"] and "score" in t and "multipv" in t:  # no multipv: the game is over
                kind, score = t[t.index("score") + 1], int(t[t.index("score") + 2])
                nodes = int(t[t.index("nodes") + 1])
        return [lines[-1][1], kind, score, nodes]


def searches(binary, fens, go, warm=False):
    """Engine.search() for every position, spread over the workers. warm: the next position goes first."""
    out, todo = [None] * len(fens), list(enumerate(fens))

    def work():
        engine = Engine(binary)
        try:
            while todo:
                try:
                    i, fen = todo.pop()
                except IndexError:  # another worker got the last one
                    break
                out[i] = engine.search(fen, go, fens[(i + 1) % len(fens)] if warm else None)
        finally:
            with contextlib.suppress(subprocess.TimeoutExpired):
                engine.p.communicate("quit\n", timeout=60)
            engine.p.kill()

    with cf.ThreadPoolExecutor(jobs) as pool:
        try:
            for f in cf.as_completed([pool.submit(work) for _ in range(jobs)]):
                f.result()
        except BaseException:  # nothing left to do for the other workers
            todo.clear()
            raise
    return out


def bench(binary):
    p = subprocess.run([*ENGINE, binary, "bench"], capture_output=True, text=True, timeout=PATIENCE)
    nodes = re.search(r"^Nodes searched\s*: (\d+)", p.stderr, re.M)
    if p.returncode or not nodes:
        raise Failed("bench failed: " + " | ".join(p.stderr.splitlines()[-3:]))
    return int(nodes[1])


def cached(path, f, *args):
    """f(*args), or what it returned last time."""
    if not os.path.exists(path):
        write(path, json.dumps(f(*args)))
    with open(path) as file:
        return json.load(file)


def base_searches(home, fens, go, warm=False):
    key = hashlib.md5(json.dumps([fens, go, HASH] + [A1_WARM] * warm).encode()).hexdigest()[:12]
    return cached(f"{home}/{go.replace(' ', '-')}-{key}.json", searches, home + "/src/stockfish", fens, go, warm)


def timed(what, f, *args):
    def cpu():
        return sum(os.times()[:4])
    wall, before = time.monotonic(), cpu()
    out = f(*args)
    print(f"{what:22} {time.monotonic() - wall:7.1f} s  cpu {cpu() - before:7.1f} s", flush=True)
    return out


def read_fens(path):
    with open(f"{ROOT}/{path}") as f:
        return [l.strip() for l in f if l.strip()]


def mean_se(x):
    m = sum(x) / len(x)
    return m, math.sqrt(sum((v - m) ** 2 for v in x) / (len(x) - 1) / len(x))


def agreement(base, patch, judge):
    """How much more often the patch has the judge's move.

    A judge that starts from a cleared engine is just the base's own search carried on, and sides with the
    base: the same binary with warm tables, no patch at all, reads -6.8% +- 0.8 against it. So the judge
    searches another position first. Against that one the same test reads -0.6% +- 0.7.
    """
    b = [x[0] == j[0] for x, j in zip(base, judge)]
    p = [x[0] == j[0] for x, j in zip(patch, judge)]
    value, se = mean_se([y - x for x, y in zip(b, p)])
    return dict(value=value, se=se, positions=len(judge), moves_differ=sum(x[0] != y[0] for x, y in zip(base, patch)),
                base_agrees=sum(b), patch_agrees=sum(p),
                patch_won=sum(y > x for x, y in zip(b, p)), base_won=sum(x > y for x, y in zip(b, p)))


def mates(base, patch):  # counted like ../mate/matecmp.py
    n = dict(base=0, patch=0, gained=0, lost=0, shorter=0, longer=0)
    for (_, a_kind, a, _), (_, b_kind, b, _) in zip(base, patch):
        a_mate, b_mate = a_kind == "mate", b_kind == "mate"
        n["base"] += a_mate
        n["patch"] += b_mate
        n["gained"] += b_mate and not a_mate
        n["lost"] += a_mate and not b_mate
        if a_mate and b_mate and (a > 0) == (b > 0):
            n["shorter"] += abs(b) < abs(a)
            n["longer"] += abs(b) > abs(a)
    return dict(value=n["patch"] - n["base"], positions=len(base), **n)


def tree_size(base, patch):
    logs = [math.log(y[3] / x[3]) for x, y in zip(base, patch) if x[3] and y[3]]
    value, se = mean_se(logs)
    return dict(value=value, se=se, positions=len(logs))


def positions():
    games = [l for l in read_fens("counters/fens/games.fen") if int(l.split()[4]) < 80]  # no 50-move shuffling
    random.Random(SEED).shuffle(games)
    return games[:A1_POSITIONS], read_fens("mate/matecand.fen"), read_fens("counters/fens/g500.fen")


def inputs(case):
    """Changes with everything the readings of a case depend on."""
    files = []
    for name in ("base", "patch.diff"):
        with open(f"{case}/{name}") as f:
            files.append(f.read())
    numbers = [A1_POSITIONS, A1_NODES, A1_JUDGE, A1_WARM, A2_NODES, A3_DEPTH, HASH]
    return hashlib.md5(json.dumps([files, numbers, positions()]).encode()).hexdigest()[:12]


def finished(case):
    try:
        with open(case + "/signals.json") as f:
            rows = [json.loads(l) for l in f]
        return ([r["signal"] for r in rows] == SIGNALS and all(r["value"] is not None for r in rows)
                and {r["inputs"] for r in rows} == {inputs(case)})
    except (OSError, ValueError, KeyError, TypeError):
        return False


def read_case(case):
    games, decisive, mixed = positions()
    short, long = f"nodes {A1_NODES}", f"nodes {A1_NODES * A1_JUDGE}"
    budget, depth = f"nodes {A2_NODES}", f"depth {A3_DEPTH}"
    with open(case + "/base") as f:
        ref = f.read().strip()
    p = subprocess.run(["git", "-C", REPO, "rev-parse", "--verify", ref + "^{commit}"], capture_output=True, text=True)
    if p.returncode:
        raise Failed(f"base {ref} is not a commit of {REPO}")
    sha = p.stdout.strip()

    home = f"{BIN}/{sha[:12]}"
    with lock(f"bin/{sha[:12]}"):  # a second run on the same base waits and takes the results
        if not os.path.exists(home):
            timed("base build", build_base, sha, home)
        base1 = timed("A1 base", base_searches, home, games, short)
        judge = timed("A1 judge", base_searches, home, games, long, True)
        base2 = timed("A2 base", base_searches, home, decisive, budget)
        base3 = timed("A3 base", base_searches, home, mixed, depth)
        base4 = timed("A4 base", cached, home + "/bench.json", bench, home + "/src/stockfish")
    with scratch() as tmp:
        tree = tmp + "/tree"
        timed("patch build", build_patch, home, tree, os.path.abspath(case + "/patch.diff"))
        binary = tree + "/src/stockfish"
        patch1 = timed("A1 patch", searches, binary, games, short)
        patch2 = timed("A2 patch", searches, binary, decisive, budget)
        patch3 = timed("A3 patch", searches, binary, mixed, depth)
        patch4 = timed("A4 patch", bench, binary)
        same = filecmp.cmp(binary, home + "/src/stockfish", shallow=False)

    return {
        "A1": dict(agreement(base1, patch1, judge), nodes=A1_NODES, judge_nodes=A1_NODES * A1_JUDGE),
        "A2": dict(mates(base2, patch2), nodes=A2_NODES),
        "A3": dict(tree_size(base3, patch3), depth=A3_DEPTH),
        "A4": dict(value=math.log(patch4 / base4), base=base4, patch=patch4, same_binary=same),
    }


def main(cases):
    failed, skipped = [], 0
    for n, case in enumerate(cases, 1):
        name = os.path.basename(os.path.abspath(case))
        if finished(case):
            skipped += 1
            continue
        print(f"== {name} ({n} of {len(cases)}) {time.strftime('%F %T', time.gmtime())} UTC", flush=True)
        stamp = reason = None
        try:
            stamp, readings = inputs(case), timed("all", read_case, case)
        except Exception as e:  # whatever it is, the other cases go on
            reason = str(e) if isinstance(e, Failed) else f"{type(e).__name__}: {e}"
            readings = {s: dict(value=None, reason=reason) for s in SIGNALS}
        lines = [json.dumps(dict(case=name, signal=s, **readings[s], inputs=stamp)) for s in SIGNALS]
        try:
            write(case + "/signals.json", "\n".join(lines) + "\n")
        except OSError as e:
            reason = reason or f"can't write signals.json, {e.strerror}"
        if reason:  # the readings themselves stay off the screen: who looks at a run may have to stay blind
            failed.append(name)
            print("FAILED:", reason, flush=True)
    done = len(cases) - len(failed) - skipped
    print(f"{len(cases)} cases: {done} done, {len(failed)} failed, {skipped} skipped (finished before)"
          + (f". Failed: {' '.join(failed)}" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    args = sys.argv[1:]
    jobs = 4
    if "--jobs" in args[:-1]:
        i = args.index("--jobs")
        jobs = int(args[i + 1]) if args[i + 1].isdigit() else 0
        del args[i:i + 2]
    if not args or not jobs or any(a.startswith("-") for a in args):
        sys.exit(__doc__)
    if strangers := [a for a in args if not os.path.isdir(a)]:
        sys.exit(f"not a folder: {' '.join(strangers)}")
    for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):  # clean up on the way out
        if signal.getsignal(s) != signal.SIG_IGN:  # nohup
            signal.signal(s, lambda *_: sys.exit("stopped"))
    hard = resource.getrlimit(resource.RLIMIT_AS)[1]
    if hard == resource.RLIM_INFINITY or hard > MEMORY:
        resource.setrlimit(resource.RLIMIT_AS, (MEMORY, MEMORY))
    os.makedirs(BIN, exist_ok=True)
    os.makedirs(WT, exist_ok=True)
    sys.exit(main(args))
