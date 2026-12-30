#!/usr/bin/env bash
# Counters from games that end the way Fishtest's end: fastchess plays a counter build against itself with
# Fishtest's book, colour-swapped pairs, its draw rule and no resign rule.
# Usage: fc.sh NAME GAMES [SEED [FASTCHESS OPTION]...]      (cnt.sh NAME EDIT.py first)
#   EDIT.py must also print the counters after every move. Right before
#   "main_manager()->updates.onBestmove(bestmove, ponder);" in search.cpp put
#       dbg_mean_of(i64(threads.nodes_searched()), 31);   // optional: gives rates per million nodes
#       dbg_print();
#   Every engine process plays one side of one game and writes its counters to its own file; fcsum.py
#   adds them up. The same SEED gives the same openings. An odd GAMES is rounded up: openings come in pairs.
#   SF_TC=10+0.1   SF_HASH=16   SF_CONCURRENCY=4    games at once
#   SF_NODES=20000     fixed nodes per move instead of a clock
#   SF_MINUTES=35      stop after that many minutes and count what was played
# Holds $SF_LAB/sandbox.lock: clocked games and a sandbox match would slow each other down.
# Exit: 0, or fastchess's exit code if it failed (the games played until then are still summed), or 1 if
#   there was nothing to count.
set -euo pipefail
source "$(dirname "$0")/common.sh"

usage="usage: fc.sh NAME GAMES [SEED [FASTCHESS OPTION]...]"
[[ $# -ge 2 && $2 =~ ^[1-9][0-9]*$ && ${3:-0} =~ ^[0-9]+$ ]] || die "$usage"
for v in SF_NODES SF_MINUTES SF_CONCURRENCY SF_HASH; do
  [[ ${!v:-1} =~ ^[1-9][0-9]*$ ]] || die "$usage   ($v must be a whole number above 0, not \"${!v}\")"
done
vmem=$(ulimit -v)   # KB per process; a lower limit of the shell stays
if [[ $vmem == unlimited || $vmem -gt 6000000 ]]; then ulimit -v 6000000; fi
games=$((($2 + 1) / 2 * 2))
seed=${3:-$RANDOM}
src=$C/cnt/$1/src
book=$LAB/books/UHO_Lichess_4852_v1.epd
[[ -x $LAB/bin/fastchess && -f $book ]] || die "no fastchess or no book in $LAB: run setup-lab.sh first"
[[ -x $src/stockfish ]] || die "no counter build $1: run cnt.sh $1 EDIT.py first"
# A new tree starts with the base's own binary in it, so a failed build would play without counters.
[[ $src/stockfish -nt $src/search.cpp ]] || die "the last build of $1 failed, run cnt.sh again"
[[ $(grep -c 'dbg_print();' "$src/search.cpp") -gt $(grep -c 'dbg_print();' "$C/base/src/search.cpp") ]] ||
  die "no dbg_print(); before bestmove in $1, see the top of fc.sh"
(cd "$src" && check_nodes d13)
if [[ -n ${SF_NODES:-} ]]; then limit=(tc=inf nodes="$SF_NODES"); else limit=(tc="${SF_TC:-10+0.1}"); fi

R=$C/fc/$(date +%Y%m%d-%H%M%S)-$1-s$seed
mkdir -p "$C/fc"
mkdir "$R" "$R/cnt"
cp "$src/stockfish" "$R/stockfish"   # our own copy: the tree can be rebuilt while we play
cat >"$R/engine.sh" <<SH
#!/bin/sh
exec "$R/stockfish" 2>"\$(mktemp "$R/cnt/\$\$.XXXXXX")"
SH
chmod +x "$R/engine.sh"

exec 9>"$LAB/sandbox.lock"
if ! flock -n 9; then
  echo "Sandbox busy with a match; waiting in line..."
  flock 9
fi
echo "Playing $games games at ${limit[*]}, seed $seed. Progress: $R/fastchess.log"
cd "$R"   # fastchess writes its files to the working dir
cap=()
if [[ -n ${SF_MINUTES:-} ]]; then cap=(timeout --foreground -s INT -k 60 "${SF_MINUTES}m"); fi
status=0
${cap[@]+"${cap[@]}"} "$LAB/bin/fastchess" \
  -engine cmd="$R/engine.sh" name=a -engine cmd="$R/engine.sh" name=b \
  -each proto=uci "${limit[@]}" option.Hash="${SF_HASH:-16}" option.Threads=1 restart=on \
  -openings file="$book" format=epd order=random -srand "$seed" -repeat -games 2 -rounds $((games / 2)) \
  -concurrency "${SF_CONCURRENCY:-4}" -startup-ms 120000 -recover -draw movenumber=34 movecount=8 score=20 \
  -ratinginterval 0 -scoreinterval 0 -pgnout file="$R/games.pgn" "${@:4}" \
  >"$R/fastchess.log" 2>&1 || status=$?   # keeps the lock too, so it holds if only this script is killed
rm -f "$R/stockfish"
if [[ -n ${SF_MINUTES:-} && $status -eq 124 ]]; then
  echo "stopped after $SF_MINUTES min"
  status=0
fi
if [[ $status -ne 0 ]]; then
  echo "fastchess failed (exit $status), the end of $R/fastchess.log:" >&2
  tail -n 5 "$R/fastchess.log" >&2
fi
python3 -I "$HERE/fcsum.py" "$R" || exit $((status ? status : 1))
exit "$status"
