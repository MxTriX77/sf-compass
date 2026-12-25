#!/usr/bin/env bash
# Local filter: play <patch> against <base> and print a verdict.
# Usage: sandbox.sh <base-ref> <patch-ref> [--same-ok] [--deep | --direction]   (run inside WSL)
#   default      quick run: does the patch look broken or clearly worse?   ~80 min
#   --deep       deep run: does the patch look like a real gain?           up to ~11 h
#   --direction  base = "minus" variant, patch = "plus" variant: which way should the change go?
# On a busy PC or on battery:
#   SF_NODES=20000     fixed nodes per move instead of a clock. Load can't touch the result, but it is
#                      blind to speed, so never use it for a speedup
#   SF_MINUTES=35      stop after that many minutes, verdict from the games played
#   SF_RESUME=<dir>    continue a match that died (its folder in $SF_LAB/runs); give the same refs,
#                      options and settings as the first time
# Another book, or tablebases:
#   SF_BOOK=<file>     openings from this .epd or .pgn instead of Fishtest's book, e.g. an endgame
#                      book for a patch that only matters late
#   SF_TB=<dir>        both engines get these Syzygy tables (SyzygyPath)
# Only one match runs at a time; other callers wait in line (flock).
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
BUILD=$HERE/build.sh
LAB=${SF_LAB:-$HOME/sf-lab}

usage="usage: sandbox.sh <base-ref> <patch-ref> [--same-ok] [--deep | --direction]"
if [[ $# -lt 2 ]]; then echo "$usage" >&2; exit 1; fi
base_ref=$1
patch_ref=$2
shift 2
same_ok=0
mode=quick
for arg in "$@"; do
  case $arg in
    --same-ok) same_ok=1 ;;
    --deep)      [[ $mode == quick ]] || { echo "$usage" >&2; exit 1; }; mode=deep ;;
    --direction) [[ $mode == quick ]] || { echo "$usage" >&2; exit 1; }; mode=direction ;;
    *) echo "$usage" >&2; exit 1 ;;
  esac
done

# Presets per mode (nElo bounds, game cap); environment variables still win.
case $mode in
  quick)     d_elo0=-8; d_elo1=0; d_games=4000 ;;   # [-8, 0] nElo ~ [-4, 0] Elo; ~80 min
  deep)      d_elo0=0;  d_elo1=3; d_games=32000 ;;  # gainer filter; ~11 h
  direction) d_elo0=-5; d_elo1=5; d_games=4000 ;;   # symmetric: which side is better
esac
TC=${SF_TC:-5+0.05}                    # half of Fishtest STC (10+0.1): ~2x the games per hour
HASH=${SF_HASH:-16}
CONCURRENCY=${SF_CONCURRENCY:-14}      # 16 threads minus 2 for the rest of the PC
MAX_GAMES=${SF_MAX_GAMES:-$d_games}    # ~3000 games/h (calibrated, see README)
ELO0=${SF_ELO0:-$d_elo0}               # nElo, the same Elo model Fishtest uses
ELO1=${SF_ELO1:-$d_elo1}
NODES=${SF_NODES:-}
MINUTES=${SF_MINUTES:-}
RESUME=${SF_RESUME:-}
BOOK=${SF_BOOK:-$LAB/books/UHO_Lichess_4852_v1.epd}
TB=${SF_TB:-}
[[ -f $BOOK ]] || { echo "no book at $BOOK" >&2; exit 1; }
tb=()
if [[ -n $TB ]]; then
  compgen -G "$TB/*.rtbw" >/dev/null || { echo "no Syzygy tables (*.rtbw) in $TB" >&2; exit 1; }
  tb=(option.SyzygyPath="$TB")
fi
if [[ -n $NODES ]]; then limit=(tc=inf nodes="$NODES"); limit_txt="$NODES nodes per move"
else limit=(tc="$TC"); limit_txt="$TC"; fi

base_out=$(bash "$BUILD" "$base_ref")
patch_out=$(bash "$BUILD" "$patch_ref")
read -r base_bin base_bench <<<"$base_out"
read -r patch_bin patch_bench <<<"$patch_out"
echo "base : $base_ref  bench $base_bench"
echo "patch: $patch_ref  bench $patch_bench"
if [[ $base_bench == "$patch_bench" && $same_ok -eq 0 ]]; then
  echo "VERDICT: SKIP - same bench, so the patch does not change how the engine plays."
  echo "Non-functional change: measure speed instead of Elo."
  exit 2
fi

if [[ -n $RESUME ]]; then
  run=$(realpath "$RESUME")
  # A killed match resumes fine. A power cut can leave the file empty, then only a new run helps.
  python3 -I -c 'import json, sys; json.load(open(sys.argv[1]))["stats"]' "$run/config.json" 2>/dev/null ||
    { echo "nothing to resume in $run (no config.json, or it was cut off)" >&2; exit 1; }
else
  run="$LAB/runs/$(date +%Y%m%d-%H%M%S)-${patch_ref//[^A-Za-z0-9._-]/_}"
  mkdir -p "$run"
fi

exec 9>"$LAB/sandbox.lock"
if ! flock -n 9; then
  echo "Sandbox busy with another match; waiting in line..."
  flock 9
fi

echo "Playing up to $MAX_GAMES games at $limit_txt, $CONCURRENCY at a time ($mode run, bounds [$ELO0, $ELO1] nElo${MINUTES:+, stop after $MINUTES min}${RESUME:+, resumed}). Progress: $run/fastchess.log"
[[ -n ${SF_BOOK:-} ]] && echo "book: $BOOK"
if [[ -n $TB ]]; then
  echo "tablebases: $TB"
  cat "$TB"/*.rtb? >/dev/null   # into the page cache now, so the first games don't pay for the disk
fi
start=$(date +%s)
cd "$run"   # fastchess writes its files to the working dir; keep them out of the repo
rm -f capped
if [[ -n $MINUTES ]]; then
  # The sleep may outlive the match: it must not keep the match lock or our output open.
  ( exec 9>&- >/dev/null 2>&1; sleep $((MINUTES * 60)); touch capped; pkill -INT -P $$ -x fastchess ) &
  watchdog=$!
fi
set +e
if [[ -n $RESUME ]]; then
  # config.json has the settings and all finished games (saved every 20); the ones in flight are replayed.
  "$LAB/bin/fastchess" -config file=config.json >>"$run/fastchess.log" 2>&1
else
  "$LAB/bin/fastchess" \
    -engine cmd="$patch_bin" name=patch -engine cmd="$base_bin" name=base \
    -each proto=uci "${limit[@]}" option.Hash="$HASH" option.Threads=1 ${tb[@]+"${tb[@]}"} \
    -openings file="$BOOK" format="${BOOK##*.}" order=random -repeat -games 2 -rounds $((MAX_GAMES / 2)) \
    -concurrency "$CONCURRENCY" -report penta=true -check-mate-pvs \
    -draw movenumber=34 movecount=8 score=20 \
    -sprt elo0="$ELO0" elo1="$ELO1" alpha=0.05 beta=0.05 model=normalized \
    -ratinginterval 200 -scoreinterval 0 -autosaveinterval 20 -pgnout file="$run/games.pgn" \
    >"$run/fastchess.log" 2>&1
fi
status=$?
set -e
[[ -n ${watchdog:-} ]] && kill "$watchdog" 2>/dev/null || true
[[ -f capped ]] && status=0   # stopped by our own time cap, not a failure
minutes=$(( ($(date +%s) - start) / 60 ))

log=$run/fastchess.log   # grep -a: a crash can leave zero bytes in it
elo=$(grep -a '^Elo:' "$log" | tail -1 || true)
los=$(grep -a '^LOS:' "$log" | tail -1 | sed -E 's/,.*//' || true)
games=$(grep -a '^Games:' "$log" | tail -1 | sed -E 's/^Games: ([0-9]+).*/\1/' || true)
llr_line=$(grep -a '^LLR:' "$log" | tail -1 || true)
read -r llr lo hi < <(sed -E 's/^LLR: (-?[0-9.]+) .*\((-?[0-9.]+), (-?[0-9.]+)\).*/\1 \2 \3/' <<<"$llr_line")
# A match stopped by the time cap prints no final report: take the totals from config.json.
if [[ -f capped ]]; then
  if ! penta=$(python3 -I -c 'import json, sys
s = list(json.load(open(sys.argv[1]))["stats"].values())[0]
print(s["penta_LL"], s["penta_LD"], s["penta_WL"] + s["penta_DD"], s["penta_WD"], s["penta_WW"], sep=",")' config.json 2>/dev/null) ||
     ! total=$(python3 -I "$HERE/penta_llr.py" --elo0 "$ELO0" --elo1 "$ELO1" "$penta" 2>/dev/null); then
    echo "VERDICT: NONE - time is up and no game pair has a winner yet (Ptnml ${penta:-empty}); give it more minutes"
    exit 2
  fi
  games=$(sed -E 's/^total: games ([0-9]+).*/\1/' <<<"$total")
  elo=$(sed -E 's/^total: games [0-9]+  (Elo [^ ]+ \+\/- [^ ]+)  (nElo [^ ]+ \+\/- [^ ]+).*/\1, \2/' <<<"$total")
  llr=$(sed -E 's/.*LLR (-?[0-9.]+) .*/\1/' <<<"$total"); lo=-2.94; hi=2.94
  llr_line="LLR: $llr ($lo, $hi) [$ELO0, $ELO1], Ptnml $penta (stopped by the time cap)"
fi
# fastchess's end summary prints "Crashed: 0" per player whenever a player had a timeout: not a crash.
broken=$(grep -a -i -E 'illegal move|disconnect|crash' "$log" | grep -c -v -E '^[[:space:]]*Crashed: 0[[:space:]]*$' || true)
timeouts=$(grep -a -c 'on time' "$log" || true)

if [[ $status -ne 0 || -z $llr_line || $broken -gt 0 ]]; then
  line="VERDICT: DROP - broken: engine crashed, made an illegal move, or fastchess failed (exit $status)"
  row="DROP"
else
  read -r row line < <(awk -v l="$llr" -v lo="$lo" -v hi="$hi" -v m="$mode" -v los="$los" 'BEGIN {
    e = (l <= lo) ? "low" : (l >= hi) ? "high" : (l < 0) ? "lean-low" : "lean-high"
    if (m == "quick") {
      if (e == "low")       print "DROP VERDICT: DROP - clearly worse (stopped early)"
      else if (e == "high") print "SEND VERDICT: SEND - clearly not worse (stopped early)"
      else if (e == "lean-low") print "DROP VERDICT: DROP - time is up, results lean worse"
      else                  print "SEND VERDICT: SEND - time is up, not clearly worse"
    } else if (m == "deep") {
      if (e == "low")       print "DROP(deep) VERDICT: DROP - no gain (stopped early)"
      else if (e == "high") print "SEND(deep) VERDICT: SEND - likely gain (stopped early)"
      else if (e == "lean-low") print "DROP(deep) VERDICT: DROP - time is up, no clear gain"
      else                  print "SEND(deep) VERDICT: SEND - time is up, leans gain"
    } else {
      if (e == "low")       print "DIRECTION-minus DIRECTION: minus (stopped early), " los
      else if (e == "high") print "DIRECTION-plus DIRECTION: plus (stopped early), " los
      else if (e == "lean-low") print "DIRECTION-minus DIRECTION: leans minus, " los
      else                  print "DIRECTION-plus DIRECTION: leans plus, " los
    } }')
fi

echo "----"
echo "$line"
echo "$elo"
echo "games: ${games:-0} in ${minutes} min, time losses: $timeouts, ${llr_line}"
[[ ${games:-0} -gt 0 && $timeouts -gt $(( games / 100 )) ]] && echo "WARNING: over 1% of games lost on time; the PC may be overloaded."
# Both games of a pair identical = the patch never chose another move there.
pairs=$(python3 -I "$HERE/pgn/diverge.py" "$run/games.pgn" --count 2>/dev/null || true)
if [[ -n $pairs ]]; then
  echo "$pairs"
  same=$(sed -E 's/.*\(([0-9]+)%\).*/\1/' <<<"$pairs")
  [[ $same -ge 90 ]] && echo "WARNING: nearly every pair is the same game twice, so this match hardly tested the patch. Try a book or settings where it acts (SF_BOOK), or count it with count.sh."
fi
echo "log: $log"

printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$(date -Is)" "$base_ref" "$base_bench" "$patch_ref" "$patch_bench" \
  "${games:-0}" "$elo" "$llr" "$row" "$run" >>"$LAB/runs/index.tsv"
