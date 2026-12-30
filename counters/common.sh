# Shared by the scripts in this folder and by ../referee (sourced, not run).
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
REPO=${SF_REPO:-$HOME/Stockfish}
LAB=${SF_LAB:-$HOME/sf-lab}
C=$LAB/counters          # base/ = the built ref, cnt/ = one tree per counter build
FENS=$HERE/fens

die() { echo "$*" >&2; exit 1; }

need_base() { [[ -s $C/base/ref.json ]] || die "nothing in $C/base yet: run counters/setup.sh first"; }

# Copy the sources from one src dir over another. Only changed files are touched, so make stays fast.
sync_src() {
  rsync -rc --include='*/' --include='*.cpp' --include='*.h' --include='Makefile' --exclude='*' "$1/" "$2/"
}

# LTO makes every rebuild twice as slow and doesn't change the node count.
no_lto() {
  sed -i -E 's/-flto-partition=[a-z]+//g; s/-flto(=[a-z]+)?//g; s/-fwhole-program-vtables//g' "$1"
  if grep -n -e '-flto' "$1"; then die "could not take LTO out of $1"; fi
}

# Use a net we already have instead of downloading ~100 MB again.
cached_net() {
  local net
  for net in $(grep -oh 'nn-[0-9a-f]\{12\}\.nnue' "$1/evaluate.h" | sort -u); do
    if [[ -f $LAB/nets/$net && ! -f $1/$net ]]; then cp "$LAB/nets/$net" "$1/"; fi
  done
}

# tree NAME: private copy of the built base in cnt/NAME, with the base's sources put back.
tree() {
  need_base
  T=$C/cnt/$1
  if [[ ! -d $T ]]; then
    rm -rf "$T.tmp" && mkdir -p "$C/cnt" && cp -a "$C/base" "$T.tmp" && mv "$T.tmp" "$T"
  fi
  sync_src "$C/base/src" "$T/src"
  rm -f "$T"/src/*.err  # no results from the last run
}

# build [JOBS]: in the current src dir, lowest priority.
build() { nice -n 19 make -j"${1:-1}" build ARCH=native >make.log 2>&1; }

build_or_die() {
  build "$@" && return
  grep -n "error" make.log | head -20 >&2 || true
  die "build failed, full log: $PWD/make.log"
}

# run SET: search one position set with ./stockfish, one thread. Report goes to SET.err.
run() {
  local args
  case $1 in
    d13)   args=(bench) ;;
    d16)   args=(bench 16 1 16) ;;
    g500)  args=(bench 16 1 11 "$FENS/g500.fen" depth) ;;
    games) args=(bench 16 1 9 "$FENS/games.fen" depth) ;;
  esac
  nice -n 19 ./stockfish "${args[@]}" >/dev/null 2>"$1.err" || die "stockfish failed on $1, see $PWD/$1.err"
  [[ -n $(nodes "$1") ]] || die "no node count for $1, see $PWD/$1.err"
}

# Node count of a finished run, and the base's count for the same set.
nodes() { awk -F: '/^Nodes searched/ { gsub(/ /, "", $2); v = $2 } END { print v }' "$1.err"; }
base_nodes() { sed -n -E "s/.*\"$1\": ([0-9]+).*/\1/p" "$C/base/ref.json"; }

# Counters must only watch: same node counts as the base, or the numbers are worthless.
check_nodes() {
  local s bad=0
  for s; do
    [[ $(nodes "$s") == "$(base_nodes "$s")" ]] && continue
    echo "MISMATCH on $s: $(nodes "$s") nodes, base $(base_nodes "$s"). The edit changed the search, numbers are invalid."
    bad=1
  done
  if [[ $bad -ne 0 ]]; then exit 3; fi
  echo "node counts equal the base's: OK"
}
