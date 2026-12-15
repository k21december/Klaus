#!/usr/bin/env bash
# Phase 6 (roadmap 8) done-when: a fresh clone reaches a working custom tool by
# following only the docs, in under 15 minutes.
#
# Clones HEAD into a new temp dir, extracts the marked steps from
# docs/setup.md and docs/custom-tool.md (scripts/doc_steps.py) and runs them
# in order under a clean environment: no keys, no .env, demo planner. Passes
# only if the custom tool's goal printed its result, its eval task passed and
# the whole thing took under LIMIT_S. Only committed files are tested.
set -euo pipefail
cd "$(dirname "$0")/.."
LIMIT_S=${FRESH_CLONE_LIMIT_S:-900}
EXPECT="4 words, 19 characters"

work=$(mktemp -d -t klaus-fresh-XXXXXX)
log="$work/run.log"
start=$SECONDS
git clone -q "$PWD" "$work/klaus"
cd "$work/klaus"
echo "fresh_clone_test: cloned $(git rev-parse --short HEAD) into $work/klaus"
# Extracted from the clone's own docs, so this tests what a reader would see.
python3 scripts/doc_steps.py docs/setup.md docs/custom-tool.md > "$work/steps.sh"
echo "fresh_clone_test: $(grep -c . "$work/steps.sh") lines of doc steps"

status=0
env -i HOME="$HOME" PATH=/usr/local/bin:/usr/bin:/bin bash "$work/steps.sh" 2>&1 | tee "$log" || status=$?
elapsed=$((SECONDS - start))
echo "fresh_clone_test: doc steps exit $status after ${elapsed}s (limit ${LIMIT_S}s)"

fail=0
[ "$status" -eq 0 ] || { echo "FAIL: a doc step failed"; fail=1; }
grep -qF "$EXPECT" "$log" || { echo "FAIL: custom tool output '$EXPECT' not printed"; fail=1; }
grep -qE '^ok +ws01_word_count( |$)' "$log" || { echo "FAIL: the custom eval task did not pass"; fail=1; }
[ "$elapsed" -lt "$LIMIT_S" ] || { echo "FAIL: took ${elapsed}s, limit ${LIMIT_S}s"; fail=1; }
if [ "$fail" -ne 0 ]; then
  echo "fresh_clone_test: kept $work for inspection"
  exit 1
fi
echo "fresh_clone_test: PASS in ${elapsed}s: custom tool printed '$EXPECT' and its eval task passed"
rm -rf "$work"
