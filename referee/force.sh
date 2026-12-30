#!/usr/bin/env bash
# Translation check: does rule N do what the patch does?
# Benches the referee's own program with rule N switched on everywhere, next to base + patch.
# Equal node counts = same patch.
# Usage: force.sh TAG N PATCH.diff | PATCHED_BINARY
#   TAG: a finished ref.sh run on this base. N: the rule number.
# Prints both counts and SAME, SAME-NOBITE (equal, but also equal to the base's: this proves nothing) or
# DIFFERENT. If bench at depth 13 can't tell patch and base apart, it asks bench 16 1 16 as well.
# Env: REF_JOBS (4 compile jobs)
# Exit: 0 SAME or SAME-NOBITE, 1 DIFFERENT, 2 could not check.
set -euo pipefail
source "$(dirname "$0")/../counters/common.sh"
die() { echo "force.sh: $*" >&2; exit 2; }
[[ $# -eq 3 && $2 =~ ^[0-9]+$ ]] || die "usage: force.sh TAG N PATCH.diff|BINARY"
[[ -f $3 ]] || die "no such file: $3"
need_base
out=$LAB/referee/$1 n=$2 patch=$(realpath "$3")
[[ -x $out/stockfish && -f $out/rules.inc ]] || die "no finished build in $out, run ref.sh first"
grep -q "^//P $n " "$out/rules.inc" || die "no rule $n in $out/rules.inc"
W=$out/force-$n
rm -rf "$W" && mkdir -p "$W"
trap 'rm -rf "$W/tree" "$W/patched"' EXIT

if [[ $patch == *.diff || $patch == *.patch ]]; then
  cp -a "$C/base" "$W/tree"
  (cd "$W/tree" && env -u GIT_DIR -u GIT_WORK_TREE GIT_CEILING_DIRECTORIES="$W" git apply --whitespace=nowarn "$patch") 2>"$W/apply.err" ||
    die "patch does not apply: $(head -1 "$W/apply.err")"
  if diff -rq "$C/base/src" "$W/tree/src" >/dev/null; then die "the patch changed nothing"; fi
  (cd "$W/tree/src" && build "${REF_JOBS:-4}") ||
    { cp "$W/tree/src/make.log" "$W/"; die "base + patch does not build, see $W/make.log"; }
  mv "$W/tree/src/stockfish" "$W/patched"
  rm -rf "$W/tree"
  patch=$W/patched
fi
count() {  # count PROGRAM RULE BENCH-ARGS...
  local p=$1 r=$2; shift 2
  PROBE_POL=$r nice -n 19 "$p" bench "$@" 2>&1 >/dev/null | awk -F: '/^Nodes searched/ { gsub(/ /, "", $2); print $2 }'
}
for args in "" "16 1 16"; do
  count "$out/stockfish" "$n" $args >"$W/f" & a=$!
  count "$patch" 0 $args >"$W/p" & b=$!
  count "$C/base/src/stockfish" 0 $args >"$W/b" & c=$!
  wait $a && wait $b && wait $c || die "a bench failed"
  f=$(<"$W/f") p=$(<"$W/p") b0=$(<"$W/b")
  [[ -n $f && -n $p && -n $b0 ]] || die "a bench gave no node count"
  echo "bench ${args:-13}: rule $n $f, base + patch $p, base $b0"
  [[ $f == "$p" ]] || { echo DIFFERENT; exit 1; }
  [[ $p == "$b0" ]] || { echo SAME; exit 0; }
done
echo SAME-NOBITE
