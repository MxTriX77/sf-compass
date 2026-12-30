#!/usr/bin/env bash
# Same as cx.sh, but with Stockfish's own counters (dbg_hit_on, dbg_mean_of, dbg_stdev_of, ...).
# Usage: cnt.sh NAME EDIT.py [extra]      (setup.sh first; EDIT.py: start from e_exact2.py)
#   Prints the final counters of bench, bench 16 1 16 and 500 game positions at depth 11.
#   extra: also 4,784 game positions at depth 9.
# Exit: 3 if the edit changed the search.
set -euo pipefail
source "$(dirname "$0")/common.sh"

[[ $# -eq 2 || ( $# -eq 3 && $3 == extra ) ]] || die "usage: cnt.sh NAME EDIT.py [extra]"
edit=$(realpath "$2")
[[ -f $edit ]] || die "edit script not found: $2"
sets=(d13 d16 g500)
if [[ $# -eq 3 ]]; then sets+=(games); fi
tree "$1"
python3 -I "$edit" "$T/src" || die "edit failed, nothing built"
cd "$T/src"
build_or_die
for s in "${sets[@]}"; do
  echo "--- $s"
  run "$s"
  # The last value of each counter.
  awk '/^(Hit|Mean|Stdev|Extremity|Correl\.) #[0-9]+:/ { k = $1 " " $2; if (!(k in v)) o[++n] = k; v[k] = $0 }
       /^Nodes searched/ { for (i = 1; i <= n; i++) print v[o[i]]; print; exit }' "$s.err"
done
check_nodes "${sets[@]}"
