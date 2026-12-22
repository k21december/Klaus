#!/usr/bin/env bash
# Exit 0 only if the GitHub Actions run for the local HEAD on this branch
# concluded success. Waits for it (up to 20 min); retries the lookup for up
# to 3 min in case the push has not created a run yet. Push first.
set -euo pipefail
cd "$(dirname "$0")/.."

branch=$(git rev-parse --abbrev-ref HEAD)
sha=$(git rev-parse HEAD)
echo "ci_green: waiting for CI on $branch @ ${sha:0:7}"

run_ids=""
for _ in $(seq 1 18); do   # 18 x 10s = 3 min
  run_ids=$(gh run list --branch "$branch" --commit "$sha" \
              --json databaseId,conclusion,status --jq '.[].databaseId')
  [ -n "$run_ids" ] && break
  sleep 10
done
if [ -z "$run_ids" ]; then
  echo "ci_green: no workflow run found for $sha after 3 min (was it pushed?)"
  exit 1
fi

# A push to a PR branch starts one run per event (push, pull_request); all must pass.
deadline=$((SECONDS + 1200))
for run_id in $run_ids; do
  left=$((deadline - SECONDS)); [ "$left" -gt 0 ] || left=1
  # gh run watch exits non-zero when the run fails; timeout caps the total wait.
  timeout "$left" gh run watch "$run_id" --exit-status --interval 15 >/dev/null || true
  conclusion=$(gh run view "$run_id" --json conclusion --jq .conclusion)
  echo "ci_green: run $run_id conclusion=${conclusion:-unfinished}"
  if [ "$conclusion" != success ]; then
    gh run view "$run_id" --json url --jq .url || true
    exit 1
  fi
done
