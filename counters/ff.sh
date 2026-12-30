#!/usr/bin/env bash
# Count everything at once: one build that counts, for every && / || operand and every if in
# search.cpp and movepick.cpp, how often it is the part that decides. Then read it with ffshow.py.
# Usage: ff.sh      (setup.sh first)
# Some spots can't be wrapped (the compiler says no). Their lines are skipped and the build retried.
set -euo pipefail
source "$(dirname "$0")/common.sh"

skip=""
built=0
for try in 1 2 3 4 5 6; do
  tree ff
  python3 -I "$HERE/ffgen.py" "$T/src" "$skip"
  cd "$T/src"
  if build; then built=1; break; fi
  new=$(python3 -I - make.log "$C/sites.json" <<'PY'
import json, re, sys
bad = set(re.findall(r"(search\.cpp|movepick\.cpp):(\d+):\d+: error", open(sys.argv[1]).read()))
print(",".join(str(s["id"]) for s in json.load(open(sys.argv[2])) if (s["file"], str(s["line"])) in bad))
PY
)
  [[ -n $new ]] || break
  skip="${skip:+$skip,}$new"
  echo "retry $try: skipping sites $new"
done
if [[ $built -eq 0 ]]; then
  grep -n "error" make.log | head -10 >&2 || true
  die "build failed, full log: $PWD/make.log"
fi

for s in d13 d16 g500 games; do run $s; done
check_nodes d13 d16 g500 games
echo "now: python3 -I $HERE/ffshow.py 50"
