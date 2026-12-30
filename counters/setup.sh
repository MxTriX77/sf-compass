#!/usr/bin/env bash
# Prepare the counter lab: export a git ref, build it once without LTO, record its node counts
# on the four position sets and list the conditions that ff.sh can instrument.
# Usage: setup.sh [REF] [JOBS]      (default: master, 3 compile jobs; a few minutes)
# Run it again when your base changes. It deletes the old base and every counter build.
set -euo pipefail
source "$(dirname "$0")/common.sh"

ref=${1:-master}
jobs=${2:-3}
sha=$(git -C "$REPO" rev-parse --verify --quiet "$ref^{commit}") || die "unknown ref: $ref (SF_REPO is $REPO)"

rm -rf "$C/base" "$C/cnt"
mkdir -p "$C/base" "$C/cnt" "$LAB/nets"
git -C "$REPO" archive "$sha" src scripts | tar -x -C "$C/base"
cd "$C/base/src"
no_lto Makefile
cached_net .
build_or_die "$jobs"
cp -n nn-*.nnue "$LAB/nets/" 2>/dev/null || true

for s in d13 d16 g500 games; do run $s; done
printf '{"ref": "%s", "sha": "%s", "d13": %s, "d16": %s, "g500": %s, "games": %s}\n' \
  "$ref" "${sha:0:8}" "$(nodes d13)" "$(nodes d16)" "$(nodes g500)" "$(nodes games)" >"$C/base/ref.json"
python3 -I "$HERE/sites.py" . "$C/sites.json" search.cpp movepick.cpp history.h evaluate.cpp
cat "$C/base/ref.json"
