#!/usr/bin/env bash
# Bench a branch or a work in progress with one thread, next to the base. No PGO, no LTO, same number.
# Usage: wtbench.sh REF|DIR [full]      (setup.sh first)
#   REF   any git ref of SF_REPO
#   DIR   a Stockfish checkout or its src dir, uncommitted changes included
#   full  also 4,784 game positions at depth 9 and 150 positions with MultiPV 3
# The binary stays in $SF_LAB/counters/cnt/wt-NAME/src/stockfish.
set -euo pipefail
source "$(dirname "$0")/common.sh"

[[ $# -eq 1 || ( $# -eq 2 && $2 == full ) ]] || die "usage: wtbench.sh REF|DIR [full]"
what=$1
full=${2:-}
need_base

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
if [[ -f $what/src/search.cpp ]]; then
  src=$(realpath "$what/src")
elif [[ -f $what/search.cpp ]]; then
  src=$(realpath "$what")
else
  sha=$(git -C "$REPO" rev-parse --verify --quiet "$what^{commit}") || die "not a ref of $REPO and not a source dir: $what"
  git -C "$REPO" archive "$sha" src | tar -x -C "$tmp"
  src=$tmp/src
fi
# The branch's own Makefile (it may add a file), also without LTO.
mkdir "$tmp/clean"
sync_src "$src" "$tmp/clean"
no_lto "$tmp/clean/Makefile"

T=$C/cnt/wt-${what//[^A-Za-z0-9._-]/_}
if [[ ! -d $T ]]; then rm -rf "$T.tmp"; cp -a "$C/base" "$T.tmp"; mv "$T.tmp" "$T"; fi
sync_src "$tmp/clean" "$T/src"
cd "$T/src"
cached_net .
build_or_die
echo "warnings: $(grep -c "warning" make.log || true)"

show() { printf '%-28s %10s   base %10s\n' "$1" "$2" "$3"; }
run d13;  show "bench" "$(nodes d13)" "$(base_nodes d13)"
run d16;  show "bench 16 1 16" "$(nodes d16)" "$(base_nodes d16)"
run g500; show "500 positions, depth 11" "$(nodes g500)" "$(base_nodes g500)"
if [[ -n $full ]]; then
  run games; show "4784 positions, depth 9" "$(nodes games)" "$(base_nodes games)"
  mpv() {
    printf 'setoption name MultiPV value 3\nbench 16 1 9 %s depth\nquit\n' "$FENS/g150.fen" |
      nice -n 19 "$1" 2>&1 >/dev/null | awk '/^Nodes searched/ { print $4 }'
  }
  show "150 positions, MultiPV 3" "$(mpv ./stockfish)" "$(mpv "$C/base/src/stockfish")"
fi
echo "binary: $T/src/stockfish"
