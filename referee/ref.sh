#!/usr/bin/env bash
# Node referee: build it with up to 10 rules and judge them on two position sets. No games.
# Usage: ref.sh TAG RULES.inc [SWITCHES.py]      (../counters/setup.sh first, on the base you judge)
#   Result on screen and in $SF_LAB/referee/TAG/result.txt. Writing rules, reading this: README.md
# Env: REF_SETS ("fit conf"), REF_NODES (160000 per position), REF_JOBS (6 compile jobs),
#      REF_LO / REF_HI (8 / 12, depth of the judged nodes)
# Exit: 3 if a rule leaks into the normal search.
set -euo pipefail
export REF_HOME=$(cd "$(dirname "$0")" && pwd)
source "$REF_HOME/../counters/common.sh"

[[ $# -eq 2 || $# -eq 3 ]] || die "usage: ref.sh TAG RULES.inc [SWITCHES.py]"
[[ $1 =~ ^[A-Za-z0-9_-]+$ ]] || die "TAG: letters, digits, _ and - only"
rules=$(realpath "$2")
switches=$(realpath "${3:-$REF_HOME/e_ref.py}")
[[ -f $rules && -f $switches ]] || die "rules or switches file not found"
need_base

out=$LAB/referee/$1      # replaced on every run
rm -rf "$out" && mkdir -p "$out"
trap 'rm -rf "$out/tree"' EXIT
cp -a "$C/base" "$out/tree"
python3 -I "$switches" "$out/tree/src" "$rules" || exit 1  # it says which line it did not find
cd "$out/tree/src"
build_or_die "${REF_JOBS:-6}"
cd "$out"
mv tree/src/stockfish .
rm -rf tree

# The referee also judges nodes during this bench, so an equal node count means a clean rollback.
PROBE_OUT=bench.ref REF_SHIFT=5 nice -n 19 ./stockfish bench >/dev/null 2>bench.err || die "bench failed, see $out/bench.err"
rm -f bench.ref
grep PROBE bench.err || die "the referee judged nothing during bench"
echo "bench $(nodes bench), base $(base_nodes d13) (must be equal)"
if [[ $(nodes bench) != "$(base_nodes d13)" ]]; then
  echo "STOP: a rule leaks into the normal search" >&2
  exit 3
fi
cp "$rules" "$out/rules.inc"  # for force.sh

judge() {
  local s q pids sets=(${REF_SETS:-fit conf})
  for s in "${sets[@]}"; do
    pids=()
    for q in 0 1 2 3; do
      awk -v q=$q 'NR % 4 == q' "$REF_HOME/$s.fen" >"$s.$q.fen"
      PROBE_OUT=$s.$q.ref REF_SHIFT=2 PROBE_SEED=$((q + 11)) nice -n 19 ./stockfish \
        bench 16 1 "${REF_NODES:-160000}" "$s.$q.fen" nodes >/dev/null 2>"$s.$q.err" &
      pids+=($!)
    done
    for q in "${pids[@]}"; do wait "$q" || die "a referee run failed, see $out/$s.*.err"; done
    echo "== $s"
    python3 -I "$REF_HOME/ref_an.py" "$rules" "$s".?.ref
  done
  if [[ ${#sets[@]} -gt 1 ]]; then
    echo "== all sets"
    python3 -I "$REF_HOME/ref_an.py" "$rules" ./*.?.ref
  fi
}
judge | tee result.txt
