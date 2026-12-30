#!/usr/bin/env bash
# Runs one shard of the backend suite and gives failed tests one second chance.
# A test that passes only then is reported as a warning; one that fails twice
# fails the job. Used by both backend test jobs in ci.yml.
#
# Usage: pytest_retry.sh GROUP SPLITS REPORT_DIR PYTEST_ARGS...
set -uo pipefail

GROUP=$1
SPLITS=$2
REPORT_DIR=$3
shift 3

mkdir -p "$REPORT_DIR" || exit $?
CACHE_DIR=$(mktemp -d) || exit $?
trap 'rm -rf "$CACHE_DIR"' EXIT

python -m pytest "$@" -o "cache_dir=$CACHE_DIR" \
    --splits "$SPLITS" --group "$GROUP" --splitting-algorithm least_duration \
    --junitxml="$REPORT_DIR/first.xml"
status=$?
# 1 means failed tests; any other error is not a flaky test.
if [ "$status" -ne 1 ]; then
    exit "$status"
fi

# Snapshot the ids before the retry updates pytest's lastfailed cache.
python - "$CACHE_DIR/v/cache/lastfailed" "$CACHE_DIR/failed-node-ids" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as stream:
    failed = json.load(stream)
with open(sys.argv[2], "w", encoding="utf-8") as stream:
    for node_id in failed:
        escaped = node_id.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
        stream.write(escaped + "\n")
PY
parse_status=$?
if [ "$parse_status" -ne 0 ]; then
    exit "$parse_status"
fi

# No --splits here, it would split the failed tests again. Without "none" an
# empty list would run the whole suite.
python -m pytest "$@" -o "cache_dir=$CACHE_DIR" \
    --last-failed --last-failed-no-failures=none --junitxml="$REPORT_DIR/retry.xml"
status=$?
if [ "$status" -ne 0 ]; then
    printf '::error::Tests failed twice; see %s\n' "$REPORT_DIR/retry.xml"
    exit "$status"
fi

while IFS= read -r node_id; do
    printf '::warning title=Flaky test::%s failed once and passed on the second attempt\n' "$node_id"
done < "$CACHE_DIR/failed-node-ids"
exit 0
